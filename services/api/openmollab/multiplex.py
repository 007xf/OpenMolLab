"""Multiplex PCR review, SADDLE simulated annealing combinatorial panel optimization, and tiled panel design."""
from __future__ import annotations

import csv
import io
import math
import random
from collections import defaultdict
from itertools import combinations, product
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field, model_validator

from . import constructs, engines, jobs, primer_library, processes, thermo
from .analysis import Key, accept
from .bio import LongOligo, circular_slice, reverse_complement
from .sequences import ensure_active_project
from .storage import ApiError, spreadsheet_cell, store_for

router = APIRouter(tags=["Multiplex panel review"])
KIND = "multiplex_review"
METHOD = "saved-panel-review-v2"
SIDES = ("forward", "reverse")


def _run_primer3(args: list[str], data: str | None) -> str:
    return processes.execute(args, data, timeout=30, combine=False)


class PanelRequest(engines.Params):
    project_id: primer_library.Token
    saved_pair_ids: list[primer_library.Token] = Field(min_length=2, max_length=12)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    temperature_c: float = Field(default=37, ge=0, le=100)
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=2000, ge=1, le=20000)

    @model_validator(mode="after")
    def coherent_panel(self):
        if len(set(self.saved_pair_ids)) != len(self.saved_pair_ids):
            raise ValueError("Saved pair identifiers must be distinct")
        if self.product_min > self.product_max:
            raise ValueError("Invalid amplicon length range")
        return self


class DirectPrimerPair(engines.Params):
    name: str = Field(min_length=1, max_length=120)
    forward: LongOligo
    reverse: LongOligo


class DirectPanelRequest(engines.Params):
    pairs: list[DirectPrimerPair] = Field(min_length=2, max_length=64)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    temperature_c: float = Field(default=37, ge=0, le=100)


class CandidatePairInput(engines.Params):
    forward: LongOligo
    reverse: LongOligo
    product_length_bp: int | None = Field(default=None, ge=1, le=50000)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)


class MultiplexTargetSpec(engines.Params):
    name: str = Field(min_length=1, max_length=120)
    candidates: list[CandidatePairInput] | None = Field(default=None, min_length=1, max_length=50)
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=40, max_length=500_000)
    topology: str | None = None
    target_start: int | None = Field(default=None, ge=0)
    target_end: int | None = Field(default=None, ge=1)
    pool_index: int | None = Field(default=None, ge=0, le=7)

    @model_validator(mode="after")
    def check_target(self):
        has_cands = bool(self.candidates)
        has_ref = bool(self.project_id or self.sequence_id)
        has_raw = self.sequence is not None
        if not has_cands and not has_ref and not has_raw:
            raise ValueError("Provide either candidates, inline sequence, or (project_id + sequence_id)")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required")
        if (self.target_start is None) != (self.target_end is None):
            raise ValueError("Provide target_start and target_end together")
        return self


class SaddleOptimizeRequest(engines.Params):
    targets: list[MultiplexTargetSpec] = Field(min_length=2, max_length=100)
    candidates_per_target: int = Field(default=8, ge=2, le=25)
    pool_count: int = Field(default=1, ge=1, le=8)
    target_tm_c: float = Field(default=60.0, ge=48.0, le=74.0)
    product_min: int = Field(default=80, ge=40, le=5000)
    product_max: int = Field(default=350, ge=50, le=10000)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    temperature_c: float = Field(default=37.0, ge=0.0, le=100.0)
    sa_iterations: int = Field(default=1500, ge=50, le=20000)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def check_prod(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        return self


class TiledPanelRequest(constructs.SequenceSource):
    amplicon_size_bp: int = Field(default=400, ge=120, le=5000)
    min_overlap_bp: int = Field(default=50, ge=20, le=500)
    pool_count: int = Field(default=2, ge=1, le=4)
    region_start: int | None = Field(default=None, ge=0)
    region_end: int | None = Field(default=None, ge=1)
    candidates_per_tile: int = Field(default=6, ge=2, le=15)
    target_tm_c: float = Field(default=60.0, ge=50.0, le=72.0)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)
    sa_iterations: int = Field(default=1200, ge=50, le=10000)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)

    @model_validator(mode="after")
    def check_tile_bounds(self):
        if self.min_overlap_bp >= self.amplicon_size_bp - 60:
            raise ValueError("min_overlap_bp must be at least 60 bp smaller than amplicon_size_bp")
        if (self.region_start is None) != (self.region_end is None):
            raise ValueError("Provide region_start and region_end together")
        if self.region_start is not None and self.region_end is not None and self.region_end <= self.region_start:
            raise ValueError("region_end must exceed region_start")
        return self


