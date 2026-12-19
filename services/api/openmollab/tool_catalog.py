"""Static, local documentation index. This module never dispatches a tool."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .catalog_titles import EXTERNAL_TITLES, TITLES
from .storage import load_strict_json

_DISPLAY_TITLES = {**TITLES, **EXTERNAL_TITLES}
CATEGORIES = ("workspace", "files", "analysis", "reports", "utilities", "external")
QUERY_LIMIT = 200
PAGE_LIMIT = 250
IMPORT_LIMIT = 32 * 1024 * 1024
MAX_TOOLS = 10_000
MAX_FIELDS = 100_000
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_LOCAL_NAME = re.compile(r"[a-z][a-z0-9_]{0,79}")
_TYPES = frozenset({"array", "boolean", "integer", "null", "number", "object", "string"})
_SOURCE = "OpenMolLab"
EXTERNAL_SOURCE = "ToolUniverse"

# Public signatures only. Never project handlers, instructions, examples,
# defaults, remote endpoints, credentials, or raw schema data.
_TOOLS = {
    "list_projects": ("workspace", frozenset({"limit", "offset", "include_archived"})),
    "create_project": ("workspace", frozenset({"name", "description"})),
    "search_workspace": (
        "workspace",
        frozenset({"query", "project_id", "entity_types", "include_archived", "limit"}),
    ),
    "list_hot_backups": ("files", frozenset({"backup_dir"})),
    "run_hot_backup": (
        "files", frozenset({"backup_dir", "keep_last", "label"}),
    ),
}
_QUERY_ALIASES = {
    "项目": ("project", "projects"),
    "项目列表": ("list_projects",),
    "工作区": ("workspace",),
    "搜索": ("search",),
    "备份": ("backup", "backups"),
    "热备": ("backup", "backups"),
    "文件": ("file", "files"),
    "报告": ("report", "reports"),
    "归档": ("archive",),
    "数据": ("data",),
    "查找": ("search", "find"),
    "导入": ("import",),
    "导出": ("export",),
    "列表": ("list",),
    "目录": ("catalog", "list"),
    "工具": ("utilities",),
    "分析": ("analysis",),
    "对比": ("diff",),
    "文献": ("literature", "paper", "article", "publication", "crossref", "arxiv"),
    "外部": ("external",),
}


def _category(name: str) -> str:
    if name in _TOOLS:
        return _TOOLS[name][0]
    if name.startswith(("import_", "export_", "archive_", "preview_", "encrypt_", "decrypt_", "fetch_", "package_")):
        return "files"
    if name.endswith(("_report", "_evidence", "_plan", "_plans", "_todo")):
        return "reports"
    if name.startswith(("list_", "get_", "search_", "create_", "manage_", "update_")):
        return "workspace"
    if name.startswith(("calculate_", "scale_", "diff_", "check_")):
        return "utilities"
    return "analysis"


def _identifier_title(name: str) -> str:
    return name.replace("_", " ").replace(".", " ").strip()


def _label(name: str) -> str:
    if name in _DISPLAY_TITLES:
        zh, en = _DISPLAY_TITLES[name]
        return f"{en} · {zh}"
    return _identifier_title(name.removeprefix("tu."))


def _format_type(schema: Any) -> str:
    if not isinstance(schema, dict):
        return "any"
    value = schema.get("type")
    candidates = value if isinstance(value, list) else [value]
    if value is None and isinstance(schema.get("anyOf"), list):
        candidates = [item.get("type") if isinstance(item, dict) else None for item in schema["anyOf"]]
    if not candidates or not all(isinstance(item, str) and item in _TYPES for item in candidates):
        return "any"
    return "|".join(sorted({item for item in candidates if isinstance(item, str)}))


def _fingerprint(row: dict[str, Any]) -> str:
    stable = {
        "version": 1,
        **{key: row[key] for key in ("name", "category", "source", "parameters")},
    }
    payload = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _signature(schema: dict[str, Any], allowed: frozenset[str] | None = None) -> list[dict[str, Any]]:
    props = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list) or len(props) > 256 or len(required) > 256:
        raise ValueError("Invalid or oversized parameter list")
    if any(not isinstance(key, str) or key not in props for key in required):
        raise ValueError("Invalid required parameter names")
    if not all(isinstance(key, str) and _NAME.fullmatch(key) for key in props):
        raise ValueError("Invalid parameter identifier")
    return [
        {"name": key, "type": _format_type(props[key]), "required": key in required}
        for key in sorted(props) if allowed is None or key in allowed
    ]


def build_catalog(definitions: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    seen: set[str] = set()
    for definition in definitions:
        name = definition.get("name")
        if not isinstance(name, str) or not _LOCAL_NAME.fullmatch(name):
            raise ValueError("Invalid local tool identifier")
        if name in seen:
            raise ValueError(f"Duplicate catalog tool: {name}")
        seen.add(name)
        label = _TOOLS.get(name)
        schema = definition.get("inputSchema", {})
        if not isinstance(schema, dict):
            raise TypeError(f"Invalid input schema for {name}")
        params = _signature(schema, label[1] if label else None)
        row = {
            "name": name, "description": _label(name),
            "category": _category(name), "source": _SOURCE,
            "parameters": params,
        }
        rows.append({**row, "fingerprint": _fingerprint(row)})
    return sorted(rows, key=lambda row: row["name"])


def _load_file(path: Path) -> Any:
    """Bound local reads. A document is metadata, never a Python module or URL."""
    if path.suffix.lower() != ".json":
        raise ValueError("Choose a JSON tool catalog")
    try:
        fd = os.open(path.expanduser(), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Choose a regular JSON file")
            raw = stream.read(IMPORT_LIMIT + 1)
        if len(raw) > IMPORT_LIMIT:
            raise ValueError("JSON tool catalog exceeds 32 MiB")
        return load_strict_json(raw.decode("utf-8-sig"))
    except (json.JSONDecodeError, UnicodeError, RecursionError) as error:
        raise ValueError("Invalid JSON tool catalog") from error
    except OSError as error:
        raise ValueError("Cannot open local tool catalog") from error


def import_tooluniverse(path: Path) -> list[dict[str, Any]]:
    """Read upstream tool files or a list_tools basic/custom page, without executing any part of it."""
    raw = _load_file(path)
    if isinstance(raw, dict) and raw.get("schema") == "openmollab.tool-index/v1":
        raise ValueError("Use tools diff with an OpenMolLab export. Choose a ToolUniverse file for this option.")
    tools = raw.get("tools") if isinstance(raw, dict) else raw
    if isinstance(raw, dict) and (
        raw.get("has_more") is True or raw.get("offset", 0) not in (None, 0)
        or (isinstance(tools, list) and raw.get("total_tools", len(tools)) != len(tools))
    ):
        raise ValueError("The ToolUniverse export is a partial page. Export the complete list first.")
    if not isinstance(tools, list) or not (1 <= len(tools) <= MAX_TOOLS):
        raise ValueError("Expected a JSON array of 1 to 10000 tools or an object with a tools array")
    rows = []
    names: set[str] = set()
    field_count = 0
    for index, tool in enumerate(tools, 1):
        item = {"name": tool} if isinstance(tool, str) else tool
        if not isinstance(item, dict):
            raise TypeError(f"Entry {index} is not a tool definition")
        original = item.get("name")
        if not isinstance(original, str) or not _NAME.fullmatch(original):
            raise ValueError(f"Entry {index} has an invalid tool name")
        name = f"tu.{original}"
        if name.casefold() in names:
            raise ValueError(f"Entry {index} contains a duplicate tool name")
        names.add(name.casefold())
        schema = item.get("parameter", item.get("inputSchema", item.get("parameters", {})))
        if not isinstance(schema, dict):
            raise TypeError(f"Entry {index} has a malformed signature")
        # Keep referenced external descriptions and arbitrary instructions out of MCP responses.
        row = {
            "name": name, "description": _label(name), "category": "external",
            "source": EXTERNAL_SOURCE, "parameters": _signature(schema),
        }
        field_count += len(row["parameters"])
        if field_count > MAX_FIELDS:
            raise ValueError("Too many parameter fields in the catalog")
        rows.append({**row, "fingerprint": _fingerprint(row)})
    return rows


def export_catalog(rows: list[dict[str, Any]], version: str) -> dict[str, Any]:
    return {
        "schema": "openmollab.tool-index/v1", "version": version, "tools": rows, "total": len(rows),
        "aliases": _QUERY_ALIASES, "categories": list(CATEGORIES),
        "titles": {row["name"]: _DISPLAY_TITLES[row["name"]] for row in rows if row["name"] in _DISPLAY_TITLES},
    }


def load_export(path: Path, *, version: str | None = None) -> list[dict[str, Any]]:
    """Validate an offline snapshot, regenerating all labels from trusted local metadata."""
    saved = _load_file(path)
    if not isinstance(saved, dict) or saved.get("schema") != "openmollab.tool-index/v1":
        raise ValueError("Choose a previous OpenMolLab tools export")
    if version is not None and saved.get("version") != version:
        raise ValueError("The bundled catalog version differs from the application")
    old = saved.get("tools")
    if (not isinstance(old, list) or len(old) > MAX_TOOLS + 1000 or len(old) != saved.get("total")
            or not check_catalog(old)["ok"]):
        raise ValueError("Previous tool index is incomplete or has inconsistent fingerprints")
    for row in old:
        name = row["name"]
        row["description"] = _label(name)
    return old


def bundled_catalog(executable: Path, version: str) -> list[dict[str, Any]] | None:
    """Only discover an index inside the interpreter's own application bundle."""
    runtime = executable.parent.parent
    resources = runtime.parent
    if (runtime.name != "PythonRuntime" or resources.name != "Resources"
            or resources.parent.name != "Contents" or resources.parent.parent.suffix != ".app"):
        return None
    rows = load_export(resources / "ToolCatalog.json", version=version)
    if {row["name"] for row in rows} != set(TITLES):
        raise ValueError("Unexpected entries in the bundled catalog")
    return rows


