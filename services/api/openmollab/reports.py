"""Frozen Research-Use-Only (RUO) report snapshots and multi-format renderers (Layer 3)."""
from __future__ import annotations

import csv
import html
import io
import json
import re
from typing import Literal

from fastapi import APIRouter, Header, Query, Request, Response
from pydantic import Field, field_validator

from . import evidence_runs, jobs, schema
from .primer_library import (
    Input,
    Token,
    get_candidate,
    get_saved_pair,
    selected_validations,
)
from .sequences import ensure_active_project, ensure_project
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
SCHEMA = schema.REPORTS_SCHEMA
RENDERER = "openmollab-report-v1"
FORMATS = {"json": "application/json", "html": "text/html", "csv": "text/csv", "fasta": "text/plain"}
EXTENSIONS = {"json": "json", "html": "html", "csv": "csv", "fasta": "fasta"}


class ReportInput(Input):
    saved_pair_id: Token
    thermo_run_id: Token | None = None
    simulation_run_id: Token | None = None
    specificity_run_id: Token | None = None
    validation_ids: list[Token] | None = Field(
        default=None, max_length=100, description="Omit for current batch records, or pass [] to exclude them."
    )
    evidence_run_ids: list[Token] = Field(
        default_factory=list, max_length=25, description="Archived measured-data runs linked to this saved pair."
    )

    @field_validator("validation_ids", "evidence_run_ids")
    @classmethod
    def unique_records(cls, values):
        if values is not None and len(set(values)) != len(values):
            raise ValueError("Duplicate record ID")
        return values


def _template_identity(template):
    if not template:
        return None
    return (template.get("id") or template.get("sequence_id"), template["revision"], template["sha256"])


def _review_run(db, project_id, run_id, kind, candidate, template):
    run = jobs.require_run(db, run_id, project_id)
    if run["kind"] != kind:
        raise ApiError(422, "RUN_KIND_MISMATCH", "Review run has the wrong analysis type", {"expected": kind})
    pair = run["input"]["pair"]
    if not all(pair.get(end) == candidate[end]["sequence"] for end in ("forward", "reverse")):
        raise ApiError(422, "EVIDENCE_PAIR_MISMATCH", "Review run used different oligonucleotides")
    review_template = run["input"].get("template")
    if (review_template is not None or kind != "thermo") and _template_identity(review_template) != _template_identity(template):
        raise ApiError(422, "EVIDENCE_TEMPLATE_MISMATCH", "Review run used a different template revision")
    return run


def _snapshot(db, project_id, body: ReportInput):
    row = ensure_active_project(db, project_id)
    project = {k: row[k] for k in ("id", "name", "description", "revision")}
    pair = get_saved_pair(db, project_id, body.saved_pair_id)
    design, candidate = get_candidate(db, project_id, pair["design_run_id"], pair["candidate_id"])
    template = design["input"]["template"]
    # The immutable source run retains its complete ranked list and raw engine output.
    # Embed the requested candidate only; other ranks are retrievable via design_run_id.
    selected_result = {k: v for k, v in design["result"].items() if k not in {"candidates", "raw_output", "raw"}}
    design = {**design, "result": selected_result}
    evidence = {}
    for kind, run_id, scope in (("thermo", body.thermo_run_id, "oligonucleotide"),
                                ("pcr", body.simulation_run_id, "template"),
                                ("specificity", body.specificity_run_id, "panel")):
        if run_id is not None:
            run = _review_run(db, project_id, run_id, kind, candidate, template)
            result = run["result"]
            state = result.get("evidence", result)
            evidence[kind] = {
                "execution": state.get("execution", "completed"), "scope": state.get("scope", scope),
                "coverage": state.get("coverage", "unknown"), "outcome": state.get("outcome"),
                "run": run,
            }
        else:
            reason = "RUN_NOT_SELECTED"
            if kind == "specificity":
                configured = db.execute("SELECT 1 FROM reference_datasets WHERE active_release_id IS NOT NULL LIMIT 1").fetchone()
                if not configured:
                    reason = "REFERENCE_NOT_READY"
            evidence[kind] = {"execution": "not_run", "scope": scope, "coverage": "unknown",
                              "outcome": None, "run": None, "reason": reason}
    validations = selected_validations(db, pair["id"], body.validation_ids)
    measurements = []
    for run_id in body.evidence_run_ids:
        measurement = evidence_runs.require_evidence(db, project_id, run_id)
        if measurement["saved_pair_id"] != pair["id"]:
            raise ApiError(422, "MEASUREMENT_PAIR_MISMATCH", "Archived measurement belongs to a different pair")
        measurements.append(measurement)
    return {
        "schema_version": 1, "renderer": RENDERER, "use": "Research Use Only",
        "project": project, "saved_pair": pair, "candidate": candidate, "design_run": design,
        "reviews": evidence, "validations": validations,
        "experimental_status": "batch_records_present" if validations else "untested",
        "coordinates": "zero_based_half_open", "oligo_direction": "5′→3′",
        **({"measured_evidence": measurements} if measurements else {}),
    }


