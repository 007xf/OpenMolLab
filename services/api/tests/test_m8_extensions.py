"""Milestone M8 regression tests: Real Gel Sizing, Lab Bench Toolkit, Auto Hot Backups, and Encrypted .omlp Packages."""
from __future__ import annotations

import base64
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from openmollab import backup, cli, mcp_server, package_crypto
from openmollab.storage import Store
from test_backend import BASE, ok
from test_backend import client as make_client

pytestmark = pytest.mark.contract


def _run_cli(monkeypatch, capsys, root: Path, argv: list[str]) -> dict[str, Any]:
    monkeypatch.setenv("OPENMOLLAB_DATA_DIR", str(root))
    monkeypatch.setattr(sys, "argv", ["openmollab", *argv])
    rc = cli.main()
    assert rc in (None, 0)
    return json.loads(capsys.readouterr().out)


def _mcp_tool(srv: mcp_server.MCPServer, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    resp = srv.handle_message({
        "jsonrpc": "2.0",
        "id": 88,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert resp is not None and "result" in resp, resp
    assert resp["result"].get("isError") is not True, resp
    return json.loads(resp["result"]["content"][0]["text"])


# ---------------------------------------------------------------------------
# 1. Real Electrophoresis Gel Photo Band Sizing & Calibration
# ---------------------------------------------------------------------------


def test_real_gel_sizing_ladders_regression_pchip_and_expected_matching(tmp_path: Path) -> None:
    with make_client(tmp_path, worker=False) as c:
        # 1a. Built-in ladder catalog
        ladders = ok(c.get(f"{BASE}/tools/gel/ladders"))
        assert ladders["preset_count"] >= 5
        ids = {item["id"] for item in ladders["items"]}
        assert {"neb_1kb_plus", "neb_1kb", "neb_100bp", "thermo_generuler_1kb_plus", "lambda_hindiii"} <= ids

        # 1b. Exact synthetic log-linear ladder: log10(bp) = 4.4 - 0.003 * (y - 50)
        well_y = 50.0
        bps = [10000, 5000, 3000, 1500, 1000, 500, 200]
        markers = [
            {"size_bp": bp, "y": round(well_y + (4.4 - math.log10(bp)) / 0.003, 4)}
            for bp in bps
        ]
        target_y_1200 = round(well_y + (4.4 - math.log10(1200.0)) / 0.003, 4)
        extrap_y_100 = round(well_y + (4.4 - math.log10(100.0)) / 0.003, 4)

        res = ok(c.post(f"{BASE}/tools/gel/size", json={
            "ladder_preset": "neb_1kb_plus",
            "well_y": well_y,
            "markers": markers,
            "samples": [
                {"lane": "=CMD()", "label": "+Amplicon_A", "y": target_y_1200},
                {"lane": "Lane 3", "label": "Small_Extrapolated", "y": extrap_y_100},
            ],
            "calibration_method": "auto",
            "expected_bands_bp": [1200, 2686],
            "tolerance_percent": 5.0,
        }))
        assert res["validation"] == "untested"
        assert res["calibration"]["log_linear"]["r_squared"] == pytest.approx(1.0, abs=1e-5)
        assert res["calibration"]["log_linear"]["rmse_log10"] < 1e-4
        assert len(res["calibration"]["marker_residuals"]) == len(bps)
        assert len(res["calibration"]["curve_points"]) == 25

        s1, s2 = res["sized_samples"]
        assert s1["estimated_bp"] == pytest.approx(1200.0, rel=1e-3)
        assert s1["extrapolated"] is False
        assert s1["nearest_expected_bp"] == 1200
        assert s1["within_tolerance"] is True

        assert s2["estimated_bp"] == pytest.approx(100.0, rel=1e-2)
        assert s2["extrapolated"] is True
        assert "ONE_OR_MORE_SAMPLE_BANDS_OUTSIDE_MARKER_RANGE_EXTRAPOLATED" in res["warnings"]

        # Formula injection neutralization in CSV report
        assert "'=CMD()" in res["csv_report"]
        assert "'+Amplicon_A" in res["csv_report"]

        # 1c. Compare against active project sequence virtual digest & in-silico PCR (pUC19)
        proj = ok(c.post(f"{BASE}/projects", json={"name": "GelProject"}), 201)
        vec = ok(c.post(f"{BASE}/projects/{proj['id']}/sequences/from-vector/puc19", json={}), 201)
        seq_id = vec["record"]["id"]
        seq_dna = vec["record"]["sequence"]

        # Digest pUC19 with EcoRI + PvuII (3 fragments in circular pUC19) -> test expected_digest resolution
        dig_res = ok(c.post(f"{BASE}/tools/gel/size", json={
            "well_y": well_y,
            "markers": markers,
            "samples": [{"lane": "Digest", "label": "Backbone", "y": round(well_y + (4.4 - math.log10(2364.0)) / 0.003, 4)}],
            "calibration_method": "log_quadratic",
            "expected_digest": {"project_id": proj["id"], "sequence_id": seq_id, "enzymes": ["EcoRI", "PvuII"]},
            "tolerance_percent": 10.0,
        }))
        assert dig_res["expected_comparison"]["source"] == "virtual_digest:EcoRI,PvuII"
        assert sum(dig_res["expected_comparison"]["expected_bands_bp"]) == len(seq_dna)
        assert dig_res["sized_samples"][0]["within_tolerance"] is True

        # In-silico PCR expected comparison on pUC19 (exact 500 bp amplicon)
        fwd = seq_dna[100:120]
        from openmollab.bio import reverse_complement
        rev = reverse_complement(seq_dna[580:600])
        pcr_y = round(well_y + (4.4 - math.log10(500.0)) / 0.003, 4)
        pcr_res = ok(c.post(f"{BASE}/tools/gel/size", json={
            "well_y": well_y,
            "markers": markers,
            "samples": [{"lane": "PCR", "label": "Band500", "y": pcr_y}],
            "calibration_method": "log_linear",
            "expected_pcr": {"project_id": proj["id"], "sequence_id": seq_id, "forward": fwd, "reverse": rev},
        }))
        assert pcr_res["expected_comparison"]["expected_bands_bp"] == [500]
        assert pcr_res["sized_samples"][0]["nearest_expected_bp"] == 500
        assert pcr_res["sized_samples"][0]["within_tolerance"] is True

        # 1d. Non-monotonic markers must be rejected cleanly with HTTP 422 NON_MONOTONIC_MARKERS
        bad = c.post(f"{BASE}/tools/gel/size", json={
            "markers": [
                {"y": 100.0, "size_bp": 1000},
                {"y": 200.0, "size_bp": 3000},  # larger DNA migrated further -> physically impossible!
                {"y": 300.0, "size_bp": 500},
            ],
        })
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "NON_MONOTONIC_MARKERS"


# ---------------------------------------------------------------------------
# 2. Daily Lab Bench Toolkit (All 5 Calculators)
# ---------------------------------------------------------------------------


def test_lab_bench_toolkit_all_calculators(tmp_path: Path) -> None:
    with make_client(tmp_path, worker=False) as c:
        # 2a. Solution mass_prep (50 mM Tris MW 121.14 in 500 mL = 3.0285 g)
        mass = ok(c.post(f"{BASE}/tools/wetlab/solution", json={
            "mode": "mass_prep",
            "molecular_weight_g_mol": 121.14,
            "target_conc": 50.0,
            "target_conc_unit": "mM",
            "target_volume": 500.0,
            "target_volume_unit": "mL",
        }))
        assert mass["mass_g"] == pytest.approx(3.0285, abs=1e-4)
        assert mass["mass_mg"] == pytest.approx(3028.5, abs=0.1)

        # 2b. C1V1 dilution (1 M -> 50 mM in 100 mL = 5 mL stock + 95 mL water)
        dil = ok(c.post(f"{BASE}/tools/wetlab/solution", json={
            "mode": "c1v1",
            "stock_conc": 1.0,
            "stock_conc_unit": "M",
            "target_conc": 50.0,
            "target_conc_unit": "mM",
            "target_volume": 100.0,
            "target_volume_unit": "mL",
        }))
        assert dil["stock_volume_ml"] == pytest.approx(5.0, abs=1e-4)
        assert dil["diluent_volume_ml"] == pytest.approx(95.0, abs=1e-4)
        assert dil["dilution_factor"] == pytest.approx(20.0, abs=1e-4)

        bad_dil = c.post(f"{BASE}/tools/wetlab/solution", json={
            "mode": "c1v1", "stock_conc": 10.0, "stock_conc_unit": "mM",
            "target_conc": 50.0, "target_conc_unit": "mM", "target_volume": 10.0, "target_volume_unit": "mL",
        })
        assert bad_dil.status_code == 422
        assert bad_dil.json()["error"]["code"] == "TARGET_EXCEEDS_STOCK"

        # 2c. Serial dilution (6 steps, 10x, 100 uL final remaining)
        ser = ok(c.post(f"{BASE}/tools/wetlab/solution", json={
            "mode": "serial_dilution",
            "start_conc": 1000.0,
            "start_conc_unit": "ng/uL",
            "dilution_factor": 10.0,
            "steps": 6,
            "final_volume_ul": 100.0,
        }))
        assert len(ser["series"]) == 6
        assert ser["series"][0]["concentration"] == pytest.approx(1000.0)
        assert ser["series"][-1]["concentration"] == pytest.approx(0.01)
        assert ser["transfer_volume_ul"] == pytest.approx(100.0 / 9.0, abs=0.01)

        # 2d. NanoDrop dsDNA + purity warnings + copy number & protein A280
        nd_dna = ok(c.post(f"{BASE}/tools/wetlab/nanodrop", json={
            "analyte": "dsDNA", "a260": 2.0, "a280": 1.08, "a230": 0.95, "length_bp": 3000,
        }))
        assert nd_dna["concentration_ng_ul"] == pytest.approx(100.0, abs=0.01)
        assert nd_dna["purity_status"] == "ok"
        assert nd_dna["molarity_nm"] == pytest.approx((100.0 * 1e6) / (3000 * 617.96 + 36.04), rel=1e-3)
        assert nd_dna["copies_per_ul"] > 3.0e10

        nd_rna_warn = ok(c.post(f"{BASE}/tools/wetlab/nanodrop", json={
            "analyte": "RNA", "a260": 1.5, "a280": 1.0, "a230": 1.2,
        }))
        assert nd_rna_warn["concentration_ng_ul"] == pytest.approx(60.0, abs=0.01)
        assert nd_rna_warn["purity_status"] == "warn"
        assert "LOW_A260_A280_POSSIBLE_PROTEIN_OR_PHENOL_CONTAMINATION" in nd_rna_warn["warnings"]
        assert "LOW_A260_A230_POSSIBLE_SALT_GUANIDINE_OR_EDTA_CARRYOVER" in nd_rna_warn["warnings"]

        nd_prot = ok(c.post(f"{BASE}/tools/wetlab/nanodrop", json={
            "analyte": "protein_a280", "a280": 0.55, "protein_extinction_m": 55000.0, "protein_mw_kda": 50.0,
        }))
        assert nd_prot["concentration_mg_ml"] == pytest.approx(0.5, abs=1e-3)
        assert nd_prot["molarity_um"] == pytest.approx(10.0, abs=1e-2)

        # 2e. Culture OD600 dilution & Transformation efficiency
        od = ok(c.post(f"{BASE}/tools/wetlab/culture", json={
            "mode": "od600_dilution", "current_od": 2.0, "target_od": 0.1, "final_volume_ml": 50.0,
        }))
        assert od["culture_volume_ml"] == pytest.approx(2.5, abs=1e-4)
        assert od["fresh_media_ml"] == pytest.approx(47.5, abs=1e-4)

        tr = ok(c.post(f"{BASE}/tools/wetlab/culture", json={
            "mode": "transformation_efficiency",
            "colonies_counted": 200,
            "dna_ng": 0.1,
            "recovery_volume_ul": 1000.0,
            "plated_volume_ul": 100.0,
        }))
        assert tr["efficiency_cfu_per_ug"] == pytest.approx(2.0e7, rel=1e-3)
        assert tr["competence_tier"] == "standard_competent"

        # 2f. Centrifuge RPM <-> RCF exact round-trip
        to_rcf = ok(c.post(f"{BASE}/tools/wetlab/centrifuge", json={"radius_cm": 8.4, "rpm": 13000.0}))
        assert to_rcf["rcf_g"] == pytest.approx(1.118e-5 * 8.4 * (13000.0 ** 2), abs=0.2)
        to_rpm = ok(c.post(f"{BASE}/tools/wetlab/centrifuge", json={"radius_cm": 8.4, "rcf_g": to_rcf["rcf_g"]}))
        assert to_rpm["rpm"] == pytest.approx(13000.0, abs=0.5)

        # 2g. Standard buffer catalog (12 recipes) & scaling
        bufs = ok(c.get(f"{BASE}/tools/wetlab/buffers"))
        assert bufs["buffer_count"] == 12
        tae = ok(c.post(f"{BASE}/tools/wetlab/buffers/scale", json={"buffer_id": "50x_tae", "target_volume_ml": 250.0}))
        comps = {row["reagent"]: row["amount"] for row in tae["components"]}
        assert comps["Tris base"] == pytest.approx(60.5, abs=0.01)
        assert comps["Glacial acetic acid"] == pytest.approx(14.275, abs=0.01)
        assert comps["0.5 M EDTA (pH 8.0)"] == pytest.approx(25.0, abs=0.01)

        missing_buf = c.post(f"{BASE}/tools/wetlab/buffers/scale", json={"buffer_id": "nonexistent_buf", "target_volume_ml": 100.0})
        assert missing_buf.status_code == 404


# ---------------------------------------------------------------------------
# 3. Automatic Local Hot Backups, Rotation, Non-Destructive Restore & Lifespan
# ---------------------------------------------------------------------------


def test_auto_hot_backups_rotation_restore_and_lifespan(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "ws"
    with make_client(workspace, worker=False) as c:
        proj = ok(c.post(f"{BASE}/projects", json={"name": "HotBackupProject"}), 201)
        ok(c.post(f"{BASE}/projects/{proj['id']}/sequences/import", json={
            "format": "fasta",
            "text": ">pTest\nATGGCCAGCAAGGGCGAAGAACTGTTCACCGGCGTGGTGCCCATCCTGGTGGAGCTGGACGGCGACGTGAAC\n",
        }), 201)

        # Run 4 hot backups with keep_last=2 -> verify rotation keeps strictly newest 2
        created_names: list[str] = []
        for idx in range(4):
            snap = ok(c.post(f"{BASE}/workspace/backups/run", json={"keep_last": 2, "label": f"run{idx}"}), 201)
            created_names.append(snap["backup_name"])
            assert Path(snap["backup_path"]).is_dir()
            assert not Path(snap["backup_path"]).resolve().is_relative_to(workspace.resolve())

        listed = ok(c.get(f"{BASE}/workspace/backups"))
        assert listed["count"] == 2
        assert listed["restore_policy"] == "new_directory_only_never_overwrites"
        kept_names = [row["name"] for row in listed["items"]]
        assert len(kept_names) == 2
        # Oldest backups were pruned; newest survives
        assert created_names[0] not in kept_names

        # Restore into a brand-new directory -> exact projects/sequences recovered
        snap_path = Path(listed["items"][0]["path"])
        restored_dir = tmp_path / "restored-ws"
        res = backup.restore_hot_backup(snap_path, restored_dir)
        assert res["files"] >= 1
        restored_store = Store(restored_dir)
        with restored_store.tx() as db:
            proj_names = [row["name"] for row in db.execute("SELECT name FROM projects").fetchall()]
        assert "HotBackupProject" in proj_names

        # Restoring into an existing directory MUST fail (never overwrite active workspace!)
        with pytest.raises(ValueError):
            backup.restore_hot_backup(snap_path, workspace)

    # Lifespan startup auto-backup when OPENMOLLAB_AUTO_BACKUP_ON_START=1
    ws2 = tmp_path / "ws-autostart"
    Store(ws2).initialize()
    monkeypatch.setenv("OPENMOLLAB_AUTO_BACKUP_ON_START", "1")
    monkeypatch.setenv("OPENMOLLAB_AUTO_BACKUP_KEEP", "3")
    monkeypatch.setenv("OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN", "0")
    with make_client(ws2, worker=False) as client2:
        info: dict[str, Any] = {}
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            info = ok(client2.get(f"{BASE}/workspace/backups"))
            if info["count"] >= 1:
                break
            time.sleep(0.05)
        assert info["count"] >= 1
        assert info["auto_backup_keep_last"] == 3


# ---------------------------------------------------------------------------
# 4. Passphrase-Encrypted .omlp Packages (AES-256-GCM + scrypt) & Compatibility
# ---------------------------------------------------------------------------


def test_encrypted_omlp_packages_and_plain_backward_compatibility(tmp_path: Path) -> None:
    secret_dna = "ATGGCCAGCAAGGGCGAAGAACTGTTCACCGGCGTGGTGCCCATCCTGGTGGAGCTGGACGGCGACGTGAAC"
    with make_client(tmp_path, worker=False) as c:
        proj = ok(c.post(f"{BASE}/projects", json={"name": "ConfidentialPlasmidProject"}), 201)
        ok(c.post(f"{BASE}/projects/{proj['id']}/sequences/import", json={
            "format": "fasta",
            "text": f">SecretInsert\n{secret_dna}\n",
        }), 201)

        # 4a. Plain unencrypted export remains 100% backward-compatible
        plain_resp = c.get(f"{BASE}/projects/{proj['id']}/sequence-package")
        assert plain_resp.status_code == 200
        plain_bytes = plain_resp.content
        assert not package_crypto.is_encrypted_package(plain_bytes)
        plain_prev = ok(c.post(
            f"{BASE}/sequence-packages/preview",
            content=plain_bytes,
            headers={"Content-Type": "application/octet-stream"},
        ))
        assert plain_prev["encrypted"] is False
        assert plain_prev["sequence_count"] == 1

        # 4b. Encrypted export via GET header AND POST JSON body
        passphrase = "correct-horse-battery-staple-2026!"
        enc_get = c.get(
            f"{BASE}/projects/{proj['id']}/sequence-package",
            headers={"X-OpenMolLab-Package-Passphrase": passphrase},
        )
        assert enc_get.status_code == 200
        enc_bytes = enc_get.content
        assert package_crypto.is_encrypted_package(enc_bytes)

        # Ensure ZERO plaintext leakage of project name or DNA sequence inside encrypted container!
        assert b"ConfidentialPlasmidProject" not in enc_bytes
        assert secret_dna.encode("ascii") not in enc_bytes
        wrapper = json.loads(enc_bytes.decode("utf-8"))
        assert wrapper["schema_id"] == "openmollab.encrypted-project/v1"
        assert wrapper["cipher"]["algorithm"] == "AES-256-GCM"
        assert wrapper["kdf"]["algorithm"] == "scrypt"

        # 4c. Preview WITHOUT passphrase -> HTTP 401 PACKAGE_PASSPHRASE_REQUIRED
        no_pw = c.post(
            f"{BASE}/sequence-packages/preview",
            content=enc_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert no_pw.status_code == 401
        assert no_pw.json()["error"]["code"] == "PACKAGE_PASSPHRASE_REQUIRED"

        # 4d. Preview WITH WRONG passphrase -> HTTP 422 PACKAGE_DECRYPTION_FAILED
        wrong_pw = c.post(
            f"{BASE}/sequence-packages/preview",
            content=enc_bytes,
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-Passphrase": "wrong-password-999",
            },
        )
        assert wrong_pw.status_code == 422
        assert wrong_pw.json()["error"]["code"] == "PACKAGE_DECRYPTION_FAILED"

        # 4e. Tamper 1 bit of ciphertext -> rejected (AEAD authentication failure)
        tampered_ct_obj = json.loads(enc_bytes.decode("utf-8"))
        ct_raw = bytearray(base64.b64decode(tampered_ct_obj["ciphertext_base64"]))
        ct_raw[0] ^= 0x01
        tampered_ct_obj["ciphertext_base64"] = base64.b64encode(bytes(ct_raw)).decode("ascii")
        bad_ct = c.post(
            f"{BASE}/sequence-packages/preview",
            content=json.dumps(tampered_ct_obj).encode("utf-8"),
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-Passphrase": passphrase,
            },
        )
        assert bad_ct.status_code == 422
        assert bad_ct.json()["error"]["code"] == "PACKAGE_DECRYPTION_FAILED"

        # 4f. Tamper authenticated header AAD (inner_schema_id field) -> rejected!
        tampered_aad_obj = json.loads(enc_bytes.decode("utf-8"))
        tampered_aad_obj["inner_schema_id"] = "openmollab.project-archive/v2"
        bad_aad = c.post(
            f"{BASE}/sequence-packages/preview",
            content=json.dumps(tampered_aad_obj).encode("utf-8"),
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-Passphrase": passphrase,
            },
        )
        assert bad_aad.status_code == 422
        assert bad_aad.json()["error"]["code"] == "PACKAGE_DECRYPTION_FAILED"

        # 4g. Preview & Import WITH CORRECT passphrase -> full lossless restore!
        enc_prev = ok(c.post(
            f"{BASE}/sequence-packages/preview",
            content=enc_bytes,
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-Passphrase": passphrase,
            },
        ))
        assert enc_prev["encrypted"] is True
        assert enc_prev["cipher"] == "AES-256-GCM"
        assert enc_prev["kdf"] == "scrypt"
        assert enc_prev["name"] == "ConfidentialPlasmidProject"
        assert enc_prev["sequence_count"] == 1

        enc_imp = ok(c.post(
            f"{BASE}/sequence-packages/import",
            content=enc_bytes,
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-SHA256": enc_prev["package_sha256"],
                "X-OpenMolLab-Package-Passphrase": passphrase,
            },
        ), 201)
        assert enc_imp["encrypted"] is True
        new_pid = enc_imp["project"]["id"]
        assert new_pid != proj["id"]
        seqs = ok(c.get(f"{BASE}/projects/{new_pid}/sequences"))["items"]
        assert len(seqs) == 1
        full_seq = ok(c.get(f"{BASE}/sequences/{seqs[0]['id']}"))
        assert full_seq["sequence"] == secret_dna

        # 4h. POST /projects/{pid}/sequence-package JSON body encrypted archive (v2) export & preview
        enc_post = c.post(
            f"{BASE}/projects/{proj['id']}/sequence-package",
            json={"include_archive": True, "passphrase": passphrase},
        )
        assert enc_post.status_code == 200
        assert package_crypto.is_encrypted_package(enc_post.content)
        v2_wrapper = json.loads(enc_post.content.decode("utf-8"))
        assert v2_wrapper["inner_schema_id"] == "openmollab.archived-project/v2"
        v2_prev = ok(c.post(
            f"{BASE}/sequence-packages/preview",
            content=enc_post.content,
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-Passphrase": passphrase,
            },
        ))
        assert v2_prev["encrypted"] is True
        assert "evidence_count" in v2_prev and "report_count" in v2_prev


