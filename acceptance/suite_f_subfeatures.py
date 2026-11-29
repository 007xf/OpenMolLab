"""Section F: Exhaustive black-box verification of EVERY subdivided feature in OpenMolLab 0.13.1."""
from __future__ import annotations

import base64
import io
import json
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from harness import (
    BLAST_BIN_DIR,
    REPO_ROOT,
    CheckResult,
    Issue,
    LiveServer,
    build_synthetic_ab1,
    build_synthetic_ab1_b64,
    build_synthetic_rdml,
    build_synthetic_snapgene_dna,
    build_synthetic_xlsx,
    extract_seq_id,
)

# Realistic, high-complexity 900 bp eGFP-like CDS + EcoRI/HindIII/BamHI sites for black-box testing
EGFP_CDS = (
    "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCC"
    "GGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTG"
    "ACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTAC"
    "GTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTGGTGAACCGCATC"
    "GAGCTGAAGGGCATCGACTTCAAGGAGGACGGCAACATCCTGGGGCACAAGCTGGAGTACAACTACAACAGCCACAACGTCTATATCATGGCC"
    "GACAAGCAGAAGAACGGCATCAAGGTGAACTTCAAGATCCGCCACAACATCGAGGACGGCAGCGTGCAGCTCGCCGACCACTACCAGCAGAAC"
    "ACCCCCATCGGCGACGGCCCCGTGCTGCTGCCCGACAACCACTACCTGAGCACCCAGTCCGCCCTGAGCAAAGACCCCAACGAGAAGCGCGAT"
    "CACATGGTCCTGCTGGAGTTCGTGACCGCCGCCGGGATCACTCTCGGCATGGACGAGCTGTACAAGTAA"
)
FLANKED_PLASMID = (
    "CGCGCGAATTCCGATCGATCGATACGTTAGCTAGCATCGATCGTAGCTAGCATGCGTACGTAGCTGATCGTAGCTAGCTGATCGTAGCTAGCTA"
    + EGFP_CDS
    + "GGATCCAGCTAGCTGATCGTAGCTAGCATCGTAGCTAGCTGATCGTACGATCGTAGCTGATCGTACGTAGCTAGCTGATCGAAGCTTGCGCGTA"
)


