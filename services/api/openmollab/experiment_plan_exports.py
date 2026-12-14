"""Multi-format protocol & To-Do renderers for Experiment Plans (Layer 3 helper)."""
from __future__ import annotations

import csv
import html
import io
import json
import re
import zipfile
from typing import Any

from . import __version__, sequence_io, sequences
from .storage import ApiError, Store, now, sha256, spreadsheet_cell


def safe_slug(name: str, fallback: str = "protocol") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (name or "").strip()).strip("._-")
    return (cleaned[:64] if cleaned else fallback)



TODO_PHASE_ORDER: tuple[str, ...] = ("prep", "design", "wetlab", "reaction", "verification", "custom")
TODO_PHASE_ZH: dict[str, str] = {
    "prep": "准备与引物订购",
    "design": "序列与引物核对",
    "wetlab": "湿实验配液与加样",
    "reaction": "扩增 / 组装 / 孵育",
    "verification": "电泳与测序验证",
    "custom": "自定义实验待办",
}
TODO_PHASE_EN: dict[str, str] = {
    "prep": "Prep & Oligo Orders",
    "design": "Sequence & Design Check",
    "wetlab": "Wet-Lab Mix & Pipetting",
    "reaction": "Amplification & Incubation",
    "verification": "Gel & Sequencing QC",
    "custom": "Custom Bench Tasks",
}


def normalize_todo_list(raw_items: Any) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_items, 1):
        row: dict[str, Any] = raw.model_dump() if hasattr(raw, "model_dump") else (dict(raw) if isinstance(raw, dict) else {})
        title = str(row.get("title") or "").strip()[:240]
        if not title:
            continue
        tid = str(row.get("id") or f"todo_{idx}").strip()[:64]
        while tid in seen:
            tid = f"{tid}_{len(out) + 1}"
        seen.add(tid)
        phase = str(row.get("phase") or "wetlab")
        if phase not in TODO_PHASE_ZH:
            phase = "custom"
        done = bool(row.get("done", False))
        completed_at = str(row["completed_at"]) if (done and row.get("completed_at")) else (now() if done else None)
        ev_id = str(row.get("linked_evidence_run_id") or "").strip()[:128] or None
        out.append({
            "id": tid,
            "title": title,
            "detail": str(row.get("detail") or "").strip()[:1000],
            "phase": phase,
            "badge": str(row.get("badge") or "").strip()[:80],
            "done": done,
            "completed_at": completed_at,
            "linked_evidence_run_id": ev_id,
            "linked_evidence_kind": str(row.get("linked_evidence_kind") or "").strip()[:64] if ev_id else "",
            "linked_evidence_label": str(row.get("linked_evidence_label") or "").strip()[:200] if ev_id else "",
            "linked_evidence_summary": str(row.get("linked_evidence_summary") or "").strip()[:240] if ev_id else "",
        })
    return out


