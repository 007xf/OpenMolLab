"""Human-in-the-loop AI Experimental Design Proposal preview & approval workflow (Layer 3).

Allows AI agents to emit structured JSON proposals (`openmollab.design-proposal/v1`) recommending
constructs/revisions, primer pairs, and mutagenesis plans. OpenMolLab independently computes
every nucleotide/CDS Diff, synthesis score, and Primer3 thermodynamic metric locally before a
human explicitly approves committing the proposal to the shared workspace (`validation: "untested"`).
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import ConfigDict, Field, StringConstraints, model_validator

from . import (
    cloning,
    codon_opt,
    constructs,
    primer_library,
    sequences,
    thermo,
    workspace_search,
)
from .bio import LongOligo, StrictModel, oligo_biophysics
from .sequence_models import Feature, Name, Topology
from .storage import ApiError, Store, canonical, sha256, store_for

router = APIRouter(tags=["AI design proposals"])

PROPOSAL_SCHEMA = "openmollab.design-proposal/v1"
MAX_PROPOSAL_DNA = 200_000
DnaString = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, min_length=10, max_length=MAX_PROPOSAL_DNA, pattern=r"^[ACGTRYSWKMBDHVNacgtryswkmbdhvn]+$"),
]
TagStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class ProposedConstruct(StrictModel):
    name: Name
    sequence: DnaString
    topology: Topology = "linear"
    mode: Literal["new_sequence", "update_revision"] = "new_sequence"
    target_sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    expected_revision: int | None = Field(default=None, ge=1)
    features: list[Feature] = Field(default_factory=list, max_length=500)
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def check_mode(self):
        if self.mode == "update_revision":
            if not self.target_sequence_id:
                raise ValueError("update_revision requires target_sequence_id")
            if self.expected_revision is None:
                raise ValueError("update_revision requires expected_revision")
        return self


class ProposedPrimerPair(StrictModel):
    name: Name
    forward: LongOligo
    reverse: LongOligo
    sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    polymerase: str = "standard"
    tags: list[TagStr] = Field(default_factory=list, max_length=12)
    notes: str = Field(default="", max_length=1000)


class ProposedMutagenesis(StrictModel):
    name: Name
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    replacement: str = Field(default="", max_length=500, pattern=r"^[ACGTacgt]*$")
    strategy: Literal["both", "back_to_back", "overlapping"] = "both"
    cds_start: int | None = Field(default=None, ge=0)
    cds_end: int | None = Field(default=None, ge=1)
    cds_strand: Literal[1, -1] = 1
    save_mutant_construct: bool = True
    save_primers: bool = True
    notes: str = Field(default="", max_length=1000)


class DesignProposalInput(StrictModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)

    proposal_schema: Literal["openmollab.design-proposal/v1"] = Field(alias="schema")
    project_id: str = Field(min_length=1, max_length=128)
    expected_project_revision: int | None = Field(default=None, ge=1)
    title: Name
    rationale: str = Field(default="", max_length=10000)
    proposed_by: str = Field(default="ai_assistant", min_length=1, max_length=120)
    constructs: list[ProposedConstruct] = Field(default_factory=list, max_length=10)
    primer_pairs: list[ProposedPrimerPair] = Field(default_factory=list, max_length=25)
    mutagenesis_plans: list[ProposedMutagenesis] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def check_nonempty(self):
        if not (self.constructs or self.primer_pairs or self.mutagenesis_plans):
            raise ValueError("Design proposal must contain at least one construct, primer pair, or mutagenesis plan")
        return self


class ApplyDesignProposalInput(StrictModel):
    proposal: DesignProposalInput
    approved: bool = False
    expected_preview_sha256: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


def _evaluate_primer_pair(item: ProposedPrimerPair) -> dict[str, Any]:
    poly_key = item.polymerase if item.polymerase in thermo.POLYMERASE_PROFILES else "standard"
    cond = thermo.Conditions.model_validate({"polymerase": poly_key})
    kw = thermo.conditions_kwargs(cond)

    def _side(seq: str) -> dict[str, Any]:
        std_tm = round(thermo.safe_calc_tm(seq, **kw), 2)
        poly_tm = thermo.calc_polymerase_tm(seq, cond)
        hp = thermo.safe_calc_hairpin(seq, **kw)
        hd = thermo.safe_calc_homodimer(seq, **kw)
        bio_m = oligo_biophysics(seq)
        return {
            "sequence": seq,
            "length_bp": len(seq),
            "gc_percent": bio_m["gc_percent"],
            "standard_tm_c": std_tm,
            "tm_c": poly_tm["tm_c"],
            "tm_model": poly_tm["tm_model"],
            "hairpin_dg_kcal_mol": round(hp.dg / 1000.0, 2) if hp.structure_found else 0.0,
            "homodimer_dg_kcal_mol": round(hd.dg / 1000.0, 2) if hd.structure_found else 0.0,
        }

    fwd = _side(item.forward)
    rev = _side(item.reverse)
    het = thermo.safe_calc_heterodimer(item.forward, item.reverse, **kw)
    het_dg = round(het.dg / 1000.0, 2) if het.structure_found else 0.0
    end_fr = thermo.safe_calc_end_stability(item.forward, item.reverse, **kw)
    end_rf = thermo.safe_calc_end_stability(item.reverse, item.forward, **kw)
    worst_3p = min(
        round(end_fr.dg / 1000.0, 2) if end_fr.structure_found else 0.0,
        round(end_rf.dg / 1000.0, 2) if end_rf.structure_found else 0.0,
    )
    delta_tm = round(abs(float(fwd["tm_c"]) - float(rev["tm_c"])), 2)

    warnings: list[str] = []
    if delta_tm > 3.0:
        warnings.append(f"Pair ΔTm is {delta_tm:.1f} °C (>3.0 °C).")
    if het_dg <= -6.0:
        warnings.append(f"Stable heterodimer predicted (ΔG {het_dg:.2f} kcal/mol).")
    if fwd["hairpin_dg_kcal_mol"] <= -3.0 or rev["hairpin_dg_kcal_mol"] <= -3.0:
        warnings.append("Stable intramolecular hairpin predicted (ΔG <= -3.0 kcal/mol).")
    if worst_3p <= -5.0:
        warnings.append(f"3'-end cross-dimer risk (ΔG {worst_3p:.2f} kcal/mol).")

    return {
        "name": item.name,
        "polymerase": poly_key,
        "forward": fwd,
        "reverse": rev,
        "delta_tm_c": delta_tm,
        "heterodimer_dg_kcal_mol": het_dg,
        "worst_three_prime_dg_kcal_mol": round(worst_3p, 2),
        "tags": list(dict.fromkeys(["ai-proposal", *item.tags])),
        "notes": item.notes,
        "warnings": warnings,
    }


def preview_proposal(store: Store, project_id: str, proposal: DesignProposalInput) -> dict[str, Any]:
    """Deterministically validate an AI design proposal and compute all diffs & metrics without writing."""
    if proposal.project_id != project_id:
        raise ApiError(422, "PROPOSAL_PROJECT_MISMATCH", "Proposal project_id does not match the target project")

    with store.tx() as db:
        proj = dict(sequences.ensure_active_project(db, project_id))
        if proposal.expected_project_revision is not None:
            sequences.check_version(proposal.expected_project_revision, proj["revision"])

    revision_anchors: dict[str, int] = {"project_revision": int(proj["revision"])}
    construct_previews: list[dict[str, Any]] = []
    primer_previews: list[dict[str, Any]] = []
    mutagenesis_previews: list[dict[str, Any]] = []
    warnings: list[str] = []

    for idx, item in enumerate(proposal.constructs):
        feat_dicts = [f.model_dump(mode="json") for f in item.features]
        if feat_dicts:
            sequences.validate_features(feat_dicts, len(item.sequence))
        synth = codon_opt.check_synthesis_complexity(item.sequence, check_hairpins=False)
        diff_summary: dict[str, Any] | None = None
        if item.target_sequence_id:
            with store.tx() as db:
                target_rec = sequences.get_revision(db, item.target_sequence_id, None, project_id)
                if item.mode == "update_revision":
                    if target_rec["source"].get("molecule_type") == "mRNA":
                        raise ApiError(422, "MRNA_READ_ONLY", "Imported mRNA sequences are read-only and cannot be modified in-place")
                    sequences.check_version(int(item.expected_revision or 0), target_rec["revision"])
            revision_anchors[f"construct:{idx}:{item.target_sequence_id}"] = int(target_rec["revision"])
            diff_res = workspace_search.diff_sequences(
                workspace_search.SequenceDiffInput(
                    left=constructs.SequenceSource(project_id=project_id, sequence_id=item.target_sequence_id, revision=target_rec["revision"]),
                    right=constructs.SequenceSource(name=item.name, sequence=item.sequence, topology=item.topology),
                    max_blocks=40,
                ),
                store=store,
            )
            diff_summary = {
                "target_sequence_id": item.target_sequence_id,
                "target_name": target_rec["name"],
                "target_revision": target_rec["revision"],
                "identical": diff_res["identical"],
                "identity_fraction": diff_res["identity_fraction"],
                "difference_count": diff_res["difference_count"],
                "mismatch_count": diff_res["mismatch_count"],
                "insertion_bp": diff_res["insertion_bp"],
                "deletion_bp": diff_res["deletion_bp"],
                "protein_altering_count": diff_res["protein_altering_count"],
                "differences": diff_res["differences"][:30],
            }
        construct_previews.append({
            "name": item.name,
            "mode": item.mode,
            "topology": item.topology,
            "length_bp": len(item.sequence),
            "sha256": sha256(item.sequence),
            "feature_count": len(feat_dicts),
            "synthesizability": synth["synthesizability"],
            "complexity_score": synth["complexity_score"],
            "gc_percent": synth["overall_gc_percent"],
            "diff": diff_summary,
            "notes": item.notes,
        })
        if synth["synthesizability"] != "standard":
            warnings.append(f"Construct '{item.name}' synthesis complexity is '{synth['synthesizability']}' (score {synth['complexity_score']}).")

    for pair_item in proposal.primer_pairs:
        if pair_item.sequence_id:
            with store.tx() as db:
                ref_rec = sequences.get_revision(db, pair_item.sequence_id, pair_item.revision, project_id)
            revision_anchors[f"primer_ref:{pair_item.sequence_id}"] = int(ref_rec["revision"])
        p_eval = _evaluate_primer_pair(pair_item)
        primer_previews.append(p_eval)
        for w in p_eval["warnings"]:
            warnings.append(f"Primer pair '{pair_item.name}': {w}")

    for idx, mut in enumerate(proposal.mutagenesis_plans):
        with store.tx() as db:
            ref_rec = sequences.get_revision(db, mut.sequence_id, mut.revision, project_id)
        revision_anchors[f"mut:{idx}:{mut.sequence_id}"] = int(ref_rec["revision"])
        mut_input = cloning.MutagenesisInput(
            project_id=project_id,
            sequence_id=mut.sequence_id,
            revision=ref_rec["revision"],
            start=mut.start,
            end=mut.end,
            replacement=mut.replacement,
            strategy=mut.strategy,
            cds_start=mut.cds_start,
            cds_end=mut.cds_end,
            cds_strand=mut.cds_strand,
            construct_name=mut.name,
        )
        mut_res = cloning.design_mutagenesis(mut_input, store=store)
        mut_diff = workspace_search.diff_sequences(
            workspace_search.SequenceDiffInput(
                left=constructs.SequenceSource(project_id=project_id, sequence_id=mut.sequence_id, revision=ref_rec["revision"]),
                right=constructs.SequenceSource(name=mut.name, sequence=mut_res["mutant_sequence"], topology=ref_rec["topology"]),
                max_blocks=20,
            ),
            store=store,
        )
        mutagenesis_previews.append({
            "name": mut.name,
            "sequence_id": mut.sequence_id,
            "source_name": ref_rec["name"],
            "source_revision": ref_rec["revision"],
            "start": mut.start,
            "end": mut.end,
            "replacement": mut.replacement,
            "strategy": mut.strategy,
            "mutant_length_bp": mut_res["mutant_length_bp"],
            "protein_effect": mut_res.get("protein_effect"),
            "designs": mut_res.get("designs", {}),
            "diff_summary": {
                "difference_count": mut_diff["difference_count"],
                "protein_altering_count": mut_diff["protein_altering_count"],
                "differences": mut_diff["differences"][:10],
            },
            "notes": mut.notes,
        })

    canonical_proposal = proposal.model_dump(mode="json", by_alias=True)
    preview_sha = sha256(canonical({"proposal": canonical_proposal, "anchors": revision_anchors}))

    return {
        "schema": PROPOSAL_SCHEMA,
        "project_id": project_id,
        "project_name": proj["name"],
        "project_revision": proj["revision"],
        "title": proposal.title,
        "rationale": proposal.rationale,
        "proposed_by": proposal.proposed_by,
        "preview_sha256": preview_sha,
        "requires_human_approval": True,
        "validation": "untested",
        "summary": {
            "construct_count": len(construct_previews),
            "primer_pair_count": len(primer_previews),
            "mutagenesis_count": len(mutagenesis_previews),
            "warning_count": len(warnings),
        },
        "construct_previews": construct_previews,
        "primer_pair_previews": primer_previews,
        "mutagenesis_previews": mutagenesis_previews,
        "warnings": warnings,
    }


def apply_proposal(store: Store, project_id: str, body: ApplyDesignProposalInput) -> dict[str, Any]:
    """Commit a human-approved AI design proposal after verifying its exact preview SHA-256."""
    if not body.approved:
        raise ApiError(
            422,
            "HUMAN_APPROVAL_REQUIRED",
            "Explicit human approval (approved=true) is required before committing an AI design proposal.",
        )

    preview = preview_proposal(store, project_id, body.proposal)
    if preview["preview_sha256"] != body.expected_preview_sha256:
        raise ApiError(
            409,
            "PROPOSAL_STALE_OR_MODIFIED",
            "The proposal or underlying project/sequence revisions changed since preview; re-preview before approving.",
            {"current_preview_sha256": preview["preview_sha256"]},
        )

    created_sequences: list[dict[str, Any]] = []
    updated_sequences: list[dict[str, Any]] = []
    saved_primer_pairs: list[dict[str, Any]] = []

    proposal = body.proposal

    # 1. Commit proposed constructs (new sequence or new immutable revision)
    for item in proposal.constructs:
        feat_dicts = [f.model_dump(mode="json") for f in item.features]
        if item.mode == "update_revision" and item.target_sequence_id:
            with store.tx(write=True) as db:
                sequences.ensure_active_project(db, project_id)
                cur = sequences.get_revision(db, item.target_sequence_id, None, project_id)
                sequences.check_version(int(item.expected_revision or 0), cur["revision"])
                next_rec = {
                    "sequence": item.sequence,
                    "sha256": sha256(item.sequence),
                    "length": len(item.sequence),
                    "name": item.name,
                    "topology": item.topology,
                    "features": feat_dicts,
                    "source": {
                        **cur["source"],
                        "ai_proposal_title": proposal.title,
                        "ai_proposed_by": proposal.proposed_by,
                    },
                    "warnings": [],
                }
                sequences.add_revision(db, item.target_sequence_id, cur["revision"] + 1, next_rec)
                updated = sequences.get_revision(db, item.target_sequence_id)
            updated_sequences.append(updated)
        else:
            lineage: dict[str, Any] | None = None
            if item.target_sequence_id:
                with store.tx() as db:
                    parent = sequences.get_revision(db, item.target_sequence_id, None, project_id)
                lineage = {
                    "operation": "ai_proposal",
                    "method": PROPOSAL_SCHEMA,
                    "parents": [{
                        "role": "parent_template",
                        "name": parent["name"],
                        "sequence_id": parent["id"],
                        "revision": parent["revision"],
                        "length_bp": parent["length"],
                    }],
                    "primers": [],
                    "parameters": {"title": proposal.title, "proposed_by": proposal.proposed_by},
                }
            saved_seq = constructs.save_construct(
                store,
                project_id,
                item.name,
                item.sequence,
                item.topology,
                feat_dicts,
                description=item.notes or f"Human-approved AI proposal: {proposal.title}",
                lineage=lineage,
            )
            created_sequences.append(saved_seq)

    # 2. Commit proposed primer pairs with locally calculated metrics & validation='untested'
    for pair_item, p_eval in zip(proposal.primer_pairs, preview["primer_pair_previews"]):
        if pair_item.sequence_id:
            with store.tx() as db:
                tpl = sequences.get_revision(db, pair_item.sequence_id, pair_item.revision, project_id)
        else:
            tpl = {"name": pair_item.name, "revision": 1, "sha256": sha256(f"{pair_item.forward}|{pair_item.reverse}")}
        synth_result = {
            "engine": {"name": "openmollab-ai-proposal-review", "polymerase": p_eval["polymerase"]},
            "parameters": {"source": PROPOSAL_SCHEMA, "proposal_title": proposal.title, "proposed_by": proposal.proposed_by},
            "candidates": [{
                "rank": 1,
                "forward": p_eval["forward"],
                "reverse": p_eval["reverse"],
                "delta_tm_c": p_eval["delta_tm_c"],
                "heterodimer_dg_kcal_mol": p_eval["heterodimer_dg_kcal_mol"],
                "notes": pair_item.notes,
            }],
            "evidence": {"execution": "completed", "validation": "untested", "warnings": p_eval["warnings"]},
            "validation": "untested",
        }
        run_id, pair_id = primer_library.save_sync_design_pair(
            store, project_id, tpl, synth_result, pair_item.name, p_eval["tags"]
        )
        saved_primer_pairs.append({
            "saved_pair_id": pair_id,
            "design_run_id": run_id,
            "name": pair_item.name,
            "forward": pair_item.forward,
            "reverse": pair_item.reverse,
            "validation": "untested",
        })

    # 3. Commit proposed mutagenesis plans (with construct lineage + optional primers)
    for mut in proposal.mutagenesis_plans:
        mut_input = cloning.MutagenesisInput(
            project_id=project_id,
            sequence_id=mut.sequence_id,
            revision=mut.revision,
            start=mut.start,
            end=mut.end,
            replacement=mut.replacement,
            strategy=mut.strategy,
            cds_start=mut.cds_start,
            cds_end=mut.cds_end,
            cds_strand=mut.cds_strand,
            save_to_project_id=project_id if mut.save_mutant_construct else None,
            construct_name=mut.name,
        )
        mut_res = cloning.design_mutagenesis(mut_input, store=store)
        if mut_res.get("saved_sequence"):
            created_sequences.append(mut_res["saved_sequence"])
        if mut.save_primers:
            designs = mut_res.get("designs") or {}
            chosen_key = "back_to_back" if "back_to_back" in designs else next(iter(designs), None)
            if chosen_key and isinstance(designs.get(chosen_key), dict):
                chosen = designs[chosen_key]
                f_pr = chosen.get("forward") or {}
                r_pr = chosen.get("reverse") or {}
                if f_pr.get("sequence") and r_pr.get("sequence"):
                    with store.tx() as db:
                        tpl = sequences.get_revision(db, mut.sequence_id, mut.revision, project_id)
                    pair_res = {
                        "engine": {"name": "openmollab-mutagenesis", "strategy": chosen_key},
                        "parameters": {"source": PROPOSAL_SCHEMA, "proposal_title": proposal.title},
                        "candidates": [{"rank": 1, "forward": f_pr, "reverse": r_pr, "notes": mut.notes}],
                        "validation": "untested",
                    }
                    run_id, pair_id = primer_library.save_sync_design_pair(
                        store, project_id, tpl, pair_res, f"{mut.name}_{chosen_key}", ["ai-proposal", "mutagenesis", chosen_key]
                    )
                    saved_primer_pairs.append({
                        "saved_pair_id": pair_id,
                        "design_run_id": run_id,
                        "name": f"{mut.name}_{chosen_key}",
                        "forward": f_pr["sequence"],
                        "reverse": r_pr["sequence"],
                        "validation": "untested",
                    })

    return {
        "schema": PROPOSAL_SCHEMA,
        "status": "applied",
        "project_id": project_id,
        "title": proposal.title,
        "preview_sha256": preview["preview_sha256"],
        "validation": "untested",
        "created_sequences": created_sequences,
        "updated_sequences": updated_sequences,
        "saved_primer_pairs": saved_primer_pairs,
    }


@router.post("/projects/{project_id}/ai-proposals/preview")
def api_preview_proposal(project_id: str, body: DesignProposalInput, request: Request) -> dict[str, Any]:
    return preview_proposal(store_for(request), project_id, body)


@router.post("/projects/{project_id}/ai-proposals/apply", status_code=201)
def api_apply_proposal(project_id: str, body: ApplyDesignProposalInput, request: Request) -> dict[str, Any]:
    return apply_proposal(store_for(request), project_id, body)
