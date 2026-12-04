import gzip
import io

import numpy as np
import pytest
from scipy.io import mmread
from scipy.sparse import csr_matrix

from openmollab import single_cell_downstream, single_cell_qc
from openmollab.storage import ApiError

OPTIONS = {
    "mitochondrial_prefix": "MT-", "min_counts": 5, "min_features": 2, "max_mito_pct": 30,
    "min_cells_per_feature": 1, "target_sum": 1000, "n_components": 2, "n_clusters": 2,
}
# Independently specified, ordinary synthetic gene-expression observations.
COUNTS = [
    [96, 4, 0, 0, 0], [87, 13, 0, 0, 0], [4, 96, 0, 0, 0], [14, 86, 0, 0, 0],
    [10, 0, 80, 1, 0], [1, 1, 0, 0, 0], [0, 0, 0, 0, 1000],
]
LABELS = b"A\tACTB\tGene Expression\nB\tGAPDH\tGene Expression\nM\tMT-CO1\tGene Expression\nC\tRPLP0\tGene Expression\nP\tAb1\tAntibody Capture\n"


def coordinate(data, orientation="features_by_cells"):
    counts = np.asarray(data)
    if orientation == "features_by_cells":
        counts = counts.T
    written = ["%%MatrixMarket matrix coordinate integer general",
               f"{counts.shape[0]} {counts.shape[1]} {np.count_nonzero(counts)}"]
    for i, j in zip(*np.nonzero(counts), strict=True):
        written.append(f"{i + 1} {j + 1} {counts[i, j]}")
    return ("\n".join(written) + "\n").encode()


def fixture_bundle(orientation="features_by_cells"):
    matrix = gzip.compress(coordinate(COUNTS, orientation), mtime=0)
    barcodes = b"c01\nc02\nc03\nc04\nc05\nc06\nc07\n"
    return single_cell_qc.bundle(matrix, LABELS, barcodes)


def test_filter_normalize_pca_and_cluster_with_independent_dense_reference():
    data = fixture_bundle()
    result = single_cell_downstream.analyze(data, **OPTIONS)
    assert result["status"] == "downstream_complete"
    assert result["summary"]["retained_cells"] == 4
    assert result["summary"]["retained_features"] == 2
    assert [c["kept"] for c in result["cells"]] == [True] * 4 + [False] * 3
    assert "ABOVE_MAXIMUM_MITOCHONDRIAL_PERCENT" in result["cells"][4]["filter_reasons"]
    assert "BELOW_MINIMUM_COUNTS" in result["cells"][5]["filter_reasons"]
    assert "ZERO_EXPRESSION_COUNTS" in result["cells"][6]["filter_reasons"]
    assert result["features"][4]["filter_reasons"] == ["NON_GENE_EXPRESSION_FEATURE"]
    assert [c["cluster"] for c in result["cells"]] == [1, 1, 2, 2, None, None, None]
    assert result["clustering"]["cluster_sizes"] == [2, 2]
    assert [c["retained_library_size"] for c in result["cells"][:4]] == [100] * 4
    reference = np.log1p(np.asarray(COUNTS)[:4, :2] * 10.0)
    exported = mmread(io.BytesIO(single_cell_downstream.normalized_mtx(result)), spmatrix=False)
    np.testing.assert_allclose(exported.toarray(), reference, rtol=1e-14)
    singular_ref = np.linalg.svd(reference - reference.mean(axis=0), compute_uv=False)
    np.testing.assert_allclose(result["pca"]["explained_variance"], singular_ref**2 / 3)
    coords = np.array([r["embedding"] for r in result["cells"][:4]])
    np.testing.assert_allclose(coords.mean(axis=0), np.zeros(2), atol=1e-14)
    np.testing.assert_allclose((coords.T @ coords) / 3, np.diag(singular_ref**2 / 3), atol=1e-14)
    assert result == single_cell_downstream.analyze(data, **OPTIONS)


def test_transposed_source_preserves_scores_and_auxiliary_qc():
    source = fixture_bundle("cells_by_features")
    qc = single_cell_qc.analyze(source, orientation="cells_by_features", mitochondrial_prefix="MT-")
    parsed, matrix = single_cell_qc.analyze_with_counts(source, orientation="cells_by_features",
                                                        mitochondrial_prefix="MT-")
    assert qc == parsed
    assert matrix.dtype == np.int64 and matrix.toarray().tolist() == COUNTS
    result = single_cell_downstream.analyze(source, orientation="cells_by_features", **OPTIONS)
    expected = single_cell_downstream.analyze(fixture_bundle(), **OPTIONS)
    assert result["cells"] == expected["cells"]
    assert result["features"] == expected["features"]
    assert result["normalized_matrix"] == expected["normalized_matrix"]


