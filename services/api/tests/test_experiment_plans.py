"""End-to-end tests for persistent Experiment Plans, full CLI module control, MCP tools/resources/prompts, and multi-format distribution packs."""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import struct
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openmollab import app as app_mod
from openmollab import cli as cli_mod
from openmollab import mcp_server, schema
from openmollab.storage import Store

REPO_ROOT = Path(__file__).resolve().parents[3]
BASE = "/api/v1"
SHORT_PROTEIN = "MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKRHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNR"


def _make_client(tmp_path: Path):
    application = app_mod.create_app(tmp_path, token="test-plans-token", start_worker=False)
    c = TestClient(application, base_url="http://127.0.0.1:8000")
    c.headers["Authorization"] = "Bearer test-plans-token"
    return c


def _ok(resp, expected: int = 200) -> dict:
    assert resp.status_code == expected, f"Expected {expected}, got {resp.status_code}: {resp.text[:400]}"
    return resp.json()


def _run_cli(monkeypatch, capsys, root: Path, argv: list[str]) -> dict:
    monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(root), *argv])
    try:
        rc = cli_mod.main()
        assert rc in (0, None), f"CLI exited {rc} for {argv}"
    except SystemExit as exc:
        assert exc.code == 0, f"CLI exited {exc.code} for {argv}: {capsys.readouterr()}"
    out = capsys.readouterr().out.strip()
    return json.loads(out)


