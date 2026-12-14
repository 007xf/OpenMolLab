"""Workspace transactions and verified content-addressed storage (Layer 0)."""
from __future__ import annotations

import base64
import errno
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import local
from time import monotonic, sleep
from typing import TYPE_CHECKING, BinaryIO
from urllib.parse import quote
from uuid import uuid4

from .schema import MIGRATIONS, SCHEMA_VERSION

if TYPE_CHECKING:
    from fastapi import Request, Response
    from fastapi.responses import FileResponse

DIGEST = re.compile(r"[0-9a-f]{64}")
DB_TIMEOUT_SECONDS = 5


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}


def uid() -> str:
    return uuid4().hex


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def sha256(value: bytes | str) -> str:
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def _unique_json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, val in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = val
    return out


def _refuse_json_constant(_value: str):
    raise ValueError("non-finite JSON constant")


def _finite_json_float(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def load_strict_json(raw: str | bytes):
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity constants."""
    try:
        return json.loads(raw, object_pairs_hook=_unique_json_pairs,
                          parse_constant=_refuse_json_constant, parse_float=_finite_json_float)
    except RecursionError:
        raise ValueError("JSON nesting exceeds the supported depth") from None


def spreadsheet_cell(value) -> str:
    """Neutralize CSV/TSV formula injection prefixes (ASCII & full-width) for spreadsheet safety."""
    text = str(value)
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def _attachment_headers(filename: str, digest: str) -> dict[str, str]:
    # Starlette encodes headers as latin-1. Keep safe ASCII names unchanged,
    # and carry Unicode in the standard UTF-8 filename* parameter.
    name = re.sub(r'[\x00-\x1f\x7f/\\]', "_", filename)
    fallback = re.sub(r'[^ -~]|"', "_", name)
    disposition = f'attachment; filename="{fallback}"'
    if name != fallback:
        disposition += "; filename*=UTF-8''" + quote(name, safe="")
    return {
            "Content-Disposition": disposition,
            "ETag": f'"{digest}"',
            "X-Content-SHA256": digest,
            "Content-Digest": "sha-256=:" + base64.b64encode(bytes.fromhex(digest)).decode() + ":",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; base-uri 'none'; form-action 'none'",
    }


def attachment_response(data: bytes, media_type: str, filename: str, digest: str) -> Response:
    from fastapi import Response

    return Response(data, media_type=media_type, headers=_attachment_headers(filename, digest))


def attachment_file_response(path: Path, media_type: str, filename: str, digest: str) -> FileResponse:
    from fastapi.responses import FileResponse

    return FileResponse(path, media_type=media_type, headers=_attachment_headers(filename, digest))


@contextmanager
def new_private_output(path: Path, *, probe_link: bool = False):
    """Stage beside the target. Publish complete, synced bytes without replacing any name."""
    if path.exists() or path.is_symlink():
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".openmollab-export-") as pending:
        if probe_link:
            # Test the actual volume before a state-changing request. Never link
            # to the user's destination until all data is verified and synced.
            probe = pending.name + ".probe"
            os.link(pending.name, probe)
            os.unlink(probe)
        yield pending
        pending.flush()
        os.fsync(pending.fileno())
        # The preflight is not a lock; another writer may have won since then.
        os.link(pending.name, path)


def file_identity(path: Path, output: BinaryIO | None = None) -> tuple[str, int]:
    """Hash a regular local file, optionally copying it with bounded memory."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
            if output is not None:
                output.write(block)
    return digest.hexdigest(), size


def read_bounded(path: Path, limit: int = 8 * 1024 * 1024) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("Use a regular file.")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"File exceeds {limit} bytes.")
    return data


