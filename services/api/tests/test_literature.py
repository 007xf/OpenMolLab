"""Local synthetic reference contracts and isolated HTTP adapter checks."""
import io
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from openmollab import __version__, literature

pytestmark = pytest.mark.contract


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8-sig")
    return path


def _crossref(items):
    return {"message": {"items": items}}


def _europe(items):
    return {"resultList": {"result": items}}


def test_reference_metadata_merge_and_reimport(tmp_path):
    raw = [
        {"DOI": "10.1234/Fixture", "title": ["目录校验"], "issued": {"date-parts": [[2025, 2]]},
         "author": [{"given": "Ada", "family": "Example"}], "abstract": "OMIT_ABSTRACT"},
        {"doi": "https://doi.org/10.1234/FIXTURE", "title": "目录校验", "journalTitle": "Journal Fixture",
         "pubYear": "2025", "fullText": "OMIT_FULL_TEXT", "source": "MED", "url": "https://example.invalid/private"},
        {"doi": "10.1234/Other", "title": "目录校验", "pubYear": "2025"},
        {"pmid": "12345", "title": "Fixture for PMID", "pubYear": "2021"},
        {"id": "https://arxiv.org/abs/2401.01234v2", "title": "Fixture for arXiv", "published": "2024-01-01"},
        {"title": "Missing identifiers", "year": "2020", "url": "https://example.invalid/not-authoritative"},
    ]
    output = literature.load_references(_write(tmp_path / "input.json", {"data": {"results": raw}}))
    assert len(output) == 5
    shared = next(row for row in output if row["doi"] == "10.1234/fixture")
    assert shared["venue"] == "Journal Fixture" and shared["authors"] == ["Ada Example"]
    assert shared["sources"] == ["Crossref", "Europe PMC"]
    assert shared["url"] == "https://doi.org/10.1234/fixture"
    assert {row["doi"] for row in output if row["title"] == "目录校验"} == {"10.1234/fixture", "10.1234/other"}
    assert any(row["url"] == "https://pubmed.ncbi.nlm.nih.gov/12345/" for row in output)
    assert any(row["url"] == "https://arxiv.org/abs/2401.01234v2" for row in output)
    assert next(row for row in output if row["title"] == "Missing identifiers")["url"] == ""
    assert set(shared) == {"id", "title", "authors", "year", "venue", "doi", "url", "sources", "citation"}
    assert all(text not in json.dumps(output) for text in ("OMIT_ABSTRACT", "OMIT_FULL_TEXT", "example.invalid"))
    page = literature.find_references(output, limit=30)
    assert literature.load_references(_write(tmp_path / "saved.json", page)) == output
    assert literature.load_references(_write(tmp_path / "reversed.json", list(reversed(raw)))) == output


def test_reference_identity_does_not_merge_ambiguous_bridges():
    rows = [
        {"doi": "10.1234/a", "pmid": "100", "title": "Same title", "year": "2024"},
        {"pmid": "100", "arxiv_id": "2401.01000", "title": "A bridge", "year": "2024"},
        {"doi": "10.1234/b", "arxiv_id": "2401.01000", "title": "Same title", "year": "2024"},
        {"title": "Same title", "year": "2024"},
        {"title": "Weak match", "year": "2021"},
        {"title": "WEAK MATCH", "year": "2021", "venue": "Fixture Journal"},
    ]
    result = literature.find_references(rows)
    assert result["total"] == 5
    assert {row["id"] for row in result["records"]} >= {"doi:10.1234/a", "doi:10.1234/b", "pmid:100"}
    assert len([row for row in result["records"] if row["title"].lower() == "weak match"]) == 1


