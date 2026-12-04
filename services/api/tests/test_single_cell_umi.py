"""Synthetic 3'-style barcode/UMI pairs and independently expected gene counts."""
from __future__ import annotations

import base64
import gzip
import io
import json
import random
import sqlite3
from contextlib import closing
from hashlib import sha256
from itertools import product
from pathlib import Path
from zipfile import ZipFile

import pytest

from openmollab import (
    evidence_runs,
    single_cell_auto,
    single_cell_droplets,
    single_cell_qc,
    single_cell_umi,
)
from openmollab.backup import transfer
from openmollab.mcp_server import MCPServer
from openmollab.storage import ApiError, canonical
from test_backend import BASE, client, ok, project


def make_fixture(folder: Path) -> tuple[Path, Path, Path, Path, Path]:
    folder.mkdir(exist_ok=True)
    rng = random.Random(2199)
    a = "".join(rng.choices("ACGT", k=920))
    b = "".join(rng.choices("ACGT", k=480)) + a[480:660] + "".join(rng.choices("ACGT", k=290))
    ref = folder / "transcripts.fa"
    ref.write_text(f">synA1 description\n{a}\n>synA2\n{a}\n>synB1\n{b}\n")
    info = folder / "transcripts.tsv.gz"
    info.write_bytes(gzip.compress(b"transcript_id\tgene_id\tgene_name\nsynA1\tA\tAlpha\nsynA2\tA\tAlpha\nsynB1\tB\tBeta\n", mtime=0))
    whitelist = folder / "whitelist.txt"
    whitelist.write_bytes(b"TGCA\nACGT\nCCCC\n")
    records = [
        ("ACGTAAAA", a[80:200]),
        ("ACGTAAAA", a[80:200]),
        ("ACGTAAAC", a[80:200]),
        ("ACGTAAAA", b[100:220]),
        ("TGCAAAAC", b[100:220]),
        ("GGGGAAAC", b[100:220]),
        ("ACGTCAAC", a[500:620]),
        ("ACGTCAAC", "N" * 120),
        ("NCGTCAAC", b[100:220]),
        ("ACGTCAAA", b[100:220]),
        ("ACG", b[100:220]),
    ]
    read1, read2 = folder / "reads1.fq", folder / "reads2.fastq.gz"
    with read1.open("w") as stream:
        for i, (tags, _) in enumerate(records, 1):
            stream.write(f"@read{i}/1\n{tags}\n+\n{('!' if i == 10 else 'I') * len(tags)}\n")
    contents = "".join(f"@read{i}/2\n{cdna}\n+\n{'I' * len(cdna)}\n" for i, (_, cdna) in enumerate(records, 1))
    read2.write_bytes(gzip.compress(contents.encode(), mtime=0))
    return read1, read2, ref, info, whitelist


def analyze(paths, destination, **options):
    destination.mkdir()
    return single_cell_umi.analyze(*paths, destination, barcode_length=4, umi_length=4, **options)


