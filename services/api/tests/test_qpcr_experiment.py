import math

import pytest
from pydantic import ValidationError

from openmollab.qpcr_experiment import QpcrExperiment, analyze_experiment
from test_backend import BASE, client, ok

pytestmark = pytest.mark.contract

def plate():
    wells = []
    for sample, assay, cqs in [
        ("baseline", "target", [25, 27]),
        ("baseline", "ref", [20, 22]),
        ("treated", "target", [22, 24]),
        ("treated", "ref", [19, 21]),
    ]:
        for idx, cq in enumerate(cqs):
            wells.append(
                {
                    "well_id": f"{sample}-{assay}-{idx}",
                    "sample_id": sample,
                    "assay": assay,
                    "cq": cq,
                    "melt_peaks_c": [82.5],
                }
            )
    return {
        "reference_assay": "ref",
        "calibrator_sample_id": "baseline",
        "reference_stability_confirmed": True,
        "assume_equal_doubling": True,
        "wells": wells,
    }


def result(body):
    return analyze_experiment(QpcrExperiment.model_validate(body))


def comparison(body, sample="treated"):
    return next(r for r in result(body)["comparisons"] if r["sample_id"] == sample)


def test_qpcr_measured_public_endpoint(tmp_path):
    with client(tmp_path, False) as c:
        report = ok(c.post(BASE + "/quality/qpcr/experiment", json=plate()))
    assert report["validation"] == "not_assessed"
    assert report["analysis_version"] == "qpcr-observed-wells-v1"
    reference, sample = report["comparisons"]
    assert sample["delta_cq"] == 3
    assert sample["calibrator_delta_cq"] == 5
    assert sample["delta_delta_cq"] == -2
    assert sample["fold_change"] == 4
    assert sample["delta_cq_technical_se"] == pytest.approx(math.sqrt(2))
    assert sample["delta_delta_cq_technical_se"] == pytest.approx(2)
    assert sample["log2_fold_technical_se"] == pytest.approx(2)
    assert (
        reference["fold_change"] == 1 and reference["delta_delta_cq_technical_se"] == 0
    )


def test_measured_efficiencies_instead_of_doubling():
    body = plate()
    body.update(
        assume_equal_doubling=False, efficiency_percent={"target": 90, "ref": 85}
    )
    observed = comparison(body)
    assert observed["method"] == "measured_assay_efficiencies"
    assert observed["fold_change"] == pytest.approx(1.90**3 / 1.85)
    assert observed["log2_fold_technical_se"] == pytest.approx(
        math.sqrt(2 * math.log2(1.9) ** 2 + 2 * math.log2(1.85) ** 2)
    )


def test_unconfirmed_model_and_reference_preserve_descriptive_cycle_contrast():
    body = plate()
    body.update(assume_equal_doubling=False, reference_stability_confirmed=False)
    sample = comparison(body)
    assert sample["delta_delta_cq"] == -2
    assert sample["fold_change"] is None
    assert set(sample["blocking_reasons"]) == {
        "REFERENCE_STABILITY_UNCONFIRMED",
        "AMPLIFICATION_EFFICIENCY_UNCONFIRMED",
    }


def test_censored_and_singleton_calls_and_configured_sd():
    body = plate()
    body["wells"][0]["cq"] = None
    assert comparison(body)["delta_cq"] == 3
    assert comparison(body)["fold_change"] is None
    body["qc"] = {"min_detected_replicates": 1, "require_all_detected": False}
    sample = comparison(body)
    assert sample["fold_change"] == 8
    assert sample["delta_delta_cq_technical_se"] is None
    body["qc"]["max_technical_sd_cq"] = 2
    assert (
        "calibrator_target:REPLICATE_SD_UNAVAILABLE"
        in comparison(body)["blocking_reasons"]
    )
    body["qc"]["max_technical_sd_cq"] = 0.1
    assert (
        "sample_target:REPLICATE_SD_ABOVE_LIMIT" in comparison(body)["blocking_reasons"]
    )


def test_negative_controls_scoped_to_run_and_rna_sample():
    body = plate()
    body["wells"].append(
        {
            "well_id": "N1",
            "assay": "target",
            "sample_id": "treated",
            "kind": "no_rt",
            "cq": 34,
        }
    )
    assert "sample_target:NO_RT_DETECTED" in comparison(body)["blocking_reasons"]
    assert comparison(body, "baseline")["fold_change"] == 1
    body["wells"].append(
        {"well_id": "N2", "assay": "ref", "sample_id": "water", "kind": "ntc", "cq": 39}
    )
    assert (
        "sample_reference:NTC_DETECTED"
        in comparison(body, "baseline")["blocking_reasons"]
    )
    controls = result(body)["controls"]
    assert {(row["kind"], row["detected_wells"]) for row in controls} == {
        ("ntc", 1),
        ("no_rt", 1),
    }


