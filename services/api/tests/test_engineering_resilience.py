"""Phase 6 differential, property/fuzz, concurrency, fault-injection, and perf guardrail tests.

Covers the 0.5.0 engineering optimizations (wavefront NumPy MSA DP, integer-encoded Zuker MFE DP,
fast-path FASTQ QC, lazy CLI dispatch, event-driven Worker wake-up, streaming blob dedup, and
bounded minimap2 source archive reading).
"""
from __future__ import annotations

import ctypes
import gzip
import importlib.util
import io
import math
import random
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from Bio.Seq import Seq

from openmollab import (
    bio,
    cloning,
    codon_opt,
    design_cli_parser,
    fastq_qc,
    jobs,
    msa,
    storage,
    thermo,
)
from openmollab.storage import ApiError, Store

REPO_ROOT = Path(__file__).resolve().parents[3]


def _scalar_profile_col_score(col_a: Counter, n_a: int, col_b: Counter, n_b: int, alphabet: str) -> float:
    total = 0.0
    for ca, fa in col_a.items():
        for cb, fb in col_b.items():
            w = (fa * fb) / (n_a * n_b)
            if ca == "-" and cb == "-":
                continue
            if ca == "-" or cb == "-":
                total -= 1.0 * w
            elif ca == cb and ca in alphabet:
                total += 2.0 * w
            else:
                total -= 1.0 * w
    return total


def _scalar_align_profiles_reference(prof_a: list[str], prof_b: list[str], alphabet: str) -> list[str]:
    """Exact pre-optimization scalar profile-profile Needleman-Wunsch reference implementation."""
    len_a, len_b = len(prof_a[0]), len(prof_b[0])
    n_a, n_b = len(prof_a), len(prof_b)
    cols_a = [Counter(row[i] for row in prof_a) for i in range(len_a)]
    cols_b = [Counter(row[j] for row in prof_b) for j in range(len_b)]
    gap_open, gap_ext, neg_inf, w_row = -4.0, -0.5, -1e15, len_b + 1
    size = (len_a + 1) * w_row
    m_dp = [neg_inf] * size
    ix_dp = [neg_inf] * size
    iy_dp = [neg_inf] * size
    tm = bytearray(size)
    tix = bytearray(size)
    tiy = bytearray(size)
    m_dp[0] = 0.0
    for i in range(1, len_a + 1):
        ix_dp[i * w_row] = gap_open + (i - 1) * gap_ext
        tix[i * w_row] = 1
    for j in range(1, len_b + 1):
        iy_dp[j] = gap_open + (j - 1) * gap_ext
        tiy[j] = 2
    for i in range(1, len_a + 1):
        ca = cols_a[i - 1]
        rc = i * w_row
        rp = (i - 1) * w_row
        for j in range(1, len_b + 1):
            cur = rc + j
            diag, up, left = rp + j - 1, rp + j, rc + j - 1
            sc = _scalar_profile_col_score(ca, n_a, cols_b[j - 1], n_b, alphabet)
            dm, dix, diy = m_dp[diag], ix_dp[diag], iy_dp[diag]
            if dm >= dix and dm >= diy:
                m_dp[cur], tm[cur] = dm + sc, 0
            elif dix >= diy:
                m_dp[cur], tm[cur] = dix + sc, 1
            else:
                m_dp[cur], tm[cur] = diy + sc, 2
            ox, ex, sx = m_dp[up] + gap_open, ix_dp[up] + gap_ext, iy_dp[up] + gap_open
            if ex >= ox and ex >= sx:
                ix_dp[cur], tix[cur] = ex, 1
            elif ox >= sx:
                ix_dp[cur], tix[cur] = ox, 0
            else:
                ix_dp[cur], tix[cur] = sx, 2
            oy, ey, sy = m_dp[left] + gap_open, iy_dp[left] + gap_ext, ix_dp[left] + gap_open
            if ey >= oy and ey >= sy:
                iy_dp[cur], tiy[cur] = ey, 2
            elif oy >= sy:
                iy_dp[cur], tiy[cur] = oy, 0
            else:
                iy_dp[cur], tiy[cur] = sy, 1
    i, j = len_a, len_b
    end = i * w_row + j
    state = 0
    best = m_dp[end]
    if ix_dp[end] > best:
        best, state = ix_dp[end], 1
    if iy_dp[end] > best:
        state = 2
    out_a: list[list[str]] = [[] for _ in range(n_a)]
    out_b: list[list[str]] = [[] for _ in range(n_b)]
    while i > 0 or j > 0:
        idx = i * w_row + j
        if state == 0 and i > 0 and j > 0:
            ps = tm[idx]
            for r in range(n_a):
                out_a[r].append(prof_a[r][i - 1])
            for r in range(n_b):
                out_b[r].append(prof_b[r][j - 1])
            i -= 1
            j -= 1
            state = ps
        elif (state == 1 and i > 0) or j == 0:
            ps = tix[idx]
            for r in range(n_a):
                out_a[r].append(prof_a[r][i - 1])
            for r in range(n_b):
                out_b[r].append("-")
            i -= 1
            state = ps
        else:
            ps = tiy[idx]
            for r in range(n_a):
                out_a[r].append("-")
            for r in range(n_b):
                out_b[r].append(prof_b[r][j - 1])
            j -= 1
            state = ps
    return ["".join(reversed(c)) for c in out_a] + ["".join(reversed(c)) for c in out_b]


