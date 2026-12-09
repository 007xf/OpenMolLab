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


@pytest.mark.contract
def test_macos_packet_catalog_round_trip_and_explicit_unsupported_operations(tmp_path):
    from re import findall

    # Take the published Swift raw values, not a hand-copied fixture list.
    source = (ROOT / "apps/macos/Measurements.swift").read_text()
    declarations = source.split("enum Measurement:", 1)[1].split("    var id:", 1)[0]
    kinds = []
    for line in declarations.splitlines():
        if line.strip().startswith("case "):
            parts = line.strip()[5:].split(", ")
            kinds.extend(findall(r'"([^"]+)"', token)[0] if '"' in token else token for token in parts)
    assert len(kinds) == len(set(kinds)) >= 16
    records = [{"record_id": str(i), "kind": k, "data": {"test_value": i}} for i, k in enumerate(kinds)]
    packet = tmp_path / "measurements.json"
    packet.write_text(json.dumps({"schema": "openmollab.ai-measurements/v1", "records": records}))
    available = {r["command"]: r for r in json.loads(run("capabilities").stdout)["tools"]}
    for op in ("combine", "list", "read"):
        assert set(available[op]["types"]) == set(kinds)
    for op in ("review", "compare"):
        assert set(available[op]["types"]) == {"qpcr", "sanger", "melt"}
    assert json.loads(run("list", packet).stdout)["items"] == [{k: r[k] for k in ("record_id", "kind")} for r in records]
    assert json.loads(run("combine", packet).stdout)["records"] == records
    for rec in records:
        assert json.loads(run("read", packet, rec["record_id"]).stdout) == rec
    for op in ("review", "compare"):
        rid = str(kinds.index("elisa"))
        resp = run(op, packet, *([rid] if op == "review" else [rid, rid]))
        assert resp.returncode == 2 and not resp.stdout
        err = json.loads(resp.stderr)
        assert (err["code"], err["operation"], err["kind"]) == ("UNSUPPORTED_MEASUREMENT_OPERATION", op, "elisa")


@pytest.mark.contract
@pytest.mark.parametrize("versions,methods,has_delta", [
    (("v1", "v1"), ("m", "m"), True),
    ((None, None), ("m", "m"), False),
    (("v1", None), ("m", "m"), False),
    (("v1", "v1"), (None, None), False),
    (("v1", "v1"), ("m", "other"), False),
])
def test_relative_packet_differences_require_explicit_provenance(tmp_path, versions, methods, has_delta):
    records = []
    for i in range(2):
        row = {"sample_id": "s", "target_assay": "t", "delta_delta_cq": i, "fold_change": i + 1}
        if methods[i] is not None:
            row["method"] = methods[i]
        data = {"settings": {"calibrator_sample_id": "c"}, "comparisons": [row]}
        if versions[i] is not None:
            data["analysis_version"] = versions[i]
        records.append({"record_id": str(i), "kind": "qpcr", "data": data})
    packet = tmp_path / "m.json"
    packet.write_text(json.dumps({"schema": "openmollab.ai-measurements/v1", "records": records}))
    r = json.loads(run("compare", packet, "0", "1").stdout)
    comp = r["comparisons"][0]
    assert (comp["metrics"]["delta_delta_cq"]["right_minus_left"] is not None) == has_delta
    assert bool(comp["incompatibility_reasons"]) == (not has_delta)
    assert bool(r["settings_match"]) == (versions == ("v1", "v1"))


@pytest.mark.contract
def test_combine_stops_before_opening_inputs_known_to_exceed_record_limit(tmp_path):
    # No file exists; a file-open error would show the preflight did not happen.
    result = run("combine", *[tmp_path / f"{n}.json" for n in range(21)])
    assert result.returncode == 2 and "at most 20" in json.loads(result.stderr)["error"]
