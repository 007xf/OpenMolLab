"""Project primer library and append-only experimental validation history (Layer 2)."""
from __future__ import annotations

import base64
import binascii
import csv
import io
import json
from datetime import date as CalendarDate
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import __version__
from .bio import LongOligo
from .jobs import require_run
from .sequences import ensure_active_project, ensure_project, get_revision
from .storage import (
    ApiError,
    Store,
    attachment_response,
    canonical,
    now,
    sha256,
    spreadsheet_cell,
    store_for,
    uid,
)

router = APIRouter(tags=["Library and reports"])

Label = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Token = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Tags = Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=64)]], Field(max_length=32)]
ValidationStatus = Literal["untested", "passed", "failed", "review"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PairInput(Input):
    design_run_id: Token
    candidate_id: Token
    name: Label | None = None
    tags: Tags = Field(default_factory=list)


class CustomPairInput(Input):
    name: Label
    forward: LongOligo
    reverse: LongOligo
    probe: LongOligo | None = None
    sequence_id: Token | None = None
    revision: int | None = Field(default=None, ge=1)
    notes: str = Field(default="", max_length=4000)
    tags: Tags = Field(default_factory=list)


class PairEdit(Input):
    expected_revision: int = Field(ge=1)
    name: Label | None = None
    tags: Tags | None = None


class Attachment(Input):
    filename: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    data_base64: str = Field(max_length=1_398_104, description="Base64 of an evidence file, up to one MiB.")


class ValidationInput(Input):
    saved_pair_id: Token
    batch: Label
    method: Label
    date: CalendarDate
    status: ValidationStatus
    notes: str = Field(default="", max_length=8192)
    attachments: list[Attachment] = Field(default_factory=list, max_length=2)
    supersedes_id: Token | None = None


def _pair_record(row) -> dict:
    record = dict(row)
    record["saved_pair_id"] = record["id"]
    record["tags"] = json.loads(record["tags"])
    return record


def get_saved_pair(db, project_id: str, pair_id: str) -> dict:
    row = db.execute("SELECT * FROM saved_pairs WHERE id=? AND project_id=?", (pair_id, project_id)).fetchone()
    if row is None:
        raise ApiError(404, "PAIR_NOT_FOUND", "Saved pair not found in this project")
    return _pair_record(row)


def get_candidate(db, project_id: str, run_id: str, candidate_id: str) -> tuple[dict, dict]:
    run = require_run(db, run_id, project_id)
    if run["kind"] != "primer_design":
        raise ApiError(422, "RUN_KIND_MISMATCH", "The source must be a primer design run")
    candidate = next((c for c in run["result"]["candidates"] if c["id"] == candidate_id), None)
    if candidate is None:
        raise ApiError(404, "CANDIDATE_NOT_FOUND", "Candidate not found in design run")
    return run, candidate


def ensure_primer_entity(db, sequence: str) -> str:
    """Insert or return the canonical primer_entities ID for a 5'->3' oligo sequence."""
    db.execute("INSERT OR IGNORE INTO primer_entities VALUES (?,?)", (uid(), sequence))
    return db.execute("SELECT id FROM primer_entities WHERE sequence=?", (sequence,)).fetchone()["id"]


def save_sync_design_pair(
    store: Store,
    project_id: str,
    template: dict,
    result: dict,
    pair_name: str,
    tags: list[str],
) -> tuple[str, str]:
    """Persist a synchronously computed primer design run and save its top candidate as a library pair."""
    top = result["candidates"][0]
    fwd_seq = top["forward"].get("order_sequence") or top["forward"]["sequence"]
    rev_seq = top["reverse"].get("order_sequence") or top["reverse"]["sequence"]
    stamp = now()
    job_id, run_id, pair_id = uid(), uid(), uid()
    cand_id = f"{run_id}-1"
    stored_cands = [{**c, "id": f"{run_id}-{i}"} for i, c in enumerate(result["candidates"], 1)]
    payload_json = canonical({"template": template, "parameters": result["parameters"]})
    res_json = canonical({**result, "candidates": stored_cands})
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at,run_id) VALUES (?,?,?,'succeeded',?,?,?,?)",
            (job_id, project_id, "primer_design", payload_json, stamp, stamp, run_id),
        )
        db.execute(
            "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, project_id, "primer_design", job_id, stamp, payload_json, sha256(payload_json), res_json, __version__),
        )
        db.execute(
            "INSERT INTO saved_pairs VALUES (?,?,?,?,?,?,?,?,1,?)",
            (
                pair_id,
                project_id,
                run_id,
                cand_id,
                ensure_primer_entity(db, fwd_seq),
                ensure_primer_entity(db, rev_seq),
                pair_name,
                canonical(tags),
                stamp,
            ),
        )
    return run_id, pair_id


