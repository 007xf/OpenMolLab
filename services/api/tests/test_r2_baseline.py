"""Characterization baseline tests locking behavior prior to Round 2 canonicalization.

Tests only stable public contracts (never internal private helpers) so these baseline tests
remain completely unchanged during and after Round 2 refactoring.
"""
from __future__ import annotations

import pytest
from Bio.Seq import Seq

from openmollab import (
    conversion_cli,
    design_studio,
    elab_read,
    engines,
    project_exchange,
    sanger,
    wetlab,
)
from openmollab.storage import ApiError


@pytest.mark.contract
def test_oligo_biophysics_and_gt_wobble_public_baseline():
    res = engines.analyze_oligos(engines.ThermoParams(forward="ATGCGCATAAAA"))
    bio = res["oligos"]["forward"]
    assert bio["length_bp"] == 12
    assert bio["gc_percent"] == pytest.approx(33.33, abs=0.01)
    assert bio["three_prime_gc_in_last_5"] == 0
    assert bio["max_homopolymer"] == 4
    assert bio["molecular_weight_da"] > 3500
    assert bio["extinction_coeff_260"] > 100000

    # G:T wobble pairs in score_primer_binding_risk (primer G vs sense A; primer T vs sense C)
    risk = engines.score_primer_binding_risk("ATGCATGCGT", "ATGCATGCAC")
    assert risk["wobble_positions_from_3p"] == [1, 2]
    assert risk["three_prime_5nt_mismatches"] == 2
    assert "::" in risk["alignment_string"]


@pytest.mark.contract
def test_strict_json_rejection_public_baseline():
    with pytest.raises(ApiError) as exc:
        project_exchange.decode(b'{"a": 1, "a": 2}')
    assert exc.value.code == "INVALID_PROJECT_PACKAGE"

    with pytest.raises(ApiError) as exc2:
        elab_read.metadata(b'{"id": 1, "id": 2, "title": "dup"}', 1)
    assert exc2.value.code == "INVALID_ELABFTW_READ"

    with pytest.raises(ValueError):
        conversion_cli.measurement(b'{"reference_assay": "A", "calibrator_sample_id": "S", "wells": [{"cq": NaN}]}')


@pytest.mark.contract
def test_wetlab_csv_formula_escaping_public_baseline():
    body = wetlab.OligoCalcInput(
        oligos=[
            wetlab.OligoEntry(name="=CMD('calc')", sequence="ATGCGTACGTAGCTAGCATG"),
            wetlab.OligoEntry(name="＝FULLWIDTH", sequence="GCTAGCTACGTACGCATATG"),
            wetlab.OligoEntry(name="\t+SUM(A1)", sequence="TGCATGCATGCATGCATGCA"),
            wetlab.OligoEntry(name="Normal_F", sequence="CGTACGTACGTACGTACGTA"),
        ],
        vendor_format="generic",
    )
    out = wetlab.calculate_oligo_resuspension(body)
    sheet = out["order_sheet"]
    assert "'=CMD('calc')" in sheet
    assert "'＝FULLWIDTH" in sheet
    assert "'\t+SUM(A1)" in sheet
    assert "Normal_F" in sheet


@pytest.mark.contract
def test_spliced_cds_consequence_public_baseline():
    # Two-exon forward-strand CDS on a 90 bp template (enough flank for mutagenesis primers):
    # exon1 [30, 39) = ATGGCTGCT (M A A), intron [39, 49), exon2 [49, 58) = GGTACCTAA (G T *)
    left_flank = "GCTAGCTAGTCGAATTCCGGATCCAAGCTT"  # 30 bp
    intron = "CGTACGTACG"  # 10 bp
    right_flank = "AAGCTTAGCTAGCTAGTCGATCGTAGCTAGTA"  # 32 bp
    ref = left_flank + "ATGGCTGCT" + intron + "GGTACCTAA" + right_flank
    assert len(ref) == 90
    features = [
        {
            "type": "CDS",
            "operator": "join",
            "segments": [
                {"start": 30, "end": 39, "strand": 1},
                {"start": 49, "end": 58, "strand": 1},
            ],
            "qualifiers": {"gene": ["TestGene"]},
        }
    ]
    # 1. Missense in exon 2: GGT (G) -> GAT (D) at ref[50:51]
    sanger_eff = sanger._annotate_variant_on_cds(ref, 50, 51, "A", features, 1)
    assert len(sanger_eff) == 1
    assert sanger_eff[0]["consequence"] == "missense"
    assert sanger_eff[0]["amino_acid_changes"] == ["G4D"]

    # 2. Boundary disruption (splice boundary crossing exon1 end at 39)
    splice_eff = sanger._annotate_variant_on_cds(ref, 37, 41, "AAAA", features, 1)
    assert splice_eff[0]["consequence"] == "splice_boundary_disruption"

    # 3. Start loss crossing codon 1 (ref[28:32])
    start_eff = sanger._annotate_variant_on_cds(ref, 28, 32, "AAAA", features, 1)
    assert start_eff[0]["consequence"] == "start_loss"

    # 4. Nonsense in exon 1: GCT (A) -> TAA (*) at ref[33:36]
    non_eff = sanger._annotate_variant_on_cds(ref, 33, 36, "TAA", features, 1)
    assert non_eff[0]["consequence"] == "nonsense"
    assert non_eff[0]["amino_acid_changes"] == ["A2*"]

    # 5. Mutagenesis explicit single-exon forward & reverse CDS parity
    single_ref = left_flank + "ATGGCTGCTGGTACCTAA" + right_flank
    mut_mis = design_studio.design_mutagenesis(
        design_studio.MutagenesisInput(
            sequence=single_ref, start=39, end=42, replacement="GAT",
            cds_start=30, cds_end=48, cds_strand=1, strategy="back_to_back",
        ),
        store=None,
    )
    assert mut_mis["protein_effect"]["consequence"] == "missense"
    assert mut_mis["protein_effect"]["changes"] == ["G4D"]

    mut_start = design_studio.design_mutagenesis(
        design_studio.MutagenesisInput(
            sequence=single_ref, start=28, end=32, replacement="AAAA",
            cds_start=30, cds_end=48, cds_strand=1, strategy="back_to_back",
        ),
        store=None,
    )
    assert mut_start["protein_effect"]["consequence"] == "start_loss"
    assert mut_start["protein_effect"]["cds_interval"] == [30, 48]

    # Reverse-strand CDS: revcomp("ATGGCCTAA") = "TTAGGCCAT"
    rev_cds = str(Seq("ATGGCCTAA").reverse_complement())
    rev_ref = left_flank + rev_cds + right_flank
    rev_feats = [{"type": "CDS", "segments": [{"start": 30, "end": 39, "strand": -1}], "qualifiers": {"label": ["RevCDS"]}}]
    rev_sanger = sanger._annotate_variant_on_cds(rev_ref, 33, 36, "GCC", rev_feats, 1)
    assert rev_sanger[0]["consequence"] == "missense"
    assert rev_sanger[0]["amino_acid_changes"] == ["A2G"]

    mut_rev = design_studio.design_mutagenesis(
        design_studio.MutagenesisInput(
            sequence=rev_ref, start=33, end=36, replacement="GCC",
            cds_start=30, cds_end=39, cds_strand=-1, strategy="back_to_back",
        ),
        store=None,
    )
    assert mut_rev["protein_effect"]["consequence"] == "missense"
    assert mut_rev["protein_effect"]["changes"] == ["A2G"]
