"""Project-scoped immutable archives of acquired laboratory measurements."""
from __future__ import annotations

import importlib.metadata
import json
import platform
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from . import __version__, rna_index, schema
from .evidence_registry import (
    ASSESSMENT_KINDS,
    BAM_MEDIA_TYPE,
    CONFIGURED_KINDS,
    EVIDENCE_MODALITIES,
    INPUT_LIMITS,
    INPUT_TYPES,
    MANIFEST_KINDS,
    MATRIX_KINDS,
    MEDIA_FORMATS,
    MEX_FILENAMES,
    RESULT_LIMIT,
    REUSABLE_KINDS,
    RNA_TABLE_KINDS,
    SOURCE_MEDIA_TYPES,
    ArchivedRun,
    Artifact,
    DropletDescriptor,
    EvidenceModalitySpec,
    EvidencePage,
    Kind,
    Provenance,
    RunDetails,
    alignment_manifest,
    assessment_metadata,
    bulk_rna_manifest,
    droplet_descriptor,
    expression_bundle,
    fastq_manifest,
    input_type,
    modality_spec,
    result_limit,
    rna_manifest,
    transcript_manifest,
    umi_manifest,
    validate_alignment_manifest,
    validate_droplet_archive,
    validate_expression_archive,
    validate_fastq_manifest,
    validate_rna_archive,
    validate_rna_table_manifest,
    validate_umi_archive,
)
from .primer_library import get_saved_pair
from .sequences import ensure_active_project, ensure_project
from .storage import (
    ApiError,
    attachment_file_response,
    attachment_response,
    canonical,
    load_strict_json,
    now,
    sha256,
    store_for,
    uid,
)

__all__ = [
    "ASSESSMENT_KINDS",
    "BAM_MEDIA_TYPE",
    "CONFIGURED_KINDS",
    "EVIDENCE_MODALITIES",
    "INPUT_LIMITS",
    "INPUT_TYPES",
    "MANIFEST_KINDS",
    "MATRIX_KINDS",
    "MEDIA_FORMATS",
    "MEX_FILENAMES",
    "RESULT_LIMIT",
    "REUSABLE_KINDS",
    "RNA_TABLE_KINDS",
    "SCHEMA",
    "SOURCE_MEDIA_TYPES",
    "ArchivedRun",
    "Artifact",
    "DropletDescriptor",
    "EvidenceModalitySpec",
    "EvidencePage",
    "Kind",
    "Provenance",
    "RunDetails",
    "SangerAssemblyArchiveInput",
    "WholePlasmidArchiveInput",
    "alignment_manifest",
    "archive_assessment",
    "archive_evidence",
    "archive_file",
    "archive_qpcr_measurement_run",
    "archive_sanger_assembly",
    "archive_sanger_assembly_run",
    "archive_whole_plasmid",
    "archive_whole_plasmid_run",
    "assessment_metadata",
    "bulk_rna_manifest",
    "download_artifact",
    "droplet_descriptor",
    "expression_bundle",
    "fastq_manifest",
    "get_evidence",
    "input_type",
    "list_evidence",
    "modality_spec",
    "parse_measurement",
    "require_evidence",
    "result_limit",
    "rna_manifest",
    "router",
    "transcript_manifest",
    "umi_manifest",
    "validate_alignment_manifest",
    "validate_droplet_archive",
    "validate_expression_archive",
    "validate_fastq_manifest",
    "validate_rna_archive",
    "validate_rna_table_manifest",
    "validate_umi_archive",
]

