"""End-to-end automated molecular biology pipelines (Layer 3).

Orchestrates existing atomic OpenMolLab engines into 3 deterministic, 100% offline
one-click workflows exposed uniformly across HTTP API, local CLI, MCP, and macOS SwiftUI:

1. ``gene-to-plasmid``:
   Target protein/CDS + vector (project, preset, or inline) + host + cloning strategy
   (``gibson`` / ``golden_gate`` / ``restriction_ligation``) -> codon optimization &
   domestication -> cloning construct assembly (+ optional project save with lineage)
   -> oligo order CSV + PCR master mix + assembly molar ratio -> universal + walking
   full-length sequencing verification plan -> RUO HTML/JSON summary report.

2. ``mutagenesis-to-verify``:
   Supports ``design``, ``verify``, or chained ``full`` mode:
   - Stage A (Design): site-directed mutagenesis primers + spliced CDS consequence +
     mutant construct (+ optional project save) + PCR master mix + mutation-covering
     sequencing primers.
   - Stage B (Verify): Sanger ``.ab1`` (single/multi reads + secondary-peak heterozygosity
     & mixed-clone checks) OR whole-plasmid ``.fastq``/``.fasta`` circular verification
     against the expected mutant construct -> target edit confirmation + off-target /
     frameshift / mixed-peak checks -> optional immutable ``evidence_runs`` archive ->
     RUO HTML/JSON summary report.

3. ``qpcr-assay-to-qc``:
   Supports ``design``, ``qc``, or chained ``full`` mode:
   - Stage A (Design): single-gene/exon-junction qPCR (optional TaqMan probe) OR
     multi-isoform RT-PCR design + optional local BLAST+ specificity screening +
     theoretical amplicon Tm + PCR master mix + optional saved primer pair.
   - Stage B (QC): measured ``.xlsx`` / ``.rdml`` / JSON plate analysis + measured melt
     curve vs theoretical amplicon Tm comparison + optional standard curve efficiency +
     QC anomaly rollup -> optional immutable ``evidence_runs`` archive + frozen RUO
     report snapshot.
"""
from __future__ import annotations

import base64
import binascii
import re
from contextlib import nullcontext
from typing import Any, Literal

from Bio.Seq import Seq
from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import (
    __version__,
    cloning,
    codon_opt,
    constructs,
    engines,
    evidence_runs,
    isoform_pcr,
    lab_excel,
    lab_instruments,
    melt,
    pipeline_common,
    presets,
    primer_library,
    qpcr_experiment,
    quality,
    references,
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
    apply_affinity_tags,
    build_sequencing_verification_plan,
    detect_mcs_span,
    ensure_active_project_if_set,
    pre_screen_vector_restriction_pair,
    primers_to_csv,
    render_pipeline_html,
    rotate_sequence_and_features,
    run_tool,
    step_record,
)
from .sequence_models import Name
from .storage import ApiError, Store, sha256, store_for

AFFINITY_TAGS_AA = pipeline_common.AFFINITY_TAGS_AA

router = APIRouter(tags=["Automated pipelines"])

# ===========================================================================
# Pipeline 1: gene-to-plasmid
# ===========================================================================

class GeneToPlasmidInput(StrictModel):
    gene_name: Name = "TargetGene"
    protein_sequence: str | None = Field(default=None, min_length=10, max_length=20_000)
    dna_cds: str | None = Field(default=None, min_length=30, max_length=60_000)
    host: Literal["ecoli", "yeast", "human", "mouse", "cho"] = "ecoli"
    genetic_code: int = Field(default=1, ge=1, le=33)
    n_term_tag: Literal["none", "his6", "gs_his6", "flag", "ha", "myc", "strep"] = "none"
    c_term_tag: Literal["none", "his6", "gs_his6", "flag", "ha", "myc", "strep"] = "none"
    include_stop_codon: bool = True

    # Target vector source: preset ID, project sequence, OR inline sequence
    vector_preset_id: str | None = Field(default=None, min_length=1, max_length=64)
    vector_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    vector_sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    vector_revision: int | None = Field(default=None, ge=1)
    vector_sequence: str | None = Field(default=None, min_length=60, max_length=100_000)
    vector_name: Name = "Vector"
    vector_topology: Literal["circular", "linear"] = "circular"
    vector_insert_site: int | None = Field(default=None, ge=0)

    # Cloning strategy parameters
    cloning_method: Literal["gibson", "golden_gate", "restriction_ligation"] = "gibson"
    golden_gate_enzyme: Literal["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI", "SapI"] = "BsaI"
    golden_gate_mode: Literal["seamless", "scarred"] = "scarred"
    restriction_enzyme_5p: str | None = Field(default=None, max_length=32)
    restriction_enzyme_3p: str | None = Field(default=None, max_length=32)
    mcs_start: int | None = Field(default=None, ge=0)
    mcs_end: int | None = Field(default=None, ge=1)
    avoid_enzymes: list[str] = Field(default_factory=list, max_length=25)

    # Wet-lab & sequencing preferences
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Q5"
    reaction_count: int = Field(default=2, ge=1, le=96)
    vector_conc_ng_ul: float = Field(default=50.0, gt=0.0, le=5000.0)
    insert_conc_ng_ul: float = Field(default=30.0, gt=0.0, le=5000.0)
    vector_mass_ng: float = Field(default=50.0, gt=0.0, le=2000.0)
    insert_molar_ratio: float = Field(default=2.0, gt=0.0, le=20.0)
    sequencing_read_length_bp: int = Field(default=700, ge=250, le=1200)
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    # Optional workspace persistence & execution gating
    save_to_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    construct_name: Name | None = None
    save_primers_to_library: bool = False
    strict_gate: bool = Field(
        default=False,
        description="If true, blocking cloning warnings (such as undomesticated internal Type IIS cut sites) mark overall_status as failed.",
    )

    @model_validator(mode="after")
    def validate_sources(self):
        if bool(self.protein_sequence) == bool(self.dna_cds):
            raise ValueError("Provide exactly one of protein_sequence or dna_cds.")
        vec_sources = sum(bool(x) for x in (
            self.vector_preset_id,
            self.vector_project_id or self.vector_sequence_id,
            self.vector_sequence,
        ))
        if vec_sources != 1:
            raise ValueError("Provide exactly one vector source: vector_preset_id, (vector_project_id + vector_sequence_id), or vector_sequence.")
        if bool(self.vector_project_id) != bool(self.vector_sequence_id):
            raise ValueError("vector_project_id and vector_sequence_id must be provided together.")
        if (self.mcs_start is None) != (self.mcs_end is None):
            raise ValueError("Provide mcs_start and mcs_end together.")
        return self


def _resolve_vector_for_pipeline(body: GeneToPlasmidInput, store: Store | None) -> dict[str, Any]:
    if body.vector_preset_id:
        vec = presets.get_preset_vector_record(body.vector_preset_id)
        return {
            "source_kind": "preset_vector",
            "preset_id": body.vector_preset_id,
            "name": vec["name"],
            "sequence": sequences.normalized(vec["sequence"]),
            "topology": vec["topology"],
            "features": list(vec.get("features") or []),
            "provenance": vec.get("provenance"),
            "project_id": None,
            "sequence_id": None,
            "revision": None,
        }
    if body.vector_project_id and body.vector_sequence_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required to load a project vector sequence.")
        with store.tx() as db:
            rec = sequences.get_revision(db, body.vector_sequence_id, body.vector_revision, body.vector_project_id)
        return {
            "source_kind": "project_sequence",
            "preset_id": None,
            "name": rec["name"],
            "sequence": sequences.normalized(rec["sequence"]),
            "topology": rec.get("topology", "circular"),
            "features": list(rec.get("features") or []),
            "project_id": body.vector_project_id,
            "sequence_id": body.vector_sequence_id,
            "revision": rec.get("revision"),
        }
    assert body.vector_sequence is not None
    return {
        "source_kind": "inline",
        "preset_id": None,
        "name": body.vector_name,
        "sequence": sequences.normalized(body.vector_sequence),
        "topology": body.vector_topology,
        "features": [],
        "project_id": None,
        "sequence_id": None,
        "revision": None,
    }