def test_missing_ntc_and_no_rt_distinct_from_undetermined_controls():
    body = plate()
    body["qc"] = {"require_ntc": True, "require_no_rt": True}
    assert comparison(body)["fold_change"] is None
    for assay in ("ref", "target"):
        body["wells"].append(
            {
                "well_id": "ntc-" + assay,
                "assay": assay,
                "sample_id": "blank",
                "kind": "ntc",
                "cq": None,
            }
        )
        for sample in ("treated", "baseline"):
            body["wells"].append(
                {
                    "well_id": "nort-" + sample + assay,
                    "assay": assay,
                    "sample_id": sample,
                    "kind": "no_rt",
                    "cq": None,
                }
            )
    assert comparison(body)["fold_change"] == 4


def test_melt_peak_not_recorded_zero_multiple_and_outside_declared_range():
    body = plate()
    body["qc"] = {"expected_melt_c": {"target": {"min_c": 81, "max_c": 84}}}
    for value, reason in [
        (None, "MELT_NOT_RECORDED"),
        ([], "MELT_PEAK_COUNT_NOT_ONE"),
        ([82, 84], "MELT_PEAK_COUNT_NOT_ONE"),
        ([76], "MELT_PEAK_OUTSIDE_DECLARED_RANGE"),
    ]:
        body["wells"][0]["melt_peaks_c"] = value
        assert "calibrator_target:" + reason in comparison(body)["blocking_reasons"]


def test_paired_multiplex_uncertainty_and_partial_overlap():
    body = plate()
    for w in body["wells"]:
        w["well_id"] = f"{w['sample_id']}-{w['well_id'][-1]}"
    # The paired differences are constant owing to the common well-to-well shift.
    assert comparison(body)["delta_delta_cq_technical_se"] == 0
    body["wells"][0]["well_id"] += "_singleplex"
    assert comparison(body)["delta_delta_cq_technical_se"] is None


def test_nonoverlap_and_missing_reference_do_not_create_cross_sample_pairs():
    body = plate()
    body["wells"] = [
        w for w in body["wells"] if (w["sample_id"], w["assay"]) != ("treated", "ref")
    ]
    assert "sample_reference:GROUP_MISSING" in comparison(body)["blocking_reasons"]
    assert comparison(body)["delta_cq"] is None
    body["calibrator_sample_id"] = "absent"
    assert "CALIBRATOR_SAMPLE_MISSING" in result(body)["flags"]


@pytest.mark.parametrize(
    "invalid",
    [
        "duplicate",
        "nonfinite",
        "both_models",
        "multiplex_sample",
        "unknown_assay",
        "implicit_undetermined",
        "cq_boolean",
        "melt_range",
    ],
)
def test_invalid_measurements(invalid):
    body = plate()
    if invalid == "duplicate":
        body["wells"].append(body["wells"][0].copy())
    elif invalid == "nonfinite":
        body["wells"][0]["cq"] = float("nan")
    elif invalid == "both_models":
        body["efficiency_percent"] = {"target": 98}
    elif invalid == "multiplex_sample":
        body["wells"][0]["well_id"] = body["wells"][-1]["well_id"]
    elif invalid == "unknown_assay":
        body["qc"] = {"expected_melt_c": {"other": {"min_c": 81, "max_c": 83}}}
    elif invalid == "implicit_undetermined":
        del body["wells"][0]["cq"]
    elif invalid == "cq_boolean":
        body["wells"][0]["cq"] = True
    else:
        body["qc"] = {"expected_melt_c": {"ref": {"min_c": 83, "max_c": 81}}}
    with pytest.raises(ValidationError):
        QpcrExperiment.model_validate(body)


def test_control_role_aliases_and_unmatched_rna_evidence():
    body = plate()
    for well_id, kind in (("N1", "NT"), ("N2", "NTC"), ("N3", "No-RT")):
        body["wells"].append(
            {
                "well_id": well_id,
                "sample_id": "unmatched",
                "assay": "target",
                "kind": kind,
                "cq": 30 if well_id == "N1" else None,
            }
        )
    controls = {row["kind"]: row for row in result(body)["controls"]}
    assert controls["negative"]["assessment"] == "signal_observed"
    assert controls["ntc"]["assessment"] == "all_calls_undetermined"
    assert controls["no_rt"]["flags"] == ["MATCHING_SAMPLE_ASSAY_NOT_RECORDED"]
    assert "sample_target:NEGATIVE_DETECTED" in comparison(body)["blocking_reasons"]


def test_fully_undetermined_no_mean_or_substituted_cq_limit():
    body = plate()
    for well in body["wells"]:
        if well["sample_id"] == "treated" and well["assay"] == "target":
            well["cq"] = None
    body["qc"] = {"require_all_detected": False, "min_detected_replicates": 1}
    group = next(
        g
        for g in result(body)["groups"]
        if g["sample_id"] == "treated" and g["assay"] == "target"
    )
    assert group["detected_wells"] == 0 and group["mean_cq"] is None
    assert comparison(body)["fold_change"] is None
