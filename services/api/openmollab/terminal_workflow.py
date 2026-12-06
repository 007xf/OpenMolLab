"""A headless owner-authorized workflow for existing measurement files."""
import hmac
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import contextmanager, suppress
from pathlib import Path

from .conversion_cli import (
    MAX_SOURCE,
    build_package,
    measurement,
    preview_conversion,
    prompt_for,
    write_new,
)
from .local_cli import LocalClient, read_bounded
from .storage import canonical, load_strict_json, sha256

SCHEMA = "openmollab.terminal-workflow/v1"
DIGEST_HEADER = "X-OpenMolLab-Lab-Import-SHA256"
ALLOW_DUPLICATE_HEADER = "X-OpenMolLab-Allow-Duplicate"
MAX_ZIP = 6 * 1024 * 1024
PORTABLE_PACKAGE_LIMIT_BYTES = 6 * 1024 * 1024


def _is_rdml_payload(suffix: str, raw: bytes) -> bool:
    """Detect RDML containers across .rdml, .rdm, uncompressed RDML .xml, and single-XML RDML .zip archives."""
    if suffix in {".rdml", ".rdm"}:
        return True
    if suffix == ".xml":
        head = raw[:4096].decode("utf-8-sig", errors="ignore")
        return "<rdml" in head and "rdml.org" in head
    if suffix == ".zip" and raw.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                infos = zf.infolist()
                if len(infos) == 1 and infos[0].orig_filename.lower().endswith(".xml") and infos[0].file_size <= 8 * 1024 * 1024:
                    with zf.open(infos[0]) as stream:
                        head = stream.read(4096).decode("utf-8-sig", errors="ignore")
                    return "<rdml" in head and "rdml.org" in head
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
            return False
    return False


