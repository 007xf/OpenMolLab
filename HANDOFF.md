# OpenMolLab 开发交接

**接手基线：0.13.1，2026-11-30（里程碑 M1–M8 + 3 条端到端自动流水线 + M5 开源合规审计与零成本分发 + 全模块离线 CLI/MCP 控制、持久化实验方案中心 `Experiment Plans`、可勾选持久化 To-Do 清单与实测归档闭环 + 120 fps Metal 缓存图谱缩放平移、线性图谱缩放不变折线标注、字节级缓存加速平滑双链序列滚动与全应用常规尺寸按钮/字号统一 + 多场景端到端 QA 21 项缺陷 F01–F21 闭环修复 + 10 篇已发表论文 9 套件 41/41 真实数据全流程复现与 5 项真实数据边界修复 RP-01～RP-05 + 生命周期看门狗/原生应用图标/浅色模式对比度与显式错误横幅治理 + 47/47 独立黑盒验收 + 309/309 自动化测试全通过）。** 当前开发工作目录已从 OneDrive 迁至本地 **`~/Developer/OpenMolLab`**（避免 OneDrive 按需文件回收 `.app` 内嵌 Python 文件；已初始化**仅本地 Git 仓库**，无 remote，不推送 GitHub，待全部收尾后再按需归档回 OneDrive）。当前唯一现行应用是 **`OpenMolLab 0.13.1 Dev.app`**（build `18`，独立开发工作区 `~/.local/share/openmollab-dev-0.13`；旧版 `0.8.0`–`0.13.0 Dev.app` 及旧版 `10`–`14` 验收文档已清理）。不要把 `.app` 当源码修改；未经用户验收和明确同意，不发布 GitHub、不上传数据、不触碰生产 LIMS。

## 产品目标

打造**本地优先、开源、零成本分发、中英双语、人机共用的综合分子生物学平台（macOS 原生客户端 + 现代确定性生信引擎 + 端到端自动流水线 + 标准本地 MCP / AI 代理生态）**。人和 AI 代理通过共享本地 SQLite 工作区读写同一个项目、序列、引物库、实验方案、待办清单、实验归档与报告，不做两套产品。所有科学计算由确定性本地引擎完成（Primer3、`primer3-py`、SantaLucia 2004 Zuker 长链折叠、Pryor 2020 256×256 Golden Gate 实测矩阵、Doench 2016 CFD + RS2/3 CRISPR 评分、DNA Chisel 风格 DP+SA 密码子优化、MAFFT/MUSCLE/UPGMA 多序列比对、SADDLE 多重 PCR 优化、全质粒长读长环状起点归位核验、表观遗传 BSP/MSP、等温 LAMP/RPA、RNA 调控 RBS/Kozak/IVT/siRNA、真实电泳凝胶校准测算、日常实验台计算器、在线 SQLite 轮转热备与 `scrypt` + `AES-256-GCM` `.omlp` 加密项目包、3 条端到端自动流水线 `gene-to-plasmid` / `mutagenesis-to-verify` / `qpcr-assay-to-qc`、Biopython/REBASE、本地 BLAST+），预测结果与湿实验验证严格区分（`validation: untested`），默认 100% 离线运行。

## 从这里开始