def _synthetic_ab1(seq: str = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGT") -> bytes:
    """Build a valid minimal ABIF .ab1 file for deterministic single-trace CLI testing."""
    n = len(seq)
    n_pts = n * 10
    order = b"GATC"
    traces = {b"G": [20] * n_pts, b"A": [20] * n_pts, b"T": [20] * n_pts, b"C": [20] * n_pts}
    ploc = []
    for i, ch in enumerate(seq):
        peak = i * 10 + 5
        ploc.append(peak)
        key = ch.encode("ascii")
        for offset, h in ((-2, 200), (-1, 600), (0, 1200), (1, 600), (2, 200)):
            traces[key][peak + offset] = h
    pcon = bytes([40] * n)
    pbases = seq.encode("ascii")

    entries: list[tuple[bytes, int, int, int, int, bytes]] = [
        (b"FWO_", 1, 2, 1, 4, order),
        (b"PBAS", 1, 2, 1, n, pbases),
        (b"PCON", 1, 2, 1, n, pcon),
        (b"PLOC", 1, 4, 2, n, struct.pack(f">{n}h", *ploc)),
        (b"DATA", 9, 4, 2, n_pts, struct.pack(f">{n_pts}h", *traces[b"G"])),
        (b"DATA", 10, 4, 2, n_pts, struct.pack(f">{n_pts}h", *traces[b"A"])),
        (b"DATA", 11, 4, 2, n_pts, struct.pack(f">{n_pts}h", *traces[b"T"])),
        (b"DATA", 12, 4, 2, n_pts, struct.pack(f">{n_pts}h", *traces[b"C"])),
    ]
    header_size = 128
    data_chunks = bytearray()
    dir_entries = bytearray()
    for tag, number, elem_type, elem_size, count, payload in entries:
        data_size = len(payload)
        if data_size <= 4:
            padded = payload.ljust(4, b"\x00")
            val_or_offset = struct.unpack(">I", padded)[0]
        else:
            val_or_offset = header_size + len(data_chunks)
            data_chunks.extend(payload)
        dir_entries.extend(struct.pack(">4sIHHIIII", tag, number, elem_type, elem_size, count, data_size, val_or_offset, 0))

    dir_offset = header_size + len(data_chunks)
    header = bytearray(header_size)
    header[0:4] = b"ABIF"
    struct.pack_into(">H", header, 4, 101)
    struct.pack_into(">4sIHHIIII", header, 6, b"tdir", 1, 1023, 28, len(entries), len(dir_entries), dir_offset, 0)
    return bytes(header) + bytes(data_chunks) + bytes(dir_entries)


def _sample_compose_recipe() -> dict:
    return {
        "schema": "openmollab.experiment-plan-recipe/v1",
        "title": "His-eGFP pET-28a Cloning & Complete Wet-Lab Plan",
        "objective": "Codon-optimize truncated eGFP, Gibson assemble into pET-28a(+), prepare PCR/assembly/resuspension/buffer/IPTG/plate plan.",
        "tags": ["cloning", "wetlab", "e2e"],
        "notes": "Verify colonies by colony PCR and whole-plasmid Nanopore sequencing.",
        "steps": [
            {
                "id": "vec",
                "title": "Import pET-28a(+) Preset Backbone",
                "action": "preset_vector",
                "params": {"vector_id": "pet28a", "name": "pET28a_Backbone"},
                "instructions": ["Retrieve pET-28a(+) plasmid miniprep stock from -20 °C box A1."],
            },
            {
                "id": "opt",
                "title": "Codon-Optimize His-eGFP Insert (E. coli)",
                "action": "codon_optimize",
                "params": {
                    "protein_sequence": SHORT_PROTEIN,
                    "host": "ecoli",
                    "avoid_enzymes": ["BsaI", "EcoRI"],
                    "include_stop": True,
                    "save_to_project": True,
                    "construct_name": "eGFP_Opt_CDS",
                },
            },
            {
                "id": "asm",
                "title": "Design Gibson Assembly Primers & Construct",
                "action": "gibson",
                "params": {
                    "parts": [
                        {"name": "pET28a_Backbone", "sequence_id": {"$ref": "vec.record.id"}},
                        {"name": "eGFP_Opt_CDS", "sequence": {"$ref": "opt.dna_sequence"}},
                    ],
                    "circular": True,
                    "adaptive_overlap": True,
                    "save_to_project": True,
                    "construct_name": "pET28a_His_eGFP",
                },
                "instructions": ["Order Gibson primers at 25 nmol standard desalt scale."],
            },
            {
                "id": "pcr_mix",
                "title": "Prepare Q5 High-Fidelity PCR Master Mix",
                "action": "pcr_mix",
                "params": {
                    "polymerase": "Q5",
                    "forward_tm_c": 61.5,
                    "reverse_tm_c": 62.0,
                    "amplicon_length_bp": 420,
                    "reaction_volume_ul": 25.0,
                    "reaction_count": 4,
                    "extra_reactions": 1.0,
                },
                "instructions": ["Thaw Q5 2X Master Mix on ice and mix gently by inversion."],
            },
            {
                "id": "asm_mix",
                "title": "Calculate 2:1 Gibson Assembly Mix",
                "action": "assembly_mix",
                "params": {
                    "method": "gibson",
                    "vector_name": "pET28a_Backbone",
                    "vector_length_bp": {"$ref": "vec.record.length"},
                    "vector_conc_ng_ul": 50.0,
                    "vector_mass_ng": 50.0,
                    "inserts": [{"name": "eGFP_Opt_CDS", "length_bp": 378, "conc_ng_ul": 35.0, "molar_ratio": 2.0}],
                    "total_volume_ul": 20.0,
                },
            },
            {
                "id": "oligos",
                "title": "Resuspend All Cloning Oligos to 100 uM Stock",
                "action": "oligo_calc",
                "params": {
                    "auto_oligos_from_previous_steps": True,
                    "default_yield_nmol": 25.0,
                    "target_stock_um": 100.0,
                    "working_stock_um": 10.0,
                    "working_volume_ul": 100.0,
                },
            },
            {
                "id": "buf",
                "title": "Prepare 1 L of 50x TAE Electrophoresis Buffer",
                "action": "bench_buffer",
                "params": {"buffer_id": "50x_tae", "target_volume_ml": 1000.0},
            },
            {
                "id": "iptg",
                "title": "Prepare 1 M IPTG Inducer Stock (10 mL)",
                "action": "bench_solution",
                "params": {
                    "mode": "mass_prep",
                    "molecular_weight_g_mol": 238.3,
                    "target_conc": 1.0,
                    "target_conc_unit": "M",
                    "target_volume": 10.0,
                    "target_volume_unit": "mL",
                },
            },
            {
                "id": "plate",
                "title": "Generate 96-Well Colony PCR Plate Layout",
                "action": "plate_layout",
                "params": {
                    "title": "pET28a-eGFP Colony Screen",
                    "plate_format": "96",
                    "samples": [
                        {"sample_name": "Clone_1", "assay_name": "eGFP_Check", "replicates": 2, "master_mix_ul": 23.0, "template_ul": 2.0},
                        {"sample_name": "Clone_2", "assay_name": "eGFP_Check", "replicates": 2, "master_mix_ul": 23.0, "template_ul": 2.0},
                        {"sample_name": "NTC", "assay_name": "eGFP_Check", "role": "ntc", "replicates": 2, "master_mix_ul": 23.0, "template_ul": 0.0},
                    ],
                },
            },
            {
                "id": "verify_primers",
                "title": "Match Lab Universal Sequencing Primers",
                "action": "universal_primers",
                "params": {"sequence_id": {"$ref": "asm.saved_sequence.id"}},
            },
            {
                "id": "save_pair",
                "title": "Save Colony Check Primer Pair to Project Library",
                "action": "save_primer_pair",
                "params": {
                    "name": "eGFP_ColonyCheck",
                    "forward": "ATGGCTAGCAAAGGAGAAGAA",
                    "reverse": "TTATTTGTATAGTTCATCCATGCC",
                    "tags": ["colony-pcr", "plan"],
                },
            },
            {
                "id": "transform",
                "title": "Heat-Shock Transformation into BL21(DE3)",
                "action": "manual_step",
                "params": {
                    "summary": "Transform 2 uL Gibson mix into 50 uL competent cells; recover 1 h at 37 °C in 500 uL SOC; plate on LB+Kan50.",
                    "temperature_c": 42,
                    "duration_min": 65,
                },
                "instructions": ["Incubate on ice 30 min -> 42 °C 45 s -> ice 2 min -> SOC 37 °C 60 min."],
            },
        ],
    }


@pytest.mark.contract
def test_schema_v8_to_v9_migration_preserves_legacy_data(tmp_path):
    db_file = tmp_path / "workspace.sqlite3"
    with sqlite3.connect(db_file) as db:
        for ver, sql in enumerate(schema.MIGRATIONS[:8], 1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations VALUES (?, '2026-11-28T00:00:00Z')", (ver,))
        db.execute("PRAGMA user_version = 8")
        db.execute(
            "INSERT INTO projects(id,name,description,revision,created_at,archived) VALUES(?,?,?,?,?,?)",
            ("p_v8", "Legacy v8 Project", "", 1, "2026-11-28T00:00:00Z", 0),
        )
    store = Store(tmp_path)
    store.initialize()
    with store.tx() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 17
        assert [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")] == list(range(1, 18))
        tbl = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='experiment_plans'").fetchone()
        assert tbl is not None
        proj = db.execute("SELECT name FROM projects WHERE id='p_v8'").fetchone()
        assert proj is not None and proj["name"] == "Legacy v8 Project"


@pytest.mark.contract
def test_experiment_plan_compose_pipeline_all_8_exports_and_guards(tmp_path):
    with _make_client(tmp_path) as c:
        caps = _ok(c.get(f"{BASE}/capabilities"))
        assert caps["experiment_plans"]["available"] is True
        assert set(caps["experiment_plans"]["export_formats"]) == {
            "html", "markdown", "json", "oligos_csv", "reagents_csv",
            "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip",
        }

        pid = _ok(c.post(f"{BASE}/projects", json={"name": "Cloning & Wetlab Plan Project"}), 201)["id"]
        plan = _ok(c.post(f"{BASE}/projects/{pid}/plans/compose", json=_sample_compose_recipe()))
        plan_id = plan["plan_id"]

        assert plan["schema"] == "openmollab.experiment-plan/v1"
        assert plan["validation"] == "untested"
        assert len(plan["steps"]) == 12
        assert len(plan["oligos"]) >= 4
        assert len(plan["reagent_tables"]) >= 4  # pcr_mix, assembly_mix, bench_buffer, bench_solution
        assert len(plan["thermocycler_programs"]) >= 1
        assert len(plan["plate_layouts"]) == 1
        assert len(plan["linked_sequences"]) >= 2
        assert len(plan["linked_primer_pairs"]) == 1
        assert len(plan["plan_sha256"]) == 64

        listed = _ok(c.get(f"{BASE}/projects/{pid}/plans"))
        assert listed["count"] == 1 and listed["items"][0]["plan_id"] == plan_id
        fetched = _ok(c.get(f"{BASE}/projects/{pid}/plans/{plan_id}"))
        assert fetched["plan_sha256"] == plan["plan_sha256"]

        # Verify ALL 8 distribution export formats
        for fmt, expected_ct, marker in (
            ("html", "text/html", "<!DOCTYPE html>"),
            ("markdown", "text/markdown", "# His-eGFP pET-28a Cloning"),
            ("json", "application/json", '"openmollab.experiment-plan/v1"'),
            ("oligos_csv", "text/csv", "Sequence_5to3"),
            ("reagents_csv", "text/csv", "Master Mix"),
            ("plate_csv", "text/csv", "Clone_1"),
            ("opentrons_csv", "text/csv", "A1"),
        ):
            r = c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export", params={"format": fmt})
            assert r.status_code == 200, f"Export {fmt} failed: {r.text[:200]}"
            assert expected_ct in r.headers["content-type"]
            assert marker in r.text

        # Verify ZIP bundle & MANIFEST.json SHA-256 of EVERY file inside!
        rz = c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export", params={"format": "zip"})
        assert rz.status_code == 200
        assert "application/zip" in rz.headers["content-type"]
        with zipfile.ZipFile(io.BytesIO(rz.content)) as zf:
            names = set(zf.namelist())
            for req in ("README.txt", "protocol.html", "protocol.md", "protocol.json", "oligos.csv", "reagents.csv", "plate_layout.csv", "plate_opentrons.csv", "plate_map.svg", "MANIFEST.json"):
                assert req in names, f"Missing {req} in distribution ZIP: {sorted(names)}"
            seq_fastas = [n for n in names if n.startswith("sequences/") and n.endswith(".fasta")]
            seq_gbs = [n for n in names if n.startswith("sequences/") and n.endswith(".gb")]
            assert len(seq_fastas) >= 2 and len(seq_gbs) >= 2
            manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
            assert manifest["plan_id"] == plan_id
            assert manifest["validation"] == "untested"
            for entry in manifest["files"]:
                actual_bytes = zf.read(entry["path"])
                assert len(actual_bytes) == entry["bytes"]
                assert hashlib.sha256(actual_bytes).hexdigest() == entry["sha256"]

        # Verify CSV formula-injection neutralization on malicious oligo/reagent labels
        inj_plan = _ok(c.post(f"{BASE}/projects/{pid}/plans", json={
            "title": "=HYPERLINK(\"http://evil\",\"Click\")",
            "oligos": [{"name": "=CMD()", "sequence": "ATGGCTAGCAAAGGAGAAGAA", "notes": "+1+1"}],
            "reagent_tables": [{"title": "@SUM(A1:A2)", "category": "buffer", "rows": [{"component": "-1+2", "amount": "=10", "final_conc": "1x", "notes": "@evil"}]}],
        }))
        inj_oligos = c.get(f"{BASE}/projects/{pid}/plans/{inj_plan['plan_id']}/export", params={"format": "oligos_csv"}).text
        assert "'=CMD()" in inj_oligos and "'+1+1" in inj_oligos
        inj_reag = c.get(f"{BASE}/projects/{pid}/plans/{inj_plan['plan_id']}/export", params={"format": "reagents_csv"}).text
        assert "'@SUM(A1:A2)" in inj_reag and "'-1+2" in inj_reag and "'=10" in inj_reag

        # Verify from-pipeline creates persistent plan with oligos, mixes, and saved plasmid
        pipe_plan = _ok(c.post(f"{BASE}/projects/{pid}/plans/from-pipeline", json={
            "pipeline": "gene-to-plasmid",
            "title": "Pipeline Saved His-eGFP",
            "params": {
                "gene_name": "eGFP_Short",
                "protein_sequence": SHORT_PROTEIN,
                "vector_preset_id": "pet28a",
                "host": "ecoli",
                "cloning_method": "gibson",
            },
        }))
        assert pipe_plan["source_kind"] == "pipeline"
        assert len(pipe_plan["oligos"]) >= 2
        assert len(pipe_plan["reagent_tables"]) >= 1
        assert len(pipe_plan["linked_sequences"]) >= 1

        # Delete plan works on active project, archived project blocks all writes (409 PROJECT_ARCHIVED)
        del_res = _ok(c.delete(f"{BASE}/projects/{pid}/plans/{inj_plan['plan_id']}"))
        assert del_res["deleted"] is True

        proj_rec = _ok(c.get(f"{BASE}/projects/{pid}"))
        _ok(c.patch(f"{BASE}/projects/{pid}", json={"expected_revision": proj_rec["revision"], "archived": True}))
        for method, url, body in (
            ("POST", f"{BASE}/projects/{pid}/plans", {"title": "Blocked"}),
            ("POST", f"{BASE}/projects/{pid}/plans/compose", _sample_compose_recipe()),
            ("DELETE", f"{BASE}/projects/{pid}/plans/{plan_id}", None),
        ):
            resp = c.request(method, url, json=body) if body is not None else c.request(method, url)
            assert resp.status_code == 409 and resp.json()["error"]["code"] == "PROJECT_ARCHIVED"


@pytest.mark.contract
def test_full_cli_and_mcp_experiment_plans_and_gap_commands(tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_sample_compose_recipe()), encoding="utf-8")

    # 1. CLI plan actions / compose / list / get / export / delete
    actions_doc = _run_cli(monkeypatch, capsys, ws, ["plan", "actions"])
    assert "pcr_mix" in actions_doc["actions"] and "bench_buffer" in actions_doc["actions"]
    assert "zip" in actions_doc["export_formats"]

    composed = _run_cli(monkeypatch, capsys, ws, ["plan", "compose", "--project-name", "CLI Full Plan Project", "--spec", str(recipe_path)])
    pid = composed["project_id"]
    plan_id = composed["plan_id"]
    assert composed["created_by"] == "ai_cli" and len(composed["steps"]) == 12

    listed = _run_cli(monkeypatch, capsys, ws, ["plan", "list", "--project", pid])
    assert listed["count"] == 1
    got = _run_cli(monkeypatch, capsys, ws, ["plan", "get", "--project", pid, "--plan-id", plan_id])
    assert got["plan_sha256"] == composed["plan_sha256"]

    zip_out = tmp_path / "cli-pack.zip"
    exp_zip = _run_cli(monkeypatch, capsys, ws, ["plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "zip", "--out", str(zip_out)])
    assert exp_zip["exported"] is True and zip_out.is_file()
    with zipfile.ZipFile(zip_out) as zf:
        assert "MANIFEST.json" in zf.namelist() and "protocol.html" in zf.namelist()

    md_inline = _run_cli(monkeypatch, capsys, ws, ["plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "markdown"])
    assert "# His-eGFP pET-28a Cloning" in md_inline["text"]

    # 2. CLI pipeline --save-plan
    pipe_spec = tmp_path / "pipe.json"
    pipe_spec.write_text(json.dumps({
        "gene_name": "eGFP_CLI",
        "protein_sequence": SHORT_PROTEIN,
        "vector_preset_id": "puc19",
        "host": "ecoli",
        "cloning_method": "gibson",
    }), encoding="utf-8")
    pipe_res = _run_cli(monkeypatch, capsys, ws, [
        "pipeline", "gene-to-plasmid", "--spec", str(pipe_spec),
        "--save-project", pid, "--save-plan-title", "CLI Saved Pipeline Protocol",
    ])
    assert pipe_res["saved_plan"]["title"] == "CLI Saved Pipeline Protocol"

    # 3. CLI gap-filling commands: primer-pairs, sanger-trace, qpcr-analyze, environment
    saved_pair = _run_cli(monkeypatch, capsys, ws, [
        "primer-pairs", "save", "--project", pid, "--name", "CLI_CheckPair",
        "--forward", "GCTAGCAAAGGAGAAGAACT", "--reverse", "CTTGTACAGCTCGTCCATGC", "--tag", "cli",
    ])
    assert saved_pair["created"] is True
    pairs_list = _run_cli(monkeypatch, capsys, ws, ["primer-pairs", "list", "--project", pid])
    assert pairs_list["total"] >= 2
    csv_out = tmp_path / "pairs.csv"
    csv_res = _run_cli(monkeypatch, capsys, ws, ["primer-pairs", "export-csv", "--project", pid, "--out", str(csv_out)])
    assert csv_out.is_file() and "CLI_CheckPair-F" in csv_out.read_text("utf-8")
    assert len(csv_res["sha256"]) == 64

    ab1_path = tmp_path / "synthetic.ab1"
    ab1_path.write_bytes(_synthetic_ab1())
    trace = _run_cli(monkeypatch, capsys, ws, ["sanger-trace", "--ab1", str(ab1_path)])
    assert len(trace["base_calls"]) == 102 and trace["validation"] == "not_assessed"

    qpcr_res = _run_cli(monkeypatch, capsys, ws, ["qpcr-analyze", "--spec", str(REPO_ROOT / "examples" / "qpcr-batch-a.json")])
    assert qpcr_res["analysis_version"] == "qpcr-observed-wells-v1" and len(qpcr_res["source_sha256"]) == 64

    env_res = _run_cli(monkeypatch, capsys, ws, ["environment"])
    assert env_res["network"] is False and env_res["engines"]["primer3"]["available"] is True

    # 4. MCP Tools, Resources, and 5th SOP Prompt against the EXACT SAME SQLite workspace!
    srv = mcp_server.MCPServer(ws)
    tools = {t["name"] for t in srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    for expected_tool in ("list_experiment_plans", "get_experiment_plan", "compose_experiment_plan", "save_pipeline_as_plan", "export_experiment_plan"):
        assert expected_tool in tools

    def _call(tool_name: str, arguments: dict) -> dict:
        resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}})
        assert "error" not in resp and not resp["result"].get("isError"), f"MCP {tool_name} failed: {resp}"
        return json.loads(resp["result"]["content"][0]["text"])

    mcp_list = _call("list_experiment_plans", {"project_id": pid})
    assert mcp_list["count"] == 2
    mcp_get = _call("get_experiment_plan", {"project_id": pid, "plan_id": plan_id})
    assert mcp_get["plan_sha256"] == composed["plan_sha256"]

    mcp_composed = _call("compose_experiment_plan", {
        "project_name": "MCP Direct Plan Project",
        "title": "MCP Bench Mix Protocol",
        "steps": [
            {"id": "mix", "action": "pcr_mix", "params": {"polymerase": "Q5", "forward_tm_c": 60.0, "reverse_tm_c": 61.0, "amplicon_length_bp": 800}},
            {"id": "buf", "action": "bench_buffer", "params": {"buffer_id": "1x_pbs", "target_volume_ml": 500.0}},
        ],
    })
    assert mcp_composed["created_by"] == "mcp" and len(mcp_composed["reagent_tables"]) == 2

    mcp_zip = tmp_path / "mcp-pack.zip"
    mcp_exp = _call("export_experiment_plan", {
        "project_id": mcp_composed["project_id"],
        "plan_id": mcp_composed["plan_id"],
        "format": "zip",
        "output_path": str(mcp_zip),
    })
    assert mcp_exp["exported"] is True and mcp_zip.is_file()

    # MCP Resources for plans & project counts
    res_plans = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": f"openmollab://projects/{pid}/plans"}})
    plans_doc = json.loads(res_plans["result"]["contents"][0]["text"])
    assert plans_doc["total"] == 2
    res_detail = srv.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": f"openmollab://projects/{pid}/plans/{plan_id}"}})
    assert json.loads(res_detail["result"]["contents"][0]["text"])["plan"]["plan_id"] == plan_id
    res_proj = srv.handle_message({"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": f"openmollab://projects/{pid}"}})
    assert json.loads(res_proj["result"]["contents"][0]["text"])["counts"]["experiment_plans"] == 2

    # MCP Prompt #5
    prompt_resp = srv.handle_message({
        "jsonrpc": "2.0", "id": 6, "method": "prompts/get",
        "params": {"name": "full-experiment-plan-protocol", "arguments": {"project_name": "Demo"}},
    })
    assert "compose_experiment_plan" in prompt_resp["result"]["messages"][0]["content"]["text"]

    # 5. Persistent Experiment To-Do List (auto-generated + toggle + add + delete + HTML/MD/CSV/ZIP exports across HTTP/CLI/MCP)
    assert len(got["todo_list"]) >= 4 and got["todo_summary"]["total"] == len(got["todo_list"])
    first_todo_id = got["todo_list"][0]["id"]

    toggled_cli = _run_cli(monkeypatch, capsys, ws, [
        "plan", "todo-toggle", "--project", pid, "--plan-id", plan_id, "--todo-id", first_todo_id, "--done",
    ])
    assert toggled_cli["todo_summary"]["done"] == 1
    assert toggled_cli["todo_list"][0]["done"] is True and toggled_cli["todo_list"][0]["completed_at"]

    added_cli = _run_cli(monkeypatch, capsys, ws, [
        "plan", "todo-add", "--project", pid, "--plan-id", plan_id,
        "--title", "提前预冷高速离心机至 4°C", "--phase", "prep", "--badge", "4°C", "--detail", "质粒抽提前准备",
    ])
    assert added_cli["todo_summary"]["total"] == len(got["todo_list"]) + 1
    custom_id = added_cli["todo_list"][-1]["id"]

    todo_html_exp = _run_cli(monkeypatch, capsys, ws, [
        "plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "todo_html",
    ])
    assert "todo-row done" in todo_html_exp["text"] and "提前预冷高速离心机至 4°C" in todo_html_exp["text"]
    todo_md_exp = _run_cli(monkeypatch, capsys, ws, [
        "plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "todo_markdown",
    ])
    assert "- [x] " in todo_md_exp["text"] and "- [ ] 提前预冷高速离心机至 4°C" in todo_md_exp["text"]
    todo_csv_exp = _run_cli(monkeypatch, capsys, ws, [
        "plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "todo_csv",
    ])
    assert "Done,Phase,Task" in todo_csv_exp["text"] and "YES," in todo_csv_exp["text"]

    # ZIP bundle automatically includes todo-checklist.html and todo-checklist.md
    zip_out2 = tmp_path / "cli-pack-todo.zip"
    _run_cli(monkeypatch, capsys, ws, ["plan", "export", "--project", pid, "--plan-id", plan_id, "--format", "zip", "--out", str(zip_out2)])
    with zipfile.ZipFile(zip_out2) as zf2:
        names2 = set(zf2.namelist())
        assert "todo-checklist.html" in names2 and "todo-checklist.md" in names2

    # MCP update_plan_todo (toggle + delete) & HTTP routes
    assert "update_plan_todo" in tools
    mcp_del = _call("update_plan_todo", {"project_id": pid, "plan_id": plan_id, "action": "delete", "todo_id": custom_id})
    assert mcp_del["todo_summary"]["total"] == len(got["todo_list"])

    with _make_client(ws) as http_c:
        r_add = _ok(http_c.post(f"{BASE}/projects/{pid}/plans/{plan_id}/todos", json={"title": "记录胶图曝光参数", "phase": "verification", "badge": "凝胶"}))
        new_tid = r_add["todo_list"][-1]["id"]
        r_tog = _ok(http_c.patch(f"{BASE}/projects/{pid}/plans/{plan_id}/todos/{new_tid}", json={"done": True}))
        assert r_tog["todo_summary"]["done"] == 2
        r_exp = http_c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export?format=todo_html")
        assert r_exp.status_code == 200 and "记录胶图曝光参数" in r_exp.text

        # Archive a qPCR measurement run and link it directly to the verification to-do item
        qpcr_sample = (Path(__file__).resolve().parents[3] / "examples" / "qpcr-batch-a.json").read_bytes()
        ev_res = _ok(
            http_c.post(
                f"{BASE}/projects/{pid}/evidence-runs",
                data={"kind": "qpcr", "label": "Bench_QC_Plate_1"},
                files={"file": ("qpcr-batch-a.json", qpcr_sample, "application/json")},
            ),
            201,
        )
        ev_id = ev_res["id"]
        r_link = _ok(
            http_c.patch(
                f"{BASE}/projects/{pid}/plans/{plan_id}/todos/{new_tid}",
                json={"linked_evidence_run_id": ev_id},
            )
        )
        linked_item = next(it for it in r_link["todo_list"] if it["id"] == new_tid)
        assert linked_item["linked_evidence_run_id"] == ev_id
        assert "Bench_QC_Plate_1" in linked_item["linked_evidence_summary"]
        assert linked_item["done"] is True

        # Linked evidence propagates into To-Do HTML, Markdown, and CSV exports
        assert "Bench_QC_Plate_1" in http_c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export?format=todo_html").text
        assert "Bench_QC_Plate_1" in http_c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export?format=todo_markdown").text
        assert "Bench_QC_Plate_1" in http_c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export?format=todo_csv").text

        # Unlink via MCP & re-link via CLI
        mcp_unlinked = _call("update_plan_todo", {"project_id": pid, "plan_id": plan_id, "action": "toggle", "todo_id": new_tid, "clear_evidence_link": True})
        assert next(it for it in mcp_unlinked["todo_list"] if it["id"] == new_tid)["linked_evidence_run_id"] is None

        cli_relinked = _run_cli(monkeypatch, capsys, ws, [
            "plan", "todo-toggle", "--project", pid, "--plan-id", plan_id, "--todo-id", new_tid, "--evidence-run-id", ev_id,
        ])
        assert next(it for it in cli_relinked["todo_list"] if it["id"] == new_tid)["linked_evidence_run_id"] == ev_id

        r_del = _ok(http_c.delete(f"{BASE}/projects/{pid}/plans/{plan_id}/todos/{new_tid}"))
        assert r_del["todo_summary"]["done"] == 1


def test_checklist_mutations_refresh_digest_and_preserve_empty_list(tmp_path: Path):
    from openmollab import experiment_plans as plans
    from openmollab.storage import ApiError, canonical, sha256

    store = Store(tmp_path)
    store.initialize()
    with store.tx(write=True) as db:
        db.execute("INSERT INTO projects(id,name,description,created_at) VALUES('p','Test','','0')")
    created = plans.create_plan(store, "p", plans.PlanCreateInput.model_validate({
        "title": "Review notes", "qc_checklist": [{"item": "Check title"}],
        "todo_list": [{"id": "first", "title": "Proofread", "phase": "custom"}],
    }))
    plan_id = created["plan_id"]

    def check(snapshot, expected_count):
        digest = sha256(canonical({key: val for key, val in snapshot.items() if key != "plan_sha256"}))
        assert snapshot["plan_sha256"] == digest
        assert snapshot["todo_summary"]["total"] == len(snapshot["todo_list"]) == expected_count
        assert plans.get_plan(store, "p", plan_id) == snapshot
        summary = plans.list_plans(store, "p")["items"][0]
        assert summary["plan_sha256"] == digest and summary["todo_summary"] == snapshot["todo_summary"]
        assert json.loads(plans.export_plan_bytes(store, "p", plan_id, "json")[0]) == snapshot

    check(created, 1)
    check(plans.toggle_plan_todo(store, "p", plan_id, "first", True), 1)
    empty = plans.delete_plan_todo(store, "p", plan_id, "first")
    check(empty, 0)
    with pytest.raises(ApiError) as caught:
        plans.add_plan_todo(store, "p", plan_id, plans.TodoAddInput(title="   "))
    assert caught.value.code == "INVALID_TODO_TITLE"
    check(empty, 0)
    check(plans.add_plan_todo(store, "p", plan_id, plans.TodoAddInput(title="Archive notes")), 1)
