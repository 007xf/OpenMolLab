"""Local QC summaries of already acquired experiment data; no design recommendations.

Note (PD-002): ``POST /quality/sanger`` (``summarize_ab1``) intentionally remains distinct from
``POST /quality/sanger/trace`` (``sanger.parse_trace``): this endpoint accepts minimal ABIF files
containing only ``PBAS``+``PCON`` (without requiring ``PLOC`` or ``DATA9-12`` chromatogram channels).
"""
import io
import math
import statistics
import struct
from typing import Annotated

from Bio import SeqIO
from fastapi import APIRouter, Request
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .bio import StrictModel
from .storage import ApiError, sha256

router = APIRouter(tags=["Measured-data quality"])


class StandardLevel(StrictModel):
    quantity: float = Field(gt=0)
    cq: list[Annotated[float, Field(ge=0, le=100)]] = Field(min_length=1, max_length=20)


class StandardCurve(StrictModel):
    levels: list[StandardLevel] = Field(min_length=3, max_length=30)

    @model_validator(mode="after")
    def unique_levels(self):
        if len({row.quantity for row in self.levels}) != len(self.levels):
            raise ValueError("Combine replicates at equal input quantities into the same level.")
        return self


@router.post("/quality/qpcr/standard-curve")
def standard_curve(body: StandardCurve):
    # Fit one arithmetic mean Cq per distinct input level to avoid overweighting replicate count.
    levels = sorted(body.levels, key=lambda item: item.quantity)
    x = [math.log10(row.quantity) for row in levels]
    y = [statistics.mean(row.cq) for row in levels]
    if max(x) - min(x) < 1e-8:
        raise ApiError(422, "INSUFFICIENT_QUANTITY_SPAN", "The supplied quantities are effectively identical.")
    fit = statistics.linear_regression(x, y)
    if fit.slope >= -0.1:
        raise ApiError(422, "INVALID_STANDARD_CURVE", "Cq does not decrease sufficiently to estimate efficiency.")
    residuals = [v - (fit.intercept + fit.slope * z) for z, v in zip(x, y)]
    ss_total = sum((v - statistics.mean(y)) ** 2 for v in y)
    output = [{"quantity": row.quantity, "n": len(row.cq), "mean_cq": mean,
               "sd_cq": statistics.stdev(row.cq) if len(row.cq) > 1 else None,
               "residual_cq": residual} for row, mean, residual in zip(levels, y, residuals)]
    return {"slope": fit.slope, "intercept": fit.intercept,
            "r_squared": 1 - sum(r*r for r in residuals) / ss_total,
            "efficiency_percent": 100 * math.expm1(-math.log(10) / fit.slope),
            "levels": output, "fit_method": "unweighted_ols_on_level_means",
            "limitations": ["NO_ASSAY_VALIDATION", "NO_CONTROLS_INFERRED", "NO_AUTOMATIC_OUTLIER_REMOVAL"]}


_ABIF_IUPAC = frozenset("ACGTRYSWKMBDHVN")


