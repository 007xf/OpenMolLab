"""Summarize measured wells from one qPCR run, multi-reference geometric mean normalization, and biological-group statistics."""

import itertools
import math
import re
from collections import defaultdict
from statistics import fmean, stdev
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import (
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .bio import StrictModel

router = APIRouter(tags=["Measured-data quality"])
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]
Cq = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False, strict=True)]
Temperature = Annotated[float, Field(ge=0, le=120, allow_inf_nan=False, strict=True)]
Efficiency = Annotated[float, Field(gt=0, le=200, allow_inf_nan=False, strict=True)]
Kind = Literal["sample", "ntc", "no_rt", "negative"]
_PLATE_WELL_RE = re.compile(r"^([A-Pa-p])0?([1-9]|1[0-9]|2[0-4])$")


def canonical_well_id(well_id: str) -> str:
    """Normalize standard 96/384-well coordinates (e.g. 'A01'/'a01' -> 'A1') to prevent silent physical-well collisions."""
    cleaned = well_id.strip()
    match = _PLATE_WELL_RE.fullmatch(cleaned)
    if match:
        return f"{match.group(1).upper()}{int(match.group(2))}"
    return cleaned


class MeasuredWell(StrictModel):
    well_id: Label
    sample_id: Label
    assay: Label
    kind: Kind = Field(
        default="sample",
        description=(
            "Use sample for unknown or untreated biological samples, ntc for a no-template control, "
            "no_rt for a matched no-RT control with the original sample_id, and negative (also NT) "
            "for another declared run-wide negative control. Control Cq is evaluated per assay."
        ),
    )
    cq: Cq | None = Field(
        description="Instrument Cq, or explicit null for an undetermined call."
    )
    melt_peaks_c: list[Temperature] | None = Field(
        default=None,
        max_length=32,
        description="Reported peak temperatures; [] means no peak observed.",
    )

    @field_validator("kind", mode="before")
    @classmethod
    def normalize_kind(cls, value):
        if isinstance(value, str):
            kind = value.strip().lower().replace("-", "_")
            return "negative" if kind == "nt" else kind
        return value


class MeltRange(StrictModel):
    min_c: Temperature
    max_c: Temperature

    @model_validator(mode="after")
    def ordered(self):
        if self.min_c > self.max_c:
            raise ValueError("Expected melt range is reversed")
        return self


class QcOptions(StrictModel):
    min_detected_replicates: int = Field(default=2, ge=1, le=100)
    max_technical_sd_cq: float | None = Field(default=None, ge=0, le=100)
    require_all_detected: bool = True
    require_ntc: bool = False
    require_no_rt: bool = False
    require_single_melt_peak: bool = False
    expected_melt_c: dict[Label, MeltRange] = Field(
        default_factory=dict, max_length=256
    )


class ExperimentSettings(StrictModel):
    reference_assay: Label | None = Field(
        default=None,
        description="Primary reference assay name; optional when reference_assays is provided.",
    )
    reference_assays: list[Label] | None = Field(
        default=None,
        min_length=1,
        max_length=16,
        description="Optional multi-reference assay list normalized by geometric mean (Vandesompele 2002 / qBase+).",
    )
    calibrator_sample_id: Label
    biological_groups: dict[Label, Label] | None = Field(
        default=None,
        max_length=512,
        description="Optional mapping of independent biological sample_id -> biological condition/group name.",
    )
    control_biological_group: Label | None = Field(
        default=None,
        description="Reference biological group for between-group t-test / Mann-Whitney U (defaults to calibrator's group).",
    )
    reference_stability_confirmed: bool = Field(
        default=False,
        description="User confirms independent evidence of stable expression for this experiment.",
    )
    assume_equal_doubling: bool = Field(
        default=False,
        description="User confirms a common amplification factor of 2 is justified for these assays.",
    )
    efficiency_percent: dict[Label, Efficiency] = Field(
        default_factory=dict,
        max_length=256,
        description="Measured amplification efficiency by assay; 100 means a factor of 2.",
    )
    qc: QcOptions = Field(default_factory=QcOptions)
    plate_format: Literal["96", "384", "unknown"] | None = Field(
        default=None,
        description="Optional declared plate geometry ('96', '384', or 'unknown') preserved from instrument metadata.",
    )

    @model_validator(mode="after")
    def validate_multi_ref(self):
        if self.reference_assays is not None and len(set(self.reference_assays)) != len(self.reference_assays):
            raise ValueError("reference_assays cannot contain duplicate assay names")
        if self.reference_assay is None:
            if not self.reference_assays:
                raise ValueError("Provide reference_assay or reference_assays")
            self.reference_assay = self.reference_assays[0]
        return self


