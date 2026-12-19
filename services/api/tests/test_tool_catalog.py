"""Offline catalog contracts; no tests here execute an existing workspace tool."""
import builtins
import io
import json
import sys

import pytest

from openmollab import __version__, cli, mcp_server, tool_catalog

pytestmark = pytest.mark.contract


def _forbid_workspace(*args, **kwargs):
    pytest.fail("The documentation catalog must not open a workspace")


def _frames(*messages):
    return io.BytesIO(b"".join(json.dumps(message).encode("utf-8") + b"\n" for message in messages))


def _rpc(identifier, method, params=None):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params or {}}


def test_catalog_projection_is_curated_and_never_copies_schema_payloads():
    definitions = mcp_server.full_tool_definitions()
    assert len(definitions) == 107
    rows = tool_catalog.build_catalog(definitions)
    assert {row["name"] for row in rows} == {entry["name"] for entry in definitions}
    assert tool_catalog.check_catalog(rows) == {"ok": True, "total": len(definitions), "errors": []}
    original = tool_catalog.describe_tool(rows, "list_projects")
    supplied = {
        "name": "list_projects",
        "description": "not public",
        "inputSchema": {
            "required": [],
            "properties": {
                **{
                    item["name"]: {"type": item["type"], "examples": ["not public"], "default": "not public"}
                    for item in reversed(original["parameters"])
                },
                "internal_field": {"type": "object"},
            },
        },
    }
    assert tool_catalog.build_catalog([supplied]) == [original]
    supplied["inputSchema"]["required"] = ["limit"]
    revised = tool_catalog.build_catalog([supplied])[0]
    assert revised["fingerprint"] != original["fingerprint"]
    assert tool_catalog.check_catalog([*rows, original])["ok"] is False
    with pytest.raises(ValueError, match="Duplicate"):
        tool_catalog.build_catalog([supplied, supplied])


def test_search_ranking_bilingual_pagination_and_validation():
    rows = tool_catalog.build_catalog(mcp_server.full_tool_definitions())
    find = tool_catalog.search_catalog
    assert find(rows, "ＬＩＳＴ＿ＰＲＯＪＥＣＴＳ")["tools"][0]["name"] == "list_projects"
    assert find(rows, "项目列表")["tools"][0]["name"] == "list_projects"
    assert {row["name"] for row in find(rows, "备份")["tools"]} == {"list_hot_backups", "run_hot_backup"}
    first, second = find(rows, limit=2), find(rows, limit=2, offset=2)
    assert first["has_more"] and second["has_more"] and first["total"] == second["total"] == len(rows)
    assert not {row["name"] for row in first["tools"]} & {row["name"] for row in second["tools"]}
    assert find(rows, category="files")["total"] == sum(row["category"] == "files" for row in rows)
    assert find(rows, "no such catalog operation")["tools"] == []
    assert find(rows, offset=250)["has_more"] is False
    for kwargs in ({"limit": True}, {"limit": 251}, {"offset": -1}, {"category": "unknown"}, {"query": "x" * 201}):
        with pytest.raises(ValueError):
            find(rows, **kwargs)
    with pytest.raises(ValueError, match="Unknown catalog tool"):
        tool_catalog.describe_tool(rows, "unknown")


@pytest.mark.parametrize(
    ("arguments", "field", "expected"),
    [
        (["list", "--category", "files", "--limit", "1"], "has_more", True),
        (["find", "项目列表"], "total", 1),
        (["info", "list_projects"], "name", "list_projects"),
        (["check"], "ok", True),
    ],
)
def test_tools_cli_json_without_workspace(tmp_path, monkeypatch, capsys, arguments, field, expected):
    path = tmp_path / "must-not-exist"
    monkeypatch.setattr(mcp_server, "Store", _forbid_workspace)
    monkeypatch.setattr(cli, "Store", _forbid_workspace)
    monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(path), "tools", *arguments])
    cli.main()
    capture = capsys.readouterr()
    assert json.loads(capture.out)[field] == expected
    assert not capture.err and not path.exists()


