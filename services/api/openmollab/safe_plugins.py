"""Opt-in, declarative measured-data table extensions; no third-party code is loaded."""

from __future__ import annotations

import json
import statistics
import sys

MAX_REQUEST_BYTES = 512 * 1024
MAX_RESULT_BYTES = 640 * 1024
MAX_ROWS = 2048
MAX_COLUMNS = 32
MAX_STEPS = 16
SCHEMA = "openmollab.table-plugin/v1"


def canonical_text(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":"))


def describe_columns(columns, steps):
    """Check every column reference upfront, including those on empty tables."""
    columns = list(columns)
    for step in steps:
        op = step["op"]
        if op == "select":
            selected = step["columns"]
            if len(set(selected)) != len(selected) or not set(selected) <= set(columns):
                raise ValueError("Select requires distinct existing columns.")
            columns = selected[:]
        elif op == "rename":
            old, new = step["column"], step["name"]
            if old not in columns or (old != new and new in columns):
                raise ValueError("Rename must target an existing column and a unique output name.")
            columns[columns.index(old)] = new
        elif op in {"filter", "sort", "summarize"}:
            if step["column"] not in columns:
                raise ValueError("The operation refers to a missing column.")
            if op == "summarize":
                group = step.get("group_by")
                if group is not None and (group not in columns or group == step["column"]):
                    raise ValueError("Summarize requires an existing, separate group column.")
                columns = (["group"] if group is not None else []) + [
                    "count", "missing", "mean", "min", "max"
                ]
        else:
            raise ValueError("Unknown operation.")
    return columns


def is_number(value):
    return type(value) in {int, float}


def compare_cell(item, cmp, value):
    same_type = (type(item) is type(value)) or (is_number(item) and is_number(value))
    if cmp == "eq":
        return same_type and item == value
    if cmp == "ne":
        return not same_type or item != value
    # Comparisons are deliberately numeric-only. No regex or expression evaluation.
    if not (is_number(item) and is_number(value)):
        return False
    return {"lt": item < value, "le": item <= value,
            "gt": item > value, "ge": item >= value}[cmp]


def summary_value(values):
    numeric = [value for value in values if value is not None]
    if any(not is_number(value) for value in numeric):
        raise ValueError("Summarize accepts numbers and null only.")
    if not numeric:
        return [0, len(values), None, None, None]
    return [len(numeric), len(values) - len(numeric), statistics.fmean(numeric), min(numeric), max(numeric)]


def transform(table, steps):
    columns = table["columns"][:]
    rows = table["rows"]
    expected = describe_columns(columns, steps)
    for step in steps:
        op = step["op"]
        if op == "select":
            indices = [columns.index(name) for name in step["columns"]]
            rows = [[row[i] for i in indices] for row in rows]
            columns = step["columns"][:]
            continue
        idx = columns.index(step["column"])
        if op == "rename":
            columns[idx] = step["name"]
        elif op == "filter":
            rows = [row for row in rows if compare_cell(row[idx], step["comparison"], step["value"])]
        elif op == "sort":
            def sort_key(row, col=idx):
                value = row[col]
                # Fixed category order with stable ties; null always sorts last.
                return (0 if type(value) is bool else 1 if is_number(value) else 2, value)
            known = [row for row in rows if row[idx] is not None]
            missing = [row for row in rows if row[idx] is None]
            rows = sorted(known, key=sort_key, reverse=step["descending"]) + missing
        elif op == "summarize":
            group = step.get("group_by")
            stats = ["count", "missing", "mean", "min", "max"]
            if group is None:
                rows = [summary_value([row[idx] for row in rows])]
                columns = stats
            else:
                group_idx = columns.index(group)
                buckets: dict[str, tuple[object, list[object]]] = {}
                for row in rows:
                    key = row[group_idx]
                    tag = canonical_text(key)  # Separate true, 1, "1", and null.
                    if tag not in buckets:
                        buckets[tag] = (key, [])
                    buckets[tag][1].append(row[idx])
                rows = [[key, *summary_value(values)] for key, values in buckets.values()]
                columns = ["group", *stats]
    if columns != expected:
        raise ValueError("Worker and manifest schema disagree.")
    return {"columns": columns, "rows": rows}


