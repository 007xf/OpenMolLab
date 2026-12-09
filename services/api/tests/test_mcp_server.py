"""Tests for the zero-dependency local OpenMolLab MCP JSON-RPC 2.0 stdio server."""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from Bio.Seq import Seq

from openmollab import references
from openmollab.mcp_server import MCPServer
from openmollab.storage import Store
from test_free_design import BACKBONE_PART, GFP_CDS, PROMOTER_PART
from test_sanger import abi_bytes

ROOT = Path(__file__).resolve().parents[3]
SRC = Path(__file__).resolve().parents[1]


def _rpc(server: MCPServer, method: str, params: dict | None = None, req_id: int | None = 1) -> dict | None:
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if req_id is not None:
        msg["id"] = req_id
    return server.handle_message(msg)


def _call_ok(server: MCPServer, name: str, arguments: dict) -> dict:
    resp = _rpc(server, "tools/call", {"name": name, "arguments": arguments})
    assert resp is not None and "result" in resp, resp
    assert resp["result"]["isError"] is False, resp["result"]["content"][0]["text"]
    parsed = json.loads(resp["result"]["content"][0]["text"])
    assert parsed == resp["result"]["structuredContent"]
    return parsed


def test_measurement_workflow_declares_and_enforces_archive_flags(tmp_path):
    server = MCPServer(tmp_path / "workspace")
    name = "run_measurement_workflow"
    tools = _rpc(server, "tools/list")["result"]["tools"]
    flags = next(tool["inputSchema"]["properties"] for tool in tools if tool["name"] == name)
    for flag in ("require_quantification", "new_batch"):
        assert flags[flag]["type"] == "boolean" and flags[flag]["default"] is False

    source = tmp_path / "plate.json"
    plate = json.loads((ROOT / "examples" / "qpcr-batch-a.json").read_text())
    plate["wells"] = [well for well in plate["wells"] if well["sample_id"] == plate["calibrator_sample_id"]]
    source.write_text(json.dumps(plate))
    args = {"source_path": str(source), "out_dir": str(tmp_path / "rejected"), "project_name": "Synthetic"}
    for invalid_flag, message in [({"require_quantification": True}, "QUANTIFICATION_NOT_APPLICABLE"),
                                  ({"new_batch": "false"}, "new_batch must be a JSON boolean")]:
        result = _rpc(server, "tools/call", {"name": name, "arguments": {**args, **invalid_flag}})["result"]
        assert result["isError"] and message in result["content"][0]["text"]
    assert not (tmp_path / "rejected").exists()
    assert _call_ok(server, "list_projects", {})["total"] == 0

    first = _call_ok(server, name, {**args, "out_dir": str(tmp_path / "first")})
    same_project = {"source_path": str(source), "project_id": first["project_id"]}
    retry = _call_ok(server, name, {**same_project, "out_dir": str(tmp_path / "retry")})
    independent = _call_ok(server, name, {**same_project, "out_dir": str(tmp_path / "independent"), "new_batch": True})
    assert first["created_count"] == 1 and retry["reused_count"] == 1
    assert independent["created_count"] == 1 and independent["reused_count"] == 0


