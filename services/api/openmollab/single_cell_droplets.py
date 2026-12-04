"""Sparse droplet cell calls and ambient RNA subtraction."""
from __future__ import annotations

import csv
import gzip
import shutil
import sqlite3
from collections.abc import Iterable, Iterator
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from . import single_cell_auto
from .storage import spreadsheet_cell

MEX_FILES = ("matrix.mtx.gz", "features.tsv.gz", "barcodes.tsv.gz")
MEX_BUNDLE = "matrix.zip"
DROPLET_BUNDLE = "droplet-analysis.zip"
CELL_CALLS = "cell-calls.csv"
CALLED_MEX = "called-matrix.zip"
AMBIENT_PROFILE = "ambient-profile.csv"
CORRECTED_MEX = "corrected-matrix.zip"


def zip_members(folder: Path, target: Path, names: Iterable[str]) -> None:
    with ZipFile(target, "w", compression=ZIP_STORED) as bundle:
        for name in names:
            path = folder / name
            info = ZipInfo(name)
            info.file_size = path.stat().st_size
            with path.open("rb") as source, bundle.open(info, "w") as wrapped:
                shutil.copyfileobj(source, wrapped, length=1024 * 1024)


def write_mex(folder: Path, target: Path, genes: list[tuple[str, str]], num_barcodes: int, entries: int,
              barcodes: Iterator[bytes], counts: Iterator[tuple[int, int, int]]) -> int:
    def compressed(name: str, lines: Iterator[bytes]) -> int:
        expanded = 0
        with (folder / name).open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as file:
            for line in lines:
                expanded += file.write(line)
        return expanded

    def matrix_lines() -> Iterator[bytes]:
        yield b"%%MatrixMarket matrix coordinate integer general\n"
        yield f"{len(genes)} {num_barcodes} {entries}\n".encode("ascii")
        for gene, barcode, count in counts:
            yield f"{gene} {barcode} {count}\n".encode("ascii")

    expanded = compressed(MEX_FILES[2], (barcode + b"\n" for barcode in barcodes))
    expanded += compressed(MEX_FILES[1], (f"{gene}\t{name}\tGene Expression\n".encode() for gene, name in genes))
    expanded += compressed(MEX_FILES[0], matrix_lines())
    zip_members(folder, target, MEX_FILES)
    return expanded


def export_called_mex(db: sqlite3.Connection, folder: Path, target: Path, genes: list[tuple[str, str]],
                      called_count: int, corrected: bool = False) -> None:
    # Both tables use the same columns. The corrected table stores only positive counts.
    table = "corrected_counts" if corrected else "droplet_counts"
    counts = db.execute(f"""SELECT d.gene, c.ordinal, d.n FROM {table} d JOIN called c USING (barcode)
                            ORDER BY d.gene, c.ordinal""")
    entries = db.execute(f"SELECT count(*) FROM {table} JOIN called USING (barcode)").fetchone()[0]
    labels = (barcode for (barcode,) in db.execute("SELECT barcode FROM called ORDER BY ordinal"))
    write_mex(folder, target, genes, called_count, entries, labels, counts)


def ambient_allocation(rows: list[tuple[int, int, int]], target: int, background_umis: int) -> list[tuple[int, int]]:
    """Round only supported expected counts, capped at each observed gene count."""
    removals = {}
    rank = []
    expected_numerator = 0
    for gene, count, ambient in rows:
        expected = min(count * background_umis, target * ambient)
        expected_numerator += expected
        whole, remainder = divmod(expected, background_umis)
        removals[gene] = whole
        if remainder:
            rank.append((-remainder, gene))
    remainder_umis = expected_numerator // background_umis - sum(removals.values())
    for _, gene in sorted(rank)[:remainder_umis]:
        removals[gene] += 1
    return [(gene, count - removals[gene]) for gene, count, _ in rows]


def subtract_ambient(db: sqlite3.Connection, fraction: Fraction, background_umis: int) -> tuple[int, int]:
    db.execute("""CREATE TABLE corrected_counts(barcode BLOB, gene INTEGER, n INTEGER,
                                                PRIMARY KEY(barcode,gene)) WITHOUT ROWID""")
    numerator, denominator = fraction.numerator, fraction.denominator
    requested = removed = 0
    counts = db.execute("""SELECT d.barcode,d.gene,c.depth,d.n,coalesce(p.n,0) FROM droplet_counts d
                           JOIN called c USING (barcode) LEFT JOIN ambient_counts p ON d.gene=p.gene
                           ORDER BY d.barcode,d.gene""")
    for (barcode, depth), group in groupby(counts, key=lambda item: (item[0], item[2])):
        rows = [(gene, observed, ambient) for _, gene, _, observed, ambient in group]
        target = depth * numerator // denominator
        corrected = ambient_allocation(rows, target, background_umis)
        removed_from_barcode = depth - sum(count for _, count in corrected)
        db.executemany("INSERT INTO corrected_counts VALUES (?,?,?)",
                       ((barcode, gene, count) for gene, count in corrected if count))
        db.execute("UPDATE droplet_depths SET removed_umis=? WHERE barcode=?", (removed_from_barcode, barcode))
        requested += target
        removed += removed_from_barcode
    return requested, removed