class QpcrExperiment(ExperimentSettings):
    wells: list[MeasuredWell] = Field(min_length=1, max_length=3072)

    @model_validator(mode="after")
    def coherent_plate(self):
        identities = set()
        locations: dict[str, tuple[str, str]] = {}
        assays = set()
        for well in self.wells:
            canon_well = canonical_well_id(well.well_id)
            key = (canon_well, well.assay)
            if key in identities:
                raise ValueError("A well/assay observation can only be supplied once")
            identities.add(key)
            location = (well.sample_id, well.kind)
            if locations.setdefault(canon_well, location) != location:
                raise ValueError(
                    "Multiplex observations in one well must have the same sample and role"
                )
            assays.add(well.assay)
        if (set(self.efficiency_percent) | set(self.qc.expected_melt_c)) - assays:
            raise ValueError("An assay parameter names an assay absent from this run")
        if self.assume_equal_doubling and self.efficiency_percent:
            raise ValueError(
                "Choose a declared doubling model or measured efficiencies"
            )
        return self


class WellMeltResult(StrictModel):
    well_id: str
    peaks_c: list[float] | None
    flags: list[str]


class TechnicalGroup(StrictModel):
    sample_id: str
    assay: str
    well_ids: list[str]
    total_wells: int
    detected_wells: int
    cq_by_well: dict[str, float | None]
    undetermined_well_ids: list[str]
    mean_cq: float | None
    sd_cq: float | None
    se_cq: float | None
    melt: list[WellMeltResult]
    blocking_flags: list[str]
    warnings: list[str]


class ControlSummary(StrictModel):
    kind: Literal["ntc", "negative", "no_rt"]
    assay: str
    sample_id: str | None
    total_wells: int
    detected_wells: int
    observations: list[MeasuredWell]
    assessment: Literal["signal_observed", "all_calls_undetermined"]
    flags: list[str]


class RelativeComparison(StrictModel):
    sample_id: str
    target_assay: str
    calibrator_sample_id: str
    reference_assays_used: list[str] = Field(default_factory=list)
    reference_normalization: Literal["single_reference", "geometric_mean_multi_reference"] = "single_reference"
    delta_cq: float | None
    calibrator_delta_cq: float | None
    delta_delta_cq: float | None
    delta_cq_technical_se: float | None
    delta_delta_cq_technical_se: float | None
    method: Literal["declared_equal_doubling", "measured_assay_efficiencies"] | None
    fold_change: float | None
    log2_fold_change: float | None
    log2_fold_technical_se: float | None
    blocking_reasons: list[str]
    warnings: list[str]


class BiologicalGroupSummary(StrictModel):
    group_name: str
    target_assay: str
    n_biological_replicates: int
    total_technical_wells: int
    sample_ids: list[str]
    mean_delta_cq: float | None
    sd_delta_cq: float | None
    se_delta_cq: float | None
    ci95_delta_cq: list[float] | None
    mean_log2_fold_change: float | None
    ci95_log2_fold_change: list[float] | None
    geometric_mean_fold_change: float | None


class BiologicalContrastTest(StrictModel):
    target_assay: str
    control_group: str
    treatment_group: str
    n_control_biological: int
    n_treatment_biological: int
    metric: Literal["delta_cq", "log2_fold_change"]
    mean_difference: float | None
    ci95_difference: list[float] | None
    estimated_log2_fold_change: float | None
    estimated_fold_change: float | None
    ci95_fold_change: list[float] | None
    welch_t_statistic: float | None
    welch_df: float | None
    welch_p_value: float | None
    mann_whitney_u: float | None
    mann_whitney_p_value: float | None
    mann_whitney_method: Literal["exact", "normal_approx"] | None
    warnings: list[str]


class BiologicalStatistics(StrictModel):
    replicate_level: Literal["independent_biological_samples"] = "independent_biological_samples"
    control_group: str | None
    group_summaries: list[BiologicalGroupSummary]
    contrasts: list[BiologicalContrastTest]


class PlateWellHeatmapCell(StrictModel):
    well_id: str
    row: int
    col: int
    sample_id: str
    assay: str
    kind: Kind
    cq: float | None
    melt_peaks_c: list[float] | None
    qc_status: Literal["ok", "warning", "flagged", "undetermined", "control"]
    flags: list[str]


class PlateLayoutSummary(StrictModel):
    plate_format: Literal["96", "384", "unknown"]
    rows: int
    cols: int
    mapped_well_count: int
    unmapped_well_ids: list[str]
    wells: list[PlateWellHeatmapCell]