@router.post("/projects/{project_id}/reports", status_code=202)
def create_report(project_id: str, body: ReportInput, request: Request, response: Response,
                  idempotency_key: str | None = Header(None, alias="Idempotency-Key", max_length=128)) -> dict:
    store = store_for(request)
    identity = body.model_dump(mode="json")
    if not identity["evidence_run_ids"]:
        identity.pop("evidence_run_ids")
    job = jobs.existing(store, "report", project_id, idempotency_key, identity)
    if job is None:
        with store.tx() as db:
            snapshot = _snapshot(db, project_id, body)
        if len(canonical(snapshot).encode()) > 8 * 1024 * 1024:
            raise ApiError(413, "REPORT_TOO_LARGE", "Report inputs exceed the 8 MiB snapshot limit")
        job = jobs.submit(store, "report", project_id, {"snapshot": snapshot}, idempotency_key, request_identity=identity)
    response.headers["Location"] = job["status_url"]
    return job


def _escaped(value):
    return html.escape(str(value), quote=True)


def _html_report(snapshot):
    pair = snapshot["saved_pair"]
    template = snapshot["design_run"]["input"]["template"]
    title = _escaped(pair["name"])
    rows = "".join(
        "<tr>" + "".join(f"<td>{_escaped(value)}</td>" for value in
                        (kind, evidence["execution"], evidence["scope"], evidence["coverage"],
                         evidence["outcome"] or "—", evidence.get("reason") or "—")) + "</tr>"
        for kind, evidence in snapshot["reviews"].items()
    )
    validation_rows = "".join(
        "<tr>" + "".join(f"<td>{_escaped(record[k])}</td>" for k in ("date", "batch", "method", "status", "notes"))
        + "</tr>" for record in snapshot["validations"]
    )
    measurement_rows = "".join(
        "<tr>"
        + "".join(
            f"<td>{_escaped(value)}</td>"
            for value in (
                record["kind"],
                record["label"],
                record["id"],
                record.get("provenance", {}).get("algorithm", "—"),
                record["input_sha256"],
                record["result_sha256"],
            )
        )
        + "</tr>"
        for record in snapshot.get("measured_evidence", ())
    )
    measurement_section = (
        "<h2>已归档测量</h2><table><thead><tr><th>类型</th><th>名称</th><th>ID</th><th>算法</th>"
        "<th>原件 SHA-256</th><th>解析结果 SHA-256</th></tr></thead>"
        f"<tbody>{measurement_rows}</tbody></table>"
    ) if measurement_rows else ""
    primer_rows = []
    for key, label in (("forward", "Forward"), ("reverse", "Reverse"), ("probe", "Probe")):
        if key in snapshot["candidate"]:
            entry = snapshot["candidate"][key]
            seq_display = entry.get("order_sequence") or entry["sequence"]
            primer_rows.append(f"<tr><td>{label}</td><td><code>{_escaped(seq_display)}</code></td></tr>")
    primers = "".join(primer_rows)
    full = _escaped(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2))
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;">'
        f'<title>{title} · OpenMolLab</title><main><h1>{title}</h1>'
        f'<p>{_escaped(snapshot["project"]["name"])} · OpenMolLab · Research Use Only</p>'
        f'<h2>计算来源</h2><p>模板 {_escaped(template["name"])} · 修订 {_escaped(template["revision"])}</p>'
        f'<p>序列 SHA-256 <code>{_escaped(template["sha256"])}</code></p>'
        f'<p>设计运行 <code>{_escaped(pair["design_run_id"])}</code> · 候选 <code>{_escaped(pair["candidate_id"])}</code></p>'
        f'<table><thead><tr><th>方向</th><th>引物序列 5′→3′</th></tr></thead><tbody>{primers}</tbody></table>'
        '<h2>计算复核</h2><table><thead><tr><th>分析</th><th>执行状态</th><th>范围</th><th>覆盖</th>'
        f'<th>观察结果</th><th>缺项原因</th></tr></thead><tbody>{rows}</tbody></table>'
        '<h2>实验记录</h2>' + (
            '<table><thead><tr><th>日期</th><th>批次</th><th>方法</th><th>人工结论</th><th>备注</th></tr></thead>'
            f'<tbody>{validation_rows}</tbody></table>' if validation_rows else '<p>本报告未纳入实验验证记录。</p>'
        ) + measurement_section + f'<details><summary>完整参数、引擎版本与证据</summary><pre>{full}</pre></details></main></html>\n'
    )


