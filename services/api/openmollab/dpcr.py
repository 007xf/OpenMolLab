"""Per-reaction digital PCR quantification from measured RDML 1.3/1.4 counts."""

from __future__ import annotations

import io
import math
import re
import stat
import struct
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any, NoReturn
from xml.etree.ElementTree import Element
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as ZlibError

from . import lab_instruments
from .storage import ApiError, sha256

VERSION = "dpcr_rdml_partition_v1"
ALGORITHM = "poisson_occupancy"
NS = lab_instruments.NS
MAX_BYTES = 8 * 1024 * 1024
MAX_ENDPOINT_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 40 * 1024 * 1024
MAX_MEMBERS = 3073
MAX_WELLS = MAX_MEMBERS - 1
MAX_COUNT = (1 << 31) - 1
CONFIDENCE = 0.95
ROLES = {
    "unkn": "sample",
    "ntc": "no_template_control",
    "nac": "no_amplification_control",
    "ntp": "no_target_control",
    "nrt": "no_rt_control",
    "pos": "positive_control",
    "std": "standard",
    "opt": "optical_calibrator",
}
NEGATIVE_CONTROLS = {"ntc", "nac", "ntp", "nrt"}
_SCORES = {"p": "pos", "n": "neg", "u": "undef", "e": "excl"}


def _invalid(message: str) -> NoReturn:
    raise ApiError(422, "INVALID_DPCR_INPUT", message)


def _text_id(value: str) -> str:
    if (not value or len(value) > 100 or value != value.strip()
            or any(unicodedata.category(c).startswith("C") for c in value)):
        _invalid("RDML identifiers must be non-empty printable labels no longer than 100 characters.")
    return value


def _element(parent: Element, key: str, *, optional: bool = False) -> Element | None:
    found = parent.findall(NS + key)
    if len(found) > 1 or (not found and not optional):
        _invalid(f"RDML dPCR requires exactly one {key} element.")
    return found[0] if found else None


def _required(parent: Element, key: str) -> Element:
    found = _element(parent, key)
    assert found is not None
    return found


def _number(value: str, field: str) -> float:
    value = value.strip()
    if len(value) > 64 or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value):
        _invalid(f"RDML {field} must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        _invalid(f"RDML {field} must be a finite number.")
    return num


def _count(data: Element, field: str, *, optional: bool = False) -> int:
    found = _element(data, field, optional=optional)
    if found is None:
        return 0
    value = (found.text or "").strip()
    if not re.fullmatch(r"\+?[0-9]{1,64}", value) or int(value) > MAX_COUNT:
        _invalid(f"RDML {field} must be a non-negative 32-bit integer.")
    return int(value)


def _basename(name: str) -> str:
    if (not name or len(name) > 200 or name.startswith(".") or name != name.strip()
            or any(c in "/\\:" or unicodedata.category(c).startswith("C") for c in name)):
        _invalid("RDML endpoint filenames must be plain basenames.")
    return name


def _member_count(raw: bytes) -> int:
    # Check the end record and reject multi-disk/ZIP64/non-canonical packages.
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65_557))
    if not 0 <= end <= len(raw) - 22:
        _invalid("Incomplete dPCR RDML ZIP.")
    _, disk, first_disk, here, all_items, size, start, comment = struct.unpack_from("<4s4H2IH", raw, end)
    if (disk or first_disk or here != all_items or not 1 <= all_items <= MAX_MEMBERS
            or start + size != end or end + 22 + comment != len(raw)):
        _invalid("Unsupported dPCR RDML ZIP directory.")
    return all_items


def _members(zf: ZipFile, count: int) -> tuple[ZipInfo, dict[str, ZipInfo]]:
    infos = zf.infolist()
    if len(infos) != count:
        _invalid("dPCR RDML ZIP entry count does not match its directory.")
    xml = []
    tables = {}
    expanded = 0
    for member in infos:
        name = member.orig_filename
        mode = stat.S_IFMT(member.external_attr >> 16)
        if name == "partitions/" and member.is_dir() and mode in {0, stat.S_IFDIR} and member.file_size == 0:
            continue
        if (mode not in {0, stat.S_IFREG} or member.flag_bits & 1
                or member.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                or not 0 < member.file_size <= MAX_ENDPOINT_BYTES):
            _invalid("dPCR RDML ZIP members must be unencrypted, bounded regular files.")
        expanded += member.file_size
        if expanded > MAX_EXPANDED_BYTES:
            _invalid("Expanded dPCR RDML ZIP exceeds its size limit.")
        if name.startswith("partitions/"):
            basename = _basename(name.removeprefix("partitions/"))
            if basename in tables:
                _invalid("Duplicate dPCR endpoint table.")
            tables[basename] = member
        elif _basename(name).lower().endswith(".xml") and member.file_size <= MAX_BYTES:
            xml.append(member)
        else:
            _invalid("dPCR RDML ZIP must contain a root XML document and optional partitions/ tables.")
    if len(xml) != 1:
        _invalid("dPCR RDML ZIP requires one root XML document.")
    return xml[0], tables