class ExperimentResult(StrictModel):
    analysis_version: str
    validation: Literal["not_assessed"]
    parameters: ExperimentSettings
    reference_assays_used: list[str] = Field(default_factory=list)
    groups: list[TechnicalGroup]
    controls: list[ControlSummary]
    comparisons: list[RelativeComparison]
    biological_statistics: BiologicalStatistics | None = None
    plate_layout: PlateLayoutSummary | None = None
    flags: list[str]
    limitations: list[str]
    sources: list[str]


def plate_qc_anomalies(result: dict) -> list[str]:
    """Summarize blocking plate flags consistently for qPCR workflow entry points."""
    anomalies = set(result.get("flags", ()))
    for group in result.get("groups", ()):
        anomalies.update(
            f"GROUP_{group['sample_id']}_{group['assay']}:{flag}" for flag in group["blocking_flags"]
        )
    for control in result.get("controls", ()):
        if control["assessment"] == "signal_observed":
            anomalies.add(f"CONTROL_{control['kind'].upper()}_{control['assay']}:SIGNAL_OBSERVED")
    return sorted(anomalies)


def _group_stats(wells: list[MeasuredWell], qc: QcOptions) -> dict:
    values = [w.cq for w in wells if w.cq is not None]
    n = len(values)
    sd = stdev(values) if n >= 2 else None
    flags: list[str] = []
    warnings: list[str] = []
    if n < qc.min_detected_replicates:
        flags.append("INSUFFICIENT_DETECTED_REPLICATES")
    if n != len(wells):
        (flags if qc.require_all_detected else warnings).append("UNDETERMINED_WELLS")
    if qc.max_technical_sd_cq is not None:
        if sd is None:
            flags.append("REPLICATE_SD_UNAVAILABLE")
        elif sd > qc.max_technical_sd_cq:
            flags.append("REPLICATE_SD_ABOVE_LIMIT")
    expected = qc.expected_melt_c.get(wells[0].assay)
    melt = []
    for w in wells:
        reasons = []
        if w.melt_peaks_c is None:
            reasons.append("MELT_NOT_RECORDED")
        elif len(w.melt_peaks_c) != 1:
            reasons.append("MELT_PEAK_COUNT_NOT_ONE")
        elif expected and not expected.min_c <= w.melt_peaks_c[0] <= expected.max_c:
            reasons.append("MELT_PEAK_OUTSIDE_DECLARED_RANGE")
        destination = flags if expected or qc.require_single_melt_peak else warnings
        destination.extend(reasons)
        melt.append({"well_id": w.well_id, "peaks_c": w.melt_peaks_c, "flags": reasons})
    return {
        "assay": wells[0].assay,
        "sample_id": wells[0].sample_id,
        "well_ids": [w.well_id for w in wells],
        "total_wells": len(wells),
        "detected_wells": n,
        "cq_by_well": {w.well_id: w.cq for w in wells},
        "undetermined_well_ids": [w.well_id for w in wells if w.cq is None],
        "mean_cq": fmean(values) if n else None,
        "sd_cq": sd,
        "se_cq": sd / math.sqrt(n) if sd is not None else None,
        "melt": melt,
        "blocking_flags": sorted(set(flags)),
        "warnings": sorted(set(warnings)),
    }


def _control_gate(sample_id: str, assay: str, controls: dict, qc: QcOptions):
    blocking: list[str] = []
    warnings: list[str] = []
    for kind, owner, required in (
        ("ntc", None, qc.require_ntc),
        ("negative", None, False),
        ("no_rt", sample_id, qc.require_no_rt),
    ):
        counts = controls.get((kind, owner, assay))
        if counts and counts["detected_wells"]:
            blocking.append(f"{kind.upper()}_DETECTED")
        elif not counts:
            (blocking if required else warnings).append(f"{kind.upper()}_NOT_RECORDED")
    return blocking, warnings


def _sample_se(target, reference, target_weight=1.0, reference_weight=1.0):
    """Propagate technical uncertainty for independent wells or a fully paired multiplex layout."""
    t = {k: cq for k, cq in target["cq_by_well"].items() if cq is not None}
    r = {k: cq for k, cq in reference["cq_by_well"].items() if cq is not None}
    if t.keys() == r.keys() and len(t) >= 2:
        differences = [
            target_weight * cq - reference_weight * r[k] for k, cq in t.items()
        ]
        return stdev(differences) / math.sqrt(len(differences))
    if t.keys() & r.keys() or target["se_cq"] is None or reference["se_cq"] is None:
        return None
    return math.hypot(
        target_weight * target["se_cq"], reference_weight * reference["se_cq"]
    )


def _contrast_se(sample_se, calibrator_se, same):
    if same:
        return 0.0
    if sample_se is None or calibrator_se is None:
        return None
    return math.hypot(sample_se, calibrator_se)


