"""Whole-plasmid long-read consensus verification (Nanopore / Plasmidsaurus).

100% offline, deterministic verification of circular or linear plasmid sequencing
consensus records (.fasta / .fastq) against an expected design construct:
- Circular origin normalization (strand orientation + rotation offset detection)
- Scalable unique-kmer anchor-chained collinear alignment + affine-gap local alignment
- Base substitutions (SNV/MNV), indels, homopolymer slip flagging, and structural
  variants (large deletions, large insertions, duplications, inversions, rearrangements)
- Spliced CDS amino-acid consequence annotation via canonical ``cds.annotate_variant_on_cds``
- FASTQ Phred+33 quality statistics and per-variant quality context
"""
from __future__ import annotations

import base64
import bisect
import math
import statistics
from typing import Any, Literal

from Bio.Align import PairwiseAligner
from fastapi import APIRouter, Request
from pydantic import Field

from . import cds, constructs
from .bio import reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Whole-plasmid sequencing verification"])

MAX_CONSENSUS_BYTES = 4 * 1024 * 1024
MAX_PLASMID_BP = 100_000
MIN_PLASMID_BP = 50
SV_MIN_BP = 30
MAX_PAIRWISE_GAP_BP = 2_500

LIMITATIONS = [
    "CONSENSUS_LEVEL_COMPARISON_CANNOT_EXCLUDE_MINOR_SUBPOPULATIONS",
    "NANOPORE_HOMOPOLYMER_INDELS_IN_CDS_REQUIRE_ORTHOGONAL_CONFIRMATION",
    "AUTOMATED_VERIFICATION_IS_COMPUTATIONAL_AND_NOT_EXPERIMENTAL_SIGNOFF",
]