@pytest.mark.real_engine
def test_mcp_protocol_and_all_core_tools(tmp_path):
    assert references.capability()["available"]
    ws = tmp_path / "workspace"
    server = MCPServer(ws)

    # 1. Protocol handshake & discovery
    init = _rpc(server, "initialize", {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest", "version": "1.0"}})
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert init["result"]["serverInfo"]["name"] == "openmollab"
    assert "tools" in init["result"]["capabilities"]
    assert "resources" in init["result"]["capabilities"]
    assert "prompts" in init["result"]["capabilities"]
    assert _rpc(server, "notifications/initialized", req_id=None) is None
    assert server.initialized is True
    assert _rpc(server, "ping")["result"] == {}
    listed_resources = _rpc(server, "resources/list")["result"]["resources"]
    assert any(r["uri"] == "openmollab://projects" for r in listed_resources)
    listed_prompts = _rpc(server, "prompts/list")["result"]["prompts"]
    assert len(listed_prompts) >= 4

    listed = _rpc(server, "tools/list")["result"]["tools"]
    names = {t["name"] for t in listed}
    expected_core = {
        "list_projects", "create_project", "list_sequences", "get_sequence", "import_sequence",
        "design_primers", "analyze_thermo", "simulate_pcr", "find_orfs", "analyze_restriction",
        "multiplex_check", "design_gibson", "design_golden_gate", "design_mutagenesis",
        "codon_optimize", "compose_construct", "index_reference", "check_specificity",
        "analyze_qpcr", "analyze_sanger", "run_measurement_workflow",
    }
    assert expected_core <= names
    for tool in listed:
        assert tool["inputSchema"]["type"] == "object"

    # 2. Project & sequence lifecycle in shared SQLite workspace
    assert _call_ok(server, "list_projects", {})["total"] == 0
    proj = _call_ok(server, "create_project", {"name": "MCP Project", "description": "Shared workspace test"})
    pid = proj["id"]
    assert _call_ok(server, "list_projects", {})["total"] == 1

    imp = _call_ok(server, "import_sequence", {
        "project_id": pid, "format": "raw", "text": GFP_CDS, "name": "GFP_Template", "topology": "circular",
    })
    sid = imp["records"][0]["id"]
    assert _call_ok(server, "list_sequences", {"project_id": pid})["total"] == 1
    got = _call_ok(server, "get_sequence", {"sequence_id": sid, "project_id": pid})
    assert got["sequence"] == GFP_CDS and got["topology"] == "circular"

    # 3. Free Primer3 design + save directly into shared project
    designed = _call_ok(server, "design_primers", {
        "project_id": pid,
        "sequence_id": sid,
        "parameters": {"profile": "short-qpcr-v1", "candidate_count": 2},
        "save_to_project_id": pid,
        "save_pair_name": "GFP-MCP-1",
    })
    assert designed["candidates"] and designed["evidence"]["validation"] == "untested"
    assert designed["saved_pair_id"] and designed["saved_design_run_id"]
    with Store(ws).tx() as db:
        row = db.execute("SELECT name FROM saved_pairs WHERE id=?", (designed["saved_pair_id"],)).fetchone()
        assert row["name"] == "GFP-MCP-1"

    fwd = designed["candidates"][0]["forward"]["sequence"]
    rev = designed["candidates"][0]["reverse"]["sequence"]

    # 4. Thermo, PCR, ORFs, Restriction, Multiplex
    th = _call_ok(server, "analyze_thermo", {"forward": fwd, "reverse": rev})
    assert th["oligos"]["forward"]["tm_c"] > 45 and th["evidence"]["validation"] == "untested"

    pcr = _call_ok(server, "simulate_pcr", {
        "project_id": pid, "sequence_id": sid, "forward": fwd, "reverse": rev,
    })
    assert any(p["length_bp"] == designed["candidates"][0]["product_length"] for p in pcr["products"])

    orfs = _call_ok(server, "find_orfs", {"project_id": pid, "sequence_id": sid, "min_aa": 100})
    assert orfs["total_orfs"] == 1 and orfs["validation"] == "untested"

    rest = _call_ok(server, "analyze_restriction", {
        "project_id": pid, "sequence_id": sid, "unique_only": True, "digest_enzymes": ["NheI", "NcoI"],
    })
    assert rest["digest"]["fragment_count"] == 2 and rest["validation"] == "untested"

    fwd2 = GFP_CDS[300:320]
    rev2 = str(Seq(GFP_CDS[470:490]).reverse_complement())
    mpx = _call_ok(server, "multiplex_check", {
        "pairs": [{"name": "P1", "forward": fwd, "reverse": rev}, {"name": "P2", "forward": fwd2, "reverse": rev2}],
    })
    assert mpx["interaction_count"] == 4 and mpx["validation"] == "untested"

    # 5. Cloning & engineering: Gibson, Golden Gate, Mutagenesis, Codon Optimize, Compose
    gib = _call_ok(server, "design_gibson", {
        "parts": [
            {"name": "Backbone", "sequence": BACKBONE_PART},
            {"name": "Promoter", "sequence": PROMOTER_PART},
            {"name": "GFP", "sequence": GFP_CDS},
        ],
        "circular": True,
        "save_to_project_id": pid,
        "construct_name": "pMCP_Gibson",
    })
    assert gib["construct_length_bp"] == len(BACKBONE_PART) + len(PROMOTER_PART) + len(GFP_CDS)
    assert gib["saved_sequence"]["id"]

    gg = _call_ok(server, "design_golden_gate", {
        "enzyme": "BsaI",
        "parts": [{"name": "Backbone", "sequence": BACKBONE_PART}, {"name": "GFP", "sequence": GFP_CDS}],
        "circular": True,
        "mode": "scarred",
    })
    assert len(gg["overhangs"]) == 2 and gg["validation"] == "untested"

    mut = _call_ok(server, "design_mutagenesis", {
        "sequence": GFP_CDS, "start": 30, "end": 33, "replacement": "GCG", "cds_start": 0, "cds_end": len(GFP_CDS),
    })
    assert mut["protein_effect"]["consequence"] in {"missense", "silent"}

    opt = _call_ok(server, "codon_optimize", {
        "protein_sequence": "MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKF",
        "host": "ecoli",
        "avoid_enzymes": ["BsaI", "EcoRI"],
        "include_stop": True,
    })
    assert opt["translation_verified"] is True and opt["validation"] == "untested"

    comp = _call_ok(server, "compose_construct", {
        "name": "pComposed",
        "topology": "linear",
        "segments": [{"label": "Prom", "sequence": PROMOTER_PART}, {"label": "GFP", "sequence": GFP_CDS}],
    })
    assert comp["length_bp"] == len(PROMOTER_PART) + len(GFP_CDS)

    # 6. BLAST+ reference indexing & specificity
    idx = _call_ok(server, "index_reference", {
        "dataset_id": "mcp-proj-db", "name": "MCP Project DB", "project_id": pid,
    })
    rel_id = idx["release_id"]
    spec = _call_ok(server, "check_specificity", {
        "reference_release_id": rel_id, "forward": fwd, "reverse": rev, "project_id": pid,
    })
    assert spec["products"] and spec["evidence"]["validation"] == "untested" and spec["saved_run_id"]

    # 7. Measured QC: qPCR, Sanger + alignment, and headless workflow
    qpcr_path = ROOT / "examples" / "qpcr-batch-a.json"
    qpcr_res = _call_ok(server, "analyze_qpcr", {"file_path": str(qpcr_path)})
    assert qpcr_res["groups"] and qpcr_res["source_sha256"]

    raw_ab1 = abi_bytes()
    sanger_ref = _call_ok(server, "import_sequence", {
        "project_id": pid, "format": "raw", "text": "TTTTACGTAAAA", "name": "SangerRef",
    })["records"][0]["id"]
    sanger_res = _call_ok(server, "analyze_sanger", {
        "base64_ab1": base64.b64encode(raw_ab1).decode("ascii"),
        "project_id": pid,
        "sequence_id": sanger_ref,
    })
    assert sanger_res["base_calls"] == "ACGTA"
    assert sanger_res["alignment"]["status"] == "aligned"

    wf_out = tmp_path / "wf-result"
    wf = _call_ok(server, "run_measurement_workflow", {
        "source_path": str(qpcr_path),
        "out_dir": str(wf_out),
        "project_id": pid,
    })
    assert wf["status"] == "completed" and (wf_out / "REPORT.md").is_file()

    # 8. Error handling
    bad_method = _rpc(server, "unknown/method")
    assert bad_method["error"]["code"] == -32601
    bad_tool = _rpc(server, "tools/call", {"name": "no_such_tool", "arguments": {}})
    assert bad_tool["result"]["isError"] is True
    bad_args = _rpc(server, "tools/call", {"name": "analyze_thermo", "arguments": {"forward": "AC"}})
    assert bad_args["result"]["isError"] is True


@pytest.mark.contract
def test_mcp_stdio_subprocess_roundtrip(tmp_path):
    """Exercise actual JSON-RPC 2.0 over stdin/stdout via `python -m openmollab.cli mcp`."""
    ws = tmp_path / "stdio-ws"
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "create_project", "arguments": {"name": "Stdio Subprocess Project"},
        }},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "list_projects", "arguments": {},
        }},
    ]
    stdin_payload = "".join(json.dumps(r) + "\n" for r in requests)
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "openmollab.cli", "mcp", "--data-dir", str(ws)],
        input=stdin_payload,
        capture_output=True,
        text=True,
        cwd=SRC,
        env=env,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [m["id"] for m in lines] == [1, 2, 3, 4]
    assert lines[0]["result"]["serverInfo"]["name"] == "openmollab"
    assert len(lines[1]["result"]["tools"]) >= 21
    created = json.loads(lines[2]["result"]["content"][0]["text"])
    listed = json.loads(lines[3]["result"]["content"][0]["text"])
    assert listed["total"] == 1 and listed["items"][0]["id"] == created["id"]


