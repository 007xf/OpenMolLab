import logging
import os
import secrets
import sqlite3
import sys
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from filelock import FileLock
from pydantic import Field
from starlette.exceptions import HTTPException

from . import (
    __version__,
    ai_proposals,
    analysis,
    annotations,
    backup,
    catalog,
    crispr,
    design_studio,
    engines,
    epigenetics,
    evidence_runs,
    experiment_plans,
    gel_sizing,
    isoform_pcr,
    isothermal,
    jobs,
    lab_excel,
    lab_import,
    library_catalog,
    melt,
    msa,
    multiplex,
    pipelines,
    presets,
    primer_library,
    primer_workflows,
    project_exchange,
    qpcr_experiment,
    quality,
    references,
    reports,
    rna_regulation,
    safe_plugins,
    sanger,
    sequence_io,
    sequences,
    thermo,
    wetlab,
    whole_plasmid,
    workspace_search,
)
from .bio import StrictModel
from .storage import ApiError, Store, uid

MAX_BODY = 8 * 1024 * 1024


class BlastDirInput(StrictModel):
    blast_bin_dir: str | None = Field(
        default=None,
        max_length=1024,
        description="Local directory containing matching blastn and makeblastdb executables, or null/empty to revert to auto-detection.",
    )
PUBLIC_UI = {"/ui": ("ui.html", "text/html"), "/ui/style.css": ("ui.css", "text/css"),
             "/ui/main.js": ("ui.js", "application/javascript")}
PUBLIC = set(PUBLIC_UI) | {"/health/live"}


