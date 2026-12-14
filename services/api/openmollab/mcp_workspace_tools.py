"""MCP tools for workspace sequences, annotations, search, backups, pipelines, and experiment plans (Layer 4)."""
from __future__ import annotations

import base64
import json
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from . import (
    ai_proposals,
    backup,
    constructs,
    experiment_plans,
    formats,
    package_crypto,
    pipelines,
    sanger,
    sequence_io,
    sequences,
    workspace_search,
)
from . import annotations as annotations_mod
from .local_cli import read_bounded
from .mcp_registry import (
    delete_orphan_project,
    publish_new_bytes,
    register_tool,
    require_path_arg,
    resolve_or_create_project,
)
from .mcp_schemas import make_schema
from .sequence_models import ImportInput
from .storage import ApiError, load_strict_json, sha256


def register_workspace_tools() -> None:
    """Register workspace, sequence curation, pipeline, and experiment-plan MCP tools."""
    register_tool(
        {
            "name": "export_sequence",
            "description": "Export a saved sequence revision as FASTA, GenBank, EMBL, GFF3, or a new SnapGene .dna (base64_data).",
            "inputSchema": make_schema({
                "sequence_id": {"type": "string", "minLength": 1},
                "project_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "format": {"type": "string", "enum": ["fasta", "genbank", "embl", "gff3", "snapgene"], "default": "genbank"},
            }, required=["sequence_id"]),
        },
        lambda srv, a: _mcp_export_sequence(srv, a, sequence_io),
    )
    register_tool(
        {
            "name": "auto_annotate_plasmid",
            "description": "Match curated offline plasmid features (Ori, AmpR/KanR/CmR/PuroR, T7/CMV/U6/EF-1a promoters, terminators, tags, GFP/mCherry) against a sequence and optionally apply as a new revision.",
            "inputSchema": make_schema({
                "project_id": {"type": "string"},
                "sequence_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "sequence": {"type": "string"},
                "topology": {"type": "string", "enum": ["linear", "circular"]},
                "name": {"type": "string"},
                "apply": {"type": "boolean", "default": False},
                "expected_revision": {"type": "integer", "minimum": 1},
                "min_identity": {"type": "number", "minimum": 0.80, "maximum": 1.0, "default": 0.92},
                "min_coverage": {"type": "number", "minimum": 0.50, "maximum": 1.0, "default": 0.85},
                "categories": {"type": "array", "items": {"type": "string"}},
                "merge_mode": {"type": "string", "enum": ["skip_overlapping", "append"], "default": "skip_overlapping"},
            }),
        },
        lambda srv, a: _mcp_auto_annotate(srv, a, annotations_mod),
    )
    register_tool(
        {
            "name": "manage_sequence_features",
            "description": "Add, update, delete, or import GFF3 feature annotations on a project sequence (commits an immutable new revision and blocks archived projects).",
            "inputSchema": make_schema({
                "action": {"type": "string", "enum": ["add", "update", "delete", "import_gff3"]},
                "sequence_id": {"type": "string", "minLength": 1},
                "expected_revision": {"type": "integer", "minimum": 1},
                "feature_index": {"type": "integer", "minimum": 0},
                "feature": {"type": "object"},
                "gff3_text": {"type": "string"},
                "gff3_mode": {"type": "string", "enum": ["append", "replace"], "default": "append"},
                "seqid": {"type": "string"},
            }, required=["action", "sequence_id", "expected_revision"]),
        },
        lambda srv, a: _mcp_manage_features(srv, a, annotations_mod, formats),
    )
    register_tool(
        {
            "name": "get_construct_lineage",
            "description": "Query construct cloning provenance (parent sequences, primers, reaction method/params, and downstream derived constructs) by sequence_id or project_id.",
            "inputSchema": make_schema({
                "sequence_id": {"type": "string"},
                "project_id": {"type": "string"},
                "max_depth": {"type": "integer", "minimum": 1, "maximum": 16, "default": 8},
            }),
        },
        lambda srv, a: _mcp_get_lineage(srv, a),
    )
    register_tool(
        {
            "name": "search_workspace",
            "description": "Unified cross-project search across projects, sequences (including feature annotations), saved primer pairs, frozen reports, and measured evidence archives.",
            "inputSchema": make_schema({
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "project_id": {"type": "string"},
                "entity_types": {"type": "array", "items": {"type": "string", "enum": ["project", "sequence", "primer_pair", "report", "evidence_run"]}},
                "include_archived": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "minimum": 1, "maximum": 250, "default": 80},
            }, required=["query"]),
        },
        lambda srv, a: workspace_search.search_workspace(
            srv.init_store(),
            str(a["query"]),
            project_id=a.get("project_id"),
            entity_types=a.get("entity_types"),
            include_archived=bool(a.get("include_archived", False)),
            limit=int(a.get("limit", 80)),
        ),
    )
    register_tool(
        {
            "name": "preview_design_proposal",
            "description": (
                "Validate an openmollab.design-proposal/v1 JSON object and independently compute DNA/CDS diffs, "
                "synthesis complexity, Primer3 thermodynamics, mutagenesis designs, and preview_sha256 without modifying the database. "
                "Human approval in the macOS app or CLI is still required to apply."
            ),
            "inputSchema": make_schema({
                "proposal": {"type": "object", "description": "Complete openmollab.design-proposal/v1 JSON object."},
            }, required=["proposal"]),
        },
        lambda srv, a: _mcp_preview_proposal(srv, a, ai_proposals),
    )
    register_tool(
        {
            "name": "list_hot_backups",
            "description": "List verified rotating SQLite online hot backups stored alongside the active local workspace.",
            "inputSchema": make_schema({
                "backup_dir": {"type": "string"},
            }),
        },
        lambda srv, a: backup.list_hot_backups(
            srv.root,
            backup_dir=Path(str(a["backup_dir"])) if a.get("backup_dir") else None,
        ),
    )
    register_tool(
        {
            "name": "run_hot_backup",
            "description": "Create an immediate verified SQLite online hot backup alongside the workspace with automatic rotation (never overwrites active data).",
            "inputSchema": make_schema({
                "backup_dir": {"type": "string"},
                "keep_last": {"type": "integer", "minimum": 1, "maximum": 50, "default": 5},
                "label": {"type": "string", "default": "mcp"},
            }),
        },
        lambda srv, a: backup.create_hot_backup(
            srv.root,
            backup_dir=Path(str(a["backup_dir"])) if a.get("backup_dir") else None,
            keep_last=int(a.get("keep_last", 5)),
            label=str(a.get("label", "mcp")),
        ),
    )
    register_tool(
        {
            "name": "encrypt_project_package",
            "description": "Encrypt a plaintext .omlp project package file on disk with a passphrase (scrypt + AES-256-GCM authenticated encryption).",
            "inputSchema": make_schema({
                "input_path": {"type": "string", "minLength": 1},
                "output_path": {"type": "string", "minLength": 1},
                "passphrase": {"type": "string", "minLength": 4},
            }, required=["input_path", "output_path", "passphrase"]),
        },
        lambda _srv, a: _mcp_package_crypto(a, package_crypto, encrypt=True),
    )
    register_tool(
        {
            "name": "decrypt_project_package",
            "description": "Decrypt and authenticate an encrypted .omlp project package file on disk using its passphrase.",
            "inputSchema": make_schema({
                "input_path": {"type": "string", "minLength": 1},
                "output_path": {"type": "string", "minLength": 1},
                "passphrase": {"type": "string", "minLength": 1},
            }, required=["input_path", "output_path", "passphrase"]),
        },
        lambda _srv, a: _mcp_package_crypto(a, package_crypto, encrypt=False),
    )
    register_tool(
        {
            "name": "run_pipeline",
            "description": (
                "Run one of OpenMolLab's 3 deterministic offline end-to-end molecular biology pipelines: "
                "'gene-to-plasmid' (codon optimization -> Gibson/Golden Gate/restriction assembly -> wet-lab mixes -> universal+walking seq plan), "
                "'mutagenesis-to-verify' (site-directed mutagenesis design -> Sanger .ab1 / whole-plasmid verification & archive), or "
                "'qpcr-assay-to-qc' (qPCR/isoform design -> BLAST+ specificity -> measured .xlsx/.rdml/JSON plate QC, melt Tm match & frozen report)."
            ),
            "inputSchema": make_schema({
                "pipeline": {
                    "type": "string",
                    "enum": ["gene-to-plasmid", "mutagenesis-to-verify", "qpcr-assay-to-qc"],
                },
                "params": {
                    "type": "object",
                    "description": (
                        "Pipeline input parameters (matching POST /api/v1/pipelines/{pipeline}). "
                        "Also supports optional local file shortcuts: sanger_read_files ([{name, file_path}]), "
                        "whole_plasmid_file_path, xlsx_file_path, rdml_file_path, melt_curves_file_path."
                    ),
                },
                "include_report_html": {"type": "boolean", "default": True},
                "save_as_plan": {"type": "boolean", "default": False, "description": "If true and params.save_to_project_id is set, also persist an Experiment Plan visible in OpenMolLab.app."},
                "plan_title": {"type": "string", "description": "Optional Experiment Plan title when save_as_plan=true."},
            }, required=["pipeline", "params"]),
        },
        lambda srv, a: _mcp_run_pipeline(srv, a, pipelines),
    )
    register_tool(
        {
            "name": "list_experiment_plans",
            "description": "List persistent end-to-end Experiment Plans saved in a local OpenMolLab project (immediately visible in OpenMolLab.app).",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
            }, required=["project_id"]),
        },
        lambda srv, a: experiment_plans.list_plans(srv.init_store(), str(a["project_id"])),
    )
    register_tool(
        {
            "name": "get_experiment_plan",
            "description": "Fetch the full structured JSON of a saved Experiment Plan (steps, oligo order list, wet-lab master mixes, thermocycler programs, plate layouts, QC checklist).",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "plan_id": {"type": "string", "minLength": 1},
            }, required=["project_id", "plan_id"]),
        },
        lambda srv, a: experiment_plans.get_plan(srv.init_store(), str(a["project_id"]), str(a["plan_id"])),
    )
    register_tool(
        {
            "name": "compose_experiment_plan",
            "description": (
                "Execute a multi-module declarative molecular biology recipe offline (cloning, primer design, CRISPR, codon optimization, "
                "PCR master mix, assembly mix, oligo resuspension, 96/384 plate layout, standard buffers, solutions, verification) with cross-step $ref "
                "references and persist it into the shared SQLite workspace so the user immediately sees the full protocol in OpenMolLab.app."
            ),
            "inputSchema": make_schema({
                "project_id": {"type": "string", "description": "Existing active project ID (provide project_id OR project_name)."},
                "project_name": {"type": "string", "description": "Create a new project with this name if project_id is omitted."},
                "title": {"type": "string", "minLength": 1},
                "objective": {"type": "string", "default": ""},
                "summary": {"type": "string", "default": ""},
                "tags": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string", "default": ""},
                "qc_checklist": {"type": "array", "items": {"type": "object"}},
                "todo_list": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Optional custom interactive bench To-Do list [{title, detail, phase, badge, done}]. Auto-generated from protocol deliverables when omitted.",
                },
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 40,
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "action": {"type": "string", "enum": list(experiment_plans.SUPPORTED_RECIPE_ACTIONS)},
                            "params": {"type": "object"},
                            "instructions": {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["action"],
                    },
                },
            }, required=["title", "steps"]),
        },
        lambda srv, a: _mcp_compose_plan(srv, a, experiment_plans),
    )
    register_tool(
        {
            "name": "save_pipeline_as_plan",
            "description": "Run one of OpenMolLab's 3 end-to-end pipelines and save the complete protocol (oligos, wet-lab mixes, thermocycler, linked constructs) as a persistent Experiment Plan in a project.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "description": "Existing active project ID (provide project_id OR project_name)."},
                "project_name": {"type": "string", "description": "Create a new project with this name if project_id is omitted."},
                "pipeline": {"type": "string", "enum": ["gene-to-plasmid", "mutagenesis-to-verify", "qpcr-assay-to-qc"]},
                "params": {"type": "object"},
                "title": {"type": "string"},
                "objective": {"type": "string", "default": ""},
                "tags": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string", "default": ""},
            }, required=["pipeline", "params"]),
        },
        lambda srv, a: _mcp_save_pipeline_as_plan(srv, a, experiment_plans),
    )
    register_tool(
        {
            "name": "export_experiment_plan",
            "description": (
                "Export a saved Experiment Plan into a distribution-ready format: printable HTML, Markdown, canonical JSON, "
                "vendor oligos CSV, consolidated reagents CSV, plate/Opentrons CSV, or an all-in-one SHA-256-manifested ZIP bundle."
            ),
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "plan_id": {"type": "string", "minLength": 1},
                "format": {
                    "type": "string",
                    "enum": ["html", "markdown", "json", "oligos_csv", "reagents_csv", "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip"],
                    "default": "zip",
                },
                "output_path": {"type": "string", "description": "Optional non-existent local file path to save the exported file/ZIP directly."},
            }, required=["project_id", "plan_id"]),
        },
        lambda srv, a: _mcp_export_plan(srv, a, experiment_plans),
    )
    register_tool(
        {
            "name": "update_plan_todo",
            "description": "Toggle completion, link archived measurement evidence, add, or delete an interactive bench To-Do item on a saved Experiment Plan (synced live with OpenMolLab.app).",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "plan_id": {"type": "string", "minLength": 1},
                "action": {"type": "string", "enum": ["toggle", "add", "delete"], "default": "toggle"},
                "todo_id": {"type": "string"},
                "done": {"type": "boolean"},
                "linked_evidence_run_id": {"type": "string", "description": "Optional archived Sanger/Whole-Plasmid/qPCR evidence run ID to link to this to-do item."},
                "clear_evidence_link": {"type": "boolean", "default": False},
                "title": {"type": "string"},
                "detail": {"type": "string", "default": ""},
                "phase": {"type": "string", "enum": ["prep", "design", "wetlab", "reaction", "verification", "custom"], "default": "custom"},
                "badge": {"type": "string", "default": ""},
            }, required=["project_id", "plan_id", "action"]),
        },
        lambda srv, a: _mcp_update_plan_todo(srv, a, experiment_plans),
    )


