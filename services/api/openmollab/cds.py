"""Single canonical spliced-CDS variant consequence engine (Layer 1).

Shared by Sanger consensus variant annotation and site-directed mutagenesis so
single-/multi-segment CDS extraction, reverse-strand splicing, boundary disruption
detection, and amino-acid translation follow one authoritative implementation.
"""
from __future__ import annotations

from Bio.Data import CodonTable
from Bio.Seq import Seq

from .bio import reverse_complement


def _extract_valid_cds_segments(feat: dict, ref_len: int) -> tuple[list[tuple[int, int]], int] | None:
    if feat.get("type") != "CDS":
        return None
    segs = feat.get("segments") or []
    if not segs or any(seg.get("ref") for seg in segs):
        return None
    strand = -1 if segs[0].get("strand") == -1 else 1
    if any((-1 if seg.get("strand") == -1 else 1) != strand for seg in segs):
        return None
    seg_tuples = [(int(seg["start"]), int(seg["end"])) for seg in segs]
    if any(not (0 <= s < e <= ref_len) for s, e in seg_tuples):
        return None
    return seg_tuples, strand


def _classify_boundary_disruption(
    ref_start: int,
    ref_end: int,
    seg_tuples: list[tuple[int, int]],
    strand: int,
) -> str:
    s0, e0 = seg_tuples[0]
    sl, el = seg_tuples[-1]
    start_s, start_e = (s0, min(e0, s0 + 3)) if strand == 1 else (max(s0, e0 - 3), e0)
    stop_s, stop_e = (max(sl, el - 3), el) if strand == 1 else (sl, min(el, sl + 3))
    if ref_start < start_e and ref_end > start_s:
        return "start_loss"
    if ref_start < stop_e and ref_end > stop_s:
        return "stop_loss"
    if len(seg_tuples) > 1:
        return "splice_boundary_disruption"
    return "cds_boundary_disruption"


def _cds_bounding_interval(seg_tuples: list[tuple[int, int]], ref_len: int) -> list[int]:
    """Return forward-strand bounding [start, end] for single, multi-exon (forward or reverse), or origin-wrapping CDS."""
    if len(seg_tuples) == 1:
        return [seg_tuples[0][0], seg_tuples[0][1]]
    for idx in range(len(seg_tuples) - 1):
        if seg_tuples[idx][1] == ref_len and seg_tuples[idx + 1][0] == 0:
            return [seg_tuples[idx][0], seg_tuples[idx + 1][1]]
        if seg_tuples[idx][0] == 0 and seg_tuples[idx + 1][1] == ref_len:
            return [seg_tuples[idx + 1][0], seg_tuples[idx][1]]
    return [min(s for s, _ in seg_tuples), max(e for _, e in seg_tuples)]


def evaluate_cds_segments(
    ref_seq: str,
    ref_start: int,
    ref_end: int,
    replacement: str,
    seg_tuples: list[tuple[int, int]],
    strand: int,
    genetic_code: int,
    *,
    codon_context_seq: str | None = None,
    require_nonempty_translation: bool = True,
) -> dict | None:
    """Evaluate a DNA edit [ref_start, ref_end) -> replacement against one single- or multi-segment CDS."""
    ref_len = len(ref_seq)
    delta = len(replacement) - (ref_end - ref_start)
    cds_interval = _cds_bounding_interval(seg_tuples, ref_len)

    hit_idx: int | None = None
    if ref_start == ref_end:
        for idx, (s, e) in enumerate(seg_tuples):
            if s < ref_start < e:
                hit_idx = idx
                break
        if hit_idx is None and len(seg_tuples) > 1:
            for idx in range(len(seg_tuples) - 1):
                if seg_tuples[idx][1] == ref_len and seg_tuples[idx + 1][0] == 0 and ref_start in (0, ref_len):
                    hit_idx = idx if ref_start == ref_len else idx + 1
                    break
        if hit_idx is None:
            return None
    else:
        hits = [idx for idx, (s, e) in enumerate(seg_tuples) if ref_start < e and ref_end > s]
        if not hits:
            return None
        if len(hits) == 1 and seg_tuples[hits[0]][0] <= ref_start and ref_end <= seg_tuples[hits[0]][1]:
            hit_idx = hits[0]
        else:
            return {
                "cds_interval": cds_interval,
                "strand": strand,
                "consequence": _classify_boundary_disruption(ref_start, ref_end, seg_tuples, strand),
                "amino_acid_changes": [],
                "boundary_disruption": True,
                "wt_length_aa": None,
                "mutant_length_aa": None,
            }

    use_ctx = codon_context_seq is not None and delta == 0 and ref_start < ref_end
    wt_parts: list[str] = []
    mut_parts: list[str] = []
    cds_cursor = 0
    var_cds_start = 0
    var_cds_end = 0
    for idx, (s, e) in enumerate(seg_tuples):
        wt_seg = ref_seq[s:e]
        if use_ctx and codon_context_seq is not None:
            mut_seg = codon_context_seq[s:e]
        elif idx == hit_idx:
            mut_seg = ref_seq[s:ref_start] + replacement + ref_seq[ref_end:e]
        else:
            mut_seg = wt_seg
        if idx == hit_idx:
            if strand == 1:
                var_cds_start = cds_cursor + (ref_start - s)
                var_cds_end = cds_cursor + (ref_end - s)
            else:
                var_cds_start = cds_cursor + (e - ref_end)
                var_cds_end = cds_cursor + (e - ref_start)
        if strand == -1:
            wt_seg = reverse_complement(wt_seg)
            mut_seg = reverse_complement(mut_seg)
        wt_parts.append(wt_seg)
        mut_parts.append(mut_seg)
        cds_cursor += e - s

    wt_cds = "".join(wt_parts)
    mut_cds = "".join(mut_parts)
    wt_trim = wt_cds[:len(wt_cds) - len(wt_cds) % 3]
    mut_trim = mut_cds[:len(mut_cds) - len(mut_cds) % 3]
    if require_nonempty_translation and (not wt_trim or not mut_trim):
        return None
    wt_aa = str(Seq(wt_trim).translate(table=genetic_code))
    mut_aa = str(Seq(mut_trim).translate(table=genetic_code))

    if delta % 3 != 0:
        consequence = "frameshift"
        changes: list[str] = []
    elif len(wt_aa) == len(mut_aa):
        if use_ctx:
            c0 = var_cds_start // 3
            c1 = max(var_cds_start, var_cds_end - 1) // 3
            changes = [f"{a}{i + 1}{b}" for i, (a, b) in enumerate(zip(wt_aa, mut_aa)) if c0 <= i <= c1 and a != b]
        else:
            changes = [f"{a}{i + 1}{b}" for i, (a, b) in enumerate(zip(wt_aa, mut_aa)) if a != b]
        if not changes:
            consequence = "silent"
        elif any(c.endswith("*") and not c.startswith("*") for c in changes):
            consequence = "nonsense"
        elif any(c.startswith("*") and not c.endswith("*") for c in changes):
            consequence = "stop_loss"
        else:
            consequence = "missense"
    else:
        consequence = "in_frame_insertion" if delta > 0 else "in_frame_deletion"
        changes = []

    return {
        "cds_interval": cds_interval,
        "strand": strand,
        "consequence": consequence,
        "amino_acid_changes": changes,
        "boundary_disruption": False,
        "wt_length_aa": len(wt_aa),
        "mutant_length_aa": len(mut_aa),
    }


