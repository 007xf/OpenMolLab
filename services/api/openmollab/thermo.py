"""Pure Layer-1 oligonucleotide thermodynamics, full-chain DNA MFE folding, polymerase Tm, and amplicon melt.

Every ``primer3`` Python binding and native library introspection in OpenMolLab is encapsulated here
so no caller can bypass the >60 bp-safe wrappers or depend directly on ``primer3`` internals.

New in 0.10.0:
- Full-chain SantaLucia (2004) Zuker DNA minimum free energy (MFE) folding & full-chain duplex DP
  for oligonucleotides >60 bp (up to 250 bp), with optional local ViennaRNA Python binding detection
  and sliding-window compatibility comparison.
- Polymerase buffer-specific apparent Tm and PCR annealing kinetics models (NEB Q5, Phusion HF/GC,
  Taq/OneTaq, KAPA HiFi, PrimeSTAR GXL, plus DMSO & betaine additive corrections).
- Template secondary structure window scanner for pre-design hairpin avoidance.
"""
from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import Field

from .bio import (
    LongOligo,
    StrictModel,
    is_gt_wobble,
    load_native_bio_kernels,
    reverse_complement,
)

R_KCAL = 1.98720425864083e-3  # kcal / (mol * K)
R_CAL = 1.98720425864083      # cal / (mol * K)
INF_ENERGY = 1e9

PolymeraseProfile = Literal[
    "standard",
    "neb_q5",
    "phusion_hf",
    "phusion_gc",
    "taq",
    "kapa_hifi",
    "primestar_gxl",
]

# SantaLucia & Hicks (2004) unified DNA nearest-neighbor parameters (kcal/mol, cal/(mol*K)) at 1 M Na+.
_SL04_NN: dict[str, tuple[float, float]] = {
    "AA": (-7.6, -21.3), "TT": (-7.6, -21.3),
    "AT": (-7.2, -20.4), "TA": (-7.2, -21.3),
    "CA": (-8.5, -22.7), "TG": (-8.5, -22.7),
    "GT": (-8.4, -22.4), "AC": (-8.4, -22.4),
    "CT": (-7.8, -21.0), "AG": (-7.8, -21.0),
    "GA": (-8.2, -22.2), "TC": (-8.2, -22.2),
    "CG": (-10.6, -27.2), "GC": (-9.8, -24.4),
    "GG": (-8.0, -19.9), "CC": (-8.0, -19.9),
}
# SantaLucia (2004) initiation & terminal A-T penalty.
_SL04_INIT = (0.2, -5.7)
_SL04_AT_TERM = (2.2, 6.9)
_SL04_SYM = (0.0, -1.4)

# Breslauer et al. (1986) DNA nearest-neighbor parameters used by Phusion / legacy Finnzymes Tm models.
_BRESLAUER_NN: dict[str, tuple[float, float]] = {
    "AA": (-9.1, -24.0), "TT": (-9.1, -24.0),
    "AT": (-8.6, -23.9), "TA": (-6.0, -16.9),
    "CA": (-5.8, -12.9), "TG": (-5.8, -12.9),
    "GT": (-6.5, -17.3), "AC": (-6.5, -17.3),
    "CT": (-7.8, -20.8), "AG": (-7.8, -20.8),
    "GA": (-5.6, -13.5), "TC": (-5.6, -13.5),
    "CG": (-11.9, -27.8), "GC": (-11.1, -26.7),
    "GG": (-11.0, -26.6), "CC": (-11.0, -26.6),
}

# SantaLucia (2004) / Primer3 loops.ds entropies (cal/(mol*K), dH = 0) for hairpin, bulge, internal loops (1..30 nt).
# Format: size -> (internal_ds, bulge_ds, hairpin_ds).
_LOOP_DS: dict[int, tuple[float, float, float]] = {
    1: (-1.0, -12.89, -1.0),
    2: (-1.0, -9.35, -1.0),
    3: (-10.31, -9.99, -11.28),
    4: (-11.60, -10.31, -11.28),
    5: (-12.89, -10.64, -10.64),
    6: (-14.18, -11.28, -12.89),
    7: (-14.83, -11.92, -13.54),
    8: (-15.47, -12.57, -13.86),
    9: (-15.79, -13.21, -14.50),
    10: (-15.79, -13.86, -14.83),
    11: (-16.26, -14.32, -15.29),
    12: (-16.76, -14.50, -16.12),
    13: (-17.15, -14.89, -16.50),
    14: (-17.41, -15.47, -16.44),
    15: (-17.74, -15.81, -16.77),
    16: (-18.05, -16.12, -17.08),
    17: (-18.34, -16.41, -17.38),
    18: (-18.70, -16.76, -17.73),
    19: (-18.96, -17.02, -17.99),
    20: (-19.02, -17.08, -18.37),
    21: (-19.25, -17.32, -18.61),
    22: (-19.48, -17.55, -18.84),
    23: (-19.70, -17.76, -19.05),
    24: (-19.90, -17.97, -19.26),
    25: (-20.31, -18.05, -19.66),
    26: (-20.50, -18.24, -19.85),
    27: (-20.68, -18.42, -20.04),
    28: (-20.86, -18.60, -20.21),
    29: (-21.03, -18.77, -20.38),
    30: (-21.28, -19.02, -20.31),
}

# Canonical Watson-Crick + G:T wobble base pairs for DNA secondary structure folding.
_WC_PAIRS = {("A", "T"), ("T", "A"), ("C", "G"), ("G", "C")}
_WOBBLE_PAIRS = {("G", "T"), ("T", "G")}
_ALL_PAIRS = _WC_PAIRS | _WOBBLE_PAIRS

# Stabilizing DNA triloops and tetraloops (SantaLucia 2004, bonus dH kcal/mol, dS cal/(mol*K)).
_TETRALOOP_BONUS: dict[str, tuple[float, float]] = {
    "CGAAAG": (-3.5, -8.5), "CGGAAG": (-3.0, -7.2), "CGTGAG": (-2.5, -6.0),
    "GGAAAC": (-3.0, -7.5), "GGGAAC": (-2.8, -7.0), "CGAGAG": (-2.2, -5.5),
    "AGAAAG": (-2.0, -5.0), "TGAAAG": (-1.8, -4.5), "CGCGCG": (-2.0, -5.0),
}
_TRILOOP_BONUS: dict[str, tuple[float, float]] = {
    "CGAAG": (-2.0, -5.0), "GGAAC": (-1.5, -4.0), "CGATG": (-1.2, -3.5),
}

POLYMERASE_PROFILES: dict[str, dict] = {
    "standard": {
        "display_name": "Standard PCR (SantaLucia 2004 + Owczarzy 2008)",
        "tm_model": "santalucia_2004_owczarzy_2008",
        "nn_model": "primer3_santalucia_2004",
        "default_monovalent_mm": 50.0,
        "default_divalent_mm": 1.5,
        "default_dntp_mm": 0.6,
        "default_oligo_nm": 50.0,
        "empirical_shift_c": 0.0,
        "anneal_rule": "min_tm_minus_3",
        "denature_c": 95.0,
        "extension_c": 72.0,
        "extension_s_per_kb": 60.0,
        "notes": "Primer3 default SantaLucia (2004) nearest-neighbor with Owczarzy (2008) salt correction.",
    },
    "neb_q5": {
        "display_name": "NEB Q5 High-Fidelity (Q5 Buffer / 2X Master Mix)",
        "tm_model": "neb_q5_santalucia_owczarzy_empirical_v1",
        "nn_model": "santalucia_2004_owczarzy_2004_q5_buffer",
        "effective_monovalent_mm": 225.0,
        "default_divalent_mm": 2.0,
        "default_dntp_mm": 0.8,
        "default_oligo_nm": 500.0,
        "empirical_shift_c": 2.1,
        "anneal_rule": "min_tm_plus_3_cap_72",
        "denature_c": 98.0,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "notes": (
            "NEB Q5 reaction buffer elevates apparent primer Tm relative to standard 50 mM Taq buffers "
            "(SantaLucia NN + high-ionic Owczarzy curve + NEB Q5 empirical calibration; Ta = min(Tm) + 3 °C, max 72 °C)."
        ),
    },
    "phusion_hf": {
        "display_name": "Phusion High-Fidelity (HF Buffer)",
        "tm_model": "phusion_hf_breslauer_schildkraut_v1",
        "nn_model": "breslauer_1986_schildkraut_1965",
        "effective_monovalent_mm": 150.0,
        "default_divalent_mm": 1.5,
        "default_dntp_mm": 0.8,
        "default_oligo_nm": 500.0,
        "empirical_shift_c": 0.0,
        "anneal_rule": "phusion_plus_3_gt20_cap_72",
        "denature_c": 98.0,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "notes": (
            "Phusion HF uses Breslauer (1986) nearest-neighbor + Schildkraut (1965) salt correction (150 mM eq.); "
            "recommended Ta = lower Tm + 3 °C for primers >20 nt (cap 72 °C)."
        ),
    },
    "phusion_gc": {
        "display_name": "Phusion High-Fidelity (GC Buffer)",
        "tm_model": "phusion_gc_breslauer_schildkraut_v1",
        "nn_model": "breslauer_1986_schildkraut_1965_gc_buffer",
        "effective_monovalent_mm": 150.0,
        "default_divalent_mm": 1.5,
        "default_dntp_mm": 0.8,
        "default_oligo_nm": 500.0,
        "empirical_shift_c": -1.5,
        "anneal_rule": "phusion_plus_3_gt20_cap_72",
        "denature_c": 98.0,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "notes": (
            "Phusion GC buffer slightly lowers apparent duplex stability (-1.5 °C) to aid GC-rich templates; "
            "combine with 3% DMSO if amplicon GC >65%."
        ),
    },
    "taq": {
        "display_name": "NEB Taq / OneTaq Standard Buffer",
        "tm_model": "taq_santalucia_owczarzy_v1",
        "nn_model": "santalucia_2004_owczarzy_2008",
        "effective_monovalent_mm": 50.0,
        "default_divalent_mm": 1.5,
        "default_dntp_mm": 0.8,
        "default_oligo_nm": 200.0,
        "empirical_shift_c": 0.0,
        "anneal_rule": "min_tm_minus_5",
        "denature_c": 95.0,
        "extension_c": 68.0,
        "extension_s_per_kb": 60.0,
        "notes": "Standard 50 mM KCl / 1.5 mM Mg2+ Taq buffer; recommended Ta = lower Tm - 5 °C, extend at 68 °C (60 s/kb).",
    },
    "kapa_hifi": {
        "display_name": "KAPA HiFi HotStart ReadyMix",
        "tm_model": "kapa_hifi_santalucia_owczarzy_v1",
        "nn_model": "santalucia_2004_owczarzy_2008_high_mg",
        "effective_monovalent_mm": 100.0,
        "default_divalent_mm": 2.5,
        "default_dntp_mm": 1.2,
        "default_oligo_nm": 300.0,
        "empirical_shift_c": 0.8,
        "anneal_rule": "min_tm_minus_2_cap_72",
        "denature_c": 98.0,
        "extension_c": 72.0,
        "extension_s_per_kb": 30.0,
        "notes": "KAPA HiFi buffer (2.5 mM Mg2+, elevated ionic strength); recommended Ta = lower Tm - 2 °C (cap 72 °C).",
    },
    "primestar_gxl": {
        "display_name": "Takara PrimeSTAR GXL",
        "tm_model": "primestar_gxl_santalucia_owczarzy_v1",
        "nn_model": "santalucia_2004_owczarzy_2008",
        "effective_monovalent_mm": 75.0,
        "default_divalent_mm": 2.0,
        "default_dntp_mm": 0.8,
        "default_oligo_nm": 200.0,
        "empirical_shift_c": 0.0,
        "anneal_rule": "primestar_55_or_60",
        "denature_c": 98.0,
        "extension_c": 68.0,
        "extension_s_per_kb": 60.0,
        "notes": "PrimeSTAR GXL uses 55 °C annealing (or 60 °C for Tm >= 60 °C) and 68 °C extension (60 s/kb).",
    },
}