def _mcp_preview_proposal(srv: Any, args: dict[str, Any], prop_mod) -> dict[str, Any]:
    prop = prop_mod.DesignProposalInput.model_validate(args.get("proposal"))
    return prop_mod.preview_proposal(srv.init_store(), prop.project_id, prop)


def _mcp_export_sequence(srv: Any, args: dict[str, Any], seq_io_mod) -> dict[str, Any]:
    store = srv.init_store()
    with store.tx() as db:
        row = sequences.get_revision(db, str(args["sequence_id"]), args.get("revision"), args.get("project_id"))
    fmt = str(args.get("format", "genbank"))
    payload, ext = seq_io_mod.render_export(store, row, fmt)
    return {
        "sequence_id": row["id"],
        "revision": row["revision"],
        "format": fmt,
        "extension": ext,
        "sha256": sha256(payload),
        **({"base64_data": base64.b64encode(payload).decode("ascii")} if fmt == "snapgene" else {"text": payload.decode("utf-8")}),
    }


def _mcp_auto_annotate(srv: Any, args: dict[str, Any], ann_mod) -> dict[str, Any]:
    if args.get("sequence") is not None and (args.get("sequence_id") is not None or args.get("revision") is not None or args.get("project_id") is not None):
        raise ApiError(422, "INVALID_ARGUMENTS", "Choose inline input or a stored sequence reference, not both.")
    if args.get("apply") or (args.get("sequence_id") and not args.get("sequence")):
        sid = str(args.get("sequence_id") or "")
        if not sid:
            raise ApiError(422, "INVALID_ARGUMENTS", "sequence_id is required when apply=true")
        body = ann_mod.AutoAnnotateInput.model_validate({
            k: v for k, v in args.items()
            if k in {"expected_revision", "apply", "min_identity", "min_coverage", "categories", "merge_mode"}
        })
        return ann_mod.auto_annotate_project_sequence(
            srv.init_store(), sid, body, revision=args.get("revision"), project_id=args.get("project_id"),
        )
    if not args.get("sequence"):
        raise ApiError(422, "INVALID_ARGUMENTS", "Provide sequence or sequence_id")
    return {
        "name": args.get("name") or "sequence",
        **ann_mod.auto_annotate_sequence(
            str(args["sequence"]),
            topology=str(args.get("topology") or "linear"),
            min_identity=float(args.get("min_identity", 0.92)),
            min_coverage=float(args.get("min_coverage", 0.85)),
            categories=args.get("categories"),
        ),
    }