def test_molecule_counts_and_multiplexed_mate_selection(tmp_path):
    inputs = make_fixture(tmp_path)
    target = tmp_path / "matrix"
    report = analyze(inputs, target)
    assert report["status"] == "umi_count_complete"
    assert report["summary"] == {
        "read_pairs": 11, "assigned_read_pairs": 5, "distinct_umis": 4, "duplicate_read_pairs": 1,
        "feature_count": 2, "barcode_count": 2, "nonzero_entries": 3, "whitelist_barcodes": 3,
        "read_pair_statuses": {
            "assigned_same_gene_isoforms": 3, "assigned_unique": 2, "unknown_barcode": 1,
            "ambiguous_cdna": 1, "unmapped_cdna": 1, "ambiguous_tags": 1, "low_quality_tags": 1,
            "short_read1": 1,
        },
        "built_in_qc_import_eligible": True,
    }
    assert [item["sha256"] for item in report["sources"]] == [sha256(path.read_bytes()).hexdigest() for path in inputs]
    assert [item["format"] for item in report["sources"]] == ["fastq", "fastq.gz", "fasta", "tsv.gz", "txt"]
    paths = {path.name: path.read_bytes() for path in target.iterdir()}
    assert set(paths) == {"matrix.mtx.gz", "features.tsv.gz", "barcodes.tsv.gz", "matrix.zip"}
    for name, data in paths.items():
        assert report["matrix"][name] == {"filename": name, "bytes": len(data), "sha256": sha256(data).hexdigest()}
    assert gzip.decompress(paths["matrix.mtx.gz"]) == b"%%MatrixMarket matrix coordinate integer general\n2 2 3\n1 1 2\n2 1 1\n2 2 1\n"
    assert gzip.decompress(paths["features.tsv.gz"]) == b"A\tAlpha\tGene Expression\nB\tBeta\tGene Expression\n"
    assert gzip.decompress(paths["barcodes.tsv.gz"]) == b"ACGT\nTGCA\n"
    with ZipFile(target / "matrix.zip") as mex:
        assert {member: mex.read(member) for member in mex.namelist()} == {k: v for k, v in paths.items() if k.endswith(".gz")}
    qc, counts = single_cell_qc.analyze_with_counts(paths["matrix.zip"])
    assert qc["summary"]["total_counts"] == 4
    assert counts.toarray().tolist() == [[2, 1], [0, 1]]  # app imports as cell × feature
    assert analyze(inputs, tmp_path / "equivalent") == report


def test_no_passing_reads_is_valid_empty_mex_partial(tmp_path):
    inputs = make_fixture(tmp_path)
    target = tmp_path / "matrix"
    result = analyze(inputs, target, min_tag_phred=60)
    assert result["status"] == "partial_analysis"
    assert result["warnings"] == ["NO_PASSING_UMIS"]
    assert result["summary"]["distinct_umis"] == 0 and not result["summary"]["built_in_qc_import_eligible"]
    assert gzip.decompress((target / "barcodes.tsv.gz").read_bytes()) == b""
    assert gzip.decompress((target / "matrix.mtx.gz").read_bytes()).splitlines()[1] == b"2 0 0"
    # Empty observed barcodes remain an honest export, while built-in QC has a nonempty-axis requirement.
    with pytest.raises(ApiError, match="matrix entries"):
        single_cell_qc.analyze((target / "matrix.zip").read_bytes())


def test_large_matrix_import_limit_does_not_discard_umi_outputs(tmp_path, monkeypatch):
    inputs = make_fixture(tmp_path)
    monkeypatch.setattr(single_cell_qc, "MAX_COUNT", 1)
    target = tmp_path / "matrix"
    result = analyze(inputs, target)
    assert result["status"] == "umi_count_complete"
    assert result["warnings"] == ["MEX_EXCEEDS_BUILT_IN_QC_IMPORT_LIMIT"]
    assert not result["summary"]["built_in_qc_import_eligible"]
    assert (target / "matrix.zip").is_file()


def test_qc_eligibility_counts_all_expanded_mex_members(tmp_path, monkeypatch):
    inputs = make_fixture(tmp_path)
    monkeypatch.setattr(single_cell_qc, "MAX_UNCOMPRESSED", 100)
    result = analyze(inputs, tmp_path / "matrix")
    assert result["status"] == "umi_count_complete"
    assert not result["summary"]["built_in_qc_import_eligible"]


@pytest.mark.parametrize("wrong", ["mate_id", "mate_role", "length", "corrupt_gzip", "metadata"])
def test_bad_sources_fail_before_output_publication(tmp_path, wrong):
    inputs = make_fixture(tmp_path)
    read1, read2, _, mapping, _ = inputs
    if wrong == "metadata":
        mapping.write_bytes(gzip.compress(b"synA1\tA\nsynA2\tA\n", mtime=0))
    elif wrong == "corrupt_gzip":
        read2.write_bytes(read2.read_bytes()[:-8])
    elif wrong == "mate_id":
        read1.write_bytes(read1.read_bytes().replace(b"@read10/1", b"@wrong/1"))
    elif wrong == "mate_role":
        read1.write_bytes(read1.read_bytes().replace(b"@read10/1", b"@read10/2"))
    else:
        read1.write_bytes(b"\n".join(read1.read_bytes().splitlines()[:-4]) + b"\n")
    target = tmp_path / "matrix"
    with pytest.raises(ApiError, match="Read IDs|gzip|appear once"):
        analyze(inputs, target)
    assert not list(target.iterdir())


