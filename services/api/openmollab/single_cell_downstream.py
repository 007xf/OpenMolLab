"""Sparse filtering, library-size normalization, centered PCA and k-means."""

from __future__ import annotations

import base64
import binascii
import gzip
import io
import math
from dataclasses import dataclass
from itertools import pairwise
from zlib import error as ZlibError

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import ArpackError, LinearOperator, svds
from scipy.spatial.distance import cdist

from . import single_cell_qc
from .storage import ApiError

VERSION = "single_cell_downstream_v1"
ENCODING = "gzip+base64-csr-u32-f64-le"
MAX_COMPONENTS = 50
MAX_CLUSTERS = 50
DENSE_PCA_ELEMENTS = 250_000
KMEANS_RESTARTS = 8
KMEANS_MAX_ITER = 100


class Filters:
    """Explicit cell and feature filters applied to gene-expression observations."""

    def __init__(self, min_counts: int, min_features: int, max_mito_pct: float | None, min_cells_per_feature: int):
        require_int(min_counts, 0, 2**53 - 1, "min_counts")
        require_int(min_features, 0, single_cell_qc.MAX_AXIS, "min_features")
        require_int(min_cells_per_feature, 1, single_cell_qc.MAX_AXIS, "min_cells_per_feature")
        if max_mito_pct is not None:
            require_float(max_mito_pct, 0, 100, "max_mito_pct")
        self.min_counts = min_counts
        self.min_features = min_features
        self.max_mito_pct = max_mito_pct
        self.min_cells_per_feature = min_cells_per_feature


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_SINGLE_CELL_DOWNSTREAM", message)


def require_int(value: int, minimum: int, maximum: int, name: str) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise invalid(f"{name} must be an integer between {minimum} and {maximum}.")


def require_float(value: float, minimum: float, maximum: float, name: str) -> None:
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise invalid(f"{name} must be finite and between {minimum} and {maximum}.")


def filter_counts(qc: dict, counts: csr_matrix, filters: Filters) -> tuple[csr_matrix, np.ndarray, np.ndarray]:
    cells, features = qc["cells"], qc["features"]
    if filters.max_mito_pct is not None and not qc["summary"]["mitochondrial_features"]:
        raise invalid("Set a mitochondrial prefix that matches annotated gene-expression features before filtering by percentage.")
    expression = np.array([row["feature_type"] in (None, "Gene Expression") for row in features], dtype=bool)
    expression_column_ids = np.flatnonzero(expression)
    expression_counts = counts[:, expression_column_ids]
    detected_features = np.asarray(expression_counts.getnnz(axis=1)).ravel()
    retained_cells = []
    for i, (row, detected) in enumerate(zip(cells, detected_features, strict=True)):
        reasons = []
        if not row["expression_counts"]:
            reasons.append("ZERO_EXPRESSION_COUNTS")
        elif row["expression_counts"] < filters.min_counts:
            reasons.append("BELOW_MINIMUM_COUNTS")
        if detected < filters.min_features:
            reasons.append("BELOW_MINIMUM_FEATURES")
        if (filters.max_mito_pct is not None and row["mitochondrial_pct"] is not None
                and row["mitochondrial_pct"] > filters.max_mito_pct):
            reasons.append("ABOVE_MAXIMUM_MITOCHONDRIAL_PERCENT")
        if not reasons:
            retained_cells.append(i)
        row.update(
            kept=not reasons, filter_reasons=reasons, expression_detected_features=int(detected),
            analysis_index=None, retained_library_size=None, embedding=None, cluster=None,
        )
    eligible = np.asarray(retained_cells, dtype=np.intp)
    filtered_rows = expression_counts[eligible]
    detections = np.zeros(counts.shape[1], dtype=np.int64)
    detections[expression_column_ids] = np.asarray(filtered_rows.getnnz(axis=0)).ravel()
    retained_features = expression & (detections >= filters.min_cells_per_feature)
    for j, row in enumerate(features):
        reason = None
        if not expression[j]:
            reason = "NON_GENE_EXPRESSION_FEATURE"
        elif not retained_features[j]:
            reason = "BELOW_MINIMUM_DETECTED_CELLS"
        row.update(kept=reason is None, filter_reasons=[reason] if reason else [],
                   detected_cells_after_cell_filter=int(detections[j]), analysis_index=None)
    surviving_feature_indices = np.flatnonzero(retained_features)
    retained = filtered_rows[:, retained_features[expression_column_ids]].tocsr()
    nonempty = np.diff(retained.indptr) > 0
    for i in eligible[~nonempty]:
        cells[i].update(kept=False, filter_reasons=["ZERO_COUNTS_AFTER_FEATURE_FILTER"])
    if not np.all(nonempty):
        retained = retained[nonempty].tocsr()
        eligible = eligible[nonempty]
    for i, original in enumerate(eligible, 1):
        cells[original]["analysis_index"] = i
    for j, original in enumerate(surviving_feature_indices, 1):
        features[original]["analysis_index"] = j
    return retained, eligible, surviving_feature_indices


