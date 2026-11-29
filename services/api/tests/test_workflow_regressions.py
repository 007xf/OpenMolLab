"""Regression tests for end-to-end molecular biology workflows (Rounds 1-6)."""
from __future__ import annotations

import io
import sys
import time
import zipfile

import pytest

from openmollab import (
    cloning,
    codon_opt,
    crispr,
    engines,
    lab_excel,
    lab_instruments,
    msa,
    orfs_restriction,
    processes,
    references,
    sanger,
    wetlab,
)
from test_backend import BASE, client, ok, project

GFP = (
    "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGA"
    "GGGTGAAGGTGATGCAACATACGGAAAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCT"
    "CTTATGGTGTTCAATGCTTTTCAAGATACCCAGATCATATGAAACGGCATGACTTTTTCAAGAGTGCCATGCCCGAAGGTTATGTACAGGAAAGAACT"
    "ATATTTTTCAAAGATGACGGGAACTACAAGACACGTGCTGAAGTCAAGTTTGAAGGTGATACCCTTGTTAATAGAATCGAGTTAAAAGGTATTGATTT"
    "TAAAGAAGATGGAAACATTCTTGGACACAAATTGGAATACAACTATAACTCACACAATGTATACATCATGGCAGACAAACAAAAGAATGGAATCAAAG"
    "TTAACTTCAAAATTAGACACAACATTGAAGATGGAAGCGTTCAACTAGCAGACCATTATCAACAAAATACTCCAATTGGCGATGGCCCTGTCCTTTTA"
    "CCAGACAACCATTACCTGTCCACACAATCTGCCCTTTCGAAAGATCCCAACGAAAAGAGAGACCACATGGTCCTTCTTGAGTTTGTAACAGCTGCTGG"
    "GATTACACATGGCATGGATGAACTATACAAATAA"
)


def _rc(seq: str) -> str:
    return seq.translate(str.maketrans("ACGTNacgtn", "TGCANtgcan"))[::-1]


def _wait_job(c, job_id: str) -> dict:
    for _ in range(300):
        jr = ok(c.get(f"{BASE}/jobs/{job_id}"))
        if jr["state"] in {"succeeded", "failed", "cancelled", "timed_out", "interrupted"}:
            return jr
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} timed out")


@pytest.mark.contract
def test_long_oligos_safe_thermo_and_wetlab_limits(tmp_path):
    """Primers >60 bp (cloning/Gibson/Golden Gate/mutagenesis) must not crash Primer3-py thermo."""
    long_f = "GACGAGCTCGGTACCCGGGGATCCTCTAGAGTCGACCTGCAGGCATGCAAGCTT" + GFP[:20]  # 74 bp
    long_r = "CTATGCGGCATCAGAGCAGATTGTACTGAGAGTGCACCATATGCGGTGTG" + _rc(GFP[200:220])  # 70 bp
    with client(tmp_path) as c:
        res = ok(c.post(f"{BASE}/tools/thermo", json={"forward": long_f, "reverse": long_r}))
        assert "OLIGO_OVER_60BP_3PRIME_WINDOW_THERMO" in res["evidence"]["warnings"]
        assert res["oligos"]["forward"]["length_bp"] == len(long_f)

        # Wetlab PCR mix & oligo calculator accept >60 bp primers and warn about annealing core Tm
        mix = ok(c.post(f"{BASE}/tools/wetlab/pcr-mix", json={
            "polymerase": "Q5", "forward_primer": long_f, "reverse_primer": long_r, "amplicon_length_bp": 500,
        }))
        assert "LONG_PRIMER_USE_ANNEALING_CORE_TM_IF_TAILED" in mix["warnings"]

        # Multiplex panel check accepts >60 bp primers
        mp = ok(c.post(f"{BASE}/primers/panel/check", json={
            "pairs": [
                {"name": "Long1", "forward": long_f, "reverse": long_r},
                {"name": "Std2", "forward": GFP[300:320], "reverse": _rc(GFP[450:470])},
            ]
        }))
        assert mp["pair_count"] == 2

        # Gibson with long overlap + core producing >60 bp primers succeeds without RuntimeError
        gib = ok(c.post(f"{BASE}/tools/cloning/gibson", json={
            "parts": [{"name": "P1", "sequence": GFP[:200]}, {"name": "P2", "sequence": GFP[200:400]}],
            "circular": True, "overlap_bp": 50, "min_core_bp": 30, "max_core_bp": 42, "target_anneal_tm_c": 72.0,
        }))
        assert any(
            len(p["forward"]["sequence"]) > 60 or len(p["reverse"]["sequence"]) > 60
            for p in gib["parts"]
        )