def _scalar_fold_dna_mfe_reference(seq: str, temp_c: float = 37.0, max_internal_loop: int = 12) -> tuple[bool, float, int]:
    """Independent scalar Zuker DNA MFE energy oracle matching SantaLucia (2004) parameters."""
    s = seq.upper()
    n = len(s)
    temp_k = temp_c + 273.15
    na_m = thermo._effective_na_molar(50.0, 1.5, 0.6)
    salt_ds = 0.368 * math.log(na_m)
    hp_dg = [0.0] * (n + 1)
    bl_dg = [0.0] * (n + 1)
    in_dg = [0.0] * (n + 1)
    for sz in range(1, n + 1):
        bl_dg[sz] = -temp_k * (thermo._loop_entropy(sz, 1) / 1000.0)
        if sz >= 2:
            in_dg[sz] = -temp_k * (thermo._loop_entropy(sz, 0) / 1000.0)
        if sz >= 3:
            hp_dg[sz] = -temp_k * (thermo._loop_entropy(sz, 2) / 1000.0)
    at_pen = thermo._SL04_AT_TERM[0] - temp_k * (thermo._SL04_AT_TERM[1] / 1000.0)
    inf = thermo.INF_ENERGY
    v_dp = [inf] * (n * n)
    w_dp = [0.0] * (n * n)
    wm_dp = [inf] * (n * n)
    stack_dg = {
        (b1, b2, b3, b4): thermo._pair_stack_energy(b1, b2, b3, b4, temp_k, salt_ds)[0]
        for b1 in "ACGT" for b2 in "ACGT" if (b1, b2) in thermo._ALL_PAIRS
        for b3 in "ACGT" for b4 in "ACGT" if (b3, b4) in thermo._ALL_PAIRS
    }

    def close_bonus(i: int, j: int) -> float:
        pen = at_pen if (s[i], s[j]) in {("A", "T"), ("T", "A"), ("G", "T"), ("T", "G")} else 0.0
        if j - i >= 4 and (s[i], s[j]) in thermo._WC_PAIRS:
            pen -= 0.45 if (s[i + 1] in "AG" or s[j - 1] in "AG") else 0.20
        return pen

    for d in range(4, n):
        for i in range(n - d):
            j = i + d
            ij = i * n + j
            bi, bj = s[i], s[j]
            if (bi, bj) in thermo._ALL_PAIRS:
                loop_len = d - 1
                best_v = hp_dg[loop_len] + close_bonus(i, j)
                if loop_len == 4 and s[i : j + 1] in thermo._TETRALOOP_BONUS:
                    dh_b, ds_b = thermo._TETRALOOP_BONUS[s[i : j + 1]]
                    best_v += dh_b - temp_k * (ds_b / 1000.0)
                elif loop_len == 3 and s[i : j + 1] in thermo._TRILOOP_BONUS:
                    dh_b, ds_b = thermo._TRILOOP_BONUS[s[i : j + 1]]
                    best_v += dh_b - temp_k * (ds_b / 1000.0)
                v_in = v_dp[(i + 1) * n + (j - 1)]
                if v_in < inf * 0.5:
                    best_v = min(best_v, stack_dg[(bi, bj, s[i + 1], s[j - 1])] + v_in)
                max_p = min(j - 5, i + 1 + max_internal_loop)
                for p in range(i + 1, max_p + 1):
                    l1 = p - i - 1
                    min_q = max(p + 4, j - 1 - (max_internal_loop - l1))
                    for q in range(min_q, j):
                        if p == i + 1 and q == j - 1:
                            continue
                        v_pq = v_dp[p * n + q]
                        if v_pq >= inf * 0.5:
                            continue
                        l2 = j - q - 1
                        ltot = l1 + l2
                        if l1 == 0 or l2 == 0:
                            e_loop = bl_dg[ltot] + (
                                stack_dg[(bi, bj, s[p], s[q])]
                                if ltot == 1
                                else (
                                    (at_pen if (bi, bj) not in {("G", "C"), ("C", "G")} else 0.0)
                                    + (at_pen if (s[p], s[q]) not in {("G", "C"), ("C", "G")} else 0.0)
                                )
                            )
                        else:
                            e_loop = in_dg[ltot] + min(3.0, abs(l1 - l2) * 0.5) + 0.5 * close_bonus(i, j) + 0.5 * close_bonus(p, q)
                        best_v = min(best_v, e_loop + v_pq)
                if d >= 10:
                    close_ml = 3.8 + (at_pen if (bi, bj) not in {("G", "C"), ("C", "G")} else 0.0)
                    for k in range(i + 5, j - 4):
                        best_v = min(best_v, close_ml + wm_dp[(i + 1) * n + k] + wm_dp[(k + 1) * n + (j - 1)])
                v_dp[ij] = best_v
            best_wm = v_dp[ij] + 0.4 if v_dp[ij] < inf * 0.5 else inf
            best_wm = min(best_wm, wm_dp[(i + 1) * n + j], wm_dp[i * n + (j - 1)])
            if d >= 9:
                for k in range(i + 4, j - 4):
                    best_wm = min(best_wm, wm_dp[i * n + k] + wm_dp[(k + 1) * n + j])
            wm_dp[ij] = best_wm
            best_w = min(w_dp[(i + 1) * n + j], w_dp[i * n + (j - 1)])
            if v_dp[ij] < inf * 0.5:
                best_w = min(best_w, v_dp[ij] + (at_pen if (bi, bj) not in {("G", "C"), ("C", "G")} else 0.0))
            for k in range(i + 4, j - 3):
                best_w = min(best_w, w_dp[i * n + k] + w_dp[(k + 1) * n + j])
            w_dp[ij] = best_w
    mfe = w_dp[n - 1]
    if mfe >= -0.05:
        return False, 0.0, 0
    return True, round(mfe * 1000.0, 2), 1


@pytest.mark.contract
def test_msa_wavefront_matches_scalar_reference_across_dna_and_protein():
    """Differential test: vectorized wavefront NumPy MSA DP matches exact scalar NW reference."""
    rng = random.Random(202605)
    for trial in range(24):
        len_a = 1 if trial == 0 else rng.randint(2, 42)
        len_b = 1 if trial == 1 else rng.randint(2, 42)
        alpha = "ACGT" if trial % 2 == 0 else "ACDEFGHIKLMNPQRSTVWY"
        pool = alpha + "-N" if alpha == "ACGT" else alpha + "-X"
        prof_a = ["".join(rng.choices(pool, k=len_a)) for _ in range(rng.randint(1, 4))]
        prof_b = ["".join(rng.choices(pool, k=len_b)) for _ in range(rng.randint(1, 4))]
        expected = _scalar_align_profiles_reference(prof_a, prof_b, alpha)
        actual = msa._align_profiles(prof_a, prof_b, alpha)
        assert actual == expected, f"Wavefront MSA mismatch on trial {trial}"
        # Ungapped residue preservation invariant.
        for orig, aligned in zip(prof_a + prof_b, actual, strict=True):
            assert aligned.replace("-", "") == orig.replace("-", "")