@pytest.mark.contract
def test_mcp_boolean_contract_preserves_todo_and_provenance(tmp_path):
    from openmollab import experiment_plans

    server = MCPServer(tmp_path / "ws")
    pid = _call_ok(server, "create_project", {"name": "synthetic"})["id"]
    plan = experiment_plans.create_plan(server.store, pid, experiment_plans.PlanCreateInput.model_validate({
        "title": "Data review", "todo_list": [{"id": "t", "title": "Check numbers", "done": True,
                                               "linked_evidence_run_id": "fixture-link"}],
    }))
    args = {"project_id": pid, "plan_id": plan["plan_id"], "todo_id": plan["todo_list"][0]["id"], "action": "toggle"}
    original = experiment_plans.get_plan(server.store, pid, plan["plan_id"])
    assert original["todo_list"][0]["linked_evidence_run_id"] == "fixture-link"
    for invalid in ({"done": "false"}, {"clear_evidence_link": "false"}, {"done": 0}, {"misspelt": True}):
        result = _rpc(server, "tools/call", {"name": "update_plan_todo", "arguments": {**args, **invalid}})["result"]
        assert result["isError"] and "INVALID_ARGUMENTS" in result["content"][0]["text"]
        assert experiment_plans.get_plan(server.store, pid, plan["plan_id"]) == original
    invalid = _rpc(server, "tools/call", {"name": "update_plan_todo", "arguments": {"plan_id": "x"}})["result"]
    assert invalid["isError"]
    updated = _call_ok(server, "update_plan_todo", {**args, "done": False, "clear_evidence_link": False})["todo_list"][0]
    assert updated["done"] is False and updated["linked_evidence_run_id"] == "fixture-link"
    assert _rpc(server, "ping")["result"] == {}


