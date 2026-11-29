"""Milestone M3 regression & architecture tests: Sequence Diff, Cross-Project Global Search, CLI/MCP parity, and macOS state/visual contracts."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from openmollab import cli, mcp_server
from test_backend import client as make_client
from test_backend import ok, wait

REPO_ROOT = Path(__file__).resolve().parents[3]
MACOS_DIR = REPO_ROOT / "apps" / "macos"

# Realistic synthetic coding sequence (210 bp, 70 codons, starts with ATG, ends with TAA)
CODING_REF = (
    "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAA"
    "ATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTACTGGAAAAC"
    "TACCTGTTCCATGGCCAACACTTGTCACTACTTTCTCTTATGGTGTTTAA"
)


def test_sequence_diff_identical_and_cds_consequences(tmp_path: Path) -> None:
    with make_client(tmp_path / "data", worker=False) as client:
        p = ok(client.post("/api/v1/projects", json={"name": "DiffProject"}), 201)
        pid = p["id"]

        # Import reference sequence with a CDS feature covering the whole sequence
        seq_rec = ok(client.post(
            f"/api/v1/projects/{pid}/sequences/import",
            json={"format": "raw", "name": "GFP_WT", "text": CODING_REF},
        ), 201)["records"][0]
        sid = seq_rec["id"]

        # Attach CDS feature (Rev 2)
        ok(client.post(
            f"/api/v1/sequences/{sid}/features",
            json={
                "expected_revision": 1,
                "feature": {
                    "type": "CDS",
                    "segments": [{"start": 0, "end": len(CODING_REF), "strand": 1}],
                    "qualifiers": {"label": ["GFP_ORF"]},
                },
            },
        ), 201)

        # Create mutated Rev 3:
        # 1) Silent mutation at codon 2 (GCT -> GCC, Ala->Ala) at index 5
        # 2) Missense mutation at codon 4 (AAA -> GAA, Lys->Glu) at index 9
        # 3) 3-bp in-frame insertion after codon 20 (index 60)
        chars = list(CODING_REF)
        chars[5] = "C"  # GCT -> GCC (silent)
        chars[9] = "G"  # AAA -> GAA (K4E missense)
        mutated = "".join(chars[:60]) + "GGT" + "".join(chars[60:])

        ok(client.patch(
            f"/api/v1/sequences/{sid}",
            json={"expected_revision": 2, "sequence": mutated, "features": []},
        ))

        # Identical diff check (Rev 2 vs Rev 2)
        same_body = ok(client.post(
            "/api/v1/tools/sequence-diff",
            json={
                "left": {"project_id": pid, "sequence_id": sid, "revision": 2},
                "right": {"project_id": pid, "sequence_id": sid, "revision": 2},
            },
        ))
        assert same_body["identical"] is True
        assert same_body["identity_fraction"] == 1.0
        assert same_body["difference_count"] == 0
        assert same_body["validation"] == "not_assessed"

        # Revision diff check (Rev 2 vs Rev 3)
        body = ok(client.post(
            "/api/v1/tools/sequence-diff",
            json={
                "left": {"project_id": pid, "sequence_id": sid, "revision": 2},
                "right": {"project_id": pid, "sequence_id": sid, "revision": 3},
            },
        ))
        assert body["identical"] is False
        assert body["difference_count"] == 3
        assert body["mismatch_count"] == 2
        assert body["insertion_bp"] == 3
        assert body["deletion_bp"] == 0
        assert body["protein_altering_count"] == 2
        assert len(body["alignment_blocks"]) >= 4
        assert any(b["has_difference"] for b in body["alignment_blocks"])

        consequences = {
            eff["consequence"]
            for d in body["differences"]
            for eff in d["cds_effects"]
        }
        assert "silent" in consequences
        assert "missense" in consequences
        assert "in_frame_insertion" in consequences

        # Large sequence (>3500 bp) with a single point mutation exercises fast O(L) prefix/suffix path
        big_wt = ("ACGTACGTAG" * 400)
        big_mut = big_wt[:2000] + "T" + big_wt[2001:]
        big_body = ok(client.post(
            "/api/v1/tools/sequence-diff",
            json={
                "left": {"name": "BigWT", "sequence": big_wt},
                "right": {"name": "BigMut", "sequence": big_mut},
            },
        ))
        assert big_body["difference_count"] == 1
        assert big_body["mismatch_count"] == 1
        assert big_body["alignment_mode"] == "global_affine_dp"


def test_cross_project_global_search_and_wildcard_safety(tmp_path: Path) -> None:
    with make_client(tmp_path / "data", worker=True) as client:
        p1 = ok(client.post("/api/v1/projects", json={"name": "Alpha_CRISPR_Screen", "description": "SpCas9 target panel"}), 201)
        p2 = ok(client.post("/api/v1/projects", json={"name": "Beta_Cloning_Lab", "description": "Gibson assembly"}), 201)
        p_arch = ok(client.post("/api/v1/projects", json={"name": "Archived_Alpha_Old"}), 201)
        pid1, pid2, pid_arch = p1["id"], p2["id"], p_arch["id"]

        # Archive third project
        ok(client.patch(f"/api/v1/projects/{pid_arch}", json={"expected_revision": 1, "archived": True}))

        # Import sequences in both projects + add distinctive feature annotation
        s1 = ok(client.post(
            f"/api/v1/projects/{pid1}/sequences/import",
            json={"format": "raw", "name": "pAlpha_Cas9_Vector", "text": CODING_REF},
        ), 201)["records"][0]
        ok(client.post(
            f"/api/v1/sequences/{s1['id']}/features",
            json={
                "expected_revision": 1,
                "feature": {
                    "type": "promoter",
                    "segments": [{"start": 0, "end": 30, "strand": 1}],
                    "qualifiers": {"label": ["U6_Promoter_UniqueTag"]},
                },
            },
        ), 201)
        ok(client.post(
            f"/api/v1/projects/{pid2}/sequences/import",
            json={"format": "raw", "name": "Beta_Insert_AlphaTag", "text": CODING_REF},
        ), 201)

        # Save a custom primer pair in Project 1
        pair = ok(client.post(
            f"/api/v1/projects/{pid1}/primer-pairs/custom",
            json={
                "name": "Alpha_Verify_Pair",
                "forward": "ATGGCTAGCAAAGGAGAAGA",
                "reverse": "TTAAACACCATAAGAGAAAG",
                "tags": ["alpha_qc", "sanger"],
            },
        ), 201)
        assert "saved_pair_id" in pair

        # Save a frozen report for a designed pair in Project 1
        design_job = ok(client.post(
            "/api/v1/primers/design",
            json={
                "project_id": pid1,
                "template": {"sequence_id": s1["id"], "revision": 2},
                "parameters": {"profile": "short-qpcr-v1", "candidate_count": 3},
            },
        ), 202)
        run_id = wait(client, design_job)["run_id"]
        cand_id = ok(client.get(f"/api/v1/runs/{run_id}/candidates"))["items"][0]["id"]
        saved_pair = ok(client.post(
            f"/api/v1/projects/{pid1}/primer-pairs",
            json={"design_run_id": run_id, "candidate_id": cand_id, "name": "Alpha_Report_Pair"},
        ), 201)
        rep_job = ok(client.post(
            f"/api/v1/projects/{pid1}/reports",
            json={"saved_pair_id": saved_pair["saved_pair_id"]},
        ), 202)
        rep_done = wait(client, rep_job)
        assert rep_done["report_id"]

        # Archive a qPCR evidence run in Project 2 with "Alpha" in its label
        qpcr_payload = (REPO_ROOT / "examples" / "qpcr-batch-a.json").read_bytes()
        ev = client.post(
            f"/api/v1/projects/{pid2}/evidence-runs",
            data={"kind": "qpcr", "label": "Alpha_qPCR_Run01"},
            files={"file": ("alpha_qpcr.json", qpcr_payload, "application/json")},
        )
        assert ev.status_code in (200, 201), ev.text

        # 1. Cross-project search for "Alpha" hits ALL 5 entity types across both active projects (excludes archived!)
        body = ok(client.get("/api/v1/search?q=Alpha"))
        assert body["counts"]["project"] == 1
        assert body["counts"]["sequence"] == 2
        assert body["counts"]["primer_pair"] >= 2
        assert body["counts"]["report"] >= 1
        assert body["counts"]["evidence_run"] == 1
        assert all(r["project_id"] != pid_arch for r in body["results"])

        # 2. Including archived projects surfaces Archived_Alpha_Old
        res_arch = ok(client.get("/api/v1/search?q=Alpha&include_archived=true"))
        assert any(r["id"] == pid_arch for r in res_arch["results"])

        # 3. Feature annotation search finds sequence via qualifier JSON
        feat_hits = ok(client.get("/api/v1/search?q=U6_Promoter_UniqueTag"))["results"]
        assert len(feat_hits) == 1
        assert feat_hits[0]["entity_type"] == "sequence"
        assert feat_hits[0]["matched_in"] == "feature_annotation"

        # 4. Oligo sequence search finds saved primer pair
        oligo_res = ok(client.get("/api/v1/search?q=ATGGCTAGCAAAGGAGAAGA&types=primer_pair"))
        assert oligo_res["counts"]["primer_pair"] >= 1
        assert oligo_res["counts"]["sequence"] == 0

        # 5. Project-scoped search excludes Project 2
        scoped = ok(client.get(f"/api/v1/search?q=Alpha&project_id={pid1}"))
        assert all(r["project_id"] == pid1 for r in scoped["results"])

        # 6. SQLite LIKE wildcard characters (% and _) are safely escaped and do NOT match everything
        wild = ok(client.get("/api/v1/search?q=%25%25%25"))
        assert wild["total"] == 0


def test_m3_cli_and_mcp_parity(tmp_path: Path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "cli_data"

    def run_cli(*argv: str) -> dict:
        monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(data_dir), *argv])
        cli.main()
        return json.loads(capsys.readouterr().out)

    pid = run_cli("create-project", "--name", "M3_CLI_Proj")["id"]

    # CLI sequence-diff
    diff_out = run_cli(
        "sequence-diff",
        "--left", "ATGGCTAGCAAAGGAGAATAA",
        "--right", "ATGGCTAGCAAGGGAGAATAA",
    )
    assert diff_out["difference_count"] == 1
    assert diff_out["mismatch_count"] == 1

    # CLI global search
    search_out = run_cli("search", "--query", "M3_CLI_Proj")
    assert search_out["counts"]["project"] == 1
    assert search_out["results"][0]["id"] == pid

    # MCP parity
    srv = mcp_server.MCPServer(data_dir)
    tools = {t["name"] for t in srv.list_tools()}
    assert {"diff_sequences", "search_workspace"}.issubset(tools)

    mcp_diff = srv.call_tool("diff_sequences", {
        "left": {"name": "A", "sequence": "ATGGCTAGCAAAGGAGAATAA"},
        "right": {"name": "B", "sequence": "ATGGCTAGCAAAGGAGAATAA"},
    })
    assert mcp_diff["identical"] is True

    mcp_search = srv.call_tool("search_workspace", {"query": "M3_CLI_Proj"})
    assert mcp_search["counts"]["project"] == 1


def test_m3_macos_state_split_and_visual_contracts() -> None:
    """Verify Client.swift fine-grained state decomposition and M3 native UI symbols."""
    client_swift = (MACOS_DIR / "Client.swift").read_text(encoding="utf-8")
    published_count = len(re.findall(r"@Published\s+var\b", client_swift))
    assert published_count <= 15, f"Client.swift should stay lean after M3 split, found {published_count} @Published vars"

    states_swift = (MACOS_DIR / "ClientStates.swift").read_text(encoding="utf-8")
    for cls in ("NavigationState", "SequenceEditorState", "PrimerDesignState", "MeasurementSessionState", "SequenceDiffState", "GlobalSearchState"):
        assert f"class {cls}: ObservableObject" in states_swift

    visuals_swift = (MACOS_DIR / "DesignStudioVisuals.swift").read_text(encoding="utf-8")
    for view_name in ("RawJSONDisclosure", "ThermoStructuredView", "CodonStructuredView", "MSAStructuredView", "MultiplexStructuredView", "CloningStructuredView", "WetlabStructuredView"):
        assert f"struct {view_name}: View" in visuals_swift

    exporter_swift = (MACOS_DIR / "VectorExporter.swift").read_text(encoding="utf-8")
    for fn in ("linearMapSVG", "circularMapSVG", "virtualGelSVG", "virtualSDSPageSVG", "sangerTraceSVG", "renderVectorPDF"):
        assert f"static func {fn}" in exporter_swift

    viewer_swift = (MACOS_DIR / "SequenceViewer.swift").read_text(encoding="utf-8")
    map_swift = (MACOS_DIR / "PlasmidMapView.swift").read_text(encoding="utf-8")
    assert "enum SequenceSearchEngine" in viewer_swift
    assert "struct SequenceFindBar: View" in viewer_swift
    assert ".contextMenu" in map_swift

    tools_swift = (MACOS_DIR / "WorkspaceToolsView.swift").read_text(encoding="utf-8")
    assert "struct SequenceDiffView: View" in tools_swift
    assert "struct GlobalSearchView: View" in tools_swift