def create_app(root: Path, token: str, *, start_worker: bool = True, origins=()):
    if not token:
        raise ValueError("A local session token is required")
    store = Store(root)

    @asynccontextmanager
    async def lifespan(app):
        store.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(str(store.root / ".instance.lock"), timeout=0):
            store.initialize()
            worker = jobs.Worker(store) if start_worker else None
            if worker:
                worker.start()
            interval_min = int(os.environ.get("OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN", "0") or "0")
            keep_last = int(os.environ.get("OPENMOLLAB_AUTO_BACKUP_KEEP", "5") or "5")
            on_start = os.environ.get("OPENMOLLAB_AUTO_BACKUP_ON_START", "0") == "1"
            auto_backup = backup.AutoBackupScheduler(
                store.root,
                interval_minutes=interval_min,
                keep_last=keep_last,
                run_on_start=on_start,
            )
            auto_backup.start()
            try:
                yield
            finally:
                auto_backup.close()
                if worker:
                    worker.close()

    app = FastAPI(title="OpenMolLab", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    def error(request, status, code, message, details=None):
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
        if status == 429:
            headers["Retry-After"] = "2"
        return JSONResponse({"error": {"code": code, "message": message,
                             "request_id": request.state.request_id, "details": details or {}}},
                            status_code=status, headers=headers)

    @app.exception_handler(ApiError)
    async def domain_error(request, exc):
        return error(request, exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(thermo.OptionalEngineUnavailableError)
    async def optional_engine_unavailable(request, exc):
        return error(request, 503, exc.code, str(exc), exc.details)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return error(request, 422, "INVALID_REQUEST", "Request failed validation",
                     {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()]})

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return error(request, exc.status_code, "HTTP_ERROR", "HTTP request was rejected")

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        request.state.request_id = uid()
        authority = request.headers.get("host", "").lower()
        try:
            host = urlsplit("//" + authority)
            valid = (host.hostname in {"localhost", "127.0.0.1", "::1"} and not host.path
                     and not host.query and not host.fragment and host.username is None)
            _ = host.port
        except ValueError:
            valid = False
        origin = request.headers.get("origin")
        own = {"http://" + authority, "https://" + authority}
        if not valid or origin is not None and origin not in own and origin not in origins:
            return error(request, 403, "LOCAL_ORIGIN_REQUIRED", "Only approved local origins may connect")
        preflight = request.method == "OPTIONS" and origin in origins
        supplied = request.headers.get("authorization", "").encode("utf-8")
        if not preflight and request.url.path not in PUBLIC and not secrets.compare_digest(
            supplied, ("Bearer " + token).encode()
        ):
            return error(request, 401, "UNAUTHORIZED", "A valid local session token is required")
        if preflight:
            response = JSONResponse({}, status_code=200)
        else:
            # Bound streamed requests as well as Content-Length, before multipart parsing.
            length = request.headers.get("content-length")
            if length is not None and (not length.isascii() or not length.isdecimal() or len(length) > 12):
                return error(request, 400, "INVALID_CONTENT_LENGTH", "Invalid request length")
            if length is not None and int(length) > MAX_BODY:
                return error(request, 413, "REQUEST_TOO_LARGE", "Request exceeds 8 MiB")
            if request.method in {"POST", "PUT", "PATCH"}:
                payload = bytearray()
                async for chunk in request.stream():
                    if len(payload) + len(chunk) > MAX_BODY:
                        return error(request, 413, "REQUEST_TOO_LARGE", "Request exceeds 8 MiB")
                    payload.extend(chunk)
                request._body = bytes(payload)
            try:
                response = await call_next(request)
            except Exception:  # noqa: BLE001 - Keep errors and sensitive request values off the wire.
                logging.getLogger("openmollab").error("Unexpected request failure %s", request.state.request_id)
                response = error(request, 500, "INTERNAL_ERROR", "The request could not be completed")
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if origin is not None and origin in origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Idempotency-Key"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
        return response

    @app.get("/ui", include_in_schema=False)
    @app.get("/ui/style.css", include_in_schema=False)
    @app.get("/ui/main.js", include_in_schema=False)
    def local_ui(request: Request):
        name, kind = PUBLIC_UI[request.url.path]
        data = resources.files("openmollab").joinpath("data", name).read_bytes()
        return Response(data, media_type=kind, headers={
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        })

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/openapi.json", include_in_schema=False)
    def schema():
        return app.openapi()

    def _environment_snapshot() -> dict:
        eng = engines.capabilities()
        blast_cap = references.capability(store=store)
        schema_ver = None
        if store.database.exists():
            with store.tx() as db:
                schema_ver = db.execute("PRAGMA user_version").fetchone()[0]
        return {
            "version": __version__,
            "runtime_network": "offline",
            "auto_download_enabled": False,
            "workspace_dir": str(store.root),
            "python": {
                "version": sys.version.split()[0],
                "executable": sys.executable,
            },
            "sqlite": {
                "version": sqlite3.sqlite_version,
                "schema_version": schema_ver,
            },
            "primer3": eng["primer3"],
            "thermodynamics": eng["thermodynamics"],
            "blast": blast_cap,
            "msa": msa.capability(),
            "crispr_onnx": crispr.crispr_onnx_capability(),
            "distribution": {
                "signing_mode": "local_ad_hoc_open_source",
                "paid_notarization_required": False,
                "dmg_packager": "tools/build-dmg.sh",
            },
        }

    @app.get("/api/v1/environment", tags=["Local environment and diagnostics"])
    def get_environment():
        """Inspect local offline Python, SQLite, Primer3, BLAST+, and optional tool status."""
        return _environment_snapshot()

    @app.post("/api/v1/environment/blast", tags=["Local environment and diagnostics"])
    def update_blast_directory(body: BlastDirInput):
        """Persist a local BLAST+ bin directory (or clear to auto-detect) and immediately verify blastn/makeblastdb."""
        updated = references.save_blast_bin_dir(store, body.blast_bin_dir)
        return {**updated, "environment": _environment_snapshot()}

    @app.get("/api/v1/capabilities")
    def capabilities():
        return {"version": __version__, **engines.capabilities(), "specificity": references.capability(store=store),
                "msa": msa.capability(), "crispr_onnx": crispr.crispr_onnx_capability(),
                "coordinate_system": "zero_based_half_open", "runtime_network": "offline",
                "reference_catalog": {"available": True, "scope": "bundled_reviewed_transcripts",
                                      "preset_vectors": True, "universal_primers": True},
                "design_studio": {"available": True, "unrestricted_templates": True,
                                  "tools": ["design", "thermo", "pcr", "orfs", "protein_properties", "restriction",
                                            "gibson", "golden_gate", "golden_gate_overhangs", "restriction_ligation",
                                            "mutagenesis", "auto_annotate", "plasmid_features",
                                            "codon_optimize", "synthesis_check", "crispr", "wetlab_pcr_mix",
                                            "wetlab_assembly_mix", "wetlab_oligos", "wetlab_plate_layout",
                                            "wetlab_solution", "wetlab_nanodrop", "wetlab_culture",
                                            "wetlab_centrifuge", "wetlab_buffers", "gel_sizing",
                                            "msa", "msa_primers",
                                            "compose", "construct_lineage", "multiplex_review", "multiplex_optimize", "multiplex_tile",
                                            "template_structure", "degenerate_primers", "primer_walking",
                                            "nested_pcr", "snp_genotyping", "homology_masked_primers",
                                            "manual_primer_evaluate", "manual_primer_optimize", "match_partner_primer",
                                            "universal_primers_match", "preset_vectors", "isoform_rt_pcr",
                                            "cpg_islands", "bisulfite_convert", "bisulfite_primers",
                                            "lamp_primers", "rpa_primers",
                                            "translation_initiation", "ivt_mrna_qc", "sirna_shrna",
                                            "sequence_diff", "global_search"]},
                "sequence_formats": {"import": ["raw", "fasta", "genbank", "embl", "snapgene", "gff3"],
                                     "export": ["fasta", "genbank", "embl", "gff3", "original"]},
                "measured_data": {"sanger_trace": True, "sanger_double_peaks": True, "sanger_crispr_edit": True,
                                  "sanger_alignment": True, "sanger_assembly": True, "sanger_assembly_archive": True,
                                  "whole_plasmid_verify": True, "whole_plasmid_archive": True,
                                  "qpcr_experiment": True, "qpcr_multi_reference": True, "qpcr_biological_stats": True,
                                  "qpcr_plate_heatmap": True, "qpcr_melt": True, "qpcr_melt_sg_smoothing": True,
                                  "evidence_archive": True, "excel_preview": True, "rdml_preview": True},
                "mcp_server": {"available": True, "transport": "stdio", "offline": True, "resources": True, "prompts": True},
                "pipelines": {"available": True, "schema": pipelines.PIPELINE_SCHEMA,
                              "workflows": [item["id"] for item in pipelines.PIPELINE_CATALOG]},
                "experiment_plans": {
                    "available": True,
                    "schema": experiment_plans.PLAN_SCHEMA,
                    "recipe_schema": experiment_plans.RECIPE_SCHEMA,
                    "supported_actions": list(experiment_plans.SUPPORTED_RECIPE_ACTIONS),
                    "export_formats": ["html", "markdown", "json", "oligos_csv", "reagents_csv", "plate_csv", "opentrons_csv", "zip"],
                },
                "ai_design_proposals": {"available": True, "schema": ai_proposals.PROPOSAL_SCHEMA, "requires_human_approval": True},
                "sequence_project_exchange": {"available": True,
                                              "profiles": ["openmollab.sequence-project/v1",
                                                           "openmollab.archived-project/v2",
                                                           "openmollab.encrypted-project/v1"],
                                              "encryption": {"algorithm": "AES-256-GCM", "kdf": "scrypt"}},
                "local_hot_backup": {"available": True, "online_sqlite_backup": True, "rotation": True,
                                     "restore_policy": "new_directory_only_never_overwrites"},
                "extended_reference_library": {"available": True, "design_input": True, "blast_indexable": True},
                "lab_import": {"available": True, "formats": ["qpcr_json", "ab1"], "transport": "zip"},
                "declarative_plugins": {"available": True, "arbitrary_code": False, "database_access": False}}

    for router in (sequences.router, sequence_io.router, annotations.router, analysis.router, design_studio.router,
                   primer_workflows.router, isoform_pcr.router, epigenetics.router, isothermal.router,
                   rna_regulation.router, gel_sizing.router, presets.router, crispr.router, wetlab.router,
                   msa.router, multiplex.router, catalog.router, references.router, project_exchange.router,
                   backup.router, primer_library.router, reports.router, quality.router, sanger.router,
                   whole_plasmid.router, qpcr_experiment.router, melt.router, evidence_runs.router,
                   library_catalog.router, lab_import.router, lab_excel.router, safe_plugins.router,
                   workspace_search.router, ai_proposals.router, pipelines.router, experiment_plans.router):
        app.include_router(router, prefix="/api/v1")
    return app
