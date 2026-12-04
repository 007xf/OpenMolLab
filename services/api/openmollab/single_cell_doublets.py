"""Deterministic simulation and neighborhood scoring of expression doublets."""
from __future__ import annotations

import csv
import math
import sqlite3
from array import array
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix, vstack
from scipy.spatial import cKDTree

from . import single_cell_downstream
from .storage import ApiError

DOUBLET_SCORES = "doublet-scores.csv"
DEFAULT_EXPECTED_RATE = 0.08
MIN_CELLS = 30
MIN_UMIS = 10
MAX_CELLS = 12_000
MAX_ENTRIES = 3_000_000
MAX_FEATURES = 500
MAX_COMPONENTS = 15
SIMULATION_RATIO = 2
MIN_NEIGHBOR_ENRICHMENT = 3.0
MIN_PARENT_PROFILE_DISTANCE_RATIO = 3.0


def validate_options(expected_rate: float | None, seed: int) -> float:
    if expected_rate is not None and (type(expected_rate) not in (float, int) or not 0 < expected_rate < 0.5):
        raise ApiError(422, "INVALID_DOUBLET_OPTIONS", "Set a finite expected doublet rate greater than 0 and below 0.5.")
    if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
        raise ApiError(422, "INVALID_DOUBLET_OPTIONS", "Set a doublet seed between 0 and 4294967295.")
    return DEFAULT_EXPECTED_RATE if expected_rate is None else float(expected_rate)


def observed_matrix(db: sqlite3.Connection, barcodes: dict[bytes, int]) -> csr_matrix | None:
    rows, columns, values = array("i"), array("i"), array("d")
    counts = db.execute("""SELECT c.barcode,d.gene,d.n FROM called c
                           JOIN droplet_counts d ON c.barcode=d.barcode WHERE c.depth>=?""", (MIN_UMIS,))
    for barcode, gene, count in counts:
        if len(values) == MAX_ENTRIES:
            return None
        rows.append(barcodes[barcode])
        columns.append(gene - 1)
        values.append(count)
    active, compact = np.unique(np.asarray(columns), return_inverse=True)
    return csr_matrix((np.asarray(values), (np.asarray(rows), compact)), shape=(len(barcodes), active.size))


def embedding(observed: csr_matrix, seed: int) -> tuple[np.ndarray | None, dict]:
    normalized, library_sizes = single_cell_downstream.normalize(observed, 10_000)
    variance = np.asarray(normalized.power(2).mean(axis=0) - np.square(normalized.mean(axis=0))).ravel()
    usable = np.flatnonzero(variance > 1e-10)
    columns = usable[np.argsort(-variance[usable], kind="stable")[:MAX_FEATURES]]
    detail: dict = {"variable_features": int(columns.size), "principal_components": 0}
    if columns.size < 3:
        return None, {**detail, "projection_status": "insufficient_variable_features"}

    rng = np.random.default_rng(seed)
    cells = observed.shape[0]
    simulations = SIMULATION_RATIO * cells
    left = rng.integers(cells, size=simulations)
    right = rng.integers(cells - 1, size=simulations)
    right += right >= left
    selected = observed[:, columns]
    simulated = (selected[left] + selected[right]).tocsr()
    scales = 10_000 / (library_sizes[left] + library_sizes[right])
    simulated.data *= np.repeat(scales, np.diff(simulated.indptr))
    np.log1p(simulated.data, out=simulated.data)
    profiles = vstack((normalized[:, columns], simulated), format="csr")
    projection = single_cell_downstream.project(profiles, MAX_COMPONENTS, seed)
    detail = {
        **detail, "projection_status": projection.report["status"],
        "principal_components": projection.report["n_components"],
        "simulated_transcriptomes": simulations,
    }
    if projection.values is None:
        return None, detail
    positions = projection.values
    rank = max(5, min(15, round(math.sqrt(cells))))
    originals = positions[:cells]
    radii = cKDTree(originals).query(originals, k=rank + 1)[0][:, -1]
    separation = np.linalg.norm(originals[left] - originals[right], axis=1)
    # Similar parent cells generate narrower noise around existing states. These
    # mixtures are excluded so density alone cannot make those states doublets.
    separated = separation > np.maximum(MIN_PARENT_PROFILE_DISTANCE_RATIO * np.maximum(radii[left], radii[right]), 1e-10)
    eligible = int(np.count_nonzero(separated))
    detail.update(eligible_simulations=eligible, parent_neighbor_rank=rank,
                  minimum_parent_profile_distance_ratio=MIN_PARENT_PROFILE_DISTANCE_RATIO)
    if eligible < max(MIN_CELLS, math.ceil(cells / 5)):
        return None, {**detail, "projection_status": "insufficient_parent_profile_separation"}
    return np.concatenate((originals, positions[cells:][separated])), detail


