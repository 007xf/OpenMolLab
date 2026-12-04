"""Automatic droplet depth separation and control-based ambient estimation."""
from __future__ import annotations

import math
import sqlite3
from fractions import Fraction

MIN_LOW_BARCODES = 3
MIN_HIGH_BARCODES = 2
MIN_HIGH_UMIS = 8
MIN_GAP_RATIO = 1.5
COMPETING_GAP_RATIO = .9
MIN_BACKGROUND_MARKER_UMIS = 5
MAX_AMBIENT_FRACTION = Fraction(1, 2)


def depth_separation(db: sqlite3.Connection, observed_barcodes: int) -> tuple[int | None, dict]:
    """Find a single dominant relative depth gap without dividing tied barcodes."""
    report = {
        "method": "barcode_rank_depth_gap", "status": "unresolved_depth_modes", "cell_min_umis": None,
        "minimum_lower_barcodes": MIN_LOW_BARCODES, "minimum_higher_barcodes": MIN_HIGH_BARCODES,
        "minimum_higher_depth": MIN_HIGH_UMIS, "minimum_gap_ratio": MIN_GAP_RATIO,
        "competing_gap_fraction": COMPETING_GAP_RATIO,
    }
    if observed_barcodes < MIN_LOW_BARCODES + MIN_HIGH_BARCODES:
        return None, {**report, "reason": "insufficient_observed_barcodes"}
    if observed_barcodes > 2**31 - 1:
        return None, {**report, "reason": "too_many_observed_barcodes"}
    highest: list[tuple[float, int, int, int]] = []
    lower_count = lower_depth = 0
    for depth, count in db.execute("SELECT depth, count(*) FROM droplet_depths GROUP BY depth ORDER BY depth"):
        higher_count = observed_barcodes - lower_count
        if lower_count >= MIN_LOW_BARCODES and higher_count >= MIN_HIGH_BARCODES and depth >= MIN_HIGH_UMIS:
            ratio = depth / lower_depth
            if ratio >= MIN_GAP_RATIO:
                highest = sorted((*highest, (ratio, depth, lower_depth, higher_count)), reverse=True)[:2]
        lower_count += count
        lower_depth = depth
    if not highest:
        return None, {**report, "reason": "no_supported_depth_gap"}
    ratio, cutoff, background_max, higher_count = highest[0]
    details = {
        "depth_gap_ratio": ratio, "lower_group_max_umis": background_max,
        "higher_group_min_umis": cutoff, "higher_group_barcodes": higher_count,
        "lower_group_barcodes": observed_barcodes - higher_count,
    }
    if len(highest) > 1 and highest[1][0] >= ratio * COMPETING_GAP_RATIO:
        return None, {**report, **details, "reason": "competing_depth_gaps", "alternate_higher_group_min_umis": highest[1][1],
                      "alternate_depth_gap_ratio": highest[1][0]}
    return cutoff, {**report, **details, "status": "complete", "cell_min_umis": cutoff}


def wilson_interval(successes: int, trials: int) -> tuple[float, float]:
    # 97.5% marginal intervals give an approximate conservative joint 95%
    # interval for the ratio by Bonferroni, under independent binomial sampling.
    z = 2.241402727604947
    p = successes / trials
    denom = 1 + z**2 / trials
    center = (p + z**2 / (2 * trials)) / denom
    half = z * math.sqrt(p * (1 - p) / trials + z**2 / (4 * trials**2)) / denom
    return max(0., center - half), min(1., center + half)


def estimate_ambient(db: sqlite3.Connection, genes: list[tuple[str, str]], marker_ids: tuple[str, ...],
                     called_umis: int, background_umis: int) -> tuple[Fraction | None, dict]:
    """Use known absent-in-cell genes to identify a library-level contamination fraction."""
    report = {"marker_gene_ids": list(marker_ids), "minimum_background_marker_umis": MIN_BACKGROUND_MARKER_UMIS}
    if not marker_ids:
        return None, {**report, "status": "missing_negative_markers"}
    markers = set(marker_ids)
    indexes = [i for i, (gene, _) in enumerate(genes, 1) if gene in markers]
    placeholders = ",".join("?" for _ in indexes)
    bg_markers = db.execute(
        f"SELECT coalesce(sum(n),0) FROM ambient_counts WHERE gene IN ({placeholders})", indexes,
    ).fetchone()[0]
    cell_markers = db.execute(
        f"SELECT coalesce(sum(n),0) FROM droplet_counts JOIN called USING (barcode) WHERE gene IN ({placeholders})", indexes,
    ).fetchone()[0]
    report.update(background_marker_umis=bg_markers, called_marker_umis=cell_markers,
                  background_marker_fraction=bg_markers / background_umis,
                  called_marker_fraction=cell_markers / called_umis)
    if bg_markers < MIN_BACKGROUND_MARKER_UMIS:
        return None, {**report, "status": "insufficient_marker_background"}
    fraction = Fraction(cell_markers * background_umis, called_umis * bg_markers)
    called_lower, called_upper = wilson_interval(cell_markers, called_umis)
    bg_lower, bg_upper = wilson_interval(bg_markers, background_umis)
    # Report an untruncated point estimate even when the model is implausible.
    report.update(estimate=float(fraction), approx_sampling_interval_95=[called_lower / bg_upper, called_upper / bg_lower])
    if fraction > MAX_AMBIENT_FRACTION:
        return None, {**report, "status": "estimate_outside_supported_range"}
    return fraction, {**report, "status": "complete"}

