"""Conservative same-state doublet candidates from local RNA depth and richness."""
from __future__ import annotations

import csv
import math
import sqlite3
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

from . import single_cell_doublets, single_cell_downstream

HOMOTYPIC_SCORES = "homotypic-doublet-scores.csv"
MIN_BARCODES = 30
MIN_UMIS = single_cell_doublets.MIN_UMIS
MIN_REFERENCE = 12
MAX_FEATURES = 400
MAX_COMPONENTS = 8
MIN_DEPTH_RATIO = 1.55
MAX_DEPTH_RATIO = 2.8
MIN_DEPTH_Z = 4.0
MIN_LOCAL_MEDIAN_AGREEMENT = 0.75
MAX_PROFILE_RADIUS_RATIO = 2.0

COLUMNS = (
    "barcode", "raw_umis", "detected_genes", "reference_barcodes", "reference_median_umis",
    "reference_median_genes", "depth_ratio", "wide_depth_ratio", "depth_robust_z",
    "profile_radius_ratio", "expected_pair_detected_genes", "classification",
)


def state_projection(counts: csr_matrix, seed: int) -> tuple[np.ndarray | None, dict]:
    """Use Hellinger profiles to compare composition independent of added depth."""
    length = np.asarray(counts.sum(axis=1)).ravel()
    profiles = counts.multiply(1 / length[:, None]).tocsr()
    np.sqrt(profiles.data, out=profiles.data)
    prevalence = np.bincount(profiles.indices, minlength=profiles.shape[1])
    candidates = np.flatnonzero(prevalence >= max(3, math.ceil(len(length) * 0.04)))
    variance = np.asarray(profiles.power(2).mean(axis=0) - np.square(profiles.mean(axis=0))).ravel()
    usable = candidates[variance[candidates] > 1e-10]
    columns = usable[np.argsort(-variance[usable], kind="stable")[:MAX_FEATURES]]
    details = {"variable_features": int(columns.size), "principal_components": 0}
    if columns.size < 3:
        return None, {**details, "projection_status": "insufficient_variable_features"}
    projection = single_cell_downstream.project(profiles[:, columns], MAX_COMPONENTS, seed)
    details.update(projection_status=projection.report["status"], principal_components=projection.report["n_components"])
    return projection.values, details


def _neighbors(tree: cKDTree, point: np.ndarray, index: int, distances: np.ndarray,
               indices: np.ndarray, cutoff: int) -> np.ndarray:
    neighbors = indices[indices != index]
    ordered_distances = distances[indices != index]
    radius = float(ordered_distances[cutoff - 1])
    tolerance = 1e-12 * max(1.0, radius)
    if len(neighbors) > cutoff and ordered_distances[cutoff] <= radius + tolerance:
        # Include all geometric ties instead of making the score depend on their
        # arbitrary cKDTree ordering.
        tied = np.asarray(tree.query_ball_point(point, radius + tolerance), dtype=np.intp)
        return np.sort(tied[tied != index])
    return neighbors[:cutoff]


def _median_and_scale(values: np.ndarray, scale_floor: float) -> tuple[float, float]:
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return median, max(scale_floor, 1.4826 * mad)


def _pair_complexity(reference: csr_matrix) -> tuple[float, float]:
    """Expected gene union from two independently selected distinct neighbors."""
    number = reference.shape[0]
    _, detected = np.unique(reference.indices, return_counts=True)
    absent = number - detected
    probability = 1.0 - (absent * (absent - 1)) / (number * (number - 1))
    expected = float(probability.sum())
    # A descriptive occupancy tolerance, without treating genes as independent
    # evidence in a formal test.
    width = max(2.0, 2.5 * math.sqrt(float(np.dot(probability, 1 - probability))))
    return expected, width


