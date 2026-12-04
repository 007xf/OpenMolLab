"""Headless, unrestricted molecular biology sequence design CLI for both humans and AI agents."""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
from contextlib import contextmanager, nullcontext, suppress
from pathlib import Path
from typing import Literal

from . import annotations as annotations_mod
from . import (
    cloning,
    codon_opt,
    constructs,
    design_cli_parser,
    engines,
    formats,
    orfs_restriction,
    primer_library,
    references,
    thermo,
)
from .local_cli import read_bounded
from .sequence_io import render_export
from .sequence_models import Feature, ImportInput, Part, Source
from .sequences import (
    add_revision,
    check_version,
    commit_import,
    ensure_active_project,
    ensure_project,
    get_revision,
    invalid,
    parse_records,
    validate_features,
)
from .storage import ApiError, Store, now, sha256, spreadsheet_cell, uid
from .worker import run_engine

SCHEMA = "openmollab.design-cli/v1"
MAX_TEXT_FILE = 4 * 1024 * 1024


def contract() -> dict:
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


def _write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except BaseException:
        with suppress(OSError):
            path.unlink()
        raise


def _parse_span(text: str) -> engines.Segment:
    m = re.fullmatch(r"\s*(\d+)\s*[:,-]\s*(\d+)\s*", text)
    if not m:
        raise ValueError(f"Invalid interval '{text}'; use START:END (0-based half-open)")
    return engines.Segment(start=int(m.group(1)), end=int(m.group(2)))


def _read_import_from_args(args) -> tuple[ImportInput, bytes]:
    src = Source(organism=args.organism) if getattr(args, "organism", None) else Source()
    if getattr(args, "sequence", None) is not None:
        text = args.sequence
        return ImportInput(format="raw", text=text, name=args.name, topology=args.topology, source=src), text.encode("utf-8")
    if getattr(args, "fasta", None) is not None:
        raw = read_bounded(args.fasta, MAX_TEXT_FILE)
        return ImportInput(format="fasta", text=raw.decode("utf-8-sig"), name=args.name, topology=args.topology, source=src), raw
    if getattr(args, "genbank", None) is not None:
        raw = read_bounded(args.genbank, MAX_TEXT_FILE)
        return ImportInput(format="genbank", text=raw.decode("utf-8-sig"), name=args.name, topology=args.topology, source=src), raw
    if getattr(args, "embl", None) is not None:
        raw = read_bounded(args.embl, MAX_TEXT_FILE)
        return ImportInput(format="embl", text=raw.decode("utf-8-sig"), name=args.name, topology=args.topology, source=src), raw
    if getattr(args, "snapgene", None) is not None:
        raw = read_bounded(args.snapgene, MAX_TEXT_FILE)
        b64 = base64.b64encode(raw).decode("ascii")
        return ImportInput(format="snapgene", base64_data=b64, name=args.name, topology=args.topology, source=src), raw
    if getattr(args, "gff3", None) is not None:
        raw = read_bounded(args.gff3, MAX_TEXT_FILE)
        return ImportInput(format="gff3", text=raw.decode("utf-8-sig"), name=args.name, topology=args.topology, source=src), raw
    raise ValueError("Provide a sequence source (--sequence, --fasta, --genbank, --embl, --snapgene, or --gff3).")


def _load_template(root: Path, args) -> dict:
    if getattr(args, "sequence_id", None):
        if not args.project:
            raise ValueError("--sequence-id requires --project")
        store = Store(root)
        with store.tx() as db:
            rec = get_revision(db, args.sequence_id, args.revision, args.project)
        if args.topology:
            rec = {**rec, "topology": args.topology}
        return rec
    body, _ = _read_import_from_args(args)
    records = parse_records(body)
    if len(records) != 1:
        raise ValueError(f"Expected 1 sequence record, found {len(records)}")
    return records[0]


def _resolve_target_project(
    root: Path, save_project: str | None, project_name: str | None, *, store: Store | None = None,
) -> tuple[Store | None, str | None]:
    if not save_project and not project_name:
        return None, None
    if store is None:
        store = Store(root)
        store.initialize()
    if save_project:
        with store.tx() as db:
            ensure_project(db, save_project)
        return store, save_project
    assert project_name is not None
    pid = uid()
    with store.tx(write=True) as db:
        db.execute(
            "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
            (pid, project_name.strip(), "Created via OpenMolLab free sequence design CLI", now()),
        )
    return store, pid


def _delete_orphan_project(store: Store | None, project_id: str | None) -> None:
    """Remove a newly-created empty project when a CLI command fails after project creation (F04/F08)."""
    if store is None or not project_id:
        return
    with store.tx(write=True) as db:
        # Only remove if truly empty (zero persisted sequences, plans, evidence, or primer pairs)
        counts = sum(
            int(db.execute(f"SELECT count(*) FROM {tbl} WHERE project_id=?", (project_id,)).fetchone()[0])
            for tbl in ("sequences", "experiment_plans", "evidence_runs", "saved_pairs")
        )
        if counts == 0:
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))


def _preflight_new_out_dir(out_dir: Path | None) -> None:
    if out_dir is not None and out_dir.exists():
        raise ApiError(409, "OUTPUT_EXISTS", f"Output directory already exists: {out_dir}")


def _preflight_new_out_file(out_file: Path | None, *, overwrite: bool = False) -> None:
    if out_file is not None and not overwrite and out_file.exists():
        raise ApiError(409, "OUTPUT_EXISTS", f"Output file already exists: {out_file}")


@contextmanager
def _pipeline_output_dir(out_dir: Path | None):
    written: list[Path] = []
    if out_dir is None:
        yield written
        return
    try:
        out_dir.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise ApiError(409, "OUTPUT_EXISTS", f"Output directory already exists: {out_dir}") from exc
    try:
        yield written
    except BaseException:
        for path in written:
            with suppress(OSError):
                path.unlink()
        with suppress(OSError):
            out_dir.rmdir()
        raise