@pytest.mark.contract
def test_golden_gate_seamless_linear_fidelity_and_recreated_junctions(tmp_path):
    """Golden Gate linear seamless, explicit overhang check, symmetric G:T wobble, and junction site detection."""
    # Symmetric G:T wobble fidelity must be order-independent
    f1 = cloning.evaluate_gg_fidelity(["GGAG", "AATG", "GATG"])
    f2 = cloning.evaluate_gg_fidelity(["GGAG", "GATG", "AATG"])
    assert f1["estimated_assembly_fidelity"] == f2["estimated_assembly_fidelity"]

    with client(tmp_path) as c:
        # Linear seamless assembly must not IndexError and must preserve scarless concatenation
        gg_lin = ok(c.post(f"{BASE}/tools/cloning/golden-gate", json={
            "parts": [
                {"name": "A", "sequence": GFP[:120]},
                {"name": "B", "sequence": GFP[120:240]},
            ],
            "enzyme": "BsaI", "mode": "seamless", "circular": False,
        }))
        assert gg_lin["construct_sequence"] == GFP[:240]
        assert len(gg_lin["overhangs"]) == 3

        # Explicit mismatched overhangs in seamless mode must return 422 SEAMLESS_OVERHANG_MISMATCH
        bad = c.post(f"{BASE}/tools/cloning/golden-gate", json={
            "parts": [{"name": "A", "sequence": GFP[:120]}, {"name": "B", "sequence": GFP[120:240]}],
            "enzyme": "BsaI", "mode": "seamless", "circular": True, "overhangs": ["AAAA", "CCCC"],
        })
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "SEAMLESS_OVERHANG_MISMATCH"

        # Junction recreating BsaI recognition site (GGAG + ACC... = GAGACC) must warn
        p1 = "ACC" + GFP[3:120]
        p2 = GFP[120:240]
        gg_rec = ok(c.post(f"{BASE}/tools/cloning/golden-gate", json={
            "parts": [{"name": "P1", "sequence": p1}, {"name": "P2", "sequence": p2}],
            "enzyme": "BsaI", "mode": "scarred", "circular": True, "overhangs": ["GGAG", "AATG"],
        }))
        assert "JUNCTION_RECREATES_TYPE_IIS_SITE" in gg_rec["warnings"]
        assert len(gg_rec["recreated_junction_sites"]) >= 1


@pytest.mark.contract
def test_codon_optimize_short_peptides_and_inverted_repeats(tmp_path):
    """Short peptides (1-14 aa) must not ZeroDivisionError; inverted repeats extend backward properly."""
    with client(tmp_path) as c:
        for pep in ("M", "MGA", "MASKGEELFTGV", "MASKGEELFTGVVPI"):
            res = ok(c.post(f"{BASE}/tools/codon-optimize", json={
                "protein_sequence": pep, "host": "ecoli", "include_stop": True,
            }))
            assert res["translation_verified"] is True

    arm = "ACGTACGTAGCTAGCTAGCA"  # 20 bp
    seq = "TTTTTT" + arm + "CCCCCCCCCC" + _rc(arm) + "GGGGGG"
    reps = codon_opt.find_repeats(seq, min_direct=15, min_inverted=12)
    inv = [r for r in reps if r["category"] == "inverted_repeat"]
    assert inv and inv[0]["length_bp"] == 20


