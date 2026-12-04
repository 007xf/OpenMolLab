"""Independent-sample gene contrasts on normalized bulk RNA-seq expression."""
from __future__ import annotations

import csv
import io
import math
import re
from typing import Any

import numpy as np
from scipy import linalg, special

from . import bulk_negative_binomial, rna_count_merge
from .storage import ApiError, load_strict_json, sha256

VERSION = "bulk_rna_de_v1"
NB_VERSION = "bulk_rna_de_v2"
MAX_METADATA_BYTES = 1024 * 1024
MAX_COUNT = 2**53 - 1
NORMALIZATION_PSEUDOCOUNT = 0.5
MIN_NORMALIZATION_FEATURES = 3
SAMPLE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
METHOD_SOURCES = {
    "library_scaling": "https://pmc.ncbi.nlm.nih.gov/articles/PMC3218662/",
    "transcript_length_adjustment": "https://pmc.ncbi.nlm.nih.gov/articles/PMC4712774/",
    "multiple_testing": "https://doi.org/10.1111/j.2517-6161.1995.tb02031.x",
}


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_BULK_RNA_DE", message)


def _label(value: Any, limit: int = 160) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value.strip() == value


def _load_report(raw: bytes) -> dict:
    if not raw or len(raw) > rna_count_merge.MAX_REPORT_BYTES:
        raise ApiError(413, "BULK_RNA_REPORT_LIMIT", "Supply a nonempty count-merge report within 96 MiB.")
    try:
        report = load_strict_json(raw)
        if not isinstance(report, dict):
            raise TypeError
        if report.get("schema_version") == 1:
            report = report["analysis"]
        if report["status"] != "rna_count_merge_complete" or report["analysis_version"] != rna_count_merge.VERSION:
            raise ValueError
        ids = [row["sample_id"] for row in report["samples"]]
        if (not 2 <= len(ids) <= rna_count_merge.MAX_SAMPLES or
                any(not isinstance(name, str) or not SAMPLE_ID.fullmatch(name) or name in {"gene_id", "transcript_id"} for name in ids)
                or len(set(ids)) != len(ids)):
            raise ValueError
        genes, transcripts = report["genes"], report["transcripts"]
        if not isinstance(genes, list) or not isinstance(transcripts, list) or not genes:
            raise ValueError
        if report["count_unit"] != ("estimated_fragments" if transcripts else "assigned_fragments"):
            raise ValueError
    except (AttributeError, KeyError, RecursionError, TypeError, ValueError) as exc:
        raise invalid("Supply a completed OpenMolLab RNA count merge report with unique sample IDs and gene counts.") from exc
    if (len(genes) + len(transcripts)) * len(ids) > rna_count_merge.MAX_MATRIX_VALUES:
        raise ApiError(413, "BULK_RNA_REPORT_LIMIT", "The merged count table exceeds 2,000,000 feature-by-sample counts.")
    return report


def _metadata(raw: bytes, ids: list[str], *, adjust_batch: bool) -> dict[str, dict]:
    if not raw or len(raw) > MAX_METADATA_BYTES:
        raise ApiError(413, "BULK_RNA_METADATA_LIMIT", "Supply nonempty sample metadata within 1 MiB.")
    records = {}
    try:
        decoded = raw.decode("utf-8-sig")
        delimiter = "\t" if "\t" in decoded.partition("\n")[0] else ","
        reader = csv.DictReader(io.StringIO(decoded, newline=""), delimiter=delimiter, strict=True)
        keys = reader.fieldnames or []
        required = {"sample_id", "condition"} | ({"batch"} if adjust_batch else set())
        if len(set(keys)) != len(keys) or required - set(keys):
            raise invalid("Sample metadata needs unique sample_id and condition columns, and batch when requested.")
        expected = set(ids)
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise invalid(f"Inconsistent number of metadata columns at line {reader.line_num}.")
            name, condition, batch = row["sample_id"], row["condition"], row.get("batch") or None
            if name not in expected or name in records:
                raise invalid(f"Unknown or duplicate sample ID at metadata line {reader.line_num}.")
            if not _label(condition) or (batch is not None and not _label(batch)):
                raise invalid(f"Invalid condition or batch label at metadata line {reader.line_num}.")
            records[name] = {"sample_id": name, "condition": condition, "batch": batch}
    except (UnicodeError, csv.Error) as exc:
        raise invalid("Sample metadata must be valid UTF-8 TSV or CSV.") from exc
    if records.keys() != set(ids):
        raise invalid("Sample metadata must include every sample in the RNA count merge exactly once.")
    return records