router = APIRouter(tags=["Experiment evidence archive"])
Label = Annotated[str, Form(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
PairId = Annotated[str | None, Form(min_length=1, max_length=128)]
SCHEMA = schema.EVIDENCE_RUNS_SCHEMA


def parse_measurement(kind, raw, analysis_options=None):
    spec = EVIDENCE_MODALITIES.get(kind)
    if spec is not None and spec.workflow_redirect is not None:
        raise ApiError(422, *spec.workflow_redirect)
    if kind == "single_cell_qc":
        from . import single_cell_qc

        opts = {} if analysis_options is None else analysis_options
        if not isinstance(opts, dict) or set(opts) - {"orientation", "mitochondrial_prefix"}:
            raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Use orientation and optional mitochondrial_prefix.")
        analysis = single_cell_qc.analyze(raw, **opts)
        return analysis, *assessment_metadata(kind, analysis)
    if kind in CONFIGURED_KINDS:
        if analysis_options is None:
            analysis_options = {}
        if not isinstance(analysis_options, dict):
            raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Analysis options must be a JSON object.")
        modules: tuple[str, ...]
        if kind == "gel":
            from . import gel_image

            options = gel_image.GelImageOptions.model_validate(analysis_options)
            analysis = gel_image.analyze(raw, options)
            analysis["analysis_options"] = options.model_dump(mode="json", exclude_none=True)
            algorithm, modules = "gel_image_band_recognition", ("numpy", "scipy", "pillow")
        else:
            from . import dpcr

            allowed = {"experiment", "run", "assay"}
            if set(analysis_options) - allowed or any(
                not isinstance(value, str) or not 1 <= len(value) <= 100 for value in analysis_options.values()
            ):
                raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Use exact dPCR experiment, run and assay IDs.")
            analysis = dpcr.analyze(raw, **analysis_options)
            analysis["analysis_options"] = {key: analysis[key] for key in ("experiment", "run", "assay")}
            algorithm, modules = "dpcr_poisson_partition", ("scipy",)
        return analysis, algorithm, analysis["analysis_version"], {
            "python": platform.python_version(),
            **{name: importlib.metadata.version(name) for name in modules},
        }

    if kind == "elisa":
        from .elisa import analyze

        analysis = analyze(raw)
        return analysis, "elisa_od450_four_parameter_logistic", analysis["analysis_version"], {
            "python": platform.python_version(),
            "scipy": importlib.metadata.version("scipy"),
            "numpy": importlib.metadata.version("numpy"),
        }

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
        raise ApiError(
            422,
            "INVALID_QPCR_MEASUREMENTS",
            "Provide a valid qPCR experiment JSON file.",
            {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]},
        ) from None
    result = analyze_experiment(validated)
    return result, "qpcr_measured_experiment", result["analysis_version"], {
        "python": platform.python_version(),
        "pydantic": importlib.metadata.version("pydantic"),
    }


def _record(row):
    record = dict(row)
    prov = json.loads(record.pop("provenance_json"))
    record["provenance"] = prov
    url = f"/api/v1/projects/{record['project_id']}/evidence-runs/{record['id']}"
    record["detail_url"] = url
    artifacts: dict[str, str] = {artifact: f"{url}/artifacts/{artifact}" for artifact in ("input", "result")}
    spec = EVIDENCE_MODALITIES.get(record["kind"])
    if isinstance(prov, dict) and prov.get("source_sha256") and prov.get("source_size"):
        companion = spec.companion_artifact if spec is not None else "source"
        artifacts[companion] = f"{url}/artifacts/{companion}"
    if record["kind"] == "rna_seq" and isinstance(prov, dict) and prov.get("bam_index"):
        artifacts["bam_index"] = f"{url}/artifacts/bam_index"
    if record["kind"] == "single_cell_umi" and isinstance(prov, dict) and prov.get("droplet_analysis"):
        artifacts["droplet_analysis"] = f"{url}/artifacts/droplet_analysis"
    record["artifacts"] = artifacts
    return record


def require_evidence(db, project_id, run_id):
    row = db.execute("SELECT * FROM evidence_runs WHERE project_id=? AND id=?", (project_id, run_id)).fetchone()
    if row is None:
        raise ApiError(404, "EVIDENCE_RUN_NOT_FOUND", "Experiment evidence not found in this project.")
    return _record(row)


@router.post("/projects/{project_id}/evidence-runs", status_code=201, response_model=ArchivedRun)
def archive_evidence(
    project_id: str,
    request: Request,
    response: Response,
    kind: Annotated[Kind, Form()],
    file: Annotated[UploadFile, File(description="Acquired AB1, qPCR JSON, ELISA OD450 CSV, partitioned dPCR RDML or gel image.")],
    label: Label = "",
    saved_pair_id: PairId = None,
    instrument: Label = "",
    analysis_options: Annotated[str | None, Form(max_length=65536)] = None,
):
    store = store_for(request)
    data = file.file.read(INPUT_LIMITS[kind] + 1)
    try:
        if analysis_options is not None and kind not in CONFIGURED_KINDS:
            raise ValueError("Analysis options apply only to dPCR, gel and single-cell count matrices.")
        options = None if analysis_options is None else load_strict_json(analysis_options)
        if analysis_options is not None and not isinstance(options, dict):
            raise ValueError("Provide a JSON options object.")
        record = archive_file(
            store,
            project_id,
            kind,
            data,
            file.filename,
            label,
            saved_pair_id,
            instrument,
            analysis_options=options,
        )
    except ValidationError as exc:
        raise ApiError(
            422,
            "INVALID_MEASUREMENT_OPTIONS",
            "Invalid measurement analysis options.",
            {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]},
        ) from None
    except (ValueError, RecursionError) as exc:
        raise ApiError(422, "INVALID_MEASUREMENT_INPUT", str(exc)) from None
    response.headers["Location"] = record["detail_url"]
    return record