1. 先读本文件、[项目代理约定](AGENTS.md)、[架构地图与治理基线](docs/architecture/ARCHITECTURE_MAP.md)、[依赖与许可审计说明](services/api/DEPENDENCIES.md)、[零成本发布与 Gatekeeper 指引](docs/RELEASING.md)、[架构决策记录（ADR 0001–0012）](docs/adr/)、[0.12.0 验收记录](15%20OpenMolLab%200.12.0%20端到端流水线、开源合规与零成本分发验收.md)、[终端工作流](docs/AGENT-WORKFLOW.md) 与 [AI CLI 与 MCP 指南](docs/AI-CLI.md)。
2. 当前主入口：
   - **原生客户端**：`OpenMolLab 0.13.1 Dev.app`（build `18`，`28` 个 Swift 文件）：
     - 首次启动自动检测系统语言（中文系统用中文、非中文全用 English），中英切换与本地 BLAST+ 离线配置收敛在 **设置 / Settings (`⌘,`)**；亦支持 `--lang zh|en` 与 `OPENMOLLAB_LANG=zh|en`。
     - 内置全套原生 macOS 菜单栏与通用快捷键：`⌘/`、`⌘N`/`⌘O`/`⇧⌘V`/`⌘S`/`⇧⌘E`/`⌘W`/`⌘F`/`⌘K`/`⌥⌘S`/`⌥⌘I`/`⌥⌘T`/`⌘+`/`⌘-`/`⌘0`/`⌘R`/`⌘1`–`⌘5`。
     - **环状/线性质粒图谱与双链序列视图**（已拆分为 `SequenceViewer.swift`、`PlasmidMapView.swift`、`SequenceOverlaysView.swift`）：支持 120 fps Metal 缓存缩放平移与 AppKit 原生双指滚轮/拖拽交互、线性图谱箭头轨道与折线引出标签解耦（缩放不变排版）、双击一键复原、键盘 `←`/`→` 切换特征；双链 6 框序列视图采用 `DoubleStrandSeqCache` 字节数组缓存 + `FastSeqCodec` 64 项查表翻译 + $O(1)$ 区间高亮 + `Equatable` 行视图（彻底消除长序列滚动卡顿），支持**跨碱基/跨行拖拽框选（Drag-to-Select）**并一键设为设计目标或复制 DNA。
     - **8 项专业引物工作流与手工微调（`WorkflowSubMode` 8 个子模式：`primer_workflows.py` 7 项［9 条路由］+ `isoform_pcr.py` 1 项）**：其中手工微调采用 Primer Premier 6 风格，支持 **「单侧微调 / 双侧联动 F+R」** 双序列条实时滑移与 `±1 bp` 伸缩、实时显示产物长度 / Pair ΔTm / 异二聚体 ΔG / 推荐退火 Ta、多步撤销（Undo）与一键还原（Reset）、两阶段确定性本地智能体一键调优（F/R 均可单独调优）、反配对候选一键载入双侧微调，以及**一键存入项目引物库**。
     - **实验方案中心、待办与实测闭环 (`⌘5`)**：实时读取 AI CLI / MCP / 自动流水线写入本地 SQLite 的全套实验方案，内置极简按阶段分组、持久化勾选的 **实验待办清单（To-Do Checklist）**，支持将任意待办项**关联至项目已归档的 Sanger / 全质粒 / qPCR 实测记录**（并在 HTML/Markdown/CSV 导出中自动带出验证徽章），支持 App 内**零浏览器原生分页打印与直接导出 PDF**，以及 `.zip` 完整分发包、HTML、Markdown、JSON、引物 CSV、配液 CSV、孔板 CSV、Opentrons CSV 与 To-Do HTML/MD/CSV。
     - **全应用可读化与视觉规范**：全部 22 个弹窗与工作台标签页统一可读字号、顶部对齐、防跳行工具栏与常规尺寸操作按钮（清零 `.controlSize(.mini)`），全部视图采用结构化展示并将共享 `RawJSONDisclosure`（带一键复制 JSON）固定在滚动区外；空状态统一使用 `ReadableEmptyState`，设计工作台右上角「演示」菜单支持一键填充或清空演示结果；全应用 KPI 指标卡统一固定高度居中、并排二级结构框等高等宽；配备 80 ms 极速原生无焦点悬浮提示 `InstantTooltipController`（全局 `NSInitialToolTipDelay = 150` ms）。
   - **零成本离线 DMG 打包**：`tools/build-dmg.sh "OpenMolLab 0.13.1 Dev.app" /tmp/OpenMolLab-0.13.1-arm64.dmg`（基于系统内置 `hdiutil` 生成 UDZO 压缩 DMG，内含 `.app`、`/Applications` 软链、中英双语 `README-FIRST-OPEN.txt`、`LICENSE-GPL-3.0.txt`、`LICENSE-MIT-SOURCE.txt`、`THIRD_PARTY_NOTICES.md` 与双语 `LICENSE-DISTRIBUTION-NOTICE.txt`，全程采用开源 `ad-hoc` 签名，不使用付费 Apple Developer ID 签名或公证）。
   - **本地 MCP Server（`89` 工具 + `1` 静态资源 + `9` 资源模板 + `5` SOP Prompts，JSON-RPC 2.0 over stdio）**：`tools/openmollab-mcp`（直接 `exec` 委托至 `tools/openmollab-local mcp "$@"`，自动优先使用 `0.13.1 Dev.app` 内嵌 Python 3.13 运行时；含 `compose_experiment_plan`、`update_plan_todo`（支持 `linked_evidence_run_id` / `clear_evidence_link`）、`optimize_manual_primer`、`run_pipeline` 等）。
   - **主终端工作流与全模块自由设计 CLI（`design-contract` `78` 个契约命令，含提案审阅共 `80` 个设计命令）**：`tools/openmollab-local`（含 `plan compose/from-pipeline/create/list/get/export/delete/actions/todo-toggle[--evidence-run-id|--unlink-evidence]/todo-add`、`optimize-primer`、`primer-pairs`、`sanger-trace`、`qpcr-analyze`、`environment`、`doctor`、`workflow` 等；离线脚本 `tools/openmollab-ai` 需使用打包 Python 运行时调用）。
