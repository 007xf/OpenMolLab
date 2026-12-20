"""Regression checks for restored data integrity and scientific file interpretation."""
import base64
import io
import json
import math
import shutil
import zipfile

import pytest
from Bio.Seq import Seq

from openmollab import backup, lab_import
from openmollab.storage import canonical, sha256
from test_backend import BASE, add, client, ok, project
from test_m1_extensions import _build_snapgene_dna
from test_qa_f01_f21_regressions import _build_rdml_zip, _dual_ref_rdml_xml

OCTET = {"Content-Type": "application/octet-stream"}


def test_hot_backup_preserves_instrument_sources_and_rejects_corrupt_snapshots(tmp_path):
    workspace = tmp_path / "workspace"
    original = _build_rdml_zip(_dual_ref_rdml_xml())
    mapping = {
        "experiment": "exp1",
        "run": "run1",
        "reference_assays": ["REF1", "REF2"],
        "calibrator_sample_id": "CAL",
    }
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as batch:
        batch.writestr("plate.rdml", original)
        batch.writestr("manifest.json", canonical({
            "schema_version": 1,
            "files": [{"filename": "plate.rdml", "label": "Source plate", "mapping": mapping}],
        }))
    with client(workspace, False) as c:
        pid = project(c)
        endpoint = f"{BASE}/projects/{pid}/lab-import"
        headers = {"Content-Type": "application/zip"}
        preview = ok(c.post(endpoint + "/preview", content=archive.getvalue(), headers=headers))
        result = ok(c.post(
            endpoint + "/commit", content=archive.getvalue(), headers={**headers, lab_import.HEADER: preview["sha256"]},
        ), 201)
        source_url = result["runs"][0]["artifacts"]["source"]
        assert c.get(source_url).content == original

    snapshots = tmp_path / "snapshots"
    snapshot = backup.create_hot_backup(workspace, backup_dir=snapshots)
    backup_path = snapshots / snapshot["backup_name"]
    artifact = f"blobs/{sha256(original)}"
    assert json.loads((backup_path / backup.MANIFEST).read_text())["files"][artifact] == sha256(original)
    destination = tmp_path / "restored"
    assert backup.restore_hot_backup(backup_path, destination)["status"] == "ok"
    with client(destination, False) as c:
        assert c.get(source_url).content == original

    assert backup.list_hot_backups(workspace, backup_dir=snapshots)["count"] == 1
    (backup_path / artifact).write_bytes(b"damaged synthetic archive")
    assert backup.list_hot_backups(workspace, backup_dir=snapshots)["count"] == 0
    with pytest.raises(ValueError, match="Checksum mismatch"):
        backup.restore_hot_backup(backup_path, tmp_path / "failed_restore")


def _synthetic_paper_library(workspace):
    project_key = sha256("synthetic reading project")
    document = sha256(b"%PDF-1.4\n% synthetic backup fixture\n")
    # These names identify reader records, not the serialized file digests.
    note_key = sha256("unrelated note markdown identity")
    base = "paper-reader-v1"
    entries = {
        f"{base}/genome-gazing.omlpapers": b'{"fixture":"catalog"}',
        f"{base}/inbox/notes/{note_key}.json": b'{"markdown":"inbox note"}',
        f"{base}/{project_key}/notes/{note_key}.json": b'{"markdown":"project note"}',
        f"{base}/{project_key}/documents/{document}/metadata.json": b'{"title":"synthetic PDF"}',
        f"{base}/{project_key}/documents/{document}/paper.pdf": b"%PDF-1.4\n% synthetic backup fixture\n",
    }
    for name, data in entries.items():
        path = workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return entries


