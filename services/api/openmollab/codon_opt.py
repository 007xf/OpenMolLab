"""Host-specific global constraint-solving codon optimization (DNA Chisel-style DP + SA) & synthesis check."""
from __future__ import annotations

import math
import random
import re
from typing import Annotated, Literal

import numpy as np
from Bio import Restriction
from Bio.Data import CodonTable
from Bio.Seq import Seq
from pydantic import Field, StringConstraints, model_validator

from .bio import StrictModel, reverse_complement
from .constructs import SequenceSource, save_construct
from .sequence_models import Name
from .sequences import normalized
from .storage import ApiError, sha256
from .thermo import safe_calc_hairpin

AMINO_ACIDS = frozenset("ACDEFGHIKLMNPQRSTVWY*")

_CRYPTIC_MOTIFS = {
    "ecoli": [("cryptic_rbs", "AGGAGG"), ("cryptic_rbs", "GGAGG"), ("chi_site", "GCTGGTGG")],
    "yeast": [("cryptic_polya", "AATAAA"), ("cryptic_polya", "ATTAAA")],
    "human": [("cryptic_polya", "AATAAA"), ("cryptic_polya", "ATTAAA"), ("cryptic_splice_donor", "CAGGTAAGT")],
    "mouse": [("cryptic_polya", "AATAAA"), ("cryptic_polya", "ATTAAA"), ("cryptic_splice_donor", "CAGGTAAGT")],
    "cho": [("cryptic_polya", "AATAAA"), ("cryptic_polya", "ATTAAA"), ("cryptic_splice_donor", "CAGGTAAGT")],
}

# High-expression host codon preference tables (ordered highest -> lowest preference, with relative weights).
HOST_CODONS: dict[str, dict[str, list[tuple[str, float]]]] = {
    "ecoli": {
        "A": [("GCG", 1.0), ("GCC", 0.76), ("GCA", 0.61), ("GCT", 0.46)],
        "C": [("TGC", 1.0), ("TGT", 0.80)],
        "D": [("GAT", 1.0), ("GAC", 0.59)],
        "E": [("GAA", 1.0), ("GAG", 0.45)],
        "F": [("TTT", 1.0), ("TTC", 0.74)],
        "G": [("GGC", 1.0), ("GGT", 0.84), ("GGG", 0.37), ("GGA", 0.27)],
        "H": [("CAT", 1.0), ("CAC", 0.75)],
        "I": [("ATT", 1.0), ("ATC", 0.83), ("ATA", 0.14)],
        "K": [("AAA", 1.0), ("AAG", 0.31)],
        "L": [("CTG", 1.0), ("TTA", 0.26), ("TTG", 0.26), ("CTT", 0.21), ("CTC", 0.21), ("CTA", 0.07)],
        "M": [("ATG", 1.0)],
        "N": [("AAC", 1.0), ("AAT", 0.82)],
        "P": [("CCG", 1.0), ("CCA", 0.36), ("CCT", 0.30), ("CCC", 0.24)],
        "Q": [("CAG", 1.0), ("CAA", 0.53)],
        "R": [("CGT", 1.0), ("CGC", 0.96), ("CGG", 0.26), ("CGA", 0.17), ("AGA", 0.10), ("AGG", 0.06)],
        "S": [("AGC", 1.0), ("TCT", 0.85), ("TCC", 0.83), ("TCG", 0.81), ("AGT", 0.78), ("TCA", 0.68)],
        "T": [("ACC", 1.0), ("ACG", 0.61), ("ACT", 0.38), ("ACA", 0.30)],
        "V": [("GTG", 1.0), ("GTT", 0.70), ("GTC", 0.58), ("GTA", 0.41)],
        "W": [("TGG", 1.0)],
        "Y": [("TAT", 1.0), ("TAC", 0.75)],
        "*": [("TAA", 1.0), ("TGA", 0.47), ("TAG", 0.10)],
    },
    "yeast": {
        "A": [("GCT", 1.0), ("GCC", 0.59), ("GCA", 0.76), ("GCG", 0.29)],
        "C": [("TGT", 1.0), ("TGC", 0.59)],
        "D": [("GAT", 1.0), ("GAC", 0.54)],
        "E": [("GAA", 1.0), ("GAG", 0.42)],
        "F": [("TTT", 1.0), ("TTC", 0.70)],
        "G": [("GGT", 1.0), ("GGA", 0.46), ("GGC", 0.41), ("GGG", 0.25)],
        "H": [("CAT", 1.0), ("CAC", 0.57)],
        "I": [("ATT", 1.0), ("ATC", 0.57), ("ATA", 0.59)],
        "K": [("AAA", 1.0), ("AAG", 0.74)],
        "L": [("TTG", 1.0), ("TTA", 0.96), ("CTA", 0.49), ("CTT", 0.45), ("CTG", 0.39), ("CTC", 0.20)],
        "M": [("ATG", 1.0)],
        "N": [("AAT", 1.0), ("AAC", 0.70)],
        "P": [("CCA", 1.0), ("CCT", 0.74), ("CCC", 0.37), ("CCG", 0.29)],
        "Q": [("CAA", 1.0), ("CAG", 0.44)],
        "R": [("AGA", 1.0), ("AGG", 0.43), ("CGT", 0.30), ("CGA", 0.14), ("CGC", 0.12), ("CGG", 0.08)],
        "S": [("TCT", 1.0), ("TCA", 0.79), ("TCC", 0.60), ("AGT", 0.60), ("AGC", 0.41), ("TCG", 0.36)],
        "T": [("ACT", 1.0), ("ACA", 0.88), ("ACC", 0.62), ("ACG", 0.39)],
        "V": [("GTT", 1.0), ("GTC", 0.53), ("GTA", 0.53), ("GTG", 0.49)],
        "W": [("TGG", 1.0)],
        "Y": [("TAT", 1.0), ("TAC", 0.79)],
        "*": [("TAA", 1.0), ("TGA", 0.63), ("TAG", 0.45)],
    },
    "human": {
        "A": [("GCC", 1.0), ("GCT", 0.66), ("GCA", 0.57), ("GCG", 0.26)],
        "C": [("TGC", 1.0), ("TGT", 0.83)],
        "D": [("GAC", 1.0), ("GAT", 0.87)],
        "E": [("GAG", 1.0), ("GAA", 0.73)],
        "F": [("TTC", 1.0), ("TTT", 0.86)],
        "G": [("GGC", 1.0), ("GGG", 0.74), ("GGA", 0.74), ("GGT", 0.48)],
        "H": [("CAC", 1.0), ("CAT", 0.72)],
        "I": [("ATC", 1.0), ("ATT", 0.77), ("ATA", 0.36)],
        "K": [("AAG", 1.0), ("AAA", 0.76)],
        "L": [("CTG", 1.0), ("CTC", 0.49), ("CTT", 0.33), ("TTG", 0.33), ("TTA", 0.19), ("CTA", 0.18)],
        "M": [("ATG", 1.0)],
        "N": [("AAC", 1.0), ("AAT", 0.89)],
        "P": [("CCC", 1.0), ("CCT", 0.89), ("CCA", 0.85), ("CCG", 0.35)],
        "Q": [("CAG", 1.0), ("CAA", 0.36)],
        "R": [("CGG", 1.0), ("AGA", 0.99), ("AGG", 0.99), ("CGC", 0.91), ("CGA", 0.54), ("CGT", 0.39)],
        "S": [("AGC", 1.0), ("TCC", 0.91), ("TCT", 0.78), ("AGT", 0.63), ("TCA", 0.63), ("TCG", 0.23)],
        "T": [("ACC", 1.0), ("ACA", 0.80), ("ACT", 0.69), ("ACG", 0.32)],
        "V": [("GTG", 1.0), ("GTC", 0.52), ("GTT", 0.39), ("GTA", 0.25)],
        "W": [("TGG", 1.0)],
        "Y": [("TAC", 1.0), ("TAT", 0.79)],
        "*": [("TGA", 1.0), ("TAA", 0.63), ("TAG", 0.50)],
    },
    "mouse": {
        "A": [("GCC", 1.0), ("GCT", 0.75), ("GCA", 0.60), ("GCG", 0.24)],
        "C": [("TGC", 1.0), ("TGT", 0.90)],
        "D": [("GAC", 1.0), ("GAT", 0.85)],
        "E": [("GAG", 1.0), ("GAA", 0.69)],
        "F": [("TTC", 1.0), ("TTT", 0.80)],
        "G": [("GGC", 1.0), ("GGA", 0.78), ("GGG", 0.68), ("GGT", 0.55)],
        "H": [("CAC", 1.0), ("CAT", 0.72)],
        "I": [("ATC", 1.0), ("ATT", 0.70), ("ATA", 0.32)],
        "K": [("AAG", 1.0), ("AAA", 0.64)],
        "L": [("CTG", 1.0), ("CTC", 0.51), ("TTG", 0.33), ("CTT", 0.34), ("CTA", 0.20), ("TTA", 0.17)],
        "M": [("ATG", 1.0)],
        "N": [("AAC", 1.0), ("AAT", 0.77)],
        "P": [("CCC", 1.0), ("CCT", 0.97), ("CCA", 0.91), ("CCG", 0.34)],
        "Q": [("CAG", 1.0), ("CAA", 0.34)],
        "R": [("AGA", 1.0), ("AGG", 1.0), ("CGG", 0.92), ("CGC", 0.84), ("CGA", 0.58), ("CGT", 0.43)],
        "S": [("AGC", 1.0), ("TCC", 0.93), ("TCT", 0.83), ("AGT", 0.66), ("TCA", 0.61), ("TCG", 0.22)],
        "T": [("ACC", 1.0), ("ACA", 0.81), ("ACT", 0.71), ("ACG", 0.31)],
        "V": [("GTG", 1.0), ("GTC", 0.54), ("GTT", 0.37), ("GTA", 0.25)],
        "W": [("TGG", 1.0)],
        "Y": [("TAC", 1.0), ("TAT", 0.76)],
        "*": [("TGA", 1.0), ("TAA", 0.56), ("TAG", 0.47)],
    },
    "cho": {
        "A": [("GCC", 1.0), ("GCT", 0.79), ("GCA", 0.62), ("GCG", 0.21)],
        "C": [("TGC", 1.0), ("TGT", 0.86)],
        "D": [("GAC", 1.0), ("GAT", 0.87)],
        "E": [("GAG", 1.0), ("GAA", 0.70)],
        "F": [("TTC", 1.0), ("TTT", 0.86)],
        "G": [("GGC", 1.0), ("GGA", 0.75), ("GGG", 0.67), ("GGT", 0.57)],
        "H": [("CAC", 1.0), ("CAT", 0.76)],
        "I": [("ATC", 1.0), ("ATT", 0.72), ("ATA", 0.31)],
        "K": [("AAG", 1.0), ("AAA", 0.66)],
        "L": [("CTG", 1.0), ("CTC", 0.49), ("TTG", 0.35), ("CTT", 0.35), ("CTA", 0.19), ("TTA", 0.16)],
        "M": [("ATG", 1.0)],
        "N": [("AAC", 1.0), ("AAT", 0.78)],
        "P": [("CCC", 1.0), ("CCT", 0.96), ("CCA", 0.88), ("CCG", 0.29)],
        "Q": [("CAG", 1.0), ("CAA", 0.35)],
        "R": [("AGA", 1.0), ("AGG", 0.96), ("CGG", 0.88), ("CGC", 0.84), ("CGA", 0.60), ("CGT", 0.47)],
        "S": [("AGC", 1.0), ("TCC", 0.91), ("TCT", 0.85), ("AGT", 0.64), ("TCA", 0.62), ("TCG", 0.20)],
        "T": [("ACC", 1.0), ("ACA", 0.78), ("ACT", 0.71), ("ACG", 0.28)],
        "V": [("GTG", 1.0), ("GTC", 0.53), ("GTT", 0.38), ("GTA", 0.25)],
        "W": [("TGG", 1.0)],
        "Y": [("TAC", 1.0), ("TAT", 0.76)],
        "*": [("TGA", 1.0), ("TAA", 0.64), ("TAG", 0.48)],
    },
}


