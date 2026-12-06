"""Automated Pipeline 2: Site-Directed Mutagenesis -> Sequencing Verification (Layer 3)."""
from __future__ import annotations

import base64
import binascii
from typing import Any, Literal

from pydantic import Field, model_validator

from . import (
    cloning,
    evidence_runs,
    presets,
    primer_library,
    reports,
    sanger,
    sequences,
    thermo,
    wetlab,
    whole_plasmid,
)
from .bio import StrictModel
from .pipeline_common import (
    PIPELINE_SCHEMA,
    build_sequencing_verification_plan,
    ensure_active_project_if_set,
    primers_to_csv,
    render_pipeline_html,
    step_record,
)
from .sequence_models import Name
from .storage import ApiError, Store, sha256


class MutagenesisToVerifyInput(StrictModel):
    stage: Literal["design", "verify", "full"] = "full"

    # Stage A (Design) inputs
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    vector_preset_id: str | None = Field(default=None, min_length=1, max_length=64)
    sequence: str | None = Field(default=None, min_length=40, max_length=100_000)
    topology: Literal["linear", "circular"] | None = None
    name: Name = "Template"
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    replacement: str | None = Field(default=None, max_length=120)
    strategy: Literal["both", "back_to_back", "overlapping"] = "both"
    target_tm_c: float = Field(default=60.0, ge=48.0, le=75.0)
    cds_start: int | None = Field(default=None, ge=0)
    cds_end: int | None = Field(default=None, ge=1)
    cds_strand: Literal[1, -1] = 1
    genetic_code: int = Field(default=1, ge=1, le=33)
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Q5"
    reaction_count: int = Field(default=2, ge=1, le=96)
    save_to_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    construct_name: Name | None = None
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    # Stage B (Verify) inputs
    expected_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    expected_sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    expected_revision: int | None = Field(default=None, ge=1)
    expected_mutant_sequence: str | None = Field(default=None, min_length=40, max_length=100_000)
    expected_topology: Literal["linear", "circular"] = "circular"
    expected_edit_start: int | None = Field(default=None, ge=0)
    expected_edit_end: int | None = Field(default=None, ge=0)

    # Sequencing evidence (either Sanger reads OR whole-plasmid consensus)
    sanger_reads: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=24)
    secondary_peak_ratio: float = Field(default=0.20, ge=0.05, le=0.95)
    mott_error_cutoff: float = Field(default=0.05, gt=0.0001, le=0.5)
    whole_plasmid_text: str | None = Field(default=None, min_length=10, max_length=4 * 1024 * 1024)
    whole_plasmid_base64: str | None = Field(default=None, min_length=10, max_length=6 * 1024 * 1024)
    whole_plasmid_format: Literal["auto", "fasta", "fastq", "raw"] = "auto"
    archive_evidence: bool = True
    archive_label: str = Field(default="", max_length=200)
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    save_primers_to_library: bool = False
    generate_frozen_report: bool = False

    @model_validator(mode="after")
    def validate_stage_inputs(self):
        if self.stage in {"design", "full"}:
            has_tpl = bool((self.project_id and self.sequence_id) or self.vector_preset_id or self.sequence)
            if not has_tpl:
                raise ValueError("Design stage requires template input: (project_id + sequence_id), vector_preset_id, or sequence.")
            if self.start is None or self.end is None or self.replacement is None:
                raise ValueError("Design stage requires start, end, and replacement.")
        if self.stage in {"verify", "full"}:
            has_sanger = bool(self.sanger_reads)
            has_wp = bool(self.whole_plasmid_text or self.whole_plasmid_base64)
            if not has_sanger and not has_wp:
                raise ValueError("Verify stage requires at least one evidence mode: sanger_reads and/or whole_plasmid_text/whole_plasmid_base64.")
        if self.stage == "verify":
            has_exp = bool((self.expected_project_id and self.expected_sequence_id) or self.expected_mutant_sequence)
            if not has_exp:
                raise ValueError("Verify-only stage requires expected mutant reference: (expected_project_id + expected_sequence_id) or expected_mutant_sequence.")
            if self.expected_edit_end is not None and (
                self.expected_edit_start is None or self.expected_edit_end <= self.expected_edit_start
            ):
                raise ValueError("The expected edit end requires a start and must be greater than it.")
        return self


def _spans_overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    if a0 == a1:
        return b0 <= a0 <= b1
    if b0 == b1:
        return a0 <= b0 <= a1
    return max(a0, b0) < min(a1, b1)


