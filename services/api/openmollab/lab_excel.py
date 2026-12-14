"""Local values-only OOXML adapter for explicitly mapped acquired qPCR measurements."""

import io
import json
import math
import posixpath
import re
import stat
import struct
import zipfile
import zlib
from typing import Annotated
from xml.etree import ElementTree as ET

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from . import lab_instruments
from .qpcr_experiment import ExperimentSettings, QpcrExperiment
from .storage import ApiError, canonical, sha256

router = APIRouter(tags=["Instrument data conversion"])

MAX_WORKBOOK_BYTES = 8 * 1024 * 1024
MAX_TOTAL_EXPANSION = 32 * 1024 * 1024
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_MEMBERS = 256
MAX_CELLS = 100_000
MAX_XML_NODES = 240_000
MAX_XML_DEPTH = 64
MAX_SHEET_ROWS = 4096
MAX_WELLS = 3072
SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})\Z")
NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?\Z")
FORBIDDEN_XML = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)
Header = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class Columns(BaseModel):
    model_config = ConfigDict(extra="forbid")
    well_id: Header
    sample_id: Header
    assay: Header
    cq: Header
    kind: Header | None = None


class QpcrXlsxMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sheet: Annotated[str, StringConstraints(min_length=1, max_length=31)]
    header_row: int = Field(default=1, strict=True, ge=1, le=MAX_SHEET_ROWS)
    columns: Columns
    settings: ExperimentSettings
    undetermined_tokens: list[Header] = Field(default_factory=lambda: ["Undetermined"], max_length=24)
    blank_cq_is_undetermined: bool = Field(default=False, strict=True)


def _bad(message: str, details=None):
    return ApiError(422, "INVALID_QPCR_XLSX", message, details)


def _limit(message: str):
    return ApiError(413, "QPCR_XLSX_TOO_LARGE", message)


def _open(raw):
    # Check the end-of-central-directory count before ZipFile eagerly allocates ZipInfo
    # objects. Multi-disk and ZIP64 are unnecessary for this bounded values-only adapter.
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if end < 0 or end + 22 > len(raw):
        raise _bad("Provide a valid .xlsx ZIP workbook.")
    disk, source_disk, local_count, count, length, offset, comment = struct.unpack_from("<4H2IH", raw, end + 4)
    if disk or source_disk or local_count != count or end + 22 + comment != len(raw) or offset + length != end:
        raise _bad("Unsupported .xlsx ZIP structure.")
    if count == 0 or count > MAX_MEMBERS:
        raise _limit("Too many workbook parts.")
    # The standard directory count may be forged. Walk the fixed entry headers
    # before asking ZipFile to allocate objects for any central-directory records.
    cursor = offset
    for _ in range(count):
        if cursor + 46 > end or raw[cursor:cursor+4] != b"PK\x01\x02":
            raise _bad("Malformed workbook directory.")
        sizes = struct.unpack_from("<3H", raw, cursor + 28)
        cursor += 46 + sum(sizes)
    if cursor != end:
        raise _bad("Workbook directory member count disagrees with its headers.")
    return zipfile.ZipFile(io.BytesIO(raw))


def _catalog(archive):
    parts = {}
    names = set()
    total = 0
    for member in archive.infolist():
        name = member.orig_filename
        pieces = name.removesuffix("/").split("/")
        mode = (member.external_attr >> 16) & 0xffff
        if (name != member.filename or any(piece in {"", ".", ".."} for piece in pieces)
                or "\\" in name or ":" in name or any(ord(c) < 32 for c in name)
                or name.casefold() in names or stat.S_ISLNK(mode)
                or member.flag_bits & 1 or member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}):
            raise _bad("Unsupported or ambiguous workbook entry.")
        names.add(name.casefold())
        if member.is_dir():
            continue
        lower = name.casefold()
        if ("vbaproject" in lower or "macrosheet" in lower or "externallink" in lower
                or lower.startswith(("xl/activex/", "xl/embeddings/"))):
            raise _bad("Macros, embedded objects and external workbook links are not supported.")
        total += member.file_size
        if member.file_size > MAX_MEMBER_BYTES or total > MAX_TOTAL_EXPANSION:
            raise _limit("Workbook expansion exceeds the safe import limit.")
        parts[name] = member
    if len(archive.infolist()) > MAX_MEMBERS:
        raise _limit("Too many workbook parts.")
    return parts


