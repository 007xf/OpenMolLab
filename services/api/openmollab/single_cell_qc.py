"""Import sparse Matrix Market counts and compute unfiltered single-cell QC."""
from __future__ import annotations

import gzip
import io
import re
import stat
import struct
import zipfile
from array import array
from collections import Counter
from hashlib import sha256
from pathlib import PurePosixPath
from statistics import median
from typing import TYPE_CHECKING
from zlib import error as ZlibError

from .storage import ApiError

if TYPE_CHECKING:
    from scipy.sparse import csr_matrix

VERSION = "single_cell_matrix_qc_v1"
MAX_BYTES = 32 * 1024 * 1024
MAX_UNCOMPRESSED = 64 * 1024 * 1024
MAX_AXIS = 50_000
MAX_ENTRIES = 2_000_000
MAX_COUNT = 2**31 - 1


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_SINGLE_CELL_MATRIX", message)


def decompress(raw: bytes, role: str) -> bytes:
    if not raw.startswith(b"\x1f\x8b"):
        return raw
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            data = stream.read(MAX_UNCOMPRESSED + 1)
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid(f"The {role} gzip file is corrupt or truncated.") from None
    if len(data) > MAX_UNCOMPRESSED:
        raise ApiError(413, "MATRIX_EXPANSION_LIMIT", f"The expanded {role} exceeds 64 MiB.")
    return data


