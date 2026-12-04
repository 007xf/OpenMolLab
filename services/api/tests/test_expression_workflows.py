"""Verify that portable RNA-seq and expression analyses re-export exact files."""
import base64
import csv
import io
import json
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pysam
import pytest

from openmollab import rna_index
from openmollab.mcp_server import MCPServer
from openmollab.storage import canonical
from test_backend import BASE, client, ok, project
from test_rna_seq import make_fixture
from test_single_cell_de import fixture_inputs
from test_single_cell_umi import make_fixture as umi_fixture


@pytest.mark.parametrize("mode", ["rna", "markers", "contrast"])
def test_expression_and_rna_exports_from_portable_project(tmp_path: Path, mode: str):
    if mode == "rna":
        reference, annotation, reads, _, _ = make_fixture(tmp_path)
        args = {"input_file": str(reads), "reference_file": str(reference), "annotation_file": str(annotation)}
        tool = "analyze_rna_seq"
        names = {"report.json", "alignments.bam", "alignments.bam.csi", "gene-counts.csv"}
    else:
        data, labels, _ = fixture_inputs()
        matrix, metadata = tmp_path / "matrix.zip", tmp_path / "labels.tsv"
        matrix.write_bytes(data)
        metadata.write_bytes(labels)
        args = {"input_file": str(matrix), "metadata_file": str(metadata), "mode": mode}
        tool = "analyze_single_cell_expression"
        names = {"report.json", "marker-genes.csv"}
        if mode == "contrast":
            args.update(cluster="A", test_condition="treated", reference_condition="control")
            names = {"report.json", "differential-expression.csv", "pseudobulk-samples.csv",
                     "pseudobulk-counts.csv", "pseudobulk-features.csv"}
    with client(tmp_path, False) as http:
        pid = project(http)
        mcp = MCPServer(tmp_path)
        out = tmp_path / "tables"
        saved = mcp.call_tool(tool, {**args, "project_id": pid, "out_dir": str(out)})
        run = saved["archive"]
        artifacts = {path.name: path.read_bytes() for path in out.iterdir()}
        original = http.get(run["artifacts"]["input"]).content
        assert set(artifacts) == names
        same = mcp.call_tool(tool, {**args, "project_id": pid})
        assert run["id"] == same["archive"]["id"]
        assert json.loads(artifacts["report.json"]) == same["analysis"]
        if mode == "rna":
            response = http.get(run["artifacts"]["bam"])
            assert response.status_code == 200 and response.headers["content-type"] == "application/x-bam"
            assert response.content == artifacts["alignments.bam"]
            index = http.get(run["artifacts"]["bam_index"])
            assert index.status_code == 200 and index.content == artifacts["alignments.bam.csi"]
            with pysam.AlignmentFile(str(out / "alignments.bam"), "rb", require_index=True) as reader:
                assert "junction" in {row.query_name for row in reader.fetch("chrA", 381, 400)}
            assert json.loads(original)["sources"][2]["sha256"] == sha256(annotation.read_bytes()).hexdigest()
        else:
            with ZipFile(io.BytesIO(original)) as archive:
                assert archive.read("matrix.input") == data
                assert archive.read("cell-metadata.tsv") == labels
            if mode == "contrast":
                sample_rows = list(csv.DictReader(io.StringIO(artifacts["pseudobulk-samples.csv"].decode())))
                assert [row["library_counts"] for row in sample_rows] == ["200"] * 6
        raw = http.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview = ok(http.post(f"{BASE}/sequence-packages/preview", content=raw, headers=headers))
        if mode == "rna":
            corrupt = json.loads(raw)
            del corrupt["payload"]["archive"]["runs"][0]["source"]
            corrupt["sha256"] = sha256(canonical(corrupt["payload"]).encode()).hexdigest()
            fail = http.post(f"{BASE}/sequence-packages/preview", content=canonical(corrupt), headers=headers)
            assert fail.status_code == 422
            missing_index = json.loads(raw)
            del missing_index["payload"]["archive"]["runs"][0]["bam_index"]
            missing_index["sha256"] = sha256(canonical(missing_index["payload"]).encode()).hexdigest()
            fail = http.post(f"{BASE}/sequence-packages/preview", content=canonical(missing_index), headers=headers)
            assert fail.status_code == 422
            inconsistent = json.loads(raw)
            frozen = inconsistent["payload"]["archive"]["runs"][0]["result"]
            value = json.loads(base64.b64decode(frozen["data"]))
            value["analysis"]["bam"]["records"] += 1
            value["analysis"]["summary"]["read_count"] += 1
            frozen_bytes = canonical(value).encode()
            frozen.update(sha256=sha256(frozen_bytes).hexdigest(), data=base64.b64encode(frozen_bytes).decode())
            inconsistent["sha256"] = sha256(canonical(inconsistent["payload"]).encode()).hexdigest()
            fail = http.post(f"{BASE}/sequence-packages/preview", content=canonical(inconsistent), headers=headers)
            assert fail.status_code == 422
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        restored = ok(http.post(f"{BASE}/sequence-packages/import", content=raw, headers=headers), 201)
        copy_id = restored["project"]["id"]
        copied = ok(http.get(f"{BASE}/projects/{copy_id}/evidence-runs"))["items"][0]
        recovery = tmp_path / "recovery"
        assert copied["input_sha256"] == run["input_sha256"]
        assert copied["result_sha256"] == run["result_sha256"]
        mcp.call_tool("get_measurement_evidence", {"project_id": copy_id, "run_id": copied["id"],
                                                 "output_report_dir": str(recovery)})
        assert {file.name: file.read_bytes() for file in recovery.iterdir()} == artifacts


