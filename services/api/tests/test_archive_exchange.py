import json

from openmollab import jobs, reports
from openmollab.backup import transfer
from openmollab.storage import Store, canonical, sha256
from test_backend import BASE, add, client, ok, project
from test_evidence_runs import _add, _qpcr_file, _trace

HEADERS = {"Content-Type": "application/octet-stream"}
PATH = BASE + "/sequence-packages"


def create_fixture(c, root, pid):
    store = Store(root)
    design = jobs.submit(store, "primer_design", pid,
                         {"template": {"revision": 1, "name": "fixture", "sha256": "0" * 64}})
    jobs.finalize(store, jobs.claim(store),
                  result={"candidates": [{"forward": {"sequence": "AC"}, "reverse": {"sequence": "TG"}}]})
    run_id = ok(c.get(design["status_url"]))["run_id"]
    candidate = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
    pair = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs",
                    json={"design_run_id": run_id, "candidate_id": candidate, "name": "<script>fixture</script>"}),
              201)["saved_pair_id"]
    run = ok(_add(c, pid, "qpcr", _qpcr_file(), saved_pair_id=pair), 201)
    other = ok(_add(c, pid, "sanger", _trace()), 201)
    queued = ok(c.post(f"{BASE}/projects/{pid}/reports",
                      json={"saved_pair_id": pair, "evidence_run_ids": [run["id"]]}), 202)
    job = jobs.claim(store)
    jobs.finalize(store, job, result=reports.render_report(job["payload"]["snapshot"], store))
    return run, other, ok(c.get(queued["status_url"]))["report_id"]


def test_archive_cross_workspace_reopen_and_legacy(tmp_path):
    source, target = (tmp_path / item for item in ("source", "target"))
    with client(source, False) as c:
        pid = project(c)
        ok(add(c, pid, format="raw", text="ACTG"), 201)
        run, other, report = create_fixture(c, source, pid)
        endpoint = f"{BASE}/projects/{pid}/sequence-package"
        classic = c.get(endpoint).content
        response = c.get(endpoint + "?include_archive=true")
        assert response.status_code == 200, response.text
        raw = response.content
        source_report = c.get(f"{BASE}/reports/{report}").content
        source_result = c.get(run["artifacts"]["result"]).content
    with client(target, False) as c:
        preview = ok(c.post(PATH + "/preview", content=classic, headers=HEADERS))
        assert "report_count" not in preview
        old = ok(c.post(PATH + "/import", content=classic,
                        headers={**HEADERS, "X-OpenMolLab-Package-SHA256": preview["package_sha256"]}), 201)
        classic_copy = c.get(f"{BASE}/projects/{old['project']['id']}/sequence-package")
        assert classic_copy.content == classic
        original_preview = ok(c.post(PATH + "/preview", content=raw, headers=HEADERS))
        assert (original_preview["sequence_count"], original_preview["evidence_count"], original_preview["report_count"]) == (1, 2, 1)
        bad = json.loads(raw)
        # Compute a valid outer checksum for an invalid cross-link.
        links = bad["payload"]["archive"]["reports"][0]["links"]
        links[run["id"]] = 1 - links[run["id"]]
        bad["sha256"] = sha256(canonical(bad["payload"]))
        assert c.post(PATH + "/import", content=canonical(bad),
                      headers={**HEADERS, "X-OpenMolLab-Package-SHA256": bad["sha256"]}).status_code == 422
        assert ok(c.get(BASE + "/projects"))["total"] == 1
        restored = ok(c.post(PATH + "/import", content=raw,
                             headers={**HEADERS, "X-OpenMolLab-Package-SHA256": original_preview["package_sha256"]}), 201)
        new_pid = restored["project"]["id"]
        assert new_pid != pid
        assert c.get(f"{BASE}/reports/{report}").status_code == 404
        row = ok(c.get(f"{BASE}/projects/{new_pid}/reports"))["items"][0]
        assert row["archived_import"] == 1 and row["report_id"] != report
        url = f"{BASE}/reports/{row['report_id']}"
        assert c.get(url + "?format=original").content == source_report
        assert "<script>fixture</script>" not in c.get(url + "?format=html").text
        archive = ok(c.get(url))
        link = archive["measured_evidence"][0]
        assert link["id"] not in {run["id"], other["id"]}
        assert link["project_id"] == new_pid
        assert c.get(link["artifacts"]["input"]).content == _qpcr_file()
        assert c.get(link["artifacts"]["result"]).content == source_result
        assert ok(c.get(link["detail_url"]))["result"] == json.loads(source_result)
        assert c.get(f"{BASE}/projects/{pid}/evidence-runs/{link['id']}").status_code == 404
        new_raw = c.get(f"{BASE}/projects/{new_pid}/sequence-package?include_archive=true")
        assert new_raw.status_code == 200 and ok(c.post(PATH + "/preview", content=new_raw.content, headers=HEADERS))["report_count"] == 1

    transfer(target, tmp_path / "backup")
    transfer(tmp_path / "backup", tmp_path / "restored", restoring=True)
    for directory in (target, tmp_path / "restored"):
        with client(directory, False) as c:
            assert c.get(url + "?format=original").content == source_report
            assert c.get(link["artifacts"]["input"]).content == _qpcr_file()


def test_oversize_and_commit_failure_do_not_leave_partial_project(tmp_path, monkeypatch):
    from openmollab import exchange_archive
    from openmollab.project_exchange import MAX_BYTES

    with client(tmp_path, False) as c:
        pid = project(c)
        run, _, _ = create_fixture(c, tmp_path, pid)
        endpoint = f"{BASE}/projects/{pid}/sequence-package?include_archive=true"
        raw = c.get(endpoint).content
        preview = ok(c.post(PATH + "/preview", content=raw, headers=HEADERS))
        headers = {**HEADERS, "X-OpenMolLab-Package-SHA256": preview["package_sha256"]}
        oversized = c.post(PATH + "/import", content=b"x" * (MAX_BYTES + 1), headers=headers)
        assert oversized.status_code == 413
        assert ok(c.get(BASE + "/projects"))["total"] == 1
        original = exchange_archive.restore

        def fail_after_all_writes(*args):
            original(*args)
            raise exchange_archive.ApiError(409, "TEST_TRANSACTION_ABORT", "Synthetic import failure")

        with monkeypatch.context() as patch:
            patch.setattr(exchange_archive, "restore", fail_after_all_writes)
            failed = c.post(PATH + "/import", content=raw, headers=headers)
            assert failed.status_code == 409
            with Store(tmp_path).tx() as db:
                assert db.execute("SELECT count(*) FROM evidence_runs").fetchone()[0] == 2
                assert db.execute("SELECT count(*) FROM imported_reports").fetchone()[0] == 0
        assert ok(c.get(BASE + "/projects"))["total"] == 1
        a, b = [ok(c.post(PATH + "/import", content=raw, headers=headers),201)["project"]["id"] for _ in range(2)]
        assert len({pid, a, b}) == 3
        assert ok(c.get(run["detail_url"]))["id"] == run["id"]