@pytest.mark.contract
def test_stored_annotation_preview_honors_project_and_revision(tmp_path, monkeypatch):
    from openmollab import annotations, sequences

    server = MCPServer(tmp_path / "ws")
    pid = _call_ok(server, "create_project", {"name": "synthetic"})["id"]
    foreign = _call_ok(server, "create_project", {"name": "other"})["id"]
    sid = _call_ok(server, "import_sequence", {"project_id": pid, "format": "raw", "text": "ACGTACGT"})["records"][0]["id"]
    with server.store.tx(write=True) as db:
        latest = sequences.get_revision(db, sid)
        sequences.add_revision(db, sid, 2, {**latest, "topology": "circular"})
    monkeypatch.setattr(annotations, "auto_annotate_sequence", lambda s, **kw: {"matches": [], "input_topology": kw["topology"]})
    ref = {"project_id": pid, "sequence_id": sid}
    for rev, topology in ((1, "linear"), (2, "circular")):
        out = _call_ok(server, "auto_annotate_plasmid", {**ref, "revision": rev})
        assert out["revision"] == rev and out["input_topology"] == topology
    for wrong, code in (({"project_id": foreign}, "SEQUENCE_NOT_FOUND"),
                        ({"revision": 1, "apply": True, "expected_revision": 1}, "REVISION_CONFLICT"),
                        ({"revision": 1, "apply": True, "expected_revision": 2}, "REVISION_CONFLICT")):
        error = _rpc(server, "tools/call", {"name": "auto_annotate_plasmid", "arguments": {**ref, **wrong}})["result"]
        assert error["isError"] and code in error["content"][0]["text"]
    assert _call_ok(server, "get_sequence", ref)["revision"] == 2