3. 改动源码前先跑下方快速验证；所有 QA 与测试输出写入 `/tmp` 新建临时目录并在验收后清理，**不要**污染 `~/.local/share/openmollab-dev-*` 或在 `services/api/` 内遗留 `.venv`。

```zsh
# 1. 验证 0.13.1 内嵌 MCP Server 与 CLI（零联网、临时目录）
qa=$(mktemp -d /tmp/openmollab-handoff.XXXXXX)
OPENMOLLAB_DATA_DIR="$qa/cli-ws" tools/openmollab-local doctor
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | \
  OPENMOLLAB_DATA_DIR="$qa/mcp-ws" tools/openmollab-mcp
OPENMOLLAB_DATA_DIR="$qa/workspace" tools/openmollab-local design-contract
OPENMOLLAB_DATA_DIR="$qa/workspace" tools/openmollab-local workflow examples/qpcr-batch-a.json \
  --project-name "Handoff synthetic QC" --out-dir "$qa/result"

# 2. 在临时虚拟环境跑全仓库 Lint + Mypy + 完整测试套（含架构契约、Swift 5 类型检查与真实 BLAST+ 2.17.0 / MAFFT）
export UV_PROJECT_ENVIRONMENT="$qa/test-venv"
export OPENMOLLAB_BLAST_BIN_DIR="$HOME/.local/share/openmollab-tools/blast-2.17.0/bin"
(cd services/api && uv sync --locked --python 3.13 --extra engines && \
  uv run --no-sync ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/openmollab-ai && \
  uv run --no-sync mypy openmollab && \
  uv run --no-sync pytest -q)
unset UV_PROJECT_ENVIRONMENT

# 3. 验证当前 0.13.1 Dev.app 签名、离线 DMG 打包与中英双语原生冒烟
codesign --verify --strict "OpenMolLab 0.13.1 Dev.app"
tools/build-dmg.sh "OpenMolLab 0.13.1 Dev.app" "$qa/OpenMolLab-0.13.1-arm64.dmg"
OPENMOLLAB_DATA_DIR="$qa/smoke-zh" OPENMOLLAB_BLAST_BIN_DIR="$OPENMOLLAB_BLAST_BIN_DIR" \
  "OpenMolLab 0.13.1 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang zh
OPENMOLLAB_DATA_DIR="$qa/smoke-en" OPENMOLLAB_BLAST_BIN_DIR="$OPENMOLLAB_BLAST_BIN_DIR" \
  "OpenMolLab 0.13.1 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang en
rm -rf "$qa"
```

