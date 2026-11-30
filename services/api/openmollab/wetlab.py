"""Deterministic wet-lab reaction mix, cloning molar ratio, and oligo resuspension calculators."""
from __future__ import annotations

import csv
import html
import io
import math
import re
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import Field, StringConstraints, model_validator

from .bio import LongOligo, StrictModel, oligo_biophysics
from .storage import ApiError, spreadsheet_cell
from .thermo import (
    POLYMERASE_PROFILES,
    Conditions,
    calc_polymerase_tm,
    predict_pcr_kinetics,
    safe_calc_tm,
)

router = APIRouter(tags=["Wet-lab calculators"])
WetlabOligo = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1,
                                               max_length=160, pattern=r"^[ACGTacgt]+$")]

_THERMO_POLYMERASE_MAP: dict[
    str, Literal["neb_q5", "phusion_hf", "phusion_gc", "taq", "kapa_hifi", "primestar_gxl"]
] = {
    "Q5": "neb_q5",
    "Phusion": "phusion_hf",
    "Phusion_GC": "phusion_gc",
    "Taq": "taq",
    "KAPA_HiFi": "kapa_hifi",
    "PrimeSTAR_GXL": "primestar_gxl",
}

POLYMERASES: dict[str, dict] = {
    "Q5": {
        "name": "Q5 High-Fidelity 2X Master Mix",
        "master_mix_x": 2.0,
        "initial_denature_c": 98.0,
        "initial_denature_s": 30,
        "denature_c": 98.0,
        "denature_s": 10,
        "anneal_s": 20,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "min_extension_s": 15,
        "final_extension_s": 120,
        "anneal_rule": "min_tm_plus_3_cap_72",
        "default_primer_final_um": 0.5,
        "gc_enhancer_supported": True,
        "notes": "NEB Q5 buffer elevates apparent primer Tm (SantaLucia + Owczarzy Q5 empirical curve); Ta = lower Tm + 3 °C (max 72 °C).",
    },
    "Phusion": {
        "name": "Phusion High-Fidelity 2X Master Mix (HF Buffer)",
        "master_mix_x": 2.0,
        "initial_denature_c": 98.0,
        "initial_denature_s": 30,
        "denature_c": 98.0,
        "denature_s": 10,
        "anneal_s": 20,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "min_extension_s": 15,
        "final_extension_s": 300,
        "anneal_rule": "min_tm_plus_3_cap_72",
        "default_primer_final_um": 0.5,
        "gc_enhancer_supported": True,
        "notes": "Phusion HF uses Breslauer + Schildkraut salt model; Ta = lower Tm + 3 °C for primers >20 nt (max 72 °C); add 3% DMSO for GC >65%.",
    },
    "Phusion_GC": {
        "name": "Phusion High-Fidelity 2X Master Mix (GC Buffer)",
        "master_mix_x": 2.0,
        "initial_denature_c": 98.0,
        "initial_denature_s": 30,
        "denature_c": 98.0,
        "denature_s": 10,
        "anneal_s": 20,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "min_extension_s": 15,
        "final_extension_s": 300,
        "anneal_rule": "min_tm_plus_3_cap_72",
        "default_primer_final_um": 0.5,
        "gc_enhancer_supported": True,
        "notes": "Phusion GC buffer lowers duplex Tm by ~1.5 °C to aid GC-rich amplicons; combine with 3% DMSO if needed.",
    },
    "Taq": {
        "name": "Taq 2X Master Mix",
        "master_mix_x": 2.0,
        "initial_denature_c": 95.0,
        "initial_denature_s": 30,
        "denature_c": 95.0,
        "denature_s": 20,
        "anneal_s": 30,
        "extension_c": 68.0,
        "extension_s_per_kb": 60.0,
        "min_extension_s": 30,
        "final_extension_s": 300,
        "anneal_rule": "min_tm_minus_5",
        "default_primer_final_um": 0.2,
        "gc_enhancer_supported": False,
        "notes": "Standard Taq (50 mM KCl / 1.5 mM Mg2+) extends at 68 °C (~60 s/kb) with annealing ~5 °C below lower primer Tm.",
    },
    "KAPA_HiFi": {
        "name": "KAPA HiFi HotStart 2X ReadyMix",
        "master_mix_x": 2.0,
        "initial_denature_c": 95.0,
        "initial_denature_s": 180,
        "denature_c": 98.0,
        "denature_s": 20,
        "anneal_s": 15,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "min_extension_s": 15,
        "final_extension_s": 60,
        "anneal_rule": "min_tm_minus_2_cap_72",
        "default_primer_final_um": 0.3,
        "gc_enhancer_supported": False,
        "notes": "KAPA HiFi HotStart (2.5 mM Mg2+ high-ionic buffer) requires a 3 min 95 °C activation and 30 s/kb extension at 72 °C.",
    },
    "PrimeSTAR_GXL": {
        "name": "Takara PrimeSTAR GXL DNA Polymerase",
        "master_mix_x": 2.0,
        "initial_denature_c": 98.0,
        "initial_denature_s": 10,
        "denature_c": 98.0,
        "denature_s": 10,
        "anneal_s": 15,
        "extension_c": 68.0,
        "extension_s_per_kb": 60.0,
        "min_extension_s": 20,
        "final_extension_s": 180,
        "anneal_rule": "primestar_55_or_60",
        "default_primer_final_um": 0.2,
        "gc_enhancer_supported": False,
        "notes": "PrimeSTAR GXL uses 55 °C or 60 °C annealing and 68 °C extension (60 s/kb) for high-fidelity long/GC-rich PCR.",
    },
}


class PCRMixInput(StrictModel):
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Q5"
    forward_primer: LongOligo | None = None
    reverse_primer: LongOligo | None = None
    forward_tm_c: float | None = Field(default=None, ge=35.0, le=90.0)
    reverse_tm_c: float | None = Field(default=None, ge=35.0, le=90.0)
    amplicon_length_bp: int = Field(default=1000, ge=50, le=30000)
    reaction_volume_ul: float = Field(default=25.0, ge=5.0, le=200.0)
    reaction_count: int = Field(default=1, ge=1, le=384)
    extra_reactions: float = Field(default=1.0, ge=0.0, le=20.0)
    primer_stock_um: float = Field(default=10.0, gt=0.0, le=1000.0)
    primer_final_um: float | None = Field(default=None, gt=0.0, le=5.0)
    template_volume_ul: float = Field(default=1.0, ge=0.0, le=50.0)
    cycles: int = Field(default=30, ge=10, le=50)
    include_gc_enhancer: bool = False
    dmso_percent: float = Field(default=0.0, ge=0.0, le=10.0)
    betaine_m: float = Field(default=0.0, ge=0.0, le=2.5)

    @model_validator(mode="after")
    def check_tm_inputs(self):
        if self.forward_primer is None and self.forward_tm_c is None:
            raise ValueError("Provide either forward_primer or forward_tm_c")
        if self.reverse_primer is None and self.reverse_tm_c is None:
            raise ValueError("Provide either reverse_primer or reverse_tm_c")
        return self