def _detect_unsupported_modality(source: Path, raw: bytes) -> tuple[str, str, str] | None:
    """Detect clearly non-qPCR domain files so we never emit a misleading qPCR conversion prompt (T05/T40)."""
    name_low = source.name.lower()
    suffix = source.suffix.lower()

    img_exts = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif", ".heic"}
    img_magic = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"BM", b"GIF8")
    if suffix in img_exts or any(raw.startswith(m) for m in img_magic):
        return (
            "image_or_gel_photo",
            "Raw image files (gel photos / microscopy) are not qPCR or Sanger measurement tables.",
            "Use `gel-image` for gel lane and band recognition, or `gel-size --spec coordinates.json` for measured coordinates.",
        )

    if name_low.endswith((".fastq", ".fq", ".fastq.gz", ".fq.gz")):
        return (
            "sequencing_fastq",
            "Short/long-read FASTQ sequencing archives are not qPCR tables.",
            "Use `fastq-qc` for read QC or `verify-plasmid` for whole-plasmid consensus verification.",
        )

    if name_low.endswith((".mtx", ".mtx.gz", ".h5ad", ".loom")):
        return (
            "single_cell_matrix",
            "Single-cell expression matrices (Matrix Market / AnnData / Loom) are outside OpenMolLab's qPCR/Sanger measurement workflow.",
            "Use `single-cell-qc` for Matrix Market or 10x MEX counts. AnnData and Loom need a local count-matrix export.",
        )

    if name_low.endswith((".bam", ".sam", ".cram", ".vcf", ".vcf.gz", ".bcf", ".bed")):
        return (
            "ngs_alignment_or_variant",
            "NGS alignment/variant files (BAM/SAM/VCF/BED) are outside this measurement workflow.",
            "Use a dedicated NGS alignment/variant-calling pipeline; OpenMolLab supports qPCR, Sanger AB1, and plasmid consensus verification.",
        )

    # Sniff first 4 KiB of text files for MatrixMarket, FASTQ, FACS/single-cell metadata, or ELISA absorbance tables
    sample_text = raw[:4096].decode("utf-8-sig", errors="ignore")
    lines = [ln.strip() for ln in sample_text.splitlines() if ln.strip()]
    if lines:
        first_line = lines[0]
        if first_line.startswith("%%MatrixMarket"):
            return (
                "single_cell_matrix",
                "Matrix Market sparse matrix header detected; single-cell matrices are not supported by the qPCR/Sanger workflow.",
                "Use `single-cell-qc` for supported Matrix Market count matrices.",
            )
        if len(lines) >= 4 and first_line.startswith("@") and lines[2].startswith("+") and re.fullmatch(r"[ACGTNacgtn]+", lines[1]):
            return (
                "sequencing_fastq",
                "FASTQ sequencing reads detected; FASTQ files are not qPCR tables.",
                "Use `fastq-qc` for read QC or `verify-plasmid` for whole-plasmid consensus verification.",
            )
        if suffix in {".csv", ".tsv", ".txt"}:
            header_low = first_line.lower()
            cols = [c.strip().strip('"').strip("'") for c in re.split(r"[,;\t]+", header_low)]
            has_qpcr_col = any(
                c in {"cq", "ct", "cp", "cycle", "amplification", "target_cq", "cq_value", "ct_value"}
                or c.startswith(("cq_", "ct_", "cp_"))
                for c in cols
            )
            if not has_qpcr_col:
                facs_markers = {
                    "plate.barcode", "cell_ontology_class", "subtissue", "mouse.id",
                    "facs_selection", "gating", "cell_barcode", "umi_count", "seurat_clusters",
                }
                if any(m in cols or m in header_low for m in facs_markers):
                    return (
                        "single_cell_or_facs_metadata",
                        "FACS / single-cell metadata table detected (no qPCR Cq/Ct column present).",
                        "OpenMolLab does not run single-cell or FACS gating analysis; use a dedicated single-cell/flow-cytometry pipeline.",
                    )
                elisa_markers = {
                    "od450", "od_450", "od570", "od_570", "od450_570", "absorbance",
                    "elisa", "wavelength_nm", "blank_od", "std_conc_pg_ml", "od_corrected",
                }
                if any(m in cols or m in header_low for m in elisa_markers):
                    return (
                        "elisa_or_plate_reader_absorbance",
                        "ELISA / plate-reader optical-density table detected (no qPCR Cq/Ct column present).",
                        "Use openmollab-local elisa with a mapped OD450 CSV for 4PL calibration and optional project evidence archiving.",
                    )
    return None


def _safe_zip_member_name(name: str, fallback_ext: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip(". ")
    if not cleaned or not cleaned.lower().endswith(fallback_ext):
        cleaned = f"source{fallback_ext}"
    if len(cleaned) > 120:
        return cleaned[:120 - len(fallback_ext)] + fallback_ext
    return cleaned


def _build_mapped_instrument_zip(filename: str, raw_source: bytes, mapping: dict) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(filename, raw_source)
        z.writestr(
            "manifest.json",
            canonical({
                "schema_version": 1,
                "files": [{"filename": filename, "label": filename, "mapping": mapping}],
            }),
        )
    return output.getvalue()


def _summarize_plate_qc(analyses: list[dict]) -> str:
    if not analyses:
        return "not_applicable"
    from . import qpcr_experiment

    return "failed" if any(qpcr_experiment.plate_qc_anomalies(analysis) for analysis in analyses) else "ok"


def _summarize_quantification_stage(analyses: list[dict]) -> str:
    comparisons = [
        comparison
        for analysis in analyses
        for comparison in analysis.get("comparisons", ())
        if comparison.get("sample_id") != comparison.get(
            "calibrator_sample_id", analysis.get("parameters", {}).get("calibrator_sample_id")
        )
    ]
    if not comparisons:
        return "not_applicable"
    quantified = sum(comparison.get("fold_change") is not None for comparison in comparisons)
    if quantified == 0:
        return "blocked"
    if quantified < len(comparisons):
        return "partial"
    return "ok"


@contextmanager
def running_workspace(root):
    """Connect to the owner's service or launch a bounded, local headless sidecar."""
    root = root.expanduser().resolve()
    endpoint = root / "session-endpoint.json"
    token = root / "session-token"
    if endpoint.is_file() and token.is_file():
        active = LocalClient(root)
        try:
            active.request("GET", "/capabilities")
        except ValueError as error:
            if "Cannot reach" not in str(error):
                raise
        else:
            yield active
            return
    with tempfile.TemporaryFile() as log:
        flags = ["-I", "-B"] if sys.flags.isolated else ["-B"]
        child = subprocess.Popen([sys.executable, *flags, "-m", "openmollab.cli", "--data-dir", str(root),
                                  "serve", "--port", "0"], stdout=log, stderr=log,
                                 stdin=subprocess.DEVNULL, close_fds=True)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if child.poll() is not None:
                    raise ValueError("Cannot start the headless local service; check workspace ownership or start it separately.")
                log.seek(0)
                if b"OpenMolLab ready at" in log.read(8192):
                    break
                time.sleep(.1)
            else:
                raise ValueError("The local headless service did not become ready.")
            yield LocalClient(root)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


def flat_zip(name, payload):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, payload)
    return output.getvalue()


