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
            if (info.orig_filename != "rdml_data.xml" or mode not in {0, stat.S_IFREG}
                    or info.flag_bits & 1 or info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}
                    or not 0 < info.file_size <= MAX_SOURCE):
                raise ValueError("RDML ZIP must contain one bounded regular rdml_data.xml file.")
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


def inspect_rdml(raw: bytes) -> dict:
    """List RDML experiments, runs, and per-run eligible calibrator sample IDs and target assays for native UI selection."""
    root, container = _parse(raw)
    version = root.get("version") or ""
    samples = _index(root, "sample")
    targets = _index(root, "target")
    experiments = []
    for exp_id, experiment in _index(root, "experiment").items():
        runs = []
        for run_id, run in _index(experiment, "run").items():
            run_samples: set[str] = set()
            run_controls: set[str] = set()
            run_assays: set[str] = set()
            reactions = run.findall(_tag("react"))
            for react in reactions:
                s_node = react.find(_tag("sample"))
                sid = s_node.get("id", "") if s_node is not None else ""
                if sid not in samples:
                    continue
                for data in react.findall(_tag("data")):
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
                    run_assays.add(tid)
                    if ROLES.get(role) == "sample":
                        run_samples.add(sid)
                    elif role in ROLES:
                        run_controls.add(sid)
            runs.append({
                "id": run_id,
                "reactions": len(reactions),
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


def convert_rdml(raw: bytes, *, experiment: str, run: str, reference_assay: str,
                 calibrator_sample_id: str) -> dict:
    root, container = _parse(raw)
    selected = _index(root, "experiment").get(experiment)
    selected = _index(selected, "run").get(run) if selected is not None else None
    if selected is None:
        raise ValueError("Choose an experiment and run from this RDML file.")
    version = root.get("version") or ""
    samples = _index(root, "sample")
    targets = _index(root, "target")
    reactions = _index(selected, "react")
    wells = []
    excluded = missing = 0
    for well_id, reaction in reactions.items():
        if reaction.find(_tag("partitions")) is not None:
            raise ValueError("The selected RDML run contains digital-PCR partitions, not supported by measured qPCR import.")
        rows = reaction.findall(_tag("data"))
        if not rows:
            continue  # Never interpret traces/partitions as measured Cq.
        sample_el = _one(reaction, "sample")
        assert sample_el is not None
        sample_id = _id(sample_el)
        if sample_id not in samples:
            raise ValueError("RDML reaction refers to an undefined sample.")
        for data in rows:
            tar_el = _one(data, "tar")
            assert tar_el is not None
            assay = _id(tar_el)
            if assay not in targets:
                raise ValueError("RDML observation refers to an undefined target.")
            role = _role(samples[sample_id], assay, version)
            if _one(data, "excl", optional=True) is not None or role in EXCLUDED:
                excluded += 1
                continue
            cq = _number(_one(data, "cq", optional=True), kind="Cq")
            melt = _number(_one(data, "meltTemp", optional=True), kind="melt temperature")
            missing += cq is None
            wells.append({"well_id": well_id, "sample_id": sample_id, "assay": assay, "kind": ROLES[role],
                          "cq": cq, "melt_peaks_c": [melt] if melt is not None else None})
            if len(wells) > 3072:
                raise ValueError("RDML run exceeds 3072 observations.")
    if not wells or missing == len(wells):
        raise ValueError("Selected RDML run has no usable acquired Cq values.")
    if not any(w["sample_id"] == calibrator_sample_id and w["assay"] == reference_assay
               and w["kind"] == "sample" for w in wells):
        raise ValueError("Choose an existing calibrator sample and reference assay from this run.")
    try:
        validated = QpcrExperiment.model_validate({
            "reference_assay": reference_assay,
            "calibrator_sample_id": calibrator_sample_id,
            "wells": wells,
        })
    except ValidationError as e:
        raise ValueError("RDML rows do not fit the measured qPCR model (range, duplicate, or mixed well roles).") from e
    return {
        "measurement": validated.model_dump(mode="json"),
        "provenance": {"format": "rdml", "version": version, "container": container,
                       "sha256": sha256(raw).hexdigest(), "experiment": experiment, "run": run,
                       "excluded_observations": excluded, "missing_cq_observations": missing,
                       "warnings": ["Instrument Cq values only; raw curves, corrected Cq, efficiencies, sequence annotations and metadata are not imported.",
                                    "Standard, positive and optical controls and instrument-excluded observations are not imported; no-RT matching is not inferred."]},
    }
