"""Child process entry point; the parent supervises its whole process group."""
import json
import sys
from collections.abc import Callable
from pathlib import Path

from . import engines, jobs, multiplex, references, reports, thermo
from .processes import execute
from .storage import ApiError, Store, canonical


def run_engine(args, data):
    return execute(args, data, timeout=30, combine=False)


def run_job(store, kind, payload, progress: Callable[[int, str], None] | None = None):
    def _step(pct: int, stage: str) -> None:
        if progress is not None:
            progress(pct, stage)

    _step(15, "validating_engine")
    expected = payload.get("expected_engine_version")
    if kind in {"primer_design", "thermo"}:
        key = "primer3" if kind == "primer_design" else "thermodynamics"
        cap = engines.capabilities()[key]
        if not cap["available"] or cap["version"] != expected:
            raise ApiError(409, "ENGINE_VERSION_MISMATCH", "Frozen Primer3 version is not available")
    elif kind in {"specificity", "reference_index"}:
        required = "blastn" if kind == "specificity" else "makeblastdb"
        path = references.paths()[required]
        version = run_engine([path, "-version"], None).splitlines()[0].split(":", 1)[-1].strip() if path else None
        if version != expected:
            raise ApiError(409, "ENGINE_VERSION_MISMATCH", "Frozen BLAST+ version is not available")

    if kind == "primer_design":
        _step(35, "preparing_template")
        params = engines.DesignParams.model_validate(payload["parameters"])
        if params.require_exon_junction:
            prepared = engines.prepare_template(payload["template"])
            boundaries = engines.resolve_exon_boundaries(prepared, params)
            if engines.annotation_fingerprint(prepared, boundaries) != payload.get("expected_annotation_sha256"):
                raise ApiError(409, "TRANSCRIPT_ANNOTATION_CHANGED", "Frozen transcript annotations are unavailable")
        _step(60, "running_primer3")
        return engines.design(payload["template"], params, run_engine)
    if kind == "thermo":
        _step(55, "analyzing_thermodynamics")
        return thermodynamics(payload)
    if kind == "pcr":
        _step(55, "simulating_pcr")
        return template_pcr(payload)
    if kind == "reference_index":
        _step(45, "building_blast_db")
        return references.make_index(store, payload, run_engine)
    if kind == "specificity":
        _step(45, "running_blastn")
        return references.indexed_search(store, payload, run_engine)
    if kind == "multiplex_review":
        _step(55, "scoring_cross_dimers")
        return multiplex.review_panel(payload)
    if kind == "report":
        _step(55, "rendering_report")
        return reports.render_report(payload["snapshot"], store)
    raise ApiError(422, "UNKNOWN_JOB", "Unknown job kind")


def thermodynamics(payload):
    params = payload["parameters"]
    pair = payload["pair"]
    thermo_params = thermo.ThermoParams(
        forward=pair["forward"],
        reverse=pair.get("reverse"),
        probe=pair.get("probe"),
        conditions=thermo.Conditions.model_validate(params["conditions"]),
        temperature_c=params["temperature_c"],
    )
    result = engines.analyze_oligos(thermo_params, expected_engine_version=payload.get("expected_engine_version"))
    result["parameters"] = params
    return result


def template_pcr(payload):
    prepared = engines.prepare_template(payload["template"])
    params = payload["parameters"]
    result = engines.simulate_pcr(
        prepared["sequence"],
        payload["pair"]["forward"],
        payload["pair"]["reverse"],
        topology=prepared["topology"],
        subject=prepared["accession"],
        product_min=params["product_min"],
        product_max=params["product_max"],
        max_mismatches=int(params.get("max_mismatches", 0)),
        three_prime_exact=int(params.get("three_prime_exact", 5)),
    )
    return {**result, "parameters": params}


def main():
    try:
        request = json.load(sys.stdin)
        store = Store(Path(sys.argv[1]))
        job_id = request.get("job_id")

        def _report(pct: int, stage: str) -> None:
            if isinstance(job_id, str) and job_id:
                jobs.update_progress(store, job_id, pct, stage)

        payload = run_job(store, request["kind"], request["payload"], progress=_report)
        _report(90, "storing_artifacts")
        artifacts = {}
        for key in ("raw_input", "raw_output"):
            if key in payload:
                raw = payload.pop(key).encode("utf-8")
                artifacts[key] = {"sha256": store.put_blob(raw), "bytes": len(raw), "media_type": "text/plain"}
        if artifacts:
            payload["artifacts"] = artifacts
        result = {"result": payload}
    except ApiError as exc:
        result = {"error": {"code": exc.code, "message": exc.message, "details": exc.details}}
    except (RuntimeError, ValueError, KeyError):
        result = {"error": {"code": "ANALYSIS_FAILED", "message": "The local engine or result did not match its contract"}}
    except (ImportError, OSError):
        result = {"error": {"code": "ENGINE_IO_FAILED", "message": "The local engine or storage could not be opened"}}
    print(canonical(result))


if __name__ == "__main__":
    main()
