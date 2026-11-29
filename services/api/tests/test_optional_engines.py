"""Contract tests verifying graceful, friendly degradation when optional primer3-py is not installed."""
from __future__ import annotations

import builtins
import json
import sys
from importlib import metadata as importlib_metadata

import pytest
from fastapi.testclient import TestClient

from openmollab import cli, mcp_server, thermo
from openmollab.app import create_app

TOKEN = "test-optional-engine-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Host": "127.0.0.1:8765"}


@pytest.fixture
def block_primer3(monkeypatch, tmp_path):
    """Simulate a core-only install (uv sync without --extra engines) where primer3-py is absent."""
    for mod_name in [name for name in list(sys.modules) if name == "primer3" or name.startswith("primer3.")]:
        monkeypatch.delitem(sys.modules, mod_name, raising=False)

    real_import = builtins.__import__

    def _blocked_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "primer3" or name.startswith("primer3."):
            raise ModuleNotFoundError("No module named 'primer3'", name="primer3")
        return real_import(name, globals, locals, fromlist, level)

    real_distribution = importlib_metadata.distribution

    def _blocked_distribution(name: str):
        if name == "primer3-py":
            raise importlib_metadata.PackageNotFoundError(name)
        return real_distribution(name)

    empty_dir = tmp_path / "no-primer3-bin"
    empty_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(builtins, "__import__", _blocked_import)
    monkeypatch.setattr(importlib_metadata, "distribution", _blocked_distribution)
    monkeypatch.setenv("OPENMOLLAB_PRIMER3_BIN_DIR", str(empty_dir))


@pytest.mark.contract
def test_thermo_raises_friendly_optional_engine_error_and_keeps_long_zuker_working(block_primer3):
    with pytest.raises(thermo.OptionalEngineUnavailableError) as exc_tm:
        thermo.safe_calc_tm("ATGGCTAGCAAAGGAGAAGA")
    assert exc_tm.value.code == "PRIMER3_UNAVAILABLE"
    assert exc_tm.value.details["optional_extra"] == "engines"
    assert "未安装可选引擎" in str(exc_tm.value)
    assert "engines" in str(exc_tm.value)

    for fn, args in (
        (thermo.primer3_py_identity, ()),
        (thermo.safe_calc_hairpin, ("ATGGCTAGCAAAGGAGAAGA",)),
        (thermo.safe_calc_homodimer, ("ATGGCTAGCAAAGGAGAAGA",)),
        (thermo.safe_calc_heterodimer, ("ATGGCTAGCAAAGGAGAAGA", "TTCTTCTCCTTTGCTAGCCA")),
        (thermo.safe_calc_end_stability, ("ATGGCTAGCAAAGGAGAAGA", "TTCTTCTCCTTTGCTAGCCA")),
    ):
        with pytest.raises(thermo.OptionalEngineUnavailableError):
            fn(*args)

    # Full-chain >60 bp Zuker MFE folding is pure Python/NumPy and keeps working without primer3-py.
    long_oligo = "GCGCGCGCATATAT" + ("A" * 40) + "ATATATGCGCGCGC"  # 68 nt with terminal stem
    hp_long = thermo.safe_calc_hairpin(long_oligo)
    assert hp_long.full_chain is True
    assert hp_long.structure_found is True
    assert hp_long.dg < 0

    hd_long = thermo.safe_calc_homodimer(long_oligo)
    assert hd_long.full_chain is True


