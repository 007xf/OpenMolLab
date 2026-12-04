from __future__ import annotations

import csv
import io
from hashlib import sha256

import numpy as np
import pytest
from scipy import stats

from openmollab import single_cell_de, single_cell_qc
from openmollab.storage import ApiError

FEATURES = (
    b"id1\tG_UP\tGene Expression\n"
    b"id2\tG_DOWN\tGene Expression\n"
    b"id3\tG_STABLE\tGene Expression\n"
    b"id4\tAB_ONLY\tAntibody Capture\n"
)


def make_matrix(counts, barcodes, features=FEATURES):
    csr = np.asarray(counts)
    entries = np.argwhere(csr != 0)
    source = io.StringIO()
    source.write(f"%%MatrixMarket matrix coordinate integer general\n{csr.shape[1]} {csr.shape[0]} {len(entries)}\n")
    for cell, feature in entries:
        source.write(f"{feature + 1} {cell + 1} {csr[cell, feature]}\n")
    return single_cell_qc.bundle(source.getvalue().encode(), features, ("\n".join(barcodes) + "\n").encode())


def fixture_inputs():
    """Two annotation groups across six independent bio samples and one unrelated modality."""
    counts = []
    barcodes = []
    metadata = ["barcode\tcluster\tsample\tcondition"]
    for i, expected in enumerate((60, 65, 70, 25, 30, 35)):
        condition = "treated" if i < 3 else "control"
        values = (("A", expected), ("A", expected + 2), ("B", 4 + i % 3), ("B", 7 + i % 3))
        for j, (cluster, value) in enumerate(values):
            code = f"cell{i + 1}{j + 1}"
            barcodes.append(code)
            metadata.append(f"{code}\t{cluster}\tsample{i + 1}\t{condition}")
            counts.append([value, 90 - value, 10, 20 * (i + 1)])
    return make_matrix(counts, barcodes), ("\n".join(metadata) + "\n").encode(), counts


def test_markers_match_dense_tied_mann_whitney_and_bh():
    matrix, labels, counts = fixture_inputs()
    report = single_cell_de.analyze(matrix, labels)
    assert report["status"] == "expression_complete"
    assert report["summary"]["included_cells"] == 24
    assert report["summary"]["tested_rows"] == 6
    assert report["summary"]["non_expression_features"] == 1
    assert report["source_sha256"] == sha256(matrix).hexdigest()
    assert report["source_files"]["metadata"]["sha256"] == sha256(labels).hexdigest()
    group = {row["symbol"]: row for row in report["rows"] if row["group"] == "A"}
    assert sorted(group) == ["G_DOWN", "G_STABLE", "G_UP"]
    assert group["G_UP"]["log2_fold_change"] > 1
    assert group["G_DOWN"]["log2_fold_change"] < 0
    dense = np.asarray(counts)[:, :3] * 100
    is_a = np.arange(24) % 4 < 2
    independent_p = {}
    for n, gene in enumerate(("G_UP", "G_DOWN", "G_STABLE")):
        observed = group[gene]
        reference = stats.mannwhitneyu(dense[is_a, n], dense[~is_a, n], method="asymptotic")
        assert observed["statistic"] == reference.statistic
        # An all-tied, unchanged feature has no rank separation and carries
        # p=1. Some SciPy versions return NaN for its zero normal variance.
        p = float(reference.pvalue) if gene != "G_STABLE" else 1.0
        assert observed["p_value"] == pytest.approx(p, abs=1e-15)
        assert observed["mean_expression_group"] == dense[is_a, n].mean()
        assert observed["detection_fraction_group"] == 1
        independent_p[gene] = p
    for gene, value in independent_p.items():
        expected = min(1.0, *(p * len(independent_p) / sum(candidate <= p for candidate in independent_p.values())
                             for p in independent_p.values() if p >= value))
        assert group[gene]["q_value"] == pytest.approx(expected)
    assert report == single_cell_de.analyze(matrix, labels)


