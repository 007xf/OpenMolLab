"""Estimate bulk RNA transcript abundance from local FASTQ and a mature transcriptome."""
from __future__ import annotations

import gzip
import os
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack
from itertools import chain, islice, repeat, zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple
from zlib import error as ZlibError

import numpy as np

from .fastq_qc import Record, Source, records
from .single_cell_umi import (
    MAX_MAP_BYTES,
    MAX_TRANSCRIPTOME_BYTES,
    Input,
    snapshot_reference,
    transcript_mapping,
)
from .storage import ApiError

VERSION = "rna_transcript_quant_v1"
MAX_REPORTED_HITS = 51
MAX_READ_BASES = 10_000
MAX_CLASS_MEMBERSHIPS = 2_000_000
MAX_EM_ITERATIONS = 500
EM_TOLERANCE = 1e-5
MIN_QUERY_COVERAGE = 0.80
MIN_IDENTITY = 0.90
STRANDS = {"unstranded": 0, "forward": 1, "reverse": -1}


class Hit(NamedTuple):
    target: int
    strand: int
    start: int
    end: int
    mapq: int


def _invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_TRANSCRIPT_QUANT", message)


def _fragments(first: Source, second: Source | None, offset: int) -> Iterator[tuple[Record, Record | None]]:
    if second is None:
        mate = None
        for read in records(first, offset):
            if mate is not None and read.mate not in (None, mate):
                raise _invalid("Single-end input contains both mate roles. Supply separate paired FASTQ files.")
            mate = mate or read.mate
            yield read, None
        return
    mates = zip_longest(records(first, offset), records(second, offset))
    for number, (r1, r2) in enumerate(mates, 1):
        if (r1 is None or r2 is None or r1.identifier != r2.identifier
                or r1.mate not in (None, 1) or r2.mate not in (None, 2)):
            raise _invalid(f"Read IDs, counts or mate roles disagree at pair {number}.")
        yield r1, r2


def _align(index: Any, buffer: Any, read: Record, ordinals: dict[str, int], strand: int) -> tuple[str, list[Hit]]:
    if len(read.bases) > MAX_READ_BASES:
        raise _invalid(f"The transcript quantifier accepts reads of at most {MAX_READ_BASES:,} bases.")
    raw = list(islice(index.map(read.bases, buf=buffer), MAX_REPORTED_HITS))
    if len(raw) >= MAX_REPORTED_HITS:
        return "alignment_cap", []
    candidates = [hit for hit in raw if hit.blen > 0 and hit.q_en - hit.q_st >= MIN_QUERY_COVERAGE * len(read.bases)
                  and hit.mlen >= MIN_IDENTITY * hit.blen]
    if not candidates:
        return "unmapped", []
    candidates = [hit for hit in candidates if not strand or hit.strand == strand]
    if not candidates:
        return "wrong_strand", []
    best_score = max(hit.q_en - hit.q_st - hit.NM for hit in candidates)
    return "mapped", [Hit(ordinals[hit.ctg], hit.strand, hit.r_st, hit.r_en, hit.mapq) for hit in candidates
                      if hit.q_en - hit.q_st - hit.NM == best_score]


def _compatible(
    first: list[Hit], second: list[Hit] | None, min_mapq: int, max_fragment_bases: int,
) -> tuple[str, tuple[int, ...], int | None]:
    if second is None:
        targets = tuple(sorted({hit.target for hit in first}))
        if len(targets) == 1 and max(hit.mapq for hit in first) < min_mapq:
            return "low_mapq", (), None
        return ("unique" if len(targets) == 1 else "multiple"), targets, None

    first_ambiguous = len({hit.target for hit in first}) > 1
    second_ambiguous = len({hit.target for hit in second}) > 1
    second_by_target = defaultdict(list)
    for hit in second:
        second_by_target[hit.target].append(hit)
    pairs = set()
    spans = set()
    quality_passes = False
    for left in first:
        for right in second_by_target[left.target]:
            if left.strand == right.strand:
                continue
            forward, reverse = (left, right) if left.strand == 1 else (right, left)
            span = reverse.end - forward.start
            if forward.start > reverse.start or forward.end > reverse.end or span > max_fragment_bases:
                continue
            pairs.add(left.target)
            spans.add(span)
            quality_passes |= ((first_ambiguous or left.mapq >= min_mapq)
                               and (second_ambiguous or right.mapq >= min_mapq))
    if not pairs:
        return "discordant", (), None
    if len(pairs) == 1 and not quality_passes:
        return "low_mapq", (), None
    return (("unique" if len(pairs) == 1 else "multiple"), tuple(sorted(pairs)),
            next(iter(spans)) if len(spans) == 1 else None)


