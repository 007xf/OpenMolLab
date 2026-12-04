"""Run the RDML Consortium's LinRegPCR amplification analysis."""
from importlib.metadata import version
from math import isfinite
from types import SimpleNamespace
from xml.etree import ElementTree

from . import lab_instruments
from .storage import ApiError, sha256


def analyze(raw: bytes, experiment: str, run: str) -> dict:
    if not isinstance(experiment, str) or not isinstance(run, str):
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Select exact experiment and run IDs.")
    try:
        tree, selected = lab_instruments.select_run(raw, experiment, run)
    except ValueError as exc:
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", str(exc)) from None
    if tree.get("version") not in {"1.2", "1.3"}:
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", "This LinRegPCR release accepts RDML 1.2 or 1.3.")

    ns = lab_instruments.NS
    datasets = selected.findall(f"{ns}react/{ns}data")
    if not 1 <= len(datasets) <= 3072:
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Use a run with 1–3072 amplification traces.")
    curves = 0
    for dataset in datasets:
        points = dataset.findall(f"{ns}adp")
        if not points:
            continue
        cycles = set()
        for point in points:
            try:
                cycle = float(point.findtext(f"{ns}cyc") or "")
                value = float(point.findtext(f"{ns}fluor") or "")
            except ValueError:
                raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Non-numeric amplification point.") from None
            if not (cycle.is_integer() and 1 <= cycle <= 200) or cycle in cycles or not isfinite(value):
                raise ApiError(422, "INVALID_LINREGPCR_INPUT", "Use unique integer cycles 1–200 and finite fluorescence.")
            cycles.add(cycle)
        curves += 1
    if not curves:
        raise ApiError(422, "INVALID_LINREGPCR_INPUT", "The selected run contains no raw amplification traces.")

    import numpy as np
    from rdmlpython import rdml

    # The published library uses the pre-NumPy-2 spelling. Scope this
    # compatibility alias to the library, leaving global NumPy untouched.
    if not hasattr(rdml.np, "NaN"):
        rdml.np = SimpleNamespace(**{**vars(np), "NaN": np.nan})
    try:
        document = rdml.Rdml()
        document.loadXMLString(ElementTree.tostring(tree, encoding="unicode"))
        result = document.get_experiment(byid=experiment).get_run(byid=run).linRegPCR(saveResultsCSV=True)
        table = result["resultsCSV"]
    except (rdml.RdmlError, IndexError, KeyError, ValueError, ZeroDivisionError, TypeError) as exc:
        raise ApiError(422, "LINREGPCR_ANALYSIS_FAILED", f"Could not analyze the selected run: {exc}") from None
    if not isinstance(table, str) or not table.strip():
        raise ApiError(422, "LINREGPCR_ANALYSIS_FAILED", "No result table was returned.")
    return {"algorithm": "LinRegPCR", "engine_version": version("rdmlpython"), "experiment": experiment,
            "run": run, "source_sha256": sha256(raw), "trace_count": curves, "results_tsv": table,
            "validation": "not_assessed"}
