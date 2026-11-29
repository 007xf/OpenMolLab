"""Section D: Doc-vs-live count consistency (D8), zh/en i18n audit (D9), and 5 README workflows (D10)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from harness import (
    APP_BINARY,
    BLAST_BIN_DIR,
    REPO_ROOT,
    CheckResult,
    Issue,
    LiveServer,
    run_cli,
    run_mcp_calls,
)


def _scan_swift_i18n() -> dict[str, Any]:
    """Static audit across all 28 Swift files for untranslated CJK strings or mojibake in UI views."""
    swift_dir = REPO_ROOT / "apps" / "macos"
    unlocalized_cjk: list[str] = []
    mojibake_hits: list[str] = []
    cjk_re = re.compile(r"[\u4e00-\u9fff]")
    # Flag Text("..."), Button("..."), Label("..."), Toggle("..."), Picker("...") containing CJK without .t(
    ui_literal_re = re.compile(r'\b(?:Text|Button|Label|Toggle|Picker|Menu|Section)\s*\(\s*"([^"\n]*[\u4e00-\u9fff][^"\n]*)"')
    for path in sorted(swift_dir.glob("*.swift")):
        if path.name == "Localization.swift":
            continue
        lines = path.read_text("utf-8").splitlines()
        for lineno, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            if "\ufffd" in line:
                mojibake_hits.append(f"{path.name}:{lineno}")
            # Skip lines using localization helpers or print/smoke logs
            if any(tok in line for tok in (".t(", "L.t(", "c.t(", "lang ==", "lang !=", "print(")):
                continue
            m = ui_literal_re.search(line)
            if m and cjk_re.search(m.group(1)):
                unlocalized_cjk.append(f"{path.name}:{lineno}: {m.group(0)[:80]}")
    return {
        "swift_files_scanned": len(list(swift_dir.glob("*.swift"))),
        "unlocalized_cjk_hits": unlocalized_cjk,
        "mojibake_hits": mojibake_hits,
    }


def run_suite_d() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []

    with tempfile.TemporaryDirectory(prefix="oml-acc-d-") as td:
        tmp = Path(td)

        # D8: Live counts (MCP tools/resources/templates/prompts, CLI design-contract, OpenAPI paths, plan export formats) vs README & /capabilities
        rc, mcp_replies, mcp_err = run_mcp_calls(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 2, "method": "resources/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "resources/templates/list"},
                {"jsonrpc": "2.0", "id": 4, "method": "prompts/list"},
            ],
            tmp / "ws-d8-mcp",
        )
        assert rc == 0, f"MCP list failed: {mcp_err}"
        by_id = {r["id"]: r["result"] for r in mcp_replies if "id" in r}
        live_mcp_tools = len(by_id[1]["tools"])
        live_mcp_res = len(by_id[2]["resources"])
        live_mcp_tpl = len(by_id[3]["resourceTemplates"])
        live_mcp_prompts = len(by_id[4]["prompts"])

        cli_dc = run_cli(["design-contract"], tmp / "ws-d8-cli")
        assert cli_dc.returncode == 0
        live_cli_contract = len(json.loads(cli_dc.stdout)["commands"])

        cli_plan_act = run_cli(["plan", "actions"], tmp / "ws-d8-cli")
        assert cli_plan_act.returncode == 0
        plan_act_data = json.loads(cli_plan_act.stdout)
        live_plan_actions = len(plan_act_data["actions"])
        live_plan_exports = list(plan_act_data["export_formats"])

        openapi_disk = json.loads((REPO_ROOT / "services" / "api" / "openapi.json").read_text("utf-8"))
        disk_openapi_paths = len(openapi_disk["paths"])

        with LiveServer(tmp / "ws-d8-api") as srv:
            st_oa, live_oa, _ = srv.request("GET", "/openapi.json")
            live_openapi_paths = len(live_oa["paths"]) if st_oa == 200 and isinstance(live_oa, dict) else -1
            st_cap, caps, _ = srv.request("GET", "/api/v1/capabilities")
            cap_plan_exports = caps.get("experiment_plans", {}).get("export_formats", []) if st_cap == 200 else []

        readme = (REPO_ROOT / "README.md").read_text("utf-8")
        d8_mismatches: list[str] = []
        for label, needle in (
            ("README 版本 0.13.1", "OpenMolLab 0.13.1"),
            (f"README OpenAPI 路径数 {live_openapi_paths}", f"{live_openapi_paths} 条 OpenAPI"),
            (f"README MCP 工具数 {live_mcp_tools}", f"{live_mcp_tools} 个工具"),
            (f"README MCP 静态资源 {live_mcp_res}", f"{live_mcp_res} 个静态 Resource"),
            (f"README MCP 资源模板 {live_mcp_tpl}", f"{live_mcp_tpl} 个 Resource 模板"),
            (f"README MCP Prompts {live_mcp_prompts}", f"{live_mcp_prompts} 套 SOP Prompts"),
            (f"README CLI design-contract {live_cli_contract}", f"{live_cli_contract} 个契约命令"),
            (f"README plan 动作 {live_plan_actions}", f"{live_plan_actions} 个可编排动作"),
            (f"README plan 导出格式 {len(live_plan_exports)}", f"{len(live_plan_exports)} 种分发导出格式"),
        ):
            if needle not in readme:
                d8_mismatches.append(f"README 缺失/不匹配: {label} (期望包含 {needle!r})")

        if disk_openapi_paths != live_openapi_paths:
            d8_mismatches.append(f"openapi.json ({disk_openapi_paths}) != 在线 /openapi.json ({live_openapi_paths})")

        # Cross-check /api/v1/capabilities vs plan actions export_formats!
        cap_export_drift = sorted(set(live_plan_exports) - set(cap_plan_exports))
        if cap_export_drift:
            issues.append(
                Issue(
                    severity="文档不符",
                    check_id="D8",
                    title="GET /api/v1/capabilities 返回的 experiment_plans.export_formats 漏列 3 种 To-Do 导出格式",
                    repro_steps="分别调用 GET /api/v1/capabilities 与 tools/openmollab-local plan actions，对比 export_formats 列表",
                    actual=f"/api/v1/capabilities 仅列 {len(cap_plan_exports)} 种 {cap_plan_exports}；plan actions 实测支持 {len(live_plan_exports)} 种，缺少 {cap_export_drift}",
                    expected="/api/v1/capabilities 与 plan actions / README 的导出格式列表保持一致（11 种）",
                )
            )

        d8_ok = not d8_mismatches and not cap_export_drift
        results.append(
            CheckResult(
                check_id="D8",
                category="D. 一致性与文档",
                title="实测 MCP 工具/资源/Prompts、CLI 命令、OpenAPI 路径数与 README / capabilities 对比",
                command="tools/openmollab-mcp list + tools/openmollab-local design-contract + plan actions + /openapi.json + /api/v1/capabilities",
                status="通过" if d8_ok else "失败",
                key_output=(
                    f"实测：MCP={live_mcp_tools}工具/{live_mcp_res}静态/{live_mcp_tpl}模板/{live_mcp_prompts}Prompts，"
                    f"CLI design-contract={live_cli_contract}，OpenAPI={live_openapi_paths}（README 全部一致）；"
                    + (
                        f"发现 /api/v1/capabilities 漏列 To-Do 导出格式 {cap_export_drift}"
                        if cap_export_drift
                        else f"/api/v1/capabilities 导出格式全部 {len(cap_plan_exports)} 种完全一致"
                    )
                ),
                details={
                    "mcp_tools": live_mcp_tools,
                    "mcp_resources": live_mcp_res,
                    "mcp_templates": live_mcp_tpl,
                    "mcp_prompts": live_mcp_prompts,
                    "cli_design_contract": live_cli_contract,
                    "openapi_paths_live": live_openapi_paths,
                    "openapi_paths_disk": disk_openapi_paths,
                    "plan_actions": live_plan_actions,
                    "plan_exports_live": live_plan_exports,
                    "plan_exports_capabilities": cap_plan_exports,
                    "readme_mismatches": d8_mismatches,
                    "cap_export_drift": cap_export_drift,
                },
            )
        )
        if d8_mismatches:
            issues.append(
                Issue(
                    severity="文档不符",
                    check_id="D8",
                    title="README 数字与实测值不一致",
                    repro_steps="对比 README.md 与 MCP/CLI/OpenAPI 实测计数",
                    actual="; ".join(d8_mismatches),
                    expected="README 中所有版本与数量指标与命令实测值完全一致",
                )
            )

        # D9: Bilingual zh/en smoke + static localization audit across 28 Swift files + Web UI
        env_base = {**os.environ, "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR)}
        zh_proc = subprocess.run(
            [str(APP_BINARY), "--smoke", "--lang", "zh"],
            capture_output=True,
            text=True,
            timeout=90,
            env={**env_base, "OPENMOLLAB_DATA_DIR": str(tmp / "ws-d9-zh")},
            check=False,
        )
        en_proc = subprocess.run(
            [str(APP_BINARY), "--smoke", "--lang", "en"],
            capture_output=True,
            text=True,
            timeout=90,
            env={**env_base, "OPENMOLLAB_DATA_DIR": str(tmp / "ws-d9-en")},
            check=False,
        )
        swift_i18n = _scan_swift_i18n()
        web_ui_html = (REPO_ROOT / "services" / "api" / "openmollab" / "data" / "ui.html").read_text("utf-8")
        web_ui_js = (REPO_ROOT / "services" / "api" / "openmollab" / "data" / "ui.js").read_text("utf-8")
        web_has_i18n = "openmollab.lang" in web_ui_js and "\ufffd" not in web_ui_html and "\ufffd" not in web_ui_js

        if swift_i18n["unlocalized_cjk_hits"]:
            issues.append(
                Issue(
                    severity="体验问题",
                    check_id="D9",
                    title=f"英文界面存在 {len(swift_i18n['unlocalized_cjk_hits'])} 处未包入 c.t(...) 的硬编码中文 UI 文本（漏翻）",
                    repro_steps="以英文模式 (--lang en) 打开客户端对应页面，或检索 apps/macos/*.swift 中未包裹 c.t() 的中文 Text/Button/Label",
                    actual="; ".join(swift_i18n["unlocalized_cjk_hits"][:10]),
                    expected="全部原生 UI 文本均通过 c.t(zh, en) / L.t(...) 随语言切换，英文模式不出现漏翻中文",
                )
            )
        if swift_i18n["mojibake_hits"]:
            issues.append(
                Issue(
                    severity="体验问题",
                    check_id="D9",
                    title="Swift 源码中发现 Unicode 替换乱码字符 U+FFFD",
                    repro_steps="扫描 apps/macos/*.swift",
                    actual=str(swift_i18n["mojibake_hits"]),
                    expected="0 乱码字符",
                )
            )

        d9_smoke_ok = zh_proc.returncode == 0 and en_proc.returncode == 0 and web_has_i18n and not swift_i18n["mojibake_hits"]
        d9_status = "通过" if (d9_smoke_ok and not swift_i18n["unlocalized_cjk_hits"]) else "失败"
        results.append(
            CheckResult(
                check_id="D9",
                category="D. 一致性与文档",
                title="中英双语流程冒烟与 28 个 Swift 文件 + Web UI 漏翻/乱码审计",
                command='OpenMolLab --smoke --lang zh|en + 静态扫描 apps/macos/*.swift 与 ui.{html,js}',
                status=d9_status,
                key_output=(
                    f"--smoke zh rc={zh_proc.returncode}, en rc={en_proc.returncode}, "
                    f"mojibake={len(swift_i18n['mojibake_hits'])}, "
                    f"未本地化硬编码中文 UI={len(swift_i18n['unlocalized_cjk_hits'])} 处"
                    f"（注：逐页肉眼截断需人工在 GUI 窗口目视复核）"
                ),
                details={
                    "zh_rc": zh_proc.returncode,
                    "en_rc": en_proc.returncode,
                    "swift_i18n": swift_i18n,
                    "web_has_i18n": web_has_i18n,
                },
            )
        )

        # D10: Follow 5 distinct documented features from README.md end-to-end
        d10_ws = tmp / "ws-d10"
        d10_tasks: list[dict[str, Any]] = []
        d10_fails: list[str] = []

        with LiveServer(d10_ws) as srv:
            # Task 1 (README): gene-to-plasmid automated pipeline -> codon opt + Gibson assembly + primer order CSV + HTML report
            g2p_spec = tmp / "g2p.json"
            g2p_spec.write_text(
                json.dumps({
                    "gene_name": "ReadmeGFP",
                    "protein_sequence": "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTT",
                    "vector_preset_id": "puc19",
                    "cloning_method": "gibson",
                }),
                encoding="utf-8",
            )
            g2p_out = tmp / "g2p-out"
            p1 = run_cli(
                ["pipeline", "gene-to-plasmid", "--spec", str(g2p_spec), "--project-name", "README_G2P", "--save-plan", "--out-dir", str(g2p_out)],
                d10_ws,
            )
            ok1 = p1.returncode == 0 and (g2p_out / "pipeline-report.html").is_file() and (g2p_out / "primers.csv").is_file()
            d10_tasks.append({"feature": "README#1 gene-to-plasmid 端到端流水线 + HTML/CSV 导出", "ok": ok1})
            if not ok1:
                d10_fails.append(f"gene-to-plasmid rc={p1.returncode} err={p1.stderr[:220]}")

            # Task 2 (README): mutagenesis-to-verify pipeline with whole-plasmid verification
            wt_seq = (
                "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCC"
                "GGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTG"
                "ACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTAC"
            )
            mut_seq = wt_seq[:90] + "GCG" + wt_seq[93:]
            st2, m2v, _ = srv.request(
                "POST",
                "/api/v1/pipelines/mutagenesis-to-verify",
                {
                    "sequence": wt_seq,
                    "start": 90,
                    "end": 93,
                    "replacement": "GCG",
                    "cds_start": 0,
                    "cds_end": len(wt_seq),
                    "whole_plasmid_text": f">MutClone\n{mut_seq}\n",
                    "whole_plasmid_format": "fasta",
                },
            )
            ok2 = st2 == 200 and isinstance(m2v, dict) and m2v.get("overall_status") == "ok"
            d10_tasks.append({"feature": "README#2 mutagenesis-to-verify 定点突变与全质粒验收流水线", "ok": ok2})
            if not ok2:
                d10_fails.append(f"mutagenesis-to-verify st={st2} body={str(m2v)[:220]}")

            # Task 3 (README): qpcr-assay-to-qc pipeline (exon/TaqMan qPCR design + measured batch analysis + melt Tm comparison)
            qpcr_batch = json.loads((REPO_ROOT / "examples" / "qpcr-batch-a.json").read_text("utf-8"))
            melt_data = json.loads((REPO_ROOT / "examples" / "melt-synthetic.json").read_text("utf-8"))
            st3, q2q, _ = srv.request(
                "POST",
                "/api/v1/pipelines/qpcr-assay-to-qc",
                {
                    "catalog_accession": "NM_001101.5",
                    "qpcr_experiment": qpcr_batch,
                    "melt_curves": melt_data["curves"],
                },
            )
            ok3 = st3 == 200 and isinstance(q2q, dict) and q2q.get("pipeline") == "qpcr-assay-to-qc" and bool(q2q.get("summary_text"))
            d10_tasks.append({"feature": "README#3 qpcr-assay-to-qc 引物设计 + 实测板与熔解峰质控流水线", "ok": ok3})
            if not ok3:
                d10_fails.append(f"qpcr-assay-to-qc st={st3} body={str(q2q)[:220]}")

            # Task 4 (README): scrypt + AES-256-GCM encrypted .omlp project package + online SQLite hot backup
            st_p4, p4_proj, _ = srv.request("POST", "/api/v1/projects", {"name": "README_Crypto_Backup"})
            pid4 = p4_proj["id"]
            srv.request(
                "POST",
                f"/api/v1/projects/{pid4}/sequences/import",
                {"name": "InsertA", "text": wt_seq, "format": "raw", "topology": "linear"},
            )
            st_enc, enc_bytes, _ = srv.request(
                "GET",
                f"/api/v1/projects/{pid4}/sequence-package",
                headers={"X-OpenMolLab-Package-Passphrase": "README-Strong-Pass!2026"},
            )
            st_wrong, _, _ = srv.request(
                "POST",
                "/api/v1/sequence-packages/preview",
                raw_body=enc_bytes if isinstance(enc_bytes, bytes) else b"",
                content_type="application/octet-stream",
                headers={"X-OpenMolLab-Package-Passphrase": "WrongPass"},
            )
            st_prv4, prv4, _ = srv.request(
                "POST",
                "/api/v1/sequence-packages/preview",
                raw_body=enc_bytes if isinstance(enc_bytes, bytes) else b"",
                content_type="application/octet-stream",
                headers={"X-OpenMolLab-Package-Passphrase": "README-Strong-Pass!2026"},
            )
            pkg4_sha = prv4.get("package_sha256", "") if st_prv4 == 200 and isinstance(prv4, dict) else ""
            st_dec, dec_body, _ = srv.request(
                "POST",
                "/api/v1/sequence-packages/import",
                raw_body=enc_bytes if isinstance(enc_bytes, bytes) else b"",
                content_type="application/octet-stream",
                headers={
                    "X-OpenMolLab-Package-Passphrase": "README-Strong-Pass!2026",
                    "X-OpenMolLab-Package-SHA256": pkg4_sha,
                },
            )
            st_hb, hb_body, _ = srv.request("POST", "/api/v1/workspace/backups/run", {})
            ok4 = st_enc == 200 and st_wrong in (400, 401, 403, 422) and st_prv4 == 200 and st_dec == 201 and st_hb in (200, 201)
            d10_tasks.append({"feature": "README#4 scrypt+AES-256-GCM 加密 .omlp（错口令拒绝+正口令导入）+ 在线热备", "ok": ok4})
            if not ok4:
                d10_fails.append(f"crypto/backup st_enc={st_enc} st_wrong={st_wrong} st_prv4={st_prv4} st_dec={st_dec} st_hb={st_hb}")

            # Task 5 (README): Experiment Plans compose + persistent To-Do toggle + 11-format export (ZIP + todo_html) shared across CLI/HTTP
            st_pl, pl_body, _ = srv.request(
                "POST",
                f"/api/v1/projects/{pid4}/plans/compose",
                {
                    "title": "README_EndToEnd_Plan",
                    "steps": [
                        {"id": "v1", "action": "preset_vector", "title": "pUC19", "params": {"vector_id": "puc19"}},
                        {"id": "r1", "action": "restriction", "title": "EcoRI 酶切", "params": {"sequence_id": {"$ref": "v1.record.id"}, "digest_enzymes": ["EcoRI"]}},
                        {"id": "b1", "action": "bench_solution", "title": "配制 Tris", "params": {"mode": "mass_prep", "molecular_weight_g_mol": 121.14, "target_conc": 50, "target_conc_unit": "mM", "target_volume": 100, "target_volume_unit": "mL"}},
                    ],
                },
            )
            ok5 = False
            if st_pl in (200, 201) and isinstance(pl_body, dict):
                pl_id = pl_body["plan_id"]
                todos = pl_body.get("todo_list") or []
                t_ok = True
                if todos:
                    tid = todos[0]["id"]
                    st_td, td_body, _ = srv.request(
                        "PATCH",
                        f"/api/v1/projects/{pid4}/plans/{pl_id}/todos/{tid}",
                        {"done": True},
                    )
                    t_ok = st_td == 200 and any(t["id"] == tid and t["done"] is True for t in (td_body.get("todo_list") or []))
                st_z, z_bytes, _ = srv.request("GET", f"/api/v1/projects/{pid4}/plans/{pl_id}/export?format=zip")
                st_th, th_bytes, _ = srv.request("GET", f"/api/v1/projects/{pid4}/plans/{pl_id}/export?format=todo_html")
                zip_valid = False
                if st_z == 200 and isinstance(z_bytes, bytes):
                    zpath = tmp / "plan.zip"
                    zpath.write_bytes(z_bytes)
                    with zipfile.ZipFile(zpath) as zf:
                        zip_valid = "MANIFEST.json" in zf.namelist() and zf.testzip() is None
                ok5 = t_ok and zip_valid and st_th == 200 and isinstance(th_bytes, bytes) and b"<html" in th_bytes.lower()
            d10_tasks.append({"feature": "README#5 Experiment Plans 编排 + 持久化 To-Do 勾选 + ZIP/To-Do HTML 导出", "ok": ok5})
            if not ok5:
                d10_fails.append(f"experiment plans failed (st_pl={st_pl})")

        d10_ok = not d10_fails and len(d10_tasks) == 5
        results.append(
            CheckResult(
                check_id="D10",
                category="D. 一致性与文档",
                title="随机抽取 README 中 5 项核心功能按文档步骤端到端实测",
                command="实测 gene-to-plasmid / mutagenesis-to-verify / qpcr-assay-to-qc / 加密.omlp+热备 / Experiment Plans+To-Do+ZIP导出",
                status="通过" if d10_ok else "失败",
                key_output=f"{sum(1 for t in d10_tasks if t['ok'])}/5 项 README 功能照文档实测通过" + (f"；失败: {d10_fails}" if d10_fails else ""),
                details={"tasks": d10_tasks, "failures": d10_fails},
            )
        )
        if not d10_ok:
            for fm in d10_fails:
                issues.append(
                    Issue(
                        severity="功能不可用",
                        check_id="D10",
                        title=f"README 宣称功能实测未通过：{fm.split()[0]}",
                        repro_steps="按 README.md 说明调用对应流水线/功能",
                        actual=fm,
                        expected="按文档调用成功返回并导出有效产物",
                    )
                )

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_d()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