@pytest.mark.contract
def test_circular_orf_dedup_origin_search_and_pcr_three_prime_exact_zero(tmp_path):
    """Circular ORF dedup when len%3!=0, circular origin-straddling search, and three_prime_exact=0."""
    # len % 3 != 0 circular sequence with nested ATG inside single ORF
    orf_body = "ATG" + "GCT" * 10 + "ATG" + "GAA" * 25 + "TAA"
    circ_seq = orf_body + "CC"  # len % 3 == 2
    assert len(circ_seq) % 3 == 2
    orfs = orfs_restriction.find_orfs_in_sequence(circ_seq, topology="circular", min_aa=20, include_nested=False)
    fwd_orfs = [o for o in orfs["orfs"] if o["strand"] == 1]
    assert len(fwd_orfs) == 1

    # Simulate PCR with three_prime_exact=0 detects a 3'-terminal mismatch
    fwd = GFP[:20]
    fwd_3mm = fwd[:-1] + ("C" if fwd[-1] != "C" else "G")
    rev = _rc(GFP[200:220])
    sim = engines.simulate_pcr(GFP, fwd_3mm, rev, max_mismatches=1, three_prime_exact=0)
    assert len(sim["products"]) == 1 and sim["products"][0]["total_mismatches"] == 1

    # Circular inspect search detects origin-straddling motif on both strands
    with client(tmp_path) as c:
        pid = project(c)
        rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": GFP, "name": "CircGFP", "topology": "circular",
        }), 201)["records"][0]
        motif = GFP[-8:] + GFP[:8]
        ins = ok(c.post(f"{BASE}/sequences/{rec['id']}/inspect", json={
            "revision": 1, "start": 0, "end": len(GFP), "strand": 1, "search": motif,
        }))
        hits = ins["search"]["hits"]
        assert any(h["wraps_origin"] and h["start"] == len(GFP) - 8 and h["end"] == 8 and h["strand"] == 1 for h in hits)


@pytest.mark.contract
def test_circular_primer_design_excluded_probe_and_tailed_multiplex(tmp_path):
    """Circular single-segment near origin, excluded probe region, and tailed saved pairs in multiplex review."""
    with client(tmp_path) as c:
        pid = project(c)
        rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": GFP, "name": "CircGFP", "topology": "circular",
        }), 201)["records"][0]

        # Single-segment target near origin [5, 35) rotates circular template cleanly
        j1 = ok(c.post(f"{BASE}/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": rec["id"], "revision": 1},
            "target": {"strand": 1, "segments": [{"start": 5, "end": 35}]},
            "parameters": {
                "profile": "short-qpcr-v1", "candidate_count": 2,
                "five_prime_tail_forward": "GCGAATTC", "five_prime_tail_reverse": "GCGGATCC",
            },
        }), 202)
        jr1 = _wait_job(c, j1["job_id"])
        assert jr1["state"] == "succeeded"
        cands1 = ok(c.get(f"{BASE}/runs/{jr1['run_id']}/candidates"))["items"]
        assert len(cands1) >= 1

        # Save tailed pair + second pair and verify /primers/panel/review accepts tailed order_sequence (no 409)
        sp1 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs", json={
            "design_run_id": jr1["run_id"], "candidate_id": cands1[0]["id"], "name": "Tailed1",
        }), 201)["saved_pair_id"]
        sp2 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "Pair2", "forward": GFP[300:320], "reverse": _rc(GFP[450:470]),
        }), 201)["saved_pair_id"]
        jm = ok(c.post(f"{BASE}/primers/panel/review", json={
            "project_id": pid, "saved_pair_ids": [sp1, sp2],
        }), 202)
        jrm = _wait_job(c, jm["job_id"])
        assert jrm["state"] == "succeeded", jrm

        # Circular wrap target + excluded segment + TaqMan probe must NOT place probe in excluded segment
        j2 = ok(c.post(f"{BASE}/primers/design", json={
            "project_id": pid,
            "template": {"sequence_id": rec["id"], "revision": 1},
            "target": {"strand": 1, "segments": [{"start": 700, "end": 720}, {"start": 0, "end": 20}]},
            "parameters": {
                "profile": "custom-v1", "product_size_bp": {"min": 80, "max": 280},
                "pick_internal_oligo": True, "candidate_count": 3,
                "excluded_segments": [{"start": 660, "end": 700}],
            },
        }), 202)
        jr2 = _wait_job(c, j2["job_id"])
        assert jr2["state"] == "succeeded"
        cands2 = ok(c.get(f"{BASE}/runs/{jr2['run_id']}/candidates"))["items"]
        assert len(cands2) >= 1
        for cand in cands2:
            for role in ("forward", "reverse", "probe"):
                if not cand.get(role):
                    continue
                s, e = cand[role]["start"], cand[role]["end"]
                overlap = (max(s, 660) < min(e, 700)) if s < e else (max(s, 660) < 700)
                assert not overlap, f"{role} [{s},{e}) violated excluded_segments [660,700)"


