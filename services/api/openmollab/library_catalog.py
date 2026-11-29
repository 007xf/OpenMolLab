"""Offline, metadata-only reference catalogs; never a design or alignment input."""
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import Field, StringConstraints

from . import schema
from . import sequence_models as m
from .sequences import ensure_project, parse_records
from .storage import ApiError, canonical, now, sha256, store_for

router = APIRouter(tags=["Local reference library"])
PATH = "/projects/{project_id}/reference-library"
MAX_BYTES = 2_000_000
MAX_RECORDS = 500
MAX_COLLECTIONS = 64
MAX_VERSIONS = 40
MAX_PROJECT_BYTES = 96 * 1024 * 1024
MAX_ANNOTATIONS = 8_000
MAX_PARTS = 20_000
MAX_METADATA_BYTES = 3_000_000

Key = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
Format = Literal["fasta", "genbank"]
Search = Annotated[str, Query(max_length=120)]
Offset = Annotated[int, Query(ge=0, le=10_000)]
Limit = Annotated[int, Query(ge=1, le=100)]
VersionNumber = Annotated[int, Path(ge=1, le=MAX_VERSIONS)]
RecordNumber = Annotated[int, Path(ge=1, le=MAX_RECORDS)]

SCHEMA = schema.LIBRARY_CATALOG_SCHEMA
VERSION_FIELDS = ("key", "title", "version", "format", "original_sha256",
                  "original_size", "record_count", "created_at")


class VersionInput(m.Model):
    key: Key
    title: m.Name
    format: Format
    expected_version: int = Field(strict=True, ge=0, le=MAX_VERSIONS)
    text: str = Field(min_length=1, max_length=MAX_BYTES)


def _clean_text(value, cap=256):
    if not isinstance(value, str):
        return ""
    # Plain labels only. Never return qualifiers carrying base sequences or translations.
    return " ".join("".join(c for c in value if c.isprintable()).split())[:cap]


def _record_data(records):
    if len(records) > MAX_RECORDS:
        raise ApiError(413, "LIBRARY_RECORD_LIMIT", "A reference version can hold at most 500 records.")
    rows, features_seen, parts_seen, metadata_seen = [], 0, 0, 0
    for n, record in enumerate(records, start=1):
        source = record["source"]
        labels = {
            "record_id": _clean_text(source.get("record_id")),
            "accession": _clean_text(source.get("accession_version") or source.get("record_id")),
            "organism": _clean_text(source.get("organism")),
            "description": _clean_text(source.get("description"), 512),
        }
        metadata = {
            "record_number": n,
            "name": _clean_text(record["name"]),
            **labels,
            "molecule_type": source.get("molecule_type", "DNA"),
            "topology": record["topology"],
            "length": record["length"],
            "sha256": record["sha256"],
            "annotation_count": len(record["features"]),
            "warnings": record["warnings"],
        }
        features = []
        features_seen += len(record["features"])
        for feature in record["features"]:
            parts_seen += len(feature["segments"])
            quals = feature.get("qualifiers", {})
            label = ""
            for label_key in ("label", "gene", "product"):
                values = quals.get(label_key)
                label = _clean_text(values[0]) if values else ""
                if label:
                    break
            item = {k: feature[k] for k in ("type", "segments", "operator", "original_index") if k in feature}
            if label:
                item["label"] = label
            features.append(item)
        if features_seen > MAX_ANNOTATIONS or parts_seen > MAX_PARTS:
            raise ApiError(413, "LIBRARY_ANNOTATION_LIMIT", "Reference annotations exceed the snapshot limit.")
        info, ann = canonical(metadata), canonical(features)
        key = " ".join((metadata["name"], metadata["record_id"], metadata["accession"], metadata["organism"],
                        metadata["description"], *(f.get("label", "") for f in features))).casefold()
        metadata_seen += sum(len(x.encode("utf-8")) for x in (info, ann, key))
        if metadata_seen > MAX_METADATA_BYTES:
            raise ApiError(413, "LIBRARY_METADATA_LIMIT", "Reference metadata exceeds the snapshot limit.")
        rows.append((n, info, ann, key))
    return rows


def _version(db, project_id, key, version):
    row = db.execute("SELECT * FROM library_versions WHERE project_id=? AND key=? AND version=?",
                     (project_id, key, version)).fetchone()
    if row is None:
        raise ApiError(404, "LIBRARY_VERSION_NOT_FOUND", "Reference version was not found in this project.")
    return row


def _summary(row):
    return {field: row[field] for field in VERSION_FIELDS}


@router.get(PATH)
def collections(project_id: str, request: Request, q: Search = "", offset: Offset = 0, limit: Limit = 50):
    needle = q.strip().casefold()
    # Search only the latest snapshots; old releases remain accessible explicitly by version.
    from_sql = """
    FROM library_versions AS v
    WHERE v.project_id=?
      AND v.version=(SELECT MAX(x.version) FROM library_versions x
                     WHERE x.project_id=v.project_id AND x.key=v.key)
      AND (?='' OR instr(v.key,?)>0 OR instr(v.title_search,?)>0
           OR EXISTS (SELECT 1 FROM library_records r WHERE r.project_id=v.project_id
                      AND r.key=v.key AND r.version=v.version AND instr(r.search_text,?)>0))
    """
    args = (project_id, needle, needle, needle, needle)
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        total = db.execute("SELECT count(*) " + from_sql, args).fetchone()[0]
        rows = db.execute("SELECT v.* " + from_sql + " ORDER BY v.key LIMIT ? OFFSET ?",
                          (*args, limit, offset)).fetchall()
    return {"items": [{**_summary(row), "latest_version": row["version"]} for row in rows],
            "total": total, "offset": offset, "limit": limit}


