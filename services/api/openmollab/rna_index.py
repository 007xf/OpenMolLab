"""Create and verify a CSI sidecar for a coordinate-sorted RNA-seq BAM."""

import gzip
import io
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from zlib import error as ZlibError

from pydantic import BaseModel, ConfigDict, Field

from .storage import ApiError

FILENAME: Literal["alignments.bam.csi"] = "alignments.bam.csi"
MAX_BYTES = 64 * 1024 * 1024


class CsiDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    format: Literal["csi"] = "csi"
    filename: Literal["alignments.bam.csi"] = FILENAME
    size: int = Field(gt=0, le=MAX_BYTES, strict=True)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    bam_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


def create(bam: bytes) -> tuple[bytes, CsiDescriptor]:
    with TemporaryDirectory(prefix="openmollab-rna-index-") as output:
        path = Path(output) / "alignments.bam"
        path.write_bytes(bam)
        return create_for_file(path, sha256(bam).hexdigest())


def create_for_file(bam_path: Path, bam_sha256: str) -> tuple[bytes, CsiDescriptor]:
    import pysam

    try:
        with TemporaryDirectory(prefix="openmollab-rna-index-") as output:
            index_path = Path(output) / FILENAME
            pysam.index("-c", "-o", str(index_path), str(bam_path))
            with index_path.open("rb") as stream:
                index = stream.read(MAX_BYTES + 1)
    except (OSError, pysam.SamtoolsError) as exc:
        raise ApiError(422, "RNA_BAM_INDEX_FAILED", "Could not build a coordinate index for the RNA-seq BAM.") from exc
    if not 0 < len(index) <= MAX_BYTES:
        raise ApiError(413, "RNA_BAM_INDEX_LIMIT", "The BAM index is empty or exceeds the 64 MiB index limit.")
    info = CsiDescriptor(size=len(index), sha256=sha256(index).hexdigest(), bam_sha256=bam_sha256)
    validate(index, info, info.bam_sha256)
    return index, info


def validate(index: bytes, info: CsiDescriptor, bam_sha256: str) -> None:
    if info.bam_sha256 != bam_sha256 or info.size != len(index) or info.sha256 != sha256(index).hexdigest():
        raise ValueError("The archived CSI bytes do not match the BAM or index checksums.")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(index)) as stream:
            if stream.read(4) != b"CSI\x01":
                raise ValueError("The BAM sidecar does not contain a CSI index header.")
    except (OSError, EOFError, ZlibError) as exc:
        raise ValueError("The CSI sidecar is not readable.") from exc


def verify_lookup(bam_path: Path, index: bytes) -> None:
    """Ensure regional lookups recover the same mapped records as a sequential scan."""
    import pysam

    index_path = bam_path.with_suffix(".bam.csi")
    index_path.write_bytes(index)
    try:
        with pysam.AlignmentFile(str(bam_path), "rb", index_filename=str(index_path), require_index=True) as source:
            sequential = sha256()
            observed: set[int] = set()
            for record in source.fetch(until_eof=True):
                if not record.is_unmapped:
                    observed.add(record.reference_id)
                    sequential.update(record.to_string().encode("utf-8") + b"\n")
            indexed = sha256()
            # Inspect occupied references in BAM header order. A bad index can
            # omit a reference or direct its records into a different region.
            for ref in sorted(observed):
                for record in source.fetch(source.references[ref]):
                    if not record.is_unmapped:
                        indexed.update(record.to_string().encode("utf-8") + b"\n")
            if sequential.digest() != indexed.digest():
                raise ValueError("Indexed BAM lookups do not match the frozen alignment.")
    except (OSError, ValueError, IndexError) as exc:
        raise ValueError("The CSI sidecar does not index the archived BAM.") from exc
