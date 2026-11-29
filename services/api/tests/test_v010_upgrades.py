"""Comprehensive unit, contract, and real-engine regression tests for OpenMolLab 0.10.0 upgrades.

Covers all 14 modern bioinformatic algorithm & Primer Premier 6-surpassing primer workflow upgrades
plus the 3 0.10.0 product upgrades (Sanger assembly archiving/report embedding, .ab1 heterozygous
double-peak detection, and sequence feature editing), across HTTP API, CLI, and MCP.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from openmollab import (
    bio,
    cli,
    cloning,
    codon_opt,
    crispr,
    engines,
    msa,
    multiplex,
    primer_workflows,
    references,
    sanger,
    thermo,
    wetlab,
)
from openmollab.mcp_server import MCPServer
from openmollab.storage import Store
from test_backend import BASE, client, ok, project, wait
from test_free_design import GFP_CDS


# Deterministic 2.4 kb non-repetitive DNA fixture (high complexity, linear & circular safe).
def _make_nonrepetitive_dna(length: int, seed: int = 1337) -> str:
    state = seed
    alphabet = "ACGT"
    out: list[str] = []
    for _ in range(length):
        state = (1103515245 * state + 12345) & 0x7FFFFFFF
        out.append(alphabet[(state >> 16) & 3])
    # Break any accidental 5-bp homopolymers for clean primer design.
    dna = "".join(out)
    for b, alt in (("AAAAA", "AACAA"), ("TTTTT", "TTGTT"), ("CCCCC", "CCACC"), ("GGGGG", "GGTGG")):
        while b in dna:
            dna = dna.replace(b, alt)
    return dna


LONG_TEMPLATE = _make_nonrepetitive_dna(2400, seed=2026)


def _het_ab1_bytes(bases: str = "ACGTA", het_idx: int = 2) -> bytes:
    """Create a valid ABIF v1.01 binary trace with a strong heterozygous double-peak at het_idx."""
    n = len(bases)
    samples = n * 20
    peaks = [10 + i * 20 for i in range(n)]
    order = "GATC"
    channel_data: dict[str, list[int]] = {b: [10] * samples for b in order}
    for i, b in enumerate(bases):
        p = peaks[i]
        for off in range(-2, 3):
            weight = 1.0 - abs(off) * 0.25
            channel_data[b][p + off] = int(900 * weight)
        if i == het_idx:
            # Secondary peak at 60% of primary height (G + A -> IUPAC R)
            alt = "A" if b != "A" else "G"
            for off in range(-2, 3):
                weight = 1.0 - abs(off) * 0.25
                channel_data[alt][p + off] = int(540 * weight)
    phred = bytes([40] * n)
    header = b"ABIF" + struct.pack(">H", 101)
    entries: list[tuple[bytes, int, int, int, bytes]] = [
        (b"FWO_", 1, 2, 1, order.encode("ascii")),
        (b"PBAS", 2, 2, 1, bases.encode("ascii")),
        (b"PCON", 2, 2, 1, phred),
        (b"PLOC", 2, 4, 2, struct.pack(f">{n}H", *peaks)),
    ]
    for ch_idx, base in enumerate(order, start=9):
        entries.append((b"DATA", ch_idx, 4, 2, struct.pack(f">{samples}h", *channel_data[base])))

    body = bytearray()
    dir_entries = []
    offset_base = 128
    for tag, num, etype, esize, raw in entries:
        cnt = len(raw) // esize
        if len(raw) <= 4:
            data_field = struct.unpack(">I", raw.ljust(4, b"\x00"))[0]
        else:
            data_field = offset_base + len(body)
            body.extend(raw)
        dir_entries.append(struct.pack(">4sIHHIII4x", tag, num, etype, esize, cnt, len(raw), data_field))

    dir_offset = offset_base + len(body)
    root_entry = struct.pack(">4sIHHIII4x", b"tdir", 1, 1023, 28, len(dir_entries), len(dir_entries) * 28, dir_offset)
    full_header = (header + root_entry).ljust(128, b"\x00")
    return bytes(full_header) + bytes(body) + b"".join(dir_entries)


# ---------------------------------------------------------------------------
# Item 1: Long-oligo (>60 bp) Full-Chain DNA MFE Folding
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item1_long_oligo_full_chain_mfe_folding():
    # 78 bp oligo where 5'-end (12 bp) pairs directly with 3'-end (12 bp) across a 54 bp span!
    # A 60-bp sliding window misses this long-range interaction; full-chain Zuker DP catches it.
    stem5 = "GCGTACGCATCG"
    stem3 = bio.reverse_complement(stem5)
    linker = "ATATATATCATACGTACACTATCATACATATACACTCATATCATACATATACAC"  # 54 bp
    oligo = stem5 + linker + stem3
    assert len(oligo) == 78

    folded = thermo.fold_dna_mfe(oligo, temp_c=37.0)
    assert folded.structure_found is True
    assert folded.dg / 1000.0 < -6.0
    assert folded.max_pair_span_bp > 60
    assert folded.dot_bracket is not None and len(folded.dot_bracket) == len(oligo)
    assert "(" in folded.dot_bracket and ")" in folded.dot_bracket

    # Through /tools/thermo engine endpoint (keeps both new full-chain and legacy warning tags).
    res = engines.analyze_oligos(thermo.ThermoParams(forward=oligo))
    assert "OLIGO_OVER_60BP_FULL_CHAIN_MFE_FOLDED" in res["evidence"]["warnings"]
    assert "OLIGO_OVER_60BP_3PRIME_WINDOW_THERMO" in res["evidence"]["warnings"]
    hp = res["oligos"]["forward"]["hairpin"]
    assert hp["structure_found"] is True and hp["delta_g_kcal_mol"] < -6.0
    assert hp["folding_method"] in {
        "full_chain_zuker_dna_mfe_v1",
        "full_chain_zuker_plus_primer3_local_v1",
        "viennarna_dna_mfe_v1",
    }


# ---------------------------------------------------------------------------
# Item 2: Large-Scale Multiplex PCR (SADDLE SA + Tiled Multi-Pool Panel)
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item2_saddle_multiplex_optimize_and_tiled_panel():
    # Build 12 targets each with 3 candidate pairs: candidate 0 intentionally carries a complementary
    # 3'-end tail causing heavy dimers, while candidates 1-2 are clean. SADDLE must lower panel loss.
    bad_tail = "GCGCGCGC"
    targets = []
    for idx in range(12):
        base_f = LONG_TEMPLATE[idx * 150 + 10:idx * 150 + 30]
        base_r = bio.reverse_complement(LONG_TEMPLATE[idx * 150 + 110:idx * 150 + 130])
        clean_f1 = LONG_TEMPLATE[idx * 150 + 22:idx * 150 + 42]
        clean_r1 = bio.reverse_complement(LONG_TEMPLATE[idx * 150 + 120:idx * 150 + 140])
        clean_f2 = LONG_TEMPLATE[idx * 150 + 34:idx * 150 + 54]
        clean_r2 = bio.reverse_complement(LONG_TEMPLATE[idx * 150 + 126:idx * 150 + 146])
        targets.append({
            "name": f"Target_{idx + 1}",
            "candidates": [
                {"forward": base_f[:12] + bad_tail, "reverse": base_r[:12] + bad_tail},
                {"forward": clean_f1, "reverse": clean_r1},
                {"forward": clean_f2, "reverse": clean_r2},
            ],
        })

    req = multiplex.SaddleOptimizeRequest.model_validate({
        "targets": targets,
        "pool_count": 2,
        "sa_iterations": 800,
        "seed": 7,
    })
    res1 = multiplex.optimize_multiplex_panel(req)
    res2 = multiplex.optimize_multiplex_panel(req)
    assert res1 == res2  # Deterministic with seed
    assert res1["method"] == "saddle_simulated_annealing_multiplex_v1"
    assert res1["target_count"] == 12 and res1["pool_count"] == 2
    assert res1["total_optimized_saddle_loss"] <= res1["total_initial_saddle_loss"]
    assert len(res1["pools"]) == 2
    assert sum(p["target_count"] for p in res1["pools"]) == 12
    assert res1["validation"] == "untested"

    # PrimalScheme-style tiled multiplex panel on 1.6 kb template across 2 pools
    tile_req = multiplex.TiledPanelRequest.model_validate({
        "sequence": LONG_TEMPLATE[:1600],
        "name": "ViralSeg1600",
        "amplicon_size_bp": 400,
        "min_overlap_bp": 60,
        "pool_count": 2,
        "candidates_per_tile": 4,
        "sa_iterations": 400,
        "seed": 42,
    })
    tiled = multiplex.design_tiled_multiplex_panel(tile_req)
    assert tiled["method"] == "primalscheme_saddle_tiled_multiplex_v1"
    assert tiled["designed_tile_count"] >= 4
    assert tiled["coverage_fraction"] > 0.85
    assert "pool,tile,side,sequence_5to3" in tiled["order_csv"]


# ---------------------------------------------------------------------------
# Item 3: Polymerase Buffer-Specific Tm & PCR Kinetics
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item3_polymerase_buffer_tm_and_kinetics():
    fwd = "ATGGCTAGCAAAGGAGAAGAAC"
    rev = "TTTGTATAGTTCATCCATGCCA"
    std_tm = thermo.calc_polymerase_tm(fwd, thermo.Conditions(polymerase="standard"))["tm_c"]
    q5_tm = thermo.calc_polymerase_tm(fwd, thermo.Conditions(polymerase="neb_q5"))["tm_c"]
    phu_tm = thermo.calc_polymerase_tm(fwd, thermo.Conditions(polymerase="phusion_hf"))["tm_c"]
    q5_dmso = thermo.calc_polymerase_tm(fwd, thermo.Conditions(polymerase="neb_q5", dmso_percent=5.0))["tm_c"]

    assert q5_tm > std_tm + 3.0  # Q5 high-salt buffer raises apparent Tm significantly
    assert phu_tm > std_tm + 1.5
    assert q5_dmso < q5_tm - 2.0  # 5% DMSO depresses Tm by ~3 C

    kin = thermo.predict_pcr_kinetics(fwd, rev, thermo.Conditions(polymerase="neb_q5"))
    assert kin["polymerase"] == "neb_q5"
    assert kin["recommended_anneal_tm_c"] > 50.0
    curve = kin["annealing_curve"]
    assert len(curve) >= 5
    # Equilibrium bound fraction must decrease monotonically with increasing temperature
    fracs = [pt["effective_pair_binding"] for pt in curve]
    assert fracs == sorted(fracs, reverse=True)

    mix = wetlab.calculate_pcr_mix(wetlab.PCRMixInput(
        polymerase="Q5", forward_primer=fwd, reverse_primer=rev, dmso_percent=3.0,
    ))
    assert mix["tm_model"] == thermo.POLYMERASE_PROFILES["neb_q5"]["tm_model"]
    assert mix["pcr_kinetics"]["polymerase"] == "neb_q5"
    assert mix["forward_tm_c"] < q5_tm


# ---------------------------------------------------------------------------
# Item 4: Golden Gate Pryor (2020) 256x256 Empirical Ligation Matrix
# ---------------------------------------------------------------------------

@pytest.mark.contract
def test_item4_golden_gate_pryor_256x256_and_optimizer():
    # Classic high-fidelity 4-part set vs palindromic/colliding set
    good = cloning.evaluate_gg_fidelity(["GGAG", "TACT", "AATG", "GCTT"], enzyme="BsaI")
    good_rev = cloning.evaluate_gg_fidelity(["GCTT", "AATG", "TACT", "GGAG"], enzyme="BsaI")
    assert good["model"] == "pryor_2020_empirical_256x256_v1"
    assert good["estimated_assembly_fidelity"] == good_rev["estimated_assembly_fidelity"]
    assert good["estimated_assembly_fidelity"] >= 0.90

    # Enzyme-specific matrices differ between BsaI and BbsI
    good_bbsi = cloning.evaluate_gg_fidelity(["GGAG", "TACT", "AATG", "GCTT"], enzyme="BbsI")
    assert good_bbsi["dataset"] != good["dataset"]

    # Palindrome detection
    pal = cloning.evaluate_gg_fidelity(["AATT", "GGAG", "TACT"], enzyme="BsaI")
    assert any(c["kind"] == "palindrome_self_ligation" for c in pal["overhang_conflicts"])
    assert pal["estimated_assembly_fidelity"] < good["estimated_assembly_fidelity"]

    # High-fidelity 12-junction overhang set optimizer
    opt = cloning.optimize_gg_overhangs(cloning.GoldenGateOverhangSetInput(
        enzyme="BsaI", count=12, fixed_overhangs=["AATG", "GCTT"], seed=42,
    ))
    assert len(opt["overhangs"]) == 12
    assert "AATG" in opt["overhangs"] and "GCTT" in opt["overhangs"]
    assert opt["ligation_fidelity"]["estimated_assembly_fidelity"] >= 0.90


# ---------------------------------------------------------------------------
# Item 5: CRISPR Rule Set 2/3 Activity + Doench 2016 CFD Off-Target Scoring
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item5_crispr_rs23_and_cfd_scoring(tmp_path):
    # Exact Doench 2016 CFD mathematical behavior:
    # Exact match + NGG PAM -> 1.0; non-canonical NAG PAM -> ~0.259; seed mismatch (pos 19) << distal mismatch (pos 1)
    spacer = "GCTGAAGCACTGCACGCCGT"
    assert crispr.calc_cfd_score(spacer, spacer, "AGG") == pytest.approx(1.0, abs=1e-4)
    nag_score = crispr.calc_cfd_score(spacer, spacer, "AAG")
    assert 0.20 < nag_score < 0.35
    distal_mm = crispr.calc_cfd_score(spacer, "A" + spacer[1:], "AGG")
    seed_mm = crispr.calc_cfd_score(spacer, spacer[:18] + "A" + spacer[19:], "AGG")
    assert seed_mm < distal_mm

    # Rule Set 2/3 scoring with tracrRNA Chen2013 vs Hsu2013 on GFP_CDS (circular)
    res_chen = crispr.design_crispr_guides(crispr.CrisprDesignInput(
        sequence=GFP_CDS, topology="circular", nuclease="SpCas9", tracr_rna="Chen2013", max_candidates=10,
    ))
    res_hsu = crispr.design_crispr_guides(crispr.CrisprDesignInput(
        sequence=GFP_CDS, topology="circular", nuclease="SpCas9", tracr_rna="Hsu2013", max_candidates=10,
    ))
    assert res_chen["returned_guides"] > 0
    assert res_chen["method"] == "crispr_grna_design_v2"
    assert len(res_chen["candidates"][0]["context_30mer"]) == 30
    assert res_chen["candidates"][0]["scoring_model"].startswith("doench_rs2_rs3_context30_")
    assert res_hsu["tracr_rna"] == "Hsu2013"

    # End-to-end BLAST+ off-target screen with CFD specificity score
    assert references.capability()["available"]
    store = Store(tmp_path)
    store.initialize()
    mut_gfp = GFP_CDS[:120] + ("A" if GFP_CDS[120] != "A" else "G") + GFP_CDS[121:]
    idx = references.index_reference_sync(
        store,
        {"dataset_id": "gfp-ot", "name": "GFP OT", "format": "fasta", "text": f">GFP_WT\n{GFP_CDS}\n>GFP_Mut\n{mut_gfp}\n"},
        lambda args, data: __import__("openmollab").processes.execute(args, data, timeout=30, combine=False),
    )
    screened = crispr.design_crispr_guides(
        crispr.CrisprDesignInput(
            sequence=GFP_CDS, nuclease="SpCas9", max_candidates=5,
            reference_release_id=idx["release_id"], off_target_top_k=3,
        ),
        store=store,
    )
    ot = screened["candidates"][0]["off_target_screen"]
    assert ot["off_target_model"] == "doench_2016_cfd_v1"
    assert 0.0 <= ot["cfd_specificity_score"] <= 100.0


# ---------------------------------------------------------------------------
# Item 6: DNA Chisel-Style Global Constraint-Solving Codon Optimization
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item6_codon_opt_dp_sa_constraints():
    protein = "MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKRHDFFKSAMPEGYVQERTIF"
    res1 = codon_opt.optimize_codons(codon_opt.CodonOptimizeInput(
        protein_sequence=protein, host="ecoli", avoid_enzymes=["BsaI", "EcoRI", "BamHI"],
        solver="dp_sa", sa_iterations=400, seed=123, include_stop=True,
    ))
    res2 = codon_opt.optimize_codons(codon_opt.CodonOptimizeInput(
        protein_sequence=protein, host="ecoli", avoid_enzymes=["BsaI", "EcoRI", "BamHI"],
        solver="dp_sa", sa_iterations=400, seed=123, include_stop=True,
    ))
    assert res1 == res2  # Deterministic with seed
    assert res1["method"] == "multi_objective_codon_optimization_v2"
    assert res1["solver"] == "dna_chisel_dp_sa_v1"
    assert res1["translation_verified"] is True
    assert res1["constraints_satisfied"] is True
    assert len(res1["constraint_report"]) >= 5
    assert "before_after" in res1 and res1["before_after"]["cai"]["after"] > 0.5


# ---------------------------------------------------------------------------
# Item 7: Modern MSA Engine (Local MAFFT / MUSCLE v5 + UPGMA Progressive Fallback)
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item7_msa_mafft_and_upgma_progressive():
    # Four diverged sequences with internal indels where UPGMA progressive & MAFFT shine
    base = LONG_TEMPLATE[:240]
    s1 = base
    s2 = base[:80] + "ATGCTA" + base[80:160] + base[166:]
    s3 = base[:40] + "CCGG" + base[40:120] + base[124:200] + "TTAA" + base[200:]
    s4 = base[:80] + "ATGCTA" + base[80:150] + "G" + base[151:]
    seq_entries = [
        {"name": "S1", "sequence": s1},
        {"name": "S2", "sequence": s2},
        {"name": "S3", "sequence": s3},
        {"name": "S4", "sequence": s4},
    ]

    # Built-in UPGMA progressive + iterative refinement
    prog = msa.align_multiple_sequences(msa.MSAInput.model_validate({"sequences": seq_entries, "engine": "progressive"}))
    assert prog["engine_used"] == "progressive"
    assert prog["sequence_count"] == 4
    assert all(len(a["aligned_sequence"]) == prog["alignment_length"] for a in prog["aligned_sequences"])
    # De-gapped sequences must match originals identically
    for orig, aln in zip((s1, s2, s3, s4), prog["aligned_sequences"]):
        assert aln["aligned_sequence"].replace("-", "") == orig

    # Auto mode uses local MAFFT if installed on host (e.g. /usr/local/bin/mafft)
    cap = msa.capability()
    auto_res = msa.align_multiple_sequences(msa.MSAInput.model_validate({"sequences": seq_entries, "engine": "auto"}))
    if cap["engines"]["mafft"]["available"]:
        assert auto_res["engine_used"] == "mafft"
    else:
        assert auto_res["engine_used"] in {"muscle", "progressive"}


# ---------------------------------------------------------------------------
# Items 8-14: Professional Primer Premier 6-Surpassing Primer Workflows
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_item8_template_hairpin_avoidance():
    # Embed a strong 44 bp inverted-repeat hairpin right in the middle of a clean 500 bp template.
    arm = "GCGCATCGATGCGTACGCAT"  # 20 bp GC-rich stem
    hp_block = arm + "TTAA" + bio.reverse_complement(arm)
    tpl = LONG_TEMPLATE[:220] + hp_block + LONG_TEMPLATE[220:460]
    hp_start, hp_end = 220, 220 + len(hp_block)

    scan = primer_workflows.analyze_template_structure(
        primer_workflows.TemplateStructureInput(sequence=tpl, dg_threshold_kcal_mol=-4.5)
    )
    assert scan["region_count"] >= 1
    assert any(r["start"] <= hp_end and r["end"] >= hp_start for r in scan["regions"])

    # Run Primer3 with avoid_template_hairpins=True and confirm no primer overlaps the excluded hairpin
    params = engines.DesignParams(profile="standard-pcr-v1", candidate_count=3, avoid_template_hairpins=True)
    res = engines.design(
        {"name": "HP_Tpl", "sequence": tpl, "topology": "linear", "features": []},
        params,
        lambda args, data: __import__("openmollab").processes.execute(args, data, timeout=30, combine=False),
    )
    assert res["avoided_template_structures"]["region_count"] >= 1
    assert res["candidates"]
    excluded = res["avoided_template_structures"]["regions"]
    for cand in res["candidates"]:
        for side in ("forward", "reverse"):
            ps, pe = cand[side]["start"], cand[side]["end"]
            assert not any(ps < r["end"] and pe > r["start"] for r in excluded)


@pytest.mark.real_engine
def test_item9_degenerate_primers_from_msa_and_protein():
    # 1. From MSA of homologous variants with scattered point mutations
    base = LONG_TEMPLATE[:350]
    muts = [15, 62, 140, 275, 310]
    v2 = list(base)
    for pos in muts:
        v2[pos] = "G" if v2[pos] == "A" else ("A" if v2[pos] == "G" else ("T" if v2[pos] == "C" else "C"))
    res_msa = primer_workflows.design_degenerate_primers(primer_workflows.DegeneratePrimerInput.model_validate({
        "sequences": [{"name": "Var1", "sequence": base}, {"name": "Var2", "sequence": "".join(v2)}],
        "max_degeneracy": 32,
        "three_prime_exact_bp": 4,
        "max_three_prime_degeneracy": 1,
        "product_min": 80,
        "product_max": 320,
    }))
    assert res_msa["source_mode"] == "msa_iupac_consensus"
    assert res_msa["candidate_count"] >= 1
    top = res_msa["candidates"][0]
    assert top["forward"]["degeneracy"] <= 32 and top["forward"]["three_prime_degeneracy"] == 1
    assert top["forward"]["tm_min_c"] <= top["forward"]["tm_max_c"]

    # 2. From protein back-translation (rich in low-degeneracy Met/Trp/Cys/Phe/Tyr/His/Gln/Asn/Lys/Asp/Glu)
    prot = "MWCFYHQNKDEWMCFYHQNKDE" + "AGVLIPST" * 6 + "MWCFYHQNKDEWMCFYHQNKDE"
    res_prot = primer_workflows.design_degenerate_primers(primer_workflows.DegeneratePrimerInput(
        protein_sequence=prot,
        max_degeneracy=128,
        three_prime_exact_bp=2,
        max_three_prime_degeneracy=2,
        product_min=60,
        product_max=280,
    ))
    assert res_prot["source_mode"] == "protein_back_translation"
    assert res_prot["candidate_count"] >= 1


@pytest.mark.real_engine
def test_item10_sequencing_primer_walking_linear_and_circular():
    lin = primer_workflows.design_sequencing_walking(primer_workflows.PrimerWalkingInput(
        sequence=LONG_TEMPLATE[:2200], topology="linear", read_length_bp=600, overlap_bp=100, strand_mode="both",
    ))
    assert lin["primer_count"] >= 6
    assert lin["coverage_summary"]["covered_1x_fraction"] >= 0.90
    assert "SeqWalk_F1" in lin["order_csv"] and "SeqWalk_R1" in lin["order_csv"]

    circ = primer_workflows.design_sequencing_walking(primer_workflows.PrimerWalkingInput(
        sequence=LONG_TEMPLATE[:2000], topology="circular", read_length_bp=600, overlap_bp=100, strand_mode="both",
    ))
    assert circ["template_topology"] == "circular"
    assert circ["coverage_summary"]["covered_1x_fraction"] >= 0.95
    assert circ["coverage_summary"]["bidirectional_fraction"] >= 0.90


@pytest.mark.real_engine
def test_item11_nested_and_semi_nested_pcr():
    tpl = LONG_TEMPLATE[:1200]
    full = primer_workflows.design_nested_pcr(primer_workflows.NestedPCRInput(
        sequence=tpl, mode="nested", outer_product_min=450, outer_product_max=900,
        inner_product_min=120, inner_product_max=280,
    ))
    assert full["candidate_count"] >= 1
    c0 = full["candidates"][0]
    assert c0["nesting_verified"] is True
    assert c0["outer_pair"]["product"]["start"] < c0["inner_pair"]["product_start"]
    assert c0["inner_pair"]["product_end"] < c0["outer_pair"]["product"]["end"]

    semi = primer_workflows.design_nested_pcr(primer_workflows.NestedPCRInput(
        sequence=tpl, mode="semi_nested_forward", outer_product_min=450, outer_product_max=900,
        inner_product_min=120, inner_product_max=300,
    ))
    assert semi["candidate_count"] >= 1
    s0 = semi["candidates"][0]
    assert s0["inner_pair"]["forward"]["sequence"] == s0["outer_pair"]["forward"]["sequence"]
    assert s0["inner_pair"]["reverse"]["sequence"] != s0["outer_pair"]["reverse"]["sequence"]


@pytest.mark.real_engine
def test_item12_snp_genotyping_flanking_and_arms():
    tpl = LONG_TEMPLATE[:800]
    p1 = 350
    ref1 = tpl[p1]
    alt1 = "G" if ref1 != "G" else "A"
    p2 = 410
    ref2 = tpl[p2]
    alt2 = "C" if ref2 != "C" else "T"

    res = primer_workflows.design_snp_genotyping(primer_workflows.SNPGenotypingInput.model_validate({
        "sequence": tpl,
        "snps": [
            {"position": p1, "ref_base": ref1, "alt_base": alt1, "label": "rsPrimary"},
            {"position": p2, "ref_base": ref2, "alt_base": alt2, "label": "rsNearby"},
        ],
        "primary_snp_index": 0,
        "mode": "both",
        "destabilizing_mismatch": "penultimate_2",
    }))
    # 1. Flanking mode: primary SNP inside amplicon and neither primer touches any SNP
    fl = res["flanking"]
    assert fl["candidate_count"] >= 1
    fc = fl["candidates"][0]
    assert fc["product"]["start"] < p1 < fc["product"]["end"]
    for side in ("forward", "reverse"):
        ps, pe = fc[side]["start"], fc[side]["end"]
        assert not (ps <= p1 < pe) and not (ps <= p2 < pe)

    # 2. ARMS allele-specific mode: 3' terminal anchor differs between ref & alt + deliberate -2 mismatch
    arms = res["allele_specific"]
    assert arms["design_count"] >= 1
    ad = arms["designs"][0]
    assert ad["destabilizing_mismatch_offset_from_3p"] == 2
    assert ad["ref_specific_primer"]["sequence"][-1] != ad["alt_specific_primer"]["sequence"][-1]
    assert ad["ref_specific_primer"]["sequence"][:-1] == ad["alt_specific_primer"]["sequence"][:-1]
    assert ad["specificity_delta_dg_kcal_mol"] > 0.0  # Mismatched allele is destabilized relative to match


@pytest.mark.real_engine
def test_item13_pre_design_blast_homology_masking(tmp_path):
    assert references.capability()["available"]
    store = Store(tmp_path)
    store.initialize()

    # Template has a 180 bp conserved region shared with a paralog in the local BLAST+ panel.
    shared_domain = LONG_TEMPLATE[200:380]
    query_tpl = LONG_TEMPLATE[:600]
    paralog = LONG_TEMPLATE[1200:1320] + shared_domain + LONG_TEMPLATE[1400:1550]

    idx = references.index_reference_sync(
        store,
        {
            "dataset_id": "paralog-bg",
            "name": "Paralog Panel",
            "format": "fasta",
            "text": f">QuerySelf\n{query_tpl}\n>ParalogGene\n{paralog}\n",
        },
        lambda args, data: __import__("openmollab").processes.execute(args, data, timeout=30, combine=False),
    )

    masked = primer_workflows.design_homology_masked_primers(
        primer_workflows.HomologyMaskedDesignInput(
            sequence=query_tpl,
            reference_release_id=idx["release_id"],
            min_identity_percent=85.0,
            min_hit_length_bp=40,
            exclude_self_exact=True,
        ),
        store=store,
    )
    assert masked["skipped_self_hits"] == 1
    assert masked["masked_region_count"] >= 1
    assert any(r["start"] <= 210 and r["end"] >= 370 for r in masked["masked_homology_regions"])
    assert masked["design"]["candidates"]
    # Designed primers must stay completely outside masked homologous regions
    for cand in masked["design"]["candidates"]:
        for side in ("forward", "reverse"):
            ps, pe = cand[side]["start"], cand[side]["end"]
            assert not any(ps < r["end"] and pe > r["start"] for r in masked["masked_homology_regions"])


@pytest.mark.real_engine
def test_item14_manual_primer_false_priming_and_partner_match():
    # Plant a 4-mismatch false priming site of primer [40:60] at position 350!
    base = list(LONG_TEMPLATE[:600])
    primer = "".join(base[40:60])
    decoy = list(primer)
    for idx in (1, 3, 6, 9):  # 4 mismatches in 5' half -> 3' end matches perfectly -> HIGH false-priming risk!
        decoy[idx] = "A" if decoy[idx] != "A" else "C"
    base[350:370] = decoy
    tpl = "".join(base)

    ev = primer_workflows.evaluate_manual_primer(primer_workflows.ManualPrimerEvalInput(
        sequence=tpl, start=40, length=20, strand=1, false_priming_max_mismatches=5,
        conditions=thermo.Conditions(polymerase="neb_q5"),
    ))
    assert ev["primer"]["sequence"] == primer
    assert ev["primer"]["polymerase"] == "neb_q5"
    assert 0.0 <= ev["quality_score"] <= 100.0
    assert any(s["start"] == 350 and s["mismatches"] == 4 and s["extension_risk"] == "high" for s in ev["false_priming"]["sites"])

    matched = primer_workflows.match_partner_primer(primer_workflows.MatchPartnerInput(
        sequence=tpl, locked_sequence=primer, locked_side="forward",
    ))
    assert matched["locked_sequence"] == primer
    assert matched["design"]["candidates"]
    assert matched["design"]["candidates"][0]["forward"]["sequence"] == primer
    assert "partner_false_priming" in matched["design"]["candidates"][0]


# ---------------------------------------------------------------------------
# Items 15-17: Sanger Assembly Archiving/Report, Het Double-Peaks, Feature Edit + HTTP/CLI/MCP
# ---------------------------------------------------------------------------

@pytest.mark.real_engine
def test_items15_16_17_sanger_archive_het_peaks_feature_edit_and_cli_mcp(tmp_path):
    # Item 16: .ab1 heterozygous double-peak detection
    het_raw = _het_ab1_bytes("ACGTA", het_idx=2)
    parsed = sanger.parse_trace(het_raw)
    assert parsed["heterozygous_peak_count"] == 1
    hp = parsed["heterozygous_peaks"][0]
    assert hp["base_index"] == 2 and hp["primary_base"] == "G" and hp["secondary_base"] == "A"
    assert hp["iupac_code"] == "R" and 0.50 <= hp["secondary_ratio"] <= 0.70

    # Items 15 & 17 via live FastAPI client: archive sanger_assembly -> embed in RUO report + PATCH features
    ws = tmp_path / "api-ws"
    with client(ws, True) as c:
        pid = project(c)
        imp = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": LONG_TEMPLATE[:600], "name": "Construct600",
        }), 201)
        sid = imp["records"][0]["id"]

        # Item 17: PATCH features creates revision 2 immutably
        patched = ok(c.patch(f"{BASE}/sequences/{sid}", json={
            "expected_revision": 1,
            "features": [{
                "type": "CDS",
                "segments": [{"start": 30, "end": 450, "strand": 1}],
                "qualifiers": {"label": ["CustomORF"]},
            }],
        }))
        assert patched["revision"] == 2 and len(patched["features"]) == 1
        assert patched["features"][0]["qualifiers"]["label"] == ["CustomORF"]

        # Design & save a primer pair to link the archived Sanger assembly
        job = ok(c.post(f"{BASE}/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": sid, "revision": 2},
            "parameters": {"profile": "standard-pcr-v1", "candidate_count": 2, "avoid_template_hairpins": True},
        }), 202)
        run_id = wait(c, job)["run_id"]
        cand_id = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
        pair_id = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs", json={
            "design_run_id": run_id, "candidate_id": cand_id,
        }), 201)["saved_pair_id"]

        # Item 15: Archive Sanger multi-read assembly as evidence_runs (kind='sanger_assembly')
        r1 = LONG_TEMPLATE[20:260]
        r2 = bio.reverse_complement(LONG_TEMPLATE[200:520])
        asm_ev = ok(c.post(f"{BASE}/projects/{pid}/evidence-runs/sanger-assembly", json={
            "sequence_id": sid,
            "revision": 2,
            "reads": [
                {"name": "ReadF", "read": r1},
                {"name": "ReadR", "read": r2},
            ],
            "label": "FullConstructCheck",
            "saved_pair_id": pair_id,
        }), 201)
        assert asm_ev["kind"] == "sanger_assembly"
        detail = ok(c.get(f"{BASE}/projects/{pid}/evidence-runs/{asm_ev['id']}"))
        assert detail["result"]["analysis"]["aligned_read_count"] == 2

        # Embed archived sanger_assembly inside frozen RUO report (JSON + HTML)
        rep_job = ok(c.post(f"{BASE}/projects/{pid}/reports", json={
            "saved_pair_id": pair_id, "evidence_run_ids": [asm_ev["id"]],
        }), 202)
        report_id = wait(c, rep_job)["report_id"]
        rep_json = ok(c.get(f"{BASE}/reports/{report_id}"))
        assert rep_json["measured_evidence"][0]["kind"] == "sanger_assembly"
        rep_html = c.get(f"{BASE}/reports/{report_id}?format=html").text
        assert "sanger_assembly" in rep_html and "sanger_multi_read_assembly" in rep_html

        # Verify HTTP routes for 0.10.0 tools respond cleanly
        gg_opt = ok(c.post(f"{BASE}/tools/cloning/golden-gate/overhangs", json={"enzyme": "BsaI", "count": 6}))
        assert len(gg_opt["overhangs"]) == 6
        manual_http = ok(c.post(f"{BASE}/tools/primers/manual-evaluate", json={
            "project_id": pid, "sequence_id": sid, "start": 40, "length": 20, "strand": 1,
        }))
        assert "quality_score" in manual_http

        # Local auto-optimizer improves a poly-T baseline primer and returns ranked top candidates
        poly_tpl = LONG_TEMPLATE[:60] + "ATCCTTTTTTTCTGCGCGTA" + LONG_TEMPLATE[80:220]
        opt_http = ok(c.post(f"{BASE}/tools/primers/manual-optimize", json={
            "sequence": poly_tpl, "topology": "circular", "start": 60, "length": 20, "strand": 1,
            "search_radius_bp": 25, "min_length": 18, "max_length": 24, "target_tm_c": 60.0,
        }))
        assert opt_http["method"] == "manual_primer_local_optimize_v1"
        assert opt_http["best"]["quality_score"] > opt_http["baseline"]["quality_score"]
        assert opt_http["score_improvement"] > 0
        assert len(opt_http["top_candidates"]) >= 3
        assert opt_http["top_candidates"][0]["quality_score"] == opt_http["best"]["quality_score"]
        assert opt_http["validation"] == "untested"

    # CLI & MCP roundtrip verification for new 0.10.0 commands & tools
    cli_ws = tmp_path / "cli-ws"
    out_gg = json.loads(_run_cli(cli_ws, ["gg-overhangs", "--enzyme", "BsaI", "--count", "6"]))
    assert len(out_gg["overhangs"]) == 6
    out_walk = json.loads(_run_cli(cli_ws, ["primer-walking", "--sequence", LONG_TEMPLATE[:1400], "--strand-mode", "forward"]))
    assert out_walk["primer_count"] >= 2
    out_man = json.loads(_run_cli(cli_ws, ["manual-primer", "--sequence", LONG_TEMPLATE[:400], "--start", "30", "--length", "20", "--polymerase", "neb_q5"]))
    assert out_man["primer"]["polymerase"] == "neb_q5"
    out_opt = json.loads(_run_cli(cli_ws, ["optimize-primer", "--sequence", LONG_TEMPLATE[:400], "--start", "40", "--length", "20", "--radius", "20"]))
    assert out_opt["best"]["quality_score"] >= out_opt["baseline"]["quality_score"]

    mcp = MCPServer(tmp_path / "mcp-ws")
    tool_names = {t["name"] for t in mcp.list_tools()}
    expected_new_mcp = {
        "optimize_multiplex_panel",
        "design_tiled_multiplex",
        "optimize_golden_gate_overhangs",
        "analyze_template_structure",
        "design_degenerate_primers",
        "design_primer_walking",
        "design_nested_pcr",
        "design_snp_genotyping",
        "design_homology_masked_primers",
        "evaluate_manual_primer",
        "optimize_manual_primer",
        "match_partner_primer",
        "archive_sanger_assembly",
    }
    assert expected_new_mcp <= tool_names
    mcp_gg = mcp.call_tool("optimize_golden_gate_overhangs", {"enzyme": "BsmBI", "count": 6})
    assert len(mcp_gg["overhangs"]) == 6 and mcp_gg["validation"] == "untested"
    mcp_man = mcp.call_tool("evaluate_manual_primer", {
        "sequence": LONG_TEMPLATE[:400], "start": 50, "length": 20, "strand": 1,
    })
    assert 0.0 <= mcp_man["quality_score"] <= 100.0
    mcp_opt = mcp.call_tool("optimize_manual_primer", {
        "sequence": LONG_TEMPLATE[:400], "start": 50, "length": 20, "strand": 1, "search_radius_bp": 20,
    })
    assert mcp_opt["best"]["quality_score"] >= mcp_opt["baseline"]["quality_score"]


def _run_cli(data_dir: Path, argv: list[str]) -> str:
    import io
    import sys
    from contextlib import redirect_stdout
    from unittest.mock import patch

    buf = io.StringIO()
    with patch.object(sys, "argv", ["openmollab", "--data-dir", str(data_dir), *argv]), redirect_stdout(buf):
        cli.main()
    return buf.getvalue()
