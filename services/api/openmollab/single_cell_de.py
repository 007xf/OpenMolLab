"""Local cluster markers and biological-replicate expression contrasts."""
from __future__ import annotations

import csv
import io
import math
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256

import numpy as np
from scipy import linalg, sparse, special

from . import single_cell_qc
from .storage import ApiError

VERSION = "single_cell_expression_v1"
LINEAR_MODEL_VERSION = "single_cell_expression_v2"
MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_RESULT_ROWS = 200_000
MAX_SAMPLES = 500
PSEUDOBULK_TARGET = 1_000_000.0
METHOD_SOURCES = {
    "multiple_testing": "https://doi.org/10.1111/j.2517-6161.1995.tb02031.x",
    "biological_replicates": "https://doi.org/10.1038/s41467-021-25960-2",
}


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_SINGLE_CELL_EXPRESSION", message)


def _identifier(value: str) -> bool:
    return bool(value) and len(value) <= 160 and value.isprintable() and value.strip() == value


@dataclass(frozen=True)
class CellLabel:
    cluster: str
    sample: str
    condition: str
    kept: bool
    pair: str = ""
    batch: str = ""


def _read_labels(data: bytes, barcodes: list[str], mode: str, require_cluster: bool, *,
                 paired: bool, adjust_batch: bool) -> dict[str, CellLabel]:
    if not data or len(data) > MAX_METADATA_BYTES:
        raise ApiError(413, "CELL_METADATA_LIMIT", "Provide a nonempty UTF-8 cell metadata file within 8 MiB.")
    try:
        text = data.decode("utf-8-sig")
        first_line = text.partition("\n")[0]
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter="\t" if "\t" in first_line else ",", strict=True)
        fields = reader.fieldnames or []
        required = {"barcode"}
        if require_cluster:
            required.add("cluster")
        if mode == "contrast":
            required.update(("sample", "condition"))
            if paired:
                required.add("pair")
            if adjust_batch:
                required.add("batch")
        if len(fields) != len(set(fields)) or not required.issubset(fields):
            raise invalid("Cell metadata needs unique headers and the required " + ", ".join(sorted(required)) + " columns.")
        downstream_export = {"cell_index", "analysis_index", "kept", "cluster"}.issubset(fields)
        available = set(barcodes)
        labels: dict[str, CellLabel] = {}
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise invalid(f"Cell metadata has an inconsistent number of columns at line {reader.line_num}.")
            barcode = row["barcode"]
            if downstream_export:
                index = row["cell_index"]
                if not index.isascii() or not index.isdecimal() or len(index) > 5 or not 1 <= int(index) <= len(barcodes):
                    raise invalid(f"Invalid cell index at metadata line {reader.line_num}.")
                original = barcodes[int(index) - 1]
                protected = ("'" + original if original not in {"+", "-"} and original.startswith(("=", "+", "-", "@"))
                             else original)
                if barcode not in {original, protected}:
                    raise invalid(f"Barcode and cell index disagree at metadata line {reader.line_num}.")
                barcode = original
            if barcode not in available or barcode in labels:
                raise invalid(f"Unknown or duplicate barcode at metadata line {reader.line_num}.")
            kept = row.get("kept", "true").casefold()
            if kept not in {"true", "false"}:
                raise invalid(f"Cell metadata kept entries must be true or false at line {reader.line_num}.")
            cluster, sample, condition = (row.get(key, "") for key in ("cluster", "sample", "condition"))
            pair = row.get("pair", "") if paired else ""
            batch = row.get("batch", "") if adjust_batch else ""
            if any(value and not _identifier(value) for value in (cluster, sample, condition, pair, batch)):
                raise invalid(f"Invalid metadata label at line {reader.line_num}.")
            if kept == "true" and mode == "contrast":
                if not (sample and condition):
                    raise invalid(f"Each eligible cell needs a sample and condition at metadata line {reader.line_num}.")
                if (paired and not pair) or (adjust_batch and not batch):
                    raise invalid(f"Each eligible cell needs the requested pair or batch label at metadata line {reader.line_num}.")
            labels[barcode] = CellLabel(cluster, sample, condition, kept == "true", pair, batch)
    except (UnicodeError, csv.Error):
        raise invalid("Read cell metadata as valid UTF-8 TSV or CSV.") from None
    if not labels:
        raise invalid("Cell metadata must include at least one labeled barcode.")
    return labels


