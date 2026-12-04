"""Measurement-workflow regressions exercised with synthetic signals and isolated projects."""

import base64
import io
import json
import math
import random
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from openmollab import backup, lab_import, lab_instruments, terminal_workflow
from openmollab.storage import ApiError, sha256
from test_backend import BASE, ok, project
from test_lab_excel import MAPPING as XLSX_MAPPING
from test_lab_excel import fixture as xlsx_fixture
from test_lab_import import URL, ZIP, archive, client, evidence
from test_lab_instruments import RDML


def _plate(*, calibrator_only=False, confirmed=True, contaminated=False):
    means = [("cal", "ref", 20), ("cal", "target", 24)]
    if not calibrator_only:
        means += [("trial", "ref", 20), ("trial", "target", 22)]
    wells = [
        {"well_id": f"A{2 * index + replicate + 1}", "sample_id": sample, "assay": assay, "cq": value + offset}
        for index, (sample, assay, value) in enumerate(means)
        for replicate, offset in enumerate((-0.05, 0.05))
    ]
    if contaminated:
        wells.append({"well_id": "B1", "sample_id": "Water", "assay": "target", "cq": 27, "kind": "ntc"})
    return {
        "reference_assay": "ref", "calibrator_sample_id": "cal", "assume_equal_doubling": confirmed,
        "reference_stability_confirmed": confirmed, "wells": wells,
    }


def _workflow_args(tmp_path, plate, *, require=False, out=None):
    source = tmp_path / "plate.json"
    source.write_text(json.dumps(plate))
    return SimpleNamespace(
        source=source, out_dir=out or (tmp_path / "output"), project_name="Synthetic QC", project=None,
        mapping=None, converted=None, allow_ai_converted=False, expect_source_sha256=None,
        new_batch=False, require_quantification=require,
    )


@pytest.mark.parametrize(("plate", "expected"), [
    (_plate(confirmed=False), "QUANTIFICATION_BLOCKED"),
    (_plate(calibrator_only=True), "QUANTIFICATION_NOT_APPLICABLE"),
])
def test_required_quantification_fails_before_opening_workspace(tmp_path, monkeypatch, plate, expected):
    def unexpected_workspace(_):
        pytest.fail("Invalid quantification settings must be rejected before opening the workspace")

    monkeypatch.setattr(terminal_workflow, "running_workspace", unexpected_workspace)
    args = _workflow_args(tmp_path, plate, require=True)
    with pytest.raises(ValueError, match=expected):
        terminal_workflow.run(tmp_path / "workspace", args)
    assert not args.out_dir.exists()
    with pytest.raises(ValueError, match="parent must be an existing directory"):
        terminal_workflow.run(tmp_path / "workspace", _workflow_args(tmp_path, _plate(), out=tmp_path / "absent/out"))
    assert not (tmp_path / "workspace").exists()


def test_archived_qc_failure_and_export_warning_are_written_to_receipt(tmp_path, monkeypatch):
    from unittest.mock import Mock

    prepare = Mock(wraps=lab_import.prepare)
    monkeypatch.setattr(lab_import, "prepare", prepare)

    @contextmanager
    def fake_workspace(root):
        with client(root) as api:
            class Adapter:
                def request(self, method, path, body=None, content_type=None, headers=None):
                    if "sequence-package?" in path:
                        raise ValueError("HTTP 413: PROJECT_ARCHIVE_TOO_LARGE: Project archive exceeds 6 MiB")
                    request_headers = dict(headers or {})
                    if body is not None:
                        request_headers["Content-Type"] = content_type or "application/json"
                    response = api.request(
                        method, path if path.startswith(BASE) else BASE + path, content=body, headers=request_headers,
                    )
                    assert response.is_success, response.text
                    return response.content

            yield Adapter()

    monkeypatch.setattr(terminal_workflow, "running_workspace", fake_workspace)
    args = _workflow_args(tmp_path, _plate(contaminated=True))
    summary = terminal_workflow.run(tmp_path / "workspace", args)
    # Local preflight and the independent service commit must validate the same archive once each.
    assert prepare.call_count == 2
    assert prepare.call_args_list[0] == prepare.call_args_list[1]
    result = json.loads((args.out_dir / "result.json").read_text())
    for key in ("status", "stage_statuses", "package_status"):
        assert result[key] == summary[key]
    assert result["stage_statuses"]["plate_qc"] == "failed"
    assert result["stage_statuses"]["portable_package"] == "failed_size_limit"
    assert result["status"] == "completed_with_export_warnings"
    assert result["archived_count"] == 1
    report = (args.out_dir / "REPORT.md").read_text()
    assert "Plate QC stage: failed" in report and "CONTROL_NTC_target:SIGNAL_OBSERVED" in report
    assert "Not exported" in report