@pytest.mark.contract
def test_crispr_circular_reverse_coords_and_spaced_offtargets(tmp_path):
    """Reverse-strand circular CRISPR coordinates stay in [0, n) and spaced 3-mm off-targets are caught."""
    # Ensure circular -1 strand guides near origin never emit negative coordinates
    res = crispr.design_crispr_guides(crispr.CrisprDesignInput(
        sequence=GFP[:200], topology="circular", nuclease="SpCas9", max_candidates=200,
    ))
    assert res["returned_guides"] >= 1
    for g in res["candidates"]:
        assert 0 <= g["spacer_start"] < 200
        assert 0 <= g["spacer_end"] <= 200
        assert 0 <= g["pam_start"] < 200
        assert 0 <= g["pam_end"] <= 200
        assert 0 <= g["cut_position"] < 200

    # Spaced 3-mismatch off-target (no 7-mer exact seed) caught via pigeonhole supplement
    if references.capability()["available"]:
        spacer = "GCTAGCAAAGGAGAAGAACT"
        spaced_ot = "GCTACCAAAGGACAAGAATT"  # 3 evenly spaced mismatches (pos 4, 12, 18 -> longest exact run 6 bp)
        with client(tmp_path) as c:
            pid = project(c)
            tpl = "CCCC" + spacer + "AGG" + "TTTT" + GFP[:60]
            ref_fa = f">target\n{tpl}\n>spaced_ot\nAAAA{spaced_ot}TGGTTTT\n"
            rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
                "format": "raw", "text": tpl, "name": "SpTarget", "topology": "linear",
            }), 201)["records"][0]
            rj = ok(c.post(f"{BASE}/references/custom", json={
                "dataset_id": "spaced-ot-test", "name": "Spaced OT", "format": "fasta", "text": ref_fa,
            }), 202)
            rjr = _wait_job(c, rj["job_id"])
            assert rjr["state"] == "succeeded"
            out = ok(c.post(f"{BASE}/tools/crispr", json={
                "project_id": pid, "sequence_id": rec["id"], "nuclease": "SpCas9",
                "reference_release_id": rjr["reference_release_id"], "max_off_target_mismatches": 3,
            }))
            guide = next(g for g in out["candidates"] if g["spacer"] == spacer)
            hit_subjs = {h["subject"] for h in guide["off_target_screen"]["hits"]}
            assert "spaced_ot" in hit_subjs