def _parse_abif_minimal(raw: bytes) -> tuple[str, list[int], dict[str, list[int]]]:
    """Bounded ABIF 1.x parser supporting both kind=1 (byte) and kind=2 (char) PCON tags."""
    ver = int.from_bytes(raw[4:6], "big")
    if ver // 100 != 1:
        raise ValueError("Unsupported ABIF version")
    head = struct.unpack_from(">H4sI2H3I", raw, 4)
    tag, width, count, size_dir, offset = head[1], head[4], head[5], head[6], head[7]
    if (
        tag != b"tdir"
        or width != 28
        or not 1 <= count <= 4096
        or size_dir < count * width
        or offset < 34
        or offset + size_dir > len(raw)
    ):
        raise ValueError("Invalid ABI directory bounds")
    tags: dict[tuple[str, int], tuple[int, int, int, bytes]] = {}
    wanted = {("PBAS", 1), ("PBAS", 2), ("PCON", 1), ("PCON", 2), ("FWO_", 1)} | {("DATA", i) for i in range(9, 13)}
    for index in range(count):
        entry = offset + width * index
        name, num, kind, unit, elements, size, position, _ = struct.unpack_from(">4sI2H4I", raw, entry)
        if elements > 100_000 or size > len(raw) or (size > 4 and (position < 34 or position + size > len(raw))):
            raise ValueError("Invalid ABI tag bounds")
        key = (name.decode("ascii", errors="replace"), num)
        if key not in wanted:
            continue
        if key in tags or not unit or elements * unit != size:
            raise ValueError("Invalid or duplicate ABI tag")
        start = entry + 20 if size <= 4 else position
        if start + size > len(raw):
            raise ValueError("ABI tag exceeds file bounds")
        tags[key] = (kind, unit, elements, raw[start:start + size])

    group = 2 if ("PBAS", 2) in tags else 1
    if ("PBAS", group) not in tags or ("PCON", group) not in tags:
        raise ValueError("Missing PBAS or PCON")
    pbas_kind, pbas_unit, pbas_n, pbas_data = tags[("PBAS", group)]
    if pbas_kind not in (1, 2) or pbas_unit != 1 or pbas_n <= 0:
        raise ValueError("Invalid PBAS tag")
    calls = pbas_data.decode("ascii").upper()
    if set(calls) - _ABIF_IUPAC:
        raise ValueError("Unsupported symbol in PBAS base calls")

    pcon_kind, pcon_unit, pcon_n, pcon_data = tags[("PCON", group)]
    if pcon_kind not in (1, 2) or pcon_unit != 1 or pcon_n != len(calls):
        raise ValueError("Missing or inconsistent PCON quality")
    phred = list(pcon_data)

    traces: dict[str, list[int]] = {}
    if ("FWO_", 1) in tags:
        fwo_kind, fwo_unit, fwo_n, fwo_data = tags[("FWO_", 1)]
        if fwo_kind not in (1, 2) or fwo_unit != 1 or fwo_n != 4:
            raise ValueError("Invalid FWO_1 tag")
        order = fwo_data.decode("ascii").upper()
        if sorted(order) != list("ACGT"):
            raise ValueError("FWO_1 must identify four distinct DNA channels")
        num_fmt = {(1, 1): "B", (2, 1): "B", (3, 2): "H", (4, 2): "h", (5, 4): "i"}
        for i, base in enumerate(order, 9):
            t_item = tags.get(("DATA", i))
            if t_item is None:
                continue
            dk, du, dn, dbytes = t_item
            enc = num_fmt.get((dk, du))
            if enc is None or not 0 < dn <= 100_000:
                raise ValueError("Invalid DATA trace tag")
            traces[base] = list(struct.unpack(f">{dn}{enc}", dbytes))
    return calls, phred, traces


def summarize_ab1(raw: bytes):
    if len(raw) < 128 or not raw.startswith(b"ABIF"):
        raise ApiError(422, "INVALID_AB1", "Not a valid ABIF trace.")
    try:
        calls, phred, traces = _parse_abif_minimal(raw)
        # Keep Biopython validation parity on standard char-encoded PCON records without crashing on byte-encoded PCON.
        try:
            bio_rec = SeqIO.read(io.BytesIO(raw), "abi")
            bio_calls = str(bio_rec.seq).upper()
            if bio_calls and not (set(bio_calls) - _ABIF_IUPAC) and len(bio_calls) == len(calls):
                calls = bio_calls
        except AttributeError:
            pass
    except (ValueError, OSError, TypeError, IndexError, KeyError, OverflowError, EOFError, AttributeError, UnicodeError, struct.error) as exc:
        raise ApiError(422, "INVALID_AB1", "ABIF trace could not be read.") from exc
    if len(calls) > 10000:
        raise ApiError(413, "TRACE_TOO_LONG", "Trace exceeds supported read length.")
    return {"source_sha256": sha256(raw), "base_calls": calls, "phred": phred,
            "read_length": len(calls), "q20_fraction": sum(q >= 20 for q in phred) / len(phred),
            "channels": traces, "limitations": ["NO_AUTOMATIC_CONSTRUCT_ACCEPTANCE", "PROGRAM_REPORTS_INSTRUMENT_BASE_CALLS"]}


@router.post("/quality/sanger")
async def sanger(request: Request):
    async with request.form(max_files=1, max_fields=0) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise ApiError(422, "FILE_REQUIRED", "Provide one AB1 file.")
        raw = await file.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ApiError(413, "TRACE_TOO_LARGE", "AB1 upload exceeds 4 MB.")
    return await run_in_threadpool(summarize_ab1, raw)