def archive_file(store, project_id, kind, data, filename, label, saved_pair_id, instrument, *, analysis_options=None):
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
    _check_input_length(kind, data)
    analysis, algorithm, parser_version, dependencies = parse_measurement(kind, data, analysis_options)
    if kind == "gel" and analysis["status"] == "needs_review":
        raise ApiError(
            422,
            "GEL_IMAGE_REVIEW_REQUIRED",
            "Review the detected bands and gel settings before archiving.",
            {"warnings": analysis.get("warnings", [])},
        )
    return _save_measurement(
        store,
        project_id,
        kind,
        data,
        filename,
        label,
        saved_pair_id,
        instrument,
        analysis,
        (algorithm, parser_version, dependencies),
    )


def archive_assessment(
    store,
    project_id,
    kind,
    data,
    filename,
    label,
    analysis,
    *,
    bam: bytes | Path | None = None,
    index: bytes | None = None,
    matrix: Path | None = None,
    droplets: Path | None = None,
):
    """Freeze an analysis calculated from the retained bytes or source manifest."""
    if kind not in ASSESSMENT_KINDS:
        raise ValueError("Unsupported local analysis archive kind.")
    index_info = None
    droplet_info = None
    if kind == "fastq_qc":
        validate_fastq_manifest(data, analysis)
    elif kind == "fastq_alignment":
        validate_alignment_manifest(data, analysis)
    elif kind == "rna_seq":
        if bam is None:
            raise ValueError("The RNA-seq archive requires its BAM.")
        if index is not None:
            index_info = rna_index.CsiDescriptor.model_validate(analysis["bam_index"])
        validate_rna_archive(data, analysis, bam, index=index, archived_index=index_info)
    elif kind == "single_cell_expression":
        validate_expression_archive(data, analysis, parse=False)
    elif kind == "single_cell_umi":
        if matrix is None:
            raise ValueError("The UMI archive requires the MEX ZIP.")
        validate_umi_archive(data, analysis, matrix)
        droplet_info = droplet_descriptor(analysis)
        validate_droplet_archive(analysis, droplets, droplet_info)
    elif kind in RNA_TABLE_KINDS:
        validate_rna_table_manifest(kind, data, analysis)
    elif analysis["source_sha256"] != sha256(data):
        raise ValueError("Matrix and analyzed bytes differ.")
    _check_input_length(kind, data)
    with store.tx() as db:
        ensure_active_project(db, project_id)
    return _save_measurement(
        store,
        project_id,
        kind,
        data,
        filename,
        label,
        None,
        "",
        analysis,
        assessment_metadata(kind, analysis),
        bam=bam,
        index=index,
        index_info=index_info,
        matrix=matrix,
        droplets=droplets,
        droplet_info=droplet_info,
    )


