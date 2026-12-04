import io
from hashlib import sha256

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError

from openmollab import gel_image
from openmollab.storage import ApiError

POSITIONS = (42, 78, 114, 150)
LADDER = (4000, 2000, 1000, 500)


def gel_bytes(*, dark=False, empty=False, fmt="PNG", noise=2, bits=8, extra=False):
    rng = np.random.default_rng(5236)
    y, x = np.indices((200, 200))
    gray = 18 + .07 * x + .02 * y + rng.normal(0, noise, size=x.shape)
    if not empty:
        groups = [(45, (*POSITIONS, 96) if extra else POSITIONS), (106, (60, 132)), (159, (91, 172))]
        for center, positions in groups:
            for yp in positions:
                gray += 118 * np.exp(-.5*((y-yp)/2.3)**2) * np.exp(-.5*((x-center)/7.5)**2)
    if dark:
        gray = 255 - gray
    if bits == 16:
        a = np.clip(gray * 256, 0, 65535).astype("uint16")
    else:
        a = np.clip(gray, 0, 255).astype("uint8")
    out = io.BytesIO()
    Image.fromarray(a).save(out, format=fmt)
    return out.getvalue()


@pytest.mark.parametrize(("fmt", "dark", "bits", "media"), [
    ("PNG", False, 8, "image/png"), ("JPEG", True, 8, "image/jpeg"), ("TIFF", False, 16, "image/tiff"),
])
def test_automatic_lanes_peaks_and_calibration(fmt, dark, bits, media):
    raw = gel_bytes(fmt=fmt, dark=dark, bits=bits)
    options = gel_image.GelImageOptions(expected_lanes=3, ladder_lane=1, ladder_bands_bp=list(LADDER),
                                       polarity="dark" if dark else "bright", calibration_method="log_linear")
    result = gel_image.analyze(raw, options)
    assert result["input_media_type"] == media and result["source_sha256"] == sha256(raw).hexdigest()
    assert result["status"] == "sized", result
    assert result["sizing"]["sample_count"] == 3
    assert result["ladder"]["bands_outside_calibration_range"] == 1
    assert result["warnings"] == ["BAND_OUTSIDE_LADDER_RANGE_SIZE_WITHHELD"]
    for actual, center, peaks in zip(result["lanes"], (45, 106, 159), (POSITIONS, (60,132), (91,172)), strict=True):
        assert actual["center_x"] == pytest.approx(center, abs=2)
        assert [b["y"] for b in actual["bands"]] == pytest.approx(peaks, abs=1)
    truth = [4000 * 2**(-(p - 42)/36) for p in (60, 132, 91)]
    got = [x["estimated_bp"] for x in result["sizing"]["sized_samples"]]
    assert got == pytest.approx(truth, rel=.02)
    assert all(not x["extrapolated"] for x in result["sizing"]["sized_samples"])


def test_manual_ranges_preserve_oriented_pixel_coordinates_and_blank_lane():
    raw = gel_bytes()
    options = gel_image.GelImageOptions.model_validate({
        "roi": {"left": 20, "top": 29, "right": 191, "bottom": 182},
        "lane_ranges": [{"left": 30, "right": 60, "label": "ladder"}, {"left": 68, "right": 80},
                        {"left": 90, "right": 123, "label": "sample"}],
    })
    result = gel_image.analyze(raw, options)
    assert result["status"] == "recognized" and result["sizing"] is None
    assert [lane["label"] for lane in result["lanes"]] == ["ladder", "Lane 2", "sample"]
    assert result["lanes"][0]["left"] == 30 and result["lanes"][0]["right"] == 60
    assert [b["y"] for b in result["lanes"][0]["bands"]] == pytest.approx(POSITIONS, abs=1)
    assert result["lanes"][1]["bands"] == [] and result["lanes"][1]["warnings"] == ["NO_CONFIDENT_BANDS_IN_LANE"]


def test_flat_and_noisy_images_are_not_calibrated():
    for noise in (0, 2, 19):
        raw = gel_bytes(empty=True, noise=noise)
        options = gel_image.GelImageOptions(expected_lanes=3, ladder_lane=1, ladder_bands_bp=list(LADDER))
        result = gel_image.analyze(raw, options)
        assert result["status"] == "needs_review" and result["sizing"] is None


def test_ladder_disagreement_never_selects_arbitrary_subset():
    options = gel_image.GelImageOptions(expected_lanes=3, ladder_lane=1, ladder_bands_bp=list(LADDER))
    result = gel_image.analyze(gel_bytes(extra=True), options)
    assert result["status"] == "needs_review" and result["sizing"] is None
    assert result["warnings"] == ["LADDER_BANDS_REQUIRE_REVIEW"]
    assert result["ladder"]["detected_band_count"] == 5


def test_invalid_input_configuration_and_image_format():
    raw = gel_bytes()
    with pytest.raises(ValidationError):
        gel_image.GelImageOptions(ladder_bands_bp=[500, 1000, 4000])
    with pytest.raises(ValidationError):
        gel_image.GelImageOptions.model_validate({"lane_ranges": [{"left":19,"right":36},{"left":22,"right":32}]})
    with pytest.raises(ApiError, match="within oriented image bounds"):
        gel_image.analyze(raw, gel_image.GelImageOptions.model_validate({"roi": {"left": 0,"top": 0,"right":201,"bottom":200}}))
    with pytest.raises(ApiError, match="decode"):
        gel_image.analyze(raw[:60], gel_image.GelImageOptions())
    output = io.BytesIO()
    Image.new("L",(32,32)).save(output, format="GIF")
    with pytest.raises(ApiError, match="decode"):
        gel_image.analyze(output.getvalue(), gel_image.GelImageOptions())
    output = io.BytesIO()
    Image.new("RGBA", (100,100), (30,30,30,42)).save(output, format="PNG")
    with pytest.raises(ApiError, match="opaque"):
        gel_image.analyze(output.getvalue(), gel_image.GelImageOptions())


def test_irregular_automatic_lanes_require_manual_review():
    y, x = np.indices((200, 300))
    raw = np.full(x.shape, 15.)
    centers = (28, 105, 135, 260)
    for center in centers:
        raw += 130 * np.exp(-.5*((y - 80) / 2.0)**2) * np.exp(-.5*((x - center)/6)**2)
    out = io.BytesIO()
    Image.fromarray(raw.astype("uint8")).save(out, format="PNG")
    auto = gel_image.analyze(out.getvalue(), gel_image.GelImageOptions(expected_lanes=4))
    assert auto["status"] == "needs_review" and "IRREGULAR_AUTOMATIC_LANE_SPACING" in auto["warnings"]
    assert len(auto["lanes"]) == 4
    manual = gel_image.GelImageOptions(
        lane_ranges=[gel_image.LaneRange(left=x_pos-9,right=x_pos+10) for x_pos in centers],
    )
    recognized = gel_image.analyze(out.getvalue(), manual)
    assert recognized["status"] == "recognized" and recognized["band_count"] == 4
