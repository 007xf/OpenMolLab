import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Request, Response
from pydantic import Field, StringConstraints, model_validator

from . import __version__, engines, jobs, schema, thermo
from .bio import reverse_complement
from .sequence_models import ImportInput
from .sequences import ensure_active_project, ensure_project, parse_records
from .storage import (
    ApiError,
    Store,
    canonical,
    load_strict_json,
    now,
    sha256,
    store_for,
    uid,
)

router = APIRouter()
Key = Annotated[str | None, Header(alias="Idempotency-Key", max_length=128)]
DatasetKey = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]
MAX_CUSTOM_REF_BYTES = 4_000_000
SETTINGS_FILENAME = "local-settings.json"

SCHEMA = schema.REFERENCES_SCHEMA


class DirectSpecificityInput(engines.Params):
    project_id: str | None = None
    reference_release_id: str
    forward: engines.Oligo
    reverse: engines.Oligo
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=2000, ge=1, le=20000)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    max_gaps: int = Field(default=0, ge=0, le=1)

    @model_validator(mode="after")
    def check_bounds(self):
        if self.product_max < self.product_min:
            raise ValueError("Invalid product size range")
        return self


class ReferenceInput(engines.Params):
    panel: Literal["reviewed-transcripts-v1"] = "reviewed-transcripts-v1"


class CustomReferenceInput(engines.Params):
    dataset_id: DatasetKey
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    format: Literal["fasta", "genbank"] = "fasta"
    text: str | None = Field(default=None, min_length=1, max_length=MAX_CUSTOM_REF_BYTES)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    sequence_ids: list[str] | None = Field(default=None, max_length=500)
    library_key: DatasetKey | None = None
    library_version: int | None = Field(default=None, ge=1, le=40)

    @model_validator(mode="after")
    def check_source(self):
        if self.dataset_id == "reviewed-transcripts-v1":
            raise ValueError("reviewed-transcripts-v1 is reserved for the bundled transcript panel")
        sources = sum(bool(x) for x in (self.text is not None, self.project_id is not None and self.library_key is None, self.library_key is not None))
        if sources != 1:
            raise ValueError("Provide exactly one source: text, project_id (sequences), or project_id + library_key")
        if self.library_key is not None and not self.project_id:
            raise ValueError("library_key requires project_id")
        return self


def _settings_path(store: Store) -> Path:
    return store.root / SETTINGS_FILENAME


def get_saved_blast_bin_dir(store: Store | None) -> str | None:
    """Return user-persisted local BLAST+ bin directory from workspace local-settings.json, if configured."""
    if store is None:
        return None
    path = _settings_path(store)
    if not path.is_file():
        return None
    try:
        raw = path.read_text("utf-8")
        if len(raw) > 32_768:
            return None
        doc = load_strict_json(raw)
    except (OSError, ValueError, ApiError):
        return None
    val = doc.get("blast_bin_dir") if isinstance(doc, dict) else None
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def _resolve_blast_dir(store: Store | None = None, *, override_dir: str | None = None) -> tuple[str | None, str]:
    if override_dir is not None:
        return override_dir, "override"
    saved = get_saved_blast_bin_dir(store)
    if saved:
        return saved, "workspace_setting"
    env_dir = os.environ.get("OPENMOLLAB_BLAST_BIN_DIR")
    if env_dir is not None:
        return env_dir, "env_var"
    dedicated = Path.home() / ".local/share/openmollab-tools/blast-2.17.0/bin"
    if dedicated.is_dir():
        return str(dedicated), "default_tools_dir"
    return None, "system_path"


def paths(store: Store | None = None, *, override_dir: str | None = None):
    configured, _ = _resolve_blast_dir(store=store, override_dir=override_dir)
    return {name: shutil.which(name, path=configured) for name in ("blastn", "makeblastdb")}


