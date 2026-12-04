"""Static JSON-Schema builders and core MCP tool definitions for OpenMolLab (Layer 4 helper)."""
from __future__ import annotations

from typing import Any

from . import cloning, codon_opt

SEQ_SOURCE_PROPS: dict[str, Any] = {
    "project_id": {"type": "string", "description": "Existing project ID (use with sequence_id)."},
    "sequence_id": {"type": "string", "description": "Existing sequence ID in project_id."},
    "revision": {"type": "integer", "minimum": 1, "description": "Optional sequence revision."},
    "sequence": {"type": "string", "description": "Inline DNA/cDNA sequence, FASTA text, or GenBank text."},
    "format": {"type": "string", "enum": ["raw", "fasta", "genbank"], "default": "raw"},
    "topology": {"type": "string", "enum": ["linear", "circular"]},
    "name": {"type": "string"},
}


def make_schema(properties: dict[str, Any], required: list[str] | None = None, *, extra: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        out["required"] = required
    if not extra:
        out["additionalProperties"] = False
    return out


def core_tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "analyze_linregpcr",
            "description": "Analyze raw RDML 1.2/1.3 amplification curves with the published LinRegPCR engine and return its TSV.",
            "inputSchema": make_schema({
                "file_path": {"type": "string", "minLength": 1},
                "experiment": {"type": "string", "minLength": 1},
                "run": {"type": "string", "minLength": 1},
            }, required=["file_path", "experiment", "run"]),
        },
        {
            "name": "fetch_lims_preview",
            "description": "Read one qPCR batch from the selected loopback LIMS bridge, save a new preview file and return its confirmation digest.",
            "inputSchema": make_schema({
                "port": {"type": "integer", "minimum": 1024, "maximum": 65535},
                "batch": {"type": "string", "minLength": 1, "maxLength": 64},
                "preview_path": {"type": "string", "minLength": 1},
            }, required=["port", "batch", "preview_path"]),
        },
        {
            "name": "package_lims_preview",
            "description": "Verify a previously saved preview and its digest, then write a new lab ZIP for run_measurement_workflow.",
            "inputSchema": make_schema({
                "preview_path": {"type": "string", "minLength": 1},
                "confirmation_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                "archive_path": {"type": "string", "minLength": 1},
            }, required=["preview_path", "confirmation_sha256", "archive_path"]),
        },
        {
            "name": "list_projects",
            "description": "List local OpenMolLab projects stored in the shared SQLite workspace.",
            "inputSchema": make_schema({
                "limit": {"type": "integer", "minimum": 1, "maximum": 250, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "include_archived": {"type": "boolean", "default": False},
            }),
        },
        {
            "name": "create_project",
            "description": "Create a new project in the shared local OpenMolLab workspace.",
            "inputSchema": make_schema({
                "name": {"type": "string", "minLength": 1, "maxLength": 200},
                "description": {"type": "string", "maxLength": 10000, "default": ""},
            }, required=["name"]),
        },
        {
            "name": "list_sequences",
            "description": "List active sequences in a project.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 250, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "include_archived": {"type": "boolean", "default": False},
            }, required=["project_id"]),
        },
        {
            "name": "get_sequence",
            "description": "Read a full sequence revision (bases, SHA-256, topology, features, metadata).",
            "inputSchema": make_schema({
                "sequence_id": {"type": "string", "minLength": 1},
                "project_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
            }, required=["sequence_id"]),
        },
        {
            "name": "import_sequence",
            "description": "Import raw DNA, FASTA, GenBank, EMBL, SnapGene (.dna), or GFF3 record(s) into a shared local project (from text, base64_data, or local file_path).",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "format": {"type": "string", "enum": ["raw", "fasta", "genbank", "embl", "snapgene", "gff3"], "default": "fasta"},
                "text": {"type": "string"},
                "base64_data": {"type": "string", "description": "Base64-encoded binary .dna payload for snapgene format."},
                "file_path": {"type": "string", "description": "Optional path to a local sequence file (.fasta, .gb, .embl, .dna, .gff3)."},
                "name": {"type": "string"},
                "topology": {"type": "string", "enum": ["linear", "circular"]},
                "organism": {"type": "string"},
            }, required=["project_id"]),
        },
        {
            "name": "design_primers",
            "description": (
                "Design deterministic PCR, qPCR (with optional TaqMan probe or exon junction), or cloning primers "
                "(with 5' tails or fixed primers) on ANY linear or circular DNA/cDNA sequence via local Primer3."
            ),
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "parameters": {"type": "object", "description": "Primer3 DesignParams object (profile, tm_celsius, product_size_bp, pick_internal_oligo, five_prime_tail_forward, etc.)."},
                "target": {"type": "object", "description": "Optional target interval ({segments: [{start, end}], strand: 1})."},
                "save_to_project_id": {"type": "string", "description": "Optional project ID to save the designed construct and top primer pair."},
                "save_pair_name": {"type": "string", "description": "Optional label for the saved primer pair."},
            }),
        },
        {
            "name": "analyze_thermo",
            "description": "Calculate Primer3 / full-chain long-oligo (>60 bp) MFE thermodynamics, polymerase-specific Tm, PCR kinetics, hairpin, homodimer, heterodimer, and 3' stability for 1–3 DNA oligos (8–160 nt).",
            "inputSchema": make_schema({
                "forward": {"type": "string", "minLength": 8, "maxLength": 160},
                "reverse": {"type": "string", "minLength": 8, "maxLength": 160},
                "probe": {"type": "string", "minLength": 8, "maxLength": 160},
                "temperature_c": {"type": "number", "minimum": 0, "maximum": 100, "default": 37.0},
                "conditions": {"type": "object"},
            }, required=["forward"]),
        },
        {
            "name": "simulate_pcr",
            "description": "Simulate linear or circular in-silico PCR (with exact or 3'-anchored mismatch tolerance) and predict amplicon Tm/hairpin.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "forward": {"type": "string", "minLength": 8, "maxLength": 60},
                "reverse": {"type": "string", "minLength": 8, "maxLength": 60},
                "product_min": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 1},
                "product_max": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 5000},
                "max_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 0},
                "three_prime_exact": {"type": "integer", "minimum": 0, "maximum": 20, "default": 5},
            }, required=["forward", "reverse"]),
        },
        {
            "name": "find_orfs",
            "description": "Scan 6-frame open reading frames (including circular origin-wrapping ORFs) and protein MW.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "min_aa": {"type": "integer", "minimum": 5, "maximum": 10000, "default": 30},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "start_codons": {"type": "array", "items": {"type": "string"}},
                "include_nested": {"type": "boolean", "default": False},
                "max_orfs": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 200},
            }),
        },
        {
            "name": "analyze_restriction",
            "description": "Scan REBASE restriction enzyme cut sites (unique, Type IIS, overhang filters) and run virtual digest.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "enzymes": {"type": "array", "items": {"type": "string"}},
                "supplier_set": {"type": "string", "enum": ["common", "all"], "default": "common"},
                "unique_only": {"type": "boolean", "default": False},
                "max_cuts": {"type": "integer", "minimum": 1, "maximum": 500},
                "min_recognition_length": {"type": "integer", "minimum": 4, "maximum": 12, "default": 4},
                "overhang": {"type": "string", "enum": ["any", "5'", "3'", "blunt"], "default": "any"},
                "type_iis_only": {"type": "boolean", "default": False},
                "digest_enzymes": {"type": "array", "items": {"type": "string"}},
            }),
        },
        {
            "name": "multiplex_check",
            "description": "Screen 2–64 primer pairs synchronously for cross-dimers and 3'-end interactions via Primer3-py.",
            "inputSchema": make_schema({
                "pairs": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 64,
                    "items": make_schema({
                        "name": {"type": "string"},
                        "forward": {"type": "string"},
                        "reverse": {"type": "string"},
                    }, required=["name", "forward", "reverse"]),
                },
                "temperature_c": {"type": "number", "minimum": 0, "maximum": 100, "default": 37.0},
                "conditions": {"type": "object"},
            }, required=["pairs"]),
        },
        {
            "name": "design_gibson",
            "description": "Design Gibson / HiFi homology assembly primers (with adaptive Tm overlap enabled by default) and simulate assembled construct.",
            "inputSchema": make_schema({
                "parts": {"type": "array", "minItems": 2, "maxItems": 8, "items": {"type": "object"}},
                "circular": {"type": "boolean", "default": True},
                "overlap_bp": {"type": "integer", "minimum": 14, "maximum": 50, "default": 24},
                "adaptive_overlap": {"type": "boolean", "default": True},
                "target_overlap_tm_c": {"type": "number", "minimum": 45.0, "maximum": 68.0, "default": 54.0},
                "min_overlap_bp": {"type": "integer", "minimum": 14, "maximum": 30, "default": 16},
                "max_overlap_bp": {"type": "integer", "minimum": 20, "maximum": 50, "default": 40},
                "target_anneal_tm_c": {"type": "number", "minimum": 48.0, "maximum": 74.0, "default": 60.0},
                "min_core_bp": {"type": "integer", "minimum": 12, "maximum": 30, "default": 18},
                "max_core_bp": {"type": "integer", "minimum": 15, "maximum": 45, "default": 32},
                "conditions": {"type": "object"},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }, required=["parts"]),
        },
        {
            "name": "design_golden_gate",
            "description": "Design Type IIS Golden Gate assembly primers (up to 24 parts) with Pryor 2020 256x256 empirical T4 ligation fidelity, internal site detection, and silent domestication plans.",
            "inputSchema": make_schema({
                "enzyme": {"type": "string", "enum": list(cloning.TYPE_IIS_ENZYMES), "default": "BsaI"},
                "parts": {"type": "array", "minItems": 2, "maxItems": 24, "items": {"type": "object"}},
                "circular": {"type": "boolean", "default": True},
                "mode": {"type": "string", "enum": ["seamless", "scarred"], "default": "scarred"},
                "overhangs": {"type": "array", "items": {"type": "string"}},
                "target_anneal_tm_c": {"type": "number", "minimum": 48.0, "maximum": 74.0, "default": 60.0},
                "min_core_bp": {"type": "integer", "minimum": 12, "maximum": 30, "default": 18},
                "max_core_bp": {"type": "integer", "minimum": 15, "maximum": 45, "default": 32},
                "conditions": {"type": "object"},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }, required=["parts"]),
        },
        {
            "name": "design_mutagenesis",
            "description": "Design back-to-back (Q5/KLD) and overlapping (QuikChange) site-directed mutagenesis primers and verify protein effect.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "start": {"type": "integer", "minimum": 0},
                "end": {"type": "integer", "minimum": 0},
                "replacement": {"type": "string"},
                "strategy": {"type": "string", "enum": ["both", "back_to_back", "overlapping"], "default": "both"},
                "target_tm_c": {"type": "number", "minimum": 48.0, "maximum": 75.0, "default": 60.0},
                "cds_start": {"type": "integer", "minimum": 0},
                "cds_end": {"type": "integer", "minimum": 1},
                "cds_strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "conditions": {"type": "object"},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }, required=["start", "end", "replacement"]),
        },
        {
            "name": "codon_optimize",
            "description": "Multi-objective deterministic codon optimization (CAI, sliding-window GC, 5' hairpin reduction, repeat/motif/restriction avoidance) with 100% back-translation verification.",
            "inputSchema": make_schema({
                "protein_sequence": {"type": "string"},
                "dna_cds": {"type": "string"},
                "host": {"type": "string", "enum": list(codon_opt.HOST_CODONS), "default": "ecoli"},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "avoid_enzymes": {"type": "array", "items": {"type": "string"}},
                "avoid_motifs": {"type": "array", "items": {"type": "string"}},
                "max_homopolymer": {"type": "integer", "minimum": 3, "maximum": 10, "default": 5},
                "target_gc_min": {"type": "number", "minimum": 20.0, "maximum": 80.0},
                "target_gc_max": {"type": "number", "minimum": 20.0, "maximum": 80.0},
                "gc_window_bp": {"type": "integer", "minimum": 24, "maximum": 120, "default": 50},
                "optimize_five_prime_hairpin": {"type": "boolean"},
                "five_prime_window_nt": {"type": "integer", "minimum": 24, "maximum": 60, "default": 42},
                "avoid_cryptic_motifs": {"type": "boolean", "default": True},
                "avoid_repeats": {"type": "boolean", "default": True},
                "solver": {"type": "string", "enum": ["dp_sa", "greedy"], "default": "dp_sa"},
                "sa_iterations": {"type": "integer", "minimum": 0, "maximum": 5000, "default": 600},
                "seed": {"type": "integer", "minimum": 0, "default": 42},
                "include_stop": {"type": "boolean", "default": False},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }),
        },
        {
            "name": "compose_construct",
            "description": "Freely compose an annotated DNA construct from inline or existing project sequence segments.",
            "inputSchema": make_schema({
                "name": {"type": "string", "minLength": 1},
                "topology": {"type": "string", "enum": ["linear", "circular"], "default": "linear"},
                "segments": {"type": "array", "minItems": 1, "maxItems": 64, "items": {"type": "object"}},
                "extra_features": {"type": "array", "items": {"type": "object"}},
                "description": {"type": "string", "default": ""},
                "organism": {"type": "string"},
                "save_to_project_id": {"type": "string"},
            }, required=["name", "segments"]),
        },
        {
            "name": "index_reference",
            "description": "Build a verified local BLAST+ reference database from FASTA/GenBank text, project sequences, reference library, or bundled transcript panel.",
            "inputSchema": make_schema({
                "dataset_id": {"type": "string", "pattern": r"^[a-z0-9][a-z0-9_-]{0,63}$"},
                "name": {"type": "string", "minLength": 1, "maxLength": 200},
                "format": {"type": "string", "enum": ["fasta", "genbank"], "default": "fasta"},
                "text": {"type": "string"},
                "project_id": {"type": "string"},
                "sequence_ids": {"type": "array", "items": {"type": "string"}},
                "library_key": {"type": "string"},
                "library_version": {"type": "integer", "minimum": 1},
                "use_bundled_panel": {"type": "boolean", "default": False},
            }, required=["dataset_id", "name"]),
        },
        {
            "name": "check_specificity",
            "description": "Screen a primer pair against a verified local BLAST+ reference release with mismatch tolerance and 3'-end extension risk scoring.",
            "inputSchema": make_schema({
                "reference_release_id": {"type": "string", "minLength": 1},
                "forward": {"type": "string", "minLength": 8, "maxLength": 60},
                "reverse": {"type": "string", "minLength": 8, "maxLength": 60},
                "product_min": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 1},
                "product_max": {"type": "integer", "minimum": 1, "maximum": 20000, "default": 2000},
                "max_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 0},
                "max_gaps": {"type": "integer", "minimum": 0, "maximum": 1, "default": 0},
                "project_id": {"type": "string", "description": "Optional project ID to archive the specificity run."},
            }, required=["reference_release_id", "forward", "reverse"]),
        },
        {
            "name": "analyze_qpcr",
            "description": "Analyze measured qPCR Cq observations from a local JSON file or inline experiment object (descriptive QC only; no experimental verdict).",
            "inputSchema": make_schema({
                "file_path": {"type": "string", "description": "Path to a local measured qPCR JSON file."},
                "experiment": {"type": "object", "description": "Inline QpcrExperiment JSON object."},
            }),
        },
        {
            "name": "analyze_sanger",
            "description": "Parse a local Sanger AB1 trace (from file_path or base64_ab1) with configurable secondary-peak heterozygous/mixed-clone detection, and optionally align it against a project DNA reference sequence.",
            "inputSchema": make_schema({
                "file_path": {"type": "string", "description": "Path to a local .ab1 file."},
                "base64_ab1": {"type": "string", "description": "Base64-encoded .ab1 bytes."},
                "secondary_peak_ratio": {"type": "number", "minimum": 0.05, "maximum": 0.95, "default": 0.20},
                "min_primary_height": {"type": "integer", "minimum": 10, "maximum": 50000, "default": 150},
                "include_channels": {"type": "boolean", "default": False, "description": "Include full raw trace signal arrays (large)."},
                "project_id": {"type": "string", "description": "Optional project ID for reference alignment."},
                "sequence_id": {"type": "string", "description": "Optional reference sequence ID to align against."},
                "revision": {"type": "integer", "minimum": 1},
                "start": {"type": "integer", "minimum": 0, "default": 0},
                "end": {"type": "integer", "minimum": 1},
                "orientation": {"type": "string", "enum": ["auto", "forward", "reverse"], "default": "auto"},
            }),
        },
        {
            "name": "run_measurement_workflow",
            "description": "Run the complete headless OpenMolLab measurement QC & archive workflow (.json qPCR, .ab1, .zip, mapped .xlsx, or .rdml) writing REPORT.md, result.json, and project.omlp.",
            "inputSchema": make_schema({
                "source_path": {"type": "string", "minLength": 1},
                "out_dir": {"type": "string", "minLength": 1, "description": "Path to a NEW non-existent output directory."},
                "project_name": {"type": "string"},
                "project_id": {"type": "string"},
                "mapping_path": {"type": "string"},
                "converted_path": {"type": "string"},
                "allow_ai_converted": {"type": "boolean", "default": False},
                "expect_source_sha256": {"type": "string"},
                "require_quantification": {"type": "boolean", "default": False,
                                           "description": "Require complete non-calibrator relative quantification before archiving qPCR data."},
                "new_batch": {"type": "boolean", "default": False,
                              "description": "Archive a new independent batch even if identical measurements already exist."},
            }, required=["source_path", "out_dir"]),
        },
    ]


