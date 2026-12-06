"""Automated Pipeline 1: Gene/Protein -> Expression Plasmid (Layer 3)."""
from __future__ import annotations

import re
from typing import Any, Literal

from Bio.Seq import Seq
from pydantic import Field, model_validator

from . import (
    cloning,
    codon_opt,
    constructs,
    presets,
    primer_library,
    sequences,
    thermo,
    wetlab,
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
    step_record,
)
from .sequence_models import Name
from .storage import ApiError, Store, sha256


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
