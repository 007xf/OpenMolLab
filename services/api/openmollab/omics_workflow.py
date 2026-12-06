"""Local FASTQ and single-cell QC, report export, and project persistence."""
import argparse
import csv
import gzip
import io
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from zipfile import ZipFile

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .conversion_cli import write_new
from .local_cli import read_bounded
from .storage import (
    ApiError,
    Store,
    canonical,
    copy_new_verified,
    file_identity,
    spreadsheet_cell,
)

COMMANDS = {"fastq-qc", "single-cell-qc", "fastq-align", "single-cell-analyze", "rna-seq", "rna-transcript-quant",
            "rna-count-merge", "bulk-rna-de", "single-cell-expression", "single-cell-umi"}


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_file: str = Field(min_length=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    out_dir: str | None = Field(default=None, min_length=1)


class FastqRequest(Request):
    mate_file: str | None = Field(default=None, min_length=1)
    phred_offset: Literal[33, 64] = 33
    max_profile_cycles: int = Field(default=500, strict=True, ge=1, le=2000)


class MatrixInputRequest(Request):
    features_file: str | None = Field(default=None, min_length=1)
    barcodes_file: str | None = Field(default=None, min_length=1)
    orientation: Literal["features_by_cells", "cells_by_features"] = "features_by_cells"


class MatrixRequest(MatrixInputRequest):
    mitochondrial_prefix: str | None = Field(default=None, min_length=1, max_length=30)


class FastqAlignmentRequest(Request):
    reference_file: str = Field(min_length=1)
    mate_file: str | None = Field(default=None, min_length=1)
    features_file: str | None = Field(default=None, min_length=1)
    phred_offset: Literal[33, 64] = 33
    min_mapq: int = Field(default=20, strict=True, ge=0, le=60)
    max_fragment_bases: int = Field(default=1000, strict=True, ge=1, le=100_000)
    max_alignment_rows: int = Field(default=10000, strict=True, ge=0, le=20_000)


class CellAnalysisRequest(MatrixRequest):
    min_counts: int = Field(default=1, strict=True, ge=0, le=2**53-1)
    min_features: int = Field(default=1, strict=True, ge=0, le=50_000)
    max_mito_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    min_cells_per_feature: int = Field(default=1, strict=True, ge=1, le=50_000)
    target_sum: float = Field(default=10000, ge=1e-6, le=1e9, allow_inf_nan=False)
    n_components: int = Field(default=10, strict=True, ge=1, le=50)
    n_clusters: int = Field(default=2, strict=True, ge=1, le=50)
    seed: int = Field(default=0, strict=True, ge=0, le=2**32-1)


class RNASeqRequest(Request):
    reference_file: str = Field(min_length=1)
    annotation_file: str = Field(min_length=1)
    mate_file: str | None = Field(default=None, min_length=1)
    phred_offset: Literal[33, 64] = 33
    min_mapq: int = Field(default=20, strict=True, ge=1, le=60)
    library_strand: Literal["unstranded", "forward", "reverse"] = "unstranded"
    max_fragment_bases: int = Field(default=100_000, strict=True, ge=1, le=10_000_000)
    no_reference_cache: bool = Field(default=False, strict=True)


class CellUMIRequest(Request):
    mate_file: str = Field(min_length=1)
    transcriptome_file: str = Field(min_length=1)
    transcript_map_file: str = Field(min_length=1)
    barcode_whitelist_file: str = Field(min_length=1)
    barcode_length: int = Field(default=16, strict=True, ge=4, le=32)
    umi_length: int = Field(default=12, strict=True, ge=4, le=32)
    phred_offset: Literal[33, 64] = 33
    min_tag_phred: int = Field(default=10, strict=True, ge=0, le=60)
    min_mapq: int = Field(default=20, strict=True, ge=1, le=60)
    strand: Literal["unstranded", "forward", "reverse"] = "unstranded"
    barcode_correction: Literal["exact", "hamming1"] = "exact"
    max_correction_phred: int = Field(default=20, strict=True, ge=0, le=60)
    cell_min_umis: int | None = Field(default=None, strict=True, ge=1)
    ambient_fraction: float | None = Field(default=None, gt=0, le=0.5, allow_inf_nan=False)
    background_max_umis: int | None = Field(default=None, strict=True, ge=1)
    min_background_barcodes: int = Field(default=3, strict=True, ge=1)
    min_background_umis: int = Field(default=10, strict=True, ge=1)
    auto_cell_calling: bool = Field(default=False, strict=True)
    auto_ambient: bool = Field(default=False, strict=True)
    marker_free_ambient: bool = Field(default=False, strict=True)
    ambient_marker_genes: tuple[str, ...] = Field(default=(), max_length=256)
    detect_doublets: bool = Field(default=False, strict=True)
    detect_homotypic_doublets: bool = Field(default=False, strict=True)
    expected_doublet_rate: float | None = Field(default=None, gt=0, lt=0.5, allow_inf_nan=False)
    doublet_seed: int = Field(default=0, strict=True, ge=0, le=2**32-1)


class RNAReportRequest(Request):
    summary_only: bool = Field(default=False, strict=True, description="Keep full tables on disk or in the archive and omit them from the response.")

    @model_validator(mode="after")
    def retain_tables(self):
        if self.summary_only and self.out_dir is None and self.project_id is None:
            raise ValueError("Summary-only output requires an export directory or project archive.")
        return self


class TranscriptQuantRequest(RNAReportRequest):
    transcriptome_file: str = Field(min_length=1)
    transcript_map_file: str = Field(min_length=1)
    mate_file: str | None = Field(default=None, min_length=1)
    phred_offset: Literal[33, 64] = 33
    min_mapq: int = Field(default=20, strict=True, ge=0, le=60)
    strand: Literal["unstranded", "forward", "reverse"] = "unstranded"
    max_fragment_bases: int = Field(default=1000, strict=True, ge=1, le=100_000)
    mean_fragment_length: float | None = Field(default=None, ge=1, le=100_000, allow_inf_nan=False)


class CountMergeRequest(RNAReportRequest):
    """A local JSON samples manifest containing sample_id and report_file pairs."""


class BulkRNARequest(RNAReportRequest):
    metadata_file: str = Field(min_length=1)
    test_condition: str = Field(min_length=1, max_length=160)
    reference_condition: str = Field(min_length=1, max_length=160)
    adjust_batch: bool = Field(default=False, strict=True)
    adjust_gene_length: bool = Field(default=True, strict=True)
    min_replicates: int = Field(default=3, strict=True, ge=2, le=64)
    min_count: float = Field(default=10, ge=0, le=2**53-1, allow_inf_nan=False)
    method: Literal["ols", "negative-binomial"] = "ols"
    round_estimated_counts: bool = Field(default=False, strict=True)


class CellExpressionRequest(MatrixInputRequest):
    metadata_file: str = Field(min_length=1)
    mode: Literal["markers", "contrast"]
    target_sum: float = Field(default=10000, ge=1e-6, le=1e9, allow_inf_nan=False)
    min_cells_per_cluster: int = Field(default=3, strict=True, ge=3, le=50_000)
    cluster: str | None = Field(default=None, min_length=1, max_length=200)
    test_condition: str | None = Field(default=None, min_length=1, max_length=200)
    reference_condition: str | None = Field(default=None, min_length=1, max_length=200)
    min_replicates: int = Field(default=3, strict=True, ge=3, le=250)
    paired: bool = Field(default=False, strict=True, description="Block by biological subject from the metadata pair column.")
    adjust_batch: bool = Field(default=False, strict=True, description="Include the metadata batch column in the condition model.")


def _csv_text(rows, columns, delimiter=",") -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n", delimiter=delimiter)
    writer.writerow(columns)
    for row in rows:
        values = []
        for name in columns:
            item = row.get(name)
            if isinstance(item, str) and item not in {"+", "-"}:
                item = spreadsheet_cell(item)
            values.append(item)
        writer.writerow(values)
    return stream.getvalue().encode("utf-8")


def export_report(working: Path, kind: str, analysis: dict, *, bam: Path | None = None,
                  index: bytes | None = None, matrix: Path | None = None, droplets: Path | None = None) -> list[str]:
    exports = {"report.json": (canonical(analysis) + "\n").encode("utf-8")}
    if kind == "fastq_qc":
        reads = analysis["reads"]
        exports["reads.csv"] = _csv_text(reads, (
            "role", "read_count", "base_count", "length_min", "length_max", "length_mean", "mean_phred",
            "q20_fraction", "q30_fraction", "gc_fraction_of_acgt", "ambiguous_bases",
        ))
        cycles = ({"role": entry["role"], **row} for entry in reads for row in entry["cycles"])
        exports["cycles.csv"] = _csv_text(cycles, ("role", "cycle", "base_count", "mean_phred", "q30_fraction"))
    elif kind == "single_cell_qc":
        exports["cells.csv"] = _csv_text(analysis["cells"], (
            "cell_index", "barcode", "total_counts", "detected_features", "expression_counts",
            "mitochondrial_counts", "mitochondrial_pct",
        ))
        exports["features.csv"] = _csv_text(analysis["features"], (
            "feature_index", "feature_id", "symbol", "feature_type", "total_counts", "detected_cells", "is_mitochondrial",
        ))
    elif kind == "fastq_alignment":
        exports["contig-counts.csv"] = _csv_text(analysis["contig_counts"], ("contig", "reference_length", "fragment_count"))
        exports["feature-counts.csv"] = _csv_text(analysis["feature_counts"], ("feature_id", "contig", "fragment_count"))
        exports["alignments.tsv"] = _csv_text(analysis["alignments"], (
            "fragment_index", "read_name", "mate", "fragment_status", "contig", "start", "end", "strand", "mapq",
            "cigar", "feature_id",
        ), delimiter="\t")
    elif kind == "rna_seq":
        from . import rna_index

        if bam is None:
            raise ValueError("The BAM is missing from the frozen alignment.")
        exports["gene-counts.csv"] = _csv_text(analysis["gene_counts"],
                                               ("gene_id", "gene_name", "contig", "strand", "fragment_count"))
        if analysis.get("bam_index") is not None:
            if index is None:
                raise ValueError("The CSI sidecar is missing from the frozen alignment.")
            info = rna_index.CsiDescriptor.model_validate(analysis["bam_index"])
            rna_index.validate(index, info, analysis["bam"]["sha256"])
            exports[info.filename] = index
    elif kind == "single_cell_umi":
        from . import evidence_runs

        if matrix is None:
            raise ValueError("The MEX ZIP is missing from the frozen result.")
        droplet_info = evidence_runs.droplet_descriptor(analysis)
        if (droplets is None) != (droplet_info is None):
            raise ValueError("The droplet ZIP is missing or unexpected.")
    elif kind == "rna_transcript_quant":
        exports["transcript-quant.csv"] = _csv_text(analysis["transcripts"], (
            "transcript_id", "gene_id", "gene_name", "transcript_length", "effective_length",
            "estimated_fragments", "tpm", "unique_fragments", "identifiable",
        ))
        exports["gene-quant.csv"] = _csv_text(analysis["genes"], ("gene_id", "gene_name", "estimated_fragments", "tpm"))
    elif kind == "rna_count_merge":
        samples = [row["sample_id"] for row in analysis["samples"]]
        for table, feature in (("genes", "gene_id"), ("transcripts", "transcript_id")):
            if rows := analysis[table]:
                label = feature.removesuffix("_id")
                values = ({feature: row[feature], **dict(zip(samples, row["counts"], strict=True))} for row in rows)
                exports[f"{label}-counts.csv"] = _csv_text(values, (feature, *samples))
                if table == "transcripts":
                    lengths = ({feature: row[feature], **dict(zip(samples, row["effective_lengths"], strict=True))} for row in rows)
                    exports["transcript-effective-lengths.csv"] = _csv_text(lengths, (feature, *samples))
        exports["samples.csv"] = _csv_text(analysis["samples"], ("sample_id", "filename", "sha256", "bytes"))
    elif kind == "bulk_rna_de":
        bulk_columns: tuple[str, ...] = (
            "gene_id", "gene_name", "base_mean", "log2_fold_change", "standard_error", "statistic", "p_value", "q_value",
            "effect_ci95_lower", "effect_ci95_upper", "status",
        )
        if analysis["method"]["test"] == "negative_binomial_glm_wald":
            bulk_columns += ("dispersion", "dispersion_raw", "dispersion_trend", "fit_iterations")
        exports["differential-expression.csv"] = _csv_text(analysis["rows"], bulk_columns)
        samples = [row["sample_id"] for row in analysis["samples"]]
        sample_columns: tuple[str, ...] = ("sample_id", "condition", "batch", "library_counts", "size_factor")
        if any("model_library_counts" in row for row in analysis["samples"]):
            sample_columns += ("model_library_counts",)
        exports["samples.csv"] = _csv_text(analysis["samples"], sample_columns)
        if design := analysis.get("design"):
            coefficients = design["columns"]
            design_rows = ({"sample_id": row["sample_id"], **dict(zip(coefficients, row["values"], strict=True))}
                           for row in design["sample_rows"])
            exports["design.csv"] = _csv_text(design_rows, ("sample_id", *coefficients))
        for key, output in (("normalized_expression", "normalized-log-expression.csv"),
                            ("batch_adjusted_expression", "batch-adjusted-log-expression.csv")):
            if analysis[key] is not None:
                values = ({"gene_id": row["gene_id"], **dict(zip(samples, row["values"], strict=True))}
                          for row in analysis[key])
                exports[output] = _csv_text(values, ("gene_id", *samples))
    elif kind == "single_cell_expression":
        name = "marker-genes.csv" if analysis["mode"] == "markers" else "differential-expression.csv"
        exports[name] = _csv_text(analysis["rows"], (
            "feature_index", "feature_id", "symbol", "group", "reference", "mean_expression_group",
            "mean_expression_reference", "detection_fraction_group", "detection_fraction_reference",
            "log2_fold_change", "statistic", "p_value", "q_value", "effect_ci95_lower", "effect_ci95_upper", "status",
        ))
        if analysis["mode"] == "contrast":
            columns: tuple[str, ...] = ("sample_index", "sample", "condition", "cell_count", "library_counts")
            if (design := analysis.get("design")) is not None:
                columns += ("pair", "batch", "included_in_model", "model_exclusion")
                coefficients = design["columns"]
                model_rows = (
                    {"sample_index": row["sample_index"], "sample": row["sample"],
                     **dict(zip(coefficients, row["values"], strict=True))}
                    for row in design["sample_rows"]
                )
                exports["expression-design.csv"] = _csv_text(model_rows, ("sample_index", "sample", *coefficients))
            exports["pseudobulk-samples.csv"] = _csv_text(analysis["samples"], columns)
            exports["pseudobulk-counts.csv"] = _csv_text(analysis["pseudobulk_counts"],
                                                        ("sample_index", "feature_index", "count"))
            exports["pseudobulk-features.csv"] = _csv_text(analysis["pseudobulk_features"],
                                                          ("feature_index", "feature_id", "symbol"))
    elif kind == "single_cell_downstream":
        from . import single_cell_downstream

        cells = analysis["cells"]
        pc_count = max((len(row["embedding"] or []) for row in cells), default=0)
        pcs = [f"PC{i+1}" for i in range(pc_count)]
        rows = (row | {"filter_reasons": "|".join(row["filter_reasons"])}
                | dict(zip(pcs, row["embedding"] or [])) for row in cells)
        exports["cells.csv"] = _csv_text(rows, (
            "cell_index", "barcode", "total_counts", "detected_features", "mitochondrial_pct",
            "kept", "filter_reasons", "analysis_index", "cluster", *pcs,
        ))
        feature_rows = (row | {"filter_reasons": "|".join(row["filter_reasons"])} for row in analysis["features"])
        exports["features.csv"] = _csv_text(feature_rows, (
            "feature_index", "feature_id", "symbol", "feature_type", "total_counts", "detected_cells", "kept", "filter_reasons", "analysis_index",
        ))
        if analysis.get("normalized_matrix") is not None:
            raw = single_cell_downstream.normalized_mtx(analysis)
            exports["normalized.mtx.gz"] = gzip.compress(raw, mtime=0)
    else:
        raise ApiError(422, "REPORT_EXPORT_UNAVAILABLE", "Table export applies to FASTQ and single-cell analysis records.")
    from . import evidence_runs

    names = list(exports) + (["alignments.bam"] if bam is not None else []) + (
        [*evidence_runs.MEX_FILENAMES, "matrix.zip"] if matrix is not None else [])
    if droplets is not None:
        names.append("droplet-analysis.zip")
    working.mkdir(mode=0o700)
    try:
        for name, data in exports.items():
            write_new(working / name, data)
        if bam is not None:
            descriptor = analysis["bam"]
            copy_new_verified(bam, working / "alignments.bam", descriptor["sha256"], descriptor["bytes"])
        if matrix is not None:
            _export_mex(working, matrix, analysis["matrix"])
        if droplets is not None:
            droplet = evidence_runs.droplet_descriptor(analysis)
            assert droplet is not None
            copy_new_verified(droplets, working / droplet.filename, droplet.sha256, droplet.bytes)
    except BaseException:
        for name in names:
            (working / name).unlink(missing_ok=True)
        working.rmdir()
        raise
    return names


def _export_mex(working: Path, bundle: Path, descriptors: dict) -> None:
    from . import evidence_runs

    digest = descriptors["matrix.zip"]
    local = working / "matrix.zip"
    copy_new_verified(bundle, local, digest["sha256"], digest["bytes"])
    with ZipFile(local) as archive:
        for name in evidence_runs.MEX_FILENAMES:
            output = working / name
            info = descriptors[name]
            if archive.getinfo(name).file_size != info["bytes"]:
                raise ValueError("The frozen MEX member size does not match the report.")
            write_new(output, b"")
            with archive.open(name) as source, output.open("wb") as stream:
                shutil.copyfileobj(source, stream, length=1024 * 1024)
            if file_identity(output) != (info["sha256"], info["bytes"]):
                raise ValueError("The frozen MEX member failed its checksum.")


def rna_summary(analysis: dict) -> dict:
    excluded = {"genes", "transcripts", "rows", "normalized_expression", "batch_adjusted_expression"}
    return {key: value for key, value in analysis.items() if key not in excluded}


def matrix_input(request: MatrixInputRequest) -> tuple[bytes, str]:
    from . import single_cell_qc

    path = Path(request.input_file)
    data = read_bounded(path, single_cell_qc.MAX_BYTES)
    features = read_bounded(Path(request.features_file), single_cell_qc.MAX_BYTES) if request.features_file else None
    barcodes = read_bounded(Path(request.barcodes_file), single_cell_qc.MAX_BYTES) if request.barcodes_file else None
    if features is None and barcodes is None:
        return data, path.name
    if data.startswith(b"PK\x03\x04"):
        raise ValueError("Use sidecars inside the matrix ZIP or as separate files.")
    if sum(len(x) for x in (data, features, barcodes) if x is not None) > single_cell_qc.MAX_BYTES:
        raise ValueError("Matrix and sidecars together exceed 32 MiB.")
    return single_cell_qc.bundle(data, features, barcodes), "matrix-and-labels.zip"


AnalysisRequest = (FastqRequest | MatrixRequest | FastqAlignmentRequest | RNASeqRequest | CellExpressionRequest | CellUMIRequest
                   | TranscriptQuantRequest | CountMergeRequest | BulkRNARequest)


def run(store: Store, request: AnalysisRequest) -> dict:
    path = Path(request.input_file)
    folder = Path(request.out_dir) if request.out_dir else None
    if folder is not None and (folder.exists() or folder.is_symlink()):
        raise ValueError("Choose a new output directory for the analysis.")
    if isinstance(request, (RNASeqRequest, CellUMIRequest)):
        # The caller's destination filesystem or the system temp filesystem
        # holds the intermediate artifacts, independent of the workspace DB.
        with TemporaryDirectory(prefix=".openmollab-omics-", dir=folder.parent if folder is not None else None) as temp:
            return _run(store, request, path, folder, Path(temp))
    return _run(store, request, path, folder)


def _run(store: Store, request: AnalysisRequest, path: Path, folder: Path | None, scratch: Path | None = None) -> dict:
    from . import evidence_runs

    bam = None
    index = None
    matrix_file = None
    droplets = None
    runtime: dict = {}
    if isinstance(request, RNASeqRequest):
        from . import rna_index, rna_seq

        mate = Path(request.mate_file) if request.mate_file else None
        assert scratch is not None
        bam = scratch / "alignments.bam"
        analysis, runtime = rna_seq.analyze_to_files(
            path, Path(request.reference_file), Path(request.annotation_file), mate, output_bam=bam,
            index_cache=None if request.no_reference_cache else store.root / "rna-indexes",
            phred_offset=request.phred_offset, min_mapq=request.min_mapq,
            library_strand=request.library_strand, max_fragment_bases=request.max_fragment_bases,
        )
        index, info = rna_index.create_for_file(bam, analysis["bam"]["sha256"])
        analysis.update(analysis_version="rna_seq_v3", bam_index=info.model_dump())
        kind = "rna_seq"
        data = canonical(evidence_runs.rna_manifest(analysis)).encode("utf-8")
        filename = "rna-seq-sources.json"
    elif isinstance(request, TranscriptQuantRequest):
        from . import transcript_quant

        analysis = transcript_quant.analyze(
            path, Path(request.transcriptome_file), Path(request.transcript_map_file),
            Path(request.mate_file) if request.mate_file is not None else None,
            phred_offset=request.phred_offset, min_mapq=request.min_mapq, strand=request.strand,
            max_fragment_bases=request.max_fragment_bases, mean_fragment_length=request.mean_fragment_length,
        )
        kind = "rna_transcript_quant"
        data = canonical(evidence_runs.transcript_manifest(analysis)).encode("utf-8")
        filename = "transcript-quant-sources.json"
    elif isinstance(request, CountMergeRequest):
        from . import rna_count_merge

        analysis = rna_count_merge.analyze(path)
        kind = "rna_count_merge"
        data = canonical(rna_count_merge.manifest_for(analysis)).encode("utf-8")
        filename = "rna-count-merge-sources.json"
    elif isinstance(request, BulkRNARequest):
        from . import bulk_rna_de, rna_count_merge

        merged = read_bounded(path, rna_count_merge.MAX_REPORT_BYTES)
        metadata = read_bounded(Path(request.metadata_file), bulk_rna_de.MAX_METADATA_BYTES)
        analysis = bulk_rna_de.analyze(
            merged, metadata, test_condition=request.test_condition, reference_condition=request.reference_condition,
            adjust_batch=request.adjust_batch, adjust_gene_length=request.adjust_gene_length,
            min_replicates=request.min_replicates, min_count=request.min_count,
            method=request.method, round_estimated_counts=request.round_estimated_counts,
        )
        kind = "bulk_rna_de"
        data = canonical(evidence_runs.bulk_rna_manifest(analysis)).encode("utf-8")
        filename = "bulk-rna-de-sources.json"
    elif isinstance(request, CellUMIRequest):
        from . import single_cell_umi

        assert scratch is not None
        analysis = single_cell_umi.analyze(
            path, Path(request.mate_file), Path(request.transcriptome_file), Path(request.transcript_map_file),
            Path(request.barcode_whitelist_file), scratch, barcode_length=request.barcode_length, umi_length=request.umi_length,
            phred_offset=request.phred_offset, min_tag_phred=request.min_tag_phred, min_mapq=request.min_mapq, strand=request.strand,
            barcode_correction=request.barcode_correction, max_correction_phred=request.max_correction_phred,
            cell_min_umis=request.cell_min_umis, ambient_fraction=request.ambient_fraction,
            background_max_umis=request.background_max_umis, min_background_barcodes=request.min_background_barcodes,
            min_background_umis=request.min_background_umis,
            auto_cell_calling=request.auto_cell_calling, auto_ambient=request.auto_ambient,
            ambient_marker_genes=request.ambient_marker_genes,
            detect_doublets=request.detect_doublets, expected_doublet_rate=request.expected_doublet_rate,
            doublet_seed=request.doublet_seed,
            marker_free_ambient=request.marker_free_ambient, detect_homotypic_doublets=request.detect_homotypic_doublets,
        )
        matrix_file = scratch / "matrix.zip"
        if evidence_runs.droplet_descriptor(analysis) is not None:
            droplets = scratch / "droplet-analysis.zip"
        kind = "single_cell_umi"
        data = canonical(evidence_runs.umi_manifest(analysis)).encode("utf-8")
        filename = "umi-sources.json"
    elif isinstance(request, FastqAlignmentRequest):
        from . import fastq_alignment

        mate = Path(request.mate_file) if request.mate_file else None
        bed = Path(request.features_file) if request.features_file else None
        analysis = fastq_alignment.analyze(
            path, Path(request.reference_file), mate, bed, phred_offset=request.phred_offset,
            min_mapq=request.min_mapq, max_fragment_bases=request.max_fragment_bases,
            max_alignment_rows=request.max_alignment_rows,
        )
        kind = "fastq_alignment"
        data = canonical(evidence_runs.alignment_manifest(analysis)).encode("utf-8")
        filename = "alignment-sources.json"
    elif isinstance(request, FastqRequest):
        from . import fastq_qc

        mate = Path(request.mate_file) if request.mate_file else None
        analysis = fastq_qc.analyze(path, mate, phred_offset=request.phred_offset, max_profile_cycles=request.max_profile_cycles)
        kind = "fastq_qc"
        data = canonical(evidence_runs.fastq_manifest(analysis)).encode("utf-8")
        filename = "fastq-sources.json"
    elif isinstance(request, CellExpressionRequest):
        from . import single_cell_de

        matrix, _ = matrix_input(request)
        metadata = read_bounded(Path(request.metadata_file), 8 * 1024 * 1024)
        analysis = single_cell_de.analyze(
            matrix, metadata, mode=request.mode, orientation=request.orientation, target_sum=request.target_sum,
            min_cells_per_cluster=request.min_cells_per_cluster, cluster=request.cluster,
            test_condition=request.test_condition, reference_condition=request.reference_condition,
            min_replicates=request.min_replicates, paired=request.paired, adjust_batch=request.adjust_batch,
        )
        analysis["matrix_input_media_type"] = analysis.get("input_media_type")
        analysis["input_media_type"] = "application/zip"
        kind = "single_cell_expression"
        data = evidence_runs.expression_bundle(matrix, metadata)
        filename = "matrix-and-cell-metadata.zip"
    elif isinstance(request, CellAnalysisRequest):
        from . import single_cell_downstream

        data, filename = matrix_input(request)
        params = request.model_dump(exclude={"input_file", "project_id", "label", "out_dir", "features_file", "barcodes_file"})
        analysis = single_cell_downstream.analyze(data, **params)
        kind = "single_cell_downstream"
    else:
        from . import single_cell_qc

        data, filename = matrix_input(request)
        analysis = single_cell_qc.analyze(data, orientation=request.orientation,
                                          mitochondrial_prefix=request.mitochondrial_prefix)
        kind = "single_cell_qc"
    result = {"kind": kind, "analysis": analysis, **runtime}
    if kind in {"fastq_alignment", "single_cell_downstream", "rna_seq", "rna_transcript_quant", "rna_count_merge", "bulk_rna_de",
                "single_cell_expression", "single_cell_umi"}:
        result["status"] = analysis["status"]
    if folder is not None:
        result["exports"] = export_report(folder, kind, analysis, bam=bam, index=index, matrix=matrix_file, droplets=droplets)
    try:
        if request.project_id is not None:
            store.initialize()
            result["archive"] = evidence_runs.archive_assessment(
                store, request.project_id, kind, data, filename, request.label or path.name, analysis, bam=bam,
                index=index,
                matrix=matrix_file, droplets=droplets,
            )
    except BaseException:
        if folder is not None:
            for name in result["exports"]:
                (folder / name).unlink()
            folder.rmdir()
        raise
    if folder is not None:
        excluded = {"reads", "cells", "features", "alignments", "normalized_matrix", "pca", "rows",
                    "pseudobulk_counts", "pseudobulk_features", "gene_counts"}
        result["analysis"] = {key: value for key, value in analysis.items() if key not in excluded}
    if (isinstance(request, RNAReportRequest) and request.summary_only) or (kind == "bulk_rna_de" and folder is not None):
        result["analysis"] = rna_summary(analysis)
    return result


def add_commands(sub: argparse._SubParsersAction) -> None:
    for name, description in (
        ("fastq-qc", "Summarize local FASTQ reads and qualities, including gzip and paired ends."),
        ("single-cell-qc", "Import Matrix Market or 10x MEX and compute basic single-cell QC."),
        ("fastq-align", "Align local short reads against a FASTA and count unique fragments."),
        ("single-cell-analyze", "Filter and normalize a count matrix, reduce dimensions, and cluster."),
        ("rna-seq", "Splice-align short RNA-seq reads and export gene counts and a coordinate-sorted BAM."),
        ("rna-transcript-quant", "Estimate transcript and gene abundance from local FASTQ and a transcriptome FASTA."),
        ("rna-count-merge", "Merge comparable RNA count reports into sample-by-feature tables."),
        ("bulk-rna-de", "Test a bulk RNA-seq condition contrast from merged counts, with optional batch adjustment."),
        ("single-cell-expression", "Report cluster marker genes or replicated condition differential expression."),
        ("single-cell-umi", "Count gene UMIs from paired barcode/UMI and cDNA FASTQ into a 10x MEX matrix."),
    ):
        parser = sub.add_parser(name, help=description)
        parser.add_argument("input_file")
        parser.add_argument("--project-id", help="Existing project for the immutable analysis archive.")
        parser.add_argument("--label", default="")
        parser.add_argument("--out-dir", help="Write results to a new directory.")
        if name in {"rna-transcript-quant", "rna-count-merge", "bulk-rna-de"}:
            parser.add_argument("--summary-only", action="store_true", help="Keep the full tables in the exports or project archive.")
        if name == "single-cell-umi":
            parser.add_argument("--mate", dest="mate_file", required=True)
            parser.add_argument("--transcriptome", dest="transcriptome_file", required=True)
            parser.add_argument("--transcript-map", dest="transcript_map_file", required=True)
            parser.add_argument("--barcode-whitelist", dest="barcode_whitelist_file", required=True)
            parser.add_argument("--barcode-length", type=int, default=16)
            parser.add_argument("--umi-length", type=int, default=12)
            parser.add_argument("--phred-offset", type=int, choices=(33, 64), default=33)
            parser.add_argument("--min-tag-phred", type=int, default=10)
            parser.add_argument("--min-mapq", type=int, default=20)
            parser.add_argument("--strand", choices=("unstranded", "forward", "reverse"), default="unstranded")
            parser.add_argument("--barcode-correction", choices=("exact", "hamming1"), default="exact")
            parser.add_argument("--max-correction-phred", type=int, default=20)
            parser.add_argument("--cell-min-umis", type=int)
            parser.add_argument("--ambient-fraction", type=float)
            parser.add_argument("--background-max-umis", type=int)
            parser.add_argument("--min-background-barcodes", type=int, default=3)
            parser.add_argument("--min-background-umis", type=int, default=10)
            parser.add_argument("--auto-cell-calling", action="store_true")
            parser.add_argument("--auto-ambient", action="store_true")
            parser.add_argument("--marker-free-ambient", action="store_true",
                                help="Estimate ambient RNA from background and distinct expression groups.")
            parser.add_argument("--ambient-marker-gene", dest="ambient_marker_genes", action="append", default=[])
            parser.add_argument("--detect-doublets", action="store_true")
            parser.add_argument("--detect-homotypic-doublets", action="store_true")
            parser.add_argument("--expected-doublet-rate", type=float)
            parser.add_argument("--doublet-seed", type=int, default=0)
        elif name == "rna-transcript-quant":
            parser.add_argument("--transcriptome", dest="transcriptome_file", required=True)
            parser.add_argument("--transcript-map", dest="transcript_map_file", required=True)
            parser.add_argument("--mate", dest="mate_file")
            parser.add_argument("--phred-offset", type=int, choices=(33, 64), default=33)
            parser.add_argument("--min-mapq", type=int, default=20)
            parser.add_argument("--strand", choices=("unstranded", "forward", "reverse"), default="unstranded")
            parser.add_argument("--max-fragment-bases", type=int, default=1000)
            parser.add_argument("--mean-fragment-length", type=float)
        elif name == "rna-count-merge":
            continue
        elif name == "bulk-rna-de":
            parser.add_argument("--metadata", dest="metadata_file", required=True)
            parser.add_argument("--test-condition", required=True)
            parser.add_argument("--reference-condition", required=True)
            parser.add_argument("--adjust-batch", action="store_true")
            parser.add_argument("--no-gene-length-adjustment", dest="adjust_gene_length", action="store_false")
            parser.add_argument("--min-replicates", type=int, default=3)
            parser.add_argument("--min-count", type=float, default=10)
            parser.add_argument("--method", choices=("ols", "negative-binomial"), default="ols")
            parser.add_argument("--round-estimated-counts", action="store_true",
                                help="Explicitly round transcript-estimated counts for a negative-binomial fit.")
        elif name.startswith("fastq-") or name == "rna-seq":
            parser.add_argument("--mate", dest="mate_file")
            parser.add_argument("--phred-offset", type=int, choices=(33, 64), default=33)
            if name == "rna-seq":
                parser.add_argument("--reference", dest="reference_file", required=True)
                parser.add_argument("--annotation", dest="annotation_file", required=True, help="Local GTF exon annotation.")
                parser.add_argument("--min-mapq", type=int, default=20)
                parser.add_argument("--library-strand", choices=("unstranded", "forward", "reverse"), default="unstranded")
                parser.add_argument("--max-fragment-bases", type=int, default=100_000)
                parser.add_argument("--no-reference-cache", action="store_true")
            elif name == "fastq-align":
                parser.add_argument("--reference", dest="reference_file", required=True)
                parser.add_argument("--features", dest="features_file", help="Local BED features for optional counting.")
                parser.add_argument("--min-mapq", type=int, default=20)
                parser.add_argument("--max-fragment-bases", type=int, default=1000)
                parser.add_argument("--max-alignment-rows", type=int, default=10000)
            else:
                parser.add_argument("--max-profile-cycles", type=int, default=500)
        else:
            parser.add_argument("--features", dest="features_file")
            parser.add_argument("--barcodes", dest="barcodes_file")
            parser.add_argument("--orientation", choices=("features_by_cells", "cells_by_features"),
                                default="features_by_cells")
            if name != "single-cell-expression":
                parser.add_argument("--mitochondrial-prefix")
            if name == "single-cell-analyze":
                parser.add_argument("--min-counts", type=int, default=1)
                parser.add_argument("--min-features", type=int, default=1)
                parser.add_argument("--max-mito-pct", type=float)
                parser.add_argument("--min-cells-per-feature", type=int, default=1)
                parser.add_argument("--target-sum", type=float, default=10000)
                parser.add_argument("--n-components", type=int, default=10)
                parser.add_argument("--n-clusters", type=int, default=2)
                parser.add_argument("--seed", type=int, default=0)
            if name == "single-cell-expression":
                parser.add_argument("--metadata", dest="metadata_file", required=True)
                parser.add_argument("--mode", choices=("markers", "contrast"), required=True)
                parser.add_argument("--target-sum", type=float, default=10000)
                parser.add_argument("--min-cells-per-cluster", type=int, default=3)
                parser.add_argument("--cluster")
                parser.add_argument("--test-condition")
                parser.add_argument("--reference-condition")
                parser.add_argument("--min-replicates", type=int, default=3)
                parser.add_argument("--paired", action="store_true")
                parser.add_argument("--adjust-batch", action="store_true")


def launch(root: Path, args: argparse.Namespace) -> dict:
    fields = {key: value for key, value in vars(args).items() if key not in ("command", "data_dir")}
    commands: dict[str, type[AnalysisRequest]] = {
        "fastq-qc": FastqRequest, "single-cell-qc": MatrixRequest,
        "fastq-align": FastqAlignmentRequest, "single-cell-analyze": CellAnalysisRequest,
        "rna-seq": RNASeqRequest, "rna-transcript-quant": TranscriptQuantRequest, "rna-count-merge": CountMergeRequest,
        "single-cell-expression": CellExpressionRequest, "bulk-rna-de": BulkRNARequest,
        "single-cell-umi": CellUMIRequest,
    }
    return run(Store(root), commands[args.command].model_validate(fields))
