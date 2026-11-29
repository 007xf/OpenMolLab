"""Characterization baseline tests locking behavior prior to Round 3 god-module decomposition.

Tests strictly via stable public HTTP endpoints and public contract functions so this baseline
remains completely unchanged during and after Round 3 decomposition of design_studio.py & engines.py.
"""
from __future__ import annotations

import pytest

from test_backend import BASE, client, ok

SYNTH_TEMPLATE = (
    "GCTAGCTAGTCGAATTCCGGATCCAAGCTTATGGCTGCTAAAGAAGAACTGTTCACCGGTGTTGTCCCGATTCTGGTT"
    "GAACTGGATGGTGACGTTAACGGCCACAAATTCAGCGTTTCCGGTGAAGGTGAAGGTGATGCGACCTACGGTAAACTG"
    "ACCCTGAAATTCATCTGCACCACCGGTAAACTGCCGGTTCCGTGGCCGACCCTGGTTACCACCCTGACCTACGGTGTT"
    "CAGTGCTTCTAAACTAGTCTCGAGAAGCTTAGCTAGCTAGTCGAATTCCGGATCCAAGCTT"
)


@pytest.mark.contract
def test_design_studio_http_tools_baseline(tmp_path):
    """Lock core /tools/* HTTP responses across ORFs, restriction, cloning, codon opt, synthesis, compose, and thermo."""
    with client(tmp_path, False) as c:
        # 1. Thermo (>60 bp oligo must never crash primer3-py)
        long_oligo = "ATGCGTACGTAGCTAGCATG" * 4  # 80 bp
        th = ok(c.post(f"{BASE}/tools/thermo", json={"forward": long_oligo, "reverse": "GCTAGCTACGTACGCATATG"}))
        assert th["oligos"]["forward"]["length_bp"] == 80
        assert "OLIGO_OVER_60BP_3PRIME_WINDOW_THERMO" in th["evidence"]["warnings"]

        # 2. ORFs
        orfs = ok(c.post(f"{BASE}/tools/orfs", json={"sequence": SYNTH_TEMPLATE, "min_aa": 30}))
        assert orfs["total_orfs"] >= 1
        assert orfs["orfs"][0]["length_aa"] >= 60

        # 3. Restriction scan + virtual digest
        rest = ok(c.post(f"{BASE}/tools/restriction", json={
            "sequence": SYNTH_TEMPLATE, "enzymes": ["EcoRI", "HindIII", "BamHI"], "digest_enzymes": ["EcoRI"],
        }))
        assert rest["enzyme_count"] >= 2
        assert len(rest["digest"]["fragments"]) >= 2

        # 4. Gibson assembly (2 parts, circular)
        gib = ok(c.post(f"{BASE}/tools/cloning/gibson", json={
            "parts": [
                {"name": "Vector", "sequence": SYNTH_TEMPLATE[:140]},
                {"name": "Insert", "sequence": SYNTH_TEMPLATE[140:]},
            ],
            "circular": True,
        }))
        assert gib["construct_length_bp"] == len(SYNTH_TEMPLATE)
        assert len(gib["parts"]) == 2
        assert gib["parts"][0]["forward"]["tm_c"] > 0

        # 5. Golden Gate assembly (BsaI, 2 parts)
        gg = ok(c.post(f"{BASE}/tools/cloning/golden-gate", json={
            "parts": [
                {"name": "Vector", "sequence": SYNTH_TEMPLATE[:140]},
                {"name": "Insert", "sequence": SYNTH_TEMPLATE[140:]},
            ],
            "enzyme": "BsaI",
            "circular": True,
        }))
        assert gg["enzyme"] == "BsaI"
        assert gg["ligation_fidelity"]["estimated_assembly_fidelity"] > 0.5

        # 6. Codon optimization + synthesis check
        opt = ok(c.post(f"{BASE}/tools/codon-optimize", json={
            "protein_sequence": "MAAKEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFIC",
            "host": "ecoli",
            "avoid_enzymes": ["BsaI", "EcoRI"],
            "include_stop": True,
        }))
        assert opt["translation_verified"] is True
        assert opt["dna_length_bp"] == (48 + 1) * 3

        syn = ok(c.post(f"{BASE}/tools/synthesis-check", json={"sequence": opt["dna_sequence"]}))
        assert syn["sequence_length_bp"] == opt["dna_length_bp"]
        assert "complexity_score" in syn

        # 7. Construct compose
        comp = ok(c.post(f"{BASE}/tools/construct/compose", json={
            "name": "BaselineConstruct",
            "segments": [
                {"label": "PartA", "sequence": SYNTH_TEMPLATE[:60]},
                {"label": "PartB", "sequence": SYNTH_TEMPLATE[60:120], "reverse_complement": True},
            ],
            "topology": "linear",
        }))
        assert comp["length_bp"] == 120
        assert len(comp["features"]) == 2