class CodonOptimizeInput(StrictModel):
    protein_sequence: str | None = Field(default=None, min_length=1, max_length=20000)
    dna_cds: str | None = Field(default=None, min_length=3, max_length=60000)
    host: Literal["ecoli", "yeast", "human", "mouse", "cho"] = "ecoli"
    genetic_code: int = Field(default=1, ge=1, le=33)
    avoid_enzymes: list[str] = Field(default_factory=list, max_length=30)
    avoid_motifs: list[Annotated[str, StringConstraints(min_length=4, max_length=30, pattern=r"^[ACGTacgt]+$")]] = Field(
        default_factory=list, max_length=20
    )
    max_homopolymer: int = Field(default=5, ge=3, le=10)
    target_gc_min: float = Field(default=45.0, ge=20.0, le=80.0)
    target_gc_max: float = Field(default=55.0, ge=20.0, le=80.0)
    gc_window_bp: int = Field(default=50, ge=24, le=120)
    optimize_five_prime_hairpin: bool = True
    five_prime_window_nt: int = Field(default=42, ge=24, le=60)
    avoid_cryptic_motifs: bool = True
    avoid_repeats: bool = True
    include_stop: bool = False
    solver: Literal["dp_sa", "greedy"] = "dp_sa"
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    sa_iterations: int = Field(default=450, ge=50, le=4000)
    save_to_project_id: str | None = None
    construct_name: Name | None = None

    @model_validator(mode="after")
    def check_input(self):
        if (self.protein_sequence is None) == (self.dna_cds is None):
            raise ValueError("Provide either protein_sequence or dna_cds")
        if self.target_gc_min > self.target_gc_max:
            raise ValueError("target_gc_min cannot exceed target_gc_max")
        return self


class SynthesisCheckInput(SequenceSource):
    window_bp: int = Field(default=50, ge=20, le=200)
    gc_window_min: float = Field(default=25.0, ge=0.0, le=50.0)
    gc_window_max: float = Field(default=70.0, ge=50.0, le=100.0)
    max_homopolymer_gc: int = Field(default=5, ge=3, le=12)
    max_homopolymer_at: int = Field(default=7, ge=4, le=16)
    min_direct_repeat_bp: int = Field(default=15, ge=8, le=50)
    min_inverted_repeat_bp: int = Field(default=12, ge=8, le=50)
    check_hairpins: bool = True


