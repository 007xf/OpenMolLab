"""Professional primer design workflows (Items 8-14):
- Template secondary structure scan & pre-design avoidance
- Degenerate primer design (from MSA IUPAC consensus or protein back-translation)
- Sequencing / Primer Walking (linear & circular full coverage + order CSV)
- Nested & Semi-Nested PCR design
- SNP genotyping primers (flanking + ARMS allele-specific with optional artificial 3' mismatch)
- Pre-design BLAST+ homology masking
- Interactive manual primer evaluation with template false-priming (<=5 mismatches) & partner matching.
"""
from __future__ import annotations

import csv
import io
import itertools
import math
import re
from typing import Annotated, Literal

from Bio.Data import CodonTable
from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints, model_validator

from . import constructs, engines, msa, processes, references, thermo
from .bio import (
    LongOligo,
    StrictModel,
    circular_slice,
    oligo_biophysics,
    reverse_complement,
)
from .sequences import normalized
from .storage import ApiError, sha256, spreadsheet_cell, store_for

router = APIRouter(tags=["Advanced primer workflows"])

_IUPAC_EXPAND: dict[str, tuple[str, ...]] = {
    "A": ("A",), "C": ("C",), "G": ("G",), "T": ("T",),
    "R": ("A", "G"), "Y": ("C", "T"), "S": ("C", "G"), "W": ("A", "T"),
    "K": ("G", "T"), "M": ("A", "C"), "B": ("C", "G", "T"), "D": ("A", "G", "T"),
    "H": ("A", "C", "T"), "V": ("A", "C", "G"), "N": ("A", "C", "G", "T"),
}
_SET_TO_IUPAC = {frozenset(v): k for k, v in _IUPAC_EXPAND.items()}

# Destabilizing synthetic mismatch preference (Little 2001 / Liu 2012 ARMS-PCR: avoid weak G:T/T:G wobbles).
_STRONG_MISMATCH_ALT = {"A": "C", "C": "A", "G": "T", "T": "G"}
_BASE_STR = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=1, pattern=r"^[ACGTacgt]$")]


def _run_tool(args: list[str], data: str | None) -> str:
    return processes.execute(args, data, timeout=30, combine=False)


# ---------------------------------------------------------------------------
# Item 8: Template Secondary Structure Prediction & Avoidance
# ---------------------------------------------------------------------------

class TemplateStructureInput(constructs.SequenceSource):
    window_bp: int = Field(default=60, ge=24, le=120)
    step_bp: int = Field(default=15, ge=5, le=40)
    temperature_c: float = Field(default=55.0, ge=20.0, le=85.0)
    dg_threshold_kcal_mol: float = Field(default=-4.5, ge=-30.0, le=0.0)
    tm_threshold_c: float = Field(default=55.0, ge=30.0, le=90.0)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)


