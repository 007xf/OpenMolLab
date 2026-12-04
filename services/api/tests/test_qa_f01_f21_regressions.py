"""Permanent regression tests for all 21 QA defects (F01-F21) and input-modality boundaries (T05/T40)."""
from __future__ import annotations

import base64
import io
import json
import math
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from openmollab import (
    app as app_mod,
)
from openmollab import (
    cli as cli_mod,
)
from openmollab import (
    experiment_plans,
    gel_sizing,
    lab_excel,
    lab_import,
    lab_instruments,
    mcp_server,
    melt,
    pipelines,
    presets,
    qpcr_experiment,
    terminal_workflow,
    wetlab,
)
from openmollab.storage import ApiError, Store, canonical, sha256
from test_evidence_runs import _qpcr_file, _trace

BASE = "/api/v1"
AUTH = {"Authorization": "Bearer qa-f01-f21-token"}


def _client(root: Path) -> TestClient:
    return TestClient(
        app_mod.create_app(root, "qa-f01-f21-token", start_worker=False),
        base_url="http://localhost",
        headers=AUTH,
    )


def _create_project(c: TestClient, name: str = "QA_Project") -> str:
    r = c.post(f"{BASE}/projects", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _build_rdml_zip(xml_body: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rdml_data.xml", xml_body.encode("utf-8"))
    return buf.getvalue()


def _dual_ref_rdml_xml() -> str:
    """Valid RDML 1.4 XML with 2 reference assays (REF1, REF2), TARGET, calibrator CAL and sample TRT.

    Expected geometric-mean ΔΔCt fold change with equal doubling:
      CAL: REF1=20, REF2=22 (mean=21), TARGET=25 -> ΔCt_cal = 4
      TRT: REF1=20, REF2=24 (mean=22), TARGET=24.136 -> ΔCt_trt = 2.136 -> ΔΔCt = -1.864 -> FC = 2**1.864 ≈ 3.640
    Whereas dropping REF2 would give:
      CAL: REF1=20, TARGET=25 -> ΔCt_cal = 5
      TRT: REF1=20, TARGET=24.136 -> ΔCt_trt = 4.136 -> ΔΔCt = -0.864 -> FC = 2**0.864 ≈ 1.820
    """
    reactions = [
        ("A1", "CAL", "unkn", "REF1", 20.0),
        ("A2", "CAL", "unkn", "REF1", 20.0),
        ("A3", "CAL", "unkn", "REF2", 22.0),
        ("A4", "CAL", "unkn", "REF2", 22.0),
        ("A5", "CAL", "unkn", "TARGET", 25.0),
        ("A6", "CAL", "unkn", "TARGET", 25.0),
        ("B1", "TRT", "unkn", "REF1", 20.0),
        ("B2", "TRT", "unkn", "REF1", 20.0),
        ("B3", "TRT", "unkn", "REF2", 24.0),
        ("B4", "TRT", "unkn", "REF2", 24.0),
        ("B5", "TRT", "unkn", "TARGET", 24.136),
        ("B6", "TRT", "unkn", "TARGET", 24.136),
    ]
    sample_xml = "".join(
        f'<sample id="{sid}"><type>{stype}</type></sample>'
        for sid, stype in (("CAL", "unkn"), ("TRT", "unkn"))
    )
    target_xml = (
        '<target id="REF1"><type>ref</type></target>'
        '<target id="REF2"><type>ref</type></target>'
        '<target id="TARGET"><type>toi</type></target>'
    )
    react_xml = "".join(
        f'<react id="{wid}"><sample id="{sid}"/>'
        f'<data><tar id="{tar}"/><cq>{cq}</cq></data></react>'
        for wid, sid, _st, tar, cq in reactions
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rdml xmlns="http://www.rdml.org" version="1.4">'
        f"{sample_xml}{target_xml}"
        '<experiment id="exp1"><run id="run1">'
        '<pcrFormat><rows>8</rows><columns>12</columns><rowLabel>ABC</rowLabel><columnLabel>123</columnLabel></pcrFormat>'
        f"{react_xml}"
        "</run></experiment></rdml>"
    )


def _dual_ref_xlsx_bytes() -> bytes:
    ss = lab_excel.SS.strip("{}")
    r_ns = lab_excel.R.strip("{}")
    pr = lab_excel.PR.strip("{}")
    ct = lab_excel.CT.strip("{}")

    def _cell(ref: str, val: str | float, numeric: bool = False) -> str:
        if numeric:
            return f'<c r="{ref}" t="n"><v>{val}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(val))}</t></is></c>'

    rows_data = [
        ("A1", "CAL", "REF1", "sample", 20.0),
        ("A2", "CAL", "REF1", "sample", 20.0),
        ("A3", "CAL", "REF2", "sample", 22.0),
        ("A4", "CAL", "REF2", "sample", 22.0),
        ("A5", "CAL", "TARGET", "sample", 25.0),
        ("A6", "CAL", "TARGET", "sample", 25.0),
        ("B1", "TRT", "REF1", "sample", 20.0),
        ("B2", "TRT", "REF1", "sample", 20.0),
        ("B3", "TRT", "REF2", "sample", 24.0),
        ("B4", "TRT", "REF2", "sample", 24.0),
        ("B5", "TRT", "TARGET", "sample", 24.136),
        ("B6", "TRT", "TARGET", "sample", 24.136),
    ]
    header_xml = "".join(_cell(f"{col}1", txt) for col, txt in zip("ABCDE", ("Well", "Sample", "Assay", "Role", "Cq")))
    body_rows = [f'<row r="1">{header_xml}</row>']
    for r_idx, (w, s, a, role, cq) in enumerate(rows_data, start=2):
        cells = (
            _cell(f"A{r_idx}", w)
            + _cell(f"B{r_idx}", s)
            + _cell(f"C{r_idx}", a)
            + _cell(f"D{r_idx}", role)
            + _cell(f"E{r_idx}", cq, numeric=True)
        )
        body_rows.append(f'<row r="{r_idx}">{cells}</row>')
    parts = {
        "[Content_Types].xml": (
            f'<Types xmlns="{ct}"><Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>'
        ),
        "xl/workbook.xml": f'<workbook xmlns="{ss}" xmlns:r="{r_ns}"><sheets><sheet name="Plate" sheetId="1" r:id="r1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{pr}"><Relationship Id="r1" Type="{r_ns}/worksheet" Target="/xl/worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{ss}"><sheetData>{"".join(body_rows)}</sheetData></worksheet>',
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _run_cli(monkeypatch, capsys, root: Path, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(root), *argv])
    rc = 0
    try:
        cli_mod.main()
    except SystemExit as exc:
        rc = int(exc.code) if isinstance(exc.code, int) else 1
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


# ---------------------------------------------------------------------------
# F01: Sanger verification with omitted target window NEVER returns false positive
# ---------------------------------------------------------------------------

def test_f01_sanger_omitted_target_window_never_false_positive():
    # Construct a genuinely non-periodic 600 bp template so off-target read aligns ONLY at [420, 540)
    rng_bases = "ACGT"
    seq_chars = [rng_bases[int(sha256(f"f01-base-{i}".encode())[:2], 16) % 4] for i in range(600)]
    mutant_seq = "".join(seq_chars)
    off_target_read = mutant_seq[420:540]  # 120 bp exact match far outside [100, 120]

    # 1. Explicit edit window -> uncovered & unconfirmed
    res_explicit = pipelines.run_mutagenesis_to_verify(
        pipelines.MutagenesisToVerifyInput.model_validate({
            "stage": "verify",
            "expected_mutant_sequence": mutant_seq,
            "expected_edit_start": 100,
            "expected_edit_end": 120,
            "sanger_reads": [{"name": "off_target", "read": off_target_read}],
        }),
        store=None,
    )
    assert res_explicit["verify"]["target_edit_covered"] is False
    assert res_explicit["verify"]["target_edit_confirmed"] is False
    assert res_explicit["verify"]["verdict"] == "failed_target_edit_not_confirmed"

    # 2. Omitted edit window -> MUST NOT claim covered/confirmed/verified_computational_match
    res_omitted = pipelines.run_mutagenesis_to_verify(
        pipelines.MutagenesisToVerifyInput.model_validate({
            "stage": "verify",
            "expected_mutant_sequence": mutant_seq,
            "sanger_reads": [{"name": "off_target", "read": off_target_read}],
        }),
        store=None,
    )
    ver = res_omitted["verify"]
    assert ver["target_edit_covered"] is None
    assert ver["target_edit_confirmed"] is None
    assert ver["verdict"] == "unverified_target_window_unspecified"
    assert ver["verdict"] != "verified_computational_match"
    assert "TARGET_EDIT_WINDOW_UNSPECIFIED" in res_omitted["warnings"]
    assert ver["local_alignment_status"] == "partial_coverage_local_match"
    assert 0.1 < ver["coverage_fraction"] < 0.3

    # 3. Full coverage exact match with omitted window still keeps target confirmation unknown
    res_full_cov = pipelines.run_mutagenesis_to_verify(
        pipelines.MutagenesisToVerifyInput.model_validate({
            "stage": "verify",
            "expected_mutant_sequence": mutant_seq,
            "sanger_reads": [{"name": "full_read", "read": mutant_seq}],
        }),
        store=None,
    )
    assert res_full_cov["verify"]["local_alignment_status"] == "full_coverage_exact_match"
    assert res_full_cov["verify"]["target_edit_confirmed"] is None
    assert res_full_cov["verify"]["verdict"] == "unverified_target_window_unspecified"


# ---------------------------------------------------------------------------
# F02: RDML multi-reference normalization parity across RDML / XLSX / JSON
# ---------------------------------------------------------------------------

def test_f02_rdml_multi_reference_parity_with_json_and_xlsx():
    rdml_bytes = _build_rdml_zip(_dual_ref_rdml_xml())
    xlsx_bytes = _dual_ref_xlsx_bytes()

    rdml_res = pipelines.run_qpcr_assay_to_qc(
        pipelines.QpcrAssayToQcInput.model_validate({
            "stage": "qc",
            "rdml_base64": base64.b64encode(rdml_bytes).decode("ascii"),
            "rdml_selection": {
                "experiment": "exp1",
                "run": "run1",
                "reference_assays": ["REF1", "REF2"],
                "calibrator_sample_id": "CAL",
                "assume_equal_doubling": True,
                "reference_stability_confirmed": True,
            },
            "archive_evidence": False,
        }),
        store=None,
    )
    xlsx_res = pipelines.run_qpcr_assay_to_qc(
        pipelines.QpcrAssayToQcInput.model_validate({
            "stage": "qc",
            "xlsx_base64": base64.b64encode(xlsx_bytes).decode("ascii"),
            "xlsx_mapping": {
                "sheet": "Plate",
                "header_row": 1,
                "columns": {
                    "well_id": "Well",
                    "sample_id": "Sample",
                    "assay": "Assay",
                    "kind": "Role",
                    "cq": "Cq",
                },
                "settings": {
                    "reference_assays": ["REF1", "REF2"],
                    "calibrator_sample_id": "CAL",
                    "assume_equal_doubling": True,
                    "reference_stability_confirmed": True,
                },
            },
            "archive_evidence": False,
        }),
        store=None,
    )
    json_res = pipelines.run_qpcr_assay_to_qc(
        pipelines.QpcrAssayToQcInput.model_validate({
            "stage": "qc",
            "qpcr_experiment": {
                "reference_assays": ["REF1", "REF2"],
                "calibrator_sample_id": "CAL",
                "assume_equal_doubling": True,
                "reference_stability_confirmed": True,
                "wells": [
                    {"well_id": "A1", "sample_id": "CAL", "assay": "REF1", "kind": "sample", "cq": 20.0},
                    {"well_id": "A2", "sample_id": "CAL", "assay": "REF1", "kind": "sample", "cq": 20.0},
                    {"well_id": "A3", "sample_id": "CAL", "assay": "REF2", "kind": "sample", "cq": 22.0},
                    {"well_id": "A4", "sample_id": "CAL", "assay": "REF2", "kind": "sample", "cq": 22.0},
                    {"well_id": "A5", "sample_id": "CAL", "assay": "TARGET", "kind": "sample", "cq": 25.0},
                    {"well_id": "A6", "sample_id": "CAL", "assay": "TARGET", "kind": "sample", "cq": 25.0},
                    {"well_id": "B1", "sample_id": "TRT", "assay": "REF1", "kind": "sample", "cq": 20.0},
                    {"well_id": "B2", "sample_id": "TRT", "assay": "REF1", "kind": "sample", "cq": 20.0},
                    {"well_id": "B3", "sample_id": "TRT", "assay": "REF2", "kind": "sample", "cq": 24.0},
                    {"well_id": "B4", "sample_id": "TRT", "assay": "REF2", "kind": "sample", "cq": 24.0},
                    {"well_id": "B5", "sample_id": "TRT", "assay": "TARGET", "kind": "sample", "cq": 24.136},
                    {"well_id": "B6", "sample_id": "TRT", "assay": "TARGET", "kind": "sample", "cq": 24.136},
                ],
            },
            "archive_evidence": False,
        }),
        store=None,
    )

    def _trt_fc(res: dict) -> float:
        comp = next(c for c in res["qc"]["experiment"]["comparisons"] if c["sample_id"] == "TRT")
        return float(comp["fold_change"])

    expected_fc = 2.0 ** ((25.0 - 21.0) - (24.136 - 22.0))
    assert math.isclose(_trt_fc(rdml_res), expected_fc, rel_tol=1e-4)
    assert math.isclose(_trt_fc(xlsx_res), expected_fc, rel_tol=1e-4)
    assert math.isclose(_trt_fc(json_res), expected_fc, rel_tol=1e-4)
    assert set(rdml_res["qc"]["requested_normalization"]["reference_assays"]) == {"REF1", "REF2"}
    assert set(rdml_res["qc"]["applied_normalization"]["reference_assays_used"]) == {"REF1", "REF2"}

    # Unknown rdml_selection keys MUST be rejected loudly (never silently ignored)
    with pytest.raises(ApiError) as exc_info:
        pipelines.run_qpcr_assay_to_qc(
            pipelines.QpcrAssayToQcInput.model_validate({
                "stage": "qc",
                "rdml_base64": base64.b64encode(rdml_bytes).decode("ascii"),
                "rdml_selection": {
                    "experiment": "exp1",
                    "run": "run1",
                    "reference_assay": "REF1",
                    "calibrator_sample_id": "CAL",
                    "bogus_param": True,
                },
                "archive_evidence": False,
            }),
            store=None,
        )
    assert exc_info.value.code == "INVALID_RDML_SELECTION"


# ---------------------------------------------------------------------------
# F03: Built-in preset vectors honestly declare synthetic demo provenance
# ---------------------------------------------------------------------------

def test_f03_preset_vectors_honest_synthetic_demo_provenance(tmp_path):
    listing = presets.list_preset_vectors_summary()
    by_id = {v["id"]: v for v in listing["items"]}
    assert "puc19" in by_id and "pet28a" in by_id
    for vid, expected_canonical_len in (("puc19", 2686), ("pet28a", 5369)):
        entry = by_id[vid]
        assert "Demo Backbone" in entry["name"]
        assert entry["reference_kind"] == "synthetic_demo_backbone"
        assert entry["is_canonical_reference"] is False
        assert entry["canonical_reference"]["canonical_length_bp"] == expected_canonical_len
        assert entry["provenance_warning"]
        assert len(entry["sha256"]) == 64
        assert entry["features_summary"]

    store = Store(tmp_path)
    store.initialize()
    with _client(tmp_path) as c:
        pid = _create_project(c, "PresetCheck")
    imported = presets.import_preset_vector(store, pid, "puc19")
    assert imported["provenance"]["is_canonical_reference"] is False
    assert imported["provenance"]["canonical_reference"]["canonical_length_bp"] == 2686


# ---------------------------------------------------------------------------
# F04 & F05: Atomic compose_plan rollback, duplicate ID rejection & --out-dir preflight
# ---------------------------------------------------------------------------

def test_f04_f05_atomic_compose_plan_rollback_duplicate_ids_and_out_dir_preflight(tmp_path, monkeypatch, capsys):
    with _client(tmp_path) as c:
        pid = _create_project(c, "AtomicityTest")

        # F05: Duplicate step IDs rejected BEFORE any DB write
        dup_resp = c.post(
            f"{BASE}/projects/{pid}/plans/compose",
            json={
                "title": "Duplicate ID Recipe",
                "steps": [
                    {"id": "dup", "action": "import_sequence", "params": {"format": "raw", "text": "ATGGCTAGCTAA", "name": "S1"}},
                    {"id": "dup", "action": "import_sequence", "params": {"format": "raw", "text": "ATGGCTAGCGAA", "name": "S2"}},
                ],
            },
        )
        assert dup_resp.status_code == 422
        assert dup_resp.json()["error"]["code"] == "DUPLICATE_STEP_ID"
        assert c.get(f"{BASE}/projects/{pid}/sequences").json()["total"] == 0

        # F05: Forward $ref rejected BEFORE any DB write
        fwd_resp = c.post(
            f"{BASE}/projects/{pid}/plans/compose",
            json={
                "title": "Forward Ref Recipe",
                "steps": [
                    {"id": "s1", "action": "thermo", "params": {"forward": {"$ref": "s2.dna_sequence"}}},
                    {"id": "s2", "action": "import_sequence", "params": {"format": "raw", "text": "ATGGCTAGCTAA", "name": "S2"}},
                ],
            },
        )
        assert fwd_resp.status_code == 422
        assert fwd_resp.json()["error"]["code"] == "PLAN_REF_NOT_FOUND"
        assert c.get(f"{BASE}/projects/{pid}/sequences").json()["total"] == 0

        # F04: Step 1 writes a sequence, Step 2 fails dynamically ($ref missing key) -> Step 1 rolled back!
        for _attempt in range(2):
            fail_resp = c.post(
                f"{BASE}/projects/{pid}/plans/compose",
                json={
                    "title": "Mid-Failure Rollback Recipe",
                    "steps": [
                        {"id": "imp", "action": "import_sequence", "params": {"format": "raw", "text": "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATTAA", "name": "TempSeq"}},
                        {"id": "bad", "action": "thermo", "params": {"forward": {"$ref": "imp.nonexistent_field"}}},
                    ],
                },
            )
            assert fail_resp.status_code == 422
            assert c.get(f"{BASE}/projects/{pid}/sequences").json()["total"] == 0
            assert c.get(f"{BASE}/projects/{pid}/plans").json()["count"] == 0

        # F04: CLI pipeline --out-dir pointing to an EXISTING directory fails BEFORE DB writes
        existing_dir = tmp_path / "already-exists"
        existing_dir.mkdir()
        rc, _out, err = _run_cli(
            monkeypatch,
            capsys,
            tmp_path,
            [
                "pipeline", "gene-to-plasmid",
                "--gene-name", "TinyORF",
                "--dna-cds", "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTTAA",
                "--vector-preset", "puc19",
                "--cloning-method", "gibson",
                "--save-project", pid,
                "--save-plan",
                "--out-dir", str(existing_dir),
            ],
        )
        assert rc == 1
        assert "OUTPUT_EXISTS" in err
        assert c.get(f"{BASE}/projects/{pid}/sequences").json()["total"] == 0
        assert c.get(f"{BASE}/projects/{pid}/plans").json()["count"] == 0


# ---------------------------------------------------------------------------
# F06: Idempotent measurement archive retry & explicit new-batch creation
# ---------------------------------------------------------------------------

def test_f06_idempotent_lab_import_and_explicit_new_batch(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("plate.json", _qpcr_file())
        zf.writestr("read.ab1", _trace())
    batch_bytes = buf.getvalue()
    digest = sha256(batch_bytes)
    headers = {"Content-Type": "application/zip", lab_import.HEADER: digest}

    with _client(tmp_path) as c:
        pid = _create_project(c, "IdempotentBatch")
        r1 = c.post(f"{BASE}/projects/{pid}/lab-import/commit", content=batch_bytes, headers=headers)
        assert r1.status_code == 201, r1.text
        d1 = r1.json()
        assert d1["count"] == 2 and d1["created_count"] == 2 and d1["reused_count"] == 0
        ids_1 = [x["id"] for x in d1["runs"]]

        # Retry identical archive -> returns existing records, total stays 2 (NOT 4!)
        r2 = c.post(f"{BASE}/projects/{pid}/lab-import/commit", content=batch_bytes, headers=headers)
        assert r2.status_code == 201, r2.text
        d2 = r2.json()
        assert d2["count"] == 2 and d2["created_count"] == 0 and d2["reused_count"] == 2
        assert [x["id"] for x in d2["runs"]] == ids_1
        assert c.get(f"{BASE}/projects/{pid}/evidence-runs").json()["total"] == 2

        # Explicit new batch header -> creates independent records (total becomes 4)
        r3 = c.post(
            f"{BASE}/projects/{pid}/lab-import/commit",
            content=batch_bytes,
            headers={**headers, lab_import.ALLOW_DUPLICATE_HEADER: "1"},
        )
        assert r3.status_code == 201, r3.text
        d3 = r3.json()
        assert d3["created_count"] == 2 and d3["reused_count"] == 0
        assert {x["id"] for x in d3["runs"]}.isdisjoint(ids_1)
        assert c.get(f"{BASE}/projects/{pid}/evidence-runs").json()["total"] == 4


# ---------------------------------------------------------------------------
# F07: Explicit stage_statuses & quantification gating (never fake pass/ok)
# ---------------------------------------------------------------------------

def test_f07_qpcr_stage_statuses_and_quantification_gating():
    # Clean 2-replicate + clean-NTC plate passing plate_qc, but unconfirmed stability & doubling -> quantification blocked
    unconfirmed_exp = {
        "reference_assay": "REF",
        "calibrator_sample_id": "CAL",
        "assume_equal_doubling": False,
        "reference_stability_confirmed": False,
        "wells": [
            {"well_id": "A1", "sample_id": "CAL", "assay": "REF", "kind": "sample", "cq": 18.0},
            {"well_id": "A2", "sample_id": "CAL", "assay": "REF", "kind": "sample", "cq": 18.1},
            {"well_id": "A3", "sample_id": "CAL", "assay": "GOI", "kind": "sample", "cq": 24.0},
            {"well_id": "A4", "sample_id": "CAL", "assay": "GOI", "kind": "sample", "cq": 24.1},
            {"well_id": "B1", "sample_id": "TRT", "assay": "REF", "kind": "sample", "cq": 18.0},
            {"well_id": "B2", "sample_id": "TRT", "assay": "REF", "kind": "sample", "cq": 18.1},
            {"well_id": "B3", "sample_id": "TRT", "assay": "GOI", "kind": "sample", "cq": 22.0},
            {"well_id": "B4", "sample_id": "TRT", "assay": "GOI", "kind": "sample", "cq": 22.1},
            {"well_id": "C1", "sample_id": "NTC", "assay": "REF", "kind": "ntc", "cq": None},
            {"well_id": "C2", "sample_id": "NTC", "assay": "GOI", "kind": "ntc", "cq": None},
        ],
    }
    res_warn = pipelines.run_qpcr_assay_to_qc(
        pipelines.QpcrAssayToQcInput.model_validate({
            "stage": "qc",
            "qpcr_experiment": unconfirmed_exp,
            "archive_evidence": False,
        }),
        store=None,
    )
    assert res_warn["qc"]["qc_status"] == "incomplete"
    assert res_warn["qc"]["quantification_status"] == "blocked"
    assert res_warn["overall_status"] == "warn"
    assert res_warn["qc"]["stage_statuses"]["plate_qc"] == "ok"
    assert res_warn["qc"]["stage_statuses"]["quantification"] == "blocked"
    assert "QUANTIFICATION_BLOCKED" in res_warn["warnings"]

    # With require_quantification=True -> must fail!
    res_fail = pipelines.run_qpcr_assay_to_qc(
        pipelines.QpcrAssayToQcInput.model_validate({
            "stage": "qc",
            "qpcr_experiment": unconfirmed_exp,
            "archive_evidence": False,
            "require_quantification": True,
        }),
        store=None,
    )
    assert res_fail["qc"]["qc_status"] == "fail"
    assert res_fail["overall_status"] == "failed"


# ---------------------------------------------------------------------------
# F08 & F09: qPCR plan from-pipeline CLI/MCP parity, no orphan projects, plate_csv & no_rt role
# ---------------------------------------------------------------------------

def test_f08_f09_qpcr_plan_from_pipeline_mcp_cli_parity_plate_csv_and_no_rt_role(tmp_path, monkeypatch, capsys):
    exp_json = json.loads(_qpcr_file().decode("utf-8"))
    exp_json["assume_equal_doubling"] = True
    exp_json["reference_stability_confirmed"] = True
    spec_file = tmp_path / "qpcr-spec.json"
    params = {"stage": "qc", "qpcr_experiment": exp_json, "archive_evidence": True}
    spec_file.write_text(json.dumps(params), encoding="utf-8")

    # F08: CLI plan from-pipeline works on qpcr-assay-to-qc (previously crashed due to bogus save_primer_pair)
    rc, out, err = _run_cli(
        monkeypatch,
        capsys,
        tmp_path,
        [
            "plan", "from-pipeline",
            "--pipeline", "qpcr-assay-to-qc",
            "--project-name", "CLI_qPCR_Plan",
            "--spec", str(spec_file),
        ],
    )
    assert rc == 0, err
    cli_plan = json.loads(out)
    assert cli_plan["plan_id"]
    # F09: Observed plate layout persisted & plate_csv exportable!
    assert len(cli_plan["plate_layouts"]) == 1
    assert cli_plan["plate_layouts"][0]["layout_kind"] == "observed_measurement"
    store = Store(tmp_path)
    csv_bytes, media, _fname = experiment_plans.export_plan_bytes(
        store, cli_plan["project_id"], cli_plan["plan_id"], "plate_csv"
    )
    assert media.startswith("text/csv") and b"A1" in csv_bytes and b"baseline" in csv_bytes

    # F08: MCP save_pipeline_as_plan succeeds identically AND invalid call leaves ZERO orphan project
    srv = mcp_server.MCPServer(tmp_path)
    mcp_plan = srv.call_tool(
        "save_pipeline_as_plan",
        {
            "project_name": "MCP_qPCR_Plan",
            "pipeline": "qpcr-assay-to-qc",
            "params": params,
        },
    )
    assert mcp_plan["plan_id"] and len(mcp_plan["plate_layouts"]) == 1
    for plan in (cli_plan, mcp_plan):
        linked = [todo for todo in plan["todo_list"] if todo.get("linked_evidence_run_id")]
        assert len(linked) == 1 and linked[0]["linked_evidence_kind"] == "qpcr"
        assert linked[0]["linked_evidence_run_id"] == plan["plate_layouts"][0]["linked_evidence_run_id"]
        assert linked[0]["done"] and linked[0]["title"].startswith("Verification evidence archived (qPCR:")
        bench_checks = [todo for todo in plan["todo_list"] if todo.get("phase") == "verification" and todo not in linked]
        assert bench_checks and all(not todo["done"] for todo in bench_checks)

    with _client(tmp_path) as c:
        before_projects = c.get(f"{BASE}/projects").json()["total"]
        with pytest.raises((ApiError, ValidationError, ValueError)):
            srv.call_tool(
                "save_pipeline_as_plan",
                {
                    "project_name": "ShouldNotBeLeftBehind",
                    "pipeline": "qpcr-assay-to-qc",
                    "params": {"stage": "qc"},  # missing measured plate source -> fails!
                },
            )
        assert c.get(f"{BASE}/projects").json()["total"] == before_projects

    # F09: Plate layout tool accepts no_rt and negative roles seamlessly
    plate = wetlab.generate_plate_layout(
        wetlab.PlateLayoutInput.model_validate({
            "title": "qPCR Control Plate",
            "plate_format": "96",
            "samples": [
                {"sample_name": "Sample1", "assay_name": "ACTB", "role": "sample", "replicates": 2},
                {"sample_name": "NoRT_Ctrl", "assay_name": "ACTB", "role": "no_rt", "replicates": 2},
                {"sample_name": "Neg_Ctrl", "assay_name": "ACTB", "role": "negative", "replicates": 1},
                {"sample_name": "NTC", "assay_name": "ACTB", "role": "ntc", "replicates": 1},
            ],
        })
    )
    roles_seen = {w["role"] for w in plate["wells"]}
    assert {"sample", "no_rt", "negative", "ntc"} <= roles_seen
    assert "NO_RT" in plate["plate_svg"]


# ---------------------------------------------------------------------------
# F10: RDML 384-well numeric reaction ID mapping & unknown plate geometry
# ---------------------------------------------------------------------------

def test_f10_rdml_384_well_numeric_id_mapping_and_unknown_geometry():
    # Reaction 1 -> A1, Reaction 24 -> A24, Reaction 25 -> B1, Reaction 48 -> B24 on 16x24 plate
    xml_384 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rdml xmlns="http://www.rdml.org" version="1.4">'
        '<sample id="CAL"><type>unkn</type></sample>'
        '<sample id="TRT"><type>unkn</type></sample>'
        '<target id="REF"><type>ref</type></target>'
        '<target id="GOI"><type>toi</type></target>'
        '<experiment id="e384"><run id="r384">'
        '<pcrFormat><rows>16</rows><columns>24</columns><rowLabel>ABC</rowLabel><columnLabel>123</columnLabel></pcrFormat>'
        '<react id="1"><sample id="CAL"/><data><tar id="REF"/><cq>18.0</cq></data></react>'
        '<react id="24"><sample id="CAL"/><data><tar id="GOI"/><cq>24.0</cq></data></react>'
        '<react id="25"><sample id="TRT"/><data><tar id="REF"/><cq>18.0</cq></data></react>'
        '<react id="48"><sample id="TRT"/><data><tar id="GOI"/><cq>22.0</cq></data></react>'
        "</run></experiment></rdml>"
    )
    conv = lab_instruments.convert_rdml(
        _build_rdml_zip(xml_384),
        experiment="e384",
        run="r384",
        reference_assay="REF",
        calibrator_sample_id="CAL",
        assume_equal_doubling=True,
        reference_stability_confirmed=True,
    )
    wells_by_id = {w["well_id"] for w in conv["measurement"]["wells"]}
    assert wells_by_id == {"A1", "A24", "B1", "B24"}
    assert conv["measurement"]["plate_format"] == "384"

    analyzed = qpcr_experiment.analyze_experiment(qpcr_experiment.QpcrExperiment.model_validate(conv["measurement"]))
    pl = analyzed["plate_layout"]
    assert pl["plate_format"] == "384"
    assert pl["rows"] == 16 and pl["cols"] == 24
    assert pl["mapped_well_count"] == 4

    # Unknown non-grid well IDs -> plate_format="unknown" (never falsely claims "96")
    weird_exp = qpcr_experiment.QpcrExperiment.model_validate({
        "reference_assay": "REF",
        "calibrator_sample_id": "CAL",
        "wells": [
            {"well_id": "Tube_1", "sample_id": "CAL", "assay": "REF", "kind": "sample", "cq": 18.0},
            {"well_id": "Tube_2", "sample_id": "CAL", "assay": "GOI", "kind": "sample", "cq": 22.0},
        ],
    })
    weird_res = qpcr_experiment.analyze_experiment(weird_exp)
    assert weird_res["plate_layout"]["plate_format"] == "unknown"
    assert weird_res["plate_layout"]["rows"] == 0 and weird_res["plate_layout"]["cols"] == 0


# ---------------------------------------------------------------------------
# F11 & F12: Raw RDML SDM Cq estimation & opt-in melt temperature sorting
# ---------------------------------------------------------------------------

def test_f11_f12_rdml_raw_adp_sdm_cq_estimation_and_melt_temperature_sorting(tmp_path):
    # Synthetic sigmoidal raw amplification curves with NO <cq> elements
    def _sigmoid_adp(c_half: float) -> str:
        pts = []
        for cyc in range(1, 41):
            fluor = 100.0 + 2000.0 / (1.0 + math.exp(-0.8 * (cyc - c_half)))
            pts.append(f"<adp><cyc>{cyc}</cyc><fluor>{fluor:.2f}</fluor></adp>")
        return "".join(pts)

    raw_only_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rdml xmlns="http://www.rdml.org" version="1.4">'
        '<sample id="CAL"><type>unkn</type></sample>'
        '<sample id="TRT"><type>unkn</type></sample>'
        '<target id="REF"><type>ref</type></target>'
        '<target id="GOI"><type>toi</type></target>'
        '<experiment id="raw_exp"><run id="raw_run">'
        '<pcrFormat><rows>8</rows><columns>12</columns><rowLabel>ABC</rowLabel><columnLabel>123</columnLabel></pcrFormat>'
        f'<react id="1"><sample id="CAL"/><data><tar id="REF"/>{_sigmoid_adp(18.0)}</data></react>'
        f'<react id="2"><sample id="CAL"/><data><tar id="GOI"/>{_sigmoid_adp(24.0)}</data></react>'
        f'<react id="3"><sample id="TRT"/><data><tar id="REF"/>{_sigmoid_adp(18.0)}</data></react>'
        f'<react id="4"><sample id="TRT"/><data><tar id="GOI"/>{_sigmoid_adp(22.0)}</data></react>'
        "</run></experiment></rdml>"
    )
    raw_rdml = _build_rdml_zip(raw_only_xml)
    inspected = lab_instruments.inspect_rdml(raw_rdml)
    run_meta = inspected["experiments"][0]["runs"][0]
    assert run_meta["acquired_cq_count"] == 0
    assert run_meta["raw_amplification_points"] == 160

    # Strict default rejects missing acquired Cq
    with pytest.raises((ApiError, ValueError), match="no usable acquired Cq"):
        lab_instruments.convert_rdml(
            raw_rdml, experiment="raw_exp", run="raw_run", reference_assay="REF", calibrator_sample_id="CAL"
        )

    # Opt-in raw ADP SDM Cq estimation produces deterministic Cq + explicit provenance
    est = lab_instruments.convert_rdml(
        raw_rdml,
        experiment="raw_exp",
        run="raw_run",
        reference_assay="REF",
        calibrator_sample_id="CAL",
        assume_equal_doubling=True,
        reference_stability_confirmed=True,
        estimate_cq_from_raw_adp=True,
    )
    assert est["provenance"]["cq_source"] == "estimated_from_raw_adp_sdm_v1"
    assert len(est["measurement"]["wells"]) == 4
    cqs = {(w["sample_id"], w["assay"]): w["cq"] for w in est["measurement"]["wells"]}
    assert 15.0 <= cqs[("CAL", "REF")] <= 21.0
    assert cqs[("CAL", "GOI")] > cqs[("TRT", "GOI")]

    # F12: Melt curve with 3 temperature reversals (like LinRegPCR RDML)
    temps_sorted = [65.0 + 0.5 * i for i in range(41)]  # 65..85 °C
    fluors_sorted = [1000.0 / (1.0 + math.exp((t - 78.0) / 1.2)) + 50.0 for t in temps_sorted]
    # Introduce 3 temperature reversals
    temps_rev = list(temps_sorted)
    fluors_rev = list(fluors_sorted)
    for idx in (5, 15, 25):
        temps_rev[idx], temps_rev[idx + 1] = temps_rev[idx + 1], temps_rev[idx]
        fluors_rev[idx], fluors_rev[idx + 1] = fluors_rev[idx + 1], fluors_rev[idx]
    curve_obj = {
        "well_id": "A1",
        "points": [{"temperature_c": t, "fluorescence": f} for t, f in zip(temps_rev, fluors_rev, strict=True)],
    }

    # Strict default rejects temperature reversals
    with pytest.raises((ValidationError, ValueError)):
        melt.summarize_curves(melt.MeltInput.model_validate({"curves": [curve_obj]}))

    # Opt-in sort_by_temperature=True via MCP succeeds and logs normalization warning + limitation
    srv = mcp_server.MCPServer(tmp_path)
    mcp_melt = srv.call_tool("analyze_qpcr_melt", {"curves": [curve_obj], "sort_by_temperature": True})
    c0 = mcp_melt["curves"][0]
    assert c0["observed_local_peaks"] and 76.5 <= c0["observed_local_peaks"][0]["temperature_c"] <= 79.5
    assert "TEMPERATURE_ORDER_NORMALIZED_REVERSALS_3" in c0["warnings"]
    assert "RAW_CURVE_SORTED_ASCENDING_BY_TEMPERATURE" in mcp_melt["limitations"]


# ---------------------------------------------------------------------------
# F13 & F14: Mutagenesis plan links construct + ZIP + combined Sanger & Whole-Plasmid + frozen report
# ---------------------------------------------------------------------------

def test_f13_f14_mutagenesis_combined_sanger_whole_plasmid_plan_zip_and_frozen_report(tmp_path):
    with _client(tmp_path) as c:
        pid = _create_project(c, "MutVerifyFull")
        # Import a 500 bp non-repetitive template plasmid
        bases = "ACGT"
        wt_seq = "".join(bases[(i * 11 + (i // 7) * 5 + (i // 23)) % 4] for i in range(500))
        # Ensure base at position 250 is 'A' so mutating 250..251 -> 'G' is deterministic
        wt_seq = wt_seq[:250] + "A" + wt_seq[251:]
        imp = c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": wt_seq, "name": "WT_Plasmid", "topology": "circular",
        })
        assert imp.status_code == 201, imp.text
        wt_sid = imp.json()["records"][0]["id"]

        mut_seq = wt_seq[:250] + "G" + wt_seq[251:]
        sanger_read = mut_seq[180:330]  # covers edit at 250!

        srv = mcp_server.MCPServer(tmp_path)

        # F13: save_as_plan=True with NO project ID must fail loudly instead of silently not saving
        with pytest.raises(ApiError) as exc_plan_req:
            srv.call_tool(
                "run_pipeline",
                {
                    "pipeline": "mutagenesis-to-verify",
                    "params": {
                        "stage": "verify",
                        "expected_mutant_sequence": mut_seq,
                        "expected_edit_start": 250,
                        "expected_edit_end": 251,
                        "sanger_reads": [{"name": "r1", "read": sanger_read}],
                    },
                    "save_as_plan": True,
                },
            )
        assert exc_plan_req.value.code == "PLAN_PROJECT_REQUIRED"

        # F13 + F14: Full mutagenesis + BOTH Sanger AND Whole-Plasmid + primer library + frozen report + saved plan
        res = srv.call_tool(
            "run_pipeline",
            {
                "pipeline": "mutagenesis-to-verify",
                "params": {
                    "stage": "full",
                    "project_id": pid,
                    "sequence_id": wt_sid,
                    "start": 250,
                    "end": 251,
                    "replacement": "G",
                    "save_to_project_id": pid,
                    "construct_name": "Mut_A250G",
                    "save_primers_to_library": True,
                    "generate_frozen_report": True,
                    "sanger_reads": [{"name": "Sanger_F", "read": sanger_read}],
                    "whole_plasmid_text": f">WP_Consensus\n{mut_seq}\n",
                },
                "save_as_plan": True,
                "include_report_html": False,
            },
        )
        assert res["verify"]["evidence_mode"] == "combined_sanger_and_whole_plasmid"
        assert res["verify"]["target_edit_confirmed"] is True
        assert res["verify"]["verdict"] == "verified_computational_match"
        assert len(res["verify"]["archived_evidence_runs"]) == 2
        assert {r["kind"] for r in res["verify"]["archived_evidence_runs"]} == {"sanger_assembly", "whole_plasmid"}
        assert res["verify"]["frozen_report"]["report_id"]
        assert res["saved_plan"]["plan_id"]

        # Verify persisted primer pair, frozen report, and plan contents + ZIP
        pairs = c.get(f"{BASE}/projects/{pid}/primer-pairs").json()["items"]
        assert len(pairs) >= 1
        reps = c.get(f"{BASE}/projects/{pid}/reports").json()["items"]
        assert len(reps) >= 1

        plan_id = res["saved_plan"]["plan_id"]
        plan = c.get(f"{BASE}/projects/{pid}/plans/{plan_id}").json()
        assert len(plan["linked_sequences"]) >= 1
        assert len(plan["linked_primer_pairs"]) >= 1
        linked_todo_ids = {t["linked_evidence_run_id"] for t in plan["todo_list"] if t.get("linked_evidence_run_id")}
        assert len(linked_todo_ids) == 2

        # Plan distribution ZIP must contain the mutant construct FASTA & GenBank!
        zip_resp = c.get(f"{BASE}/projects/{pid}/plans/{plan_id}/export?format=zip")
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = zf.namelist()
            assert any(n.startswith("sequences/") and n.endswith(".fasta") for n in names)
            assert any(n.startswith("sequences/") and n.endswith(".gb") for n in names)


# ---------------------------------------------------------------------------
# F15: Golden Gate internal Type IIS site exposes machine-readable readiness & strict_gate
# ---------------------------------------------------------------------------

def test_f15_golden_gate_internal_type_iis_execution_readiness_and_strict_gate():
    # Valid 120 bp CDS containing an internal BsaI recognition site (GGTCTC)
    cds_with_bsai = "ATGGCTAGCGGTCTCGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTTAA"
    # Draft mode (strict_gate=False): saves/completes with warn + blocked_requires_action
    draft = pipelines.run_gene_to_plasmid(
        pipelines.GeneToPlasmidInput.model_validate({
            "gene_name": "BsaI_Site_Gene",
            "dna_cds": cds_with_bsai,
            "vector_preset_id": "puc19",
            "cloning_method": "golden_gate",
            "golden_gate_enzyme": "BsaI",
            "strict_gate": False,
        }),
        store=None,
    )
    assert draft["execution_readiness"] == "blocked_requires_action"
    assert "INTERNAL_TYPE_IIS_SITE_DETECTED_DOMESTICATION_REQUIRED" in draft["blocking_warnings"]
    assert draft["overall_status"] == "warn"

    # Strict gate mode: fails loudly
    strict = pipelines.run_gene_to_plasmid(
        pipelines.GeneToPlasmidInput.model_validate({
            "gene_name": "BsaI_Site_Gene",
            "dna_cds": cds_with_bsai,
            "vector_preset_id": "puc19",
            "cloning_method": "golden_gate",
            "golden_gate_enzyme": "BsaI",
            "strict_gate": True,
        }),
        store=None,
    )
    assert strict["execution_readiness"] == "blocked_requires_action"
    assert strict["overall_status"] == "failed"


# ---------------------------------------------------------------------------
# F16: GFF3 circular topology roundtrip & spec-compliant origin-spanning feature
# ---------------------------------------------------------------------------

def test_f16_gff3_circular_topology_and_origin_spanning_roundtrip(tmp_path):
    dna = "ACGT" * 50  # 200 bp
    with _client(tmp_path) as c:
        pid = _create_project(c, "GFF3Circular")
        imp = c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "text": dna, "name": "Circ200", "topology": "circular",
        })
        assert imp.status_code == 201
        sid = imp.json()["records"][0]["id"]

        # Export GFF3 -> must emit Is_circular=true
        gff_exp = c.get(f"{BASE}/sequences/{sid}/export?format=gff3")
        assert gff_exp.status_code == 200
        gff_text = gff_exp.content.decode("utf-8")
        assert "Is_circular=true" in gff_text

        # Re-import WITHOUT topology override -> must preserve topology == "circular"!
        reimp = c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "gff3", "text": gff_text, "name": "Circ200_Reimported",
        })
        assert reimp.status_code == 201, reimp.text
        assert reimp.json()["records"][0]["topology"] == "circular"

        # GFF3 spec-compliant circular origin-spanning feature (start=190, end=230 on 200 bp circle)
        origin_gff = (
            "##gff-version 3\n"
            "##sequence-region CircSpec 1 200\n"
            "CircSpec\tTest\tregion\t1\t200\t.\t+\t.\tID=CircSpec;Is_circular=true\n"
            "CircSpec\tTest\tCDS\t190\t230\t.\t+\t0\tID=ori_cds;Name=OriginSpanCDS\n"
            "##FASTA\n"
            ">CircSpec\n"
            f"{dna}\n"
        )
        r_ori = c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "gff3", "text": origin_gff})
        assert r_ori.status_code == 201, r_ori.text
        rec_ori = r_ori.json()["records"][0]
        assert rec_ori["topology"] == "circular"
        assert len(rec_ori["features"]) == 1
        feat = rec_ori["features"][0]
        assert feat["operator"] == "join"
        assert [(s["start"], s["end"]) for s in feat["segments"]] == [(189, 200), (0, 30)]


