"""Comprehensive Milestone M1 regression tests:
1. Interactive feature CRUD (immutable revisions + archived guard) & offline plasmid auto-annotation.
2. Traditional double-digest restriction-ligation cloning (MCS auto-screen, 5' clamps, in-frame check & auto-fix, self-ligation/reverse-orientation risks).
3. Cross-software formats: SnapGene (.dna) binary, EMBL, and GFF3 import/export & malformed boundaries.
4. Biopython ProtParam protein biophysics & virtual SDS-PAGE Rf on ORFs and arbitrary proteins/CDS.
5. End-to-end CLI (openmollab.design_cli) and MCP (openmollab.mcp_server) parity.
"""
from __future__ import annotations

import argparse
import base64
import struct

from fastapi.testclient import TestClient

from openmollab import annotations, design_cli, mcp_server
from openmollab.app import create_app
from openmollab.bio import reverse_complement

TOKEN = "m1-test-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Host": "127.0.0.1:8000"}


def _make_client(tmp_path):
    app = create_app(tmp_path / "data", TOKEN, start_worker=False)
    return TestClient(app)


def _create_project(client: TestClient, name: str = "M1Project") -> dict:
    r = client.post("/api/v1/projects", headers=HEADERS, json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _import_seq(client: TestClient, pid: str, dna: str, *, name: str = "seq1", topology: str = "linear") -> dict:
    r = client.post(
        f"/api/v1/projects/{pid}/sequences/import",
        headers=HEADERS,
        json={"format": "raw", "text": dna, "name": name, "topology": topology},
    )
    assert r.status_code == 201, r.text
    return r.json()["records"][0]


def _build_snapgene_dna(
    dna: str,
    *,
    circular: bool = True,
    features_xml: str | None = None,
    notes_xml: str | None = None,
    doc_type: int = 1,
) -> bytes:
    """Build a valid binary SnapGene .dna buffer matching the TLV specification."""
    cookie_payload = b"SnapGene" + struct.pack(">HHH", doc_type, 14, 15)
    packets = [struct.pack(">BI", 0x09, len(cookie_payload)) + cookie_payload]
    dna_flags = bytes([0x01 if circular else 0x00]) + dna.encode("ascii")
    packets.append(struct.pack(">BI", 0x00, len(dna_flags)) + dna_flags)
    if features_xml is not None:
        fb = features_xml.encode("utf-8")
        packets.append(struct.pack(">BI", 0x0A, len(fb)) + fb)
    if notes_xml is not None:
        nb = notes_xml.encode("utf-8")
        packets.append(struct.pack(">BI", 0x06, len(nb)) + nb)
    return b"".join(packets)


# ---------------------------------------------------------------------------
# 1. Interactive Feature CRUD + Plasmid Auto-Annotation
# ---------------------------------------------------------------------------

def test_feature_crud_immutable_revisions_and_archived_guard(tmp_path):
    with _make_client(tmp_path) as client:
        proj = _create_project(client, "FeatureCRUD")
        dna = "ATG" + "GCT" * 60 + "TAA" + "ACGT" * 20
        seq = _import_seq(client, proj["id"], dna, name="TestPlasmid", topology="circular")
        sid = seq["id"]
        assert seq["revision"] == 1
        assert seq["features"] == []

        # Create feature -> rev 2
        f1 = {
            "type": "CDS",
            "segments": [{"start": 0, "end": 186, "strand": 1}],
            "qualifiers": {"label": ["TargetORF"], "note": ["Initial annotation"]},
        }
        r_add = client.post(
            f"/api/v1/sequences/{sid}/features",
            headers=HEADERS,
            json={"expected_revision": 1, "feature": f1},
        )
        assert r_add.status_code == 201, r_add.text
        rev2 = r_add.json()
        assert rev2["revision"] == 2
        assert len(rev2["features"]) == 1
        assert rev2["features"][0]["qualifiers"]["label"] == ["TargetORF"]

        # Stale expected_revision -> 409 REVISION_CONFLICT
        r_conflict = client.post(
            f"/api/v1/sequences/{sid}/features",
            headers=HEADERS,
            json={"expected_revision": 1, "feature": f1},
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "REVISION_CONFLICT"

        # Update feature 0 -> rev 3
        f1_upd = {
            "type": "CDS",
            "segments": [{"start": 0, "end": 186, "strand": 1}],
            "qualifiers": {"label": ["TargetORF_Renamed"]},
        }
        r_upd = client.patch(
            f"/api/v1/sequences/{sid}/features/0",
            headers=HEADERS,
            json={"expected_revision": 2, "feature": f1_upd},
        )
        assert r_upd.status_code == 200, r_upd.text
        rev3 = r_upd.json()
        assert rev3["revision"] == 3
        assert rev3["features"][0]["qualifiers"]["label"] == ["TargetORF_Renamed"]

        # Delete feature 0 -> rev 4
        r_del = client.delete(
            f"/api/v1/sequences/{sid}/features/0?expected_revision=3",
            headers=HEADERS,
        )
        assert r_del.status_code == 200, r_del.text
        rev4 = r_del.json()
        assert rev4["revision"] == 4
        assert rev4["features"] == []

        # Verify immutability: rev 1, 2, 3 remain intact
        assert client.get(f"/api/v1/sequences/{sid}?revision=1", headers=HEADERS).json()["features"] == []
        assert client.get(f"/api/v1/sequences/{sid}?revision=2", headers=HEADERS).json()["features"][0]["qualifiers"]["label"] == ["TargetORF"]
        assert client.get(f"/api/v1/sequences/{sid}?revision=3", headers=HEADERS).json()["features"][0]["qualifiers"]["label"] == ["TargetORF_Renamed"]

        # Archive project -> every mutating feature/auto-annotate/GFF3 route must return 409 PROJECT_ARCHIVED
        r_arch = client.patch(
            f"/api/v1/projects/{proj['id']}",
            headers=HEADERS,
            json={"expected_revision": 1, "archived": True},
        )
        assert r_arch.status_code == 200
        for resp in (
            client.post(f"/api/v1/sequences/{sid}/features", headers=HEADERS, json={"expected_revision": 4, "feature": f1}),
            client.post(f"/api/v1/sequences/{sid}/features/auto-annotate", headers=HEADERS, json={"apply": True, "expected_revision": 4}),
            client.post(
                f"/api/v1/sequences/{sid}/features/import-gff3",
                headers=HEADERS,
                json={"expected_revision": 4, "text": "##gff-version 3\nseq1\tsrc\tCDS\t1\t90\t.\t+\t0\tName=X\n"},
            ),
        ):
            assert resp.status_code == 409, resp.text
            assert resp.json()["error"]["code"] == "PROJECT_ARCHIVED"


def test_plasmid_auto_annotate_linear_and_circular_origin_wrap_with_point_mutation(tmp_path):
    lib = annotations.load_plasmid_feature_library()
    by_id = {f["id"]: f["sequence"] for f in lib["features"]}
    assert len(by_id) >= 30

    # Construct a realistic circular plasmid with:
    # - pUC ori split across the circular origin (last 120 bp at start, remainder at end!)
    # - T7 promoter + 6xHis + sfGFP on forward strand
    # - AmpR on reverse strand with a 1-bp point mutation (99.9% identity)
    # - T7 terminator on forward strand
    ori = by_id["ori_puc_cole1"]
    ampr = by_id["res_ampr"]
    # Introduce 2 single-base substitutions in AmpR to verify approximate seed-anchored detection
    mut_ampr = ampr[:200] + ("A" if ampr[200] != "A" else "T") + ampr[201:500] + ("G" if ampr[500] != "G" else "C") + ampr[501:]
    spacer = "ACGTTGCAACGTACGTACGTTGCA"
    plasmid = (
        ori[-120:]
        + spacer
        + by_id["prom_t7"]
        + "AAGGAGATATACC"
        + by_id["tag_his6_cac"]
        + by_id["rep_sfgfp"]
        + spacer
        + by_id["term_t7"]
        + spacer
        + reverse_complement(mut_ampr)
        + spacer
        + ori[:-120]
    )

    with _make_client(tmp_path) as client:
        r_lib = client.get("/api/v1/tools/plasmid-features", headers=HEADERS)
        assert r_lib.status_code == 200
        assert r_lib.json()["feature_count"] >= 30

        proj = _create_project(client, "AutoAnnot")
        seq = _import_seq(client, proj["id"], plasmid, name="pTestGFP", topology="circular")
        sid = seq["id"]

        # Preview first (apply=False) -> no revision bump
        r_prev = client.post(
            f"/api/v1/sequences/{sid}/features/auto-annotate",
            headers=HEADERS,
            json={"apply": False, "min_identity": 0.92},
        )
        assert r_prev.status_code == 200, r_prev.text
        prev = r_prev.json()
        assert prev["applied"] is False
        assert prev["revision"] == 1
        matched_ids = {m["library_id"]: m for m in prev["matches"]}
        assert "ori_puc_cole1" in matched_ids
        assert matched_ids["ori_puc_cole1"]["wraps_origin"] is True
        assert "prom_t7" in matched_ids
        assert "tag_his6_cac" in matched_ids
        assert "rep_sfgfp" in matched_ids
        assert "term_t7" in matched_ids
        assert "res_ampr" in matched_ids
        assert matched_ids["res_ampr"]["strand"] == -1
        assert 0.99 <= matched_ids["res_ampr"]["identity"] < 1.0

        # Apply -> creates revision 2 with all matched features
        r_apply = client.post(
            f"/api/v1/sequences/{sid}/features/auto-annotate",
            headers=HEADERS,
            json={"apply": True, "expected_revision": 1, "min_identity": 0.92},
        )
        assert r_apply.status_code == 200, r_apply.text
        applied = r_apply.json()
        assert applied["applied"] is True
        assert applied["revision"] == 2
        assert applied["added_feature_count"] >= 6

        # Re-applying with skip_overlapping adds 0 duplicate features and does not bump revision
        r_again = client.post(
            f"/api/v1/sequences/{sid}/features/auto-annotate",
            headers=HEADERS,
            json={"apply": True, "expected_revision": 2, "merge_mode": "skip_overlapping"},
        )
        assert r_again.status_code == 200
        assert r_again.json()["added_feature_count"] == 0
        assert r_again.json()["revision"] == 2

        # Direct standalone tool endpoint
        r_tool = client.post(
            "/api/v1/tools/auto-annotate",
            headers=HEADERS,
            json={"sequence": plasmid, "topology": "linear"},
        )
        assert r_tool.status_code == 200
        # Linear topology cannot match the origin-wrapping ori, but matches sfGFP, T7, AmpR
        lin_ids = {m["library_id"] for m in r_tool.json()["matches"]}
        assert "ori_puc_cole1" not in lin_ids
        assert {"prom_t7", "rep_sfgfp", "res_ampr"} <= lin_ids


# ---------------------------------------------------------------------------
# 2. Traditional Double-Digest Restriction-Ligation Cloning
# ---------------------------------------------------------------------------

def test_restriction_ligation_auto_screen_inframe_and_risk_detection(tmp_path):
    # Vector with upstream N-terminal His-tag CDS starting at index 30, followed by MCS containing
    # EcoRI (GAATTC), HindIII (AAGCTT), BamHI (GGATCC), BglII (AGATCT), EcoRV (GATATC), SmaI (CCCGGG), XbaI (TCTAGA), XhoI (CTCGAG).
    # Upstream 30 bp flank + 18 bp CDS (6 codons = 18 bp) -> offset 48 (48 - 30 = 18, frame 0)
    # Place EcoRI at offset 49 (1 bp out of frame -> frameshift!) so we can verify both frameshift detection and auto_fix_frame.
    up_flank = "GCTAGCTGCAATGCGTTAGCAATGCTAGCT"  # 30 bp (no EcoRI/BamHI/HindIII/XhoI/BglII/EcoRV/SmaI/XbaI)
    his_cds = "ATGCACCACCACCACCAC"  # 18 bp (6 codons, starts at 30)
    mcs = (
        "C"         # 1 bp -> EcoRI starts at 49, ends at 55 (dist from 30 = 25, %3 == 1 -> frameshift!)
        "GAATTC"    # EcoRI (5' AATT)
        "ATGCA"
        "AAGCTT"    # HindIII (will be placed inside insert so auto-screen MUST reject HindIII)
        "TGCTA"
        "GGATCC"    # BamHI (5' GATC)
        "CGATC"
        "AGATCT"    # BglII (5' GATC -> compatible with BamHI!)
        "TGCAT"
        "GATATC"    # EcoRV (blunt)
        "ACGTG"
        "CCCGGG"    # SmaI (blunt)
        "GTCAT"
        "TCTAGA"    # XbaI (contains TAG in frame 2)
        "CAGTC"
        "CTCGAG"    # XhoI (5' TCGA)
    )
    backbone = "GCATGCCGTACGTTAGCTAACGTTCGATGCATGCTAGCATCGTTACGTAACGTTAGCTGCAT" * 4
    vector_seq = up_flank + his_cds + mcs + backbone

    # Insert ORF carrying an internal HindIII site (AAGCTT -> Lys-Leu)
    insert_seq = (
        "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTT"
        "AAGCTTGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGT"
        "GAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTTAA"
    )

    with _make_client(tmp_path) as client:
        proj = _create_project(client, "RestrictionCloning")

        # (A) Auto-screen compatible enzyme pair (must reject HindIII since it cuts insert!)
        r_auto = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "circular": True,
                "save_to_project_id": proj["id"],
            },
        )
        assert r_auto.status_code == 200, r_auto.text
        auto = r_auto.json()
        assert auto["selection_mode"] == "auto_screened"
        assert auto["directional"] is True
        assert auto["self_ligation_risk"] == "low"
        assert auto["enzyme_5p"]["enzyme"] != "HindIII"
        assert auto["enzyme_3p"]["enzyme"] != "HindIII"
        assert len(auto["primers"]["forward"]["protective_clamp"]) >= 6
        assert auto["primers"]["forward"]["restriction_site"] in auto["primers"]["forward"]["sequence"]
        assert auto["saved_sequence"]["topology"] == "circular"
        # Verify insert is literally present at reported interval in construct
        iv = auto["insert_interval_in_construct"]
        assert auto["construct_sequence"][iv["start"]:iv["end"]] == insert_seq

        # (B) Explicit EcoRI + BamHI with vector CDS -> frameshift detected, then repaired with auto_fix_frame=True
        r_fs = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "enzyme_5p": "EcoRI",
                "enzyme_3p": "BamHI",
                "vector_cds_start": 30,
                "vector_cds_end": 48,
                "auto_fix_frame": False,
            },
        )
        assert r_fs.status_code == 200, r_fs.text
        fs = r_fs.json()
        assert fs["frame_check"]["checked"] is True
        assert fs["frame_check"]["in_frame"] is False
        assert fs["frame_check"]["recommended_spacer_bp"] == 2
        assert "FRAMESHIFT_DETECTED_BETWEEN_VECTOR_CDS_AND_INSERT" in fs["warnings"]

        r_fix = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "enzyme_5p": "EcoRI",
                "enzyme_3p": "BamHI",
                "vector_cds_start": 30,
                "vector_cds_end": 48,
                "auto_fix_frame": True,
            },
        )
        assert r_fix.status_code == 200, r_fix.text
        fixed = r_fix.json()
        assert fixed["frame_check"]["in_frame"] is True
        assert fixed["frame_check"]["auto_fixed"] is True
        assert fixed["frame_check"]["premature_stop_in_junction"] is False
        assert len(fixed["primers"]["forward"]["frame_spacer"]) == 2
        assert "FRAMESHIFT_DETECTED_BETWEEN_VECTOR_CDS_AND_INSERT" not in fixed["warnings"]

        # (C) Single-enzyme cloning (EcoRI + EcoRI) -> high self-ligation & reverse-orientation risk
        r_single = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "enzyme_5p": "EcoRI",
                "enzyme_3p": "EcoRI",
            },
        )
        assert r_single.status_code == 200, r_single.text
        single = r_single.json()
        assert single["directional"] is False
        assert single["self_ligation_risk"] == "high"
        assert "SINGLE_ENZYME_REVERSE_ORIENTATION_AND_SELF_LIGATION_RISK" in single["warnings"]
        # Both EcoRI flanking sites reconstituted around insert
        assert single["construct_sequence"].count("GAATTC") == 2

        # (D) Compatible cohesive ends (BamHI + BglII, both 5' GATC) -> self-ligation & orientation risk
        r_compat = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "enzyme_5p": "BamHI",
                "enzyme_3p": "BglII",
            },
        )
        assert r_compat.status_code == 200
        compat = r_compat.json()
        assert compat["directional"] is False
        assert "COMPATIBLE_COHESIVE_ENDS_SELF_LIGATION_AND_REVERSE_ORIENTATION_RISK" in compat["warnings"]

        # (E) Double blunt-end cloning (EcoRV + SmaI) -> non-directional self-ligation risk
        r_blunt = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "enzyme_5p": "EcoRV",
                "enzyme_3p": "SmaI",
            },
        )
        assert r_blunt.status_code == 200
        assert "BLUNT_END_NON_DIRECTIONAL_AND_SELF_LIGATION_RISK" in r_blunt.json()["warnings"]

        # (F) Linear vector rejects inverted enzyme order (XhoI upstream of EcoRI)
        r_lin_bad = client.post(
            "/api/v1/tools/cloning/restriction-ligation",
            headers=HEADERS,
            json={
                "vector": {"name": "pVecMCS", "sequence": vector_seq},
                "insert": {"name": "sfGFP_frag", "sequence": insert_seq},
                "circular": False,
                "enzyme_5p": "XhoI",
                "enzyme_3p": "EcoRI",
            },
        )
        assert r_lin_bad.status_code == 422
        assert r_lin_bad.json()["error"]["code"] == "INVALID_ENZYME_ORDER"


