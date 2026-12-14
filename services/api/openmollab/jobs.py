"""Persisted single-worker queue and immutable results."""

import json
import logging
import sqlite3
import sys
import threading
import weakref
from collections.abc import Callable
from pathlib import Path

from . import __version__, schema
from .processes import WORKER_OUTPUT_LIMIT, execute
from .storage import ApiError, canonical, load_strict_json, now, sha256, uid

MAX_PENDING = 64
TERMINAL = {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}
SCHEMA = schema.JOBS_SCHEMA
log = logging.getLogger("openmollab")

# Domain modules register specialized job finalizers here so jobs.py never imports upward.
_PUBLISHERS: dict[str, Callable] = {}
# In-process worker wake-up events keyed by workspace root (cross-process CLI uses the 0.1s fallback).
_WAKEUP_LOCK = threading.Lock()
_WAKEUP_EVENTS: dict[Path, weakref.WeakSet[threading.Event]] = {}


def _register_wakeup(root: Path, event: threading.Event) -> None:
    with _WAKEUP_LOCK:
        bucket = _WAKEUP_EVENTS.get(root)
        if bucket is None:
            bucket = weakref.WeakSet()
            _WAKEUP_EVENTS[root] = bucket
        bucket.add(event)


def _unregister_wakeup(root: Path, event: threading.Event) -> None:
    with _WAKEUP_LOCK:
        bucket = _WAKEUP_EVENTS.get(root)
        if bucket is not None:
            bucket.discard(event)
            if not bucket:
                _WAKEUP_EVENTS.pop(root, None)


def notify_worker(store) -> None:
    """Wake any in-process Worker listening on this workspace immediately."""
    with _WAKEUP_LOCK:
        bucket = _WAKEUP_EVENTS.get(store.root)
        events = list(bucket) if bucket else []
    for event in events:
        event.set()


def register_publisher(kind: str, handler: Callable) -> None:
    """Register a handler(db, job, result, store) -> dict[str, str | None] for a job kind."""
    _PUBLISHERS[kind] = handler


def read_payload(row) -> dict:
    """Decode the frozen request identically for claims, status and retry."""
    try:
        payload = load_strict_json(row["payload_json"])
        if not isinstance(payload, dict):
            raise TypeError
        if payload.get("template") is not None and not isinstance(payload["template"], dict):
            raise TypeError
        return payload
    except (ValueError, TypeError, RecursionError):
        raise ApiError(409, "JOB_PAYLOAD_CORRUPT", "The stored job request is invalid.") from None


def envelope(row):
    error = json.loads(row["error_json"]) if row["error_json"] else None
    corrupt = row["state"] == "failed" and isinstance(error, dict) and error.get("code") == "JOB_PAYLOAD_CORRUPT"
    payload = {} if corrupt else read_payload(row)
    template = payload.get("template") or {}
    keys = row.keys()
    raw_pct = int(row["progress_percent"]) if "progress_percent" in keys and row["progress_percent"] is not None else 0
    raw_stage = str(row["stage"]) if "stage" in keys and row["stage"] else ""
    pct = 100 if row["state"] == "succeeded" else max(0, min(100, raw_pct))
    stage = "completed" if row["state"] == "succeeded" else row["state"]
    if row["state"] == "running" and raw_stage:
        stage = raw_stage
    return {
        "job_id": row["id"], "project_id": row["project_id"], "kind": row["kind"],
        "state": row["state"], "phase": row["state"],
        "progress": 100 if row["state"] == "succeeded" else (pct if row["state"] == "running" else None),
        "progress_percent": pct,
        "stage": stage,
        "status_url": f"/api/v1/jobs/{row['id']}", "run_id": row["run_id"], "report_id": row["report_id"],
        "input_revision": template.get("revision"), "reference_release_id": payload.get("release_id"),
        "parameters_snapshot_id": None if corrupt else sha256(canonical(payload.get("parameters", {}))),
        "created_at": row["created_at"], "updated_at": row["updated_at"], "retry_of": row["retry_of"],
        "error": error,
    }


def update_progress(store, job_id: str, percent: int, stage: str = "") -> None:
    """Record bounded real-time progress (0–100) and stage label for an active job."""
    clamped = max(0, min(100, int(percent)))
    clean_stage = str(stage).strip()[:80]
    with store.tx(write=True) as db:
        db.execute(
            "UPDATE jobs SET progress_percent=?, stage=?, updated_at=? WHERE id=? AND state='running'",
            (clamped, clean_stage, now(), job_id),
        )


