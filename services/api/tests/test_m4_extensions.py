"""Milestone M4 regression tests: MCP Resources/Prompts, AI Design Proposals, vectorized large-sequence hotspots, and v7 job progress."""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from pathlib import Path
from time import perf_counter

import pytest

from openmollab import cli, codon_opt, engines, jobs, mcp_server, references, schema
from openmollab.bio import reverse_complement
from openmollab.storage import Store
from test_backend import BASE, ok, wait
from test_backend import client as make_client

pytestmark = pytest.mark.contract

CODING_SEQ = (
    "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAA"
    "ATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTACTGGAAAAC"
    "TACCTGTTCCATGGCCAACACTTGTCACTACTTTCTCTTATGGTGTTTAA"
)


# ---------------------------------------------------------------------------
# 1. MCP Resources & Prompts (JSON-RPC 2.0)
# ---------------------------------------------------------------------------


def test_mcp_resources_and_prompts_end_to_end(tmp_path: Path) -> None:
    data_dir = tmp_path / "mcp_ws"
    with make_client(data_dir, worker=True) as c:
        p = ok(c.post(f"{BASE}/projects", json={"name": "MCP_M4_Project", "description": "Resources demo"}), 201)
        pid = p["id"]
        seq_rec = ok(
            c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "name": "GFP_Ref", "text": CODING_SEQ}),
            201,
        )["records"][0]
        sid = seq_rec["id"]

        # Design & freeze a report so openmollab://reports/{rid} is exercised
        design_job = ok(
            c.post(
                f"{BASE}/primers/design",
                json={"project_id": pid, "template": {"sequence_id": sid, "revision": 1}, "parameters": {"profile": "short-qpcr-v1", "candidate_count": 2}},
            ),
            202,
        )
        run_id = wait(c, design_job)["run_id"]
        cand_id = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
        pair = ok(
            c.post(f"{BASE}/projects/{pid}/primer-pairs", json={"design_run_id": run_id, "candidate_id": cand_id, "name": "GFP_qPCR_1"}),
            201,
        )
        rep_id = wait(c, ok(c.post(f"{BASE}/projects/{pid}/reports", json={"saved_pair_id": pair["saved_pair_id"]}), 202))["report_id"]

    srv = mcp_server.MCPServer(data_dir)

    # initialize advertises tools, resources, and prompts
    init_res = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert init_res is not None
    caps = init_res["result"]["capabilities"]
    assert "tools" in caps and "resources" in caps and "prompts" in caps

    # resources/list & resources/templates/list
    res_list = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "resources/list"})
    assert res_list is not None
    uris = {r["uri"] for r in res_list["result"]["resources"]}
    assert {
        "openmollab://projects",
        f"openmollab://projects/{pid}",
        f"openmollab://projects/{pid}/sequences",
        f"openmollab://projects/{pid}/primer-pairs",
        f"openmollab://projects/{pid}/reports",
        f"openmollab://sequences/{sid}",
        f"openmollab://reports/{rep_id}",
    }.issubset(uris)

    tpl_list = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/templates/list"})
    assert tpl_list is not None and len(tpl_list["result"]["resourceTemplates"]) >= 7

    # resources/read across every URI kind
    def _read(uri: str) -> dict:
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 10, "method": "resources/read", "params": {"uri": uri}})
        assert resp is not None and "result" in resp, resp
        contents = resp["result"]["contents"]
        assert len(contents) == 1 and contents[0]["uri"] == uri and contents[0]["mimeType"] == "application/json"
        return json.loads(contents[0]["text"])

    assert _read("openmollab://projects")["total"] == 1
    proj_doc = _read(f"openmollab://projects/{pid}")
    assert proj_doc["project"]["name"] == "MCP_M4_Project"
    assert proj_doc["counts"]["sequences"] == 1 and proj_doc["counts"]["primer_pairs"] == 1 and proj_doc["counts"]["reports"] == 1
    assert _read(f"openmollab://projects/{pid}/sequences")["total"] == 1
    assert _read(f"openmollab://projects/{pid}/primer-pairs")["primer_pairs"][0]["name"] == "GFP_qPCR_1"
    assert _read(f"openmollab://projects/{pid}/reports")["reports"][0]["report_id"] == rep_id
    assert _read(f"openmollab://sequences/{sid}")["sequence"]["sequence"] == CODING_SEQ
    assert _read(f"openmollab://sequences/{sid}/revisions/1")["sequence"]["revision"] == 1
    rep_doc = _read(f"openmollab://reports/{rep_id}")
    assert rep_doc["report_id"] == rep_id and rep_doc["validation"] == "untested" and rep_doc["summary"]

    # Invalid scheme and unknown URI return structured JSON-RPC errors
    bad_scheme = srv.handle_message({"jsonrpc": "2.0", "id": 11, "method": "resources/read", "params": {"uri": "file:///etc/passwd"}})
    assert bad_scheme is not None and bad_scheme["error"]["code"] == -32602
    missing = srv.handle_message({"jsonrpc": "2.0", "id": 12, "method": "resources/read", "params": {"uri": "openmollab://sequences/nonexistent"}})
    assert missing is not None and missing["error"]["code"] == -32002

    # prompts/list & prompts/get
    plist = srv.handle_message({"jsonrpc": "2.0", "id": 20, "method": "prompts/list"})
    assert plist is not None
    pnames = {p["name"] for p in plist["result"]["prompts"]}
    assert {
        "pcr-primer-design-specificity",
        "cloning-assembly-planning",
        "sanger-construct-verification",
        "qpcr-qc-relative-quantification",
    }.issubset(pnames)

    for pname in sorted(pnames):
        pget = srv.handle_message({
            "jsonrpc": "2.0",
            "id": 21,
            "method": "prompts/get",
            "params": {"name": pname, "arguments": {"project_id": pid, "sequence_id": sid}},
        })
        assert pget is not None and "result" in pget
        msg_text = pget["result"]["messages"][0]["content"]["text"]
        assert pid in msg_text

    unknown_prompt = srv.handle_message({"jsonrpc": "2.0", "id": 22, "method": "prompts/get", "params": {"name": "no-such-prompt"}})
    assert unknown_prompt is not None and unknown_prompt["error"]["code"] == -32602