def test_bundled_index_is_matched_to_its_runtime_and_avoids_workspace_imports(tmp_path, monkeypatch):
    resources = tmp_path / "Test App.app" / "Contents" / "Resources"
    executable = resources / "PythonRuntime" / "bin" / "python3.13"
    executable.parent.mkdir(parents=True)
    index = resources / "ToolCatalog.json"
    rows = tool_catalog.build_catalog(mcp_server.full_tool_definitions())
    saved = tool_catalog.export_catalog(rows, __version__)
    index.write_text(json.dumps(saved))
    monkeypatch.setattr(sys, "executable", str(executable))
    assert mcp_server.documentation_catalog(verify=True) == rows
    monkeypatch.setattr(mcp_server, "full_tool_definitions", _forbid_workspace)
    assert mcp_server.CompactCatalogServer().rows == rows
    assert tool_catalog.bundled_catalog(tmp_path / "bin" / "python3", __version__) is None
    index.write_text(json.dumps({**saved, "version": "previous"}))
    with pytest.raises(ValueError, match="version"):
        mcp_server.CompactCatalogServer()
    index.write_text(json.dumps(tool_catalog.export_catalog(rows[:-1], __version__)))
    with pytest.raises(ValueError, match="Unexpected entries"):
        mcp_server.CompactCatalogServer()


def test_compact_protocol_dispatch_and_no_workspace(tmp_path, monkeypatch):
    path = tmp_path / "must-not-exist"
    monkeypatch.setattr(mcp_server, "Store", _forbid_workspace)
    monkeypatch.setattr(mcp_server.MCPServer, "call_tool", _forbid_workspace)
    output = io.BytesIO()
    messages = _frames(
        _rpc(1, "initialize", {"protocolVersion": mcp_server.DEFAULT_PROTOCOL_VERSION}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        _rpc(2, "tools/list"),
        _rpc(3, "tools/call", {"name": "list_tool_categories"}),
        _rpc(4, "tools/call", {"name": "search_tools", "arguments": {"query": "项目列表"}}),
        _rpc(5, "tools/call", {"name": "describe_tool", "arguments": {"name": "list_projects"}}),
        _rpc(6, "tools/call", {"name": "check_catalog"}),
        _rpc(7, "tools/call", {"name": "list_projects"}),
        _rpc(8, "resources/list"),
        _rpc(9, "prompts/list"),
        _rpc(10, "tools/call", {"name": "search_tools", "arguments": {"limit": "10"}}),
        _rpc(11, "tools/call", {"name": "check_catalog", "arguments": {"extra": "x"}}),
    )
    mcp_server.serve_stdio(path, stdin=messages, stdout=output, compact=True)
    responses = {message["id"]: message for line in output.getvalue().splitlines() if (message := json.loads(line))}
    assert set(responses[1]["result"]["capabilities"]) == {"tools"}
    assert {item["name"] for item in responses[2]["result"]["tools"]} == {
        "list_tool_categories", "search_tools", "describe_tool", "check_catalog",
    }
    assert responses[3]["result"]["structuredContent"]["total"] == len(mcp_server.full_tool_definitions())
    assert "parameters" not in responses[4]["result"]["structuredContent"]["tools"][0]
    assert responses[5]["result"]["structuredContent"]["parameters"]
    assert responses[6]["result"]["structuredContent"]["ok"]
    assert responses[7]["result"]["isError"]
    assert responses[8]["error"]["code"] == responses[9]["error"]["code"] == -32601
    assert responses[10]["result"]["isError"] and responses[11]["result"]["isError"]
    assert not path.exists()


def test_external_index_is_metadata_only_across_cli_and_mcp(tmp_path, monkeypatch, capsys):
    definitions = [
        {"name": "list_projects", "description": "not public", "type": "UntrustedTool",
         "parameter": {"properties": {"tag": {"type": "string", "default": "not public"}}, "required": ["tag"]}},
        {"name": "Sample_publications", "test_examples": ["not public"]},
    ]
    index = tmp_path / "ToolUniverse.json"
    index.write_text(json.dumps(definitions))
    workspace = tmp_path / "unused"
    monkeypatch.setattr(mcp_server, "Store", _forbid_workspace)
    monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(workspace), "tools", "export",
                                     "--tooluniverse", str(index)])
    cli.main()
    raw = capsys.readouterr().out
    assert "not public" not in raw and "UntrustedTool" not in raw
    result = json.loads(raw)
    rows = result["tools"]
    assert result["total"] == len(rows) == 109
    assert tool_catalog.check_catalog(rows)["ok"]
    assert tool_catalog.describe_tool(rows, "list_projects")["source"] == "OpenMolLab"
    assert tool_catalog.describe_tool(rows, "tu.list_projects")["parameters"] == [
        {"name": "tag", "type": "string", "required": True},
    ]
    previous = tmp_path / "previous.json"
    previous.write_text(raw)
    assert tool_catalog.compare_catalog(rows, previous) == {"added": [], "removed": [], "changed": []}
    assert tool_catalog.compare_catalog(rows[:-1], previous)["removed"] == ["tu.Sample_publications"]
    server = mcp_server.CompactCatalogServer(index)
    info = server.call_tool("describe_tool", {"name": "tu.list_projects"})
    assert info == tool_catalog.describe_tool(rows, "tu.list_projects")
    assert server.call_tool("search_tools", {"query": "文献"})["tools"][0]["name"] == "tu.Sample_publications"
    assert server.handle_message(_rpc(9, "tools/call", {"name": "tu.list_projects"}))["result"]["isError"]
    assert not workspace.exists()


