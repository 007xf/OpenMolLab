"""Exercise same-state candidates, true high-RNA states, and uninterpretable controls."""
import csv

import numpy as np
import pytest

from openmollab import single_cell_doublets as doublets
from openmollab import single_cell_homotypic as homotypic
from test_single_cell_doublets import droplet_database


def state_profiles(seed):
    rng = np.random.default_rng(seed)
    lower = np.r_[np.linspace(13, 26, 8), np.zeros(8), np.full(12, 2.8), np.linspace(0.22, 1.15, 40)]
    higher = np.r_[np.zeros(8), np.linspace(29, 54, 8), np.full(12, 3.2), np.linspace(0.27, 1.1, 40)]
    normal = rng.poisson(lower, (64, len(lower)))
    high_rna = rng.poisson(higher, (64, len(lower)))
    # Each putative technical pair independently samples two cells from the lower-RNA state.
    pairs = rng.poisson(lower, (8, len(lower))) + rng.poisson(lower, (8, len(lower)))
    return normal, high_rna, pairs


def read_scores(folder):
    with (folder / homotypic.HOMOTYPIC_SCORES).open() as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("seed", [7, 11, 17])
def test_same_state_pairs_without_flagging_a_true_high_rna_state(tmp_path, seed):
    normal, high_rna, pairs = state_profiles(seed)
    assert np.median(high_rna.sum(axis=1)) > 1.5 * np.median(normal.sum(axis=1))
    assert np.median(high_rna.sum(axis=1)) > 0.8 * np.median(pairs.sum(axis=1))
    profiles = np.vstack((normal, high_rna, pairs))
    with droplet_database(profiles) as db:
        summary, warnings = homotypic.analyze(db, tmp_path, seed=11)
        assert db.execute("SELECT count(*),sum(depth) FROM called").fetchone() == (136, int(profiles.sum()))
    records = read_scores(tmp_path)
    candidate = "homotypic_doublet_candidate"
    assert summary["status"] == "complete" and not warnings
    assert summary["called_barcodes"] == 136 and len(records) == 136
    assert all(row["classification"] != candidate for row in records[:128])
    assert 4 <= sum(r["classification"] == candidate for r in records[128:]) == summary["candidate_doublets"]
    assert all(float(row["reference_median_umis"]) > float(row["raw_umis"]) / 1.5 for row in records[64:128])


def test_scores_reproducible_and_saturated_depth_left_unresolved(tmp_path):
    normal, high_rna, _ = state_profiles(17)
    # Unusually deep copies of ordinary profiles retain ordinary feature counts.
    # Depth alone should leave these high-RNA observations unresolved.
    more_reads = normal[:3] * 2
    profiles = np.vstack((normal, high_rna, more_reads, [np.r_[3, np.zeros(67, dtype=int)]]))
    other = tmp_path / "repeat"
    other.mkdir()
    with droplet_database(profiles) as db:
        result = homotypic.analyze(db, tmp_path, seed=11)
        assert homotypic.analyze(db, other, seed=11) == result
    assert (tmp_path / homotypic.HOMOTYPIC_SCORES).read_bytes() == (other / homotypic.HOMOTYPIC_SCORES).read_bytes()
    records = read_scores(tmp_path)
    assert sum(x["classification"] == "high_depth_unresolved" for x in records[-4:-1]) >= 2
    assert all(x["classification"] != "homotypic_doublet_candidate" for x in records[-4:-1])
    assert records[-1]["classification"] == "not_scored" and records[-1]["raw_umis"] == "3"


@pytest.mark.parametrize(("profiles", "status"), [
    ([], "insufficient_barcodes"),
    ([[8, 2, 5]] * 29, "insufficient_barcodes"),
    ([[8, 2, 5]] * 30, "expression_embedding_unavailable"),
])
def test_undefined_reference_writes_unscored_rows(tmp_path, profiles, status):
    with droplet_database(profiles) as db:
        summary, warnings = homotypic.analyze(db, tmp_path)
    assert summary["status"] == status and warnings
    assert summary["candidate_doublets"] == summary["scored_barcodes"] == 0
    records = read_scores(tmp_path)
    assert len(records) == len(profiles)
    assert all(x["classification"] == "not_scored" and x["depth_ratio"] == "" for x in records)


def test_input_limit_preserves_unscored_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(doublets, "MAX_ENTRIES", 10)
    with droplet_database([[8, 2, 5]] * 31) as db:
        summary, warnings = homotypic.analyze(db, tmp_path)
    assert summary["status"] == "input_limit_exceeded" and warnings == ["HOMOTYPIC_INPUT_LIMIT_EXCEEDED"]
    assert len(read_scores(tmp_path)) == 31