def test_first_import_keeps_distinct_member_identity_and_reuses_each_on_retry(tmp_path):
    input_bytes = json.dumps(_plate()).encode()
    files = [
        {"filename": "day-1.json", "label": "Day 1"},
        {"filename": "day-2.json", "label": "Day 2"},
    ]
    manifest = json.dumps({"schema_version": 1, "files": files})
    batch = archive([(item["filename"], input_bytes) for item in files] + [("manifest.json", manifest)])
    with client(tmp_path) as api:
        pid = project(api)
        headers = {**ZIP, lab_import.HEADER: sha256(batch)}
        initial = ok(api.post(URL(pid, "commit"), content=batch, headers=headers), 201)
        assert initial["created_count"] == 2
        assert [run["label"] for run in initial["runs"]] == ["Day 1", "Day 2"]
        assert len({run["id"] for run in initial["runs"]}) == 2
        retry = ok(api.post(URL(pid, "commit"), content=batch, headers=headers), 201)
        assert retry["created_count"] == 0 and retry["reused_count"] == 2
        assert retry["runs"] == initial["runs"] and evidence(api, pid)["total"] == 2


def test_incomplete_rdml_manifest_is_a_structured_validation_error(tmp_path):
    manifest = json.dumps({"schema_version": 1, "files": [{"filename": "plate.rdml", "mapping": {"experiment": "E"}}]})
    batch = archive([("plate.rdml", RDML), ("manifest.json", manifest)])
    with client(tmp_path) as api:
        pid = project(api)
        response = api.post(URL(pid, "preview"), content=batch, headers=ZIP)
        assert response.status_code == 422
        assert "RDML mapping requires experiment, run" in response.text
        assert evidence(api, pid)["total"] == 0


def _raw_rdml(signal, *, reported=""):
    adp = "".join(f"<adp><cyc>{i}</cyc><fluor>{signal(i):.8f}</fluor></adp>" for i in range(1, 41))
    return (
        '<rdml xmlns="http://www.rdml.org" version="1.4">'
        '<sample id="cal"><type>unkn</type></sample><target id="ref"><type>ref</type></target>'
        '<experiment id="E"><run id="R"><react id="1"><sample id="cal"/>'
        f'<data><tar id="ref"/>{reported}{adp}</data></react></run></experiment></rdml>'
    ).encode()


@pytest.mark.parametrize("signal", [
    lambda i: 100 + 2000 * math.exp(-((i - 23) / 2.5) ** 2),
    lambda i: 100 + 0.001 * i ** 4,
])
def test_nonamplifying_rdml_pulse_and_drift_do_not_generate_cq(signal):
    with pytest.raises(ValueError, match="no usable acquired Cq"):
        lab_instruments.convert_rdml(
            _raw_rdml(signal), experiment="E", run="R", reference_assay="ref", calibrator_sample_id="cal",
            estimate_cq_from_raw_adp=True,
        )


def test_rdml_estimation_requires_boolean_and_preserves_instrument_cq():
    def sigmoid(i):
        return 100 + 2000 / (1 + math.exp(-0.8 * (i - 22)))

    selection = {"experiment": "E", "run": "R", "reference_assay": "ref", "calibrator_sample_id": "cal"}
    with pytest.raises(TypeError, match="must be a Boolean"):
        lab_instruments.convert_rdml(_raw_rdml(sigmoid), **selection, estimate_cq_from_raw_adp="false")
    estimated = lab_instruments.convert_rdml(_raw_rdml(sigmoid), **selection, estimate_cq_from_raw_adp=True)
    assert 19 <= estimated["measurement"]["wells"][0]["cq"] <= 22
    assert estimated["provenance"]["estimated_cq_observations"] == 1
    measured = lab_instruments.convert_rdml(
        _raw_rdml(sigmoid, reported="<cq>25.25</cq>"), **selection, estimate_cq_from_raw_adp=True,
    )
    assert measured["measurement"]["wells"][0]["cq"] == 25.25
    assert measured["provenance"]["estimated_cq_observations"] == 0