def test_csi_indexes_a_position_beyond_bai_limit(tmp_path: Path):
    path = tmp_path / "large-contig.bam"
    with pysam.AlignmentFile(str(path), "wb", header={"HD": {"SO": "coordinate"}, "SQ": [{"SN": "chrSynthetic", "LN": 700_000_000}]}) as output:
        item = pysam.AlignedSegment(output.header)
        item.query_name = "remote_coordinate"
        item.query_sequence = "ACGT"
        item.reference_id = 0
        item.reference_start = 600_000_000
        item.cigarstring = "4M"
        item.mapping_quality = 60
        output.write(item)
    raw, descriptor = rna_index.create(path.read_bytes())
    assert descriptor.bam_sha256 == sha256(path.read_bytes()).hexdigest()
    rna_index.verify_lookup(path, raw)
    with pysam.AlignmentFile(str(path), "rb", require_index=True) as check:
        assert [hit.query_name for hit in check.fetch("chrSynthetic", 600_000_000, 600_000_004)] == ["remote_coordinate"]


def test_umi_matrix_attachment_and_portable_restore(tmp_path: Path):
    files = umi_fixture(tmp_path)
    keys = ("input_file", "mate_file", "transcriptome_file", "transcript_map_file", "barcode_whitelist_file")
    inputs = dict(zip(keys, map(str, files), strict=True))
    with client(tmp_path, False) as http:
        pid = project(http)
        bridge = MCPServer(tmp_path)
        dest = tmp_path / "original"
        result = bridge.call_tool("count_single_cell_umis", {
            **inputs, "project_id": pid, "barcode_length": 4, "umi_length": 4, "out_dir": str(dest),
        })
        run = result["archive"]
        assert result["analysis"]["summary"]["distinct_umis"] == 4
        zip_path = dest / "matrix.zip"
        downloaded = http.get(run["artifacts"]["matrix"])
        assert downloaded.content == zip_path.read_bytes() and downloaded.headers["content-type"] == "application/zip"
        qc = bridge.call_tool("analyze_single_cell_qc", {"input_file": str(zip_path)})
        assert qc["analysis"]["summary"]["total_counts"] == 4
        raw = http.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview = ok(http.post(f"{BASE}/sequence-packages/preview", content=raw, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        result = ok(http.post(f"{BASE}/sequence-packages/import", content=raw, headers=headers), 201)
        target = result["project"]["id"]
        copy = ok(http.get(f"{BASE}/projects/{target}/evidence-runs"))["items"][0]
        restored = tmp_path / "restored"
        bridge.call_tool("get_measurement_evidence", {"project_id": target, "run_id": copy["id"], "output_report_dir": str(restored)})
        assert {f.name:f.read_bytes() for f in dest.iterdir()} == {f.name:f.read_bytes() for f in restored.iterdir()}
