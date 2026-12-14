"""Contracts for offline bulk ingestion; all fixtures contain synthetic measurements."""
import io
import json
import stat
import struct
import warnings
import zipfile

import pytest
from fastapi.testclient import TestClient

from openmollab import lab_import
from openmollab.app import create_app
from openmollab.storage import Store, sha256
from test_backend import AUTH, BASE, ok, project
from test_evidence_runs import _qpcr_file, _trace

ZIP = {"Content-Type": "application/zip"}


def client(path):
    app = create_app(path, "test-token", start_worker=False)
    if not any(getattr(r, "path", "").endswith("/lab-import/preview") for r in app.routes):
        app.include_router(lab_import.router, prefix=BASE)
    return TestClient(app, base_url="http://localhost", headers=AUTH)


def archive(entries, method=zipfile.ZIP_DEFLATED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=method) as z:
        for name, raw in entries:
            z.writestr(name, raw)
    return stream.getvalue()


def URL(pid, action):
    return f"{BASE}/projects/{pid}/lab-import/{action}"


def evidence(c, pid):
    return ok(c.get(f"{BASE}/projects/{pid}/evidence-runs"))


@pytest.mark.parametrize("manifest", ["json", "csv", None])
def test_lab_batch_preserves_original_bytes_and_project_scope(tmp_path, manifest):
    inputs = {"measurement.json": _qpcr_file(), "trace.ab1": _trace()}
    members = list(inputs.items())
    if manifest == "json":
        members.append(("manifest.json", json.dumps({"schema_version": 1, "files": [
            {"filename": "trace.ab1", "kind": "sanger", "label": "Replicate A", "instrument": "Instrument #1"},
            {"filename": "measurement.json"},
        ]})))
    if manifest == "csv":
        members.append(("manifest.csv", (
            "filename,kind,label,instrument\n"
            "trace.ab1,sanger,Replicate A,Instrument #1\nmeasurement.json,qpcr,,\n"
        )))
    batch = archive(members)
    with client(tmp_path) as c:
        pid, other = project(c), project(c)
        preview = ok(c.post(URL(pid, "preview"), content=batch, headers=ZIP))
        assert preview["sha256"] == sha256(batch)
        assert preview["count"] == 2 and evidence(c, pid)["total"] == 0
        for item in preview["files"]:
            assert item["input_sha256"] == sha256(inputs[item["filename"]])
            assert len(inputs[item["filename"]]) == item["input_size"]
            assert not {"analysis", "result", "result_bytes"} & item.keys()
        assert c.post(URL(pid, "commit"), content=batch, headers=ZIP).status_code == 409
        mismatched = {**ZIP, lab_import.HEADER: "1" * 64}
        assert c.post(URL(pid, "commit"), content=batch, headers=mismatched).status_code == 409
        assert evidence(c, pid)["total"] == 0

        confirm = {**ZIP, lab_import.HEADER: preview["sha256"]}
        result = ok(c.post(URL(pid, "commit"), content=batch, headers=confirm), 201)
        assert result["sha256"] == preview["sha256"] and result["count"] == 2
        assert evidence(c, pid)["total"] == 2 and evidence(c, other)["total"] == 0
        for item in result["runs"]:
            assert item["project_id"] == pid and item["saved_pair_id"] is None
            assert c.get(item["artifacts"]["input"]).content == inputs[item["filename"]]
            source = ok(c.get(item["detail_url"]))
            assert source["result"]["provenance"]["input_sha256"] == sha256(inputs[item["filename"]])
        trace = next(i for i in result["runs"] if i["kind"] == "sanger")
        if manifest:
            assert trace["label"] == "Replicate A" and trace["provenance"]["instrument"] == "Instrument #1"
            assert preview["files"][0]["filename"] == "trace.ab1"