@pytest.mark.contract
def test_thermo_zuker_mfe_matches_scalar_reference_across_random_oligos():
    """Differential test: integer-encoded NumPy Zuker MFE DP matches exact scalar reference."""
    rng = random.Random(202606)
    oligos = [
        "AAAAAAAAAAAA",
        "GCGCGCAAAAGCGCGC",
        "CGCGCTTTTGCGCGAAACGCGCAAAAGCGCG",
        "GGGAAACCCGGGTTTCCCGGGAAACCC",
        *["".join(rng.choices("ACGT", k=rng.randint(14, 68))) for _ in range(14)],
    ]
    for seq in oligos:
        ref_found, ref_dg, _ = _scalar_fold_dna_mfe_reference(seq)
        got = thermo.fold_dna_mfe(seq)
        assert got.structure_found == ref_found
        assert math.isclose(got.dg, ref_dg, abs_tol=1e-2)
        assert len(got.dot_bracket) == len(seq)
        # Every reported pair must be strictly nested and valid DNA pair (GC/AT/GT wobble).
        for i, j in got.base_pairs:
            assert 0 <= i < j < len(seq)
            assert j - i >= 4
            assert (seq[i], seq[j]) in thermo._ALL_PAIRS
            assert got.dot_bracket[i] == "(" and got.dot_bracket[j] == ")"


@pytest.mark.contract
def test_fastq_qc_fast_path_matches_multiline_and_rejects_malformed(tmp_path):
    """Differential + negative tests: single-line FASTQ fast path matches multi-line wrapped FASTQ."""
    single_p = tmp_path / "single.fastq"
    multi_p = tmp_path / "multi.fastq"
    crlf_gz = tmp_path / "crlf.fastq.gz"
    seq1, q1 = "ACGTACGTNNGGCCTT", "IIIIIIIIHHHHGGGG"
    seq2, q2 = "ttggccaaacgtacgt", "BBBBCCCCDDDDEEEE"
    single_p.write_text(f"@r1/1\n{seq1}\n+\n{q1}\n@r2/1\n{seq2}\n+r2/1\n{q2}\n", encoding="utf-8")
    multi_p.write_text(
        f"@r1/1\n{seq1[:8]}\n{seq1[8:]}\n+\n{q1[:6]}\n{q1[6:]}\n"
        f"@r2/1\n{seq2[:5]}\n{seq2[5:]}\n+r2/1\n{q2[:10]}\n{q2[10:]}\n",
        encoding="utf-8",
    )
    with gzip.open(crlf_gz, "wb") as gz:
        gz.write(f"@r1/1\r\n{seq1}\r\n+\r\n{q1}\r\n@r2/1\r\n{seq2}\r\n+r2/1\r\n{q2}\r\n".encode("ascii"))

    r_single = fastq_qc.analyze(single_p)
    r_multi = fastq_qc.analyze(multi_p)
    r_gz = fastq_qc.analyze(crlf_gz)
    assert r_single["reads"] == r_multi["reads"] == r_gz["reads"]

    # Negative fuzz cases: every malformed input must fail with INVALID_FASTQ.
    malformed_payloads = [
        b"@r1\nACGTZ\n+\nIIIII\n",          # invalid nucleotide Z
        b"@r1\nACGT\n+\nIII\n",             # truncated quality
        b"@r1\nACGT\n+\nIIIII\n",           # overlong quality
        b"@r1\nACGT\n+\n\x1fIII\n",         # Phred < 33
        b"@r1\nACGT\n+\n\x7fIII\n",         # Phred > 126
        b"@r1\nACGT\n+r2\nIIII\n",          # mismatched repeated header
        b"@bad id\n\n+\n\n",                # blank sequence
        b"not_at_header\nACGT\n+\nIIII\n",  # missing @
    ]
    for idx, payload in enumerate(malformed_payloads):
        bad = tmp_path / f"bad_{idx}.fastq"
        bad.write_bytes(payload)
        with pytest.raises(ApiError) as exc_info:
            fastq_qc.analyze(bad)
        assert exc_info.value.code == "INVALID_FASTQ"


@pytest.mark.contract
def test_design_cli_parser_choices_match_domain_ssot():
    """Pure-stdlib CLI choice constants stay 100% synced with domain module registries."""
    assert design_cli_parser.POLYMERASE_CHOICES == tuple(thermo.POLYMERASE_PROFILES)
    assert design_cli_parser.TYPE_IIS_CHOICES == tuple(cloning.TYPE_IIS_ENZYMES)
    assert design_cli_parser.HOST_CODON_CHOICES == tuple(codon_opt.HOST_CODONS)