@dataclass
class FullChainThermoResult:
    """Drop-in ThermoResult-compatible object for >60 bp full-chain DNA MFE & duplex folding."""

    structure_found: bool
    tm: float
    dg: float  # cal / mol (matching primer3-py ThermoResult convention!)
    dh: float  # cal / mol
    ds: float  # cal / (mol * K)
    ascii_structure: str | None = None
    dot_bracket: str | None = None
    base_pairs: list[list[int]] = field(default_factory=list)
    max_pair_span_bp: int = 0
    method: str = "full_chain_zuker_dna_mfe_v1"
    full_chain: bool = True


class OptionalEngineUnavailableError(RuntimeError):
    """Raised when an optional computation engine (e.g. primer3-py) is not installed."""

    code: str = "PRIMER3_UNAVAILABLE"

    def __init__(
        self,
        engine: str = "primer3-py",
        install_hint: str = "uv sync --extra engines  # or: pip install 'openmollab[engines]'",
    ) -> None:
        self.engine = engine
        self.install_hint = install_hint
        self.details: dict[str, str] = {
            "engine": engine,
            "optional_extra": "engines",
            "install_hint": install_hint,
        }
        super().__init__(
            f"Optional engine '{engine}' is not installed. "
            f"Install the optional engines extra ({install_hint}) to enable Primer3 primer design "
            f"and short-oligo thermodynamics. / 未安装可选引擎 '{engine}'：请安装可选依赖（{install_hint}）"
            "以启用 Primer3 引物设计与热力学计算。"
        )


def _require_primer3_bindings():
    try:
        from primer3 import bindings
    except ImportError as exc:
        raise OptionalEngineUnavailableError("primer3-py") from exc
    return bindings


def primer3_py_identity() -> dict:
    """Return canonical version and native binary SHA-256 fingerprint for local primer3-py."""
    try:
        import primer3
        from primer3 import thermoanalysis
    except ImportError as exc:
        raise OptionalEngineUnavailableError("primer3-py") from exc

    return {
        "name": "primer3-py",
        "version": primer3.__version__,
        "native_module_sha256": hashlib.sha256(Path(thermoanalysis.__file__).read_bytes()).hexdigest(),
    }


def folding_capability() -> dict:
    """Report available full-chain >60 bp DNA folding backend without spawning subprocesses."""
    has_vienna = importlib.util.find_spec("RNA") is not None
    return {
        "available": True,
        "full_chain_over_60bp": True,
        "max_full_chain_bp": 250,
        "primary_engine": "viennarna_dna_mfe_v1" if has_vienna else "full_chain_zuker_dna_mfe_v1",
        "viennarna_available": has_vienna,
        "polymerase_profiles": list(POLYMERASE_PROFILES),
    }


class Conditions(StrictModel):
    monovalent_mm: float = Field(default=50, gt=0, le=1000)
    divalent_mm: float = Field(default=1.5, ge=0, le=100)
    dntp_mm: float = Field(default=0.6, ge=0, le=100)
    oligo_nm: float = Field(default=50, gt=0, le=100000)
    polymerase: PolymeraseProfile = "standard"
    dmso_percent: float = Field(default=0.0, ge=0.0, le=12.0)
    betaine_m: float = Field(default=0.0, ge=0.0, le=2.5)


class ThermoParams(StrictModel):
    forward: LongOligo
    reverse: LongOligo | None = None
    probe: LongOligo | None = None
    conditions: Conditions = Field(default_factory=Conditions)
    temperature_c: float = Field(default=37, ge=0, le=100)


def conditions_kwargs(conditions: Conditions | None = None, *, temp_c: float | None = None) -> dict:
    """Convert ``Conditions`` into keyword arguments accepted by Primer3-py binding functions."""
    c = conditions or Conditions()
    kwargs = {
        "mv_conc": c.monovalent_mm,
        "dv_conc": c.divalent_mm,
        "dntp_conc": c.dntp_mm,
        "dna_conc": c.oligo_nm,
    }
    if temp_c is not None:
        kwargs["temp_c"] = temp_c
    return kwargs


def thermo_struct(result) -> dict:
    """Serialize a Primer3-py or FullChainThermoResult object into OpenMolLab's canonical structure dict."""
    if not result.structure_found:
        out: dict[str, Any] = {"structure_found": False, "tm_c": None, "delta_g_kcal_mol": None, "structure": None}
        method = getattr(result, "method", None)
        if method:
            out["folding_method"] = method
        return out
    out = {
        "structure_found": True,
        "tm_c": round(float(result.tm), 3),
        "delta_g_kcal_mol": round(float(result.dg) / 1000.0, 3),
        "structure": result.ascii_structure,
    }
    method = getattr(result, "method", None)
    if method:
        out["folding_method"] = method
    dot_bracket = getattr(result, "dot_bracket", None)
    if dot_bracket:
        out["dot_bracket"] = dot_bracket
    max_span = getattr(result, "max_pair_span_bp", 0)
    if max_span:
        out["max_pair_span_bp"] = max_span
    return out


def _effective_na_molar(mv_conc: float, dv_conc: float, dntp_conc: float) -> float:
    """SantaLucia/von Ahsen effective monovalent [Na+] (M) accounting for free Mg2+ chelation by dNTPs."""
    free_mg_mm = max(0.0, dv_conc - dntp_conc)
    eff_mm = max(1.0, mv_conc + 120.0 * math.sqrt(free_mg_mm))
    return eff_mm / 1000.0


def _loop_entropy(size: int, kind_idx: int) -> float:
    """Return loop initiation entropy (cal/(mol*K)) for internal(0), bulge(1), or hairpin(2) loops."""
    if size in _LOOP_DS:
        return _LOOP_DS[size][kind_idx]
    base = _LOOP_DS[30][kind_idx]
    return base - 1.75 * R_CAL * math.log(size / 30.0)


def _pair_stack_energy(b1: str, b2: str, c1: str, c2: str, temp_k: float, salt_ds_per_bp: float) -> tuple[float, float, float]:
    """Return (dG_kcal, dH_kcal, dS_cal) for stacked pair (b1-b2) closing (c1-c2) in 5'->3' / 3'<-5' orientation."""
    if (b1, b2) in _WC_PAIRS and (c1, c2) in _WC_PAIRS:
        dh, ds = _SL04_NN[b1 + c1]
        ds_corr = ds + salt_ds_per_bp
        return dh - temp_k * (ds_corr / 1000.0), dh, ds_corr
    # G:T wobble stack (SantaLucia / Allawi 1997 empirical DNA G-T approximation, moderately stabilizing in stacks).
    if (b1, b2) in _ALL_PAIRS and (c1, c2) in _ALL_PAIRS:
        # Approximate using GC-richness of adjacent pair weakened relative to WC stack.
        gc_cnt = int(b1 in "GC") + int(b2 in "GC") + int(c1 in "GC") + int(c2 in "GC")
        dh = -4.2 - 0.65 * gc_cnt
        ds = -13.2 - 1.6 * gc_cnt + salt_ds_per_bp
        return dh - temp_k * (ds / 1000.0), dh, ds
    return INF_ENERGY, 0.0, 0.0


def _render_ascii_hairpin(seq: str, dot_bracket: str) -> str:
    """Produce a compact readable representation combining sequence and dot-bracket structure."""
    return f"5'-{seq}-3'\n   {dot_bracket}"


