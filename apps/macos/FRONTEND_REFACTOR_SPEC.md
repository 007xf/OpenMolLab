# OpenMolLab 0.7.0 macOS 原生前端全量功能、按钮与交接契约清单

> **状态更新（2026-12-22 `OpenMolLab 0.7.0` / build `29` · 主窗口与二级窗口已重做）**：
> - **当前代码与验收基线**：版本 **`0.7.0`**（`build 29`，`CFBundleDisplayName = OpenMolLab`，正式安装路径 `/Applications/OpenMolLab.app`，沿用开发工作区 `~/.local/share/openmollab-dev-0.5`，SQLite `schema v17`）。前端共 **52 个扁平 Swift 文件（32,056 行）**、**25 个 `WorkspaceSheet` 主窗口路由（全应用 30 处 `.sheet` 路由/挂载 + 2 处 `.popover`）**、**7 组原生菜单（38 主项 + 1 Alternate 项）**、`Client.swift` 保持 **13 个 `@Published`**（`<= 15` 守卫）。后端共 **112 个 Python 模块**、**155 条 OpenAPI 路径**、**107 个默认 MCP 工具**（另含 `--compact` 只读发现模式：4 个目录工具 + 选配 `search_literature`）、**334 个源码归档文件**，本机隔离验收通过 **755 项 pytest + 23 个子测试**、Ruff、mypy 及 `swiftc -swift-version 5 -typecheck -warnings-as-errors`（52 文件 0 告警）。
> - **`0.5.0`–`0.7.0` 已落地并锁定（严禁重做或回退）**：
>   1. **`0.5.0`（build 22）模块化底座与视觉统一**：`DesignTokens.swift`（真 sRGB WCAG-AA 双模式色板、`AppAppearancePreference` / `AppAppearance.shared` 浅色/深色/跟随系统实时切换、配色与按钮样式已由 `0.7.0` 替换）、`AppRouter.swift`（主窗口单一 `.sheet(item:)` 路由）、`APIServices.swift`、`SmokeTestRunner.swift`、`DesignStudioDemo.swift`、空工作区无缝建项导入、`GelLabelLayout` 有界 PAV 防重叠电泳/SVG、全应用 12 文件浅色模式巡检修复，以及后端 C99 计算内核 `libopenmollab_kernels.dylib`。
>   2. **`0.5.1`（build 24）全栈加固**：18 个 Swift 文件状态一致性与英文漏译修复（引物热力学卡/qPCR 标曲双语、PCR `length_bp` 大小显示、BLAST 分页 `total`；`Client.swift` / `ExperimentPlansView.swift` / `PipelinesView.swift` 过期异步响应丢弃；`APIServices.swift` 历史版本导出补传 `&revision=`；`Measurements.swift` 归档与临时结果隔离；`VectorExporter.swift` 非有限坐标防崩溃；`Localization.swift` 非法语言回退）。
>   3. **`0.5.2`（build 25）图谱联动高亮、序列跳转与示例模板**：新增 `MapSite` / `MapFocus` / `SequenceJump`，普通图与大图共享选中焦点并区分同坐标单切酶标签（位点栏/标签/引线/标记同步高亮，支持 `←`/`→` 步进）；「跳转到选区」支持跨 2,400 bp 翻页定位、重复点击与行描边闪烁；新增内置合成示例 `linear-dna.gb`（720 bp）与 `linear-mrna.gb`（480 nt）及空工作区三行示例 `Grid`。
>   4. **`0.5.3`（build 26）AI 论文助手与双语导读（`⌘6`）**：新增 `.paperAssistant` 弹窗与 `Paper*.swift` 系列，支持本地 PDF 检索阅读（`PDFKit` 仅允许文档内跳转）、本地阅读笔记与 Markdown 导出、通用提示词本地预览与显式复制（无 Dot Bridge / 无 AI 账号 / 绝不自动发送）、Anthropic Claude Conjectures 270 条双语猜想包与 10 处原文图号页码跳转，以及 Finder 双击 `.omlpapers` 队列导入（`application(_:open:)`）。
>   5. **`0.6.0`（build 27）离线工具目录（`⌘7`）、查文献与稳健性升级**：新增 `.toolCatalog`（`ToolIndex.swift` + `ToolCatalogView.swift`，加载包内 `ToolCatalog.json` 107 条说明、导入外部 ToolUniverse JSON / 4 条内置离线示例、本地收藏与只读 CLI/MCP `--compact` 配置复制）；在 `⌘6` 新增「查文献」（`Literature.swift` + `LiteratureView.swift`，本地 1–8 个 JSON 按 DOI/PMID/arXiv 合并去重 + 独立手动确认的 Crossref/Europe PMC 公开检索）；升级 `GlobalSearchView` 实时防抖检索（`+`→`%2B`、分类补拉、200 字符上限）、`ProjectExchange` 导入后刷新失败提醒、`ServiceStderrTail` 进程锁精确诊断、工作区备份 v2（纳入 `paper-reader-v1`）。
>   6. **`0.6.1`（build 28）本地论文库归档整理与外置通用论文包**：新增 `PaperFiling.swift`、`PaperFilingViews.swift`、`PaperFilingSmoke.swift`、`PaperPack.swift`、`PaperShelf.swift`，支持按项目/收件箱隔离整理 PDF、通用论文包（`openmollab.paper-pack/v1`）、包内条目与笔记（每项 1 个平级文件夹 + 多分组 + 多 `#标签`，`#4` 查编号 / `#"4"` 查数字标签，组合筛选与「管理」重命名/解绑）；「查文献」支持将当前页一键加入论文库或导出 `.omlpapers`；App 本体不再内置任何论文包或 Anthropic 原文 PDF（旧版已导入共享猜想包保留）。
>   7. **`0.7.0`（build 29）主窗口与二级窗口重做**：主窗口改用系统三栏（`NavigationSplitView` + `.inspector` + 原生工具栏），拆成 `WorkspaceView.swift`、`WorkspaceSidebar.swift`、`WorkspaceEditor.swift`、`WorkspaceInspector.swift`；右栏分「引物 / 注释 / 报告」三页；特征按 Nature（NPG）配色分类并配字形；全部二级窗口统一关闭按钮与主按钮；方向键按上下排布重定。旧顶栏、旧三栏、旧药丸按钮与旧颜色令牌已从代码中删除，不得恢复。
> - **给 Claude 的下一步范围**：**无需重做已完成的前端模块化拆解、主窗口与二级窗口改版、外观模式切换、凝胶排版、图谱焦点联动、论文库/查文献或工具目录核心功能**；若继续推进架构优化，请直接参考文末 **第 11 节「0.7.0+ 前端后续路线图」**，并严格遵守第 0 节全部红线（含新增第 10、11 条机检与隐私/文件安全守卫）。
>
> **重构协作边界（请严格遵守）**：
> 1. **只读/只改 `apps/macos/`**：不要读取 `services/api/` 下的 Python 源码或测试文件，也不要运行 `pytest` 或任何后端 CLI 命令。本文件已将后端所有接口路径、本地子进程契约、存储布局和自动化测试对前端的静态检查规则完整摘出。
> 2. **前端唯一自检命令**（纯 Swift 编译器静态检查，零后端依赖）：
>    ```zsh
>    MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift
>    ```
>    若新增/删除/重命名了 `apps/macos/*.swift`，必须同步更新 `apps/macos/build.sh` 第 32 行的 `xcrun swiftc` 文件列表（**使用双引号 `"$script/FileName.swift"`**），并在交付说明中列出增删的文件名，由验收方同步登记至 `tools/build-source-archive.py` 并运行全套后端测试、`.app` 重编签名、双语 `--smoke`、`--smoke-papers` 及实机功能对账。
> 3. **禁止丢失任何既有功能、按钮、导出格式、快捷键、手势、API 字段、本地子进程隔离契约、POSIX 原子落盘安全检查或原生冒烟钩子**，且**禁止回退 `DesignTokens.swift` / `AppRouter.swift` / `APIServices.swift` / `SmokeTestRunner.swift` / `DesignStudioDemo.swift` 模块化边界、`PlasmidMapView.swift` 非遮挡控制条与焦点联动布局，以及 `Paper*` / `Literature*` / `Tool*` 的离线隐私与只读边界**。

---

## 0. 自动化测试隐藏红线（重构绝对不可破坏）

以下规则由仓库后台自动化测试（`test_architecture.py`、`test_r5_baseline.py`、`test_m3_extensions.py`、`test_m5_distribution.py`、`test_paper_catalog.py`、`test_ai_cli.py`）静态机检，任何一条违背都会导致验收直接失败：

1. **零 Swift 宏约束（Xcode CLT 环境无宏插件）**：
   - 全部 `apps/macos/*.swift`（注释与字符串字面量之外）**严禁出现 `@State`（含 `@SwiftUI.State`、`@ State`）、`@Observable` 或 `#Preview`**。
   - 视图局部或共享状态统一使用 `@MainActor final class ...: ObservableObject` + `@Published` + `@ObservedObject`（或仅对轻量本地缓存/草稿对象使用 `@StateObject`，禁止 `@State`）。
2. **禁止复活废弃符号**：全部 `apps/macos/*.swift` 严禁出现标识符 `SequenceMap`。
3. **唯一 `Dictionary` 扩展约束**：`extension Dictionary` / `extension Object` / `extension [String: Any]` **仅允许存在于 `Support.swift`**（当前提供 `var idKey: String`），严禁在任何其他 `.swift` 文件中声明对 `Dictionary` / `Object` 的 `extension`。
4. **扁平目录与 `build.sh` 单行编译守卫**：
   - 全部前端 `.swift` 文件必须直接放在 `apps/macos/` 根目录（**不可建子目录放 `.swift`**，正则要求 `^[A-Za-z0-9_]+\.swift$`）。
   - `apps/macos/build.sh` 中只能有 **1 条** 活跃 `xcrun swiftc` 命令（当前第 32 行），且每个文件必须写作双引号 `"$script/Foo.swift"`（不能用 `${script}`），与 `apps/macos/*.swift`（当前 52 文件）100% 一一对应、无遗漏、无重复。
   - 保留 `build.sh` 中的 `CFBundleShortVersionString = "0.7.0"`（须与 `openmollab.__version__` 严格一致）、`CFBundleVersion = "29"`、`OpenMolLabWorkspace = ".local/share/openmollab-dev-0.5"`、`CFBundleIconFile = "AppIcon"`、复制 `apps/macos/AppIcon.icns`、复制 4 个离线示例（`examples/linear-dna.gb`、`examples/linear-mrna.gb`、`examples/02 ToolUniverse/01 Catalog.json` → `ToolUniverseCatalog.json`、`examples/02 ToolUniverse/02 References.json` → `ToolUniverseReferences.json`）、生成 `ToolCatalog.json`（`openmollab.cli tools check/export`）、安装 `Contents/Resources/bin/{openmollab-local,openmollab-mcp}`、`tools/build-minimap2-engine.py` + `tools/build-bio-kernels.py` 原生编译、内嵌 Python 运行时对 `mappy`/`pysam`/`primer3` 的导入校验，以及 `Info.plist` 中仅限 `org.openmollab.papers`（`.omlpapers`）的文档类型声明（**仅允许改动第 32 行 `xcrun swiftc` 文件列表，严禁覆盖或回退 `build.sh` 其余部分**）。
5. **零告警编译**：`MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors` 必须 **0 error、0 warning**。
6. **`Client.swift` 瘦身守卫**：`Client.swift` 中的 `@Published var` 数量必须 **`<= 15`**（当前为 13；精细状态放在 `ClientStates.swift` 或各功能独立 `ObservableObject` Store 中）。
7. **自动化测试锁定的精确文件名、符号名与结构（`test_m3_extensions.py` / `test_m5_distribution.py` / `test_paper_catalog.py` / `test_ai_cli.py`）**：
   以下文件、符号声明与字面量必须原样保留（内部实现可重构，但所在文件名与签名/结构不可破坏）：
   - `ClientStates.swift`：`class NavigationState: ObservableObject`、`class SequenceEditorState: ObservableObject`、`class PrimerDesignState: ObservableObject`、`class MeasurementSessionState: ObservableObject`、`class SequenceDiffState: ObservableObject`、`class GlobalSearchState: ObservableObject`
   - `Client.swift`：必须保留 `"linear-dna"` 与 `"linear-mrna"`（`ViewerExample` 枚举，受 `test_m5_distribution.py` 机检）
   - `DesignStudioVisuals.swift`：`struct RawJSONDisclosure: View`、`struct ThermoStructuredView: View`、`struct CodonStructuredView: View`、`struct MSAStructuredView: View`、`struct MultiplexStructuredView: View`、`struct CloningStructuredView: View`、`struct WetlabStructuredView: View`
   - `VectorExporter.swift`：`static func linearMapSVG`、`static func circularMapSVG`、`static func virtualGelSVG`、`static func virtualSDSPageSVG`、`static func sangerTraceSVG`、`static func renderVectorPDF`
   - `SequenceViewer.swift`：`enum SequenceSearchEngine`、`struct SequenceFindBar: View`
   - `PlasmidMapView.swift`：必须包含 `.contextMenu`
   - `WorkspaceToolsView.swift`：`struct SequenceDiffView: View`、`struct GlobalSearchView: View`
   - `Measurements.swift`：`enum Measurement:` 到 `    var id:` 之间的 `case` 声明段必须保留全部 `>= 16` 个不重复原始值（`test_ai_cli.py` 直接按文本解析该段做跨端对齐校验）
   - `PaperCatalog.swift`：必须保留钉死的 `static let digest = "47d2d8f9e80fafdfbbaef4e6db6a431af0dd8e92f01f2fec1d9d8bfba1d99f13"` 与 `static let paperSHA = "ebfa569e18e406e709184356c5f143b25c93129565b8b4c78cdb4bfde1c3a44c"`；`build.sh` 严禁出现 `.omlpapers`、`Claude-Conjectures` 或 `com.adobe.pdf`，且必须包含 `org.openmollab.papers`；所有 `Paper*.swift` 均须在 `build.sh` 与 `tools/build-source-archive.py` 登记
8. **保留全部原生 `--smoke` / `--smoke-papers` 集成验收钩子与独立边界**：
   - `main.swift` 的 `--smoke`、`--smoke-archive-reopen`、`--smoke-papers`、`--capture-paper-views`、`OPENMOLLAB_DATA_DIR` 临时目录安全隔离守卫、`OPENMOLLAB_SMOKE_FIXTURES`、`OPENMOLLAB_SMOKE_PUBLIC_GENBANK`、`OPENMOLLAB_SMOKE_ADVANCED` 保持不变；全部主链路烟测执行函数（`runFreeDesignSmoke()`、`checkViewerNavigation()`、`checkSearchNavigation()`、`runMRNAArchiveSmoke(_:)`、`runMeasurementSmoke(_:)`、`runProjectExchangeSmoke()`、`runProjectArchiveSmoke(_:)`、`checkArchiveAfterReopen()`、`runAdvancedSmoke(_:)`）统一位于 **`SmokeTestRunner.swift`**，严禁复制回 `main.swift`、`ProjectExchange.swift` 或 `Advanced.swift`。
   - `--smoke-papers` 独立烟测链路（不拉起 FastAPI）依次执行 `runPaperSmoke()`（`PaperSmoke.swift` + `PaperFilingSmoke.swift`）、`runCatalogSmoke()`（`ToolCatalogView.swift`）、`runReferenceSmoke()`（`Literature.swift`），并支持 5 个外部测试夹具环境变量（`OPENMOLLAB_CATALOG_FIXTURE`、`OPENMOLLAB_PAPER_FIXTURE`、`OPENMOLLAB_PAPER_PACK_FIXTURE`、`OPENMOLLAB_TOOLUNIVERSE_FIXTURE`、`OPENMOLLAB_REFERENCE_FIXTURE`），不可删除或破坏其校验契约。
