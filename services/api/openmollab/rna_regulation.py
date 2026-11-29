"""RNA regulation & nucleic acid design engine (Layer 3): RBS/Kozak, IVT mRNA QC, and siRNA/shRNA design.

100% offline, deterministic modules routed strictly through ``thermo.py``, ``references.py``, and ``worker.run_engine``:
- **Translation initiation**:
  - Prokaryotic RBS biophysical strength estimator (16S anti-SD hybridization ΔG + Salis aligned spacing
    penalty + start codon energy + 70-nt initiation region folding ΔG via ``thermo.safe_calc_hairpin``).
  - Eukaryotic Kozak consensus scoring ([-6, +4] vertebrate PWM + Strong/Adequate/Weak tier + uATG scan).
- **IVT mRNA template QC**:
  - T7 promoter & +1/+2/+3 initiation context (CleanCap AG vs canonical GGG/GG), ORF/Kozak check,
    Poly(A) tail length & segmented linker recombination risk, flush Type IIS linearization sites
    (BspQI/SapI/BsaI/BsmBI/EarI + classic Type IIP) with exact 3' extra non-A overhang count, and
    uridine (U) content / sliding-window peak / UU & UA dinucleotide statistics.
- **siRNA / shRNA design**:
  - Classic Reynolds (2004) + Ui-Tei (2004) Class I rules + 5' thermodynamic asymmetry (RISC Ago2 guide bias
    via ``thermo.calc_terminal_duplex_dg``) + Pol III ``TTTT`` terminator filtering.
  - Optional local BLAST+ off-target screening (``blastn-short`` via ``worker.run_engine`` -> ``processes.execute``
    with ``BLAST_USAGE_REPORT=false``) + 7-mer seed off-target analysis.
  - Ready-to-order annealed shRNA cloning oligo pairs (pLKO.1 AgeI/EcoRI, pSUPER BglII/HindIII, custom).
"""
from __future__ import annotations

import math
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints, model_validator

from . import constructs, engines, references, thermo
from .bio import oligo_biophysics, reverse_complement
from .sequences import normalized
from .storage import ApiError, sha256, store_for
from .worker import run_engine

router = APIRouter(tags=["RNA regulation (RBS/Kozak, IVT mRNA QC, siRNA/shRNA)"])

# Canonical E. coli 16S rRNA 3' anti-Shine-Dalgarno tail (5'->3' DNA equivalent of 3'-AUUCCUCCACUAG-5').
ECOLI_16S_ANTI_SD_5TO3 = "GATCACCTCCTTA"
CANONICAL_SD_CORE = "AGGAGG"

START_CODON_DG: dict[str, float] = {
    "ATG": -1.194,
    "GTG": -0.075,
    "TTG": -0.043,
    "CTG": 2.106,
}

# Vertebrate Kozak PWM weights for positions [-6..-1] and [+4] relative to ATG (+1,+2,+3).
# Calibrated so canonical GCCACCATGG scores 100.0 and unfavorable TTTATTATTT scores <20.
_KOZAK_WEIGHTS: dict[int, dict[str, float]] = {
    -6: {"G": 1.0, "C": 0.4, "A": 0.2, "T": 0.0},
    -5: {"C": 1.0, "G": 0.4, "A": 0.2, "T": 0.0},
    -4: {"C": 1.0, "A": 0.3, "G": 0.3, "T": 0.0},
    -3: {"A": 4.0, "G": 3.5, "C": 0.2, "T": 0.0},  # Critical purine at -3
    -2: {"C": 1.2, "A": 0.4, "G": 0.3, "T": 0.0},
    -1: {"C": 1.5, "G": 0.6, "A": 0.3, "T": 0.0},
    4: {"G": 3.5, "A": 0.8, "C": 0.4, "T": 0.0},   # Critical G at +4
}
_KOZAK_MAX_WEIGHT = sum(max(w.values()) for w in _KOZAK_WEIGHTS.values())

# Standard linearization enzymes for IVT mRNA templates.
# For Type IIS sites placed in reverse orientation downstream of Poly(A):
# top strand `...AAA [spacer] [rev_site]` -> bottom template strand `5'-[fwd_site] [spacer] | TTTT...`.
# When fwd_site cuts 1 nt downstream on the strand carrying fwd_site (BspQI/SapI/BsaI/BsmBI/EarI),
# exact 1-nt spacer between poly(A) and rev_site leaves ZERO extra 3' non-A bases on the IVT mRNA!
_IVT_LINEARIZATION_ENZYMES: tuple[dict[str, Any], ...] = (
    {"name": "BspQI / SapI", "kind": "type_iis", "fwd_site": "GCTCTTC", "rev_site": "GAAGAGC", "cut_top": 1, "cut_bot": 4},
    {"name": "BsaI", "kind": "type_iis", "fwd_site": "GGTCTC", "rev_site": "GAGACC", "cut_top": 1, "cut_bot": 5},
    {"name": "BsmBI / Esp3I", "kind": "type_iis", "fwd_site": "CGTCTC", "rev_site": "GAGACG", "cut_top": 1, "cut_bot": 5},
    {"name": "EarI", "kind": "type_iis", "fwd_site": "CTCTTC", "rev_site": "GAAGAG", "cut_top": 1, "cut_bot": 4},
    {"name": "NotI", "kind": "type_iip", "fwd_site": "GCGGCCGC", "cut_top": 2, "cut_bot": 6},
    {"name": "XbaI", "kind": "type_iip", "fwd_site": "TCTAGA", "cut_top": 1, "cut_bot": 5},
    {"name": "SpeI", "kind": "type_iip", "fwd_site": "ACTAGT", "cut_top": 1, "cut_bot": 5},
    {"name": "EcoRI", "kind": "type_iip", "fwd_site": "GAATTC", "cut_top": 1, "cut_bot": 5},
    {"name": "HindIII", "kind": "type_iip", "fwd_site": "AAGCTT", "cut_top": 1, "cut_bot": 5},
    {"name": "XhoI", "kind": "type_iip", "fwd_site": "CTCGAG", "cut_top": 1, "cut_bot": 5},
    {"name": "SmaI", "kind": "type_iip", "fwd_site": "CCCGGG", "cut_top": 3, "cut_bot": 3},
    {"name": "EcoRV", "kind": "type_iip", "fwd_site": "GATATC", "cut_top": 3, "cut_bot": 3},
)

SHRNA_VECTOR_PRESETS: dict[str, dict[str, str]] = {
    "plko1_agei_ecori": {
        "display_name": "pLKO.1-TRC (AgeI / EcoRI)",
        "top_5p": "CCGG",
        "top_3p": "TTTTTG",
        "bottom_5p": "AATT",
        "default_loop": "CTCGAG",
    },
    "psuper_bglii_hindiii": {
        "display_name": "pSUPER / pSilencer (BglII / HindIII)",
        "top_5p": "GATCCCC",
        "top_3p": "TTTTTA",
        "bottom_5p": "AGCT",
        "default_loop": "TTCAAGAGA",
    },
    "custom": {
        "display_name": "Custom shRNA Cloning Overhangs",
        "top_5p": "",
        "top_3p": "TTTTT",
        "bottom_5p": "",
        "default_loop": "CTCGAG",
    },
}

