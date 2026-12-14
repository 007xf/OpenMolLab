"""Workspace, sequence curation, pipeline, and experiment-plan CLI commands (Layer 4)."""
from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from . import annotations as annotations_mod
from . import (
    constructs,
    engines,
    formats,
    primer_library,
    references,
)
from .design_cli_common import (
    MAX_TEXT_FILE,
    delete_orphan_project,
    export_pipeline_result,
    load_template,
    parse_sanger_read_arg,
    pipeline_output_dir,
    preflight_new_out_dir,
    preflight_new_out_file,
    read_import_from_args,
    resolve_target_project,
    write_new,
)
from .local_cli import read_bounded
from .sequence_io import render_export
from .sequence_models import Feature, Part
from .sequences import (
    add_revision,
    check_version,
    commit_import,
    ensure_active_project,
    ensure_project,
    get_revision,
    invalid,
    validate_features,
)
from .storage import ApiError, Store, load_strict_json, now, sha256, uid
from .worker import run_engine


def dispatch_workspace(
    cmd: str,
    root: Path,
    args: Any,
    *,
    file_writer: Callable[[Path, bytes], None] | None = None,
) -> dict[str, Any] | None:
    if cmd == "projects":
        store = Store(root)
        store.initialize()
        with store.tx() as db:
            rows = db.execute(
                "SELECT id,name,description,revision,archived,created_at FROM projects "
                f"{'' if args.include_archived else 'WHERE archived=0 '}ORDER BY created_at DESC LIMIT 250"
            ).fetchall()
        return {"items": [dict(r) for r in rows], "count": len(rows)}
    if cmd == "create-project":
        store = Store(root)
        store.initialize()
        pid = uid()
        stamp = now()
        name = args.name.strip()
        if not name:
            raise ValueError("Project name cannot be empty")
        with store.tx(write=True) as db:
            db.execute(
                "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
                (pid, name, args.description, stamp),
            )
        return {"id": pid, "name": name, "description": args.description, "revision": 1, "created_at": stamp}
    if cmd == "import-sequence":
        store = Store(root)
        store.initialize()
        imp_body, raw = read_import_from_args(args)
        res = commit_import(store, args.project, imp_body, raw)
        return {"project_id": args.project, "imported": len(res["records"]), **res}
    if cmd == "auto-annotate":
        if args.apply:
            if not args.sequence_id:
                raise ValueError("--apply requires --sequence-id and --expected-revision")
            store = Store(root)
            store.initialize()
            aa_body = annotations_mod.AutoAnnotateInput(
                expected_revision=args.expected_revision,
                apply=True,
                min_identity=args.min_identity,
                min_coverage=args.min_coverage,
                categories=args.categories,
                merge_mode=args.merge_mode,
            )
            return annotations_mod.auto_annotate_project_sequence(store, args.sequence_id, aa_body)
        rec = load_template(root, args)
        return {
            "name": rec.get("name", "sequence"),
            **annotations_mod.auto_annotate_sequence(
                rec["sequence"],
                topology=rec.get("topology", "linear"),
                min_identity=args.min_identity,
                min_coverage=args.min_coverage,
                categories=args.categories,
            ),
        }
    if cmd in {"add-feature", "update-feature"}:
        store = Store(root)
        store.initialize()
        quals: dict[str, list[str]] = {"label": [args.label]}
        if args.note:
            quals["note"] = [args.note]
        feat = Feature(type=args.type, segments=[Part(start=args.start, end=args.end, strand=args.strand)], qualifiers=quals)
        if cmd == "add-feature":
            return annotations_mod.add_feature_to_sequence(
                store, args.sequence_id, annotations_mod.FeatureAddInput(expected_revision=args.expected_revision, feature=feat)
            )
        return annotations_mod.update_feature_on_sequence(
            store, args.sequence_id, args.feature_index, annotations_mod.FeatureUpdateInput(expected_revision=args.expected_revision, feature=feat)
        )
    if cmd == "delete-feature":
        store = Store(root)
        store.initialize()
        return annotations_mod.delete_feature_from_sequence(store, args.sequence_id, args.feature_index, args.expected_revision)
    if cmd == "import-gff3":
        store = Store(root)
        store.initialize()
        text = read_bounded(args.gff3, MAX_TEXT_FILE).decode("utf-8-sig")
        with store.tx(write=True) as db:
            rec = get_revision(db, args.sequence_id)
            ensure_active_project(db, rec["project_id"])
            check_version(args.expected_revision, rec["revision"])
            if rec["source"].get("molecule_type") == "mRNA":
                raise invalid("Imported mRNA annotations are read-only.")
            parsed = formats.parse_gff3(
                text,
                seq_length=rec["length"],
                target_seqid=args.seqid,
                require_fasta=False,
                topology=rec.get("topology"),
            )
            imported = parsed["features"]
            if not imported:
                raise invalid("GFF3 input contained no feature records to import.")
            merged = imported if args.mode == "replace" else [*rec["features"], *imported]
            validate_features(merged, rec["length"])
            rec["features"] = merged
            add_revision(db, args.sequence_id, rec["revision"] + 1, rec)
            return get_revision(db, args.sequence_id)
    if cmd == "sequences":
        store = Store(root)
        store.initialize()
        with store.tx() as db:
            ensure_project(db, args.project)
            rows = db.execute(
                """SELECT s.id, s.current_revision AS revision, r.name, r.topology, r.length, r.sha256, r.created_at, r.archived
                   FROM sequences s JOIN sequence_revisions r
                     ON r.sequence_id=s.id AND r.revision=s.current_revision
                   WHERE s.project_id=? """ + ("" if args.include_archived else "AND r.archived=0 ") + "ORDER BY r.created_at DESC",
                (args.project,),
            ).fetchall()
        return {"project_id": args.project, "items": [dict(r) for r in rows], "count": len(rows)}
    if cmd == "export-sequence":
        store = Store(root)
        with store.tx() as db:
            rec = get_revision(db, args.sequence_id, args.revision, args.project)
        export_bytes, ext = render_export(store, rec, args.format)
        if args.out is not None:
            write_new(args.out, export_bytes)
            return {"sequence_id": rec["id"], "revision": rec["revision"], "format": args.format,
                    "extension": ext, "sha256": sha256(export_bytes), "out_file": str(args.out)}
        content = ({"base64_data": base64.b64encode(export_bytes).decode("ascii")}
                   if args.format == "snapgene" else {"text": export_bytes.decode("utf-8")})
        return {"sequence_id": rec["id"], "revision": rec["revision"], "format": args.format,
                "extension": ext, "sha256": sha256(export_bytes), **content}
    if cmd == "lineage":
        store = Store(root)
        store.initialize()
        if args.sequence_id:
            return constructs.get_sequence_lineage(store, args.sequence_id, max_depth=args.max_depth)
        return constructs.list_project_lineage(store, args.project)
    if cmd == "sequence-diff":
        from . import workspace_search

        def _parse_diff_side(raw_val: str) -> dict:
            val = raw_val.strip()
            if val.startswith("@"):
                ref = val[1:]
                parts = ref.split(":")
                if len(parts) == 2 and parts[1].isdigit():
                    if not args.project:
                        raise ValueError("--left/--right @SEQ_ID:REV requires --project")
                    return {"project_id": args.project, "sequence_id": parts[0], "revision": int(parts[1])}
                if len(parts) == 1:
                    if not args.project:
                        raise ValueError("--left/--right @SEQ_ID requires --project")
                    return {"project_id": args.project, "sequence_id": parts[0]}
                raise ValueError(f"Invalid @SEQ_ID reference '{raw_val}'")
            p = Path(val)
            if len(val) < 1024 and not re.fullmatch(r"[ACGTRYSWKMBDHVNacgtryswkmbdhvn\s]+", val) and p.is_file():
                text = read_bounded(p, MAX_TEXT_FILE).decode("utf-8-sig")
                fmt = "genbank" if text.lstrip().startswith("LOCUS ") else "fasta" if text.lstrip().startswith(">") else "raw"
                return {"sequence": text, "format": fmt, "name": p.stem}
            return {"sequence": val, "format": "raw"}

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if not args.left or not args.right:
                raise ValueError("Provide --spec FILE.json or both --left and --right")
            spec = {
                "left": _parse_diff_side(args.left),
                "right": _parse_diff_side(args.right),
                "genetic_code": args.genetic_code,
            }
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        return workspace_search.diff_sequences(workspace_search.SequenceDiffInput.model_validate(spec), store=opt_store)
    if cmd == "search":
        from . import workspace_search

        store = Store(root)
        store.initialize()
        entity_types = [t.strip() for t in args.types.split(",") if t.strip()] if args.types else None
        return workspace_search.search_workspace(
            store,
            args.query,
            project_id=args.project,
            entity_types=entity_types,
            include_archived=args.include_archived,
            limit=args.limit,
        )
    if cmd == "preview-proposal":
        from . import ai_proposals

        store = Store(root)
        store.initialize()
        raw_obj = json.loads(read_bounded(args.proposal, MAX_TEXT_FILE).decode("utf-8-sig"))
        prop = ai_proposals.DesignProposalInput.model_validate(raw_obj)
        return ai_proposals.preview_proposal(store, prop.project_id, prop)
    if cmd == "apply-proposal":
        from . import ai_proposals

        store = Store(root)
        store.initialize()
        raw_obj = json.loads(read_bounded(args.proposal, MAX_TEXT_FILE).decode("utf-8-sig"))
        ap_body = ai_proposals.ApplyDesignProposalInput.model_validate({
            "proposal": raw_obj,
            "approved": bool(args.approve),
            "expected_preview_sha256": args.expected_preview_sha256,
        })
        return ai_proposals.apply_proposal(store, ap_body.proposal.project_id, ap_body)
    if cmd == "hot-backup":
        from . import backup

        if args.run:
            return backup.create_hot_backup(root, backup_dir=args.backup_dir, keep_last=args.keep, label=args.label)
        if args.list:
            return backup.list_hot_backups(root, backup_dir=args.backup_dir)
        if not args.dest:
            raise ValueError("--restore requires --dest NEW_DIR (must not exist)")
        return backup.restore_hot_backup(args.restore, args.dest)
    if cmd == "package-crypto":
        from . import package_crypto

        preflight_new_out_file(args.out)
        if args.encrypt is not None:
            raw = read_bounded(args.encrypt, 6 * 1024 * 1024)
            doc = load_strict_json(raw.decode("utf-8"))
            if not isinstance(doc, dict):
                raise ApiError(422, "INVALID_PROJECT_PACKAGE", "Expected a JSON package object.")
            inner_schema = str(doc.get("schema_id") or "openmollab.sequence-project/v1")
            encrypted = package_crypto.encrypt_package_bytes(raw, args.passphrase, inner_schema_id=inner_schema)
            write_new(args.out, encrypted)
            return {
                "action": "encrypted",
                "output": str(args.out),
                "schema_id": package_crypto.ENCRYPTED_SCHEMA,
                "inner_schema_id": inner_schema,
                "size_bytes": len(encrypted),
                "sha256": sha256(encrypted),
            }
        raw = read_bounded(args.decrypt, 8_500_000)
        plaintext, meta = package_crypto.decrypt_package_bytes(raw, args.passphrase)
        write_new(args.out, plaintext)
        return {
            "action": "decrypted",
            "output": str(args.out),
            **meta,
            "size_bytes": len(plaintext),
            "sha256": sha256(plaintext),
        }
    if cmd == "index-reference":
        ref_payload: dict = {"dataset_id": args.dataset_id, "name": args.name}
        if args.bundled:
            ref_payload["use_bundled_panel"] = True
        elif args.fasta:
            ref_payload["format"] = "fasta"
            ref_payload["text"] = read_bounded(args.fasta, MAX_TEXT_FILE).decode("utf-8-sig")
        elif args.genbank:
            ref_payload["format"] = "genbank"
            ref_payload["text"] = read_bounded(args.genbank, MAX_TEXT_FILE).decode("utf-8-sig")
        else:
            ref_payload["project_id"] = args.project
        store = Store(root)
        store.initialize()
        return {"state": "succeeded", **references.index_reference_sync(store, ref_payload, run_engine)}
    if cmd == "specificity":
        store = Store(root)
        store.initialize()
        spec_payload = {
            "reference_release_id": args.release_id,
            "forward": args.forward,
            "reverse": args.reverse,
            "product_min": args.product_min,
            "product_max": args.product_max,
            "max_mismatches": args.max_mismatches,
            "max_gaps": args.max_gaps,
            **({"project_id": args.project} if args.project else {}),
        }
        return references.check_specificity_sync(store, spec_payload, run_engine)
    if cmd == "pipeline":
        from . import experiment_plans, pipelines

        if args.workflow == "list":
            return pipelines.list_pipelines()
        # F04: Preflight output directory and spec BEFORE creating any project or running the pipeline.
        preflight_new_out_dir(args.out_dir)
        pipe_spec: dict = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig")) if args.spec is not None else {}
        if args.stage:
            pipe_spec["stage"] = args.stage
        if args.gene_name:
            pipe_spec["gene_name"] = args.gene_name
        if args.protein:
            pipe_spec["protein_sequence"] = args.protein
        if args.dna_cds:
            pipe_spec["dna_cds"] = args.dna_cds
        if args.vector_preset:
            pipe_spec["vector_preset_id"] = args.vector_preset
        if args.host:
            pipe_spec["host"] = args.host
        if args.cloning_method:
            pipe_spec["cloning_method"] = args.cloning_method
        if args.sanger_read:
            pipe_spec["sanger_reads"] = [parse_sanger_read_arg(item) for item in args.sanger_read]
        if args.whole_plasmid is not None:
            pipe_spec["whole_plasmid_text"] = read_bounded(args.whole_plasmid, 4 * 1024 * 1024).decode("utf-8-sig")
        if args.xlsx is not None:
            pipe_spec["xlsx_base64"] = base64.b64encode(read_bounded(args.xlsx, 8 * 1024 * 1024)).decode("ascii")
        if args.rdml is not None:
            pipe_spec["rdml_base64"] = base64.b64encode(read_bounded(args.rdml, 8 * 1024 * 1024)).decode("ascii")
        if args.melt_curves is not None:
            mc_raw = json.loads(read_bounded(args.melt_curves, 4 * 1024 * 1024).decode("utf-8-sig"))
            pipe_spec["melt_curves"] = mc_raw["curves"] if isinstance(mc_raw, dict) and "curves" in mc_raw else mc_raw

        # F13: Preflight --save-plan target project before executing
        want_save_plan = bool(args.save_plan or args.save_plan_title)
        inferred_spec_pid = (
            pipe_spec.get("save_to_project_id")
            or pipe_spec.get("expected_project_id")
            or pipe_spec.get("project_id")
        )
        if want_save_plan and not (args.save_project or args.project_name or inferred_spec_pid):
            raise ApiError(
                422,
                "PLAN_PROJECT_REQUIRED",
                "--save-plan requires a target project (--save-project, --project-name, or save_to_project_id / expected_project_id in --spec).",
            )

        with pipeline_output_dir(args.out_dir) as written:
            writes_project = bool(args.save_project or args.project_name or inferred_spec_pid)
            pipeline_store = Store(root) if writes_project or (root / "workspace.sqlite3").exists() else None
            if pipeline_store is not None:
                pipeline_store.initialize()
            transaction = pipeline_store.atomic_write() if pipeline_store is not None and writes_project else nullcontext()
            with transaction:
                _, target_pid = resolve_target_project(root, args.save_project, args.project_name, store=pipeline_store)
                if target_pid is not None:
                    experiment_plans.require_pipeline_save_project(pipe_spec, target_pid)
                    pipe_spec["save_to_project_id"] = target_pid

                plan_pid = str(target_pid or inferred_spec_pid)
                if want_save_plan:
                    assert pipeline_store is not None
                    experiment_plans.require_pipeline_save_project(pipe_spec, plan_pid)
                    with pipeline_store.tx() as db:
                        ensure_active_project(db, plan_pid)
                result = pipelines.run_pipeline_by_name(args.workflow, pipe_spec, store=pipeline_store)
                if want_save_plan:
                    assert pipeline_store is not None
                    saved_plan = experiment_plans.save_pipeline_result_as_plan(
                        pipeline_store, plan_pid, result, title=args.save_plan_title, created_by="ai_cli",
                    )
                    result["saved_plan"] = {
                        "plan_id": saved_plan["plan_id"],
                        "project_id": saved_plan["project_id"],
                        "title": saved_plan["title"],
                        "plan_sha256": saved_plan["plan_sha256"],
                    }
                if args.out_dir is not None:
                    export_pipeline_result(result, args.workflow, args.out_dir, written, file_writer=file_writer)
        return result
    if cmd == "plan":
        from . import experiment_plans

        if args.action == "actions":
            return {
                "schema": experiment_plans.RECIPE_SCHEMA,
                "actions": list(experiment_plans.SUPPORTED_RECIPE_ACTIONS),
                "export_formats": [
                    "html", "markdown", "json", "oligos_csv", "reagents_csv",
                    "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip",
                ],
            }
        if args.action in {"list", "get", "export", "delete", "todo-toggle", "todo-add"}:
            if not args.project:
                raise ValueError(f"plan {args.action} requires --project <PROJECT_ID>")
            if args.action == "export":
                preflight_new_out_file(args.out, overwrite=args.overwrite)
            store = Store(root)
            store.initialize()
            if args.action == "list":
                return experiment_plans.list_plans(store, args.project)
            if not args.plan_id:
                raise ValueError(f"plan {args.action} requires --plan-id <PLAN_ID>")
            if args.action == "get":
                return experiment_plans.get_plan(store, args.project, args.plan_id)
            if args.action == "delete":
                return experiment_plans.delete_plan(store, args.project, args.plan_id)
            if args.action == "todo-toggle":
                if not args.todo_id:
                    raise ValueError("plan todo-toggle requires --todo-id <TODO_ID>")
                done_val: bool | None = True if args.done else (None if (args.evidence_run_id or args.unlink_evidence) else False)
                return experiment_plans.toggle_plan_todo(
                    store,
                    args.project,
                    args.plan_id,
                    args.todo_id,
                    done_val,
                    linked_evidence_run_id=args.evidence_run_id,
                    clear_evidence_link=bool(args.unlink_evidence),
                )
            if args.action == "todo-add":
                if not args.title:
                    raise ValueError("plan todo-add requires --title <TASK_TITLE>")
                return experiment_plans.add_plan_todo(
                    store,
                    args.project,
                    args.plan_id,
                    experiment_plans.TodoAddInput(title=args.title, detail=args.detail, phase=args.phase, badge=args.badge),
                )
            payload, media_type, suggested = experiment_plans.export_plan_bytes(store, args.project, args.plan_id, args.format)
            if args.out is not None:
                if args.overwrite:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    args.out.write_bytes(payload)
                else:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    write_new(args.out, payload)
                return {
                    "exported": True,
                    "plan_id": args.plan_id,
                    "project_id": args.project,
                    "format": args.format,
                    "media_type": media_type,
                    "suggested_filename": suggested,
                    "output": str(args.out),
                    "size_bytes": len(payload),
                    "sha256": sha256(payload),
                }
            if args.format == "zip":
                return {
                    "plan_id": args.plan_id,
                    "project_id": args.project,
                    "format": "zip",
                    "media_type": media_type,
                    "suggested_filename": suggested,
                    "size_bytes": len(payload),
                    "sha256": sha256(payload),
                    "base64_data": base64.b64encode(payload).decode("ascii"),
                }
            return {
                "plan_id": args.plan_id,
                "project_id": args.project,
                "format": args.format,
                "media_type": media_type,
                "suggested_filename": suggested,
                "size_bytes": len(payload),
                "sha256": sha256(payload),
                "text": payload.decode("utf-8"),
            }

        # F04/F08: Validate plan inputs BEFORE creating any project, and roll back newly-created empty project on failure.
        if not args.project and not args.project_name:
            raise ValueError(f"plan {args.action} requires --project <PROJECT_ID> or --project-name <NAME>")

        if args.action == "from-pipeline":
            if not args.pipeline:
                raise ValueError("plan from-pipeline requires --pipeline")
            p_params = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig")) if args.spec is not None else {}
            pf_body = experiment_plans.PlanFromPipelineInput.model_validate({
                "pipeline": args.pipeline,
                "params": p_params,
                **({"title": args.title} if args.title else {}),
                **({"objective": args.objective} if args.objective else {}),
                "created_by": args.created_by,
                **({"tags": args.tag} if args.tag else {}),
                **({"notes": args.notes} if args.notes else {}),
            })
            created_new = bool(args.project_name and not args.project)
            target_store, target_pid = resolve_target_project(root, args.project, args.project_name)
            assert target_store is not None and target_pid is not None
            try:
                return experiment_plans.create_plan_from_pipeline(target_store, target_pid, pf_body)
            except Exception:
                if created_new:
                    delete_orphan_project(target_store, target_pid)
                raise

        if args.spec is None:
            raise ValueError(f"plan {args.action} requires --spec FILE.json")
        spec_doc = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig"))
        if args.title:
            spec_doc["title"] = args.title
        if args.objective:
            spec_doc["objective"] = args.objective
        if args.notes:
            spec_doc["notes"] = args.notes
        if args.tag:
            spec_doc["tags"] = [*list(spec_doc.get("tags") or []), *args.tag]
        spec_doc.setdefault("created_by", args.created_by)
        if args.action == "create":
            create_model = experiment_plans.PlanCreateInput.model_validate(spec_doc)
            created_new = bool(args.project_name and not args.project)
            target_store, target_pid = resolve_target_project(root, args.project, args.project_name)
            assert target_store is not None and target_pid is not None
            try:
                return experiment_plans.create_plan(target_store, target_pid, create_model)
            except Exception:
                if created_new:
                    delete_orphan_project(target_store, target_pid)
                raise
        compose_model = experiment_plans.PlanComposeInput.model_validate(spec_doc)
        created_new = bool(args.project_name and not args.project)
        target_store, target_pid = resolve_target_project(root, args.project, args.project_name)
        assert target_store is not None and target_pid is not None
        try:
            return experiment_plans.compose_plan(target_store, target_pid, compose_model)
        except Exception:
            if created_new:
                delete_orphan_project(target_store, target_pid)
            raise
    if cmd == "primer-pairs":
        if args.action == "save":
            target_store, target_pid = resolve_target_project(root, args.project, args.project_name)
            if target_store is None or target_pid is None:
                raise ValueError("primer-pairs save requires --project or --project-name")
            if not args.name or not args.forward or not args.reverse:
                raise ValueError("primer-pairs save requires --name, --forward, and --reverse")
            cp_body = primer_library.CustomPairInput.model_validate({
                "name": args.name,
                "forward": args.forward,
                "reverse": args.reverse,
                **({"probe": args.probe} if args.probe else {}),
                **({"sequence_id": args.sequence_id} if args.sequence_id else {}),
                **({"revision": args.revision} if args.revision is not None else {}),
                "tags": list(args.tag or []),
                "notes": args.notes,
            })
            return primer_library.create_custom_pair(target_store, target_pid, cp_body)
        if not args.project:
            raise ValueError(f"primer-pairs {args.action} requires --project <PROJECT_ID>")
        store = Store(root)
        store.initialize()
        if args.action == "list":
            return primer_library.list_project_pairs(
                store,
                args.project,
                name=args.name,
                tag=args.tag[0] if args.tag else None,
            )
        csv_bytes = primer_library.build_primer_order_csv(store, args.project)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            write_new(args.out, csv_bytes)
            return {"project_id": args.project, "output": str(args.out), "size_bytes": len(csv_bytes), "sha256": sha256(csv_bytes)}
        return {"project_id": args.project, "size_bytes": len(csv_bytes), "sha256": sha256(csv_bytes), "csv": csv_bytes.decode("utf-8")}
    if cmd == "environment":
        import platform
        import sqlite3
        import sys

        from . import __version__, msa

        store = Store(root)
        store.initialize()
        if args.set_blast_dir:
            references.save_blast_bin_dir(store, args.set_blast_dir)
        elif args.clear_blast_dir:
            references.save_blast_bin_dir(store, None)
        return {
            "openmollab_version": __version__,
            "data_dir": str(root),
            "python_version": platform.python_version(),
            "python_executable": sys.executable,
            "sqlite_version": sqlite3.sqlite_version,
            "engines": engines.capabilities(),
            "blast": references.capability(store=store),
            "msa": msa.capability(),
            "network": False,
        }
    return None
