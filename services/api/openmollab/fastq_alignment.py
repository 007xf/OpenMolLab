"""Local minimap2 short-read mapping and conservative fragment counting."""
from __future__ import annotations

import gzip
import io
import os
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zlib import error as ZlibError

from .fastq_qc import ALLOWED_BASES, Record, Source, records
from .local_cli import read_bounded
from .storage import ApiError

VERSION = "fastq_alignment_v1"
REFERENCE_LIMIT = 128 * 1024 * 1024
BED_LIMIT = 16 * 1024 * 1024
MAX_FEATURES = 100_000
MAX_RECORDS = 2_000_000
MAX_CONTIGS = 10_000
MIN_QUERY_COVERAGE = .80
_NAME = re.compile(r"[!-~]{1,200}")


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_FASTQ_ALIGNMENT", message)


def read_source(path: Path, limit: int, role: str, fmt: str) -> tuple[bytes, dict]:
    """Read a bounded plain or gzip source and fingerprint its exact original bytes."""
    raw = read_bounded(path, limit)
    if not raw:
        raise invalid(f"The selected {role} file is empty.")
    result: dict[str, Any] = {"role": role, "filename": path.name, "bytes": len(raw), "sha256": sha256(raw).hexdigest(), "format": fmt}
    if not raw.startswith(b"\x1f\x8b"):
        return raw, result
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as source:
            data = source.read(limit + 1)
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid(f"The {role} gzip file is corrupt or truncated.") from None
    if len(data) > limit:
        raise ApiError(413, "ALIGNMENT_INPUT_LIMIT", f"The decompressed {role} exceeds its input limit.")
    result["format"] += ".gz"
    return data, result


def _reference(data: bytes, out: Path) -> dict[str, int]:
    lengths: dict[str, int] = {}
    name = None
    with out.open("wb") as target:
        for number, line in enumerate(io.BytesIO(data), 1):
            line = line.strip()
            if not line:
                continue
            if line.startswith(b">"):
                if name is not None and not lengths[name]:
                    raise invalid(f"Empty reference contig before line {number}.")
                fields = line[1:].split(maxsplit=1)
                name = fields[0].decode("ascii", errors="replace") if fields else ""
                if not _NAME.fullmatch(name) or name in lengths or name in {"*", "="}:
                    raise invalid(f"Missing, invalid or duplicate reference contig ID at line {number}.")
                if len(lengths) == MAX_CONTIGS:
                    raise ApiError(413, "ALIGNMENT_INPUT_LIMIT", "Too many reference contigs.")
                lengths[name] = 0
                target.write(f">{name}\n".encode("ascii"))
            else:
                seq = line.upper()
                if name is None or seq.translate(None, ALLOWED_BASES):
                    raise invalid(f"Expected a valid DNA FASTA reference at line {number}.")
                lengths[name] += len(seq)
                # Normalize input before indexing while leaving the source fingerprint unchanged.
                for i in range(0,len(seq),4096):
                    target.write(seq[i:i + 4096] + b"\n")
    if name is None or not lengths[name]:
        raise invalid("Provide at least one nonempty FASTA reference contig.")
    return lengths


@dataclass(frozen=True)
class Feature:
    start: int
    end: int
    name: str


class FeatureIndex:
    def __init__(self, raw: bytes, lengths: dict[str, int]):
        intervals: dict[str, list[Feature]] = defaultdict(list)
        self.identities: dict[str, str] = {}
        interval_count = 0
        try:
            data = raw.decode("utf-8")
        except UnicodeError:
            raise invalid("Features must be a UTF-8 BED file.") from None
        for line_no, line in enumerate(io.StringIO(data), 1):
            if not line.strip() or line.startswith("#"):
                continue
            columns = line.rstrip("\r\n").split("\t")
            if len(columns) not in {4, 5, 6}:
                raise invalid(f"Expected BED4, BED5 or BED6 at line {line_no}.")
            contig, start, end, name = columns[:4]
            if (contig not in lengths or not _NAME.fullmatch(name)
                    or not re.fullmatch(r"[0-9]{1,12}", start) or not re.fullmatch(r"[0-9]{1,12}", end)):
                raise invalid(f"Invalid reference, feature ID or BED coordinates at line {line_no}.")
            lo, hi = int(start), int(end)
            if not 0 <= lo < hi <= lengths[contig] or self.identities.setdefault(name, contig) != contig:
                raise invalid(f"BED coordinates are outside their reference or feature IDs cross references at line {line_no}.")
            interval_count += 1
            if interval_count > MAX_FEATURES:
                raise ApiError(413, "ALIGNMENT_INPUT_LIMIT", "BED exceeds the 100,000 interval limit.")
            intervals[contig].append(Feature(lo, hi, name))
        if not intervals:
            raise invalid("BED must declare at least one feature interval.")
        self.index: dict[str, tuple[list[Feature], list[int], list[int]]] = {}
        for contig, content in intervals.items():
            ordered = sorted(content, key=lambda item: item.start)
            previous_end = 0
            prefix_ends = []
            for item in ordered:
                previous_end = max(previous_end, item.end)
                prefix_ends.append(previous_end)
            self.index[contig] = (ordered, [item.start for item in ordered], prefix_ends)

    def overlaps(self, hit) -> set[str]:
        region = self.index.get(hit.ctg)
        if region is None:
            return set()
        ordered, starts, prefix_ends = region
        offset = hit.r_st
        names = set()
        for width, cigar_op in hit.cigar or []:
            if cigar_op in (0, 7, 8):  # M, =, X
                limit = offset + width
                idx = bisect_left(starts, limit) - 1
                while idx >= 0 and prefix_ends[idx] > offset:
                    item = ordered[idx]
                    if item.end > offset:
                        names.add(item.name)
                        if len(names) > 1:
                            return names
                    idx -= 1
                offset = limit
            elif cigar_op in (2, 3):  # D, N consume reference but carry no read base.
                offset += width
        return names


