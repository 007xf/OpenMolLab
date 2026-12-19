"""Offline registration and metadata contracts without importing ToolUniverse."""

import json
import os
import socket
import subprocess

import pytest

from openmollab import tool_catalog
from openmollab import tooluniverse_bridge as bridge

pytestmark = pytest.mark.contract

SEARCH = "OpenMolLab_search_tools"
DESCRIBE = "OpenMolLab_describe_tool"
LITERATURE = "OpenMolLab_search_literature"
ALLOWED = {"list_projects", "create_project", "search_workspace", "list_hot_backups", "run_hot_backup", "sort_notebook_labels"}
OUTSIDE = "not_in_the_local_index"
PRIVATE = "fixture-private-note-cc128"


class FakeTU:
    """Retain the objects the duck-typed registration API receives."""

    def __init__(self):
        self.all_tool_dict = {}
        self.instances = {}

    def register_custom_tool(
        self, tool_class, tool_name=None, tool_config=None,
        instantiate=False, tool_instance=None,
    ):
        assert tool_name not in self.all_tool_dict
        assert instantiate and isinstance(tool_instance, tool_class)
        assert tool_instance.tool_config == tool_config
        self.all_tool_dict[tool_name] = tool_config
        self.instances[tool_name] = tool_instance

    def call(self, name, arguments, **kwargs):
        return self.instances[name].run(arguments, **kwargs)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("an offline metadata operation attempted network/process I/O")

    for module, attr in (
        (socket, "create_connection"), (socket, "getaddrinfo"),
        (socket.socket, "connect"), (socket.socket, "connect_ex"), (socket.socket, "sendto"),
        (subprocess, "Popen"), (os, "system"),
    ):
        monkeypatch.setattr(module, attr, forbidden)


@pytest.fixture
def catalog(tmp_path):
    definitions = [
        {
            "name": name,
            "description": PRIVATE,
            "inputSchema": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "backup_dir": {"type": "string"}},
                "required": ["name"],
            },
        }
        for name in sorted(ALLOWED)
    ]
    rows = tool_catalog.build_catalog(definitions)
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(tool_catalog.export_catalog(rows, "0.6.0")), encoding="utf-8")
    return path


def ok(envelope):
    assert envelope["status"] == "success", envelope
    assert "error" not in envelope
    return envelope["data"]


def err(envelope):
    assert envelope["status"] == "error", envelope
    assert envelope["error"]
    assert "data" not in envelope


def test_registers_only_offline_metadata_tools(catalog):
    tu = FakeTU()
    assert bridge.register_openmollab(tu, catalog) == [SEARCH, DESCRIBE]
    assert set(tu.all_tool_dict) == {SEARCH, DESCRIBE}
    for name, fields in ((SEARCH, {"query", "offset", "limit"}), (DESCRIBE, {"name"})):
        config = tu.all_tool_dict[name]
        assert config["name"] == name
        assert set(config["parameter"]["properties"]) == fields
        assert config["parameter"]["additionalProperties"] is False


def test_search_paginates_only_allowed_summaries(catalog):
    tu = FakeTU()
    bridge.register_openmollab(tu, catalog)
    first = ok(tu.call(SEARCH, {"offset": 0, "limit": 2}))
    last = ok(tu.call(SEARCH, {"offset": 2, "limit": 4}))
    assert first["total"] == last["total"] == len(ALLOWED)
    assert first["has_more"] is True and last["has_more"] is False
    rows = first["tools"] + last["tools"]
    assert len(rows) == len(ALLOWED)
    assert {row["name"] for row in rows} == ALLOWED
    assert all(set(row) == {"name", "description", "category", "source"} for row in rows)
    assert not ok(tu.call(SEARCH, {"query": OUTSIDE}))["tools"]