def run_gene_to_plasmid(body: GeneToPlasmidInput, store: Store | None = None) -> dict[str, Any]:
    """Execute Pipeline 1: target gene/protein -> domesticated CDS -> assembled plasmid -> wet-lab & seq plan."""
    ensure_active_project_if_set(store, body.save_to_project_id, purpose="save assembled construct")

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []

    # Resolve vector early so we know its MCS & restriction enzymes for domestication.
    vec = _resolve_vector_for_pipeline(body, store)
    vec_seq: str = vec["sequence"]
    vec_len = len(vec_seq)
    vec_circular = vec["topology"] == "circular"
    vec_feats: list[dict] = vec["features"]
    detected_mcs = detect_mcs_span(vec_feats, vec_len)
    mcs_start = body.mcs_start if body.mcs_start is not None else (detected_mcs[0] if detected_mcs else None)
    mcs_end = body.mcs_end if body.mcs_end is not None else (detected_mcs[1] if detected_mcs else None)

    # ------------------------------------------------------------------
    # Step 1: Codon Optimization, Tagging & Synthesis Domestication
    # ------------------------------------------------------------------
    avoid_enz = list(dict.fromkeys(body.avoid_enzymes))
    if body.cloning_method == "golden_gate":
        if body.golden_gate_enzyme not in avoid_enz:
            avoid_enz.append(body.golden_gate_enzyme)
    elif body.cloning_method == "restriction_ligation":
        if body.restriction_enzyme_5p and body.restriction_enzyme_5p not in avoid_enz:
            avoid_enz.append(body.restriction_enzyme_5p)
        if body.restriction_enzyme_3p and body.restriction_enzyme_3p not in avoid_enz:
            avoid_enz.append(body.restriction_enzyme_3p)
        if not body.restriction_enzyme_5p and not body.restriction_enzyme_3p:
            for e_name in pre_screen_vector_restriction_pair(
                vec_seq, vec_circular, (mcs_start, mcs_end) if (mcs_start is not None and mcs_end is not None) else None
            ):
                if e_name not in avoid_enz:
                    avoid_enz.append(e_name)

    if body.protein_sequence is not None:
        tagged_protein = apply_affinity_tags(
            body.protein_sequence, body.n_term_tag, body.c_term_tag, include_stop_codon=body.include_stop_codon
        )
        opt_in = codon_opt.CodonOptimizeInput(
            protein_sequence=tagged_protein,
            host=body.host,
            genetic_code=body.genetic_code,
            avoid_enzymes=avoid_enz,
            optimize_five_prime_hairpin=True,
            avoid_cryptic_motifs=True,
            avoid_repeats=True,
        )
    else:
        assert body.dna_cds is not None
        if body.n_term_tag != "none" or body.c_term_tag != "none":
            dna_clean = re.sub(r"\s+", "", body.dna_cds).upper().replace("U", "T")
            if len(dna_clean) % 3 != 0 or not re.fullmatch(r"[ACGT]+", dna_clean):
                raise ApiError(422, "INVALID_DNA_CDS", "dna_cds must be an unambiguous ACGT sequence with length divisible by 3.")
            raw_prot = str(Seq(dna_clean).translate(table=body.genetic_code))
            tagged_protein = apply_affinity_tags(
                raw_prot, body.n_term_tag, body.c_term_tag, include_stop_codon=body.include_stop_codon
            )
            opt_in = codon_opt.CodonOptimizeInput(
                protein_sequence=tagged_protein,
                host=body.host,
                genetic_code=body.genetic_code,
                avoid_enzymes=avoid_enz,
                optimize_five_prime_hairpin=True,
                avoid_cryptic_motifs=True,
                avoid_repeats=True,
            )
        else:
            opt_in = codon_opt.CodonOptimizeInput(
                dna_cds=body.dna_cds,
                host=body.host,
                genetic_code=body.genetic_code,
                avoid_enzymes=avoid_enz,
                optimize_five_prime_hairpin=True,
                avoid_cryptic_motifs=True,
                avoid_repeats=True,
            )

    opt_res = codon_opt.optimize_codons(opt_in)
    optimized_dna: str = opt_res["dna_sequence"]
    synth_res = codon_opt.check_synthesis_complexity(optimized_dna)

    step1_warns: list[str] = []
    if not opt_res["constraints_satisfied"]:
        step1_warns.append("CODON_HARD_CONFLICTS_REMAIN")
    if synth_res["synthesizability"] == "high_risk":
        step1_warns.append("GENE_SYNTHESIS_HIGH_COMPLEXITY")
    elif synth_res["synthesizability"] == "complex":
        step1_warns.append("GENE_SYNTHESIS_MODERATE_COMPLEXITY")
    warnings.extend(step1_warns)
    steps.append(step_record(
        "codon_optimization",
        "Codon Optimization & Synthesis Check",
        "warn" if step1_warns else "ok",
        f"Optimized {opt_res['protein_length_aa']} aa ({len(optimized_dna)} bp) for {body.host}; "
        f"CAI={opt_res['cai']:.3f}, GC={opt_res['gc_percent']:.1f}%, synthesis={synth_res['synthesizability']}.",
        warnings=step1_warns,
        metrics={
            "host": body.host,
            "cai": opt_res["cai"],
            "gc_percent": opt_res["gc_percent"],
            "five_prime_hairpin_dg_kcal_mol": opt_res["five_prime_hairpin"]["after_dg_kcal_mol"],
            "synthesizability": synth_res["synthesizability"],
            "avoided_enzymes": avoid_enz,
        },
    ))

    # ------------------------------------------------------------------
    # Step 2: Cloning Assembly (Gibson / Golden Gate / Restriction)
    # ------------------------------------------------------------------
    cname = body.construct_name or f"{vec['name']}_{body.gene_name}_{body.cloning_method}"[:180]
    step2_warns: list[str] = []
    cloning_primers: list[dict[str, Any]] = []
    pcr_targets: list[tuple[str, str, str, int]] = []  # (label, fwd_core, rev_core, amplicon_len)
    insert_interval = [0, len(optimized_dna)]
    rot_vec_feats: list[dict] = list(vec_feats)
    lin_insert_site: int | None = None

    if body.cloning_method in {"gibson", "golden_gate"}:
        # Linearize circular vector at requested site or MCS midpoint so cloning preserves backbone features.
        insert_site = body.vector_insert_site
        if insert_site is None and mcs_start is not None and mcs_end is not None:
            insert_site = (mcs_start + mcs_end) // 2
        if insert_site is not None and insert_site > vec_len:
            raise ApiError(422, "INVALID_INSERT_SITE", f"vector_insert_site ({insert_site}) exceeds vector length ({vec_len}).")
        lin_insert_site = insert_site

        if vec_circular and insert_site is not None and insert_site % vec_len != 0:
            lin_vec_seq, rot_vec_feats = rotate_sequence_and_features(vec_seq, vec_feats, insert_site)
            vec_part = constructs.AssemblyPart(name=vec["name"], sequence=lin_vec_seq, topology="linear")
        elif vec["source_kind"] == "project_sequence" and vec["project_id"] and vec["sequence_id"]:
            vec_part = constructs.AssemblyPart(
                name=vec["name"],
                project_id=vec["project_id"],
                sequence_id=vec["sequence_id"],
                revision=vec["revision"],
            )
        else:
            vec_part = constructs.AssemblyPart(name=vec["name"], sequence=vec_seq, topology="linear")

        ins_part = constructs.AssemblyPart(
            name=body.gene_name,
            sequence=optimized_dna,
            topology="linear",
            cds_start=0,
            cds_end=len(optimized_dna),
            cds_strand=1,
        )

        # Defer project save so we can attach curated vector features, insert CDS annotation, and full parent lineage in 1 revision.
        if body.cloning_method == "gibson":
            asm_res = cloning.design_gibson(
                cloning.GibsonInput(
                    parts=[vec_part, ins_part],
                    circular=vec_circular,
                    conditions=body.conditions,
                ),
                store=store,
            )
        else:
            asm_res = cloning.design_golden_gate(
                cloning.GoldenGateInput(
                    enzyme=body.golden_gate_enzyme,
                    parts=[vec_part, ins_part],
                    circular=vec_circular,
                    mode=body.golden_gate_mode,
                    conditions=body.conditions,
                ),
                store=store,
            )

        for p_plan in asm_res["parts"]:
            if p_plan["name"] == body.gene_name:
                iv = p_plan["construct_interval"]
                insert_interval = [int(iv["start"]), int(iv["end"])]
            for d_key, suffix in (("forward", "F"), ("reverse", "R")):
                pr = p_plan[d_key]
                cloning_primers.append({
                    "name": f"{p_plan['name']}_{suffix}",
                    "role": f"cloning_{body.cloning_method}",
                    "direction": d_key,
                    "sequence": pr["sequence"],
                    "annealing_core": pr.get("annealing_core", pr["sequence"]),
                    "annealing_tm_c": pr.get("annealing_tm_c", pr["tm_c"]),
                    "tm_c": pr["tm_c"],
                    "gc_percent": pr["gc_percent"],
                    "notes": f"{p_plan['name']} {body.cloning_method} amplification",
                })
            amp_len = int(p_plan.get("amplicon_length_bp") or p_plan["part_length_bp"] + 30)
            pcr_targets.append((
                p_plan["name"],
                p_plan["forward"].get("annealing_core") or p_plan["forward"]["sequence"],
                p_plan["reverse"].get("annealing_core") or p_plan["reverse"]["sequence"],
                max(50, min(30_000, amp_len)),
            ))

        for w in asm_res.get("warnings") or []:
            if w != "EXPERIMENTAL_VALIDATION_NOT_PERFORMED":
                step2_warns.append(w)
    else:
        # Restriction-ligation cloning
        if vec["source_kind"] == "project_sequence" and vec["project_id"] and vec["sequence_id"]:
            vec_part = constructs.AssemblyPart(
                name=vec["name"],
                project_id=vec["project_id"],
                sequence_id=vec["sequence_id"],
                revision=vec["revision"],
            )
        else:
            vec_part = constructs.AssemblyPart(name=vec["name"], sequence=vec_seq, topology=vec["topology"])
        ins_part = constructs.AssemblyPart(name=body.gene_name, sequence=optimized_dna, topology="linear")
        asm_res = cloning.design_restriction_cloning(
            cloning.RestrictionCloningInput(
                vector=vec_part,
                insert=ins_part,
                circular=vec_circular,
                enzyme_5p=body.restriction_enzyme_5p,
                enzyme_3p=body.restriction_enzyme_3p,
                mcs_start=mcs_start,
                mcs_end=mcs_end,
                conditions=body.conditions,
            ),
            store=store,
        )
        iv = asm_res["insert_interval_in_construct"]
        insert_interval = [int(iv["start"]), int(iv["end"])]
        e5_name = asm_res["enzyme_5p"]["enzyme"]
        e3_name = asm_res["enzyme_3p"]["enzyme"]
        fwd_p = asm_res["primers"]["forward"]
        rev_p = asm_res["primers"]["reverse"]
        cloning_primers.append({
            "name": f"{body.gene_name}_{e5_name}_F",
            "role": "cloning_restriction_ligation",
            "direction": "forward",
            "sequence": fwd_p["sequence"],
            "annealing_core": fwd_p["annealing_core"],
            "annealing_tm_c": fwd_p["annealing_tm_c"],
            "tm_c": fwd_p["tm_c"],
            "gc_percent": fwd_p["gc_percent"],
            "notes": f"5' {e5_name} ({fwd_p['restriction_site']}) + clamp",
        })
        cloning_primers.append({
            "name": f"{body.gene_name}_{e3_name}_R",
            "role": "cloning_restriction_ligation",
            "direction": "reverse",
            "sequence": rev_p["sequence"],
            "annealing_core": rev_p["annealing_core"],
            "annealing_tm_c": rev_p["annealing_tm_c"],
            "tm_c": rev_p["tm_c"],
            "gc_percent": rev_p["gc_percent"],
            "notes": f"3' {e3_name} ({rev_p['restriction_site']}) + clamp",
        })
        pcr_targets.append((
            body.gene_name,
            fwd_p["annealing_core"],
            rev_p["annealing_core"],
            max(50, min(30_000, int(asm_res["pcr_amplicon_length_bp"]))),
        ))
        for w in asm_res.get("warnings") or []:
            if w != "EXPERIMENTAL_VALIDATION_NOT_PERFORMED":
                step2_warns.append(w)

    construct_seq: str = asm_res["construct_sequence"]
    construct_topo: Literal["circular", "linear"] = "circular" if asm_res.get("circular", True) else "linear"
    construct_len = len(construct_seq)

    # Build enriched construct features (shifted vector backbone features + insert CDS annotation) & persist once with full lineage.
    saved_seq = None
    if body.save_to_project_id and store is not None:
        enriched_features: list[dict[str, Any]] = [
            {
                "type": "CDS",
                "segments": [{"start": insert_interval[0], "end": insert_interval[1], "strand": 1}],
                "qualifiers": {
                    "label": [body.gene_name],
                    "gene": [body.gene_name],
                    "note": [
                        f"Codon-optimized for {body.host} (CAI={opt_res['cai']:.3f}, tags N={body.n_term_tag}/C={body.c_term_tag})"
                    ],
                },
            }
        ]
        if body.cloning_method in {"gibson", "golden_gate"}:
            vec_off = int(asm_res["parts"][0]["construct_interval"]["start"])
            for vf in rot_vec_feats:
                segs = vf.get("segments") or []
                if len(segs) == 1 and not segs[0].get("ref"):
                    ns = int(segs[0]["start"]) + vec_off
                    ne = int(segs[0]["end"]) + vec_off
                    if 0 <= ns < ne <= construct_len:
                        enriched_features.append({**vf, "segments": [{**segs[0], "start": ns, "end": ne}]})
        else:
            c5 = int(asm_res["enzyme_5p"]["cut_position"])
            c3 = int(asm_res["enzyme_3p"]["cut_position"])
            cut_off_3 = int(asm_res["enzyme_3p"]["top_cut_offset"])
            wraps_stuffer = (c5 > c3) and vec_circular
            delta_after_c3 = (insert_interval[1] + cut_off_3) - c3
            for vf in vec_feats:
                segs = vf.get("segments") or []
                if len(segs) != 1 or segs[0].get("ref"):
                    continue
                s, e = int(segs[0]["start"]), int(segs[0]["end"])
                if wraps_stuffer:
                    if s >= c3 and e <= c5 and (e - c3) <= construct_len:
                        enriched_features.append({**vf, "segments": [{**segs[0], "start": s - c3, "end": e - c3}]})
                elif e <= c5 and e <= construct_len:
                    enriched_features.append({**vf, "segments": [{**segs[0], "start": s, "end": e}]})
                elif s >= c3 and (e + delta_after_c3) <= construct_len:
                    enriched_features.append({
                        **vf,
                        "segments": [{**segs[0], "start": s + delta_after_c3, "end": e + delta_after_c3}],
                    })

        lineage_parents = [
            {
                "role": "vector",
                "name": vec["name"],
                "project_id": vec["project_id"],
                "sequence_id": vec["sequence_id"],
                "revision": vec["revision"],
                "preset_id": vec["preset_id"],
                "length_bp": vec_len,
                "sha256": sha256(vec_seq),
                **({"linearized_at": lin_insert_site} if lin_insert_site is not None else {}),
            },
            {
                "role": "insert",
                "name": body.gene_name,
                "project_id": None,
                "sequence_id": None,
                "revision": None,
                "length_bp": len(optimized_dna),
                "sha256": opt_res["dna_sha256"],
            },
        ]
        saved_seq = constructs.save_construct(
            store,
            body.save_to_project_id,
            cname,
            construct_seq,
            construct_topo,
            enriched_features,
            description=f"Pipeline gene-to-plasmid ({body.cloning_method}, host={body.host}): {body.gene_name} in {vec['name']}",
            organism=body.host,
            lineage={
                "operation": body.cloning_method,
                "method": f"pipeline_gene_to_plasmid_{body.cloning_method}_v1",
                "parents": lineage_parents,
                "primers": [
                    {
                        "name": p["name"],
                        "direction": p["direction"],
                        "sequence": p["sequence"],
                        "annealing_tm_c": p.get("annealing_tm_c", p["tm_c"]),
                    }
                    for p in cloning_primers
                ],
                "parameters": {
                    "pipeline": "gene-to-plasmid",
                    "cloning_method": body.cloning_method,
                    "host": body.host,
                    "n_term_tag": body.n_term_tag,
                    "c_term_tag": body.c_term_tag,
                    "cai": opt_res["cai"],
                },
            },
        )
        asm_res["saved_sequence"] = saved_seq
    warnings.extend(step2_warns)
    steps.append(step_record(
        "cloning_assembly",
        f"Cloning Assembly ({body.cloning_method})",
        "warn" if step2_warns else "ok",
        f"Assembled {construct_len} bp {construct_topo} construct '{cname}' via {body.cloning_method} "
        f"({len(cloning_primers)} amplification primers"
        + (f", saved as {saved_seq['id']})." if saved_seq else ")."),
        warnings=step2_warns,
        metrics={
            "method": body.cloning_method,
            "construct_length_bp": construct_len,
            "construct_sha256": asm_res["construct_sha256"],
            "insert_interval": insert_interval,
            "saved_sequence_id": saved_seq["id"] if saved_seq else None,
        },
    ))

    # ------------------------------------------------------------------
    # Step 3: Wet-Lab Oligo Resuspension, PCR Master Mixes & Assembly Molar Mix
    # ------------------------------------------------------------------
    oligo_entries = [
        wetlab.OligoEntry(name=p["name"], sequence=p["sequence"])
        for p in cloning_primers
        if len(p["sequence"]) <= 160
    ]
    oligo_resusp = (
        wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput(oligos=oligo_entries))
        if oligo_entries
        else {"oligo_count": 0, "oligos": []}
    )
    pcr_mixes: list[dict[str, Any]] = []
    for label, f_core, r_core, amp_len in pcr_targets:
        mix = wetlab.calculate_pcr_mix(
            wetlab.PCRMixInput(
                polymerase=body.polymerase,
                forward_primer=f_core,
                reverse_primer=r_core,
                amplicon_length_bp=amp_len,
                reaction_count=body.reaction_count,
            )
        )
        pcr_mixes.append({"target": label, "amplicon_length_bp": amp_len, "mix": mix})

    if body.cloning_method in {"gibson", "golden_gate"}:
        asm_method: Literal["gibson", "golden_gate"] = "gibson" if body.cloning_method == "gibson" else "golden_gate"
        asm_mix = wetlab.calculate_assembly_mix(
            wetlab.AssemblyMixInput(
                method=asm_method,
                vector_name=vec["name"],
                vector_length_bp=max(200, vec_len),
                vector_conc_ng_ul=body.vector_conc_ng_ul,
                vector_mass_ng=body.vector_mass_ng,
                inserts=[
                    wetlab.AssemblyFragmentInput(
                        name=body.gene_name,
                        length_bp=max(20, len(optimized_dna)),
                        conc_ng_ul=body.insert_conc_ng_ul,
                        molar_ratio=body.insert_molar_ratio,
                    )
                ],
                golden_gate_enzyme=f"{body.golden_gate_enzyme}-HFv2" if body.golden_gate_enzyme == "BsaI" else body.golden_gate_enzyme,
            )
        )
    else:
        # T4 DNA ligation molar calculation (standard 1:3 vector:insert ratio in 20 uL).
        v_pmol = (body.vector_mass_ng * 1000.0) / (max(1, vec_len) * 650.0)
        lig_ratio = max(body.insert_molar_ratio, 3.0)
        i_pmol = v_pmol * lig_ratio
        i_ng = (i_pmol * len(optimized_dna) * 650.0) / 1000.0
        v_ul = round(body.vector_mass_ng / body.vector_conc_ng_ul, 2)
        i_ul = round(i_ng / body.insert_conc_ng_ul, 2)
        water_ul = round(20.0 - 2.0 - 1.0 - v_ul - i_ul, 2)
        asm_mix = {
            "method": "wetlab_t4_ligation_molar_calculator_v1",
            "assembly_type": "restriction_ligation",
            "total_volume_ul": 20.0,
            "total_dna_pmol": round(v_pmol + i_pmol, 4),
            "total_dna_volume_ul": round(v_ul + i_ul, 2),
            "water_volume_ul": water_ul,
            "volume_feasible": water_ul >= 0,
            "dna_components": [
                {"role": "vector", "name": vec["name"], "length_bp": vec_len, "molar_ratio": 1.0,
                 "amount_pmol": round(v_pmol, 4), "required_ng": round(body.vector_mass_ng, 2), "volume_ul": v_ul},
                {"role": "insert", "name": body.gene_name, "length_bp": len(optimized_dna), "molar_ratio": lig_ratio,
                 "amount_pmol": round(i_pmol, 4), "required_ng": round(i_ng, 2), "volume_ul": i_ul},
            ],
            "reagents": [
                {"component": "10X T4 DNA Ligase Buffer", "volume_ul": 2.0},
                {"component": "T4 DNA Ligase (400 U/µL)", "volume_ul": 1.0},
                {"component": "Nuclease-free water", "volume_ul": max(0.0, water_ul)},
            ],
            "incubation_protocol": "16 °C overnight or 22 °C for 10–30 min, followed by 65 °C 10 min heat inactivation.",
            "warnings": ["DNA_VOLUME_EXCEEDS_TOTAL_REACTION_VOLUME"] if water_ul < 0 else [],
            "validation": "untested",
        }

    step3_warns = [w for w in asm_mix.get("warnings", []) if w != "EXPERIMENTAL_VALIDATION_NOT_PERFORMED"]
    warnings.extend(step3_warns)
    steps.append(step_record(
        "wetlab_prep",
        "Wet-Lab Primers, PCR Mix & Assembly Molar Ratios",
        "warn" if step3_warns else "ok",
        f"Prepared {len(cloning_primers)} cloning oligos, {len(pcr_mixes)} {body.polymerase} PCR master mix(es), "
        f"and {body.cloning_method} molar assembly recipe (total DNA {asm_mix['total_dna_pmol']:.4f} pmol).",
        warnings=step3_warns,
        metrics={
            "cloning_oligo_count": len(cloning_primers),
            "pcr_reaction_plans": len(pcr_mixes),
            "assembly_volume_feasible": asm_mix["volume_feasible"],
        },
    ))

    # ------------------------------------------------------------------
    # Step 4: Full-Length Sequencing Verification Plan (Universal + Walking)
    # ------------------------------------------------------------------
    seq_plan = build_sequencing_verification_plan(
        construct_seq,
        construct_topo,
        cname,
        read_length_bp=body.sequencing_read_length_bp,
        conditions=body.conditions,
    )
    step4_warns = list(seq_plan["warnings"])
    cov_1x_frac = seq_plan["coverage_summary"]["covered_1x_fraction"]
    if cov_1x_frac < 0.95:
        step4_warns.append("INCOMPLETE_SEQUENCING_COVERAGE_PLAN")
    warnings.extend(step4_warns)
    steps.append(step_record(
        "sequencing_plan",
        "Universal + Primer-Walking Verification Plan",
        "warn" if step4_warns else "ok",
        f"Matched {seq_plan['universal_count']} stock universal primer(s) and designed "
        f"{seq_plan['walking_count']} walking primer(s); predicted 1x coverage {cov_1x_frac * 100:.1f}% "
        f"(bidirectional {seq_plan['coverage_summary']['bidirectional_fraction'] * 100:.1f}%).",
        warnings=step4_warns,
        metrics={
            "universal_primers": seq_plan["universal_count"],
            "walking_primers": seq_plan["walking_count"],
            "covered_1x_fraction": cov_1x_frac,
            "bidirectional_fraction": seq_plan["coverage_summary"]["bidirectional_fraction"],
        },
    ))

    # Aggregate full order table: cloning amplification primers + newly designed walking primers
    # (stock universal primers are listed separately and annotated so users avoid re-ordering freezer stock).
    order_primers: list[dict[str, Any]] = list(cloning_primers)
    for wp in seq_plan["walking_primers_designed"]:
        order_primers.append({
            "name": wp["name"],
            "role": "sequencing_walking",
            "direction": wp["direction"],
            "sequence": wp["sequence"],
            "tm_c": wp["tm_c"],
            "gc_percent": wp["gc_percent"],
            "notes": f"Sanger walking primer covering [{wp['usable_read_start']}, {wp['usable_read_end']})",
        })
    primers_csv = primers_to_csv(order_primers)

    saved_primer_pairs: list[dict[str, Any]] = []
    if body.save_primers_to_library and body.save_to_project_id and store is not None:
        for p_idx in range(0, len(cloning_primers) - 1, 2):
            pf, pr = cloning_primers[p_idx], cloning_primers[p_idx + 1]
            if pf.get("direction") == "forward" and pr.get("direction") == "reverse":
                p_name = str(pf.get("name") or f"{cname}_Pair{p_idx // 2 + 1}").removesuffix("_F")
                saved_pair = primer_library.create_custom_pair(
                    store,
                    body.save_to_project_id,
                    primer_library.CustomPairInput(
                        name=p_name[:120],
                        forward=str(pf["sequence"]),
                        reverse=str(pr["sequence"]),
                        sequence_id=saved_seq["id"] if isinstance(saved_seq, dict) else None,
                        revision=saved_seq["revision"] if isinstance(saved_seq, dict) else None,
                        tags=[body.cloning_method, "pipeline"],
                        notes=f"Auto-saved from gene-to-plasmid ({cname})",
                    ),
                )
                saved_primer_pairs.append(saved_pair)

    all_warns_dedup = sorted(set(warnings))
    blocking_warnings = [
        w for w in all_warns_dedup
        if "DOMESTICATION_REQUIRED" in w
        or "INTERNAL_TYPE_IIS_SITE" in w
        or "FRAMESHIFT" in w
        or "FRAME_SHIFT" in w
    ]
    execution_readiness: Literal["ready", "blocked_requires_action"] = (
        "blocked_requires_action" if blocking_warnings else "ready"
    )
    if body.strict_gate and blocking_warnings:
        for st_row in steps:
            if st_row["id"] == "cloning_assembly" and st_row["status"] == "warn":
                st_row["status"] = "failed"

    overall_status: Literal["ok", "warn", "degraded", "failed"] = (
        "failed"
        if any(s["status"] == "failed" for s in steps)
        else ("warn" if any(s["status"] == "warn" for s in steps) else "ok")
    )
    steps.append(step_record(
        "summary_report",
        "Structured RUO Summary Report",
        "ok",
        f"Generated deterministic RUO JSON/HTML report and spreadsheet-safe order CSV ({len(order_primers)} oligos to synthesize).",
    ))

    result: dict[str, Any] = {
        "schema": PIPELINE_SCHEMA,
        "pipeline": "gene-to-plasmid",
        "overall_status": overall_status,
        "execution_readiness": execution_readiness,
        "blocking_warnings": blocking_warnings,
        "validation": "untested",
        "summary_text": (
            f"{body.gene_name} ({opt_res['protein_length_aa']} aa) -> {cname} ({construct_len} bp {construct_topo}) "
            f"via {body.cloning_method}; {len(order_primers)} oligos to order + {seq_plan['universal_count']} stock universal primer(s); "
            f"predicted 1x verification coverage {cov_1x_frac * 100:.1f}%."
        ),
        "overview": {
            "gene_name": body.gene_name,
            "vector_name": vec["name"],
            "vector_source": vec["source_kind"],
            "vector_provenance": vec.get("provenance"),
            "host": body.host,
            "cloning_method": body.cloning_method,
            "construct_name": cname,
            "construct_length_bp": construct_len,
            "construct_topology": construct_topo,
            "construct_sha256": asm_res["construct_sha256"],
            "insert_interval": insert_interval,
            "saved_sequence": saved_seq,
            "saved_primer_pairs": saved_primer_pairs,
            "execution_readiness": execution_readiness,
            "blocking_warning_count": len(blocking_warnings),
            "oligos_to_order_count": len(order_primers),
            "stock_universal_primers_count": seq_plan["universal_count"],
            "predicted_seq_coverage_1x_fraction": cov_1x_frac,
        },
        "steps": steps,
        "codon_optimization": opt_res,
        "synthesis_complexity": synth_res,
        "cloning_assembly": asm_res,
        "wetlab": {
            "oligo_resuspension": oligo_resusp,
            "pcr_master_mixes": pcr_mixes,
            "assembly_mix": asm_mix,
        },
        "sequencing_plan": seq_plan,
        "order_primers": order_primers,
        "primers_csv": primers_csv,
        "warnings": all_warns_dedup,
    }
    result["report_html"] = render_pipeline_html(result)
    return result