OverhangStr = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=20, pattern=r"^[ACGTacgt]*$")]


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------


class TranslationInitInput(constructs.SequenceSource):
    mode: Literal["both", "rbs", "kozak"] = "both"
    start_codon_index: int | None = Field(default=None, ge=0)
    anti_sd_5to3: str = Field(default=ECOLI_16S_ANTI_SD_5TO3, min_length=6, max_length=20, pattern=r"^[ACGTUacgtu]+$")
    scan_all_starts: bool = False
    max_sites: int = Field(default=10, ge=1, le=50)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)


class IvtMrnaQcInput(constructs.SequenceSource):
    capping_strategy: Literal["auto", "cleancap_ag", "canonical_ggg"] = "auto"
    min_poly_a_bp: int = Field(default=80, ge=20, le=200)
    max_uninterrupted_poly_a_bp: int = Field(default=60, ge=25, le=150)
    u_window_bp: int = Field(default=50, ge=20, le=200)


class SiRnaDesignInput(constructs.SequenceSource):
    target_length: Literal[19, 21] = 19
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    min_gc_percent: float = Field(default=30.0, ge=15.0, le=60.0)
    max_gc_percent: float = Field(default=52.0, ge=35.0, le=75.0)
    filter_pol3_terminator: bool = True
    avoid_immune_motifs: bool = True
    vector_preset: Literal["plko1_agei_ecori", "psuper_bglii_hindiii", "custom"] = "plko1_agei_ecori"
    loop_sequence: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=4, max_length=15, pattern=r"^[ACGTacgt]+$")] | None = None
    custom_top_5p: OverhangStr = ""
    custom_bottom_5p: OverhangStr = ""
    reference_release_id: str | None = None
    off_target_top_k: int = Field(default=10, ge=1, le=25)
    max_off_target_mismatches: int = Field(default=3, ge=0, le=3)
    max_candidates: int = Field(default=15, ge=1, le=50)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_bounds(self):
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together, or omit both")
        if self.target_start is not None and self.target_end is not None and self.target_end <= self.target_start:
            raise ValueError("target_end must exceed target_start")
        if self.min_gc_percent > self.max_gc_percent:
            raise ValueError("min_gc_percent cannot exceed max_gc_percent")
        return self


def _to_dna_seq(raw: str) -> str:
    return normalized(raw.replace("U", "T").replace("u", "t"))


# ---------------------------------------------------------------------------
# 1. Prokaryotic RBS Strength & Eukaryotic Kozak Scoring
# ---------------------------------------------------------------------------


def _locate_start_codons(seq: str, *, allow_alt: bool) -> list[int]:
    codons = {"ATG", "GTG", "TTG"} if allow_alt else {"ATG"}
    hits = [i for i in range(len(seq) - 2) if seq[i:i + 3] in codons]
    return hits


def _select_primary_start(seq: str, start_idx: int | None, *, allow_alt: bool) -> int:
    if start_idx is not None:
        if start_idx + 3 > len(seq):
            raise ApiError(422, "START_CODON_OUT_OF_RANGE", f"start_codon_index ({start_idx}) is past sequence end.")
        return start_idx
    # Prefer the ATG initiating the longest in-frame ORF with >= 6 nt upstream context.
    stops = {"TAA", "TAG", "TGA"}
    candidates = [i for i in _locate_start_codons(seq, allow_alt=allow_alt) if i >= 6]
    if not candidates:
        candidates = _locate_start_codons(seq, allow_alt=allow_alt)
    if not candidates:
        raise ApiError(422, "NO_START_CODON_FOUND", "No ATG/GTG/TTG start codon found in sequence.")

    def _orf_len(pos: int) -> int:
        p = pos + 3
        while p + 3 <= len(seq):
            if seq[p:p + 3] in stops:
                return p + 3 - pos
            p += 3
        return len(seq) - pos

    # Prefer ATG over GTG/TTG, then longest ORF.
    return max(candidates, key=lambda p: (1 if seq[p:p + 3] == "ATG" else 0, _orf_len(p), -p))


def _salis_spacing_penalty(aligned_spacing: int) -> float:
    """Salis et al. (2009) Nature Biotech aligned-spacing free-energy penalty (d_opt = 5 nt)."""
    d = aligned_spacing
    if d >= 5:
        delta = d - 5
        return round(0.048 * delta * delta + 0.24 * delta, 3)
    # Steric compression below optimal 5 nt spacing rises sharply.
    return round(12.2 / (1.0 + math.exp(2.2 * (d - 2.3))), 3)