class WholePlasmidVerifyInput(constructs.SequenceSource):
    consensus_text: str | None = Field(default=None, min_length=10, max_length=MAX_CONSENSUS_BYTES)
    consensus_base64: str | None = Field(default=None, min_length=10, max_length=(MAX_CONSENSUS_BYTES * 4) // 3 + 16)
    input_format: Literal["auto", "fasta", "fastq", "raw"] = "auto"
    consensus_name: str | None = Field(default=None, max_length=200)
    genetic_code: int = Field(default=1, ge=1, le=33)
    low_quality_phred: int = Field(default=20, ge=5, le=45)
    sv_min_bp: int = Field(default=SV_MIN_BP, ge=15, le=500)


def parse_consensus_input(
    text: str,
    *,
    input_format: Literal["auto", "fasta", "fastq", "raw"] = "auto",
    fallback_name: str = "consensus",
) -> dict[str, Any]:
    """Strictly parse a single-record FASTA, FASTQ (Phred+33), or raw DNA consensus payload."""
    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > MAX_CONSENSUS_BYTES:
        raise ApiError(
            413,
            "CONSENSUS_TOO_LARGE",
            f"Consensus payload exceeds {MAX_CONSENSUS_BYTES // (1024 * 1024)} MiB limit.",
        )
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        raise ApiError(422, "EMPTY_CONSENSUS", "Consensus sequence input is empty.")

    fmt = input_format
    if fmt == "auto":
        if cleaned.startswith("@"):
            fmt = "fastq"
        elif cleaned.startswith(">"):
            fmt = "fasta"
        else:
            fmt = "raw"

    phred: list[int] | None = None
    record_name = fallback_name

    if fmt == "fasta":
        if not cleaned.startswith(">"):
            raise ApiError(422, "INVALID_FASTA", "FASTA consensus must start with a '>' header line.")
        headers = 0
        seq_parts: list[str] = []
        for raw_line in cleaned.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith(">"):
                headers += 1
                if headers > 1:
                    raise ApiError(
                        422,
                        "MULTIPLE_CONSENSUS_RECORDS",
                        "Provide a single whole-plasmid consensus record per verification run.",
                    )
                hdr = line[1:].strip()
                if hdr:
                    record_name = hdr.split()[0][:200]
            else:
                seq_parts.append(line)
        seq = normalized("".join(seq_parts))
    elif fmt == "fastq":
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        if len(lines) < 4 or not lines[0].startswith("@"):
            raise ApiError(422, "INVALID_FASTQ", "FASTQ consensus must start with '@' and contain header, sequence, '+', and quality lines.")
        hdr = lines[0][1:].strip()
        if hdr:
            record_name = hdr.split()[0][:200]
        # Support both 4-line FASTQ and wrapped FASTQ (single record) while strictly rejecting multi-record files.
        plus_idx: int | None = None
        for idx in range(1, len(lines)):
            if lines[idx].startswith("+"):
                plus_idx = idx
                break
        if plus_idx is None or plus_idx == 1 or plus_idx == len(lines) - 1:
            raise ApiError(422, "INVALID_FASTQ", "Malformed FASTQ record: missing '+' separator or quality string.")
        seq_raw = "".join(lines[1:plus_idx])
        seq = normalized(seq_raw)
        qual_parts: list[str] = []
        qual_len = 0
        for idx in range(plus_idx + 1, len(lines)):
            part = lines[idx]
            if qual_len >= len(seq):
                raise ApiError(
                    422,
                    "MULTIPLE_CONSENSUS_RECORDS",
                    "FASTQ contains trailing data or multiple records; supply one consensus record.",
                )
            qual_parts.append(part)
            qual_len += len(part)
        qual_str = "".join(qual_parts)
        if len(qual_str) != len(seq):
            raise ApiError(
                422,
                "FASTQ_QUALITY_LENGTH_MISMATCH",
                f"FASTQ quality length ({len(qual_str)}) does not match sequence length ({len(seq)}).",
            )
        phred = []
        for ch in qual_str:
            code = ord(ch)
            if code < 33 or code > 126:
                raise ApiError(
                    422,
                    "INVALID_FASTQ_QUALITY",
                    "FASTQ quality string contains characters outside Phred+33 ASCII range (33–126).",
                )
            phred.append(code - 33)
    else:
        seq = normalized(cleaned)

    if len(seq) < MIN_PLASMID_BP:
        raise ApiError(
            422,
            "CONSENSUS_TOO_SHORT",
            f"Consensus sequence ({len(seq)} bp) is shorter than minimum {MIN_PLASMID_BP} bp.",
        )
    if len(seq) > MAX_PLASMID_BP:
        raise ApiError(
            422,
            "CONSENSUS_TOO_LONG",
            f"Consensus sequence ({len(seq)} bp) exceeds maximum {MAX_PLASMID_BP} bp.",
        )

    return {
        "format": fmt,
        "name": record_name,
        "sequence": seq,
        "phred": phred,
        "raw_sha256": sha256(raw_bytes),
        "sequence_sha256": sha256(seq),
    }


def _unique_kmer_positions(seq: str, k: int) -> dict[str, int]:
    """Return positions of all k-mers occurring exactly once in ``seq``."""
    n = len(seq)
    if n < k:
        return {}
    seen: dict[str, int] = {}
    for i in range(n - k + 1):
        km = seq[i:i + k]
        if km in seen:
            seen[km] = -1
        else:
            seen[km] = i
    return {km: pos for km, pos in seen.items() if pos >= 0}


def _make_aligner() -> PairwiseAligner:
    aligner = PairwiseAligner()
    aligner.mode = "global"
    aligner.match_score = 2.0
    aligner.mismatch_score = -3.0
    aligner.open_gap_score = -5.0
    aligner.extend_gap_score = -1.0
    return aligner


def _score_circular_orientation(
    ref: str,
    obs: str,
    ref_kmers: dict[str, int],
    k: int,
    *,
    circular: bool,
) -> tuple[int, int, int]:
    """Return (vote_score, best_shift_bp, exact_hit_count) aligning ``obs`` to ``ref``."""
    m = len(obs)
    if m < k or not ref_kmers:
        return 0, 0, 0
    if not circular:
        hits = 0
        for j in range(m - k + 1):
            if obs[j:j + k] in ref_kmers:
                hits += 1
        return hits, 0, hits

    obs_dbl = obs + obs[:k - 1]
    shift_counts: dict[int, int] = {}
    total_hits = 0
    for j in range(m):
        r_pos = ref_kmers.get(obs_dbl[j:j + k])
        if r_pos is not None:
            shift = (j - r_pos) % m
            shift_counts[shift] = shift_counts.get(shift, 0) + 1
            total_hits += 1
    if not shift_counts:
        return 0, 0, 0

    # Aggregate votes across a +/- 2 bp circular neighborhood so indels do not split the dominant shift.
    best_shift = 0
    best_score = -1
    for s_val in sorted(shift_counts):
        hood = sum(shift_counts.get((s_val + d) % m, 0) for d in (-2, -1, 0, 1, 2))
        if hood > best_score or (hood == best_score and shift_counts[s_val] > shift_counts.get(best_shift, 0)):
            best_score = hood
            best_shift = s_val

    # Refine exact shift around best_shift by maximizing prefix match to ref[:min(48, len(ref))].
    prefix_len = min(48, len(ref), m)
    ref_pref = ref[:prefix_len]
    ref_suff = ref[-prefix_len:]
    best_refined = best_shift
    best_match = -1
    for d in range(-4, 5):
        cand_s = (best_shift + d) % m
        rot_pref = (obs + obs)[cand_s:cand_s + prefix_len]
        rot_suff = (obs + obs)[(cand_s - prefix_len) % m:((cand_s - prefix_len) % m) + prefix_len]
        pref_score = sum(a == b for a, b in zip(rot_pref, ref_pref))
        suff_score = sum(a == b for a, b in zip(rot_suff, ref_suff))
        combined = pref_score * 2 + suff_score
        if combined > best_match or (combined == best_match and d == 0):
            best_match = combined
            best_refined = cand_s

    return best_score, best_refined, total_hits


def normalize_circular_origin(
    ref_seq: str,
    obs_seq: str,
    obs_phred: list[int] | None,
    *,
    circular: bool,
) -> dict[str, Any]:
    """Match strand orientation and rotate circular consensus so index 0 aligns to reference index 0."""
    n_ref = len(ref_seq)
    n_obs = len(obs_seq)
    k = 15 if min(n_ref, n_obs) >= 180 else max(7, min(11, min(n_ref, n_obs) // 6))
    ref_kmers = _unique_kmer_positions(ref_seq, k)
    rc_obs = reverse_complement(obs_seq)

    fwd_score, fwd_shift, fwd_hits = _score_circular_orientation(ref_seq, obs_seq, ref_kmers, k, circular=circular)
    rev_score, rev_shift, rev_hits = _score_circular_orientation(ref_seq, rc_obs, ref_kmers, k, circular=circular)

    orientation: Literal["forward", "reverse_complement"] = "forward"
    chosen_seq = obs_seq
    chosen_phred = list(obs_phred) if obs_phred is not None else None
    rotation_bp = fwd_shift
    anchor_votes = fwd_score

    if rev_score > fwd_score or (rev_score == fwd_score and rev_hits > fwd_hits):
        orientation = "reverse_complement"
        chosen_seq = rc_obs
        chosen_phred = list(reversed(obs_phred)) if obs_phred is not None else None
        rotation_bp = rev_shift
        anchor_votes = rev_score
    elif fwd_score == 0 and rev_score == 0 and max(n_ref, n_obs) <= MAX_PAIRWISE_GAP_BP:
        aligner = _make_aligner()
        sc_f = aligner.score(ref_seq, obs_seq)
        sc_r = aligner.score(ref_seq, rc_obs)
        if sc_r > sc_f:
            orientation = "reverse_complement"
            chosen_seq = rc_obs
            chosen_phred = list(reversed(obs_phred)) if obs_phred is not None else None
            rotation_bp = 0

    if circular and rotation_bp > 0:
        chosen_seq = chosen_seq[rotation_bp:] + chosen_seq[:rotation_bp]
        if chosen_phred is not None:
            chosen_phred = chosen_phred[rotation_bp:] + chosen_phred[:rotation_bp]

    return {
        "orientation": orientation,
        "origin_rotation_bp": rotation_bp if circular else 0,
        "anchor_kmer_len": k,
        "anchor_votes": anchor_votes,
        "forward_kmer_hits": fwd_hits,
        "reverse_kmer_hits": rev_hits,
        "normalized_sequence": chosen_seq,
        "normalized_phred": chosen_phred,
    }


def _find_collinear_blocks(ref: str, obs: str) -> list[tuple[int, int, int, int]]:
    """Find maximally extended collinear exact-match blocks (r_start, r_end, q_start, q_end)."""
    n_ref, n_obs = len(ref), len(obs)
    if ref == obs:
        return [(0, n_ref, 0, n_obs)]
    k = 17 if min(n_ref, n_obs) >= 240 else max(9, min(13, min(n_ref, n_obs) // 8))
    ref_kmers = _unique_kmer_positions(ref, k)
    obs_kmers = _unique_kmer_positions(obs, k)
    raw_anchors: list[tuple[int, int]] = []
    for km, r_pos in ref_kmers.items():
        q_pos = obs_kmers.get(km)
        if q_pos is not None:
            raw_anchors.append((r_pos, q_pos))
    if not raw_anchors:
        return []
    raw_anchors.sort()

    # Exact O(A log A) Longest Increasing Subsequence on q_pos to guarantee strict collinearity.
    tails_q: list[int] = []
    tails_idx: list[int] = []
    prev_idx = [-1] * len(raw_anchors)
    for idx, (_, q_pos) in enumerate(raw_anchors):
        pos = bisect.bisect_left(tails_q, q_pos)
        if pos > 0:
            prev_idx[idx] = tails_idx[pos - 1]
        if pos == len(tails_q):
            tails_q.append(q_pos)
            tails_idx.append(idx)
        else:
            tails_q[pos] = q_pos
            tails_idx[pos] = idx

    chain: list[tuple[int, int]] = []
    cur = tails_idx[-1]
    while cur != -1:
        chain.append(raw_anchors[cur])
        cur = prev_idx[cur]
    chain.reverse()

    # Merge contiguous/overlapping same-diagonal anchors and greedily extend exact match boundaries.
    blocks: list[tuple[int, int, int, int]] = []
    for r_pos, q_pos in chain:
        if blocks:
            pr0, pr1, pq0, pq1 = blocks[-1]
            if (r_pos - q_pos) == (pr0 - pq0) and r_pos <= pr1:
                blocks[-1] = (pr0, max(pr1, r_pos + k), pq0, max(pq1, q_pos + k))
                continue
        r0, r1, q0, q1 = r_pos, r_pos + k, q_pos, q_pos + k
        min_r = blocks[-1][1] if blocks else 0
        min_q = blocks[-1][3] if blocks else 0
        while r0 > min_r and q0 > min_q and ref[r0 - 1] == obs[q0 - 1]:
            r0 -= 1
            q0 -= 1
        while r1 < n_ref and q1 < n_obs and ref[r1] == obs[q1]:
            r1 += 1
            q1 += 1
        if blocks and r0 < blocks[-1][1]:
            shift = blocks[-1][1] - r0
            r0 += shift
            q0 += shift
        if blocks and q0 < blocks[-1][3]:
            shift = blocks[-1][3] - q0
            r0 += shift
            q0 += shift
        if r0 < r1 and q0 < q1:
            if blocks and blocks[-1][1] == r0 and blocks[-1][3] == q0:
                pr0, _, pq0, _ = blocks[-1]
                blocks[-1] = (pr0, r1, pq0, q1)
            else:
                blocks.append((r0, r1, q0, q1))
    return blocks


def _kmer_overlap_fraction(query: str, subject: str, k: int = 11) -> float:
    if len(query) < k or len(subject) < k:
        return 0.0
    subj_set = {subject[i:i + k] for i in range(len(subject) - k + 1)}
    total = len(query) - k + 1
    hits = sum(1 for i in range(total) if query[i:i + k] in subj_set)
    return hits / total if total > 0 else 0.0


def _locate_sequence_in_ref(needle: str, ref: str) -> dict[str, Any] | None:
    """Detect whether a large inserted/rearranged segment duplicates or translocates from ``ref``."""
    if len(needle) < 25:
        return None
    for strand, seq_cand in ((1, needle), (-1, reverse_complement(needle))):
        pos = ref.find(seq_cand)
        if pos != -1:
            return {"start": pos, "end": pos + len(seq_cand), "strand": strand, "match_fraction": 1.0}
        # K-mer seed vote for approximate duplication/translocation (>=75% shared 13-mers).
        k = 13 if len(seq_cand) >= 40 else 9
        if len(seq_cand) < k or len(ref) < k:
            continue
        q_kmers = [seq_cand[i:i + k] for i in range(0, len(seq_cand) - k + 1, max(1, len(seq_cand) // 40))]
        votes: dict[int, int] = {}
        for idx_idx, km in enumerate(q_kmers):
            q_off = idx_idx * max(1, len(seq_cand) // 40)
            p = ref.find(km)
            while p != -1:
                est = max(0, p - q_off)
                bucket = (est // 10) * 10
                votes[bucket] = votes.get(bucket, 0) + 1
                p = ref.find(km, p + 1)
        if votes:
            best_b = max(votes, key=lambda b: votes[b])
            win_s = max(0, best_b - 15)
            win_e = min(len(ref), best_b + len(seq_cand) + 25)
            frac = _kmer_overlap_fraction(seq_cand, ref[win_s:win_e], k=min(11, k))
            if frac >= 0.72:
                return {"start": best_b, "end": min(len(ref), best_b + len(seq_cand)), "strand": strand, "match_fraction": round(frac, 3)}
    return None


def _homopolymer_info(ref: str, obs: str, r0: int, r1: int, q0: int, q1: int) -> dict[str, Any]:
    """Flag classic Nanopore single-base homopolymer insertion/deletion slips."""
    ref_part = ref[r0:r1]
    obs_part = obs[q0:q1]
    if ref_part and obs_part:
        return {"is_homopolymer_slip": False}
    indel_str = obs_part or ref_part
    if not indel_str or len(indel_str) > 15 or len(set(indel_str)) != 1:
        return {"is_homopolymer_slip": False}
    base = indel_str[0]

    # Measure total contiguous homopolymer run in reference touching [r0, r1).
    rs = r0
    while rs > 0 and ref[rs - 1] == base:
        rs -= 1
    re_ = r1
    while re_ < len(ref) and ref[re_] == base:
        re_ += 1
    ref_run = re_ - rs

    qs = q0
    while qs > 0 and obs[qs - 1] == base:
        qs -= 1
    qe = q1
    while qe < len(obs) and obs[qe] == base:
        qe += 1
    obs_run = qe - qs

    if max(ref_run, obs_run) >= 3:
        return {
            "is_homopolymer_slip": True,
            "homopolymer_base": base,
            "homopolymer_ref_len": ref_run,
            "homopolymer_obs_len": obs_run,
        }
    return {"is_homopolymer_slip": False}


def _phred_context(phred: list[int] | None, q0: int, q1: int) -> dict[str, Any]:
    if phred is None or not phred:
        return {}
    lo = max(0, q0 - 2)
    hi = min(len(phred), max(q1, q0 + 1) + 2)
    window = phred[lo:hi]
    if not window:
        return {}
    return {
        "obs_mean_phred": round(sum(window) / len(window), 2),
        "obs_min_phred": min(window),
    }


def _classify_event(
    ref_full: str,
    obs_full: str,
    r0: int,
    r1: int,
    q0: int,
    q1: int,
    *,
    sv_min_bp: int,
) -> tuple[str, dict[str, Any]]:
    """Classify a single aligned difference interval into SNV/MNV, indel, or structural variant."""
    ref_seg = ref_full[r0:r1]
    obs_seg = obs_full[q0:q1]
    dr = r1 - r0
    dq = q1 - q0
    extra: dict[str, Any] = {}

    if dr >= sv_min_bp and dq == 0:
        return "large_deletion", extra
    if dq >= sv_min_bp and dr == 0:
        dup = _locate_sequence_in_ref(obs_seg, ref_full)
        if dup is not None:
            extra["duplication_source"] = dup
            return "duplication", extra
        return "large_insertion", extra
    if dr >= sv_min_bp and dq >= sv_min_bp:
        rc_frac = _kmer_overlap_fraction(obs_seg, reverse_complement(ref_seg), k=11 if min(dr, dq) >= 40 else 7)
        if rc_frac >= 0.65:
            extra["inversion_match_fraction"] = round(rc_frac, 3)
            return "inversion", extra
        loc = _locate_sequence_in_ref(obs_seg, ref_full)
        if loc is not None:
            extra["rearrangement_source"] = loc
        return "rearrangement", extra
    if dr - dq >= sv_min_bp:
        return "large_deletion", extra
    if dq - dr >= sv_min_bp:
        dup = _locate_sequence_in_ref(obs_seg, ref_full)
        if dup is not None:
            extra["duplication_source"] = dup
            return "duplication", extra
        return "large_insertion", extra
    if dr == 0 and dq > 0:
        return "insertion", extra
    if dq == 0 and dr > 0:
        return "deletion", extra
    return "substitution", extra


def _target_bases_in_block(
    target_span: tuple[int, int] | None,
    ref_start: int,
    ref_end: int,
    observed: str,
    observed_start: int,
) -> int:
    if target_span is None:
        return 0
    left = max(target_span[0], ref_start)
    right = min(target_span[1], ref_end)
    if left >= right:
        return 0
    start = observed_start + left - ref_start
    return sum(base in "ACGT" for base in observed[start:start + right - left])


def _align_gap_events(
    ref_full: str,
    obs_full: str,
    r_start: int,
    r_end: int,
    q_start: int,
    q_end: int,
    *,
    sv_min_bp: int,
    target_span: tuple[int, int] | None,
) -> tuple[list[tuple[int, int, int, int, str, dict[str, Any]]], int, int, int]:
    """Align an inter-anchor gap and count aligned, matching and covered target bases."""
    dr = r_end - r_start
    dq = q_end - q_start
    if dr == 0 and dq == 0:
        return [], 0, 0, 0

    ref_sub = ref_full[r_start:r_end]
    obs_sub = obs_full[q_start:q_end]

    # Fast check for clean inversion or huge SV before running DP alignment.
    if dr >= sv_min_bp and dq >= sv_min_bp:
        rc_frac = _kmer_overlap_fraction(obs_sub, reverse_complement(ref_sub), k=11 if min(dr, dq) >= 40 else 7)
        if rc_frac >= 0.65:
            return [(r_start, r_end, q_start, q_end, "inversion", {"inversion_match_fraction": round(rc_frac, 3)})], 0, 0, 0

    if dr == 0 or dq == 0 or dr > MAX_PAIRWISE_GAP_BP or dq > MAX_PAIRWISE_GAP_BP:
        kind, extra = _classify_event(ref_full, obs_full, r_start, r_end, q_start, q_end, sv_min_bp=sv_min_bp)
        return [(r_start, r_end, q_start, q_end, kind, extra)], 0, 0, 0

    aligner = _make_aligner()
    aln = aligner.align(ref_sub, obs_sub)[0]
    r_blocks, q_blocks = aln.aligned

    events: list[tuple[int, int, int, int, str, dict[str, Any]]] = []
    aligned_ref = 0
    matching = 0
    covered_target = 0
    cur_r = 0
    cur_q = 0

    for (rb0_raw, rb1_raw), (qb0_raw, qb1_raw) in zip(r_blocks, q_blocks):
        rb0, rb1, qb0, qb1 = int(rb0_raw), int(rb1_raw), int(qb0_raw), int(qb1_raw)
        if rb0 > cur_r or qb0 > cur_q:
            er0, er1 = r_start + cur_r, r_start + rb0
            eq0, eq1 = q_start + cur_q, q_start + qb0
            kind, extra = _classify_event(ref_full, obs_full, er0, er1, eq0, eq1, sv_min_bp=sv_min_bp)
            events.append((er0, er1, eq0, eq1, kind, extra))

        # Scan inside ungapped aligned block for substitutions (coalescing adjacent mismatches).
        block_len = rb1 - rb0
        aligned_ref += block_len
        covered_target += _target_bases_in_block(target_span, r_start + rb0, r_start + rb1, obs_sub, qb0)
        i = 0
        while i < block_len:
            if ref_sub[rb0 + i] == obs_sub[qb0 + i]:
                matching += 1
                i += 1
                continue
            j = i + 1
            while j < block_len and ref_sub[rb0 + j] != obs_sub[qb0 + j]:
                j += 1
            er0, er1 = r_start + rb0 + i, r_start + rb0 + j
            eq0, eq1 = q_start + qb0 + i, q_start + qb0 + j
            kind, extra = _classify_event(ref_full, obs_full, er0, er1, eq0, eq1, sv_min_bp=sv_min_bp)
            events.append((er0, er1, eq0, eq1, kind, extra))
            i = j

        cur_r = rb1
        cur_q = qb1

    if cur_r < dr or cur_q < dq:
        er0, er1 = r_start + cur_r, r_end
        eq0, eq1 = q_start + cur_q, q_end
        kind, extra = _classify_event(ref_full, obs_full, er0, er1, eq0, eq1, sv_min_bp=sv_min_bp)
        events.append((er0, er1, eq0, eq1, kind, extra))

    # If alignment inside a large block had very poor identity (<55%), collapse as single rearrangement SV.
    if dr >= sv_min_bp and dq >= sv_min_bp and (matching / max(1, max(dr, dq))) < 0.50:
        kind, extra = _classify_event(ref_full, obs_full, r_start, r_end, q_start, q_end, sv_min_bp=sv_min_bp)
        return [(r_start, r_end, q_start, q_end, kind, extra)], 0, 0, 0

    return events, aligned_ref, matching, covered_target


def _summarize_fastq_quality(phred: list[int] | None, low_q_threshold: int) -> dict[str, Any]:
    if phred is None or not phred:
        return {"has_quality": False}
    n = len(phred)
    q20 = sum(1 for q in phred if q >= 20)
    q30 = sum(1 for q in phred if q >= 30)
    low_regions: list[dict[str, Any]] = []
    i = 0
    while i < n:
        if phred[i] < low_q_threshold:
            j = i + 1
            while j < n and phred[j] < low_q_threshold:
                j += 1
            seg = phred[i:j]
            low_regions.append({
                "consensus_start": i,
                "consensus_end": j,
                "length_bp": j - i,
                "min_phred": min(seg),
                "mean_phred": round(sum(seg) / len(seg), 2),
            })
            i = j
        else:
            i += 1
    return {
        "has_quality": True,
        "base_count": n,
        "mean_phred": round(sum(phred) / n, 2),
        "median_phred": round(float(statistics.median(phred)), 2),
        "min_phred": min(phred),
        "max_phred": max(phred),
        "q20_fraction": round(q20 / n, 4),
        "q30_fraction": round(q30 / n, 4),
        "low_quality_threshold": low_q_threshold,
        "low_quality_region_count": len(low_regions),
        "low_quality_regions": low_regions[:50],
    }


def verify_whole_plasmid(
    body: WholePlasmidVerifyInput,
    store=None,
    *,
    target_span: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Verify a Nanopore / Plasmidsaurus whole-plasmid consensus against an expected construct."""
    if bool(body.consensus_text) == bool(body.consensus_base64):
        raise ApiError(422, "CONSENSUS_INPUT_REQUIRED", "Provide exactly one of consensus_text or consensus_base64.")
    if body.consensus_base64 is not None:
        try:
            raw_bytes = base64.b64decode(body.consensus_base64, validate=True)
        except ValueError:
            raise ApiError(422, "INVALID_BASE64", "Invalid base64 encoding for consensus payload.") from None
        if len(raw_bytes) > MAX_CONSENSUS_BYTES:
            raise ApiError(413, "CONSENSUS_TOO_LARGE", "Consensus payload exceeds 4 MiB limit.")
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(422, "INVALID_UTF8", "Consensus file must be valid UTF-8 text (FASTA/FASTQ).") from None
    else:
        assert body.consensus_text is not None
        text = body.consensus_text

    parsed = parse_consensus_input(
        text,
        input_format=body.input_format,
        fallback_name=body.consensus_name or "plasmid_consensus",
    )
    ref_rec = constructs.resolve_record(store, body)
    ref_seq = normalized(ref_rec["sequence"])
    if len(ref_seq) < MIN_PLASMID_BP or len(ref_seq) > MAX_PLASMID_BP:
        raise ApiError(
            422,
            "REFERENCE_LENGTH_OUT_OF_RANGE",
            f"Expected reference length ({len(ref_seq)} bp) must be between {MIN_PLASMID_BP} and {MAX_PLASMID_BP} bp.",
        )

    topology = str(ref_rec.get("topology") or "circular")
    circular = topology == "circular"
    features: list[dict] = list(ref_rec.get("features") or [])

    norm = normalize_circular_origin(ref_seq, parsed["sequence"], parsed["phred"], circular=circular)
    obs_seq: str = norm["normalized_sequence"]
    obs_phred: list[int] | None = norm["normalized_phred"]

    n_ref = len(ref_seq)
    n_obs = len(obs_seq)
    warnings: list[str] = []

    # Detect potential plasmid dimer / concatemer assemblies (common Nanopore artifact).
    is_possible_concatemer = False
    if circular and n_obs >= math.ceil(1.75 * n_ref):
        probe_len = min(60, n_ref)
        probe = ref_seq[:probe_len]
        first_hit = obs_seq.find(probe)
        second_hit = obs_seq.find(probe, first_hit + 1) if first_hit != -1 else -1
        if first_hit != -1 and second_hit != -1:
            is_possible_concatemer = True
            warnings.append("POSSIBLE_PLASMID_CONCATEMER_OR_DIMER")

    blocks = _find_collinear_blocks(ref_seq, obs_seq)
    raw_events: list[tuple[int, int, int, int, str, dict[str, Any]]] = []
    aligned_ref_bp = 0
    matching_bp = 0
    covered_target_bp = 0

    prev_r = 0
    prev_q = 0
    for rb0, rb1, qb0, qb1 in blocks:
        gap_events, gap_aln, gap_match, gap_covered = _align_gap_events(
            ref_seq, obs_seq, prev_r, rb0, prev_q, qb0, sv_min_bp=body.sv_min_bp, target_span=target_span
        )
        raw_events.extend(gap_events)
        aligned_ref_bp += gap_aln + (rb1 - rb0)
        matching_bp += gap_match + (rb1 - rb0)
        covered_target_bp += gap_covered + _target_bases_in_block(target_span, rb0, rb1, obs_seq, qb0)
        prev_r, prev_q = rb1, qb1

    tail_events, tail_aln, tail_match, tail_covered = _align_gap_events(
        ref_seq, obs_seq, prev_r, n_ref, prev_q, n_obs, sv_min_bp=body.sv_min_bp, target_span=target_span
    )
    raw_events.extend(tail_events)
    aligned_ref_bp += tail_aln
    matching_bp += tail_match
    covered_target_bp += tail_covered

    # Build enriched variant list with homopolymer detection, Phred context, and CDS annotation.
    variants: list[dict[str, Any]] = []
    structural_variants: list[dict[str, Any]] = []
    sv_kinds = {"large_deletion", "large_insertion", "duplication", "inversion", "rearrangement"}

    for idx, (r0, r1, q0, q1, kind, extra) in enumerate(raw_events, start=1):
        ref_allele = ref_seq[r0:r1]
        alt_allele = obs_seq[q0:q1]
        hp_info = _homopolymer_info(ref_seq, obs_seq, r0, r1, q0, q1)
        phred_ctx = _phred_context(obs_phred, q0, q1)
        cds_effects = cds.annotate_variant_on_cds(
            ref_seq, r0, r1, alt_allele, features, body.genetic_code
        )
        entry: dict[str, Any] = {
            "index": idx,
            "kind": kind,
            "is_structural": kind in sv_kinds,
            "ref_start": r0,
            "ref_end": r1,
            "obs_start": q0,
            "obs_end": q1,
            "ref_length_bp": r1 - r0,
            "obs_length_bp": q1 - q0,
            "length_delta_bp": (q1 - q0) - (r1 - r0),
            "ref": ref_allele if len(ref_allele) <= 200 else (ref_allele[:100] + f"...({len(ref_allele)}bp)"),
            "alt": alt_allele if len(alt_allele) <= 200 else (alt_allele[:100] + f"...({len(alt_allele)}bp)"),
            **hp_info,
            **phred_ctx,
            "cds_effects": cds_effects,
            **extra,
        }
        variants.append(entry)
        if kind in sv_kinds:
            structural_variants.append(entry)

    substitution_count = sum(1 for v in variants if v["kind"] == "substitution")
    small_indel_count = sum(1 for v in variants if v["kind"] in {"insertion", "deletion"})
    homopolymer_slip_count = sum(1 for v in variants if v.get("is_homopolymer_slip"))
    sv_count = len(structural_variants)
    protein_altering_count = sum(
        1
        for v in variants
        if any(eff.get("consequence") != "silent" for eff in v.get("cds_effects", []))
    )

    coverage_fraction = round(aligned_ref_bp / n_ref, 4) if n_ref > 0 else 0.0
    identity_fraction = round(matching_bp / aligned_ref_bp, 6) if aligned_ref_bp > 0 else 0.0
    exact_match = len(variants) == 0 and n_ref == n_obs

    if sv_count > 0:
        warnings.append("STRUCTURAL_VARIANT_DETECTED")
    if homopolymer_slip_count > 0:
        warnings.append("HOMOPOLYMER_SLIP_CANDIDATES_DETECTED")
    if protein_altering_count > 0:
        warnings.append("PROTEIN_ALTERING_VARIANTS_IN_CDS")
    if coverage_fraction < 0.95:
        warnings.append("INCOMPLETE_PLASMID_COVERAGE")

    quality_summary = _summarize_fastq_quality(obs_phred, body.low_quality_phred)
    if quality_summary.get("has_quality") and quality_summary.get("low_quality_region_count", 0) > 0:
        warnings.append("LOW_QUALITY_CONSENSUS_REGIONS_PRESENT")

    if exact_match:
        match_status = "exact_match"
    elif sv_count > 0 or coverage_fraction < 0.90:
        match_status = "structural_discordance"
    elif protein_altering_count > 0:
        match_status = "cds_altering_variants"
    elif homopolymer_slip_count == len(variants) and homopolymer_slip_count > 0:
        match_status = "homopolymer_slips_only"
    else:
        match_status = "minor_variants_detected"

    return {
        "method": "whole_plasmid_circular_verification_v1",
        "validation": "untested",
        "match_status": match_status,
        "exact_match": exact_match,
        "reference": {
            "name": ref_rec.get("name", "expected_plasmid"),
            "sequence_id": ref_rec.get("id"),
            "revision": ref_rec.get("revision"),
            "topology": topology,
            "length_bp": n_ref,
            "sha256": ref_rec.get("sha256") or sha256(ref_seq),
        },
        "consensus": {
            "name": body.consensus_name or parsed["name"],
            "input_format": parsed["format"],
            "length_bp": n_obs,
            "length_delta_bp": n_obs - n_ref,
            "raw_sha256": parsed["raw_sha256"],
            "sequence_sha256": parsed["sequence_sha256"],
        },
        "circular_normalization": {
            "applied": circular,
            "orientation": norm["orientation"],
            "origin_rotation_bp": norm["origin_rotation_bp"],
            "anchor_kmer_len": norm["anchor_kmer_len"],
            "anchor_votes": norm["anchor_votes"],
            "forward_kmer_hits": norm["forward_kmer_hits"],
            "reverse_kmer_hits": norm["reverse_kmer_hits"],
            "possible_concatemer": is_possible_concatemer,
        },
        "summary": {
            "aligned_reference_bp": aligned_ref_bp,
            "matching_bp": matching_bp,
            "coverage_fraction": coverage_fraction,
            "identity_fraction": identity_fraction,
            **({"target_covered_bp": covered_target_bp} if target_span is not None else {}),
            "total_variants": len(variants),
            "substitution_count": substitution_count,
            "small_indel_count": small_indel_count,
            "homopolymer_slip_count": homopolymer_slip_count,
            "structural_variant_count": sv_count,
            "protein_altering_count": protein_altering_count,
        },
        "quality_summary": quality_summary,
        "variants": variants,
        "structural_variants": structural_variants,
        "warnings": warnings,
        "limitations": list(LIMITATIONS),
    }


@router.post("/quality/plasmid/verify")
def verify_plasmid_endpoint(body: WholePlasmidVerifyInput, request: Request) -> dict[str, Any]:
    """Compare a Nanopore / Plasmidsaurus whole-plasmid consensus (.fasta/.fastq) against an expected plasmid."""
    return verify_whole_plasmid(body, store=store_for(request))
