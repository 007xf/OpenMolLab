"""Measured assay and sequencing verification CLI commands (Layer 4)."""
from __future__ import annotations

import base64
import csv
import io
import json
from pathlib import Path
from typing import Any

from .design_cli_common import (
    MAX_TEXT_FILE,
    export_protocol_dir,
    load_template,
    parse_sanger_read_arg,
)
from .local_cli import read_bounded
from .sequences import get_revision
from .storage import Store, sha256


def dispatch_evidence(cmd: str, root: Path, args: Any) -> dict[str, Any] | None:
    if cmd == "sanger-assemble":
        from . import sanger

        rec = load_template(root, args)
        rec_full = {"project_id": rec.get("project_id") or "cli", "id": rec.get("id") or "cli", "revision": rec.get("revision") or 1, **rec}
        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            reads = spec.get("reads") if isinstance(spec, dict) else spec
        else:
            if not args.read:
                raise ValueError("Provide --spec FILE.json or at least one --read NAME=PATH_OR_DNA")
            reads = [parse_sanger_read_arg(r) for r in args.read]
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
            result["exported"] = export_protocol_dir(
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
            reads = [parse_sanger_read_arg(r) for r in args.read]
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
            result["exported"] = export_protocol_dir(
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
            result["exported"] = export_protocol_dir(args.out_dir, "melt_curves", result, md)
        return result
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
            rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(args.out_dir, "whole_plasmid_verify", result, md)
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
    return None
