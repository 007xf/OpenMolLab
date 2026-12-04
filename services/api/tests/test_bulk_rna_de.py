"""Check bulk RNA numerical contrasts, normalization and design boundaries."""
import json

import numpy as np
import pytest
from scipy.optimize import minimize
from scipy.stats import nbinom, norm, t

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


def nb_fixture():
    rng = np.random.default_rng(1051)
    samples = list("ABCDEFGHIJKL")
    conditions = ["baseline"] * 6 + ["treated"] * 6
    batches = ["b1"] * 4 + ["b2"] * 2 + ["b1"] * 2 + ["b2"] * 4
    depth = np.array([0.81, 0.82, 1.10, 1.23, 1.18, 0.88, 1.02, 1.03, 0.80, 1.22, 0.93, 1.01])
    treatment = np.array(conditions) == "treated"
    second_batch = np.array(batches) == "b2"
    rows = {}
    for i in range(65):
        mean = (100 + 3 * i) * depth
        disp = .03 if i < 32 else .045
        rows[f"housekeeping{i:02}"] = rng.negative_binomial(1 / disp, 1 / (1 + mean * disp)).tolist()
    for name, effect in (("upregulated", 4.0), ("batch_only", 1.0)):
        mean = 180 * depth * np.where(treatment, effect, 1.0) * np.where(second_batch, 2.0, 1.0)
        disp = .015
        rows[name] = rng.negative_binomial(1 / disp, 1 / (1 + mean * disp)).tolist()
    rows["condition_exclusive"] = [0] * 6 + [72, 86, 83, 80, 76, 81]
    rows["all_zero"] = [0] * 12
    rows["low_count"] = [2] * 12
    return samples, conditions, batches, rows


def test_negative_binomial_matches_independent_likelihood_and_fisher_information():
    names, conditions, batches, raw = nb_fixture()
    report = merge_report(names, raw)
    labels = metadata(names, conditions, batches)
    result = analyze(report, labels, method="negative-binomial", adjust_batch=True)
    assert result["analysis_version"] == bulk_rna_de.NB_VERSION
    assert result["status"] == "bulk_rna_de_complete"
    assert result["method"]["test"] == "negative_binomial_glm_wald"
    assert result["method"]["dispersion"]["trend_bins"] >= 2
    assert result["analysis_options"]["method"] == "negative-binomial"
    assert result["method"]["offset"] == "log_size_factor"
    assert result["summary"]["fit_failure_statuses"] == {"insufficient_positive_design": 1}

    y = np.array(raw["upregulated"])
    x = np.array([row["values"] for row in result["design"]["sample_rows"]])
    offsets = np.log([row["size_factor"] for row in result["samples"]])
    by_gene = {row["gene_id"]: row for row in result["rows"]}
    signal = by_gene["upregulated"]
    assert signal["status"] == "tested"
    assert 1.6 < signal["log2_fold_change"] < 2.4
    assert signal["q_value"] < .05
    assert abs(by_gene["batch_only"]["log2_fold_change"]) < .45
    assert by_gene["batch_only"]["q_value"] > .05
    assert by_gene["all_zero"]["status"] == "all_zero"
    assert by_gene["low_count"]["status"] == "low_count"
    assert by_gene["condition_exclusive"]["status"] == "insufficient_positive_design"
    assert by_gene["condition_exclusive"]["p_value"] is None
    alpha = signal["dispersion"]
    assert .0001 <= alpha <= 100
    assert signal["dispersion_raw"] is not None and signal["dispersion_trend"] is not None
    size = 1 / alpha
    fitted = minimize(lambda beta: -np.sum(nbinom.logpmf(y, size, size / (size + np.exp(x @ beta + offsets)))),
                      [np.log(180), np.log(2), np.log(4)], method="Nelder-Mead",
                      options={"xatol":1e-10,"fatol":1e-10})
    assert fitted.success
    mu = np.exp(x @ fitted.x + offsets)
    expected_information = sum(np.outer(row, row) * m / (1 + alpha * m) for row, m in zip(x, mu, strict=True))
    se = np.sqrt(np.linalg.inv(expected_information)[-1,-1])
    assert signal["log2_fold_change"] == pytest.approx(fitted.x[-1] / np.log(2), abs=3e-6)
    assert signal["standard_error"] == pytest.approx(se / np.log(2), rel=2e-6)
    assert signal["statistic"] == pytest.approx(fitted.x[-1] / se, rel=2e-6)
    assert signal["p_value"] == pytest.approx(2 * norm.sf(abs(fitted.x[-1] / se)), rel=5e-4)
    assert signal["effect_ci95_lower"] == pytest.approx((fitted.x[-1] - 1.959963984540054 * se) / np.log(2), abs=3e-6)
    assert signal["effect_ci95_upper"] == pytest.approx((fitted.x[-1] + 1.959963984540054 * se) / np.log(2), abs=3e-6)
    expected_log = np.log2(y / np.exp(offsets) + 0.5)
    corrected = {r["gene_id"]: r["values"] for r in result["batch_adjusted_expression"]}
    assert corrected["upregulated"] == pytest.approx(expected_log - (x[:,1] - x[:,1].mean()) * fitted.x[1] / np.log(2), abs=3e-6)
    assert corrected["low_count"] == [None] * 12
    ordered = sorted([r for r in result["rows"] if r["status"]=="tested"], key=lambda row: row["p_value"])
    uncorrected = np.array([r["p_value"] for r in ordered]) * len(ordered) / np.arange(1, len(ordered)+1)
    assert [r["q_value"] for r in ordered] == pytest.approx(np.minimum(1,np.minimum.accumulate(uncorrected[::-1])[::-1]))
    assert result == analyze(report, labels, method="negative-binomial", adjust_batch=True)


