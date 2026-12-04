"""Validate compatible RNA quantification reports and merge unnormalized counts."""
import math
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .storage import ApiError, load_strict_json, read_bounded, sha256

VERSION = "rna_count_merge_v1"
MAX_SAMPLES = 128
MAX_MATRIX_VALUES = 2_000_000
MAX_REPORT_BYTES = 96 * 1024 * 1024
HASH = re.compile(r"[0-9a-f]{64}")


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sample_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
    report_file: str = Field(min_length=1, max_length=4096, pattern=r"^[^\x00-\x1f\x7f]+$")


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    samples: list[Sample] = Field(min_length=2, max_length=MAX_SAMPLES)


def invalid(message: str) -> ApiError:
    return ApiError(422, "INVALID_RNA_COUNT_MERGE", message)


def _text(value: object) -> str:
    if not isinstance(value, str) or not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise TypeError
    return value


def _digest(value: object) -> str:
    if not isinstance(value, str) or not HASH.fullmatch(value):
        raise ValueError
    return value


def _number(value: object, *, integer: bool = False) -> int | float:
    if type(value) is int and 0 <= value <= 2**53 - 1:
        return value
    if not integer and type(value) is float and math.isfinite(value) and 0 <= value <= 2**53 - 1:
        return value
    raise ValueError


def _rows(rows: object, name: str, labels: tuple[str, ...], count: str, *,
          integer: bool = False) -> dict[str, tuple[dict, int | float, int | float | None]]:
    if not isinstance(rows, list) or not rows or len(rows) > MAX_MATRIX_VALUES:
        raise ValueError
    result = {}
    for row in rows:
        ident = _text(row[name])
        if ident in result:
            raise ValueError
        meta: dict = {name: ident}
        for label in labels:
            value = row[label]
            meta[label] = None if integer and label == "gene_name" and value is None else _text(value)
        length = None
        if name == "transcript_id":
            meta["transcript_length"] = _number(row["transcript_length"], integer=True)
            length = _number(row["effective_length"])
            if not 0 < length <= meta["transcript_length"]:
                raise ValueError
        result[ident] = (meta, _number(row[count], integer=integer), length)
    return result


def _parse(raw: bytes, sample: str) -> tuple[dict, dict, dict]:
    try:
        report = load_strict_json(raw)
        if not isinstance(report, dict):
            raise TypeError
        # Accept the per-run export and the immutable evidence JSON envelope.
        if report.get("schema_version") == 1:
            report = report["analysis"]
        version = report["analysis_version"]
        options = report["analysis_options"]
        if not isinstance(options, dict):
            raise TypeError
        # Fragment length can legitimately vary among declared samples.
        common = {key: value for key, value in options.items() if key != "mean_fragment_length"}
        if version == "rna_transcript_quant_v1":
            if report["status"] != "transcript_quant_complete":
                raise invalid(f"Sample {sample} requires completed transcript quantification before counts can be merged.")
            family = "transcript_quantification"
            reference = {key: _digest(report["reference"][key]) for key in ("transcriptome_sha256", "transcript_map_sha256")}
            genes = _rows(report["genes"], "gene_id", ("gene_name",), "estimated_fragments")
            transcripts = _rows(report["transcripts"], "transcript_id", ("gene_id", "gene_name"), "estimated_fragments")
            grouped: dict[str, list] = {}
            for meta, count, _ in transcripts.values():
                gene = meta["gene_id"]
                if genes[gene][0]["gene_name"] != meta["gene_name"]:
                    raise ValueError
                grouped.setdefault(gene, []).append(count)
            if genes.keys() != grouped.keys() or any(
                not math.isclose(math.fsum(values), genes[gene][1], rel_tol=1e-8, abs_tol=1e-6)
                for gene, values in grouped.items()
            ):
                raise ValueError
        elif version in {"rna_seq_v1", "rna_seq_v2", "rna_seq_v3"}:
            if report["status"] != "rna_seq_complete":
                raise ValueError
            family = "genomic_gene_counts"
            ref = {item["role"]: _digest(item["sha256"]) for item in report["sources"]}
            reference = {key: ref[key] for key in ("reference", "annotation")}
            genes = _rows(report["gene_counts"], "gene_id", ("gene_name", "contig", "strand"), "fragment_count", integer=True)
            transcripts = {}
        else:
            raise ValueError
        identity = {"source_kind": family, "analysis_version": version, "reference": reference,
                    "layout": _text(report["layout"]), "counting_options": common, "engine": report.get("engine")}
        return identity, genes, transcripts
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise invalid(f"Sample {sample} is not a consistent OpenMolLab RNA count or transcript quantification report.") from exc


