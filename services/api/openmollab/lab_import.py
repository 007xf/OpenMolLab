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
from typing import Annotated, Literal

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
TYPE_BY_SUFFIX: dict[str, Literal["sanger", "qpcr"]] = {".ab1": "sanger", ".json": "qpcr"}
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


class Preview(BaseModel):
    sha256: str
    count: int
    files: list[PreviewFile]


class Imported(BaseModel):
    sha256: str
    count: int
    runs: list[evidence_runs.ArchivedRun]


@dataclass(frozen=True, slots=True)
class Prepared:
    preview: PreviewFile
    input_bytes: bytes
    result_bytes: bytes
    provenance_json: str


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
                if key not in MANIFESTS and not any(key.endswith(s) for s in TYPE_BY_SUFFIX):
                    raise invalid("Use only root-level .ab1 and compatible qPCR .json files, with an optional manifest.")
                names[key] = entry
            manifests = MANIFESTS.intersection(names)
            if len(manifests) > 1:
                raise invalid("Choose manifest.json or manifest.csv, not both.")
            rows = _layouts(zip_, names, next(iter(manifests), None))

            results = []
            result_size = 0
            for row in rows:
                key = _name_key(row.filename)
                kind = TYPE_BY_SUFFIX["." + key.rsplit(".", 1)[1]]
                if row.kind and row.kind != kind:
                    raise invalid("A manifest measurement kind does not match its filename extension.")
                data = _read(zip_, names[key], evidence_runs.INPUT_LIMITS[kind])
                try:
                    analysis, algorithm, version, dependencies = evidence_runs.parse_measurement(kind, data)
                    digest = sha256(data)
                    provenance = evidence_runs.Provenance(
                        algorithm=algorithm, parser_version=version, openmollab_version=__version__,
                        dependencies=dependencies, instrument=row.instrument or None, input_sha256=digest,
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
                view = PreviewFile(filename=row.filename, kind=kind, label=row.label or row.filename,
                                   instrument=row.instrument or None, input_sha256=digest, input_size=len(data))
                results.append(Prepared(view, data, result, canonical(provenance)))
            return results
    # Invalid containers and metadata are reported without leaving a partially visible batch.
    except (ValueError, UnicodeError, RecursionError, zipfile.BadZipFile, RuntimeError, NotImplementedError,
            EOFError, csv.Error, zlib.error, ValidationError):
        raise invalid("Could not read the laboratory ZIP or manifest.") from None


def preview_batch(store, project_id, raw):
    with store.tx() as db:
        ensure_project(db, project_id)
    batch = prepare(raw)
    return Preview(sha256=sha256(raw), count=len(batch), files=[entry.preview for entry in batch])


def commit_batch(store, project_id, raw, digest):
    if len(raw) > MAX_ZIP:
        raise too_large("The compressed laboratory archive exceeds 6 MiB.")
    actual = sha256(raw)
    if not SHA.fullmatch(digest) or not hmac.compare_digest(actual, digest):
        raise ApiError(409, "LAB_IMPORT_CONFIRMATION_REQUIRED", "Confirm the unchanged archive from the preview.")
    with store.tx() as db:
        ensure_active_project(db, project_id)
    batch = prepare(raw)
    runs = []
    # A single transaction publishes all metadata. Content-addressed blob writes are immutable;
    # unreferenced bytes after a storage fault are not visible and are excluded from backups.
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        for entry in batch:
            view = entry.preview
            result_hash = store.put_blob(entry.result_bytes)
            digest = store.put_blob(entry.input_bytes)
            assert digest == view.input_sha256
            ident = uid()
            db.execute("""INSERT INTO evidence_runs
                (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
                 result_sha256,result_size,provenance_json,created_at) VALUES (?,?,NULL,?,?,?,?,?,?,?,?,?,?)""",
                       (ident, project_id, view.kind, view.label, view.filename, evidence_runs.INPUT_TYPES[view.kind],
                        digest, view.input_size, result_hash, len(entry.result_bytes), entry.provenance_json, now()))
            runs.append(evidence_runs.require_evidence(db, project_id, ident))
    return Imported(sha256=actual, count=len(runs), runs=runs)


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
    return await run_in_threadpool(commit_batch, store_for(request), project_id, await _body(request),
                                   request.headers.get(HEADER, ""))