def test_ref_and_whitelist_gzip_and_strand_are_explicit(tmp_path):
    read1, read2, ref, mapping, whitelist = make_fixture(tmp_path)
    for path in (ref, whitelist):
        path.write_bytes(gzip.compress(path.read_bytes(), mtime=0))
    good = analyze((read1, read2, ref, mapping, whitelist), tmp_path / "sense", strand="forward")
    assert good["summary"]["assigned_read_pairs"] == 5
    opposite = analyze((read1, read2, ref, mapping, whitelist), tmp_path / "opposite", strand="reverse")
    assert opposite["summary"]["read_pair_statuses"]["wrong_strand"] == 6
    assert opposite["status"] == "partial_analysis"


def droplet_fixture(folder: Path) -> tuple[Path, Path, Path, Path, Path]:
    read1, read2, ref, mapping, whitelist = make_fixture(folder)
    lines = ref.read_text().splitlines()
    gene_a, gene_b = lines[1][80:200], lines[5][100:220]
    whitelist.write_text("ACGT\nTGCA\nCCCA\nCCTC\nGGGG\nTTTT\nAGGT\n")
    umis = ["".join(x) for x in product("ACGT", repeat=4)]
    rows = []
    for barcode, a, b in (("ACGT", 7, 4), ("TGCA", 4, 4), ("CCCA", 0, 4), ("CCTC", 0, 4),
                          ("GGGG", 0, 4), ("TTTT", 5, 0)):
        for cdna, count in ((gene_a, a), (gene_b, b)):
            rows.extend((barcode + umi, "IIIIIIII", cdna) for umi in umis[:count])
    rows.extend((
        ("ACGA" + umis[7], "III!IIII", gene_a),  # a unique Q0 mismatch adds a distinct molecule
        ("ACGA" + umis[0], "III5IIII", gene_a),  # Q20 mismatch reaches but does not add to exact UMI
        ("ACGA" + umis[8], "IIIIIIII", gene_a),
        ("ATGT" + umis[9], "I!IIIIII", gene_a),  # equally close to ACGT and AGGT
        ("ACGA" + umis[8], "!II!IIII", gene_a),
        ("ACGA" + umis[8], "III!III!", gene_a),
        ("ACGT" + umis[8], "III!IIII", gene_a),
    ))
    read1.write_text("".join(f"@r{i}/1\n{tags}\n+\n{quality}\n" for i, (tags, quality, _) in enumerate(rows)))
    read2.write_bytes(gzip.compress("".join(f"@r{i}/2\n{cdna}\n+\n{'I' * len(cdna)}\n"
                                           for i, (_, _, cdna) in enumerate(rows)).encode(), mtime=0))
    return read1, read2, ref, mapping, whitelist


