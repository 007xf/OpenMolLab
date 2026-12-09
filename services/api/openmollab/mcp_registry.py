"""Shared MCP tool registry and common argument/project helpers (Layer 4)."""
from __future__ import annotations

import os
import tempfile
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


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "boolean": (bool,), "integer": (int,), "number": (int, float),
    "string": (str,), "object": (dict,), "array": (list,), "null": (type(None),),
}


def validate_input_envelope(args: dict[str, Any], schema: dict[str, Any]) -> None:
    """Enforce the declared top-level contract before a handler can perform I/O.

    Domain models retain responsibility for nested objects and semantic rules.
    Never coerce a JSON string/number to a boolean for a state-changing flag.
    """
    props = schema.get("properties", {})
    if any(key not in args for key in schema.get("required", ())):
        raise ApiError(422, "INVALID_ARGUMENTS", "Missing required tool argument.")
    if schema.get("additionalProperties") is False and any(key not in props for key in args):
        raise ApiError(422, "INVALID_ARGUMENTS", "Unknown tool argument.")
    for key, value in args.items():
        rule = props.get(key, {})
        # Published simple types (including nullable primitive unions). More
        # elaborate schemas may contain $ref; leave those to their domain model.
        options = rule.get("anyOf", [rule])
        names = [option.get("type") for option in options]
        if (names and all(isinstance(name, str) and name in _JSON_TYPES for name in names)
                and not any(type(value) in _JSON_TYPES[name] for name in names)):
            expected = " or ".join(names)
            raise ApiError(422, "INVALID_ARGUMENTS", f"{key} must be a JSON {expected}.")
        if type(value) in (float, int) and (("minimum" in rule and value < rule["minimum"])
                                               or ("maximum" in rule and value > rule["maximum"])):
            raise ApiError(422, "INVALID_ARGUMENTS", f"{key} is outside its declared bounds.")


def publish_new_bytes(path: Path, payload: bytes) -> None:
    """Publish one private file atomically, without replacing an existing name."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".openmollab-export-") as pending:
        pending.write(payload)
        pending.flush()
        os.fsync(pending.fileno())
        try:
            os.link(pending.name, path)
        except FileExistsError:
            raise ApiError(409, "OUTPUT_EXISTS", "Choose a new output_path that does not already exist.") from None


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