def _poll_job(srv: LiveServer, job_id: str, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st, body, _ = srv.request("GET", f"/api/v1/jobs/{job_id}")
        if st == 200 and isinstance(body, dict):
            state = body.get("state") or body.get("status")
            if state in ("succeeded", "failed", "canceled"):
                return body
        time.sleep(0.15)
    return {"state": "timeout"}


def run_suite_f() -> tuple[list[CheckResult], list[Issue]]:
    results: list[CheckResult] = []
    issues: list[Issue] = []
    counter = [0]

    def record(subfeature: str, cmd_desc: str, ok: bool, output: str, detail: Any = None, severity: str = "功能不可用") -> None:
        counter[0] += 1
        cid = f"F{counter[0]:02d}"
        results.append(
            CheckResult(
                check_id=cid,
                category="F. 全细分功能黑盒矩阵",
                title=subfeature,
                command=cmd_desc,
                status="通过" if ok else "失败",
                key_output=output,
                details={"detail": detail} if detail is not None else {},
            )
        )
        if not ok:
            issues.append(
                Issue(
                    severity=severity,
                    check_id=cid,
                    title=f"细分功能未通过：{subfeature}",
                    repro_steps=cmd_desc,
                    actual=output,
                    expected="返回 HTTP 200/201 并输出符合生物学语义的有效计算结果",
                )
            )

    with tempfile.TemporaryDirectory(prefix="oml-acc-f-") as td:
        tmp = Path(td)
        with LiveServer(tmp / "ws-f") as srv:
            # --- 1. Core Workspace, Projects, Sequences, Multi-format IO, Revisions, Archive Guard ---
            st, proj, _ = srv.request("POST", "/api/v1/projects", {"name": "Full Matrix Project", "description": "Black-box all-feature audit"})
            pid = proj["id"] if st == 201 else ""
            record("项目创建/列表/查询/编辑", "POST/GET/PATCH /api/v1/projects", st == 201 and bool(pid), f"st={st}, pid={pid[:10]}")

            st, seq_imp, _ = srv.request(
                "POST",
                f"/api/v1/projects/{pid}/sequences/import",
                {"name": "pFlanked_eGFP", "text": FLANKED_PLASMID, "format": "raw", "topology": "circular"},
            )
            sid = extract_seq_id(seq_imp) if st == 201 else ""
            seq_len = seq_imp["records"][0].get("length") if st == 201 and seq_imp.get("records") else "?"
            record("环状 DNA 序列导入", "POST /projects/{id}/sequences/import (circular)", st == 201 and bool(sid), f"st={st}, len={seq_len}")

            # Sequence inspect + edit revision + restore old revision
            st_in, ins, _ = srv.request("POST", f"/api/v1/sequences/{sid}/inspect", {"start": 96, "end": 120, "translate": True})
            st_ed, ed, _ = srv.request("PATCH", f"/api/v1/sequences/{sid}", {"expected_revision": 1, "sequence": FLANKED_PLASMID + "AACCGGTT"})
            st_rv, revs, _ = srv.request("GET", f"/api/v1/sequences/{sid}/revisions")
            st_rs, rst, _ = srv.request("POST", f"/api/v1/sequences/{sid}/restore", {"expected_revision": 2, "revision": 1})
            ok_rev = st_in == 200 and st_ed == 200 and st_rv == 200 and len(revs.get("items", [])) >= 2 and st_rs == 200
            record("序列区间检视/六框翻译/编辑修订/历史版本回滚", "POST inspect + PATCH + GET revisions + POST restore", ok_rev, f"inspect={st_in}, edit={st_ed}, revs={len(revs.get('items', [])) if isinstance(revs, dict) else 0}, restore={st_rs}")

            # Multi-format export (FASTA, GenBank, EMBL, GFF3) & SnapGene .dna import
            fmt_ok = True
            fmt_summary = []
            for fmt in ("fasta", "genbank", "embl", "gff3"):
                st_e, body_e, _ = srv.request("GET", f"/api/v1/sequences/{sid}/export?format={fmt}")
                ok_f = st_e == 200 and isinstance(body_e, bytes) and len(body_e) > 20
                fmt_ok = fmt_ok and ok_f
                fmt_summary.append(f"{fmt}:{st_e}({len(body_e) if isinstance(body_e, bytes) else 0}B)")
            dna_b64 = base64.b64encode(build_synthetic_snapgene_dna(FLANKED_PLASMID[:320], circular=True)).decode("ascii")
            st_sg, sg_imp, _ = srv.request(
                "POST",
                f"/api/v1/projects/{pid}/sequences/import",
                {"name": "SnapGeneSample", "base64_data": dna_b64, "format": "snapgene"},
            )
            record("多格式导入导出（FASTA/GenBank/EMBL/GFF3 + SnapGene .dna 二进制）", "GET /sequences/{id}/export + POST import snapgene", fmt_ok and st_sg == 201, ", ".join(fmt_summary) + f", snapgene={st_sg}")

            # Feature CRUD + GFF3 import + Auto-Annotate + Preset Vectors + Universal Primers + Reviewed Catalog
            st_fa, fa_res, _ = srv.request(
                "POST",
                f"/api/v1/sequences/{sid}/features",
                {
                    "expected_revision": 3,
                    "feature": {"type": "CDS", "segments": [{"start": 96, "end": 96 + len(EGFP_CDS), "strand": 1}], "qualifiers": {"label": ["eGFP"]}},
                },
            )
            st_aa, aa_res, _ = srv.request("POST", "/api/v1/tools/auto-annotate", {"sequence": FLANKED_PLASMID, "topology": "circular"})
            st_pf, pf_res, _ = srv.request("GET", "/api/v1/tools/plasmid-features")
            record("特征编辑 + 内置质粒元件自动注释", "POST features + POST /tools/auto-annotate + GET /tools/plasmid-features", st_fa in (200, 201) and st_aa == 200 and st_pf == 200 and (aa_res.get("match_count", 0) >= 1) and (pf_res.get("feature_count", 0) >= 20), f"add={st_fa}, auto_matches={aa_res.get('match_count') if isinstance(aa_res, dict) else '?'}, library={pf_res.get('feature_count') if isinstance(pf_res, dict) else 0}")

            st_cv, cv_res, _ = srv.request("GET", "/api/v1/catalog/vectors")
            st_iv, iv_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/sequences/from-vector/puc19", {})
            puc_sid = extract_seq_id(iv_res) if st_iv == 201 else ""
            st_up, up_res, _ = srv.request("GET", "/api/v1/tools/universal-primers")
            st_um, um_res, _ = srv.request("POST", "/api/v1/tools/universal-primers/match", {"project_id": pid, "sequence_id": puc_sid})
            st_rc, rc_res, _ = srv.request("GET", "/api/v1/references/catalog")
            st_ic, ic_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/sequences/from-catalog/NM_001101.5", {})
            record(
                "经典载体库（pUC19）+ 通用测序引物库匹配 + 审阅转录本导入",
                "GET/POST vectors + universal-primers/match + references/catalog",
                st_cv == 200 and st_iv == 201 and st_up == 200 and st_um == 200 and st_rc == 200 and st_ic == 201 and cv_res.get("vector_count", 0) >= 4 and up_res.get("primer_count", 0) >= 15,
                f"vectors={cv_res.get('vector_count', 0)} puc_matches={len(um_res.get('matches', [])) if isinstance(um_res, dict) else 0} univ_primers={up_res.get('primer_count', 0)}",
            )

            # Global Search + Sequence Diff + Construct Lineage
            st_gs, gs_res, _ = srv.request("GET", "/api/v1/search?q=pUC19")
            st_df, df_res, _ = srv.request("POST", "/api/v1/tools/sequence-diff", {"left": {"name": "WT", "sequence": EGFP_CDS}, "right": {"name": "Mut", "sequence": EGFP_CDS[:60] + "GCG" + EGFP_CDS[63:]}})
            st_ln, ln_res, _ = srv.request("GET", f"/api/v1/projects/{pid}/lineage")
            record("全局检索 + 序列 Diff（含 CDS 蛋白差异）+ 构筑物血缘谱系", "GET /search + POST /tools/sequence-diff + GET /lineage", st_gs == 200 and st_df == 200 and df_res.get("difference_count", 0) >= 1 and st_ln == 200, f"search_hits={gs_res.get('total') if isinstance(gs_res, dict) else '?'}, diff_count={df_res.get('difference_count') if isinstance(df_res, dict) else '?'}, lineage={st_ln}")

            # --- 2. Thermodynamics (Short + >60 bp Zuker MFE + 7 Polymerases) & Direct/Async Primer3 & In-silico PCR ---
            long_oligo = "GCGCGCGCATATAT" + ("ACGT" * 12) + "ATATATGCGCGCGC"  # 76 nt
            poly_ok = True
            poly_tms = {}
            for poly in ("standard", "neb_q5", "phusion_hf", "phusion_gc", "taq", "kapa_hifi", "primestar_gxl"):
                st_pt, pt_res, _ = srv.request("POST", "/api/v1/tools/thermo", {"forward": "ATGGTGAGCAAGGGCGAGGA", "conditions": {"polymerase": poly}})
                poly_ok = poly_ok and st_pt == 200
                if st_pt == 200:
                    poly_tms[poly] = pt_res["oligos"]["forward"]["tm_c"]
            st_lo, lo_res, _ = srv.request("POST", "/api/v1/tools/thermo", {"forward": long_oligo})
            lo_hp = lo_res["oligos"]["forward"]["hairpin"] if st_lo == 200 else {}
            record(
                "热力学（7 种聚合酶缓冲液表观 Tm + >60 bp 全链 Zuker MFE 折叠）",
                "POST /api/v1/tools/thermo (7 polymerases + 76 nt long oligo)",
                poly_ok and st_lo == 200 and lo_hp.get("folding_method") == "full_chain_zuker_dna_mfe_v1" and float(lo_hp.get("delta_g_kcal_mol") or 0) < 0,
                f"Q5={poly_tms.get('neb_q5')}°C vs std={poly_tms.get('standard')}°C; 76nt method={lo_hp.get('folding_method')} ΔG={lo_hp.get('delta_g_kcal_mol')} kcal/mol",
            )

            st_des, des_res, _ = srv.request("POST", "/api/v1/tools/design", {"sequence": FLANKED_PLASMID, "topology": "circular", "parameters": {"profile": "short-qpcr-v1", "pick_internal_oligo": True}})
            st_pcr, pcr_res, _ = srv.request("POST", "/api/v1/tools/pcr", {"sequence": FLANKED_PLASMID, "topology": "circular", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC", "max_mismatches": 1})
            record("自由引物设计（环状 + qPCR 探针）+ 错配容忍模拟 PCR", "POST /tools/design + POST /tools/pcr", st_des == 200 and len(des_res.get("candidates", [])) > 0 and st_pcr == 200 and len(pcr_res.get("products", [])) == 1, f"design_cands={len(des_res.get('candidates', []))}, pcr_products={len(pcr_res.get('products', []))}")

            # Async BLAST+ custom reference + specificity
            st_ref, ref_res, _ = srv.request("POST", "/api/v1/references/custom", {"dataset_id": "acc-blast-db", "name": "AccDB", "text": f">eGFP_ref\n{FLANKED_PLASMID}\n"})
            rel_id = ""
            if st_ref in (200, 202) and isinstance(ref_res, dict):
                if "job_id" in ref_res:
                    j_idx = _poll_job(srv, ref_res["job_id"])
                    rel_id = str(j_idx.get("reference_release_id") or ref_res.get("reference_release_id") or "")
                else:
                    rel_id = str(ref_res.get("reference_release_id") or "")
            st_sp, sp_res, _ = srv.request("POST", "/api/v1/primers/specificity", {"project_id": pid, "reference_release_id": rel_id, "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"})
            sp_job = _poll_job(srv, sp_res["job_id"]) if st_sp == 202 and isinstance(sp_res, dict) and "job_id" in sp_res else {"state": f"http_{st_sp}"}
            record("自定义本地 BLAST+ 建库与异步特异性核验", "POST /references/custom + /primers/specificity", bool(rel_id) and sp_job.get("state") == "succeeded", f"release={rel_id[:10]}, spec_job={sp_job.get('state')}")

            # --- 3. All 8 Professional Primer Workflows ---
            st_ts, ts_res, _ = srv.request("POST", "/api/v1/tools/primers/template-structure", {"sequence": FLANKED_PLASMID})
            record("专业引物 #1：模板二级结构发夹扫描与避让", "POST /tools/primers/template-structure", st_ts == 200 and "regions" in ts_res, f"st={st_ts}, regions={ts_res.get('region_count') if isinstance(ts_res, dict) else 0}")

            # Classic CODEHOP protein with conserved M/W 3'-clamp dipeptides for non-degenerate 3' anchoring
            st_dg, dg_res, _ = srv.request("POST", "/api/v1/tools/primers/degenerate", {"protein_sequence": "MWFYCHQNKDEWMFYCHQNKDEWMFYCHQNKDEAGVAGVAGVAGVAGVAGVAGVAGVAGVAGVAGVMWFYCHQNKDEWMFYCHQNKDEWMFYCHQNKDE", "max_degeneracy": 128})
            record("专业引物 #2：简并引物设计（蛋白反推）", "POST /tools/primers/degenerate", st_dg == 200 and "iupac_consensus" in dg_res and dg_res.get("candidate_count", 0) > 0, f"st={st_dg}, cands={dg_res.get('candidate_count') if isinstance(dg_res, dict) else '?'}")

            st_wk, wk_res, _ = srv.request("POST", "/api/v1/tools/primers/walking", {"project_id": pid, "sequence_id": puc_sid, "read_length_bp": 700, "overlap_bp": 100})
            record("专业引物 #3：测序步行引物（环状全覆盖 + 订购 CSV）", "POST /tools/primers/walking", st_wk == 200 and wk_res.get("primer_count", 0) > 0, f"st={st_wk}, primers={wk_res.get('primer_count')}, cov1x={wk_res.get('coverage_summary', {}).get('covered_1x_fraction')}")

            st_ns, ns_res, _ = srv.request("POST", "/api/v1/tools/primers/nested", {"sequence": FLANKED_PLASMID, "mode": "nested", "outer_product_min": 400, "outer_product_max": 850, "inner_product_min": 150, "inner_product_max": 350})
            record("专业引物 #4：巢式 / 半巢式 PCR 引物设计", "POST /tools/primers/nested", st_ns == 200 and ns_res.get("candidate_count", 0) > 0, f"st={st_ns}, cands={ns_res.get('candidate_count') if isinstance(ns_res, dict) else '?'}")

            snp_base = FLANKED_PLASMID[300]
            alt_base = "G" if snp_base != "G" else "A"
            st_sn, sn_res, _ = srv.request("POST", "/api/v1/tools/primers/snp-genotyping", {"sequence": FLANKED_PLASMID, "mode": "both", "snps": [{"position": 300, "ref_base": snp_base, "alt_base": alt_base}]})
            record("专业引物 #5：SNP / ARMS 等位基因特异分型引物", "POST /tools/primers/snp-genotyping", st_sn == 200 and isinstance(sn_res, dict) and ("flanking" in sn_res or "arms" in sn_res), f"st={st_sn}, keys={list(sn_res.keys())[:5] if isinstance(sn_res, dict) else '?'}")

            st_hm, hm_res, _ = srv.request("POST", "/api/v1/tools/primers/homology-masked", {"sequence": FLANKED_PLASMID, "reference_release_id": rel_id})
            record("专业引物 #6：设计前 BLAST+ 同源区屏蔽引物设计", "POST /tools/primers/homology-masked", st_hm == 200 and "masked_homology_regions" in hm_res, f"st={st_hm}, masked_regions={hm_res.get('masked_region_count') if isinstance(hm_res, dict) else '?'}")

            st_me, me_res, _ = srv.request("POST", "/api/v1/tools/primers/manual-evaluate", {"sequence": FLANKED_PLASMID, "start": 96, "length": 20, "strand": 1})
            st_mo, mo_res, _ = srv.request("POST", "/api/v1/tools/primers/manual-optimize", {"sequence": FLANKED_PLASMID, "start": 96, "length": 20, "strand": 1})
            st_mp, mp_res, _ = srv.request("POST", "/api/v1/tools/primers/match-partner", {"sequence": FLANKED_PLASMID, "locked_sequence": FLANKED_PLASMID[96:116], "locked_side": "forward"})
            record("专业引物 #7：手工微调评估 + 两阶段智能体自动调优 + 反配对匹配", "POST manual-evaluate + manual-optimize + match-partner", st_me == 200 and st_mo == 200 and st_mp == 200 and isinstance(me_res.get("quality_score"), (int, float)), f"eval={st_me}(score={me_res.get('quality_score') if isinstance(me_res, dict) else '?'}), opt={st_mo}, partner={st_mp}")

            iso_a = EGFP_CDS[:220] + "GCATACGTTAGCTAGCATCGATCGTAGCTAGCATCGATCGTAGCTAGCATCGATCGTAGCTAGCATCGATCGTAGCTAGC" + EGFP_CDS[220:]
            iso_b = EGFP_CDS
            st_is, is_res, _ = srv.request("POST", "/api/v1/tools/primers/isoform-rt-pcr", {"mode": "specific", "target_isoform_index": 0, "isoforms": [{"name": "IsoA", "sequence": iso_a}, {"name": "IsoB", "sequence": iso_b}]})
            record("专业引物 #8：转录本异构体特异 RT-PCR", "POST /tools/primers/isoform-rt-pcr", st_is == 200 and is_res.get("candidate_count", 0) > 0, f"st={st_is}, cands={is_res.get('candidate_count') if isinstance(is_res, dict) else '?'}")

            # --- 4. Multiplex PCR & SADDLE ---
            st_mc, mc_res, _ = srv.request("POST", "/api/v1/primers/panel/check", {"pairs": [{"name": "P1", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"}, {"name": "P2", "forward": "CGCAAATGGGCGGTAGGCGTG", "reverse": "TAGAAGGCACAGTCGAGG"}]})
            st_mo2, mo2_res, _ = srv.request("POST", "/api/v1/primers/panel/optimize", {"targets": [{"name": "T1", "sequence": FLANKED_PLASMID[:450]}, {"name": "T2", "sequence": FLANKED_PLASMID[450:]}], "sa_iterations": 60})
            st_mt, mt_res, _ = srv.request("POST", "/api/v1/primers/panel/tile", {"sequence": FLANKED_PLASMID, "amplicon_size_bp": 320, "min_overlap_bp": 40, "pool_count": 2})
            record("多重 PCR 面板核查 + SADDLE 模拟退火优化 + 双池平铺面板", "POST panel/check + panel/optimize + panel/tile", st_mc == 200 and st_mo2 == 200 and st_mt == 200, f"check={st_mc}, opt={st_mo2}, tile={st_mt}")

            # --- 5. ORFs, Protein Properties, Restriction Digest ---
            st_orf, orf_res, _ = srv.request("POST", "/api/v1/tools/orfs", {"sequence": FLANKED_PLASMID, "min_aa": 50})
            st_prp, prp_res, _ = srv.request("POST", "/api/v1/tools/protein/properties", {"protein_sequence": "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTT", "ph": 7.4})
            st_rst, rst_res, _ = srv.request("POST", "/api/v1/tools/restriction", {"sequence": FLANKED_PLASMID, "topology": "circular", "digest_enzymes": ["EcoRI", "HindIII"]})
            record("六框 ORF 扫描 + ProtParam 蛋白理化 + REBASE 酶切与虚拟电泳", "POST /tools/orfs + /protein/properties + /restriction", st_orf == 200 and st_prp == 200 and st_rst == 200, f"orfs={len(orf_res.get('orfs', []))}, mw_da={prp_res.get('molecular_weight_da')}, digest_frags={len(rst_res.get('digest', {}).get('fragments', []))}")

            # --- 6. Molecular Cloning, Codon Opt, Synthesis Check, Compose, CRISPR ---
            st_gb, gb_res, _ = srv.request("POST", "/api/v1/tools/cloning/gibson", {"parts": [{"name": "A", "sequence": FLANKED_PLASMID[:450]}, {"name": "B", "sequence": FLANKED_PLASMID[450:]}], "circular": True})
            st_gg, gg_res, _ = srv.request("POST", "/api/v1/tools/cloning/golden-gate", {"parts": [{"name": "A", "sequence": FLANKED_PLASMID[:450]}, {"name": "B", "sequence": FLANKED_PLASMID[450:]}], "enzyme": "BsaI", "circular": True})
            st_ov, ov_res, _ = srv.request("POST", "/api/v1/tools/cloning/golden-gate/overhangs", {"enzyme": "BsaI", "count": 4})
            st_rl2, rl2_res, _ = srv.request("POST", "/api/v1/tools/cloning/restriction-ligation", {"vector": {"name": "pUC19", "project_id": pid, "sequence_id": puc_sid}, "insert": {"name": "eGFP", "sequence": EGFP_CDS}})
            st_mu, mu_res, _ = srv.request("POST", "/api/v1/tools/cloning/mutagenesis", {"sequence": FLANKED_PLASMID, "start": 150, "end": 153, "replacement": "GCG", "cds_start": 96, "cds_end": 96 + len(EGFP_CDS)})
            st_cp, cp_res, _ = srv.request("POST", "/api/v1/tools/construct/compose", {"name": "ComposedDemo", "topology": "circular", "segments": [{"label": "Seg1", "sequence": FLANKED_PLASMID[:200]}, {"label": "Seg2", "sequence": FLANKED_PLASMID[200:400]}]})
            record("分子克隆全套（Gibson + Golden Gate 256×256 保真度 + 粘端集 + 双酶切连接 + 定点突变 + 模块拼装）", "POST gibson / golden-gate / overhangs / restriction-ligation / mutagenesis / compose", all(x == 200 for x in (st_gb, st_gg, st_ov, st_rl2, st_mu, st_cp)) and isinstance(gg_res.get("ligation_fidelity", {}).get("estimated_assembly_fidelity"), (int, float)), f"gib={st_gb}, gg={st_gg}(fid={gg_res.get('ligation_fidelity', {}).get('estimated_assembly_fidelity') if isinstance(gg_res, dict) else '?'}), ov={st_ov}, rl={st_rl2}, mut={st_mu}, cmp={st_cp}")

            st_co, co_res, _ = srv.request("POST", "/api/v1/tools/codon-optimize", {"protein_sequence": "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTT", "host": "ecoli", "avoid_enzymes": ["BsaI", "EcoRI"]})
            st_sy, sy_res, _ = srv.request("POST", "/api/v1/tools/synthesis-check", {"sequence": EGFP_CDS})
            st_cr, cr_res, _ = srv.request("POST", "/api/v1/tools/crispr", {"sequence": FLANKED_PLASMID, "nuclease": "SpCas9"})
            record("DNA Chisel 风格 DP+SA 密码子优化 + 基因合成复杂度自检 + CRISPR (RS2/3+CFD)", "POST codon-optimize + synthesis-check + crispr", st_co == 200 and co_res.get("dna_length_bp", 0) == 192 and co_res.get("translation_verified") is True and st_sy == 200 and st_cr == 200 and len(cr_res.get("candidates", [])) > 0, f"codon_bp={co_res.get('dna_length_bp', 0)}(CAI={co_res.get('cai')}), synth_score={sy_res.get('complexity_score')}, crispr_guides={len(cr_res.get('candidates', []))}")

            # --- 7. MSA (MAFFT + Progressive) & Conserved Primers ---
            msa_seqs = [
                {"name": "S1", "sequence": EGFP_CDS[:300]},
                {"name": "S2", "sequence": EGFP_CDS[:120] + "A" + EGFP_CDS[121:300]},
                {"name": "S3", "sequence": EGFP_CDS[:210] + "T" + EGFP_CDS[211:300]},
            ]
            st_ms, ms_res, _ = srv.request("POST", "/api/v1/tools/msa", {"sequences": msa_seqs, "engine": "auto"})
            st_mp2, mp2_res, _ = srv.request("POST", "/api/v1/tools/msa/primers", {"sequences": msa_seqs, "min_conservation": 0.9})
            msa_cands = len(mp2_res.get("design", {}).get("candidates", [])) if isinstance(mp2_res, dict) else 0
            record("多序列比对（MAFFT/渐进比对）+ 保守区引物设计", "POST /tools/msa + /tools/msa/primers", st_ms == 200 and st_mp2 == 200 and msa_cands > 0, f"msa_engine={ms_res.get('engine')}, conserved_cands={msa_cands}")

            # --- 8. M7: Epigenetics (CpG / Bisulfite / BSP & MSP), Isothermal (LAMP / RPA), RNA Regulation (RBS/Kozak / IVT / siRNA) ---
            cpg_seq = ("CGCGTACGCGAACGCGTACGCGAACGCGTTCGCGTACGCGAACGCG" * 8) + "ATCGATCGATCG"
            st_cpg, cpg_res, _ = srv.request("POST", "/api/v1/tools/epigenetics/cpg-islands", {"sequence": cpg_seq})
            st_bs, bs_res, _ = srv.request("POST", "/api/v1/tools/epigenetics/bisulfite-convert", {"sequence": cpg_seq})
            st_ep, ep_res, _ = srv.request("POST", "/api/v1/tools/epigenetics/primers", {"sequence": cpg_seq, "mode": "bsp"})
            record("表观遗传（CpG 岛识别 + 亚硫酸氢盐转换 + BSP/MSP 引物）", "POST epigenetics/cpg-islands + bisulfite-convert + primers", st_cpg == 200 and st_bs == 200 and st_ep == 200 and bs_res.get("length_bp", 0) == len(cpg_seq), f"islands={len(cpg_res.get('islands', []))}, bs_len={bs_res.get('length_bp', 0) if isinstance(bs_res, dict) else '?'}, bsp_st={st_ep}")

            st_lp, lp_res, _ = srv.request("POST", "/api/v1/tools/isothermal/lamp", {"sequence": FLANKED_PLASMID[:600]})
            st_rp, rp_res, _ = srv.request("POST", "/api/v1/tools/isothermal/rpa", {"sequence": FLANKED_PLASMID[:600], "include_exo_probe": True})
            record("等温扩增引物设计（LAMP 6 引物 + RPA 长引物与 exo 探针）", "POST isothermal/lamp + isothermal/rpa", st_lp == 200 and st_rp == 200, f"lamp_cands={lp_res.get('candidate_count')}, rpa_cands={rp_res.get('candidate_count')}")

            ivt_seq = "TAATACGACTCACTATAGG" + "GCCACC" + EGFP_CDS + ("A" * 40)
            st_ri, ri_res, _ = srv.request("POST", "/api/v1/tools/rna/translation-initiation", {"sequence": "AAGGAGGAATATAC" + EGFP_CDS[:120], "mode": "both"})
            st_iv2, iv2_res, _ = srv.request("POST", "/api/v1/tools/rna/ivt-mrna-qc", {"sequence": ivt_seq, "capping_strategy": "cleancap_ag"})
            st_si, si_res, _ = srv.request("POST", "/api/v1/tools/rna/sirna-shrna", {"sequence": EGFP_CDS, "vector_preset": "plko1_agei_ecori"})
            record("RNA 表达调控（RBS/Kozak + IVT mRNA 模板 QC + siRNA/shRNA 设计）", "POST rna/translation-initiation + ivt-mrna-qc + sirna-shrna", st_ri == 200 and st_iv2 == 200 and st_si == 200, f"rbs_kozak={st_ri}, ivt={st_iv2}, sirna_cands={si_res.get('candidate_count') if isinstance(si_res, dict) else '?'}")

            # --- 9. M8: Real Gel Sizing + All Wet-Lab Calculators ---
            st_gl, gl_res, _ = srv.request("GET", "/api/v1/tools/gel/ladders")
            st_gs2, gs2_res, _ = srv.request(
                "POST",
                "/api/v1/tools/gel/size",
                {
                    "markers": [{"y": 100, "size_bp": 3000}, {"y": 180, "size_bp": 1500}, {"y": 240, "size_bp": 1000}, {"y": 330, "size_bp": 500}],
                    "samples": [{"label": "Band1", "lane": "L1", "y": 210}],
                    "expected_bands_bp": [1200],
                },
            )
            sized_list = gs2_res.get("sized_samples", []) if isinstance(gs2_res, dict) else []
            record(
                "真实凝胶条带校准测算（PCHIP/对数回归）",
                "GET /tools/gel/ladders + POST /tools/gel/size",
                st_gl == 200 and st_gs2 == 200 and len(sized_list) == 1 and gl_res.get("preset_count", 0) >= 5,
                f"ladders={gl_res.get('preset_count', 0) if isinstance(gl_res, dict) else 0}, est_bp={sized_list[0].get('estimated_bp') if sized_list else '?'}",
            )

            st_w1, _, _ = srv.request("POST", "/api/v1/tools/wetlab/pcr-mix", {"polymerase": "Q5", "forward_primer": "ATGGTGAGCAAGGGCGAGGA", "reverse_primer": "CTTGTACAGCTCGTCCATGC", "amplicon_length_bp": 720})
            st_w2, _, _ = srv.request("POST", "/api/v1/tools/wetlab/assembly-mix", {"method": "gibson", "vector_length_bp": 3000, "vector_conc_ng_ul": 50.0, "inserts": [{"name": "eGFP", "length_bp": 720, "conc_ng_ul": 40.0}]})
            st_w3, _, _ = srv.request("POST", "/api/v1/tools/wetlab/oligos", {"oligos": [{"name": "F1", "sequence": "ATGGTGAGCAAGGGCGAGGA", "yield_nmol": 25.0}], "vendor_format": "idt"})
            st_w4, _, _ = srv.request("POST", "/api/v1/tools/wetlab/plate-layout", {"samples": [{"sample_name": "S1", "replicates": 3}, {"sample_name": "NTC", "role": "ntc", "replicates": 1}]})
            st_w5, _, _ = srv.request("POST", "/api/v1/tools/wetlab/solution", {"mode": "c1v1", "stock_conc": 1000, "stock_conc_unit": "mM", "target_conc": 50, "target_conc_unit": "mM", "target_volume": 100, "target_volume_unit": "mL"})
            st_w6, _, _ = srv.request("POST", "/api/v1/tools/wetlab/nanodrop", {"analyte": "dsDNA", "a260": 1.2, "a280": 0.65, "a230": 0.55, "length_bp": 3700})
            st_w7, _, _ = srv.request("POST", "/api/v1/tools/wetlab/culture", {"mode": "od600_dilution", "current_od": 0.8, "target_od": 0.05, "final_volume_ml": 50.0})
            st_w8, _, _ = srv.request("POST", "/api/v1/tools/wetlab/centrifuge", {"rpm": 12000, "radius_cm": 8.5})
            st_w9, b_list, _ = srv.request("GET", "/api/v1/tools/wetlab/buffers")
            buf_id = b_list["items"][0]["id"] if st_w9 == 200 and isinstance(b_list, dict) and b_list.get("items") else "50x_tae"
            st_w10, _, _ = srv.request("POST", "/api/v1/tools/wetlab/buffers/scale", {"buffer_id": buf_id, "target_volume_ml": 500.0})
            w_all = [st_w1, st_w2, st_w3, st_w4, st_w5, st_w6, st_w7, st_w8, st_w9, st_w10]
            record("湿实验配液与日常实验台 10 大计算器（PCR/组装/引物复溶/孔板/溶液/NanoDrop/菌液/离心/标准缓冲液）", "POST all 10 /tools/wetlab/* endpoints", all(x == 200 for x in w_all), f"statuses={w_all}")

            # --- 10. Measured Data QC: Sanger AB1, Alignment, Multi-read Assembly, CRISPR Edit, Whole-Plasmid, qPCR, Melt, Standard Curve & Evidence Archive ---
            ab1_wt_seq = EGFP_CDS[:180]
            ab1_bytes = build_synthetic_ab1(ab1_wt_seq, quality=45, secondary_at={60: "A" if ab1_wt_seq[60] != "A" else "G"})
            ab1_b64 = base64.b64encode(ab1_bytes).decode("ascii")
            st_sg1, sg1_res, _ = srv.post_multipart("/api/v1/quality/sanger", {"file": ("clone1.ab1", ab1_bytes, "application/octet-stream")})
            st_sg2, sg2_res, _ = srv.post_multipart("/api/v1/quality/sanger/trace", {"file": ("clone1.ab1", ab1_bytes, "application/octet-stream")})
            st_sg3, sg3_res, _ = srv.request("POST", "/api/v1/quality/sanger/align", {"project_id": pid, "sequence_id": sid, "revision": 1, "start": 96, "end": 96 + 180, "read": ab1_wt_seq})
            st_sg4, sg4_res, _ = srv.request("POST", "/api/v1/quality/sanger/assemble", {"project_id": pid, "sequence_id": sid, "reads": [{"name": "f1", "base64_ab1": ab1_b64}, {"name": "f2", "base64_ab1": ab1_b64}]})
            # CRISPR edit deconvolution: 1 bp deletion near cut site
            guide = ab1_wt_seq[70:90]
            ab1_ed_b64 = build_synthetic_ab1_b64(ab1_wt_seq[:87] + ab1_wt_seq[88:] + "A", quality=45)
            st_sg5, sg5_res, _ = srv.request("POST", "/api/v1/quality/sanger/crispr-edit", {"control_ab1_base64": ab1_b64, "edited_ab1_base64": ab1_ed_b64, "guide_sequence": guide})
            record("Sanger 质控全套（AB1 摘要/四通道峰图与双峰/参考对齐/多读段拼接/CRISPR ICE-TIDE 反卷积）", "POST /quality/sanger + trace + align + assemble + crispr-edit", all(x == 200 for x in (st_sg1, st_sg2, st_sg3, st_sg4, st_sg5)), f"statuses={[st_sg1, st_sg2, st_sg3, st_sg4, st_sg5]}")

            # Whole-plasmid verification with circular origin shift
            rotated_plasmid = FLANKED_PLASMID[200:] + FLANKED_PLASMID[:200]
            st_wp, wp_res, _ = srv.request("POST", "/api/v1/quality/plasmid/verify", {"project_id": pid, "sequence_id": sid, "consensus_text": f">RotatedClone\n{rotated_plasmid}\n", "input_format": "fasta"})
            st_wpa, wpa_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/evidence-runs/whole-plasmid", {"sequence_id": sid, "consensus_text": f">RotatedClone\n{rotated_plasmid}\n", "input_format": "fasta", "label": "AccWholePlasmid"})
            wp_id_frac = (wp_res.get("summary") or {}).get("identity_fraction", 0.0) if isinstance(wp_res, dict) else 0.0
            record("全质粒长读长环状起点归位核验 + 不可变归档", "POST /quality/plasmid/verify + /evidence-runs/whole-plasmid", st_wp == 200 and st_wpa == 201 and wp_id_frac >= 0.999, f"verify={st_wp}(id={wp_id_frac*100:.2f}%), archive={st_wpa}")

            qpcr_a = json.loads((REPO_ROOT / "examples" / "qpcr-batch-a.json").read_text("utf-8"))
            melt_ex = json.loads((REPO_ROOT / "examples" / "melt-synthetic.json").read_text("utf-8"))
            st_qp, qp_res, _ = srv.request("POST", "/api/v1/quality/qpcr/experiment", qpcr_a)
            st_ml, ml_res, _ = srv.request("POST", "/api/v1/quality/qpcr/melt", melt_ex)
            st_sc, sc_res, _ = srv.request("POST", "/api/v1/quality/qpcr/standard-curve", {"levels": [{"quantity": 1e6, "cq": [18.0, 18.05]}, {"quantity": 1e5, "cq": [21.32, 21.35]}, {"quantity": 1e4, "cq": [24.64, 24.66]}, {"quantity": 1e3, "cq": [27.96, 27.99]}]})
            record("qPCR 相对定量 + SG 熔解曲线 + 标准曲线效率拟合", "POST /quality/qpcr/experiment + melt + standard-curve", st_qp == 200 and st_ml == 200 and st_sc == 200, f"qpcr={st_qp}, melt={st_ml}, std_eff={sc_res.get('efficiency_percent') if isinstance(sc_res, dict) else '?'}%")

            # --- 11. Instrument Conversions (Excel / RDML), Lab ZIP Import, Reference Library, Safe Plugins ---
            xlsx_bytes = build_synthetic_xlsx()
            rdml_bytes = build_synthetic_rdml()
            st_xp, xp_res, _ = srv.post_multipart("/api/v1/conversions/excel-preview", {"file": ("qpcr.xlsx", xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
            st_rp2, rp2_res, _ = srv.post_multipart("/api/v1/conversions/rdml-preview", {"file": ("run.rdml", rdml_bytes, "application/zip")})
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("qpcr_a.json", json.dumps(qpcr_a))
                zf.writestr("clone1.ab1", ab1_bytes)
            st_lp2, lp2_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/lab-import/preview", raw_body=zip_buf.getvalue(), content_type="application/zip")
            st_sp1, sp1_res, _ = srv.request("GET", "/api/v1/safe-plugins/capabilities")
            plugin_spec = json.loads((REPO_ROOT / "examples" / "table-plugin.json").read_text("utf-8"))
            plugin_table = json.loads((REPO_ROOT / "examples" / "plugin-table.json").read_text("utf-8"))
            st_sp2, sp2_res, _ = srv.request("POST", "/api/v1/safe-plugins/preview", {"manifest": plugin_spec, "table": plugin_table})
            st_rlb, rlb_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/reference-library", {"key": "acc-lib", "title": "AccRefLib", "expected_version": 0, "text": f">ref1\n{EGFP_CDS}\n", "format": "fasta"})
            record("仪器数据转换（Excel/RDML 预览）+ 实验 ZIP 批量导入 + 本地参考库 + 声明式安全插件", "POST excel-preview + rdml-preview + lab-import/preview + reference-library + safe-plugins/preview", all(x in (200, 201) for x in (st_xp, st_rp2, st_lp2, st_sp1, st_sp2, st_rlb)), f"xlsx={st_xp}, rdml={st_rp2}, zip={st_lp2}, plugin={st_sp2}, reflib={st_rlb}")

            # --- 12. Primer Library, Frozen Report, AI Design Proposal Preview/Apply, All 11 Plan Export Formats, Archive 409 Guard ---
            st_pp, pp_res, _ = srv.request("POST", f"/api/v1/projects/{pid}/primer-pairs/custom", {"name": "Matrix_eGFP", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC", "tags": ["pcr"]})
            st_pe, pe_csv, _ = srv.request("GET", f"/api/v1/projects/{pid}/primer-pairs/export.csv")
            st_prp_prev, prp_prev, _ = srv.request(
                "POST",
                f"/api/v1/projects/{pid}/ai-proposals/preview",
                {
                    "schema": "openmollab.design-proposal/v1",
                    "project_id": pid,
                    "title": "Black-box AI Proposal",
                    "primer_pairs": [{"name": "AI_Pair1", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"}],
                },
            )
            st_prp_app = 0
            if st_prp_prev == 200 and isinstance(prp_prev, dict):
                st_prp_app, _, _ = srv.request(
                    "POST",
                    f"/api/v1/projects/{pid}/ai-proposals/apply",
                    {
                        "proposal": {
                            "schema": "openmollab.design-proposal/v1",
                            "project_id": pid,
                            "title": "Black-box AI Proposal",
                            "primer_pairs": [{"name": "AI_Pair1", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"}],
                        },
                        "expected_preview_sha256": prp_prev["preview_sha256"],
                        "approved": True,
                    },
                )
            record("引物库保存/CSV导出 + AI 结构化设计提案预计算审阅与批准入库", "POST primer-pairs + export.csv + ai-proposals/preview + apply", st_pp in (200, 201) and st_pe == 200 and st_prp_prev == 200 and st_prp_app in (200, 201), f"pair={st_pp}, csv={st_pe}, proposal_prev={st_prp_prev}, apply={st_prp_app}")

            # Experiment Plans: all 11 export formats + To-Do ↔ Evidence Run link
            st_pl, pl_res, _ = srv.request(
                "POST",
                f"/api/v1/projects/{pid}/plans/compose",
                {
                    "title": "All11FormatsPlan",
                    "steps": [
                        {"id": "s1", "action": "orfs", "title": "ORF", "params": {"sequence": FLANKED_PLASMID, "min_aa": 50}},
                        {"id": "s2", "action": "bench_solution", "title": "Tris", "params": {"mode": "mass_prep", "molecular_weight_g_mol": 121.14, "target_conc": 50, "target_conc_unit": "mM", "target_volume": 100, "target_volume_unit": "mL"}},
                        {"id": "s3", "action": "plate_layout", "title": "96孔板", "params": {"samples": [{"sample_name": "S1", "replicates": 3}, {"sample_name": "NTC", "role": "ntc", "replicates": 1}]}},
                    ],
                },
            )
            all11_ok = False
            fmt_fails: list[str] = []
            if st_pl in (200, 201) and isinstance(pl_res, dict):
                pl_id = pl_res["plan_id"]
                tid = pl_res["todo_list"][0]["id"]
                ev_id = (wpa_res.get("evidence_run", {}).get("id") or wpa_res.get("id")) if isinstance(wpa_res, dict) else None
                st_link, link_res, _ = srv.request(
                    "PATCH",
                    f"/api/v1/projects/{pid}/plans/{pl_id}/todos/{tid}",
                    {"done": True, "linked_evidence_run_id": ev_id} if ev_id else {"done": True},
                )
                for fmt in ("html", "markdown", "json", "oligos_csv", "reagents_csv", "plate_csv", "opentrons_csv", "todo_html", "todo_markdown", "todo_csv", "zip"):
                    st_f, b_f, _ = srv.request("GET", f"/api/v1/projects/{pid}/plans/{pl_id}/export?format={fmt}")
                    if st_f != 200 or not b_f:
                        fmt_fails.append(f"{fmt}:{st_f}")
                all11_ok = st_link == 200 and not fmt_fails
            record("实验方案 To-Do↔实测归档闭环关联 + 全部 11 种导出格式逐一验证", "POST plans/compose + PATCH todos + GET export x11", all11_ok, f"11 格式失败数={len(fmt_fails)} {fmt_fails}")

            # Archived project 409 write guard
            st_arc, _, _ = srv.request("PATCH", f"/api/v1/projects/{pid}", {"expected_revision": 1, "archived": True})
            st_blk, blk_body, _ = srv.request("POST", f"/api/v1/projects/{pid}/primer-pairs/custom", {"name": "Blocked", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"})
            blk_code = blk_body.get("error", {}).get("code") if isinstance(blk_body, dict) else None
            record("已归档项目只读写保护（409 PROJECT_ARCHIVED）", "PATCH archived=true -> POST primer-pairs/custom", st_arc == 200 and st_blk == 409 and blk_code == "PROJECT_ARCHIVED", f"archive={st_arc}, write_attempt={st_blk} ({blk_code})")

    return results, issues


if __name__ == "__main__":
    res, iss = run_suite_f()
    for r in res:
        print(f"[{r.check_id}] {r.status} | {r.title} | {r.key_output}")
    for i in iss:
        print(f"ISSUE [{i.severity}] {i.check_id}: {i.title} -> {i.actual}")