def _validation(row) -> dict:
    value = dict(row)
    value["date"] = value.pop("observed_date")
    value["attachments"] = json.loads(value["attachments"])
    return value


def selected_validations(db, pair_id: str, ids: list[str] | None) -> list[dict]:
    if ids is None:
        rows = db.execute("""
            SELECT v.* FROM validations v WHERE saved_pair_id=?
              AND NOT EXISTS(SELECT 1 FROM validations correction WHERE correction.supersedes_id=v.id)
            ORDER BY v.created_at,v.id LIMIT 101""", (pair_id,)).fetchall()
        if len(rows) > 100:
            raise ApiError(422, "SELECT_VALIDATIONS", "Select up to 100 validation records explicitly")
        return [_validation(r) for r in rows]
    values = []
    for record_id in ids:
        row = db.execute("SELECT * FROM validations WHERE id=? AND saved_pair_id=?", (record_id, pair_id)).fetchone()
        if not row:
            raise ApiError(404, "VALIDATION_NOT_FOUND", "Validation not found for selected pair")
        values.append(_validation(row))
    return values


@router.post("/projects/{project_id}/primer-pairs", status_code=201)
def save_pair(project_id: str, body: PairInput, request: Request, response: Response) -> dict:
    with store_for(request).tx(write=True) as db:
        ensure_active_project(db, project_id)
        run, candidate = get_candidate(db, project_id, body.design_run_id, body.candidate_id)
        existing = db.execute(
            "SELECT * FROM saved_pairs WHERE project_id=? AND design_run_id=? AND candidate_id=?",
            (project_id, run["id"], body.candidate_id),
        ).fetchone()
        if existing:
            response.status_code = 200
            return {**_pair_record(existing), "created": False}
        pair_id = uid()
        fwd_seq = candidate["forward"].get("order_sequence") or candidate["forward"]["sequence"]
        rev_seq = candidate["reverse"].get("order_sequence") or candidate["reverse"]["sequence"]
        db.execute(
            "INSERT INTO saved_pairs VALUES (?,?,?,?,?,?,?,?,1,?)",
            (pair_id, project_id, run["id"], body.candidate_id,
             ensure_primer_entity(db, fwd_seq), ensure_primer_entity(db, rev_seq),
             body.name or f"Pair {candidate['id']}", canonical(list(dict.fromkeys(body.tags))), now()),
        )
        return {**get_saved_pair(db, project_id, pair_id), "created": True}


def create_custom_pair(store, project_id: str, body: CustomPairInput) -> dict:
    """Save any user-designed, cloning, mutagenesis, or AI-designed primer pair directly into the project library."""
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        template = (
            get_revision(db, body.sequence_id, body.revision, project_id)
            if body.sequence_id
            else {"name": body.name, "revision": 1, "sha256": sha256(f"{body.forward}|{body.reverse}")}
        )
        stamp = now()
        job_id = uid()
        run_id = uid()
        candidate_id = f"{run_id}-1"
        candidate = {
            "id": candidate_id,
            "rank": 1,
            "forward": {"sequence": body.forward, "length_bp": len(body.forward), "strand": 1},
            "reverse": {"sequence": body.reverse, "length_bp": len(body.reverse), "strand": -1},
            **({"probe": {"sequence": body.probe, "length_bp": len(body.probe), "strand": 1}} if body.probe else {}),
            "notes": body.notes,
        }
        payload = {"template": template, "parameters": {"source": "custom_primer_pair"}}
        result = {
            "engine": {"name": "custom_entry", "version": __version__},
            "reference_accession": template.get("name") or body.name,
            "template_sha256": template["sha256"],
            "candidates": [candidate],
            "evidence": {"execution": "completed", "scope": "custom_pair", "coverage": "user_or_ai_supplied",
                         "outcome": "saved", "validation": "untested", "warnings": ["CUSTOM_OLIGO_ENTRY"]},
        }
        payload_json = canonical(payload)
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at,run_id) VALUES (?,?,?,'succeeded',?,?,?,?)",
            (job_id, project_id, "primer_design", payload_json, stamp, stamp, run_id),
        )
        db.execute(
            "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, project_id, "primer_design", job_id, stamp, payload_json, sha256(payload_json), canonical(result), __version__),
        )
        pair_id = uid()
        db.execute(
            "INSERT INTO saved_pairs VALUES (?,?,?,?,?,?,?,?,1,?)",
            (pair_id, project_id, run_id, candidate_id,
             ensure_primer_entity(db, body.forward), ensure_primer_entity(db, body.reverse),
             body.name, canonical(list(dict.fromkeys(body.tags))), stamp),
        )
        saved = get_saved_pair(db, project_id, pair_id)
        return {**saved, "forward_sequence": body.forward, "reverse_sequence": body.reverse,
                **({"probe_sequence": body.probe} if body.probe else {}), "created": True}


