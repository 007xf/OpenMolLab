"""Project and immutable DNA revision API. All stored intervals are on the forward strand."""
from __future__ import annotations

import base64
import io
import json
import re
import sqlite3
import warnings
from typing import Annotated, Literal

from Bio import BiopythonParserWarning, SeqIO
from Bio.Seq import Seq, UndefinedSequenceError
from Bio.SeqFeature import AfterPosition, BeforePosition, ExactPosition, SeqFeature
from Bio.SeqRecord import SeqRecord
from fastapi import APIRouter, Query, Request
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from . import formats, schema
from . import sequence_models as m
from .storage import ApiError, canonical, load_strict_json, now, sha256, store_for, uid

router = APIRouter(tags=["Projects and DNA"])
SCHEMA = schema.SEQUENCES_SCHEMA
ALPHABET = frozenset("ACGTRYSWKMBDHVN")
MAX_FILE = 4_000_000
MAX_RECORDS = 2048
BOUNDS = {"exact": ExactPosition, "before": BeforePosition, "after": AfterPosition}
BOUND_NAMES: dict[type, Literal["exact", "before", "after"]] = {
    ExactPosition: "exact",
    BeforePosition: "before",
    AfterPosition: "after",
}
SUMMARY = """s.id, s.project_id, r.revision, r.name, r.sha256, r.topology, r.length,
             r.created_at, r.archived"""
RECORDS = """FROM sequences s JOIN sequence_revisions r ON r.sequence_id=s.id
             JOIN sequence_imports i ON i.id=s.batch_id"""
PageLimit = Annotated[int, Query(ge=1, le=250)]
PageOffset = Annotated[int, Query(ge=0)]
RevisionQuery = Annotated[int | None, Query(ge=1)]


def invalid(message, details=None):
    return ApiError(422, "INVALID_SEQUENCE_INPUT", message, details or {})