def normalize(counts: csr_matrix, target_sum: float) -> tuple[csr_matrix, np.ndarray]:
    scales = np.asarray(counts.sum(axis=1), dtype=np.float64).ravel()
    if np.any(scales <= 0):
        raise invalid("Every retained row must have a nonzero library before normalization.")
    normalized = counts.astype(np.float64)
    normalized.data *= np.repeat(target_sum / scales, np.diff(normalized.indptr))
    np.log1p(normalized.data, out=normalized.data)
    normalized.sort_indices()
    return normalized, scales


@dataclass(frozen=True)
class Projection:
    values: np.ndarray | None
    report: dict


def project(counts: csr_matrix, n_components: int, seed: int) -> Projection:
    rows, cols = counts.shape
    info: dict = {"method": "centered_pca", "requested_components": n_components, "n_components": 0}
    if rows < 2 or not cols:
        return Projection(None, {**info, "status": "insufficient_cells_or_features"})
    n = min(n_components, rows - 1, cols)
    mu = np.asarray(counts.mean(axis=0)).ravel()
    n_nonzero = np.bincount(counts.indices, minlength=cols)
    delta = counts.data - mu[counts.indices]
    centered_squared_norm = float(np.dot(delta, delta) + np.dot(rows - n_nonzero, mu * mu))
    resolution = max(rows, cols) * np.finfo(np.float64).eps
    uncentered_squared_norm = float(np.dot(counts.data, counts.data))
    if centered_squared_norm <= uncentered_squared_norm * resolution**2:
        return Projection(None, {**info, "status": "zero_variance"})
    try:
        if rows * cols <= DENSE_PCA_ELEMENTS:
            _, singular, vectors = np.linalg.svd(counts.toarray() - mu, full_matrices=False)
            singular, vectors = singular[:n], vectors[:n, :]
            solver = "dense_svd"
        elif n == cols:
            # ARPACK cannot request all singular vectors. A feature-space Gram
            # matrix is small when all features fit in the requested components.
            gram = (counts.T @ counts).toarray() - rows * np.outer(mu, mu)
            eigen, basis = np.linalg.eigh(gram)
            singular = np.sqrt(np.maximum(eigen[::-1], 0))
            vectors = basis[:, ::-1].T
            solver = "feature_gram_eigh"
        else:
            def matvec(v):
                return counts @ v - float(np.dot(mu, np.asarray(v).ravel()))

            def rmatvec(v):
                return counts.T @ v - mu.reshape((cols,) if v.ndim == 1 else (cols, 1)) * np.sum(v)

            def matmat(v):
                return counts @ v - mu @ v

            def rmatmat(v):
                return counts.T @ v - np.outer(mu, v.sum(axis=0))

            centered = LinearOperator(counts.shape, dtype=np.float64, matvec=matvec, rmatvec=rmatvec,
                                      matmat=matmat, rmatmat=rmatmat)
            v0 = np.random.default_rng(seed).standard_normal(min(counts.shape))
            _, singular, vectors = svds(centered, k=n, v0=v0, tol=1e-8, maxiter=2000)
            order = np.argsort(-singular, kind="stable")
            singular, vectors = singular[order], vectors[order]
            solver = "sparse_centered_arpack"
    except (ArpackError, np.linalg.LinAlgError):
        return Projection(None, {**info, "status": "solver_did_not_converge"})
    # Relative tolerance avoids outputting numerical null-space directions.
    tolerance = (math.sqrt(resolution) if solver == "feature_gram_eigh" else resolution) * singular[0]
    valid = singular > tolerance
    singular, vectors = singular[valid], vectors[valid].copy()
    if singular.size == 0:
        return Projection(None, {**info, "status": "zero_variance"})
    for vector in vectors:
        if vector[np.argmax(np.abs(vector))] < 0:
            vector *= -1
    scores = counts @ vectors.T - mu @ vectors.T
    variance = singular**2 / (rows - 1)
    return Projection(scores, {
        **info, "status": "computed", "solver": solver, "n_components": len(singular),
        "explained_variance": variance.tolist(),
        "explained_variance_ratio": (singular**2 / centered_squared_norm).tolist(),
        "center": mu.tolist(), "loadings": vectors.T.tolist(),
    })