def local_evidence(counts: csr_matrix, positions: np.ndarray) -> tuple[list[dict], dict]:
    n = len(positions)
    near_size = max(18, min(28, round(2 * math.sqrt(n))))
    wide_size = min(n - 1, math.ceil(1.65 * near_size))
    tree = cKDTree(positions)
    distances, indices = tree.query(positions, k=min(n, wide_size + 2))
    # Typical local density is measured without the query barcode. It rejects
    # isolated profile outliers whose apparent reference set spans other states.
    reference_radii = distances[:, near_size]
    log_depths = np.log(np.asarray(counts.sum(axis=1)).ravel())
    genes = np.diff(counts.indptr)
    rows: list[dict] = []
    for i, position in enumerate(positions):
        near = _neighbors(tree, position, i, distances[i], indices[i], near_size)
        wide = _neighbors(tree, position, i, distances[i], indices[i], wide_size)
        median, spread = _median_and_scale(log_depths[near], 0.08)
        broad_median, broad_spread = _median_and_scale(log_depths[wide], 0.08)
        depth_ratio = math.exp(log_depths[i] - median)
        wide_ratio = math.exp(log_depths[i] - broad_median)
        near_z = (log_depths[i] - median) / spread
        broad_z = (log_depths[i] - broad_median) / broad_spread
        # Once local depth is centered robustly, exclude other enriched-depth
        # barcodes from richness calibration so a candidate cohort cannot
        # become its own representative singlet baseline.
        parents = near[np.abs(log_depths[near] - median) < math.log(MIN_DEPTH_RATIO)]
        median_genes, gene_scale = _median_and_scale(genes[parents] if len(parents) else genes[near], 1.0)
        local_radius = float(np.median(reference_radii[near]))
        radius_ratio = float(reference_radii[i]) / max(local_radius, 1e-12)
        stable = (abs(median - broad_median) <= -math.log(MIN_LOCAL_MEDIAN_AGREEMENT)
                  and radius_ratio <= MAX_PROFILE_RADIUS_RATIO and len(parents) >= MIN_REFERENCE)
        expected = None
        depth_only = min(depth_ratio, wide_ratio) >= MIN_DEPTH_RATIO and min(near_z, broad_z) >= MIN_DEPTH_Z
        if not stable:
            label = "not_scored"
        elif not depth_only:
            label = "no_homotypic_evidence"
        else:
            expected, width = _pair_complexity(counts[parents])
            rich = genes[i] >= median_genes + max(2.0, 1.5 * gene_scale)
            plausible = max(depth_ratio, wide_ratio) <= MAX_DEPTH_RATIO and abs(genes[i] - expected) <= width
            label = "homotypic_doublet_candidate" if rich and plausible else "high_depth_unresolved"
        rows.append({
            "detected_genes": int(genes[i]), "reference_barcodes": len(parents),
            "reference_median_umis": round(math.exp(median), 6), "reference_median_genes": median_genes,
            "depth_ratio": round(depth_ratio, 8), "wide_depth_ratio": round(wide_ratio, 8),
            "depth_robust_z": round(min(near_z, broad_z), 8), "profile_radius_ratio": round(radius_ratio, 8),
            "expected_pair_detected_genes": round(expected, 6) if expected is not None else None,
            "classification": label,
        })
    return rows, {"neighbor_target": near_size, "wide_neighbor_target": wide_size}


def _write_scores(db: sqlite3.Connection, folder: Path, values: dict[bytes, dict]) -> None:
    with (folder / HOMOTYPIC_SCORES).open("w", encoding="ascii", newline="") as stream:
        writer = csv.DictWriter(stream, COLUMNS, lineterminator="\n")
        writer.writeheader()
        for barcode, depth in db.execute("SELECT barcode,depth FROM called ORDER BY ordinal"):
            writer.writerow({"barcode": barcode.decode("ascii"), "raw_umis": depth,
                             **values.get(barcode, {"classification": "not_scored"})})