def copy_new_verified(source: Path, target: Path, digest: str, size: int) -> None:
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            if file_identity(source, output) != (digest, size):
                raise ApiError(409, "BLOB_CORRUPT", "Archived content failed its checksum")
    except FileNotFoundError:
        target.unlink(missing_ok=True)
        raise ApiError(409, "BLOB_MISSING", "Archived content is unavailable") from None
    except BaseException:
        target.unlink(missing_ok=True)
        raise


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.database = self.root / "workspace.sqlite3"
        self.blobs = self.root / "blobs"
        self.references = self.root / "references"
        self._atomic = local()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=DB_TIMEOUT_SECONDS, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute("PRAGMA cache_size = -16384")
        return db

    @contextmanager
    def tx(self, *, write=False):
        active = getattr(self._atomic, "connection", None)
        if active is not None:
            savepoint = f"nested_{uid()}"
            active.execute(f"SAVEPOINT {savepoint}")
            try:
                yield active
            except BaseException:
                if active.in_transaction:
                    active.execute(f"ROLLBACK TO {savepoint}")
                    active.execute(f"RELEASE {savepoint}")
                raise
            else:
                active.execute(f"RELEASE {savepoint}")
            return
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def atomic_write(self):
        """Commit a synchronous operation and its nested transactions together."""
        with self.tx(write=True) as db:
            previous = getattr(self._atomic, "connection", None)
            self._atomic.connection = db
            try:
                yield db
            finally:
                self._atomic.connection = previous

    def initialize(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (self.blobs, self.references):
            folder.mkdir(mode=0o700, exist_ok=True)
        db = self.connect()
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported workspace schema version {version}")
            _enable_wal(db)
            if version == SCHEMA_VERSION:
                return
            db.execute("BEGIN IMMEDIATE")
            try:
                # Another initializer may have migrated while this connection waited.
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if not 0 <= version <= SCHEMA_VERSION:
                    raise RuntimeError(f"Unsupported workspace schema version {version}")
                for next_version in range(version + 1, SCHEMA_VERSION + 1):
                    _apply_migration(db, next_version)
                db.commit()
            except BaseException:
                db.rollback()
                raise
        finally:
            db.close()

    def blob_path(self, digest):
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ApiError(422, "INVALID_DIGEST", "Expected a SHA-256 digest")
        return self.blobs / digest

    def put_blob(self, data: bytes) -> str:
        digest = sha256(data)
        path = self.blob_path(digest)
        if path.is_file() and file_identity(path) == (digest, len(data)):
            return digest
        fd, pending = tempfile.mkstemp(dir=self.blobs, prefix=".pending-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(pending, path)
        finally:
            Path(pending).unlink(missing_ok=True)
        return digest

    def get_blob(self, digest) -> bytes:
        path = self.blob_path(digest)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise ApiError(409, "BLOB_MISSING", "Archived content is unavailable") from None
        if sha256(data) != digest:
            raise ApiError(409, "BLOB_CORRUPT", "Archived content failed its checksum")
        return data

    def put_blob_file(self, source: Path, digest: str, size: int) -> str:
        path = self.blob_path(digest)
        if path.is_file() and file_identity(path) == (digest, size):
            return digest
        fd, pending = tempfile.mkstemp(dir=self.blobs, prefix=".pending-")
        try:
            with os.fdopen(fd, "wb") as output:
                if file_identity(source, output) != (digest, size):
                    raise ApiError(409, "BLOB_CORRUPT", "Source contents changed before archiving")
                output.flush()
                os.fsync(output.fileno())
            os.replace(pending, path)
        finally:
            Path(pending).unlink(missing_ok=True)
        return digest

    def verified_blob_file(self, digest: str, size: int) -> Path:
        path = self.blob_path(digest)
        try:
            observed = file_identity(path)
        except FileNotFoundError:
            raise ApiError(409, "BLOB_MISSING", "Archived content is unavailable") from None
        if observed != (digest, size):
            raise ApiError(409, "BLOB_CORRUPT", "Archived content failed its checksum")
        return path


def store_for(request: Request) -> Store:
    return request.app.state.store


def _enable_wal(db: sqlite3.Connection) -> None:
    deadline = monotonic() + DB_TIMEOUT_SECONDS
    while True:
        try:
            if db.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                return
            if db.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal":
                return
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or monotonic() >= deadline:
                raise
        if monotonic() >= deadline:
            raise RuntimeError("Could not enable WAL for workspace")
        sleep(0.01)


def _apply_migration(db: sqlite3.Connection, version: int) -> None:
    # executescript commits an existing SQLite transaction before executing SQL.
    # complete_statement keeps a trigger body together under the migration lock.
    statement = ""
    for line in MIGRATIONS[version - 1].splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise RuntimeError(f"Incomplete workspace migration {version}")
    db.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, now()))
    db.execute(f"PRAGMA user_version = {version}")
