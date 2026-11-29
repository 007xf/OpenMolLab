"""Section A: Black-box startup, empty-workspace first run, and OS-level offline execution."""
from __future__ import annotations

import os
import socket
import sqlite3
import stat
import subprocess
import tempfile
from pathlib import Path

from harness import (
    APP_BINARY,
    APP_PYTHON,
    BLAST_BIN_DIR,
    DEFAULT_APP,
    CheckResult,
    Issue,
    LiveServer,
    extract_seq_id,
)

OFFLINE_SANDBOX_PROFILE = (
    '(version 1)'
    '(allow default)'
    '(deny network-outbound (remote ip))'
    '(allow network-outbound (remote ip "localhost:*"))'
)


def run_suite_a() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []

    with tempfile.TemporaryDirectory(prefix="oml-acc-a-") as td:
        tmp = Path(td)

        # A1: Launch fresh .app directly, verify version 0.13.1
        plist_ver = subprocess.check_output(
            ["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleShortVersionString", str(DEFAULT_APP / "Contents" / "Info.plist")],
            text=True,
        ).strip()
        plist_build = subprocess.check_output(
            ["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleVersion", str(DEFAULT_APP / "Contents" / "Info.plist")],
            text=True,
        ).strip()
        ws_a1 = tmp / "ws-a1"
        env_a1 = {
            **os.environ,
            "OPENMOLLAB_DATA_DIR": str(ws_a1),
            "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR),
        }
        smoke_proc = subprocess.run(
            [str(APP_BINARY), "--smoke", "--lang", "zh"],
            capture_output=True,
            text=True,
            timeout=90,
            env=env_a1,
            check=False,
        )
        # Also verify live backend API version reported by .app's embedded Python runtime
        api_ver = ""
        with LiveServer(tmp / "ws-a1-api") as srv:
            st, env_body, _ = srv.request("GET", "/api/v1/environment")
            if st == 200 and isinstance(env_body, dict):
                api_ver = str(env_body.get("version", ""))

        a1_ok = plist_ver == "0.13.1" and api_ver == "0.13.1" and smoke_proc.returncode == 0
        results.append(
            CheckResult(
                check_id="A1",
                category="A. 启动",
                title="直接启动新 .app 并确认版本号为 0.13.1",
                command=f'PlistBuddy + "{APP_BINARY}" --smoke --lang zh + GET /api/v1/environment',
                status="通过" if a1_ok else "失败",
                key_output=f"Info.plist={plist_ver} (build {plist_build}), API={api_ver}, --smoke rc={smoke_proc.returncode}",
                details={"smoke_stdout": smoke_proc.stdout.strip(), "smoke_stderr": smoke_proc.stderr.strip()},
            )
        )
        if not a1_ok:
            issues.append(
                Issue(
                    severity="功能不可用",
                    check_id="A1",
                    title="新 .app 启动或版本号校验失败",
                    repro_steps=f'运行 "{APP_BINARY}" --smoke --lang zh 并检查 Info.plist 与 /api/v1/environment',
                    actual=f"plist={plist_ver}, api={api_ver}, rc={smoke_proc.returncode}, stderr={smoke_proc.stderr[:300]}",
                    expected="Info.plist 与 API 版本均为 0.13.1，--smoke 退出码为 0",
                )
            )

        # A2: Launch with brand-new empty data dir (both fresh path for native .app --smoke and pre-created empty dir for backend serve)
        ws_a2 = tmp / "ws-a2-fresh"
        env_a2 = {
            **os.environ,
            "OPENMOLLAB_DATA_DIR": str(ws_a2),
            "OPENMOLLAB_BLAST_BIN_DIR": str(BLAST_BIN_DIR),
        }
        proc_a2 = subprocess.run(
            [str(APP_BINARY), "--smoke", "--lang", "en"],
            capture_output=True,
            text=True,
            timeout=90,
            env=env_a2,
            check=False,
        )
        ws_a2_empty = tmp / "ws-a2-precreated-empty"
        ws_a2_empty.mkdir(parents=True)
        empty_serve_ok = False
        tok_mode = None
        with LiveServer(ws_a2_empty) as srv_empty:
            st_e, projs_e, _ = srv_empty.request("GET", "/api/v1/projects")
            empty_serve_ok = st_e == 200 and isinstance(projs_e, dict) and projs_e.get("items") == []
            tok_file = ws_a2_empty / "session-token"
            if tok_file.is_file():
                tok_mode = oct(stat.S_IMODE(tok_file.stat().st_mode))
        db_file = ws_a2 / "workspace.sqlite3"
        schema_ver = None
        integrity = None
        if db_file.is_file():
            con = sqlite3.connect(db_file)
            try:
                integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
                schema_ver = con.execute("PRAGMA user_version").fetchone()[0]
            finally:
                con.close()
        a2_ok = proc_a2.returncode == 0 and empty_serve_ok and db_file.is_file() and integrity == "ok" and tok_mode == "0o600"
        results.append(
            CheckResult(
                check_id="A2",
                category="A. 启动",
                title="全新空数据目录首次启动无报错",
                command=f'OPENMOLLAB_DATA_DIR=<fresh> "{APP_BINARY}" --smoke --lang en + 空目录 serve 初始化',
                status="通过" if a2_ok else "失败",
                key_output=f"smoke_rc={proc_a2.returncode}, empty_dir_serve={empty_serve_ok}, db={db_file.is_file()}, integrity={integrity}, user_version={schema_ver}, token_mode={tok_mode}",
                details={"stderr": proc_a2.stderr.strip()},
            )
        )
        if not a2_ok:
            issues.append(
                Issue(
                    severity="功能不可用",
                    check_id="A2",
                    title="空数据目录首次启动异常",
                    repro_steps=f'创建空目录并运行 "{APP_BINARY}" --smoke --lang en',
                    actual=f"rc={proc_a2.returncode}, integrity={integrity}, token_mode={tok_mode}, stderr={proc_a2.stderr[:300]}",
                    expected="成功初始化 workspace.sqlite3 (integrity=ok) 与 0600 session-token，无报错退出",
                )
            )

        # A3: OS-level network block via sandbox-exec (deny all non-loopback outbound IP), then run core workflow
        probe = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                OFFLINE_SANDBOX_PROFILE,
                str(APP_PYTHON),
                "-I",
                "-B",
                "-c",
                "import socket; s=socket.create_connection(('1.1.1.1', 80), timeout=2)",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        outbound_blocked = probe.returncode != 0 and ("Operation not permitted" in probe.stderr or "PermissionError" in probe.stderr)

        offline_steps: dict[str, Any] = {"outbound_blocked": outbound_blocked}
        offline_ok = False
        if outbound_blocked:
            ws_a3 = tmp / "ws-a3-offline"
            with LiveServer(ws_a3, sandbox_profile=OFFLINE_SANDBOX_PROFILE) as srv:
                st_p, proj, _ = srv.request("POST", "/api/v1/projects", {"name": "Offline Verification"})
                pid = proj["id"] if st_p == 201 else ""
                tpl = (
                    "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCC"
                    "GGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTG"
                    "ACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTAC"
                    "GTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTGGTGAACCGCATC"
                )
                st_s, seq_obj, _ = srv.request(
                    "POST",
                    f"/api/v1/projects/{pid}/sequences/import",
                    {"name": "eGFP_offline", "text": tpl, "format": "raw", "topology": "linear"},
                )
                sid = extract_seq_id(seq_obj) if st_s == 201 else ""
                st_d, des, _ = srv.request(
                    "POST",
                    "/api/v1/tools/design",
                    {"project_id": pid, "sequence_id": sid, "parameters": {"profile": "standard-pcr-v1"}},
                )
                st_t, th, _ = srv.request(
                    "POST",
                    "/api/v1/tools/thermo",
                    {"forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "GATGCGGTTCACCAGGGTGT"},
                )
                st_o, orfs, _ = srv.request("POST", "/api/v1/tools/orfs", {"sequence": tpl, "min_aa": 30})
                cands = len(des.get("candidates", [])) if isinstance(des, dict) else 0
                offline_steps.update({
                    "project": st_p,
                    "import": st_s,
                    "design": st_d,
                    "design_candidates": cands,
                    "thermo": st_t,
                    "orfs": st_o,
                })
                offline_ok = (st_p == 201 and st_s == 201 and st_d == 200 and cands > 0 and st_t == 200 and st_o == 200)

        results.append(
            CheckResult(
                check_id="A3",
                category="A. 启动",
                title="断网（OS 级 sandbox-exec 阻断外网）启动并完成核心设计",
                command='sandbox-exec (deny remote ip, allow 127.0.0.1) + 启动后端 + 建项目/导序列/Primer3设计/热力学/ORF',
                status="通过" if offline_ok else "失败",
                key_output=f"outbound_blocked={outbound_blocked}, steps={offline_steps}",
                details=offline_steps,
            )
        )
        if not offline_ok:
            issues.append(
                Issue(
                    severity="功能不可用",
                    check_id="A3",
                    title="断网沙箱下核心操作失败",
                    repro_steps="使用 macOS sandbox-exec 阻断全部非回环外网连接后启动后端并运行建项目/引物设计/热力学/ORF",
                    actual=str(offline_steps),
                    expected="外网被阻断时所有本地核心操作均返回 200/201 并输出候选引物",
                )
            )

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_a()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
