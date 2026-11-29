import hashlib
import io
import time

import pytest
from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import BeforePosition, CompoundLocation, SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord
from fastapi.testclient import TestClient

from openmollab import engines, jobs, references
from openmollab.app import create_app
from openmollab.backup import transfer
from openmollab.storage import Store

BASE = "/api/v1"
AUTH = {"Authorization": "Bearer test-token"}


def client(root, worker=True):
    return TestClient(create_app(root, "test-token", start_worker=worker), base_url="http://localhost", headers=AUTH)


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def project(c):
    return ok(c.post(BASE + "/projects", json={"name": "Example"}), 201)["id"]


def add(c, pid, **body):
    return c.post(f"{BASE}/projects/{pid}/sequences/import", json=body)


def wait(c, job, expect="succeeded"):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        state = ok(c.get(job["status_url"]))
        if state["state"] in jobs.TERMINAL:
            assert state["state"] == expect, state["error"]
            return state
        time.sleep(.04)
    pytest.fail("Job timed out")


@pytest.mark.contract
def test_boundary_and_versioned_import(tmp_path):
    with client(tmp_path / "workspace", False) as c:
        assert c.get("/health/live", headers={"Authorization": ""}).status_code == 200
        assert c.get(BASE + "/projects", headers={"Authorization": ""}).status_code == 401
        assert c.get(BASE + "/projects", headers={"Origin": "https://example.org"}).status_code == 403
        assert c.get(BASE + "/projects", headers={"Host": "example.org"}).status_code == 403
        assert c.post(BASE + "/projects", headers={"Content-Length": "10000000"}, content=b"x").status_code == 413
        pid = project(c)
        assert add(c, pid, format="fasta", text=">valid\nATGG\n>bad\nATGZ\n").status_code == 422
        assert ok(c.get(f"{BASE}/projects/{pid}/sequences"))["total"] == 0
        imported = ok(c.post(f"{BASE}/projects/{pid}/sequences/import",
                      data={"format": "fasta"}, files={"file": ("panel.fa", b">one\nACGTTNAC\n>two\nGGCC\n")}), 201)
        assert len(imported["records"]) == 2
        first = ok(add(c, pid, format="raw", text="ACGTTNAC", topology="circular"), 201)["records"][0]
        seq = f"{BASE}/sequences/{first['id']}"
        result = ok(c.post(seq + "/inspect", json={"start": 6, "end": 2, "strand": -1}))
        assert result["sequence"] == "GTGT" and result["interval"]["wraps_origin"]
        assert result["segments"] == [{"start": 6, "end": 8}, {"start": 0, "end": 2}]
        assert ok(c.patch(seq, json={"expected_revision": 1, "sequence": "GGGG"}))["revision"] == 2
        assert c.patch(seq, json={"expected_revision": 1, "name": "old"}).status_code == 409
        assert ok(c.post(seq + "/restore", json={"expected_revision": 2, "revision": 1}))["sequence"] == "ACGTTNAC"
        assert c.get(seq + "/export?format=original").content == b"ACGTTNAC"
        assert "/api/v1/primers/design" in ok(c.get("/openapi.json"))["paths"]
    with client(tmp_path / "other", False) as c:
        assert ok(c.get(BASE + "/projects"))["total"] == 0


@pytest.mark.contract
def test_genbank_roundtrip(tmp_path):
    example = SeqRecord(Seq("ACGTTGCAACGT"), id="DEMO.1", name="DEMO", description="synthetic fixture",
                        annotations={"molecule_type": "DNA", "topology": "circular"})
    example.features = [SeqFeature(CompoundLocation([SimpleLocation(8, 12, strand=-1),
                        SimpleLocation(BeforePosition(0), 3, strand=-1)]),
                        type="misc_feature", qualifiers={"note": ["abc", "def"]})]
    with client(tmp_path, False) as c:
        pid = project(c)
        original = ok(add(c, pid, format="genbank", text=example.format("genbank")), 201)["records"][0]
    with client(tmp_path, False) as c:
        output = c.get(f"{BASE}/sequences/{original['id']}/export", params={"format": "genbank"})
        assert output.status_code == 200, output.text
        reread = SeqIO.read(io.StringIO(output.text), "genbank")
        assert reread.seq == example.seq and reread.annotations["topology"] == "circular"
        assert reread.features[0].location == example.features[0].location
        assert reread.features[0].qualifiers == example.features[0].qualifiers
        roundtrip = ok(add(c, pid, format="genbank", text=output.text), 201)["records"][0]
        assert roundtrip["features"] == original["features"]


