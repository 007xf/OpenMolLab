"""Streaming deterministic quality summaries for local FASTQ, without storing read content."""
from __future__ import annotations

import ctypes
import gzip
import io
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from typing import BinaryIO, Protocol
from zlib import error as ZlibError

import numpy as np

from .bio import load_native_bio_kernels
from .storage import ApiError

VERSION = "fastq_qc_v1"
MAX_READ_LENGTH = 1_000_000
MAX_INPUT = 64 * 1024**3
MAX_EXPANDED = 256 * 1024**3
# FASTQ reads may contain IUPAC ambiguity codes.
ALLOWED_BASES = b"ACGTRYSWKMBDHVN"
_VALID_ID_BYTES = bytes(range(33, 127))
_VALID_QUAL_BY_OFFSET = {
    33: bytes(range(33, 127)),
    64: bytes(range(64, 127)),
}
Q_RANGE = 94
BATCH_BASES = 192 * 1024
_NATIVE_CHUNK_BYTES = 256 * 1024


class _ByteStream(Protocol):
    def read(self, size: int = -1, /) -> bytes: ...
    def readline(self, size: int = -1, /) -> bytes: ...


class _PrefixReader:
    """Minimal byte stream prepending unconsumed bytes ahead of an underlying reader."""

    def __init__(self, prefix: bytes, inner: _ByteStream):
        self._prefix = io.BytesIO(prefix)
        self._inner = inner

    def read(self, size: int = -1) -> bytes:
        chunk = self._prefix.read(size)
        if size >= 0 and len(chunk) >= size:
            return chunk
        remaining = -1 if size < 0 else size - len(chunk)
        tail = self._inner.read(remaining)
        return chunk + tail if chunk else tail

    def readline(self, size: int = -1) -> bytes:
        chunk = self._prefix.readline(size)
        if chunk:
            if chunk.endswith(b"\n") or (size >= 0 and len(chunk) >= size):
                return chunk
            remaining = -1 if size < 0 else size - len(chunk)
            tail = self._inner.readline(remaining)
            return chunk + tail
        return self._inner.readline(size)


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_FASTQ", message)


class DigestStream(io.RawIOBase):
    def __init__(self, file: BinaryIO):
        self.file = file
        self.digest = sha256()
        self.length = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self.file.read(len(buffer))
        read = len(data)
        memoryview(buffer)[:read] = data
        self.length += read
        if self.length > MAX_INPUT:
            raise ApiError(413, "FASTQ_INPUT_LIMIT", "FASTQ exceeds the 64 GiB source limit.")
        self.digest.update(data)
        return read


class Source:
    def __init__(self, path: Path, stack: ExitStack):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        self.file = stack.enter_context(os.fdopen(fd, "rb"))
        self.initial = os.fstat(self.file.fileno())
        if not stat.S_ISREG(self.initial.st_mode):
            raise invalid("Use a regular FASTQ file.")
        if not 0 < self.initial.st_size <= MAX_INPUT:
            raise invalid("Use a nonempty FASTQ input within the 64 GiB source limit.")
        self.raw = DigestStream(self.file)
        buffered = stack.enter_context(io.BufferedReader(self.raw))
        self.compressed = buffered.peek(2)[:2] == b"\x1f\x8b"
        self.reader: _ByteStream = (
            stack.enter_context(gzip.GzipFile(fileobj=buffered)) if self.compressed else buffered
        )
        self.path = path
        self.expanded = 0

    def line(self, number: int) -> bytes | None:
        data = self.reader.readline(MAX_READ_LENGTH + 3)
        if not data:
            return None
        self.expanded += len(data)
        if self.expanded > MAX_EXPANDED:
            raise ApiError(413, "FASTQ_INPUT_LIMIT", "Expanded FASTQ exceeds the 256 GiB limit.")
        if data[-1] == 10:
            data = data[:-1]
            if data and data[-1] == 13:
                data = data[:-1]
        elif data[-1] == 13:
            data = data[:-1]
        if len(data) > MAX_READ_LENGTH:
            raise invalid(f"FASTQ line or read exceeds 1,000,000 bytes at record {number}.")
        return data

    def provenance(self, role: str) -> dict:
        final = os.fstat(self.file.fileno())
        if (final.st_size, final.st_mtime_ns, final.st_ctime_ns) != (
            self.initial.st_size, self.initial.st_mtime_ns, self.initial.st_ctime_ns
        ) or self.raw.length != self.initial.st_size:
            raise invalid("FASTQ changed during the quality calculation.")
        return {"role": role, "filename": self.path.name, "sha256": self.raw.digest.hexdigest(),
                "bytes": self.raw.length, "format": "fastq.gz" if self.compressed else "fastq",
                "expanded_bytes": self.expanded}