def _evaluate_prokaryotic_rbs(
    seq: str,
    start_idx: int,
    anti_sd_5to3: str,
    conditions: thermo.Conditions,
) -> dict[str, Any]:
    codon = seq[start_idx:start_idx + 3]
    dg_start = START_CODON_DG.get(codon, 4.5)
    anti_sd = _to_dna_seq(anti_sd_5to3)
    # Canonical 9-nt core of E. coli 16S anti-SD (`ACCTCCTTA` -> sense SD `TAAGGAGGT`).
    # Scan upstream [-20, -3] across 4..10 nt windows to find the optimal SD::aSD hybridization + spacing.
    up_lo = max(0, start_idx - 22)
    up_hi = max(0, start_idx - 2)
    best_sd: dict[str, Any] = {
        "sd_sequence": "",
        "sd_start": start_idx,
        "sd_end": start_idx,
        "aligned_spacing_nt": 0,
        "dg_mrna_rrna_kcal_mol": 0.0,
        "dg_spacing_kcal_mol": _salis_spacing_penalty(0),
        "dg_combined": 10.0,
    }

    for pos in range(up_lo, up_hi):
        for wlen in range(4, min(11, up_hi - pos + 1)):
            seg = seq[pos:pos + wlen]
            if seg.count("A") + seg.count("G") < max(3, wlen - 2):
                continue
            hyb = thermo.calc_hybridization_dg(seg, anti_sd, temp_c=37.0, conditions=conditions)
            dg_hyb = float(hyb["delta_g_kcal_mol"])
            if dg_hyb >= -1.0:
                continue
            # Aligned spacing: nucleotides between 3' end of SD motif and start codon.
            aligned_sp = start_idx - (pos + wlen)
            dg_sp = _salis_spacing_penalty(aligned_sp)
            comb = dg_hyb + dg_sp
            if comb < best_sd["dg_combined"]:
                best_sd = {
                    "sd_sequence": seg,
                    "sd_start": pos,
                    "sd_end": pos + wlen,
                    "aligned_spacing_nt": aligned_sp,
                    "dg_mrna_rrna_kcal_mol": round(dg_hyb, 3),
                    "dg_spacing_kcal_mol": dg_sp,
                    "dg_combined": round(comb, 3),
                }

    # Local mRNA secondary structure around translation initiation region [-35, +35] (uses full-chain Zuker >60 bp!).
    fold_lo = max(0, start_idx - 35)
    fold_hi = min(len(seq), start_idx + 35)
    tir_seq = seq[fold_lo:fold_hi]
    cond_37 = thermo.conditions_kwargs(conditions, temp_c=37.0)
    fold_res = thermo.safe_calc_hairpin(tir_seq, **cond_37) if len(tir_seq) >= 12 else None
    dg_mrna_fold = round(float(fold_res.dg) / 1000.0, 3) if (fold_res is not None and fold_res.structure_found) else 0.0
    # Unfolding energy penalty (positive when TIR forms stable hairpin sequestering RBS / AUG).
    dg_unfold_penalty = round(-0.55 * dg_mrna_fold, 3) if dg_mrna_fold < 0 else 0.0

    dg_total = round(
        float(best_sd["dg_mrna_rrna_kcal_mol"])
        + float(best_sd["dg_spacing_kcal_mol"])
        + dg_start
        + dg_unfold_penalty,
        3,
    )
    # Salis-style Boltzmann expression proportional to exp(-beta * dG_total), beta = 0.45 mol/kcal.
    tir_au = round(min(1_000_000.0, 2500.0 * math.exp(-0.45 * max(-14.0, min(20.0, dg_total)))), 1)
    if tir_au >= 25_000:
        tier = "very_high"
    elif tir_au >= 5_000:
        tier = "high"
    elif tir_au >= 800:
        tier = "medium"
    elif tir_au >= 120:
        tier = "low"
    else:
        tier = "very_low"

    warnings: list[str] = []
    if not best_sd["sd_sequence"]:
        warnings.append("NO_SHINE_DALGARNO_MOTIF_DETECTED_UPSTREAM")
    elif not (4 <= int(best_sd["aligned_spacing_nt"]) <= 9):
        warnings.append("SUBOPTIMAL_SD_TO_START_SPACING")
    if dg_mrna_fold <= -8.0:
        warnings.append("STRONG_TIR_SECONDARY_STRUCTURE_MAY_BLOCK_RIBOSOME")
    if codon != "ATG":
        warnings.append(f"NON_CANONICAL_START_CODON_{codon}")

    return {
        "start_codon_index": start_idx,
        "start_codon": codon,
        "tir_window": [fold_lo, fold_hi],
        "shine_dalgarno_motif": best_sd["sd_sequence"].replace("T", "U"),
        "shine_dalgarno_interval": [best_sd["sd_start"], best_sd["sd_end"]] if best_sd["sd_sequence"] else None,
        "aligned_spacing_nt": best_sd["aligned_spacing_nt"] if best_sd["sd_sequence"] else None,
        "dg_mrna_rrna_kcal_mol": best_sd["dg_mrna_rrna_kcal_mol"],
        "dg_spacing_kcal_mol": best_sd["dg_spacing_kcal_mol"],
        "dg_start_kcal_mol": dg_start,
        "dg_tir_folding_kcal_mol": dg_mrna_fold,
        "dg_unfolding_penalty_kcal_mol": dg_unfold_penalty,
        "dg_total_kcal_mol": dg_total,
        "translation_initiation_rate_au": tir_au,
        "strength_tier": tier,
        "warnings": warnings,
    }


def _evaluate_kozak(seq: str, start_idx: int, conditions: thermo.Conditions) -> dict[str, Any]:
    codon = seq[start_idx:start_idx + 3]
    ctx_lo = start_idx - 6
    ctx_hi = start_idx + 4
    raw_ctx = "".join(seq[p] if 0 <= p < len(seq) else "N" for p in range(ctx_lo, ctx_hi))
    pos_m3 = seq[start_idx - 3] if start_idx - 3 >= 0 else "N"
    pos_p4 = seq[start_idx + 3] if start_idx + 3 < len(seq) else "N"

    has_purine_m3 = pos_m3 in {"A", "G"}
    has_g_p4 = pos_p4 == "G"
    is_atg = codon == "ATG"

    if is_atg and has_purine_m3 and has_g_p4:
        strength = "strong"
    elif is_atg and (has_purine_m3 or has_g_p4):
        strength = "adequate"
    else:
        strength = "weak"

    raw_weight = 0.0
    for rel_pos, table in _KOZAK_WEIGHTS.items():
        abs_idx = start_idx + rel_pos if rel_pos < 0 else start_idx + (rel_pos - 1)
        base = seq[abs_idx] if 0 <= abs_idx < len(seq) else "N"
        raw_weight += table.get(base, 0.0)
    score_100 = round(100.0 * raw_weight / _KOZAK_MAX_WEIGHT, 1)
    if not is_atg:
        score_100 = round(score_100 * 0.25, 1)

    # Check upstream uATGs in 5' UTR (up to 300 bp upstream) that can divert scanning 40S ribosomes.
    utr_lo = max(0, start_idx - 300)
    upstream_atgs = [p for p in range(utr_lo, max(utr_lo, start_idx - 2)) if seq[p:p + 3] == "ATG"]

    # Check 5' UTR hairpin near start codon [-25, +20].
    hp_lo = max(0, start_idx - 25)
    hp_hi = min(len(seq), start_idx + 20)
    cond_37 = thermo.conditions_kwargs(conditions, temp_c=37.0)
    hp = thermo.safe_calc_hairpin(seq[hp_lo:hp_hi], **cond_37) if hp_hi - hp_lo >= 12 else None
    hp_dg = round(float(hp.dg) / 1000.0, 3) if (hp is not None and hp.structure_found) else 0.0

    warnings: list[str] = []
    if not is_atg:
        warnings.append(f"NON_AUG_START_CODON_{codon}")
    if not has_purine_m3:
        warnings.append("MISSING_PURINE_AT_KOZAK_MINUS_3")
    if not has_g_p4:
        warnings.append("MISSING_GUANINE_AT_KOZAK_PLUS_4")
    if upstream_atgs:
        warnings.append(f"UPSTREAM_UATG_PRESENT_COUNT_{len(upstream_atgs)}")
    if hp_dg <= -10.0:
        warnings.append("STABLE_5P_UTR_HAIRPIN_NEAR_AUG")

    return {
        "start_codon_index": start_idx,
        "start_codon": codon,
        "kozak_context_10nt": raw_ctx,
        "kozak_rna_10nt": raw_ctx.replace("T", "U"),
        "consensus_reference": "GCCACCATGG",
        "pos_minus_3": pos_m3,
        "pos_plus_4": pos_p4,
        "has_purine_at_minus_3": has_purine_m3,
        "has_g_at_plus_4": has_g_p4,
        "kozak_strength": strength,
        "kozak_score_0_100": score_100,
        "upstream_uatg_count": len(upstream_atgs),
        "upstream_uatg_positions": upstream_atgs[:20],
        "local_hairpin_dg_kcal_mol": hp_dg,
        "warnings": warnings,
    }


