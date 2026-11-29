import json
import sqlite3
import struct

import pytest

from openmollab import jobs
from openmollab.backup import transfer
from openmollab.storage import Store, sha256
from test_backend import BASE, client, ok, project


def _qpcr_file():
    wells = [
        {"well_id": name, "sample_id": sample, "assay": assay, "kind": "sample", "cq": cq}
        for name, sample, assay, cq in [
            ("A1", "baseline", "reference", 17), ("A2", "baseline", "target", 25),
            ("B1", "measured", "reference", 18), ("B2", "measured", "target", 24),
        ]
    ]
    return json.dumps({"reference_assay": "reference", "calibrator_sample_id": "baseline", "wells": wells},
                      ensure_ascii=False, indent=1).encode() + b"\n"


def _trace():
    # Tiny ABIF containing instrument base calls, qualities, peak positions and four processed dye channels.
    entries = [(b"PBAS", 2, 2, 1, b"ACG"), (b"PCON", 2, 2, 1, bytes((30, 35, 40))),
               (b"PLOC", 2, 4, 2, struct.pack(">3h", 1, 3, 5)), (b"FWO_", 1, 2, 1, b"ACGT")]
    for i in range(4):
        entries.append((b"DATA", i + 9, 4, 2, struct.pack(">7h", *[10 + j + i for j in range(7)])))
    count = len(entries)
    root = b"ABIF" + struct.pack(">H4sI2H3I", 101, b"tdir", 1, 1023, 28, count, 28 * count, 64)
    directory, content = bytearray(), bytearray()
    for tag, number, kind, size, raw in entries:
        directory += struct.pack(">4sI2H2I", tag, number, kind, size, len(raw) // size, len(raw))
        if len(raw) <= 4:
            directory += raw.ljust(4, b"\0")
        else:
            directory += struct.pack(">I", 64 + count * 28 + len(content))
            content.extend(raw)
        directory += b"\0" * 4
    return root.ljust(64, b"\0") + directory + content


def _url(pid):
    return f"{BASE}/projects/{pid}/evidence-runs"


def _add(c, pid, kind, data, **fields):
    suffix = "json" if kind == "qpcr" else "ab1"
    return c.post(_url(pid), data={"kind": kind, "label": "Measured sample", **fields},
                  files={"file": (f"example.{suffix}", data, "application/octet-stream")})


@pytest.mark.contract
def test_qpcr_archive_scoped_and_verified(tmp_path):
    path = tmp_path / "workspace"
    sample = _qpcr_file()
    with client(path, False) as c:
        pid, other = project(c), project(c)
        raw = _add(c, pid, "qpcr", sample, instrument="Instrument 1")
        entry = ok(raw, 201)
        assert entry["id"] and raw.headers["location"] == entry["detail_url"]
        assert entry["input_sha256"] == sha256(sample)
        assert entry["input_size"] == len(sample) and entry["filename"] == "example.json"
        assert entry["provenance"]["instrument"] == "Instrument 1"
        assert entry["provenance"]["input_sha256"] == entry["input_sha256"]
        detail = ok(c.get(entry["detail_url"]))
        analysis = detail["result"]["analysis"]
        assert analysis["groups"] and detail["result"]["kind"] == "qpcr"
        for kind in ("input", "result"):
            download = c.get(entry["artifacts"][kind])
            assert download.status_code == 200
            assert sha256(download.content) == entry[f"{kind}_sha256"] == download.headers["x-content-sha256"]
            assert download.headers["content-disposition"].startswith("attachment;")
        assert c.get(entry["artifacts"]["input"]).content == sample
        assert c.get(entry["artifacts"]["result"]).json() == detail["result"]
        assert ok(c.get(_url(pid), params={"kind": "qpcr", "offset": 1, "limit": 1}))["items"] == []
        assert ok(c.get(_url(pid), params={"kind": "sanger"}))["total"] == 0
        assert ok(c.get(_url(other)))["total"] == 0
        assert c.get(_url(other) + "/" + entry["id"]).status_code == 404
        assert c.get(_url(other) + "/" + entry["id"] + "/artifacts/result").status_code == 404
        assert c.patch(entry["detail_url"], json={"label": "changed"}).status_code == 405
        assert c.delete(entry["detail_url"]).status_code == 405
        with pytest.raises(sqlite3.IntegrityError), Store(path).tx(write=True) as db:
            db.execute("UPDATE evidence_runs SET label='changed' WHERE id=?", (entry["id"],))
    with client(path, False) as c:
        assert ok(c.get(entry["detail_url"])) == detail


@pytest.mark.contract
def test_sanger_archive_and_failed_parse_are_atomic(tmp_path):
    with client(tmp_path, False) as c:
        pid = project(c)
        entry = ok(_add(c, pid, "sanger", _trace()), 201)
        analysis = ok(c.get(entry["detail_url"]))["result"]["analysis"]
        assert analysis["base_calls"] == "ACG"
        assert analysis["phred"] == [30, 35, 40] and analysis["peak_locations"] == [1, 3, 5]
        assert sorted(analysis["channels"]) == list("ACGT")
        assert entry["provenance"]["parser_version"] == str(analysis["parser_version"])
        for kind, data in (("sanger", b"ABIF"), ("qpcr", b"{}"), ("qpcr", b""), ("qpcr", b"{")):
            assert _add(c, pid, kind, data).status_code == 422
        assert _add(c, pid, "qpcr", b"x" * (1024 * 1024 + 1)).status_code == 413
        assert ok(c.get(_url(pid)))["total"] == 1


@pytest.mark.contract
def test_ordinary_pair_association_is_project_scoped(tmp_path):
    with client(tmp_path, False) as c:
        pid, other = project(c), project(c)
        store = Store(tmp_path)
        # A pre-existing software fixture for a saved candidate; no external engine is needed to attach measurements.
        envelope = jobs.submit(store, "primer_design", pid, {"template": {"revision": 1}})
        job = jobs.claim(store)
        assert job["id"] == envelope["job_id"]
        jobs.finalize(store, job, result={"candidates": [{"forward": {"sequence": "AC"}, "reverse": {"sequence": "TG"}}]})
        run_id = ok(c.get(envelope["status_url"]))["run_id"]
        candidate = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]
        pair = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs",
                         json={"design_run_id": run_id, "candidate_id": candidate["id"]}), 201)["saved_pair_id"]
        raw = _qpcr_file()
        assert _add(c, other, "qpcr", raw, saved_pair_id=pair).status_code == 404
        entry = ok(_add(c, pid, "qpcr", raw, saved_pair_id=pair), 201)
        assert entry["saved_pair_id"] == pair
        assert ok(c.get(_url(pid), params={"saved_pair_id": pair}))["items"][0]["id"] == entry["id"]
        assert c.get(_url(other), params={"saved_pair_id": pair}).status_code == 404


@pytest.mark.recovery
def test_evidence_blobs_survive_backup_and_detect_corruption(tmp_path):
    path, copy, restored = (tmp_path / name for name in ("source", "backup", "restored"))
    raw = _qpcr_file()
    with client(path, False) as c:
        pid = project(c)
        entry = ok(_add(c, pid, "qpcr", raw), 201)
        expected_result = c.get(entry["artifacts"]["result"]).content
    transfer(path, copy)
    transfer(copy, restored, restoring=True)
    with client(restored, False) as c:
        assert c.get(entry["artifacts"]["result"]).content == expected_result
        assert c.get(entry["artifacts"]["input"]).content == raw
        Store(restored).blob_path(entry["result_sha256"]).write_bytes(b"broken")
        bad = c.get(entry["detail_url"])
        assert bad.status_code == 409 and bad.json()["error"]["code"] == "BLOB_CORRUPT"