@lru_cache(maxsize=16)
def probe(path, stamp):
    try:
        env = {**os.environ, "BLAST_USAGE_REPORT": "false"}
        result = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=12, check=True, env=env)
        return result.stdout.splitlines()[0].split(":", 1)[1].strip()
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def capability(store: Store | None = None, *, override_dir: str | None = None):
    configured, source = _resolve_blast_dir(store=store, override_dir=override_dir)
    binaries = {name: shutil.which(name, path=configured) for name in ("blastn", "makeblastdb")}
    try:
        versions = {name: probe(path, Path(path).stat().st_mtime_ns) if path else None
                    for name, path in binaries.items()}
    except OSError:
        versions = {name: None for name in binaries}
    version = versions.get("blastn")
    return {
        "available": bool(version and version == versions["makeblastdb"]),
        "version": version,
        "tool_versions": versions,
        "binary_paths": binaries,
        "configured_dir": configured,
        "saved_blast_bin_dir": get_saved_blast_bin_dir(store),
        "source": source,
        "scope": "local_blast_databases",
        "coverage": "local_indexed",
        "matches": "exact_or_mismatch_tolerant",
        "custom_references": True,
    }


def save_blast_bin_dir(store: Store, blast_bin_dir: str | None) -> dict:
    """Validate and persist a user-selected local BLAST+ bin directory (or clear to restore auto-detection)."""
    cleaned = blast_bin_dir.strip() if isinstance(blast_bin_dir, str) else ""
    resolved_str: str | None = None
    if cleaned:
        candidate = Path(cleaned).expanduser()
        if not candidate.exists() or not candidate.is_dir():
            raise ApiError(
                422,
                "INVALID_BLAST_DIR",
                "Selected BLAST+ path does not exist or is not a local directory.",
                {"path": cleaned},
            )
        resolved_str = str(candidate.resolve())

    store.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = _settings_path(store)
    existing: dict = {}
    if target.is_file():
        try:
            loaded = load_strict_json(target.read_text("utf-8"))
            if isinstance(loaded, dict):
                existing = dict(loaded)
        except (OSError, ValueError, ApiError):
            existing = {}

    if resolved_str is None:
        existing.pop("blast_bin_dir", None)
    else:
        existing["blast_bin_dir"] = resolved_str

    tmp = store.root / f".local-settings-{uid()[:8]}.tmp"
    payload = (json.dumps(existing, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)

    cap = capability(store=store)
    missing = [name for name in ("blastn", "makeblastdb") if not cap["tool_versions"].get(name)]
    return {
        "saved_blast_bin_dir": resolved_str,
        "available": cap["available"],
        "missing_binaries": missing,
        "blast": cap,
        "auto_download": False,
    }


def release_for(db, release_id):
    row = db.execute("SELECT * FROM reference_releases WHERE id=?", (release_id,)).fetchone()
    if row is None:
        raise ApiError(409, "REFERENCE_NOT_READY", "A ready immutable reference release is required")
    return {**dict(row), "manifest": json.loads(row["manifest_json"]), "manifest_json": None}


@router.get("/references")
def datasets(request: Request):
    with store_for(request).tx() as db:
        return {"items": [dict(row) for row in db.execute("SELECT * FROM reference_datasets ORDER BY id")]}


@router.get("/references/{dataset_id}/releases")
def releases(dataset_id: str, request: Request):
    with store_for(request).tx() as db:
        if not db.execute("SELECT 1 FROM reference_datasets WHERE id=?", (dataset_id,)).fetchone():
            raise ApiError(404, "REFERENCE_NOT_FOUND", "Reference dataset not found")
        ids = db.execute("SELECT id FROM reference_releases WHERE dataset_id=? ORDER BY created_at,id", (dataset_id,)).fetchall()
        return {"items": [release_for(db, item["id"]) for item in ids]}


def _sanitize_fasta_id(raw: str, fallback: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.:|-]+", "_", (raw or "").strip())[:100].strip("_")
    return clean or fallback


def entries_to_fasta(entries: list[dict]) -> tuple[bytes, list[dict]]:
    lines = []
    meta = []
    seen = set()
    for idx, entry in enumerate(entries, start=1):
        base_id = _sanitize_fasta_id(entry.get("accession") or entry.get("name") or "", f"seq_{idx}")
        acc = base_id
        suffix = 2
        while acc in seen:
            acc = f"{base_id}_{suffix}"
            suffix += 1
        seen.add(acc)
        seq = entry["sequence"]
        lines.append(f">{acc}\n{seq}\n")
        meta.append({
            "accession": acc,
            "name": entry.get("name") or acc,
            "length": len(seq),
            "sha256": entry["sha256"],
            **({"organism": entry["organism"]} if entry.get("organism") else {}),
        })
    return "".join(lines).encode("ascii"), meta


def collect_reference_entries(store: Store, body: CustomReferenceInput) -> list[dict]:
    """Resolve reference sequences from raw FASTA/GenBank text, local library catalog, or project sequences."""
    entries: list[dict] = []
    if body.text is not None:
        parsed = parse_records(ImportInput(format=body.format, text=body.text))
        for rec in parsed:
            src = rec["source"]
            entries.append({
                "accession": src.get("accession_version") or src.get("record_id") or rec["name"],
                "name": rec["name"],
                "sequence": rec["sequence"],
                "sha256": rec["sha256"],
                "organism": src.get("organism"),
            })
    elif body.library_key is not None:
        assert body.project_id is not None
        with store.tx() as db:
            ensure_project(db, body.project_id)
            if body.library_version is None:
                row = db.execute(
                    "SELECT * FROM library_versions WHERE project_id=? AND key=? ORDER BY version DESC LIMIT 1",
                    (body.project_id, body.library_key),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM library_versions WHERE project_id=? AND key=? AND version=?",
                    (body.project_id, body.library_key, body.library_version),
                ).fetchone()
            if row is None:
                raise ApiError(404, "LIBRARY_VERSION_NOT_FOUND", "Reference library collection/version was not found")
            raw_bytes = store.get_blob(row["original_sha256"])
            fmt = row["format"]
        parsed = parse_records(ImportInput(format=fmt, text=raw_bytes.decode("utf-8")))
        for rec in parsed:
            src = rec["source"]
            entries.append({
                "accession": src.get("accession_version") or src.get("record_id") or rec["name"],
                "name": rec["name"],
                "sequence": rec["sequence"],
                "sha256": rec["sha256"],
                "organism": src.get("organism"),
            })
    else:
        assert body.project_id is not None
        with store.tx() as db:
            ensure_project(db, body.project_id)
            rows = db.execute(
                """SELECT s.id, r.name, r.sequence, r.sha256, r.source
                   FROM sequences s JOIN sequence_revisions r
                     ON r.sequence_id=s.id AND r.revision=s.current_revision
                   WHERE s.project_id=? AND r.archived=0 ORDER BY s.id""",
                (body.project_id,),
            ).fetchall()
            if body.sequence_ids is not None:
                allowed = set(body.sequence_ids)
                rows = [r for r in rows if r["id"] in allowed]
            if not rows:
                raise ApiError(422, "EMPTY_REFERENCE_SOURCE", "No active DNA sequences were found to index")
            for row in rows:
                src = json.loads(row["source"])
                entries.append({
                    "accession": src.get("accession_version") or src.get("record_id") or row["name"] or row["id"],
                    "name": row["name"],
                    "sequence": row["sequence"],
                    "sha256": row["sha256"],
                    "organism": src.get("organism"),
                })
    return entries


def submit(request, response, panel, key, *, name="Reviewed research transcripts", extra_payload=None, identity=None):
    store = store_for(request)
    req_identity = identity if identity is not None else {"panel": panel}
    prior = jobs.existing(store, "reference_index", None, key, req_identity)
    if not prior:
        cap = capability(store=store)
        if not cap["available"]:
            raise ApiError(503, "BLAST_UNAVAILABLE", "Install matching local BLAST+ executables")
        with store.tx(write=True) as db:
            db.execute("INSERT OR IGNORE INTO reference_datasets VALUES (?, ?, NULL)", (panel, name))
            db.execute("UPDATE reference_datasets SET name=? WHERE id=?", (name, panel))
        payload = {"panel": panel, "release_id": uid(), "expected_engine_version": cap["version"],
                   **(extra_payload or {})}
        prior = jobs.submit(store, "reference_index", None, payload, key, request_identity=req_identity)
    response.headers["Location"] = prior["status_url"]
    response.headers["X-Reference-Release-ID"] = prior["reference_release_id"]
    return prior


@router.post("/references/import", status_code=202)
def import_panel(body: ReferenceInput, request: Request, response: Response, key: Key = None):
    return submit(request, response, body.panel, key)


@router.post("/references/custom", status_code=202)
def import_custom_reference(body: CustomReferenceInput, request: Request, response: Response, key: Key = None):
    store = store_for(request)
    entries = collect_reference_entries(store, body)
    fasta_bytes, records_meta = entries_to_fasta(entries)
    if len(fasta_bytes) > 8 * 1024 * 1024:
        raise ApiError(413, "REFERENCE_TOO_LARGE", "Custom reference FASTA exceeds 8 MiB")
    blob_sha = store.put_blob(fasta_bytes)
    extra = {
        "custom": True,
        "source_blob_sha256": blob_sha,
        "records": records_meta,
        "total_length": sum(item["length"] for item in records_meta),
    }
    identity = {"panel": body.dataset_id, "source_blob_sha256": blob_sha, "name": body.name}
    return submit(request, response, body.dataset_id, key, name=body.name, extra_payload=extra, identity=identity)


@router.post("/references/{dataset_id}/index", status_code=202)
def index(dataset_id: str, request: Request, response: Response, key: Key = None):
    if dataset_id == "reviewed-transcripts-v1":
        return submit(request, response, dataset_id, key)
    store = store_for(request)
    with store.tx() as db:
        ds = db.execute("SELECT * FROM reference_datasets WHERE id=?", (dataset_id,)).fetchone()
        if ds is None:
            raise ApiError(404, "REFERENCE_NOT_FOUND", "Reference dataset not found")
        if not ds["active_release_id"]:
            raise ApiError(409, "REFERENCE_NOT_READY", "No existing source release to re-index")
        rel = release_for(db, ds["active_release_id"])
    manifest = rel["manifest"]
    blob_sha = manifest.get("source_blob_sha256")
    if not blob_sha:
        raise ApiError(409, "REFERENCE_NOT_REINDEXABLE", "This custom dataset has no stored FASTA source blob")
    extra = {
        "custom": True,
        "source_blob_sha256": blob_sha,
        "records": manifest["records"],
        "total_length": manifest["total_length"],
    }
    return submit(request, response, dataset_id, key, name=ds["name"], extra_payload=extra,
                  identity={"panel": dataset_id, "source_blob_sha256": blob_sha})


def _is_blast_safe_path(path: Path) -> bool:
    """Return True if path contains only printable ASCII without whitespace or quotes (BLAST+ -db/-out safe)."""
    text = str(path)
    return bool(text) and text.isascii() and not any(ch.isspace() or ch in "\"'" for ch in text)


def _blast_temp_root() -> str | None:
    """Pick a BLAST+-safe temporary directory root (ASCII, no whitespace)."""
    default_tmp = Path(tempfile.gettempdir())
    if _is_blast_safe_path(default_tmp):
        return str(default_tmp)
    fallback = Path("/tmp")
    if fallback.is_dir() and os.access(fallback, os.W_OK):
        return str(fallback)
    return None


@contextmanager
def blast_db_prefix(folder: Path):
    """Yield a BLAST+-safe database prefix path for ``folder / 'panel'``.

    NCBI BLAST+ parses ``-db`` as whitespace-separated database names and fails on spaces
    or non-ASCII paths. When ``folder`` is unsafe, stage a short ASCII symlink in a safe
    temporary directory pointing to ``folder.resolve()``.
    """
    direct = folder / "panel"
    if _is_blast_safe_path(direct):
        yield str(direct)
        return
    with tempfile.TemporaryDirectory(dir=_blast_temp_root(), prefix="oml-blastdb-") as tmp_dir:
        link = Path(tmp_dir) / "db"
        os.symlink(folder.resolve(), link)
        yield str(link / "panel")


def make_index(store, payload, run):
    tool = paths(store=store)["makeblastdb"]
    is_custom = bool(payload.get("custom"))
    if is_custom:
        fasta_bytes = store.get_blob(payload["source_blob_sha256"])
        records = payload["records"]
        total_length = payload["total_length"]
    else:
        entries = engines.templates()
        fasta_bytes = "".join(f">{r['accession']}\n{r['sequence']}\n" for r in entries).encode("ascii")
        records = [{k: v for k, v in r.items() if k != "sequence"} for r in entries]
        total_length = sum(len(r["sequence"]) for r in entries)

    target = store.references / payload["release_id"]
    if target.exists():
        raise ApiError(409, "INDEX_ALREADY_EXISTS", "This release identifier is already staged")

    with tempfile.TemporaryDirectory(dir=store.references, prefix=".index-") as name:
        staging = Path(name)
        if _is_blast_safe_path(staging / "panel"):
            (staging / "panel.fa").write_bytes(fasta_bytes)
            run([tool, "-in", str(staging / "panel.fa"), "-dbtype", "nucl", "-out", str(staging / "panel")], None)
        else:
            with tempfile.TemporaryDirectory(dir=_blast_temp_root(), prefix="oml-blastidx-") as blast_tmp:
                work = Path(blast_tmp)
                (work / "panel.fa").write_bytes(fasta_bytes)
                run([tool, "-in", str(work / "panel.fa"), "-dbtype", "nucl", "-out", str(work / "panel")], None)
                for produced in sorted(work.iterdir()):
                    if produced.is_file():
                        shutil.copy2(produced, staging / produced.name)
        files = {p.name: sha256(p.read_bytes()) for p in sorted(staging.iterdir()) if p.is_file()}
        if len(files) < 4:
            raise ApiError(409, "INDEX_INCOMPLETE", "BLAST did not produce a complete index")
        if target.exists():
            raise ApiError(409, "INDEX_ALREADY_EXISTS", "This release identifier is already staged")
        staging.rename(target)
        manifest = {
            "files": files,
            "scope": "custom_reference" if is_custom else "panel",
            "coverage": "custom_local_database" if is_custom else "limited",
            "engine_version": payload["expected_engine_version"],
            "records": records,
            "total_length": total_length,
        }
        if is_custom:
            manifest["source_blob_sha256"] = payload["source_blob_sha256"]
        return manifest


def publish_reference(db, job, result):
    payload = job["payload"]
    release_id, panel = payload["release_id"], payload["panel"]
    db.execute("INSERT INTO reference_releases VALUES (?,?,?,?,?)", (release_id, panel, canonical(result), now(), job["id"]))
    db.execute("UPDATE reference_datasets SET active_release_id=? WHERE id=?", (release_id, panel))


def _publish_reference_job(db, job, result, _store):
    publish_reference(db, job, result)
    return {}


jobs.register_publisher("reference_index", _publish_reference_job)


def verify_index_manifest(store: Store, release: dict) -> Path:
    """Verify every indexed BLAST+ file in a release matches its recorded SHA-256 via chunked streaming."""
    folder = store.references / release["id"]
    manifest = release["manifest"]
    for basename, digest in manifest["files"].items():
        if not re.fullmatch(r"panel\.[a-z0-9]+", basename):
            raise ApiError(409, "REFERENCE_CORRUPT", "Invalid local reference index manifest")
        path = folder / basename
        if not path.is_file():
            raise ApiError(409, "REFERENCE_CORRUPT", "Local reference index could not be verified")
        with path.open("rb") as fh:
            actual = hashlib.file_digest(fh, "sha256").hexdigest()
        if actual != digest:
            raise ApiError(409, "REFERENCE_CORRUPT", "Local reference index could not be verified")
    return folder


def iter_panel_sequences(fasta_path: Path, *, needed_subjects: set[str] | None = None):
    """Stream FASTA records one-by-one without loading the whole reference file into memory."""
    if not fasta_path.is_file():
        return
    current: str | None = None
    keep = False
    chunks: list[str] = []
    with fasta_path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if raw_line.startswith(">"):
                if current is not None and keep:
                    yield current, "".join(chunks)
                header = raw_line[1:].strip()
                current = header.split()[0] if header else ""
                keep = bool(current) and (needed_subjects is None or current in needed_subjects)
                chunks = []
            elif keep:
                chunks.append(raw_line.strip().upper())
        if current is not None and keep:
            yield current, "".join(chunks)


def load_panel_sequences(fasta_path: Path, *, needed_subjects: set[str] | None = None) -> dict[str, str]:
    return dict(iter_panel_sequences(fasta_path, needed_subjects=needed_subjects))


def exact_products(hits, low, high, panel_seqs: dict[str, str] | None = None):
    products = []
    by_subject: dict[str, list[dict]] = {}
    for hit in hits:
        by_subject.setdefault(hit["subject"], []).append(hit)
    risk_rank = {"high": 3, "medium": 2, "low": 1}
    amp_thermo_cache: dict[str, dict] = {}
    for subject, matches in by_subject.items():
        subj_seq = (panel_seqs or {}).get(subject)
        for left in matches:
            if left["strand"] != 1:
                continue
            for right in matches:
                if right["strand"] != -1 or left["primer"] == right["primer"] or left["end"] > right["start"]:
                    continue
                length = right["end"] - left["start"]
                if low <= length <= high:
                    l_risk = left.get("extension_risk", "high")
                    r_risk = right.get("extension_risk", "high")
                    pair_risk = l_risk if risk_rank.get(l_risk, 1) <= risk_rank.get(r_risk, 1) else r_risk
                    prod = {
                        "subject": subject,
                        "start": left["start"],
                        "end": right["end"],
                        "strand": 1 if left["primer"] == "forward" else -1,
                        "length_bp": length,
                        "hit_ids": [left["id"], right["id"]],
                        "total_mismatches": left.get("mismatches", 0) + right.get("mismatches", 0),
                        "extension_risk": pair_risk,
                    }
                    if subj_seq and 0 <= left["start"] < right["end"] <= len(subj_seq) and length <= 5000:
                        amp_seq = subj_seq[left["start"]:right["end"]]
                        if re.fullmatch(r"[ACGT]+", amp_seq):
                            amp_th = amp_thermo_cache.get(amp_seq)
                            if amp_th is None and len(amp_thermo_cache) < 50:
                                amp_th = thermo.predict_amplicon_thermo(amp_seq)
                                amp_thermo_cache[amp_seq] = amp_th
                            if amp_th is not None:
                                prod["amplicon_tm_c"] = amp_th["amplicon_tm_c"]
                                prod["amplicon_gc_percent"] = amp_th["amplicon_gc_percent"]
                                prod["amplicon_hairpin"] = amp_th["amplicon_hairpin"]
                    products.append(prod)
    products.sort(key=lambda item: (item["total_mismatches"], item["length_bp"], item["subject"], item["start"]))
    return products


def indexed_search(store, payload, run):
    release = payload["reference"]
    folder = verify_index_manifest(store, release)
    manifest = release["manifest"]
    fasta_path = folder / "panel.fa"
    subject_lengths = {str(r["accession"]): int(r["length"]) for r in manifest.get("records", []) if "accession" in r and "length" in r}
    pair = payload["pair"]
    params = payload["parameters"]
    max_mismatches = int(params.get("max_mismatches", 0))
    max_gaps = int(params.get("max_gaps", 0))
    tool = paths(store=store)["blastn"]
    with blast_db_prefix(folder) as db_prefix:
        raw = run([
            tool, "-task", "blastn-short", "-db", db_prefix, "-query", "-",
            "-dust", "no", "-word_size", "7",
            "-outfmt", "6 qseqid sseqid qstart qend sstart send length mismatch gaps qseq sseq",
            "-num_threads", "1",
        ], "".join(f">{key}\n{seq}\n" for key, seq in pair.items()))

    best_by_site: dict[tuple, tuple[int, int, int, int, int, int, int, int, str, str]] = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) < 9:
            continue
        primer, subject = fields[0], fields[1]
        if primer not in pair:
            continue
        qstart, qend, sstart, send, length, mismatches, gaps = map(int, fields[2:9])
        qseq = fields[9].upper() if len(fields) > 9 else ""
        sseq = fields[10].upper() if len(fields) > 10 else ""
        primer_len = len(pair[primer])
        unaligned_5p = qstart - 1
        unaligned_3p = primer_len - qend
        effective_mismatches = mismatches + unaligned_5p + unaligned_3p
        if gaps > max_gaps or effective_mismatches > max_mismatches:
            continue
        strand = 1 if sstart <= send else -1
        # Extend coordinates to represent the full primer footprint on subject (retaining unclamped bounds for edge scoring).
        if strand == 1:
            raw_start = sstart - 1 - unaligned_5p
            raw_end = send + unaligned_3p
        else:
            raw_start = send - 1 - unaligned_3p
            raw_end = sstart + unaligned_5p
        subj_len = subject_lengths.get(subject, 0)
        start = max(0, raw_start)
        end = min(subj_len, raw_end) if subj_len else raw_end
        site_key = (subject, start, end, strand, primer)
        score = (effective_mismatches, gaps, unaligned_3p, -length, unaligned_5p, raw_start, raw_end, length, qseq, sseq)
        if site_key not in best_by_site or score[:4] < best_by_site[site_key][:4]:
            best_by_site[site_key] = score

    # Supplement BLAST+ with streaming exact pigeonhole scanning for ungapped matches when panel is bounded,
    # guaranteeing spaced 2-3 mismatch off-targets (with no 7-mer exact seed) are never missed without full-DB RAM copy.
    total_len = int(manifest.get("total_length") or sum(subject_lengths.values()))
    hit_subjects: set[str] = {site_key[0] for site_key in best_by_site}
    panel_seqs: dict[str, str] = {}
    if max_mismatches >= 1 and total_len <= 5_000_000:
        prepared_primers = [(primer, seq, len(seq), reverse_complement(seq)) for primer, seq in pair.items()]
        for subject, subj_seq in iter_panel_sequences(fasta_path):
            subj_has_hit = subject in hit_subjects
            for primer, primer_seq, p_len, p_rc in prepared_primers:
                lim = len(subj_seq) - p_len + 1
                if lim <= 0:
                    continue
                for strand, word in ((1, primer_seq), (-1, p_rc)):
                    for pos, mm in engines.find_mismatched_positions(subj_seq, word, lim, max_mismatches):
                        site_key = (subject, pos, pos + p_len, strand, primer)
                        score = (mm, 0, 0, -p_len, 0, pos, pos + p_len, p_len, "", "")
                        if site_key not in best_by_site or score[:4] < best_by_site[site_key][:4]:
                            best_by_site[site_key] = score
                        subj_has_hit = True
            if subj_has_hit:
                panel_seqs[subject] = subj_seq
    elif hit_subjects:
        panel_seqs = load_panel_sequences(fasta_path, needed_subjects=hit_subjects)

    hits = []
    for i, (site_key, score) in enumerate(sorted(best_by_site.items()), 1):
        subject, start, end, strand, primer = site_key
        eff_mm, gaps, unaligned_3p, neg_len, unaligned_5p, raw_start, raw_end, _aln_len, qseq, sseq = score
        primer_seq = pair[primer]
        subj_seq = panel_seqs.get(subject, "")
        # Reconstruct full primer-length target window (padding edge overhangs with '-') when ungapped;
        # otherwise augment aligned qseq/sseq with unaligned 5'/3' overhangs so 3'-end gaps are scored honestly.
        if gaps == 0 and subj_seq and (raw_end - raw_start) == len(primer_seq):
            left_pad = "-" * max(0, -raw_start)
            right_pad = "-" * max(0, raw_end - len(subj_seq))
            window = left_pad + subj_seq[max(0, raw_start):min(len(subj_seq), raw_end)] + right_pad
            if strand == 1:
                target_5to3 = window
            else:
                target_5to3 = reverse_complement(window)
            risk = thermo.score_primer_binding_risk(primer_seq, target_5to3)
        elif qseq and sseq and len(qseq) == len(sseq):
            full_q = (primer_seq[:unaligned_5p] if unaligned_5p > 0 else "") + qseq + (
                primer_seq[len(primer_seq) - unaligned_3p:] if unaligned_3p > 0 else ""
            )
            full_s = ("-" * max(0, unaligned_5p)) + sseq + ("-" * max(0, unaligned_3p))
            risk = thermo.score_primer_binding_risk(full_q, full_s)
        else:
            risk = thermo.score_primer_binding_risk(primer_seq, primer_seq)
        hits.append({
            "id": str(i),
            "subject": subject,
            "start": start,
            "end": end,
            "strand": strand,
            "primer": primer,
            "mismatches": eff_mm,
            "gaps": gaps,
            "three_prime_unaligned": unaligned_3p,
            "alignment_length": -neg_len,
            **risk,
        })

    products = exact_products(hits, params["product_min"], params["product_max"], panel_seqs=panel_seqs)
    warnings = ["NOT_GENOME_WIDE_SPECIFICITY"]
    if manifest.get("scope") == "panel":
        warnings.insert(0, "LIMITED_REFERENCE_PANEL")
    if max_mismatches == 0 and max_gaps == 0:
        warnings.append("FULL_LENGTH_EXACT_MATCHES_ONLY")
    else:
        warnings.append(f"MISMATCH_TOLERANT_UP_TO_{max_mismatches}")

    return {
        "hits": hits,
        "products": products,
        "raw_output": raw,
        "engine": {"name": "BLAST+", "version": payload["expected_engine_version"]},
        "manifest": manifest,
        "evidence": {
            "execution": "completed",
            "scope": manifest.get("scope", "panel"),
            "coverage": manifest.get("coverage", "limited"),
            "outcome": "products_found" if products else "no_products_observed",
            "validation": "untested",
            "warnings": warnings,
        },
    }


