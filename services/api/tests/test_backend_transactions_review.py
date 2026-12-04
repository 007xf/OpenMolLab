from __future__ import annotations

import json
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from random import Random
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient

from openmollab import (
    app,
    cli,
    design_cli,
    experiment_plans,
    mcp_server,
    primer_library,
)
from openmollab.schema import SCHEMA_VERSION
from openmollab.storage import ApiError, Store

BASE = "/api/v1"
TOKEN = "test-backend-transactions"
ACTB = {"stage": "design", "catalog_accession": "NM_001101.5", "name": "ACTB QA"}


def test_failed_composition_cannot_remove_concurrent_import(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    composing = mcp_server.MCPServer(workspace)
    independent = mcp_server.MCPServer(workspace)
    project_id = composing.call_tool("create_project", {"name": "QA shared project"})["id"]
    initial_import = {
        "project_id": project_id, "format": "raw", "text": "CTGACTCGAAGCAAGTCGATACGTT", "name": "Independent import",
    }
    recipe = {
        "project_id": project_id,
        "title": "QA failing plan",
        "steps": [
            {"id": "seed", "action": "import_sequence",
             "params": {"format": "raw", "text": "TGTGGCATTCCTATGTACGC", "name": "Plan import"}},
            {"id": "bad", "action": "thermo", "params": {"forward": {"$ref": "seed.missing"}}},
        ],
    }
    waiting = Event()
    resume = Event()
    import_started = Event()
    execute_action = experiment_plans._execute_recipe_action

    def pause_after_first_write(store, pid, action, params, context, oligos):
        if action == "thermo":
            waiting.set()
            assert resume.wait(5)
        return execute_action(store, pid, action, params, context, oligos)

    def import_independently():
        import_started.set()
        return independent.call_tool("import_sequence", initial_import)

    monkeypatch.setattr(experiment_plans, "_execute_recipe_action", pause_after_first_write)
    with ThreadPoolExecutor(max_workers=2) as executor:
        composition = executor.submit(composing.call_tool, "compose_experiment_plan", recipe)
        try:
            assert waiting.wait(5)
            assert independent.call_tool("list_sequences", {"project_id": project_id})["total"] == 0
            other_import = executor.submit(import_independently)
            assert import_started.wait(5)
        finally:
            resume.set()
        with pytest.raises(ApiError) as failure:
            composition.result(5)
        assert failure.value.code == "PLAN_REF_NOT_FOUND"
        record = other_import.result(5)["records"][0]
    sequences = independent.call_tool("list_sequences", {"project_id": project_id})
    assert [item["id"] for item in sequences["items"]] == [record["id"]]
    assert independent.call_tool("list_experiment_plans", {"project_id": project_id})["count"] == 0


@pytest.mark.parametrize("failure_point", ["parent_file", "second_export"])
def test_pipeline_output_failure_leaves_project_unchanged(tmp_path, monkeypatch, capsys, failure_point):
    workspace = tmp_path / "workspace"
    output = tmp_path / "result"
    if failure_point == "parent_file":
        output.write_text("owner's file")
        output /= "child"
    else:
        real_write = design_cli._write_new

        def fail_second_file(path, payload):
            if path.name == "pipeline-report.html":
                raise OSError("QA simulated output write failure")
            real_write(path, payload)

        monkeypatch.setattr(design_cli, "_write_new", fail_second_file)

    spec = tmp_path / "safe-assay.json"
    spec.write_text(json.dumps(ACTB))
    monkeypatch.setattr(sys, "argv", [
        "openmollab", "--data-dir", str(workspace), "pipeline", "qpcr-assay-to-qc",
        "--spec", str(spec), "--project-name", "QA no writes", "--save-plan", "--out-dir", str(output),
    ])
    with pytest.raises(SystemExit) as failure:
        cli.main()
    assert failure.value.code == 1
    expected_error = "Not a directory" if failure_point == "parent_file" else "QA simulated output write failure"
    assert expected_error in capsys.readouterr().err
    assert not output.exists()
    srv = mcp_server.MCPServer(workspace)
    assert srv.call_tool("list_projects", {})["total"] == 0
    if failure_point == "parent_file":
        assert output.parent.read_text() == "owner's file"


def test_concurrent_workspace_initializers_run_each_migration_once(tmp_path):
    root = tmp_path / "fresh"
    worker_count = 8
    barrier = Barrier(worker_count, timeout=5)

    def initialize_workspace():
        barrier.wait()
        Store(root).initialize()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        initializers = [executor.submit(initialize_workspace) for _ in range(worker_count)]
        for initializer in initializers:
            initializer.result(10)
    with Store(root).tx() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        applied = [row["version"] for row in db.execute("SELECT version FROM schema_migrations ORDER BY version")]
        assert applied == list(range(1, SCHEMA_VERSION + 1))


def test_pipeline_plan_rejects_different_artifact_project(tmp_path):
    application = app.create_app(tmp_path, TOKEN, start_worker=False)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(application, headers=headers, base_url="http://127.0.0.1") as client:
        first = client.post(f"{BASE}/projects", json={"name": "Plan destination"}).json()["id"]
        second = client.post(f"{BASE}/projects", json={"name": "Artifact destination"}).json()["id"]
        response = client.post(f"{BASE}/projects/{first}/plans/from-pipeline", json={
            "pipeline": "qpcr-assay-to-qc", "params": {**ACTB, "save_to_project_id": second},
        })
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "PIPELINE_PROJECT_MISMATCH"
        for project_id in (first, second):
            assert client.get(f"{BASE}/projects/{project_id}/plans").json()["count"] == 0
            assert client.get(f"{BASE}/projects/{project_id}/primer-pairs").json()["total"] == 0


def test_plan_links_construct_pipeline_pairs_saved_in_the_library(tmp_path):
    server = mcp_server.MCPServer(tmp_path)
    pid = server.call_tool("create_project", {"name": "QA pair linkage"})["id"]
    store = server.store
    pair = primer_library.create_custom_pair(
        store, pid, primer_library.CustomPairInput(
            name="Synthetic QA pair", forward="TCTGGCTGTAGTTCGTCTAC", reverse="CGTCAATGAGTTCAGTCGCT",
        ),
    )
    result = {
        "pipeline": "gene-to-plasmid",
        "overview": {"saved_primer_pairs": [pair]},
    }
    plan = experiment_plans.save_pipeline_result_as_plan(store, pid, result)
    stored = experiment_plans.get_plan(store, pid, plan["plan_id"])
    assert stored["linked_primer_pairs"] == [pair]


def test_verify_only_zip_contains_the_selected_sequence_revision(tmp_path):
    rng = Random(2049)
    original = "".join(rng.choices("ACGT", k=500))
    replacement = "A" if original[250] != "A" else "G"
    revised = original[:250] + replacement + original[251:]
    application = app.create_app(tmp_path, TOKEN, start_worker=False)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with TestClient(application, headers=headers, base_url="http://127.0.0.1") as client:
        pid = client.post(f"{BASE}/projects", json={"name": "QA selected revision"}).json()["id"]
        imported = client.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": original, "name": "Synthetic test fragment", "topology": "linear",
        })
        assert imported.status_code == 201
        sid = imported.json()["records"][0]["id"]
        edit = client.patch(f"{BASE}/sequences/{sid}", json={"expected_revision": 1, "sequence": revised})
        assert edit.status_code == 200 and edit.json()["revision"] == 2

        server = mcp_server.MCPServer(tmp_path)
        pair = primer_library.create_custom_pair(
            server.store, pid, primer_library.CustomPairInput(
                name="Synthetic revision 2 pair", forward="TCTGGCTGTAGTTCGTCTAC", reverse="CGTCAATGAGTTCAGTCGCT",
                sequence_id=sid, revision=2,
            ),
        )
        result = server.call_tool("run_pipeline", {
            "pipeline": "mutagenesis-to-verify",
            "params": {
                "stage": "verify", "expected_project_id": pid, "expected_sequence_id": sid,
                "expected_revision": 2, "expected_edit_start": 250, "expected_edit_end": 251,
                "sanger_reads": [{"name": "synthetic read", "read": revised[100:400]}],
                "saved_pair_id": pair["saved_pair_id"],
            },
            "save_as_plan": True, "include_report_html": False,
        })
        assert result["overall_status"] == "ok"
        plan_id = result["saved_plan"]["plan_id"]
        path = f"{BASE}/projects/{pid}/plans/{plan_id}"
        plan = client.get(path).json()
        link = plan["linked_sequences"][0]
        assert (link["sequence_id"], link["revision"], link["topology"]) == (sid, 2, "linear")
        assert link["length_bp"] == len(revised) and link["name"] == "Synthetic test fragment"
        assert [item["saved_pair_id"] for item in plan["linked_primer_pairs"]] == [pair["saved_pair_id"]]
        assert any(item.get("linked_evidence_run_id") for item in plan["todo_list"])
        response = client.get(f"{path}/export?format=zip")
        assert response.status_code == 200
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            fasta = next(name for name in archive.namelist() if name.startswith("sequences/") and name.endswith(".fasta"))
            assert "".join(archive.read(fasta).decode().splitlines()[1:]) == revised