def test_barcode_correction_calling_and_ambient_keep_raw_and_export_derived_mex(tmp_path):
    inputs = droplet_fixture(tmp_path)
    target = tmp_path / "matrix"
    opts = {"barcode_correction": "hamming1", "cell_min_umis": 8, "ambient_fraction": .25, "background_max_umis": 4}
    analysis = analyze(inputs, target, **opts)
    assert analysis["analysis_version"] == "single_cell_umi_v2" and analysis["warnings"] == []
    assert analysis["status"] == "umi_count_complete"
    assert all(analysis["analysis_options"][key] == value for key, value in opts.items())
    assert analysis["barcode_correction"] == {
        "method": "unique_whitelist_hamming1", "max_mismatch_phred": 20,
        "exact_barcode_pairs": 36, "corrected_barcode_pairs": 2, "corrected_assigned_read_pairs": 2,
        "ambiguous_neighbor_pairs": 1, "high_quality_mismatch_pairs": 1,
    }
    assert analysis["summary"]["distinct_umis"] == 37 and analysis["summary"]["duplicate_read_pairs"] == 1
    assert analysis["summary"]["read_pair_statuses"]["low_quality_tags"] == 3
    assert analysis["cell_calling"] == {
        "method": "minimum_umi_count", "cell_min_umis": 8, "status": "complete", "called_barcodes": 2,
        "called_umis": 20, "excluded_barcodes": 4, "excluded_umis": 17,
    }
    assert analysis["ambient_correction"] == {
        "method": "fixed_fraction_pooled_low_umi_droplets", "fraction": .25, "background_max_umis": 4,
        "min_background_barcodes": 3, "min_background_umis": 10, "background_barcodes": 3, "background_umis": 12,
        "status": "complete", "target_removed_umis": 5, "removed_umis": 5, "remaining_umis": 15,
    }
    raw_path = target / "matrix.zip"
    _, raw = single_cell_qc.analyze_with_counts(raw_path.read_bytes())
    assert raw.toarray().tolist() == [[8, 4], [0, 4], [0, 4], [0, 4], [4, 4], [5, 0]]
    bundle = (target / "droplet-analysis.zip").read_bytes()
    assert analysis["derived_outputs"] == {
        "droplet-analysis.zip": {"filename": "droplet-analysis.zip", "bytes": len(bundle), "sha256": sha256(bundle).hexdigest()},
    }
    with ZipFile(io.BytesIO(bundle)) as archive:
        assert set(archive.namelist()) == {"cell-calls.csv", "called-matrix.zip", "ambient-profile.csv", "corrected-matrix.zip"}
        assert archive.read("ambient-profile.csv") == b"gene_id,ambient_umis,ambient_proportion\nB,12,1\n"
        assert archive.read("cell-calls.csv").splitlines()[1:] == [
            b"ACGT,12,called_cell,3", b"CCCA,4,background_candidate,", b"CCTC,4,background_candidate,",
            b"GGGG,4,background_candidate,", b"TGCA,8,called_cell,2", b"TTTT,5,below_cell_threshold,",
        ]
        _, called = single_cell_qc.analyze_with_counts(archive.read("called-matrix.zip"))
        _, corrected = single_cell_qc.analyze_with_counts(archive.read("corrected-matrix.zip"))
        assert called.toarray().tolist() == [[8, 4], [4, 4]]
        assert corrected.toarray().tolist() == [[8, 1], [4, 2]]
    equivalent = tmp_path / "equivalent"
    assert analyze(inputs, equivalent, **opts) == analysis
    assert (equivalent / "droplet-analysis.zip").read_bytes() == bundle


@pytest.mark.parametrize(("threshold", "outcome", "warning"), [
    (8, "insufficient_background", "INSUFFICIENT_AMBIENT_BACKGROUND"), (100, "no_called_cells", "NO_CALLED_CELLS"),
])
def test_ambient_skips_preserve_observed_and_called_results(tmp_path, threshold, outcome, warning):
    inputs = droplet_fixture(tmp_path)
    baseline = analyze(inputs, tmp_path / "raw")
    target = tmp_path / "matrix"
    report = analyze(inputs, target, cell_min_umis=threshold, ambient_fraction=.25, background_max_umis=4,
                     min_background_barcodes=4)
    assert report["matrix"] == baseline["matrix"]
    assert report["status"] == "partial_analysis" and report["warnings"] == [warning]
    assert report["ambient_correction"]["status"] == outcome
    with ZipFile(target / "droplet-analysis.zip") as archive:
        assert set(archive.namelist()) == {"cell-calls.csv", "called-matrix.zip"}
        if threshold == 100:
            with ZipFile(io.BytesIO(archive.read("called-matrix.zip"))) as called:
                assert gzip.decompress(called.read("matrix.mtx.gz")).splitlines()[1] == b"2 0 0"