def _betacf(a: float, b: float, x: float) -> float:
    """Lentz continued fraction for regularized incomplete beta I_x(a, b)."""
    fpmin = 1e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _student_t_two_sided_p(t_stat: float, df: float) -> float:
    if df <= 0.0:
        return 1.0
    x = df / (df + t_stat * t_stat)
    return max(0.0, min(1.0, _regularized_incomplete_beta(0.5 * df, 0.5, x)))


def _student_t_crit_95(df: float) -> float:
    """Two-sided 95% Student-t critical value (alpha=0.05) solved via bisection on exact survival function."""
    if df <= 0.0:
        return 1.959964
    lo, hi = 1.95, 20.0
    while _student_t_two_sided_p(hi, df) > 0.05 and hi < 1000.0:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if _student_t_two_sided_p(mid, df) > 0.05:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _welch_t_test(xs: list[float], ys: list[float]) -> tuple[float, float, float, list[float]]:
    """Return (t_stat, df, two_sided_p, ci95_diff) for mean(ys) - mean(xs)."""
    n1, n2 = len(xs), len(ys)
    m1, m2 = fmean(xs), fmean(ys)
    v1 = (stdev(xs) ** 2) / n1
    v2 = (stdev(ys) ** 2) / n2
    diff = m2 - m1
    se = math.sqrt(v1 + v2)
    if se <= 1e-15:
        p_val = 1.0 if abs(diff) <= 1e-15 else 0.0
        return (0.0 if abs(diff) <= 1e-15 else math.copysign(1e6, diff)), float(n1 + n2 - 2), p_val, [round(diff, 4), round(diff, 4)]
    t_stat = diff / se
    denom = (v1 * v1) / (n1 - 1) + (v2 * v2) / (n2 - 1)
    df = ((v1 + v2) ** 2) / denom if denom > 0 else float(n1 + n2 - 2)
    p_val = _student_t_two_sided_p(t_stat, df)
    t_crit = _student_t_crit_95(df)
    ci = [round(diff - t_crit * se, 4), round(diff + t_crit * se, 4)]
    return round(t_stat, 4), round(df, 3), round(p_val, 6), ci


def _mann_whitney_u_test(xs: list[float], ys: list[float]) -> tuple[float, float, Literal["exact", "normal_approx"]]:
    """Two-sided Mann-Whitney U test (exact permutation for small samples, tie-corrected normal approx otherwise)."""
    n1, n2 = len(xs), len(ys)
    combined = [(val, 0) for val in xs] + [(val, 1) for val in ys]
    combined.sort(key=lambda item: item[0])
    n = n1 + n2
    ranks = [0.0] * n
    tie_sizes: list[int] = []
    i = 0
    while i < n:
        j = i + 1
        while j < n and combined[j][0] == combined[i][0]:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        for k in range(i, j):
            ranks[k] = avg_rank
        if j - i > 1:
            tie_sizes.append(j - i)
        i = j

    r1 = sum(ranks[k] for k in range(n) if combined[k][1] == 0)
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    u_min = min(u1, u2)

    if n <= 18 and math.comb(n, n1) <= 50_000:
        # Exact two-sided permutation test over all C(n, n1) labelings (handles ties accurately).
        obs_dev = abs(u1 - 0.5 * n1 * n2) - 1e-12
        total = 0
        extreme = 0
        for idxs in itertools.combinations(range(n), n1):
            total += 1
            r_perm = sum(ranks[idx] for idx in idxs)
            u_perm = r_perm - n1 * (n1 + 1) / 2.0
            if abs(u_perm - 0.5 * n1 * n2) >= obs_dev:
                extreme += 1
        return round(u_min, 3), round(min(1.0, extreme / total), 6), "exact"

    mu = 0.5 * n1 * n2
    tie_term = sum(t * t * t - t for t in tie_sizes)
    var = (n1 * n2 / 12.0) * ((n + 1) - tie_term / (n * (n - 1))) if n > 1 else 0.0
    if var <= 1e-15:
        return round(u_min, 3), 1.0, "normal_approx"
    z = (abs(u1 - mu) - 0.5) / math.sqrt(var)
    p_val = math.erfc(max(0.0, z) / math.sqrt(2.0))
    return round(u_min, 3), round(min(1.0, max(0.0, p_val)), 6), "normal_approx"


def _effective_reference_assays(experiment: ExperimentSettings) -> list[str]:
    if experiment.reference_assays:
        return list(experiment.reference_assays)
    assert experiment.reference_assay is not None
    return [experiment.reference_assay]


def _sample_multi_ref_se(target, ref_entries: list[dict], target_weight: float = 1.0, ref_weights: list[float] | None = None):
    if len(ref_entries) == 1:
        w_r = ref_weights[0] if ref_weights else 1.0
        return _sample_se(target, ref_entries[0], target_weight, w_r)
    if target["se_cq"] is None or any(r["se_cq"] is None for r in ref_entries):
        return None
    k = len(ref_entries)
    weights = ref_weights or [1.0] * k
    var_ref = sum(((w / k) * r["se_cq"]) ** 2 for r, w in zip(ref_entries, weights))
    return math.sqrt((target_weight * target["se_cq"]) ** 2 + var_ref)