def _bh(rows: list[dict]) -> None:
    ordered = sorted((row for row in rows if row["p_value"] is not None), key=lambda row: row["p_value"])
    previous = 1.0
    for position in range(len(ordered) - 1, -1, -1):
        row = ordered[position]
        previous = min(previous, row["p_value"] * len(ordered) / (position + 1))
        row["q_value"] = previous


def _row(feature: dict, group: str, reference: str, mean_a: float, mean_b: float,
         detection_a: float, detection_b: float, effect: float, **fit) -> dict:
    return {
        "feature_index": feature["feature_index"], "feature_id": feature["feature_id"], "symbol": feature["symbol"],
        "group": group, "reference": reference, "mean_expression_group": mean_a, "mean_expression_reference": mean_b,
        "detection_fraction_group": detection_a, "detection_fraction_reference": detection_b,
        "log2_fold_change": effect, "q_value": None, "statistic": None, "p_value": None,
        "effect_ci95_lower": None, "effect_ci95_upper": None, **fit,
    }


def _order(rows: list[dict], *, markers: bool) -> None:
    def key(row):
        effect = row["log2_fold_change"] if markers else abs(row["log2_fold_change"])
        qvalue = row["q_value"] if row["q_value"] is not None else math.inf
        return qvalue, -effect, row["feature_index"]

    rows.sort(key=key)


def _check_result_size(count: int) -> None:
    if count > MAX_RESULT_ROWS:
        raise ApiError(413, "CELL_EXPRESSION_RESULT_LIMIT",
                       "The requested gene comparisons exceed 200,000 rows. Select one cluster or a smaller matrix.")