def _csv_report(snapshot):
    pair = snapshot["saved_pair"]
    output = io.StringIO(newline="")
    writer = csv.writer(output, quoting=csv.QUOTE_ALL)
    writer.writerow(("name", "direction", "sequence_5to3", "modification", "primer_id", "design_run_id", "candidate_id"))
    for end, suffix in (("forward", "F"), ("reverse", "R")):
        entry = snapshot["candidate"][end]
        seq = entry.get("order_sequence") or entry["sequence"]
        writer.writerow((spreadsheet_cell(f"{pair['name']}-{suffix}"), end, seq, "",
                         pair[f"{end}_id"], pair["design_run_id"], pair["candidate_id"]))
    if "probe" in snapshot["candidate"]:
        writer.writerow((spreadsheet_cell(f"{pair['name']}-P"), "probe", snapshot["candidate"]["probe"]["sequence"],
                         "", "", pair["design_run_id"], pair["candidate_id"]))
    return output.getvalue()


def render_report(snapshot: dict, store: Store | None = None) -> dict:
    pair = snapshot["saved_pair"]
    lines = []
    for end in ("forward", "reverse", "probe"):
        if end in snapshot["candidate"]:
            entry = snapshot["candidate"][end]
            seq = entry.get("order_sequence") or entry["sequence"]
            lines.append(f">{pair['id']}|{end}\n{seq}\n")
    fasta = "".join(lines)
    texts = {"json": json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
             "html": _html_report(snapshot), "csv": _csv_report(snapshot), "fasta": fasta}
    if store is None:
        return {"texts": texts}
    return {"files": _store_texts(store, texts)}


def _store_texts(store, texts):
    files = {}
    for fmt, text in texts.items():
        data = text.encode()
        files[fmt] = {"sha256": store.put_blob(data), "bytes": len(data), "media_type": FORMATS[fmt]}
    return files


def publish_report(db, job: dict, result: dict, store: Store) -> str:
    files = result["files"] if "files" in result else _store_texts(store, result["texts"])
    if set(files) != set(FORMATS) or any(not re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in files.values()):
        raise ApiError(500, "INCOMPLETE_REPORT", "Renderer did not supply all report artifacts")
    report_id = uid()
    pair_id = job["payload"]["snapshot"]["saved_pair"]["id"]
    db.execute("INSERT INTO report_snapshots VALUES (?,?,?,?,?,?,?)",
               (report_id, job["project_id"], job["id"], pair_id, RENDERER, canonical(files), now()))
    return report_id