def test_paper_reader_full_and_hot_backup_round_trip_and_rotation(tmp_path):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    legacy = tmp_path / "legacy"
    backup.transfer(workspace, legacy)
    assert json.loads((legacy / backup.MANIFEST).read_text("utf-8"))["version"] == 1

    entries = _synthetic_paper_library(workspace)
    ignored = workspace / "paper-reader-v1" / "inbox" / "notes" / "scratch.txt"
    ignored.write_bytes(b"not a reader record")
    old_restore = tmp_path / "legacy-restored"
    backup.restore_hot_backup(legacy, old_restore)
    assert (old_restore / backup.DB).is_file()
    assert not (old_restore / "paper-reader-v1").exists()

    full = tmp_path / "full"
    backup.transfer(workspace, full)
    restored = tmp_path / "full-restored"
    backup.restore_hot_backup(full, restored)
    manifest = json.loads((full / backup.MANIFEST).read_text("utf-8"))
    assert manifest["version"] == 2
    assert {key: manifest["files"][key] for key in entries} == {
        key: sha256(data) for key, data in entries.items()
    }
    assert all((restored / name).read_bytes() == data for name, data in entries.items())
    assert ignored.read_bytes() == b"not a reader record"
    assert not (restored / ignored.relative_to(workspace)).exists()

    backups = tmp_path / "backups"
    first = backups / backup.create_hot_backup(workspace, backup_dir=backups, keep_last=1)["backup_name"]
    added = first / "paper-reader-v1" / "inbox" / "notes" / "keep.txt"
    added.write_bytes(b"user file added after backup")
    second = backups / backup.create_hot_backup(workspace, backup_dir=backups, keep_last=1)["backup_name"]
    newest = backups / backup.create_hot_backup(workspace, backup_dir=backups, keep_last=1)["backup_name"]
    assert not second.exists()
    assert added.read_bytes() == b"user file added after backup"
    assert backup.list_hot_backups(workspace, backup_dir=backups)["count"] == 2
    hot_restore = tmp_path / "hot-restored"
    backup.restore_hot_backup(newest, hot_restore)
    assert all((hot_restore / name).read_bytes() == data for name, data in entries.items())


def test_generic_paper_packs_and_filing_round_trip(tmp_path):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    legacy = _synthetic_paper_library(workspace)
    old = tmp_path / "old-v2"
    backup.transfer(workspace, old)
    pack = (
        b'{"schema":"openmollab.paper-pack/v1","title":"Typography",'
        b'"entries":[{"title":"Line spacing"}]}'
    )
    digest = sha256(pack)
    project_key = sha256("synthetic reading project")
    files = dict(legacy)
    for scope in ("inbox", project_key):
        base = f"paper-reader-v1/{scope}"
        files[f"{base}/packs/{digest}.omlpapers"] = pack
        files[f"{base}/organization.json"] = canonical(
            {"version": 1, "folders": [scope], "groups": [], "papers": {}}
        ).encode()
    for name, payload in files.items():
        path = workspace / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    ignored = workspace / "paper-reader-v1" / "inbox" / "packs" / "not-a-digest.omlpapers"
    ignored.write_bytes(b"outside the allowlist")
    restored_old = tmp_path / "old-restored"
    backup.restore_hot_backup(old, restored_old)
    assert all((restored_old / name).read_bytes() == payload for name, payload in legacy.items())
    assert not (restored_old / "paper-reader-v1" / "inbox" / "organization.json").exists()
    snapshot = tmp_path / "new-v2"
    backup.transfer(workspace, snapshot)
    manifest = json.loads((snapshot / backup.MANIFEST).read_text("utf-8"))
    assert manifest["version"] == 2
    assert {name: value for name, value in manifest["files"].items() if name.startswith("paper-reader-v1/")} == {
        name: sha256(payload) for name, payload in files.items()
    }
    restored = tmp_path / "restored"
    backup.restore_hot_backup(snapshot, restored)
    assert all((restored / name).read_bytes() == payload for name, payload in files.items())
    assert not (restored / ignored.relative_to(workspace)).exists()
    assert ignored.read_bytes() == b"outside the allowlist"