def fold_dna_mfe(
    seq: str,
    *,
    mv_conc: float = 50.0,
    dv_conc: float = 1.5,
    dntp_conc: float = 0.6,
    temp_c: float = 37.0,
    max_internal_loop: int = 12,
) -> FullChainThermoResult:
    """Compute exact full-chain DNA MFE secondary structure via SantaLucia 2004 Zuker DP (no 60 bp limit)."""
    s = seq.upper()
    n = len(s)
    if n < 7:
        return FullChainThermoResult(False, 0.0, 0.0, 0.0, 0.0, None, "." * n, [], 0)

    # Optional local ViennaRNA Python binding path if installed on the user's machine.
    if n > 60 and importlib.util.find_spec("RNA") is not None:
        try:
            import RNA

            md = RNA.md()
            md.temperature = float(temp_c)
            if hasattr(RNA, "params_load_DNA_Mathews2004"):
                RNA.params_load_DNA_Mathews2004()
            fc = RNA.fold_compound(s, md)
            db, mfe_kcal = fc.mfe()
            if mfe_kcal < -0.1 and "(" in db:
                pairs: list[list[int]] = []
                stack_idx: list[int] = []
                for pos, ch in enumerate(db):
                    if ch == "(":
                        stack_idx.append(pos)
                    elif ch == ")" and stack_idx:
                        pairs.append([stack_idx.pop(), pos])
                pairs.sort()
                max_span = max((j - i for i, j in pairs), default=0)
                est_dh = mfe_kcal * 5.2
                est_ds = ((est_dh - mfe_kcal) * 1000.0) / (temp_c + 273.15)
                est_tm = (est_dh * 1000.0 / est_ds - 273.15) if est_ds < -1e-6 else temp_c
                return FullChainThermoResult(
                    structure_found=True,
                    tm=round(est_tm, 3),
                    dg=round(mfe_kcal * 1000.0, 2),
                    dh=round(est_dh * 1000.0, 2),
                    ds=round(est_ds, 3),
                    ascii_structure=_render_ascii_hairpin(s, db),
                    dot_bracket=db,
                    base_pairs=pairs,
                    max_pair_span_bp=max_span,
                    method="viennarna_dna_mfe_v1",
                    full_chain=True,
                )
        except (ImportError, AttributeError, RuntimeError):
            pass

    temp_k = temp_c + 273.15
    na_m = _effective_na_molar(mv_conc, dv_conc, dntp_conc)
    salt_ds = 0.368 * math.log(na_m)

    # Precompute loop energies (kcal/mol) at temp_k.
    hp_loop_dg = [0.0] * (n + 1)
    bl_loop_dg = [0.0] * (n + 1)
    in_loop_dg = [0.0] * (n + 1)
    for sz in range(1, n + 1):
        bl_loop_dg[sz] = -temp_k * (_loop_entropy(sz, 1) / 1000.0)
        if sz >= 2:
            in_loop_dg[sz] = -temp_k * (_loop_entropy(sz, 0) / 1000.0)
        if sz >= 3:
            hp_loop_dg[sz] = -temp_k * (_loop_entropy(sz, 2) / 1000.0)

    at_pen_dg = _SL04_AT_TERM[0] - temp_k * (_SL04_AT_TERM[1] / 1000.0)
    multi_a = 3.4
    multi_c = 0.4
    ninio_k = 0.5  # kcal/mol per asymmetric base difference (capped at 3.0)
    half_inf = INF_ENERGY * 0.5

    # Integer base encoding (A=0, C=1, G=2, T=3) & flat O(1) lookup tables.
    base_map = {"A": 0, "C": 1, "G": 2, "T": 3}
    codes = [base_map[ch] for ch in s]
    pair_ok = [False] * 16
    is_wc = [False] * 16
    is_gc = [False] * 16
    for b1, b2 in _ALL_PAIRS:
        pair_ok[(base_map[b1] << 2) | base_map[b2]] = True
    for b1, b2 in _WC_PAIRS:
        is_wc[(base_map[b1] << 2) | base_map[b2]] = True
    is_gc[(1 << 2) | 2] = True
    is_gc[(2 << 2) | 1] = True
    at_pen_pair = [0.0 if is_gc[k] else at_pen_dg for k in range(16)]
    is_purine = (True, False, True, False)  # A=0, G=2

    # Precompute stack energies for all 4x4x4x4 base quads into a flat 256-entry list.
    stack_dg_flat = [INF_ENERGY] * 256
    stack_dhds: dict[tuple[str, str, str, str], tuple[float, float]] = {}
    for b1 in "ACGT":
        c1 = base_map[b1]
        for b2 in "ACGT":
            c2 = base_map[b2]
            if not pair_ok[(c1 << 2) | c2]:
                continue
            for b3 in "ACGT":
                c3 = base_map[b3]
                for b4 in "ACGT":
                    c4 = base_map[b4]
                    if not pair_ok[(c3 << 2) | c4]:
                        continue
                    dg_s, dh_s, ds_s = _pair_stack_energy(b1, b2, b3, b4, temp_k, salt_ds)
                    stack_dg_flat[(c1 << 6) | (c2 << 4) | (c3 << 2) | c4] = dg_s
                    stack_dhds[(b1, b2, b3, b4)] = (dh_s, ds_s)

    # Precompute closing bonus matrix (n x n) in vectorized NumPy to eliminate O(n^2) Python loops.
    codes_arr = np.asarray(codes, dtype=np.uint8)
    pair_ok_arr = np.asarray(pair_ok, dtype=np.uint8)
    is_wc_arr = np.asarray(is_wc, dtype=np.bool_)
    at_pen_arr = np.asarray(at_pen_pair, dtype=np.float64)
    is_purine_arr = np.asarray(is_purine, dtype=np.bool_)
    closing_bonus_arr = np.zeros((n, n), dtype=np.float64)
    if n > 4:
        pcode_mat = (codes_arr[: n - 4, None].astype(np.intp) << 2) | codes_arr[None, 4:].astype(np.intp)
        cb_mask = np.triu(pair_ok_arr[pcode_mat].astype(np.bool_))
        pur_i1 = is_purine_arr[codes_arr[1 : n - 3]][:, None]
        pur_j1 = is_purine_arr[codes_arr[3 : n - 1]][None, :]
        wc_bonus = np.where(pur_i1 | pur_j1, 0.45, 0.20)
        cb_vals = at_pen_arr[pcode_mat] - np.where(is_wc_arr[pcode_mat], wc_bonus, 0.0)
        closing_bonus_arr[: n - 4, 4:] = np.where(cb_mask, cb_vals, 0.0)

    # Compact int32 trace arrays (zero Python tuple allocations inside DP loops):
    # W/WM codes: 0=None, 1=L, 2=R, 3=V, >=4 => B(k = code - 4)
    # V codes:    0=None, 1=H, 2=S(i+1,j-1), 3..n+2 => M(k = code - 3), >= (n+3) => I(p,q = divmod(code-(n+3), n))
    v_int_base = n + 3
    V_trace = np.zeros((n, n), dtype=np.int32)
    W_trace = np.zeros((n, n), dtype=np.int32)
    WM_trace = np.zeros((n, n), dtype=np.int32)
    max_il = min(max_internal_loop, n)

    dp_mfe_kcal: float | None = None
    native = load_native_bio_kernels()
    if native is not None:
        hp_arr = np.asarray(hp_loop_dg, dtype=np.float64)
        bl_arr = np.asarray(bl_loop_dg, dtype=np.float64)
        in_arr = np.asarray(in_loop_dg, dtype=np.float64)
        stack_arr = np.asarray(stack_dg_flat, dtype=np.float64)
        tetra_arr = np.zeros((n, n), dtype=np.float64)
        for i in range(n - 5):
            tb = _TETRALOOP_BONUS.get(s[i : i + 6])
            if tb is not None:
                tetra_arr[i, i + 5] = tb[0] - temp_k * (tb[1] / 1000.0)
        tri_arr = np.zeros((n, n), dtype=np.float64)
        for i in range(n - 4):
            tb3 = _TRILOOP_BONUS.get(s[i : i + 5])
            if tb3 is not None:
                tri_arr[i, i + 4] = tb3[0] - temp_k * (tb3[1] / 1000.0)
        out_mfe = ctypes.c_double(0.0)
        rc = int(
            native.oml_zuker_mfe_dp(
                n,
                codes_arr.ctypes.data,
                max_il,
                hp_arr.ctypes.data,
                bl_arr.ctypes.data,
                in_arr.ctypes.data,
                stack_arr.ctypes.data,
                closing_bonus_arr.ctypes.data,
                at_pen_arr.ctypes.data,
                pair_ok_arr.ctypes.data,
                tetra_arr.ctypes.data,
                tri_arr.ctypes.data,
                multi_a,
                multi_c,
                ninio_k,
                V_trace.ctypes.data,
                WM_trace.ctypes.data,
                W_trace.ctypes.data,
                ctypes.byref(out_mfe),
            )
        )
        if rc == 0:
            dp_mfe_kcal = float(out_mfe.value)

    if dp_mfe_kcal is None:
        # Precompute (max_il+1, max_il+1) internal loop cost matrix.
        int_cost = np.full((max_il + 1, max_il + 1), INF_ENERGY, dtype=np.float64)
        for l1 in range(1, max_il):
            for l2 in range(1, max_il - l1 + 1):
                int_cost[l1, l2] = in_loop_dg[l1 + l2] + min(3.0, abs(l1 - l2) * ninio_k)

        # Dense NumPy DP tables (contiguous row + transpose copies for vectorized reductions).
        V = np.full((n, n), INF_ENERGY, dtype=np.float64)
        V_cb = np.full((n, n), INF_ENERGY, dtype=np.float64)
        WM = np.full((n, n), INF_ENERGY, dtype=np.float64)
        WM_T = np.full((n, n), INF_ENERGY, dtype=np.float64)
        W = np.zeros((n, n), dtype=np.float64)
        W_T = np.zeros((n, n), dtype=np.float64)
        closing_bonus = closing_bonus_arr.tolist()

        # Fill DP tables by increasing span length d = j - i.
        for d in range(4, n):
            for i in range(n - d):
                j = i + d
                ci, cj = codes[i], codes[j]
                pcode_ij = (ci << 2) | cj
                v_ij = INF_ENERGY
                if pair_ok[pcode_ij]:
                    cb_ij = closing_bonus[i][j]
                    # 1. Hairpin loop closing (i, j)
                    loop_len = d - 1
                    best_v = hp_loop_dg[loop_len] + cb_ij
                    if loop_len == 4:
                        tb = _TETRALOOP_BONUS.get(s[i : j + 1])
                        if tb is not None:
                            best_v += tb[0] - temp_k * (tb[1] / 1000.0)
                    elif loop_len == 3:
                        tb3 = _TRILOOP_BONUS.get(s[i : j + 1])
                        if tb3 is not None:
                            best_v += tb3[0] - temp_k * (tb3[1] / 1000.0)
                    best_vt = 1  # H

                    # 2. Stacked pair (i, j) enclosing (i+1, j-1)
                    v_inner = float(V[i + 1, j - 1])
                    if v_inner < half_inf:
                        cand = stack_dg_flat[(pcode_ij << 4) | (codes[i + 1] << 2) | codes[j - 1]] + v_inner
                        if cand < best_v:
                            best_v = cand
                            best_vt = 2  # S

                    # 3a. Bulge loops with l1 == 0 (p == i + 1, q in [min_q0 .. j - 2])
                    at_ij = at_pen_pair[pcode_ij]
                    p0 = i + 1
                    min_q0 = max(p0 + 4, j - 1 - max_il)
                    if min_q0 <= j - 2:
                        cp0 = codes[p0]
                        v_row_p0 = V[p0]
                        for q in range(min_q0, j - 1):
                            v_pq = float(v_row_p0[q])
                            if v_pq >= half_inf:
                                continue
                            ltot = j - q - 1
                            pcode_pq = (cp0 << 2) | codes[q]
                            e_loop = bl_loop_dg[ltot] + (
                                stack_dg_flat[(pcode_ij << 4) | pcode_pq]
                                if ltot == 1
                                else (at_ij + at_pen_pair[pcode_pq])
                            )
                            cand = e_loop + v_pq
                            if cand < best_v:
                                best_v = cand
                                best_vt = v_int_base + p0 * n + q

                    # 3b. Vectorized internal loops (l1 >= 1, l2 >= 1, l1 + l2 <= max_il)
                    max_p_int = min(j - 6, i + max_il)
                    min_q_int = max(i + 6, j - max_il)
                    if max_p_int >= i + 2 and min_q_int <= j - 2:
                        sub_v = V_cb[i + 2 : max_p_int + 1, min_q_int : j - 1]
                        sub_cost = int_cost[1 : max_p_int - i, j - min_q_int - 1 : 0 : -1]
                        cand_mat = sub_v + sub_cost
                        flat_idx = int(np.argmin(cand_mat))
                        ncols_sub = cand_mat.shape[1]
                        r_best, c_best = divmod(flat_idx, ncols_sub)
                        best_int = float(cand_mat[r_best, c_best]) + cb_ij * 0.5
                        if best_int < best_v:
                            best_v = best_int
                            best_vt = v_int_base + (i + 2 + r_best) * n + (min_q_int + c_best)

                    # 3c. Bulge loops with l2 == 0 (q == j - 1, p in [i + 2 .. max_p_b])
                    q0 = j - 1
                    max_p_b = min(q0 - 4, i + 1 + max_il)
                    if max_p_b >= i + 2:
                        cq0 = codes[q0]
                        for p in range(i + 2, max_p_b + 1):
                            v_pq = float(V[p, q0])
                            if v_pq >= half_inf:
                                continue
                            ltot = p - i - 1
                            pcode_pq = (codes[p] << 2) | cq0
                            e_loop = bl_loop_dg[ltot] + (
                                stack_dg_flat[(pcode_ij << 4) | pcode_pq]
                                if ltot == 1
                                else (at_ij + at_pen_pair[pcode_pq])
                            )
                            cand = e_loop + v_pq
                            if cand < best_v:
                                best_v = cand
                                best_vt = v_int_base + p * n + q0

                    # 4. Multiloop closing (i, j) via vectorized WM split
                    if d >= 10:
                        close_ml = multi_a + multi_c + at_ij
                        ml_sums = WM[i + 1, i + 5 : j - 4] + WM_T[j - 1, i + 6 : j - 3]
                        k_off = int(np.argmin(ml_sums))
                        cand = close_ml + float(ml_sums[k_off])
                        if cand < best_v:
                            best_v = cand
                            best_vt = 3 + i + 5 + k_off

                    V[i, j] = best_v
                    V_cb[i, j] = best_v + cb_ij * 0.5
                    V_trace[i, j] = best_vt
                    v_ij = best_v

                # Update WM[i, j] (multiloop interior)
                best_wm = v_ij + multi_c if v_ij < half_inf else INF_ENERGY
                best_wmt = 3 if best_wm < half_inf else 0
                wm_l = float(WM[i + 1, j])
                if wm_l < best_wm:
                    best_wm = wm_l
                    best_wmt = 1
                wm_r = float(WM[i, j - 1])
                if wm_r < best_wm:
                    best_wm = wm_r
                    best_wmt = 2
                if d >= 9:
                    wm_sums = WM[i, i + 4 : j - 4] + WM_T[j, i + 5 : j - 3]
                    k_off = int(np.argmin(wm_sums))
                    cand = float(wm_sums[k_off])
                    if cand < best_wm:
                        best_wm = cand
                        best_wmt = 4 + i + 4 + k_off
                WM[i, j] = best_wm
                WM_T[j, i] = best_wm
                WM_trace[i, j] = best_wmt

                # Update W[i, j] (unrestricted subsequence MFE)
                best_w = float(W[i + 1, j])
                best_wt = 1
                w_r = float(W[i, j - 1])
                if w_r < best_w:
                    best_w = w_r
                    best_wt = 2
                if v_ij < half_inf:
                    v_ext = v_ij + at_pen_pair[pcode_ij]
                    if v_ext < best_w:
                        best_w = v_ext
                        best_wt = 3
                if d >= 8:
                    w_sums = W[i, i + 4 : j - 3] + W_T[j, i + 5 : j - 2]
                    k_off = int(np.argmin(w_sums))
                    cand = float(w_sums[k_off])
                    if cand < best_w:
                        best_w = cand
                        best_wt = 4 + i + 4 + k_off
                W[i, j] = best_w
                W_T[j, i] = best_w
                W_trace[i, j] = best_wt

        dp_mfe_kcal = float(W[0, n - 1])

    mfe_kcal = dp_mfe_kcal
    if mfe_kcal >= -0.05:
        return FullChainThermoResult(False, 0.0, 0.0, 0.0, 0.0, None, "." * n, [], 0)

    # Traceback optimal base pairs and accumulate exact (dH, dS) for unimolecular Tm estimation.
    dp_pairs: list[list[int]] = []
    tot_dh = [0.0]
    tot_ds = [0.0]

    def _trace_v(i: int, j: int) -> None:
        dp_pairs.append([i, j])
        code = int(V_trace[i, j])
        if code == 0:
            return
        if code == 1:
            loop_len = j - i - 1
            tot_ds[0] += _loop_entropy(loop_len, 2)
            if (s[i], s[j]) not in {("G", "C"), ("C", "G")}:
                tot_dh[0] += _SL04_AT_TERM[0]
                tot_ds[0] += _SL04_AT_TERM[1]
            if loop_len == 4 and s[i:j + 1] in _TETRALOOP_BONUS:
                dh_b, ds_b = _TETRALOOP_BONUS[s[i:j + 1]]
                tot_dh[0] += dh_b
                tot_ds[0] += ds_b
            elif loop_len == 3 and s[i:j + 1] in _TRILOOP_BONUS:
                dh_b, ds_b = _TRILOOP_BONUS[s[i:j + 1]]
                tot_dh[0] += dh_b
                tot_ds[0] += ds_b
        elif code == 2:
            p, q = i + 1, j - 1
            dh_s, ds_s = stack_dhds[(s[i], s[j], s[p], s[q])]
            tot_dh[0] += dh_s
            tot_ds[0] += ds_s
            _trace_v(p, q)
        elif code >= v_int_base:
            p, q = divmod(code - v_int_base, n)
            l1, l2 = p - i - 1, j - q - 1
            ltot = l1 + l2
            if l1 == 0 or l2 == 0:
                tot_ds[0] += _loop_entropy(ltot, 1)
                if ltot == 1:
                    dh_s, ds_s = stack_dhds[(s[i], s[j], s[p], s[q])]
                    tot_dh[0] += dh_s
                    tot_ds[0] += ds_s
            else:
                tot_ds[0] += _loop_entropy(ltot, 0)
            _trace_v(p, q)
        else:
            k = code - 3
            tot_ds[0] -= (multi_a + multi_c) * 1000.0 / temp_k
            _trace_wm(i + 1, k)
            _trace_wm(k + 1, j - 1)

    def _trace_wm(i: int, j: int) -> None:
        if i >= j:
            return
        code = int(WM_trace[i, j])
        if code == 0:
            return
        if code == 3:
            _trace_v(i, j)
        elif code == 1:
            _trace_wm(i + 1, j)
        elif code == 2:
            _trace_wm(i, j - 1)
        else:
            k = code - 4
            _trace_wm(i, k)
            _trace_wm(k + 1, j)

    def _trace_w(i: int, j: int) -> None:
        if j - i < 4:
            return
        code = int(W_trace[i, j])
        if code == 0:
            return
        if code == 3:
            if (s[i], s[j]) not in {("G", "C"), ("C", "G")}:
                tot_dh[0] += _SL04_AT_TERM[0]
                tot_ds[0] += _SL04_AT_TERM[1]
            _trace_v(i, j)
        elif code == 1:
            _trace_w(i + 1, j)
        elif code == 2:
            _trace_w(i, j - 1)
        else:
            k = code - 4
            _trace_w(i, k)
            _trace_w(k + 1, j)

    _trace_w(0, n - 1)
    if not dp_pairs:
        return FullChainThermoResult(False, 0.0, 0.0, 0.0, 0.0, None, "." * n, [], 0)

    dp_pairs.sort()
    db_chars = ["."] * n
    for p_i, p_j in dp_pairs:
        db_chars[p_i] = "("
        db_chars[p_j] = ")"
    dot_bracket = "".join(db_chars)
    max_span = max(p_j - p_i for p_i, p_j in dp_pairs)

    # Consistent unimolecular Tm: dG(T) = dH - T * dS = 0 => Tm = dH / dS - 273.15
    dh_val = tot_dh[0]
    ds_val = tot_ds[0]
    if dh_val < -0.5 and ds_val < -1.0:
        # Reconcile dS with exact DP mfe_kcal at temp_k so Tm and dG(temp_c) are mutually exact.
        ds_eff = (dh_val - mfe_kcal) * 1000.0 / temp_k
        tm_c = (dh_val * 1000.0 / ds_eff - 273.15) if ds_eff < -0.5 else temp_c
    else:
        tm_c = temp_c + max(0.0, -mfe_kcal * 5.0)
        dh_val = mfe_kcal * 5.0
        ds_eff = (dh_val - mfe_kcal) * 1000.0 / temp_k

    return FullChainThermoResult(
        structure_found=True,
        tm=round(tm_c, 3),
        dg=round(mfe_kcal * 1000.0, 2),
        dh=round(dh_val * 1000.0, 2),
        ds=round(ds_eff, 3),
        ascii_structure=_render_ascii_hairpin(s, dot_bracket),
        dot_bracket=dot_bracket,
        base_pairs=dp_pairs,
        max_pair_span_bp=max_span,
        method="full_chain_zuker_dna_mfe_v1",
        full_chain=True,
    )