@pytest.mark.contract
def test_build_minimap2_engine_bounded_chunk_reader():
    """Fragmented HTTP reads must assemble the full bounded payload without premature truncation."""
    script_path = REPO_ROOT / "tools" / "build-minimap2-engine.py"
    spec = importlib.util.spec_from_file_location("build_minimap2_engine", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class _ShortChunkStream(io.RawIOBase):
        def __init__(self, payload: bytes):
            self._payload = payload
            self._pos = 0

        def read(self, size: int = -1) -> bytes:
            if self._pos >= len(self._payload):
                return b""
            # Simulate TCP packets returning only 13 bytes per read() call.
            step = min(13, len(self._payload) - self._pos) if size < 0 else min(13, size, len(self._payload) - self._pos)
            chunk = self._payload[self._pos : self._pos + step]
            self._pos += step
            return chunk

    data = bytes(range(256)) * 12
    assert mod._read_bounded(_ShortChunkStream(data), len(data) + 1) == data
    assert mod._read_bounded(_ShortChunkStream(data), 100) == data[:100]


@pytest.mark.contract
def test_fuzz_sequence_primitives_and_codon_translation_invariants():
    """Property/fuzz checks for circular slicing, RC involution, strict JSON, CSV safety, and codon opt."""
    rng = random.Random(202607)
    for _ in range(50):
        seq = "".join(rng.choices("ACGTRYSWKMBDHVN", k=rng.randint(1, 120)))
        assert bio.reverse_complement(bio.reverse_complement(seq)) == seq
        start = rng.randint(0, len(seq) - 1)
        span = rng.randint(1, len(seq))
        sliced = bio.circular_slice(seq, start, span)
        assert len(sliced) == span
        assert sliced == (seq + seq)[start : start + span]

    # Strict JSON rejects duplicates and NaN/Infinity.
    with pytest.raises(ValueError, match="duplicate"):
        storage.load_strict_json('{"a": 1, "a": 2}')
    for non_finite in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError, match="non-finite"):
            storage.load_strict_json(f'{{"x": {non_finite}}}')

    # Spreadsheet formula injection neutralization.
    for risky in ("=CMD()", "+1+1", "-2", "@SUM(A1)", "\t=1", "＝1", "＋2"):
        assert storage.spreadsheet_cell(risky).startswith("'")

    # Codon optimization translates back to exact input protein across all 5 hosts.
    prot = "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTG*"
    for host in ("ecoli", "yeast", "human", "mouse", "cho"):
        res = codon_opt.optimize_codons(
            codon_opt.CodonOptimizeInput(protein_sequence=prot, host=host, sa_iterations=60)
        )
        assert str(Seq(res["dna_sequence"]).translate()) == prot


@pytest.mark.recovery
def test_sqlite_wal_concurrent_readers_and_writers_stress(tmp_path):
    """Concurrency stress test: 12 threads performing interleaved WAL reads and writes."""
    store = Store(tmp_path / "wal_stress")
    store.initialize()

    def _worker(tid: int) -> int:
        for i in range(15):
            pid = f"p-{tid}-{i}"
            with store.tx(write=True) as db:
                db.execute(
                    "INSERT INTO projects(id,name,description,created_at) VALUES (?,?,?,?)",
                    (pid, f"Project {tid}-{i}", "stress", storage.now()),
                )
            with store.tx() as db:
                count = db.execute("SELECT count(*) FROM projects").fetchone()[0]
                assert count >= 1
        return 15

    with ThreadPoolExecutor(max_workers=12) as pool:
        totals = list(pool.map(_worker, range(12)))
    assert sum(totals) == 180
    with store.tx() as db:
        assert db.execute("SELECT count(*) FROM projects").fetchone()[0] == 180


@pytest.mark.recovery
def test_worker_event_wakeup_latency_and_cancellation(tmp_path, monkeypatch):
    """In-process Worker wakes via threading.Event in < 50 ms (not 100 ms sleep) and cancels cleanly."""
    store = Store(tmp_path / "wakeup")
    store.initialize()
    with store.tx(write=True) as db:
        db.execute(
            "INSERT INTO projects(id,name,description,created_at) VALUES (?,?,?,?)",
            ("p-wake", "Wakeup Test", "", storage.now()),
        )
    claimed_at: list[float] = []
    processed = threading.Event()

    def _fast_process(self, job):
        claimed_at.append(time.perf_counter())
        jobs.finalize(self.store, job, result={"ok": True, "candidates": []})
        processed.set()

    monkeypatch.setattr(jobs.Worker, "process", _fast_process)
    worker = jobs.Worker(store)
    worker.start()
    try:
        # Let worker enter idle wait before submitting.
        time.sleep(0.03)
        t_submit = time.perf_counter()
        submitted = jobs.submit(store, "design", "p-wake", {"parameters": {}})
        assert processed.wait(timeout=2.0), "Worker did not claim job within 2s"
        latency_ms = (claimed_at[0] - t_submit) * 1000.0
        assert latency_ms < 50.0, f"Expected event-driven wake-up < 50 ms, got {latency_ms:.2f} ms"
        with store.tx() as db:
            row = jobs.require_job(db, submitted["job_id"])
            assert row["state"] == "succeeded"

        # Cancel a queued job before worker runs (submit directly without worker active).
    finally:
        t_close = time.perf_counter()
        worker.close()
        assert (time.perf_counter() - t_close) < 0.5

    queued = jobs.submit(store, "design", None, {"parameters": {"n": 2}})
    cancelled = jobs.cancel(store, queued["job_id"])
    assert cancelled["state"] == "cancelled"


@pytest.mark.recovery
def test_storage_fault_injection_corrupt_and_missing_blobs(tmp_path):
    """Fault injection: corrupted/deleted blobs are detected loudly and self-heal on re-put."""
    store = Store(tmp_path / "faults")
    store.initialize()
    payload = b"OpenMolLab deterministic archived content" * 64
    digest = store.put_blob(payload)
    assert store.get_blob(digest) == payload
    assert store.verified_blob_file(digest, len(payload)) == store.blob_path(digest)

    # Inject bit flip on disk -> both get_blob and verified_blob_file must fail with BLOB_CORRUPT.
    blob_file = store.blob_path(digest)
    blob_file.write_bytes(b"X" + payload[1:])
    with pytest.raises(ApiError) as exc_get:
        store.get_blob(digest)
    assert exc_get.value.code == "BLOB_CORRUPT"
    with pytest.raises(ApiError) as exc_ver:
        store.verified_blob_file(digest, len(payload))
    assert exc_ver.value.code == "BLOB_CORRUPT"

    # Re-putting identical bytes detects corrupt on-disk file via streaming file_identity and heals it.
    assert store.put_blob(payload) == digest
    assert store.get_blob(digest) == payload

    # Delete blob -> BLOB_MISSING.
    blob_file.unlink()
    with pytest.raises(ApiError) as exc_miss:
        store.get_blob(digest)
    assert exc_miss.value.code == "BLOB_MISSING"
    with pytest.raises(ApiError) as exc_ver_miss:
        store.verified_blob_file(digest, len(payload))
    assert exc_ver_miss.value.code == "BLOB_MISSING"


