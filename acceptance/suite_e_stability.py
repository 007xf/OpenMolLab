"""Section E: Stability — 500 consecutive core calls RSS soak (E11) and SIGKILL crash recovery (E12)."""
from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from harness import (
    BLAST_BIN_DIR,
    CheckResult,
    Issue,
    LiveServer,
    extract_seq_id,
    process_rss_kb,
)


def run_suite_e() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []

    with tempfile.TemporaryDirectory(prefix="oml-acc-e-") as td:
        tmp = Path(td)

        # E11: 500 consecutive core calculations + RSS memory tracking
        tpl = (
            "CCGAATTCATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTC"
            "AGCGTGTCCGGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCC"
            "CACCCTCGTGACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGC"
            "CCGAAGGCTACGTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTG"
            "GTGAACCGCATCGAGCTGAAGGGCATCGACTTCAAGGAGGACGGCAACATCCTGGGGCACAAGCTGGAGTACAACTACAACAGCCACAACGT"
            "CTATATCATGGCCGACAAGCAGAAGAACGGCATCAAGGTGAACTTCAAGATCCGCCACAACATCGAGGACGGCAGCGTGCAGCTCGCCGACC"
        )
        workloads = [
            ("/api/v1/tools/thermo", {"forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "GTCGGCGAGCTGCACGCTGC"}),
            ("/api/v1/tools/pcr", {"sequence": tpl, "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "GTCGGCGAGCTGCACGCTGC"}),
            ("/api/v1/tools/orfs", {"sequence": tpl, "min_aa": 30}),
            ("/api/v1/tools/restriction", {"sequence": tpl, "digest_enzymes": ["EcoRI"]}),
            ("/api/v1/tools/wetlab/pcr-mix", {"polymerase": "Q5", "forward_primer": "ATGGTGAGCAAGGGCGAGGA", "reverse_primer": "GTCGGCGAGCTGCACGCTGC", "amplicon_length_bp": 550}),
        ]

        rss_samples: list[tuple[int, float]] = []
        errors = 0
        first_err = ""
        t0 = time.monotonic()
        with LiveServer(tmp / "ws-e11") as srv:
            assert srv.proc is not None
            pid = srv.proc.pid
            rss_samples.append((0, round(process_rss_kb(pid) / 1024.0, 2)))
            for i in range(1, 501):
                ep, payload = workloads[i % len(workloads)]
                st, body, _ = srv.request("POST", ep, payload)
                if st != 200:
                    errors += 1
                    if not first_err:
                        first_err = f"call #{i} {ep} -> HTTP {st}: {str(body)[:160]}"
                if i % 50 == 0:
                    rss_samples.append((i, round(process_rss_kb(pid) / 1024.0, 2)))
        elapsed = round(time.monotonic() - t0, 2)
        rss_after_warmup = rss_samples[1][1]  # call 50
        rss_final = rss_samples[-1][1]  # call 500
        rss_growth_mb = round(rss_final - rss_after_warmup, 2)
        # Allow reasonable allocator arena fluctuation (< 40 MB over 450 post-warmup calls)
        e11_ok = errors == 0 and rss_growth_mb < 40.0
        results.append(
            CheckResult(
                check_id="E11",
                category="E. 稳定性",
                title="连续调用核心计算 500 次内存走势与零报错检查",
                command="轮询调用 thermo / pcr / orfs / restriction / pcr-mix 共 500 次，每 50 次采样 ps RSS",
                status="通过" if e11_ok else "失败",
                key_output=(
                    f"500/500 调用耗时 {elapsed}s，错误={errors}；"
                    f"RSS: 初始 {rss_samples[0][1]} MB → 预热后(#50) {rss_after_warmup} MB → 结束(#500) {rss_final} MB（净增 {rss_growth_mb:+.2f} MB）"
                ),
                details={"rss_samples_mb": rss_samples, "errors": errors, "first_err": first_err, "elapsed_s": elapsed},
            )
        )
        if not e11_ok:
            issues.append(
                Issue(
                    severity="算错或崩溃" if errors > 0 else "体验问题",
                    check_id="E11",
                    title="500 次连续核心计算出现报错或内存持续上涨",
                    repro_steps="启动服务后连续调用 500 次核心计算接口并采样 RSS",
                    actual=f"errors={errors} ({first_err}), rss_growth_after_warmup={rss_growth_mb:+.2f} MB",
                    expected="0 报错且预热后内存趋于平稳（净增长 < 40 MB）",
                )
            )

        # E12: Force-kill (SIGKILL) mid-run and restart -> verify SQLite integrity, persisted data, To-Do, and BLAST+ settings
        ws_e12 = tmp / "ws-e12-crash"
        srv1 = LiveServer(ws_e12, extra_env={"OPENMOLLAB_BLAST_BIN_DIR": str(tmp / "absent-blast")})
        srv1.start()
        try:
            st_p, proj, _ = srv1.request("POST", "/api/v1/projects", {"name": "Crash Durability Project"})
            assert st_p == 201
            proj_id = proj["id"]
            st_s, seq_res, _ = srv1.request(
                "POST",
                f"/api/v1/projects/{proj_id}/sequences/import",
                {"name": "DurableSeq", "text": tpl, "format": "raw", "topology": "linear"},
            )
            assert st_s == 201
            seq_id = extract_seq_id(seq_res)
            st_pp, pair_res, _ = srv1.request(
                "POST",
                f"/api/v1/projects/{proj_id}/primer-pairs/custom",
                {"name": "DurablePair", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "GTCGGCGAGCTGCACGCTGC"},
            )
            assert st_pp in (200, 201)
            st_pl, pl_res, _ = srv1.request(
                "POST",
                f"/api/v1/projects/{proj_id}/plans/compose",
                {"title": "DurablePlan", "steps": [{"id": "s1", "action": "orfs", "title": "ORF", "params": {"sequence": tpl}}]},
            )
            assert st_pl in (200, 201)
            plan_id = pl_res["plan_id"]
            todo_id = pl_res["todo_list"][0]["id"]
            st_td, _, _ = srv1.request(
                "PATCH",
                f"/api/v1/projects/{proj_id}/plans/{plan_id}/todos/{todo_id}",
                {"done": True},
            )
            assert st_td == 200
            # Persist workspace local-settings.json BLAST+ directory
            st_bl, bl_res, _ = srv1.request(
                "POST",
                "/api/v1/environment/blast",
                {"blast_bin_dir": str(BLAST_BIN_DIR)},
            )
            assert st_bl == 200 and bl_res["available"] is True

            # Launch a background thread issuing read/write traffic right as we deliver SIGKILL!
            stop_bg = threading.Event()

            def _traffic() -> None:
                idx = 0
                while not stop_bg.is_set() and idx < 20:
                    idx += 1
                    try:
                        srv1.request("GET", f"/api/v1/projects/{proj_id}/sequences", timeout=2.0)
                    except Exception:
                        break

            t_bg = threading.Thread(target=_traffic, daemon=True)
            t_bg.start()
            time.sleep(0.05)
            # Abruptly SIGKILL (kill -9) the server process!
            srv1.stop(force_kill=True)
            stop_bg.set()
            t_bg.join(timeout=3.0)
        finally:
            srv1.stop(force_kill=True)

        # Check raw SQLite integrity right after SIGKILL
        con = sqlite3.connect(ws_e12 / "workspace.sqlite3")
        try:
            pragma_ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            con.close()

        # Restart a brand-new server on the exact same workspace
        recovery_info: dict[str, Any] = {"sqlite_integrity": pragma_ok}
        with LiveServer(ws_e12, extra_env={"OPENMOLLAB_BLAST_BIN_DIR": str(tmp / "absent-blast")}) as srv2:
            st_p2, p2, _ = srv2.request("GET", f"/api/v1/projects/{proj_id}")
            st_s2, s2, _ = srv2.request("GET", f"/api/v1/sequences/{seq_id}")
            st_pp2, pp2, _ = srv2.request("GET", f"/api/v1/projects/{proj_id}/primer-pairs")
            st_pl2, pl2, _ = srv2.request("GET", f"/api/v1/projects/{proj_id}/plans/{plan_id}")
            st_env2, env2, _ = srv2.request("GET", "/api/v1/environment")

            todo_preserved = any(t["id"] == todo_id and t["done"] is True for t in (pl2.get("todo_list") or [])) if st_pl2 == 200 else False
            blast_preserved = (
                st_env2 == 200
                and env2.get("blast", {}).get("saved_blast_bin_dir") == str(BLAST_BIN_DIR)
                and env2.get("blast", {}).get("available") is True
            )
            recovery_info.update({
                "project_ok": st_p2 == 200 and p2.get("name") == "Crash Durability Project",
                "sequence_ok": st_s2 == 200 and (s2.get("name") == "DurableSeq" or s2.get("sequence", {}).get("name") == "DurableSeq"),
                "primer_pair_ok": st_pp2 == 200 and len(pp2.get("items", [])) >= 1,
                "plan_todo_ok": st_pl2 == 200 and todo_preserved,
                "blast_setting_ok": blast_preserved,
            })

        e12_ok = pragma_ok == "ok" and all(v is True for k, v in recovery_info.items() if k != "sqlite_integrity")
        results.append(
            CheckResult(
                check_id="E12",
                category="E. 稳定性",
                title="运行中 SIGKILL (kill -9) 强制退出后重启：数据、To-Do 与本地设置完整性",
                command="写入项目/序列/引物对/实验方案+勾选To-Do/保存BLAST+目录 -> 并发请求中 kill -9 -> 重启并核对 PRAGMA integrity_check 与全部数据",
                status="通过" if e12_ok else "失败",
                key_output=f"integrity={pragma_ok}, { {k: v for k, v in recovery_info.items() if k != 'sqlite_integrity'} }",
                details=recovery_info,
            )
        )
        if not e12_ok:
            issues.append(
                Issue(
                    severity="算错或崩溃",
                    check_id="E12",
                    title="强制退出 (SIGKILL) 后重启出现数据或设置丢失/损坏",
                    repro_steps="写入业务数据与 local-settings.json 后对服务进程发送 SIGKILL，再重启验证",
                    actual=str(recovery_info),
                    expected="SQLite integrity_check=ok，项目/序列/引物对/方案To-Do/BLAST+持久化设置全部完整",
                )
            )

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_e()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
