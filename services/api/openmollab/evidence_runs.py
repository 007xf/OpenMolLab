"""Project-scoped immutable archives of acquired laboratory measurements."""

import importlib.metadata
import json
import platform
from pathlib import PureWindowsPath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from . import __version__, schema
from .primer_library import get_saved_pair
from .sequences import ensure_active_project, ensure_project
from .storage import (
    ApiError,
    attachment_response,
    canonical,
    now,
    sha256,
    store_for,
    uid,
)

router = APIRouter(tags=["Experiment evidence archive"])
Kind = Literal["sanger", "qpcr", "sanger_assembly", "whole_plasmid"]
Artifact = Literal["input", "result", "source"]
Label = Annotated[str, Form(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
PairId = Annotated[str | None, Form(min_length=1, max_length=128)]

INPUT_LIMITS = {
    "sanger": 2 * 1024 * 1024,
    "qpcr": 1024 * 1024,
    "sanger_assembly": 8 * 1024 * 1024,
    "whole_plasmid": 8 * 1024 * 1024,
}
INPUT_TYPES = {
    "sanger": "application/octet-stream",
    "qpcr": "application/json",
    "sanger_assembly": "application/json",
    "whole_plasmid": "application/json",
}
SOURCE_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".rdml": "application/zip",
    ".rdm": "application/zip",
    ".xml": "application/xml",
    ".ab1": "application/octet-stream",
    ".json": "application/json",
}
RESULT_LIMIT = 12 * 1024 * 1024

SCHEMA = schema.EVIDENCE_RUNS_SCHEMA


class Provenance(BaseModel):
    archive_schema_version: Literal[1] = 1
    algorithm: str
    parser_version: str
    openmollab_version: str
    dependencies: dict[str, str]
    instrument: str | None = None
    input_sha256: str
    result_encoding: str = "UTF-8 canonical JSON, schema 1"
    result_class: Literal["measured_data_summary"] = "measured_data_summary"
    source_filename: str | None = None
    source_format: str | None = None
    source_sha256: str | None = None
    source_size: int | None = None
    source_media_type: str | None = None
    converter_provenance: dict[str, Any] | None = None


class ArchivedRun(BaseModel):
    id: str
    project_id: str
    saved_pair_id: str | None
    kind: Kind
    label: str
    filename: str
    input_media_type: str
    input_sha256: str
    input_size: int
    result_sha256: str
    result_size: int
    provenance: Provenance
    created_at: str
    detail_url: str
    artifacts: dict[Artifact, str]


class EvidencePage(BaseModel):
    items: list[ArchivedRun]
    total: int
    limit: int
    offset: int


class RunDetails(ArchivedRun):
    result: dict[str, Any] = Field(description="Archived instrument trace or measured qPCR experiment summary.")


def parse_measurement(kind, raw):
    if kind == "sanger":
        from .sanger import parse_trace

        result = parse_trace(raw)
        return result, "sanger_trace", str(result["parser_version"]), {"python": platform.python_version()}

    if kind == "sanger_assembly":
        from .sanger import SangerAssemblyInput

        try:
            validated_asm = SangerAssemblyInput.model_validate_json(raw)
        except ValidationError:
            raise ApiError(422, "INVALID_SANGER_ASSEMBLY", "Invalid archived Sanger assembly input JSON.") from None
        return validated_asm.model_dump(mode="json"), "sanger_multi_read_assembly", "sanger_multi_read_assembly_v1", {
            "python": platform.python_version(),
        }

    if kind == "whole_plasmid":
        from .whole_plasmid import WholePlasmidVerifyInput

        try:
            validated_wp = WholePlasmidVerifyInput.model_validate_json(raw)
        except ValidationError:
            raise ApiError(422, "INVALID_WHOLE_PLASMID", "Invalid archived whole-plasmid verification input JSON.") from None
        return validated_wp.model_dump(mode="json"), "whole_plasmid_verification", "whole_plasmid_circular_verification_v1", {
            "python": platform.python_version(),
        }

    from .qpcr_experiment import QpcrExperiment, analyze_experiment

    try:
        validated = QpcrExperiment.model_validate_json(raw)
    except ValidationError as exc:
        raise ApiError(422, "INVALID_QPCR_MEASUREMENTS", "Provide a valid qPCR experiment JSON file.",
                       {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]}) from None
    result = analyze_experiment(validated)
    return result, "qpcr_measured_experiment", result["analysis_version"], {
        "python": platform.python_version(), "pydantic": importlib.metadata.version("pydantic")
    }


