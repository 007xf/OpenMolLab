# OpenMolLab 开发交接

**当前版本为 0.7.0（build `29`，SQLite schema `v17`）。** 应用名仍为 `OpenMolLab.app`，继续使用 `~/.local/share/openmollab-dev-0.5`，无需移动现有数据库。

## 0.7.0 主窗口与二级窗口重做

- **主窗口** 改用系统三栏和原生工具栏，拆成 `WorkspaceView.swift`（外壳、工具栏、状态栏）、`WorkspaceSidebar.swift`（项目与序列）、`WorkspaceEditor.swift`（标题、选区条、四种视图、起始页）和 `WorkspaceInspector.swift`（引物、注释、报告三页）。原有功能、菜单项和导出格式保留，后端接口与数据格式不变。
- **配色** 绿色取自 Nature（NPG）并加深到可读，只用于主按钮、分段选中项、复选框和选区。特征分 8 类，每类有固定颜色和字形。没有明确类型的特征轮流取 4 种颜色，只为区分相邻特征，不进图例。图谱、总览条、列表、大图和 SVG / PDF 导出共用 `FeatureSwatch`。
- **二级窗口** 统一用右上角圆形关闭按钮（macOS 26 起为液态玻璃）和同一种主按钮，`Esc` 与 `⌘W` 仍可关闭。
- **快捷键** 选中特征或位点后，`←` `→` 在四种视图下都沿图谱前后移动。右栏停在「注释」页时，`↑` `↓` 逐条移动。`⌥⌘T` 依次切换分屏、图谱、双链和文本。
- **单切酶** 可在四种视图下扫描，列表分别说明正在扫描、扫描未完成和没有结果。「定位」会先切到能看见双链的视图再跳转。
- **特征归类** 按整词匹配标签，只影响颜色、字形和图例，不参与计算。`TetR` 一类阻遏蛋白不再标成抗性标记。
- 旧顶栏、旧三栏、旧按钮样式和旧颜色令牌已删除。界面规则和控件清单见[前端契约](apps/macos/FRONTEND_REFACTOR_SPEC.md)。
- 本版包含 52 个 Swift 源文件、25 个主窗口弹窗路由和 112 个 Python 模块。隔离目录下通过 755 项 pytest 用例、23 个子测试、Ruff、mypy 和 Swift 零警告类型检查。完整构建通过中英文启动验收和论文阅读验收。

## 0.6.1 论文库与归档

- ⌘6 默认打开论文库。每份 PDF、笔记、论文包和包内条目可放入一个文件夹、多个分组并添加多个 `#标签`。按类型、关键词、文件夹、分组和标签组合筛选。标签可选用、重命名和移除。移除分类只解除关联。
- App 不内置任何论文包或 Anthropic 论文原文。首次使用在访达双击 `.omlpapers`，或在论文库点「导入」。旧版已导入的共享 Anthropic 猜想包保留。原有 `#4` 编号查找仍有效。
- 个人资料按项目或收件箱隔离。通用包在 `packs/`，归档关系在 `organization.json`。两者均纳入工作区备份 v2。导入使用暂存和排他改名，坏文件或写入冲突会保留原件。查文献可以直接收藏当前页或将题录导出为论文包，详见[中英文使用说明](docs/PAPER-PACKS.md)。
- 验收使用隔离目录。传入 `OPENMOLLAB_CATALOG_FIXTURE` 和 `OPENMOLLAB_PAPER_PACK_FIXTURE` 验证两种外部文件，具体命令见[发布清单](docs/RELEASING.md)。本版包含 49 个 Swift 源文件、25 个主窗口弹窗路由和 112 个 Python 模块。本地通过 755 项 pytest 用例、23 个子测试、Ruff、mypy 和 Swift 零警告类型检查。中英文界面均已验证文件夹、分组和标签的创建、改名和重新加载。

## 0.6.0 工具目录、题录与备份

- **⌘7 离线工具目录** 读取包内 `ToolCatalog.json`。查看示例会加载 4 个 ToolUniverse 接口，清空筛选后共 111 条说明。收藏保存在本机。目录不运行导入的工具。页面底部提供包内 CLI 命令和只读 MCP 客户端配置。
- **⌘6 查文献** 支持本地 JSON 题录、DOI 与其他稳定标识去重、复制引用和导出当前页。公开检索框与离线查询分开，仅在主动发起后查询 Crossref 或 Europe PMC。通用提示词继续只供预览和复制。
- **命令行与 MCP** 在 `OpenMolLab.app/Contents/Resources/bin` 下。默认 MCP 保留 107 个工作区工具。`--compact` 暴露 4 个只读查询，启动时显式选择书目再增加 1 个。`tools check` 会核对已打包目录和运行时注册表。`literature` 支持 JSON 和 RIS 导出。详见[中英文指南](docs/TOOLUNIVERSE.md)和[本地示例](examples/02%20ToolUniverse/README.md)。
- **备份** 新版清单 v2 包含本地论文、元数据、批注和共享目录，旧版 v1 备份仍可恢复。新 PDF 和元数据在同级暂存目录写齐后再移入资料库。如果旧记录缺少文件，请在原项目或收件箱重新导入同一份 PDF 后重试备份。损坏或冲突的文件不会被重导入覆盖。
- **界面与启动** 修正了特殊字符搜索、切换工作区后的过期结果，以及项目导入成功但刷新失败时的提示。版本沿用 0.5 系列工作区。正式包内启动器使用同一份 App 的解释器，显式 `OPENMOLLAB_PYTHON` 和 `OPENMOLLAB_DATA_DIR` 仍优先。
- **交付检查** 从[发布流程](docs/RELEASING.md)核对标签、草稿、DMG、源码 ZIP、`Claude-Conjectures.omlpapers` 和 `SHA256SUMS.txt`。CI 使用隔离目录验收包内命令和阅读器。版本包含 44 个 Swift 源文件、25 个弹窗路由和 112 个 Python 模块。隔离验收通过 744 项 pytest 测试、23 个子测试、Ruff、mypy 与 Swift 零警告检查。有 1 条 Starlette 测试客户端弃用警告。

## 0.5.3 论文导读与首次导入

