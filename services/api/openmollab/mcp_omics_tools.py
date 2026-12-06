"""MCP tools for measured assays, sequencing verification, and omics workflows (Layer 4)."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from . import (
    elisa_workflow,
    evidence_runs,
    lab_excel,
    lab_instruments,
    measurement_workflow,
    melt,
    omics_workflow,
    sanger,
    sequences,
    whole_plasmid,
)
from .local_cli import read_bounded
from .mcp_registry import register_tool, require_path_arg
from .mcp_schemas import SEQ_SOURCE_PROPS, make_schema


def register_omics_tools() -> None:
    """Register acquired-measurement, verification, and omics MCP tools."""
    register_tool(
        {
            "name": "analyze_elisa",
            "description": "Fit a four-parameter logistic calibration to an OD450 CSV. An optional project ID archives the original CSV and frozen results.",
            "inputSchema": make_schema({
                "input_file": {"type": "string", "description": "Local UTF-8 plate CSV path."},
                "project_id": {"type": "string"},
                "label": {"type": "string", "maxLength": 200},
                "instrument": {"type": "string", "maxLength": 200},
            }, ["input_file"]),
        },
        lambda srv, a: elisa_workflow.run(srv.store, elisa_workflow.AnalysisOptions.model_validate(a)),
    )
    register_tool(
        {
            "name": "get_elisa_measurement",
            "description": "Read a project's frozen ELISA result and optionally export the original CSV in base64.",
            "inputSchema": make_schema({
                "project_id": {"type": "string"},
                "run_id": {"type": "string"},
                "include_input": {"type": "boolean", "default": False},
            }, ["project_id", "run_id"]),
        },
        lambda srv, a: elisa_workflow.read_archive(srv.init_store(), elisa_workflow.ReadOptions.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_dpcr",
            "description": "Quantify preclassified digital PCR partitions in a local RDML file; optionally archive source and result.",
            "inputSchema": measurement_workflow.PartitionRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.run(
            srv.store, "dpcr", measurement_workflow.PartitionRequest.model_validate(a)
        ),
    )
    register_tool(
        {
            "name": "analyze_gel_image",
            "description": ("Detect lanes and bands in a local PNG, JPEG or TIFF. Options can specify a crop, polarity, "
                            "lane ranges and an explicit ladder. A project ID archives reviewed-quality results."),
            "inputSchema": measurement_workflow.GelRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.run(
            srv.store, "gel", measurement_workflow.GelRequest.model_validate(a)
        ),
    )
    register_tool(
        {
            "name": "analyze_fastq_qc",
            "description": "Stream local FASTQ or FASTQ.gz, check pairing, and report read and base quality. The optional project archive contains QC and original-file digests.",
            "inputSchema": omics_workflow.FastqRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.FastqRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_qc",
            "description": "Import local Matrix Market counts and optional feature/barcode labels, and report unfiltered per-cell and per-feature QC.",
            "inputSchema": omics_workflow.MatrixRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.MatrixRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "align_fastq",
            "description": "Align short FASTQ reads to an explicit local FASTA. Report fragment counts per contig and optionally BED feature.",
            "inputSchema": omics_workflow.FastqAlignmentRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.FastqAlignmentRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_downstream",
            "description": "Filter local single-cell counts, normalize, compute PCA and cluster. Export cells, features and a sparse normalized matrix.",
            "inputSchema": omics_workflow.CellAnalysisRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellAnalysisRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_rna_seq",
            "description": "Splice-align local RNA-seq reads to a FASTA with GTF exon annotations. Export gene counts, coordinate-sorted BAM and CSI index, with optional project archiving.",
            "inputSchema": omics_workflow.RNASeqRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.RNASeqRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "quantify_rna_transcripts",
            "description": "Estimate transcript and gene fragment counts and TPM from local FASTQ, transcriptome FASTA and transcript-to-gene TSV.",
            "inputSchema": omics_workflow.TranscriptQuantRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.TranscriptQuantRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "merge_rna_counts",
            "description": "Merge comparable RNA count reports from a local JSON samples manifest into feature-by-sample count tables.",
            "inputSchema": omics_workflow.CountMergeRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CountMergeRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_bulk_rna_de",
            "description": "Test bulk RNA-seq differential expression from merged counts and metadata using log-expression regression or a negative-binomial count model with optional batch covariates.",
            "inputSchema": omics_workflow.BulkRNARequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.BulkRNARequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_single_cell_expression",
            "description": "Rank cluster markers or test a pseudobulk condition contrast from local counts, with optional paired-subject and batch adjustment from barcode metadata.",
            "inputSchema": omics_workflow.CellExpressionRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellExpressionRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "count_single_cell_umis",
            "description": "Count gene UMIs in paired barcode/UMI and cDNA FASTQ. Export 10x MEX with optional cell calling, marker-free or controlled ambient RNA correction, and mixed-profile or homotypic doublet candidate scores.",
            "inputSchema": omics_workflow.CellUMIRequest.model_json_schema(),
        },
        lambda srv, a: omics_workflow.run(srv.store, omics_workflow.CellUMIRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "get_measurement_evidence",
            "description": "Read a frozen result. Export archived input bytes or re-export FASTQ, RNA-seq (including BAM) and single-cell analysis files.",
            "inputSchema": measurement_workflow.ReadRequest.model_json_schema(),
        },
        lambda srv, a: measurement_workflow.read(srv.store, measurement_workflow.ReadRequest.model_validate(a)),
    )
    register_tool(
        {
            "name": "assemble_sanger_reads",
            "description": "Mott quality-trim and align multiple forward/reverse Sanger reads against a reference construct, building a consensus, strand coverage map (0x / single-strand / bidirectional >=2x), and CDS-annotated variant table.",
            "inputSchema": make_schema({
                "project_id": {"type": "string"},
                "sequence_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "start": {"type": "integer", "minimum": 0, "default": 0},
                "end": {"type": "integer", "minimum": 1},
                "reads": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"type": "object"}},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "min_aligned_bases": {"type": "integer", "default": 15},
                "genetic_code": {"type": "integer", "default": 1},
            }, required=["project_id", "sequence_id", "reads"]),
        },
        lambda srv, a: _mcp_assemble_sanger(srv, a),
    )
    register_tool(
        {
            "name": "preview_excel",
            "description": "Safely preview sheets, headers, column hints, and first 15 rows of a local values-only .xlsx file without executing formulas.",
            "inputSchema": make_schema({
                "file_path": {"type": "string"},
                "sheet": {"type": "string"},
                "header_row": {"type": "integer", "minimum": 1},
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 50, "default": 15},
            }, required=["file_path"]),
        },
        lambda _srv, a: lab_excel.preview_qpcr_xlsx(
            read_bounded(require_path_arg(a), lab_excel.MAX_WORKBOOK_BYTES),
            sheet=a.get("sheet"),
            header_row=a.get("header_row"),
            max_rows=int(a.get("max_rows", 15)),
        ),
    )
    register_tool(
        {
            "name": "preview_rdml",
            "description": "Inspect experiments, runs, observed sample IDs, and target assays in a local RDML 1.2–1.4 file.",
            "inputSchema": make_schema({
                "file_path": {"type": "string"},
            }, required=["file_path"]),
        },
        lambda _srv, a: lab_instruments.inspect_rdml(
            read_bounded(require_path_arg(a), lab_instruments.MAX_SOURCE)
        ),
    )
    register_tool(
        {
            "name": "archive_sanger_assembly",
            "description": "Assemble multiple Sanger reads against a project construct and immutably archive the assembly into evidence_runs (kind='sanger_assembly') for RUO report embedding.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "sequence_id": {"type": "string", "minLength": 1},
                "revision": {"type": "integer", "minimum": 1},
                "start": {"type": "integer", "minimum": 0, "default": 0},
                "end": {"type": "integer", "minimum": 1},
                "reads": {"type": "array", "minItems": 1, "maxItems": 24, "items": {"type": "object"}},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "label": {"type": "string", "default": ""},
                "saved_pair_id": {"type": "string"},
                "instrument": {"type": "string", "default": ""},
            }, required=["project_id", "sequence_id", "reads"]),
        },
        lambda srv, a: evidence_runs.archive_sanger_assembly_run(
            srv.init_store(),
            str(a["project_id"]),
            evidence_runs.SangerAssemblyArchiveInput.model_validate({k: v for k, v in a.items() if k != "project_id"}),
        ),
    )
    register_tool(
        {
            "name": "analyze_crispr_sanger_edit",
            "description": "Offline CRISPR Sanger editing efficiency deconvolution (ICE/TIDE NNLS) from paired wild-type control and edited .ab1 traces (accepts local file paths or base64).",
            "inputSchema": make_schema({
                "control_file_path": {"type": "string", "description": "Local path to wild-type control .ab1 file."},
                "control_ab1_base64": {"type": "string", "description": "Base64-encoded wild-type control .ab1 bytes."},
                "edited_file_path": {"type": "string", "description": "Local path to CRISPR-edited .ab1 file."},
                "edited_ab1_base64": {"type": "string", "description": "Base64-encoded edited .ab1 bytes."},
                "guide_sequence": {"type": "string", "minLength": 17, "maxLength": 25},
                "cut_offset_from_3p": {"type": "integer", "minimum": 0, "maximum": 12, "default": 3},
                "max_indel_bp": {"type": "integer", "minimum": 3, "maximum": 30, "default": 15},
                "enable_trimming": {"type": "boolean", "default": True},
                "mott_error_cutoff": {"type": "number", "default": 0.05},
                "alignment_window_bp": {"type": "integer", "default": 40},
                "decomposition_window_bp": {"type": "integer", "default": 80},
            }, required=["guide_sequence"]),
        },
        lambda _srv, a: _mcp_crispr_sanger_edit(a),
    )
    register_tool(
        {
            "name": "analyze_qpcr_melt",
            "description": "Summarize qPCR melt curves with raw negative slope, optional Savitzky-Golay smoothing & baseline correction, and side-by-side theoretical amplicon Tm comparison.",
            "inputSchema": make_schema({
                "file_path": {"type": "string", "description": "Optional local JSON file matching MeltInput."},
                "curves": {"type": "array", "items": {"type": "object"}},
                "minimum_peak_height": {"type": "number", "default": 0},
                "enable_smoothing": {"type": "boolean", "default": False},
                "sg_window": {"type": "integer", "minimum": 5, "maximum": 31, "default": 7},
                "sg_polyorder": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
                "baseline_correction": {"type": "boolean", "default": False},
                "sort_by_temperature": {
                    "type": "boolean",
                    "default": False,
                    "description": "Opt-in temperature sorting for raw instrument melt exports with minor temperature reversals.",
                },
                "expected_amplicon_sequence": {"type": "string"},
                "expected_amplicon_conditions": {"type": "object"},
            }),
        },
        lambda _srv, a: _mcp_analyze_melt(a, melt),
    )
    register_tool(
        {
            "name": "verify_whole_plasmid",
            "description": (
                "Verify a Nanopore / Plasmidsaurus whole-plasmid consensus (.fasta/.fastq via text, base64, or local file_path) "
                "against an expected plasmid construct with circular origin normalization, homopolymer/SV detection, and CDS impact."
            ),
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "consensus_text": {"type": "string", "description": "Inline FASTA, FASTQ, or raw DNA consensus string."},
                "consensus_base64": {"type": "string", "description": "Base64-encoded FASTA/FASTQ consensus payload."},
                "consensus_file_path": {"type": "string", "description": "Path to a local .fasta/.fastq consensus file."},
                "input_format": {"type": "string", "enum": ["auto", "fasta", "fastq", "raw"], "default": "auto"},
                "consensus_name": {"type": "string"},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "low_quality_phred": {"type": "integer", "minimum": 5, "maximum": 45, "default": 20},
                "sv_min_bp": {"type": "integer", "minimum": 15, "maximum": 500, "default": 30},
            }),
        },
        lambda srv, a: _mcp_verify_whole_plasmid(srv, a, whole_plasmid),
    )
    register_tool(
        {
            "name": "archive_whole_plasmid",
            "description": (
                "Verify a whole-plasmid long-read consensus against a project sequence and immutably archive the result "
                "into evidence_runs (kind='whole_plasmid') for frozen RUO report embedding."
            ),
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "sequence_id": {"type": "string", "minLength": 1},
                "revision": {"type": "integer", "minimum": 1},
                "consensus_text": {"type": "string"},
                "consensus_base64": {"type": "string"},
                "consensus_file_path": {"type": "string"},
                "input_format": {"type": "string", "enum": ["auto", "fasta", "fastq", "raw"], "default": "auto"},
                "consensus_name": {"type": "string"},
                "label": {"type": "string", "default": ""},
                "saved_pair_id": {"type": "string"},
                "instrument": {"type": "string", "default": "Nanopore"},
            }, required=["project_id", "sequence_id"]),
        },
        lambda srv, a: _mcp_archive_whole_plasmid(srv, a, evidence_runs, whole_plasmid),
    )


def _mcp_assemble_sanger(srv: Any, args: dict[str, Any]) -> dict[str, Any]:
    store = srv.init_store()
    body = sanger.SangerAssemblyInput.model_validate(args)
    with store.tx() as db:
        ref = sequences.get_revision(db, body.sequence_id, body.revision, body.project_id)
    return sanger.assemble_reads(store, ref, body)


def _mcp_crispr_sanger_edit(args: dict[str, Any]) -> dict[str, Any]:
    payload = dict(args)
    ctrl_path = payload.pop("control_file_path", None)
    edit_path = payload.pop("edited_file_path", None)
    if ctrl_path:
        raw = read_bounded(Path(str(ctrl_path)), sanger.MAX_FILE)
        payload["control_ab1_base64"] = base64.b64encode(raw).decode("ascii")
    if edit_path:
        raw = read_bounded(Path(str(edit_path)), sanger.MAX_FILE)
        payload["edited_ab1_base64"] = base64.b64encode(raw).decode("ascii")
    body = sanger.CrisprEditInput.model_validate(payload)
    return sanger.analyze_crispr_editing(body)


def _mcp_analyze_melt(args: dict[str, Any], melt_mod) -> dict[str, Any]:
    if args.get("file_path"):
        raw = read_bounded(Path(str(args["file_path"])), 2 * 1024 * 1024)
        spec = json.loads(raw.decode("utf-8-sig"))
        for key in (
            "minimum_peak_height", "enable_smoothing", "sg_window", "sg_polyorder",
            "baseline_correction", "sort_by_temperature",
            "expected_amplicon_sequence", "expected_amplicon_conditions",
        ):
            if key in args and args[key] is not None:
                spec[key] = args[key]
    else:
        spec = {k: v for k, v in args.items() if k != "file_path"}
    res = melt_mod.summarize_curves(melt_mod.MeltInput.model_validate(spec)).model_dump(mode="json")
    res["validation"] = "not_assessed"
    return res


def _mcp_verify_whole_plasmid(srv: Any, args: dict[str, Any], wp_mod) -> dict[str, Any]:
    payload = dict(args)
    fpath = payload.pop("consensus_file_path", None)
    if fpath:
        raw = read_bounded(Path(str(fpath)), wp_mod.MAX_CONSENSUS_BYTES)
        payload["consensus_text"] = raw.decode("utf-8-sig")
        payload.setdefault("consensus_name", Path(str(fpath)).name)
    body = wp_mod.WholePlasmidVerifyInput.model_validate(payload)
    store = srv.init_store() if (body.project_id or body.sequence_id) else None
    return wp_mod.verify_whole_plasmid(body, store=store)


def _mcp_archive_whole_plasmid(srv: Any, args: dict[str, Any], ev_mod, wp_mod) -> dict[str, Any]:
    payload = dict(args)
    pid = str(payload.pop("project_id"))
    fpath = payload.pop("consensus_file_path", None)
    if fpath:
        raw = read_bounded(Path(str(fpath)), wp_mod.MAX_CONSENSUS_BYTES)
        payload["consensus_text"] = raw.decode("utf-8-sig")
        payload.setdefault("consensus_name", Path(str(fpath)).name)
    body = ev_mod.WholePlasmidArchiveInput.model_validate(payload)
    return ev_mod.archive_whole_plasmid_run(srv.init_store(), pid, body)