# ===========================================================================
# Pipeline 2: mutagenesis-to-verify
# ===========================================================================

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


# ===========================================================================
# Pipeline 3: qpcr-assay-to-qc
# ===========================================================================

class QpcrAssayToQcInput(StrictModel):
    stage: Literal["design", "qc", "full"] = "full"

    # Stage A (Design) inputs — single gene/mRNA OR multi-isoform RT-PCR
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    sequence_id: str | None = Field(default=None, min_length=1, max_length=128)
    revision: int | None = Field(default=None, ge=1)
    catalog_accession: str | None = Field(default=None, min_length=2, max_length=64)
    sequence: str | None = Field(default=None, min_length=40, max_length=100_000)
    name: Name = "qPCR_Target"
    exon_boundaries: list[int] | None = Field(default=None, max_length=200)
    require_exon_junction: bool = False
    pick_internal_oligo: bool = False
    product_min: int = Field(default=70, ge=40, le=5000)
    product_max: int = Field(default=200, ge=50, le=8000)
    tm_min: float = Field(default=58.0, ge=40.0, le=78.0)
    tm_opt: float = Field(default=60.0, ge=42.0, le=80.0)
    tm_max: float = Field(default=63.0, ge=45.0, le=85.0)
    max_candidates: int = Field(default=5, ge=1, le=20)

    # Multi-isoform RT-PCR mode
    isoforms: list[dict[str, Any]] | None = Field(default=None, min_length=2, max_length=12)
    isoform_mode: Literal["specific", "discriminating"] = "specific"
    target_isoform_index: int = Field(default=0, ge=0, le=11)

    # Local BLAST+ specificity screening
    reference_release_id: str | None = Field(default=None, min_length=1, max_length=128)
    max_off_target_mismatches: int = Field(default=2, ge=0, le=3)

    # Wet-lab & saving preferences
    polymerase: Literal["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"] = "Taq"
    reaction_count: int = Field(default=12, ge=1, le=384)
    save_to_project_id: str | None = Field(default=None, min_length=1, max_length=128)
    save_pair_name: Name | None = None
    conditions: thermo.Conditions = Field(default_factory=thermo.Conditions)

    # Stage B (QC) inputs
    qpcr_experiment: dict[str, Any] | None = None
    xlsx_base64: str | None = Field(default=None, min_length=16, max_length=12_000_000)
    xlsx_mapping: dict[str, Any] | None = None
    rdml_base64: str | None = Field(default=None, min_length=16, max_length=12_000_000)
    rdml_selection: dict[str, Any] | None = None

    # Melt curves & theoretical Tm comparison
    melt_curves: list[dict[str, Any]] | None = Field(default=None, min_length=1, max_length=48)
    expected_amplicon_sequence: str | None = Field(default=None, min_length=10, max_length=20_000)
    expected_amplicon_tm_c: float | None = Field(default=None, ge=40.0, le=105.0)
    melt_tm_tolerance_c: float = Field(default=3.0, ge=0.5, le=10.0)
    target_assay_name: str | None = Field(default=None, min_length=1, max_length=100)

    # Standard curve efficiency (optional)
    standard_curve: dict[str, Any] | None = None

    # Evidence archiving, status gating & frozen report generation
    archive_evidence: bool = True
    archive_label: str = Field(default="", max_length=200)
    saved_pair_id: str | None = Field(default=None, min_length=1, max_length=128)
    generate_frozen_report: bool = True
    require_quantification: bool = Field(
        default=False,
        description="If true, require complete non-calibrator relative quantification before archiving measurements.",
    )
    sort_melt_by_temperature: bool = Field(
        default=False,
        description="Opt-in temperature sorting for raw instrument melt exports with minor temperature order reversals.",
    )

    @model_validator(mode="after")
    def validate_stage_inputs(self):
        if self.product_min > self.product_max:
            raise ValueError("product_min cannot exceed product_max.")
        if not (self.tm_min <= self.tm_opt <= self.tm_max):
            raise ValueError("Require tm_min <= tm_opt <= tm_max.")
        if self.stage in {"design", "full"}:
            has_single = bool((self.project_id and self.sequence_id) or self.catalog_accession or self.sequence)
            has_iso = bool(self.isoforms)
            if has_single == has_iso:
                raise ValueError("Design stage requires either single-gene template OR isoforms list (not both).")
        if self.stage in {"qc", "full"}:
            plate_sources = sum(bool(x) for x in (self.qpcr_experiment, self.xlsx_base64, self.rdml_base64))
            if plate_sources != 1:
                raise ValueError("QC stage requires exactly one measured plate source: qpcr_experiment, xlsx_base64, or rdml_base64.")
            if self.xlsx_base64 and not self.xlsx_mapping:
                raise ValueError("xlsx_base64 requires xlsx_mapping.")
            if self.rdml_base64 and not self.rdml_selection:
                raise ValueError("rdml_base64 requires rdml_selection.")
        return self


