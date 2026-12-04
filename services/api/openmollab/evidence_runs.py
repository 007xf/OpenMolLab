"""Project-scoped immutable archives of acquired laboratory measurements."""

import gzip
import hashlib
import importlib.metadata
import io
import json
import platform
import re
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from . import __version__, rna_count_merge, rna_index, schema
from .primer_library import get_saved_pair
from .sequences import ensure_active_project, ensure_project
from .storage import (
    ApiError,
    attachment_file_response,
    attachment_response,
    canonical,
    load_strict_json,
    now,
    sha256,
    store_for,
    uid,
)

router = APIRouter(tags=["Experiment evidence archive"])
Kind = Literal["sanger", "qpcr", "sanger_assembly", "whole_plasmid", "elisa", "dpcr", "gel", "fastq_qc", "single_cell_qc",
               "fastq_alignment", "single_cell_downstream", "rna_seq", "single_cell_expression", "single_cell_umi",
               "rna_transcript_quant", "rna_count_merge", "bulk_rna_de"]
Artifact = Literal["input", "result", "source", "bam", "bam_index", "matrix", "droplet_analysis"]
Label = Annotated[str, Form(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
PairId = Annotated[str | None, Form(min_length=1, max_length=128)]

CONFIGURED_KINDS = {"dpcr", "gel", "single_cell_qc"}
RNA_TABLE_KINDS = {"rna_transcript_quant", "rna_count_merge", "bulk_rna_de"}
MANIFEST_KINDS = {"fastq_qc", "fastq_alignment", "rna_seq", "single_cell_umi"} | RNA_TABLE_KINDS
MATRIX_KINDS = {"single_cell_qc", "single_cell_downstream"}
ASSESSMENT_KINDS = MANIFEST_KINDS | MATRIX_KINDS | {"single_cell_expression"}
REUSABLE_KINDS = CONFIGURED_KINDS | ASSESSMENT_KINDS
MEDIA_FORMATS = {
    **{kind: {"text/plain": "mtx", "application/gzip": "mtx.gz", "application/zip": "zip"} for kind in MATRIX_KINDS},
    "single_cell_expression": {"application/zip": "zip"},
    "dpcr": {"application/xml": "xml", "application/zip": "rdml"},
    "gel": {"image/png": "png", "image/jpeg": "jpg", "image/tiff": "tiff"},
}

INPUT_LIMITS = {
    **dict.fromkeys(MANIFEST_KINDS, 32 * 1024),
    **dict.fromkeys(MATRIX_KINDS, 32 * 1024 * 1024),
    "single_cell_expression": 40 * 1024 * 1024 + 1024,
    "rna_count_merge": 256 * 1024,
    "dpcr": 8 * 1024 * 1024,
    "gel": 8 * 1024 * 1024,
    "elisa": 1024 * 1024,
    "sanger": 2 * 1024 * 1024,
    "qpcr": 1024 * 1024,
    "sanger_assembly": 8 * 1024 * 1024,
    "whole_plasmid": 8 * 1024 * 1024,
}
INPUT_TYPES = {
    **dict.fromkeys(MANIFEST_KINDS, "application/json"),
    "elisa": "text/csv",
    "sanger": "application/octet-stream",
    "qpcr": "application/json",
    "sanger_assembly": "application/json",
    "whole_plasmid": "application/json",
}
SOURCE_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".rdml": "application/zip",
    ".rdm": "application/zip",
    ".xml": "application/xml",
    ".ab1": "application/octet-stream",
    ".json": "application/json",
}
RESULT_LIMIT = 12 * 1024 * 1024
BAM_MEDIA_TYPE = "application/x-bam"
MEX_FILENAMES = ("matrix.mtx.gz", "features.tsv.gz", "barcodes.tsv.gz")

SCHEMA = schema.EVIDENCE_RUNS_SCHEMA


class DropletDescriptor(BaseModel):
    filename: Literal["droplet-analysis.zip"]
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(strict=True, gt=0)


class Provenance(BaseModel):
    archive_schema_version: Literal[1] = 1
    algorithm: str
    parser_version: str
    openmollab_version: str
    dependencies: dict[str, str]
    instrument: str | None = None
    input_sha256: str
    result_encoding: str = "UTF-8 canonical JSON, schema 1"
    result_class: Literal["measured_data_summary"] = "measured_data_summary"
    source_filename: str | None = None
    source_format: str | None = None
    source_sha256: str | None = None
    source_size: int | None = None
    source_media_type: str | None = None
    converter_provenance: dict[str, Any] | None = None
    bam_index: rna_index.CsiDescriptor | None = Field(default=None, exclude_if=lambda value: value is None)
    droplet_analysis: DropletDescriptor | None = Field(default=None, exclude_if=lambda value: value is None)


class ArchivedRun(BaseModel):
    id: str
    project_id: str
    saved_pair_id: str | None
    kind: Kind
    label: str
    filename: str
    input_media_type: str
    input_sha256: str
    input_size: int
    result_sha256: str
    result_size: int
    provenance: Provenance
    created_at: str
    detail_url: str
    artifacts: dict[Artifact, str]


class EvidencePage(BaseModel):
    items: list[ArchivedRun]
    total: int
    limit: int
    offset: int


class RunDetails(ArchivedRun):
    result: dict[str, Any] = Field(description="Immutable acquired measurement and analysis summary.")


def input_type(kind: str, analysis: dict) -> str:
    if kind in MEDIA_FORMATS:
        media = analysis.get("input_media_type")
        if not isinstance(media, str) or media not in MEDIA_FORMATS[kind]:
            raise ValueError("The source file media type and evidence kind disagree.")
        return media
    return INPUT_TYPES[kind]


def result_limit(kind: str) -> int:
    return rna_count_merge.MAX_REPORT_BYTES if kind in RNA_TABLE_KINDS else RESULT_LIMIT


def assessment_metadata(kind: str, analysis: dict) -> tuple[str, str, dict]:
    algorithm = {
        "single_cell_qc": "sparse_count_matrix_qc", "fastq_qc": "streamed_fastq_qc",
        "single_cell_downstream": "sparse_log_normalization_pca_kmeans", "fastq_alignment": "minimap2_short_read_counts",
        "rna_seq": "minimap2_spliced_short_read_gene_counts",
        "rna_transcript_quant": "transcript_compatibility_em",
        "rna_count_merge": "compatible_rna_count_table_merge",
        "bulk_rna_de": "normalized_log_expression_bulk_condition_model",
        "single_cell_umi": "transcriptome_gene_assignment_exact_umi_collapsing",
        "single_cell_expression": analysis["method"]["test"] if kind == "single_cell_expression" else "",
    }[kind]
    libraries = {"fastq_qc": ("numpy",), "fastq_alignment": ("mappy",),
                 "single_cell_qc": (), "single_cell_downstream": ("numpy", "scipy"),
                 "rna_seq": ("mappy", "pysam"), "single_cell_expression": ("numpy", "scipy"), "single_cell_umi": ("mappy",),
                 "rna_transcript_quant": ("mappy", "numpy"), "rna_count_merge": (), "bulk_rna_de": ("numpy", "scipy")}[kind]
    if kind == "bulk_rna_de" and analysis["method"]["test"] == "negative_binomial_glm_wald":
        algorithm = "negative_binomial_bulk_condition_model"
    if kind == "single_cell_umi" and analysis["analysis_version"] in {"single_cell_umi_v3", "single_cell_umi_v4"}:
        libraries += ("numpy", "scipy")
    deps = {"python": platform.python_version(), **{package: importlib.metadata.version(package) for package in libraries}}
    return algorithm, analysis["analysis_version"], deps


def alignment_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.fastq-alignment-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"], "engine": analysis["engine"]}


def validate_alignment_manifest(raw: bytes, analysis: dict) -> None:
    manifest = alignment_manifest(analysis)
    if load_strict_json(raw) != manifest or analysis.get("status") != "alignment_complete":
        raise ValueError("FASTQ alignment and source manifest disagree.")
    layouts = {"single_end": ["read"], "paired_end": ["read1", "read2"]}
    layout = analysis.get("layout")
    expected = layouts.get(layout) if isinstance(layout, str) else None
    sources = manifest["sources"]
    if expected is None or not isinstance(sources, list):
        raise ValueError("Invalid FASTQ alignment layout or source descriptors.")
    roles = [item["role"] for item in sources]
    if roles not in [expected + ["reference"], expected + ["reference", "features"]]:
        raise ValueError("Invalid FASTQ alignment source order or roles.")
    for item in sources:
        if not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] < 1:
            raise ValueError("Invalid FASTQ alignment source descriptor.")
    for key in ("contig_counts", "feature_counts", "alignments"):
        if not isinstance(analysis[key], list):
            raise TypeError("Invalid FASTQ alignment result table.")