class AssemblyFragmentInput(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    length_bp: int = Field(ge=20, le=200000)
    conc_ng_ul: float = Field(gt=0.0, le=50000.0)
    molar_ratio: float = Field(default=2.0, gt=0.0, le=20.0)


class AssemblyMixInput(StrictModel):
    method: Literal["gibson", "golden_gate"] = "gibson"
    vector_name: str = Field(default="Vector", min_length=1, max_length=120)
    vector_length_bp: int = Field(ge=200, le=200000)
    vector_conc_ng_ul: float = Field(gt=0.0, le=50000.0)
    vector_mass_ng: float = Field(default=50.0, gt=0.0, le=2000.0)
    inserts: list[AssemblyFragmentInput] = Field(min_length=1, max_length=12)
    total_volume_ul: float = Field(default=20.0, ge=5.0, le=100.0)
    golden_gate_enzyme: str = Field(default="BsaI-HFv2", min_length=1, max_length=40)


class OligoEntry(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    sequence: WetlabOligo
    yield_nmol: float = Field(default=25.0, gt=0.0, le=10000.0)
    scale: str = Field(default="25nm", max_length=32)
    purification: str = Field(default="STD", max_length=32)


class OligoCalcInput(StrictModel):
    oligos: list[OligoEntry] = Field(min_length=1, max_length=200)
    target_stock_um: float = Field(default=100.0, gt=0.0, le=1000.0)
    working_stock_um: float = Field(default=10.0, gt=0.0, le=500.0)
    working_volume_ul: float = Field(default=100.0, gt=0.0, le=5000.0)
    vendor_format: Literal["generic", "idt", "genscript"] = "generic"


def calculate_pcr_mix(body: PCRMixInput) -> dict:
    spec = POLYMERASES[body.polymerase]
    primer_final = body.primer_final_um if body.primer_final_um is not None else spec["default_primer_final_um"]
    poly_key = _THERMO_POLYMERASE_MAP[body.polymerase]
    cond = Conditions(
        polymerase=poly_key,
        oligo_nm=primer_final * 1000.0,
        dmso_percent=body.dmso_percent,
        betaine_m=body.betaine_m,
    )

    f_tm = body.forward_tm_c
    r_tm = body.reverse_tm_c
    std_f_tm = f_tm
    std_r_tm = r_tm
    tm_model = POLYMERASE_PROFILES[poly_key]["tm_model"]
    if body.forward_primer is not None:
        f_info = calc_polymerase_tm(body.forward_primer, cond)
        f_tm = round(f_info["tm_c"], 2)
        std_f_tm = round(f_info["standard_tm_c"], 2)
    if body.reverse_primer is not None:
        r_info = calc_polymerase_tm(body.reverse_primer, cond)
        r_tm = round(r_info["tm_c"], 2)
        std_r_tm = round(r_info["standard_tm_c"], 2)
    assert f_tm is not None and r_tm is not None

    low_tm = min(f_tm, r_tm)
    delta_tm = round(abs(f_tm - r_tm), 2)
    rule = spec["anneal_rule"]
    if rule == "min_tm_plus_3_cap_72":
        anneal_tm = min(low_tm + 3.0, 72.0)
    elif rule == "min_tm_minus_2_cap_72":
        anneal_tm = min(low_tm - 2.0, 72.0)
    elif rule == "primestar_55_or_60":
        anneal_tm = 60.0 if low_tm >= 60.0 else 55.0
    else:
        anneal_tm = max(45.0, low_tm - 5.0)
    anneal_tm = round(anneal_tm, 1)

    kinetics = None
    if body.forward_primer is not None and body.reverse_primer is not None:
        kinetics = predict_pcr_kinetics(
            body.forward_primer,
            body.reverse_primer,
            cond,
            amplicon_length_bp=body.amplicon_length_bp,
        )

    ext_s = max(spec["min_extension_s"], math.ceil((body.amplicon_length_bp / 1000.0) * spec["extension_s_per_kb"]))

    mm_ul = round(body.reaction_volume_ul / spec["master_mix_x"], 2)
    primer_ul = round((primer_final / body.primer_stock_um) * body.reaction_volume_ul, 2)
    enhancer_ul = round(0.2 * body.reaction_volume_ul, 2) if (body.include_gc_enhancer and spec["gc_enhancer_supported"]) else 0.0
    dmso_ul = round((body.dmso_percent / 100.0) * body.reaction_volume_ul, 2) if body.dmso_percent > 0 else 0.0
    betaine_ul = round((body.betaine_m / 5.0) * body.reaction_volume_ul, 2) if body.betaine_m > 0 else 0.0
    water_ul = round(body.reaction_volume_ul - mm_ul - 2 * primer_ul - enhancer_ul - dmso_ul - betaine_ul - body.template_volume_ul, 2)
    if water_ul < 0:
        raise ApiError(422, "VOLUME_EXCEEDS_REACTION", f"Reagent volumes exceed {body.reaction_volume_ul} µL reaction volume")

    multiplier = body.reaction_count + body.extra_reactions
    rows = [
        {"component": spec["name"], "per_rxn_ul": mm_ul, "master_mix_ul": round(mm_ul * multiplier, 2), "final_conc": "1X"},
        {"component": f"Forward primer ({body.primer_stock_um:g} µM)", "per_rxn_ul": primer_ul,
         "master_mix_ul": round(primer_ul * multiplier, 2), "final_conc": f"{primer_final:g} µM"},
        {"component": f"Reverse primer ({body.primer_stock_um:g} µM)", "per_rxn_ul": primer_ul,
         "master_mix_ul": round(primer_ul * multiplier, 2), "final_conc": f"{primer_final:g} µM"},
    ]
    if enhancer_ul > 0:
        rows.append({
            "component": "5X GC Enhancer", "per_rxn_ul": enhancer_ul,
            "master_mix_ul": round(enhancer_ul * multiplier, 2), "final_conc": "1X",
        })
    if dmso_ul > 0:
        rows.append({
            "component": "DMSO (100%)", "per_rxn_ul": dmso_ul,
            "master_mix_ul": round(dmso_ul * multiplier, 2), "final_conc": f"{body.dmso_percent:g}%",
        })
    if betaine_ul > 0:
        rows.append({
            "component": "Betaine (5 M stock)", "per_rxn_ul": betaine_ul,
            "master_mix_ul": round(betaine_ul * multiplier, 2), "final_conc": f"{body.betaine_m:g} M",
        })
    rows.append({
        "component": "Nuclease-free water", "per_rxn_ul": water_ul,
        "master_mix_ul": round(water_ul * multiplier, 2), "final_conc": "to volume",
    })

    aliquot_ul = round(body.reaction_volume_ul - body.template_volume_ul, 2)
    total_mm_ul = round(sum(r["master_mix_ul"] for r in rows), 2)

    two_step = anneal_tm >= spec["extension_c"] - 1.0
    protocol = [
        {"step": "Initial denaturation", "temp_c": spec["initial_denature_c"], "duration_s": spec["initial_denature_s"], "cycles": 1},
        {"step": "Denaturation", "temp_c": spec["denature_c"], "duration_s": spec["denature_s"], "cycles": body.cycles},
        *([] if two_step else [{"step": "Annealing", "temp_c": anneal_tm, "duration_s": spec["anneal_s"], "cycles": body.cycles}]),
        {"step": "Annealing & Extension (2-step)" if two_step else "Extension",
         "temp_c": spec["extension_c"], "duration_s": ext_s, "cycles": body.cycles},
        {"step": "Final extension", "temp_c": spec["extension_c"], "duration_s": spec["final_extension_s"], "cycles": 1},
        {"step": "Hold", "temp_c": 4.0, "duration_s": None, "cycles": 1},
    ]

    warnings: list[str] = ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    if (body.forward_primer and len(body.forward_primer) > 40) or (body.reverse_primer and len(body.reverse_primer) > 40):
        warnings.append("LONG_PRIMER_USE_ANNEALING_CORE_TM_IF_TAILED")
    if delta_tm > 4.0:
        warnings.append("HIGH_PRIMER_DELTA_TM_TOUCHDOWN_RECOMMENDED")
    if primer_ul < 0.5:
        warnings.append("LOW_PRIMER_PIPETTE_VOLUME_CONSIDER_WORKING_DILUTION")
    if body.include_gc_enhancer and not spec["gc_enhancer_supported"]:
        warnings.append("GC_ENHANCER_NOT_APPLICABLE_TO_SELECTED_POLYMERASE")

    return {
        "method": "wetlab_pcr_mix_v2",
        "polymerase": body.polymerase,
        "polymerase_name": spec["name"],
        "tm_model": tm_model,
        "forward_tm_c": f_tm,
        "reverse_tm_c": r_tm,
        "standard_forward_tm_c": std_f_tm,
        "standard_reverse_tm_c": std_r_tm,
        "buffer_tm_shift_c": round(0.5 * ((f_tm - (std_f_tm or f_tm)) + (r_tm - (std_r_tm or r_tm))), 2),
        "delta_tm_c": delta_tm,
        "recommended_anneal_tm_c": anneal_tm,
        "anneal_rule": rule,
        "extension_time_s": ext_s,
        "two_step_pcr": two_step,
        "reaction_volume_ul": body.reaction_volume_ul,
        "reaction_count": body.reaction_count,
        "master_mix_multiplier": multiplier,
        "aliquot_master_mix_per_tube_ul": aliquot_ul,
        "template_per_tube_ul": body.template_volume_ul,
        "total_master_mix_ul": total_mm_ul,
        "master_mix_table": rows,
        "protocol": protocol,
        **({"pcr_kinetics": kinetics} if kinetics is not None else {}),
        "notes": spec["notes"],
        "warnings": warnings,
        "validation": "untested",
    }


def _dsdna_pmol(mass_ng: float, length_bp: int) -> float:
    """Convert dsDNA mass (ng) and length (bp) to pmol using 650 Da/bp."""
    return (mass_ng * 1000.0) / (length_bp * 650.0)


def _dsdna_ng(pmol: float, length_bp: int) -> float:
    return (pmol * length_bp * 650.0) / 1000.0


def calculate_assembly_mix(body: AssemblyMixInput) -> dict:
    vector_pmol = _dsdna_pmol(body.vector_mass_ng, body.vector_length_bp)
    vector_ul = body.vector_mass_ng / body.vector_conc_ng_ul
    warnings: list[str] = ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]

    dna_rows = [{
        "role": "vector",
        "name": body.vector_name,
        "length_bp": body.vector_length_bp,
        "conc_ng_ul": body.vector_conc_ng_ul,
        "molar_ratio": 1.0,
        "amount_pmol": round(vector_pmol, 4),
        "required_ng": round(body.vector_mass_ng, 2),
        "volume_ul": round(vector_ul, 2),
        "pipette_note": (
            f"Volume <0.5 µL; dilute 1:10 ({round(vector_ul * 10, 2)} µL of 1:10 stock)" if vector_ul < 0.5 else "Direct pipette"
        ),
    }]
    if vector_ul < 0.5:
        warnings.append(f"LOW_PIPETTE_VOLUME_{body.vector_name}")

    total_pmol = vector_pmol
    total_dna_ul = vector_ul
    for ins in body.inserts:
        ins_pmol = vector_pmol * ins.molar_ratio
        ins_ng = _dsdna_ng(ins_pmol, ins.length_bp)
        ins_ul = ins_ng / ins.conc_ng_ul
        total_pmol += ins_pmol
        total_dna_ul += ins_ul
        if ins_ul < 0.5:
            warnings.append(f"LOW_PIPETTE_VOLUME_{ins.name}")
        dna_rows.append({
            "role": "insert",
            "name": ins.name,
            "length_bp": ins.length_bp,
            "conc_ng_ul": ins.conc_ng_ul,
            "molar_ratio": ins.molar_ratio,
            "amount_pmol": round(ins_pmol, 4),
            "required_ng": round(ins_ng, 2),
            "volume_ul": round(ins_ul, 2),
            "pipette_note": (
                f"Volume <0.5 µL; dilute 1:10 ({round(ins_ul * 10, 2)} µL of 1:10 stock)" if ins_ul < 0.5 else "Direct pipette"
            ),
        })

    if body.method == "gibson":
        mm_ul = round(body.total_volume_ul * 0.5, 2)
        reagents = [{"component": "2X Gibson / NEBuilder HiFi Master Mix", "volume_ul": mm_ul}]
        reagent_total = mm_ul
        incubation = "50 °C for 15 min (2–3 fragments) or 60 min (4–6 fragments)."
        frag_count = 1 + len(body.inserts)
        rec_low, rec_high = (0.03, 0.20) if frag_count <= 3 else (0.20, 0.50)
        if not (rec_low <= total_pmol <= rec_high):
            warnings.append(f"TOTAL_DNA_PMOL_OUTSIDE_RECOMMENDED_{rec_low:.2f}_TO_{rec_high:.2f}_PMOL")
    else:
        buf_ul = round(body.total_volume_ul * 0.1, 2)
        enz_ul = 1.0 if body.total_volume_ul <= 25.0 else round(body.total_volume_ul * 0.05, 2)
        reagents = [
            {"component": "10X T4 DNA Ligase Buffer", "volume_ul": buf_ul},
            {"component": f"Golden Gate Enzyme Mix ({body.golden_gate_enzyme} + T4 Ligase)", "volume_ul": enz_ul},
        ]
        reagent_total = round(buf_ul + enz_ul, 2)
        incubation = "30 cycles of (37 °C 5 min → 16 °C 5 min), followed by 60 °C 5 min heat inactivation."

    water_ul = round(body.total_volume_ul - reagent_total - total_dna_ul, 2)
    if water_ul < 0:
        warnings.append("DNA_VOLUME_EXCEEDS_TOTAL_REACTION_VOLUME")
    reagents.append({"component": "Nuclease-free water", "volume_ul": max(0.0, water_ul)})

    return {
        "method": f"wetlab_{body.method}_molar_calculator_v1",
        "assembly_type": body.method,
        "total_volume_ul": body.total_volume_ul,
        "total_dna_pmol": round(total_pmol, 4),
        "total_dna_volume_ul": round(total_dna_ul, 2),
        "water_volume_ul": water_ul,
        "volume_feasible": water_ul >= 0,
        "dna_components": dna_rows,
        "reagents": reagents,
        "incubation_protocol": incubation,
        "warnings": warnings,
        "validation": "untested",
    }


def calculate_oligo_resuspension(body: OligoCalcInput) -> dict:
    rows = []
    for entry in body.oligos:
        seq = entry.sequence.upper()
        bio = oligo_biophysics(seq)
        tm = round(safe_calc_tm(seq), 2) if len(seq) >= 8 else None
        # 1 nmol in 10 µL = 100 µM; generally ul = nmol * (1000 / target_um)
        stock_ul = round(entry.yield_nmol * (1000.0 / body.target_stock_um), 1)
        work_stock_ul = round((body.working_stock_um / body.target_stock_um) * body.working_volume_ul, 2)
        work_water_ul = round(body.working_volume_ul - work_stock_ul, 2)
        if work_water_ul < 0:
            raise ApiError(422, "INVALID_WORKING_CONC", "working_stock_um cannot exceed target_stock_um")
        rows.append({
            "name": entry.name,
            "sequence": seq,
            "length_bp": bio["length_bp"],
            "gc_percent": bio["gc_percent"],
            "tm_c": tm,
            "molecular_weight_da": bio["molecular_weight_da"],
            "yield_nmol": entry.yield_nmol,
            "target_stock_um": body.target_stock_um,
            "resuspension_buffer_ul": stock_ul,
            "working_dilution": {
                "working_stock_um": body.working_stock_um,
                "working_volume_ul": body.working_volume_ul,
                "stock_ul": work_stock_ul,
                "water_ul": work_water_ul,
            },
            "scale": entry.scale,
            "purification": entry.purification,
        })

    # Format vendor-ready order sheet CSV/TSV
    buf = io.StringIO(newline="")
    if body.vendor_format == "idt":
        writer = csv.writer(buf, delimiter="\t")
        writer.writerow(("Name", "Sequence", "Scale", "Purification"))
        for r in rows:
            writer.writerow((spreadsheet_cell(r["name"]), r["sequence"], r["scale"], r["purification"]))
        delim = "tsv"
    elif body.vendor_format == "genscript":
        writer = csv.writer(buf)
        writer.writerow(("Oligo Name", "Sequence (5'->3')", "Yield/Scale", "Purification"))
        for r in rows:
            writer.writerow((spreadsheet_cell(r["name"]), r["sequence"], r["scale"], r["purification"]))
        delim = "csv"
    else:
        writer = csv.writer(buf)
        writer.writerow(("name", "sequence_5to3", "length_bp", "gc_percent", "tm_c", "yield_nmol", "buffer_ul_for_stock"))
        for r in rows:
            writer.writerow((
                spreadsheet_cell(r["name"]), r["sequence"], r["length_bp"], r["gc_percent"],
                r["tm_c"] if r["tm_c"] is not None else "", r["yield_nmol"], r["resuspension_buffer_ul"],
            ))
        delim = "csv"

    return {
        "method": "wetlab_oligo_resuspension_v1",
        "oligo_count": len(rows),
        "target_stock_um": body.target_stock_um,
        "vendor_format": body.vendor_format,
        "order_sheet_format": delim,
        "order_sheet": buf.getvalue(),
        "oligos": rows,
        "validation": "untested",
    }


@router.post("/tools/wetlab/pcr-mix")
def tool_wetlab_pcr_mix(body: PCRMixInput):
    return calculate_pcr_mix(body)


@router.post("/tools/wetlab/assembly-mix")
def tool_wetlab_assembly_mix(body: AssemblyMixInput):
    return calculate_assembly_mix(body)


@router.post("/tools/wetlab/oligos")
def tool_wetlab_oligos(body: OligoCalcInput):
    return calculate_oligo_resuspension(body)


# ---------------------------------------------------------------------------
# 96/384-Well Plate Layout (SVG/CSV), Printable Thermocycler Card & Opentrons CSV
# ---------------------------------------------------------------------------

_WELL_COORD_RE = re.compile(r"^([A-Pa-p])0?([1-9]|1[0-9]|2[0-4])$")
_ROLE_COLORS: dict[str, str] = {
    "sample": "#2563eb",
    "ntc": "#94a3b8",
    "no_rt": "#8b5cf6",
    "negative": "#64748b",
    "positive": "#16a34a",
    "standard": "#d97706",
}


class PlateSampleInput(StrictModel):
    sample_name: str = Field(min_length=1, max_length=120)
    assay_name: str = Field(default="PCR", min_length=1, max_length=120)
    role: Literal["sample", "ntc", "no_rt", "negative", "positive", "standard"] = "sample"
    replicates: int = Field(default=1, ge=1, le=96)
    well_ids: list[str] | None = Field(default=None, max_length=96)
    template_ul: float = Field(default=1.0, ge=0.0, le=100.0)
    master_mix_ul: float = Field(default=24.0, ge=0.0, le=200.0)
    source_well: str = Field(default="A1", min_length=1, max_length=16)
    notes: str = Field(default="", max_length=240)


class PlateLayoutInput(StrictModel):
    title: str = Field(default="OpenMolLab Reaction Plate", min_length=1, max_length=160)
    plate_format: Literal["96", "384"] = "96"
    fill_order: Literal["row", "column"] = "row"
    samples: list[PlateSampleInput] = Field(min_length=1, max_length=384)
    master_mix_source_slot: str = Field(default="1", min_length=1, max_length=16)
    template_source_slot: str = Field(default="2", min_length=1, max_length=16)
    dest_plate_slot: str = Field(default="3", min_length=1, max_length=16)
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Q5"
    anneal_tm_c: float = Field(default=62.0, ge=40.0, le=80.0)
    amplicon_length_bp: int = Field(default=1000, ge=50, le=30000)
    cycles: int = Field(default=30, ge=10, le=50)
    reaction_volume_ul: float = Field(default=25.0, ge=5.0, le=200.0)


def _well_sequence(plate_format: str, fill_order: str) -> list[tuple[int, int, str]]:
    rows = 16 if plate_format == "384" else 8
    cols = 24 if plate_format == "384" else 12
    coords: list[tuple[int, int, str]] = []
    if fill_order == "column":
        for c in range(cols):
            for r in range(rows):
                coords.append((r, c, f"{chr(ord('A') + r)}{c + 1}"))
    else:
        for r in range(rows):
            for c in range(cols):
                coords.append((r, c, f"{chr(ord('A') + r)}{c + 1}"))
    return coords


def _parse_well(well_id: str, max_rows: int, max_cols: int) -> tuple[int, int, str]:
    m = _WELL_COORD_RE.fullmatch(well_id.strip())
    if not m:
        raise ApiError(422, "INVALID_WELL_ID", f"Invalid plate well coordinate '{well_id}'.")
    r = ord(m.group(1).upper()) - ord("A")
    c = int(m.group(2)) - 1
    if r >= max_rows or c >= max_cols:
        raise ApiError(422, "WELL_OUT_OF_RANGE", f"Well '{well_id}' exceeds {max_rows * max_cols}-well plate dimensions.")
    return r, c, f"{chr(ord('A') + r)}{c + 1}"


def _render_plate_svg(title: str, plate_format: str, assigned: list[dict]) -> str:
    is_384 = plate_format == "384"
    rows, cols = (16, 24) if is_384 else (8, 12)
    cell = 26 if is_384 else 48
    rad = 10 if is_384 else 18
    pad_x, pad_y = 44, 58
    width = pad_x + cols * cell + 28
    height = pad_y + rows * cell + 52
    by_coord = {(w["row"], w["col"]): w for w in assigned}

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect x="0" y="0" width="100%" height="100%" fill="#ffffff" rx="8"/>',
        f'<text x="16" y="24" font-family="system-ui,sans-serif" font-size="14" font-weight="700" fill="#0f172a">{html.escape(title)} ({plate_format}-well)</text>',
        f'<rect x="{pad_x - 8}" y="{pad_y - 8}" width="{cols * cell + 16}" height="{rows * cell + 16}" rx="10" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.5"/>',
    ]
    for c in range(cols):
        cx = pad_x + c * cell + cell / 2
        parts.append(f'<text x="{cx:.1f}" y="{pad_y - 14}" text-anchor="middle" font-family="monospace" font-size="{9 if is_384 else 11}" fill="#475569">{c + 1}</text>')
    for r in range(rows):
        cy = pad_y + r * cell + cell / 2 + 4
        parts.append(f'<text x="{pad_x - 18}" y="{cy:.1f}" text-anchor="middle" font-family="monospace" font-size="{9 if is_384 else 11}" font-weight="600" fill="#475569">{chr(ord("A") + r)}</text>')
        for c in range(cols):
            cx = pad_x + c * cell + cell / 2
            cy_c = pad_y + r * cell + cell / 2
            item = by_coord.get((r, c))
            if item is None:
                parts.append(f'<circle cx="{cx:.1f}" cy="{cy_c:.1f}" r="{rad}" fill="#ffffff" stroke="#cbd5e1" stroke-width="1"/>')
            else:
                fill = _ROLE_COLORS.get(item["role"], "#2563eb")
                lbl = html.escape(item["sample_name"][: (3 if is_384 else 6)])
                parts.append(f'<circle cx="{cx:.1f}" cy="{cy_c:.1f}" r="{rad}" fill="{fill}" fill-opacity="0.88" stroke="#1e293b" stroke-width="1"/>')
                parts.append(f'<text x="{cx:.1f}" y="{cy_c + 3:.1f}" text-anchor="middle" font-family="monospace" font-size="{7 if is_384 else 9}" fill="#ffffff">{lbl}</text>')

    # Legend
    ly = pad_y + rows * cell + 28
    lx = 16
    for role, color in _ROLE_COLORS.items():
        parts.append(f'<circle cx="{lx + 6}" cy="{ly - 4}" r="5" fill="{color}"/>')
        parts.append(f'<text x="{lx + 16}" y="{ly}" font-family="system-ui,sans-serif" font-size="11" fill="#334155">{role.upper()}</text>')
        lx += 82
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _build_thermocycler_card(body: PlateLayoutInput, well_count: int) -> dict:
    spec = POLYMERASES[body.polymerase]
    ext_s = max(spec["min_extension_s"], math.ceil((body.amplicon_length_bp / 1000.0) * spec["extension_s_per_kb"]))
    two_step = body.anneal_tm_c >= spec["extension_c"] - 1.0
    protocol = [
        {"step": "Initial denaturation", "temp_c": spec["initial_denature_c"], "duration_s": spec["initial_denature_s"], "cycles": 1},
        {"step": "Denaturation", "temp_c": spec["denature_c"], "duration_s": spec["denature_s"], "cycles": body.cycles},
        *([] if two_step else [{"step": "Annealing", "temp_c": body.anneal_tm_c, "duration_s": spec["anneal_s"], "cycles": body.cycles}]),
        {"step": "Annealing & Extension (2-step)" if two_step else "Extension",
         "temp_c": spec["extension_c"], "duration_s": ext_s, "cycles": body.cycles},
        {"step": "Final extension", "temp_c": spec["extension_c"], "duration_s": spec["final_extension_s"], "cycles": 1},
        {"step": "Hold", "temp_c": 4.0, "duration_s": None, "cycles": 1},
    ]
    md_lines = [
        f"# Thermocycler Card — {body.title}",
        f"- Polymerase: **{spec['name']}** · Plate: **{body.plate_format}-well** ({well_count} active wells, {body.reaction_volume_ul:g} µL/well)",
        f"- Amplicon: **{body.amplicon_length_bp} bp** · Annealing: **{body.anneal_tm_c:.1f} °C** · Cycles: **{body.cycles}**\n",
        "| Step | Temp (°C) | Duration (s) | Cycles |",
        "| --- | ---: | ---: | ---: |",
        *(f"| {s['step']} | {s['temp_c']} | {s['duration_s'] if s['duration_s'] is not None else '∞'} | {s['cycles']} |" for s in protocol),
    ]
    html_rows = "".join(
        "<tr>"
        f"<td>{html.escape(s['step'])}</td>"
        f"<td>{s['temp_c']} °C</td>"
        f"<td>{'∞' if s['duration_s'] is None else str(s['duration_s']) + ' s'}</td>"
        f"<td>{s['cycles']}</td>"
        "</tr>"
        for s in protocol
    )
    card_html = (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;">'
        f"<title>{html.escape(body.title)} · Thermocycler Card</title>"
        f"<main><h1>{html.escape(body.title)}</h1>"
        f"<p>{html.escape(spec['name'])} · {body.plate_format}-well ({well_count} wells, {body.reaction_volume_ul:g} µL)</p>"
        "<table><thead><tr><th>Step</th><th>Temp</th><th>Duration</th><th>Cycles</th></tr></thead>"
        f"<tbody>{html_rows}</tbody></table></main></html>\n"
    )
    return {
        "polymerase": body.polymerase,
        "polymerase_name": spec["name"],
        "anneal_tm_c": body.anneal_tm_c,
        "extension_time_s": ext_s,
        "cycles": body.cycles,
        "protocol": protocol,
        "markdown": "\n".join(md_lines) + "\n",
        "html": card_html,
    }


