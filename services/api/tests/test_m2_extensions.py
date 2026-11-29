"""Milestone M2 end-to-end regression tests:
1. Sanger secondary-peak heterozygous/mixed-clone detection, CRISPR ICE/TIDE NNLS deconvolution, and assembly report embedding
2. qPCR melt Savitzky-Golay smoothing + baseline correction + theoretical Tm, multi-ref geometric mean, bio-group stats, 96/384 heatmap
3. Construct cloning lineage + v4->v5->v6 incremental SQLite migration + wet-lab 96/384 plate SVG/CSV, Opentrons CSV, thermocycler card
4. Local CLI and MCP tool parity for all M2 capabilities
"""
from __future__ import annotations

import base64
import csv
import io
import json
import math
import sqlite3
import struct
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from openmollab import bio, cli, jobs, mcp_server, reports, schema, thermo
from openmollab.storage import Store
from test_backend import BASE, add, client, ok, project, wait

pytestmark = pytest.mark.contract


def _make_ab1(
    seq: str,
    *,
    phred: list[int] | None = None,
    channel_matrix: np.ndarray | None = None,
    step: int = 4,
    primary_height: int = 1000,
) -> bytes:
    """Synthesize a valid ABIF 1.01 binary with exact ACGT channel peak intensities."""
    seq = seq.upper()
    n = len(seq)
    positions = [i * step + 2 for i in range(n)]
    sample_count = n * step + 4
    qual = phred if phred is not None else [40] * n
    base_to_idx = {"A": 0, "C": 1, "G": 2, "T": 3}

    if channel_matrix is None:
        mat = np.zeros((n, 4), dtype=float)
        for i, b in enumerate(seq):
            if b in base_to_idx:
                mat[i, base_to_idx[b]] = 1.0
    else:
        mat = np.asarray(channel_matrix, dtype=float)

    channels: dict[str, list[int]] = {b: [8] * sample_count for b in "ACGT"}
    for i, pk in enumerate(positions):
        for b, col in base_to_idx.items():
            amp = round(float(mat[i, col]) * primary_height)
            if amp > 0:
                channels[b][pk] = max(channels[b][pk], amp)
                if pk - 1 >= 0:
                    channels[b][pk - 1] = max(channels[b][pk - 1], amp // 2)
                if pk + 1 < sample_count:
                    channels[b][pk + 1] = max(channels[b][pk + 1], amp // 2)

    order = b"GATC"
    entries = [
        (b"FWO_", 1, 2, 1, order),
        (b"PBAS", 2, 2, 1, seq.encode("ascii")),
        (b"PLOC", 2, 4, 2, struct.pack(f">{n}h", *positions)),
        (b"PCON", 2, 2, 1, bytes(qual)),
    ]
    for number, base in enumerate("GATC", 9):
        entries.append((b"DATA", number, 4, 2, struct.pack(f">{sample_count}h", *channels[base])))

    header_size, entry_size = 128, 28
    size = entry_size * len(entries)
    root = struct.pack(">4sIHHIIII", b"tdir", 1, 1023, entry_size, len(entries), size, header_size, 0)
    header = (b"ABIF" + struct.pack(">H", 101) + root).ljust(header_size, b"\0")
    directory = bytearray()
    payload = bytearray()
    for name, num, kind, width, data in entries:
        if len(data) > 4:
            address = struct.pack(">I", header_size + size + len(payload))
            payload.extend(data)
        else:
            address = data.ljust(4, b"\0")
        directory.extend(struct.pack(">4sIHHII", name, num, kind, width, len(data) // width, len(data)))
        directory.extend(address + bytes(4))
    return bytes(header + directory + payload)


# ---------------------------------------------------------------------------
# 1. Sanger Secondary Peaks, CRISPR ICE/TIDE Deconvolution & Assembly Report
# ---------------------------------------------------------------------------


def test_sanger_secondary_peaks_and_mixed_clone_threshold(tmp_path):
    seq = "ACGTACGTACGTAACGTACGTACGTACGTACGTACGTACG"
    base_to_idx = {"A": 0, "C": 1, "G": 2, "T": 3}
    mat = np.zeros((len(seq), 4), dtype=float)
    for i, b in enumerate(seq):
        mat[i, base_to_idx[b]] = 1.0
    # Inject a 23% secondary peak (A=1000, G=230) at base index 12 (A)
    mat[12, base_to_idx["G"]] = 0.23
    single_het_ab1 = _make_ab1(seq, channel_matrix=mat)

    # Inject a dense cluster of 6 secondary peaks within 10 bp to emulate mixed clones / indels
    mixed_mat = mat.copy()
    for idx in (18, 20, 21, 23, 25, 27):
        alt = (base_to_idx[seq[idx]] + 1) % 4
        mixed_mat[idx, alt] = 0.45
    mixed_ab1 = _make_ab1(seq, channel_matrix=mixed_mat)

    with client(tmp_path, False) as c:
        res_default = ok(c.post(f"{BASE}/quality/sanger/trace", files={"file": ("het.ab1", single_het_ab1)}))
        assert res_default["secondary_peak_ratio_threshold"] == 0.20
        assert res_default["heterozygous_peak_count"] == 1
        hp = res_default["heterozygous_peaks"][0]
        assert hp["base_index"] == 12
        assert hp["primary_base"] == "A" and hp["secondary_base"] == "G" and hp["iupac_code"] == "R"
        assert hp["secondary_ratio"] == pytest.approx(0.23, abs=0.01)
        assert res_default["mixed_clone_detected"] is False

        # Raising threshold above 0.23 filters out the secondary peak
        res_strict = ok(c.post(
            f"{BASE}/quality/sanger/trace?secondary_peak_ratio=0.30",
            files={"file": ("het.ab1", single_het_ab1)},
        ))
        assert res_strict["heterozygous_peak_count"] == 0

        res_mixed = ok(c.post(f"{BASE}/quality/sanger/trace", files={"file": ("mixed.ab1", mixed_ab1)}))
        assert res_mixed["mixed_clone_detected"] is True
        assert "MIXED_CLONE_OR_INDEL_DECONVOLUTION_SUGGESTED" in res_mixed["warnings"]


def test_crispr_sanger_editing_deconvolution_forward_and_reverse(tmp_path):
    # Deterministic, non-repetitive 170-bp WT sequence (rich entropy for unambiguous NNLS decomposition)
    wt_seq = (
        "GCTAGTCATGCAACTGGAATCGGTTACCATGACCTGGAACTAGTCGGATC"  # 0..50
        "CGTACGTAGCTGATCGTAGC"                                # 50..70 (20-nt SpCas9 guide; cut at 67)
        "TGGCACTTGACGTAAGCTTCGATGCCATAGTCGTAACCTAGGCTATGCCA"  # 70..120 (PAM=TGG at 70..73)
        "GTTAGCCTGAACGTATCGATGCTAGTCACGTTAGCGATCGTACGTTAGCA"  # 120..170
    )
    guide = wt_seq[50:70]
    cut_pos = 67
    base_to_idx = {"A": 0, "C": 1, "G": 2, "T": 3}

    wt_mat = np.zeros((len(wt_seq), 4), dtype=float)
    for i, b in enumerate(wt_seq):
        wt_mat[i, base_to_idx[b]] = 1.0

    # Construct exact mixed-allele edited electropherogram:
    # 30% WT (0 bp) + 45% (-1 bp deletion) + 25% (+1 bp insertion of 'A' at cut_pos)
    del1_seq = wt_seq[:cut_pos] + wt_seq[cut_pos + 1:] + "C"
    ins1_seq = (wt_seq[:cut_pos] + "A" + wt_seq[cut_pos:])[:len(wt_seq)]
    edit_mat = np.zeros((len(wt_seq), 4), dtype=float)
    for i in range(len(wt_seq)):
        edit_mat[i, base_to_idx[wt_seq[i]]] += 0.30
        edit_mat[i, base_to_idx[del1_seq[i]]] += 0.45
        edit_mat[i, base_to_idx[ins1_seq[i]]] += 0.25
    # Dominant base calls for PBAS2
    idx_to_base = "ACGT"
    edit_calls = "".join(idx_to_base[int(np.argmax(edit_mat[i]))] for i in range(len(wt_seq)))

    wt_ab1 = _make_ab1(wt_seq, channel_matrix=wt_mat)
    edit_ab1_fwd = _make_ab1(edit_calls, channel_matrix=edit_mat)

    # Also build a reverse-strand edited trace (reversed rows + complemented ACGT channels)
    rev_edit_calls = bio.reverse_complement(edit_calls)
    rev_edit_mat = edit_mat[::-1][:, [3, 2, 1, 0]]
    edit_ab1_rev = _make_ab1(rev_edit_calls, channel_matrix=rev_edit_mat)

    with client(tmp_path, False) as c:
        res_fwd = ok(c.post(f"{BASE}/quality/sanger/crispr-edit", json={
            "control_ab1_base64": base64.b64encode(wt_ab1).decode("ascii"),
            "edited_ab1_base64": base64.b64encode(edit_ab1_fwd).decode("ascii"),
            "guide_sequence": guide,
        }))
        assert res_fwd["validation"] == "untested"
        assert res_fwd["edited_orientation"] == "forward"
        assert res_fwd["model_fit_r_squared"] > 0.95
        assert res_fwd["editing_efficiency_percent"] == pytest.approx(70.0, abs=4.0)
        assert res_fwd["wild_type_percent"] == pytest.approx(30.0, abs=4.0)
        assert res_fwd["knockout_frameshift_percent"] == pytest.approx(70.0, abs=4.0)
        assert res_fwd["upstream_mean_discordance"] < 0.05
        assert res_fwd["downstream_mean_discordance"] > 0.20
        by_indel = {row["indel_bp"]: row["percent"] for row in res_fwd["indel_distribution"]}
        assert by_indel[-1] == pytest.approx(45.0, abs=4.0)
        assert by_indel[1] == pytest.approx(25.0, abs=4.0)
        assert "IN_SILICO_SANGER_DECONVOLUTION_APPROXIMATION" in res_fwd["limitations"]

        res_rev = ok(c.post(f"{BASE}/quality/sanger/crispr-edit", json={
            "control_ab1_base64": base64.b64encode(wt_ab1).decode("ascii"),
            "edited_ab1_base64": base64.b64encode(edit_ab1_rev).decode("ascii"),
            "guide_sequence": guide,
        }))
        assert res_rev["edited_orientation"] == "reverse"
        assert res_rev["model_fit_r_squared"] > 0.95
        assert res_rev["editing_efficiency_percent"] == pytest.approx(70.0, abs=4.0)

        # Unknown guide cleanly rejected
        bad = c.post(f"{BASE}/quality/sanger/crispr-edit", json={
            "control_ab1_base64": base64.b64encode(wt_ab1).decode("ascii"),
            "edited_ab1_base64": base64.b64encode(edit_ab1_fwd).decode("ascii"),
            "guide_sequence": "TTTTTTTTTTTTTTTTTTTT",
        })
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "GUIDE_NOT_FOUND_IN_CONTROL"


def test_sanger_assembly_archive_and_report_embedding(tmp_path):
    ref_seq = (
        "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAG"
        "TGGAGAGGGTGAAGGTGATGCTACATACGGAAAGCTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTT"
    )
    fwd_ab1 = _make_ab1(ref_seq[:115])
    rev_ab1 = _make_ab1(bio.reverse_complement(ref_seq[70:]))

    with client(tmp_path, False) as c:
        pid = project(c)
        seq = ok(add(c, pid, format="raw", text=ref_seq, name="GFP_fragment"), 201)["records"][0]
        store = Store(tmp_path)
        design = jobs.submit(store, "primer_design", pid, {"template": {"revision": 1, "name": "GFP_fragment", "sha256": seq["sha256"]}})
        job = jobs.claim(store)
        jobs.finalize(store, job, result={"candidates": [{"forward": {"sequence": ref_seq[:20]}, "reverse": {"sequence": bio.reverse_complement(ref_seq[-20:])}}]})
        run_id = ok(c.get(design["status_url"]))["run_id"]
        cand_id = ok(c.get(f"{BASE}/runs/{run_id}/candidates"))["items"][0]["id"]
        pair_id = ok(c.post(f"{BASE}/projects/{pid}/primer-pairs", json={"design_run_id": run_id, "candidate_id": cand_id}), 201)["saved_pair_id"]

        archived = ok(c.post(f"{BASE}/projects/{pid}/evidence-runs/sanger-assembly", json={
            "sequence_id": seq["id"],
            "revision": 1,
            "reads": [
                {"name": "fwd_read", "base64_ab1": base64.b64encode(fwd_ab1).decode("ascii")},
                {"name": "rev_read", "base64_ab1": base64.b64encode(rev_ab1).decode("ascii")},
            ],
            "label": "Bidirectional construct check",
            "saved_pair_id": pair_id,
        }), 201)
        assert archived["kind"] == "sanger_assembly"
        assert archived["saved_pair_id"] == pair_id

        queued = ok(c.post(f"{BASE}/projects/{pid}/reports", json={
            "saved_pair_id": pair_id,
            "evidence_run_ids": [archived["id"]],
        }), 202)
        rep_job = jobs.claim(store)
        jobs.finalize(store, rep_job, result=reports.render_report(rep_job["payload"]["snapshot"], store))
        rep_id = wait(c, queued)["report_id"]

        rep_json = ok(c.get(f"{BASE}/reports/{rep_id}"))
        assert rep_json["experimental_status"] == "untested"
        assert len(rep_json["measured_evidence"]) == 1
        assert rep_json["measured_evidence"][0]["kind"] == "sanger_assembly"
        rep_html = c.get(f"{BASE}/reports/{rep_id}?format=html").text
        assert archived["result_sha256"] in rep_html


# ---------------------------------------------------------------------------
# 2. qPCR Melt SG Smoothing + Theory Tm & Multi-Ref / Bio Stats / Plate Heatmap
# ---------------------------------------------------------------------------


def test_melt_curve_sg_smoothing_baseline_and_theoretical_tm(tmp_path):
    amplicon = (
        "GCTAGTCATGCAACTGGAATCGGTTACCATGACCTGGAACTAGTCGGATCCGTACGTAGCTGATCGTAGCTGGCACTTGACGTAAGCTTCG"
        "ATGCCATAGTCGTAACCTAGGCTATGCCA"
    )
    theo = thermo.predict_amplicon_thermo(amplicon)
    pred_tm = theo["amplicon_tm_c"]
    assert pred_tm is not None

    # Synthetic Boltzmann melt curve centered at pred_tm with linear drift and high-frequency measurement jitter
    temps = [65.0 + 0.5 * i for i in range(61)]  # 65.0 .. 95.0 C
    points = []
    for i, t in enumerate(temps):
        sigmoid = 2000.0 / (1.0 + math.exp((t - pred_tm) / 0.85))
        drift = -4.0 * (t - 65.0)
        noise = 14.0 if (i % 2 == 0) else -14.0
        points.append({"temperature_c": t, "fluorescence": round(600.0 + sigmoid + drift + noise, 4)})

    with client(tmp_path, False) as c:
        raw_only = ok(c.post(f"{BASE}/quality/qpcr/melt", json={"curves": [{"well_id": "A1", "points": points}]}))
        assert raw_only["smoothing_enabled"] is False
        assert raw_only["curves"][0]["smoothed_derivative"] is None
        assert "NO_BASELINE_OR_SMOOTHING" in raw_only["limitations"]

        enhanced = ok(c.post(f"{BASE}/quality/qpcr/melt", json={
            "curves": [{"well_id": "A1", "points": points}],
            "enable_smoothing": True,
            "sg_window": 7,
            "sg_polyorder": 2,
            "baseline_correction": True,
            "expected_amplicon_sequence": amplicon,
        }))
        assert enhanced["smoothing_enabled"] is True
        assert enhanced["baseline_correction_enabled"] is True
        assert "SAVITZKY_GOLAY_SMOOTHED_DERIVATIVE_APPLIED" in enhanced["limitations"]
        assert enhanced["theoretical_amplicon"]["amplicon_tm_c"] == pred_tm

        c0 = enhanced["curves"][0]
        assert len(c0["intervals"]) == len(points) - 1  # raw output preserved
        assert len(c0["smoothed_derivative"]) == len(points)
        assert len(c0["smoothed_peaks"]) >= 1
        assert abs(c0["smoothed_peaks"][0]["temperature_c"] - pred_tm) <= 0.8
        comp = c0["theoretical_comparison"]
        assert comp["source"] == "smoothed"
        assert comp["within_3c"] is True
        assert abs(comp["delta_tm_c"]) <= 0.8


def test_qpcr_multi_ref_biological_stats_and_plate_heatmap(tmp_path):
    # 3 Control bio replicates (Ctrl_1..3) vs 3 Treated bio replicates (Trt_1..3), 2 technical wells each, 2 reference genes
    wells = []
    ctrl_data = [
        ("Ctrl_1", "A", 25.0, 20.0, 22.0),
        ("Ctrl_2", "B", 25.2, 20.1, 21.9),
        ("Ctrl_3", "C", 24.8, 19.9, 22.1),
    ]
    trt_data = [
        ("Trt_1", "D", 22.0, 20.0, 22.0),
        ("Trt_2", "E", 22.1, 20.0, 22.0),
        ("Trt_3", "F", 21.9, 20.0, 22.0),
    ]
    for sample_id, row, tgt, actb, gapdh in ctrl_data + trt_data:
        wells.extend([
            {"well_id": f"{row}1", "sample_id": sample_id, "assay": "TARGET", "cq": tgt - 0.05, "melt_peaks_c": [83.2]},
            {"well_id": f"{row}2", "sample_id": sample_id, "assay": "TARGET", "cq": tgt + 0.05, "melt_peaks_c": [83.3]},
            {"well_id": f"{row}3", "sample_id": sample_id, "assay": "ACTB", "cq": actb - 0.04, "melt_peaks_c": [81.5]},
            {"well_id": f"{row}4", "sample_id": sample_id, "assay": "ACTB", "cq": actb + 0.04, "melt_peaks_c": [81.5]},
            {"well_id": f"{row}5", "sample_id": sample_id, "assay": "GAPDH", "cq": gapdh - 0.05, "melt_peaks_c": [84.0]},
            {"well_id": f"{row}6", "sample_id": sample_id, "assay": "GAPDH", "cq": gapdh + 0.05, "melt_peaks_c": [84.1]},
        ])
    wells.append({"well_id": "H12", "sample_id": "NTC", "assay": "TARGET", "kind": "ntc", "cq": None, "melt_peaks_c": []})

    payload = {
        "reference_assay": "ACTB",
        "reference_assays": ["ACTB", "GAPDH"],
        "calibrator_sample_id": "Ctrl_1",
        "biological_groups": {
            "Ctrl_1": "Control", "Ctrl_2": "Control", "Ctrl_3": "Control",
            "Trt_1": "Treated", "Trt_2": "Treated", "Trt_3": "Treated",
        },
        "control_biological_group": "Control",
        "reference_stability_confirmed": True,
        "assume_equal_doubling": True,
        "qc": {"min_detected_replicates": 2, "require_single_melt_peak": True},
        "wells": wells,
    }
    with client(tmp_path, False) as c:
        res = ok(c.post(f"{BASE}/quality/qpcr/experiment", json=payload))
        assert res["validation"] == "not_assessed"
        assert res["reference_assays_used"] == ["ACTB", "GAPDH"]
        comp_trt1 = next(item for item in res["comparisons"] if item["sample_id"] == "Trt_1")
        assert comp_trt1["reference_normalization"] == "geometric_mean_multi_reference"
        # Trt_1 TARGET=22.0, mean(ACTB=20.0, GAPDH=22.0)=21.0 => delta_cq = 1.0; Ctrl_1 delta_cq = 25.0 - 21.0 = 4.0 => ddCq = -3.0 => fold = 8.0
        assert comp_trt1["delta_cq"] == pytest.approx(1.0, abs=1e-4)
        assert comp_trt1["delta_delta_cq"] == pytest.approx(-3.0, abs=1e-4)
        assert comp_trt1["fold_change"] == pytest.approx(8.0, abs=1e-3)

        bio_stats = res["biological_statistics"]
        assert bio_stats is not None
        assert bio_stats["replicate_level"] == "independent_biological_samples"
        assert bio_stats["control_group"] == "Control"
        by_group = {g["group_name"]: g for g in bio_stats["group_summaries"]}
        assert by_group["Control"]["n_biological_replicates"] == 3
        assert by_group["Control"]["total_technical_wells"] == 6
        assert by_group["Treated"]["n_biological_replicates"] == 3
        assert by_group["Treated"]["total_technical_wells"] == 6

        contrast = bio_stats["contrasts"][0]
        assert contrast["control_group"] == "Control" and contrast["treatment_group"] == "Treated"
        assert contrast["n_control_biological"] == 3 and contrast["n_treatment_biological"] == 3
        assert contrast["estimated_fold_change"] == pytest.approx(8.0, rel=0.05)
        assert contrast["welch_p_value"] < 0.005
        assert contrast["mann_whitney_method"] == "exact"
        assert contrast["mann_whitney_p_value"] == pytest.approx(0.1, abs=1e-6)  # exact 2 / C(6,3) = 0.1
        assert contrast["ci95_fold_change"][0] < contrast["estimated_fold_change"] < contrast["ci95_fold_change"][1]

        plate = res["plate_layout"]
        assert plate["plate_format"] == "96" and plate["rows"] == 8 and plate["cols"] == 12
        assert plate["mapped_well_count"] == len(wells)
        ntc_cell = next(w for w in plate["wells"] if w["well_id"] == "H12")
        assert ntc_cell["qc_status"] == "control"

        # 384-well auto-detection check
        payload_384 = {**payload, "wells": [*wells[:-1], {**wells[-1], "well_id": "P24"}]}
        res_384 = ok(c.post(f"{BASE}/quality/qpcr/experiment", json=payload_384))
        assert res_384["plate_layout"]["plate_format"] == "384"
        assert res_384["plate_layout"]["rows"] == 16 and res_384["plate_layout"]["cols"] == 24


# ---------------------------------------------------------------------------
# 3. Incremental v4 -> v5 -> v6 Migration & Multi-Generation Construct Lineage
# ---------------------------------------------------------------------------


@pytest.mark.recovery
def test_v4_to_v6_incremental_migration_preserves_evidence_and_creates_lineage(tmp_path):
    db_path = tmp_path / "workspace.sqlite3"
    with sqlite3.connect(db_path) as db:
        for version, sql in enumerate(schema.MIGRATIONS[:4], start=1):
            db.executescript(sql)
            db.execute("INSERT INTO schema_migrations(version, applied_at) VALUES(?, '2026-11-27T00:00:00Z')", (version,))
        db.execute("PRAGMA user_version = 4")
        db.execute(
            "INSERT INTO projects(id,name,description,revision,created_at,archived) VALUES(?,?,?,?,?,?)",
            ("p_v4", "Legacy v4 project", "", 1, "2026-11-27T00:00:00Z", 0),
        )
        db.execute(
            """INSERT INTO evidence_runs
               (id,project_id,saved_pair_id,kind,label,filename,input_media_type,
                input_sha256,input_size,result_sha256,result_size,provenance_json,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "ev_v4", "p_v4", None, "qpcr", "v4 qPCR run", "run.json", "application/json",
                "a" * 64, 128, "b" * 64, 256, "{}", "2026-11-27T00:00:00Z",
            ),
        )

    store = Store(tmp_path)
    store.initialize()
    with store.tx() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        assert [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
        ev = db.execute("SELECT id, kind, label FROM evidence_runs WHERE id='ev_v4'").fetchone()
        assert ev is not None and ev["kind"] == "qpcr" and ev["label"] == "v4 qPCR run"
        tbl = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='construct_lineage'").fetchone()
        assert tbl is not None


def test_construct_cloning_lineage_multigeneration_and_restriction_cloning(tmp_path):
    vec_seq = (
        "GCTAGTCATGCAACTGGAATCGGTTACCATGACCTGGAACTAGTCGGATCGAATTC"
        "CGTACGTAGCTGATCGTAGCTGGCACTTGACGTAAGCTTCGGATCC"
        "ATGCCATAGTCGTAACCTAGGCTATGCCAGTTAGCCTGAACGTATCGATGCTAGTC"
    )
    ins_seq = (
        "ATGAAAGCAATTTTCGTACTGAAAGGTTGGTGGCGCACTTCCTGAAACGGGCAGTGTATTCACCATGCGTAAAGCAATCAGATACCCAGCC"
        "CGCCTAATGAGCGGGCTTTTTTTT"
    )
    with client(tmp_path, False) as c:
        pid = project(c)
        vec = ok(add(c, pid, format="raw", text=vec_seq, name="pBackbone", topology="circular"), 201)["records"][0]
        ins = ok(add(c, pid, format="raw", text=ins_seq, name="InsertGene", topology="linear"), 201)["records"][0]

        # Generation 1: Gibson assembly from two saved project parents
        gib = ok(c.post(f"{BASE}/tools/cloning/gibson", json={
            "parts": [
                {"name": "pBackbone", "project_id": pid, "sequence_id": vec["id"]},
                {"name": "InsertGene", "project_id": pid, "sequence_id": ins["id"]},
            ],
            "circular": True,
            "save_to_project_id": pid,
            "construct_name": "Construct_A",
        }))
        seq_a = gib["saved_sequence"]
        assert seq_a["lineage_id"]

        # Generation 2: Site-directed mutagenesis on Construct_A -> Construct_B
        mut = ok(c.post(f"{BASE}/tools/cloning/mutagenesis", json={
            "project_id": pid,
            "sequence_id": seq_a["id"],
            "start": 40,
            "end": 43,
            "replacement": "GCG",
            "save_to_project_id": pid,
            "construct_name": "Construct_B",
        }))
        seq_b = mut["saved_sequence"]
        assert seq_b["lineage_id"]

        # Restriction-ligation cloning from saved Vector + Insert -> Construct_C
        rc = ok(c.post(f"{BASE}/tools/cloning/restriction-ligation", json={
            "vector": {"name": "pBackbone", "project_id": pid, "sequence_id": vec["id"]},
            "insert": {"name": "InsertGene", "project_id": pid, "sequence_id": ins["id"]},
            "enzyme_5p": "EcoRI",
            "enzyme_3p": "BamHI",
            "save_to_project_id": pid,
            "construct_name": "Construct_C",
        }))
        seq_c = rc["saved_sequence"]
        assert seq_c["lineage_id"]

        # Query Construct_B lineage: 2-generation ancestor graph (Construct_A at depth 1, pBackbone & InsertGene at depth 2)
        lin_b = ok(c.get(f"{BASE}/sequences/{seq_b['id']}/lineage"))
        assert lin_b["lineage_record_count"] == 1
        assert lin_b["lineage_records"][0]["operation"] == "mutagenesis"
        assert len(lin_b["lineage_records"][0]["primers"]) >= 2
        anc_depths = {a["sequence_id"]: a["depth"] for a in lin_b["ancestors"] if a.get("sequence_id")}
        assert anc_depths[seq_a["id"]] == 1
        assert anc_depths[vec["id"]] == 2
        assert anc_depths[ins["id"]] == 2

        # Query Construct_A lineage: has both ancestors (pBackbone, InsertGene) AND descendant (Construct_B)
        lin_a = ok(c.get(f"{BASE}/sequences/{seq_a['id']}/lineage"))
        assert any(d["sequence_id"] == seq_b["id"] for d in lin_a["descendants"])

        # Query Construct_C lineage: operation == restriction_ligation
        lin_c = ok(c.get(f"{BASE}/sequences/{seq_c['id']}/lineage"))
        assert lin_c["lineage_records"][0]["operation"] == "restriction_ligation"
        assert len(lin_c["lineage_records"][0]["primers"]) == 2

        # Project-level lineage index contains all 3 derived constructs
        proj_lin = ok(c.get(f"{BASE}/projects/{pid}/lineage"))
        assert proj_lin["count"] == 3


# ---------------------------------------------------------------------------
# 4. Wet-Lab 96/384 Plate Layout (SVG/CSV), Opentrons CSV & Thermocycler Card
# ---------------------------------------------------------------------------


def test_wetlab_plate_layout_96_384_and_csv_injection_defense(tmp_path):
    with client(tmp_path, False) as c:
        res96 = ok(c.post(f"{BASE}/tools/wetlab/plate-layout", json={
            "title": "Plate <script>alert(1)</script>",
            "plate_format": "96",
            "fill_order": "row",
            "polymerase": "Q5",
            "anneal_tm_c": 64.0,
            "amplicon_length_bp": 1500,
            "samples": [
                {"sample_name": "=CMD|' /C calc'!A0", "assay_name": "+SUM(1,2)", "role": "sample", "replicates": 3, "notes": "＝1+1"},
                {"sample_name": "NTC_Ctrl", "assay_name": "TargetA", "role": "ntc", "replicates": 2},
            ],
        }))
        assert res96["validation"] == "untested"
        assert res96["plate_format"] == "96" and res96["used_well_count"] == 5
        assert res96["opentrons_transfer_count"] == 8  # 5 master mix + 3 template (NTC template_ul=0)

        # SVG must parse cleanly as strict XML with script tags escaped
        root_svg = ET.fromstring(res96["plate_svg"])
        assert root_svg.tag.endswith("svg")
        assert "<script>" not in res96["plate_svg"]

        # Verify CSV formula injection neutralization in BOTH plate_csv and opentrons_csv
        plate_rows = list(csv.DictReader(io.StringIO(res96["plate_csv"])))
        assert len(plate_rows) == 5
        assert plate_rows[0]["sample_name"].startswith("'")
        assert plate_rows[0]["assay_name"].startswith("'")
        assert plate_rows[0]["notes"].startswith("'")

        ot_rows = list(csv.DictReader(io.StringIO(res96["opentrons_csv"])))
        assert len(ot_rows) == 8
        tpl_rows = [r for r in ot_rows if r["dest_well"] == "A1" and "CMD" in r["reagent"]]
        assert len(tpl_rows) == 1 and tpl_rows[0]["reagent"].startswith("'")

        card = res96["thermocycler_card"]
        assert "default-src &#39;none&#39;" in card["html"]
        assert "<script>" not in card["html"]
        assert "Thermocycler Card" in card["markdown"]

        # 384-well layout with explicit bottom-right coordinate P24
        res384 = ok(c.post(f"{BASE}/tools/wetlab/plate-layout", json={
            "plate_format": "384",
            "samples": [{"sample_name": "HighThroughput1", "assay_name": "Panel", "well_ids": ["A1", "P24"]}],
        }))
        assert res384["rows"] == 16 and res384["cols"] == 24 and res384["capacity"] == 384
        assert [w["well_id"] for w in res384["wells"]] == ["A1", "P24"]
        assert ET.fromstring(res384["plate_svg"]).tag.endswith("svg")


# ---------------------------------------------------------------------------
# 5. CLI & MCP Parity Tests for M2 Capabilities
# ---------------------------------------------------------------------------


def test_m2_cli_and_mcp_end_to_end(tmp_path, capsys, monkeypatch):
    # Prepare synthetic files on disk for CLI and MCP invocation
    wt_seq = (
        "GCTAGTCATGCAACTGGAATCGGTTACCATGACCTGGAACTAGTCGGATC"
        "CGTACGTAGCTGATCGTAGCTGGCACTTGACGTAAGCTTCGATGCCATAG"
        "TCGTAACCTAGGCTATGCCAGTTAGCCTGAACGTATCGATGCTAGTCACG"
    )
    guide = wt_seq[50:70]
    cut_pos = 67
    base_to_idx = {"A": 0, "C": 1, "G": 2, "T": 3}
    wt_mat = np.zeros((len(wt_seq), 4), dtype=float)
    for i, b in enumerate(wt_seq):
        wt_mat[i, base_to_idx[b]] = 1.0
    del1 = wt_seq[:cut_pos] + wt_seq[cut_pos + 1:] + "G"
    edit_mat = np.zeros((len(wt_seq), 4), dtype=float)
    for i in range(len(wt_seq)):
        edit_mat[i, base_to_idx[wt_seq[i]]] += 0.40
        edit_mat[i, base_to_idx[del1[i]]] += 0.60
    edit_calls = "".join("ACGT"[int(np.argmax(edit_mat[i]))] for i in range(len(wt_seq)))
    wt_path = tmp_path / "wt.ab1"
    edit_path = tmp_path / "edit.ab1"
    wt_path.write_bytes(_make_ab1(wt_seq, channel_matrix=wt_mat))
    edit_path.write_bytes(_make_ab1(edit_calls, channel_matrix=edit_mat))

    melt_path = tmp_path / "melt.json"
    melt_path.write_text(json.dumps({
        "curves": [{
            "well_id": "A1",
            "points": [{"temperature_c": 70.0 + 0.5 * i, "fluorescence": 2000.0 / (1.0 + math.exp((70.0 + 0.5 * i - 82.0) / 0.8))} for i in range(41)],
        }]
    }))

    data_dir = tmp_path / "workspace"

    def run_cli(*argv: str) -> dict:
        monkeypatch.setattr(sys, "argv", ["openmollab", "--data-dir", str(data_dir), *argv])
        cli.main()
        return json.loads(capsys.readouterr().out)

    # CLI: sanger-crispr-edit with --out-dir
    crispr_out = tmp_path / "cli_crispr_out"
    cli_crispr = run_cli(
        "sanger-crispr-edit",
        "--control", str(wt_path),
        "--edited", str(edit_path),
        "--guide", guide,
        "--out-dir", str(crispr_out),
    )
    assert cli_crispr["editing_efficiency_percent"] == pytest.approx(60.0, abs=4.0)
    assert (crispr_out / "indels.csv").is_file() and (crispr_out / "REPORT.md").is_file()

    # CLI: melt with SG smoothing + baseline + amplicon
    melt_out = tmp_path / "cli_melt_out"
    cli_melt = run_cli("melt", "--spec", str(melt_path), "--smooth", "--baseline", "--amplicon", wt_seq[:100], "--out-dir", str(melt_out))
    assert cli_melt["smoothing_enabled"] is True and cli_melt["theoretical_amplicon"] is not None
    assert (melt_out / "REPORT.md").is_file()

    # CLI: plate-layout with --out-dir
    plate_out = tmp_path / "cli_plate_out"
    cli_plate = run_cli(
        "plate-layout",
        "--format", "96",
        "--sample", "S1:GeneA:sample:2",
        "--sample", "NTC:GeneA:ntc:1",
        "--out-dir", str(plate_out),
    )
    assert cli_plate["used_well_count"] == 3
    for fname in ("plate_map.svg", "plate_map.csv", "opentrons_worklist.csv", "thermocycler_card.html"):
        assert (plate_out / fname).is_file()

    # CLI: create project, assemble construct, and inspect lineage
    proj = run_cli("create-project", "--name", "CLI Lineage")
    pid = proj["id"]
    gib = run_cli(
        "gibson",
        "--part", f"V={wt_seq[:75]}",
        "--part", f"I={wt_seq[75:]}",
        "--save-project", pid,
        "--construct-name", "CLI_Construct",
    )
    cid = gib["saved_sequence"]["id"]
    lin_seq = run_cli("lineage", "--sequence-id", cid)
    assert lin_seq["lineage_record_count"] == 1
    lin_proj = run_cli("lineage", "--project", pid)
    assert lin_proj["count"] == 1

    # MCP server parity across all new M2 tools
    srv = mcp_server.MCPServer(data_dir)
    tool_names = {t["name"] for t in srv.list_tools()}
    assert {
        "analyze_crispr_sanger_edit",
        "analyze_qpcr_melt",
        "get_construct_lineage",
        "generate_wetlab_plate_layout",
    }.issubset(tool_names)

    mcp_crispr = srv.call_tool("analyze_crispr_sanger_edit", {
        "control_file_path": str(wt_path),
        "edited_file_path": str(edit_path),
        "guide_sequence": guide,
    })
    assert mcp_crispr["editing_efficiency_percent"] == pytest.approx(60.0, abs=4.0)

    mcp_melt = srv.call_tool("analyze_qpcr_melt", {
        "file_path": str(melt_path),
        "enable_smoothing": True,
        "baseline_correction": True,
        "expected_amplicon_sequence": wt_seq[:100],
    })
    assert mcp_melt["smoothing_enabled"] is True and mcp_melt["validation"] == "not_assessed"

    mcp_lin = srv.call_tool("get_construct_lineage", {"sequence_id": cid})
    assert mcp_lin["lineage_record_count"] == 1

    mcp_plate = srv.call_tool("generate_wetlab_plate_layout", {
        "plate_format": "96",
        "samples": [{"sample_name": "M1", "assay_name": "A1", "replicates": 2}],
    })
    assert mcp_plate["used_well_count"] == 2 and mcp_plate["validation"] == "untested"
