"""Contract and end-to-end regression tests for OpenMolLab automated molecular biology pipelines."""
from __future__ import annotations

import base64
import io
import json
import math
import os
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openmollab.app import create_app
from openmollab.bio import reverse_complement
from openmollab.presets import get_preset_vector_record

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_BIN = REPO_ROOT / "tools" / "openmollab-local"
MCP_BIN = REPO_ROOT / "tools" / "openmollab-mcp"
AUTH_HEADERS = {"Authorization": "Bearer pipeline-test-token"}


def _make_ab1(
    seq: str,
    *,
    phred: list[int] | None = None,
    het_sites: dict[int, tuple[str, float]] | None = None,
) -> bytes:
    seq = seq.upper()
    n = len(seq)
    qs = phred if phred is not None else [42] * n
    step = 10
    n_samples = n * step + 20
    peaks = [10 + i * step for i in range(n)]
    order = "GATC"
    ch = {b: [12] * n_samples for b in "ACGT"}
    het = het_sites or {}
    for i, base in enumerate(seq):
        pk = peaks[i]
        primary_h = 1800
        for d in range(-3, 4):
            if 0 <= pk + d < n_samples:
                w = max(0.0, 1.0 - abs(d) * 0.28)
                ch[base][pk + d] = max(ch[base][pk + d], int(primary_h * w))
        if i in het:
            sec_b, ratio = het[i]
            sec_h = int(primary_h * ratio)
            for d in range(-3, 4):
                if 0 <= pk + d < n_samples:
                    w = max(0.0, 1.0 - abs(d) * 0.28)
                    ch[sec_b][pk + d] = max(ch[sec_b][pk + d], int(sec_h * w))

    entries: list[tuple[bytes, int, int, int, int, bytes]] = [
        (b"PBAS", 2, 2, 1, n, seq.encode("ascii")),
        (b"PCON", 2, 2, 1, n, bytes(qs)),
        (b"PLOC", 2, 4, 2, n, struct.pack(f">{n}h", *peaks)),
        (b"FWO_", 1, 2, 1, 4, order.encode("ascii")),
    ]
    for idx, base in enumerate(order, start=9):
        entries.append((b"DATA", idx, 4, 2, n_samples, struct.pack(f">{n_samples}h", *ch[base])))

    payload_buf = bytearray()
    dir_entries = bytearray()
    data_base = 128
    for tag, num, etype, esize, nelem, data in entries:
        size = len(data)
        if size <= 4:
            val_off = struct.unpack(">I", data.ljust(4, b"\x00"))[0]
        else:
            val_off = data_base + len(payload_buf)
            payload_buf.extend(data)
        dir_entries.extend(struct.pack(">4sI2H4I", tag, num, etype, esize, nelem, size, val_off, 0))

    dir_offset = data_base + len(payload_buf)
    header = bytearray(128)
    header[0:4] = b"ABIF"
    struct.pack_into(">H", header, 4, 101)
    struct.pack_into(">4sI2H4I", header, 6, b"tdir", 1, 1023, 28, len(entries), len(dir_entries), dir_offset, 0)
    return bytes(header) + bytes(payload_buf) + bytes(dir_entries)


