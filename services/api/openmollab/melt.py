"""Summaries of already measured fluorescence-versus-temperature curves, optional SG smoothing, and theory Tm comparison."""
from __future__ import annotations

import re
from itertools import groupby, pairwise
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import APIRouter
from pydantic import Field, StringConstraints, model_validator

from .bio import StrictModel
from .storage import canonical, sha256
from .thermo import Conditions, predict_amplicon_thermo

router = APIRouter(tags=["Measured-data quality"])
Temperature = Annotated[float, Field(strict=True, ge=0, le=120)]
Signal = Annotated[float, Field(strict=True, ge=-1e9, le=1e9)]
METHOD: Literal["negative_interval_slope_v1"] = "negative_interval_slope_v1"


class Point(StrictModel):
    temperature_c: Temperature
    fluorescence: Signal


class Curve(StrictModel):
    well_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    points: list[Point] = Field(min_length=4, max_length=4000)


class MeltInput(StrictModel):
    curves: list[Curve] = Field(min_length=1, max_length=48)
    minimum_peak_height: float = Field(
        default=0, ge=0, le=1e14, description="Lower bound for positive local maxima, in fluorescence units per °C."
    )
    enable_smoothing: bool = False
    sg_window: int = Field(default=7, ge=5, le=31, description="Odd Savitzky-Golay polynomial window size.")
    sg_polyorder: int = Field(default=2, ge=1, le=4, description="Savitzky-Golay polynomial order (< sg_window).")
    baseline_correction: bool = False
    sort_by_temperature: bool = Field(
        default=False,
        description="Opt-in normalization for raw instrument melt exports with minor temperature order reversals or duplicate temperatures.",
    )
    expected_amplicon_sequence: str | None = Field(default=None, min_length=10, max_length=20_000)
    expected_amplicon_conditions: Conditions | None = None

    @model_validator(mode="after")
    def distinct_wells(self):
        if len({curve.well_id for curve in self.curves}) != len(self.curves):
            raise ValueError("A well can occur only once in a submission")
        if sum(len(curve.points) for curve in self.curves) > 50_000:
            raise ValueError("Submit at most 50,000 measured points")
        if self.sg_window % 2 == 0:
            raise ValueError("sg_window must be an odd integer")
        if self.sg_polyorder >= self.sg_window:
            raise ValueError("sg_polyorder must be strictly less than sg_window")
        if self.expected_amplicon_sequence is not None:
            clean = re.sub(r"\s+", "", self.expected_amplicon_sequence).upper()
            if len(clean) < 10 or not re.fullmatch(r"[ACGT]+", clean):
                raise ValueError("expected_amplicon_sequence must contain at least 10 unambiguous ACGT bases")
        if not self.sort_by_temperature:
            for curve in self.curves:
                if any(right.temperature_c - left.temperature_c < 1e-5 for left, right in pairwise(curve.points)):
                    raise ValueError("Temperatures must increase, with neighboring values at least 0.00001 °C apart")
        else:
            for curve in self.curves:
                pts_norm, _, _ = _normalize_curve_points(curve.points)
                if len(pts_norm) < 4:
                    raise ValueError("Each melt curve must retain at least 4 distinct temperature points after sorting")
        return self


def _normalize_curve_points(points: list[Point]) -> tuple[list[Point], int, int]:
    """Sort points by temperature ascending and average duplicate temperatures within 1e-5 °C."""
    reversals = sum(1 for left, right in pairwise(points) if right.temperature_c < left.temperature_c)
    ordered = sorted(points, key=lambda p: p.temperature_c)
    merged: list[Point] = []
    dup_count = 0
    i = 0
    n = len(ordered)
    while i < n:
        t0 = ordered[i].temperature_c
        f_sum = ordered[i].fluorescence
        cnt = 1
        j = i + 1
        while j < n and abs(ordered[j].temperature_c - t0) < 1e-5:
            f_sum += ordered[j].fluorescence
            cnt += 1
            j += 1
        if cnt > 1:
            dup_count += cnt - 1
        merged.append(Point(temperature_c=t0, fluorescence=f_sum / cnt))
        i = j
    return merged, reversals, dup_count


class IntervalSlope(StrictModel):
    start_c: float
    end_c: float
    midpoint_c: float
    negative_slope: float


class SmoothedPoint(StrictModel):
    temperature_c: float
    smoothed_fluorescence: float
    negative_derivative: float
    baseline_corrected_derivative: float


class Peak(StrictModel):
    temperature_c: float
    height: float
    start_c: float
    end_c: float


class TheoreticalComparison(StrictModel):
    observed_primary_tm_c: float | None
    predicted_amplicon_tm_c: float | None
    delta_tm_c: float | None
    within_3c: bool | None
    source: Literal["smoothed", "raw"]


class CurveSummary(StrictModel):
    well_id: str
    intervals: list[IntervalSlope]
    observed_local_peaks: list[Peak]
    smoothed_derivative: list[SmoothedPoint] | None = None
    smoothed_peaks: list[Peak] | None = None
    theoretical_comparison: TheoreticalComparison | None = None
    warnings: list[str]