def generate_plate_layout(body: PlateLayoutInput) -> dict:
    """Generate 96/384-well reaction plate SVG, spreadsheet-safe CSV, Opentrons worklist CSV, and thermocycler card."""
    max_rows, max_cols = (16, 24) if body.plate_format == "384" else (8, 12)
    capacity = max_rows * max_cols
    ordered_slots = _well_sequence(body.plate_format, body.fill_order)
    used_wells: set[str] = set()
    auto_cursor = 0
    assigned: list[dict] = []

    # Reserve explicit well IDs first to prevent auto-assignment collisions.
    for entry in body.samples:
        if entry.well_ids:
            for wid in entry.well_ids:
                _, _, canon_wid = _parse_well(wid, max_rows, max_cols)
                if canon_wid in used_wells:
                    raise ApiError(422, "DUPLICATE_WELL_ID", f"Well '{canon_wid}' is assigned more than once.")
                used_wells.add(canon_wid)

    explicit_reserved = set(used_wells)
    used_wells.clear()

    def next_free_slot() -> tuple[int, int, str]:
        nonlocal auto_cursor
        while auto_cursor < len(ordered_slots):
            r, c, wid = ordered_slots[auto_cursor]
            auto_cursor += 1
            if wid not in used_wells and wid not in explicit_reserved:
                return r, c, wid
        raise ApiError(422, "PLATE_CAPACITY_EXCEEDED", f"Requested reactions exceed {capacity}-well plate capacity.")

    for entry in body.samples:
        targets: list[tuple[int, int, str]] = []
        if entry.well_ids:
            for wid in entry.well_ids:
                targets.append(_parse_well(wid, max_rows, max_cols))
        else:
            for _ in range(entry.replicates):
                targets.append(next_free_slot())
        for rep_idx, (r, c, wid) in enumerate(targets, start=1):
            if wid in used_wells:
                raise ApiError(422, "DUPLICATE_WELL_ID", f"Well '{wid}' is assigned more than once.")
            used_wells.add(wid)
            tpl_ul = 0.0 if entry.role == "ntc" else entry.template_ul
            assigned.append({
                "well_id": wid,
                "row": r,
                "col": c,
                "replicate": rep_idx,
                "role": entry.role,
                "sample_name": entry.sample_name,
                "assay_name": entry.assay_name,
                "master_mix_ul": round(entry.master_mix_ul, 2),
                "template_ul": round(tpl_ul, 2),
                "total_ul": round(entry.master_mix_ul + tpl_ul, 2),
                "source_well": entry.source_well.upper(),
                "notes": entry.notes,
            })

    # 1. Spreadsheet-safe plate map CSV (CSV formula injection protected via storage.spreadsheet_cell)
    plate_buf = io.StringIO(newline="")
    p_writer = csv.writer(plate_buf, quoting=csv.QUOTE_ALL)
    p_writer.writerow(("well_id", "role", "sample_name", "assay_name", "replicate", "master_mix_ul", "template_ul", "total_ul", "notes"))
    for w in assigned:
        p_writer.writerow((
            w["well_id"],
            w["role"],
            spreadsheet_cell(w["sample_name"]),
            spreadsheet_cell(w["assay_name"]),
            w["replicate"],
            w["master_mix_ul"],
            w["template_ul"],
            w["total_ul"],
            spreadsheet_cell(w["notes"]),
        ))

    # 2. Opentrons-style liquid-handling transfer worklist CSV (master mix distribution -> sample/water transfers)
    dest_labware = f"biorad_{body.plate_format}_wellplate_200ul_pcr" if body.plate_format == "96" else "biorad_384_wellplate_50ul"
    ot_buf = io.StringIO(newline="")
    ot_writer = csv.writer(ot_buf, quoting=csv.QUOTE_ALL)
    ot_writer.writerow((
        "step", "source_labware", "source_slot", "source_well",
        "dest_labware", "dest_slot", "dest_well", "volume_ul", "reagent", "mix_after_ul", "notes",
    ))
    assay_source_well: dict[str, str] = {}
    step_num = 0
    for w in assigned:
        if w["assay_name"] not in assay_source_well:
            idx = len(assay_source_well)
            assay_source_well[w["assay_name"]] = f"{chr(ord('A') + (idx // 6))}{(idx % 6) + 1}"
        if w["master_mix_ul"] > 0:
            step_num += 1
            ot_writer.writerow((
                step_num,
                "opentrons_24_tuberack_eppendorf_1.5ml_safelock_snapcap",
                spreadsheet_cell(body.master_mix_source_slot),
                assay_source_well[w["assay_name"]],
                dest_labware,
                spreadsheet_cell(body.dest_plate_slot),
                w["well_id"],
                w["master_mix_ul"],
                spreadsheet_cell(f"MasterMix_{w['assay_name']}"),
                0.0,
                spreadsheet_cell(f"Dispense master mix ({w['assay_name']})"),
            ))
    for w in assigned:
        if w["template_ul"] > 0:
            step_num += 1
            mix_ul = round(min(w["total_ul"] * 0.6, 15.0), 1)
            ot_writer.writerow((
                step_num,
                "nest_96_wellplate_200ul_flat",
                spreadsheet_cell(body.template_source_slot),
                spreadsheet_cell(w["source_well"]),
                dest_labware,
                spreadsheet_cell(body.dest_plate_slot),
                w["well_id"],
                w["template_ul"],
                spreadsheet_cell(w["sample_name"]),
                mix_ul,
                spreadsheet_cell(w["notes"] or f"{w['role']} transfer"),
            ))

    # 3. Vector SVG plate map + printable thermocycler card
    plate_svg = _render_plate_svg(body.title, body.plate_format, assigned)
    card = _build_thermocycler_card(body, len(assigned))

    return {
        "method": "wetlab_plate_layout_v1",
        "title": body.title,
        "plate_format": body.plate_format,
        "rows": max_rows,
        "cols": max_cols,
        "capacity": capacity,
        "used_well_count": len(assigned),
        "wells": assigned,
        "plate_csv": plate_buf.getvalue(),
        "plate_svg": plate_svg,
        "opentrons_csv": ot_buf.getvalue(),
        "opentrons_transfer_count": step_num,
        "thermocycler_card": card,
        "warnings": ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"],
        "validation": "untested",
    }


