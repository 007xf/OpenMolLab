"""Persistent end-to-end Experiment Plans & Multi-Format Protocol Distribution (Layer 3).

Bridges CLI / MCP AI agents and the native macOS desktop app through the shared local
SQLite workspace (``experiment_plans``, schema v9):
- AI agents or users compose complete wet-lab + bioinformatics protocols using OpenMolLab's
  deterministic offline engines (cloning, primer design, CRISPR, codon optimization, PCR mix,
  assembly mix, oligo resuspension, 96/384 plate layout, buffers, dilutions, verification),
  or persist any standardized automated pipeline into a project.
- Opening OpenMolLab.app immediately shows the saved protocol under the project with
  step-by-step instructions, reagent tables, oligo order lists, thermocycler programs, and
  one-click distribution exports: printable HTML, Markdown, canonical JSON, oligo CSV,
  reagent CSV, plate/Opentrons CSV, and an all-in-one SHA-256-verified ZIP bundle.
"""
from __future__ import annotations

import csv
import io
import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field, StringConstraints, ValidationError

from . import (
    __version__,
    cloning,
    codon_opt,
    constructs,
    crispr,
    engines,
    epigenetics,
    evidence_runs,
    formats,
    gel_sizing,
    isoform_pcr,
    isothermal,
    msa,
    orfs_restriction,
    pipelines,
    presets,
    primer_library,
    primer_workflows,
    rna_regulation,
    sequences,
    thermo,
    wetlab,
)
from . import annotations as annotations_mod
from .bio import StrictModel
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
from .sequence_models import ImportInput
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
from .worker import run_engine

router = APIRouter(tags=["Experiment plans"])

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

SUPPORTED_RECIPE_ACTIONS: tuple[str, ...] = (
    "preset_vector",
    "import_sequence",
    "auto_annotate",
    "orfs",
    "protein_props",
    "restriction",
    "codon_optimize",
    "synthesis_check",
    "gibson",
    "golden_gate",
    "restriction_cloning",
    "mutagenesis",
    "crispr",
    "design_primers",
    "thermo",
    "pcr",
    "primer_walking",
    "nested_pcr",
    "snp_genotyping",
    "universal_primers",
    "isoform_rt_pcr",
    "cpg_islands",
    "bisulfite_primers",
    "lamp_primers",
    "rpa_primers",
    "rna_initiation",
    "ivt_mrna_qc",
    "sirna_design",
    "msa",
    "pcr_mix",
    "assembly_mix",
    "oligo_calc",
    "plate_layout",
    "bench_solution",
    "bench_nanodrop",
    "bench_culture",
    "bench_centrifuge",
    "bench_buffer",
    "gel_size",
    "save_primer_pair",
    "manual_step",
)

_ACTION_CATEGORY: dict[str, PlanCategory] = {
    "preset_vector": "sequence",
    "import_sequence": "sequence",
    "auto_annotate": "sequence",
    "orfs": "sequence",
    "protein_props": "sequence",
    "restriction": "sequence",
    "codon_optimize": "design",
    "synthesis_check": "qc",
    "gibson": "cloning",
    "golden_gate": "cloning",
    "restriction_cloning": "cloning",
    "mutagenesis": "cloning",
    "crispr": "design",
    "design_primers": "design",
    "thermo": "qc",
    "pcr": "qc",
    "primer_walking": "verification",
    "nested_pcr": "design",
    "snp_genotyping": "design",
    "universal_primers": "verification",
    "isoform_rt_pcr": "design",
    "cpg_islands": "design",
    "bisulfite_primers": "design",
    "lamp_primers": "design",
    "rpa_primers": "design",
    "rna_initiation": "qc",
    "ivt_mrna_qc": "qc",
    "sirna_design": "design",
    "msa": "design",
    "pcr_mix": "wetlab",
    "assembly_mix": "wetlab",
    "oligo_calc": "wetlab",
    "plate_layout": "plate",
    "bench_solution": "wetlab",
    "bench_nanodrop": "qc",
    "bench_culture": "wetlab",
    "bench_centrifuge": "wetlab",
    "bench_buffer": "wetlab",
    "gel_size": "qc",
    "save_primer_pair": "design",
    "manual_step": "note",
}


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


