"""Shared MCP tool registry and common argument/project helpers (Layer 4)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .storage import ApiError, Store, now, uid

CORE_TOOL_HANDLERS: dict[str, Any] = {}
EXTRA_TOOL_BUILDERS: list[Any] = []
EXTRA_TOOL_HANDLERS: dict[str, Any] = {}


def ensure_validation_tag(result: dict[str, Any]) -> dict[str, Any]:
    if "validation" not in result and not (
        isinstance(result.get("evidence"), dict) and "validation" in result["evidence"]
    ):
        result["validation"] = "untested"
    return result


def register_core_handler(name: str, handler: Any) -> None:
    """Register a handler for a core MCP tool whose schema lives in ``mcp_schemas``."""
    CORE_TOOL_HANDLERS[name] = handler


def register_tool(schema_def: dict[str, Any], handler: Any) -> None:
    """Register an additional MCP tool definition and handler."""
    EXTRA_TOOL_BUILDERS.append(lambda d=schema_def: [d])
    EXTRA_TOOL_HANDLERS[schema_def["name"]] = handler


def require_path_arg(args: dict[str, Any], key: str = "file_path") -> Path:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ApiError(422, "INVALID_ARGUMENTS", f"Missing required string argument: {key}")
    return Path(val)


def delete_orphan_project(store: Store, project_id: str) -> None:
    """Remove an auto-created project if its very first pipeline/plan transaction rolled back."""
    with store.tx(write=True) as db:
        counts = sum(
            int(db.execute(f"SELECT count(*) FROM {tbl} WHERE project_id=?", (project_id,)).fetchone()[0])
            for tbl in ("sequences", "experiment_plans", "evidence_runs", "saved_pairs")
        )
        if counts == 0:
            db.execute("DELETE FROM projects WHERE id=?", (project_id,))


def resolve_or_create_project(srv: Any, args: dict[str, Any]) -> tuple[Store, str, bool]:
    """Resolve explicit project_id or create a named project. Returns (store, project_id, created_new)."""
    store = srv.init_store()
    pid = str(args.get("project_id") or "").strip()
    pname = str(args.get("project_name") or "").strip()
    if pid:
        return store, pid, False
    if not pname:
        raise ApiError(422, "PROJECT_TARGET_REQUIRED", "Provide either project_id or project_name.")
    new_id = uid()
    with store.tx(write=True) as db:
        db.execute(
            "INSERT INTO projects(id,name,description,created_at) VALUES(?,?,?,?)",
            (new_id, pname[:200], "Created via OpenMolLab MCP experiment plan", now()),
        )
    return store, new_id, True