@pytest.mark.contract
def test_private_export_is_atomic_no_replace_and_no_partial_files(tmp_path, monkeypatch):
    import stat
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from openmollab.mcp_registry import publish_new_bytes
    from openmollab.storage import ApiError

    target = tmp_path / "out"
    barrier = Barrier(2)

    def publish(data):
        barrier.wait(timeout=5)
        try:
            publish_new_bytes(target, data)
            return "ok", data
        except ApiError as exc:
            return exc.code, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outputs = list(pool.map(publish, (b"one", b"two")))
    assert sorted(code for code, _ in outputs) == ["OUTPUT_EXISTS", "ok"]
    assert target.read_bytes() == next(data for code, data in outputs if code == "ok")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with monkeypatch.context() as patch:
        def fail_sync(_):
            raise OSError("simulated unfinished write")
        patch.setattr(os, "fsync", fail_sync)
        with pytest.raises(OSError):
            publish_new_bytes(tmp_path / "unfinished", b"partial")
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.contract
def test_resource_cursors_report_full_totals_and_page_across_ties(tmp_path):
    server = MCPServer(tmp_path / "ws")
    store = server.init_store()
    with store.tx(write=True) as db:
        db.executemany("INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
                       [(f"p{i:03d}", "fixture", "", "equal") for i in range(205)])
        db.executemany("INSERT INTO experiment_plans(id,project_id,title,plan_json,plan_sha256,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                       [(f"t{i:03d}", "p000", "fixture", "{}", "a" * 64, "equal", "equal") for i in range(202)])

    def read(uri):
        resp = _rpc(server, "resources/read", {"uri": uri})
        return json.loads(resp["result"]["contents"][0]["text"])

    for uri, field, key, total in (("openmollab://projects", "projects", "id", 205),
                                  ("openmollab://projects/p000/plans", "plans", "plan_id", 202)):
        first = read(uri)
        assert first["total"] == total and first["returned"] == len(first[field]) == 200
        second = read(first["next_uri"])
        assert second["total"] == total and second["returned"] == total - 200 and second["next_uri"] is None
        assert len({r[key] for r in first[field] + second[field]}) == total
    page = _rpc(server, "resources/list")["result"]
    uris = [r["uri"] for r in page["resources"]]
    while "nextCursor" in page:
        page = _rpc(server, "resources/list", {"cursor": page["nextCursor"]})["result"]
        uris.extend(r["uri"] for r in page["resources"])
    assert len(uris) == len(set(uris)) == 1 + 205 * 5
    assert _rpc(server, "resources/list", {"cursor": "not-a-cursor"})["error"]["code"] == -32602