# ---------------------------------------------------------------------------
# 3. Cross-Software Formats: SnapGene (.dna), EMBL, and GFF3
# ---------------------------------------------------------------------------

def test_snapgene_dna_import_export_original_and_malformed_boundaries(tmp_path):
    dna = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCTAACG"
    assert len(dna) == 200
    features_xml = """<Features>
      <Feature name="GFP_Part" type="CDS" directionality="1">
        <Segment range="1-120"/>
        <Q name="note"><V text="Reporter fragment"/></Q>
      </Feature>
      <Feature name="RevTag" type="misc_feature" directionality="2">
        <Segment range="130-165"/>
      </Feature>
      <Feature name="WrapOri" type="rep_origin" directionality="1">
        <Segment range="185-15"/>
      </Feature>
    </Features>"""
    notes_xml = "<Notes><CustomMapLabel>pSnapDemo</CustomMapLabel><Description>Synthetic SnapGene circular test</Description></Notes>"
    raw_dna_file = _build_snapgene_dna(dna, circular=True, features_xml=features_xml, notes_xml=notes_xml)

    with _make_client(tmp_path) as client:
        proj = _create_project(client, "SnapGeneProj")

        # 1. Multipart binary upload
        r_mp = client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            data={"format": "snapgene"},
            files={"file": ("pSnapDemo.dna", raw_dna_file, "application/octet-stream")},
        )
        assert r_mp.status_code == 201, r_mp.text
        rec = r_mp.json()["records"][0]
        assert rec["name"] == "pSnapDemo"
        assert rec["topology"] == "circular"
        assert rec["sequence"] == dna
        assert rec["source"]["format"] == "snapgene"
        assert rec["source"]["description"] == "Synthetic SnapGene circular test"
        assert len(rec["features"]) == 3
        assert rec["features"][0]["segments"] == [
            {"start": 0, "end": 120, "strand": 1, "start_bound": "exact", "end_bound": "exact", "ref": None}
        ]
        assert rec["features"][1]["segments"][0]["strand"] == -1
        # Origin-wrapping SnapGene segment 185-15 splits into [184, 200) + [0, 15) with join
        assert rec["features"][2]["operator"] == "join"
        assert [(s["start"], s["end"]) for s in rec["features"][2]["segments"]] == [(184, 200), (0, 15)]

        # Original export returns exact byte-for-byte SnapGene .dna binary!
        r_orig = client.get(f"/api/v1/sequences/{rec['id']}/export?format=original", headers=HEADERS)
        assert r_orig.status_code == 200
        assert r_orig.content == raw_dna_file
        assert ".dna" in r_orig.headers["content-disposition"]

        # 2. JSON base64_data upload (linear SnapGene file)
        lin_dna_file = _build_snapgene_dna(dna, circular=False)
        r_b64 = client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            json={"format": "snapgene", "base64_data": base64.b64encode(lin_dna_file).decode("ascii"), "name": "LinearSnap"},
        )
        assert r_b64.status_code == 201, r_b64.text
        assert r_b64.json()["records"][0]["topology"] == "linear"

        # 3. Malformed SnapGene boundary tests
        bad_payloads = [
            b"short",  # truncated header
            struct.pack(">BI", 0x09, 14) + b"NotSnapG" + struct.pack(">HHH", 1, 14, 15),  # bad magic
            _build_snapgene_dna(dna, doc_type=2),  # protein doc type instead of DNA
            _build_snapgene_dna(dna, circular=False, features_xml='<Features><Feature name="Wrap" type="CDS"><Segment range="190-10"/></Feature></Features>'),  # wrap on linear
            _build_snapgene_dna(dna, features_xml='<!DOCTYPE foo [<!ENTITY xxe "bad">]><Features/>'),  # XXE injection
            raw_dna_file[:19] + struct.pack(">BI", 0x00, 999999) + b"\x00ACGT",  # packet length overflow
            struct.pack(">BI", 0x09, 14) + b"SnapGene" + struct.pack(">HHH", 1, 14, 15),  # missing DNA packet
        ]
        for bad in bad_payloads:
            r_bad = client.post(
                f"/api/v1/projects/{proj['id']}/sequences/import",
                headers=HEADERS,
                data={"format": "snapgene"},
                files={"file": ("bad.dna", bad, "application/octet-stream")},
            )
            assert r_bad.status_code == 422, f"Expected 422 for malformed .dna, got {r_bad.status_code}: {r_bad.text}"

        # Size limit > 4 MB -> 413 IMPORT_TOO_LARGE
        oversized = b"\x09" + b"\x00" * (4_000_050)
        r_big = client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            data={"format": "snapgene"},
            files={"file": ("huge.dna", oversized, "application/octet-stream")},
        )
        assert r_big.status_code == 413


