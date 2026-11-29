"""Comprehensive tests for OpenMolLab 0.8.0 Phase 2 & Phase 3 backend engines, APIs, CLI, and MCP tools."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import pytest
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord

from openmollab import engines, references, sanger
from openmollab.mcp_server import MCPServer
from test_backend import BASE, add, client, ok, project, wait
from test_free_design import BACKBONE_PART, GFP_CDS, PROMOTER_PART
from test_lab_excel import MAPPING as XLSX_MAPPING
from test_lab_excel import fixture as xlsx_fixture
from test_sanger import abi_bytes

ROOT = Path(__file__).resolve().parents[3]


def _call_mcp(server: MCPServer, name: str, arguments: dict) -> dict:
    resp = server.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert resp is not None and "result" in resp, resp
    assert resp["result"]["isError"] is False, resp["result"]["content"][0]["text"]
    return resp["result"]["structuredContent"]


@pytest.mark.contract
def test_multi_objective_codon_opt_and_synthesis_check(tmp_path):
    with client(tmp_path, False) as c:
        # 1. Construct a protein whose naive codon choice produces strong 5' hairpin & extreme GC windows
        prot = "M" + "G" * 8 + "P" * 6 + "A" * 6 + "MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKRHDFFKSAMPEGYVQER"
        opt = ok(c.post(BASE + "/tools/codon-optimize", json={
            "protein_sequence": prot,
            "host": "ecoli",
            "avoid_enzymes": ["BsaI", "EcoRI"],
            "target_gc_min": 45.0,
            "target_gc_max": 55.0,
            "optimize_five_prime_hairpin": True,
            "include_stop": True,
        }))
        assert opt["method"] == "multi_objective_codon_optimization_v2"
        assert opt["translation_verified"] is True
        assert str(Seq(opt["dna_sequence"]).translate()) == prot + "*"
        assert opt["remaining_conflicts"] == []
        assert "five_prime_hairpin" in opt
        assert opt["five_prime_hairpin"]["after_dg_kcal_mol"] >= opt["five_prime_hairpin"]["before_dg_kcal_mol"] - 0.01
        assert opt["synthesis_summary"]["synthesizability"] in {"standard", "complex", "high_risk"}
        assert opt["validation"] == "untested"

        # 2. Synthesis complexity check: codon-optimized GFP -> standard (0 score) vs pathological sequence -> high_risk
        opt_gfp = ok(c.post(BASE + "/tools/codon-optimize", json={"dna_cds": GFP_CDS, "host": "ecoli"}))
        clean_check = ok(c.post(BASE + "/tools/synthesis-check", json={"sequence": opt_gfp["dna_sequence"]}))
        assert clean_check["synthesizability"] == "standard"
        assert clean_check["complexity_score"] < 15
        wt_check = ok(c.post(BASE + "/tools/synthesis-check", json={"sequence": GFP_CDS}))
        assert wt_check["synthesizability"] in {"standard", "complex"}

        repeat_unit = "ACGTAGCTGACTGATCGATGCA"
        inv_unit = str(Seq("CGTACGTAGCTGATCG").reverse_complement())
        hard_seq = (
            "GGGGGGGGGG" + "GCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGCGC"
            + repeat_unit + "TTAA" + repeat_unit
            + "CGTACGTAGCTGATCG" + "AAAA" + inv_unit
            + "TTTTTTTTTT"
        )
        hard_check = ok(c.post(BASE + "/tools/synthesis-check", json={"sequence": hard_seq}))
        assert hard_check["synthesizability"] == "high_risk"
        cats = hard_check["summary_counts"]["by_category"]
        assert cats.get("homopolymer", 0) >= 2
        assert cats.get("extreme_gc_window", 0) >= 1
        assert cats.get("direct_repeat", 0) >= 1
        assert cats.get("inverted_repeat", 0) >= 1
        assert all("suggestion" in issue and "start" in issue for issue in hard_check["issues"])


@pytest.mark.contract
def test_gibson_adaptive_tm_and_golden_gate_domestication_fidelity(tmp_path):
    with client(tmp_path, False) as c:
        # 1. Gibson adaptive Tm: AT-rich junction vs GC-rich junction
        at_part = "AATTAATAATATTAATTAAATTATATTAA" + GFP_CDS[:120] + "AATATTAATTAAATTATATTAAAATAATTA"
        gc_part = "GCGCGGCCGCGCGGCGGCCGCGCGC" + BACKBONE_PART[:120] + "GCGGCCGCGCGCGGCCGCGCGCGGC"
        gib = ok(c.post(BASE + "/tools/cloning/gibson", json={
            "parts": [
                {"name": "AT_Rich", "sequence": at_part},
                {"name": "GC_Rich", "sequence": gc_part},
            ],
            "circular": True,
            "adaptive_overlap": True,
            "target_overlap_tm_c": 54.0,
        }))
        assert gib["adaptive_overlap"] is True
        j_at_to_gc, j_gc_to_at = gib["junctions"][0], gib["junctions"][1]
        assert 16 <= j_at_to_gc["overlap_length_bp"] <= 40
        assert 16 <= j_gc_to_at["overlap_length_bp"] <= 40

        # Pure AT-AT junction vs pure GC-GC junction to verify adaptive length contrast decisively
        at_p1 = GFP_CDS[:80] + "ATATTAATATTAATAAATTTAATT"
        at_p2 = "TTAATTAATATTAATTAAATATTA" + GFP_CDS[80:160]
        gc_p1 = GFP_CDS[:80] + "GCGCGGCCGCGCGCGGCCGCGCGC"
        gc_p2 = "GCGCGGCGGCCGCGCGCGGCCGCG" + GFP_CDS[80:160]
        gib_at = ok(c.post(BASE + "/tools/cloning/gibson", json={
            "parts": [{"name": "A1", "sequence": at_p1}, {"name": "A2", "sequence": at_p2}],
            "circular": False, "adaptive_overlap": True, "target_overlap_tm_c": 54.0,
        }))
        gib_gc = ok(c.post(BASE + "/tools/cloning/gibson", json={
            "parts": [{"name": "G1", "sequence": gc_p1}, {"name": "G2", "sequence": gc_p2}],
            "circular": False, "adaptive_overlap": True, "target_overlap_tm_c": 54.0,
        }))
        assert gib_at["junctions"][0]["overlap_length_bp"] >= 30
        assert gib_gc["junctions"][0]["overlap_length_bp"] <= 20

        # 2. Golden Gate auto synonymous domestication + ligation fidelity scoring
        # GFP_CDS naturally contains an internal reverse BsaI site (GAGACC) at position 646 inside the CDS!
        gg = ok(c.post(BASE + "/tools/cloning/golden-gate", json={
            "enzyme": "BsaI",
            "mode": "scarred",
            "parts": [
                {"name": "Backbone", "sequence": BACKBONE_PART},
                {"name": "GFP", "sequence": GFP_CDS, "cds_start": 0, "cds_end": len(GFP_CDS)},
            ],
        }))
        assert gg["ligation_fidelity"]["fidelity_tier"] == "high"
        assert gg["ligation_fidelity"]["estimated_assembly_fidelity"] >= 0.95
        assert len(gg["domestication_plans"]) >= 1
        plan = gg["domestication_plans"][0]
        assert plan["part_name"] == "GFP"
        assert plan["protein_preserved"] is True
        edit = plan["dna_edit"]
        mutated_gfp = GFP_CDS[:edit["start"]] + edit["replacement_bases"] + GFP_CDS[edit["end"]:]
        assert "GGTCTC" not in mutated_gfp and "GAGACC" not in mutated_gfp
        assert str(Seq(mutated_gfp).translate()) == str(Seq(GFP_CDS).translate())
        assert plan["domestication_primers"] is not None
        assert len(plan["one_pot_split_overhang"]) == 4

        # Low-fidelity conflicting overhangs (palindrome + 1-bp G:T wobble pair)
        gg_bad = ok(c.post(BASE + "/tools/cloning/golden-gate", json={
            "enzyme": "BsaI",
            "mode": "scarred",
            "overhangs": ["ACGT", "GGAG", "GGAA"],
            "parts": [
                {"name": "P1", "sequence": BACKBONE_PART},
                {"name": "P2", "sequence": PROMOTER_PART},
                {"name": "P3", "sequence": GFP_CDS[:200]},
            ],
        }))
        assert gg_bad["ligation_fidelity"]["fidelity_tier"] == "low"
        assert gg_bad["ligation_fidelity"]["conflict_count"] >= 2
        assert any(c_item["kind"] == "palindrome_self_ligation" for c_item in gg_bad["ligation_fidelity"]["overhang_conflicts"])
        assert any(c_item["kind"] == "single_mismatch_gt_wobble" for c_item in gg_bad["ligation_fidelity"]["overhang_conflicts"])


@pytest.mark.real_engine
def test_offtarget_3p_thermo_risk_and_amplicon_tm_and_crispr(tmp_path):
    assert references.capability()["available"]
    # 1. Unit verification of 3'-end extension risk scoring (exact, 5' mm, 3' non-wobble mm, 3' G:T wobble)
    primer = "ATGGCTAGCAAAGGAGAAGA"
    exact = engines.score_primer_binding_risk(primer, primer)
    assert exact["extension_risk"] == "high"
    assert exact["three_prime_5nt_mismatches"] == 0
    assert exact["three_prime_end_dg_kcal_mol"] < -10.0

    # Non-wobble mismatch at 3' terminal base (primer A vs sense C -> antisense G -> A:G mismatch)
    mm_3p = engines.score_primer_binding_risk(primer, primer[:-1] + "C")
    assert mm_3p["extension_risk"] == "low"
    assert 1 in mm_3p["three_prime_mismatch_positions"]
    assert "." in mm_3p["match_line"]

    # G:T wobble at 3' terminal base (primer G vs sense A -> antisense T -> G:T wobble)
    primer_g = primer[:-1] + "G"
    wobble_3p = engines.score_primer_binding_risk(primer_g, primer[:-1] + "A")
    assert 1 in wobble_3p["wobble_positions_from_3p"]
    assert ":" in wobble_3p["match_line"]
    assert wobble_3p["extension_risk"] in {"medium", "low"}

    with client(tmp_path) as c:
        pid = project(c)
        # 2. Design primers -> verify amplicon_tm_c & amplicon_hairpin attached
        des = ok(c.post(BASE + "/tools/design", json={
            "sequence": GFP_CDS, "parameters": {"profile": "short-qpcr-v1", "candidate_count": 2},
        }))
        top = des["candidates"][0]
        assert 65.0 <= top["amplicon_tm_c"] <= 95.0
        assert top["amplicon_hairpin"]["checked"] is True

        # 3. PCR simulation -> amplicon_tm_c & hit extension_risk
        fwd = top["forward"]["sequence"]
        rev = top["reverse"]["sequence"]
        pcr = ok(c.post(BASE + "/tools/pcr", json={
            "sequence": GFP_CDS, "forward": fwd, "reverse": rev,
        }))
        assert pcr["products"][0]["amplicon_tm_c"] == top["amplicon_tm_c"]
        assert pcr["hits"][0]["extension_risk"] == "high"

        # 4. BLAST+ off-target specificity with risk scoring & amplicon Tm
        idx_job = wait(c, ok(c.post(BASE + "/references/custom", json={
            "dataset_id": "gfp-ot-db", "name": "GFP OT DB", "format": "fasta",
            "text": f">GFP_WT\n{GFP_CDS}\n>GFP_DUP\n{GFP_CDS[:50]}A{GFP_CDS[51:]}\n",
        }), 202))
        rel_id = idx_job["reference_release_id"]
        spec_job = wait(c, ok(c.post(BASE + "/primers/specificity", json={
            "project_id": pid, "reference_release_id": rel_id,
            "forward": fwd, "reverse": rev, "max_mismatches": 1,
        }), 202))
        hits = ok(c.get(f"{BASE}/runs/{spec_job['run_id']}/hits"))["items"]
        prods = ok(c.get(f"{BASE}/runs/{spec_job['run_id']}/products"))["items"]
        assert all("extension_risk" in h and "alignment_string" in h for h in hits)
        assert any(p.get("amplicon_tm_c") is not None and p["extension_risk"] == "high" for p in prods)

        # 5. CRISPR gRNA design: SpCas9, SaCas9, Cas12a + BLAST+ off-target screening
        sp = ok(c.post(BASE + "/tools/crispr", json={
            "sequence": GFP_CDS, "topology": "circular", "nuclease": "SpCas9",
            "vector_preset": "px330_bbsi", "reference_release_id": rel_id, "off_target_top_k": 5,
        }))
        assert sp["returned_guides"] >= 5
        g1 = sp["candidates"][0]
        assert len(g1["spacer"]) == 20 and g1["pam"].endswith("GG")
        assert "TTTT" not in g1["spacer"]
        assert g1["cloning_oligos"]["top_oligo_5to3"].startswith("CACC")
        assert g1["cloning_oligos"]["bottom_oligo_5to3"].startswith("AAAC")
        assert "off_target_screen" in g1 and g1["off_target_screen"]["exact_matches"] >= 1

        sa = ok(c.post(BASE + "/tools/crispr", json={"sequence": GFP_CDS, "nuclease": "SaCas9"}))
        assert sa["returned_guides"] >= 1
        assert len(sa["candidates"][0]["spacer"]) == 21 and re.fullmatch(r"[ACGT]{2}G[AG]{2}T", sa["candidates"][0]["pam"])

        cas12 = ok(c.post(BASE + "/tools/crispr", json={
            "sequence": GFP_CDS, "nuclease": "Cas12a", "vector_preset": "cas12a_bbsi",
        }))
        assert cas12["returned_guides"] >= 1
        assert re.fullmatch(r"TTT[ACG]", cas12["candidates"][0]["pam"])


@pytest.mark.real_engine
def test_wetlab_calculators_and_msa_conserved_primers(tmp_path):
    with client(tmp_path, False) as c:
        # 1. PCR master mix (Q5 vs Taq annealing rules & N+1 pipetting)
        f_oligo = GFP_CDS[50:70]
        r_oligo = str(Seq(GFP_CDS[220:240]).reverse_complement())
        q5 = ok(c.post(BASE + "/tools/wetlab/pcr-mix", json={
            "polymerase": "Q5", "forward_primer": f_oligo, "reverse_primer": r_oligo,
            "amplicon_length_bp": 1500, "reaction_volume_ul": 25.0, "reaction_count": 4, "extra_reactions": 1.0,
        }))
        taq = ok(c.post(BASE + "/tools/wetlab/pcr-mix", json={
            "polymerase": "Taq", "forward_primer": f_oligo, "reverse_primer": r_oligo,
            "amplicon_length_bp": 1500, "reaction_volume_ul": 25.0, "reaction_count": 4, "extra_reactions": 1.0,
        }))
        assert q5["recommended_anneal_tm_c"] > taq["recommended_anneal_tm_c"]
        assert q5["extension_time_s"] == 45 and taq["extension_time_s"] == 90
        assert q5["master_mix_multiplier"] == 5.0
        assert q5["aliquot_master_mix_per_tube_ul"] == 24.0

        # 2. Gibson & Golden Gate molar ratio calculator (verify exact 650 Da/bp math)
        asm = ok(c.post(BASE + "/tools/wetlab/assembly-mix", json={
            "method": "gibson",
            "vector_name": "pUC19", "vector_length_bp": 3000, "vector_conc_ng_ul": 50.0, "vector_mass_ng": 50.0,
            "inserts": [{"name": "GFP", "length_bp": 750, "conc_ng_ul": 100.0, "molar_ratio": 2.0}],
            "total_volume_ul": 20.0,
        }))
        # 50 ng of 3000 bp = 50*1000/(3000*650) = 0.02564 pmol; 2:1 insert (750 bp) = 0.05128 pmol = 25.0 ng = 0.25 µL (<0.5 -> warn!)
        assert asm["dna_components"][0]["amount_pmol"] == pytest.approx(0.0256, abs=0.0002)
        assert asm["dna_components"][1]["required_ng"] == pytest.approx(25.0, abs=0.1)
        assert asm["dna_components"][1]["volume_ul"] == pytest.approx(0.25, abs=0.02)
        assert "LOW_PIPETTE_VOLUME_GFP" in asm["warnings"]
        assert asm["volume_feasible"] is True

        # 3. Oligo resuspension calculator (25 nmol -> 250.0 µL for 100 µM stock) + formula-safe IDT TSV
        oligo = ok(c.post(BASE + "/tools/wetlab/oligos", json={
            "oligos": [{"name": "=GFP_F", "sequence": f_oligo, "yield_nmol": 25.0}],
            "target_stock_um": 100.0, "working_stock_um": 10.0, "working_volume_ul": 100.0,
            "vendor_format": "idt",
        }))
        assert oligo["oligos"][0]["resuspension_buffer_ul"] == 250.0
        assert oligo["oligos"][0]["working_dilution"]["stock_ul"] == 10.0
        assert oligo["oligos"][0]["working_dilution"]["water_ul"] == 90.0
        assert "'=GFP_F\t" in oligo["order_sheet"]

        # 4. MSA & Conserved-Region Universal Primer Design across 3 variants with SNPs & an internal indel
        seq_a = GFP_CDS[:350]
        seq_b = GFP_CDS[:170] + ("A" if GFP_CDS[170] != "A" else "G") + GFP_CDS[171:350]
        seq_c = GFP_CDS[:175] + "CTG" + GFP_CDS[175:350]
        msa_res = ok(c.post(BASE + "/tools/msa", json={
            "sequences": [
                {"name": "Strain_A", "sequence": seq_a},
                {"name": "Strain_B", "sequence": seq_b},
                {"name": "Strain_C", "sequence": seq_c},
            ],
            "min_block_bp": 25,
        }))
        assert msa_res["sequence_count"] == 3
        assert len(msa_res["conserved_blocks"]) >= 2
        assert msa_res["variant_site_count"] >= 4

        msa_primers = ok(c.post(BASE + "/tools/msa/primers", json={
            "sequences": [
                {"name": "Strain_A", "sequence": seq_a},
                {"name": "Strain_B", "sequence": seq_b},
                {"name": "Strain_C", "sequence": seq_c},
            ],
            "parameters": {"profile": "short-qpcr-v1", "candidate_count": 2},
        }))
        cands = msa_primers["design"]["candidates"]
        assert len(cands) >= 1
        assert cands[0]["msa_coverage"]["matched_sequences"] == 3
        assert cands[0]["msa_coverage"]["coverage_fraction"] == 1.0


@pytest.mark.contract
def test_sanger_multi_read_assembly_and_excel_rdml_preview(tmp_path):
    # 1. Unit check for Mott Phred quality trimming
    raw_seq = "NNNNN" + GFP_CDS[:80] + "NNNNNN"
    raw_q = [2, 3, 2, 4, 3] + [35] * 80 + [3, 2, 4, 2, 3, 2]
    trimmed, tq, ts, te = sanger.mott_trim(raw_seq, raw_q, error_cutoff=0.05)
    assert trimmed == GFP_CDS[:80] and (ts, te) == (5, 85) and len(tq) == 80

    with client(tmp_path, False) as c:
        pid = project(c)
        # Import CDS-annotated GFP GenBank reference
        gb = SeqRecord(Seq(GFP_CDS), id="GFP_REF.1", name="GFP_REF", description="Annotated GFP",
                       annotations={"molecule_type": "DNA", "topology": "linear"})
        gb.features = [SeqFeature(SimpleLocation(0, len(GFP_CDS), strand=1), type="CDS", qualifiers={"label": ["sfGFP"]})]
        rec = ok(add(c, pid, format="genbank", text=gb.format("genbank")), 201)["records"][0]

        # Build 3 synthetic reads covering [0..400] with:
        # - Bidirectional overlap on [100..260]
        # - Missense mutation at pos 42..45: ATT (I15) -> GTT (V15) at pos 42 (A->G)
        # - Silent mutation at pos 152 (codon 51): check codon at 150..153
        # - Uncovered 0x region beyond 400
        mut_ref = list(GFP_CDS)
        assert "".join(mut_ref[42:45]) == "ATT"
        mut_ref[42] = "G"  # ATT -> GTT (I15V missense)
        # Introduce a known silent change at pos 152 if synonymous exists
        orig_c51 = GFP_CDS[150:153]
        orig_aa51 = str(Seq(orig_c51).translate())
        silent_pos = None
        for alt_b in "ACGT":
            if alt_b != orig_c51[2] and str(Seq(orig_c51[:2] + alt_b).translate()) == orig_aa51:
                mut_ref[152] = alt_b
                silent_pos = 152
                break
        mut_seq_str = "".join(mut_ref)

        read_f1 = "NNNN" + mut_seq_str[0:260] + "NNNN"
        q_f1 = [2] * 4 + [38] * 260 + [2] * 4
        read_r1 = "NNN" + str(Seq(mut_seq_str[100:400]).reverse_complement()) + "NNN"
        q_r1 = [3] * 3 + [36] * 300 + [3] * 3

        asm = ok(c.post(BASE + "/quality/sanger/assemble", json={
            "project_id": pid,
            "sequence_id": rec["id"],
            "reads": [
                {"name": "F1_primer", "read": read_f1, "phred": q_f1},
                {"name": "R1_primer", "read": read_r1, "phred": q_r1},
            ],
            "enable_trimming": True,
        }))
        assert asm["aligned_read_count"] == 2
        assert asm["reads"][0]["orientation"] == "forward"
        assert asm["reads"][1]["orientation"] == "reverse"
        cov = asm["coverage_summary"]
        assert cov["bidirectional_2x_plus_bp"] == 160  # [100..260)
        assert cov["single_strand_bp"] == 240  # [0..100) + [260..400)
        assert cov["uncovered_bp"] == len(GFP_CDS) - 400
        classes = {iv["coverage_class"] for iv in asm["coverage_intervals"]}
        assert classes == {"single_strand", "bidirectional_2x_plus", "uncovered_0x"}
        missense_var = next(v for v in asm["variants"] if v["reference_span"] == [42, 43])
        assert missense_var["cds_effects"][0]["consequence"] == "missense"
        assert missense_var["cds_effects"][0]["amino_acid_changes"] == ["I15V"]
        if silent_pos is not None:
            silent_var = next(v for v in asm["variants"] if v["reference_span"] == [silent_pos, silent_pos + 1])
            assert silent_var["cds_effects"][0]["consequence"] == "silent"

        # 2. Excel visual preview & convert API
        wb_bytes = xlsx_fixture()
        prev = ok(c.post(BASE + "/conversions/excel-preview", files={"file": ("plate.xlsx", wb_bytes)}))
        assert prev["sheets"] == ["实测 Results"]
        assert prev["suggested_header_row"] == 2
        assert set(prev["headers"]) >= {"Well", "Sample", "Target", "Cq", "Role"}
        assert prev["mapping_hints"]["well_id"] == "Well"
        assert prev["mapping_hints"]["cq"] == "Cq"
        assert "Control" in prev["sample_values_preview"]
        assert "REF" in prev["assay_values_preview"]
        assert len(prev["rows"]) == 3

        conv = ok(c.post(
            BASE + "/conversions/excel-convert",
            files={"file": ("plate.xlsx", wb_bytes)},
            data={"mapping_json": json.dumps(XLSX_MAPPING)},
        ))
        assert len(conv["measurement"]["wells"]) == 2
        assert conv["provenance"]["well_count"] == 2

        # 3. RDML visual preview & convert API
        rdml_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<rdml xmlns="http://www.rdml.org" version="1.3">'
            b'<sample id="Ctrl"><type>unkn</type></sample>'
            b'<sample id="Treated"><type>unkn</type></sample>'
            b'<target id="ACTB"><type>ref</type></target>'
            b'<target id="MYC"><type>toi</type></target>'
            b'<experiment id="Exp1"><run id="Run1">'
            b'<react id="A1"><sample id="Ctrl"/><data><tar id="ACTB"/><cq>20.1</cq></data></react>'
            b'<react id="A2"><sample id="Ctrl"/><data><tar id="MYC"/><cq>25.2</cq></data></react>'
            b'<react id="B1"><sample id="Treated"/><data><tar id="ACTB"/><cq>20.2</cq></data></react>'
            b'<react id="B2"><sample id="Treated"/><data><tar id="MYC"/><cq>23.1</cq></data></react>'
            b'</run></experiment></rdml>'
        )
        rdml_prev = ok(c.post(BASE + "/conversions/rdml-preview", files={"file": ("run.rdml", rdml_xml)}))
        assert rdml_prev["experiments"][0]["id"] == "Exp1"
        run_info = rdml_prev["experiments"][0]["runs"][0]
        assert run_info["samples"] == ["Ctrl", "Treated"]
        assert run_info["assays"] == ["ACTB", "MYC"]
        rdml_conv = ok(c.post(
            BASE + "/conversions/rdml-convert",
            files={"file": ("run.rdml", rdml_xml)},
            data={"experiment": "Exp1", "run": "Run1", "reference_assay": "ACTB", "calibrator_sample_id": "Ctrl"},
        ))
        assert len(rdml_conv["measurement"]["wells"]) == 4


@pytest.mark.real_engine
def test_mcp_extended_phase2_phase3_tools(tmp_path):
    ws = tmp_path / "mcp-ext-ws"
    srv = MCPServer(ws)
    names = {t["name"] for t in srv.list_tools()}
    expected_new = {
        "synthesis_check", "design_crispr", "wetlab_pcr_mix", "wetlab_assembly_mix",
        "wetlab_oligos", "align_sequences", "design_conserved_primers",
        "assemble_sanger_reads", "preview_excel", "preview_rdml",
    }
    assert expected_new <= names

    assert _call_mcp(srv, "synthesis_check", {"sequence": GFP_CDS})["synthesizability"] in {"standard", "complex"}
    assert _call_mcp(srv, "design_crispr", {"sequence": GFP_CDS, "nuclease": "SpCas9"})["returned_guides"] >= 5
    assert _call_mcp(srv, "wetlab_pcr_mix", {
        "polymerase": "Q5", "forward_tm_c": 60.0, "reverse_tm_c": 61.0, "amplicon_length_bp": 1000,
    })["recommended_anneal_tm_c"] == 63.0
    assert _call_mcp(srv, "wetlab_assembly_mix", {
        "vector_length_bp": 3000, "vector_conc_ng_ul": 50.0, "inserts": [{"name": "Ins", "length_bp": 1000, "conc_ng_ul": 50.0}],
    })["volume_feasible"] is True
    assert _call_mcp(srv, "wetlab_oligos", {
        "oligos": [{"name": "F", "sequence": GFP_CDS[:20], "yield_nmol": 25.0}],
    })["oligos"][0]["resuspension_buffer_ul"] == 250.0
    assert _call_mcp(srv, "align_sequences", {
        "sequences": [{"name": "A", "sequence": GFP_CDS[:120]}, {"name": "B", "sequence": GFP_CDS[:60] + "G" + GFP_CDS[61:120]}],
    })["sequence_count"] == 2
    assert _call_mcp(srv, "design_conserved_primers", {
        "sequences": [{"name": "A", "sequence": GFP_CDS[:250]}, {"name": "B", "sequence": GFP_CDS[:125] + "A" + GFP_CDS[126:250]}],
        "parameters": {"profile": "short-qpcr-v1", "candidate_count": 1},
    })["design"]["candidates"][0]["msa_coverage"]["matched_sequences"] == 2

    # Sanger assembly + Excel preview via MCP
    pid = _call_mcp(srv, "create_project", {"name": "MCP Sanger"})["id"]
    sid = _call_mcp(srv, "import_sequence", {"project_id": pid, "format": "raw", "text": GFP_CDS[:120], "name": "Ref"})["records"][0]["id"]
    s_asm = _call_mcp(srv, "assemble_sanger_reads", {
        "project_id": pid, "sequence_id": sid,
        "reads": [{"name": "R1", "read": GFP_CDS[:100], "phred": [35] * 100}],
    })
    assert s_asm["aligned_read_count"] == 1
    assert s_asm["coverage_summary"]["single_strand_bp"] == 100

    xlsx_path = tmp_path / "preview.xlsx"
    xlsx_path.write_bytes(xlsx_fixture())
    assert _call_mcp(srv, "preview_excel", {"file_path": str(xlsx_path)})["suggested_header_row"] == 2

    # Also test base64_ab1 inside assemble_sanger_reads (short 5bp trace -> trimmed_too_short cleanly)
    s_short = _call_mcp(srv, "assemble_sanger_reads", {
        "project_id": pid, "sequence_id": sid,
        "reads": [{"name": "tiny", "base64_ab1": base64.b64encode(abi_bytes()).decode("ascii")}],
        "min_aligned_bases": 15,
    })
    assert s_short["reads"][0]["status"] == "trimmed_too_short"


@pytest.mark.real_engine
def test_cli_end_to_end_workspace_and_new_commands(tmp_path):
    import os
    import subprocess
    import sys

    ws = tmp_path / "cli-e2e-ws"
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    def run_cli(*argv):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "openmollab.cli", "--data-dir", str(ws), *map(str, argv)],
            capture_output=True, text=True, check=False, env=env, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    # 1. Workspace CRUD: create-project, projects, import-sequence, sequences, export-sequence
    proj = run_cli("create-project", "--name", "CLI E2E Cloning", "--description", "Full bench pipeline")
    pid = proj["id"]
    assert any(p["id"] == pid for p in run_cli("projects")["items"])

    vec_dna = (
        "GCTAGCTAGTCGAATTCCGGATCCAAGCTTGGCGTAATCATGGTCATAGCTGTTTCCTGTGTGAAATTGTTATCCGCTCACAATTCCACACAACATACGAGCCGGAAGCATAAAGTGTAAAGCCTGGGGTGCCTAATGAGTGAGCTAACTCACATTAATTGCGTTGCGCTCACTGCCCGCTTTCCAGTCGGGAAACCTGTCGTGCCAGCTGCATTAATGAATCGGCCAACGCGCGGGGAGAGGCGGTTTGCGTATTGGGCGCTCTTCCGCTTCCTCGCTCACTGACTCGCTGCGCTCGGTCGTTCGGCTGCGGCGAGCGGTATCAGCTCACTCAAAGGCGGTAATACGGTTATCCACAGAATCAGGGGATAACGCAGGAAAGAACATGTGAGCAAAAGGCCAGCAAAAGGCCAGGAACCGTAAAAAGGCCGCGTTGCTGGCGTTTTTCCATAGGCTCCGCCCCCCTGACGAGCATCACAAAAATCGACGCTCAAGTCAGAGGTGGCGAAACCCGACAGGACTATAAAGATACCAGGCGTTTCCCCCTGGAAGCTCCCTCGTGCGCTCTCCTGTTCCGACCCTGCCGCTTACCGGATACCTGTCCGCCTTTCTCCCTTCGGGAAGCGTGGCGCTTTCTCATAGCTCACGCTGTAGGTATCTCAGTTCGGTGTAGGTCGTTCGCTCCAAGCTGGGCTGTGTGCACGAACCCCCCGTTCAGCCCGACCGCTGCGCCTTATCCGGTAACTATCGTCTTGAGTCCAACCCGGTAAGACACGACTTATCGCCACTGGCAGCAGCCACTGGTAACAGGATTAGCAGAGCGAGGTATGTAGGCGGTGCTACAGAGTTCTTGAAGTGGTGGCCTAACTACGGCTACACTAGAAGAACAGTATTTGGTATCTGCGCTCTGCTGAAGCCAGTTACCTTCGGAAAAAGAGTTGGTAGCTCTTGATCCGGCAAACAAACCACCGCTGGTAGCGGTGGTTTTTTTGTTTGCAAGCAGCAGATTACGCGCAGAAAAAAAGGATCTCAAGAAGATCCTTTGATCTTTTCTACGGGGTCTGACGCTCAGTGGAACGAAAACTCACGTTAAGGGATTTTGGTCATGAGATTATCAAAAAGGATCTTCACCTAGATCCTTTTAAATTAAAAATGAAGTTTTAAATCAATCTAAAGTATATATGAGTAAACTTGGTCTGACAGTTACCAATGCTTAATCAGTGAGGCACCTATCTCAGCGATCTGTCTATTTCGTTCATCCATAGTTGCCTGACTCCCCGTCGTGTAGATAACTACGATACGGGAGGGCTTACCATCTGGCCCCAGTGCTGCAATGATACCGCGAGACCCACGCTCACCGGCTCCAGATTTATCAGCAATAAACCAGCCAGCCGGAAGGGCCGAGCGCAGAAGTGGTCCTGCAACTTTATCCGCCTCCATCCAGTCTATTAATTGTTGCCGGGAAGCTAGAGTAAGTAGTTCGCCAGTTAATAGTTTGCGCAACGTTGTTGCCATTGCTACAGGCATCGTGGTGTCACGCTCGTCGTTTGGTATGGCTTCATTCAGCTCCGGTTCCCAACGATCAAGGCGAGTTACATGATCCCCCATGTTGTGCAAAAAAGCGGTTAGCTCCTTCGGTCCTCCGATCGTTGTCAGAAGTAAGTTGGCCGCAGTGTTATCACTCATGGTTATGGCAGCACTGCATAATTCTCTTACTGTCATGCCATCCGTAAGATGCTTTTCTGTGACTGGTGAGTACTCAACCAAGTCATTCTGAGAATAGTGTATGCGGCGACCGAGTTGCTCTTGCCCGGCGTCAATACGGGATAATACCGCGCCACATAGCAGAACTTTAAAAGTGCTCATCATTGGAAAACGTTCTTCGGGGCGAAAACTCTCAAGGATCTTACCGCTGTTGAGATCCAGTTCGATGTAACCCACTCGTGCACCCAACTGATCTTCAGCATCTTTTACTTTCACCAGCGTTTCTGGGTGAGCAAAAACAGGAAGGCAAAATGCCGCAAAAAAGGGAATAAGGGCGACACGGAAATGTTGAATACTCATACTCTTCCTTTTTCAATATTATTGAAGCATTTATCAGGGTTATTGTCTCATGAGCGGATACATATTTGAATGTATTTAGAAAAATAAACAAATAGGGGTTCCGCGCACATTTCCCCGAAAAGTGCCAC"
    )
    imp_vec = run_cli("import-sequence", "--project", pid, "--sequence", vec_dna, "--name", "pBackbone", "--topology", "circular")
    vec_id = imp_vec["records"][0]["id"]

    # 2. Codon-optimize sfGFP and save to project (auto-creates CDS feature)
    gfp_prot = str(Seq(GFP_CDS).translate(to_stop=True))
    opt = run_cli("codon-optimize", "--protein", gfp_prot, "--host", "ecoli",
                  "--avoid-enzyme", "BsaI", "--include-stop", "--save-project", pid, "--construct-name", "sfGFP_opt")
    gfp_id = opt["saved_sequence"]["id"]

    # 3. Assemble plasmid directly from project @SEQ_ID parts via Gibson adaptive Tm (with circular cross-origin backbone slice!)
    gib_out = tmp_path / "gibson_out"
    gib = run_cli("gibson", "--project", pid, "--part", f"Backbone=@{vec_id}[120:60]", "--part", f"sfGFP=@{gfp_id}",
                  "--save-project", pid, "--construct-name", "pBackbone_sfGFP", "--out-dir", gib_out)
    plasmid_id = gib["saved_sequence"]["id"]
    assert gib["construct_length_bp"] == (len(vec_dna) - 60) + opt["dna_length_bp"]
    assert (gib_out / "REPORT.md").exists() and (gib_out / "primers.csv").exists() and (gib_out / "construct.fasta").exists()

    # Export GenBank with propagated CDS feature
    gb_path = tmp_path / "pBackbone_sfGFP.gb"
    exp = run_cli("export-sequence", "--project", pid, "--sequence-id", plasmid_id, "--format", "genbank", "--out", gb_path)
    assert gb_path.exists() and "CDS" in gb_path.read_text() and exp["format"] == "genbank"

    # 3b. Mutagenesis on project sequence preserves existing CDS feature AND writes REPORT.md + primers.csv
    cds_offset = len(vec_dna) - 60  # sfGFP starts right after cross-origin sliced Backbone
    mut_dir = tmp_path / "mut_out"
    mut_res = run_cli("mutagenesis", "--project", pid, "--sequence-id", plasmid_id,
                      "--start", str(cds_offset + 195), "--end", str(cds_offset + 198), "--replacement", "CAT",
                      "--cds", f"{cds_offset}:{cds_offset + opt['dna_length_bp']}",
                      "--save-project", pid, "--construct-name", "pBackbone_sfBFP", "--out-dir", mut_dir)
    assert (mut_dir / "REPORT.md").exists() and (mut_dir / "primers.csv").exists()
    assert any(f["type"] == "CDS" for f in mut_res["saved_sequence"]["features"])
    bfp_id = mut_res["saved_sequence"]["id"]

    # 3c. CRISPR --out-dir export check
    crispr_dir = tmp_path / "crispr_out"
    cr = run_cli("crispr", "--project", pid, "--sequence-id", gfp_id, "--nuclease", "SpCas9", "--max-candidates", "5", "--out-dir", crispr_dir)
    assert cr["returned_guides"] >= 1 and (crispr_dir / "REPORT.md").exists() and (crispr_dir / "guides.csv").exists()

    # 4. Design verification primers WITHOUT duplicating the project sequence
    before_seq_cnt = run_cli("sequences", "--project", pid)["count"]
    dp_dir = tmp_path / "primers_out"
    dp = run_cli("design-primers", "--project", pid, "--sequence-id", bfp_id,
                 "--profile", "standard-pcr-v1", "--count", "2", "--save-project", pid, "--out-dir", dp_dir)
    after_seq_cnt = run_cli("sequences", "--project", pid)["count"]
    assert after_seq_cnt == before_seq_cnt and dp["saved_sequence_id"] == bfp_id
    assert f"{dp['candidates'][0]['amplicon_tm_c']:.2f}" in (dp_dir / "REPORT.md").read_text()

    # 5. Multiplex check + direct wetlab flags (pcr-mix, assembly-mix, oligo-calc)
    top_f = dp["candidates"][0]["forward"]["sequence"]
    top_r = dp["candidates"][0]["reverse"]["sequence"]
    mp = run_cli("multiplex",
                 "--pair", f"InsertF={gib['parts'][1]['forward']['annealing_core']}:{gib['parts'][1]['reverse']['annealing_core']}",
                 "--pair", f"Colony={top_f}:{top_r}")
    assert mp["pair_count"] == 2

    pcr_dir = tmp_path / "pcr_proto"
    pmix = run_cli("pcr-mix", "--polymerase", "Q5", "--forward", top_f, "--reverse", top_r,
                   "--amplicon-bp", str(dp["candidates"][0]["product_length"]), "--reactions", "4", "--out-dir", pcr_dir)
    assert (pcr_dir / "REPORT.md").exists() and pmix["master_mix_multiplier"] == 5.0

    asm_dir = tmp_path / "asm_proto"
    amix = run_cli("assembly-mix", "--method", "gibson", "--vector-name", "pBackbone",
                   "--vector-bp", str(len(vec_dna)), "--vector-conc", "50", "--vector-ng", "50",
                   "--insert", f"sfGFP:{opt['dna_length_bp']}:40:2", "--out-dir", asm_dir)
    assert (asm_dir / "REPORT.md").exists() and amix["volume_feasible"] is True

    oligo_dir = tmp_path / "oligo_order"
    ocalc = run_cli("oligo-calc", "--vendor", "idt",
                    "--oligo", f"sfGFP_F={gib['parts'][1]['forward']['sequence']}:25",
                    "--oligo", f"sfGFP_R={gib['parts'][1]['reverse']['sequence']}:25",
                    "--out-dir", oligo_dir)
    assert (oligo_dir / "order_sheet.tsv").exists() and ocalc["oligo_count"] == 2

    # 6. Multi-read Sanger verification from FASTQ files on the MUTATED plasmid (verifying preserved CDS feature!)
    plasmid_seq = mut_res["mutant_sequence"]
    mut = list(plasmid_seq)
    # Flip first base of codon #10 in sfGFP (guaranteed non-silent or check effect)
    mut_pos = cds_offset + 30
    mut[mut_pos] = "A" if mut[mut_pos] != "A" else "G"
    mut_s = "".join(mut)

    fq_f = tmp_path / "clone_F.fastq"
    fq_r = tmp_path / "clone_R.fastq"
    read_f = "NNNN" + mut_s[cds_offset:cds_offset + 260] + "NNNN"
    read_r = "NNN" + str(Seq(mut_s[cds_offset + 120:cds_offset + 420]).reverse_complement()) + "NNN"
    fq_f.write_text(f"@clone_F\n{read_f}\n+\n{'#' * 4}{'I' * 260}{'#' * 4}\n")
    fq_r.write_text(f"@clone_R\n{read_r}\n+\n{'#' * 3}{'I' * 300}{'#' * 3}\n")

    sanger_dir = tmp_path / "sanger_verify"
    sasm = run_cli("sanger-assemble", "--project", pid, "--sequence-id", bfp_id,
                   "--start", str(cds_offset), "--end", str(cds_offset + 450),
                   "--read", f"Clone1_F={fq_f}", "--read", f"Clone1_R={fq_r}",
                   "--out-dir", sanger_dir)
    assert sasm["aligned_read_count"] == 2
    assert sasm["coverage_summary"]["bidirectional_2x_plus_bp"] == 140
    assert any(v["reference_span"] == [mut_pos, mut_pos + 1] and v["cds_effects"] for v in sasm["variants"])
    assert (sanger_dir / "REPORT.md").exists() and (sanger_dir / "consensus.fasta").exists()