9. **模块化与视觉系统机检守卫（`test_macos_modular_architecture_and_design_system_guardrails`）**：
   - 必须保留 5 个独立模块文件：`DesignTokens.swift`、`AppRouter.swift`、`APIServices.swift`、`SmokeTestRunner.swift`、`DesignStudioDemo.swift`。
   - `WorkspaceView.swift` **只能包含 1 处 `.sheet(` 修饰符**，且必须为统一路由 `.sheet(item: c.workspaceSheetBinding, onDismiss: { c.receivePendingCatalogs() })`（禁止退回零散 `.sheet(isPresented:)`）。
   - 全部 `apps/macos/*.swift` **严禁出现 `.controlSize(.mini)`**。
10. **离线隐私、只读工具目录与 POSIX 本地文件安全硬红线（`0.5.3`–`0.6.1` 新增，严禁放宽）**：
    - **零内置 AI 传输**：`PaperPrompt.swift` 仅生成中立提示词文本；`PaperAssistant.swift` 仅在用户于 `PaperPromptPreview` 明确点击「复制提示词」并校验选区未变化后写入本机剪贴板（`.currentHostOnly`）；严禁添加自动发送、API Key、AI 账号或 Dot Bridge 连接。
    - **严格显式联网边界**：全应用默认离线，仅允许两处由人工显式点击触发的联网路径：① `PaperDownload.fetch()`（`PaperReader.swift`，固定 `PaperCatalog.paperURL`、禁重定向/Cookie/缓存、40 MiB 上限、解析前校验 `PaperCatalog.paperSHA`）；② `LiteratureState.searchPublic()`（`LiteratureView.swift`，独立 `onlineQuery` 输入框，绝不绑定到打字、回车 `.onSubmit`、本地搜索、文件导入、翻页或项目切换）。
    - **外链与 PDF 动作白名单**：`ReferenceRecord.trustedLink` / `LiteratureState.trustedLink(for:)` 仅允许 `https://doi.org/<doi>`、`https://pubmed.ncbi.nlm.nih.gov/<pmid>/`、`https://arxiv.org/abs/<arxiv_id>`（无凭据/端口/查询/锚点/`..`）；`PaperPDFCanvas.perform(_:)` 仅放行文档内 `PDFActionGoTo`。
    - **POSIX 硬化读写与只读目录**：`PaperPack`（手写防重复键严格 JSON 解析器）、`PaperFiling`（`organization.json`）、`PaperImportPublisher` 与 `PaperFile.read` 必须保留 `O_NOFOLLOW`、`O_CLOEXEC`、`flock`、inode/dev 校验、暂存 + `renameatx_np(..., RENAME_EXCL)` + `fsync` 及全部字节/数量上限；`ToolCatalogView` / `ToolIndex` 严格只读（绝不执行任何外部 `tu.` 工具），`CatalogProcess` 必须保留 `posix_spawn` + `stdin` 传查询词（不经 `argv`）+ 30s 超时 + 64 MiB 输出上限。

### 0.1 `apps/macos/` 52 个源文件完整地图（32,056 行）

| 模块分组 | 文件清单（行数） |
|---|---|
| **壳层、路由、令牌与底座（8）** | `main.swift` (729)、`Localization.swift` (131)、`DesignTokens.swift` (557)、`Support.swift` (377)、`Client.swift` (845)、`ClientStates.swift` (320)、`AppRouter.swift` (362)、`APIServices.swift` (140) |
| **主工作区、图谱与序列（9）** | `WorkspaceView.swift` (203)、`WorkspaceSidebar.swift` (240)、`WorkspaceEditor.swift` (646)、`WorkspaceInspector.swift` (831)、`WorkspaceToolsView.swift` (540)、`PlasmidMapView.swift` (1870)、`SequenceViewer.swift` (963)、`SequenceOverlaysView.swift` (351)、`VectorExporter.swift` (917) |
| **设计工作台与专业引物（10）** | `DesignStudio.swift` (964)、`DesignStudioTabs.swift` (907)、`DesignStudioVisuals.swift` (1227)、`DesignStudioDemo.swift` (375)、`PrimerWorkflowsView.swift` (1715)、`PrimerWorkflowsVisuals.swift` (956)、`M6ToolsView.swift` (832)、`M7ToolsView.swift` (884)、`M8ToolsView.swift` (1312)、`SmokeTestRunner.swift` (301) |
| **流水线、方案、质控与外围（9）** | `PipelinesView.swift` (1153)、`ExperimentPlansView.swift` (1404)、`Measurements.swift` (1392)、`Conversion.swift` (469)、`AIExport.swift` (558)、`ProjectExchange.swift` (173)、`Advanced.swift` (292)、`PluginWorkbench.swift` (164)、`EnvironmentSettingsView.swift` (482) |
| **论文库、阅读器、论文包与归档（12，0.5.3–0.6.1 新增）** | `PaperAssistant.swift` (702)、`PaperViews.swift` (703)、`PaperShelf.swift` (321)、`PaperPack.swift` (405)、`PaperFiling.swift` (696)、`PaperFilingViews.swift` (475)、`PaperCatalog.swift` (173)、`PaperReader.swift` (400)、`PaperNotes.swift` (175)、`PaperPrompt.swift` (44)、`PaperSmoke.swift` (579)、`PaperFilingSmoke.swift` (263) |
| **查文献与离线工具目录（4，0.6.0 新增）** | `Literature.swift` (162)、`LiteratureView.swift` (501)、`ToolIndex.swift` (309)、`ToolCatalogView.swift` (566) |

---

## 1. 应用壳层、进程生命周期、国际化与 macOS 菜单栏

### 1.1 启动、窗口与本地服务 Watchdog（`main.swift`）
- **窗口与偏好**：
  - 启动先执行 `UserDefaults.standard.set(150, forKey: "NSInitialToolTipDelay")`，并在 `NSApplication.shared` 就绪后与主窗口展示前调用 `AppAppearance.shared.apply()`，通过 `AppearanceRootView` 观察 `AppAppearance.shared` 包装根视图 `Workspace`。
  - 主窗口：`NSWindow(1320×860)`，`minSize = 960×640`，`styleMask = [.titled, .closable, .miniaturizable, .resizable]`，`title = "OpenMolLab"`，`isReleasedWhenClosed = false`，居中打开。
  - `smoke` 模式（含 `--smoke`、`--smoke-archive-reopen`、`--smoke-papers`）用 `.accessory` 激活策略且不弹出窗口；正常桌面态用 `.regular` 并前置聚焦。`--smoke-papers` 不启动 FastAPI 侧车，直接顺序执行 `runPaperSmoke()`、`runCatalogSmoke()`、`runReferenceSmoke()` 并退出。
  - `triggerImportSequence()` (`⌘O`) 与 `triggerPasteSequence()` (`⇧⌘V`) 在空工作区下不再阻断，直接由 `Client.ensureProjectForImport` 无缝创建默认项目后执行导入。
  - **Finder 文件打开队列（`0.5.3`–`0.6.1` 新增）**：`application(_:open:)` 调用 `client.queueCatalogs(urls)`，筛选 `.omlpapers` 文件URL（单批最多入队 8 个，超出计数写入 `paperState.unqueuedCatalogCount`），待 `client.initial()` 完成且无阻塞弹窗时经 `client.receivePendingCatalogs()` 顺序导入并展示（其他弹窗关闭的 `onDismiss` 也会触发排空队列）。
- **工作区路径解析**：优先 `OPENMOLLAB_DATA_DIR`，否则 `~/<Info.plist["OpenMolLabWorkspace"] ?? ".local/share/openmollab">`。`smoke` 模式严格限制路径必须位于 `/private/tmp/`、`/tmp/`、`/private/var/folders/` 或 `/var/folders/`，普通 `--smoke` 与 `--smoke-papers` 要求目录尚不存在，`--smoke-archive-reopen`（非 `--smoke-papers`）要求目录内存在 `archived-project-smoke.json`。
- **Python 侧车拉起与父进程死亡 Watchdog（严禁回退）**：
  - 入口解析 `appPython()`：优先 `Info.plist["OpenMolLabBundledPython"]`（限定 `"PythonRuntime/bin/python3.13"`），回退 `OpenMolLabPython`。
  - 启动参数必须保留：`["-I", "-B", "-m", "openmollab.cli", "--data-dir", root.path, "serve", "--port", "0", "--parent-pid", appPid, "--watch-stdin"]`。
  - **必须向 `Process.standardInput` 绑定真实 `Pipe()` 并强引用保存为 `serviceStdinPipe`**（不要改成 `FileHandle.nullDevice`！App 遭遇 `kill -9` 时内核自动关闭该管道写端，侧车凭 stdin EOF 在 ~0.8 秒内自毁并释放 `.launcher.lock`）。
  - **串行化 stderr 缓冲与精确锁诊断（`0.6.0` 加固）**：通过 `ServiceStderrTail`（`NSLock` 保护，保留末尾 32 KiB）串行化 `readabilityHandler` 与 `terminationHandler` 对 `errPipe` 的读取；捕获端口并读取 `<root>/session-token` 完成握手后调用 `client.initial()` 与 `client.receivePendingCatalogs()`。
  - **40s 启动超时**检查：若 `client.ready == false` 调用 `fail(...)`。
  - **异常退出精准诊断（`terminationHandler`）**：通过 `stderrTail.finish(...)` 读尽剩余 stderr；仅当 `code == 2` 且逐行包含精确标记 `"OpenMolLab: WORKSPACE_LOCKED: Another OpenMolLab instance is already using this workspace."` 时判定为工作区锁冲突并给出双语提示；否则展示退出码与 stderr 末行。
  - **`fail(_:)` 必须同步更新 `client.status` 与 `client.lastError`**，关闭 `serviceStdinPipe` 并终止子进程；桌面态弹 `NSAlert` 后退出，smoke 态写 stderr 并 `exit(1)`。
  - **有界退出（防卡死）**：`applicationShouldTerminateAfterLastWindowClosed` 返回 `true`；`applicationShouldTerminate` 与 `stopServiceSync(timeoutSeconds: 2.5)` 先关 `serviceStdinPipe` + `p.terminate()`，异步轮询最多 **2.5 秒**，仍未退出则 `Darwin.kill(pid, SIGKILL)` 再等最多 0.5 秒后回复 `.terminateLater` 完成，绝不调用无超时 `waitUntilExit()`。

### 1.2 双语国际化与外观模式系统（`Localization.swift` & `DesignTokens.swift`）
- **语言系统（`Localization.swift`）**：
  - 枚举：`AppLang`（`.zh` / `.en`）、`AppLangPreference`（`.system` / `.zh` / `.en`）。
  - 优先级：`--lang <zh|en>` > 环境变量 `OPENMOLLAB_LANG` > `UserDefaults("openmollab.language")` > 系统首选语言检测（中文前缀→`.zh`，其余全部→`.en`）。
  - `AppLocale.shared` 维护 `preference` / `lang` / `onChange`，切换语言时 **实时更新全部 SwiftUI 视图与全部 7 组 macOS 原生菜单栏标题**。
  - 全局助手：`tr(_ zh:, _ en:)`（`@MainActor`）、`trAny(_ zh:, _ en:)`（非 MainActor 安全）、`Client.t(_ zh:, _ en:)`。
- **外观模式系统（`DesignTokens.swift`，`0.5.0` 已落地）**：
  - 枚举：`AppAppearancePreference`（`.system` / `.light` / `.dark`，中文：`跟随系统 / 浅色（白天）/ 深色（夜间）`；英文：`Follow System / Light / Dark`）。
  - 优先级：`--appearance <system|light|dark>` > 环境变量 `OPENMOLLAB_APPEARANCE` > `UserDefaults("openmollab.appearance")` > 默认 `.system`。
  - `@MainActor final class AppAppearance: ObservableObject`（单例 `AppAppearance.shared`）监听 `DistributedNotificationCenter` 的 `AppleInterfaceThemeChangedNotification` 实时同步 `systemIsDark`，并通过 `apply()` 直接同步 `NSApp.appearance`（`nil` / `.aqua` / `.darkAqua`）且保持各窗口与 `.sheet` 的 `win.appearance = nil` 继承全局外观（避免 SwiftUI `.preferredColorScheme(nil)` 返回跟随系统时遗留旧 `colorScheme` 的 macOS 已知缺陷），实现主窗口、弹窗、菜单、`NSOpenPanel` 与 `NSAlert` 全链路零闪烁即时切换。

### 1.3 macOS 原生菜单栏（全部 7 大菜单、38 主项 + 1 Alternate 项）
全部支持中英实时刷新：

| 菜单 | 菜单项（中 / 英） | 快捷键 | 动作 |
|---|---|---|---|
| **OpenMolLab** | 设置… / Settings… | `⌘,` | 开关 `nav.showEnvironmentSettings` |
| | 隐藏 OpenMolLab / Hide OpenMolLab | `⌘H` | `NSApplication.hide(_:)` |
| | 隐藏其他 / Hide Others | `⌥⌘H` | `NSApplication.hideOtherApplications(_:)` |
| | 全部显示 / Show All | — | `NSApplication.unhideAllApplications(_:)` |
| | 退出 OpenMolLab / Quit OpenMolLab | `⌘Q` | `NSApplication.terminate(_:)` |
| **文件 / File** | 新建项目… / New Project… | `⌘N` | 清空名称并开 `nav.showNewProject` |
| | 从文件导入序列… / Import Sequence… | `⌘O` | `client.importFile(nav.format)` |
| | 粘贴序列… / Paste Sequence… | `⇧⌘V` | `format=="snapgene"` 时切 `"fasta"` 并开 `nav.showPaste` |
| | 保存报告 / Save Report | `⌘S` | `client.report(includeEvidence: design.includeMeasurements)` |
| | 导出当前序列 (GenBank)… / Export Sequence (GenBank)… | `⇧⌘E` | 导出 `sequence.gb` |
| | 关闭 / Close | `⌘W` | 先 `dismissActiveSheet()`，无弹窗则关窗 |
| **编辑 / Edit** | 撤销 / Undo | `⌘Z` | `undo:` |
| | 重做 / Redo | `⇧⌘Z` | `redo:` |
| | 剪切 / Cut、拷贝 / Copy、粘贴 / Paste、全选 / Select All | `⌘X/C/V/A` | 标准 `NSText` 编辑链 |
| | 序列内查找 (DNA / IUPAC / 6框)… / Find in Sequence… | `⌘F` | 切换 `ed.findVisible` |
| | 跨项目全局检索… / Global Workspace Search… | `⌘K` | 开关 `nav.showGlobalSearch` |
| **显示 / View** | 显示 / 隐藏左侧栏 / Toggle Left Sidebar | `⌥⌘S` | 切换 `nav.showLeftSidebar` |
| | 显示 / 隐藏右侧分析栏 / Toggle Right Inspector | `⌥⌘I` | 切换 `nav.showRightInspector` |
| | 切换到下一种序列视图 / Next Sequence View | `⌥⌘T` | `ed.sequenceViewMode` 依次切换 `split` → `map` → `dsdna` → `plain` |
| | 放大序列图谱 / Zoom In Sequence Map | `⌘=` (alt `⇧⌘+`) | `viewerState.mapPan.stepZoom(by: 0.5)` |
| | 缩小序列图谱 / Zoom Out Sequence Map | `⌘-` | `viewerState.mapPan.stepZoom(by: -0.5)` |
| | 实际大小 / Actual Size | `⌘0` | `viewerState.mapPan.reset()` |
| | 刷新工作区 / Refresh Workspace | `⌘R` | `client.refreshWorkspace()` |
| | 进入 / 退出全屏 / Toggle Full Screen | `⌃⌘F` | `NSWindow.toggleFullScreen(_:)` |
| **工具 / Tools** | 设计工作台… / Design Studio… | `⌘1` | 开关 `client.showDesignStudio` |
| | 自动流水线… / Automated Pipelines… | `⌘2` | 开关 `nav.showPipelines` |
| | 序列对比… / Sequence Diff… | `⌘3` | 开关 `nav.showDiff` |
| | 实验记录与质控… / Measurements & QC… | `⌘4` | 开关 `meas.showMeasurements` |
| | 实验方案中心与分发… / Experiment Plans & Export… | `⌘5` | 开关 `nav.showExperimentPlans` |
| | AI 论文助手… / AI Paper Assistant… | `⌘6` | `client.showPaperReader()` |
| | 工具目录… / Tool Catalog… | `⌘7` | 开关 `nav.showToolCatalog`（`openSheet(.toolCatalog)`） |
| | 自由设计引物 / Run Primer Design | `⇧⌘D` | `client.designPrimers()` |
| | 质粒元件自动注释 / Auto-Annotate Sequence | `⇧⌘A` | 非 mRNA 调 `autoAnnotateSequence(apply: true)` |
| **窗口 / Window** | 最小化 / Minimize、缩放 / Zoom | `⌘M` / — | `performMiniaturize` / `performZoom` |
| **帮助 / Help** | 键盘快捷键一览… / Keyboard Shortcuts… | `⌘/` | 开关 `nav.showShortcuts` |

