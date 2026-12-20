"""Consistent SQLite snapshot, verified offline workspace copy, and rotating local hot backup."""
from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import threading
from collections.abc import Iterator
from contextlib import ExitStack, closing, contextmanager
from datetime import UTC, datetime
from io import BufferedReader
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from filelock import FileLock
from pydantic import Field

from . import evidence_runs
from .bio import StrictModel
from .storage import (
    DIGEST,
    SCHEMA_VERSION,
    ApiError,
    Store,
    canonical,
    load_strict_json,
    store_for,
)

router = APIRouter(tags=["Local hot backups"])
LOG = logging.getLogger("openmollab")

DB = "workspace.sqlite3"
MANIFEST = "backup-manifest.json"
SAFE = re.compile(r"(?:workspace\.sqlite3|blobs/[a-f0-9]{64}|references/[a-f0-9]{32}/panel\.[a-z0-9]+)")
PAPER_ROOT = "paper-reader-v1"
PAPER_CATALOG = "genome-gazing.omlpapers"
_PAPER_SCOPE = re.compile(r"(?:inbox|[a-f0-9]{64})")
_PAPER_NOTE = re.compile(r"[a-f0-9]{64}\.json")
_PAPER_PACK = re.compile(r"([a-f0-9]{64})\.omlpapers")
_PAPER_PACK_LIMIT = 2 * 1024 * 1024
_PAPER_PACK_COUNT_LIMIT = 128
_PAPER_ORGANIZATION_LIMIT = 8 * 1024 * 1024
_PAPER_PATH = re.compile(
    r"paper-reader-v1/(?:genome-gazing\.omlpapers|(?:inbox|[a-f0-9]{64})/"
    r"(?:organization\.json|packs/[a-f0-9]{64}\.omlpapers|notes/[a-f0-9]{64}\.json"
    r"|documents/[a-f0-9]{64}/(?:metadata\.json|paper\.pdf)))"
)
BACKUP_PREFIX = "openmollab-backup-"
_BACKUP_THREAD_LOCK = threading.Lock()
_WORKSPACE_ID_FILE = ".hot-backup-id"
_WORKSPACE_ID = re.compile(r"[a-f0-9]{32}")
_LABEL_SAFE = re.compile(r"[^A-Za-z0-9_-]+")
_SNAPSHOT_SUFFIX = re.compile(r"[0-9]{8}T[0-9]{6}_[0-9]{6}Z-[a-f0-9]{6}-[A-Za-z0-9_][A-Za-z0-9_-]{0,23}")


def verify_db(path):
    try:
        return _verify_db(path)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Invalid backup database metadata") from exc