def _comparison(sample_id, assay, groups, experiment):
    ref_ids = _effective_reference_assays(experiment)
    multi_ref = len(ref_ids) > 1
    cal_id = experiment.calibrator_sample_id
    target = groups.get((sample_id, assay))
    cal_target = groups.get((cal_id, assay))
    sample_refs = [groups.get((sample_id, r)) for r in ref_ids]
    cal_refs = [groups.get((cal_id, r)) for r in ref_ids]

    reasons: list[str] = []
    warnings: list[str] = []
    labeled_entries = [("sample_target", target), ("calibrator_target", cal_target)]
    for idx, r_id in enumerate(ref_ids):
        suffix = f"_{r_id}" if multi_ref else ""
        labeled_entries.append((f"sample_reference{suffix}", sample_refs[idx]))
        labeled_entries.append((f"calibrator_reference{suffix}", cal_refs[idx]))

    for name, g in labeled_entries:
        if g is None:
            reasons.append(name + ":GROUP_MISSING")
        else:
            reasons.extend(name + ":" + code for code in g["blocking_flags"])
            warnings.extend(name + ":" + code for code in g["warnings"])

    def ref_geom_mean_cq(refs: list[dict | None]) -> float | None:
        if any(r is None or r["blocking_flags"] or r["mean_cq"] is None for r in refs):
            return None
        return fmean([r["mean_cq"] for r in refs if r is not None])

    s_ref_cq = ref_geom_mean_cq(sample_refs)
    c_ref_cq = ref_geom_mean_cq(cal_refs)
    delta = (target["mean_cq"] - s_ref_cq) if (target and not target["blocking_flags"] and target["mean_cq"] is not None and s_ref_cq is not None) else None
    baseline = (cal_target["mean_cq"] - c_ref_cq) if (cal_target and not cal_target["blocking_flags"] and cal_target["mean_cq"] is not None and c_ref_cq is not None) else None
    dd = delta - baseline if delta is not None and baseline is not None else None
    same = sample_id == cal_id
    se_delta = _sample_multi_ref_se(target, sample_refs) if delta is not None else None
    se_dd = None
    if dd is not None:
        se_dd = _contrast_se(se_delta, _sample_multi_ref_se(cal_target, cal_refs), same)
    if not experiment.reference_stability_confirmed:
        reasons.append("REFERENCE_STABILITY_UNCONFIRMED")
    factors = experiment.efficiency_percent
    if experiment.assume_equal_doubling:
        method = "declared_equal_doubling"
        log_target = 1.0
        log_refs = [1.0] * len(ref_ids)
    elif assay in factors and all(r_id in factors for r_id in ref_ids):
        method = "measured_assay_efficiencies"
        log_target = math.log1p(factors[assay] / 100.0) / math.log(2.0)
        log_refs = [math.log1p(factors[r_id] / 100.0) / math.log(2.0) for r_id in ref_ids]
    else:
        method = None
        reasons.append("AMPLIFICATION_EFFICIENCY_UNCONFIRMED")

    log2_fold = fold = se_fold = None
    if not reasons:
        # Multi-reference geometric mean normalization (Vandesompele 2002 / qBase+ Pfaffl extension).
        # Reduces identically to 2^(-ddCq) for equal doubling and to single-ref Pfaffl when len(ref_ids) == 1.
        log2_fold = (cal_target["mean_cq"] - target["mean_cq"]) * log_target
        ref_shift = fmean([
            (c_ref["mean_cq"] - s_ref["mean_cq"]) * log_r
            for c_ref, s_ref, log_r in zip(cal_refs, sample_refs, log_refs)
        ])
        log2_fold -= ref_shift
        fold = 2**log2_fold
        se_fold = _contrast_se(
            _sample_multi_ref_se(target, sample_refs, log_target, log_refs),
            _sample_multi_ref_se(cal_target, cal_refs, log_target, log_refs),
            same,
        )
    return {
        "sample_id": sample_id,
        "target_assay": assay,
        "calibrator_sample_id": cal_id,
        "reference_assays_used": ref_ids,
        "reference_normalization": "geometric_mean_multi_reference" if multi_ref else "single_reference",
        "delta_cq": delta,
        "calibrator_delta_cq": baseline,
        "delta_delta_cq": dd,
        "delta_cq_technical_se": se_delta,
        "delta_delta_cq_technical_se": se_dd,
        "method": method,
        "fold_change": fold,
        "log2_fold_change": log2_fold,
        "log2_fold_technical_se": se_fold,
        "blocking_reasons": reasons,
        "warnings": warnings,
    }


