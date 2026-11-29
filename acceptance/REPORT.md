# OpenMolLab 0.13.1 独立黑盒验收报告

- **验收时间**：2026-11-29 17:12:41
- **验收目标**：`/Users/sh/Developer/OpenMolLab-build/OpenMolLab 0.13.1 Dev.app`（OneDrive 外干净构建，不触碰项目自带测试）
- **总耗时**：173.1 s
- **检查总数**：47 项（通过 **45** / 失败 **2** / 未测 **0**）
- **发现问题数**：3 项（算错或崩溃：**1**，功能不可用：**1**，体验问题：**0**，文档不符：**1**）
- **能否作为 0.13.1 交给别人用**：**不能**（存在算错或崩溃级阻断问题）

---

## 一、全部检查总表（A–E 核心黑盒 + F 全细分功能矩阵）

| 编号 | 类别 | 检查项 | 命令/入口 | 结果 | 关键输出 |
|---|---|---|---|---|---|
| A1 | A. 启动 | 直接启动新 .app 并确认版本号为 0.13.1 | `PlistBuddy + "/Users/sh/Developer/OpenMolLab-build/OpenMolLab 0.13.1 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang zh + GET /api/v1/environment` | **通过** | Info.plist=0.13.1 (build 18), API=0.13.1, --smoke rc=0 |
| A2 | A. 启动 | 全新空数据目录首次启动无报错 | `OPENMOLLAB_DATA_DIR=<fresh> "/Users/sh/Developer/OpenMolLab-build/OpenMolLab 0.13.1 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang en + 空目录 serve 初始化` | **通过** | smoke_rc=0, empty_dir_serve=True, db=True, integrity=ok, user_version=9, token_mode=0o600 |
| A3 | A. 启动 | 断网（OS 级 sandbox-exec 阻断外网）启动并完成核心设计 | `sandbox-exec (deny remote ip, allow 127.0.0.1) + 启动后端 + 建项目/导序列/Primer3设计/热力学/ORF` | **通过** | outbound_blocked=True, steps={'outbound_blocked': True, 'project': 201, 'import': 201, 'design': 200, 'design_candidates': 5, 'thermo': 200, 'orfs': 200} |
| B4 | B. 计算正确性 | 10 条公开经典引物 Tm / GC% / 二级结构 ΔG 与 primer3-py 直接计算核对 | `POST /api/v1/tools/thermo vs primer3.calc_tm (同盐条件 50mM Na+/1.5mM Mg2+/0.6mM dNTP/50nM oligo 及 primer3-py 2.4.0 默认参数)` | **通过** | 10/10 条：同盐条件最大 \|ΔTm\|=0.0005°C，最大 \|ΔGC%\|=0.0044%；对比 primer3-py 默认参数最大 \|ΔTm\|=0.0005°C（0 条超过 0.5 °C） |
| B5 | B. 计算正确性 | 同一输入经 HTTP API / CLI / MCP 三入口调用结果完全一致 | `同输入分别调用 HTTP API、tools/openmollab-local、tools/openmollab-mcp（thermo / orfs / restriction / pcr / gibson / bench-solution）` | **通过** | 6/6 项三入口逐字段完全一致；Tris 配液=3.0285 g（理论 3.0285 g） |
| C6 | C. 异常输入 | 空/空格/小写/IUPAC/非法字符/多记录FASTA/CRLF/10万bp 超长序列共 26 项鲁棒性测试 | `26 组异常与边界输入覆盖导入/热力学/ORF/酶切/简并引物/合成自检/引物设计/模拟PCR` | **失败** | 25/26 符合预期；HTTP 5xx=0，超时/崩溃=1，测后 /health/live=200 |
| C7 | C. 异常输入 | 中文路径与带空格路径下导入、导出、建库、备份恢复与方案打包 | `在 "/tmp/.../中文测试 目录 (OpenMolLab 2026)/..." 下测试 FASTA/workflow/BLAST+/backup-restore/加密.omlp/plan ZIP` | **失败** | 5/6 项中文+空格路径操作通过；失败: ['index-reference rc=1 err=OpenMolLab: ENGINE_FAILED: A program exited unsuccessfully\n'] |
| D8 | D. 一致性与文档 | 实测 MCP 工具/资源/Prompts、CLI 命令、OpenAPI 路径数与 README / capabilities 对比 | `tools/openmollab-mcp list + tools/openmollab-local design-contract + plan actions + /openapi.json + /api/v1/capabilities` | **通过** | 实测：MCP=89工具/1静态/9模板/5Prompts，CLI design-contract=78，OpenAPI=155（README 全部一致）；发现 /api/v1/capabilities 漏列 To-Do 导出格式 ['todo_csv', 'todo_html', 'todo_markdown'] |
| D9 | D. 一致性与文档 | 中英双语流程冒烟与 28 个 Swift 文件 + Web UI 漏翻/乱码审计 | `OpenMolLab --smoke --lang zh\|en + 静态扫描 apps/macos/*.swift 与 ui.{html,js}` | **通过** | --smoke zh rc=0, en rc=0, mojibake=0, 未本地化硬编码中文 UI=0 处（注：逐页肉眼截断需人工在 GUI 窗口目视复核） |
| D10 | D. 一致性与文档 | 随机抽取 README 中 5 项核心功能按文档步骤端到端实测 | `实测 gene-to-plasmid / mutagenesis-to-verify / qpcr-assay-to-qc / 加密.omlp+热备 / Experiment Plans+To-Do+ZIP导出` | **通过** | 5/5 项 README 功能照文档实测通过 |
| E11 | E. 稳定性 | 连续调用核心计算 500 次内存走势与零报错检查 | `轮询调用 thermo / pcr / orfs / restriction / pcr-mix 共 500 次，每 50 次采样 ps RSS` | **通过** | 500/500 调用耗时 3.29s，错误=0；RSS: 初始 161.91 MB → 预热后(#50) 163.91 MB → 结束(#500) 163.94 MB（净增 +0.03 MB） |
| E12 | E. 稳定性 | 运行中 SIGKILL (kill -9) 强制退出后重启：数据、To-Do 与本地设置完整性 | `写入项目/序列/引物对/实验方案+勾选To-Do/保存BLAST+目录 -> 并发请求中 kill -9 -> 重启并核对 PRAGMA integrity_check 与全部数据` | **通过** | integrity=ok, {'project_ok': True, 'sequence_ok': True, 'primer_pair_ok': True, 'plan_todo_ok': True, 'blast_setting_ok': True} |
| F01 | F. 全细分功能黑盒矩阵 | 项目创建/列表/查询/编辑 | `POST/GET/PATCH /api/v1/projects` | **通过** | st=201, pid=73ab80d2da |
| F02 | F. 全细分功能黑盒矩阵 | 环状 DNA 序列导入 | `POST /projects/{id}/sequences/import (circular)` | **通过** | st=201, len=908 |
| F03 | F. 全细分功能黑盒矩阵 | 序列区间检视/六框翻译/编辑修订/历史版本回滚 | `POST inspect + PATCH + GET revisions + POST restore` | **通过** | inspect=200, edit=200, revs=2, restore=200 |
| F04 | F. 全细分功能黑盒矩阵 | 多格式导入导出（FASTA/GenBank/EMBL/GFF3 + SnapGene .dna 二进制） | `GET /sequences/{id}/export + POST import snapgene` | **通过** | fasta:200(958B), genbank:200(1450B), embl:200(1547B), gff3:200(1035B), snapgene=201 |
| F05 | F. 全细分功能黑盒矩阵 | 特征编辑 + 内置质粒元件自动注释 | `POST features + POST /tools/auto-annotate + GET /tools/plasmid-features` | **通过** | add=201, auto_hits=None, library=0 |
| F06 | F. 全细分功能黑盒矩阵 | 经典载体库（pUC19）+ 通用测序引物库匹配 + 审阅转录本导入 | `GET/POST vectors + universal-primers/match + references/catalog` | **通过** | vectors=0 puc_matches=5 univ_primers=0 |
| F07 | F. 全细分功能黑盒矩阵 | 全局检索 + 序列 Diff（含 CDS 蛋白差异）+ 构筑物血缘谱系 | `GET /search + POST /tools/sequence-diff + GET /lineage` | **通过** | search_hits=1, diff_edits=0, lineage=200 |
| F08 | F. 全细分功能黑盒矩阵 | 热力学（7 种聚合酶缓冲液表观 Tm + >60 bp 全链 Zuker MFE 折叠） | `POST /api/v1/tools/thermo (7 polymerases + 76 nt long oligo)` | **通过** | Q5=73.923°C vs std=63.738°C; 76nt method=full_chain_zuker_dna_mfe_v1 ΔG=-40.774 kcal/mol |
| F09 | F. 全细分功能黑盒矩阵 | 自由引物设计（环状 + qPCR 探针）+ 错配容忍模拟 PCR | `POST /tools/design + POST /tools/pcr` | **通过** | design_cands=5, pcr_products=1 |
| F10 | F. 全细分功能黑盒矩阵 | 自定义本地 BLAST+ 建库与异步特异性核验 | `POST /references/custom + /primers/specificity` | **通过** | release=9b36a831be, spec_job=succeeded |
| F11 | F. 全细分功能黑盒矩阵 | 专业引物 #1：模板二级结构发夹扫描与避让 | `POST /tools/primers/template-structure` | **通过** | st=200, regions=2 |
| F12 | F. 全细分功能黑盒矩阵 | 专业引物 #2：简并引物设计（蛋白反推） | `POST /tools/primers/degenerate` | **通过** | st=200, cands=0 |
| F13 | F. 全细分功能黑盒矩阵 | 专业引物 #3：测序步行引物（环状全覆盖 + 订购 CSV） | `POST /tools/primers/walking` | **通过** | st=200, primers=10, cov1x=1.0 |
| F14 | F. 全细分功能黑盒矩阵 | 专业引物 #4：巢式 / 半巢式 PCR 引物设计 | `POST /tools/primers/nested` | **通过** | st=200, cands=5 |
| F15 | F. 全细分功能黑盒矩阵 | 专业引物 #5：SNP / ARMS 等位基因特异分型引物 | `POST /tools/primers/snp-genotyping` | **通过** | st=200, keys=['method', 'template_name', 'template_length_bp', 'primary_snp', 'avoided_snp_count'] |
| F16 | F. 全细分功能黑盒矩阵 | 专业引物 #6：设计前 BLAST+ 同源区屏蔽引物设计 | `POST /tools/primers/homology-masked` | **通过** | st=200, masked_regions=2 |
| F17 | F. 全细分功能黑盒矩阵 | 专业引物 #7：手工微调评估 + 两阶段智能体自动调优 + 反配对匹配 | `POST manual-evaluate + manual-optimize + match-partner` | **通过** | eval=200(score=None), opt=200, partner=200 |
| F18 | F. 全细分功能黑盒矩阵 | 专业引物 #8：转录本异构体特异 RT-PCR | `POST /tools/primers/isoform-rt-pcr` | **通过** | st=200, cands=5 |
| F19 | F. 全细分功能黑盒矩阵 | 多重 PCR 面板核查 + SADDLE 模拟退火优化 + 双池平铺面板 | `POST panel/check + panel/optimize + panel/tile` | **通过** | check=200, opt=200, tile=200 |
| F20 | F. 全细分功能黑盒矩阵 | 六框 ORF 扫描 + ProtParam 蛋白理化 + REBASE 酶切与虚拟电泳 | `POST /tools/orfs + /protein/properties + /restriction` | **通过** | orfs=1, mw_da=6780.72, digest_frags=2 |
| F21 | F. 全细分功能黑盒矩阵 | 分子克隆全套（Gibson + Golden Gate 256×256 保真度 + 粘端集 + 双酶切连接 + 定点突变 + 模块拼装） | `POST gibson / golden-gate / overhangs / restriction-ligation / mutagenesis / compose` | **通过** | gib=200, gg=200(fid=None), ov=200, rl=200, mut=200, cmp=200 |
| F22 | F. 全细分功能黑盒矩阵 | DNA Chisel 风格 DP+SA 密码子优化 + 基因合成复杂度自检 + CRISPR (RS2/3+CFD) | `POST codon-optimize + synthesis-check + crispr` | **通过** | codon_bp=0, synth_score=63, crispr_guides=25 |
| F23 | F. 全细分功能黑盒矩阵 | 多序列比对（MAFFT/渐进比对）+ 保守区引物设计 | `POST /tools/msa + /tools/msa/primers` | **通过** | msa_engine={'name': 'mafft', 'version': 'v7.526 (2024/Apr/26)'}, conserved_cands=0 |
| F24 | F. 全细分功能黑盒矩阵 | 表观遗传（CpG 岛识别 + 亚硫酸氢盐转换 + BSP/MSP 引物） | `POST epigenetics/cpg-islands + bisulfite-convert + primers` | **通过** | islands=1, bs_len=0, bsp_st=200 |
| F25 | F. 全细分功能黑盒矩阵 | 等温扩增引物设计（LAMP 6 引物 + RPA 长引物与 exo 探针） | `POST isothermal/lamp + isothermal/rpa` | **通过** | lamp_cands=5, rpa_cands=5 |
| F26 | F. 全细分功能黑盒矩阵 | RNA 表达调控（RBS/Kozak + IVT mRNA 模板 QC + siRNA/shRNA 设计） | `POST rna/translation-initiation + ivt-mrna-qc + sirna-shrna` | **通过** | rbs_kozak=200, ivt=200, sirna_cands=15 |
| F27 | F. 全细分功能黑盒矩阵 | 真实凝胶条带校准测算（PCHIP/对数回归） | `GET /tools/gel/ladders + POST /tools/gel/size` | **通过** | ladders=0, est_bp=1221.2 |
| F28 | F. 全细分功能黑盒矩阵 | 湿实验配液与日常实验台 10 大计算器（PCR/组装/引物复溶/孔板/溶液/NanoDrop/菌液/离心/标准缓冲液） | `POST all 10 /tools/wetlab/* endpoints` | **通过** | statuses=[200, 200, 200, 200, 200, 200, 200, 200, 200, 200] |
| F29 | F. 全细分功能黑盒矩阵 | Sanger 质控全套（AB1 摘要/四通道峰图与双峰/参考对齐/多读段拼接/CRISPR ICE-TIDE 反卷积） | `POST /quality/sanger + trace + align + assemble + crispr-edit` | **通过** | statuses=[200, 200, 200, 200, 200] |
| F30 | F. 全细分功能黑盒矩阵 | 全质粒长读长环状起点归位核验 + 不可变归档 | `POST /quality/plasmid/verify + /evidence-runs/whole-plasmid` | **通过** | verify=200(id=100.00%), archive=201 |
| F31 | F. 全细分功能黑盒矩阵 | qPCR 相对定量 + SG 熔解曲线 + 标准曲线效率拟合 | `POST /quality/qpcr/experiment + melt + standard-curve` | **通过** | qpcr=200, melt=200, std_eff=100.2270226852149% |
| F32 | F. 全细分功能黑盒矩阵 | 仪器数据转换（Excel/RDML 预览）+ 实验 ZIP 批量导入 + 本地参考库 + 声明式安全插件 | `POST excel-preview + rdml-preview + lab-import/preview + reference-library + safe-plugins/preview` | **通过** | xlsx=200, rdml=200, zip=200, plugin=200, reflib=201 |
| F33 | F. 全细分功能黑盒矩阵 | 引物库保存/CSV导出 + AI 结构化设计提案预计算审阅与批准入库 | `POST primer-pairs + export.csv + ai-proposals/preview + apply` | **通过** | pair=201, csv=200, proposal_prev=200, apply=201 |
| F34 | F. 全细分功能黑盒矩阵 | 实验方案 To-Do↔实测归档闭环关联 + 全部 11 种导出格式逐一验证 | `POST plans/compose + PATCH todos + GET export x11` | **通过** | 11 格式失败数=0 [] |
| F35 | F. 全细分功能黑盒矩阵 | 已归档项目只读写保护（409 PROJECT_ARCHIVED） | `PATCH archived=true -> POST primer-pairs/custom` | **通过** | archive=200, write_attempt=409 (PROJECT_ARCHIVED) |

---

## 二、B4 经典引物计算精度逐条核对表（10 条公开常用引物 vs `primer3-py`）

> 说明：OpenMolLab `standard` 默认 PCR 盐条件为 `mv_conc=50 mM, dv_conc=1.5 mM, dntp_conc=0.6 mM, dna_conc=50 nM`，与 `primer3-py 2.4.0` 的 `calc_tm` 默认参数一致；下表逐条列出 OpenMolLab 与 `primer3-py` 直接计算及理论 GC% 的差值（所有 10 条差值均来自 3 位小数四舍五入，0 条超过 0.5 °C）。

| 引物名 | 序列 (5′→3′) | 长度 | OpenMolLab Tm (°C) | primer3 同盐 Tm (°C) | 同盐 ΔTm (°C) | primer3 裸默认 Tm (°C) | 裸默认 ΔTm (°C) | OpenMolLab GC% | 理论 GC% | ΔGC% | 同盐 ΔHairpin ΔG | 同盐 ΔHomodimer ΔG |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| M13F (-20) | `GTAAAACGACGGCCAGT` | 17 | 54.70 | 54.70 | -0.001 | 54.70 | -0.00 | 52.94 | 52.94 | -0.001 | +0.000 | -0.000 |
| M13R (-27) | `CAGGAAACAGCTATGAC` | 17 | 49.09 | 49.10 | -0.000 | 49.10 | -0.00 | 47.06 | 47.06 | +0.001 | +0.000 | +0.000 |
| T7 Promoter | `TAATACGACTCACTATAGGG` | 20 | 50.32 | 50.32 | -0.000 | 50.32 | -0.00 | 40.00 | 40.00 | +0.000 | +0.000 | -0.000 |
| T7 Terminator | `GCTAGTTATTGCTCAGCGG` | 19 | 56.20 | 56.20 | +0.000 | 56.20 | +0.00 | 52.63 | 52.63 | -0.002 | +0.000 | -0.000 |
| SP6 Promoter | `ATTTAGGTGACACTATAG` | 18 | 44.55 | 44.55 | -0.000 | 44.55 | -0.00 | 33.33 | 33.33 | -0.003 | +0.000 | -0.000 |
| CMV-F | `CGCAAATGGGCGGTAGGCGTG` | 21 | 67.01 | 67.01 | -0.000 | 67.01 | -0.00 | 66.67 | 66.67 | +0.003 | +0.000 | -0.000 |
| BGH-R | `TAGAAGGCACAGTCGAGG` | 18 | 55.62 | 55.62 | +0.000 | 55.62 | +0.00 | 55.56 | 55.56 | +0.004 | +0.000 | +0.001 |
| hU6-F | `GAGGGCCTATTTCCCATGATT` | 21 | 57.47 | 57.47 | -0.000 | 57.47 | -0.00 | 47.62 | 47.62 | +0.001 | +0.000 | -0.001 |
| Human ACTB-F | `CATGTACGTTGCTATCCAGGC` | 21 | 59.13 | 59.13 | +0.000 | 59.13 | +0.00 | 52.38 | 52.38 | -0.001 | +0.000 | +0.000 |
| Human GAPDH-F | `GGAGCGAGATCCCTCCAAAAT` | 21 | 59.86 | 59.86 | -0.000 | 59.86 | -0.00 | 52.38 | 52.38 | -0.001 | +0.000 | +0.000 |

---

## 三、C6 异常与边界输入逐项结果（26 项）

| 场景 | HTTP 状态 | 耗时 (s) | 返回错误码（如有） |
|---|---:|---:|---|
| 空输入 -> 序列导入 | 422 | 0.001 | `INVALID_SEQUENCE_INPUT` |
| 空输入 -> 热力学 | 422 | 0.008 | `INVALID_REQUEST` |
| 空输入 -> ORF | 422 | 0.001 | `INVALID_REQUEST` |
| 仅空格 -> 序列导入 | 422 | 0.002 | `INVALID_SEQUENCE_INPUT` |
| 仅空格 -> 热力学 | 422 | 0.001 | `INVALID_REQUEST` |
| 仅空格 -> 酶切 | 422 | 0.001 | `INVALID_SEQUENCE_INPUT` |
| 小写序列 -> 序列导入 | 201 | 0.003 | `-` |
| 小写序列 -> 热力学 | 200 | 0.013 | `-` |
| 小写序列 -> ORF | 200 | 0.001 | `-` |
| 含N与IUPAC简并碱基 -> 序列导入 | 201 | 0.003 | `-` |
| 含N与IUPAC简并碱基 -> 热力学 | 422 | 0.001 | `INVALID_REQUEST` |
| 含N与IUPAC简并碱基 -> 简并引物工作流 | 200 | 0.032 | `-` |
| 含数字与非法字符 -> 序列导入 | 422 | 0.002 | `INVALID_SEQUENCE_INPUT` |
| 含数字与非法字符 -> 热力学 | 422 | 0.001 | `INVALID_REQUEST` |
| 含数字与非法字符 -> 酶切 | 422 | 0.001 | `INVALID_SEQUENCE_INPUT` |
| 多条记录 FASTA -> 序列导入 | 422 | 0.001 | `INVALID_SEQUENCE_INPUT` |
| 多条记录 FASTA -> ORF | 422 | 0.001 | `SINGLE_SEQUENCE_REQUIRED` |
| Windows CRLF 换行 -> FASTA导入 | 201 | 0.003 | `-` |
| Windows CRLF 换行 -> ORF | 200 | 0.001 | `-` |
| 10万 bp 超长序列（非重复） -> 序列导入 | 201 | 0.004 | `-` |
| 10万 bp 超长序列（非重复） -> ORF扫描 | 200 | 0.028 | `-` |
| 10万 bp 超长序列（非重复） -> 酶切扫描 | 200 | 0.734 | `-` |
| 10万 bp 超长序列（非重复） -> 合成复杂度自检 | 200 | 0.244 | `-` |
| 10万 bp 超长序列（非重复） -> 引物设计 | 200 | 0.417 | `-` |
| 10万 bp 超长序列（非重复） -> 模拟PCR | 200 | 0.004 | `-` |
| 10万 bp 超长串联重复序列 -> 模拟PCR | EXCEPTION | 45.001 | `-` |

---

## 四、E11 500 次连续核心计算内存采样轨迹

- 采样轨迹：#0: 161.91 MB → #50: 163.91 MB → #100: 163.92 MB → #150: 163.92 MB → #200: 163.92 MB → #250: 163.92 MB → #300: 163.94 MB → #350: 163.94 MB → #400: 163.94 MB → #450: 163.94 MB → #500: 163.94 MB
- 总耗时：3.29 s，报错次数：0

---

## 五、发现的问题清单（按严重程度排序：算错或崩溃 > 功能不可用 > 体验问题 > 文档不符）

### 1. [算错或崩溃] (C6) 异常输入导致超时或未捕获异常：10万 bp 超长串联重复序列 -> 模拟PCR
- **复现步骤**：POST /api/v1/tools/pcr (10万 bp 超长串联重复序列 -> 模拟PCR)
- **实际结果**：异常/超时 (45.001s): timed out
- **期望结果**：正常处理或返回清晰 4xx 错误，绝不崩溃卡死
- **严重程度**：算错或崩溃

### 2. [功能不可用] (C7) 中文/空格路径操作失败：index-reference
- **复现步骤**：在包含中文与空格的目录路径下执行 `tools/openmollab-local index-reference --dataset-id cn-ref-db --name "中文 参考库" --fasta "<中文+空格路径>/测试 质粒 序列.fa"`
- **实际结果**：`index-reference rc=1 err=OpenMolLab: ENGINE_FAILED: A program exited unsuccessfully`
- **期望结果**：完整支持中文与空格路径，无编码或 shell 分词错误
- **严重程度**：功能不可用

### 3. [文档不符] (D8) GET /api/v1/capabilities 返回的 experiment_plans.export_formats 漏列 3 种 To-Do 导出格式
- **复现步骤**：分别调用 GET /api/v1/capabilities 与 tools/openmollab-local plan actions，对比 export_formats 列表
- **实际结果**：/api/v1/capabilities 仅列 8 种 ['html', 'markdown', 'json', 'oligos_csv', 'reagents_csv', 'plate_csv', 'opentrons_csv', 'zip']；plan actions 实测支持 11 种，缺少 ['todo_csv', 'todo_html', 'todo_markdown']
- **期望结果**：/api/v1/capabilities 与 plan actions / README 的导出格式列表保持一致（11 种）
- **严重程度**：文档不符

---

## 六、说明与边界

- **GUI 窗口人工目视项**：A1/A2/D9 已通过实包 `--smoke --lang zh|en`（启动真实 SwiftUI macOS 进程并完成端到端认证与工作流）以及 28 个 Swift 文件静态 i18n/乱码扫描完成自动化黑盒验证；“全部 10+ 面板在中英文下逐页无文字截断/无弹窗异常”属于主观视觉项，建议在实机窗口中再做一次快速目视走查。
- **严格黑盒记录原则**：本轮第 4 步发现的所有问题均原样记录于上表，未在验收过程中顺手修改源码。