def evaluate_translation_initiation(body: TranslationInitInput, store=None) -> dict[str, Any]:
    """Evaluate prokaryotic RBS strength and/or eukaryotic Kozak consensus score."""
    rec = constructs.resolve_record(store, body)
    seq = _to_dna_seq(str(rec["sequence"]))
    if len(seq) < 12:
        raise ApiError(422, "SEQUENCE_TOO_SHORT", "Translation initiation evaluation requires >= 12 nt.")

    allow_alt = body.mode in {"rbs", "both"}
    if body.scan_all_starts and body.start_codon_index is None:
        starts = _locate_start_codons(seq, allow_alt=allow_alt)[:body.max_sites]
        if not starts:
            raise ApiError(422, "NO_START_CODON_FOUND", "No start codons found in sequence.")
    else:
        starts = [_select_primary_start(seq, body.start_codon_index, allow_alt=allow_alt)]

    sites: list[dict[str, Any]] = []
    for idx in starts:
        entry: dict[str, Any] = {"start_codon_index": idx, "start_codon": seq[idx:idx + 3]}
        if body.mode in {"rbs", "both"}:
            entry["rbs"] = _evaluate_prokaryotic_rbs(seq, idx, body.anti_sd_5to3, body.conditions)
        if body.mode in {"kozak", "both"}:
            entry["kozak"] = _evaluate_kozak(seq, idx, body.conditions)
        sites.append(entry)

    return {
        "method": "translation_initiation_rbs_kozak_v1",
        "mode": body.mode,
        "validation": "untested",
        "name": rec.get("name", "sequence"),
        "sha256": rec.get("sha256") or sha256(seq),
        "sequence_length_bp": len(seq),
        "site_count": len(sites),
        "primary_site": sites[0],
        "sites": sites,
    }


# ---------------------------------------------------------------------------
# 2. IVT mRNA Template Quality Control (T7 / Poly(A) / Linearization / U%)
# ---------------------------------------------------------------------------


def _find_poly_a_architecture(seq: str, search_from: int) -> dict[str, Any]:
    """Locate contiguous or segmented (e.g. A30-linker-A70) poly(A) tracts in the 3' region."""
    tracts = [
        (m.start(), m.end(), m.end() - m.start())
        for m in re.finditer(r"A{15,}", seq[search_from:])
    ]
    tracts = [(s + search_from, e + search_from, ln) for s, e, ln in tracts]
    if not tracts:
        return {
            "found": False,
            "start": None,
            "end": None,
            "total_a_bp": 0,
            "longest_uninterrupted_a_bp": 0,
            "is_segmented": False,
            "segments": [],
            "linker_sequence": None,
            "linker_length_bp": 0,
        }

    # Check whether two tracts form a segmented poly(A) tail separated by a 4..25 nt non-A linker.
    best_group: list[tuple[int, int, int]] = [max(tracts, key=lambda t: t[2])]
    best_total = best_group[0][2]
    for i in range(len(tracts)):
        grp = [tracts[i]]
        tot = tracts[i][2]
        for j in range(i + 1, len(tracts)):
            gap = tracts[j][0] - grp[-1][1]
            if 1 <= gap <= 25:
                grp.append(tracts[j])
                tot += tracts[j][2]
            else:
                break
        if tot > best_total:
            best_total = tot
            best_group = grp

    seg_list = [{"start": s, "end": e, "length_bp": ln} for s, e, ln in best_group]
    longest_run = max(ln for _, _, ln in best_group)
    is_seg = len(best_group) >= 2
    linker_seq = seq[best_group[0][1]:best_group[1][0]] if is_seg else None
    return {
        "found": True,
        "start": best_group[0][0],
        "end": best_group[-1][1],
        "total_a_bp": best_total,
        "longest_uninterrupted_a_bp": longest_run,
        "is_segmented": is_seg,
        "segments": seg_list,
        "linker_sequence": linker_seq,
        "linker_length_bp": len(linker_seq) if linker_seq else 0,
    }


def _evaluate_linearization_sites(
    seq: str,
    cassette_start: int,
    poly_a_end: int,
) -> list[dict[str, Any]]:
    """Evaluate candidate linearization restriction sites downstream of the poly(A) tail."""
    tail_zone_end = min(len(seq), poly_a_end + 40)
    tail_zone = seq[poly_a_end:tail_zone_end]
    cassette = seq[cassette_start:poly_a_end]

    results: list[dict[str, Any]] = []
    for enz in _IVT_LINEARIZATION_ENZYMES:
        if enz["kind"] == "type_iis":
            rev_site = str(enz["rev_site"])
            fwd_site = str(enz["fwd_site"])
            pos_rel = tail_zone.find(rev_site)
            if pos_rel == -1:
                continue
            abs_pos = poly_a_end + pos_rel
            # Bottom template strand 5'->3' is `fwd_site + spacer + TTTT...`.
            # Enzyme cuts bottom strand `cut_top` nt downstream of fwd_site -> leaves max(0, pos_rel - cut_top) extra 3' bases!
            extra_3p = max(0, pos_rel - int(enz["cut_top"]))
            cuts_inside_cassette = (fwd_site in cassette) or (rev_site in cassette)
            total_sites_in_seq = seq.count(fwd_site) + seq.count(rev_site)
            results.append({
                "enzyme": enz["name"],
                "kind": "type_iis",
                "site_position": abs_pos,
                "spacer_after_poly_a_bp": pos_rel,
                "extra_3p_non_a_bases": extra_3p,
                "flush_zero_tail": extra_3p == 0,
                "cuts_inside_cassette": cuts_inside_cassette,
                "total_sites_in_template": total_sites_in_seq,
                "usable": (not cuts_inside_cassette) and total_sites_in_seq == 1,
            })
        else:
            site = str(enz["fwd_site"])
            pos_rel = tail_zone.find(site)
            if pos_rel == -1:
                continue
            abs_pos = poly_a_end + pos_rel
            # Bottom template strand is cleaved at `cut_bot` from 5' end of top site -> leaves pos_rel + (len - cut_bot) extra bases.
            extra_3p = pos_rel + (len(site) - int(enz["cut_bot"]))
            cuts_inside_cassette = site in cassette
            total_sites_in_seq = seq.count(site)
            results.append({
                "enzyme": enz["name"],
                "kind": "type_iip",
                "site_position": abs_pos,
                "spacer_after_poly_a_bp": pos_rel,
                "extra_3p_non_a_bases": extra_3p,
                "flush_zero_tail": extra_3p == 0,
                "cuts_inside_cassette": cuts_inside_cassette,
                "total_sites_in_template": total_sites_in_seq,
                "usable": (not cuts_inside_cassette) and total_sites_in_seq == 1,
            })

    results.sort(key=lambda r: (0 if r["usable"] else 1, 0 if r["flush_zero_tail"] else 1, r["extra_3p_non_a_bases"], r["site_position"]))
    return results