def _compute_biological_statistics(body: QpcrExperiment, groups: dict, comparisons: list[dict]) -> dict | None:
    if not body.biological_groups:
        return None
    mapping = body.biological_groups
    ctrl_group = body.control_biological_group or mapping.get(body.calibrator_sample_id)

    # Index sample-level comparisons by (target_assay, group_name)
    by_assay_group: dict[tuple[str, str], list[dict]] = defaultdict(list)
    assays: set[str] = set()
    for comp in comparisons:
        sid = comp["sample_id"]
        if sid not in mapping:
            continue
        g_name = mapping[sid]
        assay = comp["target_assay"]
        assays.add(assay)
        if comp["delta_cq"] is not None:
            by_assay_group[(assay, g_name)].append(comp)

    summaries: list[dict] = []
    contrasts: list[dict] = []

    for assay in sorted(assays):
        group_names = sorted({g for (a, g) in by_assay_group if a == assay})
        for g_name in group_names:
            entries = by_assay_group[(assay, g_name)]
            sids = [e["sample_id"] for e in entries]
            dcqs = [float(e["delta_cq"]) for e in entries if e["delta_cq"] is not None]
            l2fcs = [float(e["log2_fold_change"]) for e in entries if e["log2_fold_change"] is not None]
            n_bio = len(dcqs)
            tech_wells = sum(groups[(sid, assay)]["total_wells"] for sid in sids if (sid, assay) in groups)
            mean_d = round(fmean(dcqs), 4) if n_bio else None
            sd_d = round(stdev(dcqs), 4) if n_bio >= 2 else None
            se_d = round(sd_d / math.sqrt(n_bio), 4) if sd_d is not None else None
            ci_d = None
            if mean_d is not None and se_d is not None and n_bio >= 2:
                tc = _student_t_crit_95(float(n_bio - 1))
                ci_d = [round(mean_d - tc * se_d, 4), round(mean_d + tc * se_d, 4)]

            mean_l2 = round(fmean(l2fcs), 4) if l2fcs else None
            ci_l2 = None
            if mean_l2 is not None and len(l2fcs) >= 2:
                se_l2 = stdev(l2fcs) / math.sqrt(len(l2fcs))
                tc2 = _student_t_crit_95(float(len(l2fcs) - 1))
                ci_l2 = [round(mean_l2 - tc2 * se_l2, 4), round(mean_l2 + tc2 * se_l2, 4)]
            gm_fc = round(2.0 ** mean_l2, 4) if mean_l2 is not None else None
            summaries.append({
                "group_name": g_name,
                "target_assay": assay,
                "n_biological_replicates": n_bio,
                "total_technical_wells": tech_wells,
                "sample_ids": sids,
                "mean_delta_cq": mean_d,
                "sd_delta_cq": sd_d,
                "se_delta_cq": se_d,
                "ci95_delta_cq": ci_d,
                "mean_log2_fold_change": mean_l2,
                "ci95_log2_fold_change": ci_l2,
                "geometric_mean_fold_change": gm_fc,
            })

        if ctrl_group and (assay, ctrl_group) in by_assay_group:
            ctrl_entries = by_assay_group[(assay, ctrl_group)]
            for trt_group in group_names:
                if trt_group == ctrl_group:
                    continue
                trt_entries = by_assay_group[(assay, trt_group)]
                use_l2 = (
                    all(e["log2_fold_change"] is not None for e in ctrl_entries)
                    and all(e["log2_fold_change"] is not None for e in trt_entries)
                )
                if use_l2:
                    xs = [float(e["log2_fold_change"]) for e in ctrl_entries]
                    ys = [float(e["log2_fold_change"]) for e in trt_entries]
                    metric: Literal["delta_cq", "log2_fold_change"] = "log2_fold_change"
                else:
                    xs = [float(e["delta_cq"]) for e in ctrl_entries]
                    ys = [float(e["delta_cq"]) for e in trt_entries]
                    metric = "delta_cq"
                c_warns: list[str] = []
                if len(xs) < 2 or len(ys) < 2:
                    c_warns.append("INSUFFICIENT_BIOLOGICAL_REPLICATES_FOR_HYPOTHESIS_TEST")
                    contrasts.append({
                        "target_assay": assay,
                        "control_group": ctrl_group,
                        "treatment_group": trt_group,
                        "n_control_biological": len(xs),
                        "n_treatment_biological": len(ys),
                        "metric": metric,
                        "mean_difference": round(fmean(ys) - fmean(xs), 4) if (xs and ys) else None,
                        "ci95_difference": None,
                        "estimated_log2_fold_change": None,
                        "estimated_fold_change": None,
                        "ci95_fold_change": None,
                        "welch_t_statistic": None,
                        "welch_df": None,
                        "welch_p_value": None,
                        "mann_whitney_u": None,
                        "mann_whitney_p_value": None,
                        "mann_whitney_method": None,
                        "warnings": c_warns,
                    })
                    continue
                if len(xs) < 3 or len(ys) < 3:
                    c_warns.append("LOW_BIOLOGICAL_REPLICATE_COUNT_N_LT_3")
                t_stat, df, t_p, ci_diff = _welch_t_test(xs, ys)
                u_stat, u_p, u_method = _mann_whitney_u_test(xs, ys)
                diff_val = round(fmean(ys) - fmean(xs), 4)
                if metric == "log2_fold_change":
                    est_l2 = diff_val
                    ci_l2_fc = ci_diff
                else:
                    # Under equal doubling, log2(FC) = -(dCq_trt - dCq_ctrl)
                    est_l2 = round(-diff_val, 4)
                    ci_l2_fc = [round(-ci_diff[1], 4), round(-ci_diff[0], 4)]
                est_fc = round(2.0 ** est_l2, 4) if abs(est_l2) <= 50 else None
                ci_fc = (
                    [round(2.0 ** ci_l2_fc[0], 4), round(2.0 ** ci_l2_fc[1], 4)]
                    if (abs(ci_l2_fc[0]) <= 50 and abs(ci_l2_fc[1]) <= 50)
                    else None
                )
                contrasts.append({
                    "target_assay": assay,
                    "control_group": ctrl_group,
                    "treatment_group": trt_group,
                    "n_control_biological": len(xs),
                    "n_treatment_biological": len(ys),
                    "metric": metric,
                    "mean_difference": diff_val,
                    "ci95_difference": ci_diff,
                    "estimated_log2_fold_change": est_l2,
                    "estimated_fold_change": est_fc,
                    "ci95_fold_change": ci_fc,
                    "welch_t_statistic": t_stat,
                    "welch_df": df,
                    "welch_p_value": t_p,
                    "mann_whitney_u": u_stat,
                    "mann_whitney_p_value": u_p,
                    "mann_whitney_method": u_method,
                    "warnings": c_warns,
                })

    return {
        "replicate_level": "independent_biological_samples",
        "control_group": ctrl_group,
        "group_summaries": summaries,
        "contrasts": contrasts,
    }