@pytest.mark.parametrize(("extension", "large"), [("rdml", False), ("rdml", True), ("xlsx", True)])
def test_mapped_instrument_workflow_retains_original_through_recovery(tmp_path, extension, large):
    padding = b"0" * (6 * 1024 * 1024) if large else b""
    if extension == "rdml":
        raw = RDML + b"<!--" + padding + b"-->"
        mapping = {"experiment": "E", "run": "R", "reference_assay": "ref", "calibrator_sample_id": "cal"}
    else:
        buffer = io.BytesIO(xlsx_fixture())
        with zipfile.ZipFile(buffer, "a", compression=zipfile.ZIP_STORED) as workbook:
            workbook.writestr("docProps/custom.xml", b"<properties><!--" + padding + b"--></properties>")
        raw = buffer.getvalue()
        mapping = XLSX_MAPPING
    args = _workflow_args(tmp_path, {})
    args.source = tmp_path / f"instrument.{extension}"
    args.source.write_bytes(raw)
    args.mapping = tmp_path / "mapping.json"
    args.mapping.write_text(json.dumps(mapping))
    workspace = tmp_path / "workspace"
    summary = terminal_workflow.run(workspace, args)
    result = json.loads((args.out_dir / "result.json").read_bytes())
    run, = result["measurements"]
    source_path = run["artifacts"]["source"]
    prov = run["provenance"]
    assert prov["source_format"] == extension and prov["source_filename"] == args.source.name
    assert prov["source_sha256"] == sha256(raw) and prov["source_size"] == len(raw)
    assert result["converter_provenance"] == prov["converter_provenance"]
    assert summary["archived_source"] == result["archived_source"] == {
        "sha256": sha256(raw), "size_bytes": len(raw), "artifact_url": source_path,
    }
    assert f"Archived instrument original: {len(raw)} bytes" in (args.out_dir / "REPORT.md").read_text()
    with client(workspace) as api:
        assert api.get(source_path).content == raw
    if large:
        assert summary["status"] == result["status"] == "completed_with_export_warnings"
        assert summary["stage_statuses"]["portable_package"] == "failed_size_limit"
        assert "workspace backup" in (args.out_dir / "REPORT.md").read_text()
        assert not (args.out_dir / "project.omlp").exists()
        snapshot, restored = tmp_path / "backup", tmp_path / "restore"
        backup.transfer(workspace, snapshot)
        backup.transfer(snapshot, restored, restoring=True)
        with client(restored) as api:
            assert api.get(source_path).content == raw
    else:
        assert summary["status"] == "completed"
        package = json.loads((args.out_dir / "project.omlp").read_bytes())
        artifact = package["payload"]["archive"]["runs"][0]["source"]
        assert artifact["sha256"] == sha256(raw) and base64.b64decode(artifact["data"]) == raw
        # A project that declares a retained instrument file must restore its bytes.
        from test_project_exchange import retag, send

        archived_run = package["payload"]["archive"]["runs"][0]
        with client(tmp_path / "destination") as destination:
            assert send(destination, "preview", retag(package)).status_code == 200
            del archived_run["source"]
            incomplete = retag(package)
            assert send(destination, "preview", incomplete).status_code == 422
            assert send(destination, "import", incomplete, package["sha256"]).status_code == 422
            assert destination.get(BASE + "/projects").json()["total"] == 0
            archived_run["source"] = artifact
            result_bytes = json.loads(base64.b64decode(archived_run["result"]["data"]))
            result_bytes["provenance"]["source_size"] += 1
            changed = json.dumps(result_bytes).encode()
            archived_run["result"] = {"sha256": sha256(changed), "data": base64.b64encode(changed).decode("ascii")}
            assert send(destination, "preview", retag(package)).status_code == 422


def test_unarchivable_mapped_workbook_fails_before_workspace_write(tmp_path):
    workbook = io.BytesIO(xlsx_fixture())
    with zipfile.ZipFile(workbook, "a", compression=zipfile.ZIP_STORED) as zipped:
        zipped.writestr("xl/media/scan.bin", random.Random(916).randbytes(lab_import.MAX_ZIP + 1024))
    args = _workflow_args(tmp_path, {})
    args.source = tmp_path / "large.xlsx"
    args.source.write_bytes(workbook.getvalue())
    args.mapping = tmp_path / "mapping.json"
    args.mapping.write_text(json.dumps(XLSX_MAPPING))
    workspace = tmp_path / "workspace"
    with pytest.raises(ApiError, match="compressed laboratory archive exceeds 6 MiB"):
        terminal_workflow.run(workspace, args)
    assert not args.out_dir.exists() and not workspace.exists()
