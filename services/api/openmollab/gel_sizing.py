"""Real electrophoresis gel photo band sizing & calibration engine (Layer 3).

100% offline, deterministic molecular-weight calibration from user-annotated marker
and sample band y-coordinates (raw gel images remain strictly local on the user's Mac):
- Built-in standard DNA ladders (NEB 1 kb Plus, NEB 1 kb, NEB 100 bp, GeneRuler 1 kb Plus, λ-HindIII)
  plus arbitrary custom marker ladders
- Ordinary Least Squares log10(bp) linear & quadratic regressions reporting R^2, RMSE, and per-marker residuals
- Fritsch-Carlson monotone piecewise cubic Hermite interpolation (PCHIP) on (y, log10(bp)) to model
  agarose non-linearity at high/low MW without Runge overshoot, with explicit extrapolation flags
- Optional comparison against user expected bands OR active project sequence virtual digest / in-silico PCR
- Spreadsheet-safe CSV export via ``storage.spreadsheet_cell``
"""
from __future__ import annotations

import csv
import io
import math
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import constructs, engines, orfs_restriction
from .bio import StrictModel
from .storage import ApiError, canonical, sha256, spreadsheet_cell, store_for

router = APIRouter(tags=["Real gel sizing & calibration"])

GEL_LADDER_PRESETS: dict[str, dict[str, Any]] = {
    "neb_1kb_plus": {
        "id": "neb_1kb_plus",
        "name": "NEB 1 kb Plus DNA Ladder",
        "range_bp": [100, 10000],
        "bands_bp": [10000, 8000, 6000, 5000, 4000, 3000, 2000, 1500, 1200, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100],
        "bright_reference_bp": [3000, 1000, 500],
        "note": "Broad-range agarose ladder (100 bp – 10 kb); 3.0 / 1.0 / 0.5 kb reference bands.",
    },
    "neb_1kb": {
        "id": "neb_1kb",
        "name": "NEB 1 kb DNA Ladder",
        "range_bp": [500, 10000],
        "bands_bp": [10000, 8000, 6000, 5000, 4000, 3000, 2000, 1500, 1000, 500],
        "bright_reference_bp": [3000],
        "note": "Standard plasmid/digest ladder (0.5 – 10 kb); 3.0 kb bright reference band.",
    },
    "neb_100bp": {
        "id": "neb_100bp",
        "name": "NEB 100 bp DNA Ladder",
        "range_bp": [100, 1517],
        "bands_bp": [1517, 1200, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100],
        "bright_reference_bp": [1000, 500],
        "note": "High-resolution PCR amplicon ladder (100 – 1,517 bp); 1.0 / 0.5 kb bright bands.",
    },
    "thermo_generuler_1kb_plus": {
        "id": "thermo_generuler_1kb_plus",
        "name": "Thermo GeneRuler 1 kb Plus",
        "range_bp": [75, 20000],
        "bands_bp": [20000, 10000, 7000, 5000, 4000, 3000, 2000, 1500, 1000, 700, 500, 400, 300, 200, 75],
        "bright_reference_bp": [5000, 1500, 500],
        "note": "Wide-range 75 bp – 20 kb DNA ladder; 5.0 / 1.5 / 0.5 kb bright bands.",
    },
    "lambda_hindiii": {
        "id": "lambda_hindiii",
        "name": "Lambda DNA / HindIII Digest",
        "range_bp": [125, 23130],
        "bands_bp": [23130, 9416, 6557, 4361, 2322, 2027, 564, 125],
        "bright_reference_bp": [23130, 4361],
        "note": "Classic bacteriophage λ HindIII restriction digest marker (125 bp – 23.1 kb).",
    },
}


class MarkerBand(StrictModel):
    y: float = Field(ge=0.0, le=100_000.0, description="Vertical migration coordinate (pixels or normalized 0..1).")
    size_bp: int = Field(ge=10, le=500_000, description="Known DNA fragment size in base pairs.")


class SampleBand(StrictModel):
    lane: str = Field(default="Sample 1", min_length=1, max_length=80)
    label: str = Field(default="", max_length=120)
    y: float = Field(ge=0.0, le=100_000.0)


