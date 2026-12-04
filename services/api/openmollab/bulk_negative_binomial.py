"""Batch-aware log-link negative-binomial GLMs with stabilized dispersions."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import special

TEST_NAME = "negative_binomial_glm_wald"
DISPERSION_MIN = 1e-4
DISPERSION_MAX = 100.0
PRIOR_DF = 10
GENES_PER_BIN = 25
MAX_TREND_BINS = 20
MAX_ITERATIONS = 80
TOLERANCE = 1e-8
MIN_LOG_MEAN = -36
MAX_LOG_MEAN = 48
LOG_TWO = math.log(2)


@dataclass
class Fits:
    """Gene-indexed estimates. Failed rows have a null status-specific result."""

    coefficients: np.ndarray
    condition_se: np.ndarray
    dispersion: np.ndarray
    dispersion_raw: np.ndarray
    dispersion_trend: np.ndarray
    iterations: np.ndarray
    status: np.ndarray
    trend_bins: int


def _normal(weights: np.ndarray, products: np.ndarray, width: int) -> np.ndarray:
    return (weights @ products).reshape(-1, width, width)


def _solve(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    try:
        with np.errstate(invalid="ignore", over="ignore"):
            return np.linalg.solve(a, b)
    except np.linalg.LinAlgError:
        # A numerical singularity in one gene must not hide other fits.
        out = np.full_like(b, np.nan)
        for i in range(len(a)):
            try:
                out[i] = np.linalg.solve(a[i], b[i])
            except np.linalg.LinAlgError:
                continue
        return out


def _loglike(y: np.ndarray, eta: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    mu = np.exp(eta)
    if not alpha.any():
        return np.sum(y * eta - mu, axis=1)
    alpha = alpha[:, None]
    return np.sum(y * eta - (y + 1.0 / alpha) * np.log1p(alpha * mu), axis=1)


def _irls(y: np.ndarray, x: np.ndarray, products: np.ndarray, offset: np.ndarray,
          alpha: np.ndarray, start: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    beta = start.copy()
    eta = beta @ x.T + offset
    active = np.isfinite(eta).all(axis=1) & (eta.min(axis=1) >= MIN_LOG_MEAN) & (eta.max(axis=1) <= MAX_LOG_MEAN)
    converged = np.zeros(len(y), dtype=bool)
    iterations = np.zeros(len(y), dtype=int)
    for iteration in range(1, MAX_ITERATIONS + 1):
        genes = np.flatnonzero(active)
        if not len(genes):
            break
        iterations[genes] = iteration
        yy, aa, ee = y[genes], alpha[genes], eta[genes]
        mean = np.exp(ee)
        ratio = 1 + aa[:, None] * mean
        weights = mean / ratio
        score = ((yy - mean) / ratio) @ x
        step = _solve(_normal(weights, products, x.shape[1]), score[:, :, None])[:, :, 0]
        measurable = np.isfinite(step).all(axis=1)
        done = measurable & (np.max(np.abs(step), axis=1) <= TOLERANCE)
        converged[genes[done]] = True
        active[genes[done | ~measurable]] = False

        # Fisher scoring can overshoot for high counts and sparse designs.
        # Accept a finite step only when its likelihood does not decrease.
        pending = np.flatnonzero(measurable & ~done)
        if not len(pending):
            continue
        base = _loglike(yy, ee, aa)
        noise = 32 * np.finfo(float).eps * np.maximum(1.0, np.abs(base))
        update = step @ x.T
        for halvings in range(24):
            if not len(pending):
                break
            factor = math.ldexp(1.0, -halvings)
            candidate = ee[pending] + factor * update[pending]
            bounded = np.isfinite(candidate).all(axis=1) & (candidate.min(axis=1) >= MIN_LOG_MEAN)
            bounded &= candidate.max(axis=1) <= MAX_LOG_MEAN
            acceptable = np.zeros(len(pending), dtype=bool)
            inside = pending[bounded]
            if len(inside):
                trial = _loglike(yy[inside], candidate[bounded], aa[inside])
                acceptable[bounded] = trial >= base[inside] - noise[inside]
            applied = pending[acceptable]
            beta[genes[applied]] += factor * step[applied]
            eta[genes[applied]] = candidate[acceptable]
            pending = pending[~acceptable]
        active[genes[pending]] = False
    with np.errstate(invalid="ignore"):
        fitted = np.exp(np.clip(eta, MIN_LOG_MEAN, MAX_LOG_MEAN))
    return beta, fitted, iterations, converged


def _pilot_dispersion(y: np.ndarray, mu: np.ndarray, x: np.ndarray, products: np.ndarray) -> np.ndarray:
    width = x.shape[1]
    information = _normal(mu, products, width)
    correction = _solve(information, _normal(mu**2, products, width))
    # trace(X' diag(mu^2) X (X' diag(mu) X)^-1) = sum(h_i * mu_i).
    denominator = np.sum(mu, axis=1) - np.trace(correction, axis1=1, axis2=2)
    pearson = np.sum((y - mu)**2 / mu, axis=1)
    df = len(x) - width
    alpha = np.full(len(mu), np.nan)
    np.divide(pearson - df, denominator, out=alpha, where=denominator > 0)
    return np.clip(alpha, 0, DISPERSION_MAX)


def _full_rank_support(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Decline unstable boundary fits when positive counts cannot span the design."""
    support = y > 0
    full = support.all(axis=1)
    candidates = np.flatnonzero(~full & (support.sum(axis=1) >= x.shape[1]))
    if len(candidates):
        patterns, reverse = np.unique(support[candidates], axis=0, return_inverse=True)
        ranks = np.array([np.linalg.matrix_rank(x[pattern]) == x.shape[1] for pattern in patterns])
        full[candidates] = ranks[reverse]
    return full