@router.post(PATH, status_code=201)
def add_version(project_id: str, body: VersionInput, request: Request, response: Response):
    store = store_for(request)
    with store.tx() as db:
        ensure_project(db, project_id)
    try:
        raw = body.text.encode("utf-8")
    except UnicodeError as exc:
        raise ApiError(422, "LIBRARY_ENCODING_INVALID", "Reference files need valid UTF-8 text.") from exc
    if len(raw) > MAX_BYTES:
        raise ApiError(413, "LIBRARY_SIZE_LIMIT", "Reference files may be at most 2,000,000 bytes.")
    records = parse_records(m.ImportInput(format=body.format, text=body.text))
    data = _record_data(records)
    digest = sha256(raw)
    with store.tx(write=True) as db:
        project = ensure_project(db, project_id)
        if project["archived"]:
            raise ApiError(409, "PROJECT_ARCHIVED", "Restore the project before adding reference versions.")
        latest = db.execute("SELECT COALESCE(MAX(version),0) FROM library_versions WHERE project_id=? AND key=?",
                            (project_id, body.key)).fetchone()[0]
        if latest != body.expected_version:
            raise ApiError(409, "LIBRARY_VERSION_CONFLICT", "Refresh the collection before adding another version.",
                           {"expected_version": body.expected_version, "latest_version": latest})
        if not latest:
            count = db.execute("SELECT count(DISTINCT key) FROM library_versions WHERE project_id=?",
                               (project_id,)).fetchone()[0]
            if count >= MAX_COLLECTIONS:
                raise ApiError(413, "LIBRARY_COLLECTION_LIMIT", "This project has reached its reference collection limit.")
        if latest >= MAX_VERSIONS:
            raise ApiError(413, "LIBRARY_VERSION_LIMIT", "This collection has reached its version limit.")
        used = db.execute("SELECT COALESCE(sum(original_size),0) FROM library_versions WHERE project_id=?",
                          (project_id,)).fetchone()[0]
        if used + len(raw) > MAX_PROJECT_BYTES:
            raise ApiError(413, "LIBRARY_PROJECT_SIZE_LIMIT", "This project has reached its reference storage limit.")
        version = latest + 1
        store.put_blob(raw)
        db.execute("""INSERT INTO library_versions(project_id,key,version,title,title_search,format,
                     original_sha256,original_size,record_count,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (project_id, body.key, version, body.title, body.title.casefold(), body.format,
                    digest, len(raw), len(data), now()))
        db.executemany("""INSERT INTO library_records(project_id,key,version,record_number,metadata_json,
                          annotations_json,search_text) VALUES (?,?,?,?,?,?,?)""",
                       ((project_id, body.key, version, *row) for row in data))
        result = _summary(_version(db, project_id, body.key, version))
    response.headers["Location"] = (f"/api/v1/projects/{project_id}/reference-library/{body.key}"
                                    f"/versions/{version}/records")
    return result


@router.get(PATH + "/{key}/versions")
def versions(project_id: str, key: Key, request: Request):
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        rows = db.execute("SELECT * FROM library_versions WHERE project_id=? AND key=? ORDER BY version DESC",
                          (project_id, key)).fetchall()
    if not rows:
        raise ApiError(404, "LIBRARY_NOT_FOUND", "Reference collection was not found in this project.")
    return {"items": [_summary(row) for row in rows], "total": len(rows)}


@router.get(PATH + "/{key}/versions/{version}/records")
def list_records(project_id: str, key: Key, version: VersionNumber, request: Request,
                 q: Search = "", offset: Offset = 0, limit: Limit = 50):
    needle = q.strip().casefold()
    condition = " FROM library_records WHERE project_id=? AND key=? AND version=? AND (?='' OR instr(search_text,?)>0)"
    args = (project_id, key, version, needle, needle)
    with store_for(request).tx() as db:
        head = _summary(_version(db, project_id, key, version))
        total = db.execute("SELECT count(*)" + condition, args).fetchone()[0]
        rows = db.execute("SELECT metadata_json" + condition + " ORDER BY record_number LIMIT ? OFFSET ?",
                          (*args, limit, offset)).fetchall()
    return {"items": [json.loads(row[0]) for row in rows], "total": total, "reference": head,
            "offset": offset, "limit": limit}


@router.get(PATH + "/{key}/versions/{version}/records/{record_number}")
def record_detail(project_id: str, key: Key, version: VersionNumber, record_number: RecordNumber, request: Request):
    with store_for(request).tx() as db:
        head = _summary(_version(db, project_id, key, version))
        row = db.execute("SELECT metadata_json,annotations_json FROM library_records "
                         "WHERE project_id=? AND key=? AND version=? AND record_number=?",
                         (project_id, key, version, record_number)).fetchone()
    if row is None:
        raise ApiError(404, "LIBRARY_RECORD_NOT_FOUND", "Reference record was not found in this version.")
    return {**json.loads(row["metadata_json"]), "annotations": json.loads(row["annotations_json"]),
            "coordinates": "zero_based_half_open", "reference": head}