def require_job(db, job_id):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if row is None:
        raise ApiError(404, "JOB_NOT_FOUND", "Job was not found")
    return row


def require_run(db, run_id, project_id=None):
    row = db.execute("SELECT * FROM analysis_runs WHERE id=?", (run_id,)).fetchone()
    if row is None or (project_id is not None and row["project_id"] != project_id):
        raise ApiError(404, "RUN_NOT_FOUND", "Analysis run was not found")
    return {
        "id": row["id"], "project_id": row["project_id"], "kind": row["kind"], "job_id": row["job_id"],
        "created_at": row["created_at"], "input": json.loads(row["input_json"]),
        "input_sha256": row["input_sha256"], "result": json.loads(row["result_json"]),
        "software_version": row["software_version"],
    }


def _existing(db, project_id, kind, key, digest):
    if key is None:
        return None
    row = db.execute(
        "SELECT request_sha256,job_id FROM idempotency_records WHERE project_key=? AND kind=? AND key=?",
        (project_id or "", kind, key),
    ).fetchone()
    if row is None:
        return None
    if row["request_sha256"] != digest:
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "This key already refers to another request")
    return envelope(require_job(db, row["job_id"]))


def existing(store, kind, project_id, key, request_identity):
    if key is None:
        return None
    with store.tx() as db:
        return _existing(db, project_id, kind, key, sha256(canonical(request_identity)))


def submit(store, kind, project_id, payload, key=None, *, request_identity=None, retry_of=None):
    if key is not None and not 1 <= len(key) <= 128:
        raise ApiError(422, "INVALID_IDEMPOTENCY_KEY", "Use a key between 1 and 128 characters")
    request_digest = sha256(canonical(payload if request_identity is None else request_identity))
    job_id, timestamp = uid(), now()
    with store.tx(write=True) as db:
        prior = _existing(db, project_id, kind, key, request_digest)
        if prior is not None:
            return prior
        if db.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0] >= MAX_PENDING:
            raise ApiError(429, "QUEUE_FULL", "The local job queue is full", {"retry_after_seconds": 2})
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at,retry_of,progress_percent,stage) VALUES (?,?,?,'queued',?,?,?,?,0,'queued')",
            (job_id, project_id, kind, canonical(payload), timestamp, timestamp, retry_of),
        )
        if key is not None:
            db.execute("INSERT INTO idempotency_records VALUES (?,?,?,?,?)",
                       (project_id or "", kind, key, request_digest, job_id))
        result = envelope(require_job(db, job_id))
    notify_worker(store)
    return result


def cancel(store, job_id):
    with store.tx(write=True) as db:
        state = require_job(db, job_id)["state"]
        if state in {"queued", "running"}:
            next_state = "cancelled" if state == "queued" else "cancelling"
            db.execute("UPDATE jobs SET state=?,stage=?,updated_at=? WHERE id=?", (next_state, next_state, now(), job_id))
        return envelope(require_job(db, job_id))


def recover(store):
    stamp = now()
    with store.tx(write=True) as db:
        db.execute(
            """UPDATE job_attempts SET finished_at=?,
            outcome=(SELECT CASE state WHEN 'cancelling' THEN 'cancelled' ELSE 'interrupted' END
            FROM jobs WHERE id=job_id) WHERE finished_at IS NULL""", (stamp,),
        )
        db.execute(
            "UPDATE jobs SET state='interrupted',stage='interrupted',updated_at=?,error_json=? WHERE state='running'",
            (stamp, canonical({"code": "SERVICE_INTERRUPTED", "message": "The prior worker exited"})),
        )
        db.execute("UPDATE jobs SET state='cancelled',stage='cancelled',updated_at=? WHERE state='cancelling'", (stamp,))


def claim(store):
    with store.tx(write=True) as db:
        while True:
            row = db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if row is None:
                return None
            try:
                payload = read_payload(row)
                break
            except ApiError as exc:
                # Do not start an attempt or rewrite the damaged input. A bad row must
                # not terminate the single worker or block all later requests.
                db.execute(
                    "UPDATE jobs SET state='failed',stage='failed',updated_at=?,error_json=? WHERE id=?",
                    (now(), canonical({"code": exc.code, "message": exc.message}), row["id"]),
                )
        ticket, stamp = uid(), now()
        db.execute("UPDATE jobs SET state='running',claim=?,updated_at=?,progress_percent=10,stage='starting' WHERE id=?",
                   (ticket, stamp, row["id"]))
        db.execute("INSERT INTO job_attempts(job_id,claim,started_at) VALUES (?,?,?)",
                   (row["id"], ticket, stamp))
        return {**dict(row), "state": "running", "stage": "starting", "progress_percent": 10,
                "updated_at": stamp, "claim": ticket, "payload": payload}