# ---------------------------------------------------------------------------
# 5. CLI (design_cli.py) & MCP (mcp_server.py) Parity Across All M8 Tools
# ---------------------------------------------------------------------------


def test_m8_cli_and_mcp_parity(tmp_path: Path, monkeypatch, capsys) -> None:
    root = tmp_path / "cli-mcp-ws"
    Store(root).initialize()

    # CLI checks (all 8 M8 commands)
    gel_ladders_cli = _run_cli(monkeypatch, capsys, root, ["gel-size", "--ladders"])
    assert gel_ladders_cli["preset_count"] >= 5

    gel_size_cli = _run_cli(monkeypatch, capsys, root, [
        "gel-size", "--well-y", "50",
        "--marker", "100:5000", "--marker", "200:2000", "--marker", "300:800",
        "--sample", "L2:250:Frag", "--expected", "1265",
    ])
    assert gel_size_cli["sample_count"] == 1
    assert gel_size_cli["sized_samples"][0]["within_tolerance"] is True

    sol_cli = _run_cli(monkeypatch, capsys, root, [
        "bench-solution", "--mode", "mass_prep", "--mw", "121.14", "--conc", "50", "--conc-unit", "mM", "--vol", "500", "--vol-unit", "mL",
    ])
    assert sol_cli["mass_g"] == pytest.approx(3.0285, abs=1e-4)

    nd_cli = _run_cli(monkeypatch, capsys, root, [
        "bench-nanodrop", "--analyte", "dsDNA", "--a260", "2.0", "--a280", "1.1", "--length-bp", "3000",
    ])
    assert nd_cli["concentration_ng_ul"] == pytest.approx(100.0, abs=0.01)

    cul_cli = _run_cli(monkeypatch, capsys, root, [
        "bench-culture", "--mode", "od600_dilution", "--current-od", "2.0", "--target-od", "0.2", "--vol-ml", "100",
    ])
    assert cul_cli["culture_volume_ml"] == pytest.approx(10.0, abs=1e-3)

    cfg_cli = _run_cli(monkeypatch, capsys, root, ["bench-centrifuge", "--radius", "8.4", "--rpm", "13000"])
    assert cfg_cli["rcf_g"] == pytest.approx(15871.1, abs=0.5)

    buf_cli = _run_cli(monkeypatch, capsys, root, ["bench-buffer", "--buffer", "1x_pbs", "--volume-ml", "500"])
    assert buf_cli["target_volume_ml"] == 500.0

    hb_run_cli = _run_cli(monkeypatch, capsys, root, ["hot-backup", "--run", "--keep", "3", "--label", "cli"])
    assert hb_run_cli["status"] == "ok"
    hb_list_cli = _run_cli(monkeypatch, capsys, root, ["hot-backup", "--list"])
    assert hb_list_cli["count"] >= 1

    # CLI package-crypto encrypt -> decrypt round-trip
    src_pkg = tmp_path / "plain.omlp"
    enc_pkg = tmp_path / "secret.omlp"
    dec_pkg = tmp_path / "decoded.omlp"
    src_pkg.write_bytes(b'{"schema_id":"openmollab.sequence-project/v1","demo":true}')
    enc_cli = _run_cli(monkeypatch, capsys, root, [
        "package-crypto", "--encrypt", str(src_pkg), "--out", str(enc_pkg), "--passphrase", "cli-secret-pw",
    ])
    assert enc_cli["action"] == "encrypted"
    dec_cli = _run_cli(monkeypatch, capsys, root, [
        "package-crypto", "--decrypt", str(enc_pkg), "--out", str(dec_pkg), "--passphrase", "cli-secret-pw",
    ])
    assert dec_cli["action"] == "decrypted"
    assert dec_pkg.read_bytes() == src_pkg.read_bytes()

    # MCP checks (all 11 M8 tools)
    srv = mcp_server.MCPServer(root)
    tools_resp = srv.handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert tools_resp is not None
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    expected_m8_tools = {
        "list_gel_ladders",
        "size_gel_bands",
        "calculate_solution",
        "calculate_nanodrop",
        "calculate_culture",
        "calculate_centrifuge",
        "scale_standard_buffer",
        "list_hot_backups",
        "run_hot_backup",
        "encrypt_project_package",
        "decrypt_project_package",
    }
    assert expected_m8_tools <= tool_names

    assert _mcp_tool(srv, "list_gel_ladders", {})["preset_count"] >= 5
    mcp_gel = _mcp_tool(srv, "size_gel_bands", {
        "well_y": 50.0,
        "markers": [{"y": 100.0, "size_bp": 5000}, {"y": 200.0, "size_bp": 2000}, {"y": 300.0, "size_bp": 800}],
        "samples": [{"lane": "L1", "label": "S1", "y": 200.0}],
    })
    assert mcp_gel["sized_samples"][0]["estimated_bp"] == pytest.approx(2000.0, rel=1e-3)
    assert _mcp_tool(srv, "calculate_solution", {
        "mode": "c1v1", "stock_conc": 10.0, "stock_conc_unit": "M",
        "target_conc": 1.0, "target_conc_unit": "M", "target_volume": 100.0, "target_volume_unit": "mL",
    })["stock_volume_ml"] == pytest.approx(10.0)
    assert _mcp_tool(srv, "calculate_nanodrop", {"analyte": "RNA", "a260": 1.0})["concentration_ng_ul"] == pytest.approx(40.0)
    assert _mcp_tool(srv, "calculate_culture", {
        "mode": "od600_dilution", "current_od": 4.0, "target_od": 0.4, "final_volume_ml": 50.0,
    })["culture_volume_ml"] == pytest.approx(5.0)
    assert _mcp_tool(srv, "calculate_centrifuge", {"radius_cm": 8.4, "rpm": 10000.0})["rcf_g"] == pytest.approx(9391.2, abs=0.2)
    assert _mcp_tool(srv, "scale_standard_buffer", {"buffer_id": "lb_broth", "target_volume_ml": 500.0})["scale_factor"] == pytest.approx(0.5)
    assert _mcp_tool(srv, "run_hot_backup", {"keep_last": 3, "label": "mcp"})["status"] == "ok"
    assert _mcp_tool(srv, "list_hot_backups", {})["count"] >= 1

    mcp_enc_out = tmp_path / "mcp-enc.omlp"
    mcp_dec_out = tmp_path / "mcp-dec.omlp"
    assert _mcp_tool(srv, "encrypt_project_package", {
        "input_path": str(src_pkg), "output_path": str(mcp_enc_out), "passphrase": "mcp-secret-password",
    })["action"] == "encrypted"
    assert _mcp_tool(srv, "decrypt_project_package", {
        "input_path": str(mcp_enc_out), "output_path": str(mcp_dec_out), "passphrase": "mcp-secret-password",
    })["action"] == "decrypted"
    assert mcp_dec_out.read_bytes() == src_pkg.read_bytes()