class ExpectedDigestSpec(constructs.SequenceSource):
    enzymes: list[str] = Field(min_length=1, max_length=12)


class ExpectedPcrSpec(constructs.SequenceSource):
    forward: str = Field(min_length=10, max_length=160)
    reverse: str = Field(min_length=10, max_length=160)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    product_max: int = Field(default=20_000, ge=50, le=50_000)


class GelSizeInput(StrictModel):
    ladder_preset: str | None = Field(default=None, max_length=64)
    well_y: float = Field(default=0.0, ge=0.0, le=100_000.0)
    markers: list[MarkerBand] = Field(min_length=3, max_length=50)
    samples: list[SampleBand] = Field(default_factory=list, max_length=200)
    calibration_method: Literal["auto", "piecewise_monotone", "log_linear", "log_quadratic"] = "auto"
    expected_bands_bp: list[int] | None = Field(default=None, max_length=100)
    expected_digest: ExpectedDigestSpec | None = None
    expected_pcr: ExpectedPcrSpec | None = None
    tolerance_percent: float = Field(default=10.0, ge=1.0, le=50.0)

    @model_validator(mode="after")
    def validate_markers_and_expected(self):
        ys = [m.y for m in self.markers]
        bps = [m.size_bp for m in self.markers]
        if len(set(ys)) != len(ys):
            raise ValueError("Marker y coordinates must be distinct")
        if len(set(bps)) != len(bps):
            raise ValueError("Marker size_bp values must be distinct")
        if self.expected_bands_bp is not None and any(b <= 0 for b in self.expected_bands_bp):
            raise ValueError("expected_bands_bp entries must be positive integers")
        return self


def _pchip_slopes(xs: list[float], ys: list[float]) -> list[float]:
    """Fritsch-Carlson monotone piecewise cubic Hermite slopes for strictly increasing xs."""
    n = len(xs)
    hs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    deltas = [(ys[i + 1] - ys[i]) / hs[i] for i in range(n - 1)]
    if n == 2:
        return [deltas[0], deltas[0]]

    d = [0.0] * n
    for k in range(1, n - 1):
        if deltas[k - 1] == 0.0 or deltas[k] == 0.0 or (deltas[k - 1] * deltas[k] < 0.0):
            d[k] = 0.0
        else:
            w1 = 2.0 * hs[k] + hs[k - 1]
            w2 = hs[k] + 2.0 * hs[k - 1]
            d[k] = (w1 + w2) / (w1 / deltas[k - 1] + w2 / deltas[k])

    # One-sided shape-preserving endpoint slopes
    d0 = ((2.0 * hs[0] + hs[1]) * deltas[0] - hs[0] * deltas[1]) / (hs[0] + hs[1])
    if d0 * deltas[0] <= 0.0:
        d0 = 0.0
    elif abs(d0) > 3.0 * abs(deltas[0]):
        d0 = 3.0 * deltas[0]
    d[0] = d0

    dn = ((2.0 * hs[-1] + hs[-2]) * deltas[-1] - hs[-1] * deltas[-2]) / (hs[-1] + hs[-2])
    if dn * deltas[-1] <= 0.0:
        dn = 0.0
    elif abs(dn) > 3.0 * abs(deltas[-1]):
        dn = 3.0 * deltas[-1]
    d[-1] = dn
    return d