@pytest.mark.parametrize("fault", ["name-hash", "pack-too-large", "organization-too-large", "packs-link", "org-link"])
def test_generic_paper_paths_reject_invalid_source_before_publish(tmp_path, fault):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    scope = workspace / "paper-reader-v1" / "inbox"
    scope.mkdir(parents=True, exist_ok=True)
    sentinel = tmp_path / "sentinel"
    if fault == "org-link":
        sentinel.write_bytes(b"external")
        (scope / "organization.json").symlink_to(sentinel)
    elif fault == "packs-link":
        sentinel.mkdir()
        (sentinel / f"{sha256(b'external')}.omlpapers").write_bytes(b"external")
        (scope / "packs").symlink_to(sentinel, target_is_directory=True)
    elif fault == "organization-too-large":
        (scope / "organization.json").write_bytes(b"x" * (8 * 1024 * 1024 + 1))
    else:
        packs = scope / "packs"
        packs.mkdir()
        payload = b"wrong bytes" if fault == "name-hash" else b"x" * (2 * 1024 * 1024 + 1)
        digest = "0" * 64 if fault == "name-hash" else sha256(payload)
        (packs / f"{digest}.omlpapers").write_bytes(payload)
    target = tmp_path / "failed"
    with pytest.raises(ValueError, match="[Pp]aper-reader"):
        backup.transfer(workspace, target)
    assert not target.exists()


def test_generic_paper_restore_checks_pack_name_even_if_manifest_matches_bytes(tmp_path):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    original = b'{"schema":"openmollab.paper-pack/v1","title":"Original","entries":[]}'
    changed = b'{"schema":"openmollab.paper-pack/v1","title":"Changed","entries":[]}'
    name = f"paper-reader-v1/inbox/packs/{sha256(original)}.omlpapers"
    path = workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(original)
    snapshot = tmp_path / "snapshot"
    backup.transfer(workspace, snapshot)
    (snapshot / name).write_bytes(changed)
    manifest_path = snapshot / backup.MANIFEST
    manifest = json.loads(manifest_path.read_text("utf-8"))
    manifest["files"][name] = sha256(changed)
    manifest_path.write_text(canonical(manifest), encoding="utf-8")
    target = tmp_path / "refused"
    with pytest.raises(ValueError, match="filename checksum mismatch"):
        backup.restore_hot_backup(snapshot, target)
    assert not target.exists()


def test_generic_paper_backup_does_not_truncate_excess_packs(tmp_path):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    packs = workspace / "paper-reader-v1" / "inbox" / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    for number in range(129):
        data = str(number).encode()
        (packs / f"{sha256(data)}.omlpapers").write_bytes(data)
    target = tmp_path / "refused"
    with pytest.raises(ValueError, match="too many paper packs"):
        backup.transfer(workspace, target)
    assert not target.exists()


@pytest.mark.parametrize("artifact", ["pack", "organization"])
def test_generic_paper_restore_rejects_omitted_manifest_member(tmp_path, artifact):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    scope = workspace / "paper-reader-v1" / "inbox"
    payload = b"generic contents"
    name = f"packs/{sha256(payload)}.omlpapers" if artifact == "pack" else "organization.json"
    path = scope / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    snapshot = tmp_path / "snapshot"
    backup.transfer(workspace, snapshot)
    manifest_path = snapshot / backup.MANIFEST
    manifest = json.loads(manifest_path.read_text("utf-8"))
    # Keep another allowlisted file and its checksum so the v2 manifest stays nonempty.
    catalog = "paper-reader-v1/genome-gazing.omlpapers"
    (snapshot / catalog).write_bytes(b"legacy")
    manifest["files"][catalog] = sha256(b"legacy")
    del manifest["files"][path.relative_to(workspace).as_posix()]
    manifest_path.write_text(canonical(manifest), encoding="utf-8")
    target = tmp_path / "refused"
    with pytest.raises(ValueError, match="paper-reader"):
        backup.restore_hot_backup(snapshot, target)
    assert not target.exists()