@router.post("/projects/{project_id}/primer-pairs/custom", status_code=201)
def save_custom_pair(project_id: str, body: CustomPairInput, request: Request) -> dict:
    """Save any user-designed, cloning, mutagenesis, or AI-designed primer pair directly into the project library."""
    return create_custom_pair(store_for(request), project_id, body)


@router.patch("/projects/{project_id}/primer-pairs/{pair_id}")
def edit_pair(project_id: str, pair_id: str, body: PairEdit, request: Request) -> dict:
    with store_for(request).tx(write=True) as db:
        ensure_active_project(db, project_id)
        current = get_saved_pair(db, project_id, pair_id)
        if current["revision"] != body.expected_revision:
            raise ApiError(409, "REVISION_CONFLICT", "The saved pair has been edited")
        if body.tags is None and body.name is None:
            raise ApiError(422, "EMPTY_EDIT", "Supply a name or tags")
        tags = current["tags"] if body.tags is None else list(dict.fromkeys(body.tags))
        db.execute("UPDATE saved_pairs SET name=?,tags=?,revision=revision+1 WHERE id=?",
                   (body.name or current["name"], canonical(tags), pair_id))
        return get_saved_pair(db, project_id, pair_id)


# Shared list filters use literal substrings, including '%' and '_'.
PAIR_FILTER = """
p.project_id=? AND (? IS NULL OR instr(lower(p.name),lower(?))>0)
 AND (? IS NULL OR EXISTS(SELECT 1 FROM json_each(p.tags) t WHERE t.value=?))
"""


