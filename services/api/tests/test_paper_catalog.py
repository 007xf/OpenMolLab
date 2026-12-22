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

    example_readme = "examples/01%20Claude%20Conjectures/README.md"
    release_asset = "releases/download/v0.7.0/Claude-Conjectures.omlpapers"
    roman = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII")
    counts = Counter(row["chapter"] for row in pack["entries"])
    for name, lang in (("README.md", "en"), ("README.zh-CN.md", "zh")):
        root_readme = (ROOT / name).read_text("utf-8")
        intro, separator, rest = root_readme.partition('<a name="genome-gazing-catalog"></a>')
        assert separator and "<h1>OpenMolLab</h1>" in intro and "shields.io" not in intro
        landing, separator, tail = rest.partition('<div align="center">')
        assert separator and 'href="#genome-gazing-catalog"' in tail
        assert f"Claude Conjectures · {len(pack['entries'])}" in landing
        assert f"]({example_readme})" in landing
        assert release_asset in landing
        screenshot = f"docs/images/{lang}/05-claude-conjectures.png"
        assert f"]({screenshot})" in landing and (ROOT / screenshot).is_file()
        assert landing.count("<details>") == landing.count("</details>") == len(pack["chapters"]) + 1
        chapters = landing.split("<details>")[2:]
        for chapter, section in zip(pack["chapters"], chapters, strict=True):
            number = chapter["id"]
            assert f"<summary>{roman[number - 1]} · {chapter[lang]} ({counts[number]})</summary>" in section
            questions = [line for line in section.splitlines() if line.startswith("- [")]
            entries = [r for r in table if int(r["Chapter"]) == number]
            for line, entry in zip(questions, entries, strict=True):
                assert line.startswith(f"- [{entry['Number']} · #{entry['Anthropic ID']}]({entry['Source']}) ")
                assert line.endswith(entry["Reading question" if lang == "en" else "阅读问题"])


def test_generic_paper_pack_is_an_external_example():
    sample = "examples/03 Paper Packs/01 Typography.omlpapers"
    pack = json.loads((ROOT / sample).read_bytes())
    assert pack["schema"] == "openmollab.paper-pack/v1"
    assert set(pack) == {"schema", "title", "entries"} and len(pack["entries"]) == 3
    assert all(entry.keys() <= {"title", "summary", "citation", "doi"} for entry in pack["entries"])
    assert all("title" in entry and "summary" in entry for entry in pack["entries"])
    workflow = (ROOT / ".github/workflows/backend.yml").read_text("utf-8")
    assert "OPENMOLLAB_PAPER_PACK_FIXTURE" in workflow and sample in workflow
    archive = (ROOT / "tools/build-source-archive.py").read_text("utf-8")
    assert sample in archive and "docs/PAPER-PACKS.md" in archive
    for lang, name in (("zh", "README.zh-CN.md"), ("en", "README.md")):
        readme = (ROOT / name).read_text("utf-8")
        image = f"docs/images/{lang}/08-paper-library.png"
        assert image in archive and image in readme and (ROOT / image).is_file()
        assert "docs/PAPER-PACKS.md" in readme and sample.replace(" ", "%20") in readme


def test_catalog_distribution_and_pinning():
    swift = (SWIFT / "PaperCatalog.swift").read_text("utf-8")
    build = (SWIFT / "build.sh").read_text("utf-8")
    archive = (ROOT / "tools/build-source-archive.py").read_text("utf-8")
    for lang in ("en", "zh"):
        assert f"docs/images/{lang}/05-claude-conjectures.png" in archive
    checksums = (DIRECTORY / "SHA256SUMS.txt").read_text("utf-8")
    assert PACK.stat().st_size < 2 * 1024 * 1024
    assert f'static let digest = "{hashlib.sha256(PACK.read_bytes()).hexdigest()}"' in swift
    for file in (PACK, CSV):
        assert f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" in checksums
    assert ".omlpapers" not in build and "Claude-Conjectures" not in build
    workflow = (ROOT / ".github/workflows/backend.yml").read_text("utf-8")
    assert str(PACK.relative_to(ROOT)) in workflow
    assert 'path.suffix.lower() == ".omlpapers"' in workflow
    assert 'path.suffix.lower() == ".pdf"' in workflow
    assert re.search(r'static let paperSHA = "([a-f0-9]{64})"', swift)[1] in workflow
    assert "OPENMOLLAB_CATALOG_FIXTURE" in workflow and "Resources/Claude-Conjectures.omlpapers" not in workflow
    assert "org.openmollab.papers" in build and "com.adobe.pdf" not in build
    for file in (PACK, CSV, DIRECTORY / "README.md", DIRECTORY / "SHA256SUMS.txt"):
        assert str(file.relative_to(ROOT)) in archive
    for file in SWIFT.glob("Paper*.swift"):
        assert f'"$script/{file.name}"' in build
        assert f'"{file.stem}"' in archive