@pytest.mark.parametrize("fault", ["bytes", "manifest-omission", "missing-file"])
def test_paper_reader_damaged_hot_backup_is_not_listed_or_restored(tmp_path, fault):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    entries = _synthetic_paper_library(workspace)
    backups = tmp_path / "backups"
    snapshot = backups / backup.create_hot_backup(workspace, backup_dir=backups)["backup_name"]
    name = next(name for name in entries if name.endswith("paper.pdf"))
    if fault == "bytes":
        (snapshot / name).write_bytes(b"x" * len(entries[name]))
    elif fault == "manifest-omission":
        path = snapshot / backup.MANIFEST
        manifest = json.loads(path.read_text("utf-8"))
        del manifest["files"][name]
        path.write_text(canonical(manifest), encoding="utf-8")
    else:
        (snapshot / name).unlink()
    assert backup.list_hot_backups(workspace, backup_dir=backups)["count"] == 0
    target = tmp_path / "failed-restore"
    with pytest.raises(ValueError, match="paper-reader|Paper-reader"):
        backup.restore_hot_backup(snapshot, target)
    assert not target.exists()


@pytest.mark.parametrize("fault", ["parent-link", "file-link", "nonregular", "incomplete"])
def test_paper_reader_backup_refuses_invalid_allowlisted_layout(tmp_path, fault):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    entries = _synthetic_paper_library(workspace)
    name = next(name for name in entries if name.endswith("paper.pdf"))
    pdf = workspace / name
    outside = tmp_path / "sentinel"
    if fault == "parent-link":
        pdf.parent.rename(outside)
        pdf.parent.symlink_to(outside, target_is_directory=True)
    else:
        pdf.unlink()
        if fault == "file-link":
            outside.write_bytes(b"external fixture")
            pdf.symlink_to(outside)
        elif fault == "nonregular":
            pdf.mkdir()
    target = tmp_path / "failed-backup"
    with pytest.raises(ValueError, match="[Pp]aper-reader") as failure:
        backup.transfer(workspace, target)
    assert not target.exists()
    if fault == "incomplete":
        assert "Reimport" in str(failure.value)
        assert pdf.parent.relative_to(workspace).as_posix() in str(failure.value)
        assert str(workspace) not in str(failure.value)
    if fault == "parent-link":
        assert (outside / "paper.pdf").read_bytes() == entries[name]
    elif fault == "file-link":
        assert outside.read_bytes() == b"external fixture"