@router.post("/tools/wetlab/plate-layout")
def tool_wetlab_plate_layout(body: PlateLayoutInput):
    return generate_plate_layout(body)


# ---------------------------------------------------------------------------
# Daily Lab Bench Toolkit (Milestone M8)
# 1. Solution Prep (m = C*V*MW) & C1V1 / Serial Dilution
# 2. NanoDrop Nucleic Acid / Protein Quant, Purity & Copy Number
# 3. Bacterial OD600 Dilution & Transformation Efficiency (CFU/ug)
# 4. Centrifuge RPM <-> RCF (g) Converter
# 5. Standard Buffer Recipes & Volume Scaling (TAE, TBE, PBS, LB, Tris-HCl, EDTA...)
# ---------------------------------------------------------------------------

_CONC_TO_MOLAR: dict[str, float] = {
    "M": 1.0,
    "mM": 1e-3,
    "uM": 1e-6,
    "nM": 1e-9,
}
_VOL_TO_LITERS: dict[str, float] = {
    "L": 1.0,
    "mL": 1e-3,
    "uL": 1e-6,
}

ConcUnit = Literal["M", "mM", "uM", "nM"]
VolUnit = Literal["L", "mL", "uL"]


class SolutionCalcInput(StrictModel):
    mode: Literal["mass_prep", "c1v1", "serial_dilution"] = "mass_prep"
    # mass_prep: m = C * V * MW
    molecular_weight_g_mol: float | None = Field(default=None, gt=0.0, le=1e8)
    target_conc: float | None = Field(default=None, gt=0.0, le=1e9)
    target_conc_unit: ConcUnit = "mM"
    target_volume: float | None = Field(default=None, gt=0.0, le=1e6)
    target_volume_unit: VolUnit = "mL"
    # c1v1: C1 * V1 = C2 * V2
    stock_conc: float | None = Field(default=None, gt=0.0, le=1e9)
    stock_conc_unit: ConcUnit = "M"
    # serial_dilution
    start_conc: float | None = Field(default=None, gt=0.0, le=1e12)
    start_conc_unit: str = Field(default="ng/uL", min_length=1, max_length=24)
    dilution_factor: float = Field(default=10.0, gt=1.0, le=1000.0)
    steps: int = Field(default=6, ge=2, le=24)
    final_volume_ul: float = Field(default=100.0, gt=0.0, le=1e6)


