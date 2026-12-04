"""Derive deterministic feature-by-barcode UMI counts from local paired FASTQ."""
from __future__ import annotations

import gzip
import io
import os
import re
import sqlite3
import stat
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, closing
from fractions import Fraction
from functools import lru_cache
from hashlib import file_digest
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zlib import error as ZlibError

from . import single_cell_droplets, single_cell_qc
from .fastq_qc import ALLOWED_BASES, DigestStream, Record, Source, records
from .single_cell_droplets import DROPLET_BUNDLE, MEX_BUNDLE, MEX_FILES, write_mex
from .storage import ApiError

VERSION = "single_cell_umi_v1"
DROPLET_VERSION = "single_cell_umi_v2"
AUTO_DROPLET_VERSION = "single_cell_umi_v3"
MODELED_DROPLET_VERSION = "single_cell_umi_v4"
MAX_TRANSCRIPTOME_BYTES = 512 * 1024**2
MAX_TRANSCRIPTS = 1_000_000
MAX_WHITELIST_BYTES = 256 * 1024**2
MAX_MAP_BYTES = 256 * 1024**2
MAX_INDEX_HITS = 21
MAX_CDNA_LENGTH = 10_000
MIN_QUERY_COVERAGE = .80
MIN_MATCH_FRACTION = .90
_IDENTIFIER = re.compile(r"[!-~]{1,160}")
_BASES = b"ACGT"


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_SINGLE_CELL_UMI", message)


def validate_droplet_options(barcode_correction: str, max_correction_phred: int, cell_min_umis: int | None,
                             ambient_fraction: float | None, background_max_umis: int | None,
                             min_background_barcodes: int, min_background_umis: int, *,
                             auto_cell_calling: bool, auto_ambient: bool,
                             ambient_marker_genes: tuple[str, ...], detect_doublets: bool,
                             expected_doublet_rate: float | None, doublet_seed: int,
                             marker_free_ambient: bool = False, detect_homotypic_doublets: bool = False) -> Fraction | None:
    if barcode_correction not in {"exact", "hamming1"} or type(max_correction_phred) is not int or not 0 <= max_correction_phred <= 60:
        raise invalid("Select exact or hamming1 barcode matching and a mismatch Phred limit from 0 to 60.")
    if barcode_correction == "exact" and max_correction_phred != 20:
        raise invalid("Select hamming1 to set a barcode correction quality threshold.")
    if cell_min_umis is not None and (type(cell_min_umis) is not int or not 0 < cell_min_umis <= 2**31 - 1):
        raise invalid("Set a positive minimum UMI count for called cells.")
    if auto_cell_calling and cell_min_umis is not None:
        raise invalid("Select automatic cell calling or an explicit cell UMI cutoff.")
    if (auto_ambient or marker_free_ambient) and ambient_fraction is not None:
        raise invalid("Select automatic ambient estimation or provide a fixed fraction.")
    if (not isinstance(ambient_marker_genes, (tuple, list)) or len(ambient_marker_genes) > 256
            or any(not isinstance(gene, str) or not _IDENTIFIER.fullmatch(gene) for gene in ambient_marker_genes)
            or len(set(ambient_marker_genes)) != len(ambient_marker_genes)):
        raise invalid("Provide at most 256 distinct gene IDs as ambient-only negative controls.")
    if ambient_marker_genes and not auto_ambient:
        raise invalid("Select automatic ambient estimation to provide ambient-only marker genes.")
    if ambient_marker_genes and marker_free_ambient:
        raise invalid("Select marker-free estimation or supply ambient-only marker genes.")
    if type(doublet_seed) is not int or not 0 <= doublet_seed <= 2**32 - 1:
        raise invalid("Use a doublet seed from 0 through 4294967295.")
    if expected_doublet_rate is not None and (type(expected_doublet_rate) not in (int, float)
                                             or not 0 < expected_doublet_rate < .5):
        raise invalid("Provide an expected doublet rate greater than zero and below 0.5.")
    if expected_doublet_rate is not None and not detect_doublets:
        raise invalid("Enable mixed-profile doublet detection to set its expected rate.")
    if doublet_seed and not (detect_doublets or detect_homotypic_doublets):
        raise invalid("Enable doublet detection to set its seed.")
    if ambient_fraction is None and not (auto_ambient or marker_free_ambient):
        if background_max_umis is not None or min_background_barcodes != 3 or min_background_umis != 10:
            raise invalid("Set an ambient fraction to configure background droplets.")
        return None
    if ambient_fraction is not None and (type(ambient_fraction) not in (float, int) or not 0 < ambient_fraction <= .5):
        raise invalid("Set an ambient fraction greater than zero and at most 0.5.")
    if cell_min_umis is None and not (auto_cell_calling or auto_ambient or marker_free_ambient):
        raise invalid("Ambient correction requires a positive background UMI maximum below the cell-calling minimum.")
    if background_max_umis is not None and (type(background_max_umis) is not int
            or not 0 < background_max_umis <= 2**31 - 1
            or (cell_min_umis is not None and background_max_umis >= cell_min_umis)):
        raise invalid("Set a positive background UMI maximum below the cell-calling minimum.")
    if background_max_umis is None and not (auto_ambient or marker_free_ambient or auto_cell_calling):
        raise invalid("Ambient correction requires a positive background UMI maximum below the cell-calling minimum.")
    if any(type(value) is not int or not 0 < value <= 2**31 - 1 for value in (min_background_barcodes, min_background_umis)):
        raise invalid("Set positive minimum background barcode and UMI counts.")
    return Fraction(str(ambient_fraction)) if ambient_fraction is not None else None


