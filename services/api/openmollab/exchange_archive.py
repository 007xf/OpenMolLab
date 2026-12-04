"""Transfer immutable measured data and archived report snapshots, without restoring live design jobs."""
import base64
import hmac
import json
from collections.abc import Iterator
from pathlib import PureWindowsPath
from typing import Annotated

from pydantic import Field, StringConstraints

from . import evidence_runs as evidence
from . import rna_index, schema
from . import sequence_models as m
from .storage import ApiError, canonical, sha256, uid

SCHEMA = schema.EXCHANGE_ARCHIVE_SCHEMA
MAX_RUNS = 100
MAX_REPORTS = 50
MAX_PLANS = 50
Hex = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Id = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]
Label = Annotated[str, StringConstraints(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")]
Timestamp = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+00:00$")]
REPORT_MAX = 3 * 1024 * 1024
PLAN_MAX = 2 * 1024 * 1024
SOURCE_MAX = 6 * 1024 * 1024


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
    source: Blob | None = None
    bam_index: Blob | None = None
    droplet_analysis: Blob | None = None


class Snapshot(m.Model):
    created_at: Timestamp
    original: Blob
    links: dict[Id, Annotated[int, Field(strict=True, ge=0, lt=MAX_RUNS)]] = Field(max_length=25)


class PlanRecord(m.Model):
    title: Label
    objective: str = Field(default="", max_length=4000)
    summary: str = Field(default="", max_length=4000)
    source_kind: str = Field(default="custom", max_length=32)
    created_by: str = Field(default="user", max_length=32)
    tags_json: str = Field(default="[]", max_length=8000)
    plan_sha256: Hex
    created_at: Timestamp
    updated_at: Timestamp
    payload: Blob
    evidence_links: dict[Id, Annotated[int, Field(strict=True, ge=0, lt=MAX_RUNS)]] = Field(
        default_factory=dict, max_length=MAX_RUNS,
    )


class Archive(m.Model):
    runs: list[Run] = Field(max_length=MAX_RUNS)
    reports: list[Snapshot] = Field(max_length=MAX_REPORTS)
    plans: list[PlanRecord] = Field(default_factory=list, max_length=MAX_PLANS)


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
        result = unpack(run.result, evidence.result_limit(run.kind))
        value = load(result)
        if (value["schema_version"] != 1 or value["kind"] != run.kind
                or value["input_sha256"] != run.input.sha256 or not isinstance(value["analysis"], dict)):
            raise ValueError("Evidence result and input disagree")
        provenance = evidence.Provenance.model_validate(value["provenance"])
        if provenance.input_sha256 != run.input.sha256:
            raise ValueError("Evidence provenance and input disagree")
        analysis = value["analysis"]
        content_type = evidence.input_type(run.kind, analysis)
        # Validate the original source where the archive contains it. FASTQ keeps
        # the source descriptor, which must agree with the frozen report.
        if run.kind == "fastq_qc":
            evidence.validate_fastq_manifest(raw, analysis)
        elif run.kind == "fastq_alignment":
            evidence.validate_alignment_manifest(raw, analysis)
        elif run.kind == "single_cell_expression":
            evidence.validate_expression_archive(raw, analysis, parse=verify_input)
        elif run.kind in evidence.RNA_TABLE_KINDS:
            evidence.validate_rna_table_manifest(run.kind, raw, analysis)
        elif verify_input and run.kind not in {"rna_seq", "single_cell_umi"}:
            kind = run.kind
            options = analysis["analysis_options"] if kind in evidence.CONFIGURED_KINDS else None
            if kind == "single_cell_downstream":
                kind = "single_cell_qc"
                options = {key: value for key, value in analysis["analysis_options"].items()
                           if key in {"orientation", "mitochondrial_prefix"}}
            parsed, _, _, _ = evidence.parse_measurement(kind, raw, options)
            if evidence.input_type(kind, parsed) != content_type:
                raise ValueError("Evidence input media type and frozen result disagree.")
            if kind == "single_cell_qc" and (
                parsed["source_sha256"] != analysis["source_sha256"]
                or parsed["source_files"] != analysis["source_files"]
            ):
                raise ValueError("Archived matrix contents and the reported source digests disagree.")
        source_raw: bytes | None = None
        if run.source is not None:
            source_raw = unpack(run.source, SOURCE_MAX)
            if provenance.source_sha256 and provenance.source_sha256 != run.source.sha256:
                raise ValueError("Evidence source blob and provenance disagree")
        if provenance.source_size is not None and (
            source_raw is None or provenance.source_size != len(source_raw) or not provenance.source_sha256
        ):
            raise ValueError("The archived instrument file is missing or disagrees with its recorded size or digest")
        index_raw = unpack(run.bam_index, rna_index.MAX_BYTES) if run.bam_index is not None else None
        droplets_raw = unpack(run.droplet_analysis, SOURCE_MAX) if run.droplet_analysis is not None else None
        if run.kind == "rna_seq":
            if (source_raw is None or provenance.source_size != len(source_raw)
                    or provenance.source_sha256 != analysis["bam"]["sha256"]
                    or provenance.source_filename != "alignments.bam" or provenance.source_format != "bam"
                    or provenance.source_media_type != evidence.BAM_MEDIA_TYPE):
                raise ValueError("The archived RNA-seq alignment is missing or disagrees with its provenance.")
            evidence.validate_rna_archive(raw, analysis, source_raw, index=index_raw,
                                          archived_index=provenance.bam_index, verify_records=verify_input)
        elif index_raw is not None or provenance.bam_index is not None:
            raise ValueError("CSI is only supported on RNA-seq evidence.")
        if run.kind == "single_cell_umi":
            matrix = analysis["matrix"]["matrix.zip"]
            if (source_raw is None or provenance.source_size != matrix["bytes"] or provenance.source_sha256 != matrix["sha256"]
                    or provenance.source_filename != "matrix.zip" or provenance.source_format != "10x_mex_zip"
                    or provenance.source_media_type != "application/zip"):
                raise ValueError("The archived UMI matrix is missing or disagrees with its provenance.")
            evidence.validate_umi_archive(raw, analysis, source_raw)
            evidence.validate_droplet_archive(analysis, droplets_raw, provenance.droplet_analysis)
        elif droplets_raw is not None or provenance.droplet_analysis is not None:
            raise ValueError("Derived droplet outputs are only supported on single-cell UMI evidence.")
        runs.append((raw, result, canonical(provenance.model_dump(mode="json")), source_raw, index_raw, droplets_raw, content_type))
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
    plans = []
    for plan in archive.plans:
        raw_plan = unpack(plan.payload, PLAN_MAX)
        plan_obj = load(raw_plan)
        if not isinstance(plan_obj, dict) or not plan_obj.get("title"):
            raise ValueError("Invalid archived experiment plan payload")
        for run_idx in plan.evidence_links.values():
            if run_idx >= len(archive.runs):
                raise ValueError("Plan links to a missing evidence run")
        plans.append(plan_obj)
    return runs, snapshots, plans


def _plan_evidence_references(plan: dict) -> Iterator[tuple[dict, str]]:
    for key in ("todo_list", "plate_layouts"):
        entries = plan.get(key)
        if not isinstance(entries, list):
            continue
        for item in entries:
            evidence_id = item.get("linked_evidence_run_id") if isinstance(item, dict) else None
            if isinstance(evidence_id, str) and evidence_id:
                yield item, evidence_id


def collect(db, store, project, budget):
    runs = db.execute("SELECT * FROM evidence_runs WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                      (project, MAX_RUNS + 1)).fetchall()
    original_reports = db.execute("SELECT * FROM report_snapshots WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                                  (project, MAX_REPORTS + 1)).fetchall()
    imported_reports = db.execute("SELECT * FROM imported_reports WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                                  (project, MAX_REPORTS + 1)).fetchall()
    plan_rows = db.execute("SELECT * FROM experiment_plans WHERE project_id=? ORDER BY created_at,id LIMIT ?",
                           (project, MAX_PLANS + 1)).fetchall()
    if len(runs) > MAX_RUNS or len(original_reports) + len(imported_reports) > MAX_REPORTS or len(plan_rows) > MAX_PLANS:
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
        prov = json.loads(row["provenance_json"])
        src_digest = prov.get("source_sha256") if isinstance(prov, dict) else None
        if src_digest and prov.get("source_size"):
            record["source"] = pack(src_digest, blob(src_digest))
        if row["kind"] == "rna_seq" and isinstance(prov, dict) and prov.get("bam_index"):
            index_digest = prov["bam_index"]["sha256"]
            record["bam_index"] = pack(index_digest, blob(index_digest))
        if row["kind"] == "single_cell_umi" and isinstance(prov, dict) and prov.get("droplet_analysis"):
            droplet_digest = prov["droplet_analysis"]["sha256"]
            record["droplet_analysis"] = pack(droplet_digest, blob(droplet_digest))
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
    plans = []
    for row in plan_rows:
        raw_plan_bytes = str(row["plan_json"]).encode("utf-8")
        remaining -= ((len(raw_plan_bytes) + 2) // 3) * 4
        if remaining < 0:
            raise ApiError(413, "PROJECT_ARCHIVE_TOO_LARGE", "Project archive exceeds 6 MiB; use workspace backup.")
        plan_obj = json.loads(raw_plan_bytes)
        ev_links = {
            evidence_id: run_ids[evidence_id]
            for _, evidence_id in _plan_evidence_references(plan_obj)
            if evidence_id in run_ids
        }
        plans.append({
            "title": row["title"],
            "objective": row["objective"],
            "summary": row["summary"],
            "source_kind": row["source_kind"],
            "created_by": row["created_by"],
            "tags_json": row["tags_json"],
            "plan_sha256": row["plan_sha256"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "payload": pack(sha256(raw_plan_bytes), raw_plan_bytes),
            "evidence_links": ev_links,
        })
    return {"runs": measured, "reports": reports, "plans": plans}


def _remap_sequence_references(value, sequence_remap, old_project, new_project):
    if isinstance(value, list):
        return [_remap_sequence_references(item, sequence_remap, old_project, new_project) for item in value]
    if not isinstance(value, dict):
        return value
    mapped = {}
    for key, item in value.items():
        if isinstance(item, str) and key in {"id", "sequence_id", "saved_sequence_id"}:
            mapped[key] = sequence_remap.get(item, item)
        elif key == "project_id" and old_project is not None and item == old_project:
            mapped[key] = new_project
        else:
            mapped[key] = _remap_sequence_references(item, sequence_remap, old_project, new_project)
    return mapped


def restore(db, store, project, archive, validated, sequence_remap):
    inputs, snapshots, plans = validated
    ids = [uid() for _ in archive.runs]
    for ident, run, (raw, result, provenance, source_raw, index_raw, droplets_raw, media_type) in zip(ids, archive.runs, inputs, strict=True):
        if source_raw is not None:
            store.put_blob(source_raw)
        if index_raw is not None:
            store.put_blob(index_raw)
        if droplets_raw is not None:
            store.put_blob(droplets_raw)
        db.execute("""INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES(?,?,NULL,?,?,?,?,?,?,?,?,?,?)""",
                   (ident, project, run.kind, run.label, run.filename, media_type,
                    store.put_blob(raw), len(raw), store.put_blob(result), len(result), provenance, run.created_at))
    for report, original in zip(archive.reports, snapshots, strict=True):
        db.execute("INSERT INTO imported_reports VALUES(?,?,?,?,?)",
                   (uid(), project, store.put_blob(original),
                    canonical({old: ids[index] for old, index in report.links.items()}), report.created_at))
    for plan_rec, plan_obj in zip(archive.plans, plans, strict=True):
        new_plan_id = uid()
        restored_obj = _remap_sequence_references(plan_obj, sequence_remap, plan_obj.get("project_id"), project)
        warnings_to_add: set[str] = set()
        links = plan_obj.get("linked_sequences")
        if isinstance(links, list) and any(
            isinstance(link, dict) and str(link.get("sequence_id", "")) not in sequence_remap for link in links
        ):
            warnings_to_add.add("PORTABLE_PLAN_SEQUENCE_LINKS_UNRESOLVED")
        ev_remap = {old_id: ids[idx] for old_id, idx in plan_rec.evidence_links.items()}
        for item, evidence_id in _plan_evidence_references(restored_obj):
            if evidence_id in ev_remap:
                item["linked_evidence_run_id"] = ev_remap[evidence_id]
            else:
                warnings_to_add.add("PORTABLE_PLAN_EVIDENCE_LINKS_UNRESOLVED")
        if warnings_to_add:
            previous_warnings = restored_obj.get("warnings")
            warnings = {warning for warning in previous_warnings if isinstance(warning, str)} if isinstance(previous_warnings, list) else set()
            restored_obj["warnings"] = sorted(warnings | warnings_to_add)
        restored_obj["plan_id"] = new_plan_id
        restored_obj["project_id"] = project
        restored_obj.pop("plan_sha256", None)
        digest = sha256(canonical(restored_obj))
        restored_obj["plan_sha256"] = digest
        restored_json = json.dumps(restored_obj, ensure_ascii=False, separators=(",", ":"))
        db.execute(
            "INSERT INTO experiment_plans(id,project_id,title,objective,summary,source_kind,created_by,"
            "tags_json,plan_json,plan_sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_plan_id,
                project,
                plan_rec.title,
                plan_rec.objective,
                plan_rec.summary,
                plan_rec.source_kind,
                plan_rec.created_by,
                plan_rec.tags_json,
                restored_json,
                digest,
                plan_rec.created_at,
                plan_rec.updated_at,
            ),
        )