def calculate_solution(body: SolutionCalcInput) -> dict[str, Any]:
    if body.mode == "mass_prep":
        if body.molecular_weight_g_mol is None or body.target_conc is None or body.target_volume is None:
            raise ApiError(422, "MISSING_PARAMETERS", "mass_prep requires molecular_weight_g_mol, target_conc, and target_volume.")
        c_m = body.target_conc * _CONC_TO_MOLAR[body.target_conc_unit]
        v_l = body.target_volume * _VOL_TO_LITERS[body.target_volume_unit]
        moles = c_m * v_l
        mass_g = moles * body.molecular_weight_g_mol
        return {
            "method": "wetlab_solution_mass_prep_v1",
            "mode": "mass_prep",
            "validation": "untested",
            "formula": "m = C * V * MW",
            "molecular_weight_g_mol": body.molecular_weight_g_mol,
            "target_conc": body.target_conc,
            "target_conc_unit": body.target_conc_unit,
            "target_volume": body.target_volume,
            "target_volume_unit": body.target_volume_unit,
            "moles": round(moles, 12),
            "mass_g": round(mass_g, 6),
            "mass_mg": round(mass_g * 1e3, 4),
            "mass_ug": round(mass_g * 1e6, 3),
            "instruction": (
                f"Weigh {mass_g * 1e3:.3f} mg ({mass_g:.5f} g) solute, dissolve in ~80% solvent, "
                f"adjust pH if needed, and bring to {body.target_volume:g} {body.target_volume_unit}."
            ),
        }

    if body.mode == "c1v1":
        if body.stock_conc is None or body.target_conc is None or body.target_volume is None:
            raise ApiError(422, "MISSING_PARAMETERS", "c1v1 requires stock_conc, target_conc, and target_volume.")
        c1_m = body.stock_conc * _CONC_TO_MOLAR[body.stock_conc_unit]
        c2_m = body.target_conc * _CONC_TO_MOLAR[body.target_conc_unit]
        if c2_m > c1_m:
            raise ApiError(422, "TARGET_EXCEEDS_STOCK", "Target concentration C2 cannot exceed stock concentration C1.")
        v2_ul = body.target_volume * _VOL_TO_LITERS[body.target_volume_unit] * 1e6
        v1_ul = v2_ul * (c2_m / c1_m)
        diluent_ul = v2_ul - v1_ul
        return {
            "method": "wetlab_solution_c1v1_v1",
            "mode": "c1v1",
            "validation": "untested",
            "formula": "C1 * V1 = C2 * V2",
            "dilution_factor": round(c1_m / c2_m, 4),
            "stock_volume_ul": round(v1_ul, 4),
            "stock_volume_ml": round(v1_ul / 1000.0, 6),
            "diluent_volume_ul": round(diluent_ul, 4),
            "diluent_volume_ml": round(diluent_ul / 1000.0, 6),
            "final_volume_ul": round(v2_ul, 4),
        }

    # serial_dilution
    if body.start_conc is None:
        raise ApiError(422, "MISSING_PARAMETERS", "serial_dilution requires start_conc.")
    f = body.dilution_factor
    # Standard serial dilution leaving exact `final_volume_ul` remaining in every intermediate tube:
    # Prepare `prep_vol = final_volume_ul * f / (f - 1)` in each tube by mixing
    # `diluent = final_volume_ul` and transferring `transfer = final_volume_ul / (f - 1)` from previous tube!
    transfer_ul = body.final_volume_ul / (f - 1.0)
    diluent_ul = body.final_volume_ul
    rows = []
    for step_idx in range(1, body.steps + 1):
        conc = body.start_conc / (f ** (step_idx - 1))
        rows.append({
            "step": step_idx,
            "tube": f"Tube_{step_idx}",
            "concentration": round(conc, 8),
            "unit": body.start_conc_unit,
            "fold_from_start": round(f ** (step_idx - 1), 4),
            "transfer_from_prev_ul": 0.0 if step_idx == 1 else round(transfer_ul, 3),
            "diluent_ul": 0.0 if step_idx == 1 else round(diluent_ul, 3),
            "remaining_volume_ul": round(body.final_volume_ul, 3) if step_idx < body.steps else round(diluent_ul + transfer_ul, 3),
        })
    return {
        "method": "wetlab_serial_dilution_v1",
        "mode": "serial_dilution",
        "validation": "untested",
        "start_conc": body.start_conc,
        "unit": body.start_conc_unit,
        "dilution_factor": f,
        "steps": body.steps,
        "transfer_volume_ul": round(transfer_ul, 3),
        "diluent_per_tube_ul": round(diluent_ul, 3),
        "tube1_initial_volume_ul": round(body.final_volume_ul + transfer_ul, 3),
        "series": rows,
    }


