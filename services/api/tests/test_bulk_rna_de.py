"""Check bulk RNA numerical contrasts, normalization and design boundaries."""
import json

import numpy as np
import pytest
from scipy.stats import t

from openmollab import bulk_rna_de
from openmollab.storage import ApiError, sha256


def merge_report(sample_ids, genes, transcripts=()):
    return {
        "analysis_version": "rna_count_merge_v1", "status": "rna_count_merge_complete",
        "samples": [{"sample_id": sample} for sample in sample_ids],
        "genes": [{"gene_id": name, "gene_name": name, "counts": values} for name, values in genes.items()],
        "transcripts": list(transcripts), "count_unit": "estimated_fragments" if transcripts else "assigned_fragments",
    }


def metadata(sample_ids, conditions, batches=None):
    batches = batches or ["batch1"] * len(sample_ids)
    rows = list(zip(sample_ids, conditions, batches, strict=True))
    return ("sample_id\tcondition\tbatch\n" + "".join("\t".join(row) + "\n" for row in reversed(rows))).encode()


def analyze(report, labels, **options):
    return bulk_rna_de.analyze(json.dumps(report).encode(), labels, test_condition="treated", reference_condition="baseline", **options)


def test_batch_ols_and_centered_batch_adjusted_matrix_match_independent_calculation():
    samples = list("ABCDEFGHI")
    conditions = ["baseline"] * 4 + ["treated"] * 4 + ["unrelated"]
    batches = ["b1", "b1", "b1", "b2", "b1", "b2", "b2", "b2", "b3"]
    raw = {
        "upregulated": [102, 95, 108, 292, 203, 602, 586, 615, 9999],
        "batch_only": [80, 85, 90, 260, 84, 257, 255, 254, 9999],
        "all_zero": [0] * 9, "low_abundance": [2, 4, 3, 6, 1, 3, 5, 7, 3],
        **{f"stable{i}": [100 + i] * 8 + [9999] for i in range(6)},
    }
    report = merge_report(samples, raw)
    labels = metadata(samples, conditions, batches)
    result = analyze(report, labels, adjust_batch=True)
    assert result["status"] == "bulk_rna_de_complete"
    assert result["method"]["normalization"] == "median_of_ratios"
    assert [row["sample_id"] for row in result["samples"]] == list("ABCDEFGH")
    assert result["excluded_samples"] == [{"sample_id": "I", "condition": "unrelated", "batch": "b3"}]
    assert result["sources"][1] == {"role": "metadata", "bytes": len(labels), "sha256": sha256(labels)}
    design = result["design"]
    assert design["columns"] == ["intercept", "batch:b2", "condition"]
    assert design["residual_df"] == 5
    x = np.array([[1, batch == "b2", cond == "treated"] for batch, cond in zip(batches[:8], conditions[:8], strict=True)])
    rows = {row["gene_id"]: row for row in result["rows"]}
    corrected = {row["gene_id"]: row["values"] for row in result["batch_adjusted_expression"]}
    normalized = {row["gene_id"]: row["values"] for row in result["normalized_expression"]}
    n_tested = result["summary"]["tested_genes"]
    assert n_tested == 2
    assert rows["all_zero"]["status"] == "all_zero"
    assert rows["low_abundance"]["status"] == "low_count"
    assert rows["stable0"]["status"] == "zero_residual_variance"
    assert rows["stable0"]["p_value"] is None
    for name in ("upregulated", "batch_only"):
        q = np.linalg.inv(x.T @ x)
        y = np.log2(np.asarray(raw[name][:8]) + .5)
        beta = q @ x.T @ y
        residual = y - x @ beta
        se = np.sqrt((residual @ residual) / 5 * q[-1, -1])
        expected_p = 2 * t.sf(abs(beta[-1] / se), 5)
        assert rows[name]["log2_fold_change"] == pytest.approx(beta[-1], abs=1e-12)
        assert rows[name]["standard_error"] == pytest.approx(se, abs=1e-12)
        assert rows[name]["p_value"] == pytest.approx(expected_p, rel=1e-11)
        assert normalized[name] == pytest.approx(y, abs=5e-9)
        assert corrected[name] == pytest.approx(y - beta[1] * (x[:, 1] - x[:, 1].mean()), abs=5e-9)
    assert rows["upregulated"]["log2_fold_change"] > .9
    assert abs(rows["batch_only"]["log2_fold_change"]) < .1
    assert rows["upregulated"]["q_value"] == min(rows["upregulated"]["p_value"] * 2, rows["batch_only"]["p_value"])
    assert rows["batch_only"]["q_value"] == rows["batch_only"]["p_value"]
    unadjusted = analyze(report, labels)
    assert unadjusted["batch_adjusted_expression"] is None
    assert "BATCH_COLUMN_NOT_MODELED" in unadjusted["warnings"]
    assert next(x["log2_fold_change"] for x in unadjusted["rows"] if x["gene_id"] == "batch_only") > .7