@dataclass(frozen=True, slots=True)
class Record:
    identifier: bytes
    mate: int | None
    bases: bytes
    quality: bytes


def records(source: Source, offset: int, *, start_number: int = 0):
    valid_qual = _VALID_QUAL_BY_OFFSET.get(offset) or bytes(range(offset, 127))
    read_line = source.line
    number = start_number
    while (header := read_line(number + 1)) is not None:
        number += 1
        identifier, mate = read_name(header, number)
        first_seq = read_line(number)
        if first_seq is None or first_seq.startswith(b"+"):
            raise invalid(f"Missing or invalid nucleotide sequence at record {number}.")
        if not first_seq:
            raise invalid(f"Blank sequence line at record {number}.")
        next_line = read_line(number)
        if next_line is not None and next_line.startswith(b"+"):
            # Fast path: single-line sequence (standard 4-line FASTQ record).
            bases_bytes = first_seq.upper()
            plus_line: bytes | None = next_line
        else:
            bases_buf = bytearray(first_seq.upper())
            line = next_line
            while line is not None and not line.startswith(b"+"):
                if not line:
                    raise invalid(f"Blank sequence line at record {number}.")
                bases_buf.extend(line.upper())
                if len(bases_buf) > MAX_READ_LENGTH:
                    raise invalid(f"Read at record {number} exceeds 1,000,000 bases.")
                line = read_line(number)
            plus_line = line
            bases_bytes = bytes(bases_buf)
        if plus_line is None or not bases_bytes or bases_bytes.translate(None, ALLOWED_BASES):
            raise invalid(f"Missing or invalid nucleotide sequence at record {number}.")
        if len(plus_line) > 1 and plus_line[1:].strip():
            repeated_id, repeated_mate = read_name(b"@" + plus_line[1:], number)
            if repeated_id != identifier or repeated_mate not in (None, mate):
                raise invalid(f"Repeated FASTQ identifier disagrees at record {number}.")
        expected_len = len(bases_bytes)
        first_q = read_line(number)
        if not first_q:
            raise invalid(f"Truncated or blank quality data at record {number}.")
        if first_q.translate(None, valid_qual):
            raise invalid(f"Quality characters at record {number} disagree with the selected Phred encoding.")
        if len(first_q) == expected_len:
            quality_bytes = first_q
        elif len(first_q) > expected_len:
            raise invalid(f"Sequence and quality lengths disagree at record {number}.")
        else:
            quality_buf = bytearray(first_q)
            while len(quality_buf) < expected_len:
                fragment = read_line(number)
                if not fragment:
                    raise invalid(f"Truncated or blank quality data at record {number}.")
                if fragment.translate(None, valid_qual):
                    raise invalid(f"Quality characters at record {number} disagree with the selected Phred encoding.")
                quality_buf.extend(fragment)
            if len(quality_buf) != expected_len:
                raise invalid(f"Sequence and quality lengths disagree at record {number}.")
            quality_bytes = bytes(quality_buf)
        yield Record(identifier, mate, bases_bytes, quality_bytes)


def read_name(header: bytes, number: int) -> tuple[bytes, int | None]:
    if not header.startswith(b"@"):
        raise invalid(f"Missing or invalid FASTQ identifier at record {number}.")
    fields = header[1:].split(maxsplit=1)
    if not fields or fields[0].translate(None, _VALID_ID_BYTES):
        raise invalid(f"Missing or invalid FASTQ identifier at record {number}.")
    name = fields[0]
    suffix_mate = int(name[-1:]) if name.endswith((b"/1", b"/2")) else None
    description_mate = (int(fields[1][:1]) if len(fields) > 1 and fields[1].startswith((b"1:", b"2:")) else None)
    if suffix_mate is not None and description_mate not in (None, suffix_mate):
        raise invalid(f"Conflicting mate identifiers at record {number}.")
    name = name[:-2] if suffix_mate is not None else name
    if not name:
        raise invalid(f"Empty FASTQ identifier at record {number}.")
    return name, suffix_mate or description_mate