def test_negative_binomial_requires_explicit_rounding_and_uses_transcript_length_offsets():
    samples = list("ABCDEFGH")
    labels = metadata(samples, ["baseline"]*4 + ["treated"]*4)
    short = [100.25, 109.125, 90.75, 99.5, 0, 0, 0, 0]
    long = [0, 0, 0, 0, 200.5, 218.25, 181.5, 199.0]
    pseudo = [left + right for left, right in zip(short, long, strict=True)]
    protected = {f"stable{i}": [55.25 + i] * 8 for i in range(6)}
    tx = [
        {"transcript_id":"short","gene_id":"isoforms","counts":short,"transcript_length":800,"effective_lengths":[100]*8},
        {"transcript_id":"long","gene_id":"isoforms","counts":long,"transcript_length":800,"effective_lengths":[200]*8},
        *({"transcript_id":"tx-"+key,"gene_id":key,"counts":values,"transcript_length":800,"effective_lengths":[150]*8}
          for key, values in protected.items()),
    ]
    report = merge_report(samples, {"isoforms":pseudo, **protected}, tx)
    with pytest.raises(ApiError) as error:
        analyze(report, labels, method="negative-binomial")
    assert error.value.code == "BULK_NB_ESTIMATED_COUNTS_REQUIRE_ROUNDING"
    exact = analyze(report, labels, method="negative-binomial", round_estimated_counts=True)
    uncorrected = analyze(report, labels, method="negative-binomial", round_estimated_counts=True, adjust_gene_length=False)
    assert exact["count_unit"] == "estimated_fragments"
    assert exact["method"]["count_policy"] == "nearest_integer_ties_to_even"
    assert exact["method"]["offset"] == "log_size_factor_plus_log_relative_effective_gene_length"
    assert "NB_ESTIMATED_COUNTS_ROUNDED" in exact["warnings"]
    assert "TRANSCRIPT_ESTIMATION_UNCERTAINTY_NOT_PROPAGATED" in exact["warnings"]
    assert type(exact["samples"][0]["model_library_counts"]) is int
    assert exact["samples"][0]["model_library_counts"] == int(np.rint([pseudo[0], *[v[0] for v in protected.values()]]).sum())
    isoform = exact["rows"][0]
    assert isoform["status"] == "tested"
    assert abs(isoform["log2_fold_change"]) < .02
    assert uncorrected["rows"][0]["log2_fold_change"] > .95


def test_negative_binomial_metadata_and_replication_boundaries():
    names, conditions, batches, raw = nb_fixture()
    report = merge_report(names, raw)
    confounded = metadata(names, conditions, conditions)
    with pytest.raises(ApiError) as err:
        analyze(report, confounded, method="negative-binomial", adjust_batch=True)
    assert err.value.code == "NON_ESTIMABLE_BULK_RNA_DESIGN"
    sample = analyze(report, metadata(names, conditions, batches), method="negative-binomial", adjust_batch=True, min_replicates=7)
    assert sample["summary"]["status"] == "insufficient_biological_replicates"
    assert sample["status"] == "partial_analysis"
    assert sample["summary"]["tested_genes"] == 0
    assert sample["batch_adjusted_expression"] is None
    assert sample["normalized_expression"]
    assert all(r["dispersion"] is None and r["p_value"] is None for r in sample["rows"])
    with pytest.raises(ApiError):
        analyze(report, metadata(names, conditions), method="ols", round_estimated_counts=True)