def _vector(value: Any, width: int, *, integer: bool = False, minimum: float = 0.0) -> np.ndarray:
    if not isinstance(value, list) or len(value) != width:
        raise ValueError
    for element in value:
        if (type(element) not in (int, float) or (integer and type(element) is not int)
                or not minimum <= element <= MAX_COUNT):
            raise ValueError
    return np.asarray(value, dtype=np.float64)


def _count_matrix(report: dict, indices: list[int]) -> tuple[list[dict], np.ndarray]:
    gene_rows = report["genes"]
    width = len(report["samples"])
    integer = report["count_unit"] == "assigned_fragments"
    counts = np.empty((len(gene_rows), len(indices)), dtype=np.float64)
    seen = set()
    genes = []
    try:
        for index, gene in enumerate(gene_rows):
            ident, name = gene["gene_id"], gene["gene_name"]
            if not _label(ident, 512) or ident in seen or (name is not None and not _label(name, 512)):
                raise ValueError
            seen.add(ident)
            counts[index] = _vector(gene["counts"], width, integer=integer)[indices]
            genes.append({"gene_id": ident, "gene_name": name})
    except (KeyError, TypeError, ValueError) as exc:
        raise invalid("Merged gene rows need unique IDs and finite, nonnegative counts matching the sample order.") from exc
    return genes, counts


def _relative_gene_length(report: dict, genes: list[dict], counts: np.ndarray, indices: list[int]) -> np.ndarray:
    """Derive sample-relative gene length factors using transcript abundance weights."""
    rates = np.zeros_like(counts)
    check_totals = np.zeros_like(counts)
    row_by_id = {g["gene_id"]: i for i, g in enumerate(genes)}
    seen = set()
    gene_coverage = set()
    width = len(report["samples"])
    try:
        for transcript in report["transcripts"]:
            ident = transcript["transcript_id"]
            if not _label(ident, 512) or ident in seen:
                raise ValueError
            seen.add(ident)
            idx = row_by_id[transcript["gene_id"]]
            gene_coverage.add(idx)
            tx_count = _vector(transcript["counts"], width)[indices]
            lengths = _vector(transcript["effective_lengths"], width, minimum=1.0)[indices]
            tx_length = transcript["transcript_length"]
            if type(tx_length) is not int or not 1 <= tx_length <= MAX_COUNT or np.any(lengths > tx_length):
                raise ValueError
            check_totals[idx] += tx_count
            rates[idx] += tx_count / lengths
        if len(gene_coverage) != len(genes) or not np.allclose(check_totals, counts, rtol=1e-8, atol=1e-6):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise invalid("Length adjustment requires complete transcript counts, gene mapping and matching effective lengths.") from exc

    observed = (counts > 0) & (rates > 0)
    lengths = np.divide(counts, rates, out=np.ones_like(counts), where=observed)
    logged_lengths = np.log(lengths)
    log_reference_length = logged_lengths.sum(axis=1) / np.maximum(1, observed.sum(axis=1))
    return np.exp(np.where(observed, logged_lengths - log_reference_length[:, None], 0.0))


def _normalize(counts: np.ndarray, minimum: float) -> tuple[np.ndarray, np.ndarray, str, int]:
    shared = np.all(counts >= max(1.0, minimum), axis=1)
    features = int(shared.sum())
    if features >= MIN_NORMALIZATION_FEATURES:
        logged = np.log(counts[shared])
        ratios = np.exp(logged - np.mean(logged, axis=1, keepdims=True))
        scale = np.median(ratios, axis=0)
        normalization = "median_of_ratios"
    else:
        scale = counts.sum(axis=0)
        normalization = "total_depth"
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        scale /= np.exp(np.log(scale).mean())
        normalized = counts / scale
    if np.any(scale <= 0) or not np.isfinite(scale).all() or not np.isfinite(normalized).all():
        raise invalid("The selected libraries could not be reliably normalized.")
    return normalized, scale, normalization, features


