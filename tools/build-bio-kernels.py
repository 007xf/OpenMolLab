#!/usr/bin/env python3
"""Compile OpenMolLab's native C99 compute kernels into a shared library."""
from __future__ import annotations

import argparse
import ctypes
import os
import platform
import shutil
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "services" / "api" / "openmollab" / "csrc" / "bio_kernels.c"


def library_filename(system: str | None = None) -> str:
    sys_name = system or platform.system()
    return "libopenmollab_kernels.dylib" if sys_name == "Darwin" else "libopenmollab_kernels.so"


def _find_compiler(sys_name: str) -> str:
    if sys_name == "Darwin":
        xcode_clang = Path("/usr/bin/clang")
        if xcode_clang.is_file() and os.access(xcode_clang, os.X_OK):
            return str(xcode_clang)
    for name in ("clang", "gcc", "cc"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("No C99 compiler found (expected /usr/bin/clang, clang, gcc, or cc).")


def build(output: Path) -> Path:
    if not SOURCE.is_file():
        raise FileNotFoundError(f"Missing C99 kernel source: {SOURCE}")
    sys_name = platform.system()
    compiler = _find_compiler(sys_name)
    lib_name = library_filename(sys_name)
    output.mkdir(parents=True, exist_ok=True)
    dest = output / lib_name

    cmd = [
        compiler,
        "-O3",
        "-std=c99",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-fPIC",
        "-shared",
    ]
    env = dict(os.environ)
    if sys_name == "Darwin":
        cmd.extend(["-Wl,-install_name,@rpath/" + lib_name])
        env.setdefault("MACOSX_DEPLOYMENT_TARGET", "14.0")
    cmd.extend([str(SOURCE), "-o"])

    with tempfile.TemporaryDirectory(prefix=".bio-kernels-build-", dir=output) as scratch:
        staged = Path(scratch) / lib_name
        subprocess.run([*cmd, str(staged), "-lm"], env=env, check=True, timeout=120)
        probe = ctypes.CDLL(str(staged))
        probe.oml_kernels_abi_version.argtypes = []
        probe.oml_kernels_abi_version.restype = ctypes.c_int
        abi = int(probe.oml_kernels_abi_version())
        if abi != 1:
            raise RuntimeError(f"Unexpected native bio kernels ABI version: {abi}")
        os.replace(staged, dest)

    digest = sha256(dest.read_bytes()).hexdigest()
    print(f"Built {dest} (abi=1, sha256={digest[:16]}...)")
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Output directory for libopenmollab_kernels.{dylib,so}.")
    args = parser.parse_args()
    build(args.output)


if __name__ == "__main__":
    main()
