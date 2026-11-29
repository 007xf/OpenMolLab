"""Shared pure helpers, sequencing plan builder, and HTML/CSV renderers for Automated Pipelines (Layer 3 helper)."""
from __future__ import annotations

import csv
import html
import io
import json
import re
from typing import Any, Literal

from Bio import Restriction
from Bio.Seq import Seq

from . import __version__, presets, primer_workflows, processes, sequences, thermo
from .storage import ApiError, Store, spreadsheet_cell

PIPELINE_SCHEMA = "openmollab.pipeline/v1"

AFFINITY_TAGS_AA: dict[str, str] = {
    "none": "",
    "his6": "HHHHHH",
    "gs_his6": "GGSGSHHHHHH",
    "flag": "DYKDDDDK",
    "ha": "YPYDVPDYA",
    "myc": "EQKLISEEDL",
    "strep": "WSHPQFEK",
}

PREFERRED_RESTRICTION_SCREEN = (
    "EcoRI", "BamHI", "HindIII", "XhoI", "NheI", "NcoI", "NdeI", "KpnI", "SacI",
    "SalI", "XbaI", "SpeI", "NotI", "AgeI", "PstI", "SphI", "BglII", "MluI",
)


def run_tool(args: list[str], data: str | None) -> str:
    return processes.execute(args, data, timeout=45, combine=False)


def step_record(
    step_id: str,
    title: str,
    status: Literal["ok", "warn", "degraded", "failed", "skipped"],
    summary: str,
    *,
    warnings: list[str] | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": step_id,
        "title": title,
        "status": status,
        "summary": summary,
        "warnings": list(warnings or []),
        **({"metrics": metrics} if metrics is not None else {}),
    }


def ensure_active_project_if_set(store: Store | None, project_id: str | None, *, purpose: str = "write") -> None:
    if not project_id:
        return
    if store is None:
        raise ApiError(422, "WORKSPACE_REQUIRED", f"A local workspace is required to {purpose} in project '{project_id}'.")
    with store.tx() as db:
        sequences.ensure_active_project(db, project_id)