def ambient_analysis(db: sqlite3.Connection, folder: Path, mex_folder: Path, genes: list[tuple[str, str]],
                     called_count: int, called_umis: int, fraction: Fraction | None, max_umis: int | None,
                     min_barcodes: int, min_umis: int, *, cell_min_umis: int | None,
                     marker_ids: tuple[str, ...] | None, marker_free: bool = False) -> tuple[dict, list[str], list[str]]:
    background_barcodes, background_umis = db.execute(
        "SELECT count(*),coalesce(sum(depth),0) FROM droplet_depths WHERE depth<=?", (max_umis,),
    ).fetchone()
    method = ("negative_control_marker_mass_ratio" if marker_ids is not None else "fixed_fraction_pooled_low_umi_droplets")
    if marker_free:
        method = "crossfit_expression_group_ambient_enrichment"
    report: dict = {"method": method,
              "fraction": float(fraction) if fraction is not None else None,
              "background_max_umis": max_umis, "min_background_barcodes": min_barcodes,
              "min_background_umis": min_umis, "background_barcodes": background_barcodes,
              "background_umis": background_umis}
    if not called_count:
        return {**report, "status": "no_called_cells"}, [], []
    if max_umis is not None and cell_min_umis is not None and max_umis >= cell_min_umis:
        return {**report, "status": "background_overlaps_called_cells"}, [], ["AMBIENT_BACKGROUND_OVERLAPS_CALLED_CELLS"]
    if background_barcodes < min_barcodes or background_umis < min_umis:
        return {**report, "status": "insufficient_background"}, [], ["INSUFFICIENT_AMBIENT_BACKGROUND"]
    db.execute("CREATE TABLE ambient_counts(gene INTEGER PRIMARY KEY,n INTEGER NOT NULL)")
    db.execute("""INSERT INTO ambient_counts SELECT c.gene,sum(c.n) FROM droplet_counts c
                  JOIN droplet_depths d USING (barcode) WHERE d.depth<=? GROUP BY c.gene""", (max_umis,))
    if marker_free or marker_ids is not None:
        if marker_free:
            from .single_cell_ambient_model import estimate_ambient_without_markers

            fraction, estimate = estimate_ambient_without_markers(db, genes, background_umis)
        else:
            assert marker_ids is not None
            fraction, estimate = single_cell_auto.estimate_ambient(db, genes, marker_ids, called_umis, background_umis)
        report["fraction_estimation"] = estimate
        if fraction is None:
            return {**report, "status": estimate["status"]}, [], ["AMBIENT_FRACTION_UNRESOLVED"]
        report["fraction"] = float(fraction)
    assert fraction is not None
    target, removed = subtract_ambient(db, fraction, background_umis)
    export_called_mex(db, mex_folder, folder / CORRECTED_MEX, genes, called_count, corrected=True)
    with (folder / AMBIENT_PROFILE).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("gene_id", "ambient_umis", "ambient_proportion"))
        for gene, count in db.execute("SELECT gene,n FROM ambient_counts ORDER BY gene"):
            writer.writerow((spreadsheet_cell(genes[gene - 1][0]), count, format(count / background_umis, ".12g")))
    warnings = []
    if removed < target:
        warnings.append("AMBIENT_SUBTRACTION_LIMITED_BY_OBSERVED_COUNTS")
    elif fraction and not removed:
        warnings.append("AMBIENT_FRACTION_ROUNDS_TO_ZERO")
    return {**report, "status": "complete", "target_removed_umis": target, "removed_umis": removed,
            "remaining_umis": called_umis - removed}, [AMBIENT_PROFILE, CORRECTED_MEX], warnings


