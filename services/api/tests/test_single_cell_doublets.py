"""Doublet scores are reproducible and retain uncertainty and every barcode."""
import csv
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from openmollab import single_cell_doublets as doublets
from openmollab.storage import ApiError


@contextmanager
def droplet_database(profiles):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE called (barcode BLOB PRIMARY KEY,depth INTEGER,ordinal INTEGER);
            CREATE TABLE droplet_counts (barcode BLOB,gene INTEGER,n INTEGER);
        """)
        for i, expression in enumerate(profiles):
            barcode = f"X{i:03}".encode()
            db.execute("INSERT INTO called VALUES (?,?,?)", (barcode, int(sum(expression)), i))
            db.executemany("INSERT INTO droplet_counts VALUES (?,?,?)",
                           ((barcode, j + 1, int(count)) for j, count in enumerate(expression) if count))
        yield db
    db.close()


def read_scores(folder: Path) -> list[dict]:
    with (folder / doublets.DOUBLET_SCORES).open() as stream:
        return list(csv.DictReader(stream))


def profile_fixture() -> list:
    rng = np.random.default_rng(17)
    a = np.array([36, 30, 25, 22, 0, 0, 0, 0, 13, 5])
    b = np.array([0, 0, 0, 0, 36, 30, 25, 22, 13, 5])
    return ([rng.poisson(a if i % 2 else b) for i in range(96)]
            + [rng.poisson(a + b) for _ in range(6)] + [rng.poisson(a * 2) for _ in range(2)]
            + [[3] + [0] * 9])


def test_mixed_expression_detection_reproducibility_and_preserved_barcodes(tmp_path):
    first, second, with_prior = [tmp_path / name for name in ("first", "second", "prior")]
    for target in (first, second, with_prior):
        target.mkdir()
    with droplet_database(profile_fixture()) as db:
        result, flags = doublets.analyze(db, first, seed=11)
        assert doublets.analyze(db, second, seed=11) == (result, flags)
        alternate, _ = doublets.analyze(db, with_prior, seed=11, expected_rate=0.2)
        assert db.execute("SELECT count(*) FROM called").fetchone()[0] == 105
    assert not flags and result["status"] == "complete"
    assert result["scored_barcodes"] == 104
    assert result["simulated_transcriptomes"] == 208
    assert result["expected_rate_source"] == "default"
    assert (first / doublets.DOUBLET_SCORES).read_bytes() == (second / doublets.DOUBLET_SCORES).read_bytes()
    rows = read_scores(first)
    assert {row["classification"] for row in rows[96:102]} == {"predicted_doublet"}
    assert sum(row["classification"] == "predicted_doublet" for row in rows[:96]) <= 4
    assert rows[-1]["classification"] == "not_scored" and not rows[-1]["score"]
    assert alternate["expected_rate_source"] == "provided"
    assert alternate["predicted_doublets"] == result["predicted_doublets"]
    reprioritized = read_scores(with_prior)
    assert float(reprioritized[96]["score"]) > float(rows[96]["score"])


@pytest.mark.parametrize(("profiles", "status"), [
    ([], "insufficient_barcodes"),
    ([[24, 2]] * 12, "insufficient_barcodes"),
    ([[24, 12, 3]] * 35, "expression_embedding_unavailable"),
])
def test_insufficient_information_retains_unscored_rows(tmp_path, profiles, status):
    with droplet_database(profiles) as db:
        report, flags = doublets.analyze(db, tmp_path)
    assert report["status"] == status and flags
    assert report["scored_barcodes"] == 0 and report["threshold"] is None
    rows = read_scores(tmp_path)
    assert len(rows) == len(profiles)
    assert all(row["classification"] == "not_scored" and row["score"] == "" for row in rows)


def test_dense_ties_are_weighted_equally():
    positions = np.array([[0.0, 0.0]] * 6 + [[1.0, 0.0], [3.0, 0.0]])
    fractions = doublets.simulation_neighbor_fraction(positions, 3, 3)
    np.testing.assert_allclose(fractions[:3], [0.6] * 3)
    np.testing.assert_allclose(fractions[3:6], [0.4] * 3)


def test_simulation_controls_must_be_supported_before_classification():
    assert doublets.supported_threshold(np.full(80, 0.67), 2.0) is None
    assert doublets.supported_threshold(np.r_[[0.60] * 60, [0.98] * 20], 2.0) == pytest.approx(6 / 7)
    assert doublets.supported_threshold(np.r_[[0.57] * 74, [0.92] * 6], 2.0) is None


@pytest.mark.parametrize("seed", [27, 38, 111])
def test_simulation_of_one_state_does_not_turn_sampling_noise_into_doublets(tmp_path, seed):
    # Every barcode is an independent singlet from the same expected expression profile.
    profiles = np.random.default_rng(seed).poisson(np.geomspace(1, 24, 30), size=(100, 30))
    with droplet_database(profiles) as db:
        report, flags = doublets.analyze(db, tmp_path, seed=11)
    assert report["status"] == "insufficient_parent_profile_separation"
    assert report["predicted_doublets"] == 0 and flags == ["DOUBLET_PARENT_PROFILES_NOT_SEPARATED"]
    assert all(x["classification"] == "not_scored" for x in read_scores(tmp_path))


def test_bounds_and_numeric_controls(tmp_path, monkeypatch):
    for rate, seed in [(0.0, 0), (0.5, 0), (float("nan"), 0), (True, 0), (None, -1)]:
        with pytest.raises(ApiError, match="doublet"):
            doublets.validate_options(rate, seed)
    monkeypatch.setattr(doublets, "MAX_ENTRIES", 8)
    with droplet_database([[24, 12, 3]] * 35) as db:
        report, flags = doublets.analyze(db, tmp_path)
    assert report["status"] == "input_limit_exceeded"
    assert flags == ["DOUBLET_INPUT_LIMIT_EXCEEDED"]
    assert all(x["classification"] == "not_scored" for x in read_scores(tmp_path))
