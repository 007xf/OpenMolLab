"""Owner CLI, source-pinned fallback, and a complete terminal workflow."""
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from openmollab.conversion_cli import preview_conversion, prompt_for
from openmollab.local_cli import checked_url, operations
from test_evidence_runs import _qpcr_file, _trace


def test_cli_route_scope_and_private_fallback(tmp_path):
    known = operations()
    assert checked_url("POST", "/projects/" + "f"*32 + "/lab-import/preview", known).startswith("/api/v1/projects/")
    for path in ("//example.com", "http://127.0.0.1:9", "/projects/../projects", "/projects/%2E%2E",
                 "/projects/abc#ignored", "/projects/abc\\other"):
        with pytest.raises(ValueError):
            checked_url("GET", path, known)
    p = tmp_path / "unknown.vendor"
    p.write_bytes(b"test secret row: no sharing")
    q = tmp_path / "measured.json"
    q.write_bytes(_qpcr_file())
    brief = prompt_for(p)
    assert "test secret row" not in brief and str(tmp_path) not in brief
    first, data = preview_conversion("f"*32, p, q)
    assert len(data["wells"]) == 4 and first["well_count"] == 4
    new, _ = preview_conversion("e"*32, p, q)
    assert new["confirmation_sha256"] != first["confirmation_sha256"]
    p.write_bytes(b"changed")
    new, _ = preview_conversion("f"*32, p, q)
    assert new["confirmation_sha256"] != first["confirmation_sha256"]


def test_actual_owner_cli_workflow(tmp_path):
    data = tmp_path / "data"
    src = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(src)}
    cli = [sys.executable, "-B", "-m", "openmollab.cli", "--data-dir", str(data)]
    log = tmp_path / "server.log"
    with log.open("wb") as stderr:
        service = subprocess.Popen(cli + ["serve", "--port", "0"], cwd=src, env=env, stdout=stderr, stderr=stderr)
        try:
            for _ in range(100):
                if "OpenMolLab ready at" in log.read_text():
                    break
                if service.poll() is not None:
                    pytest.fail(log.read_text())
                time.sleep(.06)
            else:
                pytest.fail(log.read_text())
            assert (data/"session-endpoint.json").stat().st_mode & 0o077 == 0
            assert (data/"session-token").stat().st_mode & 0o077 == 0

            def invoke(*args, code=0):
                r = subprocess.run(cli + list(map(str,args)), cwd=src, env=env, capture_output=True, timeout=20, check=False)
                assert r.returncode == code, r.stderr.decode()
                return json.loads(r.stdout) if code == 0 else r.stderr.decode()

            def json_file(name, value):
                p = tmp_path/name
                p.write_text(json.dumps(value))
                return p

            p = invoke("call","POST","/projects","--json-file",json_file("project.json",{"name":"Synthetic CLI QA"}))
            project = p["id"]
            base = f"/projects/{project}"
            raw = _qpcr_file()
            qpcr = tmp_path/"wells.json"
            qpcr.write_bytes(raw)
            measurement = invoke("call","POST","/quality/qpcr/experiment","--json-file",qpcr)
            assert measurement["groups"]
            batch = tmp_path/"batch.zip"
            with zipfile.ZipFile(batch, "w") as z:
                z.writestr("wells.json", raw)
                z.writestr("trace.ab1", _trace())
            lab = base + "/lab-import/"
            pre = invoke("call","POST",lab+"preview","--body-file",batch,"--media","application/zip")
            confirmed = invoke("call","POST",lab+"commit","--body-file",batch,"--media","application/zip",
                               "--header","X-OpenMolLab-Lab-Import-SHA256="+pre["sha256"])
            assert confirmed["count"] == 2
            first = next(run for run in confirmed["runs"] if run["kind"] == "qpcr")
            downloaded = tmp_path/"original.json"
            invoke("call","GET",first["artifacts"]["input"],"--out",downloaded)
            assert downloaded.read_bytes() == raw
            invoke("call","GET",first["artifacts"]["input"],"--out",downloaded,code=1)
            opts = json_file("plugin.json",{"manifest":{"schema":"openmollab.table-plugin/v1","name":"QA",
                        "steps":[{"op":"select","columns":["cq"]}]},"table":{"columns":["cq"],"rows":[[22.5]]}})
            plugin = invoke("call","POST","/safe-plugins/preview","--json-file",opts)
            invoke("call","POST","/safe-plugins/run","--json-file",
                   json_file("plugin-confirmed.json",{**json.loads(opts.read_text()),"confirmation_sha256":plugin["confirmation_sha256"]}))
            unknown = tmp_path/"sample.instrument"
            unknown.write_bytes(b"unrecognized synthetic input")
            conversion = invoke("conversion-preview",project,unknown,qpcr)
            assert "changed" in invoke("conversion-import",project,unknown,qpcr,"--confirm","f"*64,code=1)
            accepted = invoke("conversion-import",project,unknown,qpcr,"--confirm",conversion["confirmation_sha256"])
            assert accepted["count"] == 1
            assert invoke("call","GET",base+"/evidence-runs")["total"] == 3

            package = tmp_path/"project.omlp"
            invoke("call","GET",base+"/sequence-package?include_archive=true","--out",package)
            info = invoke("call","POST","/sequence-packages/preview","--body-file",package)
            assert info["evidence_count"] == 3
            copied = invoke("call","POST","/sequence-packages/import","--body-file",package,
                            "--header","X-OpenMolLab-Package-SHA256="+info["package_sha256"])
            assert copied["project"]["id"] != project
            assert invoke("call","GET",f"/projects/{copied['project']['id']}/evidence-runs")["total"] == 3
        finally:
            service.terminate()
            service.wait(timeout=12)
    assert not (data/"session-token").exists()
    assert not (data/"session-endpoint.json").exists()


