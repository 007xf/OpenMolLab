"""Milestone M6 regression tests: whole-plasmid Nanopore verification, universal primers & preset vectors, and isoform RT-PCR."""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

from openmollab import cli, jobs, mcp_server, presets, reports, schema
from openmollab.bio import reverse_complement
from openmollab.storage import Store
from test_backend import BASE, ok, wait
from test_backend import client as make_client

pytestmark = pytest.mark.contract

def _deterministic_backbone(length: int, seed_offset: int = 0) -> str:
    """Generate a high-complexity DNA sequence with zero repeats and balanced GC."""
    bases = "ACGT"
    state = (0x9E3779B9 + seed_offset * 0x85EBCA6B) & 0xFFFFFFFF
    out: list[str] = []
    while len(out) < length:
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        b = bases[(state >> 24) & 3]
        if len(out) >= 3 and out[-1] == b and out[-2] == b and out[-3] == b:
            b = bases[((state >> 24) + 1) & 3]
        out.append(b)
    return "".join(out)


# Deterministic, high-complexity Primer3-friendly synthetic exons (no self-complementary palindromic repeats).
EXON_1 = _deterministic_backbone(240, seed_offset=101)
EXON_2 = _deterministic_backbone(180, seed_offset=102)
EXON_2_ALT = _deterministic_backbone(90, seed_offset=103)
EXON_3 = _deterministic_backbone(240, seed_offset=104)
EXON_4 = _deterministic_backbone(180, seed_offset=105)