def analyze(db: sqlite3.Connection, folder: Path, *, seed: int = 0) -> tuple[dict, list[str]]:
    single_cell_doublets.validate_options(None, seed)
    called, eligible = db.execute("SELECT count(*),coalesce(sum(depth>=?),0) FROM called", (MIN_UMIS,)).fetchone()
    summary: dict = {
        "method": "same_state_depth_and_gene_union_candidates",
        "input_matrix": "called_matrix_before_ambient_correction", "seed": seed,
        "called_barcodes": called, "eligible_barcodes": eligible, "scored_barcodes": 0,
        "candidate_doublets": 0, "high_depth_unresolved": 0,
        "minimum_barcodes": MIN_BARCODES, "minimum_umis_per_barcode": MIN_UMIS,
        "maximum_barcodes": single_cell_doublets.MAX_CELLS, "maximum_nonzero_entries": single_cell_doublets.MAX_ENTRIES,
        "minimum_depth_ratio": MIN_DEPTH_RATIO, "maximum_pair_depth_ratio": MAX_DEPTH_RATIO,
        "minimum_depth_robust_z": MIN_DEPTH_Z, "minimum_local_median_agreement": MIN_LOCAL_MEDIAN_AGREEMENT,
        "maximum_local_profile_radius_ratio": MAX_PROFILE_RADIUS_RATIO,
        "limitations": [
            "These candidates come from observed RNA depth, detected-gene richness, and compatible same-state expression.",
            "High-RNA singlets with overlapping counts and expression can produce the same evidence.",
            "Same-state doublets with saturated richness, low RNA content, or a small reference population can be missed.",
            "Candidate flags retain all barcodes and counts in the matrices.",
        ],
        "method_background": [
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC9204188/",
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC6853612/",
        ],
    }
    values: dict[bytes, dict] = {}
    if eligible < MIN_BARCODES:
        status = "insufficient_barcodes"
    elif eligible > single_cell_doublets.MAX_CELLS:
        status = "input_limit_exceeded"
    else:
        barcodes = {barcode: i for i, (barcode,) in enumerate(db.execute(
            "SELECT barcode FROM called WHERE depth>=? ORDER BY ordinal", (MIN_UMIS,)))}
        counts = single_cell_doublets.observed_matrix(db, barcodes)
        if counts is None:
            status = "input_limit_exceeded"
        else:
            positions, details = state_projection(counts, seed)
            summary.update(details)
            if positions is None:
                status = "expression_embedding_unavailable"
            else:
                rows, neighborhood = local_evidence(counts, positions)
                summary.update(neighborhood)
                values = {barcode: rows[index] for barcode, index in barcodes.items()}
                scored = sum(row["classification"] != "not_scored" for row in rows)
                status = "complete" if scored >= max(MIN_REFERENCE, math.ceil(eligible / 2)) else "insufficient_stable_neighborhoods"
                summary["scored_barcodes"] = scored
                summary["high_depth_unresolved"] = sum(row["classification"] == "high_depth_unresolved" for row in rows)
                if status == "complete":
                    summary["candidate_doublets"] = sum(row["classification"] == "homotypic_doublet_candidate" for row in rows)
                else:
                    for row in rows:
                        row["classification"] = "not_scored"
                    summary.update(scored_barcodes=0, high_depth_unresolved=0)
    _write_scores(db, folder, values)
    flags = [] if status == "complete" else {
        "insufficient_barcodes": ["INSUFFICIENT_HOMOTYPIC_BARCODES"],
        "input_limit_exceeded": ["HOMOTYPIC_INPUT_LIMIT_EXCEEDED"],
        "expression_embedding_unavailable": ["HOMOTYPIC_EXPRESSION_EMBEDDING_UNAVAILABLE"],
        "insufficient_stable_neighborhoods": ["INSUFFICIENT_HOMOTYPIC_NEIGHBORHOODS"],
    }[status]
    return {**summary, "status": status}, flags