def build_default_todo_list(
    *,
    steps: list[dict[str, Any]],
    oligos: list[dict[str, Any]],
    reagent_tables: list[dict[str, Any]],
    thermocycler_programs: list[dict[str, Any]],
    plate_layouts: list[dict[str, Any]],
    linked_sequences: list[dict[str, Any]],
    qc_checklist: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    items_raw: list[dict[str, Any]] = []
    if linked_sequences:
        names = ", ".join(str(s.get("name") or "") for s in linked_sequences[:4])
        more = f" 等 {len(linked_sequences)} 条" if len(linked_sequences) > 4 else ""
        items_raw.append({
            "title": f"核对模板与目标构筑物序列（{names}{more}）",
            "detail": "确认质粒图谱、阅读框、抗性标记与关键酶切位点无误后再开始湿实验。",
            "phase": "prep",
            "badge": f"{len(linked_sequences)} 条序列",
        })
    if oligos:
        o_names = ", ".join(str(o.get("name") or "") for o in oligos[:4])
        more = f" 等 {len(oligos)} 条" if len(oligos) > 4 else ""
        has_te = any(o.get("resuspension_buffer_ul") is not None for o in oligos)
        items_raw.append({
            "title": f"合成订购并复溶引物（{o_names}{more}）",
            "detail": "干粉引物瞬离后按 TE 复溶表配成 100 µM 母液，再按需稀释 10 µM 工作液。" if has_te else "提交合成订单，到货后配制 100 µM 母液及 10 µM 工作液。",
            "phase": "prep",
            "badge": f"{len(oligos)} 条引物",
        })
    for tbl in reagent_tables:
        t_title = str(tbl.get("title") or "配液体系").strip()
        rows = tbl.get("rows") or []
        t_note = str(tbl.get("notes") or "").strip()
        items_raw.append({
            "title": f"配制湿实验体系：{t_title}",
            "detail": t_note or f"按配液表依次加入 {len(rows)} 种组分，冰上操作并轻柔混匀瞬离。",
            "phase": "wetlab",
            "badge": f"{len(rows)} 组分",
        })
    for pl in plate_layouts:
        p_title = str(pl.get("title") or "孔板加样").strip()
        used = int(pl.get("used_well_count") or 0)
        cap = int(pl.get("capacity") or 96)
        items_raw.append({
            "title": f"按孔板布局加样并封板：{p_title}",
            "detail": "核对样本孔、阳性对照与 NTC 无模板对照位置，加样后贴光学封板膜并短暂离心。",
            "phase": "wetlab",
            "badge": f"{used}/{cap} 孔",
        })
    for prog in thermocycler_programs:
        pr_title = str(prog.get("title") or "PCR 热循环").strip()
        vol = prog.get("volume_ul") or 25
        p_steps = prog.get("steps") or []
        items_raw.append({
            "title": f"上机运行热循环程序：{pr_title}",
            "detail": f"体系 {vol} µL，共 {len(p_steps)} 个温控阶段；设定热盖温度 105°C。",
            "phase": "reaction",
            "badge": f"{vol} µL",
        })
    # Add concrete manual instructions from steps (avoiding duplicates with tables)
    seen_titles = {it["title"] for it in items_raw}
    for st in steps:
        cat = str(st.get("category") or "")
        phase: str = (
            "verification" if cat in {"qc", "verification"} else
            "reaction" if cat == "cloning" else
            "wetlab" if cat in {"wetlab", "plate"} else
            "design"
        )
        for inst in (st.get("instructions") or [])[:4]:
            text = str(inst).strip()
            if text and text not in seen_titles:
                seen_titles.add(text)
                items_raw.append({
                    "title": text[:240],
                    "detail": f"来自步骤 {st.get('index', '')}：{st.get('title', '')}",
                    "phase": phase,
                    "badge": f"Step {st.get('index', '')}",
                })
    for q in qc_checklist:
        item_txt = str(q.get("item") or "").strip()
        if not item_txt or item_txt in seen_titles:
            continue
        seen_titles.add(item_txt)
        items_raw.append({
            "title": item_txt[:240],
            "detail": str(q.get("acceptance_criteria") or "").strip(),
            "phase": "verification",
            "badge": str(q.get("target") or "QC")[:40],
        })
    if not items_raw:
        items_raw.append({
            "title": "核对实验方案参数并完成湿实验记录",
            "detail": "记录试剂批号、仪器编号与实测结果。",
            "phase": "prep",
            "badge": "常规",
        })
    return normalize_todo_list(items_raw)


def todo_summary(todos: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(todos)
    done = sum(1 for item in todos if item.get("done"))
    pct = round((done / total) * 100.0, 1) if total else 0.0
    return {"total": total, "done": done, "pending": total - done, "percent": pct}


def ensure_plan_todos(plan: dict[str, Any]) -> dict[str, Any]:
    raw_todos = plan.get("todo_list")
    # An explicitly empty checklist is distinct from a legacy plan with no checklist.
    if isinstance(raw_todos, list):
        todos = normalize_todo_list(raw_todos)
    else:
        todos = build_default_todo_list(
            steps=list(plan.get("steps") or []),
            oligos=list(plan.get("oligos") or []),
            reagent_tables=list(plan.get("reagent_tables") or []),
            thermocycler_programs=list(plan.get("thermocycler_programs") or []),
            plate_layouts=list(plan.get("plate_layouts") or []),
            linked_sequences=list(plan.get("linked_sequences") or []),
            qc_checklist=list(plan.get("qc_checklist") or []),
        )
    plan["todo_list"] = todos
    plan["todo_summary"] = todo_summary(todos)
    return plan



# ===========================================================================
# Multi-Format Protocol Renderers (HTML, Markdown, CSVs, Complete ZIP Bundle)
# ===========================================================================


def render_plan_markdown(plan: dict[str, Any]) -> str:
    lines: list[str] = [
        f"# {plan.get('title', 'Experiment Plan')}",
        "",
        f"- **Plan ID**: `{plan.get('plan_id', '')}`",
        f"- **Project**: {plan.get('project_name', '')} (`{plan.get('project_id', '')}`)",
        f"- **Source / Author**: `{plan.get('source_kind', '')}` / `{plan.get('created_by', '')}`",
        f"- **Validation Status**: `{plan.get('validation', 'untested')}` (Research Use Only — requires wet-lab experimental verification)",
        f"- **Created At**: `{plan.get('created_at', '')}`",
        f"- **SHA-256**: `{plan.get('plan_sha256', '')}`",
    ]
    if plan.get("tags"):
        lines.append("- **Tags**: " + ", ".join(f"`{t}`" for t in plan["tags"]))
    lines.append("")
    if plan.get("objective"):
        lines.extend(["## Objective", "", str(plan["objective"]), ""])
    if plan.get("summary"):
        lines.extend(["## Summary", "", str(plan["summary"]), ""])
    if plan.get("warnings"):
        lines.append("## Warnings")
        lines.append("")
        for w in plan["warnings"]:
            lines.append(f"- ⚠️ {w}")
        lines.append("")

    plan = ensure_plan_todos(dict(plan))
    if plan.get("todo_list"):
        ts = plan["todo_summary"]
        lines.extend([
            f"## Experiment To-Do Checklist ({ts['done']} / {ts['total']} completed · {ts['percent']:.0f}%)",
            "",
        ])
        for ph in TODO_PHASE_ORDER:
            grp = [it for it in plan["todo_list"] if it.get("phase") == ph]
            if not grp:
                continue
            lines.append(f"### {TODO_PHASE_ZH[ph]} ({TODO_PHASE_EN[ph]})")
            lines.append("")
            for it in grp:
                mark = "x" if it.get("done") else " "
                badge = f" `{it['badge']}`" if it.get("badge") else ""
                lines.append(f"- [{mark}] **{it.get('title', '')}**{badge}")
                if it.get("detail"):
                    lines.append(f"  - {it['detail']}")
            lines.append("")

    if plan.get("linked_sequences"):
        lines.extend([
            "## Linked Project Sequences",
            "",
            "| Name | Sequence ID | Rev | Length (bp) | Topology | Role |",
            "|---|---|---:|---:|---|---|",
        ])
        for s in plan["linked_sequences"]:
            lines.append(
                f"| {s.get('name', '')} | `{s.get('sequence_id', '')}` | {s.get('revision', 1)} "
                f"| {s.get('length_bp', 0)} | {s.get('topology', '')} | {s.get('role', '')} |"
            )
        lines.append("")

    if plan.get("oligos"):
        lines.extend([
            "## Oligonucleotide Order & Resuspension Table",
            "",
            "| Name | Sequence (5'→3') | Length (nt) | Role | Tm (°C) | TE Resuspension (µL) | Notes |",
            "|---|---|---:|---|---:|---:|---|",
        ])
        for o in plan["oligos"]:
            tm_s = f"{o['tm_c']:.1f}" if isinstance(o.get("tm_c"), (int, float)) else "—"
            te_s = f"{o['resuspension_buffer_ul']:.1f}" if isinstance(o.get("resuspension_buffer_ul"), (int, float)) else "—"
            lines.append(
                f"| {o.get('name', '')} | `{o.get('sequence', '')}` | {o.get('length_bp', len(str(o.get('sequence', ''))))} "
                f"| {o.get('role', '')} | {tm_s} | {te_s} | {o.get('notes', '')} |"
            )
        lines.append("")

    if plan.get("reagent_tables"):
        lines.extend(["## Wet-Lab Master Mixes, Buffers & Solutions", ""])
        for tbl in plan["reagent_tables"]:
            lines.append(f"### {tbl.get('title', 'Reagents')}")
            if tbl.get("notes"):
                lines.append(f"> {tbl['notes']}")
            lines.extend(["", "| Component | Amount | Final Conc | Notes |", "|---|---|---|---|"])
            for r in tbl.get("rows") or []:
                lines.append(
                    f"| {r.get('component', '')} | {r.get('amount', '')} | {r.get('final_conc', '')} | {r.get('notes', '')} |"
                )
            lines.append("")

    if plan.get("thermocycler_programs"):
        lines.extend(["## Thermocycler Programs", ""])
        for prog in plan["thermocycler_programs"]:
            lines.append(f"### {prog.get('title', 'Thermocycler')} ({prog.get('volume_ul', 25)} µL)")
            lines.extend(["", "| Step | Temp (°C) | Duration (s) | Cycles |", "|---|---:|---:|---:|"])
            for st in prog.get("steps") or []:
                dur = "∞" if st.get("duration_s") is None else str(st.get("duration_s"))
                lines.append(f"| {st.get('step', '')} | {st.get('temp_c', '')} | {dur} | {st.get('cycles', 1)} |")
            lines.append("")

    if plan.get("steps"):
        lines.extend(["## Step-by-Step Protocol", ""])
        for st in plan["steps"]:
            lines.append(f"### Step {st.get('index', '')}: {st.get('title', '')} (`{st.get('category', '')}` · `{st.get('module', '')}`)")
            lines.append("")
            if st.get("summary"):
                lines.append(str(st["summary"]))
                lines.append("")
            for inst in st.get("instructions") or []:
                lines.append(f"- [ ] {inst}")
            if st.get("instructions"):
                lines.append("")
            if st.get("metrics"):
                m_str = ", ".join(f"`{k}={v}`" for k, v in st["metrics"].items())
                lines.append(f"**Key Metrics**: {m_str}")
                lines.append("")
            for w in st.get("warnings") or []:
                lines.append(f"- ⚠️ {w}")
            if st.get("warnings"):
                lines.append("")

    if plan.get("qc_checklist"):
        lines.extend([
            "## Experimental QC Acceptance Checklist",
            "",
            "| Check | Target | Acceptance Criteria |",
            "|---|---|---|",
        ])
        for q in plan["qc_checklist"]:
            lines.append(f"| [ ] {q.get('item', '')} | {q.get('target', '')} | {q.get('acceptance_criteria', '')} |")
        lines.append("")

    if plan.get("notes"):
        lines.extend(["## Additional Notes", "", str(plan["notes"]), ""])

    lines.append(f"---\n*Generated offline by OpenMolLab v{plan.get('software_version', __version__)} · validation: untested*")
    return "\n".join(lines) + "\n"


def render_plan_html(plan: dict[str, Any]) -> str:
    esc = html.escape
    parts: list[str] = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>{esc(str(plan.get('title', 'OpenMolLab Experiment Plan')))}</title>",
        (
            "<style>"
            "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
            "max-width:960px;margin:24px auto;padding:0 20px;color:#1b1f24;line-height:1.5;font-size:14px;}"
            "h1{font-size:24px;margin:0 0 8px 0;border-bottom:2px solid #0969da;padding-bottom:8px;}"
            "h2{font-size:17px;margin:22px 0 8px 0;color:#0969da;border-bottom:1px solid #d0d7de;padding-bottom:4px;}"
            "h3{font-size:15px;margin:14px 0 6px 0;}"
            ".meta{background:#f6f8fa;border:1px solid #d0d7de;border-radius:8px;padding:12px 14px;margin:12px 0;font-size:13px;}"
            ".badge{display:inline-block;padding:2px 8px;border-radius:12px;font-size:11px;font-weight:600;margin-right:6px;}"
            ".badge-warn{background:#fff8c5;color:#9a6700;border:1px solid #d4a72c;}"
            ".badge-blue{background:#ddf4ff;color:#0969da;border:1px solid #54aeff;}"
            ".step{border:1px solid #d0d7de;border-radius:8px;padding:12px 14px;margin:10px 0;page-break-inside:avoid;}"
            "table{width:100%;border-collapse:collapse;margin:8px 0 14px 0;font-size:12.5px;}"
            "th,td{border:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top;}"
            "th{background:#f6f8fa;font-weight:600;}"
            "code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;background:#f6f8fa;padding:1px 4px;border-radius:4px;word-break:break-all;}"
            ".warn-box{background:#fff8c5;border:1px solid #d4a72c;border-radius:6px;padding:10px 12px;margin:10px 0;font-size:13px;}"
            ".footer{margin-top:28px;padding-top:10px;border-top:1px solid #d0d7de;font-size:12px;color:#57606a;}"
            "@media print{body{margin:0;padding:12px;} .step{break-inside:avoid;}}"
            "</style></head><body>"
        ),
        f"<h1>{esc(str(plan.get('title', 'Experiment Plan')))}</h1>",
        "<div class='meta'>",
        f"<span class='badge badge-warn'>validation: {esc(str(plan.get('validation', 'untested')))}</span>",
        f"<span class='badge badge-blue'>{esc(str(plan.get('source_kind', '')))} · {esc(str(plan.get('created_by', '')))}</span><br>",
        f"<strong>Project:</strong> {esc(str(plan.get('project_name', '')))} (<code>{esc(str(plan.get('project_id', '')))}</code>) · ",
        f"<strong>Plan ID:</strong> <code>{esc(str(plan.get('plan_id', '')))}</code><br>",
        f"<strong>Created:</strong> <code>{esc(str(plan.get('created_at', '')))}</code> · ",
        f"<strong>SHA-256:</strong> <code>{esc(str(plan.get('plan_sha256', '')))}</code>",
        "</div>",
    ]
    if plan.get("objective"):
        parts.append(f"<h2>Objective</h2><p>{esc(str(plan['objective']))}</p>")
    if plan.get("summary"):
        parts.append(f"<h2>Summary</h2><p>{esc(str(plan['summary']))}</p>")
    if plan.get("warnings"):
        items_html = "".join(f"<li>{esc(str(w))}</li>" for w in plan["warnings"])
        parts.append(f"<div class='warn-box'><strong>Warnings:</strong><ul>{items_html}</ul></div>")

    plan = ensure_plan_todos(dict(plan))
    if plan.get("todo_list"):
        ts = plan["todo_summary"]
        parts.append(
            f"<h2>Experiment To-Do Checklist ({ts['done']} / {ts['total']} &middot; {ts['percent']:.0f}%)</h2>"
            "<ul style='list-style:none;padding-left:0;'>"
        )
        for it in plan["todo_list"]:
            done = bool(it.get("done"))
            icon = "<span style='color:#1a7f37;font-weight:700;'>&#10003;</span>" if done else "<span style='color:#8c959f;'>&#9675;</span>"
            style = "text-decoration:line-through;color:#6e7781;" if done else ""
            badge = f" <span class='badge badge-blue'>{esc(str(it['badge']))}</span>" if it.get("badge") else ""
            det = f"<div style='font-size:12px;color:#57606a;margin-left:22px;'>{esc(str(it['detail']))}</div>" if it.get("detail") else ""
            parts.append(f"<li style='margin:6px 0;{style}'>{icon} <strong>{esc(str(it.get('title', '')))}</strong>{badge}{det}</li>")
        parts.append("</ul>")

    if plan.get("oligos"):
        parts.append("<h2>Oligonucleotide Order &amp; Resuspension</h2><table><thead><tr>"
                     "<th>Name</th><th>Sequence (5'&rarr;3')</th><th>Len</th><th>Role</th><th>Tm (&deg;C)</th><th>TE (&mu;L)</th><th>Notes</th>"
                     "</tr></thead><tbody>")
        for o in plan["oligos"]:
            tm_s = f"{o['tm_c']:.1f}" if isinstance(o.get("tm_c"), (int, float)) else "—"
            te_s = f"{o['resuspension_buffer_ul']:.1f}" if isinstance(o.get("resuspension_buffer_ul"), (int, float)) else "—"
            parts.append(
                f"<tr><td><strong>{esc(str(o.get('name', '')))}</strong></td>"
                f"<td><code>{esc(str(o.get('sequence', '')))}</code></td>"
                f"<td>{esc(str(o.get('length_bp', '')))}</td>"
                f"<td>{esc(str(o.get('role', '')))}</td>"
                f"<td>{tm_s}</td><td>{te_s}</td>"
                f"<td>{esc(str(o.get('notes', '')))}</td></tr>"
            )
        parts.append("</tbody></table>")

    if plan.get("reagent_tables"):
        parts.append("<h2>Wet-Lab Master Mixes, Buffers &amp; Solutions</h2>")
        for tbl in plan["reagent_tables"]:
            parts.append(f"<h3>{esc(str(tbl.get('title', 'Reagents')))}</h3>")
            if tbl.get("notes"):
                parts.append(f"<p><em>{esc(str(tbl['notes']))}</em></p>")
            parts.append("<table><thead><tr><th>Component</th><th>Amount</th><th>Final Conc</th><th>Notes</th></tr></thead><tbody>")
            for r in tbl.get("rows") or []:
                parts.append(
                    f"<tr><td>{esc(str(r.get('component', '')))}</td>"
                    f"<td><code>{esc(str(r.get('amount', '')))}</code></td>"
                    f"<td>{esc(str(r.get('final_conc', '')))}</td>"
                    f"<td>{esc(str(r.get('notes', '')))}</td></tr>"
                )
            parts.append("</tbody></table>")

    if plan.get("thermocycler_programs"):
        parts.append("<h2>Thermocycler Programs</h2>")
        for prog in plan["thermocycler_programs"]:
            parts.append(f"<h3>{esc(str(prog.get('title', 'Program')))} ({esc(str(prog.get('volume_ul', 25)))} &mu;L)</h3>")
            parts.append("<table><thead><tr><th>Step</th><th>Temp (&deg;C)</th><th>Duration (s)</th><th>Cycles</th></tr></thead><tbody>")
            for st in prog.get("steps") or []:
                dur = "&infin;" if st.get("duration_s") is None else esc(str(st.get("duration_s")))
                parts.append(
                    f"<tr><td>{esc(str(st.get('step', '')))}</td><td>{esc(str(st.get('temp_c', '')))}</td>"
                    f"<td>{dur}</td><td>{esc(str(st.get('cycles', 1)))}</td></tr>"
                )
            parts.append("</tbody></table>")

    if plan.get("plate_layouts"):
        parts.append("<h2>Plate Layouts</h2>")
        for pl in plan["plate_layouts"]:
            parts.append(
                f"<h3>{esc(str(pl.get('title', 'Plate')))} ({esc(str(pl.get('plate_format', '96')))}-well · "
                f"{pl.get('used_well_count', 0)}/{pl.get('capacity', 96)} wells)</h3>"
            )
            svg = str(pl.get("plate_svg") or "")
            if svg.lstrip().startswith("<svg"):
                parts.append(f"<div style='overflow-x:auto;margin:8px 0'>{svg}</div>")

    if plan.get("steps"):
        parts.append("<h2>Step-by-Step Protocol</h2>")
        for st in plan["steps"]:
            inst_html = ""
            if st.get("instructions"):
                inst_html = "<ul>" + "".join(f"<li>&#9744; {esc(str(x))}</li>" for x in st["instructions"]) + "</ul>"
            metrics_html = ""
            if st.get("metrics"):
                metrics_html = "<p>" + " · ".join(
                    f"<code>{esc(str(k))}={esc(str(v))}</code>" for k, v in st["metrics"].items()
                ) + "</p>"
            parts.append(
                f"<div class='step'><h3>Step {esc(str(st.get('index', '')))}: {esc(str(st.get('title', '')))} "
                f"<span class='badge badge-blue'>{esc(str(st.get('category', '')))}</span></h3>"
                f"<p>{esc(str(st.get('summary', '')))}</p>{inst_html}{metrics_html}</div>"
            )

    if plan.get("qc_checklist"):
        parts.append("<h2>Experimental QC Acceptance Checklist</h2><table><thead><tr>"
                     "<th>Check</th><th>Target</th><th>Acceptance Criteria</th></tr></thead><tbody>")
        for q in plan["qc_checklist"]:
            parts.append(
                f"<tr><td>&#9744; {esc(str(q.get('item', '')))}</td>"
                f"<td>{esc(str(q.get('target', '')))}</td>"
                f"<td>{esc(str(q.get('acceptance_criteria', '')))}</td></tr>"
            )
        parts.append("</tbody></table>")

    if plan.get("notes"):
        parts.append(f"<h2>Additional Notes</h2><p>{esc(str(plan['notes']))}</p>")

    parts.append(
        f"<div class='footer'>Generated 100% offline by OpenMolLab v{esc(str(plan.get('software_version', __version__)))} · "
        "Computational protocol predictions carry <code>validation: untested</code> until experimentally verified.</div>"
        "</body></html>"
    )
    return "".join(parts)


def render_plan_oligos_csv(plan: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Name", "Sequence_5to3", "Length_nt", "Role", "Tm_C", "Yield_nmol", "TE_Resuspension_uL", "Notes"])
    for o in plan.get("oligos") or []:
        writer.writerow([
            spreadsheet_cell(str(o.get("name") or "")),
            spreadsheet_cell(str(o.get("sequence") or "")),
            o.get("length_bp", len(str(o.get("sequence") or ""))),
            spreadsheet_cell(str(o.get("role") or "")),
            "" if o.get("tm_c") is None else o["tm_c"],
            "" if o.get("yield_nmol") is None else o["yield_nmol"],
            "" if o.get("resuspension_buffer_ul") is None else o["resuspension_buffer_ul"],
            spreadsheet_cell(str(o.get("notes") or "")),
        ])
    return buf.getvalue()


def render_plan_reagents_csv(plan: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Table", "Category", "Component", "Amount", "Final_Conc", "Notes"])
    for tbl in plan.get("reagent_tables") or []:
        tname = str(tbl.get("title") or "")
        cat = str(tbl.get("category") or "")
        for r in tbl.get("rows") or []:
            writer.writerow([
                spreadsheet_cell(tname),
                spreadsheet_cell(cat),
                spreadsheet_cell(str(r.get("component") or "")),
                spreadsheet_cell(str(r.get("amount") or "")),
                spreadsheet_cell(str(r.get("final_conc") or "")),
                spreadsheet_cell(str(r.get("notes") or "")),
            ])
    return buf.getvalue()


def render_plan_todo_markdown(plan: dict[str, Any]) -> str:
    plan = ensure_plan_todos(dict(plan))
    ts = plan["todo_summary"]
    lines: list[str] = [
        f"# {plan.get('title', 'Experiment Plan')} — 实验待办清单 (To-Do)",
        "",
        f"> 进度：**{ts['done']} / {ts['total']}** 已完成（{ts['percent']:.0f}%） · 项目：{plan.get('project_name', '')}",
        "",
    ]
    for ph in TODO_PHASE_ORDER:
        grp = [it for it in plan["todo_list"] if it.get("phase") == ph]
        if not grp:
            continue
        done_in_ph = sum(1 for it in grp if it.get("done"))
        lines.append(f"## {TODO_PHASE_ZH[ph]} · {TODO_PHASE_EN[ph]} ({done_in_ph}/{len(grp)})")
        lines.append("")
        for it in grp:
            mark = "x" if it.get("done") else " "
            badge = f" `{it['badge']}`" if it.get("badge") else ""
            ev_sum = str(it.get("linked_evidence_summary") or "").strip()
            ev_tag = f" · ✓ 实测归档: `{ev_sum}`" if ev_sum else ""
            lines.append(f"- [{mark}] {it.get('title', '')}{badge}{ev_tag}")
            if it.get("detail"):
                lines.append(f"  - {it['detail']}")
        lines.append("")
    lines.append(f"---\n*OpenMolLab v{plan.get('software_version', __version__)} · Offline Experiment To-Do Checklist*")
    return "\n".join(lines) + "\n"


def render_plan_todo_csv(plan: dict[str, Any]) -> str:
    plan = ensure_plan_todos(dict(plan))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Done", "Phase", "Task", "Badge", "Detail", "Linked_Evidence", "Completed_At"])
    for it in plan["todo_list"]:
        ph = str(it.get("phase") or "custom")
        writer.writerow([
            "YES" if it.get("done") else "NO",
            spreadsheet_cell(TODO_PHASE_ZH.get(ph, ph)),
            spreadsheet_cell(str(it.get("title") or "")),
            spreadsheet_cell(str(it.get("badge") or "")),
            spreadsheet_cell(str(it.get("detail") or "")),
            spreadsheet_cell(str(it.get("linked_evidence_summary") or "")),
            spreadsheet_cell(str(it.get("completed_at") or "")),
        ])
    return buf.getvalue()


def render_plan_todo_html(plan: dict[str, Any]) -> str:
    """Clean, minimalist, printable + interactive HTML To-Do checklist for bench use."""
    plan = ensure_plan_todos(dict(plan))
    esc = html.escape
    ts = plan["todo_summary"]
    phase_colors = {
        "prep": ("#0969da", "#ddf4ff"),
        "design": ("#6639ba", "#fbefff"),
        "wetlab": ("#0e7490", "#e0f7fa"),
        "reaction": ("#bc4c00", "#fff1e5"),
        "verification": ("#1a7f37", "#dafbe1"),
        "custom": ("#57606a", "#f6f8fa"),
    }
    sections: list[str] = []
    for ph in TODO_PHASE_ORDER:
        grp = [it for it in plan["todo_list"] if it.get("phase") == ph]
        if not grp:
            continue
        fg, bg = phase_colors.get(ph, ("#57606a", "#f6f8fa"))
        done_in = sum(1 for it in grp if it.get("done"))
        rows_html: list[str] = []
        for it in grp:
            done = bool(it.get("done"))
            cls = "todo-row done" if done else "todo-row"
            badge_html = (
                f"<span class='pill' style='color:{fg};background:{bg};'>{esc(str(it['badge']))}</span>"
                if it.get("badge")
                else ""
            )
            ev_sum = str(it.get("linked_evidence_summary") or "").strip()
            ev_html = (
                f"<span class='pill' style='color:#1a7f37;background:#dafbe1;'>✓ {esc(ev_sum)}</span>"
                if ev_sum
                else ""
            )
            detail_html = (
                f"<div class='todo-detail'>{esc(str(it['detail']))}</div>"
                if it.get("detail")
                else ""
            )
            rows_html.append(
                f"<label class='{cls}'>"
                f"<input type='checkbox' {'checked ' if done else ''}onchange='syncProgress()'>"
                "<span class='chk' aria-hidden='true'>"
                "<svg viewBox='0 0 16 16' width='12' height='12' fill='none' stroke='white' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round'>"
                "<polyline points='3.2 8.4 6.5 11.6 12.8 4.8'/></svg>"
                "</span>"
                "<span class='todo-body'>"
                f"<span class='todo-head'><span class='todo-title'>{esc(str(it.get('title', '')))}</span>{badge_html}{ev_html}</span>"
                f"{detail_html}"
                "</span></label>"
            )
        sections.append(
            "<section class='phase-card'>"
            f"<div class='phase-hdr'><span class='phase-dot' style='background:{fg};'></span>"
            f"<span class='phase-name'>{esc(TODO_PHASE_ZH[ph])}</span>"
            f"<span class='phase-en'>{esc(TODO_PHASE_EN[ph])}</span>"
            f"<span class='phase-cnt'>{done_in}/{len(grp)}</span></div>"
            + "".join(rows_html)
            + "</section>"
        )

    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<title>{esc(str(plan.get('title', 'Experiment To-Do')))} · To-Do</title>"
        "<style>"
        "*{box-sizing:border-box;}"
        "body{font-family:-apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC','Segoe UI',sans-serif;"
        "background:#f6f8fa;color:#1f2328;margin:0;padding:28px 18px;line-height:1.5;}"
        ".sheet{max-width:780px;margin:0 auto;background:#fff;border:1px solid #e5e9f0;border-radius:16px;"
        "padding:28px 30px;box-shadow:0 4px 20px rgba(15,23,42,.05);}"
        ".top{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;margin-bottom:16px;}"
        "h1{font-size:21px;font-weight:700;margin:0 0 4px 0;letter-spacing:-.2px;}"
        ".sub{font-size:13px;color:#656d76;margin:0;}"
        ".print-btn{border:1px solid #d0d7de;background:#f6f8fa;color:#24292f;border-radius:8px;"
        "padding:6px 12px;font-size:12.5px;font-weight:600;cursor:pointer;white-space:nowrap;}"
        ".print-btn:hover{background:#eaeef2;}"
        ".prog-wrap{margin:0 0 22px 0;}"
        ".prog-meta{display:flex;justify-content:space-between;font-size:12.5px;font-weight:600;color:#424a53;margin-bottom:6px;}"
        ".prog-track{height:8px;background:#eaeef2;border-radius:99px;overflow:hidden;}"
        ".prog-fill{height:100%;background:linear-gradient(90deg,#2da44e,#1a7f37);border-radius:99px;transition:width .2s ease;}"
        ".phase-card{margin-bottom:16px;border:1px solid #eaeef2;border-radius:12px;padding:12px 14px;background:#fcfdff;page-break-inside:avoid;}"
        ".phase-hdr{display:flex;align-items:center;gap:8px;margin-bottom:8px;padding-bottom:6px;border-bottom:1px solid #f0f3f6;}"
        ".phase-dot{width:8px;height:8px;border-radius:99px;flex-shrink:0;}"
        ".phase-name{font-size:13.5px;font-weight:700;color:#1f2328;}"
        ".phase-en{font-size:12px;color:#8c959f;}"
        ".phase-cnt{margin-left:auto;font-size:12px;font-weight:600;color:#656d76;font-variant-numeric:tabular-nums;}"
        ".todo-row{display:flex;align-items:flex-start;gap:11px;padding:8px 6px;border-radius:8px;cursor:pointer;transition:background .15s;}"
        ".todo-row:hover{background:#f3f6fa;}"
        ".todo-row input{position:absolute;opacity:0;width:1px;height:1px;}"
        ".chk{width:20px;height:20px;border-radius:99px;border:1.8px solid #afb8c1;display:inline-flex;align-items:center;justify-content:center;"
        "flex-shrink:0;margin-top:1px;background:#fff;transition:all .15s;}"
        ".chk svg{opacity:0;transform:scale(.7);transition:all .15s;}"
        ".todo-row input:checked + .chk{background:#1f883d;border-color:#1f883d;}"
        ".todo-row input:checked + .chk svg{opacity:1;transform:scale(1);}"
        ".todo-body{flex:1;min-width:0;}"
        ".todo-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}"
        ".todo-title{font-size:14px;font-weight:500;color:#1f2328;}"
        ".todo-row.done .todo-title{text-decoration:line-through;color:#8c959f;}"
        ".todo-detail{font-size:12.5px;color:#656d76;margin-top:2px;}"
        ".todo-row.done .todo-detail{color:#9aa3ad;}"
        ".pill{font-size:11px;font-weight:600;padding:1px 8px;border-radius:99px;white-space:nowrap;}"
        ".foot{margin-top:18px;padding-top:12px;border-top:1px solid #eaeef2;font-size:11.5px;color:#8c959f;display:flex;justify-content:space-between;}"
        "@media print{body{background:#fff;padding:0;} .sheet{box-shadow:none;border:none;padding:8px;} .print-btn{display:none;}}"
        "</style></head><body><div class='sheet'>"
        f"<div class='top'><div><h1>{esc(str(plan.get('title', 'Experiment Plan')))}</h1>"
        f"<p class='sub'>{esc(str(plan.get('project_name', '')))} &middot; 实验待办清单 (Experiment To-Do)</p></div>"
        "<button class='print-btn' onclick='window.print()'>打印 / 存为 PDF</button></div>"
        "<div class='prog-wrap'>"
        f"<div class='prog-meta'><span id='prog-txt'>已完成 {ts['done']} / {ts['total']} 项</span>"
        f"<span id='prog-pct'>{ts['percent']:.0f}%</span></div>"
        f"<div class='prog-track'><div id='prog-fill' class='prog-fill' style='width:{ts['percent']:.1f}%;'></div></div>"
        "</div>"
        + "".join(sections)
        + f"<div class='foot'><span>OpenMolLab v{esc(str(plan.get('software_version', __version__)))} &middot; 100% Offline</span>"
        f"<span>Plan ID: {esc(str(plan.get('plan_id', ''))[:12])} &middot; validation: untested</span></div>"
        "</div>"
        "<script>"
        "function syncProgress(){"
        "const boxes=[...document.querySelectorAll('.todo-row input')];"
        "let done=0;"
        "boxes.forEach(b=>{const r=b.closest('.todo-row');if(b.checked){done++;r.classList.add('done');}else{r.classList.remove('done');}});"
        "const pct=boxes.length?Math.round(done*100/boxes.length):0;"
        "document.getElementById('prog-txt').textContent='已完成 '+done+' / '+boxes.length+' 项';"
        "document.getElementById('prog-pct').textContent=pct+'%';"
        "document.getElementById('prog-fill').style.width=pct+'%';"
        "}"
        "</script></body></html>"
    )


def render_plan_distribution_zip(store: Store, project_id: str, plan: dict[str, Any]) -> bytes:
    """Build a self-contained, SHA-256-manifested distribution ZIP bundle ready to share with labmates."""
    plan = ensure_plan_todos(dict(plan))
    files: dict[str, bytes] = {}
    files["README.txt"] = (
        "OpenMolLab Experiment Protocol Distribution Pack\n"
        "================================================\n"
        f"Title:      {plan.get('title', '')}\n"
        f"Plan ID:    {plan.get('plan_id', '')}\n"
        f"Project:    {plan.get('project_name', '')} ({project_id})\n"
        f"Validation: {plan.get('validation', 'untested')} (Research Use Only)\n"
        f"SHA-256:    {plan.get('plan_sha256', '')}\n\n"
        "Contents:\n"
        "- protocol.html          Printable visual bench protocol (open in Safari/Chrome -> Print/PDF)\n"
        "- protocol.md            Markdown protocol (Notion / Obsidian / Feishu / GitHub)\n"
        "- todo-checklist.html    Minimalist interactive/printable Experiment To-Do checklist\n"
        "- todo-checklist.md      Markdown Experiment To-Do checklist (- [x] / - [ ])\n"
        "- protocol.json          Canonical machine-readable protocol JSON\n"
        "- oligos.csv             Vendor-ready oligo ordering & resuspension sheet (if present)\n"
        "- reagents.csv           Consolidated wet-lab master mixes, buffers & solutions (if present)\n"
        "- plate_*.csv / *.svg    96/384-well plate layout & Opentrons CSV worklists (if present)\n"
        "- sequences/*.fasta/.gb  Linked project sequence files (if present)\n"
        "- MANIFEST.json          Per-file SHA-256 integrity manifest\n"
    ).encode()
    files["protocol.html"] = render_plan_html(plan).encode("utf-8")
    files["protocol.md"] = render_plan_markdown(plan).encode("utf-8")
    files["todo-checklist.html"] = render_plan_todo_html(plan).encode("utf-8")
    files["todo-checklist.md"] = render_plan_todo_markdown(plan).encode("utf-8")
    files["protocol.json"] = (json.dumps(plan, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    if plan.get("oligos"):
        files["oligos.csv"] = render_plan_oligos_csv(plan).encode("utf-8")
    if plan.get("reagent_tables"):
        files["reagents.csv"] = render_plan_reagents_csv(plan).encode("utf-8")

    for idx, pl in enumerate(plan.get("plate_layouts") or [], 1):
        prefix = "plate" if idx == 1 else f"plate_{idx}"
        if pl.get("plate_csv"):
            files[f"{prefix}_layout.csv"] = str(pl["plate_csv"]).encode("utf-8")
        if pl.get("opentrons_csv"):
            files[f"{prefix}_opentrons.csv"] = str(pl["opentrons_csv"]).encode("utf-8")
        if pl.get("plate_svg"):
            files[f"{prefix}_map.svg"] = str(pl["plate_svg"]).encode("utf-8")

    # Export every linked project sequence as FASTA + GenBank
    used_seq_names: set[str] = set()
    for seq_ref in plan.get("linked_sequences") or []:
        sid = str(seq_ref.get("sequence_id") or "")
        if not sid:
            continue
        try:
            with store.tx() as db:
                record = sequences.get_revision(db, sid, seq_ref.get("revision"))
            if record.get("project_id") != project_id:
                continue
            base_slug = safe_slug(str(record.get("name") or sid), sid)
            slug = base_slug
            suffix = 2
            while slug in used_seq_names:
                slug = f"{base_slug}_{suffix}"
                suffix += 1
            used_seq_names.add(slug)
            files[f"sequences/{slug}.fasta"] = sequence_io.render_export(store, record, "fasta")[0]
            files[f"sequences/{slug}.gb"] = sequence_io.render_export(store, record, "genbank")[0]
        except ApiError:
            continue

    manifest = {
        "schema": "openmollab.experiment-plan-pack/v1",
        "plan_id": plan.get("plan_id"),
        "plan_sha256": plan.get("plan_sha256"),
        "title": plan.get("title"),
        "software_version": __version__,
        "validation": "untested",
        "files": [
            {"path": path, "bytes": len(content), "sha256": sha256(content)}
            for path, content in sorted(files.items())
        ],
    }
    files["MANIFEST.json"] = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, content in sorted(files.items()):
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, content)
    return buf.getvalue()