def check_xlsx_container(data: bytes) -> None:
    """Validate only the bounded ZIP index. Mapping still checks worksheet XML."""
    if len(data) > MAX_WORKBOOK_BYTES:
        raise _limit("Input .xlsx exceeds 8 MiB.")
    try:
        with _open(data) as archive:
            parts = _catalog(archive)
            required = {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
            if not required.issubset(parts) or not any(
                re.fullmatch(r"xl/worksheets/[^/]+\.xml", name) for name in parts
            ):
                raise _bad("Workbook is missing required package entries.")
    except (UnicodeError, zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, struct.error, OverflowError):
        raise _bad("Could not read the .xlsx workbook directory.") from None


class _BoundedTree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.nodes = 0
        self.depth = 0

    def start(self, tag, attrs):
        self.nodes += 1
        self.depth += 1
        if self.nodes > MAX_XML_NODES or self.depth > MAX_XML_DEPTH:
            raise _limit("Workbook XML structure exceeds the safe import limit.")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _xml(archive, parts, path):
    member = parts.get(path)
    if member is None:
        raise _bad("The workbook is missing a required XML part.")
    with archive.open(member) as stream:
        raw = stream.read(MAX_MEMBER_BYTES + 1)
    if len(raw) != member.file_size or len(raw) > MAX_MEMBER_BYTES:
        raise _bad("Workbook member size does not match its directory.")
    value = raw.decode("utf-8-sig")
    if "\x00" in value or FORBIDDEN_XML.search(value):
        raise _bad("Only ordinary UTF-8 workbook XML without DTDs or entities is accepted.")
    return ET.fromstring(value, parser=ET.XMLParser(target=_BoundedTree()))


def _values_text(node):
    return "".join(child.text or "" for child in node.findall(SS + "t")
                   + node.findall(SS + "r/" + SS + "t"))


def _relationships(archive, parts):
    rels = {}
    for path in parts:
        if not path.endswith(".rels"):
            continue
        root = _xml(archive, parts, path)
        if root.tag != PR + "Relationships":
            raise _bad("Malformed workbook relationship part.")
        rows = {}
        for node in root:
            ref = node.get("Id")
            target = node.get("Target")
            mode = node.get("TargetMode", "Internal")
            kind = node.get("Type", "")
            if (node.tag != PR + "Relationship" or mode != "Internal"
                    or kind.casefold().endswith(("/externallink", "/vbaproject", "/xlmacrosheet", "/attachedtoolbars"))):
                raise _bad("External relationships and macros are not accepted.")
            if not ref or not target or ref in rows or "\\" in target or "%" in target or ":" in target:
                raise _bad("Malformed workbook relationship.")
            rows[ref] = (kind, target)
        rels[path] = rows
    return rels


def _column(col):
    value = 0
    for char in col:
        value = 26 * value + ord(char) - ord("A") + 1
    if value > 16384:
        raise _bad("Cell column exceeds the .xlsx boundary.")
    return value


def _workbook_metadata(archive, parts):
    types = _xml(archive, parts, "[Content_Types].xml")
    if types.tag != CT + "Types":
        raise _bad("Unsupported workbook content types.")
    data_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    declared = [item.get("ContentType", "") for item in types]
    workbook_types = [item.get("ContentType") for item in types if item.get("PartName") == "/xl/workbook.xml"]
    if workbook_types != [data_type] or any(
        any(x in t.casefold() for x in ("macroenabled", "vbaproject", "externallink", "macrosheet")) for t in declared
    ):
        raise _bad("Only standard non-macro .xlsx workbooks are accepted.")

    rels = _relationships(archive, parts).get("xl/_rels/workbook.xml.rels", {})
    book = _xml(archive, parts, "xl/workbook.xml")
    sheets = book.find(SS + "sheets")
    if book.tag != SS + "workbook" or sheets is None:
        raise _bad("Unsupported workbook schema.")
    if book.find(SS + "externalReferences") is not None:
        raise _bad("External workbook links are not accepted.")
    return sheets, rels


def _read_table(archive, parts, sheet_name, metadata=None):
    sheets, rels = metadata if metadata is not None else _workbook_metadata(archive, parts)
    selected = [node for node in sheets if node.tag == SS + "sheet" and node.get("name") == sheet_name]
    if len(selected) != 1:
        raise _bad("The mapped sheet is missing or ambiguous.")
    if selected[0].get("state", "visible") != "visible":
        raise _bad("The mapped sheet must be visible.")
    kind, target = rels.get(selected[0].get(R + "id"), ("", ""))
    path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
    if (kind != R.strip("{}") + "/worksheet"
            or not re.fullmatch(r"xl/worksheets/[^/]+\.xml", path) or ".." in target.split("/")):
        raise _bad("The mapped sheet is not a supported worksheet.")
    strings = []
    if "xl/sharedStrings.xml" in parts:
        shared = _xml(archive, parts, "xl/sharedStrings.xml")
        if shared.tag != SS + "sst" or len(shared) > MAX_CELLS:
            raise _bad("Unsupported or excessive shared strings.")
        strings = [_values_text(item) for item in shared if item.tag == SS + "si"]
    sheet = _xml(archive, parts, path)
    if sheet.tag != SS + "worksheet":
        raise _bad("Malformed worksheet.")
    if sheet.find(SS + "mergeCells") is not None:
        raise _bad("Use a flat values-only sheet with no merged cells.")
    if sheet.find(".//" + SS + "f") is not None:
        raise _bad("The selected sheet contains formulas. Export a values-only copy first.")
    rows = {}
    total_cells = 0
    remaining_text = MAX_TOTAL_EXPANSION
    sheet_data = sheet.findall(SS + "sheetData")
    if len(sheet_data) != 1:
        raise _bad("Worksheet must contain exactly one table of cells.")
    for row in sheet_data[0].findall(SS + "row"):
        raw_no = row.get("r", "")
        if not re.fullmatch(r"[1-9][0-9]{0,6}", raw_no):
            raise _bad("A worksheet row has no valid coordinate.")
        row_no = int(raw_no)
        if row_no in rows or row_no > MAX_SHEET_ROWS:
            raise _bad("Rows must be unique and within the first 4096 worksheet rows.")
        cells = {}
        for cell in row.findall(SS + "c"):
            total_cells += 1
            if total_cells > MAX_CELLS:
                raise _limit("Selected sheet contains too many cells.")
            coord = CELL.fullmatch(cell.get("r") or "")
            if coord is None or int(coord[2]) != row_no:
                raise _bad("A cell coordinate does not match its row.")
            col = _column(coord[1])
            if col in cells:
                raise _bad("Duplicate Excel cell coordinate.")
            kind = cell.get("t", "n")
            values = cell.findall(SS + "v")
            inlines = cell.findall(SS + "is")
            if len(values) + len(inlines) > 1 or (inlines and kind != "inlineStr") or (values and kind == "inlineStr"):
                raise _bad("An Excel cell contains ambiguous value elements.")
            val = (values[0].text or "") if values else None
            if kind == "inlineStr":
                val = _values_text(inlines[0]) if inlines else None
            elif kind == "s" and val is not None:
                if not re.fullmatch(r"[0-9]{1,7}", val) or int(val) >= len(strings):
                    raise _bad("Invalid Excel shared string reference.")
                val = strings[int(val)]
            if val is not None:
                # ZIP size does not count repeated references to shared text. Charge
                # each occurrence before stripping or materializing the preview.
                remaining_text -= len(val.encode("utf-8"))
                if remaining_text < 0:
                    raise _limit("Expanded worksheet text exceeds the safe import limit.")
                val = val.strip()
            cells[col] = (val or None, kind)
        rows[row_no] = cells
    return rows


def _measurement(rows, model):
    keys = model.columns.model_dump(exclude_none=True)
    if len(set(keys.values())) != len(keys):
        raise _bad("Map each measurement field to a different Excel column.")
    header = rows.get(model.header_row, {})
    index = {}
    for field, label in keys.items():
        found = [i for i, (value, tag) in header.items() if tag in {"s", "inlineStr", "str"} and value == label]
        if len(found) != 1:
            raise _bad("Each specified header must appear exactly once on the selected row.", {"field": field})
        index[field] = found[0]
    wells = []
    unseen = {v.casefold() for v in model.undetermined_tokens}
    for number, row in sorted(rows.items()):
        if number <= model.header_row:
            continue
        data = {key: row.get(i, (None, "n")) for key, i in index.items()}
        if all(value is None for value, _ in data.values()):
            continue
        well = {}
        for name in ("well_id", "sample_id", "assay", "kind"):
            if name not in data:
                continue
            value, kind = data[name]
            if not value or kind not in {"s", "inlineStr", "str"} or len(value) > 100 or any(
                ord(char) < 32 or ord(char) == 127 for char in value
            ):
                raise _bad("Identifier and mapped role cells must contain plain Excel text.",
                           {"row": number, "field": name})
            well[name] = value
        cq, kind = data["cq"]
        if kind not in {"n", "s", "inlineStr", "str"}:
            raise _bad("Cq must be a measured number or a configured undetermined marker.", {"row": number})
        if cq is None:
            if not model.blank_cq_is_undetermined:
                raise _bad("Blank Cq requires an explicit mapping policy.", {"row": number})
            well["cq"] = None
        elif kind != "n" and cq.casefold() in unseen:
            well["cq"] = None
        elif len(cq) <= 32 and NUM.fullmatch(cq):
            value = float(cq)
            if not math.isfinite(value) or not 0 <= value <= 100:
                raise _bad("Cq must be finite and between 0 and 100.", {"row": number})
            well["cq"] = value
        else:
            raise _bad("Cq must be a measured number or a configured undetermined marker.", {"row": number})
        wells.append(well)
        if len(wells) > MAX_WELLS:
            raise _limit("The worksheet exceeds the maximum number of qPCR observations.")
    return QpcrExperiment.model_validate({**model.settings.model_dump(), "wells": wells}).model_dump(
        mode="json", exclude_none=False
    )


def convert_qpcr_xlsx(data: bytes, mapping: dict) -> dict:
    """Convert exactly one values-only .xlsx sheet with a caller-supplied semantic mapping."""
    if not isinstance(data, bytes) or not data:
        raise _bad("Provide a non-empty .xlsx file.")
    if len(data) > MAX_WORKBOOK_BYTES:
        raise _limit("Input .xlsx exceeds 8 MiB.")
    try:
        model = QpcrXlsxMapping.model_validate(mapping)
    except ValidationError as exc:
        raise _bad("Invalid worksheet or experiment mapping.", {
            "fields": [list(e["loc"]) for e in exc.errors(include_input=False)[:12]]
        }) from None
    try:
        with _open(data) as archive:
            parts = _catalog(archive)
            measurement = _measurement(_read_table(archive, parts, model.sheet), model)
    except ValidationError as exc:
        raise _bad("Worksheet observations do not form a valid qPCR experiment.", {
            "fields": [list(e["loc"]) for e in exc.errors(include_input=False)[:12]]
        }) from None
    except (ET.ParseError, UnicodeError, zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError,
            struct.error, OverflowError, BufferError):
        raise _bad("Could not read bounded values from this .xlsx workbook.") from None
    mapping_snapshot = model.model_dump(mode="json")
    return {"measurement": measurement, "provenance": {
        "format": "openmollab.qpcr-xlsx/v1", "source_sha256": sha256(data), "source_bytes": len(data),
        "sheet": model.sheet, "header_row": model.header_row,
        "mapping_schema_version": 1, "mapping": mapping_snapshot,
        "mapping_sha256": sha256(canonical(mapping_snapshot)),
        "measurement_sha256": sha256(canonical(measurement)), "well_count": len(measurement["wells"]),
    }}


def _col_letter(col_index: int) -> str:
    letters = []
    n = col_index
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


def _visible_sheets(metadata) -> list[tuple[str, str]]:
    sheets_el, rels = metadata
    visible: list[tuple[str, str]] = []
    for node in sheets_el:
        if node.tag != SS + "sheet" or node.get("state", "visible") != "visible":
            continue
        name = node.get("name", "")
        kind, target = rels.get(node.get(R + "id"), ("", ""))
        path = posixpath.normpath(target.lstrip("/") if target.startswith("/") else "xl/" + target)
        if kind == R.strip("{}") + "/worksheet" and re.fullmatch(r"xl/worksheets/[^/]+\.xml", path) and ".." not in target.split("/"):
            visible.append((name, path))
    if not visible:
        raise _bad("Workbook has no supported visible worksheets.")
    return visible


def _guess_header_hints(headers: list[str]) -> dict[str, str | None]:
    hints: dict[str, str | None] = {"well_id": None, "sample_id": None, "assay": None, "cq": None, "kind": None}
    patterns = {
        "well_id": ("well", "position", "pos", "孔"),
        "sample_id": ("sample", "specimen", "生物", "样本"),
        "assay": ("target", "assay", "gene", "detector", "基因", "测定"),
        "cq": ("cq", "ct", "cp", "cycle", "循环"),
        "kind": ("role", "task", "kind", "type", "角色", "类型", "对照"),
    }
    used: set[str] = set()
    for field, keywords in patterns.items():
        for hdr in headers:
            if hdr in used:
                continue
            low = hdr.casefold()
            if any(k == low or k in low for k in keywords):
                hints[field] = hdr
                used.add(hdr)
                break
    return hints


def preview_qpcr_xlsx(
    data: bytes,
    *,
    sheet: str | None = None,
    header_row: int | None = None,
    max_rows: int = 15,
) -> dict:
    """Safely preview sheets, headers, and first 15 rows of a values-only .xlsx for interactive visual mapping."""
    if not isinstance(data, bytes) or not data:
        raise _bad("Provide a non-empty .xlsx file.")
    if len(data) > MAX_WORKBOOK_BYTES:
        raise _limit("Input .xlsx exceeds 8 MiB.")
    if header_row is not None and (not isinstance(header_row, int) or isinstance(header_row, bool) or header_row < 1 or header_row > MAX_SHEET_ROWS):
        raise _bad("Header row must be a positive row number within sheet limits.")
    max_rows = max(1, min(max_rows, 50))
    try:
        with _open(data) as archive:
            parts = _catalog(archive)
            metadata = _workbook_metadata(archive, parts)
            visible = _visible_sheets(metadata)
            sheet_names = [name for name, _ in visible]
            chosen_name = sheet if sheet is not None else sheet_names[0]
            if chosen_name not in sheet_names:
                raise _bad("Selected worksheet was not found.")
            # Reuse already validated package metadata; never skip selected-sheet/formula checks.
            rows = _read_table(archive, parts, chosen_name, metadata)
    except (ET.ParseError, UnicodeError, zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError,
            struct.error, OverflowError, BufferError):
        raise _bad("Could not read bounded values from this .xlsx workbook.") from None

    sorted_row_nums = sorted(rows)
    # Score candidate rows in the first 120 rows by qPCR semantic header matches so multi-column
    # instrument metadata blocks (Bio-Rad CFX, ABI QuantStudio, Roche LightCycler) do not fool detection.
    suggested_hdr = sorted_row_nums[0] if sorted_row_nums else 1
    fallback_hdr: int | None = None
    best_hdr_rank = (0, 0, 0)
    for rno in sorted_row_nums[:120]:
        text_cells = [val for val, kind in rows[rno].values() if val and kind in {"s", "inlineStr", "str"}]
        if fallback_hdr is None and len(text_cells) >= 3:
            fallback_hdr = rno
        if len(text_cells) < 2:
            continue
        row_hints = _guess_header_hints(text_cells)
        matched = sum(v is not None for v in row_hints.values())
        core_bonus = int(row_hints["cq"] is not None) + int(row_hints["well_id"] is not None)
        rank = (matched, core_bonus, len(text_cells))
        if matched >= 2 and rank > best_hdr_rank:
            best_hdr_rank = rank
            suggested_hdr = rno
    if best_hdr_rank[0] < 2 and fallback_hdr is not None:
        suggested_hdr = fallback_hdr
    effective_hdr = header_row if header_row is not None else suggested_hdr

    # Anchor preview rows around effective_hdr when metadata rows push the header past the initial window.
    preview_nums = sorted_row_nums[:max_rows]
    if sorted_row_nums:
        hdr_idx = next((idx for idx, rno in enumerate(sorted_row_nums) if rno >= effective_hdr), len(sorted_row_nums) - 1)
        if effective_hdr not in preview_nums or hdr_idx + 3 > len(preview_nums):
            start_idx = max(0, hdr_idx - min(2, max_rows - 1))
            preview_nums = sorted_row_nums[start_idx : start_idx + max_rows]
    col_indices = sorted({c for rno in (*preview_nums, effective_hdr) for c in rows.get(rno, {})})
    if len(preview_nums) * len(col_indices) > MAX_CELLS:
        raise _limit("The rectangular worksheet preview exceeds the cell limit.")
    header_cells = rows.get(effective_hdr, {})
    columns = []
    text_headers: list[str] = []
    for c_idx in col_indices:
        val, kind = header_cells.get(c_idx, (None, "n"))
        is_text = bool(val and kind in {"s", "inlineStr", "str"})
        if is_text and val not in text_headers:
            text_headers.append(val)
        columns.append({
            "col_index": c_idx,
            "col_letter": _col_letter(c_idx),
            "header": val or "",
            "is_text_header": is_text,
        })

    hints = _guess_header_hints(text_headers)
    # Collect distinct sample & assay values from the first 250 data rows under the hinted columns
    hdr_to_col = {col["header"]: col["col_index"] for col in columns if col["is_text_header"]}
    sample_col = hdr_to_col.get(hints["sample_id"] or "")
    assay_col = hdr_to_col.get(hints["assay"] or "")
    samples_seen: list[str] = []
    assays_seen: list[str] = []
    for rno in sorted_row_nums:
        if rno <= effective_hdr:
            continue
        if sample_col and len(samples_seen) < 100:
            v, _ = rows[rno].get(sample_col, (None, "n"))
            if v and v not in samples_seen:
                samples_seen.append(v)
        if assay_col and len(assays_seen) < 100:
            v, _ = rows[rno].get(assay_col, (None, "n"))
            if v and v not in assays_seen:
                assays_seen.append(v)

    preview_rows = []
    for rno in preview_nums:
        row_cells = rows[rno]
        preview_rows.append({
            "row_number": rno,
            "cells": [
                {"col_letter": _col_letter(c_idx), "value": (row_cells.get(c_idx, (None, "n"))[0] or "")}
                for c_idx in col_indices
            ],
        })

    return {
        "source_sha256": sha256(data),
        "sheets": sheet_names,
        "selected_sheet": chosen_name,
        "total_rows": len(sorted_row_nums),
        "suggested_header_row": suggested_hdr,
        "header_row": effective_hdr,
        "columns": columns,
        "headers": text_headers,
        "mapping_hints": hints,
        "sample_values_preview": samples_seen,
        "assay_values_preview": assays_seen,
        "rows": preview_rows,
    }


@router.post("/conversions/excel-preview")
async def api_excel_preview(
    file: Annotated[UploadFile, File(description="Values-only .xlsx workbook.")],
    sheet: Annotated[str | None, Form()] = None,
    header_row: Annotated[int | None, Form(ge=1, le=MAX_SHEET_ROWS)] = None,
    max_rows: Annotated[int, Form(ge=1, le=50)] = 15,
):
    raw = await file.read(MAX_WORKBOOK_BYTES + 1)
    return await run_in_threadpool(preview_qpcr_xlsx, raw, sheet=sheet, header_row=header_row, max_rows=max_rows)


@router.post("/conversions/excel-convert")
async def api_excel_convert(
    file: Annotated[UploadFile, File(description="Values-only .xlsx workbook.")],
    mapping_json: Annotated[str, Form(description="JSON object matching QpcrXlsxMapping.")],
):
    raw = await file.read(MAX_WORKBOOK_BYTES + 1)
    try:
        mapping = json.loads(mapping_json)
    except json.JSONDecodeError as exc:
        raise _bad("Invalid mapping JSON.") from exc
    return await run_in_threadpool(convert_qpcr_xlsx, raw, mapping)


@router.post("/conversions/rdml-preview")
async def api_rdml_preview(
    file: Annotated[UploadFile, File(description="RDML 1.2–1.4 XML or ZIP file.")],
):
    raw = await file.read(lab_instruments.MAX_SOURCE + 1)
    try:
        return await run_in_threadpool(lab_instruments.inspect_rdml, raw)
    except ValueError as exc:
        raise ApiError(422, "INVALID_RDML", str(exc)) from None


@router.post("/conversions/rdml-convert")
async def api_rdml_convert(
    file: Annotated[UploadFile, File(description="RDML 1.2–1.4 XML or ZIP file.")],
    experiment: Annotated[str, Form()],
    run: Annotated[str, Form()],
    reference_assay: Annotated[str, Form()],
    calibrator_sample_id: Annotated[str, Form()],
):
    raw = await file.read(lab_instruments.MAX_SOURCE + 1)
    try:
        return await run_in_threadpool(
            lab_instruments.convert_rdml,
            raw,
            experiment=experiment,
            run=run,
            reference_assay=reference_assay,
            calibrator_sample_id=calibrator_sample_id,
        )
    except ValueError as exc:
        raise ApiError(422, "INVALID_RDML", str(exc)) from None
