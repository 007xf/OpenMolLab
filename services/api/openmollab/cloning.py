"""Molecular cloning primer & construct design: Gibson/HiFi, Golden Gate (Pryor 2020 256x256 fidelity & domestication), and mutagenesis."""
from __future__ import annotations

import json
import random
import re
from functools import lru_cache
from importlib import resources
from typing import Annotated, Any, Literal

from Bio import Restriction
from Bio.Data import CodonTable
from Bio.Restriction.Restriction import CommOnly, RestrictionBatch
from Bio.Seq import Seq
from pydantic import Field, StringConstraints, model_validator

from .bio import StrictModel, circular_slice, is_gt_wobble, reverse_complement
from .cds import evaluate_mutagenesis_cds
from .codon_opt import HOST_CODONS
from .constructs import (
    AssemblyPart,
    SequenceSource,
    clean_acgt_part,
    pick_core_primer,
    primer_metrics,
    resolve_part,
    resolve_record,
    save_construct,
)
from .orfs_restriction import find_orfs_in_sequence
from .sequence_models import Name
from .sequences import normalized
from .storage import ApiError, sha256
from .thermo import Conditions, conditions_kwargs, safe_calc_hairpin, safe_calc_tm

# Verified Type IIS enzymes for Golden Gate assembly: (recognition 5'->3', top_cut_after_recog, overhang_len, spacer_base)
TYPE_IIS_ENZYMES: dict[str, dict] = {
    "BsaI": {"site": "GGTCTC", "spacer": 1, "overhang_len": 4, "clamp": "GCAT"},
    "BsmBI": {"site": "CGTCTC", "spacer": 1, "overhang_len": 4, "clamp": "GCAT"},
    "Esp3I": {"site": "CGTCTC", "spacer": 1, "overhang_len": 4, "clamp": "GCAT"},
    "BbsI": {"site": "GAAGAC", "spacer": 2, "overhang_len": 4, "clamp": "GCAT"},
    "PaqCI": {"site": "CACCTGC", "spacer": 4, "overhang_len": 4, "clamp": "GCAT"},
    "SapI": {"site": "GCTCTTC", "spacer": 1, "overhang_len": 3, "clamp": "GCAT"},
}

HIGH_FIDELITY_4NT = [
    "GGAG", "TACT", "AATG", "GCTT", "CGCT", "TGCC", "ACTC", "TCCG",
    "CAAG", "GAGA", "ATCA", "CTGA", "ACAG", "TGTG", "CCAA",
]
HIGH_FIDELITY_3NT = ["ATG", "GCT", "CAA", "TGG", "ACC", "GGA", "TAC", "CTG", "AAG", "CTC"]


@lru_cache(maxsize=1)
def _load_gg_matrices() -> dict:
    raw = resources.files("openmollab").joinpath("data/golden_gate_matrices.json").read_text("utf-8")
    return json.loads(raw)


def _matrix_for_enzyme(enzyme: str) -> tuple[dict[str, dict[str, int]] | None, str, str | None]:
    """Return (sparse_256x256_matrix, dataset_label, calibrated_proxy_or_None) for a 4-nt Type IIS enzyme."""
    data = _load_gg_matrices()
    enzymes = data["enzymes"]
    if enzyme in enzymes:
        return enzymes[enzyme]["matrix"], enzymes[enzyme]["dataset"], None
    if enzyme == "PaqCI":
        return enzymes["BsaI"]["matrix"], enzymes["BsaI"]["dataset"], "BsaI"
    return None, "3nt_heuristic", None


class GibsonInput(StrictModel):
    parts: list[AssemblyPart] = Field(min_length=2, max_length=8)
    circular: bool = True
    overlap_bp: int = Field(default=24, ge=14, le=50)
    adaptive_overlap: bool = True
    target_overlap_tm_c: float = Field(default=54.0, ge=45.0, le=68.0)
    min_overlap_bp: int = Field(default=16, ge=14, le=30)
    max_overlap_bp: int = Field(default=40, ge=20, le=50)
    target_anneal_tm_c: float = Field(default=60.0, ge=48.0, le=74.0)
    min_core_bp: int = Field(default=18, ge=12, le=30)
    max_core_bp: int = Field(default=32, ge=15, le=45)
    conditions: Conditions = Field(default_factory=Conditions)
    save_to_project_id: str | None = None
    construct_name: Name | None = None

    @model_validator(mode="after")
    def check_core(self):
        if self.min_core_bp > self.max_core_bp:
            raise ValueError("min_core_bp cannot exceed max_core_bp")
        if self.min_overlap_bp > self.max_overlap_bp:
            raise ValueError("min_overlap_bp cannot exceed max_overlap_bp")
        # Preserve explicit fixed overlap_bp when caller supplies overlap_bp without explicitly enabling adaptive_overlap.
        if "overlap_bp" in self.model_fields_set and "adaptive_overlap" not in self.model_fields_set:
            self.adaptive_overlap = False
        return self

class GoldenGateInput(StrictModel):
    enzyme: Literal["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI", "SapI"] = "BsaI"
    parts: list[AssemblyPart] = Field(min_length=2, max_length=24)
    circular: bool = True
    mode: Literal["seamless", "scarred"] = "scarred"
    overhangs: list[Annotated[str, StringConstraints(min_length=3, max_length=4, pattern=r"^[ACGTacgt]{3,4}$")]] | None = None
    target_anneal_tm_c: float = Field(default=60.0, ge=48.0, le=74.0)
    min_core_bp: int = Field(default=18, ge=12, le=30)
    max_core_bp: int = Field(default=32, ge=15, le=45)
    conditions: Conditions = Field(default_factory=Conditions)
    save_to_project_id: str | None = None
    construct_name: Name | None = None

    @model_validator(mode="after")
    def check_core(self):
        if self.min_core_bp > self.max_core_bp:
            raise ValueError("min_core_bp cannot exceed max_core_bp")
        return self


class GoldenGateOverhangSetInput(StrictModel):
    enzyme: Literal["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI"] = "BsaI"
    count: int = Field(default=6, ge=2, le=30)
    fixed_overhangs: list[Annotated[str, StringConstraints(min_length=4, max_length=4, pattern=r"^[ACGTacgt]{4}$")]] = Field(
        default_factory=list, max_length=20
    )
    avoid_overhangs: list[Annotated[str, StringConstraints(min_length=4, max_length=4, pattern=r"^[ACGTacgt]{4}$")]] = Field(
        default_factory=list, max_length=40
    )
    seed: int = Field(default=42, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def check_fixed(self):
        if len(self.fixed_overhangs) > self.count:
            raise ValueError("fixed_overhangs cannot exceed requested count")
        return self

class MutagenesisInput(SequenceSource):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    replacement: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=120, pattern=r"^[ACGTacgt]*$")]
    strategy: Literal["both", "back_to_back", "overlapping"] = "both"
    target_tm_c: float = Field(default=60.0, ge=48.0, le=75.0)
    cds_start: int | None = Field(default=None, ge=0)
    cds_end: int | None = Field(default=None, ge=1)
    cds_strand: Literal[1, -1] = 1
    genetic_code: int = Field(default=1, ge=1, le=33)
    conditions: Conditions = Field(default_factory=Conditions)
    save_to_project_id: str | None = None
    construct_name: Name | None = None

    @model_validator(mode="after")
    def check_edit(self):
        if self.end < self.start:
            raise ValueError("end cannot be less than start")
        if self.start == self.end and not self.replacement:
            raise ValueError("Provide a non-empty replacement for an insertion or a non-empty span for a deletion")
        if (self.cds_start is None) != (self.cds_end is None):
            raise ValueError("Provide cds_start and cds_end together")
        if self.cds_start is not None and self.cds_end is not None and self.cds_end <= self.cds_start:
            raise ValueError("cds_end must exceed cds_start")
        return self

def _pick_gibson_overlap(
    left_seq: str,
    right_seq: str,
    *,
    adaptive: bool,
    fixed_bp: int,
    target_tm: float,
    min_bp: int,
    max_bp: int,
    cond: dict,
) -> tuple[int, int, str, float, float, float]:
    """Select junction overlap halves (from 3' end of left_seq and 5' end of right_seq)."""
    max_l_avail = min(len(left_seq), max_bp)
    max_r_avail = min(len(right_seq), max_bp)
    if not adaptive:
        l_half = fixed_bp // 2
        r_half = fixed_bp - l_half
        ov = left_seq[-l_half:] + right_seq[:r_half]
        tm = round(safe_calc_tm(ov, **cond), 3)
        hp = safe_calc_hairpin(ov, **cond)
        hp_tm = round(hp.tm, 3) if hp.structure_found else 0.0
        hp_dg = round(hp.dg / 1000.0, 3) if hp.structure_found else 0.0
        return l_half, r_half, ov, tm, hp_tm, hp_dg

    best = None
    lo = min(min_bp, max_l_avail + max_r_avail)
    hi = min(max_bp, max_l_avail + max_r_avail)
    for total_len in range(lo, hi + 1):
        base_l = total_len // 2
        # Try symmetric split plus slight ±2 bp shifts to sidestep strong local hairpins.
        for shift in (0, -2, 2):
            l_half = base_l + shift
            r_half = total_len - l_half
            if l_half < 6 or r_half < 6 or l_half > max_l_avail or r_half > max_r_avail:
                continue
            ov = left_seq[-l_half:] + right_seq[:r_half]
            tm = safe_calc_tm(ov, **cond)
            hp = safe_calc_hairpin(ov, **cond)
            hp_tm = hp.tm if hp.structure_found else 0.0
            hp_dg = (hp.dg / 1000.0) if hp.structure_found else 0.0
            hp_pen = (max(0.0, hp_tm - 42.0) * 1.5) + (max(0.0, -hp_dg - 3.5) * 4.0)
            score = abs(tm - target_tm) + hp_pen + 0.08 * abs(l_half - r_half)
            cand = (score, l_half, r_half, ov, round(tm, 3), round(hp_tm, 3), round(hp_dg, 3))
            if best is None or cand[0] < best[0]:
                best = cand
    assert best is not None
    _, l_half, r_half, ov, tm, hp_tm, hp_dg = best
    return l_half, r_half, ov, tm, hp_tm, hp_dg

