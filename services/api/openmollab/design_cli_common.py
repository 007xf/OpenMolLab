"""Shared helpers, template resolution, and directory export writers for ``design_cli`` (Layer 4)."""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import re
from collections.abc import Callable
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Literal

from . import engines
from .local_cli import read_bounded
from .sequence_models import ImportInput, Source
from .sequences import (
    ensure_project,
    get_revision,
    parse_records,
)
from .storage import ApiError, Store, now, spreadsheet_cell, uid

SCHEMA = "openmollab.design-cli/v1"
MAX_TEXT_FILE = 4 * 1024 * 1024


def write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
    except BaseException:
        with suppress(OSError):
            path.unlink()
        raise


def parse_span(text: str) -> engines.Segment:
    m = re.fullmatch(r"\s*(\d+)\s*[:,-]\s*(\d+)\s*", text)
    if not m:
        raise ValueError(f"Invalid interval '{text}'; use START:END (0-based half-open)")
    return engines.Segment(start=int(m.group(1)), end=int(m.group(2)))


def read_import_from_args(args) -> tuple[ImportInput, bytes]:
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


def load_template(root: Path, args) -> dict:
    if getattr(args, "sequence_id", None):
        if not args.project:
            raise ValueError("--sequence-id requires --project")
        store = Store(root)
        with store.tx() as db:
            rec = get_revision(db, args.sequence_id, args.revision, args.project)
        if args.topology:
            rec = {**rec, "topology": args.topology}
        return rec
    body, _ = read_import_from_args(args)
    records = parse_records(body)
    if len(records) != 1:
        raise ValueError(f"Expected 1 sequence record, found {len(records)}")
    return records[0]


def resolve_target_project(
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


def delete_orphan_project(store: Store | None, project_id: str | None) -> None:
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


def preflight_new_out_dir(out_dir: Path | None) -> None:
    if out_dir is not None and out_dir.exists():
        raise ApiError(409, "OUTPUT_EXISTS", f"Output directory already exists: {out_dir}")


def preflight_new_out_file(out_file: Path | None, *, overwrite: bool = False) -> None:
    if out_file is not None and not overwrite and out_file.exists():
        raise ApiError(409, "OUTPUT_EXISTS", f"Output file already exists: {out_file}")


@contextmanager
def pipeline_output_dir(out_dir: Path | None):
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


def export_pipeline_result(
    result: dict,
    workflow: str,
    out_dir: Path,
    written: list[Path],
    *,
    file_writer: Callable[[Path, bytes], None] | None = None,
) -> None:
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
    writer = file_writer or write_new
    for name, payload in files.items():
        path = out_dir / name
        writer(path, payload)
        written.append(path)
    result["exported"] = {"out_dir": str(out_dir), "files": list(files)}


def parse_parts_arg(items: list[str] | None, spec_path: Path | None, project_id: str | None = None, *, protein: bool = False) -> list[dict]:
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


def parse_fastq(text: str) -> tuple[str, list[int]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 4 or not lines[0].startswith("@") or not lines[2].startswith("+"):
        raise ValueError("Invalid FASTQ file (expected 4-line record)")
    seq = lines[1].upper()
    qual_str = lines[3]
    if len(seq) != len(qual_str):
        raise ValueError("FASTQ sequence and quality string lengths disagree")
    phred = [max(0, min(93, ord(ch) - 33)) for ch in qual_str]
    return seq, phred


def parse_sanger_read_arg(raw: str) -> dict:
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
            seq, phred = parse_fastq(text)
            return {"name": name.strip(), "read": seq, "phred": phred}
        fmt: Literal["raw", "fasta", "genbank"] = (
            "genbank" if text.lstrip().startswith("LOCUS ") else "fasta" if text.lstrip().startswith(">") else "raw"
        )
        rec = parse_records(ImportInput(format=fmt, text=text))[0]
        return {"name": name.strip(), "read": rec["sequence"]}
    return {"name": name.strip(), "read": val}


def export_primer_dir(out_dir: Path, result: dict) -> dict:
    out_dir.mkdir(mode=0o700)
    write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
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
    write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
    write_new(out_dir / "primers.fasta", "".join(fasta_lines).encode())
    write_new(out_dir / "REPORT.md", ("\n".join(md_lines) + "\n").encode())
    return {"out_dir": str(out_dir), "files": ["REPORT.md", "result.json", "primers.csv", "primers.fasta"]}


def export_construct_dir(out_dir: Path, title: str, result: dict, seq_key: str) -> dict:
    out_dir.mkdir(mode=0o700)
    write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    seq = result.get(seq_key, "")
    files = ["result.json"]
    if seq:
        write_new(out_dir / "construct.fasta", f">{title}\n{seq}\n".encode())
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
        write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
        write_new(out_dir / "REPORT.md", ("\n".join(md) + "\n").encode())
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
        write_new(out_dir / "primers.csv", csv_buf.getvalue().encode())
        write_new(out_dir / "REPORT.md", ("\n".join(md) + "\n").encode())
        files.extend(["primers.csv", "REPORT.md"])
    return {"out_dir": str(out_dir), "files": files}


def export_protocol_dir(out_dir: Path, title: str, result: dict, md_lines: list[str], extra_files: dict[str, bytes] | None = None) -> dict:
    out_dir.mkdir(mode=0o700)
    write_new(out_dir / "result.json", (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())
    write_new(out_dir / "REPORT.md", ("\n".join(md_lines) + "\n").encode())
    files = ["REPORT.md", "result.json"]
    for fname, payload in (extra_files or {}).items():
        write_new(out_dir / fname, payload)
        files.append(fname)
    return {"out_dir": str(out_dir), "title": title, "files": files}