def _make_xlsx(sheet_name: str, rows: list[list[object]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        row_xml = []
        for r_idx, row in enumerate(rows, start=1):
            cells = []
            for c_idx, val in enumerate(row):
                ref = f"{chr(ord('A') + c_idx)}{r_idx}"
                if isinstance(val, (int, float)):
                    cells.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
                else:
                    s_val = str(val).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{s_val}</t></is></c>')
            row_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>',
        )
    return buf.getvalue()


def _make_rdml_zip(wells: list[tuple[str, str, str, str, float | None, float | None]]) -> bytes:
    samples = {sid: role for _, sid, _, role, _, _ in wells}
    targets = sorted({tar for _, _, tar, _, _, _ in wells})
    sample_xml = "".join(f'<sample id="{sid}"><type>{role}</type></sample>' for sid, role in samples.items())
    target_xml = "".join(f'<target id="{tar}"><type>toi</type></target>' for tar in targets)
    react_xml = []
    for wid, sid, tar, _role, cq, mt in wells:
        cq_tag = f"<cq>{cq}</cq>" if cq is not None else "<cq>-1</cq>"
        mt_tag = f"<meltTemp>{mt}</meltTemp>" if mt is not None else ""
        react_xml.append(f'<react id="{wid}"><sample id="{sid}"/><data><tar id="{tar}"/>{cq_tag}{mt_tag}</data></react>')
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rdml xmlns="http://www.rdml.org" version="1.3">'
        f"{sample_xml}{target_xml}"
        f'<experiment id="exp1"><run id="run1">{"".join(react_xml)}</run></experiment>'
        "</rdml>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("rdml_data.xml", xml.encode())
    return buf.getvalue()


def _make_melt_curve(well_id: str, peak_tm: float) -> dict:
    pts = []
    t = 65.0
    while t <= 95.01:
        f = 10000.0 / (1.0 + math.exp((t - peak_tm) / 0.9))
        pts.append({"temperature_c": round(t, 2), "fluorescence": round(f + 120.0, 2)})
        t += 0.5
    return {"well_id": well_id, "points": pts}


def _cli_env(data_dir: Path) -> dict[str, str]:
    return {**os.environ, "OPENMOLLAB_PYTHON": sys.executable, "OPENMOLLAB_DATA_DIR": str(data_dir)}


@pytest.mark.contract
def test_pipeline_gene_to_plasmid_all_cloning_methods_and_sanitization(tmp_path):
    app = create_app(tmp_path, "pipeline-test-token", start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/pipelines", headers=AUTH_HEADERS).json()["count"] == 3
        caps = client.get("/api/v1/capabilities", headers=AUTH_HEADERS).json()
        assert caps["pipelines"]["available"] is True

        pid = client.post("/api/v1/projects", headers=AUTH_HEADERS, json={"name": "G2P"}).json()["id"]

        # 1. Gibson into preset pET-28a(+) with His6 N-tag -> preserves vector features + CDS + lineage + full seq plan
        r_gib = client.post(
            "/api/v1/pipelines/gene-to-plasmid",
            headers=AUTH_HEADERS,
            json={
                "gene_name": "MiniGFP",
                "protein_sequence": "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTLTYGVQCFSRYPDHMKQ",
                "host": "ecoli",
                "n_term_tag": "his6",
                "vector_preset_id": "pet28a",
                "cloning_method": "gibson",
                "save_to_project_id": pid,
            },
        )
        assert r_gib.status_code == 200
        g_body = r_gib.json()
        assert g_body["validation"] == "untested"
        assert g_body["overview"]["predicted_seq_coverage_1x_fraction"] >= 0.95
        saved_id = g_body["overview"]["saved_sequence"]["id"]
        seq_rec = client.get(f"/api/v1/sequences/{saved_id}", headers=AUTH_HEADERS).json()
        assert len(seq_rec["features"]) >= 5
        assert any(f["type"] == "CDS" and f["qualifiers"].get("label") == ["MiniGFP"] for f in seq_rec["features"])
        lin = client.get(f"/api/v1/sequences/{saved_id}/lineage", headers=AUTH_HEADERS).json()
        assert len(lin["edges"]) >= 2

        # 2. Restriction ligation into pUC19 auto-domesticates chosen MCS enzymes out of insert CDS
        r_rl = client.post(
            "/api/v1/pipelines/gene-to-plasmid",
            headers=AUTH_HEADERS,
            json={
                "gene_name": "VHH_Binder",
                "protein_sequence": "MQVQLVESGGGLVQAGGSLRLSCAASGRTFSSYAMGWFRQAPGKEREFVAAISWSGGSTYYADSVKGRFTISRDNAKNTVYL",
                "host": "ecoli",
                "vector_preset_id": "puc19",
                "cloning_method": "restriction_ligation",
            },
        )
        assert r_rl.status_code == 200
        rl_body = r_rl.json()
        assert not rl_body["cloning_assembly"]["internal_insert_cuts"]["enzyme_5p"]
        assert not rl_body["cloning_assembly"]["internal_insert_cuts"]["enzyme_3p"]
        assert rl_body["sequencing_plan"]["universal_count"] >= 1

        # 3. Golden Gate on linear vector + formula injection & HTML XSS escape checks
        lin_vec = (
            "ACGTCTGACTGGATCCGATCGATCGTTGCATGCTAGCTAGCATCGATCGTAGCTAGCGATCGATGCTAGCTGACTGATCG"
            "GCTAGCATGCATGCTAGCTAGCTGATCGATCGATGCTAGCTAGCATCGATCGTAGCTAGCGATCGATGCTAGCTGACTGA"
        )
        r_gg = client.post(
            "/api/v1/pipelines/gene-to-plasmid",
            headers=AUTH_HEADERS,
            json={
                "gene_name": "=SUM(A1:A2)<script>x()</script>",
                "protein_sequence": "MKLAVSTGHRFDEWQPNYCMKLAVSTGHRFDEWQPNYC",
                "host": "human",
                "vector_sequence": lin_vec,
                "vector_topology": "linear",
                "cloning_method": "golden_gate",
                "golden_gate_enzyme": "BsaI",
            },
        )
        assert r_gg.status_code == 200
        gg_body = r_gg.json()
        assert gg_body["overview"]["construct_topology"] == "linear"
        assert "\"'=SUM(A1:A2)" in gg_body["primers_csv"]
        assert "<script>" not in gg_body["report_html"]
        assert "&lt;script&gt;" in gg_body["report_html"]


@pytest.mark.contract
def test_pipeline_mutagenesis_to_verify_positive_and_adversarial(tmp_path):
    app = create_app(tmp_path, "pipeline-test-token", start_worker=False)
    puc19 = get_preset_vector_record("puc19")
    wt_seq = puc19["sequence"]
    edit_s, edit_e = 600, 603
    mut_cod = "GCG" if wt_seq[edit_s:edit_e] != "GCG" else "GAT"
    expected_mut = wt_seq[:edit_s] + mut_cod + wt_seq[edit_e:]
    fwd_core = expected_mut[420:820]

    with TestClient(app, base_url="http://127.0.0.1") as client:
        pid = client.post("/api/v1/projects", headers=AUTH_HEADERS, json={"name": "MutVerify"}).json()["id"]
        wt_sid = client.post(
            f"/api/v1/projects/{pid}/sequences/from-vector/puc19",
            headers=AUTH_HEADERS,
            json={"name": "pUC19_WT"},
        ).json()["record"]["id"]

        # 1. Full Sanger .ab1 with realistic noisy Q6 dye-blob 5'/3' tails full of secondary peaks -> PASSES cleanly!
        tail = "ACGT" * 6 + "A"
        dirty_seq = tail + fwd_core + tail
        dirty_q = [6] * 25 + [42] * len(fwd_core) + [6] * 25
        tail_hets = {i: ("T" if dirty_seq[i] != "T" else "G", 0.45) for i in list(range(3, 12)) + list(range(len(dirty_seq) - 12, len(dirty_seq) - 3))}
        ab1_dirty_b64 = base64.b64encode(_make_ab1(dirty_seq, phred=dirty_q, het_sites=tail_hets)).decode("ascii")

        r_full = client.post(
            "/api/v1/pipelines/mutagenesis-to-verify",
            headers=AUTH_HEADERS,
            json={
                "stage": "full",
                "project_id": pid,
                "sequence_id": wt_sid,
                "start": edit_s,
                "end": edit_e,
                "replacement": mut_cod,
                "save_to_project_id": pid,
                "construct_name": "pUC19_Mut600",
                "sanger_reads": [{"name": "DirtyTails", "base64_ab1": ab1_dirty_b64}],
                "archive_evidence": True,
            },
        )
        assert r_full.status_code == 200
        full_body = r_full.json()
        assert full_body["overall_status"] == "ok"
        assert full_body["verify"]["verdict"] == "verified_computational_match"
        assert full_body["verify"]["trace_qc"][0]["raw_heterozygous_peak_count"] >= 10
        assert full_body["verify"]["trace_qc"][0]["heterozygous_peak_count"] == 0
        assert full_body["verify"]["archived_evidence_run"] is not None
        mut_sid = full_body["design"]["mutagenesis"]["saved_sequence"]["id"]

        # 2. Off-target substitution in Sanger read -> failed_off_target_mutations
        bad_b = "A" if fwd_core[40] != "A" else "G"
        ab1_off_b64 = base64.b64encode(_make_ab1(fwd_core[:40] + bad_b + fwd_core[41:])).decode("ascii")
        r_off = client.post(
            "/api/v1/pipelines/mutagenesis-to-verify",
            headers=AUTH_HEADERS,
            json={
                "stage": "verify",
                "expected_project_id": pid,
                "expected_sequence_id": mut_sid,
                "expected_edit_start": edit_s,
                "expected_edit_end": edit_e,
                "sanger_reads": [{"name": "OffTarget", "base64_ab1": ab1_off_b64}],
                "archive_evidence": False,
            },
        )
        assert r_off.status_code == 200
        assert r_off.json()["verify"]["verdict"] == "failed_off_target_mutations"
        assert r_off.json()["verify"]["off_target_variant_count"] == 1

        # 3. True heterozygous mixed clone inside trimmed high-quality core -> failed_mixed_peaks_or_frameshift
        core_hets = {180 + k: ("T" if fwd_core[180 + k] != "T" else "C", 0.42) for k in range(6)}
        ab1_mix_b64 = base64.b64encode(_make_ab1(fwd_core, het_sites=core_hets)).decode("ascii")
        r_mix = client.post(
            "/api/v1/pipelines/mutagenesis-to-verify",
            headers=AUTH_HEADERS,
            json={
                "stage": "verify",
                "expected_project_id": pid,
                "expected_sequence_id": mut_sid,
                "expected_edit_start": edit_s,
                "expected_edit_end": edit_e,
                "sanger_reads": [{"name": "Mixed", "base64_ab1": ab1_mix_b64}],
                "archive_evidence": False,
            },
        )
        assert r_mix.status_code == 200
        assert r_mix.json()["verify"]["verdict"] == "failed_mixed_peaks_or_frameshift"
        assert r_mix.json()["verify"]["mixed_clone_or_het_peaks_detected"] is True

        # 4. Whole-plasmid rotated reverse-complement FASTQ -> verified_computational_match + archived
        rot_rc = reverse_complement(expected_mut[777:] + expected_mut[:777])
        fq_ok = f"@rot_rc\n{rot_rc}\n+\n{'I' * len(rot_rc)}\n"
        r_wp = client.post(
            "/api/v1/pipelines/mutagenesis-to-verify",
            headers=AUTH_HEADERS,
            json={
                "stage": "verify",
                "expected_project_id": pid,
                "expected_sequence_id": mut_sid,
                "expected_edit_start": edit_s,
                "expected_edit_end": edit_e,
                "whole_plasmid_text": fq_ok,
                "archive_evidence": True,
            },
        )
        assert r_wp.status_code == 200
        assert r_wp.json()["verify"]["verdict"] == "verified_computational_match"
        assert r_wp.json()["verify"]["archived_evidence_run"]["kind"] == "whole_plasmid"

        # 5. Pure deletion verification rejects WT unmutated read
        wt_b64 = base64.b64encode(_make_ab1(wt_seq[420:820])).decode("ascii")
        r_del_wt = client.post(
            "/api/v1/pipelines/mutagenesis-to-verify",
            headers=AUTH_HEADERS,
            json={
                "stage": "full",
                "project_id": pid,
                "sequence_id": wt_sid,
                "start": edit_s,
                "end": edit_e,
                "replacement": "",
                "sanger_reads": [{"name": "WT_Read", "base64_ab1": wt_b64}],
                "archive_evidence": False,
            },
        )
        assert r_del_wt.status_code == 200
        assert r_del_wt.json()["verify"]["verdict"] == "failed_target_edit_not_confirmed"


@pytest.mark.contract
def test_pipeline_qpcr_assay_to_qc_full_degraded_and_melt_deviation(tmp_path):
    app = create_app(tmp_path, "pipeline-test-token", start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        pid = client.post("/api/v1/projects", headers=AUTH_HEADERS, json={"name": "qPCRPipe"}).json()["id"]

        # 1. Stage A design on multi-exon NM_001101.5 with exon junction + TaqMan probe
        r_des = client.post(
            "/api/v1/pipelines/qpcr-assay-to-qc",
            headers=AUTH_HEADERS,
            json={
                "stage": "design",
                "catalog_accession": "NM_001101.5",
                "name": "ACTB_Assay",
                "require_exon_junction": True,
                "pick_internal_oligo": True,
                "product_min": 75,
                "product_max": 180,
            },
        )
        assert r_des.status_code == 200
        theo_tm = r_des.json()["design"]["theoretical_amplicon_tm_c"]
        assert isinstance(theo_tm, float)
        assert r_des.json()["design"]["selected_pair"]["probe"]

        # 2. Full Stage A+B with .xlsx plate + matching melt curve + MIQE standard curve -> frozen report!
        xlsx_b64 = base64.b64encode(
            _make_xlsx(
                "Results",
                [
                    ["Well", "Sample", "Target", "Role", "Cq"],
                    ["A1", "Ctrl", "GAPDH", "sample", 18.2],
                    ["A2", "Ctrl", "GAPDH", "sample", 18.4],
                    ["A3", "Ctrl", "ACTB_Assay", "sample", 20.1],
                    ["A4", "Ctrl", "ACTB_Assay", "sample", 20.3],
                    ["B1", "Drug", "GAPDH", "sample", 18.3],
                    ["B2", "Drug", "GAPDH", "sample", 18.5],
                    ["B3", "Drug", "ACTB_Assay", "sample", 18.1],
                    ["B4", "Drug", "ACTB_Assay", "sample", 18.2],
                    ["C1", "NTC", "ACTB_Assay", "ntc", "Undetermined"],
                    ["C2", "NTC", "GAPDH", "ntc", "Undetermined"],
                ],
            )
        ).decode("ascii")
        r_full = client.post(
            "/api/v1/pipelines/qpcr-assay-to-qc",
            headers=AUTH_HEADERS,
            json={
                "stage": "full",
                "catalog_accession": "NM_001101.5",
                "name": "ACTB_Assay",
                "require_exon_junction": True,
                "pick_internal_oligo": True,
                "product_min": 75,
                "product_max": 180,
                "save_to_project_id": pid,
                "xlsx_base64": xlsx_b64,
                "xlsx_mapping": {
                    "sheet": "Results",
                    "header_row": 1,
                    "columns": {"well_id": "Well", "sample_id": "Sample", "assay": "Target", "kind": "Role", "cq": "Cq"},
                    "settings": {
                        "reference_assay": "GAPDH",
                        "calibrator_sample_id": "Ctrl",
                        "reference_stability_confirmed": True,
                        "assume_equal_doubling": True,
                        "qc": {"min_detected_replicates": 2, "require_ntc": True},
                    },
                },
                "melt_curves": [_make_melt_curve("A3", theo_tm + 0.2)],
                "standard_curve": {
                    "levels": [
                        {"quantity": 10000, "cq": [15.0, 15.1]},
                        {"quantity": 1000, "cq": [18.32, 18.38]},
                        {"quantity": 100, "cq": [21.65, 21.70]},
                        {"quantity": 10, "cq": [24.98, 25.02]},
                    ]
                },
                "archive_evidence": True,
                "generate_frozen_report": True,
            },
        )
        assert r_full.status_code == 200
        fb = r_full.json()
        assert fb["qc"]["qc_status"] == "pass"
        assert fb["qc"]["melt_tm_comparisons"][0]["within_tolerance"] is True
        assert fb["qc"]["frozen_report"]["report_id"]
        rep_resp = client.get(f"/api/v1/reports/{fb['qc']['frozen_report']['report_id']}?format=json", headers=AUTH_HEADERS)
        assert rep_resp.status_code == 200
        assert len(rep_resp.json()["measured_evidence"]) == 1

        # 3. Melt peak deviating > 3 C from theoretical Tm -> QC fail flagged
        r_bad_melt = client.post(
            "/api/v1/pipelines/qpcr-assay-to-qc",
            headers=AUTH_HEADERS,
            json={
                "stage": "qc",
                "expected_amplicon_tm_c": theo_tm,
                "melt_tm_tolerance_c": 3.0,
                "xlsx_base64": xlsx_b64,
                "xlsx_mapping": {
                    "sheet": "Results",
                    "header_row": 1,
                    "columns": {"well_id": "Well", "sample_id": "Sample", "assay": "Target", "kind": "Role", "cq": "Cq"},
                    "settings": {"reference_assay": "GAPDH", "calibrator_sample_id": "Ctrl", "assume_equal_doubling": True},
                },
                "melt_curves": [_make_melt_curve("A3", 71.0)],
                "archive_evidence": False,
            },
        )
        assert r_bad_melt.status_code == 200
        assert r_bad_melt.json()["qc"]["qc_status"] == "fail"
        assert r_bad_melt.json()["qc"]["melt_tm_comparisons"][0]["within_tolerance"] is False

        # 4. Unsatisfiable primer constraints -> graceful degraded status (never 500)
        r_deg = client.post(
            "/api/v1/pipelines/qpcr-assay-to-qc",
            headers=AUTH_HEADERS,
            json={
                "stage": "design",
                "name": "PolyA_Impossible",
                "sequence": "A" * 160,
                "product_min": 70,
                "product_max": 120,
                "tm_min": 65.0,
                "tm_opt": 68.0,
                "tm_max": 70.0,
            },
        )
        assert r_deg.status_code == 200
        assert r_deg.json()["overall_status"] == "degraded"
        assert "NO_PRIMER_CANDIDATES_FOUND" in r_deg.json()["warnings"]

        # 5. Multi-isoform RT-PCR + RDML ZIP closed loop
        ex1 = "ATGGCGACCCTGGAAGCGCTGAAAGCGTACCTGGATGAGCTGAACCGCCAGATCAAAGATCTGGCGAAAGGCCTGAGCAA"
        ex2 = "CTGACCGGCTACGTGAAGCGCTTCCAGGAGATCGCCAAGCAGCTGAACAGCGGCTTCGACGAGCTGATCGAGCGCTTCAT"
        ex3 = "GTGGTGAGCCTGCTGACCACCGAGGCGCTGGGCCAGGAGCTGAACAAGCTGCTGGACAGCCTGAAGCAGTACGTGCGCAA"
        rdml_b64 = base64.b64encode(
            _make_rdml_zip([
                ("A1", "Ctrl", "REF1", "unkn", 19.0, 82.0),
                ("A2", "Ctrl", "REF1", "unkn", 19.1, 82.1),
                ("A3", "Ctrl", "ISO_A", "unkn", 22.0, None),
                ("A4", "Ctrl", "ISO_A", "unkn", 22.2, None),
                ("B1", "Drug", "REF1", "unkn", 19.0, 82.0),
                ("B2", "Drug", "REF1", "unkn", 19.2, 82.0),
                ("B3", "Drug", "ISO_A", "unkn", 20.0, None),
                ("B4", "Drug", "ISO_A", "unkn", 20.1, None),
            ])
        ).decode("ascii")
        r_iso = client.post(
            "/api/v1/pipelines/qpcr-assay-to-qc",
            headers=AUTH_HEADERS,
            json={
                "stage": "full",
                "name": "ISO_A",
                "isoforms": [
                    {"name": "Long", "sequence": ex1 + ex2 + ex3},
                    {"name": "Short", "sequence": ex1 + ex3},
                ],
                "isoform_mode": "specific",
                "target_isoform_index": 0,
                "product_min": 60,
                "product_max": 220,
                "save_to_project_id": pid,
                "rdml_base64": rdml_b64,
                "rdml_selection": {
                    "experiment": "exp1",
                    "run": "run1",
                    "reference_assay": "REF1",
                    "calibrator_sample_id": "Ctrl",
                    "reference_stability_confirmed": True,
                    "assume_equal_doubling": True,
                },
                "archive_evidence": True,
                "generate_frozen_report": True,
            },
        )
        assert r_iso.status_code == 200
        assert r_iso.json()["qc"]["qc_status"] == "pass"
        assert r_iso.json()["qc"]["frozen_report"]["report_id"]


@pytest.mark.contract
def test_pipelines_archived_project_409_and_cli_mcp_parity(tmp_path):
    data_dir = tmp_path / "ws"
    app = create_app(data_dir, "pipeline-test-token", start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        arch_pid = client.post("/api/v1/projects", headers=AUTH_HEADERS, json={"name": "ArchivedProj"}).json()["id"]
        assert client.patch(
            f"/api/v1/projects/{arch_pid}", headers=AUTH_HEADERS, json={"expected_revision": 1, "archived": True}
        ).status_code == 200

        for path, payload in (
            (
                "/api/v1/pipelines/gene-to-plasmid",
                {"protein_sequence": "MKLAVSTGHRFDEWQPNYCMKLAVSTGHRFDEWQPNYC", "vector_preset_id": "puc19", "save_to_project_id": arch_pid},
            ),
            (
                "/api/v1/pipelines/mutagenesis-to-verify",
                {"stage": "design", "vector_preset_id": "puc19", "start": 600, "end": 603, "replacement": "GCG", "save_to_project_id": arch_pid},
            ),
            (
                "/api/v1/pipelines/qpcr-assay-to-qc",
                {"stage": "design", "catalog_accession": "NM_001101.5", "save_to_project_id": arch_pid},
            ),
        ):
            resp = client.post(path, headers=AUTH_HEADERS, json=payload)
            assert resp.status_code == 409
            assert resp.json()["error"]["code"] == "PROJECT_ARCHIVED"

    # CLI parity: pipeline list + gene-to-plasmid --out-dir + archived guard
    out_dir = tmp_path / "cli_out"
    p_cli = subprocess.run(
        [
            str(CLI_BIN), "--data-dir", str(data_dir), "pipeline", "gene-to-plasmid",
            "--gene-name", "CliDemo",
            "--protein", "MKLAVSTGHRFDEWQPNYCMKLAVSTGHRFDEWQPNYC",
            "--vector-preset", "puc19",
            "--cloning-method", "gibson",
            "--out-dir", str(out_dir),
        ],
        capture_output=True, text=True, timeout=60, env=_cli_env(data_dir), check=True,
    )
    cli_doc = json.loads(p_cli.stdout)
    assert cli_doc["pipeline"] == "gene-to-plasmid"
    assert (out_dir / "pipeline-report.html").is_file()
    assert (out_dir / "primers.csv").is_file()

    # MCP parity: run_pipeline tool works and returns structured error on archived project
    req = (
        json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "run_pipeline",
                "arguments": {
                    "pipeline": "qpcr-assay-to-qc",
                    "params": {"stage": "design", "catalog_accession": "NM_001101.5", "save_to_project_id": arch_pid},
                },
            },
        })
        + "\n"
    )
    p_mcp = subprocess.run(
        [str(MCP_BIN), "--data-dir", str(data_dir)],
        input=req, capture_output=True, text=True, timeout=60, env=_cli_env(data_dir), check=True,
    )
    reply = json.loads(p_mcp.stdout.splitlines()[0])
    assert reply["result"]["isError"] is True
    assert "PROJECT_ARCHIVED" in reply["result"]["content"][0]["text"]
