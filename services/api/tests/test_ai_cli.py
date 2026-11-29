import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CLI = ROOT / "tools" / "openmollab-ai"


def run(*args):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", timeout=12, cwd=ROOT, check=False,
                          env={**os.environ,"PYTHONPATH":str(ROOT / "services/api")})


@pytest.mark.contract
def test_qpcr_read_review_compare_and_missing(tmp_path):
    files = []
    for name in "ab":
        res = run("analyze", "qpcr", ROOT / f"examples/qpcr-batch-{name}.json", "--record-id", name)
        assert res.returncode == 0, res.stderr
        p = tmp_path / (name + ".json")
        p.write_text(res.stdout)
        files.append(p)
    combined = run("combine", *files)
    assert combined.returncode == 0, combined.stderr
    packet = tmp_path / "measurements.json"
    packet.write_text(combined.stdout)
    listed = json.loads(run("list", tmp_path).stdout)
    assert listed["items"] == [{"record_id": x, "kind": "qpcr"} for x in "ab"]
    r = json.loads(run("compare", tmp_path, "a", "b").stdout)
    assert r["settings_match"] and r["experimental_verdict"] is None
    assert next(row for row in r["comparisons"] if row["sample_id"] == "synthetic")["metrics"]["delta_delta_cq"]["right_minus_left"] == -1
    root = json.loads(combined.stdout)
    root["records"][1]["data"]["settings"]["assume_equal_doubling"] = False
    packet.write_text(json.dumps(root))
    r = json.loads(run("compare", tmp_path, "a", "b").stdout)
    assert not r["settings_match"]
    assert next(row for row in r["comparisons"] if row["sample_id"] == "synthetic")["metrics"]["delta_delta_cq"]["right_minus_left"] is None
    assert run("read", packet, "missing").returncode == 2


@pytest.mark.contract
def test_project_draft_and_invalid_input(tmp_path):
    p = tmp_path / "context.json"
    p.write_text(json.dumps({"schema":"openmollab.project-context/v1", "project_id":"fixture", "revision":3}))
    valid = run("draft-project", p, "--name", "Trial")
    assert valid.returncode == 0
    payload = json.loads(valid.stdout)
    assert payload["expected_revision"] == 3 and payload["updates"] == {"name":"Trial"}
    assert run("draft-project", p, "--name", " ").returncode == 2
    assert run("analyze", "sanger", p).returncode == 2
    assert p.exists()


@pytest.mark.real_engine
def test_reviewed_design_uses_only_fixed_yeast_example(tmp_path):
    result = run("design-reviewed")
    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert doc["preset"] == "yeast-act1-standard-v1"
    assert doc["reference_accession"] == "NM_001179927.1"
    assert 1 <= len(doc["candidates"]) <= 3
    assert "raw_input" not in doc and "raw_output" not in doc
    assert run("design-reviewed", "--sequence", "ACGT").returncode == 2


@pytest.mark.contract
def test_standard_curve_and_discovery(tmp_path):
    p = tmp_path / "standard.json"
    p.write_text(json.dumps({"levels":[{"quantity":x,"cq":[y,y+0.2]} for x,y in [(1,30),(10,26.7),(100,23.4)]]}))
    result = run("standard-curve", p)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["analysis"]["r_squared"] > 0.999 and payload["experimental_verdict"] is None
    catalog = json.loads(run("capabilities").stdout)
    assert {"analyze","compare","design-reviewed","standard-curve"} <= {item["command"] for item in catalog["tools"]}
    assert not catalog["network"] and not catalog["live_project_writes"]


@pytest.mark.contract
def test_batch_partial_success_with_scope_and_targeted_retry(tmp_path):
    from shutil import copyfile

    root = tmp_path / "input"
    root.mkdir()
    copyfile(ROOT / "examples/qpcr-batch-a.json", root / "pass.json")
    (tmp_path / "outside.json").write_text('{"private":"synthetic"}')
    (root / "link.json").symlink_to(tmp_path / "outside.json")
    doc = {"schema":"openmollab.measurement-batch/v1","jobs":[
        {"id":"A","kind":"qpcr","file":"pass.json"},
        {"id":"B","kind":"qpcr","file":"missing.json"},
        {"id":"C","kind":"qpcr","file":"../outside.json"},
        {"id":"D","kind":"qpcr","file":"link.json"},
    ]}
    manifest = tmp_path / "batch.json"
    manifest.write_text(json.dumps(doc))
    res = run("analyze-batch", manifest, "--input-dir", root)
    assert res.returncode == 0, res.stderr
    partial = json.loads(res.stdout)
    assert partial["batch_status"] == "partial"
    assert [r["record_id"] for r in partial["records"]] == ["A"]
    assert [r["status"] for r in partial["outcomes"]] == ["succeeded","failed","blocked","blocked"]
    assert "private" not in res.stdout and "outside.json" not in res.stdout
    copyfile(ROOT / "examples/qpcr-batch-b.json", root / "missing.json")
    retry = run("analyze-batch", manifest, "--input-dir",root,"--only","B")
    assert retry.returncode == 0, retry.stderr
    assert json.loads(retry.stdout)["batch_status"] == "succeeded"
    assert run("analyze-batch",manifest,"--input-dir",root,"--only","not-a-job").returncode == 2
