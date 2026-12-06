"""Core MCP tool handlers decoupled from the JSON-RPC 2.0 transport (Layer 4)."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
from typing import Any

from . import (
    cloning,
    codon_opt,
    constructs,
    conversion_cli,
    engines,
    formats,
    linregpcr,
    multiplex,
    orfs_restriction,
    primer_library,
    qpcr_experiment,
    references,
    sanger,
    sequences,
    terminal_workflow,
    thermo,
)
from .local_cli import read_bounded
from .mcp_registry import ensure_validation_tag, register_core_handler
from .sequence_models import ImportInput, Source
from .storage import ApiError, canonical, now, sha256, uid
from .worker import run_engine


def _analyze_qpcr(args: dict[str, Any]) -> dict[str, Any]:
    file_path = args.get("file_path")
    experiment = args.get("experiment")
    if bool(file_path) == (experiment is not None):
        raise ApiError(422, "INVALID_QPCR_SOURCE", "Provide exactly one of file_path or experiment")
    if file_path:
        raw = read_bounded(Path(file_path), 2 * 1024 * 1024)
        source_hash = sha256(raw)
        obj = json.loads(raw.decode("utf-8-sig"))
    else:
        obj = experiment
        source_hash = sha256(canonical(obj))
    model = qpcr_experiment.QpcrExperiment.model_validate(obj)
    result = qpcr_experiment.analyze_experiment(model)
    result["source_sha256"] = source_hash
    return result


def _analyze_sanger(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    file_path = args.get("file_path")
    b64 = args.get("base64_ab1")
    if bool(file_path) == bool(b64):
        raise ApiError(422, "INVALID_SANGER_SOURCE", "Provide exactly one of file_path or base64_ab1")
    if file_path:
        raw = read_bounded(Path(file_path), sanger.MAX_FILE)
    else:
        try:
            raw = base64.b64decode(str(b64), validate=True)
        except ValueError as exc:
            raise ApiError(422, "INVALID_BASE64", "Invalid base64_ab1 payload") from exc
    trace = sanger.parse_trace(
        raw,
        secondary_peak_ratio=float(args.get("secondary_peak_ratio", 0.20)),
        min_primary_height=int(args.get("min_primary_height", 150)),
    )
    include_channels = bool(args.get("include_channels", False))
    out: dict[str, Any] = {
        **({k: v for k, v in trace.items() if k != "channels"} if not include_channels else trace),
        "validation": "not_assessed",
    }
    if args.get("project_id") and args.get("sequence_id"):
        store = srv.init_store()
        with store.tx() as db:
            ref = sequences.get_revision(db, str(args["sequence_id"]), args.get("revision"), str(args["project_id"]))
        align_body = sanger.AlignmentInput(
            project_id=str(args["project_id"]),
            sequence_id=str(args["sequence_id"]),
            revision=ref["revision"],
            start=int(args.get("start", 0)),
            end=args.get("end"),
            read=trace["base_calls"],
            orientation=args.get("orientation", "auto"),
            phred=trace["phred"],
        )
        out["alignment"] = sanger.align_read(ref, align_body)
    return out


def _run_workflow(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    for flag in ("allow_ai_converted", "require_quantification", "new_batch"):
        if flag in args and not isinstance(args[flag], bool):
            raise ApiError(422, "INVALID_PARAMETERS", f"{flag} must be a JSON boolean")
    source = Path(str(args["source_path"]))
    out_dir = Path(str(args["out_dir"]))
    project_name = args.get("project_name")
    project_id = args.get("project_id")
    if bool(project_name) == bool(project_id):
        raise ApiError(422, "PROJECT_TARGET_REQUIRED", "Provide exactly one of project_name or project_id")
    ns = argparse.Namespace(
        source=source,
        out_dir=out_dir,
        project_name=project_name,
        project=project_id,
        mapping=Path(args["mapping_path"]) if args.get("mapping_path") else None,
        converted=Path(args["converted_path"]) if args.get("converted_path") else None,
        allow_ai_converted=args.get("allow_ai_converted", False),
        expect_source_sha256=args.get("expect_source_sha256"),
        require_quantification=args.get("require_quantification", False),
        new_batch=args.get("new_batch", False),
    )
    result = terminal_workflow.run(srv.root, ns)
    result["validation"] = "not_assessed"
    return result


def _list_projects(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    limit = int(args.get("limit", 50))
    offset = int(args.get("offset", 0))
    include_archived = bool(args.get("include_archived", False))
    if not 1 <= limit <= 250 or offset < 0:
        raise ApiError(422, "INVALID_PAGINATION", "limit must be 1..250 and offset >= 0")
    where = "" if include_archived else "WHERE archived=0"
    with store.tx() as db:
        total = db.execute(f"SELECT COUNT(*) FROM projects {where}").fetchone()[0]
        rows = db.execute(
            f"SELECT * FROM projects {where} ORDER BY created_at,id LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return {"items": [dict(r) for r in rows], "total": total, "offset": offset, "limit": limit}


def _create_project(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    project_name = str(args.get("name", "")).strip()
    description = str(args.get("description", ""))
    if not 1 <= len(project_name) <= 200:
        raise ApiError(422, "INVALID_PROJECT_NAME", "Project name must be 1–200 characters")
    if len(description) > 10000:
        raise ApiError(422, "INVALID_DESCRIPTION", "Description exceeds 10,000 characters")
    pid = uid()
    with store.tx(write=True) as db:
        db.execute(
            "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
            (pid, project_name, description, now()),
        )
        return dict(sequences.ensure_project(db, pid))


def _list_sequences(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    pid = str(args["project_id"])
    limit = int(args.get("limit", 50))
    offset = int(args.get("offset", 0))
    include_archived = bool(args.get("include_archived", False))
    where = "WHERE s.project_id=? AND r.revision=s.current_revision"
    if not include_archived:
        where += " AND r.archived=0"
    with store.tx() as db:
        sequences.ensure_project(db, pid)
        total = db.execute(f"SELECT COUNT(*) {sequences.RECORDS} {where}", (pid,)).fetchone()[0]
        rows = db.execute(
            f"SELECT {sequences.SUMMARY} {sequences.RECORDS} {where} ORDER BY s.id LIMIT ? OFFSET ?",
            (pid, limit, offset),
        )
        return {"items": [dict(r) for r in rows], "total": total, "offset": offset, "limit": limit}


def _get_sequence(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    seq_id = str(args["sequence_id"])
    opt_pid: str | None = str(args["project_id"]) if args.get("project_id") is not None else None
    rev = args.get("revision")
    with store.tx() as db:
        return sequences.get_revision(db, seq_id, rev, opt_pid)


def _import_sequence(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    pid = str(args["project_id"])
    fmt = str(args.get("format", "fasta"))
    source = Source(organism=args["organism"]) if args.get("organism") else Source()
    if args.get("file_path"):
        raw = read_bounded(Path(str(args["file_path"])), formats.MAX_IMPORT_BYTES)
        if fmt == "snapgene":
            imp_body = ImportInput.model_validate({
                "format": "snapgene",
                "base64_data": base64.b64encode(raw).decode("ascii"),
                "name": args.get("name"),
                "topology": args.get("topology"),
                "source": source,
            })
        else:
            imp_body = ImportInput.model_validate({
                "format": fmt,
                "text": raw.decode("utf-8-sig"),
                "name": args.get("name"),
                "topology": args.get("topology"),
                "source": source,
            })
    elif fmt == "snapgene":
        b64 = str(args.get("base64_data", ""))
        raw = formats.decode_base64_import(b64)
        imp_body = ImportInput.model_validate({
            "format": "snapgene",
            "base64_data": b64,
            "name": args.get("name"),
            "topology": args.get("topology"),
            "source": source,
        })
    else:
        text = str(args.get("text", ""))
        raw = text.encode("utf-8")
        imp_body = ImportInput.model_validate({
            "format": fmt,
            "text": text,
            "name": args.get("name"),
            "topology": args.get("topology"),
            "source": source,
        })
    return sequences.commit_import(store, pid, imp_body, raw)


def _design_primers(srv: Any, args: dict[str, Any], direct_design_model: Any) -> dict[str, Any]:
    store = srv.init_store()
    save_pair_name = args.get("save_pair_name")
    payload = {k: v for k, v in args.items() if k != "save_pair_name"}
    design_body = direct_design_model.model_validate(payload)
    rec = constructs.resolve_record(store, design_body)
    params = (
        design_body.parameters.model_copy(update={"target": design_body.target})
        if design_body.target
        else design_body.parameters
    )
    try:
        engines.validate_design(rec, params)
    except ValueError as exc:
        raise ApiError(422, "INVALID_DESIGN_TARGET", str(exc)) from None
    cap = engines.capabilities()["primer3"]
    if not cap["available"]:
        raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": cap["missing"]})
    result = engines.design(rec, params, run_engine)
    result.pop("raw_input", None)
    result.pop("raw_output", None)
    if design_body.save_to_project_id:
        pid = design_body.save_to_project_id
        if design_body.sequence is not None:
            saved_seq = constructs.save_construct(
                store, pid, rec["name"], rec["sequence"], rec.get("topology", "linear"),
                rec.get("features", []), description="Imported via OpenMolLab MCP design_primers",
            )
            result["saved_sequence"] = saved_seq
        else:
            saved_seq = rec
        if result.get("candidates"):
            run_id, pair_id = primer_library.save_sync_design_pair(
                store, pid, saved_seq, result,
                save_pair_name or f"{rec['name']} MCP-Pair1", ["mcp-designed"],
            )
            result["saved_design_run_id"] = run_id
            result["saved_pair_id"] = pair_id
    return ensure_validation_tag(result)


def _simulate_pcr(srv: Any, args: dict[str, Any], direct_pcr_model: Any) -> dict[str, Any]:
    opt_store = srv.init_store() if (args.get("project_id") or args.get("sequence_id")) else None
    pcr_body = direct_pcr_model.model_validate(args)
    rec = constructs.resolve_record(opt_store, pcr_body)
    return ensure_validation_tag(engines.simulate_pcr(
        rec["sequence"],
        pcr_body.forward,
        pcr_body.reverse,
        topology=rec.get("topology", "linear"),
        subject=rec.get("name", "template"),
        product_min=pcr_body.product_min,
        product_max=pcr_body.product_max,
        max_mismatches=pcr_body.max_mismatches,
        three_prime_exact=pcr_body.three_prime_exact,
    ))


def _analyze_linregpcr(args: dict[str, Any]) -> dict[str, Any]:
    file_path = args.get("file_path")
    if not isinstance(file_path, str) or not file_path.strip():
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Provide the local RDML file path.")
    return linregpcr.analyze(read_bounded(Path(file_path)), args["experiment"], args["run"])


def _fetch_lims_preview(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args.get("preview_path"), str) or not args["preview_path"].strip():
        raise ApiError(422, "INVALID_LIMS_BRIDGE", "preview_path must name a local file.")
    return conversion_cli.fetch_lims_preview(args["port"], args["batch"], args["preview_path"])


def _package_lims_preview(args: dict[str, Any]) -> dict[str, Any]:
    for field in ("preview_path", "archive_path"):
        if not isinstance(args.get(field), str) or not args[field].strip():
            raise ApiError(422, "INVALID_LIMS_BRIDGE", f"{field} must name a local file.")
    return conversion_cli.package_lims_preview(
        args["preview_path"], args["confirmation_sha256"], args["archive_path"]
    )


def _analyze_thermo(args: dict[str, Any]) -> dict[str, Any]:
    thermo_body = thermo.ThermoParams.model_validate(args)
    cap = engines.capabilities()["thermodynamics"]
    if not cap["available"]:
        raise ApiError(503, "THERMODYNAMICS_UNAVAILABLE", "Local Primer3 thermodynamics are unavailable")
    return ensure_validation_tag(engines.analyze_oligos(thermo_body, expected_engine_version=cap["version"]))


def _find_orfs(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    opt_store = srv.init_store() if (args.get("project_id") or args.get("sequence_id")) else None
    orf_body = orfs_restriction.ORFInput.model_validate(args)
    rec = constructs.resolve_record(opt_store, orf_body)
    res = orfs_restriction.find_orfs_in_sequence(
        rec["sequence"],
        topology=rec.get("topology", "linear"),
        min_aa=orf_body.min_aa,
        genetic_code=orf_body.genetic_code,
        start_codons=orf_body.start_codons,
        include_nested=orf_body.include_nested,
        max_orfs=orf_body.max_orfs,
    )
    res["template_sha256"] = rec["sha256"]
    return ensure_validation_tag(res)


def _analyze_restriction(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    opt_store = srv.init_store() if (args.get("project_id") or args.get("sequence_id")) else None
    rest_body = orfs_restriction.RestrictionInput.model_validate(args)
    rec = constructs.resolve_record(opt_store, rest_body)
    res = orfs_restriction.analyze_restriction(
        rec["sequence"],
        topology=rec.get("topology", "linear"),
        enzymes=rest_body.enzymes,
        supplier_set=rest_body.supplier_set,
        unique_only=rest_body.unique_only,
        max_cuts=rest_body.max_cuts,
        min_recognition_length=rest_body.min_recognition_length,
        overhang=rest_body.overhang,
        type_iis_only=rest_body.type_iis_only,
        digest_enzymes=rest_body.digest_enzymes,
    )
    res["template_sha256"] = rec["sha256"]
    return ensure_validation_tag(res)


def register_core_tools(*, direct_design_model: Any, direct_pcr_model: Any) -> None:
    """Register all 24 core MCP tool handlers (schemas live in ``mcp_schemas.core_tool_definitions``)."""
    register_core_handler("analyze_linregpcr", lambda _srv, a: _analyze_linregpcr(a))
    register_core_handler("fetch_lims_preview", lambda _srv, a: _fetch_lims_preview(a))
    register_core_handler("package_lims_preview", lambda _srv, a: _package_lims_preview(a))
    register_core_handler("list_projects", _list_projects)
    register_core_handler("create_project", _create_project)
    register_core_handler("list_sequences", _list_sequences)
    register_core_handler("get_sequence", _get_sequence)
    register_core_handler("import_sequence", _import_sequence)
    register_core_handler("design_primers", lambda srv, a: _design_primers(srv, a, direct_design_model))
    register_core_handler("analyze_thermo", lambda _srv, a: _analyze_thermo(a))
    register_core_handler("simulate_pcr", lambda srv, a: _simulate_pcr(srv, a, direct_pcr_model))
    register_core_handler("find_orfs", _find_orfs)
    register_core_handler("analyze_restriction", _analyze_restriction)
    register_core_handler(
        "multiplex_check",
        lambda _srv, a: ensure_validation_tag(multiplex.check_direct_panel(multiplex.DirectPanelRequest.model_validate(a))),
    )
    register_core_handler(
        "design_gibson",
        lambda srv, a: ensure_validation_tag(cloning.design_gibson(cloning.GibsonInput.model_validate(a), store=srv.init_store())),
    )
    register_core_handler(
        "design_golden_gate",
        lambda srv, a: ensure_validation_tag(cloning.design_golden_gate(cloning.GoldenGateInput.model_validate(a), store=srv.init_store())),
    )
    register_core_handler(
        "design_mutagenesis",
        lambda srv, a: ensure_validation_tag(cloning.design_mutagenesis(cloning.MutagenesisInput.model_validate(a), store=srv.init_store())),
    )
    register_core_handler(
        "codon_optimize",
        lambda srv, a: ensure_validation_tag(
            codon_opt.optimize_codons(
                codon_opt.CodonOptimizeInput.model_validate(a),
                store=srv.init_store() if a.get("save_to_project_id") else None,
            )
        ),
    )
    register_core_handler(
        "compose_construct",
        lambda srv, a: ensure_validation_tag(constructs.compose_construct(constructs.ComposeInput.model_validate(a), store=srv.init_store())),
    )
    register_core_handler(
        "index_reference",
        lambda srv, a: ensure_validation_tag(references.index_reference_sync(srv.init_store(), a, run_engine)),
    )
    register_core_handler(
        "check_specificity",
        lambda srv, a: ensure_validation_tag(references.check_specificity_sync(srv.init_store(), a, run_engine)),
    )
    register_core_handler("analyze_qpcr", lambda _srv, a: _analyze_qpcr(a))
    register_core_handler("analyze_sanger", _analyze_sanger)
    register_core_handler("run_measurement_workflow", _run_workflow)