def _engine_identity():
    try:
        return thermo.primer3_py_identity()
    except (ImportError, OSError) as exc:
        raise ApiError(
            503,
            "THERMODYNAMICS_UNAVAILABLE",
            "Local Primer3 thermodynamics are unavailable",
        ) from exc


def _inconsistent():
    return ApiError(
        409,
        "SAVED_CANDIDATE_MISMATCH",
        "A saved oligonucleotide or its source coordinates disagree with the frozen design",
    )


def _verified_member(member, project_id):
    template = member.get("template")
    if member["project_id"] != project_id:
        raise _inconsistent()
    if not template or not template.get("sequence"):
        return None
    try:
        ref = engines.prepare_template(template)
    except ValueError as exc:
        raise ApiError(422, "UNSUPPORTED_ANALYSIS_TEMPLATE", str(exc)) from None
    if template.get("project_id") not in {None, project_id} or template["sha256"] != ref["sha256"]:
        raise _inconsistent()
    if member.get("bindings"):
        n = len(ref["sequence"])
        for side, strand in zip(SIDES, (1, -1)):
            mapped = member["bindings"][side]
            start, end = mapped["start"], mapped["end"]
            length = mapped.get("length_bp") or (end - start if end > start else (n - start + end))
            if type(start) is not int or type(end) is not int or not 8 <= length <= 60:
                raise _inconsistent()
            bases = circular_slice(ref["sequence"], start, length)
            expected = bases if strand == 1 else reverse_complement(bases)
            tail = mapped.get("five_prime_tail") or ""
            allowed_saved = {expected, tail + expected}
            if mapped["sequence"] != expected or member["saved_oligos"][side] not in allowed_saved:
                raise _inconsistent()
    return ref


def _load_member(db, project_id, saved_id):
    pair = primer_library.get_saved_pair(db, project_id, saved_id)
    run, candidate = primer_library.get_candidate(
        db, project_id, pair["design_run_id"], pair["candidate_id"]
    )
    template = run["input"].get("template")
    design = run["result"]
    entities = db.execute(
        "SELECT id,sequence FROM primer_entities WHERE id IN (?,?)",
        (pair["forward_id"], pair["reverse_id"]),
    ).fetchall()
    seqs = {row["id"]: row["sequence"] for row in entities}
    bindings = None
    if all(k in candidate[side] for side in SIDES for k in ("sequence", "start", "end", "strand")):
        bindings = {
            side: {
                k: candidate[side][k]
                for k in ("sequence", "start", "end", "strand", "length_bp", "five_prime_tail", "order_sequence")
                if k in candidate[side]
            }
            for side in SIDES
        }
    member = {
        "saved_pair_id": saved_id,
        "project_id": project_id,
        "saved_pair_revision": pair["revision"],
        "design_run_id": run["id"],
        "candidate_id": candidate["id"],
        "name": pair["name"],
        "template": (
            {
                k: template[k]
                for k in ("id", "revision", "project_id", "sequence", "sha256", "topology", "name", "source")
                if k in template
            }
            if (template and template.get("sequence"))
            else None
        ),
        "reference_accession": design.get("reference_accession") or (template["name"] if template else pair["name"]),
        "product_length": candidate.get("product_length"),
        "saved_oligos": {side: seqs.get(pair[side + "_id"]) for side in SIDES},
        "bindings": bindings,
    }
    _verified_member(member, project_id)
    return member


def _distinct_members(members):
    distinct = {tuple(sorted(m["saved_oligos"].values())) for m in members}
    if len(distinct) != len(members):
        raise ApiError(
            422,
            "DUPLICATE_PANEL_ASSAY",
            "Multiple saved pairs have the same oligonucleotide identities",
        )


def saddle_dimer_badness(primer_a: str, primer_b: str, *, min_match: int = 4) -> float:
    """Xie et al. (2022, Nature Communications) SADDLE dimer Badness function.

    Badness(p_a, p_b) = sum_{contiguous comp match L >= min_match} (2^L * 2^numGC) / ((d1 + 1) * (d2 + 1))
    where d1, d2 are distances from the complementary stretch to the 3' ends of p_a and p_b.
    """
    a = primer_a.upper()
    b_rev = primer_b.upper()[::-1]  # 3' -> 5' antiparallel to a (5' -> 3')
    na, nb = len(a), len(b_rev)
    comp = {"A": "T", "T": "A", "C": "G", "G": "C"}
    total = 0.0
    for offset in range(-(nb - min_match), na - min_match + 1):
        i0 = max(0, offset)
        j0 = max(0, -offset)
        diag = min(na - i0, nb - j0)
        run_len = 0
        run_gc = 0
        for step in range(diag + 1):
            if step < diag and comp.get(a[i0 + step]) == b_rev[j0 + step]:
                run_len += 1
                if a[i0 + step] in "GC":
                    run_gc += 1
            else:
                if run_len >= min_match:
                    # End of match in a is (i0 + step - 1); distance to 3' end of a is (na - 1) - (i0 + step - 1)
                    d1 = na - (i0 + step)
                    # Start of match in b_rev is (j0 + step - run_len); index 0 of b_rev IS the 3' end of b!
                    d2 = j0 + step - run_len
                    # Cap exponent to avoid float overflow on artificial 60-bp perfect palindromes
                    exp_val = min(24, run_len + run_gc)
                    total += (2.0 ** exp_val) / ((d1 + 1.0) * (d2 + 1.0))
                run_len = 0
                run_gc = 0
    return total