def annotate_variant_on_cds(
    ref_seq: str,
    ref_start: int,
    ref_end: int,
    replacement: str,
    features: list[dict],
    genetic_code: int,
    *,
    codon_context_seq: str | None = None,
) -> list[dict]:
    """Evaluate amino-acid effect of a consensus variant against all overlapping reference CDS features."""
    if genetic_code not in CodonTable.unambiguous_dna_by_id:
        return []
    effects: list[dict] = []
    ref_len = len(ref_seq)
    for feat in features:
        extracted = _extract_valid_cds_segments(feat, ref_len)
        if extracted is None:
            continue
        seg_tuples, strand = extracted
        outcome = evaluate_cds_segments(
            ref_seq, ref_start, ref_end, replacement, seg_tuples, strand, genetic_code,
            codon_context_seq=codon_context_seq,
        )
        if outcome is None:
            continue
        label = (feat.get("qualifiers") or {}).get("label", (feat.get("qualifiers") or {}).get("gene", ["CDS"]))[0]
        effects.append({
            "cds_label": str(label),
            "cds_interval": outcome["cds_interval"],
            "strand": outcome["strand"],
            "consequence": outcome["consequence"],
            "amino_acid_changes": outcome["amino_acid_changes"],
        })
    return effects


def evaluate_mutagenesis_cds(
    ref_seq: str,
    start: int,
    end: int,
    replacement: str,
    features: list[dict],
    genetic_code: int,
    *,
    cds_start: int | None = None,
    cds_end: int | None = None,
    cds_strand: int = 1,
    strand_explicit: bool = False,
) -> dict | None:
    """Evaluate protein effect of a mutagenesis edit using explicit CDS bounds or the first overlapping CDS feature."""
    n = len(ref_seq)
    cds_segs: list[tuple[int, int]] | None = None
    resolved_strand = cds_strand
    if cds_start is not None and cds_end is not None:
        cds_segs = [(cds_start, cds_end)]
        if not strand_explicit:
            for feat in features:
                if feat.get("type") != "CDS":
                    continue
                segs = feat.get("segments") or []
                if (
                    len(segs) == 1
                    and not segs[0].get("ref")
                    and int(segs[0]["start"]) == cds_start
                    and int(segs[0]["end"]) == cds_end
                ):
                    resolved_strand = -1 if segs[0].get("strand") == -1 else 1
                    break
    else:
        for feat in features:
            extracted = _extract_valid_cds_segments(feat, n)
            if extracted is None:
                continue
            tuples, st = extracted
            outcome = evaluate_cds_segments(
                ref_seq, start, end, replacement, tuples, st, genetic_code,
                require_nonempty_translation=False,
            )
            if outcome is not None:
                return _format_mutagenesis_effect(outcome)
        return None

    outcome = evaluate_cds_segments(
        ref_seq, start, end, replacement, cds_segs, resolved_strand, genetic_code,
        require_nonempty_translation=False,
    )
    return _format_mutagenesis_effect(outcome) if outcome is not None else None


def _format_mutagenesis_effect(outcome: dict) -> dict:
    if outcome["boundary_disruption"]:
        return {
            "consequence": outcome["consequence"],
            "cds_interval": outcome["cds_interval"],
            "cds_strand": outcome["strand"],
        }
    effect = {
        "consequence": outcome["consequence"],
        "cds_strand": outcome["strand"],
        "wt_length_aa": outcome["wt_length_aa"],
        "mutant_length_aa": outcome["mutant_length_aa"],
    }
    if outcome["amino_acid_changes"]:
        effect["changes"] = outcome["amino_acid_changes"]
    return effect