def ensure_project(db: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise ApiError(404, "PROJECT_NOT_FOUND", "Project was not found.")
    return row


def ensure_active_project(db: sqlite3.Connection, project_id: str) -> sqlite3.Row:
    row = ensure_project(db, project_id)
    if row["archived"]:
        raise ApiError(409, "PROJECT_ARCHIVED", "Restore the archived project before modifying it.")
    return row


def get_revision(db, sequence_id, revision=None, project_id=None) -> dict:
    where = "s.id=? AND r.revision=" + ("s.current_revision" if revision is None else "?")
    args = [sequence_id] if revision is None else [sequence_id, revision]
    if project_id is not None:
        where += " AND s.project_id=?"
        args.append(project_id)
    row = db.execute(f"""SELECT {SUMMARY}, s.batch_id, s.original_record, i.original_sha256,
                         r.sequence, r.source, r.features, r.warnings {RECORDS} WHERE {where}""", args).fetchone()
    if row is None:
        raise ApiError(404, "SEQUENCE_NOT_FOUND", "Sequence or requested revision was not found.")
    result = dict(row)
    for key in ("features", "source", "warnings"):
        result[key] = json.loads(result[key])
    result.update(archived=bool(result["archived"]), normalization_version="iupac-dna-v1",
                  coordinate_system="zero_based_half_open")
    return result


def check_version(expected: int, actual: int) -> None:
    if expected != actual:
        raise ApiError(409, "REVISION_CONFLICT", "Reload the current revision before editing.",
                       {"expected_revision": expected, "current_revision": actual})


def normalized(text: str, record_number: int = 1) -> str:
    # Only ASCII whitespace and ASCII case are normalized; Unicode lookalikes are invalid.
    clean = re.sub(r"[ \t\r\n\f\v]+", "", text)
    if not clean:
        raise invalid("DNA record is empty.", {"record": record_number})
    if len(clean) > 2_000_000:
        raise ApiError(413, "RECORD_TOO_LARGE", "A DNA record may contain at most 2,000,000 bases.")
    bad = re.search(r"[^ACGTRYSWKMBDHVNacgtryswkmbdhvn]", clean)
    if bad:
        raise invalid("Invalid DNA symbol (offset excludes whitespace).",
                      {"record": record_number, "offset": bad.start(), "symbol": bad.group()})
    return clean.upper()


@router.post("/projects", response_model=m.Project, status_code=201)
def create_project(body: m.ProjectInput, request: Request):
    project_id = uid()
    with store_for(request).tx(write=True) as db:
        db.execute("INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
                   (project_id, body.name, body.description, now()))
        return dict(ensure_project(db, project_id))


@router.get("/projects", response_model=m.ProjectPage)
def list_projects(request: Request, offset: PageOffset = 0, limit: PageLimit = 50, include_archived: bool = False):
    where = "" if include_archived else "WHERE archived=0"
    with store_for(request).tx() as db:
        total = db.execute(f"SELECT COUNT(*) FROM projects {where}").fetchone()[0]
        rows = db.execute(f"SELECT * FROM projects {where} ORDER BY created_at,id LIMIT ? OFFSET ?", (limit, offset))
        return {"items": [dict(x) for x in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/projects/{project_id}", response_model=m.Project)
def project(project_id: str, request: Request):
    with store_for(request).tx() as db:
        return dict(ensure_project(db, project_id))


@router.patch("/projects/{project_id}", response_model=m.Project)
def edit_project(project_id: str, body: m.ProjectUpdate, request: Request):
    updates = body.model_dump(exclude_none=True, exclude={"expected_revision"})
    if not updates:
        raise invalid("Supply a project field to update.")
    with store_for(request).tx(write=True) as db:
        current = dict(ensure_project(db, project_id))
        check_version(body.expected_revision, current["revision"])
        current.update(updates)
        db.execute("UPDATE projects SET name=?,description=?,archived=?,revision=revision+1 WHERE id=?",
                   (current["name"], current["description"], current["archived"], project_id))
        return dict(ensure_project(db, project_id))


def imported_feature(feature: SeqFeature, index: int) -> dict:
    location = feature.location
    if location is None:
        raise invalid("GenBank contains an unreadable feature location.", {"feature_index": index})
    # Retain the original record for less common boundary types unsupported by the editor.
    parts = []
    try:
        for part in location.parts:
            if part.ref_db:
                raise KeyError("remote database")
            parts.append(m.Part(start=int(part.start), end=int(part.end), strand=part.strand,
                                start_bound=BOUND_NAMES[type(part.start)], end_bound=BOUND_NAMES[type(part.end)],
                                ref=part.ref))
        return m.Feature(type=feature.type, segments=parts, operator=getattr(location, "operator", None),
                         qualifiers=feature.qualifiers).model_dump(exclude_none=True)
    except (KeyError, TypeError, ValidationError):
        return {"type": "misc_feature", "segments": [], "original_index": index, "qualifiers": {}}


def validate_features(features, length):
    if len(features) > 10000:
        raise invalid("Record exceeds 10,000 features.")
    for i, feature in enumerate(features):
        for segment in feature["segments"]:
            if segment["start"] > segment["end"] or (not segment.get("ref") and segment["end"] > length):
                raise invalid("Feature interval is outside the template.", {"feature_index": i})


def _merge_source_origin(origin: dict, body_source: m.Source, record_num: int) -> dict:
    for key, value in body_source.model_dump(exclude_none=True).items():
        if origin.get(key) and origin[key] != value:
            raise invalid("Declared source conflicts with file metadata.", {"field": key, "record": record_num})
        origin[key] = value
    return m.Origin.model_validate(origin).model_dump(exclude_none=True)


def parse_records(body: m.ImportInput):
    fmt = body.format
    if fmt == "snapgene":
        raw_bytes = formats.decode_base64_import(body.base64_data or "")
        parsed = formats.parse_snapgene_dna(raw_bytes, name_override=body.name, topology_override=body.topology)
        dna = normalized(parsed["raw_dna"], 1)
        digest = sha256(dna.encode("ascii"))
        validate_features(parsed["features"], len(dna))
        name = m.ProjectInput(name=parsed["name"]).name
        origin = _merge_source_origin(
            {"format": "snapgene", "record_id": name, "description": parsed["description"], "imported_sha256": digest},
            body.source,
            1,
        )
        return [{
            "name": name,
            "sequence": dna,
            "sha256": digest,
            "length": len(dna),
            "topology": parsed["topology"],
            "source": origin,
            "features": parsed["features"],
            "warnings": parsed["warnings"],
            "archived": False,
        }]

    text = body.text.lstrip("\ufeff")
    if fmt == "gff3":
        parsed = formats.parse_gff3(text, require_fasta=True, topology=body.topology)
        raw_recs = parsed["records"]
        if len(raw_recs) > MAX_RECORDS:
            raise ApiError(413, "TOO_MANY_RECORDS", f"Maximum {MAX_RECORDS} records per import.")
        if body.name is not None and len(raw_recs) != 1:
            raise invalid("A name override requires exactly one record.")
        out = []
        for n, rec in enumerate(raw_recs, start=1):
            dna = normalized(rec["raw_dna"], n)
            digest = sha256(dna.encode("ascii"))
            validate_features(rec["features"], len(dna))
            name = m.ProjectInput(name=body.name or rec["name"] or rec["id"] or "sequence").name
            origin = _merge_source_origin(
                {"format": "gff3", "record_id": rec["id"] or None, "description": rec["description"] or "", "imported_sha256": digest},
                body.source,
                n,
            )
            out.append({
                "name": name,
                "sequence": dna,
                "sha256": digest,
                "length": len(dna),
                "topology": body.topology or rec.get("topology") or "linear",
                "source": origin,
                "features": rec["features"],
                "warnings": [],
                "archived": False,
            })
        return out

    if fmt == "raw":
        source_records = [SeqRecord(Seq(""), id="", name="", description="")]
    else:
        expected_prefix = ">" if fmt == "fasta" else ("LOCUS " if fmt == "genbank" else "ID ")
        if not text.lstrip().startswith(expected_prefix):
            raise invalid("Input does not start with a record header for the selected format.")
        text = text.lstrip()
        if fmt in {"genbank", "embl"} and not text.rstrip().endswith("//"):
            raise invalid(f"{fmt.upper()} record is missing its terminator.")
        source_records = SeqIO.parse(io.StringIO(text), fmt)
    records = []
    try:
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always", BiopythonParserWarning)
            warn_cursor = 0
            for n, rec in enumerate(source_records, start=1):
                new_warnings = caught_warnings[warn_cursor:]
                warn_cursor = len(caught_warnings)
                nonstandard_locus = False
                for w_item in new_warnings:
                    if issubclass(w_item.category, BiopythonParserWarning):
                        msg = str(w_item.message)
                        if fmt == "genbank" and msg.startswith("Attempting to parse malformed locus line"):
                            nonstandard_locus = True
                        else:
                            raise BiopythonParserWarning(msg)
                if n > MAX_RECORDS:
                    raise ApiError(413, "TOO_MANY_RECORDS", f"Maximum {MAX_RECORDS} records per import.")
                molecule = str(rec.annotations.get("molecule_type", ""))
                mol_up = molecule.upper()
                is_mrna = mol_up == "MRNA"
                is_viral_rna = mol_up in {"SS-RNA", "DS-RNA", "CRNA", "VRNA", "RNA"}
                if molecule and "DNA" not in mol_up and not is_mrna and not is_viral_rna:
                    raise invalid(
                        "Only DNA and annotated GenBank/EMBL mRNA or viral RNA records are supported.",
                        {"record": n, "molecule_type": molecule},
                    )
                bases = text if fmt == "raw" else str(rec.seq)
                dna = normalized(bases.replace("U", "T").replace("u", "t") if (is_mrna or is_viral_rna) else bases, n)
                digest = sha256(dna.encode("ascii"))
                features = [imported_feature(feature, index) for index, feature in enumerate(rec.features)]
                validate_features(features, len(dna))
                topology = rec.annotations.get("topology")
                if topology and body.topology and topology != body.topology:
                    raise invalid(f"Topology conflicts with the {fmt} record.", {"record": n})
                if is_mrna and (body.topology or topology or "linear") != "linear":
                    raise invalid("Only linear mRNA records are supported.", {"record": n})
                name = body.name or rec.name or rec.id or "sequence"
                origin = {"format": fmt, "record_id": rec.id or None, "description": rec.description or "",
                          "imported_sha256": digest}
                if is_mrna:
                    origin["molecule_type"] = "mRNA"
                if fmt in {"genbank", "embl"}:
                    origin["accession_version"] = rec.id
                    if rec.annotations.get("organism"):
                        origin["organism"] = rec.annotations["organism"]
                # Validate external IDs and single-line metadata before committing any record.
                name = m.ProjectInput(name=name).name
                origin = _merge_source_origin(origin, body.source, n)
                limitations = []
                if is_viral_rna:
                    limitations.append(f"RNA_GENBANK_IMPORTED_AS_CDNA_T:{molecule}")
                if nonstandard_locus:
                    limitations.append("NONSTANDARD_GENBANK_LOCUS_SPACING")
                if any("original_index" in f for f in features):
                    limitations.append("OPAQUE_GENBANK_FEATURES_PRESERVED_IN_ORIGINAL")
                records.append({"name": name, "sequence": dna, "sha256": digest, "length": len(dna),
                                "topology": body.topology or topology or "linear", "source": origin,
                                "features": features, "warnings": limitations, "archived": False})
    except (ValueError, BiopythonParserWarning, UndefinedSequenceError, TypeError) as exc:
        raise invalid("Unable to parse nucleotide record or its metadata.", {"record": len(records)+1, "reason": str(exc)[:300]}) from exc
    if not records:
        raise invalid("Input contains no nucleotide records.")
    if body.name is not None and len(records) != 1:
        raise invalid("A name override requires exactly one record.")
    return records


def parse_single_record(body: m.ImportInput, *, label: str = "sequence input") -> dict:
    """Parse a nucleotide input and reject multi-record files instead of silently truncating."""
    records = parse_records(body)
    if len(records) != 1:
        raise ApiError(
            422,
            "MULTIPLE_SEQUENCE_RECORDS",
            f"Expected a single sequence record for {label}, found {len(records)}.",
            {"record_count": len(records)},
        )
    return records[0]


def parse_single_fastq_record(text: str, *, label: str = "FASTQ read") -> tuple[str, list[int]]:
    """Parse exactly one FASTQ record (single-line or wrapped); reject multi-record or malformed files."""
    raw_lines = [line.strip() for line in text.lstrip("\ufeff").splitlines() if line.strip()]
    if len(raw_lines) < 4 or not raw_lines[0].startswith("@"):
        raise ApiError(422, "INVALID_FASTQ", f"Malformed FASTQ record for {label} (expected @header and '+' separator).")
    idx = 1
    seq_parts: list[str] = []
    while idx < len(raw_lines) and not raw_lines[idx].startswith("+"):
        seq_parts.append(raw_lines[idx].upper())
        idx += 1
    if not seq_parts or idx >= len(raw_lines) or not raw_lines[idx].startswith("+"):
        raise ApiError(422, "INVALID_FASTQ", f"Malformed FASTQ record for {label} (missing sequence or '+' separator).")
    seq = "".join(seq_parts)
    idx += 1
    qual_parts: list[str] = []
    qual_len = 0
    while idx < len(raw_lines) and qual_len < len(seq):
        qual_parts.append(raw_lines[idx])
        qual_len += len(raw_lines[idx])
        idx += 1
    if qual_len != len(seq):
        raise ApiError(422, "INVALID_FASTQ", f"FASTQ sequence and quality lengths disagree for {label}.")
    if idx < len(raw_lines):
        if raw_lines[idx].startswith("@"):
            raise ApiError(
                422,
                "MULTIPLE_SEQUENCE_RECORDS",
                f"Expected a single FASTQ record for {label}, found multiple records.",
            )
        raise ApiError(422, "INVALID_FASTQ", f"Unexpected trailing content after FASTQ record for {label}.")
    qual_str = "".join(qual_parts)
    if any(not 33 <= ord(ch) <= 126 for ch in qual_str):
        raise ApiError(422, "INVALID_FASTQ", f"FASTQ quality bytes out of printable Phred+33 range for {label}.")
    phred = [min(93, ord(ch) - 33) for ch in qual_str]
    return seq, phred


def add_revision(db, sequence_id, revision, record):
    db.execute("""INSERT INTO sequence_revisions(sequence_id,revision,name,sequence,sha256,length,
                  topology,features,source,warnings,archived,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (sequence_id, revision, record["name"], record["sequence"], record["sha256"], record["length"],
                record["topology"], canonical(record["features"]), canonical(record["source"]),
                canonical(record["warnings"]), record["archived"], now()))
    db.execute("UPDATE sequences SET current_revision=? WHERE id=?", (revision, sequence_id))


def schema_with_inline_refs(schema):
    definitions = schema.get("$defs", {})
    def inline(item):
        if isinstance(item, list):
            return [inline(x) for x in item]
        if isinstance(item, dict):
            if "$ref" in item:
                return inline(definitions[item["$ref"].split("/")[-1]])
            return {key: inline(value) for key, value in item.items() if key != "$defs"}
        return item
    return inline(schema)


IMPORT_BODY = {"requestBody": {"required": True, "content": {
    "application/json": {"schema": schema_with_inline_refs(m.ImportInput.model_json_schema())},
    "multipart/form-data": {"schema": {"type": "object", "required": ["file", "format"], "properties": {
        "file": {"type": "string", "format": "binary"},
        "format": {"enum": ["raw", "fasta", "genbank", "embl", "snapgene", "gff3"]},
        "name": {"type": "string"}, "topology": {"enum": ["linear", "circular"]},
        "source": {"type": "string", "description": "JSON object with source metadata"}}}}
}}}


async def read_import(request):
    content_type = request.headers.get("content-type", "").partition(";")[0].lower()
    if content_type == "application/json":
        body = m.ImportInput.model_validate(load_strict_json(await request.body()))
        if body.format == "snapgene":
            raw = formats.decode_base64_import(body.base64_data or "")
        else:
            raw = body.text.encode("utf-8")
    elif content_type == "multipart/form-data":
        async with request.form(max_files=1, max_fields=5) as form:
            fields = dict(form)
            if len(fields) != len(form.multi_items()) or "text" in fields or "base64_data" in fields:
                raise invalid("Ambiguous multipart fields.")
            file = fields.pop("file", None)
            if not isinstance(file, UploadFile):
                raise invalid("Expected a file field named file.")
            raw = await file.read(MAX_FILE + 1)
            if len(raw) > MAX_FILE:
                raise ApiError(413, "IMPORT_TOO_LARGE", "Import exceeds 4 MB.")
            if "source" in fields:
                fields["source"] = load_strict_json(fields["source"])
            if fields.get("format") == "snapgene":
                fields["base64_data"] = base64.b64encode(raw).decode("ascii")
                fields.pop("text", None)
            else:
                fields["text"] = raw.decode("utf-8-sig")
            body = m.ImportInput.model_validate(fields)
    else:
        raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "Use application/json or multipart/form-data.")
    if len(raw) > MAX_FILE:
        raise ApiError(413, "IMPORT_TOO_LARGE", "Import exceeds 4 MB.")
    return body, raw


@router.post("/projects/{project_id}/sequences/import", response_model=m.Imported, status_code=201,
             openapi_extra=IMPORT_BODY)
async def import_sequences(project_id: str, request: Request):
    from starlette.concurrency import run_in_threadpool
    store = store_for(request)
    try:
        body, raw = await read_import(request)
    except (ValueError, UnicodeError, TypeError) as exc:
        raise invalid("Invalid input encoding, JSON, or import metadata.") from exc
    return await run_in_threadpool(commit_import, store, project_id, body, raw)


def commit_import(store, project_id, body, raw):
    with store.tx() as db:
        ensure_active_project(db, project_id)
    records = parse_records(body)
    digest = store.put_blob(raw)
    batch_id = uid()
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        db.execute("INSERT INTO sequence_imports(id,project_id,original_sha256,format,created_at) VALUES(?,?,?,?,?)",
                   (batch_id, project_id, digest, body.format, now()))
        result = []
        for n, record in enumerate(records, start=1):
            seq_id = uid()
            db.execute("INSERT INTO sequences(id,project_id,batch_id,original_record,current_revision) VALUES(?,?,?,?,1)",
                       (seq_id, project_id, batch_id, n))
            add_revision(db, seq_id, 1, record)
            result.append(get_revision(db, seq_id, 1))
        return {"batch_id": batch_id, "original_sha256": digest, "records": result,
                "warnings": sorted({warning for rec in records for warning in rec["warnings"]})}


@router.get("/projects/{project_id}/sequences", response_model=m.SequencePage)
def project_sequences(project_id: str, request: Request, offset: PageOffset = 0, limit: PageLimit = 50,
                      include_archived: bool = False):
    where = "WHERE s.project_id=? AND r.revision=s.current_revision"
    if not include_archived:
        where += " AND r.archived=0"
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        total = db.execute(f"SELECT COUNT(*) {RECORDS} {where}", (project_id,)).fetchone()[0]
        rows = db.execute(f"SELECT {SUMMARY} {RECORDS} {where} ORDER BY s.id LIMIT ? OFFSET ?",
                          (project_id, limit, offset))
        return {"items": [dict(x) for x in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/sequences/{sequence_id}", response_model=m.SequenceRecord)
def read_sequence(sequence_id: str, request: Request, revision: RevisionQuery = None):
    with store_for(request).tx() as db:
        return get_revision(db, sequence_id, revision)


@router.get("/sequences/{sequence_id}/revisions", response_model=m.SequencePage)
def revisions(sequence_id: str, request: Request, offset: PageOffset = 0, limit: PageLimit = 50):
    with store_for(request).tx() as db:
        total = db.execute("SELECT current_revision FROM sequences WHERE id=?", (sequence_id,)).fetchone()
        if total is None:
            raise ApiError(404, "SEQUENCE_NOT_FOUND", "Sequence was not found.")
        rows = db.execute(f"SELECT {SUMMARY} {RECORDS} WHERE s.id=? ORDER BY r.revision DESC LIMIT ? OFFSET ?",
                          (sequence_id, limit, offset))
        return {"items": [dict(x) for x in rows], "total": total[0], "offset": offset, "limit": limit}


@router.patch("/sequences/{sequence_id}", response_model=m.SequenceRecord)
def edit_sequence(sequence_id: str, body: m.EditInput, request: Request):
    with store_for(request).tx(write=True) as db:
        rec = get_revision(db, sequence_id)
        ensure_active_project(db, rec["project_id"])
        check_version(body.expected_revision, rec["revision"])
        changes = body.model_dump(exclude={"expected_revision", "source"}, exclude_none=True)
        if not changes and body.source is None:
            raise invalid("Supply at least one field to update.")
        if body.source is not None:
            for key, value in body.source.model_dump(exclude_unset=True).items():
                rec["source"][key] = value
        if rec["source"].get("molecule_type") == "mRNA" and changes.keys() & {"sequence", "topology", "features"}:
            raise invalid("Imported mRNA bases and annotations are read-only.")
        if "sequence" in changes:
            changes["sequence"] = normalized(changes["sequence"])
            if rec["sequence"] != changes["sequence"] and rec["features"] and "features" not in changes:
                raise invalid("Review feature coordinates and submit replacement features or an empty list.")
        if "features" in changes:
            original = get_revision(db, sequence_id, 1)
            originals = {f["original_index"]: f for f in original["features"] if "original_index" in f}
            for feature in changes["features"]:
                index = feature.get("original_index")
                if index is not None and (index not in originals or
                        changes.get("sequence", rec["sequence"]) != original["sequence"]):
                    raise invalid("Opaque features can only reference their unmodified source sequence.")
            changes["features"] = [originals[f["original_index"]] if f.get("original_index") is not None
                                   else m.Feature.model_validate(f).model_dump(exclude_none=True)
                                   for f in changes["features"]]
        rec.update(changes)
        rec["length"] = len(rec["sequence"])
        rec["sha256"] = sha256(rec["sequence"].encode("ascii"))
        validate_features(rec["features"], rec["length"])
        add_revision(db, sequence_id, rec["revision"] + 1, rec)
        return get_revision(db, sequence_id)


@router.post("/sequences/{sequence_id}/restore", response_model=m.SequenceRecord)
def restore_revision(sequence_id: str, body: m.RestoreInput, request: Request):
    with store_for(request).tx(write=True) as db:
        current = get_revision(db, sequence_id)
        ensure_active_project(db, current["project_id"])
        check_version(body.expected_revision, current["revision"])
        previous = get_revision(db, sequence_id, body.revision)
        add_revision(db, sequence_id, current["revision"] + 1, previous)
        return get_revision(db, sequence_id)
