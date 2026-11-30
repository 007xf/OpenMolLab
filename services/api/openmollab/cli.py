import argparse
import json
import os
import secrets
import signal
import socket
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from filelock import FileLock

from . import __version__, crispr, engines, local_cli, msa, references, thermo
from .app import create_app
from .backup import transfer
from .storage import ApiError, Store


class ReadyServer(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        # Return normally after graceful shutdown so the owner-only connection files
        # are removed under the launcher lock before Python exits.
        previous = {sig: signal.signal(sig, self.handle_exit) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            yield
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started and sockets:
            print(f"OpenMolLab ready at http://127.0.0.1:{sockets[0].getsockname()[1]}", file=sys.stderr, flush=True)


def doctor(root):
    store = Store(root)
    status = "uninitialized"
    schema = None
    if store.database.exists():
        with sqlite3.connect(store.database.as_uri() + "?mode=ro", uri=True) as db:
            schema = db.execute("PRAGMA user_version").fetchone()[0]
            status = "ready"
    return {"version": __version__, "workspace": status, "schema_version": schema,
            "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
            "engines": {**engines.capabilities(), "specificity": references.capability(store=store),
                        "msa": msa.capability(), "crispr_onnx": crispr.crispr_onnx_capability()}}


def main():
    parser = argparse.ArgumentParser(prog="openmollab")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("OPENMOLLAB_DATA_DIR", "~/.local/share/openmollab")))
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--origin", action="append", default=[])
    for name in ("doctor", "migrate", "schema"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    for name in ("backup", "restore"):
        sub.add_parser(name).add_argument("path", type=Path)
    mcp_parser = sub.add_parser("mcp", help="Run the local offline MCP JSON-RPC 2.0 server over stdio.")
    mcp_parser.add_argument("--data-dir", dest="mcp_data_dir", type=Path, default=None,
                            help="Override workspace directory for the MCP server.")
    from . import conversion_cli, design_cli, terminal_workflow
    local_cli.add_commands(sub)
    conversion_cli.add_commands(sub)
    terminal_workflow.options(sub)
    design_cli.add_commands(sub)
    args = parser.parse_args()
    root = (getattr(args, "mcp_data_dir", None) or args.data_dir).expanduser()
    try:
        if args.command == "mcp":
            from .mcp_server import serve_stdio
            serve_stdio(root)
            return
        if args.command == "serve":
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with FileLock(str(root / ".launcher.lock"), timeout=0):
                token = secrets.token_urlsafe(32)
                path = root / "session-token"
                endpoint = root / "session-endpoint.json"
                tmp = root / (".session-" + secrets.token_hex(8))
                try:
                    config = uvicorn.Config(create_app(root, token, origins=tuple(args.origin)), host="127.0.0.1",
                                            port=args.port, access_log=False, server_header=False)
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        listener.bind(("127.0.0.1", args.port))
                        for dest, value in ((path, token + "\n"),
                                            (endpoint, json.dumps({"port": listener.getsockname()[1]}) + "\n")):
                            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
                                handle.write(value)
                            tmp.replace(dest)
                        ReadyServer(config).run(sockets=[listener])
                finally:
                    tmp.unlink(missing_ok=True)
                    path.unlink(missing_ok=True)
                    endpoint.unlink(missing_ok=True)
            return
        if args.command == "doctor":
            result = doctor(root)
        elif args.command == "migrate":
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with FileLock(str(root / ".instance.lock"), timeout=0):
                Store(root).initialize()
            result = doctor(root)
        elif args.command == "schema":
            result = create_app(root, "schema-only").openapi()
        elif args.command == "backup":
            result = transfer(root, args.path)
        elif args.command == "restore":
            result = transfer(args.path, root, restoring=True)
        elif args.command in {"surface", "call"}:
            result = local_cli.launch(root, args)
        elif args.command == "workflow-contract":
            result = terminal_workflow.contract()
        elif args.command == "workflow":
            result = terminal_workflow.run(root, args)
        elif args.command in design_cli.COMMANDS:
            result = design_cli.launch(root, args)
        else:
            result = conversion_cli.launch(root, args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if isinstance(result, dict) and result.get("status") in {
                "needs_mapping", "needs_conversion", "unsupported_input_type",
            }:
                raise SystemExit(3)
    except ApiError as exc:
        print(f"OpenMolLab: {exc.code}: {exc.message}", file=sys.stderr)
        raise SystemExit(1) from None
    except thermo.OptionalEngineUnavailableError as exc:
        print(f"OpenMolLab: {exc.code}: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
    except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyError) as exc:
        print(f"OpenMolLab: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