def _check_input_length(kind, data):
    limit = INPUT_LIMITS[kind]
    if not data:
        raise ApiError(422, "EMPTY_EVIDENCE", "The evidence file is empty.")
    if len(data) > limit:
        raise ApiError(413, "EVIDENCE_TOO_LARGE", "Evidence exceeds the limit for this format.", {"limit_bytes": limit})


def _save_measurement(
    store,
    project_id,
    kind,
    data,
    filename,
    label,
    saved_pair_id,
    instrument,
    analysis,
    metadata,
    *,
    bam: bytes | Path | None = None,
    index: bytes | None = None,
    index_info: rna_index.CsiDescriptor | None = None,
    matrix: Path | None = None,
    droplets: Path | None = None,
    droplet_info: DropletDescriptor | None = None,
):
    algorithm, parser_version, dependencies = metadata
    # Source names are for display only. Drop any directory portion supplied by desktop clients.
    filename = PureWindowsPath(filename or "").name
    if (
        not filename
        or filename in {".", ".."}
        or len(filename) > 255
        or any(ord(c) < 32 or ord(c) == 127 for c in filename)
    ):
        raise ApiError(422, "INVALID_EVIDENCE_FILENAME", "Provide a display filename of at most 255 characters.")
    media_type = input_type(kind, analysis)
    input_hash = sha256(data)
    provenance = Provenance(
        algorithm=algorithm,
        parser_version=parser_version,
        openmollab_version=__version__,
        dependencies=dependencies,
        instrument=instrument or None,
        input_sha256=input_hash,
    )
    if bam is not None:
        provenance.source_filename = "alignments.bam"
        provenance.source_format = "bam"
        provenance.source_sha256 = analysis["bam"]["sha256"]
        provenance.source_size = analysis["bam"]["bytes"]
        provenance.source_media_type = BAM_MEDIA_TYPE
        provenance.bam_index = index_info
    if matrix is not None:
        descriptor = analysis["matrix"]["matrix.zip"]
        provenance.source_filename = "matrix.zip"
        provenance.source_format = "10x_mex_zip"
        provenance.source_sha256 = descriptor["sha256"]
        provenance.source_size = descriptor["bytes"]
        provenance.source_media_type = "application/zip"
        provenance.droplet_analysis = droplet_info
    result = {
        "schema_version": 1,
        "kind": kind,
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > (limit := result_limit(kind)):
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Parsed evidence exceeds the archive limit.", {"limit_bytes": limit})
    store.put_blob(data)
    result_hash = store.put_blob(result_bytes)
    if isinstance(bam, bytes):
        store.put_blob(bam)
    if (attachment := bam if isinstance(bam, Path) else matrix) is not None:
        assert provenance.source_sha256 is not None and provenance.source_size is not None
        store.put_blob_file(attachment, provenance.source_sha256, provenance.source_size)
    if index is not None:
        store.put_blob(index)
    if droplets is not None:
        assert droplet_info is not None
        store.put_blob_file(droplets, droplet_info.sha256, droplet_info.bytes)
    run_id = uid()
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        if kind in REUSABLE_KINDS:
            prior = db.execute(
                """SELECT * FROM evidence_runs WHERE project_id=? AND kind=? AND label=? AND filename=?
                   AND saved_pair_id IS ? AND input_sha256=? AND result_sha256=? ORDER BY created_at,id LIMIT 1""",
                (project_id, kind, label or filename, filename, saved_pair_id, input_hash, result_hash),
            ).fetchone()
            if prior is not None:
                return _record(prior)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id,
                project_id,
                saved_pair_id,
                kind,
                label or filename,
                filename,
                media_type,
                input_hash,
                len(data),
                result_hash,
                len(result_bytes),
                canonical(result["provenance"]),
                now(),
            ),
        )
        record = require_evidence(db, project_id, run_id)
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
        "revision": ref["revision"],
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
                run_id,
                project_id,
                body.saved_pair_id,
                "sanger_assembly",
                label,
                filename,
                "application/json",
                input_hash,
                len(input_bytes),
                result_hash,
                len(result_bytes),
                canonical(result["provenance"]),
                now(),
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
        "revision": ref["revision"],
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
                run_id,
                project_id,
                body.saved_pair_id,
                "whole_plasmid",
                label,
                filename,
                "application/json",
                input_hash,
                len(input_bytes),
                result_hash,
                len(result_bytes),
                canonical(result["provenance"]),
                now(),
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
                run_id,
                project_id,
                saved_pair_id,
                "qpcr",
                label or filename,
                filename,
                INPUT_TYPES["qpcr"],
                input_hash,
                len(data),
                result_hash,
                len(result_bytes),
                canonical(result["provenance"]),
                now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.get("/projects/{project_id}/evidence-runs", response_model=EvidencePage)