def simulation_neighbor_fraction(positions: np.ndarray, observed: int, k: int) -> np.ndarray:
    tree = cKDTree(positions)
    fractions = np.empty(len(positions))
    unique, groups, multiplicity = np.unique(positions, axis=0, return_inverse=True, return_counts=True)
    crowded = multiplicity[groups] > k
    if np.any(crowded):
        # With k colocated neighbors, look up the tied neighborhood once per distinct position.
        sizes = np.zeros(len(unique), dtype=np.intp)
        simulations = np.zeros(len(unique), dtype=np.intp)
        for group in np.flatnonzero(multiplicity > k):
            tied = tree.query_ball_point(unique[group], 1e-12)
            sizes[group] = len(tied)
            simulations[group] = np.count_nonzero(np.asarray(tied) >= observed)
        rows = np.flatnonzero(crowded)
        fractions[rows] = (simulations[groups[rows]] - (rows >= observed)) / (sizes[groups[rows]] - 1)
    # Search in batches to cap the number of retained indices and distances.
    remaining = np.flatnonzero(~crowded)
    for start in range(0, len(remaining), 256):
        rows = remaining[start:start + 256]
        distances, neighbors = tree.query(positions[rows], k=k + 2)
        for i, distance, indices in zip(rows, distances, neighbors, strict=True):
            keep = indices != i
            distance, indices = distance[keep], indices[keep]
            radius = float(distance[k - 1])
            tol = 1e-12 * max(1.0, radius)
            if distance[k] > radius + tol:
                simulated = float(np.count_nonzero(indices[:k] >= observed))
            else:
                # Fractional weights for ties avoid favoring early barcodes or simulated rows.
                around = np.asarray(tree.query_ball_point(positions[i], radius + tol), dtype=np.intp)
                around = around[around != i]
                actual = np.linalg.norm(positions[around] - positions[i], axis=1)
                closer = actual < radius - tol
                boundary = around[~closer]
                simulated = float(np.count_nonzero(around[closer] >= observed))
                simulated += (k - np.count_nonzero(closer)) * np.count_nonzero(boundary >= observed) / len(boundary)
            fractions[i] = min(1.0, max(0.0, simulated / k))
    return fractions


def supported_threshold(simulated_fractions: np.ndarray, simulation_ratio: float) -> float | None:
    # Require threefold enrichment in simulated-neighbor odds, with a supported
    # group of positive simulated controls under that same decision boundary.
    odds = simulation_ratio * MIN_NEIGHBOR_ENRICHMENT
    cutoff = odds / (1 + odds)
    support = max(5, math.ceil(len(simulated_fractions) * 0.10))
    return cutoff if np.count_nonzero(simulated_fractions >= cutoff) >= support else None


def similarity_score(fractions: np.ndarray, k: int, expected_rate: float, simulation_ratio: float) -> np.ndarray:
    observed_neighbors = fractions * k
    density_ratio = (observed_neighbors + 0.5) / (k - observed_neighbors + 0.5) / simulation_ratio
    odds = density_ratio * expected_rate / (1 - expected_rate)
    return odds / (1 + odds)


def write_scores(db: sqlite3.Connection, folder: Path, values: dict[bytes, tuple[float, float, str]]) -> None:
    with (folder / DOUBLET_SCORES).open("w", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("barcode", "raw_umis", "score", "simulated_neighbor_fraction", "classification"))
        for barcode, depth in db.execute("SELECT barcode,depth FROM called ORDER BY ordinal"):
            score, fraction, label = values.get(barcode, (None, None, "not_scored"))
            writer.writerow((barcode.decode("ascii"), depth, score, fraction, label))