def primers_to_csv(primers: list[dict[str, Any]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    writer.writerow(("name", "role", "direction", "sequence_5to3", "length_bp", "tm_c", "gc_percent", "notes"))
    for p in primers:
        seq = str(p.get("sequence") or "").upper()
        tm_val = p.get("annealing_tm_c", p.get("tm_c"))
        gc_val = p.get("gc_percent")
        writer.writerow((
            spreadsheet_cell(str(p.get("name") or "")),
            spreadsheet_cell(str(p.get("role") or "")),
            spreadsheet_cell(str(p.get("direction") or "")),
            seq,
            len(seq),
            f"{tm_val:.2f}" if isinstance(tm_val, (int, float)) else "",
            f"{gc_val:.1f}" if isinstance(gc_val, (int, float)) else "",
            spreadsheet_cell(str(p.get("notes") or "")),
        ))
    return buf.getvalue()


def render_pipeline_html(result: dict[str, Any]) -> str:
    """Render a self-contained, XSS-escaped, CSP-hardened RUO HTML report for any pipeline."""
    def esc(v: Any) -> str:
        return html.escape(str(v), quote=True)
    pipeline_name = str(result.get("pipeline", "pipeline"))
    overall = str(result.get("overall_status", "unknown"))
    summary_text = str(result.get("summary_text", ""))
    steps = result.get("steps") or []
    warnings = result.get("warnings") or []
    primers = result.get("order_primers") or []

    step_rows = "".join(
        "<tr>"
        f"<td><code>{esc(s.get('id', ''))}</code></td>"
        f"<td>{esc(s.get('title', ''))}</td>"
        f"<td><strong>{esc(s.get('status', ''))}</strong></td>"
        f"<td>{esc(s.get('summary', ''))}</td>"
        f"<td>{esc(', '.join(s.get('warnings') or []) or '—')}</td>"
        "</tr>"
        for s in steps
    )

    primer_section = ""
    if primers:
        p_rows = "".join(
            "<tr>"
            f"<td>{esc(p.get('name', ''))}</td>"
            f"<td>{esc(p.get('role', ''))}</td>"
            f"<td>{esc(p.get('direction', ''))}</td>"
            f"<td><code>{esc(p.get('sequence', ''))}</code></td>"
            f"<td>{esc(len(str(p.get('sequence', ''))))}</td>"
            f"<td>{esc(p.get('annealing_tm_c', p.get('tm_c', '—')))}</td>"
            f"<td>{esc(p.get('notes', ''))}</td>"
            "</tr>"
            for p in primers
        )
        primer_section = (
            "<h2>Oligonucleotides &amp; Primers (5′→3′)</h2>"
            "<table><thead><tr><th>Name</th><th>Role</th><th>Direction</th>"
            "<th>Sequence 5′→3′</th><th>Len (bp)</th><th>Tm (°C)</th><th>Notes</th></tr></thead>"
            f"<tbody>{p_rows}</tbody></table>"
        )

    warn_section = ""
    if warnings:
        w_items = "".join(f"<li><code>{esc(w)}</code></li>" for w in warnings)
        warn_section = f"<h2>Warnings &amp; QC Notices</h2><ul>{w_items}</ul>"

    # Strip report_html itself from the embedded JSON snapshot to avoid recursive duplication.
    snap_obj = {k: v for k, v in result.items() if k != "report_html"}
    snap_json = esc(json.dumps(snap_obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))

    return (
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src &#39;none&#39;">'
        f"<title>OpenMolLab Pipeline · {esc(pipeline_name)}</title><main>"
        f"<h1>OpenMolLab Pipeline Report: {esc(pipeline_name)}</h1>"
        f"<p><strong>Research Use Only</strong> · validation: <code>{esc(result.get('validation', 'untested'))}</code> "
        f"· OpenMolLab <code>{esc(__version__)}</code> · Overall status: <strong>{esc(overall)}</strong></p>"
        f"<p>{esc(summary_text)}</p>"
        "<h2>Pipeline Step Status</h2>"
        "<table><thead><tr><th>Step ID</th><th>Step</th><th>Status</th><th>Summary</th><th>Warnings</th></tr></thead>"
        f"<tbody>{step_rows}</tbody></table>"
        f"{primer_section}"
        f"{warn_section}"
        f"<details><summary>Complete Structured Pipeline JSON</summary><pre>{snap_json}</pre></details>"
        "</main></html>\n"
    )


def rotate_sequence_and_features(seq: str, features: list[dict], cut_pos: int) -> tuple[str, list[dict]]:
    """Rotate a circular sequence so ``cut_pos`` becomes index 0, shifting simple features modulo length."""
    n = len(seq)
    if n == 0 or cut_pos % n == 0:
        return seq, list(features)
    k = cut_pos % n
    rot_seq = seq[k:] + seq[:k]
    rot_feats: list[dict] = []
    for f in features:
        segs = f.get("segments") or []
        if len(segs) != 1 or segs[0].get("ref"):
            continue
        s, e = int(segs[0]["start"]), int(segs[0]["end"])
        length = e - s
        if length <= 0 or length > n:
            continue
        ns = (s - k) % n
        ne = ns + length
        if ne <= n:
            rot_feats.append({**f, "segments": [{**segs[0], "start": ns, "end": ne}]})
    return rot_seq, rot_feats


def detect_mcs_span(features: list[dict], seq_len: int) -> tuple[int, int] | None:
    for f in features:
        quals = f.get("qualifiers") or {}
        labels = [str(v).lower() for vals in quals.values() for v in (vals if isinstance(vals, list) else [vals])]
        if any("mcs" in lbl or "multiple cloning" in lbl or "polylinker" in lbl for lbl in labels):
            segs = f.get("segments") or []
            if len(segs) == 1 and not segs[0].get("ref"):
                s, e = int(segs[0]["start"]), int(segs[0]["end"])
                if 0 <= s < e <= seq_len:
                    return s, e
    return None


def mark_circular_interval(mask: bytearray, start: int, length: int, n: int, *, circular: bool) -> None:
    if n <= 0 or length <= 0:
        return
    if length >= n:
        for i in range(n):
            mask[i] = 1
        return
    if circular:
        for offset in range(length):
            mask[(start + offset) % n] = 1
    else:
        lo = max(0, start)
        hi = min(n, start + length)
        for i in range(lo, hi):
            mask[i] = 1


def find_uncovered_gaps(mask: bytearray, *, min_gap_bp: int = 20) -> list[tuple[int, int]]:
    n = len(mask)
    gaps: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if mask[i] == 0:
            j = i + 1
            while j < n and mask[j] == 0:
                j += 1
            if (j - i) >= min_gap_bp:
                gaps.append((i, j))
            i = j
        else:
            i += 1
    return gaps


def build_sequencing_verification_plan(
    seq: str,
    topology: Literal["linear", "circular"],
    name: str,
    *,
    region_start: int | None = None,
    region_end: int | None = None,
    read_length_bp: int = 700,
    conditions: thermo.Conditions | None = None,
) -> dict[str, Any]:
    """Match stock universal primers first, then fill uncovered regions with primer-walking oligos."""
    n = len(seq)
    circular = topology == "circular"
    r_start = 0 if region_start is None else max(0, min(n - 1, region_start))
    r_end = n if region_end is None else max(r_start + 1, min(n, region_end))
    cond = conditions or thermo.Conditions()

    univ = presets.match_universal_primers(
        presets.UniversalPrimerMatchInput(
            sequence=seq,
            topology=topology,
            name=name,
            read_length_bp=read_length_bp,
            unique_only=True,
            conditions=cond,
        )
    )

    fwd_cov = bytearray(n)
    rev_cov = bytearray(n)
    selected_universal: list[dict[str, Any]] = []
    for m in univ["matches"]:
        if not m.get("usable"):
            continue
        cov_s = int(m["coverage_start"])
        eff_len = int(m["effective_read_length_bp"])
        # Keep universal primers whose predicted read overlaps our target region [r_start, r_end).
        tmp = bytearray(n)
        mark_circular_interval(tmp, cov_s, eff_len, n, circular=circular)
        if any(tmp[idx] for idx in range(r_start, r_end)):
            selected_universal.append(m)
            mark_circular_interval(fwd_cov if int(m["strand"]) == 1 else rev_cov, cov_s, eff_len, n, circular=circular)

    combined_mask = bytearray(1 if (fwd_cov[i] or rev_cov[i]) else 0 for i in range(n))
    region_mask = bytearray(combined_mask[r_start:r_end])
    gaps_rel = find_uncovered_gaps(region_mask, min_gap_bp=15)
    gaps_abs = [(r_start + gs, r_start + ge) for gs, ge in gaps_rel]

    walking_primers: list[dict[str, Any]] = []
    seen_seqs: set[str] = {str(u["sequence"]).upper() for u in selected_universal}
    walk_warnings: list[str] = []

    if gaps_abs:
        walk_read = max(250, min(1000, read_length_bp))
        walk_overlap = min(100, max(30, walk_read // 6))
        # Merge adjacent close gaps (<= 120 bp apart) into compact walking intervals.
        merged_gaps: list[tuple[int, int]] = []
        for gs, ge in gaps_abs:
            if merged_gaps and gs - merged_gaps[-1][1] <= 120:
                merged_gaps[-1] = (merged_gaps[-1][0], ge)
            else:
                merged_gaps.append((gs, ge))
        for g_idx, (gs, ge) in enumerate(merged_gaps, start=1):
            try:
                walk = primer_workflows.design_sequencing_walking(
                    primer_workflows.PrimerWalkingInput(
                        sequence=seq,
                        topology=topology,
                        name=name,
                        read_length_bp=walk_read,
                        overlap_bp=walk_overlap,
                        strand_mode="both",
                        region_start=gs,
                        region_end=ge,
                        conditions=cond,
                    )
                )
            except ApiError as exc:
                walk_warnings.append(f"WALKING_GAP_{g_idx}_SKIPPED:{exc.code}")
                continue
            for wp in walk["primers"]:
                pseq = str(wp["sequence"]).upper()
                if pseq in seen_seqs:
                    continue
                seen_seqs.add(pseq)
                entry = {
                    **wp,
                    "name": f"Walk_G{g_idx}_{wp['name'].split('_')[-1]}",
                    "source": "designed_walking",
                    "gap_interval": [gs, ge],
                }
                walking_primers.append(entry)
                rs = int(wp["usable_read_start"])
                rlen = int(wp["usable_read_bp"])
                mark_circular_interval(fwd_cov if int(wp["strand"]) == 1 else rev_cov, rs, rlen, n, circular=circular)

    span = max(1, r_end - r_start)
    cov_1x = sum(1 for i in range(r_start, r_end) if fwd_cov[i] or rev_cov[i])
    cov_2x = sum(1 for i in range(r_start, r_end) if fwd_cov[i] and rev_cov[i])
    remaining_gaps = [
        [r_start + gs, r_start + ge]
        for gs, ge in find_uncovered_gaps(
            bytearray(1 if (fwd_cov[i] or rev_cov[i]) else 0 for i in range(r_start, r_end)),
            min_gap_bp=15,
        )
    ]

    return {
        "target_region": [r_start, r_end],
        "read_length_bp": read_length_bp,
        "universal_primers_matched": selected_universal,
        "walking_primers_designed": walking_primers,
        "universal_count": len(selected_universal),
        "walking_count": len(walking_primers),
        "initial_gap_count": len(gaps_abs),
        "remaining_uncovered_gaps": remaining_gaps,
        "coverage_summary": {
            "covered_1x_bp": cov_1x,
            "covered_1x_fraction": round(cov_1x / span, 4),
            "bidirectional_bp": cov_2x,
            "bidirectional_fraction": round(cov_2x / span, 4),
        },
        "warnings": walk_warnings,
    }


def apply_affinity_tags(protein: str, n_term_tag: str, c_term_tag: str, *, include_stop_codon: bool) -> str:
    clean = re.sub(r"\s+", "", protein).upper()
    has_stop = clean.endswith("*")
    core = clean[:-1] if has_stop else clean
    n_aa = AFFINITY_TAGS_AA.get(n_term_tag, "")
    c_aa = AFFINITY_TAGS_AA.get(c_term_tag, "")
    if n_aa:
        if core.startswith("M"):
            core = "M" + n_aa + core[1:]
        else:
            core = "M" + n_aa + core
    if c_aa:
        core = core + c_aa
    if include_stop_codon or has_stop:
        core = core + "*"
    return core


def pre_screen_vector_restriction_pair(
    vec_seq: str,
    circular: bool,
    mcs_span: tuple[int, int] | None,
) -> list[str]:
    """Find top preferred Type IIP single-cutters on the vector to domesticate out of the insert CDS."""
    linear_vec = not circular
    seq_obj = Seq(vec_seq)
    v_len = len(vec_seq)
    single_cutters: list[str] = []
    for name in PREFERRED_RESTRICTION_SCREEN:
        enz = getattr(Restriction, name, None)
        if enz is None:
            continue
        pos = enz.search(seq_obj, linear=linear_vec)
        if len(pos) != 1:
            continue
        cut_0 = (pos[0] - 1) % v_len
        if mcs_span is not None and not (mcs_span[0] <= cut_0 <= mcs_span[1]):
            continue
        single_cutters.append(name)
        if len(single_cutters) >= 4:
            break
    return single_cutters