# ---------------------------------------------------------------------------
# 2. Structured AI Experimental Design Proposal Review & Approval Flow
# ---------------------------------------------------------------------------


def test_ai_design_proposal_preview_apply_and_guards(tmp_path: Path, monkeypatch, capsys) -> None:
    data_dir = tmp_path / "prop_ws"
    with make_client(data_dir, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "ProposalProject"}), 201)["id"]
        seq_rec = ok(
            c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "raw", "name": "GFP_WT", "text": CODING_SEQ}),
            201,
        )["records"][0]
        sid = seq_rec["id"]
        ok(
            c.post(
                f"{BASE}/sequences/{sid}/features",
                json={
                    "expected_revision": 1,
                    "feature": {
                        "type": "CDS",
                        "segments": [{"start": 0, "end": len(CODING_SEQ), "strand": 1}],
                        "qualifiers": {"label": ["GFP_CDS"]},
                    },
                },
            ),
            201,
        )

        # Mutate codon 4 AAA->GAA (K4E missense)
        mut_seq = CODING_SEQ[:9] + "G" + CODING_SEQ[10:]
        proposal = {
            "schema": "openmollab.design-proposal/v1",
            "project_id": pid,
            "expected_project_revision": 1,
            "title": "GFP K4E Variant & Verification Primers",
            "rationale": "Introduce K4E missense mutation and save Q5 verification primers.",
            "proposed_by": "test-ai-agent",
            "constructs": [
                {
                    "name": "GFP_K4E_Construct",
                    "sequence": mut_seq,
                    "topology": "linear",
                    "mode": "new_sequence",
                    "target_sequence_id": sid,
                    "notes": "Derived from GFP_WT Rev 2",
                }
            ],
            "primer_pairs": [
                {
                    "name": "GFP_Verify_Q5",
                    "sequence_id": sid,
                    "forward": "ATGGCTAGCAAAGGAGAAGA",
                    "reverse": "TTAAACACCATAAGAGAAAG",
                    "polymerase": "neb_q5",
                    "tags": ["q5", "verify"],
                }
            ],
            "mutagenesis_plans": [
                {
                    "name": "GFP_T10A_Mutant",
                    "sequence_id": sid,
                    "start": 27,
                    "end": 30,
                    "replacement": "GCC",
                    "strategy": "back_to_back",
                    "cds_start": 0,
                    "cds_end": len(CODING_SEQ),
                    "save_mutant_construct": True,
                    "save_primers": True,
                }
            ],
        }

        # 1. Preview computes local diffs, synthesis score, Primer3 thermo, mutagenesis without mutating DB
        preview = ok(c.post(f"{BASE}/projects/{pid}/ai-proposals/preview", json=proposal))
        assert preview["validation"] == "untested"
        assert preview["requires_human_approval"] is True
        assert preview["summary"]["construct_count"] == 1
        assert preview["summary"]["primer_pair_count"] == 1
        assert preview["summary"]["mutagenesis_count"] == 1
        cp = preview["construct_previews"][0]
        assert cp["diff"]["difference_count"] == 1 and cp["diff"]["protein_altering_count"] == 1
        pp = preview["primer_pair_previews"][0]
        assert pp["polymerase"] == "neb_q5" and pp["forward"]["tm_c"] > pp["forward"]["standard_tm_c"]
        mp = preview["mutagenesis_previews"][0]
        assert mp["protein_effect"]["consequence"] == "missense"
        assert ok(c.get(f"{BASE}/projects/{pid}/sequences"))["total"] == 1  # untouched before approval!

        # 2. Apply without approved=True is rejected
        unapproved = c.post(
            f"{BASE}/projects/{pid}/ai-proposals/apply",
            json={"proposal": proposal, "approved": False, "expected_preview_sha256": preview["preview_sha256"]},
        )
        assert unapproved.status_code == 422 and unapproved.json()["error"]["code"] == "HUMAN_APPROVAL_REQUIRED"

        # 3. Apply with stale/mismatched SHA-256 is rejected
        stale = c.post(
            f"{BASE}/projects/{pid}/ai-proposals/apply",
            json={"proposal": proposal, "approved": True, "expected_preview_sha256": "0" * 64},
        )
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "PROPOSAL_STALE_OR_MODIFIED"

        # 4. Human-approved apply commits constructs (with lineage), mutagenesis mutant, and primer pairs as untested
        applied = ok(
            c.post(
                f"{BASE}/projects/{pid}/ai-proposals/apply",
                json={"proposal": proposal, "approved": True, "expected_preview_sha256": preview["preview_sha256"]},
            ),
            201,
        )
        assert applied["status"] == "applied" and applied["validation"] == "untested"
        assert len(applied["created_sequences"]) == 2
        assert len(applied["saved_primer_pairs"]) == 2
        assert ok(c.get(f"{BASE}/projects/{pid}/sequences"))["total"] == 3
        assert ok(c.get(f"{BASE}/projects/{pid}/primer-pairs"))["total"] == 2

        # Lineage recorded for AI-derived construct
        new_cid = applied["created_sequences"][0]["id"]
        lin = ok(c.get(f"{BASE}/sequences/{new_cid}/lineage"))
        assert lin["lineage_record_count"] == 1 and lin["lineage_records"][0]["operation"] == "ai_proposal"

        # 5. MCP read-only preview parity & CLI preview/apply parity
        srv = mcp_server.MCPServer(data_dir)
        assert "preview_design_proposal" in {t["name"] for t in srv.list_tools()}
        mcp_prev = srv.call_tool("preview_design_proposal", {"proposal": proposal})
        assert mcp_prev["preview_sha256"] == preview["preview_sha256"]

        prop_file = tmp_path / "proposal.json"
        prop_file.write_text(json.dumps(proposal), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(data_dir), "preview-proposal", str(prop_file)])
        cli.main()
        cli_prev = json.loads(capsys.readouterr().out)
        assert cli_prev["preview_sha256"] == preview["preview_sha256"]

        # 6. Archived project blocks both preview and apply (409 PROJECT_ARCHIVED)
        ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": 1, "archived": True}))
        arch_prev = c.post(f"{BASE}/projects/{pid}/ai-proposals/preview", json=proposal)
        assert arch_prev.status_code == 409 and arch_prev.json()["error"]["code"] == "PROJECT_ARCHIVED"