def test_auto_cell_calls_and_control_derived_ambient_fraction(tmp_path):
    inputs = droplet_fixture(tmp_path)
    target = tmp_path / "auto"
    opts = {"barcode_correction": "hamming1", "auto_cell_calling": True, "auto_ambient": True,
            "ambient_marker_genes": ("B",), "background_max_umis": 4}
    report = analyze(inputs, target, **opts)
    assert report["analysis_version"] == "single_cell_umi_v3"
    assert report["status"] == "umi_count_complete"
    assert report["summary"]["distinct_umis"] == 37
    assert report["cell_calling"]["method"] == "barcode_rank_depth_gap"
    assert report["cell_calling"]["cell_min_umis"] == 8
    assert report["cell_calling"]["called_barcodes"] == 2
    assert report["cell_calling"]["called_umis"] == 20
    ambient = report["ambient_correction"]
    assert ambient["background_selection"] == "explicit_cutoff"
    assert ambient["fraction"] == pytest.approx((8 / 20) / (12 / 12))
    estimate = ambient["fraction_estimation"]
    assert estimate["background_marker_umis"] == 12 and estimate["called_marker_umis"] == 8
    assert estimate["approx_sampling_interval_95"][0] < .4 < estimate["approx_sampling_interval_95"][1]
    assert ambient["removed_umis"] == 7 and ambient["remaining_umis"] == 13
    with ZipFile(target / "droplet-analysis.zip") as bundle:
        _, corrected = single_cell_qc.analyze_with_counts(bundle.read("corrected-matrix.zip"))
    assert corrected.toarray().tolist() == [[8, 0], [4, 1]]
    repeated = tmp_path / "auto-repeat"
    assert analyze(inputs, repeated, **opts) == report
    assert (repeated / "droplet-analysis.zip").read_bytes() == (target / "droplet-analysis.zip").read_bytes()


@pytest.mark.parametrize(
    ("opts", "status", "bg_selector"),
    [
        ({"background_max_umis": 4}, "missing_negative_markers", "explicit_cutoff"),
        ({"ambient_marker_genes": ("A",), "background_max_umis": 4}, "insufficient_marker_background", "explicit_cutoff"),
        ({"ambient_marker_genes": ("B",)}, "estimate_outside_supported_range", "auto_lower_depth_group"),
        ({"ambient_marker_genes": ("B",), "background_max_umis": 8}, "background_overlaps_called_cells", "explicit_cutoff"),
    ],
)
def test_auto_ambient_abstains_when_controls_or_background_fail(tmp_path, opts, status, bg_selector):
    target = tmp_path / "auto"
    report = analyze(droplet_fixture(tmp_path), target, auto_ambient=True, barcode_correction="hamming1", **opts)
    assert report["status"] == "partial_analysis" and report["cell_calling"]["called_barcodes"] == 2
    assert report["analysis_options"]["auto_cell_calling"] is True
    assert report["ambient_correction"]["status"] == status
    assert report["ambient_correction"]["background_selection"] == bg_selector
    with ZipFile(target / "droplet-analysis.zip") as bundle:
        assert set(bundle.namelist()) == {"cell-calls.csv", "called-matrix.zip"}


def test_explicit_cell_threshold_can_use_automatic_ambient_with_default_background(tmp_path):
    target = tmp_path / "auto"
    report = analyze(droplet_fixture(tmp_path), target, barcode_correction="hamming1", cell_min_umis=8,
                     auto_ambient=True, ambient_marker_genes=("B",))
    assert report["status"] == "umi_count_complete"
    assert not report["analysis_options"].get("auto_cell_calling")
    assert report["ambient_correction"]["background_selection"] == "half_explicit_cell_cutoff"
    assert report["ambient_correction"]["background_max_umis"] == 4


@pytest.mark.parametrize(
    ("depths", "reason"),
    [
        ([1, 2, 8, 12], "insufficient_observed_barcodes"),
        ([4, 4, 4, 5, 6, 7, 8], "no_supported_depth_gap"),
        ([4, 4, 4, 8, 8, 8, 16, 16, 16], "competing_depth_gaps"),
    ],
)
def test_auto_cell_call_has_an_explicit_unresolved_state(depths, reason):
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE droplet_depths(depth INTEGER NOT NULL)")
        db.executemany("INSERT INTO droplet_depths VALUES (?)", ((depth,) for depth in depths))
        threshold, quality = single_cell_auto.depth_separation(db, len(depths))
    assert threshold is None and quality["status"] == "unresolved_depth_modes" and quality["reason"] == reason


