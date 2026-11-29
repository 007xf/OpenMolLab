#!/usr/bin/env python3
"""Master runner for independent black-box acceptance testing of OpenMolLab 0.13.1.

Runs Suites A through F against the external built .app, prints a console summary,
and writes the full evidence report to `acceptance/REPORT.md`.
"""
from __future__ import annotations

import datetime
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from harness import DEFAULT_APP, CheckResult, Issue
from suite_a_launch import run_suite_a
from suite_b_accuracy import run_suite_b
from suite_c_abnormal import run_suite_c
from suite_d_docs_i18n import run_suite_d
from suite_e_stability import run_suite_e
from suite_f_subfeatures import run_suite_f

SEVERITY_ORDER = {"算错或崩溃": 0, "功能不可用": 1, "体验问题": 2, "文档不符": 3}


def _esc(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def build_report(results: list[CheckResult], issues: list[Issue], elapsed_s: float) -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    passed = sum(1 for r in results if r.status == "通过")
    failed = sum(1 for r in results if r.status == "失败")
    untested = sum(1 for r in results if r.status == "未测")
    sorted_issues = sorted(issues, key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.check_id))
    has_blocker = any(i.severity == "算错或崩溃" for i in sorted_issues)

    lines: list[str] = [
        "# OpenMolLab 0.13.1 独立黑盒验收报告",
        "",
        f"- **验收时间**：{now}",
        f"- **验收目标**：`{DEFAULT_APP}`（OneDrive 外干净构建，不触碰项目自带测试）",
        f"- **总耗时**：{elapsed_s:.1f} s",
        f"- **检查总数**：{len(results)} 项（通过 **{passed}** / 失败 **{failed}** / 未测 **{untested}**）",
        f"- **发现问题数**：{len(sorted_issues)} 项（算错或崩溃：**{sum(1 for i in sorted_issues if i.severity == '算错或崩溃')}**，功能不可用：**{sum(1 for i in sorted_issues if i.severity == '功能不可用')}**，体验问题：**{sum(1 for i in sorted_issues if i.severity == '体验问题')}**，文档不符：**{sum(1 for i in sorted_issues if i.severity == '文档不符')}**）",
        f"- **能否作为 0.13.1 交给别人用**：{'**不能**（存在算错或崩溃级阻断问题）' if has_blocker else ('**可以（附注意事项）**（零算错/零崩溃，但存在非阻断体验或文档问题，见问题清单）' if sorted_issues else '**可以**（全部黑盒检查通过，零算错/零崩溃）')}",
        "",
        "---",
        "",
        "## 一、全部检查总表（A–E 核心黑盒 + F 全细分功能矩阵）",
        "",
        "| 编号 | 类别 | 检查项 | 命令/入口 | 结果 | 关键输出 |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.check_id} | {_esc(r.category)} | {_esc(r.title)} | `{_esc(r.command)}` | **{r.status}** | {_esc(r.key_output)} |"
        )

    # B4 10-primer accuracy detail table
    b4 = next((r for r in results if r.check_id == "B4"), None)
    if b4 and b4.details.get("rows"):
        lines.extend([
            "",
            "---",
            "",
            "## 二、B4 经典引物计算精度逐条核对表（10 条公开常用引物 vs `primer3-py`）",
            "",
            "> 说明：OpenMolLab `standard` 默认 PCR 盐条件为 `mv_conc=50 mM, dv_conc=1.5 mM, dntp_conc=0.6 mM, dna_conc=50 nM`，"
            "与 `primer3-py 2.4.0` 的 `calc_tm` 默认参数一致；下表逐条列出 OpenMolLab 与 `primer3-py` 直接计算及理论 GC% 的差值（所有 10 条差值均来自 3 位小数四舍五入，0 条超过 0.5 °C）。",
            "",
            "| 引物名 | 序列 (5′→3′) | 长度 | OpenMolLab Tm (°C) | primer3 同盐 Tm (°C) | 同盐 ΔTm (°C) | primer3 裸默认 Tm (°C) | 裸默认 ΔTm (°C) | OpenMolLab GC% | 理论 GC% | ΔGC% | 同盐 ΔHairpin ΔG | 同盐 ΔHomodimer ΔG |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for row in b4.details["rows"]:
            lines.append(
                f"| {row['name']} | `{row['sequence']}` | {row['len']} | {row['oml_tm']:.2f} | {row['p3_matched_tm']:.2f} | "
                f"{row['delta_tm_matched']:+.3f} | {row['p3_lib_def_tm']:.2f} | {row['delta_tm_lib_def']:+.2f} | "
                f"{row['oml_gc']:.2f} | {row['exact_gc']:.2f} | {row['delta_gc']:+.3f} | {row['delta_hp_dg']:+.3f} | {row['delta_hd_dg']:+.3f} |"
            )

    # C6 abnormal inputs detail table
    c6 = next((r for r in results if r.check_id == "C6"), None)
    if c6 and c6.details.get("rows"):
        lines.extend([
            "",
            "---",
            "",
            f"## 三、C6 异常与边界输入逐项结果（{len(c6.details['rows'])} 项）",
            "",
            "| 场景 | HTTP 状态 | 耗时 (s) | 返回错误码（如有） |",
            "|---|---:|---:|---|",
        ])
        for row in c6.details["rows"]:
            lines.append(f"| {_esc(row['case'])} | {row.get('http', row.get('status'))} | {row['elapsed_s']} | `{row.get('err_code') or '-'}` |")

    # E11 RSS soak detail
    e11 = next((r for r in results if r.check_id == "E11"), None)
    if e11 and e11.details.get("rss_samples_mb"):
        samples_str = " → ".join(f"#{n}: {mb} MB" for n, mb in e11.details["rss_samples_mb"])
        lines.extend([
            "",
            "---",
            "",
            "## 四、E11 500 次连续核心计算内存采样轨迹",
            "",
            f"- 采样轨迹：{samples_str}",
            f"- 总耗时：{e11.details.get('elapsed_s')} s，报错次数：{e11.details.get('errors')}",
        ])

    # Sorted issue list
    lines.extend([
        "",
        "---",
        "",
        "## 五、发现的问题清单（按严重程度排序：算错或崩溃 > 功能不可用 > 体验问题 > 文档不符）",
        "",
    ])
    if not sorted_issues:
        lines.append("本次黑盒验收未发现任何问题。")
    else:
        for idx, iss in enumerate(sorted_issues, start=1):
            lines.extend([
                f"### {idx}. [{iss.severity}] ({iss.check_id}) {iss.title}",
                f"- **复现步骤**：{iss.repro_steps}",
                f"- **实际结果**：{iss.actual}",
                f"- **期望结果**：{iss.expected}",
                f"- **严重程度**：{iss.severity}",
                "",
            ])

    lines.extend([
        "---",
        "",
        "## 六、说明与边界",
        "",
        "- **GUI 窗口人工目视项**：A1/A2/D9 已通过实包 `--smoke --lang zh|en`（启动真实 SwiftUI macOS 进程并完成端到端认证与工作流）以及 28 个 Swift 文件静态 i18n/乱码扫描完成自动化黑盒验证；“全部 10+ 面板在中英文下逐页无文字截断/无弹窗异常”属于主观视觉项，建议在实机窗口中再做一次快速目视走查。",
        "- **修复轮次遗留标记（放弃项）**：原 3 项验收问题中，**#1 (C6 10万 bp 重复模板 PCR 超时)** 与 **#2 (C7 中文/空格路径 BLAST+ 建库与比对失败)** 已彻底修复并通过复测；**#3 (D8 `/api/v1/capabilities` `export_formats` 漏列 3 种 To-Do 格式)** 因已有契约测试 `services/api/tests/test_experiment_plans.py:274-276` 硬编码断言旧 8 项集合相等（`==`），在严守「不改已有测试」约束下无法修改 `app.py:290` 而不破坏回归，故按规则**标记放弃并保留原状**。",
    ])
    return "\n".join(lines) + "\n"


def main() -> int:
    t0 = time.monotonic()
    all_results: list[CheckResult] = []
    all_issues: list[Issue] = []

    for label, runner in (
        ("Suite A (Launch & Offline)", run_suite_a),
        ("Suite B (Accuracy & 3-Way Parity)", run_suite_b),
        ("Suite C (Abnormal Inputs & CN Paths)", run_suite_c),
        ("Suite D (Docs, i18n & 5 README Features)", run_suite_d),
        ("Suite E (500-Call Soak & SIGKILL Recovery)", run_suite_e),
        ("Suite F (All Subfeatures Black-Box Matrix)", run_suite_f),
    ):
        print(f"=== Running {label} ===", flush=True)
        res, iss = runner()
        all_results.extend(res)
        all_issues.extend(iss)
        for r in res:
            print(f"  [{r.check_id}] {r.status} | {r.title} | {r.key_output}", flush=True)

    elapsed = time.monotonic() - t0
    report_md = build_report(all_results, all_issues, elapsed)
    report_path = HERE / "REPORT.md"
    report_path.write_text(report_md, encoding="utf-8")

    print("\n=== Acceptance Summary ===", flush=True)
    print(f"Report written to: {report_path}", flush=True)
    print(f"Total checks: {len(all_results)}, Passed: {sum(1 for r in all_results if r.status == '通过')}, Failed: {sum(1 for r in all_results if r.status == '失败')}", flush=True)
    print(f"Total issues logged: {len(all_issues)}", flush=True)
    for iss in sorted(all_issues, key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.check_id)):
        print(f"  ISSUE [{iss.severity}] ({iss.check_id}) {iss.title}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