def fastq_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.fastq-qc-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"]}


def rna_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.rna-seq-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"], "engine": analysis["engine"]}


def transcript_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.rna-transcript-quant-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"], "reference": analysis["reference"], "engine": analysis["engine"]}


def bulk_rna_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.bulk-rna-de-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"]}


def validate_rna_table_manifest(kind: str, raw: bytes, analysis: dict) -> None:
    if kind == "rna_transcript_quant":
        expected = transcript_manifest(analysis)
        statuses = {"transcript_quant_complete", "partial_analysis"}
        for key, role in (("transcriptome_sha256", "transcriptome"), ("transcript_map_sha256", "transcript_map")):
            matches = [item["sha256"] for item in analysis["sources"] if item["role"] == role]
            if matches != [analysis["reference"][key]]:
                raise ValueError("The transcript reference digests and source metadata disagree.")
        descriptors = analysis["sources"]
    elif kind == "bulk_rna_de":
        expected = bulk_rna_manifest(analysis)
        statuses = {"bulk_rna_de_complete", "partial_analysis"}
        descriptors = analysis["sources"]
        if [row["role"] for row in descriptors] != ["count_merge", "metadata"]:
            raise ValueError("Bulk RNA differential expression requires merged counts and sample metadata.")
    else:
        expected = rna_count_merge.manifest_for(analysis)
        statuses = {"rna_count_merge_complete"}
        descriptors = analysis["samples"]
    if (load_strict_json(raw) != expected or analysis["status"] not in statuses
            or any(not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] < 1
                   for item in descriptors)):
        raise ValueError("RNA source manifest and frozen result disagree.")


def droplet_descriptor(analysis: dict) -> DropletDescriptor | None:
    value = analysis.get("derived_outputs", {}).get("droplet-analysis.zip")
    return DropletDescriptor.model_validate(value) if value is not None else None


def validate_droplet_archive(analysis: dict, droplets: bytes | Path | None, descriptor: DropletDescriptor | None) -> None:
    expected = droplet_descriptor(analysis)
    if (expected != descriptor or (droplets is None) != (expected is None)
            or ("cell_calling" in analysis) != (expected is not None)):
        raise ValueError("The derived droplet ZIP and frozen result disagree.")
    if expected is None or droplets is None:
        return
    if isinstance(droplets, bytes) and (sha256(droplets), len(droplets)) != (expected.sha256, expected.bytes):
        raise ValueError("The derived droplet ZIP failed its checksum.")
    names = {"cell-calls.csv", "called-matrix.zip"}
    if analysis.get("ambient_correction", {}).get("status") == "complete":
        names.update(("ambient-profile.csv", "corrected-matrix.zip"))
    if "doublet_detection" in analysis:
        names.add("doublet-scores.csv")
    if "homotypic_doublet_detection" in analysis:
        names.add("homotypic-doublet-scores.csv")

    def match_members(bundle: ZipFile, wanted: set[str]) -> None:
        members = bundle.infolist()
        if (len(members) != len(wanted) or {entry.filename for entry in members} != wanted
                or any(entry.compress_type != ZIP_STORED or entry.file_size != entry.compress_size for entry in members)):
            raise ValueError("The archived droplet ZIP has unexpected members.")

    try:
        source = io.BytesIO(droplets) if isinstance(droplets, bytes) else droplets
        with ZipFile(source) as bundle:
            match_members(bundle, names)
            for name in sorted(names):
                if name.endswith(".zip"):
                    with bundle.open(name) as member, ZipFile(member) as mex:
                        match_members(mex, set(MEX_FILENAMES))
                        if isinstance(droplets, bytes) and mex.testzip() is not None:
                            raise ValueError("An archived derived MEX member failed its CRC.")
            if isinstance(droplets, bytes) and bundle.testzip() is not None:
                raise ValueError("An archived droplet member failed its CRC.")
    except (BadZipFile, RuntimeError, OSError, NotImplementedError) as exc:
        raise ValueError("The archived droplet matrices could not be read.") from exc