def _trend(mean: np.ndarray, raw: np.ndarray) -> tuple[np.ndarray, int]:
    """Median raw dispersion within abundance strata, interpolated on log scales."""
    number = max(1, min(MAX_TREND_BINS, len(mean) // GENES_PER_BIN))
    log_mean = np.log(np.maximum(mean, 1e-12))
    log_alpha = np.log(np.maximum(raw, DISPERSION_MIN))
    order = np.argsort(log_mean, kind="stable")
    groups = np.array_split(order, number)
    centers = np.array([np.median(log_mean[block]) for block in groups])
    levels = np.array([np.median(log_alpha[block]) for block in groups])
    unique = np.unique(centers)
    combined = np.array([np.median(levels[centers == midpoint]) for midpoint in unique])
    return np.exp(np.interp(log_mean, unique, combined)), len(unique)


def fit_counts(y: np.ndarray, x: np.ndarray, log_offset: np.ndarray, base_mean: np.ndarray,
               eligible: np.ndarray) -> Fits:
    """Fit a condition contrast after the caller validates design and counts."""
    n, p = x.shape
    genes = len(y)
    beta = np.full((genes, p), np.nan)
    se, raw, trend, used = [np.full(genes, np.nan) for _ in range(4)]
    status = np.full(genes, "not_tested", dtype="U36")
    iterations = np.zeros(genes, dtype=int)
    products = (x[:, :, None] * x[:, None, :]).reshape(n, p * p)
    block_size = max(1, min(512, 500_000 // (n + p * p)))
    inverse = np.linalg.pinv(x)
    idx = np.flatnonzero(eligible)
    for left in range(0, len(idx), block_size):
        selected = idx[left:left + block_size]
        support = _full_rank_support(y[selected], x)
        status[selected[~support]] = "insufficient_positive_design"
        selected = selected[support]
        if not len(selected):
            continue
        observations, offset = y[selected], log_offset[selected]
        initial = (np.log(observations + 0.5) - offset) @ inverse.T
        coefficients, mu, _, converged = _irls(observations, x, products, offset, np.zeros(len(selected)), initial)
        status[selected[~converged]] = "poisson_pilot_not_converged"
        selected = selected[converged]
        if not len(selected):
            continue
        beta[selected] = coefficients[converged]
        raw[selected] = _pilot_dispersion(observations[converged], mu[converged], x, products)
        status[selected[~np.isfinite(raw[selected])]] = "dispersion_unavailable"

    idx = np.flatnonzero(np.isfinite(raw))
    bins = 0
    if len(idx):
        theta = np.maximum(raw[idx], DISPERSION_MIN)
        if len(idx) >= 3:
            trend[idx], bins = _trend(base_mean[idx], raw[idx])
            weight = (n - p) / (n - p + PRIOR_DF)
            smoothed = np.exp(weight * np.log(theta) + (1 - weight) * np.log(trend[idx]))
            # Keep high-dispersion genes conservative instead of overshrinking.
            theta = np.where(theta > 4 * trend[idx], theta, smoothed)
        used[idx] = np.clip(theta, DISPERSION_MIN, DISPERSION_MAX)
    contrast = np.zeros((1, p, 1))
    contrast[:, -1, 0] = 1
    for left in range(0, len(idx), block_size):
        selected = idx[left:left + block_size]
        coefficients, mu, steps, converged = _irls(
            y[selected], x, products, log_offset[selected], used[selected], beta[selected])
        beta[selected] = coefficients
        iterations[selected] = steps
        status[selected[~converged]] = "nb_fit_not_converged"
        selected = selected[converged]
        weights = mu[converged] / (1 + used[selected, None] * mu[converged])
        variance = _solve(_normal(weights, products, p), np.broadcast_to(contrast, (len(selected), p, 1)))[:, -1, 0]
        stable = np.isfinite(variance) & (variance > 0)
        se[selected[stable]] = np.sqrt(variance[stable])
        status[selected[stable]] = "tested"
        status[selected[~stable]] = "nb_information_unavailable"
    return Fits(beta, se, used, raw, trend, iterations, status, bins)


def wald_row(coefficient: float, standard_error: float) -> dict:
    effect = coefficient / LOG_TWO
    se = standard_error / LOG_TWO
    z = coefficient / standard_error
    margin = float(special.ndtri(0.975)) * se
    return {"log2_fold_change": effect, "standard_error": se, "statistic": z,
            "p_value": float(2 * special.ndtr(-abs(z))), "effect_ci95_lower": effect - margin,
            "effect_ci95_upper": effect + margin}
