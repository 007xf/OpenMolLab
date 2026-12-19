"""Metadata-only CLI and compact-mode integration; network requests are mocked."""
import io
import json
import sys

import pytest

from openmollab import cli, literature, mcp_server

pytestmark = pytest.mark.contract


def _block(*args, **kwargs):
    pytest.fail("No workspace or internet access is expected")


def _sample(tmp_path):
    first = tmp_path / "public.json"
    second = tmp_path / "saved.json"
    first.write_text(json.dumps({"data": [{"title": "Atlas\nER  - injection", "doi": "10.1234/Atlas",
                                          "year": 2025, "link": "file:///private", "abstract": "PRIVATE"}]}))
    second.write_text(json.dumps({"results": [{"DOI": "10.1234/ATLAS", "author": [{"name": "Ada Sample"}]},
                                             {"title": "Sky", "year": 2021}]}))
    return first, second


def test_offline_json_ris_and_query_stdin(tmp_path, monkeypatch, capsys):
    first, second = _sample(tmp_path)
    monkeypatch.setattr(literature, "search_online", _block)
    monkeypatch.setattr(cli, "Store", _block)
    root = tmp_path / "never-used"
    command = ["openmollab", "--data-dir", str(root), "literature", "--input", str(first), "--input", str(second)]
    monkeypatch.setattr(sys, "stdin", io.StringIO("Atlas"))
    monkeypatch.setattr(sys, "argv", [*command, "--query-stdin"])
    cli.main()
    text = capsys.readouterr().out
    page = json.loads(text)
    assert page["total"] == 1 and page["records"][0]["authors"] == ["Ada Sample"]
    assert "PRIVATE" not in text and "file:" not in text
    monkeypatch.setattr(sys, "argv", [*command, "--format", "ris"])
    cli.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines.count("TY  - GEN") == 2
    assert len([line for line in lines if line.startswith("ER  -")]) == 2
    assert "DO  - 10.1234/atlas" in lines and "AU  - Ada Sample" in lines
    assert not root.exists()


@pytest.mark.parametrize("args", [
    ["query"], ["--online"], ["--provider", "both", "--input", "dummy.json"],
    ["--input", "dummy.json", "--online", "query"], ["--online", "x", "--offset", "1"],
    ["--online", "x", "--limit", "51"], ["--online", "dup", "--query-stdin"],
    ["--online", "--query-stdin"], ["--online", "x" * 201],
])
def test_invalid_search_never_sends_query(args, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["openmollab", "literature", *args])
    monkeypatch.setattr(sys, "stdin", io.StringIO("x" * 201 + "\n"))
    monkeypatch.setattr(literature, "search_online", _block)
    monkeypatch.setattr(literature, "load_references", _block)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    result = capsys.readouterr()
    assert not result.out and "error" in json.loads(result.err)


def test_online_ranking_prioritizes_the_exact_title_before_clipping(monkeypatch, capsys):
    def public_results(url):
        if "api.crossref.org" in url:
            return {"message": {"items": [{"DOI": "10.1234/catalog", "title": ["Zebra catalog"]}]}}
        return {"resultList": {"result": [{"doi": "10.1234/archive", "title": "Archive"}]}}

    monkeypatch.setattr(literature, "_request_json", public_results)
    monkeypatch.setattr(sys, "argv", ["openmollab", "literature", "Zebra catalog", "--online", "--limit", "1"])
    cli.main()
    page = json.loads(capsys.readouterr().out)
    assert page["records"][0]["doi"] == "10.1234/catalog"
    assert page["total"] == 2 and page["has_more"]


def test_compact_bibliography_requires_startup_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "Store", _block)
    monkeypatch.setattr(literature, "search_online", _block)
    first, second = _sample(tmp_path)
    root = tmp_path / "workspace"
    with pytest.raises(ValueError, match="compact"):
        mcp_server.serve_stdio(root, bibliography=first)
    assert "search_literature" not in {entry["name"] for entry in mcp_server.CompactCatalogServer().list_tools()}
    requests = [
        {"jsonrpc": "2.0", "method": "tools/list", "id": 0},
        *({"jsonrpc": "2.0", "method": "tools/call", "id": number,
           "params": {"name": "search_literature", "arguments": data}}
          for number, data in enumerate([{"query": "atlas"}, {"path": str(second)}, {"online": True},
                                         {"query": "x" * 201}, {"limit": 51}], 1)),
    ]
    inp = io.BytesIO(b"".join(json.dumps(item).encode() + b"\n" for item in requests))
    out = io.BytesIO()
    mcp_server.serve_stdio(root, compact=True, bibliography=first, stdin=inp, stdout=out)
    results = [json.loads(line)["result"] for line in out.getvalue().splitlines()]
    assert len(results[0]["tools"]) == 5
    assert results[1]["structuredContent"]["records"][0]["doi"] == "10.1234/atlas"
    assert len(results) == 6 and all(result["isError"] for result in results[2:])
    assert "PRIVATE" not in out.getvalue().decode()
    assert not root.exists()
