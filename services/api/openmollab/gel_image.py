"""Offline recognition of separated bands on a cropped, vertical gel image."""

from __future__ import annotations

import io
from itertools import pairwise
from typing import Annotated, Literal

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import Field, model_validator
from scipy.ndimage import gaussian_filter1d, maximum_filter1d, minimum_filter1d
from scipy.signal import find_peaks

from . import gel_sizing
from .bio import StrictModel
from .storage import ApiError, canonical, sha256

ANALYSIS_VERSION = "gel_image_v1"
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 8_000_000
MAX_DIMENSION = 4096
MAX_LANES = 48
MAX_BANDS_PER_LANE = 50
MEDIA_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "TIFF": "image/tiff"}
SizeBp = Annotated[int, Field(ge=10, le=500_000, strict=True)]


class ImageRegion(StrictModel):
    left: int = Field(ge=0, strict=True)
    top: int = Field(ge=0, strict=True)
    right: int = Field(gt=0, strict=True)
    bottom: int = Field(gt=0, strict=True)


class LaneRange(StrictModel):
    left: int = Field(ge=0, strict=True)
    right: int = Field(gt=0, strict=True)
    label: str | None = Field(default=None, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")


class GelImageOptions(StrictModel):
    roi: ImageRegion | None = None
    polarity: Literal["bright", "dark"] = "bright"
    expected_lanes: int | None = Field(default=None, ge=1, le=MAX_LANES, strict=True)
    lane_ranges: list[LaneRange] | None = Field(default=None, min_length=1, max_length=MAX_LANES)
    min_band_distance_px: int = Field(default=5, ge=3, le=100, strict=True)
    min_snr: float = Field(default=5.0, ge=3, le=25)
    ladder_lane: int | None = Field(default=None, ge=1, le=MAX_LANES, strict=True)
    ladder_bands_bp: list[SizeBp] | None = Field(default=None, min_length=3, max_length=MAX_BANDS_PER_LANE)
    ladder_preset: str | None = Field(default=None, min_length=1, max_length=64)
    calibration_method: Literal["auto", "piecewise_monotone", "log_linear"] = "auto"
    min_ladder_r_squared: float = Field(default=.90, ge=.75, le=1)

    @model_validator(mode="after")
    def check_layout(self):
        sources = int(self.ladder_bands_bp is not None) + int(self.ladder_preset is not None)
        if sources != int(self.ladder_lane is not None):
            raise ValueError("Select a 1-based ladder lane and exactly one ladder size list or preset.")
        if self.ladder_bands_bp and any(a <= b for a, b in pairwise(self.ladder_bands_bp)):
            raise ValueError("Provide ladder sizes in strictly descending order, top to bottom.")
        if self.ladder_preset and self.ladder_preset not in gel_sizing.GEL_LADDER_PRESETS:
            raise ValueError("Unknown ladder preset; use gel-size --list-ladders.")
        if self.lane_ranges:
            if self.expected_lanes is not None and self.expected_lanes != len(self.lane_ranges):
                raise ValueError("expected_lanes does not match the number of manual lane ranges.")
            last = 0
            labels = []
            for index, lane in enumerate(self.lane_ranges, 1):
                if lane.left < last or lane.right - lane.left < 5:
                    raise ValueError("Lane ranges must be ordered left to right, nonoverlapping, and at least 5 pixels wide.")
                labels.append(lane.label or f"Lane {index}")
                last = lane.right
            if len(set(labels)) != len(labels):
                raise ValueError("Lane labels must be unique.")
        return self


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_GEL_IMAGE", message)


def decode(raw: bytes) -> tuple[np.ndarray, str]:
    """Return orientation-corrected intensity pixels and independently identified MIME."""
    if not 1 <= len(raw) <= MAX_BYTES:
        raise ApiError(413, "GEL_IMAGE_SIZE", "Provide a nonempty image of at most 8 MiB.")
    try:
        with Image.open(io.BytesIO(raw), formats=list(MEDIA_TYPES)) as source:
            fmt = source.format
            if fmt not in MEDIA_TYPES:
                raise invalid("Supported gel image formats are PNG, JPEG and TIFF.")
            width, height = source.size
            if min(width, height) < 32 or max(width, height) > MAX_DIMENSION or width * height > MAX_PIXELS:
                raise invalid("Use an image at least 32 × 32, at most 4096 per side and at most 8 million pixels.")
            if getattr(source, "n_frames", 1) != 1:
                raise invalid("Use a single-frame gel image.")
            image = ImageOps.exif_transpose(source)
            if image.mode in {"L", "I", "I;16", "I;16L", "I;16B"}:
                pixels = np.asarray(image, dtype=np.float32)
            else:
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                if has_alpha and image.convert("RGBA").getchannel("A").getextrema() != (255, 255):
                    raise invalid("Use an opaque image without transparent pixels.")
                # A fluorescent band can primarily appear in one colour channel.
                pixels = np.asarray(image.convert("RGB"), dtype=np.float32).max(axis=2)
            if not np.isfinite(pixels).all() or np.min(pixels) < 0 or np.max(pixels) > 65535:
                raise invalid("Use unsigned 8-bit or 16-bit intensity pixels.")
            return pixels, MEDIA_TYPES[fmt]
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError, OverflowError):
        raise invalid("Could not decode a valid PNG, JPEG or TIFF gel image.") from None


