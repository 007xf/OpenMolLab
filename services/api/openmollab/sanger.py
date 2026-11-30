"""Offline review of acquired Sanger reads and processed electropherograms."""
from __future__ import annotations

import base64
import struct
from collections import defaultdict
from itertools import pairwise
from threading import BoundedSemaphore
from typing import Annotated, Literal

import Bio
import numpy as np
from Bio.Align import PairwiseAligner, substitution_matrices
from fastapi import APIRouter, File, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from .bio import StrictModel, reverse_complement

# Compatibility alias retained for existing regression test imports (sanger._annotate_variant_on_cds).
from .cds import annotate_variant_on_cds as _annotate_variant_on_cds
from .sequences import ALPHABET, get_revision, normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Measured-data quality"])
MAX_FILE = 4_000_000
MAX_CALLS = 10_000
MAX_SAMPLES = 100_000
MAX_ALIGNMENT_CELLS = 2_000_000
ALIGNMENT_SLOTS = BoundedSemaphore(2)
PARSER_VERSION = "abif-processed-v1"
HEADER = struct.Struct(">4sI2H4I")  # 28-byte ABIF directory entry
TRACE_TAGS = {("DATA", i) for i in range(9, 13)} | {("FWO_", 1)}
CALL_TAGS = {(name, i) for name in ("PBAS", "PLOC", "PCON") for i in (1, 2)}


def invalid_trace(message):
    return ApiError(422, "INVALID_AB1", message)


def trace_tags(raw):
    """Read only documented base-call and processed-signal tags, including inline values."""
    if len(raw) > MAX_FILE:
        raise ApiError(413, "TRACE_TOO_LARGE", "AB1 upload exceeds 4 MB.")
    if len(raw) < 34 or raw[:4] != b"ABIF":
        raise invalid_trace("Expected an ABIF file.")
    version = int.from_bytes(raw[4:6], "big")
    if version // 100 != 1:
        raise ApiError(422, "UNSUPPORTED_ABIF_VERSION", "Only the ABIF 1.x directory layout is supported.")
    # Instruments may reserve additional empty directory slots after the count of used entries.
    tag, _, _, width, count, size, directory, _ = HEADER.unpack_from(raw, 6)
    if (tag != b"tdir" or width != HEADER.size or not 1 <= count <= 4096 or size < count * width
            or directory < 34 or directory + size > len(raw)):
        raise invalid_trace("Invalid ABIF tag directory.")
    tags = {}
    for i in range(count):
        entry = directory + i * width
        name, number, kind, unit, items, size, offset, _ = HEADER.unpack_from(raw, entry)
        key = (name.decode("ascii", errors="replace"), number)
        if key not in TRACE_TAGS and key not in CALL_TAGS:
            continue
        if key in tags or not unit or items * unit != size or (size > 4 and offset < 34):
            raise invalid_trace("Invalid or duplicate ABIF signal tag.")
        start = entry + 20 if size <= 4 else offset
        if start + size > len(raw):
            raise invalid_trace("Signal tag points outside the ABIF file.")
        tags[key] = (kind, unit, items, memoryview(raw)[start:start + size])
    return version, tags


def tag_text(tag, max_size):
    kind, width, size, data = tag
    if kind not in (1, 2) or width != 1 or not 0 < size <= max_size:
        raise invalid_trace("Invalid ABIF text tag.")
    try:
        return bytes(data).decode("ascii").upper()
    except UnicodeError as exc:
        raise invalid_trace("Non-ASCII ABIF base call or channel label.") from exc


def numeric_tag(tag, max_size):
    kind, width, size, data = tag
    encoding = {(1, 1): "B", (2, 1): "B", (3, 2): "H", (4, 2): "h", (5, 4): "i"}.get((kind, width))
    if not encoding or not 0 < size <= max_size:
        raise invalid_trace("Invalid element type or length for an ABIF numeric array.")
    return list(struct.unpack(f">{size}{encoding}", data))


def parse_trace(
    raw: bytes,
    *,
    secondary_peak_ratio: float = 0.20,
    min_primary_height: int = 150,
) -> dict:
    """Return processed channels in base space, PLOC offsets, and secondary-peak heterozygous calls."""
    if not 0.05 <= secondary_peak_ratio <= 0.95:
        raise invalid_trace("secondary_peak_ratio must be between 0.05 and 0.95.")
    if not 10 <= min_primary_height <= 50_000:
        raise invalid_trace("min_primary_height must be between 10 and 50,000.")
    version, tags = trace_tags(raw)
    group = 2 if ("PBAS", 2) in tags else 1
    required = TRACE_TAGS | {("PBAS", group), ("PLOC", group)}
    if required - tags.keys():
        missing = sorted(f"{name}{n}" for name, n in required - tags.keys())
        raise ApiError(422, "TRACE_SIGNALS_MISSING", "Missing analyzed trace tags.", {"missing_tags": missing})
    if tags["PBAS", group][2] > MAX_CALLS:
        raise ApiError(413, "TRACE_TOO_LONG", "Read exceeds 10,000 calls.")
    calls = tag_text(tags["PBAS", group], MAX_CALLS)
    if set(calls) - ALPHABET:
        raise invalid_trace("Base calls contain a symbol outside the DNA IUPAC alphabet.")
    order = tag_text(tags["FWO_", 1], 4)
    if sorted(order) != list("ACGT"):
        raise invalid_trace("FWO_1 must identify four distinct DNA channels.")
    channels = {base: numeric_tag(tags["DATA", i], MAX_SAMPLES) for i, base in enumerate(order, 9)}
    sample_count = len(channels["A"])
    if any(len(values) != sample_count for values in channels.values()):
        raise invalid_trace("Processed trace channels differ in length.")
    peaks = numeric_tag(tags["PLOC", group], MAX_CALLS)
    if (len(peaks) != len(calls) or any(x < 0 or x >= sample_count for x in peaks)
            or any(b < a for a, b in pairwise(peaks))):
        raise invalid_trace("PLOC indices must correspond to base calls in sample order and lie within the signal.")
    phred = None
    warnings = []
    if ("PCON", group) in tags:
        phred = numeric_tag(tags["PCON", group], MAX_CALLS)
        if len(phred) != len(calls) or any(q < 0 or q > 255 for q in phred):
            raise invalid_trace("Invalid base-call quality scores.")
    else:
        warnings.append("BASE_QUALITIES_UNAVAILABLE")
    if group == 1:
        warnings.append("EDITED_CALL_SET_USED")
    if any(a == b for a, b in pairwise(peaks)):
        warnings.append("SHARED_PEAK_LOCATIONS")

    # Detect heterozygous / mixed-clone secondary peaks above configurable ratio threshold (default 20%).
    het_iupac = {
        frozenset(("A", "G")): "R", frozenset(("C", "T")): "Y", frozenset(("C", "G")): "S",
        frozenset(("A", "T")): "W", frozenset(("G", "T")): "K", frozenset(("A", "C")): "M",
    }
    het_peaks: list[dict] = []
    het_indices: list[int] = []
    for base_idx, pk in enumerate(peaks):
        lo = max(0, pk - 1)
        hi = min(sample_count, pk + 2)
        heights = [(max(channels[b][lo:hi]), b) for b in ("A", "C", "G", "T")]
        heights.sort(reverse=True)
        h1, b1 = heights[0]
        h2, b2 = heights[1]
        if h1 >= min_primary_height and h2 > 0:
            ratio = h2 / float(h1)
            if ratio >= secondary_peak_ratio:
                het_indices.append(base_idx)
                het_peaks.append({
                    "base_index": base_idx,
                    "peak_location": pk,
                    "primary_base": b1,
                    "secondary_base": b2,
                    "primary_height": int(h1),
                    "secondary_height": int(h2),
                    "secondary_ratio": round(ratio, 3),
                    "iupac_code": het_iupac.get(frozenset((b1, b2)), "N"),
                    "called_base": calls[base_idx],
                    "phred": phred[base_idx] if phred is not None else None,
                })

    # Flag dense runs of overlapping secondary peaks (>=5 within any 15-bp span) indicative of mixed clones / indels.
    mixed_clone = False
    for idx_i, pos_i in enumerate(het_indices):
        if idx_i + 4 < len(het_indices) and (het_indices[idx_i + 4] - pos_i) <= 15:
            mixed_clone = True
            break
    if mixed_clone:
        warnings.append("MIXED_CLONE_OR_INDEL_DECONVOLUTION_SUGGESTED")

    return {"source_sha256": sha256(raw), "parser_version": PARSER_VERSION, "abif_version": version,
            "call_set": "instrument" if group == 2 else "edited",
            "base_call_tag": f"PBAS{group}", "peak_tag": f"PLOC{group}", "base_calls": calls,
            "read_length": len(calls), "phred": phred, "q20_fraction": (
                sum(q >= 20 for q in phred) / len(phred) if phred is not None else None),
            "channel_tag_order": list(order), "peak_locations": peaks, "channels": channels,
            "sample_count": sample_count, "sample_coordinates": "zero_based_processed_signal_index",
            "secondary_peak_ratio_threshold": secondary_peak_ratio,
            "mixed_clone_detected": mixed_clone,
            "heterozygous_peak_count": len(het_peaks), "heterozygous_peaks": het_peaks[:250],
            "warnings": warnings, "limitations": ["STORED_ABIF_CALLS", "NO_AUTOMATIC_CONSTRUCT_ACCEPTANCE"]}