def _hit(index, record: Record, min_mapq: int) -> tuple[str, Any]:
    if len(record.bases) > 10_000:
        raise invalid("The short-read mapper accepts reads of at most 10,000 bases.")
    hits = [hit for hit in index.map(record.bases.decode("ascii"))
            if hit.q_en - hit.q_st >= MIN_QUERY_COVERAGE * len(record.bases)]
    if not hits:
        return "unmapped", None
    primary = [hit for hit in hits if hit.is_primary]
    if len(primary) != 1:
        return "ambiguous", None
    chosen = primary[0]
    if chosen.mapq == 0:
        return "ambiguous", chosen
    if chosen.mapq < min_mapq:
        return "low_mapq", chosen
    return "mapped", chosen


def classify_fragment(calls: list[tuple[str, Any]], max_fragment_bases: int) -> str:
    """Classify one mapped read or an inward-facing pair before feature assignment."""
    flags = {code for code, _ in calls}
    if "ambiguous" in flags:
        return "ambiguous"
    if "low_mapq" in flags:
        return "low_mapq"
    if "unmapped" in flags:
        return "partially_mapped" if "mapped" in flags else "unmapped"
    if len(calls) == 2:
        forward, reverse = sorted((hit for _, hit in calls), key=lambda hit: -hit.strand)
        span = max(forward.r_en, reverse.r_en) - min(forward.r_st, reverse.r_st)
        if (forward.ctg != reverse.ctg or (forward.strand, reverse.strand) != (1, -1)
                or forward.r_st > reverse.r_st or span > max_fragment_bases):
            return "discordant_pair"
    return "counted"


def _feature_assignment(calls: list[tuple[str, Any]], features: FeatureIndex | None) -> tuple[str, str | None]:
    if features is None:
        return "not_requested", None
    names = set()
    for _, hit in calls:
        names.update(features.overlaps(hit))
    if len(names) == 1:
        return "assigned", names.pop()
    return ("ambiguous_overlap" if names else "no_overlap"), None


def _alignment_record(fragment: int, record: Record, mate: int | None, status: str, hit, feature_id: str | None) -> dict:
    name = record.identifier.decode("ascii")
    if len(name) > 200:
        name = name[:159] + "...sha256:" + sha256(record.identifier).hexdigest()[:28]
    return {
        "fragment_index": fragment, "read_name": name, "mate": mate, "fragment_status": status,
        "contig": hit.ctg if hit is not None else None, "start": hit.r_st if hit is not None else None,
        "end": hit.r_en if hit is not None else None, "strand": None if hit is None else "+" if hit.strand == 1 else "-",
        "mapq": hit.mapq if hit is not None else None, "cigar": hit.cigar_str if hit is not None else None,
        "feature_id": feature_id,
    }


