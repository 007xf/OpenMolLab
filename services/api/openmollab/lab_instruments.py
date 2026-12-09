"""Opt-in measured Cq subset of the RDML Consortium 1.2–1.4 XML format.

References: https://github.com/RDML-consortium/rdml-schema and
https://rdml.org/files/rdml/file_format_notes_v1_3_0_REC.txt . This does not
perform XSD validation, infer analysis settings, or decode proprietary files.
"""
from __future__ import annotations

import io
import math
import re
import stat
import struct
import unicodedata
from hashlib import sha256
from statistics import median
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile
from zlib import error as ZlibError

from pydantic import ValidationError

from .qpcr_experiment import QpcrExperiment

NS = "{http://www.rdml.org}"
VERSIONS = {"1.2", "1.3", "1.4"}
MAX_SOURCE = 8 * 1024 * 1024
MAX_ELEMENTS = 350_000
MAX_DEPTH = 32
ROLES = {"unkn": "sample", "ntc": "ntc", "nrt": "no_rt", "nac": "negative", "ntp": "negative"}
EXCLUDED = {"std", "pos", "opt"}
DIRECTIVE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _tag(name: str) -> str:
    return NS + name


def _xml_bytes(raw: bytes) -> tuple[bytes, str]:
    if not raw or len(raw) > MAX_SOURCE:
        raise ValueError("RDML source must have 1 byte to 8 MiB.")
    if not raw.startswith(b"PK\x03\x04"):
        return raw, "xml"
    # Permit only the normal one-member RDML package. Validate the central
    # directory before zipfile allocates an index (reject ZIP64/split/extra members).
    try:
        start_end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
        if not 0 <= start_end <= len(raw) - 22:
            raise ValueError("Incomplete RDML ZIP.")
        _, disk, start_disk, here, total, size, start, comment = struct.unpack_from("<4s4H2IH", raw, start_end)
        if (disk or start_disk or here != 1 or total != 1 or start + size != start_end
                or start_end + 22 + comment != len(raw) or size < 46 or raw[start:start+4] != b"PK\x01\x02"):
            raise ValueError("RDML ZIP must contain exactly one XML member.")
        sizes = struct.unpack_from("<3H", raw, start + 28)
        if 46 + sum(sizes) != size:
            raise ValueError("RDML ZIP central directory is invalid.")
        with ZipFile(io.BytesIO(raw)) as zf:
            info, = zf.infolist()
            mode = stat.S_IFMT(info.external_attr >> 16)
            member_name = info.orig_filename
            safe_xml_name = (
                bool(member_name)
                and len(member_name) <= 200
                and member_name == member_name.strip()
                and not member_name.startswith(".")
                and not any(ch in member_name for ch in "/\\:")
                and not any(unicodedata.category(ch) in {"Cc", "Cf", "Cs"} for ch in member_name)
                and member_name.lower().endswith(".xml")
            )
            if (not safe_xml_name or mode not in {0, stat.S_IFREG}
                    or info.flag_bits & 1 or info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                    or not 0 < info.file_size <= MAX_SOURCE):
                raise ValueError("RDML ZIP must contain one bounded regular root-level .xml file (e.g. rdml_data.xml).")
            with zf.open(info) as file:
                xml = file.read(MAX_SOURCE + 1)
            if len(xml) != info.file_size or len(xml) > MAX_SOURCE:
                raise ValueError("RDML XML size does not match its archive.")
    except (BadZipFile, struct.error, ZlibError, RuntimeError, OSError, EOFError, NotImplementedError) as e:
        raise ValueError("Invalid RDML ZIP.") from e
    return xml, "zip"