- 按 **⌘6** 打开「AI 论文助手」，可导入内置 Claude Conjectures 目录或在 Finder 双击 `.omlpapers`。导入的 PDF 与阅读笔记按项目或阅读收件箱隔离，目录由工作区共享。原文 PDF 不随项目分发。主动下载原文才需联网。
- 公开版只预览并复制通用提示词及所选摘录，不接 Dot Bridge，不启动 AI，不上传 PDF 或私人批注。`PaperPrompt.swift` 只生成文本。`PaperAssistant.swift` 在明确点击「复制」后才写本机剪贴板。
- 0.5.3 源码包含 40 个 Swift 文件和 24 个主窗口弹窗路由。SQLite schema 仍为 v17。
- 隔离快照通过 645 项 pytest 用例和 23 个子测试，有 1 条 Starlette 弃用警告。Ruff、mypy（107 个文件）及 Swift 零警告类型检查通过。原生阅读器使用独立剪贴板验证了逐字复制，并用官方 53 页 PDF 核对了 10 处图号跳转。
- [v0.5.3 发布页](https://github.com/007xf/OpenMolLab/releases/tag/v0.5.3)提供 DMG、源码 ZIP、[独立猜想包](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/Claude-Conjectures.omlpapers) 和 SHA256SUMS.txt。详见[发布检查](docs/RELEASING.md)。

## 2026-12-18 图谱选中反馈与示例模板（0.5.2，build 25）

- 环状图和放大窗口共享焦点。选中某个位点时，位点栏、标签、引线与标记同步高亮，按名称和位置共同区分同坐标标签。切换序列或修订会清空焦点。
- “跳转到选区”会滚动双链视图并短暂标出起点所在行。选中图谱标注、单切酶位点或搜索结果时自动定位。按每页 2400 bp 计算行号，支持每行 60 或 90 bp 及重复定位。
- 空工作区增加线性 DNA 和只读 mRNA 合成示例，以及三个已有参考转录本的快捷入口。两个占位示例通过标准 GenBank 导入，仅用于查看图谱，随应用和源码包分发。
- 使用临时目录和内置原生工具运行本地测试，641 项通过，另有 23 个子测试通过。Swift 类型检查开启警告视为错误，Ruff 与 mypy 均通过。当前打包方式见 [发布说明](docs/RELEASING.md)。

## 2026-12-14 ChatGPT Dot（4× `gpt-6.3-astra[persistent]`）深度审查与全栈加固（0.5.1 build 24 历史实包）

- **最新实包与全链路验收**：根目录现行唯一应用为 **`OpenMolLab 0.5.1 Dev.app`**（build `24`，`298 MiB`，`CDHash=72157064fcd092c3d44913a5962215faaa816525`，`codesign --verify --deep --strict` 通过），`Contents/Resources/Tools/` 内嵌原生 `minimap2 2.30`（`269 KiB`）与 `libopenmollab_kernels.dylib`（`33 KiB`，ABI v1，实测无环境变量自动加载）。全仓 `ruff check --no-cache` 0 错误、`mypy openmollab`（107 模块）0 问题、OpenAPI 155 路径一致、源码归档 **276 文件**通过、`swiftc -swift-version 5 -typecheck -warnings-as-errors`（33 文件）0 告警、全库 `pytest` **639/639 通过（0 跳过、23 subtests，较 build 23 净增 41 项回归测试）**；隔离 `/tmp` 默认 CLI `tools/openmollab-local doctor --json`（`0.5.1`，Python `3.13.5`）、`tools/openmollab-mcp`（`0.5.1`，`107` 工具）及中英/浅色原生 `--smoke` 全通过。
- **后端持久化、CLI 流式发布、热备与任务队列加固（16 个后端模块 + 5 个测试文件，含新增 `services/api/tests/test_storage_cli_integrity.py`）**：
  - **写前预检与流式原子发布（`local_cli.py`, `storage.py`, `conversion_cli.py`）**：输出已存在或目标不支持原子发布时在发写请求前即报错；部分响应、长度或 SHA-256 摘要不符时拒绝发布；保留 LIMS 字符串输出路径兼容；16 MiB 合成导出 Python 峰值内存分配从 `~16.0 MiB` 降至 `~2.0 MiB`。
  - **热备轮换安全与任务队列韧性（`backup.py`, `jobs.py`, `analysis.py`, `app.py`）**：热备清单改用 `load_strict_json` 与闭合快照目录校验，轮换仅删除清单内受控文件不再递归误删用户附加文件，拒绝目标符号链接；队列隔离损坏的 `payload_json` 记录、修正取消/恢复与 `stage` 状态，损坏任务重试返回 `409 JOB_PAYLOAD_CORRUPT`。
  - **实验方案待办、批量导入与输入边界（`experiment_plans.py`, `experiment_plan_exports.py`, `lab_excel.py`, `lab_import.py`, `sequences.py`, `design_cli_*`, `mcp_*`）**：更新/删空待办清单时同步保存摘要且不再被重新生成；约束 Excel 预览展开并在同批多文件导入中隔离单个坏文件，不阻断同批其他文件。
- **macOS 原生客户端状态一致性、英文漏译与矢量导出修复（18 个 Swift 文件）**：
  - 彻底清除英文模式（`--lang en`）漏译（`WorkspaceView.swift` 引物热力学卡与 qPCR 标准曲线、`Localization.swift` 非法语言回退等）；修复 `WorkspaceView.swift` 中 PCR 模拟产物长度漏读 `length_bp`（原显示 `Sizes: 0 bp`）与 BLAST 特异性计数漏读分页 `total`。
  - 修复跨项目/跨序列快速切换导致的旧异步响应覆盖新选择（`Client.swift`, `ClientStates.swift`, `ExperimentPlansView.swift`, `PipelinesView.swift`）、实测归档预览与临时结果串用（`Measurements.swift`）、查看历史版本时导出漏传 `&revision=`（`APIServices.swift`）以及 `VectorExporter.swift` 中非有限/异常坐标与取消保存提示。

## 2026-12-09 Astra 后端审查修复整合、CLI/MCP 单记录防吞记录校验与 0.5.1 实包发布（build 23 历史实包）

- **最新实包与全链路验收**：根目录现行唯一应用为 **`OpenMolLab 0.5.1 Dev.app`**（build `23`，`298 MiB`，`CDHash=0978538096f1a3079f67413cdcf5f34dc78dda2e`，`codesign --verify --deep --strict` 通过），`Contents/Resources/Tools/` 同时内嵌原生编译 `minimap2 2.30`（`269 KiB`）与 **`libopenmollab_kernels.dylib`**（`33 KiB`，ABI v1，实测包内 Python 无环境变量覆盖自动发现并加载）。`ruff check --no-cache` 0 错误、`mypy openmollab`（107 文件）0 问题、源码归档 **275 文件**通过；全量 `pytest` **598/598 通过**（含 `test_rna_seq.py` 原生 `minimap2` 与 `test_engineering_resilience.py` 新增契约测试，定向 94 项绑定包内双引擎 0 跳过）；隔离 `/tmp` 默认 CLI `tools/openmollab-local doctor --json`（`0.5.1`，Python `3.13.5`）、`tools/openmollab-mcp`（`0.5.1`，`107` 工具）、中英文及浅色模式原生 `--smoke --lang zh/en/--appearance light` 全部通过；已清理临时文件并删除 `astra_handoff.md` 与旧版 `OpenMolLab 0.5.0 Dev.app`。
- **整合 Astra（GPT）15 文件后端/CLI/MCP 审查修复**：覆盖跨工作区热备归属隔离与清单校验（`backup.py`）、`openmollab-ai` 全量 16+ macOS 实测导出种类支持与不支持操作显式返回退出码 `2` / `UNSUPPORTED_MEASUREMENT_OPERATION` 及相对比较溯源校验（`tools/openmollab-ai`）、MCP 工具资源与注册表契约收紧（`mcp_registry.py`/`mcp_resources.py`/`mcp_server.py`/`mcp_workspace_tools.py`）、实验归档与仪器导入边界加固（`annotations.py`/`evidence_runs.py`/`lab_excel.py`/`lab_import.py`/`lab_instruments.py`）及对应回归测试（`test_ai_cli.py`/`test_backend_measurements_review.py`/`test_mcp_server.py`），并完成混合 `qPCR + ELISA` `openmollab-ai` 与隔离热备/恢复实包 E2E 复验。
- **单记录 FASTA/FASTQ 防静默截断统一收口（SSOT in `sequences.py`）**：在 Layer-2 `sequences.py` 新增 `parse_single_record` 与 `parse_single_fastq_record`（多记录统一抛出 `ApiError(422, "MULTIPLE_SEQUENCE_RECORDS", ...)`，畸形/长度不匹配 FASTQ 抛出 `INVALID_FASTQ`，同时兼容折行单条 FASTQ），并同步接入 `design_cli_common.py`（`parse_parts_arg` / `parse_fastq` / `parse_sanger_read_arg`）与 `mcp_workspace_tools.py`（`_mcp_run_pipeline` `sanger_read_files`），保持 CLI↔MCP 零耦合；于 `tests/test_engineering_resilience.py` 新增契约测试 `test_single_record_fasta_fastq_adapters_reject_multi_record_consistently` 固化跨入口一致拦截行为。
- **版本号平滑升级至 `0.5.1`（build `23`）**：同步更新包元数据、`uv.lock`、`openapi.json`（155 路径）、`apps/macos/build.sh`、`tools/openmollab-local`（优先发现 `0.5.1 Dev.app`）及全仓文档与前端交接文档 [`apps/macos/FRONTEND_REFACTOR_SPEC.md`](apps/macos/FRONTEND_REFACTOR_SPEC.md)，保持共享工作区 `~/.local/share/openmollab-dev-0.5` 不变以无缝延续用户已有 `0.5.0` 演示项目。

## 2026-12-07 原生 C99 核心加速、浅色/深色主题切换、凝胶/SVG 防重叠与 12 视图布局对比度审计（0.5.0 历史实包）

- **最新实包与全链路验收**：根目录现行 **`OpenMolLab 0.5.0 Dev.app`**（build `22`，`298 MiB`，`CDHash=f16fa7b30684d106dd36cf65bd3e0d4090628d46`，`codesign --verify --deep --strict` 通过），`Contents/Resources/Tools/` 同时内嵌原生编译 `minimap2 2.30`（`275,112 B`）与 **`libopenmollab_kernels.dylib`**（`33,992 B`，ABI v1，取消环境变量覆盖后包内 Python 自动发现并加载）。全量 `pytest` **577/577 通过**（`214.24s`）、`ruff check --no-cache` 0 错误、`mypy openmollab`（107 文件）0 问题、`swiftc -swift-version 5 -typecheck -warnings-as-errors`（33 文件）0 告警、源码归档 **275 文件**通过；隔离 `/tmp` `--smoke --lang zh`、`--smoke --lang en`、`--smoke --lang zh --appearance light`、`tools/openmollab-local doctor --json`（`0.5.0`）与 `tools/openmollab-mcp`（`0.5.0`，107 工具）全通过。
- **零外部依赖 ISO C99 计算内核（`services/api/openmollab/csrc/bio_kernels.c` + `tools/build-bio-kernels.py` + `bio.load_native_bio_kernels()`，见 `ADR-0014`）**：使用系统自带 `/usr/bin/clang -O3 -std=c99 -Wall -Wextra -Werror -fPIC -shared` 编译，保留 100% 比特一致 Python/NumPy 回退（`OPENMOLLAB_NATIVE_KERNELS=0`），`test_engineering_resilience.py` 补齐 4 组 C99 差分/分块边界/反例与 C ABI 安全契约测试。同机 Apple Silicon 实测（vs Phase 1 NumPy）：
  - `msa_progressive_6x720`：`286.76 ms → 25.33 ms`（**11.3×**，vs 原始纯 Python **2,139×**）；
  - `thermo_mfe_130bp` / `200bp`：`33.27 ms → 1.41 ms`（**23.6×**）/ `85.30 ms → 3.71 ms`（**23.0×**，`dg=-15469.58` 逐比特一致）；`thermo_mfe_90bp` `15.87 → 1.76 ms`；
  - `codon_opt_egfp_239aa`（经 MFE 联动受益）：`1,088.38 ms → 97.37 ms`（**11.2×**）；
  - `fastq_qc_50k_150bp`：`150.27 ms → 21.71 ms`（**6.9×**），峰值 Python 内存 `2.396 MiB → 1.030 MiB`（**降内存 2.3×**）。
- **macOS 原生客户端视觉与交互全面升级（21 个 Swift 文件 + [`apps/macos/FRONTEND_REFACTOR_SPEC.md`](apps/macos/FRONTEND_REFACTOR_SPEC.md)）**：
  - **浅色 / 深色 / 跟随系统外观切换（`DesignTokens.swift`, `EnvironmentSettingsView.swift`, `main.swift`）**：新增 `AppAppearancePreference` / `AppAppearance.shared`（`UserDefaults` `openmollab.appearance` + `--appearance`/`OPENMOLLAB_APPEARANCE` 覆盖、实时 `NSApp.appearance` 切换及 `AppearanceRootView`）、设置页分段选择器、全套真实 sRGB WCAG-AA 动态色板（含 `featureInkColor` 与 `TealTintedButtonStyle` / `tealTintedPill`）。
  - **电泳凝胶与矢量 SVG 彻底防重叠（`VectorExporter.swift`, `DesignStudio.swift`, `M6ToolsView.swift`, `M8ToolsView.swift`）**：引入 `GelLabelLayout` 有界双向 Pool-Adjacent-Violators（PAV）对称标签去重、3 段折线引出线、独立 `<100 bp` / `<10 kDa` 染料前沿越界区、紧邻双带细核心渲染与扩宽后的凝胶容器（`248×272` / `204×236`），同步升级线性/环状质粒与 Sanger SVG。
  - **空工作区无缝导入与可点控件高亮（`Client.swift`, `WorkspaceView.swift`, `main.swift`）**：`Client.ensureProjectForImport` 让 `+ 导入 ▾`、`⌘O`、`⇧⌘V`、预设载体与演示导入在空工作区下自动创建默认项目（取消不留空项目）；全工作区可点操作按钮统一使用 Deep Teal 胶囊高亮样式（与禁用态清晰区分）并补充中心空状态一键引导。
  - **12 视图全量布局与浅色模式对比度审计修复**：解决 `PrimerWorkflowsView` 双 F+R 手动调参纵向挤压（改为可滚动 `VSplitView`）、`QpcrPlateHeatmapView` 浅色不可读白字、`PlasmidMapView` WCAG-AA 标签墨色与膝折引线、`DesignStudioVisuals`/`DesignStudioTabs` KPI 与悬臂胶囊横向裁切、`FeatureEditorView`/`ExperimentPlansView`/`PipelinesView`/`Conversion`/`SequenceViewer`/`M7ToolsView` 等全部 P0/P1 与重点 P2 项。

## 2026-12-06 全项目工程审计、性能优化、版本切换至 0.5.0 与前端交接更新

- **独立开发包与实包全链路验收**：根目录现行唯一应用为 **`OpenMolLab 0.5.0 Dev.app`**（build `22`，`CDHash=2612117a0b2e6a6483685060ea9d65c202280aab`，`codesign --verify --deep --strict` 通过，含原生编译 `minimap2 2.30`、`mappy`、`pysam`、`primer3-py`）。默认 CLI（`tools/openmollab-local`，实测 `-I -B` 冷启动中位 `333.2 ms`，较 `0.13.1` `1,217.8 ms` 提速 **3.65×**）与 stdio MCP（`tools/openmollab-mcp`，`serverInfo.version == "0.5.0"`，实测 **107 工具**）均自动优先使用 `0.5.0` 包内 Python 3.13.5 运行时。隔离 `/tmp` 中英双语原生 `--smoke --lang zh/en`、Web Fallback UI `smoke_ui.mjs`、`smoke_backend.py` 及 `kill -9`/stdin EOF 侧车看门狗（`0.240s` 干净自退出，零锁/令牌残留）全部通过。
- **架构与技术选型决策（`ADR-0013` / `ADR-0014`）**：保留“单机离线双层架构（SwiftUI/AppKit 原生端 ↔ Loopback FastAPI/SQLite WAL + 子进程隔离 Worker + CLI/MCP）”，拒绝引入 Rust/Electron/微服务额外工具链；Layer-0 `storage.py` 彻底剥离顶层 `fastapi` 依赖，全部 107 个 Python 模块保持 0 循环依赖、0 跨模块 `_` 访问、0 `eval`/`exec`/`shell=True`。
- **实测热点性能优化（洁净墙钟基准 `services/api/scripts/benchmark_local.py --full`，同机 Apple Silicon 前后对比）**：
  - CLI 冷启动（`openmollab --help`）：`417.89 ms → 87.65 ms`（**4.77× 提速**）；
  - 内置 UPGMA MSA（`6 × 720 bp`）：`2,586.38 ms → 278.89 ms`（**9.27× 提速**），峰值内存 `49.37 MiB → 4.66 MiB`（**10.6× 降内存**，BLAS 矩阵打分 + NumPy 波前反斜线 DP + 1 字节压缩回溯，与标量参考逐字符 100% 一致）；
  - 长链 Zuker DNA MFE 折叠（`thermo.fold_dna_mfe`）：`90 bp` `32.01 → 15.53 ms`（**2.06×**）、`130 bp` `76.63 → 32.41 ms`（**2.36×**）、`200 bp` `248.38 → 84.24 ms`（**2.95×**），整数编码 + 紧凑 `int32` 回溯表，ΔG/Tm/配对逐比特一致；
  - 流式 FASTQ QC（`50k × 150 bp`）：`242.90 ms → 148.39 ms`（**1.64× 提速**，约 `337k reads/s`，内存稳定 `2.40 MiB`）；
  - 密码子优化（eGFP 239 aa DP+SA）：`127.18 ms → 95.49 ms`（**1.33× 提速**）；
  - 可靠性修复：`storage.py` 流式 `file_identity` 校验去重与 SQLite 缓存 PRAGMA、`jobs.py` 事件驱动 `Worker` 唤醒（`< 50 ms` 抢占，消除 100 ms 空转延迟）、`tools/build-minimap2-engine.py` 分块有界读取与重试、`PlasmidMapView.swift` / `WorkspaceView.swift` 最小高度防裁切与非遮挡底栏控制条 `mapBottomControlsRow`。
- **测试、AI Agent 工程与交接更新**：新增 `tests/test_engineering_resilience.py`（差分、模糊、12 线程并发 WAL 压力、Worker 唤醒延迟、损坏/缺失 Blob 故障注入与性能回归守卫），全量 `pytest` **573/573 通过**（总耗时从 `204.24s` 降至 `143.89s`），`real_engine`（BLAST+/Primer3）**31/31 通过**，`ruff` / `mypy`（107 模块） / `swiftc -warnings-as-errors`（33 文件）全 0 告警，源码归档 **273 文件**校验通过；已升级 `AGENTS.md` 多 Agent 工程指南并同步更新给 Claude 的前端交接文档 [`apps/macos/FRONTEND_REFACTOR_SPEC.md`](apps/macos/FRONTEND_REFACTOR_SPEC.md)。


## 2026-12-06 前后端高内聚低耦合模块化架构重构与全局视觉统一（0.13.1 历史里程碑）

- 根目录 `OpenMolLab 0.13.1 Dev.app`（build 21）已原子重建并替换，ad-hoc 签名 `CDHash=a4073c4f64b19ee9edc9716a8819e44e71839a59`，`codesign --verify --deep --strict` 通过。默认 CLI（`tools/openmollab-local`）与 stdio MCP（`tools/openmollab-mcp`，实测 107 工具）均使用包内 Python 3.13 运行时，schema v17，未触碰用户工作区 `~/.local/share/openmollab-dev-0.13`。
- **后端高内聚低耦合拆解（107 个 Python 模块，0 循环依赖，0 跨模块私有访问）**：
  - 新建声明式元数据注册表 `evidence_registry.py`（17 类 `Kind` 唯一真源），`evidence_runs.py` 收敛为持久化与路由层；
  - `pipelines.py`（扇出 24 → 5）拆分为 `pipeline_gene_to_plasmid.py`、`pipeline_mutagenesis.py`、`pipeline_qpcr.py`；
  - `experiment_plans.py`（扇出 27 → 6）抽出 41 动作声明式组合引擎 `experiment_plan_composer.py`；
  - `mcp_server.py`（扇出 49 → 11，纯 JSON-RPC 2.0 传输层）拆分为 `mcp_registry.py`、`mcp_core_tools.py`、`mcp_omics_tools.py`、`mcp_design_tools.py`、`mcp_workspace_tools.py`；
  - `design_cli.py`（扇出 39 → 6）拆分为 `design_cli_common.py`、`design_cli_workspace.py`、`design_cli_molecular.py`、`design_cli_evidence.py`。
- **macOS 前端模块化拆解与全局视觉统一（33 个 Swift 文件，0 警告，96/96 端点零缺失）**：
  - 新增 `DesignTokens.swift`（浅色/深色双模式一等公民表面、Deep Teal 品牌强调色与语义状态色分离、隔离科学画布色板、8 类质粒元件图例与通用组件）、`AppRouter.swift`（将主窗口 23 处零散 `.sheet(isPresented:)` 收敛为单一类型安全 `.sheet(item:)` 路由）、`APIServices.swift`（强类型 DTO 与 SnapGene `.dna` 导出服务）、`SmokeTestRunner.swift` 与 `DesignStudioDemo.swift`；
  - 一步到位落地概念图 ①–⑩ 全局视觉升级（动态标题栏、无边框图标短标签工具栏、`⌘K` 检索胶囊、极简 Source List 侧栏、可拖动 `VSplitView` 分屏、环状质粒双语图例与右下角悬浮缩放胶囊、低饱和 Deep Teal 双链高亮、5 组收束底栏含 SnapGene `.dna` 导出、渐进披露右侧 Inspector 与状态指示灯），并顺手接入 build 20/21 的 MSA `DNA/蛋白` 切换、qPCR 阶段 B 严格定量/熔解排序开关与组学 KPI 摘要卡。
- **全链路自动化验证**：`ruff check` 0 错误、`mypy openmollab`（107 模块）0 错误、源码归档校验 270 文件通过、`swiftc -swift-version 5 -typecheck -warnings-as-errors` 0 警告 0 错误、`verify_frontend_parity.py` PASS、**563 项 `pytest`** 全通过（含新增前后端模块化守卫测试）、隔离 `/tmp` 中英双语原生 `--smoke --lang zh/en` 全通过、以及 `kill -9` 侧车看门狗自动退出实测通过。

## 2026-12-04 负二项差异表达、无标记环境 RNA 与同型双细胞

- 根目录 OpenMolLab 0.13.1 Dev.app build 21，签名 `92b74a176337fb92c4264423ce4ac15f67510fee`。默认 CLI 和 stdio MCP 使用包内 Python 3.13.5，MCP 107 项，schema v17。备份核对后同卷替换，实包复验通过后清理旧包和备份。
- `bulk-rna-de --method negative-binomial --adjust-batch` 接入多样本计数。归档保存批次设计、条件效应、原始和收缩离散度、拟合状态及可导出结果。估计计数需显式允许取整，支持有效长度偏置。
- `single-cell-umi --marker-free-ambient` 用背景和分隔表达群估得 20%，校正后 16,128 UMI。`--detect-homotypic-doublets` 检出 6/8 个合成同型混合，128 个单细胞无误报。校正 MEX 和逐条码评分经便携包和整库备份逐字节恢复。
- ACTB 10/10，第二轮 46 项与上版分类一致。560 项 Python 测试、Swift 类型检查、中英文冒烟和 4 组旧归档回读通过。生产 LIMS 和真实仪器暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/55 OpenMolLab 负二项与单细胞模型实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/56 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/57 OpenMolLab 负二项与单细胞模型实包证据.json>) · [复跑脚本与固定输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/58 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-04 Bulk RNA-seq 差异表达与自动液滴

- 根目录 OpenMolLab 0.13.1 Dev.app build 20，签名 `e03162b5841313c240a3b48f1dfcd5249da19b79`。默认 CLI 与 stdio MCP 使用包内 Python 3.13.5，MCP 107 项，schema v17。备份核对后同卷替换，最终复跑通过后清理旧包与备份。
- `bulk-rna-de`／`analyze_bulk_rna_de` 接入 `rna-count-merge`，支持基因组整数计数与转录本估计计数。导出差异检验、设计、归一化 log 表达和批次校正矩阵。实包核对条件系数、标准误和 p 值，完全混杂正确拦截。冻结归档可逐字节恢复。
- 单细胞 UMI 增加自动深度分界、给定阴性标记的环境 RNA 比例估计和模拟表达混合的双细胞评分。实包估得 40% 污染比例，校正后 13 个 UMI。在另一夹具检出 6/6 异型双细胞，2 个同型未检出。评分不改变计数矩阵。新输出可从项目包或整库恢复。
- ACTB 10/10，第二轮 46 项分类与上版相同。541 项 Python 测试、Swift 类型检查、中英文冒烟和 v16 → v17 迁移通过。生产 LIMS 和真实仪器暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/51 OpenMolLab Bulk RNA-seq 与自动液滴实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/52 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/53 OpenMolLab Bulk RNA-seq 与自动液滴实包证据.json>) · [复跑脚本与固定输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/54 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-04 RNA 转录本定量、计数合并和单细胞液滴

- 根目录 OpenMolLab 0.13.1 Dev.app build 19，签名指纹 `56e29523001743acbe7e8675b69a87a63cbb744a`。默认 CLI 与 stdio MCP 由包内 Python 3.13.5 启动。MCP 106 项，schema v16。备份核对后同卷替换，实包通过两轮后已清理旧包和备份。
- `rna-transcript-quant`／`quantify_rna_transcripts` 导出 EM 估计片段数、有效长度与 TPM。`rna-count-merge`／`merge_rna_counts` 合并相同参考和计数设置的 RNA 报告。定量与合并冻结 CSV 对应结果和来源摘要，可用 `--summary-only` 留存表格并压缩响应。已跑通每样本 21 万转录本的规模样例及整库恢复。
- `single-cell-umi`／`count_single_cell_umis` 新增可选唯一低质量单错配条码修正、UMI 阈值识别和指定比例环境 RNA 扣减。归档同时保留观测、识别和校正矩阵。合成输入中去除 5 个 UMI，校正矩阵重读为 15。背景不足时保留已完成结果。
- ACTB 10/10。第二轮 46 项逐项与上一版核对，29 项闭环、7 项计算、9 项预期拦截、1 项部分完成。504 项 Python 测试、Swift 类型检查、中英文冒烟和隔离 v15 → v16 迁移通过。生产 LIMS 和真实仪器暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/47 OpenMolLab RNA 转录本与单细胞液滴实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/48 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/49 OpenMolLab RNA 转录本与单细胞液滴实包证据.json>) · [复跑脚本与固定输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/50 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-04 RNA-seq 流式处理、索引复用与单细胞 UMI

- 根目录现行 App 0.13.1（build 18）签名为 `ca98a61a4708730dc9834b931798e2fbdee79f39`。默认 CLI 与 MCP 均使用包内 Python 3.13.5，MCP 104 项，工作区 schema v15。旧包先备份，最终验收通过后删除旧包和回滚副本。
- RNA-seq 流式比对、排序及归档 BAM 和 CSI。实包跑通 2,000,003 条读段及 227.1 MiB BAM，以整库备份逐字节恢复。3.06 GiB 参考的分块索引跨 CLI／MCP 复用，缓存损坏会重建。
- 单细胞 FASTQ 可生成 MEX。实包核对基因和条码计数、直接进入既有 QC，以及便携包和完整备份恢复。冻结记录保留 MEX 和来源摘要。
- ACTB 10/10。第二轮 46 项为 29 项闭环、7 项计算、9 项预期拦截、1 项部分完成。476 项 Python 测试和 Swift 类型检查通过。生产 LIMS 和真实仪器继续暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/43 OpenMolLab RNA-seq 流式处理与单细胞 UMI 实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/44 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/45 OpenMolLab 流式处理与 UMI 实包证据.json>) · [复跑脚本和输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/46 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-03 整基因组参考、CSI 和单细胞配对与批次模型

- 根目录现行 App 0.13.1（build 18）签名为 `35be9374e313ae663715487af14cb81222598e4e`。默认 CLI 和 stdio MCP 均从包内启动，MCP 103 项，数据库 schema v14。先备份再换包，最终两轮通过后已清理旧包和回滚副本。
- RNA-seq 可流式导入至多 4 GiB 展开参考并在分块间合并候选。实包 3.06 GiB 参考的跨分块比对与随机访问通过。BAM 与 CSI 原件和冻结分析一起归档，可从便携包和整库备份逐字节恢复，旧 v1 归档仍可读写原 BAM。
- 单细胞支持配对固定效应、分类批次协变量及联合模型。导出设计矩阵、样本聚合和差异结果。完整配对不足保留部分结果，条件与批次完全混杂拒绝分析。
- ACTB 10/10，第二轮 46 项为 29 闭环、7 计算、9 按预期拦截、1 部分完成。462 项 Python 测试及 Swift 类型检查通过。生产 LIMS 和真实仪器继续暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/39 OpenMolLab 整基因组与单细胞模型实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/40 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/41 OpenMolLab 整基因组与单细胞模型实包证据.json>) · [复跑脚本和输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/42 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-03 RNA-seq、单细胞表达分析与实包替换

- 现行根目录 App 为 0.13.1（build 18），签名 `28b8a148f1d0e920541c28865e7ca819a4a98187`。默认 CLI 与 stdio MCP 从包内 Python 3.13.5 启动，MCP 枚举 103 个工具。备份核对后换包，实包通过两轮验收后删除旧包。
- `rna-seq` / `analyze_rna_seq` 提供短读段剪接比对、按 GTF 外显子计数及坐标排序 BAM。文件大小、结果、BAM 和 FASTQ/FASTA/GTF 来源摘要可归档与恢复。
- `single-cell-expression` / `analyze_single_cell_expression` 提供簇标记和独立样本条件比较，导出 CSV、JSON 和样本级原始聚合计数。原矩阵、标签与冻结结果可恢复。独立样本不足会给出部分完成，保持可用聚合。
- ACTB 10/10。第二轮 46 项中，29 闭环、7 计算、9 预期拦截、1 部分完成。两种归档恢复逐字节验证，v13 至 v14 隔离迁移保留旧结果。451 项后端测试及 1 项 Swift 类型检查通过。生产 LIMS 和真实仪器暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/35 OpenMolLab RNA-seq 与单细胞表达实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/36 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/37 OpenMolLab RNA-seq 与单细胞表达实包证据.json>) · [复跑脚本和输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/38 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-03 FASTQ 比对、单细胞下游分析与实包验收

- 根目录 OpenMolLab 0.13.1 Dev.app（build 18）签名指纹为 `adcb4bfd13b46225a3a2a1e8cb6498fa0596d5b9`。默认 CLI 与 stdio MCP 均从包内 Python 3.13.5 启动，MCP 列出 101 个工具。旧包已在实包验收通过后删除。
- `fastq-align` / `align_fastq` 提供本地连续短读段比对、双端片段计数和可选 BED 特征计数。导出比对 TSV、计数 CSV、JSON，归档冻结结果及源文件 SHA-256。
- `single-cell-analyze` / `analyze_single_cell_downstream` 提供稀疏矩阵过滤、库大小归一化、`log1p`、PCA 和 k-means，导出条码、特征、归一化矩阵及 JSON。无法完成聚类时报告部分完成。归档保存矩阵原件、标签和结果。两个流程的便携项目包及完整工作区备份均完成逐字节恢复。
- ACTB 第一轮 10 项通过。第二轮 46 项中，29 项闭环、7 项计算、9 项按预期拦截、1 项部分完成。423 项源码测试一次通过，首次超时的 Swift 类型检查单独复跑通过。中英文原生冒烟、默认入口、155 条 OpenAPI 路径一致性和旧包 v12 到 v13 的隔离迁移通过。生产 LIMS 和真实仪器暂缓。

[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/31 OpenMolLab FASTQ 比对与单细胞下游实包验收.md>) · [逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/32 OpenMolLab 两轮复验矩阵.csv>) · [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/33 OpenMolLab 下游分析与实包证据.json>) · [复跑脚本与输入](<acceptance/01 OpenMolLab 0.13.1 端到端验收/34 OpenMolLab 两轮复跑脚本与固定输入.zip>)

## 2026-12-02 FASTQ、单细胞质控与实包替换

- 现行 0.13.1（build 18）签名指纹为 `338578e960df0474ec2834d10fbd16f15c1caa78`。默认 CLI 和 MCP 都使用包内后端。备份后完成替换，实包复验通过后已删除旧副本。
- FASTQ 和 gzip 双端／单端读段支持流式基础质控。单细胞支持 Matrix Market 和 10x MEX 计数、特征及条码注释。两类分析可导出 JSON/CSV、归档和从冻结结果再导出。FASTQ 归档含来源摘要，矩阵归档含矩阵及标签原件。
- 源码 402 项通过。ACTB 第一轮 10 项通过。第二轮 46 项为 29 项闭环、7 项计算、9 项正确拦截、1 项部分完成。隔离 v11 到 v12 迁移保留 qPCR、dPCR 与凝胶记录。生产 LIMS 和真实仪器暂缓。[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/27 OpenMolLab FASTQ 与单细胞质控实包验收.md>)、[逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/28 OpenMolLab 两轮复验矩阵.csv>)、[实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/29 OpenMolLab FASTQ 与单细胞复验证据.json>)、[复跑脚本](<acceptance/01 OpenMolLab 0.13.1 端到端验收/30 OpenMolLab 两轮复跑脚本与固定输入.zip>)。

## 2026-12-02 本机数字 PCR、凝胶原图与实包替换

- 根目录 0.13.1（build 18）的签名指纹为 `05120107310e23508cd3417965351d0f153c484b`。默认 CLI 与 MCP 均使用包内 Python。先备份并核对旧包，同卷替换后复验，已删除旧包和回滚副本。
- 增加 `dpcr` / `analyze_dpcr`，按 RDML 已分类分区和声明体积计算反应液浓度及 95% 区间。增加 `gel-image` / `analyze_gel_image`，识别泳道及条带，按指定梯度估算区间内大小。待复核图像拒绝归档。两类归档保留原件和分析选项，便携项目包和完整备份均已逐字节恢复。
- 源码 387 项通过，实际工作区结构 v10 到 v11 的隔离迁移通过。ACTB 第一轮 10 项通过。第二轮 46 项为 28 项闭环、7 项计算、10 项正确拦截、1 项部分完成。生产 LIMS 和真实仪器验收暂缓。[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/23 OpenMolLab dPCR 与凝胶原图实包验收.md>)、[逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/24 OpenMolLab 两轮复验矩阵.csv>)、[实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/25 OpenMolLab 本机测量与实包证据.json>)、[复跑脚本](<acceptance/01 OpenMolLab 0.13.1 端到端验收/26 OpenMolLab 两轮复跑脚本和固定输入.zip>)。

## 2026-12-02 补齐五项部分验收并更新实包

- 0.13.1 build 18 已安装在项目根目录，签名指纹 `483600203488f68447aab42b49e33776ec0a4d78`。默认 CLI 与 stdio MCP 共用包内 Python 3.13.5 和同一项目工作区。MCP 现有 94 个工具。备份确认后做同卷交换，实包复验通过后已删除旧包与回滚副本。
- 已覆盖官方 LinRegPCR 扩增分析、SnapGene 新文件、DNA 与蛋白多序列比对、ELISA 4PL 计算及两类归档恢复。本机 LIMS 预览、摘要确认、打包和归档在 CLI 和 MCP 间交接通过。生产联调需系统方提供兼容的本机只读端口、获准的脱敏批次与独立导出。
- 本轮源码 363 项通过，ACTB 第一轮 10 项通过。第二轮 46 项中，26 项闭环通过、7 项计算通过、12 项正确拦截、1 项部分完成。独立的 v9 工作区迁移到 v10 后保留原实测证据。真实酶标仪复验所需资料见报告。[验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/20 OpenMolLab 五项补齐与实包验收.md>), [46 项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/21 OpenMolLab 两轮复验矩阵.csv>), [实包证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/22 OpenMolLab 五项与两轮复验记录.json>)。

## 2026-12-02 后端修复、优化与实包替换

- 根目录现行开发包为 0.13.1（build 18），签名指纹 `9cadb330f50853dcbda8f6899c0249d5ae1cf685`。默认 CLI 和 stdio MCP 都从包内 Python 3.13.5 启动，MCP 读到 CLI 创建的同一项目。旧包和本次备份已在复验通过后清理。
- 带映射的 RDML、XLSX 保留原件、字节数和 SHA-256。便携包超限时明确报告，可使用完整工作区备份恢复。项目包声明已保留原件时，缺少原件或字节数不符会拒绝导入。孔板和待办的实测记录引用在恢复时共同更新，缺少映射的历史记录保留原 ID 并显示警告。
- MCP 的 `run_measurement_workflow` 支持 `require_quantification` 与 `new_batch`。严格定量失败时不会归档。批次完整准备从 3 次减为 2 次，服务端保留独立提交校验。自动化脚本可用 `pipeline --fail-on-blocked` 识别退出码 4，默认草案行为兼容。
- 源码测试 349 项通过，Ruff、mypy、OpenAPI 核对、中英文原生冒烟均通过。根目录实包第一轮 10 项通过。第二轮 46 项中，24 项闭环通过、5 项计算通过、12 项正确拦截、5 项部分完成。剩余项目和复测细节见 [本轮报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/17 OpenMolLab 后端修复与实包验收.md>)、[逐项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/18 OpenMolLab 后端复验矩阵.csv>)、[机器可读证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/19 OpenMolLab 后端实包回归证据.json>)。

## 2026-12-01 后端复审与修复

本轮改动基于本地 Git `e54fa35`，保存在工作树。修复前的 309 项测试在隔离快照全部通过，本次补充覆盖并发、恢复及测量输入的反例。后文的 11 月 30 日验收数字保留为历史记录。

### 已修复

- 方案组合、流水线与方案保存使用 SQLite 事务。失败的组合仅撤销自身写入。CLI 先预留输出目录，项目归属冲突在写入前拒绝。工作区并发初始化时，每个数据库迁移只执行一次。
- 测序验证拒绝倒置和越界目标坐标。全质粒覆盖按目标区间内可判读的对齐计算。方案及其 ZIP 使用实际验证的序列修订、拓扑和名称，新导出的 `.omlp` 在恢复时重建方案的序列链接。
- `workflow` 按实际孔板对照和重复孔异常报告质控。严格定量要求可用的非校准样本比较，并在归档前检查。缺字段的 RDML 清单返回明确错误，同一批内字节相同但文件名或标签不同的记录各自保存。
- 原始 RDML 的 Cq 估算需要显式布尔值，过滤瞬时脉冲和持续漂移。管线将熔解数据与孔位、测定项对应。便携包导出失败时，标准输出、`result.json` 和 `REPORT.md` 一致记录结果。
- 工作区备份保留 XLSX、RDML 原件，备份列表逐项核对完整性。负链 GFF3 跨原点的分段与 CDS phase 可以往返，叠加仅按选定 contig 的长度校验。凝胶匹配先最大化合法配对数，再比较误差。服务启动前已收到 stdin EOF 时也会清理连接文件。

### 验证

- 隔离源码快照全量测试 334 项通过，0 失败、0 跳过，比修复前增加 25 项。48 项重点回归通过。测试保留一条基线已有的 Starlette `TestClient` 弃用警告。Ruff、69 个 Python 文件的 mypy、Swift 5 类型检查和 155 路径的 OpenAPI 一致性检查通过。源码 ZIP 的 208 个条目通过完整性校验，包含四组新增回归。
- 在临时目录从当前源码重新构建 `0.13.1 Dev.app`（build 18）。签名通过，包内 78 个后端源码和数据文件与源码逐字节一致。打包 CLI 通过正常 qPCR、阴性对照有信号和仅有校准样本三个用例。四个打包 MCP 进程并发打开同一新工作区，均列出 89 个工具并成功调用 `list_projects`。中文和英文原生 `--smoke` 均通过。
- 回归入口见 [事务](services/api/tests/test_backend_transactions_review.py)、[测量](services/api/tests/test_backend_measurements_review.py)、[验证与启动](services/api/tests/test_backend_pipeline_review.py)、[备份与格式](services/api/tests/test_backend_boundaries_review.py)。

### 2026-12-01 本机实包替换

- 项目根目录的 [OpenMolLab 0.13.1 Dev.app](OpenMolLab%200.13.1%20Dev.app) 已从本轮源码重建并替换到原路径。版本为 0.13.1（build 18），新包的签名指纹 `CDHash=9c8e6b402e5a1cc2ee2804141f65a992965b8293`。安装后通过 `codesign --verify --deep --strict`，包内 78 个后端源码和数据文件与替换时的源码一致。
- 取消 `OPENMOLLAB_PYTHON` 覆盖后，从项目根目录运行默认的 `tools/openmollab-local` 和 `tools/openmollab-mcp`。通过 CLI 执行跟踪和 MCP 进程命令行确认，两者都启动了当前 App 内的 Python。CLI 通过合成 qPCR 的归档、重跑复用、阴性对照有信号和仅有校准样本时拒写的检查。MCP 列出 89 个工具，能读到 CLI 创建的项目，并拒绝与孔板不匹配的熔解曲线。4 个 MCP 进程并行初始化同一新工作区，每个迁移只执行一次。
- 替换后在隔离工作区运行中文及英文原生 `--smoke` 并通过，退出时会话文件已清理。验证使用临时工作区，现行工作区仍位于 `~/.local/share/openmollab-dev-0.13`。
- 替换前备份了 11 月 30 日的旧包，签名及 3,614 个文件和链接逐项比对通过。安装后上述验证全部通过，旧包及其临时备份已删除。

### 接手注意

- 旧 `.omlp` 可导入，缺少序列 ID 映射时会标记无法恢复的方案引用。含新映射的项目包请使用本次修复后的后端导入。旧快照若漏存了仪器原件，完整性检查会报缺项，需要从仍保留原件的工作区重新备份。

## 2026-12-01 两轮默认 CLI / MCP 复验

- 当时的 App（build 18，`CDHash=9c8e6b402e5a1cc2ee2804141f65a992965b8293`）通过默认 CLI 和 stdio MCP，在独立工作区复跑历史 01–07。第一轮 ACTB qPCR 10 项均通过，定量为 4.4382778883 倍，原始 XLSX、冻结报告及待办关联可跨工作区恢复。第二轮现行包 46 项中，20 项闭环通过、5 项计算通过、11 项正确拦截、10 项部分完成。F01–F21 逐项结论见复验报告。
- 本轮工作树修复严格 qPCR 定量的漏拦截、克隆及仅验证方案漏链引物、qPCR 归档误勾选测序待办，以及 GFF3/EMBL/SnapGene 原件阻断便携包。隔离候选包用默认入口复验了这四处，签名指纹为 `ed14e8984ac9c650ac082e93c7fd5d31cf68ef41`，包内 78 个后端文件与源码快照一致。全量自动测试 338 项通过、0 失败、0 跳过，Ruff 和 69 个 Python 文件的 mypy 通过。计入候选包定向复验后，第二轮为 24 项闭环通过、5 项计算通过、11 项正确拦截、6 项部分完成。
- 这轮复跑时项目根目录仍是上一个包，候选修复随后按下一节验证并替换。项目的数据能力边界和未测集成列在复验报告末节。
- [两轮复验报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/11 OpenMolLab 新包两轮端到端复验.md>) · [46 项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/12 OpenMolLab 新包逐项复验矩阵.csv>) · [复验证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/13 OpenMolLab 新包复验证据.json>)

## 2026-12-01 四处修复实包替换与两轮复验

- 项目根目录的 0.13.1 Dev.app（build 18）已从工作树重新打包并替换。签名指纹为 `CDHash=c566b24a3ad0c1a583871ceec5afcf047d3dff3e`，包内 78 个后端文件与源码一致。旧包与备份比对通过，验收完成后已删除。
- 默认 CLI 和 MCP 均启动根目录 App 内的 Python 3.13.5，MCP 列出 89 项工具。严格 qPCR 定量、引物方案链接、归档待办、跨格式便携包四处修复均已在现行实包复验。原生中文和英文冒烟均通过。
- 第一轮 ACTB 10 项通过。第二轮共 46 项，24 项闭环通过、5 项计算通过、11 项正确拦截、6 项部分完成。旧问题 F01–F21 逐项结论和剩余能力边界见验收报告。本次实包复验未发现新增回归。
- [实包验收报告](<acceptance/01 OpenMolLab 0.13.1 端到端验收/14 OpenMolLab 实包安装与两轮复验.md>) · [46 项矩阵](<acceptance/01 OpenMolLab 0.13.1 端到端验收/15 OpenMolLab 实包逐项复验矩阵.csv>) · [机器可读证据](<acceptance/01 OpenMolLab 0.13.1 端到端验收/16 OpenMolLab 实包复验证据.json>)

## 产品目标

打造**本地优先、开源、零成本分发、中英双语、人机共用的综合分子生物学平台（macOS 原生客户端 + 现代确定性生信引擎 + 端到端自动流水线 + 标准本地 MCP / AI 代理生态）**。人和 AI 代理通过共享本地 SQLite 工作区读写同一个项目、序列、引物库、实验方案、待办清单、实验归档与报告，不做两套产品。所有科学计算由确定性本地引擎完成（Primer3、`primer3-py`、SantaLucia 2004 Zuker 长链折叠、Pryor 2020 256×256 Golden Gate 实测矩阵、Doench 2016 CFD + RS2/3 CRISPR 评分、DNA Chisel 风格 DP+SA 密码子优化、MAFFT/MUSCLE/UPGMA 多序列比对、SADDLE 多重 PCR 优化、全质粒长读长环状起点归位核验、表观遗传 BSP/MSP、等温 LAMP/RPA、RNA 调控 RBS/Kozak/IVT/siRNA、真实电泳凝胶校准测算、日常实验台计算器、在线 SQLite 轮转热备与 `scrypt` + `AES-256-GCM` `.omlp` 加密项目包、3 条端到端自动流水线 `gene-to-plasmid` / `mutagenesis-to-verify` / `qpcr-assay-to-qc`、Biopython/REBASE、本地 BLAST+），预测结果与湿实验验证严格区分（`validation: untested`），默认 100% 离线运行。

## 从这里开始

1. 先读本文件、[项目代理约定](AGENTS.md)、[架构地图与治理基线](docs/architecture/ARCHITECTURE_MAP.md)、[依赖与许可审计说明](services/api/DEPENDENCIES.md)、[零成本发布与 Gatekeeper 指引](docs/RELEASING.md)、[架构决策记录（ADR 0001–0012）](docs/adr/)、[终端工作流](docs/AGENT-WORKFLOW.md) 与 [AI CLI 与 MCP 指南](docs/AI-CLI.md)。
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
- **11 月 30 日实包终验**：当时的 `OpenMolLab 0.13.1 Dev.app` 通过 `codesign --verify --strict`（build `18`）。12 月 1 日的本机实包替换记录见上文。

## 发布前最后两项待办（所有者决策与实机验收）

1. **开源许可证（已落地 MIT 源码 + GPL-3.0-or-later 发行版方案）**：
   - 已落地根目录 `LICENSE`（标准 MIT，`Copyright (c) 2026 KBH`）、`THIRD_PARTY_NOTICES.md`（全量 38 项 `uv.lock` 依赖逐项核查：0 项不兼容，并明确 `Apache-2.0` + `primer3-py` `GPL-2.0-or-later` 组合须按 `GPL-3.0-or-later` 分发）、`docs/licenses/GPL-3.0.txt`（官方 GPL-3.0 全文）及 `tools/build-dmg.sh` 自动打入 GPL-3.0 全文与中英双语分发说明；
   - 建立公开仓库后，可按需在 `tools/build-dmg.sh` 的 `LICENSE-DISTRIBUTION-NOTICE.txt` 中补充正式公开源码仓库 URL。
2. **第二台干净 Apple Silicon Mac 实机验收与公开发布（仅在用户明确同意后执行）**：
   - 使用 `tools/build-dmg.sh` 生成发布版 DMG，在无开发环境的 Apple Silicon Mac 上按 `README-FIRST-OPEN.txt` / `docs/RELEASING.md` 验证 Gatekeeper 首次打开（`xattr -cr` / 右键打开 / 隐私与安全性 → 仍要打开）；
   - 在原生客户端 **设置 (`⌘,`)** 实测选择独立本地 BLAST+ `bin` 目录并持久化生效，核验 `.omlp` 项目包导入导出与外部 AI 客户端（Claude Code / Codex / Cursor / AGY）挂载 `tools/openmollab-mcp` 实测 89 工具 + Resources/Prompts；
   - 经用户确认后创建 GitHub 开源仓库并上传源码归档与零成本离线 DMG（附 SHA-256 校验值）。