@pytest.mark.contract
def test_mutagenesis_and_sanger_reverse_cds_mnv_and_circular_read(tmp_path):
    """Reverse-strand CDS mutagenesis auto-detection, stop_loss, Sanger MNV codon annotation, and circular origin reads."""
    rev_coding = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGAGACCCTTGTTGAATTAGATGGTGATGTTAATTAA"
    top_strand = "AAACCCGGGTTTAAACCCGGGTTT" + _rc(rev_coding) + "AAACCCGGGTTTAAACCCGGGTTT"
    rev_gb = (
        f"LOCUS       RevDomTest               {len(top_strand)} bp    DNA     linear   SYN 27-NOV-2026\n"
        "FEATURES             Location/Qualifiers\n"
        "     CDS             complement(25..93)\n"
        '                     /label="RevDomCDS"\n'
        "ORIGIN\n"
        f"        1 {top_strand.lower()}\n"
        "//\n"
    )
    with client(tmp_path) as c:
        pid = project(c)
        rev_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "genbank", "text": rev_gb,
        }), 201)["records"][0]

        # Mutagenesis on reverse-strand CDS auto-detects strand=-1 and reports A2E
        mut = ok(c.post(f"{BASE}/tools/cloning/mutagenesis", json={
            "project_id": pid, "sequence_id": rev_rec["id"],
            "start": 87, "end": 90, "replacement": "TTC",
        }))
        assert mut["protein_effect"]["consequence"] == "missense"
        assert mut["protein_effect"]["changes"] == ["A2E"]
        assert mut["protein_effect"]["cds_strand"] == -1

        # Stop-loss mutagenesis classification
        mut_sl = ok(c.post(f"{BASE}/tools/cloning/mutagenesis", json={
            "project_id": pid, "sequence_id": rev_rec["id"],
            "start": 26, "end": 27, "replacement": "G",
        }))
        assert mut_sl["protein_effect"]["consequence"] == "stop_loss"

        # Sanger multi-base codon edit (GCT->GAA) merges into one MNV and reports A2E (not A2D)
        mut_read = top_strand[:87] + "TTC" + top_strand[90:]
        asm = ok(c.post(f"{BASE}/quality/sanger/assemble", json={
            "project_id": pid, "sequence_id": rev_rec["id"],
            "reads": [
                {"name": "F1", "read": mut_read, "phred": [40] * len(mut_read)},
                {"name": "R1", "read": _rc(mut_read), "phred": [40] * len(mut_read)},
            ],
        }))
        assert len(asm["variants"]) == 1
        v0 = asm["variants"][0]
        assert v0["reference_span"] == [87, 89]
        assert v0["cds_effects"][0]["amino_acid_changes"] == ["A2E"]

        # Pure UTR insertion right at cds_start does NOT falsely annotate CDS
        utr_ins_effects = sanger._annotate_variant_on_cds(top_strand, 24, 24, "AAA", rev_rec["features"], 1)
        assert utr_ins_effects == []

        # Circular plasmid origin-spanning Sanger read covers full 120 bp across origin
        circ_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": GFP, "name": "CircGFP", "topology": "circular",
        }), 201)["records"][0]
        origin_read = GFP[660:720] + GFP[0:60]
        asm_c = ok(c.post(f"{BASE}/quality/sanger/assemble", json={
            "project_id": pid, "sequence_id": circ_rec["id"],
            "reads": [{"name": "Orig1", "read": origin_read, "phred": [40] * len(origin_read)}],
        }))
        cov = asm_c["coverage_summary"]
        assert cov["single_strand_bp"] + cov["bidirectional_2x_plus_bp"] == 120
        assert asm_c["reads"][0]["wraps_origin"] is True