def analyze(db: sqlite3.Connection, genes: list[tuple[str, str]], staging: Path, *, cell_min_umis: int | None,
            ambient_fraction: Fraction | None, background_max_umis: int | None, min_background_barcodes: int,
            min_background_umis: int, auto_cell_calling: bool = False, auto_ambient: bool = False,
            ambient_marker_genes: tuple[str, ...] = (), detect_doublets: bool = False,
            expected_doublet_rate: float | None = None, doublet_seed: int = 0,
            marker_free_ambient: bool = False, detect_homotypic_doublets: bool = False) -> tuple[dict, list[str]]:
    folder = staging / "droplets"
    folder.mkdir()
    mex_folder = folder / "mex"
    mex_folder.mkdir()
    db.executescript("""
        CREATE TABLE droplet_counts(barcode BLOB, gene INTEGER, n INTEGER, PRIMARY KEY(barcode,gene)) WITHOUT ROWID;
        INSERT INTO droplet_counts SELECT barcode,gene,count(*) FROM molecules GROUP BY gene,barcode;
        CREATE TABLE droplet_depths(barcode BLOB PRIMARY KEY,depth INTEGER NOT NULL,removed_umis INTEGER) WITHOUT ROWID;
        INSERT INTO droplet_depths(barcode,depth) SELECT barcode,sum(n) FROM droplet_counts GROUP BY barcode;
        CREATE TABLE called(barcode BLOB PRIMARY KEY,depth INTEGER NOT NULL,ordinal INTEGER NOT NULL) WITHOUT ROWID;
    """)
    observed_count, observed_umis = db.execute("SELECT count(*),coalesce(sum(depth),0) FROM droplet_depths").fetchone()
    decision: dict = {}
    if auto_cell_calling:
        cell_min_umis, decision = single_cell_auto.depth_separation(db, observed_count)
    db.execute("""INSERT INTO called SELECT barcode,depth,row_number() OVER (ORDER BY barcode)
                  FROM droplet_depths WHERE depth>=?""", (cell_min_umis,))
    called_count, called_umis = db.execute("SELECT count(*),coalesce(sum(depth),0) FROM called").fetchone()
    report = {"cell_calling": {"method": "minimum_umi_count", "cell_min_umis": cell_min_umis,
                               "status": "complete" if called_count else "no_called_cells",
                               "called_barcodes": called_count, "called_umis": called_umis,
                               "excluded_barcodes": observed_count - called_count,
                               "excluded_umis": observed_umis - called_umis, **decision}}
    warnings = [] if called_count else ["AUTO_CELL_CALLING_UNRESOLVED" if auto_cell_calling else "NO_CALLED_CELLS"]
    members = [CELL_CALLS, CALLED_MEX]
    export_called_mex(db, mex_folder, folder / CALLED_MEX, genes, called_count)
    if ambient_fraction is not None or auto_ambient or marker_free_ambient:
        background_method = "explicit_cutoff"
        if background_max_umis is None and cell_min_umis is not None:
            if auto_cell_calling:
                background_max_umis = decision["lower_group_max_umis"]
                background_method = "auto_lower_depth_group"
            elif cell_min_umis > 1:
                background_max_umis = cell_min_umis // 2
                background_method = "half_explicit_cell_cutoff"
        if background_max_umis is None:
            background_method = "unresolved"
        ambient, files, ambient_warnings = ambient_analysis(
            db, folder, mex_folder, genes, called_count, called_umis, ambient_fraction, background_max_umis,
            min_background_barcodes, min_background_umis, cell_min_umis=cell_min_umis,
            marker_ids=ambient_marker_genes if auto_ambient and not marker_free_ambient else None,
            marker_free=marker_free_ambient,
        )
        if auto_cell_calling or auto_ambient or marker_free_ambient:
            ambient["background_selection"] = background_method
        report["ambient_correction"] = ambient
        members.extend(files)
        warnings.extend(ambient_warnings)
    if detect_doublets:
        from . import single_cell_doublets

        doublet, doublet_warnings = single_cell_doublets.analyze(
            db, folder, expected_rate=expected_doublet_rate, seed=doublet_seed,
        )
        report["doublet_detection"] = doublet
        members.append(single_cell_doublets.DOUBLET_SCORES)
        warnings.extend(doublet_warnings)
    if detect_homotypic_doublets:
        from . import single_cell_homotypic

        homotypic, homotypic_warnings = single_cell_homotypic.analyze(db, folder, seed=doublet_seed)
        report["homotypic_doublet_detection"] = homotypic
        members.append("homotypic-doublet-scores.csv")
        warnings.extend(homotypic_warnings)
    with (folder / CELL_CALLS).open("w", encoding="ascii", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("barcode", "observed_umis", "classification", "ambient_removed_umis"))
        for barcode, depth, removed in db.execute("SELECT barcode,depth,removed_umis FROM droplet_depths ORDER BY barcode"):
            if cell_min_umis is None:
                classification = "cell_call_unresolved"
            elif depth >= cell_min_umis:
                classification = "called_cell"
            elif background_max_umis is not None and depth <= background_max_umis:
                classification = "background_candidate"
            else:
                classification = "below_cell_threshold"
            writer.writerow((barcode.decode("ascii"), depth, classification, removed))
    zip_members(folder, staging / DROPLET_BUNDLE, members)
    return report, warnings