---

## 2. 共享底座、网络客户端与状态管理

### 2.1 `Support.swift` 共享工具与组件
- 基础类型与 JSON 工具：`Object` (`[String: Any]`)、`str(_:_:)`、`num(_:_:)`、`items(_:)`、`pretty(_:)`、`appPython()`、`AppError`、**唯一** `Dictionary.idKey` 扩展。
- 共享 UI 组件（重构可升级视觉，但语义与交互契约须保留）：
  - `ScrollablePillTabBar<Item>` / `ScrollableStringTabBar`：横向可滚动标签条，永不撑爆或裁切父容器。
  - `ReadableEmptyState`：居中图标 + 标题 + 说明文本空态占位。
  - `StudioKpiCard`：固定高度 KPI 指标卡，带单行截断缩放到 0.82 与 `.help(...)` 提示。
  - `InstantTooltipController` + `.instantTooltip(_:owner:)`：80ms 极速非激活原生 `NSPanel` 悬浮提示，鼠标点击/滚轮/按键自动销毁且防越屏。
  - `InlineErrorBanner(c: c)`：当 `!c.lastError.isEmpty` 时在弹窗/工作台顶部展示红色警告条（可选中错误文案 + `关闭提示`/`Dismiss` 按钮清零 `c.lastError`）。
  - `CatalogSelectionList<Item, Content>`（`0.6.0` 新增，用于 `PaperShelf` / `ToolCatalogView` / `LiteratureView`）：采用 `ScrollViewReader` + `LazyVStack` + `DesignTokens.selectionHighlight`，确保非激活 Sheet 内选中行依然清晰可读，支持 `.focusable()` + `.onMoveCommand` 上下键选择、切换选中自动平滑滚入视口，并附加 `.accessibilityAddTraits(.isSelected)`。

### 2.2 `Client.swift` & `ClientStates.swift` 核心行为契约
- **`Client` 13 个 `@Published`**（须维持 `<= 15`）：`lang`, `status`, `lastError`, `ready`, `busy`, `currentJob`, `jobProgress`, `jobStage`, `showReferenceLibrary`, `showPluginWorkbench`, `showDesignStudio`, `showExcelWizard`, `showRDMLWizard`。
  - 就绪默认状态文案已更新为 `"已连接本机 · 默认离线"` / `"Connected locally · Offline by default"`（随 `lang` 切换自动刷新）。
- **26 个细粒度子 Store**（`0.5.3`–`0.6.1` 新增 2 个顶级 Store + 2 个嵌套 Store）：`nav`, `ed`, `design`, `meas`, `referenceState`, `pluginState`, `studioState`, `wizardState`, `viewerState`, `sangerAssemblyState`, `crisprEditState`, `workflowState`, `featureEditorState`, `diffState`, `globalSearchState`, `proposalState`, `wholePlasmidState`, `universalPrimerState`, `isoformState`, `m7State`, `m8State`, `pipelinesState`, `plansState`, **`paperState`（`PaperAssistantState`，内嵌 `literature: LiteratureState` 与 `filing: PaperFiling`）**, **`toolCatalogState`（`ToolCatalogState`）**, `envState`；另持 `pendingCatalogs: [URL]` 待导入论文包队列。
- **示例导入与过期异步防护（`0.5.1`–`0.6.0` 加固）**：
  - `ViewerExample`（`.dna = "linear-dna"` / `.mrna = "linear-mrna"`）+ `importViewerExample(_:)` 从 `Bundle.main` `Examples/` 加载合成 GenBank 占位示例并自动归入默认项目「图谱示例 / Map examples」。
  - `selectProject` / `selectSequence` 切换时调用 `viewerState.resetSequence()` 并用请求前后 `pid`/`sid`/`revision` 与 `Task.isCancelled` 校验丢弃过期异步响应（包括 `loadUniqueCuttersForMap()`）。
- **网络与安全**：`URLSessionConfiguration.ephemeral`（禁 Cookie、禁代理、35s 超时）；`raw()` 强制断言 `url.host == "127.0.0.1" && url.port == origin.port` 并附带 `Authorization: Bearer <token>`；非 2xx 解析 JSON `error.code` + `error.message`。
- **大型归档流式下载与 SHA-256 校验（build 20 新增，严禁改为内存 `Data`）**：`Client.swift` 引入 `CryptoKit` 并提供 `saveArchivedFile(_ uri: String, suggested: String)`，通过 `session.download(for:)` 直接流式落盘暂存，按 1 MiB 分块计算 `SHA256` 核对响应头 `X-Content-SHA256`，校验通过后原子替换目标文件（用于数百 MiB 的 `bam` / `matrix` / `droplet_analysis` 归档导出）。
- **非静默任务调度 `Client.work(_:_:)`（严禁改回静默丢弃）**：
  - `!ready` 时写入明确提示 `"本地服务仍在启动，请稍候再试。"` / `"Local service is still starting; please try again shortly."`。
  - `isWorking == true` 时立即置 `busy = true` 并写入 `"正在执行「\(activeTaskTitle)」，请稍候完成后再操作。"`，不静默吞掉用户点击。
  - 正常执行：180ms 延迟才置 `busy = true`（防短请求闪烁）；成功清零 `lastError` 并设状态 `"…：完成"`；抛错时同时写入 `lastError` 与 `status`。
- **轻量静默区间刷新 `inspectRangeQuietly()`**：切换特征/单切酶步进时取消前序任务刷新 `ed.metrics`/`ed.display`，不闪烁 `busy`。
- **异步作业轮询 `job(_:_:)`**：最多 650 次 × 200ms 轮询 `GET /api/v1/jobs/{id}`，实时更新 `currentJob`、`jobProgress`（0–100）、`jobStage`。
- **弹窗互斥与管理**：`dismissActiveSheet()` 覆盖全部 **27 个** 弹窗开关（25 个 `WorkspaceSheet` + `viewerState.showExpandedMap` + `meas.showMeasurementsWholePlasmid`）；`hasBlockingSheetOpen` 覆盖除 `viewerState.showExpandedMap` 外的 **26 个** 弹窗（让大图窗内依然可用 `←`/`→` 切特征或单切酶）；`presentSheet(_:)` 先关旧弹窗再异步开新弹窗。
- **跨项目全局检索请求模型（`ClientStates.swift`，`0.6.0` 加固）**：新增 `WorkspaceSearchRequest: Hashable`（`path(onlyCategory:)` 将字面 `+` 编码为 `%2B` 防止表单解码成空格），`GlobalSearchState` 改用 `revision`/`loading`/`problem`/`completed` + `perform(_:fetch:)`，当所选分类在合并前 100 条中被截断时自动补发 `types=<category>` 请求并校验 `Task.checkCancellation()`。

---

## 3. 主工作区与全应用弹窗注册表（`Workspace*.swift`）

### 3.1 全应用全部 30 个 `.sheet` 路由/挂载 + 2 个 `.popover` 注册与归属（严禁重复绑定同一开关！）
1. **主窗口 `Workspace` 经 `AppRouter.swift` 单一 `.sheet(item: c.workspaceSheetBinding, onDismiss: { c.receivePendingCatalogs() })` 统一挂载的全部 25 个 `WorkspaceSheet` 路由**（`WorkspaceSheet` 枚举 + `WorkspaceSheetRouterView`，严禁在 `WorkspaceView.swift` 新增第二处 `.sheet(`）：
   - `$nav.showNewProject`（`.newProject`）：新建项目表单（`TextField` + `取消` + `创建`）
   - `$nav.showPaste`（`.paste`）：粘贴导入序列（格式 `Picker` + `TextEditor` 540×240 + `取消` + `导入`）
   - `$nav.showEdit`（`.edit`）：编辑当前序列（名称 `TextField` + mRNA 只读说明或 `TextEditor` + `取消` + `保存`）
   - `$m.showMeasurements`（`.measurements`）→ `MeasurementsView`
   - `$c.showReferenceLibrary`（`.referenceLibrary`）→ `ReferenceLibraryView`
   - `$c.showPluginWorkbench`（`.pluginWorkbench`）→ `PluginWorkbenchView`
   - `$c.showDesignStudio`（`.designStudio`）→ `DesignStudioView`
   - `$c.showExcelWizard`（`.excelWizard`）→ `ExcelMappingWizardView`
   - `$c.showRDMLWizard`（`.rdmlWizard`）→ `RDMLMappingWizardView`
   - `$nav.showFeatureEditor`（`.featureEditor`）→ `FeatureEditorView`
   - `$nav.showLineage`（`.lineage`）→ `ConstructLineageView`
   - `$nav.showDiff`（`.diff`）→ `SequenceDiffView`
   - `$nav.showGlobalSearch`（`.globalSearch`）→ `GlobalSearchView`
   - `$nav.showProposalReview`（`.proposalReview`）→ `AIDesignProposalView`
   - `$nav.showUniversalPrimers`（`.universalPrimers`）→ `UniversalPrimerMatchSheet`
   - `$nav.showHotBackups`（`.hotBackups`）→ `HotBackupSheet`
   - `$nav.showPipelines`（`.pipelines`）→ `PipelinesSheetView`
   - `$nav.showExperimentPlans`（`.experimentPlans`）→ `ExperimentPlansSheetView`
   - `$nav.showPaperAssistant`（`.paperAssistant`，`⌘6`，`0.5.3` 新增）→ `PaperAssistantView`
   - `$nav.showToolCatalog`（`.toolCatalog`，`⌘7`，`0.6.0` 新增）→ `ToolCatalogView`
   - `$nav.showEnvironmentSettings`（`.environmentSettings`）→ `EnvironmentSettingsSheetView`
   - `$nav.showShortcuts`（`.shortcuts`）→ `KeyboardShortcutsSheetView`
   - `$m.showWholePlasmid`（`.wholePlasmid`）→ `WholePlasmidVerifySheet`（**主界面入口专用开关**）
   - `$d.showCurve`（`.curve`）：qPCR 标准曲线 JSON（`TextEditor` 560×210 + `取消` + `计算`）
   - `$d.showValidation`（`.validation`）：实验复核记录（批次/方法/日期/备注 4 个 `TextField` + 结论 `Picker` [`untested`/`passed`/`failed`/`review`] + `取消` + `保存`）
2. **`MeasurementsView` 内部嵌套注册的 4 个 `.sheet`**：
   - `$m.showAI` → `AIExportView`
   - `$m.showSangerAssembly` → `SangerAssemblyView`
   - `$m.showCrisprEdit` → `CrisprEditView`
   - `$m.showMeasurementsWholePlasmid` → `WholePlasmidVerifySheet`（**必须使用独立开关 `showMeasurementsWholePlasmid`，绝不可复绑 `showWholePlasmid`！**）
3. **`InteractiveSequenceMap` 内部注册的 1 个 `.sheet`**：
   - `$v.showExpandedMap` → 全尺寸质粒/线性大图窗（`760×560` 最小 / `920×680` 默认）。
4. **`PaperFilingViews.swift` 内部注册的 2 个 `.popover`（`0.6.1` 新增）**：
   - `FilingFilterContent`「管理 / Manage」弹窗（重命名/新增/解绑文件夹、分组与标签）；
   - `FilingEditorContent`「整理 / Organize」弹窗（为单份 PDF、整包、条目或笔记分配文件夹、多分组与多 `#标签`）。

### 3.2 主窗口外壳与工具栏（`WorkspaceView.swift`）
- `NavigationSplitView`（左栏 200–320 pt，默认 232）+ 中栏（最小 440 pt）+ `.inspector`（280–400 pt，默认 304）。`NSHostingView.sceneBridgingOptions` 把工具栏接到 `main.swift` 建立的窗口。左右两栏分别由 `nav.showLeftSidebar`（`⌥⌘S`）和 `nav.showRightInspector`（`⌥⌘I`）控制。
- 原生工具栏按任务分组，窗口变窄时由系统收进溢出菜单：
  - 设计：`工作台` / `Studio`（`⌘1`）、`流水线` / `Pipelines`（`⌘2`）
  - 比对与记录（无项目时禁用）：`对比` / `Diff`（`⌘3`）、`质控` / `QC`（`⌘4`）、`方案` / `Plans`（`⌘5`）
  - 查资料：`论文` / `Papers`（`⌘6`）、`工具目录` / `Catalog`（`⌘7`）
  - `数据` / `Data` 下拉菜单
  - 右侧：`检索`（`⌘K`）、`设置`（`⌘,`）、右栏开关