def test_embl_and_gff3_roundtrip_overlay_and_boundaries(tmp_path):
    dna = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCTAACG"
    with _make_client(tmp_path) as client:
        proj = _create_project(client, "EMBLandGFF3")
        seq = _import_seq(client, proj["id"], dna, name="pRoundtrip", topology="circular")
        sid = seq["id"]

        # Add a CDS and a >15-char feature type (replication_origin) to verify GenBank/EMBL safe key handling + GFF3 exact fidelity
        r_f1 = client.post(
            f"/api/v1/sequences/{sid}/features",
            headers=HEADERS,
            json={
                "expected_revision": 1,
                "feature": {
                    "type": "CDS",
                    "segments": [{"start": 0, "end": 198, "strand": 1}],
                    "qualifiers": {"label": ["DemoGFP"], "note": ["Green;fluorescent=100%"]},
                },
            },
        )
        assert r_f1.status_code == 201
        r_f2 = client.post(
            f"/api/v1/sequences/{sid}/features",
            headers=HEADERS,
            json={
                "expected_revision": 2,
                "feature": {
                    "type": "replication_origin",
                    "segments": [{"start": 180, "end": 200, "strand": 1}, {"start": 0, "end": 12, "strand": 1}],
                    "operator": "join",
                    "qualifiers": {"label": ["WrapOrigin"]},
                },
            },
        )
        assert r_f2.status_code == 201

        # 1. EMBL export -> re-import roundtrip
        r_embl_exp = client.get(f"/api/v1/sequences/{sid}/export?format=embl", headers=HEADERS)
        assert r_embl_exp.status_code == 200, r_embl_exp.text
        embl_text = r_embl_exp.content.decode("utf-8")
        assert embl_text.startswith("ID   ")
        assert "circular" in embl_text.splitlines()[0]
        assert embl_text.rstrip().endswith("//")

        r_embl_imp = client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            json={"format": "embl", "text": embl_text, "name": "ReimportedEMBL"},
        )
        assert r_embl_imp.status_code == 201, r_embl_imp.text
        embl_rec = r_embl_imp.json()["records"][0]
        assert embl_rec["sequence"] == dna
        assert embl_rec["topology"] == "circular"
        assert embl_rec["source"]["format"] == "embl"
        assert len(embl_rec["features"]) == 2
        assert client.get(f"/api/v1/sequences/{embl_rec['id']}/export?format=original", headers=HEADERS).content.decode("utf-8") == embl_text

        # Malformed EMBL rejected
        assert client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            json={"format": "embl", "text": "ID   broken\nSQ   Sequence\n     atgc\n"},
        ).status_code == 422

        # 2. GFF3 export -> standalone re-import roundtrip (preserving multi-segment join & special chars)
        r_gff_exp = client.get(f"/api/v1/sequences/{sid}/export?format=gff3", headers=HEADERS)
        assert r_gff_exp.status_code == 200, r_gff_exp.text
        gff_text = r_gff_exp.content.decode("utf-8")
        assert gff_text.startswith("##gff-version 3\n")
        assert "##FASTA" in gff_text

        r_gff_imp = client.post(
            f"/api/v1/projects/{proj['id']}/sequences/import",
            headers=HEADERS,
            json={"format": "gff3", "text": gff_text, "name": "ReimportedGFF3", "topology": "circular"},
        )
        assert r_gff_imp.status_code == 201, r_gff_imp.text
        gff_rec = r_gff_imp.json()["records"][0]
        assert gff_rec["sequence"] == dna
        assert len(gff_rec["features"]) == 2
        assert gff_rec["features"][0]["qualifiers"]["label"] == ["DemoGFP"]
        assert gff_rec["features"][1]["type"] == "replication_origin"
        assert gff_rec["features"][1]["operator"] == "join"

        # 3. GFF3 overlay onto existing sequence (immutable rev 1 -> 2 -> 3)
        base_seq = _import_seq(client, proj["id"], dna, name="OverlayTarget")
        overlay_gff = (
            "##gff-version 3\n"
            "OverlayTarget\tTestTool\tpromoter\t1\t30\t.\t+\t.\tID=p1;Name=T7_Prom\n"
            "OverlayTarget\tTestTool\tCDS\t31\t180\t.\t-\t0\tID=c1;Name=RevGene;Note=Escaped%3Bnote\n"
        )
        r_ov = client.post(
            f"/api/v1/sequences/{base_seq['id']}/features/import-gff3",
            headers=HEADERS,
            json={"expected_revision": 1, "text": overlay_gff, "mode": "append"},
        )
        assert r_ov.status_code == 200, r_ov.text
        ov_rec = r_ov.json()
        assert ov_rec["revision"] == 2
        assert len(ov_rec["features"]) == 2
        assert ov_rec["features"][1]["segments"][0] == {
            "start": 30, "end": 180, "strand": -1, "start_bound": "exact", "end_bound": "exact", "ref": None
        }
        assert any("Escaped;note" in n for n in ov_rec["features"][1]["qualifiers"]["note"])

        # Malformed GFF3 boundary tests
        for bad_gff in (
            "##gff-version 3\nchr1\tsrc\tCDS\t1\t30\t.\t+\t0\tName=NoFasta\n",  # missing ##FASTA on standalone import
            "##gff-version 2\nchr1\tsrc\tCDS\t1\t30\t.\t+\t0\tName=WrongVer\n##FASTA\n>chr1\n" + dna,
            "##gff-version 3\nchr1\tsrc\tCDS\t50\t20\t.\t+\t0\tName=BadRange\n##FASTA\n>chr1\n" + dna,
            "##gff-version 3\nonly_three\tcolumns\there\n##FASTA\n>chr1\n" + dna,
            "##gff-version 3\nchr1\tsrc\tCDS\t1\t999\t.\t+\t0\tName=OutOfBounds\n##FASTA\n>chr1\n" + dna,
        ):
            r_bad_gff = client.post(
                f"/api/v1/projects/{proj['id']}/sequences/import",
                headers=HEADERS,
                json={"format": "gff3", "text": bad_gff},
            )
            assert r_bad_gff.status_code == 422, f"Expected 422 for bad GFF3, got {r_bad_gff.status_code}"