@pytest.mark.contract
def test_performance_regression_guardrails():
    """Generous performance regression guardrails ensuring CLI, MSA, and Zuker MFE stay fast."""
    # 1. CLI --help cold start must stay well below pre-optimization eager-import latency.
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "openmollab.cli", "--help"],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    cli_ms = (time.perf_counter() - t0) * 1000.0
    assert "openmollab" in proc.stdout.lower()
    assert cli_ms < 1500.0, f"CLI --help cold startup regressed: {cli_ms:.1f} ms"

    # 2. 120 bp Zuker MFE folding must stay well below 800 ms.
    rng = random.Random(77)
    oligo_120 = "".join(rng.choices("ACGT", k=120))
    t1 = time.perf_counter()
    thermo.fold_dna_mfe(oligo_120)
    mfe_ms = (time.perf_counter() - t1) * 1000.0
    assert mfe_ms < 800.0, f"120 bp Zuker MFE regressed: {mfe_ms:.1f} ms"

    # 3. 6 x 300 bp progressive MSA must stay well below 2000 ms.
    base = "".join(rng.choices("ACGT", k=300))
    entries = [msa.MSASequenceEntry(name=f"s{k}", sequence=base[: 290 + k]) for k in range(6)]
    t2 = time.perf_counter()
    msa.align_multiple_sequences(msa.MSAInput(sequences=entries, engine="progressive"))
    msa_ms = (time.perf_counter() - t2) * 1000.0
    assert msa_ms < 2000.0, f"6x300 progressive MSA regressed: {msa_ms:.1f} ms"


def _load_bio_kernels_builder():
    script_path = REPO_ROOT / "tools" / "build-bio-kernels.py"
    spec = importlib.util.spec_from_file_location("build_bio_kernels", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def native_bio_kernels_lib(tmp_path_factory) -> Path:
    builder = _load_bio_kernels_builder()
    out_dir = tmp_path_factory.mktemp("native-bio-kernels")
    try:
        return builder.build(out_dir)
    except FileNotFoundError:
        pytest.skip("C99 compiler unavailable in this environment")


@pytest.mark.contract
def test_native_c99_loader_discovery_and_fallback(native_bio_kernels_lib: Path, tmp_path: Path, monkeypatch):
    """bio.load_native_bio_kernels discovers env var, bundled Tools/ path, disables cleanly, and ignores corrupt files."""
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
    loaded = bio.load_native_bio_kernels()
    assert loaded is not None
    assert int(loaded.oml_kernels_abi_version()) == 1

    # Explicit disable switch forces pure Python/NumPy fallback.
    for flag in ("0", "off", "none", "false", "disabled"):
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", flag)
        assert bio.load_native_bio_kernels() is None

    # Bundled app discovery: <bundle>/Contents/Resources/PythonRuntime/bin/python3.13 -> .../Tools/libopenmollab_kernels.*
    fake_bundle_res = tmp_path / "OpenMolLab.app" / "Contents" / "Resources"
    fake_py = fake_bundle_res / "PythonRuntime" / "bin" / "python3.13"
    fake_py.parent.mkdir(parents=True)
    fake_py.write_bytes(b"")
    tools_dir = fake_bundle_res / "Tools"
    tools_dir.mkdir(parents=True)
    bundled_lib = tools_dir / native_bio_kernels_lib.name
    shutil.copy2(native_bio_kernels_lib, bundled_lib)
    monkeypatch.delenv("OPENMOLLAB_NATIVE_KERNELS", raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_py))
    assert bio.load_native_bio_kernels() is not None

    # Corrupt file at OPENMOLLAB_NATIVE_KERNELS degrades gracefully without raising.
    corrupt = tmp_path / "corrupt.dylib"
    corrupt.write_bytes(b"not a valid shared library")
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(corrupt))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "nowhere" / "bin" / "python"))
    res = bio.load_native_bio_kernels()
    # Either None (if no local csrc binary exists) or a valid local binary; never crashes.
    assert res is None or int(res.oml_kernels_abi_version()) == 1


@pytest.mark.contract
def test_native_c99_msa_bit_identical_to_python_and_bounds_safe(native_bio_kernels_lib: Path, monkeypatch):
    """Differential + bounds test: C99 oml_msa_align_profiles matches Python/NumPy wavefront bit-for-bit."""
    rng = random.Random(202608)
    for trial in range(36):
        len_a = 1 if trial == 0 else rng.randint(2, 55)
        len_b = 1 if trial == 1 else rng.randint(2, 55)
        alpha = "ACGT" if trial % 2 == 0 else "ACDEFGHIKLMNPQRSTVWY"
        pool = alpha + "-N" if alpha == "ACGT" else alpha + "-X"
        prof_a = ["".join(rng.choices(pool, k=len_a)) for _ in range(rng.randint(1, 5))]
        prof_b = ["".join(rng.choices(pool, k=len_b)) for _ in range(rng.randint(1, 5))]

        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
        expected = msa._align_profiles(prof_a, prof_b, alpha)
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
        actual = msa._align_profiles(prof_a, prof_b, alpha)
        assert actual == expected, f"C99 vs NumPy MSA profile mismatch on trial {trial}"

    # Full progressive MSA parity for both DNA and protein.
    for mol, alpha in (("dna", "ACGT"), ("protein", "ACDEFGHIKLMNPQRSTVWY")):
        base = "".join(rng.choices(alpha, k=160))
        entries = []
        for idx in range(5):
            chars = list(base)
            for pos in rng.sample(range(len(chars)), 10):
                chars[pos] = rng.choice([c for c in alpha if c != chars[pos]])
            if idx % 2 == 1:
                del chars[40 + idx * 5 : 43 + idx * 5]
            entries.append(msa.MSASequenceEntry(name=f"s{idx}", sequence="".join(chars)))
        req = msa.MSAInput(molecule_type=mol, sequences=entries, engine="progressive")
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
        py_res = msa.align_multiple_sequences(req)
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
        c_res = msa.align_multiple_sequences(req)
        assert c_res == py_res

    # Direct C API bounds/error safety checks.
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
    lib = bio.load_native_bio_kernels()
    assert lib is not None
    dummy_scores = np.zeros((2, 2), dtype=np.float64)
    dummy_trace = np.zeros((3, 3), dtype=np.uint8)
    best_state = ctypes.c_int32(0)
    assert lib.oml_msa_align_profiles(0, 2, dummy_scores.ctypes.data, -4.0, -0.5, dummy_trace.ctypes.data, ctypes.byref(best_state)) == -1
    assert lib.oml_msa_align_profiles(2, -1, dummy_scores.ctypes.data, -4.0, -0.5, dummy_trace.ctypes.data, ctypes.byref(best_state)) == -1
    assert lib.oml_msa_align_profiles(2, 2, 0, -4.0, -0.5, dummy_trace.ctypes.data, ctypes.byref(best_state)) == -1
    assert lib.oml_msa_align_profiles(2, 2, dummy_scores.ctypes.data, -4.0, -0.5, 0, ctypes.byref(best_state)) == -1
    assert lib.oml_msa_align_profiles(2, 2, dummy_scores.ctypes.data, -4.0, -0.5, dummy_trace.ctypes.data, None) == -1