class NanoDropInput(StrictModel):
    analyte: Literal["dsDNA", "ssDNA", "RNA", "ssOligo", "protein_a280"] = "dsDNA"
    a260: float | None = Field(default=None, ge=0.0, le=500.0)
    a280: float | None = Field(default=None, ge=0.0, le=500.0)
    a230: float | None = Field(default=None, ge=0.0, le=500.0)
    concentration_ng_ul: float | None = Field(default=None, ge=0.0, le=1e7)
    path_length_mm: float = Field(default=10.0, gt=0.0, le=100.0)
    dilution_factor: float = Field(default=1.0, gt=0.0, le=10_000.0)
    length_bp: int | None = Field(default=None, ge=5, le=10_000_000)
    protein_extinction_m: float | None = Field(default=None, gt=0.0, le=1e8)
    protein_mw_kda: float | None = Field(default=None, gt=0.0, le=1e5)


_NA_FACTORS: dict[str, float] = {"dsDNA": 50.0, "ssDNA": 33.0, "RNA": 40.0, "ssOligo": 33.0}
_AVOGADRO = 6.02214076e23


def calculate_nanodrop(body: NanoDropInput) -> dict[str, Any]:
    path_scale = 10.0 / body.path_length_mm
    warnings: list[str] = []

    if body.analyte == "protein_a280":
        if body.a280 is None and body.concentration_ng_ul is None:
            raise ApiError(422, "MISSING_MEASUREMENT", "Provide a280 or concentration_ng_ul for protein_a280.")
        if body.concentration_ng_ul is not None:
            conc_mg_ml = body.concentration_ng_ul / 1000.0
        else:
            assert body.a280 is not None
            a280_10mm = body.a280 * path_scale
            if body.protein_extinction_m and body.protein_mw_kda:
                conc_m = (a280_10mm / body.protein_extinction_m) * body.dilution_factor
                conc_mg_ml = conc_m * (body.protein_mw_kda * 1000.0)
            else:
                conc_mg_ml = a280_10mm * body.dilution_factor  # 1 A280 ~= 1 mg/mL (E1% = 10)
        molarity_um: float | None = None
        if body.protein_mw_kda:
            molarity_um = round((conc_mg_ml / body.protein_mw_kda) * 1000.0, 3)
        a260_280 = round(body.a260 / body.a280, 3) if (body.a260 is not None and body.a280 and body.a280 > 0) else None
        if a260_280 is not None and a260_280 > 0.7:
            warnings.append("ELEVATED_A260_A280_POSSIBLE_NUCLEIC_ACID_CONTAMINATION")
        return {
            "method": "wetlab_nanodrop_v1",
            "analyte": body.analyte,
            "validation": "untested",
            "concentration_mg_ml": round(conc_mg_ml, 4),
            "concentration_ng_ul": round(conc_mg_ml * 1000.0, 2),
            "molarity_um": molarity_um,
            "a260_a280": a260_280,
            "purity_status": "warn" if warnings else "ok",
            "warnings": warnings,
        }

    # Nucleic acids (dsDNA / ssDNA / RNA / ssOligo)
    if body.concentration_ng_ul is not None:
        conc_ng_ul = body.concentration_ng_ul
    elif body.a260 is not None:
        conc_ng_ul = body.a260 * path_scale * _NA_FACTORS[body.analyte] * body.dilution_factor
    else:
        raise ApiError(422, "MISSING_MEASUREMENT", "Provide a260 or concentration_ng_ul.")

    a260_280 = round(body.a260 / body.a280, 3) if (body.a260 is not None and body.a280 and body.a280 > 0) else None
    a260_230 = round(body.a260 / body.a230, 3) if (body.a260 is not None and body.a230 and body.a230 > 0) else None

    if a260_280 is not None:
        if body.analyte == "RNA":
            if a260_280 < 1.85:
                warnings.append("LOW_A260_A280_POSSIBLE_PROTEIN_OR_PHENOL_CONTAMINATION")
        else:
            if a260_280 < 1.70:
                warnings.append("LOW_A260_A280_POSSIBLE_PROTEIN_OR_PHENOL_CONTAMINATION")
            elif a260_280 > 2.05:
                warnings.append("HIGH_A260_A280_POSSIBLE_RNA_CARRYOVER")
    if a260_230 is not None and a260_230 < 1.80:
        warnings.append("LOW_A260_A230_POSSIBLE_SALT_GUANIDINE_OR_EDTA_CARRYOVER")

    mw_g_mol: float | None = None
    molarity_nm: float | None = None
    copies_per_ul: float | None = None
    if body.length_bp is not None:
        if body.analyte == "dsDNA":
            mw_g_mol = body.length_bp * 617.96 + 36.04
        elif body.analyte == "RNA":
            mw_g_mol = body.length_bp * 321.47 + 18.02
        else:
            mw_g_mol = body.length_bp * 308.97 + 18.02
        molarity_nm = round((conc_ng_ul * 1e6) / mw_g_mol, 4)
        copies_per_ul = float(f"{((conc_ng_ul * 1e-9) / mw_g_mol) * _AVOGADRO:.6e}")

    return {
        "method": "wetlab_nanodrop_v1",
        "analyte": body.analyte,
        "validation": "untested",
        "concentration_ng_ul": round(conc_ng_ul, 3),
        "concentration_ug_ml": round(conc_ng_ul, 3),
        "a260_a280": a260_280,
        "a260_a230": a260_230,
        "purity_status": "warn" if warnings else "ok",
        "length_bp": body.length_bp,
        "molecular_weight_g_mol": round(mw_g_mol, 2) if mw_g_mol is not None else None,
        "molarity_nm": molarity_nm,
        "copies_per_ul": copies_per_ul,
        "warnings": warnings,
    }


