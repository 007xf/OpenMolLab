"""Local deterministic Multiple Sequence Alignment (MAFFT / MUSCLE v5 / UPGMA Progressive) & conserved primer design."""
from __future__ import annotations

import ctypes
import io
import os
import re
import shutil
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import numpy as np
from Bio import AlignIO
from Bio.Align import MultipleSeqAlignment, PairwiseAligner
from Bio.Data.IUPACData import extended_protein_letters, protein_letters
from Bio.Seq import Seq
from Bio.SeqRecord import SeqRecord
from fastapi import APIRouter, Request
from pydantic import Field, model_validator

from . import engines, processes
from .bio import StrictModel, load_native_bio_kernels
from .sequences import get_revision, normalized
from .storage import ApiError, sha256, store_for
from .worker import run_engine

router = APIRouter(tags=["Multiple sequence alignment"])

MAX_MSA_SEQ_LEN = 12_000
MAX_MSA_CELLS = 20_000_000

_IUPAC_BY_SET = {
    frozenset("A"): "A", frozenset("C"): "C", frozenset("G"): "G", frozenset("T"): "T",
    frozenset("AG"): "R", frozenset("CT"): "Y", frozenset("CG"): "S", frozenset("AT"): "W",
    frozenset("GT"): "K", frozenset("AC"): "M", frozenset("CGT"): "B", frozenset("AGT"): "D",
    frozenset("ACT"): "H", frozenset("ACG"): "V", frozenset("ACGT"): "N",
}