def worker_main():
    try:
        packet = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(packet) > MAX_REQUEST_BYTES:
            raise ValueError("Worker input exceeded its limit.")
        value = json.loads(packet)
        result = transform(value["table"], value["manifest"]["steps"])
        response = canonical_text({"result": result})
        if len(response) > MAX_RESULT_BYTES:
            raise ValueError("Output exceeded 640 KiB.")
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        response = canonical_text({"problem": str(exc)[:180]})
    sys.stdout.write(response)


# Running this exact, packaged source file in isolated Python mode loads only stdlib.
# The API process does schema checking and starts it with a clean environment/workdir.
if __name__ == "__main__":
    worker_main()
else:
    import hashlib
    import hmac
    import threading
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from typing import Annotated, Literal

    from fastapi import APIRouter, Request
    from pydantic import (
        BaseModel,
        ConfigDict,
        Field,
        StringConstraints,
        ValidationError,
        model_validator,
    )
    from starlette.concurrency import run_in_threadpool

    from .processes import execute
    from .storage import ApiError, load_strict_json

    router = APIRouter(prefix="/safe-plugins", tags=["Isolated table plugins"])
    Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                            pattern=r"^[^\x00-\x1f\x7f]+$")]
    Text = Annotated[str, StringConstraints(max_length=1024, pattern=r"^[^\x00-\x1f\x7f]*$")]
    Number = (Annotated[int, Field(ge=-10**12, le=10**12)]
              | Annotated[float, Field(ge=-10**12, le=10**12, allow_inf_nan=False)])
    Cell = bool | Number | Text | None
    Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    MAX_CONCURRENT = 2
    RUN_TIMEOUT = 3
    worker_slots = threading.BoundedSemaphore(MAX_CONCURRENT)

    class StrictModel(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    class Select(StrictModel):
        op: Literal["select"]
        columns: list[Name] = Field(min_length=1, max_length=MAX_COLUMNS)

    class Rename(StrictModel):
        op: Literal["rename"]
        column: Name
        name: Name

    class Filter(StrictModel):
        op: Literal["filter"]
        column: Name
        comparison: Literal["eq", "ne", "lt", "le", "gt", "ge"]
        value: Cell

        @model_validator(mode="after")
        def numeric_operators(self):
            if self.comparison not in {"eq", "ne"} and not is_number(self.value):
                raise ValueError("Ordered comparison needs a numeric threshold.")
            return self

    class Sort(StrictModel):
        op: Literal["sort"]
        column: Name
        descending: bool = False

    class Summarize(StrictModel):
        op: Literal["summarize"]
        column: Name
        group_by: Name | None = None

    Step = Annotated[Select | Rename | Filter | Sort | Summarize, Field(discriminator="op")]

    class Manifest(StrictModel):
        schema_id: Literal["openmollab.table-plugin/v1"] = Field(alias="schema")
        name: Name
        steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)

    class Table(StrictModel):
        columns: list[Name] = Field(min_length=1, max_length=MAX_COLUMNS)
        rows: list[Annotated[list[Cell], Field(min_length=1, max_length=MAX_COLUMNS)]] = Field(max_length=MAX_ROWS)

        @model_validator(mode="after")
        def width_and_names(self):
            if len(set(self.columns)) != len(self.columns):
                raise ValueError("Column names must be distinct.")
            if any(len(row) != len(self.columns) for row in self.rows):
                raise ValueError("Each row must match the declared column count.")
            return self

    class PreviewInput(StrictModel):
        manifest: Manifest
        table: Table

    class RunInput(PreviewInput):
        confirmation_sha256: Digest

    async def plugin_input(request, model):
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "PLUGIN_JSON_REQUIRED", "Send an application/json manifest and table.")
        data = await request.body()
        if len(data) > MAX_REQUEST_BYTES:
            raise ApiError(413, "PLUGIN_INPUT_LIMIT", "Plugin package exceeds 512 KiB.")
        try:
            value = load_strict_json(data.decode("utf-8"))
            # Reject unpaired escaped surrogates before previewing any text or producing a JSON response.
            json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return model.model_validate(value)
        except ValidationError as exc:
            # Return field paths and validators only, never cell values.
            raise ApiError(422, "PLUGIN_INVALID", "Invalid plugin manifest or table.",
                           {"fields": [{"location": list(e["loc"]), "type": e["type"]}
                                       for e in exc.errors(include_input=False, include_context=False)[:10]]}) from None
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ApiError(422, "PLUGIN_INVALID", "Invalid JSON manifest or table.") from None

    def describe(value):
        packet = value.model_dump(by_alias=True, exclude={"confirmation_sha256"})
        try:
            body = canonical_text(packet)
            output_columns = describe_columns(packet["table"]["columns"], packet["manifest"]["steps"])
        except (ValueError, UnicodeError):
            raise ApiError(422, "PLUGIN_INVALID_COLUMNS", "Operation references missing or duplicate columns.") from None
        if len(body) > MAX_REQUEST_BYTES:
            raise ApiError(413, "PLUGIN_INPUT_LIMIT", "Canonical plugin package exceeds 512 KiB.")
        digest = hashlib.sha256(body.encode("ascii")).hexdigest()
        return body, {
            "plugin_name": value.manifest.name,
            "input_rows": len(value.table.rows),
            "input_columns": value.table.columns,
            "output_columns": output_columns,
            "operations": [step.op for step in value.manifest.steps],
            "confirmation_sha256": digest,
            "effect": "read_only_selected_table",
        }

    def run_worker(body):
        if not worker_slots.acquire(blocking=False):
            raise ApiError(429, "PLUGIN_BUSY", "Table workers are busy; try again shortly.")
        try:
            with TemporaryDirectory(prefix="openmollab-table-worker-") as directory:
                encoded = execute([sys.executable, "-I", "-B", str(Path(__file__).resolve())], body,
                                  timeout=RUN_TIMEOUT, limit=MAX_RESULT_BYTES, cwd=directory,
                                  env={"HOME": directory, "TMPDIR": directory, "LC_ALL": "C"},
                                  group=True, combine=False)
            result = json.loads(encoded)
            if "problem" in result:
                raise ApiError(422, "PLUGIN_DATA_MISMATCH", "Table values or result size do not match this operation.")
            table = Table.model_validate(result["result"])
            return table.model_dump()
        except (ValueError, KeyError, TypeError):
            raise ApiError(502, "PLUGIN_WORKER_INVALID", "Table worker returned an invalid result.") from None
        finally:
            worker_slots.release()

    @router.get("/capabilities")
    def capabilities():
        return {"schema": SCHEMA, "operations": ["select", "rename", "filter", "sort", "summarize"],
                "execution": "trusted_local_worker", "executes_third_party_code": False,
                "manifest_file_access": False, "manifest_network_access": False, "database_write": False,
                "is_os_permission_sandbox": False,
                "limits": {"request_bytes": MAX_REQUEST_BYTES, "result_bytes": MAX_RESULT_BYTES,
                           "rows": MAX_ROWS, "columns": MAX_COLUMNS, "steps": MAX_STEPS,
                           "workers": MAX_CONCURRENT, "deadline_seconds": RUN_TIMEOUT}}

    @router.post("/preview")
    async def preview(request: Request):
        value = await plugin_input(request, PreviewInput)
        _, metadata = describe(value)
        return metadata

    @router.post("/run")
    async def run(request: Request):
        value = await plugin_input(request, RunInput)
        body, metadata = describe(value)
        if not hmac.compare_digest(value.confirmation_sha256, metadata["confirmation_sha256"]):
            raise ApiError(409, "PLUGIN_CONFIRMATION_MISMATCH", "Preview and approve these exact inputs first.")
        table = await run_in_threadpool(run_worker, body)
        return {"plugin_name": metadata["plugin_name"], "input_rows": metadata["input_rows"],
                "output_rows": len(table["rows"]), "confirmation_sha256": metadata["confirmation_sha256"],
                **table}
