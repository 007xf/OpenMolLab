"""Comprehensive tests for unrestricted sequence design, molecular cloning studio, custom BLAST, and AI CLI."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from Bio import Restriction
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord

from openmollab import references
from test_backend import BASE, add, client, ok, project, wait

ROOT = Path(__file__).resolve().parents[3]
AI_CLI = ROOT / "tools" / "openmollab-ai"

# Standard synthetic sfGFP coding sequence (717 bp, benign fluorescent reporter) with internal NheI & NcoI sites.
GFP_CDS = (
    "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGG"
    "TGAAGGTGATGCAACATACGGAAAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCTCTTATG"
    "GTGTTCAATGCTTTTCAAGATACCCAGATCATATGAAACGGCATGACTTTTTCAAGAGTGCCATGCCCGAAGGTTATGTACAGGAAAGAACTATATTTTTC"
    "AAAGATGACGGGAACTACAAGACACGTGCTGAAGTCAAGTTTGAAGGTGATACCCTTGTTAATAGAATCGAGTTAAAAGGTATTGATTTTAAAGAAGATGG"
    "AAACATTCTTGGACACAAATTGGAATACAACTATAACTCACACAATGTATACATCATGGCAGACAAACAAAAGAATGGAATCAAAGTTAACTTCAAAATTA"
    "GACACAACATTGAAGATGGAAGCGTTCAACTAGCAGACCATTATCAACAAAATACTCCAATTGGCGATGGCCCTGTCCTTTTACCAGACAACCATTACCTG"
    "TCCACACAATCTGCCCTTTCGAAAGATCCCAACGAAAAGAGAGACCACATGGTCCTTCTTGAGTTTGTAACAGCTGCTGGGATTACACATGGCATGGATGA"
    "ACTATACAAATAA"
)

BACKBONE_PART = (
    "TCGAGCGGCCGCGAATTCCAGCTGAGCGCCGGTCGCTACCATTACCAGTTGGTCTGGTGTCAAAAATAATAATAACCGGGCAGGCCATGTCTGCCCGTATT"
    "TCGCGTAAGGAAATCCATTATGTACTATTTAAAAAACACAAACTTTTGGATGTTCGGTTTATTCTTTTTCTTTTACTTTTTTATCATGGGAGCCTACTTCC"
    "CGTTTTTCCCGATTTGGCTACATGACATCAACCATATCAGCAAAAGTGATACGGGTATTATTTTTGCCGCTATTTCTCTGTTCTCGCTATTATTCCAACCG"
    "CTGTTTGGTCTGCTTTCTGACAAACTCGGGCTGCGCAAATACCTGCTGTGGATTATTACCGGCATGTTAGTGATGTTTGCGCCGTTCTTTATTTTTATCTT"
)

PROMOTER_PART = (
    "TTGACAATTAATCATCCGGCTCGTATAATGTGTGGAATTGTGAGCGGATAACAATTTCACACAGGAAACAGACCATG"
    "CCGGAATTCTAGAAATAATTTTGTTTAACTTTAAGAAGGAGATATACAT"
)


@pytest.mark.real_engine
def test_arbitrary_linear_circular_tails_probe_and_custom_exon_design(tmp_path):
    with client(tmp_path) as c:
        pid = project(c)
        # 1. Arbitrary custom DNA with ambiguous 'N' bases, 5' cloning tails, and TaqMan internal probe.
        gfp_with_n = GFP_CDS[:100] + "NNNN" + GFP_CDS[104:]
        rec = ok(add(c, pid, format="raw", text=gfp_with_n, name="Custom GFP N"), 201)["records"][0]
        job = wait(c, ok(c.post(BASE + "/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": rec["id"], "revision": 1},
            "parameters": {
                "profile": "short-qpcr-v1",
                "candidate_count": 3,
                "pick_internal_oligo": True,
                "five_prime_tail_forward": "CCGGAATTC",
                "five_prime_tail_reverse": "CGCGGATCC",
                "gc_clamp": 1,
            },
        }), 202))
        run = ok(c.get(f"{BASE}/runs/{job['run_id']}"))
        assert run["result"]["template_scope"] == "custom_sequence"
        assert "AMBIGUOUS_TEMPLATE_BASES_MASKED" in run["result"]["evidence"]["warnings"]
        assert "FIVE_PRIME_TAILS_MODELED_SEPARATELY_FROM_CORE" in run["result"]["evidence"]["warnings"]
        cands = ok(c.get(f"{BASE}/runs/{job['run_id']}/candidates"))["items"]
        assert len(cands) >= 1
        top = cands[0]
        assert "N" not in top["forward"]["sequence"] and "N" not in top["reverse"]["sequence"]
        assert top["forward"]["order_sequence"] == "CCGGAATTC" + top["forward"]["sequence"]
        assert top["reverse"]["order_sequence"] == "CGCGGATCC" + top["reverse"]["sequence"]
        assert top["forward"]["full_tm_c"] >= top["forward"]["tm_c"]
        assert "probe" in top and len(top["probe"]["sequence"]) >= 18

        # 2. Direct synchronous /tools/design with fixed forward primer.
        fixed_f = top["forward"]["sequence"]
        direct = ok(c.post(BASE + "/tools/design", json={
            "sequence": GFP_CDS,
            "name": "Direct GFP",
            "parameters": {
                "profile": "short-qpcr-v1",
                "candidate_count": 2,
                "fixed_forward_primer": fixed_f,
            },
        }))
        assert direct["candidates"] and direct["candidates"][0]["forward"]["sequence"] == fixed_f

        # 3. Circular plasmid design with origin-wrapping 2-segment target & circular in-silico PCR.
        circ = ok(add(c, pid, format="raw", text=GFP_CDS, name="Circular GFP", topology="circular"), 201)["records"][0]
        n = len(GFP_CDS)
        circ_job = wait(c, ok(c.post(BASE + "/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": circ["id"], "revision": 1},
            "target": {"segments": [{"start": n - 25, "end": n}, {"start": 0, "end": 25}], "strand": 1},
            "parameters": {"profile": "standard-pcr-v1", "product_size_bp": {"min": 120, "max": 350}, "candidate_count": 2},
        }), 202))
        circ_cands = ok(c.get(f"{BASE}/runs/{circ_job['run_id']}/candidates"))["items"]
        assert circ_cands
        cp = circ_cands[0]
        assert cp["product"].get("wraps_origin") is True
        # Verify circular in-silico PCR recovers the exact origin-wrapping amplicon.
        sim_job = wait(c, ok(c.post(BASE + "/pcr/simulate", json={
            "project_id": pid,
            "design_run_id": circ_job["run_id"],
            "candidate_id": cp["id"],
            "product_min": 100,
            "product_max": 500,
        }), 202))
        prods = ok(c.get(f"{BASE}/runs/{sim_job['run_id']}/products"))["items"]
        assert any(p["length_bp"] == cp["product_length"] and p.get("wraps_origin") is True for p in prods)

        # 4. User-imported GenBank with custom exon features -> automatic exon-junction design.
        gb = SeqRecord(Seq(GFP_CDS), id="CUSTOM_EXON.1", name="CUSTEX", description="Two-exon synthetic transcript",
                       annotations={"molecule_type": "DNA", "topology": "linear"})
        gb.features = [
            SeqFeature(SimpleLocation(0, 350, strand=1), type="exon", qualifiers={"number": ["1"]}),
            SeqFeature(SimpleLocation(350, len(GFP_CDS), strand=1), type="exon", qualifiers={"number": ["2"]}),
        ]
        gb_rec = ok(add(c, pid, format="genbank", text=gb.format("genbank")), 201)["records"][0]
        ej_job = wait(c, ok(c.post(BASE + "/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": gb_rec["id"], "revision": 1},
            "parameters": {"profile": "short-qpcr-v1", "require_exon_junction": True, "candidate_count": 3},
        }), 202))
        ej_cands = ok(c.get(f"{BASE}/runs/{ej_job['run_id']}/candidates"))["items"]
        assert ej_cands and ej_cands[0]["exon_junction_evidence"][0]["boundary"] == 350


@pytest.mark.real_engine
def test_direct_thermo_mismatch_pcr_custom_blast_and_multiplex(tmp_path):
    assert references.capability()["available"]
    with client(tmp_path) as c:
        pid = project(c)
        seq_rec = ok(add(c, pid, format="raw", text=GFP_CDS, name="GFP Target"), 201)["records"][0]
        # Direct oligo thermodynamics (sync & async) without any prior design run.
        fwd = GFP_CDS[50:70]
        rev = str(Seq(GFP_CDS[220:240]).reverse_complement())
        probe = GFP_CDS[120:144]
        sync_th = ok(c.post(BASE + "/tools/thermo", json={"forward": fwd, "reverse": rev, "probe": probe}))
        assert sync_th["oligos"]["forward"]["tm_c"] > 45
        assert sync_th["oligos"]["forward"]["molecular_weight_da"] > 5000
        assert "probe_interactions" in sync_th

        async_th_job = wait(c, ok(c.post(BASE + "/primers/analyze", json={
            "project_id": pid, "forward": fwd, "reverse": rev,
        }), 202))
        assert ok(c.get(f"{BASE}/runs/{async_th_job['run_id']}"))["result"]["delta_tm_c"] >= 0

        # Mismatch-tolerant PCR (introduce 1 mismatch near 5' end of forward primer).
        mutated_fwd = ("T" if fwd[0] != "T" else "A") + fwd[1:]
        exact_pcr = ok(c.post(BASE + "/tools/pcr", json={
            "project_id": pid, "sequence_id": seq_rec["id"], "forward": mutated_fwd, "reverse": rev, "max_mismatches": 0,
        }))
        assert exact_pcr["products"] == []
        mm_pcr = ok(c.post(BASE + "/tools/pcr", json={
            "project_id": pid, "sequence_id": seq_rec["id"], "forward": mutated_fwd, "reverse": rev, "max_mismatches": 1,
        }))
        assert len(mm_pcr["products"]) == 1
        assert mm_pcr["products"][0]["total_mismatches"] == 1
        assert mm_pcr["products"][0]["length_bp"] == 190
        assert mm_pcr["products"][0]["amplicon_sequence"] == GFP_CDS[50:240]

        # Custom BLAST+ reference index built directly from project sequences.
        idx_job = wait(c, ok(c.post(BASE + "/references/custom", json={
            "dataset_id": "my-project-db",
            "name": "Project GFP DB",
            "project_id": pid,
        }), 202))
        rel_id = idx_job["reference_release_id"]
        assert rel_id

        # Screen direct primers with 1 mismatch tolerance against custom BLAST+ DB.
        spec_job = wait(c, ok(c.post(BASE + "/primers/specificity", json={
            "project_id": pid,
            "reference_release_id": rel_id,
            "forward": mutated_fwd,
            "reverse": rev,
            "product_min": 50,
            "product_max": 500,
            "max_mismatches": 1,
        }), 202))
        spec_prods = ok(c.get(f"{BASE}/runs/{spec_job['run_id']}/products"))["items"]
        assert any(p["length_bp"] == 190 and p["total_mismatches"] == 1 for p in spec_prods)

        # Also index a Reference Library collection directly into BLAST+!
        ok(c.post(f"{BASE}/projects/{pid}/reference-library", json={
            "key": "custom-lib", "title": "Custom Lib", "format": "fasta",
            "expected_version": 0, "text": f">GFP_REF\n{GFP_CDS}\n",
        }), 201)
        lib_idx = wait(c, ok(c.post(BASE + "/references/custom", json={
            "dataset_id": "lib-custom-db", "name": "From Lib",
            "project_id": pid, "library_key": "custom-lib",
        }), 202))
        assert lib_idx["reference_release_id"]

        # Save two custom primer pairs, export CSV order sheet, and run multiplex review!
        p1 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "GFP-Pair-A", "forward": fwd, "reverse": rev, "sequence_id": seq_rec["id"], "tags": ["gfp"],
        }), 201)
        fwd2 = GFP_CDS[300:320]
        rev2 = str(Seq(GFP_CDS[470:490]).reverse_complement())
        p2 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "GFP-Pair-B", "forward": fwd2, "reverse": rev2, "sequence_id": seq_rec["id"], "tags": ["gfp"],
        }), 201)
        listed = ok(c.get(f"{BASE}/projects/{pid}/primer-pairs"))
        assert listed["total"] == 2 and listed["items"][0]["forward_sequence"] == fwd
        csv_res = c.get(f"{BASE}/projects/{pid}/primer-pairs/export.csv")
        assert csv_res.status_code == 200 and fwd in csv_res.text and fwd2 in csv_res.text

        # Direct multiplex check & async panel review on custom sequences.
        mcheck = ok(c.post(BASE + "/primers/panel/check", json={
            "pairs": [{"name": "A", "forward": fwd, "reverse": rev}, {"name": "B", "forward": fwd2, "reverse": rev2}],
        }))
        assert mcheck["interaction_count"] == 4
        mjob = wait(c, ok(c.post(BASE + "/primers/panel/review", json={
            "project_id": pid, "saved_pair_ids": [p1["saved_pair_id"], p2["saved_pair_id"]],
        }), 202))
        mres = ok(c.get(f"{BASE}/runs/{mjob['run_id']}"))["result"]
        assert mres["interaction_count"] == 4


@pytest.mark.contract
def test_orfs_restriction_gibson_golden_gate_mutagenesis_codon_and_compose(tmp_path):
    with client(tmp_path, False) as c:
        pid = project(c)

        # 1. ORF Finder (linear AND circular origin-wrapping).
        orf_lin = ok(c.post(BASE + "/tools/orfs", json={"sequence": GFP_CDS, "min_aa": 100}))
        assert orf_lin["total_orfs"] == 1
        assert orf_lin["orfs"][0]["start"] == 0 and orf_lin["orfs"][0]["end"] == len(GFP_CDS)
        assert orf_lin["orfs"][0]["length_aa"] == (len(GFP_CDS) // 3) - 1
        # Rotate GFP_CDS by 100 bp so the ORF wraps the circular plasmid origin!
        rotated_gfp = GFP_CDS[100:] + GFP_CDS[:100]
        orf_circ = ok(c.post(BASE + "/tools/orfs", json={"sequence": rotated_gfp, "topology": "circular", "min_aa": 100}))
        assert any(o["wraps_origin"] is True and o["length_bp"] == len(GFP_CDS) for o in orf_circ["orfs"])

        # 2. Restriction enzyme analysis & virtual digest (verify against Biopython catalyse!).
        rest = ok(c.post(BASE + "/tools/restriction", json={
            "sequence": GFP_CDS, "topology": "linear", "unique_only": True,
            "min_recognition_length": 6, "digest_enzymes": ["NheI", "NcoI"],
        }))
        names = {s["enzyme"] for s in rest["sites"]}
        assert {"NheI", "NcoI"} <= names
        digest = rest["digest"]
        assert digest["fragment_count"] == 3
        assert sum(digest["fragment_sizes_bp"]) == len(GFP_CDS)
        # Circular digest with 2 unique cutters yields 2 fragments summing to len(GFP_CDS), 1 wrapping origin.
        rest_circ = ok(c.post(BASE + "/tools/restriction", json={
            "sequence": GFP_CDS, "topology": "circular", "digest_enzymes": ["NheI", "NcoI"],
        }))
        assert rest_circ["digest"]["fragment_count"] == 2
        assert sum(rest_circ["digest"]["fragment_sizes_bp"]) == len(GFP_CDS)
        assert any(f["wraps_origin"] for f in rest_circ["digest"]["fragments"])
        # Verify exact cut coordinate matches Biopython NheI.catalyse
        nhei_site = next(s for s in rest["sites"] if s["enzyme"] == "NheI")
        bio_frags = Restriction.NheI.catalyse(Seq(GFP_CDS), linear=True)
        assert len(bio_frags[0]) == nhei_site["cut_positions"][0]

        # 3. Gibson assembly (3 parts circular) + project save!
        gibson = ok(c.post(BASE + "/tools/cloning/gibson", json={
            "parts": [
                {"name": "Backbone", "sequence": BACKBONE_PART},
                {"name": "Promoter", "sequence": PROMOTER_PART},
                {"name": "sfGFP", "sequence": GFP_CDS},
            ],
            "circular": True,
            "overlap_bp": 24,
            "save_to_project_id": pid,
            "construct_name": "pGibson_sfGFP",
        }))
        expected_construct = BACKBONE_PART + PROMOTER_PART + GFP_CDS
        assert gibson["construct_sequence"] == expected_construct
        assert len(gibson["parts"]) == 3 and len(gibson["junctions"]) == 3
        assert all(j["overlap_length_bp"] == 24 for j in gibson["junctions"])
        assert gibson["saved_sequence"]["name"] == "pGibson_sfGFP"
        assert gibson["saved_sequence"]["topology"] == "circular"

        # 4. Golden Gate assembly (both scarred + internal BsaI detection, and seamless!).
        part_with_bsai = BACKBONE_PART[:60] + "GGTCTC" + BACKBONE_PART[66:]
        gg = ok(c.post(BASE + "/tools/cloning/golden-gate", json={
            "enzyme": "BsaI",
            "mode": "scarred",
            "parts": [{"name": "Vec", "sequence": part_with_bsai}, {"name": "Ins", "sequence": GFP_CDS}],
        }))
        assert len(gg["internal_sites"]) == 2
        assert any(s["part_name"] == "Vec" and s["start"] == 60 and s["strand"] == 1 for s in gg["internal_sites"])
        assert any(s["part_name"] == "Ins" and s["start"] == 646 and s["strand"] == -1 for s in gg["internal_sites"])
        assert "INTERNAL_TYPE_IIS_SITE_DETECTED_DOMESTICATION_REQUIRED" in gg["warnings"]
        assert gg["parts"][0]["forward"]["sequence"].startswith("GCATGGTCTCA")

        # Palindromic boundary TCGA on BACKBONE_PART safely falls back from seamless to high-fidelity scarred overhangs.
        gg_pal = ok(c.post(BASE + "/tools/cloning/golden-gate", json={
            "enzyme": "BsaI",
            "mode": "seamless",
            "parts": [{"name": "Backbone", "sequence": BACKBONE_PART}, {"name": "sfGFP", "sequence": GFP_CDS}],
        }))
        assert gg_pal["mode"] == "scarred"
        assert "SEAMLESS_BOUNDARY_OVERHANG_COLLISION_FELL_BACK_TO_HIGH_FIDELITY_SCARRED" in gg_pal["warnings"]

        # Non-palindromic distinct boundaries (TTGA / ATGG) assemble in true seamless scarless mode.
        gg_seamless = ok(c.post(BASE + "/tools/cloning/golden-gate", json={
            "enzyme": "BsaI",
            "mode": "seamless",
            "parts": [{"name": "Promoter", "sequence": PROMOTER_PART}, {"name": "sfGFP", "sequence": GFP_CDS}],
        }))
        assert gg_seamless["mode"] == "seamless"
        assert gg_seamless["construct_sequence"] == PROMOTER_PART + GFP_CDS

        # 5. Site-directed mutagenesis with CDS amino-acid consequence verification!
        # Codon 15 (1-based) of GFP_CDS at [42, 45) is ATT (Isoleucine); mutate ATT -> GCG (I15A).
        assert GFP_CDS[42:45] == "ATT"
        mut = ok(c.post(BASE + "/tools/cloning/mutagenesis", json={
            "sequence": GFP_CDS,
            "start": 42,
            "end": 45,
            "replacement": "GCG",
            "cds_start": 0,
            "cds_end": len(GFP_CDS),
            "save_to_project_id": pid,
            "construct_name": "GFP_I15A",
        }))
        assert mut["edit_kind"] == "substitution"
        assert mut["mutant_sequence"][42:45] == "GCG"
        assert mut["protein_effect"]["consequence"] == "missense"
        assert mut["protein_effect"]["changes"] == ["I15A"]
        assert "back_to_back" in mut["designs"] and "overlapping" in mut["designs"]
        assert mut["saved_sequence"]["name"] == "GFP_I15A"

        # 6. Codon optimization across hosts avoiding BsaI, EcoRI, BamHI!
        target_prot = str(Seq(GFP_CDS[:-3]).translate())
        opt = ok(c.post(BASE + "/tools/codon-optimize", json={
            "protein_sequence": target_prot,
            "host": "human",
            "avoid_enzymes": ["BsaI", "EcoRI", "BamHI"],
            "include_stop": True,
            "save_to_project_id": pid,
            "construct_name": "hGFP_opt",
        }))
        assert opt["translation_verified"] is True
        assert str(Seq(opt["dna_sequence"]).translate()) == target_prot + "*"
        assert opt["remaining_conflicts"] == []
        for motif in ("GGTCTC", "GAGACC", "GAATTC", "GGATCC"):
            assert motif not in opt["dna_sequence"]
        assert opt["cai"] > 0.85
        assert opt["saved_sequence"]["name"] == "hGFP_opt"

        # 7. Modular Sequence Composer combining project sequence slice + raw segment!
        composed = ok(c.post(BASE + "/tools/construct/compose", json={
            "name": "Custom_Expression_Cassette",
            "topology": "linear",
            "segments": [
                {"label": "T7_Promoter", "feature_type": "promoter", "sequence": PROMOTER_PART},
                {"label": "hGFP_CDS", "feature_type": "CDS", "project_id": pid, "sequence_id": opt["saved_sequence"]["id"]},
            ],
            "save_to_project_id": pid,
        }))
        assert composed["sequence"] == PROMOTER_PART + opt["dna_sequence"]
        assert composed["saved_sequence"]["name"] == "Custom_Expression_Cassette"


@pytest.mark.real_engine
def test_unrestricted_ai_cli_and_local_cli_design_workflow(tmp_path):
    src = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": str(src)}
    workspace = tmp_path / "workspace"
    cli = [sys.executable, "-B", "-m", "openmollab.cli", "--data-dir", str(workspace)]

    def run_cli(*args):
        proc = subprocess.run(cli + list(map(str, args)), check=False, cwd=src, env=env, capture_output=True, text=True, timeout=45)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    # 1. Design contract & free primer design saved directly to workspace + exported report dir!
    contract = run_cli("design-contract")
    assert contract["sequence_design"] == "unrestricted_local_deterministic"

    out_dir = tmp_path / "primer-out"
    designed = run_cli(
        "design-primers", "--sequence", GFP_CDS, "--name", "AI_GFP",
        "--profile", "short-qpcr-v1", "--count", "3", "--probe",
        "--project-name", "AI Free Design Project", "--out-dir", out_dir,
    )
    assert len(designed["candidates"]) >= 1
    assert "probe" in designed["candidates"][0]
    assert designed["saved_project_id"] and designed["saved_sequence_id"] and designed["saved_pair_id"]
    for fname in ("REPORT.md", "result.json", "primers.csv", "primers.fasta"):
        assert (out_dir / fname).is_file()

    # 2. ORF, restriction, Gibson, codon-optimize via openmollab.cli
    orfs = run_cli("orfs", "--project", designed["saved_project_id"], "--sequence-id", designed["saved_sequence_id"], "--min-aa", "100")
    assert orfs["total_orfs"] == 1
    rest = run_cli("restriction", "--sequence", GFP_CDS, "--unique", "--digest", "NheI")
    assert rest["digest"]["fragment_count"] == 2
    gibson = run_cli("gibson", "--part", f"Vec={BACKBONE_PART}", "--part", f"GFP={GFP_CDS}",
                     "--save-project", designed["saved_project_id"], "--construct-name", "AI_Gibson_Plasmid")
    assert gibson["saved_sequence"]["name"] == "AI_Gibson_Plasmid"

    # 3. Custom BLAST index + specificity via headless openmollab.cli
    ref_fa = tmp_path / "ref.fa"
    ref_fa.write_text(f">CUSTOM_GFP\n{GFP_CDS}\n")
    idx = run_cli("index-reference", "--dataset-id", "ai-custom-db", "--name", "AI Custom DB", "--fasta", ref_fa)
    top = designed["candidates"][0]
    spec = run_cli("specificity", "--release-id", idx["release_id"],
                   "--forward", top["forward"]["sequence"], "--reverse", top["reverse"]["sequence"],
                   "--project", designed["saved_project_id"])
    assert any(p["subject"] == "CUSTOM_GFP" and p["length_bp"] == top["product_length"] for p in spec["products"])

    # 4. tools/openmollab-ai free design commands + capabilities
    def run_ai(*args):
        proc = subprocess.run([sys.executable, str(AI_CLI), *map(str, args)], check=False, cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    caps = run_ai("capabilities")
    assert caps["sequence_design"] == "unrestricted_local_deterministic"
    ai_design = run_ai("design", "--sequence", GFP_CDS, "--count", "2")
    assert len(ai_design["candidates"]) >= 1
    ai_thermo = run_ai("thermo", "--forward", top["forward"]["sequence"], "--reverse", top["reverse"]["sequence"])
    assert ai_thermo["oligos"]["forward"]["tm_c"] > 45
    ai_opt = run_ai("codon-optimize", "--protein", "MASKGEELFTGVVPIL", "--host", "ecoli", "--avoid-enzyme", "BsaI")
    assert ai_opt["translation_verified"] is True
