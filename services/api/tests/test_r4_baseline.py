"""Round 4 behavior baseline characterization tests.

Locks observable behavior of ``tools/openmollab-mcp`` (stdio JSON-RPC launch and
error exit on missing runtime) and ``tools/build-source-archive.py`` (valid allowlisted
source ZIP creation and refusal to overwrite existing archives). Must remain unmodified
during Round 4 refactoring.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MCP_LAUNCHER = REPO_ROOT / "tools" / "openmollab-mcp"
ARCHIVE_SCRIPT = REPO_ROOT / "tools" / "build-source-archive.py"


@pytest.mark.contract
def test_r4_baseline_openmollab_mcp_launcher_stdio(tmp_path):
    """tools/openmollab-mcp serves standard MCP initialize + tools/list + tools/call over stdio."""
    env = {
        **os.environ,
        "OPENMOLLAB_PYTHON": sys.executable,
        "OPENMOLLAB_DATA_DIR": str(tmp_path / "mcp-data"),
    }
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "r4-baseline", "version": "1.0"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_projects", "arguments": {}}},
    ]
    payload = "\n".join(json.dumps(req) for req in requests) + "\n"
    proc = subprocess.run(
        [str(MCP_LAUNCHER)],
        input=payload,
        text=True,
        capture_output=True,
        timeout=20,
        env=env,
        check=True,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    by_id = {msg["id"]: msg for msg in replies if "id" in msg}
    assert by_id[1]["result"]["serverInfo"]["name"] == "openmollab"
    tool_names = {t["name"] for t in by_id[2]["result"]["tools"]}
    assert {"list_projects", "design_primers", "analyze_thermo", "check_specificity"} <= tool_names
    content_text = by_id[3]["result"]["content"][0]["text"]
    listed = json.loads(content_text)
    assert listed["items"] == []
    assert listed["total"] == 0


@pytest.mark.contract
def test_r4_baseline_openmollab_mcp_missing_runtime_fails(tmp_path):
    """tools/openmollab-mcp exits non-zero with guidance when no valid Python runtime is available."""
    # Run from an isolated copy with no sibling Dev.app bundles so the test is hermetic.
    isolated_tools = tmp_path / "isolated" / "tools"
    isolated_tools.mkdir(parents=True)
    for name in ("openmollab-mcp", "openmollab-local"):
        shutil.copy2(REPO_ROOT / "tools" / name, isolated_tools / name)
    env = {**os.environ, "OPENMOLLAB_PYTHON": str(tmp_path / "does-not-exist-python")}
    proc = subprocess.run(
        [str(isolated_tools / "openmollab-mcp")],
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        check=False,
    )
    assert proc.returncode != 0
    assert "OPENMOLLAB_PYTHON" in proc.stderr


@pytest.mark.contract
def test_r4_baseline_build_source_archive_creates_valid_zip_and_refuses_overwrite(tmp_path):
    """tools/build-source-archive.py creates an OpenMolLab/-prefixed ZIP and refuses overwrite."""
    out_zip = tmp_path / "openmollab-src.zip"
    proc = subprocess.run(
        [sys.executable, str(ARCHIVE_SCRIPT), str(out_zip)],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert out_zip.is_file()
    assert "source files:" in proc.stdout
    with ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert zf.testzip() is None
    assert {
        "OpenMolLab/services/api/pyproject.toml",
        "OpenMolLab/services/api/openapi.json",
        "OpenMolLab/tools/openmollab-local",
        "OpenMolLab/apps/macos/build.sh",
    } <= names
    # Refuses to overwrite an existing file (exclusive creation mode "x").
    second = subprocess.run(
        [sys.executable, str(ARCHIVE_SCRIPT), str(out_zip)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert second.returncode != 0