def _read_member(zf: ZipFile, member: ZipInfo) -> bytes:
    with zf.open(member) as f:
        content = f.read(member.file_size + 1)
    if len(content) != member.file_size:
        _invalid("dPCR RDML ZIP member size does not match its directory.")
    return content


def _scores(raw: bytes, assay: str) -> Counter[str]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        _invalid("RDML endpoint table must be UTF-8.")
    with io.StringIO(text, newline=None) as stream:
        cols = stream.readline().rstrip("\n").split("\t")
        targets = cols[::2]
        if (len(cols) == 0 or len(cols) > 128 or len(cols) % 2
                or targets != cols[1::2] or len(targets) != len(set(targets)) or assay not in targets):
            _invalid("RDML endpoint table requires one fluorescence/score column pair for the selected target.")
        offset = 2 * targets.index(assay)
        counts: Counter[str] = Counter()
        for line in stream:
            cells = line.rstrip("\n").split("\t")
            if len(cells) != len(cols) or cells[offset + 1] not in _SCORES:
                _invalid("RDML endpoint rows require fluorescence and a p/n/u/e score for the selected target.")
            _number(cells[offset], "endpoint fluorescence")
            counts[_SCORES[cells[offset + 1]]] += 1
    return counts


def _role(sample: Element, assay: str) -> str | None:
    sample_types = [entry for entry in sample.findall(NS + "type") if entry.get("targetId") in {None, assay}]
    specific = [entry for entry in sample_types if entry.get("targetId") == assay]
    chosen = specific or sample_types
    if not chosen:
        return None
    if len(chosen) > 1 or (role := (chosen[0].text or "").strip()) not in ROLES:
        _invalid("RDML sample role is conflicting or unsupported for the selected target.")
    return role


def _pick(options: list[str], chosen: str | None, key: str) -> str:
    if chosen is None and len(options) == 1:
        return options[0]
    if chosen is not None and chosen in options:
        return chosen
    detail = ", ".join(repr(x) for x in options[:10])
    _invalid(f"Select an exact dPCR {key} from this RDML file. Available: {detail or 'none'}.")


@dataclass(frozen=True)
class PartitionWell:
    reaction_id: str
    sample_id: str
    role: str | None
    volume_nl: float
    counts: dict[str, int]
    excluded_reason: str | None
    note: str | None
    reported_concentration: float | None
    table: str | None
    table_sha256: str | None


def _bound_text(value: str | None) -> str | None:
    return None if value is None else value[:2000]


def _occupancy(fraction: float) -> float | None:
    return -math.log1p(-fraction) if fraction < 1.0 else None


def _quantify(well: PartitionWell) -> dict[str, Any]:
    from scipy.special import betaincinv

    pos = well.counts["pos"]
    neg = well.counts["neg"]
    total = pos + neg
    qc: list[str] = []
    result: dict[str, Any] = {
        "reaction_id": well.reaction_id,
        "sample_id": well.sample_id,
        "rdml_sample_type": well.role,
        "role": ROLES.get(well.role or "", "unspecified"),
        "partition_volume_nl": well.volume_nl,
        "positive_partitions": pos,
        "negative_partitions": neg,
        "undefined_partitions": well.counts["undef"],
        "excluded_partitions": well.counts["excl"],
        "counted_partitions": total,
        "reported_partitions": sum(well.counts.values()),
        "classification_source": "verified_endpoint_scores" if well.table else "rdml_counts",
        "endpoint_table": well.table,
        "endpoint_table_sha256": well.table_sha256,
        "instrument_reported_copies_per_ul_reaction": well.reported_concentration,
        "excluded_reason": well.excluded_reason,
        "note": well.note,
        "positive_fraction": pos / total if total else None,
        "lambda_copies_per_partition": None,
        "lambda_95ci": None,
        "copies_per_ul_reaction": None,
        "copies_per_ul_reaction_95ci": None,
        "effective_measured_volume_ul": (total * well.volume_nl) / 1000 if total else None,
        "warnings": qc,
    }
    if well.excluded_reason is not None:
        return {**result, "status": "excluded_by_source"}
    if well.role == "opt":
        return {**result, "status": "optical_calibrator"}
    if well.role is None:
        qc.append("SAMPLE_ROLE_UNSPECIFIED")
    if well.counts["undef"] or well.counts["excl"]:
        qc.append("UNDEFINED_OR_EXCLUDED_PARTITIONS_OMITTED")
    if not total:
        qc.append("NO_CLASSIFIED_PARTITIONS")
        return {**result, "status": "not_quantifiable"}
    if well.role in NEGATIVE_CONTROLS and pos:
        qc.append("NEGATIVE_CONTROL_HAS_POSITIVE_PARTITIONS")
    if well.role == "pos" and not pos:
        qc.append("POSITIVE_CONTROL_HAS_NO_POSITIVE_PARTITIONS")
    if not neg:
        qc.append("ALL_CLASSIFIED_PARTITIONS_POSITIVE")
    if not pos and well.role not in NEGATIVE_CONTROLS:
        qc.append("ZERO_POSITIVE_PARTITIONS_IS_NOT_A_DETECTION_LIMIT")

    alpha = (1.0 - CONFIDENCE) / 2.0
    low_mu = _occupancy(float(betaincinv(pos, neg + 1, alpha))) if pos else 0.0
    # Invert the negative fraction for the upper occupancy bound to preserve
    # precision for near-saturated counts, where the positive bound is near 1.
    upper_q = float(betaincinv(neg, pos + 1, alpha)) if neg else 0.0
    high_mu = -math.log(upper_q) if upper_q > 0 else None
    estimate = (-math.log(neg / total) if pos > neg else _occupancy(pos / total)) if neg else None

    factor = 1000 / well.volume_nl
    assert low_mu is not None
    return {
        **result,
        "status": "saturated" if not neg else "zero_positive_partitions" if not pos else "quantified",
        "lambda_copies_per_partition": estimate,
        "lambda_95ci": [low_mu, high_mu],
        "copies_per_ul_reaction": estimate * factor if estimate is not None else None,
        "copies_per_ul_reaction_95ci": [low_mu * factor, high_mu * factor if high_mu is not None else None],
    }