def _parse(raw: bytes) -> tuple[ET.Element, str]:
    binary, container = _xml_bytes(raw)
    try:
        xml = binary.decode("utf-8-sig", errors="strict")
        if DIRECTIVE.search(xml) or "\0" in xml:
            raise ValueError("RDML import does not process DTD or entity declarations.")
        depth = count = 0
        root: ET.Element | None = None
        iterator = ET.iterparse(io.StringIO(xml), events=("start", "end"))
        for event, elem in iterator:
            if event == "start":
                if root is None:
                    root = elem
                count += 1
                depth += 1
                if count > MAX_ELEMENTS or depth > MAX_DEPTH:
                    raise ValueError("RDML XML exceeds the structural limits.")
            else:
                depth -= 1
        if root is None:
            raise ValueError("Use well-formed UTF-8 RDML XML.")
    except (UnicodeDecodeError, ET.ParseError) as e:
        raise ValueError("Use well-formed UTF-8 RDML XML.") from e
    if root.tag != _tag("rdml") or root.get("version") not in VERSIONS:
        raise ValueError("Supported RDML XML versions: 1.2, 1.3, and 1.4.")
    return root, container


def _id(element: ET.Element) -> str:
    value = element.get("id", "")
    if (not 0 < len(value) <= 100 or value != value.strip()
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in value)):
        raise ValueError("RDML has a missing or unsupported identifier.")
    return value


def _index(parent: ET.Element, tag: str) -> dict[str, ET.Element]:
    entries = {}
    for node in parent.findall(_tag(tag)):
        name = _id(node)
        if name in entries:
            raise ValueError(f"RDML has duplicate {tag} identifiers.")
        entries[name] = node
    return entries


def _one(parent: ET.Element, tag: str, optional: bool = False) -> ET.Element | None:
    matches = parent.findall(_tag(tag))
    if len(matches) == 1:
        return matches[0]
    if optional and not matches:
        return None
    raise ValueError(f"RDML entry must contain one {tag} element.")


def select_run(raw: bytes, experiment: str, run: str) -> tuple[ET.Element, ET.Element]:
    """Load bounded RDML and select a run using the exact IDs in its manifest."""
    root, _ = _parse(raw)
    experiment_node = _index(root, "experiment").get(experiment)
    node = None if experiment_node is None else _index(experiment_node, "run").get(run)
    if node is None:
        raise ValueError("Select an experiment and run listed by rdml-runs.")
    return root, node


def list_rdml(raw: bytes) -> dict:
    root, container = _parse(raw)
    return {
        "format": "rdml", "version": root.get("version"), "container": container,
        "sha256": sha256(raw).hexdigest(),
        "experiments": [
            {"id": key, "runs": [
                {"id": run_id, "reactions": len(run.findall(_tag("react")))}
                for run_id, run in _index(experiment, "run").items()
            ]} for key, experiment in _index(root, "experiment").items()
        ],
    }


def _parse_pcr_format(run_el: ET.Element) -> dict:
    fmt_el = run_el.find(_tag("pcrFormat"))
    if fmt_el is None:
        return {"rows": None, "columns": None, "row_label": None, "column_label": None, "declared_plate_format": "unknown"}
    rows_el = fmt_el.find(_tag("rows"))
    cols_el = fmt_el.find(_tag("columns"))
    r_lbl_el = fmt_el.find(_tag("rowLabel"))
    c_lbl_el = fmt_el.find(_tag("columnLabel"))
    rows_txt = (rows_el.text or "").strip() if rows_el is not None else ""
    cols_txt = (cols_el.text or "").strip() if cols_el is not None else ""
    rows = int(rows_txt) if rows_txt.isdigit() else None
    cols = int(cols_txt) if cols_txt.isdigit() else None
    r_lbl = (r_lbl_el.text or "").strip() if r_lbl_el is not None else None
    c_lbl = (c_lbl_el.text or "").strip() if c_lbl_el is not None else None
    if rows == 16 and cols == 24:
        pfmt = "384"
    elif rows == 8 and cols == 12:
        pfmt = "96"
    else:
        pfmt = "unknown"
    return {
        "rows": rows,
        "columns": cols,
        "row_label": r_lbl,
        "column_label": c_lbl,
        "declared_plate_format": pfmt,
    }


