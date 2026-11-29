"""Epigenetics engine (Layer 3): Gardiner-Garden CpG island detection, bisulfite conversion, and BSP / MSP primers.

100% offline, deterministic algorithms:
- Classic Gardiner-Garden & Frommer (1987) sliding-window CpG island finder (O(N) prefix sums)
- Sense & antisense bisulfite conversion simulation (non-CpG C->T; methylated vs unmethylated templates)
- Bisulfite Sequencing PCR (BSP) primer design avoiding CpG sites while enforcing converted non-CpG T/A bases
- Methylation-Specific PCR (MSP) paired M/U primer design anchoring 3'-terminal CpG sites with matched Tm
  and cross-template specificity verification via ``engines.simulate_pcr`` and ``thermo``
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import constructs, engines, thermo
from .bio import oligo_biophysics, reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Epigenetics (CpG islands & BSP/MSP)"])

LIMITATIONS = [
    "IN_SILICO_BISULFITE_CONVERSION_ASSUMES_COMPLETE_NON_CPG_CONVERSION",
    "GENOMIC_OFF_TARGET_SPECIFICITY_REQUIRES_LOCAL_BISULFITE_REFERENCE_CHECK",
    "COMPUTATIONAL_PRIMER_DESIGN_REQUIRES_WETLAB_VALIDATION",
]


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class CpGIslandInput(constructs.SequenceSource):
    min_length_bp: int = Field(default=200, ge=50, le=5000)
    min_gc_percent: float = Field(default=50.0, ge=30.0, le=85.0)
    min_obs_exp_cpg: float = Field(default=0.60, ge=0.20, le=1.50)
    window_bp: int = Field(default=100, ge=50, le=1000)
    step_bp: int = Field(default=1, ge=1, le=50)
    merge_gap_bp: int = Field(default=0, ge=0, le=200)


class BisulfiteConvertInput(constructs.SequenceSource):
    strand: Literal["both", "sense", "antisense"] = "both"


class BisulfitePrimerInput(constructs.SequenceSource):
    mode: Literal["bsp", "msp"] = "bsp"
    strand: Literal["sense", "antisense"] = "sense"
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    product_min: int = Field(default=120, ge=60, le=1200)
    product_max: int = Field(default=380, ge=80, le=1500)
    primer_min_bp: int = Field(default=20, ge=16, le=34)
    primer_max_bp: int = Field(default=30, ge=18, le=38)
    target_tm_c: float = Field(default=58.0, ge=46.0, le=68.0)
    tm_tolerance_c: float = Field(default=5.0, ge=1.0, le=12.0)
    max_pair_tm_diff_c: float = Field(default=3.5, ge=0.5, le=10.0)
    max_mu_tm_diff_c: float = Field(default=3.0, ge=0.5, le=10.0)
    max_cpg_in_bsp_primer: int = Field(default=0, ge=0, le=2)
    min_cpg_in_msp_primer: int = Field(default=2, ge=1, le=6)
    min_non_cpg_c_converted: int = Field(default=3, ge=1, le=10)
    max_candidates: int = Field(default=5, ge=1, le=20)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_bounds(self):
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together, or omit both")
        if self.target_start is not None and self.target_end is not None and self.target_end <= self.target_start:
            raise ValueError("target_end must exceed target_start")
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        if self.primer_min_bp > self.primer_max_bp:
            raise ValueError("primer_min_bp cannot exceed primer_max_bp")
        return self


# ---------------------------------------------------------------------------
# 1. Gardiner-Garden & Frommer (1987) CpG Island Detection
# ---------------------------------------------------------------------------


def _cpg_stats(seq: str) -> tuple[float, float, int]:
    """Return (gc_percent, obs_exp_cpg, cpg_count) for a DNA string."""
    n = len(seq)
    if n == 0:
        return 0.0, 0.0, 0
    c_cnt = seq.count("C")
    g_cnt = seq.count("G")
    cg_cnt = seq.count("CG")
    gc_pct = 100.0 * (c_cnt + g_cnt) / n
    obs_exp = (cg_cnt * n) / (c_cnt * g_cnt) if (c_cnt > 0 and g_cnt > 0) else 0.0
    return round(gc_pct, 2), round(obs_exp, 4), cg_cnt


def _detect_cpg_islands_seq(
    seq: str,
    *,
    min_length_bp: int = 200,
    min_gc_percent: float = 50.0,
    min_obs_exp_cpg: float = 0.60,
    window_bp: int = 100,
    step_bp: int = 1,
    merge_gap_bp: int = 0,
) -> dict[str, Any]:
    n = len(seq)
    overall_gc, overall_oe, total_cpg = _cpg_stats(seq)
    cpg_positions = [i for i in range(n - 1) if seq[i] == "C" and seq[i + 1] == "G"]

    win = min(window_bp, n)
    islands: list[dict[str, Any]] = []

    if n >= min_length_bp and win >= 50:
        # O(N) prefix sums for C, G, and CG dinucleotides (start index i for seq[i:i+2] == 'CG').
        c_pref = [0] * (n + 1)
        g_pref = [0] * (n + 1)
        cg_pref = [0] * (n + 1)
        for i in range(n):
            ch = seq[i]
            c_pref[i + 1] = c_pref[i] + (1 if ch == "C" else 0)
            g_pref[i + 1] = g_pref[i] + (1 if ch == "G" else 0)
            cg_pref[i + 1] = cg_pref[i] + (1 if (i + 1 < n and ch == "C" and seq[i + 1] == "G") else 0)

        def _span_metrics(s: int, e: int) -> tuple[float, float, int]:
            length = e - s
            if length <= 0:
                return 0.0, 0.0, 0
            c_cnt = c_pref[e] - c_pref[s]
            g_cnt = g_pref[e] - g_pref[s]
            cg_cnt = cg_pref[e - 1] - cg_pref[s] if length >= 2 else 0
            gc = 100.0 * (c_cnt + g_cnt) / length
            oe = (cg_cnt * length) / (c_cnt * g_cnt) if (c_cnt > 0 and g_cnt > 0) else 0.0
            return gc, oe, cg_cnt

        qualifying: list[tuple[int, int]] = []
        last_start = n - win
        for s in range(0, last_start + 1, step_bp):
            e = s + win
            gc, oe, _ = _span_metrics(s, e)
            if gc >= min_gc_percent and oe >= min_obs_exp_cpg:
                if qualifying and s <= qualifying[-1][1] + merge_gap_bp:
                    qualifying[-1] = (qualifying[-1][0], max(qualifying[-1][1], e))
                else:
                    qualifying.append((s, e))

        # Check final aligned window if step_bp > 1 skipped last_start
        if step_bp > 1 and last_start > 0 and last_start % step_bp != 0:
            gc, oe, _ = _span_metrics(last_start, n)
            if gc >= min_gc_percent and oe >= min_obs_exp_cpg:
                if qualifying and last_start <= qualifying[-1][1] + merge_gap_bp:
                    qualifying[-1] = (qualifying[-1][0], n)
                else:
                    qualifying.append((last_start, n))

        for idx, (s, e) in enumerate(qualifying, start=1):
            # Trim non-CpG flank bleed to exact [first_CG_start, last_CG_end] boundary (Takai-Jones refinement).
            cur_s, cur_e = s, e
            first_cg = seq.find("CG", cur_s, cur_e)
            last_cg = seq.rfind("CG", cur_s, cur_e)
            if first_cg != -1 and last_cg != -1 and (last_cg + 2 - first_cg) >= min_length_bp:
                cur_s, cur_e = first_cg, last_cg + 2
            # Trim ends inward if merge_gap_bp pulled overall metrics slightly below threshold.
            gc, oe, cg_cnt = _span_metrics(cur_s, cur_e)
            while (cur_e - cur_s) >= min_length_bp and (gc < min_gc_percent or oe < min_obs_exp_cpg):
                l_gc, l_oe, _ = _span_metrics(cur_s + 1, cur_e)
                r_gc, r_oe, _ = _span_metrics(cur_s, cur_e - 1)
                if (l_oe + l_gc / 100.0) >= (r_oe + r_gc / 100.0):
                    cur_s += 1
                else:
                    cur_e -= 1
                gc, oe, cg_cnt = _span_metrics(cur_s, cur_e)

            length = cur_e - cur_s
            if length >= min_length_bp and gc >= min_gc_percent and oe >= min_obs_exp_cpg:
                cpg_density = round(100.0 * cg_cnt / length, 2)
                islands.append({
                    "index": len(islands) + 1,
                    "start": cur_s,
                    "end": cur_e,
                    "length_bp": length,
                    "gc_percent": round(gc, 2),
                    "obs_exp_cpg": round(oe, 4),
                    "cpg_count": cg_cnt,
                    "cpg_density_per_100bp": cpg_density,
                })
                _ = idx

    total_island_bp = sum(int(i["length_bp"]) for i in islands)
    return {
        "method": "gardiner_garden_frommer_1987_v1",
        "validation": "untested",
        "sequence_length_bp": n,
        "overall_gc_percent": overall_gc,
        "overall_obs_exp_cpg": overall_oe,
        "total_cpg_count": total_cpg,
        "parameters": {
            "min_length_bp": min_length_bp,
            "min_gc_percent": min_gc_percent,
            "min_obs_exp_cpg": min_obs_exp_cpg,
            "window_bp": win,
            "step_bp": step_bp,
            "merge_gap_bp": merge_gap_bp,
        },
        "island_count": len(islands),
        "total_island_bp": total_island_bp,
        "island_fraction": round(total_island_bp / n, 4) if n else 0.0,
        "islands": islands,
        "cpg_positions_preview": cpg_positions[:500],
    }


def detect_cpg_islands(body: CpGIslandInput, store=None) -> dict[str, Any]:
    rec = constructs.resolve_record(store, body)
    seq = normalized(str(rec["sequence"]))
    res = _detect_cpg_islands_seq(
        seq,
        min_length_bp=body.min_length_bp,
        min_gc_percent=body.min_gc_percent,
        min_obs_exp_cpg=body.min_obs_exp_cpg,
        window_bp=body.window_bp,
        step_bp=body.step_bp,
        merge_gap_bp=body.merge_gap_bp,
    )
    return {
        "name": rec.get("name", "sequence"),
        "sha256": rec.get("sha256") or sha256(seq),
        **res,
    }


# ---------------------------------------------------------------------------
# 2. Bisulfite Conversion Simulation (Sense & Antisense, Methylated vs Unmethylated)
# ---------------------------------------------------------------------------


def _bisulfite_convert_strand(strand_5to3: str) -> dict[str, Any]:
    """Simulate bisulfite conversion on a single 5'->3' DNA strand.

    - Methylated strand: all non-CpG C -> T; C inside CG remains C.
    - Unmethylated strand: all C -> T (including CpG C -> T).
    """
    n = len(strand_5to3)
    meth_chars: list[str] = []
    unmeth_chars: list[str] = []
    cpg_c_positions: list[int] = []
    non_cpg_c_positions: list[int] = []

    for i, base in enumerate(strand_5to3):
        if base == "C":
            if i + 1 < n and strand_5to3[i + 1] == "G":
                cpg_c_positions.append(i)
                meth_chars.append("C")
                unmeth_chars.append("T")
            else:
                non_cpg_c_positions.append(i)
                meth_chars.append("T")
                unmeth_chars.append("T")
        else:
            meth_chars.append(base)
            unmeth_chars.append(base)

    meth_seq = "".join(meth_chars)
    unmeth_seq = "".join(unmeth_chars)
    return {
        "original_5to3": strand_5to3,
        "methylated_5to3": meth_seq,
        "unmethylated_5to3": unmeth_seq,
        "length_bp": n,
        "cpg_c_count": len(cpg_c_positions),
        "non_cpg_c_converted_count": len(non_cpg_c_positions),
        "cpg_c_positions": cpg_c_positions,
        "non_cpg_c_positions": non_cpg_c_positions,
        "methylated_gc_percent": oligo_biophysics(meth_seq)["gc_percent"],
        "unmethylated_gc_percent": oligo_biophysics(unmeth_seq)["gc_percent"],
    }


def simulate_bisulfite_conversion(body: BisulfiteConvertInput, store=None) -> dict[str, Any]:
    rec = constructs.resolve_record(store, body)
    seq = normalized(str(rec["sequence"]))
    out: dict[str, Any] = {
        "method": "bisulfite_conversion_simulation_v1",
        "validation": "untested",
        "name": rec.get("name", "sequence"),
        "sha256": rec.get("sha256") or sha256(seq),
        "length_bp": len(seq),
        "strand_mode": body.strand,
        "note": (
            "After sodium bisulfite treatment, sense (+) and antisense (-) strands are no longer complementary "
            "because unmethylated cytosines are converted to uracil (amplified as T) independently on each strand."
        ),
    }
    if body.strand in {"both", "sense"}:
        out["sense"] = _bisulfite_convert_strand(seq)
    if body.strand in {"both", "antisense"}:
        out["antisense"] = _bisulfite_convert_strand(reverse_complement(seq))
    return out


# ---------------------------------------------------------------------------
# 3. BSP (Bisulfite Sequencing PCR) & MSP (Methylation-Specific PCR) Primers
# ---------------------------------------------------------------------------


def _count_runs_max(seq: str) -> int:
    best = 1
    cur = 1
    for i in range(1, len(seq)):
        if seq[i] == seq[i - 1]:
            cur += 1
            best = max(best, cur)
        else:
            cur = 1
    return best if seq else 0


def _evaluate_bisulfite_oligo(
    template_5to3: str,
    start: int,
    length: int,
    *,
    side: Literal["forward", "reverse"],
    cpg_set: set[int],
    non_cpg_set: set[int],
    mode: Literal["bsp", "msp"],
    target_tm_c: float,
    tm_tolerance_c: float,
    max_cpg_in_bsp: int,
    min_cpg_in_msp: int,
    min_non_cpg_converted: int,
    conditions: thermo.Conditions,
) -> dict[str, Any] | None:
    """Score one candidate BSP or MSP primer on a bisulfite-converted template."""
    end = start + length
    if start < 0 or end > len(template_5to3):
        return None
    sub = template_5to3[start:end]
    oligo = sub if side == "forward" else reverse_complement(sub)

    if _count_runs_max(oligo) >= 7:
        return None

    # CpG dinucleotides overlapping [start, end): a CG at template position p spans {p, p+1}.
    cpg_hits: list[int] = []
    for p in range(start, end):
        if p in cpg_set or (p - 1 in cpg_set and p - 1 >= start):
            # Record each CpG dinucleotide once (by its C position).
            c_pos = p if p in cpg_set else p - 1
            if c_pos not in cpg_hits:
                cpg_hits.append(c_pos)
    cpg_count = len(cpg_hits)

    # Non-CpG cytosines converted on this strand inside [start, end).
    non_cpg_hits = [p for p in range(start, end) if p in non_cpg_set]
    non_cpg_count = len(non_cpg_hits)
    if non_cpg_count < min_non_cpg_converted:
        return None

    # Distance of closest CpG and closest non-CpG converted base from the primer's 3' end (1-based).
    if side == "forward":
        # Forward primer 3' end is at template coordinate `end - 1`.
        cpg_3p_dists = [min(end - c_pos, max(1, end - (c_pos + 1))) for c_pos in cpg_hits]
        non_cpg_3p_dists = [end - p for p in non_cpg_hits]
    else:
        # Reverse primer 3' end binds template coordinate `start`.
        cpg_3p_dists = [min((c_pos - start) + 1, max(1, (c_pos + 1 - start) + 1)) for c_pos in cpg_hits]
        non_cpg_3p_dists = [(p - start) + 1 for p in non_cpg_hits]

    min_cpg_3p_dist = min(cpg_3p_dists) if cpg_3p_dists else None
    min_non_cpg_3p_dist = min(non_cpg_3p_dists) if non_cpg_3p_dists else None

    if mode == "bsp":
        if cpg_count > max_cpg_in_bsp:
            return None
        # Ensure at least one converted non-CpG base lies in the 3' half to block unconverted DNA.
        if min_non_cpg_3p_dist is None or min_non_cpg_3p_dist > max(10, length // 2 + 2):
            return None
    else:
        # MSP requires >= min_cpg_in_msp CpGs AND at least one CpG anchored within the 3'-terminal 3 nt!
        if cpg_count < min_cpg_in_msp:
            return None
        if min_cpg_3p_dist is None or min_cpg_3p_dist > 3:
            return None

    bio = oligo_biophysics(oligo)
    gc = float(bio["gc_percent"])
    # Bisulfite-converted DNA is heavily AT-rich (especially U primers), so allow 15–70% GC.
    if gc < 15.0 or gc > 72.0:
        return None

    tm_info = thermo.calc_polymerase_tm(oligo, conditions)
    tm_c = float(tm_info["tm_c"])
    if abs(tm_c - target_tm_c) > tm_tolerance_c:
        return None

    cond = thermo.conditions_kwargs(conditions, temp_c=37.0)
    hp = thermo.safe_calc_hairpin(oligo, **cond)
    hd = thermo.safe_calc_homodimer(oligo, **cond)
    hp_dg = round(float(hp.dg) / 1000.0, 3) if hp.structure_found else 0.0
    hd_dg = round(float(hd.dg) / 1000.0, 3) if hd.structure_found else 0.0
    if hp_dg < -5.5 or hd_dg < -8.0:
        return None

    penalty = (
        abs(tm_c - target_tm_c) * 1.4
        + abs(length - 25) * 0.12
        + max(0.0, -hp_dg - 2.0) * 1.2
        + max(0.0, -hd_dg - 4.0) * 0.9
    )
    if mode == "msp" and min_cpg_3p_dist is not None:
        # Reward exact 3'-terminal CpG anchor (distance 1 > 2 > 3) and extra internal CpGs.
        penalty += (min_cpg_3p_dist - 1) * 2.5 - min(3, cpg_count - min_cpg_in_msp) * 0.8
    elif mode == "bsp" and min_non_cpg_3p_dist is not None:
        # Reward converted non-CpG T/A near the 3' end to suppress unconverted genomic template.
        penalty += min(6, min_non_cpg_3p_dist) * 0.25 - min(4, non_cpg_count - min_non_cpg_converted) * 0.3

    return {
        "sequence": oligo,
        "start": start,
        "end": end,
        "length_bp": length,
        "tm_c": round(tm_c, 2),
        "tm_model": tm_info["tm_model"],
        "gc_percent": gc,
        "hairpin_dg_kcal_mol": hp_dg,
        "homodimer_dg_kcal_mol": hd_dg,
        "cpg_count": cpg_count,
        "cpg_positions": cpg_hits,
        "closest_cpg_from_3p_nt": min_cpg_3p_dist,
        "non_cpg_converted_count": non_cpg_count,
        "closest_non_cpg_from_3p_nt": min_non_cpg_3p_dist,
        "penalty": round(penalty, 3),
    }


def _scan_bisulfite_pool(
    template_5to3: str,
    win_start: int,
    win_end: int,
    *,
    side: Literal["forward", "reverse"],
    cpg_set: set[int],
    non_cpg_set: set[int],
    mode: Literal["bsp", "msp"],
    body: BisulfitePrimerInput,
    max_keep: int = 24,
) -> list[dict[str, Any]]:
    lo = max(0, win_start)
    hi = min(len(template_5to3), win_end)
    if hi - lo < body.primer_min_bp:
        return []
    span = hi - lo
    step = 1 if span <= 600 else max(1, span // 450)
    pool: list[dict[str, Any]] = []
    for pos in range(lo, hi - body.primer_min_bp + 1, step):
        best_at_pos: dict[str, Any] | None = None
        for plen in range(body.primer_min_bp, min(body.primer_max_bp, hi - pos) + 1):
            cand = _evaluate_bisulfite_oligo(
                template_5to3,
                pos,
                plen,
                side=side,
                cpg_set=cpg_set,
                non_cpg_set=non_cpg_set,
                mode=mode,
                target_tm_c=body.target_tm_c,
                tm_tolerance_c=body.tm_tolerance_c,
                max_cpg_in_bsp=body.max_cpg_in_bsp_primer,
                min_cpg_in_msp=body.min_cpg_in_msp_primer,
                min_non_cpg_converted=body.min_non_cpg_c_converted,
                conditions=body.conditions,
            )
            if cand is not None and (best_at_pos is None or cand["penalty"] < best_at_pos["penalty"]):
                best_at_pos = cand
        if best_at_pos is not None:
            pool.append(best_at_pos)

    pool.sort(key=lambda x: (x["penalty"], x["start"]))
    # Spatial deduplication so top candidates cover distinct positions instead of 1-bp shifts.
    kept: list[dict[str, Any]] = []
    for cand in pool:
        if all(abs(int(cand["start"]) - int(k["start"])) >= 4 for k in kept):
            kept.append(cand)
            if len(kept) >= max_keep:
                break
    return kept


def _pair_bisulfite_pools(
    fwd_pool: list[dict[str, Any]],
    rev_pool: list[dict[str, Any]],
    *,
    cpg_positions: list[int],
    body: BisulfitePrimerInput,
    template_on: str,
    template_off: str | None = None,
    max_pairs: int = 12,
) -> list[dict[str, Any]]:
    cond = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    pairs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for f in fwd_pool:
        for r in rev_pool:
            if r["start"] <= f["end"]:
                continue
            amp_len = int(r["end"]) - int(f["start"])
            if not (body.product_min <= amp_len <= body.product_max):
                continue
            dt = abs(float(f["tm_c"]) - float(r["tm_c"]))
            if dt > body.max_pair_tm_diff_c:
                continue
            key = (str(f["sequence"]), str(r["sequence"]))
            if key in seen:
                continue
            seen.add(key)

            het = thermo.safe_calc_heterodimer(f["sequence"], r["sequence"], **cond)
            end_st = thermo.safe_calc_end_stability(f["sequence"], r["sequence"], **cond)
            het_dg = round(float(het.dg) / 1000.0, 3) if het.structure_found else 0.0
            end_dg = round(float(end_st.dg) / 1000.0, 3) if end_st.structure_found else 0.0
            if het_dg < -9.0 or end_dg < -6.5:
                continue

            # In-silico PCR verification on target bisulfite template.
            pcr_on = engines.simulate_pcr(
                template_on,
                f["sequence"],
                r["sequence"],
                topology="linear",
                subject="target_bisulfite",
                product_min=body.product_min,
                product_max=body.product_max,
                max_mismatches=0,
                include_amplicon_sequence=False,
            )
            if len(pcr_on["products"]) != 1:
                continue

            cross_amp = False
            cross_binding: dict[str, Any] | None = None
            if template_off is not None:
                pcr_off = engines.simulate_pcr(
                    template_off,
                    f["sequence"],
                    r["sequence"],
                    topology="linear",
                    subject="opposite_methylation_state",
                    product_min=max(40, body.product_min - 40),
                    product_max=body.product_max + 80,
                    max_mismatches=1,
                    three_prime_exact=2,
                    include_amplicon_sequence=False,
                )
                cross_amp = len(pcr_off["products"]) > 0
                if cross_amp:
                    continue
                f_off_site = template_off[f["start"]:f["end"]]
                r_off_site = reverse_complement(template_off[r["start"]:r["end"]])
                cross_binding = {
                    "forward_vs_opposite": thermo.score_primer_binding_risk(f["sequence"], f_off_site, body.conditions),
                    "reverse_vs_opposite": thermo.score_primer_binding_risk(r["sequence"], r_off_site, body.conditions),
                }

            internal_cpgs = [p for p in cpg_positions if int(f["end"]) <= p < int(r["start"])]
            mean_tm = round((float(f["tm_c"]) + float(r["tm_c"])) / 2.0, 2)
            score = round(
                float(f["penalty"])
                + float(r["penalty"])
                + dt * 1.4
                + max(0.0, -het_dg - 4.0) * 1.1
                + max(0.0, -end_dg - 3.5) * 1.4
                - min(4.0, len(internal_cpgs) * 0.25),
                3,
            )
            entry: dict[str, Any] = {
                "score": score,
                "forward": f,
                "reverse": r,
                "amplicon_start": int(f["start"]),
                "amplicon_end": int(r["end"]),
                "amplicon_length_bp": amp_len,
                "mean_tm_c": mean_tm,
                "delta_tm_c": round(dt, 2),
                "heterodimer_dg_kcal_mol": het_dg,
                "three_prime_end_dg_kcal_mol": end_dg,
                "cpg_sites_in_amplicon_count": len(internal_cpgs),
                "cpg_sites_in_amplicon": internal_cpgs[:100],
            }
            if cross_binding is not None:
                entry["cross_methylation_amplified"] = cross_amp
                entry["cross_methylation_binding_check"] = cross_binding
            pairs.append(entry)

    pairs.sort(key=lambda p: (p["score"], -p["cpg_sites_in_amplicon_count"], p["delta_tm_c"]))
    return pairs[:max_pairs]


def design_bisulfite_primers(body: BisulfitePrimerInput, store=None) -> dict[str, Any]:
    """Design offline BSP (CpG-free) or MSP (paired M/U 3'-CpG-anchored) primers."""
    rec = constructs.resolve_record(store, body)
    raw_seq = normalized(str(rec["sequence"]))
    if len(raw_seq) < 80:
        raise ApiError(422, "SEQUENCE_TOO_SHORT", "Bisulfite primer design requires a template >= 80 bp.")

    strand_seq = raw_seq if body.strand == "sense" else reverse_complement(raw_seq)
    islands_report = _detect_cpg_islands_seq(strand_seq)
    conv = _bisulfite_convert_strand(strand_seq)
    meth_seq: str = conv["methylated_5to3"]
    unmeth_seq: str = conv["unmethylated_5to3"]
    cpg_positions: list[int] = conv["cpg_c_positions"]
    cpg_set = set(cpg_positions)
    non_cpg_set = set(conv["non_cpg_c_positions"])

    n = len(strand_seq)
    if body.target_start is not None and body.target_end is not None:
        if body.target_end > n:
            raise ApiError(422, "TARGET_OUT_OF_RANGE", f"target_end ({body.target_end}) exceeds sequence length ({n}).")
        roi_start, roi_end = body.target_start, body.target_end
        roi_source = "user_specified"
    elif islands_report["islands"]:
        # Default to the CpG island with the highest CpG count.
        top_isl = max(islands_report["islands"], key=lambda x: (x["cpg_count"], x["length_bp"]))
        roi_start, roi_end = int(top_isl["start"]), int(top_isl["end"])
        roi_source = f"auto_cpg_island_{top_isl['index']}"
    else:
        roi_start, roi_end = 0, n
        roi_source = "full_sequence"

    warnings: list[str] = []
    if not islands_report["islands"]:
        warnings.append("NO_CANONICAL_CPG_ISLAND_DETECTED")

    if body.mode == "bsp":
        # Allow BSP flanking primers to sit up to 120 bp outside the ROI so they can avoid dense CpGs inside the island.
        scan_lo = max(0, roi_start - 140)
        scan_hi = min(n, roi_end + 140)
        # Because BSP primers avoid CpGs, methylated and unmethylated templates are identical at primer sites!
        fwd_pool = _scan_bisulfite_pool(
            unmeth_seq,
            scan_lo,
            max(scan_lo + body.primer_max_bp + 20, scan_hi - body.product_min),
            side="forward",
            cpg_set=cpg_set,
            non_cpg_set=non_cpg_set,
            mode="bsp",
            body=body,
            max_keep=28,
        )
        rev_pool = _scan_bisulfite_pool(
            unmeth_seq,
            min(scan_hi - body.primer_max_bp - 20, scan_lo + body.product_min),
            scan_hi,
            side="reverse",
            cpg_set=cpg_set,
            non_cpg_set=non_cpg_set,
            mode="bsp",
            body=body,
            max_keep=28,
        )
        pairs = _pair_bisulfite_pools(
            fwd_pool,
            rev_pool,
            cpg_positions=cpg_positions,
            body=body,
            template_on=unmeth_seq,
            template_off=None,
            max_pairs=body.max_candidates * 2,
        )
        # Verify each BSP pair amplifies BOTH methylated & unmethylated bisulfite templates identically.
        verified: list[dict[str, Any]] = []
        for p in pairs:
            pcr_m = engines.simulate_pcr(
                meth_seq,
                p["forward"]["sequence"],
                p["reverse"]["sequence"],
                topology="linear",
                subject="methylated_bisulfite",
                product_min=body.product_min,
                product_max=body.product_max,
                max_mismatches=0,
                include_amplicon_sequence=False,
            )
            if len(pcr_m["products"]) != 1:
                continue
            verified.append({
                **p,
                "amplifies_methylated": True,
                "amplifies_unmethylated": True,
                "unbiased_allele_capture": True,
                "rank": len(verified) + 1,
            })
            if len(verified) >= body.max_candidates:
                break

        if not verified:
            warnings.append("NO_BSP_PRIMER_PAIR_FOUND_TRY_RELAXING_CPG_OR_NON_CPG_LIMITS")
        return {
            "method": "bisulfite_bsp_primer_design_v1",
            "mode": "bsp",
            "validation": "untested",
            "name": rec.get("name", "sequence"),
            "strand": body.strand,
            "sequence_length_bp": n,
            "roi": {"start": roi_start, "end": roi_end, "source": roi_source},
            "cpg_islands": islands_report["islands"],
            "conversion_summary": {
                "cpg_c_count": conv["cpg_c_count"],
                "non_cpg_c_converted_count": conv["non_cpg_c_converted_count"],
            },
            "candidate_count": len(verified),
            "candidates": verified,
            "warnings": warnings,
            "limitations": list(LIMITATIONS),
        }

    # MSP mode: paired M (methylated-specific) and U (unmethylated-specific) primers targeting the same locus.
    scan_lo = max(0, roi_start - 40)
    scan_hi = min(n, roi_end + 40)
    m_fwd = _scan_bisulfite_pool(
        meth_seq, scan_lo, scan_hi, side="forward", cpg_set=cpg_set, non_cpg_set=non_cpg_set, mode="msp", body=body, max_keep=24
    )
    m_rev = _scan_bisulfite_pool(
        meth_seq, scan_lo, scan_hi, side="reverse", cpg_set=cpg_set, non_cpg_set=non_cpg_set, mode="msp", body=body, max_keep=24
    )
    u_fwd = _scan_bisulfite_pool(
        unmeth_seq, scan_lo, scan_hi, side="forward", cpg_set=cpg_set, non_cpg_set=non_cpg_set, mode="msp", body=body, max_keep=24
    )
    u_rev = _scan_bisulfite_pool(
        unmeth_seq, scan_lo, scan_hi, side="reverse", cpg_set=cpg_set, non_cpg_set=non_cpg_set, mode="msp", body=body, max_keep=24
    )

    m_pairs = _pair_bisulfite_pools(
        m_fwd, m_rev, cpg_positions=cpg_positions, body=body, template_on=meth_seq, template_off=unmeth_seq, max_pairs=20
    )
    u_pairs = _pair_bisulfite_pools(
        u_fwd, u_rev, cpg_positions=cpg_positions, body=body, template_on=unmeth_seq, template_off=meth_seq, max_pairs=20
    )

    matched_sets: list[dict[str, Any]] = []
    used_mu: set[tuple[str, str, str, str]] = set()
    for mp in m_pairs:
        for up in u_pairs:
            # Ensure M and U amplicons overlap substantially at the same CpG locus.
            ov = min(int(mp["amplicon_end"]), int(up["amplicon_end"])) - max(int(mp["amplicon_start"]), int(up["amplicon_start"]))
            if ov < min(60, body.product_min // 2):
                continue
            tm_gap = abs(float(mp["mean_tm_c"]) - float(up["mean_tm_c"]))
            if tm_gap > body.max_mu_tm_diff_c:
                continue
            sig = (
                str(mp["forward"]["sequence"]),
                str(mp["reverse"]["sequence"]),
                str(up["forward"]["sequence"]),
                str(up["reverse"]["sequence"]),
            )
            if sig in used_mu:
                continue
            used_mu.add(sig)
            loc_shift = abs(int(mp["amplicon_start"]) - int(up["amplicon_start"])) + abs(
                int(mp["amplicon_end"]) - int(up["amplicon_end"])
            )
            combined_score = round(
                float(mp["score"]) + float(up["score"]) + tm_gap * 2.0 + min(4.0, loc_shift / 40.0),
                3,
            )
            recommended_ta = round(min(float(mp["mean_tm_c"]), float(up["mean_tm_c"])) - 2.0, 1)
            matched_sets.append({
                "score": combined_score,
                "recommended_annealing_tm_c": recommended_ta,
                "mu_tm_diff_c": round(tm_gap, 2),
                "locus_overlap_bp": ov,
                "methylated_pair": mp,
                "unmethylated_pair": up,
            })

    matched_sets.sort(key=lambda s: (s["score"], s["mu_tm_diff_c"]))
    top_sets = [{**s, "rank": idx} for idx, s in enumerate(matched_sets[:body.max_candidates], start=1)]
    if not top_sets:
        warnings.append("NO_MATCHED_MSP_MU_PAIR_FOUND_TRY_RELAXING_TM_OR_CPG_COUNT")

    return {
        "method": "bisulfite_msp_primer_design_v1",
        "mode": "msp",
        "validation": "untested",
        "name": rec.get("name", "sequence"),
        "strand": body.strand,
        "sequence_length_bp": n,
        "roi": {"start": roi_start, "end": roi_end, "source": roi_source},
        "cpg_islands": islands_report["islands"],
        "conversion_summary": {
            "cpg_c_count": conv["cpg_c_count"],
            "non_cpg_c_converted_count": conv["non_cpg_c_converted_count"],
        },
        "m_pair_pool_count": len(m_pairs),
        "u_pair_pool_count": len(u_pairs),
        "candidate_count": len(top_sets),
        "candidates": top_sets,
        "warnings": warnings,
        "limitations": list(LIMITATIONS),
    }


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.post("/tools/epigenetics/cpg-islands")
def api_cpg_islands(body: CpGIslandInput, request: Request) -> dict[str, Any]:
    """Detect CpG islands via Gardiner-Garden & Frommer (1987) sliding-window algorithm."""
    return detect_cpg_islands(body, store=store_for(request))


@router.post("/tools/epigenetics/bisulfite-convert")
def api_bisulfite_convert(body: BisulfiteConvertInput, request: Request) -> dict[str, Any]:
    """Simulate sodium bisulfite conversion on sense and/or antisense strands (methylated vs unmethylated)."""
    return simulate_bisulfite_conversion(body, store=store_for(request))


@router.post("/tools/epigenetics/primers")
def api_bisulfite_primers(body: BisulfitePrimerInput, request: Request) -> dict[str, Any]:
    """Design BSP (CpG-free) or MSP (paired M/U 3'-CpG-anchored) bisulfite PCR primers."""
    return design_bisulfite_primers(body, store=store_for(request))