class Input:
    """Stream, bound, and fingerprint the caller's exact reference-side bytes."""

    def __init__(self, path: Path, role: str, kind: str, limit: int, stack: ExitStack):
        self.path, self.role, self.kind, self.limit = path, role, kind, limit
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        self.original = stack.enter_context(os.fdopen(fd, "rb"))
        self.initial = os.fstat(self.original.fileno())
        if not stat.S_ISREG(self.initial.st_mode) or not self.initial.st_size:
            raise invalid(f"Use a nonempty regular {role} file.")
        if self.initial.st_size > limit:
            raise ApiError(413, "UMI_INPUT_LIMIT", f"The source {role} exceeds its byte limit.")
        self.digest = DigestStream(self.original)
        buffered = stack.enter_context(io.BufferedReader(self.digest))
        compressed = buffered.peek(2)[:2] == b"\x1f\x8b"
        self.stream = stack.enter_context(gzip.GzipFile(fileobj=buffered)) if compressed else buffered
        self.format = kind + (".gz" if compressed else "")
        self.expanded = 0

    def lines(self, cap: int = 4096) -> Iterator[tuple[int, bytes]]:
        for number, raw in enumerate(iter(lambda: self.stream.readline(cap + 1), b""), 1):
            self.expanded += len(raw)
            if self.expanded > self.limit:
                raise ApiError(413, "UMI_INPUT_LIMIT", f"The expanded {self.role} exceeds its byte limit.")
            if len(raw) > cap:
                raise invalid(f"The {self.role} line {number} exceeds its line limit.")
            yield number, raw.rstrip(b"\r\n")

    def provenance(self) -> dict:
        final = os.fstat(self.original.fileno())
        if (self.initial.st_size, self.initial.st_mtime_ns, self.initial.st_ctime_ns) != (
            final.st_size, final.st_mtime_ns, final.st_ctime_ns
        ) or self.digest.length != final.st_size:
            raise invalid(f"The {self.role} input changed during analysis.")
        return {"role": self.role, "filename": self.path.name, "format": self.format, "bytes": self.digest.length,
                "expanded_bytes": self.expanded, "sha256": self.digest.digest.hexdigest()}


