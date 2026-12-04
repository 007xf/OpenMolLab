"""Marker-free ambient RNA estimation by cross-fitted reciprocal depletion."""
from __future__ import annotations

import sqlite3
from fractions import Fraction
from statistics import median

import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial.distance import cdist

from .single_cell_auto import MAX_AMBIENT_FRACTION, wilson_interval
from .single_cell_downstream import cluster

METHOD = "crossfit_expression_group_ambient_enrichment"
MIN_CELLS = 32
MIN_CELL_UMIS = 30
MIN_BACKGROUND_UMIS = 300
MIN_GROUP_CELLS = 6
MIN_ANCHOR_UMIS = 12
MIN_BACKGROUND_GENE_UMIS = 12
MIN_BACKGROUND_MARKER_UMIS = 40
MIN_MARKERS = 2
MAX_MARKERS = 12
MAX_ANCHORS = 160
MAX_CELLS = 12_000
MAX_ENTRIES = 2_000_000
MAX_GENES = 100_000
SPLIT_SEED = 4571

LIMITS = {
    "minimum_eligible_cells": MIN_CELLS,
    "minimum_cell_umis": MIN_CELL_UMIS,
    "minimum_background_umis": MIN_BACKGROUND_UMIS,
    "minimum_cells_per_group_and_fold": MIN_GROUP_CELLS,
    "minimum_background_markers_per_group_and_fold": MIN_MARKERS,
    "minimum_background_marker_umis_per_group_and_fold": MIN_BACKGROUND_MARKER_UMIS,
    "maximum_cells": MAX_CELLS,
    "maximum_features": MAX_GENES,
    "maximum_nonzero_entries": MAX_ENTRIES,
}

ASSUMPTIONS = [
    "The selected low-depth droplets approximate the background composition of the called cells.",
    "Strongly depleted genes in a well-separated expression group are assumed to have negligible endogenous expression in that group.",
    "The estimate is a single library-wide fraction. Distinct contamination across expression groups can make it unusable.",
    "The envelope summarizes held-out sampling uncertainty and does not include bias from the depletion assumption.",
]


def _load_counts(db: sqlite3.Connection, cells: list[tuple[bytes, int]], genes: int) -> csr_matrix | None:
    where = """FROM droplet_counts d JOIN called c USING (barcode) WHERE c.depth>=?"""
    bounded = db.execute(f"SELECT count(*) FROM (SELECT 1 {where} LIMIT ?)", (MIN_CELL_UMIS, MAX_ENTRIES + 1)).fetchone()[0]
    if bounded > MAX_ENTRIES:
        return None
    lookup = {barcode: i for i, (barcode, _) in enumerate(cells)}
    cursor = db.execute(f"SELECT d.barcode,d.gene,d.n {where} ORDER BY d.barcode,d.gene", (MIN_CELL_UMIS,))
    observations = np.fromiter(
        ((lookup[barcode], gene - 1, n) for barcode, gene, n in cursor),
        dtype=[("rows", "i4"), ("columns", "i4"), ("counts", "i8")], count=bounded,
    )
    return csr_matrix((observations["counts"], (observations["rows"], observations["columns"])),
                      shape=(len(cells), genes))


def _anchors(matrix: csr_matrix, depths: np.ndarray, discovery: np.ndarray, features: np.ndarray) -> np.ndarray:
    train = matrix[discovery][:, features]
    support = np.asarray(train.getnnz(axis=0)).ravel() >= 4
    profiles = train.multiply(1.0 / depths[discovery, None]).tocsr()
    mean = np.asarray(profiles.mean(axis=0)).ravel()
    dispersion = np.asarray(profiles.power(2).mean(axis=0)).ravel() - mean**2
    chosen = np.flatnonzero(support)
    ordered = chosen[np.argsort(-dispersion[chosen], kind="stable")]
    return features[ordered[:MAX_ANCHORS]]