def _map_fragments(
    index: Any, buffer: Any, first: Source, second: Source | None, ordinals: dict[str, int],
    phred_offset: int, strand: int, min_mapq: int, max_fragment_bases: int,
) -> tuple[Counter[tuple[int, ...]], Counter[str], int, int, int]:
    classes: Counter[tuple[int, ...]] = Counter()
    statuses: Counter[str] = Counter()
    length_total = length_observations = read_length_total = memberships = 0
    for r1, r2 in _fragments(first, second, phred_offset):
        first_status, first_hits = _align(index, buffer, r1, ordinals, strand)
        second_status, second_hits = _align(index, buffer, r2, ordinals, -strand) if r2 else ("mapped", None)
        failed = {first_status, second_status} - {"mapped"}
        if failed:
            reason = next(reason for reason in ("alignment_cap", "unmapped", "wrong_strand") if reason in failed)
            statuses[reason] += 1
            continue
        status, targets, span = _compatible(first_hits, second_hits, min_mapq, max_fragment_bases)
        statuses[status] += 1
        if not targets:
            continue
        if targets not in classes:
            memberships += len(targets)
            if memberships > MAX_CLASS_MEMBERSHIPS:
                raise ApiError(413, "TRANSCRIPT_QUANT_CLASS_LIMIT",
                               "Observed transcript compatibility classes exceed the in-memory limit.")
        classes[targets] += 1
        read_length_total += max(len(r1.bases), len(r2.bases) if r2 else 0)
        if span is not None:
            length_total += span
            length_observations += 1
    if not statuses:
        raise _invalid("Provide FASTQ containing at least one fragment.")
    return classes, statuses, length_total, length_observations, read_length_total


def _em(
    classes: Counter[tuple[int, ...]], effective: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int, bool]:
    size = len(effective)
    unique = np.zeros(size, dtype=np.int64)
    shared = []
    for targets, count in sorted(classes.items()):
        if len(targets) == 1:
            unique[targets[0]] = count
        else:
            shared.append((targets, count))
    if not shared:
        return unique.astype(float), unique, 0, True

    class_counts = np.fromiter((count for _, count in shared), dtype=np.float64, count=len(shared))
    members = np.fromiter(chain.from_iterable(targets for targets, _ in shared), dtype=np.intp)
    class_indices = np.fromiter(chain.from_iterable(repeat(i, len(targets)) for i, (targets, _) in enumerate(shared)),
                                dtype=np.intp, count=len(members))
    active = np.bincount(members, minlength=size) > 0
    # Equal start rates for compatible transcripts avoid inventing distinctions where the data have none.
    estimates = np.maximum(unique, np.where(active, effective, 0))
    for iteration in range(1, MAX_EM_ITERATIONS + 1):
        rates = (estimates / effective)[members]
        totals = np.bincount(class_indices, weights=rates, minlength=len(shared))
        weights = rates * (class_counts / totals)[class_indices]
        updated = unique + np.bincount(members, weights=weights, minlength=size)
        if np.max(np.abs(updated - estimates) / np.maximum(1.0, updated)) <= EM_TOLERANCE:
            return updated, unique, iteration, True
        estimates = updated
    return estimates, unique, MAX_EM_ITERATIONS, False


