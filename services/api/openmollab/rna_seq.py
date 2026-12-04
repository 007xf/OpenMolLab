"""Splice-aware short-read RNA alignment, gene fragment counting and BAM export."""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import stat
import sys
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import file_digest
from itertools import groupby, zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO, Literal, Protocol
from zlib import error as ZlibError

from filelock import FileLock, Timeout

from . import processes
from .bio import reverse_complement
from .fastq_alignment import (
    MAX_CONTIGS,
    MIN_QUERY_COVERAGE,
    classify_fragment,
)
from .fastq_qc import ALLOWED_BASES, DigestStream, Record, Source, records
from .local_cli import read_bounded
from .storage import ApiError, sha256

RNASeqStrand = Literal["unstranded", "forward", "reverse"]
VERSION = "rna_seq_v1"
SMALL_REFERENCE_LIMIT = 512 * 1024 * 1024
REFERENCE_LIMIT = 4 * 1024**3
MAX_FASTA_LINE = 1024 * 1024
GTF_LIMIT = 2 * 1024**3
MAX_GTF_LINE = 64 * 1024
MAX_EXONS = 4_000_000
# Only the compatibility API that returns bytes has this memory ceiling.
MAX_BAM_BYTES = 128 * 1024 * 1024
MAX_READ_BASES = 10_000
INDEX_BATCH = "512M"
MIN_FREE_BYTES = 64 * 1024**2
INDEX_CACHE_VERSION = 1
_QNAME = re.compile(rb"[!-?A-~]{1,254}")
_CONTIG = re.compile(r"[0-9A-Za-z!#$%&+./:;?@^_|~-]+")
_ATTRIBUTES = re.compile(r'\s*([\w.-]+)\s+(?:"((?:[^"\\]|\\["\\])*)"|([^\s";]+))\s*(?:;|$)')


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_RNA_SEQ", message)


def _reference_limit() -> ApiError:
    mib = REFERENCE_LIMIT // (1024 * 1024)
    return ApiError(413, "RNA_SEQ_INPUT_LIMIT", f"Source or expanded RNA reference FASTA exceeds {mib} MiB.")


class InputDigest(DigestStream):
    def __init__(self, file: BinaryIO, limit: int, role: str):
        super().__init__(file)
        self.limit = limit
        self.role = role

    def readinto(self, buffer) -> int:
        read = super().readinto(memoryview(buffer)[:self.limit + 1 - self.length])
        if self.length > self.limit:
            if self.role == "reference":
                raise _reference_limit()
            raise annotation_limit()
        return read


def _snapshot_reference(path: Path, snapshot: Path) -> tuple[dict[str, int], dict]:
    """Copy validated FASTA in bounded memory and fingerprint the exact source bytes."""
    lengths: dict[str, int] = {}
    current: str | None = None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        with ExitStack() as stack:
            original = stack.enter_context(os.fdopen(fd, "rb"))
            initial = os.fstat(original.fileno())
            if not stat.S_ISREG(initial.st_mode) or initial.st_size == 0:
                raise invalid("Use a nonempty regular reference FASTA file.")
            if initial.st_size > REFERENCE_LIMIT:
                raise _reference_limit()
            raw = InputDigest(original, REFERENCE_LIMIT, "reference")
            buffered = stack.enter_context(io.BufferedReader(raw))
            compressed = buffered.peek(2)[:2] == b"\x1f\x8b"
            source = stack.enter_context(gzip.GzipFile(fileobj=buffered)) if compressed else buffered
            target = stack.enter_context(snapshot.open("wb"))
            expanded = 0
            for number, line in enumerate(iter(lambda: source.readline(MAX_FASTA_LINE + 1), b""), 1):
                expanded += len(line)
                if expanded > REFERENCE_LIMIT:
                    raise _reference_limit()
                if len(line) > MAX_FASTA_LINE:
                    raise invalid(f"Reference FASTA line {number} exceeds 1 MiB. Wrap the sequence lines.")
                line = line.strip()
                if not line:
                    continue
                if line.startswith(b">"):
                    if current is not None and lengths[current] == 0:
                        raise invalid(f"Empty reference contig before FASTA line {number}.")
                    fields = line[1:].split(maxsplit=1)
                    current = fields[0].decode("ascii", errors="replace") if fields else ""
                    if (len(current) > 200 or _CONTIG.fullmatch(current) is None or current in lengths):
                        raise invalid(f"Missing, invalid or duplicate SAM-compatible contig ID at FASTA line {number}.")
                    if len(lengths) >= MAX_CONTIGS:
                        raise ApiError(413, "RNA_SEQ_INPUT_LIMIT", "Too many reference contigs.")
                    lengths[current] = 0
                    target.write(f">{current}\n".encode("ascii"))
                else:
                    sequence = line.upper()
                    if current is None or sequence.translate(None, ALLOWED_BASES):
                        raise invalid(f"Expected a valid FASTA nucleotide line at line {number}.")
                    lengths[current] += len(sequence)
                    if lengths[current] >= 2**31:
                        raise invalid("A reference contig exceeds the signed BAM coordinate limit.")
                    target.write(sequence + b"\n")
            final = os.fstat(original.fileno())
            if (initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns) != (
                final.st_size, final.st_mtime_ns, final.st_ctime_ns
            ) or raw.length != initial.st_size:
                raise invalid("The reference FASTA changed during the analysis input snapshot.")
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid("Reference FASTA gzip is corrupt or truncated.") from None
    if current is None or lengths[current] == 0:
        raise invalid("Provide at least one nonempty reference contig and no empty contigs.")
    provenance = {"role": "reference", "filename": path.name, "format": "fasta.gz" if compressed else "fasta",
                  "sha256": raw.digest.hexdigest(), "bytes": raw.length, "expanded_bytes": expanded}
    return lengths, provenance


