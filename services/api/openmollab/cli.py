import argparse
import json
import os
import secrets
import select
import signal
import socket
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import __version__
from .storage import ApiError, Store


def _parent_is_alive(parent_pid: int) -> bool:
    if parent_pid <= 1:
        return False
    if os.getppid() == 1:
        return False
    try:
        os.kill(parent_pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _start_parent_watchdog(
    server: Any,
    *,
    parent_pid: int | None,
    watch_stdin: bool,
) -> threading.Event | None:
    """Exit the sidecar promptly if its parent GUI app dies (even via SIGKILL/force-quit)."""
    if not watch_stdin and parent_pid is None:
        return None
    stop_event = threading.Event()
    stdin_fd: int | None = None
    if watch_stdin:
        try:
            stdin_fd = sys.stdin.fileno()
        except (OSError, ValueError):
            stdin_fd = None

    def _trigger_shutdown() -> None:
        # The server observes this flag during startup and in its main loop.
        # Sending a signal here could terminate it before its handlers are active.
        server.should_exit = True
        # Failsafe if Uvicorn stalls before releasing locks
        deadline = time.monotonic() + 3.0
        while not stop_event.is_set() and time.monotonic() < deadline:
            stop_event.wait(0.1)
        if not stop_event.is_set():
            os._exit(0)

    def _monitor() -> None:
        while not stop_event.is_set():
            if parent_pid is not None and not _parent_is_alive(parent_pid):
                _trigger_shutdown()
                return
            if stdin_fd is not None:
                try:
                    readable, _, errored = select.select([stdin_fd], [], [stdin_fd], 0.25)
                    if errored:
                        _trigger_shutdown()
                        return
                    if readable:
                        chunk = os.read(stdin_fd, 64)
                        if not chunk:  # EOF: parent closed write end or died (SIGKILL)
                            _trigger_shutdown()
                            return
                except OSError:
                    _trigger_shutdown()
                    return
            else:
                stop_event.wait(0.25)

    thread = threading.Thread(target=_monitor, name="openmollab-parent-watchdog", daemon=True)
    thread.start()
    return stop_event


def _build_ready_server(config: Any) -> Any:
    import uvicorn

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
            if self.started and not self.should_exit and sockets:
                print(f"OpenMolLab ready at http://127.0.0.1:{sockets[0].getsockname()[1]}", file=sys.stderr, flush=True)

    return ReadyServer(config)


def doctor(root):
    from . import crispr, engines, msa, references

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


def _needs_workflow_parsers(argv: list[str]) -> bool:
    """Keep help and unknown commands complete. Defer unrelated parsers on the documented short paths."""
    while argv and (argv[0] == "--data-dir" or argv[0].startswith("--data-dir=")):
        argv = argv[2:] if argv[0] == "--data-dir" else argv[1:]
    return not argv or argv[0] not in {
        "serve", "doctor", "migrate", "schema", "backup", "restore", "mcp", "tools", "literature",
    }


def main():
    parser = argparse.ArgumentParser(prog="openmollab")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("OPENMOLLAB_DATA_DIR", "~/.local/share/openmollab")))
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--origin", action="append", default=[])
    serve.add_argument("--parent-pid", type=int, default=None, help=argparse.SUPPRESS)
    serve.add_argument("--watch-stdin", action="store_true", help=argparse.SUPPRESS)
    for name in ("doctor", "migrate", "schema"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    for name in ("backup", "restore"):
        sub.add_parser(name).add_argument("path", type=Path)
    mcp_parser = sub.add_parser("mcp", help="Run the local offline MCP JSON-RPC 2.0 server over stdio.")
    mcp_parser.add_argument("--data-dir", dest="mcp_data_dir", type=Path, default=None,
                            help="Override workspace directory for the MCP server.")
    mcp_parser.add_argument("--compact", action="store_true", help="Expose only the offline documentation catalog.")
    mcp_parser.add_argument("--tooluniverse", type=Path, metavar="FILE", help="Add local ToolUniverse JSON to --compact, as metadata only.")
    mcp_parser.add_argument("--literature", type=Path, metavar="FILE", help="Allow offline lookup of this JSON bibliography in --compact.")
    citations = sub.add_parser("literature", help="Search local citations or explicitly query public bibliographic services.")
    citations.add_argument("query", nargs="?", help="Title, identifier, author or keyword.")
    citations.add_argument("--query-stdin", action="store_true", help="Read one UTF-8 query from stdin, instead of the command line.")
    citations.add_argument("--input", action="append", type=Path, metavar="FILE", help="Local JSON bibliography (repeat up to 8 times).")
    citations.add_argument("--online", action="store_true", help="Send only the query and search settings to the selected public indexes.")
    citations.add_argument("--provider", choices=("crossref", "europepmc", "both"), help="Online source (default: both).")
    citations.add_argument("--limit", type=int, default=20, help="Page size, 1 to 50.")
    citations.add_argument("--offset", type=int, default=0, help="Skip this many local results.")
    citations.add_argument("--format", choices=("json", "ris"), default="json", help="Print the current page in JSON or RIS format.")
    tools_parser = sub.add_parser("tools", help="Read the offline documentation catalog without accessing a workspace.")
    catalog_source = argparse.ArgumentParser(add_help=False)
    catalog_source.add_argument("--tooluniverse", type=Path, metavar="FILE", default=argparse.SUPPRESS,
                                help="Include a local ToolUniverse JSON file as metadata only.")
    tools_parser.add_argument("--tooluniverse", type=Path, metavar="FILE", help=argparse.SUPPRESS)
    tool_sub = tools_parser.add_subparsers(dest="catalog_command", required=True)
    for action, help_text in (("list", "Browse the index by category"), ("find", "Search names, labels and fields")):
        page = tool_sub.add_parser(action, parents=[catalog_source], help=help_text)
        if action == "find":
            page.add_argument("query")
        page.add_argument("--category", default="")
        page.add_argument("--limit", type=int, default=20)
        page.add_argument("--offset", type=int, default=0)
    tool_sub.add_parser("info", parents=[catalog_source], help="Inspect a tool signature").add_argument("name")
    tool_sub.add_parser("check", parents=[catalog_source], help="Verify the index without running tools")
    tool_sub.add_parser("export", parents=[catalog_source], help="Print the full, versioned offline index to stdout")
    tool_sub.add_parser("diff", parents=[catalog_source], help="Compare signatures against an export").add_argument("previous", type=Path)
    if _needs_workflow_parsers(sys.argv[1:]):
        from . import (
            conversion_cli,
            design_cli,
            local_cli,
            measurement_workflow,
            omics_workflow,
            terminal_workflow,
        )
        elisa_cmd = sub.add_parser("elisa", help="Fit an OD450 plate CSV and optionally archive the original and 4PL results.")
        elisa_cmd.add_argument("input_file", type=Path)
        elisa_cmd.add_argument("--project-id", help="Existing project for the immutable measurement archive.")
        elisa_cmd.add_argument("--label", default="")
        elisa_cmd.add_argument("--instrument", default="")
        local_cli.add_commands(sub)
        conversion_cli.add_commands(sub)
        measurement_workflow.add_commands(sub)
        omics_workflow.add_commands(sub)
        terminal_workflow.options(sub)
        design_cli.add_commands(sub)
    args = parser.parse_args()
    if args.command == "literature":
        from .literature_cli import run_literature

        try:
            print(run_literature(args, sys.stdin))
        except (OSError, TypeError, ValueError) as exc:
            message = "Unable to read bibliographic data" if isinstance(exc, OSError) else str(exc)
            print(json.dumps({"error": message}, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(1) from None
        return
    if args.command == "tools":
        from . import tool_catalog
        from .mcp_server import documentation_catalog

        try:
            rows = documentation_catalog(args.tooluniverse, verify=args.catalog_command == "check")
            if args.catalog_command == "check":
                info = tool_catalog.check_catalog(rows)
            elif args.catalog_command == "export":
                info = tool_catalog.export_catalog(rows, __version__)
            elif args.catalog_command == "diff":
                info = tool_catalog.compare_catalog(rows, args.previous)
            elif args.catalog_command == "info":
                info = tool_catalog.describe_tool(rows, args.name)
            else:
                info = tool_catalog.search_catalog(
                    rows, getattr(args, "query", ""), category=args.category, limit=args.limit, offset=args.offset,
                )
        except (TypeError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            raise SystemExit(1) from None
        print(json.dumps(info, ensure_ascii=False, indent=2))
        if args.catalog_command == "check" and not info["ok"]:
            raise SystemExit(1)
        return
    root = (getattr(args, "mcp_data_dir", None) or args.data_dir).expanduser()
    try:
        if args.command == "mcp":
            from .mcp_server import serve_stdio

            if (args.tooluniverse or args.literature) and not args.compact:
                raise ValueError("--tooluniverse and --literature are available only in --compact discovery mode")
            if args.compact:
                try:
                    serve_stdio(root, compact=True, external=args.tooluniverse, bibliography=args.literature)
                except TypeError as exc:
                    raise ValueError(str(exc)) from exc
            else:
                serve_stdio(root)
            return
        if args.command == "serve":
            import uvicorn
            from filelock import FileLock
            from filelock import Timeout as FileLockTimeout

            from .app import create_app

            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                lock_ctx = FileLock(str(root / ".launcher.lock"), timeout=0)
                with lock_ctx:
                    token = secrets.token_urlsafe(32)
                    path = root / "session-token"
                    endpoint = root / "session-endpoint.json"
                    tmp = root / (".session-" + secrets.token_hex(8))
                    watchdog_stop: threading.Event | None = None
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
                            server = _build_ready_server(config)
                            watchdog_stop = _start_parent_watchdog(
                                server,
                                parent_pid=args.parent_pid,
                                watch_stdin=args.watch_stdin,
                            )
                            server.run(sockets=[listener])
                    finally:
                        if watchdog_stop is not None:
                            watchdog_stop.set()
                        tmp.unlink(missing_ok=True)
                        path.unlink(missing_ok=True)
                        endpoint.unlink(missing_ok=True)
            except FileLockTimeout:
                print(
                    "OpenMolLab: WORKSPACE_LOCKED: Another OpenMolLab instance is already using this workspace.",
                    file=sys.stderr,
                    flush=True,
                )
                raise SystemExit(2) from None
            return
        if args.command == "doctor":
            result = doctor(root)
        elif args.command == "migrate":
            from filelock import FileLock

            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with FileLock(str(root / ".instance.lock"), timeout=0):
                Store(root).initialize()
            result = doctor(root)
        elif args.command == "schema":
            from .app import create_app

            result = create_app(root, "schema-only").openapi()
        elif args.command == "backup":
            from .backup import transfer

            result = transfer(root, args.path)
        elif args.command == "restore":
            from .backup import transfer

            result = transfer(args.path, root, restoring=True)
        elif args.command in {"surface", "call"}:
            result = local_cli.launch(root, args)
        elif args.command == "elisa":
            from . import elisa_workflow

            options = elisa_workflow.AnalysisOptions(input_file=str(args.input_file), project_id=args.project_id,
                                            label=args.label, instrument=args.instrument)
            result = elisa_workflow.run(Store(root), options)
        elif args.command == "workflow-contract":
            result = terminal_workflow.contract()
        elif args.command == "workflow":
            result = terminal_workflow.run(root, args)
        elif args.command in omics_workflow.COMMANDS:
            result = omics_workflow.launch(root, args)
        elif args.command in measurement_workflow.COMMANDS:
            result = measurement_workflow.launch(root, args)
            if args.command == "gel-image" and result.get("status") == "needs_review":
                print(json.dumps(result, ensure_ascii=False, indent=2))
                raise SystemExit(3)
        elif args.command in design_cli.COMMANDS:
            result = design_cli.launch(root, args)
        else:
            result = conversion_cli.launch(root, args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if args.command == "pipeline" and args.fail_on_blocked and (
                result.get("overall_status") == "failed"
                or result.get("execution_readiness") == "blocked_requires_action"
            ):
                raise SystemExit(4)
            if isinstance(result, dict) and result.get("status") in {
                "needs_mapping", "needs_conversion", "unsupported_input_type", "partial_analysis",
            }:
                raise SystemExit(3)
    except ApiError as exc:
        print(f"OpenMolLab: {exc.code}: {exc.message}", file=sys.stderr)
        raise SystemExit(1) from None
    except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyError) as exc:
        err_code = getattr(exc, "code", None)
        if type(exc).__name__ == "OptionalEngineUnavailableError" and isinstance(err_code, str):
            print(f"OpenMolLab: {err_code}: {exc}", file=sys.stderr)
        else:
            print(f"OpenMolLab: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