def design_gibson(body: GibsonInput, store=None) -> dict:
    min_req = max(body.min_core_bp, body.overlap_bp if not body.adaptive_overlap else body.min_overlap_bp)
    resolved_parts: list[dict[str, Any]] = []
    for part in body.parts:
        seq, feats = resolve_part(store, part)
        seq = clean_acgt_part(part.name, seq, min_len=min_req)
        resolved_parts.append({"name": part.name, "sequence": seq, "features": feats})

    k = len(resolved_parts)
    cond = conditions_kwargs(body.conditions)

    # Pre-compute each junction (i -> (i+1)%k) so adjacent parts share exact complementary tails.
    junction_specs: dict[int, tuple[int, int, str, float, float, float]] = {}
    for i in range(k):
        if not body.circular and i == k - 1:
            continue
        left_seq = resolved_parts[i]["sequence"]
        right_seq = resolved_parts[(i + 1) % k]["sequence"]
        junction_specs[i] = _pick_gibson_overlap(
            left_seq,
            right_seq,
            adaptive=body.adaptive_overlap,
            fixed_bp=body.overlap_bp,
            target_tm=body.target_overlap_tm_c,
            min_bp=body.min_overlap_bp,
            max_bp=body.max_overlap_bp,
            cond=cond,
        )

    part_plans = []
    junctions = []
    assembled = []
    assembled_features = []
    offset = 0

    for i, rpart in enumerate(resolved_parts):
        seq = rpart["sequence"]
        assembled.append(seq)
        assembled_features.append({
            "type": "misc_feature",
            "segments": [{"start": offset, "end": offset + len(seq), "strand": 1}],
            "qualifiers": {"label": [rpart["name"]], "note": ["Gibson assembly part"]},
        })
        for f in rpart["features"]:
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                assembled_features.append({
                    **f,
                    "segments": [{**segs[0], "start": segs[0]["start"] + offset, "end": segs[0]["end"] + offset}],
                })

        f_core, f_core_tm = pick_core_primer(seq, body.target_anneal_tm_c, body.min_core_bp, body.max_core_bp, body.conditions)
        rc_end = reverse_complement(seq[-body.max_core_bp:])
        r_core, r_core_tm = pick_core_primer(rc_end, body.target_anneal_tm_c, body.min_core_bp, body.max_core_bp, body.conditions)

        prev_idx = (i - 1) % k
        has_left = prev_idx in junction_specs
        has_right = i in junction_specs
        prev_seq = resolved_parts[prev_idx]["sequence"]
        next_seq = resolved_parts[(i + 1) % k]["sequence"]

        left_tail_len = junction_specs[prev_idx][0] if has_left else 0
        right_tail_len = junction_specs[i][1] if has_right else 0
        f_tail = prev_seq[-left_tail_len:] if has_left else ""
        r_tail = reverse_complement(next_seq[:right_tail_len]) if has_right else ""

        f_full = f_tail + f_core
        r_full = r_tail + r_core
        amplicon = f_tail + seq + (next_seq[:right_tail_len] if has_right else "")

        part_plans.append({
            "part_index": i + 1,
            "name": rpart["name"],
            "part_length_bp": len(seq),
            "construct_interval": {"start": offset, "end": offset + len(seq)},
            "amplicon_length_bp": len(amplicon),
            "forward": {
                "sequence": f_full,
                "five_prime_tail": f_tail,
                "annealing_core": f_core,
                "annealing_tm_c": f_core_tm,
                **primer_metrics(f_full, body.conditions),
            },
            "reverse": {
                "sequence": r_full,
                "five_prime_tail": r_tail,
                "annealing_core": r_core,
                "annealing_tm_c": r_core_tm,
                **primer_metrics(r_full, body.conditions),
            },
        })
        if has_right:
            l_half, r_half, overlap_seq, ov_tm, ov_hp_tm, ov_hp_dg = junction_specs[i]
            junctions.append({
                "from_part": rpart["name"],
                "to_part": resolved_parts[(i + 1) % k]["name"],
                "position_in_construct": offset + len(seq),
                "overlap_sequence": overlap_seq,
                "overlap_length_bp": len(overlap_seq),
                "left_half_bp": l_half,
                "right_half_bp": r_half,
                "overlap_tm_c": ov_tm,
                "overlap_gc_percent": round(100.0 * (overlap_seq.count("G") + overlap_seq.count("C")) / len(overlap_seq), 2),
                "overlap_hairpin_tm_c": ov_hp_tm,
                "overlap_hairpin_dg_kcal_mol": ov_hp_dg,
                "adaptive": body.adaptive_overlap,
            })
        offset += len(seq)

    construct_seq = "".join(assembled)
    warnings = ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    for j in junctions:
        if j["overlap_tm_c"] < 48.0:
            warnings.append(f"LOW_OVERLAP_TM_{j['from_part']}_TO_{j['to_part']}")
        if j["overlap_hairpin_tm_c"] >= 45.0:
            warnings.append(f"OVERLAP_HAIRPIN_RISK_{j['from_part']}_TO_{j['to_part']}")

    avg_overlap = round(sum(j["overlap_length_bp"] for j in junctions) / len(junctions)) if junctions else body.overlap_bp
    saved_record = None
    if body.save_to_project_id and store is not None:
        cname = body.construct_name or ("Gibson_" + "_".join(p["name"] for p in resolved_parts))[:180]
        mode_note = f"adaptive Tm {body.target_overlap_tm_c:.0f}C" if body.adaptive_overlap else f"{body.overlap_bp} bp overlap"
        gib_parents = [
            {
                "role": f"part_{idx + 1}",
                "name": part.name,
                "project_id": part.project_id,
                "sequence_id": part.sequence_id,
                "revision": part.revision,
                "start": part.start,
                "end": part.end,
                "reverse_complement": part.reverse_complement,
                "length_bp": len(resolved_parts[idx]["sequence"]),
                "sha256": sha256(resolved_parts[idx]["sequence"]),
            }
            for idx, part in enumerate(body.parts)
        ]
        gib_primers = [
            {
                "name": f"{pp['name']}_{'F' if side == 'forward' else 'R'}",
                "part": pp["name"],
                "direction": side,
                "sequence": pp[side]["sequence"],
                "annealing_tm_c": pp[side]["annealing_tm_c"],
            }
            for pp in part_plans
            for side in ("forward", "reverse")
        ]
        saved_record = save_construct(
            store, body.save_to_project_id, cname, construct_seq,
            "circular" if body.circular else "linear", assembled_features,
            description=f"Gibson assembly of {k} parts ({mode_note})",
            lineage={
                "operation": "gibson",
                "method": "gibson_homology_assembly_v2",
                "parents": gib_parents,
                "primers": gib_primers,
                "parameters": {"circular": body.circular, "adaptive_overlap": body.adaptive_overlap, "overlap_bp": avg_overlap},
            },
        )

    return {
        "method": "gibson_homology_assembly_v2",
        "circular": body.circular,
        "adaptive_overlap": body.adaptive_overlap,
        "target_overlap_tm_c": body.target_overlap_tm_c,
        "overlap_bp": avg_overlap if body.adaptive_overlap else body.overlap_bp,
        "construct_length_bp": len(construct_seq),
        "construct_sha256": sha256(construct_seq),
        "construct_sequence": construct_seq,
        "parts": part_plans,
        "junctions": junctions,
        "warnings": warnings,
        "validation": "untested",
        **({"saved_sequence": saved_record} if saved_record else {}),
    }

def _select_gg_overhangs(
    count: int,
    oh_len: int,
    explicit: list[str] | None,
    parts: list[dict],
    mode: str,
    *,
    circular: bool = True,
    enzyme: str = "BsaI",
) -> tuple[list[str], str, list[str]]:
    warnings: list[str] = []
    natural_seamless = [p["sequence"][:oh_len] for p in parts] + ([] if circular else [parts[-1]["sequence"][-oh_len:]])
    if explicit is not None:
        ohs = [o.upper() for o in explicit]
        if len(ohs) != count:
            raise ApiError(422, "OVERHANG_COUNT_MISMATCH", f"Expected {count} overhangs, got {len(ohs)}")
        if any(len(o) != oh_len for o in ohs):
            raise ApiError(422, "OVERHANG_LENGTH_MISMATCH", f"This enzyme requires {oh_len}-nt overhangs")
        if mode == "seamless" and ohs != natural_seamless:
            raise ApiError(
                422,
                "SEAMLESS_OVERHANG_MISMATCH",
                "Explicit overhangs in seamless mode must match each part's natural boundary bases; use mode='scarred' for custom scar overhangs",
            )
        _check_overhang_set(ohs, warnings)
        return ohs, mode, warnings

    if mode == "seamless":
        # Check for palindromes or collisions; fall back cleanly to high-fidelity scarred set if imperfect.
        if len(natural_seamless) == count and _overhangs_clean(natural_seamless):
            return natural_seamless, "seamless", warnings
        warnings.append("SEAMLESS_BOUNDARY_OVERHANG_COLLISION_FELL_BACK_TO_HIGH_FIDELITY_SCARRED")

    if oh_len == 4:
        opt = optimize_gg_overhangs(count, enzyme=enzyme)
        return opt["overhangs"], "scarred", warnings

    pool = HIGH_FIDELITY_3NT
    if count > len(pool):
        raise ApiError(422, "TOO_MANY_PARTS", "Too many parts for built-in high-fidelity overhang set")
    return pool[:count], "scarred", warnings

def _overhangs_clean(ohs: list[str]) -> bool:
    seen = set()
    for o in ohs:
        rc = reverse_complement(o)
        if o == rc or o in seen or rc in seen:
            return False
        seen.add(o)
    return True

def _check_overhang_set(ohs: list[str], warnings: list[str]) -> None:
    seen = set()
    for o in ohs:
        rc = reverse_complement(o)
        if o == rc:
            warnings.append(f"PALINDROMIC_OVERHANG_{o}")
        if o in seen or rc in seen:
            warnings.append(f"COLLIDING_OVERHANG_{o}")
        seen.add(o)

def _fast_empirical_fidelity(ohs: list[str], mat: dict[str, dict[str, int]]) -> float:
    """Exact Potapov (2018) / Pryor (2020) assembly fidelity product for a list of 4-nt overhangs."""
    pool: list[str] = []
    rcs = [reverse_complement(o) for o in ohs]
    for o, rc in zip(ohs, rcs):
        pool.append(o)
        pool.append(rc)
    fidelity = 1.0
    for o, rc in zip(ohs, rcs):
        correct = mat[o].get(rc, 0)
        tot_o = sum(mat[o].get(x, 0) for x in pool)
        tot_rc = sum(mat[rc].get(x, 0) for x in pool)
        denom = tot_o + tot_rc
        if denom <= 0 or correct <= 0:
            return 0.0
        # Palindromic overhangs self-ligate in inverted orientation (half of self-ligation is unproductive).
        num = float(correct) if o == rc else 2.0 * float(correct)
        f_i = min(1.0, num / float(denom))
        fidelity *= f_i
    return fidelity