> **重要工程约束（已全部转化为 `services/api/tests/test_architecture.py`、`test_r5_baseline.py`、`test_m5_distribution.py` 与 CI 机检守卫）：**
> - **严格无环分层 DAG**：禁止任何循环依赖（含相对、绝对与函数内延迟导入），禁止任何跨模块私有符号（`_`）访问。Layer 0（`schema`, `storage`, `bio`, `sequence_models`, `processes`）与 Layer 1（`cds`, `thermo`, `package_crypto`）不得向上导入领域模块；`project_exchange` 仅允许 `app` 导入（ADR-0007）；`design_cli` 与 `mcp_server` 互相隔离；`design_studio` 仅允许 `app` 与 `mcp_server` 导入。
> - **核心能力单一事实来源（SSOT）与许可边界**：
>   - `schema.py` 为 SQLite v1–v9 DDL 唯一权威源（`SCHEMA_VERSION = 9`，含 `experiment_plans` 表；新增表变更须写成增量迁移并更新 `test_next_delivery.py`）。
>   - `bio.py` 为 `reverse_complement`（IUPAC+gap）、`circular_slice`、`oligo_biophysics`、`is_gt_wobble`、`StrictModel`/`Oligo`/`LongOligo`/`OligoTail` 唯一权威源；`cds.py` 为剪接 CDS 变异注释唯一引擎；`storage.py` 为 `load_strict_json`、`spreadsheet_cell`、`attachment_response` 唯一权威源；`package_crypto.py` 为 `scrypt` + `AES-256-GCM` `.omlp` 加密唯一权威源。
>   - `thermo.py` 零例外封装全部 `primer3*` 导入（唯一强 copyleft 运行时依赖 `primer3-py==2.4.0` / `GPL-2.0-or-later`，详见 `services/api/DEPENDENCIES.md`）、长链 >60 bp 全链 Zuker MFE 折叠、聚合酶缓冲液表观 Tm 与 PCR 动力学模型、`scan_template_secondary_structures` 与 `conditions_kwargs`；禁止在 `thermo.py` 之外导入 `primer3` 或手写 `mv_conc` dict。
>   - `services/api/DEPENDENCIES.md` 必须与 `services/api/uv.lock` 全部 38 项包版本同步（受 `test_m5_distribution.py` 契约守卫）。
> - **离线与进程安全**：本机 `BLAST+` 位于 `~/.local/share/openmollab-tools/blast-2.17.0/bin`（**切勿删除**），客户端或 API 配置的本地 BLAST+ `bin` 目录按工作区持久化至 `<workspace>/local-settings.json`（`0600` 原子写入，绝不自动联网下载二进制）；可选本地 `MAFFT`（本机 `/usr/local/bin/mafft` v7.526）与 `MUSCLE v5` 通过 `processes.execute` 有界执行。子进程创建仅限 `processes`/`references`/`engines`/`terminal_workflow`，`processes.execute` 与 `references.probe` 强制注入 `BLAST_USAGE_REPORT=false`。
> - **归档写保护与备份隔离**：所有修改项目数据的写接口必须通过 `sequences.ensure_active_project` 拦截已归档项目并返回 `409 PROJECT_ARCHIVED`；自动本地热备写入工作区同级隔离目录 `<workspace>-backups`，恢复严格写入全新目录，绝不覆盖活跃工作区。
> - **macOS Xcode CLT 安全与构建同步**：本机无完整 Xcode.app（无 Swift 宏插件），SwiftUI 状态必须使用 `@ObservedObject` / `@StateObject` + `@MainActor final class ...State: ObservableObject`，**严禁使用 `@State`（用于复杂共享态）、`@Observable` 或 `#Preview` 宏**；`Client.swift` 保持 `<= 15` 个 `@Published` 属性（精细状态按域拆分至 `ClientStates.swift` 与各功能 State）。新增/删除 `apps/macos/*.swift` 时必须同步更新 `apps/macos/build.sh` 与 `tools/build-source-archive.py`；共享 JSON/ID/卡片/悬浮提示工具统一收敛在 `apps/macos/Support.swift`。
> - **Lint、类型、版本与契约同步**：`services/api/pyproject.toml` 中的 `[tool.ruff]` 为唯一 Ruff 配置（禁止影子 `ruff.toml`/`.ruff.toml`、禁止 `ignore`/`per-file-ignores`、禁止新增 `# noqa` / `# ruff: ignore` / `# type: ignore`）。`openmollab/__init__.py`、`pyproject.toml`、`uv.lock`、`openapi.json`、`apps/macos/build.sh` 版本号须同步一致；新增模块/脚本/数据/测试/文档须同步登记在 `tools/build-source-archive.py`。
> - **Web 调试页约定**：`services/api/openmollab/data/ui.html` 默认静态 HTML 须保留中文初始文案（`tests/test_operations.py` 校验 `"会话令牌" in res.text`），中英动态切换由 `ui.js`（`localStorage` 键 `openmollab.lang`）完成。
> - **切版构建约定**：验证前须保持根目录仅保留当前开发版 `.app` 并清理临时 `.venv` 与 `__pycache__`；正式切出新版本号后须同步更新 `tools/openmollab-local` 探测优先级。

