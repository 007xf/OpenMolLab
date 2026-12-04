"""Bounded, checksummed project exchange. Imports create new IDs and never overwrite."""
from __future__ import annotations

import base64
import binascii
import hmac
from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field, StringConstraints, ValidationError

from . import exchange_archive as archives
from . import package_crypto
from . import sequence_models as m
from .sequences import (
    add_revision,
    ensure_project,
    get_revision,
    normalized,
    parse_records,
    validate_features,
)
from .storage import ApiError, canonical, load_strict_json, now, sha256, store_for, uid

router = APIRouter(tags=["Offline project exchange"])
SCHEMA = "openmollab.sequence-project/v1"
ARCHIVE_SCHEMA = "openmollab.archived-project/v2"
ENCRYPTED_SCHEMA = package_crypto.ENCRYPTED_SCHEMA
MAX_BYTES = 6 * 1024 * 1024
MAX_ENCRYPTED_BYTES = 8_500_000
MAX_SEQUENCES = 250
MAX_REVISIONS = 2000
HEX = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
OriginalId = Annotated[int, Field(strict=True, ge=0, lt=MAX_SEQUENCES)]


class Original(m.Model):
    media: m.ImportFormat
    sha256: HEX
    bytes_base64: str = Field(min_length=1, max_length=5_333_336)


class Snapshot(m.Model):
    name: m.Name
    topology: m.Topology
    sequence: str = Field(min_length=1, max_length=2_000_000, pattern=r"^[ACGTRYSWKMBDHVN]+$")
    sha256: HEX
    source: m.Origin
    features: list[m.Feature] = Field(max_length=10000)
    warnings: list[Annotated[str, Field(max_length=400)]] = Field(max_length=100)
    archived: bool


class Entry(m.Model):
    original: OriginalId
    original_record: Annotated[int, Field(strict=True, ge=1, le=2048)]
    history: list[Snapshot] = Field(min_length=1, max_length=MAX_REVISIONS)


class Payload(m.Model):
    project: m.ProjectInput
    originals: list[Original] = Field(max_length=MAX_SEQUENCES)
    sequences: list[Entry] = Field(max_length=MAX_SEQUENCES)


class ArchivePayload(Payload):
    archive: archives.Archive
    sequence_ids: list[archives.Id] | None = Field(default=None, max_length=MAX_SEQUENCES)


class Envelope(m.Model):
    schema_id: Literal["openmollab.sequence-project/v1"]
    sha256: HEX
    payload: Payload


class ArchiveEnvelope(m.Model):
    schema_id: Literal["openmollab.archived-project/v2"]
    sha256: HEX
    payload: ArchivePayload


FIELDS = ("name", "topology", "sequence", "sha256", "source", "features", "warnings", "archived")
LIMITATIONS = ["No reports, candidate runs, experimental archives or local reference cache.",
               "Package checksums check integrity; they do not authenticate the sender.",
               "Restored project and sequence identifiers are new."]


def bad(message, status=422):
    return ApiError(status, "INVALID_PROJECT_PACKAGE", message)


def count_ok(entries):
    return sum(len(entry.history) for entry in entries) <= MAX_REVISIONS


def decode_package(raw, *, verify_input=True, passphrase: str | None = None):
    """Decode either a plain v1/v2 .omlp package or a scrypt + AES-256-GCM encrypted .omlp package."""
    enc_meta: dict | None = None
    inner_raw = raw
    if len(raw) > MAX_ENCRYPTED_BYTES:
        raise bad("A sequence project package may be at most 6 MiB (8.5 MiB encrypted).", 413)
    if package_crypto.is_encrypted_package(raw):
        inner_raw, enc_meta = package_crypto.decrypt_package_bytes(raw, passphrase)
    env, originals, archived_data = decode(inner_raw, verify_input=verify_input)
    return env, originals, archived_data, enc_meta


