import pytest

from test_backend import BASE, client, ok

PATH = BASE + "/quality/qpcr/melt"
pytestmark = pytest.mark.contract


def measured(temperatures, values, **options):
    points = [{"temperature_c": t, "fluorescence": y} for t, y in zip(temperatures, values, strict=True)]
    return {"curves": [{"well_id": "A1", "points": points}], **options}


def test_irregular_temperature_steps_and_flat_peak(tmp_path):
    p = measured([60, 61, 63, 64, 65], [120, 118, 110, 106, 105])
    with client(tmp_path, False) as c:
        result = ok(c.post(PATH, json=p))
        curve = result["curves"][0]
        assert [item["negative_slope"] for item in curve["intervals"]] == [2, 4, 4, 1]
        assert curve["observed_local_peaks"] == [{"temperature_c": 62.5, "height": 4, "start_c": 61, "end_c": 64}]
        assert ok(c.post(PATH, json=p)) == result
        p["minimum_peak_height"] = 5
        assert ok(c.post(PATH, json=p))["curves"][0]["observed_local_peaks"] == []


def test_melt_rejects_non_increasing_temperature_and_flags_boundary(tmp_path):
    with client(tmp_path, False) as c:
        assert c.post(PATH, json=measured([60, 61, 61, 64], [120, 118, 110, 106])).status_code == 422
        boundary = ok(c.post(PATH, json=measured([60, 61, 62, 63], [120, 115, 112, 110])))
        assert boundary["curves"][0]["warnings"] == ["NO_INTERIOR_PEAK_OBSERVED"]
        assert "ENDPOINT_PEAKS_UNRESOLVED" in boundary["limitations"]