def test_local_search_has_no_io_and_pages_stably(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Local search must not open a file or network connection")

    monkeypatch.setattr(literature, "build_opener", forbidden)
    monkeypatch.setattr(literature, "load_references", forbidden)
    rows = [{"title": f"中文 目录 {i}", "doi": f"10.1234/{i}", "year": "2025"} for i in range(5)]
    first = literature.find_references(rows, "中文", limit=2)
    final = literature.find_references(rows, "中文", limit=2, offset=4)
    assert first["schema"] == "openmollab.references/v1"
    assert first["total"] == 5 and first["has_more"] is True and len(first["records"]) == 2
    assert final["offset"] == 4 and final["has_more"] is False and len(final["records"]) == 1
    assert literature.find_references(rows, "https://doi.org/10.1234/1")["total"] == 1
    assert literature.find_references(rows, "不存在")["records"] == []
    with pytest.raises(ValueError, match="Offset"):
        literature.find_references(rows, offset=-1)
    with pytest.raises(ValueError, match="Limit"):
        literature.find_references(rows, limit=True)


def test_local_json_limits_and_symlinks(tmp_path, monkeypatch):
    original = _write(tmp_path / "input.json", [{"title": "Local source"}])
    link = tmp_path / "link.json"
    link.symlink_to(original)
    with pytest.raises(ValueError, match="regular"):
        literature.load_references(link)
    with pytest.raises(ValueError, match="regular"):
        folder = tmp_path / "dir.json"
        folder.mkdir()
        literature.load_references(folder)
    monkeypatch.setattr(literature, "FILE_LIMIT", 16)
    with pytest.raises(ValueError, match="16 MiB"):
        literature.load_references(original)
    monkeypatch.setattr(literature, "FILE_LIMIT", 16 * 1024 * 1024)
    nested = _write(tmp_path / "nested.json", [{"title": "Synthetic", "ignored": "["}])
    nested.write_text("[{\"title\": \"Synthetic\", \"ignored\": " + "[" * 40 + "0" + "]" * 40 + "}]")
    with pytest.raises(ValueError, match="nesting"):
        literature.load_references(nested)


@pytest.mark.parametrize("failing", ["crossref", "europepmc", "both", "none"])
def test_search_online_partial_failure_and_fixed_encoded_requests(monkeypatch, failing):
    requests = []
    query = "文献 & query=https://example.invalid/"
    supported = {
        "api.crossref.org": ("crossref", "query.bibliographic", "rows"),
        "www.ebi.ac.uk": ("europepmc", "query", "pageSize"),
    }

    def fake_request(url):
        parsed = urlsplit(url)
        name, query_field, size_field = supported[parsed.hostname]
        assert parsed.scheme == "https"
        arguments = parse_qs(parsed.query)
        assert arguments[query_field] == [query] and arguments[size_field] == ["4"]
        requests.append(name)
        if failing in {name, "both"}:
            raise TimeoutError("private query and path must never be included in warnings")
        if name == "crossref":
            return _crossref([{"DOI": "10.1234/combined", "title": ["Provider fixture"]}])
        return _europe([{"doi": "10.1234/combined", "title": "Provider fixture", "pubYear": "2025"}])

    monkeypatch.setattr(literature, "_request_json", fake_request)
    if failing == "both":
        with pytest.raises(ValueError, match="All selected"):
            literature.search_online(query, "both", 4)
    else:
        page = literature.search_online(query, "both", 4)
        assert page["total"] == 1
        assert len(page["warnings"]) == (0 if failing == "none" else 1)
        if failing == "none":
            assert page["records"][0]["sources"] == ["Crossref", "Europe PMC"]
        else:
            assert page["warnings"] == [f"{failing}: bibliographic results unavailable"]
    assert sorted(requests) == ["crossref", "europepmc"]


def test_empty_online_query_and_unknown_provider_never_start(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid search must not start a request")

    monkeypatch.setattr(literature, "build_opener", forbidden)
    with pytest.raises(ValueError, match="non-empty"):
        literature.search_online("  ")
    with pytest.raises(ValueError, match="Provider"):
        literature.search_online("fixture", provider="custom")


def test_bounded_response_and_redirects_are_not_followed(monkeypatch):
    raw = json.dumps(_crossref([])).encode()
    monkeypatch.setattr(literature, "RESPONSE_LIMIT", len(raw))
    responses = iter((raw, raw + b" "))

    class FakeOpener:
        def open(self, request, timeout):
            assert timeout == 8 and request.full_url.startswith("https://api.crossref.org/works?")
            assert f"OpenMolLab/{__version__}" in request.get_header("User-agent")
            return io.BytesIO(next(responses))

    def opener(*handlers):
        proxy, redirect = handlers
        assert proxy.proxies == {}
        with pytest.raises(HTTPError, match="redirects"):
            redirect.redirect_request(
                type("RequestStub", (), {"full_url": "https://api.crossref.org/works"})(),
                None, 302, "Moved", {}, "https://example.invalid/",
            )
        return FakeOpener()

    monkeypatch.setattr(literature, "build_opener", opener)
    assert literature.search_online("fixture", provider="crossref")["records"] == []
    with pytest.raises(ValueError, match="All selected"):
        literature.search_online("fixture", provider="crossref")


def test_bundled_bibliography_and_tooluniverse_reference_shape(tmp_path):
    from pathlib import Path

    demo = Path(__file__).resolve().parents[3] / "examples" / "02 ToolUniverse" / "02 References.json"
    rows = literature.load_references(demo)
    assert len(rows) == 1
    assert rows[0]["doi"] == "10.1038/s41592-026-03412-3"
    assert rows[0]["sources"] == ["Crossref", "Europe PMC"]
    data = {"status": "success", "data": [
        {"title": "Sky atlas", "source": "Europe PMC", "journal": "Journal", "year": 2025, "pmid": "123"},
        {"title": "Sky registry", "arxiv_id": "2401.01234", "journal_ref": "Archive"},
    ]}
    parsed = literature.load_references(_write(tmp_path / "records.json", data))
    assert literature.find_references(parsed, "Europe PMC")["records"][0]["id"] == "pmid:123"
    assert literature.find_references(parsed, "arXiv")["records"][0]["venue"] == "Archive"


@pytest.mark.parametrize("payload", [
    {"status": "error", "data": []}, [{"unrelated": 1}], {"tools": [{"name": "list_tools"}]},
])
def test_reference_reader_rejects_failure_responses_and_non_records(tmp_path, payload):
    with pytest.raises(ValueError):
        literature.load_references(_write(tmp_path / "invalid.json", payload))


def test_secondary_identifiers_survive_split_files_and_normalized_export(tmp_path):
    from argparse import Namespace

    from openmollab import literature_cli

    seed_doi = "10.1234/fixture-alias"
    other_doi = "10.1234/fixture-other"
    pmid, arxiv = "98765432", "2401.01234"
    seed = {"title": "Quartz queue harness", "doi": seed_doi, "pmid": pmid, "arxiv_id": arxiv}
    only_pmid = {"title": "Scheduler validation notes", "pmid": pmid}
    only_arxiv = {"title": "A third title", "arxiv_id": arxiv}

    def search(*files):
        args = Namespace(
            query="", query_stdin=False, input=list(files), online=False,
            provider=None, limit=20, offset=0, format="json",
        )
        return json.loads(literature_cli.run_literature(args, io.StringIO()))

    together = _write(tmp_path / "all.json", [seed, only_pmid, only_arxiv])
    a = _write(tmp_path / "seed.json", [seed])
    b = _write(tmp_path / "pmid.json", [only_pmid])
    c = _write(tmp_path / "arxiv.json", [only_arxiv])
    page = search(a, b, c)
    assert page == search(together)
    assert page["total"] == 1
    record, = page["records"]
    assert record["id"] == f"doi:{seed_doi}"
    assert record["url"] == f"https://doi.org/{seed_doi}"
    assert record["pmid"] == pmid and record["arxiv_id"] == arxiv

    exported = _write(tmp_path / "exported.json", page)
    assert search(exported, b, c) == page
    conflict = _write(tmp_path / "conflict.json", [
        {"title": "Distinct journal article", "doi": other_doi, "pmid": pmid},
    ])
    conflicted = search(exported, conflict)
    assert conflicted["total"] == 2
    assert {item["doi"] for item in conflicted["records"]} == {seed_doi, other_doi}

    no_doi = _write(tmp_path / "two-identifiers.json", [
        {"title": "An independent fixture", "pmid": pmid, "arxiv_id": arxiv},
    ])
    entry, = search(no_doi)["records"]
    assert entry["id"] == f"pmid:{pmid}" and "pmid" not in entry
    assert entry["arxiv_id"] == arxiv
