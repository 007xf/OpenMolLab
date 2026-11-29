"""Transcript isoform-specific & multi-isoform discriminating RT-PCR primer design (Layer 3).

Supports two 100% offline deterministic modes across 2–12 splice isoforms of a gene:
1. ``specific``: Automatically discovers target-unique exons/regions and target-unique
   splice junctions, designs Primer3 primer pairs anchored on those unique features,
   and verifies zero cross-amplification against every non-target isoform via in-silico PCR.
2. ``discriminating``: Identifies conserved flanking blocks shared across all isoforms
   straddling length-variable regions, designs a single shared primer pair yielding
   distinct, agarose-gel-resolvable amplicon sizes for every isoform, and emits
   virtual agarose gel migration coordinates (Rf) with a 100 bp DNA ladder.
"""
from __future__ import annotations

import itertools
import math
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import engines, processes, thermo
from .bio import StrictModel, oligo_biophysics, reverse_complement
from .sequences import get_revision, normalized
from .storage import ApiError, sha256, store_for

router = APIRouter(tags=["Isoform-specific RT-PCR"])

DNA_LADDER_100BP = (3000, 2000, 1500, 1200, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100)


def _run_primer3(args: list[str], data: str | None) -> str:
    return processes.execute(args, data, timeout=30, combine=False)


class IsoformEntry(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=60, max_length=50_000)
    exon_boundaries: list[int] | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def check_source(self):
        has_ref = bool(self.project_id or self.sequence_id)
        has_inline = self.sequence is not None
        if has_ref == has_inline:
            raise ValueError("Each isoform must supply either (project_id + sequence_id) or inline sequence")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required together")
        return self