- **`数据` / `Data` 下拉菜单（全部 14 项，4 组，零遗漏）**：
  1. `备份到新目录…` / `Backup to New Folder…` (`c.archive(restore: false)`)
  2. `从备份恢复到新目录…` / `Restore Backup to New Folder…` (`c.archive(restore: true)`)
  3. `自动本地热备管理…` / `Local Hot Backups…` (`nav.showHotBackups = true`)
  4. `导出序列项目包…` / `Export Sequence Package…` (`c.exportSequencePackage()`)
  5. `导出项目包（含实验归档和报告）…` / `Export Package (with Archives & Reports)…` (`c.exportSequencePackage(includeArchive: true)`)
  6. `导入项目包…` / `Import Project Package…` (`c.importSequencePackage()`)
  7. `本地参考库…` / `Local Reference Library…` (`c.showReferenceLibrary = true`)
  8. `批量导入实验数据（ZIP）…` / `Batch Import Lab Data (ZIP)…` (`c.importLaboratoryBatch()`)
  9. `导入 Excel、RDML 或生成转换提示词…` / `Import Excel, RDML, or Conversion Brief…` (`c.chooseInstrumentImport()`)
  10. `隔离插件工作台…` / `Isolated Plugin Workbench…` (`c.showPluginWorkbench = true`)
  11. `打开 AI 流程验收结果…` / `Review AI Workflow Result…` (`c.reviewAgentWorkflow()`)
  12. `导出项目上下文给 AI…` / `Export Project Context for AI…` (`c.projectContext()`)
  13. `审核并应用 AI 草稿…` / `Review & Apply AI Draft…` (`c.chooseProjectDraft()`)
  14. `审阅并批准 AI 实验设计提案…` / `Review & Approve AI Design Proposal…` (`nav.showProposalReview = true`)

### 3.3 主窗口三栏全部控件
1. **左栏 `WorkspaceSidebar`**：
   - `项目` 区段头右侧 `+` 新建项目（`⌘N`）。项目可展开，当前项目下列出序列：环状/线性图标、短名、等宽长度；悬停显示完整名称。
   - 底部固定 `+ 导入 ▾`（`ImportMenuItems`，与起始页共用）：从文件导入（FASTA/GenBank/EMBL/SnapGene `.dna`/GFF3/DNA 文本）、粘贴序列（`⇧⌘V`）、论文 PDF 或论文包、示例模板（线性 DNA 720 bp / mRNA 480 nt）、内置参考转录本、经典基础载体。没有项目时自动建项。
2. **中栏 `WorkspaceEditor`**，自上而下：
   - `EditorHeader`（3 档自适应）：短名与一行元信息；视图分段 `分屏 | 图谱 | 双链 | 文本`（最窄时为下拉）；修订菜单；`查找`（`⌘F`）；`编辑`；`导出` 菜单（FASTA / GenBank / EMBL / GFF3 / SnapGene / ORIGINAL）；`···` 菜单（血缘谱系、通用测序引物［mRNA 禁用］、恢复为当前修订副本；窄时并入修订与编辑）。
   - 条件 `SequenceFindBar`。
   - `SelectionBar`（3 档自适应）：起点/终点 `TextField`（**0-based 半开区间**）、`查看 ▾`（读反链、附带翻译）、区间摘要，以及 `定位`、`设为目标`、`复制`、`重置`（窄时并入 `操作` 菜单）。选区操作只在这一处出现。
   - 内容区：`分屏` 为可拖动的 `VSplitView`（上图谱、下双链）；其余三种为单一视图。环状序列的双链视图上方带 `OverviewRuler`，显示特征、选区与当前视口，可点按或拖动定位。
   - 未选序列时显示 `WorkspaceStartPage`：`导入序列`、`新建项目` 与环状质粒 / 线性示例 / 参考转录本三行快捷入口。
3. **右栏 `WorkspaceInspector`**，三页：
   - **引物**：预设 4 项、范围（全长 / 选区）、候选数、`高级参数`（产物大小、Tm 最低/最适/最高、ΔTm、7 项聚合酶、F/R 5′ 接头、BLAST 参考库、跨外显子接头、TaqMan 探针、避让模板发夹 + `扫描发夹`）、主按钮 `自由设计`（`⇧⌘D`）；候选列表带产物位置条；选中候选后显示订购序列、`复制` 与 `热力学` / `模板模拟` / `BLAST` / `实验记录` 四行检查；底部固定 `附最近 20 条归档` 与 `保存报告`（`⌘S`）。
   - **注释**：特征列表（字形、名称、类型、坐标、链，行上右键为图谱同一菜单，前 160 条）、单切酶位点列表、原始 JSON；底部 `自动注释`（`⇧⌘A`）、`编辑特征…`（mRNA 禁用）、`单切酶` 开关。
   - **报告**：历史报告与 `下载报告`、`打开导入报告`、`实测质控` 三项（qPCR 标准曲线、Sanger / qPCR 实验与归档 `⌘4`、全质粒长读长核验）；有新结果时出现可关闭的 `最近结果`。
4. **底部状态栏**：状态图标（就绪 / 处理中 / 出错，形状不同）+ 作业进度与阶段 + 可选中的状态文字 + 条件 `取消作业` + 条件清除报错 + `快捷键 ⌘/`。

### 3.4 `WorkspaceToolsView.swift`（2 个独立 Sheet）
- **`SequenceDiffView`**（`740×540` min / `880×620` ideal）：
  - `关闭` (`.cancelAction`)；左/右序列选择器（各含分段 `Picker` `项目序列`/`粘贴 DNA`、序列 `Picker` + 修订 `Picker` 或 `TextEditor`）；`Toggle("仅显示含差异的比对块")`、`Button("交换 A/B")`、主按钮 `执行序列对比` (`POST /tools/sequence-diff`)。
  - 结果：5 张 KPI 卡、全等提示或前 100 处变异（含 CDS 蛋白效应色标 `silent/missense/nonsense/frameshift/start_lost`）、前 120 块彩色差异对齐块、`RawJSONDisclosure`。
- **`GlobalSearchView`**（`720×500` min / `820×560` ideal，`0.6.0` 升级）：
  - `关闭` (`.cancelAction`)；打开自动聚焦搜索 `TextField`（`@FocusState`、内嵌清除 `×` 按钮、输入上限 200 Unicode 字符、实时 240 ms 防抖 `.task(id: request)`，回车或点 `搜索` 递增 `s.revision` 立即重查）；
  - `Toggle("仅当前项目")`、`Toggle("包含已归档项目")`；加载中展示 `ProgressView`，结果就绪前（`s.completed != request`）不展示旧范围陈旧数据，错误展示红色可选中 `s.problem`；
  - 6 个分类药丸按钮（`all`/`project`/`sequence`/`primer_pair`/`report`/`evidence_run`），字面 `+` 正确转义 `%2B`，所选分类在合并页截断时自动补拉 `types=<cat>`；结果行点击在 `c.busy` 时禁用，点击自动跨项目切换并跳转至对应序列、Design Studio 引物库、报告或实测归档。

---

## 4. 交互式图谱、双链六框序列视图、特征/血缘与矢量导出

### 4.1 交互式质粒/线性图谱（`PlasmidMapView.swift`）
- **性能与交互契约（重构不可回退）**：
  - 环状图采用双状态隔离：`SettledCircularCanvasHost`（仅观察 `MapRenderState.renderedZoom`，像素面积 `<= 6_000_000 px²` 开 Metal `.drawingGroup()`）+ `PannableCircularViewport`（仅观察 `MapPanState`，纯 GPU `.scaleEffect` + `.offset`，120ms 防抖后高清重绘）。
  - 环状原生层 `CircularMapInteractionNSView`（`NSViewRepresentable`）：放大且 `"pan"` 模式左键拖拽平移（光标 `.openHand`↔`.closedHand`）；否则角度拖拽环状选区（`.crosshair`，支持跨原点）；双击复位 `1.0×`；放大态双指 `scrollWheel` 平移；触控板 `magnify` 捏合缩放并在松手提交。
  - 线性图：`layoutLinearMap` **严格按基因组坐标分配最多 4 条箭头轨道（Zoom-invariant，缩放 1.0×–5.0× 永不跳轨）**，下方独立错列呼出标签带 + 直线/三次 Bézier 引线；`DragGesture` `<4px` 点击命中箭头或标签，`≥4px` 水平框选；支持 `MagnifyGesture` 捏合缩放。
  - 本地键盘监听由 `WorkspaceEditor` 安装，四种视图下都有效，逻辑在 `SequenceMapActions.handleKey(_:)`；文本框获得焦点、有修饰键或有其他弹窗时不拦截。已选中特征或位点时 `←`/`→` 沿图谱前后移动；右栏停在「注释」页时 `↑`/`↓` 逐条移动；`Esc` 取消选中。大图窗内 `←`/`→` 仍可用。
  - **统一焦点与跨窗同步（`0.5.2` 新增）**：`SequenceViewerState` 使用 `mapFocus: MapFocus?`（`.feature(Int)` / `.site(MapSite)`，其中 `MapSite` 同时携带 `(enzyme, pos)` 区分同坐标不同酶名）替代单一特征下标；普通图与大图窗共享同一 `mapFocus`，切换序列/修订自动调用 `viewerState.resetSequence()` 清空旧焦点。
- **全部控件**：
  - 图谱上方一行：只列当前序列出现的分类图例（字形 + 名称）、`单切酶` 开关（首次自动扫描）、导出菜单（`导出高清矢量 SVG…`、`导出论文级 PDF…`）。
  - 图谱下方一行（不遮挡画布）：`‹ ›` 前后移动、`i/N` 与当前特征或位点的操作菜单、缩放滑块与倍率、环状图拖拽模式、大图窗按钮。
  - 条件发夹提示条：`清除高亮`/`Clear` 按钮。
  - 特征菜单（图谱、右栏列表、大图丝带共用，**6 项**）：`以此特征设计 PCR 引物`、`设计 CRISPR gRNA`、`以此位点定点突变`、`加入 Gibson / Golden Gate 克隆部件`、`蛋白理化性质 & SDS-PAGE` [非 mRNA]、`编辑序列特征…`。
  - 位点菜单（**3 项**）：`设为双酶切克隆 5′ 酶`、`设为双酶切克隆 3′ 酶`、`加入虚拟酶切电泳`。选中位点聚焦 ±3 bp，同坐标的不同酶名可单独选择。
  - 大图窗 `expandedMapSheet`：含缩放条、图例、单切酶开关、导出图谱菜单、关闭按钮、大图，以及特征丝带（前 80 条）与单切酶丝带。

### 4.2 高性能双链六框序列视图与序列内查找（`SequenceViewer.swift`）
- **性能契约（严禁回退至每帧 `Array(seq)`）**：
  - `DoubleStrandSeqCache` 按 `sid:rev:utf8Count` 缓存大写 ASCII `[UInt8]`；`FastSeqCodec` 使用 64 项查表位运算翻译 + 二分命中检测 + `O(1)` 全选/未选快路径 + run-length 合并高亮（支持环状跨原点选区与粉红搜索命中覆盖黄色选区）。
  - `DoubleStrandRowView: Equatable` 配合 `.equatable()` 防无关行重绘；超过 2400 bp 自动分页；`SequenceJump`（每次跳转带独立 `UUID`，按 `pageSize = 2400` 计算页内起始行 `rowStart(width:)`）通过 `v.revealBase(_:highlight:)` 与 `v.finishJump(_:)` 驱动定位，允许用户滚走后重复点击「跳转到选区」再次滚回并短暂高亮描边。
- **控件**：
  - `SequenceFindBar`（单行）：`TextField`（实时/回车搜索）、`×` 关闭、分段 `Picker`（`dna` / `iupac` / `aa` 6 框）、命中计数 `i/N`、`◀` 上一处、`▶` 下一处。
  - 工具栏：`Picker("翻译框")`（0 / 1 / 3 / 6 框）、`Picker("每行")`（`60 bp` / `90 bp`）。选区条上的 `定位` 每次点击均滚动到选区起点所在行并短暂描边，跨页时先切换到目标页。
  - 超过 2400 bp 时同一行显示碱基范围与前后翻页按钮。
  - 拖拽跨碱基框选或点击行选中后，用中栏的 `SelectionBar` 继续操作。

### 4.3 特征编辑器、血缘谱系与矢量导出（`SequenceOverlaysView.swift` & `VectorExporter.swift`）
- **`FeatureEditorView`**（`720×460` min / `820×520` ideal）：`关闭`、`一键自动注释质粒元件`、`导入 GFF3 注释…`（mRNA 禁用）；双行自适应特征编辑表单（10 类 `Picker`：`CDS, promoter, terminator, polyA_signal, rep_origin, regulatory, misc_feature, primer_bind, exon, protein_bind`、标签/备注/起/止 `TextField`、`+/-` 链 `Picker`、`新增`/`保存修改`、`取消选择`）；特征列表（单段带 `编辑`，多段显示 `复合注释`，全部带红色 `删除`）。
- **`ConstructLineageView`**（`700×480` min / `780×540` ideal）：`关闭`；直接反应记录（含 `打开母本` 跳转与最多 16 条引物）、上游祖先（含 `跳转`）、下游衍生（含 `打开衍生体`）。
- **`VectorExporter`**（6 静态方法 + 共享 `GelLabelLayout`）：`linearMapSVG`（限制酶三行错列与边界裁切保护、动态最多 12 行特征标签）、`circularMapSVG`（`880 px` 宽、平衡 PAV 呼出布局）、`virtualGelSVG`（`344 px` 宽、动态高、智能 DNA 梯尺、独立 `<100 bp` 虚线染料前沿带、紧邻双带细核、`×N` 合并、PAV 双向防重叠 + 三段折线引线）、`virtualSDSPageSVG`（`368 px` 宽、`>250 kDa` 扩展与 `<10 kDa` 染料前沿带、考马斯高对比、PAV + 折线引线）、`sangerTraceSVG`（底部样点刻度与 A/C/G/T 图例）、`renderVectorPDF`。

---

## 5. 分子生物学设计工作台（10 大页签）与 M6–M8 独立弹窗