def _eval_pchip(xs: list[float], ys: list[float], slopes: list[float], x: float) -> float:
    """Evaluate monotone cubic Hermite interpolant for x in [xs[0], xs[-1]]."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    # Locate interval xs[i] <= x <= xs[i+1]
    lo, hi = 0, len(xs) - 2
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid - 1
    i = lo
    h = xs[i + 1] - xs[i]
    t = (x - xs[i]) / h
    h00 = (2.0 * t**3) - (3.0 * t**2) + 1.0
    h10 = (t**3) - (2.0 * t**2) + t
    h01 = (-2.0 * t**3) + (3.0 * t**2)
    h11 = (t**3) - (t**2)
    return h00 * ys[i] + h10 * h * slopes[i] + h01 * ys[i + 1] + h11 * h * slopes[i + 1]


def list_gel_ladders() -> dict[str, Any]:
    return {
        "preset_count": len(GEL_LADDER_PRESETS),
        "items": list(GEL_LADDER_PRESETS.values()),
    }


def _resolve_expected_bands(body: GelSizeInput, store) -> tuple[list[int], str | None]:
    if body.expected_bands_bp:
        return sorted(body.expected_bands_bp, reverse=True), "user_expected_bands"
    if body.expected_digest is not None:
        rec = constructs.resolve_record(store, body.expected_digest)
        dig = orfs_restriction.analyze_restriction(
            str(rec["sequence"]),
            topology=str(rec.get("topology", "linear")),
            enzymes=body.expected_digest.enzymes,
            digest_enzymes=body.expected_digest.enzymes,
        )
        digest_obj = dig.get("digest") or {}
        frags = sorted([int(f["length_bp"]) for f in digest_obj.get("fragments", [])], reverse=True)
        return frags, f"virtual_digest:{','.join(body.expected_digest.enzymes)}"
    if body.expected_pcr is not None:
        rec = constructs.resolve_record(store, body.expected_pcr)
        pcr = engines.simulate_pcr(
            str(rec["sequence"]),
            body.expected_pcr.forward,
            body.expected_pcr.reverse,
            topology=str(rec.get("topology", "linear")),
            product_min=1,
            product_max=body.expected_pcr.product_max,
            max_mismatches=body.expected_pcr.max_mismatches,
            include_amplicon_sequence=False,
        )
        prods = sorted([int(p["length_bp"]) for p in pcr["products"]], reverse=True)
        return prods, "in_silico_pcr"
    return [], None


def _assign_expected_bands(
    candidates: list[tuple[float, int, int, float]], observed_count: int, expected_count: int,
) -> list[tuple[float, int, int, float]]:
    """Maximize matched bands, then minimize total absolute percentage error."""
    if not candidates:
        return []
    by_position = {(candidate[2], candidate[1]): candidate for candidate in candidates}
    max_error = max(round(candidate[0] * 100) for candidate in candidates)
    # A missing band costs more than the sum of errors in any complete assignment.
    unmatched_cost = (min(observed_count, expected_count) + 1) * (max_error + 1)
    forbidden_cost = unmatched_cost + 1
    costs = [[forbidden_cost] * observed_count + [unmatched_cost] * expected_count
             for _ in range(expected_count)]
    for error, observed, expected, _ in candidates:
        costs[expected][observed] = round(error * 100)

    # Rectangular Hungarian algorithm. The extra columns represent unmatched expected bands.
    column_count = observed_count + expected_count
    row_potential = [0] * (expected_count + 1)
    col_potential = [0] * (column_count + 1)
    owner = [0] * (column_count + 1)
    previous = [0] * (column_count + 1)
    infinity = (expected_count + 1) * forbidden_cost
    for row in range(1, expected_count + 1):
        current = 0
        owner[0] = row
        slack = [infinity] * (column_count + 1)
        visited = [False] * (column_count + 1)
        while True:
            visited[current] = True
            active_row = owner[current]
            active_costs = costs[active_row - 1]
            shift = infinity
            next_column = 0
            for col in range(1, column_count + 1):
                if visited[col]:
                    continue
                reduced = active_costs[col - 1] - row_potential[active_row] - col_potential[col]
                if reduced < slack[col]:
                    slack[col] = reduced
                    previous[col] = current
                if slack[col] < shift:
                    shift = slack[col]
                    next_column = col
            for col in range(column_count + 1):
                if visited[col]:
                    row_potential[owner[col]] += shift
                    col_potential[col] -= shift
                else:
                    slack[col] -= shift
            current = next_column
            if owner[current] == 0:
                break
        while current:
            parent = previous[current]
            owner[current] = owner[parent]
            current = parent
    assignment = []
    for observed in range(observed_count):
        candidate = by_position.get((owner[observed + 1] - 1, observed))
        if candidate is not None:
            assignment.append(candidate)
    return sorted(assignment)


def calibrate_and_size_gel(body: GelSizeInput, store=None) -> dict[str, Any]:
    """Calibrate a gel from marker (y, bp) points and calculate sample fragment lengths & expected deltas."""
    # Sort markers by increasing migration coordinate y (larger DNA migrates slower -> smaller y!).
    ordered = sorted(body.markers, key=lambda m: m.y)
    d_vals = [float(m.y - body.well_y) for m in ordered]
    bp_vals = [int(m.size_bp) for m in ordered]
    log_vals = [math.log10(float(b)) for b in bp_vals]

    # Enforce physical electrophoresis monotonicity: increasing migration distance y must decrease DNA bp!
    for i in range(len(bp_vals) - 1):
        if bp_vals[i] <= bp_vals[i + 1]:
            raise ApiError(
                422,
                "NON_MONOTONIC_MARKERS",
                f"Marker sizes must decrease strictly with migration distance y: "
                f"y={ordered[i].y} ({bp_vals[i]} bp) vs y={ordered[i + 1].y} ({bp_vals[i + 1]} bp).",
            )

    x_arr = np.asarray(d_vals, dtype=np.float64)
    y_arr = np.asarray(log_vals, dtype=np.float64)

    # 1. Fit OLS log-linear regression: log10(bp) = slope * d + intercept
    lin_slope, lin_intercept = (float(v) for v in np.polyfit(x_arr, y_arr, 1))
    lin_pred = lin_slope * x_arr + lin_intercept
    ss_tot = float(np.sum((y_arr - np.mean(y_arr)) ** 2))
    ss_res_lin = float(np.sum((y_arr - lin_pred) ** 2))
    r2_lin = round(1.0 - ss_res_lin / ss_tot, 6) if ss_tot > 0 else 1.0
    rmse_lin = round(math.sqrt(ss_res_lin / len(x_arr)), 5)

    # 2. Fit OLS log-quadratic regression (when >= 4 markers)
    use_quad = len(x_arr) >= 4
    quad_coeffs: list[float] | None = None
    r2_quad: float | None = None
    rmse_quad: float | None = None
    if use_quad:
        qc = [float(v) for v in np.polyfit(x_arr, y_arr, 2)]
        q_pred = qc[0] * (x_arr ** 2) + qc[1] * x_arr + qc[2]
        ss_res_q = float(np.sum((y_arr - q_pred) ** 2))
        quad_coeffs = [round(c, 8) for c in qc]
        r2_quad = round(1.0 - ss_res_q / ss_tot, 6) if ss_tot > 0 else 1.0
        rmse_quad = round(math.sqrt(ss_res_q / len(x_arr)), 5)

    # 3. Fit monotone piecewise cubic Hermite (PCHIP)
    pchip_slopes = _pchip_slopes(d_vals, log_vals)

    active_method = body.calibration_method
    if active_method == "log_quadratic" and not use_quad:
        active_method = "log_linear"

    def _predict_log10(d: float) -> tuple[float, bool, str]:
        extrapolated = d < d_vals[0] or d > d_vals[-1]
        if active_method == "log_linear":
            return lin_slope * d + lin_intercept, extrapolated, "log_linear"
        if active_method == "log_quadratic" and quad_coeffs is not None:
            a2, a1, a0 = quad_coeffs
            return a2 * (d ** 2) + a1 * d + a0, extrapolated, "log_quadratic"
        # "auto" or "piecewise_monotone": exact monotone PCHIP in-range, log-linear extrapolation outside range
        if not extrapolated:
            return _eval_pchip(d_vals, log_vals, pchip_slopes, d), False, "piecewise_monotone"
        # Continuous tangent-matched linear extrapolation from nearest marker using global log-linear slope
        if d < d_vals[0]:
            return log_vals[0] + lin_slope * (d - d_vals[0]), True, "log_linear_extrapolated"
        return log_vals[-1] + lin_slope * (d - d_vals[-1]), True, "log_linear_extrapolated"

    # Marker residuals (report OLS log-linear residual for quality transparency + active model fit)
    marker_residuals: list[dict[str, Any]] = []
    max_abs_pct = 0.0
    for idx, m in enumerate(ordered):
        d = d_vals[idx]
        pred_lin_bp = 10.0 ** (lin_slope * d + lin_intercept)
        resid_log = float(log_vals[idx] - (lin_slope * d + lin_intercept))
        resid_pct = 100.0 * (pred_lin_bp - m.size_bp) / m.size_bp
        max_abs_pct = max(max_abs_pct, abs(resid_pct))
        marker_residuals.append({
            "index": idx + 1,
            "y": m.y,
            "migration_distance": round(d, 3),
            "standard_bp": m.size_bp,
            "log10_bp": round(log_vals[idx], 4),
            "linear_fit_bp": round(pred_lin_bp, 1),
            "residual_log10": round(resid_log, 5),
            "residual_percent": round(resid_pct, 2),
        })

    # Curve points for plotting calibration chart
    curve_points: list[dict[str, Any]] = []
    d_lo, d_hi = d_vals[0], d_vals[-1]
    for step_i in range(25):
        d_pt = d_lo + (d_hi - d_lo) * (step_i / 24.0)
        lg, _, _ = _predict_log10(d_pt)
        curve_points.append({
            "y": round(d_pt + body.well_y, 3),
            "migration_distance": round(d_pt, 3),
            "log10_bp": round(lg, 4),
            "predicted_bp": round(10.0 ** lg, 1),
        })

    expected_bps, expected_source = _resolve_expected_bands(body, store)

    sized_samples: list[dict[str, Any]] = []
    any_extrapolated = False
    for idx, sb in enumerate(body.samples, start=1):
        d = float(sb.y - body.well_y)
        lg, extrap, model_used = _predict_log10(d)
        if extrap:
            any_extrapolated = True
        est_bp = round(10.0 ** max(0.5, min(6.5, lg)), 1)
        row: dict[str, Any] = {
            "index": idx,
            "lane": sb.lane,
            "label": sb.label or f"Band_{idx}",
            "y": sb.y,
            "migration_distance": round(d, 3),
            "estimated_bp": est_bp,
            "estimated_bp_int": round(est_bp),
            "log10_bp": round(lg, 4),
            "extrapolated": extrap,
            "model_used": model_used,
        }
        if expected_bps:
            nearest = min(expected_bps, key=lambda eb: abs(eb - est_bp))
            delta_bp = round(est_bp - nearest, 1)
            delta_pct = round(100.0 * delta_bp / nearest, 2)
            row["nearest_expected_bp"] = nearest
            row["delta_bp"] = delta_bp
            row["delta_percent"] = delta_pct
            row["within_tolerance"] = abs(delta_pct) <= body.tolerance_percent
        sized_samples.append(row)

    # Per-lane 1-to-1 expected band matching (F17): detect missing expected bands, extra bands, and ambiguity
    lane_order: list[str] = []
    by_lane: dict[str, list[dict[str, Any]]] = {}
    for row in sized_samples:
        ln = str(row["lane"])
        if ln not in by_lane:
            lane_order.append(ln)
            by_lane[ln] = []
        by_lane[ln].append(row)

    lane_assessments: list[dict[str, Any]] = []
    any_missing_expected = False
    any_extra_unexpected = False
    any_ambiguous_match = False

    for ln in lane_order:
        lane_rows = by_lane[ln]
        extrap_rows = [
            {"sample_index": r["index"], "label": r["label"], "estimated_bp": r["estimated_bp"]}
            for r in lane_rows
            if r["extrapolated"]
        ]
        if not expected_bps:
            lane_assessments.append({
                "lane": ln,
                "observed_count": len(lane_rows),
                "expected_count": 0,
                "matched_pairs": [],
                "missing_expected_bands_bp": [],
                "extra_unexpected_bands": [],
                "ambiguous_matches": [],
                "extrapolated_bands": extrap_rows,
                "lane_status": "warn" if extrap_rows else "ok",
            })
            continue

        # Collect every within-tolerance (obs_pos, exp_pos) candidate pair
        candidates: list[tuple[float, int, int, float]] = []
        exp_to_obs: dict[int, list[int]] = {}
        obs_to_exp: dict[int, list[int]] = {}
        for obs_i, r in enumerate(lane_rows):
            est = float(r["estimated_bp"])
            for exp_i, ebp in enumerate(expected_bps):
                delta_bp = round(est - ebp, 1)
                delta_pct = round(100.0 * delta_bp / ebp, 2)
                if abs(delta_pct) <= body.tolerance_percent:
                    candidates.append((abs(delta_pct), obs_i, exp_i, delta_pct))
                    exp_to_obs.setdefault(exp_i, []).append(obs_i)
                    obs_to_exp.setdefault(obs_i, []).append(exp_i)

        # Record any ambiguity: >=2 observed bands matching same expected band, OR >=2 expected bands matching one observed band
        ambiguous_matches: list[dict[str, Any]] = []
        ambiguous_obs_indices: set[int] = set()
        for exp_i, obs_list in sorted(exp_to_obs.items()):
            if len(obs_list) > 1:
                any_ambiguous_match = True
                ambiguous_obs_indices.update(obs_list)
                ambiguous_matches.append({
                    "kind": "multiple_observed_for_expected",
                    "expected_bp": expected_bps[exp_i],
                    "candidate_sample_indices": [lane_rows[oi]["index"] for oi in obs_list],
                    "candidate_labels": [lane_rows[oi]["label"] for oi in obs_list],
                    "candidate_estimated_bp": [lane_rows[oi]["estimated_bp"] for oi in obs_list],
                })
        for obs_i, exp_list in sorted(obs_to_exp.items()):
            if len(exp_list) > 1:
                any_ambiguous_match = True
                ambiguous_obs_indices.add(obs_i)
                ambiguous_matches.append({
                    "kind": "multiple_expected_for_observed",
                    "sample_index": lane_rows[obs_i]["index"],
                    "label": lane_rows[obs_i]["label"],
                    "estimated_bp": lane_rows[obs_i]["estimated_bp"],
                    "candidate_expected_bp": [expected_bps[ei] for ei in exp_list],
                })

        assignment = _assign_expected_bands(candidates, len(lane_rows), len(expected_bps))
        used_obs: set[int] = set()
        used_exp: set[int] = set()
        matched_pairs: list[dict[str, Any]] = []
        for _abs_pct, obs_i, exp_i, delta_pct in assignment:
            used_obs.add(obs_i)
            used_exp.add(exp_i)
            r = lane_rows[obs_i]
            ebp = expected_bps[exp_i]
            r["assigned_expected_bp"] = ebp
            r["match_status"] = "matched_ambiguous" if obs_i in ambiguous_obs_indices else "matched"
            matched_pairs.append({
                "sample_index": r["index"],
                "label": r["label"],
                "estimated_bp": r["estimated_bp"],
                "expected_bp": ebp,
                "delta_bp": round(float(r["estimated_bp"]) - ebp, 1),
                "delta_percent": delta_pct,
            })

        missing_expected = [expected_bps[ei] for ei in range(len(expected_bps)) if ei not in used_exp]
        extra_unexpected: list[dict[str, Any]] = []
        for obs_i, r in enumerate(lane_rows):
            if obs_i not in used_obs:
                r["assigned_expected_bp"] = None
                r["match_status"] = "ambiguous_extra" if obs_i in ambiguous_obs_indices else "unexpected_extra"
                extra_unexpected.append({
                    "sample_index": r["index"],
                    "label": r["label"],
                    "estimated_bp": r["estimated_bp"],
                    "nearest_expected_bp": r.get("nearest_expected_bp"),
                    "delta_percent": r.get("delta_percent"),
                    "reason": "duplicate_near_already_matched_expected" if obs_i in ambiguous_obs_indices else "no_matching_expected_band",
                })

        if missing_expected:
            any_missing_expected = True
        if extra_unexpected:
            any_extra_unexpected = True

        lane_status = (
            "mismatch"
            if (missing_expected or extra_unexpected)
            else ("warn" if extrap_rows or ambiguous_matches else "pass")
        )
        lane_assessments.append({
            "lane": ln,
            "observed_count": len(lane_rows),
            "expected_count": len(expected_bps),
            "matched_pairs": matched_pairs,
            "missing_expected_bands_bp": missing_expected,
            "extra_unexpected_bands": extra_unexpected,
            "ambiguous_matches": ambiguous_matches,
            "extrapolated_bands": extrap_rows,
            "lane_status": lane_status,
        })

    # Spreadsheet-safe CSV report
    csv_buf = io.StringIO(newline="")
    writer = csv.writer(csv_buf)
    writer.writerow((
        "index", "lane", "label", "y", "estimated_bp", "extrapolated",
        "nearest_expected_bp", "assigned_expected_bp", "match_status",
        "delta_bp", "delta_percent", "within_tolerance",
    ))
    for s in sized_samples:
        writer.writerow((
            s["index"],
            spreadsheet_cell(s["lane"]),
            spreadsheet_cell(s["label"]),
            s["y"],
            s["estimated_bp"],
            s["extrapolated"],
            s.get("nearest_expected_bp", ""),
            s.get("assigned_expected_bp", "") if s.get("assigned_expected_bp") is not None else "",
            spreadsheet_cell(str(s.get("match_status", ""))),
            s.get("delta_bp", ""),
            s.get("delta_percent", ""),
            s.get("within_tolerance", ""),
        ))

    warnings: list[str] = []
    if r2_lin < 0.96:
        warnings.append("LOW_LOG_LINEAR_R2_CHECK_MARKER_ANNOTATIONS_OR_AGAROSE_NONLINEARITY")
    if any_extrapolated:
        warnings.append("ONE_OR_MORE_SAMPLE_BANDS_OUTSIDE_MARKER_RANGE_EXTRAPOLATED")
    if any_missing_expected:
        warnings.append("MISSING_EXPECTED_BANDS")
    if any_extra_unexpected:
        warnings.append("EXTRA_UNEXPECTED_BANDS")
    if any_ambiguous_match:
        warnings.append("AMBIGUOUS_EXPECTED_MATCH")

    spec_digest = sha256(canonical(body.model_dump(mode="json")))
    return {
        "method": "real_gel_sizing_v1",
        "validation": "untested",
        "ladder_preset": body.ladder_preset,
        "well_y": body.well_y,
        "calibration_method": active_method,
        "provenance": {
            "algorithm": "real_gel_sizing_v1",
            "calibration_method": active_method,
            "ladder_preset": body.ladder_preset,
            "input_sha256": spec_digest,
            "marker_count": len(ordered),
            "sample_count": len(sized_samples),
        },
        "calibration": {
            "marker_count": len(ordered),
            "marker_bp_range": [min(bp_vals), max(bp_vals)],
            "marker_y_range": [ordered[0].y, ordered[-1].y],
            "log_linear": {
                "slope": round(lin_slope, 8),
                "intercept": round(lin_intercept, 6),
                "r_squared": r2_lin,
                "rmse_log10": rmse_lin,
                "max_abs_residual_percent": round(max_abs_pct, 2),
            },
            "log_quadratic": (
                {"coefficients": quad_coeffs, "r_squared": r2_quad, "rmse_log10": rmse_quad}
                if quad_coeffs is not None
                else None
            ),
            "marker_residuals": marker_residuals,
            "curve_points": curve_points,
        },
        "expected_comparison": {
            "source": expected_source,
            "expected_bands_bp": expected_bps,
            "tolerance_percent": body.tolerance_percent,
            "lane_assessments": lane_assessments,
        },
        "lane_assessments": lane_assessments,
        "sample_count": len(sized_samples),
        "sized_samples": sized_samples,
        "csv_report": csv_buf.getvalue(),
        "warnings": warnings,
        "limitations": [
            "AGAROSE_MIGRATION_DEPENDS_ON_DNA_CONFORMATION_SUPERCOILED_VS_LINEAR",
            "BAND_SIZING_IS_COMPUTATIONAL_FROM_USER_COORDINATES_AND_NOT_CERTIFIED_QC",
        ],
    }


@router.get("/tools/gel/ladders")
def api_gel_ladders() -> dict[str, Any]:
    """List built-in standard DNA ladder presets for gel calibration."""
    return list_gel_ladders()


@router.post("/tools/gel/size")
def api_gel_size(body: GelSizeInput, request: Request) -> dict[str, Any]:
    """Calibrate marker bands via log10(bp) regression & monotone PCHIP spline and estimate sample bp."""
    return calibrate_and_size_gel(body, store=store_for(request))