@pytest.mark.recovery
def test_queue_and_stale_claim(tmp_path):
    store = Store(tmp_path)
    store.initialize()
    first = jobs.submit(store, "test", None, {"x": 1}, "key")
    assert jobs.submit(store, "test", None, {"x": 1}, "key")["job_id"] == first["job_id"]
    with pytest.raises(Exception, match="another request"):
        jobs.submit(store, "test", None, {"x": 2}, "key")
    claimed = jobs.claim(store)
    assert claimed["id"] == first["job_id"]
    second = jobs.submit(store, "test", None, {})
    jobs.recover(store)
    jobs.finalize(store, claimed, result={})
    with store.tx() as db:
        assert jobs.require_job(db, claimed["id"])["state"] == "interrupted"
        assert db.execute("SELECT COUNT(*) FROM analysis_runs").fetchone()[0] == 0
    assert jobs.cancel(store, second["job_id"])["state"] == "cancelled"
    third = jobs.submit(store, "test", None, {})
    claimed = jobs.claim(store)
    assert jobs.cancel(store, third["job_id"])["state"] == "cancelling"
    jobs.finalize(store, claimed, result={})
    with store.tx() as db:
        assert jobs.require_job(db, claimed["id"])["state"] == "cancelled"


@pytest.mark.contract
def test_no_engine_is_distinct(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENMOLLAB_PRIMER3_BIN_DIR", str(tmp_path / "nonexistent"))
    with client(tmp_path / "workspace", False) as c:
        pid = project(c)
        template = engines.templates()[0]
        record = ok(add(c, pid, format="raw", text=template["sequence"]), 201)["records"][0]
        body = {"project_id": pid, "template": {"sequence_id": record["id"], "revision": 1}}
        res = c.post(BASE + "/primers/design", json=body)
        assert res.status_code == 503 and res.json()["error"]["code"] == "PRIMER3_UNAVAILABLE"
        bad = ok(add(c, pid, format="raw", text="ACGTACGT"), 201)["records"][0]
        body["template"]["sequence_id"] = bad["id"]
        res = c.post(BASE + "/primers/design", json=body)
        assert res.status_code == 422 and res.json()["error"]["code"] == "UNSUPPORTED_ANALYSIS_TEMPLATE"


@pytest.mark.real_engine
def test_real_workflow_and_restore(tmp_path):
    assert engines.capabilities()["primer3"]["available"], engines.capabilities()
    assert references.capability()["available"], references.capability()
    src = tmp_path / "source"
    template = engines.templates()[1]
    with client(src) as c:
        pid = project(c)
        record = ok(add(c, pid, format="fasta", text=f">{template['accession']}\n{template['sequence']}\n"), 201)["records"][0]
        body = {"project_id": pid, "template": {"sequence_id": record["id"], "revision": 1},
                "parameters": {"candidate_count": 5}}
        headers = {"Idempotency-Key": "immutable-design"}
        response = c.post(BASE + "/primers/design", headers=headers, json=body)
        design = ok(response, 202)
        assert response.headers["Location"] == design["status_url"]
        assert design["job_id"] == ok(c.post(BASE + "/primers/design", headers=headers, json=body), 202)["job_id"]
        assert c.post(BASE + "/primers/design", headers=headers, json={**body, "parameters": {"candidate_count": 4}}).status_code == 409
        run = wait(c, design)["run_id"]
        engine_request = c.get(f"{BASE}/runs/{run}/artifacts/raw_input")
        engine_output = c.get(f"{BASE}/runs/{run}/artifacts/raw_output")
        assert engine_request.status_code == engine_output.status_code == 200
        assert hashlib.sha256(engine_output.content).hexdigest() == engine_output.headers["X-Content-SHA256"]
        rows = ok(c.get(f"{BASE}/runs/{run}/candidates"))
        assert 1 <= rows["total"] <= 5
        pair = rows["items"][0]
        assert pair["forward"]["sequence"] == template["sequence"][pair["forward"]["start"]:pair["forward"]["end"]]
        assert pair["reverse"]["sequence"] == str(Seq(template["sequence"][pair["reverse"]["start"]:pair["reverse"]["end"]]).reverse_complement())
        key = {"design_run_id": run, "candidate_id": pair["id"]}
        review = {"project_id": pid, **key}
        thermo = wait(c, ok(c.post(BASE + "/primers/analyze", json=review), 202))["run_id"]
        thermo_result = ok(c.get(f"{BASE}/runs/{thermo}"))["result"]
        assert thermo_result["engine"]["name"] == "primer3-py"
        simulation = wait(c, ok(c.post(BASE + "/pcr/simulate", json=review), 202))["run_id"]
        products = ok(c.get(f"{BASE}/runs/{simulation}/products"))["items"]
        assert any(p["length_bp"] == pair["product_length"] for p in products)
        res = c.post(BASE + "/primers/specificity", json={**review, "reference_release_id": "missing"})
        assert res.status_code == 409 and res.json()["error"]["code"] == "REFERENCE_NOT_READY"
        saved = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs", json={**key, "name": '=X<script>'}), 201)
        rid = saved["saved_pair_id"]

        def report(inputs):
            return wait(c, ok(c.post(f"{BASE}/projects/{pid}/reports", json={"saved_pair_id": rid, **inputs}), 202))["report_id"]

        incomplete = report({})
        assert ok(c.get(f"{BASE}/reports/{incomplete}"))["reviews"]["specificity"]["reason"] == "REFERENCE_NOT_READY"
        release = wait(c, ok(c.post(BASE + "/references/import", json={}), 202))["reference_release_id"]
        reference = wait(c, ok(c.post(BASE + "/primers/specificity", json={**review, "reference_release_id": release}), 202))["run_id"]
        results = ok(c.get(f"{BASE}/runs/{reference}/products"))["items"]
        assert any(p["length_bp"] == pair["product_length"] for p in results), results
        release_dir = src / "references" / release
        panel = release_dir / "panel.fa"
        original_panel = panel.read_bytes()
        panel.write_bytes(original_panel + b"\n")
        tampered = wait(c, ok(c.post(BASE + "/primers/specificity",
                                  json={**review, "reference_release_id": release}), 202), "failed")
        assert tampered["error"]["code"] == "REFERENCE_CORRUPT"
        panel.write_bytes(original_panel)
        incorrect = c.post(f"{BASE}/projects/{pid}/reports",
                           json={"saved_pair_id": rid, "thermo_run_id": simulation})
        assert incorrect.status_code == 422 and incorrect.json()["error"]["code"] == "RUN_KIND_MISMATCH"
        ident = report({"thermo_run_id": thermo, "simulation_run_id": simulation, "specificity_run_id": reference})
        artifacts = {}
        for fmt in ("json", "html", "csv", "fasta"):
            res = c.get(f"{BASE}/reports/{ident}", params={"format": fmt})
            assert res.status_code == 200, res.text
            artifacts[fmt] = res.content
        assert b"<script>" not in artifacts["html"]
        assert b"'=X<script>" in artifacts["csv"]
        assert ok(c.patch(f"{BASE}/sequences/{record['id']}", json={"expected_revision": 1, "name": "after"}))["revision"] == 2
        rebuilt = wait(c, ok(c.post(BASE + "/references/reviewed-transcripts-v1/index"), 202))
        assert rebuilt["reference_release_id"] != release
        assert c.get(f"{BASE}/reports/{ident}").content == artifacts["json"]
        history = ok(c.get(f"{BASE}/projects/{pid}/reports"))
        assert {item["report_id"] for item in history["items"]} == {incomplete, ident}
        backup = tmp_path / "backup"
        transfer(src, backup)
    restored = tmp_path / "restored"
    transfer(backup, restored, restoring=True)
    with client(restored) as c:
        assert c.get(f"{BASE}/runs/{run}/artifacts/raw_output").content == engine_output.content
        for fmt, data in artifacts.items():
            res = c.get(f"{BASE}/reports/{ident}", params={"format": fmt})
            assert hashlib.sha256(res.content).digest() == hashlib.sha256(data).digest()
        assert ok(c.get(f"{BASE}/sequences/{record['id']}"))["revision"] == 2
        assert ok(c.get(f"{BASE}/sequences/{record['id']}", params={"revision": 1}))["sequence"] == template["sequence"]