def cluster(scores: np.ndarray, k: int, seed: int) -> tuple[np.ndarray | None, dict]:
    info = {"method": "kmeans++", "requested_clusters": k, "seed": seed, "restart_count": KMEANS_RESTARTS,
            "max_iterations": KMEANS_MAX_ITER}
    size, dims = scores.shape
    if size < k or np.unique(scores, axis=0).shape[0] < k:
        return None, {**info, "status": "insufficient_distinct_cells"}
    rng = np.random.default_rng(seed)
    best_centers = best_labels = None
    best_inertia = math.inf
    best_iterations = 0
    for _ in range(KMEANS_RESTARTS):
        centers = np.empty((k, dims), dtype=np.float64)
        centers[0] = scores[rng.integers(size)]
        nearest = cdist(scores, centers[:1], "sqeuclidean")[:, 0]
        for i in range(1, k):
            centers[i] = scores[rng.choice(size, p=nearest / nearest.sum())]
            nearest = np.minimum(nearest, cdist(scores, centers[i:i + 1], "sqeuclidean")[:, 0])
        labels = np.full(size, -1, dtype=np.intp)
        for iteration in range(1, KMEANS_MAX_ITER + 1):
            distances = cdist(scores, centers, "sqeuclidean")
            next_labels = distances.argmin(axis=1)
            populations = np.bincount(next_labels, minlength=k)
            if np.any(populations == 0):
                break
            if np.array_equal(labels, next_labels):
                inertia = float(np.sum(distances[np.arange(size), labels]))
                if inertia < best_inertia:
                    best_labels, best_centers = labels.copy(), centers.copy()
                    best_inertia, best_iterations = inertia, iteration
                break
            labels = next_labels
            sums = np.zeros_like(centers)
            np.add.at(sums, labels, scores)
            centers = sums / populations[:, None]
    if best_centers is None or best_labels is None:
        return None, {**info, "status": "solver_did_not_converge"}
    # Canonical labels follow the first retained input row in each cluster.
    first = np.full(k, size, dtype=np.intp)
    np.minimum.at(first, best_labels, np.arange(size))
    order = np.argsort(first, kind="stable")
    label_map = np.empty(k, dtype=np.intp)
    label_map[order] = np.arange(1, k + 1)
    return label_map[best_labels], {**info, "status": "computed", "n_clusters": k,
                                  "inertia": best_inertia, "iterations": best_iterations,
                                  "centers": best_centers[order].tolist(),
                                  "cluster_sizes": np.bincount(best_labels, minlength=k)[order].tolist()}


def encode_normalized(normalized: csr_matrix) -> dict:
    payload = (normalized.indptr.astype("<u4").tobytes() + normalized.indices.astype("<u4").tobytes()
               + normalized.data.astype("<f8").tobytes())
    return {
        "format": "csr", "encoding": ENCODING, "shape": list(normalized.shape), "nnz": int(normalized.nnz),
        "payload": base64.b64encode(gzip.compress(payload, mtime=0, compresslevel=6)).decode("ascii"),
    }


def normalized_mtx(analysis: dict) -> bytes:
    """Export the saved normalized matrix in retained cells × features order."""
    try:
        matrix = analysis["normalized_matrix"]
        if matrix["format"] != "csr" or matrix["encoding"] != ENCODING:
            raise invalid("Unsupported saved normalized matrix format.")
        n_rows, n_cols = matrix["shape"]
        nnz = matrix["nnz"]
        require_int(n_rows, 0, single_cell_qc.MAX_AXIS, "normalized rows")
        require_int(n_cols, 0, single_cell_qc.MAX_AXIS, "normalized columns")
        require_int(nnz, 0, min(n_rows * n_cols, single_cell_qc.MAX_ENTRIES), "normalized entries")
        split = 4 * (n_rows + 1)
        needed = split + 12 * nnz
        with gzip.GzipFile(fileobj=io.BytesIO(base64.b64decode(matrix["payload"], validate=True))) as stream:
            raw = stream.read(needed + 1)
        if len(raw) != needed:
            raise invalid("Saved normalized matrix payload length does not match its dimensions.")
        offsets = np.frombuffer(raw, dtype="<u4", count=n_rows + 1)
        cols = np.frombuffer(raw, dtype="<u4", count=nnz, offset=split)
        data = np.frombuffer(raw, dtype="<f8", count=nnz, offset=split + 4 * nnz)
        if (offsets[0] != 0 or offsets[-1] != nnz or np.any(offsets[1:] < offsets[:-1])
                or np.any(cols >= n_cols) or not np.isfinite(data).all() or np.any(data <= 0)):
            raise invalid("Saved normalized matrix payload is inconsistent.")
        output = io.StringIO()
        output.write("%%MatrixMarket matrix coordinate real general\n% cells by features; log1p library-size normalized\n"
                     f"{n_rows} {n_cols} {nnz}\n")
        for i, (start, end) in enumerate(pairwise(offsets), 1):
            if end > start + 1 and np.any(cols[start + 1:end] <= cols[start:end - 1]):
                raise invalid("Saved normalized coordinates are not strictly ordered within a row.")
            for j, value in zip(cols[start:end], data[start:end], strict=True):
                output.write(f"{i} {int(j) + 1} {value:.17g}\n")
        return output.getvalue().encode("ascii")
    except (KeyError, TypeError, ValueError, binascii.Error, gzip.BadGzipFile, EOFError, ZlibError) as exc:
        raise invalid("Saved normalized matrix payload is malformed.") from exc