def snapshot_reference(source: Input, path: Path) -> set[str]:
    transcripts: set[str] = set()
    identifier: str | None = None
    length = 0
    with path.open("wb") as target:
        for number, line in source.lines(1024**2):
            line = line.strip()
            if not line:
                continue
            if line.startswith(b">"):
                if identifier is not None and not length:
                    raise invalid(f"Empty transcript before FASTA line {number}.")
                fields = line[1:].split(maxsplit=1)
                identifier = fields[0].decode("ascii", errors="replace") if fields else ""
                if not _IDENTIFIER.fullmatch(identifier) or identifier in transcripts or identifier in {"*", "="}:
                    raise invalid(f"Invalid or duplicate transcript ID at FASTA line {number}.")
                if len(transcripts) >= MAX_TRANSCRIPTS:
                    raise ApiError(413, "UMI_INPUT_LIMIT", "Transcriptome exceeds 1,000,000 transcripts.")
                transcripts.add(identifier)
                length = 0
                target.write(f">{identifier}\n".encode("ascii"))
            else:
                sequence = line.upper().replace(b"U", b"T")
                if identifier is None or sequence.translate(None, ALLOWED_BASES):
                    raise invalid(f"Invalid transcript sequence at FASTA line {number}.")
                length += len(sequence)
                target.write(sequence + b"\n")
    if identifier is None or not length:
        raise invalid("Provide a FASTA with nonempty transcript records.")
    return transcripts