def test_contrast_matches_sample_sums_and_independent_welch():
    matrix, labels, counts = fixture_inputs()
    opts = {"mode": "contrast", "cluster": "A", "test_condition": "treated", "reference_condition": "control"}
    report = single_cell_de.analyze(matrix, labels, **opts)
    assert report["status"] == "expression_complete"
    assert report["method"]["comparison_unit"] == "biological_sample"
    assert report["groups"][0]["replicates_group"] == report["groups"][0]["replicates_reference"] == 3
    assert all(sample["cell_count"] == 2 and sample["library_counts"] == 200 for sample in report["samples"])
    genes = {r["symbol"]: r for r in report["rows"]}
    # Sum the A cells in each independent sample before normalizing.
    dense = np.asarray(counts, dtype=float).reshape((6, 4, 4))[:, :2, :3].sum(axis=1)
    reconstructed = np.zeros_like(dense)
    for coords in report["pseudobulk_counts"]:
        reconstructed[coords["sample_index"]-1, coords["feature_index"]-1] = coords["count"]
    np.testing.assert_array_equal(reconstructed, dense)
    cpm = dense / dense.sum(axis=1, keepdims=True) * 1_000_000.0
    log_counts = np.log2(cpm + 1)
    for i, symbol in enumerate(("G_UP", "G_DOWN")):
        observed = genes[symbol]
        expected = stats.ttest_ind(log_counts[:3, i], log_counts[3:, i], equal_var=False)
        assert observed["statistic"] == pytest.approx(expected.statistic)
        assert observed["p_value"] == pytest.approx(expected.pvalue)
        assert observed["log2_fold_change"] == pytest.approx(log_counts[:3, i].mean() - log_counts[3:, i].mean())
        assert observed["mean_expression_group"] == pytest.approx(cpm[:3, i].mean())
        assert observed["detection_fraction_reference"] == 1
        # Welch–Satterthwaite interval, using the independent SciPy t statistic and df.
        vx, vy = np.var(log_counts[:3, i], ddof=1), np.var(log_counts[3:, i], ddof=1)
        df = 2 * (vx + vy)**2 / (vx**2 + vy**2)
        margin = stats.t.ppf(.975, df) * observed["log2_fold_change"] / expected.statistic
        assert observed["effect_ci95_lower"] == pytest.approx(observed["log2_fold_change"] - margin)
        assert observed["effect_ci95_upper"] == pytest.approx(observed["log2_fold_change"] + margin)
    assert genes["G_UP"]["log2_fold_change"] > 0 > genes["G_DOWN"]["log2_fold_change"]
    assert genes["G_STABLE"]["status"] == "zero_within_group_variance"
    assert genes["G_STABLE"]["p_value"] is genes["G_STABLE"]["q_value"] is None
    small, big = sorted((genes["G_UP"], genes["G_DOWN"]), key=lambda row: row["p_value"])
    assert big["q_value"] == big["p_value"]
    assert small["q_value"] == pytest.approx(min(big["q_value"], 2 * small["p_value"]))


def test_cells_from_one_sample_never_count_as_separate_replicates():
    matrix, labels, _ = fixture_inputs()
    minimum_unmet = labels.replace(b"sample3", b"sample2").replace(b"sample6", b"sample5")
    output = single_cell_de.analyze(matrix, minimum_unmet, mode="contrast", cluster="A",
                                    test_condition="treated", reference_condition="control")
    assert output["status"] == "partial_analysis"
    assert output["rows"] == []
    assert output["groups"][0]["replicates_group"] == 2
    assert output["groups"][0]["replicates_reference"] == 2
    assert output["groups"][0]["cells_group"] == 6
    assert output["warnings"] == ["INSUFFICIENT_BIOLOGICAL_REPLICATES"]
    assert len(output["pseudobulk_counts"]) == 12


def test_sample_in_both_conditions_is_rejected_even_outside_subset():
    matrix, labels, _ = fixture_inputs()
    collision = labels.replace(b"cell43\tB\tsample4", b"cell43\tB\tsample1")
    with pytest.raises(ApiError, match="exactly one condition"):
        single_cell_de.analyze(matrix, collision, mode="contrast", cluster="A",
                               test_condition="treated", reference_condition="control")