def _pair_cross_badness(pair_a: tuple[str, str], pair_b: tuple[str, str], cache: dict[tuple[str, str], float]) -> float:
    total = 0.0
    for oa in pair_a:
        for ob in pair_b:
            key = (oa, ob) if oa <= ob else (ob, oa)
            val = cache.get(key)
            if val is None:
                val = saddle_dimer_badness(oa, ob)
                cache[key] = val
            total += val
    return total


def _single_pair_loss(
    pair: dict,
    target_tm: float,
    conditions: thermo.Conditions,
    cache: dict[tuple[str, str], float],
) -> float:
    f, r = pair["forward"], pair["reverse"]
    ftm = pair.get("tm_forward_c")
    rtm = pair.get("tm_reverse_c")
    if ftm is None:
        ftm = thermo.calc_polymerase_tm(f, conditions)["tm_c"]
        pair["tm_forward_c"] = round(ftm, 2)
    if rtm is None:
        rtm = thermo.calc_polymerase_tm(r, conditions)["tm_c"]
        pair["tm_reverse_c"] = round(rtm, 2)
    # Self-dimers + intra-pair dimer Badness + Tm deviation penalty
    intra = 0.0
    for oa, ob in ((f, f), (r, r), (f, r)):
        key = (oa, ob) if oa <= ob else (ob, oa)
        val = cache.get(key)
        if val is None:
            val = saddle_dimer_badness(oa, ob)
            cache[key] = val
        intra += val
    tm_pen = 6.0 * (abs(ftm - target_tm) + abs(rtm - target_tm)) + 10.0 * max(0.0, abs(ftm - rtm) - 2.0)
    return intra + tm_pen