# ---------------------------------------------------------------------------
# 3. Vectorized Large-Sequence Hotspots (Exact Equivalence + Throughput)
# ---------------------------------------------------------------------------


def _brute_find_mismatches(haystack: str, word: str, limit: int, max_mm: int) -> list[tuple[int, int]]:
    k = len(word)
    out = []
    for pos in range(min(limit, len(haystack) - k + 1)):
        mm = sum(a != b for a, b in zip(haystack[pos:pos + k], word))
        if mm <= max_mm:
            out.append((pos, mm))
    return out


def test_vectorized_repeats_mismatches_and_streaming_reference(tmp_path: Path) -> None:
    # Exact equivalence on tricky sequences (multiple repeats, inverted repeats, short/long)
    rng = random.Random(12345)
    base_seq = "".join(rng.choices("ACGT", k=1200))
    rep_unit = "GCTAGTCATGCAACTGGA"
    inv_unit = "ACGTAGCTGATCGA"
    test_seq = (
        base_seq[:100] + rep_unit + base_seq[118:300] + rep_unit
        + base_seq[318:500] + inv_unit + base_seq[514:600] + reverse_complement(inv_unit) + base_seq[614:]
    )
    hits = codon_opt.find_repeats(test_seq, min_direct=15, min_inverted=12)
    cats = {h["category"] for h in hits}
    assert "direct_repeat" in cats and "inverted_repeat" in cats
    assert any(h["category"] == "direct_repeat" and h["start"] <= 300 and h["end"] >= 318 and h["other_start"] <= 100 for h in hits)
    assert any(h["category"] == "inverted_repeat" and h["start"] <= 600 and h["end"] >= 614 and h["other_start"] <= 500 for h in hits)
    # Exact equivalence between vectorized 2-bit path and fallback path (trigger fallback via trailing N)
    assert codon_opt.find_repeats(test_seq, min_direct=15, min_inverted=12) == codon_opt.find_repeats(test_seq + "N", min_direct=15, min_inverted=12)

    # Large 60 kb sequence repeat throughput (< 1.5s)
    big_seq = "".join(rng.choices("ACGT", k=60_000))
    big_seq = big_seq[:2000] + rep_unit + big_seq[2000 + len(rep_unit):40000] + rep_unit + big_seq[40000 + len(rep_unit):]
    t0 = perf_counter()
    big_hits = codon_opt.find_repeats(big_seq)
    assert (perf_counter() - t0) < 1.5
    assert any(h["category"] == "direct_repeat" and h["start"] == 40000 and h["other_start"] == 2000 for h in big_hits)

    # Exact equivalence for find_mismatched_positions (0..3 mismatches)
    word = "ATGGCTAGCAAAGGAGAAGA"
    small_hay = "".join(rng.choices("ACGT", k=600))
    small_hay = small_hay[:50] + word + small_hay[70:150] + ("T" + word[1:]) + small_hay[170:260] + ("TC" + word[2:]) + small_hay[280:]
    for mm in (0, 1, 2, 3):
        lim = len(small_hay) - len(word) + 1
        assert engines.find_mismatched_positions(small_hay, word, lim, mm) == _brute_find_mismatches(small_hay, word, lim, mm)

    # Fast 100 kb pigeonhole 2-mismatch scan (< 1.0s)
    t1 = perf_counter()
    mm_hits = engines.find_mismatched_positions(big_seq + word, word, len(big_seq) + 1, 2)
    assert (perf_counter() - t1) < 1.0
    assert any(pos == len(big_seq) and m == 0 for pos, m in mm_hits)

    # Streaming selective FASTA loading only retains requested subjects
    fa = tmp_path / "panel.fa"
    fa.write_text(
        "".join(f">rec_{i} synthetic description\n{'ACGT' * 50}\n" for i in range(50)),
        encoding="utf-8",
    )
    loaded = references.load_panel_sequences(fa, needed_subjects={"rec_7", "rec_42"})
    assert set(loaded) == {"rec_7", "rec_42"} and len(loaded["rec_7"]) == 200


