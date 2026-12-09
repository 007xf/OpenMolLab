"""Zero-dependency local Model Context Protocol (MCP) JSON-RPC 2.0 transport over stdio.

Shares the exact same local SQLite workspace (``--data-dir``) as the macOS native app and CLI.
All scientific calculations run deterministically and offline with ``validation: "untested"``
and SHA-256 provenance preserved.

Domain tool implementations are cleanly modularized into:
- ``mcp_registry`` (shared registration & project helpers)
- ``mcp_core_tools`` (core sequence, primer, cloning, specificity & assay handlers)
- ``mcp_omics_tools`` (acquired assays, sequencing verification & omics workflows)
- ``mcp_design_tools`` (extended molecular design, cloning & wet-lab calculators)
- ``mcp_workspace_tools`` (workspace curation, search, backups, pipelines & experiment plans)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, BinaryIO

from pydantic import ValidationError

from . import __version__, mcp_resources, thermo
from . import design_studio as studio
from .mcp_core_tools import register_core_tools
from .mcp_design_tools import register_design_tools
from .mcp_omics_tools import register_omics_tools
from .mcp_registry import (
    CORE_TOOL_HANDLERS,
    EXTRA_TOOL_BUILDERS,
    EXTRA_TOOL_HANDLERS,
    ensure_validation_tag,
    register_tool,
    validate_input_envelope,
)
from .mcp_schemas import core_tool_definitions
from .mcp_workspace_tools import register_workspace_tools
from .storage import ApiError, Store

__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "SERVER_INSTRUCTIONS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "MCPServer",
    "register_tool",
    "serve_stdio",
]

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
SERVER_INSTRUCTIONS = (
    "OpenMolLab local deterministic molecular biology MCP server. "
    "Runs 100% offline against the shared local SQLite workspace used by the OpenMolLab macOS app. "
    "All computational design and specificity outputs are predictions (validation='untested') "
    "and do not constitute experimental validation."
)


class MCPServer:
    """In-process JSON-RPC 2.0 MCP server bound to a single local OpenMolLab workspace."""

    def __init__(self, data_dir: Path):
        self.root = Path(data_dir).expanduser().resolve()
        self.store = Store(self.root)
        self.initialized = False
        self._input_schemas = {tool["name"]: tool["inputSchema"] for tool in self.list_tools()}

    def init_store(self) -> Store:
        self.store.initialize()
        return self.store

    _init_store = init_store

    def list_tools(self) -> list[dict[str, Any]]:
        tools = core_tool_definitions()
        for extra_builder in EXTRA_TOOL_BUILDERS:
            tools.extend(extra_builder())
        return tools

    def call_tool(self, name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
        args = arguments if arguments is not None else {}
        if not isinstance(args, dict):
            raise ApiError(422, "INVALID_ARGUMENTS", "Tool arguments must be a JSON object")
        if name in self._input_schemas:
            validate_input_envelope(args, self._input_schemas[name])
        if name in EXTRA_TOOL_HANDLERS:
            return ensure_validation_tag(EXTRA_TOOL_HANDLERS[name](self, args))
        if name in CORE_TOOL_HANDLERS:
            return CORE_TOOL_HANDLERS[name](self, args)
        raise ApiError(404, "UNKNOWN_TOOL", f"Unknown MCP tool: {name}")

    def handle_message(self, msg: Any) -> dict[str, Any] | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return {
                "jsonrpc": "2.0",
                "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid JSON-RPC 2.0 request"},
            }
        method = msg.get("method")
        has_id = "id" in msg
        req_id = msg.get("id")
        params = msg.get("params", {})

        if not isinstance(method, str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Missing method"}}

        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
            chosen_ver = client_ver if client_ver in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": chosen_ver,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": "openmollab", "version": __version__},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.list_tools()}}

        if method == "resources/list":
            try:
                if not isinstance(params, dict):
                    raise ApiError(422, "INVALID_ARGUMENTS", "resources/list expects a JSON object.")
                page = mcp_resources.list_resources_page(self.init_store(), params.get("cursor"))
                return {"jsonrpc": "2.0", "id": req_id, "result": page}
            except ApiError as exc:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"{exc.code}: {exc.message}"}}

        if method == "resources/templates/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"resourceTemplates": list(mcp_resources.RESOURCE_TEMPLATES)},
            }

        if method == "resources/read":
            if not isinstance(params, dict) or not isinstance(params.get("uri"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "resources/read requires a string uri"}}
            uri = params["uri"]
            try:
                data = mcp_resources.read_resource(self.init_store(), uri)
                text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]},
                }
            except ApiError as exc:
                code = -32002 if exc.status == 404 else -32602
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": f"{exc.code}: {exc.message}"}}

        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": mcp_resources.list_prompts()}}

        if method == "prompts/get":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "prompts/get requires a prompt name"}}
            try:
                prompt_res = mcp_resources.get_prompt(params["name"], params.get("arguments"))
                return {"jsonrpc": "2.0", "id": req_id, "result": prompt_res}
            except ApiError as exc:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"{exc.code}: {exc.message}"}}

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "tools/call requires a tool name"}}
            tool_name = params["name"]
            tool_args = params.get("arguments")
            try:
                outcome = self.call_tool(tool_name, tool_args)
                text = json.dumps(outcome, ensure_ascii=False, indent=2, allow_nan=False)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": text}],
                        "structuredContent": outcome,
                        "isError": False,
                    },
                }
            except ApiError as exc:
                err_obj = {"error": {"code": exc.code, "message": exc.message, "details": exc.details}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except thermo.OptionalEngineUnavailableError as exc:
                err_obj = {"error": {"code": exc.code, "message": str(exc), "details": exc.details}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except ValidationError as exc:
                err_obj = {
                    "error": {
                        "code": "INVALID_PARAMETERS",
                        "message": "Input failed validation",
                        "details": {"fields": [{"location": list(e["loc"]), "message": e["msg"]} for e in exc.errors()[:12]]},
                    }
                }
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }
            except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
                err_obj = {"error": {"code": "TOOL_EXECUTION_ERROR", "message": str(exc)}}
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps(err_obj, ensure_ascii=False)}], "isError": True},
                }

        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _register_all_tools() -> None:
    """Register core and domain MCP tools across omics, design, and workspace domains."""
    register_core_tools(
        direct_design_model=studio.DirectDesignInput,
        direct_pcr_model=studio.DirectPCRInput,
    )
    register_omics_tools()
    register_design_tools()
    register_workspace_tools()


_register_all_tools()


def _read_framed_message(stream: BinaryIO) -> tuple[bytes | None, bool]:
    """Read one JSON-RPC message; supports both MCP newline-delimited JSON and Content-Length framing."""
    while True:
        line = stream.readline()
        if not line:
            return None, False
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stream.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            return body, True
        return stripped, False


def _write_framed_message(stream: BinaryIO, payload: dict[str, Any], use_content_length: bool) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if use_content_length:
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve_stdio(data_dir: Path, *, stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> None:
    """Run the OpenMolLab MCP server loop on stdin/stdout until EOF."""
    in_stream = stdin if stdin is not None else sys.stdin.buffer
    out_stream = stdout if stdout is not None else sys.stdout.buffer
    server = MCPServer(data_dir)
    while True:
        raw, content_length_mode = _read_framed_message(in_stream)
        if raw is None:
            break
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _write_framed_message(
                out_stream,
                {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}},
                content_length_mode,
            )
            continue
        response = server.handle_message(message)
        if response is not None:
            _write_framed_message(out_stream, response, content_length_mode)
