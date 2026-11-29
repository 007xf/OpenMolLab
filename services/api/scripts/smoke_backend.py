"""Public HTTP smoke test. Runs the actual loopback server in a temporary workspace."""
import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def wait_for(call, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = call()
            if result is not None:
                return result
        except (ConnectionError, URLError, FileNotFoundError):
            pass
        time.sleep(.08)
    raise RuntimeError("OpenMolLab did not return the expected status")


def exercise(root, port, output):
    process = subprocess.Popen([sys.executable, "-m", "openmollab.cli", "--data-dir", str(root),
                                "serve", "--port", str(port)], env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    token_file = root / "session-token"
    opener = build_opener(ProxyHandler({}))

    def request(path, payload=None, status=200, decode=True, content_type="application/json"):
        data = payload if isinstance(payload, bytes) else None if payload is None else json.dumps(payload).encode()
        headers = {} if path == "/health/live" else {"Authorization": "Bearer " + token_file.read_text().strip()}
        if data is not None:
            headers["Content-Type"] = content_type
        try:
            res = opener.open(Request(f"http://127.0.0.1:{port}" + path, data=data, headers=headers), timeout=35)
        except HTTPError as exc:
            res = exc
        with res:
            raw = res.read()
            if res.getcode() != status:
                raise RuntimeError(f"{path} returned {res.getcode()}: {raw[:400]}")
        return json.loads(raw) if decode else raw

    def job(path, payload):
        submission = request("/api/v1" + path, payload, 202)

        def outcome():
            state = request(submission["status_url"])
            if state["state"] == "succeeded":
                return state
            if state["state"] in {"failed", "interrupted", "cancelled", "timed_out"}:
                raise RuntimeError(f"{path} job: {state['error']}")
            return None

        return wait_for(outcome)

    base = "/api/v1"
    try:
        wait_for(lambda: request("/health/live"))
        cap = request(base + "/capabilities")
        catalog = request(base + "/references/catalog?q=NM_001101.5")["items"]
        assert len(catalog) == 1 and catalog[0]["exon_boundaries"]
        fixture, = catalog
        pid = request(base + "/projects", {"name": "OpenMolLab public ACTB demo"}, 201)["id"]
        record = request(f"{base}/projects/{pid}/sequences/from-catalog/{fixture['accession']}",
                         {"expected_sha256": fixture["sha256"]}, 201)["records"][0]
        inputs = {"project_id": pid, "template": {"sequence_id": record["id"], "revision": 1},
                  "parameters": {"profile": "short-qpcr-v1", "require_exon_junction": True}}
        design = job("/primers/design", inputs)["run_id"]
        pair = request(f"{base}/runs/{design}/candidates")["items"][0]
        assert pair["exon_junction_evidence"]
        key = {"design_run_id": design, "candidate_id": pair["id"]}
        review = {"project_id": pid, **key}
        thermo = job("/primers/analyze", review)["run_id"]
        simulation = job("/pcr/simulate", review)["run_id"]
        release = job("/references/import", {})["reference_release_id"]
        reference = job("/primers/specificity", {**review, "reference_release_id": release})["run_id"]
        saved = request(f"{base}/projects/{pid}/primer-pairs", key, 201)["saved_pair_id"]
        wells = [{"well_id": f"w{index}", "sample_id": group, "assay": assay, "cq": cq}
                 for index, (group, assay, cq) in enumerate((
                     ("calibrator", "reference", 18), ("calibrator", "reference", 18.2),
                     ("calibrator", "target", 25), ("calibrator", "target", 25.2),
                     ("observed", "reference", 18), ("observed", "reference", 18.2),
                     ("observed", "target", 24), ("observed", "target", 24.2),
                 ))]
        experiment = {"reference_assay": "reference", "calibrator_sample_id": "calibrator", "wells": wells,
                      "assume_equal_doubling": True, "reference_stability_confirmed": True}
        measurement = json.dumps(experiment).encode()
        boundary = secrets.token_hex(16)
        parts = []
        for name, value in (("kind", "qpcr"), ("saved_pair_id", saved), ("label", "Synthetic smoke fixture")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="qpcr.json"\r\n'
                     'Content-Type: application/json\r\n\r\n'.encode() + measurement + b"\r\n")
        multipart = b"".join(parts) + f"--{boundary}--\r\n".encode()
        recorded = request(f"{base}/projects/{pid}/evidence-runs", multipart, 201,
                           content_type=f"multipart/form-data; boundary={boundary}")
        assert recorded["input_sha256"] == hashlib.sha256(measurement).hexdigest()
        assert request(recorded["artifacts"]["input"], decode=False) == measurement
        report = job(f"/projects/{pid}/reports", {"saved_pair_id": saved, "thermo_run_id": thermo,
                     "simulation_run_id": simulation, "specificity_run_id": reference,
                     "evidence_run_ids": [recorded["id"]]})["report_id"]
        snapshot = request(f"{base}/reports/{report}")
        assert snapshot["measured_evidence"] == [recorded] and snapshot["experimental_status"] == "untested"
        assert all(item["execution"] == "completed" for item in snapshot["reviews"].values()), snapshot["reviews"]
        if output:
            output.mkdir(mode=0o700, parents=True, exist_ok=True)
            for fmt in ("json", "html", "csv", "fasta"):
                (output / f"demo-report.{fmt}").write_bytes(request(f"{base}/reports/{report}?format={fmt}", decode=False))
        print(json.dumps({"status": "ok", "engines": cap, "template": fixture["accession"],
                          "catalog_import": True, "exon_junction": True, "measured_data_archived": True,
                          "report_id": report, "reviews": {k: v["outcome"] for k, v in snapshot["reviews"].items()}}))
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="openmollab-smoke-") as location:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        exercise(Path(location), port, args.output)
