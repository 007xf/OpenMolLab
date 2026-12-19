"""Explicit bibliography I/O shared by the desktop reader and the CLI."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, TextIO

from . import literature


def _ris(page: dict[str, Any]) -> str:
    """One citation per block. Never treat line breaks inside data as RIS tags."""
    blocks = []
    for row in page["records"]:
        fields = [("TI", row["title"]), *(("AU", author) for author in row["authors"])]
        fields.extend([("PY", row["year"]), ("T2", row["venue"]), ("DO", row["doi"]), ("UR", row["url"])])
        lines = [f"{tag}  - {' '.join(value.split())}" for tag, value in fields if value]
        blocks.append("\n".join(["TY  - GEN", *lines, "ER  - "]))
    return "\n\n".join(blocks)


def run_literature(args: argparse.Namespace, stdin: TextIO) -> str:
    if args.query_stdin and args.query is not None:
        raise ValueError("Provide a query argument or --query-stdin, not both")
    if not 1 <= args.limit <= literature.MAX_PAGE or args.offset < 0:
        raise ValueError("Use a limit from 1 to 50 and a non-negative offset")
    if args.online and (args.input or args.offset):
        raise ValueError("Online search cannot be combined with local files or an offset")
    if not args.online and (args.provider or not args.input or len(args.input) > 8):
        raise ValueError("Choose 1 to 8 --input files for offline search or use --online with a public provider")
    raw_query = stdin.read(203) if args.query_stdin else (args.query or "")
    if len(raw_query.rstrip("\r\n")) > 200 or len(raw_query) > 202:
        raise ValueError("Query exceeds 200 characters")
    query = raw_query.strip()
    if len(query) > 200 or "\x00" in query or (args.online and not query):
        raise ValueError("Provide a valid keyword of up to 200 characters")
    if args.online:
        page = literature.search_online(query, provider=args.provider or "both", limit=args.limit)
    else:
        rows: list[dict[str, Any]] = []
        for path in args.input:
            rows.extend(literature.load_references(path))
            if len(rows) > literature.MAX_ROWS:
                raise ValueError("Too many references across input files")
        page = literature.find_references(rows, query=query, limit=args.limit, offset=args.offset)
    if args.format == "ris":
        for warning in page["warnings"]:
            print(warning, file=sys.stderr)
        return _ris(page)
    return json.dumps(page, ensure_ascii=False, indent=2)