def test_existing_downstream_csv_and_exact_escaped_barcode_alignment():
    counts = [[9, 1, 0, 0], [8, 2, 0, 0], [7, 3, 0, 0], [2, 8, 0, 0], [1, 9, 0, 0], [3, 7, 0, 0],
              [0, 0, 0, 1], [0, 0, 0, 5]]
    names = ["=one", "two", "three", "four", "five", "six", "seven", "eight"]
    matrix = make_matrix(counts, names)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["cell_index", "barcode", "kept", "analysis_index", "cluster"])
    for idx, raw in enumerate(names[:-1], 1):
        writer.writerow((idx, "'" + raw if idx == 1 else raw, idx != 7, idx if idx != 7 else "",
                        "A" if idx <= 3 else ("B" if idx <= 6 else "")))
    labels = output.getvalue().encode()
    result = single_cell_de.analyze(matrix, labels)
    assert result["status"] == "expression_complete"
    assert result["summary"]["excluded_cells"] == {"marked_excluded": 1, "unlabeled": 1}
    with pytest.raises(ApiError, match="cell index disagree"):
        single_cell_de.analyze(matrix, labels.replace(b"1,'=one", b"4,'=one"))


def test_underpowered_marker_group_preserves_only_testable_comparisons():
    matrix, labels, _ = fixture_inputs()
    small = labels.replace(b"cell11\tA", b"cell11\ttiny")
    output = single_cell_de.analyze(matrix, small)
    assert output["status"] == "partial_analysis"
    assert output["warnings"] == ["INSUFFICIENT_CELLS_FOR_MARKERS"]
    assert {g["group"]: g["status"] for g in output["groups"]} == {
        "A": "computed", "B": "computed", "tiny": "insufficient_cells",
    }
    assert {row["group"] for row in output["rows"]} == {"A", "B"}
    subset = single_cell_de.analyze(matrix, small, cluster="A")
    assert {row["group"] for row in subset["rows"]} == {"A"}
    assert [row for row in output["rows"] if row["group"] == "A"] == subset["rows"]


@pytest.mark.parametrize("bad", [
    lambda data: data.replace(b"cell11", b"unrecognized"),
    lambda data: data.replace(b"cell11", b"cell12"),
    lambda data: data.replace(b"barcode\tcluster", b"barcode\tbarcode"),
    lambda data: data.replace(b"cell11\tA", b"cell11\tA\textra"),
])
def test_invalid_metadata_is_rejected(bad):
    matrix, labels, _ = fixture_inputs()
    with pytest.raises(ApiError, match="metadata|barcode"):
        single_cell_de.analyze(matrix, bad(labels))


def test_count_matrix_must_have_barcodes():
    matrix = b"%%MatrixMarket matrix coordinate integer general\n1 1 1\n1 1 20\n"
    with pytest.raises(ApiError, match="require barcode annotations"):
        single_cell_de.analyze(matrix, b"barcode\tcluster\n1\tA\n")


PAIRED_CONTRAST = {"mode": "contrast", "cluster": "A", "test_condition": "treated", "reference_condition": "control"}


def paired_fixture_inputs():
    """Four donors have two independent sample aggregates, with crossed processing batches."""
    samples = [
        ("p1", "control", "A", 12), ("p1", "treated", "B", 46),
        ("p2", "control", "A", 18), ("p2", "treated", "B", 61),
        ("p3", "control", "A", 39), ("p3", "treated", "A", 62),
        ("p4", "control", "B", 47), ("p4", "treated", "B", 73),
    ]
    counts, barcodes = [], []
    metadata = ["barcode\tcluster\tsample\tcondition\tpair\tbatch\tkept"]
    expected = []
    for pair, condition, batch, value in samples:
        sample = f"{pair}_{condition}"
        expected.append({"sample": sample, "condition": condition, "pair": pair, "batch": batch,
                         "counts": [2 * value + 2, 176 - 2 * value, 22]})
        for i, cell in enumerate((value, value + 2), 1):
            code = f"{sample}_{i}"
            barcodes.append(code)
            metadata.append(f"{code}\tA\t{sample}\t{condition}\t{pair}\t{batch}\ttrue")
            counts.append([cell, 89 - cell, 11, 20 * i])
    return make_matrix(counts, barcodes), ("\n".join(metadata) + "\n").encode(), expected