@pytest.mark.contract
def test_native_c99_zuker_mfe_bit_identical_to_python_and_bounds_safe(native_bio_kernels_lib: Path, monkeypatch):
    """Differential + bounds test: C99 oml_zuker_mfe_dp matches Python/NumPy bit-for-bit across oligos & settings."""
    rng = random.Random(202609)
    oligos = [
        "AAAAAAA",
        "GCGCAAAGCG",
        "GCGCGCAAAAGCGCGC",
        "GCCCGAAAGGGC",
        "GCCCGAAGGGC",
        "CGCGCTTTTGCGCGAAACGCGCAAAAGCGCG",
        "GGGAAACCCGGGTTTCCCGGGAAACCC",
        *["".join(rng.choices("ACGT", k=rng.randint(12, 95))) for _ in range(20)],
        "".join(rng.choices("ACGT", k=135)),
    ]
    for seq in oligos:
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
        py_res = thermo.fold_dna_mfe(seq)
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
        c_res = thermo.fold_dna_mfe(seq)
        assert c_res == py_res, f"C99 vs NumPy Zuker MFE mismatch for {seq}"

    # Verify across temperature and max_internal_loop boundary values (including 0 and 1).
    probe_seq = "".join(rng.choices("ACGT", k=75))
    for temp_c, max_il in ((25.0, 12), (55.0, 12), (37.0, 0), (37.0, 1), (37.0, 6)):
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
        py_res = thermo.fold_dna_mfe(probe_seq, temp_c=temp_c, max_internal_loop=max_il)
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
        c_res = thermo.fold_dna_mfe(probe_seq, temp_c=temp_c, max_internal_loop=max_il)
        assert c_res == py_res

    # Direct C API bounds/error safety checks.
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
    lib = bio.load_native_bio_kernels()
    assert lib is not None
    n = 8
    codes_bad = np.array([0, 1, 2, 3, 4, 0, 1, 2], dtype=np.uint8)
    codes_ok = np.array([0, 1, 2, 3, 0, 1, 2, 3], dtype=np.uint8)
    zeros_n1 = np.zeros(n + 1, dtype=np.float64)
    zeros_256 = np.zeros(256, dtype=np.float64)
    zeros_nn = np.zeros((n, n), dtype=np.float64)
    zeros_16 = np.zeros(16, dtype=np.float64)
    pair_ok = np.zeros(16, dtype=np.uint8)
    tr = np.zeros((n, n), dtype=np.int32)
    mfe = ctypes.c_double(0.0)
    # Invalid base code (>= 4) rejected with -1.
    assert lib.oml_zuker_mfe_dp(
        n, codes_bad.ctypes.data, 12, zeros_n1.ctypes.data, zeros_n1.ctypes.data, zeros_n1.ctypes.data,
        zeros_256.ctypes.data, zeros_nn.ctypes.data, zeros_16.ctypes.data, pair_ok.ctypes.data,
        zeros_nn.ctypes.data, zeros_nn.ctypes.data, 3.4, 0.4, 0.5,
        tr.ctypes.data, tr.ctypes.data, tr.ctypes.data, ctypes.byref(mfe),
    ) == -1
    # Non-positive n, negative max_il, and NULL output pointer rejected with -1.
    assert lib.oml_zuker_mfe_dp(
        0, codes_ok.ctypes.data, 12, zeros_n1.ctypes.data, zeros_n1.ctypes.data, zeros_n1.ctypes.data,
        zeros_256.ctypes.data, zeros_nn.ctypes.data, zeros_16.ctypes.data, pair_ok.ctypes.data,
        0, 0, 3.4, 0.4, 0.5, tr.ctypes.data, tr.ctypes.data, tr.ctypes.data, ctypes.byref(mfe),
    ) == -1
    assert lib.oml_zuker_mfe_dp(
        n, codes_ok.ctypes.data, -1, zeros_n1.ctypes.data, zeros_n1.ctypes.data, zeros_n1.ctypes.data,
        zeros_256.ctypes.data, zeros_nn.ctypes.data, zeros_16.ctypes.data, pair_ok.ctypes.data,
        0, 0, 3.4, 0.4, 0.5, tr.ctypes.data, tr.ctypes.data, tr.ctypes.data, ctypes.byref(mfe),
    ) == -1
    assert lib.oml_zuker_mfe_dp(
        n, codes_ok.ctypes.data, 12, zeros_n1.ctypes.data, zeros_n1.ctypes.data, zeros_n1.ctypes.data,
        zeros_256.ctypes.data, zeros_nn.ctypes.data, zeros_16.ctypes.data, pair_ok.ctypes.data,
        0, 0, 3.4, 0.4, 0.5, tr.ctypes.data, tr.ctypes.data, tr.ctypes.data, None,
    ) == -1