def umi_manifest(analysis: dict) -> dict:
    return {"schema": "openmollab.single-cell-umi-source/v1", "sources": analysis["sources"],
            "analysis_options": analysis["analysis_options"], "engine": analysis["engine"]}


def validate_umi_archive(raw: bytes, analysis: dict, matrix: bytes | Path) -> None:
    if load_strict_json(raw) != umi_manifest(analysis) or analysis["status"] not in {"umi_count_complete", "partial_analysis"}:
        raise ValueError("UMI source manifest and result disagree.")
    if [item["role"] for item in analysis["sources"]] != ["read1", "read2", "transcriptome", "transcript_map", "barcode_whitelist"]:
        raise ValueError("Unexpected UMI input roles.")
    for item in analysis["sources"]:
        if not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] < 1:
            raise ValueError("Invalid UMI source descriptor.")
    descriptors = analysis["matrix"]
    if set(descriptors) != {*MEX_FILENAMES, "matrix.zip"}:
        raise ValueError("The MEX result description is incomplete.")
    for info in descriptors.values():
        if not re.fullmatch(r"[0-9a-f]{64}", info["sha256"]) or type(info["bytes"]) is not int or info["bytes"] < 1:
            raise ValueError("Invalid UMI matrix descriptor.")
    source = matrix if isinstance(matrix, Path) else io.BytesIO(matrix)
    if isinstance(matrix, bytes) and (sha256(matrix), len(matrix)) != (descriptors["matrix.zip"]["sha256"], descriptors["matrix.zip"]["bytes"]):
        raise ValueError("The MEX archive bytes disagree with the UMI result.")
    try:
        with ZipFile(source) as envelope:
            members = envelope.infolist()
            if (len(members) != 3 or {entry.filename for entry in members} != set(MEX_FILENAMES)
                    or any(item.compress_type != ZIP_STORED or item.file_size != item.compress_size
                           or item.file_size != descriptors[item.filename]["bytes"] for item in members)):
                raise ValueError("The MEX archive does not contain the declared count matrix and labels.")
            if not isinstance(matrix, Path):
                for entry in members:
                    with envelope.open(entry) as stream:
                        digest = hashlib.sha256()
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    if digest.hexdigest() != descriptors[entry.filename]["sha256"]:
                        raise ValueError("An archived MEX member failed its checksum.")
    except (BadZipFile, RuntimeError, OSError, NotImplementedError) as exc:
        raise ValueError("The archived MEX matrices could not be read.") from exc


def validate_rna_archive(raw: bytes, analysis: dict, bam: bytes | Path, *, index: bytes | None = None,
                         archived_index: rna_index.CsiDescriptor | None = None, verify_records: bool = False) -> None:
    if load_strict_json(raw) != rna_manifest(analysis) or analysis.get("status") != "rna_seq_complete":
        raise ValueError("RNA-seq analysis and original-source manifest disagree.")
    roles = {"single_end": ["read"], "paired_end": ["read1", "read2"]}.get(analysis["layout"])
    sources = analysis["sources"]
    if roles is None or [source["role"] for source in sources] != roles + ["reference", "annotation"]:
        raise ValueError("RNA-seq source roles do not match the read layout.")
    for source in sources:
        if not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]) or type(source["bytes"]) is not int or source["bytes"] < 1:
            raise ValueError("Invalid RNA-seq source descriptor.")
    expected = analysis["bam"]
    found_size = bam.stat().st_size if isinstance(bam, Path) else len(bam)
    count = expected["records"]
    if ((isinstance(bam, bytes) and expected["sha256"] != sha256(bam)) or not re.fullmatch(r"[0-9a-f]{64}", expected["sha256"])
            or expected["bytes"] != found_size or expected["format"] != "bam"
            or expected["sorting"] != "coordinate" or type(count) is not int or count < 1
            or count != analysis["summary"]["read_count"]):
        raise ValueError("The BAM bytes disagree with the RNA-seq result.")
    try:
        with gzip.GzipFile(filename=str(bam) if isinstance(bam, Path) else None,
                           fileobj=None if isinstance(bam, Path) else io.BytesIO(bam), mode="rb") as stream:
            if stream.read(4) != b"BAM\x01":
                raise ValueError("The archived alignment lacks a BAM header.")
    except (OSError, EOFError) as exc:
        raise ValueError("The archived alignment lacks a readable BAM header.") from exc
    index_description = analysis.get("bam_index")
    if analysis["analysis_version"] != "rna_seq_v1" or index_description is not None or archived_index is not None or index is not None:
        if archived_index is None or index is None or archived_index.model_dump() != index_description:
            raise ValueError("The archived RNA-seq alignment is missing its matching CSI sidecar.")
        rna_index.validate(index, archived_index, expected["sha256"])
    if verify_records:
        if isinstance(bam, Path):
            raise ValueError("Full archive record verification expects portable BAM bytes.")
        _verify_bam_records(bam, count, index)


def _verify_bam_records(bam: bytes, expected: int, index: bytes | None) -> None:
    import pysam

    with TemporaryDirectory(prefix="openmollab-verify-bam-") as temp:
        path = Path(temp) / "archive.bam"
        path.write_bytes(bam)
        try:
            with pysam.AlignmentFile(str(path), "rb") as source:
                if source.header.to_dict().get("HD", {}).get("SO") != "coordinate":
                    raise ValueError("The archived BAM lacks a coordinate-sorted header.")
                previous = (-1, -1)
                count = 0
                for record in source.fetch(until_eof=True):
                    count += 1
                    current = (record.reference_id if record.reference_id >= 0 else source.nreferences,
                               record.reference_start)
                    if count > expected or current < previous:
                        raise ValueError("Archived BAM records do not match the declared count or coordinate order.")
                    previous = current
                if count != expected:
                    raise ValueError("Archived BAM records do not match the declared count.")
        except OSError as exc:
            raise ValueError("The archived BAM records cannot be read.") from exc
        if index is not None:
            rna_index.verify_lookup(path, index)