def _read_well(
    reaction: Element,
    partition: Element,
    data: Element,
    samples: dict[str, Element],
    assay: str,
    zf: ZipFile | None,
    tables: dict[str, ZipInfo],
    used_tables: set[str],
) -> PartitionWell:
    rid = str(int(reaction.attrib["id"]))
    sample_id = _text_id(_required(reaction, "sample").get("id", ""))
    if sample_id not in samples:
        _invalid("RDML reaction references an undeclared sample.")
    volume = _number(_required(partition, "volume").text or "", "partition volume (nL)")
    if not 1e-45 <= volume <= 3.4028234663852886e38:
        _invalid("RDML partition volume must be positive and representable as an xs:float.")
    counts = {field: _count(data, field, optional=field in {"undef", "excl"})
              for field in ("pos", "neg", "undef", "excl")}
    excluded = _element(data, "excluded", optional=True)
    note = _element(data, "note", optional=True)
    declared = _element(data, "conc", optional=True)
    concentration = None if declared is None else _number(declared.text or "", "reported concentration")
    if concentration is not None and concentration < 0:
        _invalid("RDML reported concentration must be non-negative.")
    table = _element(partition, "endPtTable", optional=True)
    path = table_hash = None
    if table is not None:
        path = _basename(table.text or "")
        if zf is None or path not in tables:
            _invalid("The referenced RDML endpoint table is missing from the partitions/ ZIP folder.")
        if path in used_tables:
            _invalid("The same endpoint table cannot represent multiple selected reactions.")
        used_tables.add(path)
        content = _read_member(zf, tables[path])
        counts_from_table = _scores(content, assay)
        if any(counts_from_table[k] != v for k, v in counts.items()):
            _invalid("RDML endpoint partition scores do not match the XML counts for the selected target.")
        table_hash = sha256(content)
    return PartitionWell(
        rid, sample_id, _role(samples[sample_id], assay), volume, counts,
        _bound_text(excluded.text or "") if excluded is not None else None,
        _bound_text(note.text) if note is not None else None, concentration, path, table_hash,
    )


def _select_assay(run: Element, targets: set[str], chosen: str | None) -> tuple[str, list[tuple[Element, Element, Element]]]:
    options: dict[str, list[tuple[Element, Element, Element]]] = {}
    reactions: set[int] = set()
    for reaction in run.findall(NS + "react"):
        partition = _element(reaction, "partitions", optional=True)
        if partition is None:
            continue
        rid = reaction.get("id", "")
        if not re.fullmatch(r"\+?[0-9]{1,64}", rid) or not 0 < int(rid) <= MAX_COUNT or int(rid) in reactions:
            _invalid("RDML dPCR reaction IDs must be distinct positive integers.")
        reactions.add(int(rid))
        if len(reactions) > MAX_WELLS:
            _invalid(f"Select an RDML run with at most {MAX_WELLS} dPCR wells.")
        items = partition.findall(NS + "data")
        if not items:
            _invalid("Each dPCR well requires classified partition counts.")
        seen = set()
        for data in items:
            assay = _text_id(_required(data, "tar").get("id", ""))
            if assay in seen or assay not in targets:
                _invalid("RDML partition data references a duplicate or undeclared target in a well.")
            seen.add(assay)
            options.setdefault(assay, []).append((reaction, partition, data))
    assay = _pick(list(options), chosen, "assay")
    return assay, options[assay]