class HeterozygousPeak(BaseModel):
    base_index: int
    peak_location: int
    primary_base: str
    secondary_base: str
    primary_height: int
    secondary_height: int
    secondary_ratio: float
    iupac_code: str
    called_base: str
    phred: int | None


class TraceResult(BaseModel):
    source_sha256: str
    parser_version: str
    abif_version: int
    call_set: Literal["instrument", "edited"]
    base_call_tag: str
    peak_tag: str
    base_calls: str
    read_length: int
    phred: list[int] | None
    q20_fraction: float | None
    channel_tag_order: list[str]
    peak_locations: list[int] = Field(description="Processed signal indices corresponding to each base call.")
    channels: dict[str, list[int]]
    sample_count: int
    sample_coordinates: Literal["zero_based_processed_signal_index"]
    secondary_peak_ratio_threshold: float = 0.20
    mixed_clone_detected: bool = False
    heterozygous_peak_count: int = 0
    heterozygous_peaks: list[HeterozygousPeak] = Field(default_factory=list)
    warnings: list[str]
    limitations: list[str]


@router.post("/quality/sanger/trace", response_model=TraceResult)
async def trace(
    file: Annotated[UploadFile, File(description="An ABIF file with analyzed channels 9–12.")],
    secondary_peak_ratio: float = Query(default=0.20, ge=0.05, le=0.95),
    min_primary_height: int = Query(default=150, ge=10, le=50_000),
):
    raw = await file.read(MAX_FILE + 1)
    return await run_in_threadpool(
        parse_trace,
        raw,
        secondary_peak_ratio=secondary_peak_ratio,
        min_primary_height=min_primary_height,
    )


class AlignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=1)
    start: int = Field(default=0, ge=0, description="Inclusive position on the forward reference.")
    end: int | None = Field(default=None, ge=1, description="Exclusive position, default end of reference.")
    read: str = Field(min_length=1, max_length=20_000, description="Base calls in the original read orientation.")
    orientation: Literal["auto", "forward", "reverse"] = "auto"
    phred: list[Annotated[int, Field(ge=0, le=255)]] | None = Field(default=None, max_length=MAX_CALLS)

    @model_validator(mode="after")
    def valid_interval(self):
        if self.end is not None and self.start >= self.end:
            raise ValueError("Provide a nonempty forward reference interval.")
        return self


# Positive scores require both calls to be definite and concordant. Ambiguous
# positions can be aligned inside a stronger match but never create evidence of identity.
SCORE = {"match": 2, "mismatch": -3, "ambiguous": -1, "gap_open": -5, "gap_extend": -1}


def local_aligner():
    alphabet = "".join(sorted(ALPHABET))
    matrix = substitution_matrices.Array(alphabet=alphabet, dims=2)
    for a in alphabet:
        for b in alphabet:
            if a not in "ACGT" or b not in "ACGT":
                matrix[a, b] = SCORE["ambiguous"]
            else:
                matrix[a, b] = SCORE["match" if a == b else "mismatch"]
    return PairwiseAligner(mode="local", substitution_matrix=matrix, open_gap_score=SCORE["gap_open"],
                          extend_gap_score=SCORE["gap_extend"])


def original_span(start, end, read_length, direction):
    if direction == "reverse":
        return [read_length - end, read_length - start]
    return [start, end]


def describe_alignment(alignment, ref_offset, read_length, direction, phred, *, circular_len: int | None = None):
    ref_text, read_text = str(alignment[0]), str(alignment[1])
    (ref_begin, read_begin), (ref_end, read_end) = (
        alignment.coordinates[:, 0].tolist(), alignment.coordinates[:, -1].tolist())
    ref_pos, read_pos = ref_begin + ref_offset, read_begin
    counts = dict.fromkeys(("match", "mismatch", "ambiguous", "insertion", "deletion"), 0)
    differences = []
    for ref_base, read_base in zip(ref_text, read_text):
        if ref_base == "-":
            kind = "insertion"
        elif read_base == "-":
            kind = "deletion"
        elif ref_base not in "ACGT" or read_base not in "ACGT":
            kind = "ambiguous"
        elif ref_base == read_base:
            kind = "match"
        else:
            kind = "mismatch"
        delta_ref = int(ref_base != "-")
        delta_read = int(read_base != "-")
        counts[kind] += 1
        if kind != "match":
            span = original_span(read_pos, read_pos + delta_read, read_length, direction)
            pos_out = (ref_pos % circular_len) if circular_len else ref_pos
            differences.append({"kind": kind, "reference_span": [pos_out, pos_out + delta_ref], "read_span": span,
                                "reference_base": ref_base if delta_ref else None,
                                "read_base_in_reference_direction": read_base if delta_read else None,
                                "phred": phred[span[0]] if phred is not None and delta_read else None})
        ref_pos += delta_ref
        read_pos += delta_read
    raw_start, raw_end = ref_begin + ref_offset, ref_end + ref_offset
    wraps_origin = bool(circular_len and raw_start < circular_len < raw_end)
    if circular_len:
        if raw_end - raw_start >= circular_len:
            out_span = [0, circular_len]
        elif wraps_origin:
            out_span = [raw_start % circular_len, raw_end % circular_len]
        else:
            s_mod = raw_start % circular_len
            out_span = [s_mod, s_mod + (raw_end - raw_start)]
    else:
        out_span = [raw_start, raw_end]
    return {"reference_span": out_span,
            "wraps_origin": wraps_origin,
            "read_span": original_span(read_begin, read_end, read_length, direction),
            "read_coverage_fraction": (read_end - read_begin) / read_length,
            "identity_fraction_alignment_columns": counts["match"] / len(ref_text), "counts": counts,
            "aligned_reference": ref_text, "aligned_read_in_reference_direction": read_text,
            "differences": differences}


