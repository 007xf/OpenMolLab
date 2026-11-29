"""HTTP router for the Molecular Biology Design Studio (/api/v1/tools/*).

Domain logic lives in cohesive modules: ``constructs``, ``orfs_restriction``, ``cloning``,
``codon_opt``, ``engines``, and ``thermo``.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import engines
from .cloning import (
    GibsonInput,
    GoldenGateInput,
    GoldenGateOverhangSetInput,
    MutagenesisInput,
    RestrictionCloningInput,
    design_gibson,
    design_golden_gate,
    design_mutagenesis,
    design_restriction_cloning,
    optimize_gg_overhangs,
)
from .codon_opt import (
    CodonOptimizeInput,
    SynthesisCheckInput,
    check_synthesis_complexity,
    optimize_codons,
)
from .constructs import (
    ComposeInput,
    SequenceSource,
    compose_construct,
    get_sequence_lineage,
    list_project_lineage,
    resolve_record,
    save_construct,
)
from .orfs_restriction import (
    ORFInput,
    ProteinPropertiesInput,
    RestrictionInput,
    analyze_protein_from_input,
    analyze_restriction,
    find_orfs_in_sequence,
)
from .storage import ApiError, store_for
from .thermo import ThermoParams
from .worker import run_engine

router = APIRouter(tags=["Molecular biology design studio"])


class DirectDesignInput(SequenceSource):
    parameters: engines.DesignParams = Field(default_factory=engines.DesignParams)
    target: engines.Target | None = None
    save_to_project_id: str | None = None

class DirectPCRInput(SequenceSource):
    forward: engines.Oligo
    reverse: engines.Oligo
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=5000, ge=1, le=20000)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    three_prime_exact: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def valid_range(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        return self

@router.post("/tools/design")
def direct_design(body: DirectDesignInput, request: Request):
    store = store_for(request)
    rec = resolve_record(store, body)
    params = body.parameters.model_copy(update={"target": body.target}) if body.target else body.parameters
    try:
        engines.validate_design(rec, params)
    except ValueError as exc:
        raise ApiError(422, "INVALID_DESIGN_TARGET", str(exc)) from None
    cap = engines.capabilities()["primer3"]
    if not cap["available"]:
        raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": cap["missing"]})
    try:
        result = engines.design(rec, params, run_engine)
    except (ValueError, RuntimeError) as exc:
        raise ApiError(422, "PRIMER_DESIGN_FAILED", str(exc)) from None
    result.pop("raw_input", None)
    result.pop("raw_output", None)
    if body.save_to_project_id and body.sequence is not None:
        saved = save_construct(
            store, body.save_to_project_id, rec["name"], rec["sequence"], rec["topology"], rec.get("features", []),
            description="Saved via direct primer design",
        )
        result["saved_sequence"] = saved
    return result


@router.post("/tools/thermo")
def direct_thermo(body: ThermoParams):
    cap = engines.capabilities()["thermodynamics"]
    if not cap["available"]:
        raise ApiError(503, "THERMODYNAMICS_UNAVAILABLE", "Local Primer3 thermodynamics are unavailable")
    return engines.analyze_oligos(body, expected_engine_version=cap["version"])


@router.post("/tools/pcr")
def direct_pcr(body: DirectPCRInput, request: Request):
    rec = resolve_record(store_for(request), body)
    return engines.simulate_pcr(
        rec["sequence"],
        body.forward,
        body.reverse,
        topology=rec.get("topology", "linear"),
        subject=rec.get("name", "template"),
        product_min=body.product_min,
        product_max=body.product_max,
        max_mismatches=body.max_mismatches,
        three_prime_exact=body.three_prime_exact,
    )


@router.post("/tools/orfs")
def tool_orfs(body: ORFInput, request: Request):
    rec = resolve_record(store_for(request), body)
    return find_orfs_in_sequence(
        rec["sequence"],
        topology=rec.get("topology", "linear"),
        min_aa=body.min_aa,
        genetic_code=body.genetic_code,
        start_codons=body.start_codons,
        include_nested=body.include_nested,
        max_orfs=body.max_orfs,
    )


@router.post("/tools/restriction")
def tool_restriction(body: RestrictionInput, request: Request):
    rec = resolve_record(store_for(request), body)
    return analyze_restriction(
        rec["sequence"],
        topology=rec.get("topology", "linear"),
        enzymes=body.enzymes,
        supplier_set=body.supplier_set,
        unique_only=body.unique_only,
        max_cuts=body.max_cuts,
        min_recognition_length=body.min_recognition_length,
        overhang=body.overhang,
        type_iis_only=body.type_iis_only,
        digest_enzymes=body.digest_enzymes,
    )


@router.post("/tools/cloning/gibson")
def tool_gibson(body: GibsonInput, request: Request):
    return design_gibson(body, store=store_for(request))


@router.post("/tools/cloning/golden-gate")
def tool_golden_gate(body: GoldenGateInput, request: Request):
    return design_golden_gate(body, store=store_for(request))


@router.post("/tools/cloning/golden-gate/overhangs")
def tool_golden_gate_overhangs(body: GoldenGateOverhangSetInput):
    return optimize_gg_overhangs(
        body.count,
        enzyme=body.enzyme,
        fixed_overhangs=body.fixed_overhangs,
        avoid_overhangs=body.avoid_overhangs,
        seed=body.seed,
    )


@router.post("/tools/cloning/mutagenesis")
def tool_mutagenesis(body: MutagenesisInput, request: Request):
    return design_mutagenesis(body, store=store_for(request))


@router.post("/tools/cloning/restriction-ligation")
def tool_restriction_cloning(body: RestrictionCloningInput, request: Request):
    return design_restriction_cloning(body, store=store_for(request))


@router.post("/tools/protein/properties")
def tool_protein_properties(body: ProteinPropertiesInput, request: Request):
    return analyze_protein_from_input(body, store=store_for(request))


@router.post("/tools/codon-optimize")
def tool_codon_optimize(body: CodonOptimizeInput, request: Request):
    return optimize_codons(body, store=store_for(request))


@router.post("/tools/synthesis-check")
def tool_synthesis_check(body: SynthesisCheckInput, request: Request):
    rec = resolve_record(store_for(request), body)
    return check_synthesis_complexity(
        rec["sequence"],
        window_bp=body.window_bp,
        gc_window_min=body.gc_window_min,
        gc_window_max=body.gc_window_max,
        max_homopolymer_gc=body.max_homopolymer_gc,
        max_homopolymer_at=body.max_homopolymer_at,
        min_direct_repeat_bp=body.min_direct_repeat_bp,
        min_inverted_repeat_bp=body.min_inverted_repeat_bp,
        check_hairpins=body.check_hairpins,
    )


@router.post("/tools/construct/compose")
def tool_compose(body: ComposeInput, request: Request):
    return compose_construct(body, store=store_for(request))


@router.get("/sequences/{sequence_id}/lineage")
def sequence_lineage(sequence_id: str, request: Request):
    return get_sequence_lineage(store_for(request), sequence_id)


@router.get("/projects/{project_id}/lineage")
def project_lineage(project_id: str, request: Request):
    return list_project_lineage(store_for(request), project_id)