def _dedupe_oligos(oligos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    out: list[dict[str, Any]] = []
    for item in oligos:
        seq = str(item.get("sequence") or item.get("order_sequence") or "").strip().upper()
        if not seq:
            continue
        name = str(item.get("name") or f"Oligo_{len(out) + 1}").strip()
        key = (name, seq)
        if key in by_key:
            existing = by_key[key]
            for fld in ("tm_c", "yield_nmol", "resuspension_buffer_ul", "working_dilution"):
                if item.get(fld) is not None and existing.get(fld) is None:
                    existing[fld] = item[fld]
            if item.get("notes") and str(item["notes"]) not in str(existing.get("notes") or ""):
                existing["notes"] = (f"{existing['notes']}; {item['notes']}" if existing.get("notes") else str(item["notes"]))
            continue
        entry = dict(item)
        entry["name"] = name
        entry["sequence"] = seq
        entry.setdefault("length_bp", len(seq))
        by_key[key] = entry
        out.append(entry)
    return out


def _dedupe_linked_sequences(seqs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in seqs:
        sid = str(row.get("sequence_id") or row.get("id") or "").strip()
        if not sid or sid in seen:
            continue
        seen.add(sid)
        out.append({
            "sequence_id": sid,
            "name": str(row.get("name") or sid),
            "revision": int(row.get("revision") or 1),
            "length_bp": int(row.get("length_bp") or row.get("length") or 0),
            "topology": str(row.get("topology") or "linear"),
            "role": str(row.get("role") or "construct"),
        })
    return out


def _resolve_ref_path(expr: str, ctx: dict[str, Any]) -> Any:
    """Resolve dot/index reference such as 'opt.saved_sequence.id' or 'asm.primers.0.sequence'."""
    parts = [p for p in expr.split(".") if p != ""]
    if not parts or parts[0] not in ctx:
        raise ApiError(422, "PLAN_REF_NOT_FOUND", f"Cannot resolve step reference '$ref': {expr!r}")
    cur: Any = ctx[parts[0]]
    for part in parts[1:]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and 0 <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            raise ApiError(422, "PLAN_REF_NOT_FOUND", f"Cannot resolve segment {part!r} in '$ref': {expr!r}")
    return cur


def _resolve_params(value: Any, ctx: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if set(value.keys()) == {"$ref"} and isinstance(value["$ref"], str):
            return _resolve_ref_path(value["$ref"], ctx)
        return {k: _resolve_params(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_params(item, ctx) for item in value]
    return value


def _extract_deliverables_from_step(
    title: str,
    action: str,
    res: dict[str, Any],
    oligos: list[dict[str, Any]],
    reagent_tables: list[dict[str, Any]],
    thermocycler_programs: list[dict[str, Any]],
    plate_layouts: list[dict[str, Any]],
    linked_sequences: list[dict[str, Any]],
    linked_primer_pairs: list[dict[str, Any]],
) -> tuple[str, dict[str, Any], list[str]]:
    """Extract bench deliverables, concise human summary, key metrics, and warnings from any engine result."""
    warnings: list[str] = [str(w) for w in (res.get("warnings") or []) if isinstance(w, str)]
    metrics: dict[str, Any] = {}
    summary = ""

    # Collect saved sequences wherever present
    for key, role in (
        ("record", "imported_vector"),
        ("saved_sequence", action),
        ("saved_construct", action),
    ):
        obj = res.get(key)
        if isinstance(obj, dict) and (obj.get("id") or obj.get("sequence_id")):
            linked_sequences.append({
                "sequence_id": obj.get("id") or obj.get("sequence_id"),
                "name": obj.get("name") or title,
                "revision": obj.get("revision") or 1,
                "length_bp": obj.get("length") or obj.get("length_bp") or len(str(obj.get("sequence") or "")),
                "topology": obj.get("topology") or "linear",
                "role": role,
            })
    if isinstance(res.get("records"), list):
        for rec in res["records"]:
            if isinstance(rec, dict) and rec.get("id"):
                linked_sequences.append({
                    "sequence_id": rec["id"],
                    "name": rec.get("name") or title,
                    "revision": rec.get("revision") or 1,
                    "length_bp": rec.get("length") or len(str(rec.get("sequence") or "")),
                    "topology": rec.get("topology") or "linear",
                    "role": "imported_sequence",
                })

    # Action-specific summaries & structured bench extractions
    if action == "preset_vector":
        rec = res.get("record") or {}
        summary = f"Imported classic vector {rec.get('name', '')} ({rec.get('length', 0)} bp, {rec.get('topology', 'circular')})."
        metrics = {"sequence_id": rec.get("id"), "length_bp": rec.get("length", 0), "topology": rec.get("topology")}
    elif action == "import_sequence":
        recs = res.get("records") or []
        names = ", ".join(str(r.get("name") or "") for r in recs[:4])
        summary = f"Imported {len(recs)} sequence record(s): {names}."
        metrics = {"record_count": len(recs)}
    elif action == "auto_annotate":
        summary = (
            f"Auto-annotated {res.get('match_count', 0)} matched plasmid element(s); "
            f"added {res.get('added_feature_count', 0)} new annotation(s)."
        )
        metrics = {"match_count": res.get("match_count", 0), "added_feature_count": res.get("added_feature_count", 0)}
    elif action == "codon_optimize":
        dna = str(res.get("dna_sequence") or "")
        after = (res.get("before_after") or {}).get("after") or {}
        summary = (
            f"Optimized {len(dna)} bp CDS for {res.get('host', 'host')} "
            f"(CAI {after.get('cai', res.get('cai', '?'))}, GC {after.get('gc_percent', res.get('gc_percent', '?'))}%, "
            f"translation verified={res.get('translation_verified')})."
        )
        metrics = {
            "length_bp": len(dna),
            "host": res.get("host"),
            "cai": after.get("cai", res.get("cai")),
            "gc_percent": after.get("gc_percent", res.get("gc_percent")),
            "constraints_satisfied": res.get("constraints_satisfied"),
        }
    elif action == "synthesis_check":
        summary = f"Gene synthesis complexity: {res.get('synthesizability', 'unknown')} ({len(res.get('issues') or [])} issue(s))."
        metrics = {"synthesizability": res.get("synthesizability"), "issue_count": len(res.get("issues") or [])}
    elif action in {"gibson", "golden_gate", "restriction_cloning"}:
        asm_len = (
            res.get("construct_length_bp")
            or res.get("assembled_length_bp")
            or len(str(res.get("construct_sequence") or res.get("assembled_sequence") or ""))
        )
        added_here = 0
        # Gibson and Golden Gate return per-part primer pairs under res["parts"] (or legacy res["primers"] list).
        raw_parts = res.get("parts")
        raw_primers = res.get("primers")
        part_items: list[Any] = raw_parts if isinstance(raw_parts, list) else (raw_primers if isinstance(raw_primers, list) else [])
        for idx, p in enumerate(part_items, 1):
            if not isinstance(p, dict):
                continue
            if isinstance(p.get("forward"), dict):
                fwd: dict[str, Any] = p["forward"]
                rev_raw = p.get("reverse")
                rev: dict[str, Any] = rev_raw if isinstance(rev_raw, dict) else {}
                part_name = str(p.get("name") or p.get("part_name") or f"Part{idx}")
                if fwd.get("sequence") or fwd.get("full_primer"):
                    oligos.append({
                        "name": f"{part_name}_F",
                        "sequence": fwd.get("full_primer") or fwd.get("sequence"),
                        "role": f"{action}_forward",
                        "tm_c": fwd.get("annealing_tm_c") or fwd.get("anneal_tm_c") or fwd.get("tm_c"),
                        "notes": f"Part {part_name} forward",
                    })
                    added_here += 1
                if rev.get("sequence") or rev.get("full_primer"):
                    oligos.append({
                        "name": f"{part_name}_R",
                        "sequence": rev.get("full_primer") or rev.get("sequence"),
                        "role": f"{action}_reverse",
                        "tm_c": rev.get("annealing_tm_c") or rev.get("anneal_tm_c") or rev.get("tm_c"),
                        "notes": f"Part {part_name} reverse",
                    })
                    added_here += 1
            elif p.get("sequence"):
                oligos.append({
                    "name": str(p.get("name") or f"{action}_oligo_{idx}"),
                    "sequence": p["sequence"],
                    "role": action,
                    "tm_c": p.get("annealing_tm_c") or p.get("tm_c") or p.get("anneal_tm_c"),
                })
                added_here += 1
        # restriction_cloning returns primers dict {"forward": {...}, "reverse": {...}} (or insert_primers)
        ins_p = res.get("primers") if isinstance(res.get("primers"), dict) else res.get("insert_primers")
        if isinstance(ins_p, dict):
            for side in ("forward", "reverse"):
                po = ins_p.get(side)
                if isinstance(po, dict) and po.get("sequence"):
                    oligos.append({
                        "name": f"Insert_{side[0].upper()}",
                        "sequence": po["sequence"],
                        "role": f"restriction_{side}",
                        "tm_c": po.get("annealing_tm_c") or po.get("anneal_tm_c") or po.get("tm_c"),
                    })
                    added_here += 1
        summary = f"{action.replace('_', ' ').title()} assembly designed: {asm_len} bp construct ({added_here} primer(s))."
        metrics = {"assembled_length_bp": asm_len, "topology": "circular" if res.get("circular", True) else "linear"}
    elif action == "mutagenesis":
        raw_designs = res.get("designs")
        designs_map: dict[str, Any] = raw_designs if isinstance(raw_designs, dict) else res
        for strat_key in ("back_to_back", "overlapping"):
            block = designs_map.get(strat_key)
            if isinstance(block, dict):
                for side in ("forward", "reverse"):
                    po = block.get(side)
                    if isinstance(po, dict) and po.get("sequence"):
                        oligos.append({
                            "name": f"Mut_{strat_key}_{side[0].upper()}",
                            "sequence": po["sequence"],
                            "role": f"mutagenesis_{strat_key}",
                            "tm_c": po.get("tm_c"),
                        })
        summary = f"Site-directed mutagenesis designed (mutant length {res.get('mutant_length_bp', 0)} bp)."
        metrics = {"mutant_length_bp": res.get("mutant_length_bp", 0)}
    elif action == "design_primers":
        cands = res.get("candidates") or []
        if cands and isinstance(cands[0], dict):
            top = cands[0]
            fwd = top.get("forward") or {}
            rev = top.get("reverse") or {}
            if fwd.get("sequence"):
                oligos.append({
                    "name": f"{safe_slug(title, 'PCR')}_F",
                    "sequence": fwd.get("order_sequence") or fwd.get("sequence"),
                    "role": "pcr_forward",
                    "tm_c": fwd.get("tm_c"),
                })
            if rev.get("sequence"):
                oligos.append({
                    "name": f"{safe_slug(title, 'PCR')}_R",
                    "sequence": rev.get("order_sequence") or rev.get("sequence"),
                    "role": "pcr_reverse",
                    "tm_c": rev.get("tm_c"),
                })
            probe = top.get("probe")
            if isinstance(probe, dict) and probe.get("sequence"):
                oligos.append({
                    "name": f"{safe_slug(title, 'PCR')}_Probe",
                    "sequence": probe["sequence"],
                    "role": "internal_probe",
                    "tm_c": probe.get("tm_c"),
                })
            metrics = {"candidate_count": len(cands), "top_product_bp": top.get("product_length")}
        summary = f"Designed {len(cands)} Primer3 candidate pair(s)."
    elif action == "crispr":
        guides = res.get("candidates") or res.get("guides") or []
        for g in guides[:3]:
            co = g.get("cloning_oligos") or {}
            rank = g.get("rank", 1)
            if co.get("top_oligo_5to3"):
                oligos.append({
                    "name": f"gRNA{rank}_Top",
                    "sequence": co["top_oligo_5to3"],
                    "role": "crispr_top_oligo",
                    "notes": f"Spacer {g.get('spacer', '')} score {g.get('on_target_score', '')}",
                })
            if co.get("bottom_oligo_5to3"):
                oligos.append({
                    "name": f"gRNA{rank}_Bot",
                    "sequence": co["bottom_oligo_5to3"],
                    "role": "crispr_bottom_oligo",
                })
        summary = f"Designed {len(guides)} {res.get('nuclease', 'SpCas9')} gRNA guide(s); added top cloning oligo pairs."
        metrics = {"returned_guides": len(guides), "nuclease": res.get("nuclease")}
    elif action in {"primer_walking", "universal_primers"}:
        plist = res.get("primers") or res.get("usable_primers") or res.get("matches") or []
        for idx, p in enumerate(plist, 1):
            if isinstance(p, dict) and p.get("sequence"):
                if action == "universal_primers" and not p.get("usable", True):
                    continue
                oligos.append({
                    "name": str(p.get("name") or f"SeqWalk_{idx}"),
                    "sequence": p["sequence"],
                    "role": "sequencing_verification",
                    "tm_c": p.get("tm_c"),
                    "notes": f"pos {p.get('start', '?')} strand {p.get('strand', '+')}",
                })
        summary = f"Prepared {len(plist)} sequencing verification primer(s)."
        metrics = {"primer_count": len(plist)}
    elif action == "pcr_mix":
        mm = res.get("master_mix_table") or []
        rows = [
            {
                "component": str(r.get("component") or ""),
                "amount": f"{r.get('per_rxn_ul', 0):.2f} uL/rxn | {r.get('master_mix_ul', 0):.2f} uL total",
                "unit": "uL",
                "final_conc": str(r.get("final_conc") or ""),
                "notes": f"x{res.get('master_mix_multiplier', 1)} rxns",
            }
            for r in mm
            if isinstance(r, dict)
        ]
        reagent_tables.append({
            "title": f"{title} — PCR Master Mix ({res.get('polymerase', 'PCR')})",
            "category": "pcr_mix",
            "notes": (
                f"Ta={res.get('recommended_anneal_tm_c')} °C, Ext={res.get('extension_time_s')} s, "
                f"Aliquot {res.get('aliquot_master_mix_per_tube_ul')} uL/tube"
            ),
            "rows": rows,
        })
        proto = res.get("protocol") or []
        if proto:
            thermocycler_programs.append({
                "title": f"{title} — Thermocycler ({res.get('polymerase', 'PCR')})",
                "polymerase": str(res.get("polymerase") or ""),
                "volume_ul": res.get("reaction_volume_ul", 25.0),
                "steps": proto,
            })
        summary = (
            f"PCR Master Mix ({res.get('polymerase')}): Ta {res.get('recommended_anneal_tm_c')} °C, "
            f"extension {res.get('extension_time_s')} s, aliquot {res.get('aliquot_master_mix_per_tube_ul')} uL/tube."
        )
        metrics = {
            "polymerase": res.get("polymerase"),
            "recommended_anneal_tm_c": res.get("recommended_anneal_tm_c"),
            "extension_time_s": res.get("extension_time_s"),
            "aliquot_ul": res.get("aliquot_master_mix_per_tube_ul"),
        }
    elif action == "assembly_mix":
        rows = []
        for comp in res.get("dna_components") or []:
            rows.append({
                "component": f"[{comp.get('role', 'DNA').upper()}] {comp.get('name', '')} ({comp.get('length_bp', 0)} bp)",
                "amount": f"{comp.get('volume_ul', 0):.2f} uL ({comp.get('required_ng', 0):.1f} ng / {comp.get('amount_pmol', 0):.3f} pmol)",
                "unit": "uL",
                "final_conc": f"ratio {comp.get('molar_ratio', 1)}",
                "notes": str(comp.get("pipette_note") or ""),
            })
        for reag in res.get("reagents") or []:
            rows.append({
                "component": str(reag.get("component") or ""),
                "amount": f"{reag.get('volume_ul', 0):.2f} uL",
                "unit": "uL",
                "final_conc": "",
                "notes": "",
            })
        reagent_tables.append({
            "title": f"{title} — Assembly Mix ({res.get('method', 'assembly')})",
            "category": "assembly_mix",
            "notes": str(res.get("incubation_protocol") or ""),
            "rows": rows,
        })
        summary = (
            f"{res.get('method', 'Assembly')} mix: {res.get('total_dna_pmol', 0):.3f} pmol total DNA, "
            f"water {res.get('water_volume_ul', 0):.2f} uL; {res.get('incubation_protocol', '')}"
        )
        metrics = {
            "total_dna_pmol": res.get("total_dna_pmol"),
            "water_volume_ul": res.get("water_volume_ul"),
            "volume_feasible": res.get("volume_feasible"),
        }
    elif action == "oligo_calc":
        calc_oligos = res.get("oligos") or []
        for o in calc_oligos:
            if not isinstance(o, dict):
                continue
            wd = o.get("working_dilution") or {}
            oligos.append({
                "name": str(o.get("name") or ""),
                "sequence": str(o.get("sequence") or ""),
                "length_bp": o.get("length_bp"),
                "role": "resuspended_oligo",
                "yield_nmol": o.get("yield_nmol"),
                "resuspension_buffer_ul": o.get("resuspension_buffer_ul"),
                "working_dilution": wd,
                "notes": f"Add {o.get('resuspension_buffer_ul', 0):.1f} uL TE -> {res.get('target_stock_um', 100)} uM stock",
            })
        summary = f"Calculated TE resuspension & working dilutions for {len(calc_oligos)} oligo(s) ({res.get('target_stock_um', 100)} uM stock)."
        metrics = {"oligo_count": len(calc_oligos), "target_stock_um": res.get("target_stock_um")}
    elif action == "plate_layout":
        plate_layouts.append({
            "title": str(res.get("title") or title),
            "plate_format": str(res.get("plate_format") or "96"),
            "used_well_count": int(res.get("used_well_count") or 0),
            "capacity": int(res.get("capacity") or 96),
            "plate_csv": str(res.get("plate_csv") or ""),
            "opentrons_csv": str(res.get("opentrons_csv") or ""),
            "plate_svg": str(res.get("plate_svg") or ""),
            "wells_preview": (res.get("wells") or [])[:48],
        })
        tc = res.get("thermocycler_card") or {}
        if isinstance(tc.get("protocol"), list) and tc["protocol"]:
            thermocycler_programs.append({
                "title": f"{res.get('title') or title} — Plate Thermocycler",
                "polymerase": str(tc.get("polymerase") or ""),
                "volume_ul": tc.get("reaction_volume_ul", 25.0),
                "steps": tc["protocol"],
            })
        summary = (
            f"Generated {res.get('plate_format', '96')}-well plate layout: "
            f"{res.get('used_well_count', 0)}/{res.get('capacity', 96)} wells assigned, "
            f"{res.get('opentrons_transfer_count', 0)} Opentrons transfers."
        )
        metrics = {
            "plate_format": res.get("plate_format"),
            "used_well_count": res.get("used_well_count"),
            "opentrons_transfer_count": res.get("opentrons_transfer_count"),
        }
    elif action == "bench_buffer":
        comps = res.get("components") or []
        rows = [
            {
                "component": str(comp.get("reagent") or ""),
                "amount": f"{comp.get('scaled_amount', '')} {comp.get('unit', '')}".strip(),
                "unit": str(comp.get("unit") or ""),
                "final_conc": str(comp.get("final_conc") or ""),
                "notes": str(comp.get("notes") or ""),
            }
            for comp in comps
            if isinstance(comp, dict)
        ]
        reagent_tables.append({
            "title": f"{res.get('name', title)} ({res.get('target_volume_ml', '')} mL)",
            "category": "buffer",
            "notes": str(res.get("instructions") or ""),
            "rows": rows,
        })
        summary = f"Scaled buffer {res.get('name', '')} to {res.get('target_volume_ml', '')} mL ({len(rows)} component(s))."
        metrics = {"buffer": res.get("name"), "target_volume_ml": res.get("target_volume_ml")}
    elif action == "bench_solution":
        mode = str(res.get("mode") or "")
        rows = []
        if mode == "mass_prep":
            rows.append({
                "component": title,
                "amount": f"{res.get('mass_g', 0):.5f} g ({res.get('mass_mg', 0):.3f} mg)",
                "unit": "g",
                "final_conc": f"{res.get('target_concentration', '')} {res.get('target_concentration_unit', '')}",
                "notes": str(res.get("instruction") or ""),
            })
            summary = f"Weigh {res.get('mass_mg', 0):.3f} mg ({res.get('mass_g', 0):.5f} g) for solution prep."
        elif mode == "c1v1":
            rows.append({
                "component": f"{title} — Stock V1",
                "amount": f"{res.get('stock_volume_ul', 0):.2f} uL ({res.get('stock_volume_ml', 0):.4f} mL)",
                "unit": "uL",
                "final_conc": f"{res.get('dilution_factor', 0):.2f}x dilution",
                "notes": f"Add {res.get('diluent_volume_ul', 0):.2f} uL diluent",
            })
            summary = f"C1V1 dilution: {res.get('stock_volume_ul', 0):.2f} uL stock + {res.get('diluent_volume_ul', 0):.2f} uL diluent."
        else:
            for srow in res.get("series") or []:
                rows.append({
                    "component": str(srow.get("tube") or ""),
                    "amount": f"transfer {srow.get('transfer_from_prev_ul', 0):.2f} uL + diluent {srow.get('diluent_ul', 0):.2f} uL",
                    "unit": "uL",
                    "final_conc": f"{srow.get('concentration', '')} {srow.get('unit', '')}",
                    "notes": f"remain {srow.get('remaining_volume_ul', 0):.2f} uL",
                })
            summary = f"Serial dilution series ({len(rows)} tubes)."
        reagent_tables.append({
            "title": f"{title} — Solution Prep ({mode})",
            "category": "solution",
            "notes": str(res.get("instruction") or ""),
            "rows": rows,
        })
        metrics = {"mode": mode}
    elif action == "bench_culture":
        mode = str(res.get("mode") or "")
        if mode == "od600_dilution":
            summary = f"OD600 dilution: {res.get('culture_volume_ml', 0):.2f} mL culture + {res.get('fresh_media_ml', 0):.2f} mL fresh media."
        else:
            summary = f"Transformation efficiency: {res.get('efficiency_cfu_per_ug', 0):.2e} CFU/ug ({res.get('competence_tier', '')})."
        metrics = {"mode": mode}
    elif action == "bench_centrifuge":
        summary = f"Centrifuge conversion: {res.get('rpm', 0):.1f} RPM <-> {res.get('rcf_g', 0):.1f} x g (r={res.get('radius_cm', 0)} cm)."
        metrics = {"rpm": res.get("rpm"), "rcf_g": res.get("rcf_g")}
    elif action == "bench_nanodrop":
        summary = f"NanoDrop quantification: {res.get('concentration_ng_ul', res.get('concentration_mg_ml', '?'))} (A260/280={res.get('a260_a280', '—')})."
        metrics = {"a260_a280": res.get("a260_a280"), "a260_a230": res.get("a260_a230")}
    elif action == "save_primer_pair":
        linked_primer_pairs.append({
            "saved_pair_id": res.get("saved_pair_id") or res.get("id") or "",
            "name": str(res.get("name") or title),
            "forward": str(res.get("forward_sequence") or ""),
            "reverse": str(res.get("reverse_sequence") or ""),
        })
        summary = f"Saved primer pair '{res.get('name', title)}' to project primer library."
        metrics = {"saved_pair_id": res.get("saved_pair_id") or res.get("id")}
    elif action == "manual_step":
        summary = str(res.get("summary") or title)
    else:
        summary = f"Executed module '{action}' successfully."

    return summary, metrics, warnings


def _execute_recipe_action(
    store: Store,
    project_id: str,
    action: str,
    raw_params: dict[str, Any],
    ctx: dict[str, Any],
    collected_oligos: list[dict[str, Any]],
) -> dict[str, Any]:
    """Execute one deterministic OpenMolLab module action inside a composed Experiment Plan."""
    params = _resolve_params(raw_params, ctx)
    if not isinstance(params, dict):
        raise ApiError(422, "INVALID_STEP_PARAMS", f"Step params for '{action}' must be a JSON object.")

    try:
        if action == "manual_step":
            return {
                "summary": str(params.get("summary") or ""),
                "duration_min": params.get("duration_min"),
                "temperature_c": params.get("temperature_c"),
                "notes": str(params.get("notes") or ""),
            }
        if action == "preset_vector":
            vector_id = str(params.get("vector_id") or "").strip()
            if not vector_id:
                raise ApiError(422, "MISSING_VECTOR_ID", "preset_vector requires params.vector_id")
            return presets.import_preset_vector(store, project_id, vector_id, name_override=params.get("name"))
        if action == "import_sequence":
            imp = ImportInput.model_validate(params)
            raw = formats.decode_base64_import(imp.base64_data or "") if imp.format == "snapgene" else (imp.text or "").encode("utf-8")
            return sequences.commit_import(store, project_id, imp, raw)
        if action == "auto_annotate":
            sid = str(params.get("sequence_id") or "")
            if not sid:
                raise ApiError(422, "MISSING_SEQUENCE_ID", "auto_annotate requires params.sequence_id")
            aa_body = annotations_mod.AutoAnnotateInput.model_validate({
                k: v for k, v in params.items()
                if k in {"expected_revision", "apply", "min_identity", "min_coverage", "categories", "merge_mode"}
            })
            return annotations_mod.auto_annotate_project_sequence(store, sid, aa_body)
        if action == "orfs":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            model = orfs_restriction.ORFInput.model_validate(p)
            rec = constructs.resolve_record(store, model)
            return orfs_restriction.find_orfs_in_sequence(
                rec["sequence"],
                topology=str(rec.get("topology") or "linear"),
                min_aa=model.min_aa,
                genetic_code=model.genetic_code,
                start_codons=model.start_codons,
                include_nested=model.include_nested,
                max_orfs=model.max_orfs,
            )
        if action == "protein_props":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return orfs_restriction.analyze_protein_from_input(orfs_restriction.ProteinPropertiesInput.model_validate(p), store=store)
        if action == "restriction":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            model_r = orfs_restriction.RestrictionInput.model_validate(p)
            rec_r = constructs.resolve_record(store, model_r)
            return orfs_restriction.analyze_restriction(
                rec_r["sequence"],
                topology=str(rec_r.get("topology") or "linear"),
                enzymes=model_r.enzymes,
                supplier_set=model_r.supplier_set,
                unique_only=model_r.unique_only,
                max_cuts=model_r.max_cuts,
                min_recognition_length=model_r.min_recognition_length,
                overhang=model_r.overhang,
                type_iis_only=model_r.type_iis_only,
                digest_enzymes=model_r.digest_enzymes,
            )
        if action == "codon_optimize":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            return codon_opt.optimize_codons(codon_opt.CodonOptimizeInput.model_validate(p), store=store)
        if action == "synthesis_check":
            seq_txt = str(params.get("sequence") or "")
            return codon_opt.check_synthesis_complexity(seq_txt)
        if action == "gibson":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for part in p.get("parts") or []:
                if isinstance(part, dict) and part.get("sequence_id") and "project_id" not in part:
                    part["project_id"] = project_id
            return cloning.design_gibson(cloning.GibsonInput.model_validate(p), store=store)
        if action == "golden_gate":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for part in p.get("parts") or []:
                if isinstance(part, dict) and part.get("sequence_id") and "project_id" not in part:
                    part["project_id"] = project_id
            return cloning.design_golden_gate(cloning.GoldenGateInput.model_validate(p), store=store)
        if action == "restriction_cloning":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for key in ("vector", "insert"):
                src = p.get(key)
                if isinstance(src, dict) and src.get("sequence_id") and "project_id" not in src:
                    src["project_id"] = project_id
            return cloning.design_restriction_cloning(cloning.RestrictionCloningInput.model_validate(p), store=store)
        if action == "mutagenesis":
            p = dict(params)
            if "sequence_id" in p and "project_id" not in p:
                p["project_id"] = project_id
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            return cloning.design_mutagenesis(cloning.MutagenesisInput.model_validate(p), store=store)
        if action == "crispr":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return crispr.design_crispr_guides(crispr.CrisprDesignInput.model_validate(p), store=store)
        if action == "design_primers":
            p = dict(params)
            if "sequence_id" in p and "project_id" not in p:
                p["project_id"] = project_id
            src = constructs.SequenceSource.model_validate({
                k: p[k] for k in ("project_id", "sequence_id", "revision", "sequence", "format", "topology", "name") if k in p
            })
            rec_d = constructs.resolve_record(store, src)
            design_params = engines.DesignParams.model_validate(p.get("parameters") or {})
            design_res = engines.design(rec_d, design_params, run_engine)
            design_res.pop("raw_input", None)
            design_res.pop("raw_output", None)
            return design_res
        if action == "thermo":
            return engines.analyze_oligos(thermo.ThermoParams.model_validate(params))
        if action == "pcr":
            p = dict(params)
            if "sequence_id" in p and "project_id" not in p:
                p["project_id"] = project_id
            src = constructs.SequenceSource.model_validate({
                k: p[k] for k in ("project_id", "sequence_id", "revision", "sequence", "format", "topology", "name") if k in p
            })
            rec_p = constructs.resolve_record(store, src)
            return engines.simulate_pcr(
                rec_p["sequence"],
                str(p.get("forward") or ""),
                str(p.get("reverse") or ""),
                topology=str(rec_p.get("topology") or "linear"),
                subject=str(rec_p.get("name") or "template"),
                product_min=int(p.get("product_min", 1)),
                product_max=int(p.get("product_max", 10000)),
                max_mismatches=int(p.get("max_mismatches", 0)),
                three_prime_exact=int(p.get("three_prime_exact", 5)),
            )
        if action == "primer_walking":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return primer_workflows.design_sequencing_walking(primer_workflows.PrimerWalkingInput.model_validate(p), store=store)
        if action == "nested_pcr":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return primer_workflows.design_nested_pcr(primer_workflows.NestedPCRInput.model_validate(p), store=store)
        if action == "snp_genotyping":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return primer_workflows.design_snp_genotyping(primer_workflows.SNPGenotypingInput.model_validate(p), store=store)
        if action == "universal_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return presets.match_universal_primers(presets.UniversalPrimerMatchInput.model_validate(p), store=store)
        if action == "isoform_rt_pcr":
            return isoform_pcr.design_isoform_rt_pcr(isoform_pcr.IsoformPCRInput.model_validate(params), store=store)
        if action == "cpg_islands":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return epigenetics.detect_cpg_islands(epigenetics.CpGIslandInput.model_validate(p), store=store)
        if action == "bisulfite_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return epigenetics.design_bisulfite_primers(epigenetics.BisulfitePrimerInput.model_validate(p), store=store)
        if action == "lamp_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return isothermal.design_lamp_primers(isothermal.LampDesignInput.model_validate(p), store=store)
        if action == "rpa_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return isothermal.design_rpa_primers(isothermal.RpaDesignInput.model_validate(p), store=store)
        if action == "rna_initiation":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return rna_regulation.evaluate_translation_initiation(rna_regulation.TranslationInitInput.model_validate(p), store=store)
        if action == "ivt_mrna_qc":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return rna_regulation.qc_ivt_mrna_template(rna_regulation.IvtMrnaQcInput.model_validate(p), store=store)
        if action == "sirna_design":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return rna_regulation.design_sirna_shrna(rna_regulation.SiRnaDesignInput.model_validate(p), store=store)
        if action == "msa":
            return msa.align_multiple_sequences(msa.MSAInput.model_validate(params), store=store)
        if action == "pcr_mix":
            return wetlab.calculate_pcr_mix(wetlab.PCRMixInput.model_validate(params))
        if action == "assembly_mix":
            return wetlab.calculate_assembly_mix(wetlab.AssemblyMixInput.model_validate(params))
        if action == "oligo_calc":
            p = dict(params)
            if p.pop("auto_oligos_from_previous_steps", False) and not p.get("oligos"):
                default_nmol = float(p.pop("default_yield_nmol", 25.0))
                deduped = _dedupe_oligos(collected_oligos)
                if not deduped:
                    raise ApiError(422, "NO_OLIGOS_COLLECTED", "No oligos found in previous steps for auto oligo_calc.")
                p["oligos"] = [
                    {"name": o["name"], "sequence": o["sequence"], "yield_nmol": float(o.get("yield_nmol") or default_nmol)}
                    for o in deduped
                ]
            else:
                p.pop("default_yield_nmol", None)
            return wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput.model_validate(p))
        if action == "plate_layout":
            return wetlab.generate_plate_layout(wetlab.PlateLayoutInput.model_validate(params))
        if action == "bench_solution":
            return wetlab.calculate_solution(wetlab.SolutionCalcInput.model_validate(params))
        if action == "bench_nanodrop":
            return wetlab.calculate_nanodrop(wetlab.NanoDropInput.model_validate(params))
        if action == "bench_culture":
            return wetlab.calculate_culture(wetlab.CultureCalcInput.model_validate(params))
        if action == "bench_centrifuge":
            return wetlab.calculate_centrifuge(wetlab.CentrifugeInput.model_validate(params))
        if action == "bench_buffer":
            return wetlab.scale_standard_buffer(wetlab.BufferScaleInput.model_validate(params))
        if action == "gel_size":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            return gel_sizing.calibrate_and_size_gel(gel_sizing.GelSizeInput.model_validate(p), store=store)
        if action == "save_primer_pair":
            return primer_library.create_custom_pair(store, project_id, primer_library.CustomPairInput.model_validate(params))
        raise ApiError(422, "UNKNOWN_PLAN_ACTION", f"Unsupported plan recipe action '{action}'.")
    except ValidationError as exc:
        raise ApiError(422, "INVALID_STEP_PARAMS", f"Validation failed for action '{action}': {exc.errors()[0]['msg']}") from exc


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
        clean_oligos = _dedupe_oligos(oligos)
        clean_seqs = _dedupe_linked_sequences(linked_sequences)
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


def _collect_refs(value: Any) -> list[str]:
    refs: list[str] = []
    if isinstance(value, dict):
        if set(value.keys()) == {"$ref"} and isinstance(value["$ref"], str):
            refs.append(value["$ref"])
        else:
            for v in value.values():
                refs.extend(_collect_refs(v))
    elif isinstance(value, list):
        for item in value:
            refs.extend(_collect_refs(item))
    return refs


def _preflight_static_step_params(project_id: str, action: str, params: dict[str, Any], step_idx: int) -> None:
    """Validate step parameters that contain no dynamic $ref BEFORE any DB writes happen (F04)."""
    if not isinstance(params, dict):
        raise ApiError(422, "INVALID_STEP_PARAMS", f"Step {step_idx} ('{action}'): params must be a JSON object.")
    try:
        if action == "preset_vector":
            vid = str(params.get("vector_id") or "").strip()
            if not vid:
                raise ApiError(422, "MISSING_VECTOR_ID", f"Step {step_idx}: preset_vector requires params.vector_id")
            presets.get_preset_vector_record(vid)
        elif action == "import_sequence":
            ImportInput.model_validate(params)
        elif action == "codon_optimize":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            codon_opt.CodonOptimizeInput.model_validate(p)
        elif action == "gibson":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for part in p.get("parts") or []:
                if isinstance(part, dict) and part.get("sequence_id") and "project_id" not in part:
                    part["project_id"] = project_id
            cloning.GibsonInput.model_validate(p)
        elif action == "golden_gate":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for part in p.get("parts") or []:
                if isinstance(part, dict) and part.get("sequence_id") and "project_id" not in part:
                    part["project_id"] = project_id
            cloning.GoldenGateInput.model_validate(p)
        elif action == "restriction_cloning":
            p = dict(params)
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            for key in ("vector", "insert"):
                src = p.get(key)
                if isinstance(src, dict) and src.get("sequence_id") and "project_id" not in src:
                    src["project_id"] = project_id
            cloning.RestrictionCloningInput.model_validate(p)
        elif action == "mutagenesis":
            p = dict(params)
            if "sequence_id" in p and "project_id" not in p:
                p["project_id"] = project_id
            if p.pop("save_to_project", False) and "save_to_project_id" not in p:
                p["save_to_project_id"] = project_id
            cloning.MutagenesisInput.model_validate(p)
        elif action == "crispr":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            crispr.CrisprDesignInput.model_validate(p)
        elif action == "thermo":
            thermo.ThermoParams.model_validate(params)
        elif action == "pcr_mix":
            wetlab.PCRMixInput.model_validate(params)
        elif action == "assembly_mix":
            wetlab.AssemblyMixInput.model_validate(params)
        elif action == "plate_layout":
            wetlab.PlateLayoutInput.model_validate(params)
        elif action == "bench_solution":
            wetlab.SolutionCalcInput.model_validate(params)
        elif action == "bench_nanodrop":
            wetlab.NanoDropInput.model_validate(params)
        elif action == "bench_culture":
            wetlab.CultureCalcInput.model_validate(params)
        elif action == "bench_centrifuge":
            wetlab.CentrifugeInput.model_validate(params)
        elif action == "bench_buffer":
            wetlab.BufferScaleInput.model_validate(params)
        elif action == "gel_size":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            gel_sizing.GelSizeInput.model_validate(p)
        elif action == "save_primer_pair":
            primer_library.CustomPairInput.model_validate(params)
        elif action == "msa":
            msa.MSAInput.model_validate(params)
        elif action == "isoform_rt_pcr":
            isoform_pcr.IsoformPCRInput.model_validate(params)
        elif action == "cpg_islands":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            epigenetics.CpGIslandInput.model_validate(p)
        elif action == "bisulfite_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            epigenetics.BisulfitePrimerInput.model_validate(p)
        elif action == "lamp_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            isothermal.LampDesignInput.model_validate(p)
        elif action == "rpa_primers":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            isothermal.RpaDesignInput.model_validate(p)
        elif action == "rna_initiation":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            rna_regulation.TranslationInitInput.model_validate(p)
        elif action == "ivt_mrna_qc":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            rna_regulation.IvtMrnaQcInput.model_validate(p)
        elif action == "sirna_design":
            p = {"project_id": project_id, **params} if "sequence_id" in params and "project_id" not in params else params
            rna_regulation.SiRnaDesignInput.model_validate(p)
    except ValidationError as exc:
        raise ApiError(
            422,
            "INVALID_STEP_PARAMS",
            f"Step {step_idx} ('{action}') preflight validation failed: {exc.errors()[0]['msg']}",
        ) from exc


def _preflight_compose_plan(project_id: str, body: PlanComposeInput) -> None:
    """Validate step IDs (no duplicates), $ref graph (no forward/ambiguous refs), actions, and static schemas before writes."""
    seen_ids: dict[str, int] = {}
    for idx, step_in in enumerate(body.steps, 1):
        if step_in.action not in SUPPORTED_RECIPE_ACTIONS:
            raise ApiError(
                422,
                "UNKNOWN_PLAN_ACTION",
                f"Step {idx}: unsupported action '{step_in.action}'. Supported: {', '.join(SUPPORTED_RECIPE_ACTIONS)}",
            )
        sid = step_in.id or f"step_{idx}"
        if sid == "project_id":
            raise ApiError(422, "RESERVED_STEP_ID", f"Step {idx}: step id 'project_id' is reserved.")
        if sid in seen_ids:
            raise ApiError(
                422,
                "DUPLICATE_STEP_ID",
                f"Step {idx}: duplicate step id '{sid}' (already declared at step {seen_ids[sid]}). Step IDs must be unique.",
                {"step_index": idx, "previous_step_index": seen_ids[sid], "step_id": sid},
            )
        refs = _collect_refs(step_in.params)
        for expr in refs:
            parts = [p for p in expr.split(".") if p != ""]
            if not parts:
                raise ApiError(422, "PLAN_REF_NOT_FOUND", f"Step {idx} ('{sid}'): empty '$ref' expression.")
            root_id = parts[0]
            if root_id != "project_id" and root_id not in seen_ids:
                raise ApiError(
                    422,
                    "PLAN_REF_NOT_FOUND",
                    f"Step {idx} ('{sid}'): '$ref' {expr!r} references step '{root_id}' which is not defined earlier in the recipe.",
                    {"step_index": idx, "step_id": sid, "ref": expr, "target_step_id": root_id},
                )
        if not refs:
            _preflight_static_step_params(project_id, step_in.action, step_in.params, idx)
        seen_ids[sid] = idx


def _snapshot_project_mutable_ids(store: Store, project_id: str) -> dict[str, set[str]]:
    with store.tx() as db:
        return {
            "sequences": {r["id"] for r in db.execute("SELECT id FROM sequences WHERE project_id=?", (project_id,)).fetchall()},
            "imports": {r["id"] for r in db.execute("SELECT id FROM sequence_imports WHERE project_id=?", (project_id,)).fetchall()},
            "pairs": {r["id"] for r in db.execute("SELECT id FROM saved_pairs WHERE project_id=?", (project_id,)).fetchall()},
            "runs": {r["id"] for r in db.execute("SELECT id FROM analysis_runs WHERE project_id=?", (project_id,)).fetchall()},
            "jobs": {r["id"] for r in db.execute("SELECT id FROM jobs WHERE project_id=?", (project_id,)).fetchall()},
            "lineage": {r["id"] for r in db.execute("SELECT id FROM construct_lineage WHERE project_id=?", (project_id,)).fetchall()},
        }


def _rollback_project_mutable_ids(store: Store, project_id: str, before: dict[str, set[str]]) -> None:
    """Delete any partial rows written into project_id during a failed compose_plan run (F04)."""
    with store.tx(write=True) as db:
        new_lineage = [r["id"] for r in db.execute("SELECT id FROM construct_lineage WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["lineage"]]
        for lid in new_lineage:
            db.execute("DELETE FROM construct_lineage WHERE id=?", (lid,))
        new_seqs = [r["id"] for r in db.execute("SELECT id FROM sequences WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["sequences"]]
        for sid in new_seqs:
            db.execute("DELETE FROM sequence_revisions WHERE sequence_id=?", (sid,))
            db.execute("DELETE FROM sequences WHERE id=?", (sid,))
        new_imports = [r["id"] for r in db.execute("SELECT id FROM sequence_imports WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["imports"]]
        for bid in new_imports:
            db.execute("DELETE FROM sequence_imports WHERE id=?", (bid,))
        new_pairs = [r["id"] for r in db.execute("SELECT id FROM saved_pairs WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["pairs"]]
        for pid in new_pairs:
            db.execute("DELETE FROM saved_pairs WHERE id=?", (pid,))
        new_runs = [r["id"] for r in db.execute("SELECT id FROM analysis_runs WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["runs"]]
        for rid in new_runs:
            db.execute("DELETE FROM analysis_runs WHERE id=?", (rid,))
        new_jobs = [r["id"] for r in db.execute("SELECT id FROM jobs WHERE project_id=?", (project_id,)).fetchall() if r["id"] not in before["jobs"]]
        for jid in new_jobs:
            db.execute("DELETE FROM job_attempts WHERE job_id=?", (jid,))
            db.execute("DELETE FROM idempotency_records WHERE job_id=?", (jid,))
            db.execute("DELETE FROM jobs WHERE id=?", (jid,))


def compose_plan(store: Store, project_id: str, body: PlanComposeInput) -> dict[str, Any]:
    """Execute a multi-module declarative recipe deterministically offline and save as an Experiment Plan."""
    with store.tx() as db:
        sequences.ensure_active_project(db, project_id)

    # F04 / F05: Preflight step IDs, $ref graph, and static step schemas BEFORE any DB writes.
    _preflight_compose_plan(project_id, body)
    before_ids = _snapshot_project_mutable_ids(store, project_id)

    ctx: dict[str, Any] = {"project_id": project_id}
    oligos: list[dict[str, Any]] = []
    reagent_tables: list[dict[str, Any]] = []
    thermocycler_programs: list[dict[str, Any]] = []
    plate_layouts: list[dict[str, Any]] = []
    linked_sequences: list[dict[str, Any]] = []
    linked_primer_pairs: list[dict[str, Any]] = []
    built_steps: list[dict[str, Any]] = []
    all_warnings: list[str] = []

    try:
        for idx, step_in in enumerate(body.steps, 1):
            sid = step_in.id or f"step_{idx}"
            step_title = step_in.title or step_in.action.replace("_", " ").title()
            res = _execute_recipe_action(store, project_id, step_in.action, step_in.params, ctx, oligos)
            ctx[sid] = res

            step_summary, step_metrics, step_warnings = _extract_deliverables_from_step(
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
                "category": _ACTION_CATEGORY.get(step_in.action, "note"),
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
    except Exception:
        _rollback_project_mutable_ids(store, project_id, before_ids)
        raise


def create_plan_from_pipeline(store: Store, project_id: str, body: PlanFromPipelineInput) -> dict[str, Any]:
    """Run one of the 3 automated molecular biology pipelines and persist its full protocol into the project."""
    with store.tx() as db:
        sequences.ensure_active_project(db, project_id)

    params = dict(body.params)
    params.setdefault("save_to_project_id", project_id)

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
            _extract_deliverables_from_step(
                "PCR Master Mix", "pcr_mix", wet["pcr_mix"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        for idx_m, pm_item in enumerate(wet.get("pcr_master_mixes") or [], 1):
            if not isinstance(pm_item, dict):
                continue
            mix_obj = pm_item.get("mix") if isinstance(pm_item.get("mix"), dict) else pm_item
            label = str(pm_item.get("part_name") or pm_item.get("name") or f"Part {idx_m}")
            if isinstance(mix_obj, dict) and mix_obj.get("master_mix_table"):
                _extract_deliverables_from_step(
                    f"PCR Master Mix ({label})", "pcr_mix", mix_obj,
                    oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
                )
        if isinstance(wet.get("assembly_mix"), dict):
            _extract_deliverables_from_step(
                "Cloning Assembly Mix", "assembly_mix", wet["assembly_mix"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        if isinstance(wet.get("oligo_resuspension"), dict):
            _extract_deliverables_from_step(
                "Oligo Resuspension", "oligo_calc", wet["oligo_resuspension"],
                oligos, reagent_tables, thermocycler_programs, plate_layouts, linked_sequences, linked_primer_pairs,
            )
        if isinstance(wet.get("plate_layout"), dict):
            _extract_deliverables_from_step(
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
            _extract_deliverables_from_step(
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
    if isinstance(result.get("saved_primer_pairs"), list):
        for pair_obj in result["saved_primer_pairs"]:
            if isinstance(pair_obj, dict):
                linked_primer_pairs.append(pair_obj)
    if summ.get("saved_sequence_id") and not any(
        str(s.get("sequence_id") or s.get("id") or "") == str(summ["saved_sequence_id"])
        for s in linked_sequences
    ):
        linked_sequences.append({
            "sequence_id": summ["saved_sequence_id"],
            "name": str(summ.get("construct_name") or pipe_name),
            "revision": 1,
            "length_bp": int(summ.get("construct_length_bp") or summ.get("assembled_length_bp") or summ.get("mutant_length_bp") or 0),
            "topology": str(summ.get("construct_topology") or "circular"),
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

    # F13 / F14: Auto-link archived verification/QC evidence runs onto the plan's verification to-do item(s)
    dedup_ev: list[dict[str, Any]] = []
    seen_ev_ids: set[str] = set()
    for ev_item in archived_ev_runs:
        eid = str(ev_item.get("id") or "").strip()
        if eid and eid not in seen_ev_ids:
            seen_ev_ids.add(eid)
            dedup_ev.append(ev_item)
    if dedup_ev:
        ver_todos = [t for t in saved_plan.get("todo_list") or [] if t.get("phase") == "verification"]
        for idx_ev, ev_item in enumerate(dedup_ev):
            eid = str(ev_item["id"])
            target_todo_id: str | None = None
            if idx_ev < len(ver_todos):
                # Prefer the last verification todo (sequencing/QC verification) for the first evidence run
                pick = ver_todos[-1 - idx_ev] if idx_ev == 0 else ver_todos[idx_ev - 1]
                target_todo_id = str(pick["id"])
            else:
                ev_kind = str(ev_item.get("kind") or "evidence")
                ev_label = str(ev_item.get("label") or ev_item.get("filename") or eid[:10])
                added = add_plan_todo(
                    store,
                    project_id,
                    saved_plan["plan_id"],
                    TodoAddInput(
                        title=f"Verification evidence archived ({_EVIDENCE_KIND_LABELS.get(ev_kind, ev_kind)}: {ev_label})"[:240],
                        detail="Automatically attached from pipeline verification evidence archive.",
                        phase="verification",
                        badge=ev_kind,
                    ),
                )
                target_todo_id = str(added["todo_list"][-1]["id"])
            if target_todo_id:
                saved_plan = toggle_plan_todo(
                    store,
                    project_id,
                    saved_plan["plan_id"],
                    target_todo_id,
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
        raw_json = json.dumps(plan, ensure_ascii=False, separators=(",", ":"))
        db.execute(
            "UPDATE experiment_plans SET plan_json=?, updated_at=? WHERE id=? AND project_id=?",
            (raw_json, stamp, plan_id, project_id),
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
