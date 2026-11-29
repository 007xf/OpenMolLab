"""Transfer immutable measured data and archived report snapshots, without restoring live design jobs."""
import base64
import hmac
import json
from pathlib import PureWindowsPath
from typing import Annotated

from pydantic import Field, StringConstraints

from . import evidence_runs as evidence
from . import schema
from . import sequence_models as m
from .storage import ApiError, canonical, sha256, uid

SCHEMA = schema.EXCHANGE_ARCHIVE_SCHEMA
MAX_RUNS = 100
MAX_REPORTS = 50
Hex = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Id = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Label = Annotated[str, StringConstraints(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")]
Timestamp = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+00:00$")]
REPORT_MAX = 3 * 1024 * 1024


class Blob(m.Model):
    sha256: Hex
    data: str = Field(min_length=4, max_length=8_388_608)


class Run(m.Model):
    kind: evidence.Kind
    label: Label
    filename: Label
    created_at: Timestamp
    input: Blob
    result: Blob


class Snapshot(m.Model):
    created_at: Timestamp
    original: Blob
    links: dict[Id, Annotated[int, Field(strict=True, ge=0, lt=MAX_RUNS)]] = Field(max_length=25)


class Archive(m.Model):
    runs: list[Run] = Field(max_length=MAX_RUNS)
    reports: list[Snapshot] = Field(max_length=MAX_REPORTS)


def pack(digest, raw):
    return {"sha256": digest, "data": base64.b64encode(raw).decode("ascii")}


def unpack(blob, limit):
    raw = base64.b64decode(blob.data, validate=True)
    if not 0 < len(raw) <= limit or not hmac.compare_digest(sha256(raw), blob.sha256):
        raise ValueError("Archive blob failed validation")
    return raw


def members(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
        raise ValueError("Unsupported archived report")
    expected = snapshot.get("measured_evidence", [])
    if not isinstance(expected, list) or len(expected) > 25:
        raise ValueError("Invalid measured evidence")
    found = {}
    for row in expected:
        ident = row["id"]
        if ident in found:
            raise ValueError("Duplicate evidence link")
        found[ident] = row
    return found


def validate(archive, load, verify_input=True):
    runs = []
    for run in archive.runs:
        if PureWindowsPath(run.filename).name != run.filename or run.filename in {".", ".."}:
            raise ValueError("Not a safe display filename")
        raw = unpack(run.input, evidence.INPUT_LIMITS[run.kind])
        result = unpack(run.result, evidence.RESULT_LIMIT)
        value = load(result)
        if (value["schema_version"] != 1 or value["kind"] != run.kind
                or value["input_sha256"] != run.input.sha256 or not isinstance(value["analysis"], dict)):
            raise ValueError("Evidence result and input disagree")
        provenance = evidence.Provenance.model_validate(value["provenance"])
        if provenance.input_sha256 != run.input.sha256:
            raise ValueError("Evidence provenance and input disagree")
        # Validate acquired file format independently; do not overwrite the frozen result.
        if verify_input:
            evidence.parse_measurement(run.kind, raw)
        runs.append((raw, result, canonical(provenance.model_dump(mode="json"))))
    snapshots = []
    for report in archive.reports:
        original = unpack(report.original, REPORT_MAX)
        manifest = members(load(original))
        if report.links.keys() != manifest.keys():
            raise ValueError("Report links and archived measurement list disagree")
        for ident, index in report.links.items():
            if index >= len(archive.runs):
                raise ValueError("Missing result linked by report")
            linked = archive.runs[index]
            source = manifest[ident]
            if (linked.kind, linked.input.sha256, linked.result.sha256, linked.label, linked.filename) != (
                source["kind"], source["input_sha256"], source["result_sha256"], source["label"], source["filename"]
            ):
                raise ValueError("Report links to a different measured result")
        snapshots.append(original)
    return runs, snapshots


def collect(db, store, project, budget):
    runs = db.execute("SELECT * FROM evidence_runs WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                      (project, MAX_RUNS + 1)).fetchall()
    original_reports = db.execute("SELECT * FROM report_snapshots WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                                  (project, MAX_REPORTS + 1)).fetchall()
    imported_reports = db.execute("SELECT * FROM imported_reports WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                                  (project, MAX_REPORTS + 1)).fetchall()
    if len(runs) > MAX_RUNS or len(original_reports) + len(imported_reports) > MAX_REPORTS:
        raise ApiError(413, "PROJECT_ARCHIVE_TOO_LARGE", "Too many archives for one portable package.")
    remaining = budget

    def blob(digest):
        nonlocal remaining
        try:
            size = store.blob_path(digest).stat().st_size
        except FileNotFoundError:
            raise ApiError(409, "BLOB_MISSING", "Archived content is unavailable.") from None
        remaining -= ((size + 2) // 3) * 4
        if remaining < 0:
            raise ApiError(413, "PROJECT_ARCHIVE_TOO_LARGE", "Project archive exceeds 6 MiB; use workspace backup.")
        return store.get_blob(digest)

    run_ids = {r["id"]: index for index, r in enumerate(runs)}
    measured = []
    for row in runs:
        record = {k: row[k] for k in ("kind", "label", "filename", "created_at")}
        for artifact in ("input", "result"):
            digest = row[f"{artifact}_sha256"]
            record[artifact] = pack(digest, blob(digest))
        measured.append(record)
    reports = []
    tagged_reports = [(True, r) for r in original_reports] + [(False, r) for r in imported_reports]
    for local, row in tagged_reports:
        digest = json.loads(row["files"])["json"]["sha256"] if local else row["source_sha256"]
        raw = blob(digest)
        expected = members(json.loads(raw))
        links = {k: k for k in expected} if local else json.loads(row["evidence_links"])
        if links.keys() != expected.keys() or set(links.values()) - run_ids.keys():
            raise ApiError(409, "ARCHIVE_LINK_MISSING", "The report is missing a linked measurement.")
        reports.append({"created_at": row["created_at"], "original": pack(digest, raw),
                        "links": {k: run_ids[v] for k, v in links.items()}})
    return {"runs": measured, "reports": reports}


def restore(db, store, project, archive, validated):
    inputs, snapshots = validated
    ids = [uid() for _ in archive.runs]
    for ident, run, (raw, result, provenance) in zip(ids, archive.runs, inputs, strict=True):
        db.execute("""INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?)""",
                   (ident, project, run.kind, run.label, run.filename, evidence.INPUT_TYPES[run.kind],
                    store.put_blob(raw), len(raw), store.put_blob(result), len(result), provenance, run.created_at))
    for report, original in zip(archive.reports, snapshots, strict=True):
        db.execute("INSERT INTO imported_reports VALUES(?,?,?,?,?)",
                   (uid(), project, store.put_blob(original),
                    canonical({old: ids[index] for old, index in report.links.items()}), report.created_at))
