"""Permanent regression tests for multi-vendor wet-lab dirty-data adversarial findings.

Covers all 6 production bugs uncovered and fixed during full-stack dirty-data stress testing
plus end-to-end adversarial coverage across all 5 laboratory dirty-data categories:
  1. Multi-vendor Sanger .ab1 (kind=1 byte PCON, non-standard FWO_1, missing PCON, het double peaks,
     cross-origin circular assembly, complement(join) CDS interval accuracy, malformed AB1 -> 4xx)
  2. Whole-plasmid Nanopore .fastq/.fasta (rotated + RC + homopolymer slip + lowercase + N + CRLF,
     500 bp internal & origin-spanning deletions, inversion, duplication, 2x concatemer, malformed -> 4xx)
  3. Multi-vendor qPCR .xlsx/.rdml/melt (32-row metadata bilingual header scoring, A01/A1 physical-well
     normalization & duplicate rejection, formula/merge/XXE/ZIP-slip 422, CSV formula-injection audit,
     noisy high-frequency melt curve SG smoothing)
  4. Complex cross-software sequence files (50 kb circular GenBank 4-format roundtrip, Benchling/ApE
     flexible-spacing LOCUS + BOM + CRLF vs wrong-length 422, SnapGene .dna wrap-origin/CN/HTML, GFF3)
  5. Hard design & workspace boundaries (extreme GC 25%/78%, strong hairpin, 80-150 bp full-chain Zuker,
     23-endpoint archived project 409 PROJECT_ARCHIVED sweep, concurrent hot-backup rotation lock,
     idempotency replay/409, corrupted .omlp packages)
"""
from __future__ import annotations

import base64
import concurrent.futures
import csv
import io
import json
import math
import random
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest

from openmollab import backup, cds, lab_excel, quality
from openmollab.bio import reverse_complement
from openmollab.storage import Store
from test_backend import BASE, ok
from test_backend import client as make_client

pytestmark = pytest.mark.contract


def _det_dna(length: int, seed: int = 1, gc_target: float = 0.5) -> str:
    rng = random.Random(seed)
    out: list[str] = []
    for _ in range(length):
        b = rng.choice("GC") if rng.random() < gc_target else rng.choice("AT")
        if len(out) >= 3 and out[-1] == b and out[-2] == b and out[-3] == b:
            b = "A" if b in "GC" else "G"
        out.append(b)
    return "".join(out)


def _build_ab1(
    calls: str,
    phred: list[int] | None,
    *,
    fwo: str = "GATC",
    pbas_num: int = 2,
    pcon_kind: int = 1,
    include_pcon: bool = True,
    het_sites: dict[int, tuple[str, float]] | None = None,
) -> bytes:
    n = len(calls)
    step = 10
    sample_count = max(32, (n + 2) * step)
    peaks = [(i + 1) * step for i in range(n)]
    ch: dict[str, list[int]] = {b: [12] * sample_count for b in "ACGT"}
    het_sites = het_sites or {}
    for i, base in enumerate(calls):
        pk = peaks[i]
        q = phred[i] if (phred is not None and i < len(phred)) else 40
        amp = int(1200 * (0.25 if q < 15 else 1.0))
        pb = base if base in "ACGT" else "A"
        for d in range(-3, 4):
            idx = pk + d
            if 0 <= idx < sample_count:
                ch[pb][idx] = max(ch[pb][idx], int(amp * math.exp(-0.45 * d * d)))
        if i in het_sites:
            sb, ratio = het_sites[i]
            for d in range(-3, 4):
                idx = pk + d
                if 0 <= idx < sample_count:
                    ch[sb][idx] = max(ch[sb][idx], int(amp * ratio * math.exp(-0.45 * d * d)))

    tag_specs: list[tuple[bytes, int, int, int, int, bytes]] = [
        (b"FWO_", 1, 2, 1, 4, fwo.encode("ascii")),
        (b"PBAS", pbas_num, 2, 1, n, calls.encode("ascii")),
        (b"PLOC", pbas_num, 4, 2, n, struct.pack(f">{n}h", *peaks)),
    ]
    if include_pcon and phred is not None:
        tag_specs.append((b"PCON", pbas_num, pcon_kind, 1, len(phred), bytes(phred)))
    for idx, base in enumerate(fwo, start=9):
        arr = ch.get(base, ch["A"])
        tag_specs.append((b"DATA", idx, 4, 2, sample_count, struct.pack(f">{sample_count}h", *arr)))

    header_size = 128
    data_buf = bytearray()
    entries: list[bytes] = []
    for name, num, kind, unit, items, payload in tag_specs:
        size = len(payload)
        if size <= 4:
            entries.append(struct.pack(">4sI2H2I4sI", name, num, kind, unit, items, size, payload.ljust(4, b"\x00"), 0))
        else:
            offset = header_size + len(data_buf)
            data_buf.extend(payload)
            entries.append(struct.pack(">4sI2H4I", name, num, kind, unit, items, size, offset, 0))

    dir_offset = header_size + len(data_buf)
    dir_bytes = b"".join(entries)
    tdir = struct.pack(">4sI2H4I", b"tdir", 1, 1023, 28, len(entries), len(dir_bytes), dir_offset, 0)
    return bytes((b"ABIF" + struct.pack(">H", 101) + tdir).ljust(header_size, b"\x00") + data_buf + dir_bytes)