def manifest_for(analysis: dict) -> dict:
    return {"schema": "openmollab.rna-count-merge-source/v1", "samples": analysis["samples"],
            "compatibility": analysis["compatibility"]}


def analyze(path: Path) -> dict:
    try:
        request = Manifest.model_validate(load_strict_json(read_bounded(path, 1024 * 1024)))
    except (ValueError, ValidationError) as exc:
        raise invalid("Supply a JSON samples list with 2–128 unique sample IDs and local report_file paths.") from exc
    ids = [sample.sample_id for sample in request.samples]
    if len(set(ids)) != len(ids):
        raise invalid("Sample IDs must be unique within the merge.")
    if set(ids) & {"gene_id", "transcript_id"}:
        raise invalid("Sample IDs must differ from the feature column names gene_id and transcript_id.")
    compatibility = None
    samples = []
    matrices: dict[str, dict[str, dict]] = {}
    for sample in request.samples:
        report_path = path.parent / sample.report_file
        try:
            raw = read_bounded(report_path, MAX_REPORT_BYTES)
        except (OSError, ValueError) as exc:
            raise invalid(f"Could not read a regular RNA report within 96 MiB for sample {sample.sample_id}.") from exc
        identity, genes, transcripts = _parse(raw, sample.sample_id)
        if compatibility is None:
            compatibility = identity
        elif compatibility != identity:
            raise invalid(f"Sample {sample.sample_id} has incompatible reference, annotation, layout, engine, or counting options.")
        if (len(genes) + len(transcripts)) * len(ids) > MAX_MATRIX_VALUES:
            raise ApiError(413, "RNA_COUNT_MERGE_TOO_LARGE", "The merge exceeds 2,000,000 feature-by-sample counts.")
        for table, features in (("genes", genes), ("transcripts", transcripts)):
            if table not in matrices:
                matrices[table] = {
                    ident: {**meta, "counts": [], **({"effective_lengths": []} if length is not None else {})}
                    for ident, (meta, _, length) in sorted(features.items())
                }
            rows = matrices[table]
            if features.keys() != rows.keys():
                raise invalid(f"Sample {sample.sample_id} has a different {table} feature set.")
            for ident, (meta, count, length) in features.items():
                target = rows[ident]
                if any(target[key] != value for key, value in meta.items()):
                    raise invalid(f"Sample {sample.sample_id} has incompatible feature metadata for {ident}.")
                target["counts"].append(count)
                if length is not None:
                    target["effective_lengths"].append(length)
        samples.append({"sample_id": sample.sample_id, "filename": report_path.name, "sha256": sha256(raw), "bytes": len(raw)})
    assert compatibility is not None
    return {"analysis_version": VERSION, "status": "rna_count_merge_complete", "validation": "not_assessed",
            "samples": samples, "compatibility": compatibility,
            "count_unit": "estimated_fragments" if matrices["transcripts"] else "assigned_fragments",
            "summary": {"sample_count": len(samples), "gene_count": len(matrices["genes"]),
                        "transcript_count": len(matrices["transcripts"])},
            "genes": list(matrices["genes"].values()), "transcripts": list(matrices["transcripts"].values())}