def analyze(raw: bytes, *, orientation: str = "features_by_cells", mitochondrial_prefix: str | None = None,
            min_counts: int = 1, min_features: int = 1, max_mito_pct: float | None = None,
            min_cells_per_feature: int = 1, target_sum: float = 10000.0, n_components: int = 10,
            n_clusters: int = 2, seed: int = 0) -> dict:
    """Analyze local counts, recording retained coordinates and every filter decision."""
    filters = Filters(min_counts, min_features, max_mito_pct, min_cells_per_feature)
    require_float(target_sum, 1e-6, 1e9, "target_sum")
    require_int(n_components, 1, MAX_COMPONENTS, "n_components")
    require_int(n_clusters, 1, MAX_CLUSTERS, "n_clusters")
    require_int(seed, 0, 2**32 - 1, "seed")
    qc, counts = single_cell_qc.analyze_with_counts(raw, orientation=orientation,
                                                   mitochondrial_prefix=mitochondrial_prefix)
    retained, cell_indices, feature_indices = filter_counts(qc, counts, filters)
    normalized, sizes = normalize(retained, float(target_sum))
    for original, size in zip(cell_indices, sizes, strict=True):
        qc["cells"][original]["retained_library_size"] = int(size)
    projection = project(normalized, n_components, seed)
    warnings = list(qc["warnings"])
    if projection.values is None:
        clustering: dict = {"method": "kmeans++", "status": "pca_unavailable", "requested_clusters": n_clusters}
        status = "partial_analysis"
        warnings.append("PCA_UNAVAILABLE")
    else:
        if projection.report["n_components"] < n_components:
            warnings.append("PCA_COMPONENTS_LIMITED_BY_DATA_RANK")
        labels, clustering = cluster(projection.values, n_clusters, seed)
        for i, original in enumerate(cell_indices):
            qc["cells"][original]["embedding"] = projection.values[i].tolist()
            if labels is not None:
                qc["cells"][original]["cluster"] = int(labels[i])
        status = "downstream_complete" if labels is not None else "partial_analysis"
        if labels is None:
            warnings.append("CLUSTERING_UNAVAILABLE")
    settings = {
        **qc["analysis_options"], "min_counts": min_counts, "min_features": min_features,
        "max_mito_pct": max_mito_pct, "min_cells_per_feature": min_cells_per_feature,
        "target_sum": float(target_sum), "n_components": n_components,
        "n_clusters": n_clusters, "seed": seed,
    }
    return {
        **qc, "analysis_version": VERSION, "analysis_options": settings, "status": status,
        "summary": {**qc["summary"], "retained_cells": len(cell_indices),
                    "retained_features": len(feature_indices),
                    "removed_cells": int(counts.shape[0] - len(cell_indices)),
                    "removed_features": int(counts.shape[1] - len(feature_indices))},
        "normalization": {"method": "library_size_log1p", "target_sum": float(target_sum),
                          "count_scope": "retained_gene_expression_features", "library_axis": "cell"},
        "pca": projection.report, "clustering": clustering, "normalized_matrix": encode_normalized(normalized),
        "warnings": warnings,
        "limitations": [
            "Filtering uses the supplied thresholds without cell calling.",
            "The expression analysis uses Gene Expression and untyped count features.",
            "PCA uses mean centering and no variance scaling.",
            "K-means groups are exploratory and do not assign biological cell types.",
        ],
    }