def _markers(counts: sparse.csr_matrix, features: list[dict], clusters: list[str], chosen: str | None,
             minimum: int, target: float) -> tuple[list[dict], list[dict], list[dict]]:
    names = sorted(set(clusters))
    groups = [chosen] if chosen is not None else names
    if not groups:
        return [], [], []
    positions = {name: i for i, name in enumerate(names)}
    indices = np.array([positions[name] for name in clusters], dtype=np.intp)
    group_counts = Counter(clusters)
    total = len(clusters)

    summaries: list[dict] = []
    by_group: dict[str, list[dict]] = {}
    for group in groups:
        left = group_counts[group]
        ready = left >= minimum and total - left >= minimum
        summaries.append({
            "group": group, "reference": "all_other_clusters", "cells_group": left, "cells_reference": total - left,
            "status": "computed" if ready else "insufficient_cells", "tested_features": 0,
        })
        if ready:
            by_group[group] = []
    if not by_group:
        return [], summaries, []
    _check_result_size(len(by_group) * len(features))

    scaled = counts.astype(np.float64)
    library_sizes = np.asarray(scaled.sum(axis=1)).ravel()
    scaled.data *= np.repeat(target / library_sizes, np.diff(scaled.indptr))
    columns = scaled.tocsc()
    for j, feature in enumerate(features):
        start, end = columns.indptr[j:j + 2]
        values = columns.data[start:end]
        labels = indices[columns.indices[start:end]]
        detections = np.bincount(labels, minlength=len(names))
        sums = np.bincount(labels, weights=values, minlength=len(names))
        zeros = total - len(values)
        tie_sizes, rank_sums = np.empty(0, dtype=np.intp), np.zeros(len(names))
        if len(values):
            _, rank_map, tie_sizes = np.unique(values, return_inverse=True, return_counts=True)
            ranks = zeros + np.cumsum(tie_sizes) - (tie_sizes - 1) / 2
            rank_sums = np.bincount(labels, weights=ranks[rank_map], minlength=len(names))
        ties = int(np.sum(tie_sizes**3 - tie_sizes)) + zeros**3 - zeros
        u_variance = (total + 1 - ties / (total * (total - 1))) / 12
        overall_sum = float(values.sum())
        for name, rows in by_group.items():
            na = group_counts[name]
            nb = total - na
            gi = positions[name]
            da = int(detections[gi])
            ma = float(sums[gi]) / na
            mb = max(0.0, overall_sum - float(sums[gi])) / nb
            fit: dict = {"status": "not_detected"}
            if len(values):
                u = float(rank_sums[gi] + (na - da) * (zeros + 1) / 2 - na * (na + 1) / 2)
                sigma = math.sqrt(max(0.0, na * nb * u_variance))
                p = float(2 * special.ndtr(-max(0.0, abs(u - na * nb / 2) - .5) / sigma)) if sigma else 1.0
                fit = {"status": "tested", "statistic": u, "p_value": p}
            rows.append(_row(feature, name, "all_other_clusters", ma, mb, da / na, (len(values) - da) / nb,
                             math.log2((1 + ma) / (1 + mb)), **fit))
    output = []
    for summary in summaries:
        group_rows = by_group.get(summary["group"], [])
        _bh(group_rows)
        _order(group_rows, markers=True)
        summary["tested_features"] = sum(row["p_value"] is not None for row in group_rows)
        if summary["status"] == "computed" and not summary["tested_features"]:
            summary["status"] = "no_testable_features"
        output.extend(group_rows)
    return output, summaries, []


@dataclass(frozen=True)
class LinearDesign:
    report: dict
    nuisance_basis: np.ndarray
    condition_residual: np.ndarray
    condition_ss: float