def _design(samples: list[dict], test: str, reference: str, minimum: int, adjust: bool) -> tuple[np.ndarray, dict]:
    condition = np.array([s["condition"] == test for s in samples], dtype=np.float64)
    if not condition.any() or bool(condition.all()):
        raise invalid("Both contrast conditions must identify at least one sample.")
    batches: list[str] = []
    if adjust:
        if any(s["batch"] is None for s in samples):
            raise invalid("Each sample in the requested contrast needs a batch when batch adjustment is enabled.")
        batches = sorted({s["batch"] for s in samples})
    batch_matrix = [np.array([s["batch"] == level for s in samples], dtype=np.float64) for level in batches[1:]]
    matrix = np.column_stack([np.ones(len(samples)), *batch_matrix, condition])
    rank = int(np.linalg.matrix_rank(matrix))
    if rank != matrix.shape[1]:
        raise ApiError(422, "NON_ESTIMABLE_BULK_RNA_DESIGN", "Condition and batch effects are confounded in this contrast.")
    group_count = int(condition.sum())
    df = len(samples) - rank
    status = "computed"
    if min(group_count, len(samples) - group_count) < minimum:
        status = "insufficient_biological_replicates"
    elif df <= 0:
        status = "insufficient_design_residual_df"
    adjustment = "included" if batch_matrix else "single_observed_batch" if adjust else "not_requested"
    design = {
        "status": status, "formula": "1 + batch + condition" if batch_matrix else "1 + condition",
        "columns": ["intercept", *(f"batch:{level}" for level in batches[1:]), "condition"],
        "condition_column": "condition", "condition_direction": {"test": test, "reference": reference},
        "batch_reference": batches[0] if batches else None, "batch_adjustment": adjustment,
        "rank": rank, "residual_df": df,
        "sample_rows": [{"sample_id": entry["sample_id"], "values": row}
                        for entry, row in zip(samples, matrix.astype(int).tolist(), strict=True)],
    }
    return matrix, design


def _expression_rows(genes: list[dict], expression: np.ndarray) -> list[dict]:
    return [{"gene_id": gene["gene_id"], "values": values}
            for gene, values in zip(genes, np.round(expression, 8).tolist(), strict=True)]


def _result_rows(genes: list[dict], raw_counts: np.ndarray, normalized: np.ndarray, design: dict,
                 minimum: float, needed: int) -> tuple[list[dict], np.ndarray, np.ndarray]:
    base = normalized.mean(axis=1)
    detected = (raw_counts > 0).any(axis=1)
    eligible = ((raw_counts > 0) & (raw_counts >= minimum)).sum(axis=1) >= needed
    rows = [{**gene, "base_mean": float(mean), "log2_fold_change": None, "standard_error": None,
             "statistic": None, "p_value": None, "q_value": None, "effect_ci95_lower": None, "effect_ci95_upper": None,
             "status": "all_zero" if not has_counts else design["status"] if testable else "low_count"}
            for gene, mean, has_counts, testable in zip(genes, base, detected, eligible, strict=True)]
    return rows, base, eligible


def _adjust_fdr(tested: list[dict]) -> None:
    ordered = sorted(tested, key=lambda row: row["p_value"])
    q_value = 1.0
    for j in range(len(ordered) - 1, -1, -1):
        row = ordered[j]
        q_value = min(q_value, row["p_value"] * len(ordered) / (j + 1))
        row["q_value"] = q_value


