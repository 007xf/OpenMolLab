"""MCP tools for molecular biology design, primer workflows, cloning, and wet-lab calculators (Layer 4)."""
from __future__ import annotations

from . import (
    cloning,
    codon_opt,
    constructs,
    crispr,
    epigenetics,
    gel_sizing,
    isoform_pcr,
    isothermal,
    msa,
    multiplex,
    orfs_restriction,
    presets,
    primer_workflows,
    rna_regulation,
    wetlab,
    workspace_search,
)
from .mcp_registry import register_tool
from .mcp_schemas import SEQ_SOURCE_PROPS, make_schema


def register_design_tools() -> None:
    """Register molecular design, primer engineering, cloning, and bench-calculator MCP tools."""
    register_tool(
        {
            "name": "synthesis_check",
            "description": "IDT/Twist-style gene synthesis complexity self-check (sliding GC windows, homopolymers, repeats, hairpins, actionable coordinate suggestions).",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "window_bp": {"type": "integer", "minimum": 20, "maximum": 200, "default": 50},
                "gc_window_min": {"type": "number", "default": 25.0},
                "gc_window_max": {"type": "number", "default": 70.0},
                "max_homopolymer_gc": {"type": "integer", "default": 5},
                "max_homopolymer_at": {"type": "integer", "default": 7},
                "min_direct_repeat_bp": {"type": "integer", "default": 15},
                "min_inverted_repeat_bp": {"type": "integer", "default": 12},
                "check_hairpins": {"type": "boolean", "default": True},
            }),
        },
        lambda srv, a: codon_opt.check_synthesis_complexity(
            constructs.resolve_record(srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None, codon_opt.SynthesisCheckInput.model_validate(a))["sequence"],
            window_bp=int(a.get("window_bp", 50)),
            gc_window_min=float(a.get("gc_window_min", 25.0)),
            gc_window_max=float(a.get("gc_window_max", 70.0)),
            max_homopolymer_gc=int(a.get("max_homopolymer_gc", 5)),
            max_homopolymer_at=int(a.get("max_homopolymer_at", 7)),
            min_direct_repeat_bp=int(a.get("min_direct_repeat_bp", 15)),
            min_inverted_repeat_bp=int(a.get("min_inverted_repeat_bp", 12)),
            check_hairpins=bool(a.get("check_hairpins", True)),
        ),
    )
    register_tool(
        {
            "name": "design_crispr",
            "description": "Design SpCas9 (NGG), SaCas9 (NNGRRT), or Cas12a (TTTV) gRNAs with Pol III filter, hairpin/scaffold check, cloning oligo pairs, and optional local BLAST+ off-target screen.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "nuclease": {"type": "string", "enum": ["SpCas9", "SaCas9", "Cas12a"], "default": "SpCas9"},
                "tracr_rna": {"type": "string", "enum": ["Chen2013", "Hsu2013"], "default": "Chen2013"},
                "onnx_model_path": {"type": "string"},
                "spacer_length": {"type": "integer", "minimum": 19, "maximum": 23},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "filter_pol3_terminator": {"type": "boolean", "default": True},
                "min_gc_percent": {"type": "number", "default": 25.0},
                "max_gc_percent": {"type": "number", "default": 80.0},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 200, "default": 25},
                "vector_preset": {"type": "string", "enum": ["px330_bbsi", "lenticrispr_bsmbi", "cas12a_bbsi", "custom"], "default": "px330_bbsi"},
                "custom_overhang_top": {"type": "string", "default": ""},
                "custom_overhang_bottom": {"type": "string", "default": ""},
                "prepend_g_for_u6": {"type": "boolean"},
                "reference_release_id": {"type": "string"},
                "off_target_top_k": {"type": "integer", "default": 10},
                "max_off_target_mismatches": {"type": "integer", "default": 3},
            }),
        },
        lambda srv, a: crispr.design_crispr_guides(
            crispr.CrisprDesignInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("reference_release_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "wetlab_pcr_mix",
            "description": "Calculate Q5/Phusion HF/GC/Taq/KAPA HiFi/PrimeSTAR GXL PCR annealing Tm, kinetics, extension time, thermocycler protocol, and N+1 master mix pipetting table.",
            "inputSchema": make_schema({
                "polymerase": {"type": "string", "enum": ["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"], "default": "Q5"},
                "forward_primer": {"type": "string"},
                "reverse_primer": {"type": "string"},
                "forward_tm_c": {"type": "number"},
                "reverse_tm_c": {"type": "number"},
                "amplicon_length_bp": {"type": "integer", "default": 1000},
                "reaction_volume_ul": {"type": "number", "default": 25.0},
                "reaction_count": {"type": "integer", "default": 1},
                "extra_reactions": {"type": "number", "default": 1.0},
                "primer_stock_um": {"type": "number", "default": 10.0},
                "primer_final_um": {"type": "number"},
                "template_volume_ul": {"type": "number", "default": 1.0},
                "cycles": {"type": "integer", "default": 30},
                "include_gc_enhancer": {"type": "boolean", "default": False},
                "dmso_percent": {"type": "number", "default": 0.0},
                "betaine_m": {"type": "number", "default": 0.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_pcr_mix(wetlab.PCRMixInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "wetlab_assembly_mix",
            "description": "Calculate Gibson or Golden Gate vector/insert molar ratios, pmol, required ng, and µL pipetting volumes.",
            "inputSchema": make_schema({
                "method": {"type": "string", "enum": ["gibson", "golden_gate"], "default": "gibson"},
                "vector_name": {"type": "string", "default": "Vector"},
                "vector_length_bp": {"type": "integer"},
                "vector_conc_ng_ul": {"type": "number"},
                "vector_mass_ng": {"type": "number", "default": 50.0},
                "inserts": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                "total_volume_ul": {"type": "number", "default": 20.0},
                "golden_gate_enzyme": {"type": "string", "default": "BsaI-HFv2"},
            }, required=["vector_length_bp", "vector_conc_ng_ul", "inserts"]),
        },
        lambda _srv, a: wetlab.calculate_assembly_mix(wetlab.AssemblyMixInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "wetlab_oligos",
            "description": "Calculate oligo resuspension buffer volumes (nmol -> 100 µM stock), working dilutions, and vendor order sheet CSV/TSV.",
            "inputSchema": make_schema({
                "oligos": {"type": "array", "minItems": 1, "items": {"type": "object"}},
                "target_stock_um": {"type": "number", "default": 100.0},
                "working_stock_um": {"type": "number", "default": 10.0},
                "working_volume_ul": {"type": "number", "default": 100.0},
                "vendor_format": {"type": "string", "enum": ["generic", "idt", "genscript"], "default": "generic"},
            }, required=["oligos"]),
        },
        lambda _srv, a: wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "align_sequences",
            "description": "Align local DNA or protein sequences; optionally return aligned FASTA or Clustal text. Run MSA (auto-detecting local MAFFT/MUSCLE v5 or UPGMA progressive+iterative fallback), reporting consensus, conserved blocks, and variant sites.",
            "inputSchema": make_schema({
                "sequences": {"type": "array", "minItems": 2, "maxItems": 64, "items": {"type": "object"}},
                "engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "molecule_type": {"type": "string", "enum": ["dna", "protein"], "default": "dna"},
                "alignment_format": {"type": "string", "enum": ["fasta", "clustal"]},
                "min_block_bp": {"type": "integer", "default": 18},
                "min_conservation": {"type": "number", "default": 1.0},
            }, required=["sequences"]),
        },
        lambda srv, a: msa.align_multiple_sequences(
            msa.MSAInput.model_validate(a),
            store=srv.init_store() if any(s.get("project_id") for s in a.get("sequences", [])) else None,
        ),
    )
    register_tool(
        {
            "name": "design_conserved_primers",
            "description": "Run local MSA (MAFFT/MUSCLE/UPGMA) and design universal Primer3 primers strictly inside conserved blocks, verified across every input sequence.",
            "inputSchema": make_schema({
                "sequences": {"type": "array", "minItems": 2, "maxItems": 64, "items": {"type": "object"}},
                "engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "min_block_bp": {"type": "integer", "default": 18},
                "min_conservation": {"type": "number", "default": 1.0},
                "parameters": {"type": "object"},
            }, required=["sequences"]),
        },
        lambda srv, a: msa.design_conserved_primers(
            msa.MSAPrimerInput.model_validate(a),
            store=srv.init_store() if any(s.get("project_id") for s in a.get("sequences", [])) else None,
        ),
    )
    register_tool(
        {
            "name": "optimize_multiplex_panel",
            "description": "Optimize a large-scale multiplex PCR panel (2–100 targets) via SADDLE simulated annealing with optional multi-pool splitting.",
            "inputSchema": make_schema({
                "targets": {"type": "array", "minItems": 2, "maxItems": 100, "items": {"type": "object"}},
                "candidates_per_target": {"type": "integer", "default": 8},
                "pool_count": {"type": "integer", "minimum": 1, "maximum": 8, "default": 1},
                "target_tm_c": {"type": "number", "default": 60.0},
                "product_min": {"type": "integer", "default": 80},
                "product_max": {"type": "integer", "default": 350},
                "conditions": {"type": "object"},
                "sa_iterations": {"type": "integer", "default": 1500},
                "seed": {"type": "integer", "default": 42},
            }, required=["targets"]),
        },
        lambda srv, a: multiplex.optimize_multiplex_panel(
            multiplex.SaddleOptimizeRequest.model_validate(a),
            store=srv.init_store() if any(t.get("project_id") for t in a.get("targets", [])) else None,
        ),
    )
    register_tool(
        {
            "name": "design_tiled_multiplex",
            "description": "Design a PrimalScheme-style tiled multiplex amplicon panel across a long sequence with multi-pool splitting and SADDLE optimization.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "amplicon_size_bp": {"type": "integer", "default": 400},
                "min_overlap_bp": {"type": "integer", "default": 50},
                "pool_count": {"type": "integer", "minimum": 1, "maximum": 4, "default": 2},
                "region_start": {"type": "integer", "minimum": 0},
                "region_end": {"type": "integer", "minimum": 1},
                "candidates_per_tile": {"type": "integer", "default": 6},
                "target_tm_c": {"type": "number", "default": 60.0},
                "conditions": {"type": "object"},
                "sa_iterations": {"type": "integer", "default": 1200},
                "seed": {"type": "integer", "default": 42},
            }),
        },
        lambda srv, a: multiplex.design_tiled_multiplex_panel(
            multiplex.TiledPanelRequest.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "optimize_golden_gate_overhangs",
            "description": "Select an optimal high-fidelity 4-nt Golden Gate overhang set (2–30 junctions) using Pryor et al. (2020) 256x256 empirical T4 ligation matrices.",
            "inputSchema": make_schema({
                "enzyme": {"type": "string", "enum": ["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI"], "default": "BsaI"},
                "count": {"type": "integer", "minimum": 2, "maximum": 30, "default": 6},
                "fixed_overhangs": {"type": "array", "items": {"type": "string"}},
                "avoid_overhangs": {"type": "array", "items": {"type": "string"}},
                "seed": {"type": "integer", "default": 42},
            }),
        },
        lambda _srv, a: cloning.optimize_gg_overhangs(cloning.GoldenGateOverhangSetInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "analyze_template_structure",
            "description": "Predict stable local secondary structures (hairpins) on a template sequence and output Primer3 exclusion intervals.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "window_bp": {"type": "integer", "default": 60},
                "step_bp": {"type": "integer", "default": 15},
                "temperature_c": {"type": "number", "default": 55.0},
                "dg_threshold_kcal_mol": {"type": "number", "default": -4.5},
                "tm_threshold_c": {"type": "number", "default": 55.0},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.analyze_template_structure(
            primer_workflows.TemplateStructureInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_degenerate_primers",
            "description": "Design degenerate primers from IUPAC DNA, protein back-translation, or MSA consensus with strict degeneracy & 3'-end anchor constraints and exact variant Tm range.",
            "inputSchema": make_schema({
                "iupac_sequence": {"type": "string"},
                "protein_sequence": {"type": "string"},
                "sequences": {"type": "array", "items": {"type": "object"}},
                "msa_engine": {"type": "string", "enum": ["auto", "mafft", "muscle", "progressive", "center_star"], "default": "auto"},
                "genetic_code": {"type": "integer", "default": 1},
                "primer_min_bp": {"type": "integer", "default": 18},
                "primer_max_bp": {"type": "integer", "default": 24},
                "max_degeneracy": {"type": "integer", "default": 64},
                "three_prime_exact_bp": {"type": "integer", "default": 5},
                "max_three_prime_degeneracy": {"type": "integer", "default": 1},
                "target_tm_c": {"type": "number", "default": 58.0},
                "product_min": {"type": "integer", "default": 80},
                "product_max": {"type": "integer", "default": 800},
                "max_candidates": {"type": "integer", "default": 10},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_degenerate_primers(
            primer_workflows.DegeneratePrimerInput.model_validate(a),
            store=srv.init_store() if any(s.get("project_id") for s in (a.get("sequences") or [])) else None,
        ),
    )
    register_tool(
        {
            "name": "design_primer_walking",
            "description": "Design full-coverage Sanger sequencing walking primers across linear or circular constructs with coverage map and order CSV.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "read_length_bp": {"type": "integer", "default": 600},
                "overlap_bp": {"type": "integer", "default": 100},
                "primer_offset_bp": {"type": "integer", "default": 40},
                "strand_mode": {"type": "string", "enum": ["forward", "reverse", "both"], "default": "both"},
                "region_start": {"type": "integer", "minimum": 0},
                "region_end": {"type": "integer", "minimum": 1},
                "target_tm_c": {"type": "number", "default": 58.0},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_sequencing_walking(
            primer_workflows.PrimerWalkingInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_nested_pcr",
            "description": "Design coordinated outer + inner nested or semi-nested PCR primer sets with strict coordinate nesting and cross-dimer checks.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["nested", "semi_nested_forward", "semi_nested_reverse"], "default": "nested"},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "outer_product_min": {"type": "integer", "default": 350},
                "outer_product_max": {"type": "integer", "default": 1000},
                "inner_product_min": {"type": "integer", "default": 100},
                "inner_product_max": {"type": "integer", "default": 300},
                "min_nesting_margin_bp": {"type": "integer", "default": 20},
                "target_tm_c": {"type": "number", "default": 60.0},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: primer_workflows.design_nested_pcr(
            primer_workflows.NestedPCRInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_snp_genotyping",
            "description": "Design SNP flanking primers (avoiding all supplied SNP coordinates) and allele-specific ARMS-PCR primers with optional -2/-3 destabilizing mismatch.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "snps": {"type": "array", "minItems": 1, "maxItems": 64, "items": {"type": "object"}},
                "primary_snp_index": {"type": "integer", "default": 0},
                "mode": {"type": "string", "enum": ["flanking", "allele_specific", "both"], "default": "both"},
                "destabilizing_mismatch": {"type": "string", "enum": ["none", "penultimate_2", "antepenultimate_3", "auto"], "default": "auto"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "product_min": {"type": "integer", "default": 100},
                "product_max": {"type": "integer", "default": 350},
                "conditions": {"type": "object"},
            }, required=["snps"]),
        },
        lambda srv, a: primer_workflows.design_snp_genotyping(
            primer_workflows.SNPGenotypingInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_homology_masked_primers",
            "description": "Mask homologous template intervals using local BLAST+ against a reference panel before running Primer3 design.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "reference_release_id": {"type": "string", "minLength": 1},
                "min_identity_percent": {"type": "number", "default": 80.0},
                "min_hit_length_bp": {"type": "integer", "default": 25},
                "exclude_self_exact": {"type": "boolean", "default": True},
                "flank_pad_bp": {"type": "integer", "default": 5},
                "parameters": {"type": "object"},
            }, required=["reference_release_id"]),
        },
        lambda srv, a: primer_workflows.design_homology_masked_primers(
            primer_workflows.HomologyMaskedDesignInput.model_validate(a),
            store=srv.init_store(),
        ),
    )
    register_tool(
        {
            "name": "evaluate_manual_primer",
            "description": "Real-time manual primer evaluator returning polymerase Tm, hairpin/dimer, in-template false priming sites (<=5 mismatches), and 0–100 composite quality score.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "start": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 8, "maximum": 80, "default": 20},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "partner_sequence": {"type": "string"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
                "conditions": {"type": "object"},
                "temperature_c": {"type": "number", "default": 37.0},
            }, required=["start"]),
        },
        lambda srv, a: primer_workflows.evaluate_manual_primer(
            primer_workflows.ManualPrimerEvalInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "optimize_manual_primer",
            "description": "Deterministic 2-stage local search around a primer start/length to automatically select the highest-scoring primer (0–100 score, polymerase Tm, hairpin/dimer, and <=5 mm false-priming verified).",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "start": {"type": "integer", "minimum": 0},
                "length": {"type": "integer", "minimum": 8, "maximum": 80, "default": 20},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "search_radius_bp": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30},
                "min_length": {"type": "integer", "minimum": 12, "maximum": 45, "default": 18},
                "max_length": {"type": "integer", "minimum": 15, "maximum": 60, "default": 26},
                "partner_sequence": {"type": "string"},
                "target_tm_c": {"type": "number", "default": 60.0},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
                "conditions": {"type": "object"},
                "temperature_c": {"type": "number", "default": 37.0},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
            }, required=["start"]),
        },
        lambda srv, a: primer_workflows.optimize_manual_primer(
            primer_workflows.ManualPrimerOptimizeInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "match_partner_primer",
            "description": "Lock a single existing/literature primer and design compatible partner primers on a template with false-priming screening.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "locked_sequence": {"type": "string", "minLength": 8, "maxLength": 60},
                "locked_side": {"type": "string", "enum": ["forward", "reverse"], "default": "forward"},
                "parameters": {"type": "object"},
                "false_priming_max_mismatches": {"type": "integer", "minimum": 0, "maximum": 5, "default": 5},
            }, required=["locked_sequence"]),
        },
        lambda srv, a: primer_workflows.match_partner_primer(
            primer_workflows.MatchPartnerInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_restriction_cloning",
            "description": "Traditional double-digest restriction-ligation cloning wizard: screens compatible non-internal enzymes, adds 5' recognition sites and protective clamps, verifies reading-frame alignment with vector CDS, and flags single-enzyme / compatible-end self-ligation risks.",
            "inputSchema": make_schema({
                "vector": {"type": "object"},
                "insert": {"type": "object"},
                "circular": {"type": "boolean", "default": True},
                "enzyme_5p": {"type": "string"},
                "enzyme_3p": {"type": "string"},
                "candidate_enzymes": {"type": "array", "items": {"type": "string"}},
                "mcs_start": {"type": "integer", "minimum": 0},
                "mcs_end": {"type": "integer", "minimum": 1},
                "vector_cds_start": {"type": "integer", "minimum": 0},
                "vector_cds_end": {"type": "integer", "minimum": 1},
                "insert_cds_offset": {"type": "integer", "minimum": 0, "default": 0},
                "auto_fix_frame": {"type": "boolean", "default": False},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "target_anneal_tm_c": {"type": "number", "default": 60.0},
                "conditions": {"type": "object"},
                "save_to_project_id": {"type": "string"},
                "construct_name": {"type": "string"},
            }, required=["vector", "insert"]),
        },
        lambda srv, a: cloning.design_restriction_cloning(
            cloning.RestrictionCloningInput.model_validate(a),
            store=srv.init_store(),
        ),
    )
    register_tool(
        {
            "name": "analyze_protein",
            "description": "Compute Biopython ProtParam physicochemical properties (MW Da/kDa, pI, 280 nm reduced/oxidized extinction coefficients, A280 0.1%, GRAVY, instability index, AA composition, and virtual SDS-PAGE Rf) for an amino-acid sequence or translated DNA CDS.",
            "inputSchema": make_schema({
                "protein_sequence": {"type": "string"},
                "project_id": {"type": "string"},
                "sequence_id": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "sequence": {"type": "string"},
                "start": {"type": "integer", "minimum": 0},
                "end": {"type": "integer", "minimum": 1},
                "strand": {"type": "integer", "enum": [1, -1], "default": 1},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "ph": {"type": "number", "minimum": 1.0, "maximum": 14.0, "default": 7.4},
                "name": {"type": "string"},
            }),
        },
        lambda srv, a: orfs_restriction.analyze_protein_from_input(
            orfs_restriction.ProteinPropertiesInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "generate_wetlab_plate_layout",
            "description": "Generate 96/384-well reaction plate SVG map, spreadsheet-safe CSV, Opentrons-style liquid-handling transfer CSV, and printable thermocycler protocol card.",
            "inputSchema": make_schema({
                "title": {"type": "string", "default": "OpenMolLab Reaction Plate"},
                "plate_format": {"type": "string", "enum": ["96", "384"], "default": "96"},
                "fill_order": {"type": "string", "enum": ["row", "column"], "default": "row"},
                "samples": {"type": "array", "minItems": 1, "maxItems": 384, "items": {"type": "object"}},
                "master_mix_source_slot": {"type": "string", "default": "1"},
                "template_source_slot": {"type": "string", "default": "2"},
                "dest_plate_slot": {"type": "string", "default": "3"},
                "polymerase": {"type": "string", "enum": ["Q5", "Phusion", "Phusion_GC", "Taq", "KAPA_HiFi", "PrimeSTAR_GXL"], "default": "Q5"},
                "anneal_tm_c": {"type": "number", "default": 62.0},
                "amplicon_length_bp": {"type": "integer", "default": 1000},
                "cycles": {"type": "integer", "default": 30},
                "reaction_volume_ul": {"type": "number", "default": 25.0},
            }, required=["samples"]),
        },
        lambda _srv, a: wetlab.generate_plate_layout(wetlab.PlateLayoutInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "diff_sequences",
            "description": "Compare any two DNA sequences or two revisions of the same sequence, reporting nucleotide substitutions/indels, alignment blocks, and spliced-CDS amino-acid consequences.",
            "inputSchema": make_schema({
                "left": {"type": "object", "description": "SequenceSource ({project_id, sequence_id, revision} or {sequence, format, name})."},
                "right": {"type": "object", "description": "SequenceSource ({project_id, sequence_id, revision} or {sequence, format, name})."},
                "genetic_code": {"type": "integer", "minimum": 1, "maximum": 33, "default": 1},
                "block_width": {"type": "integer", "minimum": 20, "maximum": 120, "default": 60},
                "max_blocks": {"type": "integer", "minimum": 10, "maximum": 2000, "default": 250},
            }, required=["left", "right"]),
        },
        lambda srv, a: workspace_search.diff_sequences(
            workspace_search.SequenceDiffInput.model_validate(a),
            store=srv.init_store(),
        ),
    )
    register_tool(
        {
            "name": "list_universal_primers",
            "description": "List the built-in curated library of standard universal Sanger sequencing primers (M13F/R, T7, T7-Term, SP6, CMV-F, BGH-R, U6-F, EF1a-F, SV40-pA-R, etc.).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: presets.api_list_universal_primers(),
    )
    register_tool(
        {
            "name": "match_universal_primers",
            "description": "Match available off-the-shelf laboratory universal sequencing primers against a project or inline DNA sequence with uniqueness checks and predicted read coverage.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "max_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 1},
                "three_prime_exact_bp": {"type": "integer", "minimum": 0, "maximum": 12, "default": 6},
                "read_length_bp": {"type": "integer", "minimum": 150, "maximum": 1500, "default": 750},
                "read_start_offset_bp": {"type": "integer", "minimum": 0, "maximum": 150, "default": 35},
                "unique_only": {"type": "boolean", "default": False},
                "categories": {"type": "array", "items": {"type": "string", "enum": ["bacterial", "mammalian", "viral_crispr", "tag_reporter"]}},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: presets.match_universal_primers(
            presets.UniversalPrimerMatchInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "list_preset_vectors",
            "description": "List bundled classic reference plasmid vectors (pUC19, pET-28a(+), pcDNA3.1(+), pU6-EF1a-CRISPR).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: presets.list_preset_vectors_summary(),
    )
    register_tool(
        {
            "name": "import_preset_vector",
            "description": "Import one of the bundled annotated reference plasmid vectors into an active local project.",
            "inputSchema": make_schema({
                "project_id": {"type": "string", "minLength": 1},
                "vector_id": {"type": "string", "minLength": 1},
                "name": {"type": "string"},
            }, required=["project_id", "vector_id"]),
        },
        lambda srv, a: presets.import_preset_vector(
            srv.init_store(),
            str(a["project_id"]),
            str(a["vector_id"]),
            name_override=a.get("name"),
        ),
    )
    register_tool(
        {
            "name": "design_isoform_rt_pcr",
            "description": (
                "Design isoform-specific (unique exon/splice junction with cross-amplification check) or "
                "multi-isoform size-discriminating (single shared primer pair + virtual agarose gel) RT-PCR primers."
            ),
            "inputSchema": make_schema({
                "isoforms": {"type": "array", "minItems": 2, "maxItems": 12, "items": {"type": "object"}},
                "mode": {"type": "string", "enum": ["specific", "discriminating"], "default": "specific"},
                "target_isoform_index": {"type": "integer", "minimum": 0, "default": 0},
                "product_min": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 80},
                "product_max": {"type": "integer", "minimum": 60, "maximum": 8000, "default": 700},
                "min_size_difference_bp": {"type": "integer", "minimum": 15, "maximum": 2000, "default": 40},
                "target_tm_c": {"type": "number", "minimum": 48.0, "maximum": 74.0, "default": 60.0},
                "max_off_target_mismatches": {"type": "integer", "minimum": 0, "maximum": 3, "default": 2},
                "max_candidates": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                "gel_agarose_percent": {"type": "number", "minimum": 0.7, "maximum": 4.0, "default": 2.0},
                "conditions": {"type": "object"},
            }, required=["isoforms"]),
        },
        lambda srv, a: isoform_pcr.design_isoform_rt_pcr(
            isoform_pcr.IsoformPCRInput.model_validate(a),
            store=srv.init_store(),
        ),
    )
    register_tool(
        {
            "name": "detect_cpg_islands",
            "description": "Detect CpG islands using the classic Gardiner-Garden & Frommer (1987) sliding-window algorithm.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "min_length_bp": {"type": "integer", "minimum": 50, "default": 200},
                "min_gc_percent": {"type": "number", "minimum": 30.0, "maximum": 85.0, "default": 50.0},
                "min_obs_exp_cpg": {"type": "number", "minimum": 0.2, "maximum": 1.5, "default": 0.60},
                "window_bp": {"type": "integer", "minimum": 50, "default": 100},
                "step_bp": {"type": "integer", "minimum": 1, "default": 1},
            }),
        },
        lambda srv, a: epigenetics.detect_cpg_islands(
            epigenetics.CpGIslandInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "bisulfite_convert",
            "description": "Simulate sodium bisulfite conversion on sense and/or antisense strands (methylated vs unmethylated templates).",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "strand": {"type": "string", "enum": ["both", "sense", "antisense"], "default": "both"},
            }),
        },
        lambda srv, a: epigenetics.simulate_bisulfite_conversion(
            epigenetics.BisulfiteConvertInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_bisulfite_primers",
            "description": "Design BSP (CpG-free with converted non-CpG T/A) or MSP (matched M/U pairs anchored on 3' CpG sites) bisulfite PCR primers.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["bsp", "msp"], "default": "bsp"},
                "strand": {"type": "string", "enum": ["sense", "antisense"], "default": "sense"},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "product_min": {"type": "integer", "default": 120},
                "product_max": {"type": "integer", "default": 380},
                "target_tm_c": {"type": "number", "default": 58.0},
                "min_non_cpg_c_converted": {"type": "integer", "default": 3},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: epigenetics.design_bisulfite_primers(
            epigenetics.BisulfitePrimerInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_lamp_primers",
            "description": "Design 6-region LAMP primer sets (F3, B3, FIP, BIP + optional LF/LB loop primers) with Notomi geometry, Tm gradient, terminal ΔG, and cross-dimer checks.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "include_loop_primers": {"type": "boolean", "default": True},
                "fip_bip_linker": {"type": "string", "enum": ["", "TTTT"], "default": ""},
                "amplicon_min_bp": {"type": "integer", "default": 120},
                "amplicon_max_bp": {"type": "integer", "default": 200},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: isothermal.design_lamp_primers(
            isothermal.LampDesignInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_rpa_primers",
            "description": "Design 30–35 nt RPA long primers (100–500 bp amplicons) with palindrome/homopolymer/hairpin filtering and optional 46–52 nt internal exo probe.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "product_min": {"type": "integer", "default": 100},
                "product_max": {"type": "integer", "default": 500},
                "primer_min_bp": {"type": "integer", "default": 30},
                "primer_max_bp": {"type": "integer", "default": 35},
                "include_exo_probe": {"type": "boolean", "default": True},
                "max_candidates": {"type": "integer", "default": 5},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: isothermal.design_rpa_primers(
            isothermal.RpaDesignInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "evaluate_translation_initiation",
            "description": "Estimate prokaryotic RBS strength (16S anti-SD hybridization ΔG + spacing + TIR folding ΔG) and/or eukaryotic Kozak consensus score.",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "mode": {"type": "string", "enum": ["both", "rbs", "kozak"], "default": "both"},
                "start_codon_index": {"type": "integer", "minimum": 0},
                "scan_all_starts": {"type": "boolean", "default": False},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: rna_regulation.evaluate_translation_initiation(
            rna_regulation.TranslationInitInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "qc_ivt_mrna_template",
            "description": "Quality-check IVT mRNA DNA templates (T7 +1/+2/+3 initiation, Poly(A) tail & segmented linker, flush Type IIS linearization sites, and uridine U% statistics).",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "capping_strategy": {"type": "string", "enum": ["auto", "cleancap_ag", "canonical_ggg"], "default": "auto"},
                "min_poly_a_bp": {"type": "integer", "default": 80},
                "max_uninterrupted_poly_a_bp": {"type": "integer", "default": 60},
            }),
        },
        lambda srv, a: rna_regulation.qc_ivt_mrna_template(
            rna_regulation.IvtMrnaQcInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "design_sirna_shrna",
            "description": "Design 19/21-nt siRNA & shRNA targets (Reynolds + Ui-Tei + 5' ΔΔG asymmetry + Pol III filter + optional local BLAST+ off-target + pLKO.1/pSUPER cloning oligos).",
            "inputSchema": make_schema({
                **SEQ_SOURCE_PROPS,
                "target_length": {"type": "integer", "enum": [19, 21], "default": 19},
                "target_start": {"type": "integer", "minimum": 0},
                "target_end": {"type": "integer", "minimum": 1},
                "min_gc_percent": {"type": "number", "default": 30.0},
                "max_gc_percent": {"type": "number", "default": 52.0},
                "filter_pol3_terminator": {"type": "boolean", "default": True},
                "vector_preset": {"type": "string", "enum": ["plko1_agei_ecori", "psuper_bglii_hindiii", "custom"], "default": "plko1_agei_ecori"},
                "loop_sequence": {"type": "string"},
                "reference_release_id": {"type": "string"},
                "max_candidates": {"type": "integer", "default": 15},
                "conditions": {"type": "object"},
            }),
        },
        lambda srv, a: rna_regulation.design_sirna_shrna(
            rna_regulation.SiRnaDesignInput.model_validate(a),
            store=srv.init_store() if (a.get("project_id") or a.get("sequence_id") or a.get("reference_release_id")) else None,
        ),
    )
    register_tool(
        {
            "name": "list_gel_ladders",
            "description": "List built-in standard agarose gel DNA ladder presets (NEB 1 kb Plus, NEB 1 kb, NEB 100 bp, GeneRuler 1 kb Plus, Lambda-HindIII).",
            "inputSchema": make_schema({}),
        },
        lambda _srv, _a: gel_sizing.list_gel_ladders(),
    )
    register_tool(
        {
            "name": "size_gel_bands",
            "description": "Calibrate gel marker bands via log10(bp) regression & monotone PCHIP spline, compute sample band bp, and optionally compare against expected digest/PCR fragments.",
            "inputSchema": make_schema({
                "ladder_preset": {"type": "string"},
                "well_y": {"type": "number", "default": 0.0},
                "markers": {"type": "array", "minItems": 3, "items": {"type": "object"}},
                "samples": {"type": "array", "items": {"type": "object"}},
                "calibration_method": {"type": "string", "enum": ["auto", "piecewise_monotone", "log_linear", "log_quadratic"], "default": "auto"},
                "expected_bands_bp": {"type": "array", "items": {"type": "integer"}},
                "expected_digest": {"type": "object"},
                "expected_pcr": {"type": "object"},
                "tolerance_percent": {"type": "number", "default": 10.0},
            }, required=["markers"]),
        },
        lambda srv, a: gel_sizing.calibrate_and_size_gel(
            gel_sizing.GelSizeInput.model_validate(a),
            store=srv.init_store() if (a.get("expected_digest") or a.get("expected_pcr")) else None,
        ),
    )
    register_tool(
        {
            "name": "calculate_solution",
            "description": "Calculate wetlab solute mass (m = C*V*MW), C1V1 = C2V2 stock dilution, or multi-step serial dilution tables.",
            "inputSchema": make_schema({
                "mode": {"type": "string", "enum": ["mass_prep", "c1v1", "serial_dilution"], "default": "mass_prep"},
                "molecular_weight_g_mol": {"type": "number"},
                "stock_conc": {"type": "number"},
                "stock_conc_unit": {"type": "string", "enum": ["M", "mM", "uM", "nM"], "default": "M"},
                "target_conc": {"type": "number"},
                "target_conc_unit": {"type": "string", "enum": ["M", "mM", "uM", "nM"], "default": "mM"},
                "target_volume": {"type": "number"},
                "target_volume_unit": {"type": "string", "enum": ["L", "mL", "uL"], "default": "mL"},
                "start_conc": {"type": "number"},
                "start_conc_unit": {"type": "string", "default": "ng/uL"},
                "dilution_factor": {"type": "number", "default": 10.0},
                "steps": {"type": "integer", "default": 6},
                "final_volume_ul": {"type": "number", "default": 100.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_solution(wetlab.SolutionCalcInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "calculate_nanodrop",
            "description": "Quantify dsDNA/ssDNA/RNA/ssOligo/protein from NanoDrop A260/A280/A230 with purity warnings and copy-number/molarity conversion.",
            "inputSchema": make_schema({
                "analyte": {"type": "string", "enum": ["dsDNA", "ssDNA", "RNA", "ssOligo", "protein_a280"], "default": "dsDNA"},
                "a260": {"type": "number"},
                "a280": {"type": "number"},
                "a230": {"type": "number"},
                "concentration_ng_ul": {"type": "number"},
                "path_length_mm": {"type": "number", "default": 10.0},
                "dilution_factor": {"type": "number", "default": 1.0},
                "length_bp": {"type": "integer"},
                "protein_extinction_m": {"type": "number"},
                "protein_mw_kda": {"type": "number"},
            }),
        },
        lambda _srv, a: wetlab.calculate_nanodrop(wetlab.NanoDropInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "calculate_culture",
            "description": "Calculate bacterial OD600 dilution volumes or plasmid transformation efficiency (CFU/ug DNA).",
            "inputSchema": make_schema({
                "mode": {"type": "string", "enum": ["od600_dilution", "transformation_efficiency"], "default": "od600_dilution"},
                "current_od": {"type": "number"},
                "target_od": {"type": "number"},
                "final_volume_ml": {"type": "number"},
                "colonies_counted": {"type": "integer"},
                "dna_ng": {"type": "number"},
                "recovery_volume_ul": {"type": "number", "default": 1000.0},
                "plated_volume_ul": {"type": "number", "default": 100.0},
                "dilution_factor": {"type": "number", "default": 1.0},
            }),
        },
        lambda _srv, a: wetlab.calculate_culture(wetlab.CultureCalcInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "calculate_centrifuge",
            "description": "Convert centrifuge RPM <-> RCF (g) using RCF = 1.118e-5 * r_cm * RPM^2.",
            "inputSchema": make_schema({
                "radius_cm": {"type": "number", "default": 8.4},
                "rpm": {"type": "number"},
                "rcf_g": {"type": "number"},
            }),
        },
        lambda _srv, a: wetlab.calculate_centrifuge(wetlab.CentrifugeInput.model_validate(a)),
    )
    register_tool(
        {
            "name": "scale_standard_buffer",
            "description": "List standard molecular biology buffer recipes (TAE, TBE, PBS, LB, Tris-HCl, EDTA, TE, SOC) or scale a recipe to target_volume_ml.",
            "inputSchema": make_schema({
                "buffer_id": {"type": "string"},
                "target_volume_ml": {"type": "number", "default": 500.0},
            }),
        },
        lambda _srv, a: (
            wetlab.scale_standard_buffer(wetlab.BufferScaleInput.model_validate(a))
            if a.get("buffer_id")
            else wetlab.list_standard_buffers()
        ),
    )
