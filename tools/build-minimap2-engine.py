#!/usr/bin/env python3
"""Build the pinned Minimap2 command from the same source archive as mappy."""
import argparse
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

VERSION = "2.30"
SOURCE = "https://files.pythonhosted.org/packages/78/25/21f1816701c7366cc2d1318c37fe374edd242e966ec3ad152f1742cef7a2/mappy-2.30.tar.gz"
SHA256 = "a25448004558a28cb0d74fb1e55b6ffe9a78aa15dd6b2763630fbbabbaa97a27"
SIZE = 143_810


def _read_bounded(stream, limit: int) -> bytes:
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        chunk = stream.read(min(65_536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def verified_archive(archive: Path | None) -> bytes:
    if archive is not None:
        with archive.open("rb") as stream:
            data = _read_bounded(stream, SIZE + 1)
        if len(data) != SIZE or sha256(data).hexdigest() != SHA256:
            raise ValueError("Minimap2 source archive differs from the mappy 2.30 lock entry.")
        return data
    last_len = 0
    for _ in range(3):
        with urlopen(SOURCE, timeout=30) as response:
            data = _read_bounded(response, SIZE + 1)
        last_len = len(data)
        if last_len == SIZE and sha256(data).hexdigest() == SHA256:
            return data
    raise ValueError(f"Minimap2 source archive differs from the mappy 2.30 lock entry (received {last_len} bytes).")


def build(output: Path, archive: Path | None) -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("The bundled Minimap2 engine is built on Apple Silicon macOS.")
    source = verified_archive(archive)
    output.mkdir(parents=True, exist_ok=True)
    destinations = (output / "minimap2", output / "minimap2-LICENSE.txt", output / "minimap2-NEON-NOTICE.txt")
    if any(path.exists() or path.is_symlink() for path in destinations):
        raise FileExistsError("Minimap2 engine or its notices already exist at the destination.")
    with tempfile.TemporaryDirectory(prefix=".minimap2-build-", dir=output.parent) as scratch:
        folder = Path(scratch)
        with tarfile.open(fileobj=BytesIO(source), mode="r:gz") as upstream:
            upstream.extractall(folder, filter="data")
        project = folder / f"mappy-{VERSION}"
        subprocess.run(
            ["/usr/bin/make", "-j4", "aarch64=1", "CC=/usr/bin/clang", "minimap2"],
            cwd=project, env={**os.environ, "MACOSX_DEPLOYMENT_TARGET": "14.0"}, check=True, timeout=180,
        )
        binary = project / "minimap2"
        version = subprocess.check_output([binary, "--version"], text=True, timeout=10).strip()
        if not version.startswith(f"{VERSION}-"):
            raise ValueError(f"Unexpected Minimap2 native build version: {version}")
        shutil.copy2(binary, destinations[0])
        shutil.copyfile(project / "LICENSE.txt", destinations[1])
        # Retain the copyright and license included in the SIMD compatibility header.
        header = (project / "sse2neon/emmintrin.h").read_text("utf-8")
        destinations[2].write_text(header.split("*/", 1)[0] + "*/\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Directory for the macOS executable and license files.")
    parser.add_argument("--archive", type=Path, help="Use the locked local source archive in an offline build.")
    args = parser.parse_args()
    build(args.output, args.archive)


if __name__ == "__main__":
    main()
