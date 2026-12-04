"""Single-assay OD450 plate-reader CSV, four-parameter logistic calibration and interpolation."""
import csv
import io
import math
import re
from collections import defaultdict
from statistics import fmean, stdev
from typing import NoReturn

from .storage import ApiError

MAX_BYTES = 1024 * 1024
REQUIRED = {"well", "role", "sample", "concentration", "od450", "unit"}
WELL = re.compile(r"([A-Z]|A[A-F])0*([1-9][0-9]?)\Z")


def invalid(message: str) -> NoReturn:
    raise ApiError(422, "INVALID_ELISA_PLATE", message)


def _number(text, name, well):
    try:
        value = float(text)
    except ValueError:
        invalid(f"Invalid {name} at {well}.")
    if not math.isfinite(value) or abs(value) > 1e16:
        invalid(f"Invalid {name} at {well}.")
    return value


def _plate(raw):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames or []
        if len(fields) != len(set(fields)) or not REQUIRED <= set(fields) <= REQUIRED | {"dilution"}:
            invalid("Expected UTF-8 CSV columns well,role,sample,concentration,od450,unit and optional dilution.")
        standards = defaultdict(list)
        samples = defaultdict(list)
        blanks = []
        wells: set[tuple[str, int]] = set()
        units = set()
        for row in reader:
            if None in row or None in row.values():
                invalid(f"Inconsistent columns on row {reader.line_num}.")
            r = {k: v.strip() for k, v in row.items()}
            well = r["well"].upper()
            match = WELL.fullmatch(well)
            # Largest accepted format is a 1536-well plate (32 rows x 48 columns).
            if not match or int(match[2]) > 48:
                invalid(f"Invalid well on row {reader.line_num}.")
            key = (match[1], int(match[2]))
            if key in wells:
                invalid(f"Duplicate well {well}.")
            wells.add(key)
            od = _number(r["od450"], "OD450", well)
            role = r["role"].lower()
            if r["unit"]:
                if len(r["unit"]) > 40 or not r["unit"].isprintable():
                    invalid(f"Invalid concentration unit at {well}.")
                units.add(r["unit"])
            if role == "sample":
                if not r["sample"] or len(r["sample"]) > 200 or r["concentration"] or not r["unit"]:
                    invalid(f"Sample {well} requires a name and unit, with no known concentration.")
                dilution = _number(r.get("dilution") or "1", "dilution", well)
                if dilution < 1:
                    invalid(f"Dilution factor must be at least 1 at {well}.")
                samples[(r["sample"], dilution)].append(od)
            elif role in {"blank", "standard"}:
                if r.get("dilution") and _number(r["dilution"], "dilution", well) != 1:
                    invalid(f"Only samples may have dilution factors at {well}.")
                if role == "blank":
                    if r["concentration"]:
                        invalid(f"Blank {well} must have no known concentration; mark a zero calibrator as standard.")
                    blanks.append(od)
                else:
                    conc = _number(r["concentration"], "concentration", well)
                    if conc < 0 or 0 < conc < 1e-16 or not r["unit"]:
                        invalid(f"Invalid standard concentration or missing unit at {well}.")
                    standards[conc].append(od)
            else:
                invalid(f"Unknown role at {well}; use blank, standard or sample.")
    except (UnicodeDecodeError, csv.Error):
        invalid("Invalid UTF-8 CSV.")
    if len(units) != 1 or len(standards) < 5 or not samples:
        invalid("Provide one concentration unit, five or more distinct standard concentrations and at least one sample.")
    return standards, samples, blanks, units.pop(), len(wells)


def _fraction(log_x, midpoint, slope):
    z = (log_x - midpoint) * slope
    e = math.exp(-abs(z))
    return 1 / (1 + e) if z >= 0 else e / (1 + e)