def _fit(genes: list[dict], raw_counts: np.ndarray, normalized: np.ndarray, matrix: np.ndarray,
         design: dict, minimum: float, needed: int) -> tuple[list[dict], list[dict], list[dict] | None]:
    log_expression = np.log2(normalized + NORMALIZATION_PSEUDOCOUNT)
    rows, _, _ = _result_rows(genes, raw_counts, normalized, design, minimum, needed)
    adjusted = None
    if design["status"] == "computed":
        # Center within gene to make exact fits robust to constant log offsets.
        y = (log_expression - log_expression[:, :1]).T
        q, r = linalg.qr(matrix, mode="economic", check_finite=False)
        coefficients = linalg.solve_triangular(r, q.T @ y, check_finite=False)
        residual = y - matrix @ coefficients
        residual_norm = np.linalg.norm(residual, axis=0)
        tolerance = 64 * np.finfo(np.float64).eps * (1 + np.linalg.norm(y, axis=0))
        inverse = linalg.solve_triangular(r, np.eye(matrix.shape[1]), check_finite=False)
        df = design["residual_df"]
        se = residual_norm * np.linalg.norm(inverse[-1]) / math.sqrt(df)
        ci_weight = float(special.stdtrit(df, 0.975))
        tested = []
        for i, row in enumerate(rows):
            if row["status"] != "computed":
                continue
            effect = float(coefficients[-1, i])
            row["log2_fold_change"] = effect
            if residual_norm[i] <= tolerance[i]:
                row["status"] = "zero_residual_variance"
                continue
            statistic = effect / float(se[i])
            ci = ci_weight * float(se[i])
            row.update(status="tested", standard_error=float(se[i]), statistic=statistic,
                       p_value=float(2 * special.stdtr(df, -abs(statistic))),
                       effect_ci95_lower=effect - ci, effect_ci95_upper=effect + ci)
            tested.append(row)
        _adjust_fdr(tested)

        if design["batch_adjustment"] == "included":
            batch_offsets = matrix[:, 1:-1] @ coefficients[1:-1]
            centered_offsets = batch_offsets - batch_offsets.mean(axis=0)
            adjusted = _expression_rows(genes, log_expression - centered_offsets.T)
    return rows, _expression_rows(genes, log_expression), adjusted


def _fit_negative_binomial(genes: list[dict], raw_counts: np.ndarray, normalized: np.ndarray, matrix: np.ndarray,
                           design: dict, minimum: float, needed: int, log_offset: np.ndarray
                           ) -> tuple[list[dict], list[dict], list[dict] | None, dict]:
    log_expression = np.log2(normalized + NORMALIZATION_PSEUDOCOUNT)
    rows, base, eligible = _result_rows(genes, raw_counts, normalized, design, minimum, needed)
    for row in rows:
        row.update(dispersion=None, dispersion_raw=None, dispersion_trend=None, fit_iterations=None)
    adjusted = None
    diagnostics: dict[str, Any] = {"dispersion_trend_bins": 0, "fit_failures": 0, "fit_failure_statuses": {}}
    if design["status"] == "computed":
        fit = bulk_negative_binomial.fit_counts(raw_counts, matrix, log_offset, base, eligible)
        tested = fit.status == "tested"
        diagnostics["dispersion_trend_bins"] = fit.trend_bins
        statuses, totals = np.unique(fit.status[eligible & ~tested], return_counts=True)
        diagnostics["fit_failure_statuses"] = {str(status): int(count) for status, count in zip(statuses, totals, strict=True)}
        diagnostics["fit_failures"] = int(np.sum(eligible & ~tested))
        for i in np.flatnonzero(eligible):
            row = rows[i]
            row["status"] = str(fit.status[i])
            for field, source in (("dispersion", fit.dispersion), ("dispersion_raw", fit.dispersion_raw),
                                  ("dispersion_trend", fit.dispersion_trend)):
                if math.isfinite(source[i]):
                    row[field] = float(source[i])
            if fit.iterations[i]:
                row["fit_iterations"] = int(fit.iterations[i])
            if tested[i]:
                row.update(bulk_negative_binomial.wald_row(float(fit.coefficients[i, -1]), float(fit.condition_se[i])))
        _adjust_fdr([rows[i] for i in np.flatnonzero(tested)])
        if design["batch_adjustment"] == "included" and tested.any():
            batch = matrix[:, 1:-1] - matrix[:, 1:-1].mean(axis=0)
            corrected = log_expression[tested] - fit.coefficients[tested, 1:-1] @ batch.T / bulk_negative_binomial.LOG_TWO
            values = iter(np.round(corrected, 8).tolist())
            adjusted = [{"gene_id": gene["gene_id"], "values": next(values) if tested[i] else [None] * len(matrix)}
                        for i, gene in enumerate(genes)]
    return rows, _expression_rows(genes, log_expression), adjusted, diagnostics