### 5.1 工作台外壳（`DesignStudio.swift`）
- 尺寸 `920×660` min / `1120×760` ideal；顶部标题 + 当前序列信息 + **演示 `Menu`**（`一键填充全模块演示` / `清空工作台结果`）+ `关闭` (`.cancelAction`)；10 页签 `ScrollablePillTabBar`（切 Tab 自动清 `c.lastError`）+ **`InlineErrorBanner(c: c)`** + 底部状态栏（报错红色）。
- **Tab 1 `热力学与 PCR`**：`F`/`R`/`P` 3 个 `TextField`、7 项聚合酶 `Picker`、`DMSO%`/`温度`/`错配`/`产物≤` 4 个 `TextField`、`计算热力学`、`模拟 PCR` → `ThermoStructuredView`（4 KPI + 逐条引物卡带 `复制` + **并排 1:1 等宽等高** 发夹/同二聚体 ASCII 框 + 异二聚体框 + PCR 产物带 `复制产物` + 外置 `RawJSONDisclosure`）。
- **Tab 2 `专业引物`（`PrimerWorkflowsView.swift` + `PrimerWorkflowsVisuals.swift` + `M6ToolsView.swift`，8 子模式）**：
  1. **`.manual`（Primer Premier 6 风格手工微调与假引发）**：
     - 分段 `Picker`：`单侧微调` / `双侧 F+R`（切换双侧自动配合理 R 坐标并重评）。
     - 坐标/长度 `TextField`（双侧同时显 F/R，单侧显 `+`/`-` 链 `Picker`）；**Undo（40 步历史栈）** & **Reset（一键还原）**；搜索半径 `Picker`（`±15/30/60/100 bp`）+ `智能调优`/`调优 F`（`POST /tools/primers/manual-optimize`，顶部横幅带 `回退调优前`）+ `评估`。
     - 7 项聚合酶 `Picker`、`目标 Tm`、`错配≤`；单侧带 `可选对侧引物` + `锁定并反配对`；双侧带 `引物对名称` + `锁定 F 重找 R` + **`存入引物库`**（`POST /projects/{pid}/primer-pairs/custom`）。
     - **交互式双链微调条 `PrimerSequenceTunerStrip`**（单侧 1 条 / 双侧上下 F+R 各 1 条）：含 `复制`、双侧独立 `调优` 按钮、可点击碱基列（点击跳起点并防抖重评）、微调按钮组（`5′ ◀延伸 / 缩短▶`、`滑动 ◀◀-5 / ◀-1 / +1▶ / +5▶▶`、`3′ ◀缩短 / 延伸▶`）。
     - 双侧指标条（产物 bp / ΔTm / 异二聚体 / 推荐 Ta + `复制 F+R`）；左栏 8 项扣分条 + 假引发列表；右栏智能调优候选榜（点击跳转）+ 锁定反配对前 5 候选（每对含 **`双侧微调`** 按钮自动载入双侧微调条 + `复制引物对`）+ 3 张二级结构卡 + 外置 `RawJSONDisclosure`。
  2. **`.templateStruct`**：`窗口 bp`、`步长 bp`、`ΔG 阈值` + `扫描模板二级结构并高亮主图谱` → `TemplateStructureVisualView`（4 KPI + 轨道条 + 每区 `定位图谱` + 折叠发夹配对图 + 外置 `RawJSONDisclosure`）。
  3. **`.degenerate`**：3 项输入源 `Picker`（`protein`/`iupac`/`msa`）、`最大简并度`、`3′ 锚定 bp`、`目标 Tm`、`TextEditor` + `设计简并引物` → `DegeneratePrimersVisualView`（IUPAC 条带 `复制共识序列` + 候选带 `复制引物对`）。
  4. **`.walking`**：`读长 bp`、`重叠 bp`、3 项链向 `Picker`（`both`/`forward`/`reverse`）、`目标 Tm`、`复制订购 CSV`、`铺设测序引物` → `PrimerWalkingVisualView`（双链覆盖轨道 + 逐行 `复制`）。
  5. **`.nested`**：3 项模式 `Picker`（`nested`/`semi_nested_forward`/`semi_nested_reverse`）、外/内产物起止 + `设计巢式引物` → `NestedPCRVisualView`（外⊃内比例图 + `复制全部 4 条引物` + 逐行 `复制`）。
  6. **`.snp`**：3 项模式 `Picker`（`both`/`flanking`/`allele_specific`）、4 项人工错配 `Picker`（`auto`/`penultimate_2`/`antepenultimate_3`/`none`）、SNP 规格输入 + `设计 SNP 分型引物` → `SNPGenotypingVisualView`（ARMS `复制全部 3 条引物` + 侧翼 `复制引物对`）。
  7. **`.homology`**：BLAST 参考库 `Menu`（2 项：`内置参考面板`、`索引当前项目全部序列`）、`最小相似度 %`、`最小长度 bp` + `屏蔽同源区并设计引物` → `HomologyMaskedVisualView`（高同源区 `定位` + 引物对 `复制引物对`）。
  8. **`.isoform`（`IsoformPCRView` + `IsoformVirtualGelView`）**：2 项模式 `Picker`（`specific`/`discriminating`）、目标异构体 `Picker`、`载入 3 异构体示例`、产物/最小长度差/胶浓度/Tm 输入、`设计异构体引物`、项目序列添加或手工添加异构体 + 胶囊 `×` 删除；暗色荧光绿多泳道虚拟胶 `Canvas` + 候选列表 + 外置 `RawJSONDisclosure`。
- **Tab 3 `ORF 与酶切`（左右 `HSplitView`，`orfLeftPane >= 360 pt`、`digestRightPane >= 420 pt`）**：
  - 左栏：`最短氨基酸` + `扫描 ORF`；自定义蛋白序列 + `pH` + `蛋白性质`；ORF 列表（点击联动主编辑器与蛋白性质）；`VirtualSDSPageView`（浅色考马斯胶 + 深色墨水，容器宽 `204`、高至少 `236`，`<10 kDa` 条带多时按条数加高，每条标签各占一行，共享 `GelLabelLayout` PAV 防重叠 + 三段折线引线 + `<10 kDa` 染料前沿带）+ `SVG`/`PDF` 导出按钮 + ProtParam 摘要卡。
  - 右栏：`单切酶` & `Type IIS` `Toggle`、`≥` 长度 + `扫描酶切`；酶名列表 + `运行酶切`；前 120 位点列表（每行 `+酶切`）；`VirtualGelView`（暗色 UV 胶 + 青色条带，容器扩至 `248×272`，共享 `GelLabelLayout` PAV 防重叠 + 三段折线引线 + `<100 bp` 染料前沿带 + 紧邻双带细核）+ `SVG`/`PDF` 导出按钮 + 片段列表。
- **Tab 4 `分子克隆`（4 子模式）**：
  - `Gibson / HiFi` & `Golden Gate`：添加项目序列 `Menu`、自定义部件名/DNA + `加入部件`、`清空`、顺序胶囊带 `×`；`环状` `Toggle`；Gibson 含 `自适应 Tm` Toggle + 目标 Tm/固定重叠输入；Golden Gate 含 6 酶 `Picker`（`BsaI/BsmBI/Esp3I/BbsI/PaqCI/SapI`）、2 模式 `Picker`（`scarred`/`seamless`）、数量 + `优选末端`（`SapI` 禁用）；公共 `退火 Tm`、`产物名称`、`保存到项目`、`设计组装`。
  - `双酶切连接`：载体/插入选择 `Menu` 或粘贴、5′/3′酶、载体 CDS 起止、`自动补框`/`环状`/`保存到项目` 3 个 `Toggle`、`设计双酶切克隆`。
  - `定点突变`：起/止/替换碱基、3 项策略 `Picker`（`both`/`back_to_back`/`overlapping`）、可选 CDS 起止、名称、`保存到项目`、`设计突变引物`。
  - 结果 `CloningStructuredView`：保真度/阅读框/自连/蛋白效应 KPI、粘性末端、同义驯化方案、`一键复制全部引物 (TSV)` + 逐行 `复制` + 外置 `RawJSONDisclosure`。
- **Tab 5 `密码子与合成`**：2 项输入类型 `Picker`（蛋白/DNA CDS）、5 宿主 `Picker`（`ecoli/yeast/human/mouse/cho`）、2 求解器 `Picker`（`dp_sa`/`greedy`）、`GC%` 区间、`5′ 发夹优化` & `含终止子` `Toggle`、`避开酶切`、`TextEditor`、`保存名称`、`保存到项目`、`合成复杂度自检`、`执行密码子优化` → `CodonStructuredView`（4 KPI + 50bp 滑窗 GC% `Canvas` 折线图 + 7 项约束报告带 `instantTooltip` + `复制优化 DNA` + 合成问题列表 + 外置 `RawJSONDisclosure`）。
- **Tab 6 `CRISPR`**：3 核酸酶 `Picker`（`SpCas9/SaCas9/Cas12a`，自动联动载体）、3 载体 `Picker`（`px330_bbsi/lenticrispr_bsmbi/cas12a_bbsi`）、2 tracrRNA `Picker`（`Chen2013/Hsu2013`）、`过滤 Pol III TTTT` & `本地 BLAST+ & CFD 脱靶筛查` 2 个 `Toggle`、`设计 gRNA`；候选卡片带 `复制退火引物`。
- **Tab 7 `湿实验配液`（6 子模式）**：
  1. `PCR 预混`：6 聚合酶 `Picker`、扩增子/体积/反应数/额外数/DMSO%、`GC 增强` Toggle、F/R 引物、`计算 PCR 配液`（结果带 `复制加样表`）。
  2. `组装摩尔比`：2 方法 `Picker`（`gibson`/`golden_gate`）、载体长/浓度/用量/总体系、插入表 `TextEditor`、`计算摩尔比加样`。
  3. `引物复溶`：母液/工作液 µM、3 厂商格式 `Picker`（`generic`/`idt`/`genscript`）、引物表 `TextEditor`、`计算复溶体积与订购单`（结果带 `复制厂商订购表`）。
  4. `96/384 板图`：标题、`96`/`384` 规格、`按行`/`按列`、4 酶 `Picker`、`Ta°C`、样本表 `TextEditor`、`生成板图与工作站表` + **4 个磁盘导出按钮**（`导出板图 SVG…`、`导出板图 CSV…`、`Opentrons CSV…`、`热循环卡 HTML…`）。
  5. `实验台工具`（`LabBenchToolkitView`，5 计算器）：
     - `溶液与梯度稀释`（3 子模式：`mass_prep` / `c1v1` / `serial_dilution`，含浓度/体积单位 `Picker`）
     - `NanoDrop 与拷贝数`（5 分子类型 `Picker`：`dsDNA/ssDNA/RNA/ssOligo/protein_a280`）
     - `菌液与转化效率`（2 子模式：`od600_dilution` / `transformation_efficiency`）
     - `离心机换算`（`RPM → RCF` / `RCF → RPM` + **`常用转子` 3 预设 `Menu`**：`8.4 / 12.5 / 16.0 cm`）
     - `常用缓冲液配方`（**12 缓冲液/培养基预设 `Picker`** + `250 / 500 / 1000 mL` 3 快捷按钮 + `按体积缩放配方` + `复制配方`）。
  6. `真实凝胶测算`（`RealGelSizingView`）：`打开凝胶照片…`（含 `.onDrop` 拖拽本地图片 ≤25MB，绝不上传图片）、`载入示例凝胶`（CoreGraphics 合成胶）、`计算条带大小`、**6 项 Marker 预设 `Picker`**、**4 项拟合算法 `Picker`**；点选模式分段 `Picker`（`设加样孔线` / `标 Marker` / `标样本条带`）+ `撤销 Marker`/`撤销样本`/`清空标注`；暗色照片交互画布（黄虚线加样孔、青 Marker 线与防重叠标签、绿样本点与实时测算 bp）；右侧预期条带比对 3 模式（`手动 bp`/`虚拟酶切`/`PCR`）+ 容差 ±% + `导出 CSV…`/`导出 JSON…` + 残差折叠 + 外置 `RawJSONDisclosure`。
- **Tab 8 `多序列比对`**：`载入当前项目全部序列`、5 引擎 `Picker`（`auto/mafft/muscle/progressive/center_star`）、**`DNA / 蛋白` 分子类型切换 `Picker`**（`0.5.0` 已落地，选 `protein` 时自动禁用"在保守区设计通用引物"）、`执行多序列比对`、`在保守区设计通用引物`、`TextEditor` → `MSAStructuredView`（彩色 60 列对齐矩阵 + 保守区胶囊 + 通用引物带 `复制` + 外置 `RawJSONDisclosure`）。
- **Tab 9 `引物库`**：`刷新`、`导出 CSV…`、`二聚体检查 (N)`、`SADDLE 多池拆分`、`扩增子`/`池数` 输入、`平铺多重面板`；手工录入 4 输入 + `手动录入`；左栏多选引物库列表，右栏 `MultiplexStructuredView`（N×N 2D 交叉二聚体热力矩阵 + 高危列表 / SADDLE 分池带 `复制订购 CSV` + 外置 `RawJSONDisclosure`）。
- **Tab 10 `表观/等温/RNA`（`M7ToolsContainerView`，5 子页签，均有外置 `RawJSONDisclosure`）**：
  1. `CpG 与 BSP/MSP`：输入 + `载入示例`、阈值 + `检测 CpG 岛`、`亚硫酸氢盐转化`（结果带 `复制 M`/`复制 U`）、BSP/MSP 分段 + 正/反链 + Tm + `设计 BSP/MSP 引物`（BSP 带 `复制`，MSP 带 `复制 4 条`）。
  2. `等温 LAMP/RPA`：分段切换 `LAMP`（`含环引物 LF/LB` Toggle + 连接子 `Picker` + `设计 LAMP 引物组` + `复制全组`）与 `RPA`（产物/温度/`含内部 exo 探针` Toggle + `设计 RPA 引物` + `复制`）。
  3. `RBS 与 Kozak`：输入 + `示例`、3 模式分段（`both`/`rbs`/`kozak`）、起始坐标、`扫描全部起始位点` Toggle + `评估翻译起始`。
  4. `IVT mRNA 质控`：输入 + `载入标准模板示例`、3 加帽策略 `Picker`（`auto`/`cleancap_ag`/`canonical_ggg`）、`Poly(A) ≥` + `运行 IVT 质控`（5 指标卡 + 检查清单 + 线性化位点）。
  5. `siRNA / shRNA`：输入、长度 `Picker` (`19`/`21`)、3 载体 `Picker`（`plko1_agei_ecori`/`psuper_bglii_hindiii`/`custom`）、`Pol III TTTT` Toggle、BLAST 参考库 ID + 快捷 `用当前库`、`设计 siRNA/shRNA`（候选带 `复制 shRNA 对`）。

### 5.2 M6 / M8 独立弹窗（3 个 Sheet）
- **`WholePlasmidVerifySheet`**（`M6ToolsView.swift`，`760×560` min / `880×640` ideal）：顶部 `关闭` **同时清零 `m.showWholePlasmid` 与 `m.showMeasurementsWholePlasmid`** + **`InlineErrorBanner(c: c)`**；`选择 .fasta / .fastq 文件…`（4 MB）、4 格式 `Picker`（`auto/fasta/fastq/raw`）、`SV 阈值 bp`、`一键核验`、`TextEditor`；归档名称/仪器 `TextField`、`关联当前候选引物` Toggle、`核验并归档至证据库`；`WholePlasmidSummaryView`（2 行 62pt KPI + 变异表 + 外置 `RawJSONDisclosure`）。
- **`UniversalPrimerMatchSheet`**（`M6ToolsView.swift`，`740×500` min / `840×560` ideal）：`关闭`、`允许错配`/`3′ 精确 bp`/`有效读长 bp`、`仅唯一位点` Toggle、`重新匹配`；结果汇总 + 逐条匹配带 `复制`。
- **`HotBackupSheet`**（`M8ToolsView.swift`，宽 680）：`刷新`、`关闭`、`保留最近` (1–50)、`标签`、`立即执行在线热备`；快照列表每项带 `恢复到新目录…`（不覆盖现工作区）。

---

## 6. 端到端自动流水线、实验方案中心与实测质控中心