## 代码地图（0.13.1 分层架构 · 69 Python + 28 Swift）

| 层级 / 子系统 | 关键文件与职责边界 |
|---|---|
| **Layer 0：基础契约与存储** | `services/api/openmollab/schema.py`（SQLite v1–v9 DDL 唯一权威源）、`storage.py`、`bio.py`、`sequence_models.py`、`processes.py`（有界子进程与 `BLAST_USAGE_REPORT=false`） |
| **Layer 1：纯生信与加密计算引擎** | `thermo.py`（唯一 `primer3` 封装边界与缺失可选引擎 `OptionalEngineUnavailableError` 友好提示、>60 bp 全链 SantaLucia 2004 Zuker MFE 折叠与可选 ViennaRNA 探测、7 种聚合酶缓冲液表观 Tm 与 PCR 动力学、模板局部发夹扫描）、`engines.py`（线性/环状 Primer3 驱动、模板发夹避让、锁定单侧引物、in-silico PCR）、`package_crypto.py`（`cryptography` `scrypt` + `AES-256-GCM` AEAD `.omlp` 项目包加解密与 AAD 认证）、`cds.py`、`sequence_io.py`、`formats.py`（SnapGene `.dna` 二进制 / EMBL / GFF3 导入导出）、`sanger.py`（ABIF 四通道解析、次峰杂合检测、Mott 多读段拼接、离线 CRISPR Indel 反卷积）、`whole_plasmid.py`（Nanopore/Plasmidsaurus 全质粒长读长环状起点归位核验与蛋白效应注释）、`quality.py`、`melt.py`（原始 + Savitzky-Golay 平滑导数与基线校正）、`qpcr_experiment.py`（多参考基因几何均值、生物重复统计与 96/384 孔热图） |
| **Layer 2：领域实体与持久化** | `sequences.py`、`annotations.py`（特征增删改与离线标准质粒元件库一键自动注释）、`jobs.py`（含 `progress_percent` 与阶段回传）、`primer_library.py`、`evidence_runs.py`（支持 `sanger`/`qpcr`/`sanger_assembly`/`whole_plasmid` 不可变归档）、`references.py`（含工作区级 `local-settings.json` BLAST+ `bin` 路径持久化与环境诊断）、`catalog.py`、`library_catalog.py`、`exchange_archive.py`、`project_exchange.py`（支持明文 v1/v2 与口令加密 `openmollab.encrypted-project/v1`）、`backup.py`（在线 `sqlite3.backup()` 定时/手动轮转热备 `AutoBackupScheduler` 与非覆盖恢复）、`lab_import.py`、`lab_excel.py`、`lab_instruments.py`、`lims_import.py`、`elab_read.py`、`safe_plugins.py`、`workspace_search.py`、`ai_proposals.py` |
| **Layer 3：高阶工作流、流水线与实验方案** | `constructs.py`、`orfs_restriction.py`、`cloning.py`、`codon_opt.py`、`crispr.py`、`multiplex.py`、`msa.py`、`primer_workflows.py` + `isoform_pcr.py`（共 8 项专业引物工作流：`primer_workflows.py` 7 项［9 条路由，含两阶段手工引物自动调优 `optimize_manual_primer`］+ `isoform_pcr.py` 1 项）、`epigenetics.py`、`isothermal.py`、`rna_regulation.py`、`gel_sizing.py`、`wetlab.py`、**`pipeline_common.py` + `pipelines.py`**（共享测序方案构建/HTML·CSV 渲染 + 3 条端到端自动流水线）、**`experiment_plan_exports.py` + `experiment_plans.py`**（11 种格式与 To-Do 渲染器 + 持久化方案组合器 + To-Do 与实测归档闭环 CRUD）、`design_studio.py`、`analysis.py`、`reports.py` |
| **内置离线科研数据表** | `services/api/openmollab/data/golden_gate_matrices.json`、`crispr_scoring.json`、`plasmid_features.json`、`universal_primers.json`、`preset_vectors.json`、`templates.json` |
| **Layer 4：传输与入口** | `app.py`（**155 条 OpenAPI 3.1 路径**，与 `services/api/openapi.json` 字节级同步）、`worker.py`、`cli.py`、`local_cli.py`、**`design_cli_parser.py` + `design_cli.py`**（声明式子命令解析 + `design-contract` 78 个契约命令［总计 80 个设计命令］与 `plan`/`optimize-primer`）、`conversion_cli.py`、`terminal_workflow.py`、**`mcp_schemas.py` + `mcp_resources.py` + `mcp_server.py`**（**89 工具 + 1 静态资源 + 9 资源模板 + 5 Prompts**）；根下 `tools/{openmollab-local,openmollab-mcp,openmollab-ai,build-dmg.sh,build-source-archive.py}` |
| **原生 macOS 客户端（28 Swift · ~21.1k 行）** | `Localization.swift`、`Support.swift`（`ScrollablePillTabBar`、`ReadableEmptyState`、`StudioKpiCard`、80 ms 极速原生悬浮提示 `InstantTooltipController`）、`ClientStates.swift`、`Client.swift`、`VectorExporter.swift`、`DesignStudioVisuals.swift`（结构化视图 + 外置 `RawJSONDisclosure`）、`PrimerWorkflowsVisuals.swift`（6 个专业工作流结构化结果卡片）、`PrimerWorkflowsView.swift`（8 个 `WorkflowSubMode` 标签页，含 Primer Premier 6 风格单/双侧联动微调、Undo/Reset、智能体调优与一键入库）、`ExperimentPlansView.swift`（实验方案中心 `⌘5`、分阶段持久化 To-Do 清单、实测归档关联与 AppKit 零浏览器原生打印/PDF 导出）、`WorkspaceToolsView.swift`、`WorkspaceView.swift`、`main.swift`（含 `NSInitialToolTipDelay = 150`）、**`SequenceViewer.swift`（字节缓存加速双链 6 框 + 拖拽框选 + ⌘F 检索）**、**`PlasmidMapView.swift`（120 fps Metal 缩放平移、缩放不变线性图谱折线标注与键盘切特征）**、**`SequenceOverlaysView.swift`（特征编辑器与血缘 DAG）**、`Measurements.swift`、`Conversion.swift`、`Advanced.swift`、`ProjectExchange.swift`、`PluginWorkbench.swift`、`AIExport.swift`、`DesignStudio.swift`（含「演示」填充/清空菜单）、`DesignStudioTabs.swift`、`M6ToolsView.swift`、`M7ToolsView.swift`、`M8ToolsView.swift`、`PipelinesView.swift`（左输入/右结果双栏分屏）、`EnvironmentSettingsView.swift`、`build.sh` |

