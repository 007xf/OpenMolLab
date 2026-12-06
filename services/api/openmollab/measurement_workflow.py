"""Local dPCR and gel-image commands over the shared evidence archive."""
import argparse
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .conversion_cli import write_new
from .local_cli import read_bounded
from .storage import Store, load_strict_json

COMMANDS = {"dpcr", "gel-image", "measurement-evidence"}
MeasurementKind = Literal["dpcr", "gel"]


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_file: str = Field(min_length=1)
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    label: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")
    instrument: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")


class PartitionRequest(AnalysisRequest):
    experiment: str | None = Field(default=None, min_length=1, max_length=100)
    run: str | None = Field(default=None, min_length=1, max_length=100)
    assay: str | None = Field(default=None, min_length=1, max_length=100)


class GelRequest(AnalysisRequest):
    options: dict[str, Any] = Field(default_factory=dict)


class ReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=128)
    run_id: str = Field(min_length=1, max_length=128)
    output_input_path: str | None = Field(default=None, min_length=1)
    output_report_dir: str | None = Field(default=None, min_length=1)
    summary_only: bool = Field(default=False, strict=True, description="Omit RNA count table rows from this response.")


def run(store: Store, kind: MeasurementKind, request: PartitionRequest | GelRequest) -> dict:
    from . import evidence_runs

    source = Path(request.input_file)
    raw = read_bounded(source, evidence_runs.INPUT_LIMITS[kind])
    if isinstance(request, PartitionRequest):
        options = request.model_dump(include={"experiment", "run", "assay"}, exclude_none=True)
    else:
        options = request.options
    if request.project_id is None:
        analysis, _, _, _ = evidence_runs.parse_measurement(kind, raw, options)
        return analysis
    store.initialize()
    record = evidence_runs.archive_file(
        store, request.project_id, kind, raw, source.name, request.label, None, request.instrument,
        analysis_options=options,
    )
    data = json.loads(store.get_blob(record["result_sha256"]))
    return {"archive": record, "analysis": data["analysis"]}


def read(store: Store, request: ReadRequest) -> dict:
    from . import evidence_runs

    store.initialize()
    with store.tx() as db:
        record = evidence_runs.require_evidence(db, request.project_id, request.run_id)
    result = json.loads(store.get_blob(record["result_sha256"]))
    if request.output_input_path is not None:
        write_new(request.output_input_path, store.get_blob(record["input_sha256"]))
    response = {"archive": record, "result": result}
    if request.output_report_dir is not None:
        from . import omics_workflow

        provenance = record["provenance"]
        attachment = store.blob_path(provenance["source_sha256"]) if record["kind"] in {"rna_seq", "single_cell_umi"} else None
        bam = attachment if record["kind"] == "rna_seq" else None
        matrix = attachment if record["kind"] == "single_cell_umi" else None
        index = store.get_blob(provenance["bam_index"]["sha256"]) if bam is not None and provenance.get("bam_index") else None
        droplets = store.blob_path(provenance["droplet_analysis"]["sha256"]) if matrix is not None and provenance.get("droplet_analysis") else None
        response["exports"] = omics_workflow.export_report(Path(request.output_report_dir), record["kind"], result["analysis"],
                                                          bam=bam, index=index, matrix=matrix, droplets=droplets)
    if request.summary_only and record["kind"] in evidence_runs.RNA_TABLE_KINDS:
        from .omics_workflow import rna_summary

        response["result"] = {**result, "analysis": rna_summary(result["analysis"])}
    return response


def add_commands(sub: argparse._SubParsersAction) -> None:
    for command, help_text in (
        ("dpcr", "Quantify preclassified digital PCR partitions in a local RDML file."),
        ("gel-image", "Detect lanes and bands in a local gel image and optionally size them against a ladder."),
    ):
        p = sub.add_parser(command, help=help_text)
        p.add_argument("input_file")
        p.add_argument("--project-id", help="Existing project in which to archive the original and result.")
        p.add_argument("--label", default="")
        p.add_argument("--instrument", default="")
        if command == "dpcr":
            for selector in ("experiment", "run", "assay"):
                p.add_argument("--" + selector)
        else:
            p.add_argument("--options", type=Path, help="JSON ROI, lane, image, or ladder settings.")
    p = sub.add_parser("measurement-evidence", help="Read archived evidence or export its unmodified input.")
    p.add_argument("project_id")
    p.add_argument("run_id")
    p.add_argument("--export-input", dest="output_input_path", help="Write the archived input bytes to a new file.")
    p.add_argument("--export-report", dest="output_report_dir", help="Re-export frozen FASTQ, RNA-seq or single-cell analysis files.")
    p.add_argument("--summary-only", action="store_true", help="Omit RNA count table rows from the response.")


def launch(root: Path, args: argparse.Namespace) -> dict:
    values = vars(args).copy()
    command = values.pop("command")
    values.pop("data_dir")
    store = Store(root)
    if command == "measurement-evidence":
        return read(store, ReadRequest.model_validate(values))
    if command == "dpcr":
        return run(store, "dpcr", PartitionRequest.model_validate(values))
    path = values["options"]
    values["options"] = {} if path is None else load_strict_json(read_bounded(path, 64 * 1024))
    return run(store, "gel", GelRequest.model_validate(values))