def _sigma(values: np.ndarray) -> float:
    center = np.median(values)
    return float(1.4826 * np.median(np.abs(values - center)))


def _contrast(pixels: np.ndarray) -> tuple[np.ndarray, float, float]:
    # Estimate sensor noise from neighboring pixels away from slowly varying illumination.
    sensor_noise = _sigma(np.diff(pixels[::2, :], axis=1)) / np.sqrt(2)
    top, floor = (float(v) for v in np.percentile(pixels, [99.8, 30]))
    dynamic = top - floor
    smooth = gaussian_filter1d(gaussian_filter1d(pixels, .8, axis=0), 1.0, axis=1)
    size = max(21, (pixels.shape[0] // 7) | 1)
    baseline = maximum_filter1d(minimum_filter1d(smooth, size, axis=0), size, axis=0)
    relief = np.maximum(smooth - baseline, 0)
    # A broad horizontal illumination stripe is not a lane-specific band.
    relief -= np.quantile(relief, .10, axis=1).astype(np.float32)[:, None]
    return relief, float(sensor_noise), dynamic


def _auto_ranges(relief: np.ndarray, sensor_noise: float) -> tuple[list[tuple[int, int, str]], list[str]]:
    height, width = relief.shape
    active_rows = max(3, round(height * .022))
    top = np.partition(relief, height - active_rows, axis=0)[-active_rows:]
    projection = gaussian_filter1d(top.mean(axis=0), max(1, width / 250))
    span = float(projection.max() - np.quantile(projection, .25))
    base = float(np.quantile(projection, .25))
    peaks, props = find_peaks(
        projection, height=base + max(2.5 * sensor_noise, .12 * span),
        prominence=max(sensor_noise, .09 * span, 1e-6), width=(3, width * .42),
        distance=max(5, width // 100), rel_height=.54,
    )
    if len(peaks) > MAX_LANES:
        return [], ["TOO_MANY_LANE_CANDIDATES"]
    if not len(peaks):
        return [], ["NO_CONFIDENT_LANES"]
    ranges: list[tuple[int, int, str]] = []
    for i, peak in enumerate(peaks):
        left = max(0, int(np.floor(props["left_ips"][i])))
        right = min(width, int(np.ceil(props["right_ips"][i])) + 1)
        if i:
            left = max(left, int((peak + peaks[i - 1]) // 2 + 1))
        if i + 1 < len(peaks):
            right = min(right, int((peak + peaks[i + 1]) // 2 + 1))
        if right - left >= 5:
            ranges.append((left, right, f"Lane {len(ranges) + 1}"))
    if not ranges:
        return [], ["NO_CONFIDENT_LANES"]
    centers = [(left + right - 1) / 2 for left, right, _ in ranges]
    gaps = [end - start for start, end in pairwise(centers)]
    # Uneven candidate spacing can indicate a split lane or a missing lane.
    if len(gaps) >= 3:
        typical = float(np.median(gaps))
        if min(gaps) < .55 * typical or max(gaps) > 1.8 * typical:
            return ranges, ["IRREGULAR_AUTOMATIC_LANE_SPACING"]
    return ranges, []


def _band_peaks(contrast: np.ndarray, noise: float, dynamic: float, options: GelImageOptions) -> tuple[list[dict], list[str]]:
    height, width = contrast.shape
    margin = (width - 5) // 6
    core = contrast[:, margin:width - margin]
    profile = gaussian_filter1d(core.mean(axis=1), max(.8, height / 550))
    local_noise = max(_sigma(np.diff(profile)) / np.sqrt(2), noise / np.sqrt(core.shape[1]), max(dynamic, 0) * .003, 1e-5)
    height_threshold = max(options.min_snr * local_noise, .04 * float(profile.max()))
    peaks, props = find_peaks(profile, prominence=height_threshold, height=height_threshold, width=1.7)
    bands: list[dict] = []
    warnings: list[str] = []
    # Width filtering helps distinguish discrete peaks from broad smears or illumination edges.
    max_width = max(12, .09 * height)
    for i, y in enumerate(peaks):
        if y < 3 or y > height - 4:
            warnings.append("BAND_TOUCHES_REGION_EDGE")
            continue
        width_at_half_height = float(props["widths"][i])
        if width_at_half_height > max_width:
            warnings.append("BROAD_SIGNAL_OR_SMEAR")
            continue
        center = float(y)
        lower, middle, upper = (float(v) for v in profile[y - 1:y + 2])
        curvature = lower - 2 * middle + upper
        if curvature < 0:
            center += max(-.5, min(.5, .5 * (lower - upper) / curvature))
        prominence = float(props["prominences"][i])
        bands.append({"y": round(center, 3), "width_half_prominence_px": round(width_at_half_height, 3),
                      "prominence": round(prominence, 5), "snr": round(prominence / local_noise, 3)})
    if any(b["y"] - a["y"] < options.min_band_distance_px for a, b in pairwise(bands)):
        warnings.append("CLOSE_BAND_CANDIDATES_REQUIRE_REVIEW")
    if len(bands) > MAX_BANDS_PER_LANE:
        return [], sorted(set(warnings + ["TOO_MANY_BAND_CANDIDATES"]))
    return bands, sorted(set(warnings))


def _calibrate(result: dict, options: GelImageOptions, region: ImageRegion) -> None:
    marker_index = options.ladder_lane
    if marker_index is None:
        return
    if marker_index > len(result["lanes"]):
        result["warnings"].append("LADDER_LANE_NOT_DETECTED")
        return
    expected = options.ladder_bands_bp
    if expected is None:
        expected = gel_sizing.GEL_LADDER_PRESETS[str(options.ladder_preset)]["bands_bp"]
    assert expected is not None
    marker_lane = result["lanes"][marker_index - 1]
    observed = marker_lane["bands"]
    result["ladder"] = {"lane_index": marker_index, "expected_bands_bp": expected, "detected_band_count": len(observed)}
    if marker_lane["warnings"] or len(observed) != len(expected):
        result["warnings"].append("LADDER_BANDS_REQUIRE_REVIEW")
        return
    markers = [gel_sizing.MarkerBand(y=band["y"], size_bp=size) for band, size in zip(observed, expected, strict=True)]
    lo, hi = markers[0].y, markers[-1].y
    samples = []
    outside = 0
    for lane in result["lanes"]:
        if lane["index"] == marker_index:
            continue
        for index, band in enumerate(lane["bands"], 1):
            if lo <= band["y"] <= hi:
                samples.append(gel_sizing.SampleBand(lane=lane["label"], label=f"Band {index}", y=band["y"]))
            else:
                outside += 1
    result["ladder"]["bands_outside_calibration_range"] = outside
    if not samples:
        result["warnings"].append("NO_SAMPLE_BANDS_INSIDE_LADDER_RANGE")
        return
    if len(samples) > 200:
        result["warnings"].append("TOO_MANY_BANDS_FOR_CALIBRATION")
        return
    sizing = gel_sizing.calibrate_and_size_gel(gel_sizing.GelSizeInput(
        well_y=region.top, markers=markers, samples=samples, calibration_method=options.calibration_method,
        ladder_preset=options.ladder_preset,
    ))
    result["ladder"]["log_linear_r_squared"] = sizing["calibration"]["log_linear"]["r_squared"]
    if result["ladder"]["log_linear_r_squared"] < options.min_ladder_r_squared:
        result["warnings"].append("LADDER_CALIBRATION_FIT_BELOW_MINIMUM")
        return
    if outside:
        result["warnings"].append("BAND_OUTSIDE_LADDER_RANGE_SIZE_WITHHELD")
    result["sizing"] = sizing
    result["status"] = "sized"


def analyze(raw: bytes, options: GelImageOptions) -> dict:
    """Return putative lane and band positions with traceable, optional DNA sizing."""
    pixels, media = decode(raw)
    height, width = pixels.shape
    roi = options.roi or ImageRegion(left=0, top=0, right=width, bottom=height)
    if roi.right > width or roi.bottom > height or min(roi.right - roi.left, roi.bottom - roi.top) < 32:
        raise invalid("ROI must be within oriented image bounds and at least 32 × 32 pixels.")
    if options.lane_ranges and any(lane.left < roi.left or lane.right > roi.right for lane in options.lane_ranges):
        raise invalid("Manual lane intervals must fall inside the horizontal ROI.")
    cropped = pixels[roi.top:roi.bottom, roi.left:roi.right]
    contrast, noise, dynamic = _contrast(-cropped if options.polarity == "dark" else cropped)
    result: dict = {
        "analysis_version": ANALYSIS_VERSION, "input_media_type": media, "source_sha256": sha256(raw),
        "options_sha256": sha256(canonical(options.model_dump(mode="json"))),
        "status": "needs_review", "image": {"width": width, "height": height, "coordinate_system": "zero_based_oriented_pixels"},
        "roi": roi.model_dump(), "polarity": options.polarity, "lane_source": "manual" if options.lane_ranges else "automatic",
        "lanes": [], "band_count": 0, "ladder": None, "sizing": None, "warnings": [],
        "limitations": ["ASSUMES_VERTICAL_LANES_WITH_WELLS_AT_TOP", "REVIEW_DETECTIONS_AGAINST_SOURCE_IMAGE",
                        "POSITIONS_ARE_OPTICAL_PEAKS_NOT_SEQUENCE_OR_MASS_IDENTIFICATIONS"],
        "validation": "not_assessed",
    }
    if dynamic < max(4 * noise, 1e-4):
        result["warnings"] = ["INSUFFICIENT_SIGNAL_CONTRAST"]
        return result
    if options.lane_ranges:
        ranges = [(lane.left - roi.left, lane.right - roi.left, lane.label or f"Lane {i}")
                  for i, lane in enumerate(options.lane_ranges, 1)]
    else:
        ranges, result["warnings"] = _auto_ranges(contrast, noise)
    for lane_index, (left, right, label) in enumerate(ranges, 1):
        bands, warnings = _band_peaks(contrast[:, left:right], noise, dynamic, options)
        for band in bands:
            band["y"] = round(band["y"] + roi.top, 3)
        result["band_count"] += len(bands)
        if not bands:
            warnings.append("NO_CONFIDENT_BANDS_IN_LANE")
        result["lanes"].append({"index": lane_index, "label": label, "left": left + roi.left, "right": right + roi.left,
                                "center_x": (left + right - 1) * .5 + roi.left, "bands": bands, "warnings": warnings})
    if (options.expected_lanes is not None and len(ranges) != options.expected_lanes):
        result["warnings"].append("DETECTED_LANE_COUNT_DIFFERS_FROM_EXPECTED")
    if not result["band_count"]:
        result["warnings"].append("NO_CONFIDENT_BANDS")
    if any(warning != "NO_CONFIDENT_BANDS_IN_LANE" for lane in result["lanes"] for warning in lane["warnings"]):
        result["warnings"].append("ONE_OR_MORE_LANES_REQUIRE_REVIEW")
    if result["warnings"]:
        return result
    if options.ladder_lane is not None:
        _calibrate(result, options, roi)
    else:
        result["status"] = "recognized"
    return result