@pytest.mark.parametrize(("paired", "adjust_batch", "rank"), [(True, False, 5), (False, True, 3), (True, True, 6)])
def test_paired_and_batch_contrasts_match_independent_linear_model(paired, adjust_batch, rank):
    matrix, labels, known = paired_fixture_inputs()
    options = {**PAIRED_CONTRAST, "paired": paired, "adjust_batch": adjust_batch}
    result = single_cell_de.analyze(matrix, labels, **options)
    assert result["status"] == "expression_complete" and result["analysis_version"] == "single_cell_expression_v2"
    assert result["method"]["test"] == "pseudobulk_linear_model_t_two_sided"
    assert result["summary"]["modeled_biological_samples"] == 8
    assert result["summary"]["modeled_cells"] == 16
    assert result["design"]["residual_df"] == 8 - rank
    assert result["design"]["rank"] == rank
    assert result["design"]["complete_pairs"] == (4 if paired else 0)
    columns = [np.ones(8)]
    if paired:
        columns.extend([sample["pair"] == pair for sample in known] for pair in ("p2", "p3", "p4"))
    if adjust_batch:
        columns.append([sample["batch"] == "B" for sample in known])
    columns.append([sample["condition"] == "treated" for sample in known])
    design = np.column_stack(columns)
    np.testing.assert_array_equal([row["values"] for row in result["design"]["sample_rows"]], design)
    assert [row["sample"] for row in result["samples"]] == [row["sample"] for row in known]
    counts = np.array([row["counts"] for row in known])
    restored = np.zeros_like(counts)
    for value in result["pseudobulk_counts"]:
        restored[value["sample_index"] - 1, value["feature_index"] - 1] = value["count"]
    np.testing.assert_array_equal(restored, counts)
    values = np.log2(1 + 1e6 * counts / counts.sum(axis=1, keepdims=True))
    fit, residual, actual_rank, _ = np.linalg.lstsq(design, values, rcond=None)
    assert actual_rank == rank
    df = 8 - rank
    se = np.sqrt(residual / df * np.linalg.inv(design.T @ design)[-1, -1])
    genes = {r["symbol"]: r for r in result["rows"]}
    for i, name in enumerate(("G_UP", "G_DOWN")):
        row = genes[name]
        expected_t = fit[-1, i] / se[i]
        margin = stats.t.ppf(.975, df) * se[i]
        assert row["log2_fold_change"] == pytest.approx(fit[-1, i], abs=1e-12)
        assert row["statistic"] == pytest.approx(expected_t, rel=1e-12)
        assert row["p_value"] == pytest.approx(2 * stats.t.sf(abs(expected_t), df), rel=1e-12)
        assert row["effect_ci95_lower"] == pytest.approx(fit[-1, i] - margin, abs=1e-12)
        assert row["effect_ci95_upper"] == pytest.approx(fit[-1, i] + margin, abs=1e-12)
        if paired and not adjust_batch:
            comparison = stats.ttest_rel(values[1::2, i], values[::2, i])
            assert row["p_value"] == pytest.approx(comparison.pvalue, rel=1e-12)
    assert genes["G_STABLE"]["status"] == "zero_residual_variance"
    assert genes["G_STABLE"]["p_value"] is None and genes["G_STABLE"]["q_value"] is None
    small, big = sorted((genes["G_UP"], genes["G_DOWN"]), key=lambda row: row["p_value"])
    assert big["q_value"] == big["p_value"]
    assert small["q_value"] == pytest.approx(min(big["q_value"], 2 * small["p_value"]))


def test_pairing_omits_incomplete_pairs_and_preserves_their_raw_counts():
    matrix, labels, known = paired_fixture_inputs()
    for sample in (known[5], known[7]):
        labels = labels.replace(f"{sample['sample']}\t{sample['condition']}\t{sample['pair']}\t{sample['batch']}\ttrue".encode(),
                                f"{sample['sample']}\t{sample['condition']}\t{sample['pair']}\t{sample['batch']}\tfalse".encode())
    report = single_cell_de.analyze(matrix, labels, **PAIRED_CONTRAST, paired=True)
    assert report["status"] == "partial_analysis" and not report["rows"]
    assert report["warnings"] == ["INSUFFICIENT_COMPLETE_PAIRS", "INCOMPLETE_PAIRS_EXCLUDED"]
    assert report["design"]["complete_pairs"] == 2
    assert report["design"]["excluded_sample_indices"] == [5, 6]
    assert [row["model_exclusion"] for row in report["samples"][-2:]] == ["incomplete_pair"] * 2
    assert {row["sample_index"] for row in report["pseudobulk_counts"]} == set(range(1, 7))


