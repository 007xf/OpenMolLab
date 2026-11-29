"""Isothermal amplification primer design engine (Layer 3): LAMP (6-primer + loops) and RPA (+ exo probe).

100% offline, deterministic algorithms routed strictly through ``thermo.py`` and ``engines.py``:
- **LAMP (Notomi 2000 / PrimerExplorer V5)**:
  - Designs F3, B3, FIP (F1c+F2), BIP (B1c+B2), and optional loop primers LF & LB.
  - Enforces standard 6-region geometric spacing, F1c/B1c > F2/B2/F3/B3 Tm gradient,
    5'/3' terminal ΔG stability (<= -4.0 kcal/mol), and all-pairs cross-primer dimer filtering.
- **RPA (TwistDx / TwistAmp)**:
  - Designs 30–35 nt long primers (100–500 bp amplicon) using ``thermo.safe_calc_*`` wrappers.
  - Filters palindromes, homopolymers, strong hairpins/dimers, and supports optional 46–52 nt
    internal exo probe design with annotated dT-FAM / THF / dT-BHQ1 positions.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import constructs, engines, thermo
from .bio import oligo_biophysics, reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Isothermal amplification (LAMP / RPA)"])

LIMITATIONS = [
    "ISOTHERMAL_PRIMER_SETS_REQUIRE_EMPIRICAL_OPTIMIZATION_OF_MG2_BETAIN_AND_TEMP",
    "GENOMIC_CROSS_REACTIVITY_REQUIRES_LOCAL_BLAST_SPECIFICITY_SCREENING",
    "COMPUTATIONAL_DESIGN_IS_UNTESTED_IN_WETLAB",
]


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class LampDesignInput(constructs.SequenceSource):
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    include_loop_primers: bool = True
    fip_bip_linker: Literal["", "TTTT"] = ""
    amplicon_min_bp: int = Field(default=120, ge=90, le=300)
    amplicon_max_bp: int = Field(default=200, ge=110, le=350)
    loop_span_min_bp: int = Field(default=38, ge=30, le=90)
    loop_span_max_bp: int = Field(default=68, ge=40, le=110)
    outer_tm_min_c: float = Field(default=55.0, ge=48.0, le=66.0)
    outer_tm_max_c: float = Field(default=63.0, ge=52.0, le=70.0)
    inner_tm_min_c: float = Field(default=62.0, ge=54.0, le=72.0)
    inner_tm_max_c: float = Field(default=69.0, ge=58.0, le=76.0)
    min_tm_gradient_c: float = Field(default=2.5, ge=0.5, le=10.0)
    end_stability_dg_max: float = Field(default=-4.0, ge=-10.0, le=-1.5)
    max_candidates: int = Field(default=5, ge=1, le=15)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_bounds(self):
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together, or omit both")
        if self.target_start is not None and self.target_end is not None and self.target_end <= self.target_start:
            raise ValueError("target_end must exceed target_start")
        if self.amplicon_min_bp > self.amplicon_max_bp:
            raise ValueError("amplicon_min_bp cannot exceed amplicon_max_bp")
        if self.loop_span_min_bp > self.loop_span_max_bp:
            raise ValueError("loop_span_min_bp cannot exceed loop_span_max_bp")
        if self.outer_tm_min_c > self.outer_tm_max_c:
            raise ValueError("outer_tm_min_c cannot exceed outer_tm_max_c")
        if self.inner_tm_min_c > self.inner_tm_max_c:
            raise ValueError("inner_tm_min_c cannot exceed inner_tm_max_c")
        return self


class RpaDesignInput(constructs.SequenceSource):
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    product_min: int = Field(default=100, ge=80, le=600)
    product_max: int = Field(default=500, ge=100, le=800)
    primer_min_bp: int = Field(default=30, ge=28, le=36)
    primer_max_bp: int = Field(default=35, ge=30, le=38)
    min_gc_percent: float = Field(default=30.0, ge=15.0, le=60.0)
    max_gc_percent: float = Field(default=70.0, ge=40.0, le=85.0)
    max_homopolymer_bp: int = Field(default=4, ge=3, le=8)
    reaction_temp_c: float = Field(default=39.0, ge=35.0, le=45.0)
    include_exo_probe: bool = True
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
        if self.min_gc_percent > self.max_gc_percent:
            raise ValueError("min_gc_percent cannot exceed max_gc_percent")
        return self


# ---------------------------------------------------------------------------
# Shared Sequence & Thermodynamic Helpers
# ---------------------------------------------------------------------------


def _max_homopolymer(seq: str) -> tuple[int, int]:
    """Return (max_any_run, max_g_run)."""
    max_any = 0
    max_g = 0
    cur = 0
    prev = ""
    for ch in seq:
        if ch == prev:
            cur += 1
        else:
            prev = ch
            cur = 1
        max_any = max(max_any, cur)
        if ch == "G" and cur > max_g:
            max_g = cur
    return max_any, max_g


def _has_palindrome(seq: str, min_len: int = 6) -> bool:
    """Return True if seq contains an exact self-complementary palindromic substring >= min_len."""
    if min_len % 2 != 0:
        min_len += 1
    n = len(seq)
    for i in range(n - min_len + 1):
        sub = seq[i:i + min_len]
        if sub == reverse_complement(sub):
            return True
    return False


# ---------------------------------------------------------------------------
# 1. LAMP (Loop-Mediated Isothermal Amplification) 6-Region + Loop Primers
# ---------------------------------------------------------------------------


def _score_lamp_segment(
    seq: str,
    start: int,
    length: int,
    *,
    sense: bool,
    tm_min: float,
    tm_max: float,
    tm_opt: float,
    end_side: Literal["3prime", "5prime"],
    end_dg_max: float,
    conditions: thermo.Conditions,
    cond_37: dict[str, Any],
) -> dict[str, Any] | None:
    """Evaluate one candidate LAMP region (F3, F2, F1c, B1c, B2, B3, LF, or LB)."""
    end = start + length
    if start < 0 or end > len(seq):
        return None
    raw = seq[start:end]
    oligo = raw if sense else reverse_complement(raw)

    max_run, max_g = _max_homopolymer(oligo)
    if max_run >= 5 or max_g >= 4:
        return None

    bio = oligo_biophysics(oligo)
    gc = float(bio["gc_percent"])
    if gc < 35.0 or gc > 68.0:
        return None

    tm_info = thermo.calc_polymerase_tm(oligo, conditions)
    tm_c = float(tm_info["tm_c"])
    if tm_c < tm_min or tm_c > tm_max:
        return None

    # PrimerExplorer terminal stability rule: 5-nt end duplex ΔG <= -4.0 kcal/mol (at 60 °C or 37 °C).
    # PrimerExplorer reports 5-nt NN ΔG at 37 °C (typically -4.0 to -8.5 kcal/mol).
    end_5mer = oligo[-5:] if end_side == "3prime" else oligo[:5]
    end_dg = thermo.calc_terminal_duplex_dg(end_5mer, temp_c=37.0, conditions=conditions)
    if end_dg > end_dg_max:
        return None

    hp = thermo.safe_calc_hairpin(oligo, **cond_37)
    hp_dg = round(float(hp.dg) / 1000.0, 3) if hp.structure_found else 0.0
    if hp_dg < -5.5:
        return None

    pen = (
        abs(tm_c - tm_opt) * 1.4
        + abs(gc - 52.0) * 0.06
        + max(0.0, -hp_dg - 2.0) * 1.1
        + max(0.0, end_dg - (-5.0)) * 0.5
    )
    return {
        "sequence": oligo,
        "start": start,
        "end": end,
        "length_bp": length,
        "strand": 1 if sense else -1,
        "tm_c": round(tm_c, 2),
        "gc_percent": gc,
        "terminal_end_checked": end_side,
        "terminal_5nt_dg_kcal_mol": end_dg,
        "hairpin_dg_kcal_mol": hp_dg,
        "penalty": round(pen, 3),
    }


def _scan_lamp_region_pool(
    seq: str,
    win_start: int,
    win_end: int,
    *,
    len_range: tuple[int, int],
    sense: bool,
    tm_min: float,
    tm_max: float,
    tm_opt: float,
    end_side: Literal["3prime", "5prime"],
    end_dg_max: float,
    conditions: thermo.Conditions,
    cond_37: dict[str, Any],
    step: int = 1,
    max_keep: int = 24,
) -> list[dict[str, Any]]:
    lo = max(0, win_start)
    hi = min(len(seq), win_end)
    min_l, max_l = len_range
    if hi - lo < min_l:
        return []
    found: list[dict[str, Any]] = []
    for pos in range(lo, hi - min_l + 1, step):
        best: dict[str, Any] | None = None
        for plen in range(min_l, min(max_l, hi - pos) + 1):
            c = _score_lamp_segment(
                seq,
                pos,
                plen,
                sense=sense,
                tm_min=tm_min,
                tm_max=tm_max,
                tm_opt=tm_opt,
                end_side=end_side,
                end_dg_max=end_dg_max,
                conditions=conditions,
                cond_37=cond_37,
            )
            if c is not None and (best is None or c["penalty"] < best["penalty"]):
                best = c
        if best is not None:
            found.append(best)

    found.sort(key=lambda x: (x["penalty"], x["start"]))
    # Spatial diversity pruning so downstream geometric matching covers the full window.
    kept: list[dict[str, Any]] = []
    for item in found:
        if all(abs(int(item["start"]) - int(k["start"])) >= 3 for k in kept):
            kept.append(item)
            if len(kept) >= max_keep:
                break
    return kept


def _check_lamp_dimer_matrix(primers: dict[str, str], cond_37: dict[str, Any]) -> tuple[bool, float, float, list[dict[str, Any]]]:
    """Screen all primer pairs (homodimer + heterodimer + 3' end stability) via thermo.py."""
    names = list(primers.keys())
    worst_het = 0.0
    worst_3p = 0.0
    interactions: list[dict[str, Any]] = []
    for i in range(len(names)):
        for j in range(i, len(names)):
            n1, n2 = names[i], names[j]
            s1, s2 = primers[n1], primers[n2]
            if i == j:
                res = thermo.safe_calc_homodimer(s1, **cond_37)
            else:
                res = thermo.safe_calc_heterodimer(s1, s2, **cond_37)
            dg = round(float(res.dg) / 1000.0, 3) if res.structure_found else 0.0
            e12 = thermo.safe_calc_end_stability(s1, s2, **cond_37)
            e21 = thermo.safe_calc_end_stability(s2, s1, **cond_37)
            edg = round(min(float(e12.dg) if e12.structure_found else 0.0, float(e21.dg) if e21.structure_found else 0.0) / 1000.0, 3)
            worst_het = min(worst_het, dg)
            worst_3p = min(worst_3p, edg)
            if dg <= -6.0 or edg <= -4.0:
                interactions.append({"pair": [n1, n2], "dimer_dg_kcal_mol": dg, "three_prime_dg_kcal_mol": edg})
    passed = worst_het >= -10.5 and worst_3p >= -6.5
    return passed, round(worst_het, 3), round(worst_3p, 3), interactions


def design_lamp_primers(body: LampDesignInput, store=None) -> dict[str, Any]:
    """Design standard 6-region LAMP primer sets (F3, B3, FIP, BIP + optional LF/LB)."""
    rec = constructs.resolve_record(store, body)
    full_seq = normalized(str(rec["sequence"]))
    n = len(full_seq)
    if n < 180:
        raise ApiError(422, "SEQUENCE_TOO_SHORT", "LAMP primer design requires a template >= 180 bp.")

    if body.target_start is not None and body.target_end is not None:
        if body.target_end > n:
            raise ApiError(422, "TARGET_OUT_OF_RANGE", f"target_end ({body.target_end}) exceeds sequence length ({n}).")
        win_s, win_e = body.target_start, body.target_end
    else:
        win_s, win_e = 0, min(n, 2000)

    if win_e - win_s < 180:
        raise ApiError(422, "TARGET_WINDOW_TOO_SHORT", "Target window for LAMP must be >= 180 bp.")

    seq = full_seq[win_s:win_e]
    wlen = len(seq)
    cond_37 = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    step = 1 if wlen <= 600 else max(2, wlen // 350)

    outer_opt = round((body.outer_tm_min_c + body.outer_tm_max_c) / 2.0, 1)
    inner_opt = round((body.inner_tm_min_c + body.inner_tm_max_c) / 2.0, 1)

    # Pre-scan all 6 canonical region pools once across the target window.
    f1c_pool = _scan_lamp_region_pool(
        seq, 55, wlen - 100, len_range=(18, 25), sense=False,
        tm_min=body.inner_tm_min_c, tm_max=body.inner_tm_max_c, tm_opt=inner_opt,
        end_side="5prime", end_dg_max=body.end_stability_dg_max, conditions=body.conditions, cond_37=cond_37,
        step=step, max_keep=36,
    )
    b1c_pool = _scan_lamp_region_pool(
        seq, 75, wlen - 55, len_range=(18, 25), sense=True,
        tm_min=body.inner_tm_min_c, tm_max=body.inner_tm_max_c, tm_opt=inner_opt,
        end_side="5prime", end_dg_max=body.end_stability_dg_max, conditions=body.conditions, cond_37=cond_37,
        step=step, max_keep=36,
    )

    # Build valid F-half tuples (F3, F2, F1c) and B-half tuples (B1c, B2, B3).
    f_halves: list[dict[str, Any]] = []
    for f1c in f1c_pool:
        # F2 must satisfy: loop_span_min <= f1c_end - f2_start <= loop_span_max and f2_end <= f1c_start
        f2_lo = max(18, int(f1c["end"]) - body.loop_span_max_bp)
        f2_hi = min(int(f1c["start"]), int(f1c["end"]) - body.loop_span_min_bp + 24)
        if f2_hi - f2_lo < 17:
            continue
        f2_cands = _scan_lamp_region_pool(
            seq, f2_lo, f2_hi, len_range=(17, 23), sense=True,
            tm_min=body.outer_tm_min_c, tm_max=min(body.outer_tm_max_c, float(f1c["tm_c"]) - body.min_tm_gradient_c),
            tm_opt=outer_opt, end_side="3prime", end_dg_max=body.end_stability_dg_max,
            conditions=body.conditions, cond_37=cond_37, step=1, max_keep=6,
        )
        for f2 in f2_cands:
            loop_f = int(f1c["end"]) - int(f2["start"])
            if not (body.loop_span_min_bp <= loop_f <= body.loop_span_max_bp) or int(f2["end"]) > int(f1c["start"]):
                continue
            f3_lo = max(0, int(f2["start"]) - 60)
            f3_hi = int(f2["start"])
            f3_cands = _scan_lamp_region_pool(
                seq, f3_lo, f3_hi, len_range=(17, 23), sense=True,
                tm_min=body.outer_tm_min_c, tm_max=body.outer_tm_max_c,
                tm_opt=outer_opt, end_side="3prime", end_dg_max=body.end_stability_dg_max,
                conditions=body.conditions, cond_37=cond_37, step=1, max_keep=3,
            )
            if not f3_cands:
                continue
            f3 = f3_cands[0]
            fip_seq = f1c["sequence"] + body.fip_bip_linker + f2["sequence"]
            fip_hp = thermo.safe_calc_hairpin(fip_seq, **cond_37)
            fip_hp_dg = round(float(fip_hp.dg) / 1000.0, 3) if fip_hp.structure_found else 0.0
            if fip_hp_dg < -8.0:
                continue
            f_halves.append({
                "F3": f3, "F2": f2, "F1c": f1c,
                "FIP_sequence": fip_seq,
                "FIP_hairpin_dg_kcal_mol": fip_hp_dg,
                "loop_span_bp": loop_f,
                "penalty": round(float(f3["penalty"]) + float(f2["penalty"]) + float(f1c["penalty"]) + max(0.0, -fip_hp_dg - 3.5), 3),
            })
            break

    b_halves: list[dict[str, Any]] = []
    for b1c in b1c_pool:
        b2_lo = int(b1c["end"])
        b2_hi = min(wlen - 18, int(b1c["start"]) + body.loop_span_max_bp)
        if b2_hi - b2_lo < 17:
            continue
        b2_cands = _scan_lamp_region_pool(
            seq, b2_lo, b2_hi, len_range=(17, 23), sense=False,
            tm_min=body.outer_tm_min_c, tm_max=min(body.outer_tm_max_c, float(b1c["tm_c"]) - body.min_tm_gradient_c),
            tm_opt=outer_opt, end_side="3prime", end_dg_max=body.end_stability_dg_max,
            conditions=body.conditions, cond_37=cond_37, step=1, max_keep=6,
        )
        for b2 in b2_cands:
            loop_b = int(b2["end"]) - int(b1c["start"])
            if not (body.loop_span_min_bp <= loop_b <= body.loop_span_max_bp) or int(b2["start"]) < int(b1c["end"]):
                continue
            b3_lo = int(b2["end"])
            b3_hi = min(wlen, int(b2["end"]) + 60)
            b3_cands = _scan_lamp_region_pool(
                seq, b3_lo, b3_hi, len_range=(17, 23), sense=False,
                tm_min=body.outer_tm_min_c, tm_max=body.outer_tm_max_c,
                tm_opt=outer_opt, end_side="3prime", end_dg_max=body.end_stability_dg_max,
                conditions=body.conditions, cond_37=cond_37, step=1, max_keep=3,
            )
            if not b3_cands:
                continue
            b3 = b3_cands[0]
            bip_seq = b1c["sequence"] + body.fip_bip_linker + b2["sequence"]
            bip_hp = thermo.safe_calc_hairpin(bip_seq, **cond_37)
            bip_hp_dg = round(float(bip_hp.dg) / 1000.0, 3) if bip_hp.structure_found else 0.0
            if bip_hp_dg < -8.0:
                continue
            b_halves.append({
                "B1c": b1c, "B2": b2, "B3": b3,
                "BIP_sequence": bip_seq,
                "BIP_hairpin_dg_kcal_mol": bip_hp_dg,
                "loop_span_bp": loop_b,
                "penalty": round(float(b1c["penalty"]) + float(b2["penalty"]) + float(b3["penalty"]) + max(0.0, -bip_hp_dg - 3.5), 3),
            })
            break

    f_halves.sort(key=lambda x: x["penalty"])
    b_halves.sort(key=lambda x: x["penalty"])

    def _shift_coord(reg: dict[str, Any]) -> dict[str, Any]:
        return {**reg, "start": int(reg["start"]) + win_s, "end": int(reg["end"]) + win_s}

    sets: list[dict[str, Any]] = []
    used_keys: set[tuple[int, int]] = set()
    for fh in f_halves[:24]:
        f1c_e = int(fh["F1c"]["end"])
        f2_s = int(fh["F2"]["start"])
        for bh in b_halves[:24]:
            b1c_s = int(bh["B1c"]["start"])
            b2_e = int(bh["B2"]["end"])
            inner_gap = b1c_s - f1c_e
            if inner_gap < 0 or inner_gap > 100:
                continue
            core_amp = b2_e - f2_s
            if not (body.amplicon_min_bp <= core_amp <= body.amplicon_max_bp):
                continue
            key = (f2_s // 8, b2_e // 8)
            if key in used_keys:
                continue

            core_map = {
                "F3": str(fh["F3"]["sequence"]),
                "B3": str(bh["B3"]["sequence"]),
                "FIP": str(fh["FIP_sequence"]),
                "BIP": str(bh["BIP_sequence"]),
            }
            ok_dimer, worst_het, worst_3p, interactions = _check_lamp_dimer_matrix(core_map, cond_37)
            if not ok_dimer:
                continue

            # Optional Loop Primers LF (antisense between F2 & F1c) and LB (sense between B1c & B2).
            lf_pick: dict[str, Any] | None = None
            lb_pick: dict[str, Any] | None = None
            if body.include_loop_primers:
                lf_lo, lf_hi = int(fh["F2"]["end"]), int(fh["F1c"]["start"])
                if lf_hi - lf_lo >= 15:
                    lf_cands = _scan_lamp_region_pool(
                        seq, lf_lo, lf_hi, len_range=(15, 24), sense=False,
                        tm_min=body.outer_tm_min_c, tm_max=body.inner_tm_max_c, tm_opt=63.0,
                        end_side="3prime", end_dg_max=body.end_stability_dg_max,
                        conditions=body.conditions, cond_37=cond_37, step=1, max_keep=4,
                    )
                    for cand in lf_cands:
                        ok_lf, wh, w3, inter = _check_lamp_dimer_matrix({**core_map, "LF": str(cand["sequence"])}, cond_37)
                        if ok_lf:
                            lf_pick = cand
                            core_map["LF"] = str(cand["sequence"])
                            worst_het, worst_3p, interactions = wh, w3, inter
                            break

                lb_lo, lb_hi = int(bh["B1c"]["end"]), int(bh["B2"]["start"])
                if lb_hi - lb_lo >= 15:
                    lb_cands = _scan_lamp_region_pool(
                        seq, lb_lo, lb_hi, len_range=(15, 24), sense=True,
                        tm_min=body.outer_tm_min_c, tm_max=body.inner_tm_max_c, tm_opt=63.0,
                        end_side="3prime", end_dg_max=body.end_stability_dg_max,
                        conditions=body.conditions, cond_37=cond_37, step=1, max_keep=4,
                    )
                    for cand in lb_cands:
                        ok_lb, wh, w3, inter = _check_lamp_dimer_matrix({**core_map, "LB": str(cand["sequence"])}, cond_37)
                        if ok_lb:
                            lb_pick = cand
                            core_map["LB"] = str(cand["sequence"])
                            worst_het, worst_3p, interactions = wh, w3, inter
                            break

            used_keys.add(key)
            f_grad = round(float(fh["F1c"]["tm_c"]) - float(fh["F2"]["tm_c"]), 2)
            b_grad = round(float(bh["B1c"]["tm_c"]) - float(bh["B2"]["tm_c"]), 2)
            total_span = int(bh["B3"]["end"]) - int(fh["F3"]["start"])
            loop_bonus = (1.5 if lf_pick else 0.0) + (1.5 if lb_pick else 0.0)
            score = round(
                float(fh["penalty"])
                + float(bh["penalty"])
                + abs(inner_gap - 20) * 0.04
                + max(0.0, -worst_het - 5.0) * 1.1
                + max(0.0, -worst_3p - 3.5) * 1.4
                - loop_bonus,
                3,
            )

            primers_out: dict[str, Any] = {
                "F3": _shift_coord(fh["F3"]),
                "B3": _shift_coord(bh["B3"]),
                "FIP": {
                    "sequence": fh["FIP_sequence"],
                    "length_bp": len(fh["FIP_sequence"]),
                    "linker": body.fip_bip_linker,
                    "F1c": _shift_coord(fh["F1c"]),
                    "F2": _shift_coord(fh["F2"]),
                    "hairpin_dg_kcal_mol": fh["FIP_hairpin_dg_kcal_mol"],
                },
                "BIP": {
                    "sequence": bh["BIP_sequence"],
                    "length_bp": len(bh["BIP_sequence"]),
                    "linker": body.fip_bip_linker,
                    "B1c": _shift_coord(bh["B1c"]),
                    "B2": _shift_coord(bh["B2"]),
                    "hairpin_dg_kcal_mol": bh["BIP_hairpin_dg_kcal_mol"],
                },
            }
            if lf_pick is not None:
                primers_out["LF"] = _shift_coord(lf_pick)
            if lb_pick is not None:
                primers_out["LB"] = _shift_coord(lb_pick)

            sets.append({
                "score": score,
                "primer_count": 4 + (1 if lf_pick else 0) + (1 if lb_pick else 0),
                "has_loop_primers": {"LF": lf_pick is not None, "LB": lb_pick is not None},
                "geometry": {
                    "outer_span_bp": total_span,
                    "core_amplicon_f2_b2_bp": core_amp,
                    "f_loop_span_bp": fh["loop_span_bp"],
                    "b_loop_span_bp": bh["loop_span_bp"],
                    "f3_f2_gap_bp": int(fh["F2"]["start"]) - int(fh["F3"]["end"]),
                    "f1c_b1c_gap_bp": inner_gap,
                    "b2_b3_gap_bp": int(bh["B3"]["start"]) - int(bh["B2"]["end"]),
                },
                "tm_gradient": {
                    "f1c_minus_f2_c": f_grad,
                    "b1c_minus_b2_c": b_grad,
                    "gradient_satisfied": f_grad >= body.min_tm_gradient_c and b_grad >= body.min_tm_gradient_c,
                },
                "dimer_screen": {
                    "worst_dimer_dg_kcal_mol": worst_het,
                    "worst_three_prime_dg_kcal_mol": worst_3p,
                    "notable_interactions": interactions,
                },
                "primers": primers_out,
            })
            if len(sets) >= body.max_candidates * 4:
                break
        if len(sets) >= body.max_candidates * 4:
            break

    sets.sort(key=lambda s: (s["score"], -s["primer_count"]))
    top = [{**s, "rank": idx} for idx, s in enumerate(sets[:body.max_candidates], start=1)]
    warnings: list[str] = []
    if not top:
        warnings.append("NO_LAMP_PRIMER_SET_FOUND_TRY_RELAXING_TM_OR_END_STABILITY")
    elif body.include_loop_primers and all(not (c["has_loop_primers"]["LF"] or c["has_loop_primers"]["LB"]) for c in top):
        warnings.append("LOOP_PRIMERS_NOT_FOUND_IN_COMPACT_LOOP_REGIONS")

    return {
        "method": "lamp_6region_primer_design_v1",
        "validation": "untested",
        "name": rec.get("name", "sequence"),
        "sha256": rec.get("sha256") or sha256(full_seq),
        "target_window": {"start": win_s, "end": win_e, "length_bp": wlen},
        "candidate_count": len(top),
        "candidates": top,
        "warnings": warnings,
        "limitations": list(LIMITATIONS),
    }


# ---------------------------------------------------------------------------
# 2. RPA (Recombinase Polymerase Amplification) 30–35 nt Primers + Exo Probe
# ---------------------------------------------------------------------------


def _design_rpa_exo_probe(
    seq: str,
    win_start: int,
    win_end: int,
    *,
    fwd_seq: str,
    rev_seq: str,
    temp_c: float,
    conditions: thermo.Conditions,
) -> dict[str, Any] | None:
    """Design a 46–52 nt TwistAmp internal exo probe with dT-FAM / THF / dT-BHQ1 annotations."""
    if win_end - win_start < 46:
        return None
    cond = thermo.conditions_kwargs(conditions, temp_c=temp_c)
    best: dict[str, Any] | None = None

    for strand in (1, -1):
        sub_len = win_end - win_start
        step = 1 if sub_len <= 160 else max(1, sub_len // 120)
        for pos in range(win_start, win_end - 46 + 1, step):
            for plen in (48, 50, 46, 52):
                if pos + plen > win_end:
                    continue
                raw = seq[pos:pos + plen]
                probe = raw if strand == 1 else reverse_complement(raw)
                max_run, max_g = _max_homopolymer(probe)
                if max_run >= 5 or max_g >= 4:
                    continue
                bio = oligo_biophysics(probe)
                gc = float(bio["gc_percent"])
                if gc < 30.0 or gc > 68.0:
                    continue

                # Locate a TwistAmp exo fluorophore-THF-quencher triad:
                # dT-FAM at p1 in [28..34], THF at p_thf in [p1+1..p1+2], dT-BHQ1 at p2 in [p_thf+1..p_thf+2]
                # with >= 14 nt downstream of p_thf for exonuclease III cleavage stability.
                triad: tuple[int, int, int] | None = None
                for p1 in range(28, min(35, plen - 16)):
                    if probe[p1] != "T":
                        continue
                    for gap1 in (1, 2):
                        p_thf = p1 + gap1
                        if plen - p_thf - 1 < 14:
                            continue
                        for gap2 in (1, 2):
                            p2 = p_thf + gap2
                            if p2 < plen - 12 and probe[p2] == "T":
                                triad = (p1, p_thf, p2)
                                break
                        if triad is not None:
                            break
                    if triad is not None:
                        break
                if triad is None:
                    continue

                hp = thermo.safe_calc_hairpin(probe, **cond)
                hp_dg = round(float(hp.dg) / 1000.0, 3) if hp.structure_found else 0.0
                if hp_dg < -6.0:
                    continue
                h_f = thermo.safe_calc_heterodimer(probe, fwd_seq, **cond)
                h_r = thermo.safe_calc_heterodimer(probe, rev_seq, **cond)
                hf_dg = round(float(h_f.dg) / 1000.0, 3) if h_f.structure_found else 0.0
                hr_dg = round(float(h_r.dg) / 1000.0, 3) if h_r.structure_found else 0.0
                if min(hf_dg, hr_dg) < -9.0:
                    continue

                p1, p_thf, p2 = triad
                pen = abs(gc - 50.0) * 0.08 + max(0.0, -hp_dg - 2.0) * 1.2 + max(0.0, -min(hf_dg, hr_dg) - 4.0)
                if best is None or pen < best["penalty"]:
                    annotated = (
                        probe[:p1]
                        + "[dT-FAM]"
                        + probe[p1 + 1:p_thf]
                        + "[THF]"
                        + probe[p_thf + 1:p2]
                        + "[dT-BHQ1]"
                        + probe[p2 + 1:]
                        + "-[3'C3-spacer]"
                    )
                    best = {
                        "sequence": probe,
                        "annotated_sequence": annotated,
                        "start": pos,
                        "end": pos + plen,
                        "length_bp": plen,
                        "strand": strand,
                        "gc_percent": gc,
                        "tm_c": round(float(thermo.calc_polymerase_tm(probe, conditions)["tm_c"]), 2),
                        "hairpin_dg_kcal_mol": hp_dg,
                        "worst_primer_dimer_dg_kcal_mol": min(hf_dg, hr_dg),
                        "fluorophore_dt_pos": p1,
                        "thf_abasic_pos": p_thf,
                        "quencher_dt_pos": p2,
                        "downstream_3p_bp": plen - p_thf - 1,
                        "penalty": round(pen, 3),
                    }
                    if pen <= 1.2:
                        return best
    return best


def design_rpa_primers(body: RpaDesignInput, store=None) -> dict[str, Any]:
    """Design 30–35 nt RPA primers (100–500 bp amplicons) and optional internal exo probe."""
    rec = constructs.resolve_record(store, body)
    full_seq = normalized(str(rec["sequence"]))
    n = len(full_seq)
    if n < max(120, body.product_min):
        raise ApiError(422, "SEQUENCE_TOO_SHORT", f"RPA design requires a sequence >= {max(120, body.product_min)} bp.")

    if body.target_start is not None and body.target_end is not None:
        if body.target_end > n:
            raise ApiError(422, "TARGET_OUT_OF_RANGE", f"target_end ({body.target_end}) exceeds sequence length ({n}).")
        win_s, win_e = body.target_start, body.target_end
    else:
        win_s, win_e = 0, min(n, 2500)

    seq = full_seq[win_s:win_e]
    wlen = len(seq)
    cond = thermo.conditions_kwargs(body.conditions, temp_c=body.reaction_temp_c)

    def _scan_rpa_side(side: Literal["forward", "reverse"]) -> list[dict[str, Any]]:
        step = 1 if wlen <= 700 else max(2, wlen // 450)
        pool: list[dict[str, Any]] = []
        for pos in range(0, wlen - body.primer_min_bp + 1, step):
            best_at: dict[str, Any] | None = None
            for plen in range(body.primer_min_bp, min(body.primer_max_bp, wlen - pos) + 1):
                raw = seq[pos:pos + plen]
                oligo = raw if side == "forward" else reverse_complement(raw)
                max_run, max_g = _max_homopolymer(oligo)
                if max_run > body.max_homopolymer_bp or max_g >= 4:
                    continue
                # TwistDx guidelines: avoid 5' poly-G (GGG in first 5 nt) and palindromes >= 6 bp.
                if "GGG" in oligo[:5]:
                    continue
                if _has_palindrome(oligo, min_len=6):
                    continue
                bio = oligo_biophysics(oligo)
                gc = float(bio["gc_percent"])
                if gc < body.min_gc_percent or gc > body.max_gc_percent:
                    continue
                hp = thermo.safe_calc_hairpin(oligo, **cond)
                hd = thermo.safe_calc_homodimer(oligo, **cond)
                hp_dg = round(float(hp.dg) / 1000.0, 3) if hp.structure_found else 0.0
                hd_dg = round(float(hd.dg) / 1000.0, 3) if hd.structure_found else 0.0
                if hp_dg < -5.5 or hd_dg < -8.5:
                    continue
                tm_c = round(float(thermo.calc_polymerase_tm(oligo, body.conditions)["tm_c"]), 2)
                tail3 = oligo[-3:]
                gc_3p = sum(1 for b in tail3 if b in "GC")
                clamp_pen = 0.0 if gc_3p in (1, 2) else (0.9 if gc_3p == 0 else 0.6)
                pen = (
                    abs(gc - 50.0) * 0.08
                    + abs(plen - 32) * 0.15
                    + clamp_pen
                    + max(0.0, -hp_dg - 1.5) * 1.3
                    + max(0.0, -hd_dg - 4.0) * 0.9
                )
                cand = {
                    "sequence": oligo,
                    "start": pos,
                    "end": pos + plen,
                    "length_bp": plen,
                    "tm_c": tm_c,
                    "gc_percent": gc,
                    "three_prime_gc_count": gc_3p,
                    "hairpin_dg_kcal_mol": hp_dg,
                    "homodimer_dg_kcal_mol": hd_dg,
                    "penalty": round(pen, 3),
                }
                if best_at is None or cand["penalty"] < best_at["penalty"]:
                    best_at = cand
            if best_at is not None:
                pool.append(best_at)
        pool.sort(key=lambda x: (x["penalty"], x["start"]))
        kept: list[dict[str, Any]] = []
        for item in pool:
            if all(abs(int(item["start"]) - int(k["start"])) >= 6 for k in kept):
                kept.append(item)
                if len(kept) >= 28:
                    break
        return kept

    fwd_pool = _scan_rpa_side("forward")
    rev_pool = _scan_rpa_side("reverse")

    pairs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for f in fwd_pool:
        for r in rev_pool:
            if r["start"] <= f["end"]:
                continue
            amp_len = int(r["end"]) - int(f["start"])
            if not (body.product_min <= amp_len <= body.product_max):
                continue
            if body.include_exo_probe and (int(r["start"]) - int(f["end"])) < 50:
                continue
            key = (str(f["sequence"]), str(r["sequence"]))
            if key in seen:
                continue
            seen.add(key)

            het = thermo.safe_calc_heterodimer(f["sequence"], r["sequence"], **cond)
            end_st = thermo.safe_calc_end_stability(f["sequence"], r["sequence"], **cond)
            het_dg = round(float(het.dg) / 1000.0, 3) if het.structure_found else 0.0
            end_dg = round(float(end_st.dg) / 1000.0, 3) if end_st.structure_found else 0.0
            if het_dg < -9.0 or end_dg < -6.0:
                continue

            pcr = engines.simulate_pcr(
                full_seq,
                f["sequence"],
                r["sequence"],
                topology="linear",
                subject="rpa_target",
                product_min=body.product_min,
                product_max=body.product_max,
                max_mismatches=0,
                include_amplicon_sequence=False,
            )
            if len(pcr["products"]) != 1:
                continue

            opt_amp_pen = abs(amp_len - 180) / 80.0
            score = round(
                float(f["penalty"])
                + float(r["penalty"])
                + opt_amp_pen
                + max(0.0, -het_dg - 4.0) * 1.1
                + max(0.0, -end_dg - 3.5) * 1.4,
                3,
            )
            f_out = {**f, "start": int(f["start"]) + win_s, "end": int(f["end"]) + win_s}
            r_out = {**r, "start": int(r["start"]) + win_s, "end": int(r["end"]) + win_s}
            pairs.append({
                "score": score,
                "forward": f_out,
                "reverse": r_out,
                "amplicon_start": f_out["start"],
                "amplicon_end": r_out["end"],
                "amplicon_length_bp": amp_len,
                "heterodimer_dg_kcal_mol": het_dg,
                "three_prime_end_dg_kcal_mol": end_dg,
                "exo_probe": None,
                "_inner_lo": int(f["end"]) + 2,
                "_inner_hi": int(r["start"]) - 2,
            })

    pairs.sort(key=lambda p: (p["score"], p["amplicon_length_bp"]))
    # Design internal exo probes ONLY for top shortlisted primer pairs (keeps RPA design <0.5 s!).
    shortlist = pairs[:max(body.max_candidates * 2, 10)]
    for pair in shortlist:
        lo_in = int(pair.pop("_inner_lo"))
        hi_in = int(pair.pop("_inner_hi"))
        if body.include_exo_probe:
            exo = _design_rpa_exo_probe(
                seq,
                lo_in,
                hi_in,
                fwd_seq=str(pair["forward"]["sequence"]),
                rev_seq=str(pair["reverse"]["sequence"]),
                temp_c=body.reaction_temp_c,
                conditions=body.conditions,
            )
            if exo is not None:
                pair["exo_probe"] = {**exo, "start": int(exo["start"]) + win_s, "end": int(exo["end"]) + win_s}
            else:
                pair["score"] = round(float(pair["score"]) + 4.0, 3)

    shortlist.sort(key=lambda p: (0 if (not body.include_exo_probe or p["exo_probe"] is not None) else 1, p["score"], p["amplicon_length_bp"]))
    top = [{**p, "rank": idx} for idx, p in enumerate(shortlist[:body.max_candidates], start=1)]
    warnings: list[str] = []
    if not top:
        warnings.append("NO_RPA_PRIMER_PAIR_FOUND_TRY_RELAXING_GC_OR_HOMOPOLYMER_BOUNDS")
    elif body.include_exo_probe and all(p["exo_probe"] is None for p in top):
        warnings.append("NO_INTERNAL_EXO_PROBE_FOUND_WITH_DT_THF_DT_MOTIF")

    return {
        "method": "rpa_long_primer_design_v1",
        "validation": "untested",
        "name": rec.get("name", "sequence"),
        "sha256": rec.get("sha256") or sha256(full_seq),
        "reaction_temp_c": body.reaction_temp_c,
        "target_window": {"start": win_s, "end": win_e, "length_bp": wlen},
        "candidate_count": len(top),
        "candidates": top,
        "warnings": warnings,
        "limitations": list(LIMITATIONS),
    }


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.post("/tools/isothermal/lamp")
def api_lamp_design(body: LampDesignInput, request: Request) -> dict[str, Any]:
    """Design LAMP 6-region primer sets (F3, B3, FIP, BIP + optional LF/LB loop primers)."""
    return design_lamp_primers(body, store=store_for(request))


@router.post("/tools/isothermal/rpa")
def api_rpa_design(body: RpaDesignInput, request: Request) -> dict[str, Any]:
    """Design RPA 30–35 nt long primers (100–500 bp amplicon) and optional internal exo probe."""
    return design_rpa_primers(body, store=store_for(request))