def _saddle_optimize_pool(
    pool_targets: list[dict],
    *,
    target_tm: float,
    conditions: thermo.Conditions,
    sa_iterations: int,
    seed: int,
    temperature_c: float,
) -> dict:
    """Run Xie et al. (2022) SADDLE Simulated Annealing over candidate pools for one reaction tube."""
    m = len(pool_targets)
    rng = random.Random(seed)
    bad_cache: dict[tuple[str, str], float] = {}

    # Precompute single-pair losses
    single_losses: list[list[float]] = []
    for t in pool_targets:
        sl = [_single_pair_loss(c, target_tm, conditions, bad_cache) for c in t["candidates"]]
        single_losses.append(sl)

    # Start from rank-0 (Primer3 top) candidate per target so we measure genuine improvement over greedy single-plex!
    chosen = [0] * m

    def _pair_seq(ti: int, ci: int) -> tuple[str, str]:
        c = pool_targets[ti]["candidates"][ci]
        return (c["forward"], c["reverse"])

    def _total_loss(sel: list[int]) -> float:
        tot = sum(single_losses[i][sel[i]] for i in range(m))
        for i in range(m):
            pi = _pair_seq(i, sel[i])
            for j in range(i + 1, m):
                tot += _pair_cross_badness(pi, _pair_seq(j, sel[j]), bad_cache)
        return tot

    initial_loss = _total_loss(chosen)
    cur_loss = initial_loss
    best_chosen = list(chosen)
    best_loss = initial_loss

    variable_targets = [i for i in range(m) if len(pool_targets[i]["candidates"]) > 1]
    trace: list[dict] = [{"step": 0, "loss": round(initial_loss, 2)}]

    if variable_targets and m >= 2:
        t0 = max(20.0, initial_loss * 0.25)
        t_min = 0.25
        steps = max(50, sa_iterations)
        sample_every = max(1, steps // 10)
        for step in range(1, steps + 1):
            temp = max(t_min, t0 * ((t_min / t0) ** (step / steps)))
            ti = variable_targets[rng.randrange(len(variable_targets))]
            old_ci = chosen[ti]
            n_cands = len(pool_targets[ti]["candidates"])
            new_ci = rng.randrange(n_cands - 1)
            if new_ci >= old_ci:
                new_ci += 1

            # Exact O(m) incremental delta loss!
            old_pair = _pair_seq(ti, old_ci)
            new_pair = _pair_seq(ti, new_ci)
            delta = single_losses[ti][new_ci] - single_losses[ti][old_ci]
            for j in range(m):
                if j == ti:
                    continue
                pj = _pair_seq(j, chosen[j])
                delta += _pair_cross_badness(new_pair, pj, bad_cache) - _pair_cross_badness(old_pair, pj, bad_cache)

            if delta <= 0.0 or rng.random() < math.exp(-min(50.0, delta / temp)):
                chosen[ti] = new_ci
                cur_loss += delta
                if cur_loss < best_loss:
                    best_loss = cur_loss
                    best_chosen = list(chosen)
            if step % sample_every == 0 or step == steps:
                trace.append({"step": step, "loss": round(best_loss, 2)})

    # Post-optimization thermodynamic verification on highest-Badness cross-pairs (or all pairs if m <= 15)
    selected_entries = []
    for i, t in enumerate(pool_targets):
        cand = t["candidates"][best_chosen[i]]
        selected_entries.append({
            "target_name": t["name"],
            "selected_candidate_index": best_chosen[i],
            "candidate_pool_size": len(t["candidates"]),
            **cand,
        })

    cross_scored: list[tuple[float, int, str, int, str, str, str]] = []
    for i in range(m):
        for j in range(i + 1, m):
            for s1 in SIDES:
                for s2 in SIDES:
                    oa = selected_entries[i][s1]
                    ob = selected_entries[j][s2]
                    b = saddle_dimer_badness(oa, ob)
                    cross_scored.append((b, i, s1, j, s2, oa, ob))
    cross_scored.sort(key=lambda x: -x[0])

    cond = {**thermo.conditions_kwargs(conditions, temp_c=temperature_c), "max_loop": 30}
    verify_cap = len(cross_scored) if m <= 12 else min(len(cross_scored), 60)
    flagged_dimers: list[dict] = []
    worst_dg = 0.0
    for bad_val, i, s1, j, s2, oa, ob in cross_scored[:verify_cap]:
        dup = thermo.safe_calc_homodimer(oa, **cond) if oa == ob else thermo.safe_calc_heterodimer(oa, ob, **cond)
        dg = round(dup.dg / 1000.0, 3) if dup.structure_found else 0.0
        end_a = thermo.safe_calc_end_stability(oa, ob, **cond)
        end_b = thermo.safe_calc_end_stability(ob, oa, **cond)
        end_dg = min(
            round(end_a.dg / 1000.0, 3) if end_a.structure_found else 0.0,
            round(end_b.dg / 1000.0, 3) if end_b.structure_found else 0.0,
        )
        worst_dg = min(worst_dg, dg)
        if dg <= -6.0 or end_dg <= -5.0:
            flagged_dimers.append({
                "first": {"target": selected_entries[i]["target_name"], "side": s1},
                "second": {"target": selected_entries[j]["target_name"], "side": s2},
                "saddle_badness": round(bad_val, 2),
                "dimer_dg_kcal_mol": dg,
                "worst_3prime_dg_kcal_mol": end_dg,
            })

    reduction_pct = round(100.0 * (initial_loss - best_loss) / initial_loss, 2) if initial_loss > 1e-6 else 0.0
    return {
        "target_count": m,
        "initial_saddle_loss": round(initial_loss, 2),
        "optimized_saddle_loss": round(best_loss, 2),
        "loss_reduction_percent": reduction_pct,
        "worst_verified_dimer_dg_kcal_mol": round(worst_dg, 3),
        "flagged_dimer_count": len(flagged_dimers),
        "flagged_dimers": flagged_dimers[:25],
        "convergence_trace": trace,
        "selected_pairs": selected_entries,
    }


def _generate_candidates_for_target(
    store,
    target: MultiplexTargetSpec,
    *,
    candidates_per_target: int,
    target_tm_c: float,
    product_min: int,
    product_max: int,
    conditions: thermo.Conditions,
) -> list[dict]:
    if target.candidates:
        return [
            {
                "forward": c.forward,
                "reverse": c.reverse,
                **({"product_length_bp": c.product_length_bp} if c.product_length_bp is not None else {}),
                **({"start": c.start, "end": c.end} if c.start is not None and c.end is not None else {}),
            }
            for c in target.candidates
        ]
    topo_lit: Literal["linear", "circular"] | None = (
        "circular" if target.topology == "circular" else ("linear" if target.topology == "linear" else None)
    )
    src = constructs.SequenceSource(
        project_id=target.project_id,
        sequence_id=target.sequence_id,
        revision=target.revision,
        sequence=target.sequence,
        topology=topo_lit,
        name=target.name,
    )
    rec = constructs.resolve_record(store, src)
    seq_len = len(rec["sequence"])
    eff_max = min(product_max, seq_len)
    eff_min = min(product_min, eff_max)
    t_obj = (
        engines.Target(segments=[engines.Segment(start=target.target_start, end=target.target_end)], strand=1)
        if target.target_start is not None and target.target_end is not None
        else None
    )
    params = engines.DesignParams(
        profile="custom-v1",
        candidate_count=candidates_per_target,
        tm_celsius=engines.TmRange(min=max(45.0, target_tm_c - 4.0), opt=target_tm_c, max=min(78.0, target_tm_c + 4.0)),
        product_size_bp=engines.ProductRange(min=max(40, eff_min), max=max(40, eff_max)),
        target=t_obj,
        conditions=conditions,
    )
    res = engines.design(rec, params, _run_primer3)
    cands = res.get("candidates") or []
    if not cands:
        raise ApiError(422, "NO_MULTIPLEX_CANDIDATES", f"Primer3 found no candidate primers for target '{target.name}'")
    return [
        {
            "forward": c["forward"]["sequence"],
            "reverse": c["reverse"]["sequence"],
            "tm_forward_c": c["forward"]["tm_c"],
            "tm_reverse_c": c["reverse"]["tm_c"],
            "product_length_bp": c["product_length"],
            "start": c["product"]["start"],
            "end": c["product"]["end"],
        }
        for c in cands
    ]


def optimize_multiplex_panel(body: SaddleOptimizeRequest, store=None) -> dict:
    """Global SADDLE simulated-annealing multiplex PCR panel optimization with optional multi-pool splitting."""
    engine = _engine_identity()
    resolved_targets: list[dict] = []
    for idx, t in enumerate(body.targets):
        cands = _generate_candidates_for_target(
            store,
            t,
            candidates_per_target=body.candidates_per_target,
            target_tm_c=body.target_tm_c,
            product_min=body.product_min,
            product_max=body.product_max,
            conditions=body.conditions,
        )
        pool_idx = t.pool_index if t.pool_index is not None else (idx % body.pool_count)
        resolved_targets.append({"name": t.name, "pool_index": pool_idx % body.pool_count, "candidates": cands})

    pools_map: dict[int, list[dict]] = defaultdict(list)
    for rt in resolved_targets:
        pools_map[rt["pool_index"]].append(rt)

    pool_results = []
    total_init = 0.0
    total_opt = 0.0
    for pool_id in sorted(pools_map):
        pr = _saddle_optimize_pool(
            pools_map[pool_id],
            target_tm=body.target_tm_c,
            conditions=body.conditions,
            sa_iterations=body.sa_iterations,
            seed=body.seed + pool_id * 997,
            temperature_c=body.temperature_c,
        )
        total_init += pr["initial_saddle_loss"]
        total_opt += pr["optimized_saddle_loss"]
        pool_results.append({"pool_id": pool_id + 1, **pr})

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(("pool", "target", "side", "sequence_5to3", "tm_c", "product_length_bp"))
    for pr in pool_results:
        for pair in pr["selected_pairs"]:
            writer.writerow((pr["pool_id"], spreadsheet_cell(pair["target_name"]), "forward", pair["forward"], pair.get("tm_forward_c", ""), pair.get("product_length_bp", "")))
            writer.writerow((pr["pool_id"], spreadsheet_cell(pair["target_name"]), "reverse", pair["reverse"], pair.get("tm_reverse_c", ""), pair.get("product_length_bp", "")))

    overall_red = round(100.0 * (total_init - total_opt) / total_init, 2) if total_init > 1e-6 else 0.0
    return {
        "method": "saddle_simulated_annealing_multiplex_v1",
        "reference": "Xie NG et al. (2022) Nature Communications 13:1881 (SADDLE)",
        "engine": engine,
        "target_count": len(body.targets),
        "pool_count": len(pool_results),
        "total_initial_saddle_loss": round(total_init, 2),
        "total_optimized_saddle_loss": round(total_opt, 2),
        "overall_loss_reduction_percent": overall_red,
        "pools": pool_results,
        "order_csv": buf.getvalue(),
        "validation": "untested",
    }


def design_tiled_multiplex_panel(body: TiledPanelRequest, store=None) -> dict:
    """PrimalScheme-style overlapping amplicon tiling across a long sequence with multi-pool SADDLE optimization."""
    engine = _engine_identity()
    rec = constructs.resolve_record(store, body)
    seq = rec["sequence"]
    n = len(seq)
    r_start = body.region_start if body.region_start is not None else 0
    r_end = body.region_end if body.region_end is not None else n
    if r_end > n:
        raise ApiError(422, "INVALID_INTERVAL", f"Region [{r_start}, {r_end}) exceeds sequence length {n}")
    span = r_end - r_start
    if span < body.amplicon_size_bp:
        raise ApiError(422, "SEQUENCE_TOO_SHORT_FOR_TILING", f"Region ({span} bp) is shorter than amplicon_size_bp ({body.amplicon_size_bp} bp)")

    # Construct overlapping tile windows stepping by (amplicon_size - min_overlap).
    step = body.amplicon_size_bp - body.min_overlap_bp
    tiles: list[tuple[int, int]] = []
    pos = r_start
    while pos < r_end:
        w_end = min(r_end, pos + body.amplicon_size_bp)
        w_start = max(r_start, w_end - body.amplicon_size_bp)
        if not tiles or (w_start, w_end) != tiles[-1]:
            tiles.append((w_start, w_end))
        if w_end >= r_end:
            break
        pos += step
    if len(tiles) > 100:
        raise ApiError(422, "TOO_MANY_TILES", f"Tiling produces {len(tiles)} amplicons (max 100); increase amplicon_size_bp")

    pool_targets: dict[int, list[dict]] = defaultdict(list)
    skipped_tiles: list[dict] = []
    for idx, (ts, te) in enumerate(tiles):
        sub_seq = seq[ts:te]
        amp_len = len(sub_seq)
        min_p = max(80, int(amp_len * 0.72))
        max_p = amp_len
        sub_rec = {"name": f"Tile_{idx + 1}", "sequence": sub_seq, "topology": "linear", "features": []}
        cands: list[dict] = []
        for tm_tol in (3.5, 6.0):
            params = engines.DesignParams(
                profile="custom-v1",
                candidate_count=body.candidates_per_tile,
                tm_celsius=engines.TmRange(min=max(45.0, body.target_tm_c - tm_tol), opt=body.target_tm_c, max=min(78.0, body.target_tm_c + tm_tol)),
                product_size_bp=engines.ProductRange(min=min_p, max=max_p),
                conditions=body.conditions,
            )
            res = engines.design(sub_rec, params, _run_primer3)
            cands = res.get("candidates") or []
            if cands:
                break
        if not cands:
            skipped_tiles.append({"tile_index": idx + 1, "window": [ts, te], "reason": "NO_PRIMER3_CANDIDATES"})
            continue
        pool_idx = idx % body.pool_count
        pool_targets[pool_idx].append({
            "name": f"Tile_{idx + 1}",
            "tile_index": idx + 1,
            "window": [ts, te],
            "candidates": [
                {
                    "forward": c["forward"]["sequence"],
                    "reverse": c["reverse"]["sequence"],
                    "tm_forward_c": c["forward"]["tm_c"],
                    "tm_reverse_c": c["reverse"]["tm_c"],
                    "product_length_bp": c["product_length"],
                    "start": ts + c["product"]["start"],
                    "end": ts + c["product"]["end"],
                }
                for c in cands
            ],
        })

    if not pool_targets:
        raise ApiError(422, "TILING_FAILED", "No valid tiled primer candidates could be generated across the template")

    pool_results = []
    covered_mask = bytearray(span)
    all_selected_tiles: list[dict] = []
    for pool_id in sorted(pool_targets):
        pr = _saddle_optimize_pool(
            pool_targets[pool_id],
            target_tm=body.target_tm_c,
            conditions=body.conditions,
            sa_iterations=body.sa_iterations,
            seed=body.seed + pool_id * 1009,
            temperature_c=37.0,
        )
        for sp in pr["selected_pairs"]:
            s_rel = max(0, sp["start"] - r_start)
            e_rel = min(span, sp["end"] - r_start)
            for p in range(s_rel, e_rel):
                covered_mask[p] = 1
            all_selected_tiles.append({"pool_id": pool_id + 1, **sp})
        pool_results.append({"pool_id": pool_id + 1, **pr})

    all_selected_tiles.sort(key=lambda x: x["start"])
    covered_bp = sum(covered_mask)
    overlaps = [
        all_selected_tiles[i]["end"] - all_selected_tiles[i + 1]["start"]
        for i in range(len(all_selected_tiles) - 1)
    ]

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(("pool", "tile", "side", "sequence_5to3", "start", "end", "tm_c", "product_length_bp"))
    for item in all_selected_tiles:
        writer.writerow((item["pool_id"], item["target_name"], "forward", item["forward"], item["start"], item["end"], item.get("tm_forward_c", ""), item.get("product_length_bp", "")))
        writer.writerow((item["pool_id"], item["target_name"], "reverse", item["reverse"], item["start"], item["end"], item.get("tm_reverse_c", ""), item.get("product_length_bp", "")))

    return {
        "method": "primalscheme_saddle_tiled_multiplex_v1",
        "engine": engine,
        "template_name": rec.get("name", "template"),
        "template_length_bp": n,
        "region": [r_start, r_end],
        "amplicon_size_bp": body.amplicon_size_bp,
        "min_overlap_bp": body.min_overlap_bp,
        "pool_count": len(pool_results),
        "total_tiles_planned": len(tiles),
        "designed_tile_count": len(all_selected_tiles),
        "skipped_tiles": skipped_tiles,
        "coverage_bp": covered_bp,
        "coverage_fraction": round(covered_bp / span, 4) if span else 0.0,
        "min_adjacent_overlap_bp": min(overlaps) if overlaps else None,
        "pools": pool_results,
        "order_csv": buf.getvalue(),
        "validation": "untested",
    }


@router.post("/primers/panel/review", status_code=202)
def submit_panel(
    body: PanelRequest, request: Request, response: Response, key: Key = None
):
    """Review cross-pair dimer predictions and cross-pair products across any project templates."""
    store = store_for(request)
    parameters = body.model_dump()
    prior = jobs.existing(store, KIND, body.project_id, key, parameters)
    if prior:
        return accept(response, prior)
    with store.tx() as db:
        ensure_active_project(db, body.project_id)
        members = [
            _load_member(db, body.project_id, sid) for sid in body.saved_pair_ids
        ]
    _distinct_members(members)
    engine = _engine_identity()
    payload = {
        "parameters": parameters,
        "members": members,
        "expected_primer3_py_version": engine["version"],
        "expected_native_sha256": engine["native_module_sha256"],
    }
    return accept(
        response,
        jobs.submit(
            store, KIND, body.project_id, payload, key, request_identity=parameters
        ),
    )


@router.post("/primers/panel/check")
def check_direct_panel(body: DirectPanelRequest):
    """Synchronous cross-dimer and 3'-end interaction screen for 2–64 arbitrary primer pairs."""
    engine = _engine_identity()
    members = [
        {"saved_pair_id": p.name, "name": p.name, "saved_oligos": {"forward": p.forward, "reverse": p.reverse}}
        for p in body.pairs
    ]
    interactions = _interactions(members, body)
    risky = [
        item for item in interactions
        if (item["dimer"]["delta_g_kcal_mol"] is not None and item["dimer"]["delta_g_kcal_mol"] <= -6.0)
        or (item["first_3prime"]["delta_g_kcal_mol"] is not None and item["first_3prime"]["delta_g_kcal_mol"] <= -5.0)
        or (item["second_3prime"]["delta_g_kcal_mol"] is not None and item["second_3prime"]["delta_g_kcal_mol"] <= -5.0)
    ]
    return {
        "method": "direct-multiplex-dimer-screen-v1",
        "engine": engine,
        "parameters": body.model_dump(),
        "pair_count": len(body.pairs),
        "interaction_count": len(interactions),
        "flagged_interaction_count": len(risky),
        "flagged_interactions": risky,
        "interactions": interactions,
    }


@router.post("/primers/panel/optimize")
def optimize_panel(body: SaddleOptimizeRequest, request: Request):
    """Combinatorial multiplex PCR panel optimization via SADDLE simulated annealing."""
    return optimize_multiplex_panel(body, store=store_for(request))


@router.post("/primers/panel/tile")
def tile_panel(body: TiledPanelRequest, request: Request):
    """PrimalScheme-style tiled multiplex amplicon panel design with multi-pool SADDLE optimization."""
    return design_tiled_multiplex_panel(body, store=store_for(request))


def _interactions(members, options):
    cond = {**thermo.conditions_kwargs(options.conditions, temp_c=options.temperature_c), "max_loop": 30}
    interactions = []
    for first, second in combinations(members, 2):
        for first_side, second_side in product(SIDES, repeat=2):
            a = first["saved_oligos"][first_side]
            b = second["saved_oligos"][second_side]
            if a == b:
                duplex = thermo.safe_calc_homodimer(a, output_structure=True, **cond)
            else:
                duplex = thermo.safe_calc_heterodimer(a, b, output_structure=True, **cond)
            interactions.append(
                {
                    "first": {
                        "saved_pair_id": first["saved_pair_id"],
                        "side": first_side,
                    },
                    "second": {
                        "saved_pair_id": second["saved_pair_id"],
                        "side": second_side,
                    },
                    "same_oligo": a == b,
                    "saddle_badness": round(saddle_dimer_badness(a, b), 2),
                    "dimer": thermo.thermo_struct(duplex),
                    "first_3prime": thermo.thermo_struct(thermo.safe_calc_end_stability(a, b, **cond)),
                    "second_3prime": thermo.thermo_struct(thermo.safe_calc_end_stability(b, a, **cond)),
                }
            )
    return interactions


def _products(members, references, options):
    hits: list[dict] = []
    products_by_interval = defaultdict(list)
    expected = defaultdict(list)
    for member in members:
        mapped = member.get("bindings")
        if mapped:
            expected[
                (
                    member["reference_accession"],
                    mapped["forward"]["start"],
                    mapped["reverse"]["end"],
                )
            ].append(member["saved_pair_id"])
    for accession, ref in references.items():
        by_strand: dict[int, list[tuple[str, dict]]] = {1: [], -1: []}
        for member in members:
            mapped = member.get("bindings") or {}
            for side, full_oligo in member["saved_oligos"].items():
                oligo = mapped.get(side, {}).get("sequence") or full_oligo
                for strand, word in (
                    (1, oligo),
                    (-1, reverse_complement(oligo)),
                ):
                    index = ref["sequence"].find(word)
                    while index >= 0:
                        hit = {
                            "id": str(len(hits) + 1),
                            "saved_pair_id": member["saved_pair_id"],
                            "primer": side,
                            "subject": accession,
                            "strand": strand,
                            "start": index,
                            "end": index + len(word),
                        }
                        hits.append(hit)
                        by_strand[strand].append((oligo, hit))
                        index = ref["sequence"].find(word, index + 1)
        for (left_seq, left), (right_seq, right) in product(
            by_strand[1], by_strand[-1]
        ):
            length = right["end"] - left["start"]
            if (
                left["saved_pair_id"] != right["saved_pair_id"]
                and left_seq != right_seq
                and left["end"] <= right["start"]
                and options.product_min <= length <= options.product_max
            ):
                products_by_interval[(accession, left["start"], right["end"])].append(
                    [left["id"], right["id"]]
                )
    products = [
        {
            "subject": accession,
            "start": start,
            "end": end,
            "length_bp": end - start,
            "supporting_hit_pairs": ids,
            "matches_expected_interval_of": expected.get((accession, start, end), []),
        }
        for (accession, start, end), ids in sorted(products_by_interval.items())
    ]
    return hits, products


def review_panel(payload):
    options = PanelRequest.model_validate(payload["parameters"])
    members = payload["members"]
    if [m["saved_pair_id"] for m in members] != options.saved_pair_ids:
        raise _inconsistent()
    references = {}
    for member in members:
        ref = _verified_member(member, options.project_id)
        if ref is not None:
            references[ref["accession"]] = ref
    _distinct_members(members)
    engine = _engine_identity()
    if (
        engine["version"] != payload["expected_primer3_py_version"]
        or engine["native_module_sha256"] != payload["expected_native_sha256"]
    ):
        raise ApiError(
            409,
            "ENGINE_VERSION_MISMATCH",
            "The frozen thermodynamics engine is unavailable",
        )
    interactions = _interactions(members, options)
    hits, products = _products(members, references, options)
    warnings = [
        "EXACT_FULL_LENGTH_BINDING_ONLY",
        "CROSS_MEMBER_DISTINCT_OLIGOS_ONLY",
        "CURRENT_MEMBER_TEMPLATES_ONLY",
        "GENOME_SPECIFICITY_NOT_CHECKED",
        "EXPERIMENTAL_VALIDATION_NOT_PERFORMED",
    ]
    return {
        "method": METHOD,
        "engine": engine,
        "parameters": options.model_dump(),
        "max_loop": 30,
        "members": [
            {
                k: m[k]
                for k in (
                    "saved_pair_id",
                    "saved_pair_revision",
                    "design_run_id",
                    "candidate_id",
                    "reference_accession",
                    "name",
                )
            }
            for m in members
        ],
        "references": [
            {"accession": rec["accession"], "sha256": rec["sha256"], "source_url": rec.get("source_url")}
            for rec in references.values()
        ],
        "interactions": interactions,
        "hits": hits,
        "products": products,
        "cross_product_count": len(products),
        "interaction_count": len(interactions),
        "evidence": {
            "execution": "completed",
            "scope": "panel",
            "coverage": "member_templates",
            "outcome": "panel_reviewed",
            "validation": "untested",
            "warnings": warnings,
        },
    }