def _resolve_qpcr_template(body: QpcrAssayToQcInput, store: Store | None) -> dict[str, Any]:
    if body.catalog_accession:
        for entry in engines.templates():
            if entry["accession"] == body.catalog_accession:
                exons = entry.get("exons") or []
                return {
                    "id": entry["accession"],
                    "name": entry["name"],
                    "revision": 1,
                    "sequence": entry["sequence"],
                    "sha256": entry["sha256"],
                    "topology": "linear",
                    "features": [
                        {"type": "exon", "segments": [{"start": ex["start"], "end": ex["end"], "strand": 1}], "qualifiers": {}}
                        for ex in exons
                    ],
                    "source": {"accession_version": entry["accession"], "molecule_type": "mRNA"},
                }
        raise ApiError(404, "CATALOG_ACCESSION_NOT_FOUND", f"Catalog transcript '{body.catalog_accession}' was not found.")
    if body.project_id and body.sequence_id:
        if store is None:
            raise ApiError(422, "WORKSPACE_REQUIRED", "A local workspace is required to load project sequence_id.")
        with store.tx() as db:
            return sequences.get_revision(db, body.sequence_id, body.revision, body.project_id)
    assert body.sequence is not None
    clean = sequences.normalized(body.sequence.replace("U", "T").replace("u", "t"))
    return {
        "id": f"inline-{sha256(clean)[:12]}",
        "name": body.name,
        "revision": 1,
        "sequence": clean,
        "sha256": sha256(clean),
        "topology": "linear",
        "features": [],
        "source": {},
    }