def test_auto_cell_call_preserves_raw_when_the_rank_profile_is_unresolved(tmp_path):
    inputs = make_fixture(tmp_path)
    target = tmp_path / "auto"
    report = analyze(inputs, target, auto_cell_calling=True)
    assert report["status"] == "partial_analysis" and report["warnings"] == ["AUTO_CELL_CALLING_UNRESOLVED"]
    assert report["matrix"] == analyze(inputs, tmp_path / "raw")["matrix"]
    with ZipFile(target / "droplet-analysis.zip") as bundle:
        assert set(bundle.namelist()) == {"cell-calls.csv", "called-matrix.zip"}
        assert b"cell_call_unresolved" in bundle.read("cell-calls.csv")
        with ZipFile(io.BytesIO(bundle.read("called-matrix.zip"))) as called:
            assert gzip.decompress(called.read("matrix.mtx.gz")).splitlines()[1] == b"2 0 0"


@pytest.mark.parametrize("options", [
    {"auto_cell_calling": True, "cell_min_umis": 8},
    {"auto_ambient": True, "ambient_fraction": .2},
    {"ambient_marker_genes": ("B",)},
    {"auto_ambient": True, "ambient_marker_genes": ("B", "B")},
    {"auto_ambient": True, "ambient_marker_genes": ("unknown",)},
    {"expected_doublet_rate": .09},
    {"detect_doublets": True, "expected_doublet_rate": .5},
    {"doublet_seed": 7},
])
def test_auto_droplet_conflicts_fail_before_export(tmp_path, options):
    target = tmp_path / "auto"
    with pytest.raises(ApiError) as exc:
        analyze(droplet_fixture(tmp_path), target, **options)
    assert exc.value.code == "INVALID_SINGLE_CELL_UMI"
    assert not list(target.iterdir())


def test_ambient_integer_rounding_is_stable_and_does_not_redistribute_unsupported_counts():
    # One UMI to remove across two equally abundant genes: sorted ordinal breaks the rounding tie.
    assert single_cell_droplets.ambient_allocation([(2, 9, 4), (1, 9, 4)], 1, 8) == [(2, 9), (1, 8)]
    # Most expected ambient counts are in an unobserved gene. Only the supported integer is removed.
    assert single_cell_droplets.ambient_allocation([(1, 9, 2), (2, 1, 8)], 5, 10) == [(1, 8), (2, 0)]
    assert single_cell_droplets.ambient_allocation([(1, 9, 2)], 3, 10) == [(1, 9)]


@pytest.mark.parametrize("opts", [
    {"cell_min_umis": 0}, {"ambient_fraction": .2}, {"cell_min_umis": 8, "background_max_umis": 4},
    {"cell_min_umis": 8, "ambient_fraction": .2, "background_max_umis": 8},
    {"cell_min_umis": 8, "ambient_fraction": .51, "background_max_umis": 4},
    {"cell_min_umis": 8, "ambient_fraction": float("nan"), "background_max_umis": 4},
    {"max_correction_phred": 15}, {"barcode_correction": "hamming1", "max_correction_phred": -1},
])
def test_invalid_droplet_parameters_fail_before_publication(tmp_path, opts):
    target = tmp_path / "matrix"
    with pytest.raises(ApiError) as failed:
        analyze(make_fixture(tmp_path), target, **opts)
    assert failed.value.code == "INVALID_SINGLE_CELL_UMI"
    assert not list(target.iterdir())


