"""Declarative registry, provenance models, and archive validators for acquired evidence modalities.

Centralizes per-modality limits, media formats, companion artifact names, workflow redirect
guards, provenance metadata, and frozen-archive integrity validators so ``evidence_runs.py``
stays focused on SQLite persistence, blob storage, and HTTP transport.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.metadata
import io
import platform
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from pydantic import BaseModel, Field

from . import rna_count_merge, rna_index
from .storage import load_strict_json, sha256

Kind = Literal[
    "sanger",
    "qpcr",
    "sanger_assembly",
    "whole_plasmid",
    "elisa",
    "dpcr",
    "gel",
    "fastq_qc",
    "single_cell_qc",
    "fastq_alignment",
    "single_cell_downstream",
    "rna_seq",
    "single_cell_expression",
    "single_cell_umi",
    "rna_transcript_quant",
    "rna_count_merge",
    "bulk_rna_de",
]
Artifact = Literal["input", "result", "source", "bam", "bam_index", "matrix", "droplet_analysis"]

RESULT_LIMIT = 12 * 1024 * 1024
BAM_MEDIA_TYPE = "application/x-bam"
MEX_FILENAMES = ("matrix.mtx.gz", "features.tsv.gz", "barcodes.tsv.gz")
SOURCE_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".rdml": "application/zip",
    ".rdm": "application/zip",
    ".xml": "application/xml",
    ".ab1": "application/octet-stream",
    ".json": "application/json",
}


@dataclass(frozen=True)
class EvidenceModalitySpec:
    """Single Source of Truth describing one acquired measurement or omics evidence modality."""

    kind: str
    input_limit: int
    input_media_type: str | None = None
    media_formats: dict[str, str] | None = None
    default_extension: str = "json"
    configured: bool = False
    rna_table: bool = False
    manifest_based: bool = False
    matrix_based: bool = False
    assessment: bool = False
    companion_artifact: str = "source"
    workflow_redirect: tuple[str, str] | None = None
    assessment_algorithm: str | None = None
    assessment_libraries: tuple[str, ...] = ()


_MATRIX_MEDIA_FORMATS = {"text/plain": "mtx", "application/gzip": "mtx.gz", "application/zip": "zip"}
_RNA_TABLE_REDIRECT = (
    "USE_RNA_TABLE_WORKFLOW",
    "Run rna-transcript-quant, rna-count-merge or bulk-rna-de with their local inputs.",
)

EVIDENCE_MODALITIES: dict[str, EvidenceModalitySpec] = {
    "sanger": EvidenceModalitySpec(
        kind="sanger",
        input_limit=2 * 1024 * 1024,
        input_media_type="application/octet-stream",
        default_extension="ab1",
    ),
    "qpcr": EvidenceModalitySpec(
        kind="qpcr",
        input_limit=1024 * 1024,
        input_media_type="application/json",
    ),
    "sanger_assembly": EvidenceModalitySpec(
        kind="sanger_assembly",
        input_limit=8 * 1024 * 1024,
        input_media_type="application/json",
    ),
    "whole_plasmid": EvidenceModalitySpec(
        kind="whole_plasmid",
        input_limit=8 * 1024 * 1024,
        input_media_type="application/json",
    ),
    "elisa": EvidenceModalitySpec(
        kind="elisa",
        input_limit=1024 * 1024,
        input_media_type="text/csv",
        default_extension="csv",
    ),
    "dpcr": EvidenceModalitySpec(
        kind="dpcr",
        input_limit=8 * 1024 * 1024,
        media_formats={"application/xml": "xml", "application/zip": "rdml"},
        configured=True,
    ),
    "gel": EvidenceModalitySpec(
        kind="gel",
        input_limit=8 * 1024 * 1024,
        media_formats={"image/png": "png", "image/jpeg": "jpg", "image/tiff": "tiff"},
        configured=True,
    ),
    "fastq_qc": EvidenceModalitySpec(
        kind="fastq_qc",
        input_limit=32 * 1024,
        input_media_type="application/json",
        manifest_based=True,
        assessment=True,
        workflow_redirect=(
            "USE_FASTQ_QC",
            "Use the fastq-qc command or analyze_fastq_qc MCP tool to analyze local reads.",
        ),
        assessment_algorithm="streamed_fastq_qc",
        assessment_libraries=("numpy",),
    ),
    "single_cell_qc": EvidenceModalitySpec(
        kind="single_cell_qc",
        input_limit=32 * 1024 * 1024,
        media_formats=_MATRIX_MEDIA_FORMATS,
        configured=True,
        matrix_based=True,
        assessment=True,
        assessment_algorithm="sparse_count_matrix_qc",
    ),
    "fastq_alignment": EvidenceModalitySpec(
        kind="fastq_alignment",
        input_limit=32 * 1024,
        input_media_type="application/json",
        manifest_based=True,
        assessment=True,
        workflow_redirect=(
            "USE_FASTQ_ALIGN",
            "Run fastq-align or the align_fastq MCP tool to align local reads.",
        ),
        assessment_algorithm="minimap2_short_read_counts",
        assessment_libraries=("mappy",),
    ),
    "single_cell_downstream": EvidenceModalitySpec(
        kind="single_cell_downstream",
        input_limit=32 * 1024 * 1024,
        media_formats=_MATRIX_MEDIA_FORMATS,
        matrix_based=True,
        assessment=True,
        workflow_redirect=(
            "USE_SINGLE_CELL_ANALYZE",
            "Run single-cell-analyze or analyze_single_cell_downstream.",
        ),
        assessment_algorithm="sparse_log_normalization_pca_kmeans",
        assessment_libraries=("numpy", "scipy"),
    ),
    "rna_seq": EvidenceModalitySpec(
        kind="rna_seq",
        input_limit=32 * 1024,
        input_media_type="application/json",
        manifest_based=True,
        assessment=True,
        companion_artifact="bam",
        workflow_redirect=(
            "USE_RNA_SEQ",
            "Run rna-seq or analyze_rna_seq with FASTQ, reference FASTA and annotation GTF.",
        ),
        assessment_algorithm="minimap2_spliced_short_read_gene_counts",
        assessment_libraries=("mappy", "pysam"),
    ),
    "single_cell_expression": EvidenceModalitySpec(
        kind="single_cell_expression",
        input_limit=40 * 1024 * 1024 + 1024,
        media_formats={"application/zip": "zip"},
        assessment=True,
        workflow_redirect=(
            "USE_SINGLE_CELL_EXPRESSION",
            "Run single-cell-expression or analyze_single_cell_expression with a matrix and metadata.",
        ),
        assessment_libraries=("numpy", "scipy"),
    ),
    "single_cell_umi": EvidenceModalitySpec(
        kind="single_cell_umi",
        input_limit=32 * 1024,
        input_media_type="application/json",
        manifest_based=True,
        assessment=True,
        companion_artifact="matrix",
        workflow_redirect=(
            "USE_SINGLE_CELL_UMI",
            "Run single-cell-umi or count_single_cell_umis with paired FASTQ and transcriptome inputs.",
        ),
        assessment_algorithm="transcriptome_gene_assignment_exact_umi_collapsing",
        assessment_libraries=("mappy",),
    ),
    "rna_transcript_quant": EvidenceModalitySpec(
        kind="rna_transcript_quant",
        input_limit=32 * 1024,
        input_media_type="application/json",
        rna_table=True,
        manifest_based=True,
        assessment=True,
        workflow_redirect=_RNA_TABLE_REDIRECT,
        assessment_algorithm="transcript_compatibility_em",
        assessment_libraries=("mappy", "numpy"),
    ),
    "rna_count_merge": EvidenceModalitySpec(
        kind="rna_count_merge",
        input_limit=256 * 1024,
        input_media_type="application/json",
        rna_table=True,
        manifest_based=True,
        assessment=True,
        workflow_redirect=_RNA_TABLE_REDIRECT,
        assessment_algorithm="compatible_rna_count_table_merge",
    ),
    "bulk_rna_de": EvidenceModalitySpec(
        kind="bulk_rna_de",
        input_limit=32 * 1024,
        input_media_type="application/json",
        rna_table=True,
        manifest_based=True,
        assessment=True,
        workflow_redirect=_RNA_TABLE_REDIRECT,
        assessment_algorithm="normalized_log_expression_bulk_condition_model",
        assessment_libraries=("numpy", "scipy"),
    ),
}

CONFIGURED_KINDS = {k for k, s in EVIDENCE_MODALITIES.items() if s.configured}
RNA_TABLE_KINDS = {k for k, s in EVIDENCE_MODALITIES.items() if s.rna_table}
MANIFEST_KINDS = {k for k, s in EVIDENCE_MODALITIES.items() if s.manifest_based}
MATRIX_KINDS = {k for k, s in EVIDENCE_MODALITIES.items() if s.matrix_based}
ASSESSMENT_KINDS = {k for k, s in EVIDENCE_MODALITIES.items() if s.assessment}
REUSABLE_KINDS = CONFIGURED_KINDS | ASSESSMENT_KINDS
MEDIA_FORMATS: dict[str, dict[str, str]] = {
    k: dict(s.media_formats) for k, s in EVIDENCE_MODALITIES.items() if s.media_formats is not None
}
INPUT_LIMITS: dict[str, int] = {k: s.input_limit for k, s in EVIDENCE_MODALITIES.items()}
INPUT_TYPES: dict[str, str] = {
    k: s.input_media_type for k, s in EVIDENCE_MODALITIES.items() if s.input_media_type is not None
}


def modality_spec(kind: str) -> EvidenceModalitySpec:
    spec = EVIDENCE_MODALITIES.get(kind)
    if spec is None:
        raise ValueError(f"Unsupported evidence kind: {kind}")
    return spec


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
    spec = modality_spec(kind)
    if spec.media_formats is not None:
        media = analysis.get("input_media_type")
        if not isinstance(media, str) or media not in spec.media_formats:
            raise ValueError("The source file media type and evidence kind disagree.")
        return media
    assert spec.input_media_type is not None
    return spec.input_media_type


def result_limit(kind: str) -> int:
    return rna_count_merge.MAX_REPORT_BYTES if modality_spec(kind).rna_table else RESULT_LIMIT


def assessment_metadata(kind: str, analysis: dict) -> tuple[str, str, dict]:
    spec = modality_spec(kind)
    if not spec.assessment:
        raise KeyError(kind)
    algorithm = analysis["method"]["test"] if kind == "single_cell_expression" else (spec.assessment_algorithm or "")
    libraries = spec.assessment_libraries
    if kind == "bulk_rna_de" and analysis["method"]["test"] == "negative_binomial_glm_wald":
        algorithm = "negative_binomial_bulk_condition_model"
    if kind == "single_cell_umi" and analysis["analysis_version"] in {"single_cell_umi_v3", "single_cell_umi_v4"}:
        libraries = (*libraries, "numpy", "scipy")
    deps = {"python": platform.python_version(), **{package: importlib.metadata.version(package) for package in libraries}}
    return algorithm, analysis["analysis_version"], deps


def alignment_manifest(analysis: dict) -> dict:
    return {
        "schema": "openmollab.fastq-alignment-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
        "engine": analysis["engine"],
    }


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
    return {
        "schema": "openmollab.fastq-qc-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
    }


def rna_manifest(analysis: dict) -> dict:
    return {
        "schema": "openmollab.rna-seq-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
        "engine": analysis["engine"],
    }


def transcript_manifest(analysis: dict) -> dict:
    return {
        "schema": "openmollab.rna-transcript-quant-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
        "reference": analysis["reference"],
        "engine": analysis["engine"],
    }


def bulk_rna_manifest(analysis: dict) -> dict:
    return {
        "schema": "openmollab.bulk-rna-de-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
    }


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
    if (
        load_strict_json(raw) != expected
        or analysis["status"] not in statuses
        or any(
            not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) or type(item["bytes"]) is not int or item["bytes"] < 1
            for item in descriptors
        )
    ):
        raise ValueError("RNA source manifest and frozen result disagree.")


def droplet_descriptor(analysis: dict) -> DropletDescriptor | None:
    value = analysis.get("derived_outputs", {}).get("droplet-analysis.zip")
    return DropletDescriptor.model_validate(value) if value is not None else None


def validate_droplet_archive(analysis: dict, droplets: bytes | Path | None, descriptor: DropletDescriptor | None) -> None:
    expected = droplet_descriptor(analysis)
    if (
        expected != descriptor
        or (droplets is None) != (expected is None)
        or ("cell_calling" in analysis) != (expected is not None)
    ):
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
        if (
            len(members) != len(wanted)
            or {entry.filename for entry in members} != wanted
            or any(entry.compress_type != ZIP_STORED or entry.file_size != entry.compress_size for entry in members)
        ):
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
    return {
        "schema": "openmollab.single-cell-umi-source/v1",
        "sources": analysis["sources"],
        "analysis_options": analysis["analysis_options"],
        "engine": analysis["engine"],
    }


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
            if (
                len(members) != 3
                or {entry.filename for entry in members} != set(MEX_FILENAMES)
                or any(
                    item.compress_type != ZIP_STORED
                    or item.file_size != item.compress_size
                    or item.file_size != descriptors[item.filename]["bytes"]
                    for item in members
                )
            ):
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


def validate_rna_archive(
    raw: bytes,
    analysis: dict,
    bam: bytes | Path,
    *,
    index: bytes | None = None,
    archived_index: rna_index.CsiDescriptor | None = None,
    verify_records: bool = False,
) -> None:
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
    if (
        (isinstance(bam, bytes) and expected["sha256"] != sha256(bam))
        or not re.fullmatch(r"[0-9a-f]{64}", expected["sha256"])
        or expected["bytes"] != found_size
        or expected["format"] != "bam"
        or expected["sorting"] != "coordinate"
        or type(count) is not int
        or count < 1
        or count != analysis["summary"]["read_count"]
    ):
        raise ValueError("The BAM bytes disagree with the RNA-seq result.")
    try:
        with gzip.GzipFile(
            filename=str(bam) if isinstance(bam, Path) else None,
            fileobj=None if isinstance(bam, Path) else io.BytesIO(bam),
            mode="rb",
        ) as stream:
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
                    current = (
                        record.reference_id if record.reference_id >= 0 else source.nreferences,
                        record.reference_start,
                    )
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
            if (
                len(members) != len(expected)
                or {x.filename for x in members} != expected.keys()
                or any(not 0 < x.file_size <= expected[x.filename] for x in members)
            ):
                raise ValueError("The expression archive is missing its exact matrix and metadata members.")
            matrix = archive.read("matrix.input")
            metadata = archive.read("cell-metadata.tsv")
    except (OSError, BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("The archived expression inputs are not a readable ZIP.") from exc
    if (
        analysis["status"] not in {"expression_complete", "partial_analysis"}
        or analysis["source_sha256"] != sha256(matrix)
        or analysis["source_files"]["metadata"]
        != {"filename": "cell-metadata.tsv", "bytes": len(metadata), "sha256": sha256(metadata)}
    ):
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
        if (
            source["role"] != role
            or profile["role"] != role
            or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
            or type(source["bytes"]) is not int
            or source["bytes"] < 1
            or type(profile["read_count"]) is not int
            or profile["read_count"] < 1
            or type(profile["base_count"]) is not int
            or profile["base_count"] < profile["read_count"]
        ):
            raise ValueError("Malformed FASTQ source descriptors and profiles.")
    if analysis["combined"] != {key: sum(row[key] for row in reads) for key in ("read_count", "base_count")}:
        raise ValueError("FASTQ per-file results and totals disagree.")