# ---------------------------------------------------------------------------
# 4. Schema v6 -> v7 Incremental Migration & Real-Time Background Job Progress
# ---------------------------------------------------------------------------


@pytest.mark.recovery
def test_v6_to_v7_migration_and_job_progress_lifecycle(tmp_path: Path) -> None:
    db_path = tmp_path / "workspace.sqlite3"
    with sqlite3.connect(db_path) as db:
        for version, sql in enumerate(schema.MIGRATIONS[:6], start=1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(?, '2026-11-28T00:00:00Z')", (version,))
        db.execute("PRAGMA user_version = 6")
        db.execute(
            "INSERT INTO projects(id,name,description,revision,created_at,archived) VALUES(?,?,?,?,?,?)",
            ("p_v6", "Legacy v6 project", "", 1, "2026-11-28T00:00:00Z", 0),
        )
        db.execute(
            "INSERT INTO jobs(id,project_id,kind,state,payload_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            ("job_v6", "p_v6", "primer_design", "succeeded", "{}", "2026-11-28T00:00:00Z", "2026-11-28T00:00:00Z"),
        )

    store = Store(tmp_path)
    store.initialize()
    with store.tx() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        assert [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
        legacy = jobs.envelope(jobs.require_job(db, "job_v6"))
        assert legacy["progress_percent"] == 100 and legacy["stage"] == "completed"

    # Full lifecycle progress API check
    with make_client(tmp_path / "live", worker=False) as c:
        live_store = Store(tmp_path / "live")
        pid = ok(c.post(f"{BASE}/projects", json={"name": "ProgressProject"}), 201)["id"]
        submitted = jobs.submit(live_store, "primer_design", pid, {"template": {"revision": 1}})
        assert submitted["progress_percent"] == 0 and submitted["stage"] == "queued" and submitted["progress"] is None

        claimed = jobs.claim(live_store)
        assert claimed is not None
        running = ok(c.get(submitted["status_url"]))
        assert running["state"] == "running" and running["progress_percent"] == 10 and running["stage"] == "starting" and running["progress"] == 10

        jobs.update_progress(live_store, submitted["job_id"], 65, "running_primer3")
        mid = ok(c.get(submitted["status_url"]))
        assert mid["progress_percent"] == 65 and mid["progress"] == 65 and mid["stage"] == "running_primer3"

        jobs.finalize(live_store, claimed, result={"candidates": [{"forward": {"sequence": "AC"}, "reverse": {"sequence": "TG"}}]})
        done = ok(c.get(submitted["status_url"]))
        assert done["state"] == "succeeded" and done["progress_percent"] == 100 and done["progress"] == 100 and done["stage"] == "completed"
