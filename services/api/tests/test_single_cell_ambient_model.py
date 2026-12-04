"""Cross-fitted marker-free ambient RNA estimation on mixture controls."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from fractions import Fraction

import numpy as np
import pytest

from openmollab import single_cell_ambient_model as ambient

GENES = [(f"gene-{i + 1:02}", f"Synthetic {i + 1}") for i in range(12)]
NATIVE = [
    np.array([28] * 4 + [0] * 4 + [20] * 4, dtype=int),
    np.array([0] * 4 + [28] * 4 + [20] * 4, dtype=int),
]


@contextmanager
def profiles(cells, background=120):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE called (barcode BLOB PRIMARY KEY,depth INTEGER,ordinal INTEGER);
            CREATE TABLE droplet_counts (barcode BLOB,gene INTEGER,n INTEGER,PRIMARY KEY (barcode,gene));
            CREATE TABLE ambient_counts (gene INTEGER PRIMARY KEY,n INTEGER);
        """)
        for i, counts in enumerate(cells):
            barcode = f"X{i:03}".encode()
            db.execute("INSERT INTO called VALUES (?,?,?)", (barcode, int(sum(counts)), i))
            db.executemany("INSERT INTO droplet_counts VALUES (?,?,?)",
                           ((barcode, j + 1, int(n)) for j, n in enumerate(counts) if n))
        if background:
            db.executemany("INSERT INTO ambient_counts VALUES (?,?)",
                           ((j + 1, background) for j in range(len(GENES))))
        yield db
    db.close()


@pytest.mark.parametrize(("soup_per_gene", "expected"), [(0, Fraction(0)), (4, Fraction(1, 5))])
def test_known_ratio_uses_reciprocal_holdouts_and_preserves_counts(soup_per_gene, expected):
    counts = [NATIVE[i % 2] + soup_per_gene for i in range(84)]
    with profiles(counts) as db:
        observed, result = ambient.estimate_ambient_without_markers(db, GENES, 1440)
        assert ambient.estimate_ambient_without_markers(db, GENES, 1440) == (observed, result)
        assert db.execute("SELECT sum(n) FROM droplet_counts").fetchone()[0] == sum(map(sum, counts))
    assert observed == expected and result["status"] == "complete"
    assert result["estimate"] == float(expected)
    lo, hi = result["heldout_sampling_interval_envelope"]
    assert lo <= float(expected) <= hi
    assert result["heldout_estimate_range"] == [float(expected), float(expected)]
    assert len(result["folds"]) == 4
    for fold in result["folds"]:
        assert fold["status"] == "complete" and len(fold["groups"]) == 2
        assert all(group["heldout_cells"] >= 6 for group in fold["groups"])
        for group in fold["groups"]:
            ids = group["marker_gene_ids"]
            assert len(ids) >= 2
            assert all((int(gene[-2:]) - 1) % 2 != fold["anchor_feature_index_parity"] for gene in ids)


def test_sampled_20_percent_mixture_is_recovered_within_tolerance():
    rng = np.random.default_rng(4141)
    counts = [rng.multinomial(720, (NATIVE[i % 2] + 4) / 240) for i in range(150)]
    with profiles(counts, background=500) as db:
        observed, result = ambient.estimate_ambient_without_markers(db, GENES, 6000)
    assert observed is not None and abs(float(observed) - .2) < .025
    assert result["heldout_sampling_interval_envelope"][0] < .2 < result["heldout_sampling_interval_envelope"][1]


def test_conflicting_contamination_across_types_is_unresolved():
    counts = [NATIVE[i % 2] + (2, 8)[i % 2] for i in range(84)]
    with profiles(counts) as db:
        observed, result = ambient.estimate_ambient_without_markers(db, GENES, 1440)
    assert observed is None and result["status"] == "inconsistent_marker_free_estimates"
    assert result["heldout_estimate_range"] == [1 / 9, 1 / 3]


def test_unseparated_states_do_not_create_markers_from_sampling_noise():
    rng = np.random.default_rng(537)
    counts = rng.multinomial(360, np.repeat(1 / 12, 12), size=84)
    with profiles(counts) as db:
        observed, result = ambient.estimate_ambient_without_markers(db, GENES, 1440)
    assert observed is None and result["status"] == "unresolved_marker_free_groups"


@pytest.mark.parametrize(("count", "background", "status"), [
    (84, 20, "insufficient_marker_free_background"),
    (16, 120, "insufficient_marker_free_cells"),
])
def test_insufficient_controls(count, background, status):
    with profiles([NATIVE[i % 2] for i in range(count)], background) as db:
        observed, report = ambient.estimate_ambient_without_markers(db, GENES, background * len(GENES))
    assert observed is None and report["status"] == status and report["folds"] == []


def test_sparse_input_limit_fails_without_allocating_matrix(monkeypatch):
    monkeypatch.setattr(ambient, "MAX_ENTRIES", 16)
    with profiles([NATIVE[i % 2] for i in range(84)]) as db:
        observed, report = ambient.estimate_ambient_without_markers(db, GENES, 1440)
    assert observed is None and report["status"] == "marker_free_input_too_large"