@pytest.mark.contract
def test_http_cli_and_mcp_return_friendly_503_without_primer3(tmp_path, monkeypatch, capsys, block_primer3):
    ws = tmp_path / "ws"
    app = create_app(ws, TOKEN)
    with TestClient(app, headers=HEADERS) as client:
        # 1. Core endpoints work cleanly without primer3-py
        assert client.get("/health/live").status_code == 200
        caps = client.get("/api/v1/capabilities")
        assert caps.status_code == 200
        cap_body = caps.json()
        assert cap_body["primer3"]["available"] is False
        assert cap_body["thermodynamics"]["available"] is False
        assert cap_body["thermodynamics"]["long_oligo_folding"]["available"] is True
        proj = client.post("/api/v1/projects", json={"name": "Core Only Project"})
        assert proj.status_code == 201
        bench = client.post(
            "/api/v1/tools/wetlab/solution",
            json={"mode": "mass_prep", "molecular_weight_g_mol": 121.14, "target_conc": 50, "target_conc_unit": "mM", "target_volume": 500, "target_volume_unit": "mL"},
        )
        assert bench.status_code == 200
        orfs = client.post("/api/v1/tools/orfs", json={"sequence": "ATG" + "GCT" * 35 + "TAA", "min_aa": 20})
        assert orfs.status_code == 200

        # 2. Primer3-dependent endpoints return clean HTTP 503 PRIMER3_UNAVAILABLE (NEVER 500 INTERNAL_ERROR!)
        part_a = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTC"
        part_b = "AGTGGAGAGGGTGAAGGTGATGCAACATACGGAAAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACA"
        gib = client.post(
            "/api/v1/tools/cloning/gibson",
            json={"parts": [{"name": "A", "sequence": part_a}, {"name": "B", "sequence": part_b}], "circular": True},
        )
        assert gib.status_code == 503, gib.text
        body = gib.json()
        assert body["error"]["code"] == "PRIMER3_UNAVAILABLE"
        assert body["error"]["details"]["optional_extra"] == "engines"
        assert "未安装可选引擎" in body["error"]["message"]

        pcr_mix_tm = client.post(
            "/api/v1/tools/wetlab/pcr-mix",
            json={"polymerase": "Q5", "forward_tm_c": 62.0, "reverse_tm_c": 63.0, "amplicon_length_bp": 500},
        )
        assert pcr_mix_tm.status_code == 200, pcr_mix_tm.text

        pcr_mix = client.post(
            "/api/v1/tools/wetlab/pcr-mix",
            json={"polymerase": "Q5", "forward_primer": "ATGGCTAGCAAAGGAGAAGA", "reverse_primer": "TTCTTCTCCTTTGCTAGCCA", "amplicon_length_bp": 500},
        )
        assert pcr_mix.status_code == 503, pcr_mix.text
        assert pcr_mix.json()["error"]["code"] == "PRIMER3_UNAVAILABLE"

        # Primer3 subprocess-backed workflow also surfaces clean 503 PRIMER3_UNAVAILABLE (not 422 or 500)
        long_tpl = (part_a + part_b) * 4
        nested = client.post(
            "/api/v1/tools/primers/nested",
            json={"sequence": long_tpl},
        )
        assert nested.status_code == 503, nested.text
        assert nested.json()["error"]["code"] == "PRIMER3_UNAVAILABLE"

    # 3. CLI exits cleanly with code 1 and friendly stderr (no raw Python traceback)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "openmollab",
            "--data-dir",
            str(ws),
            "gibson",
            "--part",
            f"A={part_a}",
            "--part",
            f"B={part_b}",
        ],
    )
    with pytest.raises(SystemExit) as exc_cli:
        cli.main()
    assert exc_cli.value.code == 1
    captured = capsys.readouterr()
    assert "PRIMER3_UNAVAILABLE" in captured.err
    assert "未安装可选引擎" in captured.err
    assert "Traceback" not in captured.err

    # 4. MCP returns structured JSON-RPC tool error with isError=True (no unhandled exception)
    srv = mcp_server.MCPServer(ws)
    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "design_gibson",
            "arguments": {"parts": [{"name": "A", "sequence": part_a}, {"name": "B", "sequence": part_b}], "circular": True},
        },
    })
    assert "error" not in resp
    assert resp["result"]["isError"] is True
    err_payload = json.loads(resp["result"]["content"][0]["text"])
    assert err_payload["error"]["code"] == "PRIMER3_UNAVAILABLE"
    assert err_payload["error"]["details"]["optional_extra"] == "engines"