def _map_rdml_well_id(raw_id: str, pcr_format: dict) -> str:
    """Map numeric RDML reaction IDs (1..rows*cols) onto alphanumeric well coordinates when pcrFormat declares ABC/123."""
    cleaned = raw_id.strip()
    if re.fullmatch(r"[A-Pa-p]0?(?:[1-9]|1[0-9]|2[0-4])", cleaned):
        return f"{cleaned[0].upper()}{int(cleaned[1:])}"
    rows = pcr_format.get("rows")
    cols = pcr_format.get("columns")
    r_lbl = (pcr_format.get("row_label") or "ABC").upper()
    c_lbl = (pcr_format.get("column_label") or "123").upper()
    if cleaned.isdigit() and isinstance(rows, int) and isinstance(cols, int) and rows > 0 and cols > 0:
        idx = int(cleaned) - 1
        if 0 <= idx < rows * cols and r_lbl == "ABC" and c_lbl == "123" and rows <= 26:
            r_idx = idx // cols
            c_idx = idx % cols
            return f"{chr(ord('A') + r_idx)}{c_idx + 1}"
    return cleaned


def _estimate_sdm_cq_from_adp(data_el: ET.Element) -> float | None:
    """Deterministic second-derivative-maximum (SDM) Cq estimate from raw RDML <adp> fluorescence points."""
    pts: list[tuple[float, float]] = []
    for adp in data_el.findall(_tag("adp")):
        cyc = _number(_one(adp, "cyc", optional=True), kind="cycle")
        fl = _number(_one(adp, "fluor", optional=True), kind="fluorescence")
        if cyc is not None and fl is not None:
            pts.append((cyc, fl))
    if len(pts) < 10:
        return None
    pts.sort(key=lambda pair: pair[0])
    cycs = [p[0] for p in pts]
    fls = [p[1] for p in pts]
    # Baseline estimate from first 20% (at least 3 cycles); require clear amplification above baseline noise.
    base_n = max(3, min(8, len(fls) // 5))
    base_mean = sum(fls[:base_n]) / base_n
    base_var = sum((v - base_mean) ** 2 for v in fls[:base_n]) / max(1, base_n - 1)
    base_sd = math.sqrt(base_var)
    amplitude = max(fls) - base_mean
    if amplitude <= max(1e-6, 10.0 * base_sd, 0.05 * max(abs(base_mean), 1.0)):
        return None
    # A transient fluorescence pulse may pass the amplitude check but returns to baseline.
    tail_n = max(3, min(5, len(fls) // 10))
    if median(fls[-tail_n:]) < base_mean + 0.6 * amplitude:
        return None
    # Light 3-point moving average before discrete second derivative to suppress single-cycle sensor noise.
    sm = [
        fls[0] if i == 0 else (fls[-1] if i == len(fls) - 1 else (fls[i - 1] + 2.0 * fls[i] + fls[i + 1]) / 4.0)
        for i in range(len(fls))
    ]
    d2: list[tuple[int, float]] = []
    for i in range(2, len(sm) - 2):
        dt1 = cycs[i] - cycs[i - 1]
        dt2 = cycs[i + 1] - cycs[i]
        if dt1 <= 0 or dt2 <= 0:
            continue
        slope1 = (sm[i] - sm[i - 1]) / dt1
        slope2 = (sm[i + 1] - sm[i]) / dt2
        sec = 2.0 * (slope2 - slope1) / (dt1 + dt2)
        if sm[i] > base_mean + 0.02 * amplitude and slope2 > 0:
            d2.append((i, sec))
    if not d2:
        return None
    best_i, best_val = max(d2, key=lambda pair: pair[1])
    if best_val <= 0:
        return None
    # Only estimate an SDM when the signal also shows a subsequent slowdown.
    # A trace still accelerating at the end cannot distinguish a rise from baseline drift.
    followup_slopes = [
        (sm[i + 1] - sm[i]) / (cycs[i + 1] - cycs[i])
        for i in range(best_i, len(sm) - 2)
        if cycs[i + 1] > cycs[i]
    ]
    if len(followup_slopes) < 3 or median(followup_slopes[-3:]) >= 0.8 * max(followup_slopes):
        return None
    # Parabolic vertex refinement around best_i if neighbors exist in d2.
    d2_map = dict(d2)
    if (best_i - 1) in d2_map and (best_i + 1) in d2_map:
        y0, y1, y2 = d2_map[best_i - 1], d2_map[best_i], d2_map[best_i + 1]
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-12:
            shift = 0.5 * (y0 - y2) / denom
            if -0.5 <= shift <= 0.5:
                step = (cycs[best_i + 1] - cycs[best_i - 1]) / 2.0
                est = cycs[best_i] + shift * step
                if 0.0 <= est <= 100.0:
                    return round(est, 4)
    return round(cycs[best_i], 4) if 0.0 <= cycs[best_i] <= 100.0 else None


def inspect_rdml(raw: bytes) -> dict:
    """List RDML experiments, runs, geometry, raw signal counts, and eligible calibrator samples/assays."""
    root, container = _parse(raw)
    version = root.get("version") or ""
    samples = _index(root, "sample")
    targets = _index(root, "target")
    experiments = []
    for exp_id, experiment in _index(root, "experiment").items():
        runs = []
        for run_id, run in _index(experiment, "run").items():
            pcr_fmt = _parse_pcr_format(run)
            run_samples: set[str] = set()
            run_controls: set[str] = set()
            run_assays: set[str] = set()
            acquired_cq_count = 0
            raw_adp_points = 0
            raw_mdp_points = 0
            reactions = run.findall(_tag("react"))
            for react in reactions:
                s_node = react.find(_tag("sample"))
                sid = s_node.get("id", "") if s_node is not None else ""
                if sid not in samples:
                    continue
                for data in react.findall(_tag("data")):
                    raw_adp_points += len(data.findall(_tag("adp")))
                    raw_mdp_points += len(data.findall(_tag("mdp")))
                    t_node = data.find(_tag("tar"))
                    tid = t_node.get("id", "") if t_node is not None else ""
                    if tid not in targets:
                        continue
                    if data.find(_tag("excl")) is not None:
                        continue
                    try:
                        role = _role(samples[sid], tid, version)
                    except ValueError:
                        continue
                    if role in EXCLUDED:
                        continue
                    cq_el = data.find(_tag("cq"))
                    if cq_el is not None and (cq_el.text or "").strip() not in {"", "-1", "-1.0"}:
                        acquired_cq_count += 1
                    run_assays.add(tid)
                    if ROLES.get(role) == "sample":
                        run_samples.add(sid)
                    elif role in ROLES:
                        run_controls.add(sid)
            runs.append({
                "id": run_id,
                "reactions": len(reactions),
                "pcr_format": pcr_fmt,
                "acquired_cq_count": acquired_cq_count,
                "raw_amplification_points": raw_adp_points,
                "raw_melt_points": raw_mdp_points,
                "samples": sorted(run_samples),
                "control_samples": sorted(run_controls - run_samples),
                "assays": sorted(run_assays),
            })
        experiments.append({"id": exp_id, "runs": runs})
    return {
        "format": "rdml",
        "version": version,
        "container": container,
        "sha256": sha256(raw).hexdigest(),
        "experiments": experiments,
    }


def _number(node: ET.Element | None, *, kind: str) -> float | None:
    if node is None:
        return None
    if len(node):
        raise ValueError(f"Invalid RDML {kind}.")
    value = (node.text or "").strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", value) or len(value) > 40:
        raise ValueError(f"Invalid measured RDML {kind} value.")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Invalid measured RDML {kind} value.")
    if kind == "Cq" and number == -1:
        return None
    return number


def _role(sample: ET.Element, assay: str, version: str) -> str:
    generic, specific = [], []
    types = sample.findall(_tag("type"))
    if not types and version in {"1.3", "1.4"}:
        return "unkn"
    for typ in types:
        value = (typ.text or "unkn").strip()
        scoped_to = typ.get("targetId")
        if scoped_to is None:
            generic.append(value)
        elif scoped_to == assay:
            specific.append(value)
    values = specific or generic
    if len(values) != 1 or values[0] not in ROLES.keys() | EXCLUDED:
        raise ValueError("RDML sample role must be explicitly and unambiguously declared for the assay.")
    return values[0]


def convert_rdml(
    raw: bytes,
    *,
    experiment: str,
    run: str,
    reference_assay: str | None = None,
    reference_assays: list[str] | None = None,
    calibrator_sample_id: str,
    assume_equal_doubling: bool | None = None,
    reference_stability_confirmed: bool | None = None,
    efficiency_percent: dict[str, float] | None = None,
    qc: dict | None = None,
    biological_groups: dict[str, str] | None = None,
    control_biological_group: str | None = None,
    estimate_cq_from_raw_adp: bool = False,
) -> dict:
    if not isinstance(estimate_cq_from_raw_adp, bool):
        raise TypeError("estimate_cq_from_raw_adp must be a Boolean.")
    req_refs: list[str] = []
    if reference_assays is not None:
        if not isinstance(reference_assays, list) or not reference_assays or not all(isinstance(r, str) and r.strip() for r in reference_assays):
            raise ValueError("reference_assays must be a non-empty list of reference assay names.")
        for r in reference_assays:
            rc = r.strip()
            if rc not in req_refs:
                req_refs.append(rc)
    if reference_assay is not None and str(reference_assay).strip():
        rc = str(reference_assay).strip()
        if rc not in req_refs:
            req_refs.insert(0, rc)
    if not req_refs:
        raise ValueError("Choose an existing calibrator sample and reference assay from this run.")

    root, container = _parse(raw)
    selected = _index(root, "experiment").get(experiment)
    selected = _index(selected, "run").get(run) if selected is not None else None
    if selected is None:
        raise ValueError("Choose an experiment and run from this RDML file.")
    version = root.get("version") or ""
    pcr_fmt = _parse_pcr_format(selected)
    samples = _index(root, "sample")
    targets = _index(root, "target")
    reactions = _index(selected, "react")
    wells = []
    cq_origins = []
    excluded = missing = estimated_cq_count = 0
    raw_adp_points = raw_mdp_points = 0
    excluded_by_reason: dict[str, int] = {}
    for react_id, reaction in reactions.items():
        if reaction.find(_tag("partitions")) is not None:
            raise ValueError("The selected RDML run contains digital-PCR partitions. Use the dpcr command or analyze_dpcr MCP tool.")
        rows = reaction.findall(_tag("data"))
        if not rows:
            continue  # Never interpret traces/partitions as measured Cq.
        sample_el = _one(reaction, "sample")
        assert sample_el is not None
        sample_id = _id(sample_el)
        if sample_id not in samples:
            raise ValueError("RDML reaction refers to an undefined sample.")
        mapped_well = _map_rdml_well_id(react_id, pcr_fmt)
        for data in rows:
            raw_adp_points += len(data.findall(_tag("adp")))
            raw_mdp_points += len(data.findall(_tag("mdp")))
            tar_el = _one(data, "tar")
            assert tar_el is not None
            assay = _id(tar_el)
            if assay not in targets:
                raise ValueError("RDML observation refers to an undefined target.")
            role = _role(samples[sample_id], assay, version)
            if _one(data, "excl", optional=True) is not None:
                excluded += 1
                excluded_by_reason["instrument_excluded"] = excluded_by_reason.get("instrument_excluded", 0) + 1
                continue
            if role in EXCLUDED:
                excluded += 1
                excluded_by_reason[f"role_{role}"] = excluded_by_reason.get(f"role_{role}", 0) + 1
                continue
            cq = _number(_one(data, "cq", optional=True), kind="Cq")
            origin = "acquired" if cq is not None else "undetermined"
            if cq is None and estimate_cq_from_raw_adp:
                est = _estimate_sdm_cq_from_adp(data)
                if est is not None:
                    cq = est
                    origin = "estimated"
                    estimated_cq_count += 1
            melt = _number(_one(data, "meltTemp", optional=True), kind="melt temperature")
            missing += cq is None
            cq_origins.append({"well_id": mapped_well, "assay": assay, "source": origin})
            wells.append({"well_id": mapped_well, "sample_id": sample_id, "assay": assay, "kind": ROLES[role],
                          "cq": cq, "melt_peaks_c": [melt] if melt is not None else None})
            if len(wells) > 3072:
                raise ValueError("RDML run exceeds 3072 observations.")
    acquired = len(wells) - missing - estimated_cq_count
    if not wells or missing == len(wells):
        if raw_adp_points > 0 and not estimate_cq_from_raw_adp:
            raise ValueError(
                f"Selected RDML run has no usable acquired Cq values "
                f"(found {raw_adp_points} raw amplification fluorescence points; "
                f"enable estimate_cq_from_raw_adp to compute deterministic SDM Cq estimates)."
            )
        raise ValueError("Selected RDML run has no usable acquired Cq values.")
    missing_refs = [
        ref_id for ref_id in req_refs
        if not any(w["sample_id"] == calibrator_sample_id and w["assay"] == ref_id and w["kind"] == "sample" for w in wells)
    ]
    if missing_refs:
        raise ValueError(
            f"Choose an existing calibrator sample and reference assay from this run "
            f"(missing reference assay(s) on '{calibrator_sample_id}': {', '.join(missing_refs)})."
        )
    exp_payload: dict = {
        "reference_assay": req_refs[0],
        "calibrator_sample_id": calibrator_sample_id,
        "wells": wells,
    }
    if len(req_refs) > 1 or reference_assays is not None:
        exp_payload["reference_assays"] = req_refs
    if pcr_fmt["declared_plate_format"] in {"96", "384"}:
        exp_payload["plate_format"] = pcr_fmt["declared_plate_format"]
    if assume_equal_doubling is not None:
        exp_payload["assume_equal_doubling"] = assume_equal_doubling
    if reference_stability_confirmed is not None:
        exp_payload["reference_stability_confirmed"] = reference_stability_confirmed
    if efficiency_percent is not None:
        exp_payload["efficiency_percent"] = efficiency_percent
    if qc is not None:
        exp_payload["qc"] = qc
    if biological_groups is not None:
        exp_payload["biological_groups"] = biological_groups
    if control_biological_group is not None:
        exp_payload["control_biological_group"] = control_biological_group
    try:
        validated = QpcrExperiment.model_validate(exp_payload)
    except ValidationError as e:
        raise ValueError("RDML rows do not fit the measured qPCR model (range, duplicate, or mixed well roles).") from e
    warnings = [
        "Instrument Cq values only; raw curves, corrected Cq, efficiencies, sequence annotations and metadata are not imported."
        if estimated_cq_count == 0
        else f"CQ_ESTIMATED_FROM_RAW_FLUORESCENCE_SDM_NOT_INSTRUMENT_CALL ({estimated_cq_count} observation(s)).",
        "Standard, positive and optical controls and instrument-excluded observations are not imported; no-RT matching is not inferred.",
    ]
    dropped_fields = []
    if raw_adp_points > 0 and estimated_cq_count == 0:
        dropped_fields.append(f"raw_amplification_points ({raw_adp_points})")
    if raw_mdp_points > 0:
        dropped_fields.append(f"raw_melt_points ({raw_mdp_points})")
    for reason, cnt in sorted(excluded_by_reason.items()):
        dropped_fields.append(f"{reason} ({cnt})")
    return {
        "measurement": validated.model_dump(mode="json"),
        "provenance": {
            "format": "rdml",
            "version": version,
            "container": container,
            "sha256": sha256(raw).hexdigest(),
            "experiment": experiment,
            "run": run,
            "requested_reference_assays": req_refs,
            "declared_plate_format": pcr_fmt["declared_plate_format"],
            "plate_geometry": {
                "rows": pcr_fmt["rows"],
                "columns": pcr_fmt["columns"],
                "row_label": pcr_fmt["row_label"],
                "column_label": pcr_fmt["column_label"],
            },
            "cq_source": ("mixed" if acquired and estimated_cq_count else
                          "estimated_from_raw_adp_sdm_v1" if estimated_cq_count else "instrument_cq"),
            "cq_origin_schema_version": 1,
            "cq_origin_counts": {"acquired": acquired, "estimated": estimated_cq_count, "undetermined": missing},
            "cq_observation_origins": cq_origins,
            "estimated_cq_observations": estimated_cq_count,
            "raw_amplification_points": raw_adp_points,
            "raw_melt_points": raw_mdp_points,
            "excluded_observations": excluded,
            "excluded_by_reason": excluded_by_reason,
            "dropped_fields": dropped_fields,
            "missing_cq_observations": missing,
            "warnings": warnings,
        },
    }