class Accumulator:
    def __init__(self, offset: int, max_cycles: int):
        self.offset = offset
        self.max_cycles = max_cycles
        self.reads = self.bases = 0
        self.shortest: int | None = None
        self.longest = 0
        self.histogram = np.zeros(Q_RANGE, dtype=np.int64)
        self.composition = np.zeros(128, dtype=np.int64)
        self.cycle_n, self.cycle_q, self.cycle_q30 = np.zeros((3, max_cycles), dtype=np.int64)
        self.lengths: dict[int, list[bytes]] = {}
        self.base_chunks: list[bytes] = []
        self.quality_chunks: list[bytes] = []
        self.pending = 0

    def consume(self, read: Record):
        n = len(read.bases)
        self.reads += 1
        self.bases += n
        self.shortest = n if self.shortest is None else min(self.shortest, n)
        self.longest = max(self.longest, n)
        self.base_chunks.append(read.bases)
        self.quality_chunks.append(read.quality)
        cycles = min(n, self.max_cycles)
        self.lengths.setdefault(cycles, []).append(read.quality[:cycles])
        self.pending += n
        if self.pending >= BATCH_BASES or len(self.base_chunks) >= 4096:
            self.flush()

    def flush(self):
        if not self.pending:
            return
        bases = np.frombuffer(b"".join(self.base_chunks), dtype=np.uint8)
        self.composition += np.bincount(bases, minlength=128)
        quality = np.frombuffer(b"".join(self.quality_chunks), dtype=np.uint8) - self.offset
        self.histogram += np.bincount(quality, minlength=Q_RANGE)
        for cycles, chunks in self.lengths.items():
            block = np.frombuffer(b"".join(chunks), dtype=np.uint8).reshape(-1, cycles) - self.offset
            self.cycle_n[:cycles] += block.shape[0]
            self.cycle_q[:cycles] += block.sum(axis=0, dtype=np.int64)
            self.cycle_q30[:cycles] += (block >= 30).sum(axis=0, dtype=np.int64)
        self.lengths.clear()
        self.base_chunks.clear()
        self.quality_chunks.clear()
        self.pending = 0

    def finish(self) -> dict:
        self.flush()
        counts = {letter: int(self.composition[ord(letter)]) for letter in "ACGTN"}
        canonical = sum(counts[c] for c in "ACGT")
        quality_sum = sum(i * int(n) for i, n in enumerate(self.histogram))
        return {
            "read_count": self.reads, "base_count": self.bases,
            "length_min": self.shortest, "length_max": self.longest,
            "length_mean": self.bases / self.reads,
            "base_counts": counts, "ambiguous_bases": self.bases - canonical,
            "gc_fraction_of_acgt": (counts["G"] + counts["C"]) / canonical if canonical else None,
            "mean_phred": quality_sum / self.bases,
            "q20_fraction": int(self.histogram[20:].sum()) / self.bases,
            "q30_fraction": int(self.histogram[30:].sum()) / self.bases,
            "quality_histogram": {str(i): int(n) for i, n in enumerate(self.histogram) if n},
            "cycles": [
                {"cycle": i + 1, "base_count": int(n), "mean_phred": int(self.cycle_q[i]) / int(n),
                 "q30_fraction": int(self.cycle_q30[i]) / int(n)}
                for i, n in enumerate(self.cycle_n) if n
            ],
        }


def _raise_native_fastq_error(rc: int, record_number: int) -> None:
    messages = {
        -2: f"FASTQ line or read exceeds 1,000,000 bytes at record {record_number}.",
        -3: f"Missing or invalid FASTQ identifier at record {record_number}.",
        -4: f"Missing or invalid nucleotide sequence at record {record_number}.",
        -5: f"Repeated FASTQ identifier disagrees at record {record_number}.",
        -6: f"Truncated or blank quality data at record {record_number}.",
        -7: f"Quality characters at record {record_number} disagree with the selected Phred encoding.",
        -8: f"Sequence and quality lengths disagree at record {record_number}.",
    }
    raise invalid(messages.get(rc, f"Invalid FASTQ record at record {record_number}."))