def _require_complete_index(index: Any, lengths: dict[str, int]) -> None:
    # mappy reads only the first index part. Check the complete dictionary and
    # test the last base plus one to verify each length without reading contigs.
    if not index or list(index.seq_names) != list(lengths) or any(
        len(index.seq(name, length - 1, length + 1) or "") != 1 for name, length in lengths.items()
    ):
        raise invalid("The local index does not contain the complete FASTA reference.")


def _exon_metadata(text: str, line: int) -> tuple[str, str | None]:
    fields: dict[str, str] = {}
    text = text.rstrip()
    offset = 0
    while offset < len(text):
        parsed = _ATTRIBUTES.match(text, offset)
        if not parsed:
            raise invalid(f"Malformed GTF attributes at exon line {line}.")
        key, quoted, unquoted = parsed.groups()
        if key in {"gene_id", "gene_name"}:
            value = re.sub(r'\\(["\\])', r'\1', quoted) if quoted is not None else unquoted
            if not 1 <= len(value) <= 200 or not value.isprintable() or key in fields:
                raise invalid(f"Invalid or duplicated GTF {key} at exon line {line}.")
            fields[key] = value
        offset = parsed.end()
    if "gene_id" not in fields:
        raise invalid(f"GTF exon at line {line} is missing gene_id.")
    return fields["gene_id"], fields.get("gene_name")


class _LineReader(Protocol):
    def readline(self, size: int = -1, /) -> bytes: ...


@dataclass(frozen=True, slots=True)
class Gene:
    contig: str
    strand: str
    name: str | None


@dataclass(frozen=True, slots=True)
class Exon:
    start: int
    end: int
    gene_id: str