def _model_design(samples: list[dict], test: str, reference: str, minimum: int, *,
                  paired: bool, adjust_batch: bool) -> LinearDesign:
    pairs: dict[str, set[str]] = {}
    if paired:
        for sample in samples:
            pairs.setdefault(sample["pair"], set()).add(sample["condition"])
    complete = sorted(pair for pair, conditions in pairs.items() if conditions == {test, reference})
    complete_set = set(complete)
    included: list[dict] = []
    excluded: list[dict] = []
    for sample in samples:
        ready = not paired or sample["pair"] in complete_set
        sample.update(included_in_model=ready, model_exclusion=None if ready else "incomplete_pair")
        (included if ready else excluded).append(sample)

    n = len(included)
    cond = np.array([entry["condition"] == test for entry in included], dtype=np.float64)
    pair_levels = complete[1:] if paired else []
    batch_levels = sorted({entry["batch"] for entry in included}) if adjust_batch else []
    base_names = ["intercept", *[f"pair:{pair}" for pair in pair_levels]]
    base = np.column_stack([np.ones(n), *[
        np.array([entry["pair"] == pair for entry in included], dtype=np.float64) for pair in pair_levels
    ]])
    q0, _ = linalg.qr(base, mode="economic", check_finite=False)
    batch_names = [f"batch:{batch}" for batch in batch_levels[1:]]
    tolerance = 16 * np.finfo(np.float64).eps * max(1, n) * math.sqrt(n)
    nuisance, retained, aliases = base, [], []
    if batch_names:
        batches = np.array([[entry["batch"] == batch for batch in batch_levels[1:]] for entry in included], dtype=np.float64)
        residual_batches = batches - q0 @ (q0.T @ batches)
        _, r, pivots = linalg.qr(residual_batches, mode="economic", pivoting=True, check_finite=False)
        rank = int((np.abs(r.diagonal()) > tolerance).sum())
        retained = sorted(int(i) for i in pivots[:rank])
        aliases = [name for i, name in enumerate(batch_names) if i not in retained]
        nuisance = np.column_stack((base, batches[:, retained]))
    basis, _ = linalg.qr(nuisance, mode="economic", check_finite=False)
    residual = cond - basis @ (basis.T @ cond)
    condition_ss = float(residual @ residual)
    estimable = math.sqrt(condition_ss) > tolerance
    columns = [*base_names, *(batch_names[i] for i in retained), "condition"]
    matrix = np.column_stack((nuisance, cond))
    rank = basis.shape[1] + int(estimable)
    df = n - rank
    status = "computed"
    if paired and len(complete) < minimum:
        status = "insufficient_complete_pairs"
    elif not paired and min(int(cond.sum()), n - int(cond.sum())) < minimum:
        status = "insufficient_biological_replicates"
    elif not estimable:
        raise ApiError(422, "NON_ESTIMABLE_EXPRESSION_DESIGN",
                       "The condition is confounded with the requested pair or batch effects.")
    elif df <= 0:
        status = "insufficient_design_residual_df"
    adjustment = None
    if adjust_batch:
        adjustment = "included" if retained else "absorbed_by_pair" if aliases else "single_observed_batch"
        if not batch_levels:
            adjustment = "no_samples_in_model"
    formula = "1" + (" + pair" if pair_levels else "") + (" + batch" if retained else "") + " + condition"
    report = {
        "status": status, "formula": formula, "columns": columns,
        "condition_column": "condition", "condition_direction": {"test": test, "reference": reference},
        "pair_reference": complete[0] if complete else None,
        "batch_reference": batch_levels[0] if batch_levels else None,
        "batch_adjustment": adjustment, "residual_df": df, "rank": rank,
        "complete_pairs": len(complete), "excluded_sample_indices": [entry["sample_index"] for entry in excluded],
        "aliased_columns": aliases,
        "sample_rows": [{"sample_index": entry["sample_index"], "sample": entry["sample"], "values": row.tolist()}
                        for entry, row in zip(included, matrix.astype(int), strict=True)],
    }
    return LinearDesign(report, basis, residual, condition_ss)


def _fit_linear(cpm: np.ndarray, design: LinearDesign) -> tuple[np.ndarray, list[dict]]:
    y = np.log2(1 + cpm)
    y -= y[:1]  # The intercept absorbs this shift, improving checks for zero residual variance.
    effect = (design.condition_residual @ y) / design.condition_ss
    q = design.nuisance_basis
    residual = y - q @ (q.T @ y) - design.condition_residual[:, None] * effect
    rss = np.sum(residual**2, axis=0)
    df = design.report["residual_df"]
    standard_error = np.sqrt(rss / (df * design.condition_ss))
    tolerance = 64 * np.finfo(np.float64).eps * (np.linalg.norm(y, axis=0) + 1)
    ci_weight = float(special.stdtrit(df, .975))
    fits: list[dict] = []
    for i, se in enumerate(standard_error):
        if not cpm[:, i].any():
            fits.append({"status": "not_detected"})
        elif math.sqrt(rss[i]) <= tolerance[i]:
            fits.append({"status": "zero_residual_variance"})
        else:
            statistic = float(effect[i] / se)
            interval = float(ci_weight * se)
            fits.append({"status": "tested", "statistic": statistic, "p_value": float(2 * special.stdtr(df, -abs(statistic))),
                         "effect_ci95_lower": float(effect[i]) - interval, "effect_ci95_upper": float(effect[i]) + interval})
    return effect, fits


