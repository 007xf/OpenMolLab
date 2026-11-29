"""Round 6 behavior baseline characterization tests for scripts, pyproject config, and CI workflow.

Locks observable behavior of ``services/api/scripts/benchmark_local.py``, the preserved
dependency/marker metadata in ``services/api/pyproject.toml``, and existing test/build steps
in ``.github/workflows/backend.yml``. Must remain unmodified during Round 6 refactoring.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import openmollab

REPO_ROOT = Path(__file__).resolve().parents[3]
API_ROOT = REPO_ROOT / "services" / "api"


@pytest.mark.contract
def test_r6_baseline_benchmark_local_script_output():
    """services/api/scripts/benchmark_local.py emits valid JSON benchmark samples for 4k/200k/1.5M bp."""
    proc = subprocess.run(
        [sys.executable, str(API_ROOT / "scripts" / "benchmark_local.py")],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["rss_unit"] in {"bytes", "KiB"}
    assert [s["length_bp"] for s in payload["samples"]] == [4000, 200000, 1500000]
    for sample in payload["samples"]:
        assert sample["import_ms"] >= 0
        assert sample["inspect_ms"] >= 0
        assert sample["process_peak_rss_raw"] > 0


@pytest.mark.contract
def test_r6_baseline_pyproject_and_ci_core_contracts():
    """pyproject.toml retains packaging/test markers and backend.yml retains core CI verification stages."""
    pyproject = tomllib.loads((API_ROOT / "pyproject.toml").read_text("utf-8"))
    assert pyproject["project"]["name"] == "openmollab"
    assert pyproject["project"]["version"] == openmollab.__version__
    assert any(dep.startswith("ruff") for dep in pyproject["dependency-groups"]["dev"])
    markers = pyproject["tool"]["pytest"]["ini_options"]["markers"]
    assert any(m.startswith("contract:") for m in markers)
    assert any(m.startswith("real_engine:") for m in markers)
    assert any(m.startswith("recovery:") for m in markers)

    workflow = (REPO_ROOT / ".github" / "workflows" / "backend.yml").read_text("utf-8")
    for required in (
        "uv sync --locked --python 3.13 --extra engines",
        "pytest -m 'contract or recovery'",
        "pytest -m real_engine",
        "scripts/smoke_backend.py",
        "apps/macos/build.sh",
        "codesign --verify --strict",
    ):
        assert required in workflow, f"Missing expected CI stage in backend.yml: {required}"