def qc_ivt_mrna_template(body: IvtMrnaQcInput, store=None) -> dict[str, Any]:
    """Run comprehensive offline IVT mRNA template QC (T7 +1/+2, Poly(A) linker, linearization, U%)."""
    rec = constructs.resolve_record(store, body)
    seq = _to_dna_seq(str(rec["sequence"]))
    n = len(seq)
    if n < 40:
        raise ApiError(422, "SEQUENCE_TOO_SHORT", "IVT mRNA template QC requires >= 40 bp.")

    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    score = 100.0

    # 1. T7 Promoter & +1/+2/+3 Transcription Initiation Context
    t7_core = "TAATACGACTCACTATA"
    t7_pos = seq.find(t7_core)
    t7_info: dict[str, Any]
    if t7_pos != -1:
        tss = t7_pos + len(t7_core)
        init3 = seq[tss:tss + 3]
        init2 = init3[:2]
        if init2 == "AG" and body.capping_strategy in {"auto", "cleancap_ag"}:
            init_class = "cleancap_ag_optimal"
            t7_status = "pass"
        elif init3 == "GGG" and body.capping_strategy in {"auto", "canonical_ggg"}:
            init_class = "canonical_ggg_high_yield"
            t7_status = "pass"
        elif init2 in {"GG", "GA"}:
            init_class = "canonical_gg_good"
            t7_status = "pass" if body.capping_strategy != "cleancap_ag" else "warn"
            if t7_status == "warn":
                score -= 12.0
                warnings.append("CLEANCAP_AG_REQUIRES_AG_AT_T7_PLUS_1_PLUS_2")
        elif init3.startswith("G"):
            init_class = "single_g_moderate_yield"
            t7_status = "warn"
            score -= 10.0
            warnings.append("T7_SINGLE_G_INITIATION_SUBOPTIMAL_YIELD")
        else:
            init_class = "low_yield_non_g_initiation"
            t7_status = "fail"
            score -= 22.0
            warnings.append("T7_SUBOPTIMAL_INITIATION_BASES_AT_PLUS_1_PLUS_2")
        t7_info = {
            "found": True,
            "promoter_start": t7_pos,
            "promoter_end": tss,
            "tss_position": tss,
            "initiation_bases_1_to_3": init3,
            "initiation_class": init_class,
            "status": t7_status,
        }
    else:
        tss = 0
        t7_status = "fail"
        score -= 25.0
        warnings.append("T7_PROMOTER_NOT_FOUND")
        t7_info = {
            "found": False,
            "promoter_start": None,
            "promoter_end": None,
            "tss_position": 0,
            "initiation_bases_1_to_3": seq[:3],
            "initiation_class": "missing_t7_promoter",
            "status": "fail",
        }
    checks.append({"id": "t7_initiation", "status": t7_info["status"], "detail": t7_info["initiation_class"]})

    # 2. Poly(A) Tail Architecture & Segmented Linker Check
    poly_a = _find_poly_a_architecture(seq, tss)
    if not poly_a["found"]:
        poly_status = "fail"
        poly_class = "missing_poly_a"
        score -= 22.0
        warnings.append("NO_POLY_A_TAIL_DETECTED")
    elif int(poly_a["total_a_bp"]) < body.min_poly_a_bp:
        poly_status = "warn"
        poly_class = "short_poly_a"
        score -= 10.0
        warnings.append(f"POLY_A_SHORTER_THAN_{body.min_poly_a_bp}_NT")
    elif not poly_a["is_segmented"] and int(poly_a["longest_uninterrupted_a_bp"]) > body.max_uninterrupted_poly_a_bp:
        poly_status = "warn"
        poly_class = "uninterrupted_recombination_risk"
        score -= 8.0
        warnings.append("LONG_UNINTERRUPTED_POLY_A_PLASMID_RECOMBINATION_RISK")
    else:
        poly_status = "pass"
        poly_class = "segmented_optimal" if poly_a["is_segmented"] else "optimal_length"
    poly_a["classification"] = poly_class
    poly_a["status"] = poly_status
    checks.append({"id": "poly_a_tail", "status": poly_status, "detail": poly_class})

    transcript_end = int(poly_a["end"]) if poly_a["found"] and poly_a["end"] is not None else n
    transcript_dna = seq[tss:transcript_end]

    # 3. Linearization Restriction Site Check (Flush Type IIS vs Type IIP)
    lin_sites = _evaluate_linearization_sites(seq, tss, transcript_end) if poly_a["found"] else []
    usable_lin = [s for s in lin_sites if s["usable"]]
    flush_lin = [s for s in usable_lin if s["flush_zero_tail"]]
    if flush_lin:
        lin_status = "pass"
        lin_detail = f"flush_type_iis:{flush_lin[0]['enzyme']}"
    elif usable_lin:
        lin_status = "warn"
        lin_detail = f"non_flush:{usable_lin[0]['enzyme']}_+{usable_lin[0]['extra_3p_non_a_bases']}nt"
        score -= 8.0
        warnings.append("LINEARIZATION_SITE_LEAVES_EXTRA_3P_NON_A_BASES")
    else:
        lin_status = "fail" if poly_a["found"] else "warn"
        lin_detail = "no_unique_linearization_site_after_poly_a"
        score -= 15.0 if poly_a["found"] else 5.0
        warnings.append("NO_UNIQUE_LINEARIZATION_SITE_DOWNSTREAM_OF_POLY_A")
    checks.append({"id": "linearization_site", "status": lin_status, "detail": lin_detail})

    # 4. Internal T7 Class II Pause / Terminator Motif (`ATCTGTT`)
    pause_hits = [m.start() + tss for m in re.finditer(r"ATCTGTT", transcript_dna)]
    if pause_hits:
        score -= 8.0
        warnings.append("INTERNAL_T7_CLASS_II_PAUSE_SITE_ATCTGTT")
    checks.append({"id": "t7_pause_motifs", "status": "warn" if pause_hits else "pass", "detail": f"hits={len(pause_hits)}"})

    # 5. Main ORF & Kozak Check inside Transcript
    stops = {"TAA", "TAG", "TGA"}
    best_orf: tuple[int, int] | None = None
    for frame in range(3):
        p = frame
        while p + 3 <= len(transcript_dna):
            if transcript_dna[p:p + 3] == "ATG":
                q = p + 3
                while q + 3 <= len(transcript_dna):
                    if transcript_dna[q:q + 3] in stops:
                        cand_len = q + 3 - p
                        if best_orf is None or cand_len > (best_orf[1] - best_orf[0]):
                            best_orf = (p, q + 3)
                        p = q + 3
                        break
                    q += 3
                else:
                    break
            else:
                p += 3

    orf_info: dict[str, Any] | None = None
    if best_orf is not None and (best_orf[1] - best_orf[0]) >= 30:
        o_s, o_e = best_orf
        kozak = _evaluate_kozak(transcript_dna, o_s, thermo.Conditions())
        orf_info = {
            "start_in_transcript": o_s,
            "end_in_transcript": o_e,
            "length_bp": o_e - o_s,
            "amino_acids": (o_e - o_s) // 3 - 1,
            "utr5_length_bp": o_s,
            "kozak_strength": kozak["kozak_strength"],
            "kozak_score_0_100": kozak["kozak_score_0_100"],
            "upstream_uatg_count": kozak["upstream_uatg_count"],
        }
        if kozak["kozak_strength"] == "weak":
            score -= 6.0
            warnings.append("WEAK_KOZAK_ON_MAIN_ORF")
        if kozak["upstream_uatg_count"] > 0:
            score -= 6.0
            warnings.append("UPSTREAM_UATG_IN_5P_UTR")

    # 6. Uridine (U / T) Content, Window Peak & Dinucleotide Statistics
    t_len = max(1, len(transcript_dna))
    u_count = transcript_dna.count("T")
    u_pct = round(100.0 * u_count / t_len, 2)
    uu_count = sum(1 for i in range(len(transcript_dna) - 1) if transcript_dna[i:i + 2] == "TT")
    ua_count = sum(1 for i in range(len(transcript_dna) - 1) if transcript_dna[i:i + 2] == "TA")
    longest_u = max((len(m.group(0)) for m in re.finditer(r"T+", transcript_dna)), default=0)

    win = min(body.u_window_bp, len(transcript_dna))
    max_win_u = u_pct
    max_win_pos = 0
    if win >= 10:
        cur_u = transcript_dna[:win].count("T")
        max_win_u = round(100.0 * cur_u / win, 2)
        for i in range(1, len(transcript_dna) - win + 1):
            cur_u += (1 if transcript_dna[i + win - 1] == "T" else 0) - (1 if transcript_dna[i - 1] == "T" else 0)
            pct = round(100.0 * cur_u / win, 2)
            if pct > max_win_u:
                max_win_u = pct
                max_win_pos = i

    cds_u_pct: float | None = None
    if best_orf is not None:
        cds_sub = transcript_dna[best_orf[0]:best_orf[1]]
        cds_u_pct = round(100.0 * cds_sub.count("T") / max(1, len(cds_sub)), 2)

    u_status = "pass"
    if u_pct > 30.0 or max_win_u > 44.0 or longest_u >= 6:
        u_status = "warn"
        score -= 6.0
        warnings.append("ELEVATED_URIDINE_CONTENT_CONSIDER_U_DEPLETION_OR_M1PSI")
    checks.append({"id": "uridine_content", "status": u_status, "detail": f"U={u_pct}%, peak_win={max_win_u}%"})

    uridine_stats = {
        "transcript_length_nt": len(transcript_dna),
        "uridine_count": u_count,
        "uridine_percent": u_pct,
        "cds_uridine_percent": cds_u_pct,
        "gc_percent": oligo_biophysics(transcript_dna)["gc_percent"] if transcript_dna else 0.0,
        "longest_poly_u_nt": longest_u,
        "uu_dinucleotide_count": uu_count,
        "ua_dinucleotide_count": ua_count,
        "window_bp": win,
        "peak_window_uridine_percent": max_win_u,
        "peak_window_start_in_transcript": max_win_pos,
        "status": u_status,
    }

    final_score = round(max(0.0, min(100.0, score)), 1)
    return {
        "method": "ivt_mrna_template_qc_v1",
        "validation": "untested",
        "name": rec.get("name", "template"),
        "sha256": rec.get("sha256") or sha256(seq),
        "template_length_bp": n,
        "readiness_score_0_100": final_score,
        "t7_promoter": t7_info,
        "poly_a": poly_a,
        "linearization_sites": lin_sites,
        "t7_pause_sites": pause_hits,
        "main_orf": orf_info,
        "uridine_stats": uridine_stats,
        "checks": checks,
        "warnings": warnings,
        "limitations": [
            "IVT_YIELD_AND_CAPPING_EFFICIENCY_DEPEND_ON_NTP_RATIO_AND_ENZYME_CONDITIONS",
            "URIDINE_METRICS_ARE_COMPUTATIONAL_AND_DO_NOT_MEASURE_DSRNA_BYPRODUCTS",
        ],
    }