@pytest.mark.contract
def test_native_c99_fastq_qc_bit_identical_multiline_chunks_and_errors(
    native_bio_kernels_lib: Path, tmp_path: Path, monkeypatch
):
    """Differential + chunk-boundary + negative fuzz tests for C99 oml_fastq_scan_chunk vs Python."""
    rng = random.Random(202610)
    iupac_mixed = "ACGTRYSWKMBDHVNacgtryswkmbdhvn"

    # 1. Varied lengths, all IUPAC codes (upper+lower), varied Phred+33 scores, optional repeated headers.
    rec_lines: list[str] = []
    for idx in range(250):
        rlen = rng.randint(15, 220)
        seq = "".join(rng.choices(iupac_mixed, k=rlen))
        qual = "".join(chr(rng.randint(33, 126)) for _ in range(rlen))
        if idx % 4 == 0:
            hdr, plus = f"@read_{idx}/1 1:N:0:AAA", f"+read_{idx}/1"
        elif idx % 4 == 1:
            hdr, plus = f"@read_{idx} 2:N:0:TTT", f"+read_{idx}"
        elif idx % 4 == 2:
            hdr, plus = f"@read_{idx}", "+   "
        else:
            hdr, plus = f"@read_{idx}", "+"
        rec_lines.append(f"{hdr}\n{seq}\n{plus}\n{qual}\n")
    mixed_fq = tmp_path / "mixed.fastq"
    mixed_fq.write_bytes("".join(rec_lines).encode("ascii"))

    # 2. Phred+64 + CRLF + no trailing newline + trailing CR at EOF.
    phred64_fq = tmp_path / "phred64.fastq"
    phred64_fq.write_bytes(b"@r1\r\nACGTacgt\r\n+r1\r\n@@@@IIII\r\n@r2\r\nNNTT\r\n+\r\nHHHH\r")

    # 3. Gzip compressed FASTQ.
    gz_fq = tmp_path / "mixed.fastq.gz"
    gz_fq.write_bytes(gzip.compress(mixed_fq.read_bytes(), mtime=0))

    # 4. Hybrid file: valid 4-line records followed mid-file by multi-line wrapped sequence and quality.
    hybrid_fq = tmp_path / "hybrid_multiline.fastq"
    hybrid_fq.write_bytes(
        b"@s1/1\nACGTACGT\n+\nIIIIIIII\n"
        b"@s2/1\nGGCCAA\n+s2/1\nHHHHHH\n"
        b"@m1/1\nACGT\nTGCA\n+m1/1\nIII\nIIIII\n"
        b"@s3\nTTAA\n+\nJJJJ\n"
    )

    for fq_file, offset, cycles in (
        (mixed_fq, 33, 100),
        (mixed_fq, 33, 500),
        (phred64_fq, 64, 50),
        (gz_fq, 33, 150),
        (hybrid_fq, 33, 50),
    ):
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
        py_res = fastq_qc.analyze(fq_file, phred_offset=offset, max_profile_cycles=cycles)
        monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
        c_res = fastq_qc.analyze(fq_file, phred_offset=offset, max_profile_cycles=cycles)
        assert c_res == py_res, f"C99 vs Python FASTQ mismatch on {fq_file.name}"

    # 5. Stress chunk-boundary splitting across tiny chunk sizes (including exact newline & CRLF splits).
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", "0")
    ref_hybrid = fastq_qc.analyze(hybrid_fq)
    ref_mixed = fastq_qc.analyze(mixed_fq)
    ref_phred64 = fastq_qc.analyze(phred64_fq, phred_offset=64)
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
    for tiny_chunk in (1, 5, 13, 17, 26, 64, 128):
        monkeypatch.setattr(fastq_qc, "_NATIVE_CHUNK_BYTES", tiny_chunk)
        assert fastq_qc.analyze(hybrid_fq) == ref_hybrid
        assert fastq_qc.analyze(phred64_fq, phred_offset=64) == ref_phred64
    for tiny_chunk in (17, 64, 128):
        monkeypatch.setattr(fastq_qc, "_NATIVE_CHUNK_BYTES", tiny_chunk)
        assert fastq_qc.analyze(mixed_fq) == ref_mixed

    # 6. Negative parity: every malformed FASTQ is rejected with INVALID_FASTQ under BOTH C99 and Python.
    malformed_cases: list[tuple[bytes, int]] = [
        (b"not_at\nACGT\n+\nIIII\n", 33),
        (b"@\nACGT\n+\nIIII\n", 33),
        (b"@   \nACGT\n+\nIIII\n", 33),
        (b"@/1\nACGT\n+\nIIII\n", 33),
        (b"@r1/1 2:N:0:AAA\nACGT\n+\nIIII\n", 33),
        (b"@r\x7f1\nACGT\n+\nIIII\n", 33),
        (b"@r\x011\nACGT\n+\nIIII\n", 33),
        (b"@r1\n\n+\n\n", 33),
        (b"@r1\n+oops\n+\nIIII\n", 33),
        (b"@r1\nACGTZ\n+\nIIIII\n", 33),
        (b"@r1\nACGU\n+\nIIII\n", 33),
        (b"@r1\nACGT\n+r2\nIIII\n", 33),
        (b"@r1/1\nACGT\n+r1/2\nIIII\n", 33),
        (b"@r1\nACGT\n+r1/1\nIIII\n", 33),
        (b"@r1\nACGT\n+\n", 33),
        (b"@r1\nACGT\n+\nIII\n", 33),
        (b"@r1\nACGT\n+\nIIIII\n", 33),
        (b"@r1\nACGT\n+\n\x1fIII\n", 33),
        (b"@r1\nACGT\n+\n\x7fIII\n", 33),
        (b"@r1\nACGT\n+\n?III\n", 64),
        (b"@r1\nACGT\n", 33),
        (b"@r1\nACGT\n+\nIIII\n\n", 33),
        (b"@r1\nACGT\n+\nIIII\n@r2\nACGT\n+r3\nIIII\n", 33),
    ]
    for idx, (payload, offset) in enumerate(malformed_cases):
        bad_path = tmp_path / f"bad_c99_{idx}.fastq"
        bad_path.write_bytes(payload)
        for env_val in ("0", str(native_bio_kernels_lib)):
            monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", env_val)
            with pytest.raises(ApiError) as exc_info:
                fastq_qc.analyze(bad_path, phred_offset=offset)
            assert exc_info.value.code == "INVALID_FASTQ"

    # 7. Direct C API bounds/error safety + atomic non-mutation on invalid record.
    monkeypatch.setenv("OPENMOLLAB_NATIVE_KERNELS", str(native_bio_kernels_lib))
    lib = bio.load_native_bio_kernels()
    assert lib is not None
    stats = np.array([0, 0, -1, 0], dtype=np.int64)
    comp = np.zeros(128, dtype=np.int64)
    hist = np.zeros(94, dtype=np.int64)
    cn = np.zeros(16, dtype=np.int64)
    cq = np.zeros(16, dtype=np.int64)
    cq30 = np.zeros(16, dtype=np.int64)
    consumed = ctypes.c_size_t(0)
    bad_buf = np.frombuffer(b"@r1\nACGT\n+\n\x1fIII\n", dtype=np.uint8)
    # Invalid phred_offset / max_cycles / NULL rejected with -1.
    assert lib.oml_fastq_scan_chunk(
        bad_buf.ctypes.data, len(bad_buf), 1, 32, 16, ctypes.byref(consumed),
        stats.ctypes.data, comp.ctypes.data, hist.ctypes.data, cn.ctypes.data, cq.ctypes.data, cq30.ctypes.data,
    ) == -1
    assert lib.oml_fastq_scan_chunk(
        bad_buf.ctypes.data, len(bad_buf), 1, 33, 0, ctypes.byref(consumed),
        stats.ctypes.data, comp.ctypes.data, hist.ctypes.data, cn.ctypes.data, cq.ctypes.data, cq30.ctypes.data,
    ) == -1
    assert lib.oml_fastq_scan_chunk(
        bad_buf.ctypes.data, len(bad_buf), 1, 33, 16, None,
        stats.ctypes.data, comp.ctypes.data, hist.ctypes.data, cn.ctypes.data, cq.ctypes.data, cq30.ctypes.data,
    ) == -1
    # Invalid quality byte returns -7 and leaves accumulators completely untouched.
    rc = lib.oml_fastq_scan_chunk(
        bad_buf.ctypes.data, len(bad_buf), 1, 33, 16, ctypes.byref(consumed),
        stats.ctypes.data, comp.ctypes.data, hist.ctypes.data, cn.ctypes.data, cq.ctypes.data, cq30.ctypes.data,
    )
    assert rc == -7
    assert int(consumed.value) == 0
    assert int(stats[0]) == 0 and int(comp.sum()) == 0 and int(hist.sum()) == 0