@pytest.mark.parametrize("payload", [
    b'{"tools":["A"],"has_more":true}', b'[{"name":"x","name":"Y"}]', b'["x","X"]',
    b'[{"name":"../script"}]', b'[{"name":"A","parameter":[]}]', b'[42]', b'{', b'[]',
])
def test_import_rejects_invalid_catalogs(tmp_path, payload):
    path = tmp_path / "broken.json"
    path.write_bytes(payload)
    with pytest.raises((TypeError, ValueError)):
        tool_catalog.import_tooluniverse(path)


def test_tooluniverse_basic_and_custom_list_pages(tmp_path):
    path = tmp_path / "tools.json"
    path.write_text(json.dumps({"tools": [{"name": "Records_list", "description": "List records."}, "Docs_v2"],
                                "has_more": False}))
    rows = tool_catalog.import_tooluniverse(path)
    assert [row["name"] for row in rows] == ["tu.Records_list", "tu.Docs_v2"]
    assert tool_catalog.describe_tool(rows, "records_list") == rows[0]
    link = tmp_path / "link.json"
    link.symlink_to(path)
    with pytest.raises(ValueError, match="Cannot open"):
        tool_catalog.import_tooluniverse(link)
    with path.open("wb") as out:
        out.truncate(tool_catalog.IMPORT_LIMIT + 1)
    with pytest.raises(ValueError, match="exceeds"):
        tool_catalog.import_tooluniverse(path)

def test_untrusted_index_drops_injected_labels_and_checks_signatures(tmp_path):
    rows = tool_catalog.build_catalog(mcp_server.full_tool_definitions())
    payload = tool_catalog.export_catalog(rows, "0.6.0")
    payload["tools"][0]["description"] = "not a trusted command"
    path = tmp_path / "index.json"
    path.write_text(json.dumps(payload))
    assert "not a trusted command" not in json.dumps(tool_catalog.load_export(path))
    payload["tools"][0]["fingerprint"] = "0" * 64
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="incomplete"):
        tool_catalog.load_export(path)


