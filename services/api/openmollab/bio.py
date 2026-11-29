"""Canonical Layer-0 DNA sequence primitives, oligo biophysics, and strict wire types.

Zero internal package imports. Every module across OpenMolLab must use these single
sources of truth instead of re-implementing complement tables, oligo biophysics, or
strict Pydantic models.
"""
from __future__ import annotations

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

# Complete IUPAC DNA complement map (case-preserving); alignment gap '-' is preserved unchanged.
_IUPAC_COMPLEMENT = str.maketrans(
    "ACGTRYSWKMBDHVNacgtryswkmbdhvn",
    "TGCAYRSWMKVHDBNtgcayrswmkvhdbn",
)

# Exact single-stranded DNA base weights (Da) and nearest-neighbor 260 nm extinction coefficients (L/(mol*cm)).
_BASE_MW = {"A": 313.21, "C": 289.18, "G": 329.21, "T": 304.20}
_MONO_EPS = {"A": 15400, "C": 7400, "G": 11500, "T": 8700}
_DI_EPS = {
    "AA": 27400, "AC": 21200, "AG": 25000, "AT": 22800,
    "CA": 21200, "CC": 14600, "CG": 18000, "CT": 15200,
    "GA": 25200, "GC": 17600, "GG": 21600, "GT": 20000,
    "TA": 23400, "TC": 16200, "TG": 19000, "TT": 16800,
}

Oligo = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, min_length=8, max_length=60, pattern=r"^[ACGTacgt]+$"),
]
LongOligo = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, min_length=8, max_length=160, pattern=r"^[ACGTacgt]+$"),
]
OligoTail = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=80, pattern=r"^[ACGTacgt]+$"),
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def reverse_complement(seq: str) -> str:
    """Return the 5'->3' reverse complement of a DNA/IUPAC sequence (preserving case and '-' gaps)."""
    return seq.translate(_IUPAC_COMPLEMENT)[::-1]


def circular_slice(seq: str, start: int, length: int) -> str:
    """Return ``length`` bases starting at ``start % len(seq)``, wrapping around the origin."""
    n = len(seq)
    start = start % n
    if start + length <= n:
        return seq[start:start + length]
    first = seq[start:]
    remaining = length - len(first)
    return first + seq[:remaining]


def is_gt_wobble(primer_base: str, target_sense_base: str) -> bool:
    """Return True if primer base forms a G:T or T:G wobble pair with the antisense template strand.

    When target_sense_base is in the same 5'->3' orientation as the primer, the hybridized
    antisense template carries comp(target_sense_base):
      - primer G with sense A => antisense T => G:T wobble
      - primer T with sense C => antisense G => T:G wobble
    """
    return (primer_base == "G" and target_sense_base == "A") or (primer_base == "T" and target_sense_base == "C")


def oligo_biophysics(seq: str) -> dict:
    """Compute length, GC%, molecular weight (Da), 260 nm extinction coefficient, 3' GC clamp, and max homopolymer."""
    length = len(seq)
    gc_count = seq.count("G") + seq.count("C")
    gc_pct = round(100.0 * gc_count / length, 2)
    mw = round(sum(_BASE_MW[b] for b in seq) - 61.96, 2)
    eps = sum(_DI_EPS[seq[i:i + 2]] for i in range(length - 1)) - sum(_MONO_EPS[seq[i]] for i in range(1, length - 1))
    gc_clamp_3p = sum(b in "GC" for b in seq[-5:])
    max_run = max((len(m.group(0)) for m in re.finditer(r"(A+|C+|G+|T+)", seq)), default=1)
    return {
        "sequence": seq,
        "length_bp": length,
        "gc_percent": gc_pct,
        "molecular_weight_da": mw,
        "extinction_coeff_260": eps,
        "three_prime_gc_in_last_5": gc_clamp_3p,
        "max_homopolymer": max_run,
    }