def _export_pipeline_result(result: dict, workflow: str, out_dir: Path, written: list[Path]) -> None:
    clean_json = {key: value for key, value in result.items() if key != "report_html"}
    files = {
        "pipeline-report.json": (json.dumps(clean_json, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode(),
        "pipeline-report.html": result["report_html"].encode(),
    }
    if result.get("primers_csv"):
        files["primers.csv"] = result["primers_csv"].encode()
    construct = (
        (result.get("cloning_assembly") or {}).get("construct_sequence")
        or ((result.get("design") or {}).get("mutagenesis") or {}).get("mutant_sequence")
    )
    if construct:
        title = (result.get("overview") or {}).get("construct_name") or workflow
        files["construct.fasta"] = f">{title}\n{construct}\n".encode()
    for name, payload in files.items():
        path = out_dir / name
        _write_new(path, payload)
        written.append(path)
    result["exported"] = {"out_dir": str(out_dir), "files": list(files)}


def _parse_parts_arg(items: list[str] | None, spec_path: Path | None, project_id: str | None = None, *, protein: bool = False) -> list[dict]:
    if spec_path is not None:
        doc = json.loads(read_bounded(spec_path, MAX_TEXT_FILE))
        parts = doc.get("parts") if isinstance(doc, dict) else doc
        if not isinstance(parts, list) or not parts:
            raise ValueError("Spec JSON must contain a non-empty 'parts' array")
        return parts
    if not items:
        raise ValueError("Provide --spec FILE.json or at least two --part NAME=DNA_OR_FILE_OR_@SEQID options")
    parts = []
    for raw in items:
        name, sep, value = raw.partition("=")
        if not sep or not name.strip() or not value.strip():
            raise ValueError(f"Invalid --part '{raw}'; use NAME=DNA, NAME=FILE[START:END], or NAME=@SEQ_ID[START:END]")
        value = value.strip()
        slice_start: int | None = None
        slice_end: int | None = None
        m_slice = re.search(r"\[(\d+):(\d+)\]$", value)
        if m_slice:
            slice_start, slice_end = int(m_slice.group(1)), int(m_slice.group(2))
            value = value[:m_slice.start()]
        slice_kwargs = {"start": slice_start, "end": slice_end} if slice_start is not None else {}
        if value.startswith("@"):
            ref = value[1:]
            if ":" in ref:
                ref_pid, ref_sid = ref.split(":", 1)
            else:
                if not project_id:
                    raise ValueError(f"--part '{raw}' uses @SEQUENCE_ID; pass --project <PROJECT_ID> or @PROJECT_ID:SEQUENCE_ID")
                ref_pid, ref_sid = project_id, ref
            parts.append({"name": name.strip(), "project_id": ref_pid, "sequence_id": ref_sid, **slice_kwargs})
            continue
        is_file = False
        if len(value) < 1024 and not re.fullmatch(r"[ACGTRYSWKMBDHVNacgtryswkmbdhvn\s]+", value):
            try:
                is_file = Path(value).is_file()
            except OSError:
                is_file = False
        if is_file:
            text = read_bounded(Path(value), MAX_TEXT_FILE).decode("utf-8-sig")
            if protein:
                from Bio import SeqIO

                sequence = str(SeqIO.read(io.StringIO(text), "fasta").seq) if text.lstrip().startswith(">") else text.strip()
                parts.append({"name": name.strip(), "sequence": sequence, **slice_kwargs})
                continue
            fmt: Literal["raw", "fasta", "genbank"] = (
                "genbank" if text.lstrip().startswith("LOCUS ") else "fasta" if text.lstrip().startswith(">") else "raw"
            )
            rec = parse_records(ImportInput(format=fmt, text=text))[0]
            part_obj: dict = {"name": name.strip(), "sequence": rec["sequence"], "topology": rec.get("topology", "linear"), **slice_kwargs}
            cds_feats = [f for f in rec.get("features", []) if f.get("type") == "CDS"]
            if len(cds_feats) == 1 and not slice_kwargs:
                segs = cds_feats[0].get("segments") or []
                if len(segs) == 1 and not segs[0].get("ref"):
                    part_obj["cds_start"] = segs[0]["start"]
                    part_obj["cds_end"] = segs[0]["end"]
                    part_obj["cds_strand"] = -1 if segs[0].get("strand") == -1 else 1
            parts.append(part_obj)
        else:
            parts.append({"name": name.strip(), "sequence": value, **slice_kwargs})
    return parts


def _parse_fastq(text: str) -> tuple[str, list[int]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 4 or not lines[0].startswith("@") or not lines[2].startswith("+"):
        raise ValueError("Invalid FASTQ file (expected 4-line record)")
    seq = lines[1].upper()
    qual_str = lines[3]
    if len(seq) != len(qual_str):
        raise ValueError("FASTQ sequence and quality string lengths disagree")
    phred = [max(0, min(93, ord(ch) - 33)) for ch in qual_str]
    return seq, phred


def _parse_sanger_read_arg(raw: str) -> dict:
    from . import sanger

    name, sep, value = raw.partition("=")
    if not sep or not name.strip() or not value.strip():
        raise ValueError(f"Invalid --read '{raw}'; use NAME=FILE_PATH_OR_DNA")
    val = value.strip()
    is_file = False
    if len(val) < 1024 and not re.fullmatch(r"[ACGTRYSWKMBDHVNacgtryswkmbdhvn\s]+", val):
        try:
            is_file = Path(val).is_file()
        except OSError:
            is_file = False
    if is_file:
        p = Path(val)
        data = read_bounded(p, sanger.MAX_FILE)
        if data[:4] == b"ABIF" or p.suffix.lower() in {".ab1", ".abi"}:
            return {"name": name.strip(), "base64_ab1": base64.b64encode(data).decode("ascii")}
        text = data.decode("utf-8-sig")
        if text.lstrip().startswith("@") or p.suffix.lower() in {".fastq", ".fq"}:
            seq, phred = _parse_fastq(text)
            return {"name": name.strip(), "read": seq, "phred": phred}
        fmt: Literal["raw", "fasta", "genbank"] = (
            "genbank" if text.lstrip().startswith("LOCUS ") else "fasta" if text.lstrip().startswith(">") else "raw"
        )
        rec = parse_records(ImportInput(format=fmt, text=text))[0]
        return {"name": name.strip(), "read": rec["sequence"]}
    return {"name": name.strip(), "read": val}


def _export_primer_dir(out_dir: Path, result: dict) -> dict:
    out_dir.mkdir(mode=0o700)
    _write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    cands = result.get("candidates", [])
    csv_buf = io.StringIO(newline="")
    writer = csv.writer(csv_buf, quoting=csv.QUOTE_ALL)
    writer.writerow(("rank", "direction", "sequence_5to3", "length_bp", "tm_c", "gc_percent", "product_length_bp"))
    fasta_lines = []
    md_lines = [
        f"# OpenMolLab Primer Design Report — {result.get('template_name', result.get('reference_accession', 'template'))}\n",
        f"- Template SHA-256: `{result.get('template_sha256', '')}`",
        f"- Topology: `{result.get('template_topology', 'linear')}` · Scope: `{result.get('template_scope', 'custom_sequence')}`",
        f"- Engine: Primer3 `{result.get('engine', {}).get('version', '')}`",
        f"- Candidates returned: **{len(cands)}**\n",
        "| Rank | Product (bp) | Amplicon Tm (°C) | Forward (5'→3') | F Tm (°C) | Reverse (5'→3') | R Tm (°C) | ΔTm (°C) | Penalty |",
        "| ---: | ---: | ---: | --- | ---: | --- | ---: | ---: | ---: |",
    ]
    for c in cands:
        f = c["forward"]
        r = c["reverse"]
        f_seq = f.get("order_sequence") or f["sequence"]
        r_seq = r.get("order_sequence") or r["sequence"]
        amp_tm = c.get("amplicon_tm_c")
        amp_tm_s = f"{amp_tm:.2f}" if isinstance(amp_tm, (int, float)) else "-"
        writer.writerow((c["rank"], "forward", f_seq, len(f_seq), f["tm_c"], f["gc_percent"], c["product_length"]))
        writer.writerow((c["rank"], "reverse", r_seq, len(r_seq), r["tm_c"], r["gc_percent"], c["product_length"]))
        fasta_lines.append(f">pair{c['rank']}_F\n{f_seq}\n>pair{c['rank']}_R\n{r_seq}\n")
        if "probe" in c:
            p = c["probe"]
            writer.writerow((c["rank"], "probe", p["sequence"], len(p["sequence"]), p["tm_c"], p["gc_percent"], c["product_length"]))
            fasta_lines.append(f">pair{c['rank']}_P\n{p['sequence']}\n")
        md_lines.append(
            f"| {c['rank']} | {c['product_length']} | {amp_tm_s} | `{f_seq}` | {f['tm_c']:.2f} | `{r_seq}` | {r['tm_c']:.2f} | {c['delta_tm_c']:.2f} | {c['penalty']:.3f} |"
        )
    if result.get("evidence", {}).get("warnings"):
        md_lines.append("\n## Warnings\n")
        for w in result["evidence"]["warnings"]:
            md_lines.append(f"- `{w}`")
    _write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
    _write_new(out_dir / "primers.fasta", "".join(fasta_lines).encode())
    _write_new(out_dir / "REPORT.md", ("\n".join(md_lines) + "\n").encode())
    return {"out_dir": str(out_dir), "files": ["REPORT.md", "result.json", "primers.csv", "primers.fasta"]}


def _export_construct_dir(out_dir: Path, title: str, result: dict, seq_key: str) -> dict:
    out_dir.mkdir(mode=0o700)
    _write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    seq = result.get(seq_key, "")
    files = ["result.json"]
    if seq:
        _write_new(out_dir / "construct.fasta", f">{title}\n{seq}\n".encode())
        files.append("construct.fasta")
    parts = result.get("parts")
    if isinstance(parts, list) and parts and "forward" in parts[0]:
        csv_buf = io.StringIO(newline="")
        writer = csv.writer(csv_buf, quoting=csv.QUOTE_ALL)
        writer.writerow(("primer_name", "part", "direction", "sequence_5to3", "length_bp", "annealing_tm_c", "full_tm_c"))
        md = [
            f"# OpenMolLab Assembly Report — {title}\n",
            f"- Method: `{result.get('method', '')}`",
            f"- Construct length: **{result.get('construct_length_bp', len(seq))} bp** (`{'circular' if result.get('circular') else 'linear'}`)",
            f"- SHA-256: `{result.get('construct_sha256', '')}`",
            f"- Validation: `{result.get('validation', 'untested')}`\n",
            "| Part | Direction | Primer (5'→3') | Len | Core Tm (°C) | Full Tm (°C) |",
            "| --- | --- | --- | ---: | ---: | ---: |",
        ]
        for p in parts:
            for d_key, d_lbl in (("forward", "F"), ("reverse", "R")):
                pr = p[d_key]
                pname = f"{p['name']}_{d_lbl}"
                writer.writerow((spreadsheet_cell(pname), spreadsheet_cell(p["name"]), d_key, pr["sequence"], len(pr["sequence"]), pr["annealing_tm_c"], pr["tm_c"]))
                md.append(f"| {p['name']} | {d_lbl} | `{pr['sequence']}` | {len(pr['sequence'])} | {pr['annealing_tm_c']:.2f} | {pr['tm_c']:.2f} |")
        if isinstance(result.get("ligation_fidelity"), dict):
            lf = result["ligation_fidelity"]
            md.append(f"\n- T4 Ligase Estimated Fidelity: **{lf['estimated_assembly_fidelity']*100:.1f}%** (`{lf['fidelity_tier']}`) · Conflicts: **{lf['conflict_count']}**")
        if result.get("domestication_plans"):
            md.extend([
                "\n## Silent Domestication Plans\n",
                "| Part | Enzyme | Site | Codon Edit | AA | Protein Unchanged | Split Overhang |",
                "| --- | --- | --- | --- | :---: | :---: | --- |",
            ])
            for dp in result["domestication_plans"]:
                si = dp["site_interval"]
                md.append(
                    f"| {dp['part_name']} | {dp['enzyme']} | [{si['start']}, {si['end']}) | `{dp['original_codon']}` → `{dp['suggested_codon']}` (codon {dp['codon_index_1based']}) | {dp['amino_acid']} | {dp['protein_preserved']} | `{dp.get('one_pot_split_overhang', '-')}` |"
                )
        _write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
        _write_new(out_dir / "REPORT.md", ("\n".join(md) + "\n").encode())
        files.extend(["primers.csv", "REPORT.md"])
    elif isinstance(result.get("designs"), dict) and result["designs"]:
        csv_buf = io.StringIO(newline="")
        writer = csv.writer(csv_buf, quoting=csv.QUOTE_ALL)
        writer.writerow(("strategy", "direction", "sequence_5to3", "length_bp", "tm_c", "gc_percent"))
        pe = result.get("protein_effect")
        pe_str = f"`{pe['consequence']}` ({', '.join(pe.get('changes', [])) or 'no aa change'})" if isinstance(pe, dict) else "N/A"
        md = [
            f"# OpenMolLab Site-Directed Mutagenesis Report — {title}\n",
            f"- Edit: `{result.get('edit_kind')}` at `{result.get('original_interval')}` (`{result.get('original_bases')}` → `{result.get('replacement_bases')}`)",
            f"- Mutant length: **{result.get('mutant_length_bp', len(seq))} bp** · Protein effect: {pe_str} · Validation: `{result.get('validation', 'untested')}`\n",
            "| Strategy | Direction | Primer (5'→3') | Len | Tm (°C) | GC% |",
            "| --- | --- | --- | ---: | ---: | ---: |",
        ]
        for strat, pair in result["designs"].items():
            for d_key, d_lbl in (("forward", "F"), ("reverse", "R")):
                pr = pair[d_key]
                writer.writerow((strat, d_key, pr["sequence"], len(pr["sequence"]), pr["tm_c"], pr["gc_percent"]))
                md.append(f"| {strat} | {d_lbl} | `{pr['sequence']}` | {len(pr['sequence'])} | {pr['tm_c']:.2f} | {pr['gc_percent']:.1f}% |")
        _write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
        _write_new(out_dir / "REPORT.md", ("\n".join(md) + "\n").encode())
        files.extend(["primers.csv", "REPORT.md"])
    return {"out_dir": str(out_dir), "files": files}


def _export_protocol_dir(out_dir: Path, title: str, result: dict, md_lines: list[str], extra_files: dict[str, bytes] | None = None) -> dict:
    out_dir.mkdir(mode=0o700)
    _write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    _write_new(out_dir / "REPORT.md", ("\n".join(md_lines) + "\n").encode())
    files = ["REPORT.md", "result.json"]
    for fname, payload in (extra_files or {}).items():
        _write_new(out_dir / fname, payload)
        files.append(fname)
    return {"out_dir": str(out_dir), "title": title, "files": files}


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


def launch(root: Path, args) -> dict:
    cmd = args.command
    if cmd == "design-contract":
        return contract()

    if cmd == "projects":
        store = Store(root)
        store.initialize()
        with store.tx() as db:
            rows = db.execute(
                "SELECT id,name,description,revision,archived,created_at FROM projects "
                f"{'' if args.include_archived else 'WHERE archived=0 '}ORDER BY created_at DESC LIMIT 250"
            ).fetchall()
        return {"items": [dict(r) for r in rows], "count": len(rows)}

    if cmd == "create-project":
        store = Store(root)
        store.initialize()
        pid = uid()
        stamp = now()
        name = args.name.strip()
        if not name:
            raise ValueError("Project name cannot be empty")
        with store.tx(write=True) as db:
            db.execute(
                "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
                (pid, name, args.description, stamp),
            )
        return {"id": pid, "name": name, "description": args.description, "revision": 1, "created_at": stamp}

    if cmd == "import-sequence":
        store = Store(root)
        store.initialize()
        imp_body, raw = _read_import_from_args(args)
        res = commit_import(store, args.project, imp_body, raw)
        return {"project_id": args.project, "imported": len(res["records"]), **res}

    if cmd == "auto-annotate":
        if args.apply:
            if not args.sequence_id:
                raise ValueError("--apply requires --sequence-id and --expected-revision")
            store = Store(root)
            store.initialize()
            aa_body = annotations_mod.AutoAnnotateInput(
                expected_revision=args.expected_revision,
                apply=True,
                min_identity=args.min_identity,
                min_coverage=args.min_coverage,
                categories=args.categories,
                merge_mode=args.merge_mode,
            )
            return annotations_mod.auto_annotate_project_sequence(store, args.sequence_id, aa_body)
        rec = _load_template(root, args)
        return {
            "name": rec.get("name", "sequence"),
            **annotations_mod.auto_annotate_sequence(
                rec["sequence"],
                topology=rec.get("topology", "linear"),
                min_identity=args.min_identity,
                min_coverage=args.min_coverage,
                categories=args.categories,
            ),
        }

    if cmd in {"add-feature", "update-feature"}:
        store = Store(root)
        store.initialize()
        quals: dict[str, list[str]] = {"label": [args.label]}
        if args.note:
            quals["note"] = [args.note]
        feat = Feature(type=args.type, segments=[Part(start=args.start, end=args.end, strand=args.strand)], qualifiers=quals)
        if cmd == "add-feature":
            return annotations_mod.add_feature_to_sequence(
                store, args.sequence_id, annotations_mod.FeatureAddInput(expected_revision=args.expected_revision, feature=feat)
            )
        return annotations_mod.update_feature_on_sequence(
            store, args.sequence_id, args.feature_index, annotations_mod.FeatureUpdateInput(expected_revision=args.expected_revision, feature=feat)
        )

    if cmd == "delete-feature":
        store = Store(root)
        store.initialize()
        return annotations_mod.delete_feature_from_sequence(store, args.sequence_id, args.feature_index, args.expected_revision)

    if cmd == "import-gff3":
        store = Store(root)
        store.initialize()
        text = read_bounded(args.gff3, MAX_TEXT_FILE).decode("utf-8-sig")
        with store.tx(write=True) as db:
            rec = get_revision(db, args.sequence_id)
            ensure_active_project(db, rec["project_id"])
            check_version(args.expected_revision, rec["revision"])
            if rec["source"].get("molecule_type") == "mRNA":
                raise invalid("Imported mRNA annotations are read-only.")
            parsed = formats.parse_gff3(
                text,
                seq_length=rec["length"],
                target_seqid=args.seqid,
                require_fasta=False,
                topology=rec.get("topology"),
            )
            imported = parsed["features"]
            if not imported:
                raise invalid("GFF3 input contained no feature records to import.")
            merged = imported if args.mode == "replace" else [*rec["features"], *imported]
            validate_features(merged, rec["length"])
            rec["features"] = merged
            add_revision(db, args.sequence_id, rec["revision"] + 1, rec)
            return get_revision(db, args.sequence_id)

    if cmd == "restriction-cloning":
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            if target_pid is not None:
                spec["save_to_project_id"] = target_pid
            rc_body = cloning.RestrictionCloningInput.model_validate(spec)
            read_store = target_store or (Store(root) if (root / "workspace.sqlite3").exists() else None)
        else:
            if not args.vector or not args.insert:
                raise ValueError("Provide --spec FILE.json or both --vector and --insert.")
            parts = _parse_parts_arg([args.vector, args.insert], None, project_id=args.project or args.save_project)
            req: dict = {
                "vector": parts[0],
                "insert": parts[1],
                "circular": not args.linear,
                "insert_cds_offset": args.insert_cds_offset,
                "auto_fix_frame": args.auto_fix_frame,
                "target_anneal_tm_c": args.tm,
                "save_to_project_id": target_pid,
                **({"enzyme_5p": args.enzyme_5p} if args.enzyme_5p else {}),
                **({"enzyme_3p": args.enzyme_3p} if args.enzyme_3p else {}),
                **({"construct_name": args.construct_name} if args.construct_name else {}),
            }
            if args.mcs:
                span = _parse_span(args.mcs)
                req["mcs_start"] = span.start
                req["mcs_end"] = span.end
            if args.vector_cds:
                span = _parse_span(args.vector_cds)
                req["vector_cds_start"] = span.start
                req["vector_cds_end"] = span.end
            rc_body = cloning.RestrictionCloningInput.model_validate(req)
            read_store = target_store or (Store(root) if any("project_id" in pt for pt in parts) else None)
        result = cloning.design_restriction_cloning(rc_body, store=read_store)
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, args.construct_name or "restriction_construct", result, "construct_sequence")
        return result

    if cmd == "protein-props":
        if args.protein is not None:
            prot_body = orfs_restriction.ProteinPropertiesInput(protein_sequence=args.protein, ph=args.ph, name=args.name)
            return orfs_restriction.analyze_protein_from_input(prot_body)
        rec = _load_template(root, args)
        prot_body = orfs_restriction.ProteinPropertiesInput(
            sequence=rec["sequence"],
            start=args.start,
            end=args.end,
            strand=args.strand,
            genetic_code=args.genetic_code,
            ph=args.ph,
            name=args.name or rec.get("name"),
        )
        return orfs_restriction.analyze_protein_from_input(prot_body)

    if cmd == "sequences":
        store = Store(root)
        store.initialize()
        with store.tx() as db:
            ensure_project(db, args.project)
            rows = db.execute(
                """SELECT s.id, s.current_revision AS revision, r.name, r.topology, r.length, r.sha256, r.created_at, r.archived
                   FROM sequences s JOIN sequence_revisions r
                     ON r.sequence_id=s.id AND r.revision=s.current_revision
                   WHERE s.project_id=? """ + ("" if args.include_archived else "AND r.archived=0 ") + "ORDER BY r.created_at DESC",
                (args.project,),
            ).fetchall()
        return {"project_id": args.project, "items": [dict(r) for r in rows], "count": len(rows)}

    if cmd == "export-sequence":
        store = Store(root)
        with store.tx() as db:
            rec = get_revision(db, args.sequence_id, args.revision, args.project)
        export_bytes, ext = render_export(store, rec, args.format)
        if args.out is not None:
            _write_new(args.out, export_bytes)
            return {"sequence_id": rec["id"], "revision": rec["revision"], "format": args.format,
                    "extension": ext, "sha256": sha256(export_bytes), "out_file": str(args.out)}
        content = ({"base64_data": base64.b64encode(export_bytes).decode("ascii")}
                   if args.format == "snapgene" else {"text": export_bytes.decode("utf-8")})
        return {"sequence_id": rec["id"], "revision": rec["revision"], "format": args.format,
                "extension": ext, "sha256": sha256(export_bytes), **content}

    if cmd == "thermo":
        thermo_params = thermo.ThermoParams(
            forward=args.forward,
            reverse=args.reverse,
            probe=args.probe,
            temperature_c=args.temp,
            conditions=thermo.Conditions(
                monovalent_mm=args.mv, divalent_mm=args.dv, dntp_mm=args.dntp, oligo_nm=args.oligo,
                polymerase=getattr(args, "polymerase", "standard"),
                dmso_percent=getattr(args, "dmso", 0.0),
                betaine_m=getattr(args, "betaine", 0.0),
            ),
        )
        return engines.analyze_oligos(thermo_params)

    if cmd == "multiplex":
        from . import multiplex

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            mp_body = multiplex.DirectPanelRequest.model_validate(spec)
        else:
            if not args.pair or len(args.pair) < 2:
                raise ValueError("Provide --spec FILE.json or at least two --pair NAME=FORWARD:REVERSE options")
            pairs = []
            for raw in args.pair:
                name, sep, rest = raw.partition("=")
                fwd, sep2, rev = rest.partition(":")
                if not sep or not sep2 or not name.strip() or not fwd.strip() or not rev.strip():
                    raise ValueError(f"Invalid --pair '{raw}'; use NAME=FORWARD:REVERSE")
                pairs.append({"name": name.strip(), "forward": fwd.strip(), "reverse": rev.strip()})
            mp_body = multiplex.DirectPanelRequest.model_validate({
                "pairs": pairs,
                "temperature_c": args.temp,
                "conditions": {"monovalent_mm": args.mv, "divalent_mm": args.dv, "dntp_mm": args.dntp, "oligo_nm": args.oligo},
            })
        return multiplex.check_direct_panel(mp_body)

    if cmd == "multiplex-optimize":
        from . import multiplex

        spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        if args.pool_count is not None:
            spec["pool_count"] = args.pool_count
        if args.sa_iterations is not None:
            spec["sa_iterations"] = args.sa_iterations
        if args.seed is not None:
            spec["seed"] = args.seed
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        return multiplex.optimize_multiplex_panel(multiplex.SaddleOptimizeRequest.model_validate(spec), store=opt_store)

    if cmd == "multiplex-tile":
        from . import multiplex

        rec = _load_template(root, args)
        tile_body = multiplex.TiledPanelRequest.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "amplicon_size_bp": args.amplicon_size,
            "min_overlap_bp": args.min_overlap,
            "pool_count": args.pool_count,
            "target_tm_c": args.tm,
            "sa_iterations": args.sa_iterations,
            "seed": args.seed,
        })
        result = multiplex.design_tiled_multiplex_panel(tile_body)
        if args.out_dir:
            md = [
                f"# Tiled Multiplex PCR Panel — {rec.get('name', 'template')}\n",
                f"- Tiles designed: **{result['designed_tile_count']} / {result['tile_count']}** · Pools: **{result['pool_count']}** · Coverage: **{result['coverage_fraction']*100:.1f}%**",
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir, "tiled_multiplex", result, md,
                extra_files={"primers.csv": result["order_csv"].encode("utf-8")},
            )
        return result

    if cmd == "design-primers":
        rec = _load_template(root, args)
        p_dict: dict = {
            "profile": args.profile, "candidate_count": args.count,
            "pick_internal_oligo": args.probe, "require_exon_junction": args.exon_junction,
            "gc_clamp": args.gc_clamp,
            "avoid_template_hairpins": getattr(args, "avoid_template_hairpins", False),
            "conditions": {
                "polymerase": getattr(args, "polymerase", "standard"),
                "dmso_percent": getattr(args, "dmso", 0.0),
                "betaine_m": getattr(args, "betaine", 0.0),
            },
        }
        if args.product_min is not None or args.product_max is not None:
            base = {"min": 70, "max": 150} if args.profile == "short-qpcr-v1" else (
                {"min": 200, "max": 10000} if args.profile == "cloning-pcr-v1" else {"min": 100, "max": 300}
            )
            if args.product_min is not None:
                base["min"] = args.product_min
            if args.product_max is not None:
                base["max"] = args.product_max
            p_dict["product_size_bp"] = base
        if any(v is not None for v in (args.tm_min, args.tm_opt, args.tm_max)):
            tm = {"min": 57.0, "opt": 60.0, "max": 63.0}
            if args.tm_min is not None:
                tm["min"] = args.tm_min
            if args.tm_opt is not None:
                tm["opt"] = args.tm_opt
            if args.tm_max is not None:
                tm["max"] = args.tm_max
            p_dict["tm_celsius"] = tm
        if any(v is not None for v in (args.len_min, args.len_opt, args.len_max)):
            ln = {"min": 18, "opt": 20, "max": 25}
            if args.len_min is not None:
                ln["min"] = args.len_min
            if args.len_opt is not None:
                ln["opt"] = args.len_opt
            if args.len_max is not None:
                ln["max"] = args.len_max
            p_dict["primer_length_bp"] = ln
        if args.gc_min is not None or args.gc_max is not None:
            p_dict["gc_percent"] = {"min": args.gc_min if args.gc_min is not None else 20.0,
                                    "max": args.gc_max if args.gc_max is not None else 80.0}
        if args.max_diff_tm is not None:
            p_dict["max_pair_tm_difference_c"] = args.max_diff_tm
        if args.target:
            p_dict["target"] = {"segments": [_parse_span(s).model_dump() for s in args.target], "strand": 1}
        if args.include:
            p_dict["included_region"] = _parse_span(args.include).model_dump()
        if args.exclude:
            p_dict["excluded_segments"] = [_parse_span(s).model_dump() for s in args.exclude]
        if args.fixed_f:
            p_dict["fixed_forward_primer"] = args.fixed_f
        if args.fixed_r:
            p_dict["fixed_reverse_primer"] = args.fixed_r
        if args.tail_f:
            p_dict["five_prime_tail_forward"] = args.tail_f
        if args.tail_r:
            p_dict["five_prime_tail_reverse"] = args.tail_r
        if args.exon_boundary:
            p_dict["exon_boundaries"] = args.exon_boundary

        design_params = engines.DesignParams.model_validate(p_dict)
        result = engines.design(rec, design_params, run_engine)
        result.pop("raw_input", None)
        result.pop("raw_output", None)

        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        if target_store is not None and target_pid is not None:
            # Reuse existing project sequence instead of creating a duplicate when designing on --project/--sequence-id.
            if getattr(args, "sequence_id", None) and args.project == target_pid and rec.get("id"):
                saved_seq = rec
            else:
                saved_seq = constructs.save_construct(
                    target_store, target_pid, rec["name"], rec["sequence"], rec.get("topology", "linear"),
                    rec.get("features", []), description="Imported via OpenMolLab design-primers CLI",
                )
            result["saved_project_id"] = target_pid
            result["saved_sequence_id"] = saved_seq["id"]
            if result.get("candidates"):
                run_id, pair_id = primer_library.save_sync_design_pair(
                    target_store, target_pid, saved_seq, result, f"{rec['name']} AI-Pair1", ["ai-designed"],
                )
                result["saved_design_run_id"] = run_id
                result["saved_pair_id"] = pair_id
        if args.out_dir:
            result["exported"] = _export_primer_dir(args.out_dir, result)
        return result

    if cmd == "pcr":
        rec = _load_template(root, args)
        return engines.simulate_pcr(
            rec["sequence"], args.forward, args.reverse,
            topology=rec.get("topology", "linear"), subject=rec.get("name", "template"),
            product_min=args.product_min, product_max=args.product_max,
            max_mismatches=args.max_mismatches, three_prime_exact=args.three_prime_exact,
        )

    if cmd == "orfs":
        rec = _load_template(root, args)
        return orfs_restriction.find_orfs_in_sequence(
            rec["sequence"], topology=rec.get("topology", "linear"),
            min_aa=args.min_aa, genetic_code=args.genetic_code,
            start_codons=args.start_codons, include_nested=args.nested,
        )

    if cmd == "restriction":
        rec = _load_template(root, args)
        enzymes = [e.strip() for item in args.enzymes for e in item.split(",") if e.strip()] if args.enzymes else None
        digest = [e.strip() for item in (args.digest or []) for e in item.split(",") if e.strip()]
        return orfs_restriction.analyze_restriction(
            rec["sequence"], topology=rec.get("topology", "linear"),
            enzymes=enzymes, unique_only=args.unique, type_iis_only=args.type_iis,
            min_recognition_length=args.min_site_len, overhang=args.overhang,
            digest_enzymes=digest,
        )

    if cmd == "gibson":
        parts = _parse_parts_arg(args.part, args.spec, project_id=args.project or args.save_project)
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        read_store = target_store or (Store(root) if any("project_id" in pt for pt in parts) else None)
        gib_req: dict = {
            "parts": parts, "circular": not args.linear,
            "target_anneal_tm_c": args.tm, "save_to_project_id": target_pid,
            "target_overlap_tm_c": args.target_overlap_tm,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        }
        if args.overlap is not None:
            gib_req["overlap_bp"] = args.overlap
            if args.adaptive_overlap:
                gib_req["adaptive_overlap"] = True
        else:
            gib_req["adaptive_overlap"] = True
        gib_body = cloning.GibsonInput.model_validate(gib_req)
        result = cloning.design_gibson(gib_body, store=read_store)
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, args.construct_name or "gibson_construct", result, "construct_sequence")
        return result

    if cmd == "golden-gate":
        parts = _parse_parts_arg(args.part, args.spec, project_id=args.project or args.save_project)
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        read_store = target_store or (Store(root) if any("project_id" in pt for pt in parts) else None)
        gg_body = cloning.GoldenGateInput.model_validate({
            "enzyme": args.enzyme, "parts": parts, "circular": not args.linear, "mode": args.mode,
            **({"overhangs": args.overhangs} if args.overhangs else {}),
            "target_anneal_tm_c": args.tm, "save_to_project_id": target_pid,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        })
        result = cloning.design_golden_gate(gg_body, store=read_store)
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, args.construct_name or f"gg_{args.enzyme}", result, "construct_sequence")
        return result

    if cmd == "gg-overhangs":
        ggo_body = cloning.GoldenGateOverhangSetInput.model_validate({
            "enzyme": args.enzyme,
            "count": args.count,
            "fixed_overhangs": args.fixed,
            "avoid_overhangs": args.avoid,
            "seed": args.seed,
        })
        return cloning.optimize_gg_overhangs(ggo_body)

    if cmd == "mutagenesis":
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        cds_kwargs: dict = {}
        if args.cds:
            span = _parse_span(args.cds)
            cds_kwargs = {"cds_start": span.start, "cds_end": span.end}
            if args.cds_strand is not None:
                cds_kwargs["cds_strand"] = args.cds_strand
        if args.sequence_id:
            if not args.project:
                raise ValueError("--sequence-id requires --project")
            src_kwargs: dict = {
                "project_id": args.project,
                "sequence_id": args.sequence_id,
                **({"revision": args.revision} if args.revision is not None else {}),
                **({"topology": args.topology} if args.topology else {}),
            }
            read_store = target_store or Store(root)
        else:
            rec = _load_template(root, args)
            src_kwargs = {"sequence": rec["sequence"], "topology": rec.get("topology", "linear"), "name": rec.get("name")}
            read_store = target_store
        mut_body = cloning.MutagenesisInput.model_validate({
            **src_kwargs,
            "start": args.start, "end": args.end, "replacement": args.replacement,
            "strategy": args.strategy, "target_tm_c": args.tm, **cds_kwargs,
            "save_to_project_id": target_pid,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        })
        result = cloning.design_mutagenesis(mut_body, store=read_store)
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, args.construct_name or "mutant_construct", result, "mutant_sequence")
        return result

    if cmd == "codon-optimize":
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        co_body = codon_opt.CodonOptimizeInput.model_validate({
            **({"protein_sequence": args.protein} if args.protein else {"dna_cds": args.dna_cds}),
            "host": args.host, "avoid_enzymes": args.avoid_enzyme, "avoid_motifs": args.avoid_motif,
            "solver": getattr(args, "solver", "dp_sa"), "seed": getattr(args, "seed", 42),
            "include_stop": args.include_stop, "save_to_project_id": target_pid,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        })
        result = codon_opt.optimize_codons(co_body, store=target_store)
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, args.construct_name or f"codonopt_{args.host}", result, "dna_sequence")
        return result

    if cmd == "synthesis-check":
        rec = _load_template(root, args)
        return codon_opt.check_synthesis_complexity(rec["sequence"], window_bp=args.window_bp)

    if cmd == "crispr":
        from . import crispr

        rec = _load_template(root, args)
        opt_store = Store(root) if args.release_id else None
        cr_body = crispr.CrisprDesignInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "nuclease": args.nuclease,
            "tracr_rna": getattr(args, "tracr_rna", "Chen2013"),
            **({"onnx_model_path": args.onnx_model} if getattr(args, "onnx_model", None) else {}),
            "vector_preset": args.vector,
            "max_candidates": args.max_candidates,
            **({"reference_release_id": args.release_id} if args.release_id else {}),
        })
        result = crispr.design_crispr_guides(cr_body, store=opt_store)
        if args.out_dir:
            csv_buf = io.StringIO(newline="")
            writer = csv.writer(csv_buf, quoting=csv.QUOTE_ALL)
            writer.writerow((
                "rank", "on_target_score", "strand", "cut_position", "spacer_5to3", "pam",
                "gc_percent", "top_oligo_5to3", "bottom_oligo_5to3", "off_target_hits", "high_risk_off_targets",
            ))
            md = [
                f"# OpenMolLab CRISPR gRNA Report — {rec.get('name', 'target')}\n",
                f"- Nuclease: `{args.nuclease}` · Vector: `{args.vector}` · Returned: **{result['returned_guides']}** (of {result['total_matching_guides']} total)\n",
                "| Rank | Score | Strand | Cut | Spacer (5'→3') | PAM | GC% | Top Oligo | Bottom Oligo | Off-targets (High) |",
                "| ---: | ---: | :---: | ---: | --- | --- | ---: | --- | --- | --- |",
            ]
            for g in result["candidates"]:
                ot = g.get("off_target_screen") or {}
                ot_cnt = ot.get("off_target_hits_count", "-")
                ot_hi = ot.get("high_risk_off_targets", "-")
                cl = g["cloning_oligos"]
                writer.writerow((
                    g["rank"], g["on_target_score"], g["strand"], g["cut_position"], g["spacer"], g["pam"],
                    g["gc_percent"], cl["top_oligo_5to3"], cl["bottom_oligo_5to3"], ot_cnt, ot_hi,
                ))
                md.append(
                    f"| {g['rank']} | {g['on_target_score']} | {g['strand']} | {g['cut_position']} | `{g['spacer']}` | `{g['pam']}` | {g['gc_percent']} | `{cl['top_oligo_5to3']}` | `{cl['bottom_oligo_5to3']}` | {ot_cnt} ({ot_hi}) |"
                )
            result["exported"] = _export_protocol_dir(
                args.out_dir, "crispr_guides", result, md, extra_files={"guides.csv": csv_buf.getvalue().encode()},
            )
        return result

    if cmd == "pcr-mix":
        from . import wetlab

        pm_body = wetlab.PCRMixInput.model_validate({
            "polymerase": args.polymerase,
            **({"forward_primer": args.forward} if args.forward else {}),
            **({"reverse_primer": args.reverse} if args.reverse else {}),
            **({"forward_tm_c": args.forward_tm} if args.forward_tm is not None else {}),
            **({"reverse_tm_c": args.reverse_tm} if args.reverse_tm is not None else {}),
            "amplicon_length_bp": args.amplicon_bp,
            "reaction_volume_ul": args.volume,
            "reaction_count": args.reactions,
            "extra_reactions": args.extra,
            "template_volume_ul": args.template_ul,
            "cycles": args.cycles,
            "include_gc_enhancer": args.gc_enhancer,
            "dmso_percent": getattr(args, "dmso", 0.0),
            "betaine_m": getattr(args, "betaine", 0.0),
        })
        result = wetlab.calculate_pcr_mix(pm_body)
        if args.out_dir:
            md = [
                f"# PCR Reaction Mix — {result['polymerase_name']}\n",
                f"- Recommended Annealing Tm: **{result['recommended_anneal_tm_c']} °C** (F={result['forward_tm_c']} °C, R={result['reverse_tm_c']} °C, ΔTm={result['delta_tm_c']} °C)",
                f"- Extension Time: **{result['extension_time_s']} s** ({'2-step' if result['two_step_pcr'] else '3-step'})",
                f"- Reactions: **{result['reaction_count']}** (Master mix prepared for **{result['master_mix_multiplier']}×**; aliquot **{result['aliquot_master_mix_per_tube_ul']} µL** + **{result['template_per_tube_ul']} µL** template per tube)\n",
                "## Master Mix Table\n",
                "| Component | Per Reaction (µL) | Master Mix (µL) | Final Conc |",
                "| --- | ---: | ---: | --- |",
                *(f"| {r['component']} | {r['per_rxn_ul']} | {r['master_mix_ul']} | {r['final_conc']} |" for r in result["master_mix_table"]),
                "\n## Thermocycler Program\n",
                "| Step | Temp (°C) | Duration (s) | Cycles |",
                "| --- | ---: | ---: | ---: |",
                *(f"| {s['step']} | {s['temp_c']} | {s['duration_s'] if s['duration_s'] is not None else '∞'} | {s['cycles']} |" for s in result["protocol"]),
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "pcr_mix", result, md)
        return result

    if cmd == "assembly-mix":
        from . import wetlab

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if args.vector_bp is None or args.vector_conc is None or not args.insert:
                raise ValueError("Provide --spec FILE.json or --vector-bp, --vector-conc, and at least one --insert NAME:BP:CONC[:RATIO]")
            inserts = []
            for raw in args.insert:
                fields = raw.split(":")
                if len(fields) not in (3, 4):
                    raise ValueError(f"Invalid --insert '{raw}'; use NAME:LENGTH_BP:CONC_NG_UL[:MOLAR_RATIO]")
                inserts.append({
                    "name": fields[0].strip(),
                    "length_bp": int(fields[1]),
                    "conc_ng_ul": float(fields[2]),
                    "molar_ratio": float(fields[3]) if len(fields) == 4 else 2.0,
                })
            spec = {
                "method": args.method,
                "vector_name": args.vector_name,
                "vector_length_bp": args.vector_bp,
                "vector_conc_ng_ul": args.vector_conc,
                "vector_mass_ng": args.vector_ng,
                "inserts": inserts,
                "total_volume_ul": args.volume,
                "golden_gate_enzyme": args.enzyme,
            }
        result = wetlab.calculate_assembly_mix(wetlab.AssemblyMixInput.model_validate(spec))
        if args.out_dir:
            md = [
                f"# Assembly Reaction Mix — {result['assembly_type'].upper()}\n",
                f"- Total Volume: **{result['total_volume_ul']} µL** · Total DNA: **{result['total_dna_pmol']} pmol** ({result['total_dna_volume_ul']} µL) · Feasible: `{result['volume_feasible']}`",
                f"- Incubation: {result['incubation_protocol']}\n",
                "## DNA Components\n",
                "| Role | Name | Length (bp) | Ratio | pmol | Mass (ng) | Volume (µL) | Note |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
                *(f"| {d['role']} | {d['name']} | {d['length_bp']} | {d['molar_ratio']}× | {d['amount_pmol']} | {d['required_ng']} | {d['volume_ul']} | {d['pipette_note']} |" for d in result["dna_components"]),
                "\n## Reagents\n",
                "| Component | Volume (µL) |",
                "| --- | ---: |",
                *(f"| {r['component']} | {r['volume_ul']} |" for r in result["reagents"]),
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "assembly_mix", result, md)
        return result

    if cmd == "oligo-calc":
        from . import wetlab

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if not args.oligo:
                raise ValueError("Provide --spec FILE.json or at least one --oligo NAME=SEQUENCE[:YIELD_NMOL]")
            oligos = []
            for raw in args.oligo:
                name, sep, rest = raw.partition("=")
                if not sep or not name.strip() or not rest.strip():
                    raise ValueError(f"Invalid --oligo '{raw}'; use NAME=SEQUENCE[:YIELD_NMOL]")
                seq_str, sep2, nmol_str = rest.partition(":")
                oligos.append({
                    "name": name.strip(),
                    "sequence": seq_str.strip(),
                    "yield_nmol": float(nmol_str) if sep2 and nmol_str.strip() else 25.0,
                })
            spec = {
                "oligos": oligos,
                "target_stock_um": args.stock_um,
                "working_stock_um": args.work_um,
                "working_volume_ul": args.work_ul,
                "vendor_format": args.vendor,
            }
        result = wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput.model_validate(spec))
        if args.out_dir:
            ext = result["order_sheet_format"]
            md = [
                f"# Oligo Order & Resuspension Sheet ({result['vendor_format'].upper()})\n",
                f"- Target Stock: **{result['target_stock_um']} µM** · Oligo count: **{result['oligo_count']}**\n",
                "| Name | Sequence (5'→3') | Len | GC% | Tm (°C) | Yield (nmol) | Buffer for Stock (µL) | Working Dilution |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
                *(
                    f"| {o['name']} | `{o['sequence']}` | {o['length_bp']} | {o['gc_percent']} | {o['tm_c'] if o['tm_c'] is not None else '-'} | {o['yield_nmol']} | {o['resuspension_buffer_ul']} | {o['working_dilution']['stock_ul']} µL stock + {o['working_dilution']['water_ul']} µL water |"
                    for o in result["oligos"]
                ),
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir, "oligos", result, md,
                extra_files={f"order_sheet.{ext}": result["order_sheet"].encode("utf-8")},
            )
        return result

    if cmd == "msa":
        from . import msa

        if args.spec:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            allowed = {"name", "sequence", "project_id", "sequence_id", "revision"}
            spec = {
                "sequences": [
                    {k: v for k, v in item.items() if k in allowed}
                    for item in _parse_parts_arg(args.seq, None, project_id=args.project, protein=args.molecule_type == "protein")
                ]
            }
        if args.molecule_type:
            spec["molecule_type"] = args.molecule_type
        if args.alignment_format:
            spec["alignment_format"] = args.alignment_format
        spec.setdefault("engine", getattr(args, "engine", "auto"))
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        if args.design_primers:
            result = msa.design_conserved_primers(msa.MSAPrimerInput.model_validate(spec), store=opt_store)
        else:
            result = msa.align_multiple_sequences(msa.MSAInput.model_validate(spec), store=opt_store)
        if args.out_dir:
            msa_core = result.get("msa", result)
            exports = [msa.alignment_export(msa_core, fmt) for fmt in ("fasta", "clustal")]
            msa_core["alignment_sequence_names"] = exports[0]["sequence_names"]
            files = {"alignment.fasta": exports[0]["text"].encode(), "alignment.aln": exports[1]["text"].encode()}
            unit = msa_core.get("alignment_unit", "bp")
            md = [
                "# OpenMolLab MSA Report\n",
                f"- Engine: `{msa_core.get('engine_used', 'builtin')}` · Sequences aligned: **{msa_core['sequence_count']}** · Alignment length: **{msa_core['alignment_length']} {unit}** · Variant sites: **{msa_core['variant_site_count']}**",
                f"- Conserved blocks: **{len(msa_core['conserved_blocks'])}**\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "msa", result, md, files)
        return result

    if cmd == "template-structure":
        from . import primer_workflows

        rec = _load_template(root, args)
        ts_body = primer_workflows.TemplateStructureInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "window_bp": args.window,
            "step_bp": args.step,
            "temperature_c": args.temp,
            "dg_threshold_kcal_mol": args.dg_threshold,
            "conditions": {"polymerase": args.polymerase},
        })
        return primer_workflows.analyze_template_structure(ts_body)

    if cmd == "degenerate-primers":
        from . import primer_workflows

        deg_payload: dict = {
            "max_degeneracy": args.max_degeneracy,
            "three_prime_exact_bp": args.three_prime_exact,
            "target_tm_c": args.tm,
            "product_min": args.product_min,
            "product_max": args.product_max,
            "conditions": {"polymerase": args.polymerase},
        }
        if args.iupac:
            deg_payload["iupac_sequence"] = args.iupac
        elif args.protein:
            deg_payload["protein_sequence"] = args.protein
        elif args.spec:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            deg_payload["sequences"] = spec.get("sequences") if isinstance(spec, dict) else spec
        elif args.seq:
            allowed = {"name", "sequence", "project_id", "sequence_id", "revision"}
            deg_payload["sequences"] = [
                {k: v for k, v in item.items() if k in allowed}
                for item in _parse_parts_arg(args.seq, None, project_id=args.project)
            ]
        else:
            raise ValueError("Provide --iupac, --protein, --spec, or at least two --seq entries")
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        return primer_workflows.design_degenerate_primers(
            primer_workflows.DegeneratePrimerInput.model_validate(deg_payload), store=opt_store,
        )

    if cmd == "primer-walking":
        from . import primer_workflows

        rec = _load_template(root, args)
        pw_body = primer_workflows.PrimerWalkingInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "read_length_bp": args.read_length,
            "overlap_bp": args.overlap,
            "strand_mode": args.strand_mode,
            "target_tm_c": args.tm,
        })
        result = primer_workflows.design_sequencing_walking(pw_body)
        if args.out_dir:
            cov = result["coverage_summary"]
            md = [
                f"# Sequencing Primer Walking — {rec.get('name', 'template')}\n",
                f"- Primers: **{result['primer_count']}** · ≥1× Coverage: **{cov['covered_1x_fraction']*100:.1f}%** · Bidirectional: **{cov['bidirectional_fraction']*100:.1f}%**",
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir, "primer_walking", result, md,
                extra_files={"walking_primers.csv": result["order_csv"].encode("utf-8")},
            )
        return result

    if cmd == "nested-pcr":
        from . import primer_workflows

        rec = _load_template(root, args)
        np_body = primer_workflows.NestedPCRInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "mode": args.mode,
            "outer_product_min": args.outer_min,
            "outer_product_max": args.outer_max,
            "inner_product_min": args.inner_min,
            "inner_product_max": args.inner_max,
            "target_tm_c": args.tm,
        })
        return primer_workflows.design_nested_pcr(np_body)

    if cmd == "snp-genotyping":
        from . import primer_workflows

        rec = _load_template(root, args)
        snps = []
        for raw in args.snp:
            parts = raw.split(":")
            if len(parts) not in (3, 4):
                raise ValueError(f"Invalid --snp '{raw}'; use POS:REF:ALT[:LABEL]")
            entry = {"position": int(parts[0]), "ref_base": parts[1], "alt_base": parts[2]}
            if len(parts) == 4 and parts[3].strip():
                entry["label"] = parts[3].strip()
            snps.append(entry)
        snp_body = primer_workflows.SNPGenotypingInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "snps": snps,
            "primary_snp_index": args.primary_index,
            "mode": args.mode,
            "destabilizing_mismatch": args.mismatch,
            "target_tm_c": args.tm,
        })
        return primer_workflows.design_snp_genotyping(snp_body)

    if cmd == "homology-masked":
        from . import primer_workflows

        rec = _load_template(root, args)
        store = Store(root)
        store.initialize()
        hm_body = primer_workflows.HomologyMaskedDesignInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "reference_release_id": args.release_id,
            "min_identity_percent": args.min_identity,
            "min_hit_length_bp": args.min_hit_len,
            "parameters": {"profile": args.profile, "candidate_count": args.count},
        })
        return primer_workflows.design_homology_masked_primers(hm_body, store=store)

    if cmd == "manual-primer":
        from . import primer_workflows

        rec = _load_template(root, args)
        man_body = primer_workflows.ManualPrimerEvalInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "start": args.start,
            "length": args.length,
            "strand": args.strand,
            **({"partner_sequence": args.partner} if args.partner else {}),
            "false_priming_max_mismatches": args.max_mismatches,
            "target_tm_c": args.tm,
            "conditions": {"polymerase": args.polymerase},
        })
        return primer_workflows.evaluate_manual_primer(man_body)

    if cmd == "optimize-primer":
        from . import primer_workflows

        rec = _load_template(root, args)
        opt_body = primer_workflows.ManualPrimerOptimizeInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "start": args.start,
            "length": args.length,
            "strand": args.strand,
            "search_radius_bp": args.radius,
            "min_length": args.min_length,
            "max_length": args.max_length,
            **({"partner_sequence": args.partner} if args.partner else {}),
            "false_priming_max_mismatches": args.max_mismatches,
            "target_tm_c": args.tm,
            "conditions": {"polymerase": args.polymerase},
            "max_candidates": args.count,
        })
        return primer_workflows.optimize_manual_primer(opt_body)

    if cmd == "match-partner":
        from . import primer_workflows

        rec = _load_template(root, args)
        mpart_body = primer_workflows.MatchPartnerInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "locked_sequence": args.locked,
            "locked_side": args.locked_side,
            "false_priming_max_mismatches": args.max_mismatches,
            "parameters": {"profile": args.profile},
        })
        return primer_workflows.match_partner_primer(mpart_body)

    if cmd == "sanger-assemble":
        from . import sanger

        rec = _load_template(root, args)
        rec_full = {"project_id": rec.get("project_id") or "cli", "id": rec.get("id") or "cli", "revision": rec.get("revision") or 1, **rec}
        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            reads = spec.get("reads") if isinstance(spec, dict) else spec
        else:
            if not args.read:
                raise ValueError("Provide --spec FILE.json or at least one --read NAME=PATH_OR_DNA")
            reads = [_parse_sanger_read_arg(r) for r in args.read]
        sa_body = sanger.SangerAssemblyInput.model_validate({
            "project_id": rec_full["project_id"],
            "sequence_id": rec_full["id"],
            "revision": rec_full["revision"],
            "start": args.start,
            "end": args.end,
            "reads": reads,
            "enable_trimming": not args.no_trim,
            "mott_error_cutoff": args.mott_cutoff,
            "genetic_code": args.genetic_code,
        })
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        result = sanger.assemble_reads(opt_store, rec_full, sa_body)
        if args.out_dir:
            cov = result["coverage_summary"]
            md = [
                f"# Sanger Multi-Read Construct Verification — {rec_full.get('name', rec_full['id'])}\n",
                f"- Aligned reads: **{result['aligned_read_count']} / {result['read_count']}**",
                f"- Coverage ≥1×: **{cov['fraction_covered_1x']*100:.1f}%** · Bidirectional ≥2×: **{cov['fraction_bidirectional_2x']*100:.1f}%** · Mean depth: **{cov['mean_depth']}×**",
                f"- Variants called: **{result['variant_count']}** · Status: `{result['validation']}`\n",
                "## Reads\n",
                "| Read | Status | Orientation | Trimmed Len | Mean Q | Reference Span | Identity |",
                "| --- | --- | --- | ---: | ---: | --- | ---: |",
                *(
                    f"| {r['name']} | {r['status']} | {r.get('orientation') or '-'} | {r['trimmed_length']} | {r.get('mean_trimmed_phred') or '-'} | {r.get('reference_span') or '-'} | {r.get('identity_fraction') or '-'} |"
                    for r in result["reads"]
                ),
            ]
            if result["variants"]:
                md.extend([
                    "\n## Variants & CDS Impact\n",
                    "| Kind | Span | Ref → Alt | Depth (F/R) | CDS Effects |",
                    "| --- | --- | --- | --- | --- |",
                ])
                for v in result["variants"]:
                    eff = ", ".join(
                        f"{e.get('cds_label', 'CDS')}:{e['consequence']}({','.join(e.get('amino_acid_changes', []))})"
                        for e in v.get("cds_effects", [])
                    ) or "non-coding"
                    fd, rd = v.get("forward_depth"), v.get("reverse_depth")
                    depth_s = f"{fd}/{rd}" if fd is not None and rd is not None else str(v.get("depth", 0))
                    md.append(f"| {v['kind']} | {v['reference_span']} | `{v['reference_base']}` → `{v['consensus_base']}` | {depth_s} | {eff} |")
            result["exported"] = _export_protocol_dir(
                args.out_dir, "sanger_assembly", result, md,
                extra_files={"consensus.fasta": f">{rec_full.get('name', 'construct')}_consensus\n{result['consensus_sequence']}\n".encode()},
            )
        return result

    if cmd == "sanger-archive-assembly":
        from . import evidence_runs

        store = Store(root)
        store.initialize()
        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            reads = spec.get("reads") if isinstance(spec, dict) else spec
        else:
            if not args.read:
                raise ValueError("Provide --spec FILE.json or at least one --read NAME=PATH_OR_DNA")
            reads = [_parse_sanger_read_arg(r) for r in args.read]
        saa_body = evidence_runs.SangerAssemblyArchiveInput.model_validate({
            "sequence_id": args.sequence_id,
            "revision": args.revision,
            "start": args.start,
            "end": args.end,
            "reads": reads,
            "enable_trimming": not args.no_trim,
            "mott_error_cutoff": args.mott_cutoff,
            "label": args.label,
            "saved_pair_id": args.saved_pair_id,
            "instrument": args.instrument,
        })
        return evidence_runs.archive_sanger_assembly_run(store, args.project, saa_body)

    if cmd == "sanger-crispr-edit":
        from . import sanger

        ctrl_raw = read_bounded(args.control, sanger.MAX_FILE)
        edit_raw = read_bounded(args.edited, sanger.MAX_FILE)
        ce_body = sanger.CrisprEditInput.model_validate({
            "control_ab1_base64": base64.b64encode(ctrl_raw).decode("ascii"),
            "edited_ab1_base64": base64.b64encode(edit_raw).decode("ascii"),
            "guide_sequence": args.guide,
            "cut_offset_from_3p": args.cut_offset,
            "max_indel_bp": args.max_indel,
            "enable_trimming": not args.no_trim,
            "mott_error_cutoff": args.mott_cutoff,
        })
        result = sanger.analyze_crispr_editing(ce_body)
        if args.out_dir:
            csv_buf = io.StringIO(newline="")
            writer = csv.writer(csv_buf, quoting=csv.QUOTE_ALL)
            writer.writerow(("indel_bp", "percent", "fraction", "is_frameshift"))
            for row in result["indel_distribution"]:
                writer.writerow((row["indel_bp"], row["percent"], row["fraction"], row["is_frameshift"]))
            md = [
                f"# CRISPR Sanger Editing Deconvolution — {result['guide_sequence']}\n",
                f"- Editing Efficiency (Indel %): **{result['editing_efficiency_percent']}%** · Wild-Type: **{result['wild_type_percent']}%**",
                f"- Frameshift KO %: **{result['knockout_frameshift_percent']}%** · In-Frame %: **{result['in_frame_indel_percent']}%** · Model R²: **{result['model_fit_r_squared']}**",
                f"- Orientation: `{result['edited_orientation']}` · Validation: `{result['validation']}`\n",
                "| Indel (bp) | Contribution (%) | Frameshift |",
                "| ---: | ---: | :---: |",
                *(f"| {r['indel_bp']:+d} | {r['percent']:.2f}% | {r['is_frameshift']} |" for r in result["indel_distribution"]),
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir, "crispr_sanger_edit", result, md,
                extra_files={"indels.csv": csv_buf.getvalue().encode("utf-8")},
            )
        return result

    if cmd == "melt":
        from . import melt

        spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        if args.smooth:
            spec["enable_smoothing"] = True
        if args.sg_window is not None:
            spec["sg_window"] = args.sg_window
        if args.sg_polyorder is not None:
            spec["sg_polyorder"] = args.sg_polyorder
        if args.baseline:
            spec["baseline_correction"] = True
        if args.amplicon:
            spec["expected_amplicon_sequence"] = args.amplicon
        result = melt.summarize_curves(melt.MeltInput.model_validate(spec)).model_dump(mode="json")
        if args.out_dir:
            md = [
                "# qPCR Melt Curve Analysis\n",
                f"- Smoothing: `{result['smoothing_enabled']}` · Baseline Correction: `{result['baseline_correction_enabled']}`",
            ]
            if result.get("theoretical_amplicon"):
                md.append(f"- Predicted Amplicon Tm: **{result['theoretical_amplicon'].get('amplicon_tm_c')} °C**")
            md.extend(["", "| Well | Raw Peak (°C) | Smoothed Peak (°C) | ΔTm vs Theory (°C) | Warnings |", "| --- | --- | --- | --- | --- |"])
            for c in result["curves"]:
                rp = c["observed_local_peaks"][0]["temperature_c"] if c["observed_local_peaks"] else "-"
                sp = c["smoothed_peaks"][0]["temperature_c"] if c.get("smoothed_peaks") else "-"
                dt = c["theoretical_comparison"]["delta_tm_c"] if c.get("theoretical_comparison") else "-"
                md.append(f"| {c['well_id']} | {rp} | {sp} | {dt} | {', '.join(c['warnings']) or '-'} |")
            result["exported"] = _export_protocol_dir(args.out_dir, "melt_curves", result, md)
        return result

    if cmd == "plate-layout":
        from . import wetlab

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if not args.sample:
                raise ValueError("Provide --spec FILE.json or at least one --sample NAME:ASSAY[:ROLE[:REPS]]")
            samples = []
            for raw in args.sample:
                fields = raw.split(":")
                if len(fields) < 2 or len(fields) > 4:
                    raise ValueError(f"Invalid --sample '{raw}'; use NAME:ASSAY[:ROLE[:REPS]]")
                samples.append({
                    "sample_name": fields[0].strip(),
                    "assay_name": fields[1].strip(),
                    "role": fields[2].strip() if len(fields) >= 3 and fields[2].strip() else "sample",
                    "replicates": int(fields[3]) if len(fields) == 4 and fields[3].strip() else 1,
                })
            spec = {
                "title": args.title,
                "plate_format": args.format,
                "fill_order": args.fill_order,
                "samples": samples,
                "polymerase": args.polymerase,
                "anneal_tm_c": args.anneal_tm,
                "amplicon_length_bp": args.amplicon_bp,
                "cycles": args.cycles,
                "reaction_volume_ul": args.volume,
            }
        result = wetlab.generate_plate_layout(wetlab.PlateLayoutInput.model_validate(spec))
        if args.out_dir:
            card = result["thermocycler_card"]
            md = [
                f"# Wet-Lab Plate Layout — {result['title']}\n",
                f"- Format: **{result['plate_format']}-well** · Used wells: **{result['used_well_count']} / {result['capacity']}** · Opentrons transfers: **{result['opentrons_transfer_count']}**\n",
                card["markdown"],
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir,
                "plate_layout",
                result,
                md,
                extra_files={
                    "plate_map.svg": result["plate_svg"].encode("utf-8"),
                    "plate_map.csv": result["plate_csv"].encode("utf-8"),
                    "opentrons_worklist.csv": result["opentrons_csv"].encode("utf-8"),
                    "thermocycler_card.html": card["html"].encode("utf-8"),
                    "thermocycler_card.md": card["markdown"].encode("utf-8"),
                },
            )
        return result

    if cmd == "lineage":
        store = Store(root)
        store.initialize()
        if args.sequence_id:
            return constructs.get_sequence_lineage(store, args.sequence_id, max_depth=args.max_depth)
        return constructs.list_project_lineage(store, args.project)

    if cmd == "sequence-diff":
        from . import workspace_search

        def _parse_diff_side(raw_val: str) -> dict:
            val = raw_val.strip()
            if val.startswith("@"):
                ref = val[1:]
                parts = ref.split(":")
                if len(parts) == 2 and parts[1].isdigit():
                    if not args.project:
                        raise ValueError("--left/--right @SEQ_ID:REV requires --project")
                    return {"project_id": args.project, "sequence_id": parts[0], "revision": int(parts[1])}
                if len(parts) == 1:
                    if not args.project:
                        raise ValueError("--left/--right @SEQ_ID requires --project")
                    return {"project_id": args.project, "sequence_id": parts[0]}
                raise ValueError(f"Invalid @SEQ_ID reference '{raw_val}'")
            p = Path(val)
            if len(val) < 1024 and not re.fullmatch(r"[ACGTRYSWKMBDHVNacgtryswkmbdhvn\s]+", val) and p.is_file():
                text = read_bounded(p, MAX_TEXT_FILE).decode("utf-8-sig")
                fmt = "genbank" if text.lstrip().startswith("LOCUS ") else "fasta" if text.lstrip().startswith(">") else "raw"
                return {"sequence": text, "format": fmt, "name": p.stem}
            return {"sequence": val, "format": "raw"}

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if not args.left or not args.right:
                raise ValueError("Provide --spec FILE.json or both --left and --right")
            spec = {
                "left": _parse_diff_side(args.left),
                "right": _parse_diff_side(args.right),
                "genetic_code": args.genetic_code,
            }
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        return workspace_search.diff_sequences(workspace_search.SequenceDiffInput.model_validate(spec), store=opt_store)

    if cmd == "search":
        from . import workspace_search

        store = Store(root)
        store.initialize()
        entity_types = [t.strip() for t in args.types.split(",") if t.strip()] if args.types else None
        return workspace_search.search_workspace(
            store,
            args.query,
            project_id=args.project,
            entity_types=entity_types,
            include_archived=args.include_archived,
            limit=args.limit,
        )

    if cmd == "preview-proposal":
        from . import ai_proposals

        store = Store(root)
        store.initialize()
        raw_obj = json.loads(read_bounded(args.proposal, MAX_TEXT_FILE).decode("utf-8-sig"))
        prop = ai_proposals.DesignProposalInput.model_validate(raw_obj)
        return ai_proposals.preview_proposal(store, prop.project_id, prop)

    if cmd == "apply-proposal":
        from . import ai_proposals

        store = Store(root)
        store.initialize()
        raw_obj = json.loads(read_bounded(args.proposal, MAX_TEXT_FILE).decode("utf-8-sig"))
        ap_body = ai_proposals.ApplyDesignProposalInput.model_validate({
            "proposal": raw_obj,
            "approved": bool(args.approve),
            "expected_preview_sha256": args.expected_preview_sha256,
        })
        return ai_proposals.apply_proposal(store, ap_body.proposal.project_id, ap_body)

    if cmd == "verify-plasmid":
        from . import whole_plasmid

        cons_text = read_bounded(args.consensus, whole_plasmid.MAX_CONSENSUS_BYTES).decode("utf-8-sig")
        if getattr(args, "sequence_id", None):
            if not args.project:
                raise ValueError("--sequence-id requires --project")
            wp_src: dict = {
                "project_id": args.project,
                "sequence_id": args.sequence_id,
                **({"revision": args.revision} if args.revision is not None else {}),
                **({"topology": args.topology} if args.topology else {}),
            }
            opt_store = Store(root)
        else:
            rec = _load_template(root, args)
            wp_src = {
                "sequence": rec["sequence"],
                "topology": rec.get("topology", "circular"),
                "name": rec.get("name"),
            }
            opt_store = None
        wp_body = whole_plasmid.WholePlasmidVerifyInput.model_validate({
            **wp_src,
            "consensus_text": cons_text,
            "input_format": args.format,
            "consensus_name": args.consensus.name,
            "genetic_code": args.genetic_code,
            "low_quality_phred": args.low_q,
            "sv_min_bp": args.sv_min_bp,
        })
        result = whole_plasmid.verify_whole_plasmid(wp_body, store=opt_store)
        if args.out_dir:
            summ = result["summary"]
            cn = result["circular_normalization"]
            md = [
                f"# Whole-Plasmid Verification — {result['reference']['name']}\n",
                f"- Match status: `{result['match_status']}` · Exact match: `{result['exact_match']}` · Validation: `{result['validation']}`",
                f"- Orientation: `{cn['orientation']}` · Origin rotation: **{cn['origin_rotation_bp']} bp**",
                f"- Coverage: **{summ['coverage_fraction']*100:.2f}%** · Identity: **{summ['identity_fraction']*100:.3f}%**",
                f"- Variants: **{summ['total_variants']}** (SNV/MNV: {summ['substitution_count']}, Indels: {summ['small_indel_count']}, Homopolymer slips: {summ['homopolymer_slip_count']}, SV: {summ['structural_variant_count']}, CDS-altering: {summ['protein_altering_count']})\n",
            ]
            if result["variants"]:
                md.extend(["| # | Kind | Ref Span | ΔLen | Homopolymer | CDS Effects |", "| ---: | --- | --- | ---: | :---: | --- |"])
                for v in result["variants"]:
                    eff = ", ".join(f"{e.get('cds_label', 'CDS')}:{e['consequence']}" for e in v.get("cds_effects", [])) or "-"
                    md.append(f"| {v['index']} | `{v['kind']}` | [{v['ref_start']}, {v['ref_end']}) | {v['length_delta_bp']:+d} | {v.get('is_homopolymer_slip', False)} | {eff} |")
            result["exported"] = _export_protocol_dir(args.out_dir, "whole_plasmid_verify", result, md)
        return result

    if cmd == "archive-plasmid-verification":
        from . import evidence_runs, whole_plasmid

        store = Store(root)
        store.initialize()
        cons_text = read_bounded(args.consensus, whole_plasmid.MAX_CONSENSUS_BYTES).decode("utf-8-sig")
        wpa_body = evidence_runs.WholePlasmidArchiveInput.model_validate({
            "sequence_id": args.sequence_id,
            "revision": args.revision,
            "consensus_text": cons_text,
            "input_format": args.format,
            "consensus_name": args.consensus.name,
            "label": args.label,
            "saved_pair_id": args.saved_pair_id,
            "instrument": args.instrument,
        })
        return evidence_runs.archive_whole_plasmid_run(store, args.project, wpa_body)

    if cmd == "universal-primers":
        from . import presets

        has_seq = any(
            getattr(args, attr, None) is not None
            for attr in ("sequence", "fasta", "genbank", "embl", "snapgene", "gff3", "sequence_id")
        )
        if not args.match and not has_seq:
            return presets.api_list_universal_primers()
        rec = _load_template(root, args)
        up_body = presets.UniversalPrimerMatchInput.model_validate({
            "sequence": rec["sequence"],
            "topology": rec.get("topology", "linear"),
            "name": rec.get("name"),
            "max_mismatches": args.max_mismatches,
            "three_prime_exact_bp": args.three_prime_exact,
            "read_length_bp": args.read_length,
            "unique_only": args.unique_only,
            "categories": args.categories,
            "conditions": {"polymerase": args.polymerase},
        })
        return presets.match_universal_primers(up_body)

    if cmd == "preset-vectors":
        from . import presets

        if args.import_vector:
            if not args.project:
                raise ValueError("--import-vector requires --project")
            store = Store(root)
            store.initialize()
            return presets.import_preset_vector(store, args.project, args.import_vector, name_override=args.name)
        return presets.list_preset_vectors_summary()

    if cmd == "isoform-rt-pcr":
        from . import isoform_pcr

        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        else:
            if not args.isoform or len(args.isoform) < 2:
                raise ValueError("Provide --spec FILE.json or at least two --isoform NAME=DNA_OR_FILE_OR_@SEQID options")
            allowed_iso = {"name", "sequence", "project_id", "sequence_id", "revision"}
            iso_list = [
                {k: v for k, v in item.items() if k in allowed_iso}
                for item in _parse_parts_arg(args.isoform, None, project_id=args.project)
            ]
            spec = {
                "isoforms": iso_list,
                "mode": args.mode,
                "target_isoform_index": args.target_index,
                "product_min": args.product_min,
                "product_max": args.product_max,
                "min_size_difference_bp": args.min_diff,
                "target_tm_c": args.tm,
                "gel_agarose_percent": args.gel_percent,
                "max_candidates": args.max_candidates,
            }
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        iso_body = isoform_pcr.IsoformPCRInput.model_validate(spec)
        result = isoform_pcr.design_isoform_rt_pcr(iso_body, store=opt_store)
        if args.out_dir:
            md = [
                f"# Isoform-Specific RT-PCR ({result['mode']})\n",
                f"- Isoforms: **{result['isoform_count']}** · Candidates: **{result['candidate_count']}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "isoform_rt_pcr", result, md)
        return result

    if cmd == "cpg-islands":
        from . import epigenetics

        rec = _load_template(root, args)
        cpg_body = epigenetics.CpGIslandInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            "min_length_bp": args.min_length,
            "min_gc_percent": args.min_gc,
            "min_obs_exp_cpg": args.min_oe,
            "window_bp": args.window,
        })
        result = epigenetics.detect_cpg_islands(cpg_body)
        if args.convert:
            conv_body = epigenetics.BisulfiteConvertInput.model_validate({
                "sequence": rec["sequence"],
                "name": rec.get("name"),
                "strand": args.strand,
            })
            result["bisulfite_conversion"] = epigenetics.simulate_bisulfite_conversion(conv_body)
        return result

    if cmd == "bisulfite-primers":
        from . import epigenetics

        rec = _load_template(root, args)
        roi = _parse_span(args.target) if args.target else None
        bs_body = epigenetics.BisulfitePrimerInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            "mode": args.mode,
            "strand": args.strand,
            **({"target_start": roi.start, "target_end": roi.end} if roi else {}),
            "product_min": args.product_min,
            "product_max": args.product_max,
            "target_tm_c": args.tm,
            "min_non_cpg_c_converted": args.min_non_cpg,
            "max_candidates": args.max_candidates,
        })
        result = epigenetics.design_bisulfite_primers(bs_body)
        if args.out_dir:
            md = [
                f"# Bisulfite PCR Primers ({result['mode'].upper()}) — {result['name']}\n",
                f"- Strand: `{result['strand']}` · Candidates: **{result['candidate_count']}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, f"bisulfite_{result['mode']}", result, md)
        return result

    if cmd == "lamp-primers":
        from . import isothermal

        rec = _load_template(root, args)
        roi = _parse_span(args.target) if args.target else None
        lamp_body = isothermal.LampDesignInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            **({"target_start": roi.start, "target_end": roi.end} if roi else {}),
            "include_loop_primers": not args.no_loops,
            "fip_bip_linker": args.linker,
            "max_candidates": args.max_candidates,
        })
        result = isothermal.design_lamp_primers(lamp_body)
        if args.out_dir:
            md = [
                f"# LAMP 6-Region Primer Sets — {result['name']}\n",
                f"- Candidates: **{result['candidate_count']}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "lamp_primers", result, md)
        return result

    if cmd == "rpa-primers":
        from . import isothermal

        rec = _load_template(root, args)
        roi = _parse_span(args.target) if args.target else None
        rpa_body = isothermal.RpaDesignInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            **({"target_start": roi.start, "target_end": roi.end} if roi else {}),
            "product_min": args.product_min,
            "product_max": args.product_max,
            "include_exo_probe": not args.no_exo_probe,
            "max_candidates": args.max_candidates,
        })
        result = isothermal.design_rpa_primers(rpa_body)
        if args.out_dir:
            md = [
                f"# RPA Long Primers & Exo Probe — {result['name']}\n",
                f"- Candidates: **{result['candidate_count']}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "rpa_primers", result, md)
        return result

    if cmd == "rna-initiation":
        from . import rna_regulation

        rec = _load_template(root, args)
        ri_body = rna_regulation.TranslationInitInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            "mode": args.mode,
            "start_codon_index": args.start_index,
            "scan_all_starts": bool(args.scan_all),
        })
        return rna_regulation.evaluate_translation_initiation(ri_body)

    if cmd == "ivt-mrna-qc":
        from . import rna_regulation

        rec = _load_template(root, args)
        ivt_body = rna_regulation.IvtMrnaQcInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            "capping_strategy": args.capping,
            "min_poly_a_bp": args.min_poly_a,
        })
        result = rna_regulation.qc_ivt_mrna_template(ivt_body)
        if args.out_dir:
            md = [
                f"# IVT mRNA Template QC — {result['name']}\n",
                f"- Readiness Score: **{result['readiness_score_0_100']} / 100** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "ivt_mrna_qc", result, md)
        return result

    if cmd == "sirna-design":
        from . import rna_regulation

        rec = _load_template(root, args)
        roi = _parse_span(args.target) if args.target else None
        si_body = rna_regulation.SiRnaDesignInput.model_validate({
            "sequence": rec["sequence"],
            "name": rec.get("name"),
            "target_length": args.length,
            **({"target_start": roi.start, "target_end": roi.end} if roi else {}),
            "vector_preset": args.vector,
            **({"loop_sequence": args.loop} if args.loop else {}),
            "filter_pol3_terminator": not args.allow_pol3,
            "reference_release_id": args.release_id,
            "max_candidates": args.max_candidates,
        })
        opt_store = Store(root) if (args.release_id or (root / "workspace.sqlite3").exists()) else None
        if opt_store is not None:
            opt_store.initialize()
        result = rna_regulation.design_sirna_shrna(si_body, store=opt_store)
        if args.out_dir:
            md = [
                f"# siRNA / shRNA Design — {result['name']}\n",
                f"- Vector: `{result['vector_preset']}` · Candidates: **{result['candidate_count']}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(args.out_dir, "sirna_shrna", result, md)
        return result

    if cmd == "gel-size":
        from . import gel_sizing

        if args.ladders:
            return gel_sizing.list_gel_ladders()
        _preflight_new_out_dir(args.out_dir)
        if args.spec is not None:
            raw_spec = read_bounded(args.spec, MAX_TEXT_FILE)
            img_exts = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif", ".heic"}
            img_magic = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"BM", b"GIF8")
            if args.spec.suffix.lower() in img_exts or any(raw_spec.startswith(m) for m in img_magic):
                raise ApiError(
                    422,
                    "INVALID_GEL_SPEC",
                    "gel-size expects a calibrated JSON coordinate spec (well_y, markers, samples), not a raw gel image file. "
                    "Annotate ladder/sample band Y coordinates in OpenMolLab.app or pass --spec coordinates.json / --marker Y:BP.",
                )
            try:
                spec = json.loads(raw_spec.decode("utf-8-sig"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ApiError(
                    422,
                    "INVALID_GEL_SPEC",
                    f"gel-size --spec must be valid UTF-8 JSON with well_y, markers, and samples ({exc}).",
                ) from None
        else:
            if not args.marker or len(args.marker) < 3:
                raise ValueError("Provide --spec FILE.json, --ladders, or at least 3 --marker Y:BP entries")
            markers = []
            for raw_m in args.marker:
                y_s, sep, bp_s = raw_m.partition(":")
                if not sep:
                    raise ValueError(f"Invalid --marker '{raw_m}'; expected Y:BP")
                markers.append({"y": float(y_s), "size_bp": int(bp_s)})
            samples = []
            for raw_s in args.sample or ():
                parts = raw_s.split(":")
                if len(parts) < 2:
                    raise ValueError(f"Invalid --sample '{raw_s}'; expected LANE:Y[:LABEL]")
                samples.append({"lane": parts[0], "y": float(parts[1]), "label": parts[2] if len(parts) >= 3 else ""})
            spec = {
                "well_y": args.well_y,
                "markers": markers,
                "samples": samples,
                "calibration_method": args.method,
                **({"expected_bands_bp": args.expected} if args.expected else {}),
            }
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        result = gel_sizing.calibrate_and_size_gel(gel_sizing.GelSizeInput.model_validate(spec), store=opt_store)
        if args.out_dir:
            cal = result["calibration"]["log_linear"]
            md = [
                "# Real Gel Band Sizing Calibration\n",
                f"- Method: `{result['calibration_method']}` · Log-Linear R²: **{cal['r_squared']:.5f}** · Validation: `{result['validation']}`\n",
            ]
            result["exported"] = _export_protocol_dir(
                args.out_dir, "gel_sizing", result, md, extra_files={"gel_sizing.csv": result["csv_report"].encode("utf-8")}
            )
        return result

    if cmd in {"bench-solution", "bench-nanodrop", "bench-culture", "bench-centrifuge", "bench-buffer"}:
        from . import wetlab

        if cmd == "bench-solution":
            sol_body = wetlab.SolutionCalcInput.model_validate({
                "mode": args.mode,
                "molecular_weight_g_mol": args.mw,
                "stock_conc": args.stock,
                "stock_conc_unit": args.stock_unit,
                "target_conc": args.conc,
                "target_conc_unit": args.conc_unit,
                "target_volume": args.vol,
                "target_volume_unit": args.vol_unit,
                "start_conc": args.start_conc,
                "start_conc_unit": args.start_unit,
                "dilution_factor": args.factor,
                "steps": args.steps,
                "final_volume_ul": args.final_ul,
            })
            return wetlab.calculate_solution(sol_body)

        if cmd == "bench-nanodrop":
            nd_body = wetlab.NanoDropInput.model_validate({
                "analyte": args.analyte,
                "a260": args.a260,
                "a280": args.a280,
                "a230": args.a230,
                "concentration_ng_ul": args.conc_ng_ul,
                "length_bp": args.length_bp,
                "dilution_factor": args.dilution,
                "protein_extinction_m": args.ext,
                "protein_mw_kda": args.mw_kda,
            })
            return wetlab.calculate_nanodrop(nd_body)

        if cmd == "bench-culture":
            cult_body = wetlab.CultureCalcInput.model_validate({
                "mode": args.mode,
                "current_od": args.current_od,
                "target_od": args.target_od,
                "final_volume_ml": args.vol_ml,
                "colonies_counted": args.colonies,
                "dna_ng": args.dna_ng,
                "recovery_volume_ul": args.recovery_ul,
                "plated_volume_ul": args.plated_ul,
                "dilution_factor": args.dilution,
            })
            return wetlab.calculate_culture(cult_body)

        if cmd == "bench-centrifuge":
            cent_body = wetlab.CentrifugeInput.model_validate({
                "radius_cm": args.radius,
                "rpm": args.rpm,
                "rcf_g": args.rcf,
            })
            return wetlab.calculate_centrifuge(cent_body)

        if not args.buffer:
            return wetlab.list_standard_buffers()
        return wetlab.scale_standard_buffer(
            wetlab.BufferScaleInput.model_validate({"buffer_id": args.buffer, "target_volume_ml": args.volume_ml})
        )

    if cmd == "hot-backup":
        from . import backup

        if args.run:
            return backup.create_hot_backup(root, backup_dir=args.backup_dir, keep_last=args.keep, label=args.label)
        if args.list:
            return backup.list_hot_backups(root, backup_dir=args.backup_dir)
        if not args.dest:
            raise ValueError("--restore requires --dest NEW_DIR (must not exist)")
        return backup.restore_hot_backup(args.restore, args.dest)

    if cmd == "package-crypto":
        from . import package_crypto

        if args.encrypt is not None:
            raw = read_bounded(args.encrypt, 6 * 1024 * 1024)
            doc = json.loads(raw.decode("utf-8"))
            inner_schema = str(doc.get("schema_id") or "openmollab.sequence-project/v1")
            encrypted = package_crypto.encrypt_package_bytes(raw, args.passphrase, inner_schema_id=inner_schema)
            _write_new(args.out, encrypted)
            return {
                "action": "encrypted",
                "output": str(args.out),
                "schema_id": package_crypto.ENCRYPTED_SCHEMA,
                "inner_schema_id": inner_schema,
                "size_bytes": len(encrypted),
                "sha256": sha256(encrypted),
            }
        raw = read_bounded(args.decrypt, 8_500_000)
        plaintext, meta = package_crypto.decrypt_package_bytes(raw, args.passphrase)
        _write_new(args.out, plaintext)
        return {
            "action": "decrypted",
            "output": str(args.out),
            **meta,
            "size_bytes": len(plaintext),
            "sha256": sha256(plaintext),
        }

    if cmd == "compose":
        spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        target_store, target_pid = _resolve_target_project(root, args.save_project, args.project_name)
        if target_pid is not None:
            spec["save_to_project_id"] = target_pid
        comp_body = constructs.ComposeInput.model_validate(spec)
        result = constructs.compose_construct(comp_body, store=target_store or (Store(root) if (root / "workspace.sqlite3").exists() else None))
        if args.out_dir:
            result["exported"] = _export_construct_dir(args.out_dir, comp_body.name, result, "sequence")
        return result

    if cmd == "index-reference":
        ref_payload: dict = {"dataset_id": args.dataset_id, "name": args.name}
        if args.bundled:
            ref_payload["use_bundled_panel"] = True
        elif args.fasta:
            ref_payload["format"] = "fasta"
            ref_payload["text"] = read_bounded(args.fasta, MAX_TEXT_FILE).decode("utf-8-sig")
        elif args.genbank:
            ref_payload["format"] = "genbank"
            ref_payload["text"] = read_bounded(args.genbank, MAX_TEXT_FILE).decode("utf-8-sig")
        else:
            ref_payload["project_id"] = args.project
        store = Store(root)
        store.initialize()
        return {"state": "succeeded", **references.index_reference_sync(store, ref_payload, run_engine)}

    if cmd == "specificity":
        store = Store(root)
        store.initialize()
        spec_payload = {
            "reference_release_id": args.release_id,
            "forward": args.forward,
            "reverse": args.reverse,
            "product_min": args.product_min,
            "product_max": args.product_max,
            "max_mismatches": args.max_mismatches,
            "max_gaps": args.max_gaps,
            **({"project_id": args.project} if args.project else {}),
        }
        return references.check_specificity_sync(store, spec_payload, run_engine)

    if cmd == "pipeline":
        from . import experiment_plans, pipelines

        if args.workflow == "list":
            return pipelines.list_pipelines()
        # F04: Preflight output directory and spec BEFORE creating any project or running the pipeline.
        _preflight_new_out_dir(args.out_dir)
        pipe_spec: dict = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig")) if args.spec is not None else {}
        if args.stage:
            pipe_spec["stage"] = args.stage
        if args.gene_name:
            pipe_spec["gene_name"] = args.gene_name
        if args.protein:
            pipe_spec["protein_sequence"] = args.protein
        if args.dna_cds:
            pipe_spec["dna_cds"] = args.dna_cds
        if args.vector_preset:
            pipe_spec["vector_preset_id"] = args.vector_preset
        if args.host:
            pipe_spec["host"] = args.host
        if args.cloning_method:
            pipe_spec["cloning_method"] = args.cloning_method
        if args.sanger_read:
            pipe_spec["sanger_reads"] = [_parse_sanger_read_arg(item) for item in args.sanger_read]
        if args.whole_plasmid is not None:
            pipe_spec["whole_plasmid_text"] = read_bounded(args.whole_plasmid, 4 * 1024 * 1024).decode("utf-8-sig")
        if args.xlsx is not None:
            pipe_spec["xlsx_base64"] = base64.b64encode(read_bounded(args.xlsx, 8 * 1024 * 1024)).decode("ascii")
        if args.rdml is not None:
            pipe_spec["rdml_base64"] = base64.b64encode(read_bounded(args.rdml, 8 * 1024 * 1024)).decode("ascii")
        if args.melt_curves is not None:
            mc_raw = json.loads(read_bounded(args.melt_curves, 4 * 1024 * 1024).decode("utf-8-sig"))
            pipe_spec["melt_curves"] = mc_raw["curves"] if isinstance(mc_raw, dict) and "curves" in mc_raw else mc_raw

        # F13: Preflight --save-plan target project before executing
        want_save_plan = bool(args.save_plan or args.save_plan_title)
        inferred_spec_pid = (
            pipe_spec.get("save_to_project_id")
            or pipe_spec.get("expected_project_id")
            or pipe_spec.get("project_id")
        )
        if want_save_plan and not (args.save_project or args.project_name or inferred_spec_pid):
            raise ApiError(
                422,
                "PLAN_PROJECT_REQUIRED",
                "--save-plan requires a target project (--save-project, --project-name, or save_to_project_id / expected_project_id in --spec).",
            )

        with _pipeline_output_dir(args.out_dir) as written:
            writes_project = bool(args.save_project or args.project_name or inferred_spec_pid)
            pipeline_store = Store(root) if writes_project or (root / "workspace.sqlite3").exists() else None
            if pipeline_store is not None:
                pipeline_store.initialize()
            transaction = pipeline_store.atomic_write() if pipeline_store is not None and writes_project else nullcontext()
            with transaction:
                _, target_pid = _resolve_target_project(root, args.save_project, args.project_name, store=pipeline_store)
                if target_pid is not None:
                    experiment_plans.require_pipeline_save_project(pipe_spec, target_pid)
                    pipe_spec["save_to_project_id"] = target_pid

                plan_pid = str(target_pid or inferred_spec_pid)
                if want_save_plan:
                    assert pipeline_store is not None
                    experiment_plans.require_pipeline_save_project(pipe_spec, plan_pid)
                    with pipeline_store.tx() as db:
                        ensure_active_project(db, plan_pid)
                result = pipelines.run_pipeline_by_name(args.workflow, pipe_spec, store=pipeline_store)
                if want_save_plan:
                    assert pipeline_store is not None
                    saved_plan = experiment_plans.save_pipeline_result_as_plan(
                        pipeline_store, plan_pid, result, title=args.save_plan_title, created_by="ai_cli",
                    )
                    result["saved_plan"] = {
                        "plan_id": saved_plan["plan_id"],
                        "project_id": saved_plan["project_id"],
                        "title": saved_plan["title"],
                        "plan_sha256": saved_plan["plan_sha256"],
                    }
                if args.out_dir is not None:
                    _export_pipeline_result(result, args.workflow, args.out_dir, written)
        return result

    if cmd == "plan":
        from . import experiment_plans

        if args.action == "actions":
            return {
                "schema": experiment_plans.RECIPE_SCHEMA,
                "actions": list(experiment_plans.SUPPORTED_RECIPE_ACTIONS),
                "export_formats": [
                    "html", "markdown", "json", "oligos_csv", "reagents_csv",
                    "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip",
                ],
            }
        if args.action in {"list", "get", "export", "delete", "todo-toggle", "todo-add"}:
            if not args.project:
                raise ValueError(f"plan {args.action} requires --project <PROJECT_ID>")
            store = Store(root)
            store.initialize()
            if args.action == "list":
                return experiment_plans.list_plans(store, args.project)
            if not args.plan_id:
                raise ValueError(f"plan {args.action} requires --plan-id <PLAN_ID>")
            if args.action == "get":
                return experiment_plans.get_plan(store, args.project, args.plan_id)
            if args.action == "delete":
                return experiment_plans.delete_plan(store, args.project, args.plan_id)
            if args.action == "todo-toggle":
                if not args.todo_id:
                    raise ValueError("plan todo-toggle requires --todo-id <TODO_ID>")
                done_val: bool | None = True if args.done else (None if (args.evidence_run_id or args.unlink_evidence) else False)
                return experiment_plans.toggle_plan_todo(
                    store,
                    args.project,
                    args.plan_id,
                    args.todo_id,
                    done_val,
                    linked_evidence_run_id=args.evidence_run_id,
                    clear_evidence_link=bool(args.unlink_evidence),
                )
            if args.action == "todo-add":
                if not args.title:
                    raise ValueError("plan todo-add requires --title <TASK_TITLE>")
                return experiment_plans.add_plan_todo(
                    store,
                    args.project,
                    args.plan_id,
                    experiment_plans.TodoAddInput(title=args.title, detail=args.detail, phase=args.phase, badge=args.badge),
                )
            payload, media_type, suggested = experiment_plans.export_plan_bytes(store, args.project, args.plan_id, args.format)
            if args.out is not None:
                if args.overwrite:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    args.out.write_bytes(payload)
                else:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    _write_new(args.out, payload)
                return {
                    "exported": True,
                    "plan_id": args.plan_id,
                    "project_id": args.project,
                    "format": args.format,
                    "media_type": media_type,
                    "suggested_filename": suggested,
                    "output": str(args.out),
                    "size_bytes": len(payload),
                    "sha256": sha256(payload),
                }
            if args.format == "zip":
                return {
                    "plan_id": args.plan_id,
                    "project_id": args.project,
                    "format": "zip",
                    "media_type": media_type,
                    "suggested_filename": suggested,
                    "size_bytes": len(payload),
                    "sha256": sha256(payload),
                    "base64_data": base64.b64encode(payload).decode("ascii"),
                }
            return {
                "plan_id": args.plan_id,
                "project_id": args.project,
                "format": args.format,
                "media_type": media_type,
                "suggested_filename": suggested,
                "size_bytes": len(payload),
                "sha256": sha256(payload),
                "text": payload.decode("utf-8"),
            }

        # F04/F08: Validate plan inputs BEFORE creating any project, and roll back newly-created empty project on failure.
        if not args.project and not args.project_name:
            raise ValueError(f"plan {args.action} requires --project <PROJECT_ID> or --project-name <NAME>")

        if args.action == "from-pipeline":
            if not args.pipeline:
                raise ValueError("plan from-pipeline requires --pipeline")
            p_params = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig")) if args.spec is not None else {}
            pf_body = experiment_plans.PlanFromPipelineInput.model_validate({
                "pipeline": args.pipeline,
                "params": p_params,
                **({"title": args.title} if args.title else {}),
                **({"objective": args.objective} if args.objective else {}),
                "created_by": args.created_by,
                **({"tags": args.tag} if args.tag else {}),
                **({"notes": args.notes} if args.notes else {}),
            })
            created_new = bool(args.project_name and not args.project)
            target_store, target_pid = _resolve_target_project(root, args.project, args.project_name)
            assert target_store is not None and target_pid is not None
            try:
                return experiment_plans.create_plan_from_pipeline(target_store, target_pid, pf_body)
            except Exception:
                if created_new:
                    _delete_orphan_project(target_store, target_pid)
                raise

        if args.spec is None:
            raise ValueError(f"plan {args.action} requires --spec FILE.json")
        spec_doc = json.loads(read_bounded(args.spec, 8 * 1024 * 1024).decode("utf-8-sig"))
        if args.title:
            spec_doc["title"] = args.title
        if args.objective:
            spec_doc["objective"] = args.objective
        if args.notes:
            spec_doc["notes"] = args.notes
        if args.tag:
            spec_doc["tags"] = [*list(spec_doc.get("tags") or []), *args.tag]
        spec_doc.setdefault("created_by", args.created_by)
        if args.action == "create":
            create_model = experiment_plans.PlanCreateInput.model_validate(spec_doc)
            created_new = bool(args.project_name and not args.project)
            target_store, target_pid = _resolve_target_project(root, args.project, args.project_name)
            assert target_store is not None and target_pid is not None
            try:
                return experiment_plans.create_plan(target_store, target_pid, create_model)
            except Exception:
                if created_new:
                    _delete_orphan_project(target_store, target_pid)
                raise
        compose_model = experiment_plans.PlanComposeInput.model_validate(spec_doc)
        created_new = bool(args.project_name and not args.project)
        target_store, target_pid = _resolve_target_project(root, args.project, args.project_name)
        assert target_store is not None and target_pid is not None
        try:
            return experiment_plans.compose_plan(target_store, target_pid, compose_model)
        except Exception:
            if created_new:
                _delete_orphan_project(target_store, target_pid)
            raise

    if cmd == "primer-pairs":
        if args.action == "save":
            target_store, target_pid = _resolve_target_project(root, args.project, args.project_name)
            if target_store is None or target_pid is None:
                raise ValueError("primer-pairs save requires --project or --project-name")
            if not args.name or not args.forward or not args.reverse:
                raise ValueError("primer-pairs save requires --name, --forward, and --reverse")
            cp_body = primer_library.CustomPairInput.model_validate({
                "name": args.name,
                "forward": args.forward,
                "reverse": args.reverse,
                **({"probe": args.probe} if args.probe else {}),
                **({"sequence_id": args.sequence_id} if args.sequence_id else {}),
                **({"revision": args.revision} if args.revision is not None else {}),
                "tags": list(args.tag or []),
                "notes": args.notes,
            })
            return primer_library.create_custom_pair(target_store, target_pid, cp_body)
        if not args.project:
            raise ValueError(f"primer-pairs {args.action} requires --project <PROJECT_ID>")
        store = Store(root)
        store.initialize()
        if args.action == "list":
            return primer_library.list_project_pairs(
                store,
                args.project,
                name=args.name,
                tag=args.tag[0] if args.tag else None,
            )
        csv_bytes = primer_library.build_primer_order_csv(store, args.project)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            _write_new(args.out, csv_bytes)
            return {"project_id": args.project, "output": str(args.out), "size_bytes": len(csv_bytes), "sha256": sha256(csv_bytes)}
        return {"project_id": args.project, "size_bytes": len(csv_bytes), "sha256": sha256(csv_bytes), "csv": csv_bytes.decode("utf-8")}

    if cmd == "sanger-trace":
        from . import sanger

        raw = read_bounded(args.ab1, sanger.MAX_FILE)
        trace = sanger.parse_trace(
            raw,
            secondary_peak_ratio=args.secondary_peak_ratio,
            min_primary_height=args.min_primary_height,
        )
        out: dict = {
            **({k: v for k, v in trace.items() if k != "channels"} if not args.include_channels else trace),
            "validation": "not_assessed",
        }
        if args.project and args.sequence_id:
            store = Store(root)
            store.initialize()
            with store.tx() as db:
                ref = get_revision(db, args.sequence_id, args.revision, args.project)
            align_body = sanger.AlignmentInput(
                project_id=args.project,
                sequence_id=args.sequence_id,
                revision=ref["revision"],
                start=args.start,
                end=args.end,
                read=trace["base_calls"],
                orientation=args.orientation,
                phred=trace["phred"],
            )
            out["alignment"] = sanger.align_read(ref, align_body)
        return out

    if cmd == "qpcr-analyze":
        from . import qpcr_experiment

        raw = read_bounded(args.spec, 4 * 1024 * 1024)
        obj = json.loads(raw.decode("utf-8-sig"))
        model = qpcr_experiment.QpcrExperiment.model_validate(obj)
        res = qpcr_experiment.analyze_experiment(model)
        res["source_sha256"] = sha256(raw)
        return res

    if cmd == "environment":
        import platform
        import sqlite3
        import sys

        from . import __version__, msa

        store = Store(root)
        store.initialize()
        if args.set_blast_dir:
            references.save_blast_bin_dir(store, args.set_blast_dir)
        elif args.clear_blast_dir:
            references.save_blast_bin_dir(store, None)
        return {
            "openmollab_version": __version__,
            "data_dir": str(root),
            "python_version": platform.python_version(),
            "python_executable": sys.executable,
            "sqlite_version": sqlite3.sqlite_version,
            "engines": engines.capabilities(),
            "blast": references.capability(store=store),
            "msa": msa.capability(),
            "network": False,
        }

    raise ApiError(404, "UNKNOWN_COMMAND", f"Unsupported design command: {cmd}")