def test_all_public_ids_have_localized_titles_and_bundled_demo(tmp_path):
    from pathlib import Path

    from openmollab.catalog_titles import TITLES

    local = tool_catalog.build_catalog(mcp_server.full_tool_definitions())
    assert {row["name"] for row in local} == set(TITLES)
    assert all(len(labels) == 2 and all(labels) for labels in TITLES.values())
    demo = Path(__file__).resolve().parents[3] / "examples" / "02 ToolUniverse" / "01 Catalog.json"
    imported = tool_catalog.import_tooluniverse(demo)
    rows = [*local, *imported]
    assert len(rows) == 111
    assert tool_catalog.search_catalog(imported, "工具列表")["tools"][0]["name"] == "tu.list_tools"
    assert len(tool_catalog.export_catalog(rows, "0.6.0")["titles"]) == 111
    assert set(tool_catalog.search_catalog(rows)["categories"]) == set(tool_catalog.CATEGORIES)
    assert tool_catalog.search_catalog(rows, "工作区搜索")["tools"][0]["name"] == "search_workspace"
    assert tool_catalog.search_catalog(rows, "workspace search")["tools"][0]["name"] == "search_workspace"
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(tool_catalog.export_catalog(rows, "0.6.0")))
    assert tool_catalog.load_export(path) == rows
    with pytest.raises(ValueError, match="OpenMolLab"):
        tool_catalog.import_tooluniverse(path)


@pytest.mark.parametrize("body", [
    '{"tools":["x"],"offset":1,"has_more":false}',
    '{"tools":["x"],"total_tools":10}',
    '{"tools":["x"],"num":NaN}',
    '{"tools":["x"],"num":1e400}',
])
def test_partial_or_nonfinite_exports_are_rejected(tmp_path, body):
    path = tmp_path / "invalid.json"
    path.write_text(body)
    with pytest.raises(ValueError):
        tool_catalog.import_tooluniverse(path)

@pytest.mark.parametrize("prefix", [[], ["--data-dir", "unused"], ["--data-dir=unused"]])
def test_documentation_cli_skips_unrelated_parsers(tmp_path, monkeypatch, capsys, prefix):
    original = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 1 and not name and {"conversion_cli", "local_cli", "measurement_workflow"}.intersection(fromlist or ()):
            pytest.fail("Documentation loaded unrelated command parsers")
        return original(name, globals, locals, fromlist, level)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["openmollab", *prefix, "tools", "find", "工作区搜索"])
    monkeypatch.setattr(builtins, "__import__", guarded_import)
    cli.main()
    assert json.loads(capsys.readouterr().out)["tools"][0]["name"] == "search_workspace"
    assert not (tmp_path / "unused").exists()


def test_compact_framing_errors_do_not_dispatch_a_partial_request(tmp_path):
    request = json.dumps(_rpc("目录", "ping"), ensure_ascii=False).encode()
    output = io.BytesIO()
    mcp_server.serve_stdio(tmp_path, compact=True, stdout=output, stdin=io.BytesIO(
        f"Content-Length: {len(request)}\r\nContent-Type: application/json\r\n\r\n".encode() + request,
    ))
    header, result = output.getvalue().split(b"\r\n\r\n", 1)
    assert header == f"Content-Length: {len(result)}".encode()
    assert json.loads(result)["id"] == "目录"
    for raw in (b"-4\r\n\r\n", b"bad\r\n\r\n", b"10\r\n\r\nabc", b"3\r\nContent-Length: 4\r\n\r\n1234",
                b"1048577\r\n\r\n", b"99999999999999999999\r\n\r\n"):
        output = io.BytesIO()
        mcp_server.serve_stdio(tmp_path, compact=True, stdout=output, stdin=io.BytesIO(b"Content-Length: " + raw))
        assert json.loads(output.getvalue().split(b"\r\n\r\n", 1)[1])["error"]["code"] == -32700
    output = io.BytesIO()
    mcp_server.serve_stdio(tmp_path, compact=True, stdout=output, stdin=io.BytesIO(b" " * (1024 * 1024 + 1)))
    assert json.loads(output.getvalue())["error"]["code"] == -32700


def test_invalid_json_frame_does_not_break_next_compact_request(tmp_path):
    bad = b'{"id":NaN}\n{"id":1,"id":2}\n'
    output = io.BytesIO()
    raw = _frames(_rpc(3, "ping")).getvalue()
    mcp_server.serve_stdio(tmp_path, compact=True, stdout=output, stdin=io.BytesIO(bad + raw))
    first, second, ping = map(json.loads, output.getvalue().splitlines())
    assert first["error"]["code"] == second["error"]["code"] == -32700
    assert ping["id"] == 3 and ping["result"] == {}