def calc_full_chain_duplex_mfe(
    seq1: str,
    seq2: str,
    *,
    mv_conc: float = 50.0,
    dv_conc: float = 1.5,
    dntp_conc: float = 0.6,
    dna_conc: float = 50.0,
    temp_c: float = 37.0,
    end_anchored: bool = False,
) -> FullChainThermoResult:
    """Compute full-chain bimolecular SantaLucia 2004 duplex MFE (homodimer/heterodimer/3'-end) for >60 bp oligos."""
    s1 = seq1.upper()
    s2_rev = seq2.upper()[::-1]  # 3' -> 5' orientation antiparallel to s1 (5' -> 3')
    n1, n2 = len(s1), len(s2_rev)
    temp_k = temp_c + 273.15
    na_m = _effective_na_molar(mv_conc, dv_conc, dntp_conc)
    salt_ds = 0.368 * math.log(na_m)
    init_dh, init_ds = _SL04_INIT
    self_comp = s1 == seq2.upper()
    ct_m = max(1e-12, dna_conc * 1e-9)
    conc_ds = R_CAL * math.log(ct_m if self_comp else ct_m / 4.0)
    sym_ds = _SL04_SYM[1] if self_comp else 0.0

    # Local alignment along every register offset allowing stacked WC + G:T pairs & single internal mismatches.
    best_dg = 0.0
    best_dh = 0.0
    best_ds = 0.0
    best_span: tuple[int, int, int] | None = None  # (i_start, j_start, run_len)

    for offset in range(-(n2 - 1), n1):
        i0 = max(0, offset)
        j0 = max(0, -offset)
        diag_len = min(n1 - i0, n2 - j0)
        if diag_len < 3:
            continue
        # Scan contiguous duplex stretches (permitting isolated 1-nt mismatch flanked by matches).
        cur_dh = 0.0
        cur_ds = 0.0
        cur_start = -1
        cur_wc = 0
        for step in range(diag_len):
            a = s1[i0 + step]
            b = s2_rev[j0 + step]
            is_pair = (a, b) in _ALL_PAIRS
            if is_pair:
                if cur_start == -1:
                    cur_start = step
                    cur_dh = init_dh + (_SL04_AT_TERM[0] if (a, b) not in {("G", "C"), ("C", "G")} else 0.0)
                    cur_ds = init_ds + sym_ds + (_SL04_AT_TERM[1] if (a, b) not in {("G", "C"), ("C", "G")} else 0.0)
                    cur_wc = 1 if (a, b) in _WC_PAIRS else 0
                else:
                    pa, pb = s1[i0 + step - 1], s2_rev[j0 + step - 1]
                    if (pa, pb) in _ALL_PAIRS:
                        _, dh_s, ds_s = _pair_stack_energy(pa, pb, a, b, temp_k, salt_ds)
                        cur_dh += dh_s
                        cur_ds += ds_s
                    else:
                        # Closing after a 1-nt internal mismatch
                        cur_dh += 0.6
                        cur_ds += -2.5 + salt_ds
                    if (a, b) in _WC_PAIRS:
                        cur_wc += 1

                if cur_wc >= 3:
                    # Evaluate duplex ending at `step`
                    end_at_dh = _SL04_AT_TERM[0] if (a, b) not in {("G", "C"), ("C", "G")} else 0.0
                    end_at_ds = _SL04_AT_TERM[1] if (a, b) not in {("G", "C"), ("C", "G")} else 0.0
                    if end_anchored and (i0 + step != n1 - 1):
                        pass
                    else:
                        dh_tot = cur_dh + end_at_dh
                        ds_tot = cur_ds + end_at_ds
                        dg_tot = dh_tot - temp_k * (ds_tot / 1000.0)
                        if dg_tot < best_dg:
                            best_dg = dg_tot
                            best_dh = dh_tot
                            best_ds = ds_tot
                            best_span = (i0 + cur_start, j0 + cur_start, step - cur_start + 1)
            else:
                # Allow 1-nt internal mismatch only if previous and next positions are valid WC pairs.
                if (
                    cur_start != -1
                    and step + 1 < diag_len
                    and (s1[i0 + step - 1], s2_rev[j0 + step - 1]) in _WC_PAIRS
                    and (s1[i0 + step + 1], s2_rev[j0 + step + 1]) in _WC_PAIRS
                ):
                    cur_dh += 0.6
                    cur_ds += -2.5
                else:
                    cur_start = -1
                    cur_dh = 0.0
                    cur_ds = 0.0
                    cur_wc = 0

    if best_span is None or best_dg >= -0.5:
        return FullChainThermoResult(False, 0.0, 0.0, 0.0, 0.0, None, None, [], 0, "full_chain_duplex_mfe_v1")

    ds_tm = best_ds + conc_ds
    tm_c = (best_dh * 1000.0 / ds_tm - 273.15) if ds_tm < -0.5 else temp_c
    i_s, j_s, rlen = best_span
    top_seg = s1[i_s:i_s + rlen]
    bot_seg = s2_rev[j_s:j_s + rlen]
    mid = "".join("|" if (x, y) in _WC_PAIRS else (":" if (x, y) in _WOBBLE_PAIRS else " ") for x, y in zip(top_seg, bot_seg))
    ascii_str = f"5'-{top_seg}-3'\n   {mid}\n3'-{bot_seg}-5'"
    return FullChainThermoResult(
        structure_found=True,
        tm=round(tm_c, 3),
        dg=round(best_dg * 1000.0, 2),
        dh=round(best_dh * 1000.0, 2),
        ds=round(best_ds, 3),
        ascii_structure=ascii_str,
        dot_bracket=None,
        base_pairs=[[i_s + k, n2 - 1 - (j_s + k)] for k in range(rlen) if (top_seg[k], bot_seg[k]) in _ALL_PAIRS],
        max_pair_span_bp=rlen,
        method="full_chain_duplex_mfe_v1",
        full_chain=True,
    )