def _scan_single_native(source: Source, accum: Accumulator, native: ctypes.CDLL) -> None:
    stats = np.array([0, 0, -1, 0], dtype=np.int64)
    consumed = ctypes.c_size_t(0)
    leftover = b""

    while True:
        chunk = source.reader.read(_NATIVE_CHUNK_BYTES)
        is_eof = 1 if not chunk else 0
        if chunk:
            source.expanded += len(chunk)
            if source.expanded > MAX_EXPANDED:
                raise ApiError(413, "FASTQ_INPUT_LIMIT", "Expanded FASTQ exceeds the 256 GiB limit.")
        buf = (leftover + chunk) if leftover else chunk
        if not buf:
            break

        buf_view = np.frombuffer(buf, dtype=np.uint8)
        consumed.value = 0
        rc = int(
            native.oml_fastq_scan_chunk(
                buf_view.ctypes.data,
                len(buf),
                is_eof,
                accum.offset,
                accum.max_cycles,
                ctypes.byref(consumed),
                stats.ctypes.data,
                accum.composition.ctypes.data,
                accum.histogram.ctypes.data,
                accum.cycle_n.ctypes.data,
                accum.cycle_q.ctypes.data,
                accum.cycle_q30.ctypes.data,
            )
        )
        c_len = int(consumed.value)
        leftover = buf[c_len:]

        if rc == 0:
            if is_eof:
                if leftover:
                    _raise_native_fastq_error(-6, int(stats[0]) + 1)
                break
            continue

        if rc == 1 or rc == -1:
            # Seamless fallback to Python parser for multi-line wrapped sequences/qualities.
            accum.reads = int(stats[0])
            accum.bases = int(stats[1])
            accum.shortest = None if int(stats[2]) < 0 else int(stats[2])
            accum.longest = int(stats[3])
            source.expanded -= len(leftover)
            source.reader = _PrefixReader(leftover, source.reader)
            for read in records(source, accum.offset, start_number=accum.reads):
                accum.consume(read)
            return

        _raise_native_fastq_error(rc, int(stats[0]) + 1)

    accum.reads = int(stats[0])
    accum.bases = int(stats[1])
    accum.shortest = None if int(stats[2]) < 0 else int(stats[2])
    accum.longest = int(stats[3])


def analyze(path: Path, mate_path: Path | None = None, *, phred_offset: int = 33, max_profile_cycles: int = 500) -> dict:
    if phred_offset not in (33, 64) or not 1 <= max_profile_cycles <= 2000:
        raise invalid("Use Phred+33 or +64 and a cycle limit between 1 and 2000.")
    paths = [path] if mate_path is None else [path, mate_path]
    accum = [Accumulator(phred_offset, max_profile_cycles) for _ in paths]
    native = load_native_bio_kernels() if mate_path is None else None
    try:
        with ExitStack() as stack:
            sources = [Source(item, stack) for item in paths]
            if len(sources) == 2 and os.path.samestat(sources[0].initial, sources[1].initial):
                raise invalid("Mate paths point to the same file.")
            if native is not None and len(sources) == 1:
                _scan_single_native(sources[0], accum[0], native)
            else:
                iterators = [records(item, phred_offset) for item in sources]
                for index, reads in enumerate(zip_longest(*iterators), 1):
                    if len(reads) == 2:
                        a, b = reads
                        if a is None or b is None:
                            raise invalid(f"Mate files have unequal read counts (pair {index}).")
                        if a.identifier != b.identifier or a.mate not in (None, 1) or b.mate not in (None, 2):
                            raise invalid(f"Mate IDs or orientation disagree at pair {index}.")
                    for metric, read in zip(accum, reads, strict=True):
                        assert read is not None
                        metric.consume(read)
            if accum[0].reads == 0:
                raise invalid("FASTQ contains no reads.")
            roles = ("read",) if mate_path is None else ("read1", "read2")
            provenance = [item.provenance(role) for item, role in zip(sources, roles, strict=True)]
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid("FASTQ gzip is corrupt or truncated.") from None
    profiles = [{"role": role, **metric.finish()} for metric, role in zip(accum, roles, strict=True)]
    return {
        "analysis_version": VERSION, "validation": "not_assessed", "status": "qc_complete",
        "layout": "single_end" if mate_path is None else "paired_end",
        "analysis_options": {"phred_offset": phred_offset, "max_profile_cycles": max_profile_cycles},
        "sources": provenance, "reads": profiles,
        "combined": {"read_count": sum(p["read_count"] for p in profiles), "base_count": sum(p["base_count"] for p in profiles)},
        "warnings": ["CYCLE_PROFILE_TRUNCATED"] if any(p["length_max"] > max_profile_cycles for p in profiles) else [],
        "limitations": ["This report uses the specified Phred offset.", "The report summarizes input reads without trimming, alignment, or adapter and duplication tests."],
    }
