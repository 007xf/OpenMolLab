import csv
import gzip
import io
import json
import zipfile
from pathlib import Path

import pytest

from openmollab import fastq_qc, single_cell_qc
from openmollab.mcp_server import MCPServer
from openmollab.storage import ApiError, sha256
from test_backend import BASE, client, ok, project

FASTQ_LEFT = b"@alpha 1:N:0:AAA\nACGT\n+alpha\n!5?I\n@beta/1\nNG\n+\n5I\n"
FASTQ_RIGHT = b"@alpha 2:N:0:AAA\nTA\n+\nII\n@beta/2\nAC\n+\n?5\n"
MATRIX = b"%%MatrixMarket matrix coordinate integer general\n% fixture\n4 3 6\n1 1 5\n2 1 2\n3 1 6\n2 2 7\n4 2 1\n4 3 0\n"
FEATURES = b"id1\tMT-FX\tGene Expression\nid2\tACTB\tGene Expression\nid3\tMT-AB\tAntibody Capture\nid4\tOTHER\tGene Expression\n"
BARCODES = b"cell-01\ncell-02\ncell-03\n"


def put(tmp_path: Path, filename: str, content: bytes) -> Path:
    path = tmp_path / filename
    path.write_bytes(content)
    return path


def test_fastq_phred_pair_and_cycle_math(tmp_path):
    left = put(tmp_path, "read1.fastq", FASTQ_LEFT)
    right_raw = gzip.compress(FASTQ_RIGHT, mtime=0)
    right = put(tmp_path, "read2.fastq.gz", right_raw)
    result = fastq_qc.analyze(left, right, max_profile_cycles=2)
    r1, r2 = result["reads"]
    assert result["combined"] == {"read_count": 4, "base_count": 10}
    assert r1["base_counts"] == {"A": 1, "C": 1, "G": 2, "T": 1, "N": 1}
    assert r1["quality_histogram"] == {"0": 1, "20": 2, "30": 1, "40": 2}
    assert r1["gc_fraction_of_acgt"] == .6
    assert r1["q20_fraction"] == 5/6 and r1["q30_fraction"] == .5
    assert r2["mean_phred"] == 32.5
    assert r1["cycles"] == [{"cycle": 1, "base_count": 2, "mean_phred": 10, "q30_fraction": 0},
                            {"cycle": 2, "base_count": 2, "mean_phred": 30, "q30_fraction": .5}]
    assert result["warnings"] == ["CYCLE_PROFILE_TRUNCATED"]
    assert result["sources"][1]["sha256"] == sha256(right_raw)


@pytest.mark.parametrize("bad", [b"@read\nA\n+\n", b"@read\nX\n+\nI\n", b"@read\nA\n+\nII\n"])
def test_unusable_fastq_refused(tmp_path, bad):
    with pytest.raises(ApiError, match=".+"):
        fastq_qc.analyze(put(tmp_path, "reads.fq", bad))


def test_wrapped_phred64_and_corrupt_gzip(tmp_path):
    data = b"@fixture\r\nAC\r\nGT\r\n+fixture\r\n@@\r\nTT"
    assert fastq_qc.analyze(put(tmp_path, "wrapped.fastq", data), phred_offset=64)["reads"][0]["mean_phred"] == 10
    corrupted = put(tmp_path, "truncated.fastq.gz", gzip.compress(data)[:-5])
    with pytest.raises(ApiError, match="gzip"):
        fastq_qc.analyze(corrupted)


def test_pair_mismatch_fails_without_export(tmp_path):
    a = put(tmp_path, "left.fq", FASTQ_LEFT)
    b = put(tmp_path, "right.fq", FASTQ_RIGHT.replace(b"alpha", b"other"))
    folder = tmp_path/"exports"
    server = MCPServer(tmp_path/"workspace")
    with pytest.raises(ApiError, match="Mate IDs"):
        server.call_tool("analyze_fastq_qc", {"input_file": str(a), "mate_file": str(b), "out_dir": str(folder)})
    assert not folder.exists() and not server.root.exists()