def list_project_pairs(
    store,
    project_id: str,
    *,
    name: str | None = None,
    tag: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    with store.tx() as db:
        ensure_project(db, project_id)
        args = (project_id, name, name, tag, tag)
        source = " FROM saved_pairs p WHERE " + PAIR_FILTER
        total = db.execute("SELECT count(*)" + source, args).fetchone()[0]
        rows = db.execute(
            "SELECT p.*, ef.sequence AS forward_sequence, er.sequence AS reverse_sequence"
            " FROM saved_pairs p"
            " JOIN primer_entities ef ON ef.id=p.forward_id"
            " JOIN primer_entities er ON er.id=p.reverse_id"
            " WHERE " + PAIR_FILTER + " ORDER BY p.created_at,p.id LIMIT ? OFFSET ?",
            (*args, limit, offset),
        )
        return {"items": [_pair_record(r) for r in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/projects/{project_id}/primer-pairs")
def list_pairs(project_id: str, request: Request, name: str | None = Query(None, max_length=200),
               tag: str | None = Query(None, max_length=64), limit: int = Query(50, ge=1, le=200),
               offset: int = Query(0, ge=0)) -> dict:
    return list_project_pairs(store_for(request), project_id, name=name, tag=tag, limit=limit, offset=offset)


def build_primer_order_csv(store, project_id: str) -> bytes:
    """Render all saved primer pairs in a project as an IDT/vendor-ready order CSV."""
    with store.tx() as db:
        ensure_project(db, project_id)
        rows = db.execute(
            "SELECT p.*, ef.sequence AS forward_sequence, er.sequence AS reverse_sequence,"
            " ar.result_json AS design_result_json"
            " FROM saved_pairs p"
            " JOIN primer_entities ef ON ef.id=p.forward_id"
            " JOIN primer_entities er ON er.id=p.reverse_id"
            " LEFT JOIN analysis_runs ar ON ar.id=p.design_run_id"
            " WHERE p.project_id=? ORDER BY p.created_at,p.id",
            (project_id,),
        ).fetchall()
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(("name", "direction", "sequence_5to3", "length_bp", "tags", "saved_pair_id"))
    for row in rows:
        tags = ";".join(json.loads(row["tags"]))
        for suffix, direction, col in (("F", "forward", "forward_sequence"), ("R", "reverse", "reverse_sequence")):
            seq = row[col]
            writer.writerow((spreadsheet_cell(f"{row['name']}-{suffix}"), direction, seq, len(seq),
                             spreadsheet_cell(tags), row["id"]))
        if row["design_result_json"]:
            try:
                cands = json.loads(row["design_result_json"]).get("candidates", [])
                cand = next((c for c in cands if c.get("id") == row["candidate_id"]), None)
                probe_seq = (cand or {}).get("probe", {}).get("sequence")
                if probe_seq:
                    writer.writerow((spreadsheet_cell(f"{row['name']}-P"), "probe", probe_seq, len(probe_seq),
                                     spreadsheet_cell(tags), row["id"]))
            except (ValueError, TypeError, AttributeError):
                pass
    return output.getvalue().encode("utf-8")


@router.get("/projects/{project_id}/primer-pairs/export.csv", response_class=Response)
def export_primer_order_csv(project_id: str, request: Request) -> Response:
    """Export all saved primer pairs in the project as an IDT/vendor-ready order CSV."""
    data = build_primer_order_csv(store_for(request), project_id)
    return attachment_response(data, "text/csv", f"openmollab-primers-{project_id[:8]}.csv", sha256(data))


@router.get("/projects/{project_id}/primers")
def list_primers(project_id: str, request: Request, name: str | None = Query(None, max_length=200),
                 tag: str | None = Query(None, max_length=64), limit: int = Query(50, ge=1, le=200),
                 offset: int = Query(0, ge=0)) -> dict:
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        source = (" FROM primer_entities e JOIN saved_pairs p ON e.id IN(p.forward_id,p.reverse_id) WHERE "
                  + PAIR_FILTER)
        args = (project_id, name, name, tag, tag)
        total = db.execute("SELECT count(DISTINCT e.id)" + source, args).fetchone()[0]
        rows = db.execute("SELECT e.id,e.sequence,count(DISTINCT p.id) AS saved_pair_count" + source
                          + " GROUP BY e.id ORDER BY e.id LIMIT ? OFFSET ?", (*args, limit, offset))
        return {"items": [dict(r) for r in rows], "total": total, "offset": offset, "limit": limit}


def _attachments(items: list[Attachment]) -> list[tuple[str, bytes]]:
    pending = []
    for item in items:
        try:
            data = base64.b64decode(item.data_base64, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(422, "INVALID_ATTACHMENT", "Evidence is not valid Base64") from None
        if not data or len(data) > 1024 * 1024:
            raise ApiError(422, "INVALID_ATTACHMENT", "Evidence must contain 1–1048576 bytes")
        pending.append((item.filename, data))
    return pending


@router.post("/projects/{project_id}/validations", status_code=201)
def add_validation(project_id: str, body: ValidationInput, request: Request) -> dict:
    store = store_for(request)
    with store.tx() as db:
        ensure_active_project(db, project_id)
        get_saved_pair(db, project_id, body.saved_pair_id)
    attachments = [{"filename": name, "size": len(data), "sha256": store.put_blob(data)}
                   for name, data in _attachments(body.attachments)]
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        get_saved_pair(db, project_id, body.saved_pair_id)
        if body.supersedes_id:
            previous = db.execute("SELECT batch FROM validations WHERE id=? AND saved_pair_id=?",
                                  (body.supersedes_id, body.saved_pair_id)).fetchone()
            if previous is None:
                raise ApiError(404, "VALIDATION_NOT_FOUND", "Previous validation not found for this pair")
            if previous["batch"] != body.batch:
                raise ApiError(422, "VALIDATION_BATCH_MISMATCH", "Correction must identify the original batch")
            if db.execute("SELECT 1 FROM validations WHERE supersedes_id=?", (body.supersedes_id,)).fetchone():
                raise ApiError(409, "VALIDATION_SUPERSEDED", "Previous record already has a correction")
        record_id = uid()
        db.execute("INSERT INTO validations VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (record_id, body.saved_pair_id, body.batch, body.method, body.date.isoformat(), body.status,
                    body.notes, canonical(attachments), body.supersedes_id, now()))
        return _validation(db.execute("SELECT * FROM validations WHERE id=?", (record_id,)).fetchone())


@router.get("/projects/{project_id}/validations")
def list_validations(project_id: str, request: Request, saved_pair_id: str | None = None, batch: str | None = None,
                     limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)) -> dict:
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        source = """ FROM validations v JOIN saved_pairs p ON p.id=v.saved_pair_id
                     WHERE p.project_id=? AND (? IS NULL OR p.id=?) AND (? IS NULL OR v.batch=?)"""
        args = (project_id, saved_pair_id, saved_pair_id, batch, batch)
        total = db.execute("SELECT count(*)" + source, args).fetchone()[0]
        rows = db.execute("SELECT v.*" + source + " ORDER BY v.created_at,v.id LIMIT ? OFFSET ?", (*args, limit, offset))
        return {"items": [_validation(r) for r in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/projects/{project_id}/validations/{record_id}/attachments/{index}")
def download_evidence(project_id: str, record_id: str, index: int, request: Request) -> Response:
    store = store_for(request)
    with store.tx() as db:
        r = db.execute("""SELECT v.attachments FROM validations v JOIN saved_pairs p ON p.id=v.saved_pair_id
                          WHERE v.id=? AND p.project_id=?""", (record_id, project_id)).fetchone()
        attachments = json.loads(r[0]) if r else []
        if not 0 <= index < len(attachments):
            raise ApiError(404, "ATTACHMENT_NOT_FOUND", "Evidence file not found")
        digest = attachments[index]["sha256"]
    return attachment_response(store.get_blob(digest), "application/octet-stream", f"evidence-{digest[:16]}.bin", digest)