def _index_nodes(parent: Element, tag: str) -> dict[str, Element]:
    indexed = {}
    for element in parent.findall(NS + tag):
        name = _text_id(element.get("id", ""))
        if name in indexed:
            _invalid(f"Duplicate RDML {tag} identifier.")
        indexed[name] = element
    return indexed


def _analyze_xml(
    xml: bytes,
    experiment: str | None,
    run: str | None,
    assay: str | None,
    zf: ZipFile | None = None,
    tables: dict[str, ZipInfo] | None = None,
) -> dict[str, Any]:
    manifest = lab_instruments.list_rdml(xml)
    if manifest["version"] not in {"1.3", "1.4"}:
        _invalid("Digital PCR partition analysis requires RDML 1.3 or 1.4.")
    experiments = {row["id"]: row["runs"] for row in manifest["experiments"]}
    experiment = _pick(list(experiments), experiment, "experiment")
    run = _pick([r["id"] for r in experiments[experiment]], run, "run")
    document, selected = lab_instruments.select_run(xml, experiment, run)
    sample_nodes = _index_nodes(document, "sample")
    target_nodes = _index_nodes(document, "target")
    assay, rows = _select_assay(selected, set(target_nodes), assay)
    used_tables: set[str] = set()
    wells = [
        _quantify(_read_well(reaction, partition, data, sample_nodes, assay, zf, tables or {}, used_tables))
        for reaction, partition, data in rows
    ]
    counts = Counter(well["status"] for well in wells)
    warnings = []
    if not any(well["rdml_sample_type"] in NEGATIVE_CONTROLS and well["status"] != "excluded_by_source"
               and well["counted_partitions"] for well in wells):
        warnings.append("NO_EVALUABLE_NEGATIVE_CONTROL_IN_SELECTED_ASSAY")
    if any(well["warnings"] for well in wells):
        warnings.append("SEE_REACTION_WARNINGS")
    if counts.get("saturated", 0) or counts.get("not_quantifiable", 0):
        warnings.append("ONE_OR_MORE_REACTIONS_HAVE_NO_FINITE_ESTIMATE")
    finite = counts.get("quantified", 0) + counts.get("zero_positive_partitions", 0)
    status = ("quantified_with_warnings" if warnings else "quantified") if finite else "not_quantifiable"
    return {
        "analysis_version": VERSION,
        "algorithm": ALGORITHM,
        "input_media_type": "application/zip" if zf else "application/xml",
        "rdml_version": manifest["version"],
        "experiment": experiment,
        "run": run,
        "assay": assay,
        "status": status,
        "validation": "not_assessed",
        "confidence_level": CONFIDENCE,
        "interval_method": "equal-tailed Clopper-Pearson transformed by Poisson occupancy",
        "concentration_unit": "copies/µL reaction mix",
        "classified_well_count": len(wells),
        "well_status_counts": dict(counts),
        "warnings": warnings,
        "wells": wells,
        "limitations": [
            "Partitions are classified by the source. This analysis does not estimate or change fluorescence thresholds.",
            "Undefined, excluded and unmeasured partitions do not enter the denominator.",
            ("Intervals cover partition-counting uncertainty only. They do not include errors in partition volume, "
             "pipetting or sample preparation, and do not establish detection or quantification limits."),
            "Values are per reaction mix. No replicate pooling, dilution correction or control-subtraction is applied.",
        ],
    }


def analyze(
    raw: bytes, *, experiment: str | None = None, run: str | None = None, assay: str | None = None,
) -> dict[str, Any]:
    """Calculate per-reaction Poisson occupancy and copies/µL from RDML classifications."""
    if not raw or len(raw) > MAX_BYTES:
        _invalid("dPCR input must be 1 byte to 8 MiB.")
    try:
        if raw.startswith(b"PK\x03\x04"):
            count = _member_count(raw)
            with ZipFile(io.BytesIO(raw)) as zf:
                xml_member, tables = _members(zf, count)
                result = _analyze_xml(_read_member(zf, xml_member), experiment, run, assay, zf, tables)
        else:
            result = _analyze_xml(raw, experiment, run, assay)
    except (BadZipFile, struct.error, ZlibError, EOFError, NotImplementedError):
        _invalid("Invalid dPCR RDML ZIP.")
    except ValueError as exc:
        _invalid(str(exc))
    result["source_sha256"] = sha256(raw)
    return result