def test_paper_reader_backup_refuses_live_changes(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    with client(workspace, False):
        pass
    entries = _synthetic_paper_library(workspace)
    name = next(name for name in entries if "/inbox/notes/" in name)
    source = workspace / name
    copy = shutil.copyfileobj

    def copy_and_edit(original, target):
        copy(original, target)
        if target.name.endswith(name):
            source.write_bytes(b"x" * len(entries[name]))

    monkeypatch.setattr(shutil, "copyfileobj", copy_and_edit)
    output = tmp_path / "changed-backup"
    with pytest.raises(ValueError, match="changed during backup"):
        backup.transfer(workspace, output)
    assert not output.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_portable_plan_sequence_links_are_remapped_or_marked_unresolved(tmp_path, legacy):
    with client(tmp_path / "source", False) as c:
        pid = project(c)
        plan = ok(c.post(f"{BASE}/projects/{pid}/plans/compose", json={
            "title": "Two distinct sequences with the same display name",
            "steps": [
                {"id": "one", "action": "import_sequence", "params": {
                    "format": "raw", "name": "Same name", "text": "ACGTACGT",
                }},
                {"id": "two", "action": "import_sequence", "params": {
                    "format": "raw", "name": "Same name", "text": "ATGCATGC",
                }},
            ],
        }))
        response = c.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true")
        assert response.status_code == 200, response.text
        payload = json.loads(response.content)
        if legacy:
            payload["payload"].pop("sequence_ids")
            payload["sha256"] = sha256(canonical(payload["payload"]))
    raw = canonical(payload)

    with client(tmp_path / "target", False) as c:
        path = BASE + "/sequence-packages"
        preview = ok(c.post(path + "/preview", content=raw, headers=OCTET))
        if legacy:
            assert any("older archive" in limitation for limitation in preview["limitations"])
        restored_project = ok(c.post(path + "/import", content=raw, headers={
            **OCTET, "X-OpenMolLab-Package-SHA256": preview["package_sha256"],
        }), 201)["project"]["id"]
        endpoint = f"{BASE}/projects/{restored_project}/plans"
        plan_id = ok(c.get(endpoint))["items"][0]["plan_id"]
        restored = ok(c.get(f"{endpoint}/{plan_id}"))
        ids = [entry["sequence_id"] for entry in restored["linked_sequences"]]
        original_ids = [entry["sequence_id"] for entry in plan["linked_sequences"]]
        actual_sha = restored["plan_sha256"]
        assert actual_sha == sha256(canonical({k: v for k, v in restored.items() if k != "plan_sha256"}))
        if legacy:
            assert ids == original_ids and "PORTABLE_PLAN_SEQUENCE_LINKS_UNRESOLVED" in restored["warnings"]
        else:
            assert set(ids).isdisjoint(original_ids)
            assert [step["data"]["records"][0]["id"] for step in restored["steps"]] == ids
            assert "PORTABLE_PLAN_SEQUENCE_LINKS_UNRESOLVED" not in restored["warnings"]
            for restored_id, expected in zip(ids, ("ACGTACGT", "ATGCATGC"), strict=True):
                assert ok(c.get(f"{BASE}/sequences/{restored_id}"))["sequence"] == expected
            response = c.get(f"{endpoint}/{plan_id}/export?format=zip")
            assert response.status_code == 200, response.text
            with zipfile.ZipFile(io.BytesIO(response.content)) as package:
                fasta = [package.read(name) for name in package.namelist() if name.endswith(".fasta")]
                assert len(fasta) == 2
                assert any(b"ACGTACGT" in content for content in fasta)
                assert any(b"ATGCATGC" in content for content in fasta)


def test_gff3_negative_circular_cds_preserves_biological_order_and_phase(tmp_path):
    bases = "ATCCGATTGCTAACG" * 4
    gff = (
        "##gff-version 3\n##sequence-region synthetic 1 60\n"
        "synthetic\tqa\tregion\t1\t60\t.\t+\t.\tID=synthetic;Is_circular=true\n"
        "synthetic\tqa\tCDS\t53\t73\t.\t-\t1\tID=reverse\n"
        f"##FASTA\n>synthetic\n{bases}\n"
    )
    with client(tmp_path, False) as c:
        pid = project(c)
        seq = ok(add(c, pid, format="gff3", text=gff), 201)["records"][0]
        assert seq["topology"] == "circular"
        feature = seq["features"][0]
        intervals = [(seg["start"], seg["end"], seg["strand"]) for seg in feature["segments"]]
        assert intervals == [(0, 13, -1), (52, 60, -1)]
        assert feature["qualifiers"]["codon_start"] == ["2"]
        actual = "".join(str(Seq(bases[start:end]).reverse_complement()) for start, end, _ in intervals)
        assert actual == str(Seq(bases[52:] + bases[:13]).reverse_complement())
        reexport = c.get(f"{BASE}/sequences/{seq['id']}/export?format=gff3")
        assert reexport.status_code == 200
        phases = [line.split("\t")[7] for line in reexport.text.splitlines() if "\tCDS\t" in line]
        assert phases == ["1", "0"]


def test_gff3_overlay_checks_only_selected_contig_against_template_length(tmp_path):
    gff = (
        "##gff-version 3\n##sequence-region selected 1 60\n##sequence-region other 1 200\n"
        "selected\tqa\tgene\t5\t10\t.\t+\t.\tID=selected_gene\n"
        "other\tqa\tgene\t170\t175\t.\t+\t.\tID=other_gene\n"
    )
    with client(tmp_path, False) as c:
        pid = project(c)
        sid = ok(add(c, pid, format="raw", text="ACGT" * 15), 201)["records"][0]["id"]
        updated = ok(c.post(f"{BASE}/sequences/{sid}/features/import-gff3", json={
            "expected_revision": 1, "seqid": "selected", "text": gff,
        }))
        assert len(updated["features"]) == 1
        assert updated["features"][0]["qualifiers"]["standard_name"] == ["selected_gene"]


@pytest.mark.parametrize(
    ("measured", "expected_pairs"),
    [
        ([1015, 920], {(1015, 1100), (920, 1000)}),
        ([1060, 1020], {(1060, 1100), (1020, 1000)}),
    ],
)
def test_gel_chooses_maximum_cardinality_then_minimum_error(tmp_path, measured, expected_pairs):
    def y(bp):
        return (4.0 - math.log10(bp)) / 0.004

    with client(tmp_path, False) as c:
        result = ok(c.post(BASE + "/tools/gel/size", json={
            "markers": [{"y": y(bp), "size_bp": bp} for bp in [2000, 1500, 1000, 500]],
            "samples": [{"y": y(bp), "lane": "sample"} for bp in measured],
            "expected_bands_bp": [1000, 1100],
            "tolerance_percent": 10,
            "calibration_method": "log_linear",
        }))
    lane = result["lane_assessments"][0]
    assert {(match["estimated_bp"], match["expected_bp"]) for match in lane["matched_pairs"]} == expected_pairs
    assert not lane["missing_expected_bands_bp"] and not lane["extra_unexpected_bands"]
    assert lane["lane_status"] == "warn" and "AMBIGUOUS_EXPECTED_MATCH" in result["warnings"]



def test_portable_package_round_trips_additional_sequence_originals(tmp_path):
    gff = (
        "##gff-version 3\n##sequence-region circle 1 12\n"
        "circle\tqa\tgene\t10\t15\t.\t+\t.\tID=wrapped\n"
        "##FASTA\n>circle\nACGTACGTACGT\n"
    )
    snapgene = _build_snapgene_dna("ATGCATGCATGC")
    with client(tmp_path / "source", False) as c:
        pid = project(c)
        original = ok(add(c, pid, format="raw", text="GACCTGAATGCC", topology="circular"), 201)["records"][0]
        embl = c.get(f"{BASE}/sequences/{original['id']}/export?format=embl")
        assert embl.status_code == 200
        ok(add(c, pid, format="embl", text=embl.text), 201)
        ok(add(c, pid, format="gff3", text=gff, topology="circular"), 201)
        ok(add(c, pid, format="snapgene", base64_data=base64.b64encode(snapgene).decode()), 201)
        response = c.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true")
        assert response.status_code == 200, response.text
        package = response.content

    with client(tmp_path / "target", False) as c:
        path = BASE + "/sequence-packages"
        preview = ok(c.post(path + "/preview", content=package, headers=OCTET))
        restored_pid = ok(c.post(path + "/import", content=package, headers={
            **OCTET, "X-OpenMolLab-Package-SHA256": preview["package_sha256"],
        }), 201)["project"]["id"]
        records = ok(c.get(f"{BASE}/projects/{restored_pid}/sequences"))["items"]
        actual = {}
        for record in records:
            sid = record["id"]
            detail = ok(c.get(f"{BASE}/sequences/{sid}"))
            payload = c.get(f"{BASE}/sequences/{sid}/export?format=original")
            assert payload.status_code == 200
            actual[detail["source"]["format"]] = payload.content
        assert actual == {
            "raw": b"GACCTGAATGCC", "embl": embl.content, "gff3": gff.encode(), "snapgene": snapgene,
        }