# ---------------------------------------------------------------------------
# 4. Protein Physicochemical Properties (ProtParam) & Virtual SDS-PAGE
# ---------------------------------------------------------------------------

def test_protein_biophysics_protparam_and_orf_integration(tmp_path):
    lib = annotations.load_plasmid_feature_library()
    sfgfp_dna = next(f["sequence"] for f in lib["features"] if f["id"] == "rep_sfgfp")

    with _make_client(tmp_path) as client:
        # 1. ORF scan includes ProtParam biophysics & SDS-PAGE ladder
        r_orf = client.post("/api/v1/tools/orfs", headers=HEADERS, json={"sequence": sfgfp_dna, "min_aa": 100})
        assert r_orf.status_code == 200, r_orf.text
        orf_data = r_orf.json()
        assert len(orf_data["orfs"]) >= 1
        assert orf_data["sds_page_ladder_kda"][0] == 250.0
        top_orf = orf_data["orfs"][0]
        assert top_orf["length_aa"] == 239
        assert 26.0 < top_orf["molecular_weight_kda"] < 27.5
        assert top_orf["biophysics"] is not None
        assert 5.0 < top_orf["isoelectric_point"] < 7.0
        assert top_orf["biophysics"]["extinction_coeff_reduced_m_cm"] > 15_000
        assert 0.05 < top_orf["biophysics"]["sds_page_rf"] < 0.95

        # 2. Direct protein analysis on Cys-rich sequence: oxidized ε280 > reduced ε280 by 125 * (n_cys // 2)
        cys_prot = "MACKWEYCDEFGHIKLMNPQRSTVWYCACW"  # 4 Cys -> 2 disulfide pairs -> +250 M^-1 cm^-1
        r_prot = client.post(
            "/api/v1/tools/protein/properties",
            headers=HEADERS,
            json={"protein_sequence": cys_prot, "ph": 7.4, "name": "CysPeptide"},
        )
        assert r_prot.status_code == 200, r_prot.text
        pp = r_prot.json()
        assert pp["method"] == "biopython_protparam_v1"
        assert pp["cysteine_count"] == 4
        assert pp["extinction_coeff_oxidized_m_cm"] - pp["extinction_coeff_reduced_m_cm"] == 250
        assert pp["abs_0_1_percent_oxidized"] > pp["abs_0_1_percent_reduced"]
        assert isinstance(pp["gravy"], float)
        assert isinstance(pp["instability_index"], float)
        assert pp["stability_class"] in {"stable", "unstable"}
        assert sum(pp["amino_acid_counts"].values()) == len(cys_prot)
        assert abs(sum(pp["amino_acid_percent"].values()) - 100.0) < 0.2

        # 3. Translated DNA CDS source matches direct protein analysis
        r_cds = client.post(
            "/api/v1/tools/protein/properties",
            headers=HEADERS,
            json={"sequence": sfgfp_dna, "ph": 7.4},
        )
        assert r_cds.status_code == 200, r_cds.text
        assert r_cds.json()["source_kind"] == "translated_dna"
        assert r_cds.json()["molecular_weight_kda"] == top_orf["molecular_weight_kda"]

        # 4. Invalid amino acid / internal stop rejected
        assert client.post(
            "/api/v1/tools/protein/properties",
            headers=HEADERS,
            json={"protein_sequence": "MACDEF*GHIK"},
        ).status_code == 422
        assert client.post(
            "/api/v1/tools/protein/properties",
            headers=HEADERS,
            json={"protein_sequence": "MACDEFXGHIK"},
        ).status_code == 422