### 6.1 自动流水线（`PipelinesView.swift`，`⌘2`，`880×620` min / `1020×720` ideal）
- 顶部 3 条流水线 Tab + 左右 `HSplitView`（左表单 + 吸底红字报错与 `一键运行流水线` 主按钮；右可滚动空态蓝图预览或结构化结果 + 3 导出按钮 `导出 HTML 报告…` / `导出 JSON…` / 条件 `导出引物 CSV…` + 步骤清单带 `instantTooltip` + 引物订购表 + 警告 + 外置 `RawJSONDisclosure`）：
  1. **`gene-to-plasmid`**：基因名、蛋白/DNA CDS 切换、`TextEditor`（默认 eGFP 演示）、5 宿主、N 端 7 标签、C 端 6 标签；载体来源（4 内置演示骨架 `pet28a/puc19/pcdna3_1/pu6_ef1a_crispr` 或当前项目序列）、3 克隆方法（`gibson/golden_gate/restriction_ligation`，Golden Gate 显 4 酶 `BsaI/BsmBI/BbsI/Esp3I`）、4 聚合酶、构筑物名、`自动保存构筑物与血缘到当前项目` Toggle。
  2. **`mutagenesis-to-verify`**：3 阶段（`design`/`verify`/`full`）；模板来源（项目 / `pUC19` / 粘贴 DNA）；起/止/替换、3 引物策略、3 聚合酶、`保存预期突变体` Toggle；阶段 B 测序类型（Sanger `.ab1`/FASTA 多选按钮 vs 全质粒 `.fastq`/`.fasta` 单选按钮）+ `自动归档核验结果` Toggle。
  3. **`qpcr-assay-to-qc`**：3 阶段（`design`/`qc`/`full`）；项目名、模板来源（内置 `NM_001101.5` / 项目 / 自定义）、产物区间、`跨外显子接头` & `TaqMan 探针` Toggle、BLAST release ID、`保存首选引物对` Toggle；阶段 B 3 格式（`JSON` / `Excel .xlsx` 选文件+映射 JSON / `RDML .rdml` 选文件+选择 JSON）+ `加载熔解曲线 JSON（可选）…` + `归档实测数据并生成冻结报告` Toggle + **`require_quantification`（严格定量门禁）与 `sort_melt_by_temperature`（熔解按温度排序）开关**（`0.5.0` 已落地）。
- 须保留提交前本地 preflight 校验，且运行结束后自动刷新项目序列、证据归档与报告。

### 6.2 实验方案中心（`ExperimentPlansView.swift`，`⌘5`，`860×620` min / `1120×760` ideal）
- 顶栏：`刷新`、`关闭`；左栏项目方案列表（来源胶囊、统计、To-Do 完成率）；底栏反馈 + CLI 示例 + RUO 胶囊。
- **右侧顶部导出工具栏（全部 11 种后端格式 + 零浏览器原生打印/PDF + 预览 + 复制）**：
  - `一键导出完整分发包 (.zip)`、`导出 PDF`（零浏览器 `NSAttributedString(.html)` 强制 `.aqua` 浅色 `NSTextView` + `NSPrintOperation(.save)`）、`打印`（`NSPrintOperation` 36pt 边距）、`导出 HTML`、`导出 Markdown`、破坏性 `删除` (`trash`)；
  - `更多分发格式` 菜单（全部 11 项）：浏览器预览 HTML、`todo_html`、`todo_markdown`、`todo_csv`、`json`、`oligos_csv`、`reagents_csv`、`plate_csv`（无孔板禁用）、`opentrons_csv`（无孔板禁用）、复制 Markdown 到剪贴板、复制 Oligos CSV 到剪贴板。
- **右侧 2 个 Tab**：
  - **`实验待办清单 (todo)`**：顶部进度卡；3 筛选胶囊（全部/待办/已完成）+ 待办零浏览器 `导出 PDF`/`打印` + `导出待办清单` 菜单（5 项：保存 HTML/浏览器预览/保存 MD/保存 CSV/复制 MD）；6 固定分组卡片（`prep/design/wetlab/reaction/verification/custom`）；每条支持点击勾选持久化、绿色已关联实测归档跳转按钮 + `解绑`、右侧回形针菜单关联最近 15 条实测归档（关联自动勾完成）或跳转实测中心、`×` 删除；底部新增待办栏（`TextField` + 5 阶段 `Picker` + `添加`）。
  - **`完整实验方案与配液表 (protocol)`**：总览卡、关联序列（每条带 `在主窗口打开` 按钮）、引物表（每行带 `复制` 按钮）、配液表、热循环程序、步骤、核对表、附加备注。

### 6.3 实测质控中心（`Measurements.swift`，`⌘4`，`760×560` min / `900×620` ideal，**build 20 已扩展至 16 类 `Measurement`**）
- **枚举 `Measurement` 全部 16 项（严禁删减任何枚举值）**：
  - 本地文件上传支持（`acceptsFilePicker == true`，文件选择 `Picker` 仅列出这 3 项）：`.sanger`、`qpcr`、`melt`。
  - CLI/MCP 写入并可在客户端浏览/导出的 **13 类新增归档类型**（`acceptsFilePicker == false`）：`.elisa`（`ELISA 标曲`）、`.dpcr`（`数字 PCR`）、`.gel`（`凝胶原图归档`）、`.fastqQC`（`fastq_qc`）、`.singleCellQC`（`single_cell_qc`）、`.fastqAlignment`（`fastq_alignment`）、`.singleCellDownstream`（`single_cell_downstream`）、`.rnaSeq`（`rna_seq`）、`.rnaTranscriptQuant`（`rna_transcript_quant`）、`.rnaCountMerge`（`rna_count_merge`）、`.bulkRNADE`（`bulk_rna_de`）、`.singleCellExpression`（`single_cell_expression`）、`.singleCellUMI`（`single_cell_umi`）。
  - 源清单标志 `storesSourceManifest`（覆盖 `fastqQC`/`fastqAlignment`/`rnaSeq`/`rnaTranscriptQuant`/`rnaCountMerge`/`bulkRNADE`/`singleCellUMI`）：左栏导出按钮文案动态切换为 `"导出来源清单"`/`"Export Source Manifest"`（其余为 `"导出原件"`/`"Export Raw"`）。
- 顶栏：`导出给 AI…`、`关闭`；次级入口：`CRISPR 编辑分析 (ICE/TIDE)…`、`Sanger 多读段拼接…`、`全质粒长读长核验…`（**绑定 `m.showMeasurementsWholePlasmid`**）。
- 读取栏：`Picker`（仅 `acceptsFilePicker` 3 项：`Sanger 峰图`/`qPCR 实验`/`qPCR 熔解曲线`）、`选择 .ab1/.json 文件…`（qPCR 选非 JSON 自动降级调用 `conversionFallback`）、`归档到项目` & `关联当前候选` Toggle、**`InlineErrorBanner(c: c)`**。
- 左栏归档历史列表（支持全部 16 类 + 拼接/全质粒归档）+ 导出按钮组：
  - 基础 2 按钮：`导出原件`（或 `导出来源清单`）+ `导出分析`（`exportEvidence` 须保留按 `input_media_type` 映射 `xml`/`rdml`/`zip`/`mtx`/`mtx.gz`/`png`/`jpg`/`tiff` 的逻辑）。
  - **条件大文件导出按钮（4 个，严禁丢失）**：
    - `m.measurementKind == .rnaSeq`：`导出 BAM`（`bam` → `alignments.bam`，走流式 `saveArchivedFile`）+ 当 `artifacts["bam_index"] != nil` 显示 `导出 BAM 索引`（`bam_index` → `alignments.bam.csi`）。
    - `m.measurementKind == .singleCellUMI`：`导出计数矩阵`（`matrix` → `matrix.zip`，走流式 `saveArchivedFile`）+ 当 `artifacts["droplet_analysis"] != nil` 显示 `导出液滴分析` / `Export Droplet Analysis`（`droplet_analysis` → `droplet-analysis.zip`，走流式 `saveArchivedFile`）。
- 右栏全部详情视图：
  - **Sanger 峰图**：`次峰阈值` + `重算`、混菌告警、可滚动头栏 `上一段`/`下一段`（500 样点翻页）、`峰图 SVG…`/`峰图 PDF…`、`SignalPlot` 4 色峰图 `Canvas`（已移除 `.drawingGroup()` 失真，支持平线居中与熔解 `°C` 刻度 + 橙色高亮带）、最多 30 处可点击杂合双峰按钮、`与当前序列区间比对` + 比对块 + 最多 50 处可点击差异点。
  - **qPCR 实验**：多内参提示、**`QpcrPlateHeatmapView`**（96/384 孔交互热图，不透明高对比孔色 ≥ 5.5:1 与 `.primary` 未检出文字 + `rowLetters` 越界守卫，点击孔展示详情）、技术重复、对照、相对定量、生物重复组统计与组间检验、flags/limitations。
  - **熔解曲线**：`SG 平滑导数` & `基线校正` Toggle、预期扩增子 `TextField`、`重算`、测量孔 `Picker`、双曲线 `SignalPlot`、理论 Tm 对照、平滑与原始峰列表。
  - **归档拼接 / 归档全质粒**：分别复用 `SangerAssemblySummaryView` 与 `WholePlasmidSummaryView`。
  - **build 20/21 新增 13 类归档摘要视图**（重构时请用 `DesignTokens` KPI 卡/结构化列表一并美化，但必须完整保留每个字段名与 `measurementWarnings`）：
    - `elisaSummary`（4PL `R²` + 样本浓度/超出标定范围）、`partitionSummary`（dPCR `experiment`/`run`/`assay` + 逐孔 `copies/µL`）、`gelArchiveSummary`（泳道数 + 逐泳道条带数）、`singleCellDropletSummary`（`.singleCellUMI` 专属：`summary.barcode_count`、`summary.distinct_umis`、`cell_calling.called_barcodes`、`ambient_correction.fraction`［`%.1f%%`］、`homotypic_doublet_detection.candidate_doublets`）、`omicsSummary`（其余 9 类组学汇总字段：`fastqQC` `read_count/base_count`、`singleCellQC` `cell_count/feature_count/total_counts`、`fastqAlignment` `fragment_count/counted_fragments`、`singleCellDownstream` `retained_cells/retained_features`、`rnaSeq` `assigned_fragments/spliced_reads`、`rnaTranscriptQuant` `assigned_fragments/ambiguous_fragments`、`rnaCountMerge` `sample_count/gene_count/transcript_count`、`bulkRNADE` `sample_count/tested_genes/significant_genes_fdr_0_05`、`singleCellExpression` `included_cells/tested_rows`）。
- **嵌套弹窗 `SangerAssemblyView`**：含 **`InlineErrorBanner(c: c)`**、`关闭`、多选本地 `.ab1`、`清空本地文件`、`Mott 质量裁剪` Toggle、2 档阈值 `Picker` (`Q13`/`Q20`)、`拼接并核验`、归档名 + `关联当前候选引物对` + `一键归档到项目证据库`；左栏勾选已归档/本地 AB1，右栏 3 色覆盖轨道 `Canvas` + 读段比对 + 前 100 处共识变异与 CDS 蛋白效应。
- **嵌套弹窗 `CrisprEditView`**：`关闭`、选野生型/编辑样本 `.ab1`、`Mott 裁剪` Toggle、`Guide` (17–25 nt) / `切点偏移` / `最大 Indel`、`反卷积分析`；4 KPI + NNLS Indel 柱状图。

---

## 7. AI 论文助手、查文献、离线工具目录及转换/项目包/参考库/插件/设置

### 7.1 AI 论文助手、本地论文库、论文包与归档整理（`⌘6`，`.paperAssistant`，12 个 `Paper*.swift` 文件，`0.5.3`–`0.6.1` 新增）
- **主弹窗外壳（`PaperViews.swift` → `PaperAssistantView`，`890×560` min / `1120×730` ideal）**：
  - 顶栏：标题 `AI 论文助手` + 当前隔离域副标题（`本地收件箱` 或当前项目名）、4 段 `PaperSection` 分段切换（`论文库` `.catalog` / `论文阅读` `.pdf` / `阅读笔记` `.notes` / `查文献` `.literature`）、**独立阅读器语言切换**（`中文` / `EN`，切换自动清空旧提示词预览）、`导入…`（支持 `.pdf` 与 `.omlpapers`，扫描中自动延迟待扫完唤起）、`关闭` (`.cancelAction`)；顶部挂载 `InlineErrorBanner(c: c)`。
  - 二级归档工具条 `filingBar`（位于 `.catalog` / `.pdf` / `.notes` 顶部）：包内返回 `‹ 论文库` 按钮 + `PaperFilingFilterBar` + 论文库手动刷新按钮（`arrow.clockwise`，用于外部修改目录后重载）。
  - 底栏状态条：条件展示 Anthropic 猜想包损坏提示（含 `在访达中查看`）、跳过损坏 PDF/论文包/笔记提示（含 `在访达中查看` 与 `重新导入原 PDF…`）、超 8 个批量入队未处理提示、加载/报错/成功提示、隐私提示文案与笔记总数。
  - **独立存储布局与备份 v2 契约（`PaperNotes.swift` `PaperLibrary`）**：
    - 根目录 `<workspace>/paper-reader-v1/`；按 `inbox`（无选中项目）或 `sha256(project_id)` 隔离各作用域目录，内含 `documents/<sha256>/{paper.pdf, metadata.json}`、`notes/<sha256>.json`、`packs/<sha256>.omlpapers`、`organization.json`；另保留工作区共享的旧版/手动导入猜想包 `<workspace>/paper-reader-v1/genome-gazing.omlpapers`。后端备份清单 v2 会完整纳入并逐字节恢复上述全部目录与文件。
- **论文库与外置通用论文包（`PaperShelf.swift` & `PaperPack.swift`）**：
  - 空库欢迎页：引导 `导入论文包或 PDF…`、`查文献`，并提示可在访达双击 `.omlpapers`；App **绝不预装任何论文包或原文 PDF**。
  - 默认列表每个包折叠为 1 行，右侧带条目预览（前 5 条可点跳转）；支持 `ShelfKind` 5 项过滤（`全部类型`/`PDF`/`论文包`/`包内条目`/`笔记`）与 `PaperLocalFilter` 关键词/`#标签` 搜索（输入关键词、选归档筛选或切至「包内条目」时自动跨包检索；总条目 > 500 时自动切 `Task.detached` 后台检索并 90 ms 防抖）。列表使用 `CatalogSelectionList` 并支持回车打开选中行。
  - 通用论文包格式 `openmollab.paper-pack/v1`：`PaperPack.Parser` 严格拒绝重复键、未知键、非法控制字符与尾随字节；硬上限：单文件 ≤ `2 MiB`、每包 `1–500` 条、每作用域 ≤ `128` 包、包标题 ≤ `256 B`、条目标题 ≤ `2,048 B`、摘要/引文各 ≤ `8,192 B`、DOI ≤ `512 B`；安装使用 `flock(LOCK_EX)` + 暂存 + `renameatx_np(..., RENAME_EXCL)` + `fsync`，冲突/改写原件绝不覆盖。
  - 条目归档键：`PaperKeys.entry(packID, number)` = `sha256("\(packID):\(number)")`，确保不同包同编号条目归档隔离。
- **Anthropic Claude Conjectures 双语导读包（`PaperCatalog.swift` & `PaperViews.swift`）**：
  - 用户从 Release 单独下载并导入的共享包（`openmollab.paper-catalog/v1`，8 章 270 条：266 猜想 + 4 已有发现），解码前强制比对钉死的 `PaperCatalog.digest`。
  - 左栏支持章节 `Picker`（全部八章 / I–VIII）、`PaperFilter` 6 项（`全部条目`/`相关数据类型`/`仅阅读`/`待验证猜想`/`已有发现`/`论文图示`）、关键词/`#标签`/`#ID`/`I.IV` 搜索与 `重置`；右栏展示双语标题与摘要、证据数据类型说明卡、外链（`条目原文 vN ↗`/`最新版本 ↗`/`论文 PDF ↗`）与 10 处图号直达按钮（`showCollectionPaper(page:figure:)`，未下载原文时明示从 Anthropic 下载并校验 `PaperCatalog.paperSHA`）。