def analyze(path: Path, reference: Path, mate_path: Path | None = None, features_path: Path | None = None, *,
            phred_offset: int = 33, min_mapq: int = 20, max_fragment_bases: int = 1000,
            max_alignment_rows: int = 10_000) -> dict:
    if (phred_offset not in (33,64) or type(min_mapq) is not int or not 1 <= min_mapq <= 60
            or type(max_fragment_bases) is not int or not 1 <= max_fragment_bases <= 50_000
            or type(max_alignment_rows) is not int or not 0 <= max_alignment_rows <= 20_000):
        raise invalid("Invalid Phred offset, MAPQ threshold, maximum fragment span, or export row limit.")
    try:
        import mappy
    except ImportError:
        raise ApiError(503, "ALIGNER_UNAVAILABLE", "The local mappy alignment engine is unavailable.") from None
    ref_data, ref_source = read_source(reference, REFERENCE_LIMIT, "reference", "fasta")
    feature_source = None
    feature_data = None
    if features_path is not None:
        feature_data, feature_source = read_source(features_path, BED_LIMIT, "features", "bed")
    states: Counter[str] = Counter()
    count_by_contig: Counter[str] = Counter()
    feature_states: Counter[str] = Counter()
    count_by_feature: Counter[str] = Counter()
    alignments: list[dict] = []
    paths = [path] if mate_path is None else [path,mate_path]
    roles = ["read"] if mate_path is None else ["read1","read2"]
    try:
        with TemporaryDirectory(prefix="openmollab-align-") as temporary, ExitStack() as stack:
            local_reference = Path(temporary) / "reference.fa"
            lengths = _reference(ref_data, local_reference)
            indexed_features = FeatureIndex(feature_data, lengths) if feature_data is not None else None
            aligner = mappy.Aligner(str(local_reference), preset="sr", best_n=5, n_threads=1)
            if not aligner:
                raise invalid("Could not index the selected FASTA reference.")
            readers = [Source(item, stack) for item in paths]
            if len(readers) == 2 and os.path.samestat(readers[0].initial, readers[1].initial):
                raise invalid("Mate paths point to the same file.")
            streams = [records(source, phred_offset) for source in readers]
            fragments = 0
            for fragments, pair in enumerate(zip_longest(*streams), 1):
                if fragments > MAX_RECORDS:
                    raise ApiError(413, "ALIGNMENT_INPUT_LIMIT", "This mapper processes up to two million reads or read pairs per analysis.")
                reads = [item for item in pair if item is not None]
                if len(reads) != len(readers):
                    raise invalid(f"Mate files have unequal read counts at pair {fragments}.")
                if len(reads) == 2 and (
                    reads[0].identifier != reads[1].identifier or reads[0].mate not in (None, 1)
                    or reads[1].mate not in (None, 2)
                ):
                    raise invalid(f"Mate IDs or orientation disagree at pair {fragments}.")
                calls = [_hit(aligner, read, min_mapq) for read in reads]
                status = classify_fragment(calls, max_fragment_bases)
                states[status] += 1
                feature_id = None
                if status == "counted":
                    count_by_contig[calls[0][1].ctg] += 1
                    assignment, feature_id = _feature_assignment(calls, indexed_features)
                    feature_states[assignment] += 1
                    if feature_id is not None:
                        count_by_feature[feature_id] += 1
                if len(alignments) + len(reads) <= max_alignment_rows:
                    for mate, (read, (_, hit)) in enumerate(zip(reads, calls, strict=True), 1):
                        alignments.append(_alignment_record(fragments, read, mate if len(reads) == 2 else None,
                                                            status, hit, feature_id))
            if not fragments:
                raise invalid("FASTQ contains no reads.")
            sources = [item.provenance(role) for item, role in zip(readers, roles, strict=True)]
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid("FASTQ gzip is corrupt or truncated.") from None
    sources.append(ref_source)
    if feature_source is not None:
        sources.append(feature_source)
    total_reads = fragments * len(paths)
    truncated = len(alignments) != total_reads
    contig_counts = [{"contig": name, "reference_length": length, "fragment_count": count_by_contig[name]}
                     for name, length in lengths.items()]
    feature_counts = [{"feature_id": name, "contig": contig, "fragment_count": count_by_feature[name]}
                      for name, contig in sorted(indexed_features.identities.items())] if indexed_features else []
    return {
        "status": "alignment_complete", "validation": "not_assessed", "analysis_version": VERSION,
        "layout": "paired_end" if mate_path is not None else "single_end",
        "engine": {"name": "minimap2", "version": mappy.__version__, "preset": "sr"},
        "analysis_options": {"phred_offset": phred_offset, "min_mapq": min_mapq,
                             "max_fragment_bases": max_fragment_bases, "max_alignment_rows": max_alignment_rows},
        "sources": sources,
        "summary": {"fragment_count": fragments, "read_count": total_reads, "counted_fragments": states["counted"],
                    "fragment_statuses": dict(states), "feature_statuses": dict(feature_states),
                    "alignment_rows": len(alignments), "alignment_rows_truncated": truncated},
        "contig_counts": contig_counts, "feature_counts": feature_counts, "alignments": alignments,
        "warnings": ["ALIGNMENT_ROWS_TRUNCATED"] if truncated else [],
        "limitations": [
            "Unspliced reference alignment using minimap2 sr and at least 80% query coverage.",
            "Paired-end counts require two independently accepted, inward-facing alignments on the same contig.",
            "A counted fragment contributes to one contig and at most one feature. BED features are counted without strand filtering.",
            "Tabular alignment evidence uses zero-based half-open coordinates; counts include all fragments even if row export is limited.",
        ],
    }
