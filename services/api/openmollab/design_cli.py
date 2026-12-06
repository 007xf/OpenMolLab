"""Headless, unrestricted molecular biology sequence design CLI router (Layer 4).

Delegates command implementations to cohesive domain dispatchers:
- ``design_cli_common`` (shared input parsing, project resolution & directory exporters)
- ``design_cli_workspace`` (projects, sequences, annotations, references, pipelines & plans)
- ``design_cli_molecular`` (thermo, primers, cloning, codon, CRISPR, MSA, wet-lab & bench)
- ``design_cli_evidence`` (Sanger, melt, whole-plasmid & qPCR measured analysis)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import design_cli_parser
from .storage import ApiError

SCHEMA = "openmollab.design-cli/v1"
MAX_TEXT_FILE = 4 * 1024 * 1024

__all__ = ["COMMANDS", "MAX_TEXT_FILE", "SCHEMA", "add_commands", "contract", "launch"]


def _write_new(path: Path, data: bytes) -> None:
    """Backwards-compatible lazy wrapper for atomic new-file writing."""
    from .design_cli_common import write_new

    write_new(path, data)


def contract() -> dict:
    from . import engines

    return {
        "schema": SCHEMA,
        "sequence_design": "unrestricted_local_deterministic",
        "network": False,
        "engines": engines.capabilities(),
        "commands": [
            {"command": "design-contract", "purpose": "Show machine-readable free sequence design capabilities."},
            {"command": "projects", "purpose": "List projects in the shared local OpenMolLab workspace."},
            {"command": "create-project", "purpose": "Create a new project in the shared local workspace."},
            {"command": "import-sequence", "purpose": "Import raw DNA, FASTA, GenBank, EMBL, SnapGene (.dna), or GFF3 sequence(s) into a shared project."},
            {"command": "sequences", "purpose": "List active sequences in a project."},
            {"command": "export-sequence", "purpose": "Export a project sequence as FASTA, GenBank, EMBL, GFF3 or a new SnapGene .dna to stdout or file."},
            {"command": "auto-annotate", "purpose": "Match offline curated plasmid features (Ori, resistance, promoters, terminators, tags, reporters) and optionally commit as a new revision."},
            {"command": "add-feature", "purpose": "Add a sequence feature annotation as an immutable new revision."},
            {"command": "update-feature", "purpose": "Update an existing sequence feature annotation as an immutable new revision."},
            {"command": "delete-feature", "purpose": "Delete a sequence feature annotation as an immutable new revision."},
            {"command": "import-gff3", "purpose": "Overlay GFF3 feature annotations onto an existing project sequence revision."},
            {"command": "restriction-cloning", "purpose": "Traditional double-digest restriction-ligation cloning wizard with compatible enzyme screening, 5' clamps, in-frame verification, and self-ligation risk checks."},
            {"command": "protein-props", "purpose": "Compute Biopython ProtParam physicochemical properties (MW, pI, ε280 red/ox, A280, GRAVY, instability index, AA composition, virtual SDS-PAGE Rf)."},
            {"command": "design-primers", "purpose": "Design PCR, qPCR (with optional TaqMan probe / exon junction), or cloning primers on ANY linear or circular DNA/cDNA with polymerase-specific Tm & optional template hairpin avoidance."},
            {"command": "thermo", "purpose": "Compute Primer3 / full-chain long-oligo (>60 bp) MFE folding, polymerase-specific Tm, PCR kinetics, hairpin, homodimer, heterodimer, and 3'-end stability for 1–3 oligos."},
            {"command": "multiplex", "purpose": "Screen 2–64 primer pairs synchronously for cross-dimers and 3'-end interactions via Primer3-py."},
            {"command": "multiplex-optimize", "purpose": "SADDLE simulated-annealing combinatorial multiplex PCR panel optimizer (up to 100 targets + multi-pool splitting)."},
            {"command": "multiplex-tile", "purpose": "PrimalScheme-style tiled multiplex amplicon panel designer with multi-pool splitting and SADDLE optimization."},
            {"command": "pcr", "purpose": "Run linear or circular in-silico PCR with exact or 3'-anchored mismatch tolerance and amplicon Tm."},
            {"command": "orfs", "purpose": "Scan 6-frame ORFs on linear or circular DNA."},
            {"command": "restriction", "purpose": "Scan REBASE restriction enzyme sites (unique, Type IIS, overhang filters) and run virtual digest."},
            {"command": "gibson", "purpose": "Design Gibson / HiFi homology assembly primers (adaptive Tm or fixed overlap) and simulate the assembled construct."},
            {"command": "golden-gate", "purpose": "Design Type IIS Golden Gate assembly primers with Pryor 2020 256x256 empirical T4 fidelity, silent domestication plans, and construct."},
            {"command": "gg-overhangs", "purpose": "Select an optimal high-fidelity 4-nt Golden Gate sticky-end set from Pryor 2020 256x256 empirical T4 ligation matrices."},
            {"command": "mutagenesis", "purpose": "Design back-to-back and overlapping site-directed mutagenesis primers and verify protein effect."},
            {"command": "codon-optimize", "purpose": "DNA Chisel-style constraint-solving (Viterbi DP + Simulated Annealing) codon optimization with constraint report."},
            {"command": "synthesis-check", "purpose": "IDT/Twist-style gene synthesis complexity self-check (local GC, homopolymers, repeats, hairpins)."},
            {"command": "crispr", "purpose": "Design SpCas9/SaCas9/Cas12a gRNAs with Rule Set 2/3 activity scoring, Doench 2016 CFD off-target scoring, and optional ONNX model hook."},
            {"command": "pcr-mix", "purpose": "Compute Q5/Phusion HF/GC/Taq/KAPA HiFi/PrimeSTAR GXL polymerase-specific annealing Tm, kinetics, extension time, and N+1 master mix."},
            {"command": "assembly-mix", "purpose": "Compute Gibson or Golden Gate vector/insert molar ratios, pmol, ng, and µL pipetting volumes."},
            {"command": "oligo-calc", "purpose": "Compute oligo resuspension buffer volumes (nmol -> 100 µM stock) and vendor order sheets."},
            {"command": "msa", "purpose": "Run local MSA (auto-detect MAFFT/MUSCLE v5 or UPGMA progressive+iterative fallback) and optional conserved primer design."},
            {"command": "template-structure", "purpose": "Predict stable local template secondary structures / hairpins and emit Primer3 exclusion intervals."},
            {"command": "degenerate-primers", "purpose": "Design degenerate primers from MSA IUPAC consensus, inline IUPAC, or protein back-translation with strict degeneracy & 3'-end anchor constraints."},
            {"command": "primer-walking", "purpose": "Design full-coverage linear or circular Sanger sequencing walking primers with coverage map and order CSV."},
            {"command": "nested-pcr", "purpose": "Design joint outer + inner nested or semi-nested PCR primer sets with strict coordinate nesting and cross-dimer checks."},
            {"command": "snp-genotyping", "purpose": "Design SNP flanking amplification primers and allele-specific ARMS-PCR primers (with optional -2/-3 destabilizing mismatch)."},
            {"command": "homology-masked", "purpose": "Mask homologous template intervals via local BLAST+ before running Primer3 design."},
            {"command": "manual-primer", "purpose": "Real-time manual primer evaluation with polymerase Tm, hairpin/dimer, in-template false priming (<=5 mismatches), and 0–100 score."},
            {"command": "optimize-primer", "purpose": "Deterministic 2-stage local search around a primer coordinate to automatically pick the highest-scoring primer (0–100 score, false-priming verified)."},
            {"command": "match-partner", "purpose": "Lock a single existing/literature primer and design compatible partner primers with false-priming assessment."},
            {"command": "sanger-assemble", "purpose": "Mott quality-trim and assemble multiple Sanger reads (.ab1/.fastq/.fasta/raw) against a reference construct with coverage and CDS variant annotation."},
            {"command": "sanger-archive-assembly", "purpose": "Assemble multiple Sanger reads and immutably archive into project evidence_runs (kind='sanger_assembly') for frozen report embedding."},
            {"command": "sanger-crispr-edit", "purpose": "Offline CRISPR Sanger editing efficiency deconvolution (ICE/TIDE NNLS) from paired wild-type control and edited .ab1 traces."},
            {"command": "verify-plasmid", "purpose": "Whole-plasmid long-read (Nanopore/Plasmidsaurus) consensus verification with circular origin normalization, homopolymer/SV detection, and CDS impact."},
            {"command": "archive-plasmid-verification", "purpose": "Verify whole-plasmid consensus against a project sequence and immutably archive into evidence_runs (kind='whole_plasmid') for report embedding."},
            {"command": "universal-primers", "purpose": "List built-in lab universal sequencing primers or match usable unique primers and predicted read coverage against any sequence."},
            {"command": "preset-vectors", "purpose": "List bundled classic reference plasmid backbones (pUC19, pET-28a(+), pcDNA3.1(+), pU6-EF1a-CRISPR) or import one into a project."},
            {"command": "isoform-rt-pcr", "purpose": "Design isoform-specific (unique exon/splice junction) or multi-isoform size-discriminating RT-PCR primers with virtual agarose gel."},
            {"command": "cpg-islands", "purpose": "Detect CpG islands (Gardiner-Garden & Frommer 1987) and optionally simulate sense/antisense bisulfite conversion."},
            {"command": "bisulfite-primers", "purpose": "Design BSP (CpG-free) or MSP (paired M/U 3'-CpG-anchored) bisulfite PCR primers."},
            {"command": "lamp-primers", "purpose": "Design 6-region LAMP primer sets (F3, B3, FIP, BIP + optional loop primers LF/LB) with Tm gradient and dimer checks."},
            {"command": "rpa-primers", "purpose": "Design 30–35 nt RPA long primers (100–500 bp amplicon) with optional 46–52 nt internal exo probe."},
            {"command": "rna-initiation", "purpose": "Evaluate prokaryotic RBS strength (SD::16S ΔG + spacing + TIR fold) and eukaryotic Kozak consensus score."},
            {"command": "ivt-mrna-qc", "purpose": "Audit IVT mRNA DNA templates (T7 +1/+2/+3, Poly(A) segmented linker, flush Type IIS linearization, U% statistics)."},
            {"command": "sirna-design", "purpose": "Design 19/21-nt siRNA/shRNA targets (Reynolds + Ui-Tei + 5' ΔΔG asymmetry + local BLAST+ off-target + pLKO.1 cloning oligos)."},
            {"command": "gel-size", "purpose": "Calibrate electrophoresis gel marker bands via log10(bp) regression / monotone PCHIP spline and estimate sample fragment bp vs expected digest/PCR."},
            {"command": "bench-solution", "purpose": "Calculate solute mass (m = C*V*MW), C1V1 = C2V2 stock dilution, or multi-step serial dilution tables."},
            {"command": "bench-nanodrop", "purpose": "Quantify dsDNA/ssDNA/RNA/protein from NanoDrop A260/A280/A230 with purity checks and copy-number conversion."},
            {"command": "bench-culture", "purpose": "Calculate bacterial OD600 dilution volumes or plasmid transformation efficiency (CFU/ug DNA)."},
            {"command": "bench-centrifuge", "purpose": "Convert centrifuge RPM <-> RCF (g) from rotor radius (cm)."},
            {"command": "bench-buffer", "purpose": "Look up and volume-scale standard molecular biology buffer recipes (TAE, TBE, PBS, LB, Tris-HCl, EDTA, TE, SOC)."},
            {"command": "hot-backup", "purpose": "Run rotating online sqlite3.backup() workspace hot backups, list snapshots, or restore to a new directory."},
            {"command": "package-crypto", "purpose": "Encrypt or decrypt portable .omlp project packages using scrypt + AES-256-GCM authenticated encryption."},
            {"command": "melt", "purpose": "Analyze qPCR melt curves with raw negative slope, optional Savitzky-Golay smoothing/baseline correction, and theoretical amplicon Tm comparison."},
            {"command": "plate-layout", "purpose": "Generate 96/384-well reaction plate SVG/CSV, Opentrons liquid-handling transfer CSV, and printable thermocycler protocol card."},
            {"command": "lineage", "purpose": "Inspect construct cloning provenance (upstream parents, primers, reaction parameters, and derived descendants) by sequence or project."},
            {"command": "sequence-diff", "purpose": "Compare any two DNA sequences or two revisions of one sequence, reporting nucleotide differences and CDS amino-acid consequences."},
            {"command": "search", "purpose": "Search across all projects, sequences/features, saved primer pairs, frozen reports, and measured evidence archives."},
            {"command": "compose", "purpose": "Freely compose an annotated DNA construct from raw or project sequence parts."},
            {"command": "index-reference", "purpose": "Build a verified local BLAST+ database from custom FASTA/GenBank, project sequences, or the bundled transcript panel."},
            {"command": "specificity", "purpose": "Screen any primer pair against any local BLAST+ reference release with mismatch tolerance and 3'-end extension risk scoring."},
            {"command": "pipeline", "purpose": "Run end-to-end automated molecular biology pipelines (gene-to-plasmid, mutagenesis-to-verify, qpcr-assay-to-qc) with RUO HTML/JSON/CSV report export and optional Experiment Plan saving."},
            {"command": "plan", "purpose": "Compose, persist, inspect, delete, or export complete end-to-end Experiment Plans (design + wet-lab mixes + buffers + plates) synced live with OpenMolLab.app (html/markdown/json/csv/zip)."},
            {"command": "primer-pairs", "purpose": "List saved primer pairs in a project, save a custom primer pair, or export vendor-ready order CSV."},
            {"command": "sanger-trace", "purpose": "Inspect a single Sanger .ab1 trace with heterozygous double-peak detection and optional reference alignment."},
            {"command": "qpcr-analyze", "purpose": "Analyze measured qPCR Cq JSON (QC flags, multi-reference geometric mean ΔΔCt, biological-group statistics)."},
            {"command": "environment", "purpose": "Inspect local offline Python/Primer3/BLAST+/MSA environment or persist/clear the workspace BLAST+ bin directory."},
        ],
        "human_ai_sync": "Pass --save-project <ID> or --project-name <NAME> (or manage projects directly with create-project / import-sequence) so the native Mac app displays every sequence, primer pair, and run immediately.",
    }


def add_commands(sub) -> None:
    """Register all OpenMolLab CLI subcommands on an argparse subparsers object."""
    design_cli_parser.add_commands(sub)


COMMANDS = {
    "design-contract", "projects", "create-project", "import-sequence", "sequences", "export-sequence",
    "auto-annotate", "add-feature", "update-feature", "delete-feature", "import-gff3",
    "restriction-cloning", "protein-props",
    "design-primers", "thermo", "multiplex", "multiplex-optimize", "multiplex-tile", "pcr", "orfs", "restriction",
    "gibson", "golden-gate", "gg-overhangs", "mutagenesis", "codon-optimize", "synthesis-check",
    "crispr", "pcr-mix", "assembly-mix", "oligo-calc", "msa",
    "template-structure", "degenerate-primers", "primer-walking", "nested-pcr", "snp-genotyping",
    "homology-masked", "manual-primer", "optimize-primer", "match-partner",
    "sanger-assemble", "sanger-archive-assembly", "sanger-crispr-edit", "melt", "plate-layout", "lineage",
    "sequence-diff", "search", "preview-proposal", "apply-proposal",
    "verify-plasmid", "archive-plasmid-verification", "universal-primers", "preset-vectors", "isoform-rt-pcr",
    "cpg-islands", "bisulfite-primers", "lamp-primers", "rpa-primers",
    "rna-initiation", "ivt-mrna-qc", "sirna-design",
    "gel-size", "bench-solution", "bench-nanodrop", "bench-culture", "bench-centrifuge", "bench-buffer",
    "hot-backup", "package-crypto",
    "compose", "index-reference", "specificity", "pipeline",
    "plan", "primer-pairs", "sanger-trace", "qpcr-analyze", "environment",
}



def launch(root: Path, args: Any) -> dict[str, Any]:
    cmd = args.command
    if cmd == "design-contract":
        return contract()
    from .design_cli_workspace import dispatch_workspace

    result = dispatch_workspace(cmd, root, args, file_writer=_write_new)
    if result is not None:
        return result
    from .design_cli_molecular import dispatch_molecular

    result = dispatch_molecular(cmd, root, args)
    if result is not None:
        return result
    from .design_cli_evidence import dispatch_evidence

    result = dispatch_evidence(cmd, root, args)
    if result is not None:
        return result
    raise ApiError(400, "UNKNOWN_COMMAND", f"Unknown design command: {cmd}")