def _contrast(counts: sparse.csr_matrix, features: list[dict], labels: list[CellLabel],
              test: str, reference: str, minimum: int, *, paired: bool, adjust_batch: bool
              ) -> tuple[list[dict], list[dict], list[dict], list[dict], dict | None]:
    _check_result_size(len(features))
    sample_labels = {label.sample: label for label in labels}
    sample_names = sorted(sample_labels)
    if len(sample_names) > MAX_SAMPLES:
        raise ApiError(413, "PSEUDOBULK_SAMPLE_LIMIT", "A condition comparison supports up to 500 biological samples.")
    sample_index = {name: i for i, name in enumerate(sample_names)}
    aggregate_index = np.array([sample_index[label.sample] for label in labels], dtype=np.intp)
    membership = sparse.csr_matrix(
        (np.ones(len(labels), dtype=np.int64), (aggregate_index, np.arange(len(labels)))),
        shape=(len(sample_names), len(labels)),
    )
    aggregate = membership @ counts
    if aggregate.nnz > MAX_RESULT_ROWS:
        raise ApiError(413, "PSEUDOBULK_COUNTS_LIMIT",
                       "Pseudobulk output exceeds 200,000 nonzero counts. Select one cluster or a smaller matrix.")
    aggregate.sort_indices()
    sample_rows, feature_columns = aggregate.nonzero()
    raw_counts = [{
        "sample_index": int(row) + 1, "feature_index": features[int(col)]["feature_index"], "count": int(count),
    } for row, col, count in zip(sample_rows, feature_columns, aggregate.data, strict=True)]
    sample_cells = np.bincount(aggregate_index, minlength=len(sample_names))
    library_sizes = np.asarray(aggregate.sum(axis=1)).ravel()
    samples: list[dict] = [{
        "sample_index": i + 1, "sample": name, "condition": sample_labels[name].condition,
        "cell_count": int(sample_cells[i]), "library_counts": int(library_sizes[i]),
    } for i, name in enumerate(sample_names)]
    design = None
    if paired or adjust_batch:
        for sample in samples:
            label = sample_labels[sample["sample"]]
            sample.update(pair=label.pair or None, batch=label.batch or None)
        design = _model_design(samples, test, reference, minimum, paired=paired, adjust_batch=adjust_batch)
    indices_a = [i for i, s in enumerate(samples) if s["condition"] == test and s.get("included_in_model", True)]
    indices_b = [i for i, s in enumerate(samples) if s["condition"] == reference and s.get("included_in_model", True)]
    na, nb = len(indices_a), len(indices_b)
    summary = {"group": test, "reference": reference, "replicates_group": na, "replicates_reference": nb,
               "cells_group": sum(samples[i]["cell_count"] for i in indices_a),
               "cells_reference": sum(samples[i]["cell_count"] for i in indices_b),
               "tested_features": 0, "status": "computed"}
    if design is not None and design.report["status"] != "computed":
        summary["status"] = design.report["status"]
        return [], [summary], samples, raw_counts, design.report
    if min(na, nb) < minimum:
        summary["status"] = "insufficient_biological_replicates"
        return [], [summary], samples, raw_counts, None

    scaled = sparse.diags(PSEUDOBULK_TARGET / library_sizes) @ aggregate
    output = []
    model_rows = sorted([*indices_a, *indices_b])
    for start in range(0, len(features), 256):
        batch = scaled[:, start:start + 256].toarray()
        raw_a, raw_b = batch[indices_a], batch[indices_b]
        avg_a, avg_b = raw_a.mean(axis=0), raw_b.mean(axis=0)
        fractions_a, fractions_b = np.mean(raw_a > 0, axis=0), np.mean(raw_b > 0, axis=0)
        if design is not None:
            effects, fits = _fit_linear(batch[model_rows], design)
            for i, feature in enumerate(features[start:start + 256]):
                output.append(_row(feature, test, reference, float(avg_a[i]), float(avg_b[i]),
                                   float(fractions_a[i]), float(fractions_b[i]), float(effects[i]), **fits[i]))
            continue
        a, b = np.log2(1 + raw_a), np.log2(1 + raw_b)
        effects = a.mean(axis=0) - b.mean(axis=0)
        # Constant groups have exactly zero residual variance. Center from a
        # measured value to avoid roundoff variance from summing identical logs.
        var_a = (a - a[:1]).var(axis=0, ddof=1) / na
        var_b = (b - b[:1]).var(axis=0, ddof=1) / nb
        for i, feature in enumerate(features[start:start + 256]):
            va, vb = float(var_a[i]), float(var_b[i])
            effect = float(effects[i])
            fit: dict = {"status": "not_detected" if not (avg_a[i] or avg_b[i]) else "zero_within_group_variance"}
            if va + vb > 0:
                se = math.sqrt(va + vb)
                dof = (va + vb)**2 / (va**2 / (na - 1) + vb**2 / (nb - 1))
                statistic = effect / se
                p = float(2 * special.stdtr(dof, -abs(statistic)))
                half_width = float(special.stdtrit(dof, .975)) * se
                fit = {"status": "tested", "statistic": statistic, "p_value": p,
                       "effect_ci95_lower": effect - half_width, "effect_ci95_upper": effect + half_width}
            output.append(_row(feature, test, reference, float(avg_a[i]), float(avg_b[i]),
                               float(fractions_a[i]), float(fractions_b[i]), effect, **fit))
    _bh(output)
    _order(output, markers=False)
    summary["tested_features"] = sum(row["p_value"] is not None for row in output)
    if not summary["tested_features"]:
        summary["status"] = "no_testable_features"
    return output, [summary], samples, raw_counts, design.report if design else None


