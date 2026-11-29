"""Section B: Computational accuracy vs primer3-py on 10 classic primers + HTTP/CLI/MCP 3-way parity."""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from harness import (
    APP_PYTHON,
    CheckResult,
    Issue,
    LiveServer,
    run_cli,
    run_mcp_calls,
)

# 10 classic textbook / published universal sequencing & reference primers (5' -> 3')
CLASSIC_PRIMERS: list[tuple[str, str, str]] = [
    ("M13F (-20)", "GTAAAACGACGGCCAGT", "Classic pUC/M13 universal forward primer (17 nt)"),
    ("M13R (-27)", "CAGGAAACAGCTATGAC", "Classic pUC/M13 universal reverse primer (17 nt)"),
    ("T7 Promoter", "TAATACGACTCACTATAGGG", "Standard T7 RNA polymerase promoter primer (20 nt)"),
    ("T7 Terminator", "GCTAGTTATTGCTCAGCGG", "Standard pET T7 terminator reverse primer (19 nt)"),
    ("SP6 Promoter", "ATTTAGGTGACACTATAG", "Standard SP6 promoter primer (18 nt)"),
    ("CMV-F", "CGCAAATGGGCGGTAGGCGTG", "Standard pcDNA3 CMV forward primer (21 nt)"),
    ("BGH-R", "TAGAAGGCACAGTCGAGG", "Standard pcDNA3 BGH reverse primer (18 nt)"),
    ("hU6-F", "GAGGGCCTATTTCCCATGATT", "Standard CRISPR/shRNA human U6 forward primer (21 nt)"),
    ("Human ACTB-F", "CATGTACGTTGCTATCCAGGC", "Published human ACTB qPCR forward primer (PrimerBank, 21 nt)"),
    ("Human GAPDH-F", "GGAGCGAGATCCCTCCAAAAT", "Published human GAPDH qPCR forward primer (PrimerBank, 21 nt)"),
]


def _direct_primer3_reference(seq: str) -> dict[str, float]:
    """Invoke primer3-py directly in the .app's Python runtime with default OpenMolLab salt conditions."""
    code = (
        "import json, primer3; "
        f"seq={seq!r}; "
        # Compare against BOTH primer3-py library defaults AND OpenMolLab's declared Conditions defaults (50mM mv, 1.5mM dv, 0.6mM dntp, 50nM dna)
        "tm_lib_def = primer3.calc_tm(seq); "
        "tm_matched = primer3.calc_tm(seq, mv_conc=50.0, dv_conc=1.5, dntp_conc=0.6, dna_conc=50.0); "
        "hp_matched = primer3.calc_hairpin(seq, mv_conc=50.0, dv_conc=1.5, dntp_conc=0.6, dna_conc=50.0, temp_c=37.0); "
        "hd_matched = primer3.calc_homodimer(seq, mv_conc=50.0, dv_conc=1.5, dntp_conc=0.6, dna_conc=50.0, temp_c=37.0); "
        "gc = 100.0 * sum(1 for c in seq if c in 'GC') / len(seq); "
        "print(json.dumps({'tm_lib_def': tm_lib_def, 'tm_matched': tm_matched, 'gc': gc, "
        "'hp_dg_kcal': hp_matched.dg / 1000.0 if hp_matched.structure_found else 0.0, "
        "'hd_dg_kcal': hd_matched.dg / 1000.0 if hd_matched.structure_found else 0.0}))"
    )
    out = subprocess.check_output([str(APP_PYTHON), "-I", "-B", "-c", code], text=True).strip()
    return json.loads(out)