def test_lab_rejects_paths_and_bad_measurement_without_writes(tmp_path):
    with client(tmp_path) as c:
        pid = project(c)
        unix_symlink = zipfile.ZipInfo("shortcut.json")
        unix_symlink.create_system = 3
        unix_symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            exact_duplicates = archive([("good.json", _qpcr_file()), ("good.json", _qpcr_file())])
        cases = [
            (archive([("../escape.json", _qpcr_file())]), 422),
            (archive([("a/b.json", _qpcr_file())]), 422),
            (archive([("a\\b.json", _qpcr_file())]), 422),
            (archive([(unix_symlink, b"outside")]), 422),
            (archive([("a.json", _qpcr_file()), ("A.JSON", _qpcr_file())]), 422),
            (exact_duplicates, 422),
            (archive([("a_good.json", _qpcr_file()), ("z_bad.json", b"{}")]), 422),
            (archive([("fake.ab1", b"ABIF")]), 422),
            (archive([("a.json", _qpcr_file()), ("manifest.csv", "filename,label\na.json,good\na.json,duplicate\n")]), 422),
            (archive([("a.json", _qpcr_file()), ("manifest.json", b'{"schema_version":1,"files":[]}')]), 422),
            (archive([("large.json", b"x" * (lab_import.evidence_runs.INPUT_LIMITS["qpcr"] + 1))]), 413),
            (archive([(f"{n}.ab1", b"x" * (2 * 1024 * 1024)) for n in range(5)]), 413),
            (archive([(f"{n}.json", _qpcr_file()) for n in range(lab_import.MAX_FILES + 2)]), 413),
            (b"not-a-zip", 422),
        ]
        for raw, status in cases:
            confirm = {**ZIP, lab_import.HEADER: sha256(raw)}
            assert c.post(URL(pid, "preview"), content=raw, headers=ZIP).status_code == status
            response = c.post(URL(pid, "commit"), content=raw, headers=confirm)
            assert response.status_code == status, response.text
        assert evidence(c, pid)["total"] == 0
        assert list(Store(tmp_path).blobs.iterdir()) == []


def test_lab_rejects_forged_zip_count_and_corrupt_deflate():
    raw = bytearray(archive([("good.json", _qpcr_file()), ("trace.ab1", _trace())]))
    struct.pack_into("<HH", raw, len(raw) - 22 + 8, 1, 1)
    with pytest.raises(lab_import.ApiError, match="entry count"):
        lab_import.prepare(bytes(raw))
    raw = bytearray(archive([("good.json", _qpcr_file())]))
    name_length, extra_length = struct.unpack_from("<HH", raw, 26)
    raw[30 + name_length + extra_length] ^= 255
    with pytest.raises(lab_import.ApiError):
        lab_import.prepare(bytes(raw))


def test_lab_commit_failure_rolls_back_database(tmp_path, monkeypatch):
    batch = archive([("good.json", _qpcr_file()), ("trace.ab1", _trace())])
    with client(tmp_path) as c:
        pid = project(c)
        original = lab_import.evidence_runs.require_evidence
        calls = 0

        def fail_second(db, project_id, run_id):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise lab_import.ApiError(409, "SYNTHETIC_TEST_FAILURE", "Abort test transaction")
            return original(db, project_id, run_id)

        with monkeypatch.context() as patch:
            patch.setattr(lab_import.evidence_runs, "require_evidence", fail_second)
            res = c.post(URL(pid, "commit"), content=batch, headers={**ZIP, lab_import.HEADER: sha256(batch)})
            assert res.status_code == 409 and res.json()["error"]["code"] == "SYNTHETIC_TEST_FAILURE"
        assert calls == 2 and evidence(c, pid)["total"] == 0
        assert ok(c.post(URL(pid, "commit"), content=batch, headers={**ZIP, lab_import.HEADER: sha256(batch)}), 201)["count"] == 2


def test_preflight_isolates_malformed_xml_and_preserves_following_rows():
    report = lab_import.preflight_instrument_batch([
        ("broken.rdml", b"<unfinished"), ("broken.rdm", b"not XML"), ("notes.txt", b"notes"),
    ])
    assert report["total"] == report["invalid_count"] == 3
    assert [row["status"] for row in report["files"]] == ["invalid", "invalid", "unsupported"]
    assert all(row["error_code"] == "INVALID_RDML" for row in report["files"][:2])
    assert not report["batch_valid_with_mapping"]


def test_preflight_checks_xlsx_index_without_reading_members(monkeypatch):
    unrelated = archive([("notes.txt", b"notes")])
    workbook = archive([
        ("[Content_Types].xml", b"<Types/>"),
        ("xl/workbook.xml", b"<workbook/>"),
        ("xl/_rels/workbook.xml.rels", b"<Relationships/>"),
        ("xl/worksheets/sheet1.xml", b"<worksheet/>"),
    ])

    def no_member_read(*args, **kwargs):
        pytest.fail("Index-only preflight should not decompress entries.")

    monkeypatch.setattr(zipfile.ZipFile, "open", no_member_read)
    report = lab_import.preflight_instrument_batch([
        ("short.xlsx", b"PK\x03\x04"), ("notes.xlsx", unrelated), ("index.xlsx", workbook),
    ])
    assert [row["status"] for row in report["files"]] == ["invalid", "invalid", "needs_mapping"]
    assert report["invalid_count"] == 2 and report["needs_mapping_count"] == 1
    assert not report["batch_valid_with_mapping"]