def _prefer_stronger_thermo(best, cand):
    if best is None:
        return cand
    if cand.structure_found and not best.structure_found:
        return cand
    if cand.structure_found and best.structure_found and (cand.dg < best.dg or (cand.dg == best.dg and cand.tm > best.tm)):
        return cand
    return best


def _nn_dh_ds(seq: str, *, table: dict[str, tuple[float, float]], breslauer: bool = False) -> tuple[float, float]:
    s = seq.upper()
    dh = 0.0
    ds = 0.0
    for i in range(len(s) - 1):
        step_dh, step_ds = table[s[i:i + 2]]
        dh += step_dh
        ds += step_ds
    if breslauer:
        # Breslauer (1986) initiation parameters: -16.8 cal/(mol*K) for G/C, -20.1 for A/T (dH = 0)
        ds += -16.8 if (s[0] in "GC" or s[-1] in "GC") else -20.1
    else:
        dh += _SL04_INIT[0]
        ds += _SL04_INIT[1]
        if s[0] in "AT":
            dh += _SL04_AT_TERM[0]
            ds += _SL04_AT_TERM[1]
        if s[-1] in "AT":
            dh += _SL04_AT_TERM[0]
            ds += _SL04_AT_TERM[1]
    if s == reverse_complement(s):
        ds += _SL04_SYM[1]
    return dh, ds