def analyze(merge_data: bytes, metadata_data: bytes, *, test_condition: str, reference_condition: str,
            adjust_batch: bool = False, min_replicates: int = 3, min_count: float = 10.0,
            adjust_gene_length: bool = True, method: str = "ols", round_estimated_counts: bool = False) -> dict:
    if (not _label(test_condition) or not _label(reference_condition) or test_condition == reference_condition
            or type(adjust_batch) is not bool or type(adjust_gene_length) is not bool
            or type(min_replicates) is not int or not 2 <= min_replicates <= rna_count_merge.MAX_SAMPLES // 2
            or type(min_count) not in (int, float) or not 0 <= min_count <= MAX_COUNT):
        raise invalid("Specify distinct conditions, 2–64 minimum replicates and a finite nonnegative count threshold.")
    if (method not in ("ols", "negative-binomial") or type(round_estimated_counts) is not bool
            or (method == "ols" and round_estimated_counts)):
        raise invalid("Choose ols or negative-binomial. Estimated-count rounding is available only with negative-binomial.")
    negative_binomial = method == "negative-binomial"
    report = _load_report(merge_data)
    estimated = report["count_unit"] == "estimated_fragments"
    if negative_binomial and estimated and not round_estimated_counts:
        raise ApiError(422, "BULK_NB_ESTIMATED_COUNTS_REQUIRE_ROUNDING",
                       "Negative-binomial inference requires integer observations. Enable explicit rounding for estimated fragments.")
    ids = [row["sample_id"] for row in report["samples"]]
    metadata = _metadata(metadata_data, ids, adjust_batch=adjust_batch)
    indices = [i for i, name in enumerate(ids) if metadata[name]["condition"] in {test_condition, reference_condition}]
    selected = set(indices)
    samples = [metadata[ids[i]] for i in indices]
    matrix, design = _design(samples, test_condition, reference_condition, min_replicates, adjust_batch)

    genes, counts = _count_matrix(report, indices)
    depths = counts.sum(axis=0)
    if np.any(depths <= 0) or np.any(depths > MAX_COUNT):
        raise invalid("Each sample in the contrast needs a positive representable gene-count library.")
    length_correction = estimated and adjust_gene_length
    relative_length = _relative_gene_length(report, genes, counts, indices) if length_correction else None
    fit_counts = np.rint(counts) if negative_binomial and estimated else counts
    if negative_binomial and estimated and np.any(fit_counts.sum(axis=0) <= 0):
        raise invalid("At least one selected sample has no remaining gene counts after estimated-count rounding.")
    adjusted_counts = fit_counts / relative_length if relative_length is not None else fit_counts
    scaled, factors, normalization, common_genes = _normalize(adjusted_counts, min_count)
    n_test = sum(row["condition"] == test_condition for row in samples)
    n_reference = len(samples) - n_test
    fit_diagnostics: dict[str, Any] = {}
    if negative_binomial:
        offset = np.broadcast_to(np.log(factors), counts.shape)
        if relative_length is not None:
            offset = offset + np.log(relative_length)
        rows, normalized, adjusted, fit_diagnostics = _fit_negative_binomial(
            genes, fit_counts, scaled, matrix, design, min_count, min(n_test, n_reference), offset)
    else:
        rows, normalized, adjusted = _fit(genes, counts, scaled, matrix, design, min_count, min(n_test, n_reference))
    for sample, depth, factor in zip(samples, depths, factors, strict=True):
        sample.update(library_counts=float(depth) if estimated else int(depth), size_factor=float(factor))

    tested = sum(row["p_value"] is not None for row in rows)
    status = design["status"]
    if status == "computed" and not tested:
        status = "no_testable_genes"
    warnings = []
    if status != "computed":
        warnings.append(status.upper())
    if normalization == "total_depth":
        warnings.append("NORMALIZATION_FALLBACK_TOTAL_DEPTH")
    if not adjust_batch and len({s["batch"] for s in samples if s["batch"] is not None}) > 1:
        warnings.append("BATCH_COLUMN_NOT_MODELED")
    if estimated:
        warnings.append("TRANSCRIPT_ESTIMATION_UNCERTAINTY_NOT_PROPAGATED")
        if not length_correction:
            warnings.append("TRANSCRIPT_EFFECTIVE_LENGTH_NOT_ADJUSTED")

    output = {
        "analysis_version": VERSION, "status": "bulk_rna_de_complete" if tested else "partial_analysis",
        "validation": "not_assessed",
        "analysis_options": {"test_condition": test_condition, "reference_condition": reference_condition,
                             "adjust_batch": adjust_batch, "min_replicates": min_replicates,
                             "min_count": float(min_count), "adjust_gene_length": adjust_gene_length},
        "sources": [{"role": role, "bytes": len(data), "sha256": sha256(data)}
                    for role, data in (("count_merge", merge_data), ("metadata", metadata_data))],
        "count_unit": report["count_unit"],
        "method": {"test": "ols_log2_normalized_count_student_t", "multiple_testing": "benjamini_hochberg",
                   "normalization": normalization, "median_ratio_eligible_genes": common_genes,
                   "minimum_median_ratio_genes": MIN_NORMALIZATION_FEATURES,
                   "length_adjustment": "effective_length_weighted_by_transcript_abundance" if length_correction else "none",
                   "pseudocount": NORMALIZATION_PSEUDOCOUNT, "matrix_scale": "log2_normalized_count_plus_pseudocount",
                   "batch_adjusted_matrix": "centered_fitted_batch_effect_removed" if adjusted is not None else None,
                   "sources": METHOD_SOURCES},
        "summary": {"status": status, "sample_count": len(samples), "gene_count": len(genes), "tested_genes": tested,
                    "significant_genes_fdr_0_05": sum(row["q_value"] is not None and row["q_value"] <= .05 for row in rows),
                    "replicates_group": n_test, "replicates_reference": n_reference,
                    "excluded_sample_count": len(ids) - len(samples)},
        "design": design, "samples": samples,
        "excluded_samples": [metadata[name] for i, name in enumerate(ids) if i not in selected],
        "rows": rows, "normalized_expression": normalized, "batch_adjusted_expression": adjusted,
        "warnings": warnings,
        "limitations": [
            "One row of metadata must represent one independent biological sample; technical replicates are not inferred.",
            "Inference uses gene-wise unweighted linear regression on log expression, with no mean–variance weights or variance moderation.",
            "Batch-adjusted log values are exploratory. Tests use the original normalized log values and the full design.",
            "Transcript estimates stay fractional. Effective lengths only adjust counts if requested; upstream assignment uncertainty is not modeled.",
            "Relative normalization assumes sufficient shared expression and can miss global shifts without independent controls.",
        ],
    }
    if negative_binomial:
        output["analysis_version"] = NB_VERSION
        output["analysis_options"].update(method=method, round_estimated_counts=round_estimated_counts)
        output["method"].update(
            test=bulk_negative_binomial.TEST_NAME,
            link="log",
            count_policy="nearest_integer_ties_to_even" if estimated else "integer_assigned_fragments",
            offset="log_size_factor_plus_log_relative_effective_gene_length" if length_correction else "log_size_factor",
            dispersion={
                "variance_function": "mean_plus_dispersion_times_mean_squared",
                "raw_estimator": "poisson_pilot_pearson_moment_with_leverage_correction",
                "trend": "abundance_stratified_log_median_interpolation",
                "trend_min_genes": 3,
                "trend_prior_df": bulk_negative_binomial.PRIOR_DF,
                "trend_bins": fit_diagnostics["dispersion_trend_bins"],
                "high_dispersion_no_shrink_ratio": 4,
                "min": bulk_negative_binomial.DISPERSION_MIN,
                "max": bulk_negative_binomial.DISPERSION_MAX,
            },
            batch_adjusted_matrix="centered_fitted_batch_effect_removed" if adjusted is not None else None,
            sources={**METHOD_SOURCES, "negative_binomial_glm": "https://pmc.ncbi.nlm.nih.gov/articles/PMC3378882/"},
        )
        output["summary"].update(fit_diagnostics)
        if fit_diagnostics["fit_failures"]:
            warnings.append("NEGATIVE_BINOMIAL_GENE_FIT_SKIPPED")
        if estimated:
            warnings.append("NB_ESTIMATED_COUNTS_ROUNDED")
            rounded_depths = fit_counts.sum(axis=0)
            for sample, depth in zip(samples, rounded_depths, strict=True):
                sample["model_library_counts"] = int(depth)
        output["limitations"] = [
            "One row of metadata must represent one independent biological sample; technical replicates are not inferred.",
            "Wald intervals and p-values condition on stabilized dispersion estimates. Sparse or boundary fits may be skipped.",
            "Median dispersion trends stabilize noisy gene-wise estimates but cannot substitute for biological replication.",
            "The batch-adjusted log values are exploratory. Inference fits original integer observations with the full design and offsets.",
            "Rounded transcript estimates are an approximation. Count assignment uncertainty is not propagated.",
            "Relative normalization assumes sufficient shared expression and can miss global shifts without independent controls.",
        ]
    return output