def compare_catalog(rows: list[dict[str, Any]], previous: Path) -> dict[str, Any]:
    old = load_export(previous)
    before = {row["name"]: row["fingerprint"] for row in old}
    now = {row["name"]: row["fingerprint"] for row in rows}
    return {
        "added": sorted(now.keys() - before.keys()),
        "removed": sorted(before.keys() - now.keys()),
        "changed": [name for name in sorted(now.keys() & before.keys()) if now[name] != before[name]],
    }


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _rank(row: dict[str, Any], query: str) -> int:
    if not query:
        return 1
    name = _normalize(row["name"])
    short = name.removeprefix("tu.")
    if name == query or short == query:
        return 5
    if name.startswith(query) or short.startswith(query):
        return 4
    name_words = name.split("_")
    signature = " ".join(item["name"] for item in row["parameters"])
    metadata = _normalize(f"{row['description']} {row['category']} {row['source']} {signature}")
    for term in query.split():
        aliases = _QUERY_ALIASES.get(term, ())
        if not any(
            variant in name or variant in metadata
            for variant in (term, *aliases)
        ):
            return 0
    if all(term in name_words or any(alias in name_words for alias in _QUERY_ALIASES.get(term, ()))
           for term in query.split()):
        return 3
    return 2


def search_catalog(
    rows: list[dict[str, Any]], query: str = "", category: str = "", limit: int = 20, offset: int = 0,
) -> dict[str, Any]:
    if not isinstance(query, str) or len(query) > QUERY_LIMIT:
        raise ValueError(f"Query must be a string of at most {QUERY_LIMIT} characters")
    if not isinstance(category, str) or (category and category not in CATEGORIES):
        raise ValueError(f"Unknown category; use one of {', '.join(CATEGORIES)}")
    if type(limit) is not int or not 1 <= limit <= PAGE_LIMIT:
        raise ValueError(f"Limit must be an integer from 1 to {PAGE_LIMIT}")
    if type(offset) is not int or offset < 0:
        raise ValueError("Offset must be a non-negative integer")
    normalized = _normalize(query)
    if len(normalized) > QUERY_LIMIT:
        raise ValueError(f"Normalized query exceeds {QUERY_LIMIT} characters")
    ranked = [(score, row) for row in rows if (score := _rank(row, normalized))]
    categories = dict.fromkeys(CATEGORIES, 0)
    for _, row in ranked:
        categories[row["category"]] += 1
    selected = sorted(
        ((score, row) for score, row in ranked if not category or row["category"] == category),
        key=lambda item: (-item[0], item[1]["name"]),
    )
    return {
        "total": len(selected), "offset": offset, "limit": limit, "has_more": offset + limit < len(selected),
        "categories": categories, "tools": [row for _, row in selected[offset:offset + limit]],
    }