def _build_plate_layout(
    wells: list[MeasuredWell],
    groups: dict,
    *,
    declared_plate_format: Literal["96", "384", "unknown"] | None = None,
) -> dict:
    cells: list[dict] = []
    unmapped: list[str] = []
    max_row = 0
    max_col = 0
    for w in wells:
        m = _PLATE_WELL_RE.fullmatch(w.well_id.strip())
        if not m:
            unmapped.append(w.well_id)
            continue
        row_idx = ord(m.group(1).upper()) - ord("A")
        col_idx = int(m.group(2)) - 1
        max_row = max(max_row, row_idx)
        max_col = max(max_col, col_idx)
        grp = groups.get((w.sample_id, w.assay)) if w.kind == "sample" else None
        cell_flags: list[str] = []
        if grp:
            for mf in grp["melt"]:
                if mf["well_id"] == w.well_id:
                    cell_flags.extend(mf["flags"])
            cell_flags.extend(grp["blocking_flags"])
        if w.kind != "sample":
            status: Literal["ok", "warning", "flagged", "undetermined", "control"] = (
                "flagged" if w.cq is not None else "control"
            )
            if w.cq is not None:
                cell_flags.append(f"{w.kind.upper()}_SIGNAL_DETECTED")
        elif w.cq is None:
            status = "undetermined"
            cell_flags.append("UNDETERMINED")
        elif grp and grp["blocking_flags"]:
            status = "flagged"
        elif cell_flags or (grp and grp["warnings"]):
            status = "warning"
        else:
            status = "ok"
        cells.append({
            "well_id": f"{chr(ord('A') + row_idx)}{col_idx + 1}",
            "row": row_idx,
            "col": col_idx,
            "sample_id": w.sample_id,
            "assay": w.assay,
            "kind": w.kind,
            "cq": w.cq,
            "melt_peaks_c": w.melt_peaks_c,
            "qc_status": status,
            "flags": sorted(set(cell_flags)),
        })
    is_384 = (declared_plate_format == "384") or max_row >= 8 or max_col >= 12
    if is_384:
        pfmt: Literal["96", "384", "unknown"] = "384"
        rows, cols = 16, 24
    elif declared_plate_format == "unknown" or (not cells and unmapped):
        pfmt = "unknown"
        rows, cols = 0, 0
    else:
        pfmt = "96"
        rows, cols = 8, 12
    return {
        "plate_format": pfmt,
        "rows": rows,
        "cols": cols,
        "mapped_well_count": len(cells),
        "unmapped_well_ids": unmapped,
        "wells": cells,
    }