def _tables(
    ordinals: dict[str, int], lengths: np.ndarray, effective: np.ndarray, estimates: np.ndarray,
    unique: np.ndarray, target_genes: dict[str, int], genes: list[tuple[str, str]],
) -> tuple[list[dict], list[dict]]:
    rates = estimates / effective
    total_rate = rates.sum()
    tpm = rates * (1_000_000 / total_rate) if total_rate else rates
    gene_counts = np.zeros(len(genes), dtype=float)
    gene_tpm = np.zeros_like(gene_counts)
    rows = []
    for identifier, ordinal in ordinals.items():
        gene = target_genes[identifier] - 1
        gene_counts[gene] += estimates[ordinal]
        gene_tpm[gene] += tpm[ordinal]
        rows.append({"transcript_id": identifier, "gene_id": genes[gene][0], "gene_name": genes[gene][1],
                     "transcript_length": int(lengths[ordinal]), "effective_length": float(effective[ordinal]),
                     "estimated_fragments": float(estimates[ordinal]), "tpm": float(tpm[ordinal]),
                     "unique_fragments": int(unique[ordinal]), "identifiable": bool(unique[ordinal])})
    gene_rows = [{"gene_id": identifier, "gene_name": label, "estimated_fragments": float(gene_counts[i]),
                  "tpm": float(gene_tpm[i])} for i, (identifier, label) in enumerate(genes)]
    return rows, gene_rows