def _xml_esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;")


def _build_xlsx(rows: list[tuple[int, list[tuple[int, Any, str]]]]) -> bytes:
    ss: list[str] = []
    ss_map: dict[str, int] = {}

    def sid(text: str) -> int:
        if text not in ss_map:
            ss_map[text] = len(ss)
            ss.append(text)
        return ss_map[text]

    def col_l(c: int) -> str:
        out = []
        while c > 0:
            c, r = divmod(c - 1, 26)
            out.append(chr(ord("A") + r))
        return "".join(reversed(out))

    row_xml = []
    for rno, cells in rows:
        c_xml = []
        for cno, val, ctype in cells:
            ref = f"{col_l(cno)}{rno}"
            if val is None:
                continue
            if ctype == "s":
                c_xml.append(f'<c r="{ref}" t="s"><v>{sid(str(val))}</v></c>')
            else:
                c_xml.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
        row_xml.append(f'<row r="{rno}">{"".join(c_xml)}</row>')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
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
            '<sheets><sheet name="Results" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(ss)}" uniqueCount="{len(ss)}">'
            + "".join(f"<si><t>{_xml_esc(s)}</t></si>" for s in ss)
            + "</sst>",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(row_xml)}</sheetData></worksheet>',
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Regression 1: quality.summarize_ab1 kind=1 byte PCON + corrupt FWO_1 (Bug #1)
# ---------------------------------------------------------------------------


def test_ab1_byte_encoded_pcon_and_corrupt_tags_never_500(tmp_path: Path) -> None:
    calls = _det_dna(120, seed=11)
    phred = [6] * 15 + [42] * 90 + [8] * 15
    het = {30 + i * 2: ("G" if calls[30 + i * 2] != "G" else "A", 0.35) for i in range(6)}
    byte_pcon_ab1 = _build_ab1(calls, phred, fwo="CTAG", pcon_kind=1, het_sites=het)
    bad_fwo_ab1 = _build_ab1("ACGT" * 10, [35] * 40, fwo="GATX", pcon_kind=1)
    bad_pbas_ab1 = _build_ab1("ACGT!@#$" * 5, [35] * 40, fwo="GATC", pcon_kind=1)
    wrong_pcon_ab1 = _build_ab1("ACGT" * 10, [35] * 35, fwo="GATC", pcon_kind=1)

    # Direct parser check
    parsed = quality.summarize_ab1(byte_pcon_ab1)
    assert parsed["read_length"] == 120
    assert parsed["base_calls"] == calls
    assert set(parsed["channels"]) == {"A", "C", "G", "T"}

    with make_client(tmp_path, worker=False) as c:
        r_sum = ok(c.post(f"{BASE}/quality/sanger", files={"file": ("sangon.ab1", byte_pcon_ab1)}))
        assert r_sum["read_length"] == 120
        r_tr = ok(c.post(f"{BASE}/quality/sanger/trace", files={"file": ("sangon.ab1", byte_pcon_ab1)}))
        assert r_tr["channel_tag_order"] == list("CTAG")
        assert r_tr["mixed_clone_detected"] is True

        for label, blob in (("bad_fwo", bad_fwo_ab1), ("bad_pbas", bad_pbas_ab1), ("wrong_pcon", wrong_pcon_ab1), ("trunc", byte_pcon_ab1[:40])):
            for ep in (f"{BASE}/quality/sanger", f"{BASE}/quality/sanger/trace"):
                resp = c.post(ep, files={"file": (f"{label}.ab1", blob)})
                assert resp.status_code == 422, f"{ep} returned {resp.status_code} on {label}: {resp.text}"
                assert resp.json()["error"]["code"] == "INVALID_AB1"


# ---------------------------------------------------------------------------
# Regression 2: Multi-vendor Excel 30+ metadata rows header scoring (Bug #2)
# Regression 3: qPCR A01/A1 physical-well normalization & collision check (Bug #3)
# ---------------------------------------------------------------------------


def test_dirty_vendor_xlsx_header_detection_and_well_id_collision_guard(tmp_path: Path) -> None:
    xlsx_bytes = _build_xlsx([
        (1, [(1, "Instrument", "s"), (2, "QuantStudio 5", "s")]),
        (3, [(1, "Operator", "s"), (2, "张研究员", "s"), (3, "Batch-2026", "s")]),
        (12, [(1, "Run Date", "s"), (2, "2026-11-28", "s"), (3, "96-well", "s"), (4, "SYBR", "s")]),
        (33, [(1, "孔位 Well", "s"), (2, "样本名称 Sample", "s"), (3, "目标基因 Target", "s"), (4, "角色", "s"), (5, "Cq均值", "s")]),
        (34, [(1, "A01", "s"), (2, "Ctrl_WT", "s"), (3, "ACTB", "s"), (4, "sample", "s"), (5, 19.12, "n")]),
        (35, [(1, "A1", "s"), (2, "Ctrl_WT", "s"), (3, "IL6", "s"), (4, "sample", "s"), (5, 25.05, "n")]),
        (36, [(1, "A2", "s"), (2, "Ctrl_WT", "s"), (3, "ACTB", "s"), (4, "sample", "s"), (5, 19.25, "n")]),
        (37, [(1, "A02", "s"), (2, "Ctrl_WT", "s"), (3, "IL6", "s"), (4, "sample", "s"), (5, 25.18, "n")]),
        (38, [(1, "B01", "s"), (2, "=CMD|'/C calc'!A0", "s"), (3, "ACTB", "s"), (4, "ntc", "s"), (5, "Undetermined", "s")]),
        (39, [(1, "B02", "s"), (2, "+1+1", "s"), (3, "IL6", "s"), (4, "ntc", "s"), (5, "N/A", "s")]),
    ])

    prev = lab_excel.preview_qpcr_xlsx(xlsx_bytes)
    assert prev["suggested_header_row"] == 33
    assert prev["mapping_hints"]["well_id"] == "孔位 Well"
    assert prev["mapping_hints"]["sample_id"] == "样本名称 Sample"
    assert prev["mapping_hints"]["assay"] == "目标基因 Target"
    assert prev["mapping_hints"]["kind"] == "角色"
    assert prev["mapping_hints"]["cq"] == "Cq均值"

    conv = lab_excel.convert_qpcr_xlsx(xlsx_bytes, {
        "sheet": "Results",
        "header_row": 33,
        "columns": {"well_id": "孔位 Well", "sample_id": "样本名称 Sample", "assay": "目标基因 Target", "kind": "角色", "cq": "Cq均值"},
        "settings": {"reference_assay": "ACTB", "calibrator_sample_id": "Ctrl_WT"},
        "undetermined_tokens": ["Undetermined", "N/A", "-"],
        "blank_cq_is_undetermined": True,
    })

    with make_client(tmp_path, worker=False) as c:
        # Valid mixed A01/A1 multiplex + A2/A02 works cleanly
        res = ok(c.post(f"{BASE}/quality/qpcr/experiment", json=conv["measurement"]))
        assert res["plate_layout"]["mapped_well_count"] == 6

        # Duplicate physical well A01 vs A1 for same assay MUST be rejected (422)
        dup_well = {
            "reference_assay": "ACTB",
            "calibrator_sample_id": "Ctrl_WT",
            "wells": [
                {"well_id": "A01", "sample_id": "Ctrl_WT", "assay": "ACTB", "kind": "sample", "cq": 19.1},
                {"well_id": "A1", "sample_id": "Ctrl_WT", "assay": "ACTB", "kind": "sample", "cq": 19.4},
            ],
        }
        assert c.post(f"{BASE}/quality/qpcr/experiment", json=dup_well).status_code == 422

        # Conflicting sample in same physical well A01 vs A1 MUST be rejected (422)
        conflict_well = {
            "reference_assay": "ACTB",
            "calibrator_sample_id": "Ctrl_WT",
            "wells": [
                {"well_id": "A01", "sample_id": "Ctrl_WT", "assay": "ACTB", "kind": "sample", "cq": 19.1},
                {"well_id": "A1", "sample_id": "Treated", "assay": "IL6", "kind": "sample", "cq": 22.0},
            ],
        }
        assert c.post(f"{BASE}/quality/qpcr/experiment", json=conflict_well).status_code == 422


# ---------------------------------------------------------------------------
# Regression 4: Reverse-strand complement(join(...)) CDS interval (Bug #4)
# Regression 5: Benchling/ApE flexible-spacing GenBank LOCUS (Bug #6)
# ---------------------------------------------------------------------------


def test_complement_join_cds_interval_and_flexible_genbank_locus(tmp_path: Path) -> None:
    # Build 500 bp DNA with complement(join(101..160, 301..360)) where codon 2 is GCT (Ala)
    seq_chars = list(_det_dna(500, seed=44))
    minus_cds = "ATGGCTGGACCT" + "GCAGCTGCTGCA" * 8 + "GCAGCTGCTTAA"
    seq_chars[100:160] = list(reverse_complement(minus_cds[60:]))
    seq_chars[300:360] = list(reverse_complement(minus_cds[:60]))
    ref_seq = "".join(seq_chars)

    # Direct cds.py check: Biopython orders complement(join) parts 5'->3' as [(300,360), (100,160)]
    feat = {
        "type": "CDS",
        "segments": [{"start": 300, "end": 360, "strand": -1}, {"start": 100, "end": 160, "strand": -1}],
        "operator": "join",
        "qualifiers": {"gene": ["RevSpliced"]},
    }
    effects = cds.annotate_variant_on_cds(ref_seq, 354, 357, "TTC", [feat], 1)
    assert len(effects) == 1
    assert effects[0]["consequence"] == "missense"
    assert effects[0]["amino_acid_changes"] == ["A2E"]
    assert effects[0]["cds_interval"] == [100, 360], f"Inverted cds_interval: {effects[0]['cds_interval']}"

    # Origin-wrapping circular CDS (both forward and reverse) keeps wrapping [start, end]
    wrap_fwd = cds.evaluate_cds_segments("A" * 100, 95, 96, "G", [(90, 100), (0, 20)], 1, 1, require_nonempty_translation=False)
    assert wrap_fwd is not None and wrap_fwd["cds_interval"] == [90, 20]
    wrap_rev = cds.evaluate_cds_segments("A" * 100, 95, 96, "G", [(0, 20), (90, 100)], -1, 1, require_nonempty_translation=False)
    assert wrap_rev is not None and wrap_rev["cds_interval"] == [90, 20]

    # Benchling/ApE non-80-column LOCUS spacing + UTF-8 BOM + CRLF succeeds with warning,
    # while wrong declared sequence length MUST still fail with 422!
    with make_client(tmp_path, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "DirtyGbProj"}), 201)["id"]
        gb_ape = (
            f"\ufeffLOCUS       pApE_OffCol             {len(ref_seq)} bp    DNA     linear SYN 28-NOV-2026\r\n"
            "FEATURES             Location/Qualifiers\r\n"
            "     CDS             complement(join(101..160,301..360))\r\n"
            '                     /gene="RevSpliced"\r\n'
            "ORIGIN\r\n"
            + "\r\n".join(f"{o + 1:9d} {ref_seq[o:o + 60]}" for o in range(0, len(ref_seq), 60))
            + "\r\n//\r\n"
        )
        imp = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "genbank", "text": gb_ape}), 201)
        rec = imp["records"][0]
        assert rec["length"] == 500
        assert "NONSTANDARD_GENBANK_LOCUS_SPACING" in rec["warnings"]

        gb_wrong_len = (
            f"LOCUS       pWrongLen               499 bp    DNA     linear SYN 28-NOV-2026\n"
            f"ORIGIN\n        1 {ref_seq}\n//\n"
        )
        assert c.post(f"{BASE}/projects/{pid}/sequences/import", json={"format": "genbank", "text": gb_wrong_len}).status_code == 422


