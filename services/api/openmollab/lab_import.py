"""Atomic import of measured laboratory files from a bounded, flat ZIP."""
import csv
import hmac
import io
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from . import __version__, evidence_runs
from .sequences import ensure_active_project, ensure_project
from .storage import ApiError, canonical, load_strict_json, now, sha256, store_for, uid

router = APIRouter(tags=["Laboratory data import"])
MAX_ZIP = 6 * 1024 * 1024
MAX_INPUT = 8 * 1024 * 1024
MAX_RESULT = 24 * 1024 * 1024
MAX_FILES = 20
MAX_MANIFEST = 32 * 1024
HEADER = "X-OpenMolLab-Lab-Import-SHA256"
ALLOW_DUPLICATE_HEADER = "X-OpenMolLab-Allow-Duplicate"
TYPE_BY_SUFFIX: dict[str, Literal["sanger", "qpcr"]] = {".ab1": "sanger", ".json": "qpcr"}
RAW_INSTRUMENT_SUFFIXES: dict[str, Literal["qpcr"]] = {".xlsx": "qpcr", ".rdml": "qpcr", ".rdm": "qpcr", ".xml": "qpcr"}
MANIFESTS = {"manifest.json", "manifest.csv"}
SHA = re.compile(r"[a-f0-9]{64}")
Meta = Annotated[str, StringConstraints(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ManifestEntry(Layout):
    filename: Annotated[str, Field(min_length=1, max_length=200)]
    kind: evidence_runs.Kind | None = None
    label: Meta = ""
    instrument: Meta = ""
    mapping: dict[str, Any] | None = None


class Manifest(Layout):
    schema_version: Literal[1]
    files: Annotated[list[ManifestEntry], Field(min_length=1, max_length=MAX_FILES)]


class PreviewFile(BaseModel):
    filename: str
    kind: evidence_runs.Kind
    label: str
    instrument: str | None
    input_sha256: str
    input_size: int
    source_format: str | None = None
    source_sha256: str | None = None
    source_size: int | None = None


class Preview(BaseModel):
    sha256: str
    count: int
    files: list[PreviewFile]


class Imported(BaseModel):
    sha256: str
    count: int
    runs: list[evidence_runs.ArchivedRun]
    created_count: int = 0
    reused_count: int = 0


@dataclass(frozen=True, slots=True)
class Prepared:
    preview: PreviewFile
    input_bytes: bytes
    result_bytes: bytes
    provenance_json: str
    source_bytes: bytes | None = None


def invalid(message):
    return ApiError(422, "INVALID_LAB_IMPORT_ARCHIVE", message)


def too_large(message):
    return ApiError(413, "LAB_IMPORT_TOO_LARGE", message)


def _directory_count(raw):
    """Validate the bounded central index before zipfile can allocate entry objects."""
    # This import format does not use ZIP64, multi-disk, SFX, comments, or trailers.
    # A regular ZIP written by Finder, ditto, ZipFile, or zip -j omits archive comments by default.
    if len(raw) < 22:
        raise invalid("The laboratory archive is not a complete ZIP.")
    signature, disk, start_disk, here, total, size, start, comment = struct.unpack_from("<4s4H2IH", raw, len(raw) - 22)
    if (signature != b"PK\x05\x06" or disk or start_disk or comment or here != total
            or start + size != len(raw) - 22 or not total):
        raise invalid("Use a regular, nonempty ZIP without comments or split volumes.")
    if total > MAX_FILES + 1:
        raise too_large(f"A laboratory archive can contain at most {MAX_FILES} measurements and one manifest.")
    end = start + size
    pointer = start
    for _ in range(total):
        if pointer + 46 > end or raw[pointer:pointer + 4] != b"PK\x01\x02":
            raise invalid("The ZIP directory is malformed.")
        name, extra, comment = struct.unpack_from("<3H", raw, pointer + 28)
        pointer += 46 + name + extra + comment
    if pointer != end:
        raise invalid("The ZIP directory entry count does not match.")
    return total


def _name_key(name):
    # Canonical name checks are host-independent; paths are identifiers only, never extracted.
    if (not 1 <= len(name) <= 200 or name.startswith(".") or name.endswith((" ", "."))
            or name != name.strip() or any(s in name for s in "/\\:")
            or any(unicodedata.category(c) in {"Cc", "Cs", "Cf"} for c in name)):
        raise invalid("ZIP members must be unique, visible filenames at the archive root.")
    return unicodedata.normalize("NFC", name).casefold()


def _read(zip_, entry, limit):
    if not 0 < entry.file_size <= limit:
        if entry.file_size <= 0:
            raise invalid("ZIP members must not be empty.")
        raise too_large("A member exceeds the permitted size for its kind.")
    with zip_.open(entry) as source:
        raw = source.read(limit + 1)
        if len(raw) != entry.file_size or source.read(1):
            raise invalid("A ZIP member's declared size does not match.")
    return raw


def _layouts(zip_, names, manifest_key):
    archive_files = set(names) - MANIFESTS
    if not archive_files or len(archive_files) > MAX_FILES:
        raise invalid("Include one to twenty laboratory measurement files.")
    if manifest_key is None:
        return [ManifestEntry(filename=names[k].filename) for k in sorted(archive_files)]
    raw = _read(zip_, names[manifest_key], MAX_MANIFEST)
    if manifest_key == "manifest.csv":
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames
        if not fields or len(fields) != len(set(fields)) or "filename" not in fields or set(fields) - {
            "filename", "kind", "label", "instrument"
        }:
            raise invalid("CSV manifest requires filename; optional columns are kind, label, and instrument.")
        rows: list[dict[str, str]] = []
        for row in reader:
            if len(rows) >= MAX_FILES or None in row or any(value is None for value in row.values()):
                raise invalid("CSV manifest rows must match their header and item limit.")
            rows.append({k: v for k, v in row.items() if k != "kind" or v})
        manifest = Manifest.model_validate({"schema_version": 1, "files": rows})
    else:
        manifest = Manifest.model_validate(load_strict_json(raw))
    resolved = [_name_key(row.filename) for row in manifest.files]
    if len(set(resolved)) != len(resolved) or set(resolved) != archive_files:
        raise invalid("Manifest must list every measurement exactly once.")
    # Require exact spelling as well as collision-resistant comparison.
    if any(names[key].filename != row.filename for key, row in zip(resolved, manifest.files)):
        raise invalid("Manifest filename spelling must match the ZIP entry exactly.")
    return manifest.files


def prepare(raw):
    if len(raw) > MAX_ZIP:
        raise too_large("The compressed laboratory archive exceeds 6 MiB.")
    count = _directory_count(raw)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zip_:
            if len(zip_.infolist()) != count:
                raise invalid("The ZIP member count does not match.")
            names = {}
            total_size = 0
            for entry in zip_.infolist():
                key = _name_key(entry.orig_filename)
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (key in names or entry.is_dir() or mode not in (0, stat.S_IFREG)
                        or entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)):
                    raise invalid("Duplicate names, links, directories, encryption, and unsupported compression are not allowed.")
                total_size += entry.file_size
                if total_size > MAX_INPUT:
                    raise too_large("Decompressed laboratory inputs exceed 8 MiB.")
                all_supported = (*TYPE_BY_SUFFIX, *RAW_INSTRUMENT_SUFFIXES)
                if key not in MANIFESTS and not any(key.endswith(s) for s in all_supported):
                    raise invalid(
                        f"Unsupported archive member '{entry.orig_filename}'. "
                        "Use root-level .ab1, compatible qPCR .json, or manifest-mapped .xlsx/.rdml/.rdm files."
                    )
                names[key] = entry
            manifests = MANIFESTS.intersection(names)
            if len(manifests) > 1:
                raise invalid("Choose manifest.json or manifest.csv, not both.")
            rows = _layouts(zip_, names, next(iter(manifests), None))

            results = []
            result_size = 0
            for row in rows:
                key = _name_key(row.filename)
                ext = "." + key.rsplit(".", 1)[1] if "." in key else ""
                is_raw_instrument = ext in RAW_INSTRUMENT_SUFFIXES
                kind = RAW_INSTRUMENT_SUFFIXES[ext] if is_raw_instrument else TYPE_BY_SUFFIX[ext]
                if row.kind and row.kind != kind:
                    raise invalid("A manifest measurement kind does not match its filename extension.")
                raw_limit = MAX_INPUT if is_raw_instrument else evidence_runs.INPUT_LIMITS[kind]
                raw_member = _read(zip_, names[key], raw_limit)
                source_bytes: bytes | None = None
                source_format: str | None = None
                source_digest: str | None = None
                source_size: int | None = None
                source_media: str | None = None
                converter_prov: dict[str, Any] | None = None

                if is_raw_instrument:
                    if not isinstance(row.mapping, dict) or not row.mapping:
                        raise ApiError(
                            422,
                            "INVALID_LAB_IMPORT_ARCHIVE",
                            f"Raw instrument file '{row.filename}' ({ext}) requires an explicit 'mapping' object in manifest.json.",
                            {"filename": row.filename, "format": ext, "requires_mapping": True},
                        )
                    try:
                        if ext == ".xlsx":
                            from .lab_excel import convert_qpcr_xlsx

                            conv = convert_qpcr_xlsx(raw_member, row.mapping)
                            source_format = "xlsx"
                        else:
                            from .lab_instruments import convert_rdml

                            rdml_allowed = {
                                "experiment", "run", "reference_assay", "reference_assays",
                                "calibrator_sample_id", "assume_equal_doubling",
                                "reference_stability_confirmed", "efficiency_percent",
                                "qc", "biological_groups", "control_biological_group",
                                "estimate_cq_from_raw_adp",
                            }
                            unknown_keys = sorted(set(row.mapping) - rdml_allowed)
                            if unknown_keys:
                                raise ApiError(
                                    422,
                                    "INVALID_RDML_MAPPING",
                                    f"Unsupported RDML mapping key(s) for '{row.filename}': {', '.join(unknown_keys)}",
                                )
                            required = {"experiment", "run", "calibrator_sample_id"}
                            if not required.issubset(row.mapping) or not (
                                row.mapping.get("reference_assay") or row.mapping.get("reference_assays")
                            ):
                                raise ValueError(
                                    "RDML mapping requires experiment, run, calibrator_sample_id, "
                                    "and reference_assay or reference_assays."
                                )
                            conv = convert_rdml(raw_member, **row.mapping)
                            source_format = "rdml"
                    except ApiError as exc:
                        raise ApiError(
                            exc.status,
                            "LAB_IMPORT_MEASUREMENT_INVALID",
                            f"Raw instrument file {row.filename} could not be converted: {exc.message}",
                            {"filename": row.filename, "measurement_error": exc.code},
                        ) from None
                    except (TypeError, ValueError) as exc:
                        raise ApiError(
                            422,
                            "LAB_IMPORT_MEASUREMENT_INVALID",
                            f"Raw instrument file {row.filename} could not be converted: {exc}",
                            {"filename": row.filename, "measurement_error": "CONVERSION_FAILED"},
                        ) from None
                    source_bytes = raw_member
                    source_digest = sha256(raw_member)
                    source_size = len(raw_member)
                    source_media = evidence_runs.SOURCE_MEDIA_TYPES.get(ext, "application/octet-stream")
                    converter_prov = conv.get("provenance") if isinstance(conv.get("provenance"), dict) else None
                    data = canonical(conv["measurement"]).encode("utf-8")
                    if len(data) > evidence_runs.INPUT_LIMITS["qpcr"]:
                        raise too_large("Converted qPCR JSON exceeds the 1 MiB measurement limit.")
                else:
                    data = raw_member

                try:
                    analysis, algorithm, version, dependencies = evidence_runs.parse_measurement(kind, data)
                    digest = sha256(data)
                    provenance = evidence_runs.Provenance(
                        algorithm=algorithm,
                        parser_version=version,
                        openmollab_version=__version__,
                        dependencies=dependencies,
                        instrument=row.instrument or (f"Source {source_format.upper()} SHA-256: {source_digest}" if source_format and source_digest else None),
                        input_sha256=digest,
                        source_filename=row.filename if source_bytes is not None else None,
                        source_format=source_format,
                        source_sha256=source_digest,
                        source_size=source_size,
                        source_media_type=source_media,
                        converter_provenance=converter_prov,
                    ).model_dump(mode="json")
                    result = canonical({
                        "schema_version": 1, "kind": kind, "input_sha256": digest,
                        "provenance": provenance, "analysis": analysis,
                    }).encode("utf-8")
                except ApiError as exc:
                    raise ApiError(exc.status, "LAB_IMPORT_MEASUREMENT_INVALID",
                                   f"Measurement {row.filename} could not be parsed.",
                                   {"filename": row.filename, "measurement_error": exc.code}) from None
                result_size += len(result)
                if len(result) > evidence_runs.RESULT_LIMIT or result_size > MAX_RESULT:
                    raise too_large("Parsed measurements exceed the result size limit.")
                view = PreviewFile(
                    filename=row.filename,
                    kind=kind,
                    label=row.label or row.filename,
                    instrument=row.instrument or None,
                    input_sha256=digest,
                    input_size=len(data),
                    source_format=source_format,
                    source_sha256=source_digest,
                    source_size=source_size,
                )
                results.append(Prepared(view, data, result, canonical(provenance), source_bytes=source_bytes))
            return results
    # Invalid containers and metadata are reported without leaving a partially visible batch.
    except (ValueError, UnicodeError, RecursionError, zipfile.BadZipFile, RuntimeError, NotImplementedError,
            EOFError, csv.Error, zlib.error, ValidationError):
        raise invalid("Could not read the laboratory ZIP or manifest.") from None


def preflight_instrument_batch(files: list[tuple[str, bytes]]) -> dict[str, Any]:
    """Inspect a heterogeneous batch of candidate instrument files without writing to storage.

    Reports per-file format classification, SHA-256, validity/mapping requirements, and ensures
    invalid or unsupported members are explicitly surfaced instead of silently mixed.
    """
    items: list[dict[str, Any]] = []
    ready_count = 0
    needs_mapping_count = 0
    invalid_count = 0
    for filename, raw in files:
        ext = "." + filename.rsplit(".", 1)[1].lower() if "." in filename else ""
        digest = sha256(raw)
        entry: dict[str, Any] = {
            "filename": filename,
            "extension": ext,
            "size_bytes": len(raw),
            "sha256": digest,
        }
        if ext in TYPE_BY_SUFFIX:
            kind = TYPE_BY_SUFFIX[ext]
            try:
                evidence_runs.parse_measurement(kind, raw)
                entry.update({"detected_format": kind, "status": "ready", "requires_mapping": False})
                ready_count += 1
            except ApiError as exc:
                entry.update({"detected_format": kind, "status": "invalid", "error_code": exc.code, "error": exc.message})
                invalid_count += 1
        elif ext in {".rdml", ".rdm"}:
            try:
                from .lab_instruments import inspect_rdml

                info = inspect_rdml(raw)
                entry.update({
                    "detected_format": "rdml",
                    "status": "needs_mapping",
                    "requires_mapping": True,
                    "experiments": info["experiments"],
                })
                needs_mapping_count += 1
            except ApiError as exc:
                entry.update({"detected_format": "rdml", "status": "invalid", "error_code": exc.code, "error": exc.message})
                invalid_count += 1
            except ValueError as exc:
                entry.update({"detected_format": "rdml", "status": "invalid", "error_code": "INVALID_RDML",
                              "error": str(exc), "requires_mapping": False})
                invalid_count += 1
        elif ext == ".xlsx":
            from .lab_excel import check_xlsx_container

            try:
                check_xlsx_container(raw)
            except ApiError as exc:
                entry.update({"detected_format": "xlsx", "status": "invalid", "error_code": exc.code,
                              "error": exc.message, "requires_mapping": False})
                invalid_count += 1
            else:
                entry.update({"detected_format": "xlsx", "status": "needs_mapping", "requires_mapping": True})
                needs_mapping_count += 1
        else:
            entry.update({
                "detected_format": "unsupported",
                "status": "unsupported",
                "requires_mapping": False,
                "error": f"Extension '{ext or '(none)'}' is not a supported laboratory measurement format.",
            })
            invalid_count += 1
        items.append(entry)
    return {
        "total": len(items),
        "ready_count": ready_count,
        "needs_mapping_count": needs_mapping_count,
        "invalid_count": invalid_count,
        "batch_ready_without_mapping": invalid_count == 0 and needs_mapping_count == 0 and ready_count > 0,
        "batch_valid_with_mapping": invalid_count == 0 and (ready_count + needs_mapping_count) > 0,
        "files": items,
    }


def preview_batch(store, project_id, raw):
    with store.tx() as db:
        ensure_project(db, project_id)
    batch = prepare(raw)
    return Preview(sha256=sha256(raw), count=len(batch), files=[entry.preview for entry in batch])


def commit_batch(store, project_id, raw, digest, *, allow_duplicate: bool = False):
    if len(raw) > MAX_ZIP:
        raise too_large("The compressed laboratory archive exceeds 6 MiB.")
    actual = sha256(raw)
    if not SHA.fullmatch(digest) or not hmac.compare_digest(actual, digest):
        raise ApiError(409, "LAB_IMPORT_CONFIRMATION_REQUIRED", "Confirm the unchanged archive from the preview.")
    with store.tx() as db:
        ensure_active_project(db, project_id)
    batch = prepare(raw)
    runs = []
    created_count = 0
    reused_count = 0
    # A single transaction publishes all metadata. Content-addressed blob writes are immutable;
    # unreferenced bytes after a storage fault are not visible and are excluded from backups.
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        for entry in batch:
            view = entry.preview
            if not allow_duplicate:
                existing = db.execute(
                    "SELECT id,input_size,result_sha256,result_size FROM evidence_runs "
                    "WHERE project_id=? AND kind=? AND filename=? AND label=? AND input_sha256=? AND provenance_json=? "
                    "ORDER BY created_at ASC, id ASC LIMIT 1",
                    (project_id, view.kind, view.filename, view.label, view.input_sha256, entry.provenance_json),
                ).fetchone()
                if existing is not None:
                    # Verify the frozen identity before any repair. Never overwrite an archive
                    # with a newly computed but different result, or silently create another run.
                    if (existing["input_size"] != len(entry.input_bytes)
                            or existing["result_size"] != len(entry.result_bytes)
                            or existing["result_sha256"] != sha256(entry.result_bytes)):
                        raise ApiError(409, "LAB_IMPORT_INTEGRITY_CONFLICT",
                                       "Recomputed measurement disagrees with the archived result; no record was replaced.")
                    store.put_blob(entry.input_bytes)
                    store.put_blob(entry.result_bytes)
                    if entry.source_bytes is not None:
                        store.put_blob(entry.source_bytes)
                    runs.append(evidence_runs.require_evidence(db, project_id, existing["id"]))
                    reused_count += 1
                    continue
            if entry.source_bytes is not None:
                store.put_blob(entry.source_bytes)
            result_hash = store.put_blob(entry.result_bytes)
            input_digest = store.put_blob(entry.input_bytes)
            assert input_digest == view.input_sha256
            ident = uid()
            db.execute("""INSERT INTO evidence_runs
                (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
                 result_sha256,result_size,provenance_json,created_at) VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?)""",
                       (ident, project_id, view.kind, view.label, view.filename, evidence_runs.INPUT_TYPES[view.kind],
                        input_digest, view.input_size, result_hash, len(entry.result_bytes), entry.provenance_json, now()))
            runs.append(evidence_runs.require_evidence(db, project_id, ident))
            created_count += 1
    return Imported(sha256=actual, count=len(runs), runs=runs, created_count=created_count, reused_count=reused_count)


async def _body(request):
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() not in {
        "application/zip", "application/octet-stream", "application/x-zip-compressed",
    }:
        raise ApiError(415, "LAB_IMPORT_CONTENT_TYPE", "Supply a ZIP archive.")
    return await request.body()


@router.post("/projects/{project_id}/lab-import/preview", response_model=Preview)
async def preview(project_id: str, request: Request):
    return await run_in_threadpool(preview_batch, store_for(request), project_id, await _body(request))


@router.post("/projects/{project_id}/lab-import/commit", status_code=201, response_model=Imported)
async def commit(project_id: str, request: Request):
    allow_dup = request.headers.get(ALLOW_DUPLICATE_HEADER, "").strip().lower() in {"1", "true", "yes"}
    return await run_in_threadpool(
        commit_batch,
        store_for(request),
        project_id,
        await _body(request),
        request.headers.get(HEADER, ""),
        allow_duplicate=allow_dup,
    )