- **本地归档整理系统（`PaperFiling.swift` & `PaperFilingViews.swift`）**：
  - 每份 PDF、整个论文包、包内单条条目与每条笔记均可独立设置：**1 个平级文件夹 + 任意多个分组 + 任意多个 `#标签`**；支持在 `PaperFilingFilterBar` 叠加文件夹（`全部`/`未归档`/各文件夹）、分组、标签与关键词过滤；查询语法保留 `#4` 按原编号定位，`#"4"` 查纯数字标签。
  - `PaperFilingFilterBar` 的「管理 / Manage」`.popover`（宽 340 pt）：分段切换 `文件夹 / 分组 / 标签`，支持新增（文件夹/分组）、重命名、解绑移除（仅解除关联，绝不删除原文件与笔记）。
  - `PaperFilingEditor` 的「整理 / Organize」`.popover`（宽 320 pt）：选择或新建文件夹、复选框多选或新建分组、多标签增删（输入 `#本周 #精读` 一次添两个，不带 `#` 如 `小组 阅读` 保留单个标签）与「添加已有标签」菜单（上限 40 项随输入动态收敛）。
  - 持久化：`organization.json`（version 1，≤ `8 MiB`）使用 `openat(O_NOFOLLOW)`、目录 `dev/ino` 校验、`flock(LOCK_EX | LOCK_NB)`、写入前重读基线 CAS 检查与暂存原子替换，外部修改冲突时绝不覆盖。
- **本地 PDF 阅读器、提示词预览与阅读笔记（`PaperReader.swift`、`PaperPrompt.swift`、`PaperNotes.swift`、`PaperViews.swift`）**：
  - `PaperReaderPanel`：支持 `≤ 40 MiB`、`1–300 页` 非加密可提取文本 PDF（每页索引上限 `8,192` 字符，提示空页未做 OCR 与截断提示）；`PaperImportPublisher` 采用同级暂存 + `RENAME_EXCL` 落盘；左侧 `PaperPDFView` / `PaperPDFCanvas`（`PDFView` 覆写 `perform(_:)` 仅放行 `PDFActionGoTo`，支持页码跳转与黄色文本高亮）；右侧 `PaperPassagesPanel` 支持 `PaperIndex`（中文字二元切词 + 英文词频滑窗）本地检索、`本页`、`概览`、最多勾选 4 段摘录（每条可点 `定位 PDF 第 N 页`）。
  - `PaperReadingPanel` + `PaperPromptPreview`：`PaperReadingMode` 2 模式（`解读研究` `.evidence` / `后续问题` `.questions`）；点击 `预览导读提示词` 进入独立确认视图，完整展示将要复制的纯文本提示词（明确告知未附加 PDF/项目/批注/路径，不联网发送），点击 `复制提示词` 校验选区一致后仅写入本机剪贴板（`.currentHostOnly`）。
  - `PaperNotesPanel`：每条笔记可附最多 `6,000` 字符批注草稿（按 workspace/project/target 隔离暂存，超限保留草稿不截断）；保存后自动清零会隐藏新笔记的筛选条件；笔记正文采用 4 空格缩进字面代码块防 Markdown 注入/外链渲染；支持 `回到原文`（跳转对应论文包条目或 PDF 页码）与 `导出 Markdown…`。

### 7.2 查文献（`⌘6 → 查文献`，`Literature.swift` & `LiteratureView.swift`，`0.6.0`–`0.6.1` 新增）
- **本地题录离线合并检索**：点击 `导入 JSON…` 选取 1–8 个本地 JSON（每个 ≤16 MiB），或点击空态 `打开离线示例` 载入包内 `ToolUniverseReferences.json`；调用 `CatalogProcess.run(["literature", "--query-stdin", "--limit", "20", "--input", ..., "--offset", ...])` 按 DOI / PMID / arXiv ID 合并去重并汇总来源（如 `Crossref · Europe PMC`）；支持 ≤200 字符离线筛选、`清空`、`重置` 与 `上一页`/`下一页`（`pageSize = 20`）。
- **独立显式公开检索（默认绝不联网）**：单独一行 `公开检索` 输入框（`onlineQuery`，`.onSubmit {}` 空操作防止误回车触发联网）+ 数据源 `Picker`（`两个来源 both` / `Crossref` / `Europe PMC`）+ 显式 `联网检索` 按钮（仅发送单独输入的公开关键词，绝不上传本地文件/批注/项目）。
- **详情与导出**：左侧 `CatalogSelectionList` 列表，右侧展示题名、作者、年份/期刊、来源、DOI、完整引用，提供 `复制引用`（`.currentHostOnly`）与受白名单保护的 `打开原始来源`（仅 `https://doi.org/...`、`https://pubmed.ncbi.nlm.nih.gov/.../`、`https://arxiv.org/abs/...`）；底栏提供 **`将本页加入论文库`**（转为 `PaperPack` 写入当前作用域论文库）与 **`导出当前页` 菜单**（`论文包 (.omlpapers)…` 标题取自文件名 / `JSON…`，且拒绝覆盖已导入的本地源 JSON）。

### 7.3 离线工具目录与 ToolUniverse 互通（`⌘7`，`.toolCatalog`，`ToolIndex.swift` & `ToolCatalogView.swift`，`0.6.0` 新增）
- **弹窗规格（`890×560` min / `1050×680` ideal）**：自动加载应用包内 `Contents/Resources/ToolCatalog.json`（`openmollab.tool-index/v1`，107 条内置说明，强制校验版本与 `CFBundleShortVersionString` 一致且 64 位 SHA-256 指纹合法）。
- **顶栏控件**：`导入 ToolUniverse JSON…`（经 `CatalogProcess.run(["tools", "export", "--tooluniverse", path])` 投影外部只读元数据并加 `tu.` 前缀，失败保留原目录）、`移除外部清单`（有外部清单时）或 `查看示例`（加载内置 `ToolUniverseCatalog.json` 4 条示例 → 共 111 条并自动选中 `tu.list_tools`）、`关闭` (`.cancelAction`)。
- **筛选与列表**：双语关键词搜索框（≤200 字符，`ToolSearchRecord` 支持别名/双语标题/参数名/前缀排序）、分类 `Picker`（`全部分类`/`workspace`/`files`/`analysis`/`reports`/`utilities`/`external`）、`只看收藏` 复选框（持久化于 `UserDefaults` `"OpenMolLab.ToolCatalog.Favorites.v1"`）、`清空筛选`；左侧 `CatalogSelectionList`（星标高亮），右侧展示双语标题、工具 ID、来源、分类、索引版本、外部条目只读提示、`收藏`/`取消收藏`、`复制标识`、`复制参数列表`、参数类型/必填表与 SHA-256 参数指纹。
- **底栏与包内启动器复制**：报错/提示条带关闭按钮；当 `CatalogBundleCopy.available(Bundle.main.resourceURL)` 校验通过（`bin/openmollab-local`、`bin/openmollab-mcp`、`PythonRuntime/bin/python3.13` 均为可执行常规文件）时显示 **`命令行与 MCP` 菜单**（`复制 CLI 查目录命令` / `复制只读 MCP 配置` `--compact`），路径指向当前运行的 `.app`；最底行显示匹配计数与「目录不安装或执行任何工具」说明。

### 7.4 转换向导、AI 交接/提案、项目包、参考库、插件与设置

- **`Conversion.swift`**：
  - `ExcelMappingWizardView`（`740×540` min / `860×580` ideal）：工作表 `Picker`、表头行 `Stepper(1...50)`、`刷新预览`、15 行二维表预览、5 列弹性映射 `Picker`（`well_id`/`sample_id`/`assay`/`Cq`/`kind`，`minWidth: 112` 自适应不裁切）、`reference_assay` & `calibrator_sample_id` 输入 + 各 10 个快捷提示按钮、`空白 Cq 视为未检出` Toggle、`转换并预览归档`。
  - `RDMLMappingWizardView`（`540×340`）：4 级联 `Picker`（实验 → 运行 → 参考基因 → 校准样本）+ `转换并预览归档`。
  - 转换二次确认 `NSAlert`（含 `confirmation_sha256` + 本地 CLI `conversion-preview`/`conversion-import --confirm`）；不支持格式降级弹 `conversion-brief` + `复制转换提示词`；`reviewAgentWorkflow()` 审阅终端工作流 JSON 并支持一键打开项目。
- **`AIExport.swift`**：
  - `AIExportView`：勾选未归档结果与最多 20 条归档、`复制分析提示`、`保存交接包…`（脱敏写 `measurements.json`/`summary.csv`/`README.md`，CSV 防公式注入；`AIPacket.record(...)` **必须保留全部 16 类 `Measurement` 枚举分支的脱敏字段白名单投影**，含 build 20/21 新增的 13 类 ELISA/dPCR/Gel/FASTQ/RNA-seq/Bulk DE/Single-cell 投影及 `.singleCellUMI` 的 `homotypic_doublet_detection`）。
  - `projectContext()` 与 `chooseProjectDraft()`（64 KB 白名单校验 + 只读 `NSTextView` 确认弹窗 + `PATCH`）。
  - `AIDesignProposalView`：`关闭`、`选择提案 JSON 文件…`、`载入示例模板`、`本地重算预览`、折叠原始 JSON 编辑器、3 类预览（构筑物 Diff / 引物对 / 定点突变）+ **强制人工勾选 `Toggle`** + `批准并入库`（带 `expected_preview_sha256`）。
- **`ProjectExchange.swift`**：
  - `exportSequencePackage(includeArchive:)`：`NSSavePanel` 嵌入双 `NSSecureTextField` 可选口令附着栏（留空明文，非空 `AES-256-GCM + scrypt` 请求头 `X-OpenMolLab-Package-Passphrase`）。
  - `importSequencePackage()`：≤6 MiB 一次性读入内存防 TOCTOU，遇 `PACKAGE_PASSPHRASE_REQUIRED` 弹密码框重试预览，再经带 SHA-256 的 `NSAlert` 确认导入为新项目；**`0.6.0` 加固**：提交成功后若后续 `/projects` 列表刷新或切项失败，调用 `showImportedProjectRefreshNotice(importedID)` 在右栏输出与状态栏提示项目已入库并引导「显示 → 刷新工作区」，明确提示切勿重复导入。
- **`Advanced.swift`**：
  - `importLaboratoryBatch()`：≤6 MiB ZIP 预览 + `NSAlert` 确认摘要归档。
  - `ReferenceLibraryView`（`700×480` min / `800×540` ideal）：`关闭`、库检索、左栏集合列表、右栏不可变版本 `Menu`、版本内筛选、`建为 BLAST 索引`、记录列表 + `上一页`/`下一页`（40 条分页）、详情摘要 + 外置 `RawJSONDisclosure`、底部库标识/标题/FASTA·GenBank `Picker` + `从文件归档新版本…`。
- **`PluginWorkbench.swift`**：
  - `PluginWorkbenchView`（`660×420` min / `740×460` ideal）：`关闭`、`选插件 JSON…`（64 KB）、`选输入表 JSON…`（1 MB）、`使用合成示例`、`预览并运行…`（带摘要二次确认弹窗）、`导出结果…`；展示能力胶囊或结果表 + 外置 `RawJSONDisclosure`。
- **`EnvironmentSettingsView.swift`**：
  - `EnvironmentSettingsSheetView`（`⌘,`，`680×600` min / `720×660` ideal）：顶栏 `快捷键` (`⌘/`)、`重新检测`、`关闭`；分段 `Picker` 实时切换语言（`跟随系统 / 中文 / English`）与**外观模式（`跟随系统 / 浅色（白天）/ 深色（夜间）` | `Follow System / Light / Dark`，实时显示当前 macOS 系统外观并持久化至 `openmollab.appearance`）**；应用/Python/SQLite/Primer3/长链折叠诊断（全部状态色统一使用 `DesignTokens.statusPass/Warn/Error`）；NCBI BLAST+ 状态（带 `instantTooltip`）、路径文本框 + `选择目录…` + `应用并即时校验` + `恢复自动探测`；MSA 与 CRISPR ONNX 诊断。
  - `KeyboardShortcutsSheetView`（`⌘/`，`660×460` min / `700×500` ideal）：双栏 4 组完整快捷键速查表（已补齐 **`⌘6` 打开 AI 论文助手** 与 **`⌘7` 打开工具目录**，`⌘,` 文案为“语言、外观与环境”）+ `关闭`。

---

## 8. 视觉规则与对比度、排版契约

主窗口与全部二级窗口共用一套规则：外壳用系统材质与系统控件，颜色只留给数据和状态。

### 8.1 设计令牌（`apps/macos/DesignTokens.swift`）
- **绿色的用法**：品牌绿取自 Nature（NPG）的 `#00A087`，加深后用于文字与填充（`brandTeal` Light `#007B67` / Dark `#14B79C`、`brandTealInk` `#006654` / `#3CCBB0`、`brandTealButtonFill` `#007B67` / `#00806B`）。只用于主按钮、分段选中项、复选框和序列选区；次级按钮、下拉菜单与标题保持中性，左栏选中色跟随系统。
- **表面**：中性灰阶加纯白 / `#1E1E1E` 画布，不再使用蓝灰底色。
- **语义状态色**：`statusPass`、`statusWarn`、`statusError`、`statusInfo`，与品牌绿分开，正文对比度不低于 4.5:1。
- **特征配色**：`FeatureCategory` 共 8 个分类加「其他」，每类一组 `FeatureSwatch`（图形色、文字色、导出色，浅深各一）和一个字形 `FeatureGlyph`。启动子 `#F39B7F`、CDS `#3C5488`、复制起点 `#E64B35`、抗性 `#8491B4`、多克隆位点 `#7E6148`、引物 `#00A087`、调控元件 `#4DBBD5`、终止子 `#91D1C2`。
  - 没有明确类型的特征（如 `misc_feature`、`exon`、UTR）按出现顺序轮流取 `#C08A00`、`#7446A8`、`#7A9A1E`、`#B5306E`，只为区分相邻特征，不表示类型，也不进图例。
  - 图谱、总览条、右栏列表、大图丝带与 SVG / PDF 导出共用同一取色，改色只改 `FeatureSwatch`。
- **共用控件**：`SheetCloseButton`（macOS 26 起为液态玻璃圆形按钮，旧系统为系统边框样式；带 `Esc`、帮助与 VoiceOver 标签）、`.buttonStyle(.tealProminent)`（每组唯一的主按钮）、`.sheetControls()`（二级窗口的复选框样式）。
- **专用科学画布色彩隔离（不受普通 Light/Dark 表面色覆盖）**：
  - **暗色 UV 凝胶**（`VirtualGelView`、`IsoformVirtualGelView`、`RealGelSizingView`）：固定暗底配高亮青/白/绿（`RealGelSizingView` 空态文案已修正为高对比浅白文字）。
  - **浅色考马斯 SDS-PAGE 凝胶**（`VirtualSDSPageView`）：固定淡蓝底 `RGB(0.90, 0.94, 0.99)` 配深蓝灰墨水 `RGB(0.22, 0.28, 0.42)`（深色模式下绝不可退回浅灰 `.secondary`）。
  - **qPCR 96/384 孔热图与多重 PCR 交叉二聚体热图**：`QpcrPlateHeatmapView` 已升级不透明高对比孔底色（白字 ≥ 5.5:1），`undetermined` 孔改用 `.primary` 文字并加 `rowLetters` 越界守卫。
