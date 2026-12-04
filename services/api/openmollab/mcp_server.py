"""Zero-dependency local Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio.

Shares the exact same local SQLite workspace (`--data-dir`) as the macOS native app and CLI.
All scientific calculations run deterministically and offline with `validation: "untested"`
and SHA-256 provenance preserved.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import ValidationError

from . import (
    __version__,
    cloning,
    codon_opt,
    constructs,
    engines,
    mcp_resources,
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
from . import design_studio as studio
from .local_cli import read_bounded
from .mcp_schemas import SEQ_SOURCE_PROPS, core_tool_definitions, make_schema
from .sequence_models import ImportInput, Source
from .storage import ApiError, Store, canonical, now, sha256, uid
from .worker import run_engine

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_INSTRUCTIONS = (
    "OpenMolLab local deterministic molecular biology MCP server. "
    "Runs 100% offline against the shared local SQLite workspace used by the OpenMolLab macOS app. "
    "All computational design and specificity outputs are predictions (validation='untested') "
    "and do not constitute experimental validation."
)

_SEQ_SOURCE_PROPS = SEQ_SOURCE_PROPS


def _ensure_validation_tag(result: dict[str, Any]) -> dict[str, Any]:
    if "validation" not in result and not (
        isinstance(result.get("evidence"), dict) and "validation" in result["evidence"]
    ):
        result["validation"] = "untested"
    return result


class MCPServer:
    """In-process JSON-RPC 2.0 MCP server bound to a single local OpenMolLab workspace."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir).expanduser().resolve()
        self.store = Store(self.root)
        self.initialized = False

    def _init_store(self) -> Store:
        self.store.initialize()
        return self.store

    def list_tools(self) -> list[dict[str, Any]]:
        tools = core_tool_definitions()
        # Dynamically include Phase 2/3 tools if their modules are registered.
        for extra_builder in _EXTRA_TOOL_BUILDERS:
            tools.extend(extra_builder())
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        args = arguments if arguments is not None else {}
        if not isinstance(args, dict):
            raise ApiError(422, "INVALID_ARGUMENTS", "Tool arguments must be a JSON object")

        if name in _EXTRA_TOOL_HANDLERS:
            return _ensure_validation_tag(_EXTRA_TOOL_HANDLERS[name](self, args))

        if name == "analyze_linregpcr":
            from . import linregpcr
            file_path = args.get("file_path")
            if not isinstance(file_path, str) or not file_path.strip():
                raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Provide the local RDML file path.")
            return linregpcr.analyze(read_bounded(Path(file_path)), args["experiment"], args["run"])

        if name in {"fetch_lims_preview", "package_lims_preview"}:
            from . import conversion_cli
            paths = ("preview_path",) if name == "fetch_lims_preview" else ("preview_path", "archive_path")
            for field in paths:
                if not isinstance(args.get(field), str) or not args[field].strip():
                    raise ApiError(422, "INVALID_LIMS_BRIDGE", f"{field} must name a local file.")
            if name == "fetch_lims_preview":
                return conversion_cli.fetch_lims_preview(args["port"], args["batch"], args["preview_path"])
            return conversion_cli.package_lims_preview(
                args["preview_path"], args["confirmation_sha256"], args["archive_path"]
            )

        if name == "list_projects":
            store = self._init_store()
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

        if name == "create_project":
            store = self._init_store()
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

        if name == "list_sequences":
            store = self._init_store()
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

        if name == "get_sequence":
            store = self._init_store()
            seq_id = str(args["sequence_id"])
            opt_pid: str | None = str(args["project_id"]) if args.get("project_id") is not None else None
            rev = args.get("revision")
            with store.tx() as db:
                return sequences.get_revision(db, seq_id, rev, opt_pid)

        if name == "import_sequence":
            from . import formats

            store = self._init_store()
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

        if name == "design_primers":
            store = self._init_store()
            save_pair_name = args.get("save_pair_name")
            payload = {k: v for k, v in args.items() if k != "save_pair_name"}
            design_body = studio.DirectDesignInput.model_validate(payload)
            rec = constructs.resolve_record(store, design_body)
            params = design_body.parameters.model_copy(update={"target": design_body.target}) if design_body.target else design_body.parameters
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
            return _ensure_validation_tag(result)

        if name == "analyze_thermo":
            thermo_body = thermo.ThermoParams.model_validate(args)
            cap = engines.capabilities()["thermodynamics"]
            if not cap["available"]:
                raise ApiError(503, "THERMODYNAMICS_UNAVAILABLE", "Local Primer3 thermodynamics are unavailable")
            return _ensure_validation_tag(engines.analyze_oligos(thermo_body, expected_engine_version=cap["version"]))

        if name == "simulate_pcr":
            opt_store = self._init_store() if (args.get("project_id") or args.get("sequence_id")) else None
            pcr_body = studio.DirectPCRInput.model_validate(args)
            rec = constructs.resolve_record(opt_store, pcr_body)
            return _ensure_validation_tag(engines.simulate_pcr(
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

        if name == "find_orfs":
            opt_store = self._init_store() if (args.get("project_id") or args.get("sequence_id")) else None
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
            return _ensure_validation_tag(res)

        if name == "analyze_restriction":
            opt_store = self._init_store() if (args.get("project_id") or args.get("sequence_id")) else None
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
            return _ensure_validation_tag(res)

        if name == "multiplex_check":
            mp_body = multiplex.DirectPanelRequest.model_validate(args)
            return _ensure_validation_tag(multiplex.check_direct_panel(mp_body))

        if name == "design_gibson":
            store = self._init_store()
            gib_body = cloning.GibsonInput.model_validate(args)
            return _ensure_validation_tag(cloning.design_gibson(gib_body, store=store))

        if name == "design_golden_gate":
            store = self._init_store()
            gg_body = cloning.GoldenGateInput.model_validate(args)
            return _ensure_validation_tag(cloning.design_golden_gate(gg_body, store=store))

        if name == "design_mutagenesis":
            store = self._init_store()
            mut_body = cloning.MutagenesisInput.model_validate(args)
            return _ensure_validation_tag(cloning.design_mutagenesis(mut_body, store=store))

        if name == "codon_optimize":
            opt_store = self._init_store() if args.get("save_to_project_id") else None
            co_body = codon_opt.CodonOptimizeInput.model_validate(args)
            return _ensure_validation_tag(codon_opt.optimize_codons(co_body, store=opt_store))

        if name == "compose_construct":
            store = self._init_store()
            comp_body = constructs.ComposeInput.model_validate(args)
            return _ensure_validation_tag(constructs.compose_construct(comp_body, store=store))

        if name == "index_reference":
            return _ensure_validation_tag(references.index_reference_sync(self._init_store(), args, run_engine))

        if name == "check_specificity":
            return _ensure_validation_tag(references.check_specificity_sync(self._init_store(), args, run_engine))

        if name == "analyze_qpcr":
            return self._tool_analyze_qpcr(args)

        if name == "analyze_sanger":
            return self._tool_analyze_sanger(args)

        if name == "run_measurement_workflow":
            return self._tool_run_workflow(args)

        raise ApiError(404, "UNKNOWN_TOOL", f"Unknown MCP tool: {name}")

    def _tool_analyze_qpcr(self, args: dict[str, Any]) -> dict[str, Any]:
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

    def _tool_analyze_sanger(self, args: dict[str, Any]) -> dict[str, Any]:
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
            store = self._init_store()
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

    def _tool_run_workflow(self, args: dict[str, Any]) -> dict[str, Any]:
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
        result = terminal_workflow.run(self.root, ns)
        result["validation"] = "not_assessed"
        return result

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
            }
        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if not isinstance(method, str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Missing method"}}

        # Notifications do not receive responses.
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
            chosen_ver = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": "openmollab", "version": __version__},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.list_tools()}}

        if method == "resources/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"resources": mcp_resources.list_resources(self._init_store())},
            }

        if method == "resources/templates/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"resourceTemplates": list(mcp_resources.RESOURCE_TEMPLATES)},
            }

        if method == "resources/read":
            if not isinstance(params, dict) or not isinstance(params.get("uri"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "resources/read requires a string uri"}}
            uri = params["uri"]
            try:
                data = mcp_resources.read_resource(self._init_store(), uri)
                text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]},
                }
            except ApiError as exc:
                code = -32002 if exc.status == 404 else -32602
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": f"{exc.code}: {exc.message}"}}

        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": mcp_resources.list_prompts()}}

        if method == "prompts/get":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "prompts/get requires a prompt name"}}
            try:
                prompt_res = mcp_resources.get_prompt(params["name"], params.get("arguments"))
                return {"jsonrpc": "2.0", "id": req_id, "result": prompt_res}
            except ApiError as exc:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"{exc.code}: {exc.message}"}}

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "tools/call requires a tool name"}}
            tool_name = params["name"]
            tool_args = params.get("arguments")
            try:
                outcome = self.call_tool(tool_name, tool_args)
                text = json.dumps(outcome, ensure_ascii=False, indent=2, allow_nan=False)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text}],
                        "structuredContent": outcome,
                        "isError": False,
                    },
                }
            except ApiError as exc:
                err_obj = {"error": {"code": exc.code, "message": exc.message, "details": exc.details}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except thermo.OptionalEngineUnavailableError as exc:
                err_obj = {"error": {"code": exc.code, "message": str(exc), "details": exc.details}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except ValidationError as exc:
                err_obj = {
                    "error": {
                        "code": "INVALID_PARAMETERS",
                        "message": "Input failed validation",
                        "details": {"fields": [{"location": list(e["loc"]), "message": e["msg"]} for e in exc.errors()[:12]]},
                    }
                }
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except (ValueError, KeyError, OSError, RuntimeError) as exc:
                err_obj = {"error": {"code": "TOOL_EXECUTION_ERROR", "message": str(exc)}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }

        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


# Extension hooks for Phase 2 & 3 modules so tools stay cleanly organized.
_EXTRA_TOOL_BUILDERS: list[Any] = []
_EXTRA_TOOL_HANDLERS: dict[str, Any] = {}


def register_tool(schema_def: dict[str, Any], handler: Any) -> None:
    """Register an additional MCP tool definition and handler."""
    _EXTRA_TOOL_BUILDERS.append(lambda d=schema_def: [d])
    _EXTRA_TOOL_HANDLERS[schema_def["name"]] = handler


def _register_extended_tools() -> None:
    """Register Phase 2, Phase 3, and 0.10.0 deterministic engines as first-class MCP tools."""
    from . import (
        annotations,
        backup,
        crispr,
        elisa_workflow,
        epigenetics,
        evidence_runs,
        formats,
        gel_sizing,
        isothermal,
        lab_excel,
        lab_instruments,
        measurement_workflow,
        melt,
        msa,
        omics_workflow,
        package_crypto,
        primer_workflows,
        rna_regulation,
        sequence_io,
        wetlab,
        workspace_search,
    )

    register_tool(
        {
            "name": "analyze_elisa",
            "description": "Fit a four-parameter logistic calibration to an OD450 CSV. An optional project ID archives the original CSV and frozen results.",
            "inputSchema": make_schema({
                "input_file": {"type": "string", "description": "Local UTF-8 plate CSV path."},
                "project_id": {"type": "string"},
                "label": {"type": "string", "maxLength": 200},
                "instrument": {"type": "string", "maxLength": 200},
            }, ["input_file"]),
        },
        lambda srv, a: elisa_workflow.run(srv.store, elisa_workflow.AnalysisOptions.model_validate(a)),
    )
    register_tool(
        {
            "name": "get_elisa_measurement",
            "description": "Read a project's frozen ELISA result and optionally export the original CSV in base64.",
            "inputSchema": make_schema({
                "project_id": {"type": "string"},
                "run_id": {"type": "string"},
                "include_input": {"type": "boolean", "default": False},
            }, ["project_id", "run_id"]),
        },
        lambda srv, a: elisa_workflow.read_archive(srv._init_store(), elisa_workflow.ReadOptions.model_validate(a)),
    )

    register_tool(
        {
            "name": "analyze_dpcr",
            "description": "Quantify preclassified digital PCR partitions in a local RDML file; optionally archive source and result.",
            "inputSchema": measurement_workflow.PartitionRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.run(
            srv.store, "dpcr", measurement_workflow.PartitionRequest.model_validate(a)
        ),
    )
    register_tool(
        {
            "name": "analyze_gel_image",
            "description": ("Detect lanes and bands in a local PNG, JPEG or TIFF. Options can specify a crop, polarity, "
                            "lane ranges and an explicit ladder. A project ID archives reviewed-quality results."),
            "inputSchema": measurement_workflow.GelRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.run(
            srv.store, "gel", measurement_workflow.GelRequest.model_validate(a)
        ),
    )
    register_tool(
        {
            "name": "analyze_fastq_qc",
            "description": "Stream local FASTQ or FASTQ.gz, check pairing, and report read and base quality. The optional project archive contains QC and original-file digests.",
            "inputSchema": omics_workflow.FastqRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.FastqRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_qc",
            "description": "Import local Matrix Market counts and optional feature/barcode labels, and report unfiltered per-cell and per-feature QC.",
            "inputSchema": omics_workflow.MatrixRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.MatrixRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "align_fastq",
            "description": "Align short FASTQ reads to an explicit local FASTA. Report fragment counts per contig and optionally BED feature.",
            "inputSchema": omics_workflow.FastqAlignmentRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.FastqAlignmentRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_downstream",
            "description": "Filter local single-cell counts, normalize, compute PCA and cluster. Export cells, features and a sparse normalized matrix.",
            "inputSchema": omics_workflow.CellAnalysisRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellAnalysisRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_rna_seq",
            "description": "Splice-align local RNA-seq reads to a FASTA with GTF exon annotations. Export gene counts, coordinate-sorted BAM and CSI index, with optional project archiving.",
            "inputSchema": omics_workflow.RNASeqRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.RNASeqRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "quantify_rna_transcripts",
            "description": "Estimate transcript and gene fragment counts and TPM from local FASTQ, transcriptome FASTA and transcript-to-gene TSV.",
            "inputSchema": omics_workflow.TranscriptQuantRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.TranscriptQuantRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "merge_rna_counts",
            "description": "Merge comparable RNA count reports from a local JSON samples manifest into feature-by-sample count tables.",
            "inputSchema": omics_workflow.CountMergeRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CountMergeRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_bulk_rna_de",
            "description": "Test bulk RNA-seq differential expression from merged counts and metadata using log-expression regression or a negative-binomial count model with optional batch covariates.",
            "inputSchema": omics_workflow.BulkRNARequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.BulkRNARequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_expression",
            "description": "Rank cluster markers or test a pseudobulk condition contrast from local counts, with optional paired-subject and batch adjustment from barcode metadata.",
            "inputSchema": omics_workflow.CellExpressionRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellExpressionRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "count_single_cell_umis",
            "description": "Count gene UMIs in paired barcode/UMI and cDNA FASTQ. Export 10x MEX with optional cell calling, marker-free or controlled ambient RNA correction, and mixed-profile or homotypic doublet candidate scores.",
            "inputSchema": omics_workflow.CellUMIRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellUMIRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "get_measurement_evidence",
            "description": "Read a frozen result. Export archived input bytes or re-export FASTQ, RNA-seq (including BAM) and single-cell analysis files.",
            "inputSchema": measurement_workflow.ReadRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.read(srv.store, measurement_workflow.ReadRequest.model_validate(a)),
    )

    register_tool(
        {
            "name": "synthesis_check",
            "description": "IDT/Twist-style gene synthesis complexity self-check (sliding GC windows, homopolymers, repeats, hairpins, actionable coordinate suggestions).",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "window_bp": {"type": "integer", "minimum": 20, "maximum": 200, "default": 50},
                "gc_window_min": {"type": "number", "default": 25.0},
                "gc_window_max": {"type": "number", "default": 70.0},
                "max_homopolymer_gc": {"type": "integer", "default": 5},
                "max_homopolymer_at": {"type": "integer", "default": 7},
                "min_direct_repeat_bp": {"type": "integer", "default": 15},
                "min_inverted_repeat_bp": {"type": "integer", "default": 12},
                "check_hairpins": {"type": "boolean", "default": True},
            }),
        },
        lambda srv, a: codon_opt.check_synthesis_complexity(
            constructs.resolve_record(srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None, codon_opt.SynthesisCheckInput.model_validate(a))["sequence"],
            window_bp=int(a.get("window_bp", 50)),
            gc_window_min=float(a.get("gc_window_min", 25.0)),
            gc_window_max=float(a.get("gc_window_max", 70.0)),
            max_homopolymer_gc=int(a.get("max_homopolymer_gc", 5)),
            max_homopolymer_at=int(a.get("max_homopolymer_at", 7)),
            min_direct_repeat_bp=int(a.get("min_direct_repeat_bp", 15)),
            min_inverted_repeat_bp=int(a.get("min_inverted_repeat_bp", 12)),
            check_hairpins=bool(a.get("check_hairpins", True)),
        ),
    )

    register_tool(
        {
            "name": "design_crispr",
            "description": "Design SpCas9 (NGG), SaCas9 (NNGRRT), or Cas12a (TTTV) gRNAs with Pol III filter, hairpin/scaffold check, cloning oligo pairs, and optional local BLAST+ off-target screen.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "nuclease": {"type": "string", "enum": ["SpCas9", "SaCas9", "Cas12a"], "default": "SpCas9"},
                "tracr_rna": {"type": "string", "enum": ["Chen2013", "Hsu2013"], "default": "Chen2013"},
                "onnx_model_path": {"type": "string"},
                "spacer_length": {"type": "integer", "minimum": 19, "maximum": 23},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "filter_pol3_terminator": {"type": "boolean", "default": True},
                "min_gc_percent": {"type": "number", "default": 25.0},
                "max_gc_percent": {"type": "number", "default": 80.0},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 200, "default": 25},
                "vector_preset": {"type": "string", "enum": ["px330_bbsi", "lenticrispr_bsmbi", "cas12a_bbsi", "custom"], "default": "px330_bbsi"},
                "custom_overhang_top": {"type": "string", "default": ""},
                "custom_overhang_bottom": {"type": "string", "default": ""},
                "prepend_g_for_u6": {"type": "boolean"},
                "reference_release_id": {"type": "string"},
                "off_target_top_k": {"type": "integer", "default": 10},
                "max_off_target_mismatches": {"type": "integer", "default": 3},
            }),
        },
        lambda srv, a: crispr.design_crispr_guides(
            crispr.CrisprDesignInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("reference_release_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "wetlab_pcr_mix",
            "description": "Calculate Q5/Phusion HF/GC/Taq/KAPA HiFi/PrimeSTAR GXL PCR annealing Tm, kinetics, extension time, thermocycler protocol, and N+1 master mix pipetting table.",
            "inputSchema": make_schema({
                "polymerase": {"type": "string", "enum": ["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"], "default": "Q5"},
                "forward_primer": {"type": "string"},
                "reverse_primer": {"type": "string"},
                "forward_tm_c": {"type": "number"},
                "reverse_tm_c": {"type": "number"},
                "amplicon_length_bp": {"type": "integer", "default": 1000},
                "reaction_volume_ul": {"type": "number", "default": 25.0},
                "reaction_count": {"type": "integer", "default": 1},
                "extra_reactions": {"type": "number", "default": 1.0},
                "primer_stock_um": {"type": "number", "default": 10.0},
                "primer_final_um": {"type": "number"},
                "template_volume_ul": {"type": "number", "default": 1.0},
                "cycles": {"type": "integer", "default": 30},
                "include_gc_enhancer": {"type": "boolean", "default": False},
                "dmso_percent": {"type": "number", "default": 0.0},
                "betaine_m": {"type": "number", "default": 0.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_pcr_mix(wetlab.PCRMixInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "wetlab_assembly_mix",
            "description": "Calculate Gibson or Golden Gate vector/insert molar ratios, pmol, required ng, and µL pipetting volumes.",
            "inputSchema": make_schema({
                "method": {"type": "string", "enum": ["gibson", "golden_gate"], "default": "gibson"},
                "vector_name": {"type": "string", "default": "Vector"},
                "vector_length_bp": {"type": "integer"},
                "vector_conc_ng_ul": {"type": "number"},
                "vector_mass_ng": {"type": "number", "default": 50.0},
                "inserts": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                "total_volume_ul": {"type": "number", "default": 20.0},
                "golden_gate_enzyme": {"type": "string", "default": "BsaI-HFv2"},
            }, required=["vector_length_bp", "vector_conc_ng_ul", "inserts"]),
        },
        lambda _srv, a: wetlab.calculate_assembly_mix(wetlab.AssemblyMixInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "wetlab_oligos",
            "description": "Calculate oligo resuspension buffer volumes (nmol -> 100 µM stock), working dilutions, and vendor order sheet CSV/TSV.",
            "inputSchema": make_schema({
                "oligos": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                "target_stock_um": {"type": "number", "default": 100.0},
                "working_stock_um": {"type": "number", "default": 10.0},
                "working_volume_ul": {"type": "number", "default": 100.0},
                "vendor_format": {"type": "string", "enum": ["generic", "idt", "genscript"], "default": "generic"},
            }, required=["oligos"]),
        },
        lambda _srv, a: wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "align_sequences",
            "description": "Align local DNA or protein sequences; optionally return aligned FASTA or Clustal text. Run MSA (auto-detecting local MAFFT/MUSCLE v5 or UPGMA progressive+iterative fallback), reporting consensus, conserved blocks, and variant sites.",
            "inputSchema": make_schema({
                "sequences": {"type": "array", "minItems": 2, "maxItems": 64, "items": {"type": "object"}},
                "engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "molecule_type": {"type": "string", "enum": ["dna", "protein"], "default": "dna"},
                "alignment_format": {"type": "string", "enum": ["fasta", "clustal"]},
                "min_block_bp": {"type": "integer", "default": 18},
                "min_conservation": {"type": "number", "default": 1.0},
            }, required=["sequences"]),
        },
        lambda srv, a: msa.align_multiple_sequences(
            msa.MSAInput.model_validate(a),
            store=srv._init_store() if any(s.get("project_id") for s in a.get("sequences", [])) else None,
        ),
    )

    register_tool(
        {
            "name": "design_conserved_primers",
            "description": "Run local MSA (MAFFT/MUSCLE/UPGMA) and design universal Primer3 primers strictly inside conserved blocks, verified across every input sequence.",
            "inputSchema": make_schema({
                "sequences": {"type": "array", "minItems": 2, "maxItems": 64, "items": {"type": "object"}},
                "engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "min_block_bp": {"type": "integer", "default": 18},
                "min_conservation": {"type": "number", "default": 1.0},
                "parameters": {"type": "object"},
            }, required=["sequences"]),
        },
        lambda srv, a: msa.design_conserved_primers(
            msa.MSAPrimerInput.model_validate(a),
            store=srv._init_store() if any(s.get("project_id") for s in a.get("sequences", [])) else None,
        ),
    )

    register_tool(
        {
            "name": "assemble_sanger_reads",
            "description": "Mott quality-trim and align multiple forward/reverse Sanger reads against a reference construct, building a consensus, strand coverage map (0x / single-strand / bidirectional >=2x), and CDS-annotated variant table.",
            "inputSchema": make_schema({
                "project_id": {"type": "string"},
                "sequence_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "start": {"type": "integer", "minimum": 0, "default": 0},
                "end": {"type": "integer", "minimum": 1},
                "reads": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"type": "object"}},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "min_aligned_bases": {"type": "integer", "default": 15},
                "genetic_code": {"type": "integer", "default": 1},
            }, required=["project_id", "sequence_id", "reads"]),
        },
        lambda srv, a: _mcp_assemble_sanger(srv, a),
    )

    register_tool(
        {
            "name": "preview_excel",
            "description": "Safely preview sheets, headers, column hints, and first 15 rows of a local values-only .xlsx file without executing formulas.",
            "inputSchema": make_schema({
                "file_path": {"type": "string"},
                "sheet": {"type": "string"},
                "header_row": {"type": "integer", "minimum": 1},
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
            }, required=["file_path"]),
        },
        lambda _srv, a: lab_excel.preview_qpcr_xlsx(
            read_bounded(_require_path_arg(a), lab_excel.MAX_WORKBOOK_BYTES),
            sheet=a.get("sheet"),
            header_row=a.get("header_row"),
            max_rows=int(a.get("max_rows", 15)),
        ),
    )

    register_tool(
        {
            "name": "preview_rdml",
            "description": "Inspect experiments, runs, observed sample IDs, and target assays in a local RDML 1.2–1.4 file.",
            "inputSchema": make_schema({
                "file_path": {"type": "string"},
            }, required=["file_path"]),
        },
        lambda _srv, a: lab_instruments.inspect_rdml(
            read_bounded(_require_path_arg(a), lab_instruments.MAX_SOURCE)
        ),
    )

    # 0.10.0 modern algorithmic engines & professional primer workflows
    register_tool(
        {
            "name": "optimize_multiplex_panel",
            "description": "Optimize a large-scale multiplex PCR panel (2–100 targets) via SADDLE simulated annealing with optional multi-pool splitting.",
            "inputSchema": make_schema({
                "targets": {"type": "array", "minItems": 2, "maxItems": 100, "items": {"type": "object"}},
                "candidates_per_target": {"type": "integer", "default": 8},
                "pool_count": {"type": "integer", "minimum": 1, "maximum": 8, "default": 1},
                "target_tm_c": {"type": "number", "default": 60.0},
                "product_min": {"type": "integer", "default": 80},
                "product_max": {"type": "integer", "default": 350},
                "conditions": {"type": "object"},
                "sa_iterations": {"type": "integer", "default": 1500},
                "seed": {"type": "integer", "default": 42},
            }, required=["targets"]),
        },
        lambda srv, a: multiplex.optimize_multiplex_panel(
            multiplex.SaddleOptimizeRequest.model_validate(a),
            store=srv._init_store() if any(t.get("project_id") for t in a.get("targets", [])) else None,
        ),
    )

    register_tool(
        {
            "name": "design_tiled_multiplex",
            "description": "Design a PrimalScheme-style tiled multiplex amplicon panel across a long sequence with multi-pool splitting and SADDLE optimization.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "amplicon_size_bp": {"type": "integer", "default": 400},
                "min_overlap_bp": {"type": "integer", "default": 50},
                "pool_count": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
                "region_start": {"type": "integer", "minimum": 0},
                "region_end": {"type": "integer", "minimum": 1},
                "candidates_per_tile": {"type": "integer", "default": 6},
                "target_tm_c": {"type": "number", "default": 60.0},
                "conditions": {"type": "object"},
                "sa_iterations": {"type": "integer", "default": 1200},
                "seed": {"type": "integer", "default": 42},
            }),
        },
        lambda srv, a: multiplex.design_tiled_multiplex_panel(
            multiplex.TiledPanelRequest.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "optimize_golden_gate_overhangs",
            "description": "Select an optimal high-fidelity 4-nt Golden Gate overhang set (2–30 junctions) using Pryor et al. (2020) 256x256 empirical T4 ligation matrices.",
            "inputSchema": make_schema({
                "enzyme": {"type": "string", "enum": ["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI"], "default": "BsaI"},
                "count": {"type": "integer", "minimum": 2, "maximum": 30, "default": 6},
                "fixed_overhangs": {"type": "array", "items": {"type": "string"}},
                "avoid_overhangs": {"type": "array", "items": {"type": "string"}},
                "seed": {"type": "integer", "default": 42},
            }),
        },
        lambda _srv, a: cloning.optimize_gg_overhangs(cloning.GoldenGateOverhangSetInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "analyze_template_structure",
            "description": "Predict stable local secondary structures (hairpins) on a template sequence and output Primer3 exclusion intervals.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "window_bp": {"type": "integer", "default": 60},
                "step_bp": {"type": "integer", "default": 15},
                "temperature_c": {"type": "number", "default": 55.0},
                "dg_threshold_kcal_mol": {"type": "number", "default": -4.5},
                "tm_threshold_c": {"type": "number", "default": 55.0},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.analyze_template_structure(
            primer_workflows.TemplateStructureInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_degenerate_primers",
            "description": "Design degenerate primers from IUPAC DNA, protein back-translation, or MSA consensus with strict degeneracy & 3'-end anchor constraints and exact variant Tm range.",
            "inputSchema": make_schema({
                "iupac_sequence": {"type": "string"},
                "protein_sequence": {"type": "string"},
                "sequences": {"type": "array", "items": {"type": "object"}},
                "msa_engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "genetic_code": {"type": "integer", "default": 1},
                "primer_min_bp": {"type": "integer", "default": 18},
                "primer_max_bp": {"type": "integer", "default": 24},
                "max_degeneracy": {"type": "integer", "default": 64},
                "three_prime_exact_bp": {"type": "integer", "default": 5},
                "max_three_prime_degeneracy": {"type": "integer", "default": 1},
                "target_tm_c": {"type": "number", "default": 58.0},
                "product_min": {"type": "integer", "default": 80},
                "product_max": {"type": "integer", "default": 800},
                "max_candidates": {"type": "integer", "default": 10},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_degenerate_primers(
            primer_workflows.DegeneratePrimerInput.model_validate(a),
            store=srv._init_store() if any(s.get("project_id") for s in (a.get("sequences") or [])) else None,
        ),
    )

    register_tool(
        {
            "name": "design_primer_walking",
            "description": "Design full-coverage Sanger sequencing walking primers across linear or circular constructs with coverage map and order CSV.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "read_length_bp": {"type": "integer", "default": 600},
                "overlap_bp": {"type": "integer", "default": 100},
                "primer_offset_bp": {"type": "integer", "default": 40},
                "strand_mode": {"type": "string", "enum": ["forward", "reverse", "both"], "default": "both"},
                "region_start": {"type": "integer", "minimum": 0},
                "region_end": {"type": "integer", "minimum": 1},
                "target_tm_c": {"type": "number", "default": 58.0},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_sequencing_walking(
            primer_workflows.PrimerWalkingInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_nested_pcr",
            "description": "Design coordinated outer + inner nested or semi-nested PCR primer sets with strict coordinate nesting and cross-dimer checks.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["nested", "semi_nested_forward", "semi_nested_reverse"], "default": "nested"},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "outer_product_min": {"type": "integer", "default": 350},
                "outer_product_max": {"type": "integer", "default": 1000},
                "inner_product_min": {"type": "integer", "default": 100},
                "inner_product_max": {"type": "integer", "default": 300},
                "min_nesting_margin_bp": {"type": "integer", "default": 20},
                "target_tm_c": {"type": "number", "default": 60.0},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_nested_pcr(
            primer_workflows.NestedPCRInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_snp_genotyping",
            "description": "Design SNP flanking primers (avoiding all supplied SNP coordinates) and allele-specific ARMS-PCR primers with optional -2/-3 destabilizing mismatch.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "snps": {"type": "array", "minItems": 1, "maxItems": 64, "items": {"type": "object"}},
                "primary_snp_index": {"type": "integer", "default": 0},
                "mode": {"type": "string", "enum": ["flanking", "allele_specific", "both"], "default": "both"},
                "destabilizing_mismatch": {"type": "string", "enum": ["none", "penultimate_2", "antepenultimate_3", "auto"], "default": "auto"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "product_min": {"type": "integer", "default": 100},
                "product_max": {"type": "integer", "default": 350},
                "conditions": {"type": "object"},
            }, required=["snps"]),
        },
        lambda srv, a: primer_workflows.design_snp_genotyping(
            primer_workflows.SNPGenotypingInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_homology_masked_primers",
            "description": "Mask homologous template intervals using local BLAST+ against a reference panel before running Primer3 design.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "reference_release_id": {"type": "string", "minLength": 1},
                "min_identity_percent": {"type": "number", "default": 80.0},
                "min_hit_length_bp": {"type": "integer", "default": 25},
                "exclude_self_exact": {"type": "boolean", "default": True},
                "flank_pad_bp": {"type": "integer", "default": 5},
                "parameters": {"type": "object"},
            }, required=["reference_release_id"]),
        },
        lambda srv, a: primer_workflows.design_homology_masked_primers(
            primer_workflows.HomologyMaskedDesignInput.model_validate(a),
            store=srv._init_store(),
        ),
    )

    register_tool(
        {
            "name": "evaluate_manual_primer",
            "description": "Real-time manual primer evaluator returning polymerase Tm, hairpin/dimer, in-template false priming sites (<=5 mismatches), and 0–100 composite quality score.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "start": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 8, "maximum": 80, "default": 20},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "partner_sequence": {"type": "string"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
                "conditions": {"type": "object"},
                "temperature_c": {"type": "number", "default": 37.0},
            }, required=["start"]),
        },
        lambda srv, a: primer_workflows.evaluate_manual_primer(
            primer_workflows.ManualPrimerEvalInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "optimize_manual_primer",
            "description": "Deterministic 2-stage local search around a primer start/length to automatically select the highest-scoring primer (0–100 score, polymerase Tm, hairpin/dimer, and <=5 mm false-priming verified).",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "start": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 8, "maximum": 80, "default": 20},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "search_radius_bp": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30},
                "min_length": {"type": "integer", "minimum": 12, "maximum": 45, "default": 18},
                "max_length": {"type": "integer", "minimum": 15, "maximum": 60, "default": 26},
                "partner_sequence": {"type": "string"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
                "conditions": {"type": "object"},
                "temperature_c": {"type": "number", "default": 37.0},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            }, required=["start"]),
        },
        lambda srv, a: primer_workflows.optimize_manual_primer(
            primer_workflows.ManualPrimerOptimizeInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "match_partner_primer",
            "description": "Lock a single existing/literature primer and design compatible partner primers on a template with false-priming screening.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "locked_sequence": {"type": "string", "minLength": 8, "maxLength": 60},
                "locked_side": {"type": "string", "enum": ["forward", "reverse"], "default": "forward"},
                "parameters": {"type": "object"},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
            }, required=["locked_sequence"]),
        },
        lambda srv, a: primer_workflows.match_partner_primer(
            primer_workflows.MatchPartnerInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "archive_sanger_assembly",
            "description": "Assemble multiple Sanger reads against a project construct and immutably archive the assembly into evidence_runs (kind='sanger_assembly') for RUO report embedding.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "sequence_id": {"type": "string", "minLength": 1},
                "revision": {"type": "integer", "minimum": 1},
                "start": {"type": "integer", "minimum": 0, "default": 0},
                "end": {"type": "integer", "minimum": 1},
                "reads": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"type": "object"}},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "label": {"type": "string", "default": ""},
                "saved_pair_id": {"type": "string"},
                "instrument": {"type": "string", "default": ""},
            }, required=["project_id", "sequence_id", "reads"]),
        },
        lambda srv, a: evidence_runs.archive_sanger_assembly_run(
            srv._init_store(),
            str(a["project_id"]),
            evidence_runs.SangerAssemblyArchiveInput.model_validate({k: v for k, v in a.items() if k != "project_id"}),
        ),
    )

    # Milestone M1 extensions: feature CRUD, auto-annotate, restriction cloning, protein biophysics, multi-format export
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
        lambda srv, a: _mcp_auto_annotate(srv, a, annotations),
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
        lambda srv, a: _mcp_manage_features(srv, a, annotations, formats),
    )

    register_tool(
        {
            "name": "design_restriction_cloning",
            "description": "Traditional double-digest restriction-ligation cloning wizard: screens compatible non-internal enzymes, adds 5' recognition sites and protective clamps, verifies reading-frame alignment with vector CDS, and flags single-enzyme / compatible-end self-ligation risks.",
            "inputSchema": make_schema({
                "vector": {"type": "object"},
                "insert": {"type": "object"},
                "circular": {"type": "boolean", "default": True},
                "enzyme_5p": {"type": "string"},
                "enzyme_3p": {"type": "string"},
                "candidate_enzymes": {"type": "array", "items": {"type": "string"}},
                "mcs_start": {"type": "integer", "minimum": 0},
                "mcs_end": {"type": "integer", "minimum": 1},
                "vector_cds_start": {"type": "integer", "minimum": 0},
                "vector_cds_end": {"type": "integer", "minimum": 1},
                "insert_cds_offset": {"type": "integer", "minimum": 0, "default": 0},
                "auto_fix_frame": {"type": "boolean", "default": False},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "target_anneal_tm_c": {"type": "number", "default": 60.0},
                "conditions": {"type": "object"},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }, required=["vector", "insert"]),
        },
        lambda srv, a: cloning.design_restriction_cloning(
            cloning.RestrictionCloningInput.model_validate(a),
            store=srv._init_store(),
        ),
    )

    register_tool(
        {
            "name": "analyze_protein",
            "description": "Compute Biopython ProtParam physicochemical properties (MW Da/kDa, pI, 280 nm reduced/oxidized extinction coefficients, A280 0.1%, GRAVY, instability index, AA composition, and virtual SDS-PAGE Rf) for an amino-acid sequence or translated DNA CDS.",
            "inputSchema": make_schema({
                "protein_sequence": {"type": "string"},
                "project_id": {"type": "string"},
                "sequence_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "sequence": {"type": "string"},
                "start": {"type": "integer", "minimum": 0},
                "end": {"type": "integer", "minimum": 1},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "ph": {"type": "number", "minimum": 1.0, "maximum": 14.0, "default": 7.4},
                "name": {"type": "string"},
            }),
        },
        lambda srv, a: orfs_restriction.analyze_protein_from_input(
            orfs_restriction.ProteinPropertiesInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    # Milestone M2 extensions: CRISPR Sanger ICE/TIDE deconvolution, SG melt + theory Tm, construct lineage, wet-lab plate layouts
    register_tool(
        {
            "name": "analyze_crispr_sanger_edit",
            "description": "Offline CRISPR Sanger editing efficiency deconvolution (ICE/TIDE NNLS) from paired wild-type control and edited .ab1 traces (accepts local file paths or base64).",
            "inputSchema": make_schema({
                "control_file_path": {"type": "string", "description": "Local path to wild-type control .ab1 file."},
                "control_ab1_base64": {"type": "string", "description": "Base64-encoded wild-type control .ab1 bytes."},
                "edited_file_path": {"type": "string", "description": "Local path to CRISPR-edited .ab1 file."},
                "edited_ab1_base64": {"type": "string", "description": "Base64-encoded edited .ab1 bytes."},
                "guide_sequence": {"type": "string", "minLength": 17, "maxLength": 25},
                "cut_offset_from_3p": {"type": "integer", "minimum": 0, "maximum": 12, "default": 3},
                "max_indel_bp": {"type": "integer", "minimum": 3, "maximum": 30, "default": 15},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "alignment_window_bp": {"type": "integer", "default": 40},
                "decomposition_window_bp": {"type": "integer", "default": 80},
            }, required=["guide_sequence"]),
        },
        lambda _srv, a: _mcp_crispr_sanger_edit(a),
    )

    register_tool(
        {
            "name": "analyze_qpcr_melt",
            "description": "Summarize qPCR melt curves with raw negative slope, optional Savitzky-Golay smoothing & baseline correction, and side-by-side theoretical amplicon Tm comparison.",
            "inputSchema": make_schema({
                "file_path": {"type": "string", "description": "Optional local JSON file matching MeltInput."},
                "curves": {"type": "array", "items": {"type": "object"}},
                "minimum_peak_height": {"type": "number", "default": 0},
                "enable_smoothing": {"type": "boolean", "default": False},
                "sg_window": {"type": "integer", "minimum": 5, "maximum": 31, "default": 7},
                "sg_polyorder": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
                "baseline_correction": {"type": "boolean", "default": False},
                "sort_by_temperature": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in temperature sorting for raw instrument melt exports with minor temperature reversals.",
                },
                "expected_amplicon_sequence": {"type": "string"},
                "expected_amplicon_conditions": {"type": "object"},
            }),
        },
        lambda _srv, a: _mcp_analyze_melt(a, melt),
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
            "name": "generate_wetlab_plate_layout",
            "description": "Generate 96/384-well reaction plate SVG map, spreadsheet-safe CSV, Opentrons-style liquid-handling transfer CSV, and printable thermocycler protocol card.",
            "inputSchema": make_schema({
                "title": {"type": "string", "default": "OpenMolLab Reaction Plate"},
                "plate_format": {"type": "string", "enum": ["96", "384"], "default": "96"},
                "fill_order": {"type": "string", "enum": ["row", "column"], "default": "row"},
                "samples": {"type": "array", "minItems": 1, "maxItems": 384, "items": {"type": "object"}},
                "master_mix_source_slot": {"type": "string", "default": "1"},
                "template_source_slot": {"type": "string", "default": "2"},
                "dest_plate_slot": {"type": "string", "default": "3"},
                "polymerase": {"type": "string", "enum": ["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"], "default": "Q5"},
                "anneal_tm_c": {"type": "number", "default": 62.0},
                "amplicon_length_bp": {"type": "integer", "default": 1000},
                "cycles": {"type": "integer", "default": 30},
                "reaction_volume_ul": {"type": "number", "default": 25.0},
            }, required=["samples"]),
        },
        lambda _srv, a: wetlab.generate_plate_layout(wetlab.PlateLayoutInput.model_validate(a)),
    )

    # Milestone M3 extensions: Sequence Diff & Cross-Project Global Search
    register_tool(
        {
            "name": "diff_sequences",
            "description": "Compare any two DNA sequences or two revisions of the same sequence, reporting nucleotide substitutions/indels, alignment blocks, and spliced-CDS amino-acid consequences.",
            "inputSchema": make_schema({
                "left": {"type": "object", "description": "SequenceSource ({project_id, sequence_id, revision} or {sequence, format, name})."},
                "right": {"type": "object", "description": "SequenceSource ({project_id, sequence_id, revision} or {sequence, format, name})."},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "block_width": {"type": "integer", "minimum": 20, "maximum": 120, "default": 60},
                "max_blocks": {"type": "integer", "minimum": 10, "maximum": 2000, "default": 250},
            }, required=["left", "right"]),
        },
        lambda srv, a: workspace_search.diff_sequences(
            workspace_search.SequenceDiffInput.model_validate(a),
            store=srv._init_store(),
        ),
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
            srv._init_store(),
            str(a["query"]),
            project_id=a.get("project_id"),
            entity_types=a.get("entity_types"),
            include_archived=bool(a.get("include_archived", False)),
            limit=int(a.get("limit", 80)),
        ),
    )

    # Milestone M4: Read-only AI Design Proposal deterministic preview (human approves in UI or CLI)
    from . import ai_proposals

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

    # Milestone M6: Whole-Plasmid Nanopore Verification, Universal Primers / Classic Vector Presets, Isoform RT-PCR
    from . import isoform_pcr, presets, whole_plasmid

    register_tool(
        {
            "name": "verify_whole_plasmid",
            "description": (
                "Verify a Nanopore / Plasmidsaurus whole-plasmid consensus (.fasta/.fastq via text, base64, or local file_path) "
                "against an expected plasmid construct with circular origin normalization, homopolymer/SV detection, and CDS impact."
            ),
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "consensus_text": {"type": "string", "description": "Inline FASTA, FASTQ, or raw DNA consensus string."},
                "consensus_base64": {"type": "string", "description": "Base64-encoded FASTA/FASTQ consensus payload."},
                "consensus_file_path": {"type": "string", "description": "Path to a local .fasta/.fastq consensus file."},
                "input_format": {"type": "string", "enum": ["auto", "fasta", "fastq", "raw"], "default": "auto"},
                "consensus_name": {"type": "string"},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "low_quality_phred": {"type": "integer", "minimum": 5, "maximum": 45, "default": 20},
                "sv_min_bp": {"type": "integer", "minimum": 15, "maximum": 500, "default": 30},
            }),
        },
        lambda srv, a: _mcp_verify_whole_plasmid(srv, a, whole_plasmid),
    )

    register_tool(
        {
            "name": "archive_whole_plasmid",
            "description": (
                "Verify a whole-plasmid long-read consensus against a project sequence and immutably archive the result "
                "into evidence_runs (kind='whole_plasmid') for frozen RUO report embedding."
            ),
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "sequence_id": {"type": "string", "minLength": 1},
                "revision": {"type": "integer", "minimum": 1},
                "consensus_text": {"type": "string"},
                "consensus_base64": {"type": "string"},
                "consensus_file_path": {"type": "string"},
                "input_format": {"type": "string", "enum": ["auto", "fasta", "fastq", "raw"], "default": "auto"},
                "consensus_name": {"type": "string"},
                "label": {"type": "string", "default": ""},
                "saved_pair_id": {"type": "string"},
                "instrument": {"type": "string", "default": "Nanopore"},
            }, required=["project_id", "sequence_id"]),
        },
        lambda srv, a: _mcp_archive_whole_plasmid(srv, a, evidence_runs, whole_plasmid),
    )

    register_tool(
        {
            "name": "list_universal_primers",
            "description": "List the built-in curated library of standard universal Sanger sequencing primers (M13F/R, T7, T7-Term, SP6, CMV-F, BGH-R, U6-F, EF1a-F, SV40-pA-R, etc.).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: presets.api_list_universal_primers(),
    )

    register_tool(
        {
            "name": "match_universal_primers",
            "description": "Match available off-the-shelf laboratory universal sequencing primers against a project or inline DNA sequence with uniqueness checks and predicted read coverage.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "max_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 1},
                "three_prime_exact_bp": {"type": "integer", "minimum": 0, "maximum": 12, "default": 6},
                "read_length_bp": {"type": "integer", "minimum": 150, "maximum": 1500, "default": 750},
                "read_start_offset_bp": {"type": "integer", "minimum": 0, "maximum": 150, "default": 35},
                "unique_only": {"type": "boolean", "default": False},
                "categories": {"type": "array", "items": {"type": "string", "enum": ["bacterial", "mammalian", "viral_crispr", "tag_reporter"]}},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: presets.match_universal_primers(
            presets.UniversalPrimerMatchInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "list_preset_vectors",
            "description": "List bundled classic reference plasmid vectors (pUC19, pET-28a(+), pcDNA3.1(+), pU6-EF1a-CRISPR).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: presets.list_preset_vectors_summary(),
    )

    register_tool(
        {
            "name": "import_preset_vector",
            "description": "Import one of the bundled annotated reference plasmid vectors into an active local project.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "vector_id": {"type": "string", "minLength": 1},
                "name": {"type": "string"},
            }, required=["project_id", "vector_id"]),
        },
        lambda srv, a: presets.import_preset_vector(
            srv._init_store(),
            str(a["project_id"]),
            str(a["vector_id"]),
            name_override=a.get("name"),
        ),
    )

    register_tool(
        {
            "name": "design_isoform_rt_pcr",
            "description": (
                "Design isoform-specific (unique exon/splice junction with cross-amplification check) or "
                "multi-isoform size-discriminating (single shared primer pair + virtual agarose gel) RT-PCR primers."
            ),
            "inputSchema": make_schema({
                "isoforms": {"type": "array", "minItems": 2, "maxItems": 12, "items": {"type": "object"}},
                "mode": {"type": "string", "enum": ["specific", "discriminating"], "default": "specific"},
                "target_isoform_index": {"type": "integer", "minimum": 0, "default": 0},
                "product_min": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 80},
                "product_max": {"type": "integer", "minimum": 60, "maximum": 8000, "default": 700},
                "min_size_difference_bp": {"type": "integer", "minimum": 15, "maximum": 2000, "default": 40},
                "target_tm_c": {"type": "number", "minimum": 48.0, "maximum": 74.0, "default": 60.0},
                "max_off_target_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 2},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                "gel_agarose_percent": {"type": "number", "minimum": 0.7, "maximum": 4.0, "default": 2.0},
                "conditions": {"type": "object"},
            }, required=["isoforms"]),
        },
        lambda srv, a: isoform_pcr.design_isoform_rt_pcr(
            isoform_pcr.IsoformPCRInput.model_validate(a),
            store=srv._init_store(),
        ),
    )

    # --- Milestone M7: Epigenetics (CpG / BSP / MSP), Isothermal (LAMP / RPA), RNA Regulation ---

    register_tool(
        {
            "name": "detect_cpg_islands",
            "description": "Detect CpG islands using the classic Gardiner-Garden & Frommer (1987) sliding-window algorithm.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "min_length_bp": {"type": "integer", "minimum": 50, "default": 200},
                "min_gc_percent": {"type": "number", "minimum": 30.0, "maximum": 85.0, "default": 50.0},
                "min_obs_exp_cpg": {"type": "number", "minimum": 0.2, "maximum": 1.5, "default": 0.60},
                "window_bp": {"type": "integer", "minimum": 50, "default": 100},
                "step_bp": {"type": "integer", "minimum": 1, "default": 1},
            }),
        },
        lambda srv, a: epigenetics.detect_cpg_islands(
            epigenetics.CpGIslandInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "bisulfite_convert",
            "description": "Simulate sodium bisulfite conversion on sense and/or antisense strands (methylated vs unmethylated templates).",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "strand": {"type": "string", "enum": ["both", "sense", "antisense"], "default": "both"},
            }),
        },
        lambda srv, a: epigenetics.simulate_bisulfite_conversion(
            epigenetics.BisulfiteConvertInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_bisulfite_primers",
            "description": "Design BSP (CpG-free with converted non-CpG T/A) or MSP (matched M/U pairs anchored on 3' CpG sites) bisulfite PCR primers.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["bsp", "msp"], "default": "bsp"},
                "strand": {"type": "string", "enum": ["sense", "antisense"], "default": "sense"},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "product_min": {"type": "integer", "default": 120},
                "product_max": {"type": "integer", "default": 380},
                "target_tm_c": {"type": "number", "default": 58.0},
                "min_non_cpg_c_converted": {"type": "integer", "default": 3},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: epigenetics.design_bisulfite_primers(
            epigenetics.BisulfitePrimerInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_lamp_primers",
            "description": "Design 6-region LAMP primer sets (F3, B3, FIP, BIP + optional LF/LB loop primers) with Notomi geometry, Tm gradient, terminal ΔG, and cross-dimer checks.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "include_loop_primers": {"type": "boolean", "default": True},
                "fip_bip_linker": {"type": "string", "enum": ["", "TTTT"], "default": ""},
                "amplicon_min_bp": {"type": "integer", "default": 120},
                "amplicon_max_bp": {"type": "integer", "default": 200},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: isothermal.design_lamp_primers(
            isothermal.LampDesignInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_rpa_primers",
            "description": "Design 30–35 nt RPA long primers (100–500 bp amplicons) with palindrome/homopolymer/hairpin filtering and optional 46–52 nt internal exo probe.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "product_min": {"type": "integer", "default": 100},
                "product_max": {"type": "integer", "default": 500},
                "primer_min_bp": {"type": "integer", "default": 30},
                "primer_max_bp": {"type": "integer", "default": 35},
                "include_exo_probe": {"type": "boolean", "default": True},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: isothermal.design_rpa_primers(
            isothermal.RpaDesignInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "evaluate_translation_initiation",
            "description": "Estimate prokaryotic RBS strength (16S anti-SD hybridization ΔG + spacing + TIR folding ΔG) and/or eukaryotic Kozak consensus score.",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["both", "rbs", "kozak"], "default": "both"},
                "start_codon_index": {"type": "integer", "minimum": 0},
                "scan_all_starts": {"type": "boolean", "default": False},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: rna_regulation.evaluate_translation_initiation(
            rna_regulation.TranslationInitInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "qc_ivt_mrna_template",
            "description": "Quality-check IVT mRNA DNA templates (T7 +1/+2/+3 initiation, Poly(A) tail & segmented linker, flush Type IIS linearization sites, and uridine U% statistics).",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "capping_strategy": {"type": "string", "enum": ["auto", "cleancap_ag", "canonical_ggg"], "default": "auto"},
                "min_poly_a_bp": {"type": "integer", "default": 80},
                "max_uninterrupted_poly_a_bp": {"type": "integer", "default": 60},
            }),
        },
        lambda srv, a: rna_regulation.qc_ivt_mrna_template(
            rna_regulation.IvtMrnaQcInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )

    register_tool(
        {
            "name": "design_sirna_shrna",
            "description": "Design 19/21-nt siRNA & shRNA targets (Reynolds + Ui-Tei + 5' ΔΔG asymmetry + Pol III filter + optional local BLAST+ off-target + pLKO.1/pSUPER cloning oligos).",
            "inputSchema": make_schema({
                **_SEQ_SOURCE_PROPS,
                "target_length": {"type": "integer", "enum": [19, 21], "default": 19},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "min_gc_percent": {"type": "number", "default": 30.0},
                "max_gc_percent": {"type": "number", "default": 52.0},
                "filter_pol3_terminator": {"type": "boolean", "default": True},
                "vector_preset": {"type": "string", "enum": ["plko1_agei_ecori", "psuper_bglii_hindiii", "custom"], "default": "plko1_agei_ecori"},
                "loop_sequence": {"type": "string"},
                "reference_release_id": {"type": "string"},
                "max_candidates": {"type": "integer", "default": 15},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: rna_regulation.design_sirna_shrna(
            rna_regulation.SiRnaDesignInput.model_validate(a),
            store=srv._init_store() if (a.get("project_id") or a.get("sequence_id") or a.get("reference_release_id")) else None,
        ),
    )

    # --- Milestone M8: Real Gel Sizing, Lab Bench Toolkit, Auto Hot Backup & Encrypted .omlp ---

    register_tool(
        {
            "name": "list_gel_ladders",
            "description": "List built-in standard agarose gel DNA ladder presets (NEB 1 kb Plus, NEB 1 kb, NEB 100 bp, GeneRuler 1 kb Plus, Lambda-HindIII).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: gel_sizing.list_gel_ladders(),
    )

    register_tool(
        {
            "name": "size_gel_bands",
            "description": "Calibrate gel marker bands via log10(bp) regression & monotone PCHIP spline, compute sample band bp, and optionally compare against expected digest/PCR fragments.",
            "inputSchema": make_schema({
                "ladder_preset": {"type": "string"},
                "well_y": {"type": "number", "default": 0.0},
                "markers": {"type": "array", "minItems": 3, "items": {"type": "object"}},
                "samples": {"type": "array", "items": {"type": "object"}},
                "calibration_method": {"type": "string", "enum": ["auto", "piecewise_monotone", "log_linear", "log_quadratic"], "default": "auto"},
                "expected_bands_bp": {"type": "array", "items": {"type": "integer"}},
                "expected_digest": {"type": "object"},
                "expected_pcr": {"type": "object"},
                "tolerance_percent": {"type": "number", "default": 10.0},
            }, required=["markers"]),
        },
        lambda srv, a: gel_sizing.calibrate_and_size_gel(
            gel_sizing.GelSizeInput.model_validate(a),
            store=srv._init_store() if (a.get("expected_digest") or a.get("expected_pcr")) else None,
        ),
    )

    register_tool(
        {
            "name": "calculate_solution",
            "description": "Calculate wetlab solute mass (m = C*V*MW), C1V1 = C2V2 stock dilution, or multi-step serial dilution tables.",
            "inputSchema": make_schema({
                "mode": {"type": "string", "enum": ["mass_prep", "c1v1", "serial_dilution"], "default": "mass_prep"},
                "molecular_weight_g_mol": {"type": "number"},
                "stock_conc": {"type": "number"},
                "stock_conc_unit": {"type": "string", "enum": ["M", "mM", "uM", "nM"], "default": "M"},
                "target_conc": {"type": "number"},
                "target_conc_unit": {"type": "string", "enum": ["M", "mM", "uM", "nM"], "default": "mM"},
                "target_volume": {"type": "number"},
                "target_volume_unit": {"type": "string", "enum": ["L", "mL", "uL"], "default": "mL"},
                "start_conc": {"type": "number"},
                "start_conc_unit": {"type": "string", "default": "ng/uL"},
                "dilution_factor": {"type": "number", "default": 10.0},
                "steps": {"type": "integer", "default": 6},
                "final_volume_ul": {"type": "number", "default": 100.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_solution(wetlab.SolutionCalcInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "calculate_nanodrop",
            "description": "Quantify dsDNA/ssDNA/RNA/ssOligo/protein from NanoDrop A260/A280/A230 with purity warnings and copy-number/molarity conversion.",
            "inputSchema": make_schema({
                "analyte": {"type": "string", "enum": ["dsDNA", "ssDNA", "RNA", "ssOligo", "protein_a280"], "default": "dsDNA"},
                "a260": {"type": "number"},
                "a280": {"type": "number"},
                "a230": {"type": "number"},
                "concentration_ng_ul": {"type": "number"},
                "path_length_mm": {"type": "number", "default": 10.0},
                "dilution_factor": {"type": "number", "default": 1.0},
                "length_bp": {"type": "integer"},
                "protein_extinction_m": {"type": "number"},
                "protein_mw_kda": {"type": "number"},
            }),
        },
        lambda _srv, a: wetlab.calculate_nanodrop(wetlab.NanoDropInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "calculate_culture",
            "description": "Calculate bacterial OD600 dilution volumes or plasmid transformation efficiency (CFU/ug DNA).",
            "inputSchema": make_schema({
                "mode": {"type": "string", "enum": ["od600_dilution", "transformation_efficiency"], "default": "od600_dilution"},
                "current_od": {"type": "number"},
                "target_od": {"type": "number"},
                "final_volume_ml": {"type": "number"},
                "colonies_counted": {"type": "integer"},
                "dna_ng": {"type": "number"},
                "recovery_volume_ul": {"type": "number", "default": 1000.0},
                "plated_volume_ul": {"type": "number", "default": 100.0},
                "dilution_factor": {"type": "number", "default": 1.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_culture(wetlab.CultureCalcInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "calculate_centrifuge",
            "description": "Convert centrifuge RPM <-> RCF (g) using RCF = 1.118e-5 * r_cm * RPM^2.",
            "inputSchema": make_schema({
                "radius_cm": {"type": "number", "default": 8.4},
                "rpm": {"type": "number"},
                "rcf_g": {"type": "number"},
            }),
        },
        lambda _srv, a: wetlab.calculate_centrifuge(wetlab.CentrifugeInput.model_validate(a)),
    )

    register_tool(
        {
            "name": "scale_standard_buffer",
            "description": "List standard molecular biology buffer recipes (TAE, TBE, PBS, LB, Tris-HCl, EDTA, TE, SOC) or scale a recipe to target_volume_ml.",
            "inputSchema": make_schema({
                "buffer_id": {"type": "string"},
                "target_volume_ml": {"type": "number", "default": 500.0},
            }),
        },
        lambda _srv, a: (
            wetlab.scale_standard_buffer(wetlab.BufferScaleInput.model_validate(a))
            if a.get("buffer_id")
            else wetlab.list_standard_buffers()
        ),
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

    from . import pipelines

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

    from . import experiment_plans

    register_tool(
        {
            "name": "list_experiment_plans",
            "description": "List persistent end-to-end Experiment Plans saved in a local OpenMolLab project (immediately visible in OpenMolLab.app).",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
            }, required=["project_id"]),
        },
        lambda srv, a: experiment_plans.list_plans(srv._init_store(), str(a["project_id"])),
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
        lambda srv, a: experiment_plans.get_plan(srv._init_store(), str(a["project_id"]), str(a["plan_id"])),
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


def _mcp_verify_whole_plasmid(srv: MCPServer, args: dict[str, Any], wp_mod) -> dict[str, Any]:
    payload = dict(args)
    fpath = payload.pop("consensus_file_path", None)
    if fpath:
        raw = read_bounded(Path(str(fpath)), wp_mod.MAX_CONSENSUS_BYTES)
        payload["consensus_text"] = raw.decode("utf-8-sig")
        payload.setdefault("consensus_name", Path(str(fpath)).name)
    body = wp_mod.WholePlasmidVerifyInput.model_validate(payload)
    store = srv._init_store() if (body.project_id or body.sequence_id) else None
    return wp_mod.verify_whole_plasmid(body, store=store)


def _mcp_archive_whole_plasmid(srv: MCPServer, args: dict[str, Any], ev_mod, wp_mod) -> dict[str, Any]:
    payload = dict(args)
    pid = str(payload.pop("project_id"))
    fpath = payload.pop("consensus_file_path", None)
    if fpath:
        raw = read_bounded(Path(str(fpath)), wp_mod.MAX_CONSENSUS_BYTES)
        payload["consensus_text"] = raw.decode("utf-8-sig")
        payload.setdefault("consensus_name", Path(str(fpath)).name)
    body = ev_mod.WholePlasmidArchiveInput.model_validate(payload)
    return ev_mod.archive_whole_plasmid_run(srv._init_store(), pid, body)


def _mcp_preview_proposal(srv: MCPServer, args: dict[str, Any], prop_mod) -> dict[str, Any]:
    prop = prop_mod.DesignProposalInput.model_validate(args.get("proposal"))
    return prop_mod.preview_proposal(srv._init_store(), prop.project_id, prop)


def _mcp_export_sequence(srv: MCPServer, args: dict[str, Any], seq_io_mod) -> dict[str, Any]:
    store = srv._init_store()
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


def _mcp_auto_annotate(srv: MCPServer, args: dict[str, Any], ann_mod) -> dict[str, Any]:
    if args.get("apply") or (args.get("sequence_id") and not args.get("sequence")):
        sid = str(args.get("sequence_id") or "")
        if not sid:
            raise ApiError(422, "INVALID_ARGUMENTS", "sequence_id is required when apply=true")
        body = ann_mod.AutoAnnotateInput.model_validate({
            k: v for k, v in args.items()
            if k in {"expected_revision", "apply", "min_identity", "min_coverage", "categories", "merge_mode"}
        })
        return ann_mod.auto_annotate_project_sequence(srv._init_store(), sid, body)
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


def _mcp_manage_features(srv: MCPServer, args: dict[str, Any], ann_mod, fmt_mod) -> dict[str, Any]:
    store = srv._init_store()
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


def _require_path_arg(args: dict[str, Any], key: str = "file_path") -> Path:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ApiError(422, "INVALID_ARGUMENTS", f"Missing required string argument: {key}")
    return Path(val)


def _mcp_assemble_sanger(srv: MCPServer, args: dict[str, Any]) -> dict[str, Any]:
    store = srv._init_store()
    body = sanger.SangerAssemblyInput.model_validate(args)
    with store.tx() as db:
        ref = sequences.get_revision(db, body.sequence_id, body.revision, body.project_id)
    return sanger.assemble_reads(store, ref, body)


def _mcp_crispr_sanger_edit(args: dict[str, Any]) -> dict[str, Any]:
    payload = dict(args)
    ctrl_path = payload.pop("control_file_path", None)
    edit_path = payload.pop("edited_file_path", None)
    if ctrl_path:
        raw = read_bounded(Path(str(ctrl_path)), sanger.MAX_FILE)
        payload["control_ab1_base64"] = base64.b64encode(raw).decode("ascii")
    if edit_path:
        raw = read_bounded(Path(str(edit_path)), sanger.MAX_FILE)
        payload["edited_ab1_base64"] = base64.b64encode(raw).decode("ascii")
    body = sanger.CrisprEditInput.model_validate(payload)
    return sanger.analyze_crispr_editing(body)


def _mcp_analyze_melt(args: dict[str, Any], melt_mod) -> dict[str, Any]:
    if args.get("file_path"):
        raw = read_bounded(Path(str(args["file_path"])), 2 * 1024 * 1024)
        spec = json.loads(raw.decode("utf-8-sig"))
        for key in (
            "minimum_peak_height", "enable_smoothing", "sg_window", "sg_polyorder",
            "baseline_correction", "sort_by_temperature",
            "expected_amplicon_sequence", "expected_amplicon_conditions",
        ):
            if key in args and args[key] is not None:
                spec[key] = args[key]
    else:
        spec = {k: v for k, v in args.items() if k != "file_path"}
    res = melt_mod.summarize_curves(melt_mod.MeltInput.model_validate(spec)).model_dump(mode="json")
    res["validation"] = "not_assessed"
    return res


def _mcp_get_lineage(srv: MCPServer, args: dict[str, Any]) -> dict[str, Any]:
    store = srv._init_store()
    if args.get("sequence_id"):
        return constructs.get_sequence_lineage(store, str(args["sequence_id"]), max_depth=int(args.get("max_depth", 8)))
    if args.get("project_id"):
        return constructs.list_project_lineage(store, str(args["project_id"]))
    raise ApiError(422, "INVALID_ARGUMENTS", "Provide sequence_id or project_id")


def _mcp_package_crypto(args: dict[str, Any], crypto_mod, *, encrypt: bool) -> dict[str, Any]:
    in_path = _require_path_arg(args, "input_path")
    out_path = _require_path_arg(args, "output_path")
    pw = str(args.get("passphrase") or "")
    if out_path.exists():
        raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output_path that does not already exist.")
    if encrypt:
        raw = read_bounded(in_path, 6 * 1024 * 1024)
        doc = json.loads(raw.decode("utf-8"))
        inner_schema = str(doc.get("schema_id") or "openmollab.sequence-project/v1")
        out_bytes = crypto_mod.encrypt_package_bytes(raw, pw, inner_schema_id=inner_schema)
        out_path.write_bytes(out_bytes)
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
    out_path.write_bytes(plaintext)
    return {
        "action": "decrypted",
        "output_path": str(out_path),
        **meta,
        "size_bytes": len(plaintext),
        "sha256": sha256(plaintext),
    }


def _mcp_run_pipeline(srv: MCPServer, args: dict[str, Any], pipe_mod) -> dict[str, Any]:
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
                if text.startswith("@"):
                    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                    if len(lines) < 4:
                        raise ApiError(422, "INVALID_FASTQ", f"Malformed FASTQ read file '{fpath.name}'.")
                    rseq = lines[1].upper()
                    rphred = [max(0, min(93, ord(ch) - 33)) for ch in lines[3]]
                    read_entries.append({"name": rname, "read": rseq, "phred": rphred})
                elif text.startswith(">"):
                    rec = sequences.parse_records(ImportInput(format="fasta", text=text))[0]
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

    store = srv._init_store()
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


def _mcp_delete_orphan_project(store: Store, project_id: str) -> None:
    with store.tx(write=True) as db:
        counts = sum(
            int(db.execute(f"SELECT count(*) FROM {tbl} WHERE project_id=?", (project_id,)).fetchone()[0])
            for tbl in ("sequences", "experiment_plans", "evidence_runs", "saved_pairs")
        )
        if counts == 0:
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))


def _mcp_resolve_or_create_project(srv: MCPServer, args: dict[str, Any]) -> tuple[Store, str, bool]:
    store = srv._init_store()
    pid = str(args.get("project_id") or "").strip()
    pname = str(args.get("project_name") or "").strip()
    if pid:
        return store, pid, False
    if not pname:
        raise ApiError(422, "PROJECT_TARGET_REQUIRED", "Provide either project_id or project_name.")
    new_id = uid()
    with store.tx(write=True) as db:
        db.execute(
            "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
            (new_id, pname[:200], "Created via OpenMolLab MCP experiment plan", now()),
        )
    return store, new_id, True


def _mcp_compose_plan(srv: MCPServer, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    payload = {
        k: v for k, v in args.items()
        if k not in {"project_id", "project_name"}
    }
    payload.setdefault("created_by", "mcp")
    validated = ep_mod.PlanComposeInput.model_validate(payload)
    store, pid, created_new = _mcp_resolve_or_create_project(srv, args)
    try:
        return ep_mod.compose_plan(store, pid, validated)
    except Exception:
        if created_new:
            _mcp_delete_orphan_project(store, pid)
        raise


def _mcp_save_pipeline_as_plan(srv: MCPServer, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    payload = {
        k: v for k, v in args.items()
        if k not in {"project_id", "project_name"}
    }
    payload.setdefault("created_by", "mcp")
    validated = ep_mod.PlanFromPipelineInput.model_validate(payload)
    store, pid, created_new = _mcp_resolve_or_create_project(srv, args)
    try:
        return ep_mod.create_plan_from_pipeline(store, pid, validated)
    except Exception:
        if created_new:
            _mcp_delete_orphan_project(store, pid)
        raise


def _mcp_export_plan(srv: MCPServer, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    store = srv._init_store()
    pid = str(args["project_id"])
    plan_id = str(args["plan_id"])
    fmt = str(args.get("format") or "zip")
    payload, media_type, suggested = ep_mod.export_plan_bytes(store, pid, plan_id, fmt)
    out_raw = args.get("output_path")
    if out_raw:
        out_path = Path(str(out_raw))
        if out_path.exists():
            raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output_path that does not already exist.")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(payload)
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


def _mcp_update_plan_todo(srv: MCPServer, args: dict[str, Any], ep_mod) -> dict[str, Any]:
    store = srv._init_store()
    pid = str(args["project_id"])
    plan_id = str(args["plan_id"])
    action = str(args.get("action") or "toggle")
    if action == "toggle":
        done_arg: bool | None = bool(args["done"]) if "done" in args else (None if (args.get("linked_evidence_run_id") or args.get("clear_evidence_link")) else True)
        return ep_mod.toggle_plan_todo(
            store,
            pid,
            plan_id,
            str(args.get("todo_id") or ""),
            done_arg,
            linked_evidence_run_id=str(args["linked_evidence_run_id"]) if args.get("linked_evidence_run_id") else None,
            clear_evidence_link=bool(args.get("clear_evidence_link", False)),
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


_register_extended_tools()


def _read_framed_message(stream: BinaryIO) -> tuple[bytes | None, bool]:
    """Read one JSON-RPC message; supports both MCP newline-delimited JSON and Content-Length framing."""
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            # Consume remaining header lines until empty line
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            return body, True
        return stripped, False


def _write_framed_message(stream: BinaryIO, payload: dict[str, Any], use_content_length: bool) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(data_dir: Path, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> None:
    """Run the OpenMolLab MCP server loop on stdin/stdout until EOF."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    server = MCPServer(data_dir)
    while True:
        raw, content_length_mode = _read_framed_message(in_stream)
        if raw is None:
            break
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _write_framed_message(
                out_stream,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                content_length_mode,
            )
            continue
        response = server.handle_message(message)
        if response is not None:
            _write_framed_message(out_stream, response, content_length_mode)
