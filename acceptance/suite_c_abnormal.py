"""Section C: Adversarial / abnormal inputs (C6) and Chinese + space filesystem paths (C7)."""
from __future__ import annotations

import json
import random
import tempfile
import time
from pathlib import Path
from typing import Any

from harness import (
    REPO_ROOT,
    CheckResult,
    Issue,
    LiveServer,
    run_cli,
)


def _is_clean_error(status: int, body: Any) -> bool:
    """Any 4xx JSON error with a clear code/message is acceptable rejection; 500 is a crash."""
    if 400 <= status < 500 and isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("code") and err.get("message"):
            return True
    return False


def run_suite_c() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []

    with tempfile.TemporaryDirectory(prefix="oml-acc-c-") as td:
        tmp = Path(td)
        with LiveServer(tmp / "ws-c") as srv:
            st_p, proj, _ = srv.request("POST", "/api/v1/projects", {"name": "Abnormal Input Audit"})
            assert st_p == 201
            pid = proj["id"]

            # C6: Abnormal inputs matrix
            base_block = "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCCGGCGAGG"  # 100 bp
            seq_100k_repeat = base_block * 1000  # 100,000 bp tandem repeat
            rng = random.Random(2026)
            seq_100k_rand = "".join(rng.choice("ACGT") for _ in range(100_000))  # 100,000 bp non-repetitive DNA
            multi_fasta = (
                ">SeqOne first record\n"
                + base_block * 2
                + "\n>SeqTwo second record\n"
                + "GCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTAGCTA" * 2
                + "\n"
            )
            crlf_fasta = ">WinCRLF\r\n" + base_block + "\r\n" + base_block + "\r\n"
            iupac_seq = "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGNRYWSKMBDHVNGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCCGGCGAGG"
            lowercase_seq = (base_block * 2).lower()
            illegal_seq = "12345ATG!@#$%<script>alert(1)</script>GCTAGC"

            cases: list[tuple[str, str, dict[str, Any], str]] = [
                # (case_label, endpoint, payload, expectation: "reject_4xx" | "accept_2xx" | "accept_or_4xx")
                ("空输入 -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "empty", "text": "", "format": "raw"}, "reject_4xx"),
                ("空输入 -> 热力学", "/api/v1/tools/thermo", {"forward": ""}, "reject_4xx"),
                ("空输入 -> ORF", "/api/v1/tools/orfs", {"sequence": ""}, "reject_4xx"),
                ("仅空格 -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "spaces", "text": "   \n\t  ", "format": "raw"}, "reject_4xx"),
                ("仅空格 -> 热力学", "/api/v1/tools/thermo", {"forward": "   \t\n  "}, "reject_4xx"),
                ("仅空格 -> 酶切", "/api/v1/tools/restriction", {"sequence": "   \r\n "}, "reject_4xx"),
                ("小写序列 -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "lower", "text": lowercase_seq, "format": "raw"}, "accept_2xx"),
                ("小写序列 -> 热力学", "/api/v1/tools/thermo", {"forward": "atggtgagcaagggcgagga"}, "accept_2xx"),
                ("小写序列 -> ORF", "/api/v1/tools/orfs", {"sequence": lowercase_seq, "min_aa": 20}, "accept_2xx"),
                ("含N与IUPAC简并碱基 -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "iupac", "text": iupac_seq, "format": "raw"}, "accept_or_4xx"),
                ("含N与IUPAC简并碱基 -> 热力学", "/api/v1/tools/thermo", {"forward": "ATGGTGAGCAANRYSWKMBD"}, "reject_4xx"),
                ("含N与IUPAC简并碱基 -> 简并引物工作流", "/api/v1/tools/primers/degenerate", {"iupac_sequence": iupac_seq}, "accept_or_4xx"),
                ("含数字与非法字符 -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "illegal", "text": illegal_seq, "format": "raw"}, "reject_4xx"),
                ("含数字与非法字符 -> 热力学", "/api/v1/tools/thermo", {"forward": illegal_seq}, "reject_4xx"),
                ("含数字与非法字符 -> 酶切", "/api/v1/tools/restriction", {"sequence": illegal_seq}, "reject_4xx"),
                ("多条记录 FASTA -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "multi", "text": multi_fasta, "format": "fasta"}, "accept_or_4xx"),
                ("多条记录 FASTA -> ORF", "/api/v1/tools/orfs", {"sequence": multi_fasta, "format": "fasta"}, "accept_or_4xx"),
                ("Windows CRLF 换行 -> FASTA导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "crlf", "text": crlf_fasta, "format": "fasta"}, "accept_2xx"),
                ("Windows CRLF 换行 -> ORF", "/api/v1/tools/orfs", {"sequence": crlf_fasta, "format": "fasta", "min_aa": 20}, "accept_2xx"),
                ("10万 bp 超长序列（非重复） -> 序列导入", f"/api/v1/projects/{pid}/sequences/import", {"name": "seq_100k_rand", "text": seq_100k_rand, "format": "raw"}, "accept_2xx"),
                ("10万 bp 超长序列（非重复） -> ORF扫描", "/api/v1/tools/orfs", {"sequence": seq_100k_rand, "min_aa": 100}, "accept_or_4xx"),
                ("10万 bp 超长序列（非重复） -> 酶切扫描", "/api/v1/tools/restriction", {"sequence": seq_100k_rand}, "accept_or_4xx"),
                ("10万 bp 超长序列（非重复） -> 合成复杂度自检", "/api/v1/tools/synthesis-check", {"sequence": seq_100k_rand}, "accept_or_4xx"),
                ("10万 bp 超长序列（非重复） -> 引物设计", "/api/v1/tools/design", {"sequence": seq_100k_rand, "parameters": {"profile": "standard-pcr-v1"}}, "accept_or_4xx"),
                ("10万 bp 超长序列（非重复） -> 模拟PCR", "/api/v1/tools/pcr", {"sequence": seq_100k_rand, "forward": seq_100k_rand[1000:1020], "reverse": "CCTCGCCGGACACGCTGAAC"}, "accept_or_4xx"),
                ("10万 bp 超长串联重复序列 -> 模拟PCR", "/api/v1/tools/pcr", {"sequence": seq_100k_repeat, "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CCTCGCCGGACACGCTGAAC"}, "accept_or_4xx"),
            ]

            c6_rows: list[dict[str, Any]] = []
            c6_failures: list[str] = []
            c6_500s = 0
            c6_hangs = 0
            for label, ep, payload, exp in cases:
                t0 = time.monotonic()
                try:
                    st, body, _ = srv.request("POST", ep, payload, timeout=45.0)
                    dt = round(time.monotonic() - t0, 3)
                except Exception as exc:
                    dt = round(time.monotonic() - t0, 3)
                    c6_hangs += 1
                    c6_failures.append(f"{label}: exception/timeout ({dt}s): {exc}")
                    c6_rows.append({"case": label, "status": "EXCEPTION", "elapsed_s": dt, "note": str(exc)})
                    issues.append(
                        Issue(
                            severity="算错或崩溃",
                            check_id="C6",
                            title=f"异常输入导致超时或未捕获异常：{label}",
                            repro_steps=f"POST {ep} ({label})",
                            actual=f"异常/超时 ({dt}s): {exc}",
                            expected="正常处理或返回清晰 4xx 错误，绝不崩溃卡死",
                        )
                    )
                    continue

                if st >= 500:
                    c6_500s += 1
                    c6_failures.append(f"{label}: HTTP {st} ({dt}s)")
                    issues.append(
                        Issue(
                            severity="算错或崩溃",
                            check_id="C6",
                            title=f"异常输入触发 HTTP {st} 崩溃：{label}",
                            repro_steps=f"POST {ep} ({label})",
                            actual=f"HTTP {st}: {str(body)[:300]}",
                            expected="返回 2xx 或清晰 4xx 校验错误，绝不返回 5xx",
                        )
                    )
                elif exp == "reject_4xx" and not _is_clean_error(st, body):
                    c6_failures.append(f"{label}: expected 4xx, got HTTP {st}")
                    issues.append(
                        Issue(
                            severity="功能不可用" if st < 400 else "体验问题",
                            check_id="C6",
                            title=f"非法/空输入未被清晰拦截：{label}",
                            repro_steps=f"POST {ep} ({label})",
                            actual=f"HTTP {st}: {str(body)[:240]}",
                            expected="返回含清晰错误码与说明的 4xx JSON 错误",
                        )
                    )
                elif exp == "accept_2xx" and not (200 <= st < 300):
                    c6_failures.append(f"{label}: expected 2xx, got HTTP {st}")
                    issues.append(
                        Issue(
                            severity="功能不可用",
                            check_id="C6",
                            title=f"合法边缘输入（小写/CRLF/10万bp）被拒：{label}",
                            repro_steps=f"POST {ep} ({label})",
                            actual=f"HTTP {st}: {str(body)[:240]}",
                            expected="正常兼容处理并返回 2xx",
                        )
                    )
                elif exp == "accept_or_4xx" and not ((200 <= st < 300) or _is_clean_error(st, body)):
                    c6_failures.append(f"{label}: unexpected response HTTP {st}")
                    issues.append(
                        Issue(
                            severity="体验问题",
                            check_id="C6",
                            title=f"异常输入返回非结构化错误：{label}",
                            repro_steps=f"POST {ep} ({label})",
                            actual=f"HTTP {st}: {str(body)[:240]}",
                            expected="返回 2xx 或结构化 4xx 错误",
                        )
                    )
                err_code = body.get("error", {}).get("code") if isinstance(body, dict) and isinstance(body.get("error"), dict) else None
                c6_rows.append({"case": label, "http": st, "elapsed_s": dt, "err_code": err_code})

            # Verify server is still healthy after all 25 adversarial tests
            st_alive, _, _ = srv.request("GET", "/health/live")
            c6_ok = (c6_500s == 0 and c6_hangs == 0 and not c6_failures and st_alive == 200)
            results.append(
                CheckResult(
                    check_id="C6",
                    category="C. 异常输入",
                    title=f"空/空格/小写/IUPAC/非法字符/多记录FASTA/CRLF/10万bp 超长序列共 {len(c6_rows)} 项鲁棒性测试",
                    command=f"{len(c6_rows)} 组异常与边界输入覆盖导入/热力学/ORF/酶切/简并引物/合成自检/引物设计/模拟PCR",
                    status="通过" if c6_ok else "失败",
                    key_output=f"{len(c6_rows) - len(c6_failures)}/{len(c6_rows)} 符合预期；HTTP 5xx={c6_500s}，超时/崩溃={c6_hangs}，测后 /health/live={st_alive}",
                    details={"rows": c6_rows, "failures": c6_failures},
                )
            )

        # C7: Chinese characters & spaces in filesystem paths for import, export, workflow, BLAST, plan export, backup/restore
        cn_root = tmp / "中文测试 目录 (OpenMolLab 2026)"
        cn_ws = cn_root / "工作区 数据"
        cn_io = cn_root / "导入导出 样本"
        cn_io.mkdir(parents=True)
        fasta_path = cn_io / "测试 质粒 序列.fa"
        fasta_path.write_text(
            ">测试质粒_eGFP\n"
            "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCC"
            "GGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTG"
            "ACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTAC"
            "GTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTGGTGAACCGCATC\n",
            encoding="utf-8",
        )
        c7_checks: list[dict[str, Any]] = []
        c7_fails: list[str] = []

        # 1) CLI primer design from Chinese+space FASTA path + output dir with Chinese+space
        out_primer_dir = cn_io / "引物 输出 目录"
        p_des = run_cli(
            ["design-primers", "--fasta", str(fasta_path), "--project-name", "中文路径 项目", "--out-dir", str(out_primer_dir)],
            cn_ws,
        )
        ok_des = p_des.returncode == 0 and out_primer_dir.is_dir() and any(out_primer_dir.iterdir())
        c7_checks.append({"op": "design-primers 中文+空格路径输入输出", "rc": p_des.returncode, "ok": ok_des})
        if not ok_des:
            c7_fails.append(f"design-primers rc={p_des.returncode} err={p_des.stderr[:200]}")

        # 2) CLI workflow output into Chinese+space dir
        out_wf_dir = cn_io / "流水线 质控 结果"
        p_wf = run_cli(
            ["workflow", str(REPO_ROOT / "examples" / "qpcr-batch-a.json"), "--project-name", "中文流程 项目", "--out-dir", str(out_wf_dir)],
            cn_ws,
        )
        ok_wf = p_wf.returncode == 0 and (out_wf_dir / "REPORT.md").is_file()
        c7_checks.append({"op": "workflow 导出到中文+空格目录", "rc": p_wf.returncode, "ok": ok_wf})
        if not ok_wf:
            c7_fails.append(f"workflow rc={p_wf.returncode} err={p_wf.stderr[:200]}")

        # 3) CLI local BLAST+ indexing AND specificity (blastn) from Chinese+space FASTA path (inside Chinese+space workspace!)
        p_idx = run_cli(
            ["index-reference", "--dataset-id", "cn-ref-db", "--name", "中文 参考库", "--fasta", str(fasta_path)],
            cn_ws,
        )
        ok_idx = p_idx.returncode == 0 and "release_id" in p_idx.stdout
        c7_checks.append({"op": "BLAST+ 中文+空格路径建库", "rc": p_idx.returncode, "ok": ok_idx})
        if not ok_idx:
            c7_fails.append(f"index-reference rc={p_idx.returncode} err={p_idx.stderr.strip()[:250]}")

        cn_rel_id = ""
        if ok_idx:
            try:
                cn_rel_id = json.loads(p_idx.stdout).get("release_id", "")
            except Exception:
                cn_rel_id = ""
        p_spec = run_cli(
            [
                "specificity",
                "--release-id", cn_rel_id or "missing",
                "--forward", "ATGGTGAGCAAGGGCGAGGA",
                "--reverse", "GATGCGGTTCACCAGGGTGT",
            ],
            cn_ws,
        )
        ok_spec = False
        if p_spec.returncode == 0:
            try:
                spec_doc = json.loads(p_spec.stdout)
                ok_spec = len(spec_doc.get("hits", [])) >= 2 and len(spec_doc.get("products", [])) >= 1
            except Exception:
                ok_spec = False
        c7_checks.append({"op": "BLAST+ 中文+空格路径特异性比对(blastn)", "rc": p_spec.returncode, "ok": ok_spec})
        if not ok_spec:
            c7_fails.append(f"specificity rc={p_spec.returncode} err={p_spec.stderr.strip()[:250]}")

        # 4) CLI backup & restore with Chinese+space paths
        bk_dir = cn_io / "热备 归档 目录"
        rest_dir = cn_io / "恢复 新工作区 目录"
        p_bk = run_cli(["backup", str(bk_dir)], cn_ws)
        p_rs = run_cli(["restore", str(bk_dir)], rest_dir)
        ok_bk = p_bk.returncode == 0 and p_rs.returncode == 0 and (rest_dir / "workspace.sqlite3").is_file()
        c7_checks.append({"op": "backup/restore 中文+空格路径", "rc": (p_bk.returncode, p_rs.returncode), "ok": ok_bk})
        if not ok_bk:
            c7_fails.append(f"backup/restore rc=({p_bk.returncode},{p_rs.returncode}) err={p_bk.stderr[:120]} / {p_rs.stderr[:120]}")

        # 5) Project .omlp export (encrypted) & re-import + plan export ZIP to Chinese+space path
        with LiveServer(cn_ws) as srv_cn:
            st_l, projs, _ = srv_cn.request("GET", "/api/v1/projects")
            pid_cn = projs["items"][0]["id"] if st_l == 200 and projs.get("items") else ""
            omlp_file = cn_io / "加密 项目包 导出.omlp"
            st_exp, omlp_bytes, _ = srv_cn.request(
                "GET",
                f"/api/v1/projects/{pid_cn}/sequence-package",
                headers={"X-OpenMolLab-Package-Passphrase": "OpenMolLab-CNPath-Pass123!"},
            )
            ok_omlp = False
            if st_exp == 200 and isinstance(omlp_bytes, bytes):
                omlp_file.write_bytes(omlp_bytes)
                raw_omlp = omlp_file.read_bytes()
                st_prv, prv_body, _ = srv_cn.request(
                    "POST",
                    "/api/v1/sequence-packages/preview",
                    raw_body=raw_omlp,
                    content_type="application/octet-stream",
                    headers={"X-OpenMolLab-Package-Passphrase": "OpenMolLab-CNPath-Pass123!"},
                )
                pkg_sha = prv_body.get("package_sha256", "") if st_prv == 200 and isinstance(prv_body, dict) else ""
                st_imp, imp_body, _ = srv_cn.request(
                    "POST",
                    "/api/v1/sequence-packages/import",
                    raw_body=raw_omlp,
                    content_type="application/octet-stream",
                    headers={
                        "X-OpenMolLab-Package-Passphrase": "OpenMolLab-CNPath-Pass123!",
                        "X-OpenMolLab-Package-SHA256": pkg_sha,
                    },
                )
                ok_omlp = st_imp == 201 and isinstance(imp_body, dict) and bool(imp_body.get("project", {}).get("id"))
            c7_checks.append({"op": "加密 .omlp 导出到中文+空格路径并重导", "ok": ok_omlp})
            if not ok_omlp:
                c7_fails.append(f"omlp export/import failed (st_exp={st_exp})")

        # 6) Plan compose + export ZIP to Chinese+space path
        plan_zip = cn_io / "实验方案 完整分发包.zip"
        spec_file = cn_io / "方案 配方.json"
        spec_file.write_text(
            json.dumps({
                "title": "中文路径实验方案",
                "steps": [
                    {"id": "s1", "action": "preset_vector", "title": "载入 pUC19", "params": {"vector_id": "puc19"}},
                    {"id": "s2", "action": "orfs", "title": "扫描 ORF", "params": {"sequence_id": {"$ref": "s1.record.id"}, "min_aa": 50}},
                ],
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        p_plan = run_cli(["plan", "compose", "--project-name", "中文方案项目", "--spec", str(spec_file)], cn_ws)
        ok_plan = False
        if p_plan.returncode == 0:
            pdata = json.loads(p_plan.stdout)
            pl_pid = pdata["project_id"]
            pl_id = pdata.get("plan_id") or pdata.get("plan", {}).get("plan_id", "")
            p_pexp = run_cli(
                ["plan", "export", "--project", pl_pid, "--plan-id", pl_id, "--format", "zip", "--out", str(plan_zip)],
                cn_ws,
            )
            ok_plan = p_pexp.returncode == 0 and plan_zip.is_file() and plan_zip.stat().st_size > 100
        c7_checks.append({"op": "plan compose + export ZIP 中文+空格路径", "ok": ok_plan})
        if not ok_plan:
            c7_fails.append(f"plan compose/export failed rc={p_plan.returncode} err={p_plan.stderr[:200]}")

        c7_ok = not c7_fails and len(c7_checks) == 7
        results.append(
            CheckResult(
                check_id="C7",
                category="C. 异常输入",
                title="中文路径与带空格路径下导入、导出、建库、备份恢复与方案打包",
                command='在 "/tmp/.../中文测试 目录 (OpenMolLab 2026)/..." 下测试 FASTA/workflow/BLAST+/backup-restore/加密.omlp/plan ZIP',
                status="通过" if c7_ok else "失败",
                key_output=f"{sum(1 for x in c7_checks if x['ok'])}/{len(c7_checks)} 项中文+空格路径操作通过" + (f"；失败: {c7_fails}" if c7_fails else ""),
                details={"checks": c7_checks, "failures": c7_fails},
            )
        )
        if not c7_ok:
            for fail_msg in c7_fails:
                issues.append(
                    Issue(
                        severity="功能不可用",
                        check_id="C7",
                        title=f"中文/空格路径操作失败：{fail_msg.split()[0]}",
                        repro_steps="在包含中文与空格的目录路径下执行 CLI/HTTP 文件导入导出操作",
                        actual=fail_msg,
                        expected="完整支持中文与空格路径，无编码或 shell 分词错误",
                    )
                )

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_c()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