def contract():
    return {"schema": SCHEMA, "known_inputs": [".json qPCR", ".ab1 Sanger", ".zip laboratory batch",
                                               ".xlsx mapped qPCR", ".rdml/.rdm acquired qPCR"],
            "dedicated_inputs": {
                "fastq": {"cli": "fastq-qc", "mcp": "analyze_fastq_qc"},
                "fastq_alignment": {"cli": "fastq-align", "mcp": "align_fastq"},
                "rna_seq": {"cli": "rna-seq", "mcp": "analyze_rna_seq"},
                "rna_transcript_quant": {"cli": "rna-transcript-quant", "mcp": "quantify_rna_transcripts"},
                "rna_count_merge": {"cli": "rna-count-merge", "mcp": "merge_rna_counts"},
                "bulk_rna_de": {"cli": "bulk-rna-de", "mcp": "analyze_bulk_rna_de"},
                "single_cell_counts": {"cli": "single-cell-qc", "mcp": "analyze_single_cell_qc"},
                "single_cell_downstream": {"cli": "single-cell-analyze", "mcp": "analyze_single_cell_downstream"},
                "single_cell_expression": {"cli": "single-cell-expression", "mcp": "analyze_single_cell_expression"},
                "single_cell_umi": {"cli": "single-cell-umi", "mcp": "count_single_cell_umis"},
                "partitioned_rdml": {"cli": "dpcr", "mcp": "analyze_dpcr"},
                "gel_image": {"cli": "gel-image", "mcp": "analyze_gel_image"},
                "elisa_od450_csv": {"cli": "elisa", "mcp": "analyze_elisa"},
            },
            "required_flags": ["--out-dir NEW_DIRECTORY", "--project-name NAME or --project ID"],
            "unknown_input": {"status": "needs_conversion", "exit_code": 3,
                              "next": "Read conversion-prompt.md locally; stage honest qPCR JSON and rerun with "
                                      "--converted LOCAL_JSON --allow-ai-converted and a new --out-dir. "
                                      "Do not invent or upload data; if exact values cannot be read, report blocked."},
            "writes": "Only the named destination project and new output directory; no GUI or cloud connection.",
            "assessment": "Numbers are measured data summaries, not automated experimental conclusions."}


def options(sub):
    sub.add_parser("workflow-contract", help="Show the headless agent interface and recovery states.")
    p = sub.add_parser("workflow", help="Validate, analyze, archive and export already measured data with no GUI.")
    p.add_argument("source", type=Path)
    p.add_argument("--out-dir", type=Path, required=True)
    owner = p.add_mutually_exclusive_group(required=True)
    owner.add_argument("--project-name")
    owner.add_argument("--project")
    p.add_argument("--mapping", type=Path, help="Explicit column mapping or an RDML run selection.")
    p.add_argument("--converted", type=Path, help="Agent-prepared measured qPCR JSON for an unknown format.")
    p.add_argument("--allow-ai-converted", action="store_true", help="Pre-authorize archiving an unverified conversion.")
    p.add_argument("--expect-source-sha256", help="Required when resuming an AI conversion; use the initial source SHA.")
    p.add_argument("--new-batch", action="store_true",
                   help="Explicitly create a new independent archive batch even if identical measurements already exist in the project.")
    p.add_argument("--require-quantification", action="store_true",
                   help="Require complete non-calibrator relative quantification when importing qPCR data.")