def transcript_mapping(source: Input, ids: set[str]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    mapping: dict[str, str] = {}
    names: dict[str, str] = {}
    first = True
    for number, raw in source.lines():
        if not raw or raw.startswith(b"#"):
            continue
        try:
            fields = raw.decode("utf-8").split("\t")
        except UnicodeError as exc:
            raise invalid("Use UTF-8 transcript-to-gene TSV.") from exc
        if first and fields in (["transcript_id", "gene_id"], ["transcript_id", "gene_id", "gene_name"]):
            first = False
            continue
        first = False
        if len(fields) not in (2, 3):
            raise invalid(f"Use transcript ID, gene ID and optional gene name at mapping line {number}.")
        transcript, gene = fields[:2]
        label = fields[2] if len(fields) == 3 else gene
        if (transcript not in ids or transcript in mapping or not _IDENTIFIER.fullmatch(gene)
                or not label or len(label) > 160 or label != label.strip() or not label.isprintable()):
            raise invalid(f"Unknown or duplicate transcript or invalid gene at mapping line {number}.")
        if names.setdefault(gene, label) != label:
            raise invalid(f"Inconsistent names for the same gene at mapping line {number}.")
        mapping[transcript] = gene
    if len(mapping) != len(ids):
        raise invalid("Every transcript in FASTA must appear once in the transcript-to-gene TSV.")
    genes = sorted(names.items())
    ordinals = {gene: i for i, (gene, _) in enumerate(genes, 1)}
    return {tx: ordinals[gene] for tx, gene in mapping.items()}, genes


def load_whitelist(source: Input, db: sqlite3.Connection, length: int) -> int:
    count = 0
    for number, raw in source.lines():
        barcode = raw.strip().upper()
        if not barcode:
            continue
        if len(barcode) != length or barcode.translate(None, _BASES):
            raise invalid(f"Invalid exact DNA barcode at whitelist line {number}.")
        if db.execute("INSERT OR IGNORE INTO whitelist VALUES (?)", (barcode,)).rowcount != 1:
            raise invalid(f"Duplicate barcode at whitelist line {number}.")
        count += 1
    if not count:
        raise invalid("Provide at least one whitelist barcode.")
    return count


def assign_gene(index: Any, buffer: Any, cdna: bytes, target_genes: dict[str, int],
                min_mapq: int, strand: str) -> tuple[str, int | None]:
    if len(cdna) > MAX_CDNA_LENGTH:
        return "cdna_too_long", None
    raw_hits = list(index.map(cdna.decode("ascii"), buf=buffer))
    candidates = [hit for hit in raw_hits
                  if hit.blen > 0 and hit.q_en - hit.q_st >= MIN_QUERY_COVERAGE * len(cdna)
                  and hit.mlen >= MIN_MATCH_FRACTION * hit.blen]
    if not candidates:
        return "unmapped_cdna", None
    if strand != "unstranded":
        sign = 1 if strand == "forward" else -1
        candidates = [hit for hit in candidates if hit.strand == sign]
        if not candidates:
            return "wrong_strand", None
    genes = {target_genes[hit.ctg] for hit in candidates}
    if len(genes) != 1 or len(raw_hits) >= MAX_INDEX_HITS:
        return "ambiguous_cdna", None
    primary = [hit for hit in candidates if hit.is_primary]
    gene = next(iter(genes))
    if len(primary) == 1 and primary[0].mapq >= min_mapq:
        return "assigned_unique", gene
    if len(primary) == 1 and len({hit.ctg for hit in candidates}) > 1:
        return "assigned_same_gene_isoforms", gene
    return "low_mapq_cdna", None


def count_reads(
    db: sqlite3.Connection, first: Source, second: Source, index: Any, buffer: Any, target_genes: dict[str, int],
    barcode_length: int, umi_length: int, phred_offset: int, min_tag_phred: int, min_mapq: int, strand: str,
    max_correction_phred: int | None,
) -> tuple[Counter[str], int, Counter[str]]:
    report: Counter[str] = Counter()
    barcode_report: Counter[str] = Counter()
    inserted = 0
    tag_size = barcode_length + umi_length
    tag_threshold = phred_offset + min_tag_phred

    @lru_cache(maxsize=4096)
    def whitelist_neighbors(barcode: bytes) -> list[bytes]:
        variants = [barcode[:i] + bytes((new,)) + barcode[i + 1:]
                    for i, base in enumerate(barcode) for new in _BASES if new != base]
        placeholders = ",".join("?" for _ in variants)
        return [candidate for (candidate,) in db.execute(
            f"SELECT barcode FROM whitelist WHERE barcode IN ({placeholders}) LIMIT 2", variants,
        )]

    mates = zip_longest(records(first, phred_offset), records(second, phred_offset))
    for number, (r1, r2) in enumerate(mates, 1):
        if (not isinstance(r1, Record) or not isinstance(r2, Record) or r1.identifier != r2.identifier
                or r1.mate not in (None, 1) or r2.mate not in (None, 2)):
            raise invalid(f"Read IDs, order or mate roles disagree at pair {number}.")
        if len(r1.bases) < tag_size:
            report["short_read1"] += 1
            continue
        tags = r1.bases[:tag_size]
        if tags.translate(None, _BASES):
            report["ambiguous_tags"] += 1
            continue
        quality = r1.quality[:tag_size]
        if min(quality if max_correction_phred is None else quality[barcode_length:]) < tag_threshold:
            report["low_quality_tags"] += 1
            continue
        barcode, umi = tags[:barcode_length], tags[barcode_length:]
        corrected = False
        if db.execute("SELECT 1 FROM whitelist WHERE barcode=?", (barcode,)).fetchone() is None:
            candidates = whitelist_neighbors(barcode) if max_correction_phred is not None else []
            if len(candidates) != 1:
                status = "ambiguous_barcode_neighborhood" if candidates else "unknown_barcode"
                report[status] += 1
                continue
            candidate = candidates[0]
            mismatch = next(i for i, (original, new) in enumerate(zip(barcode, candidate, strict=True)) if original != new)
            if max_correction_phred is None or quality[mismatch] > phred_offset + max_correction_phred:
                report["barcode_correction_high_quality"] += 1
                continue
            if min(quality[:mismatch] + quality[mismatch + 1:barcode_length]) < tag_threshold:
                report["low_quality_tags"] += 1
                continue
            barcode = candidate
            corrected = True
        elif max_correction_phred is not None and min(quality[:barcode_length]) < tag_threshold:
            report["low_quality_tags"] += 1
            continue
        if max_correction_phred is not None:
            barcode_report["corrected_barcode_pairs" if corrected else "exact_barcode_pairs"] += 1
        status, gene = assign_gene(index, buffer, r2.bases, target_genes, min_mapq, strand)
        report[status] += 1
        if gene is not None:
            if corrected:
                barcode_report["corrected_assigned_read_pairs"] += 1
            inserted += db.execute("INSERT OR IGNORE INTO molecules VALUES (?,?,?)", (gene, barcode, umi)).rowcount
    if not report:
        raise invalid("The paired FASTQ files contain no reads.")
    return report, inserted, barcode_report


def fingerprint(path: Path) -> dict:
    with path.open("rb") as stream:
        return {"filename": path.name, "bytes": path.stat().st_size,
                "sha256": file_digest(stream, "sha256").hexdigest()}


def export_matrix(db: sqlite3.Connection, genes: list[tuple[str, str]], folder: Path) -> tuple[int, int, int, int]:
    db.execute("CREATE TABLE observed(barcode BLOB PRIMARY KEY, ordinal INTEGER NOT NULL) WITHOUT ROWID")
    db.execute("""INSERT INTO observed SELECT barcode,row_number() OVER (ORDER BY barcode)
                  FROM (SELECT DISTINCT barcode FROM molecules)""")
    barcodes = db.execute("SELECT count(*) FROM observed").fetchone()[0]
    entries, max_count = db.execute("""
        SELECT count(*),coalesce(max(n),0) FROM (SELECT count(*) AS n FROM molecules GROUP BY gene,barcode)
    """).fetchone()
    counts = db.execute("""
        SELECT m.gene,o.ordinal,count(*) FROM molecules m JOIN observed o ON o.barcode=m.barcode
        GROUP BY m.gene,m.barcode ORDER BY m.gene,m.barcode
    """)
    labels = (barcode for (barcode,) in db.execute("SELECT barcode FROM observed ORDER BY barcode"))
    expanded = write_mex(folder, folder / MEX_BUNDLE, genes, barcodes, entries, labels, counts)
    return barcodes, entries, max_count, expanded


def analyze(
    read1: Path, read2: Path, transcriptome: Path, transcript_map: Path, barcode_whitelist: Path, output: Path,
    *, barcode_length: int = 16, umi_length: int = 12, phred_offset: int = 33, min_tag_phred: int = 10,
    min_mapq: int = 20, strand: str = "unstranded",
    barcode_correction: str = "exact", max_correction_phred: int = 20, cell_min_umis: int | None = None,
    ambient_fraction: float | None = None, background_max_umis: int | None = None, min_background_barcodes: int = 3,
    min_background_umis: int = 10, auto_cell_calling: bool = False, auto_ambient: bool = False,
    ambient_marker_genes: tuple[str, ...] = (), detect_doublets: bool = False,
    expected_doublet_rate: float | None = None, doublet_seed: int = 0,
    marker_free_ambient: bool = False, detect_homotypic_doublets: bool = False,
) -> dict:
    """Process paired barcode/UMI and cDNA FASTQ and publish a deterministic sparse MEX."""
    if (type(barcode_length) is not int or type(umi_length) is not int or not 4 <= barcode_length <= 32
            or not 4 <= umi_length <= 32 or type(min_mapq) is not int or not 1 <= min_mapq <= 60
            or type(min_tag_phred) is not int or not 0 <= min_tag_phred <= 60 or phred_offset not in (33, 64)
            or strand not in {"unstranded", "forward", "reverse"}):
        raise invalid("Select barcode and UMI lengths between 4 and 32, valid Phred/MAPQ thresholds and a strand rule.")
    if any(type(value) is not bool for value in (
        auto_cell_calling, auto_ambient, detect_doublets, marker_free_ambient, detect_homotypic_doublets,
    )):
        raise invalid("Set automatic cell calling, ambient estimation and doublet detection with boolean switches.")
    fraction = validate_droplet_options(
        barcode_correction, max_correction_phred, cell_min_umis, ambient_fraction, background_max_umis,
        min_background_barcodes, min_background_umis, auto_cell_calling=auto_cell_calling, auto_ambient=auto_ambient,
        ambient_marker_genes=ambient_marker_genes, detect_doublets=detect_doublets,
        expected_doublet_rate=expected_doublet_rate, doublet_seed=doublet_seed,
        marker_free_ambient=marker_free_ambient, detect_homotypic_doublets=detect_homotypic_doublets,
    )
    modeled = marker_free_ambient or detect_homotypic_doublets
    auto_cell_calling = auto_cell_calling or (cell_min_umis is None and (auto_ambient or detect_doublets or modeled))
    extended = barcode_correction == "hamming1" or cell_min_umis is not None or auto_cell_calling
    advanced = auto_cell_calling or auto_ambient or detect_doublets or modeled
    marker_ids = tuple(sorted(ambient_marker_genes))
    if output.is_symlink() or not output.is_dir() or any(output.iterdir()):
        raise invalid("Use an existing empty output directory for UMI counting.")
    try:
        import mappy
    except ImportError as exc:
        raise ApiError(503, "UMI_ENGINE_UNAVAILABLE", "The local Minimap2 transcriptome mapper is unavailable.") from exc

    droplet_report: dict = {}
    derived_outputs: dict = {}
    droplet_warnings: list[str] = []
    try:
        with TemporaryDirectory(prefix="openmollab-umi-", dir=output.parent) as work, ExitStack() as stack:
            staging = Path(work)
            reference = Input(transcriptome, "transcriptome", "fasta", MAX_TRANSCRIPTOME_BYTES, stack)
            annotations = Input(transcript_map, "transcript_map", "tsv", MAX_MAP_BYTES, stack)
            whitelist = Input(barcode_whitelist, "barcode_whitelist", "txt", MAX_WHITELIST_BYTES, stack)
            snapshot = staging / "transcriptome.fa"
            ids = snapshot_reference(reference, snapshot)
            target_genes, genes = transcript_mapping(annotations, ids)
            if marker_ids and set(marker_ids).difference(gene for gene, _ in genes):
                raise invalid("Every ambient-only marker gene ID must occur in the transcript-to-gene map.")

            index = mappy.Aligner(str(snapshot), preset="sr", best_n=MAX_INDEX_HITS - 1, n_threads=1)
            if not index or len(index.seq_names) != len(ids) or set(index.seq_names) != ids:
                raise invalid("The mapper could not index every transcript in the reference.")
            db = stack.enter_context(closing(sqlite3.connect(staging / "umis.sqlite3")))
            db.executescript("""
                PRAGMA cache_size=-16384;
                PRAGMA temp_store=FILE;
                PRAGMA journal_mode=OFF;
                CREATE TABLE whitelist(barcode BLOB PRIMARY KEY) WITHOUT ROWID;
                CREATE TABLE molecules(gene INTEGER, barcode BLOB, umi BLOB, PRIMARY KEY(gene,barcode,umi)) WITHOUT ROWID;
            """)
            wl_count = load_whitelist(whitelist, db, barcode_length)
            r1, r2 = Source(read1, stack), Source(read2, stack)
            if os.path.samestat(r1.initial, r2.initial):
                raise invalid("Read 1 and Read 2 must be separate FASTQ files.")
            statuses, distinct, barcode_report = count_reads(
                db, r1, r2, index, mappy.ThreadBuffer(), target_genes, barcode_length, umi_length, phred_offset,
                min_tag_phred, min_mapq, strand, max_correction_phred if barcode_correction == "hamming1" else None,
            )
            sources = [r1.provenance("read1"), r2.provenance("read2"), reference.provenance(),
                       annotations.provenance(), whitelist.provenance()]
            barcode_count, entries, max_count, expanded = export_matrix(db, genes, staging)
            descriptors = {name: fingerprint(staging / name) for name in (*MEX_FILES, MEX_BUNDLE)}
            if cell_min_umis is not None or auto_cell_calling:
                droplet_report, droplet_warnings = single_cell_droplets.analyze(
                    db, genes, staging, cell_min_umis=cell_min_umis, ambient_fraction=fraction,
                    background_max_umis=background_max_umis, min_background_barcodes=min_background_barcodes,
                    min_background_umis=min_background_umis,
                    auto_cell_calling=auto_cell_calling, auto_ambient=auto_ambient, ambient_marker_genes=marker_ids,
                    detect_doublets=detect_doublets, expected_doublet_rate=expected_doublet_rate, doublet_seed=doublet_seed,
                    marker_free_ambient=marker_free_ambient, detect_homotypic_doublets=detect_homotypic_doublets,
                )
                derived_outputs[DROPLET_BUNDLE] = fingerprint(staging / DROPLET_BUNDLE)
            written = []
            try:
                for name in (*descriptors, *derived_outputs):
                    dest = output / name
                    os.link(staging / name, dest)
                    written.append(dest)
            except BaseException:
                for dest in written:
                    dest.unlink()
                raise
    except (gzip.BadGzipFile, EOFError, ZlibError) as exc:
        raise invalid("One selected FASTQ or reference-side gzip stream is corrupt or truncated.") from exc

    assigned = statuses["assigned_unique"] + statuses["assigned_same_gene_isoforms"]
    qc_eligible = (0 < barcode_count <= single_cell_qc.MAX_AXIS and len(genes) <= single_cell_qc.MAX_AXIS
                   and entries <= single_cell_qc.MAX_ENTRIES and max_count <= single_cell_qc.MAX_COUNT
                   and descriptors[MEX_BUNDLE]["bytes"] <= single_cell_qc.MAX_BYTES
                   and expanded <= single_cell_qc.MAX_UNCOMPRESSED)
    warnings = []
    if not distinct:
        warnings.append("NO_PASSING_UMIS")
    elif not qc_eligible:
        warnings.append("MEX_EXCEEDS_BUILT_IN_QC_IMPORT_LIMIT")
    result: dict = {
        "analysis_version": (MODELED_DROPLET_VERSION if modeled else AUTO_DROPLET_VERSION if advanced
                             else DROPLET_VERSION if extended else VERSION),
        "status": "umi_count_complete" if distinct else "partial_analysis",
        "engine": {"name": "minimap2", "version": mappy.__version__, "preset": "sr"},
        "analysis_options": {"barcode_length": barcode_length, "umi_length": umi_length, "phred_offset": phred_offset,
                             "min_tag_phred": min_tag_phred, "min_mapq": min_mapq, "strand": strand,
                             "barcode_correction": "none", "umi_deduplication": "exact_barcode_gene_umi"},
        "sources": sources,
        "matrix": descriptors,
        "summary": {"read_pairs": sum(statuses.values()), "assigned_read_pairs": assigned, "distinct_umis": distinct,
                    "duplicate_read_pairs": assigned - distinct, "feature_count": len(genes), "barcode_count": barcode_count,
                    "nonzero_entries": entries, "whitelist_barcodes": wl_count, "read_pair_statuses": dict(sorted(statuses.items())),
                    "built_in_qc_import_eligible": qc_eligible},
        "warnings": warnings,
        "limitations": [
            "Read 1 begins with the configured cell barcode followed immediately by the UMI; Read 2 is cDNA.",
            "Exact whitelist matching and exact deduplication within barcode and gene are used.",
            "Barcodes represent observed tags with assigned molecules. Cell calling and ambient-RNA correction require separate analysis.",
            "Reads compatible with different genes are excluded. Same-gene isoform rescue uses distinct aligned transcripts.",
            "The transcript-only reference represents mature transcripts; intronic or unannotated reads require a different workflow.",
        ],
    }
    if extended:
        result.update(droplet_report, derived_outputs=derived_outputs)
        result["analysis_options"]["barcode_correction"] = barcode_correction
        if barcode_correction == "hamming1":
            result["analysis_options"]["max_correction_phred"] = max_correction_phred
            result["barcode_correction"] = {
                "method": "unique_whitelist_hamming1", "max_mismatch_phred": max_correction_phred,
                **{key: barcode_report[key] for key in ("exact_barcode_pairs", "corrected_barcode_pairs",
                                                       "corrected_assigned_read_pairs")},
                "ambiguous_neighbor_pairs": statuses["ambiguous_barcode_neighborhood"],
                "high_quality_mismatch_pairs": statuses["barcode_correction_high_quality"],
            }
            result["limitations"][1] = ("One ACGT substitution at a low-quality barcode base can be corrected when the "
                                        "whitelist match is unique. UMI deduplication uses exact tags within barcode and gene.")
        result["limitations"][2] = "The raw MEX includes all observed barcodes with assigned molecules before optional cell calling or ambient subtraction."
        if cell_min_umis is not None:
            result["analysis_options"]["cell_min_umis"] = cell_min_umis
            limitation = "An explicit UMI cutoff calls cells; low-RNA cells can fall below this cutoff."
            if not advanced:
                limitation += " The workflow does not classify multiplets."
            result["limitations"].append(limitation)
        if auto_cell_calling:
            result["analysis_options"]["auto_cell_calling"] = True
            result["limitations"].append(
                "Automatic calls require one dominant gap in barcode UMI depth. Low-RNA cells can overlap background droplets."
            )
        if fraction is not None:
            result["analysis_options"].update(ambient_fraction=float(fraction), background_max_umis=background_max_umis,
                                              min_background_barcodes=min_background_barcodes,
                                              min_background_umis=min_background_umis)
            result["limitations"].append("Ambient correction pools counts from low-UMI background candidates and uses the supplied fraction. Check assumptions about background composition and the fraction for each library.")
        if marker_free_ambient:
            result["analysis_options"].update(
                marker_free_ambient=True, background_max_umis=background_max_umis,
                min_background_barcodes=min_background_barcodes, min_background_umis=min_background_umis,
            )
            result["limitations"].append(
                "Marker-free ambient estimation needs distinct expression groups, a representative low-depth background "
                "and consistent held-out estimates. Similar cell states may provide no usable signal."
            )
        elif auto_ambient:
            result["analysis_options"].update(
                auto_ambient=True, ambient_marker_genes=list(marker_ids), background_max_umis=background_max_umis,
                min_background_barcodes=min_background_barcodes, min_background_umis=min_background_umis,
            )
            result["limitations"].append(
                "Auto ambient estimation assumes declared markers have no endogenous expression in called cells and "
                "the low-depth group represents the ambient pool. The approximate sampling interval excludes model error."
            )
        if detect_doublets:
            result["analysis_options"].update(
                detect_doublets=True, expected_doublet_rate=expected_doublet_rate, doublet_seed=doublet_seed,
            )
            result["limitations"].append(
                "Doublet scores use the uncorrected called counts and may miss cells with similar expression programs."
            )
        if detect_homotypic_doublets:
            result["analysis_options"].update(detect_homotypic_doublets=True, doublet_seed=doublet_seed)
            result["limitations"].append(
                "Homotypic candidates depend on state-local RNA depth and feature complexity. High-RNA singlets can "
                "overlap candidates and indistinguishable mixtures may be missed."
            )
        result["warnings"].extend(droplet_warnings)
        if any(droplet_report.get(stage, {}).get("status", "complete") not in {"complete", "scores_only"}
               for stage in ("cell_calling", "ambient_correction", "doublet_detection", "homotypic_doublet_detection")):
            result["status"] = "partial_analysis"
    return result