class Annotation:
    """Index union coordinates of GTF exons by contig and retain gene metadata."""

    def __init__(self, raw: bytes | _LineReader, lengths: dict[str, int]):
        intervals: dict[str, list[Exon]] = defaultdict(list)
        self.genes: dict[str, Gene] = {}
        self.exon_count = 0
        self.expanded_bytes = 0
        gene_ids: dict[str, str] = {}
        try:
            stream = io.BytesIO(raw) if isinstance(raw, bytes) else raw
            for number, encoded in enumerate(iter(lambda: stream.readline(MAX_GTF_LINE + 1), b""), 1):
                self.expanded_bytes += len(encoded)
                if self.expanded_bytes > GTF_LIMIT:
                    raise annotation_limit()
                if len(encoded) > MAX_GTF_LINE:
                    raise invalid(f"GTF line {number} exceeds the 64 KiB line limit.")
                line = encoded.decode("utf-8")
                if not line.strip() or line.startswith("#"):
                    continue
                columns = line.rstrip("\r\n").split("\t")
                if len(columns) != 9:
                    raise invalid(f"Expected nine tab-separated GTF fields at line {number}.")
                contig, _, feature, start, end, _, strand, _, attributes = columns
                if feature != "exon":
                    continue
                if (contig not in lengths or strand not in {"+", "-"}
                        or not re.fullmatch(r"[0-9]{1,12}", start) or not re.fullmatch(r"[0-9]{1,12}", end)):
                    raise invalid(f"Invalid exon contig, strand or coordinates at GTF line {number}.")
                lo, hi = int(start) - 1, int(end)
                if not 0 <= lo < hi <= lengths[contig]:
                    raise invalid(f"GTF exon is outside its reference contig at line {number}.")
                gene_id, name = _exon_metadata(attributes, number)
                gene_id = gene_ids.setdefault(gene_id, gene_id)
                record = self.genes.setdefault(gene_id, Gene(contig, strand, name))
                if ((record.contig, record.strand) != (contig, strand)
                        or (name is not None and record.name not in {None, name})):
                    raise invalid(f"Inconsistent contig, strand or name for a gene at GTF line {number}.")
                if record.name is None and name is not None:
                    self.genes[gene_id] = Gene(contig, strand, name)
                self.exon_count += 1
                if self.exon_count > MAX_EXONS:
                    raise ApiError(413, "RNA_SEQ_INPUT_LIMIT", f"GTF exceeds {MAX_EXONS:,} exon rows.")
                intervals[contig].append(Exon(lo, hi, gene_id))
        except UnicodeError:
            raise invalid("GTF must be UTF-8.") from None
        if not self.genes:
            raise invalid("GTF must contain at least one exon with a gene_id.")

        self.index: dict[str, tuple[list[Exon], list[int], list[int]]] = {}
        for contig, items in intervals.items():
            ordered = sorted(set(items), key=lambda item: (item.start, item.end, item.gene_id))
            prefix_ends = []
            last_end = 0
            for item in ordered:
                last_end = max(last_end, item.end)
                prefix_ends.append(last_end)
            self.index[contig] = (ordered, [item.start for item in ordered], prefix_ends)

    def overlaps(self, hit: Any, strand: str | None) -> set[str]:
        if hit.ctg not in self.index:
            return set()
        ordered, starts, prefix_ends = self.index[hit.ctg]
        pos = hit.r_st
        genes = set()
        for width, code in hit.cigar:
            if code in {0, 7, 8}:  # Aligned bases (M, =, X) only.
                end = pos + width
                idx = bisect_left(starts, end) - 1
                while idx >= 0 and prefix_ends[idx] > pos:
                    item = ordered[idx]
                    if item.end > pos and (strand is None or self.genes[item.gene_id].strand == strand):
                        genes.add(item.gene_id)
                        if len(genes) > 1:
                            return genes
                    idx -= 1
                pos = end
            elif code in {2, 3}:  # D and intron N consume reference but not an aligned read base.
                pos += width
        return genes


def annotation_limit() -> ApiError:
    limit = GTF_LIMIT // (1024 * 1024)
    return ApiError(413, "RNA_SEQ_INPUT_LIMIT", f"Source or expanded RNA annotation GTF exceeds {limit} MiB.")


def _annotation(path: Path, lengths: dict[str, int]) -> tuple[Annotation, dict]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        with ExitStack() as stack:
            original = stack.enter_context(os.fdopen(fd, "rb"))
            initial = os.fstat(original.fileno())
            if not stat.S_ISREG(initial.st_mode) or initial.st_size == 0:
                raise invalid("Use a nonempty regular GTF annotation file.")
            if initial.st_size > GTF_LIMIT:
                raise annotation_limit()
            raw = InputDigest(original, GTF_LIMIT, "annotation")
            buffered = stack.enter_context(io.BufferedReader(raw))
            compressed = buffered.peek(2)[:2] == b"\x1f\x8b"
            source = stack.enter_context(gzip.GzipFile(fileobj=buffered)) if compressed else buffered
            result = Annotation(source, lengths)
            final = os.fstat(original.fileno())
            if (initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns) != (
                final.st_size, final.st_mtime_ns, final.st_ctime_ns
            ) or raw.length != initial.st_size:
                raise invalid("The annotation GTF changed during the analysis input snapshot.")
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid("Annotation GTF gzip is corrupt or truncated.") from None
    return result, {"role": "annotation", "filename": path.name, "format": "gtf.gz" if compressed else "gtf",
                    "sha256": raw.digest.hexdigest(), "bytes": raw.length, "expanded_bytes": result.expanded_bytes}


def _call(aligner: Any, read: Record, buffer: Any, min_mapq: int) -> tuple[str, Any]:
    hits = [hit for hit in aligner.map(read.bases, name=read.identifier, buf=buffer)
            if hit.cigar and hit.q_en - hit.q_st >= MIN_QUERY_COVERAGE * len(read.bases)]
    if not hits:
        return "unmapped", None
    primary = [hit for hit in hits if hit.is_primary]
    if len(primary) != 1:
        return "ambiguous", None
    return _mapping_state(primary[0], min_mapq)


def _validate_read(read: Record) -> None:
    if len(read.bases) > MAX_READ_BASES:
        raise invalid(f"The RNA short-read aligner accepts reads of at most {MAX_READ_BASES:,} bases.")
    if _QNAME.fullmatch(read.identifier) is None:
        raise invalid("FASTQ read identifiers must fit the SAM/BAM QNAME field (1–254 printable ASCII excluding @).")