## 已验证基线（0.13.1 终验 · 2026-11-30）

- **全量自动化验证**：
  - `ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/openmollab-ai`：**0 错误**；
  - `mypy openmollab`（全部 **69** 个 Python 源码文件）：**0 错误、0 `# type: ignore`**；
  - Swift 5 `xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors`（全部 **28** 个 Swift 文件，~21.1k 行，冷缓存）：**0 告警、0 错误**；
  - 完整 `pytest -q`（含 14 项架构契约守卫 + `test_qa_f01_f21_regressions.py`［F01–F21、真实论文 RP-01～RP-05 及 CLI `--help`/父进程看门狗/工作区锁回归守卫］+ `test_r5_baseline.py` + `test_optional_engines.py` + `test_experiment_plans.py` + `test_m3_extensions.py` + `test_pipelines.py` + `test_m5_distribution.py` + 真实 `Primer3 2.6.1`、`BLAST+ 2.17.0+`、`MAFFT v7.526`、`cryptography 46.0.7`）：**309/309 全部通过**（0 失败、0 跳过）；
  - `tools/build-source-archive.py`：**204 源文件（含原生 `apps/macos/AppIcon.icns`）归档完整性 PASS**；`openapi.json`：**155 条路径与在线应用字节级一致**；
- **多场景 QA 21 项缺陷闭环（F01–F21，`ab8b0d3`）与真实论文复现修复（RP-01～RP-05，`4a4eae1`）**：
  - **数据准确性与边界**：修复 Sanger 省略目标坐标假阳性（F01）、RDML 多内参 `reference_assays` 静默回退单内参（F02）、预置演示载体显式 `synthetic_demo_backbone`/`is_canonical_reference` 溯源与门控（F03）、`plan from-pipeline` / `save_pipeline_as_plan` qPCR 多传字段与孔板 CSV 缺失（F09/F10）、Golden Gate 内部 Type IIS 位点机器可读 `execution_readiness` 与 `strict_gate`（F15）、GFF3 环状与跨原点特征往返（F16）、真实胶图缺失预期条带判定（F17）；
  - **幂等性、原始件保留与多模态防护**：失败前预检防半写入与重复运行幂等（F04/F06/F08）、Sanger+全质粒联合验证/冻结报告/方案 ZIP 导出（F13/F14）、原始仪器文件保留为 `/artifacts/source`（F18）、RDML 原始扩增荧光 `adp` SDM 自动估算 Cq（F19）、非 qPCR 模态拦截如 Tabula Muris FACS（F20/F21）；
  - **真实论文兼容补强（RP-01～RP-05）**：兼容期刊非标准单 XML RDML ZIP 成员名、原始 RDML `.zip`/`.xml` 直入 `workflow`、NCBI 病毒 `ss-RNA` GenBank 按 cDNA `T` 导入并告警、CRISPR Sanger 反卷积兼容 RNA `U` 记法 sgRNA、修正超大 `.omlp` 回退命令提示为 `hot-backup --run`；