def _split_groups(matrix: csr_matrix, depths: np.ndarray, discovery: np.ndarray, test: np.ndarray,
                  anchor_features: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray], dict] | None:
    ids = _anchors(matrix, depths, discovery, anchor_features)
    if ids.size < 2:
        return None
    anchor_counts = matrix[:, ids].toarray().astype(np.float64)
    totals = anchor_counts.sum(axis=1)
    sufficient = totals >= MIN_ANCHOR_UMIS
    fit = discovery[sufficient[discovery]]
    if fit.size < 2 * MIN_GROUP_CELLS:
        return None
    composition = np.sqrt(anchor_counts / np.maximum(1, totals[:, None]))
    labels, training = cluster(composition[fit], 2, SPLIT_SEED)
    if labels is None or min(training["cluster_sizes"]) < MIN_GROUP_CELLS:
        return None
    centers = np.asarray(training["centers"])
    distance = float(np.linalg.norm(centers[0] - centers[1]))
    training_groups = [fit[labels == label] for label in (1, 2)]
    radii = [float(np.quantile(np.linalg.norm(composition[indices] - center, axis=1), .8))
             for indices, center in zip(training_groups, centers, strict=True)]
    if distance < max(.22, 2.5 * max(radii)):
        return None

    distances = cdist(composition[test], centers, "sqeuclidean")
    closest = distances.argmin(axis=1)
    margin = np.abs(distances[:, 0] - distances[:, 1]) / np.maximum(1e-12, distances.sum(axis=1))
    reliable = sufficient[test] & (margin >= .35)
    test_groups = [test[(closest == i) & reliable] for i in (0, 1)]
    if min(map(len, test_groups)) < MIN_GROUP_CELLS or sum(map(len, test_groups)) * 4 < len(test) * 3:
        return None
    return training_groups, test_groups, {
        "anchor_features": int(ids.size), "center_distance": distance, "group_radius_80pct": radii,
        "heldout_unassigned_cells": len(test) - sum(map(len, test_groups)),
    }


def _pool(matrix: csr_matrix, depths: np.ndarray, indices: np.ndarray) -> tuple[np.ndarray, int]:
    return np.asarray(matrix[indices].sum(axis=0)).ravel(), int(depths[indices].sum())


def _ratio_interval(cell_umis: int, cell_total: int, ambient_umis: int, ambient_total: int) -> tuple[float, float]:
    cell_lower, cell_upper = wilson_interval(cell_umis, cell_total)
    background_lower, background_upper = wilson_interval(ambient_umis, ambient_total)
    return cell_lower / background_upper, cell_upper / background_lower


def _reciprocal_estimate(
    train: tuple[np.ndarray, int], reciprocal_train: tuple[np.ndarray, int],
    heldout: tuple[np.ndarray, int], reciprocal_heldout: tuple[np.ndarray, int],
    background: np.ndarray, background_umis: int, candidates: np.ndarray, genes: list[tuple[str, str]],
) -> tuple[Fraction | None, dict]:
    counts, depth = train
    reciprocal, reciprocal_depth = reciprocal_train
    lower = counts / depth
    higher = reciprocal / reciprocal_depth
    ambient = background / background_umis
    eligible = candidates[
        (background[candidates] >= MIN_BACKGROUND_GENE_UMIS)
        & (reciprocal[candidates] >= 20)
        & (higher[candidates] >= .015)
        & (higher[candidates] >= 4 * lower[candidates])
        & (lower[candidates] <= .55 * ambient[candidates])
        & (higher[candidates] > ambient[candidates])
    ]
    ordered = eligible[np.argsort(-background[eligible], kind="stable")][:MAX_MARKERS]
    marker_mass = int(background[ordered].sum())
    summary = {
        "marker_gene_ids": [genes[int(g)][0] for g in ordered],
        "background_marker_umis": marker_mass,
        "discovery_group_umis": depth,
        "heldout_group_umis": heldout[1],
    }
    if len(ordered) < MIN_MARKERS or marker_mass < MIN_BACKGROUND_MARKER_UMIS or marker_mass * 20 < background_umis:
        return None, {**summary, "status": "insufficient_marker_free_markers"}

    low, total = heldout
    high, high_total = reciprocal_heldout
    low_mass, high_mass = int(low[ordered].sum()), int(high[ordered].sum())
    ratio = Fraction(low_mass * background_umis, total * marker_mass)
    low_interval, high_interval = _ratio_interval(low_mass, total, marker_mass, background_umis)
    summary.update(heldout_marker_umis=low_mass, reciprocal_heldout_marker_umis=high_mass,
                   estimate=float(ratio), approx_sampling_interval_95=[low_interval, high_interval])
    if high_mass < 20 or high_mass / high_total < max(3 * low_mass / total, marker_mass / background_umis):
        return None, {**summary, "status": "inconsistent_marker_free_estimates"}

    for gene in ordered:
        lower95, upper95 = _ratio_interval(int(low[gene]), total, int(background[gene]), background_umis)
        if ratio < lower95 - .04 or ratio > upper95 + .04:
            return None, {**summary, "status": "inconsistent_marker_free_estimates"}
    return ratio, {**summary, "status": "complete"}