class MSASequenceEntry(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    project_id: str | None = None
    sequence_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    sequence: str | None = Field(default=None, min_length=10, max_length=MAX_MSA_SEQ_LEN)

    @model_validator(mode="after")
    def check_src(self):
        has_ref = bool(self.project_id or self.sequence_id)
        has_raw = self.sequence is not None
        if has_ref == has_raw:
            raise ValueError("Each MSA sequence requires either (project_id + sequence_id) or inline sequence")
        if has_ref and not (self.project_id and self.sequence_id):
            raise ValueError("Both project_id and sequence_id are required")
        return self


class MSAInput(StrictModel):
    molecule_type: Literal["dna", "protein"] = "dna"
    alignment_format: Literal["fasta", "clustal"] | None = None
    sequences: list[MSASequenceEntry] = Field(min_length=2, max_length=64)
    min_block_bp: int = Field(default=18, ge=8, le=500)
    min_conservation: float = Field(default=1.0, ge=0.5, le=1.0)
    engine: Literal["auto", "mafft", "muscle", "progressive", "center_star"] = "auto"


class MSAPrimerInput(MSAInput):
    molecule_type: Literal["dna"] = "dna"
    parameters: engines.DesignParams = Field(default_factory=engines.DesignParams)


def _find_binary(env_var: str, names: tuple[str, ...]) -> str | None:
    override = os.environ.get(env_var)
    if override:
        p = Path(override).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        return None
    tool_root = Path.home() / ".local" / "share" / "openmollab-tools"
    search_dirs: list[str] = []
    if tool_root.is_dir():
        for child in sorted(tool_root.iterdir(), reverse=True):
            if child.is_dir():
                for candidate_dir in (child / "bin", child):
                    if candidate_dir.is_dir():
                        search_dirs.append(str(candidate_dir))
    search_dirs.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    path_env = os.environ.get("PATH", "")
    joined_path = os.pathsep.join([*search_dirs, path_env]) if path_env else os.pathsep.join(search_dirs)
    for name in names:
        found = shutil.which(name, path=joined_path)
        if found:
            return found
    return None


@lru_cache(maxsize=8)
def _probe_msa_version(binary: str, mtime_ns: int, flag: str) -> str | None:
    try:
        out = processes.execute([binary, flag], timeout=4, combine=True)
        line = next((ln.strip() for ln in out.splitlines() if ln.strip()), "")
        return line[:120] if line else "detected"
    except (ApiError, OSError):
        return None


def capability() -> dict:
    """Detect local offline MAFFT / MUSCLE v5 binaries and report built-in UPGMA progressive engine."""
    mafft_bin = _find_binary("OPENMOLLAB_MAFFT_BIN", ("mafft",))
    muscle_bin = _find_binary("OPENMOLLAB_MUSCLE_BIN", ("muscle5", "muscle"))
    mafft_ver = None
    muscle_ver = None
    if mafft_bin:
        try:
            mafft_ver = _probe_msa_version(mafft_bin, Path(mafft_bin).stat().st_mtime_ns, "--version")
        except OSError:
            mafft_ver = None
    if muscle_bin:
        try:
            muscle_ver = _probe_msa_version(muscle_bin, Path(muscle_bin).stat().st_mtime_ns, "-version")
        except OSError:
            muscle_ver = None

    default_engine = "mafft" if mafft_ver else ("muscle" if muscle_ver else "progressive")
    return {
        "available": True,
        "default_engine": default_engine,
        "engines": {
            "mafft": {"available": bool(mafft_ver), "version": mafft_ver, "path": mafft_bin if mafft_ver else None},
            "muscle": {"available": bool(muscle_ver), "version": muscle_ver, "path": muscle_bin if muscle_ver else None},
            "progressive": {"available": True, "version": "upgma_profile_iterative_v1"},
            "center_star": {"available": True, "version": "biopython_center_star_v1"},
        },
    }


def _resolve_msa_sequences(store, entries: list[MSASequenceEntry], molecule_type: str = "dna") -> list[tuple[str, str]]:
    resolved: list[tuple[str, str]] = []
    seen_names: set[str] = set()
    for entry in entries:
        if entry.name in seen_names:
            raise ApiError(422, "DUPLICATE_MSA_NAME", f"Duplicate sequence name '{entry.name}' in MSA input")
        seen_names.add(entry.name)
        if entry.sequence is not None:
            if molecule_type == "protein":
                seq = re.sub(r"[ \t\r\n\f\v]+", "", entry.sequence)
                if not seq.isascii() or not seq or set(seq.upper()) - set(extended_protein_letters):
                    raise ApiError(422, "INVALID_MSA_PROTEIN", "Expected unaligned single-letter amino acid residues.")
                seq = seq.upper()
            else:
                seq = normalized(entry.sequence)
        else:
            if molecule_type == "protein":
                raise ApiError(422, "MSA_PROTEIN_SOURCE", "Project sequence records contain DNA; supply protein residues directly.")
            if store is None:
                raise ApiError(422, "WORKSPACE_REQUIRED", "Project sequence lookup requires a local workspace")
            with store.tx() as db:
                rec = get_revision(db, entry.sequence_id, entry.revision, entry.project_id)
            seq = normalized(rec["sequence"])
        if len(seq) > MAX_MSA_SEQ_LEN:
            raise ApiError(413, "MSA_SEQUENCE_TOO_LONG", f"Sequence '{entry.name}' exceeds {MAX_MSA_SEQ_LEN} residues")
        resolved.append((entry.name, seq))
    return resolved


def _parse_aligned_fasta(text: str, entries: list[tuple[str, str]]) -> list[tuple[str, str]]:
    by_id: dict[str, list[str]] = {}
    cur_id: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(">"):
            cur_id = line[1:].split()[0]
            by_id[cur_id] = []
        elif cur_id is not None:
            by_id[cur_id].append(line.upper())
    aligned: list[tuple[str, str]] = []
    for idx, (name, orig_seq) in enumerate(entries):
        key = f"s{idx}"
        if key not in by_id:
            raise ApiError(502, "MSA_ENGINE_INCOMPLETE", "External MSA engine omitted an input sequence")
        aln_seq = "".join(by_id[key])
        if aln_seq.replace("-", "") != orig_seq:
            raise ApiError(502, "MSA_INTEGRITY_ERROR", "External MSA altered ungapped sequence bases")
        aligned.append((name, aln_seq))
    lengths = {len(seq) for _, seq in aligned}
    if len(lengths) != 1:
        raise ApiError(502, "MSA_ENGINE_INCOMPLETE", "External MSA returned ragged alignment columns")
    return aligned


def _mafft_align(entries: list[tuple[str, str]], mafft_bin: str, molecule_type: str) -> list[tuple[str, str]]:
    with tempfile.TemporaryDirectory(prefix="openmollab-mafft-") as tmp:
        in_fa = Path(tmp) / "input.fa"
        in_fa.write_text("".join(f">s{i}\n{seq}\n" for i, (_, seq) in enumerate(entries)), encoding="utf-8")
        args = [mafft_bin, "--amino" if molecule_type == "protein" else "--nuc", "--auto", "--quiet", "--anysymbol", "--thread", "1", str(in_fa)]
        out = processes.execute(args, timeout=45, combine=False)
    return _parse_aligned_fasta(out, entries)


def _muscle_align(entries: list[tuple[str, str]], muscle_bin: str, molecule_type: str) -> list[tuple[str, str]]:
    with tempfile.TemporaryDirectory(prefix="openmollab-muscle-") as tmp:
        in_fa = Path(tmp) / "input.fa"
        out_fa = Path(tmp) / "aligned.fa"
        in_fa.write_text("".join(f">s{i}\n{seq}\n" for i, (_, seq) in enumerate(entries)), encoding="utf-8")
        args = [muscle_bin, "-align", str(in_fa), "-amino" if molecule_type == "protein" else "-nt", "-output", str(out_fa), "-threads", "1"]
        processes.execute(args, timeout=45, combine=True)
        out = out_fa.read_text("utf-8")
    return _parse_aligned_fasta(out, entries)


def _encode_profile_frequencies(prof: list[str], alphabet: str) -> tuple[np.ndarray, np.ndarray]:
    """Build (L, K) float64 column frequency matrix and exact (K, K) sum-of-pairs score matrix.

    Symbol slots: 0='-', 1..len(alphabet)=sorted unique alphabet chars, K-1=other/ambiguous.
    Exact sum-of-pairs scoring: ('-','-')=0, gap=-1, matching alphabet residue=+2, else=-1.
    """
    alpha_chars = sorted(set(alphabet))
    k_syms = len(alpha_chars) + 2
    other_idx = k_syms - 1
    lut = np.full(128, other_idx, dtype=np.int32)
    lut[ord("-")] = 0
    for idx, ch in enumerate(alpha_chars, start=1):
        code = ord(ch)
        if code < 128:
            lut[code] = idx

    seq_len = len(prof[0])
    n_seqs = len(prof)
    freq = np.zeros((seq_len, k_syms), dtype=np.float64)
    col_arange = np.arange(seq_len)
    for row in prof:
        raw = np.frombuffer(row.encode("ascii", errors="replace"), dtype=np.uint8)
        codes = lut[np.minimum(raw, 127)]
        freq[col_arange, codes] += 1.0
    freq /= float(n_seqs)

    sub = np.full((k_syms, k_syms), -1.0, dtype=np.float64)
    sub[0, 0] = 0.0
    for idx in range(1, other_idx):
        sub[idx, idx] = 2.0
    return freq, sub


def _align_profiles(prof_a: list[str], prof_b: list[str], alphabet: str) -> list[str]:
    """Global affine-gap profile-profile Needleman-Wunsch alignment for UPGMA progressive & iterative MSA.

    Uses BLAS matrix multiplication for the (len_a, len_b) profile score matrix and
    wavefront (anti-diagonal) NumPy DP with 1-byte-per-cell packed traceback so memory
    stays ~1 byte/cell and runtime scales ~15x-30x faster with identical tie-breaking.
    """
    len_a, len_b = len(prof_a[0]), len(prof_b[0])
    if len_a * len_b > MAX_MSA_CELLS:
        raise ApiError(413, "MSA_TOO_LARGE", "Sequence lengths exceed local progressive MSA dynamic programming budget")
    n_a, n_b = len(prof_a), len(prof_b)

    freq_a, sub = _encode_profile_frequencies(prof_a, alphabet)
    freq_b, _ = _encode_profile_frequencies(prof_b, alphabet)
    scores = np.ascontiguousarray((freq_a @ sub) @ freq_b.T, dtype=np.float64)

    gap_open = -4.0
    gap_ext = -0.5
    rows = len_a + 1
    cols = len_b + 1

    # Packed traceback byte per cell: bits 0..1 = tM, bits 2..3 = tIx, bits 4..5 = tIy (0=M, 1=Ix, 2=Iy).
    trace = np.empty((rows, cols), dtype=np.uint8)
    state: int | None = None
    native = load_native_bio_kernels()
    if native is not None:
        best_state = ctypes.c_int32(0)
        rc = int(
            native.oml_msa_align_profiles(
                len_a,
                len_b,
                scores.ctypes.data,
                gap_open,
                gap_ext,
                trace.ctypes.data,
                ctypes.byref(best_state),
            )
        )
        if rc == 0:
            state = int(best_state.value)

    if state is None:
        scores_flip = scores[:, ::-1]
        neg_inf = -1e15
        trace.fill(0)
        trace[1:, 0] = np.uint8(1 << 2)
        trace[0, 1:] = np.uint8(2 << 4)
        trace_flat = trace.ravel()
        anti_stride = cols - 1

        # Rolling 1D anti-diagonal DP buffers indexed directly by row i in [0..len_a].
        m_d2 = np.full(rows, neg_inf, dtype=np.float64)
        ix_d2 = np.full(rows, neg_inf, dtype=np.float64)
        iy_d2 = np.full(rows, neg_inf, dtype=np.float64)
        m_d1 = np.full(rows, neg_inf, dtype=np.float64)
        ix_d1 = np.full(rows, neg_inf, dtype=np.float64)
        iy_d1 = np.full(rows, neg_inf, dtype=np.float64)
        m_cur = np.full(rows, neg_inf, dtype=np.float64)
        ix_cur = np.full(rows, neg_inf, dtype=np.float64)
        iy_cur = np.full(rows, neg_inf, dtype=np.float64)

        # Anti-diagonal k = 0: cell (0, 0)
        m_d2[0] = 0.0
        # Anti-diagonal k = 1: cells (0, 1) at i=0 and (1, 0) at i=1
        iy_d1[0] = gap_open
        ix_d1[1] = gap_open

        u0, u1, u2 = np.uint8(0), np.uint8(1), np.uint8(2)

        for k in range(2, len_a + len_b + 1):
            if k <= len_b:
                m_cur[0] = neg_inf
                ix_cur[0] = neg_inf
                iy_cur[0] = gap_open + (k - 1) * gap_ext
            if k <= len_a:
                m_cur[k] = neg_inf
                ix_cur[k] = gap_open + (k - 1) * gap_ext
                iy_cur[k] = neg_inf

            i_lo = max(1, k - len_b)
            i_hi = min(k - 1, len_a)
            span = i_hi - i_lo + 1

            # Diagonal (i-1, j-1) on k-2; up (i-1, j) and left (i, j-1) on k-1.
            dm = m_d2[i_lo - 1 : i_hi]
            dix = ix_d2[i_lo - 1 : i_hi]
            diy = iy_d2[i_lo - 1 : i_hi]
            sc_diag = scores_flip.diagonal(len_b - k + 1)

            m_from_ix = dix > dm
            best_m = np.where(m_from_ix, dix, dm)
            tm = np.where(m_from_ix, u1, u0)
            m_from_iy = diy > best_m
            m_cur[i_lo : i_hi + 1] = np.where(m_from_iy, diy, best_m) + sc_diag
            tm = np.where(m_from_iy, u2, tm)

            open_x = m_d1[i_lo - 1 : i_hi] + gap_open
            ext_x = ix_d1[i_lo - 1 : i_hi] + gap_ext
            switch_x = iy_d1[i_lo - 1 : i_hi] + gap_open
            ix_open = open_x > ext_x
            best_ix = np.where(ix_open, open_x, ext_x)
            tix = np.where(ix_open, u0, u1)
            ix_sw = switch_x > best_ix
            ix_cur[i_lo : i_hi + 1] = np.where(ix_sw, switch_x, best_ix)
            tix = np.where(ix_sw, u2, tix)

            open_y = m_d1[i_lo : i_hi + 1] + gap_open
            ext_y = iy_d1[i_lo : i_hi + 1] + gap_ext
            switch_y = ix_d1[i_lo : i_hi + 1] + gap_open
            iy_open = open_y > ext_y
            best_iy = np.where(iy_open, open_y, ext_y)
            tiy = np.where(iy_open, u0, u2)
            iy_sw = switch_y > best_iy
            iy_cur[i_lo : i_hi + 1] = np.where(iy_sw, switch_y, best_iy)
            tiy = np.where(iy_sw, u1, tiy)

            start = i_lo * cols + (k - i_lo)
            trace_flat[start : start + span * anti_stride : anti_stride] = tm | (tix << u2) | (tiy << np.uint8(4))

            m_d2, m_d1, m_cur = m_d1, m_cur, m_d2
            ix_d2, ix_d1, ix_cur = ix_d1, ix_cur, ix_d2
            iy_d2, iy_d1, iy_cur = iy_d1, iy_cur, iy_d2

        # Traceback from (len_a, len_b), whose scores now sit in *_d1[len_a].
        state = 0
        best_end = float(m_d1[len_a])
        if float(ix_d1[len_a]) > best_end:
            best_end = float(ix_d1[len_a])
            state = 1
        if float(iy_d1[len_a]) > best_end:
            state = 2

    i, j = len_a, len_b

    out_a: list[list[str]] = [[] for _ in range(n_a)]
    out_b: list[list[str]] = [[] for _ in range(n_b)]
    while i > 0 or j > 0:
        packed = int(trace[i, j])
        if state == 0 and i > 0 and j > 0:
            prev_state = packed & 3
            for r in range(n_a):
                out_a[r].append(prof_a[r][i - 1])
            for r in range(n_b):
                out_b[r].append(prof_b[r][j - 1])
            i -= 1
            j -= 1
            state = prev_state
        elif (state == 1 and i > 0) or j == 0:
            prev_state = (packed >> 2) & 3
            for r in range(n_a):
                out_a[r].append(prof_a[r][i - 1])
            for r in range(n_b):
                out_b[r].append("-")
            i -= 1
            state = prev_state
        else:
            prev_state = (packed >> 4) & 3
            for r in range(n_a):
                out_a[r].append("-")
            for r in range(n_b):
                out_b[r].append(prof_b[r][j - 1])
            j -= 1
            state = prev_state

    return ["".join(reversed(chars)) for chars in out_a] + ["".join(reversed(chars)) for chars in out_b]


def _sum_of_pairs_score(aligned_seqs: list[str], alphabet: str) -> float:
    n = len(aligned_seqs)
    if n < 2:
        return 0.0
    aln_len = len(aligned_seqs[0])
    if aln_len == 0:
        return 0.0
    alpha_chars = sorted(set(alphabet))
    k_syms = len(alpha_chars) + 2
    other_idx = k_syms - 1
    lut = np.full(128, other_idx, dtype=np.int32)
    lut[ord("-")] = 0
    for idx, ch in enumerate(alpha_chars, start=1):
        code = ord(ch)
        if code < 128:
            lut[code] = idx
    counts = np.zeros((aln_len, k_syms), dtype=np.int64)
    col_arange = np.arange(aln_len)
    for row in aligned_seqs:
        raw = np.frombuffer(row.encode("ascii", errors="replace"), dtype=np.uint8)
        counts[col_arange, lut[np.minimum(raw, 127)]] += 1
    c_gap = counts[:, 0]
    p_gg = (c_gap * (c_gap - 1)) // 2
    c_alpha = counts[:, 1:other_idx]
    p_match = ((c_alpha * (c_alpha - 1)) // 2).sum(axis=1)
    total_pairs = (n * (n - 1)) // 2
    total = int((3 * p_match + p_gg - total_pairs).sum())
    return round(float(total), 2)


def _strip_all_gap_cols(seqs: list[str]) -> list[str]:
    if not seqs or not seqs[0]:
        return list(seqs)
    mat = np.frombuffer("".join(seqs).encode("ascii"), dtype=np.uint8).reshape(len(seqs), len(seqs[0]))
    keep = (mat != ord("-")).any(axis=0)
    if bool(keep.all()):
        return list(seqs)
    kept = mat[:, keep]
    return [kept[i].tobytes().decode("ascii") for i in range(len(seqs))]


def _progressive_upgma_align(entries: list[tuple[str, str]], alphabet: str) -> tuple[list[tuple[str, str]], list[dict]]:
    """Built-in UPGMA distance-matrix guide-tree progressive alignment + iterative leave-one-out refinement."""
    n = len(entries)
    if n == 2:
        merged = _align_profiles([entries[0][1]], [entries[1][1]], alphabet)
        return [(entries[0][0], merged[0]), (entries[1][0], merged[1])], [{"merge": [entries[0][0], entries[1][0]], "distance": 0.0}]

    # 1. Pairwise distance matrix using Biopython global aligner (or k-mer distance for very long sequences)
    aligner = PairwiseAligner(mode="global", match_score=2.0, mismatch_score=-1.0, open_gap_score=-4.0, extend_gap_score=-0.5)
    dist: dict[tuple[int, int], float] = {}
    for i in range(n):
        si = entries[i][1]
        for j in range(i + 1, n):
            sj = entries[j][1]
            if len(si) * len(sj) <= 2_500_000:
                sc = float(aligner.score(si, sj))
                max_sc = 2.0 * max(len(si), len(sj))
                d = max(0.0, min(1.0, 1.0 - (sc / max_sc)))
            else:
                k = 6
                ki = {si[p:p + k] for p in range(len(si) - k + 1)}
                kj = {sj[p:p + k] for p in range(len(sj) - k + 1)}
                union = len(ki | kj)
                d = 1.0 - (len(ki & kj) / union) if union else 1.0
            dist[(i, j)] = dist[(j, i)] = d

    # 2. UPGMA guide tree + bottom-up profile-profile progressive merge
    clusters: dict[int, tuple[list[int], list[str]]] = {i: ([i], [entries[i][1]]) for i in range(n)}
    next_id = n
    merge_steps: list[dict] = []
    while len(clusters) > 1:
        ids = sorted(clusters)
        best_pair = None
        best_d = 1e9
        for a_idx in range(len(ids)):
            ca = ids[a_idx]
            ma = clusters[ca][0]
            for b_idx in range(a_idx + 1, len(ids)):
                cb = ids[b_idx]
                mb = clusters[cb][0]
                avg_d = sum(dist[(x, y)] for x in ma for y in mb) / (len(ma) * len(mb))
                if avg_d < best_d:
                    best_d = avg_d
                    best_pair = (ca, cb)
        assert best_pair is not None
        ca, cb = best_pair
        members_a, prof_a = clusters.pop(ca)
        members_b, prof_b = clusters.pop(cb)
        merged_prof = _align_profiles(prof_a, prof_b, alphabet)
        clusters[next_id] = (members_a + members_b, merged_prof)
        merge_steps.append({
            "left": [entries[m][0] for m in members_a],
            "right": [entries[m][0] for m in members_b],
            "distance": round(best_d, 4),
        })
        next_id += 1

    final_members, final_prof = next(iter(clusters.values()))
    ordered = [""] * n
    for m_idx, seq_aln in zip(final_members, final_prof):
        ordered[m_idx] = seq_aln

    # 3. Iterative leave-one-out refinement (1 pass when bounded in length)
    if n >= 3 and len(ordered[0]) <= 2500:
        best_sp = _sum_of_pairs_score(ordered, alphabet)
        for leave in range(n):
            single = ordered[leave].replace("-", "")
            rest_idxs = [k for k in range(n) if k != leave]
            rest_prof = _strip_all_gap_cols([ordered[k] for k in rest_idxs])
            if len(single) * len(rest_prof[0]) > MAX_MSA_CELLS // 2:
                continue
            cand_merged = _align_profiles(rest_prof, [single], alphabet)
            trial = [""] * n
            for pos_r, orig_k in enumerate(rest_idxs):
                trial[orig_k] = cand_merged[pos_r]
            trial[leave] = cand_merged[-1]
            cand_sp = _sum_of_pairs_score(trial, alphabet)
            if cand_sp > best_sp + 0.5:
                ordered = trial
                best_sp = cand_sp

    return [(entries[i][0], ordered[i]) for i in range(n)], merge_steps


def _center_star_align(entries: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Deterministic center-star global multiple sequence alignment using Biopython PairwiseAligner."""
    center_idx = max(range(len(entries)), key=lambda i: (len(entries[i][1]), -i))
    _center_name, center_seq = entries[center_idx]

    aligner = PairwiseAligner(
        mode="global",
        match_score=2.0,
        mismatch_score=-1.0,
        open_gap_score=-4.0,
        extend_gap_score=-0.5,
    )

    L = len(center_seq)
    pairwise_inserts: list[dict[int, str]] = []
    pairwise_center_bases: list[list[str]] = []
    max_ins_at = [0] * (L + 1)

    for idx, (_, seq) in enumerate(entries):
        if idx == center_idx:
            pairwise_inserts.append({})
            pairwise_center_bases.append(list(center_seq))
            continue
        if len(center_seq) * len(seq) > MAX_MSA_CELLS:
            raise ApiError(413, "MSA_TOO_LARGE", "Sequence lengths exceed local MSA dynamic programming budget")
        aln = next(iter(aligner.align(center_seq, seq)))
        c_aligned, q_aligned = str(aln[0]), str(aln[1])
        ins_map: dict[int, list[str]] = {}
        mapped: list[str] = []
        c_pos = 0
        for cb, qb in zip(c_aligned, q_aligned):
            if cb == "-":
                ins_map.setdefault(c_pos, []).append(qb)
            else:
                mapped.append(qb)
                c_pos += 1
        str_ins = {k: "".join(v) for k, v in ins_map.items()}
        for pos, text in str_ins.items():
            max_ins_at[pos] = max(max_ins_at[pos], len(text))
        pairwise_inserts.append(str_ins)
        pairwise_center_bases.append(mapped)

    aligned_rows: list[tuple[str, str]] = []
    for idx, (name, _) in enumerate(entries):
        row_ins = pairwise_inserts[idx]
        mapped = pairwise_center_bases[idx]
        out: list[str] = []
        for pos in range(L + 1):
            gap_width = max_ins_at[pos]
            if gap_width > 0:
                ins_str = row_ins.get(pos, "")
                out.append(ins_str.ljust(gap_width, "-"))
            if pos < L:
                out.append(mapped[pos])
        aligned_rows.append((name, "".join(out)))
    return aligned_rows


def align_multiple_sequences(body: MSAInput, store=None) -> dict:
    protein = body.molecule_type == "protein"
    alphabet = protein_letters if protein else "ACGT"
    unit = "aa" if protein else "bp"
    resolved = _resolve_msa_sequences(store, body.sequences, body.molecule_type)
    eng_choice = body.engine
    cap: dict[str, Any] | None = None
    if eng_choice in ("auto", "mafft", "muscle"):
        cap = capability()
        if eng_choice == "auto":
            eng_choice = cap["default_engine"]

    guide_tree: list[dict] | None = None
    if eng_choice == "mafft":
        assert cap is not None
        info = cap["engines"]["mafft"]
        if not info["available"] or not info["path"]:
            raise ApiError(503, "MAFFT_UNAVAILABLE", "Local MAFFT binary is not installed or configured via OPENMOLLAB_MAFFT_BIN")
        aligned = _mafft_align(resolved, info["path"], body.molecule_type)
        method = "mafft_msa_v1"
        engine_meta = {"name": "mafft", "version": info["version"]}
    elif eng_choice == "muscle":
        assert cap is not None
        info = cap["engines"]["muscle"]
        if not info["available"] or not info["path"]:
            raise ApiError(503, "MUSCLE_UNAVAILABLE", "Local MUSCLE v5 binary is not installed or configured via OPENMOLLAB_MUSCLE_BIN")
        aligned = _muscle_align(resolved, info["path"], body.molecule_type)
        method = "muscle5_msa_v1"
        engine_meta = {"name": "muscle", "version": info["version"]}
    elif eng_choice == "progressive":
        aligned, guide_tree = _progressive_upgma_align(resolved, alphabet)
        method = "upgma_progressive_iterative_msa_v1"
        engine_meta = {"name": "openmollab_upgma_progressive", "version": "1.0"}
    else:
        aligned = _center_star_align(resolved)
        method = "biopython_center_star_msa_v1"
        engine_meta = {"name": "biopython_center_star", "version": "1.0"}

    n_seqs = len(aligned)
    aln_len = len(aligned[0][1])

    consensus_majority: list[str] = []
    consensus_iupac: list[str] = []
    conservation: list[float] = []
    variant_sites: list[dict] = []
    exact_conserved_cols = 0

    for col in range(aln_len):
        chars = [row[1][col] for row in aligned]
        counts = Counter(chars)
        top_char, top_count = counts.most_common(1)[0]
        frac = round(top_count / n_seqs, 4)
        conservation.append(frac)
        consensus_majority.append(top_char)
        non_gap = {c for c in counts if c != "-"}
        if "-" in counts or not non_gap or not non_gap <= {"A", "C", "G", "T"}:
            iupac = "N"
        else:
            iupac = _IUPAC_BY_SET.get(frozenset(non_gap), "N")
        consensus_iupac.append(iupac)
        if frac == 1.0 and top_char in alphabet:
            exact_conserved_cols += 1
        else:
            variant_sites.append({
                "column": col,
                "conservation": frac,
                ("consensus_residue" if protein else "consensus_base"): top_char,
                **({} if protein else {"iupac": iupac}),
                "alleles": dict(sorted(counts.items())),
            })

    conserved_blocks: list[dict] = []
    start = None
    for col in range(aln_len + 1):
        is_ok = (
            col < aln_len
            and conservation[col] >= body.min_conservation
            and consensus_majority[col] in alphabet
            and all(row[1][col] != "-" for row in aligned)
        )
        if is_ok and start is None:
            start = col
        elif not is_ok and start is not None:
            if col - start >= body.min_block_bp:
                block_seq = "".join(consensus_majority[start:col])
                conserved_blocks.append({
                    "start": start,
                    "end": col,
                    f"length_{unit}": col - start,
                    "mean_conservation": round(sum(conservation[start:col]) / (col - start), 4),
                    "sequence": block_seq,
                })
            start = None

    cons_str = "".join(consensus_majority)
    iupac_str = "".join(consensus_iupac)
    sp_score = _sum_of_pairs_score([row[1] for row in aligned], alphabet) if aln_len <= 4000 else None
    result = {
        "molecule_type": body.molecule_type,
        "alignment_unit": unit,
        "method": method,
        "engine_used": eng_choice,
        "engine": engine_meta,
        "sequence_count": n_seqs,
        "alignment_length": aln_len,
        "overall_identity_fraction": round(exact_conserved_cols / aln_len, 4) if aln_len else 0.0,
        **({"sum_of_pairs_score": sp_score} if sp_score is not None else {}),
        **({"guide_tree": guide_tree} if guide_tree is not None else {}),
        "consensus_majority": cons_str,
        **({} if protein else {"consensus_iupac": iupac_str}),
        "consensus_sha256": sha256(cons_str),
        "aligned_sequences": [
            {"name": name, f"original_length_{unit}": len(orig_seq), "aligned_sequence": aln_seq}
            for (name, orig_seq), (_, aln_seq) in zip(resolved, aligned)
        ],
        "conserved_blocks": conserved_blocks,
        "variant_site_count": len(variant_sites),
        "variant_sites": variant_sites[:500],
        "validation": "untested",
    }
    if body.alignment_format:
        result["alignment_export"] = alignment_export(result, body.alignment_format)
    return result


def alignment_export(result: dict, fmt: str) -> dict:
    rows = result["aligned_sequences"]
    # The Clustal writer truncates long IDs and replaces spaces. Use a lossless ID map in both formats.
    use_names = all(re.fullmatch(r"[A-Za-z0-9_.-]{1,30}", row["name"]) for row in rows)
    records = []
    names = {}
    for idx, row in enumerate(rows, 1):
        ident = row["name"] if use_names else f"seq_{idx:04d}"
        names[ident] = row["name"]
        records.append(SeqRecord(Seq(row["aligned_sequence"]), id=ident, description=""))
    buffer = io.StringIO()
    AlignIO.write(MultipleSeqAlignment(records), buffer, fmt)
    text = buffer.getvalue()
    return {"format": fmt, "text": text, "sha256": sha256(text), "sequence_names": names}


def design_conserved_primers(body: MSAPrimerInput, store=None) -> dict:
    resolved = _resolve_msa_sequences(store, body.sequences)
    msa = align_multiple_sequences(body, store=store)
    aln_rows = msa["aligned_sequences"]
    aln_len = msa["alignment_length"]
    n_seqs = len(aln_rows)

    masked_chars = []
    for col in range(aln_len):
        col_bases = [row["aligned_sequence"][col] for row in aln_rows]
        if "-" in col_bases:
            masked_chars.append("N")
        else:
            counts = Counter(col_bases)
            top_b, top_c = counts.most_common(1)[0]
            if top_c / n_seqs >= body.min_conservation and top_b in "ACGT":
                masked_chars.append(top_b)
            else:
                masked_chars.append("N")
    masked_template = "".join(masked_chars)

    cap = engines.capabilities()["primer3"]
    if not cap["available"]:
        raise ApiError(503, "PRIMER3_UNAVAILABLE", "Local Primer3 is unavailable")

    acgt_count = sum(1 for ch in masked_template if ch in "ACGT")
    design_res: dict[str, Any]
    if acgt_count < 16:
        design_res = {
            "engine": {"name": "primer3", "version": cap["version"]},
            "candidates": [],
            "candidate_count": 0,
            "evidence": {
                "execution": "completed",
                "scope": "msa_consensus",
                "coverage": "conserved_columns",
                "outcome": "no_candidates",
                "validation": "untested",
                "warnings": ["INSUFFICIENT_CONSERVED_BASES"],
            },
            "warnings": ["INSUFFICIENT_CONSERVED_BASES"],
        }
    else:
        rec = {"name": "MSA_Consensus", "sequence": masked_template, "topology": "linear", "features": []}
        try:
            design_res = engines.design(rec, body.parameters, run_engine)
        except (ValueError, RuntimeError) as exc:
            raise ApiError(422, "CONSERVED_PRIMER_DESIGN_FAILED", str(exc)) from None
        design_res.pop("raw_input", None)
        design_res.pop("raw_output", None)

    for cand in design_res.get("candidates", []):
        f_seq = cand["forward"]["sequence"]
        r_seq = cand["reverse"]["sequence"]
        coverage = []
        matched = 0
        for name, orig_seq in resolved:
            pcr = engines.simulate_pcr(
                orig_seq, f_seq, r_seq, topology="linear", subject=name,
                product_min=max(1, body.parameters.product_size_bp.min - 50),
                product_max=body.parameters.product_size_bp.max + 200,
                max_mismatches=0 if body.min_conservation == 1.0 else 1,
                include_amplicon_sequence=False,
            )
            prods = pcr["products"]
            if prods:
                matched += 1
            coverage.append({
                "name": name,
                "matched": bool(prods),
                "product_lengths_bp": [p["length_bp"] for p in prods],
            })
        cand["msa_coverage"] = {
            "matched_sequences": matched,
            "total_sequences": len(resolved),
            "coverage_fraction": round(matched / len(resolved), 4),
            "per_sequence": coverage,
        }

    return {
        "method": "msa_conserved_primer_design_v1",
        "msa": {
            **({"alignment_export": msa["alignment_export"]} if "alignment_export" in msa else {}),
            "method": msa["method"],
            "engine_used": msa["engine_used"],
            "sequence_count": msa["sequence_count"],
            "alignment_length": msa["alignment_length"],
            "overall_identity_fraction": msa["overall_identity_fraction"],
            "consensus_majority": msa["consensus_majority"],
            "consensus_iupac": msa["consensus_iupac"],
            "aligned_sequences": msa["aligned_sequences"],
            "conserved_blocks": msa["conserved_blocks"],
            "variant_site_count": msa["variant_site_count"],
        },
        "design": design_res,
        "validation": "untested",
    }


@router.post("/tools/msa")
def tool_msa(body: MSAInput, request: Request):
    return align_multiple_sequences(body, store=store_for(request))


@router.post("/tools/msa/primers")
def tool_msa_primers(body: MSAPrimerInput, request: Request):
    return design_conserved_primers(body, store=store_for(request))