def list_evidence(
    project_id: str,
    request: Request,
    kind: Kind | None = None,
    saved_pair_id: str | None = Query(None, min_length=1, max_length=128),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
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
    if artifact == "droplet_analysis":
        data = row["provenance"].get("droplet_analysis")
        if row["kind"] != "single_cell_umi" or data is None:
            raise ApiError(404, "DROPLET_ANALYSIS_NOT_FOUND", "No derived droplet archive is attached to this record.")
        droplet = DropletDescriptor.model_validate(data)
        file = store.verified_blob_file(droplet.sha256, droplet.bytes)
        return attachment_file_response(file, "application/zip", droplet.filename, droplet.sha256)
    if artifact == "bam_index":
        data = (row.get("provenance") or {}).get("bam_index")
        if row["kind"] != "rna_seq" or data is None:
            raise ApiError(404, "BAM_INDEX_NOT_FOUND", "No CSI index is attached to this RNA-seq record.")
        info = rna_index.CsiDescriptor.model_validate(data)
        return attachment_response(store.get_blob(info.sha256), "application/octet-stream", info.filename, info.sha256)
    spec = EVIDENCE_MODALITIES.get(row["kind"])
    if artifact in {"source", "bam", "matrix"}:
        expected = spec.companion_artifact if spec is not None else "source"
        prov = row.get("provenance") or {}
        src_digest = prov.get("source_sha256")
        if artifact != expected or not src_digest or not prov.get("source_size"):
            raise ApiError(404, "SOURCE_ARTIFACT_NOT_FOUND", "The requested supplementary file is not attached to this evidence run.")
        src_name = PureWindowsPath(str(prov.get("source_filename") or f"evidence-{run_id}-source.bin")).name
        src_media = str(prov.get("source_media_type") or "application/octet-stream")
        if artifact in {"bam", "matrix"}:
            file = store.verified_blob_file(str(src_digest), prov["source_size"])
            return attachment_file_response(file, src_media, src_name, str(src_digest))
        return attachment_response(store.get_blob(str(src_digest)), src_media, src_name, str(src_digest))
    digest = row[f"{artifact}_sha256"]
    media_type = row["input_media_type"] if artifact == "input" else "application/json"
    if artifact == "input" and spec is not None and spec.media_formats is not None:
        suffix = spec.media_formats.get(media_type, "bin")
    else:
        suffix = (spec.default_extension if spec is not None else "json") if artifact == "input" else "json"
    return attachment_response(store.get_blob(digest), media_type, f"evidence-{run_id}-{artifact}.{suffix}", digest)