def align_read(record: dict, body: AlignmentInput) -> dict:
    if (record.get("source") or {}).get("molecule_type") == "mRNA":
        raise ApiError(422, "SANGER_DNA_REFERENCE_REQUIRED", "Select a DNA reference for Sanger alignment.")
    read = normalized(body.read)
    if len(read) > MAX_CALLS:
        raise ApiError(413, "TRACE_TOO_LONG", "Read exceeds 10,000 calls.")
    if body.phred is not None and len(body.phred) != len(read):
        raise ApiError(422, "READ_QUALITY_LENGTH", "Provide one quality value per original base call.")
    end = len(record["sequence"]) if body.end is None else body.end
    if not body.start < end <= len(record["sequence"]):
        raise ApiError(422, "INVALID_REFERENCE_REGION", "Select a nonempty interval within this reference revision.")
    if (end - body.start) * len(read) > MAX_ALIGNMENT_CELLS:
        raise ApiError(413, "ALIGNMENT_TOO_LARGE", "Choose a smaller reference region.",
                       {"max_cells": MAX_ALIGNMENT_CELLS})
    reference = record["sequence"][body.start:end]
    ref_len = len(reference)
    circular_full = (
        record.get("topology") == "circular"
        and body.start == 0
        and end == len(record["sequence"])
        and ref_len >= 2
    )
    search_ref = reference
    circular_len: int | None = None
    if circular_full:
        extra = min(ref_len - 1, len(read) + 64)
        if (ref_len + extra) * len(read) <= MAX_ALIGNMENT_CELLS:
            search_ref = reference + reference[:extra]
            circular_len = ref_len
    if not ALIGNMENT_SLOTS.acquire(blocking=False):
        raise ApiError(429, "ALIGNMENT_BUSY", "All Sanger alignment slots are occupied.")
    try:
        aligner = local_aligner()
        directions = ("forward", "reverse") if body.orientation == "auto" else (body.orientation,)
        oriented = {side: read if side == "forward" else reverse_complement(read) for side in directions}
        scores = {side: aligner.score(search_ref, bases) for side, bases in oriented.items()}
        best = max(scores.values())
        result = {"reference": {"project_id": record["project_id"], "sequence_id": record["id"],
                                "revision": record["revision"], "sha256": record["sha256"],
                                "searched_interval": [body.start, end]},
                  "read_sha256": sha256(read), "read_length": len(read), "coordinate_system": "zero_based_half_open",
                  "read_coordinates": "original_read", "method": "local_affine",
                  "engine": {"name": "Biopython.PairwiseAligner", "version": Bio.__version__,
                             "algorithm": aligner.algorithm}, "scoring": SCORE, "orientation_scores": scores,
                  "score": best, "limitations": ["ALIGNMENT_IS_LOCAL", "NO_AUTOMATIC_CONSTRUCT_ACCEPTANCE"]}
        if best <= 0:
            return {**result, "status": "no_alignment", "orientation": None, "tied_orientations": [],
                    "multiple_optimal_alignments": False, "alignment": None}
        winners = [side for side, score in scores.items() if score == best]
        selected = winners[0]
        alignments = iter(aligner.align(search_ref, oriented[selected]))
        chosen = next(alignments)
        multiple = len(winners) > 1
        if circular_len:
            def _aln_key(aln):
                rb, qb = int(aln.coordinates[0, 0]), int(aln.coordinates[1, 0])
                re_, qe = int(aln.coordinates[0, -1]), int(aln.coordinates[1, -1])
                return (rb % circular_len, re_ - rb, qb, qe)

            chosen_key = _aln_key(chosen)
            for _ in range(16):
                nxt = next(alignments, None)
                if nxt is None:
                    break
                nxt_key = _aln_key(nxt)
                if nxt_key == chosen_key:
                    # Prefer canonical start inside [0, circular_len) over the wrapped tail copy.
                    if int(nxt.coordinates[0, 0]) < circular_len <= int(chosen.coordinates[0, 0]):
                        chosen = nxt
                    continue
                multiple = True
                break
        else:
            multiple = multiple or next(alignments, None) is not None
        report = describe_alignment(chosen, body.start, len(read), selected, body.phred, circular_len=circular_len)
        return {**result, "status": "aligned", "orientation": selected, "tied_orientations": winners,
                "multiple_optimal_alignments": multiple, "alignment": report}
    finally:
        ALIGNMENT_SLOTS.release()


Span = tuple[int, int]


class Difference(BaseModel):
    kind: Literal["mismatch", "ambiguous", "insertion", "deletion"]
    reference_span: Span
    read_span: Span
    reference_base: str | None
    read_base_in_reference_direction: str | None
    phred: int | None


class AlignmentDetails(BaseModel):
    reference_span: Span
    wraps_origin: bool = False
    read_span: Span
    read_coverage_fraction: float
    identity_fraction_alignment_columns: float
    counts: dict[str, int]
    aligned_reference: str
    aligned_read_in_reference_direction: str
    differences: list[Difference]


class ComparedReference(BaseModel):
    project_id: str
    sequence_id: str
    revision: int
    sha256: str
    searched_interval: Span


class AlignmentResult(BaseModel):
    reference: ComparedReference
    read_sha256: str
    read_length: int
    coordinate_system: Literal["zero_based_half_open"]
    read_coordinates: Literal["original_read"]
    method: Literal["local_affine"]
    engine: dict[str, str]
    scoring: dict[str, int]
    orientation_scores: dict[str, float]
    score: float
    limitations: list[str]
    status: Literal["aligned", "no_alignment"]
    orientation: Literal["forward", "reverse"] | None
    tied_orientations: list[Literal["forward", "reverse"]]
    multiple_optimal_alignments: bool
    alignment: AlignmentDetails | None


@router.post("/quality/sanger/align", response_model=AlignmentResult)
def align(body: AlignmentInput, request: Request):
    with store_for(request).tx() as db:
        reference = get_revision(db, body.sequence_id, body.revision, body.project_id)
    return align_read(reference, body)