def index_reference_sync(store: Store, args: dict, run) -> dict:
    """Synchronously build and publish a local BLAST+ reference index (shared by CLI and MCP)."""
    cap = capability(store=store)
    if not cap["available"]:
        raise ApiError(503, "BLAST_UNAVAILABLE", "Install matching local BLAST+ executables")
    dataset_id = str(args["dataset_id"])
    ds_name = str(args["name"]).strip()
    use_bundled = bool(args.get("use_bundled_panel", False))
    release_id = uid()
    job_id = uid()
    stamp = now()

    if use_bundled or dataset_id == "reviewed-transcripts-v1":
        dataset_id = "reviewed-transcripts-v1"
        ds_name = ds_name or "Reviewed research transcripts"
        payload = {"panel": dataset_id, "release_id": release_id, "expected_engine_version": cap["version"]}
    else:
        body = CustomReferenceInput.model_validate({
            k: v for k, v in args.items() if k != "use_bundled_panel"
        })
        entries = collect_reference_entries(store, body)
        fasta_bytes, records_meta = entries_to_fasta(entries)
        if len(fasta_bytes) > 8 * 1024 * 1024:
            raise ApiError(413, "REFERENCE_TOO_LARGE", "Custom reference FASTA exceeds 8 MiB")
        blob_sha = store.put_blob(fasta_bytes)
        payload = {
            "panel": dataset_id,
            "release_id": release_id,
            "expected_engine_version": cap["version"],
            "custom": True,
            "source_blob_sha256": blob_sha,
            "records": records_meta,
            "total_length": sum(item["length"] for item in records_meta),
        }

    manifest = make_index(store, payload, run)
    payload_json = canonical(payload)
    with store.tx(write=True) as db:
        db.execute("INSERT OR IGNORE INTO reference_datasets VALUES (?, ?, NULL)", (dataset_id, ds_name))
        db.execute("UPDATE reference_datasets SET name=? WHERE id=?", (ds_name, dataset_id))
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at) VALUES (?,NULL,'reference_index','succeeded',?,?,?)",
            (job_id, payload_json, stamp, stamp),
        )
        publish_reference(db, {"id": job_id, "payload": payload}, manifest)
    return {
        "dataset_id": dataset_id,
        "name": ds_name,
        "release_id": release_id,
        "job_id": job_id,
        "engine": {"name": "BLAST+", "version": cap["version"]},
        "manifest": manifest,
        "validation": "untested",
    }