@pytest.mark.contract
def test_wetlab_csv_injection_and_ui_bilingual_selector(tmp_path):
    """Wetlab CSV export neutralizes leading-whitespace formula payloads; Web UI ships ZH/EN switcher."""
    res = wetlab.calculate_oligo_resuspension(wetlab.OligoCalcInput(
        oligos=[
            wetlab.OligoEntry(name=" =CMD|'/C calc'!A0", sequence=GFP[:20], yield_nmol=25),
            wetlab.OligoEntry(name=" ＝SUM(A1)", sequence=GFP[20:40], yield_nmol=25),
        ],
    ))
    for line in res["order_sheet"].splitlines()[1:]:
        assert line.split(",")[0].strip('"').startswith("'")

    with client(tmp_path, False) as c:
        ui = c.get("/ui", headers={"Authorization": ""})
        assert ui.status_code == 200
        assert 'id="lang"' in ui.text and "English" in ui.text and "会话令牌" in ui.text
        js = c.get("/ui/main.js", headers={"Authorization": ""})
        assert js.status_code == 200 and "openmollab.lang" in js.text


@pytest.mark.contract
def test_rdml_inspect_filters_controls_and_excel_preview_header_window(tmp_path):
    """RDML inspect excludes controls/excluded samples; Excel preview anchors on header_row > 15 and rejects <= 0."""
    rdml_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><rdml xmlns="http://www.rdml.org" version="1.2">'
        '<sample id="AAA_NTC"><type>ntc</type></sample>'
        '<sample id="AAA_STD"><type>std</type></sample>'
        '<sample id="AAA_Excl"><type>unkn</type></sample>'
        '<sample id="Ctrl"><type>unkn</type></sample>'
        '<sample id="Treat"><type>unkn</type></sample>'
        '<target id="GOI"><type>toi</type></target><target id="REF"><type>ref</type></target>'
        '<experiment id="e1"><run id="r1">'
        '<react id="A1"><sample id="AAA_NTC"/><data><tar id="GOI"/><cq>-1</cq></data></react>'
        '<react id="A2"><sample id="AAA_STD"/><data><tar id="GOI"/><cq>18.0</cq></data></react>'
        '<react id="A3"><sample id="AAA_Excl"/><data><tar id="GOI"/><excl>bad</excl><cq>39.0</cq></data></react>'
        '<react id="B1"><sample id="Ctrl"/><data><tar id="GOI"/><cq>22.0</cq></data><data><tar id="REF"/><cq>18.0</cq></data></react>'
        '<react id="B2"><sample id="Treat"/><data><tar id="GOI"/><cq>20.0</cq></data><data><tar id="REF"/><cq>18.1</cq></data></react>'
        "</run></experiment></rdml>"
    )
    rbuf = io.BytesIO()
    with zipfile.ZipFile(rbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rdml_data.xml", rdml_xml)
    rdml_bytes = rbuf.getvalue()
    inspected = lab_instruments.inspect_rdml(rdml_bytes)
    run0 = inspected["experiments"][0]["runs"][0]
    assert run0["samples"] == ["Ctrl", "Treat"]
    assert "AAA_NTC" in run0["control_samples"]
    conv = lab_instruments.convert_rdml(
        rdml_bytes, experiment="e1", run="r1", reference_assay="REF", calibrator_sample_id=run0["samples"][0],
    )
    assert len(conv["measurement"]["wells"]) >= 4

    # QuantStudio-like .xlsx with 20 metadata rows above header row 21
    rows = [[f"Meta {i}", f"V{i}"] for i in range(1, 21)]
    rows.append(["Well", "Sample", "Target", "Cq"])
    rows.append(["A1", "Ctrl", "GOI", 22.0])
    xbuf = io.BytesIO()
    with zipfile.ZipFile(xbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        rxml = []
        for rno, row in enumerate(rows, start=1):
            cells = []
            for cidx, val in enumerate(row):
                ref = f"{chr(ord('A') + cidx)}{rno}"
                if isinstance(val, (int, float)):
                    cells.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>')
            rxml.append(f'<row r="{rno}">{"".join(cells)}</row>')
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(rxml)}</sheetData></worksheet>',
        )
    xlsx_bytes = xbuf.getvalue()
    prev = lab_excel.preview_qpcr_xlsx(xlsx_bytes, sheet="Results", header_row=21)
    row_nums = [r["row_number"] for r in prev["rows"]]
    assert 21 in row_nums and 22 in row_nums

    with client(tmp_path) as c:
        bad0 = c.post(
            f"{BASE}/conversions/excel-preview",
            files={"file": ("qs21.xlsx", xlsx_bytes, "application/octet-stream")},
            data={"header_row": "0"},
        )
        assert bad0.status_code == 422