# ---------------------------------------------------------------------------
# F17: Gel sizing per-lane missing / extra / ambiguous band detection & PNG CLI guard
# ---------------------------------------------------------------------------

def test_f17_gel_sizing_per_lane_missing_extra_ambiguous_and_raw_png_cli_error(tmp_path, monkeypatch, capsys):
    # Perfect log10 linear calibration: y = 100 + (4 - log10(bp)) * 100
    def _y(bp: float) -> float:
        return round(100.0 + (4.0 - math.log10(bp)) * 100.0, 2)

    gel_res = gel_sizing.calibrate_and_size_gel(
        gel_sizing.GelSizeInput.model_validate({
            "well_y": 20.0,
            "calibration_method": "log_linear",
            "markers": [
                {"y": _y(3000), "size_bp": 3000},
                {"y": _y(1500), "size_bp": 1500},
                {"y": _y(1000), "size_bp": 1000},
                {"y": _y(500), "size_bp": 500},
            ],
            "samples": [
                {"lane": "Lane1", "y": _y(1000), "label": "BandA"},
                {"lane": "Lane1", "y": _y(995), "label": "BandB_dup"},
                {"lane": "Lane1", "y": _y(250), "label": "BandC_extrap"},
            ],
            "expected_bands_bp": [1000, 1500],
            "tolerance_percent": 10.0,
        })
    )
    assert len(gel_res["lane_assessments"]) == 1
    la = gel_res["lane_assessments"][0]
    assert la["missing_expected_bands_bp"] == [1500]
    assert len(la["extra_unexpected_bands"]) == 2
    assert len(la["ambiguous_matches"]) == 1
    assert len(la["extrapolated_bands"]) == 1
    assert la["lane_status"] == "mismatch"
    assert {"MISSING_EXPECTED_BANDS", "EXTRA_UNEXPECTED_BANDS", "AMBIGUOUS_EXPECTED_MATCH",
            "ONE_OR_MORE_SAMPLE_BANDS_OUTSIDE_MARKER_RANGE_EXTRAPOLATED"} <= set(gel_res["warnings"])
    assert len(gel_res["provenance"]["input_sha256"]) == 64

    # CLI gel-size --spec raw.png fails cleanly with INVALID_GEL_SPEC (never UnicodeDecodeError)
    fake_png = tmp_path / "gel.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd")
    rc, _out, err = _run_cli(monkeypatch, capsys, tmp_path, ["gel-size", "--spec", str(fake_png)])
    assert rc == 1
    assert "INVALID_GEL_SPEC" in err


