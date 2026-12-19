"""Offline release contracts for the bilingual paper reader and its pinned collection."""

import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DIRECTORY = ROOT / "examples/01 Claude Conjectures"
PACK = DIRECTORY / "01 Claude Conjectures.omlpapers"
CSV = DIRECTORY / "02 Index.csv"
SWIFT = ROOT / "apps/macos"
pytestmark = pytest.mark.contract


def test_catalog_matches_source_snapshot_order_and_versions():
    data = json.loads(PACK.read_bytes())
    assert data["schema"] == "openmollab.paper-catalog/v1"
    assert data["revision"] == 1797526935
    assert data["indexSHA256"] == "70cc15ae2d36791b09e17a02d3c5513d4643038a4e321ed6c2f38825b16d24ef"
    chapters, rows = data["chapters"], data["entries"]
    assert [c["id"] for c in chapters] == list(range(1, 9))
    assert len(rows) == len({r["id"] for r in rows}) == 270
    assert [sum(r["chapter"] == c["id"] for r in rows) for c in chapters] == [44, 60, 43, 3, 33, 33, 33, 21]
    # Derived from the eight public chapter pages and the corresponding
    # index.json revision, independently of our text, CSV and Swift hash.
    order = "\n".join(f"{r['chapter']}.{r['position']}:{r['id']}:v{r['version']}:{r['status']}" for r in rows)
    assert hashlib.sha256(order.encode()).hexdigest() == "108c6494ad5bcd02037cf5da3e8617892423cec60dec054294eb049b2a3683b0"
    assert Counter(r["status"] for r in rows) == {"finding": 4, "conjecture": 266}
    assert {r["id"] for r in rows if r["status"] == "finding"} == {31, 32, 33, 34}
    assert [r["id"] for r in rows if {"genomes", "rna", "dna"}.isdisjoint(r["evidence"])] == [233]


def test_catalog_bilingual_text_and_figure_anchors():
    data = json.loads(PACK.read_bytes())
    rows = data["entries"]
    assert data["paperSHA256"] == "ebfa569e18e406e709184356c5f143b25c93129565b8b4c78cdb4bfde1c3a44c"
    assert {r["id"]: (r["figure"], r["page"]) for r in rows if "figure" in r} == {
        32: ("3a–b", 11), 31: ("3c–e", 11), 33: ("3f–g", 11), 34: ("3h–k", 11),
        4: ("5a", 18), 24: ("5b", 18), 1: ("5c", 18), 22: ("5d", 18), 37: ("5e", 18), 39: ("5f", 18),
    }
    for row in rows:
        assert row["source"] == f"https://conjectures.claude.com/genome-gazing/{row['id']}/v{row['version']}"
        assert row["zh"].endswith("？") and row["en"].endswith("?")
        assert row["synopsisZh"].endswith("。") and row["synopsisEn"].endswith(".")
        assert not re.search(r"[\u3400-\u9fff]", row["en"] + row["synopsisEn"])
        assert re.search(r"[\u3400-\u9fff]", row["zh"]) and re.search(r"[\u3400-\u9fff]", row["synopsisZh"])
        assert bool(row.get("figure")) == bool(row.get("page"))
        assert set(row["evidence"]) <= {"genomes", "rna", "dna", "protein", "structures", "spectra", "imaging"}


def test_catalog_exports_match_reader():
    pack = json.loads(PACK.read_bytes())
    readme = (DIRECTORY / "README.md").read_text("utf-8")
    with CSV.open(encoding="utf-8-sig", newline="") as stream:
        table = list(csv.DictReader(stream))
    for row, export in zip(pack["entries"], table, strict=True):
        assert int(export["Anthropic ID"]) == row["id"]
        assert export["Source"] == row["source"] and f"]({row['source']})" in readme
        assert export["Reading question"] == row["en"] and export["阅读问题"] == row["zh"]
        assert export["Synopsis"] == row["synopsisEn"] and export["概述"] == row["synopsisZh"]
        assert not any(value.lstrip().startswith(("=", "+", "-", "@")) for value in export.values())


def test_catalog_distribution_and_pinning():
    swift = (SWIFT / "PaperCatalog.swift").read_text("utf-8")
    build = (SWIFT / "build.sh").read_text("utf-8")
    archive = (ROOT / "tools/build-source-archive.py").read_text("utf-8")
    checksums = (DIRECTORY / "SHA256SUMS.txt").read_text("utf-8")
    assert PACK.stat().st_size < 2 * 1024 * 1024
    assert f'static let digest = "{hashlib.sha256(PACK.read_bytes()).hexdigest()}"' in swift
    for file in (PACK, CSV):
        assert f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" in checksums
    assert str(PACK.relative_to(ROOT)) in build
    assert "org.openmollab.papers" in build and "com.adobe.pdf" not in build
    for file in (PACK, CSV, DIRECTORY / "README.md", DIRECTORY / "SHA256SUMS.txt"):
        assert str(file.relative_to(ROOT)) in archive
    for file in SWIFT.glob("Paper*.swift"):
        assert f'"$script/{file.name}"' in build
        assert f'"{file.stem}"' in archive