@pytest.mark.contract
def test_sanger_circular_single_read_conflict_reads_and_multisegment_cds(tmp_path):
    """Single-read circular align, 50/50 conflict supporting_reads, and multi-segment CDS in Sanger & mutagenesis."""
    with client(tmp_path) as c:
        pid = project(c)
        circ_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": GFP[:300], "name": "Circ300", "topology": "circular",
        }), 201)["records"][0]
        # Single-read align across circular origin with SNP at pos 0
        mut_b0 = "G" if GFP[0] != "G" else "T"
        origin_snp = GFP[240:300] + mut_b0 + GFP[1:60]
        aln = ok(c.post(f"{BASE}/quality/sanger/align", json={
            "project_id": pid, "sequence_id": circ_rec["id"], "revision": 1, "read": origin_snp,
        }))
        assert aln["status"] == "aligned"
        assert aln["alignment"]["wraps_origin"] is True
        assert aln["alignment"]["read_coverage_fraction"] >= 0.95
        assert any(d["reference_span"] == [0, 1] for d in aln["alignment"]["differences"])

        # 50/50 heterozygous conflict lists BOTH conflicting reads
        r1 = GFP[:80]
        r2 = GFP[:20] + ("G" if GFP[20] != "G" else "T") + GFP[21:80]
        het = ok(c.post(f"{BASE}/quality/sanger/assemble", json={
            "project_id": pid, "sequence_id": circ_rec["id"], "revision": 1,
            "reads": [{"name": "R1", "read": r1, "phred": [35] * 80}, {"name": "R2", "read": r2, "phred": [35] * 80}],
        }))
        conflict = next(v for v in het["variants"] if v["reference_span"] == [20, 21])
        assert conflict["kind"] == "ambiguous_conflict"
        assert set(conflict["supporting_reads"]) == {"R1", "R2"}

        # Multi-exon reverse CDS complement(join(13..42,61..90)): mutagenesis + Sanger + CompoundLocation save
        ex1 = "ATGGCTAGCAAAGGAGAAGAACTTTTCACT"
        ex2 = "GGAGTTGTCCCAATTCTTGTTGAATTATAA"
        ref_cj = "CCCCCCCCCCCC" + _rc(ex2) + "TTTTTTTTTTTTTTTTTT" + _rc(ex1) + "GGGGGGGGGGGGGGGGGGGGGGGGGGGGGG"
        gb_cj = (
            "LOCUS       CompJoin                 120 bp    DNA     linear   SYN 27-NOV-2026\n"
            "FEATURES             Location/Qualifiers\n"
            "     CDS             complement(join(13..42,61..90))\n"
            '                     /gene="REVEXON"\n'
            "ORIGIN\n"
            f"        1 {ref_cj.lower()}\n"
            "//\n"
        )
        cj_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "genbank", "text": gb_cj,
        }), 201)["records"][0]
        mut_cj = ok(c.post(f"{BASE}/tools/cloning/mutagenesis", json={
            "project_id": pid, "sequence_id": cj_rec["id"], "start": 84, "end": 87, "replacement": _rc("GAG"),
            "save_to_project_id": pid, "construct_name": "CompJoin_A2E",
        }))
        assert mut_cj["protein_effect"]["changes"] == ["A2E"]
        cds_saved = [f for f in mut_cj["saved_sequence"]["features"] if f["type"] == "CDS"]
        assert len(cds_saved) == 1 and len(cds_saved[0]["segments"]) == 2

        asm_ex2 = ok(c.post(f"{BASE}/quality/sanger/assemble", json={
            "project_id": pid, "sequence_id": cj_rec["id"], "revision": 1,
            "reads": [{"name": "R_ex2", "read": ref_cj[:36] + _rc("GAT") + ref_cj[39:], "phred": [35] * len(ref_cj)}],
        }))
        assert any("V12D" in e["amino_acid_changes"] for v in asm_ex2["variants"] for e in v["cds_effects"])