def check_specificity_sync(store: Store, args: dict, run) -> dict:
    """Synchronously screen primer specificity against an indexed local BLAST+ release (shared by CLI and MCP)."""
    cap = capability(store=store)
    if not cap["available"]:
        raise ApiError(503, "BLAST_UNAVAILABLE", "Local BLAST+ is unavailable")
    validated = DirectSpecificityInput.model_validate({
        "project_id": args.get("project_id"),
        "reference_release_id": str(args["reference_release_id"]),
        "forward": str(args["forward"]).strip().upper(),
        "reverse": str(args["reverse"]).strip().upper(),
        "product_min": int(args.get("product_min", 1)),
        "product_max": int(args.get("product_max", 2000)),
        "max_mismatches": int(args.get("max_mismatches", 0)),
        "max_gaps": int(args.get("max_gaps", 0)),
    })
    params = {
        "product_min": validated.product_min,
        "product_max": validated.product_max,
        "max_mismatches": validated.max_mismatches,
        "max_gaps": validated.max_gaps,
    }
    with store.tx() as db:
        release = release_for(db, validated.reference_release_id)
        if validated.project_id:
            ensure_active_project(db, validated.project_id)
    payload = {
        "reference": release,
        "pair": {"forward": validated.forward, "reverse": validated.reverse},
        "parameters": params,
        "expected_engine_version": cap["version"],
        **({"template": args["template"]} if isinstance(args.get("template"), dict) else {}),
    }
    result = indexed_search(store, payload, run)
    result.pop("raw_output", None)
    if validated.project_id:
        pid = validated.project_id
        stamp = now()
        job_id, run_id = uid(), uid()
        payload_json = canonical(payload)
        res_json = canonical(result)
        with store.tx(write=True) as db:
            db.execute(
                "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at,run_id) VALUES (?,?,?,'succeeded',?,?,?,?)",
                (job_id, pid, "specificity", payload_json, stamp, stamp, run_id),
            )
            db.execute(
                "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, pid, "specificity", job_id, stamp, payload_json, sha256(payload_json), res_json, __version__),
            )
        result["saved_run_id"] = run_id
    return result