@pytest.mark.parametrize(("requested", "solver"), [(1, "sparse_centered_arpack"), (2, "feature_gram_eigh")])
def test_sparse_centered_pca_and_small_gram_match_dense_svd(monkeypatch, requested, solver):
    raw = fixture_bundle()
    settings = {**OPTIONS, "n_components": requested}
    ref = single_cell_downstream.analyze(raw, **settings)
    monkeypatch.setattr(single_cell_downstream, "DENSE_PCA_ELEMENTS", 1)
    result = single_cell_downstream.analyze(raw, **settings)
    assert result["pca"]["solver"] == solver
    np.testing.assert_allclose(result["pca"]["explained_variance"], ref["pca"]["explained_variance"], atol=1e-12)
    assert [c["cluster"] for c in result["cells"]] == [1, 1, 2, 2, None, None, None]


def test_rectangular_sparse_pca_never_materializes_input(monkeypatch):
    rng = np.random.default_rng(224)
    pick = np.column_stack([rng.integers(0, 1300, 18_000), rng.integers(0, 260, 18_000)])
    value = rng.normal(size=len(pick))
    matrix = csr_matrix((value, (pick[:, 0], pick[:, 1])), shape=(1300, 260))

    def fail(*args, **kwargs):
        raise AssertionError("A large rectangular matrix must stay sparse.")

    monkeypatch.setattr(csr_matrix, "toarray", fail)
    score = single_cell_downstream.project(matrix, 3, 0)
    assert score.values.shape == (1300, 3)
    assert score.report["solver"] == "sparse_centered_arpack"
    means = np.asarray(matrix.mean(axis=0)).ravel()
    vectors = np.array(score.report["loadings"])
    np.testing.assert_allclose(score.values, matrix @ vectors - means @ vectors)
    np.testing.assert_allclose(np.cov(score.values, rowvar=False),
                               np.diag(score.report["explained_variance"]), atol=1e-12)


def test_all_excluded_and_zero_variance_return_partial_analysis():
    empty = single_cell_downstream.analyze(fixture_bundle(), **{**OPTIONS, "min_counts": 9000})
    assert empty["status"] == "partial_analysis" and empty["summary"]["retained_cells"] == 0
    assert empty["pca"]["status"] == "insufficient_cells_or_features"
    assert empty["normalized_matrix"]["shape"] == [0, 0]
    assert single_cell_downstream.normalized_mtx(empty).splitlines()[2] == b"0 0 0"
    repeated = single_cell_downstream.analyze(coordinate([[20, 20], [30, 30], [40, 40]]))
    assert repeated["status"] == "partial_analysis" and repeated["pca"]["status"] == "zero_variance"
    assert all(c["kept"] and c["embedding"] is None and c["cluster"] is None for c in repeated["cells"])


def test_feature_filter_empties_one_cell_then_clusters_only_surviving_rows():
    raw = coordinate([[10, 30, 0], [30, 10, 0], [0, 0, 20]])
    result = single_cell_downstream.analyze(raw, min_cells_per_feature=2, n_components=1)
    assert result["status"] == "downstream_complete"
    assert [cell["analysis_index"] for cell in result["cells"]] == [1, 2, None]
    assert result["cells"][-1]["filter_reasons"] == ["ZERO_COUNTS_AFTER_FEATURE_FILTER"]


def test_fewer_distinct_positions_than_requested_clusters_preserves_pca():
    data = coordinate([[10, 30], [30, 10], [20, 60], [60, 20]])
    result = single_cell_downstream.analyze(data, n_components=2, n_clusters=3)
    assert result["status"] == "partial_analysis"
    assert result["pca"]["n_components"] == 1
    assert result["clustering"]["status"] == "insufficient_distinct_cells"
    assert all(c["embedding"] and c["cluster"] is None for c in result["cells"])


@pytest.mark.parametrize("invalid", [
    {"min_counts": True}, {"target_sum": float("nan")}, {"n_clusters": 0},
    {"n_components": 51}, {"max_mito_pct": -5}, {"mitochondrial_prefix": "NOMATCH"},
])
def test_invalid_configuration_is_rejected(invalid):
    with pytest.raises(ApiError, match="must be|matching|matches"):
        single_cell_downstream.analyze(fixture_bundle(), **{**OPTIONS, **invalid})


def test_saved_normalized_payload_validation():
    result = single_cell_downstream.analyze(fixture_bundle(), **OPTIONS)
    result["normalized_matrix"]["payload"] = "not-base64"
    with pytest.raises(ApiError, match="malformed"):
        single_cell_downstream.normalized_mtx(result)