def test_fractional_estimates_use_sample_relative_effective_gene_length():
    samples = list("ABCDEF")
    short = [100.25, 109.125, 90.75, 0, 0, 0]
    long = [0, 0, 0, 200.5, 218.25, 181.5]
    pseudo = [left + right for left, right in zip(short, long, strict=True)]
    def transcript(ident, gene, counts, lengths):
        return {"transcript_id": ident, "gene_id": gene, "counts": counts,
                "transcript_length": 800, "effective_lengths": lengths}

    stable = {f"stable{i}": [55.25 + i] * 6 for i in range(4)}
    tx = [
        transcript("short", "isoforms", short, [100] * 6),
        transcript("long", "isoforms", long, [200] * 6),
        *(transcript(f"transcript_{key}", key, values, [150] * 6) for key, values in stable.items()),
    ]
    source = merge_report(samples, {"isoforms": pseudo, **stable}, tx)
    wrapped = {"schema_version": 1, "kind": "rna_count_merge", "analysis": source}
    labels = metadata(samples, ["baseline"] * 3 + ["treated"] * 3)
    corrected = analyze(wrapped, labels)
    naive = analyze(wrapped, labels, adjust_gene_length=False)
    assert corrected["count_unit"] == "estimated_fragments"
    assert corrected["method"]["length_adjustment"] == "effective_length_weighted_by_transcript_abundance"
    assert corrected["samples"][0]["library_counts"] == 100.25 + sum(row[0] for row in stable.values())
    assert next(r["log2_fold_change"] for r in corrected["rows"] if r["gene_id"] == "isoforms") == pytest.approx(0, abs=1e-12)
    assert next(r["log2_fold_change"] for r in naive["rows"] if r["gene_id"] == "isoforms") == pytest.approx(.9964, abs=.001)
    assert "TRANSCRIPT_ESTIMATION_UNCERTAINTY_NOT_PROPAGATED" in corrected["warnings"]
    assert "TRANSCRIPT_EFFECTIVE_LENGTH_NOT_ADJUSTED" in naive["warnings"]


@pytest.mark.parametrize("failure", ["duplicate", "unknown", "missing", "batch_header", "invalid_assigned_count", "zero_library"])
def test_invalid_inputs(failure):
    names = list("ABCDEF")
    report = merge_report(names, {"x": [50] * 6})
    table = metadata(names, ["baseline"] * 3 + ["treated"] * 3)
    if failure == "duplicate":
        table += b"A\ttreated\tbatch2\n"
    elif failure == "unknown":
        table = table.replace(b"A\t", b"Z\t")
    elif failure == "missing":
        table = table[:table.rfind(b"A\t")]
    elif failure == "batch_header":
        table = table.replace(b"\tbatch\n", b"\tlabel\n")
    elif failure == "invalid_assigned_count":
        report["genes"][0]["counts"][0] = .25
    else:
        report["genes"][0]["counts"][0] = 0
    with pytest.raises(ApiError) as err:
        analyze(report, table, adjust_batch=True)
    assert err.value.code == "INVALID_BULK_RNA_DE"


def test_confounding_rejected_and_insufficient_replicates_retain_normalized_expression():
    names = list("ABCDEF")
    conditions = ["baseline"] * 3 + ["treated"] * 3
    report = merge_report(names, {"x": [25, 23, 29, 42, 45, 43], "y": [55, 57, 58, 63, 62, 65]})
    confounded = metadata(names, conditions, ["a"] * 3 + ["b"] * 3)
    with pytest.raises(ApiError) as err:
        analyze(report, confounded, adjust_batch=True)
    assert err.value.code == "NON_ESTIMABLE_BULK_RNA_DESIGN"
    single = analyze(report, metadata(names, conditions), adjust_batch=True, min_replicates=4)
    assert single["status"] == "partial_analysis"
    assert single["summary"]["status"] == "insufficient_biological_replicates"
    assert single["design"]["batch_adjustment"] == "single_observed_batch"
    assert single["method"]["normalization"] == "total_depth"
    assert single["normalized_expression"] and single["summary"]["tested_genes"] == 0
    assert single["batch_adjusted_expression"] is None

