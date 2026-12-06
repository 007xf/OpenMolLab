"""Molecular design, primer workflows, cloning, and wet-lab CLI commands (Layer 4)."""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from . import (
    cloning,
    codon_opt,
    constructs,
    engines,
    orfs_restriction,
    primer_library,
    thermo,
)
from .design_cli_common import (
    MAX_TEXT_FILE,
    export_construct_dir,
    export_primer_dir,
    export_protocol_dir,
    load_template,
    parse_parts_arg,
    parse_span,
    preflight_new_out_dir,
    resolve_target_project,
)
from .local_cli import read_bounded
from .storage import ApiError, Store
from .worker import run_engine


def dispatch_molecular(cmd: str, root: Path, args: Any) -> dict[str, Any] | None:
    if cmd == "restriction-cloning":
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
        if args.spec is not None:
            spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
            if target_pid is not None:
                spec["save_to_project_id"] = target_pid
            rc_body = cloning.RestrictionCloningInput.model_validate(spec)
            read_store = target_store or (Store(root) if (root / "workspace.sqlite3").exists() else None)
        else:
            if not args.vector or not args.insert:
                raise ValueError("Provide --spec FILE.json or both --vector and --insert.")
            parts = parse_parts_arg([args.vector, args.insert], None, project_id=args.project or args.save_project)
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
                span = parse_span(args.mcs)
                req["mcs_start"] = span.start
                req["mcs_end"] = span.end
            if args.vector_cds:
                span = parse_span(args.vector_cds)
                req["vector_cds_start"] = span.start
                req["vector_cds_end"] = span.end
            rc_body = cloning.RestrictionCloningInput.model_validate(req)
            read_store = target_store or (Store(root) if any("project_id" in pt for pt in parts) else None)
        result = cloning.design_restriction_cloning(rc_body, store=read_store)
        if args.out_dir:
            result["exported"] = export_construct_dir(args.out_dir, args.construct_name or "restriction_construct", result, "construct_sequence")
        return result
    if cmd == "protein-props":
        if args.protein is not None:
            prot_body = orfs_restriction.ProteinPropertiesInput(protein_sequence=args.protein, ph=args.ph, name=args.name)
            return orfs_restriction.analyze_protein_from_input(prot_body)
        rec = load_template(root, args)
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

        rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(
                args.out_dir, "tiled_multiplex", result, md,
                extra_files={"primers.csv": result["order_csv"].encode("utf-8")},
            )
        return result
    if cmd == "design-primers":
        rec = load_template(root, args)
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
            p_dict["target"] = {"segments": [parse_span(s).model_dump() for s in args.target], "strand": 1}
        if args.include:
            p_dict["included_region"] = parse_span(args.include).model_dump()
        if args.exclude:
            p_dict["excluded_segments"] = [parse_span(s).model_dump() for s in args.exclude]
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

        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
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
            result["exported"] = export_primer_dir(args.out_dir, result)
        return result
    if cmd == "pcr":
        rec = load_template(root, args)
        return engines.simulate_pcr(
            rec["sequence"], args.forward, args.reverse,
            topology=rec.get("topology", "linear"), subject=rec.get("name", "template"),
            product_min=args.product_min, product_max=args.product_max,
            max_mismatches=args.max_mismatches, three_prime_exact=args.three_prime_exact,
        )
    if cmd == "orfs":
        rec = load_template(root, args)
        return orfs_restriction.find_orfs_in_sequence(
            rec["sequence"], topology=rec.get("topology", "linear"),
            min_aa=args.min_aa, genetic_code=args.genetic_code,
            start_codons=args.start_codons, include_nested=args.nested,
        )
    if cmd == "restriction":
        rec = load_template(root, args)
        enzymes = [e.strip() for item in args.enzymes for e in item.split(",") if e.strip()] if args.enzymes else None
        digest = [e.strip() for item in (args.digest or []) for e in item.split(",") if e.strip()]
        return orfs_restriction.analyze_restriction(
            rec["sequence"], topology=rec.get("topology", "linear"),
            enzymes=enzymes, unique_only=args.unique, type_iis_only=args.type_iis,
            min_recognition_length=args.min_site_len, overhang=args.overhang,
            digest_enzymes=digest,
        )
    if cmd == "gibson":
        parts = parse_parts_arg(args.part, args.spec, project_id=args.project or args.save_project)
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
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
            result["exported"] = export_construct_dir(args.out_dir, args.construct_name or "gibson_construct", result, "construct_sequence")
        return result
    if cmd == "golden-gate":
        parts = parse_parts_arg(args.part, args.spec, project_id=args.project or args.save_project)
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
        read_store = target_store or (Store(root) if any("project_id" in pt for pt in parts) else None)
        gg_body = cloning.GoldenGateInput.model_validate({
            "enzyme": args.enzyme, "parts": parts, "circular": not args.linear, "mode": args.mode,
            **({"overhangs": args.overhangs} if args.overhangs else {}),
            "target_anneal_tm_c": args.tm, "save_to_project_id": target_pid,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        })
        result = cloning.design_golden_gate(gg_body, store=read_store)
        if args.out_dir:
            result["exported"] = export_construct_dir(args.out_dir, args.construct_name or f"gg_{args.enzyme}", result, "construct_sequence")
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
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
        cds_kwargs: dict = {}
        if args.cds:
            span = parse_span(args.cds)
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
            rec = load_template(root, args)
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
            result["exported"] = export_construct_dir(args.out_dir, args.construct_name or "mutant_construct", result, "mutant_sequence")
        return result
    if cmd == "codon-optimize":
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
        co_body = codon_opt.CodonOptimizeInput.model_validate({
            **({"protein_sequence": args.protein} if args.protein else {"dna_cds": args.dna_cds}),
            "host": args.host, "avoid_enzymes": args.avoid_enzyme, "avoid_motifs": args.avoid_motif,
            "solver": getattr(args, "solver", "dp_sa"), "seed": getattr(args, "seed", 42),
            "include_stop": args.include_stop, "save_to_project_id": target_pid,
            **({"construct_name": args.construct_name} if args.construct_name else {}),
        })
        result = codon_opt.optimize_codons(co_body, store=target_store)
        if args.out_dir:
            result["exported"] = export_construct_dir(args.out_dir, args.construct_name or f"codonopt_{args.host}", result, "dna_sequence")
        return result
    if cmd == "synthesis-check":
        rec = load_template(root, args)
        return codon_opt.check_synthesis_complexity(rec["sequence"], window_bp=args.window_bp)
    if cmd == "crispr":
        from . import crispr

        rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(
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
            result["exported"] = export_protocol_dir(args.out_dir, "pcr_mix", result, md)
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
            result["exported"] = export_protocol_dir(args.out_dir, "assembly_mix", result, md)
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
            result["exported"] = export_protocol_dir(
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
                    for item in parse_parts_arg(args.seq, None, project_id=args.project, protein=args.molecule_type == "protein")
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
            result["exported"] = export_protocol_dir(args.out_dir, "msa", result, md, files)
        return result
    if cmd == "template-structure":
        from . import primer_workflows

        rec = load_template(root, args)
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
                for item in parse_parts_arg(args.seq, None, project_id=args.project)
            ]
        else:
            raise ValueError("Provide --iupac, --protein, --spec, or at least two --seq entries")
        opt_store = Store(root) if (root / "workspace.sqlite3").exists() else None
        return primer_workflows.design_degenerate_primers(
            primer_workflows.DegeneratePrimerInput.model_validate(deg_payload), store=opt_store,
        )
    if cmd == "primer-walking":
        from . import primer_workflows

        rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(
                args.out_dir, "primer_walking", result, md,
                extra_files={"walking_primers.csv": result["order_csv"].encode("utf-8")},
            )
        return result
    if cmd == "nested-pcr":
        from . import primer_workflows

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(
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
    if cmd == "universal-primers":
        from . import presets

        has_seq = any(
            getattr(args, attr, None) is not None
            for attr in ("sequence", "fasta", "genbank", "embl", "snapgene", "gff3", "sequence_id")
        )
        if not args.match and not has_seq:
            return presets.api_list_universal_primers()
        rec = load_template(root, args)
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
                for item in parse_parts_arg(args.isoform, None, project_id=args.project)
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
            result["exported"] = export_protocol_dir(args.out_dir, "isoform_rt_pcr", result, md)
        return result
    if cmd == "cpg-islands":
        from . import epigenetics

        rec = load_template(root, args)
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

        rec = load_template(root, args)
        roi = parse_span(args.target) if args.target else None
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
            result["exported"] = export_protocol_dir(args.out_dir, f"bisulfite_{result['mode']}", result, md)
        return result
    if cmd == "lamp-primers":
        from . import isothermal

        rec = load_template(root, args)
        roi = parse_span(args.target) if args.target else None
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
            result["exported"] = export_protocol_dir(args.out_dir, "lamp_primers", result, md)
        return result
    if cmd == "rpa-primers":
        from . import isothermal

        rec = load_template(root, args)
        roi = parse_span(args.target) if args.target else None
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
            result["exported"] = export_protocol_dir(args.out_dir, "rpa_primers", result, md)
        return result
    if cmd == "rna-initiation":
        from . import rna_regulation

        rec = load_template(root, args)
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

        rec = load_template(root, args)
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
            result["exported"] = export_protocol_dir(args.out_dir, "ivt_mrna_qc", result, md)
        return result
    if cmd == "sirna-design":
        from . import rna_regulation

        rec = load_template(root, args)
        roi = parse_span(args.target) if args.target else None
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
            result["exported"] = export_protocol_dir(args.out_dir, "sirna_shrna", result, md)
        return result
    if cmd == "gel-size":
        from . import gel_sizing

        if args.ladders:
            return gel_sizing.list_gel_ladders()
        preflight_new_out_dir(args.out_dir)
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
            result["exported"] = export_protocol_dir(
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
    if cmd == "compose":
        spec = json.loads(read_bounded(args.spec, MAX_TEXT_FILE))
        target_store, target_pid = resolve_target_project(root, args.save_project, args.project_name)
        if target_pid is not None:
            spec["save_to_project_id"] = target_pid
        comp_body = constructs.ComposeInput.model_validate(spec)
        result = constructs.compose_construct(comp_body, store=target_store or (Store(root) if (root / "workspace.sqlite3").exists() else None))
        if args.out_dir:
            result["exported"] = export_construct_dir(args.out_dir, comp_body.name, result, "sequence")
        return result
    return None
