"""Contract tests for Milestone M5: SPDX dependency audit, local environment/BLAST+ settings, and zero-cost macOS distribution."""
from __future__ import annotations

import os
import stat
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openmollab import __version__, references, sequences
from openmollab.app import create_app
from openmollab.sequence_models import ImportInput

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPO_ROOT / "services" / "api"
AUTH_HEADERS = {"Authorization": "Bearer m5-test-token"}


@pytest.mark.contract
@pytest.mark.parametrize(("stem", "length", "count", "mrna"), [
    ("linear-dna", 720, 5, False),
    ("linear-mrna", 480, 4, True),
])
def test_native_viewer_examples_are_bundled_and_loadable(stem, length, count, mrna):
    """The quick-start examples must use the normal annotated record importer."""
    filename = f"examples/{stem}.gb"
    assert filename in (REPO_ROOT / "apps/macos/build.sh").read_text("utf-8")
    assert filename in (REPO_ROOT / "tools/build-source-archive.py").read_text("utf-8")
    assert f'"{stem}"' in (REPO_ROOT / "apps/macos/Client.swift").read_text("utf-8")
    text = (REPO_ROOT / filename).read_text("utf-8")
    record, = sequences.parse_records(ImportInput(format="genbank", text=text))
    assert record["topology"] == "linear" and record["length"] == length
    assert len(record["features"]) == count and not record["warnings"]
    assert (record["source"].get("molecule_type") == "mRNA") is mrna
    assert "placeholder" in record["source"]["description"]
    assert all(feature["qualifiers"]["label"] for feature in record["features"])


@pytest.mark.contract
def test_dependencies_md_covers_every_uv_lock_package_and_primer3_boundary():
    """DEPENDENCIES.md must document every package/version in uv.lock and the primer3-py GPL-2.0-or-later boundary."""
    lock = tomllib.loads((API_ROOT / "uv.lock").read_text("utf-8"))
    deps_md = (API_ROOT / "DEPENDENCIES.md").read_text("utf-8")

    missing: list[str] = []
    for pkg in lock.get("package", []):
        name = str(pkg["name"])
        ver = str(pkg["version"])
        if name == "openmollab":
            assert ver == __version__, f"uv.lock openmollab version ({ver}) drifted from __version__ ({__version__})"
            continue
        if f"`{name}`" not in deps_md or f"`{ver}`" not in deps_md:
            missing.append(f"{name}=={ver}")
    assert not missing, f"uv.lock package(s) missing from DEPENDENCIES.md: {missing}"

    for required_term in (
        "GPL-2.0-or-later",
        "GPL-3.0-or-later",
        "MIT",
        "primer3-py",
        "thermo.py",
        "ntthal",
        "oligotm",
        "BLAST_USAGE_REPORT=false",
    ):
        assert required_term in deps_md, f"DEPENDENCIES.md must document {required_term}"