# ---------------------------------------------------------------------------
# 3. siRNA / shRNA Design (Reynolds + Ui-Tei + 5' Asymmetry + BLAST+ + pLKO.1)
# ---------------------------------------------------------------------------


def _score_sirna_candidate(
    sense_dna: str,
    conditions: thermo.Conditions,
    cond_37: dict[str, Any],
) -> dict[str, Any]:
    """Score a 19-nt or 21-nt siRNA sense target using Reynolds (2004), Ui-Tei (2004), and 5' ΔΔG asymmetry."""
    # Core 19-nt duplex (if 21 nt, positions 0..18 are the core duplex; 19..20 are 3' overhang).
    core = sense_dna[:19]
    antisense_dna = reverse_complement(sense_dna)
    core_as = reverse_complement(core)

    bio = oligo_biophysics(sense_dna)
    gc = float(bio["gc_percent"])

    # --- Reynolds et al. (2004) 8-criterion score (1-based positions on 19-nt sense strand) ---
    reynolds_pts = 0
    reynolds_notes: list[str] = []
    if 30.0 <= gc <= 52.0:
        reynolds_pts += 1
        reynolds_notes.append("gc_30_52")
    au_15_19 = sum(1 for b in core[14:19] if b in "AT")
    if au_15_19 >= 3:
        reynolds_pts += min(5, au_15_19)
        reynolds_notes.append(f"au_pos15_19={au_15_19}")
    hp_as = thermo.safe_calc_hairpin(antisense_dna, **cond_37)
    hp_tm = round(float(hp_as.tm), 2) if hp_as.structure_found else 0.0
    hp_dg = round(float(hp_as.dg) / 1000.0, 3) if hp_as.structure_found else 0.0
    if not hp_as.structure_found or hp_tm < 20.0:
        reynolds_pts += 1
        reynolds_notes.append("low_internal_repeat")
    if core[18] == "A":
        reynolds_pts += 1
        reynolds_notes.append("pos19_A")
    if core[2] == "A":
        reynolds_pts += 1
        reynolds_notes.append("pos3_A")
    if core[9] == "T":
        reynolds_pts += 1
        reynolds_notes.append("pos10_U")
    if core[18] in "GC":
        reynolds_pts -= 1
        reynolds_notes.append("penalty_pos19_GC")
    if core[12] == "G":
        reynolds_pts -= 1
        reynolds_notes.append("penalty_pos13_G")

    # --- Ui-Tei et al. (2004) Class I criteria ---
    ut_as5p_au = core[18] in "AT"  # 5' end of antisense = complement of sense pos 19
    ut_s5p_gc = core[0] in "GC"    # 5' end of sense = sense pos 1
    ut_as5p_7_au = sum(1 for b in core[12:19] if b in "AT") >= 4
    ut_no_gc9 = re.search(r"[GC]{9,}", sense_dna) is None
    ui_tei_count = sum(1 for flag in (ut_as5p_au, ut_s5p_gc, ut_as5p_7_au, ut_no_gc9) if flag)
    ui_tei_class_1 = ui_tei_count == 4

    # --- 5' Thermodynamic Asymmetry via thermo.calc_terminal_duplex_dg ---
    # Compare 5' 5-nt end stability of antisense guide (core_as[:5]) vs 5' 5-nt end of sense passenger (core[:5]).
    # RISC loads the strand with LESS negative (less stable) 5' ΔG -> positive (dg_as_5p - dg_s_5p) favors guide!
    dg_s_5p = thermo.calc_terminal_duplex_dg(core[:5], temp_c=37.0, conditions=conditions)
    dg_as_5p = thermo.calc_terminal_duplex_dg(core_as[:5], temp_c=37.0, conditions=conditions)
    ddg_guide_bias = round(dg_as_5p - dg_s_5p, 3)

    # Composite 0..100 score
    rey_norm = max(0.0, min(1.0, (reynolds_pts + 2.0) / 11.0)) * 45.0
    ut_norm = (ui_tei_count / 4.0) * 25.0
    asym_norm = max(0.0, min(1.0, (ddg_guide_bias + 1.5) / 4.5)) * 22.0
    hp_norm = max(0.0, min(1.0, 1.0 + hp_dg / 6.0)) * 8.0
    composite = round(max(0.0, min(100.0, rey_norm + ut_norm + asym_norm + hp_norm)), 1)

    return {
        "sense_dna": sense_dna,
        "sense_rna_5to3": sense_dna.replace("T", "U"),
        "antisense_guide_rna_5to3": antisense_dna.replace("T", "U"),
        "antisense_dna_5to3": antisense_dna,
        "seed_guide_2_to_8_rna": antisense_dna[1:8].replace("T", "U"),
        "gc_percent": gc,
        "reynolds_score": reynolds_pts,
        "reynolds_criteria": reynolds_notes,
        "ui_tei_score": ui_tei_count,
        "ui_tei_class_1": ui_tei_class_1,
        "sense_5p_dg_kcal_mol": dg_s_5p,
        "antisense_5p_dg_kcal_mol": dg_as_5p,
        "thermo_asymmetry_ddg_kcal_mol": ddg_guide_bias,
        "guide_strand_favored": ddg_guide_bias > 0.0,
        "guide_hairpin_dg_kcal_mol": hp_dg,
        "guide_hairpin_tm_c": hp_tm,
        "score_0_100": composite,
    }