def _owczarzy_2004_tm(tm_1m_k: float, na_m: float, gc_frac: float) -> float:
    """Owczarzy et al. (2004) Biochemistry 43:3537-3554 monovalent salt correction."""
    ln_na = math.log(max(1e-5, na_m))
    inv_t = (1.0 / tm_1m_k) + ((4.29 * gc_frac - 3.95) * 1e-5) * ln_na + (9.40e-6) * (ln_na * ln_na)
    return (1.0 / inv_t) - 273.15


def calc_polymerase_tm(seq: str, conditions: Conditions | None = None) -> dict:
    """Compute polymerase buffer-specific apparent Tm, standard baseline Tm, delta shift, and NN dH/dS."""
    c = conditions or Conditions()
    s = re.sub(r"[^ACGT]", "", seq.upper())
    if not s:
        raise ValueError("Sequence must contain valid ACGT bases")
    gc_frac = (s.count("G") + s.count("C")) / len(s)
    std_tm = round(safe_calc_tm(s, **conditions_kwargs(c)), 3)

    prof = POLYMERASE_PROFILES[c.polymerase]
    dmso_shift = -0.6 * c.dmso_percent
    betaine_shift = -1.8 * c.betaine_m * (gc_frac + 0.25)
    additive_shift = dmso_shift + betaine_shift

    if c.polymerase == "standard":
        dh, ds = _nn_dh_ds(s, table=_SL04_NN, breslauer=False)
        na_m = _effective_na_molar(c.monovalent_mm, c.divalent_mm, c.dntp_mm)
        ds_salt = ds + 0.368 * (len(s) - 1) * math.log(na_m)
        tm_c = round(std_tm + additive_shift, 3)
        return {
            "polymerase": c.polymerase,
            "polymerase_name": prof["display_name"],
            "tm_model": prof["tm_model"],
            "tm_c": tm_c,
            "standard_tm_c": std_tm,
            "buffer_tm_shift_c": round(tm_c - std_tm, 3),
            "additive_tm_shift_c": round(additive_shift, 3),
            "delta_h_kcal_mol": round(dh, 3),
            "delta_s_cal_mol_k": round(ds_salt, 3),
        }

    # Respect explicit user oligo concentration if changed from 50 nM default; else use polymerase kit default.
    oligo_nm = c.oligo_nm if c.oligo_nm != 50.0 else prof["default_oligo_nm"]
    ct_m = max(1e-12, oligo_nm * 1e-9)
    self_comp = s == reverse_complement(s)
    conc_term = R_CAL * math.log(ct_m if self_comp else ct_m / 4.0)

    if c.polymerase in {"phusion_hf", "phusion_gc"}:
        dh, ds = _nn_dh_ds(s, table=_BRESLAUER_NN, breslauer=True)
        tm_1m_c = (dh * 1000.0) / (ds + conc_term) - 273.15
        na_m = prof["effective_monovalent_mm"] / 1000.0
        # Schildkraut & Lifson (1965) monovalent correction as used by Thermo/NEB Phusion calculator.
        tm_buf = tm_1m_c + 16.6 * math.log10(na_m) + prof["empirical_shift_c"]
        ds_eff = (dh * 1000.0) / (tm_buf + 273.15) - conc_term
    elif c.polymerase == "neb_q5":
        dh, ds = _nn_dh_ds(s, table=_SL04_NN, breslauer=False)
        tm_1m_k = (dh * 1000.0) / (ds + conc_term)
        na_m = prof["effective_monovalent_mm"] / 1000.0
        tm_buf = _owczarzy_2004_tm(tm_1m_k, na_m, gc_frac) + prof["empirical_shift_c"]
        ds_eff = (dh * 1000.0) / (tm_buf + 273.15) - conc_term
    else:
        # Taq, KAPA HiFi, PrimeSTAR GXL: SantaLucia 2004 + Owczarzy 2008 at polymerase buffer salt/Mg2+/dNTPs.
        dh, ds = _nn_dh_ds(s, table=_SL04_NN, breslauer=False)
        mv = prof["effective_monovalent_mm"]
        dv = prof["default_divalent_mm"]
        dntp = prof["default_dntp_mm"]
        tm_buf = safe_calc_tm(s, mv_conc=mv, dv_conc=dv, dntp_conc=dntp, dna_conc=oligo_nm) + prof["empirical_shift_c"]
        ds_eff = (dh * 1000.0) / (tm_buf + 273.15) - conc_term

    tm_final = round(tm_buf + additive_shift, 3)
    return {
        "polymerase": c.polymerase,
        "polymerase_name": prof["display_name"],
        "tm_model": prof["tm_model"],
        "tm_c": tm_final,
        "standard_tm_c": std_tm,
        "buffer_tm_shift_c": round(tm_final - std_tm, 3),
        "additive_tm_shift_c": round(additive_shift, 3),
        "delta_h_kcal_mol": round(dh, 3),
        "delta_s_cal_mol_k": round(ds_eff, 3),
    }


def _bound_fraction(dh_kcal: float, ds_cal: float, oligo_nm: float, temp_c: float) -> float:
    """Equilibrium template-bound primer fraction theta(T) = (Cp * K) / (1 + Cp * K)."""
    temp_k = temp_c + 273.15
    dg_kcal = dh_kcal - temp_k * (ds_cal / 1000.0)
    # K = exp(-dG / RT); work in log space to prevent overflow.
    log_k = -dg_kcal / (R_KCAL * temp_k)
    cp_m = max(1e-12, oligo_nm * 1e-9)
    log_ck = math.log(cp_m / 4.0) + log_k
    if log_ck > 40.0:
        return 1.0
    if log_ck < -40.0:
        return 0.0
    ck = math.exp(log_ck)
    return round(ck / (1.0 + ck), 4)


def predict_pcr_kinetics(
    forward: str,
    reverse: str,
    conditions: Conditions | None = None,
    *,
    amplicon_length_bp: int = 1000,
) -> dict:
    """Predict polymerase-specific annealing temperature, equilibrium binding curve, and extension kinetics."""
    c = conditions or Conditions()
    prof = POLYMERASE_PROFILES[c.polymerase]
    f_info = calc_polymerase_tm(forward, c)
    r_info = calc_polymerase_tm(reverse, c)
    f_tm, r_tm = f_info["tm_c"], r_info["tm_c"]
    low_tm = min(f_tm, r_tm)
    min_len = min(len(forward), len(reverse))

    rule = prof["anneal_rule"]
    if rule == "min_tm_plus_3_cap_72":
        ta = min(low_tm + 3.0, 72.0)
    elif rule == "phusion_plus_3_gt20_cap_72":
        ta = min(low_tm + (3.0 if min_len > 20 else 0.0), 72.0)
    elif rule == "min_tm_minus_2_cap_72":
        ta = min(low_tm - 2.0, 72.0)
    elif rule == "min_tm_minus_5":
        ta = max(45.0, low_tm - 5.0)
    elif rule == "primestar_55_or_60":
        ta = 60.0 if low_tm >= 60.0 else 55.0
    else:
        ta = max(45.0, min(low_tm - 3.0, 72.0))
    ta = round(ta, 1)

    oligo_nm = c.oligo_nm if c.oligo_nm != 50.0 else prof.get("default_oligo_nm", c.oligo_nm)
    curve = []
    for delta in (-6.0, -3.0, 0.0, 3.0, 6.0):
        t_eval = round(ta + delta, 1)
        tf = _bound_fraction(f_info["delta_h_kcal_mol"], f_info["delta_s_cal_mol_k"], oligo_nm, t_eval)
        tr = _bound_fraction(r_info["delta_h_kcal_mol"], r_info["delta_s_cal_mol_k"], oligo_nm, t_eval)
        curve.append({
            "temp_c": t_eval,
            "bound_fraction_forward": tf,
            "bound_fraction_reverse": tr,
            "effective_pair_binding": round(tf * tr, 4),
        })

    at_ta = curve[2]
    delta_tm = round(abs(f_tm - r_tm), 3)
    # Competing structure penalty at Ta
    cond_ta = conditions_kwargs(c, temp_c=ta)
    f_hp = safe_calc_hairpin(forward, **cond_ta)
    r_hp = safe_calc_hairpin(reverse, **cond_ta)
    het = safe_calc_heterodimer(forward, reverse, **cond_ta)
    f_hp_dg = (f_hp.dg / 1000.0) if f_hp.structure_found else 0.0
    r_hp_dg = (r_hp.dg / 1000.0) if r_hp.structure_found else 0.0
    het_dg = (het.dg / 1000.0) if het.structure_found else 0.0

    struct_pen = (
        max(0.0, -f_hp_dg - 2.0) * 4.5
        + max(0.0, -r_hp_dg - 2.0) * 4.5
        + max(0.0, -het_dg - 4.0) * 5.0
    )
    eff_index = round(max(0.0, min(100.0, 100.0 * (0.25 + 0.75 * at_ta["effective_pair_binding"]) - max(0.0, delta_tm - 2.0) * 4.0 - struct_pen)), 1)
    ext_s = max(15, math.ceil((amplicon_length_bp / 1000.0) * prof["extension_s_per_kb"]))
    return {
        "polymerase": c.polymerase,
        "polymerase_name": prof["display_name"],
        "tm_model": prof["tm_model"],
        "forward_tm_c": f_tm,
        "reverse_tm_c": r_tm,
        "standard_forward_tm_c": f_info["standard_tm_c"],
        "standard_reverse_tm_c": r_info["standard_tm_c"],
        "buffer_tm_shift_c": round(0.5 * (f_info["buffer_tm_shift_c"] + r_info["buffer_tm_shift_c"]), 3),
        "delta_tm_c": delta_tm,
        "recommended_anneal_tm_c": ta,
        "annealing_rule": rule,
        "two_step_pcr": ta >= prof["extension_c"] - 1.0,
        "extension_temp_c": prof["extension_c"],
        "extension_time_s": ext_s,
        "competing_structures_at_ta": {
            "forward_hairpin_dg_kcal_mol": round(f_hp_dg, 3),
            "reverse_hairpin_dg_kcal_mol": round(r_hp_dg, 3),
            "heterodimer_dg_kcal_mol": round(het_dg, 3),
        },
        "annealing_curve": curve,
        "estimated_efficiency_index": eff_index,
        "notes": prof["notes"],
    }