def _verify_db(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not 1 <= version <= SCHEMA_VERSION:
            raise ValueError("Backup database schema is not supported")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup database failed integrity checks")
        blob_hashes = {row[0] for row in db.execute("SELECT original_sha256 FROM sequence_imports")}
        for query, field in (("SELECT files FROM report_snapshots", "reports"),
                             ("SELECT attachments FROM validations", "attachments")):
            for (entry,) in db.execute(query):
                parsed = load_strict_json(entry)
                values = parsed.values() if field == "reports" else parsed
                blob_hashes.update(item["sha256"] for item in values)
        for (entry,) in db.execute("SELECT result_json FROM analysis_runs"):
            blob_hashes.update(item["sha256"] for item in load_strict_json(entry).get("artifacts", {}).values())
        if version >= 2:
            blob_hashes.update(row[0] for row in db.execute(
                "SELECT input_sha256 FROM evidence_runs UNION SELECT result_sha256 FROM evidence_runs"
            ))
            for kind, entry in db.execute("SELECT kind,provenance_json FROM evidence_runs"):
                provenance = load_strict_json(entry)
                # A size indicates a retained auxiliary file, such as instrument data or BAM.
                if isinstance(provenance, dict) and provenance.get("source_size"):
                    digest = provenance.get("source_sha256")
                    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                        raise ValueError("Invalid archived supplementary file digest")
                    blob_hashes.add(digest)
                if kind == "rna_seq" and isinstance(provenance, dict) and provenance.get("bam_index") is not None:
                    descriptor = provenance["bam_index"]
                    digest = descriptor.get("sha256") if isinstance(descriptor, dict) else None
                    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                        raise ValueError("Invalid archived BAM index digest")
                    blob_hashes.add(digest)
                if kind == "single_cell_umi" and isinstance(provenance, dict) and provenance.get("droplet_analysis") is not None:
                    descriptor = evidence_runs.DropletDescriptor.model_validate(provenance["droplet_analysis"])
                    blob_hashes.add(descriptor.sha256)
        if version >= 3:
            blob_hashes.update(row[0] for row in db.execute("SELECT source_sha256 FROM imported_reports"))
        if version >= 4:
            blob_hashes.update(row[0] for row in db.execute("SELECT original_sha256 FROM library_versions"))
        refs = {rid: load_strict_json(info)["files"] for rid, info in db.execute("SELECT id,manifest_json FROM reference_releases")}
    expected = {f"blobs/{d}": d for d in blob_hashes}
    expected.update({f"references/{rid}/{name}": d for rid, files in refs.items() for name, d in files.items()})
    if any(not SAFE.fullmatch(name) or not DIGEST.fullmatch(d) for name, d in expected.items()):
        raise ValueError("Invalid backup data manifest")
    return expected


def _check_artifact_path(path: Path) -> None:
    if any(item.is_symlink() for item in (path, path.parent, path.parent.parent)):
        raise ValueError("Symlinks are not accepted in backup artifacts")
    if not path.is_file():
        raise ValueError(f"Missing backup artifact {path.name}")


def _file_sha256(path: Path) -> str:
    _check_artifact_path(path)
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


@contextmanager
def _paper_directory(root: Path, parts: tuple[str, ...]) -> Iterator[int]:
    """Open each directory relative to a checked parent, without following links."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        fd = os.open(root, flags)
        stack.callback(os.close, fd)
        for part in parts:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def _paper_names(root: Path, parts: tuple[str, ...], *, optional: bool = False) -> set[str]:
    try:
        with _paper_directory(root, parts) as fd:
            return set(os.listdir(fd))
    except FileNotFoundError:
        if optional:
            return set()
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise ValueError("Invalid paper-reader directory; expected directories without symlinks") from exc
        raise


@contextmanager
def _open_paper(root: Path, name: str) -> Iterator[BufferedReader]:
    if not _PAPER_PATH.fullmatch(name):
        raise ValueError("Invalid paper-reader artifact path")
    parts = tuple(name.split("/"))
    with _paper_directory(root, parts[:-1]) as parent:
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise ValueError("Symlinks are not accepted in paper-reader artifacts") from exc
            raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Paper-reader artifact must be a regular file")
            with open(fd, "rb", closefd=False) as handle:
                yield handle
        finally:
            os.close(fd)


def _bounded_paper_bytes(name: str, handle: BufferedReader) -> bytes | None:
    # Legacy reader artifacts retain their existing streaming path.
    if "/packs/" in name:
        limit = _PAPER_PACK_LIMIT
    elif name.endswith("/organization.json"):
        limit = _PAPER_ORGANIZATION_LIMIT
    else:
        return None
    payload = handle.read(limit + 1)
    if len(payload) > limit:
        raise ValueError(f"Paper-reader artifact exceeds size limit: {name}")
    if "/packs/" in name:
        leaf = name.rsplit("/", 1)[1]
        expected = leaf.removesuffix(".omlpapers")
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(
                f"Paper-reader pack filename checksum mismatch: {name}. "
                "Move that damaged file to a safe location outside the library, "
                "reimport the original pack in the same project or inbox, then retry. "
                "请先将这份受损文件另存到阅读库外，在同一项目或收件箱重新导入原论文包，然后重试。"
            )
    return payload


def _paper_files(root: Path) -> dict[str, str]:
    base = (PAPER_ROOT,)
    children = _paper_names(root, base, optional=True)
    paths: list[tuple[str, ...]] = []
    if PAPER_CATALOG in children:
        paths.append((*base, PAPER_CATALOG))
    for scope in sorted(name for name in children if _PAPER_SCOPE.fullmatch(name)):
        parent = (*base, scope)
        folders = _paper_names(root, parent)
        if "organization.json" in folders:
            paths.append((*parent, "organization.json"))
        if "packs" in folders:
            packs = (*parent, "packs")
            pack_names = sorted(name for name in _paper_names(root, packs) if _PAPER_PACK.fullmatch(name))
            if len(pack_names) > _PAPER_PACK_COUNT_LIMIT:
                raise ValueError("Paper-reader scope contains too many paper packs")
            paths.extend((*packs, name) for name in pack_names)
        if "notes" in folders:
            notes = (*parent, "notes")
            paths.extend((*notes, name) for name in sorted(_paper_names(root, notes)) if _PAPER_NOTE.fullmatch(name))
        if "documents" in folders:
            documents = (*parent, "documents")
            for key in sorted(name for name in _paper_names(root, documents) if DIGEST.fullmatch(name)):
                document = (*documents, key)
                names = _paper_names(root, document)
                if not {"metadata.json", "paper.pdf"} <= names:
                    relative = "/".join(document)
                    raise ValueError(
                        f"Paper-reader document is missing metadata.json or paper.pdf in {relative}. "
                        "Reimport the original PDF in the same project or inbox and retry the backup. "
                        "请在原项目或阅读收件箱重新导入同一份 PDF，再重试备份。"
                    )
                paths.extend((*document, name) for name in ("metadata.json", "paper.pdf"))
    result = {}
    for parts in paths:
        name = "/".join(parts)
        with _open_paper(root, name) as handle:
            payload = _bounded_paper_bytes(name, handle)
            result[name] = (
                hashlib.file_digest(handle, "sha256").hexdigest()
                if payload is None
                else hashlib.sha256(payload).hexdigest()
            )
    return result


def _workspace_id(source: Path, *, create: bool = False) -> str | None:
    """A restore starts a new rotation lineage. Listing never creates a marker."""
    path = source / _WORKSPACE_ID_FILE
    if create and not (source / DB).is_file():
        raise ValueError("Source workspace does not exist")
    if not path.exists() and not path.is_symlink():
        if not create:
            return None
        # Atomically publish a complete id, even with two processes and different destinations.
        with tempfile.NamedTemporaryFile(dir=source, prefix=".hot-backup-id-", delete=False) as out:
            pending = Path(out.name)
            try:
                out.write(secrets.token_hex(16).encode("ascii"))
                out.flush()
                os.fsync(out.fileno())
                try:
                    os.link(pending, path)
                except FileExistsError:
                    pass
            finally:
                pending.unlink(missing_ok=True)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != 32:
        raise ValueError("Workspace backup identity is invalid; existing backups were not changed")
    value = path.read_text("ascii")
    if not _WORKSPACE_ID.fullmatch(value):
        raise ValueError("Workspace backup identity is invalid; existing backups were not changed")
    # Ordinary directory copies include the marker. Distinguish their physical roots
    # too, so a copied workspace cannot rotate its sibling's history in a shared folder.
    stat = source.stat()
    return hashlib.sha256(f"{value}:{stat.st_dev}:{stat.st_ino}".encode("ascii")).hexdigest()[:32]


def _read_manifest(source: Path, *, owner: str | None = None) -> tuple[int, dict[str, str]]:
    path = source / MANIFEST
    _check_artifact_path(path)
    raw = load_strict_json(path.read_text("utf-8"))
    if owner is not None and (not isinstance(raw, dict) or raw.get("workspace_id") != owner):
        raise ValueError("Backup does not belong to this workspace")
    if not isinstance(raw, dict) or type(raw.get("version")) is not int or raw["version"] not in (1, 2):
        raise ValueError("Invalid backup manifest")
    version = raw["version"]
    if owner is not None and set(raw) != {"version", "workspace_id", "files"}:
        raise ValueError("Unrecognized hot backup metadata")
    files = raw.get("files")
    if not isinstance(files, dict) or DB not in files or any(
        not (SAFE.fullmatch(name) or (version == 2 and _PAPER_PATH.fullmatch(name)))
        or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
        for name, digest in files.items()
    ):
        raise ValueError("Invalid backup manifest")
    return version, files


def _check_paper_manifest(source: Path, version: int, manifest: dict[str, str]) -> dict[str, str]:
    if version == 1:
        return {}
    expected = {name: digest for name, digest in manifest.items() if _PAPER_PATH.fullmatch(name)}
    if not expected or _paper_files(source) != expected:
        raise ValueError("Checksum mismatch or incomplete paper-reader manifest")
    return expected


def _verify_snapshot(source: Path, *, owner: str | None = None) -> dict[str, str]:
    version, manifest = _read_manifest(source, owner=owner)
    if _file_sha256(source / DB) != manifest[DB]:
        raise ValueError(f"Checksum mismatch for {DB}")
    paper = _check_paper_manifest(source, version, manifest)
    if manifest != {DB: manifest[DB], **verify_db(source / DB), **paper}:
        raise ValueError("Backup manifest does not match its database references")
    for name, digest in manifest.items():
        if name != DB and name not in paper and _file_sha256(source / name) != digest:
            raise ValueError(f"Checksum mismatch for {name}")
    return manifest


def copy_verified(source, target, digest):
    _check_artifact_path(source)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copyfile(source, target)
    if _file_sha256(target) != digest:
        raise ValueError(f"Checksum mismatch for {target.name}")


def transfer(source: Path, destination: Path, *, restoring=False, workspace_id: str | None = None):
    if destination.expanduser().is_symlink():
        raise ValueError("Choose a new destination outside the source")
    source, destination = source.expanduser().resolve(), destination.expanduser().resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError("Choose a new destination outside the source")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".openmollab-", dir=destination.parent) as work:
        staging = Path(work) / "workspace"
        staging.mkdir(mode=0o700)
        if restoring:
            version, source_manifest = _read_manifest(source)
            copy_verified(source / DB, staging / DB, source_manifest[DB])
        else:
            if not (source / DB).is_file():
                raise ValueError("Source workspace does not exist")
            origin = Store(source).connect()
            target = sqlite3.connect(staging / DB)
            try:
                origin.backup(target)
            finally:
                target.close()
                origin.close()
        files = verify_db(staging / DB)
        if restoring:
            paper = _check_paper_manifest(source, version, source_manifest)
        else:
            paper = _paper_files(source)
            version = 2 if paper else 1
        manifest = {DB: _file_sha256(staging / DB), **files, **paper}
        if restoring and source_manifest != manifest:
            raise ValueError("Backup manifest does not match its database references")
        for name, digest in files.items():
            copy_verified(source / name, staging / name, digest)
        for name, digest in paper.items():
            paper_path = staging / name
            paper_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with _open_paper(source, name) as original, paper_path.open("xb") as output:
                payload = _bounded_paper_bytes(name, original)
                if payload is None:
                    shutil.copyfileobj(original, output)
                else:
                    output.write(payload)
            if _file_sha256(paper_path) != digest:
                raise ValueError(f"Checksum mismatch for {name}")
        for folder in ("blobs", "references"):
            (staging / folder).mkdir(mode=0o700, exist_ok=True)
        if not restoring:
            document = {"version": version, "files": manifest}
            if workspace_id is not None:
                document["workspace_id"] = workspace_id
            (staging / MANIFEST).write_text(canonical(document) + "\n", encoding="utf-8")
        if (not restoring or version == 2) and _paper_files(source) != paper:
            raise ValueError("Paper-reader files changed during backup or restore; try again")
        if destination.exists() or destination.is_symlink():
            raise ValueError("Destination appeared during transfer")
        staging.rename(destination)
    return {"status": "ok", "files": len(manifest)}


def default_auto_backup_dir(workspace_root: Path) -> Path:
    """Return the safe sibling backup folder outside the active workspace directory."""
    env_dir = os.environ.get("OPENMOLLAB_AUTO_BACKUP_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    resolved = workspace_root.expanduser().resolve()
    return resolved.parent / f"{resolved.name}-backups"


def _sanitize_label(label: str) -> str:
    cleaned = _LABEL_SAFE.sub("-", label.strip()).strip("-")[:24]
    return cleaned or "auto"


def _dir_size_bytes(folder: Path) -> int:
    total = 0
    for p in folder.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total


def list_hot_backups(source: Path, *, backup_dir: Path | None = None) -> dict[str, Any]:
    """List verified timestamped local hot backups for a workspace."""
    bdir = (backup_dir.expanduser().resolve() if backup_dir is not None else default_auto_backup_dir(source))
    items: list[dict[str, Any]] = []
    owner = _workspace_id(source.expanduser().resolve())
    if bdir.is_dir() and owner:
        candidates = sorted(
            [p for p in bdir.iterdir() if p.is_dir() and not p.is_symlink() and p.name.startswith(f"{BACKUP_PREFIX}{owner}-")],
            key=lambda p: p.name,
            reverse=True,
        )
        for entry in candidates:
            try:
                files_map = _verify_snapshot(entry, owner=owner)
                mtime = datetime.fromtimestamp(entry.stat().st_mtime, tz=UTC).isoformat()
                items.append({
                    "name": entry.name,
                    "path": str(entry),
                    "created_at": mtime,
                    "files": len(files_map),
                    "db_sha256": str(files_map[DB]),
                    "total_bytes": _dir_size_bytes(entry),
                })
            except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
                LOG.warning("Skipped invalid hot backup %s: %s", entry.name, exc)
                continue
    return {
        "backup_dir": str(bdir),
        "count": len(items),
        "items": items,
    }


def _rotation_layout(snapshot: Path, manifest: dict[str, str]) -> tuple[set[Path], set[Path]]:
    """Only a closed, original snapshot tree may be pruned, never adjacent user files."""
    files = {snapshot / MANIFEST, *(snapshot / name for name in manifest)}
    dirs = {snapshot, snapshot / "blobs", snapshot / "references"}
    for file in files:
        parent = file.parent
        while parent != snapshot:
            dirs.add(parent)
            parent = parent.parent
    allowed = files | dirs
    seen_files = set()
    for directory in sorted(dirs, key=lambda p: len(p.parts)):
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("Unexpected backup directory")
        for child in directory.iterdir():
            if child not in allowed or child.is_symlink():
                raise ValueError("Backup contains additional files")
            if child in files:
                if not child.is_file():
                    raise ValueError("Unexpected backup file")
                seen_files.add(child)
    if seen_files != files:
        raise ValueError("Backup is missing files")
    return files, dirs


def create_hot_backup(
    source: Path,
    *,
    backup_dir: Path | None = None,
    keep_last: int = 5,
    label: str = "auto",
) -> dict[str, Any]:
    """Perform an online sqlite3.backup() hot snapshot into a sibling directory and rotate old snapshots."""
    if not (1 <= keep_last <= 50):
        raise ValueError("keep_last must be between 1 and 50")
    src = source.expanduser().resolve()
    bdir = (backup_dir.expanduser().resolve() if backup_dir is not None else default_auto_backup_dir(src))
    if bdir.is_relative_to(src):
        raise ValueError("Backup directory must be located outside the active workspace directory")
    bdir.mkdir(parents=True, exist_ok=True, mode=0o700)

    # Serialize snapshot creation and rotation across both threads and processes (CLI + HTTP + scheduler).
    with _BACKUP_THREAD_LOCK, FileLock(str(bdir / ".backup.lock"), timeout=30):
        owner = _workspace_id(src, create=True)
        assert owner is not None
        prefix = f"{BACKUP_PREFIX}{owner}-"
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S_%fZ")
        tag = _sanitize_label(label)
        name = f"{prefix}{stamp}-{secrets.token_hex(3)}-{tag}"
        dest = bdir / name
        res = transfer(src, dest, workspace_id=owner)

        # Rotate older verified snapshots beyond keep_last (never touch unrelated directories or the just-created snapshot).
        existing_pairs: list[tuple[int, str, Path]] = []
        for p in bdir.iterdir():
            if (not p.name.startswith(prefix) or not _SNAPSHOT_SUFFIX.fullmatch(p.name[len(prefix):])
                    or p.is_symlink() or not p.is_dir()):
                continue
            try:
                if p != dest:
                    _rotation_layout(p, _verify_snapshot(p, owner=owner))
                existing_pairs.append((p.stat().st_mtime_ns, p.name, p))
            except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
                LOG.warning("Kept unrecognized or invalid hot backup %s: %s", p.name, exc)
                continue
        # Always reserve the new copy, even if the clock has moved backwards.
        existing_pairs.sort(key=lambda item: (item[2] == dest, item[0], item[1]), reverse=True)
        existing = [item[2] for item in existing_pairs]
        pruned: list[str] = []
        for stale in existing[keep_last:]:
            if stale.resolve() == dest.resolve():
                continue
            if stale.resolve().parent == bdir and not stale.is_symlink():
                try:
                    files, dirs = _rotation_layout(stale, _verify_snapshot(stale, owner=owner))
                    # Do not recursively delete a note added after verification.
                    for item in files:
                        item.unlink()
                    for directory in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
                        directory.rmdir()
                    pruned.append(stale.name)
                except (OSError, ValueError) as exc:
                    LOG.warning("Skipped pruning hot backup %s: %s", stale.name, exc)

        return {
            "status": "ok",
            "backup_name": name,
            "backup_path": str(dest),
            "backup_dir": str(bdir),
            "created_at": datetime.now(UTC).isoformat(),
            "files": res["files"],
            "keep_last": keep_last,
            "kept_count": len(existing) - len(pruned),
            "pruned_count": len(pruned),
            "pruned_names": pruned,
        }


def restore_hot_backup(backup_path: Path, destination: Path) -> dict[str, Any]:
    """Restore a verified hot backup strictly into a new non-existent workspace directory."""
    return transfer(backup_path, destination, restoring=True)


def _bounded_interval(minutes: int) -> int:
    return minutes if 0 <= minutes <= int(threading.TIMEOUT_MAX) // 60 else 0


def auto_backup_settings() -> tuple[int, int]:
    """Use the same safe settings at startup and in the status endpoint."""
    try:
        interval = _bounded_interval(int(os.environ.get("OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN", "0")))
    except ValueError:
        interval = 0
    try:
        keep = max(1, min(50, int(os.environ.get("OPENMOLLAB_AUTO_BACKUP_KEEP", "5"))))
    except ValueError:
        keep = 5
    return interval, keep


class AutoBackupScheduler:
    """Periodic offline SQLite hot-backup scheduler attached to FastAPI lifespan."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        interval_minutes: int = 0,
        keep_last: int = 5,
        run_on_start: bool = False,
        backup_dir: Path | None = None,
    ) -> None:
        self.workspace_root = workspace_root
        self.interval_minutes = _bounded_interval(interval_minutes)
        self.keep_last = max(1, min(50, keep_last))
        self.run_on_start = run_on_start
        self.backup_dir = backup_dir
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self.interval_minutes <= 0 and not self.run_on_start:
            return
        self._thread = threading.Thread(target=self._loop, name="openmollab-autobackup", daemon=True)
        self._thread.start()

    def _run_once(self) -> None:
        try:
            if (self.workspace_root / DB).is_file():
                create_hot_backup(
                    self.workspace_root,
                    backup_dir=self.backup_dir,
                    keep_last=self.keep_last,
                    label="auto",
                )
        except (OSError, ValueError, sqlite3.Error) as exc:
            LOG.warning("Automatic hot backup skipped: %s", exc)

    def _loop(self) -> None:
        if self.run_on_start:
            self._run_once()
        if self.interval_minutes <= 0:
            return
        wait_s = float(self.interval_minutes * 60)
        while not self._stop.wait(wait_s):
            self._run_once()

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


class HotBackupRunInput(StrictModel):
    keep_last: int = Field(default=5, ge=1, le=50)
    label: str = Field(default="manual", min_length=1, max_length=24)


@router.get("/workspace/backups")
def api_list_backups(request: Request) -> dict[str, Any]:
    """List verified local hot backups stored alongside the active workspace."""
    store = store_for(request)
    info = list_hot_backups(store.root)
    interval_min, keep_n = auto_backup_settings()
    return {
        **info,
        "auto_backup_interval_min": interval_min,
        "auto_backup_keep_last": keep_n,
        "restore_policy": "new_directory_only_never_overwrites",
    }


@router.post("/workspace/backups/run", status_code=201)
def api_run_hot_backup(body: HotBackupRunInput, request: Request) -> dict[str, Any]:
    """Trigger an immediate verified SQLite online hot backup with automatic rotation."""
    store = store_for(request)
    try:
        return create_hot_backup(store.root, keep_last=body.keep_last, label=body.label)
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise ApiError(422, "HOT_BACKUP_FAILED", str(exc)) from None