def _build_shrna_oligos(
    sense_dna: str,
    *,
    preset_name: str,
    loop_override: str | None,
    custom_top_5p: str,
    custom_bottom_5p: str,
) -> dict[str, Any]:
    """Generate Watson-Crick complementary annealed shRNA cloning oligo pairs for pLKO.1 / pSUPER / custom."""
    preset = SHRNA_VECTOR_PRESETS[preset_name]
    loop = loop_override or preset["default_loop"]
    top_5p = custom_top_5p if preset_name == "custom" else preset["top_5p"]
    bot_5p = custom_bottom_5p if preset_name == "custom" else preset["bottom_5p"]
    term = preset["top_3p"]

    antisense_dna = reverse_complement(sense_dna)
    # Core double-stranded insert body: [sense] + [loop] + [antisense] + [Pol III terminator]
    core_top = sense_dna + loop + antisense_dna + term
    top_oligo = top_5p + core_top
    bottom_oligo = bot_5p + reverse_complement(core_top)

    return {
        "vector_preset": preset_name,
        "vector_name": preset["display_name"],
        "loop_sequence": loop,
        "top_oligo_5to3": top_oligo,
        "bottom_oligo_5to3": bottom_oligo,
        "top_length_nt": len(top_oligo),
        "bottom_length_nt": len(bottom_oligo),
        "annealed_core_verified": reverse_complement(bottom_oligo[len(bot_5p):]) == top_oligo[len(top_5p):],
    }


def _screen_sirna_off_targets(
    store,
    release_id: str,
    candidates: list[dict[str, Any]],
    max_mismatches: int,
) -> dict[str, Any]:
    """Screen top siRNA candidates against a local BLAST+ reference index (strictly via worker.run_engine)."""
    cap = references.capability(store=store)
    if not cap["available"]:
        raise ApiError(503, "BLAST_UNAVAILABLE", "Local BLAST+ is required for siRNA off-target screening.")
    with store.tx() as db:
        release = references.release_for(db, release_id)
    folder = references.verify_index_manifest(store, release)
    panel_seqs = references.load_panel_sequences(folder / "panel.fa")

    query_fasta = "".join(f">s{i}\n{c['sense_dna']}\n" for i, c in enumerate(candidates))
    with references.blast_db_prefix(folder) as db_prefix:
        raw = run_engine(
            [
                references.paths(store=store)["blastn"],
                "-task", "blastn-short",
                "-db", db_prefix,
                "-query", "-",
                "-dust", "no",
                "-word_size", "7",
                "-outfmt", "6 qseqid sseqid qstart qend sstart send length mismatch gaps",
                "-num_threads", "1",
            ],
            query_fasta,
        )

    hits_by_idx: dict[int, dict[tuple[str, int, int, int], dict[str, Any]]] = {i: {} for i in range(len(candidates))}

    def _record(idx: int, subject: str, start: int, end: int, strand: int) -> None:
        sense = str(candidates[idx]["sense_dna"])
        slen = len(sense)
        subj_seq = panel_seqs.get(subject, "")
        if not subj_seq or start < 0 or end > len(subj_seq) or (end - start) != slen:
            return
        site = subj_seq[start:end] if strand == 1 else reverse_complement(subj_seq[start:end])
        mm = sum(a != b for a, b in zip(sense, site))
        if mm > max_mismatches:
            return
        # Antisense guide seed (nt 2..8) pairs with sense positions [slen - 8 : slen - 1] (for 19-nt: indices 11..18).
        seed_s = max(0, slen - 8)
        seed_e = max(seed_s + 1, slen - 1)
        seed_mm = sum(a != b for a, b in zip(sense[seed_s:seed_e], site[seed_s:seed_e]))
        if mm == 0:
            risk = "exact_match"
        elif seed_mm == 0:
            risk = "high_risk_seed_off_target"
        elif mm <= 2 and seed_mm <= 1:
            risk = "moderate_off_target"
        else:
            risk = "low_off_target"
        hits_by_idx[idx][(subject, start, end, strand)] = {
            "subject": subject,
            "start": start,
            "end": end,
            "strand": strand,
            "mismatches": mm,
            "seed_mismatches": seed_mm,
            "risk": risk,
        }

    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 9 or not fields[0].startswith("s"):
            continue
        idx = int(fields[0][1:])
        if idx not in hits_by_idx:
            continue
        subject = fields[1]
        qstart, qend, sstart, send, _, mismatches, gaps = map(int, fields[2:9])
        if gaps > 0:
            continue
        slen = len(str(candidates[idx]["sense_dna"]))
        un_5p = qstart - 1
        un_3p = slen - qend
        if mismatches + un_5p + un_3p > max_mismatches:
            continue
        strand = 1 if sstart <= send else -1
        if strand == 1:
            _record(idx, subject, sstart - 1 - un_5p, send + un_3p, 1)
        else:
            _record(idx, subject, send - 1 - un_3p, sstart + un_5p, -1)

    # Exact pigeonhole scan for small/medium local reference panels (guarantees 100% seed sensitivity).
    if sum(len(s) for s in panel_seqs.values()) <= 5_000_000:
        for idx, cand in enumerate(candidates):
            sense = str(cand["sense_dna"])
            slen = len(sense)
            sense_rc = reverse_complement(sense)
            for subject, subj_seq in panel_seqs.items():
                lim = len(subj_seq) - slen + 1
                if lim <= 0:
                    continue
                for strand, word in ((1, sense), (-1, sense_rc)):
                    for pos, _ in engines.find_mismatched_positions(subj_seq, word, lim, max_mismatches):
                        _record(idx, subject, pos, pos + slen, strand)

    for idx, cand in enumerate(candidates):
        hits = sorted(hits_by_idx[idx].values(), key=lambda h: (h["mismatches"], h["seed_mismatches"], h["subject"], h["start"]))
        exact_cnt = sum(1 for h in hits if h["mismatches"] == 0)
        seed_off = sum(1 for h in hits if h["mismatches"] > 0 and h["seed_mismatches"] == 0)
        cand["off_target"] = {
            "screened": True,
            "release_id": release_id,
            "exact_hit_count": exact_cnt,
            "off_target_count": len(hits) - exact_cnt,
            "seed_match_off_target_count": seed_off,
            "specificity_ok": exact_cnt <= 1 and seed_off == 0,
            "hits": hits[:25],
        }
        # Adjust composite score if seed off-targets are detected.
        if seed_off > 0:
            cand["score_0_100"] = round(max(0.0, float(cand["score_0_100"]) - min(25.0, seed_off * 8.0)), 1)

    return {
        "screened": True,
        "release_id": release_id,
        "engine": f"blastn {cap['version']}",
        "candidates_screened": len(candidates),
        "max_mismatches": max_mismatches,
    }