- **字号、间距、圆角与按钮尺寸阶梯**：
  - 全应用 **零 `.controlSize(.mini)`**；有充裕空间的按钮一律使用常规尺寸（`.regular`），仅在紧凑单行卡片内辅助动作保留 `.small`。
  - 语义正文最低 `.subheadline`（主力 `.callout` / `.body`），严禁出现 `< 9.5 pt` 不可读微字（Canvas 微标下限 `9.5–10.5 pt`）。
  - 统一 KPI 卡片等高定宽居中（`72–76 pt` 或 `62 pt` 家族），并排二级结构框保持 1:1 等宽等高。

### 8.2 主窗口布局契约
控件清单见 3.2–3.4 与 4.1–4.2。改动时保持以下几点：
1. 窗口标题、当前序列名与选区操作各只出现一次。
2. 坐标全链路为 **0-based 半开区间 `[start, end)`**，不要改成 1-based，否则与 Diff、Sanger 比对和 AI 协议差 1 bp。
3. 左栏不放没有后端接口的删除按钮；空工作区点任意导入项都由 `Client.ensureProjectForImport(defaultName:)` 自动建项，取消文件或粘贴窗口不留下空项目。
4. 图谱控制条在画布下方，不得浮在画布上；环状画布保留呼出标签的上下留白。
5. **严禁重写或回退**：120 fps Metal 缓存（`SettledCircularCanvasHost` + `PannableCircularViewport`）、`CircularMapInteractionNSView` 的拖拽、双指平移、捏合、角度选区与双击复位、线性图谱缩放不变 4 轨算法、特征 6 项与单切酶 3 项右键 `.contextMenu`、`DoubleStrandSeqCache` + `FastSeqCodec` + `DoubleStrandRowView: Equatable` + 2400 bp 分页。
6. 窗口最小 960×640 时，中英文都不得折行或把左侧内容挤出窗口。

### 8.3 二级窗口
以下二级工作台与弹窗共用 `DesignTokens.swift` 的规则（**只涉及外观、层次与错误提示，不改动底层算法、API 字段与交互逻辑**）：
- **工作台与核心窗口**：`DesignStudio.swift` + `DesignStudioTabs.swift` + `DesignStudioVisuals.swift`（10 页签）、`PrimerWorkflowsView.swift` + `PrimerWorkflowsVisuals.swift`（8 子模式含 Primer Premier 6 微调）、`PipelinesView.swift`（3 流水线分屏）、`ExperimentPlansView.swift`（方案中心 + To-Do + 11 导出）、`Measurements.swift`（实测质控 + Sanger 拼接 + CRISPR 编辑）、`M6ToolsView.swift` / `M7ToolsView.swift` / `M8ToolsView.swift`、`WorkspaceToolsView.swift`（序列对比 + 全局检索）。
- **论文库、文献与工具目录弹窗（`0.5.3`–`0.6.1` 新增）**：`PaperViews.swift`、`PaperShelf.swift`、`PaperFilingViews.swift`、`LiteratureView.swift`、`ToolCatalogView.swift`（视觉精修时须保留 `CatalogSelectionList` 键盘导航与非激活态高亮、独立安全错误/反馈提示、以及全部隐私/只读文案边界）。
- **工具与设置弹窗**：`Conversion.swift`、`AIExport.swift`、`Advanced.swift`、`PluginWorkbench.swift`、`EnvironmentSettingsView.swift`（含 `KeyboardShortcutsSheetView`）。
- **全应用统一纪律**：
  - 所有弹窗顶部对齐（`.frame(..., alignment: .topLeading)`）、统一头栏样式（标题 + 副标题 + 操作 + 右上角 `SheetCloseButton`）、主按钮用 `.tealProminent`、小表单的「取消 / 确认」并排靠右、**`RawJSONDisclosure` 严格置于主结果 `ScrollView` 外部下方**。
  - **显式错误横幅全覆盖**：所有主要工作台与弹窗顶部统一展示 `InlineErrorBanner(c: c)`（或如 `ToolCatalogView` / `LiteratureView` 保留其独立不丢失的底栏错误/反馈横幅），杜绝报错后界面空白无提示。
  - **全中文零英文残留**：中文模式不得残留未译标签（如 `"FORWARD"`、`"REVERSE"`、`"FWD +"`、`"REV −"`、`"Hairpin"`、`"Homodimer"`、`"Heterodimer"`、`"Digest"`、`"validation: untested"` 均已有对应中文文案；保留学术缩写 `Tm`/`GC`/`ΔG`/`PCR`/`CRISPR`/`BLAST+`/`SDS-PAGE`/`CSV`/`SVG`/`PDF`/`DOI`/`PMID`/`arXiv`/`MCP`/`CLI`）。
  - **零逻辑回退禁区**：不要重写或削弱 `Client.swift` 网络鉴权/轮询/并发提示、`main.swift` Watchdog/退出超时/`ServiceStderrTail`/Smoke 流程、`VectorExporter.swift` SVG/PDF 生成器、`ProjectExchange.swift` 一次性读盘与加密导出、`DoubleStrandSeqCache`/`FastSeqCodec`/`SequenceJump`、`PlasmidMapView` Metal/AppKit 交互引擎与 `MapFocus` 联动、以及 `PaperPack`/`PaperFiling`/`PaperReader`/`PaperPrompt`/`ToolIndex`/`Literature`/`CatalogProcess` 的 POSIX 硬化、离线隐私与只读隔离机制。

---

## 9. 全量前后端 HTTP 接口路由对账表

重构完成后，前端对本地服务 `http://127.0.0.1:<port>/api/v1` 的以下全部端点调用不可遗漏或擅改字段契约：

- **项目与序列**：`GET/POST /projects`、`GET/PATCH /projects/{pid}`、`GET /projects/{pid}/sequences`、`POST /projects/{pid}/sequences/{import,import-reviewed,from-catalog/{acc},from-vector/{id}}`、`GET/PATCH /sequences/{sid}`、`GET /sequences/{sid}/{revisions,lineage,export}`、`POST /sequences/{sid}/{inspect,restore}`、`POST/PATCH/DELETE /sequences/{sid}/features[/{index}]`、`POST /sequences/{sid}/features/{auto-annotate,import-gff3}`、`GET /catalog/vectors`、`GET /search`
- **引物设计、复核与报告**：`POST /primers/{design,analyze,specificity}`、`POST /pcr/simulate`、`GET /runs/{id}[/{candidates,products}]`、`GET/POST /projects/{pid}/primer-pairs[/custom|/export.csv]`、`POST /primers/panel/{check,optimize,tile}`、`POST /projects/{pid}/validations`、`GET/POST /projects/{pid}/reports`、`GET /reports/{id}`、`GET /jobs/{id}`、`POST /jobs/{id}/cancel`
- **设计工作台与专业引物**：`POST /tools/{thermo,pcr,orfs,restriction,codon-optimize,synthesis-check,crispr,msa,msa/primers,sequence-diff}`、`POST /tools/protein/properties`、`POST /tools/cloning/{gibson,golden-gate,golden-gate/overhangs,restriction-ligation,mutagenesis}`、`POST /tools/primers/{manual-evaluate,manual-optimize,match-partner,template-structure,degenerate,walking,nested,snp-genotyping,homology-masked,isoform-rt-pcr}`、`POST /tools/universal-primers/match`
- **表观/等温/RNA/湿实验/凝胶**：`POST /tools/epigenetics/{cpg-islands,bisulfite-convert,primers}`、`POST /tools/isothermal/{lamp,rpa}`、`POST /tools/rna/{translation-initiation,ivt-mrna-qc,sirna-shrna}`、`POST /tools/wetlab/{pcr-mix,assembly-mix,oligos,plate-layout,solution,nanodrop,culture,centrifuge,buffers/scale}`、`POST /tools/gel/size`
- **流水线与实验方案**：`POST /pipelines/{gene-to-plasmid,mutagenesis-to-verify,qpcr-assay-to-qc}`、`GET /projects/{pid}/plans`、`GET/DELETE /projects/{pid}/plans/{plan_id}`、`GET /projects/{pid}/plans/{plan_id}/export?format=...`（11 种格式）、`POST/PATCH/DELETE /projects/{pid}/plans/{plan_id}/todos[/{todo_id}]`
- **实测质控与证据归档**：`GET/POST /projects/{pid}/evidence-runs[/{id}|/sanger-assembly|/whole-plasmid]`、`GET /projects/{pid}/evidence-runs/{id}/artifacts/{input,result,source,bam,bam_index,matrix,droplet_analysis}`、`POST /quality/sanger/{trace,align,assemble,crispr-edit}`、`POST /quality/qpcr/{experiment,melt,standard-curve}`、`POST /quality/plasmid/verify`
- **转换、归档交换、参考库、插件、备份与环境**：`POST /conversions/{excel-preview,excel-convert,rdml-preview,rdml-convert}`、`POST /projects/{pid}/lab-import/{preview,commit}`、`GET /projects/{pid}/export-package`、`POST /projects/import-package/{preview,commit}`、`GET/POST /projects/{pid}/reference-library[/{key}/versions[/{v}/records[/{n}]]]`、`GET /references[/catalog]`、`POST /references/{import,custom}`、`GET /safe-plugins/capabilities`、`POST /safe-plugins/{preview,run}`、`POST /projects/{pid}/ai-proposals/{preview,apply}`、`GET /workspace/backups`、`POST /workspace/backups/run`、`GET /environment`、`POST /environment/blast`
- **本地 CLI 子进程委托**（`python -I -B -m openmollab.cli`）：
  - **带 `--data-dir <workspaceRoot>`（`main.swift` / `Client.swift` / `Conversion.swift`）**：`serve`（含 `--parent-pid` / `--watch-stdin`）、`backup`（v2 清单含 `paper-reader-v1`）、`restore`（兼容 v1/v2）、`conversion-brief`、`conversion-preview`、`conversion-import --confirm`、`call`（仅 smoke）。
  - **无工作区隔离只读调用（`ToolIndex.swift` `CatalogProcess.run`，`posix_spawn` + 30s 超时 + 64 MiB 输出上限 + `stdin` 传词，`0.6.0` 新增）**：
    - `tools export --tooluniverse <local.json>`（`ToolIndexLoader` 投影外部 ToolUniverse 只读清单）
    - `literature --query-stdin --limit 20 --input <file>... --offset <n>`（`LiteratureLoader` 离线本地题录合并检索）
    - `literature --query-stdin --limit 20 --online --provider <both|crossref|europepmc>`（`LiteratureLoader` 显式手动公开检索）
  - **包内可复制 CLI/MCP 入口（`ToolCatalogView.swift` `CatalogBundleCopy`）**：`Contents/Resources/bin/openmollab-local tools list` 与 `Contents/Resources/bin/openmollab-mcp --compact`（4 个只读目录调用，显式指定书目再增 `search_literature`）。

---

## 10. 重构交付与验收对账流程

1. **Claude 交付前自检（仅限 Swift 编译检查，不触碰后端）**：
   - 运行 `MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift` 确保 **0 error、0 warning**。
   - 对照第 0 节核对：无 `@State`/`@Observable`/`#Preview`、无 `SequenceMap`、无 `.controlSize(.mini)`、仅 `Support.swift` 扩展 `Dictionary`、`Client.swift` `<= 15` `@Published`、`WorkspaceView.swift` 仅 1 处 `.sheet(item: c.workspaceSheetBinding, onDismiss: ...)`、全部锁定符号与 `PaperCatalog.digest`/`paperSHA`/`ViewerExample`/`enum Measurement` 结构完整保留、`apps/macos/build.sh` 第 32 行已同步全部 `.swift` 文件（无遗漏无重复）、版本号保持 `0.7.0`（build `29+`）且不含 `.omlpapers`/`Claude-Conjectures`/`com.adobe.pdf`。
   - 在回复中给出变更文件清单（新增/删除/重命名的 `.swift`）以及改动摘要。
2. **交付后由验收方（Antigravity）执行的完整回归与功能对账**：
   - 同步 `tools/build-source-archive.py`（当前 334 文件，若有增删 `.swift` 同步更新）并做结构化基线比对（逐项核对 **30 `.sheet` + 2 `.popover`**、**38+1 菜单项**、14 项数据菜单、11 种方案导出、全部 96+ 前端调用路由、3 类 `CatalogProcess` 子进程契约与按钮覆盖率）。
   - 跑全套 `ruff` + `mypy`（112 模块）+ **755+ 项 `pytest` + 23 个子测试**（含 `test_architecture.py`、`test_engineering_resilience.py`、`test_r5_baseline.py`、`test_m3_extensions.py`、`test_m5_distribution.py`、`test_paper_catalog.py`、`test_tool_catalog.py`、`test_literature.py`、`test_literature_cli.py`、`test_tooluniverse_bridge.py`、`test_ai_cli.py` 与 schema v17 迁移测试）。
   - 原子重编并签名 **`OpenMolLab.app`**（`0.7.0` build `29+`，含原生 `minimap2`、`libopenmollab_kernels.dylib`、`ToolCatalog.json`、4 个离线示例与 `bin/{openmollab-local,openmollab-mcp}`），运行隔离 `/tmp` 中英双语 `--smoke --lang zh/en`、**`--smoke-papers`**（带 `OPENMOLLAB_CATALOG_FIXTURE`、`OPENMOLLAB_PAPER_PACK_FIXTURE` 等夹具）、`tools/openmollab-local tools check`、`tools/openmollab-mcp`（107 工具）与 `--compact`（4 只读工具）以及 `kill -9` 侧车自退出复现测试。

---

## 11. `0.7.0+` 前端后续路线图（可选增量任务，勿重复已完成重构）

以下 3 项按优先级排序，可分批实施：

1. **拆解巨型状态对象 `DesignStudioState`（及 `PaperAssistantState` 视图热点隔离）**：
   - `DesignStudio.swift` 中的 `DesignStudioState` 仍集中持有约 `125` 个 `@Published` 属性，任何 Tab 内输入变化都会触发较大范围重绘；建议拆分为 5 个领域子 Store（`ThermoPCRStore`、`CloningStore`、`CodonCrisprStore`、`WetlabBenchStore`、`MSAMultiplexStore`），保持零 `@State` 宏与现有 API 字段完全不变。
   - `PaperAssistantState`（`22` 个 `@Published`）若做细粒度重绘优化，必须保持其公开属性与方法签名不变以确保 `PaperSmoke.swift` 与 `Literature.swift` 零改动通过编译与烟测。
2. **主窗口原生拖拽文件导入增强（序列 + `.omlpapers` 论文包）**：
   - 为主窗口 `WorkspaceView` 增加 `.onDrop(of: [.fileURL])` 快捷导入支持：按扩展名识别 `.fa/.fasta`、`.gb/.gbk`、`.embl`、`.dna`（SnapGene）、`.gff/.gff3` 直接走现有序列导入校验流程；遇到 `.omlpapers` 直接路由至 `c.queueCatalogs(urls)` 复用既有 Finder 打开队列（严禁自动导入未知二进制或绕过字节上限）。
3. **全应用 macOS 无障碍（VoiceOver）与键盘导航补齐**：
   - 参照 `0.6.0`–`0.6.1` 在 `CatalogSelectionList`、`PaperFilingViews`、`PaperViews`、`ToolCatalogView` 中已建立的无障碍标准，为图谱画布内的特征、双链碱基行及 `DesignStudio` 关键图标按钮补齐双语 `.accessibilityLabel` / `.accessibilityHint` 与键盘焦点切换体验。
