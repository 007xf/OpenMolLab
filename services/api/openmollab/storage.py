"""Workspace transactions and verified content-addressed storage (Layer 0)."""

import base64
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import Request, Response

from .schema import MIGRATIONS, SCHEMA_VERSION

DIGEST = re.compile(r"[0-9a-f]{64}")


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


def load_strict_json(raw: str | bytes):
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity constants."""
    return json.loads(raw, object_pairs_hook=_unique_json_pairs, parse_constant=_refuse_json_constant)


def spreadsheet_cell(value) -> str:
    """Neutralize CSV/TSV formula injection prefixes (ASCII & full-width) for spreadsheet safety."""
    text = str(value)
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def attachment_response(data: bytes, media_type: str, filename: str, digest: str) -> Response:
    """Return an integrity-stamped, sandboxed HTTP file download response."""
    return Response(
        data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "ETag": f'"{digest}"',
            "X-Content-SHA256": digest,
            "Content-Digest": "sha-256=:" + base64.b64encode(bytes.fromhex(digest)).decode() + ":",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; base-uri 'none'; form-action 'none'",
        },
    )


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        self.database = self.root / "workspace.sqlite3"
        self.blobs = self.root / "blobs"
        self.references = self.root / "references"

    def connect(self):
        db = sqlite3.connect(self.database, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        return db

    @contextmanager
    def tx(self, *, write=False):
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

    def initialize(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for folder in (self.blobs, self.references):
            folder.mkdir(mode=0o700, exist_ok=True)
        db = self.connect()
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported workspace schema version {version}")
            db.execute("PRAGMA journal_mode = WAL")
            for next_version in range(version + 1, SCHEMA_VERSION + 1):
                db.executescript(
                    "BEGIN IMMEDIATE;\n" + MIGRATIONS[next_version - 1]
                    + f"\nINSERT INTO schema_migrations VALUES ({next_version}, '{now()}');"
                    + f"\nPRAGMA user_version = {next_version};\nCOMMIT;"
                )
        finally:
            db.close()

    def blob_path(self, digest):
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            raise ApiError(422, "INVALID_DIGEST", "Expected a SHA-256 digest")
        return self.blobs / digest

    def put_blob(self, data: bytes) -> str:
        digest = sha256(data)
        path = self.blob_path(digest)
        if path.is_file() and sha256(path.read_bytes()) == digest:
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


def store_for(request: Request) -> Store:
    return request.app.state.store