def run_mutagenesis_to_verify(body: MutagenesisToVerifyInput, store: Store | None = None) -> dict[str, Any]:
    """Execute Pipeline 2: site-directed mutagenesis design -> sequencing verification sign-off."""
    # Upfront archived-project enforcement before running any computation.
    write_pid = body.save_to_project_id
    archive_pid = body.save_to_project_id or body.expected_project_id or body.project_id
    if write_pid:
        ensure_active_project_if_set(store, write_pid, purpose="save mutant construct")
    if body.stage in {"verify", "full"} and body.archive_evidence and archive_pid:
        ensure_active_project_if_set(store, archive_pid, purpose="archive sequencing evidence")

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    order_primers: list[dict[str, Any]] = []
    design_payload: dict[str, Any] | None = None
    verify_payload: dict[str, Any] | None = None

    mutant_rec: dict[str, Any] | None = None
    edit_window_on_mutant: tuple[int, int] | None = None

    # ------------------------------------------------------------------
    # Stage A: Mutagenesis Primer Design + PCR Mix + Verification Primers
    # ------------------------------------------------------------------
    if body.stage in {"design", "full"}:
        assert body.start is not None and body.end is not None and body.replacement is not None
        mut_kwargs: dict[str, Any] = {
            "start": body.start,
            "end": body.end,
            "replacement": body.replacement,
            "strategy": body.strategy,
            "target_tm_c": body.target_tm_c,
            "cds_start": body.cds_start,
            "cds_end": body.cds_end,
            "cds_strand": body.cds_strand,
            "genetic_code": body.genetic_code,
            "conditions": body.conditions,
            "save_to_project_id": body.save_to_project_id,
            "construct_name": body.construct_name,
        }
        tpl_features: list[dict] = []
        tpl_topo: Literal["linear", "circular"] = body.topology or "linear"
        if body.vector_preset_id:
            preset_v = presets.get_preset_vector_record(body.vector_preset_id)
            mut_kwargs["sequence"] = preset_v["sequence"]
            mut_kwargs["topology"] = body.topology or preset_v["topology"]
            mut_kwargs["name"] = preset_v["name"]
            tpl_features = list(preset_v.get("features") or [])
            tpl_topo = mut_kwargs["topology"]
        elif body.project_id and body.sequence_id:
            mut_kwargs["project_id"] = body.project_id
            mut_kwargs["sequence_id"] = body.sequence_id
            mut_kwargs["revision"] = body.revision
            if store is not None:
                with store.tx() as db:
                    src_r = sequences.get_revision(db, body.sequence_id, body.revision, body.project_id)
                tpl_features = list(src_r.get("features") or [])
                tpl_topo = body.topology or src_r.get("topology", "linear")
        else:
            mut_kwargs["sequence"] = body.sequence
            mut_kwargs["topology"] = body.topology or "linear"
            mut_kwargs["name"] = body.name
            tpl_topo = mut_kwargs["topology"]

        mut_res = cloning.design_mutagenesis(cloning.MutagenesisInput.model_validate(mut_kwargs), store=store)
        for strat, pair in mut_res["designs"].items():
            for d_key, suffix in (("forward", "F"), ("reverse", "R")):
                pr = pair[d_key]
                order_primers.append({
                    "name": f"mut_{strat}_{suffix}",
                    "role": f"mutagenesis_{strat}",
                    "direction": d_key,
                    "sequence": pr["sequence"],
                    "annealing_tm_c": pr.get("annealing_tm_c", pr["tm_c"]),
                    "tm_c": pr["tm_c"],
                    "gc_percent": pr["gc_percent"],
                    "notes": f"{mut_res['edit_kind']} [{body.start},{body.end}) -> {mut_res['replacement_bases'] or 'del'}",
                })

        pe = mut_res.get("protein_effect")
        pe_summary = f"protein consequence={pe['consequence']}" if isinstance(pe, dict) else "non-coding / no CDS annotated"
        steps.append(step_record(
            "mutagenesis_design",
            "Site-Directed Mutagenesis Design",
            "ok",
            f"Designed {', '.join(mut_res['designs'])} primers for {mut_res['edit_kind']} "
            f"[{body.start}, {body.end}) -> '{mut_res['replacement_bases'] or 'del'}' ({pe_summary}; "
            f"mutant {mut_res['mutant_length_bp']} bp).",
            metrics={
                "edit_kind": mut_res["edit_kind"],
                "mutant_length_bp": mut_res["mutant_length_bp"],
                "mutant_sha256": mut_res["mutant_sha256"],
                "protein_effect": pe,
                "saved_sequence_id": mut_res.get("saved_sequence", {}).get("id"),
            },
        ))

        # PCR prep using primary mutagenesis strategy
        primary_strat = "back_to_back" if "back_to_back" in mut_res["designs"] else next(iter(mut_res["designs"]))
        p_pair = mut_res["designs"][primary_strat]
        f_core = p_pair["forward"].get("annealing_core") or p_pair["forward"]["sequence"]
        r_core = p_pair["reverse"].get("annealing_core") or p_pair["reverse"]["sequence"]
        pcr_mix = wetlab.calculate_pcr_mix(
            wetlab.PCRMixInput(
                polymerase=body.polymerase,
                forward_primer=f_core,
                reverse_primer=r_core,
                amplicon_length_bp=max(50, min(30_000, int(mut_res["mutant_length_bp"]))),
                reaction_count=body.reaction_count,
            )
        )
        steps.append(step_record(
            "pcr_prep",
            "Mutagenesis PCR Master Mix",
            "ok",
            f"{body.polymerase} PCR protocol ready (Ta={pcr_mix['recommended_anneal_tm_c']} °C, "
            f"ext={pcr_mix['extension_time_s']} s, {body.reaction_count} rxns).",
            metrics={
                "strategy": primary_strat,
                "recommended_anneal_tm_c": pcr_mix["recommended_anneal_tm_c"],
                "extension_time_s": pcr_mix["extension_time_s"],
            },
        ))

        # Mutation-covering sequencing verification primers
        mut_seq = mut_res["mutant_sequence"]
        mut_len = len(mut_seq)
        edit_s = int(body.start)
        rep_len = len(mut_res["replacement_bases"])
        if rep_len == 0:
            # Pure deletion: verify both sides of the deletion junction [edit_s - 1, edit_s + 1).
            edit_window_on_mutant = (max(0, edit_s - 1), min(mut_len, edit_s + 1))
        else:
            edit_window_on_mutant = (edit_s, min(mut_len, edit_s + rep_len))
        edit_e = edit_window_on_mutant[1]
        win_s = max(0, edit_s - 120)
        win_e = min(mut_len, edit_e + 120)
        seq_plan = build_sequencing_verification_plan(
            mut_seq,
            tpl_topo,
            mut_res.get("saved_sequence", {}).get("name") or f"{body.name}_mutant",
            region_start=win_s,
            region_end=win_e,
            conditions=body.conditions,
        )
        for wp in seq_plan["walking_primers_designed"]:
            order_primers.append({
                "name": wp["name"],
                "role": "verification_sequencing",
                "direction": wp["direction"],
                "sequence": wp["sequence"],
                "tm_c": wp["tm_c"],
                "gc_percent": wp["gc_percent"],
                "notes": f"Covers mutation window [{win_s}, {win_e})",
            })
        seq_warns = list(seq_plan["warnings"])
        if seq_plan["coverage_summary"]["covered_1x_fraction"] < 1.0:
            seq_warns.append("MUTATION_WINDOW_PARTIALLY_UNCOVERED")
        warnings.extend(seq_warns)
        steps.append(step_record(
            "verification_primers",
            "Mutation-Covering Sequencing Primers",
            "warn" if seq_warns else "ok",
            f"Matched {seq_plan['universal_count']} universal + designed {seq_plan['walking_count']} walking primer(s) "
            f"covering {seq_plan['coverage_summary']['covered_1x_fraction'] * 100:.1f}% of edit window [{win_s}, {win_e}).",
            warnings=seq_warns,
        ))

        design_payload = {
            "mutagenesis": mut_res,
            "pcr_mix": pcr_mix,
            "verification_primers": seq_plan,
        }

        saved_mut = mut_res.get("saved_sequence")
        saved_mut_pair_id: str | None = body.saved_pair_id
        if (
            (body.save_primers_to_library or body.generate_frozen_report)
            and body.save_to_project_id
            and store is not None
            and not saved_mut_pair_id
            and len(order_primers) >= 2
        ):
            pf, pr = order_primers[0], order_primers[1]
            sp = primer_library.create_custom_pair(
                store,
                body.save_to_project_id,
                primer_library.CustomPairInput(
                    name=f"{body.construct_name or body.name}_MutPair"[:120],
                    forward=str(pf["sequence"]),
                    reverse=str(pr["sequence"]),
                    sequence_id=saved_mut["id"] if isinstance(saved_mut, dict) else None,
                    revision=saved_mut["revision"] if isinstance(saved_mut, dict) else None,
                    tags=["mutagenesis", "pipeline"],
                    notes="Auto-saved mutagenesis primer pair",
                ),
            )
            saved_mut_pair_id = sp["saved_pair_id"]
            design_payload["saved_pair"] = sp
        if saved_mut:
            design_payload["saved_sequence"] = saved_mut
        if saved_mut and store is not None and body.save_to_project_id:
            with store.tx() as db:
                mutant_rec = sequences.get_revision(db, saved_mut["id"], saved_mut["revision"], body.save_to_project_id)
        else:
            delta_len = int(mut_res["length_delta_bp"])
            shifted_feats: list[dict] = []
            for orig_f in tpl_features:
                segs = orig_f.get("segments") or []
                if not segs or any(seg.get("ref") for seg in segs):
                    continue
                new_segs: list[dict] = []
                for seg in segs:
                    s0, e0 = int(seg["start"]), int(seg["end"])
                    if e0 <= body.start:
                        ns, ne = s0, e0
                    elif s0 >= body.end:
                        ns, ne = s0 + delta_len, e0 + delta_len
                    elif s0 <= body.start and e0 >= body.end:
                        ns, ne = s0, e0 + delta_len
                    else:
                        ns = min(body.start, s0)
                        ne = max(ns + 1, e0 + delta_len)
                    if 0 <= ns < ne <= mut_len:
                        new_segs.append({**seg, "start": ns, "end": ne})
                if new_segs:
                    shifted_feats.append({**orig_f, "segments": new_segs})
            mutant_rec = {
                "id": "inline-mutant",
                "project_id": body.save_to_project_id or body.project_id or "inline",
                "name": body.construct_name or f"{body.name}_mutant",
                "revision": 1,
                "sequence": mut_seq,
                "sha256": mut_res["mutant_sha256"],
                "topology": tpl_topo,
                "features": shifted_feats,
                "source": {},
            }

    # ------------------------------------------------------------------
    # Stage B: Sequencing Verification (Sanger .ab1 OR Whole-Plasmid FASTQ/FASTA)
    # ------------------------------------------------------------------
    if body.stage in {"verify", "full"}:
        if mutant_rec is None:
            if body.expected_project_id and body.expected_sequence_id:
                if store is None:
                    raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required to load expected_sequence_id.")
                with store.tx() as db:
                    mutant_rec = sequences.get_revision(
                        db, body.expected_sequence_id, body.expected_revision, body.expected_project_id
                    )
            else:
                assert body.expected_mutant_sequence is not None
                clean_exp = sequences.normalized(body.expected_mutant_sequence)
                mutant_rec = {
                    "id": "inline-expected-mutant",
                    "project_id": body.expected_project_id or "inline",
                    "name": body.construct_name or "ExpectedMutant",
                    "revision": 1,
                    "sequence": clean_exp,
                    "sha256": sha256(clean_exp),
                    "topology": body.expected_topology,
                    "features": [],
                    "source": {},
                }
        if edit_window_on_mutant is None and body.expected_edit_start is not None:
            edit_end = body.expected_edit_end if body.expected_edit_end is not None else body.expected_edit_start + 1
            edit_window_on_mutant = (body.expected_edit_start, edit_end)
        if edit_window_on_mutant is not None:
            edit_start, edit_end = edit_window_on_mutant
            if not 0 <= edit_start < edit_end <= len(mutant_rec["sequence"]):
                raise ApiError(422, "INVALID_EDIT_WINDOW", "The expected edit window is outside the reference sequence.")

        archived_run: dict[str, Any] | None = None
        archived_runs: list[dict[str, Any]] = []
        frozen_rep: dict[str, Any] | None = None
        verify_warns: list[str] = []
        has_sanger = body.sanger_reads is not None
        has_wp = bool(body.whole_plasmid_text or body.whole_plasmid_base64)
        eff_saved_pair_id = (
            (design_payload.get("saved_pair") or {}).get("saved_pair_id")
            if isinstance(design_payload, dict)
            else None
        ) or body.saved_pair_id
        can_archive = (
            body.archive_evidence
            and store is not None
            and mutant_rec["id"] not in {"inline-mutant", "inline-expected-mutant"}
            and mutant_rec["project_id"] != "inline"
        )

        sanger_payload: dict[str, Any] | None = None
        if has_sanger:
            assert body.sanger_reads is not None
            # 1) Secondary-peak / mixed-clone inspection on every AB1 trace
            trace_checks: list[dict[str, Any]] = []
            mixed_detected = False
            total_het_peaks = 0
            for rd in body.sanger_reads:
                raw_ab1: bytes | None = None
                if rd.get("base64_ab1"):
                    try:
                        raw_ab1 = base64.b64decode(rd["base64_ab1"], validate=True)
                    except (binascii.Error, ValueError) as exc:
                        raise ApiError(422, "INVALID_BASE64", f"Read '{rd.get('name', '?')}' has invalid base64_ab1.") from exc
                elif rd.get("evidence_run_id") and store is not None and mutant_rec["project_id"] != "inline":
                    with store.tx() as db:
                        ev_row = db.execute(
                            "SELECT kind, input_sha256 FROM evidence_runs WHERE id=? AND project_id=?",
                            (rd["evidence_run_id"], mutant_rec["project_id"]),
                        ).fetchone()
                        if ev_row and ev_row["kind"] == "sanger":
                            raw_ab1 = store.get_blob(ev_row["input_sha256"])
                if raw_ab1 is not None:
                    tr = sanger.parse_trace(raw_ab1, secondary_peak_ratio=body.secondary_peak_ratio)
                    # Evaluate heterozygosity / mixed-clone signal strictly inside the Mott-trimmed high-quality core
                    # so noisy 5'/3' dye-blob tails (which Sanger assembly trims away) never trigger false failures.
                    _, _, trim_s, trim_e = sanger.mott_trim(
                        tr["base_calls"], tr["phred"], error_cutoff=body.mott_error_cutoff
                    )
                    trimmed_het = [
                        pk for pk in tr["heterozygous_peaks"]
                        if trim_s <= int(pk["base_index"]) < trim_e
                    ]
                    trimmed_het_idx = [int(pk["base_index"]) for pk in trimmed_het]
                    trimmed_mixed = any(
                        idx_i + 4 < len(trimmed_het_idx) and (trimmed_het_idx[idx_i + 4] - pos_i) <= 15
                        for idx_i, pos_i in enumerate(trimmed_het_idx)
                    )
                    if trimmed_mixed:
                        mixed_detected = True
                    total_het_peaks += len(trimmed_het)
                    trace_checks.append({
                        "name": rd.get("name", "read"),
                        "read_length": tr["read_length"],
                        "trimmed_span": [trim_s, trim_e],
                        "q20_fraction": tr["q20_fraction"],
                        "mixed_clone_detected": trimmed_mixed,
                        "raw_mixed_clone_detected": tr["mixed_clone_detected"],
                        "heterozygous_peak_count": len(trimmed_het),
                        "raw_heterozygous_peak_count": tr["heterozygous_peak_count"],
                        "heterozygous_peaks": trimmed_het[:20],
                    })

            # 2) Multi-read Sanger assembly against expected mutant construct
            asm_input = sanger.SangerAssemblyInput.model_validate({
                "project_id": mutant_rec["project_id"],
                "sequence_id": mutant_rec["id"],
                "revision": mutant_rec["revision"],
                "reads": body.sanger_reads,
                "enable_trimming": True,
                "mott_error_cutoff": body.mott_error_cutoff,
                "genetic_code": body.genetic_code,
            })
            asm_res = sanger.assemble_reads(store, mutant_rec, asm_input)
            aligned_cnt = int(asm_res["aligned_read_count"])
            variants = list(asm_res["variants"])
            consensus = str(asm_res["consensus_sequence"])
            sanger_cov_frac = float((asm_res.get("coverage_summary") or {}).get("fraction_covered_1x") or 0.0)

            # Check target edit coverage & confirmation — NEVER claim target covered/confirmed if window is omitted!
            target_covered: bool | None
            target_confirmed: bool | None
            off_target_variants = list(variants)
            if aligned_cnt == 0:
                local_aln_status = "no_alignment"
            elif variants:
                local_aln_status = "variants_detected"
            elif sanger_cov_frac >= 0.9999:
                local_aln_status = "full_coverage_exact_match"
            else:
                local_aln_status = "partial_coverage_local_match"

            if edit_window_on_mutant is not None:
                es, ee = edit_window_on_mutant
                target_slice = consensus[es:ee]
                target_covered = len(target_slice) == ee - es and all(base in "ACGT" for base in target_slice)
                edit_variants = [
                    v for v in variants
                    if _spans_overlap(int(v["reference_span"][0]), int(v["reference_span"][1]), es, ee)
                ]
                target_confirmed = target_covered and len(edit_variants) == 0
                off_target_variants = [v for v in variants if v not in edit_variants]
            else:
                target_covered = None
                target_confirmed = None
                verify_warns.append("TARGET_EDIT_WINDOW_UNSPECIFIED")

            frameshift_detected = any(
                eff.get("consequence") == "frameshift"
                or (v.get("kind") in {"insertion", "deletion"} and (abs(len(str(v.get("consensus_base", ""))) - len(str(v.get("reference_base", "")))) % 3 != 0) and bool(v.get("cds_effects")))
                for v in variants
                for eff in (v.get("cds_effects") or [])
            )
            has_het_issue = mixed_detected or total_het_peaks > 0

            if aligned_cnt == 0:
                verify_warns.append("NO_SANGER_READS_ALIGNED")
            if edit_window_on_mutant is not None and aligned_cnt > 0 and (not target_covered or not target_confirmed):
                verify_warns.append("TARGET_MUTATION_NOT_CONFIRMED")
            if off_target_variants:
                verify_warns.append("OFF_TARGET_MUTATIONS_DETECTED")
            if frameshift_detected:
                verify_warns.append("FRAMESHIFT_MUTATION_DETECTED")
            if has_het_issue:
                verify_warns.append("MIXED_PEAKS_OR_HETEROZYGOSITY_DETECTED")

            if aligned_cnt == 0:
                sanger_verdict = "failed_no_alignment"
            elif edit_window_on_mutant is not None and (not target_covered or not target_confirmed):
                sanger_verdict = "failed_target_edit_not_confirmed"
            elif off_target_variants:
                sanger_verdict = "failed_off_target_mutations"
            elif frameshift_detected or has_het_issue:
                sanger_verdict = "failed_mixed_peaks_or_frameshift"
            elif edit_window_on_mutant is None:
                sanger_verdict = "unverified_target_window_unspecified"
            else:
                sanger_verdict = "verified_computational_match"

            sanger_archived: dict[str, Any] | None = None
            if can_archive:
                sanger_archived = evidence_runs.archive_sanger_assembly_run(
                    store,
                    mutant_rec["project_id"],
                    evidence_runs.SangerAssemblyArchiveInput(
                        sequence_id=mutant_rec["id"],
                        revision=mutant_rec["revision"],
                        reads=body.sanger_reads,
                        enable_trimming=True,
                        mott_error_cutoff=body.mott_error_cutoff,
                        genetic_code=body.genetic_code,
                        label=body.archive_label or f"MutVerify_{mutant_rec['name']}",
                        saved_pair_id=eff_saved_pair_id,
                    ),
                )
                archived_runs.append(sanger_archived)

            sanger_payload = {
                "evidence_mode": "sanger",
                "verdict": sanger_verdict,
                "local_alignment_status": local_aln_status,
                "target_edit_window": list(edit_window_on_mutant) if edit_window_on_mutant else None,
                "target_edit_covered": target_covered,
                "target_edit_confirmed": target_confirmed,
                "coverage_fraction": sanger_cov_frac,
                "aligned_read_count": aligned_cnt,
                "total_variant_count": len(variants),
                "off_target_variant_count": len(off_target_variants),
                "off_target_variants": off_target_variants,
                "frameshift_detected": frameshift_detected,
                "mixed_clone_or_het_peaks_detected": has_het_issue,
                "heterozygous_peak_count": total_het_peaks,
                "trace_qc": trace_checks,
                "assembly": asm_res,
                "archived_evidence_run": sanger_archived,
                "validation": "untested",
            }

        wp_payload: dict[str, Any] | None = None
        if has_wp:
            # Whole-plasmid consensus verification (.fastq / .fasta)
            wp_kwargs: dict[str, Any] = {
                "consensus_text": body.whole_plasmid_text,
                "consensus_base64": body.whole_plasmid_base64,
                "input_format": body.whole_plasmid_format,
                "genetic_code": body.genetic_code,
            }
            if mutant_rec["id"] not in {"inline-mutant", "inline-expected-mutant"} and store is not None:
                wp_kwargs["project_id"] = mutant_rec["project_id"]
                wp_kwargs["sequence_id"] = mutant_rec["id"]
                wp_kwargs["revision"] = mutant_rec["revision"]
            else:
                wp_kwargs["sequence"] = mutant_rec["sequence"]
                wp_kwargs["topology"] = mutant_rec["topology"]
                wp_kwargs["name"] = mutant_rec["name"]

            wp_res = whole_plasmid.verify_whole_plasmid(
                whole_plasmid.WholePlasmidVerifyInput.model_validate(wp_kwargs),
                store=store,
                target_span=edit_window_on_mutant,
            )
            wp_variants = list(wp_res["variants"])
            cov_frac = float(wp_res["summary"]["coverage_fraction"])
            if cov_frac < 0.50:
                wp_local_status = "no_alignment"
            elif wp_variants or wp_res["summary"]["structural_variant_count"] > 0:
                wp_local_status = "variants_detected"
            elif bool(wp_res["exact_match"]) and cov_frac >= 0.9999:
                wp_local_status = "full_coverage_exact_match"
            else:
                wp_local_status = "partial_coverage_local_match"

            wp_target_covered: bool | None
            wp_target_confirmed: bool | None
            if edit_window_on_mutant is not None:
                es, ee = edit_window_on_mutant
                wp_target_covered = wp_res["summary"]["target_covered_bp"] == ee - es
                edit_variants = [
                    v for v in wp_variants
                    if _spans_overlap(int(v["ref_start"]), int(v["ref_end"]), es, ee)
                ]
                wp_target_confirmed = wp_target_covered and len(edit_variants) == 0
                wp_off_target = [v for v in wp_variants if v not in edit_variants]
            else:
                wp_target_covered = None
                wp_target_confirmed = None
                wp_off_target = wp_variants
                if "TARGET_EDIT_WINDOW_UNSPECIFIED" not in verify_warns:
                    verify_warns.append("TARGET_EDIT_WINDOW_UNSPECIFIED")

            wp_frameshift = any(
                eff.get("consequence") == "frameshift"
                for v in wp_variants
                for eff in (v.get("cds_effects") or [])
            )

            if cov_frac < 0.50:
                verify_warns.append("INSUFFICIENT_WHOLE_PLASMID_ALIGNMENT")
            if edit_window_on_mutant is not None and cov_frac >= 0.50 and (not wp_target_covered or not wp_target_confirmed):
                verify_warns.append("TARGET_MUTATION_NOT_CONFIRMED")
            if wp_off_target or wp_res["summary"]["structural_variant_count"] > 0:
                verify_warns.append("OFF_TARGET_MUTATIONS_DETECTED")
            if wp_frameshift:
                verify_warns.append("FRAMESHIFT_MUTATION_DETECTED")

            if cov_frac < 0.50:
                wp_verdict = "failed_no_alignment"
            elif edit_window_on_mutant is not None and (not wp_target_covered or not wp_target_confirmed):
                wp_verdict = "failed_target_edit_not_confirmed"
            elif wp_off_target or wp_res["summary"]["structural_variant_count"] > 0:
                wp_verdict = "failed_off_target_mutations"
            elif wp_frameshift:
                wp_verdict = "failed_mixed_peaks_or_frameshift"
            elif edit_window_on_mutant is None:
                wp_verdict = "unverified_target_window_unspecified"
            else:
                wp_verdict = "verified_computational_match"

            wp_archived: dict[str, Any] | None = None
            if can_archive:
                wp_archived = evidence_runs.archive_whole_plasmid_run(
                    store,
                    mutant_rec["project_id"],
                    evidence_runs.WholePlasmidArchiveInput(
                        sequence_id=mutant_rec["id"],
                        revision=mutant_rec["revision"],
                        consensus_text=body.whole_plasmid_text,
                        consensus_base64=body.whole_plasmid_base64,
                        input_format=body.whole_plasmid_format,
                        genetic_code=body.genetic_code,
                        label=body.archive_label or f"MutVerifyWP_{mutant_rec['name']}",
                        saved_pair_id=eff_saved_pair_id,
                    ),
                )
                archived_runs.append(wp_archived)

            wp_payload = {
                "evidence_mode": "whole_plasmid",
                "verdict": wp_verdict,
                "local_alignment_status": wp_local_status,
                "target_edit_window": list(edit_window_on_mutant) if edit_window_on_mutant else None,
                "target_edit_covered": wp_target_covered,
                "target_edit_confirmed": wp_target_confirmed,
                "coverage_fraction": cov_frac,
                "identity_fraction": wp_res["summary"]["identity_fraction"],
                "total_variant_count": len(wp_variants),
                "off_target_variant_count": len(wp_off_target),
                "off_target_variants": wp_off_target,
                "frameshift_detected": wp_frameshift,
                "mixed_clone_or_het_peaks_detected": False,
                "whole_plasmid_verification": wp_res,
                "archived_evidence_run": wp_archived,
                "validation": "untested",
            }

        archived_run = archived_runs[0] if archived_runs else None
        if body.generate_frozen_report and store is not None and eff_saved_pair_id and archived_runs and mutant_rec["project_id"] != "inline":
            rep_in = reports.ReportInput(
                saved_pair_id=eff_saved_pair_id,
                evidence_run_ids=[r["id"] for r in archived_runs],
            )
            frozen_rep = reports.create_sync_report(store, mutant_rec["project_id"], rep_in)

        if sanger_payload is not None and wp_payload is not None:
            sub_verdicts = [sanger_payload["verdict"], wp_payload["verdict"]]
            failed_v = next((v for v in sub_verdicts if str(v).startswith("failed_")), None)
            if failed_v:
                comb_verdict = failed_v
            elif "unverified_target_window_unspecified" in sub_verdicts:
                comb_verdict = "unverified_target_window_unspecified"
            else:
                comb_verdict = "verified_computational_match"
            comb_covered = (
                None
                if edit_window_on_mutant is None
                else bool(sanger_payload["target_edit_covered"] and wp_payload["target_edit_covered"])
            )
            comb_confirmed = (
                None
                if edit_window_on_mutant is None
                else bool(sanger_payload["target_edit_confirmed"] and wp_payload["target_edit_confirmed"])
            )
            verify_payload = {
                "evidence_mode": "combined_sanger_and_whole_plasmid",
                "verdict": comb_verdict,
                "target_edit_window": list(edit_window_on_mutant) if edit_window_on_mutant else None,
                "target_edit_covered": comb_covered,
                "target_edit_confirmed": comb_confirmed,
                "coverage_fraction": wp_payload["coverage_fraction"],
                "sanger_coverage_fraction": sanger_payload["coverage_fraction"],
                "total_variant_count": sanger_payload["total_variant_count"] + wp_payload["total_variant_count"],
                "off_target_variant_count": sanger_payload["off_target_variant_count"] + wp_payload["off_target_variant_count"],
                "off_target_variants": [*sanger_payload["off_target_variants"], *wp_payload["off_target_variants"]],
                "frameshift_detected": bool(sanger_payload["frameshift_detected"] or wp_payload["frameshift_detected"]),
                "mixed_clone_or_het_peaks_detected": bool(sanger_payload["mixed_clone_or_het_peaks_detected"]),
                "heterozygous_peak_count": sanger_payload["heterozygous_peak_count"],
                "trace_qc": sanger_payload["trace_qc"],
                "sanger_verification": sanger_payload,
                "whole_plasmid_verification": wp_payload["whole_plasmid_verification"],
                "whole_plasmid_summary": wp_payload,
                "archived_evidence_run": archived_run,
                "archived_evidence_runs": archived_runs,
                "frozen_report": frozen_rep,
                "validation": "untested",
            }
        elif sanger_payload is not None:
            verify_payload = {**sanger_payload, "archived_evidence_runs": archived_runs, "frozen_report": frozen_rep}
        else:
            assert wp_payload is not None
            verify_payload = {**wp_payload, "archived_evidence_runs": archived_runs, "frozen_report": frozen_rep}

        warnings.extend(verify_warns)
        v_status: Literal["ok", "warn", "failed"] = (
            "ok"
            if verify_payload["verdict"] == "verified_computational_match"
            else ("warn" if verify_payload["verdict"] == "unverified_target_window_unspecified" else "failed")
        )
        steps.append(step_record(
            "sequencing_verification",
            f"Mutant Sequencing Verification ({verify_payload['evidence_mode']})",
            v_status,
            f"Verdict: {verify_payload['verdict']} · target confirmed={verify_payload['target_edit_confirmed']} · "
            f"off-target variants={verify_payload['off_target_variant_count']} · "
            f"frameshift={verify_payload['frameshift_detected']} · "
            f"mixed/het peaks={verify_payload['mixed_clone_or_het_peaks_detected']}"
            + (f" · archived={','.join(r['id'] for r in archived_runs)}." if archived_runs else "."),
            warnings=verify_warns,
            metrics={
                "verdict": verify_payload["verdict"],
                "target_edit_covered": verify_payload["target_edit_covered"],
                "target_edit_confirmed": verify_payload["target_edit_confirmed"],
                "coverage_fraction": verify_payload.get("coverage_fraction"),
                "off_target_variant_count": verify_payload["off_target_variant_count"],
                "frameshift_detected": verify_payload["frameshift_detected"],
                "archived_evidence_id": archived_run["id"] if archived_run else None,
                "archived_evidence_ids": [r["id"] for r in archived_runs],
                "frozen_report_id": frozen_rep["report_id"] if frozen_rep else None,
            },
        ))

    primers_csv = primers_to_csv(order_primers) if order_primers else ""
    overall_status: Literal["ok", "warn", "degraded", "failed"] = (
        "failed"
        if any(s["status"] == "failed" for s in steps)
        else ("warn" if any(s["status"] == "warn" for s in steps) else "ok")
    )
    verdict_note = f" · verify={verify_payload['verdict']}" if verify_payload else ""
    saved_mut_obj = (
        design_payload.get("saved_sequence")
        if isinstance(design_payload, dict)
        else None
    )
    saved_reference = (
        mutant_rec if mutant_rec and mutant_rec["id"] not in {"inline-mutant", "inline-expected-mutant"} else None
    )
    result: dict[str, Any] = {
        "schema": PIPELINE_SCHEMA,
        "pipeline": "mutagenesis-to-verify",
        "stage": body.stage,
        "overall_status": overall_status,
        "validation": "untested",
        "summary_text": f"Mutagenesis pipeline (stage={body.stage}, overall={overall_status}{verdict_note}).",
        "overview": {
            "stage": body.stage,
            "overall_status": overall_status,
            "mutant_length_bp": len(mutant_rec["sequence"]) if mutant_rec else None,
            "mutant_sha256": mutant_rec["sha256"] if mutant_rec else None,
            "saved_sequence": saved_mut_obj,
            "saved_sequence_id": saved_reference["id"] if saved_reference else None,
            "saved_sequence_name": saved_reference["name"] if saved_reference else None,
            "saved_sequence_revision": saved_reference["revision"] if saved_reference else None,
            "saved_sequence_topology": saved_reference["topology"] if saved_reference else None,
            "saved_sequence_length_bp": len(saved_reference["sequence"]) if saved_reference else None,
            "verdict": verify_payload["verdict"] if verify_payload else None,
            "target_edit_covered": verify_payload["target_edit_covered"] if verify_payload else None,
            "target_edit_confirmed": verify_payload["target_edit_confirmed"] if verify_payload else None,
            "off_target_variant_count": verify_payload["off_target_variant_count"] if verify_payload else None,
            "archived_evidence_id": (
                verify_payload["archived_evidence_run"]["id"]
                if verify_payload and verify_payload.get("archived_evidence_run")
                else None
            ),
            "archived_evidence_ids": (
                [r["id"] for r in (verify_payload.get("archived_evidence_runs") or [])]
                if verify_payload
                else []
            ),
            "frozen_report_id": (
                verify_payload["frozen_report"]["report_id"]
                if verify_payload and verify_payload.get("frozen_report")
                else None
            ),
        },
        "steps": steps,
        "design": design_payload,
        "verify": verify_payload,
        "order_primers": order_primers,
        "primers_csv": primers_csv,
        "warnings": sorted(set(warnings)),
    }
    result["report_html"] = render_pipeline_html(result)
    return result