def _mcp_manage_features(srv: Any, args: dict[str, Any], ann_mod, fmt_mod) -> dict[str, Any]:
    store = srv.init_store()
    action = str(args["action"])
    sid = str(args["sequence_id"])
    exp_rev = int(args["expected_revision"])
    if action == "add":
        body = ann_mod.FeatureAddInput.model_validate({"expected_revision": exp_rev, "feature": args.get("feature")})
        return ann_mod.add_feature_to_sequence(store, sid, body)
    if action == "update":
        if "feature_index" not in args:
            raise ApiError(422, "INVALID_ARGUMENTS", "feature_index is required for action='update'")
        body = ann_mod.FeatureUpdateInput.model_validate({"expected_revision": exp_rev, "feature": args.get("feature")})
        return ann_mod.update_feature_on_sequence(store, sid, int(args["feature_index"]), body)
    if action == "delete":
        if "feature_index" not in args:
            raise ApiError(422, "INVALID_ARGUMENTS", "feature_index is required for action='delete'")
        return ann_mod.delete_feature_from_sequence(store, sid, int(args["feature_index"]), exp_rev)
    if action == "import_gff3":
        gff_text = str(args.get("gff3_text") or "")
        mode = str(args.get("gff3_mode") or "append")
        with store.tx(write=True) as db:
            rec = sequences.get_revision(db, sid)
            sequences.ensure_active_project(db, rec["project_id"])
            sequences.check_version(exp_rev, rec["revision"])
            if rec["source"].get("molecule_type") == "mRNA":
                raise sequences.invalid("Imported mRNA annotations are read-only.")
            parsed = fmt_mod.parse_gff3(
                gff_text,
                seq_length=rec["length"],
                target_seqid=args.get("seqid"),
                require_fasta=False,
                topology=rec.get("topology"),
            )
            imported = parsed["features"]
            if not imported:
                raise sequences.invalid("GFF3 input contained no feature records to import.")
            merged = imported if mode == "replace" else [*rec["features"], *imported]
            sequences.validate_features(merged, rec["length"])
            rec["features"] = merged
            sequences.add_revision(db, sid, rec["revision"] + 1, rec)
            return sequences.get_revision(db, sid)
    raise ApiError(422, "INVALID_ARGUMENTS", f"Unsupported feature action: {action}")