@pytest.mark.contract
def test_msa_divergent_primers_taqman_csv_and_160bp_custom_pair(tmp_path):
    """MSA divergent sequences return 0 candidates cleanly; primer-pairs CSV includes TaqMan probe; custom pairs allow 160 bp."""
    div = msa.design_conserved_primers(msa.MSAPrimerInput(sequences=[
        {"name": "D1", "sequence": "A" * 60},
        {"name": "D2", "sequence": "C" * 60},
        {"name": "D3", "sequence": "G" * 60},
    ]))
    assert div["design"]["candidates"] == []
    assert "INSUFFICIENT_CONSERVED_BASES" in div["design"]["warnings"]

    with client(tmp_path) as c:
        pid = project(c)
        long_oligo = "ACGT" * 40  # 160 bp
        probe_seq = GFP[100:124]
        cp = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "Custom160Taq", "forward": long_oligo, "reverse": _rc(GFP[200:220]), "probe": probe_seq,
        }), 201)
        assert cp["forward_sequence"] == long_oligo
        csv_res = c.get(f"{BASE}/projects/{pid}/primer-pairs/export.csv")
        assert csv_res.status_code == 200
        assert "probe" in csv_res.text and probe_seq in csv_res.text


@pytest.mark.contract
def test_archived_project_write_protection_and_blast_offline_env(tmp_path):
    """Archived projects reject all mutating endpoints with 409; subprocess runner enforces BLAST_USAGE_REPORT=false."""
    # Verify processes.execute injects BLAST_USAGE_REPORT=false by default
    val = processes.execute([sys.executable, "-c", "import os; print(os.environ.get('BLAST_USAGE_REPORT', ''))"]).strip()
    assert val == "false"

    with client(tmp_path) as c:
        pid = project(c)
        rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": GFP, "name": "GFP1",
        }), 201)["records"][0]
        p1 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "P1", "forward": GFP[:20], "reverse": _rc(GFP[200:220]), "sequence_id": rec["id"],
        }), 201)
        p2 = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={
            "name": "P2", "forward": GFP[300:320], "reverse": _rc(GFP[460:480]), "sequence_id": rec["id"],
        }), 201)

        proj = ok(c.get(f"{BASE}/projects/{pid}"))
        arc = ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": proj["revision"], "archived": True}))
        assert arc["archived"] is True

        assert c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "text": GFP, "name": "S2"}).status_code == 409
        assert c.patch(f"{BASE}/sequences/{rec['id']}", json={"expected_revision": 1, "name": "Nope"}).status_code == 409
        assert c.post(f"{BASE}/projects/{pid}/primer-pairs/custom", json={"name": "P3", "forward": GFP[:20], "reverse": _rc(GFP[200:220])}).status_code == 409
        assert c.post(f"{BASE}/projects/{pid}/validations", json={"saved_pair_id": p1["id"], "batch": "B1", "method": "PCR", "date": "2026-11-27", "status": "passed"}).status_code == 409
        assert c.post(f"{BASE}/projects/{pid}/reports", json={"saved_pair_id": p1["id"]}).status_code == 409
        assert c.post(f"{BASE}/primers/panel/review", json={"project_id": pid, "saved_pair_ids": [p1["id"], p2["id"]]}).status_code == 409
        assert c.post(f"{BASE}/tools/codon-optimize", json={"protein_sequence": "MASKGEELFT*", "host": "ecoli", "save_to_project_id": pid}).status_code == 409

        # Unarchive restores write access
        ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": arc["revision"], "archived": False}))
        assert c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "text": GFP, "name": "RestoredSeq"}).status_code == 201
