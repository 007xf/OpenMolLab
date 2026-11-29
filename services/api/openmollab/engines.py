"""Local, deterministic Primer3, thermodynamics, and in-silico PCR engines for any DNA/cDNA template."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from bisect import bisect_left
from collections.abc import Callable
from functools import lru_cache
from heapq import nsmallest
from importlib import metadata, resources
from itertools import pairwise
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from .bio import (
    Oligo,
    OligoTail,
    StrictModel,
    circular_slice,
    oligo_biophysics,
    reverse_complement,
)
from .thermo import (
    Conditions,
    OptionalEngineUnavailableError,
    ThermoParams,
    calc_polymerase_tm,
    conditions_kwargs,
    folding_capability,
    predict_amplicon_thermo,
    predict_pcr_kinetics,
    safe_calc_end_stability,
    safe_calc_hairpin,
    safe_calc_heterodimer,
    safe_calc_homodimer,
    safe_calc_tm,
    scan_template_secondary_structures,
    score_primer_binding_risk,
    thermo_struct,
)

Run = Callable[[list[str], str | None], str]
ADAPTER_VERSION = "2.0.0"
JUNCTION_MIN_3P = 4
JUNCTION_MIN_5P = 7
MAX_DESIGN_TEMPLATE_BP = 500_000
MIN_DESIGN_TEMPLATE_BP = 16
MAX_AMPLICON_SEQ_RETURN = 50_000
MAX_PCR_HITS_PER_STRAND = 500
MAX_PCR_PRODUCTS = 200
MAX_PCR_UNIQUE_THERMO = 50

Params = StrictModel


class Segment(Params):
    start: int = Field(ge=0)
    end: int = Field(gt=0)

    @model_validator(mode="after")
    def check_order(self):
        if self.end <= self.start:
            raise ValueError("segment end must exceed start")
        return self


class Target(Params):
    # One contiguous target, or two segments [start..L, 0..end] when wrapping a circular plasmid origin.
    segments: list[Segment] = Field(min_length=1, max_length=2)
    strand: Literal[1, -1] = 1


class LengthRange(Params):
    min: int = Field(default=18, ge=8, le=35)
    opt: int = Field(default=20, ge=8, le=35)
    max: int = Field(default=25, ge=8, le=35)


class ProbeLengthRange(Params):
    min: int = Field(default=18, ge=12, le=36)
    opt: int = Field(default=24, ge=12, le=36)
    max: int = Field(default=30, ge=12, le=36)


class TmRange(Params):
    min: float = Field(default=57, ge=0, le=100)
    opt: float = Field(default=60, ge=0, le=100)
    max: float = Field(default=63, ge=0, le=100)


class ProbeTmRange(Params):
    min: float = Field(default=66, ge=0, le=100)
    opt: float = Field(default=69, ge=0, le=100)
    max: float = Field(default=72, ge=0, le=100)


class GCRange(Params):
    min: float = Field(default=20, ge=0, le=100)
    max: float = Field(default=80, ge=0, le=100)


class ProductRange(Params):
    min: int = Field(default=100, ge=1, le=20000)
    max: int = Field(default=300, ge=1, le=20000)


class DesignParams(Params):
    profile: Literal[
        "standard-pcr-v1",
        "short-qpcr-v1",
        "cloning-pcr-v1",
        "custom-v1",
    ] = "standard-pcr-v1"
    candidate_count: int = Field(default=5, ge=1, le=50)
    require_exon_junction: bool = Field(default=False, description=(
        "Require at least one primer to span an annotated or supplied exon boundary."
    ))
    exon_boundaries: list[int] | None = Field(default=None, max_length=256, description=(
        "Optional explicit 0-based exon junction positions for custom templates."
    ))
    pick_internal_oligo: bool = Field(default=False, description=(
        "Also pick an internal hybridization oligo (e.g., TaqMan qPCR probe)."
    ))
    probe_length_bp: ProbeLengthRange | None = None
    probe_tm_celsius: ProbeTmRange | None = None
    primer_length_bp: LengthRange = Field(default_factory=LengthRange)
    tm_celsius: TmRange = Field(default_factory=TmRange)
    max_pair_tm_difference_c: float = Field(default=3, ge=0, le=100)
    gc_percent: GCRange = Field(default_factory=GCRange)
    product_size_bp: ProductRange = Field(default_factory=ProductRange)
    target: Target | None = None
    included_region: Segment | None = None
    excluded_segments: list[Segment] = Field(default_factory=list, max_length=128)
    fixed_forward_primer: Oligo | None = None
    fixed_reverse_primer: Oligo | None = None
    five_prime_tail_forward: OligoTail | None = None
    five_prime_tail_reverse: OligoTail | None = None
    gc_clamp: int = Field(default=0, ge=0, le=5)
    max_poly_x: int | None = Field(default=None, ge=2, le=10)
    avoid_template_hairpins: bool = Field(
        default=False,
        description="Scan template single-strand secondary structures before primer picking and exclude stable hairpins.",
    )
    template_hairpin_max_dg_kcal_mol: float = Field(default=-4.5, ge=-30.0, le=0.0)
    conditions: Conditions = Field(default_factory=Conditions)

    @model_validator(mode="before")
    @classmethod
    def profile_defaults(cls, value):
        if isinstance(value, dict):
            prof = value.get("profile")
            size = value.get("product_size_bp")
            if prof == "short-qpcr-v1" and (size is None or isinstance(size, dict)):
                return {**value, "product_size_bp": {"min": 70, "max": 150, **(size or {})}}
            if prof == "cloning-pcr-v1" and (size is None or isinstance(size, dict)):
                return {**value, "product_size_bp": {"min": 200, "max": 10000, **(size or {})}}
        return value

    @model_validator(mode="after")
    def check_ranges(self):
        if self.require_exon_junction and self.profile not in {"short-qpcr-v1", "custom-v1"}:
            raise ValueError("Exon-junction constraints require the short-qpcr-v1 or custom-v1 profile")
        if self.require_exon_junction and self.primer_length_bp.max < 2 * JUNCTION_MIN_5P:
            raise ValueError("The maximum primer length is too short for the junction constraint")
        for values in (self.primer_length_bp, self.tm_celsius):
            if not values.min <= values.opt <= values.max:
                raise ValueError("minimum, optimum and maximum must be in ascending order")
        if self.probe_length_bp is not None and not self.probe_length_bp.min <= self.probe_length_bp.opt <= self.probe_length_bp.max:
            raise ValueError("probe minimum, optimum and maximum length must be in ascending order")
        if self.probe_tm_celsius is not None and not self.probe_tm_celsius.min <= self.probe_tm_celsius.opt <= self.probe_tm_celsius.max:
            raise ValueError("probe minimum, optimum and maximum Tm must be in ascending order")
        if self.gc_percent.min > self.gc_percent.max or self.product_size_bp.min > self.product_size_bp.max:
            raise ValueError("minimum cannot exceed maximum")
        if self.primer_length_bp.max > self.product_size_bp.min:
            raise ValueError("the smallest product must fit the longest primer")
        if self.exon_boundaries is not None and any(b <= 0 for b in self.exon_boundaries):
            raise ValueError("exon boundary positions must be positive integers")
        return self


class PCRParams(Params):
    forward: Oligo
    reverse: Oligo
    product_min: int = Field(default=1, ge=1, le=20000)
    product_max: int = Field(default=2000, ge=1, le=20000)
    max_mismatches: int = Field(default=0, ge=0, le=3)
    three_prime_exact: int = Field(default=5, ge=0, le=20)

    @model_validator(mode="after")
    def check_range(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max")
        return self


def templates() -> list[dict]:
    entries = json.loads(resources.files("openmollab").joinpath("data/templates.json").read_text("utf-8"))
    for entry in entries:
        if hashlib.sha256(entry["sequence"].encode("ascii")).hexdigest() != entry["sha256"]:
            raise RuntimeError("Bundled transcript failed integrity verification")
    return entries


def match_reviewed_template(record: dict) -> dict | None:
    if record.get("topology", "linear") != "linear":
        return None
    sequence = str(record.get("sequence", "")).upper()
    if not sequence or not re.fullmatch("[ACGT]+", sequence):
        return None
    digest = hashlib.sha256(sequence.encode("ascii")).hexdigest()
    for entry in templates():
        if entry["sha256"] == digest and entry["sequence"] == sequence:
            return entry
    return None


def reviewed_template(record: dict) -> dict:
    if (record.get("source") or {}).get("molecule_type") == "mRNA":
        raise ValueError("Imported mRNA is archival; use a reviewed DNA reference template.")
    if record.get("topology") != "linear":
        raise ValueError("The reviewed transcript panel supports linear templates")
    sequence = str(record.get("sequence", "")).upper()
    if not re.fullmatch("[ACGT]+", sequence):
        raise ValueError("Analysis requires an exact canonical reference transcript")
    match = match_reviewed_template(record)
    if match is not None:
        return match
    raise ValueError("Template sequence is outside the installed reviewed transcript panel")


def _record_exon_boundaries(record: dict, length: int) -> list[int]:
    exons = []
    for feature in record.get("features") or ():
        if not isinstance(feature, dict) or feature.get("type") != "exon":
            continue
        segments = feature.get("segments")
        if not isinstance(segments, list) or len(segments) != 1:
            continue
        seg = segments[0]
        if seg.get("ref"):
            continue
        start, end = seg.get("start"), seg.get("end")
        if type(start) is int and type(end) is int and 0 <= start < end <= length:
            exons.append((start, end))
    if len(exons) < 2:
        return []
    exons.sort()
    # Keep distinct internal boundaries where exons terminate before sequence end.
    boundaries = []
    for left, right in pairwise(exons):
        if left[1] <= right[0] and 0 < left[1] < length:
            boundaries.append(left[1])
    return sorted(set(boundaries))


def prepare_template(record: dict) -> dict:
    """Validate and normalize any linear or circular DNA/cDNA template for local analysis."""
    topology = record.get("topology") or "linear"
    if topology not in {"linear", "circular"}:
        raise ValueError("Template topology must be linear or circular")
    source = record.get("source") or {}
    is_mrna = source.get("molecule_type") == "mRNA"
    raw = re.sub(r"[ \t\r\n\f\v]+", "", str(record.get("sequence", "")))
    if is_mrna:
        raw = raw.replace("U", "T").replace("u", "t")
    sequence = raw.upper()
    if not sequence:
        raise ValueError("Template sequence is empty")
    if len(sequence) < MIN_DESIGN_TEMPLATE_BP:
        raise ValueError(f"Template sequence must be at least {MIN_DESIGN_TEMPLATE_BP} bp")
    if len(sequence) > MAX_DESIGN_TEMPLATE_BP:
        raise ValueError(f"Template sequence exceeds the {MAX_DESIGN_TEMPLATE_BP:,} bp design limit")
    if not re.fullmatch(r"[ACGTRYSWKMBDHVN]+", sequence):
        raise ValueError("Template sequence contains non-IUPAC DNA characters")
    concrete_count = sum(sequence.count(base) for base in "ACGT")
    if concrete_count < MIN_DESIGN_TEMPLATE_BP:
        raise ValueError(f"Template must contain at least {MIN_DESIGN_TEMPLATE_BP} unambiguous ACGT bases")

    ambiguous_count = len(sequence) - concrete_count
    primer3_template = re.sub(r"[^ACGT]", "N", sequence) if ambiguous_count else sequence
    digest = hashlib.sha256(sequence.encode("ascii")).hexdigest()
    reviewed = None if is_mrna else match_reviewed_template({"topology": topology, "sequence": sequence})

    accession = (
        reviewed["accession"]
        if reviewed
        else source.get("accession_version")
        or source.get("record_id")
        or record.get("id")
        or record.get("name")
        or f"custom-{digest[:12]}"
    )
    name = record.get("name") or (reviewed["name"] if reviewed else accession)
    if reviewed is not None:
        boundaries = exon_boundaries(reviewed)
    else:
        boundaries = _record_exon_boundaries(record, len(sequence))

    return {
        "accession": str(accession),
        "name": str(name),
        "sequence": sequence,
        "primer3_template": primer3_template,
        "has_ambiguous_bases": bool(ambiguous_count),
        "ambiguous_count": ambiguous_count,
        "sha256": digest,
        "topology": topology,
        "molecule_type": "mRNA_as_cDNA" if is_mrna else "DNA",
        "reviewed": reviewed,
        "exon_boundaries": boundaries,
        "source_url": reviewed["source_url"] if reviewed else None,
    }


def exon_boundaries(reference: dict) -> list[int]:
    exons = reference.get("exons", [])
    if not exons:
        return []
    boundaries = [exon["end"] for exon in exons]
    if (exons[0]["start"] != 0 or boundaries[-1] != len(reference["sequence"])
            or any(segment["start"] >= segment["end"] for segment in exons)
            or any(left["end"] != right["start"] for left, right in pairwise(exons))):
        raise RuntimeError("Bundled exon annotations failed coordinate validation")
    return boundaries[:-1]


def annotation_fingerprint(reference: dict, boundaries: list[int] | None = None) -> str:
    junctions = exon_boundaries(reference) if boundaries is None else sorted(set(boundaries))
    annotation = [reference["accession"], reference["sha256"], junctions]
    return hashlib.sha256(json.dumps(annotation, separators=(",", ":")).encode("ascii")).hexdigest()


def resolve_exon_boundaries(prepared: dict, params: DesignParams) -> list[int]:
    if params.exon_boundaries is not None:
        size = len(prepared["sequence"])
        valid = sorted(set(params.exon_boundaries))
        if any(not 0 < pos < size for pos in valid):
            raise ValueError("Exon boundary positions must lie strictly inside the template")
        return valid
    return list(prepared["exon_boundaries"])


def validate_design(record: dict, params: DesignParams) -> dict:
    prepared = prepare_template(record)
    size = len(prepared["sequence"])
    if params.product_size_bp.min > size:
        raise ValueError(f"Minimum product size ({params.product_size_bp.min} bp) exceeds template length ({size} bp)")
    if params.require_exon_junction:
        if prepared["topology"] == "circular":
            raise ValueError("Exon-junction constraints apply only to linear transcript/cDNA templates")
        boundaries = resolve_exon_boundaries(prepared, params)
        if not boundaries:
            raise ValueError("The selected template has no annotated or supplied exon junctions")
    if params.target and len(params.target.segments) == 2:
        if prepared["topology"] != "circular":
            raise ValueError("Two-segment origin-wrapping targets require a circular template")
        first, second = params.target.segments
        if first.end != size or second.start != 0 or second.end >= first.start:
            raise ValueError("Wrap-around target segments must be [start..length, 0..end] without overlap")
    regions = list(params.excluded_segments)
    if params.target:
        regions.extend(params.target.segments)
    if params.included_region:
        regions.append(params.included_region)
    if any(segment.end > size for segment in regions):
        raise ValueError("A target, included, or excluded interval extends beyond this template revision")
    if params.included_region and params.target and len(params.target.segments) == 2:
        raise ValueError("Cannot combine included_region with a circular origin-wrapping target")
    return prepared


def _binaries() -> tuple[dict[str, str], Path | None]:
    try:
        bundled = Path(str(metadata.distribution("primer3-py").locate_file("primer3/src/libprimer3")))
    except metadata.PackageNotFoundError:
        bundled = None
    configured = os.environ.get("OPENMOLLAB_PRIMER3_BIN_DIR")
    directory = Path(configured) if configured else bundled
    found: dict[str, str] = {}
    for tool in ("primer3_core", "ntthal", "oligotm"):
        # An explicit installation is authoritative. Never silently mix two distributions.
        path = shutil.which(tool, path=str(directory)) if directory else None
        if not path and not configured and (bundled is None or not found):
            path = shutil.which(tool)
            if path:
                directory = Path(path).parent
        if path:
            found[tool] = path
    config = os.environ.get("OPENMOLLAB_PRIMER3_CONFIG")
    if config:
        paths = [Path(config)]
    else:
        paths = []
        for location in (directory, Path(found["primer3_core"]).parent if "primer3_core" in found else None):
            if location:
                paths.extend([location / "primer3_config", location.parent / "share/primer3/primer3_config",
                              location.parent / "share/primer3", location.parent / "etc/primer3_config"])
        paths.extend([Path("/etc/primer3_config"), Path("/usr/share/primer3/primer3_config")])
    return found, next((p for p in paths if (p / "stack.dh").is_file()), None)


def _thermo_table_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    # Hash the actual parameter tables. The optional interpretation tables use another unit system.
    for path in sorted(p for p in directory.iterdir() if p.is_file() and p.suffix in {".dh", ".ds"}):
        digest.update(path.name.encode("ascii") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


@lru_cache(maxsize=8)
def _capability_version(executable: str, mtime_ns: int) -> str | None:
    try:
        proc = subprocess.run([executable, "--about"], capture_output=True, timeout=3, text=True, check=True)
        return _parse_version(proc.stdout + proc.stderr)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None


def _parse_version(text: str) -> str:
    match = re.search(r"libprimer3 release ([\w.+-]+)", text)
    if not match:
        raise RuntimeError("Primer3 version output could not be parsed")
    return match.group(1)


def capabilities() -> dict:
    executables, config = _binaries()
    core = executables.get("primer3_core")
    try:
        version = _capability_version(core, Path(core).stat().st_mtime_ns) if core else None
    except OSError:
        version = None

    def capability(required: list[str]) -> dict:
        missing = [name for name in required if name not in executables]
        if config is None:
            missing.append("thermodynamic parameter directory")
        if not version:
            missing.append("verified libprimer3 version")
        return {"available": not missing, "version": version, "missing": missing,
                "adapter_version": ADAPTER_VERSION}

    return {
        "primer3": {
            **capability(["primer3_core"]),
            "profiles": ["standard-pcr-v1", "short-qpcr-v1", "cloning-pcr-v1", "custom-v1"],
            "scope": "any_dna_and_cdna_template",
            "circular_supported": True,
            "exon_junction_constraint": True,
            "internal_probe": True,
            "five_prime_tails": True,
            "fixed_primers": True,
            "template_hairpin_avoidance": True,
        },
        "thermodynamics": {
            **capability(["primer3_core", "oligotm", "ntthal"]),
            "oligo_length_bp": [8, 160],
            "direct_oligo_input": True,
            "long_oligo_folding": folding_capability(),
        },
        "template_pcr": {
            "available": True,
            "version": ADAPTER_VERSION,
            "scope": "any_dna_template",
            "match": "exact_or_3prime_anchored_mismatch",
            "circular_supported": True,
            "max_mismatches": 3,
        },
    }


def _engine(run: Run, required: tuple[str, ...]) -> tuple[dict, Path, dict]:
    binaries, config = _binaries()
    if config is None or any(name not in binaries for name in required):
        raise OptionalEngineUnavailableError("primer3-py")
    version = _parse_version(run([binaries["primer3_core"], "--about"], None))
    return binaries, config, {"name": "Primer3", "version": version, "adapter_version": ADAPTER_VERSION,
                              "parameter_tables_sha256": _thermo_table_digest(config),
                              "executables": {key: hashlib.sha256(Path(binaries[key]).read_bytes()).hexdigest()
                                              for key in required}}


def _evidence(scope: str, outcome: str, warnings: list[str]) -> dict:
    return {"execution": "completed", "scope": scope, "coverage": "declared_scope",
            "outcome": outcome, "validation": "untested", "warnings": warnings}


def _parse_boulder(output: str) -> dict:
    lines = output.strip().splitlines()
    if not lines or lines[-1] != "=":
        raise RuntimeError("Incomplete Primer3 Boulder result")
    fields = {}
    for line in lines[:-1]:
        key, separator, value = line.partition("=")
        if not separator or key in fields:
            raise RuntimeError("Malformed Primer3 Boulder result")
        fields[key] = value
    if fields.get("PRIMER_ERROR"):
        raise RuntimeError("Primer3 rejected its input: " + fields["PRIMER_ERROR"])
    return fields


def _number(s: str) -> float:
    number = float(s)
    if not math.isfinite(number):
        raise ValueError("Non-finite engine output")
    return number


def _unrotate_interval(start: int, length: int, rotation: int, total_length: int) -> tuple[int, int, bool]:
    if rotation == 0:
        return start, start + length, False
    orig_start = (start + rotation) % total_length
    orig_end_raw = orig_start + length
    if orig_end_raw <= total_length:
        return orig_start, orig_end_raw, False
    return orig_start, orig_end_raw - total_length, True


def find_mismatched_positions(haystack: str, word: str, limit: int, max_mismatches: int) -> list[tuple[int, int]]:
    """Return sorted (start, mismatches) for every ungapped match of `word` in `haystack[:limit+len-1]` with <= max_mismatches."""
    k = len(word)
    n = len(haystack)
    if k == 0 or max_mismatches < 0 or limit <= 0 or n < k:
        return []
    max_pos = min(limit, n - k + 1)
    if max_pos <= 0:
        return []
    if max_mismatches == 0:
        hits: list[tuple[int, int]] = []
        pos = haystack.find(word)
        while pos != -1 and pos < max_pos:
            hits.append((pos, 0))
            pos = haystack.find(word, pos + 1)
        return hits

    ascii_fast = haystack.isascii() and word.isascii()
    if max_mismatches >= k:
        if ascii_fast:
            hay_arr = np.frombuffer(haystack.encode("ascii"), dtype=np.uint8)
            word_arr = np.frombuffer(word.encode("ascii"), dtype=np.uint8)
            windows = np.lib.stride_tricks.sliding_window_view(hay_arr[:max_pos + k - 1], k)
            mm_counts = np.count_nonzero(windows != word_arr, axis=1)
            return [(int(i), int(mm_counts[i])) for i in range(max_pos) if mm_counts[i] <= max_mismatches]
        out: list[tuple[int, int]] = []
        for pos in range(max_pos):
            win = haystack[pos:pos + k]
            mm = sum(a != b for a, b in zip(win, word))
            if mm <= max_mismatches:
                out.append((pos, mm))
        return out

    # Pigeonhole principle: splitting into (max_mismatches + 1) disjoint chunks guarantees >=1 exact seed match.
    n_seeds = max_mismatches + 1
    if ascii_fast:
        hay_bytes = haystack.encode("ascii")
        word_bytes = word.encode("ascii")
        candidates: set[int] = set()
        for j in range(n_seeds):
            a = (j * k) // n_seeds
            b = ((j + 1) * k) // n_seeds
            if b <= a:
                continue
            seed = word_bytes[a:b]
            s_pos = hay_bytes.find(seed)
            end_bound = max_pos + a
            while s_pos != -1 and s_pos < end_bound:
                pos = s_pos - a
                if pos >= 0:
                    candidates.add(pos)
                s_pos = hay_bytes.find(seed, s_pos + 1)
        if not candidates:
            return []
        cand_sorted = np.fromiter(sorted(candidates), dtype=np.intp, count=len(candidates))
        hay_arr = np.frombuffer(hay_bytes, dtype=np.uint8)
        word_arr = np.frombuffer(word_bytes, dtype=np.uint8)
        offsets = np.arange(k, dtype=np.intp)
        result: list[tuple[int, int]] = []
        # Verify candidates in bounded vectorized chunks so peak temporary memory stays tiny.
        chunk_size = 16384
        for start_i in range(0, cand_sorted.size, chunk_size):
            batch = cand_sorted[start_i:start_i + chunk_size]
            mm_arr = np.count_nonzero(hay_arr[batch[:, None] + offsets] != word_arr, axis=1)
            keep = np.nonzero(mm_arr <= max_mismatches)[0]
            for idx in keep:
                result.append((int(batch[idx]), int(mm_arr[idx])))
        return result

    found: dict[int, int] = {}
    for j in range(n_seeds):
        a = (j * k) // n_seeds
        b = ((j + 1) * k) // n_seeds
        if b <= a:
            continue
        seed_str = word[a:b]
        s_pos = haystack.find(seed_str)
        while s_pos != -1:
            pos = s_pos - a
            if 0 <= pos < max_pos and pos not in found:
                win = haystack[pos:pos + k]
                mm = sum(a_ch != b_ch for a_ch, b_ch in zip(win, word))
                if mm <= max_mismatches:
                    found[pos] = mm
            s_pos = haystack.find(seed_str, s_pos + 1)
    return sorted(found.items())


def _apply_tail_thermo(pair: dict, params: DesignParams) -> None:
    tail_f = params.five_prime_tail_forward
    tail_r = params.five_prime_tail_reverse
    if not tail_f and not tail_r:
        return
    cond = conditions_kwargs(params.conditions)
    for side, tail in (("forward", tail_f), ("reverse", tail_r)):
        primer = pair[side]
        core = primer["sequence"]
        full = (tail or "") + core
        primer["five_prime_tail"] = tail or ""
        primer["order_sequence"] = full
        primer["full_length_bp"] = len(full)
        primer["full_gc_percent"] = round(100.0 * (full.count("G") + full.count("C")) / len(full), 2)
        try:
            primer["full_tm_c"] = round(safe_calc_tm(full, **cond), 3)
            hp = safe_calc_hairpin(full, **cond)
            hd = safe_calc_homodimer(full, **cond)
            primer["full_hairpin_tm_c"] = round(hp.tm, 3) if hp.structure_found else 0.0
            primer["full_homodimer_tm_c"] = round(hd.tm, 3) if hd.structure_found else 0.0
        except ImportError:
            pass
    try:
        full_f = pair["forward"]["order_sequence"]
        full_r = pair["reverse"]["order_sequence"]
        het = safe_calc_heterodimer(full_f, full_r, **cond)
        pair["full_heterodimer_tm_c"] = round(het.tm, 3) if het.structure_found else 0.0
    except ImportError:
        pass


def _candidate(
    fields: dict,
    index: int,
    rotated_template: str,
    original_template: str,
    rotation: int,
    pick_probe: bool,
    params: DesignParams,
) -> dict:
    pair = {}
    total_len = len(original_template)
    for side, name, strand in (("LEFT", "forward", 1), ("RIGHT", "reverse", -1)):
        key = f"PRIMER_{side}_{index}"
        position, length = (int(v) for v in fields[key].split(","))
        r_start = position if strand == 1 else position - length + 1
        r_end = r_start + length
        if not 0 <= r_start < r_end <= len(rotated_template):
            raise ValueError("Primer coordinates outside template")
        oligo = fields[key + "_SEQUENCE"]
        expected = rotated_template[r_start:r_end]
        if oligo != (expected if strand == 1 else reverse_complement(expected)):
            raise ValueError("Primer sequence does not match its template coordinates")
        o_start, o_end, wraps = _unrotate_interval(r_start, length, rotation, total_len)
        verify_slice = circular_slice(original_template, o_start, length) if rotation else original_template[o_start:o_end]
        if oligo != (verify_slice if strand == 1 else reverse_complement(verify_slice)):
            raise ValueError("Unrotated primer sequence disagrees with original template")
        entry = {
            "sequence": oligo, "strand": strand, "start": o_start, "end": o_end, "length_bp": length,
            "tm_c": _number(fields[key + "_TM"]), "gc_percent": _number(fields[key + "_GC_PERCENT"]),
            "hairpin_tm_c": _number(fields[key + "_HAIRPIN_TH"]),
            "homodimer_tm_c": _number(fields[key + "_SELF_ANY_TH"]),
            "homodimer_3prime_tm_c": _number(fields[key + "_SELF_END_TH"]),
        }
        if wraps:
            entry["wraps_origin"] = True
        pair[name] = entry

    key = f"PRIMER_PAIR_{index}"
    f_pos, _ = (int(v) for v in fields[f"PRIMER_LEFT_{index}"].split(","))
    r_pos, _ = (int(v) for v in fields[f"PRIMER_RIGHT_{index}"].split(","))
    prod_r_start = f_pos
    prod_r_end = r_pos + 1
    length = int(fields[key + "_PRODUCT_SIZE"])
    if length != prod_r_end - prod_r_start:
        raise ValueError("Inconsistent Primer3 product interval")
    prod_start, prod_end, prod_wraps = _unrotate_interval(prod_r_start, length, rotation, total_len)
    product_obj = {"start": prod_start, "end": prod_end, "strand": 1}
    if prod_wraps:
        product_obj["wraps_origin"] = True

    result = {
        **pair,
        "rank": index + 1,
        "product": product_obj,
        "product_length": length,
        "penalty": _number(fields[key + "_PENALTY"]),
        "delta_tm_c": round(abs(pair["forward"]["tm_c"] - pair["reverse"]["tm_c"]), 3),
        "heterodimer_tm_c": _number(fields[key + "_COMPL_ANY_TH"]),
        "heterodimer_3prime_tm_c": _number(fields[key + "_COMPL_END_TH"]),
    }

    if pick_probe and f"PRIMER_INTERNAL_{index}" in fields:
        pkey = f"PRIMER_INTERNAL_{index}"
        p_pos, p_len = (int(v) for v in fields[pkey].split(","))
        p_start, p_end, p_wraps = _unrotate_interval(p_pos, p_len, rotation, total_len)
        probe_seq = fields[pkey + "_SEQUENCE"]
        expected_probe = circular_slice(original_template, p_start, p_len) if rotation else original_template[p_start:p_end]
        if probe_seq != expected_probe:
            raise ValueError("Internal probe sequence does not match template coordinates")
        probe_entry = {
            "sequence": probe_seq, "strand": 1, "start": p_start, "end": p_end, "length_bp": p_len,
            "tm_c": _number(fields[pkey + "_TM"]), "gc_percent": _number(fields[pkey + "_GC_PERCENT"]),
            "hairpin_tm_c": _number(fields[pkey + "_HAIRPIN_TH"]),
            "homodimer_tm_c": _number(fields[pkey + "_SELF_ANY_TH"]),
        }
        if p_wraps:
            probe_entry["wraps_origin"] = True
        result["probe"] = probe_entry

    _apply_tail_thermo(result, params)
    cond = params.conditions
    if cond.polymerase != "standard" or cond.dmso_percent > 0 or cond.betaine_m > 0:
        for side in ("forward", "reverse"):
            poly_tm = calc_polymerase_tm(result[side]["sequence"], cond)
            result[side]["polymerase_tm_c"] = poly_tm["tm_c"]
            result[side]["standard_tm_c"] = poly_tm["standard_tm_c"]
            result[side]["buffer_tm_shift_c"] = poly_tm["buffer_tm_shift_c"]
            result[side]["tm_model"] = poly_tm["tm_model"]
        kin = predict_pcr_kinetics(
            result["forward"]["sequence"],
            result["reverse"]["sequence"],
            cond,
            amplicon_length_bp=length,
        )
        result["recommended_anneal_tm_c"] = kin["recommended_anneal_tm_c"]
        result["polymerase_kinetics"] = kin
    amplicon_seq = circular_slice(original_template, prod_start, length) if prod_wraps else original_template[prod_start:prod_end]
    if len(amplicon_seq) <= 5000 and re.fullmatch(r"[ACGT]+", amplicon_seq):
        amp_thermo = predict_amplicon_thermo(amplicon_seq, params.conditions)
        result["amplicon_tm_c"] = amp_thermo["amplicon_tm_c"]
        result["amplicon_gc_percent"] = amp_thermo["amplicon_gc_percent"]
        result["amplicon_hairpin"] = amp_thermo["amplicon_hairpin"]
    return result


def junction_evidence(pair, boundaries):
    evidence = []
    for side in ("forward", "reverse"):
        primer = pair[side]
        if primer.get("wraps_origin"):
            continue
        for position in boundaries:
            left, right = position - primer["start"], primer["end"] - position
            five, three = (left, right) if primer["strand"] == 1 else (right, left)
            if five >= JUNCTION_MIN_5P and three >= JUNCTION_MIN_3P:
                evidence.append({"primer": side, "boundary": position, "five_prime_bases": five,
                                 "three_prime_bases": three})
    return evidence


def _rotate_excluded(segments: list[Segment], rotation: int, total_length: int) -> list[tuple[int, int]]:
    if rotation == 0:
        return [(s.start, s.end - s.start) for s in segments]
    out = []
    for seg in segments:
        s = (seg.start - rotation) % total_length
        length = seg.end - seg.start
        if s + length <= total_length:
            out.append((s, length))
        else:
            first_len = total_length - s
            if first_len > 0:
                out.append((s, first_len))
            rem = length - first_len
            if rem > 0:
                out.append((0, rem))
    return out


def design(record: dict, params: DesignParams, run: Run) -> dict:
    prepared = validate_design(record, params)
    bins, config, engine = _engine(run, ("primer3_core",))
    length, tm, gc = params.primer_length_bp, params.tm_celsius, params.gc_percent
    c = params.conditions

    seq_for_p3 = prepared["primer3_template"]
    total_len = len(seq_for_p3)
    rotation = 0
    target_tuple: tuple[int, int] | None = None

    if params.target:
        if len(params.target.segments) == 2:
            # Circular wrap-around target: [start..L, 0..end]
            seg_a, seg_b = params.target.segments
            target_len = (seg_a.end - seg_a.start) + seg_b.end
            # Put cut opposite the midpoint of the target so Primer3 has full flanking sequence.
            free_len = total_len - target_len
            rotation = (seg_b.end + free_len // 2) % total_len
            seq_for_p3 = seq_for_p3[rotation:] + seq_for_p3[:rotation]
            t_start = (seg_a.start - rotation) % total_len
            target_tuple = (t_start, target_len)
        else:
            seg = params.target.segments[0]
            target_len = seg.end - seg.start
            if (
                prepared["topology"] == "circular"
                and not params.included_region
                and not params.require_exon_junction
                and target_len < total_len
                and (seg.start < params.product_size_bp.max or (total_len - seg.end) < params.product_size_bp.max)
            ):
                # Rotate circular plasmid opposite the target so Primer3 can flank targets near coordinate 0 or L.
                free_len = total_len - target_len
                rotation = (seg.end + free_len // 2) % total_len
                seq_for_p3 = seq_for_p3[rotation:] + seq_for_p3[:rotation]
                t_start = (seg.start - rotation) % total_len
                target_tuple = (t_start, target_len)
            else:
                target_tuple = (seg.start, target_len)

    settings: dict[str, object] = {
        "SEQUENCE_ID": re.sub(r"[\r\n=]+", "_", prepared["accession"])[:120],
        "SEQUENCE_TEMPLATE": seq_for_p3,
        "PRIMER_TASK": "generic",
        "PRIMER_FIRST_BASE_INDEX": 0,
        "PRIMER_PICK_LEFT_PRIMER": 1,
        "PRIMER_PICK_RIGHT_PRIMER": 1,
        "PRIMER_PICK_INTERNAL_OLIGO": 1 if params.pick_internal_oligo else 0,
        "PRIMER_NUM_RETURN": params.candidate_count,
        "PRIMER_EXPLAIN_FLAG": 1,
        "PRIMER_MIN_SIZE": length.min,
        "PRIMER_OPT_SIZE": length.opt,
        "PRIMER_MAX_SIZE": length.max,
        "PRIMER_MIN_TM": tm.min,
        "PRIMER_OPT_TM": tm.opt,
        "PRIMER_MAX_TM": tm.max,
        "PRIMER_MIN_GC": gc.min,
        "PRIMER_MAX_GC": gc.max,
        "PRIMER_PAIR_MAX_DIFF_TM": params.max_pair_tm_difference_c,
        "PRIMER_PRODUCT_SIZE_RANGE": f"{params.product_size_bp.min}-{params.product_size_bp.max}",
        "PRIMER_SALT_MONOVALENT": c.monovalent_mm,
        "PRIMER_SALT_DIVALENT": c.divalent_mm,
        "PRIMER_DNTP_CONC": c.dntp_mm,
        "PRIMER_DNA_CONC": c.oligo_nm,
        "PRIMER_TM_FORMULA": 1,
        "PRIMER_SALT_CORRECTIONS": 1,
        "PRIMER_THERMODYNAMIC_OLIGO_ALIGNMENT": 1,
        "PRIMER_THERMODYNAMIC_PARAMETERS_PATH": str(config) + os.sep,
    }
    if prepared["has_ambiguous_bases"]:
        settings["PRIMER_MAX_NS_ACCEPTED"] = 0
    if params.gc_clamp > 0:
        settings["PRIMER_GC_CLAMP"] = params.gc_clamp
    if params.max_poly_x is not None:
        settings["PRIMER_MAX_POLY_X"] = params.max_poly_x
    if params.fixed_forward_primer:
        settings["SEQUENCE_PRIMER"] = params.fixed_forward_primer
        settings["PRIMER_PICK_ANYWAY"] = 1
    if params.fixed_reverse_primer:
        settings["SEQUENCE_PRIMER_REVCOMP"] = params.fixed_reverse_primer
        settings["PRIMER_PICK_ANYWAY"] = 1
    if params.included_region:
        inc = params.included_region
        inc_len = inc.end - inc.start
        if rotation > 0:
            if inc.start < rotation < inc.end:
                raise ValueError("included_region cannot be split across a circular target rotation boundary")
            inc_start = (inc.start - rotation) % total_len
        else:
            inc_start = inc.start
        settings["SEQUENCE_INCLUDED_REGION"] = f"{inc_start},{inc_len}"
    if params.pick_internal_oligo:
        pl = params.probe_length_bp or ProbeLengthRange()
        pt = params.probe_tm_celsius or ProbeTmRange()
        settings.update(
            PRIMER_INTERNAL_MIN_SIZE=pl.min,
            PRIMER_INTERNAL_OPT_SIZE=pl.opt,
            PRIMER_INTERNAL_MAX_SIZE=pl.max,
            PRIMER_INTERNAL_MIN_TM=pt.min,
            PRIMER_INTERNAL_OPT_TM=pt.opt,
            PRIMER_INTERNAL_MAX_TM=pt.max,
            PRIMER_INTERNAL_MIN_GC=gc.min,
            PRIMER_INTERNAL_MAX_GC=gc.max,
            PRIMER_INTERNAL_SALT_MONOVALENT=c.monovalent_mm,
            PRIMER_INTERNAL_SALT_DIVALENT=c.divalent_mm,
            PRIMER_INTERNAL_DNTP_CONC=c.dntp_mm,
            PRIMER_INTERNAL_DNA_CONC=c.oligo_nm,
        )

    boundaries = resolve_exon_boundaries(prepared, params) if params.require_exon_junction else []
    if boundaries:
        # Primer3 expects the index of the base immediately before each boundary.
        rot_bounds = [((position - rotation) % total_len) for position in boundaries] if rotation else boundaries
        rot_bounds = [pos for pos in rot_bounds if pos > 0]
        if rot_bounds:
            settings.update(
                SEQUENCE_OVERLAP_JUNCTION_LIST=" ".join(str(position - 1) for position in rot_bounds),
                PRIMER_MIN_3_PRIME_OVERLAP_OF_JUNCTION=JUNCTION_MIN_3P,
                PRIMER_MIN_5_PRIME_OVERLAP_OF_JUNCTION=JUNCTION_MIN_5P,
            )
    excluded_list = list(params.excluded_segments)
    avoided_structures = None
    if params.avoid_template_hairpins:
        avoided_structures = scan_template_secondary_structures(
            prepared["sequence"],
            conditions=params.conditions,
            dg_threshold_kcal_mol=params.template_hairpin_max_dg_kcal_mol,
        )
        # Never mask bases inside an explicit user target interval; exclude folded flanking/binding regions.
        target_spans = [(seg.start, seg.end) for seg in (params.target.segments if params.target else ())]
        for reg in avoided_structures["regions"]:
            rs, re_ = int(reg["start"]), int(reg["end"])
            if any(not (re_ <= ts or rs >= te) for ts, te in target_spans):
                continue
            if 0 <= rs < re_ <= total_len:
                excluded_list.append(Segment(start=rs, end=re_))

    if target_tuple is not None:
        settings["SEQUENCE_TARGET"] = f"{target_tuple[0]},{target_tuple[1]}"
    if excluded_list:
        excl = _rotate_excluded(excluded_list, rotation, total_len)
        excl_str = " ".join(f"{s},{ln}" for s, ln in excl)
        settings["SEQUENCE_EXCLUDED_REGION"] = excl_str
        if params.pick_internal_oligo:
            settings["SEQUENCE_INTERNAL_EXCLUDED_REGION"] = excl_str

    raw_input = "".join(f"{k}={v}\n" for k, v in settings.items()) + "=\n"
    raw = run([bins["primer3_core"], "--strict_tags", "--default_version=2"], raw_input)
    fields = _parse_boulder(raw)
    try:
        count = int(fields["PRIMER_PAIR_NUM_RETURNED"])
        if not 0 <= count <= params.candidate_count:
            raise ValueError("Unexpected candidate count")
        candidates = [
            _candidate(fields, i, seq_for_p3, prepared["sequence"], rotation, params.pick_internal_oligo, params)
            for i in range(count)
        ]
        for pair in candidates:
            if boundaries:
                pair["exon_junction_evidence"] = junction_evidence(pair, boundaries)
                if not pair["exon_junction_evidence"]:
                    raise ValueError("The returned pair does not satisfy the junction requirement")
        explain = {
            "left": fields.get("PRIMER_LEFT_EXPLAIN", "fixed_primer" if params.fixed_forward_primer else ""),
            "right": fields.get("PRIMER_RIGHT_EXPLAIN", "fixed_primer" if params.fixed_reverse_primer else ""),
            "pair": fields["PRIMER_PAIR_EXPLAIN"],
        }
        if params.pick_internal_oligo and "PRIMER_INTERNAL_EXPLAIN" in fields:
            explain["internal"] = fields["PRIMER_INTERNAL_EXPLAIN"]
    except (ValueError, KeyError) as exc:
        raise RuntimeError("Invalid Primer3 candidate result") from exc

    warnings = ["REFERENCE_SPECIFICITY_NOT_CHECKED", "EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    if prepared["has_ambiguous_bases"]:
        warnings.append("AMBIGUOUS_TEMPLATE_BASES_MASKED")
    if prepared["molecule_type"] == "mRNA_as_cDNA":
        warnings.append("MRNA_DESIGNED_AS_CDNA")
    if prepared["topology"] == "circular":
        warnings.append("CIRCULAR_TEMPLATE_MODE")
    if params.five_prime_tail_forward or params.five_prime_tail_reverse:
        warnings.append("FIVE_PRIME_TAILS_MODELED_SEPARATELY_FROM_CORE")
    if boundaries:
        warnings.extend(["GENOMIC_DNA_BACKGROUND_NOT_CHECKED", "ISOFORM_COVERAGE_NOT_CHECKED"])
    if avoided_structures and avoided_structures["region_count"] > 0:
        warnings.append("TEMPLATE_SECONDARY_STRUCTURES_EXCLUDED")
    if fields.get("PRIMER_WARNING"):
        warnings.append(fields["PRIMER_WARNING"])

    annotation_obj = None
    if boundaries:
        annotation_obj = {
            "source": prepared["source_url"] or "sequence_annotations_or_user",
            "exon_boundaries": boundaries,
            "sha256": annotation_fingerprint(prepared, boundaries),
        }

    return {
        "engine": engine,
        "parameters": params.model_dump(),
        "default_version": 2,
        "reference_accession": prepared["accession"],
        "template_name": prepared["name"],
        "template_sha256": prepared["sha256"],
        "template_topology": prepared["topology"],
        "template_molecule_type": prepared["molecule_type"],
        "template_scope": "reviewed_catalog" if prepared["reviewed"] else "custom_sequence",
        **({"transcript_annotation": annotation_obj} if annotation_obj else {}),
        **({"avoided_template_structures": avoided_structures} if avoided_structures is not None else {}),
        "raw_input": raw_input,
        "raw_output": raw,
        "candidates": candidates,
        "explain": explain,
        "evidence": _evidence("template", "candidates_found" if candidates else "no_candidates", warnings),
    }


def analyze_oligos(params: ThermoParams, *, expected_engine_version: str | None = None) -> dict:
    """Run Primer3-py / full-chain MFE DNA thermodynamics & polymerase Tm on 1–3 DNA oligos."""
    conditions = conditions_kwargs(params.conditions, temp_c=params.temperature_c)

    pair = {"forward": params.forward}
    if params.reverse:
        pair["reverse"] = params.reverse
    if params.probe:
        pair["probe"] = params.probe

    warnings: list[str] = []
    if any(len(seq) > 60 for seq in pair.values()):
        warnings.append("OLIGO_OVER_60BP_FULL_CHAIN_MFE_FOLDED")
        warnings.append("OLIGO_OVER_60BP_3PRIME_WINDOW_THERMO")
    oligos = {}
    for side, sequence in pair.items():
        bio = oligo_biophysics(sequence)
        poly_tm = calc_polymerase_tm(sequence, params.conditions)
        tm = poly_tm["tm_c"]
        hp = thermo_struct(safe_calc_hairpin(sequence, output_structure=True, **conditions))
        hd = thermo_struct(safe_calc_homodimer(sequence, output_structure=True, **conditions))
        oligos[side] = {
            **bio,
            "tm_c": tm,
            "standard_tm_c": poly_tm["standard_tm_c"],
            "buffer_tm_shift_c": poly_tm["buffer_tm_shift_c"],
            "tm_model": poly_tm["tm_model"],
            "polymerase": poly_tm["polymerase"],
            "hairpin": hp,
            "homodimer": hd,
        }
        if bio["gc_percent"] < 35 or bio["gc_percent"] > 65:
            warnings.append(f"{side.upper()}_EXTREME_GC")
        if bio["max_homopolymer"] >= 5:
            warnings.append(f"{side.upper()}_HOMOPOLYMER_RUN")
        if hp["structure_found"] and (hp["delta_g_kcal_mol"] or 0) <= -3.0:
            warnings.append(f"{side.upper()}_STABLE_HAIRPIN")
        if hd["structure_found"] and (hd["delta_g_kcal_mol"] or 0) <= -6.0:
            warnings.append(f"{side.upper()}_STABLE_HOMODIMER")

    hetero = None
    end_stability = None
    delta_tm = None
    kinetics = None
    if params.reverse:
        hetero = thermo_struct(safe_calc_heterodimer(params.forward, params.reverse, output_structure=True, **conditions))
        end_stability = {
            "forward_on_reverse": thermo_struct(safe_calc_end_stability(params.forward, params.reverse, **conditions)),
            "reverse_on_forward": thermo_struct(safe_calc_end_stability(params.reverse, params.forward, **conditions)),
        }
        delta_tm = round(abs(oligos["forward"]["tm_c"] - oligos["reverse"]["tm_c"]), 3)
        kinetics = predict_pcr_kinetics(params.forward, params.reverse, params.conditions)
        if delta_tm > 3.0:
            warnings.append("PAIR_TM_DIFFERENCE_GT_3C")
        if hetero["structure_found"] and (hetero["delta_g_kcal_mol"] or 0) <= -6.0:
            warnings.append("STABLE_HETERODIMER")

    probe_interactions = None
    if params.probe:
        probe_interactions = {
            "forward_probe": thermo_struct(safe_calc_heterodimer(params.forward, params.probe, output_structure=True, **conditions)),
        }
        if params.reverse:
            probe_interactions["reverse_probe"] = thermo_struct(
                safe_calc_heterodimer(params.reverse, params.probe, output_structure=True, **conditions)
            )

    lib_ver = expected_engine_version or capabilities()["thermodynamics"].get("version")
    return {
        "oligos": oligos,
        "heterodimer": hetero,
        "three_prime_stability": end_stability,
        "delta_tm_c": delta_tm,
        **({"pcr_kinetics": kinetics} if kinetics else {}),
        **({"probe_interactions": probe_interactions} if probe_interactions else {}),
        "parameters": params.model_dump(),
        "engine": {
            "name": "primer3-py",
            "version": metadata.version("primer3-py"),
            "libprimer3_version": lib_ver,
            "long_oligo_folding": folding_capability()["primary_engine"],
            "tm_model": oligos["forward"]["tm_model"],
        },
        "evidence": _evidence("oligonucleotide", "structures_analyzed", warnings),
    }


def _find_oligo_bindings(
    sequence: str,
    oligo: str,
    *,
    side: str,
    subject: str,
    topology: str,
    max_mismatches: int,
    three_prime_exact: int,
    hits: list[dict],
) -> bool:
    n = len(sequence)
    k = len(oligo)
    if k > n:
        return False
    circular = topology == "circular"
    haystack = sequence + sequence[:k - 1] if circular else sequence
    limit = n if circular else n - k + 1
    truncated = False
    risk_cache: dict[str, dict] = {}

    def _binding_risk(target_5to3: str) -> dict:
        cached = risk_cache.get(target_5to3)
        if cached is None:
            cached = score_primer_binding_risk(oligo, target_5to3)
            risk_cache[target_5to3] = cached
        return cached

    for strand, word in ((1, oligo), (-1, reverse_complement(oligo))):
        strand_count = 0
        if max_mismatches == 0:
            pos = haystack.find(word)
            while pos != -1 and pos < limit:
                if strand_count >= MAX_PCR_HITS_PER_STRAND:
                    truncated = True
                    break
                end_pos = (pos + k) % n if circular and pos + k > n else pos + k
                wraps = circular and (pos + k > n)
                risk = _binding_risk(oligo)
                hit = {
                    "id": str(len(hits) + 1),
                    "subject": subject,
                    "primer": side,
                    "strand": strand,
                    "start": pos,
                    "end": end_pos,
                    "length_bp": k,
                    "mismatches": 0,
                    "three_prime_mismatches": 0,
                    **risk,
                }
                if wraps:
                    hit["wraps_origin"] = True
                hits.append(hit)
                strand_count += 1
                pos = haystack.find(word, pos + 1)
        elif three_prime_exact == 0:
            # Allow mismatches anywhere (including the 3' terminal nucleotide) via exact pigeonhole seeding.
            for pos, mm in find_mismatched_positions(haystack, word, limit, max_mismatches):
                if strand_count >= MAX_PCR_HITS_PER_STRAND:
                    truncated = True
                    break
                window = haystack[pos:pos + k]
                end_pos = (pos + k) % n if circular and pos + k > n else pos + k
                wraps = circular and (pos + k > n)
                target_5to3 = window if strand == 1 else reverse_complement(window)
                risk = _binding_risk(target_5to3)
                hit = {
                    "id": str(len(hits) + 1),
                    "subject": subject,
                    "primer": side,
                    "strand": strand,
                    "start": pos,
                    "end": end_pos,
                    "length_bp": k,
                    "mismatches": mm,
                    "three_prime_mismatches": risk["three_prime_5nt_mismatches"],
                    **risk,
                }
                if wraps:
                    hit["wraps_origin"] = True
                hits.append(hit)
                strand_count += 1
        else:
            # Anchor at the 3' end of the primer (tail of word on +1 strand, head of word on -1 strand).
            anchor_len = min(three_prime_exact, k)
            anchor = word[-anchor_len:] if strand == 1 else word[:anchor_len]
            anchor_offset = (k - anchor_len) if strand == 1 else 0
            search_pos = haystack.find(anchor)
            seen_starts = set()
            while search_pos != -1:
                pos = search_pos - anchor_offset
                if 0 <= pos < limit and pos not in seen_starts:
                    window = haystack[pos:pos + k]
                    if len(window) == k:
                        mm = sum(a != b for a, b in zip(window, word))
                        if mm <= max_mismatches:
                            if strand_count >= MAX_PCR_HITS_PER_STRAND:
                                truncated = True
                                break
                            seen_starts.add(pos)
                            end_pos = (pos + k) % n if circular and pos + k > n else pos + k
                            wraps = circular and (pos + k > n)
                            target_5to3 = window if strand == 1 else reverse_complement(window)
                            risk = _binding_risk(target_5to3)
                            hit = {
                                "id": str(len(hits) + 1),
                                "subject": subject,
                                "primer": side,
                                "strand": strand,
                                "start": pos,
                                "end": end_pos,
                                "length_bp": k,
                                "mismatches": mm,
                                "three_prime_mismatches": risk["three_prime_5nt_mismatches"],
                                **risk,
                            }
                            if wraps:
                                hit["wraps_origin"] = True
                            hits.append(hit)
                            strand_count += 1
                search_pos = haystack.find(anchor, search_pos + 1)
    return truncated


def simulate_pcr(
    sequence: str,
    forward: str,
    reverse: str,
    *,
    topology: str = "linear",
    subject: str = "template",
    product_min: int = 1,
    product_max: int = 2000,
    max_mismatches: int = 0,
    three_prime_exact: int = 5,
    include_amplicon_sequence: bool = True,
) -> dict:
    """In-silico PCR on any linear or circular DNA sequence with optional 3'-anchored mismatches."""
    seq = re.sub(r"[ \t\r\n\f\v]+", "", sequence).upper()
    fwd = forward.strip().upper()
    rev = reverse.strip().upper()
    if not seq or not re.fullmatch(r"[ACGTRYSWKMBDHVN]+", seq):
        raise ValueError("Template must contain valid IUPAC DNA bases")
    if topology not in {"linear", "circular"}:
        raise ValueError("Topology must be linear or circular")

    hits: list[dict] = []
    hits_truncated = False
    for side, oligo in (("forward", fwd), ("reverse", rev)):
        if _find_oligo_bindings(
            seq, oligo, side=side, subject=subject, topology=topology,
            max_mismatches=max_mismatches, three_prime_exact=three_prime_exact, hits=hits,
        ):
            hits_truncated = True

    n = len(seq)
    left_hits = [h for h in hits if h["strand"] == 1]
    right_hits = [h for h in hits if h["strand"] == -1]

    # Collect lightweight candidate tuples before slicing sequences or running amplicon thermodynamics,
    # keeping tandem-repeat / 100 kb templates fast and deterministic.
    candidates: list[tuple[int, int, int, int, bool, int, str, str]] = []
    if topology == "linear":
        right_by_primer: dict[str, tuple[list[int], list[dict]]] = {}
        for side in ("forward", "reverse"):
            side_rights = sorted((h for h in right_hits if h["primer"] == side), key=lambda item: item["start"])
            right_by_primer[side] = ([h["start"] for h in side_rights], side_rights)
        for left in left_hits:
            other = "reverse" if left["primer"] == "forward" else "forward"
            starts, side_rights = right_by_primer[other]
            if not side_rights:
                continue
            idx = bisect_left(starts, left["end"])
            left_start = left["start"]
            left_mm = left["mismatches"]
            prod_strand = 1 if left["primer"] == "forward" else -1
            for right in side_rights[idx:]:
                if right["start"] - left_start > product_max:
                    break
                length = right["end"] - left_start
                if product_min <= length <= product_max:
                    candidates.append((
                        left_mm + right["mismatches"],
                        length,
                        left_start,
                        right["end"],
                        False,
                        prod_strand,
                        left["id"],
                        right["id"],
                    ))
    else:
        for left in left_hits:
            left_start = left["start"]
            left_len = left["length_bp"]
            left_mm = left["mismatches"]
            left_primer = left["primer"]
            prod_strand = 1 if left_primer == "forward" else -1
            for right in right_hits:
                if left_primer == right["primer"]:
                    continue
                # Forward circular distance from left.start to right.end
                right_end_mod = right["end"] % n
                dist = (right_end_mod - left_start) % n
                if dist == 0:
                    dist = n
                if dist < left_len + right["length_bp"]:
                    continue
                if product_min <= dist <= product_max:
                    wraps = (left_start + dist) > n
                    candidates.append((
                        left_mm + right["mismatches"],
                        dist,
                        left_start,
                        right["end"],
                        wraps,
                        prod_strand,
                        left["id"],
                        right["id"],
                    ))

    products_truncated = len(candidates) > MAX_PCR_PRODUCTS
    if products_truncated:
        selected = nsmallest(MAX_PCR_PRODUCTS, candidates, key=lambda item: (item[0], item[1], item[2]))
    else:
        candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        selected = candidates

    products: list[dict] = []
    amp_thermo_cache: dict[str, dict] = {}
    for total_mm, length, start, end, wraps, prod_strand, left_id, right_id in selected:
        prod: dict = {
            "subject": subject,
            "start": start,
            "end": end,
            "strand": prod_strand,
            "length_bp": length,
            "hit_ids": [left_id, right_id],
            "total_mismatches": total_mm,
        }
        if wraps:
            prod["wraps_origin"] = True
        if include_amplicon_sequence:
            if length <= MAX_AMPLICON_SEQ_RETURN:
                amp_seq = circular_slice(seq, start, length) if wraps else seq[start:end]
                prod["amplicon_sequence"] = amp_seq
                if length <= 5000 and re.fullmatch(r"[ACGT]+", amp_seq):
                    amp_th = amp_thermo_cache.get(amp_seq)
                    if amp_th is None and len(amp_thermo_cache) < MAX_PCR_UNIQUE_THERMO:
                        amp_th = predict_amplicon_thermo(amp_seq)
                        amp_thermo_cache[amp_seq] = amp_th
                    if amp_th is not None:
                        prod["amplicon_tm_c"] = amp_th["amplicon_tm_c"]
                        prod["amplicon_gc_percent"] = amp_th["amplicon_gc_percent"]
                        prod["amplicon_hairpin"] = amp_th["amplicon_hairpin"]
            else:
                prod["amplicon_sequence_truncated"] = True
        products.append(prod)

    warnings = ["TEMPLATE_ONLY"]
    warnings.append("EXACT_MATCHES_ONLY" if max_mismatches == 0 else f"MISMATCH_TOLERANT_UP_TO_{max_mismatches}")
    if topology == "circular":
        warnings.append("CIRCULAR_TEMPLATE_MODE")
    if hits_truncated:
        warnings.append("HITS_TRUNCATED")
    if products_truncated:
        warnings.append("PRODUCTS_TRUNCATED")
    return {
        "hits": hits,
        "products": products,
        "topology": topology,
        "template_length": n,
        "evidence": _evidence("template", "products_found" if products else "no_products_observed", warnings),
    }