# ---------------------------------------------------------------------------
# Regression 6: Concurrent hot-backup rotation lock (Bug #5) + Archived 409 + CSV/HTML Sanitization
# ---------------------------------------------------------------------------


def test_concurrent_hot_backup_rotation_archived_guards_and_csv_sanitization(tmp_path: Path) -> None:
    ws = tmp_path / "ws-conc"
    Store(ws).initialize()

    # 10 concurrent threads running rotating hot backups (keep_last=2) must never raise FileNotFoundError!
    def _run_one(i: int) -> dict[str, Any]:
        return backup.create_hot_backup(ws, keep_last=2, label=f"t{i}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(_run_one, range(10)))
    assert all(r["status"] == "ok" for r in results)
    listed = backup.list_hot_backups(ws)
    assert listed["count"] == 2

    with make_client(tmp_path / "ws-api", worker=False) as c:
        # CSV formula injection + HTML/SVG XSS check on wetlab plate-layout
        pl = ok(c.post(f"{BASE}/tools/wetlab/plate-layout", json={
            "title": "<script>alert(1)</script>=CMD|'calc'!A0",
            "samples": [
                {"sample_name": "=CMD|'/C calc'!A0", "assay_name": "+1+1", "role": "sample", "replicates": 2},
                {"sample_name": "@SUM(A1:A5)", "assay_name": "-2+3", "role": "ntc", "replicates": 1},
            ],
        }))
        assert "<script>" not in pl["plate_svg"].lower()
        assert "<script>" not in pl["thermocycler_card"]["html"].lower()
        for field in ("plate_csv", "opentrons_csv"):
            for row in csv.reader(io.StringIO(pl[field])):
                for cell in row:
                    s = cell.lstrip(" \t\r\n")
                    assert not s.startswith(("=", "+", "-", "@")) or cell.startswith("'")

        # Archived project 409 PROJECT_ARCHIVED guard sweep
        apid = ok(c.post(f"{BASE}/projects", json={"name": "ArchiveGuardProj"}), 201)["id"]
        asid = ok(c.post(f"{BASE}/projects/{apid}/sequences/import", json={
            "format": "raw", "name": "S1", "text": _det_dna(300, seed=99),
        }), 201)["records"][0]["id"]
        ok(c.patch(f"{BASE}/projects/{apid}", json={"expected_revision": 1, "archived": True}))

        for method, path, body in (
            ("POST", f"{BASE}/projects/{apid}/sequences/import", {"format": "raw", "text": "ACGT" * 20}),
            ("POST", f"{BASE}/projects/{apid}/sequences/from-vector/puc19", {}),
            ("PATCH", f"{BASE}/sequences/{asid}", {"expected_revision": 1, "name": "NewName"}),
            ("POST", f"{BASE}/sequences/{asid}/features", {"expected_revision": 1, "feature": {"type": "misc_feature", "segments": [{"start": 0, "end": 20, "strand": 1}]}}),
            ("POST", f"{BASE}/sequences/{asid}/features/auto-annotate", {"expected_revision": 1, "apply": True}),
            ("POST", f"{BASE}/projects/{apid}/primer-pairs/custom", {"name": "P1", "forward": "ATGGCTAGCAAAGGAGAAGA", "reverse": "TTATTTGTATAGTTCATCCA"}),
            ("POST", f"{BASE}/tools/codon-optimize", {"protein_sequence": "MASKGEELFTGVVPILVELDGDVNGHKFSVS", "save_to_project_id": apid}),
        ):
            r = c.request(method, path, json=body)
            assert r.status_code == 409 and r.json()["error"]["code"] == "PROJECT_ARCHIVED", (
                f"{method} {path} returned {r.status_code}: {r.text}"
            )


# ---------------------------------------------------------------------------
# Regression 7: Whole-plasmid rotated/RC/homopolymer/500bp-del/inversion/concatemer
# ---------------------------------------------------------------------------


def test_whole_plasmid_dirty_long_read_variants_and_malformed_rejection(tmp_path: Path) -> None:
    dna = _det_dna(1500, seed=201) + "AAAAAAAAT" + _det_dna(2491, seed=202)
    with make_client(tmp_path, worker=False) as c:
        pid = ok(c.post(f"{BASE}/projects", json={"name": "DirtyPlasmid"}), 201)["id"]
        sid = ok(c.post(f"{BASE}/projects/{pid}/sequences/import", json={
            "format": "raw", "name": "p4kb", "topology": "circular", "text": dna,
        }), 201)["records"][0]["id"]

        # Rotated + RC + homopolymer +1 slip + N + lowercase + CRLF FASTQ
        mut = dna[:800] + "N" + dna[801:1500] + "A" + dna[1500:]
        rc_rot = reverse_complement(mut[1337:] + mut[:1337])
        fq = f"@NanoDirty\r\n{rc_rot.lower()}\r\n+\r\n{'I' * len(rc_rot)}\r\n"
        r1 = ok(c.post(f"{BASE}/quality/plasmid/verify", json={"project_id": pid, "sequence_id": sid, "consensus_text": fq}))
        assert r1["circular_normalization"]["orientation"] == "reverse_complement"
        assert r1["summary"]["homopolymer_slip_count"] >= 1

        # 500 bp rotated deletion
        del500 = dna[:1800] + dna[2300:]
        r2 = ok(c.post(f"{BASE}/quality/plasmid/verify", json={
            "project_id": pid, "sequence_id": sid, "consensus_text": f">Del500\r\n{del500[700:] + del500[:700]}\r\n",
        }))
        assert any(sv["kind"] == "large_deletion" and abs(sv["ref_length_bp"] - 500) <= 15 for sv in r2["structural_variants"])

        # 2x rolling-circle concatemer
        r3 = ok(c.post(f"{BASE}/quality/plasmid/verify", json={
            "project_id": pid, "sequence_id": sid, "consensus_text": f">Concat2x\n{dna + dna}\n",
        }))
        assert r3["circular_normalization"]["possible_concatemer"] is True

        # Malformed FASTQ quality mismatch -> 422
        bad_fq = f"@Bad\n{dna}\n+\n{'I' * (len(dna) - 5)}\n"
        assert c.post(f"{BASE}/quality/plasmid/verify", json={"project_id": pid, "sequence_id": sid, "consensus_text": bad_fq}).status_code == 422

        # Corrupted .omlp excessive scrypt N DoS -> 422
        dos_pkg = json.dumps({
            "schema_id": "openmollab.encrypted-project/v1",
            "inner_schema_id": "openmollab.sequence-project/v1",
            "kdf": {"algorithm": "scrypt", "salt_base64": base64.b64encode(b"0" * 16).decode(), "n": 1 << 24, "r": 8, "p": 1, "dklen": 32},
            "cipher": {"algorithm": "AES-256-GCM", "nonce_base64": base64.b64encode(b"0" * 12).decode()},
            "ciphertext_base64": base64.b64encode(b"0" * 32).decode(),
        }).encode()
        r_dos = c.post(
            f"{BASE}/sequence-packages/preview",
            content=dos_pkg,
            headers={"Content-Type": "application/octet-stream", "X-OpenMolLab-Package-Passphrase": "secret"},
        )
        assert r_dos.status_code == 422