def estimate_ambient_without_markers(db: sqlite3.Connection, genes: list[tuple[str, str]],
                                     background_umis: int) -> tuple[Fraction | None, dict]:
    """Cross-fit two reciprocal groups using non-overlapping grouping and marker features."""
    report: dict = {"method": METHOD, "background_umis": background_umis, "limits": LIMITS,
                    "assumptions": ASSUMPTIONS, "split_seed": SPLIT_SEED, "folds": []}
    if background_umis < MIN_BACKGROUND_UMIS:
        return None, {**report, "status": "insufficient_marker_free_background"}
    cells = db.execute("SELECT barcode,depth FROM called WHERE depth>=? ORDER BY barcode LIMIT ?",
                       (MIN_CELL_UMIS, MAX_CELLS + 1)).fetchall()
    report["eligible_cells"] = len(cells) if len(cells) <= MAX_CELLS else None
    if len(cells) > MAX_CELLS or len(genes) > MAX_GENES:
        return None, {**report, "status": "marker_free_input_too_large"}
    if len(cells) < MIN_CELLS:
        return None, {**report, "status": "insufficient_marker_free_cells"}
    matrix = _load_counts(db, cells, len(genes))
    if matrix is None:
        return None, {**report, "status": "marker_free_input_too_large"}
    background = np.zeros(len(genes), dtype=np.int64)
    for gene, count in db.execute("SELECT gene,n FROM ambient_counts"):
        background[gene - 1] = count
    if background.sum() != background_umis:
        return None, {**report, "status": "inconsistent_marker_free_estimates"}
    depths = np.asarray([depth for _, depth in cells], dtype=np.int64)
    shuffled = np.random.default_rng(SPLIT_SEED).permutation(len(cells))
    halves = tuple(np.sort(shuffled[i::2]) for i in (0, 1))
    pools = tuple(np.arange(i, len(genes), 2) for i in (0, 1))
    estimates = []
    intervals = []
    for parity, (anchors, candidates) in enumerate((pools, pools[::-1])):
        for holdout_side, (test, discovery) in enumerate((halves, halves[::-1])):
            fold: dict = {"anchor_feature_index_parity": parity, "heldout_cell_split": holdout_side}
            report["folds"].append(fold)
            result = _split_groups(matrix, depths, discovery, test, anchors)
            if result is None:
                fold["status"] = "unresolved_marker_free_groups"
                return None, {**report, "status": "unresolved_marker_free_groups"}
            training_groups, test_groups, details = result
            fold.update(details, groups=[])
            training = [_pool(matrix, depths, i) for i in training_groups]
            heldout = [_pool(matrix, depths, i) for i in test_groups]
            for group in (0, 1):
                estimate, component = _reciprocal_estimate(
                    training[group], training[1-group], heldout[group], heldout[1-group], background,
                    background_umis, candidates, genes,
                )
                component.update(discovery_cells=len(training_groups[group]), heldout_cells=len(test_groups[group]))
                fold["groups"].append(component)
                if estimate is None:
                    fold["status"] = component["status"]
                    return None, {**report, "status": component["status"]}
                estimates.append(estimate)
                intervals.append(component["approx_sampling_interval_95"])
            fold["status"] = "complete"

    fraction = median(estimates)
    low = min(x[0] for x in intervals)
    high = max(x[1] for x in intervals)
    report.update(estimate=float(fraction), heldout_estimate_range=[float(min(estimates)), float(max(estimates))],
                  heldout_sampling_interval_envelope=[low, high])
    if max(estimates) > MAX_AMBIENT_FRACTION:
        return None, {**report, "status": "estimate_outside_supported_range"}
    spread = max(estimates) - min(estimates)
    if spread > max(.08, .6 * fraction) or max(x[0] for x in intervals) > min(x[1] for x in intervals) + .015:
        return None, {**report, "status": "inconsistent_marker_free_estimates"}
    if high - low > .24 or (fraction == 0 and high > .05):
        return None, {**report, "status": "imprecise_marker_free_estimate"}
    return fraction, {**report, "status": "complete"}