class CultureCalcInput(StrictModel):
    mode: Literal["od600_dilution", "transformation_efficiency"] = "od600_dilution"
    # OD600 dilution
    current_od: float | None = Field(default=None, gt=0.0, le=50.0)
    target_od: float | None = Field(default=None, gt=0.0, le=50.0)
    final_volume_ml: float | None = Field(default=None, gt=0.0, le=100_000.0)
    cells_per_ml_at_od1: float = Field(default=8.0e8, gt=1e5, le=1e12)
    # Transformation efficiency (CFU / ug DNA)
    colonies_counted: int | None = Field(default=None, ge=0, le=1_000_000)
    dna_ng: float | None = Field(default=None, gt=0.0, le=1e6)
    recovery_volume_ul: float | None = Field(default=1000.0, gt=0.0, le=1e6)
    plated_volume_ul: float | None = Field(default=100.0, gt=0.0, le=1e6)
    dilution_factor: float = Field(default=1.0, ge=1.0, le=1e9)


def calculate_culture(body: CultureCalcInput) -> dict[str, Any]:
    if body.mode == "od600_dilution":
        if body.current_od is None or body.target_od is None or body.final_volume_ml is None:
            raise ApiError(422, "MISSING_PARAMETERS", "od600_dilution requires current_od, target_od, and final_volume_ml.")
        if body.target_od > body.current_od:
            raise ApiError(422, "TARGET_OD_EXCEEDS_CURRENT", "target_od cannot exceed current_od (concentrate cells by centrifugation instead).")
        culture_ml = body.final_volume_ml * (body.target_od / body.current_od)
        media_ml = body.final_volume_ml - culture_ml
        est_cells_per_ml = body.target_od * body.cells_per_ml_at_od1
        return {
            "method": "wetlab_od600_dilution_v1",
            "mode": "od600_dilution",
            "validation": "untested",
            "current_od": body.current_od,
            "target_od": body.target_od,
            "final_volume_ml": body.final_volume_ml,
            "culture_volume_ml": round(culture_ml, 4),
            "culture_volume_ul": round(culture_ml * 1000.0, 2),
            "fresh_media_ml": round(media_ml, 4),
            "estimated_cells_per_ml": float(f"{est_cells_per_ml:.4e}"),
            "estimated_total_cells": float(f"{est_cells_per_ml * body.final_volume_ml:.4e}"),
        }

    # transformation_efficiency
    if body.colonies_counted is None or body.dna_ng is None or body.recovery_volume_ul is None or body.plated_volume_ul is None:
        raise ApiError(422, "MISSING_PARAMETERS", "transformation_efficiency requires colonies_counted, dna_ng, recovery_volume_ul, and plated_volume_ul.")
    if body.plated_volume_ul > body.recovery_volume_ul:
        raise ApiError(422, "INVALID_PLATED_VOLUME", "plated_volume_ul cannot exceed recovery_volume_ul.")
    fraction_plated = (body.plated_volume_ul / body.recovery_volume_ul) / body.dilution_factor
    dna_plated_ug = (body.dna_ng / 1000.0) * fraction_plated
    eff_cfu_per_ug = body.colonies_counted / dna_plated_ug
    if eff_cfu_per_ug >= 1e9:
        tier = "ultra_high_electrocompetent"
    elif eff_cfu_per_ug >= 1e8:
        tier = "high_competent"
    elif eff_cfu_per_ug >= 1e6:
        tier = "standard_competent"
    else:
        tier = "low_efficiency"
    return {
        "method": "wetlab_transformation_efficiency_v1",
        "mode": "transformation_efficiency",
        "validation": "untested",
        "formula": "CFU/ug = colonies / ((dna_ng / 1000) * (plated_ul / recovery_ul) / dilution_factor)",
        "colonies_counted": body.colonies_counted,
        "dna_total_ng": body.dna_ng,
        "dna_plated_ug": float(f"{dna_plated_ug:.6e}"),
        "fraction_plated": round(fraction_plated, 6),
        "efficiency_cfu_per_ug": float(f"{eff_cfu_per_ug:.4e}"),
        "log10_efficiency": round(math.log10(eff_cfu_per_ug), 3) if eff_cfu_per_ug > 0 else None,
        "competence_tier": tier,
    }


class CentrifugeInput(StrictModel):
    radius_cm: float = Field(default=8.4, gt=0.5, le=100.0, description="Rotor radius in cm (e.g. 8.4 cm standard microcentrifuge).")
    rpm: float | None = Field(default=None, gt=0.0, le=200_000.0)
    rcf_g: float | None = Field(default=None, gt=0.0, le=1_500_000.0)

    @model_validator(mode="after")
    def exactly_one_speed(self):
        if (self.rpm is None) == (self.rcf_g is None):
            raise ValueError("Provide exactly one of rpm or rcf_g")
        return self


def calculate_centrifuge(body: CentrifugeInput) -> dict[str, Any]:
    k = 1.118e-5
    if body.rpm is not None:
        rcf = k * body.radius_cm * (body.rpm ** 2)
        rpm = body.rpm
        direction = "rpm_to_rcf"
    else:
        assert body.rcf_g is not None
        rcf = body.rcf_g
        rpm = math.sqrt(rcf / (k * body.radius_cm))
        direction = "rcf_to_rpm"
    return {
        "method": "wetlab_centrifuge_v1",
        "direction": direction,
        "validation": "untested",
        "formula": "RCF = 1.118e-5 * r_cm * RPM^2",
        "radius_cm": body.radius_cm,
        "rpm": round(rpm, 1),
        "rcf_g": round(rcf, 1),
        "common_rotors_cm": {
            "microcentrifuge_24x1_5ml": 8.4,
            "swinging_bucket_50ml": 16.0,
            "microplate_rotor": 12.5,
        },
    }