def test_describe_is_read_only_and_result_is_detached(catalog, monkeypatch):
    tu = FakeTU()
    bridge.register_openmollab(tu, catalog)

    def forbidden(*args, **kwargs):
        pytest.fail("a tool call attempted file I/O after registration")

    monkeypatch.setattr(os, "open", forbidden)
    data = ok(tu.call(DESCRIBE, {"name": "create_project"}, host_context={"path": str(catalog)}))
    assert data["parameters"] == [{"name": "name", "type": "string", "required": True}]
    assert PRIVATE not in json.dumps(data)
    assert ok(tu.call(DESCRIBE, {"name": "list_hot_backups"}))["parameters"] == [
        {"name": "backup_dir", "type": "string", "required": False},
    ]
    assert not ok(tu.call(DESCRIBE, {"name": "sort_notebook_labels"}))["source"].startswith("tu.")
    data["parameters"].clear()
    assert ok(tu.call(DESCRIBE, {"name": "create_project"}))["parameters"]
    err(tu.call(DESCRIBE, {"name": OUTSIDE}))


@pytest.mark.parametrize(("name", "args"), [
    (SEARCH, {"offset": -1}),
    (SEARCH, {"offset": True}),
    (SEARCH, {"limit": "two"}),
    (SEARCH, {"limit": 51}),
    (SEARCH, {"limit": 0}),
    (SEARCH, {"query": "q" * 257}),
    (SEARCH, {"query": "/private/local.json"}),
    (SEARCH, {"path": "untrusted.json"}),
    (DESCRIBE, {}),
    (DESCRIBE, {"name": "list_projects", "execute": True}),
])
def test_bad_arguments_are_rejected(catalog, name, args):
    tu = FakeTU()
    bridge.register_openmollab(tu, catalog)
    err(tu.call(name, args))


def test_late_name_collision_prevents_any_registration(catalog, tmp_path):
    tu = FakeTU()
    tu.all_tool_dict[LITERATURE.lower()] = {"existing": True}
    bib = tmp_path / "references.json"
    bib.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="already registered"):
        bridge.register_openmollab(tu, catalog, bibliography=bib)
    assert set(tu.all_tool_dict) == {LITERATURE.lower()}
    assert tu.instances == {}


@pytest.mark.parametrize("bad_input", ["catalog", "bibliography"])
def test_bad_input_cannot_partially_register(catalog, tmp_path, bad_input):
    tu = FakeTU()
    broken = tmp_path / "PRIVATE-filename.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid or unavailable local metadata") as error:
        bridge.register_openmollab(
            tu, broken if bad_input == "catalog" else catalog,
            bibliography=broken if bad_input == "bibliography" else None,
        )
    assert str(broken) not in str(error.value)
    assert not tu.all_tool_dict


def test_optional_bibliography_returns_citation_fields_only(catalog, tmp_path):
    bib = tmp_path / "references.json"
    title = "Indexing ordinary software notebooks"
    row = {
        "title": title, "authors": ["Alex Example"], "year": "2020",
        "notes": [PRIVATE], "abstract": PRIVATE, "path": str(bib),
    }
    bib.write_text(json.dumps({"items": [row]}), encoding="utf-8")
    tu = FakeTU()
    assert bridge.register_openmollab(tu, catalog, bibliography=bib) == [SEARCH, DESCRIBE, LITERATURE]
    bib.unlink()
    page = ok(tu.call(LITERATURE, {"query": "notebooks", "limit": 3}))
    assert [entry["title"] for entry in page["records"]] == [title]
    rendered = json.dumps(page)
    assert PRIVATE not in rendered and str(bib) not in rendered
    err(tu.call(LITERATURE, {"query": "notebooks", "path": str(bib)}))

def test_host_class_registry_cannot_reopen_another_session(catalog, tmp_path):
    tu = FakeTU()
    bib = tmp_path / "references.json"
    bib.write_text(json.dumps([{"title": "Local software records"}]))
    bridge.register_openmollab(tu, catalog, bibliography=bib)
    public_class = type(tu.instances[LITERATURE])
    detached = public_class(tu.all_tool_dict[LITERATURE])
    err(detached.run({"query": "records"}))
    assert "records" not in json.dumps(detached.run({"query": "records"}))