def _mcp_get_lineage(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    if args.get("sequence_id"):
        return constructs.get_sequence_lineage(store, str(args["sequence_id"]), max_depth=int(args.get("max_depth", 8)))
    if args.get("project_id"):
        return constructs.list_project_lineage(store, str(args["project_id"]))
    raise ApiError(422, "INVALID_ARGUMENTS", "Provide sequence_id or project_id")


def _mcp_package_crypto(args: dict[str, Any], crypto_mod, *, encrypt: bool) -> dict[str, Any]:
    in_path = require_path_arg(args, "input_path")
    out_path = require_path_arg(args, "output_path")
    pw = str(args.get("passphrase") or "")
    if out_path.exists() or out_path.is_symlink():
        raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output_path that does not already exist.")
    if encrypt:
        raw = read_bounded(in_path, 6 * 1024 * 1024)
        doc = load_strict_json(raw.decode("utf-8"))
        if not isinstance(doc, dict):
            raise ApiError(422, "INVALID_PROJECT_PACKAGE", "Expected a JSON package object.")
        inner_schema = str(doc.get("schema_id") or "openmollab.sequence-project/v1")
        out_bytes = crypto_mod.encrypt_package_bytes(raw, pw, inner_schema_id=inner_schema)
        publish_new_bytes(out_path, out_bytes)
        return {
            "action": "encrypted",
            "output_path": str(out_path),
            "schema_id": crypto_mod.ENCRYPTED_SCHEMA,
            "inner_schema_id": inner_schema,
            "size_bytes": len(out_bytes),
            "sha256": sha256(out_bytes),
        }
    raw = read_bounded(in_path, 8_500_000)
    plaintext, meta = crypto_mod.decrypt_package_bytes(raw, pw)
    publish_new_bytes(out_path, plaintext)
    return {
        "action": "decrypted",
        "output_path": str(out_path),
        **meta,
        "size_bytes": len(plaintext),
        "sha256": sha256(plaintext),
    }


def _mcp_run_pipeline(srv: Any, args: dict[str, Any], pipe_mod) -> dict[str, Any]:
    pipeline_id = str(args["pipeline"])
    raw_params = args.get("params")
    if not isinstance(raw_params, dict):
        raise ApiError(422, "INVALID_ARGUMENTS", "params must be a JSON object.")
    params = dict(raw_params)

    # Resolve optional local file shortcuts safely via bounded reads.
    if params.get("sanger_read_files"):
        read_entries = list(params.get("sanger_reads") or [])
        for item in params.pop("sanger_read_files"):
            if not isinstance(item, dict) or not item.get("file_path"):
                raise ApiError(422, "INVALID_ARGUMENTS", "Each sanger_read_files entry requires {name, file_path}.")
            fpath = Path(str(item["file_path"]))
            data = read_bounded(fpath, sanger.MAX_FILE)
            rname = str(item.get("name") or fpath.stem)
            if data[:4] == b"ABIF" or fpath.suffix.lower() in {".ab1", ".abi"}:
                read_entries.append({"name": rname, "base64_ab1": base64.b64encode(data).decode("ascii")})
            else:
                text = data.decode("utf-8-sig").strip()
                if text.startswith("@") or fpath.suffix.lower() in {".fastq", ".fq"}:
                    rseq, rphred = sequences.parse_single_fastq_record(text, label=f"read '{rname}'")
                    read_entries.append({"name": rname, "read": rseq, "phred": rphred})
                elif text.startswith((">", "LOCUS ")):
                    rec = sequences.parse_single_record(
                        ImportInput(format="genbank" if text.startswith("LOCUS ") else "fasta", text=text),
                        label=f"read '{rname}'",
                    )
                    read_entries.append({"name": rname, "read": rec["sequence"]})
                else:
                    read_entries.append({"name": rname, "read": text})
        params["sanger_reads"] = read_entries
    else:
        params.pop("sanger_read_files", None)

    wp_path = params.pop("whole_plasmid_file_path", None)
    if wp_path:
        params["whole_plasmid_text"] = read_bounded(Path(str(wp_path)), 4 * 1024 * 1024).decode("utf-8-sig")

    xlsx_path = params.pop("xlsx_file_path", None)
    if xlsx_path:
        params["xlsx_base64"] = base64.b64encode(read_bounded(Path(str(xlsx_path)), 8 * 1024 * 1024)).decode("ascii")

    rdml_path = params.pop("rdml_file_path", None)
    if rdml_path:
        params["rdml_base64"] = base64.b64encode(read_bounded(Path(str(rdml_path)), 8 * 1024 * 1024)).decode("ascii")

    mc_path = params.pop("melt_curves_file_path", None)
    if mc_path:
        mc_doc = json.loads(read_bounded(Path(str(mc_path)), 4 * 1024 * 1024).decode("utf-8-sig"))
        params["melt_curves"] = mc_doc["curves"] if isinstance(mc_doc, dict) and "curves" in mc_doc else mc_doc

    store = srv.init_store()
    want_save_plan = bool(args.get("save_as_plan"))
    plan_pid = (
        params.get("save_to_project_id")
        or params.get("expected_project_id")
        or params.get("project_id")
        or args.get("project_id")
    )
    if want_save_plan and not plan_pid:
        raise ApiError(
            422,
            "PLAN_PROJECT_REQUIRED",
            "save_as_plan=true requires a target project (params.save_to_project_id, params.expected_project_id, or params.project_id).",
        )
    with store.atomic_write() if plan_pid else nullcontext():
        if want_save_plan:
            from . import experiment_plans

            experiment_plans.require_pipeline_save_project(params, str(plan_pid))
            with store.tx() as db:
                sequences.ensure_active_project(db, str(plan_pid))
        result = pipe_mod.run_pipeline_by_name(pipeline_id, params, store=store)
        if want_save_plan:
            saved = experiment_plans.save_pipeline_result_as_plan(
                store,
                str(plan_pid),
                result,
                title=str(args["plan_title"]) if args.get("plan_title") else None,
                created_by="mcp",
            )
            result["saved_plan"] = {
                "plan_id": saved["plan_id"],
                "project_id": saved["project_id"],
                "title": saved["title"],
                "plan_sha256": saved["plan_sha256"],
            }
    if not bool(args.get("include_report_html", True)):
        result = {k: v for k, v in result.items() if k != "report_html"}
    return result


def _mcp_compose_plan(srv: Any, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    payload = {
        k: v for k, v in args.items()
        if k not in {"project_id", "project_name"}
    }
    payload.setdefault("created_by", "mcp")
    validated = ep_mod.PlanComposeInput.model_validate(payload)
    store, pid, created_new = resolve_or_create_project(srv, args)
    try:
        return ep_mod.compose_plan(store, pid, validated)
    except Exception:
        if created_new:
            delete_orphan_project(store, pid)
        raise


def _mcp_save_pipeline_as_plan(srv: Any, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    payload = {
        k: v for k, v in args.items()
        if k not in {"project_id", "project_name"}
    }
    payload.setdefault("created_by", "mcp")
    validated = ep_mod.PlanFromPipelineInput.model_validate(payload)
    store, pid, created_new = resolve_or_create_project(srv, args)
    try:
        return ep_mod.create_plan_from_pipeline(store, pid, validated)
    except Exception:
        if created_new:
            delete_orphan_project(store, pid)
        raise


def _mcp_export_plan(srv: Any, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    out_path = require_path_arg(args, "output_path") if "output_path" in args else None
    if out_path is not None and (out_path.exists() or out_path.is_symlink()):
        raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output_path that does not already exist.")
    store = srv.init_store()
    pid = str(args["project_id"])
    plan_id = str(args["plan_id"])
    fmt = str(args.get("format") or "zip")
    payload, media_type, suggested = ep_mod.export_plan_bytes(store, pid, plan_id, fmt)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        publish_new_bytes(out_path, payload)
        return {
            "exported": True,
            "plan_id": plan_id,
            "project_id": pid,
            "format": fmt,
            "media_type": media_type,
            "suggested_filename": suggested,
            "output_path": str(out_path),
            "size_bytes": len(payload),
            "sha256": sha256(payload),
        }
    if fmt == "zip":
        return {
            "plan_id": plan_id,
            "project_id": pid,
            "format": "zip",
            "media_type": media_type,
            "suggested_filename": suggested,
            "size_bytes": len(payload),
            "sha256": sha256(payload),
            "base64_data": base64.b64encode(payload).decode("ascii"),
        }
    return {
        "plan_id": plan_id,
        "project_id": pid,
        "format": fmt,
        "media_type": media_type,
        "suggested_filename": suggested,
        "size_bytes": len(payload),
        "sha256": sha256(payload),
        "text": payload.decode("utf-8"),
    }


def _mcp_update_plan_todo(srv: Any, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    store = srv.init_store()
    pid = str(args["project_id"])
    plan_id = str(args["plan_id"])
    action = str(args.get("action") or "toggle")
    if action == "toggle":
        done_arg: bool | None = args["done"] if "done" in args else (None if (args.get("linked_evidence_run_id") or args.get("clear_evidence_link")) else True)
        return ep_mod.toggle_plan_todo(
            store,
            pid,
            plan_id,
            str(args.get("todo_id") or ""),
            done_arg,
            linked_evidence_run_id=str(args["linked_evidence_run_id"]) if args.get("linked_evidence_run_id") else None,
            clear_evidence_link=args.get("clear_evidence_link", False),
        )
    if action == "add":
        return ep_mod.add_plan_todo(
            store,
            pid,
            plan_id,
            ep_mod.TodoAddInput(
                title=str(args.get("title") or ""),
                detail=str(args.get("detail") or ""),
                phase=str(args.get("phase") or "custom"),
                badge=str(args.get("badge") or ""),
            ),
        )
    if action == "delete":
        return ep_mod.delete_plan_todo(store, pid, plan_id, str(args.get("todo_id") or ""))
    raise ApiError(422, "INVALID_ARGUMENTS", f"Unsupported todo action: {action}")