def expression_bundle(matrix: bytes, metadata: bytes) -> bytes:
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr(ZipInfo("matrix.input"), matrix)
        archive.writestr(ZipInfo("cell-metadata.tsv"), metadata)
    return stream.getvalue()


def validate_expression_archive(raw: bytes, analysis: dict, *, parse: bool) -> None:
    from . import single_cell_qc

    expected = {"matrix.input": single_cell_qc.MAX_BYTES, "cell-metadata.tsv": 8 * 1024 * 1024}
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if (len(members) != len(expected) or {x.filename for x in members} != expected.keys()
                    or any(not 0 < x.file_size <= expected[x.filename] for x in members)):
                raise ValueError("The expression archive is missing its exact matrix and metadata members.")
            matrix = archive.read("matrix.input")
            metadata = archive.read("cell-metadata.tsv")
    except (OSError, BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("The archived expression inputs are not a readable ZIP.") from exc
    if (analysis["status"] not in {"expression_complete", "partial_analysis"}
            or analysis["source_sha256"] != sha256(matrix)
            or analysis["source_files"]["metadata"] != {"filename": "cell-metadata.tsv", "bytes": len(metadata),
                                                        "sha256": sha256(metadata)}):
        raise ValueError("Archived expression inputs and reported digests disagree.")
    if parse:
        qc = single_cell_qc.analyze(matrix, orientation=analysis["analysis_options"]["orientation"])
        if qc["source_files"] != {key: value for key, value in analysis["source_files"].items() if key != "metadata"}:
            raise ValueError("Archived expression matrix members and reported digests disagree.")


def validate_fastq_manifest(raw: bytes, analysis: dict) -> None:
    manifest = fastq_manifest(analysis)
    if load_strict_json(raw) != manifest or analysis.get("status") != "qc_complete":
        raise ValueError("FASTQ archive report and original-source manifest disagree.")
    sources = manifest["sources"]
    reads = analysis.get("reads")
    roles = ["read"] if analysis.get("layout") == "single_end" else ["read1", "read2"]
    if not isinstance(sources, list) or not isinstance(reads, list) or not len(sources) == len(reads) == len(roles):
        raise ValueError("Malformed FASTQ result profiles or source list.")
    for source, profile, role in zip(sources, reads, roles, strict=True):
        if (source["role"] != role or profile["role"] != role
                or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
                or type(source["bytes"]) is not int or source["bytes"] < 1
                or type(profile["read_count"]) is not int or profile["read_count"] < 1
                or type(profile["base_count"]) is not int or profile["base_count"] < profile["read_count"]):
            raise ValueError("Malformed FASTQ source descriptors and profiles.")
    if analysis["combined"] != {key: sum(row[key] for row in reads) for key in ("read_count", "base_count")}:
        raise ValueError("FASTQ per-file results and totals disagree.")


def parse_measurement(kind, raw, analysis_options=None):
    if kind in RNA_TABLE_KINDS:
        raise ApiError(422, "USE_RNA_TABLE_WORKFLOW", "Run rna-transcript-quant, rna-count-merge or bulk-rna-de with their local inputs.")
    if kind == "rna_seq":
        raise ApiError(422, "USE_RNA_SEQ", "Run rna-seq or analyze_rna_seq with FASTQ, reference FASTA and annotation GTF.")
    if kind == "single_cell_umi":
        raise ApiError(422, "USE_SINGLE_CELL_UMI", "Run single-cell-umi or count_single_cell_umis with paired FASTQ and transcriptome inputs.")
    if kind == "single_cell_expression":
        raise ApiError(422, "USE_SINGLE_CELL_EXPRESSION", "Run single-cell-expression or analyze_single_cell_expression with a matrix and metadata.")
    if kind == "fastq_alignment":
        raise ApiError(422, "USE_FASTQ_ALIGN", "Run fastq-align or the align_fastq MCP tool to align local reads.")
    if kind == "single_cell_downstream":
        raise ApiError(422, "USE_SINGLE_CELL_ANALYZE", "Run single-cell-analyze or analyze_single_cell_downstream.")
    if kind == "fastq_qc":
        raise ApiError(422, "USE_FASTQ_QC", "Use the fastq-qc command or analyze_fastq_qc MCP tool to analyze local reads.")
    if kind == "single_cell_qc":
        from . import single_cell_qc

        opts = {} if analysis_options is None else analysis_options
        if not isinstance(opts, dict) or set(opts) - {"orientation", "mitochondrial_prefix"}:
            raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Use orientation and optional mitochondrial_prefix.")
        analysis = single_cell_qc.analyze(raw, **opts)
        return analysis, *assessment_metadata(kind, analysis)
    if kind in CONFIGURED_KINDS:
        if analysis_options is None:
            analysis_options = {}
        if not isinstance(analysis_options, dict):
            raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Analysis options must be a JSON object.")
        modules: tuple[str, ...]
        if kind == "gel":
            from . import gel_image

            options = gel_image.GelImageOptions.model_validate(analysis_options)
            analysis = gel_image.analyze(raw, options)
            analysis["analysis_options"] = options.model_dump(mode="json", exclude_none=True)
            algorithm, modules = "gel_image_band_recognition", ("numpy", "scipy", "pillow")
        else:
            from . import dpcr

            allowed = {"experiment", "run", "assay"}
            if (set(analysis_options) - allowed or any(
                not isinstance(value, str) or not 1 <= len(value) <= 100 for value in analysis_options.values()
            )):
                raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Use exact dPCR experiment, run and assay IDs.")
            analysis = dpcr.analyze(raw, **analysis_options)
            analysis["analysis_options"] = {key: analysis[key] for key in ("experiment", "run", "assay")}
            algorithm, modules = "dpcr_poisson_partition", ("scipy",)
        return analysis, algorithm, analysis["analysis_version"], {
            "python": platform.python_version(), **{name: importlib.metadata.version(name) for name in modules}
        }

    if kind == "elisa":
        from .elisa import analyze

        analysis = analyze(raw)
        return analysis, "elisa_od450_four_parameter_logistic", analysis["analysis_version"], {
            "python": platform.python_version(), "scipy": importlib.metadata.version("scipy"),
            "numpy": importlib.metadata.version("numpy"),
        }

    if kind == "sanger":
        from .sanger import parse_trace

        result = parse_trace(raw)
        return result, "sanger_trace", str(result["parser_version"]), {"python": platform.python_version()}

    if kind == "sanger_assembly":
        from .sanger import SangerAssemblyInput

        try:
            validated_asm = SangerAssemblyInput.model_validate_json(raw)
        except ValidationError:
            raise ApiError(422, "INVALID_SANGER_ASSEMBLY", "Invalid archived Sanger assembly input JSON.") from None
        return validated_asm.model_dump(mode="json"), "sanger_multi_read_assembly", "sanger_multi_read_assembly_v1", {
            "python": platform.python_version(),
        }

    if kind == "whole_plasmid":
        from .whole_plasmid import WholePlasmidVerifyInput

        try:
            validated_wp = WholePlasmidVerifyInput.model_validate_json(raw)
        except ValidationError:
            raise ApiError(422, "INVALID_WHOLE_PLASMID", "Invalid archived whole-plasmid verification input JSON.") from None
        return validated_wp.model_dump(mode="json"), "whole_plasmid_verification", "whole_plasmid_circular_verification_v1", {
            "python": platform.python_version(),
        }

    from .qpcr_experiment import QpcrExperiment, analyze_experiment

    try:
        validated = QpcrExperiment.model_validate_json(raw)
    except ValidationError as exc:
        raise ApiError(422, "INVALID_QPCR_MEASUREMENTS", "Provide a valid qPCR experiment JSON file.",
                       {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]}) from None
    result = analyze_experiment(validated)
    return result, "qpcr_measured_experiment", result["analysis_version"], {
        "python": platform.python_version(), "pydantic": importlib.metadata.version("pydantic")
    }