def describe_tool(rows: list[dict[str, Any]], name: str) -> dict[str, Any]:
    if not isinstance(name, str) or not _NAME.fullmatch(name.removeprefix("tu.")):
        raise ValueError("Tool name must be a valid catalog identifier")
    for row in rows:
        if row["name"].casefold() == name.casefold():
            return row
    if not name.startswith("tu."):
        for row in rows:
            if row["name"].casefold() == "tu." + name.casefold():
                return row
    raise ValueError("Unknown catalog tool")


def check_catalog(rows: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[str] = []
    seen: set[str] = set()
    field_count = 0
    fields = {"name", "description", "category", "source", "parameters", "fingerprint"}
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != fields:
            errors.append(f"Row {index + 1}: invalid metadata shape")
            continue
        name = row["name"]
        params = row["parameters"]
        external = row["source"] == EXTERNAL_SOURCE
        if (not isinstance(name, str)
                or (external and (not name.startswith("tu.") or not _NAME.fullmatch(name[3:])))
                or (not external and (row["source"] != _SOURCE or not _LOCAL_NAME.fullmatch(name)))
                or row["category"] != ("external" if external else _category(name))
                or not isinstance(row["description"], str)
                or not isinstance(params, list) or len(params) > 256 or not all(
                    isinstance(param, dict) and set(param) == {"name", "type", "required"}
                    and isinstance(param["name"], str) and _NAME.fullmatch(param["name"])
                    and isinstance(param["type"], str)
                    and param["type"] == _format_type(
                        {"type": param["type"].split("|")} if param["type"] != "any" else {}
                    )
                    and type(param["required"]) is bool
                    for param in params
                )):
            errors.append(f"Row {index + 1}: invalid catalog metadata")
            continue
        names = [param["name"] for param in params]
        if external:
            field_count += len(names)
        if names != sorted(set(names)) or name.casefold() in seen or row["fingerprint"] != _fingerprint(row):
            errors.append(f"Row {index + 1}: duplicate, unordered or fingerprint mismatch")
        seen.add(name.casefold())
    if field_count > MAX_FIELDS:
        errors.append("Too many parameter fields in the catalog")
    if not seen.issuperset(_TOOLS):
        errors.append("Expected workspace definitions are incomplete")
    return {"ok": not errors, "total": len(rows), "errors": errors}