def _mapping_state(hit: Any, min_mapq: int) -> tuple[str, Any]:
    if hit.mapq == 0:
        return "ambiguous", hit
    if hit.mapq < min_mapq:
        return "low_mapq", hit
    return "mapped", hit


def _read_fragments(readers: list[Source], phred_offset: int) -> Iterator[list[Record]]:
    inputs = (records(reader, phred_offset) for reader in readers)
    for fragment, pair in enumerate(zip_longest(*inputs), 1):
        reads = [read for read in pair if read is not None]
        if len(reads) != len(readers):
            raise invalid(f"Mate files have unequal read counts at pair {fragment}.")
        if len(reads) == 2 and (reads[0].identifier != reads[1].identifier
                                or reads[0].mate not in (None, 1) or reads[1].mate not in (None, 2)):
            raise invalid(f"Mate IDs or orientation disagree at pair {fragment}.")
        for read in reads:
            _validate_read(read)
        yield reads


def _native_engine() -> tuple[Path, str]:
    resources = Path(sys.executable).absolute().parent.parent.parent
    bundled = resources / "Tools/minimap2"
    configured = os.getenv("OPENMOLLAB_MINIMAP2")
    executable = bundled if bundled.is_file() else (Path(configured).absolute() if configured else None)
    if executable is None or not executable.is_file() or not os.access(executable, os.X_OK):
        raise ApiError(503, "RNA_SEQ_ENGINE_UNAVAILABLE", "A whole-genome RNA-seq analysis needs the Minimap2 2.30 command. Use the bundled app or set OPENMOLLAB_MINIMAP2.")
    version = processes.execute([str(executable), "--version"], timeout=10, limit=4096).strip()
    if not re.fullmatch(r"2\.30(?:-r[0-9]+)?", version):
        raise ApiError(503, "RNA_SEQ_ENGINE_UNAVAILABLE", "Whole-genome RNA-seq requires Minimap2 2.30.")
    return executable, version


