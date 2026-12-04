"""Run or recover an ELISA measurement through the local project archive."""
import base64
import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import elisa, evidence_runs
from .local_cli import read_bounded
from .storage import ApiError


class AnalysisOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_file: str = Field(min_length=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


class ReadOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    run_id: str = Field(min_length=1, max_length=128)
    include_input: StrictBool = False


def read_archive(store, options: ReadOptions):
    with store.tx() as db:
        record = evidence_runs.require_evidence(db, options.project_id, options.run_id)
    if record["kind"] != "elisa":
        raise ApiError(422, "NOT_ELISA_EVIDENCE", "The selected measurement is not an ELISA run.")
    result = {"archive": record, "result": json.loads(store.get_blob(record["result_sha256"]))}
    if options.include_input:
        result["input_base64"] = base64.b64encode(store.get_blob(record["input_sha256"])).decode("ascii")
    return result


def run(store, options: AnalysisOptions):
    path = Path(options.input_file)
    raw = read_bounded(path, elisa.MAX_BYTES)
    if options.project_id is None:
        return elisa.analyze(raw)
    store.initialize()
    record = evidence_runs.archive_file(store, options.project_id, "elisa", raw, path.name, options.label, None, options.instrument)
    return {"archive": record, "analysis": json.loads(store.get_blob(record["result_sha256"]))["analysis"]}