def test_agent_workflow_no_gui_from_new_workspace(tmp_path):
    original = tmp_path/"instrument.synthetic"
    original.write_bytes(b"WELL\tSAMPLE\tASSAY\tCQ\nA1\tbaseline\treference\t17\n"
                         b"A2\tbaseline\ttarget\t25\nB1\tmeasured\treference\t18\nB2\tmeasured\ttarget\t24\n")
    converted = tmp_path/"converted.json"
    converted.write_bytes(_qpcr_file())
    src = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(src)}
    data = tmp_path/"workspace"
    cmd = [sys.executable,"-B","-m","openmollab.cli","--data-dir",str(data),"workflow"]

    def run(source, out, *extra, code=0):
        proc = subprocess.run(cmd + [str(source),"--project-name","Synthetic unattended",
                              "--out-dir",str(tmp_path/out),*extra],
                              cwd=src,env=env,capture_output=True,timeout=40,check=False)
        assert proc.returncode == code, proc.stderr.decode()
        return json.loads(proc.stdout)

    unsupported = run(original,"stage",code=3)
    assert unsupported["status"] == "needs_conversion" and not data.exists()
    assert (tmp_path/"stage"/"conversion-prompt.md").exists()
    summary = run(original,"completed","--converted",str(converted),"--allow-ai-converted",
                  "--expect-source-sha256",unsupported["source_sha256"])
    assert summary["status"] == "completed" and summary["archived_count"] == 1
    assert summary["conversion"] == "agent_converted_unverified_against_original"
    result = json.loads((tmp_path/"completed"/"result.json").read_bytes())
    assert result["measurements"][0]["result"]["analysis"]["groups"]
    assert (tmp_path/"completed"/"project.omlp").exists()
    assert not (data/"session-token").exists()
    assert "not independently verified" in (tmp_path/"completed"/"REPORT.md").read_text()
    known = run(converted, "direct")
    assert known["conversion"] is None and known["archived_count"] == 1