def valid_project(project):
    if not re.fullmatch(r"[a-f0-9]{32}", project):
        raise ValueError("Invalid local project ID.")
    return project


def run(root, args):
    # F19: Preflight output directory before reading/starting workspace or writing anything.
    if args.out_dir.exists() or args.out_dir.is_symlink():
        raise ValueError(f"Output directory already exists: {args.out_dir}")
    if not args.out_dir.parent.is_dir():
        raise ValueError(f"Output directory parent must be an existing directory: {args.out_dir.parent}")
    raw = read_bounded(args.source, MAX_SOURCE)
    provenance = {"source_sha256": sha256(raw), "source_bytes": len(raw)}
    suffix = args.source.suffix.lower()
    mapped_instrument = False
    if args.converted:
        if not args.allow_ai_converted or not args.expect_source_sha256:
            raise ValueError("Resuming an agent conversion requires --allow-ai-converted and the initial source hash.")
        if not hmac.compare_digest(args.expect_source_sha256, provenance["source_sha256"]):
            raise ValueError("The original source changed after handoff.")
        # Binding to a new project's eventual ID is not required here: the destination is explicit
        # in this single invocation. Validate content, provenance and immutable artifact bytes.
        temp_id = valid_project(args.project) if args.project else "0" * 32
        checked, converted = preview_conversion(temp_id, args.source, args.converted)
        if checked["source_sha256"] != provenance["source_sha256"]:
            raise ValueError("The original source changed during validation.")
        provenance.update({k: checked[k] for k in ("converted_sha256", "measurement_sha256", "well_count")})
        provenance["conversion"] = "agent_converted_unverified_against_original"
        archive = build_package(converted, provenance["source_sha256"])
    else:
        if args.allow_ai_converted or args.expect_source_sha256:
            raise ValueError("Conversion flags require --converted.")
        if suffix == ".zip" and not _is_rdml_payload(suffix, raw):
            if len(raw) > MAX_ZIP:
                raise ValueError("Laboratory batch exceeds 6 MiB.")
            archive = raw
        elif suffix == ".ab1":
            archive = flat_zip("trace.ab1", raw)
        elif suffix == ".json":
            try:
                measurement(raw)
            except (ValueError, TypeError):
                archive = None
            else:
                archive = flat_zip("measurement.json", raw)
        elif suffix == ".xlsx" or _is_rdml_payload(suffix, raw):
            if args.mapping is None:
                return {"schema": SCHEMA, "status": "needs_mapping", **provenance,
                        "next": "Provide an explicit mapping for measured columns or approved RDML run/controls."}
            mapping = load_strict_json(read_bounded(args.mapping, 64 * 1024))
            if not isinstance(mapping, dict) or not mapping:
                raise ValueError("Instrument mapping must be a nonempty JSON object.")
            # Always archive the source with its mapping. Lab-import preflight checks the
            # bounded ZIP before any workspace write and produces the normalized measurement.
            member_ext = suffix if suffix in {".xlsx", ".xml"} else ".rdml"
            safe_name = _safe_zip_member_name(args.source.name, member_ext)
            archive = _build_mapped_instrument_zip(safe_name, raw, mapping)
            mapped_instrument = True
        else:
            unsupported = _detect_unsupported_modality(args.source, raw)
            if unsupported is not None:
                modality, reason, guidance = unsupported
                return {
                    "schema": SCHEMA,
                    **provenance,
                    "status": "unsupported_input_type",
                    "detected_modality": modality,
                    "reason": reason,
                    "supported_workflow_inputs": contract()["known_inputs"],
                    "next": guidance,
                }
            archive = None
    if archive is None:
        args.out_dir.mkdir(mode=0o700)
        prompt = prompt_for(args.source, digest=provenance["source_sha256"])
        write_new(args.out_dir / "conversion-prompt.md", prompt.encode())
        result = {"schema": SCHEMA, **provenance, "status": "needs_conversion", "prompt_file": "conversion-prompt.md",
                  "next": contract()["unknown_input"]["next"]}
        write_new(args.out_dir / "result.json", (canonical(result) + "\n").encode())
        return result

    if args.project:
        valid_project(args.project)
    # Validate archive and run size before creating a new project or writing any measurements.
    from .lab_import import prepare
    prepared = prepare(archive)
    if mapped_instrument:
        provenance["converter_provenance"] = json.loads(prepared[0].provenance_json)["converter_provenance"]
    if getattr(args, "require_quantification", False):
        preflight_analyses = [json.loads(entry.result_bytes)["analysis"] for entry in prepared if entry.preview.kind == "qpcr"]
        preflight_stage = _summarize_quantification_stage(preflight_analyses)
        if preflight_analyses and preflight_stage != "ok":
            raise ValueError(
                f"QUANTIFICATION_{preflight_stage.upper()}: --require-quantification was set, "
                "but non-calibrator relative quantification is unavailable or incomplete."
            )
    with running_workspace(root) as client:
        def value(method, path, body=None):
            return json.loads(client.request(method, path, body=body))
        # F19: Verify project exists and is writable (not archived) BEFORE creating args.out_dir!
        project = value("GET", "/projects/" + args.project) if args.project else None
        if project is not None and project.get("archived"):
            raise ValueError("PROJECT_ARCHIVED: Cannot import measurements into an archived project.")
        # Reserve the output before creating a project or committing the archive. Remove it on a failed import.
        args.out_dir.mkdir(mode=0o700)
        try:
            if project is None:
                project = value("POST", "/projects", canonical({"name": args.project_name}).encode())
            lab = "/projects/" + project["id"] + "/lab-import/"
            # The local preflight validated these immutable bytes. The service verifies the digest and
            # prepares them again at commit, even when running in an already-open workspace.
            commit_headers = {DIGEST_HEADER: sha256(archive)}
            if getattr(args, "new_batch", False):
                commit_headers[ALLOW_DUPLICATE_HEADER] = "1"
            imported = json.loads(client.request("POST", lab + "commit", body=archive, content_type="application/zip",
                                                headers=commit_headers))
        except Exception:
            with suppress(OSError):
                args.out_dir.rmdir()
            raise
        measurements = [value("GET", entry["detail_url"]) for entry in imported["runs"]]
        analyses = [entry["result"]["analysis"] for entry in measurements if entry["kind"] == "qpcr"]
        plate_stage = _summarize_plate_qc(analyses)
        quant_stage = _summarize_quantification_stage(analyses)
        text = ("# OpenMolLab measurement workflow\n\n"
                f"- Archived: {len(measurements)} acquired files "
                f"(created: {imported.get('created_count', len(measurements))}, reused: {imported.get('reused_count', 0)})\n"
                f"- Input SHA-256: {provenance['source_sha256']}\n"
                f"- Source format: {suffix if suffix in {'.json','.rdml','.rdm','.xlsx','.ab1','.zip'} else 'unknown'}\n"
                f"- Plate QC stage: {plate_stage}\n"
                f"- Quantification stage: {quant_stage}\n"
                "- Details, QC flags and provenance: result.json\n"
                "- This is a measurement summary, not an experimental verdict.\n")
        if args.converted:
            text += "- **Agent conversion: schema validated; source fidelity not independently verified.**\n"
        text += "\n## Measurement checks\n"
        for i, entry in enumerate(measurements, 1):
            analysis = entry["result"]["analysis"]
            label = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", entry["label"])[:150]
            text += f"\n### {i}. {label} ({entry['kind']})\n\n"
            if entry["kind"] == "qpcr":
                from . import qpcr_experiment

                groups = analysis.get("groups", [])
                flags = qpcr_experiment.plate_qc_anomalies(analysis)
                text += f"- {len(groups)} groups; {len(analysis.get('controls', []))} control groups.\n"
                if flags:
                    text += "- Flags: " + ", ".join(re.sub(r"[^A-Za-z0-9_:.-]", "_", str(flag)) for flag in flags[:15]) + "\n"
                text += "\n| Group | Detected / measured | Mean Cq |\n| --- | ---: | ---: |\n"
                for group in groups[:25]:
                    sample = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", str(group.get("sample_id", "")))[:80]
                    assay = re.sub(r"[^A-Za-z0-9_ .,·\u3400-\u9fff-]", "_", str(group.get("assay", "")))[:80]
                    average = group.get("mean_cq")
                    display = f"{average:.2f}" if isinstance(average, (int, float)) else "—"
                    text += f"| {sample} · {assay} | {group['detected_wells']} / {group['total_wells']} | {display} |\n"
                if len(groups) > 25:
                    text += "\nAdditional groups are in result.json.\n"
            else:
                text += f"- {len(analysis.get('base_calls', ''))} called bases; trace and quality values in result.json.\n"
        stage_statuses = {
            "intake": "ok",
            "plate_qc": plate_stage,
            "quantification": quant_stage,
            "archive": "ok",
            "report": "ok",
            "portable_package": "ok",
        }
        summary = {
            "schema": SCHEMA,
            "status": "completed",
            "project_id": project["id"],
            "archived_count": len(measurements),
            "created_count": imported.get("created_count", len(measurements)),
            "reused_count": imported.get("reused_count", 0),
            "result_file": "result.json",
            "report_file": "REPORT.md",
            "conversion": provenance.get("conversion"),
            "stage_statuses": stage_statuses,
        }
        if mapped_instrument:
            run = measurements[0]
            source = run["provenance"]
            summary["archived_source"] = {
                "sha256": source["source_sha256"], "size_bytes": source["source_size"],
                "artifact_url": run["artifacts"]["source"],
            }
            text += f"\n- Archived instrument original: {source['source_size']} bytes, SHA-256 {source['source_sha256']}\n"
        try:
            portable = client.request("GET", "/projects/" + project["id"] + "/sequence-package?include_archive=true")
            write_new(args.out_dir / "project.omlp", portable)
            summary["project_package"] = "project.omlp"
        except ValueError as error:
            err_msg = str(error)
            is_size = ("6 MiB" in err_msg) or ("413" in err_msg) or ("PROJECT_ARCHIVE_TOO_LARGE" in err_msg)
            stage_statuses["portable_package"] = "failed_size_limit" if is_size else "failed"
            summary["status"] = "completed_with_export_warnings"
            export_problem = "Portable .omlp archive exceeded its 6 MiB limit." if is_size else "Portable .omlp export failed."
            summary["package_status"] = {
                "status": "not_exported",
                "reason": "size_limit_exceeded" if is_size else "export_error",
                "message": err_msg,
                "portable_limit_bytes": PORTABLE_PACKAGE_LIMIT_BYTES,
                "recommended_fallback": (
                    f"{export_problem} Use full workspace backup "
                    "(`openmollab backup <DIR>` or `openmollab hot-backup --run`) for complete recovery."
                ),
            }
            text += f"\n## Portable package\n\n- Not exported. {summary['package_status']['recommended_fallback']}\n"
        write_new(args.out_dir / "REPORT.md", text.encode())
        result = {
            **summary,
            **provenance,
            "measurements": measurements,
            "interpretation": "Measurement QC summary, not an automatic experimental verdict."
        }
        write_new(args.out_dir / "result.json", (canonical(result) + "\n").encode())
        return summary