@router.post("/quality/qpcr/experiment", response_model=ExperimentResult)
def analyze_experiment(body: QpcrExperiment):
    """Summarize instrument calls from a single run with optional multi-reference normalization and biological-group tests."""
    biological: dict[tuple[str, str], list[MeasuredWell]] = defaultdict(list)
    controls: dict[tuple[str, str | None, str], dict] = {}
    for well in body.wells:
        if well.kind == "sample":
            biological[(well.sample_id, well.assay)].append(well)
        else:
            # NTC and negative-control flags are run/assay-wide. No-RT is matched to the RNA sample.
            owner = well.sample_id if well.kind == "no_rt" else None
            key = (well.kind, owner, well.assay)
            if key not in controls:
                controls[key] = {
                    "kind": well.kind,
                    "assay": well.assay,
                    "sample_id": owner,
                    "total_wells": 0,
                    "detected_wells": 0,
                    "observations": [],
                }
            result = controls[key]
            result["total_wells"] += 1
            result["detected_wells"] += int(well.cq is not None)
            result["observations"].append(well.model_dump())
    for (kind, sample_id, assay), control in controls.items():
        control["assessment"] = (
            "signal_observed" if control["detected_wells"] else "all_calls_undetermined"
        )
        control["flags"] = []
        if kind == "no_rt" and (sample_id, assay) not in biological:
            control["flags"].append("MATCHING_SAMPLE_ASSAY_NOT_RECORDED")

    groups = {}
    for bio_key, wells in sorted(biological.items()):
        result = _group_stats(wells, body.qc)
        flags, warnings = _control_gate(bio_key[0], bio_key[1], controls, body.qc)
        result["blocking_flags"].extend(flags)
        result["warnings"].extend(warnings)
        groups[bio_key] = result
    ref_ids = _effective_reference_assays(body)
    ref_set = set(ref_ids)
    comparisons = [
        _comparison(sample, assay, groups, body)
        for sample, assay in groups
        if assay not in ref_set
    ]
    run_flags = []
    if not comparisons:
        run_flags.append("NO_SAMPLE_TARGET_MEASUREMENTS")
    if not any(sample == body.calibrator_sample_id for sample, _ in groups):
        run_flags.append("CALIBRATOR_SAMPLE_MISSING")
    if not all(any(assay == r_id for _, assay in groups) for r_id in ref_ids):
        run_flags.append("REFERENCE_ASSAY_MISSING")

    bio_stats = _compute_biological_statistics(body, groups, comparisons)
    plate_layout = _build_plate_layout(body.wells, groups, declared_plate_format=body.plate_format)
    limitations = [
        "ONE_RUN_ONE_CALIBRATOR_MULTI_REFERENCE_GEOMETRIC_MEAN" if len(ref_ids) > 1 else "ONE_RUN_ONE_CALIBRATOR_ONE_REFERENCE",
        "UNDETERMINED_CALLS_NEVER_IMPUTED",
        "NO_OUTLIER_REMOVAL",
        "DELTA_CQ_CONTRASTS_ARE_DESCRIPTIVE",
        "TECHNICAL_SE_USES_PAIRED_MULTIPLEX_OR_INDEPENDENT_WELLS_AND_FIXED_EFFICIENCIES",
        "TECHNICAL_SE_UNAVAILABLE_FOR_PARTIAL_PAIRING_OR_SINGLETONS",
        "BIOLOGICAL_TESTS_REQUIRE_INDEPENDENT_SAMPLE_IDS_NOT_TECHNICAL_WELLS" if bio_stats else "NO_BIOLOGICAL_INFERENCE_OR_ASSAY_VALIDATION",
        "MELT_USES_INSTRUMENT_REPORTED_PEAKS",
    ]
    return {
        "analysis_version": "qpcr-observed-wells-v1",
        "validation": "not_assessed",
        "parameters": body.model_dump(exclude={"wells"}),
        "reference_assays_used": ref_ids,
        "groups": list(groups.values()),
        "controls": list(controls.values()),
        "comparisons": comparisons,
        "biological_statistics": bio_stats,
        "plate_layout": plate_layout,
        "flags": run_flags,
        "limitations": limitations,
        "sources": [
            "https://doi.org/10.1006/meth.2001.1262",
            "https://doi.org/10.1093/nar/29.9.e45",
            "https://doi.org/10.1186/gb-2002-3-7-research0034",
            "https://doi.org/10.1093/clinchem/hvaf043",
        ],
    }