def decode(raw, *, verify_input=True):
    if len(raw) > MAX_BYTES:
        raise bad("A sequence project package may be at most 6 MiB.", 413)
    try:
        data = load_strict_json(raw)
        model = ArchiveEnvelope if isinstance(data, dict) and data.get("schema_id") == ARCHIVE_SCHEMA else Envelope
        env = model.model_validate(data)
        calculated = sha256(canonical(data["payload"]))
        if not hmac.compare_digest(env.sha256, calculated):
            raise bad("Project package checksum does not match.")
        p = env.payload
        if not count_ok(p.sequences):
            raise bad("Too many revisions in one package.", 413)
        sequence_ids = p.sequence_ids if isinstance(p, ArchivePayload) else None
        if sequence_ids is not None and (
            len(sequence_ids) != len(p.sequences) or len(set(sequence_ids)) != len(p.sequences)
        ):
            raise bad("Portable sequence IDs do not match the packaged sequence records.")
        references = {entry.original for entry in p.sequences}
        if references != set(range(len(p.originals))):
            raise bad("An original-file reference is missing or unused.")
        topologies: dict[int, set[m.Topology]] = {}
        for entry in p.sequences:
            topologies.setdefault(entry.original, set()).add(entry.history[0].topology)
        originals = []
        original_records = []
        for index, item in enumerate(p.originals):
            binary = base64.b64decode(item.bytes_base64, validate=True)
            if not binary or len(binary) > 4_000_000 or not hmac.compare_digest(sha256(binary), item.sha256):
                raise bad("An original file failed validation.")
            originals.append(binary)
            topology = next(iter(topologies[index])) if len(topologies[index]) == 1 else None
            source = (
                m.ImportInput(format="snapgene", base64_data=item.bytes_base64, topology=topology)
                if item.media == "snapgene"
                else m.ImportInput(format=item.media, text=binary.decode("utf-8-sig"),
                                   topology=topology if item.media == "gff3" else None)
            )
            parsed = parse_records(source)
            original_records.append([(row["sha256"], row["source"].get("molecule_type"),
                                      row["features"] if row["source"].get("molecule_type") else None)
                                     for row in parsed])
        seen = set()
        for entry in p.sequences:
            k = (entry.original, entry.original_record)
            if k in seen:
                raise bad("Duplicate sequence record reference.")
            seen.add(k)
            first = entry.history[0]
            inputs = original_records[entry.original]
            if entry.original_record > len(inputs):
                raise bad("Original record and first stored revision disagree.")
            digest, molecule, original_features = inputs[entry.original_record - 1]
            if digest != first.sha256 or molecule != first.source.molecule_type:
                raise bad("Original record and first stored revision disagree.")
            if molecule == "mRNA" and original_features != [
                feature.model_dump(exclude_none=True) for feature in first.features
            ]:
                raise bad("Imported mRNA annotations disagree with the original file.")
            if first.source.format != p.originals[entry.original].media or not hmac.compare_digest(first.source.imported_sha256, first.sha256):
                raise bad("Sequence and original import provenance disagree.")
            for rev in entry.history:
                seq = rev.sequence
                if normalized(seq) != seq or not hmac.compare_digest(sha256(seq), rev.sha256):
                    raise bad("A sequence revision failed its checksum.")
                if (rev.source.imported_sha256 != first.source.imported_sha256
                        or rev.source.format != first.source.format or rev.source.molecule_type != molecule):
                    raise bad("Revision provenance changed within a sequence.")
                if molecule == "mRNA" and (rev.topology != "linear" or seq != first.sequence or rev.features != first.features):
                    raise bad("Imported mRNA bases and annotations are read-only.")
                validate_features([feature.model_dump(exclude_none=True) for feature in rev.features], len(seq))
        archived_data = (
            archives.validate(env.payload.archive, load_strict_json, verify_input=verify_input)
            if isinstance(env, ArchiveEnvelope)
            else None
        )
        return env, originals, archived_data
    except ApiError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError, binascii.Error, ValidationError):
        raise bad("Invalid package format; no project was changed.") from None