def _record(row):
    record = dict(row)
    prov = json.loads(record.pop("provenance_json"))
    record["provenance"] = prov
    url = f"/api/v1/projects/{record['project_id']}/evidence-runs/{record['id']}"
    record["detail_url"] = url
    artifacts: dict[str, str] = {artifact: f"{url}/artifacts/{artifact}" for artifact in ("input", "result")}
    if isinstance(prov, dict) and prov.get("source_sha256") and prov.get("source_size"):
        companion = {"rna_seq": "bam", "single_cell_umi": "matrix"}.get(record["kind"], "source")
        artifacts[companion] = f"{url}/artifacts/{companion}"
    if record["kind"] == "rna_seq" and isinstance(prov, dict) and prov.get("bam_index"):
        artifacts["bam_index"] = f"{url}/artifacts/bam_index"
    if record["kind"] == "single_cell_umi" and isinstance(prov, dict) and prov.get("droplet_analysis"):
        artifacts["droplet_analysis"] = f"{url}/artifacts/droplet_analysis"
    record["artifacts"] = artifacts
    return record


def require_evidence(db, project_id, run_id):
    row = db.execute("SELECT * FROM evidence_runs WHERE project_id=? AND id=?", (project_id, run_id)).fetchone()
    if row is None:
        raise ApiError(404, "EVIDENCE_RUN_NOT_FOUND", "Experiment evidence not found in this project.")
    return _record(row)