def analyze_template_structure(body: TemplateStructureInput, store=None) -> dict:
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    scan = thermo.scan_template_secondary_structures(
        seq,
        conditions=body.conditions,
        window_bp=body.window_bp,
        step_bp=body.step_bp,
        temp_c=body.temperature_c,
        dg_threshold_kcal_mol=body.dg_threshold_kcal_mol,
        tm_threshold_c=body.tm_threshold_c,
    )
    return {
        **scan,
        "template_name": rec.get("name", "template"),
        "template_topology": rec.get("topology", "linear"),
        "template_sha256": sha256(seq),
        "excluded_segments": [{"start": r["start"], "end": r["end"]} for r in scan["regions"]],
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 9: Degenerate Primer Design (MSA IUPAC consensus or Protein back-translation)
# ---------------------------------------------------------------------------

class DegeneratePrimerInput(StrictModel):
    iupac_sequence: str | None = Field(default=None, min_length=40, max_length=50_000)
    protein_sequence: str | None = Field(default=None, min_length=15, max_length=10_000)
    sequences: list[msa.MSASequenceEntry] | None = Field(default=None, min_length=2, max_length=64)
    msa_engine: Literal["auto", "mafft", "muscle", "progressive", "center_star"] = "auto"
    genetic_code: int = Field(default=1, ge=1, le=33)
    primer_min_bp: int = Field(default=18, ge=12, le=35)
    primer_max_bp: int = Field(default=24, ge=14, le=40)
    max_degeneracy: int = Field(default=64, ge=1, le=4096)
    three_prime_exact_bp: int = Field(default=5, ge=0, le=12)
    max_three_prime_degeneracy: int = Field(default=1, ge=1, le=8)
    max_n_bases: int = Field(default=0, ge=0, le=3)
    target_tm_c: float = Field(default=58.0, ge=42.0, le=74.0)
    tm_tolerance_c: float = Field(default=8.0, ge=1.0, le=20.0)
    max_pair_tm_diff_c: float = Field(default=5.0, ge=0.5, le=15.0)
    product_min: int = Field(default=80, ge=40, le=10_000)
    product_max: int = Field(default=800, ge=50, le=20_000)
    max_candidates: int = Field(default=10, ge=1, le=50)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_src(self):
        cnt = sum(x is not None for x in (self.iupac_sequence, self.protein_sequence, self.sequences))
        if cnt != 1:
            raise ValueError("Provide exactly one of iupac_sequence, protein_sequence, or sequences (MSA)")
        if self.primer_min_bp > self.primer_max_bp:
            raise ValueError("primer_min_bp cannot exceed primer_max_bp")
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        return self


def _protein_to_iupac_dna(protein: str, genetic_code: int = 1) -> str:
    clean = re.sub(r"\s+", "", protein).upper()
    if not clean or re.search(r"[^ACDEFGHIKLMNPQRSTVWY*]", clean):
        raise ApiError(422, "INVALID_PROTEIN_SEQUENCE", "Provide standard single-letter amino acid symbols")
    if genetic_code not in CodonTable.unambiguous_dna_by_id:
        raise ApiError(422, "INVALID_GENETIC_CODE", f"Unknown genetic code {genetic_code}")
    table = CodonTable.unambiguous_dna_by_id[genetic_code]
    aa_codons: dict[str, list[str]] = {}
    for cod, aa in table.forward_table.items():
        aa_codons.setdefault(aa, []).append(cod)
    aa_codons["*"] = list(table.stop_codons)
    out: list[str] = []
    for aa in clean:
        cods = aa_codons.get(aa)
        if not cods:
            raise ApiError(422, "INVALID_PROTEIN_SEQUENCE", f"Unsupported amino acid '{aa}'")
        for pos in range(3):
            bases = frozenset(c[pos] for c in cods)
            out.append(_SET_TO_IUPAC[bases])
    return "".join(out)


def _degeneracy(seq: str) -> int:
    deg = 1
    for ch in seq:
        deg *= len(_IUPAC_EXPAND[ch])
    return deg


def _expand_variants(seq: str, cap: int = 64) -> list[str]:
    pools = [_IUPAC_EXPAND[ch] for ch in seq]
    total = _degeneracy(seq)
    if total <= cap:
        return ["".join(p) for p in itertools.product(*pools)]
    # Deterministic extreme + stratified subset covering GC-min, GC-max, and evenly spaced combinations
    min_gc = "".join(min(p, key=lambda b: (b in "GC", b)) for p in pools)
    max_gc = "".join(max(p, key=lambda b: (b in "GC", b)) for p in pools)
    variants = [min_gc, max_gc]
    step = max(1, total // (cap - 2))
    for idx, comb in enumerate(itertools.product(*pools)):
        if idx % step == 0:
            s = "".join(comb)
            if s not in variants:
                variants.append(s)
            if len(variants) >= cap:
                break
    return variants


def _score_degenerate_oligo(
    oligo: str,
    start: int,
    end: int,
    strand: int,
    body: DegeneratePrimerInput,
) -> dict | None:
    if oligo.count("N") > body.max_n_bases:
        return None
    deg = _degeneracy(oligo)
    if deg > body.max_degeneracy:
        return None
    if body.three_prime_exact_bp > 0:
        tail = oligo[-body.three_prime_exact_bp:]
        if _degeneracy(tail) > body.max_three_prime_degeneracy:
            return None

    variants = _expand_variants(oligo, cap=48)
    tms = [thermo.calc_polymerase_tm(v, body.conditions)["tm_c"] for v in variants]
    gcs = [100.0 * (v.count("G") + v.count("C")) / len(v) for v in variants]
    tm_min, tm_max = round(min(tms), 2), round(max(tms), 2)
    tm_mean = round(sum(tms) / len(tms), 2)
    if abs(tm_mean - body.target_tm_c) > body.tm_tolerance_c:
        return None
    if min(gcs) < 25.0 or max(gcs) > 78.0:
        return None

    # Evaluate worst hairpin & homodimer on GC-extreme + representative variants (fast & conservative)
    cond = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    rep_vars = list(dict.fromkeys([variants[0], variants[-1], variants[len(variants) // 2]]))
    worst_hp_dg = 0.0
    worst_hd_dg = 0.0
    for v in rep_vars:
        hp = thermo.safe_calc_hairpin(v, **cond)
        hd = thermo.safe_calc_homodimer(v, **cond)
        if hp.structure_found:
            worst_hp_dg = min(worst_hp_dg, round(hp.dg / 1000.0, 3))
        if hd.structure_found:
            worst_hd_dg = min(worst_hd_dg, round(hd.dg / 1000.0, 3))

    penalty = (
        abs(tm_mean - body.target_tm_c) * 1.8
        + (tm_max - tm_min) * 1.1
        + math.log2(max(1, deg)) * 2.2
        + max(0.0, -worst_hp_dg - 2.0) * 3.0
        + max(0.0, -worst_hd_dg - 5.0) * 2.0
    )
    return {
        "sequence": oligo,
        "strand": strand,
        "start": start,
        "end": end,
        "length_bp": len(oligo),
        "degeneracy": deg,
        "three_prime_degeneracy": _degeneracy(oligo[-body.three_prime_exact_bp:]) if body.three_prime_exact_bp > 0 else 1,
        "tm_min_c": tm_min,
        "tm_max_c": tm_max,
        "tm_mean_c": tm_mean,
        "gc_min_percent": round(min(gcs), 2),
        "gc_max_percent": round(max(gcs), 2),
        "worst_hairpin_dg_kcal_mol": worst_hp_dg,
        "worst_homodimer_dg_kcal_mol": worst_hd_dg,
        "evaluated_variant_count": len(variants),
        "penalty": round(penalty, 3),
        "_rep_variant": rep_vars[0],
    }


def design_degenerate_primers(body: DegeneratePrimerInput, store=None) -> dict:
    msa_summary = None
    if body.sequences is not None:
        msa_res = msa.align_multiple_sequences(
            msa.MSAInput(sequences=body.sequences, engine=body.msa_engine),
            store=store,
        )
        iupac_seq = msa_res["consensus_iupac"]
        source_mode = "msa_iupac_consensus"
        msa_summary = {
            "method": msa_res["method"],
            "engine_used": msa_res["engine_used"],
            "sequence_count": msa_res["sequence_count"],
            "alignment_length": msa_res["alignment_length"],
            "overall_identity_fraction": msa_res["overall_identity_fraction"],
        }
    elif body.protein_sequence is not None:
        iupac_seq = _protein_to_iupac_dna(body.protein_sequence, body.genetic_code)
        source_mode = "protein_back_translation"
    else:
        assert body.iupac_sequence is not None
        iupac_seq = normalized(body.iupac_sequence)
        source_mode = "inline_iupac"

    n = len(iupac_seq)
    if n < body.primer_min_bp * 2:
        raise ApiError(422, "TEMPLATE_TOO_SHORT", "Template is too short for degenerate primer pair design")

    step = 1 if n <= 1500 else max(1, n // 1200)
    fwd_pool: list[dict] = []
    rev_pool: list[dict] = []

    for pos in range(0, n - body.primer_min_bp + 1, step):
        best_f = None
        best_r = None
        for length in range(body.primer_min_bp, min(body.primer_max_bp, n - pos) + 1):
            sub = iupac_seq[pos:pos + length]
            cf = _score_degenerate_oligo(sub, pos, pos + length, 1, body)
            if cf is not None and (best_f is None or cf["penalty"] < best_f["penalty"]):
                best_f = cf
            cr = _score_degenerate_oligo(reverse_complement(sub), pos, pos + length, -1, body)
            if cr is not None and (best_r is None or cr["penalty"] < best_r["penalty"]):
                best_r = cr
        if best_f is not None:
            fwd_pool.append(best_f)
        if best_r is not None:
            rev_pool.append(best_r)

    fwd_pool.sort(key=lambda x: x["penalty"])
    rev_pool.sort(key=lambda x: x["penalty"])
    fwd_top = fwd_pool[:80]
    rev_top = rev_pool[:80]

    cond = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    pairs: list[dict] = []
    seen_spans: set[tuple[int, int]] = set()
    for f in fwd_top:
        for r in rev_top:
            if f["end"] >= r["start"]:
                continue
            prod_len = r["end"] - f["start"]
            if not (body.product_min <= prod_len <= body.product_max):
                continue
            dt = abs(f["tm_mean_c"] - r["tm_mean_c"])
            if dt > body.max_pair_tm_diff_c:
                continue
            span_key = (f["start"] // 5, r["end"] // 5)
            if span_key in seen_spans:
                continue
            het = thermo.safe_calc_heterodimer(f["_rep_variant"], r["_rep_variant"], **cond)
            het_dg = round(het.dg / 1000.0, 3) if het.structure_found else 0.0
            pair_pen = f["penalty"] + r["penalty"] + dt * 1.5 + max(0.0, -het_dg - 5.0) * 2.5
            seen_spans.add(span_key)
            pairs.append({
                "forward": {k: v for k, v in f.items() if not k.startswith("_")},
                "reverse": {k: v for k, v in r.items() if not k.startswith("_")},
                "product_start": f["start"],
                "product_end": r["end"],
                "product_length_bp": prod_len,
                "combined_degeneracy": f["degeneracy"] * r["degeneracy"],
                "delta_tm_mean_c": round(dt, 2),
                "representative_heterodimer_dg_kcal_mol": het_dg,
                "pair_penalty": round(pair_pen, 3),
            })

    pairs.sort(key=lambda p: (p["pair_penalty"], p["combined_degeneracy"], p["product_start"]))
    selected = pairs[:body.max_candidates]
    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank

    return {
        "method": "degenerate_primer_design_v1",
        "source_mode": source_mode,
        "iupac_template_length_bp": n,
        "iupac_template_sha256": sha256(iupac_seq),
        "iupac_consensus": iupac_seq if n <= 5000 else iupac_seq[:5000],
        **({"msa": msa_summary} if msa_summary else {}),
        "constraints": {
            "max_degeneracy": body.max_degeneracy,
            "three_prime_exact_bp": body.three_prime_exact_bp,
            "max_three_prime_degeneracy": body.max_three_prime_degeneracy,
            "tm_model": thermo.POLYMERASE_PROFILES[body.conditions.polymerase]["tm_model"],
        },
        "candidate_count": len(selected),
        "candidates": selected,
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 10: Sequencing / Primer Walking (Linear & Circular)
# ---------------------------------------------------------------------------

class PrimerWalkingInput(constructs.SequenceSource):
    read_length_bp: int = Field(default=600, ge=250, le=1000)
    overlap_bp: int = Field(default=100, ge=30, le=300)
    primer_offset_bp: int = Field(default=40, ge=15, le=100)
    strand_mode: Literal["forward", "reverse", "both"] = "both"
    region_start: int | None = Field(default=None, ge=0)
    region_end: int | None = Field(default=None, ge=1)
    target_tm_c: float = Field(default=58.0, ge=48.0, le=68.0)
    min_primer_bp: int = Field(default=18, ge=15, le=26)
    max_primer_bp: int = Field(default=24, ge=18, le=32)
    search_window_bp: int = Field(default=60, ge=20, le=150)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_walk(self):
        if self.min_primer_bp > self.max_primer_bp:
            raise ValueError("min_primer_bp cannot exceed max_primer_bp")
        if self.read_length_bp <= self.overlap_bp + self.primer_offset_bp + 40:
            raise ValueError("read_length_bp must exceed overlap_bp + primer_offset_bp + 40")
        if (self.region_start is None) != (self.region_end is None):
            raise ValueError("Provide region_start and region_end together")
        return self


def _pick_single_sequencing_primer(
    full_seq: str,
    circular: bool,
    anchor_pos: int,
    strand: int,
    body: PrimerWalkingInput,
) -> dict | None:
    n = len(full_seq)
    cond = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    best = None
    w = body.search_window_bp
    haystack = full_seq + full_seq[:body.max_primer_bp] if circular else full_seq
    rc_haystack = reverse_complement(haystack)

    for delta in range(-w, w + 1, 2):
        raw_start = anchor_pos + delta
        if circular:
            pos = raw_start % n
        else:
            if raw_start < 0 or raw_start + body.min_primer_bp > n:
                continue
            pos = raw_start
        for length in range(body.min_primer_bp, body.max_primer_bp + 1):
            if not circular and pos + length > n:
                continue
            bases = circular_slice(full_seq, pos, length) if circular else full_seq[pos:pos + length]
            if not re.fullmatch(r"[ACGT]+", bases):
                continue
            oligo = bases if strand == 1 else reverse_complement(bases)
            bio = oligo_biophysics(oligo)
            if not (35.0 <= bio["gc_percent"] <= 65.0) or bio["max_homopolymer"] >= 5:
                continue
            tm = thermo.calc_polymerase_tm(oligo, body.conditions)["tm_c"]
            if abs(tm - body.target_tm_c) > 6.0:
                continue
            # Ensure primer binding site is unique on template (both strands)
            occ = haystack.count(oligo) + rc_haystack.count(oligo)
            if occ > 1:
                continue
            hp = thermo.safe_calc_hairpin(oligo, **cond)
            hd = thermo.safe_calc_homodimer(oligo, **cond)
            hp_dg = round(hp.dg / 1000.0, 3) if hp.structure_found else 0.0
            hd_dg = round(hd.dg / 1000.0, 3) if hd.structure_found else 0.0
            clamp_bonus = -0.8 if (1 <= bio["three_prime_gc_in_last_5"] <= 3 and oligo[-1] in "GC") else 0.5
            score = (
                abs(tm - body.target_tm_c) * 2.0
                + abs(delta) * 0.06
                + max(0.0, -hp_dg - 2.0) * 3.5
                + max(0.0, -hd_dg - 5.0) * 2.0
                + clamp_bonus
            )
            if best is None or score < best[0]:
                end_pos = (pos + length) % n if circular and pos + length > n else pos + length
                best = (
                    score,
                    {
                        "sequence": oligo,
                        "strand": strand,
                        "start": pos,
                        "end": end_pos,
                        "wraps_origin": circular and (pos + length > n),
                        "length_bp": length,
                        "tm_c": round(tm, 2),
                        "gc_percent": bio["gc_percent"],
                        "hairpin_dg_kcal_mol": hp_dg,
                        "homodimer_dg_kcal_mol": hd_dg,
                        "unique_on_template": True,
                    },
                )
    return best[1] if best is not None else None


def design_sequencing_walking(body: PrimerWalkingInput, store=None) -> dict:
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    topology = rec.get("topology", "linear")
    circular = topology == "circular"
    r_start = body.region_start if body.region_start is not None else 0
    r_end = body.region_end if body.region_end is not None else n
    if r_end > n or r_start >= r_end:
        raise ApiError(422, "INVALID_INTERVAL", f"Invalid interval [{r_start}, {r_end}) for sequence of {n} bp")

    span = r_end - r_start
    usable_read = body.read_length_bp - body.primer_offset_bp
    step = max(80, usable_read - body.overlap_bp)
    primers: list[dict] = []
    fwd_cov = bytearray(span)
    rev_cov = bytearray(span)

    def _mark_cov(mask: bytearray, cov_start: int, cov_len: int) -> None:
        for k in range(cov_len):
            abs_p = (cov_start + k) % n if circular else (cov_start + k)
            if r_start <= abs_p < r_end:
                mask[abs_p - r_start] = 1

    if body.strand_mode in {"forward", "both"}:
        # Place forward sequencing primers every `step` bp so usable reads [end+offset .. end+read_length) tile the region.
        pos = r_start - body.primer_offset_bp - body.min_primer_bp if circular else r_start
        count_f = max(1, math.ceil(span / step))
        for idx in range(count_f):
            anchor = pos + idx * step
            if not circular and anchor > r_end - body.min_primer_bp:
                break
            picked = _pick_single_sequencing_primer(seq, circular, anchor, 1, body)
            if picked is None:
                continue
            read_s = (picked["end"] + body.primer_offset_bp) % n if circular else min(n, picked["end"] + body.primer_offset_bp)
            read_len = min(usable_read, n if circular else max(0, n - read_s))
            _mark_cov(fwd_cov, read_s, read_len)
            primers.append({
                "name": f"SeqWalk_F{idx + 1}",
                "direction": "forward",
                **picked,
                "usable_read_start": read_s,
                "usable_read_end": (read_s + read_len) % n if circular and read_s + read_len > n else read_s + read_len,
                "usable_read_bp": read_len,
            })

    if body.strand_mode in {"reverse", "both"}:
        pos = r_end + body.primer_offset_bp if circular else (r_end - body.min_primer_bp)
        count_r = max(1, math.ceil(span / step))
        for idx in range(count_r):
            anchor = pos - idx * step
            if not circular and anchor < r_start:
                break
            picked = _pick_single_sequencing_primer(seq, circular, anchor, -1, body)
            if picked is None:
                continue
            read_end_abs = (picked["start"] - body.primer_offset_bp) % n if circular else max(0, picked["start"] - body.primer_offset_bp)
            read_s = (read_end_abs - usable_read) % n if circular else max(0, read_end_abs - usable_read)
            read_len = min(usable_read, n if circular else max(0, read_end_abs - read_s))
            _mark_cov(rev_cov, read_s, read_len)
            primers.append({
                "name": f"SeqWalk_R{idx + 1}",
                "direction": "reverse",
                **picked,
                "usable_read_start": read_s,
                "usable_read_end": read_end_abs,
                "usable_read_bp": read_len,
            })

    covered_1x = sum(1 for a, b in zip(fwd_cov, rev_cov) if a or b)
    covered_2x = sum(1 for a, b in zip(fwd_cov, rev_cov) if a and b)

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(("name", "direction", "sequence_5to3", "start", "end", "tm_c", "gc_percent"))
    for p in primers:
        writer.writerow((spreadsheet_cell(p["name"]), p["direction"], p["sequence"], p["start"], p["end"], p["tm_c"], p["gc_percent"]))

    return {
        "method": "sequencing_primer_walking_v1",
        "template_name": rec.get("name", "template"),
        "template_topology": topology,
        "template_length_bp": n,
        "region": [r_start, r_end],
        "strand_mode": body.strand_mode,
        "read_length_bp": body.read_length_bp,
        "overlap_bp": body.overlap_bp,
        "primer_count": len(primers),
        "coverage_summary": {
            "covered_1x_bp": covered_1x,
            "covered_1x_fraction": round(covered_1x / span, 4) if span else 0.0,
            "bidirectional_bp": covered_2x,
            "bidirectional_fraction": round(covered_2x / span, 4) if span else 0.0,
        },
        "primers": primers,
        "order_csv": buf.getvalue(),
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 11: Nested & Semi-Nested PCR Design
# ---------------------------------------------------------------------------

class NestedPCRInput(constructs.SequenceSource):
    mode: Literal["nested", "semi_nested_forward", "semi_nested_reverse"] = "nested"
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    outer_product_min: int = Field(default=350, ge=120, le=15_000)
    outer_product_max: int = Field(default=1000, ge=150, le=20_000)
    inner_product_min: int = Field(default=100, ge=60, le=5000)
    inner_product_max: int = Field(default=300, ge=80, le=10_000)
    min_nesting_margin_bp: int = Field(default=20, ge=5, le=200)
    target_tm_c: float = Field(default=60.0, ge=50.0, le=72.0)
    max_candidates: int = Field(default=5, ge=1, le=20)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_nested(self):
        if self.outer_product_min > self.outer_product_max:
            raise ValueError("outer_product_min cannot exceed outer_product_max")
        if self.inner_product_min > self.inner_product_max:
            raise ValueError("inner_product_min cannot exceed inner_product_max")
        if self.inner_product_min >= self.outer_product_max:
            raise ValueError("inner_product_min must be smaller than outer_product_max")
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together")
        return self


def design_nested_pcr(body: NestedPCRInput, store=None) -> dict:
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    t_obj = (
        engines.Target(segments=[engines.Segment(start=body.target_start, end=body.target_end)], strand=1)
        if body.target_start is not None and body.target_end is not None
        else None
    )
    outer_params = engines.DesignParams(
        profile="custom-v1",
        candidate_count=min(12, max(6, body.max_candidates * 2)),
        tm_celsius=engines.TmRange(min=max(48.0, body.target_tm_c - 3.5), opt=body.target_tm_c, max=min(75.0, body.target_tm_c + 3.5)),
        product_size_bp=engines.ProductRange(min=min(body.outer_product_min, n), max=min(body.outer_product_max, n)),
        target=t_obj,
        conditions=body.conditions,
    )
    outer_res = engines.design(rec, outer_params, _run_tool)
    outer_cands = outer_res.get("candidates") or []
    if not outer_cands:
        raise ApiError(422, "NO_OUTER_PRIMERS", "Primer3 found no outer primer pairs matching the requested constraints")

    cond = thermo.conditions_kwargs(body.conditions, temp_c=37.0)
    nested_sets: list[dict] = []

    for outer in outer_cands:
        o_start = outer["product"]["start"]
        o_len = outer["product_length"]
        outer_amp = circular_slice(seq, o_start, o_len) if outer["product"].get("wraps_origin") else seq[o_start:o_start + o_len]
        f_len = outer["forward"]["length_bp"]
        r_len = outer["reverse"]["length_bp"]

        # Define inner design template inside the outer amplicon with strict nesting margins.
        if body.mode == "nested":
            in_left = f_len + body.min_nesting_margin_bp
            in_right = o_len - r_len - body.min_nesting_margin_bp
            fixed_f = None
            fixed_r = None
        elif body.mode == "semi_nested_forward":
            in_left = 0
            in_right = o_len - r_len - body.min_nesting_margin_bp
            fixed_f = outer["forward"]["sequence"]
            fixed_r = None
        else:
            in_left = f_len + body.min_nesting_margin_bp
            in_right = o_len
            fixed_f = None
            fixed_r = outer["reverse"]["sequence"]

        if in_right - in_left < body.inner_product_min:
            continue

        inner_tpl = outer_amp[in_left:in_right]
        inner_target = None
        if body.target_start is not None and body.target_end is not None and not outer["product"].get("wraps_origin"):
            rel_ts = body.target_start - (o_start + in_left)
            rel_te = body.target_end - (o_start + in_left)
            if 0 < rel_ts < rel_te < len(inner_tpl):
                inner_target = engines.Target(segments=[engines.Segment(start=rel_ts, end=rel_te)], strand=1)

        inner_params = engines.DesignParams(
            profile="custom-v1",
            candidate_count=5,
            tm_celsius=engines.TmRange(min=max(48.0, body.target_tm_c - 3.5), opt=body.target_tm_c, max=min(75.0, body.target_tm_c + 3.5)),
            product_size_bp=engines.ProductRange(min=body.inner_product_min, max=min(body.inner_product_max, len(inner_tpl))),
            fixed_forward_primer=fixed_f,
            fixed_reverse_primer=fixed_r,
            target=inner_target,
            conditions=body.conditions,
        )
        try:
            inner_res = engines.design(
                {"name": "OuterAmplicon", "sequence": inner_tpl, "topology": "linear", "features": []},
                inner_params,
                _run_tool,
            )
        except thermo.OptionalEngineUnavailableError:
            raise
        except (ValueError, RuntimeError):
            continue
        inner_cands = inner_res.get("candidates") or []
        if not inner_cands:
            continue

        best_inner = inner_cands[0]
        # Map inner coordinates back to original template coordinates (circular-safe).
        abs_offset = o_start + in_left
        mapped_inner = {}
        for side in ("forward", "reverse"):
            p = dict(best_inner[side])
            s_abs = (abs_offset + p["start"]) % n
            e_abs = (abs_offset + p["end"]) % n if rec.get("topology") == "circular" and (abs_offset + p["end"]) > n else (abs_offset + p["end"])
            p["start"] = s_abs
            p["end"] = e_abs
            mapped_inner[side] = p

        # Cross-dimer verification across all distinct primers in outer + inner sets
        outer_seqs = (outer["forward"]["sequence"], outer["reverse"]["sequence"])
        inner_seqs = (mapped_inner["forward"]["sequence"], mapped_inner["reverse"]["sequence"])
        worst_cross_dg = 0.0
        for a in outer_seqs:
            for b in inner_seqs:
                if a == b:
                    continue
                het = thermo.safe_calc_heterodimer(a, b, **cond)
                if het.structure_found:
                    worst_cross_dg = min(worst_cross_dg, round(het.dg / 1000.0, 3))

        combined_score = outer["penalty"] + best_inner["penalty"] + max(0.0, -worst_cross_dg - 5.0) * 2.0
        nested_sets.append({
            "mode": body.mode,
            "outer_pair": {
                "forward": outer["forward"],
                "reverse": outer["reverse"],
                "product": outer["product"],
                "product_length_bp": outer["product_length"],
                "penalty": outer["penalty"],
            },
            "inner_pair": {
                "forward": mapped_inner["forward"],
                "reverse": mapped_inner["reverse"],
                "product_start": (abs_offset + best_inner["product"]["start"]) % n,
                "product_end": (abs_offset + best_inner["product"]["end"]) % n if rec.get("topology") == "circular" else (abs_offset + best_inner["product"]["end"]),
                "product_length_bp": best_inner["product_length"],
                "penalty": best_inner["penalty"],
            },
            "outer_inner_worst_dimer_dg_kcal_mol": worst_cross_dg,
            "nesting_verified": True,
            "combined_penalty": round(combined_score, 3),
        })

    nested_sets.sort(key=lambda item: item["combined_penalty"])
    selected = nested_sets[:body.max_candidates]
    for rank, item in enumerate(selected, start=1):
        item["rank"] = rank

    return {
        "method": "nested_pcr_design_v1",
        "mode": body.mode,
        "template_name": rec.get("name", "template"),
        "template_topology": rec.get("topology", "linear"),
        "template_length_bp": n,
        "candidate_count": len(selected),
        "candidates": selected,
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 12: SNP Genotyping Primers (Flanking & Allele-Specific ARMS-PCR)
# ---------------------------------------------------------------------------

class SNPSite(StrictModel):
    position: int = Field(ge=0)
    ref_base: _BASE_STR
    alt_base: _BASE_STR
    label: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def check_diff(self):
        if self.ref_base == self.alt_base:
            raise ValueError("alt_base must differ from ref_base")
        return self


class SNPGenotypingInput(constructs.SequenceSource):
    snps: list[SNPSite] = Field(min_length=1, max_length=64)
    primary_snp_index: int = Field(default=0, ge=0)
    mode: Literal["flanking", "allele_specific", "both"] = "both"
    destabilizing_mismatch: Literal["none", "penultimate_2", "antepenultimate_3", "auto"] = "auto"
    target_tm_c: float = Field(default=60.0, ge=48.0, le=72.0)
    product_min: int = Field(default=100, ge=60, le=3000)
    product_max: int = Field(default=350, ge=80, le=5000)
    min_primer_bp: int = Field(default=18, ge=15, le=28)
    max_primer_bp: int = Field(default=26, ge=18, le=35)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_snp_idx(self):
        if self.primary_snp_index >= len(self.snps):
            raise ValueError("primary_snp_index out of range")
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        return self


def _build_arms_primer(
    template: str,
    snp_pos: int,
    ref_base: str,
    alt_base: str,
    strand: int,
    body: SNPGenotypingInput,
) -> dict | None:
    """Design Ref-specific & Alt-specific primers anchored with 3' terminal base on snp_pos."""
    n = len(template)
    cond = body.conditions
    best = None
    for length in range(body.min_primer_bp, body.max_primer_bp + 1):
        if strand == 1:
            start = snp_pos - length + 1
            if start < 0:
                continue
            base_core = template[start:snp_pos]
            ref_oligo = base_core + ref_base
            alt_oligo = base_core + alt_base
            p_start, p_end = start, snp_pos + 1
        else:
            end = snp_pos + length
            if end > n:
                continue
            downstream = template[snp_pos + 1:end]
            base_core = reverse_complement(downstream)
            ref_oligo = base_core + reverse_complement(ref_base)
            alt_oligo = base_core + reverse_complement(alt_base)
            p_start, p_end = snp_pos, end

        if not re.fullmatch(r"[ACGT]+", ref_oligo):
            continue

        # Optional deliberate internal mismatch at -2 or -3 from 3' end to boost ARMS allele discrimination
        mm_offset = None
        if body.destabilizing_mismatch == "penultimate_2":
            mm_offset = -2
        elif body.destabilizing_mismatch == "antepenultimate_3":
            mm_offset = -3
        elif body.destabilizing_mismatch == "auto":
            # Choose -3 (antepenultimate) if -2 is weak wobble-prone or default -2 for strong destabilization.
            mm_offset = -2 if abs(len(ref_oligo) - 21) <= 4 else -3

        if mm_offset is not None and len(ref_oligo) >= 6:
            orig_b = ref_oligo[mm_offset]
            sub_b = _STRONG_MISMATCH_ALT[orig_b]
            ref_oligo = ref_oligo[:mm_offset] + sub_b + ref_oligo[mm_offset + 1:]
            alt_oligo = alt_oligo[:mm_offset] + sub_b + alt_oligo[mm_offset + 1:]

        ref_tm = thermo.calc_polymerase_tm(ref_oligo, cond)["tm_c"]
        alt_tm = thermo.calc_polymerase_tm(alt_oligo, cond)["tm_c"]
        avg_tm = 0.5 * (ref_tm + alt_tm)
        diff = abs(avg_tm - body.target_tm_c)
        if best is None or diff < best[0]:
            # Compute thermodynamic discrimination ΔΔG: matched allele vs mismatched allele
            target_ref_5to3 = template[p_start:p_end] if strand == 1 else reverse_complement(template[p_start:p_end])
            target_alt_5to3 = target_ref_5to3[:-1] + (alt_base if strand == 1 else reverse_complement(alt_base))
            ref_on_ref = thermo.score_primer_binding_risk(ref_oligo, target_ref_5to3, cond)
            ref_on_alt = thermo.score_primer_binding_risk(ref_oligo, target_alt_5to3, cond)
            alt_on_alt = thermo.score_primer_binding_risk(alt_oligo, target_alt_5to3, cond)
            alt_on_ref = thermo.score_primer_binding_risk(alt_oligo, target_ref_5to3, cond)

            dg_match = ref_on_ref["three_prime_end_dg_kcal_mol"] or 0.0
            dg_mis = ref_on_alt["three_prime_end_dg_kcal_mol"] or 0.0
            best = (
                diff,
                {
                    "strand": strand,
                    "start": p_start,
                    "end": p_end,
                    "length_bp": length,
                    "destabilizing_mismatch_offset_from_3p": abs(mm_offset) if mm_offset is not None else None,
                    "ref_specific_primer": {
                        "sequence": ref_oligo,
                        "tm_c": round(ref_tm, 2),
                        "matched_3p_dg_kcal_mol": ref_on_ref["three_prime_end_dg_kcal_mol"],
                        "mismatched_3p_dg_kcal_mol": ref_on_alt["three_prime_end_dg_kcal_mol"],
                        "matched_risk": ref_on_ref["extension_risk"],
                        "mismatched_risk": ref_on_alt["extension_risk"],
                    },
                    "alt_specific_primer": {
                        "sequence": alt_oligo,
                        "tm_c": round(alt_tm, 2),
                        "matched_3p_dg_kcal_mol": alt_on_alt["three_prime_end_dg_kcal_mol"],
                        "mismatched_3p_dg_kcal_mol": alt_on_ref["three_prime_end_dg_kcal_mol"],
                        "matched_risk": alt_on_alt["extension_risk"],
                        "mismatched_risk": alt_on_ref["extension_risk"],
                    },
                    "specificity_delta_dg_kcal_mol": round(dg_mis - dg_match, 3),
                },
            )
    return best[1] if best is not None else None


def design_snp_genotyping(body: SNPGenotypingInput, store=None) -> dict:
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    for snp in body.snps:
        if snp.position >= n:
            raise ApiError(422, "SNP_OUT_OF_RANGE", f"SNP position {snp.position} exceeds sequence length {n}")
        if seq[snp.position] != snp.ref_base:
            raise ApiError(
                422,
                "SNP_REF_MISMATCH",
                f"Template base at {snp.position} is '{seq[snp.position]}', not declared ref_base '{snp.ref_base}'",
            )

    primary = body.snps[body.primary_snp_index]
    # Build exclusion spans covering every known SNP (±2 bp) so flanking/common primers never sit on SNPs.
    snp_excluded = [
        engines.Segment(start=max(0, s.position - 2), end=min(n, s.position + 3))
        for s in body.snps
    ]

    flanking_result = None
    if body.mode in {"flanking", "both"}:
        # Target is the primary SNP base; exclude all SNP positions so primers flank without overlapping any SNP.
        f_params = engines.DesignParams(
            profile="custom-v1",
            candidate_count=5,
            tm_celsius=engines.TmRange(min=max(48.0, body.target_tm_c - 3.5), opt=body.target_tm_c, max=min(75.0, body.target_tm_c + 3.5)),
            product_size_bp=engines.ProductRange(min=min(body.product_min, n), max=min(body.product_max, n)),
            target=engines.Target(segments=[engines.Segment(start=primary.position, end=primary.position + 1)], strand=1),
            excluded_segments=snp_excluded,
            conditions=body.conditions,
        )
        try:
            res = engines.design(rec, f_params, _run_tool)
            cands = []
            for c in res.get("candidates", []):
                p_start = c["product"]["start"]
                offset_in_amp = primary.position - p_start
                cands.append({
                    **c,
                    "snp_offset_in_amplicon": offset_in_amp,
                    "distance_from_forward_3p": primary.position - c["forward"]["end"],
                    "distance_from_reverse_3p": c["reverse"]["start"] - primary.position,
                })
            flanking_result = {"candidate_count": len(cands), "candidates": cands}
        except thermo.OptionalEngineUnavailableError:
            raise
        except (ValueError, RuntimeError):
            flanking_result = {"candidate_count": 0, "candidates": []}

    arms_result = None
    if body.mode in {"allele_specific", "both"}:
        arms_designs = []
        for strand in (1, -1):
            arms = _build_arms_primer(seq, primary.position, primary.ref_base, primary.alt_base, strand, body)
            if arms is None:
                continue
            # Pick a compatible common partner primer avoiding all SNP positions
            partner_strand = -strand
            common_partner = None
            if partner_strand == -1:
                search_s = min(n, primary.position + max(40, body.product_min - body.max_primer_bp))
                search_e = min(n, primary.position + body.product_max)
            else:
                search_s = max(0, primary.position - body.product_max)
                search_e = max(0, primary.position - max(40, body.product_min - body.max_primer_bp))

            if search_e - search_s >= body.min_primer_bp:
                best_partner = None
                snp_set = {s.position for s in body.snps}
                for pos in range(search_s, search_e - body.min_primer_bp + 1, 2):
                    for length in range(body.min_primer_bp, min(body.max_primer_bp, search_e - pos) + 1):
                        if any(pos - 2 <= sp <= pos + length + 1 for sp in snp_set):
                            continue
                        sub = seq[pos:pos + length]
                        if not re.fullmatch(r"[ACGT]+", sub):
                            continue
                        oligo = sub if partner_strand == 1 else reverse_complement(sub)
                        tm = thermo.calc_polymerase_tm(oligo, body.conditions)["tm_c"]
                        target_tm = arms["ref_specific_primer"]["tm_c"]
                        diff = abs(tm - target_tm)
                        prod_len = (pos + length - arms["start"]) if partner_strand == -1 else (arms["end"] - pos)
                        if not (body.product_min <= prod_len <= body.product_max):
                            continue
                        if best_partner is None or diff < best_partner[0]:
                            best_partner = (
                                diff,
                                {
                                    "sequence": oligo,
                                    "strand": partner_strand,
                                    "start": pos,
                                    "end": pos + length,
                                    "length_bp": length,
                                    "tm_c": round(tm, 2),
                                    "gc_percent": oligo_biophysics(oligo)["gc_percent"],
                                    "product_length_bp": prod_len,
                                },
                            )
                if best_partner is not None:
                    common_partner = best_partner[1]
            if common_partner is not None:
                arms_designs.append({
                    "allele_primer_orientation": "forward" if strand == 1 else "reverse",
                    **arms,
                    "common_partner_primer": common_partner,
                })
        arms_designs.sort(key=lambda d: (-d["specificity_delta_dg_kcal_mol"], abs(d["ref_specific_primer"]["tm_c"] - d["common_partner_primer"]["tm_c"])))
        arms_result = {"design_count": len(arms_designs), "designs": arms_designs}

    return {
        "method": "snp_genotyping_primer_design_v1",
        "template_name": rec.get("name", "template"),
        "template_length_bp": n,
        "primary_snp": primary.model_dump(),
        "avoided_snp_count": len(body.snps),
        "mode": body.mode,
        **({"flanking": flanking_result} if flanking_result is not None else {}),
        **({"allele_specific": arms_result} if arms_result is not None else {}),
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 13: Pre-Design BLAST+ Homology Masking
# ---------------------------------------------------------------------------

class HomologyMaskedDesignInput(constructs.SequenceSource):
    reference_release_id: str = Field(min_length=1, max_length=128)
    min_identity_percent: float = Field(default=80.0, ge=60.0, le=100.0)
    min_hit_length_bp: int = Field(default=25, ge=15, le=200)
    exclude_self_exact: bool = True
    flank_pad_bp: int = Field(default=5, ge=0, le=50)
    parameters: engines.DesignParams = Field(default_factory=engines.DesignParams)


def design_homology_masked_primers(body: HomologyMaskedDesignInput, store=None) -> dict:
    if store is None:
        raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required for BLAST+ homology masking")
    cap = references.capability(store=store)
    if not cap["available"]:
        raise ApiError(503, "BLAST_UNAVAILABLE", "Local BLAST+ is required for pre-design homology masking")
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)

    with store.tx() as db:
        release = references.release_for(db, body.reference_release_id)
    folder = references.verify_index_manifest(store, release)
    panel_seqs = references.load_panel_sequences(folder / "panel.fa")

    with references.blast_db_prefix(folder) as db_prefix:
        raw = _run_tool(
            [
                references.paths(store=store)["blastn"],
                "-task", "blastn",
                "-db", db_prefix,
                "-query", "-",
                "-dust", "no",
                "-evalue", "1e-3",
                "-perc_identity", str(body.min_identity_percent),
                "-outfmt", "6 sseqid qstart qend sstart send pident length",
                "-num_threads", "1",
            ],
            f">query\n{seq}\n",
        )

    raw_intervals: list[tuple[int, int, str, float]] = []
    skipped_self_hits = 0
    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 7:
            continue
        subj = fields[0]
        qs, qe = int(fields[1]) - 1, int(fields[2])
        pident = float(fields[5])
        aln_len = int(fields[6])
        if aln_len < body.min_hit_length_bp or pident < body.min_identity_percent:
            continue
        # Skip self-identity full-length match if the query sequence itself is indexed in the background panel.
        if body.exclude_self_exact and pident >= 99.9 and aln_len >= int(0.95 * n):
            subj_seq = panel_seqs.get(subj, "")
            if subj_seq == seq or subj_seq == reverse_complement(seq):
                skipped_self_hits += 1
                continue
        s_pad = max(0, min(qs, qe) - body.flank_pad_bp)
        e_pad = min(n, max(qs, qe) + body.flank_pad_bp)
        if e_pad > s_pad:
            raw_intervals.append((s_pad, e_pad, subj, pident))

    raw_intervals.sort()
    masked_regions: list[dict] = []
    for s_pos, e_pos, subj, pident in raw_intervals:
        if masked_regions and s_pos <= masked_regions[-1]["end"]:
            prev = masked_regions[-1]
            prev["end"] = max(prev["end"], e_pos)
            prev["length_bp"] = prev["end"] - prev["start"]
            prev["max_identity_percent"] = max(prev["max_identity_percent"], pident)
            if subj not in prev["matched_subjects"]:
                prev["matched_subjects"].append(subj)
        else:
            masked_regions.append({
                "start": s_pos,
                "end": e_pos,
                "length_bp": e_pos - s_pos,
                "max_identity_percent": round(pident, 2),
                "matched_subjects": [subj],
            })

    merged_excluded = list(body.parameters.excluded_segments)
    for reg in masked_regions:
        merged_excluded.append(engines.Segment(start=reg["start"], end=reg["end"]))

    masked_params = body.parameters.model_copy(update={"excluded_segments": merged_excluded})
    try:
        design_res = engines.design(rec, masked_params, _run_tool)
        design_res.pop("raw_input", None)
        design_res.pop("raw_output", None)
    except thermo.OptionalEngineUnavailableError:
        raise
    except (ValueError, RuntimeError) as exc:
        raise ApiError(422, "HOMOLOGY_MASKED_DESIGN_FAILED", str(exc)) from None

    masked_bp = sum(r["length_bp"] for r in masked_regions)
    return {
        "method": "pre_design_blast_homology_masking_v1",
        "reference_release_id": body.reference_release_id,
        "dataset_id": release["dataset_id"],
        "blast_version": cap["version"],
        "template_name": rec.get("name", "template"),
        "template_length_bp": n,
        "skipped_self_hits": skipped_self_hits,
        "masked_region_count": len(masked_regions),
        "masked_total_bp": masked_bp,
        "masked_fraction": round(masked_bp / n, 4) if n else 0.0,
        "masked_homology_regions": masked_regions,
        "design": design_res,
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# Item 14: Interactive Manual Primer Search, False Priming (<=5 mm), & Partner Matching
# ---------------------------------------------------------------------------

class ManualPrimerEvalInput(constructs.SequenceSource):
    start: int = Field(ge=0)
    length: int = Field(default=20, ge=8, le=80)
    strand: Literal[1, -1] = 1
    partner_sequence: LongOligo | None = None
    target_tm_c: float = Field(default=60.0, ge=45.0, le=75.0)
    false_priming_max_mismatches: int = Field(default=5, ge=0, le=5)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    temperature_c: float = Field(default=37.0, ge=0.0, le=100.0)


class ManualPrimerOptimizeInput(constructs.SequenceSource):
    start: int = Field(ge=0)
    length: int = Field(default=20, ge=8, le=80)
    strand: Literal[1, -1] = 1
    search_radius_bp: int = Field(default=30, ge=1, le=200)
    min_length: int = Field(default=18, ge=12, le=45)
    max_length: int = Field(default=26, ge=15, le=60)
    partner_sequence: LongOligo | None = None
    target_tm_c: float = Field(default=60.0, ge=45.0, le=75.0)
    false_priming_max_mismatches: int = Field(default=5, ge=0, le=5)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    temperature_c: float = Field(default=37.0, ge=0.0, le=100.0)
    max_candidates: int = Field(default=8, ge=1, le=20)

    @model_validator(mode="after")
    def check_length_bounds(self):
        if self.min_length > self.max_length:
            raise ValueError("min_length cannot exceed max_length")
        return self


class MatchPartnerInput(constructs.SequenceSource):
    locked_sequence: LongOligo
    locked_side: Literal["forward", "reverse"] = "forward"
    parameters: engines.DesignParams = Field(default_factory=engines.DesignParams)
    false_priming_max_mismatches: int = Field(default=5, ge=0, le=5)


def _scan_false_priming(
    template: str,
    primer_5to3: str,
    *,
    topology: str,
    intended_start: int | None,
    intended_strand: int | None,
    max_mismatches: int,
    conditions: thermo.Conditions,
) -> list[dict]:
    """Scan template (both strands, linear or circular) for secondary binding / false priming sites up to 5 mismatches."""
    n = len(template)
    k = len(primer_5to3)
    if k > n or k < 8:
        return []
    circular = topology == "circular"
    haystack = template + template[:k - 1] if circular else template
    limit = n if circular else n - k + 1
    sites: list[dict] = []

    for strand, word in ((1, primer_5to3), (-1, reverse_complement(primer_5to3))):
        matches = engines.find_mismatched_positions(haystack, word, limit, max_mismatches)
        for pos, mm in matches:
            if intended_start is not None and intended_strand is not None and pos == intended_start and strand == intended_strand and mm == 0:
                continue
            win = haystack[pos:pos + k]
            target_5to3 = win if strand == 1 else reverse_complement(win)
            risk = thermo.score_primer_binding_risk(primer_5to3, target_5to3, conditions)
            fp_risk = risk["extension_risk"]
            dg3 = risk["three_prime_end_dg_kcal_mol"]
            if risk["three_prime_5nt_mismatches"] == 0 and (dg3 is None or dg3 <= -6.0):
                if mm <= 4:
                    fp_risk = "high"
                elif mm == 5 and fp_risk == "low":
                    fp_risk = "medium"
            end_pos = (pos + k) % n if circular and pos + k > n else pos + k
            sites.append({
                "start": pos,
                "end": end_pos,
                "strand": strand,
                "wraps_origin": circular and (pos + k > n),
                "mismatches": mm,
                "three_prime_5nt_mismatches": risk["three_prime_5nt_mismatches"],
                "three_prime_end_dg_kcal_mol": risk["three_prime_end_dg_kcal_mol"],
                "extension_risk": fp_risk,
                "alignment_string": risk["alignment_string"],
            })

    risk_order = {"high": 0, "medium": 1, "low": 2}
    sites.sort(key=lambda s: (risk_order.get(s["extension_risk"], 3), s["mismatches"], s["three_prime_end_dg_kcal_mol"] or 0.0, s["start"]))
    return sites


def _evaluate_manual_on_record(
    rec: dict,
    seq: str,
    *,
    start: int,
    length: int,
    strand: int,
    partner_sequence: str | None,
    target_tm_c: float,
    false_priming_max_mismatches: int,
    conditions: thermo.Conditions,
    temperature_c: float,
) -> dict:
    n = len(seq)
    topology = rec.get("topology", "linear")
    circular = topology == "circular"

    if not circular and start + length > n:
        raise ApiError(422, "PRIMER_OUT_OF_BOUNDS", f"Interval [{start}, {start + length}) exceeds template length {n}")
    if start >= n:
        raise ApiError(422, "PRIMER_OUT_OF_BOUNDS", f"Start {start} exceeds template length {n}")

    raw_slice = circular_slice(seq, start, length) if circular else seq[start:start + length]
    if not re.fullmatch(r"[ACGT]+", raw_slice):
        raise ApiError(422, "AMBIGUOUS_PRIMER_REGION", "Selected template interval contains ambiguous non-ACGT bases")
    primer_seq = raw_slice if strand == 1 else reverse_complement(raw_slice)
    end_pos = (start + length) % n if circular and start + length > n else start + length

    bio = oligo_biophysics(primer_seq)
    tm_info = thermo.calc_polymerase_tm(primer_seq, conditions)
    cond = thermo.conditions_kwargs(conditions, temp_c=temperature_c)
    hp = thermo.thermo_struct(thermo.safe_calc_hairpin(primer_seq, output_structure=True, **cond))
    hd = thermo.thermo_struct(thermo.safe_calc_homodimer(primer_seq, output_structure=True, **cond))

    false_sites = _scan_false_priming(
        seq,
        primer_seq,
        topology=topology,
        intended_start=start,
        intended_strand=strand,
        max_mismatches=false_priming_max_mismatches,
        conditions=conditions,
    )
    high_fp = sum(1 for s in false_sites if s["extension_risk"] == "high")
    med_fp = sum(1 for s in false_sites if s["extension_risk"] == "medium")

    partner_eval = None
    het_dg = 0.0
    if partner_sequence:
        het = thermo.thermo_struct(thermo.safe_calc_heterodimer(primer_seq, partner_sequence, output_structure=True, **cond))
        het_dg = het["delta_g_kcal_mol"] or 0.0
        kin = thermo.predict_pcr_kinetics(
            primer_seq if strand == 1 else partner_sequence,
            partner_sequence if strand == 1 else primer_seq,
            conditions,
        )
        partner_eval = {
            "partner_sequence": partner_sequence,
            "heterodimer": het,
            "pcr_kinetics": kin,
        }

    # Explainable 0-100 Primer Premier-grade composite quality score
    hp_dg = hp["delta_g_kcal_mol"] or 0.0
    hd_dg = hd["delta_g_kcal_mol"] or 0.0
    tm_pen = min(25.0, abs(tm_info["tm_c"] - target_tm_c) * 3.0)
    gc_pen = 0.0 if 40.0 <= bio["gc_percent"] <= 60.0 else min(18.0, min(abs(bio["gc_percent"] - 40.0), abs(bio["gc_percent"] - 60.0)) * 0.9)
    clamp_pen = 0.0 if (1 <= bio["three_prime_gc_in_last_5"] <= 3) else 6.0
    poly_pen = max(0.0, (bio["max_homopolymer"] - 3) * 5.0)
    hp_pen = min(20.0, max(0.0, -hp_dg - 2.0) * 4.0)
    hd_pen = min(20.0, max(0.0, -hd_dg - 5.0) * 3.5)
    het_pen = min(15.0, max(0.0, -het_dg - 5.0) * 3.0) if partner_sequence else 0.0
    fp_pen = min(30.0, high_fp * 14.0 + med_fp * 5.0)
    quality = round(max(0.0, min(100.0, 100.0 - tm_pen - gc_pen - clamp_pen - poly_pen - hp_pen - hd_pen - het_pen - fp_pen)), 1)

    return {
        "method": "manual_primer_evaluation_v1",
        "template_name": rec.get("name", "template"),
        "template_topology": topology,
        "template_length_bp": n,
        "primer": {
            **bio,
            "start": start,
            "end": end_pos,
            "strand": strand,
            "wraps_origin": circular and (start + length > n),
            "tm_c": tm_info["tm_c"],
            "standard_tm_c": tm_info["standard_tm_c"],
            "tm_model": tm_info["tm_model"],
            "polymerase": tm_info["polymerase"],
            "hairpin": hp,
            "homodimer": hd,
        },
        **({"partner_evaluation": partner_eval} if partner_eval else {}),
        "false_priming": {
            "max_mismatches": false_priming_max_mismatches,
            "total_sites": len(false_sites),
            "high_risk_count": high_fp,
            "medium_risk_count": med_fp,
            "sites": false_sites[:30],
        },
        "quality_score": quality,
        "score_breakdown": {
            "tm_penalty": round(tm_pen, 2),
            "gc_penalty": round(gc_pen, 2),
            "clamp_penalty": round(clamp_pen, 2),
            "homopolymer_penalty": round(poly_pen, 2),
            "hairpin_penalty": round(hp_pen, 2),
            "homodimer_penalty": round(hd_pen, 2),
            "heterodimer_penalty": round(het_pen, 2),
            "false_priming_penalty": round(fp_pen, 2),
        },
        "validation": "untested",
    }


def evaluate_manual_primer(body: ManualPrimerEvalInput, store=None) -> dict:
    """Real-time single-primer evaluation for ±1 bp interactive manual search with false priming & 0-100 rating."""
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    return _evaluate_manual_on_record(
        rec,
        seq,
        start=body.start,
        length=body.length,
        strand=body.strand,
        partner_sequence=body.partner_sequence,
        target_tm_c=body.target_tm_c,
        false_priming_max_mismatches=body.false_priming_max_mismatches,
        conditions=body.conditions,
        temperature_c=body.temperature_c,
    )


def _signed_shift(origin: int, candidate: int, length_n: int, circular: bool) -> int:
    diff = candidate - origin
    if circular and length_n > 0:
        if diff > length_n // 2:
            diff -= length_n
        elif diff < -(length_n // 2):
            diff += length_n
    return diff


def optimize_manual_primer(body: ManualPrimerOptimizeInput, store=None) -> dict:
    """Deterministic 2-stage local search around (start, length) to find the highest-scoring primer."""
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    n = len(seq)
    topology = rec.get("topology", "linear")
    circular = topology == "circular"

    baseline = _evaluate_manual_on_record(
        rec,
        seq,
        start=body.start,
        length=body.length,
        strand=body.strand,
        partner_sequence=body.partner_sequence,
        target_tm_c=body.target_tm_c,
        false_priming_max_mismatches=body.false_priming_max_mismatches,
        conditions=body.conditions,
        temperature_c=body.temperature_c,
    )

    cond = thermo.conditions_kwargs(body.conditions, temp_c=body.temperature_c)
    min_len = min(body.min_length, n)
    max_len = min(body.max_length, n)
    seen: set[tuple[int, int]] = set()
    stage1: list[tuple[float, int, int, int, int]] = []  # (upper_bound_score, -abs_shift, -abs_dlen, pos, ln)

    for offset in range(-body.search_radius_bp, body.search_radius_bp + 1):
        raw_start = body.start + offset
        if circular:
            pos = raw_start % n
        else:
            if raw_start < 0 or raw_start >= n:
                continue
            pos = raw_start
        for ln in range(min_len, max_len + 1):
            if not circular and pos + ln > n:
                continue
            key = (pos, ln)
            if key in seen:
                continue
            seen.add(key)
            raw_slice = circular_slice(seq, pos, ln) if circular else seq[pos:pos + ln]
            if not re.fullmatch(r"[ACGT]+", raw_slice):
                continue
            p_seq = raw_slice if body.strand == 1 else reverse_complement(raw_slice)
            bio = oligo_biophysics(p_seq)
            tm_val = thermo.calc_polymerase_tm(p_seq, body.conditions)["tm_c"]
            hp_res = thermo.safe_calc_hairpin(p_seq, output_structure=False, **cond)
            hd_res = thermo.safe_calc_homodimer(p_seq, output_structure=False, **cond)
            hp_dg = (hp_res.dg / 1000.0) if hp_res.structure_found else 0.0
            hd_dg = (hd_res.dg / 1000.0) if hd_res.structure_found else 0.0
            het_dg = 0.0
            if body.partner_sequence:
                het_res = thermo.safe_calc_heterodimer(p_seq, body.partner_sequence, output_structure=False, **cond)
                het_dg = (het_res.dg / 1000.0) if het_res.structure_found else 0.0

            tm_pen = min(25.0, abs(tm_val - body.target_tm_c) * 3.0)
            gc_pen = 0.0 if 40.0 <= bio["gc_percent"] <= 60.0 else min(18.0, min(abs(bio["gc_percent"] - 40.0), abs(bio["gc_percent"] - 60.0)) * 0.9)
            clamp_pen = 0.0 if (1 <= bio["three_prime_gc_in_last_5"] <= 3) else 6.0
            poly_pen = max(0.0, (bio["max_homopolymer"] - 3) * 5.0)
            hp_pen = min(20.0, max(0.0, -hp_dg - 2.0) * 4.0)
            hd_pen = min(20.0, max(0.0, -hd_dg - 5.0) * 3.5)
            het_pen = min(15.0, max(0.0, -het_dg - 5.0) * 3.0) if body.partner_sequence else 0.0
            ub_score = round(max(0.0, min(100.0, 100.0 - tm_pen - gc_pen - clamp_pen - poly_pen - hp_pen - hd_pen - het_pen)), 2)
            shift = _signed_shift(body.start, pos, n, circular)
            stage1.append((ub_score, -abs(shift), -abs(ln - body.length), pos, ln))

    stage1.sort(reverse=True)
    verify_cap = max(20, body.max_candidates * 3)
    verified: list[dict] = []
    verified_keys: set[tuple[int, int]] = set()
    for _, _, _, pos, ln in stage1[:verify_cap]:
        ev = _evaluate_manual_on_record(
            rec,
            seq,
            start=pos,
            length=ln,
            strand=body.strand,
            partner_sequence=body.partner_sequence,
            target_tm_c=body.target_tm_c,
            false_priming_max_mismatches=body.false_priming_max_mismatches,
            conditions=body.conditions,
            temperature_c=body.temperature_c,
        )
        verified.append(ev)
        verified_keys.add((pos, ln))

    if (body.start, body.length) not in verified_keys:
        verified.append(baseline)

    def _rank_key(ev: dict) -> tuple[float, int, float, int]:
        p = ev["primer"]
        fp = ev["false_priming"]
        shift = abs(_signed_shift(body.start, p["start"], n, circular))
        return (
            float(ev["quality_score"]),
            -int(fp["high_risk_count"]),
            -abs(float(p["tm_c"]) - body.target_tm_c),
            -shift,
        )

    verified.sort(key=_rank_key, reverse=True)
    best = verified[0]
    best_p = best["primer"]
    base_p = baseline["primer"]
    delta_start = _signed_shift(body.start, best_p["start"], n, circular)
    delta_len = len(best_p["sequence"]) - body.length
    improvement = round(float(best["quality_score"]) - float(baseline["quality_score"]), 1)

    gains_zh: list[str] = []
    gains_en: list[str] = []
    b_brk = baseline["score_breakdown"]
    o_brk = best["score_breakdown"]
    if o_brk["homopolymer_penalty"] < b_brk["homopolymer_penalty"]:
        gains_zh.append(f"消除长同聚物（扣分 {b_brk['homopolymer_penalty']:.1f}→{o_brk['homopolymer_penalty']:.1f}）")
        gains_en.append(f"reduced homopolymer penalty ({b_brk['homopolymer_penalty']:.1f}→{o_brk['homopolymer_penalty']:.1f})")
    if o_brk["tm_penalty"] < b_brk["tm_penalty"] - 0.5:
        gains_zh.append(f"Tm {base_p['tm_c']:.1f}→{best_p['tm_c']:.1f}°C")
        gains_en.append(f"Tm {base_p['tm_c']:.1f}→{best_p['tm_c']:.1f}°C")
    if o_brk["homodimer_penalty"] < b_brk["homodimer_penalty"] - 0.5 or o_brk["hairpin_penalty"] < b_brk["hairpin_penalty"] - 0.5:
        gains_zh.append("改善发夹/同二聚体二级结构")
        gains_en.append("improved hairpin/homodimer ΔG")
    if o_brk["clamp_penalty"] < b_brk["clamp_penalty"]:
        gains_zh.append("优化 3′ 端 GC 夹")
        gains_en.append("improved 3′ GC clamp")
    if o_brk["false_priming_penalty"] < b_brk["false_priming_penalty"]:
        gains_zh.append("降低模板假引发风险")
        gains_en.append("reduced template false priming")

    if improvement <= 0.0 and delta_start == 0 and delta_len == 0:
        summary_zh = f"当前引物已是 ±{body.search_radius_bp} bp 窗口内最高分（{best['quality_score']:.1f}/100，共评估 {len(stage1)} 组）。"
        summary_en = f"Current primer is already optimal within ±{body.search_radius_bp} bp ({best['quality_score']:.1f}/100 across {len(stage1)} candidates)."
    else:
        reason_zh = "；".join(gains_zh) if gains_zh else "综合热力学与特异性更优"
        reason_en = "; ".join(gains_en) if gains_en else "better overall thermodynamics and specificity"
        summary_zh = (
            f"在 ±{body.search_radius_bp} bp 内扫描 {len(stage1)} 组候选，平移 {delta_start:+d} bp、长度 {body.length}→{len(best_p['sequence'])} nt，"
            f"评分 {baseline['quality_score']:.1f} → {best['quality_score']:.1f}（{improvement:+.1f}）：{reason_zh}。"
        )
        summary_en = (
            f"Scanned {len(stage1)} candidates within ±{body.search_radius_bp} bp: shifted {delta_start:+d} bp, length {body.length}→{len(best_p['sequence'])} nt, "
            f"score {baseline['quality_score']:.1f} → {best['quality_score']:.1f} ({improvement:+.1f}): {reason_en}."
        )

    top_candidates: list[dict] = []
    for rank, ev in enumerate(verified[:body.max_candidates], start=1):
        p = ev["primer"]
        het_eval = ev.get("partner_evaluation") or {}
        cand_het_dg = (het_eval.get("heterodimer") or {}).get("delta_g_kcal_mol")
        top_candidates.append({
            "rank": rank,
            "start": p["start"],
            "end": p["end"],
            "length_bp": len(p["sequence"]),
            "strand": p["strand"],
            "sequence": p["sequence"],
            "tm_c": p["tm_c"],
            "gc_percent": p["gc_percent"],
            "hairpin_dg_kcal_mol": p["hairpin"]["delta_g_kcal_mol"],
            "homodimer_dg_kcal_mol": p["homodimer"]["delta_g_kcal_mol"],
            "heterodimer_dg_kcal_mol": cand_het_dg,
            "high_risk_false_priming": ev["false_priming"]["high_risk_count"],
            "total_false_priming": ev["false_priming"]["total_sites"],
            "delta_start_bp": _signed_shift(body.start, p["start"], n, circular),
            "quality_score": ev["quality_score"],
            "score_breakdown": ev["score_breakdown"],
        })

    return {
        "method": "manual_primer_local_optimize_v1",
        "template_name": rec.get("name", "template"),
        "template_topology": topology,
        "template_length_bp": n,
        "search_window": {
            "center_start": body.start,
            "radius_bp": body.search_radius_bp,
            "min_length": min_len,
            "max_length": max_len,
            "strand": body.strand,
        },
        "evaluated_count": len(stage1),
        "verified_count": len(verified),
        "baseline": baseline,
        "best": best,
        "score_improvement": improvement,
        "delta_start_bp": delta_start,
        "delta_length_bp": delta_len,
        "summary_zh": summary_zh,
        "summary_en": summary_en,
        "top_candidates": top_candidates,
        "validation": "untested",
    }


def match_partner_primer(body: MatchPartnerInput, store=None) -> dict:
    """Lock an existing/literature single primer and design compatible partner primers + false-priming assessment."""
    rec = constructs.resolve_record(store, body)
    seq = normalized(rec["sequence"])
    locked = body.locked_sequence.upper()
    if len(locked) > 60:
        raise ApiError(422, "LOCKED_PRIMER_TOO_LONG", "Locked annealing primer must be <=60 bp for Primer3 partner matching")

    update_field = {"fixed_forward_primer": locked} if body.locked_side == "forward" else {"fixed_reverse_primer": locked}
    # Align Tm window gently around the locked primer Tm so Primer3 finds compatible partners cleanly.
    locked_tm = thermo.safe_calc_tm(locked, **thermo.conditions_kwargs(body.parameters.conditions))
    tm_range = body.parameters.tm_celsius
    if not (tm_range.min <= locked_tm <= tm_range.max):
        tm_range = engines.TmRange(
            min=max(40.0, round(min(tm_range.min, locked_tm - 4.0), 1)),
            opt=round(locked_tm, 1),
            max=min(85.0, round(max(tm_range.max, locked_tm + 4.0), 1)),
        )
    params = body.parameters.model_copy(update={**update_field, "tm_celsius": tm_range})
    try:
        design_res = engines.design(rec, params, _run_tool)
        design_res.pop("raw_input", None)
        design_res.pop("raw_output", None)
    except thermo.OptionalEngineUnavailableError:
        raise
    except (ValueError, RuntimeError) as exc:
        raise ApiError(422, "PARTNER_MATCH_FAILED", str(exc)) from None

    partner_side = "reverse" if body.locked_side == "forward" else "forward"
    for cand in design_res.get("candidates", []):
        p = cand[partner_side]
        fp_sites = _scan_false_priming(
            seq,
            p["sequence"],
            topology=rec.get("topology", "linear"),
            intended_start=p["start"],
            intended_strand=p["strand"],
            max_mismatches=body.false_priming_max_mismatches,
            conditions=body.parameters.conditions,
        )
        cand["partner_false_priming"] = {
            "total_sites": len(fp_sites),
            "high_risk_count": sum(1 for s in fp_sites if s["extension_risk"] == "high"),
            "sites": fp_sites[:10],
        }

    return {
        "method": "locked_partner_primer_matching_v1",
        "locked_side": body.locked_side,
        "locked_sequence": locked,
        "locked_tm_c": round(locked_tm, 2),
        "design": design_res,
        "validation": "untested",
    }


# ---------------------------------------------------------------------------
# FastAPI Routes
# ---------------------------------------------------------------------------

@router.post("/tools/primers/template-structure")
def tool_template_structure(body: TemplateStructureInput, request: Request):
    return analyze_template_structure(body, store=store_for(request))


@router.post("/tools/primers/degenerate")
def tool_degenerate_primers(body: DegeneratePrimerInput, request: Request):
    return design_degenerate_primers(body, store=store_for(request))


@router.post("/tools/primers/walking")
def tool_primer_walking(body: PrimerWalkingInput, request: Request):
    return design_sequencing_walking(body, store=store_for(request))


@router.post("/tools/primers/nested")
def tool_nested_pcr(body: NestedPCRInput, request: Request):
    return design_nested_pcr(body, store=store_for(request))


@router.post("/tools/primers/snp-genotyping")
def tool_snp_genotyping(body: SNPGenotypingInput, request: Request):
    return design_snp_genotyping(body, store=store_for(request))


@router.post("/tools/primers/homology-masked")
def tool_homology_masked(body: HomologyMaskedDesignInput, request: Request):
    return design_homology_masked_primers(body, store=store_for(request))


@router.post("/tools/primers/manual-evaluate")
def tool_manual_evaluate(body: ManualPrimerEvalInput, request: Request):
    return evaluate_manual_primer(body, store=store_for(request))


@router.post("/tools/primers/manual-optimize")
def tool_manual_optimize(body: ManualPrimerOptimizeInput, request: Request):
    return optimize_manual_primer(body, store=store_for(request))


@router.post("/tools/primers/match-partner")
def tool_match_partner(body: MatchPartnerInput, request: Request):
    return match_partner_primer(body, store=store_for(request))