@pytest.mark.contract
def test_single_record_fasta_fastq_adapters_reject_multi_record_consistently(tmp_path):
    """CLI (design_cli_common) and MCP (mcp_workspace_tools) both reject multi-record FASTA/FASTQ with the same code."""
    from openmollab import design_cli_common, mcp_server, pipelines

    two_fa = tmp_path / "two_reads.fasta"
    two_fa.write_text(">r1\nACGTACGTACGT\n>r2\nTTTTCCCCAAAA\n", encoding="utf-8")
    two_fq = tmp_path / "two_reads.fastq"
    two_fq.write_text("@r1\nACGTACGT\n+\nIIIIIIII\n@r2\nTTTTCCCC\n+\nHHHHHHHH\n", encoding="utf-8")
    wrapped_fq = tmp_path / "wrapped_one.fastq"
    wrapped_fq.write_text("@r1\nACGT\nTGCA\n+\nIIII\nHHHH\n", encoding="utf-8")
    bad_fq = tmp_path / "bad_len.fastq"
    bad_fq.write_text("@r1\nACGTACGT\n+\nIIII\n", encoding="utf-8")

    # Single wrapped FASTQ record parses cleanly on CLI.
    wrapped = design_cli_common.parse_sanger_read_arg(f"w1={wrapped_fq}")
    assert wrapped["read"] == "ACGTTGCA" and len(wrapped["phred"]) == 8

    # CLI rejects two-record FASTA, two-record FASTQ, and two-record --part with MULTIPLE_SEQUENCE_RECORDS.
    for raw_arg in (f"r={two_fa}", f"r={two_fq}"):
        with pytest.raises(ApiError) as cli_exc:
            design_cli_common.parse_sanger_read_arg(raw_arg)
        assert cli_exc.value.code == "MULTIPLE_SEQUENCE_RECORDS"

    with pytest.raises(ApiError) as part_exc:
        design_cli_common.parse_parts_arg([f"frag={two_fa}"], None)
    assert part_exc.value.code == "MULTIPLE_SEQUENCE_RECORDS"

    with pytest.raises(ApiError) as bad_cli_exc:
        design_cli_common.parse_sanger_read_arg(f"bad={bad_fq}")
    assert bad_cli_exc.value.code == "INVALID_FASTQ"

    # MCP rejects the exact same two-record FASTA/FASTQ files with the exact same MULTIPLE_SEQUENCE_RECORDS code.
    srv = mcp_server.MCPServer(tmp_path / "mcp_ws")
    for multi_file in (two_fa, two_fq):
        with pytest.raises(ApiError) as mcp_exc:
            from openmollab import mcp_workspace_tools

            mcp_workspace_tools._mcp_run_pipeline(
                srv,
                {
                    "pipeline": "mutagenesis-to-verify",
                    "params": {
                        "stage": "verify",
                        "sanger_read_files": [{"name": "r", "file_path": str(multi_file)}],
                    },
                },
                pipelines,
            )
        assert mcp_exc.value.code == "MULTIPLE_SEQUENCE_RECORDS"

    with pytest.raises(ApiError) as bad_mcp_exc:
        from openmollab import mcp_workspace_tools

        mcp_workspace_tools._mcp_run_pipeline(
            srv,
            {
                "pipeline": "mutagenesis-to-verify",
                "params": {
                    "stage": "verify",
                    "sanger_read_files": [{"name": "bad", "file_path": str(bad_fq)}],
                },
            },
            pipelines,
        )
    assert bad_mcp_exc.value.code == "INVALID_FASTQ"