_DNA_2BIT_LUT = np.full(256, 255, dtype=np.uint8)
_DNA_2BIT_LUT[ord("A")] = 0
_DNA_2BIT_LUT[ord("C")] = 1
_DNA_2BIT_LUT[ord("G")] = 2
_DNA_2BIT_LUT[ord("T")] = 3


def _encode_acgt_2bit(seq: str) -> np.ndarray | None:
    """Encode a pure ACGT string into uint8 values 0..3 using a single vectorized C lookup."""
    if not seq.isascii():
        return None
    arr = _DNA_2BIT_LUT[np.frombuffer(seq.encode("ascii"), dtype=np.uint8)]
    if int(arr.max()) > 3:
        return None
    return arr


def _rolling_kmer_codes(vals: np.ndarray, k: int) -> np.ndarray:
    """Compute all 2-bit packed uint64 k-mers (k <= 31) in O(k) vectorized NumPy ops."""
    m = vals.size - k + 1
    vals64 = vals.astype(np.uint64)
    codes = vals64[:m].copy()
    for offset in range(1, k):
        codes <<= np.uint64(2)
        codes |= vals64[offset : offset + m]
    return codes


def _rolling_rc_kmer_codes(vals: np.ndarray, k: int) -> np.ndarray:
    """Compute all 2-bit packed uint64 reverse-complement k-mers (k <= 31) in O(k) NumPy ops."""
    m = vals.size - k + 1
    comp64 = (np.uint8(3) - vals).astype(np.uint64)
    codes = comp64[k - 1 : k - 1 + m].copy()
    for offset in range(k - 2, -1, -1):
        codes <<= np.uint64(2)
        codes |= comp64[offset : offset + m]
    return codes


def find_repeats(seq: str, *, min_direct: int = 15, min_inverted: int = 12, max_hits: int = 40) -> list[dict]:
    """Detect exact direct repeats and reverse-complement inverted repeats deterministically."""
    n = len(seq)
    issues: list[dict] = []
    vals = _encode_acgt_2bit(seq) if n >= min(min_direct, min_inverted) * 2 else None

    if n >= min_direct * 2:
        k = min_direct
        if vals is not None and k <= 31:
            codes = _rolling_kmer_codes(vals, k)
            order = np.argsort(codes, kind="stable")
            sorted_codes = codes[order]
            dup_mask = sorted_codes[1:] == sorted_codes[:-1]
            if np.any(dup_mask):
                # Map every duplicate position to the earliest (first) index of its identical k-mer group.
                group_starts = np.concatenate(([True], ~dup_mask))
                group_ids = np.cumsum(group_starts) - 1
                first_idx_arr = order[group_starts][group_ids]
                dup_positions = order[1:][dup_mask]
                dup_firsts = first_idx_arr[1:][dup_mask]
                pos_order = np.argsort(dup_positions, kind="stable")
                reported_direct: list[tuple[int, int]] = []
                for idx in pos_order:
                    i = int(dup_positions[idx])
                    first = int(dup_firsts[idx])
                    if i < first + k:
                        continue
                    if any(a <= i < b for a, b in reported_direct):
                        continue
                    ext = k
                    while first + ext < i and i + ext < n and seq[first + ext] == seq[i + ext]:
                        ext += 1
                    reported_direct.append((i, i + ext))
                    sev = "high" if ext >= 20 else "medium"
                    issues.append({
                        "category": "direct_repeat",
                        "severity": sev,
                        "start": i,
                        "end": i + ext,
                        "other_start": first,
                        "other_end": first + ext,
                        "length_bp": ext,
                        "detail": f"{ext} bp exact direct repeat matching [{first}, {first + ext}).",
                        "snippet": seq[i:i + min(ext, 30)],
                        "suggestion": f"Introduce synonymous codon changes within [{i}, {i + ext}) or [{first}, {first + ext}) to break the repeat.",
                    })
                    if len(issues) >= max_hits:
                        return issues
        else:
            seen_kmer: dict[str, int] = {}
            reported_direct_fb: list[tuple[int, int]] = []
            for i in range(n - k + 1):
                kmer = seq[i:i + k]
                if kmer in seen_kmer:
                    first = seen_kmer[kmer]
                    if i < first + k:
                        continue
                    if any(a <= i < b for a, b in reported_direct_fb):
                        continue
                    ext = k
                    while first + ext < i and i + ext < n and seq[first + ext] == seq[i + ext]:
                        ext += 1
                    reported_direct_fb.append((i, i + ext))
                    sev = "high" if ext >= 20 else "medium"
                    issues.append({
                        "category": "direct_repeat",
                        "severity": sev,
                        "start": i,
                        "end": i + ext,
                        "other_start": first,
                        "other_end": first + ext,
                        "length_bp": ext,
                        "detail": f"{ext} bp exact direct repeat matching [{first}, {first + ext}).",
                        "snippet": seq[i:i + min(ext, 30)],
                        "suggestion": f"Introduce synonymous codon changes within [{i}, {i + ext}) or [{first}, {first + ext}) to break the repeat.",
                    })
                    if len(issues) >= max_hits:
                        return issues
                else:
                    seen_kmer[kmer] = i

    if n >= min_inverted * 2:
        k = min_inverted
        comp = {"A": "T", "T": "A", "C": "G", "G": "C"}
        if vals is not None and k <= 31:
            fwd_codes = _rolling_kmer_codes(vals, k)
            rc_codes = _rolling_rc_kmer_codes(vals, k)
            order = np.argsort(fwd_codes, kind="stable")
            sorted_fwd = fwd_codes[order]
            uniq_mask = np.concatenate(([True], sorted_fwd[1:] != sorted_fwd[:-1]))
            uniq_codes = sorted_fwd[uniq_mask]
            min_pos = order[uniq_mask]
            loc = np.searchsorted(uniq_codes, rc_codes)
            in_bounds = loc < uniq_codes.size
            safe_loc = np.minimum(loc, max(0, uniq_codes.size - 1))
            matched = in_bounds & (uniq_codes[safe_loc] == rc_codes)
            match_indices = np.nonzero(matched)[0]
            reported_inv: list[tuple[int, int]] = []
            for idx_val in match_indices:
                i = int(idx_val)
                first = int(min_pos[loc[i]])
                if i < first + k:
                    continue
                if any(a <= i < b for a, b in reported_inv):
                    continue
                ext = k
                left_start = first
                left_end = first + k
                while left_start > 0 and i + ext < n and seq[i + ext] == comp.get(seq[left_start - 1], ""):
                    left_start -= 1
                    ext += 1
                reported_inv.append((i, i + ext))
                sev = "high" if ext >= 16 or (i - left_end) <= 30 else "medium"
                issues.append({
                    "category": "inverted_repeat",
                    "severity": sev,
                    "start": i,
                    "end": i + ext,
                    "other_start": left_start,
                    "other_end": left_end,
                    "length_bp": ext,
                    "detail": f"{ext} bp inverted repeat complementary to [{left_start}, {left_end}) (hairpin/recombination risk).",
                    "snippet": seq[i:i + min(ext, 30)],
                    "suggestion": f"Disrupt inverted symmetry at [{i}, {i + ext}) with synonymous substitutions.",
                })
                if len(issues) >= max_hits:
                    return issues
        else:
            rc_index: dict[str, int] = {}
            reported_inv_fb: list[tuple[int, int]] = []
            for i in range(n - k + 1):
                kmer = seq[i:i + k]
                rc = reverse_complement(kmer)
                if rc in rc_index:
                    first = rc_index[rc]
                    if i < first + k:
                        continue
                    if any(a <= i < b for a, b in reported_inv_fb):
                        continue
                    ext = k
                    left_start = first
                    left_end = first + k
                    while left_start > 0 and i + ext < n and seq[i + ext] == comp.get(seq[left_start - 1], ""):
                        left_start -= 1
                        ext += 1
                    reported_inv_fb.append((i, i + ext))
                    sev = "high" if ext >= 16 or (i - left_end) <= 30 else "medium"
                    issues.append({
                        "category": "inverted_repeat",
                        "severity": sev,
                        "start": i,
                        "end": i + ext,
                        "other_start": left_start,
                        "other_end": left_end,
                        "length_bp": ext,
                        "detail": f"{ext} bp inverted repeat complementary to [{left_start}, {left_end}) (hairpin/recombination risk).",
                        "snippet": seq[i:i + min(ext, 30)],
                        "suggestion": f"Disrupt inverted symmetry at [{i}, {i + ext}) with synonymous substitutions.",
                    })
                    if len(issues) >= max_hits:
                        return issues
                rc_index.setdefault(kmer, i)
    return issues