def analyze(db: sqlite3.Connection, folder: Path, *, expected_rate: float | None = None, seed: int = 0) -> tuple[dict, list[str]]:
    expected = validate_options(expected_rate, seed)
    called, eligible = db.execute("SELECT count(*),coalesce(sum(depth>=?),0) FROM called", (MIN_UMIS,)).fetchone()
    summary: dict = {
        "method": "simulated_expression_mixtures_knn", "input_matrix": "called_matrix_before_ambient_correction",
        "expected_rate": expected, "expected_rate_source": "default" if expected_rate is None else "provided",
        "seed": seed, "called_barcodes": called, "eligible_barcodes": eligible, "scored_barcodes": 0,
        "predicted_doublets": 0, "threshold": None,
        "minimum_barcodes": MIN_CELLS, "minimum_umis_per_barcode": MIN_UMIS, "maximum_barcodes": MAX_CELLS,
        "maximum_nonzero_entries": MAX_ENTRIES, "minimum_simulated_neighbor_odds_enrichment": MIN_NEIGHBOR_ENRICHMENT,
        "limitations": [
            "Expression similarity primarily detects mixtures of distinct profiles; same-state doublets may be missed.",
            "The prior rescales neighborhood scores. It does not fix the number of calls or estimate the true doublet rate.",
            "These are heuristic scores and flags. All observed barcodes remain in the count matrices.",
        ],
    }
    scores: dict[bytes, tuple[float, float, str]] = {}
    flags: list[str] = []
    if eligible < MIN_CELLS:
        status = "insufficient_barcodes"
        flags.append("INSUFFICIENT_DOUBLET_BARCODES")
    elif eligible > MAX_CELLS:
        status = "input_limit_exceeded"
        flags.append("DOUBLET_INPUT_LIMIT_EXCEEDED")
    else:
        barcodes = {barcode: i for i, (barcode,) in enumerate(db.execute(
            "SELECT barcode FROM called WHERE depth>=? ORDER BY ordinal", (MIN_UMIS,)))}
        counts = observed_matrix(db, barcodes)
        if counts is None:
            status = "input_limit_exceeded"
            flags.append("DOUBLET_INPUT_LIMIT_EXCEEDED")
        else:
            positions, stage = embedding(counts, seed)
            summary.update(stage)
            if positions is None:
                if stage["projection_status"] == "insufficient_parent_profile_separation":
                    status = "insufficient_parent_profile_separation"
                    flags.append("DOUBLET_PARENT_PROFILES_NOT_SEPARATED")
                else:
                    status = "expression_embedding_unavailable"
                    flags.append("DOUBLET_EXPRESSION_EMBEDDING_UNAVAILABLE")
            else:
                ratio = (len(positions) - eligible) / eligible
                k = max(10, min(60, round(0.5 * (1 + ratio) * math.sqrt(eligible))))
                fractions = simulation_neighbor_fraction(positions, eligible, k)
                similarities = similarity_score(fractions, k, expected, ratio)
                cutoff = supported_threshold(fractions[eligible:], ratio)
                status = "complete" if cutoff is not None else "threshold_unresolved"
                if cutoff is None:
                    flags.append("DOUBLET_THRESHOLD_UNRESOLVED")
                else:
                    summary["threshold"] = float(similarity_score(np.asarray([cutoff]), k, expected, ratio)[0])
                    summary["simulated_neighbor_fraction_threshold"] = cutoff
                    summary["detectable_simulated_fraction"] = float(np.mean(fractions[eligible:] >= cutoff))
                scores = {
                    barcode: (round(float(similarities[index]), 12), round(float(fractions[index]), 12),
                              "unclassified" if cutoff is None else
                              "predicted_doublet" if fractions[index] >= cutoff else "no_doublet_evidence")
                    for barcode, index in barcodes.items()
                }
                summary.update(scored_barcodes=len(scores), neighbor_count=k, eligible_simulation_ratio=ratio,
                               predicted_doublets=sum(label == "predicted_doublet" for _, _, label in scores.values()))
    write_scores(db, folder, scores)
    return {**summary, "status": status}, flags