@router.post("/projects/{project_id}/evidence-runs", status_code=201, response_model=ArchivedRun)
def archive_evidence(
    project_id: str, request: Request, response: Response, kind: Annotated[Kind, Form()],
    file: Annotated[UploadFile, File(description="Acquired AB1, qPCR JSON, ELISA OD450 CSV, partitioned dPCR RDML or gel image.")],
    label: Label = "", saved_pair_id: PairId = None, instrument: Label = "",
    analysis_options: Annotated[str | None, Form(max_length=65536)] = None,
):
    store = store_for(request)
    data = file.file.read(INPUT_LIMITS[kind] + 1)
    try:
        if analysis_options is not None and kind not in CONFIGURED_KINDS:
            raise ValueError("Analysis options apply only to dPCR, gel and single-cell count matrices.")
        options = None if analysis_options is None else load_strict_json(analysis_options)
        if analysis_options is not None and not isinstance(options, dict):
            raise ValueError("Provide a JSON options object.")
        record = archive_file(store, project_id, kind, data, file.filename, label, saved_pair_id, instrument,
                              analysis_options=options)
    except ValidationError as exc:
        raise ApiError(422, "INVALID_MEASUREMENT_OPTIONS", "Invalid measurement analysis options.",
                       {"fields": [{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]}) from None
    except (ValueError, RecursionError) as exc:
        raise ApiError(422, "INVALID_MEASUREMENT_INPUT", str(exc)) from None
    response.headers["Location"] = record["detail_url"]
    return record


def archive_file(store, project_id, kind, data, filename, label, saved_pair_id, instrument, *, analysis_options=None):
    with store.tx() as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
    if kind == "sanger_assembly":
        raise ApiError(
            422,
            "USE_SANGER_ASSEMBLY_ARCHIVE_ENDPOINT",
            "Archive Sanger multi-read assemblies via POST /api/v1/projects/{project_id}/evidence-runs/sanger-assembly.",
        )
    if kind == "whole_plasmid":
        raise ApiError(
            422,
            "USE_WHOLE_PLASMID_ARCHIVE_ENDPOINT",
            "Archive whole-plasmid verifications via POST /api/v1/projects/{project_id}/evidence-runs/whole-plasmid.",
        )
    _check_input_length(kind, data)
    analysis, algorithm, parser_version, dependencies = parse_measurement(kind, data, analysis_options)
    if kind == "gel" and analysis["status"] == "needs_review":
        raise ApiError(422, "GEL_IMAGE_REVIEW_REQUIRED", "Review the detected bands and gel settings before archiving.",
                       {"warnings": analysis.get("warnings", [])})
    return _save_measurement(store, project_id, kind, data, filename, label, saved_pair_id, instrument,
                             analysis, (algorithm, parser_version, dependencies))


def archive_assessment(store, project_id, kind, data, filename, label, analysis, *, bam: bytes | Path | None = None,
                       index: bytes | None = None, matrix: Path | None = None, droplets: Path | None = None):
    """Freeze an analysis calculated from the retained bytes or source manifest."""
    if kind not in ASSESSMENT_KINDS:
        raise ValueError("Unsupported local analysis archive kind.")
    index_info = None
    droplet_info = None
    if kind == "fastq_qc":
        validate_fastq_manifest(data, analysis)
    elif kind == "fastq_alignment":
        validate_alignment_manifest(data, analysis)
    elif kind == "rna_seq":
        if bam is None:
            raise ValueError("The RNA-seq archive requires its BAM.")
        if index is not None:
            index_info = rna_index.CsiDescriptor.model_validate(analysis["bam_index"])
        validate_rna_archive(data, analysis, bam, index=index, archived_index=index_info)
    elif kind == "single_cell_expression":
        validate_expression_archive(data, analysis, parse=False)
    elif kind == "single_cell_umi":
        if matrix is None:
            raise ValueError("The UMI archive requires the MEX ZIP.")
        validate_umi_archive(data, analysis, matrix)
        droplet_info = droplet_descriptor(analysis)
        validate_droplet_archive(analysis, droplets, droplet_info)
    elif kind in RNA_TABLE_KINDS:
        validate_rna_table_manifest(kind, data, analysis)
    elif analysis["source_sha256"] != sha256(data):
        raise ValueError("Matrix and analyzed bytes differ.")
    _check_input_length(kind, data)
    with store.tx() as db:
        ensure_active_project(db, project_id)
    return _save_measurement(store, project_id, kind, data, filename, label, None, "",
                             analysis, assessment_metadata(kind, analysis), bam=bam, index=index, index_info=index_info,
                             matrix=matrix, droplets=droplets, droplet_info=droplet_info)


def _check_input_length(kind, data):
    limit = INPUT_LIMITS[kind]
    if not data:
        raise ApiError(422, "EMPTY_EVIDENCE", "The evidence file is empty.")
    if len(data) > limit:
        raise ApiError(413, "EVIDENCE_TOO_LARGE", "Evidence exceeds the limit for this format.", {"limit_bytes": limit})


def _save_measurement(store, project_id, kind, data, filename, label, saved_pair_id, instrument, analysis, metadata,
                      *, bam: bytes | Path | None = None, index: bytes | None = None,
                      index_info: rna_index.CsiDescriptor | None = None, matrix: Path | None = None,
                      droplets: Path | None = None, droplet_info: DropletDescriptor | None = None):
    algorithm, parser_version, dependencies = metadata
    # Source names are for display only. Drop any directory portion supplied by desktop clients.
    filename = PureWindowsPath(filename or "").name
    if (not filename or filename in {".", ".."} or len(filename) > 255
            or any(ord(c) < 32 or ord(c) == 127 for c in filename)):
        raise ApiError(422, "INVALID_EVIDENCE_FILENAME", "Provide a display filename of at most 255 characters.")
    media_type = input_type(kind, analysis)
    input_hash = sha256(data)
    provenance = Provenance(algorithm=algorithm, parser_version=parser_version, openmollab_version=__version__,
                            dependencies=dependencies, instrument=instrument or None, input_sha256=input_hash)
    if bam is not None:
        provenance.source_filename = "alignments.bam"
        provenance.source_format = "bam"
        provenance.source_sha256 = analysis["bam"]["sha256"]
        provenance.source_size = analysis["bam"]["bytes"]
        provenance.source_media_type = BAM_MEDIA_TYPE
        provenance.bam_index = index_info
    if matrix is not None:
        descriptor = analysis["matrix"]["matrix.zip"]
        provenance.source_filename = "matrix.zip"
        provenance.source_format = "10x_mex_zip"
        provenance.source_sha256 = descriptor["sha256"]
        provenance.source_size = descriptor["bytes"]
        provenance.source_media_type = "application/zip"
        provenance.droplet_analysis = droplet_info
    result = {"schema_version": 1, "kind": kind, "input_sha256": input_hash,
              "provenance": provenance.model_dump(mode="json"), "analysis": analysis}
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > (limit := result_limit(kind)):
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Parsed evidence exceeds the archive limit.", {"limit_bytes": limit})
    store.put_blob(data)
    result_hash = store.put_blob(result_bytes)
    if isinstance(bam, bytes):
        store.put_blob(bam)
    if (attachment := bam if isinstance(bam, Path) else matrix) is not None:
        assert provenance.source_sha256 is not None and provenance.source_size is not None
        store.put_blob_file(attachment, provenance.source_sha256, provenance.source_size)
    if index is not None:
        store.put_blob(index)
    if droplets is not None:
        assert droplet_info is not None
        store.put_blob_file(droplets, droplet_info.sha256, droplet_info.bytes)
    run_id = uid()
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        if kind in REUSABLE_KINDS:
            prior = db.execute(
                """SELECT * FROM evidence_runs WHERE project_id=? AND kind=? AND label=? AND filename=?
                   AND saved_pair_id IS ? AND input_sha256=? AND result_sha256=? ORDER BY created_at,id LIMIT 1""",
                (project_id, kind, label or filename, filename, saved_pair_id, input_hash, result_hash),
            ).fetchone()
            if prior is not None:
                return _record(prior)
        db.execute("""INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, project_id, saved_pair_id, kind, label or filename, filename, media_type, input_hash,
             len(data), result_hash, len(result_bytes), canonical(result["provenance"]), now()))
        record = require_evidence(db, project_id, run_id)
    return record


class SangerAssemblyArchiveInput(BaseModel):
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    start: int = Field(default=0, ge=0)
    end: int | None = Field(default=None, ge=1)
    reads: list[dict[str, Any]] = Field(min_length=1, max_length=24)
    enable_trimming: bool = True
    mott_error_cutoff: float = Field(default=0.05, gt=0.0001, le=0.5)
    min_aligned_bases: int = Field(default=15, ge=5, le=200)
    genetic_code: int = Field(default=1, ge=1, le=33)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


def archive_sanger_assembly_run(store, project_id: str, body: SangerAssemblyArchiveInput) -> dict:
    """Execute and immutably archive a Sanger multi-read assembly into evidence_runs (kind='sanger_assembly')."""
    from .sanger import SangerAssemblyInput, assemble_reads
    from .sequences import get_revision

    with store.tx() as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        ref = get_revision(db, body.sequence_id, body.revision, project_id)

    asm_in = SangerAssemblyInput.model_validate({
        "project_id": project_id,
        "sequence_id": body.sequence_id,
        "revision": body.revision,
        "start": body.start,
        "end": body.end,
        "reads": body.reads,
        "enable_trimming": body.enable_trimming,
        "mott_error_cutoff": body.mott_error_cutoff,
        "min_aligned_bases": body.min_aligned_bases,
        "genetic_code": body.genetic_code,
    })
    analysis = assemble_reads(store, ref, asm_in)
    input_bytes = canonical(asm_in.model_dump(mode="json")).encode("utf-8")
    input_hash = sha256(input_bytes)
    provenance = Provenance(
        algorithm="sanger_multi_read_assembly",
        parser_version=str(analysis["method"]),
        openmollab_version=__version__,
        dependencies={"python": platform.python_version(), "biopython": importlib.metadata.version("biopython")},
        instrument=body.instrument or None,
        input_sha256=input_hash,
    )
    result = {
        "schema_version": 1,
        "kind": "sanger_assembly",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Sanger assembly archive exceeds the 12 MiB limit.")
    store.put_blob(input_bytes)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    label = body.label or f"SangerAssembly_{ref['name']}_{analysis['aligned_read_count']}reads"
    filename = f"sanger-assembly-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, body.saved_pair_id, "sanger_assembly", label, filename,
                "application/json", input_hash, len(input_bytes), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.post("/projects/{project_id}/evidence-runs/sanger-assembly", status_code=201, response_model=ArchivedRun)
def archive_sanger_assembly(project_id: str, body: SangerAssemblyArchiveInput, request: Request, response: Response):
    record = archive_sanger_assembly_run(store_for(request), project_id, body)
    response.headers["Location"] = record["detail_url"]
    return record


class WholePlasmidArchiveInput(BaseModel):
    sequence_id: str = Field(min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    consensus_text: str | None = Field(default=None, min_length=10, max_length=4 * 1024 * 1024)
    consensus_base64: str | None = Field(default=None, min_length=10, max_length=6 * 1024 * 1024)
    input_format: Literal["auto", "fasta", "fastq", "raw"] = "auto"
    consensus_name: str | None = Field(default=None, max_length=200)
    genetic_code: int = Field(default=1, ge=1, le=33)
    low_quality_phred: int = Field(default=20, ge=5, le=45)
    sv_min_bp: int = Field(default=30, ge=15, le=500)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


def archive_whole_plasmid_run(store, project_id: str, body: WholePlasmidArchiveInput) -> dict:
    """Execute and immutably archive a whole-plasmid Nanopore verification into evidence_runs (kind='whole_plasmid')."""
    from .sequences import get_revision
    from .whole_plasmid import WholePlasmidVerifyInput, verify_whole_plasmid

    with store.tx() as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        ref = get_revision(db, body.sequence_id, body.revision, project_id)

    verify_in = WholePlasmidVerifyInput.model_validate({
        "project_id": project_id,
        "sequence_id": body.sequence_id,
        "revision": body.revision,
        "consensus_text": body.consensus_text,
        "consensus_base64": body.consensus_base64,
        "input_format": body.input_format,
        "consensus_name": body.consensus_name,
        "genetic_code": body.genetic_code,
        "low_quality_phred": body.low_quality_phred,
        "sv_min_bp": body.sv_min_bp,
    })
    analysis = verify_whole_plasmid(verify_in, store=store)
    input_bytes = canonical(verify_in.model_dump(mode="json")).encode("utf-8")
    input_hash = sha256(input_bytes)
    provenance = Provenance(
        algorithm="whole_plasmid_verification",
        parser_version=str(analysis["method"]),
        openmollab_version=__version__,
        dependencies={"python": platform.python_version(), "biopython": importlib.metadata.version("biopython")},
        instrument=body.instrument or None,
        input_sha256=input_hash,
    )
    result = {
        "schema_version": 1,
        "kind": "whole_plasmid",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Whole-plasmid verification archive exceeds the 12 MiB limit.")
    store.put_blob(input_bytes)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    label = body.label or f"WholePlasmid_{ref['name']}_{analysis['match_status']}"
    filename = f"whole-plasmid-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if body.saved_pair_id:
            get_saved_pair(db, project_id, body.saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, body.saved_pair_id, "whole_plasmid", label, filename,
                "application/json", input_hash, len(input_bytes), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.post("/projects/{project_id}/evidence-runs/whole-plasmid", status_code=201, response_model=ArchivedRun)
def archive_whole_plasmid(project_id: str, body: WholePlasmidArchiveInput, request: Request, response: Response):
    record = archive_whole_plasmid_run(store_for(request), project_id, body)
    response.headers["Location"] = record["detail_url"]
    return record


def archive_qpcr_measurement_run(
    store,
    project_id: str,
    measurement: dict[str, Any],
    *,
    label: str = "",
    saved_pair_id: str | None = None,
    instrument: str = "",
    source_bytes: bytes | None = None,
    source_filename: str | None = None,
    source_format: str | None = None,
    converter_provenance: dict[str, Any] | None = None,
) -> dict:
    """Validate and immutably archive a measured qPCR experiment JSON (plus optional raw instrument original) into evidence_runs (kind='qpcr')."""
    with store.tx() as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
    data = canonical(measurement).encode("utf-8")
    if len(data) > INPUT_LIMITS["qpcr"]:
        raise ApiError(413, "EVIDENCE_TOO_LARGE", "qPCR measurement exceeds the 1 MiB archive limit.")
    analysis, algorithm, parser_version, dependencies = parse_measurement("qpcr", data)
    input_hash = sha256(data)
    source_hash: str | None = None
    source_size: int | None = None
    source_media: str | None = None
    clean_source_name: str | None = None
    if source_bytes:
        if len(source_bytes) > 16 * 1024 * 1024:
            raise ApiError(413, "EVIDENCE_TOO_LARGE", "Raw instrument source exceeds the 16 MiB archive limit.")
        source_hash = store.put_blob(source_bytes)
        source_size = len(source_bytes)
        clean_source_name = PureWindowsPath(source_filename or "instrument.bin").name[:200] or "instrument.bin"
        ext = "." + clean_source_name.rsplit(".", 1)[1].lower() if "." in clean_source_name else ""
        source_media = SOURCE_MEDIA_TYPES.get(ext, "application/octet-stream")
    provenance = Provenance(
        algorithm=algorithm,
        parser_version=parser_version,
        openmollab_version=__version__,
        dependencies=dependencies,
        instrument=instrument or None,
        input_sha256=input_hash,
        source_filename=clean_source_name,
        source_format=source_format,
        source_sha256=source_hash,
        source_size=source_size,
        source_media_type=source_media,
        converter_provenance=converter_provenance,
    )
    result = {
        "schema_version": 1,
        "kind": "qpcr",
        "input_sha256": input_hash,
        "provenance": provenance.model_dump(mode="json"),
        "analysis": analysis,
    }
    result_bytes = canonical(result).encode("utf-8")
    if len(result_bytes) > RESULT_LIMIT:
        raise ApiError(413, "EVIDENCE_RESULT_TOO_LARGE", "Parsed qPCR evidence exceeds the archive limit.")
    store.put_blob(data)
    result_hash = store.put_blob(result_bytes)
    run_id = uid()
    filename = f"qpcr-experiment-{run_id[:8]}.json"
    with store.tx(write=True) as db:
        ensure_active_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        db.execute(
            """INSERT INTO evidence_runs
            (id,project_id,saved_pair_id,kind,label,filename,input_media_type,input_sha256,input_size,
             result_sha256,result_size,provenance_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, project_id, saved_pair_id, "qpcr", label or filename, filename,
                INPUT_TYPES["qpcr"], input_hash, len(data), result_hash, len(result_bytes),
                canonical(result["provenance"]), now(),
            ),
        )
        return require_evidence(db, project_id, run_id)


@router.get("/projects/{project_id}/evidence-runs", response_model=EvidencePage)
def list_evidence(project_id: str, request: Request, kind: Kind | None = None,
                  saved_pair_id: str | None = Query(None, min_length=1, max_length=128),
                  offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)):
    with store_for(request).tx() as db:
        ensure_project(db, project_id)
        if saved_pair_id:
            get_saved_pair(db, project_id, saved_pair_id)
        source = " FROM evidence_runs WHERE project_id=? AND (? IS NULL OR kind=?) AND (? IS NULL OR saved_pair_id=?)"
        params = (project_id, kind, kind, saved_pair_id, saved_pair_id)
        total = db.execute("SELECT count(*)" + source, params).fetchone()[0]
        rows = db.execute("SELECT *" + source + " ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (*params, limit, offset))
        return {"items": [_record(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/projects/{project_id}/evidence-runs/{run_id}", response_model=RunDetails)
def get_evidence(project_id: str, run_id: str, request: Request):
    store = store_for(request)
    with store.tx() as db:
        row = require_evidence(db, project_id, run_id)
    return {**row, "result": json.loads(store.get_blob(row["result_sha256"]))}


@router.get("/projects/{project_id}/evidence-runs/{run_id}/artifacts/{artifact}", response_class=Response)
def download_artifact(project_id: str, run_id: str, artifact: Artifact, request: Request):
    store = store_for(request)
    with store.tx() as db:
        row = require_evidence(db, project_id, run_id)
    if artifact == "droplet_analysis":
        data = row["provenance"].get("droplet_analysis")
        if row["kind"] != "single_cell_umi" or data is None:
            raise ApiError(404, "DROPLET_ANALYSIS_NOT_FOUND", "No derived droplet archive is attached to this record.")
        droplet = DropletDescriptor.model_validate(data)
        file = store.verified_blob_file(droplet.sha256, droplet.bytes)
        return attachment_file_response(file, "application/zip", droplet.filename, droplet.sha256)
    if artifact == "bam_index":
        data = (row.get("provenance") or {}).get("bam_index")
        if row["kind"] != "rna_seq" or data is None:
            raise ApiError(404, "BAM_INDEX_NOT_FOUND", "No CSI index is attached to this RNA-seq record.")
        info = rna_index.CsiDescriptor.model_validate(data)
        return attachment_response(store.get_blob(info.sha256), "application/octet-stream", info.filename, info.sha256)
    if artifact in {"source", "bam", "matrix"}:
        expected = {"rna_seq": "bam", "single_cell_umi": "matrix"}.get(row["kind"], "source")
        prov = row.get("provenance") or {}
        src_digest = prov.get("source_sha256")
        if artifact != expected or not src_digest or not prov.get("source_size"):
            raise ApiError(404, "SOURCE_ARTIFACT_NOT_FOUND", "The requested supplementary file is not attached to this evidence run.")
        src_name = PureWindowsPath(str(prov.get("source_filename") or f"evidence-{run_id}-source.bin")).name
        src_media = str(prov.get("source_media_type") or "application/octet-stream")
        if artifact in {"bam", "matrix"}:
            file = store.verified_blob_file(str(src_digest), prov["source_size"])
            return attachment_file_response(file, src_media, src_name, str(src_digest))
        return attachment_response(store.get_blob(str(src_digest)), src_media, src_name, str(src_digest))
    digest = row[f"{artifact}_sha256"]
    media_type = row["input_media_type"] if artifact == "input" else "application/json"
    if artifact == "input" and row["kind"] in MEDIA_FORMATS:
        suffix = MEDIA_FORMATS[row["kind"]].get(media_type, "bin")
    else:
        suffix = {"elisa": "csv", "sanger": "ab1"}.get(row["kind"], "json") if artifact == "input" else "json"
    return attachment_response(store.get_blob(digest), media_type, f"evidence-{run_id}-{artifact}.{suffix}", digest)