def _extract_amplicon_from_pair(seq: str, fwd: str, rev: str, prod_min: int, prod_max: int) -> tuple[str | None, int | None]:
    sim = engines.simulate_pcr(
        seq,
        fwd,
        rev,
        topology="linear",
        product_min=max(20, prod_min - 20),
        product_max=min(20_000, prod_max + 200),
        max_mismatches=0,
        include_amplicon_sequence=True,
    )
    prods = sim.get("products") or []
    if prods:
        p0 = prods[0]
        return p0.get("amplicon_sequence"), int(p0["length_bp"])
    return None, None


def run_qpcr_assay_to_qc(body: QpcrAssayToQcInput, store: Store | None = None) -> dict[str, Any]:
    """Execute Pipeline 3: qPCR/isoform primer design -> BLAST+ specificity -> measured plate QC & frozen report."""
    if body.rdml_selection is not None and not isinstance(
        body.rdml_selection.get("estimate_cq_from_raw_adp", False), bool
    ):
        raise ApiError(422, "INVALID_RDML_SELECTION", "estimate_cq_from_raw_adp must be a boolean.")
    effective_pid = body.save_to_project_id or body.project_id
    needs_write = bool(
        body.save_to_project_id
        or (body.stage in {"qc", "full"} and (body.archive_evidence or body.generate_frozen_report) and effective_pid)
    )
    if needs_write and effective_pid:
        ensure_active_project_if_set(store, effective_pid, purpose="save qPCR assay, evidence, or report")

    steps: list[dict[str, Any]] = []
    warnings: list[str] = []
    order_primers: list[dict[str, Any]] = []

    design_payload: dict[str, Any] | None = None
    qc_payload: dict[str, Any] | None = None

    top_fwd: str | None = None
    top_rev: str | None = None
    top_probe: str | None = None
    amplicon_seq: str | None = body.expected_amplicon_sequence
    amplicon_len: int | None = len(amplicon_seq) if amplicon_seq else None
    theo_amplicon: dict[str, Any] | None = None
    theo_tm_c: float | None = body.expected_amplicon_tm_c
    saved_pair_id: str | None = body.saved_pair_id
    spec_run_id: str | None = None
    template_meta_for_report: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Stage A: qPCR / Isoform Primer Design + BLAST+ Specificity + Thermo + Mix
    # ------------------------------------------------------------------
    if body.stage in {"design", "full"}:
        design_res: dict[str, Any] | None = None
        design_mode = "isoform_rt_pcr" if body.isoforms is not None else "single_gene_qpcr"
        target_seq_for_amp = ""
        design_error: str | None = None

        if body.isoforms is not None:
            iso_in = isoform_pcr.IsoformPCRInput.model_validate({
                "isoforms": body.isoforms,
                "mode": body.isoform_mode,
                "target_isoform_index": body.target_isoform_index,
                "product_min": body.product_min,
                "product_max": body.product_max,
                "target_tm_c": body.tm_opt,
                "max_candidates": body.max_candidates,
                "conditions": body.conditions.model_dump(mode="json"),
            })
            design_res = isoform_pcr.design_isoform_rt_pcr(iso_in, store=store)
            cands = design_res.get("candidates") or []
            # Resolve target isoform sequence to extract amplicon sequence for theoretical Tm.
            target_iso_entry = body.isoforms[body.target_isoform_index]
            if target_iso_entry.get("sequence"):
                target_seq_for_amp = sequences.normalized(str(target_iso_entry["sequence"]).replace("U", "T"))
            elif target_iso_entry.get("project_id") and target_iso_entry.get("sequence_id") and store is not None:
                with store.tx() as db:
                    r_iso = sequences.get_revision(
                        db, str(target_iso_entry["sequence_id"]), target_iso_entry.get("revision"), str(target_iso_entry["project_id"])
                    )
                target_seq_for_amp = sequences.normalized(r_iso["sequence"])
            template_meta_for_report = {
                "id": f"isoform-{body.target_isoform_index}",
                "name": design_res["isoforms"][body.target_isoform_index]["name"],
                "revision": 1,
                "sha256": design_res["isoforms"][body.target_isoform_index]["sha256"],
            }
            if cands:
                top = cands[0]
                top_fwd = top["forward"]["sequence"]
                top_rev = top["reverse"]["sequence"]
                if target_seq_for_amp:
                    amplicon_seq, amplicon_len = _extract_amplicon_from_pair(
                        target_seq_for_amp, top_fwd, top_rev, body.product_min, body.product_max
                    )
                order_primers.append({
                    "name": f"{body.name}_Iso_F", "role": "qpcr_isoform", "direction": "forward",
                    "sequence": top_fwd, "tm_c": top["forward"]["tm_c"], "gc_percent": top["forward"]["gc_percent"],
                    "notes": f"Isoform {body.isoform_mode} rank 1",
                })
                order_primers.append({
                    "name": f"{body.name}_Iso_R", "role": "qpcr_isoform", "direction": "reverse",
                    "sequence": top_rev, "tm_c": top["reverse"]["tm_c"], "gc_percent": top["reverse"]["gc_percent"],
                    "notes": f"Isoform {body.isoform_mode} rank 1",
                })
        else:
            rec = _resolve_qpcr_template(body, store)
            target_seq_for_amp = rec["sequence"]
            template_meta_for_report = {
                "id": rec.get("id"),
                "name": rec.get("name", body.name),
                "revision": rec.get("revision", 1),
                "sha256": rec["sha256"],
            }
            p_params = engines.DesignParams(
                profile="short-qpcr-v1",
                product_size_bp=engines.ProductRange(min=body.product_min, max=body.product_max),
                tm_celsius=engines.TmRange(min=body.tm_min, opt=body.tm_opt, max=body.tm_max),
                require_exon_junction=body.require_exon_junction,
                exon_boundaries=body.exon_boundaries,
                pick_internal_oligo=body.pick_internal_oligo,
                candidate_count=body.max_candidates,
                conditions=body.conditions,
            )
            cap = engines.capabilities()["primer3"]
            if not cap["available"]:
                raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable", {"missing": cap["missing"]})
            try:
                engines.validate_design(rec, p_params)
                design_res = engines.design(rec, p_params, run_tool)
                design_res.pop("raw_input", None)
                design_res.pop("raw_output", None)
            except (ValueError, RuntimeError) as exc:
                design_error = str(exc)
                design_res = {"candidates": [], "error": design_error}

            cands = design_res.get("candidates") or []
            if cands:
                top = cands[0]
                top_fwd = top["forward"].get("order_sequence") or top["forward"]["sequence"]
                top_rev = top["reverse"].get("order_sequence") or top["reverse"]["sequence"]
                top_probe = top.get("probe", {}).get("sequence")
                amplicon_len = int(top["product_length"])
                amp_s = int(top["forward"]["start"])
                amp_e = int(top["reverse"]["end"])
                if 0 <= amp_s < amp_e <= len(target_seq_for_amp):
                    amplicon_seq = target_seq_for_amp[amp_s:amp_e]
                else:
                    amplicon_seq, _ = _extract_amplicon_from_pair(
                        target_seq_for_amp, top_fwd, top_rev, body.product_min, body.product_max
                    )
                order_primers.append({
                    "name": f"{body.name}_qPCR_F", "role": "qpcr_primer", "direction": "forward",
                    "sequence": top_fwd, "tm_c": top["forward"]["tm_c"], "gc_percent": top["forward"]["gc_percent"],
                    "notes": f"Product {amplicon_len} bp" + (" (exon-junction)" if body.require_exon_junction else ""),
                })
                order_primers.append({
                    "name": f"{body.name}_qPCR_R", "role": "qpcr_primer", "direction": "reverse",
                    "sequence": top_rev, "tm_c": top["reverse"]["tm_c"], "gc_percent": top["reverse"]["gc_percent"],
                    "notes": f"Product {amplicon_len} bp",
                })
                if top_probe:
                    order_primers.append({
                        "name": f"{body.name}_TaqMan_P", "role": "qpcr_probe", "direction": "probe",
                        "sequence": top_probe, "tm_c": top["probe"]["tm_c"], "gc_percent": top["probe"]["gc_percent"],
                        "notes": "5'-FAM / 3'-BHQ1 TaqMan hydrolysis probe",
                    })

        if top_fwd and top_rev:
            # Optional persistence of top candidate pair to project library
            saved_design_run_id: str | None = None
            if body.save_to_project_id and store is not None and design_res is not None:
                pair_label = body.save_pair_name or f"{body.name}_qPCR"
                if design_mode == "single_gene_qpcr":
                    saved_design_run_id, saved_pair_id = primer_library.save_sync_design_pair(
                        store,
                        body.save_to_project_id,
                        template_meta_for_report or {"name": body.name, "revision": 1, "sha256": sha256(target_seq_for_amp)},
                        design_res,
                        pair_label,
                        ["qpcr", "pipeline"],
                    )
                else:
                    # Wrap isoform top candidate in primer_design structure so saved_pairs + frozen reports work seamlessly.
                    iso_cand = design_res["candidates"][0]
                    compat_result = {
                        "engine": {"name": "isoform_rt_pcr", "version": __version__},
                        "parameters": {"mode": body.isoform_mode, "target_isoform_index": body.target_isoform_index},
                        "candidates": [{
                            "rank": 1,
                            "forward": iso_cand["forward"],
                            "reverse": iso_cand["reverse"],
                            "product_length": amplicon_len or body.product_min,
                        }],
                    }
                    saved_design_run_id, saved_pair_id = primer_library.save_sync_design_pair(
                        store,
                        body.save_to_project_id,
                        template_meta_for_report or {"name": body.name, "revision": 1, "sha256": sha256(top_fwd + top_rev)},
                        compat_result,
                        pair_label,
                        ["qpcr", "isoform", "pipeline"],
                    )
            steps.append(step_record(
                "qpcr_primer_design",
                f"qPCR Primer Design ({design_mode})",
                "ok",
                f"Selected rank-1 qPCR pair ({len(design_res['candidates'])} candidates; amplicon {amplicon_len or '?'} bp"
                + (", +TaqMan probe" if top_probe else "")
                + (f", saved pair {saved_pair_id})." if saved_pair_id else ")."),
                metrics={
                    "mode": design_mode,
                    "candidate_count": len(design_res["candidates"]),
                    "amplicon_length_bp": amplicon_len,
                    "has_probe": bool(top_probe),
                    "saved_pair_id": saved_pair_id,
                    "design_run_id": saved_design_run_id,
                },
            ))
        else:
            d_warn = "NO_PRIMER_CANDIDATES_FOUND"
            warnings.append(d_warn)
            steps.append(step_record(
                "qpcr_primer_design",
                f"qPCR Primer Design ({design_mode})",
                "degraded",
                f"No primer pairs satisfied the constraints ({design_error or 'relax Tm, product range, or exon constraints'}).",
                warnings=[d_warn],
                metrics={"mode": design_mode, "candidate_count": 0},
            ))

        # Step A2: Local BLAST+ Specificity Check
        spec_res: dict[str, Any] | None = None
        if top_fwd and top_rev and body.reference_release_id:
            if store is None:
                warnings.append("SPECIFICITY_SKIPPED_NO_WORKSPACE")
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "skipped",
                    "Skipped BLAST+ screening because no local workspace was supplied.",
                    warnings=["SPECIFICITY_SKIPPED_NO_WORKSPACE"],
                ))
            elif not references.capability(store=store)["available"]:
                warnings.append("BLAST_UNAVAILABLE")
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "degraded",
                    "Local BLAST+ executables are unavailable; specificity not screened.",
                    warnings=["BLAST_UNAVAILABLE"],
                ))
            else:
                spec_args: dict[str, Any] = {
                    "reference_release_id": body.reference_release_id,
                    "forward": top_fwd,
                    "reverse": top_rev,
                    "product_min": max(30, body.product_min - 30),
                    "product_max": max(2000, body.product_max + 500),
                    "max_mismatches": body.max_off_target_mismatches,
                    "max_gaps": 0,
                }
                if body.save_to_project_id:
                    spec_args["project_id"] = body.save_to_project_id
                    if template_meta_for_report is not None:
                        spec_args["template"] = template_meta_for_report
                spec_res = references.check_specificity_sync(store, spec_args, run_tool)
                spec_run_id = spec_res.get("saved_run_id")
                prods = spec_res.get("products") or []
                sp_warns: list[str] = []
                if len(prods) > 1:
                    sp_warns.append("MULTIPLE_BLAST_AMPLICONS_DETECTED")
                elif len(prods) == 0:
                    sp_warns.append("NO_BLAST_PRODUCT_IN_REFERENCE_PANEL")
                warnings.extend(sp_warns)
                steps.append(step_record(
                    "specificity_blast",
                    "Local BLAST+ Specificity Screening",
                    "warn" if sp_warns else "ok",
                    f"BLAST+ ({spec_res['engine']['version']}) observed {len(spec_res['hits'])} hit(s) and "
                    f"{len(prods)} predicted amplicon(s) against release {body.reference_release_id}.",
                    warnings=sp_warns,
                    metrics={
                        "hit_count": len(spec_res["hits"]),
                        "product_count": len(prods),
                        "saved_run_id": spec_run_id,
                    },
                ))
        else:
            reason = "No primer pair available" if not (top_fwd and top_rev) else "No reference_release_id provided"
            steps.append(step_record(
                "specificity_blast",
                "Local BLAST+ Specificity Screening",
                "skipped",
                f"Skipped BLAST+ screening ({reason}).",
            ))

        # Step A3: Theoretical Amplicon Tm + Wet-lab PCR Mix
        pcr_mix_res: dict[str, Any] | None = None
        if amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.upper()):
            theo_amplicon = thermo.predict_amplicon_thermo(amplicon_seq.upper(), body.conditions)
            theo_tm_c = float(theo_amplicon["amplicon_tm_c"])
        if top_fwd and top_rev:
            pcr_mix_res = wetlab.calculate_pcr_mix(
                wetlab.PCRMixInput(
                    polymerase=body.polymerase,
                    forward_primer=top_fwd,
                    reverse_primer=top_rev,
                    amplicon_length_bp=max(50, min(30_000, amplicon_len or body.product_max)),
                    reaction_count=body.reaction_count,
                )
            )
            steps.append(step_record(
                "amplicon_thermo_and_mix",
                "Theoretical Amplicon Tm & Master Mix",
                "ok",
                f"Predicted amplicon Tm={f'{theo_tm_c:.2f} °C' if theo_tm_c is not None else 'N/A'}; "
                f"{body.polymerase} master mix ready ({body.reaction_count} rxns, Ta={pcr_mix_res['recommended_anneal_tm_c']} °C).",
                metrics={
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "amplicon_gc_percent": theo_amplicon.get("amplicon_gc_percent") if theo_amplicon else None,
                    "recommended_anneal_tm_c": pcr_mix_res["recommended_anneal_tm_c"],
                },
            ))
        else:
            steps.append(step_record(
                "amplicon_thermo_and_mix",
                "Theoretical Amplicon Tm & Master Mix",
                "skipped",
                "Skipped theoretical amplicon Tm & PCR mix because no primer pair was designed.",
            ))

        design_payload = {
            "mode": design_mode,
            "design_result": design_res,
            "selected_pair": (
                {"forward": top_fwd, "reverse": top_rev, **({"probe": top_probe} if top_probe else {}), "amplicon_length_bp": amplicon_len}
                if (top_fwd and top_rev)
                else None
            ),
            "specificity": spec_res,
            "theoretical_amplicon": theo_amplicon,
            "theoretical_amplicon_tm_c": theo_tm_c,
            "pcr_mix": pcr_mix_res,
            "saved_pair_id": saved_pair_id,
        }

    # ------------------------------------------------------------------
    # Stage B: Measured Plate QC + Melt Tm Match + Standard Curve + Archive/Report
    # ------------------------------------------------------------------
    if body.stage in {"qc", "full"}:
        # Resolve theoretical amplicon Tm if running QC-only with expected_amplicon_sequence
        if theo_tm_c is None and amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.strip().upper()):
            theo_amplicon = thermo.predict_amplicon_thermo(amplicon_seq.strip().upper(), body.conditions)
            theo_tm_c = float(theo_amplicon["amplicon_tm_c"])

        # Step B1: Import & analyze measured plate (.xlsx / .rdml / direct JSON)
        import_provenance: dict[str, Any] = {"source": "direct_json"}
        raw_source_bytes: bytes | None = None
        raw_source_filename: str | None = None
        raw_source_format: str | None = None
        if body.xlsx_base64 is not None:
            assert body.xlsx_mapping is not None
            try:
                raw_xlsx = base64.b64decode(body.xlsx_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ApiError(422, "INVALID_BASE64", "xlsx_base64 is not valid base64.") from exc
            conv = lab_excel.convert_qpcr_xlsx(raw_xlsx, body.xlsx_mapping)
            measurement = conv["measurement"]
            import_provenance = {"source": "xlsx", **conv["provenance"]}
            raw_source_bytes = raw_xlsx
            raw_source_filename = f"{body.name}_plate.xlsx"
            raw_source_format = "xlsx"
        elif body.rdml_base64 is not None:
            assert body.rdml_selection is not None
            try:
                raw_rdml = base64.b64decode(body.rdml_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ApiError(422, "INVALID_BASE64", "rdml_base64 is not valid base64.") from exc
            sel = body.rdml_selection
            allowed_rdml_keys = {
                "experiment",
                "run",
                "reference_assay",
                "reference_assays",
                "calibrator_sample_id",
                "assume_equal_doubling",
                "reference_stability_confirmed",
                "efficiency_percent",
                "qc",
                "biological_groups",
                "control_biological_group",
                "estimate_cq_from_raw_adp",
            }
            unknown_rdml_keys = sorted(set(sel) - allowed_rdml_keys)
            if unknown_rdml_keys:
                raise ApiError(
                    422,
                    "INVALID_RDML_SELECTION",
                    f"Unsupported rdml_selection field(s): {', '.join(unknown_rdml_keys)}.",
                    {"unknown_fields": unknown_rdml_keys},
                )
            try:
                conv = lab_instruments.convert_rdml(
                    raw_rdml,
                    experiment=str(sel["experiment"]),
                    run=str(sel["run"]),
                    reference_assay=str(sel["reference_assay"]) if sel.get("reference_assay") is not None else None,
                    reference_assays=list(sel["reference_assays"]) if sel.get("reference_assays") is not None else None,
                    calibrator_sample_id=str(sel["calibrator_sample_id"]),
                    assume_equal_doubling=sel.get("assume_equal_doubling"),
                    reference_stability_confirmed=sel.get("reference_stability_confirmed"),
                    efficiency_percent=sel.get("efficiency_percent"),
                    qc=sel.get("qc"),
                    biological_groups=sel.get("biological_groups"),
                    control_biological_group=sel.get("control_biological_group"),
                    estimate_cq_from_raw_adp=sel.get("estimate_cq_from_raw_adp", False),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError(422, "INVALID_RDML", str(exc)) from None
            measurement = dict(conv["measurement"])
            import_provenance = {"source": "rdml", **conv["provenance"]}
            raw_source_bytes = raw_rdml
            raw_source_filename = f"{body.name}_plate.rdml"
            raw_source_format = "rdml"
        else:
            assert body.qpcr_experiment is not None
            measurement = dict(body.qpcr_experiment)

        requested_refs: list[str] = []
        if isinstance(measurement.get("reference_assays"), list) and measurement["reference_assays"]:
            requested_refs = [str(r) for r in measurement["reference_assays"]]
        elif measurement.get("reference_assay"):
            requested_refs = [str(measurement["reference_assay"])]

        validated_exp = qpcr_experiment.QpcrExperiment.model_validate(measurement)
        exp_res = qpcr_experiment.analyze_experiment(validated_exp)
        applied_refs = list(exp_res["reference_assays_used"])
        if requested_refs and set(applied_refs) != set(requested_refs):
            raise ApiError(
                422,
                "REFERENCE_ASSAYS_MISMATCH",
                f"Requested reference assays {requested_refs} do not match applied reference assays {applied_refs}.",
            )

        plate_anomalies = qpcr_experiment.plate_qc_anomalies(exp_res)
        warnings.extend(plate_anomalies)
        steps.append(step_record(
            "measured_plate_qc",
            f"Measured qPCR Plate Analysis ({import_provenance['source']})",
            "failed" if plate_anomalies else "ok",
            f"Analyzed {len(validated_exp.wells)} wells across {len(exp_res['groups'])} sample/assay group(s) "
            f"and {len(exp_res['comparisons'])} relative comparison(s); {len(plate_anomalies)} blocking anomaly(ies).",
            warnings=plate_anomalies,
            metrics={
                "source": import_provenance["source"],
                "well_count": len(validated_exp.wells),
                "comparison_count": len(exp_res["comparisons"]),
                "blocking_anomaly_count": len(plate_anomalies),
            },
        ))

        # Step B2: Measured Melt Curve vs Theoretical Amplicon Tm Comparison
        melt_res_dict: dict[str, Any] | None = None
        melt_anomalies: list[str] = []
        melt_comparisons: list[dict[str, Any]] = []
        tol = float(body.melt_tm_tolerance_c)
        ref_set = set(exp_res["reference_assays_used"])
        sample_wells = [well for well in validated_exp.wells if well.kind == "sample"]
        target_wells = [
            well for well in sample_wells
            if well.assay == body.target_assay_name or (body.target_assay_name is None and well.assay not in ref_set)
        ]
        if body.target_assay_name is not None and not target_wells:
            raise ApiError(422, "MELT_TARGET_NOT_FOUND", "The selected target assay has no sample wells on this plate.")
        measured_melt_assays = {well.assay for well in target_wells if well.melt_peaks_c}
        if body.melt_curves is not None:
            assays_by_well: dict[str, list[str]] = {}
            for well in target_wells:
                well_id = qpcr_experiment.canonical_well_id(well.well_id)
                assays_by_well.setdefault(well_id, []).append(well.assay)
            melt_payload: dict[str, Any] = {
                "curves": body.melt_curves,
                "enable_smoothing": True,
                "baseline_correction": True,
                "sort_by_temperature": body.sort_melt_by_temperature,
            }
            if amplicon_seq and re.fullmatch(r"[ACGT]+", amplicon_seq.strip().upper()):
                melt_payload["expected_amplicon_sequence"] = amplicon_seq.strip().upper()
                melt_payload["expected_amplicon_conditions"] = body.conditions.model_dump(mode="json")
            melt_input = melt.MeltInput.model_validate(melt_payload)
            curve_assays: dict[str, str] = {}
            curve_wells: set[str] = set()
            for curve in melt_input.curves:
                well_id = qpcr_experiment.canonical_well_id(curve.well_id)
                if well_id in curve_wells:
                    raise ApiError(422, "DUPLICATE_MELT_WELL", f"Multiple melt curves refer to well {well_id!r}.")
                curve_wells.add(well_id)
                assays = assays_by_well.get(well_id, [])
                if len(assays) != 1:
                    raise ApiError(
                        422, "MELT_WELL_NOT_UNIQUE",
                        f"Melt curve {curve.well_id!r} must match exactly one target sample observation on this plate.",
                        {"well_id": curve.well_id, "matching_assays": assays},
                    )
                curve_assays[curve.well_id] = assays[0]
            measured_melt_assays.update(curve_assays.values())
            m_res = melt.summarize_curves(melt_input).model_dump(mode="json")
            melt_res_dict = m_res
            for c_sum in m_res["curves"]:
                wid = c_sum["well_id"]
                sm_peaks = c_sum.get("smoothed_peaks") or c_sum.get("observed_local_peaks") or []
                primary = max(sm_peaks, key=lambda pk: pk["height"]) if sm_peaks else None
                obs_tm = float(primary["temperature_c"]) if primary is not None else None
                # Count major secondary peaks (>= 25% of primary peak height) as nonspecific/primer-dimer risk.
                major_peaks = (
                    [pk for pk in sm_peaks if pk["height"] >= 0.25 * primary["height"]]
                    if primary is not None
                    else []
                )
                delta = round(obs_tm - theo_tm_c, 2) if (obs_tm is not None and theo_tm_c is not None) else None
                within = (abs(delta) <= tol) if delta is not None else None
                if obs_tm is None:
                    melt_anomalies.append(f"MELT_{wid}:NO_PEAK_DETECTED")
                if len(major_peaks) > 1:
                    melt_anomalies.append(f"MELT_{wid}:MULTIPLE_MELT_PEAKS_{len(major_peaks)}")
                if within is False:
                    melt_anomalies.append(
                        f"MELT_{wid}:TM_DEVIATION_{delta:+.2f}C_EXCEEDS_{tol:.1f}C"
                    )
                melt_comparisons.append({
                    "well_id": wid,
                    "assay": curve_assays[wid],
                    "observed_primary_tm_c": obs_tm,
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "delta_tm_c": delta,
                    "within_tolerance": within,
                    "major_peak_count": len(major_peaks),
                })

        # Also check instrument-reported melt_peaks_c on target assay wells if present and theo_tm_c is known.
        if theo_tm_c is not None:
            if len(measured_melt_assays) > 1:
                raise ApiError(
                    422, "MELT_TARGET_REQUIRED", "Choose one target assay before comparing melt data to a single expected Tm."
                )
            compared = {
                (qpcr_experiment.canonical_well_id(mc["well_id"]), mc["assay"]) for mc in melt_comparisons
            }
            for w in target_wells:
                if not w.melt_peaks_c:
                    continue
                obs_tm = float(w.melt_peaks_c[0])
                delta = round(obs_tm - theo_tm_c, 2)
                within = abs(delta) <= tol
                if (qpcr_experiment.canonical_well_id(w.well_id), w.assay) not in compared:
                    melt_comparisons.append({
                        "well_id": w.well_id,
                        "assay": w.assay,
                        "observed_primary_tm_c": obs_tm,
                        "theoretical_amplicon_tm_c": theo_tm_c,
                        "delta_tm_c": delta,
                        "within_tolerance": within,
                        "major_peak_count": len(w.melt_peaks_c),
                    })
                if len(w.melt_peaks_c) > 1:
                    melt_anomalies.append(f"MELT_{w.well_id}:MULTIPLE_INSTRUMENT_PEAKS_{len(w.melt_peaks_c)}")
                if not within:
                    melt_anomalies.append(f"MELT_{w.well_id}:TM_DEVIATION_{delta:+.2f}C_EXCEEDS_{tol:.1f}C")

        melt_anomalies = sorted(set(melt_anomalies))
        warnings.extend(melt_anomalies)
        if melt_comparisons:
            steps.append(step_record(
                "melt_curve_tm_check",
                "Melt Curve vs Theoretical Amplicon Tm",
                "failed" if melt_anomalies else "ok",
                f"Compared {len(melt_comparisons)} melt profile(s) against theoretical Tm "
                f"{f'{theo_tm_c:.2f} °C' if theo_tm_c is not None else 'N/A'} (±{tol:.1f} °C); "
                f"{len(melt_anomalies)} anomaly(ies).",
                warnings=melt_anomalies,
                metrics={
                    "theoretical_amplicon_tm_c": theo_tm_c,
                    "tolerance_c": tol,
                    "checked_wells": len(melt_comparisons),
                    "anomaly_count": len(melt_anomalies),
                },
            ))
        else:
            steps.append(step_record(
                "melt_curve_tm_check",
                "Melt Curve vs Theoretical Amplicon Tm",
                "skipped",
                "No raw melt curves or instrument melt peaks supplied for Tm comparison.",
            ))

        # Step B3: Standard Curve Efficiency Check (optional)
        sc_res: dict[str, Any] | None = None
        sc_anomalies: list[str] = []
        if body.standard_curve is not None:
            sc_res = quality.standard_curve(quality.StandardCurve.model_validate(body.standard_curve))
            eff = float(sc_res["efficiency_percent"])
            r2 = float(sc_res["r_squared"])
            if not (90.0 <= eff <= 110.0):
                sc_anomalies.append(f"STANDARD_CURVE_EFFICIENCY_{eff:.1f}%_OUTSIDE_MIQE_90_110")
            if r2 < 0.98:
                sc_anomalies.append(f"STANDARD_CURVE_R2_{r2:.4f}_BELOW_0.98")
            warnings.extend(sc_anomalies)
            steps.append(step_record(
                "standard_curve_efficiency",
                "Standard Curve Efficiency & Linearity (MIQE)",
                "warn" if sc_anomalies else "ok",
                f"Efficiency={eff:.2f}%, R²={r2:.5f}, slope={sc_res['slope']:.3f}.",
                warnings=sc_anomalies,
                metrics={"efficiency_percent": round(eff, 2), "r_squared": round(r2, 5), "slope": round(sc_res["slope"], 4)},
            ))
        else:
            steps.append(step_record(
                "standard_curve_efficiency",
                "Standard Curve Efficiency & Linearity (MIQE)",
                "skipped",
                "No standard curve levels supplied.",
            ))

        non_cal_comparisons = [
            comp for comp in exp_res["comparisons"]
            if comp.get("sample_id") != validated_exp.calibrator_sample_id
        ]
        quantified_non_cal = sum(1 for comp in non_cal_comparisons if comp.get("fold_change") is not None)
        quant_blocking_reasons = sorted({
            str(r)
            for comp in non_cal_comparisons
            for r in (comp.get("blocking_reasons") or [])
        })
        quantification_status: Literal["ok", "partial", "blocked", "not_applicable"]
        if not non_cal_comparisons:
            quantification_status = "not_applicable"
        elif quantified_non_cal == 0:
            quantification_status = "blocked"
        elif quantified_non_cal < len(non_cal_comparisons):
            quantification_status = "partial"
        else:
            quantification_status = "ok"

        quant_gate_failed = body.require_quantification and quantification_status != "ok"
        quant_warns: list[str] = []
        if quantification_status == "blocked":
            quant_warns.append("QUANTIFICATION_BLOCKED")
            quant_warns.extend(f"QUANT_{r}" for r in quant_blocking_reasons)
        elif quantification_status == "partial":
            quant_warns.append("QUANTIFICATION_PARTIAL")
            quant_warns.extend(f"QUANT_{r}" for r in quant_blocking_reasons)
        elif quant_gate_failed:
            quant_warns.append("QUANTIFICATION_NOT_APPLICABLE")
        warnings.extend(quant_warns)

        # Retain the analysis for diagnosis while a failed strict gate blocks archiving.
        archived_ev: dict[str, Any] | None = None
        frozen_rep: dict[str, Any] | None = None
        if not quant_gate_failed and body.archive_evidence and store is not None and effective_pid:
            archived_ev = evidence_runs.archive_qpcr_measurement_run(
                store,
                effective_pid,
                validated_exp.model_dump(mode="json", exclude_none=False),
                label=body.archive_label or f"qPCR_{body.name}",
                saved_pair_id=saved_pair_id,
                instrument=import_provenance["source"],
                source_bytes=raw_source_bytes,
                source_filename=raw_source_filename,
                source_format=raw_source_format,
                converter_provenance=import_provenance if raw_source_bytes is not None else None,
            )
            if body.generate_frozen_report and saved_pair_id:
                rep_in = reports.ReportInput(
                    saved_pair_id=saved_pair_id,
                    specificity_run_id=spec_run_id,
                    evidence_run_ids=[archived_ev["id"]],
                )
                frozen_rep = reports.create_sync_report(store, effective_pid, rep_in)

        all_qc_anomalies = sorted(set(plate_anomalies + melt_anomalies + sc_anomalies + quant_warns))
        has_blocking_qc = bool(plate_anomalies or melt_anomalies)
        qc_status: Literal["pass", "warn", "incomplete", "fail"] = (
            "fail"
            if (has_blocking_qc or quant_gate_failed)
            else ("incomplete" if quantification_status in {"blocked", "partial"} else ("warn" if sc_anomalies else "pass"))
        )
        stage_statuses = {
            "intake": "ok",
            "plate_qc": "failed" if plate_anomalies else "ok",
            "quantification": quantification_status,
            "melt_qc": ("failed" if melt_anomalies else "ok") if melt_comparisons else "skipped",
            "standard_curve": ("warn" if sc_anomalies else "ok") if sc_res else "skipped",
            "archiving": "ok" if archived_ev else "skipped",
            "frozen_report": "ok" if frozen_rep else "skipped",
        }
        requested_norm = {
            "reference_assays": requested_refs,
            "calibrator_sample_id": validated_exp.calibrator_sample_id,
            "reference_stability_confirmed": validated_exp.reference_stability_confirmed,
            "assume_equal_doubling": validated_exp.assume_equal_doubling,
            "efficiency_percent": dict(validated_exp.efficiency_percent),
        }
        applied_norm = {
            "reference_assays_used": applied_refs,
            "calibrator_sample_id": validated_exp.calibrator_sample_id,
            "reference_stability_confirmed": validated_exp.reference_stability_confirmed,
            "assume_equal_doubling": validated_exp.assume_equal_doubling,
            "efficiency_percent": dict(validated_exp.efficiency_percent),
        }
        steps.append(step_record(
            "qc_archive_and_report",
            "QC Rollup, Evidence Archive & Frozen Report",
            "failed" if qc_status == "fail" else ("warn" if qc_status in {"warn", "incomplete"} else "ok"),
            f"QC status={qc_status} · quantification={quantification_status} ({len(all_qc_anomalies)} anomaly/notice(s))"
            + (f" · archived evidence={archived_ev['id']}" if archived_ev else "")
            + (f" · frozen report={frozen_rep['report_id']}" if frozen_rep else "")
            + ".",
            warnings=all_qc_anomalies,
            metrics={
                "qc_status": qc_status,
                "quantification_status": quantification_status,
                "quantified_comparisons": quantified_non_cal,
                "total_non_calibrator_comparisons": len(non_cal_comparisons),
                "anomaly_count": len(all_qc_anomalies),
                "archived_evidence_id": archived_ev["id"] if archived_ev else None,
                "frozen_report_id": frozen_rep["report_id"] if frozen_rep else None,
            },
        ))

        qc_payload = {
            "qc_status": qc_status,
            "quantification_status": quantification_status,
            "quantification_blocking_reasons": quant_blocking_reasons,
            "stage_statuses": stage_statuses,
            "requested_normalization": requested_norm,
            "applied_normalization": applied_norm,
            "import_provenance": import_provenance,
            "experiment": exp_res,
            "melt_analysis": melt_res_dict,
            "melt_tm_comparisons": melt_comparisons,
            "standard_curve": sc_res,
            "qc_anomalies": all_qc_anomalies,
            "archived_evidence_run": archived_ev,
            "frozen_report": frozen_rep,
            "validation": "not_assessed",
        }

    primers_csv = primers_to_csv(order_primers) if order_primers else ""
    overall_status: Literal["ok", "warn", "degraded", "failed"] = (
        "failed"
        if any(s["status"] == "failed" for s in steps)
        else ("degraded" if any(s["status"] == "degraded" for s in steps) else ("warn" if any(s["status"] == "warn" for s in steps) else "ok"))
    )
    qc_note = f" · qc={qc_payload['qc_status']}" if qc_payload else ""
    tm_note = f" · theo_Tm={theo_tm_c:.2f}°C" if theo_tm_c is not None else ""
    result: dict[str, Any] = {
        "schema": PIPELINE_SCHEMA,
        "pipeline": "qpcr-assay-to-qc",
        "stage": body.stage,
        "overall_status": overall_status,
        "validation": "untested",
        "summary_text": f"qPCR pipeline (stage={body.stage}, overall={overall_status}{tm_note}{qc_note}).",
        "overview": {
            "stage": body.stage,
            "overall_status": overall_status,
            "theoretical_amplicon_tm_c": theo_tm_c,
            "saved_pair_id": saved_pair_id,
            "qc_status": qc_payload["qc_status"] if qc_payload else None,
            "quantification_status": qc_payload["quantification_status"] if qc_payload else None,
            "stage_statuses": qc_payload["stage_statuses"] if qc_payload else None,
            "qc_anomaly_count": len(qc_payload["qc_anomalies"]) if qc_payload else 0,
            "archived_evidence_id": (
                qc_payload["archived_evidence_run"]["id"]
                if qc_payload and qc_payload.get("archived_evidence_run")
                else None
            ),
            "frozen_report_id": (
                qc_payload["frozen_report"]["report_id"]
                if qc_payload and qc_payload.get("frozen_report")
                else None
            ),
        },
        "steps": steps,
        "design": design_payload,
        "qc": qc_payload,
        "order_primers": order_primers,
        "primers_csv": primers_csv,
        "warnings": sorted(set(warnings)),
    }
    result["report_html"] = render_pipeline_html(result)
    return result


# ===========================================================================
# Pipeline Catalog & Dispatcher (shared by HTTP API, CLI, and MCP)
# ===========================================================================

PIPELINE_CATALOG = [
    {
        "id": "gene-to-plasmid",
        "title": "Gene/Protein -> Expression Plasmid",
        "description": (
            "One-click codon optimization & domestication, Gibson/Golden Gate/restriction cloning assembly, "
            "oligo order CSV + wet-lab PCR/assembly mixes, and universal + walking full-length sequencing plan."
        ),
        "endpoint": "/api/v1/pipelines/gene-to-plasmid",
        "cli": "tools/openmollab-local pipeline gene-to-plasmid --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
    {
        "id": "mutagenesis-to-verify",
        "title": "Site-Directed Mutagenesis -> Sequencing Verification",
        "description": (
            "Two-stage or full-chain mutagenesis primer design, spliced CDS protein consequence, PCR prep, "
            "mutation-covering sequencing primers, and Sanger (.ab1)/whole-plasmid (.fastq/.fasta) verification + archive."
        ),
        "endpoint": "/api/v1/pipelines/mutagenesis-to-verify",
        "cli": "tools/openmollab-local pipeline mutagenesis-to-verify --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
    {
        "id": "qpcr-assay-to-qc",
        "title": "qPCR Assay Design -> Plate QC & Frozen Report",
        "description": (
            "Two-stage or full-chain qPCR/isoform RT-PCR design, local BLAST+ specificity screening, "
            "theoretical amplicon Tm, measured .xlsx/.rdml/JSON plate analysis, melt Tm verification, "
            "MIQE standard curve check, evidence archiving, and frozen RUO report generation."
        ),
        "endpoint": "/api/v1/pipelines/qpcr-assay-to-qc",
        "cli": "tools/openmollab-local pipeline qpcr-assay-to-qc --spec SPEC.json",
        "mcp_tool": "run_pipeline",
    },
]


def run_pipeline_by_name(
    pipeline: Literal["gene-to-plasmid", "mutagenesis-to-verify", "qpcr-assay-to-qc"],
    params: dict[str, Any],
    store: Store | None = None,
) -> dict[str, Any]:
    """Dispatch any of the 3 standardized pipelines by canonical identifier."""
    if pipeline == "gene-to-plasmid":
        return run_gene_to_plasmid(GeneToPlasmidInput.model_validate(params), store=store)
    if pipeline == "mutagenesis-to-verify":
        return run_mutagenesis_to_verify(MutagenesisToVerifyInput.model_validate(params), store=store)
    if pipeline == "qpcr-assay-to-qc":
        return run_qpcr_assay_to_qc(QpcrAssayToQcInput.model_validate(params), store=store)
    raise ApiError(422, "UNKNOWN_PIPELINE", f"Unsupported pipeline '{pipeline}'.")


# ===========================================================================
# FastAPI Routes
# ===========================================================================

@router.get("/pipelines")
def list_pipelines() -> dict[str, Any]:
    """List available deterministic offline end-to-end molecular biology pipelines."""
    return {"schema": PIPELINE_SCHEMA, "count": len(PIPELINE_CATALOG), "items": PIPELINE_CATALOG}


@router.post("/pipelines/gene-to-plasmid")
def api_gene_to_plasmid(body: GeneToPlasmidInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 1: Gene/protein -> expression plasmid design, wet-lab prep, and sequencing plan."""
    store = store_for(request)
    with store.atomic_write() if body.save_to_project_id else nullcontext():
        return run_gene_to_plasmid(body, store=store)


@router.post("/pipelines/mutagenesis-to-verify")
def api_mutagenesis_to_verify(body: MutagenesisToVerifyInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 2: Site-directed mutagenesis design -> Sanger/whole-plasmid verification."""
    store = store_for(request)
    writes = body.save_to_project_id or (
        body.stage in {"verify", "full"} and body.archive_evidence and (body.expected_project_id or body.project_id)
    )
    with store.atomic_write() if writes else nullcontext():
        return run_mutagenesis_to_verify(body, store=store)


@router.post("/pipelines/qpcr-assay-to-qc")
def api_qpcr_assay_to_qc(body: QpcrAssayToQcInput, request: Request) -> dict[str, Any]:
    """Run Pipeline 3: qPCR/isoform assay design -> measured plate QC, melt Tm match, and frozen report."""
    store = store_for(request)
    writes = body.save_to_project_id or (body.stage in {"qc", "full"} and body.archive_evidence and body.project_id)
    with store.atomic_write() if writes else nullcontext():
        return run_qpcr_assay_to_qc(body, store=store)