def optimize_gg_overhangs(
    count: int | GoldenGateOverhangSetInput,
    *,
    enzyme: str = "BsaI",
    fixed_overhangs: list[str] | None = None,
    avoid_overhangs: list[str] | None = None,
    seed: int = 42,
) -> dict:
    """Select an optimal high-fidelity 4-nt Golden Gate overhang set using Pryor 2020 256x256 ligation matrices."""
    if isinstance(count, GoldenGateOverhangSetInput):
        enzyme = count.enzyme
        fixed_overhangs = count.fixed_overhangs
        avoid_overhangs = count.avoid_overhangs
        seed = count.seed
        count = count.count
    mat, dataset_label, proxy = _matrix_for_enzyme(enzyme)
    if mat is None:
        raise ApiError(422, "UNSUPPORTED_ENZYME_MATRIX", f"Empirical 4-nt matrix is not available for {enzyme}")
    fixed = [o.upper() for o in (fixed_overhangs or [])]
    avoid = {o.upper() for o in (avoid_overhangs or [])}
    avoid |= {reverse_complement(o) for o in avoid}

    # Build canonical non-palindromic pool sorted by Watson-Crick ligation efficiency (preferring balanced overhangs).
    canonical_pool: list[str] = []
    seen_canon: set[str] = set()
    for o in sorted(mat):
        rc = reverse_complement(o)
        if o == rc or o in avoid or rc in avoid:
            continue
        rep = min(o, rc)
        if rep in seen_canon:
            continue
        seen_canon.add(rep)
        if mat[o].get(rc, 0) >= 250:
            canonical_pool.append(o)
    canonical_pool.sort(key=lambda oh: (-mat[oh].get(reverse_complement(oh), 0), oh))

    chosen: list[str] = []
    used: set[str] = set()
    for fo in fixed:
        chosen.append(fo)
        used.add(fo)
        used.add(reverse_complement(fo))

    # Stage 1: Greedy constructive selection maximizing exact Pryor 2020 fidelity at each addition.
    need = count - len(chosen)
    for _ in range(need):
        best_cand = None
        best_score = (-1.0, -1)
        for cand in canonical_pool:
            if cand in used or reverse_complement(cand) in used:
                continue
            fid = _fast_empirical_fidelity([*chosen, cand], mat)
            wc = mat[cand].get(reverse_complement(cand), 0)
            sc = (round(fid, 6), wc)
            if sc > best_score:
                best_score = sc
                best_cand = cand
        if best_cand is None:
            raise ApiError(422, "INSUFFICIENT_OVERHANGS", f"Could not select {count} non-colliding overhangs")
        chosen.append(best_cand)
        used.add(best_cand)
        used.add(reverse_complement(best_cand))

    # Stage 2: Deterministic randomized swap polishing (simulated annealing / local search) over non-fixed slots.
    if need > 0 and len(chosen) >= 4:
        rng = random.Random(seed)
        best_set = list(chosen)
        best_fid = _fast_empirical_fidelity(best_set, mat)
        cur_set = list(chosen)
        cur_fid = best_fid
        fixed_n = len(fixed)
        free_candidates = [c for c in canonical_pool if c not in {o for o in fixed} and reverse_complement(c) not in {o for o in fixed}]
        steps = min(400, 35 * count)
        for step in range(steps):
            if best_fid >= 0.998:
                break
            slot = rng.randrange(fixed_n, len(cur_set))
            cur_used = {o for idx, o in enumerate(cur_set) if idx != slot}
            cur_used |= {reverse_complement(o) for o in cur_used}
            cand = free_candidates[rng.randrange(len(free_candidates))]
            if cand in cur_used or reverse_complement(cand) in cur_used:
                continue
            trial = list(cur_set)
            trial[slot] = cand
            trial_fid = _fast_empirical_fidelity(trial, mat)
            temp = max(1e-4, 0.03 * (1.0 - step / steps))
            if trial_fid >= cur_fid or rng.random() < (2.718281828 ** ((trial_fid - cur_fid) / temp)):
                cur_set = trial
                cur_fid = trial_fid
                if trial_fid > best_fid:
                    best_set = list(trial)
                    best_fid = trial_fid
        chosen = best_set

    fidelity = evaluate_gg_fidelity(chosen, enzyme=enzyme)
    return {
        "method": "pryor_2020_overhang_set_optimizer_v1",
        "enzyme": enzyme,
        "dataset": dataset_label,
        **({"calibrated_proxy_enzyme": proxy} if proxy else {}),
        "count": len(chosen),
        "fixed_count": len(fixed),
        "overhangs": chosen,
        "ligation_fidelity": fidelity,
        "validation": "untested",
    }


def _evaluate_gg_fidelity_3nt(overhangs: list[str], enzyme: str) -> dict:
    """Fallback mismatch/wobble fidelity model for 3-nt Type IIS enzymes (e.g. SapI)."""
    conflicts: list[dict] = []
    n = len(overhangs)
    per_oh: list[float] = [0.99] * n
    for idx, o in enumerate(overhangs):
        if len(set(o)) == 1:
            per_oh[idx] *= 0.72
            conflicts.append({
                "kind": "homopolymer_overhang", "overhang_a": o, "overhang_b": o,
                "mismatches": 0, "wobble_pairs": 0, "severity": "medium",
                "detail": f"Homopolymeric overhang {o} exhibits low T4 ligase efficiency.",
            })
        elif o.count("G") + o.count("C") in {0, len(o)}:
            per_oh[idx] *= 0.92
            conflicts.append({
                "kind": "extreme_gc_overhang", "overhang_a": o, "overhang_b": o,
                "mismatches": 0, "wobble_pairs": 0, "severity": "low",
                "detail": f"Overhang {o} is 0% or 100% GC.",
            })
    for i in range(n):
        for j in range(i + 1, n):
            a, b = overhangs[i], overhangs[j]
            for label, b_var in (("same_strand", b), ("revcomp", reverse_complement(b))):
                mm = sum(x != y for x, y in zip(a, b_var))
                if mm == 0:
                    per_oh[i] *= 0.10
                    per_oh[j] *= 0.10
                    conflicts.append({
                        "kind": "exact_collision", "overhang_a": a, "overhang_b": b, "orientation": label,
                        "mismatches": 0, "wobble_pairs": 0, "severity": "high",
                        "detail": f"Overhang {a} collides exactly with {b} ({label}).",
                    })
                elif mm == 1:
                    wobbles = sum(1 for x, y in zip(a, b_var) if x != y and (is_gt_wobble(x, y) or is_gt_wobble(y, x)))
                    pen = 0.80 if wobbles else 0.93
                    per_oh[i] *= pen
                    per_oh[j] *= pen
                    conflicts.append({
                        "kind": "single_mismatch_gt_wobble" if wobbles else "single_mismatch_cross_ligation",
                        "overhang_a": a, "overhang_b": b, "orientation": label,
                        "mismatches": 1, "wobble_pairs": wobbles,
                        "severity": "high" if wobbles else "medium",
                        "detail": f"3-nt overhang {a} differs from {b} ({label}) by 1 bp (wobble={wobbles}).",
                    })
    est = 1.0
    per_j = []
    for idx, o in enumerate(overhangs):
        f_val = round(max(0.0, min(1.0, per_oh[idx])), 4)
        est *= f_val
        per_j.append({"overhang": o, "revcomp": reverse_complement(o), "estimated_fidelity": f_val})
    est = round(est, 4)
    return {
        "model": "t4_ligase_3nt_fidelity_v1",
        "enzyme": enzyme,
        "estimated_assembly_fidelity": est,
        "fidelity_tier": "high" if est >= 0.90 else "medium" if est >= 0.70 else "low",
        "per_overhang": per_j,
        "conflict_count": len(conflicts),
        "overhang_conflicts": conflicts,
    }


def evaluate_gg_fidelity(overhangs: list[str], enzyme: str = "BsaI") -> dict:
    """Compute Golden Gate assembly fidelity from Pryor et al. (2020) 256x256 empirical T4 ligation matrices."""
    ohs = [o.upper() for o in overhangs]
    if not ohs:
        return {
            "model": "pryor_2020_empirical_256x256_v1",
            "enzyme": enzyme,
            "estimated_assembly_fidelity": 1.0,
            "fidelity_tier": "high",
            "per_overhang": [],
            "conflict_count": 0,
            "overhang_conflicts": [],
        }
    if any(len(o) != 4 for o in ohs):
        return _evaluate_gg_fidelity_3nt(ohs, enzyme)

    mat, dataset_label, proxy = _matrix_for_enzyme(enzyme)
    if mat is None:
        return _evaluate_gg_fidelity_3nt(ohs, enzyme)

    data_meta = _load_gg_matrices()
    rcs = [reverse_complement(o) for o in ohs]
    pool: list[str] = []
    for o, rc in zip(ohs, rcs):
        pool.append(o)
        pool.append(rc)

    conflicts: list[dict] = []
    per_junction: list[dict] = []
    est_fidelity = 1.0

    # Per-junction empirical ligation fidelity (Pryor et al. 2020, PLOS ONE, Eq. 1)
    for idx, (o, rc) in enumerate(zip(ohs, rcs)):
        correct_cnt = mat[o].get(rc, 0)
        tot_o = sum(mat[o].get(x, 0) for x in pool)
        tot_rc = sum(mat[rc].get(x, 0) for x in pool)
        total_cnt = tot_o + tot_rc
        if o == rc:
            # Palindrome: self-ligation creates inverted dimers/concatemers; productive fraction <= 50%
            f_val = (float(correct_cnt) / float(total_cnt)) if total_cnt > 0 else 0.0
            mislig_cnt = max(0, total_cnt - correct_cnt)
            conflicts.append({
                "kind": "palindrome_self_ligation",
                "overhang_a": o,
                "overhang_b": rc,
                "observed_ligation_count": correct_cnt,
                "mismatches": 0,
                "wobble_pairs": 0,
                "severity": "high",
                "detail": f"Overhang {o} is palindromic (self-complementary, observed count={correct_cnt}); causes dimerization/inversion.",
            })
        else:
            correct_both = 2 * correct_cnt
            f_val = min(1.0, float(correct_both) / float(total_cnt)) if total_cnt > 0 else 0.0
            mislig_cnt = max(0, total_cnt - correct_both)
        f_rounded = round(max(0.0, min(1.0, f_val)), 4)
        est_fidelity *= f_val
        per_junction.append({
            "overhang": o,
            "revcomp": rc,
            "watson_crick_count": correct_cnt,
            "misligation_count": mislig_cnt,
            "estimated_fidelity": f_rounded,
        })
        if correct_cnt < 250:
            conflicts.append({
                "kind": "low_ligation_efficiency",
                "overhang_a": o,
                "overhang_b": rc,
                "observed_ligation_count": correct_cnt,
                "mismatches": 0,
                "wobble_pairs": 0,
                "severity": "medium" if correct_cnt < 150 else "low",
                "detail": f"Overhang {o}/{rc} has low empirical ligation count ({correct_cnt} vs typical ~400-800) in {dataset_label}.",
            })

    # Enumerate exact empirical pairwise cross-ligation events (order-independent)
    n = len(ohs)
    seen_pairs: set[tuple[str, str]] = set()
    for i in range(n):
        for j in range(i + 1, n):
            a, a_rc = ohs[i], rcs[i]
            b, b_rc = ohs[j], rcs[j]
            if a == b or a == b_rc:
                key = (a, b) if a <= b else (b, a)
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    conflicts.append({
                        "kind": "exact_collision",
                        "overhang_a": a,
                        "overhang_b": b,
                        "orientation": "same_strand" if a == b else "revcomp",
                        "observed_ligation_count": mat[a].get(a_rc, 0),
                        "mismatches": 0,
                        "wobble_pairs": 0,
                        "severity": "high",
                        "detail": f"Overhang {a} collides exactly with {b}; assembly order is ambiguous.",
                    })
                continue
            for end_x, end_y, orient in ((a, b, "same_strand"), (a, b_rc, "revcomp"), (a_rc, b, "revcomp"), (a_rc, b_rc, "same_strand")):
                obs = mat[end_x].get(end_y, 0)
                if obs <= 0:
                    continue
                pair_key = (end_x, end_y) if end_x <= end_y else (end_y, end_x)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                # Compare overhang end_x against complementary partner rc(end_y) to count mismatches/G:T wobbles.
                partner_sense = reverse_complement(end_y)
                mm = sum(x != y for x, y in zip(end_x, partner_sense))
                wobbles = sum(1 for x, y in zip(end_x, partner_sense) if x != y and (is_gt_wobble(x, y) or is_gt_wobble(y, x)))
                wc_ref = max(1, min(mat[a].get(a_rc, 1), mat[b].get(b_rc, 1)))
                frac = round(obs / wc_ref, 4)
                if obs >= 3 or frac >= 0.01 or (mm == 1 and wobbles >= 1 and obs >= 1):
                    sev = "high" if (obs >= 25 or frac >= 0.08) else "medium" if (obs >= 8 or frac >= 0.025) else "low"
                    kind = (
                        "single_mismatch_gt_wobble"
                        if (mm == 1 and wobbles >= 1)
                        else ("empirical_gt_wobble_misligation" if wobbles > 0 else "empirical_cross_ligation")
                    )
                    conflicts.append({
                        "kind": kind,
                        "overhang_a": end_x,
                        "overhang_b": end_y,
                        "orientation": orient,
                        "observed_ligation_count": obs,
                        "relative_to_correct": frac,
                        "mismatches": mm,
                        "wobble_pairs": wobbles,
                        "severity": sev,
                        "detail": (
                            f"Empirical cross-ligation {end_x}×{end_y}: {obs} events "
                            f"({frac * 100:.1f}% of WC, {mm} mm, {wobbles} G:T wobble) in {dataset_label}."
                        ),
                    })

    # Compact observed ligation submatrix across unique sticky ends in reaction
    unique_ends = list(dict.fromkeys(pool))
    submatrix = {
        row_o: {col_o: mat[row_o].get(col_o, 0) for col_o in unique_ends if mat[row_o].get(col_o, 0) > 0}
        for row_o in unique_ends
    }
    conflicts.sort(key=lambda item: (-item.get("observed_ligation_count", 0), item["overhang_a"], item["overhang_b"]))
    est_rounded = round(max(0.0, min(1.0, est_fidelity)), 4)
    tier = "high" if est_rounded >= 0.90 else "medium" if est_rounded >= 0.70 else "low"
    return {
        "model": "pryor_2020_empirical_256x256_v1",
        "enzyme": enzyme,
        "dataset": dataset_label,
        **({"calibrated_proxy_enzyme": proxy} if proxy else {}),
        "source": data_meta["source"],
        "doi": data_meta["doi"],
        "estimated_assembly_fidelity": est_rounded,
        "fidelity_tier": tier,
        "per_overhang": per_junction,
        "conflict_count": len(conflicts),
        "overhang_conflicts": conflicts,
        "ligation_matrix_subset": submatrix,
    }