class IsoformPCRInput(StrictModel):
    isoforms: list[IsoformEntry] = Field(min_length=2, max_length=12)
    mode: Literal["specific", "discriminating"] = "specific"
    target_isoform_index: int = Field(default=0, ge=0, le=11)
    product_min: int = Field(default=80, ge=50, le=5000)
    product_max: int = Field(default=700, ge=60, le=8000)
    min_size_difference_bp: int = Field(default=40, ge=15, le=2000)
    target_tm_c: float = Field(default=60.0, ge=48.0, le=74.0)
    tm_tolerance_c: float = Field(default=4.5, ge=1.0, le=12.0)
    max_pair_tm_diff_c: float = Field(default=3.0, ge=0.5, le=10.0)
    primer_min_bp: int = Field(default=18, ge=15, le=30)
    primer_max_bp: int = Field(default=25, ge=18, le=35)
    max_off_target_mismatches: int = Field(default=2, ge=0, le=3)
    max_candidates: int = Field(default=5, ge=1, le=20)
    gel_agarose_percent: float = Field(default=2.0, ge=0.7, le=4.0)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    @model_validator(mode="after")
    def check_bounds(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        if self.primer_min_bp > self.primer_max_bp:
            raise ValueError("primer_min_bp cannot exceed primer_max_bp")
        if self.target_isoform_index >= len(self.isoforms):
            raise ValueError("target_isoform_index out of range for isoforms list")
        return self


def estimate_agarose_rf(length_bp: int, agarose_percent: float = 2.0) -> float:
    """Estimate relative migration Rf in [0.06, 0.94] on a standard agarose gel."""
    # Higher agarose % compresses high-MW migration and expands 80-800 bp separation.
    bp = max(40.0, min(15_000.0, float(length_bp)))
    log_lo = math.log10(50.0)
    log_hi = math.log10(6000.0 if agarose_percent >= 1.8 else 12_000.0)
    gamma = 0.85 + 0.12 * (agarose_percent - 1.5)
    frac = max(0.0, min(1.0, (math.log10(bp) - log_lo) / (log_hi - log_lo)))
    rf = 0.94 - 0.86 * (frac ** max(0.65, min(1.25, gamma)))
    return round(max(0.06, min(0.94, rf)), 4)


def _build_virtual_gel(
    isoform_names: list[str],
    bands_by_isoform: dict[str, list[int]],
    *,
    agarose_percent: float,
    min_size_difference_bp: int,
) -> dict[str, Any]:
    ladder = [{"size_bp": bp, "rf": estimate_agarose_rf(bp, agarose_percent)} for bp in DNA_LADDER_100BP]
    lanes = []
    primary_bands: list[tuple[str, int, float]] = []
    for name in isoform_names:
        sizes = sorted(bands_by_isoform.get(name, []))
        band_objs = [{"size_bp": sz, "rf": estimate_agarose_rf(sz, agarose_percent)} for sz in sizes]
        lanes.append({"isoform": name, "band_count": len(band_objs), "bands": band_objs})
        if len(band_objs) == 1:
            primary_bands.append((name, int(band_objs[0]["size_bp"]), float(band_objs[0]["rf"])))

    min_bp_sep: int | None = None
    min_rf_sep: float | None = None
    if len(primary_bands) >= 2:
        bp_diffs = [
            abs(primary_bands[i][1] - primary_bands[j][1])
            for i in range(len(primary_bands))
            for j in range(i + 1, len(primary_bands))
        ]
        rf_diffs = [
            abs(primary_bands[i][2] - primary_bands[j][2])
            for i in range(len(primary_bands))
            for j in range(i + 1, len(primary_bands))
        ]
        min_bp_sep = min(bp_diffs)
        min_rf_sep = round(min(rf_diffs), 4)

    resolvable = (
        len(primary_bands) == len(isoform_names)
        and min_bp_sep is not None
        and min_bp_sep >= min_size_difference_bp
        and min_rf_sep is not None
        and min_rf_sep >= 0.012
    )
    return {
        "agarose_percent": agarose_percent,
        "ladder_name": "100 bp DNA Ladder",
        "ladder": ladder,
        "lanes": lanes,
        "min_pairwise_size_diff_bp": min_bp_sep,
        "min_pairwise_rf_diff": min_rf_sep,
        "gel_resolvable": resolvable,
    }


def _extract_exon_boundaries(features: list[dict], seq_len: int) -> list[int]:
    exons: list[tuple[int, int]] = []
    for f in features:
        if f.get("type") != "exon":
            continue
        segs = f.get("segments") or []
        if len(segs) == 1 and not segs[0].get("ref"):
            s, e = int(segs[0]["start"]), int(segs[0]["end"])
            if 0 <= s < e <= seq_len:
                exons.append((s, e))
    if len(exons) < 2:
        return []
    exons.sort()
    bounds = sorted({exons[i][1] for i in range(len(exons) - 1) if 0 < exons[i][1] < seq_len})
    return bounds


def _resolve_isoforms(store, entries: list[IsoformEntry]) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for idx, entry in enumerate(entries):
        if entry.project_id and entry.sequence_id:
            if store is None:
                raise ApiError(422, "WORKSPACE_REQUIRED", "Project isoform lookup requires a local workspace.")
            with store.tx() as db:
                rec = get_revision(db, entry.sequence_id, entry.revision, entry.project_id)
            raw_seq = str(rec["sequence"]).replace("U", "T").replace("u", "t")
            seq = normalized(raw_seq)
            name = entry.name or str(rec.get("name") or f"Isoform_{idx + 1}")
            exon_bounds = (
                sorted({b for b in entry.exon_boundaries if 0 < b < len(seq)})
                if entry.exon_boundaries is not None
                else _extract_exon_boundaries(rec.get("features") or [], len(seq))
            )
        else:
            assert entry.sequence is not None
            raw_seq = entry.sequence.replace("U", "T").replace("u", "t")
            seq = normalized(raw_seq)
            name = entry.name or f"Isoform_{idx + 1}"
            exon_bounds = (
                sorted({b for b in entry.exon_boundaries if 0 < b < len(seq)})
                if entry.exon_boundaries is not None
                else []
            )
        if len(seq) < 60:
            raise ApiError(422, "ISOFORM_TOO_SHORT", f"Isoform '{name}' must be at least 60 bp.")
        uniq_name = name
        suffix = 2
        while uniq_name in used_names:
            uniq_name = f"{name}_{suffix}"
            suffix += 1
        used_names.add(uniq_name)
        resolved.append({
            "index": idx,
            "name": uniq_name,
            "sequence": seq,
            "length_bp": len(seq),
            "sha256": sha256(seq),
            "exon_boundaries": exon_bounds,
        })
    return resolved


def _discover_unique_regions_and_junctions(
    target: dict[str, Any],
    others: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Identify target-unique exonic segments AND target-unique splice junctions (annotated or inferred)."""
    t_seq: str = target["sequence"]
    t_len = len(t_seq)
    k = 15

    # Build shared k-mer set across all non-target isoforms (both strands).
    other_kmers: set[str] = set()
    other_kmer_pos_list: list[dict[str, list[int]]] = []
    for oth in others:
        o_seq: str = oth["sequence"]
        o_rc = reverse_complement(o_seq)
        pos_map: dict[str, list[int]] = {}
        for i in range(len(o_seq) - k + 1):
            km = o_seq[i:i + k]
            other_kmers.add(km)
            pos_map.setdefault(km, []).append(i)
        for i in range(len(o_rc) - k + 1):
            other_kmers.add(o_rc[i:i + k])
        other_kmer_pos_list.append(pos_map)

    # 1. Target-unique regions: positions not covered by any shared 15-mer in any non-target isoform.
    shared_mask = bytearray(t_len)
    for i in range(t_len - k + 1):
        if t_seq[i:i + k] in other_kmers:
            for p in range(i, i + k):
                shared_mask[p] = 1

    unique_regions: list[dict[str, Any]] = []
    i = 0
    while i < t_len:
        if shared_mask[i] == 0:
            j = i + 1
            while j < t_len and shared_mask[j] == 0:
                j += 1
            if j - i >= 12:
                unique_regions.append({
                    "start": i,
                    "end": j,
                    "length_bp": j - i,
                    "kind": "unique_exon_region",
                })
            i = j
        else:
            i += 1
    unique_regions.sort(key=lambda r: (-r["length_bp"], r["start"]))

    # 2. Target-unique splice junctions: declared exon boundaries + inferred exon-skipping breakpoints.
    candidate_junctions: dict[int, str] = {}
    for b in target["exon_boundaries"]:
        if 12 <= b <= t_len - 12:
            candidate_junctions[b] = "annotated_exon_junction"

    # Infer exon-skipping breakpoints where target juxtaposes two blocks separated by >=15 bp in another isoform.
    for oth_idx, pos_map in enumerate(other_kmer_pos_list):
        o_seq = others[oth_idx]["sequence"]
        # Collect unique k-mer anchors between target and other isoform
        anchors: list[tuple[int, int]] = []
        for t_pos in range(t_len - k + 1):
            hits = pos_map.get(t_seq[t_pos:t_pos + k])
            if hits and len(hits) == 1:
                anchors.append((t_pos, hits[0]))
        if not anchors:
            continue
        # Merge into diagonal blocks (t_start, t_end, o_start, o_end)
        blocks: list[list[int]] = []
        for tp, op in anchors:
            if blocks and (tp - op) == (blocks[-1][0] - blocks[-1][2]) and tp <= blocks[-1][1] + 2:
                blocks[-1][1] = max(blocks[-1][1], tp + k)
                blocks[-1][3] = max(blocks[-1][3], op + k)
            else:
                blocks.append([tp, tp + k, op, op + k])
        # Extend block ends greedily to pinpoint exact splice junction coordinate.
        for blk in blocks:
            while blk[0] > 0 and blk[2] > 0 and t_seq[blk[0] - 1] == o_seq[blk[2] - 1]:
                blk[0] -= 1
                blk[2] -= 1
            while blk[1] < t_len and blk[3] < len(o_seq) and t_seq[blk[1]] == o_seq[blk[3]]:
                blk[1] += 1
                blk[3] += 1
        for a, b_blk in itertools.pairwise(blocks):
            # Target blocks touch/overlap cleanly while non-target isoform has an intervening exon (>=15 bp).
            if abs(b_blk[0] - a[1]) <= 6 and (b_blk[2] - a[3]) >= 15:
                j_pos = a[1]
                if 12 <= j_pos <= t_len - 12:
                    candidate_junctions.setdefault(j_pos, "inferred_exon_skip_junction")

    unique_junctions: list[dict[str, Any]] = []
    for j_pos in sorted(candidate_junctions):
        j_win = t_seq[j_pos - 10:j_pos + 10]
        # Junction is unique if no non-target isoform contains the 16-bp core across j_pos.
        core = t_seq[j_pos - 8:j_pos + 8]
        absent_from = [
            oth["name"]
            for oth in others
            if core not in oth["sequence"] and core not in reverse_complement(oth["sequence"])
        ]
        if len(absent_from) == len(others):
            unique_junctions.append({
                "position": j_pos,
                "kind": candidate_junctions[j_pos],
                "flanking_20bp": j_win,
                "absent_from_isoforms": absent_from,
            })

    return unique_regions, unique_junctions


def _score_single_oligo(
    seq: str,
    target_tm: float,
    tm_tol: float,
    conditions: thermo.Conditions,
) -> dict[str, Any] | None:
    if any(ch not in "ACGT" for ch in seq):
        return None
    bio = oligo_biophysics(seq)
    if not (25.0 <= bio["gc_percent"] <= 75.0) or bio["max_homopolymer"] > 5:
        return None
    kw = thermo.conditions_kwargs(conditions)
    tm_info = thermo.calc_polymerase_tm(seq, conditions)
    tm_c = float(tm_info["tm_c"])
    if abs(tm_c - target_tm) > tm_tol:
        return None
    hp = thermo.safe_calc_hairpin(seq, **kw)
    hd = thermo.safe_calc_homodimer(seq, **kw)
    hp_dg = round(hp.dg / 1000.0, 2) if hp.structure_found else 0.0
    hd_dg = round(hd.dg / 1000.0, 2) if hd.structure_found else 0.0
    if hp_dg < -6.5 or hd_dg < -9.0:
        return None
    gc_clamp = 1 if seq[-1] in "GC" else 0
    penalty = (
        abs(tm_c - target_tm) * 1.4
        + abs(bio["gc_percent"] - 50.0) * 0.06
        + max(0.0, -hp_dg - 2.0) * 1.2
        + max(0.0, -hd_dg - 4.0) * 0.8
        - gc_clamp * 0.25
    )
    return {
        "sequence": seq,
        "length_bp": len(seq),
        "tm_c": tm_c,
        "standard_tm_c": tm_info["standard_tm_c"],
        "tm_model": tm_info["tm_model"],
        "gc_percent": bio["gc_percent"],
        "hairpin_dg_kcal_mol": hp_dg,
        "homodimer_dg_kcal_mol": hd_dg,
        "penalty": round(penalty, 3),
    }


def _design_partner_via_primer3(
    target_rec: dict[str, Any],
    locked_seq: str,
    locked_side: Literal["forward", "reverse"],
    body: IsoformPCRInput,
) -> list[dict[str, Any]]:
    cond = body.conditions
    locked_tm = float(thermo.calc_polymerase_tm(locked_seq, cond)["standard_tm_c"])
    tm_lo = max(45.0, min(body.target_tm_c - body.tm_tolerance_c, locked_tm - body.max_pair_tm_diff_c))
    tm_hi = min(78.0, max(body.target_tm_c + body.tm_tolerance_c, locked_tm + body.max_pair_tm_diff_c))
    tm_opt = max(tm_lo, min(tm_hi, round(locked_tm, 1)))
    params = engines.DesignParams(
        profile="custom-v1",
        candidate_count=5,
        tm_celsius=engines.TmRange(min=round(tm_lo, 1), opt=tm_opt, max=round(tm_hi, 1)),
        primer_length_bp=engines.LengthRange(
            min=body.primer_min_bp,
            opt=min(body.primer_max_bp, max(body.primer_min_bp, 20)),
            max=body.primer_max_bp,
        ),
        product_size_bp=engines.ProductRange(min=body.product_min, max=body.product_max),
        max_pair_tm_difference_c=body.max_pair_tm_diff_c,
        fixed_forward_primer=locked_seq if locked_side == "forward" else None,
        fixed_reverse_primer=locked_seq if locked_side == "reverse" else None,
        conditions=cond,
    )
    try:
        res = engines.design(target_rec, params, _run_primer3)
        return list(res.get("candidates") or [])
    except thermo.OptionalEngineUnavailableError:
        raise
    except (ValueError, RuntimeError):
        return []


def _pair_thermo_summary(fwd: str, rev: str, conditions: thermo.Conditions) -> dict[str, Any]:
    kw = thermo.conditions_kwargs(conditions)
    f_tm = thermo.calc_polymerase_tm(fwd, conditions)
    r_tm = thermo.calc_polymerase_tm(rev, conditions)
    het = thermo.safe_calc_heterodimer(fwd, rev, **kw)
    e1 = thermo.safe_calc_end_stability(fwd, rev, **kw)
    e2 = thermo.safe_calc_end_stability(rev, fwd, **kw)
    het_dg = round(het.dg / 1000.0, 2) if het.structure_found else 0.0
    end_dg = min(
        round(e1.dg / 1000.0, 2) if e1.structure_found else 0.0,
        round(e2.dg / 1000.0, 2) if e2.structure_found else 0.0,
    )
    return {
        "forward_tm_c": f_tm["tm_c"],
        "reverse_tm_c": r_tm["tm_c"],
        "tm_model": f_tm["tm_model"],
        "delta_tm_c": round(abs(float(f_tm["tm_c"]) - float(r_tm["tm_c"])), 2),
        "heterodimer_dg_kcal_mol": het_dg,
        "three_prime_end_dg_kcal_mol": end_dg,
    }


def _run_specific_mode(resolved: list[dict[str, Any]], body: IsoformPCRInput) -> dict[str, Any]:
    target = resolved[body.target_isoform_index]
    others = [iso for i, iso in enumerate(resolved) if i != body.target_isoform_index]
    t_seq: str = target["sequence"]
    t_len = len(t_seq)
    target_rec = {"name": target["name"], "sequence": t_seq, "topology": "linear", "features": []}

    unique_regions, unique_junctions = _discover_unique_regions_and_junctions(target, others)

    raw_pairs: list[tuple[str, str, str, dict[str, Any]]] = []  # (fwd, rev, mechanism, detail)

    # Strategy 1: Anchor one primer on a unique splice junction (3' end crosses splice boundary!)
    for junc in unique_junctions[:6]:
        j_pos = int(junc["position"])
        # Forward primer spanning j_pos with 3..8 bases downstream of junction
        best_f: list[dict[str, Any]] = []
        best_r: list[dict[str, Any]] = []
        for plen in range(body.primer_min_bp, body.primer_max_bp + 1):
            for right_ext in (4, 5, 6, 7, 8, 3):
                fs = j_pos - (plen - right_ext)
                fe = fs + plen
                if 0 <= fs and fe <= t_len:
                    sc = _score_single_oligo(t_seq[fs:fe], body.target_tm_c, body.tm_tolerance_c, body.conditions)
                    if sc is not None:
                        best_f.append({**sc, "start": fs, "end": fe})
                # Reverse primer: 3' end corresponds to 5' side of template slice -> 3..8 bases upstream of j_pos
                rs = j_pos - right_ext
                re_ = rs + plen
                if 0 <= rs and re_ <= t_len:
                    r_seq = reverse_complement(t_seq[rs:re_])
                    sc = _score_single_oligo(r_seq, body.target_tm_c, body.tm_tolerance_c, body.conditions)
                    if sc is not None:
                        best_r.append({**sc, "start": rs, "end": re_})
        best_f.sort(key=lambda x: x["penalty"])
        best_r.sort(key=lambda x: x["penalty"])
        for f_cand in best_f[:3]:
            for p3 in _design_partner_via_primer3(target_rec, f_cand["sequence"], "forward", body):
                raw_pairs.append((
                    p3["forward"]["sequence"],
                    p3["reverse"]["sequence"],
                    "unique_splice_junction",
                    {"junction_position": j_pos, "anchored_side": "forward", "junction_kind": junc["kind"]},
                ))
        for r_cand in best_r[:3]:
            for p3 in _design_partner_via_primer3(target_rec, r_cand["sequence"], "reverse", body):
                raw_pairs.append((
                    p3["forward"]["sequence"],
                    p3["reverse"]["sequence"],
                    "unique_splice_junction",
                    {"junction_position": j_pos, "anchored_side": "reverse", "junction_kind": junc["kind"]},
                ))

    # Strategy 2: Anchor one primer inside a target-unique exon/region
    for reg in unique_regions[:5]:
        rs, re_ = int(reg["start"]), int(reg["end"])
        if re_ - rs < body.primer_min_bp:
            continue
        reg_f: list[dict[str, Any]] = []
        reg_r: list[dict[str, Any]] = []
        step = 1 if (re_ - rs) <= 200 else max(1, (re_ - rs) // 120)
        for pos in range(rs, re_ - body.primer_min_bp + 1, step):
            for plen in range(body.primer_min_bp, min(body.primer_max_bp, re_ - pos) + 1, 2):
                sub = t_seq[pos:pos + plen]
                scf = _score_single_oligo(sub, body.target_tm_c, body.tm_tolerance_c, body.conditions)
                if scf is not None:
                    reg_f.append({**scf, "start": pos, "end": pos + plen})
                scr = _score_single_oligo(reverse_complement(sub), body.target_tm_c, body.tm_tolerance_c, body.conditions)
                if scr is not None:
                    reg_r.append({**scr, "start": pos, "end": pos + plen})
        reg_f.sort(key=lambda x: x["penalty"])
        reg_r.sort(key=lambda x: x["penalty"])
        for fc in reg_f[:3]:
            for p3 in _design_partner_via_primer3(target_rec, fc["sequence"], "forward", body):
                raw_pairs.append((
                    p3["forward"]["sequence"],
                    p3["reverse"]["sequence"],
                    "unique_exon_region",
                    {"unique_region": [rs, re_], "anchored_side": "forward"},
                ))
        for rc_ in reg_r[:3]:
            for p3 in _design_partner_via_primer3(target_rec, rc_["sequence"], "reverse", body):
                raw_pairs.append((
                    p3["forward"]["sequence"],
                    p3["reverse"]["sequence"],
                    "unique_exon_region",
                    {"unique_region": [rs, re_], "anchored_side": "reverse"},
                ))

    # Strategy 3: Fallback broad Primer3 scan across target if few pairs collected so far.
    if len(raw_pairs) < body.max_candidates * 2:
        try:
            broad_params = engines.DesignParams(
                profile="custom-v1",
                candidate_count=20,
                tm_celsius=engines.TmRange(
                    min=round(max(45.0, body.target_tm_c - body.tm_tolerance_c), 1),
                    opt=round(body.target_tm_c, 1),
                    max=round(min(78.0, body.target_tm_c + body.tm_tolerance_c), 1),
                ),
                primer_length_bp=engines.LengthRange(
                    min=body.primer_min_bp,
                    opt=min(body.primer_max_bp, max(body.primer_min_bp, 20)),
                    max=body.primer_max_bp,
                ),
                product_size_bp=engines.ProductRange(min=body.product_min, max=body.product_max),
                max_pair_tm_difference_c=body.max_pair_tm_diff_c,
                conditions=body.conditions,
            )
            broad = engines.design(target_rec, broad_params, _run_primer3)
            for p3 in broad.get("candidates") or []:
                raw_pairs.append((
                    p3["forward"]["sequence"],
                    p3["reverse"]["sequence"],
                    "differential_binding",
                    {},
                ))
        except thermo.OptionalEngineUnavailableError:
            raise
        except (ValueError, RuntimeError):
            pass

    # Verify EVERY candidate pair with in-silico PCR across ALL isoforms (exact + mismatch-tolerant off-target screen).
    seen: set[tuple[str, str]] = set()
    verified: list[dict[str, Any]] = []
    wide_max = max(body.product_max * 4, 15_000)
    iso_names = [iso["name"] for iso in resolved]

    for fwd, rev, mech, mech_detail in raw_pairs:
        if (fwd, rev) in seen:
            continue
        seen.add((fwd, rev))

        # Target check (must yield exactly 1 clean amplicon in requested product size range).
        t_pcr = engines.simulate_pcr(
            t_seq,
            fwd,
            rev,
            topology="linear",
            subject=target["name"],
            product_min=body.product_min,
            product_max=body.product_max,
            max_mismatches=0,
            include_amplicon_sequence=False,
        )
        t_prods = t_pcr["products"]
        if len(t_prods) != 1:
            continue

        # Cross-amplification check on EVERY non-target isoform (both exact and mismatch-tolerant).
        cross_amplified = False
        cross_report: list[dict[str, Any]] = []
        bands_by_isoform: dict[str, list[int]] = {target["name"]: [int(t_prods[0]["length_bp"])]}
        for oth in others:
            o_pcr = engines.simulate_pcr(
                oth["sequence"],
                fwd,
                rev,
                topology="linear",
                subject=oth["name"],
                product_min=1,
                product_max=wide_max,
                max_mismatches=body.max_off_target_mismatches,
                three_prime_exact=3,
                include_amplicon_sequence=False,
            )
            o_prods = o_pcr["products"]
            if o_prods:
                cross_amplified = True
                break
            bands_by_isoform[oth["name"]] = []
            cross_report.append({
                "isoform": oth["name"],
                "cross_amplified": False,
                "product_count": 0,
                "max_mismatches_checked": body.max_off_target_mismatches,
            })

        if cross_amplified:
            continue

        th = _pair_thermo_summary(fwd, rev, body.conditions)
        if th["delta_tm_c"] > body.max_pair_tm_diff_c + 1.5:
            continue
        f_bio = oligo_biophysics(fwd)
        r_bio = oligo_biophysics(rev)
        prod = t_prods[0]
        mech_rank = 0 if mech == "unique_splice_junction" else (1 if mech == "unique_exon_region" else 2)
        score = round(
            mech_rank * 2.0
            + abs(th["forward_tm_c"] - body.target_tm_c)
            + abs(th["reverse_tm_c"] - body.target_tm_c)
            + th["delta_tm_c"] * 1.5
            + max(0.0, -th["heterodimer_dg_kcal_mol"] - 4.0)
            + max(0.0, -th["three_prime_end_dg_kcal_mol"] - 3.5) * 1.5,
            3,
        )
        verified.append({
            "score": score,
            "specificity_mechanism": mech,
            "mechanism_detail": mech_detail,
            "target_isoform": target["name"],
            "product_length_bp": int(prod["length_bp"]),
            "product_start": int(prod["start"]),
            "product_end": int(prod["end"]),
            "forward": {
                "sequence": fwd,
                "length_bp": len(fwd),
                "start": int(prod["start"]),
                "tm_c": th["forward_tm_c"],
                "gc_percent": f_bio["gc_percent"],
            },
            "reverse": {
                "sequence": rev,
                "length_bp": len(rev),
                "end": int(prod["end"]),
                "tm_c": th["reverse_tm_c"],
                "gc_percent": r_bio["gc_percent"],
            },
            "tm_model": th["tm_model"],
            "delta_tm_c": th["delta_tm_c"],
            "heterodimer_dg_kcal_mol": th["heterodimer_dg_kcal_mol"],
            "three_prime_end_dg_kcal_mol": th["three_prime_end_dg_kcal_mol"],
            "cross_amplification_check": cross_report,
            "virtual_gel": _build_virtual_gel(
                iso_names,
                bands_by_isoform,
                agarose_percent=body.gel_agarose_percent,
                min_size_difference_bp=body.min_size_difference_bp,
            ),
        })

    verified.sort(key=lambda c: (c["score"], c["delta_tm_c"], c["product_length_bp"]))
    top = [{**c, "rank": idx} for idx, c in enumerate(verified[:body.max_candidates], start=1)]
    warnings: list[str] = []
    if not top:
        warnings.append("NO_ISOFORM_SPECIFIC_PRIMER_PAIR_FOUND")
    if not unique_regions and not unique_junctions:
        warnings.append("NO_UNIQUE_EXON_OR_SPLICE_JUNCTION_DETECTED")

    return {
        "method": "isoform_specific_rt_pcr_v1",
        "mode": "specific",
        "validation": "untested",
        "target_isoform": target["name"],
        "isoform_count": len(resolved),
        "isoforms": [
            {"index": r["index"], "name": r["name"], "length_bp": r["length_bp"], "sha256": r["sha256"]}
            for r in resolved
        ],
        "unique_regions": unique_regions,
        "unique_junctions": unique_junctions,
        "candidate_count": len(top),
        "candidates": top,
        "warnings": warnings,
    }


def _find_conserved_blocks_across_all(seqs: list[str], k: int = 18) -> list[dict[str, Any]]:
    """Find maximal 100%-identical blocks occurring uniquely once in every isoform."""
    m = len(seqs)
    per_iso_unique: list[dict[str, int]] = []
    for s in seqs:
        seen: dict[str, int] = {}
        for i in range(len(s) - k + 1):
            km = s[i:i + k]
            seen[km] = -1 if km in seen else i
        per_iso_unique.append({km: pos for km, pos in seen.items() if pos >= 0})

    common = set(per_iso_unique[0].keys())
    for d in per_iso_unique[1:]:
        common &= d.keys()
    if not common:
        return []

    anchors = sorted((per_iso_unique[0][km], tuple(d[km] for d in per_iso_unique)) for km in common)
    blocks: list[dict[str, Any]] = []
    for _, coords in anchors:
        if blocks:
            prev = blocks[-1]
            p_starts: list[int] = prev["starts"]
            p_len: int = prev["length_bp"]
            # Contiguous step along ALL isoforms simultaneously
            if all(coords[i] == p_starts[i] + (coords[0] - p_starts[0]) for i in range(m)) and coords[0] <= p_starts[0] + p_len:
                new_len = max(p_len, (coords[0] - p_starts[0]) + k)
                prev["length_bp"] = new_len
                continue
        blocks.append({"starts": list(coords), "length_bp": k})

    # Greedily extend each block left/right while all m isoforms agree base-for-base.
    for blk in blocks:
        starts: list[int] = blk["starts"]
        length: int = blk["length_bp"]
        while all(st > 0 for st in starts):
            c0 = seqs[0][starts[0] - 1]
            if all(seqs[i][starts[i] - 1] == c0 for i in range(1, m)):
                for i in range(m):
                    starts[i] -= 1
                length += 1
            else:
                break
        while all(starts[i] + length < len(seqs[i]) for i in range(m)):
            c0 = seqs[0][starts[0] + length]
            if all(seqs[i][starts[i] + length] == c0 for i in range(1, m)):
                length += 1
            else:
                break
        blk["starts"] = starts
        blk["length_bp"] = length
        blk["sequence"] = seqs[0][starts[0]:starts[0] + length]

    # Deduplicate overlapping blocks after extension.
    dedup: list[dict[str, Any]] = []
    seen_key: set[tuple[int, int]] = set()
    for blk in blocks:
        key = (int(blk["starts"][0]), int(blk["length_bp"]))
        if key not in seen_key:
            seen_key.add(key)
            dedup.append(blk)
    return dedup


def _run_discriminating_mode(resolved: list[dict[str, Any]], body: IsoformPCRInput) -> dict[str, Any]:
    seqs = [r["sequence"] for r in resolved]
    names = [r["name"] for r in resolved]
    m = len(seqs)

    blocks = _find_conserved_blocks_across_all(seqs, k=body.primer_min_bp)
    if len(blocks) < 2:
        blocks = _find_conserved_blocks_across_all(seqs, k=min(15, body.primer_min_bp))

    eligible_blocks = [b for b in blocks if int(b["length_bp"]) >= body.primer_min_bp]
    discriminating_pairs: list[tuple[dict[str, Any], dict[str, Any], int]] = []

    for bi in range(len(eligible_blocks)):
        b_left = eligible_blocks[bi]
        ls: list[int] = b_left["starts"]
        ll = int(b_left["length_bp"])
        for bj in range(bi + 1, len(eligible_blocks)):
            b_right = eligible_blocks[bj]
            rs: list[int] = b_right["starts"]
            rl = int(b_right["length_bp"])
            if not all(ls[i] + body.primer_min_bp <= rs[i] for i in range(m)):
                continue
            # Relative amplicon length differences between isoforms are constant across all primers in (b_left, b_right)!
            rel_spans = [rs[i] - ls[i] for i in range(m)]
            pairwise_diffs = [abs(rel_spans[a] - rel_spans[b]) for a in range(m) for b in range(a + 1, m)]
            min_diff = min(pairwise_diffs) if pairwise_diffs else 0
            if min_diff < body.min_size_difference_bp:
                continue
            # Check feasible product range overlap for every isoform.
            min_possible = [rs[i] - (ls[i] + ll) + 2 * body.primer_min_bp for i in range(m)]
            max_possible = [(rs[i] + rl) - ls[i] for i in range(m)]
            if any(mp > body.product_max for mp in min_possible) or any(xp < body.product_min for xp in max_possible):
                continue
            discriminating_pairs.append((b_left, b_right, min_diff))

    discriminating_pairs.sort(key=lambda item: (-item[2], item[0]["starts"][0], item[1]["starts"][0]))

    seen: set[tuple[str, str]] = set()
    candidates: list[dict[str, Any]] = []

    for b_left, b_right, _ in discriminating_pairs[:12]:
        l_seq: str = b_left["sequence"]
        r_seq: str = b_right["sequence"]
        ls = b_left["starts"]
        rs = b_right["starts"]

        fwd_pool: list[dict[str, Any]] = []
        l_step = 1 if len(l_seq) <= 150 else max(1, len(l_seq) // 100)
        for off in range(0, len(l_seq) - body.primer_min_bp + 1, l_step):
            for plen in range(body.primer_min_bp, min(body.primer_max_bp, len(l_seq) - off) + 1, 2):
                oligo = l_seq[off:off + plen]
                sc = _score_single_oligo(oligo, body.target_tm_c, body.tm_tolerance_c, body.conditions)
                if sc is not None:
                    fwd_pool.append({**sc, "offset_in_block": off})
        fwd_pool.sort(key=lambda x: x["penalty"])

        rev_pool: list[dict[str, Any]] = []
        r_step = 1 if len(r_seq) <= 150 else max(1, len(r_seq) // 100)
        for off in range(0, len(r_seq) - body.primer_min_bp + 1, r_step):
            for plen in range(body.primer_min_bp, min(body.primer_max_bp, len(r_seq) - off) + 1, 2):
                oligo = reverse_complement(r_seq[off:off + plen])
                sc = _score_single_oligo(oligo, body.target_tm_c, body.tm_tolerance_c, body.conditions)
                if sc is not None:
                    rev_pool.append({**sc, "offset_in_block": off, "end_in_block": off + plen})
        rev_pool.sort(key=lambda x: x["penalty"])

        for fc in fwd_pool[:12]:
            for rc_ in rev_pool[:12]:
                f_str: str = fc["sequence"]
                r_str: str = rc_["sequence"]
                if (f_str, r_str) in seen:
                    continue
                if abs(float(fc["tm_c"]) - float(rc_["tm_c"])) > body.max_pair_tm_diff_c:
                    continue
                expected_lens = [
                    (rs[i] + int(rc_["end_in_block"])) - (ls[i] + int(fc["offset_in_block"]))
                    for i in range(m)
                ]
                if any(not (body.product_min <= lp <= body.product_max) for lp in expected_lens):
                    continue
                seen.add((f_str, r_str))

                # Full in-silico PCR across EVERY isoform to guarantee single-band amplification on each.
                bands_by_isoform: dict[str, list[int]] = {}
                amplicons: list[dict[str, Any]] = []
                valid_all = True
                for iso in resolved:
                    pcr = engines.simulate_pcr(
                        iso["sequence"],
                        f_str,
                        r_str,
                        topology="linear",
                        subject=iso["name"],
                        product_min=body.product_min,
                        product_max=body.product_max,
                        max_mismatches=0,
                        include_amplicon_sequence=False,
                    )
                    prods = pcr["products"]
                    if len(prods) != 1:
                        valid_all = False
                        break
                    p0 = prods[0]
                    bands_by_isoform[iso["name"]] = [int(p0["length_bp"])]
                    amplicons.append({
                        "isoform": iso["name"],
                        "product_length_bp": int(p0["length_bp"]),
                        "start": int(p0["start"]),
                        "end": int(p0["end"]),
                        "rf": estimate_agarose_rf(int(p0["length_bp"]), body.gel_agarose_percent),
                    })
                if not valid_all:
                    continue

                th = _pair_thermo_summary(f_str, r_str, body.conditions)
                if th["heterodimer_dg_kcal_mol"] < -9.0 or th["three_prime_end_dg_kcal_mol"] < -6.5:
                    continue
                vgel = _build_virtual_gel(
                    names,
                    bands_by_isoform,
                    agarose_percent=body.gel_agarose_percent,
                    min_size_difference_bp=body.min_size_difference_bp,
                )
                min_sep = int(vgel["min_pairwise_size_diff_bp"] or 0)
                if min_sep < body.min_size_difference_bp:
                    continue

                score = round(
                    (0.0 if vgel["gel_resolvable"] else 10.0)
                    + float(fc["penalty"])
                    + float(rc_["penalty"])
                    + th["delta_tm_c"] * 1.2
                    + max(0.0, -th["heterodimer_dg_kcal_mol"] - 4.0)
                    + max(0.0, -th["three_prime_end_dg_kcal_mol"] - 3.5) * 1.5
                    - min(3.0, min_sep / 120.0),
                    3,
                )
                candidates.append({
                    "score": score,
                    "forward": {
                        "sequence": f_str,
                        "length_bp": len(f_str),
                        "tm_c": th["forward_tm_c"],
                        "gc_percent": fc["gc_percent"],
                        "hairpin_dg_kcal_mol": fc["hairpin_dg_kcal_mol"],
                    },
                    "reverse": {
                        "sequence": r_str,
                        "length_bp": len(r_str),
                        "tm_c": th["reverse_tm_c"],
                        "gc_percent": rc_["gc_percent"],
                        "hairpin_dg_kcal_mol": rc_["hairpin_dg_kcal_mol"],
                    },
                    "tm_model": th["tm_model"],
                    "delta_tm_c": th["delta_tm_c"],
                    "heterodimer_dg_kcal_mol": th["heterodimer_dg_kcal_mol"],
                    "three_prime_end_dg_kcal_mol": th["three_prime_end_dg_kcal_mol"],
                    "min_size_difference_bp": min_sep,
                    "gel_resolvable": vgel["gel_resolvable"],
                    "amplicons_by_isoform": amplicons,
                    "virtual_gel": vgel,
                })
                if len(candidates) >= body.max_candidates * 6:
                    break
            if len(candidates) >= body.max_candidates * 6:
                break

    candidates.sort(key=lambda c: (0 if c["gel_resolvable"] else 1, c["score"], -c["min_size_difference_bp"]))
    top = [{**c, "rank": idx} for idx, c in enumerate(candidates[:body.max_candidates], start=1)]
    warnings: list[str] = []
    if not top:
        warnings.append("NO_DISCRIMINATING_COMMON_PRIMER_PAIR_FOUND")

    return {
        "method": "isoform_discriminating_rt_pcr_v1",
        "mode": "discriminating",
        "validation": "untested",
        "isoform_count": len(resolved),
        "isoforms": [
            {"index": r["index"], "name": r["name"], "length_bp": r["length_bp"], "sha256": r["sha256"]}
            for r in resolved
        ],
        "conserved_block_count": len(eligible_blocks),
        "conserved_blocks": [
            {"starts_by_isoform": b["starts"], "length_bp": b["length_bp"]} for b in eligible_blocks[:20]
        ],
        "candidate_count": len(top),
        "candidates": top,
        "warnings": warnings,
    }


def design_isoform_rt_pcr(body: IsoformPCRInput, store=None) -> dict[str, Any]:
    """Design isoform-specific or multi-isoform discriminating RT-PCR primers with in-silico verification."""
    cap = engines.capabilities()["primer3"]
    if body.mode == "specific" and not cap["available"]:
        raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": cap["missing"]})
    resolved = _resolve_isoforms(store, body.isoforms)
    if body.mode == "specific":
        return _run_specific_mode(resolved, body)
    return _run_discriminating_mode(resolved, body)


@router.post("/tools/primers/isoform-rt-pcr")
def api_isoform_rt_pcr(body: IsoformPCRInput, request: Request) -> dict[str, Any]:
    """Design isoform-specific or multi-isoform size-discriminating RT-PCR primers."""
    return design_isoform_rt_pcr(body, store=store_for(request))