def analyze(
    input_file: Path, transcriptome: Path, transcript_map: Path, mate_path: Path | None = None, *,
    phred_offset: int = 33, min_mapq: int = 20, strand: str = "unstranded", max_fragment_bases: int = 1000,
    mean_fragment_length: float | None = None,
) -> dict:
    """Quantify annotated mature transcripts and sum their abundance by gene."""
    if (type(phred_offset) is not int or phred_offset not in (33, 64)
            or type(min_mapq) is not int or not 1 <= min_mapq <= 60
            or not isinstance(strand, str) or strand not in STRANDS
            or type(max_fragment_bases) is not int or not 1 <= max_fragment_bases <= 1_000_000
            or (mean_fragment_length is not None and (type(mean_fragment_length) not in (int, float)
                or not 1 <= mean_fragment_length <= 1_000_000))):
        raise _invalid("Select valid Phred encoding, MAPQ, strand and fragment-length settings.")
    if mate_path is not None and mean_fragment_length is not None and mean_fragment_length > max_fragment_bases:
        raise _invalid("Mean fragment length exceeds the maximum paired fragment span.")
    try:
        import mappy
    except ImportError as exc:
        raise ApiError(503, "TRANSCRIPT_QUANT_ENGINE_UNAVAILABLE", "The local Minimap2 engine is unavailable.") from exc

    try:
        with TemporaryDirectory(prefix="openmollab-transcript-") as work, ExitStack() as stack:
            reference = Input(transcriptome, "transcriptome", "fasta", MAX_TRANSCRIPTOME_BYTES, stack)
            annotations = Input(transcript_map, "transcript_map", "tsv", MAX_MAP_BYTES, stack)
            snapshot = Path(work) / "transcriptome.fa"
            ids = snapshot_reference(reference, snapshot)
            target_genes, genes = transcript_mapping(annotations, ids)
            index = mappy.Aligner(str(snapshot), preset="sr", best_n=MAX_REPORTED_HITS - 1, n_threads=1)
            if not index or set(index.seq_names) != ids:
                raise _invalid("The mapper could not index every transcript in the reference.")
            ordinals = {identifier: ordinal for ordinal, identifier in enumerate(sorted(ids))}
            lengths = np.fromiter((len(index.seq(identifier)) for identifier in ordinals), dtype=np.int64,
                                  count=len(ordinals))
            first = Source(input_file, stack)
            second = Source(mate_path, stack) if mate_path is not None else None
            if second and os.path.samestat(first.initial, second.initial):
                raise _invalid("Read 1 and Read 2 must be separate FASTQ files.")
            classes, statuses, length_total, observations, read_length_total = _map_fragments(
                index, mappy.ThreadBuffer(), first, second, ordinals, phred_offset, STRANDS[strand], min_mapq,
                max_fragment_bases,
            )
            sources = [first.provenance("read1" if second else "read")]
            if second:
                sources.append(second.provenance("read2"))
            sources.extend((reference.provenance(), annotations.provenance()))
    except ApiError as exc:
        if exc.code == "INVALID_SINGLE_CELL_UMI":
            raise _invalid(exc.message) from exc
        if exc.code == "UMI_INPUT_LIMIT":
            raise ApiError(413, "TRANSCRIPT_QUANT_INPUT_LIMIT", exc.message) from exc
        raise
    except (gzip.BadGzipFile, EOFError, ZlibError) as exc:
        raise _invalid("One selected FASTQ or reference-side gzip stream is corrupt or truncated.") from exc

    assigned = statuses["unique"] + statuses["multiple"]
    warnings = []
    if mean_fragment_length is not None:
        mean, length_source = float(mean_fragment_length), "provided"
    elif observations:
        mean, length_source = length_total / observations, "concordant_pair_span"
    elif assigned:
        mean = read_length_total / assigned
        length_source = "longer_mate_length_proxy" if mate_path is not None else "aligned_read_length_proxy"
        warnings.append("FRAGMENT_LENGTH_USES_READ_LENGTH_PROXY")
    else:
        mean, length_source = None, "unavailable"
    effective = np.maximum(1.0, lengths - (mean if mean is not None else 1.0) + 1.0)
    estimates, unique, iterations, converged = _em(classes, effective)
    transcripts, gene_rows = _tables(ordinals, lengths, effective, estimates, unique, target_genes, genes)
    without_unique = sum(row["estimated_fragments"] > 0 and not row["identifiable"] for row in transcripts)
    if not assigned:
        warnings.append("NO_ASSIGNED_FRAGMENTS")
    if statuses["alignment_cap"]:
        warnings.append("FRAGMENTS_EXCLUDED_AT_ALIGNMENT_REPORTING_CAP")
    if without_unique:
        warnings.append("EXPRESSED_TRANSCRIPTS_WITHOUT_UNIQUE_EVIDENCE")
    if not converged:
        warnings.append("TRANSCRIPT_EM_DID_NOT_CONVERGE")
    return {
        "analysis_version": VERSION,
        "status": "transcript_quant_complete" if assigned and converged else "partial_analysis",
        "layout": "single" if mate_path is None else "paired",
        "engine": {"name": "minimap2", "version": mappy.__version__, "preset": "sr"},
        "analysis_options": {"phred_offset": phred_offset, "min_mapq": min_mapq, "strand": strand,
                             "max_fragment_bases": max_fragment_bases, "mean_fragment_length": mean_fragment_length,
                             "minimum_query_coverage": MIN_QUERY_COVERAGE, "minimum_alignment_identity": MIN_IDENTITY,
                             "alignment_reporting_cap": MAX_REPORTED_HITS, "em_max_iterations": MAX_EM_ITERATIONS,
                             "em_tolerance": EM_TOLERANCE},
        "sources": sources,
        "reference": {"transcriptome_sha256": sources[-2]["sha256"], "transcript_map_sha256": sources[-1]["sha256"],
                      "transcript_count": len(transcripts), "gene_count": len(gene_rows)},
        "summary": {"fragments": sum(statuses.values()), "assigned_fragments": assigned,
                    "unique_fragments": statuses["unique"], "ambiguous_fragments": statuses["multiple"],
                    "fragment_statuses": dict(sorted(statuses.items())), "equivalence_classes": len(classes),
                    "mean_fragment_length": mean, "fragment_length_source": length_source,
                    "observed_pair_spans": observations, "transcripts_without_unique_evidence": without_unique,
                    "em_iterations": iterations, "em_converged": converged},
        "transcripts": transcripts,
        "genes": gene_rows,
        "warnings": warnings,
        "limitations": [
            "Only the supplied mature transcript FASTA and its exact transcript-to-gene mapping are analyzed.",
            ("Compatibility uses tied best query span minus edit distance among filtered Minimap2 placements. "
             "Paired reads require inward-facing, concordant placements on one transcript within the maximum span."),
            ("MAPQ applies to singleton assignments. Tied transcript alignments can contribute jointly and concordant "
             "mates can resolve a tied placement. Reads at the reporting cap are excluded."),
            ("The model weights compatible placements by inverse effective length (transcript length minus the mean "
             "fragment length plus one, with a floor of one). It does not fit GC, sequence or positional bias."),
            ("The identifiable flag records observed unique support, and estimated fragments for transcripts without "
             "such support depend on the shared-fragment model. No confidence intervals are calculated."),
        ],
    }