def _fit(xs, ys):
    logs = [math.log(x) if x else -math.inf for x in xs]
    lo = min(x for x in logs if math.isfinite(x))
    hi = max(logs)
    y_bar = fmean(ys)
    total = sum((y - y_bar) ** 2 for y in ys)
    if total <= 0 or hi <= lo:
        invalid("The standards do not span a measurable response.")

    import numpy as np
    from scipy.optimize import least_squares
    from scipy.special import expit

    # Normalize OD for numerical stability. Use the mean of each standard
    # concentration once, so an extra replicate cannot change its fit weight.
    response_scale = max(ys) - min(ys)
    y = (np.asarray(ys) - y_bar) / response_scale
    log_x = np.asarray(logs)

    def residual(params):
        zero, high, mid, log_slope = params
        fraction = expit((log_x - mid) * np.exp(log_slope))
        return zero + (high - zero) * fraction - y

    bounds = ([-np.inf, -np.inf, lo, math.log(.05)], [np.inf, np.inf, hi, math.log(32)])
    mid = (hi + lo) / 2
    fits = [least_squares(residual, (y[0], y[-1], mid, math.log(s)), bounds=bounds, max_nfev=500)
            for s in (0.5, 1.5, 4)]
    valid = [fit for fit in fits if fit.success and np.linalg.matrix_rank(fit.jac) == 4]
    if not valid:
        invalid("A four-parameter calibration could not be resolved from the standard readings.")
    fit = min(valid, key=lambda fitted: fitted.cost)
    zero, high, m, log_slope = (float(v) for v in fit.x)
    base, span = y_bar + zero * response_scale, (high - zero) * response_scale
    slope = math.exp(log_slope)
    rsq = float(1 - 2 * fit.cost * response_scale ** 2 / total)
    if rsq < 0.9 or not lo + 1e-8 < m < hi - 1e-8 or not 0.05001 < slope < 31.999:
        invalid("Unusable 4PL fit: require R-squared >= 0.90, a bracketed midpoint and an identifiable slope.")
    return base, span, m, slope, rsq


def analyze(raw):
    standards, samples, blanks, unit, n = _plate(raw)
    blank = fmean(blanks) if blanks else 0.
    xs = sorted(standards)
    ys = [fmean(standards[x]) - blank for x in xs]
    base, span, m, slope, rsq = _fit(xs, ys)
    fit_od = [base + span * _fraction(math.log(x) if x else -math.inf, m, slope) for x in xs]
    rows = []
    for (name, dilution), values in sorted(samples.items()):
        od = fmean(values) - blank
        fraction = (od - base) / span
        est = None
        # Invert only within the observed and fitted calibration ranges.
        bounds = (max(min(ys[0], ys[-1]), min(fit_od[0], fit_od[-1])),
                  min(max(ys[0], ys[-1]), max(fit_od[0], fit_od[-1])))
        tol = max(1e-12, 1e-9 * abs(span))
        if bounds[0] - tol <= od <= bounds[1] + tol:
            if abs(od - fit_od[0]) <= tol:
                est = xs[0]
            elif abs(od - fit_od[-1]) <= tol:
                est = xs[-1]
            elif 0 < fraction < 1:
                est = math.exp(m + (math.log(fraction) - math.log1p(-fraction)) / slope)
        rows.append({"sample": name, "dilution": dilution, "replicates": len(values), "mean_corrected_od450": od,
                     "od450_sd": stdev(values) if len(values) > 1 else None,
                     "status": "interpolated" if est is not None else "outside_calibration_range",
                     "well_concentration": est, "concentration": est * dilution if est is not None else None})
    return {"analysis_version": "elisa_4pl_v1", "model": "4PL", "concentration_unit": unit, "well_count": n,
            "blank_count": len(blanks), "mean_blank_od450": blank, "warnings": [] if blanks else ["NO_BLANK_SUBTRACTED"],
            "fit": {"zero_concentration_asymptote": base, "high_concentration_asymptote": base + span,
                    "ec50": math.exp(m), "hill_slope": slope, "r_squared": rsq,
                    "direction": "increasing" if span > 0 else "decreasing", "weighting": "equal_per_standard_level"},
            "standards": [{"concentration": x, "replicates": len(standards[x]), "mean_corrected_od450": y,
                           "fitted_od450": yhat, "residual": y - yhat}
                          for x, y, yhat in zip(xs, ys, fit_od)], "samples": rows}
