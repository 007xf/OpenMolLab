"""Round 5 behavior baseline characterization tests for the macOS SwiftUI client.

Locks that every Swift file compiled by ``apps/macos/build.sh`` typechecks cleanly under
Swift 5 with zero errors and zero warnings on macOS, and that critical public symbols
(Client, Workspace, DesignStudioView, Desktop, AppLocale) remain wired together across
the macOS module. Must remain unmodified during Round 5 refactoring.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
MACOS_DIR = REPO_ROOT / "apps" / "macos"
BUILD_SH = MACOS_DIR / "build.sh"


def _swift_files_in_build_sh() -> list[Path]:
    text = BUILD_SH.read_text("utf-8")
    matches = re.findall(r'"\$script/([A-Za-z0-9_]+\.swift)"', text)
    assert matches, "No Swift source files found in apps/macos/build.sh"
    return [MACOS_DIR / name for name in matches]


@pytest.mark.contract
def test_r5_baseline_macos_swift_typechecks_with_zero_warnings(tmp_path):
    """All Swift sources in apps/macos/build.sh typecheck under Swift 5 with zero errors/warnings."""
    if sys.platform != "darwin" or shutil.which("xcrun") is None:
        pytest.skip("macOS swiftc toolchain required")
    swift_files = _swift_files_in_build_sh()
    for path in swift_files:
        assert path.is_file(), f"Missing Swift file referenced by build.sh: {path}"
    swift_cache = tmp_path / "swift-cache"
    clang_cache = tmp_path / "clang-cache"
    swift_cache.mkdir()
    clang_cache.mkdir()
    env = {
        **os.environ,
        "MACOSX_DEPLOYMENT_TARGET": "14.0",
        "CLANG_MODULE_CACHE_PATH": str(clang_cache),
    }
    proc = subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-typecheck",
            "-warnings-as-errors",
            "-module-cache-path",
            str(swift_cache),
            "-swift-version",
            "5",
            *(str(p) for p in swift_files),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"swiftc -typecheck failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
