"""Milestone M7 regression tests: Epigenetics (CpG / BSP / MSP), Isothermal (LAMP / RPA), and RNA Regulation (RBS/Kozak / IVT mRNA QC / siRNA-shRNA)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from openmollab import cli, mcp_server, references
from openmollab.bio import reverse_complement
from openmollab.storage import Store
from openmollab.worker import run_engine
from test_backend import BASE, ok
from test_backend import client as make_client

pytestmark = pytest.mark.contract


def _deterministic_dna(length: int, seed_offset: int = 0) -> str:
    """High-complexity ~50% GC DNA sequence without >=4 homopolymers."""
    bases = "ACGT"
    state = (0xA5A51234 + seed_offset * 0x27D4EB2D) & 0xFFFFFFFF
    out: list[str] = []
    while len(out) < length:
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        b = bases[(state >> 24) & 3]
        if len(out) >= 3 and out[-1] == b and out[-2] == b and out[-3] == b:
            b = bases[((state >> 24) + 1) & 3]
        out.append(b)
    return "".join(out)


def _run_cli(monkeypatch, capsys, root: Path, argv: list[str]) -> dict[str, Any]:
    monkeypatch.setenv("OPENMOLLAB_DATA_DIR", str(root))
    monkeypatch.setattr(sys, "argv", ["openmollab", *argv])
    rc = cli.main()
    assert rc in (None, 0)
    return json.loads(capsys.readouterr().out)


def _mcp_tool(srv: mcp_server.MCPServer, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 77,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is not True, resp
    return json.loads(resp["result"]["content"][0]["text"])


# Promoter template with non-repetitive CpG-free flanks (plenty of non-CpG C's) + central 240 bp CpG island.
_BSP_LEFT = _deterministic_dna(220, seed_offset=11).replace("CG", "CA")
_CPG_ISLAND = "CGCGTAGCGCTAGCCGATCGATCGCGCTAGCGTACGCGATCGCTAGCGCGATCGTACGCGCTAGCCGATCGCGATACGCTAG" * 3  # 240 bp
_BSP_RIGHT = _deterministic_dna(220, seed_offset=22).replace("CG", "CT")

# Non-repetitive MSP promoter locus with dense CpGs & interspersed non-CpG C's so M and U both have unique binding sites.
_MSP_LOCUS = "".join(("CG" if i % 6 == 0 else ch) for i, ch in enumerate(_deterministic_dna(340, seed_offset=33)))


# ---------------------------------------------------------------------------
# 1. CpG Islands, Bisulfite Conversion, and BSP / MSP Primer Design
# ---------------------------------------------------------------------------


def test_cpg_islands_bisulfite_conversion_and_bsp_msp_primers(tmp_path: Path) -> None:
    promoter = _BSP_LEFT + _CPG_ISLAND + _BSP_RIGHT
    assert "CG" not in _BSP_LEFT and "CG" not in _BSP_RIGHT

    with make_client(tmp_path, worker=False) as c:
        # 1a. CpG island detection (Gardiner-Garden & Frommer 1987)
        cpg = ok(c.post(f"{BASE}/tools/epigenetics/cpg-islands", json={"sequence": promoter}))
        assert cpg["validation"] == "untested"
        assert cpg["island_count"] == 1
        isl = cpg["islands"][0]
        assert isl["length_bp"] >= 200
        assert isl["gc_percent"] >= 50.0
        assert isl["obs_exp_cpg"] >= 0.60
        assert isl["start"] == len(_BSP_LEFT) and isl["end"] == len(_BSP_LEFT) + _CPG_ISLAND.rfind("CG") + 2

        # Negative control: AT-rich sequence has 0 CpG islands
        at_ctrl = "ATATATAAATTTTAAATTAAATATAATTTTAAATATA" * 12
        cpg_empty = ok(c.post(f"{BASE}/tools/epigenetics/cpg-islands", json={"sequence": at_ctrl}))
        assert cpg_empty["island_count"] == 0

        # 1b. Bisulfite conversion simulation (sense & antisense independently)
        sample = "ACGGTTCCGA"
        conv = ok(c.post(f"{BASE}/tools/epigenetics/bisulfite-convert", json={"sequence": sample, "strand": "both"}))
        # Sense: ACGGTTCCGA -> methylated: ACGGTTTCGA (non-CpG C at idx 6 -> T); unmethylated: ATGGTTTTGA
        assert conv["sense"]["methylated_5to3"] == "ACGGTTTCGA"
        assert conv["sense"]["unmethylated_5to3"] == "ATGGTTTTGA"
        assert conv["sense"]["cpg_c_positions"] == [1, 7]
        assert conv["sense"]["non_cpg_c_positions"] == [6]
        # Antisense (5'->3' = TCGGAACCGT): CpG at idx 1 & idx 7, non-CpG C at idx 6 -> meth: TCGGAATCGT, unmeth: TTGGAATTGT
        assert conv["antisense"]["original_5to3"] == reverse_complement(sample)
        assert conv["antisense"]["methylated_5to3"] == "TCGGAATCGT"
        assert conv["antisense"]["unmethylated_5to3"] == "TTGGAATTGT"

        # 1c. BSP primer design (CpG-free primers flanking the CpG island, >=3 non-CpG C->T conversions)
        bsp = ok(
            c.post(
                f"{BASE}/tools/epigenetics/primers",
                json={
                    "sequence": promoter,
                    "mode": "bsp",
                    "product_min": 240,
                    "product_max": 520,
                    "target_tm_c": 56.0,
                    "tm_tolerance_c": 6.0,
                    "min_non_cpg_c_converted": 3,
                },
            )
        )
        assert bsp["validation"] == "untested" and bsp["mode"] == "bsp"
        assert bsp["candidate_count"] >= 1
        best_bsp = bsp["candidates"][0]
        assert best_bsp["forward"]["cpg_count"] == 0
        assert best_bsp["reverse"]["cpg_count"] == 0
        assert best_bsp["forward"]["non_cpg_converted_count"] >= 3
        assert best_bsp["reverse"]["non_cpg_converted_count"] >= 3
        assert best_bsp["amplifies_methylated"] is True and best_bsp["amplifies_unmethylated"] is True
        assert best_bsp["cpg_sites_in_amplicon_count"] >= 10

        # 1d. MSP paired M/U primer design (3'-terminal CpG anchor, matched Tm, zero cross-methylation amplification)
        msp = ok(
            c.post(
                f"{BASE}/tools/epigenetics/primers",
                json={
                    "sequence": _MSP_LOCUS,
                    "mode": "msp",
                    "product_min": 100,
                    "product_max": 240,
                    "target_tm_c": 57.0,
                    "tm_tolerance_c": 7.0,
                    "max_mu_tm_diff_c": 3.5,
                    "min_cpg_in_msp_primer": 2,
                    "min_non_cpg_c_converted": 2,
                },
            )
        )
        assert msp["validation"] == "untested" and msp["mode"] == "msp"
        assert msp["candidate_count"] >= 1
        best_msp = msp["candidates"][0]
        mp = best_msp["methylated_pair"]
        up = best_msp["unmethylated_pair"]
        assert best_msp["mu_tm_diff_c"] <= 3.5
        for side in ("forward", "reverse"):
            assert mp[side]["cpg_count"] >= 2 and mp[side]["closest_cpg_from_3p_nt"] <= 3
            assert up[side]["cpg_count"] >= 2 and up[side]["closest_cpg_from_3p_nt"] <= 3
        assert mp["cross_methylation_amplified"] is False
        assert up["cross_methylation_amplified"] is False


# ---------------------------------------------------------------------------
# 2. Isothermal Amplification: LAMP (6-Region + Loops) & RPA (+ Exo Probe)
# ---------------------------------------------------------------------------


def test_isothermal_lamp_6primers_and_rpa_long_primers_with_exo_probe(tmp_path: Path) -> None:
    target = _deterministic_dna(650, seed_offset=2026)

    with make_client(tmp_path, worker=False) as c:
        # 2a. LAMP design (F3, B3, FIP, BIP + optional LF/LB)
        lamp = ok(
            c.post(
                f"{BASE}/tools/isothermal/lamp",
                json={"sequence": target, "include_loop_primers": True, "max_candidates": 3},
            )
        )
        assert lamp["validation"] == "untested"
        assert lamp["candidate_count"] >= 1
        top_lamp = lamp["candidates"][0]
        pr = top_lamp["primers"]
        assert {"F3", "B3", "FIP", "BIP"}.issubset(pr.keys())
        assert pr["FIP"]["sequence"] == pr["FIP"]["F1c"]["sequence"] + pr["FIP"]["F2"]["sequence"]
        assert pr["BIP"]["sequence"] == pr["BIP"]["B1c"]["sequence"] + pr["BIP"]["B2"]["sequence"]
        # Tm gradient: F1c > F2 and B1c > B2 by >= 2.5 °C
        assert top_lamp["tm_gradient"]["gradient_satisfied"] is True
        assert top_lamp["tm_gradient"]["f1c_minus_f2_c"] >= 2.5
        assert top_lamp["tm_gradient"]["b1c_minus_b2_c"] >= 2.5
        # PrimerExplorer 5-nt terminal stability <= -4.0 kcal/mol
        for reg in (pr["F3"], pr["B3"], pr["FIP"]["F1c"], pr["FIP"]["F2"], pr["BIP"]["B1c"], pr["BIP"]["B2"]):
            assert reg["terminal_5nt_dg_kcal_mol"] <= -4.0
        # Geometry checks
        geom = top_lamp["geometry"]
        assert 120 <= geom["core_amplicon_f2_b2_bp"] <= 200
        assert 38 <= geom["f_loop_span_bp"] <= 68
        assert 38 <= geom["b_loop_span_bp"] <= 68
        # Loop primer interval bounds if found
        if "LF" in pr:
            assert pr["FIP"]["F2"]["end"] <= pr["LF"]["start"] < pr["LF"]["end"] <= pr["FIP"]["F1c"]["start"]
        if "LB" in pr:
            assert pr["BIP"]["B1c"]["end"] <= pr["LB"]["start"] < pr["LB"]["end"] <= pr["BIP"]["B2"]["start"]

        # LAMP with TTTT linker between F1c-F2 and B1c-B2
        lamp_tttt = ok(
            c.post(
                f"{BASE}/tools/isothermal/lamp",
                json={"sequence": target, "fip_bip_linker": "TTTT", "include_loop_primers": False, "max_candidates": 1},
            )
        )
        assert lamp_tttt["candidate_count"] >= 1
        fip_t = lamp_tttt["candidates"][0]["primers"]["FIP"]
        assert fip_t["sequence"] == fip_t["F1c"]["sequence"] + "TTTT" + fip_t["F2"]["sequence"]

        # 2b. RPA design (30–35 nt long primers, 100–500 bp amplicon, internal exo probe)
        rpa = ok(
            c.post(
                f"{BASE}/tools/isothermal/rpa",
                json={"sequence": target, "include_exo_probe": True, "max_candidates": 3},
            )
        )
        assert rpa["validation"] == "untested"
        assert rpa["candidate_count"] >= 1
        top_rpa = rpa["candidates"][0]
        assert 30 <= top_rpa["forward"]["length_bp"] <= 35
        assert 30 <= top_rpa["reverse"]["length_bp"] <= 35
        assert 100 <= top_rpa["amplicon_length_bp"] <= 500
        assert "GGG" not in top_rpa["forward"]["sequence"][:5]
        assert "GGG" not in top_rpa["reverse"]["sequence"][:5]
        probe = top_rpa["exo_probe"]
        assert probe is not None
        assert 46 <= probe["length_bp"] <= 52
        assert top_rpa["forward"]["end"] <= probe["start"] < probe["end"] <= top_rpa["reverse"]["start"]
        assert "[dT-FAM]" in probe["annotated_sequence"] and "[THF]" in probe["annotated_sequence"] and "[dT-BHQ1]" in probe["annotated_sequence"]

        # Short sequence guard
        assert c.post(f"{BASE}/tools/isothermal/lamp", json={"sequence": "ACGT" * 20}).status_code == 422
        assert c.post(f"{BASE}/tools/isothermal/rpa", json={"sequence": "ACGT" * 15}).status_code == 422


# ---------------------------------------------------------------------------
# 3. RNA Regulation: RBS & Kozak, IVT mRNA QC, and siRNA / shRNA
# ---------------------------------------------------------------------------


def test_rna_translation_initiation_rbs_and_kozak(tmp_path: Path) -> None:
    cds_tail = "GCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTATAA"
    strong_rbs_seq = "TCTAGAAATAATTTTGTTTAACTTTAAGAAGGAGATATACCATG" + cds_tail
    weak_rbs_seq = "TCTAGAAATAATTTTGTTTAACTTTCCCCTCCCCCTATACCATG" + cds_tail
    # Hairpin-sequestered RBS: inverted repeat directly locks AAGGAG + ATG into a tight duplex stem!
    hairpin_rbs_seq = "TCTAGAAACATGGTCCTTTCCTTAAGAAGGAGATATACCATG" + "GACCATGTTTCCCTTAGAAAGGACCATG" + cds_tail

    strong_kozak_seq = "TTCCCTTTCCCGCCACCATGG" + cds_tail
    adequate_kozak_seq = "TTCCCTTTCCCGCCACCATGA" + cds_tail
    weak_kozak_uatg_seq = "TTCCATGTTCCCTTTATTATTT" + "ATG" + "T" + cds_tail  # uATG at 4, target ATG at 22

    with make_client(tmp_path, worker=False) as c:
        r_strong = ok(c.post(f"{BASE}/tools/rna/translation-initiation", json={"sequence": strong_rbs_seq, "mode": "rbs"}))
        r_weak = ok(c.post(f"{BASE}/tools/rna/translation-initiation", json={"sequence": weak_rbs_seq, "mode": "rbs"}))
        r_hp = ok(c.post(f"{BASE}/tools/rna/translation-initiation", json={"sequence": hairpin_rbs_seq, "mode": "rbs"}))

        sr = r_strong["primary_site"]["rbs"]
        wr = r_weak["primary_site"]["rbs"]
        hr = r_hp["primary_site"]["rbs"]
        assert sr["translation_initiation_rate_au"] > wr["translation_initiation_rate_au"] * 5.0
        assert sr["dg_total_kcal_mol"] < wr["dg_total_kcal_mol"]
        assert sr["shine_dalgarno_motif"] and 4 <= sr["aligned_spacing_nt"] <= 9
        assert hr["dg_tir_folding_kcal_mol"] <= -6.0
        assert hr["dg_unfolding_penalty_kcal_mol"] > 0.0

        k_strong = ok(c.post(f"{BASE}/tools/rna/translation-initiation", json={"sequence": strong_kozak_seq, "mode": "kozak"}))
        k_adeq = ok(c.post(f"{BASE}/tools/rna/translation-initiation", json={"sequence": adequate_kozak_seq, "mode": "kozak"}))
        k_weak = ok(
            c.post(
                f"{BASE}/tools/rna/translation-initiation",
                json={"sequence": weak_kozak_uatg_seq, "mode": "kozak", "start_codon_index": 22},
            )
        )

        ks = k_strong["primary_site"]["kozak"]
        ka = k_adeq["primary_site"]["kozak"]
        kw = k_weak["primary_site"]["kozak"]
        assert ks["kozak_strength"] == "strong" and ks["kozak_score_0_100"] == 100.0
        assert ka["kozak_strength"] == "adequate" and ka["kozak_score_0_100"] < ks["kozak_score_0_100"]
        assert kw["kozak_strength"] == "weak" and kw["kozak_score_0_100"] < ka["kozak_score_0_100"]
        assert kw["upstream_uatg_count"] == 1
        assert "UPSTREAM_UATG_PRESENT_COUNT_1" in kw["warnings"]


def test_ivt_mrna_template_qc(tmp_path: Path) -> None:
    # Template 1: CleanCap AG + strong Kozak + low-U CDS + segmented A30-linker-A70 + flush BspQI/SapI (0 extra 3' nt)
    t7_ag = "TAATACGACTCACTATAAG"
    utr5 = "GGAAATAAGAGAGAAAAGAAGAGTAAGAAGAAATATAAGAGCCACC"
    cds = (
        "ATGGCCAGCAAGGGCGAAGAACTGTTCACCGGCGTGGTGCCCATCCTGGTGGAGCTGGACGGCGACGTGAACGGCCACAAG"
        "TTCAGCGTGAGCGGCGAGGGCGAGGGCGACGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTG"
        "CCCGTGCCCTGGCCCACCCTGGTGACCACCTTCAGCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGTAA"
    )
    utr3 = "GCTCGCTTTCTTGCTGTCCAATTTCTATTAAAGGTTCCTTTGTTCCCTAAGTCCAACTACTAAACTGGGGGATATTATGTC"
    poly_a_seg = "A" * 30 + "GCATATGACT" + "A" * 70
    bspqi_flush = "CGAAGAGCGGATCC"  # 1-nt spacer ('C') + rev BspQI ('GAAGAGC') -> 0 extra 3' bases!
    optimal_tpl = t7_ag + utr5 + cds + utr3 + poly_a_seg + bspqi_flush

    # Template 2: Defective IVT template (T7 +1 C, internal ATCTGTT pause, high-U CDS, uninterrupted A90, non-flush EcoRI)
    t7_bad = "TAATACGACTCACTATACTA"
    high_u_cds = "ATTTTTATT" + "ATG" + ("TTTTTATTTCTTATT" * 10) + "ATCTGTT" + "TAA"
    poly_a_raw = "A" * 90
    ecori_tail = "GGAATTC"
    defective_tpl = t7_bad + high_u_cds + poly_a_raw + ecori_tail

    with make_client(tmp_path, worker=False) as c:
        good = ok(c.post(f"{BASE}/tools/rna/ivt-mrna-qc", json={"sequence": optimal_tpl, "capping_strategy": "cleancap_ag"}))
        assert good["validation"] == "untested"
        assert good["readiness_score_0_100"] >= 90.0
        assert good["t7_promoter"]["initiation_class"] == "cleancap_ag_optimal"
        assert good["poly_a"]["is_segmented"] is True and good["poly_a"]["total_a_bp"] == 100
        assert good["poly_a"]["linker_sequence"] == "GCATATGACT"
        assert good["linearization_sites"][0]["enzyme"] == "BspQI / SapI"
        assert good["linearization_sites"][0]["flush_zero_tail"] is True
        assert good["linearization_sites"][0]["extra_3p_non_a_bases"] == 0
        assert good["linearization_sites"][0]["usable"] is True
        assert good["uridine_stats"]["uridine_percent"] < 25.0

        bad = ok(c.post(f"{BASE}/tools/rna/ivt-mrna-qc", json={"sequence": defective_tpl}))
        assert bad["readiness_score_0_100"] < 65.0
        warns = set(bad["warnings"])
        assert {
            "T7_SUBOPTIMAL_INITIATION_BASES_AT_PLUS_1_PLUS_2",
            "LONG_UNINTERRUPTED_POLY_A_PLASMID_RECOMBINATION_RISK",
            "INTERNAL_T7_CLASS_II_PAUSE_SITE_ATCTGTT",
            "LINEARIZATION_SITE_LEAVES_EXTRA_3P_NON_A_BASES",
            "ELEVATED_URIDINE_CONTENT_CONSIDER_U_DEPLETION_OR_M1PSI",
        }.issubset(warns)


def test_sirna_shrna_design_rules_pol3_filter_and_plko1_cloning(tmp_path: Path) -> None:
    # Construct mRNA/cDNA target containing explicit TTTT Pol III terminator blocks + high-scoring Reynolds/Ui-Tei windows.
    gene_seq = (
        "GCGACTTCAGTAAGTAATT"  # Textbook Ui-Tei Class I + Reynolds high-scorer (5' G, pos3 A, pos10 T, pos19 T, AU-rich 3'!)
        + "CCGGTTTTAACCGG"       # Pol III TTTT terminator zone (must be filtered!)
        + _deterministic_dna(350, seed_offset=707)
    )

    with make_client(tmp_path, worker=False) as c:
        res = ok(
            c.post(
                f"{BASE}/tools/rna/sirna-shrna",
                json={
                    "sequence": gene_seq,
                    "target_length": 19,
                    "filter_pol3_terminator": True,
                    "vector_preset": "plko1_agei_ecori",
                    "max_candidates": 10,
                },
            )
        )
        assert res["validation"] == "untested"
        assert res["filtered_pol3_terminator_count"] >= 1
        assert res["candidate_count"] >= 3
        for cand in res["candidates"]:
            assert "TTTT" not in cand["sense_dna"] and "AAAA" not in cand["sense_dna"]
            assert 30.0 <= cand["gc_percent"] <= 52.0
            shrna = cand["shrna_cloning"]
            assert shrna["top_oligo_5to3"].startswith("CCGG")
            assert shrna["top_oligo_5to3"].endswith("TTTTTG")
            assert shrna["bottom_oligo_5to3"].startswith("AATT")
            assert shrna["annealed_core_verified"] is True
            assert reverse_complement(shrna["bottom_oligo_5to3"][4:]) == shrna["top_oligo_5to3"][4:]

        top = res["candidates"][0]
        assert top["reynolds_score"] >= 5
        assert top["thermo_asymmetry_ddg_kcal_mol"] > 0.0 and top["guide_strand_favored"] is True

        # Verify 21-nt + pSUPER preset
        res_21 = ok(
            c.post(
                f"{BASE}/tools/rna/sirna-shrna",
                json={"sequence": gene_seq, "target_length": 21, "vector_preset": "psuper_bglii_hindiii", "max_candidates": 3},
            )
        )
        assert res_21["candidate_count"] >= 1
        sh21 = res_21["candidates"][0]["shrna_cloning"]
        assert sh21["top_oligo_5to3"].startswith("GATCCCC")
        assert sh21["bottom_oligo_5to3"].startswith("AGCT")
        assert sh21["annealed_core_verified"] is True


@pytest.mark.real_engine
def test_sirna_local_blast_off_target_screening(tmp_path: Path) -> None:
    if not references.capability()["available"]:
        pytest.skip("Local BLAST+ unavailable")
    # Build two synthetic transcripts: TargetGene and OffTargetGene that share an identical 19-nt window
    # except 1 mismatch outside the antisense seed (nt 2..8 -> sense positions 11..18), producing a seed off-target!
    shared_site = "GCGACTTCAGTAAGTAATT"
    off_target_site = "GCTACTTCAGTAAGTAATT"  # 1 mismatch at pos 2 (outside seed 11..18 -> 0 seed mismatches!)
    target_gene = _deterministic_dna(80, seed_offset=1) + shared_site + _deterministic_dna(180, seed_offset=2)
    offtarget_gene = _deterministic_dna(120, seed_offset=3) + off_target_site + _deterministic_dna(120, seed_offset=4)
    panel_fasta = f">TargetGene\n{target_gene}\n>OffTargetGene\n{offtarget_gene}\n"

    with make_client(tmp_path, worker=False) as c:
        store = Store(tmp_path)
        indexed = references.index_reference_sync(
            store,
            {"dataset_id": "sirna_ot_panel", "name": "siRNA OffTarget Test", "format": "fasta", "text": panel_fasta},
            run_engine,
        )
        rel_id = indexed["release_id"]

        res = ok(
            c.post(
                f"{BASE}/tools/rna/sirna-shrna",
                json={
                    "sequence": target_gene,
                    "target_length": 19,
                    "target_start": 80,
                    "target_end": 99,
                    "reference_release_id": rel_id,
                    "off_target_top_k": 5,
                    "max_candidates": 5,
                },
            )
        )
        assert res["off_target_summary"]["screened"] is True
        assert "blastn" in res["off_target_summary"]["engine"]
        flagged = [x for x in res["candidates"] if x["sense_dna"] == shared_site]
        assert flagged, "Expected shared_site candidate to be evaluated"
        ot = flagged[0]["off_target"]
        assert ot["exact_hit_count"] == 1
        assert ot["seed_match_off_target_count"] >= 1
        assert ot["specificity_ok"] is False
        assert any(h["subject"] == "OffTargetGene" and h["risk"] == "high_risk_seed_off_target" for h in ot["hits"])


# ---------------------------------------------------------------------------
# 4. Full CLI & MCP Parity for Milestone M7
# ---------------------------------------------------------------------------


def test_m7_cli_and_mcp_parity(tmp_path: Path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "m7_cli_mcp"
    promoter = _BSP_LEFT + _CPG_ISLAND + _BSP_RIGHT
    iso_target = _deterministic_dna(650, seed_offset=2026)
    ivt_tpl = (
        "TAATACGACTCACTATAAGGGAAATAAGAGAGCCACCATGGCCAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCAT"
        "CCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCCGGCGAGGGCGAGGGCGATGCCACCTACGGTAA"
        + "A" * 30 + "GCATATGACT" + "A" * 70 + "CGAAGAGC"
    )
    si_target = "GCGACTTCAGTAAGTAATT" + _deterministic_dna(220, seed_offset=707)

    # CLI: all 7 M7 commands
    cpg_cli = _run_cli(monkeypatch, capsys, data_dir, ["cpg-islands", "--sequence", promoter, "--convert"])
    assert cpg_cli["island_count"] == 1 and "bisulfite_conversion" in cpg_cli

    bs_out = tmp_path / "bs_out"
    bs_cli = _run_cli(
        monkeypatch, capsys, data_dir,
        ["bisulfite-primers", "--sequence", promoter, "--mode", "bsp", "--product-min", "240", "--product-max", "520", "--out-dir", str(bs_out)],
    )
    assert bs_cli["candidate_count"] >= 1 and (bs_out / "REPORT.md").is_file()

    lamp_out = tmp_path / "lamp_out"
    lamp_cli = _run_cli(monkeypatch, capsys, data_dir, ["lamp-primers", "--sequence", iso_target, "--out-dir", str(lamp_out)])
    assert lamp_cli["candidate_count"] >= 1 and (lamp_out / "REPORT.md").is_file()

    rpa_out = tmp_path / "rpa_out"
    rpa_cli = _run_cli(monkeypatch, capsys, data_dir, ["rpa-primers", "--sequence", iso_target, "--out-dir", str(rpa_out)])
    assert rpa_cli["candidate_count"] >= 1 and (rpa_out / "REPORT.md").is_file()

    ri_cli = _run_cli(
        monkeypatch, capsys, data_dir,
        ["rna-initiation", "--sequence", "TTAAGAAGGAGATATACCATGGCTAGCAAAGGAGAAGAATAA", "--mode", "both"],
    )
    assert "rbs" in ri_cli["primary_site"] and "kozak" in ri_cli["primary_site"]

    ivt_out = tmp_path / "ivt_out"
    ivt_cli = _run_cli(monkeypatch, capsys, data_dir, ["ivt-mrna-qc", "--sequence", ivt_tpl, "--out-dir", str(ivt_out)])
    assert ivt_cli["readiness_score_0_100"] >= 80.0 and (ivt_out / "REPORT.md").is_file()

    si_out = tmp_path / "si_out"
    si_cli = _run_cli(monkeypatch, capsys, data_dir, ["sirna-design", "--sequence", si_target, "--out-dir", str(si_out)])
    assert si_cli["candidate_count"] >= 1 and (si_out / "REPORT.md").is_file()

    # MCP: all 8 M7 tools registered and functional
    srv = mcp_server.MCPServer(data_dir)
    tool_names = {t["name"] for t in srv.list_tools()}
    assert {
        "detect_cpg_islands",
        "bisulfite_convert",
        "design_bisulfite_primers",
        "design_lamp_primers",
        "design_rpa_primers",
        "evaluate_translation_initiation",
        "qc_ivt_mrna_template",
        "design_sirna_shrna",
    }.issubset(tool_names)

    assert _mcp_tool(srv, "detect_cpg_islands", {"sequence": promoter})["island_count"] == 1
    assert _mcp_tool(srv, "bisulfite_convert", {"sequence": "ACGTTCCGA"})["sense"]["methylated_5to3"] == "ACGTTTCGA"
    assert _mcp_tool(
        srv, "design_bisulfite_primers",
        {"sequence": promoter, "mode": "bsp", "product_min": 240, "product_max": 520},
    )["candidate_count"] >= 1
    assert _mcp_tool(srv, "design_lamp_primers", {"sequence": iso_target, "max_candidates": 2})["candidate_count"] >= 1
    assert _mcp_tool(srv, "design_rpa_primers", {"sequence": iso_target, "max_candidates": 2})["candidate_count"] >= 1
    assert _mcp_tool(srv, "evaluate_translation_initiation", {"sequence": "TTCCCGCCACCATGGCTAGCTAA", "mode": "kozak"})["primary_site"]["kozak"]["kozak_strength"] == "strong"
    assert _mcp_tool(srv, "qc_ivt_mrna_template", {"sequence": ivt_tpl})["poly_a"]["is_segmented"] is True
    assert _mcp_tool(srv, "design_sirna_shrna", {"sequence": si_target, "max_candidates": 3})["candidate_count"] >= 1