# ---------------------------------------------------------------------------
# F18, F19, F20, F21 & T05/T40: Raw instrument ZIP + archived preflight + .omlp plans + oversize warning + input boundaries
# ---------------------------------------------------------------------------

def test_f18_mixed_zip_raw_rdml_source_artifact_and_atomic_rejection(tmp_path):
    rdml_bytes = _build_rdml_zip(_dual_ref_rdml_xml())
    ab1_bytes = _trace()
    mapping = {
        "experiment": "exp1",
        "run": "run1",
        "reference_assays": ["REF1", "REF2"],
        "calibrator_sample_id": "CAL",
        "assume_equal_doubling": True,
        "reference_stability_confirmed": True,
    }
    # 1. Unmapped raw .rdml in mixed ZIP -> atomically rejected (0 rows written)
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("read.ab1", ab1_bytes)
        zf.writestr("plate.rdml", rdml_bytes)

    # 2. Manifest-mapped .rdml + .ab1 in mixed ZIP -> succeeds AND preserves byte-exact .rdml at /artifacts/source
    good_buf = io.BytesIO()
    with zipfile.ZipFile(good_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("read.ab1", ab1_bytes)
        zf.writestr("plate.rdml", rdml_bytes)
        zf.writestr("manifest.json", json.dumps({
            "schema_version": 1,
            "files": [
                {"filename": "read.ab1", "label": "Sanger1"},
                {"filename": "plate.rdml", "label": "RDML_Plate", "mapping": mapping},
            ],
        }))
    good_zip = good_buf.getvalue()

    with _client(tmp_path) as c:
        pid = _create_project(c, "MixedInstruments")
        assert c.post(f"{BASE}/projects/{pid}/lab-import/preview", content=bad_buf.getvalue(),
                      headers={"Content-Type": "application/zip"}).status_code == 422
        assert c.get(f"{BASE}/projects/{pid}/evidence-runs").json()["total"] == 0

        pre = c.post(f"{BASE}/projects/{pid}/lab-import/preview", content=good_zip,
                     headers={"Content-Type": "application/zip"})
        assert pre.status_code == 200, pre.text
        com = c.post(
            f"{BASE}/projects/{pid}/lab-import/commit",
            content=good_zip,
            headers={"Content-Type": "application/zip", lab_import.HEADER: pre.json()["sha256"]},
        )
        assert com.status_code == 201, com.text
        rdml_run = next(r for r in com.json()["runs"] if r["kind"] == "qpcr")
        assert "source" in rdml_run["artifacts"]
        dl = c.get(rdml_run["artifacts"]["source"])
        assert dl.status_code == 200
        assert dl.content == rdml_bytes
        assert sha256(dl.content) == rdml_run["provenance"]["source_sha256"]

    # Batch preflight inspects heterogeneous instrument files without writing
    pf = lab_import.preflight_instrument_batch([("read.ab1", ab1_bytes), ("plate.rdml", rdml_bytes), ("photo.png", b"\x89PNG\r\n\x1a\n")])
    assert pf["ready_count"] == 1 and pf["needs_mapping_count"] == 1 and pf["invalid_count"] == 1
    assert pf["batch_valid_with_mapping"] is False


@pytest.mark.parametrize("link_mode", ["current", "plate-only", "legacy-plate-only"])
def test_f20_omlp_archive_preserves_experiment_plans_todos_and_raw_sources(tmp_path, link_mode):
    src_ws, dst_ws = tmp_path / "src_ws", tmp_path / "dst_ws"
    rdml_bytes = _build_rdml_zip(_dual_ref_rdml_xml())
    with _client(src_ws) as c_src:
        pid = _create_project(c_src, "PortableWithPlans")
        # Run qPCR pipeline with RDML + archive + save plan
        plan_resp = c_src.post(
            f"{BASE}/projects/{pid}/plans/from-pipeline",
            json={
                "pipeline": "qpcr-assay-to-qc",
                "title": "Migrated qPCR Plan",
                "params": {
                    "stage": "qc",
                    "rdml_base64": base64.b64encode(rdml_bytes).decode("ascii"),
                    "rdml_selection": {
                        "experiment": "exp1",
                        "run": "run1",
                        "reference_assays": ["REF1", "REF2"],
                        "calibrator_sample_id": "CAL",
                        "assume_equal_doubling": True,
                        "reference_stability_confirmed": True,
                    },
                },
            },
        )
        assert plan_resp.status_code == 200, plan_resp.text
        orig_plan = plan_resp.json()
        orig_plate = orig_plan["plate_layouts"][0]
        eid = orig_plate["linked_evidence_run_id"]
        todo = next(item for item in orig_plan["todo_list"] if item.get("linked_evidence_run_id") == eid)
        if link_mode != "current":
            removed = c_src.delete(f"{BASE}/projects/{pid}/plans/{orig_plan['plan_id']}/todos/{todo['id']}")
            assert removed.status_code == 200, removed.text
        pkg = c_src.get(f"{BASE}/projects/{pid}/sequence-package?include_archive=true")
        assert pkg.status_code == 200, pkg.text
        envelope = pkg.json()
        payload = envelope["payload"]
        plan_record = payload["archive"]["plans"][0]
        if link_mode == "legacy-plate-only":
            # Older exporters indexed only the to-do links, which have been removed here.
            plan_record.pop("evidence_links")
            envelope["sha256"] = sha256(canonical(payload))
        else:
            assert plan_record["evidence_links"] == {eid: 0}
        raw_omlp = canonical(envelope).encode()

    with _client(dst_ws) as c_dst:
        pre = c_dst.post(f"{BASE}/sequence-packages/preview", content=raw_omlp,
                         headers={"Content-Type": "application/octet-stream"})
        assert pre.status_code == 200, pre.text
        pre_json = pre.json()
        assert pre_json["evidence_count"] == 1 and pre_json["plan_count"] == 1
        assert "excluded_components" in pre_json and "full_workspace_migration_hint" in pre_json

        imp = c_dst.post(
            f"{BASE}/sequence-packages/import",
            content=raw_omlp,
            headers={
                "Content-Type": "application/octet-stream",
                "X-OpenMolLab-Package-SHA256": pre_json["package_sha256"],
            },
        )
        assert imp.status_code == 201, imp.text
        new_pid = imp.json()["project"]["id"]
        restored_plans = c_dst.get(f"{BASE}/projects/{new_pid}/plans").json()
        assert restored_plans["count"] == 1
        restored_plan = c_dst.get(f"{BASE}/projects/{new_pid}/plans/{restored_plans['items'][0]['plan_id']}").json()
        assert restored_plan["title"] == orig_plan["title"]
        assert restored_plan["plan_sha256"] != orig_plan["plan_sha256"]
        restored_payload = {key: value for key, value in restored_plan.items() if key != "plan_sha256"}
        assert restored_plan["plan_sha256"] == sha256(canonical(restored_payload))

        # Restore all navigable evidence references and keep original instrument bytes.
        restored_ev = c_dst.get(f"{BASE}/projects/{new_pid}/evidence-runs").json()["items"][0]
        assert restored_ev["id"] != eid
        linked_ids = [t["linked_evidence_run_id"] for t in restored_plan["todo_list"] if t.get("linked_evidence_run_id")]
        assert linked_ids == ([restored_ev["id"]] if link_mode == "current" else [])
        restored_plate = restored_plan["plate_layouts"][0]
        assert restored_plate["plate_csv"] == orig_plate["plate_csv"]
        unresolved = "PORTABLE_PLAN_EVIDENCE_LINKS_UNRESOLVED" in restored_plan["warnings"]
        if link_mode == "legacy-plate-only":
            assert unresolved
            assert restored_plate["linked_evidence_run_id"] == eid
        else:
            assert not unresolved
            assert restored_plate["linked_evidence_run_id"] == restored_ev["id"]
        src_dl = c_dst.get(restored_ev["artifacts"]["source"])
        assert src_dl.status_code == 200 and src_dl.content == rdml_bytes


def test_f19_f21_and_t05_t40_workflow_archived_preflight_oversize_and_input_boundaries(tmp_path, monkeypatch):
    # T05/T40: Non-qPCR domain files return unsupported_input_type without writing conversion-prompt.md or out-dir
    cases = [
        ("tabula_muris_facs.csv", b"plate.barcode,mouse.id,subtissue,cell_ontology_class\nMAA001,3_10_M,Marrow,B cell\n", "single_cell_or_facs_metadata"),
        ("reads.fastq", b"@read1\nACGTACGTACGT\n+\nIIIIIIIIIIII\n", "sequencing_fastq"),
        ("matrix.mtx", b"%%MatrixMarket matrix coordinate integer general\n3 3 2\n1 1 5\n", "single_cell_matrix"),
        ("elisa_plate.csv", b"Well,Sample,OD450,OD570,Absorbance\nA1,Std1,1.82,0.05,1.77\n", "elisa_or_plate_reader_absorbance"),
        ("gel_photo.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image_or_gel_photo"),
    ]
    for fname, content, expected_mod in cases:
        fpath = tmp_path / fname
        fpath.write_bytes(content)
        out_dir = tmp_path / f"out_{fname}"
        ns = SimpleNamespace(
            source=fpath, out_dir=out_dir, project_name="Test", project=None,
            mapping=None, converted=None, allow_ai_converted=False, expect_source_sha256=None,
            new_batch=False, require_quantification=False,
        )
        res = terminal_workflow.run(tmp_path / "ws_unused", ns)
        assert res["status"] == "unsupported_input_type", f"{fname}: {res}"
        assert res["detected_modality"] == expected_mod
        assert not out_dir.exists()

    # F19: Archived project fails BEFORE creating --out-dir so the path remains clean for retry
    qpcr_path = tmp_path / "valid.json"
    qpcr_path.write_bytes(_qpcr_file())
    out_archived = tmp_path / "out_archived"
    fake_pid = "a" * 32

    class _ArchivedClient:
        def request(self, method, path, body=None, content_type=None, headers=None):
            if method == "GET" and path == f"/projects/{fake_pid}":
                return json.dumps({"id": fake_pid, "name": "Frozen", "archived": 1}).encode()
            raise AssertionError(f"Unexpected call: {method} {path}")

    from contextlib import contextmanager

    @contextmanager
    def _fake_archived_ws(_root):
        yield _ArchivedClient()

    monkeypatch.setattr(terminal_workflow, "running_workspace", _fake_archived_ws)
    ns_arch = SimpleNamespace(
        source=qpcr_path, out_dir=out_archived, project_name=None, project=fake_pid,
        mapping=None, converted=None, allow_ai_converted=False, expect_source_sha256=None,
        new_batch=False, require_quantification=False,
    )
    with pytest.raises(ValueError, match="PROJECT_ARCHIVED"):
        terminal_workflow.run(tmp_path / "ws_arch", ns_arch)
    assert not out_archived.exists()

    # F21: Portable .omlp export failure (413) surfaces completed_with_export_warnings + hot-backup fallback
    out_big = tmp_path / "out_oversize"
    run_id = "b" * 32

    class _OversizePkgClient:
        def request(self, method, path, body=None, content_type=None, headers=None):
            if method == "POST" and path == "/projects":
                return json.dumps({"id": fake_pid, "name": "Big", "archived": 0}).encode()
            if path.endswith("/lab-import/preview"):
                return json.dumps({"sha256": "0" * 64, "count": 1, "files": []}).encode()
            if path.endswith("/lab-import/commit"):
                return json.dumps({
                    "sha256": "0" * 64, "count": 1, "created_count": 1, "reused_count": 0,
                    "runs": [{"id": run_id, "detail_url": f"/projects/{fake_pid}/evidence-runs/{run_id}"}],
                }).encode()
            if path.endswith(f"/evidence-runs/{run_id}"):
                return json.dumps({
                    "id": run_id, "kind": "qpcr", "label": "plate",
                    "result": {"analysis": {"groups": [], "controls": [], "flags": [], "comparisons": []}},
                }).encode()
            if "sequence-package" in path:
                raise ValueError("HTTP 413 PROJECT_ARCHIVE_TOO_LARGE: Project archive exceeds 6 MiB; use workspace backup.")
            raise AssertionError(f"Unexpected call: {method} {path}")

    @contextmanager
    def _fake_big_ws(_root):
        yield _OversizePkgClient()

    monkeypatch.setattr(terminal_workflow, "running_workspace", _fake_big_ws)
    ns_big = SimpleNamespace(
        source=qpcr_path, out_dir=out_big, project_name="Big", project=None,
        mapping=None, converted=None, allow_ai_converted=False, expect_source_sha256=None,
        new_batch=False, require_quantification=False,
    )
    summary = terminal_workflow.run(tmp_path / "ws_big", ns_big)
    assert summary["status"] == "completed_with_export_warnings"
    assert summary["stage_statuses"]["portable_package"] == "failed_size_limit"
    assert "hot-backup --run" in summary["package_status"]["recommended_fallback"]


# ---------------------------------------------------------------------------
# Real-Paper Audit Regressions: Journal RDML ZIP member name, uncompressed RDML XML in workflow, viral ss-RNA GenBank
# ---------------------------------------------------------------------------

def test_real_paper_regressions_nonstandard_rdml_zip_xml_workflow_and_viral_ss_rna_genbank(tmp_path):
    # 1. Journal/BMC Bioinformatics style RDML ZIP whose single root XML is NOT literally 'rdml_data.xml'
    xml_body = _dual_ref_rdml_xml()
    journal_buf = io.BytesIO()
    with zipfile.ZipFile(journal_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("12859_2021_4306_MOESM6_ESM.xml", xml_body.encode("utf-8"))
    journal_zip = journal_buf.getvalue()

    listed = lab_instruments.list_rdml(journal_zip)
    assert listed["container"] == "zip" and listed["experiments"][0]["id"] == "exp1"
    conv = lab_instruments.convert_rdml(
        journal_zip,
        experiment="exp1",
        run="run1",
        reference_assays=["REF1", "REF2"],
        calibrator_sample_id="CAL",
        assume_equal_doubling=True,
        reference_stability_confirmed=True,
    )
    assert len(conv["measurement"]["wells"]) == 12

    # Security invariant still rejects path traversal in nonstandard RDML ZIP
    evil_buf = io.BytesIO()
    with zipfile.ZipFile(evil_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../escape.xml", xml_body.encode("utf-8"))
    with pytest.raises(ValueError):
        lab_instruments.list_rdml(evil_buf.getvalue())

    # 2. terminal_workflow recognizes BOTH uncompressed RDML .xml AND single-XML RDML .zip archives (needs_mapping, not needs_conversion!)
    raw_xml_path = tmp_path / "12859_2021_4306_MOESM6_ESM.xml"
    raw_xml_path.write_bytes(xml_body.encode("utf-8"))
    raw_zip_path = tmp_path / "12859_2021_4306_MOESM6_ESM.zip"
    raw_zip_path.write_bytes(journal_zip)
    for src_path in (raw_xml_path, raw_zip_path):
        ns_rdml = SimpleNamespace(
            source=src_path, out_dir=tmp_path / f"out_{src_path.name}", project_name="RDMLCheck", project=None,
            mapping=None, converted=None, allow_ai_converted=False, expect_source_sha256=None,
            new_batch=False, require_quantification=False,
        )
        res_rdml = terminal_workflow.run(tmp_path / "ws_unused2", ns_rdml)
        assert res_rdml["status"] == "needs_mapping", f"{src_path.name}: {res_rdml}"

    # 3. Viral ss-RNA GenBank record (like NCBI SARS-CoV-2 NC_045512.2) imports cleanly as cDNA T with warning
    viral_gb = (
        "LOCUS       NC_045512               60 bp ss-RNA     linear   VRL 18-JUL-2020\n"
        "DEFINITION  Synthetic viral ss-RNA test record.\n"
        "ACCESSION   NC_045512\n"
        "VERSION     NC_045512.2\n"
        "FEATURES             Location/Qualifiers\n"
        "     CDS             1..60\n"
        "                     /gene=\"N\"\n"
        "ORIGIN\n"
        "        1 atgtctgata atggacccca aaatcagcga aatgcacccc gcattacgtt tggtggaccc\n"
        "//\n"
    )
    with _client(tmp_path) as c:
        pid = _create_project(c, "ViralRNA")
        resp = c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "genbank", "text": viral_gb})
        assert resp.status_code == 201, resp.text
        rec = resp.json()["records"][0]
        assert rec["length"] == 60 and rec["topology"] == "linear"
        assert any(w.startswith("RNA_GENBANK_IMPORTED_AS_CDNA_T") for w in rec["warnings"])

    # 4. CrisprEditInput accepts RNA spacer notation (U/u) copied from sgRNA papers/orders and normalizes U -> T
    from openmollab.sanger import CrisprEditInput
    rna_guide_input = CrisprEditInput(
        control_ab1_base64="QUJJRgAAAAAAAAAAAAAA",
        edited_ab1_base64="QUJJRgAAAAAAAAAAAAAA",
        guide_sequence="aaccaguugcaggcgcccca",
    )
    assert rna_guide_input.guide_sequence == "AACCAGTTGCAGGCGCCCCA"


# ---------------------------------------------------------------------------
# Lifecycle & CLI Help Regressions: --help formatting + orphan sidecar watchdog
# ---------------------------------------------------------------------------

def test_cli_help_formats_cleanly_for_root_and_all_subcommands():
    import subprocess
    import sys

    root_help = subprocess.run(
        [sys.executable, "-m", "openmollab.cli", "--help"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert root_help.returncode == 0, root_help.stderr
    assert "ivt-mrna-qc" in root_help.stdout

    # Also verify every registered subparser formats help without unescaped '%' format crashes.
    import argparse

    from openmollab import conversion_cli, design_cli, local_cli, terminal_workflow

    parser = argparse.ArgumentParser(prog="openmollab")
    sub = parser.add_subparsers(dest="command", required=True)
    local_cli.add_commands(sub)
    conversion_cli.add_commands(sub)
    terminal_workflow.options(sub)
    design_cli.add_commands(sub)
    assert len(sub.choices) >= 75
    assert parser.format_help()
    for name, subparser in sub.choices.items():
        rendered = subparser.format_help()
        assert name in rendered


def test_serve_parent_watchdog_exits_on_stdin_eof_and_reports_workspace_lock(tmp_path):
    import subprocess
    import sys
    import time

    ws = tmp_path / "watchdog_ws"
    proc = subprocess.Popen(
        [sys.executable, "-m", "openmollab.cli", "--data-dir", str(ws), "serve", "--port", "0", "--watch-stdin"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stderr is not None
        ready_line = ""
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            line = proc.stderr.readline()
            if "OpenMolLab ready at http://127.0.0.1:" in line:
                ready_line = line
                break
            if proc.poll() is not None:
                break
        assert ready_line, f"Server failed to become ready (rc={proc.poll()})"

        # A second serve instance on the same workspace must exit cleanly with rc=2 and WORKSPACE_LOCKED
        dup = subprocess.run(
            [sys.executable, "-m", "openmollab.cli", "--data-dir", str(ws), "serve", "--port", "0"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert dup.returncode == 2 and "WORKSPACE_LOCKED" in dup.stderr

        # Simulate parent GUI force-quit (SIGKILL): OS closes stdin write end -> sidecar must self-exit cleanly
        assert proc.stdin is not None
        proc.stdin.close()
        rc = proc.wait(timeout=6.0)
        assert rc == 0

        # Lock and session files must be released cleanly immediately after watchdog exit
        assert not (ws / "session-token").exists()
        assert not (ws / "session-endpoint.json").exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)