STANDARD_BUFFERS: dict[str, dict[str, Any]] = {
    "50x_tae": {
        "id": "50x_tae",
        "name": "50X TAE Buffer",
        "category": "electrophoresis",
        "base_volume_ml": 1000.0,
        "target_ph": 8.3,
        "components": [
            {"reagent": "Tris base", "amount": 242.0, "unit": "g"},
            {"reagent": "Glacial acetic acid", "amount": 57.1, "unit": "mL"},
            {"reagent": "0.5 M EDTA (pH 8.0)", "amount": 100.0, "unit": "mL"},
        ],
        "notes": "Bring to final volume with ddH2O. Dilute 1:50 with ddH2O for 1X TAE working buffer.",
    },
    "1x_tae": {
        "id": "1x_tae",
        "name": "1X TAE Working Buffer (from 50X)",
        "category": "electrophoresis",
        "base_volume_ml": 1000.0,
        "target_ph": 8.3,
        "components": [
            {"reagent": "50X TAE stock", "amount": 20.0, "unit": "mL"},
            {"reagent": "ddH2O", "amount": 980.0, "unit": "mL"},
        ],
        "notes": "40 mM Tris-acetate, 1 mM EDTA. Ideal for preparative agarose gels & gel extraction.",
    },
    "10x_tbe": {
        "id": "10x_tbe",
        "name": "10X TBE Buffer",
        "category": "electrophoresis",
        "base_volume_ml": 1000.0,
        "target_ph": 8.3,
        "components": [
            {"reagent": "Tris base", "amount": 108.0, "unit": "g"},
            {"reagent": "Boric acid", "amount": 55.0, "unit": "g"},
            {"reagent": "0.5 M EDTA (pH 8.0)", "amount": 40.0, "unit": "mL"},
        ],
        "notes": "Bring to volume with ddH2O. Filter through 0.45 µm to prevent borate precipitation.",
    },
    "1x_tbe": {
        "id": "1x_tbe",
        "name": "1X TBE Working Buffer (from 10X)",
        "category": "electrophoresis",
        "base_volume_ml": 1000.0,
        "target_ph": 8.3,
        "components": [
            {"reagent": "10X TBE stock", "amount": 100.0, "unit": "mL"},
            {"reagent": "ddH2O", "amount": 900.0, "unit": "mL"},
        ],
        "notes": "89 mM Tris-borate, 2 mM EDTA. High resolution for <1 kb PCR fragments & PAGE.",
    },
    "10x_pbs": {
        "id": "10x_pbs",
        "name": "10X PBS (pH 7.4)",
        "category": "wash_cell",
        "base_volume_ml": 1000.0,
        "target_ph": 7.4,
        "components": [
            {"reagent": "NaCl", "amount": 80.0, "unit": "g"},
            {"reagent": "KCl", "amount": 2.0, "unit": "g"},
            {"reagent": "Na2HPO4 (anhydrous)", "amount": 14.4, "unit": "g"},
            {"reagent": "KH2PO4", "amount": 2.4, "unit": "g"},
        ],
        "notes": "Dissolve in ~800 mL ddH2O, adjust pH to 7.4 with HCl, bring to volume, autoclave.",
    },
    "1x_pbs": {
        "id": "1x_pbs",
        "name": "1X PBS (pH 7.4)",
        "category": "wash_cell",
        "base_volume_ml": 1000.0,
        "target_ph": 7.4,
        "components": [
            {"reagent": "NaCl", "amount": 8.0, "unit": "g"},
            {"reagent": "KCl", "amount": 0.2, "unit": "g"},
            {"reagent": "Na2HPO4 (anhydrous)", "amount": 1.44, "unit": "g"},
            {"reagent": "KH2PO4", "amount": 0.24, "unit": "g"},
        ],
        "notes": "137 mM NaCl, 2.7 mM KCl, 10 mM Na2HPO4, 1.8 mM KH2PO4. Adjust pH to 7.4, autoclave or 0.22 µm filter.",
    },
    "lb_broth": {
        "id": "lb_broth",
        "name": "LB Broth (Miller)",
        "category": "culture_media",
        "base_volume_ml": 1000.0,
        "target_ph": 7.0,
        "components": [
            {"reagent": "Tryptone", "amount": 10.0, "unit": "g"},
            {"reagent": "Yeast extract", "amount": 5.0, "unit": "g"},
            {"reagent": "NaCl", "amount": 10.0, "unit": "g"},
        ],
        "notes": "Adjust pH to 7.0 if required, bring to volume with ddH2O, autoclave at 121 °C for 20 min.",
    },
    "lb_agar": {
        "id": "lb_agar",
        "name": "LB Agar Plates (Miller)",
        "category": "culture_media",
        "base_volume_ml": 1000.0,
        "target_ph": 7.0,
        "components": [
            {"reagent": "Tryptone", "amount": 10.0, "unit": "g"},
            {"reagent": "Yeast extract", "amount": 5.0, "unit": "g"},
            {"reagent": "NaCl", "amount": 10.0, "unit": "g"},
            {"reagent": "Bacto Agar", "amount": 15.0, "unit": "g"},
        ],
        "notes": "Autoclave 20 min at 121 °C, cool to ~55 °C before adding antibiotics and pouring (~25 mL/plate).",
    },
    "tris_hcl_1m": {
        "id": "tris_hcl_1m",
        "name": "1 M Tris-HCl Stock (pH 7.5 / 8.0)",
        "category": "stock_buffer",
        "base_volume_ml": 1000.0,
        "target_ph": 8.0,
        "components": [
            {"reagent": "Tris base (MW 121.14 g/mol)", "amount": 121.14, "unit": "g"},
        ],
        "notes": "Dissolve in ~700 mL ddH2O, titrate with concentrated HCl (~42 mL for pH 8.0, ~65 mL for pH 7.5), cool to RT, re-check pH, top up to final volume.",
    },
    "edta_0_5m_ph8": {
        "id": "edta_0_5m_ph8",
        "name": "0.5 M EDTA Stock (pH 8.0)",
        "category": "stock_buffer",
        "base_volume_ml": 1000.0,
        "target_ph": 8.0,
        "components": [
            {"reagent": "Na2EDTA·2H2O (MW 372.24 g/mol)", "amount": 186.12, "unit": "g"},
            {"reagent": "NaOH pellets (approx. to reach pH 8.0)", "amount": 20.0, "unit": "g"},
        ],
        "notes": "EDTA will NOT dissolve until pH approaches 8.0; add NaOH gradually while stirring, then bring to final volume and autoclave.",
    },
    "te_buffer_1x": {
        "id": "te_buffer_1x",
        "name": "1X TE Buffer (10 mM Tris, 1 mM EDTA, pH 8.0)",
        "category": "stock_buffer",
        "base_volume_ml": 1000.0,
        "target_ph": 8.0,
        "components": [
            {"reagent": "1 M Tris-HCl (pH 8.0)", "amount": 10.0, "unit": "mL"},
            {"reagent": "0.5 M EDTA (pH 8.0)", "amount": 2.0, "unit": "mL"},
            {"reagent": "ddH2O", "amount": 988.0, "unit": "mL"},
        ],
        "notes": "Standard DNA storage buffer; autoclave or 0.22 µm sterile-filter.",
    },
    "soc_medium": {
        "id": "soc_medium",
        "name": "SOC Recovery Medium",
        "category": "culture_media",
        "base_volume_ml": 1000.0,
        "target_ph": 7.0,
        "components": [
            {"reagent": "Tryptone", "amount": 20.0, "unit": "g"},
            {"reagent": "Yeast extract", "amount": 5.0, "unit": "g"},
            {"reagent": "NaCl", "amount": 0.584, "unit": "g"},
            {"reagent": "KCl", "amount": 0.186, "unit": "g"},
            {"reagent": "1 M MgCl2 (sterile, add after autoclave)", "amount": 10.0, "unit": "mL"},
            {"reagent": "1 M MgSO4 (sterile, add after autoclave)", "amount": 10.0, "unit": "mL"},
            {"reagent": "1 M Glucose (0.22 µm filtered, add after autoclave)", "amount": 20.0, "unit": "mL"},
        ],
        "notes": "Autoclave SOB base, cool to RT, then aseptically add sterile Mg2+ and glucose stocks.",
    },
}


class BufferScaleInput(StrictModel):
    buffer_id: str = Field(min_length=1, max_length=64)
    target_volume_ml: float = Field(default=500.0, gt=0.0, le=100_000.0)


def list_standard_buffers() -> dict[str, Any]:
    return {
        "buffer_count": len(STANDARD_BUFFERS),
        "items": list(STANDARD_BUFFERS.values()),
    }


def scale_standard_buffer(body: BufferScaleInput) -> dict[str, Any]:
    recipe = STANDARD_BUFFERS.get(body.buffer_id)
    if recipe is None:
        raise ApiError(404, "BUFFER_NOT_FOUND", f"Unknown standard buffer recipe '{body.buffer_id}'.")
    scale = body.target_volume_ml / float(recipe["base_volume_ml"])
    scaled_components = []
    for comp in recipe["components"]:
        amt = float(comp["amount"]) * scale
        unit = str(comp["unit"])
        display_amt = round(amt, 4)
        display_unit = unit
        if unit == "g" and amt < 0.1:
            display_amt = round(amt * 1000.0, 2)
            display_unit = "mg"
        elif unit == "mL" and amt < 0.5:
            display_amt = round(amt * 1000.0, 2)
            display_unit = "uL"
        scaled_components.append({
            "reagent": comp["reagent"],
            "amount": round(amt, 4),
            "unit": unit,
            "display_amount": display_amt,
            "display_unit": display_unit,
        })
    return {
        "method": "wetlab_buffer_recipe_v1",
        "validation": "untested",
        "buffer_id": recipe["id"],
        "name": recipe["name"],
        "category": recipe["category"],
        "target_volume_ml": body.target_volume_ml,
        "scale_factor": round(scale, 6),
        "target_ph": recipe["target_ph"],
        "components": scaled_components,
        "notes": recipe["notes"],
    }


@router.post("/tools/wetlab/solution")
def tool_wetlab_solution(body: SolutionCalcInput):
    return calculate_solution(body)


@router.post("/tools/wetlab/nanodrop")
def tool_wetlab_nanodrop(body: NanoDropInput):
    return calculate_nanodrop(body)


@router.post("/tools/wetlab/culture")
def tool_wetlab_culture(body: CultureCalcInput):
    return calculate_culture(body)


@router.post("/tools/wetlab/centrifuge")
def tool_wetlab_centrifuge(body: CentrifugeInput):
    return calculate_centrifuge(body)


@router.get("/tools/wetlab/buffers")
def tool_wetlab_buffers():
    return list_standard_buffers()


@router.post("/tools/wetlab/buffers/scale")
def tool_wetlab_buffer_scale(body: BufferScaleInput):
    return scale_standard_buffer(body)
