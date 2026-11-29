import os
import sqlite3
import sys
import time

import pytest

from openmollab import engines, jobs
from openmollab.backup import transfer
from openmollab.processes import execute
from openmollab.storage import ApiError, Store
from test_backend import BASE, client, ok, project


@pytest.mark.contract
def test_ui_assets_are_packaged(tmp_path):
    with client(tmp_path, False) as c:
        res = c.get("/ui", headers={"Authorization": ""})
        assert res.status_code == 200 and "script-src 'self'" in res.headers["content-security-policy"]
        assert "会话令牌" in res.text and "test-token" not in res.text
        assert c.get("/ui/style.css").status_code == 200
        assert c.get("/ui/main.js").status_code == 200
        p = project(c)
        assert ok(c.get(f"{BASE}/projects/{p}/reports"))["items"] == []


@pytest.mark.contract
def test_explicit_bounds_and_engine_parser():
    with pytest.raises(ValueError):
        engines.DesignParams.model_validate({"tm_celsius": {"min": 70, "opt": 60, "max": 80}})
    with pytest.raises(RuntimeError, match="Incomplete"):
        engines._parse_boulder("PRIMER_PAIR_NUM_RETURNED=0\n")
    with pytest.raises(RuntimeError, match="Malformed"):
        engines._parse_boulder("PRIMER_WARNING=one\nPRIMER_WARNING=two\n=\n")
    with pytest.raises(RuntimeError, match="rejected"):
        engines._parse_boulder("PRIMER_ERROR=bad input\n=\n")


@pytest.mark.recovery
def test_process_timeout_and_output_limits():
    start = time.monotonic()
    with pytest.raises(ApiError) as caught:
        execute([sys.executable, "-c", "import time; time.sleep(15)"], timeout=.35, group=True)
    assert caught.value.code == "TIMEOUT" and time.monotonic() - start < 10
    with pytest.raises(ApiError) as caught:
        execute([sys.executable, "-c", "print('x' * 150000)"], limit=500, timeout=5, group=True)
    assert caught.value.code == "OUTPUT_LIMIT"


@pytest.mark.recovery
@pytest.mark.skipif(os.name != "posix", reason="POSIX process group test; Windows tree test is separate")
def test_timeout_kills_grandchild_before_it_can_write(tmp_path):
    marker = tmp_path / "escaped"
    script = "import time,pathlib,sys; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('escaped')"
    launcher = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(30)"
    with pytest.raises(ApiError, match="deadline"):
        execute([sys.executable, "-c", launcher, script, str(marker)], timeout=.4, group=True)
    time.sleep(1.2)
    assert not marker.exists()


@pytest.mark.recovery
def test_bad_database_version_preserved(tmp_path):
    store = Store(tmp_path)
    conn = sqlite3.connect(store.database)
    conn.execute("PRAGMA user_version=99")
    conn.close()
    with pytest.raises(RuntimeError, match="Unsupported"):
        store.initialize()
    conn = sqlite3.connect(store.database)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 99
    conn.close()


@pytest.mark.recovery
def test_tampered_backup_is_refused(tmp_path):
    src, archive, dest = [tmp_path / item for item in ("source", "backup", "destination")]
    with client(src, False) as c:
        p = project(c)
        data = ok(c.post(f"{BASE}/projects/{p}/sequences/import", json={"format": "raw", "text": "ACNG"}), 201)
    transfer(src, archive)
    (archive / "blobs" / data["original_sha256"]).write_bytes(b"wrong")
    with pytest.raises(ValueError, match="Checksum"):
        transfer(archive, dest, restoring=True)
    assert not dest.exists()


@pytest.mark.contract
def test_queue_capacity_has_explicit_retry_code(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_PENDING", 2)
    store = Store(tmp_path)
    store.initialize()
    a = jobs.submit(store, "dummy", None, {}, "a")
    jobs.submit(store, "dummy", None, {}, "b")
    assert jobs.submit(store, "dummy", None, {}, "a")["job_id"] == a["job_id"]
    with pytest.raises(ApiError) as error:
        jobs.submit(store, "dummy", None, {}, "c")
    assert (error.value.status, error.value.code) == (429, "QUEUE_FULL")
    jobs.cancel(store, a["job_id"])
    assert jobs.submit(store, "dummy", None, {}, "c")["state"] == "queued"