def bundle(matrix: bytes, features: bytes | None, barcodes: bytes | None) -> bytes:
    """Deterministically preserve a local matrix and each supplied sidecar in a flat ZIP."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in (("matrix.mtx", matrix), ("features.tsv", features), ("barcodes.tsv", barcodes)):
            if data is None:
                continue
            if data.startswith(b"\x1f\x8b"):
                name += ".gz"
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    return out.getvalue()


def _bundle_members(raw: bytes) -> dict[str, tuple[str, bytes]]:
    names = {"matrix.mtx": "matrix", "features.tsv": "features", "genes.tsv": "features", "barcodes.tsv": "barcodes"}
    members: dict[str, tuple[str, bytes]] = {}
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if end < 0 or len(raw) - end < 22:
        raise invalid("Incomplete matrix ZIP.")
    _, disk_no, first_disk, disk_count, total_items, directory_size, offset, comment = struct.unpack_from(
        "<4s4H2IH", raw, end
    )
    if (disk_no or first_disk or not 1 <= total_items <= 4 or disk_count != total_items
            or offset + directory_size != end or end + 22 + comment != len(raw)):
        raise invalid("Use a ZIP containing the matrix, feature labels, and barcode labels.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as container:
            parts = container.infolist()
            if len(parts) != total_items:
                raise invalid("The matrix ZIP directory is inconsistent.")
            parents: set[str] = set()
            total = 0
            for member in parts:
                path = PurePosixPath(member.orig_filename)
                mode = stat.S_IFMT(member.external_attr >> 16)
                if (path.is_absolute() or len(path.parts) > 2 or ".." in path.parts or len(path.name) > 100
                        or any(c in member.orig_filename for c in ("\\", "\x00"))):
                    raise invalid("Use a matrix ZIP with regular files at its root or in one folder.")
                if member.is_dir() and mode in {0, stat.S_IFDIR}:
                    if len(path.parts) != 1:
                        raise invalid("The matrix ZIP directory is inconsistent.")
                    continue
                role = names.get(path.name.removesuffix(".gz"))
                if (not role or role in members or member.flag_bits & 1 or mode not in {0, stat.S_IFREG}
                        or member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}):
                    raise invalid("Use one unambiguous set of matrix files and sidecars.")
                total += member.file_size
                if not member.file_size or total > MAX_UNCOMPRESSED:
                    raise ApiError(413, "MATRIX_EXPANSION_LIMIT", "ZIP members exceed the 64 MiB expansion limit.")
                parents.add(str(path.parent))
                with container.open(member) as stream:
                    data = stream.read(member.file_size + 1)
                if len(data) != member.file_size:
                    raise invalid("The matrix ZIP member size is inconsistent.")
                members[role] = (path.name, data)
            if "matrix" not in members or len(parents) != 1:
                raise invalid("Keep the matrix and its sidecars in the same ZIP folder.")
    except (zipfile.BadZipFile, ZlibError, NotImplementedError, RuntimeError):
        raise invalid("The matrix ZIP is corrupt or unsupported.") from None
    return members


def _labels(raw: bytes | None, total: int, role: str) -> list[list[str]] | None:
    if raw is None:
        return None
    try:
        stream = io.BytesIO(raw)
        out: list[list[str]] = []
        seen: set[str] = set()
        for line in stream:
            cols = line.decode("utf-8").rstrip("\r\n").split("\t")
            if (len(cols) not in ({1} if role == "barcode" else {1, 2, 3}) or any(
                not s or s != s.strip() or len(s) > 160 or not s.isprintable() for s in cols
            )):
                raise invalid(f"Invalid {role} annotation at row {len(out)+1}.")
            if cols[0] in seen:
                raise invalid(f"Duplicate {role} identifier at row {len(out)+1}.")
            seen.add(cols[0])
            out.append(cols)
            if len(out) > total:
                break
    except UnicodeError:
        raise invalid(f"The {role} annotations must be UTF-8 TSV.") from None
    if len(out) != total:
        raise invalid(f"The number of {role} labels disagrees with matrix dimensions.")
    return out


def _numbers(line: bytes, fields: int) -> tuple[int, ...]:
    tokens = line.split()
    if len(tokens) != fields or any(len(x) > 12 or not re.fullmatch(rb"[0-9]+", x) for x in tokens):
        raise invalid("Expected nonnegative integer Matrix Market coordinates and counts.")
    return tuple(int(token) for token in tokens)


def _rows(stream: io.BytesIO):
    for row in stream:
        if len(row) > 65536:
            raise invalid("The matrix has a line above 64 KiB.")
        data = row.strip()
        if data and not data.startswith(b"%"):
            yield data


def analyze(raw: bytes, *, features: bytes | None = None, barcodes: bytes | None = None,
            orientation: str = "features_by_cells", mitochondrial_prefix: str | None = None) -> dict:
    return _analyze(raw, features=features, barcodes=barcodes, orientation=orientation,
                    mitochondrial_prefix=mitochondrial_prefix)


def analyze_with_counts(raw: bytes, *, features: bytes | None = None, barcodes: bytes | None = None,
                        orientation: str = "features_by_cells",
                        mitochondrial_prefix: str | None = None) -> tuple[dict, csr_matrix]:
    """Validate once and return QC alongside sparse integer counts in cells × features order."""
    import numpy as np
    from scipy.sparse import csr_matrix

    coordinates = (array("i"), array("i"), array("i"))
    result = _analyze(raw, features=features, barcodes=barcodes, orientation=orientation,
                      mitochondrial_prefix=mitochondrial_prefix, coordinates=coordinates)
    rows, cols, values = (np.frombuffer(arr, dtype=np.intc) for arr in coordinates)
    summary = result["summary"]
    shape = (summary["cell_count"], summary["feature_count"])
    return result, csr_matrix((values, (rows, cols)), shape=shape, dtype=np.int64)


def _analyze(raw: bytes, *, features: bytes | None, barcodes: bytes | None,
             orientation: str, mitochondrial_prefix: str | None,
             coordinates: tuple[array, array, array] | None = None) -> dict:
    if not isinstance(orientation, str) or orientation not in {"features_by_cells", "cells_by_features"}:
        raise invalid("Choose the matrix orientation explicitly.")
    if mitochondrial_prefix is not None and (
        not isinstance(mitochondrial_prefix, str) or not 1 <= len(mitochondrial_prefix) <= 30
        or not mitochondrial_prefix.isprintable() or mitochondrial_prefix.strip() != mitochondrial_prefix
    ):
        raise invalid("Provide one nonempty mitochondrial feature prefix.")
    sources = {"matrix": ("matrix.mtx", raw)}
    if not raw or sum(len(x) for x in (raw, features, barcodes) if x is not None) > MAX_BYTES:
        raise ApiError(413, "MATRIX_INPUT_LIMIT", "Provide nonempty matrix input within the 32 MiB limit.")
    media = "text/plain"
    if raw.startswith(b"PK\x03\x04"):
        if features is not None or barcodes is not None:
            raise invalid("Supply sidecars inside the ZIP or as separate files.")
        sources = _bundle_members(raw)
        media = "application/zip"
    else:
        if raw.startswith(b"\x1f\x8b"):
            sources["matrix"] = ("matrix.mtx.gz", raw)
            media = "application/gzip"
        if features is not None:
            sources["features"] = ("features.tsv", features)
        if barcodes is not None:
            sources["barcodes"] = ("barcodes.tsv", barcodes)
    source_digests = {role: {"filename": val[0], "bytes": len(val[1]), "sha256": sha256(val[1]).hexdigest()}
                      for role, val in sources.items()}
    decoded = {role: decompress(item[1], role) for role, item in sources.items()}
    if sum(len(val) for val in decoded.values()) > MAX_UNCOMPRESSED:
        raise ApiError(413, "MATRIX_EXPANSION_LIMIT", "Expanded matrix data exceed the 64 MiB combined limit.")
    stream = io.BytesIO(decoded["matrix"])
    if stream.readline(128).lower().split() != [b"%%matrixmarket", b"matrix", b"coordinate", b"integer", b"general"]:
        raise invalid("Use a Matrix Market coordinate integer general count matrix (plain, gzip or a 10x MEX ZIP).")
    rows = iter(_rows(stream))
    dims = next(rows, None)
    if dims is None:
        raise invalid("The matrix is missing its dimensions.")
    nrows, ncols, records = _numbers(dims, 3)
    if not 1 <= nrows <= MAX_AXIS or not 1 <= ncols <= MAX_AXIS or records > MAX_ENTRIES:
        raise ApiError(413, "MATRIX_DIMENSION_LIMIT", "Use up to 50,000 labels per axis and 2,000,000 matrix entries.")
    feature_axis = orientation == "features_by_cells"
    ng, nc = (nrows, ncols) if feature_axis else (ncols, nrows)
    feature_labels = _labels(decoded.get("features"), ng, "feature")
    barcode_labels = _labels(decoded.get("barcodes"), nc, "barcode")
    if mitochondrial_prefix is not None and feature_labels is None:
        raise invalid("Mitochondrial QC requires feature labels.")
    types = [(cols[2] if len(cols) == 3 else None) for cols in feature_labels] if feature_labels else [None] * ng
    is_expression = [kind in (None, "Gene Expression") for kind in types]
    is_mito = [False] * ng
    if mitochondrial_prefix is not None and feature_labels:
        for i, cols in enumerate(feature_labels):
            symbol = cols[1] if len(cols) >= 2 else cols[0]
            is_mito[i] = is_expression[i] and symbol.casefold().startswith(mitochondrial_prefix.casefold())
    mito_features = sum(is_mito)
    counts = [0] * nc
    cell_features = [0] * nc
    expr_counts = [0] * nc
    mito_count = [0] * nc
    gene_counts = [0] * ng
    gene_cells = [0] * ng
    seen: set[int] = set()
    for idx, line in enumerate(rows, 1):
        if idx > records:
            raise invalid("Matrix has more entries than declared.")
        row, col, count = _numbers(line, 3)
        if not 1 <= row <= nrows or not 1 <= col <= ncols or count > MAX_COUNT:
            raise invalid(f"Invalid matrix indices or counts at entry {idx}.")
        g, c = (row-1, col-1) if feature_axis else (col-1, row-1)
        key = g * nc + c
        if key in seen:
            raise invalid(f"Duplicate matrix coordinates at entry {idx}.")
        seen.add(key)
        if not count:
            continue
        if coordinates is not None:
            coordinates[0].append(c)
            coordinates[1].append(g)
            coordinates[2].append(count)
        counts[c] += count
        cell_features[c] += 1
        gene_counts[g] += count
        gene_cells[g] += 1
        if is_expression[g]:
            expr_counts[c] += count
        if is_mito[g]:
            mito_count[c] += count
    if len(seen) != records:
        raise invalid("Matrix has fewer entries than declared.")
    warnings = []
    if barcode_labels is None or feature_labels is None:
        warnings.append("UNLABELED_AXES_USE_ONE_BASED_INDICES")
    if mitochondrial_prefix is not None and not mito_features:
        warnings.append("NO_MITOCHONDRIAL_FEATURES_MATCH_PREFIX")
    if not sum(counts):
        warnings.append("MATRIX_HAS_NO_POSITIVE_COUNTS")
    cells = [{"cell_index": i+1, "barcode": barcode_labels[i][0] if barcode_labels else None,
              "total_counts": counts[i], "detected_features": cell_features[i], "expression_counts": expr_counts[i],
              "mitochondrial_counts": mito_count[i] if mito_features else None,
              "mitochondrial_pct": 100 * mito_count[i] / expr_counts[i] if mito_features and expr_counts[i] else None}
             for i in range(nc)]
    feature_qc = []
    for i in range(ng):
        cols = feature_labels[i] if feature_labels else []
        feature_qc.append({"feature_index": i+1, "feature_id": cols[0] if cols else None,
                           "symbol": cols[1] if len(cols) >= 2 else None, "feature_type": types[i],
                           "total_counts": gene_counts[i], "detected_cells": gene_cells[i],
                           "is_mitochondrial": is_mito[i] if mitochondrial_prefix is not None else None})
    return {
        "analysis_version": VERSION, "input_media_type": media, "status": "qc_complete", "validation": "not_assessed",
        "source_sha256": sha256(raw).hexdigest(), "source_files": source_digests,
        "analysis_options": {"orientation": orientation, "mitochondrial_prefix": mitochondrial_prefix},
        "summary": {"cell_count": nc, "feature_count": ng, "dimensions": [nrows, ncols],
                    "entry_count": records, "nonzero_count": sum(cell_features), "total_counts": sum(counts),
                    "zero_count_cells": counts.count(0), "zero_count_features": gene_counts.count(0),
                    "median_counts_per_cell": median(counts), "median_detected_features_per_cell": median(cell_features),
                    "mitochondrial_features": mito_features if mitochondrial_prefix else None,
                    "feature_types": dict(Counter(kind or "unspecified" for kind in types))},
        "cells": cells, "features": feature_qc, "warnings": warnings,
        "limitations": ["The report summarizes supplied count-matrix columns or rows; it does not call or filter cells.",
                        "Mitochondrial counts use the specified symbol prefix; the denominator uses Gene Expression counts and untyped features."],
    }