- **macOS 原生交互、生命周期稳定性与性能优化（`88a3bb3`–本轮终验）**：
  - 环状质粒图谱 AppKit 拖拽/双指平移与 120 fps Metal 缩放缓存；线性图谱箭头轨道与折线引出标签解耦；
  - 双链序列视图 `DoubleStrandSeqCache` + `FastSeqCodec` 字节查表翻译 + $O(1)$ 选区高亮 + `Equatable` 行视图 + 静态背景，消除长序列滚动卡顿；
  - 全应用 22 弹窗/工作台统一字号、顶部对齐、防跳行工具栏、`Pipelines` 双栏分屏、外置原始 JSON 折叠栏、常规尺寸按钮统一（清零 `.controlSize(.mini)`）；
  - **生命周期与界面一致性加固**：内置 macOS 原生 `apps/macos/AppIcon.icns`；Python 本地服务新增 `--parent-pid` + `--watch-stdin` 父进程死亡看门狗（App 遭遇 `kill -9` 强退后 ~0.8 s 自动优雅退出并释放工作区锁）、`filelock.Timeout` 独立退出码 2（`WORKSPACE_LOCKED`）、App 退出 2.5 s 有界超时防卡死；解除全质粒核验弹窗双绑定（`showMeasurementsWholePlasmid`）；新增共享 `InlineErrorBanner`（设计工作台/实验记录/Sanger 拼接/全质粒核验）与忙碌状态非静默点击反馈；修复 `ivt-mrna-qc` 帮助文案未转义 `U%%` 导致的 `--help` 崩溃；补全浅色/深色模式对比度（虚拟凝胶/热图/选区底色）与中文界面残余英文词条。