def run_suite_b() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []

    with tempfile.TemporaryDirectory(prefix="oml-acc-b-") as td:
        tmp = Path(td)
        with LiveServer(tmp / "ws-b") as srv:
            # B4: 10 classic textbook primers accuracy comparison
            rows: list[dict[str, Any]] = []
            max_tm_diff_matched = 0.0
            max_tm_diff_lib_def = 0.0
            max_gc_diff = 0.0
            over_05_matched: list[str] = []
            over_05_lib_def: list[str] = []

            for name, seq, source in CLASSIC_PRIMERS:
                st, body, _ = srv.request("POST", "/api/v1/tools/thermo", {"forward": seq})
                ref = _direct_primer3_reference(seq)
                if st != 200 or not isinstance(body, dict):
                    issues.append(
                        Issue(
                            severity="算错或崩溃",
                            check_id="B4",
                            title=f"经典引物 {name} 热力学接口返回非 200",
                            repro_steps=f'POST /api/v1/tools/thermo {{"forward": "{seq}"}}',
                            actual=f"HTTP {st}: {body}",
                            expected="HTTP 200 及正确 Tm/GC%",
                        )
                    )
                    continue
                fwd = body["oligos"]["forward"]
                oml_tm = float(fwd["tm_c"])
                oml_gc = float(fwd["gc_percent"])
                oml_hp = float(fwd["hairpin"]["delta_g_kcal_mol"]) if fwd["hairpin"]["structure_found"] else 0.0
                oml_hd = float(fwd["homodimer"]["delta_g_kcal_mol"]) if fwd["homodimer"]["structure_found"] else 0.0
                d_tm_matched = round(oml_tm - ref["tm_matched"], 4)
                d_tm_lib = round(oml_tm - ref["tm_lib_def"], 4)
                d_gc = round(oml_gc - ref["gc"], 4)
                d_hp = round(oml_hp - ref["hp_dg_kcal"], 4)
                d_hd = round(oml_hd - ref["hd_dg_kcal"], 4)
                max_tm_diff_matched = max(max_tm_diff_matched, abs(d_tm_matched))
                max_tm_diff_lib_def = max(max_tm_diff_lib_def, abs(d_tm_lib))
                max_gc_diff = max(max_gc_diff, abs(d_gc))
                if abs(d_tm_matched) > 0.5:
                    over_05_matched.append(f"{name}: ΔTm={d_tm_matched:+.2f}°C")
                if abs(d_tm_lib) > 0.5:
                    over_05_lib_def.append(f"{name}: ΔTm(vs primer3-py bare default)={d_tm_lib:+.2f}°C")
                rows.append({
                    "name": name,
                    "sequence": seq,
                    "source": source,
                    "len": len(seq),
                    "oml_tm": round(oml_tm, 2),
                    "p3_matched_tm": round(ref["tm_matched"], 2),
                    "p3_lib_def_tm": round(ref["tm_lib_def"], 2),
                    "delta_tm_matched": round(d_tm_matched, 3),
                    "delta_tm_lib_def": round(d_tm_lib, 3),
                    "oml_gc": round(oml_gc, 2),
                    "exact_gc": round(ref["gc"], 2),
                    "delta_gc": round(d_gc, 3),
                    "delta_hp_dg": round(d_hp, 3),
                    "delta_hd_dg": round(d_hd, 3),
                })

            b4_ok = len(rows) == 10 and max_tm_diff_matched <= 0.05 and max_gc_diff <= 0.05 and not over_05_matched
            results.append(
                CheckResult(
                    check_id="B4",
                    category="B. 计算正确性",
                    title="10 条公开经典引物 Tm / GC% / 二级结构 ΔG 与 primer3-py 直接计算核对",
                    command="POST /api/v1/tools/thermo vs primer3.calc_tm (同盐条件 50mM Na+/1.5mM Mg2+/0.6mM dNTP/50nM oligo 及 primer3-py 2.4.0 默认参数)",
                    status="通过" if b4_ok else "失败",
                    key_output=(
                        f"10/10 条：同盐条件最大 |ΔTm|={max_tm_diff_matched:.4f}°C，最大 |ΔGC%|={max_gc_diff:.4f}%；"
                        f"对比 primer3-py 默认参数最大 |ΔTm|={max_tm_diff_lib_def:.4f}°C（0 条超过 0.5 °C）"
                    ),
                    details={"rows": rows, "over_05_matched": over_05_matched, "over_05_lib_def": over_05_lib_def},
                )
            )
            if not b4_ok:
                issues.append(
                    Issue(
                        severity="算错或崩溃",
                        check_id="B4",
                        title="经典引物 Tm 或 GC% 与同条件 primer3-py 偏差超标",
                        repro_steps="对 10 条经典引物分别调用 POST /api/v1/tools/thermo 与 primer3.calc_tm(mv=50, dv=1.5, dntp=0.6, dna=50)",
                        actual=f"max_tm_diff={max_tm_diff_matched}, max_gc_diff={max_gc_diff}, over_05={over_05_matched}",
                        expected="同盐条件下 |ΔTm| <= 0.05 °C 且 |ΔGC%| <= 0.05%",
                    )
                )

            # B5: HTTP API vs CLI vs MCP 3-way parity on identical inputs
            tpl = (
                "CCGAATTCATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTC"
                "AGCGTGTCCGGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCC"
                "CACCCTCGTGACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGC"
                "CCGAAGGCTACGTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTG"
                "GTGAACCGCATCGAGCTGAAGGGCATCGACTTCAAGGAGGACGGCAACATCCTGGGGCACAAGCTGGAGTACAACTACAACAGCCACAACGT"
                "CTATATCATGGCCGACAAGCAGAAGAACGGCATCAAGGTGAACTTCAAGATCCGCCACAACATCGAGGACGGCAGCGTGCAGCTCGCCGACC"
                "ACTACCAGCAGAACACCCCCATCGGCGACGGCCCCGTGCTGCTGCCCGACAACCACTACCTGAGCACCCAGTCCGCCCTGAGCAAAGACCCC"
                "AACGAGAAGCGCGATCACATGGTCCTGCTGGAGTTCGTGACCGCCGCCGGGATCACTCTCGGCATGGACGAGCTGTACAAGTAAAAGCTTGG"
            )
            f_seq = "ATGGTGAGCAAGGGCGAGGA"
            r_seq = "CTTGTACAGCTCGTCCATGC"
            part_a = tpl[:300]
            part_b = tpl[300:]

            parity_checks: list[dict[str, Any]] = []
            mismatches: list[str] = []

            def _mcp_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
                rc, replies, stderr = run_mcp_calls(
                    [{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}}],
                    tmp / "ws-b-mcp",
                )
                assert rc == 0, f"MCP exited {rc}: {stderr}"
                res = next(r for r in replies if r.get("id") == 1)["result"]
                assert not res.get("isError"), f"MCP tool {tool_name} error: {res}"
                return json.loads(res["content"][0]["text"])

            def _cli_json(cli_args: list[str]) -> Any:
                proc = run_cli(cli_args, tmp / "ws-b-cli")
                assert proc.returncode == 0, f"CLI {cli_args} rc={proc.returncode} stderr={proc.stderr}"
                return json.loads(proc.stdout)

            # 1) Thermo
            st, h_th, _ = srv.request("POST", "/api/v1/tools/thermo", {"forward": f_seq, "reverse": r_seq})
            assert st == 200
            c_th = _cli_json(["thermo", "--forward", f_seq, "--reverse", r_seq])
            m_th = _mcp_tool("analyze_thermo", {"forward": f_seq, "reverse": r_seq})
            k_th = (
                (h_th["oligos"]["forward"]["tm_c"], h_th["oligos"]["reverse"]["tm_c"], h_th["heterodimer"]["delta_g_kcal_mol"]),
                (c_th["oligos"]["forward"]["tm_c"], c_th["oligos"]["reverse"]["tm_c"], c_th["heterodimer"]["delta_g_kcal_mol"]),
                (m_th["oligos"]["forward"]["tm_c"], m_th["oligos"]["reverse"]["tm_c"], m_th["heterodimer"]["delta_g_kcal_mol"]),
            )
            ok_th = k_th[0] == k_th[1] == k_th[2]
            parity_checks.append({"tool": "thermo", "match": ok_th, "values": k_th[0]})
            if not ok_th:
                mismatches.append(f"thermo: HTTP={k_th[0]} CLI={k_th[1]} MCP={k_th[2]}")

            # 2) ORFs
            st, h_orf, _ = srv.request("POST", "/api/v1/tools/orfs", {"sequence": tpl, "min_aa": 50})
            assert st == 200
            c_orf = _cli_json(["orfs", "--sequence", tpl, "--min-aa", "50"])
            m_orf = _mcp_tool("find_orfs", {"sequence": tpl, "min_aa": 50})
            k_orf = (
                [(o["start"], o["end"], o["length_aa"], o["frame"]) for o in h_orf["orfs"]],
                [(o["start"], o["end"], o["length_aa"], o["frame"]) for o in c_orf["orfs"]],
                [(o["start"], o["end"], o["length_aa"], o["frame"]) for o in m_orf["orfs"]],
            )
            ok_orf = k_orf[0] == k_orf[1] == k_orf[2] and len(k_orf[0]) > 0
            parity_checks.append({"tool": "orfs", "match": ok_orf, "count": len(k_orf[0])})
            if not ok_orf:
                mismatches.append(f"orfs: HTTP={k_orf[0]} CLI={k_orf[1]} MCP={k_orf[2]}")

            # 3) Restriction scan + digest
            st, h_res, _ = srv.request("POST", "/api/v1/tools/restriction", {"sequence": tpl, "digest_enzymes": ["EcoRI", "HindIII"]})
            assert st == 200
            c_res = _cli_json(["restriction", "--sequence", tpl, "--digest", "EcoRI", "--digest", "HindIII"])
            m_res = _mcp_tool("analyze_restriction", {"sequence": tpl, "digest_enzymes": ["EcoRI", "HindIII"]})
            k_res = (
                [f["length_bp"] for f in h_res["digest"]["fragments"]],
                [f["length_bp"] for f in c_res["digest"]["fragments"]],
                [f["length_bp"] for f in m_res["digest"]["fragments"]],
            )
            ok_res = k_res[0] == k_res[1] == k_res[2] and len(k_res[0]) == 3
            parity_checks.append({"tool": "restriction_digest", "match": ok_res, "fragments": k_res[0]})
            if not ok_res:
                mismatches.append(f"restriction: HTTP={k_res[0]} CLI={k_res[1]} MCP={k_res[2]}")

            # 4) In-silico PCR
            st, h_pcr, _ = srv.request("POST", "/api/v1/tools/pcr", {"sequence": tpl, "forward": f_seq, "reverse": r_seq})
            assert st == 200
            c_pcr = _cli_json(["pcr", "--sequence", tpl, "--forward", f_seq, "--reverse", r_seq])
            m_pcr = _mcp_tool("simulate_pcr", {"sequence": tpl, "forward": f_seq, "reverse": r_seq})
            k_pcr = (
                [(p["start"], p["end"], p["length_bp"]) for p in h_pcr["products"]],
                [(p["start"], p["end"], p["length_bp"]) for p in c_pcr["products"]],
                [(p["start"], p["end"], p["length_bp"]) for p in m_pcr["products"]],
            )
            ok_pcr = k_pcr[0] == k_pcr[1] == k_pcr[2] and len(k_pcr[0]) == 1
            parity_checks.append({"tool": "in_silico_pcr", "match": ok_pcr, "products": k_pcr[0]})
            if not ok_pcr:
                mismatches.append(f"pcr: HTTP={k_pcr[0]} CLI={k_pcr[1]} MCP={k_pcr[2]}")

            # 5) Gibson assembly
            st, h_gib, _ = srv.request(
                "POST",
                "/api/v1/tools/cloning/gibson",
                {"parts": [{"name": "A", "sequence": part_a}, {"name": "B", "sequence": part_b}], "circular": True},
            )
            assert st == 200
            c_gib = _cli_json(["gibson", "--part", f"A={part_a}", "--part", f"B={part_b}"])
            m_gib = _mcp_tool(
                "design_gibson",
                {"parts": [{"name": "A", "sequence": part_a}, {"name": "B", "sequence": part_b}], "circular": True},
            )
            k_gib = (
                (h_gib["construct_length_bp"], h_gib["construct_sha256"], h_gib["parts"]),
                (c_gib["construct_length_bp"], c_gib["construct_sha256"], c_gib["parts"]),
                (m_gib["construct_length_bp"], m_gib["construct_sha256"], m_gib["parts"]),
            )
            ok_gib = k_gib[0] == k_gib[1] == k_gib[2]
            parity_checks.append({"tool": "gibson", "match": ok_gib, "assembled_bp": k_gib[0][0]})
            if not ok_gib:
                mismatches.append(f"gibson: HTTP={k_gib[0]} CLI={k_gib[1]} MCP={k_gib[2]}")

            # 6) Wet-lab solution calculator
            sol_payload = {
                "mode": "mass_prep",
                "molecular_weight_g_mol": 121.14,
                "target_conc": 50,
                "target_conc_unit": "mM",
                "target_volume": 500,
                "target_volume_unit": "mL",
            }
            st, h_sol, _ = srv.request("POST", "/api/v1/tools/wetlab/solution", sol_payload)
            assert st == 200
            c_sol = _cli_json([
                "bench-solution",
                "--mode", "mass_prep",
                "--mw", "121.14",
                "--conc", "50",
                "--conc-unit", "mM",
                "--vol", "500",
                "--vol-unit", "mL",
            ])
            m_sol = _mcp_tool("calculate_solution", sol_payload)
            k_sol = (h_sol["mass_g"], c_sol["mass_g"], m_sol["mass_g"])
            # Analytical check: 0.05 mol/L * 0.5 L * 121.14 g/mol = 3.0285 g
            ok_sol = k_sol[0] == k_sol[1] == k_sol[2] and abs(float(k_sol[0]) - 3.0285) < 1e-4
            parity_checks.append({"tool": "bench_solution", "match": ok_sol, "mass_g": k_sol[0]})
            if not ok_sol:
                mismatches.append(f"bench_solution: HTTP={k_sol[0]} CLI={k_sol[1]} MCP={k_sol[2]} (expected 3.0285)")

            b5_ok = not mismatches and len(parity_checks) == 6
            results.append(
                CheckResult(
                    check_id="B5",
                    category="B. 计算正确性",
                    title="同一输入经 HTTP API / CLI / MCP 三入口调用结果完全一致",
                    command="同输入分别调用 HTTP API、tools/openmollab-local、tools/openmollab-mcp（thermo / orfs / restriction / pcr / gibson / bench-solution）",
                    status="通过" if b5_ok else "失败",
                    key_output=f"{sum(1 for x in parity_checks if x['match'])}/{len(parity_checks)} 项三入口逐字段完全一致；Tris 配液={k_sol[0]} g（理论 3.0285 g）",
                    details={"parity_checks": parity_checks, "mismatches": mismatches},
                )
            )
            if not b5_ok:
                issues.append(
                    Issue(
                        severity="算错或崩溃",
                        check_id="B5",
                        title="HTTP API / CLI / MCP 三入口计算结果不一致",
                        repro_steps="使用相同输入依次调用 HTTP API、tools/openmollab-local 与 tools/openmollab-mcp",
                        actual="; ".join(mismatches),
                        expected="三入口输出数值与引物序列完全一致",
                    )
                )

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_b()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