def test_condition_batch_confounding_is_rejected_and_nested_batch_is_absorbed():
    matrix, labels, _ = paired_fixture_inputs()
    input_rows = list(csv.DictReader(io.StringIO(labels.decode()), delimiter="\t"))

    def metadata(rows):
        out = io.StringIO(newline="")
        writer = csv.DictWriter(out, input_rows[0].keys(), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)
        return out.getvalue().encode()

    confounded = metadata([row | {"batch": row["condition"]} for row in input_rows])
    for paired in (False, True):
        with pytest.raises(ApiError, match="confounded") as problem:
            single_cell_de.analyze(matrix, confounded, **PAIRED_CONTRAST, paired=paired, adjust_batch=True)
        assert problem.value.code == "NON_ESTIMABLE_EXPRESSION_DESIGN"

    nested = metadata([row | {"batch": f"run_{row['pair']}"} for row in input_rows])
    paired = single_cell_de.analyze(matrix, nested, **PAIRED_CONTRAST, paired=True)
    adjusted = single_cell_de.analyze(matrix, nested, **PAIRED_CONTRAST, paired=True, adjust_batch=True)
    assert adjusted["design"]["batch_adjustment"] == "absorbed_by_pair"
    assert len(adjusted["design"]["aliased_columns"]) == 3
    assert adjusted["design"]["columns"] == paired["design"]["columns"]
    assert adjusted["rows"] == paired["rows"]


def test_duplicate_samples_within_pair_condition_and_inconsistent_batch_are_rejected():
    matrix, labels, _ = paired_fixture_inputs()
    duplicate = labels.replace(b"p2_control\tcontrol\tp2", b"p2_control\tcontrol\tp1")
    with pytest.raises(ApiError, match="at most one biological sample"):
        single_cell_de.analyze(matrix, duplicate, **PAIRED_CONTRAST, paired=True)
    inconsistent = labels.replace(b"p1_control_2\tA\tp1_control\tcontrol\tp1\tA", b"p1_control_2\tA\tp1_control\tcontrol\tp1\tB")
    with pytest.raises(ApiError, match="exactly one pair and batch assignment"):
        single_cell_de.analyze(matrix, inconsistent, **PAIRED_CONTRAST, adjust_batch=True)
    unadjusted = single_cell_de.analyze(matrix, inconsistent, **PAIRED_CONTRAST)
    assert unadjusted["analysis_version"] == "single_cell_expression_v1" and "design" not in unadjusted
    assert unadjusted["method"]["test"] == "welch_t_two_sided"


def test_estimable_but_saturated_batch_design_retains_counts_without_inference():
    matrix, labels, _ = paired_fixture_inputs()
    lines = labels.decode().splitlines()
    revised = [lines[0]]
    for line in lines[1:]:
        fields = line.split("\t")
        fields[5] = "shared" if fields[4] == "p1" else fields[2]
        revised.append("\t".join(fields))
    report = single_cell_de.analyze(matrix, ("\n".join(revised) + "\n").encode(), **PAIRED_CONTRAST, adjust_batch=True)
    assert report["status"] == "partial_analysis" and report["rows"] == []
    assert report["design"]["rank"] == 8 and report["design"]["residual_df"] == 0
    assert report["design"]["status"] == "insufficient_design_residual_df"
    assert report["warnings"] == ["INSUFFICIENT_DESIGN_RESIDUAL_DF"]
    assert len(report["samples"]) == 8 and len(report["pseudobulk_counts"]) == 24


def test_reversing_contrast_reverses_adjusted_effect_and_interval():
    matrix, labels, _ = paired_fixture_inputs()
    options = {**PAIRED_CONTRAST, "paired": True, "adjust_batch": True}
    forward = single_cell_de.analyze(matrix, labels, **options)
    reverse = single_cell_de.analyze(matrix, labels, **(options | {"test_condition": "control", "reference_condition": "treated"}))
    assert reverse["design"]["condition_direction"] == {"test": "control", "reference": "treated"}
    by_gene = {row["symbol"]: row for row in reverse["rows"]}
    for row in (row for row in forward["rows"] if row["p_value"] is not None):
        other = by_gene[row["symbol"]]
        assert other["log2_fold_change"] == pytest.approx(-row["log2_fold_change"])
        assert other["p_value"] == pytest.approx(row["p_value"])
        assert other["effect_ci95_lower"] == pytest.approx(-row["effect_ci95_upper"])
        assert other["effect_ci95_upper"] == pytest.approx(-row["effect_ci95_lower"])