def _make_clean_cds(codons: int) -> str:
    """Build a deterministic in-frame CDS (ATG ... TAA) with zero internal stop codons."""
    safe_codons = (
        "GCT", "GCC", "CAG", "GAG", "TTC", "GGC", "CAC", "ATC",
        "AAG", "CTG", "ATG", "AAC", "CCG", "CGT", "TCC", "ACC",
        "GTG", "TGG", "TAC", "GAT", "GAA", "TTT", "GGT", "CAT",
    )
    body = "".join(safe_codons[(i * 7 + (i // 3)) % len(safe_codons)] for i in range(codons - 2))
    return "ATG" + body + "TAA"


def _to_fastq(name: str, seq: str, phreds: list[int] | None = None) -> str:
    qs = phreds if phreds is not None else [35] * len(seq)
    qstr = "".join(chr(33 + q) for q in qs)
    return f"@{name}\n{seq}\n+\n{qstr}\n"


def _run_cli(monkeypatch, capsys, root: Path, argv: list[str]) -> dict[str, Any]:
    monkeypatch.setenv("OPENMOLLAB_DATA_DIR", str(root))
    monkeypatch.setattr(sys, "argv", ["openmollab", *argv])
    rc = cli.main()
    assert rc in (None, 0)
    return json.loads(capsys.readouterr().out)


def _mcp_tool(srv: mcp_server.MCPServer, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is not True, resp
    return json.loads(resp["result"]["content"][0]["text"])


# ---------------------------------------------------------------------------
# 1. Whole-Plasmid Long-Read Verification (Circular Origin, Variants, SVs, FASTQ)
# ---------------------------------------------------------------------------


def test_whole_plasmid_circular_origin_rotation_rc_and_fastq_quality(tmp_path: Path) -> None:
    with make_client(tmp_path, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "WP_Circular"}), 201)["id"]
        imported = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-vector/puc19"), 201)["record"]
        ref_seq = imported["sequence"]
        n = len(ref_seq)

        # Rotate by +731 bp and reverse-complement (typical Nanopore/Plasmidsaurus circular output)
        shift = 731
        rotated = ref_seq[shift:] + ref_seq[:shift]
        rc_rotated = reverse_complement(rotated)
        # Embed a low-quality Q12 window inside the FASTQ consensus
        phreds = [36] * n
        for idx in range(200, 240):
            phreds[idx] = 12
        fq = _to_fastq("plasmidsaurus_puc19_rc", rc_rotated, phreds)

        res = ok(
            c.post(
                f"{BASE}/quality/plasmid/verify",
                json={
                    "project_id": pid,
                    "sequence_id": imported["id"],
                    "consensus_text": fq,
                    "input_format": "auto",
                },
            )
        )
        assert res["validation"] == "untested"
        assert res["exact_match"] is True
        assert res["match_status"] == "exact_match"
        assert res["consensus"]["input_format"] == "fastq"
        assert res["circular_normalization"]["applied"] is True
        assert res["circular_normalization"]["orientation"] == "reverse_complement"
        assert res["summary"]["coverage_fraction"] == pytest.approx(1.0, abs=1e-4)
        assert res["summary"]["identity_fraction"] == pytest.approx(1.0, abs=1e-6)
        assert res["summary"]["total_variants"] == 0
        assert res["quality_summary"]["has_quality"] is True
        assert res["quality_summary"]["low_quality_region_count"] >= 1
        assert res["quality_summary"]["q30_fraction"] > 0.95
        assert "LOW_QUALITY_CONSENSUS_REGIONS_PRESENT" in res["warnings"]
        assert "AUTOMATED_VERIFICATION_IS_COMPUTATIONAL_AND_NOT_EXPERIMENTAL_SIGNOFF" in res["limitations"]


def test_whole_plasmid_snv_homopolymer_sv_cds_effects_and_validation_guards(tmp_path: Path) -> None:
    # Build a deterministic 2,600 bp circular plasmid with a clean CDS + poly-A8 homopolymer
    flank_left = _deterministic_backbone(500, seed_offset=11)
    cds_seq = _make_clean_cds(200)  # 600 bp
    mid_region = _deterministic_backbone(400, seed_offset=22) + "AAAAAAAA" + _deterministic_backbone(400, seed_offset=33)
    flank_right = _deterministic_backbone(700, seed_offset=44)
    plasmid = flank_left + cds_seq + mid_region + flank_right
    cds_start = len(flank_left)
    cds_end = cds_start + len(cds_seq)
    hp_pos = cds_end + 400  # start of AAAAAAAA

    with make_client(tmp_path, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "WP_Variants"}), 201)["id"]
        rec = ok(
            c.post(
                f"{BASE}/projects/{pid}/sequences/import",
                json={"format": "raw", "name": "pTest_CDS", "text": plasmid, "topology": "circular"},
            ),
            201,
        )["records"][0]
        rec = ok(
            c.post(
                f"{BASE}/sequences/{rec['id']}/features",
                json={
                    "expected_revision": rec["revision"],
                    "feature": {
                        "type": "CDS",
                        "segments": [{"start": cds_start, "end": cds_end, "strand": 1}],
                        "qualifiers": {"label": ["Reporter_CDS"]},
                    },
                },
            ),
            201,
        )

        # Case A: Missense SNV in CDS + Nanopore homopolymer slip (A8 -> A7), rotated by +412 bp
        mut_chars = list(plasmid)
        # Mutate codon 10 second base (cds_start + 31) so amino acid ALWAYS changes (missense/nonsense)
        snv_pos = cds_start + 31
        mut_chars[snv_pos] = "T" if mut_chars[snv_pos] != "T" else "A"
        mut_seq = "".join(mut_chars)
        # Delete 1 'A' inside the poly-A8 homopolymer
        mut_seq = mut_seq[:hp_pos] + mut_seq[hp_pos + 1:]
        rot_mut = mut_seq[412:] + mut_seq[:412]
        fasta_a = f">nanopore_clone_A\n{rot_mut}\n"

        res_a = ok(
            c.post(
                f"{BASE}/quality/plasmid/verify",
                json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": fasta_a},
            )
        )
        assert res_a["exact_match"] is False
        assert res_a["summary"]["substitution_count"] >= 1
        assert res_a["summary"]["homopolymer_slip_count"] >= 1
        assert res_a["summary"]["protein_altering_count"] >= 1
        assert "HOMOPOLYMER_SLIP_CANDIDATES_DETECTED" in res_a["warnings"]
        assert "PROTEIN_ALTERING_VARIANTS_IN_CDS" in res_a["warnings"]
        hp_vars = [v for v in res_a["variants"] if v.get("is_homopolymer_slip")]
        assert len(hp_vars) == 1
        assert hp_vars[0]["homopolymer_base"] == "A"
        assert hp_vars[0]["homopolymer_ref_len"] >= 8
        assert hp_vars[0]["homopolymer_obs_len"] == hp_vars[0]["homopolymer_ref_len"] - 1
        cds_hits = [eff for v in res_a["variants"] for eff in v.get("cds_effects", []) if eff["cds_label"] == "Reporter_CDS"]
        assert any(eff["consequence"] in {"missense", "nonsense"} for eff in cds_hits)

        # Case B: Large deletion (120 bp) + Tandem duplication (90 bp)
        del_start = cds_end + 120
        dup_start = cds_end + 650
        dup_chunk = plasmid[dup_start:dup_start + 90]
        sv_seq = plasmid[:del_start] + plasmid[del_start + 120:dup_start + 90] + dup_chunk + plasmid[dup_start + 90:]
        res_b = ok(
            c.post(
                f"{BASE}/quality/plasmid/verify",
                json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": f">clone_sv\n{sv_seq}\n"},
            )
        )
        assert res_b["match_status"] == "structural_discordance"
        assert "STRUCTURAL_VARIANT_DETECTED" in res_b["warnings"]
        sv_kinds = {v["kind"] for v in res_b["structural_variants"]}
        assert "large_deletion" in sv_kinds
        assert ("duplication" in sv_kinds) or ("large_insertion" in sv_kinds)

        # Case C: Inversion (140 bp block inverted inside flank_right)
        inv_start = len(plasmid) - 450
        inv_seq = plasmid[:inv_start] + reverse_complement(plasmid[inv_start:inv_start + 140]) + plasmid[inv_start + 140:]
        res_c = ok(
            c.post(
                f"{BASE}/quality/plasmid/verify",
                json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": f">clone_inv\n{inv_seq}\n"},
            )
        )
        assert any(v["kind"] == "inversion" for v in res_c["structural_variants"])

        # Case D: Strict malformed & invalid format guards
        r_multi = c.post(
            f"{BASE}/quality/plasmid/verify",
            json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": f">rec1\n{plasmid}\n>rec2\n{plasmid}\n"},
        )
        assert r_multi.status_code == 422 and r_multi.json()["error"]["code"] == "MULTIPLE_CONSENSUS_RECORDS"

        r_qlen = c.post(
            f"{BASE}/quality/plasmid/verify",
            json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": f"@badq\n{plasmid}\n+\n{'I' * 20}\n"},
        )
        assert r_qlen.status_code == 422 and r_qlen.json()["error"]["code"] == "FASTQ_QUALITY_LENGTH_MISMATCH"

        bad_q = chr(127) * 80
        r_qchr = c.post(
            f"{BASE}/quality/plasmid/verify",
            json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": f"@badchr\n{'ACGT' * 20}\n+\n{bad_q}\n"},
        )
        assert r_qchr.status_code == 422 and r_qchr.json()["error"]["code"] == "INVALID_FASTQ_QUALITY"

        r_short = c.post(
            f"{BASE}/quality/plasmid/verify",
            json={"project_id": pid, "sequence_id": rec["id"], "consensus_text": ">short\nACGTACGTACGTACGT\n"},
        )
        assert r_short.status_code == 422 and r_short.json()["error"]["code"] == "CONSENSUS_TOO_SHORT"


@pytest.mark.recovery
def test_whole_plasmid_evidence_archive_v7_to_v8_migration_and_frozen_report(tmp_path: Path) -> None:
    # Part 1: v7 -> v8 incremental SQLite migration preserves existing rows and enables 'whole_plasmid'
    mig_dir = tmp_path / "v7_upgrade"
    mig_dir.mkdir()
    with sqlite3.connect(mig_dir / "workspace.sqlite3") as db:
        for version, sql in enumerate(schema.MIGRATIONS[:7], start=1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(?, '2026-11-28T00:00:00Z')", (version,))
        db.execute("PRAGMA user_version = 7")
        db.execute(
            "INSERT INTO projects(id,name,description,revision,created_at,archived) VALUES(?,?,?,?,?,?)",
            ("p_v7", "Legacy v7 project", "", 1, "2026-11-28T00:00:00Z", 0),
        )
        db.execute(
            """INSERT INTO evidence_runs
               (id,project_id,saved_pair_id,kind,label,filename,input_media_type,
                input_sha256,input_size,result_sha256,result_size,provenance_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "ev_v7", "p_v7", None, "sanger_assembly", "v7 Sanger Contig", "contig.json", "application/json",
                "a" * 64, 128, "b" * 64, 256, "{}", "2026-11-28T00:00:00Z",
            ),
        )
    store = Store(mig_dir)
    store.initialize()
    with store.tx(write=True) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        assert [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
        preserved = db.execute("SELECT id, kind FROM evidence_runs WHERE id='ev_v7'").fetchone()
        assert preserved is not None and preserved["kind"] == "sanger_assembly"
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """INSERT INTO evidence_runs
                   (id,project_id,saved_pair_id,kind,label,filename,input_media_type,
                    input_sha256,input_size,result_sha256,result_size,provenance_json,created_at)
                   VALUES('bad','p_v7',NULL,'invalid_kind','x','x','application/json','a','1','b','1','{}','2026-11-28T00:00:00Z')"""
            )

    # Part 2: Archive whole_plasmid into evidence_runs, freeze inside RUO report, and enforce archived-project guard
    live_dir = tmp_path / "live_archive"
    with make_client(live_dir, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "WP_Archive"}), 201)["id"]
        rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-vector/pet28a"), 201)["record"]
        live_store = Store(live_dir)

        # Save a primer pair so we can freeze an RUO report referencing the whole-plasmid evidence run
        design = jobs.submit(live_store, "primer_design", pid, {"template": {"revision": 1, "name": "pET-28a", "sha256": rec["sha256"]}})
        job = jobs.claim(live_store)
        assert job is not None
        jobs.finalize(live_store, job, result={"candidates": [{"forward": {"sequence": "TAATACGACTCACTATAGGG"}, "reverse": {"sequence": "GCTAGTTATTGCTCAGCGG"}}]})
        run_id = ok(c.get(design["status_url"]))["run_id"]
        cand_id = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
        pair_id = ok(
            c.post(f"{BASE}/projects/{pid}/primer-pairs", json={"design_run_id": run_id, "candidate_id": cand_id, "name": "T7_Check"}),
            201,
        )["saved_pair_id"]

        shifted = rec["sequence"][500:] + rec["sequence"][:500]
        archived_ev = ok(
            c.post(
                f"{BASE}/projects/{pid}/evidence-runs/whole-plasmid",
                json={
                    "sequence_id": rec["id"],
                    "consensus_text": f">pet28a_nanopore\n{shifted}\n",
                    "label": "Nanopore Clone #1",
                    "saved_pair_id": pair_id,
                    "instrument": "MinION R10.4.1",
                },
            ),
            201,
        )
        assert archived_ev["kind"] == "whole_plasmid"
        assert archived_ev["saved_pair_id"] == pair_id

        listed = ok(c.get(f"{BASE}/projects/{pid}/evidence-runs", params={"kind": "whole_plasmid"}))
        assert listed["total"] == 1 and listed["items"][0]["id"] == archived_ev["id"]

        ev_detail = ok(c.get(archived_ev["detail_url"]))
        ev_result = ev_detail["result"]
        assert ev_result["kind"] == "whole_plasmid"
        assert ev_result["analysis"]["exact_match"] is True
        assert ev_result["analysis"]["validation"] == "untested"

        # Freeze RUO report with the whole-plasmid evidence run embedded
        queued = ok(
            c.post(f"{BASE}/projects/{pid}/reports", json={"saved_pair_id": pair_id, "evidence_run_ids": [archived_ev["id"]]}),
            202,
        )
        rep_job = jobs.claim(live_store)
        assert rep_job is not None
        jobs.finalize(live_store, rep_job, result=reports.render_report(rep_job["payload"]["snapshot"], live_store))
        rep_id = wait(c, queued)["report_id"]

        rep_json = ok(c.get(f"{BASE}/reports/{rep_id}", params={"format": "json"}))
        assert rep_json["experimental_status"] == "untested"
        assert any(ev["kind"] == "whole_plasmid" and ev["id"] == archived_ev["id"] for ev in rep_json["measured_evidence"])
        rep_html = c.get(f"{BASE}/reports/{rep_id}", params={"format": "html"}).text
        assert "Nanopore Clone #1" in rep_html

        # Archived project strictly blocks new evidence archival (409)
        ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": 1, "archived": True}))
        r_blocked = c.post(
            f"{BASE}/projects/{pid}/evidence-runs/whole-plasmid",
            json={"sequence_id": rec["id"], "consensus_text": f">blocked\n{shifted}\n"},
        )
        assert r_blocked.status_code == 409


# ---------------------------------------------------------------------------
# 2. Universal Laboratory Sequencing Primers & Classic Vector Presets
# ---------------------------------------------------------------------------


def test_universal_primers_and_classic_preset_vectors_api(tmp_path: Path) -> None:
    with make_client(tmp_path, worker=False) as c:
        # Built-in vector catalog integrity
        catalog = ok(c.get(f"{BASE}/catalog/vectors"))
        assert catalog["vector_count"] >= 4
        vec_ids = {item["id"] for item in catalog["items"]}
        assert {"puc19", "pet28a", "pcdna3_1", "pu6_ef1a_crispr"}.issubset(vec_ids)

        # Every preset vector detail has valid sequence & features
        for vid in ("puc19", "pet28a", "pcdna3_1", "pu6_ef1a_crispr"):
            detail = ok(c.get(f"{BASE}/catalog/vectors/{vid}"))
            assert detail["topology"] == "circular"
            assert detail["length_bp"] == len(detail["sequence"]) and detail["length_bp"] >= 2000
            assert len(detail["features"]) >= 5

        assert c.get(f"{BASE}/catalog/vectors/nonexistent_vec").status_code == 404

        # Universal primer library catalog
        up_lib = ok(c.get(f"{BASE}/tools/universal-primers"))
        assert up_lib["primer_count"] >= 18
        assert {"bacterial", "mammalian", "viral_crispr", "tag_reporter"}.issubset(set(up_lib["categories"]))

        # Import classic vectors and verify 1-click universal primer matching
        pid = ok(c.post(f"{BASE}/projects", json={"name": "VectorPresets"}), 201)["id"]
        puc19_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-vector/puc19"), 201)["record"]
        pet28_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-vector/pet28a"), 201)["record"]
        pcdna_rec = ok(c.post(f"{BASE}/projects/{pid}/sequences/from-vector/pcdna3_1"), 201)["record"]

        puc_match = ok(
            c.post(f"{BASE}/tools/universal-primers/match", json={"project_id": pid, "sequence_id": puc19_rec["id"]})
        )
        assert puc_match["validation"] == "untested"
        puc_usable = {m["id"] for m in puc_match["matches"] if m["usable"]}
        assert {"m13_f_20", "m13_r"}.issubset(puc_usable)
        assert puc_match["coverage_summary"]["covered_1x_fraction"] > 0.3

        pet_match = ok(
            c.post(f"{BASE}/tools/universal-primers/match", json={"project_id": pid, "sequence_id": pet28_rec["id"]})
        )
        pet_usable = {m["id"] for m in pet_match["matches"] if m["usable"]}
        assert {"t7", "t7_term"}.issubset(pet_usable)
        assert pet_match["coverage_summary"]["bidirectional_fraction"] > 0.05

        pcdna_match = ok(
            c.post(f"{BASE}/tools/universal-primers/match", json={"project_id": pid, "sequence_id": pcdna_rec["id"]})
        )
        pcdna_usable = {m["id"] for m in pcdna_match["matches"] if m["usable"]}
        assert {"cmv_f", "t7", "bgh_r", "sv40_pa_r"}.issubset(pcdna_usable)

        # Duplicate binding site uniqueness guard (2 copies of T7 promoter on one sequence)
        t7_seq = next(p["sequence"] for p in presets.load_universal_primers()["primers"] if p["id"] == "t7")
        dup_plasmid = _deterministic_backbone(400, 1) + t7_seq + _deterministic_backbone(600, 2) + t7_seq + _deterministic_backbone(400, 3)
        dup_all = ok(
            c.post(
                f"{BASE}/tools/universal-primers/match",
                json={"sequence": dup_plasmid, "topology": "circular", "max_mismatches": 0, "unique_only": False},
            )
        )
        t7_hit = next(m for m in dup_all["matches"] if m["id"] == "t7")
        assert t7_hit["hit_count"] == 2
        assert t7_hit["unique"] is False and t7_hit["usable"] is False
        assert t7_hit["usability_reason"] == "multiple_binding_sites"

        dup_unique = ok(
            c.post(
                f"{BASE}/tools/universal-primers/match",
                json={"sequence": dup_plasmid, "topology": "circular", "max_mismatches": 0, "unique_only": True},
            )
        )
        assert all(m["id"] != "t7" for m in dup_unique["matches"])

        # Archived project blocks preset vector import with 409
        ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": 1, "archived": True}))
        assert c.post(f"{BASE}/projects/{pid}/sequences/from-vector/puc19").status_code == 409


# ---------------------------------------------------------------------------
# 3. Transcript Isoform-Specific & Discriminating RT-PCR
# ---------------------------------------------------------------------------


def test_isoform_specific_and_discriminating_rt_pcr(tmp_path: Path) -> None:
    iso_long = EXON_1 + EXON_2 + EXON_3 + EXON_4
    iso_skip_e2 = EXON_1 + EXON_3 + EXON_4
    iso_alt = EXON_1 + EXON_2_ALT + EXON_3
    iso_short = EXON_1 + EXON_3

    with make_client(tmp_path, worker=False) as c:
        # Mode 1a: Isoform-specific targeting Long (unique exon E2)
        res_exon = ok(
            c.post(
                f"{BASE}/tools/primers/isoform-rt-pcr",
                json={
                    "mode": "specific",
                    "target_isoform_index": 0,
                    "product_min": 80,
                    "product_max": 500,
                    "isoforms": [
                        {"name": "Isoform_Long", "sequence": iso_long},
                        {"name": "Isoform_SkipE2", "sequence": iso_skip_e2},
                    ],
                },
            )
        )
        assert res_exon["validation"] == "untested"
        assert res_exon["mode"] == "specific"
        assert len(res_exon["unique_regions"]) >= 1
        assert res_exon["candidate_count"] >= 1
        best_exon = res_exon["candidates"][0]
        assert best_exon["product_length_bp"] >= 80
        cross_exon = {row["isoform"]: row for row in best_exon["cross_amplification_check"]}
        assert cross_exon["Isoform_SkipE2"]["cross_amplified"] is False and cross_exon["Isoform_SkipE2"]["product_count"] == 0
        lanes_exon = {ln["isoform"]: ln["band_count"] for ln in best_exon["virtual_gel"]["lanes"]}
        assert lanes_exon["Isoform_Long"] == 1 and lanes_exon["Isoform_SkipE2"] == 0

        # Mode 1b: Isoform-specific targeting SkipE2 (NO unique exon bases -> MUST discover E1|E3 exon-skip junction!)
        res_junc = ok(
            c.post(
                f"{BASE}/tools/primers/isoform-rt-pcr",
                json={
                    "mode": "specific",
                    "target_isoform_index": 0,
                    "product_min": 80,
                    "product_max": 450,
                    "isoforms": [
                        {"name": "Isoform_SkipE2", "sequence": iso_skip_e2},
                        {"name": "Isoform_Long", "sequence": iso_long},
                    ],
                },
            )
        )
        assert len(res_junc["unique_regions"]) == 0
        assert len(res_junc["unique_junctions"]) >= 1
        assert any(abs(j["position"] - len(EXON_1)) <= 3 for j in res_junc["unique_junctions"])
        assert res_junc["candidate_count"] >= 1
        best_junc = res_junc["candidates"][0]
        assert best_junc["specificity_mechanism"] == "unique_splice_junction"
        cross_junc = {row["isoform"]: row for row in best_junc["cross_amplification_check"]}
        assert cross_junc["Isoform_Long"]["cross_amplified"] is False and cross_junc["Isoform_Long"]["product_count"] == 0
        lanes_junc = {ln["isoform"]: ln["band_count"] for ln in best_junc["virtual_gel"]["lanes"]}
        assert lanes_junc["Isoform_SkipE2"] == 1 and lanes_junc["Isoform_Long"] == 0

        # Mode 2: Discriminating mode (single shared primer pair across 3 isoforms + virtual gel, mixing project & inline seqs)
        pid = ok(c.post(f"{BASE}/projects", json={"name": "Isoform_Proj"}), 201)["id"]
        rec_a = ok(
            c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "name": "Variant_Long", "text": EXON_1 + EXON_2 + EXON_3}),
            201,
        )["records"][0]
        rec_b = ok(
            c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "name": "Variant_Alt", "text": iso_alt}),
            201,
        )["records"][0]

        res_disc = ok(
            c.post(
                f"{BASE}/tools/primers/isoform-rt-pcr",
                json={
                    "mode": "discriminating",
                    "product_min": 80,
                    "product_max": 600,
                    "min_size_difference_bp": 40,
                    "gel_agarose_percent": 2.0,
                    "isoforms": [
                        {"project_id": pid, "sequence_id": rec_a["id"]},
                        {"project_id": pid, "sequence_id": rec_b["id"]},
                        {"name": "Variant_Short", "sequence": iso_short},
                    ],
                },
            )
        )
        assert res_disc["mode"] == "discriminating"
        assert res_disc["conserved_block_count"] >= 2
        assert res_disc["candidate_count"] >= 1
        best_disc = res_disc["candidates"][0]
        assert best_disc["gel_resolvable"] is True
        assert best_disc["min_size_difference_bp"] >= 40
        sizes = [a["product_length_bp"] for a in best_disc["amplicons_by_isoform"]]
        assert len(sizes) == 3 and len(set(sizes)) == 3
        assert sizes[0] > sizes[1] > sizes[2]
        vgel = best_disc["virtual_gel"]
        assert len(vgel["ladder"]) == 14
        assert len(vgel["lanes"]) == 3
        # Larger amplicons migrate slower (smaller Rf) than smaller amplicons
        rfs = [a["rf"] for a in best_disc["amplicons_by_isoform"]]
        assert rfs[0] < rfs[1] < rfs[2]


# ---------------------------------------------------------------------------
# 4. Full CLI (`openmollab`) & MCP (`MCPServer`) Parity for M6
# ---------------------------------------------------------------------------


def test_m6_cli_and_mcp_parity(tmp_path: Path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "m6_cli_mcp"
    proj = _run_cli(monkeypatch, capsys, data_dir, ["create-project", "--name", "M6_CLI_MCP"])
    pid = proj["id"]

    # CLI: preset-vectors list & import
    vec_list = _run_cli(monkeypatch, capsys, data_dir, ["preset-vectors"])
    assert vec_list["vector_count"] >= 4
    imported = _run_cli(monkeypatch, capsys, data_dir, ["preset-vectors", "--import-vector", "puc19", "--project", pid])
    sid = imported["record"]["id"]

    # CLI: universal-primers list & match
    up_list = _run_cli(monkeypatch, capsys, data_dir, ["universal-primers"])
    assert up_list["primer_count"] >= 18
    up_match = _run_cli(monkeypatch, capsys, data_dir, ["universal-primers", "--match", "--project", pid, "--sequence-id", sid])
    assert up_match["usable_primer_count"] >= 2

    # CLI: verify-plasmid + archive-plasmid-verification
    puc_seq = imported["record"]["sequence"]
    cons_path = tmp_path / "puc19_rot.fastq"
    cons_path.write_text(_to_fastq("cli_puc19", puc_seq[300:] + puc_seq[:300]), "utf-8")
    wp_out = tmp_path / "wp_out"
    wp_cli = _run_cli(
        monkeypatch,
        capsys,
        data_dir,
        ["verify-plasmid", "--project", pid, "--sequence-id", sid, "--consensus", str(cons_path), "--out-dir", str(wp_out)],
    )
    assert wp_cli["exact_match"] is True
    assert (wp_out / "REPORT.md").is_file() and (wp_out / "result.json").is_file()

    arch_cli = _run_cli(
        monkeypatch,
        capsys,
        data_dir,
        ["archive-plasmid-verification", "--project", pid, "--sequence-id", sid, "--consensus", str(cons_path), "--label", "CLI Nanopore"],
    )
    assert arch_cli["kind"] == "whole_plasmid" and arch_cli["label"] == "CLI Nanopore"

    # CLI: isoform-rt-pcr (discriminating)
    iso_out = tmp_path / "iso_out"
    iso_cli = _run_cli(
        monkeypatch,
        capsys,
        data_dir,
        [
            "isoform-rt-pcr",
            "--mode", "discriminating",
            "--isoform", f"Long={EXON_1 + EXON_2 + EXON_3}",
            "--isoform", f"Short={EXON_1 + EXON_3}",
            "--out-dir", str(iso_out),
        ],
    )
    assert iso_cli["candidate_count"] >= 1 and iso_cli["candidates"][0]["gel_resolvable"] is True
    assert (iso_out / "REPORT.md").is_file() and (iso_out / "result.json").is_file()

    # MCP: verify all 7 M6 tools are registered and return valid structured JSON
    srv = mcp_server.MCPServer(data_dir)
    tool_names = {t["name"] for t in srv.list_tools()}
    assert {
        "verify_whole_plasmid",
        "archive_whole_plasmid",
        "list_universal_primers",
        "match_universal_primers",
        "list_preset_vectors",
        "import_preset_vector",
        "design_isoform_rt_pcr",
    }.issubset(tool_names)

    assert _mcp_tool(srv, "list_preset_vectors", {})["vector_count"] >= 4
    mcp_vec = _mcp_tool(srv, "import_preset_vector", {"project_id": pid, "vector_id": "pet28a", "name": "MCP_pET28a"})
    pet_sid = mcp_vec["record"]["id"]

    assert _mcp_tool(srv, "list_universal_primers", {})["primer_count"] >= 18
    mcp_match = _mcp_tool(srv, "match_universal_primers", {"project_id": pid, "sequence_id": pet_sid})
    assert any(m["id"] == "t7" and m["usable"] for m in mcp_match["matches"])

    pet_seq = mcp_vec["record"]["sequence"]
    mcp_wp = _mcp_tool(
        srv,
        "verify_whole_plasmid",
        {"project_id": pid, "sequence_id": pet_sid, "consensus_text": f">mcp_pet\n{reverse_complement(pet_seq)}\n"},
    )
    assert mcp_wp["exact_match"] is True and mcp_wp["circular_normalization"]["orientation"] == "reverse_complement"

    mcp_arch = _mcp_tool(
        srv,
        "archive_whole_plasmid",
        {
            "project_id": pid,
            "sequence_id": pet_sid,
            "consensus_text": f">mcp_pet\n{pet_seq}\n",
            "label": "MCP Whole Plasmid Archive",
        },
    )
    assert mcp_arch["kind"] == "whole_plasmid" and mcp_arch["label"] == "MCP Whole Plasmid Archive"

    mcp_iso = _mcp_tool(
        srv,
        "design_isoform_rt_pcr",
        {
            "mode": "specific",
            "target_isoform_index": 0,
            "isoforms": [
                {"name": "SkipE2", "sequence": EXON_1 + EXON_3 + EXON_4},
                {"name": "Long", "sequence": EXON_1 + EXON_2 + EXON_3 + EXON_4},
            ],
        },
    )
    assert mcp_iso["candidate_count"] >= 1
    assert all(not r["cross_amplified"] for r in mcp_iso["candidates"][0]["cross_amplification_check"])