def test_droplet_artifact_portable_and_backup_restore_fail_closed(tmp_path):
    workspace = tmp_path / "workspace"
    bridge = MCPServer(workspace)
    keys = ("input_file", "mate_file", "transcriptome_file", "transcript_map_file", "barcode_whitelist_file")
    inputs = dict(zip(keys, map(str, droplet_fixture(tmp_path / "inputs")), strict=True))
    source = tmp_path / "export"
    with client(workspace, False) as http:
        project_id = project(http)
        run = bridge.call_tool("count_single_cell_umis", {
            **inputs, "project_id": project_id, "out_dir": str(source), "barcode_length": 4, "umi_length": 4,
            "barcode_correction": "hamming1", "cell_min_umis": 8, "ambient_fraction": .25, "background_max_umis": 4,
        })["archive"]
        artifacts = {path.name: path.read_bytes() for path in source.iterdir()}
        attachment_url = run["artifacts"]["droplet_analysis"]
        derived = http.get(attachment_url)
        assert derived.status_code == 200 and derived.content == artifacts["droplet-analysis.zip"]
        assert http.get(run["artifacts"]["matrix"]).content == artifacts["matrix.zip"]
        package = http.get(f"{BASE}/projects/{project_id}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview_url = f"{BASE}/sequence-packages/preview"
        for corrupt in (False, True):
            broken = json.loads(package)
            frozen = broken["payload"]["archive"]["runs"][0]
            if corrupt:
                frozen["droplet_analysis"]["data"] = base64.b64encode(b"!" + derived.content[1:]).decode()
            else:
                del frozen["droplet_analysis"]
            broken["sha256"] = sha256(canonical(broken["payload"]).encode()).hexdigest()
            assert http.post(preview_url, content=canonical(broken), headers=headers).status_code == 422
        preview = ok(http.post(preview_url, content=package, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        copied = ok(http.post(f"{BASE}/sequence-packages/import", content=package, headers=headers), 201)["project"]["id"]
        copied_run = ok(http.get(f"{BASE}/projects/{copied}/evidence-runs"))["items"][0]
        imported = tmp_path / "portable"
        bridge.call_tool("get_measurement_evidence", {"project_id": copied, "run_id": copied_run["id"],
                                                      "output_report_dir": str(imported)})
        assert {path.name: path.read_bytes() for path in imported.iterdir()} == artifacts

        saved_blob = workspace / "blobs" / sha256(derived.content).hexdigest()
        saved_blob.unlink()
        assert http.get(attachment_url).status_code == 409
        failed_export = tmp_path / "failed-export"
        with pytest.raises(ApiError, match="Archived content is unavailable"):
            bridge.call_tool("get_measurement_evidence", {"project_id": project_id, "run_id": run["id"],
                                                          "output_report_dir": str(failed_export)})
        assert not failed_export.exists()
        saved_blob.write_bytes(b"!" + derived.content[1:])
        assert http.get(attachment_url).status_code == 409
        assert http.get(run["artifacts"]["matrix"]).content == artifacts["matrix.zip"]
        failed = tmp_path / "failed-backup"
        with pytest.raises(ValueError, match="Checksum mismatch"):
            transfer(workspace, failed)
        assert not failed.exists()
        saved_blob.write_bytes(derived.content)
        dest = tmp_path / "backup"
        restored = tmp_path / "restored"
        transfer(workspace, dest)
        transfer(dest, restored, restoring=True)
        restored_out = tmp_path / "restored-export"
        MCPServer(restored).call_tool("get_measurement_evidence", {"project_id": project_id, "run_id": run["id"],
                                                                  "output_report_dir": str(restored_out)})
        assert {path.name: path.read_bytes() for path in restored_out.iterdir()} == artifacts


def test_checksum_alone_does_not_validate_malformed_droplet_zip():
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("cell-calls.csv", "barcode,observed_umis,classification,ambient_removed_umis\n")
    raw = buffer.getvalue()
    name = "droplet-analysis.zip"
    descriptor = {"filename": name, "sha256": sha256(raw).hexdigest(), "bytes": len(raw)}
    report = {"cell_calling": {"status": "complete"}, "derived_outputs": {name: descriptor}}
    with pytest.raises(ValueError, match="unexpected members"):
        evidence_runs.validate_droplet_archive(report, raw, evidence_runs.DropletDescriptor.model_validate(descriptor))
    with pytest.raises(ValueError, match="frozen result disagree"):
        evidence_runs.validate_droplet_archive({"cell_calling": {"status": "complete"}}, None, None)
