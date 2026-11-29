import sqlite3

import pytest

from openmollab import jobs, references, reports, sequences
from openmollab.backup import transfer
from openmollab.storage import Store
from test_backend import BASE, client, ok, project, wait
from test_evidence_runs import _add, _qpcr_file


@pytest.mark.recovery
def test_real_v1_workspace_migrates_after_restore(tmp_path):
    original, archive, restored = (tmp_path / name for name in ("original", "backup", "restored"))
    original.mkdir()
    # Version 1 migration's original tables. Open this file before and after a real backup/restore.
    with sqlite3.connect(original / "workspace.sqlite3") as db:
        db.executescript(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);"
            + sequences.SCHEMA + jobs.SCHEMA + references.SCHEMA + reports.SCHEMA
            + "INSERT INTO schema_migrations VALUES (1, '2026-11-26T00:00:00Z'); PRAGMA user_version=1;"
        )
        db.execute("INSERT INTO projects(id,name,description,revision,created_at,archived) VALUES(?,?,?,?,?,?)",
                   ("existing", "Existing project", "", 1, "2026-11-26T00:00:00Z", 0))
    transfer(original, archive)
    transfer(archive, restored, restoring=True)
    with client(restored, False) as c:
        assert ok(c.get(f"{BASE}/projects/existing"))["name"] == "Existing project"
        assert ok(c.get(f"{BASE}/projects/existing/evidence-runs"))["total"] == 0
        assert _add(c, "existing", "qpcr", _qpcr_file()).status_code == 201
    with Store(restored).tx() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        assert [row[0] for row in db.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9]


@pytest.mark.contract
def test_report_freezes_measured_evidence_without_experimental_pass(tmp_path):
    with client(tmp_path, False) as c:
        pid, other = project(c), project(c)
        store = Store(tmp_path)
        template = {"revision": 1, "name": "report template", "sha256": "0" * 64}
        design = jobs.submit(store, "primer_design", pid, {"template": template})
        job = jobs.claim(store)
        jobs.finalize(store, job, result={"candidates": [{"forward": {"sequence": "AC"}, "reverse": {"sequence": "TG"}}]})
        run_id = ok(c.get(design["status_url"]))["run_id"]
        candidate = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
        pair = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs",
                         json={"design_run_id": run_id, "candidate_id": candidate}), 201)["saved_pair_id"]
        selected = ok(_add(c, pid, "qpcr", _qpcr_file(), saved_pair_id=pair), 201)
        wrong_pair = ok(_add(c, pid, "qpcr", _qpcr_file()), 201)
        other_project = ok(_add(c, other, "qpcr", _qpcr_file()), 201)
        endpoint = f"{BASE}/projects/{pid}/reports"
        payload = {"saved_pair_id": pair, "evidence_run_ids": [selected["id"]]}
        for record, status in [(wrong_pair, 422), (other_project, 404)]:
            assert c.post(endpoint, json={**payload, "evidence_run_ids": [record["id"]]}).status_code == status
        queued = ok(c.post(endpoint, json=payload), 202)
        report_job = jobs.claim(store)
        snapshot = report_job["payload"]["snapshot"]
        jobs.finalize(store, report_job, result=reports.render_report(snapshot, store))
        report_id = wait(c, queued)["report_id"]
        result = ok(c.get(f"{BASE}/reports/{report_id}"))
        assert result["measured_evidence"] == [selected]
        assert result["experimental_status"] == "untested"
        html = c.get(f"{BASE}/reports/{report_id}?format=html")
        assert "已归档测量" in html.text and selected["result_sha256"] in html.text