def finalize(store, job, result=None, error=None):
    with store.tx(write=True) as db:
        current = require_job(db, job["id"])
        if current["claim"] != job["claim"] or current["state"] not in {"running", "cancelling"}:
            return
        run_id = report_id = None
        stamp = now()
        if current["state"] == "cancelling":
            state, error = "cancelled", None
        elif error is not None:
            state = {"TIMEOUT": "timed_out", "SERVICE_INTERRUPTED": "interrupted"}.get(error["code"], "failed")
        else:
            state = "succeeded"
            publisher = _PUBLISHERS.get(job["kind"])
            if publisher is not None:
                published = publisher(db, job, result, store) or {}
                run_id = published.get("run_id")
                report_id = published.get("report_id")
            elif job["kind"] in {"report", "reference_index"}:
                raise ApiError(500, "PUBLISHER_NOT_REGISTERED", f"No publisher registered for job kind {job['kind']}")
            else:
                run_id = uid()
                for index, candidate in enumerate(result.get("candidates", []), start=1):
                    candidate["id"] = f"{run_id}-{index}"
                payload = canonical(job["payload"])
                db.execute(
                    "INSERT INTO analysis_runs VALUES (?,?,?,?,?,?,?,?,?)",
                    (run_id, job["project_id"], job["kind"], job["id"], stamp,
                     payload, sha256(payload), canonical(result), __version__),
                )
        final_pct = 100 if state == "succeeded" else int(current["progress_percent"] or 0)
        final_stage = "completed" if state == "succeeded" else state
        db.execute("UPDATE job_attempts SET finished_at=?,outcome=? WHERE claim=?",
                   (stamp, state, job["claim"]))
        db.execute(
            "UPDATE jobs SET state=?,updated_at=?,run_id=?,report_id=?,error_json=?,progress_percent=?,stage=? WHERE id=?",
            (state, stamp, run_id, report_id, canonical(error) if error else None, final_pct, final_stage, job["id"]),
        )


class Worker:
    def __init__(self, store):
        self.store = store
        self.stopping = threading.Event()
        self._wakeup = threading.Event()
        self.thread = threading.Thread(target=self.loop, name="openmollab-queue", daemon=True)

    def start(self):
        recover(self.store)
        _register_wakeup(self.store.root, self._wakeup)
        self.thread.start()

    def close(self):
        self.stopping.set()
        self._wakeup.set()
        self.thread.join(timeout=12)
        _unregister_wakeup(self.store.root, self._wakeup)
        if self.thread.is_alive():
            raise RuntimeError("The analysis worker did not stop")

    def loop(self):
        while not self.stopping.is_set():
            self._wakeup.clear()
            try:
                job = claim(self.store)
                if job is not None:
                    self.process(job)
                    continue
            except sqlite3.Error:
                log.error("Queue database operation failed")
            if self.stopping.is_set():
                break
            self._wakeup.wait(0.1)

    def process(self, job):
        def monitor():
            if self.stopping.is_set():
                raise ApiError(503, "SERVICE_INTERRUPTED", "The service stopped")
            with self.store.tx() as db:
                if require_job(db, job["id"])["state"] == "cancelling":
                    raise ApiError(409, "CANCELLED", "Cancellation requested")

        try:
            flags = ["-I", "-B"] if sys.flags.isolated else ["-B"]
            raw = execute(
                [sys.executable, *flags, "-m", "openmollab.worker", str(self.store.root)],
                canonical({"kind": job["kind"], "payload": job["payload"], "job_id": job["id"]}),
                timeout=120, limit=WORKER_OUTPUT_LIMIT, monitor=monitor, group=True, combine=False,
            )
            answer = json.loads(raw)
            finalize(self.store, job, result=answer.get("result"), error=answer.get("error"))
        except ApiError as exc:
            finalize(self.store, job, error={"code": exc.code, "message": exc.message, "details": exc.details})
        except Exception:  # noqa: BLE001
            log.error("Job processing failed for %s", job["id"])
            finalize(self.store, job, error={"code": "WORKER_FAILED", "message": "Worker result could not be published"})
