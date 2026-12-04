import gzip
import io
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from scipy.io import mmread

from openmollab.mcp_server import MCPServer
from test_backend import BASE, client, ok, project
from test_fastq_alignment import _fastq, inputs
from test_single_cell_downstream import fixture_bundle

MATRIX_OPTIONS = {"min_counts": 5, "min_features": 2, "mitochondrial_prefix": "MT-", "max_mito_pct": 30,
                  "target_sum": 1000, "n_components": 2, "n_clusters": 2}


@pytest.mark.parametrize("tag", ["alignment", "matrix"])
def test_result_tables_survive_archive_and_recovery(tmp_path: Path, tag: str):
    if tag == "alignment":
        reference, sequence, _ = inputs.__wrapped__(tmp_path)
        raw = tmp_path/"reads.fq"
        raw.write_bytes(_fastq([("one", sequence[105:225]), ("two", "N"*120)]))
        args = {"input_file": str(raw), "reference_file": str(reference)}
        tool = "align_fastq"
        expected = {"alignments.tsv", "contig-counts.csv", "feature-counts.csv", "report.json"}
    else:
        raw = tmp_path/"counts.zip"
        raw.write_bytes(fixture_bundle())
        args = {"input_file": str(raw), **MATRIX_OPTIONS}
        tool = "analyze_single_cell_downstream"
        expected = {"cells.csv", "features.csv", "normalized.mtx.gz", "report.json"}
    with client(tmp_path, False) as c:
        pid = project(c)
        workspace = MCPServer(tmp_path)
        out = tmp_path/"exports"
        res = workspace.call_tool(tool, {**args, "project_id": pid, "out_dir": str(out)})
        run = res["archive"]
        frozen = json.loads((out/"report.json").read_bytes())
        assert {x.name for x in out.iterdir()} == expected
        stored = workspace.call_tool("get_measurement_evidence", {"project_id": pid,"run_id": run["id"]})
        assert stored["result"]["analysis"] == frozen
        echoed_input = c.get(run["artifacts"]["input"]).content
        if tag == "alignment":
            assert frozen["summary"]["counted_fragments"] == 1
            assert json.loads(echoed_input)["engine"]["name"] == "minimap2"
            assert "120M" in (out/"alignments.tsv").read_text()
        else:
            assert frozen["status"] == "downstream_complete"
            with ZipFile(io.BytesIO(echoed_input)) as archive:
                assert archive.testzip() is None
            exported = mmread(io.BytesIO(gzip.decompress((out/"normalized.mtx.gz").read_bytes())), spmatrix=False)
            assert exported.shape == (frozen["summary"]["retained_cells"], frozen["summary"]["retained_features"])
            assert "PC1" in (out/"cells.csv").read_text().splitlines()[0]
            assert echoed_input == raw.read_bytes()
        payload = c.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview = ok(c.post(f"{BASE}/sequence-packages/preview", content=payload, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        result = ok(c.post(f"{BASE}/sequence-packages/import", content=payload, headers=headers), 201)
        restored_pid = result["project"]["id"]
        listing = ok(c.get(f"{BASE}/projects/{restored_pid}/evidence-runs"))
        assert listing["total"] == 1
        copy = listing["items"][0]
        recovery = tmp_path/"recovered"
        workspace.call_tool("get_measurement_evidence", {"project_id": restored_pid, "run_id": copy["id"],
                                                        "output_report_dir": str(recovery)})
        assert c.get(copy["artifacts"]["input"]).content == echoed_input
        assert copy["result_sha256"] == run["result_sha256"]
        assert {name: (out/name).read_bytes() for name in expected} == {name: (recovery/name).read_bytes() for name in expected}


def test_impossible_filter_not_reported_as_completed(tmp_path):
    file = tmp_path/"filtered.zip"
    file.write_bytes(fixture_bundle())
    server = MCPServer(tmp_path/"workspace")
    result = server.call_tool("analyze_single_cell_downstream", {
        "input_file": str(file), "min_counts": 9999, "out_dir": str(tmp_path/"outputs")
    })
    assert result["status"] == "partial_analysis"
    assert result["analysis"]["summary"]["retained_cells"] == 0
    assert "CLUSTERING_UNAVAILABLE" in result["analysis"]["warnings"] or "PCA_UNAVAILABLE" in result["analysis"]["warnings"]
    rows = (tmp_path/"outputs"/"cells.csv").read_text().splitlines()
    assert len(rows) == 8 and "cluster" in rows[0]
