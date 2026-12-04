import csv
import json

import pytest

from openmollab import rna_count_merge
from openmollab.mcp_server import MCPServer
from openmollab.storage import ApiError
from test_backend import BASE, client, ok, project


def quant_report(counts, length):
    return {
        "analysis_version": "rna_transcript_quant_v1", "status": "transcript_quant_complete", "layout": "single",
        "analysis_options": {"min_mapq": 20, "mean_fragment_length": length, "strand": "unstranded"},
        "reference": {"transcriptome_sha256": "a" * 64, "transcript_map_sha256": "b" * 64},
        "transcripts": [{"transcript_id": ident, "gene_id": "g", "gene_name": "G", "transcript_length": 100,
                         "effective_length": 101 - length, "estimated_fragments": count}
                        for ident, count in zip(("t1", "t2"), counts, strict=True)],
        "genes": [{"gene_id": "g", "gene_name": "G", "estimated_fragments": sum(counts)}],
    }


def write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def reports(tmp_path, first, second, sample_ids=("S_B", "S_A")):
    p1, p2 = write(tmp_path / "one.json", first), write(tmp_path / "two.json", second)
    return write(tmp_path / "samples.json", {"samples": [
        {"sample_id": ident, "report_file": file.name} for file, ident in zip((p1, p2), sample_ids, strict=True)
    ]})


def test_merges_fractional_counts_and_lengths_and_restores_tables(tmp_path):
    manifest = reports(tmp_path, quant_report((1.25, 2.75), 75), quant_report((4.5, 0.5), 65))
    export = tmp_path / "merge"
    with client(tmp_path, False) as http:
        ident = project(http)
        server = MCPServer(tmp_path)
        args = {"input_file": str(manifest), "project_id": ident}
        result = server.call_tool("merge_rna_counts", {**args, "out_dir": str(export)})
        frozen = result["archive"]
        assert result["analysis"]["transcripts"][0]["counts"] == [1.25, 4.5]
        assert result["analysis"]["transcripts"][1]["effective_lengths"] == [26, 36]
        with (export / "gene-counts.csv").open() as stream:
            assert list(csv.reader(stream)) == [["gene_id", "S_B", "S_A"], ["g", "4.0", "5.0"]]
        assert server.call_tool("merge_rna_counts", args)["archive"]["id"] == frozen["id"]
        raw = http.get(f"{BASE}/projects/{ident}/sequence-package?include_archive=true").content
        headers = {"Content-Type": "application/octet-stream"}
        preview = ok(http.post(f"{BASE}/sequence-packages/preview", content=raw, headers=headers))
        headers["X-OpenMolLab-Package-SHA256"] = preview["package_sha256"]
        restored = ok(http.post(f"{BASE}/sequence-packages/import", content=raw, headers=headers), 201)["project"]["id"]
        run = ok(http.get(f"{BASE}/projects/{restored}/evidence-runs"))["items"][0]
        assert run["result_sha256"] == frozen["result_sha256"]
        recovered = tmp_path / "restored"
        server.call_tool("get_measurement_evidence", {
            "project_id": restored, "run_id": run["id"], "output_report_dir": str(recovered),
        })
        assert {x.name: x.read_bytes() for x in recovered.iterdir()} == {x.name: x.read_bytes() for x in export.iterdir()}


@pytest.mark.parametrize("invalid_case", ["duplicate", "reserved", "reference", "options", "partial", "features", "bad_count"])
def test_rejects_incompatible_or_inconsistent_inputs(tmp_path, invalid_case):
    a, b = quant_report((1, 2), 75), quant_report((3, 4), 70)
    labels = ("A", "B")
    if invalid_case == "duplicate":
        labels = ("A", "A")
    elif invalid_case == "reserved":
        labels = ("gene_id", "B")
    elif invalid_case == "reference":
        b["reference"]["transcriptome_sha256"] = "c" * 64
    elif invalid_case == "options":
        b["analysis_options"]["strand"] = "reverse"
    elif invalid_case == "partial":
        b["status"] = "partial_analysis"
    elif invalid_case == "features":
        b["transcripts"][0]["transcript_id"] = "different"
    else:
        b["transcripts"][0]["estimated_fragments"] = -1
    with pytest.raises(ApiError) as exc:
        rna_count_merge.analyze(reports(tmp_path, a, b, labels))
    assert exc.value.code == "INVALID_RNA_COUNT_MERGE"


def test_merges_existing_genomic_counts_without_using_tpm(tmp_path):
    a = {"analysis_version": "rna_seq_v3", "status": "rna_seq_complete", "analysis_options": {}, "layout": "single_end",
         "sources": [{"role": "reference", "sha256": "a" * 64}, {"role": "annotation", "sha256": "b" * 64}],
         "gene_counts": [{"gene_id": "G", "gene_name": None, "contig": "chrSynthetic", "strand": "+", "fragment_count": 3}]}
    b = {**a, "gene_counts": [{**a["gene_counts"][0], "fragment_count": 0}]}
    result = rna_count_merge.analyze(reports(tmp_path, a, b))
    assert result["count_unit"] == "assigned_fragments"
    assert result["genes"][0]["counts"] == [3, 0]
    assert result["genes"][0]["gene_name"] is None
    assert result["transcripts"] == []