class SangerReadEntry(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    base64_ab1: str | None = Field(default=None, max_length=6_000_000)
    evidence_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    read: str | None = Field(default=None, min_length=1, max_length=20_000)
    phred: list[Annotated[int, Field(ge=0, le=255)]] | None = Field(default=None, max_length=MAX_CALLS)
    orientation: Literal["auto", "forward", "reverse"] = "auto"

    @model_validator(mode="after")
    def check_one_source(self):
        sources = sum(x is not None for x in (self.base64_ab1, self.evidence_run_id, self.read))
        if sources != 1:
            raise ValueError("Provide exactly one of base64_ab1, evidence_run_id, or read")
        return self


class SangerAssemblyInput(StrictModel):
    project_id: str = Field(min_length=1, max_length=128)
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    start: int = Field(default=0, ge=0)
    end: int | None = Field(default=None, ge=1)
    reads: list[SangerReadEntry] = Field(min_length=1, max_length=24)
    enable_trimming: bool = True
    mott_error_cutoff: float = Field(default=0.05, gt=0.0001, le=0.5)
    min_aligned_bases: int = Field(default=15, ge=5, le=200)
    genetic_code: int = Field(default=1, ge=1, le=33)

    @model_validator(mode="after")
    def check_interval(self):
        if self.end is not None and self.start >= self.end:
            raise ValueError("end must exceed start")
        return self


def mott_trim(calls: str, phred: list[int] | None, *, error_cutoff: float = 0.05) -> tuple[str, list[int] | None, int, int]:
    """Trim low-quality 5' and 3' ends using Mott's maximum-scoring subarray algorithm."""
    n = len(calls)
    if phred is None or n == 0 or len(phred) != n:
        return calls, phred, 0, n
    best_score = 0.0
    best_start = 0
    best_end = 0
    cur_score = 0.0
    cur_start = 0
    for i, q in enumerate(phred):
        err_p = 10.0 ** (-q / 10.0)
        cur_score += error_cutoff - err_p
        if cur_score <= 0.0:
            cur_score = 0.0
            cur_start = i + 1
        elif cur_score > best_score:
            best_score = cur_score
            best_start = cur_start
            best_end = i + 1
    if best_end <= best_start:
        return "", [], 0, 0
    return calls[best_start:best_end], phred[best_start:best_end], best_start, best_end


def _coverage_intervals(fwd_depth: list[int], rev_depth: list[int], offset: int) -> tuple[list[dict], dict]:
    n = len(fwd_depth)
    intervals: list[dict] = []
    counts = {"uncovered_0x": 0, "single_strand": 0, "bidirectional_2x_plus": 0}

    def tier(i: int) -> str:
        f, r = fwd_depth[i], rev_depth[i]
        if f + r == 0:
            return "uncovered_0x"
        if f >= 1 and r >= 1:
            return "bidirectional_2x_plus"
        return "single_strand"

    if n == 0:
        return [], {"fraction_covered_1x": 0.0, "fraction_bidirectional_2x": 0.0, "mean_depth": 0.0, "max_depth": 0}

    cur_tier = tier(0)
    seg_start = 0
    for i in range(n):
        t = tier(i)
        counts[t] += 1
        if t != cur_tier:
            intervals.append({"start": offset + seg_start, "end": offset + i, "length_bp": i - seg_start, "coverage_class": cur_tier})
            cur_tier = t
            seg_start = i
    intervals.append({"start": offset + seg_start, "end": offset + n, "length_bp": n - seg_start, "coverage_class": cur_tier})
    depths = [f + r for f, r in zip(fwd_depth, rev_depth)]
    stats = {
        "fraction_covered_1x": round((n - counts["uncovered_0x"]) / n, 4),
        "fraction_bidirectional_2x": round(counts["bidirectional_2x_plus"] / n, 4),
        "uncovered_bp": counts["uncovered_0x"],
        "single_strand_bp": counts["single_strand"],
        "bidirectional_2x_plus_bp": counts["bidirectional_2x_plus"],
        "mean_depth": round(sum(depths) / n, 2),
        "max_depth": max(depths),
    }
    return intervals, stats


def assemble_reads(store, record: dict, body: SangerAssemblyInput) -> dict:
    """Trim, align, assemble consensus, compute strand coverage, and annotate full-length construct variants."""
    if (record.get("source") or {}).get("molecule_type") == "mRNA":
        raise ApiError(422, "SANGER_DNA_REFERENCE_REQUIRED", "Select a DNA reference for Sanger multi-read assembly.")
    full_ref = record["sequence"]
    end = len(full_ref) if body.end is None else body.end
    if not body.start < end <= len(full_ref):
        raise ApiError(422, "INVALID_REFERENCE_REGION", "Select a nonempty interval within this reference revision.")
    ref_len = end - body.start
    ref_slice = full_ref[body.start:end]

    # Per-position pileup across ref_slice [0..ref_len)
    fwd_depth = [0] * ref_len
    rev_depth = [0] * ref_len
    base_weights: list[dict[str, float]] = [defaultdict(float) for _ in range(ref_len)]
    base_readers: list[dict[str, list[str]]] = [defaultdict(list) for _ in range(ref_len)]
    base_phreds: list[dict[str, list[int]]] = [defaultdict(list) for _ in range(ref_len)]
    # Insertions anchored immediately before ref_idx (0..ref_len)
    ins_weights: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    ins_readers: dict[int, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    ins_phreds: dict[int, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    spanning_at_boundary = [0] * (ref_len + 1)

    read_summaries: list[dict] = []
    aligned_count = 0

    for entry in body.reads:
        source_sha = None
        if entry.base64_ab1 is not None:
            try:
                raw_ab1 = base64.b64decode(entry.base64_ab1, validate=True)
            except ValueError as exc:
                raise ApiError(422, "INVALID_BASE64", f"Read '{entry.name}' has invalid base64_ab1") from exc
            parsed = parse_trace(raw_ab1)
            raw_calls, raw_phred, source_sha = parsed["base_calls"], parsed["phred"], parsed["source_sha256"]
        elif entry.evidence_run_id is not None:
            if store is None:
                raise ApiError(422, "WORKSPACE_REQUIRED", "Workspace is required to read archived evidence_run_id")
            with store.tx() as db:
                row = db.execute(
                    "SELECT kind, input_sha256 FROM evidence_runs WHERE id=? AND project_id=?",
                    (entry.evidence_run_id, body.project_id),
                ).fetchone()
                if row is None or row["kind"] != "sanger":
                    raise ApiError(404, "SANGER_EVIDENCE_NOT_FOUND", f"Archived Sanger read '{entry.evidence_run_id}' not found")
                raw_ab1 = store.get_blob(row["input_sha256"])
            parsed = parse_trace(raw_ab1)
            raw_calls, raw_phred, source_sha = parsed["base_calls"], parsed["phred"], parsed["source_sha256"]
        else:
            assert entry.read is not None
            raw_calls = normalized(entry.read)
            raw_phred = entry.phred
            source_sha = sha256(raw_calls)
            if raw_phred is not None and len(raw_phred) != len(raw_calls):
                raise ApiError(422, "READ_QUALITY_LENGTH", f"Read '{entry.name}' phred length disagrees with read length")

        if body.enable_trimming and raw_phred is not None:
            trimmed_calls, trimmed_phred, trim_s, trim_e = mott_trim(raw_calls, raw_phred, error_cutoff=body.mott_error_cutoff)
        else:
            trimmed_calls, trimmed_phred, trim_s, trim_e = raw_calls, raw_phred, 0, len(raw_calls)

        mean_q = round(sum(trimmed_phred) / len(trimmed_phred), 2) if trimmed_phred else None
        if len(trimmed_calls) < body.min_aligned_bases:
            read_summaries.append({
                "name": entry.name,
                "source_sha256": source_sha,
                "raw_length": len(raw_calls),
                "trimmed_span": [trim_s, trim_e],
                "trimmed_length": len(trimmed_calls),
                "mean_trimmed_phred": mean_q,
                "status": "trimmed_too_short",
                "orientation": None,
                "reference_span": None,
            })
            continue

        circular_full = record.get("topology") == "circular" and body.start == 0 and body.end is None and ref_len > 1
        align_rec = record
        align_end = end
        if circular_full:
            ext_len = min(ref_len - 1, len(trimmed_calls) + 64)
            if (ref_len + ext_len) * len(trimmed_calls) <= MAX_ALIGNMENT_CELLS:
                align_rec = {**record, "sequence": full_ref + full_ref[:ext_len]}
                align_end = ref_len + ext_len

        aln_res = align_read(
            align_rec,
            AlignmentInput(
                project_id=body.project_id,
                sequence_id=body.sequence_id,
                revision=record["revision"],
                start=body.start,
                end=align_end,
                read=trimmed_calls,
                orientation=entry.orientation,
                phred=trimmed_phred,
            ),
        )
        if aln_res["status"] != "aligned" or aln_res["alignment"] is None:
            read_summaries.append({
                "name": entry.name,
                "source_sha256": source_sha,
                "raw_length": len(raw_calls),
                "trimmed_span": [trim_s, trim_e],
                "trimmed_length": len(trimmed_calls),
                "mean_trimmed_phred": mean_q,
                "status": "no_alignment",
                "orientation": None,
                "reference_span": None,
            })
            continue

        aln = aln_res["alignment"]
        r_start, r_end = aln["reference_span"]
        wraps_origin = circular_full and r_end > ref_len
        reported_span = [r_start % ref_len, r_end % ref_len] if wraps_origin else [r_start, r_end]
        if (r_end - r_start) < body.min_aligned_bases:
            read_summaries.append({
                "name": entry.name,
                "source_sha256": source_sha,
                "raw_length": len(raw_calls),
                "trimmed_span": [trim_s, trim_e],
                "trimmed_length": len(trimmed_calls),
                "mean_trimmed_phred": mean_q,
                "status": "alignment_too_short",
                "orientation": aln_res["orientation"],
                "reference_span": reported_span,
                "wraps_origin": wraps_origin,
            })
            continue

        aligned_count += 1
        direction = aln_res["orientation"]
        oriented_phred = (
            (trimmed_phred if direction == "forward" else list(reversed(trimmed_phred)))
            if trimmed_phred is not None
            else [20] * len(trimmed_calls)
        )
        # Reconstruct aligned columns onto ref_slice indices (wrapping modulo ref_len on circular plasmids).
        aln_ref = aln["aligned_reference"]
        aln_read = aln["aligned_read_in_reference_direction"]
        if direction == "forward":
            read_cursor = aln["read_span"][0]
        else:
            read_cursor = len(trimmed_calls) - aln["read_span"][1]
        ref_cursor = r_start - body.start
        max_cursor = align_end - body.start

        seen_boundaries: set[int] = set()
        for k in range(max(0, ref_cursor) + 1, min(max_cursor, r_end - body.start)):
            bk = (k % ref_len) if circular_full else k
            if bk not in seen_boundaries:
                spanning_at_boundary[bk] += 1
                seen_boundaries.add(bk)

        seen_ref_pos: set[int] = set()
        col_idx = 0
        while col_idx < len(aln_ref):
            rb, qb = aln_ref[col_idx], aln_read[col_idx]
            if rb == "-":
                ins_bases = []
                ins_qs = []
                while col_idx < len(aln_ref) and aln_ref[col_idx] == "-":
                    ins_bases.append(aln_read[col_idx])
                    q_val = oriented_phred[read_cursor] if 0 <= read_cursor < len(oriented_phred) else 20
                    ins_qs.append(q_val)
                    read_cursor += 1
                    col_idx += 1
                ins_str = "".join(ins_bases)
                w = max(1.0, sum(ins_qs) / len(ins_qs))
                ins_idx = (ref_cursor % ref_len) if circular_full else ref_cursor
                if 0 <= ins_idx <= ref_len:
                    ins_weights[ins_idx][ins_str] += w
                    ins_readers[ins_idx][ins_str].append(entry.name)
                    ins_phreds[ins_idx][ins_str].append(round(w))
                continue

            in_bounds = (0 <= ref_cursor < max_cursor)
            idx = (ref_cursor % ref_len) if (circular_full and in_bounds) else ref_cursor
            if in_bounds and 0 <= idx < ref_len and idx not in seen_ref_pos:
                seen_ref_pos.add(idx)
                if direction == "forward":
                    fwd_depth[idx] += 1
                else:
                    rev_depth[idx] += 1
                if qb == "-":
                    q_left = oriented_phred[read_cursor - 1] if read_cursor - 1 >= 0 else 20
                    q_right = oriented_phred[read_cursor] if read_cursor < len(oriented_phred) else 20
                    q_val = round(0.5 * (q_left + q_right))
                    base_weights[idx]["-"] += max(1.0, float(q_val))
                    base_readers[idx]["-"].append(entry.name)
                    base_phreds[idx]["-"].append(q_val)
                else:
                    q_val = oriented_phred[read_cursor] if 0 <= read_cursor < len(oriented_phred) else 20
                    weight = max(1.0, float(q_val)) if qb in "ACGT" else 0.25
                    base_weights[idx][qb] += weight
                    base_readers[idx][qb].append(entry.name)
                    base_phreds[idx][qb].append(q_val)
                    read_cursor += 1
            elif qb != "-":
                read_cursor += 1
            ref_cursor += 1
            col_idx += 1

        read_summaries.append({
            "name": entry.name,
            "source_sha256": source_sha,
            "raw_length": len(raw_calls),
            "trimmed_span": [trim_s, trim_e],
            "trimmed_length": len(trimmed_calls),
            "mean_trimmed_phred": mean_q,
            "status": "aligned",
            "orientation": direction,
            "score": aln_res["score"],
            "reference_span": reported_span,
            "wraps_origin": wraps_origin,
            "read_span": aln["read_span"],
            "identity_fraction": round(aln["identity_fraction_alignment_columns"], 4),
            "difference_count": len(aln["differences"]),
        })

    # Precompute per-position consensus base calls and full substitution context for accurate multi-base codon annotation.
    pos_state: list[tuple[str, str, bool, list[tuple[str, float]]]] = []
    sub_ctx_chars = list(ref_slice)
    supported_ins_at: dict[int, tuple[str, list[str]]] = {}
    for pos in range(ref_len):
        if pos in ins_weights and spanning_at_boundary[pos] > 0:
            top_ins, _ = max(ins_weights[pos].items(), key=lambda kv: (kv[1], kv[0]))
            supporters = ins_readers[pos][top_ins]
            if len(supporters) > spanning_at_boundary[pos] / 2.0:
                supported_ins_at[pos] = (top_ins, supporters)
        total_d = fwd_depth[pos] + rev_depth[pos]
        if total_d == 0:
            pos_state.append(("uncovered", "N", False, []))
            continue
        ranked = sorted(base_weights[pos].items(), key=lambda kv: (-kv[1], kv[0]))
        top_sym, top_w = ranked[0]
        second_w = ranked[1][1] if len(ranked) > 1 else 0.0
        total_w = sum(base_weights[pos].values())
        if top_sym == "-" and top_w > 0.5 * total_w:
            pos_state.append(("deletion", "-", False, ranked))
            continue
        is_conflict = len(ranked) > 1 and second_w >= 0.35 * total_w and ranked[1][0] != top_sym
        called = "N" if (is_conflict or top_sym not in "ACGT") else top_sym
        if called in "ACGT":
            sub_ctx_chars[pos] = called
        pos_state.append(("base", called, is_conflict, ranked))

    consensus_sub_full = full_ref[:body.start] + "".join(sub_ctx_chars) + full_ref[end:]

    # Call quality-weighted consensus and aggregate variants (merging contiguous deletions and multi-base substitutions).
    consensus_chars: list[str] = []
    variants: list[dict] = []
    i = 0
    while i < ref_len:
        if i in supported_ins_at:
            top_ins, supporters = supported_ins_at[i]
            consensus_chars.append(top_ins)
            abs_pos = body.start + i
            cds_effects = _annotate_variant_on_cds(
                full_ref, abs_pos, abs_pos, top_ins, record.get("features", []), body.genetic_code
            )
            variants.append({
                "kind": "insertion",
                "reference_span": [abs_pos, abs_pos],
                "reference_base": "",
                "consensus_base": top_ins,
                "depth": spanning_at_boundary[i],
                "supporting_reads": supporters,
                "mean_phred": round(sum(ins_phreds[i][top_ins]) / len(ins_phreds[i][top_ins]), 1),
                "cds_effects": cds_effects,
            })

        st, called, is_conflict, ranked = pos_state[i]
        if st == "uncovered":
            consensus_chars.append("N")
            i += 1
            continue

        if st == "deletion":
            del_start = i
            del_supporters = set(base_readers[i]["-"])
            del_qs = list(base_phreds[i]["-"])
            while i < ref_len and pos_state[i][0] == "deletion" and (i == del_start or i not in supported_ins_at):
                del_supporters.update(base_readers[i]["-"])
                del_qs.extend(base_phreds[i]["-"])
                i += 1
            abs_s, abs_e = body.start + del_start, body.start + i
            cds_effects = _annotate_variant_on_cds(
                full_ref, abs_s, abs_e, "", record.get("features", []), body.genetic_code
            )
            variants.append({
                "kind": "deletion",
                "reference_span": [abs_s, abs_e],
                "reference_base": full_ref[abs_s:abs_e],
                "consensus_base": "",
                "depth": fwd_depth[del_start] + rev_depth[del_start],
                "forward_depth": fwd_depth[del_start],
                "reverse_depth": rev_depth[del_start],
                "supporting_reads": sorted(del_supporters),
                "mean_phred": round(sum(del_qs) / len(del_qs), 1) if del_qs else None,
                "cds_effects": cds_effects,
            })
            continue

        ref_base = ref_slice[i]
        if not is_conflict and called in "ACGT" and called != ref_base:
            # Merge contiguous confident substitutions into one MNV so codon-level effects (e.g. A2E) stay intact.
            sub_start = i
            sub_called: list[str] = []
            sub_supporters: set[str] = set()
            sub_qs: list[int] = []
            while (
                i < ref_len
                and (i == sub_start or i not in supported_ins_at)
                and pos_state[i][0] == "base"
                and not pos_state[i][2]
                and pos_state[i][1] in "ACGT"
                and pos_state[i][1] != ref_slice[i]
            ):
                b_call = pos_state[i][1]
                sub_called.append(b_call)
                consensus_chars.append(b_call)
                sub_supporters.update(base_readers[i].get(b_call, []))
                sub_qs.extend(base_phreds[i].get(b_call, []))
                i += 1
            abs_s, abs_e = body.start + sub_start, body.start + i
            sub_str = "".join(sub_called)
            cds_effects = _annotate_variant_on_cds(
                full_ref, abs_s, abs_e, sub_str, record.get("features", []), body.genetic_code,
                codon_context_seq=consensus_sub_full,
            )
            variants.append({
                "kind": "substitution",
                "reference_span": [abs_s, abs_e],
                "reference_base": full_ref[abs_s:abs_e],
                "consensus_base": sub_str,
                "depth": fwd_depth[sub_start] + rev_depth[sub_start],
                "forward_depth": fwd_depth[sub_start],
                "reverse_depth": rev_depth[sub_start],
                "supporting_reads": sorted(sub_supporters),
                "mean_phred": round(sum(sub_qs) / len(sub_qs), 1) if sub_qs else None,
                "allele_weights": {k: round(v, 1) for k, v in pos_state[sub_start][3]},
                "cds_effects": cds_effects,
            })
            continue

        consensus_chars.append(called)
        if called != ref_base:
            abs_pos = body.start + i
            top_sym = ranked[0][0]
            if is_conflict:
                supporters = sorted({r for sym, _ in ranked for r in base_readers[i].get(sym, [])})
                qs = [q for sym, _ in ranked for q in base_phreds[i].get(sym, [])]
            else:
                supporters = base_readers[i].get(top_sym, [])
                qs = base_phreds[i].get(top_sym, [])
            variants.append({
                "kind": "ambiguous_conflict" if is_conflict else "substitution",
                "reference_span": [abs_pos, abs_pos + 1],
                "reference_base": ref_base,
                "consensus_base": called,
                "depth": fwd_depth[i] + rev_depth[i],
                "forward_depth": fwd_depth[i],
                "reverse_depth": rev_depth[i],
                "supporting_reads": supporters,
                "mean_phred": round(sum(qs) / len(qs), 1) if qs else None,
                "allele_weights": {k: round(v, 1) for k, v in ranked},
                "cds_effects": [],
            })
        i += 1

    consensus_seq = "".join(consensus_chars)
    cov_intervals, cov_stats = _coverage_intervals(fwd_depth, rev_depth, body.start)
    protein_altering = sum(
        1 for v in variants
        if any(e["consequence"] not in {"silent"} for e in v.get("cds_effects", []))
    )

    return {
        "method": "sanger_multi_read_assembly_v1",
        "reference": {
            "project_id": record["project_id"],
            "sequence_id": record["id"],
            "name": record["name"],
            "revision": record["revision"],
            "sha256": record["sha256"],
            "interval": [body.start, end],
            "length_bp": ref_len,
        },
        "trimming": {"enabled": body.enable_trimming, "mott_error_cutoff": body.mott_error_cutoff},
        "read_count": len(body.reads),
        "aligned_read_count": aligned_count,
        "reads": read_summaries,
        "consensus_sequence": consensus_seq,
        "consensus_length_bp": len(consensus_seq),
        "consensus_sha256": sha256(consensus_seq),
        "coverage_summary": cov_stats,
        "coverage_intervals": cov_intervals,
        "variant_count": len(variants),
        "protein_altering_variant_count": protein_altering,
        "variants": variants,
        "limitations": ["NO_AUTOMATIC_CONSTRUCT_ACCEPTANCE", "QUALITY_TRIMMED_LOCAL_ALIGNMENT"],
        "validation": "not_assessed",
    }


@router.post("/quality/sanger/assemble")
def assemble(body: SangerAssemblyInput, request: Request):
    store = store_for(request)
    with store.tx() as db:
        reference = get_revision(db, body.sequence_id, body.revision, body.project_id)
    return assemble_reads(store, reference, body)


# ---------------------------------------------------------------------------
# Offline CRISPR Sanger Editing Efficiency Deconvolution (ICE / TIDE NNLS)
# ---------------------------------------------------------------------------

class CrisprEditInput(StrictModel):
    control_ab1_base64: str = Field(min_length=16, max_length=6_000_000)
    edited_ab1_base64: str = Field(min_length=16, max_length=6_000_000)
    guide_sequence: str = Field(min_length=17, max_length=25, pattern=r"^[ACGTUacgtu]+$")
    cut_offset_from_3p: int = Field(default=3, ge=0, le=12, description="Cleavage offset upstream from 3' end of guide (SpCas9=3).")
    max_indel_bp: int = Field(default=15, ge=3, le=30)
    enable_trimming: bool = True
    mott_error_cutoff: float = Field(default=0.05, gt=0.0001, le=0.5)
    alignment_window_bp: int = Field(default=40, ge=15, le=200)
    decomposition_window_bp: int = Field(default=80, ge=20, le=250)

    @model_validator(mode="after")
    def normalize_rna_guide(self):
        # Accept RNA spacer notation (U/u) copied from sgRNA papers/orders and convert U -> T for trace alignment.
        self.guide_sequence = self.guide_sequence.strip().upper().replace("U", "T")
        return self


def _nnls_lawson_hanson(design: np.ndarray, target: np.ndarray, *, tol: float = 1e-10) -> np.ndarray:
    """Exact deterministic Lawson-Hanson active-set non-negative least squares (zero SciPy dependency)."""
    _m, n = design.shape
    passive = np.zeros(n, dtype=bool)
    x = np.zeros(n, dtype=float)
    max_outer = 6 * n + 20
    for _ in range(max_outer):
        grad = design.T @ (target - design @ x)
        if np.all(passive):
            break
        masked_grad = np.where(passive, -np.inf, grad)
        best_idx = int(np.argmax(masked_grad))
        if masked_grad[best_idx] <= tol:
            break
        passive[best_idx] = True
        for _ in range(max_outer):
            p_cols = design[:, passive]
            s_p, *_ = np.linalg.lstsq(p_cols, target, rcond=None)
            s = np.zeros(n, dtype=float)
            s[passive] = s_p
            if np.all(s[passive] > tol):
                x = s
                break
            neg_mask = passive & (s <= tol)
            denom = x[neg_mask] - s[neg_mask]
            ratios = np.where(denom > 0, x[neg_mask] / denom, 0.0)
            alpha = float(np.min(ratios)) if ratios.size else 0.0
            x = x + alpha * (s - x)
            passive[passive & (x <= tol)] = False
    return np.maximum(x, 0.0)


def _trace_channel_matrix(trace_obj: dict) -> np.ndarray:
    """Build an (N_bases, 4) L1-normalized ACGT peak intensity matrix from a parsed ABIF trace."""
    peaks = trace_obj["peak_locations"]
    channels = trace_obj["channels"]
    sample_count = int(trace_obj["sample_count"])
    mat = np.zeros((len(peaks), 4), dtype=float)
    for i, pk in enumerate(peaks):
        lo = max(0, pk - 1)
        hi = min(sample_count, pk + 2)
        vec = np.array([max(0.0, float(max(channels[b][lo:hi]))) for b in ("A", "C", "G", "T")], dtype=float)
        tot = float(vec.sum())
        mat[i] = (vec / tot) if tot > 0.0 else np.full(4, 0.25)
    return mat


def _find_guide_in_control(ctrl_seq: str, guide: str) -> tuple[int, int, Literal[1, -1]]:
    """Locate guide spacer (exact, else <=1 mismatch) on forward or reverse strand of control trace."""
    g = guide.upper()
    g_rc = reverse_complement(g)
    guide_variants: tuple[tuple[Literal[1, -1], str], ...] = ((1, g), (-1, g_rc))
    for strand, motif in guide_variants:
        pos = ctrl_seq.find(motif)
        if pos != -1:
            return pos, pos + len(motif), strand
    # Fallback: allow at most 1 mismatch in case of a single noisy call in the guide region
    glen = len(g)
    best: tuple[int, int, Literal[1, -1]] | None = None
    for strand, motif in guide_variants:
        for pos in range(len(ctrl_seq) - glen + 1):
            mm = sum(a != b for a, b in zip(ctrl_seq[pos:pos + glen], motif))
            if mm <= 1:
                best = (pos, pos + glen, strand)
                break
        if best is not None:
            return best
    raise ApiError(
        422,
        "GUIDE_NOT_FOUND_IN_CONTROL",
        "Guide spacer sequence was not found in the trimmed wild-type control Sanger trace.",
    )


def analyze_crispr_editing(body: CrisprEditInput) -> dict:
    """Estimate CRISPR indel spectrum and editing efficiency from paired WT + edited .ab1 traces (ICE/TIDE NNLS)."""
    try:
        ctrl_raw = base64.b64decode(body.control_ab1_base64, validate=True)
        edit_raw = base64.b64decode(body.edited_ab1_base64, validate=True)
    except ValueError as exc:
        raise ApiError(422, "INVALID_BASE64", "Invalid base64 payload for control or edited AB1 file.") from exc

    ctrl_trace = parse_trace(ctrl_raw)
    edit_trace = parse_trace(edit_raw)
    ctrl_mat_full = _trace_channel_matrix(ctrl_trace)
    edit_mat_full = _trace_channel_matrix(edit_trace)

    if body.enable_trimming and ctrl_trace["phred"] is not None:
        ctrl_seq, _cq, c_s, c_e = mott_trim(ctrl_trace["base_calls"], ctrl_trace["phred"], error_cutoff=body.mott_error_cutoff)
    else:
        ctrl_seq, c_s, c_e = ctrl_trace["base_calls"], 0, len(ctrl_trace["base_calls"])
    if body.enable_trimming and edit_trace["phred"] is not None:
        edit_seq, _eq, e_s, e_e = mott_trim(edit_trace["base_calls"], edit_trace["phred"], error_cutoff=body.mott_error_cutoff)
    else:
        edit_seq, e_s, e_e = edit_trace["base_calls"], 0, len(edit_trace["base_calls"])

    if len(ctrl_seq) < 40 or len(edit_seq) < 40:
        raise ApiError(422, "TRACE_TOO_SHORT_AFTER_TRIMMING", "Trimmed control and edited reads must each have at least 40 bases.")

    ctrl_mat = ctrl_mat_full[c_s:c_e]
    edit_mat = edit_mat_full[e_s:e_e]

    g_start, g_end, g_strand = _find_guide_in_control(ctrl_seq, body.guide_sequence)
    cut_pos = (g_end - body.cut_offset_from_3p) if g_strand == 1 else (g_start + body.cut_offset_from_3p)

    # Align the unedited upstream region of control against edited trace (auto-orienting reverse edited reads).
    aln_end = max(15, cut_pos - 6)
    aln_start = max(0, aln_end - body.alignment_window_bp)
    upstream_ctrl = ctrl_seq[aln_start:aln_end]
    if len(upstream_ctrl) < 12:
        raise ApiError(422, "INSUFFICIENT_UPSTREAM_WINDOW", "Cut site is too close to the 5' start of the trimmed control read.")

    aligner = local_aligner()
    fwd_score = aligner.score(edit_seq, upstream_ctrl)
    rev_edit_seq = reverse_complement(edit_seq)
    rev_score = aligner.score(rev_edit_seq, upstream_ctrl)
    if max(fwd_score, rev_score) <= 0:
        raise ApiError(422, "UPSTREAM_ALIGNMENT_FAILED", "Could not align edited trace upstream of the CRISPR cut site.")
    if rev_score > fwd_score:
        edit_orientation = "reverse"
        edit_seq = rev_edit_seq
        # Reverse row order and complement ACGT channels (A<->T index 0<->3, C<->G index 1<->2).
        edit_mat = edit_mat[::-1][:, [3, 2, 1, 0]]
    else:
        edit_orientation = "forward"

    best_aln = next(iter(aligner.align(edit_seq, upstream_ctrl)))
    e_aln_start = int(best_aln.coordinates[0, 0])
    c_aln_rel = int(best_aln.coordinates[1, 0])
    # Coordinate mapping: edit_idx = ctrl_idx + offset_shift
    offset_shift = e_aln_start - (aln_start + c_aln_rel)

    # Measure upstream baseline discordance before cut site.
    up_disc: list[float] = []
    for ci in range(aln_start, aln_end):
        ei = ci + offset_shift
        if 0 <= ei < len(edit_mat):
            up_disc.append(float(0.5 * np.abs(edit_mat[ei] - ctrl_mat[ci]).sum()))
    upstream_discordance = round(float(np.mean(up_disc)), 4) if up_disc else 0.0

    # Define downstream decomposition window starting safely after the cut site.
    max_k = body.max_indel_bp
    win_start = cut_pos + 3
    max_valid_ctrl_end = len(ctrl_mat) - max_k
    max_valid_edit_end = len(edit_mat) - offset_shift
    win_end = min(win_start + body.decomposition_window_bp, max_valid_ctrl_end, max_valid_edit_end)
    if win_end - win_start < 15:
        # Shrink effective max_indel if read ends early
        avail = min(len(ctrl_mat) - win_start, len(edit_mat) - offset_shift - win_start)
        if avail < 18:
            raise ApiError(
                422,
                "INSUFFICIENT_DOWNSTREAM_WINDOW",
                "Downstream trace past the CRISPR cut site is too short for indel decomposition (need >= 18 bp).",
            )
        max_k = max(3, min(max_k, avail // 3))
        win_end = min(win_start + body.decomposition_window_bp, len(ctrl_mat) - max_k, len(edit_mat) - offset_shift)

    win_len = win_end - win_start
    indel_sizes = list(range(-max_k, max_k + 1))
    design = np.zeros((win_len * 4, len(indel_sizes)), dtype=float)
    y = np.zeros(win_len * 4, dtype=float)
    down_disc: list[float] = []

    for r_idx, ci in enumerate(range(win_start, win_end)):
        ei = ci + offset_shift
        e_vec = edit_mat[ei]
        y[r_idx * 4:(r_idx + 1) * 4] = e_vec
        down_disc.append(float(0.5 * np.abs(e_vec - ctrl_mat[ci]).sum()))
        for col_idx, k in enumerate(indel_sizes):
            if k == 0:
                src_vec = ctrl_mat[ci]
            elif k < 0:
                # Deletion of |k| bp shifts downstream WT sequence leftward by |k|
                src_idx = ci - k
                src_vec = ctrl_mat[src_idx] if 0 <= src_idx < len(ctrl_mat) else np.full(4, 0.25)
            else:
                # Insertion of k bp shifts downstream WT sequence rightward by k; inserted positions use uniform prior
                src_idx = ci - k
                src_vec = ctrl_mat[src_idx] if src_idx >= cut_pos and src_idx < len(ctrl_mat) else np.full(4, 0.25)
            design[r_idx * 4:(r_idx + 1) * 4, col_idx] = src_vec

    raw_beta = _nnls_lawson_hanson(design, y)
    y_pred = design @ raw_beta
    ss_res = float(np.sum((y - y_pred) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r_squared = round(max(0.0, 1.0 - ss_res / ss_tot), 4) if ss_tot > 1e-12 else 0.0

    beta_sum = float(np.sum(raw_beta))
    fractions = (raw_beta / beta_sum) if beta_sum > 1e-12 else np.zeros_like(raw_beta)

    wt_col = indel_sizes.index(0)
    wt_fraction = float(fractions[wt_col])
    editing_eff = round(max(0.0, min(100.0, (1.0 - wt_fraction) * 100.0)), 2)
    frameshift_eff = round(
        sum(float(fractions[idx]) for idx, k in enumerate(indel_sizes) if k != 0 and (k % 3) != 0) * 100.0,
        2,
    )
    in_frame_eff = round(
        sum(float(fractions[idx]) for idx, k in enumerate(indel_sizes) if k != 0 and (k % 3) == 0) * 100.0,
        2,
    )

    spectrum = [
        {
            "indel_bp": k,
            "fraction": round(float(fractions[idx]), 4),
            "percent": round(float(fractions[idx]) * 100.0, 2),
            "is_frameshift": (k != 0 and (k % 3) != 0),
        }
        for idx, k in enumerate(indel_sizes)
        if fractions[idx] >= 0.005 or k == 0
    ]
    spectrum.sort(key=lambda item: (-item["fraction"], abs(item["indel_bp"])))

    warnings: list[str] = ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    if r_squared < 0.75:
        warnings.append("LOW_MODEL_FIT_R2_CHECK_TRACE_QUALITY")
    if upstream_discordance > 0.15:
        warnings.append("HIGH_UPSTREAM_TRACE_DISCORDANCE")

    return {
        "method": "crispr_sanger_ice_nnls_v1",
        "control_sha256": ctrl_trace["source_sha256"],
        "edited_sha256": edit_trace["source_sha256"],
        "edited_orientation": edit_orientation,
        "guide_sequence": body.guide_sequence.upper(),
        "guide_strand_in_control": g_strand,
        "guide_interval_in_trimmed_control": [g_start, g_end],
        "predicted_cut_position_in_trimmed_control": cut_pos,
        "alignment_window": [aln_start, aln_end],
        "decomposition_window": [win_start, win_end],
        "max_indel_evaluated_bp": max_k,
        "model_fit_r_squared": r_squared,
        "wild_type_percent": round(wt_fraction * 100.0, 2),
        "editing_efficiency_percent": editing_eff,
        "knockout_frameshift_percent": frameshift_eff,
        "in_frame_indel_percent": in_frame_eff,
        "upstream_mean_discordance": upstream_discordance,
        "downstream_mean_discordance": round(float(np.mean(down_disc)), 4) if down_disc else 0.0,
        "indel_distribution": spectrum,
        "warnings": warnings,
        "limitations": [
            "IN_SILICO_SANGER_DECONVOLUTION_APPROXIMATION",
            "REQUIRES_HIGH_QUALITY_WT_CONTROL_TRACE",
            "LARGE_INDELS_BEYOND_WINDOW_UNRESOLVED",
            "EXPERIMENTAL_NGS_OR_CLONE_VALIDATION_RECOMMENDED",
        ],
        "validation": "untested",
    }


@router.post("/quality/sanger/crispr-edit")
def crispr_edit_deconvolution(body: CrisprEditInput):
    return analyze_crispr_editing(body)