def _stat_identity(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _reference_fingerprint(path: Path) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        initial = os.fstat(stream.fileno())
        if not stat.S_ISREG(initial.st_mode) or initial.st_size == 0:
            raise invalid("Use a nonempty regular reference FASTA file.")
        if initial.st_size > REFERENCE_LIMIT:
            raise _reference_limit()
        compressed = stream.read(2) == b"\x1f\x8b"
        stream.seek(0)
        digest = file_digest(stream, "sha256").hexdigest()
        if _stat_identity(initial) != _stat_identity(os.fstat(stream.fileno())):
            raise invalid("The reference FASTA changed during index lookup.")
    return {"role": "reference", "filename": path.name, "format": "fasta.gz" if compressed else "fasta",
            "sha256": digest, "bytes": initial.st_size}


def _file_checksum(path: Path) -> tuple[int, str]:
    with path.open("rb") as stream:
        return os.fstat(stream.fileno()).st_size, file_digest(stream, "sha256").hexdigest()


def _cached_manifest(index: Path, manifest: Path, settings: dict) -> dict | None:
    try:
        if not index.is_file() or index.is_symlink() or manifest.is_symlink():
            return None
        value = json.loads(read_bounded(manifest, 4 * 1024 * 1024))
        if value["settings"] != settings or not isinstance(value["lengths"], dict):
            return None
        if not 0 < value["expanded_bytes"] <= REFERENCE_LIMIT or value["mode"] not in {"single_part", "multipart"}:
            return None
        size, digest = _file_checksum(index)
        if (size, digest) != (value["index_bytes"], value["index_sha256"]):
            return None
        return value
    except (ApiError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _cached_reference(mappy: Any, reference: Path, snapshot: Path, cache: Path) -> tuple[Path, dict[str, int], dict, dict]:
    """Reuse an immutable index for the exact input bytes, or build it under a lock."""
    source = _reference_fingerprint(reference)
    settings = {"sha256": source["sha256"], "bytes": source["bytes"], "preset": "splice:sr",
                "single_part_limit": SMALL_REFERENCE_LIMIT, "batch": INDEX_BATCH, "mappy": mappy.__version__,
                "version": INDEX_CACHE_VERSION}
    key = sha256(json.dumps(settings, sort_keys=True).encode("utf-8"))
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    index, sidecar = cache / f"{key}.mmi", cache / f"{key}.json"
    try:
        with FileLock(str(cache / f"{key}.lock"), timeout=3600):
            cached = _cached_manifest(index, sidecar, settings)
            if cached is not None:
                return index, cached["lengths"], source | {"expanded_bytes": cached["expanded_bytes"]}, {
                    "status": "hit", "key": key, "sha256": cached["index_sha256"], "mode": cached["mode"]}
            lengths, snapshot_source = _snapshot_reference(reference, snapshot)
            if any(snapshot_source.get(field) != value for field, value in source.items()):
                raise invalid("The reference FASTA changed before its index could be built.")
            mode = "multipart" if snapshot_source["expanded_bytes"] > SMALL_REFERENCE_LIMIT else "single_part"
            with TemporaryDirectory(prefix=".building-", dir=cache) as temp:
                staging = Path(temp)
                built = staging / "reference.mmi"
                _require_working_space(staging)
                if mode == "multipart":
                    binary, _ = _native_engine()
                    processes.execute([str(binary), "-x", "splice:sr", "-I", INDEX_BATCH, "-t", "2",
                                       "-d", str(built), str(snapshot)], timeout=4 * 3600,
                                      monitor=lambda: _require_working_space(staging), group=True)
                else:
                    aligner = mappy.Aligner(str(snapshot), preset="splice:sr", best_n=5, n_threads=1, fn_idx_out=str(built))
                    _require_complete_index(aligner, lengths)
                size, digest = _file_checksum(built)
                if size == 0:
                    raise invalid("Minimap2 did not write a usable reference index.")
                metadata = {"settings": settings, "lengths": lengths, "expanded_bytes": snapshot_source["expanded_bytes"],
                            "index_bytes": size, "index_sha256": digest, "mode": mode}
                label = staging / "reference.json"
                label.write_text(json.dumps(metadata), encoding="utf-8")
                os.replace(built, index)
                os.replace(label, sidecar)
            return index, lengths, snapshot_source, {"status": "built", "key": key, "sha256": digest, "mode": mode}
    except Timeout:
        raise ApiError(423, "RNA_REFERENCE_INDEX_BUSY", "Another analysis is still building this reference index.") from None


@dataclass(frozen=True, slots=True)
class NativeHit:
    ctg: str
    r_st: int
    r_en: int
    strand: int
    q_st: int
    q_en: int
    cigar: list[tuple[int, int]]
    NM: int
    trans_strand: int
    mapq: int


def _native_call(alignments: Iterator[Any], length: int, min_mapq: int) -> tuple[str, NativeHit | None]:
    primary = [row for row in alignments if not (row.is_unmapped or row.is_secondary or row.is_supplementary)
               and row.query_alignment_length >= MIN_QUERY_COVERAGE * length]
    if not primary:
        return "unmapped", None
    if len(primary) != 1:
        return "ambiguous", None
    row = primary[0]
    start, end = row.query_alignment_start, row.query_alignment_end
    if row.is_reverse:
        start, end = length - end, length - start
    transcript = row.get_tag("ts") if row.has_tag("ts") else ""
    hit = NativeHit(row.reference_name, row.reference_start, row.reference_end, -1 if row.is_reverse else 1,
                    start, end, [(size, code) for code, size in row.cigartuples if code not in {4, 5}],
                    row.get_tag("NM"), {"+": 1, "-": -1}.get(transcript, 0), row.mapping_quality)
    return _mapping_state(hit, min_mapq)


def _require_working_space(location: Path) -> None:
    if shutil.disk_usage(location).free < MIN_FREE_BYTES:
        raise ApiError(507, "RNA_SEQ_DISK_SPACE", "RNA-seq needs at least 64 MiB free on the working volume.")


def _write_native_queries(query: Path, names: Path, readers: list[Source], phred_offset: int) -> int:
    count = 0
    convert_quality = bytes(min(max(code - phred_offset + 33, 0), 255) for code in range(256))
    with query.open("wb") as target, names.open("wb") as identifiers:
        for group in _read_fragments(readers, phred_offset):
            for read in group:
                count += 1
                quality = read.quality.translate(convert_quality)
                row = b"@q%d\n%s\n+\n%s\n" % (count, read.bases, quality)
                if count % 4096 == 0:
                    _require_working_space(query.parent)
                target.write(row)
                identifiers.write(read.identifier + b"\n")
    if not count:
        raise invalid("FASTQ contains no reads.")
    return count


def _saved_queries(reader: BinaryIO) -> Iterator[Record]:
    """Replay our already validated four-line FASTQ snapshot without a source-file cap."""
    while header := reader.readline():
        bases, separator, quality = reader.readline(), reader.readline(), reader.readline()
        if not header.startswith(b"@q") or separator != b"+\n" or not quality:
            raise invalid("The RNA-seq query snapshot is incomplete.")
        yield Record(header[1:-1], None, bases[:-1], quality[:-1])


def _native_fragments(pysam: Any, binary: Path, reference: Path, lengths: dict[str, int], work: Path,
                      readers: list[Source], phred_offset: int, min_mapq: int) -> Iterator[tuple[list[Record], list[tuple[str, Any]]]]:
    query, names = work / "queries.fq", work / "original-names.txt"
    sam, prefix = work / "merged.sam", work / "split-index"
    expected = _write_native_queries(query, names, readers, phred_offset)

    processes.execute([str(binary), "-ax", "splice:sr", "-I", INDEX_BATCH, "-K", "16M", "-t", "2",
                       "--split-prefix", str(prefix), "--secondary=yes", "-N", "5", "-o", str(sam),
                       str(reference), str(query)], timeout=24 * 3600, limit=4 * 1024 * 1024,
                      monitor=lambda: _require_working_space(work), group=True)
    with ExitStack() as stack:
        actual = stack.enter_context(pysam.AlignmentFile(str(sam), "r"))
        input_source = stack.enter_context(query.open("rb"))
        qnames = stack.enter_context(names.open("rb"))
        if dict(zip(actual.references, actual.lengths, strict=True)) != lengths or tuple(lengths) != actual.references:
            raise invalid("Minimap2 did not return the complete reference dictionary.")
        mappings = groupby(actual.fetch(until_eof=True), key=lambda row: row.query_name)
        group: list[Record] = []
        calls: list[tuple[str, Any]] = []
        n = 0
        for n, (read, identifier, result) in enumerate(zip(_saved_queries(input_source), qnames, mappings, strict=True), 1):
            key, rows = result
            if read.identifier != f"q{n}".encode("ascii") or key != f"q{n}":
                raise invalid("Minimap2 did not return one merged query group in FASTQ order.")
            group.append(Record(identifier.removesuffix(b"\n"), None, read.bases, read.quality))
            calls.append(_native_call(rows, len(read.bases), min_mapq))
            if n % len(readers) == 0:
                yield group, calls
                group, calls = [], []
        if n != expected or group:
            raise invalid("Minimap2 returned an incomplete set of query groups.")


def _gene_call(calls: list[tuple[str, Any]], annotation: Annotation, strand: RNASeqStrand) -> tuple[str, str | None]:
    expected = None
    if strand != "unstranded":
        expected = "+" if (calls[0][1].strand == 1) == (strand == "forward") else "-"
    genes: set[str] = set()
    for _, hit in calls:
        genes.update(annotation.overlaps(hit, expected))
    if len(genes) == 1:
        return "assigned", genes.pop()
    return ("ambiguous_overlap" if genes else "no_exonic_overlap"), None


def _fill_alignment(segment: Any, read: Record, hit: Any, phred_offset: int, ref_ids: dict[str, int]) -> bool:
    segment.query_name = read.identifier.decode("ascii")
    segment.is_unmapped = hit is None
    segment.is_reverse = hit is not None and hit.strand == -1
    bases = read.bases.decode("ascii")
    quality = read.quality[::-1] if segment.is_reverse else read.quality
    segment.query_sequence = reverse_complement(bases) if segment.is_reverse else bases
    segment.query_qualities = array("B", (item - phred_offset for item in quality))
    if hit is None:
        return False
    segment.reference_id = ref_ids[hit.ctg]
    segment.reference_start = hit.r_st
    segment.mapping_quality = hit.mapq
    segment.set_tag("NM", hit.NM, value_type="i")
    if hit.trans_strand in {-1, 1}:
        segment.set_tag("ts", "+" if hit.trans_strand == 1 else "-", value_type="A")
    cigar = [(code, length) for length, code in hit.cigar]
    leading, trailing = hit.q_st, len(read.bases) - hit.q_en
    if segment.is_reverse:
        leading, trailing = trailing, leading
    if leading:
        cigar.insert(0, (4, leading))
    if trailing:
        cigar.append((4, trailing))
    segment.cigartuples = cigar
    return any(code == 3 for code, _ in cigar)


def _pair_segments(left: Any, right: Any, proper: bool) -> None:
    left.is_paired = right.is_paired = True
    left.is_read1, right.is_read2 = True, True
    left.is_proper_pair = right.is_proper_pair = proper
    for segment, other in ((left, right), (right, left)):
        segment.mate_is_unmapped = other.is_unmapped
        segment.mate_is_reverse = other.is_reverse
        if segment.is_unmapped and not other.is_unmapped:
            segment.reference_id, segment.reference_start = other.reference_id, other.reference_start
    for segment, other in ((left, right), (right, left)):
        segment.next_reference_id, segment.next_reference_start = other.reference_id, other.reference_start
    if not left.is_unmapped and not right.is_unmapped and left.reference_id == right.reference_id:
        outer = max(left.reference_end, right.reference_end) - min(left.reference_start, right.reference_start)
        left.template_length = outer if left.reference_start <= right.reference_start else -outer
        right.template_length = -left.template_length


def _bam_header(pysam: Any, lengths: dict[str, int], mapper_version: str) -> Any:
    return pysam.AlignmentHeader.from_dict({
        "HD": {"VN": "1.6", "SO": "unsorted"},
        "SQ": [{"SN": name, "LN": length} for name, length in lengths.items()],
        "PG": [{"ID": "openmollab", "PN": "OpenMolLab", "VN": VERSION},
               {"ID": "minimap2", "PN": "minimap2", "VN": mapper_version, "PP": "openmollab", "DS": "splice:sr"}],
    })


def _enforce_bam_budget(path: Path) -> None:
    if path.stat().st_size > MAX_BAM_BYTES:
        raise ApiError(413, "RNA_SEQ_BAM_LIMIT", f"BAM exceeds the {MAX_BAM_BYTES // (1024 * 1024)} MiB size limit.")


def _analyze_staged(path: Path, reference: Path, annotation: Path, mate_path: Path | None, *,
                    sorted_bam: Path, index_cache: Path | None, phred_offset: int, min_mapq: int,
                    library_strand: RNASeqStrand, max_fragment_bases: int) -> tuple[dict, dict]:
    if (phred_offset not in {33, 64} or type(min_mapq) is not int or not 1 <= min_mapq <= 60
            or library_strand not in {"unstranded", "forward", "reverse"}
            or type(max_fragment_bases) is not int or not 1 <= max_fragment_bases <= 10_000_000):
        raise invalid("Invalid quality offset, MAPQ threshold, library strand, or maximum fragment span.")
    try:
        import mappy
        import pysam
    except ImportError:
        raise ApiError(503, "RNA_SEQ_ENGINE_UNAVAILABLE", "The local mappy or pysam engine is unavailable.") from None

    states: Counter[str] = Counter()
    gene_states: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    spliced, mapped, fragments = 0, 0, 0
    paths = [path] if mate_path is None else [path, mate_path]
    roles = ["read"] if mate_path is None else ["read1", "read2"]
    engine = {"name": "minimap2", "version": mappy.__version__, "preset": "splice:sr", "pysam_version": pysam.__version__}
    cache_info: dict = {"status": "disabled"}
    try:
        with TemporaryDirectory(prefix="openmollab-rna-") as scratch, ExitStack() as stack:
            work = Path(scratch)
            _require_working_space(work)
            _require_working_space(sorted_bam.parent)
            local_reference = work / "reference.fa"
            if index_cache is None:
                lengths, ref_source = _snapshot_reference(reference, local_reference)
                index = local_reference
            else:
                index, lengths, ref_source, cache_info = _cached_reference(mappy, reference, local_reference, index_cache)
            genes, exon_source = _annotation(annotation, lengths)
            readers = [Source(item, stack) for item in paths]
            if len(readers) == 2 and os.path.samestat(readers[0].initial, readers[1].initial):
                raise invalid("Mate paths point to the same file.")
            if ref_source["expanded_bytes"] > SMALL_REFERENCE_LIMIT:
                executable, version = _native_engine()
                engine.update(backend="minimap2_split_merge", native_version=version, index_batch=INDEX_BATCH)
                paired_calls = _native_fragments(pysam, executable, index, lengths, work, readers,
                                                 phred_offset, min_mapq)
                output_phred = 33
            else:
                aligner = mappy.Aligner(str(index), preset="splice:sr", best_n=5, n_threads=1)
                _require_complete_index(aligner, lengths)
                buffer = mappy.ThreadBuffer()
                paired_calls = ((reads, [_call(aligner, read, buffer, min_mapq) for read in reads])
                                for reads in _read_fragments(readers, phred_offset))
                output_phred = phred_offset
            ref_ids = {name: ordinal for ordinal, name in enumerate(lengths)}
            unsorted = work / "unsorted.bam"
            with pysam.AlignmentFile(str(unsorted), "wb", header=_bam_header(pysam, lengths, engine.get("native_version", engine["version"]))) as output:
                for fragments, (reads, calls) in enumerate(paired_calls, 1):
                    status = classify_fragment(calls, max_fragment_bases)
                    if status == "counted":
                        status = "accepted"
                        gene_status, gene = _gene_call(calls, genes, library_strand)
                        gene_states[gene_status] += 1
                        if gene is not None:
                            counts[gene] += 1
                    states[status] += 1

                    segments = []
                    for read, (_, hit) in zip(reads, calls, strict=True):
                        segment = pysam.AlignedSegment(output.header)
                        spliced += int(_fill_alignment(segment, read, hit, output_phred, ref_ids))
                        mapped += int(not segment.is_unmapped)
                        segments.append(segment)
                    if len(segments) == 2:
                        _pair_segments(segments[0], segments[1], proper=status == "accepted")
                    for segment in segments:
                        output.write(segment)
                    if fragments % 4096 == 0:
                        _require_working_space(work)
            if not fragments:
                raise invalid("FASTQ contains no reads.")
            sources = [item.provenance(role) for item, role in zip(readers, roles, strict=True)]
            _require_working_space(work)
            _require_working_space(sorted_bam.parent)
            pysam.sort("--no-PG", "-m", "64M", "-T", str(work / "sort"), "-o", str(sorted_bam), str(unsorted))
            bam_size, bam_hash = _file_checksum(sorted_bam)
    except (gzip.BadGzipFile, EOFError, ZlibError):
        raise invalid("FASTQ gzip is corrupt or truncated.") from None
    except pysam.SamtoolsError:
        raise invalid("The local BAM engine did not complete coordinate sorting.") from None

    read_count = fragments * len(paths)
    bam_descriptor = {"format": "bam", "sorting": "coordinate", "records": read_count,
                      "bytes": bam_size, "sha256": bam_hash}
    gene_counts = [{"gene_id": gene_id, "gene_name": row.name, "contig": row.contig, "strand": row.strand,
                    "fragment_count": counts[gene_id]} for gene_id, row in sorted(genes.genes.items())]
    return {
        "status": "rna_seq_complete", "validation": "not_assessed", "analysis_version": VERSION,
        "layout": "paired_end" if mate_path is not None else "single_end",
        "engine": engine,
        "analysis_options": {"phred_offset": phred_offset, "min_mapq": min_mapq, "library_strand": library_strand,
                             "max_fragment_bases": max_fragment_bases},
        "sources": [*sources, ref_source, exon_source],
        "summary": {"fragment_count": fragments, "read_count": read_count, "accepted_fragments": states["accepted"],
                    "assigned_fragments": gene_states["assigned"], "mapped_reads": mapped, "spliced_reads": spliced,
                    "annotation_gene_count": len(genes.genes), "annotation_exon_rows": genes.exon_count,
                    "fragment_statuses": dict(states), "gene_statuses": dict(gene_states)},
        "gene_counts": gene_counts, "bam": bam_descriptor,
        "warnings": [] if gene_states["assigned"] else ["NO_GENE_FRAGMENTS_ASSIGNED"],
        "limitations": [
            "Minimap2 splice:sr maps mates independently with at least 80% query coverage; one-pass alignment.",
            "BAM contains one primary or unmapped record per input read; secondary or supplementary records are omitted.",
            "Paired counts require two accepted inward-facing alignments on one contig within the configured genomic span.",
            "Gene counts use GTF exonic overlap of aligned bases. Each accepted fragment is assigned at most once.",
            "Stranded libraries specify whether the first (or single) read agrees with or opposes the transcript strand.",
        ],
    }, {"reference_index": cache_info}


def analyze_to_files(path: Path, reference: Path, annotation: Path, mate_path: Path | None = None, *,
                     output_bam: Path, index_cache: Path | None = None, phred_offset: int = 33, min_mapq: int = 20,
                     library_strand: RNASeqStrand = "unstranded", max_fragment_bases: int = 100_000) -> tuple[dict, dict]:
    """Run local splice:sr and atomically publish a BAM, streaming the artifact on disk."""
    if output_bam.exists() or output_bam.is_symlink():
        raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output BAM path.")
    with TemporaryDirectory(prefix=".openmollab-rna-output-", dir=output_bam.parent) as scratch:
        staged = Path(scratch) / "alignments.bam"
        report, runtime = _analyze_staged(path, reference, annotation, mate_path, sorted_bam=staged,
                                          index_cache=index_cache, phred_offset=phred_offset, min_mapq=min_mapq,
                                          library_strand=library_strand, max_fragment_bases=max_fragment_bases)
        try:
            os.link(staged, output_bam)
        except FileExistsError:
            raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output BAM path.") from None
    return report, runtime


def analyze(path: Path, reference: Path, annotation: Path, mate_path: Path | None = None, *,
            phred_offset: int = 33, min_mapq: int = 20, library_strand: RNASeqStrand = "unstranded",
            max_fragment_bases: int = 100_000) -> tuple[dict, bytes]:
    """Compatibility API for callers requiring a small BAM in memory."""
    with TemporaryDirectory(prefix="openmollab-rna-compat-") as scratch:
        bam = Path(scratch) / "alignments.bam"
        report, _ = analyze_to_files(path, reference, annotation, mate_path, output_bam=bam, phred_offset=phred_offset,
                                     min_mapq=min_mapq, library_strand=library_strand,
                                     max_fragment_bases=max_fragment_bases)
        _enforce_bam_budget(bam)
        return report, read_bounded(bam, MAX_BAM_BYTES)