def analyze(matrix: bytes, metadata: bytes, *, mode: str = "markers", orientation: str = "features_by_cells",
            target_sum: float = 10_000.0, min_cells_per_cluster: int = 3, cluster: str | None = None,
            test_condition: str | None = None, reference_condition: str | None = None,
            min_replicates: int = 3, paired: bool = False, adjust_batch: bool = False) -> dict:
    """Compare annotated cells or summarize raw counts by independent biological sample."""
    if mode not in {"markers", "contrast"}:
        raise invalid("Choose markers or contrast analysis.")
    if (type(target_sum) not in (int, float) or not 1e-6 <= target_sum <= 1e9
            or type(min_cells_per_cluster) is not int or not 3 <= min_cells_per_cluster <= single_cell_qc.MAX_AXIS):
        raise invalid("Set a finite target sum in 1e-6 to 1e9 and at least three cells per marker group.")
    if type(min_replicates) is not int or not 3 <= min_replicates <= MAX_SAMPLES // 2:
        raise invalid("A condition comparison requires between three and 250 independent samples per condition.")
    if any(value is not None and not _identifier(value) for value in (cluster, test_condition, reference_condition)):
        raise invalid("Use nonempty printable group identifiers.")
    if type(paired) is not bool or type(adjust_batch) is not bool:
        raise invalid("Set paired and adjust_batch as booleans.")
    if mode == "contrast" and (test_condition is None or reference_condition is None or test_condition == reference_condition):
        raise invalid("Supply two distinct condition names for differential expression.")
    if mode == "markers" and (test_condition is not None or reference_condition is not None or paired or adjust_batch):
        raise invalid("Use the contrast mode for conditions, pairs, or batch adjustment.")

    qc, counts = single_cell_qc.analyze_with_counts(matrix, orientation=orientation)
    if any(cell["barcode"] is None for cell in qc["cells"]):
        raise invalid("Cell expression comparisons require barcode annotations for the count matrix.")
    barcodes = [cell["barcode"] for cell in qc["cells"]]
    annotations = _read_labels(metadata, barcodes, mode, mode == "markers" or cluster is not None,
                               paired=paired, adjust_batch=adjust_batch)
    kept = [label for label in annotations.values() if label.kept]
    if cluster is not None and not any(label.cluster == cluster for label in kept):
        raise invalid("The requested cluster has no eligible cells in the metadata.")
    if mode == "contrast":
        per_sample: dict[str, tuple[str, str, str]] = {}
        for label in kept:
            assignment = (label.condition, label.pair, label.batch)
            saved = per_sample.setdefault(label.sample, assignment)
            if saved[0] != label.condition:
                raise invalid("Each biological sample must belong to exactly one condition in an independent contrast.")
            if saved != assignment:
                raise invalid("Each biological sample must have exactly one pair and batch assignment.")
        if not {test_condition, reference_condition}.issubset(saved[0] for saved in per_sample.values()):
            raise invalid("The named conditions must both appear in eligible cell metadata.")
        if paired:
            pair_conditions = [(pair, condition) for condition, pair, _ in per_sample.values()
                               if condition in {test_condition, reference_condition}]
            if len(pair_conditions) != len(set(pair_conditions)):
                raise invalid("Each pair must have at most one biological sample per contrast condition.")

    selector = [i for i, feature in enumerate(qc["features"]) if feature["feature_type"] in (None, "Gene Expression")]
    features = [qc["features"][i] for i in selector]
    excluded: Counter[str] = Counter()
    selected: list[int] = []
    labels: list[CellLabel] = []
    for i, cell in enumerate(qc["cells"]):
        metadata_label = annotations.get(cell["barcode"])
        if metadata_label is None:
            excluded["unlabeled"] += 1
        elif not metadata_label.kept:
            excluded["marked_excluded"] += 1
        elif mode == "markers" and not metadata_label.cluster:
            excluded["missing_cluster"] += 1
        elif mode == "contrast" and cluster is not None and metadata_label.cluster != cluster:
            excluded["other_cluster"] += 1
        elif mode == "contrast" and metadata_label.condition not in {test_condition, reference_condition}:
            excluded["other_condition"] += 1
        elif not cell["expression_counts"]:
            excluded["zero_expression"] += 1
        else:
            selected.append(i)
            labels.append(metadata_label)

    expression = counts[selected][:, selector].tocsr()
    design = None
    if mode == "markers":
        rows, groups, samples = _markers(expression, features, [label.cluster for label in labels],
                                         cluster, min_cells_per_cluster, float(target_sum))
        raw_counts: list[dict] = []
        method = {
            "test": "mann_whitney_u_two_sided_asymptotic_tie_and_continuity_corrected",
            "comparison_unit": "cell", "inference": "exploratory_markers_only",
            "normalization": "library_size_scaled", "target_sum": float(target_sum),
            "log2_fold_change": "log2((mean_scaled_group + 1) / (mean_scaled_reference + 1))",
            "detection_fraction_unit": "cells", "multiple_testing": "benjamini_hochberg_within_each_cluster",
        }
        limitations = [(
            "Cluster marker p-values are descriptive and may be optimistic because clustering can use the same "
            "genes and cells from one sample are correlated."
        )]
    else:
        assert test_condition is not None and reference_condition is not None
        rows, groups, samples, raw_counts, design = _contrast(
            expression, features, labels, test_condition, reference_condition, min_replicates,
            paired=paired, adjust_batch=adjust_batch,
        )
        method = {
            "test": "welch_t_two_sided", "comparison_unit": "biological_sample",
            "normalization": "pseudobulk_log2_cpm_plus_1", "target_sum": PSEUDOBULK_TARGET,
            "log2_fold_change": "mean(log2(CPM+1)) group minus reference",
            "detection_fraction_unit": "pseudobulk_samples", "multiple_testing": "benjamini_hochberg_across_tested_genes",
        }
        limitations = [
            ("The contrast assumes independently sampled biological replicates and approximately normal transformed "
             "expression within each condition."),
            "Batch adjustment, paired samples, count-based models, and composition normalization are outside this contrast.",
            "Strong compositional shifts and little replication can affect interpretation.",
        ]
        if design is not None:
            method.update(test="pseudobulk_linear_model_t_two_sided", formula=design["formula"],
                          log2_fold_change="condition coefficient on log2(CPM+1), direction test minus reference")
            limitations = [
                ("The linear model assumes independent replicate errors after fixed-effect adjustment, with approximately "
                 "normal residuals and common residual variance."),
                "Batch adjustment models a categorical covariate without changing original or pseudobulk counts.",
                "Count models, interaction terms and composition normalization require other methods.",
                "Strong compositional shifts and little replication can affect interpretation.",
            ]
        if cluster is None:
            limitations.append("All eligible cells are pooled by sample, so changes in cell composition can affect the contrast.")
    warnings = []
    if "features" not in qc["source_files"]:
        warnings.append("FEATURE_LABELS_UNAVAILABLE")
    if excluded["unlabeled"]:
        warnings.append("UNLABELED_CELLS_EXCLUDED")
    for state, warning in (
        ("insufficient_cells", "INSUFFICIENT_CELLS_FOR_MARKERS"),
        ("insufficient_biological_replicates", "INSUFFICIENT_BIOLOGICAL_REPLICATES"),
        ("insufficient_complete_pairs", "INSUFFICIENT_COMPLETE_PAIRS"),
        ("insufficient_design_residual_df", "INSUFFICIENT_DESIGN_RESIDUAL_DF"),
        ("no_testable_features", "NO_TESTABLE_EXPRESSION_FEATURES"),
    ):
        if any(group["status"] == state for group in groups):
            warnings.append(warning)
    if not groups:
        warnings.append("INSUFFICIENT_CELLS_FOR_MARKERS")
    if design is not None:
        if design["excluded_sample_indices"]:
            warnings.append("INCOMPLETE_PAIRS_EXCLUDED")
        if design["aliased_columns"]:
            warnings.append("ALIASED_BATCH_LEVELS_ABSORBED")
        if design["batch_adjustment"] == "single_observed_batch":
            warnings.append("SINGLE_BATCH_NO_ADJUSTMENT_NEEDED")
    sample_features = [
        {key: feature[key] for key in ("feature_index", "feature_id", "symbol")}
        for feature in features
    ] if mode == "contrast" else []
    report = {
        "analysis_version": LINEAR_MODEL_VERSION if design is not None else VERSION,
        "input_media_type": qc["input_media_type"], "validation": "not_assessed",
        "status": "partial_analysis" if not groups or any(
            group["status"] != "computed" for group in groups
        ) else "expression_complete", "mode": mode,
        "analysis_options": {
            "mode": mode, "orientation": orientation, "target_sum": float(target_sum),
            "min_cells_per_cluster": min_cells_per_cluster, "cluster": cluster,
            "test_condition": test_condition, "reference_condition": reference_condition,
            "min_replicates": min_replicates,
        },
        "summary": {
            "input_cells": len(barcodes), "included_cells": len(selected), "excluded_cells": dict(sorted(excluded.items())),
            "expression_features": len(features), "non_expression_features": counts.shape[1] - len(features),
            "result_rows": len(rows), "tested_rows": sum(row["p_value"] is not None for row in rows),
            "biological_samples": len(samples),
        },
        "source_sha256": sha256(matrix).hexdigest(),
        "source_files": {**qc["source_files"], "metadata": {
            "filename": "cell-metadata.tsv", "bytes": len(metadata), "sha256": sha256(metadata).hexdigest(),
        }},
        "method": method, "method_sources": METHOD_SOURCES, "rows": rows, "groups": groups,
        "samples": samples, "pseudobulk_counts": raw_counts, "pseudobulk_features": sample_features,
        "warnings": warnings, "limitations": limitations,
    }
    if design is not None:
        report["design"] = design
        report["analysis_options"].update(paired=paired, adjust_batch=adjust_batch)
        modeled = [sample for sample in samples if sample["included_in_model"]]
        report["summary"].update(modeled_biological_samples=len(modeled), modeled_cells=sum(s["cell_count"] for s in modeled))
    return report