def create_sync_report(store: Store, project_id: str, body: ReportInput) -> dict:
    """Synchronously snapshot, render (JSON/HTML/CSV/FASTA), and publish a frozen RUO report."""
    with store.tx() as db:
        snapshot = _snapshot(db, project_id, body)
    if len(canonical(snapshot).encode()) > 8 * 1024 * 1024:
        raise ApiError(413, "REPORT_TOO_LARGE", "Report inputs exceed the 8 MiB snapshot limit")
    rendered = render_report(snapshot, store=store)
    stamp = now()
    job_id = uid()
    payload = {"snapshot": snapshot}
    payload_json = canonical(payload)
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at) VALUES (?,?,?,'succeeded',?,?,?)",
            (job_id, project_id, "report", payload_json, stamp, stamp),
        )
        report_id = publish_report(
            db,
            {"id": job_id, "project_id": project_id, "payload": payload},
            rendered,
            store,
        )
    return {
        "report_id": report_id,
        "project_id": project_id,
        "saved_pair_id": body.saved_pair_id,
        "renderer": RENDERER,
        "files": rendered["files"],
        "detail_url": f"/api/v1/reports/{report_id}",
    }


def _publish_report_job(db, job: dict, result: dict, store: Store) -> dict:
    return {"report_id": publish_report(db, job, result, store)}


jobs.register_publisher("report", _publish_report_job)


@router.get("/projects/{project_id}/reports")
def list_reports(project_id: str, request: Request, offset: int = Query(0, ge=0),
                 limit: int = Query(50, ge=1, le=250)) -> dict:
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        source = """SELECT id AS report_id,saved_pair_id,renderer,files,created_at,0 AS archived_import
                            FROM report_snapshots WHERE project_id=?
                     UNION ALL
                     SELECT id,NULL,'archive', '{}',created_at,1 FROM imported_reports WHERE project_id=?"""
        total = db.execute(f"SELECT count(*) FROM ({source})", (project_id, project_id)).fetchone()[0]
        rows = db.execute(source + " ORDER BY created_at DESC,report_id DESC LIMIT ? OFFSET ?",
                          (project_id, project_id, limit, offset)).fetchall()
    items = [{**dict(row), "files": json.loads(row["files"])} for row in rows]
    return {"items": items, "total": total, "offset": offset, "limit": limit}


@router.get("/reports/{report_id}", response_class=Response)
def get_report(report_id: str, request: Request, format: Literal["json", "html", "csv", "fasta", "original"] = "json") -> Response:
    store = store_for(request)
    with store.tx() as db:
        row = db.execute("SELECT files FROM report_snapshots WHERE id=?", (report_id,)).fetchone()
        if not row:
            archived = db.execute("SELECT * FROM imported_reports WHERE id=?", (report_id,)).fetchone()
            if not archived:
                raise ApiError(404, "REPORT_NOT_FOUND", "Report not found")
            links = json.loads(archived["evidence_links"])
            linked = [evidence_runs.require_evidence(db, archived["project_id"], ident) for ident in links.values()]
    if row:
        saved_format = "json" if format == "original" else format
        digest = json.loads(row["files"])[saved_format]["sha256"]
        return attachment_response(store.get_blob(digest), FORMATS[saved_format],
                                   f"openmollab-{report_id}.{EXTENSIONS[saved_format]}", digest)
    digest = archived["source_sha256"]
    raw = store.get_blob(digest)
    if format == "original":
        return attachment_response(raw, FORMATS["json"], f"openmollab-{report_id}-original.json", digest)
    if format not in {"json", "html"}:
        raise ApiError(422, "ARCHIVED_REPORT_FORMAT", "Imported reports support JSON, HTML or original JSON.")
    view = {"archive_schema_version": 1, "report_id": report_id, "project_id": archived["project_id"],
            "original_report_sha256": digest, "measured_evidence": linked,
            "original_report": json.loads(raw),
            "limitations": ["Nested source identifiers are historical; only top-level evidence links are local.",
                            "An archive is not an independently verified experiment."]}
    data = (json.dumps(view, ensure_ascii=True, indent=2, allow_nan=False) + "\n")
    if format == "html":
        data = ("<!doctype html><meta charset=utf-8>"
                "<meta http-equiv=Content-Security-Policy content=\"default-src 'none'\">"
                "<h1>OpenMolLab archived report</h1><pre>" + _escaped(data) + "</pre>")
    content = data.encode()
    return attachment_response(content, FORMATS[format], f"openmollab-{report_id}.{format}", sha256(content))