def design_sirna_shrna(body: SiRnaDesignInput, store=None) -> dict[str, Any]:
    """Design 19/21-nt siRNA & shRNA targets with Reynolds/Ui-Tei/asymmetry scoring, BLAST+ off-target & cloning oligos."""
    rec = constructs.resolve_record(store, body)
    seq = _to_dna_seq(str(rec["sequence"]))
    n = len(seq)
    tlen = body.target_length
    if n < tlen:
        raise ApiError(422, "SEQUENCE_TOO_SHORT", f"Target sequence ({n} nt) is shorter than {tlen} nt.")

    win_s = body.target_start if body.target_start is not None else 0
    win_e = body.target_end if body.target_end is not None else n
    if win_e > n:
        raise ApiError(422, "TARGET_OUT_OF_RANGE", f"target_end ({win_e}) exceeds sequence length ({n}).")

    cond_37 = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    raw_cands: list[dict[str, Any]] = []
    filtered_pol3 = 0

    for pos in range(win_s, win_e - tlen + 1):
        sense = seq[pos:pos + tlen]
        if any(ch not in "ACGT" for ch in sense):
            continue
        if body.filter_pol3_terminator and ("TTTT" in sense or "AAAA" in sense):
            filtered_pol3 += 1
            continue
        if "GGGG" in sense or "CCCC" in sense:
            continue
        if body.avoid_immune_motifs and ("TGTGT" in sense or "GTCCTTCAA" in sense):
            continue
        bio = oligo_biophysics(sense)
        gc = float(bio["gc_percent"])
        if gc < body.min_gc_percent or gc > body.max_gc_percent:
            continue

        scored = _score_sirna_candidate(sense, body.conditions, cond_37)
        if float(scored["guide_hairpin_dg_kcal_mol"]) < -4.8:
            continue
        raw_cands.append({
            "start": pos,
            "end": pos + tlen,
            "target_length": tlen,
            **scored,
        })

    raw_cands.sort(key=lambda c: (-float(c["score_0_100"]), -float(c["thermo_asymmetry_ddg_kcal_mol"]), int(c["start"])))
    # Non-redundant spatial selection (spread candidates >= 5 nt apart) before BLAST+ screening.
    selected: list[dict[str, Any]] = []
    for cand in raw_cands:
        if all(abs(int(cand["start"]) - int(k["start"])) >= 5 for k in selected):
            selected.append(cand)
            if len(selected) >= max(body.max_candidates, body.off_target_top_k):
                break

    off_target_summary: dict[str, Any] = {"screened": False, "release_id": None}
    if body.reference_release_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "Local workspace is required for BLAST+ reference off-target screening.")
        top_for_blast = selected[:body.off_target_top_k]
        off_target_summary = _screen_sirna_off_targets(
            store, body.reference_release_id, top_for_blast, body.max_off_target_mismatches
        )
        selected.sort(
            key=lambda c: (
                0 if c.get("off_target", {}).get("specificity_ok", True) else 1,
                -float(c["score_0_100"]),
                -float(c["thermo_asymmetry_ddg_kcal_mol"]),
            )
        )

    final_list: list[dict[str, Any]] = []
    for idx, cand in enumerate(selected[:body.max_candidates], start=1):
        shrna = _build_shrna_oligos(
            str(cand["sense_dna"]),
            preset_name=body.vector_preset,
            loop_override=body.loop_sequence,
            custom_top_5p=body.custom_top_5p,
            custom_bottom_5p=body.custom_bottom_5p,
        )
        final_list.append({
            **cand,
            "rank": idx,
            "shrna_cloning": shrna,
        })

    warnings: list[str] = []
    if not final_list:
        warnings.append("NO_SIRNA_CANDIDATES_PASSED_FILTERS_TRY_RELAXING_GC_BOUNDS")

    return {
        "method": "sirna_shrna_reynolds_uitei_asymmetry_v1",
        "validation": "untested",
        "name": rec.get("name", "target"),
        "sha256": rec.get("sha256") or sha256(seq),
        "target_length": tlen,
        "vector_preset": body.vector_preset,
        "filtered_pol3_terminator_count": filtered_pol3,
        "off_target_summary": off_target_summary,
        "candidate_count": len(final_list),
        "candidates": final_list,
        "warnings": warnings,
        "limitations": [
            "REYNOLDS_AND_UI_TEI_RULES_ARE_COMPUTATIONAL_PREDICTIONS_NOT_KNOCKDOWN_PROOF",
            "SEED_MEDIATED_MIRNA_LIKE_OFF_TARGET_EFFECTS_REQUIRE_TRANSCRIPTOME_SCREENING",
        ],
    }


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------


@router.post("/tools/rna/translation-initiation")
def api_translation_initiation(body: TranslationInitInput, request: Request) -> dict[str, Any]:
    """Estimate prokaryotic RBS strength (SD::16S ΔG + spacing + TIR fold) and/or eukaryotic Kozak score."""
    return evaluate_translation_initiation(body, store=store_for(request))


@router.post("/tools/rna/ivt-mrna-qc")
def api_ivt_mrna_qc(body: IvtMrnaQcInput, request: Request) -> dict[str, Any]:
    """Run IVT mRNA template QC: T7 +1/+2/+3, Poly(A) segmented linker, flush linearization sites, and U%."""
    return qc_ivt_mrna_template(body, store=store_for(request))


@router.post("/tools/rna/sirna-shrna")
def api_sirna_shrna(body: SiRnaDesignInput, request: Request) -> dict[str, Any]:
    """Design 19/21-nt siRNA & shRNA targets with Reynolds/Ui-Tei/5'-asymmetry, optional BLAST+, and pLKO.1 oligos."""
    return design_sirna_shrna(body, store=store_for(request))