# ---------------------------------------------------------------------------
# 5. End-to-End CLI & MCP Parity
# ---------------------------------------------------------------------------

def test_m1_cli_and_mcp_end_to_end(tmp_path):
    root = tmp_path / "workspace"
    lib = annotations.load_plasmid_feature_library()
    by_id = {f["id"]: f["sequence"] for f in lib["features"]}
    plasmid = by_id["prom_t7"] + "AAGGAG" + by_id["rep_sfgfp"] + by_id["term_t7"]
    dna_file = tmp_path / "demo.dna"
    dna_file.write_bytes(_build_snapgene_dna(plasmid, circular=True))

    # CLI workflow: create-project -> import-sequence --snapgene -> auto-annotate --apply -> export-sequence --format gff3/embl -> protein-props -> restriction-cloning
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    design_cli.add_commands(sub)

    def run_cli(argv: list[str]) -> dict:
        return design_cli.launch(root, parser.parse_args(argv))

    proj = run_cli(["create-project", "--name", "M1CLI"])
    imp = run_cli(["import-sequence", "--project", proj["id"], "--snapgene", str(dna_file), "--name", "pDemo"])
    sid = imp["records"][0]["id"]
    assert imp["records"][0]["topology"] == "circular"

    aa_res = run_cli(["auto-annotate", "--project", proj["id"], "--sequence-id", sid, "--apply", "--expected-revision", "1"])
    assert aa_res["applied"] is True
    assert aa_res["added_feature_count"] >= 3

    add_res = run_cli([
        "add-feature", "--sequence-id", sid, "--expected-revision", str(aa_res["revision"]),
        "--type", "misc_feature", "--label", "CLITag", "--start", "0", "--end", "20",
    ])
    assert add_res["revision"] == aa_res["revision"] + 1

    gff_out = run_cli(["export-sequence", "--project", proj["id"], "--sequence-id", sid, "--format", "gff3"])
    assert "##gff-version 3" in gff_out["text"]
    embl_out = run_cli(["export-sequence", "--project", proj["id"], "--sequence-id", sid, "--format", "embl"])
    assert embl_out["text"].startswith("ID   ")

    prot_out = run_cli(["protein-props", "--protein", "MACKWEYCDEFGHIKLMNPQRSTVWY"])
    assert prot_out["molecular_weight_kda"] > 3.0

    # MCP server sharing the EXACT same SQLite workspace
    srv = mcp_server.MCPServer(root)
    tool_names = {t["name"] for t in srv.list_tools()}
    assert {
        "export_sequence",
        "auto_annotate_plasmid",
        "manage_sequence_features",
        "design_restriction_cloning",
        "analyze_protein",
    } <= tool_names

    mcp_imp = srv.call_tool("import_sequence", {"project_id": proj["id"], "format": "snapgene", "file_path": str(dna_file), "name": "pDemoMCP"})
    mcp_sid = mcp_imp["records"][0]["id"]

    mcp_aa = srv.call_tool("auto_annotate_plasmid", {"sequence_id": mcp_sid, "apply": True, "expected_revision": 1})
    assert mcp_aa["applied"] is True
    assert mcp_aa["added_feature_count"] >= 3

    mcp_add = srv.call_tool("manage_sequence_features", {
        "action": "add",
        "sequence_id": mcp_sid,
        "expected_revision": mcp_aa["revision"],
        "feature": {"type": "misc_feature", "segments": [{"start": 0, "end": 18, "strand": 1}], "qualifiers": {"label": ["MCPFeat"]}},
    })
    assert mcp_add["revision"] == mcp_aa["revision"] + 1

    mcp_exp = srv.call_tool("export_sequence", {"sequence_id": mcp_sid, "format": "gff3"})
    assert "MCPFeat" in mcp_exp["text"]

    mcp_prot = srv.call_tool("analyze_protein", {"sequence": by_id["rep_sfgfp"]})
    assert mcp_prot["length_aa"] == 239
    assert 26.0 < mcp_prot["molecular_weight_kda"] < 27.5

    vec = "GCTAGCTGCAATGCGTTAGCAATGCTAGCT" + "GAATTC" + "ATGCA" + "GGATCC" + "GCATGCCGTACGTTAGCTAACGTTCGATGC" * 4
    ins = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAA"
    mcp_rc = srv.call_tool("design_restriction_cloning", {
        "vector": {"name": "Vec", "sequence": vec},
        "insert": {"name": "Ins", "sequence": ins},
        "enzyme_5p": "EcoRI",
        "enzyme_3p": "BamHI",
    })
    assert mcp_rc["directional"] is True
    assert mcp_rc["self_ligation_risk"] == "low"