def _record(row):
    record = dict(row)
    prov = json.loads(record.pop("provenance_json"))
    record["provenance"] = prov
    url = f"/api/v1/projects/{record['project_id']}/evidence-runs/{record['id']}"
    record["detail_url"] = url
    artifacts: dict[str, str] = {artifact: f"{url}/artifacts/{artifact}" for artifact in ("input", "result")}
    if isinstance(prov, dict) and prov.get("source_sha256") and prov.get("source_size"):
        artifacts["source"] = f"{url}/artifacts/source"
    record["artifacts"] = artifacts
    return record


def require_evidence(db, project_id, run_id):
    row = db.execute("SELECT * FROM evidence_runs WHERE project_id=? AND id=?", (project_id, run_id)).fetchone()
    if row is None:
        raise ApiError(404, "EVIDENCE_RUN_NOT_FOUND", "Experiment evidence not found in this project.")
    return _record(row)


@router.post("/projects/{project_id}/evidence-runs", status_code=201, response_model=ArchivedRun)
def archive_evidence(
    project_id: str, request: Request, response: Response, kind: Annotated[Kind, Form()],
    file: Annotated[UploadFile, File(description="An acquired AB1 trace (2 MiB) or qPCR experiment JSON (1 MiB).")],
    label: Label = "", saved_pair_id: PairId = None, instrument: Label = "",
):
    store = store_for(request)
    with store.tx() as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
    if kind == "sanger_assembly":
        raise ApiError(
            422,
            "USE_SANGER_ASSEMBLY_ARCHIVE_ENDPOINT",
            "Archive Sanger multi-read assemblies via POST /api/v1/projects/{project_id}/evidence-runs/sanger-assembly.",
        )
    if kind == "whole_plasmid":
        raise ApiError(
            422,
            "USE_WHOLE_PLASMID_ARCHIVE_ENDPOINT",
            "Archive whole-plasmid verifications via POST /api/v1/projects/{project_id}/evidence-runs/whole-plasmid.",
        )
    limit = INPUT_LIMITS[kind]
    data = file.file.read(limit + 1)
    if not data:
        raise ApiError(422, "EMPTY_EVIDENCE", "The evidence file is empty.")
    if len(data) > limit:
        raise ApiError(413, "EVIDENCE_TOO_LARGE", "Evidence exceeds the limit for this format.", {"limit_bytes": limit})
    # Source names are for display only. Drop any directory portion supplied by desktop clients.
    filename = PureWindowsPath(file.filename or "").name
    if (not filename or filename in {".", ".."} or len(filename) > 255
            or any(ord(c) < 32 or ord(c) == 127 for c in filename)):
        raise ApiError(422, "INVALID_EVIDENCE_FILENAME", "Provide a display filename of at most 255 characters.")
    analysis, algorithm, parser_version, dependencies = parse_measurement(kind, data)
    input_hash = sha256(data)
    provenance = Provenance(algorithm=algorithm, parser_version=parser_version, openmollab_version=__version__,
                            dependencies=dependencies, instrument=instrument or None, input_sha256=input_hash)
    result = {"schema_version": 1, "kind": kind, "input_sha256": input_hash,
              "provenance": provenance.model_dump(mode="json"), "analysis": analysis}
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Parsed evidence exceeds the archive limit.")
    store.put_blob(data)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        db.execute("""INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, project_id, saved_pair_id, kind, label or filename, filename, INPUT_TYPES[kind], input_hash,
             len(data), result_hash, len(result_bytes), canonical(result["provenance"]), now()))
        record = require_evidence(db, project_id, run_id)
    response.headers["Location"] = record["detail_url"]
    return record


class SangerAssemblyArchiveInput(BaseModel):
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    start: int = Field(default=0, ge=0)
    end: int | None = Field(default=None, ge=1)
    reads: list[dict[str, Any]] = Field(min_length=1, max_length=24)
    enable_trimming: bool = True
    mott_error_cutoff: float = Field(default=0.05, gt=0.0001, le=0.5)
    min_aligned_bases: int = Field(default=15, ge=5, le=200)
    genetic_code: int = Field(default=1, ge=1, le=33)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


def archive_sanger_assembly_run(store, project_id: str, body: SangerAssemblyArchiveInput) -> dict:
    """Execute and immutably archive a Sanger multi-read assembly into evidence_runs (kind='sanger_assembly')."""
    from .sanger import SangerAssemblyInput, assemble_reads
    from .sequences import get_revision

    with store.tx() as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        ref = get_revision(db, body.sequence_id, body.revision, project_id)

    asm_in = SangerAssemblyInput.model_validate({
        "project_id": project_id,
        "sequence_id": body.sequence_id,
        "revision": body.revision,
        "start": body.start,
        "end": body.end,
        "reads": body.reads,
        "enable_trimming": body.enable_trimming,
        "mott_error_cutoff": body.mott_error_cutoff,
        "min_aligned_bases": body.min_aligned_bases,
        "genetic_code": body.genetic_code,
    })
    analysis = assemble_reads(store, ref, asm_in)
    input_bytes = canonical(asm_in.model_dump(mode="json")).encode("utf-8")
    input_hash = sha256(input_bytes)
    provenance = Provenance(
        algorithm="sanger_multi_read_assembly",
        parser_version=str(analysis["method"]),
        openmollab_version=__version__,
        dependencies={"python": platform.python_version(), "biopython": importlib.metadata.version("biopython")},
        instrument=body.instrument or None,
        input_sha256=input_hash,
    )
    result = {
        "schema_version": 1,
        "kind": "sanger_assembly",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Sanger assembly archive exceeds the 12 MiB limit.")
    store.put_blob(input_bytes)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    label = body.label or f"SangerAssembly_{ref['name']}_{analysis['aligned_read_count']}reads"
    filename = f"sanger-assembly-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, body.saved_pair_id, "sanger_assembly", label, filename,
                "application/json", input_hash, len(input_bytes), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.post("/projects/{project_id}/evidence-runs/sanger-assembly", status_code=201, response_model=ArchivedRun)
def archive_sanger_assembly(project_id: str, body: SangerAssemblyArchiveInput, request: Request, response: Response):
    record = archive_sanger_assembly_run(store_for(request), project_id, body)
    response.headers["Location"] = record["detail_url"]
    return record


class WholePlasmidArchiveInput(BaseModel):
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    consensus_text: str | None = Field(default=None, min_length=10, max_length=4 * 1024 * 1024)
    consensus_base64: str | None = Field(default=None, min_length=10, max_length=6 * 1024 * 1024)
    input_format: Literal["auto", "fasta", "fastq", "raw"] = "auto"
    consensus_name: str | None = Field(default=None, max_length=200)
    genetic_code: int = Field(default=1, ge=1, le=33)
    low_quality_phred: int = Field(default=20, ge=5, le=45)
    sv_min_bp: int = Field(default=30, ge=15, le=500)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


def archive_whole_plasmid_run(store, project_id: str, body: WholePlasmidArchiveInput) -> dict:
    """Execute and immutably archive a whole-plasmid Nanopore verification into evidence_runs (kind='whole_plasmid')."""
    from .sequences import get_revision
    from .whole_plasmid import WholePlasmidVerifyInput, verify_whole_plasmid

    with store.tx() as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        ref = get_revision(db, body.sequence_id, body.revision, project_id)

    verify_in = WholePlasmidVerifyInput.model_validate({
        "project_id": project_id,
        "sequence_id": body.sequence_id,
        "revision": body.revision,
        "consensus_text": body.consensus_text,
        "consensus_base64": body.consensus_base64,
        "input_format": body.input_format,
        "consensus_name": body.consensus_name,
        "genetic_code": body.genetic_code,
        "low_quality_phred": body.low_quality_phred,
        "sv_min_bp": body.sv_min_bp,
    })
    analysis = verify_whole_plasmid(verify_in, store=store)
    input_bytes = canonical(verify_in.model_dump(mode="json")).encode("utf-8")
    input_hash = sha256(input_bytes)
    provenance = Provenance(
        algorithm="whole_plasmid_verification",
        parser_version=str(analysis["method"]),
        openmollab_version=__version__,
        dependencies={"python": platform.python_version(), "biopython": importlib.metadata.version("biopython")},
        instrument=body.instrument or None,
        input_sha256=input_hash,
    )
    result = {
        "schema_version": 1,
        "kind": "whole_plasmid",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Whole-plasmid verification archive exceeds the 12 MiB limit.")
    store.put_blob(input_bytes)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    label = body.label or f"WholePlasmid_{ref['name']}_{analysis['match_status']}"
    filename = f"whole-plasmid-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, body.saved_pair_id, "whole_plasmid", label, filename,
                "application/json", input_hash, len(input_bytes), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.post("/projects/{project_id}/evidence-runs/whole-plasmid", status_code=201, response_model=ArchivedRun)
def archive_whole_plasmid(project_id: str, body: WholePlasmidArchiveInput, request: Request, response: Response):
    record = archive_whole_plasmid_run(store_for(request), project_id, body)
    response.headers["Location"] = record["detail_url"]
    return record


def archive_qpcr_measurement_run(
    store,
    project_id: str,
    measurement: dict[str, Any],
    *,
    label: str = "",
    saved_pair_id: str | None = None,
    instrument: str = "",
    source_bytes: bytes | None = None,
    source_filename: str | None = None,
    source_format: str | None = None,
    converter_provenance: dict[str, Any] | None = None,
) -> dict:
    """Validate and immutably archive a measured qPCR experiment JSON (plus optional raw instrument original) into evidence_runs (kind='qpcr')."""
    with store.tx() as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
    data = canonical(measurement).encode("utf-8")
    if len(data) > INPUT_LIMITS["qpcr"]:
        raise ApiError(413, "EVIDENCE_TOO_LARGE", "qPCR measurement exceeds the 1 MiB archive limit.")
    analysis, algorithm, parser_version, dependencies = parse_measurement("qpcr", data)
    input_hash = sha256(data)
    source_hash: str | None = None
    source_size: int | None = None
    source_media: str | None = None
    clean_source_name: str | None = None
    if source_bytes:
        if len(source_bytes) > 16 * 1024 * 1024:
            raise ApiError(413, "EVIDENCE_TOO_LARGE", "Raw instrument source exceeds the 16 MiB archive limit.")
        source_hash = store.put_blob(source_bytes)
        source_size = len(source_bytes)
        clean_source_name = PureWindowsPath(source_filename or "instrument.bin").name[:200] or "instrument.bin"
        ext = "." + clean_source_name.rsplit(".", 1)[1].lower() if "." in clean_source_name else ""
        source_media = SOURCE_MEDIA_TYPES.get(ext, "application/octet-stream")
    provenance = Provenance(
        algorithm=algorithm,
        parser_version=parser_version,
        openmollab_version=__version__,
        dependencies=dependencies,
        instrument=instrument or None,
        input_sha256=input_hash,
        source_filename=clean_source_name,
        source_format=source_format,
        source_sha256=source_hash,
        source_size=source_size,
        source_media_type=source_media,
        converter_provenance=converter_provenance,
    )
    result = {
        "schema_version": 1,
        "kind": "qpcr",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Parsed qPCR evidence exceeds the archive limit.")
    store.put_blob(data)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    filename = f"qpcr-experiment-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, saved_pair_id, "qpcr", label or filename, filename,
                INPUT_TYPES["qpcr"], input_hash, len(data), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.get("/projects/{project_id}/evidence-runs", response_model=EvidencePage)
def list_evidence(project_id: str, request: Request, kind: Kind | None = None,
                  saved_pair_id: str | None = Query(None, min_length=1, max_length=128),
                  offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        source = " FROM evidence_runs WHERE project_id=? AND (? IS NULL OR kind=?) AND (? IS NULL OR saved_pair_id=?)"
        params = (project_id, kind, kind, saved_pair_id, saved_pair_id)
        total = db.execute("SELECT count(*)" + source, params).fetchone()[0]
        rows = db.execute("SELECT *" + source + " ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (*params, limit, offset))
        return {"items": [_record(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/projects/{project_id}/evidence-runs/{run_id}", response_model=RunDetails)
def get_evidence(project_id: str, run_id: str, request: Request):
    store = store_for(request)
    with store.tx() as db:
        row = require_evidence(db, project_id, run_id)
    return {**row, "result": json.loads(store.get_blob(row["result_sha256"]))}


@router.get("/projects/{project_id}/evidence-runs/{run_id}/artifacts/{artifact}", response_class=Response)
def download_artifact(project_id: str, run_id: str, artifact: Artifact, request: Request):
    store = store_for(request)
    with store.tx() as db:
        row = require_evidence(db, project_id, run_id)
    if artifact == "source":
        prov = row.get("provenance") or {}
        src_digest = prov.get("source_sha256")
        if not src_digest or not prov.get("source_size"):
            raise ApiError(404, "SOURCE_ARTIFACT_NOT_FOUND", "No separate raw instrument source file is attached to this evidence run.")
        src_name = PureWindowsPath(str(prov.get("source_filename") or f"evidence-{run_id}-source.bin")).name
        src_media = str(prov.get("source_media_type") or "application/octet-stream")
        return attachment_response(store.get_blob(str(src_digest)), src_media, src_name, str(src_digest))
    digest = row[f"{artifact}_sha256"]
    media_type = row["input_media_type"] if artifact == "input" else "application/json"
    suffix = "ab1" if artifact == "input" and row["kind"] == "sanger" else "json"
    return attachment_response(store.get_blob(digest), media_type, f"evidence-{run_id}-{artifact}.{suffix}", digest)