def check_synthesis_complexity(
    sequence: str,
    *,
    window_bp: int = 50,
    gc_window_min: float = 25.0,
    gc_window_max: float = 70.0,
    max_homopolymer_gc: int = 5,
    max_homopolymer_at: int = 7,
    min_direct_repeat_bp: int = 15,
    min_inverted_repeat_bp: int = 12,
    check_hairpins: bool = True,
) -> dict:
    """IDT/Twist-style local gene synthesis complexity self-check with actionable coordinate suggestions."""
    seq = normalized(sequence)
    n = len(seq)
    issues: list[dict] = []

    acgt = sum(seq.count(b) for b in "ACGT")
    overall_gc = round(100.0 * (seq.count("G") + seq.count("C")) / acgt, 2) if acgt else 0.0
    if overall_gc < 30.0 or overall_gc > 65.0:
        issues.append({
            "category": "overall_gc_extreme",
            "severity": "high" if (overall_gc < 25.0 or overall_gc > 70.0) else "medium",
            "start": 0,
            "end": n,
            "detail": f"Overall GC content is {overall_gc:.1f}% (recommended synthesis range 30%–65%).",
            "snippet": seq[:24],
            "suggestion": "Re-optimize codon usage toward 45%–55% GC across the coding sequence.",
        })

    win = min(window_bp, n)
    step = max(5, win // 5)
    win_gcs: list[float] = []
    flagged_gc_end = -1
    for i in range(0, max(1, n - win + 1), step):
        seg = seq[i:i + win]
        gc = 100.0 * (seg.count("G") + seg.count("C")) / len(seg)
        win_gcs.append(gc)
        if i < flagged_gc_end:
            continue
        if gc > gc_window_max or gc < gc_window_min:
            direction = "high" if gc > gc_window_max else "low"
            issues.append({
                "category": "extreme_gc_window",
                "severity": "high",
                "start": i,
                "end": i + len(seg),
                "gc_percent": round(gc, 2),
                "detail": f"{len(seg)} bp window [{i}, {i + len(seg)}) has {direction} GC ({gc:.1f}%).",
                "snippet": seg[:28],
                "suggestion": f"Adjust codons inside [{i}, {i + len(seg)}) to bring local GC inside {gc_window_min:.0f}%–{gc_window_max:.0f}%.",
            })
            flagged_gc_end = i + len(seg)
        elif gc > 65.0 or gc < 30.0:
            direction = "elevated" if gc > 65.0 else "depressed"
            issues.append({
                "category": "extreme_gc_window",
                "severity": "medium",
                "start": i,
                "end": i + len(seg),
                "gc_percent": round(gc, 2),
                "detail": f"{len(seg)} bp window [{i}, {i + len(seg)}) has {direction} GC ({gc:.1f}%).",
                "snippet": seg[:28],
                "suggestion": f"Balance GC content in [{i}, {i + len(seg)}) toward 45%–55% if synthesis vendor flags complexity.",
            })
            flagged_gc_end = i + len(seg)
        elif gc < 35.0:
            issues.append({
                "category": "extreme_gc_window",
                "severity": "low",
                "start": i,
                "end": i + len(seg),
                "gc_percent": round(gc, 2),
                "detail": f"{len(seg)} bp window [{i}, {i + len(seg)}) has slightly low GC ({gc:.1f}%).",
                "snippet": seg[:28],
                "suggestion": f"Optionally raise local GC in [{i}, {i + len(seg)}) via codon optimization.",
            })
            flagged_gc_end = i + len(seg)

    if n >= 60:
        for label, s, e in (("5'_terminus", 0, 30), ("3'_terminus", n - 30, n)):
            seg = seq[s:e]
            t_gc = 100.0 * (seg.count("G") + seg.count("C")) / len(seg)
            if t_gc > 72.0 or t_gc < 25.0:
                issues.append({
                    "category": "terminal_gc_extreme",
                    "severity": "medium",
                    "start": s,
                    "end": e,
                    "gc_percent": round(t_gc, 2),
                    "detail": f"{label} [{s}, {e}) has extreme GC ({t_gc:.1f}%), risking fragment PCR/adapter failure.",
                    "snippet": seg,
                    "suggestion": f"Modulate terminal codons or flanking adapter sequence at [{s}, {e}).",
                })

    for m in re.finditer(r"(G+|C+|A+|T+)", seq):
        run_len = len(m.group(0))
        base = m.group(0)[0]
        if base in "GC" and run_len > max_homopolymer_gc:
            issues.append({
                "category": "homopolymer",
                "severity": "high" if run_len >= max_homopolymer_gc + 2 else "medium",
                "start": m.start(),
                "end": m.end(),
                "detail": f"Poly-{base} homopolymer of {run_len} nt at [{m.start()}, {m.end()}).",
                "snippet": m.group(0)[:20],
                "suggestion": f"Break poly-{base} run at [{m.start()}, {m.end()}) using synonymous codons.",
            })
        elif base in "AT" and run_len > max_homopolymer_at:
            issues.append({
                "category": "homopolymer",
                "severity": "high" if run_len >= max_homopolymer_at + 3 else "medium",
                "start": m.start(),
                "end": m.end(),
                "detail": f"Poly-{base} homopolymer of {run_len} nt at [{m.start()}, {m.end()}).",
                "snippet": m.group(0)[:20],
                "suggestion": f"Break poly-{base} run at [{m.start()}, {m.end()}) using synonymous codons.",
            })
    for m in re.finditer(r"(AT|TA|GC|CG|AC|CA|GT|TG|AG|GA|CT|TC)\1{4,}", seq):
        issues.append({
            "category": "dinucleotide_repeat",
            "severity": "medium",
            "start": m.start(),
            "end": m.end(),
            "detail": f"Dinucleotide tandem repeat of {len(m.group(0))} bp at [{m.start()}, {m.end()}).",
            "snippet": m.group(0)[:24],
            "suggestion": f"Interrupt dinucleotide periodicity within [{m.start()}, {m.end()}).",
        })

    if n <= 15_000 and re.fullmatch(r"[ACGT]+", seq):
        issues.extend(find_repeats(seq, min_direct=min_direct_repeat_bp, min_inverted=min_inverted_repeat_bp))

    if check_hairpins and n >= 24 and re.fullmatch(r"[ACGT]+", seq):
        try:
            hp_win = min(60, n)
            hp_step = 20
            flagged_hp_end = -1
            for i in range(0, min(n, 15_000) - hp_win + 1, hp_step):
                if i < flagged_hp_end:
                    continue
                seg = seq[i:i + hp_win]
                hp = safe_calc_hairpin(seg, temp_c=37.0)
                if hp.structure_found:
                    dg_kcal = round(hp.dg / 1000.0, 2)
                    if dg_kcal <= -7.0:
                        sev = "high" if dg_kcal <= -10.0 else "medium"
                        issues.append({
                            "category": "stable_hairpin",
                            "severity": sev,
                            "start": i,
                            "end": i + hp_win,
                            "delta_g_kcal_mol": dg_kcal,
                            "tm_c": round(hp.tm, 2),
                            "detail": f"Stable local hairpin in [{i}, {i + hp_win}) (ΔG={dg_kcal:.2f} kcal/mol, Tm={hp.tm:.1f} °C).",
                            "snippet": seg[:28],
                            "suggestion": f"Swap codons in [{i}, {i + hp_win}) to weaken local stem-loop folding.",
                        })
                        flagged_hp_end = i + hp_win
        except ImportError:
            pass

    sev_weight = {"high": 18, "medium": 7, "low": 2}
    raw_score = sum(sev_weight[item["severity"]] for item in issues)
    complexity_score = min(100, raw_score)
    high_cnt = sum(1 for item in issues if item["severity"] == "high")
    med_cnt = sum(1 for item in issues if item["severity"] == "medium")
    low_cnt = sum(1 for item in issues if item["severity"] == "low")
    if high_cnt >= 2 or (high_cnt >= 1 and complexity_score >= 40) or complexity_score >= 60:
        tier = "high_risk"
    elif high_cnt >= 1 or med_cnt >= 2 or complexity_score >= 22:
        tier = "complex"
    else:
        tier = "standard"

    by_category: dict[str, int] = {}
    for item in issues:
        by_category[item["category"]] = by_category.get(item["category"], 0) + 1

    return {
        "method": "gene_synthesis_complexity_v1",
        "sequence_length_bp": n,
        "sha256": sha256(seq),
        "overall_gc_percent": overall_gc,
        "window_gc_min_percent": round(min(win_gcs), 2) if win_gcs else overall_gc,
        "window_gc_max_percent": round(max(win_gcs), 2) if win_gcs else overall_gc,
        "complexity_score": complexity_score,
        "synthesizability": tier,
        "summary_counts": {
            "total": len(issues),
            "high": high_cnt,
            "medium": med_cnt,
            "low": low_cnt,
            "by_category": by_category,
        },
        "issues": issues,
        "validation": "untested",
    }


def _viterbi_dp_init(
    protein: str,
    host_table: dict[str, list[tuple[str, float]]],
    forbidden_pats: list[str],
    cryptic_pats: list[str],
    *,
    max_homopoly: int,
    gc_mid: float,
    mammalian: bool,
) -> list[str]:
    """Stage 1 (DNA Chisel-style DP): Exact Viterbi DP over codon transitions minimizing pair/motif/GC cost."""
    n = len(protein)
    homopoly_re = re.compile(
        r"(A{" + str(max_homopoly + 1) + r",}|C{" + str(max_homopoly + 1)
        + r",}|G{" + str(max_homopoly + 1) + r",}|T{" + str(max_homopoly + 1) + r",})"
    )
    short_forb = [p for p in forbidden_pats if len(p) <= 6]
    short_cryp = [p for p in cryptic_pats if len(p) <= 6]
    gc_target_per_codon = 3.0 * (gc_mid / 100.0)

    choices = [host_table[aa] for aa in protein]
    # DP score (lower is better): prioritize high host CAI while gently steering GC & avoiding forbidden/cryptic junctions
    prev_costs = [
        -2.6 * math.log(max(w, 0.05)) + 0.22 * abs((c.count("G") + c.count("C")) - gc_target_per_codon)
        for c, w in choices[0]
    ]
    backptr: list[list[int]] = []

    for i in range(1, n):
        prev_cands = choices[i - 1]
        cur_cands = choices[i]
        cur_costs: list[float] = []
        cur_bp: list[int] = []
        for cur_c, cur_w in cur_cands:
            emit = -2.6 * math.log(max(cur_w, 0.05)) + 0.22 * abs((cur_c.count("G") + cur_c.count("C")) - gc_target_per_codon)
            best_val = 1e18
            best_j = 0
            for j, (prev_c, _) in enumerate(prev_cands):
                pair_seq = prev_c + cur_c
                trans = 0.0
                if homopoly_re.search(pair_seq):
                    trans += 25.0
                for pat in short_forb:
                    if pat in pair_seq:
                        trans += 60.0
                for pat in short_cryp:
                    if pat in pair_seq:
                        trans += 12.0
                # Penalize exact tandem codon repetition (repeat/slippage driver) and mammalian CpG junctions.
                if prev_c == cur_c:
                    trans += 0.65
                if mammalian and prev_c.endswith("C") and cur_c.startswith("G"):
                    trans += 0.35
                tot = prev_costs[j] + emit + trans
                if tot < best_val:
                    best_val = tot
                    best_j = j
            cur_costs.append(best_val)
            cur_bp.append(best_j)
        prev_costs = cur_costs
        backptr.append(cur_bp)

    # Traceback globally optimal Viterbi codon path
    idx = min(range(len(prev_costs)), key=lambda k: prev_costs[k])
    out = [choices[n - 1][idx][0]]
    for i in range(n - 2, -1, -1):
        idx = backptr[i][idx]
        out.append(choices[i][idx][0])
    out.reverse()
    return out


def optimize_codons(body: CodonOptimizeInput, store=None) -> dict:
    if body.protein_sequence is not None:
        protein = re.sub(r"\s+", "", body.protein_sequence).upper()
        if not protein or set(protein) - AMINO_ACIDS:
            raise ApiError(422, "INVALID_PROTEIN_SEQUENCE", "Provide standard IUPAC single-letter amino acid symbols (ACDEFGHIKLMNPQRSTVWY*)")
        if "*" in protein[:-1]:
            raise ApiError(422, "INTERNAL_STOP_CODON", "Internal stop codon (*) found inside protein sequence")
        if body.include_stop and not protein.endswith("*"):
            protein += "*"
    else:
        assert body.dna_cds is not None
        dna = normalized(body.dna_cds)
        if not re.fullmatch(r"[ACGT]+", dna) or len(dna) % 3 != 0:
            raise ApiError(422, "INVALID_CDS", "dna_cds must contain unambiguous ACGT bases with length divisible by 3")
        if body.genetic_code not in CodonTable.unambiguous_dna_by_id:
            raise ApiError(422, "INVALID_GENETIC_CODE", f"Unknown genetic code {body.genetic_code}")
        protein = str(Seq(dna).translate(table=body.genetic_code))
        if "*" in protein[:-1]:
            raise ApiError(422, "INTERNAL_STOP_CODON", "Input CDS contains an internal stop codon")
        if body.include_stop and not protein.endswith("*"):
            protein += "*"

    host_table = HOST_CODONS[body.host]
    weight_map = {codon: w for aa_entries in host_table.values() for codon, w in aa_entries}
    log_weight_map = {codon: math.log(max(w, 1e-6)) for codon, w in weight_map.items()}
    forbidden: list[tuple[str, str]] = []
    for enz_name in body.avoid_enzymes:
        enz = getattr(Restriction, enz_name, None)
        if enz is None or not hasattr(enz, "site"):
            raise ApiError(422, "UNKNOWN_ENZYME", f"Unknown restriction enzyme '{enz_name}'")
        site = enz.site.upper()
        if re.fullmatch(r"[ACGT]+", site):
            forbidden.append((enz_name, site))
            rc = reverse_complement(site)
            if rc != site:
                forbidden.append((enz_name, rc))
    for motif in body.avoid_motifs:
        m = motif.upper()
        forbidden.append((m, m))
        rc = reverse_complement(m)
        if rc != m:
            forbidden.append((m, rc))

    cryptic_patterns: list[tuple[str, str]] = []
    if body.avoid_cryptic_motifs:
        cryptic_patterns.extend(_CRYPTIC_MOTIFS.get(body.host, []))

    homopoly_re = re.compile(
        r"(A{" + str(body.max_homopolymer + 1) + r",}|C{" + str(body.max_homopolymer + 1)
        + r",}|G{" + str(body.max_homopolymer + 1) + r",}|T{" + str(body.max_homopolymer + 1) + r",})"
    )

    def find_hard_conflicts(seq_str: str) -> list[tuple[str, int, int]]:
        hits = []
        for label, pat in forbidden:
            pos = seq_str.find(pat)
            while pos != -1:
                hits.append((label, pos, pos + len(pat)))
                pos = seq_str.find(pat, pos + 1)
        for m in homopoly_re.finditer(seq_str):
            hits.append(("homopolymer", m.start(), m.end()))
        return hits

    def find_cryptic(seq_str: str) -> list[tuple[str, int, int]]:
        hits = []
        for label, pat in cryptic_patterns:
            pos = seq_str.find(pat)
            while pos != -1:
                hits.append((label, pos, pos + len(pat)))
                pos = seq_str.find(pat, pos + 1)
        return hits

    def calc_5p_hp(seq_str: str) -> tuple[bool, float, float]:
        win_len = min(body.five_prime_window_nt, len(seq_str))
        if win_len < 24:
            return False, 0.0, 0.0
        try:
            hp = safe_calc_hairpin(seq_str[:win_len], temp_c=37.0)
            if hp.structure_found:
                return True, round(hp.dg / 1000.0, 3), round(hp.tm, 2)
            return False, 0.0, 0.0
        except ImportError:
            return False, 0.0, 0.0

    def window_gc_stats(seq_str: str) -> tuple[float, float, float, int]:
        win = min(body.gc_window_bp, len(seq_str))
        if win <= 0:
            return 0.0, 0.0, 0.0, 0
        step = max(3, win // 5)
        gcs = [
            100.0 * (seq_str[i:i + win].count("G") + seq_str[i:i + win].count("C")) / win
            for i in range(0, max(1, len(seq_str) - win + 1), step)
        ]
        out_of_bounds = sum(1 for g in gcs if g < body.target_gc_min or g > body.target_gc_max)
        excess = sum(
            max(0.0, body.target_gc_min - g) + max(0.0, g - body.target_gc_max)
            for g in gcs
        )
        return min(gcs), max(gcs), excess, out_of_bounds

    def compute_cai(codon_list: list[str]) -> float:
        log_cai = sum(log_weight_map[c] for c in codon_list) / len(codon_list)
        return math.exp(log_cai)

    # Baseline naive sequence (highest-CAI codon per residue) for before/after comparison.
    naive_codons = [host_table[aa][0][0] for aa in protein]
    initial_seq = "".join(naive_codons)
    _, before_5p_dg, before_5p_tm = calc_5p_hp(initial_seq)
    before_hard = len(find_hard_conflicts(initial_seq))
    before_cryptic = len(find_cryptic(initial_seq))
    before_repeats = len(find_repeats(initial_seq, min_direct=15, min_inverted=12, max_hits=30)) if (body.avoid_repeats and len(initial_seq) <= 9000) else 0
    before_wmin, before_wmax, _, before_gc_oob = window_gc_stats(initial_seq)
    before_cai = round(compute_cai(naive_codons), 4)

    gc_mid = 0.5 * (body.target_gc_min + body.target_gc_max)

    def _objective_energy(codon_list: list[str], *, eval_repeats: bool = True, eval_5p: bool = True) -> tuple[float, int, float]:
        seq_str = "".join(codon_list)
        hard_n = len(find_hard_conflicts(seq_str))
        cai_val = compute_cai(codon_list)
        _, _, gc_excess, gc_oob = window_gc_stats(seq_str)
        cryp_n = len(find_cryptic(seq_str)) if body.avoid_cryptic_motifs else 0
        rep_n = (
            len(find_repeats(seq_str, min_direct=15, min_inverted=12, max_hits=12))
            if (eval_repeats and body.avoid_repeats and len(seq_str) <= 9000)
            else 0
        )
        hp_pen = 0.0
        if eval_5p and body.optimize_five_prime_hairpin and len(codon_list) >= 8:
            _, dg5, _ = calc_5p_hp(seq_str)
            if dg5 < -2.0:
                hp_pen = abs(dg5 + 2.0) * 6.0
        # Soft objective balances high CAI, GC window compliance, open 5' end, and zero repeats/cryptic motifs.
        soft_e = (
            (1.0 - cai_val) * 95.0
            + gc_excess * 0.75
            + gc_oob * 1.1
            + hp_pen
            + cryp_n * 18.0
            + rep_n * 22.0
        )
        return hard_n * 1000.0 + soft_e, hard_n, soft_e

    if body.solver == "dp_sa":
        # Stage 1: Exact Viterbi Dynamic Programming initialization
        codons = _viterbi_dp_init(
            protein,
            host_table,
            [p for _, p in forbidden],
            [p for _, p in cryptic_patterns],
            max_homopoly=body.max_homopolymer,
            gc_mid=gc_mid,
            mammalian=body.host in {"human", "mouse", "cho"},
        )
        # Stage 2: Dedicated 5'-end secondary structure opening (first 36-45 nt, preserving start codon)
        if body.optimize_five_prime_hairpin and len(codons) >= 8:
            max_5p_codons = min(len(codons), max(8, body.five_prime_window_nt // 3))
            for _ in range(max_5p_codons):
                cur_seq = "".join(codons)
                _, cur_dg, _ = calc_5p_hp(cur_seq)
                if cur_dg >= -2.2:
                    break
                cur_hard = len(find_hard_conflicts(cur_seq))
                best_5p = None
                for idx in range(1, max_5p_codons):
                    aa = protein[idx]
                    orig = codons[idx]
                    for alt, weight in host_table[aa]:
                        if alt == orig or weight < 0.25:
                            continue
                        codons[idx] = alt
                        cand_seq = "".join(codons)
                        if len(find_hard_conflicts(cand_seq)) <= cur_hard:
                            _, new_dg, _ = calc_5p_hp(cand_seq)
                            if new_dg > cur_dg + 0.25:
                                gain = (new_dg - cur_dg) + 0.6 * weight
                                if best_5p is None or gain > best_5p[0]:
                                    best_5p = (gain, idx, alt)
                        codons[idx] = orig
                if best_5p is None:
                    break
                codons[best_5p[1]] = best_5p[2]

        # Stage 3: DNA Chisel-style Constraint-Guided Simulated Annealing (global multi-objective search)
        rng = random.Random(body.seed)
        mutable_indices = [i for i, aa in enumerate(protein) if len(host_table[aa]) > 1 and (i > 0 or not body.optimize_five_prime_hairpin)]
        if mutable_indices:
            cur_e, _, _ = _objective_energy(codons)
            best_codons = list(codons)
            best_e = cur_e
            n_iter = min(body.sa_iterations, max(80, len(codons) * 4))
            five_p_limit = (body.five_prime_window_nt // 3) if body.optimize_five_prime_hairpin else 0
            cached_seq: str | None = None
            cached_target_pool: list[int] | None = None
            for step in range(n_iter):
                temp = max(0.08, 6.0 * ((0.02) ** (step / max(1, n_iter - 1))))
                # Bias proposals 70% toward active constraint violations (hard, cryptic, repeats, out-of-range GC windows).
                target_pool: list[int] = []
                if rng.random() < 0.70:
                    if cached_target_pool is None:
                        cur_seq = cached_seq if cached_seq is not None else "".join(codons)
                        cached_seq = cur_seq
                        pool_tmp: list[int] = []
                        for _, s_a, s_b in find_hard_conflicts(cur_seq):
                            pool_tmp.extend(range(s_a // 3, min(len(codons), (s_b - 1) // 3 + 1)))
                        if not pool_tmp and body.avoid_cryptic_motifs:
                            for _, s_a, s_b in find_cryptic(cur_seq):
                                pool_tmp.extend(range(s_a // 3, min(len(codons), (s_b - 1) // 3 + 1)))
                        if not pool_tmp and body.avoid_repeats and len(cur_seq) <= 9000:
                            for h in find_repeats(cur_seq, min_direct=15, min_inverted=12, max_hits=6):
                                pool_tmp.extend(range(h["start"] // 3, min(len(codons), (h["end"] - 1) // 3 + 1)))
                        if not pool_tmp:
                            # Find worst out-of-range GC window
                            win = min(body.gc_window_bp, len(cur_seq))
                            w_step = max(6, win // 4)
                            worst_win = None
                            for wi in range(0, max(1, len(cur_seq) - win + 1), w_step):
                                seg = cur_seq[wi:wi + win]
                                gc_w = 100.0 * (seg.count("G") + seg.count("C")) / len(seg)
                                dev = max(0.0, body.target_gc_min - gc_w) + max(0.0, gc_w - body.target_gc_max)
                                if dev > 0 and (worst_win is None or dev > worst_win[0]):
                                    worst_win = (dev, wi, wi + win)
                            if worst_win is not None:
                                pool_tmp.extend(range(max(five_p_limit, worst_win[1] // 3), min(len(codons), worst_win[2] // 3)))
                        cached_target_pool = [
                            idx for idx in pool_tmp
                            if len(host_table[protein[idx]]) > 1 and (idx > 0 or not body.optimize_five_prime_hairpin)
                        ]
                    target_pool = cached_target_pool

                # Propose 1-codon or occasional 2-codon joint move (escapes coupled enzyme/repeat local minima).
                k_moves = 2 if (len(mutable_indices) >= 2 and rng.random() < 0.2) else 1
                chosen_idxs: list[int] = []
                for _ in range(k_moves):
                    pool = target_pool if target_pool else mutable_indices
                    idx = pool[rng.randrange(len(pool))]
                    if idx not in chosen_idxs:
                        chosen_idxs.append(idx)
                saved = [(idx, codons[idx]) for idx in chosen_idxs]
                for idx in chosen_idxs:
                    alts = [c for c, w in host_table[protein[idx]] if c != codons[idx] and w >= 0.42] or [
                        c for c, w in host_table[protein[idx]] if c != codons[idx] and w >= 0.20
                    ] or [
                        c for c, _ in host_table[protein[idx]] if c != codons[idx]
                    ]
                    codons[idx] = alts[rng.randrange(len(alts))]

                touch_5p = any(idx < five_p_limit for idx in chosen_idxs)
                new_e, _, _ = _objective_energy(codons, eval_5p=touch_5p or (step % 25 == 0))
                delta = new_e - cur_e
                if delta <= 0.0 or rng.random() < math.exp(-min(50.0, delta / temp)):
                    cur_e = new_e
                    cached_seq = None
                    cached_target_pool = None
                    if new_e < best_e:
                        best_e = new_e
                        best_codons = list(codons)
                else:
                    for idx, orig in saved:
                        codons[idx] = orig
            codons = best_codons
    else:
        # Legacy greedy 4-pass mode preserved for reproducibility comparisons.
        codons = list(naive_codons)
        if body.optimize_five_prime_hairpin and len(codons) >= 8 and before_5p_dg < -2.5:
            max_5p_codons = min(len(codons), max(8, body.five_prime_window_nt // 3))
            for _ in range(max_5p_codons):
                cur_seq = "".join(codons)
                _, cur_dg, _ = calc_5p_hp(cur_seq)
                if cur_dg >= -2.5:
                    break
                cur_hard = len(find_hard_conflicts(cur_seq))
                best_5p = None
                for idx in range(1, max_5p_codons):
                    aa = protein[idx]
                    orig = codons[idx]
                    for alt, weight in host_table[aa]:
                        if alt == orig or weight < 0.30:
                            continue
                        codons[idx] = alt
                        cand_seq = "".join(codons)
                        if len(find_hard_conflicts(cand_seq)) <= cur_hard:
                            _, new_dg, _ = calc_5p_hp(cand_seq)
                            if new_dg > cur_dg + 0.35:
                                gain = (new_dg - cur_dg) + 0.8 * weight
                                if best_5p is None or gain > best_5p[0]:
                                    best_5p = (gain, idx, alt)
                        codons[idx] = orig
                if best_5p is None:
                    break
                codons[best_5p[1]] = best_5p[2]

        win_bp = min(body.gc_window_bp, len(codons) * 3)
        start_c = (body.five_prime_window_nt // 3) if body.optimize_five_prime_hairpin else 0
        if win_bp >= 24 and len(codons) >= 10 and start_c < len(codons):
            step_codons = max(3, win_bp // 9)
            win_codons = max(8, win_bp // 3)
            for _ in range(2):
                for w_start in range(start_c, max(start_c + 1, len(codons) - win_codons + 1), step_codons):
                    w_end = min(len(codons), w_start + win_codons)
                    for _swap in range(4):
                        w_seq = "".join(codons[w_start:w_end])
                        if not w_seq:
                            break
                        w_gc = 100.0 * (w_seq.count("G") + w_seq.count("C")) / len(w_seq)
                        if body.target_gc_min <= w_gc <= body.target_gc_max:
                            break
                        need_lower_gc = w_gc > body.target_gc_max
                        best_gc_move = None
                        full_hard = len(find_hard_conflicts("".join(codons)))
                        for idx in range(w_start, w_end):
                            aa = protein[idx]
                            orig = codons[idx]
                            orig_gc = orig.count("G") + orig.count("C")
                            for alt, weight in host_table[aa]:
                                if alt == orig or weight < 0.45:
                                    continue
                                alt_gc = alt.count("G") + alt.count("C")
                                if need_lower_gc and alt_gc >= orig_gc:
                                    continue
                                if not need_lower_gc and alt_gc <= orig_gc:
                                    continue
                                codons[idx] = alt
                                if len(find_hard_conflicts("".join(codons))) <= full_hard:
                                    new_w_seq = "".join(codons[w_start:w_end])
                                    new_w_gc = 100.0 * (new_w_seq.count("G") + new_w_seq.count("C")) / len(new_w_seq)
                                    score = (abs(new_w_gc - gc_mid), -weight)
                                    if best_gc_move is None or score < best_gc_move[0]:
                                        best_gc_move = (score, idx, alt)
                                codons[idx] = orig
                        if best_gc_move is None:
                            break
                        codons[best_gc_move[1]] = best_gc_move[2]

    # Final deterministic hard-conflict polish (guarantees zero resolvable restriction/motif/homopolymer violations).
    for _ in range(len(codons) * 2 + 10):
        current_seq = "".join(codons)
        conflicts = find_hard_conflicts(current_seq)
        if not conflicts:
            break
        improved = False
        for _, c_start, c_end in conflicts:
            first_idx = c_start // 3
            last_idx = min(len(codons) - 1, (c_end - 1) // 3)
            best_move = None
            base_count = len(conflicts)
            for idx in range(first_idx, last_idx + 1):
                aa = protein[idx]
                orig_codon = codons[idx]
                for alt_codon, weight in host_table[aa]:
                    if alt_codon == orig_codon:
                        continue
                    codons[idx] = alt_codon
                    new_count = len(find_hard_conflicts("".join(codons)))
                    codons[idx] = orig_codon
                    if new_count < base_count:
                        score = (new_count, -weight)
                        if best_move is None or score < best_move[0]:
                            best_move = (score, idx, alt_codon)
            if best_move is not None:
                _, idx, alt_codon = best_move
                codons[idx] = alt_codon
                improved = True
                break
        if not improved:
            break

    optimized_dna = "".join(codons)
    back_translated = str(Seq(optimized_dna).translate(table=1))
    if back_translated != protein:
        raise RuntimeError("Codon optimization translation integrity check failed")

    cai = round(compute_cai(codons), 4)
    gc_pct = round(100.0 * (optimized_dna.count("G") + optimized_dna.count("C")) / len(optimized_dna), 2)
    remaining = [{"kind": label, "start": a, "end": b} for label, a, b in find_hard_conflicts(optimized_dna)]
    after_cryptic = len(find_cryptic(optimized_dna))
    after_repeats = len(find_repeats(optimized_dna, min_direct=15, min_inverted=12, max_hits=30)) if (body.avoid_repeats and len(optimized_dna) <= 9000) else 0
    after_wmin, after_wmax, _, after_gc_oob = window_gc_stats(optimized_dna)
    hp_found, after_5p_dg, after_5p_tm = calc_5p_hp(optimized_dna)
    synth_report = check_synthesis_complexity(optimized_dna, window_bp=body.gc_window_bp)

    constraint_report = [
        {
            "name": "EnforceTranslation",
            "kind": "hard",
            "passed": True,
            "before": f"{len(protein)} aa",
            "after": f"{len(protein)} aa (100% exact)",
        },
        {
            "name": "AvoidForbiddenSitesAndHomopolymers",
            "kind": "hard",
            "passed": len(remaining) == 0,
            "before": before_hard,
            "after": len(remaining),
        },
        {
            "name": "MaximizeCAI",
            "kind": "soft",
            "passed": cai >= 0.70,
            "before": before_cai,
            "after": cai,
        },
        {
            "name": "EnforceGCWindow",
            "kind": "soft",
            "passed": after_gc_oob == 0,
            "before": {"min_gc": round(before_wmin, 2), "max_gc": round(before_wmax, 2), "out_of_bounds_windows": before_gc_oob},
            "after": {"min_gc": round(after_wmin, 2), "max_gc": round(after_wmax, 2), "out_of_bounds_windows": after_gc_oob},
        },
        {
            "name": "MinimizeFivePrimeHairpin",
            "kind": "soft",
            "passed": (not body.optimize_five_prime_hairpin) or (after_5p_dg >= -3.0) or (after_5p_dg >= before_5p_dg),
            "before": before_5p_dg,
            "after": after_5p_dg,
        },
        {
            "name": "AvoidCrypticMotifs",
            "kind": "soft",
            "passed": (not body.avoid_cryptic_motifs) or after_cryptic == 0,
            "before": before_cryptic,
            "after": after_cryptic,
        },
        {
            "name": "AvoidRepeats",
            "kind": "soft",
            "passed": (not body.avoid_repeats) or after_repeats == 0,
            "before": before_repeats,
            "after": after_repeats,
        },
    ]

    saved_record = None
    if body.save_to_project_id and store is not None:
        cname = body.construct_name or f"CodonOpt_{body.host}_{len(protein)}aa"
        feats = [{
            "type": "CDS",
            "segments": [{"start": 0, "end": len(optimized_dna), "strand": 1}],
            "qualifiers": {"label": [cname], "note": [f"Codon-optimized for {body.host}; CAI={cai}"]},
        }]
        saved_record = save_construct(
            store, body.save_to_project_id, cname, optimized_dna, "linear", feats,
            description=f"Multi-objective codon-optimized CDS for {body.host} ({len(protein)} aa, CAI={cai})",
            organism=body.host,
        )

    return {
        "method": "multi_objective_codon_optimization_v2",
        "solver": "dna_chisel_dp_sa_v1" if body.solver == "dp_sa" else "greedy_legacy_v2",
        "host": body.host,
        "protein_length_aa": len(protein),
        "dna_length_bp": len(optimized_dna),
        "gc_percent": gc_pct,
        "window_gc_min_percent": round(after_wmin, 2),
        "window_gc_max_percent": round(after_wmax, 2),
        "cai": cai,
        "constraints_satisfied": len(remaining) == 0,
        "constraint_report": constraint_report,
        "before_after": {
            "cai": {"before": before_cai, "after": cai},
            "hard_conflicts": {"before": before_hard, "after": len(remaining)},
            "window_gc_out_of_bounds": {"before": before_gc_oob, "after": after_gc_oob},
            "five_prime_hairpin_dg_kcal_mol": {"before": before_5p_dg, "after": after_5p_dg},
            "cryptic_motifs": {"before": before_cryptic, "after": after_cryptic},
            "repeats": {"before": before_repeats, "after": after_repeats},
        },
        "five_prime_hairpin": {
            "window_nt": min(body.five_prime_window_nt, len(optimized_dna)),
            "before_dg_kcal_mol": before_5p_dg,
            "before_tm_c": before_5p_tm,
            "after_dg_kcal_mol": after_5p_dg,
            "after_tm_c": after_5p_tm,
            "structure_found": hp_found,
        },
        "synthesis_summary": {
            "synthesizability": synth_report["synthesizability"],
            "complexity_score": synth_report["complexity_score"],
            "issue_counts": synth_report["summary_counts"],
        },
        "translation_verified": True,
        "dna_sequence": optimized_dna,
        "dna_sha256": sha256(optimized_dna),
        "protein_sequence": protein,
        "remaining_conflicts": remaining,
        "validation": "untested",
        **({"saved_sequence": saved_record} if saved_record else {}),
    }