def _find_part_cds_spans(part: AssemblyPart, seq: str, features: list[dict]) -> list[tuple[int, int, Literal[1, -1], str]]:
    """Locate CDS spans (start, end, strand, source) for Golden Gate synonymous domestication."""
    spans: list[tuple[int, int, Literal[1, -1], str]] = []
    if part.cds_start is not None and part.cds_end is not None and part.cds_end <= len(seq):
        spans.append((part.cds_start, part.cds_end, part.cds_strand, "user_declared"))
    for f in features:
        if f.get("type") == "CDS":
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                s, e = segs[0]["start"], segs[0]["end"]
                st = segs[0].get("strand", 1)
                if 0 <= s < e <= len(seq):
                    spans.append((s, e, -1 if st == -1 else 1, "genbank_cds"))
    if not spans:
        # Auto-detect ORFs >= 30 aa to assist domestication automatically.
        orf_scan = find_orfs_in_sequence(seq, topology="linear", min_aa=30, max_orfs=20)
        for orf in orf_scan["orfs"]:
            orf_strand: Literal[1, -1] = -1 if orf["strand"] == -1 else 1
            spans.append((orf["start"], orf["end"], orf_strand, "auto_detected_orf"))
    return spans

def _plan_silent_domestication(
    part_name: str,
    part_index: int,
    seq: str,
    site_start: int,
    site_end: int,
    enzyme: str,
    site_motif: str,
    cds_spans: list[tuple[int, int, Literal[1, -1], str]],
    conditions: Conditions,
    target_tm: float,
    avoid_overhangs: set[str] | None = None,
) -> dict | None:
    """Recommend a silent codon mutation + primers to remove an internal Type IIS site inside a CDS."""
    site_rc = reverse_complement(site_motif)
    table = CodonTable.unambiguous_dna_by_id[1]
    codon_to_aa = dict(table.forward_table)
    for stop in table.stop_codons:
        codon_to_aa[stop] = "*"
    aa_to_codons: dict[str, list[str]] = {}
    for cod, aa in codon_to_aa.items():
        aa_to_codons.setdefault(aa, []).append(cod)
    # Use E. coli preference weights as tie-breaker for common cloning hosts.
    pref_weight = {c: w for entries in HOST_CODONS["ecoli"].values() for c, w in entries}

    for cds_s, cds_e, cds_strand, cds_source in cds_spans:
        if not (cds_s <= site_start and site_end <= cds_e):
            continue
        cds_len = cds_e - cds_s
        if cds_len < 6:
            continue
        cds_dna = seq[cds_s:cds_e]
        if cds_strand == -1:
            cds_dna = reverse_complement(cds_dna)
            rel_s = cds_e - site_end
            rel_e = cds_e - site_start
        else:
            rel_s = site_start - cds_s
            rel_e = site_end - cds_s

        first_codon = rel_s // 3
        last_codon = min((len(cds_dna) // 3) - 1, (rel_e - 1) // 3)
        best_opt = None
        for c_idx in range(first_codon, last_codon + 1):
            c_start = c_idx * 3
            orig_codon = cds_dna[c_start:c_start + 3]
            if len(orig_codon) != 3 or orig_codon not in codon_to_aa:
                continue
            aa = codon_to_aa[orig_codon]
            for alt_codon in aa_to_codons.get(aa, []):
                if alt_codon == orig_codon:
                    continue
                # Map edit back to forward-strand coordinates of `seq`
                if cds_strand == 1:
                    dna_s = cds_s + c_start
                    dna_e = dna_s + 3
                    rep_bases = alt_codon
                else:
                    dna_e = cds_e - c_start
                    dna_s = dna_e - 3
                    rep_bases = reverse_complement(alt_codon)
                mutated = seq[:dna_s] + rep_bases + seq[dna_e:]
                # Verify site is destroyed locally without introducing a new site nearby.
                win_s = max(0, dna_s - len(site_motif))
                win_e = min(len(mutated), dna_e + len(site_motif))
                local_win = mutated[win_s:win_e]
                if site_motif in local_win or site_rc in local_win:
                    continue
                diffs = sum(a != b for a, b in zip(orig_codon, alt_codon))
                score = (diffs, -pref_weight.get(alt_codon, 0.2))
                if best_opt is None or score < best_opt[0]:
                    best_opt = (score, c_idx, aa, orig_codon, alt_codon, dna_s, dna_e, seq[dna_s:dna_e], rep_bases)

        if best_opt is not None:
            _, c_idx, aa, orig_codon, alt_codon, dna_s, dna_e, orig_bases, rep_bases = best_opt
            primers = None
            if dna_s >= 20 and (len(seq) - dna_e) >= 20:
                mut_res = design_mutagenesis(
                    MutagenesisInput(
                        sequence=seq,
                        start=dna_s,
                        end=dna_e,
                        replacement=rep_bases,
                        strategy="back_to_back",
                        target_tm_c=target_tm,
                        cds_start=cds_s,
                        cds_end=cds_e,
                        cds_strand=cds_strand,
                        conditions=conditions,
                    )
                )
                primers = mut_res["designs"]["back_to_back"]
            # Pick a high-fidelity, non-palindromic one-pot split-junction overhang covering the mutated base(s).
            mutated_seq = seq[:dna_s] + rep_bases + seq[dna_e:]
            spec = TYPE_IIS_ENZYMES[enzyme]
            oh_len = spec["overhang_len"]
            diff_positions = [p for p in range(dna_s, dna_e) if mutated_seq[p] != seq[p]] or [dna_s]
            avoid_pool = set(avoid_overhangs or ())
            avoid_pool |= {reverse_complement(o) for o in avoid_pool}
            cand_starts = range(
                max(0, min(diff_positions) - oh_len + 1),
                min(len(mutated_seq) - oh_len, max(diff_positions)) + 1,
            )
            best_split = None
            for st in cand_starts:
                cand_oh = mutated_seq[st:st + oh_len]
                if len(cand_oh) != oh_len:
                    continue
                pen = 0
                if cand_oh == reverse_complement(cand_oh):
                    pen += 100
                if cand_oh in avoid_pool:
                    pen += 80
                if len(set(cand_oh)) == 1:
                    pen += 40
                if cand_oh.count("G") + cand_oh.count("C") in {0, oh_len}:
                    pen += 10
                rank = (pen, abs(st - dna_s))
                if best_split is None or rank < best_split[0]:
                    best_split = (rank, cand_oh)
            split_oh = best_split[1] if best_split is not None else mutated_seq[max(0, min(dna_s, len(mutated_seq) - oh_len)):][:oh_len]
            return {
                "part_index": part_index,
                "part_name": part_name,
                "enzyme": enzyme,
                "site_interval": {"start": site_start, "end": site_end},
                "cds_interval": {"start": cds_s, "end": cds_e, "strand": cds_strand, "source": cds_source},
                "codon_index_1based": c_idx + 1,
                "amino_acid": aa,
                "original_codon": orig_codon,
                "suggested_codon": alt_codon,
                "dna_edit": {"start": dna_s, "end": dna_e, "original_bases": orig_bases, "replacement_bases": rep_bases},
                "protein_preserved": True,
                "one_pot_split_overhang": split_oh,
                "domestication_primers": primers,
            }
    return None

def design_golden_gate(body: GoldenGateInput, store=None) -> dict:
    spec = TYPE_IIS_ENZYMES[body.enzyme]
    site = spec["site"]
    site_rc = reverse_complement(site)
    oh_len = spec["overhang_len"]
    spacer = "A" * spec["spacer"]
    clamp = spec["clamp"]

    resolved_parts: list[dict[str, Any]] = []
    for part in body.parts:
        seq, feats = resolve_part(store, part)
        seq = clean_acgt_part(part.name, seq, min_len=body.min_core_bp)
        resolved_parts.append({"name": part.name, "sequence": seq, "features": feats, "part": part})

    k = len(resolved_parts)
    oh_count = k if body.circular else k + 1
    overhangs, effective_mode, warnings = _select_gg_overhangs(
        oh_count, oh_len, body.overhangs, resolved_parts, body.mode, circular=body.circular, enzyme=body.enzyme
    )
    avoid_oh_set = set(overhangs)

    internal_sites = []
    domestication_plans = []
    for idx, rp in enumerate(resolved_parts, start=1):
        rp_part: AssemblyPart = rp["part"]
        seq, feats = rp["sequence"], rp["features"]
        cds_spans = _find_part_cds_spans(rp_part, seq, feats)
        for strand, motif in ((1, site), (-1, site_rc)):
            pos = seq.find(motif)
            while pos != -1:
                plan = _plan_silent_domestication(
                    rp_part.name, idx, seq, pos, pos + len(motif), body.enzyme, site,
                    cds_spans, body.conditions, body.target_anneal_tm_c,
                    avoid_overhangs=avoid_oh_set,
                )
                entry = {
                    "part_index": idx,
                    "part_name": rp_part.name,
                    "enzyme": body.enzyme,
                    "start": pos,
                    "end": pos + len(motif),
                    "strand": strand,
                    **({"domestication_plan": plan} if plan is not None else {}),
                }
                internal_sites.append(entry)
                if plan is not None:
                    domestication_plans.append(plan)
                    avoid_oh_set.add(plan["one_pot_split_overhang"])
                pos = seq.find(motif, pos + 1)

    fidelity = evaluate_gg_fidelity(overhangs, enzyme=body.enzyme)
    if fidelity["fidelity_tier"] == "low":
        warnings.append("LOW_ESTIMATED_OVERHANG_LIGATION_FIDELITY")
    if internal_sites:
        warnings.append("INTERNAL_TYPE_IIS_SITE_DETECTED_DOMESTICATION_REQUIRED")

    part_plans = []
    assembled = []
    assembled_features = []
    offset = 0

    for i, rpart in enumerate(resolved_parts):
        seq = rpart["sequence"]
        left_oh = overhangs[i]
        right_oh = overhangs[(i + 1) % k] if body.circular else overhangs[i + 1]
        f_core, f_core_tm = pick_core_primer(seq, body.target_anneal_tm_c, body.min_core_bp, body.max_core_bp, body.conditions)
        rc_end = reverse_complement(seq[-body.max_core_bp:])
        r_core, r_core_tm = pick_core_primer(rc_end, body.target_anneal_tm_c, body.min_core_bp, body.max_core_bp, body.conditions)

        if effective_mode == "seamless":
            # left_oh is already the first oh_len bp of f_core; right_oh is the first oh_len bp of next part
            # (or, for the final part of a linear assembly, the last oh_len bp already present at the 5' of r_core).
            f_tail = clamp + site + spacer
            r_tail = (clamp + site + spacer) if (not body.circular and i == k - 1) else (
                clamp + site + spacer + reverse_complement(right_oh)
            )
            piece = seq
        else:
            f_tail = clamp + site + spacer + left_oh
            r_tail = clamp + site + spacer + reverse_complement(right_oh)
            piece = left_oh + seq

        f_full = f_tail + f_core
        r_full = r_tail + r_core
        assembled.append(piece)
        part_start = offset + (0 if effective_mode == "seamless" else oh_len)
        assembled_features.append({
            "type": "misc_feature",
            "segments": [{"start": part_start, "end": part_start + len(seq), "strand": 1}],
            "qualifiers": {"label": [rpart["name"]], "note": [f"Golden Gate ({body.enzyme}) part"]},
        })
        for f in rpart["features"]:
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                assembled_features.append({
                    **f,
                    "segments": [{**segs[0], "start": segs[0]["start"] + part_start, "end": segs[0]["end"] + part_start}],
                })
        part_plans.append({
            "part_index": i + 1,
            "name": rpart["name"],
            "left_overhang": left_oh,
            "right_overhang": right_oh,
            "part_length_bp": len(seq),
            "construct_interval": {"start": part_start, "end": part_start + len(seq)},
            "forward": {
                "sequence": f_full,
                "five_prime_tail": f_tail,
                "annealing_core": f_core,
                "annealing_tm_c": f_core_tm,
                **primer_metrics(f_full, body.conditions),
            },
            "reverse": {
                "sequence": r_full,
                "five_prime_tail": r_tail,
                "annealing_core": r_core,
                "annealing_tm_c": r_core_tm,
                **primer_metrics(r_full, body.conditions),
            },
        })
        offset += len(piece)

    if not body.circular and effective_mode == "scarred":
        assembled.append(overhangs[-1])
    construct_seq = "".join(assembled)

    # Detect any Type IIS recognition sites accidentally created across overhang/part junctions (including circular wrap).
    part_intervals = [(p["construct_interval"]["start"], p["construct_interval"]["end"]) for p in part_plans]
    c_len = len(construct_seq)
    scan_seq = construct_seq + construct_seq[:len(site) - 1] if body.circular else construct_seq
    scan_lim = c_len if body.circular else max(0, c_len - len(site) + 1)
    recreated_junction_sites: list[dict] = []
    for strand, motif in ((1, site), (-1, site_rc)):
        pos = scan_seq.find(motif)
        while pos != -1 and pos < scan_lim:
            end_pos = pos + len(site)
            inside_part = any(ps <= pos and end_pos <= pe for ps, pe in part_intervals)
            if not inside_part:
                recreated_junction_sites.append({
                    "enzyme": body.enzyme,
                    "start": pos,
                    "end": end_pos % c_len if (body.circular and end_pos > c_len) else end_pos,
                    "strand": strand,
                    "wraps_origin": body.circular and end_pos > c_len,
                })
            pos = scan_seq.find(motif, pos + 1)
    if recreated_junction_sites:
        warnings.append("JUNCTION_RECREATES_TYPE_IIS_SITE")
    warnings.append("EXPERIMENTAL_VALIDATION_NOT_PERFORMED")

    saved_record = None
    if body.save_to_project_id and store is not None:
        cname = body.construct_name or (f"GG_{body.enzyme}_" + "_".join(p["name"] for p in resolved_parts))[:180]
        gg_parents = [
            {
                "role": f"part_{idx + 1}",
                "name": rp["part"].name,
                "project_id": rp["part"].project_id,
                "sequence_id": rp["part"].sequence_id,
                "revision": rp["part"].revision,
                "start": rp["part"].start,
                "end": rp["part"].end,
                "reverse_complement": rp["part"].reverse_complement,
                "length_bp": len(rp["sequence"]),
                "sha256": sha256(rp["sequence"]),
            }
            for idx, rp in enumerate(resolved_parts)
        ]
        gg_primers = [
            {
                "name": f"{pp['name']}_{'F' if side == 'forward' else 'R'}",
                "part": pp["name"],
                "direction": side,
                "sequence": pp[side]["sequence"],
                "annealing_tm_c": pp[side]["annealing_tm_c"],
            }
            for pp in part_plans
            for side in ("forward", "reverse")
        ]
        saved_record = save_construct(
            store, body.save_to_project_id, cname, construct_seq,
            "circular" if body.circular else "linear", assembled_features,
            description=f"Golden Gate ({body.enzyme}, {effective_mode}) assembly of {k} parts",
            lineage={
                "operation": "golden_gate",
                "method": "golden_gate_assembly_v2",
                "parents": gg_parents,
                "primers": gg_primers,
                "parameters": {
                    "enzyme": body.enzyme,
                    "mode": effective_mode,
                    "circular": body.circular,
                    "overhangs": overhangs,
                    "estimated_fidelity": fidelity["estimated_assembly_fidelity"],
                },
            },
        )

    return {
        "method": "golden_gate_assembly_v2",
        "enzyme": body.enzyme,
        "recognition_site": site,
        "mode": effective_mode,
        "circular": body.circular,
        "overhangs": overhangs,
        "ligation_fidelity": fidelity,
        "internal_sites": internal_sites,
        "recreated_junction_sites": recreated_junction_sites,
        "domestication_plans": domestication_plans,
        "construct_length_bp": len(construct_seq),
        "construct_sha256": sha256(construct_seq),
        "construct_sequence": construct_seq,
        "parts": part_plans,
        "warnings": warnings,
        "validation": "untested",
        **({"saved_sequence": saved_record} if saved_record else {}),
    }

def design_mutagenesis(body: MutagenesisInput, store=None) -> dict:
    rec = resolve_record(store, body)
    seq = normalized(rec["sequence"])
    if not re.fullmatch(r"[ACGT]+", seq):
        raise ApiError(422, "AMBIGUOUS_TEMPLATE", "Mutagenesis requires unambiguous ACGT template sequence")
    n = len(seq)
    if body.end > n:
        raise ApiError(422, "INVALID_INTERVAL", f"Edit interval [{body.start}, {body.end}) exceeds template length {n}")
    if (body.start < 20 or (n - body.end) < 20) and rec.get("topology", "linear") != "circular":
        raise ApiError(422, "INSUFFICIENT_FLANK", "At least 20 bp of flanking sequence on each side is required")
    if rec.get("topology", "linear") == "circular" and n < 40:
        raise ApiError(422, "INSUFFICIENT_FLANK", "Circular mutagenesis requires a template of at least 40 bp")

    topology = rec.get("topology", "linear")
    rep = body.replacement.upper()
    original_slice = seq[body.start:body.end]
    if original_slice == rep:
        raise ApiError(422, "NO_CHANGE", "Replacement sequence is identical to the original span")

    mutant_seq = seq[:body.start] + rep + seq[body.end:]
    delta_len = len(rep) - (body.end - body.start)
    edit_kind = (
        "insertion" if body.start == body.end
        else "deletion" if not rep
        else "substitution" if len(rep) == (body.end - body.start)
        else "indel"
    )

    # Extract flanking arms safely (wrapping if circular)
    def left_flank(length: int) -> str:
        length = min(length, n)
        if body.start >= length:
            return seq[body.start - length:body.start]
        return circular_slice(seq, (body.start - length) % n, length)

    def right_flank(length: int) -> str:
        length = min(length, n)
        if body.end + length <= n:
            return seq[body.end:body.end + length]
        return circular_slice(seq, body.end % n, length)

    designs: dict[str, dict] = {}
    if body.strategy in {"both", "back_to_back"}:
        # Q5 / Inverse PCR back-to-back design
        r_arm_seq = right_flank(35)
        f_core, f_core_tm = pick_core_primer(r_arm_seq, body.target_tm_c, 18, 32, body.conditions)
        l_arm_rc = reverse_complement(left_flank(35))
        r_core, r_core_tm = pick_core_primer(l_arm_rc, body.target_tm_c, 18, 32, body.conditions)
        f_full = rep + f_core
        designs["back_to_back"] = {
            "description": "Back-to-back exponential amplification (Q5/KLD style); mutation carried on forward 5' end.",
            "forward": {
                "sequence": f_full,
                "five_prime_edit": rep,
                "annealing_core": f_core,
                "annealing_tm_c": f_core_tm,
                **primer_metrics(f_full, body.conditions),
            },
            "reverse": {
                "sequence": r_core,
                "annealing_core": r_core,
                "annealing_tm_c": r_core_tm,
                **primer_metrics(r_core, body.conditions),
            },
        }

    if body.strategy in {"both", "overlapping"}:
        # QuikChange-style overlapping complementary pair centered on mutation
        cond = conditions_kwargs(body.conditions)
        arm = 11
        best_oligo = left_flank(arm) + rep + right_flank(arm)
        target_overlap_tm = max(body.target_tm_c + 10.0, 72.0)
        while arm <= 22:
            cand = left_flank(arm) + rep + right_flank(arm)
            tm = safe_calc_tm(cand, **cond)
            best_oligo = cand
            if tm >= target_overlap_tm and len(cand) >= 25:
                break
            arm += 1
        rev_oligo = reverse_complement(best_oligo)
        designs["overlapping"] = {
            "description": "Overlapping complementary mutagenesis pair (QuikChange style).",
            "forward": {"sequence": best_oligo, **primer_metrics(best_oligo, body.conditions)},
            "reverse": {"sequence": rev_oligo, **primer_metrics(rev_oligo, body.conditions)},
        }

    if body.cds_start is not None and body.cds_end is not None and body.cds_end > n:
        raise ApiError(422, "INVALID_CDS_INTERVAL", "CDS interval exceeds template length")
    protein_effect = evaluate_mutagenesis_cds(
        seq,
        body.start,
        body.end,
        rep,
        rec.get("features", []),
        body.genetic_code,
        cds_start=body.cds_start,
        cds_end=body.cds_end,
        cds_strand=body.cds_strand,
        strand_explicit="cds_strand" in body.model_fields_set,
    )

    saved_record = None
    if body.save_to_project_id and store is not None:
        cname = body.construct_name or f"{rec.get('name', 'template')}_mut_{body.start}_{edit_kind}"[:180]
        # Preserve and shift existing single- and multi-segment annotations onto the mutated construct.
        mut_len = len(mutant_seq)
        feats: list[dict] = []
        for orig_f in rec.get("features", []):
            segs = orig_f.get("segments") or []
            if not segs or any(seg.get("ref") for seg in segs):
                continue
            shifted_segs: list[dict] = []
            for seg in segs:
                s, e = int(seg["start"]), int(seg["end"])
                if e <= body.start:
                    ns, ne = s, e
                elif s >= body.end:
                    ns, ne = s + delta_len, e + delta_len
                elif s <= body.start and e >= body.end:
                    ns, ne = s, e + delta_len
                else:
                    ns = min(body.start, s)
                    ne = max(ns + 1, e + delta_len)
                if 0 <= ns < ne <= mut_len:
                    shifted_segs.append({**seg, "start": ns, "end": ne})
            if shifted_segs:
                feats.append({**orig_f, "segments": shifted_segs})
        note_parts = [f"Original: {original_slice or '-'} -> {rep or '-'}"]
        if protein_effect:
            changes = ",".join(protein_effect.get("changes", []))
            note_parts.append(f"Protein: {protein_effect['consequence']}" + (f" ({changes})" if changes else ""))
        feats.append({
            "type": "misc_feature",
            "segments": [{"start": body.start, "end": min(mut_len, max(body.start + 1, body.start + len(rep))), "strand": 1}],
            "qualifiers": {"label": [f"Mutation ({edit_kind})"], "note": ["; ".join(note_parts)]},
        })
        mut_primers = [
            {
                "name": f"mut_{strat}_{'F' if side == 'forward' else 'R'}",
                "strategy": strat,
                "direction": side,
                "sequence": pair[side]["sequence"],
                "tm_c": pair[side]["tm_c"],
            }
            for strat, pair in designs.items()
            for side in ("forward", "reverse")
        ]
        saved_record = save_construct(
            store, body.save_to_project_id, cname, mutant_seq, topology, feats,
            description=f"Site-directed mutagenesis ({edit_kind}) at [{body.start}, {body.end})",
            lineage={
                "operation": "mutagenesis",
                "method": "site_directed_mutagenesis_v1",
                "parents": [{
                    "role": "template",
                    "name": rec.get("name", "template"),
                    "project_id": body.project_id,
                    "sequence_id": body.sequence_id,
                    "revision": rec.get("revision"),
                    "length_bp": n,
                    "sha256": sha256(seq),
                }],
                "primers": mut_primers,
                "parameters": {
                    "edit_kind": edit_kind,
                    "start": body.start,
                    "end": body.end,
                    "original_bases": original_slice,
                    "replacement_bases": rep,
                    "strategy": body.strategy,
                },
            },
        )

    return {
        "method": "site_directed_mutagenesis_v1",
        "edit_kind": edit_kind,
        "original_interval": {"start": body.start, "end": body.end},
        "original_bases": original_slice,
        "replacement_bases": rep,
        "length_delta_bp": delta_len,
        "mutant_length_bp": len(mutant_seq),
        "mutant_sha256": sha256(mutant_seq),
        "mutant_sequence": mutant_seq,
        "designs": designs,
        **({"protein_effect": protein_effect} if protein_effect else {}),
        "warnings": ["EXPERIMENTAL_VALIDATION_NOT_PERFORMED"],
        **({"saved_sequence": saved_record} if saved_record else {}),
    }


# Common MCS cloning enzymes ordered by wet-lab reliability and cloning frequency.
_PREFERRED_MCS_ENZYMES = (
    "EcoRI", "BamHI", "HindIII", "XhoI", "NheI", "NcoI", "NdeI", "KpnI", "SacI",
    "SalI", "XbaI", "SpeI", "NotI", "AgeI", "PstI", "SphI", "BglII", "MluI",
    "ClaI", "AvrII", "AflII", "BsiWI", "SacII", "ApaI", "AscI", "PacI", "SbfI",
    "EcoRV", "SmaI", "PmeI",
)

# NEB cleavage-close-to-end protective 5' clamp lengths (bp beyond recognition site).
_PROTECTIVE_CLAMP_LEN: dict[str, int] = {
    "NotI": 8, "AscI": 8, "PacI": 8, "SbfI": 8, "PmeI": 8, "FseI": 8, "SwaI": 8,
    "NdeI": 7, "SalI": 6, "XhoI": 6, "EcoRI": 6, "BamHI": 6, "HindIII": 6,
    "KpnI": 6, "SacI": 6, "XbaI": 6, "SpeI": 6, "NheI": 6, "NcoI": 6,
    "AgeI": 6, "PstI": 6, "SphI": 6, "BglII": 6, "SmaI": 6, "EcoRV": 6,
    "MluI": 6, "ClaI": 6, "AvrII": 6, "AflII": 6, "BsiWI": 6, "SacII": 6, "ApaI": 6,
}

_CLAMP_CANDIDATES_6 = ("CGTACG", "GCTAGC", "ATCGTC", "TGCATC", "GACTAG", "CTAGTC", "ACAGTC", "GTCATG", "CATGAC", "TGACTG")
_CLAMP_CANDIDATES_7 = ("CGTACTG", "GCTATCG", "ATCGTAC", "TGCATAG", "GACTACG", "ACAGTCT")
_CLAMP_CANDIDATES_8 = ("ATAAGAAT", "TTGGCCTA", "ACGTACTG", "GACTAGCT", "TCAGTCAG", "CATGCATG")


class RestrictionCloningInput(StrictModel):
    vector: AssemblyPart
    insert: AssemblyPart
    circular: bool = True
    enzyme_5p: str | None = Field(default=None, max_length=32)
    enzyme_3p: str | None = Field(default=None, max_length=32)
    candidate_enzymes: list[str] | None = Field(default=None, max_length=200)
    mcs_start: int | None = Field(default=None, ge=0)
    mcs_end: int | None = Field(default=None, ge=1)
    vector_cds_start: int | None = Field(default=None, ge=0)
    vector_cds_end: int | None = Field(default=None, ge=1)
    insert_cds_offset: int = Field(default=0, ge=0, le=500)
    auto_fix_frame: bool = False
    genetic_code: int = Field(default=1, ge=1, le=33)
    target_anneal_tm_c: float = Field(default=60.0, ge=48.0, le=74.0)
    min_core_bp: int = Field(default=18, ge=12, le=30)
    max_core_bp: int = Field(default=32, ge=15, le=45)
    conditions: Conditions = Field(default_factory=Conditions)
    save_to_project_id: str | None = None
    construct_name: Name | None = None

    @model_validator(mode="after")
    def check_bounds(self):
        if self.min_core_bp > self.max_core_bp:
            raise ValueError("min_core_bp cannot exceed max_core_bp")
        if (self.mcs_start is None) != (self.mcs_end is None):
            raise ValueError("Provide mcs_start and mcs_end together")
        if self.mcs_start is not None and self.mcs_end is not None and self.mcs_end <= self.mcs_start:
            raise ValueError("mcs_end must exceed mcs_start")
        if (self.vector_cds_start is None) != (self.vector_cds_end is None):
            raise ValueError("Provide vector_cds_start and vector_cds_end together")
        if self.vector_cds_start is not None and self.vector_cds_end is not None and self.vector_cds_end <= self.vector_cds_start:
            raise ValueError("vector_cds_end must exceed vector_cds_start")
        return self


def _is_type_iip_in_site(enz) -> bool:
    site = str(enz.site).upper()
    if not re.fullmatch(r"[ACGT]{4,10}", site):
        return False
    # Biopython Restriction uses fst5 >= 0 (from 5' start) and fst3 <= 0 (offset from 3' end) for in-site cuts.
    return bool(
        enz.is_palindromic()
        and 0 <= int(enz.fst5) <= len(site)
        and -len(site) <= int(enz.fst3) <= 0
    )


def _resolve_type_iip_enzyme(name: str):
    enz = getattr(Restriction, name, None)
    if enz is None or not hasattr(enz, "site"):
        raise ApiError(422, "UNKNOWN_ENZYME", f"Restriction enzyme '{name}' was not found in REBASE.")
    site = str(enz.site).upper()
    if not re.fullmatch(r"[ACGT]{4,10}", site):
        raise ApiError(422, "UNSUPPORTED_ENZYME", f"Enzyme '{name}' has degenerate recognition site '{site}'.")
    if not _is_type_iip_in_site(enz):
        raise ApiError(422, "TYPE_IIS_NOT_SUPPORTED", f"'{name}' is not a palindromic in-site Type IIP enzyme; use Golden Gate cloning for Type IIS enzymes.")
    return enz


def _overhang_kind(enz) -> str:
    return {"5' overhang": "5'", "3' overhang": "3'", "blunt": "blunt"}.get(enz.overhang(), enz.overhang())


def _pick_protective_clamp(enzyme_name: str, site: str, avoid_sites: list[str]) -> str:
    req_len = _PROTECTIVE_CLAMP_LEN.get(enzyme_name, 8 if len(site) >= 8 else 6)
    pool = _CLAMP_CANDIDATES_8 if req_len >= 8 else (_CLAMP_CANDIDATES_7 if req_len == 7 else _CLAMP_CANDIDATES_6)
    forbidden = {m.upper() for m in avoid_sites if m} | {reverse_complement(m.upper()) for m in avoid_sites if m}
    for cand in pool:
        if cand == reverse_complement(cand):
            continue
        joined = cand + site
        if any(m in joined for m in forbidden if m != site or joined.count(m) > 1):
            continue
        return cand
    return ("ACGTACGT" if req_len >= 8 else "ATCGTAC"[:req_len])


def _describe_site_cut(enz, cut_0: int, seq_len: int) -> dict:
    site = str(enz.site).upper()
    site_start = (cut_0 - int(enz.fst5)) % seq_len
    return {
        "enzyme": enz.__name__,
        "recognition_site": site,
        "cut_position": cut_0,
        "site_start": site_start,
        "site_end": (site_start + len(site)) % seq_len if site_start + len(site) > seq_len else site_start + len(site),
        "top_cut_offset": int(enz.fst5),
        "overhang": _overhang_kind(enz),
        "overhang_sequence": str(enz.ovhgseq or ""),
        "elucidate": enz.elucidate(),
    }


def _evaluate_ligation_risk(e5, e3) -> tuple[bool, str, str, list[str], str]:
    """Classify directionality, self-ligation risk, and reverse-orientation risk for an enzyme pair."""
    ovh5 = _overhang_kind(e5)
    ovh3 = _overhang_kind(e3)
    seq5 = str(e5.ovhgseq or "").upper()
    seq3 = str(e3.ovhgseq or "").upper()
    warnings: list[str] = []

    if e5.__name__ == e3.__name__ or (str(e5.site).upper() == str(e3.site).upper() and int(e5.fst5) == int(e3.fst5)):
        warnings.append("SINGLE_ENZYME_REVERSE_ORIENTATION_AND_SELF_LIGATION_RISK")
        return (
            False,
            "high",
            "high",
            warnings,
            "Single-enzyme cloning is non-directional (50% reverse insertion) and causes high vector self-ligation; dephosphorylate vector (rSAP/CIP) and verify insert orientation or select two incompatible enzymes.",
        )
    if ovh5 == "blunt" and ovh3 == "blunt":
        warnings.append("BLUNT_END_NON_DIRECTIONAL_AND_SELF_LIGATION_RISK")
        return (
            False,
            "high",
            "high",
            warnings,
            "Double blunt-end ligation is non-directional and prone to vector self-ligation; dephosphorylate vector and screen orientation.",
        )
    if ovh5 == ovh3 and ovh5 != "blunt" and seq5 and seq5 == seq3:
        warnings.append("COMPATIBLE_COHESIVE_ENDS_SELF_LIGATION_AND_REVERSE_ORIENTATION_RISK")
        return (
            False,
            "high",
            "high",
            warnings,
            f"{e5.__name__} and {e3.__name__} produce compatible {ovh5} '{seq5}' sticky ends; vector can self-ligate and insert can ligate in reverse orientation.",
        )
    if "blunt" in {ovh5, ovh3}:
        warnings.append("HYBRID_BLUNT_STICKY_LIGATION_LOWER_EFFICIENCY")
        return (
            True,
            "low",
            "low",
            warnings,
            f"Directional ligation ({e5.__name__} {ovh5} + {e3.__name__} {ovh3}), but blunt end reduces ligation efficiency.",
        )
    return (
        True,
        "low",
        "low",
        warnings,
        f"Directional double-digest cloning with incompatible {e5.__name__} ({ovh5} {seq5}) and {e3.__name__} ({ovh3} {seq3}) cohesive ends.",
    )


def _check_vector_cds_frame(
    construct_seq: str,
    upstream_cds_start: int,
    insert_start: int,
    insert_cds_offset: int,
    junction_span_start: int,
    genetic_code: int,
) -> dict:
    """Verify reading-frame continuity and junction stop codons between upstream vector CDS and insert."""
    insert_coding_start = insert_start + insert_cds_offset
    dist = insert_coding_start - upstream_cds_start
    rem = dist % 3
    in_frame = rem == 0
    rec_spacer = (3 - rem) % 3
    # Translate from upstream_cds_start across the cloning junction into the first 10 codons of the insert.
    end_t = min(len(construct_seq), insert_coding_start + 30)
    span_len = max(0, end_t - upstream_cds_start)
    usable = span_len - (span_len % 3)
    full_aa = str(Seq(construct_seq[upstream_cds_start:upstream_cds_start + usable]).translate(table=genetic_code)) if usable >= 3 else ""
    j_codon_start = max(0, (junction_span_start - upstream_cds_start) // 3)
    j_codon_end = min(len(full_aa), max(j_codon_start + 1, (insert_coding_start - upstream_cds_start + 15) // 3))
    junction_aa = full_aa[j_codon_start:j_codon_end]
    premature_stop = "*" in junction_aa
    return {
        "checked": True,
        "upstream_cds_start": upstream_cds_start,
        "insert_coding_start": insert_coding_start,
        "distance_bp": dist,
        "frame_shift_bp": rem,
        "in_frame": in_frame,
        "recommended_spacer_bp": rec_spacer,
        "junction_translation": junction_aa,
        "premature_stop_in_junction": premature_stop,
    }


def _pick_frame_spacer(
    spacer_bp: int,
    *,
    construct_prefix: str,
    insert_seq: str,
    upstream_cds_start: int,
    site_5_start_in_construct: int,
    insert_cds_offset: int,
    avoid_sites: list[str],
    genetic_code: int,
) -> str:
    if spacer_bp <= 0:
        return ""
    candidates = ("G", "C", "A", "T") if spacer_bp == 1 else ("GA", "GC", "CA", "CG", "GG", "CC", "AG", "AC")
    forbidden = {m.upper() for m in avoid_sites if m} | {reverse_complement(m.upper()) for m in avoid_sites if m}
    best = candidates[0]
    for cand in candidates:
        trial_construct = construct_prefix + cand + insert_seq
        local_win = construct_prefix[-10:] + cand + insert_seq[:10]
        if any(m in local_win and local_win.count(m) > (construct_prefix[-10:] + insert_seq[:10]).count(m) for m in forbidden):
            continue
        chk = _check_vector_cds_frame(
            trial_construct,
            upstream_cds_start,
            len(construct_prefix) + len(cand),
            insert_cds_offset,
            site_5_start_in_construct,
            genetic_code,
        )
        if chk["in_frame"] and not chk["premature_stop_in_junction"]:
            return cand
        best = cand
    return best


def design_restriction_cloning(body: RestrictionCloningInput, store=None) -> dict:
    """Design a traditional double-digest restriction-ligation cloning strategy with frame and self-ligation checks."""
    if body.genetic_code not in CodonTable.unambiguous_dna_by_id:
        raise ApiError(422, "INVALID_GENETIC_CODE", f"Unknown NCBI genetic code table {body.genetic_code}")

    vec_seq_raw, vec_feats = resolve_part(store, body.vector)
    ins_seq_raw, ins_feats = resolve_part(store, body.insert)
    vec_seq = clean_acgt_part(body.vector.name, vec_seq_raw, min_len=30)
    ins_seq = clean_acgt_part(body.insert.name, ins_seq_raw, min_len=body.min_core_bp)
    v_len = len(vec_seq)
    i_len = len(ins_seq)
    linear_vec = not body.circular

    if body.mcs_end is not None and body.mcs_end > v_len:
        raise ApiError(422, "INVALID_MCS_INTERVAL", f"MCS interval exceeds vector length {v_len}.")
    if body.vector_cds_end is not None and body.vector_cds_end > v_len:
        raise ApiError(422, "INVALID_CDS_INTERVAL", f"Vector CDS interval exceeds vector length {v_len}.")
    if body.insert_cds_offset >= i_len:
        raise ApiError(422, "INVALID_INSERT_OFFSET", "insert_cds_offset must be smaller than insert length.")

    # 1. Screen candidate compatible Type IIP enzymes (1 cut in vector, 0 cuts in insert).
    if body.candidate_enzymes:
        pool_enzymes = [_resolve_type_iip_enzyme(name) for name in body.candidate_enzymes]
    else:
        preferred = [_resolve_type_iip_enzyme(name) for name in _PREFERRED_MCS_ENZYMES if hasattr(Restriction, name)]
        pref_names = {e.__name__ for e in preferred}
        extras = [
            e for e in CommOnly
            if e.__name__ not in pref_names
            and len(str(e.site)) in (6, 8)
            and _is_type_iip_in_site(e)
        ]
        pool_enzymes = preferred + extras

    batch = RestrictionBatch(pool_enzymes)
    vec_hits = batch.search(Seq(vec_seq), linear=linear_vec)
    ins_hits = batch.search(Seq(ins_seq), linear=True)
    pref_rank = {name: idx for idx, name in enumerate(_PREFERRED_MCS_ENZYMES)}

    compatible_single_cutters: list[tuple[Any, int]] = []
    for enz in pool_enzymes:
        v_pos = vec_hits.get(enz, [])
        i_pos = ins_hits.get(enz, [])
        if len(v_pos) != 1 or len(i_pos) != 0:
            continue
        cut_0 = (v_pos[0] - 1) % v_len
        if (
            body.mcs_start is not None
            and body.mcs_end is not None
            and not (body.mcs_start <= cut_0 <= body.mcs_end)
        ):
            continue
        compatible_single_cutters.append((enz, cut_0))

    # Build vector feature exclusion intervals so auto-screening avoids deleting vector backbone elements.
    protected_spans = [
        (int(seg["start"]), int(seg["end"]))
        for f in vec_feats
        if f.get("type") in {"rep_origin", "CDS", "promoter", "terminator"}
        for seg in (f.get("segments") or [])
        if not seg.get("ref") and int(seg["end"]) > int(seg["start"])
    ]

    def _stuffer_hits_protected(c5: int, c3: int) -> int:
        if c5 < c3:
            return sum(1 for s, e in protected_spans if min(e, c3) - max(s, c5) > 20)
        return sum(1 for s, e in protected_spans if (min(e, v_len) - max(s, c5) > 20) or (min(e, c3) - max(s, 0) > 20))

    # Score compatible enzyme pairs for auto-selection & recommendations.
    recommended_pairs: list[dict] = []
    scored_pairs: list[tuple[tuple[Any, ...], Any, int, Any, int]] = []
    for i, (e5, c5) in enumerate(compatible_single_cutters):
        for j, (e3, c3) in enumerate(compatible_single_cutters):
            if i == j or c5 == c3:
                continue
            if linear_vec and c5 >= c3:
                continue
            stuffer = (c3 - c5) if c5 < c3 else (v_len - c5 + c3)
            if stuffer > max(300, int(0.45 * v_len)):
                continue
            directional, self_risk, orient_risk, _, _ = _evaluate_ligation_risk(e5, e3)
            ovh5, ovh3 = _overhang_kind(e5), _overhang_kind(e3)
            prot_hits = _stuffer_hits_protected(c5, c3)
            rank_score = (
                0 if (directional and self_risk == "low" and ovh5 != "blunt" and ovh3 != "blunt") else 1,
                0 if directional else 1,
                prot_hits,
                1 if stuffer < 6 else 0,
                pref_rank.get(e5.__name__, 50) + pref_rank.get(e3.__name__, 50),
                stuffer,
                e5.__name__,
                e3.__name__,
            )
            scored_pairs.append((rank_score, e5, c5, e3, c3))

    scored_pairs.sort(key=lambda item: item[0])
    for _, e5, c5, e3, c3 in scored_pairs[:10]:
        stuffer = (c3 - c5) if c5 < c3 else (v_len - c5 + c3)
        directional, self_risk, orient_risk, _, _ = _evaluate_ligation_risk(e5, e3)
        recommended_pairs.append({
            "enzyme_5p": e5.__name__,
            "enzyme_3p": e3.__name__,
            "cut_5p": c5,
            "cut_3p": c3,
            "excised_stuffer_bp": stuffer,
            "overhang_5p": _overhang_kind(e5),
            "overhang_3p": _overhang_kind(e3),
            "directional": directional,
            "self_ligation_risk": self_risk,
            "orientation_risk": orient_risk,
        })

    # 2. Choose the active enzyme pair (explicit or auto-screened).
    selection_mode = "explicit"
    warnings: list[str] = []
    if body.enzyme_5p or body.enzyme_3p:
        name5 = body.enzyme_5p or body.enzyme_3p
        name3 = body.enzyme_3p or body.enzyme_5p
        assert name5 is not None and name3 is not None
        e5 = _resolve_type_iip_enzyme(name5)
        e3 = _resolve_type_iip_enzyme(name3)
        v5 = e5.search(Seq(vec_seq), linear=linear_vec)
        v3 = e3.search(Seq(vec_seq), linear=linear_vec)
        if len(v5) != 1:
            raise ApiError(422, "VECTOR_ENZYME_CUT_COUNT", f"5' enzyme {e5.__name__} must cut vector once (found {len(v5)} cuts).")
        if len(v3) != 1:
            raise ApiError(422, "VECTOR_ENZYME_CUT_COUNT", f"3' enzyme {e3.__name__} must cut vector once (found {len(v3)} cuts).")
        c5 = (v5[0] - 1) % v_len
        c3 = (v3[0] - 1) % v_len
        if linear_vec and c5 > c3:
            raise ApiError(422, "INVALID_ENZYME_ORDER", f"On a linear vector, {e5.__name__} (cut {c5}) must precede {e3.__name__} (cut {c3}).")
        ins_cuts_5 = [(p - 1) % i_len for p in e5.search(Seq(ins_seq), linear=True)]
        ins_cuts_3 = [(p - 1) % i_len for p in e3.search(Seq(ins_seq), linear=True)]
        if ins_cuts_5:
            warnings.append(f"INTERNAL_{e5.__name__.upper()}_SITE_IN_INSERT")
        if ins_cuts_3 and e3.__name__ != e5.__name__:
            warnings.append(f"INTERNAL_{e3.__name__.upper()}_SITE_IN_INSERT")
    else:
        selection_mode = "auto_screened"
        if not scored_pairs:
            raise ApiError(
                422,
                "NO_COMPATIBLE_ENZYME_PAIR",
                "No compatible double-digest enzyme pair found (single-cut on vector, zero-cut on insert).",
                {"compatible_single_cutters": [e.__name__ for e, _ in compatible_single_cutters[:20]]},
            )
        _, e5, c5, e3, c3 = scored_pairs[0]
        ins_cuts_5 = []
        ins_cuts_3 = []

    directional, self_risk, orient_risk, risk_warnings, risk_note = _evaluate_ligation_risk(e5, e3)
    warnings.extend(risk_warnings)

    site_5 = str(e5.site).upper()
    site_3 = str(e3.site).upper()
    cut_off_5 = int(e5.fst5)
    cut_off_3 = int(e3.fst5)
    site_3_rev = reverse_complement(site_3)

    # 3. Locate upstream vector CDS for reading-frame verification.
    upstream_cds_start: int | None = None
    upstream_cds_source: str | None = None
    if body.vector_cds_start is not None:
        upstream_cds_start = body.vector_cds_start
        upstream_cds_source = "user_declared"
    else:
        # Auto-detect forward CDS in vector starting upstream of c5 and overlapping or ending within 60 bp of c5.
        candidates_cds = []
        for f in vec_feats:
            if f.get("type") != "CDS":
                continue
            segs = f.get("segments") or []
            if len(segs) != 1 or segs[0].get("ref") or segs[0].get("strand", 1) == -1:
                continue
            cs, ce = int(segs[0]["start"]), int(segs[0]["end"])
            if cs < c5 and ce >= max(0, c5 - 60):
                candidates_cds.append((abs(c5 - ce), cs))
        if candidates_cds:
            candidates_cds.sort()
            upstream_cds_start = candidates_cds[0][1]
            upstream_cds_source = "vector_cds_feature"

    # 4. Assemble construct and optionally repair frameshift with a minimal 1-2 bp 5' frame spacer.
    wraps_stuffer = (c5 > c3) and body.circular

    def _build_construct(spacer_5: str) -> tuple[str, int, int, int]:
        digested_insert = site_5[cut_off_5:] + spacer_5 + ins_seq + site_3[:cut_off_3]
        if wraps_stuffer:
            backbone = vec_seq[c3:c5]
            construct = backbone + digested_insert
            ins_s = len(backbone) + len(site_5) - cut_off_5 + len(spacer_5)
            excised = v_len - c5 + c3
            s5_in_c = len(backbone) - cut_off_5
        else:
            construct = vec_seq[:c5] + digested_insert + vec_seq[c3:]
            ins_s = c5 + len(site_5) - cut_off_5 + len(spacer_5)
            excised = c3 - c5
            s5_in_c = max(0, c5 - cut_off_5)
        return construct, ins_s, excised, s5_in_c

    spacer_5 = ""
    construct_seq, insert_start, excised_bp, site5_start_c = _build_construct(spacer_5)

    frame_check: dict = {"checked": False, "reason": "No upstream vector CDS specified or detected."}
    if upstream_cds_start is not None:
        mapped_cds_start = (upstream_cds_start - c3) if wraps_stuffer else upstream_cds_start
        if 0 <= mapped_cds_start < insert_start:
            frame_check = _check_vector_cds_frame(
                construct_seq, mapped_cds_start, insert_start, body.insert_cds_offset, site5_start_c, body.genetic_code
            )
            frame_check["source"] = upstream_cds_source
            if not frame_check["in_frame"] and body.auto_fix_frame:
                spacer_5 = _pick_frame_spacer(
                    frame_check["recommended_spacer_bp"],
                    construct_prefix=(vec_seq[c3:c5] if wraps_stuffer else vec_seq[:c5]) + site_5[cut_off_5:],
                    insert_seq=ins_seq,
                    upstream_cds_start=mapped_cds_start,
                    site_5_start_in_construct=site5_start_c,
                    insert_cds_offset=body.insert_cds_offset,
                    avoid_sites=[site_5, site_3],
                    genetic_code=body.genetic_code,
                )
                construct_seq, insert_start, excised_bp, site5_start_c = _build_construct(spacer_5)
                frame_check = _check_vector_cds_frame(
                    construct_seq, mapped_cds_start, insert_start, body.insert_cds_offset, site5_start_c, body.genetic_code
                )
                frame_check["source"] = upstream_cds_source
                frame_check["auto_fixed"] = True
                frame_check["added_spacer_bases"] = spacer_5
            if not frame_check["in_frame"]:
                warnings.append("FRAMESHIFT_DETECTED_BETWEEN_VECTOR_CDS_AND_INSERT")
            if frame_check.get("premature_stop_in_junction"):
                warnings.append("PREMATURE_STOP_CODON_IN_CLONING_JUNCTION")

    # 5. Design insert amplification primers with protective 5' clamps + restriction recognition sites + spacer.
    f_core, f_core_tm = pick_core_primer(ins_seq, body.target_anneal_tm_c, body.min_core_bp, body.max_core_bp, body.conditions)
    r_core, r_core_tm = pick_core_primer(
        reverse_complement(ins_seq[-body.max_core_bp:]),
        body.target_anneal_tm_c,
        body.min_core_bp,
        body.max_core_bp,
        body.conditions,
    )
    f_clamp = _pick_protective_clamp(e5.__name__, site_5, [site_5, site_3])
    r_clamp = _pick_protective_clamp(e3.__name__, site_3_rev, [site_5, site_3])
    f_tail = f_clamp + site_5 + spacer_5
    r_tail = r_clamp + site_3_rev
    f_full = f_tail + f_core
    r_full = r_tail + r_core
    pcr_amplicon = f_clamp + site_5 + spacer_5 + ins_seq + site_3 + reverse_complement(r_clamp)

    # 6. Build shifted construct feature table and optionally save to project.
    construct_features: list[dict] = [
        {
            "type": "misc_feature",
            "segments": [{"start": insert_start, "end": insert_start + i_len, "strand": 1}],
            "qualifiers": {
                "label": [body.insert.name],
                "note": [f"Cloned insert ({e5.__name__} / {e3.__name__})"],
            },
        }
    ]
    for f in ins_feats:
        segs = f.get("segments") or []
        if len(segs) == 1 and not segs[0].get("ref"):
            construct_features.append({
                **f,
                "segments": [{**segs[0], "start": int(segs[0]["start"]) + insert_start, "end": int(segs[0]["end"]) + insert_start}],
            })
    delta_after_c3 = (insert_start + i_len + cut_off_3) - c3
    for f in vec_feats:
        segs = f.get("segments") or []
        if len(segs) != 1 or segs[0].get("ref"):
            continue
        s, e = int(segs[0]["start"]), int(segs[0]["end"])
        if wraps_stuffer:
            if s >= c3 and e <= c5:
                construct_features.append({**f, "segments": [{**segs[0], "start": s - c3, "end": e - c3}]})
        elif e <= c5:
            construct_features.append({**f, "segments": [{**segs[0], "start": s, "end": e}]})
        elif s >= c3 and e + delta_after_c3 <= len(construct_seq):
            construct_features.append({**f, "segments": [{**segs[0], "start": s + delta_after_c3, "end": e + delta_after_c3}]})

    warnings.append("EXPERIMENTAL_VALIDATION_NOT_PERFORMED")
    saved_record = None
    if body.save_to_project_id and store is not None:
        cname = body.construct_name or f"{body.vector.name}_{body.insert.name}_{e5.__name__}_{e3.__name__}"[:180]
        saved_record = save_construct(
            store,
            body.save_to_project_id,
            cname,
            construct_seq,
            "circular" if body.circular else "linear",
            construct_features,
            description=f"Restriction-ligation cloning ({e5.__name__}/{e3.__name__}) of {body.insert.name} into {body.vector.name}",
            lineage={
                "operation": "restriction_ligation",
                "method": "restriction_ligation_cloning_v1",
                "parents": [
                    {
                        "role": "vector",
                        "name": body.vector.name,
                        "project_id": body.vector.project_id,
                        "sequence_id": body.vector.sequence_id,
                        "revision": body.vector.revision,
                        "length_bp": v_len,
                        "sha256": sha256(vec_seq),
                    },
                    {
                        "role": "insert",
                        "name": body.insert.name,
                        "project_id": body.insert.project_id,
                        "sequence_id": body.insert.sequence_id,
                        "revision": body.insert.revision,
                        "length_bp": i_len,
                        "sha256": sha256(ins_seq),
                    },
                ],
                "primers": [
                    {"name": f"{body.insert.name}_{e5.__name__}_F", "direction": "forward", "sequence": f_full, "annealing_tm_c": f_core_tm},
                    {"name": f"{body.insert.name}_{e3.__name__}_R", "direction": "reverse", "sequence": r_full, "annealing_tm_c": r_core_tm},
                ],
                "parameters": {
                    "enzyme_5p": e5.__name__,
                    "enzyme_3p": e3.__name__,
                    "directional": directional,
                    "self_ligation_risk": self_risk,
                    "in_frame": frame_check.get("in_frame"),
                    "frame_spacer": spacer_5,
                },
            },
        )

    return {
        "method": "restriction_ligation_cloning_v1",
        "selection_mode": selection_mode,
        "circular": body.circular,
        "enzyme_5p": _describe_site_cut(e5, c5, v_len),
        "enzyme_3p": _describe_site_cut(e3, c3, v_len),
        "excised_vector_stuffer_bp": excised_bp,
        "directional": directional,
        "self_ligation_risk": self_risk,
        "orientation_risk": orient_risk,
        "ligation_assessment": risk_note,
        "internal_insert_cuts": {"enzyme_5p": ins_cuts_5, "enzyme_3p": ins_cuts_3},
        "frame_check": frame_check,
        "primers": {
            "forward": {
                "sequence": f_full,
                "protective_clamp": f_clamp,
                "restriction_site": site_5,
                "frame_spacer": spacer_5,
                "five_prime_tail": f_tail,
                "annealing_core": f_core,
                "annealing_tm_c": f_core_tm,
                **primer_metrics(f_full, body.conditions),
            },
            "reverse": {
                "sequence": r_full,
                "protective_clamp": r_clamp,
                "restriction_site": site_3_rev,
                "five_prime_tail": r_tail,
                "annealing_core": r_core,
                "annealing_tm_c": r_core_tm,
                **primer_metrics(r_full, body.conditions),
            },
        },
        "pcr_amplicon_length_bp": len(pcr_amplicon),
        "insert_interval_in_construct": {"start": insert_start, "end": insert_start + i_len},
        "construct_length_bp": len(construct_seq),
        "construct_sha256": sha256(construct_seq),
        "construct_sequence": construct_seq,
        "compatible_enzyme_count": len(compatible_single_cutters),
        "recommended_pairs": recommended_pairs,
        "warnings": sorted(set(warnings)),
        "validation": "untested",
        **({"saved_sequence": saved_record} if saved_record else {}),
    }