def safe_calc_tm(seq: str, **cond) -> float:
    """Compute oligonucleotide melting temperature via Primer3-py (handling long oligos safely)."""
    bindings = _require_primer3_bindings()
    return float(bindings.calc_tm(seq, **cond))


def safe_calc_hairpin(seq: str, **cond):
    """Run Primer3 calc_hairpin for <=60 bp, and full-chain DNA MFE folding (with optional window check) when >60 bp."""
    if len(seq) <= 60:
        bindings = _require_primer3_bindings()
        return bindings.calc_hairpin(seq, **cond)

    # 1. Full-chain DNA MFE folding (pure Python/NumPy Zuker DP; works even without primer3-py!).
    full_fold = fold_dna_mfe(
        seq,
        mv_conc=float(cond.get("mv_conc", 50.0)),
        dv_conc=float(cond.get("dv_conc", 1.5)),
        dntp_conc=float(cond.get("dntp_conc", 0.6)),
        temp_c=float(cond.get("temp_c", 37.0)),
    )
    # 2. Optional compatibility sliding-window Primer3 check when primer3-py is installed.
    try:
        bindings = _require_primer3_bindings()
    except OptionalEngineUnavailableError:
        return full_fold
    starts = list(range(0, len(seq) - 60, 15))
    if not starts or starts[-1] != len(seq) - 60:
        starts.append(len(seq) - 60)
    win_best = None
    for start in starts:
        win_best = _prefer_stronger_thermo(win_best, bindings.calc_hairpin(seq[start:start + 60], **cond))

    if win_best is not None and win_best.structure_found and (not full_fold.structure_found or win_best.dg < full_fold.dg - 250.0):
        return FullChainThermoResult(
            structure_found=True,
            tm=round(float(win_best.tm), 3),
            dg=round(float(win_best.dg), 2),
            dh=round(float(win_best.dh), 2),
            ds=round(float(win_best.ds), 3),
            ascii_structure=win_best.ascii_structure,
            dot_bracket=full_fold.dot_bracket,
            base_pairs=full_fold.base_pairs,
            max_pair_span_bp=full_fold.max_pair_span_bp,
            method="full_chain_zuker_plus_primer3_local_v1",
            full_chain=True,
        )
    return full_fold


def safe_calc_homodimer(seq: str, **cond):
    """Run Primer3 calc_homodimer for <=60 bp, and full-chain duplex MFE + optional windowed check when >60 bp."""
    if len(seq) <= 60:
        bindings = _require_primer3_bindings()
        return bindings.calc_homodimer(seq, **cond)
    full_dup = calc_full_chain_duplex_mfe(
        seq,
        seq,
        mv_conc=float(cond.get("mv_conc", 50.0)),
        dv_conc=float(cond.get("dv_conc", 1.5)),
        dntp_conc=float(cond.get("dntp_conc", 0.6)),
        dna_conc=float(cond.get("dna_conc", 50.0)),
        temp_c=float(cond.get("temp_c", 37.0)),
    )
    try:
        bindings = _require_primer3_bindings()
    except OptionalEngineUnavailableError:
        return full_dup
    windows = [seq[-60:], seq[:60]]
    if len(seq) > 100:
        mid = (len(seq) - 60) // 2
        windows.append(seq[mid:mid + 60])
    win_best = None
    for win in windows:
        win_best = _prefer_stronger_thermo(win_best, bindings.calc_heterodimer(win, seq, **cond))
    if win_best is not None and win_best.structure_found and (not full_dup.structure_found or win_best.dg < full_dup.dg):
        return FullChainThermoResult(
            structure_found=True,
            tm=round(float(win_best.tm), 3),
            dg=round(float(win_best.dg), 2),
            dh=round(float(win_best.dh), 2),
            ds=round(float(win_best.ds), 3),
            ascii_structure=win_best.ascii_structure,
            method="full_chain_duplex_plus_primer3_v1",
            full_chain=True,
        )
    return full_dup


def safe_calc_heterodimer(seq1: str, seq2: str, **cond):
    """Run Primer3 calc_heterodimer safely, using full-chain duplex MFE + optional window check when both >60 bp."""
    if len(seq1) <= 60 or len(seq2) <= 60:
        bindings = _require_primer3_bindings()
        return bindings.calc_heterodimer(seq1, seq2, **cond)
    full_dup = calc_full_chain_duplex_mfe(
        seq1,
        seq2,
        mv_conc=float(cond.get("mv_conc", 50.0)),
        dv_conc=float(cond.get("dv_conc", 1.5)),
        dntp_conc=float(cond.get("dntp_conc", 0.6)),
        dna_conc=float(cond.get("dna_conc", 50.0)),
        temp_c=float(cond.get("temp_c", 37.0)),
    )
    try:
        bindings = _require_primer3_bindings()
    except OptionalEngineUnavailableError:
        return full_dup
    win_best = None
    for a, b in ((seq1[-60:], seq2), (seq1, seq2[-60:]), (seq1[:60], seq2), (seq1, seq2[:60])):
        win_best = _prefer_stronger_thermo(win_best, bindings.calc_heterodimer(a, b, **cond))
    if win_best is not None and win_best.structure_found and (not full_dup.structure_found or win_best.dg < full_dup.dg):
        return FullChainThermoResult(
            structure_found=True,
            tm=round(float(win_best.tm), 3),
            dg=round(float(win_best.dg), 2),
            dh=round(float(win_best.dh), 2),
            ds=round(float(win_best.ds), 3),
            ascii_structure=win_best.ascii_structure,
            method="full_chain_duplex_plus_primer3_v1",
            full_chain=True,
        )
    return full_dup


def safe_calc_end_stability(seq1: str, seq2: str, **cond):
    """Run Primer3 calc_end_stability safely even when both oligos exceed 60 bp (preserving seq1 3' end)."""
    bindings = _require_primer3_bindings()
    if len(seq1) <= 60 or len(seq2) <= 60:
        return bindings.calc_end_stability(seq1, seq2, **cond)
    return bindings.calc_end_stability(seq1[-60:], seq2, **cond)


def calc_terminal_duplex_dg(
    mer: str,
    *,
    temp_c: float = 37.0,
    conditions: Conditions | None = None,
) -> float:
    """Compute SantaLucia (2004) salt-corrected ΔG (kcal/mol) for a perfectly paired short duplex (4–25 nt).

    Used for LAMP 5'/3' terminal stability (PrimerExplorer <= -4.0 kcal/mol rule) and siRNA 5' thermodynamic
    asymmetry (RISC guide-strand bias ΔΔG).
    """
    s = mer.upper().replace("U", "T")
    if len(s) < 2 or not re.fullmatch(r"[ACGT]+", s):
        return 0.0
    c = conditions or Conditions()
    dh, ds = _nn_dh_ds(s, table=_SL04_NN, breslauer=False)
    na_m = _effective_na_molar(c.monovalent_mm, c.divalent_mm, c.dntp_mm)
    ds_salt = ds + 0.368 * (len(s) - 1) * math.log(na_m)
    temp_k = temp_c + 273.15
    dg = dh - temp_k * (ds_salt / 1000.0)
    return round(dg, 3)


def calc_hybridization_dg(
    seq1: str,
    seq2_5to3: str,
    *,
    temp_c: float = 37.0,
    conditions: Conditions | None = None,
) -> dict[str, Any]:
    """Evaluate intermolecular hybridization ΔG (kcal/mol) and Tm between two nucleic acid strands via thermo."""
    s1 = seq1.upper().replace("U", "T")
    s2 = seq2_5to3.upper().replace("U", "T")
    if not s1 or not s2 or not re.fullmatch(r"[ACGT]+", s1) or not re.fullmatch(r"[ACGT]+", s2):
        return {"structure_found": False, "delta_g_kcal_mol": 0.0, "tm_c": 0.0, "ascii_structure": None}
    cond = conditions_kwargs(conditions, temp_c=temp_c)
    res = safe_calc_heterodimer(s1, s2, output_structure=True, **cond)
    found = bool(res.structure_found)
    return {
        "structure_found": found,
        "delta_g_kcal_mol": round(float(res.dg) / 1000.0, 3) if found else 0.0,
        "tm_c": round(float(res.tm), 2) if found else 0.0,
        "ascii_structure": getattr(res, "ascii_structure", None),
    }


