"""Regressions for backend validation and lifecycle findings."""

import json
import os
import random
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from openmollab.app import create_app

AUTH = {"Authorization": "Bearer review-token"}
VERIFY = "/api/v1/pipelines/mutagenesis-to-verify"
QPCR = "/api/v1/pipelines/qpcr-assay-to-qc"


@pytest.mark.parametrize(("outcome", "flag", "exit_code"), [
    ({"overall_status": "failed"}, True, 4),
    ({"overall_status": "warn", "execution_readiness": "blocked_requires_action"}, True, 4),
    ({"overall_status": "warn", "execution_readiness": "ready"}, True, 0),
    ({"overall_status": "failed"}, False, 0),
])
def test_pipeline_exit_policy_preserves_json(monkeypatch, capsys, outcome, flag, exit_code):
    from openmollab import cli, design_cli

    monkeypatch.setattr(sys, "argv", ["openmollab", "pipeline", "qpcr-assay-to-qc"]
                        + (["--fail-on-blocked"] if flag else []))
    monkeypatch.setattr(design_cli, "launch", lambda root, args: outcome)
    if exit_code:
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == exit_code
    else:
        cli.main()
    assert json.loads(capsys.readouterr().out) == outcome


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "workspace", "review-token", start_worker=False),
                    base_url="http://127.0.0.1", headers=AUTH) as api:
        yield api


def test_verify_rejects_invalid_windows_and_checks_local_coverage(client):
    reference = "".join(random.Random(654).choices("ACGT", k=500))
    body = {
        "stage": "verify", "expected_mutant_sequence": reference, "expected_topology": "linear",
        "whole_plasmid_text": reference, "whole_plasmid_format": "raw", "archive_evidence": False,
    }
    invalid = client.post(VERIFY, json={**body, "expected_edit_start": 510, "expected_edit_end": 513})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "INVALID_EDIT_WINDOW"
    assert client.post(VERIFY, json={**body, "expected_edit_start": 110, "expected_edit_end": 90}).status_code == 422
    assert client.post(VERIFY, json={**body, "expected_edit_end": 90}).status_code == 422

    requested = {**body, "expected_edit_start": 490, "expected_edit_end": 497}
    for consensus, covered in ((reference, True), (reference[:-11], False)):
        result = client.post(VERIFY, json={**requested, "whole_plasmid_text": consensus})
        assert result.status_code == 200, result.text
        verified = result.json()["verify"]
        assert verified["coverage_fraction"] > 0.9
        assert verified["target_edit_covered"] is covered
        assert verified["target_edit_confirmed"] is covered

    sanger_body = {key: value for key, value in body.items() if not key.startswith("whole_plasmid_")}
    sanger_body["sanger_reads"] = [{"name": "review-read", "read": reference, "phred": [40] * len(reference)}]
    result = client.post(VERIFY, json={**sanger_body, "expected_edit_start": 490, "expected_edit_end": 530})
    assert result.status_code == 422
    assert result.json()["error"]["code"] == "INVALID_EDIT_WINDOW"


def test_qpcr_melt_uses_plate_and_assay_identity(client):
    experiment = {
        "reference_assay": "Reference", "calibrator_sample_id": "Cal",
        "reference_stability_confirmed": True, "assume_equal_doubling": True,
        "wells": [
            {"well_id": "A1", "assay": "Reference", "sample_id": "Cal", "cq": 20.0},
            {"well_id": "A02", "assay": "Target", "sample_id": "Cal", "cq": 22.0},
            {"well_id": "B1", "assay": "Reference", "sample_id": "Sample", "cq": 20.0},
            {"well_id": "B2", "assay": "Target", "sample_id": "Sample", "cq": 23.0},
        ],
    }
    curve = {"well_id": "a2", "points": [
        {"temperature_c": float(temp), "fluorescence": signal}
        for temp, signal in zip(range(75, 81), [100.0, 98.0, 92.0, 52.0, 8.0, 6.0], strict=True)
    ]}
    body = {"stage": "qc", "qpcr_experiment": experiment, "archive_evidence": False}
    missing_assay = client.post(QPCR, json={**body, "target_assay_name": "Typo"})
    assert missing_assay.status_code == 422
    assert missing_assay.json()["error"]["code"] == "MELT_TARGET_NOT_FOUND"
    unknown_well = client.post(QPCR, json={**body, "melt_curves": [{**curve, "well_id": "P24"}]})
    assert unknown_well.status_code == 422
    assert unknown_well.json()["error"]["code"] == "MELT_WELL_NOT_UNIQUE"
    duplicate = client.post(QPCR, json={**body, "melt_curves": [curve, {**curve, "well_id": "A02"}]})
    assert duplicate.status_code == 422
    assert duplicate.json()["error"]["code"] == "DUPLICATE_MELT_WELL"

    mapped = client.post(QPCR, json={**body, "target_assay_name": "Target", "melt_curves": [curve]})
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["qc"]["melt_tm_comparisons"][0]["assay"] == "Target"


def test_qpcr_rdml_estimation_requires_json_boolean(client):
    response = client.post(QPCR, json={
        "stage": "qc", "rdml_base64": "YWFhYWFhYWFhYWFhYWFhYQ==",
        "rdml_selection": {"experiment": "A", "run": "B", "estimate_cq_from_raw_adp": "false"},
    })
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_RDML_SELECTION"
    assert "estimate_cq_from_raw_adp must be a boolean" in response.text


@pytest.mark.parametrize("calibrator_only", [True, False])
def test_qpcr_strict_quantification_blocks_archive(client, calibrator_only):
    response = client.post("/api/v1/projects", json={"name": "Strict qPCR"})
    assert response.status_code == 201, response.text
    project = response.json()["id"]
    samples = [("Cal", 22.0)] if calibrator_only else [("Cal", 22.0), ("Sample", 23.0)]
    wells = [
        {"well_id": f"{row}{column}", "sample_id": sample, "assay": assay, "cq": cq}
        for row, (sample, target) in zip("AB", samples)
        for column, (assay, cq) in enumerate(
            [("Ref", 20.0), ("Ref", 20.1), ("Target", target), ("Target", target + 0.1)], 1
        )
    ]
    measurement = {
        "reference_assay": "Ref",
        "calibrator_sample_id": "Cal",
        "assume_equal_doubling": True,
        "reference_stability_confirmed": calibrator_only,
        "wells": wells,
    }
    response = client.post(QPCR, json={
        "stage": "qc", "project_id": project, "qpcr_experiment": measurement,
        "require_quantification": True, "archive_evidence": True,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    expected = "not_applicable" if calibrator_only else "blocked"
    assert result["overall_status"] == "failed"
    assert result["qc"]["qc_status"] == "fail"
    assert result["qc"]["stage_statuses"]["quantification"] == expected
    assert result["qc"]["stage_statuses"]["archiving"] == "skipped"
    assert f"QUANTIFICATION_{expected.upper()}" in result["warnings"]
    assert client.get(f"/api/v1/projects/{project}/evidence-runs").json()["total"] == 0


def test_watchdog_cleans_session_when_stdin_is_closed_before_startup(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "openmollab.cli", "--data-dir", str(tmp_path),
         "serve", "--port", "0", "--watch-stdin"],
        stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=12, check=False,
        env={**os.environ, "OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN": "0"},
    )
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "session-token").exists()
    assert not (tmp_path / "session-endpoint.json").exists()