def export_bytes(store, project_id, include_archive=False, *, passphrase: str | None = None):
    project = {}
    originals: list[dict] = []
    indices = {}
    records: list[tuple[str, dict]] = []
    rev_count = 0
    size_hint = 0
    with store.tx() as db:
        row = ensure_project(db, project_id)
        project = {k: row[k] for k in ("name", "description")}
        selections = db.execute("""SELECT s.id,s.current_revision,s.batch_id,s.original_record,i.format,i.original_sha256
                                    FROM sequences s JOIN sequence_imports i ON i.id=s.batch_id
                                    WHERE s.project_id=? ORDER BY i.created_at,s.batch_id,s.original_record LIMIT ?""",
                                (project_id, MAX_SEQUENCES + 1)).fetchall()
        if len(selections) > MAX_SEQUENCES:
            raise bad("Too many sequences in one portable package.", 413)
        for row in selections:
            if row["batch_id"] not in indices:
                raw = store.get_blob(row["original_sha256"])
                size_hint += ((len(raw) + 2) // 3) * 4
                if size_hint > MAX_BYTES:
                    raise bad("Package exceeds 6 MiB; use the full workspace backup instead.", 413)
                indices[row["batch_id"]] = len(originals)
                originals.append({"media": row["format"], "sha256": row["original_sha256"],
                                  "bytes_base64": base64.b64encode(raw).decode("ascii")})
            rev_count += row["current_revision"]
            if rev_count > MAX_REVISIONS:
                raise bad("Too many revisions in one portable package.", 413)
            history = []
            for rev in range(1, row["current_revision"] + 1):
                current = get_revision(db, row["id"], rev, project_id)
                rec = {k: current[k] for k in FIELDS}
                size_hint += len(canonical(rec).encode("utf-8"))
                if size_hint > MAX_BYTES:
                    raise bad("Package exceeds 6 MiB; use the full workspace backup instead.", 413)
                history.append(rec)
            records.append((row["id"], {
                "original": indices[row["batch_id"]], "original_record": row["original_record"], "history": history,
            }))
        archive = archives.collect(db, store, project_id, MAX_BYTES - size_hint) if include_archive else None
    # Canonical order follows data, not per-Mac IDs or millisecond timestamps.
    groups: list[list[dict]] = [[] for _ in originals]
    sequence_ids: list[list[str]] = [[] for _ in originals]
    for sequence_id, record in records:
        original = record["original"]
        groups[original].append({k: v for k, v in record.items() if k != "original"})
        sequence_ids[original].append(sequence_id)
    order = sorted(range(len(originals)), key=lambda i: (
        originals[i]["sha256"], originals[i]["media"], sha256(canonical(groups[i]))
    ))
    payload = {"project": project, "originals": [originals[i] for i in order],
               "sequences": [{"original": j, **record}
                             for j, i in enumerate(order) for record in groups[i]]}
    if archive is not None:
        payload["archive"] = archive
        if archive["plans"]:
            payload["sequence_ids"] = [sequence_id for i in order for sequence_id in sequence_ids[i]]
    inner_schema = ARCHIVE_SCHEMA if include_archive else SCHEMA
    encoded = (canonical({"schema_id": inner_schema, "sha256": sha256(canonical(payload)), "payload": payload}) + "\n").encode("utf-8")
    if len(encoded) > MAX_BYTES:
        raise bad("Package exceeds 6 MiB; use the full workspace backup instead.", 413)
    decode(encoded, verify_input=False)
    if passphrase:
        encrypted = package_crypto.encrypt_package_bytes(encoded, passphrase, inner_schema_id=inner_schema)
        if len(encrypted) > MAX_ENCRYPTED_BYTES:
            raise bad("Encrypted package exceeds size limit; use full workspace backup instead.", 413)
        return encrypted
    return encoded


def overview(env, enc_meta: dict | None = None):
    p = env.payload
    archive = p.archive if isinstance(env, ArchiveEnvelope) else None
    counts = (
        {"evidence_count": len(archive.runs), "report_count": len(archive.reports), "plan_count": len(archive.plans)}
        if archive
        else {}
    )
    limitations = ([
        "Includes sequences, measured evidence inputs/results/raw instrument sources, frozen reports, and experiment plans/to-dos. Imported reports are read-only.",
        "Does not recreate live design jobs, primer library entities, validation attachments, or local BLAST reference caches; use workspace backup (`openmollab backup` / `hot-backup`) for full-workspace migration.",
        *LIMITATIONS[1:],
    ] if archive else LIMITATIONS)
    if isinstance(p, ArchivePayload) and p.sequence_ids is None and p.archive.plans:
        limitations.append("This older archive has no sequence ID map; restored plans can contain unresolved sequence links.")
    encryption_fields = (
        {"encrypted": True, "cipher": enc_meta["cipher"], "kdf": enc_meta["kdf"], "encryption_schema": enc_meta["encryption_schema"]}
        if enc_meta
        else {"encrypted": False}
    )
    return {
        **counts,
        **encryption_fields,
        "name": p.project.name,
        "description": p.project.description,
        "package_sha256": env.sha256,
        "sequence_count": len(p.sequences),
        "revision_count": sum(len(x.history) for x in p.sequences),
        "original_count": len(p.originals),
        "excluded_components": (
            ["live_jobs", "primer_library_entities", "validation_attachments", "reference_blast_cache"]
            if archive
            else ["evidence_runs", "reports", "experiment_plans", "live_jobs", "primer_library_entities", "reference_blast_cache"]
        ),
        "full_workspace_migration_hint": "Use `openmollab backup <DIR>` or `openmollab hot-backup --run` for byte-complete workspace migration.",
        "limitations": limitations,
    }


def restore(store, env, originals, validated):
    p = env.payload
    project_id = uid()
    batch_ids = [uid() for _ in originals]
    sequence_ids = [uid() for _ in p.sequences]
    with store.tx(write=True) as db:
        db.execute("INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
                   (project_id, p.project.name, p.project.description, now()))
        for i, (item, raw) in enumerate(zip(p.originals, originals, strict=True)):
            digest = store.put_blob(raw)
            db.execute("INSERT INTO sequence_imports(id,project_id,original_sha256,format,created_at) VALUES(?,?,?,?,?)",
                       (batch_ids[i], project_id, digest, item.media, now()))
        for seq, entry in zip(sequence_ids, p.sequences, strict=True):
            db.execute("INSERT INTO sequences(id,project_id,batch_id,original_record,current_revision) VALUES(?,?,?,?,1)",
                       (seq, project_id, batch_ids[entry.original], entry.original_record))
            for i, rev in enumerate(entry.history, start=1):
                item = rev.model_dump(exclude_unset=True)
                add_revision(db, seq, i, {**item, "length": len(rev.sequence)})
        if isinstance(env, ArchiveEnvelope):
            original_ids = env.payload.sequence_ids
            sequence_remap = dict(zip(original_ids, sequence_ids, strict=True)) if original_ids is not None else {}
            archives.restore(db, store, project_id, p.archive, validated, sequence_remap)
        return dict(ensure_project(db, project_id))


class ExportPackageInput(m.Model):
    include_archive: bool = False
    passphrase: str | None = Field(default=None, min_length=4, max_length=512)


@router.get("/projects/{project_id}/sequence-package")
def export_package(project_id: str, request: Request, include_archive: bool = False):
    passphrase = request.headers.get("x-openmollab-package-passphrase") or None
    raw = export_bytes(store_for(request), project_id, include_archive, passphrase=passphrase)
    return Response(
        raw,
        media_type="application/vnd.openmollab.sequence-project+json",
        headers={
            "Content-Disposition": 'attachment; filename="openmollab-sequences.omlp"',
            "X-Content-SHA256": sha256(raw),
            "X-OpenMolLab-Encrypted": "true" if passphrase else "false",
        },
    )


@router.post("/projects/{project_id}/sequence-package")
def export_package_post(project_id: str, body: ExportPackageInput, request: Request):
    raw = export_bytes(store_for(request), project_id, body.include_archive, passphrase=body.passphrase)
    return Response(
        raw,
        media_type="application/vnd.openmollab.sequence-project+json",
        headers={
            "Content-Disposition": 'attachment; filename="openmollab-sequences.omlp"',
            "X-Content-SHA256": sha256(raw),
            "X-OpenMolLab-Encrypted": "true" if body.passphrase else "false",
        },
    )


async def incoming(request):
    from starlette.concurrency import run_in_threadpool
    content = request.headers.get("content-type", "").partition(";")[0]
    if content not in {"application/octet-stream", "application/vnd.openmollab.sequence-project+json"}:
        raise bad("Send the package file as an octet stream.", 415)
    passphrase = request.headers.get("x-openmollab-package-passphrase") or None
    return await run_in_threadpool(decode_package, await request.body(), passphrase=passphrase)


@router.post("/sequence-packages/preview")
async def preview(request: Request):
    env, _, _, enc_meta = await incoming(request)
    return overview(env, enc_meta)


@router.post("/sequence-packages/import", status_code=201)
async def import_package(request: Request):
    from starlette.concurrency import run_in_threadpool
    env, raws, validated, enc_meta = await incoming(request)
    proposed = request.headers.get("x-openmollab-package-sha256", "")
    if not proposed or not hmac.compare_digest(proposed, env.sha256):
        raise bad("Confirm the checksum displayed by the package preview.", 409)
    project = await run_in_threadpool(restore, store_for(request), env, raws, validated)
    return {"project": project, **overview(env, enc_meta)}