def scan_template_secondary_structures(
    sequence: str,
    *,
    conditions: Conditions | None = None,
    window_bp: int = 60,
    step_bp: int = 15,
    temp_c: float = 55.0,
    dg_threshold_kcal_mol: float = -4.5,
    tm_threshold_c: float = 55.0,
    max_scan_bp: int = 50_000,
) -> dict:
    """Scan template single-strand windows for stable local hairpins to exclude before primer picking."""
    seq = sequence.upper()
    n = len(seq)
    c = conditions or Conditions()
    cond = conditions_kwargs(c, temp_c=temp_c)
    win = min(max(24, window_bp), n)
    step = max(5, step_bp)
    scan_limit = min(n, max_scan_bp)

    raw_hits: list[dict] = []
    if scan_limit >= 24:
        starts = list(range(0, scan_limit - win + 1, step))
        if not starts or starts[-1] != scan_limit - win:
            starts.append(scan_limit - win)
        for st in starts:
            seg = seq[st:st + win]
            if not re.fullmatch(r"[ACGT]+", seg):
                continue
            hp = safe_calc_hairpin(seg, output_structure=True, **cond)
            if not hp.structure_found:
                continue
            dg_kcal = round(float(hp.dg) / 1000.0, 3)
            tm_val = round(float(hp.tm), 2)
            if dg_kcal <= dg_threshold_kcal_mol or (tm_val >= tm_threshold_c and dg_kcal <= -2.5):
                raw_hits.append({
                    "start": st,
                    "end": st + win,
                    "delta_g_kcal_mol": dg_kcal,
                    "tm_c": tm_val,
                    "sequence_snippet": seg[:30],
                    "structure": hp.ascii_structure,
                })

    # Merge overlapping or adjacent folded windows into clean non-overlapping exclusion intervals.
    merged: list[dict] = []
    for hit in raw_hits:
        if merged and hit["start"] <= merged[-1]["end"]:
            prev = merged[-1]
            prev["end"] = max(prev["end"], hit["end"])
            prev["length_bp"] = prev["end"] - prev["start"]
            if hit["delta_g_kcal_mol"] < prev["min_delta_g_kcal_mol"]:
                prev["min_delta_g_kcal_mol"] = hit["delta_g_kcal_mol"]
                prev["max_tm_c"] = max(prev["max_tm_c"], hit["tm_c"])
                prev["worst_window_start"] = hit["start"]
                prev["structure"] = hit["structure"]
            else:
                prev["max_tm_c"] = max(prev["max_tm_c"], hit["tm_c"])
        else:
            merged.append({
                "start": hit["start"],
                "end": hit["end"],
                "length_bp": hit["end"] - hit["start"],
                "min_delta_g_kcal_mol": hit["delta_g_kcal_mol"],
                "max_tm_c": hit["tm_c"],
                "worst_window_start": hit["start"],
                "structure": hit["structure"],
            })

    covered_bp = sum(r["length_bp"] for r in merged)
    return {
        "method": "template_secondary_structure_scan_v1",
        "template_length_bp": n,
        "scanned_bp": scan_limit,
        "window_bp": win,
        "step_bp": step,
        "temperature_c": temp_c,
        "dg_threshold_kcal_mol": dg_threshold_kcal_mol,
        "tm_threshold_c": tm_threshold_c,
        "region_count": len(merged),
        "total_folded_bp": covered_bp,
        "folded_fraction": round(covered_bp / n, 4) if n else 0.0,
        "regions": merged,
    }


def score_primer_binding_risk(
    primer_5to3: str,
    target_5to3: str,
    conditions: Conditions | None = None,
) -> dict:
    """Evaluate 3'-end mismatch positions, G:T wobbles, calc_end_stability ΔG, and extension risk."""
    p = primer_5to3.upper()
    t = target_5to3.upper()
    cond = conditions_kwargs(conditions, temp_c=37.0)
    length = min(len(p), len(t))
    match_chars = []
    mm_positions_from_3p: list[int] = []
    wobble_positions_from_3p: list[int] = []
    total_mm = 0
    gaps = 0
    for idx in range(length):
        pb, tb = p[idx], t[idx]
        dist_3p = length - idx  # 1 = terminal 3' base
        if pb == "-" or tb == "-":
            gaps += 1
            match_chars.append(" ")
            if dist_3p <= 5:
                mm_positions_from_3p.append(dist_3p)
        elif pb == tb and pb in "ACGT":
            match_chars.append("|")
        elif is_gt_wobble(pb, tb):
            total_mm += 1
            match_chars.append(":")
            wobble_positions_from_3p.append(dist_3p)
            if dist_3p <= 5:
                mm_positions_from_3p.append(dist_3p)
        else:
            total_mm += 1
            match_chars.append(".")
            if dist_3p <= 5:
                mm_positions_from_3p.append(dist_3p)

    match_line = "".join(match_chars)
    alignment_string = f"5'-{p}-3'\n   {match_line}\n5'-{t}-3'"

    # Compute 3'-end thermodynamic stability against the complementary template strand (5'->3' antisense).
    p_clean = re.sub(r"[^ACGT]", "", p)
    t_clean = re.sub(r"[^ACGT]", "", t)
    end_dg_kcal: float | None = None
    end_tm_c: float | None = None
    if len(p_clean) >= 5 and len(t_clean) >= 5:
        try:
            antisense_5to3 = reverse_complement(t_clean)
            end_res = safe_calc_end_stability(p_clean, antisense_5to3, **cond)
            if end_res.structure_found:
                end_dg_kcal = round(end_res.dg / 1000.0, 3)
                end_tm_c = round(end_res.tm, 3)
            else:
                end_dg_kcal = 0.0
                end_tm_c = 0.0
        except ImportError:
            pass

    mm_3p_5nt = len(mm_positions_from_3p)
    mm_3p_3nt = sum(1 for pos in mm_positions_from_3p if pos <= 3)
    terminal_mm = 1 in mm_positions_from_3p
    terminal_wobble = 1 in wobble_positions_from_3p
    dg_val = end_dg_kcal if end_dg_kcal is not None else -8.0

    low_risk = (
        (gaps > 0 and any(pos <= 5 for pos in mm_positions_from_3p))
        or (terminal_mm and not terminal_wobble)
        or (mm_3p_5nt >= 2 and not all(pos in wobble_positions_from_3p for pos in mm_positions_from_3p))
        or dg_val > -4.0
    )
    med_risk = (
        (terminal_wobble and mm_3p_5nt == 1 and dg_val <= -6.0 and total_mm <= 2)
        or (mm_3p_5nt <= 1 and total_mm <= 3 and dg_val <= -5.0)
    )
    if low_risk:
        risk = "low"
    elif mm_3p_3nt == 0 and total_mm <= 2 and dg_val <= -6.5:
        risk = "high"
    elif med_risk:
        risk = "medium"
    else:
        risk = "low"

    return {
        "primer_5to3": p,
        "target_5to3": t,
        "match_line": match_line,
        "alignment_string": alignment_string,
        "three_prime_5nt_mismatches": mm_3p_5nt,
        "three_prime_mismatch_positions": sorted(mm_positions_from_3p),
        "wobble_positions_from_3p": sorted(wobble_positions_from_3p),
        "three_prime_end_dg_kcal_mol": end_dg_kcal,
        "three_prime_end_tm_c": end_tm_c,
        "extension_risk": risk,
    }


def predict_amplicon_thermo(amplicon_seq: str, conditions: Conditions | None = None) -> dict:
    """Predict theoretical dsDNA amplicon melt Tm (nearest-neighbor + Owczarzy salt corr) and internal hairpin."""
    from Bio.SeqUtils import MeltingTemp as mt

    seq = amplicon_seq.upper()
    c = conditions or Conditions()
    gc_pct = round(100.0 * (seq.count("G") + seq.count("C")) / len(seq), 2)
    clean_seq = re.sub(r"[^ACGT]", "", seq)
    tm_c: float | None = None
    if len(clean_seq) >= 10:
        # SantaLucia 2004 DNA_NN4 + Owczarzy 2008 Mg/Na correction (saltcorr=7)
        tm_c = round(
            float(
                mt.Tm_NN(
                    clean_seq,
                    nn_table=mt.DNA_NN4,
                    Na=c.monovalent_mm,
                    Mg=c.divalent_mm,
                    dNTPs=c.dntp_mm,
                    dnac1=c.oligo_nm,
                    dnac2=c.oligo_nm,
                    saltcorr=7,
                )
            ),
            2,
        )

    hairpin_info: dict[str, Any] = {"checked": False, "max_hairpin_tm_c": None, "min_hairpin_dg_kcal_mol": None, "hairpin_risk": "low"}
    try:
        from primer3 import bindings

        cond = conditions_kwargs(c, temp_c=60.0)
        if 12 <= len(clean_seq) <= 60:
            hp = bindings.calc_hairpin(clean_seq, **cond)
            hp_tm = round(hp.tm, 2) if hp.structure_found else 0.0
            hp_dg = round(hp.dg / 1000.0, 3) if hp.structure_found else 0.0
        elif len(clean_seq) > 60:
            hp_tm, hp_dg = 0.0, 0.0
            step = 20
            win = 60
            scan_len = min(len(clean_seq), 3000)
            starts = list(range(0, scan_len - win + 1, step))
            if not starts or starts[-1] != scan_len - win:
                starts.append(scan_len - win)
            for start in starts:
                hp = bindings.calc_hairpin(clean_seq[start:start + win], **cond)
                if hp.structure_found:
                    hp_tm = max(hp_tm, round(hp.tm, 2))
                    hp_dg = min(hp_dg, round(hp.dg / 1000.0, 3))
        else:
            hp_tm, hp_dg = 0.0, 0.0
        hp_risk = (
            "high"
            if (hp_dg <= -6.0 or (hp_tm >= 62.0 and hp_dg <= -3.5))
            else "medium"
            if (hp_dg <= -3.0 or (hp_tm >= 52.0 and hp_dg <= -1.5))
            else "low"
        )
        hairpin_info = {
            "checked": True,
            "max_hairpin_tm_c": hp_tm,
            "min_hairpin_dg_kcal_mol": hp_dg,
            "hairpin_risk": hp_risk,
        }
    except ImportError:
        pass

    return {
        "amplicon_length_bp": len(seq),
        "amplicon_gc_percent": gc_pct,
        "amplicon_tm_c": tm_c,
        "amplicon_tm_method": "nearest_neighbor_DNA_NN4_owczarzy_saltcorr7",
        "amplicon_hairpin": hairpin_info,
    }
