"""Persistent end-to-end Experiment Plans & Multi-Format Protocol Distribution (Layer 3).

Persists composed recipes and automated pipeline protocols into the shared local SQLite
workspace (``experiment_plans``), manages interactive bench To-Do checklists linked to
immutable ``evidence_runs``, and exposes 11 distribution export formats.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field, StringConstraints

from . import __version__, evidence_runs, pipelines, primer_library, sequences
from .bio import StrictModel
from .experiment_plan_composer import (
    ACTION_CATEGORY,
    SUPPORTED_RECIPE_ACTIONS,
    dedupe_linked_sequences,
    dedupe_oligos,
    execute_recipe_action,
    extract_deliverables_from_step,
    preflight_compose_plan,
)
from .experiment_plan_exports import (
    build_default_todo_list,
    ensure_plan_todos,
    normalize_todo_list,
    render_plan_distribution_zip,
    render_plan_html,
    render_plan_markdown,
    render_plan_oligos_csv,
    render_plan_reagents_csv,
    render_plan_todo_csv,
    render_plan_todo_html,
    render_plan_todo_markdown,
    safe_slug,
    todo_summary,
)
from .storage import (
    ApiError,
    Store,
    attachment_response,
    canonical,
    now,
    sha256,
    spreadsheet_cell,
    store_for,
    uid,
)

__all__ = [
    "PLAN_SCHEMA",
    "RECIPE_SCHEMA",
    "SUPPORTED_EXPORT_FORMATS",
    "SUPPORTED_RECIPE_ACTIONS",
    "ExportFormat",
    "PlanCategory",
    "PlanComposeInput",
    "PlanCreateInput",
    "PlanCreator",
    "PlanFromPipelineInput",
    "PlanSourceKind",
    "PlanStepInput",
    "RecipeStepInput",
    "TodoAddInput",
    "TodoItemInput",
    "TodoPhase",
    "TodoToggleInput",
    "add_plan_todo",
    "compose_plan",
    "create_plan",
    "create_plan_from_pipeline",
    "delete_plan",
    "delete_plan_todo",
    "export_plan_bytes",
    "get_plan",
    "list_plans",
    "require_pipeline_save_project",
    "router",
    "save_pipeline_result_as_plan",
    "toggle_plan_todo",
]

router = APIRouter(tags=["Experiment plans"])

# Backwards-compatible hook retained for transaction isolation regression tests.
_execute_recipe_action = execute_recipe_action

PLAN_SCHEMA = "openmollab.experiment-plan/v1"
RECIPE_SCHEMA = "openmollab.experiment-plan-recipe/v1"

PlanCategory = Literal["sequence", "design", "cloning", "wetlab", "plate", "qc", "verification", "note"]
PlanSourceKind = Literal["custom", "pipeline", "composed"]
PlanCreator = Literal["user", "ai_cli", "mcp", "pipeline"]
TodoPhase = Literal["prep", "design", "wetlab", "reaction", "verification", "custom"]
ExportFormat = Literal[
    "html", "markdown", "json", "oligos_csv", "reagents_csv",
    "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip",
]
SUPPORTED_EXPORT_FORMATS: tuple[str, ...] = (
    "html", "markdown", "json", "oligos_csv", "reagents_csv",
    "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip",
)

Label = StringConstraints(min_length=1, max_length=200)
TagStr = StringConstraints(min_length=1, max_length=64)


class PlanStepInput(StrictModel):
    step_id: str | None = Field(default=None, max_length=80)
    title: str = Field(min_length=1, max_length=200)
    category: PlanCategory = "note"
    module: str = Field(default="manual_step", max_length=64)
    status: Literal["ok", "warn", "degraded", "skipped"] = "ok"
    summary: str = Field(default="", max_length=2000)
    instructions: list[str] = Field(default_factory=list, max_length=40)
    metrics: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list, max_length=40)
    data: dict[str, Any] = Field(default_factory=dict)


class TodoItemInput(StrictModel):
    id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=240)
    detail: str = Field(default="", max_length=1000)
    phase: TodoPhase = "wetlab"
    badge: str = Field(default="", max_length=80)
    done: bool = False
    linked_evidence_run_id: str | None = Field(default=None, max_length=128)
    linked_evidence_kind: str = Field(default="", max_length=64)
    linked_evidence_label: str = Field(default="", max_length=200)
    linked_evidence_summary: str = Field(default="", max_length=240)


class TodoToggleInput(StrictModel):
    done: bool | None = None
    linked_evidence_run_id: str | None = Field(default=None, max_length=128)
    clear_evidence_link: bool = False


class TodoAddInput(StrictModel):
    title: str = Field(min_length=1, max_length=240)
    detail: str = Field(default="", max_length=1000)
    phase: TodoPhase = "custom"
    badge: str = Field(default="", max_length=80)


class PlanCreateInput(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(default="", max_length=4000)
    summary: str = Field(default="", max_length=4000)
    source_kind: PlanSourceKind = "custom"
    created_by: PlanCreator = "user"
    tags: list[str] = Field(default_factory=list, max_length=24)
    notes: str = Field(default="", max_length=12000)
    steps: list[PlanStepInput] = Field(default_factory=list, max_length=60)
    oligos: list[dict[str, Any]] = Field(default_factory=list, max_length=200)
    reagent_tables: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    thermocycler_programs: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    plate_layouts: list[dict[str, Any]] = Field(default_factory=list, max_length=10)
    linked_sequences: list[dict[str, Any]] = Field(default_factory=list, max_length=64)
    linked_primer_pairs: list[dict[str, Any]] = Field(default_factory=list, max_length=64)
    qc_checklist: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    todo_list: list[TodoItemInput] = Field(default_factory=list, max_length=80)


class PlanFromPipelineInput(StrictModel):
    pipeline: Literal["gene-to-plasmid", "mutagenesis-to-verify", "qpcr-assay-to-qc"]
    params: dict[str, Any] = Field(default_factory=dict)
    title: str | None = Field(default=None, max_length=200)
    objective: str = Field(default="", max_length=4000)
    created_by: PlanCreator = "pipeline"
    tags: list[str] = Field(default_factory=list, max_length=24)
    notes: str = Field(default="", max_length=12000)


class RecipeStepInput(StrictModel):
    id: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=200)
    action: str = Field(min_length=1, max_length=64)
    params: dict[str, Any] = Field(default_factory=dict)
    instructions: list[str] = Field(default_factory=list, max_length=30)


class PlanComposeInput(StrictModel):
    schema_id: str = Field(default=RECIPE_SCHEMA, alias="schema", max_length=80)
    title: str = Field(min_length=1, max_length=200)
    objective: str = Field(default="", max_length=4000)
    summary: str = Field(default="", max_length=4000)
    created_by: PlanCreator = "ai_cli"
    tags: list[str] = Field(default_factory=list, max_length=24)
    notes: str = Field(default="", max_length=12000)
    qc_checklist: list[dict[str, Any]] = Field(default_factory=list, max_length=40)
    todo_list: list[TodoItemInput] = Field(default_factory=list, max_length=80)
    steps: list[RecipeStepInput] = Field(min_length=1, max_length=40)



def _persist_plan(
    store: Store,
    project_id: str,
    *,
    title: str,
    objective: str,
    summary: str,
    source_kind: PlanSourceKind,
    created_by: PlanCreator,
    tags: list[str],
    notes: str,
    steps: list[dict[str, Any]],
    oligos: list[dict[str, Any]],
    reagent_tables: list[dict[str, Any]],
    thermocycler_programs: list[dict[str, Any]],
    plate_layouts: list[dict[str, Any]],
    linked_sequences: list[dict[str, Any]],
    linked_primer_pairs: list[dict[str, Any]],
    qc_checklist: list[dict[str, Any]],
    warnings: list[str],
    todo_list: list[dict[str, Any]] | list[TodoItemInput] | None = None,
) -> dict[str, Any]:
    with store.tx(write=True) as db:
        proj = sequences.ensure_active_project(db, project_id)
        project_name = str(proj["name"])
        plan_id = uid()
        stamp = now()
        clean_tags = [str(t).strip()[:64] for t in tags if str(t).strip()][:24]
        clean_oligos = dedupe_oligos(oligos)
        clean_seqs = dedupe_linked_sequences(linked_sequences)
        clean_warnings = sorted({str(w) for w in warnings if str(w).strip()})

        if not qc_checklist:
            qc_checklist = [
                {
                    "item": "Verify oligo synthesis & resuspension concentrations",
                    "target": f"{len(clean_oligos)} oligo(s)",
                    "acceptance_criteria": "All stock tubes resuspended to target uM; working dilutions verified.",
                },
                {
                    "item": "Confirm amplicon / construct size by agarose gel",
                    "target": f"{len(clean_seqs)} linked construct(s)",
                    "acceptance_criteria": "Expected band size within ±5-10% with clean NTC control.",
                },
                {
                    "item": "Sequence-verify final clone (Sanger or Whole-Plasmid Nanopore)",
                    "target": "100% coding frame + cloning junctions",
                    "acceptance_criteria": "Zero unintended frameshifts, SNVs, or mixed secondary peaks.",
                },
            ]

        clean_todos = (
            normalize_todo_list(todo_list)
            if todo_list
            else build_default_todo_list(
                steps=steps,
                oligos=clean_oligos,
                reagent_tables=reagent_tables,
                thermocycler_programs=thermocycler_programs,
                plate_layouts=plate_layouts,
                linked_sequences=clean_seqs,
                qc_checklist=qc_checklist,
            )
        )

        plan_payload: dict[str, Any] = {
            "schema": PLAN_SCHEMA,
            "plan_id": plan_id,
            "project_id": project_id,
            "project_name": project_name,
            "title": title,
            "objective": objective,
            "summary": summary or f"{len(steps)} step(s), {len(clean_oligos)} oligo(s), {len(reagent_tables)} reagent table(s).",
            "source_kind": source_kind,
            "created_by": created_by,
            "validation": "untested",
            "software_version": __version__,
            "tags": clean_tags,
            "notes": notes,
            "steps": steps,
            "oligos": clean_oligos,
            "reagent_tables": reagent_tables,
            "thermocycler_programs": thermocycler_programs,
            "plate_layouts": plate_layouts,
            "linked_sequences": clean_seqs,
            "linked_primer_pairs": linked_primer_pairs,
            "qc_checklist": qc_checklist,
            "todo_list": clean_todos,
            "todo_summary": todo_summary(clean_todos),
            "warnings": clean_warnings,
            "created_at": stamp,
            "updated_at": stamp,
        }
        digest = sha256(canonical(plan_payload))
        plan_payload["plan_sha256"] = digest
        raw_json = json.dumps(plan_payload, ensure_ascii=False, separators=(",", ":"))
        db.execute(
            "INSERT INTO experiment_plans(id,project_id,title,objective,summary,source_kind,created_by,"
            "tags_json,plan_json,plan_sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                plan_id,
                project_id,
                title,
                objective,
                plan_payload["summary"],
                source_kind,
                created_by,
                json.dumps(clean_tags, ensure_ascii=False),
                raw_json,
                digest,
                stamp,
                stamp,
            ),
        )
    return plan_payload


def create_plan(store: Store, project_id: str, body: PlanCreateInput) -> dict[str, Any]:
    steps: list[dict[str, Any]] = [
        {
            "index": idx,
            "step_id": s.step_id or f"step_{idx}",
            "title": s.title,
            "category": s.category,
            "module": s.module,
            "status": s.status,
            "summary": s.summary,
            "instructions": list(s.instructions),
            "metrics": dict(s.metrics),
            "warnings": list(s.warnings),
            "data": dict(s.data),
        }
        for idx, s in enumerate(body.steps, 1)
    ]
    all_warnings = [w for s in body.steps for w in s.warnings]
    return _persist_plan(
        store,
        project_id,
        title=body.title,
        objective=body.objective,
        summary=body.summary,
        source_kind=body.source_kind,
        created_by=body.created_by,
        tags=body.tags,
        notes=body.notes,
        steps=steps,
        oligos=list(body.oligos),
        reagent_tables=list(body.reagent_tables),
        thermocycler_programs=list(body.thermocycler_programs),
        plate_layouts=list(body.plate_layouts),
        linked_sequences=list(body.linked_sequences),
        linked_primer_pairs=list(body.linked_primer_pairs),
        qc_checklist=list(body.qc_checklist),
        warnings=all_warnings,
        todo_list=list(body.todo_list) if body.todo_list else None,
    )


def compose_plan(store: Store, project_id: str, body: PlanComposeInput) -> dict[str, Any]:
    """Execute a multi-module declarative recipe deterministically offline and save as an Experiment Plan."""
    preflight_compose_plan(project_id, body)

    ctx: dict[str, Any] = {"project_id": project_id}
    oligos: list[dict[str, Any]] = []
    reagent_tables: list[dict[str, Any]] = []
    thermocycler_programs: list[dict[str, Any]] = []
    plate_layouts: list[dict[str, Any]] = []
    linked_sequences: list[dict[str, Any]] = []
    linked_primer_pairs: list[dict[str, Any]] = []
    built_steps: list[dict[str, Any]] = []
    all_warnings: list[str] = []

    with store.atomic_write() as db:
        sequences.ensure_active_project(db, project_id)
        for idx, step_in in enumerate(body.steps, 1):
            sid = step_in.id or f"step_{idx}"
            step_title = step_in.title or step_in.action.replace("_", " ").title()
            res = _execute_recipe_action(store, project_id, step_in.action, step_in.params, ctx, oligos)
            ctx[sid] = res

            step_summary, step_metrics, step_warnings = extract_deliverables_from_step(
                step_title,
                step_in.action,
                res,
                oligos,
                reagent_tables,
                thermocycler_programs,
                plate_layouts,
                linked_sequences,
                linked_primer_pairs,
            )
            all_warnings.extend(step_warnings)
            # Compact stored data for giant SVG strings (already stored cleanly in plate_layouts)
            stored_data = dict(res)
            if step_in.action == "plate_layout":
                stored_data.pop("plate_svg", None)
            built_steps.append({
                "index": idx,
                "step_id": sid,
                "title": step_title,
                "category": ACTION_CATEGORY.get(step_in.action, "note"),
                "module": step_in.action,
                "status": "warn" if step_warnings else "ok",
                "summary": step_summary,
                "instructions": list(step_in.instructions),
                "metrics": step_metrics,
                "warnings": step_warnings,
                "data": stored_data,
            })

        return _persist_plan(
            store,
            project_id,
            title=body.title,
            objective=body.objective,
            summary=body.summary,
            source_kind="composed",
            created_by=body.created_by,
            tags=body.tags,
            notes=body.notes,
            steps=built_steps,
            oligos=oligos,
            reagent_tables=reagent_tables,
            thermocycler_programs=thermocycler_programs,
            plate_layouts=plate_layouts,
            linked_sequences=linked_sequences,
            linked_primer_pairs=linked_primer_pairs,
            qc_checklist=list(body.qc_checklist),
            warnings=all_warnings,
            todo_list=list(body.todo_list) if body.todo_list else None,
        )


def create_plan_from_pipeline(store: Store, project_id: str, body: PlanFromPipelineInput) -> dict[str, Any]:
    """Run one of the 3 automated molecular biology pipelines and persist its full protocol into the project."""
    params = dict(body.params)
    require_pipeline_save_project(params, project_id)
    params["save_to_project_id"] = project_id

    with store.atomic_write() as db:
        sequences.ensure_active_project(db, project_id)
        result = pipelines.run_pipeline_by_name(body.pipeline, params, store=store)
        return save_pipeline_result_as_plan(
            store,
            project_id,
            result,
            title=body.title,
            objective=body.objective,
            created_by=body.created_by,
            tags=body.tags,
            notes=body.notes,
        )


def require_pipeline_save_project(params: dict[str, Any], project_id: str) -> None:
    """Reject a request that splits the plan and its saved artifacts between projects."""
    if params.get("save_to_project_id") not in (None, project_id):
        raise ApiError(
            422,
            "PIPELINE_PROJECT_MISMATCH",
            "save_to_project_id must match the project receiving the experiment plan.",
        )
    if params.get("stage") == "verify" and params.get("expected_project_id") not in (None, project_id):
        raise ApiError(
            422,
            "PIPELINE_PROJECT_MISMATCH",
            "expected_project_id must match the project receiving the verification plan.",
        )


def _observed_plate_layout_entry(
    plate_layout: dict[str, Any],
    *,
    title: str,
    evidence_run_id: str | None = None,
) -> dict[str, Any] | None:
    wells = plate_layout.get("wells")
    if not isinstance(wells, list) or not wells:
        return None
    pfmt = str(plate_layout.get("plate_format") or "96")
    rows_n = int(plate_layout.get("rows") or (16 if pfmt == "384" else (8 if pfmt == "96" else 0)))
    cols_n = int(plate_layout.get("cols") or (24 if pfmt == "384" else (12 if pfmt == "96" else 0)))
    capacity = rows_n * cols_n if (rows_n and cols_n) else len(wells)

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(["well_id", "row", "col", "sample_id", "assay", "role", "cq", "status", "excluded"])
    for w in wells:
        if not isinstance(w, dict):
            continue
        writer.writerow([
            spreadsheet_cell(str(w.get("well_id") or "")),
            w.get("row", ""),
            w.get("col", ""),
            spreadsheet_cell(str(w.get("sample_id") or "")),
            spreadsheet_cell(str(w.get("assay") or "")),
            spreadsheet_cell(str(w.get("kind") or "sample")),
            "" if w.get("cq") is None else w.get("cq"),
            spreadsheet_cell(str(w.get("status") or "")),
            bool(w.get("excluded", False)),
        ])
    return {
        "title": title,
        "layout_kind": "observed_measurement",
        "plate_format": pfmt,
        "used_well_count": int(plate_layout.get("mapped_well_count") or len(wells)),
        "capacity": capacity,
        "plate_csv": buf.getvalue(),
        "opentrons_csv": "",
        "plate_svg": "",
        "wells_preview": wells[:96],
        **({"linked_evidence_run_id": evidence_run_id} if evidence_run_id else {}),
    }


def save_pipeline_result_as_plan(
    store: Store,
    project_id: str,
    result: dict[str, Any],
    *,
    title: str | None = None,
    objective: str = "",
    created_by: PlanCreator = "pipeline",
    tags: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Convert an already-computed pipeline result into a persistent Experiment Plan."""
    pipe_name = str(result.get("pipeline") or "pipeline")
    summ = result.get("overview") or result.get("summary") or {}
    oligos: list[dict[str, Any]] = []
    reagent_tables: list[dict[str, Any]] = []
    thermocycler_programs: list[dict[str, Any]] = []
    plate_layouts: list[dict[str, Any]] = []
    linked_sequences: list[dict[str, Any]] = []
    linked_primer_pairs: list[dict[str, Any]] = []
    warnings: list[str] = [str(w) for w in (result.get("warnings") or [])]

    for op in result.get("order_primers") or []:
        if isinstance(op, dict) and op.get("sequence"):
            oligos.append({
                "name": str(op.get("name") or ""),
                "sequence": str(op.get("sequence") or ""),
                "role": str(op.get("role") or pipe_name),
                "tm_c": op.get("tm_c"),
                "notes": str(op.get("notes") or ""),
            })

    # Extract wet-lab PCR mixes, assembly mix, oligo prep, planned plates, and saved sequences from pipeline result
    wet = result.get("wetlab") or {}
    if isinstance(wet, dict):
        if isinstance(wet.get("pcr_mix"), dict):
            extract_deliverables_from_step(
                "PCR Master Mix", "pcr_mix", wet["pcr_mix"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        for idx_m, pm_item in enumerate(wet.get("pcr_master_mixes") or [], 1):
            if not isinstance(pm_item, dict):
                continue
            mix_obj = pm_item.get("mix") if isinstance(pm_item.get("mix"), dict) else pm_item
            label = str(pm_item.get("part_name") or pm_item.get("name") or f"Part {idx_m}")
            if isinstance(mix_obj, dict) and mix_obj.get("master_mix_table"):
                extract_deliverables_from_step(
                    f"PCR Master Mix ({label})", "pcr_mix", mix_obj,
                    oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
                )
        if isinstance(wet.get("assembly_mix"), dict):
            extract_deliverables_from_step(
                "Cloning Assembly Mix", "assembly_mix", wet["assembly_mix"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        if isinstance(wet.get("oligo_resuspension"), dict):
            extract_deliverables_from_step(
                "Oligo Resuspension", "oligo_calc", wet["oligo_resuspension"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        if isinstance(wet.get("plate_layout"), dict):
            extract_deliverables_from_step(
                "Planned Reaction Plate", "plate_layout", wet["plate_layout"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
            if plate_layouts:
                plate_layouts[-1]["layout_kind"] = "planned"

    # F09: Preserve observed qPCR measurement plate layout so plate_csv export succeeds
    qc_blk = result.get("qc") or {}
    archived_ev_runs: list[dict[str, Any]] = []
    if isinstance(qc_blk, dict):
        if isinstance(qc_blk.get("archived_evidence_run"), dict):
            archived_ev_runs.append(qc_blk["archived_evidence_run"])
        exp_blk = qc_blk.get("experiment") or {}
        if isinstance(exp_blk, dict) and isinstance(exp_blk.get("plate_layout"), dict):
            obs_plate = _observed_plate_layout_entry(
                exp_blk["plate_layout"],
                title=f"{summ.get('assay_name') or 'qPCR'} Observed Measurement Plate",
                evidence_run_id=(
                    qc_blk["archived_evidence_run"].get("id")
                    if isinstance(qc_blk.get("archived_evidence_run"), dict)
                    else None
                ),
            )
            if obs_plate is not None:
                plate_layouts.append(obs_plate)

    # F13 / F14: Collect verification archived evidence runs (single and combined Sanger + Whole-Plasmid)
    verify_blk = result.get("verify") or {}
    if isinstance(verify_blk, dict):
        if isinstance(verify_blk.get("archived_evidence_runs"), list) and verify_blk["archived_evidence_runs"]:
            for ev_item in verify_blk["archived_evidence_runs"]:
                if isinstance(ev_item, dict) and ev_item.get("id"):
                    archived_ev_runs.append(ev_item)
        elif isinstance(verify_blk.get("archived_evidence_run"), dict) and verify_blk["archived_evidence_run"].get("id"):
            archived_ev_runs.append(verify_blk["archived_evidence_run"])

    # F13 / F14: Collect saved constructs & primer pairs from all pipeline branches
    design_blk = result.get("design") or {}
    if isinstance(design_blk, dict):
        if isinstance(design_blk.get("pcr_mix"), dict):
            extract_deliverables_from_step(
                "PCR Master Mix", "pcr_mix", design_blk["pcr_mix"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        if isinstance(design_blk.get("saved_mutant_sequence"), dict):
            linked_sequences.append({**design_blk["saved_mutant_sequence"], "role": "mutant_construct"})
        if isinstance(design_blk.get("saved_sequence"), dict):
            linked_sequences.append({**design_blk["saved_sequence"], "role": "mutant_construct"})
        mut_sub = design_blk.get("mutagenesis") or {}
        if isinstance(mut_sub, dict) and isinstance(mut_sub.get("saved_sequence"), dict):
            linked_sequences.append({**mut_sub["saved_sequence"], "role": "mutant_construct"})
        if isinstance(design_blk.get("saved_pair"), dict):
            linked_primer_pairs.append(design_blk["saved_pair"])
        if isinstance(design_blk.get("saved_primer_pair"), dict):
            linked_primer_pairs.append(design_blk["saved_primer_pair"])
        if design_blk.get("saved_pair_id") and not any(
            str(p.get("saved_pair_id") or p.get("id") or "") == str(design_blk["saved_pair_id"])
            for p in linked_primer_pairs
        ):
            linked_primer_pairs.append({"saved_pair_id": design_blk["saved_pair_id"], "name": f"{pipe_name}_pair"})
    if isinstance(summ.get("saved_sequence"), dict):
        linked_sequences.append({**summ["saved_sequence"], "role": "expression_plasmid" if pipe_name == "gene-to-plasmid" else "construct"})
    if isinstance(result.get("cloning_assembly"), dict) and isinstance(result["cloning_assembly"].get("saved_sequence"), dict):
        linked_sequences.append({**result["cloning_assembly"]["saved_sequence"], "role": "expression_plasmid"})
    for saved_pairs in (result.get("saved_primer_pairs"), summ.get("saved_primer_pairs")):
        if isinstance(saved_pairs, list):
            linked_primer_pairs.extend(pair for pair in saved_pairs if isinstance(pair, dict))
    if summ.get("saved_sequence_id") and not any(
        str(s.get("sequence_id") or s.get("id") or "") == str(summ["saved_sequence_id"])
        for s in linked_sequences
    ):
        linked_sequences.append({
            "sequence_id": summ["saved_sequence_id"],
            "name": str(summ.get("saved_sequence_name") or summ.get("construct_name") or pipe_name),
            "revision": int(summ.get("saved_sequence_revision") or 1),
            "length_bp": int(
                summ.get("saved_sequence_length_bp") or summ.get("construct_length_bp")
                or summ.get("assembled_length_bp") or summ.get("mutant_length_bp") or 0
            ),
            "topology": str(summ.get("saved_sequence_topology") or summ.get("construct_topology") or "circular"),
            "role": pipe_name,
        })
    if summ.get("saved_pair_id") and not any(
        str(p.get("saved_pair_id") or p.get("id") or "") == str(summ["saved_pair_id"])
        for p in linked_primer_pairs
    ):
        linked_primer_pairs.append({"saved_pair_id": summ["saved_pair_id"], "name": f"{pipe_name}_pair"})

    # Deduplicate linked_primer_pairs by saved_pair_id
    dedup_pairs: list[dict[str, Any]] = []
    seen_pair_ids: set[str] = set()
    for p_obj in linked_primer_pairs:
        pid_key = str(p_obj.get("saved_pair_id") or p_obj.get("id") or "").strip()
        if pid_key and pid_key in seen_pair_ids:
            continue
        if pid_key:
            seen_pair_ids.add(pid_key)
        dedup_pairs.append(p_obj)
    pair_sources = list(archived_ev_runs)
    if isinstance(verify_blk, dict) and isinstance(verify_blk.get("frozen_report"), dict):
        pair_sources.append(verify_blk["frozen_report"])
    unlinked_pair_ids = {
        str(source["saved_pair_id"]) for source in pair_sources if source.get("saved_pair_id")
    } - seen_pair_ids
    if unlinked_pair_ids:
        with store.tx() as db:
            dedup_pairs.extend(
                primer_library.get_saved_pair(db, project_id, pair_id) for pair_id in sorted(unlinked_pair_ids)
            )
    linked_primer_pairs = dedup_pairs

    steps = []
    for idx, st in enumerate(result.get("steps") or [], 1):
        steps.append({
            "index": idx,
            "step_id": str(st.get("id") or f"step_{idx}"),
            "title": str(st.get("title") or f"Step {idx}"),
            "category": "wetlab" if "mix" in str(st.get("id") or "") or "oligo" in str(st.get("id") or "") else (
                "verification" if "verify" in str(st.get("id") or "") or "seq" in str(st.get("id") or "") else (
                    "qc" if "qc" in str(st.get("id") or "") else "design"
                )
            ),
            "module": pipe_name,
            "status": str(st.get("status") or "ok"),
            "summary": str(st.get("summary") or ""),
            "instructions": [],
            "metrics": dict(st.get("metrics") or {}),
            "warnings": list(st.get("warnings") or []),
            "data": {},
        })

    auto_title = title or (
        f"{pipe_name}: {summ.get('construct_name') or summ.get('gene_name') or summ.get('assay_name') or 'Automated Protocol'}"
    )
    saved_plan = _persist_plan(
        store,
        project_id,
        title=auto_title[:200],
        objective=objective or f"End-to-end deterministic {pipe_name} protocol generated by OpenMolLab.",
        summary=str(result.get("summary_text") or f"Pipeline {pipe_name} ({result.get('overall_status', 'ok')}): {len(steps)} steps, {len(oligos)} oligos."),
        source_kind="pipeline",
        created_by=created_by,
        tags=list(tags or [pipe_name]),
        notes=notes,
        steps=steps,
        oligos=oligos,
        reagent_tables=reagent_tables,
        thermocycler_programs=thermocycler_programs,
        plate_layouts=plate_layouts,
        linked_sequences=linked_sequences,
        linked_primer_pairs=linked_primer_pairs,
        qc_checklist=[],
        warnings=warnings,
    )

    # Record each archive separately. An archived result does not complete a generic bench check.
    seen_ev_ids: set[str] = set()
    for ev_item in archived_ev_runs:
        eid = str(ev_item.get("id") or "").strip()
        if not eid or eid in seen_ev_ids:
            continue
        seen_ev_ids.add(eid)
        ev_kind = str(ev_item.get("kind") or "evidence")
        ev_label = str(ev_item.get("label") or ev_item.get("filename") or eid[:10])
        kind_label = _EVIDENCE_KIND_LABELS.get(ev_kind, ev_kind)
        added = add_plan_todo(
            store,
            project_id,
            saved_plan["plan_id"],
            TodoAddInput(
                title=f"Verification evidence archived ({kind_label}: {ev_label})"[:240],
                detail="Automatically attached from pipeline verification evidence archive.",
                phase="verification",
                badge=ev_kind,
            ),
        )
        saved_plan = toggle_plan_todo(
            store,
            project_id,
            saved_plan["plan_id"],
            added["todo_list"][-1]["id"],
            linked_evidence_run_id=eid,
        )
    return saved_plan


def list_plans(store: Store, project_id: str) -> dict[str, Any]:
    with store.tx() as db:
        sequences.ensure_project(db, project_id)
        rows = db.execute(
            "SELECT id, project_id, title, objective, summary, source_kind, created_by, tags_json, "
            "plan_sha256, created_at, updated_at, plan_json "
            "FROM experiment_plans WHERE project_id=? ORDER BY created_at DESC, id DESC",
            (project_id,),
        ).fetchall()
    items_out: list[dict[str, Any]] = []
    for row in rows:
        data = ensure_plan_todos(json.loads(row["plan_json"]))
        items_out.append({
            "plan_id": row["id"],
            "id": row["id"],
            "project_id": row["project_id"],
            "title": row["title"],
            "objective": row["objective"],
            "summary": row["summary"],
            "source_kind": row["source_kind"],
            "created_by": row["created_by"],
            "tags": json.loads(row["tags_json"]),
            "step_count": len(data.get("steps") or []),
            "oligo_count": len(data.get("oligos") or []),
            "reagent_table_count": len(data.get("reagent_tables") or []),
            "plate_count": len(data.get("plate_layouts") or []),
            "linked_sequence_count": len(data.get("linked_sequences") or []),
            "todo_summary": data["todo_summary"],
            "validation": "untested",
            "plan_sha256": row["plan_sha256"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
    return {"schema": PLAN_SCHEMA, "project_id": project_id, "count": len(items_out), "items": items_out}


def get_plan(store: Store, project_id: str, plan_id: str) -> dict[str, Any]:
    with store.tx() as db:
        sequences.ensure_project(db, project_id)
        row = db.execute(
            "SELECT plan_json FROM experiment_plans WHERE id=? AND project_id=?",
            (plan_id, project_id),
        ).fetchone()
    if row is None:
        raise ApiError(404, "PLAN_NOT_FOUND", f"Experiment plan '{plan_id}' not found in project '{project_id}'.")
    return ensure_plan_todos(dict(json.loads(row["plan_json"])))


_EVIDENCE_KIND_LABELS: dict[str, str] = {
    "sanger": "Sanger",
    "sanger_assembly": "Sanger Assembly",
    "whole_plasmid": "Whole Plasmid",
    "qpcr": "qPCR",
}


def _save_updated_plan_todos(store: Store, project_id: str, plan_id: str, mutator) -> dict[str, Any]:
    with store.tx(write=True) as db:
        sequences.ensure_active_project(db, project_id)
        row = db.execute(
            "SELECT plan_json FROM experiment_plans WHERE id=? AND project_id=?",
            (plan_id, project_id),
        ).fetchone()
        if row is None:
            raise ApiError(404, "PLAN_NOT_FOUND", f"Experiment plan '{plan_id}' not found in project '{project_id}'.")
        plan = ensure_plan_todos(dict(json.loads(row["plan_json"])))
        todos: list[dict[str, Any]] = list(plan["todo_list"])
        mutator(todos, db)
        stamp = now()
        plan["todo_list"] = todos
        plan["todo_summary"] = todo_summary(todos)
        plan["updated_at"] = stamp
        plan.pop("plan_sha256", None)
        plan["plan_sha256"] = sha256(canonical(plan))
        raw_json = json.dumps(plan, ensure_ascii=False, separators=(",", ":"))
        db.execute(
            "UPDATE experiment_plans SET plan_json=?, plan_sha256=?, updated_at=? WHERE id=? AND project_id=?",
            (raw_json, plan["plan_sha256"], stamp, plan_id, project_id),
        )
    return plan


def toggle_plan_todo(
    store: Store,
    project_id: str,
    plan_id: str,
    todo_id: str,
    done: bool | None = None,
    *,
    linked_evidence_run_id: str | None = None,
    clear_evidence_link: bool = False,
) -> dict[str, Any]:
    def _mutate(todos: list[dict[str, Any]], db) -> None:
        for item in todos:
            if item.get("id") == todo_id:
                if clear_evidence_link:
                    item["linked_evidence_run_id"] = None
                    item["linked_evidence_kind"] = ""
                    item["linked_evidence_label"] = ""
                    item["linked_evidence_summary"] = ""
                elif linked_evidence_run_id:
                    ev = evidence_runs.require_evidence(db, project_id, linked_evidence_run_id)
                    ev_kind = str(ev.get("kind") or "")
                    ev_label = str(ev.get("label") or ev.get("filename") or ev["id"][:10]).strip()[:200]
                    kind_disp = _EVIDENCE_KIND_LABELS.get(ev_kind, ev_kind or "Evidence")
                    item["linked_evidence_run_id"] = ev["id"]
                    item["linked_evidence_kind"] = ev_kind
                    item["linked_evidence_label"] = ev_label
                    item["linked_evidence_summary"] = f"{kind_disp} · {ev_label}"[:240]
                    if done is None:
                        item["done"] = True
                        item["completed_at"] = now()
                if done is not None:
                    item["done"] = bool(done)
                    item["completed_at"] = now() if done else None
                return
        raise ApiError(404, "TODO_NOT_FOUND", f"To-do item '{todo_id}' not found in plan '{plan_id}'.")

    return _save_updated_plan_todos(store, project_id, plan_id, _mutate)


def add_plan_todo(store: Store, project_id: str, plan_id: str, body: TodoAddInput) -> dict[str, Any]:
    def _mutate(todos: list[dict[str, Any]], _db) -> None:
        if not body.title.strip():
            raise ApiError(422, "INVALID_TODO_TITLE", "A checklist item needs a nonblank title.")
        if len(todos) >= 120:
            raise ApiError(422, "TODO_LIMIT_REACHED", "Maximum 120 to-do items per experiment plan.")
        todos.append({
            "id": f"todo_{uid()[:8]}",
            "title": body.title.strip()[:240],
            "detail": body.detail.strip()[:1000],
            "phase": body.phase,
            "badge": body.badge.strip()[:80],
            "done": False,
            "completed_at": None,
            "linked_evidence_run_id": None,
            "linked_evidence_kind": "",
            "linked_evidence_label": "",
            "linked_evidence_summary": "",
        })

    return _save_updated_plan_todos(store, project_id, plan_id, _mutate)


def delete_plan_todo(store: Store, project_id: str, plan_id: str, todo_id: str) -> dict[str, Any]:
    def _mutate(todos: list[dict[str, Any]], _db) -> None:
        for idx, item in enumerate(todos):
            if item.get("id") == todo_id:
                todos.pop(idx)
                return
        raise ApiError(404, "TODO_NOT_FOUND", f"To-do item '{todo_id}' not found in plan '{plan_id}'.")

    return _save_updated_plan_todos(store, project_id, plan_id, _mutate)


def delete_plan(store: Store, project_id: str, plan_id: str) -> dict[str, Any]:
    with store.tx(write=True) as db:
        sequences.ensure_active_project(db, project_id)
        cur = db.execute("DELETE FROM experiment_plans WHERE id=? AND project_id=?", (plan_id, project_id))
        if cur.rowcount == 0:
            raise ApiError(404, "PLAN_NOT_FOUND", f"Experiment plan '{plan_id}' not found in project '{project_id}'.")
    return {"deleted": True, "plan_id": plan_id, "project_id": project_id}


def export_plan_bytes(
    store: Store,
    project_id: str,
    plan_id: str,
    fmt: ExportFormat,
) -> tuple[bytes, str, str]:
    """Return ``(payload_bytes, media_type, suggested_filename)`` for any supported plan export format."""
    plan = get_plan(store, project_id, plan_id)
    slug = safe_slug(str(plan.get("title") or plan_id), "experiment-plan")
    if fmt == "html":
        return render_plan_html(plan).encode("utf-8"), "text/html; charset=utf-8", f"{slug}.html"
    if fmt == "markdown":
        return render_plan_markdown(plan).encode("utf-8"), "text/markdown; charset=utf-8", f"{slug}.md"
    if fmt == "json":
        return (json.dumps(plan, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), "application/json", f"{slug}.json"
    if fmt == "oligos_csv":
        return render_plan_oligos_csv(plan).encode("utf-8"), "text/csv; charset=utf-8", f"{slug}-oligos.csv"
    if fmt == "reagents_csv":
        return render_plan_reagents_csv(plan).encode("utf-8"), "text/csv; charset=utf-8", f"{slug}-reagents.csv"
    if fmt == "plate_csv":
        plates = plan.get("plate_layouts") or []
        if not plates or not plates[0].get("plate_csv"):
            raise ApiError(404, "PLATE_NOT_IN_PLAN", "This experiment plan does not include a plate layout.")
        return str(plates[0]["plate_csv"]).encode("utf-8"), "text/csv; charset=utf-8", f"{slug}-plate.csv"
    if fmt == "opentrons_csv":
        plates = plan.get("plate_layouts") or []
        if not plates or not plates[0].get("opentrons_csv"):
            raise ApiError(404, "PLATE_NOT_IN_PLAN", "This experiment plan does not include an Opentrons worklist.")
        return str(plates[0]["opentrons_csv"]).encode("utf-8"), "text/csv; charset=utf-8", f"{slug}-opentrons.csv"
    if fmt == "todo_html":
        return render_plan_todo_html(plan).encode("utf-8"), "text/html; charset=utf-8", f"{slug}-todo.html"
    if fmt == "todo_markdown":
        return render_plan_todo_markdown(plan).encode("utf-8"), "text/markdown; charset=utf-8", f"{slug}-todo.md"
    if fmt == "todo_csv":
        return render_plan_todo_csv(plan).encode("utf-8"), "text/csv; charset=utf-8", f"{slug}-todo.csv"
    if fmt == "zip":
        return render_plan_distribution_zip(store, project_id, plan), "application/zip", f"{slug}-protocol-pack.zip"
    raise ApiError(422, "UNSUPPORTED_EXPORT_FORMAT", f"Unsupported plan export format '{fmt}'.")


# ===========================================================================
# FastAPI Routes
# ===========================================================================


@router.get("/projects/{project_id}/plans")
def api_list_plans(project_id: str, request: Request) -> dict[str, Any]:
    """List persistent experiment plans saved in a project."""
    return list_plans(store_for(request), project_id)


@router.post("/projects/{project_id}/plans")
def api_create_plan(project_id: str, body: PlanCreateInput, request: Request) -> dict[str, Any]:
    """Save a structured experiment plan into an active project."""
    return create_plan(store_for(request), project_id, body)


@router.post("/projects/{project_id}/plans/from-pipeline")
def api_create_plan_from_pipeline(project_id: str, body: PlanFromPipelineInput, request: Request) -> dict[str, Any]:
    """Run an end-to-end automated pipeline and persist the full protocol into the project."""
    return create_plan_from_pipeline(store_for(request), project_id, body)


@router.post("/projects/{project_id}/plans/compose")
def api_compose_plan(project_id: str, body: PlanComposeInput, request: Request) -> dict[str, Any]:
    """Execute a multi-module declarative recipe offline and persist the complete protocol into the project."""
    return compose_plan(store_for(request), project_id, body)


@router.get("/projects/{project_id}/plans/{plan_id}")
def api_get_plan(project_id: str, plan_id: str, request: Request) -> dict[str, Any]:
    """Fetch a complete persistent experiment plan JSON by ID."""
    return get_plan(store_for(request), project_id, plan_id)


@router.delete("/projects/{project_id}/plans/{plan_id}")
def api_delete_plan(project_id: str, plan_id: str, request: Request) -> dict[str, Any]:
    """Delete an experiment plan from an active project."""
    return delete_plan(store_for(request), project_id, plan_id)


@router.patch("/projects/{project_id}/plans/{plan_id}/todos/{todo_id}")
def api_toggle_plan_todo(
    project_id: str,
    plan_id: str,
    todo_id: str,
    body: TodoToggleInput,
    request: Request,
) -> dict[str, Any]:
    """Toggle completion status and/or link archived measurement evidence on a plan to-do item."""
    return toggle_plan_todo(
        store_for(request),
        project_id,
        plan_id,
        todo_id,
        body.done,
        linked_evidence_run_id=body.linked_evidence_run_id,
        clear_evidence_link=body.clear_evidence_link,
    )


@router.post("/projects/{project_id}/plans/{plan_id}/todos")
def api_add_plan_todo(
    project_id: str,
    plan_id: str,
    body: TodoAddInput,
    request: Request,
) -> dict[str, Any]:
    """Add a custom to-do item to an experiment plan and persist to SQLite."""
    return add_plan_todo(store_for(request), project_id, plan_id, body)


@router.delete("/projects/{project_id}/plans/{plan_id}/todos/{todo_id}")
def api_delete_plan_todo(
    project_id: str,
    plan_id: str,
    todo_id: str,
    request: Request,
) -> dict[str, Any]:
    """Delete a to-do item from an experiment plan."""
    return delete_plan_todo(store_for(request), project_id, plan_id, todo_id)


@router.get("/projects/{project_id}/plans/{plan_id}/export")
def api_export_plan(
    project_id: str,
    plan_id: str,
    request: Request,
    format: Annotated[ExportFormat, Query()] = "html",
) -> Response:
    """Export an experiment plan as printable HTML, Markdown, JSON, CSVs, or an all-in-one ZIP distribution pack."""
    payload, media_type, filename = export_plan_bytes(store_for(request), project_id, plan_id, format)
    return attachment_response(payload, media_type, filename, sha256(payload))