def test_matrix_counts_and_expression_specific_mito(tmp_path):
    data = single_cell_qc.bundle(gzip.compress(MATRIX, mtime=0), FEATURES, BARCODES)
    out = single_cell_qc.analyze(data, mitochondrial_prefix="MT-")
    assert out["summary"]["total_counts"] == 21 and out["summary"]["zero_count_cells"] == 1
    assert out["summary"]["nonzero_count"] == 5 and out["summary"]["mitochondrial_features"] == 1
    a, b, c = out["cells"]
    assert a["barcode"] == "cell-01" and a["detected_features"] == 3
    assert a["mitochondrial_pct"] == pytest.approx(100*5/7)
    assert b["mitochondrial_pct"] == 0 and c["mitochondrial_pct"] is None
    assert [x["detected_cells"] for x in out["features"]] == [1, 2, 1, 1]
    swapped = MATRIX.replace(b"4 3 6", b"3 4 6").replace(b"2 1 2", b"1 2 2").replace(
        b"3 1 6", b"1 3 6").replace(b"4 2 1", b"2 4 1").replace(b"4 3 0", b"3 4 0")
    other = single_cell_qc.analyze(swapped, features=FEATURES, barcodes=BARCODES,
                                   orientation="cells_by_features", mitochondrial_prefix="MT-")
    assert other["cells"] == out["cells"] and other["features"] == out["features"]


@pytest.mark.parametrize("bad", [
    MATRIX.replace(b"4 3 0", b"4 7 0"),
    MATRIX.replace(b"4 3 0", b"4 2 0"),
    MATRIX.replace(b"4 3 6", b"4 3 7"),
    MATRIX.replace(b"4 3 6", b"4 3 5"),
    MATRIX.replace(b"integer", b"real"),
])
def test_invalid_matrix_rejected(bad):
    with pytest.raises(ApiError, match=".+"):
        single_cell_qc.analyze(bad)


def test_label_count_and_prefix_rules():
    with pytest.raises(ApiError, match="labels disagrees"):
        single_cell_qc.analyze(MATRIX, features=b"one\n")
    with pytest.raises(ApiError, match="requires feature labels"):
        single_cell_qc.analyze(MATRIX, mitochondrial_prefix="mt-")
    out = single_cell_qc.analyze(MATRIX)
    assert out["warnings"] == ["UNLABELED_AXES_USE_ONE_BASED_INDICES"]
    assert out["cells"][2]["total_counts"] == 0 and out["cells"][2]["barcode"] is None


@pytest.mark.parametrize("kind", ["fastq_qc", "single_cell_qc"])
def test_omics_archives_can_reexport_results_and_recover_input(tmp_path, kind):
    if kind == "fastq_qc":
        tool = "analyze_fastq_qc"
        f = put(tmp_path, "reads.fastq", FASTQ_LEFT)
        extra = {}
    else:
        tool = "analyze_single_cell_qc"
        f = put(tmp_path, "matrix.mtx", MATRIX)
        extra = {"features_file": str(put(tmp_path, "features.tsv", FEATURES)),
                 "barcodes_file": str(put(tmp_path, "barcodes.tsv", BARCODE_TEST)), "mitochondrial_prefix": "MT-"}
    folder = tmp_path/"result"
    with client(tmp_path, False) as c:
        pid = project(c)
        api = f"{BASE}/projects/{pid}"
        srv = MCPServer(tmp_path)
        args = {"project_id": pid, "input_file": str(f), **extra}
        result = srv.call_tool(tool, {**args, "out_dir": str(folder)})
        receipt = result["archive"]
        retry = srv.call_tool(tool, args)
        assert retry["archive"]["id"] == receipt["id"]
        assert ok(c.get(api+"/evidence-runs"))["total"] == 1
        report = json.loads((folder/"report.json").read_bytes())
        assert report == retry["analysis"]
        raw = c.get(receipt["artifacts"]["input"]).content
        if kind == "fastq_qc":
            assert json.loads(raw)["sources"][0]["sha256"] == sha256(FASTQ_LEFT)
        else:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                assert zf.read("matrix.mtx") == MATRIX and zf.read("barcodes.tsv") == BARCODE_TEST
            with (folder/"cells.csv").open() as table:
                assert next(csv.DictReader(table))["barcode"] == "'=fixture"
        payload = c.get(api+"/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        check = ok(c.post(f"{BASE}/sequence-packages/preview", content=payload, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = check["package_sha256"]
        recovered = ok(c.post(f"{BASE}/sequence-packages/import", content=payload, headers=headers), 201)
        existing = ok(c.get(f"{BASE}/projects/{recovered['project']['id']}/evidence-runs"))
        archived = existing["items"][0]
        assert archived["kind"] == kind and archived["result_sha256"] == receipt["result_sha256"]
        assert c.get(archived["artifacts"]["input"]).content == raw
        replay = tmp_path/"result-restored"
        srv.call_tool("get_measurement_evidence", {"project_id": archived["project_id"], "run_id": archived["id"],
                                                  "output_report_dir": str(replay)})
        assert {p.name: p.read_bytes() for p in replay.iterdir()} == {p.name: p.read_bytes() for p in folder.iterdir()}


BARCODE_TEST = b"=fixture\ncell-02\ncell-03\n"