class MeltResult(StrictModel):
    method: Literal["negative_interval_slope_v1"] = METHOD
    input_sha256: str
    min_height: float
    smoothing_enabled: bool = False
    baseline_correction_enabled: bool = False
    sg_window: int | None = None
    sg_polyorder: int | None = None
    theoretical_amplicon: dict[str, Any] | None = None
    curves: list[CurveSummary]
    limitations: list[str]


def _savitzky_golay_negative_derivative(
    temps: np.ndarray,
    fluor: np.ndarray,
    *,
    window: int,
    polyorder: int,
    baseline_correction: bool,
) -> tuple[list[SmoothedPoint], list[Peak]]:
    """Compute Savitzky-Golay smoothed -dF/dT on arbitrary (uniform or irregular) temperature grids."""
    n = len(temps)
    eff_win = min(window, n if n % 2 == 1 else n - 1)
    eff_win = max(3, eff_win)
    eff_order = min(polyorder, eff_win - 1)
    half = eff_win // 2

    sm_f = np.zeros(n, dtype=float)
    neg_df = np.zeros(n, dtype=float)

    for i in range(n):
        lo = max(0, min(i - half, n - eff_win))
        hi = lo + eff_win
        dt = temps[lo:hi] - temps[i]
        y_win = fluor[lo:hi]
        # Scale dt to [-1, 1] for numerical conditioning on fine grids
        scale = float(np.max(np.abs(dt))) or 1.0
        u = dt / scale
        vander = np.vander(u, N=eff_order + 1, increasing=True)
        coeffs, *_ = np.linalg.lstsq(vander, y_win, rcond=None)
        sm_f[i] = float(coeffs[0])
        # Derivative wrt T is c1 / scale; negative derivative is -c1 / scale
        neg_df[i] = float(-coeffs[1] / scale) if len(coeffs) > 1 else 0.0

    # Optional linear baseline correction across the low-T and high-T tails of -dF/dT.
    corr_df = neg_df.copy()
    if baseline_correction and n >= 5:
        flank = max(1, min(3, n // 5))
        t_left = float(np.mean(temps[:flank]))
        y_left = float(np.min(neg_df[:flank]))
        t_right = float(np.mean(temps[-flank:]))
        y_right = float(np.min(neg_df[-flank:]))
        span_t = max(1e-6, t_right - t_left)
        baseline = y_left + (y_right - y_left) * (temps - t_left) / span_t
        corr_df = neg_df - baseline

    points = [
        SmoothedPoint(
            temperature_c=round(float(temps[i]), 4),
            smoothed_fluorescence=round(float(sm_f[i]), 4),
            negative_derivative=round(float(neg_df[i]), 4),
            baseline_corrected_derivative=round(float(corr_df[i]), 4),
        )
        for i in range(n)
    ]

    # Detect interior local maxima on active derivative series with 3-point quadratic vertex refinement.
    active = corr_df if baseline_correction else neg_df
    peaks: list[Peak] = []
    for i in range(1, n - 1):
        val = float(active[i])
        if val <= 0.0:
            continue
        if val > float(active[i - 1]) and val >= float(active[i + 1]):
            # Parabolic interpolation over (i-1, i, i+1) for sub-step peak Tm
            t0, t1, t2 = float(temps[i - 1]), float(temps[i]), float(temps[i + 1])
            y0, y1, y2 = float(active[i - 1]), val, float(active[i + 1])
            denom = (t0 - t1) * (t0 - t2) * (t1 - t2)
            peak_t = t1
            if abs(denom) > 1e-12:
                a_q = (t2 * (y1 - y0) + t1 * (y0 - y2) + t0 * (y2 - y1)) / denom
                b_q = (t2 * t2 * (y0 - y1) + t1 * t1 * (y2 - y0) + t0 * t0 * (y1 - y2)) / denom
                if a_q < -1e-12:
                    vertex = -b_q / (2.0 * a_q)
                    if t0 <= vertex <= t2:
                        peak_t = vertex
            peaks.append(Peak(temperature_c=round(peak_t, 3), height=round(val, 4), start_c=t0, end_c=t2))
    peaks.sort(key=lambda pk: (-pk.height, pk.temperature_c))
    return points, peaks


def spectrum(
    curve: Curve,
    minimum: float,
    *,
    enable_smoothing: bool = False,
    sg_window: int = 7,
    sg_polyorder: int = 2,
    baseline_correction: bool = False,
    sort_by_temperature: bool = False,
    predicted_tm_c: float | None = None,
) -> CurveSummary:
    extra_warnings: list[str] = []
    pts = curve.points
    if sort_by_temperature:
        pts, reversals, dups = _normalize_curve_points(pts)
        if reversals > 0:
            extra_warnings.append(f"TEMPERATURE_ORDER_NORMALIZED_REVERSALS_{reversals}")
        if dups > 0:
            extra_warnings.append(f"DUPLICATE_TEMPERATURES_AVERAGED_{dups}")
    intervals = [
        IntervalSlope(start_c=left.temperature_c, end_c=right.temperature_c,
                      midpoint_c=(left.temperature_c + right.temperature_c) / 2,
                      negative_slope=(left.fluorescence - right.fluorescence) /
                                     (right.temperature_c - left.temperature_c))
        for left, right in pairwise(pts)
    ]
    # Treat adjoining intervals with an identical slope as one plateau. A peak
    # must have lower neighbors on both sides, allowing for irregular steps.
    plateaus = [list(run) for _, run in groupby(intervals, key=lambda item: item.negative_slope)]
    peaks = []
    for i in range(1, len(plateaus) - 1):
        run = plateaus[i]
        height = run[0].negative_slope
        if height <= 0 or height < minimum:
            continue
        if height > max(plateaus[i - 1][0].negative_slope, plateaus[i + 1][0].negative_slope):
            start, end = run[0].start_c, run[-1].end_c
            peaks.append(Peak(temperature_c=(start + end) / 2, height=height, start_c=start, end_c=end))

    sm_points: list[SmoothedPoint] | None = None
    sm_peaks: list[Peak] | None = None
    if enable_smoothing or baseline_correction:
        temps = np.array([p.temperature_c for p in pts], dtype=float)
        fluor = np.array([p.fluorescence for p in pts], dtype=float)
        sm_points, raw_sm_peaks = _savitzky_golay_negative_derivative(
            temps,
            fluor,
            window=sg_window,
            polyorder=sg_polyorder,
            baseline_correction=baseline_correction,
        )
        sm_peaks = [pk for pk in raw_sm_peaks if pk.height >= minimum]

    warnings = ([] if peaks else ["NO_INTERIOR_PEAK_OBSERVED"]) + extra_warnings
    if sm_peaks is not None and not sm_peaks:
        warnings.append("NO_SMOOTHED_INTERIOR_PEAK_OBSERVED")

    theo_comp: TheoreticalComparison | None = None
    if predicted_tm_c is not None:
        use_smoothed = sm_peaks is not None
        active_peaks = sm_peaks if use_smoothed else peaks
        primary = max(active_peaks, key=lambda pk: pk.height) if active_peaks else None
        obs_tm = primary.temperature_c if primary is not None else None
        delta = round(obs_tm - predicted_tm_c, 2) if obs_tm is not None else None
        theo_comp = TheoreticalComparison(
            observed_primary_tm_c=obs_tm,
            predicted_amplicon_tm_c=predicted_tm_c,
            delta_tm_c=delta,
            within_3c=(abs(delta) <= 3.0) if delta is not None else None,
            source="smoothed" if use_smoothed else "raw",
        )
        if delta is not None and abs(delta) > 3.0:
            warnings.append("OBSERVED_MELT_DEVIATES_FROM_THEORETICAL_TM")

    return CurveSummary(
        well_id=curve.well_id,
        intervals=intervals,
        observed_local_peaks=peaks,
        smoothed_derivative=sm_points,
        smoothed_peaks=sm_peaks,
        theoretical_comparison=theo_comp,
        warnings=warnings,
    )


@router.post("/quality/qpcr/melt", response_model=MeltResult)
def summarize_curves(body: MeltInput):
    theo_info: dict[str, Any] | None = None
    pred_tm: float | None = None
    if body.expected_amplicon_sequence is not None:
        clean_seq = re.sub(r"\s+", "", body.expected_amplicon_sequence).upper()
        theo_info = predict_amplicon_thermo(clean_seq, body.expected_amplicon_conditions)
        pred_tm = theo_info.get("amplicon_tm_c")

    smooth_active = body.enable_smoothing or body.baseline_correction
    limitations = [
        "SAVITZKY_GOLAY_SMOOTHED_DERIVATIVE_APPLIED" if smooth_active else "NO_BASELINE_OR_SMOOTHING",
        "ENDPOINT_PEAKS_UNRESOLVED",
        "LOCAL_MAXIMA_DO_NOT_IDENTIFY_AMPLICONS",
    ]
    if theo_info is not None:
        limitations.append("THEORETICAL_TM_DEPENDS_ON_SALT_AND_DYE_CONDITIONS")
    if body.sort_by_temperature:
        limitations.append("RAW_CURVE_SORTED_ASCENDING_BY_TEMPERATURE")

    return MeltResult(
        input_sha256=sha256(canonical(body.model_dump(mode="json"))),
        min_height=body.minimum_peak_height,
        smoothing_enabled=body.enable_smoothing,
        baseline_correction_enabled=body.baseline_correction,
        sg_window=body.sg_window if smooth_active else None,
        sg_polyorder=body.sg_polyorder if smooth_active else None,
        theoretical_amplicon=theo_info,
        curves=[
            spectrum(
                curve,
                body.minimum_peak_height,
                enable_smoothing=body.enable_smoothing,
                sg_window=body.sg_window,
                sg_polyorder=body.sg_polyorder,
                baseline_correction=body.baseline_correction,
                sort_by_temperature=body.sort_by_temperature,
                predicted_tm_c=pred_tm,
            )
            for curve in body.curves
        ],
        limitations=limitations,
    )