@pytest.mark.contract
def test_mit_source_license_third_party_notices_and_gpl3_dmg_compliance():
    """Root LICENSE (MIT), THIRD_PARTY_NOTICES.md (all 38 uv.lock entries), GPL-3.0 text, README, archive, and build-dmg.sh stay synced."""
    mit_license = (REPO_ROOT / "LICENSE").read_text("utf-8")
    assert "MIT License" in mit_license
    assert "Permission is hereby granted, free of charge" in mit_license

    gpl3_text = (REPO_ROOT / "docs" / "licenses" / "GPL-3.0.txt").read_text("utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in gpl3_text
    assert "Version 3, 29 June 2007" in gpl3_text
    assert len(gpl3_text) > 30_000

    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text("utf-8")
    lock = tomllib.loads((API_ROOT / "uv.lock").read_text("utf-8"))
    missing_notices: list[str] = []
    for pkg in lock.get("package", []):
        name = str(pkg["name"])
        ver = str(pkg["version"])
        if f"`{name}`" not in notices or f"`{ver}`" not in notices:
            missing_notices.append(f"{name}=={ver}")
    assert not missing_notices, f"uv.lock package(s) missing from THIRD_PARTY_NOTICES.md: {missing_notices}"
    for term in (
        "MIT",
        "GPL-2.0-or-later",
        "GPL-3.0-or-later",
        "primer3-py",
        "thermo.py",
        "Apache-2.0",
        "https://github.com/libnano/primer3-py",
    ):
        assert term in notices, f"THIRD_PARTY_NOTICES.md must document {term}"

    dmg_src = (REPO_ROOT / "tools" / "build-dmg.sh").read_text("utf-8")
    for dmg_term in (
        "docs/licenses/GPL-3.0.txt",
        "LICENSE-GPL-3.0.txt",
        "THIRD_PARTY_NOTICES.md",
        "LICENSE-DISTRIBUTION-NOTICE.txt",
        "GPL-3.0-or-later",
        "https://github.com/libnano/primer3-py",
    ):
        assert dmg_term in dmg_src, f"tools/build-dmg.sh must include {dmg_term}"

    readme = (REPO_ROOT / "README.md").read_text("utf-8")
    for readme_term in ("## License", "MIT", "primer3-py", "GPL-3.0-or-later", "THIRD_PARTY_NOTICES.md", "README.zh-CN.md"):
        assert readme_term in readme, f"README.md must document {readme_term}"

    readme_zh = (REPO_ROOT / "README.zh-CN.md").read_text("utf-8")
    for readme_term in ("## 许可证", "MIT", "primer3-py", "GPL-3.0-or-later", "THIRD_PARTY_NOTICES.md", "README.md"):
        assert readme_term in readme_zh, f"README.zh-CN.md must document {readme_term}"

    archive_src = (REPO_ROOT / "tools" / "build-source-archive.py").read_text("utf-8")
    for archived in ('"LICENSE"', '"THIRD_PARTY_NOTICES.md"', '"docs/licenses/GPL-3.0.txt"'):
        assert archived in archive_src, f"tools/build-source-archive.py must include {archived}"


@pytest.mark.contract
def test_environment_diagnostics_and_persistent_blast_settings(tmp_path, monkeypatch):
    """GET /environment and POST /environment/blast persist and live-probe local BLAST+ dirs with workspace isolation."""
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    fake_empty_dir = tmp_path / "empty_bin"
    fake_empty_dir.mkdir()
    not_a_dir = tmp_path / "plain.txt"
    not_a_dir.write_text("hi", encoding="utf-8")

    # Point env to a non-existent folder first so default state is predictable.
    monkeypatch.setenv("OPENMOLLAB_BLAST_BIN_DIR", str(tmp_path / "absent"))

    app_a = create_app(ws_a, "m5-test-token", start_worker=False)
    app_b = create_app(ws_b, "m5-test-token", start_worker=False)

    with TestClient(app_a, base_url="http://127.0.0.1") as client_a:
        r_env = client_a.get("/api/v1/environment", headers=AUTH_HEADERS)
        assert r_env.status_code == 200
        env = r_env.json()
        assert env["version"] == __version__
        assert env["runtime_network"] == "offline"
        assert env["auto_download_enabled"] is False
        assert env["primer3"]["available"] is True
        assert env["blast"]["available"] is False
        assert env["blast"]["source"] == "env_var"

        # Invalid paths (nonexistent or file instead of directory) rejected with 422
        assert client_a.post(
            "/api/v1/environment/blast", headers=AUTH_HEADERS, json={"blast_bin_dir": str(tmp_path / "does-not-exist")}
        ).status_code == 422
        assert client_a.post(
            "/api/v1/environment/blast", headers=AUTH_HEADERS, json={"blast_bin_dir": str(not_a_dir)}
        ).status_code == 422

        # Existing empty directory persists cleanly in local-settings.json (mode 0600) and reports missing binaries
        r_empty = client_a.post(
            "/api/v1/environment/blast", headers=AUTH_HEADERS, json={"blast_bin_dir": str(fake_empty_dir)}
        )
        assert r_empty.status_code == 200
        eb = r_empty.json()
        assert eb["available"] is False
        assert set(eb["missing_binaries"]) == {"blastn", "makeblastdb"}
        assert eb["blast"]["source"] == "workspace_setting"
        settings_file = ws_a / references.SETTINGS_FILENAME
        assert settings_file.is_file()
        assert stat.S_IMODE(settings_file.stat().st_mode) == 0o600

        # Workspace B remains completely isolated (no leakage from Workspace A's saved setting)
        with TestClient(app_b, base_url="http://127.0.0.1") as client_b:
            env_b = client_b.get("/api/v1/environment", headers=AUTH_HEADERS).json()
            assert env_b["blast"]["saved_blast_bin_dir"] is None
            assert env_b["blast"]["source"] == "env_var"

        # If real local BLAST+ is installed on this Mac, pointing to it immediately validates & marks available=True!
        real_blast = Path.home() / ".local/share/openmollab-tools/blast-2.17.0/bin"
        if (real_blast / "blastn").is_file() and (real_blast / "makeblastdb").is_file():
            r_real = client_a.post(
                "/api/v1/environment/blast", headers=AUTH_HEADERS, json={"blast_bin_dir": str(real_blast)}
            )
            assert r_real.status_code == 200
            rb = r_real.json()
            assert rb["available"] is True
            assert rb["missing_binaries"] == []
            assert rb["blast"]["source"] == "workspace_setting"
            assert rb["blast"]["version"]
            # Capabilities endpoint also reflects the live persisted BLAST+ directory immediately
            caps = client_a.get("/api/v1/capabilities", headers=AUTH_HEADERS).json()
            assert caps["specificity"]["available"] is True
            assert caps["specificity"]["source"] == "workspace_setting"

        # Clearing blast_bin_dir (null) reverts cleanly to auto-detection
        r_clear = client_a.post("/api/v1/environment/blast", headers=AUTH_HEADERS, json={"blast_bin_dir": None})
        assert r_clear.status_code == 200
        assert r_clear.json()["saved_blast_bin_dir"] is None
        assert r_clear.json()["blast"]["source"] == "env_var"


@pytest.mark.contract
def test_zero_cost_dmg_script_and_release_guides():
    """Offline hdiutil DMG script, first-open Gatekeeper docs, and launcher priority stay in sync."""
    dmg_script = REPO_ROOT / "tools" / "build-dmg.sh"
    assert dmg_script.is_file() and os.access(dmg_script, os.X_OK)
    dmg_src = dmg_script.read_text("utf-8")
    assert "/usr/bin/hdiutil create" in dmg_src
    assert "/usr/bin/codesign --verify --strict" in dmg_src
    assert "xattr -cr" in dmg_src

    releasing = (REPO_ROOT / "docs" / "RELEASING.md").read_text("utf-8")
    readme = (REPO_ROOT / "README.md").read_text("utf-8")
    readme_zh = (REPO_ROOT / "README.zh-CN.md").read_text("utf-8")
    for doc_name, text in (("docs/RELEASING.md", releasing), ("README.md", readme), ("README.zh-CN.md", readme_zh)):
        assert "xattr -cr" in text, f"{doc_name} must document xattr -cr first-open guidance"
        assert "tools/build-dmg.sh" in text, f"{doc_name} must reference tools/build-dmg.sh"

    launcher = (REPO_ROOT / "tools" / "openmollab-local").read_text("utf-8")
    assert "$root/OpenMolLab.app/Contents/Resources/PythonRuntime/bin/python3.13" in launcher
    assert "/Applications/OpenMolLab.app/Contents/Resources/PythonRuntime/bin/python3.13" in launcher
    idx_new = launcher.find(f"OpenMolLab {__version__} Dev.app")
    idx_prev = launcher.find("OpenMolLab 0.11.0 Dev.app")
    assert idx_new != -1 and idx_prev != -1 and idx_new < idx_prev, (
        f"tools/openmollab-local must prioritize OpenMolLab {__version__} Dev.app before 0.11.0 Dev.app"
    )