- **独立黑盒验收与真实论文端到端复现**：
  - 黑盒验收套件（`acceptance/run_all.py` + `acceptance/REPORT.md`）：**47/47 全部通过**；
  - 真实论文 9 套件端到端复现（10 篇公开论文：Untergasser 2021 LinRegPCR、Pfaffl 2001、Vandesompele 2002、pUC19 `L09137.2` + pEGFP-N1 `U55762.1`、Davies 2002 BRAF V600E + Biopython ABI 3730、Bourdon 2005 TP53 α/β、Wu 2020 SARS-CoV-2 `NC_045512.2`、Herman 1996 CDKN2A、Tabula Muris 2018、Conant 2022 Synthego ICE `.ab1` + Pryor 2020）：**41/41 全部通过（0 失败、0 告警）**，报告与结构化证据归档于 `acceptance/01 OpenMolLab 0.13.1 端到端验收/08–10`；
- **`OpenMolLab 0.13.1 Dev.app` 实包终验**：位于本地 `~/Developer/OpenMolLab/OpenMolLab 0.13.1 Dev.app`，`codesign --verify --strict` **PASS**（build `18`，独立开发工作区 `~/.local/share/openmollab-dev-0.13`）；`services/api/.venv` 与临时缓存已清理。

## 发布前最后两项待办（所有者决策与实机验收）

1. **开源许可证（已落地 MIT 源码 + GPL-3.0-or-later 发行版方案）**：
   - 已落地根目录 `LICENSE`（标准 MIT，`Copyright (c) 2026 Wenfeng Gao`）、`THIRD_PARTY_NOTICES.md`（全量 38 项 `uv.lock` 依赖逐项核查：0 项不兼容，并明确 `Apache-2.0` + `primer3-py` `GPL-2.0-or-later` 组合须按 `GPL-3.0-or-later` 分发）、`docs/licenses/GPL-3.0.txt`（官方 GPL-3.0 全文）及 `tools/build-dmg.sh` 自动打入 GPL-3.0 全文与中英双语分发说明；
   - 建立公开仓库后，可按需在 `tools/build-dmg.sh` 的 `LICENSE-DISTRIBUTION-NOTICE.txt` 中补充正式公开源码仓库 URL。
2. **第二台干净 Apple Silicon Mac 实机验收与公开发布（仅在用户明确同意后执行）**：
   - 使用 `tools/build-dmg.sh` 生成发布版 DMG，在无开发环境的 Apple Silicon Mac 上按 `README-FIRST-OPEN.txt` / `docs/RELEASING.md` 验证 Gatekeeper 首次打开（`xattr -cr` / 右键打开 / 隐私与安全性 → 仍要打开）；
   - 在原生客户端 **设置 (`⌘,`)** 实测选择独立本地 BLAST+ `bin` 目录并持久化生效，核验 `.omlp` 项目包导入导出与外部 AI 客户端（Claude Code / Codex / Cursor / AGY）挂载 `tools/openmollab-mcp` 实测 89 工具 + Resources/Prompts；
   - 经用户确认后创建 GitHub 开源仓库并上传源码归档与零成本离线 DMG（附 SHA-256 校验值）。
