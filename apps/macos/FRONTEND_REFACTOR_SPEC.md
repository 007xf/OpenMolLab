# OpenMolLab 0.6.1 macOS 原生前端全量功能、按钮与交接契约清单

> **0.6.1 / build 28** 包含 49 个 Swift 源文件和 25 个 `WorkspaceSheet` 路由。⌘6 打开 `.paperAssistant`，含论文库、PDF 阅读、本地笔记与查文献。论文库可按文件夹、分组和标签筛选。通用论文包和单独提供的 Anthropic 猜想包均由用户导入。⌘7 打开 `.toolCatalog`，可检索工具说明、查看 ToolUniverse 示例和复制 CLI 或 MCP 配置。联网检索需要单独输入并确认。AI 提示词只供预览和手动复制。下文保留历史基线。

> **状态更新（2026-12-07 `OpenMolLab 0.5.0` / build 22 已完成架构解耦、外观模式切换、电泳/图谱/空工作区体验升级与全应用浅色模式巡检修复）**：
> - **已完成落地并锁定**：本清单规划的 5 个新模块化文件（`DesignTokens.swift`、`AppRouter.swift`、`APIServices.swift`、`SmokeTestRunner.swift`、`DesignStudioDemo.swift`，总计 **33 个 Swift 文件**）、概念图 ①–⑩ 全局视觉统一、build 20/21 新增前端对接（MSA `DNA/蛋白`、qPCR 严格定量与熔解排序开关、SnapGene `.dna` 导出、16 类实测/组学 `StudioKpiCard` 摘要）、以及 **`0.5.0` 最新一轮体验与视觉精修**已全部落地并通过 `swiftc -swift-version 5 -typecheck -warnings-as-errors`（0 警告 0 错误）：
>   1. **外观模式切换与真 sRGB WCAG-AA 令牌**：新增 `AppAppearancePreference` / `AppAppearance.shared`（`UserDefaults("openmollab.appearance")`，`跟随系统 / 浅色（白天）/ 深色（夜间）` 实时切换全应用 `NSApp.appearance`），全量 `DesignTokens` 切换真 sRGB（`NSColor(srgbRed:...)`）通过 WCAG AA（≥ 5.0:1 Light / ≥ 4.8:1 Dark），新增 `DesignTokens.featureInkColor` 与共享 `TealTintedButtonStyle` / `View.tealTintedPill(...)`。
>   2. **空工作区无缝导入与可点药丸高亮**：左下角 `+ 导入 ▾`、`⌘O`、`⇧⌘V` 在空工作区始终可用（`Client.ensureProjectForImport` 自动创建默认/命名项目，取消操作零孤儿项目），中央空态新增一键起步按钮（`+ 新建项目` / `+ 导入序列 ▾` / `pET-28a(+)` / `pUC19`），全工作区可点按钮统一升级 Deep Teal 药丸高亮并与禁用灰态清晰区分。
>   3. **电泳图谱与矢量导出重构**：`VectorExporter.swift` 新增共享 `GelLabelLayout`（L2 最优有界 PAV 双向防重叠 + 三段折线引线 + `<100 bp` / `<10 kDa` 染料前沿分离带 + 紧邻双带细核），全面升级 `VirtualGelView`（扩至 `248×272`）、`VirtualSDSPageView`（扩至 `204×236`）、`IsoformVirtualGelView`（`256 pt`）、`RealGelSizingView` 及 5 类 SVG 导出。
>   4. **全应用 12 文件布局与浅色模式深度巡检修复**：修复双侧 F+R 手工引物微调压扁结果区（改 `VSplitView`）、`QpcrPlateHeatmapView` 浅色模式不可见白字、`PlasmidMapView` 浅色呼出文字与径向折线引线、`FeatureEditorView` 窄栏换行、`ExperimentPlansView` 浅色 PDF 导出与滚动条、`ExcelMappingWizardView` 弹性选择器、`PipelinesView` 可滚动预览、以及全应用残余低对比度硬编码色值。
> - **当前版本与工作区**：版本号已统一切换为 **`0.5.0`**（`build 22`，独立开发工作区 `~/.local/share/openmollab-dev-0.5`，数据库 `schema v17`；后端集成原生 C99 `libopenmollab_kernels.dylib` 加速 MSA / Zuker MFE / FASTQ QC）。
> - **给 Claude 的下一步范围**：**无需重做已完成的前端模块化拆解、概念图 ①–⑩ 视觉改造、外观模式切换、凝胶排版或浅色模式主巡检**；若继续推进前端打磨，请直接参考文末 **第 11 节「0.5.0+ 前端后续精修路线图」**，同时严格遵守第 0 节全部红线。
>
> **重构协作边界（请严格遵守）**：
> 1. **只读/只改 `apps/macos/`**：不要读取 `services/api/` 下的 Python 源码或测试文件，也不要运行 `pytest` 或任何后端 CLI 命令。本文件已将后端所有接口路径、参数约定和自动化测试对前端的静态检查规则完整摘出。
> 2. **前端唯一自检命令**（纯 Swift 编译器静态检查，零后端依赖）：
>    ```zsh
>    MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift
>    ```
>    若新增/删除/重命名了 `apps/macos/*.swift`，必须同步更新 `apps/macos/build.sh` 第 24 行的 `swiftc` 文件列表（**使用双引号 `"$script/FileName.swift"`**），并在交付说明中列出增删的文件名，由验收方同步登记至 `tools/build-source-archive.py` 并运行全套后端测试、`.app` 重编签名、双语 `--smoke` 及实机功能对账。
> 3. **禁止丢失任何既有功能、按钮、导出格式、快捷键、手势、API 字段或原生冒烟钩子**，且**禁止回退 `DesignTokens.swift` / `AppRouter.swift` / `APIServices.swift` / `SmokeTestRunner.swift` / `DesignStudioDemo.swift` 模块化边界与 `PlasmidMapView.swift` 非遮挡控制条布局**。

---

## 0. 自动化测试隐藏红线（重构绝对不可破坏）

以下规则由仓库后台自动化测试（`test_architecture.py`、`test_r5_baseline.py`、`test_m3_extensions.py`、`test_m5_distribution.py`）静态机检，任何一条违背都会导致验收直接失败：

1. **零 Swift 宏约束（Xcode CLT 环境无宏插件）**：
   - 全部 `apps/macos/*.swift`（注释与字符串字面量之外）**严禁出现 `@State`（含 `@SwiftUI.State`、`@ State`）、`@Observable` 或 `#Preview`**。
   - 视图局部或共享状态统一使用 `@MainActor final class ...: ObservableObject` + `@Published` + `@ObservedObject`（或仅对轻量本地缓存对象使用 `@StateObject`，禁止 `@State`）。
2. **禁止复活废弃符号**：全部 `apps/macos/*.swift` 严禁出现标识符 `SequenceMap`。
3. **唯一 `Dictionary` 扩展约束**：`extension Dictionary` / `extension Object` / `extension [String: Any]` **仅允许存在于 `Support.swift`**（当前提供 `var idKey: String`），严禁在任何其他 `.swift` 文件中声明对 `Dictionary` / `Object` 的 `extension`。
4. **扁平目录与 `build.sh` 单行编译守卫**：
   - 全部前端 `.swift` 文件必须直接放在 `apps/macos/` 根目录（**不可建子目录放 `.swift`**，正则要求 `^[A-Za-z0-9_]+\.swift$`）。
   - `apps/macos/build.sh` 中只能有 **1 条** 活跃 `xcrun swiftc` 命令，且每个文件必须写作双引号 `"$script/Foo.swift"`（不能用 `${script}`），与 `apps/macos/*.swift` 100% 一一对应、无遗漏、无重复。
   - 保留 `build.sh` 中的 `CFBundleShortVersionString = "0.6.1"`、`CFBundleVersion = "28"`、`OpenMolLabWorkspace = ".local/share/openmollab-dev-0.5"`、`CFBundleIconFile = "AppIcon"`、复制 `apps/macos/AppIcon.icns`、`tools/build-minimap2-engine.py` 原生 minimap2 打包逻辑，以及内嵌 Python 运行时对 `mappy`、`pysam`、`primer3` 的导入校验（**仅允许改动第 24 行 `xcrun swiftc` 文件列表，严禁覆盖或回退 `build.sh` 其余部分**）。
5. **零告警编译**：`MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors` 必须 **0 error、0 warning**。
6. **`Client.swift` 瘦身守卫**：`Client.swift` 中的 `@Published var` 数量必须 **`<= 15`**（当前为 13；精细状态放在 `ClientStates.swift` 或各功能独立 `ObservableObject` Store 中）。
7. **自动化测试锁定的精确文件名与符号名（`test_m3_extensions.py`）**：
   以下文件及符号声明必须原样保留（内部实现可以重构，但所在文件名与 `class`/`struct`/`enum`/`static func` 签名不可删改）：
   - `ClientStates.swift`：`class NavigationState: ObservableObject`、`class SequenceEditorState: ObservableObject`、`class PrimerDesignState: ObservableObject`、`class MeasurementSessionState: ObservableObject`、`class SequenceDiffState: ObservableObject`、`class GlobalSearchState: ObservableObject`
   - `DesignStudioVisuals.swift`：`struct RawJSONDisclosure: View`、`struct ThermoStructuredView: View`、`struct CodonStructuredView: View`、`struct MSAStructuredView: View`、`struct MultiplexStructuredView: View`、`struct CloningStructuredView: View`、`struct WetlabStructuredView: View`
   - `VectorExporter.swift`：`static func linearMapSVG`、`static func circularMapSVG`、`static func virtualGelSVG`、`static func virtualSDSPageSVG`、`static func sangerTraceSVG`、`static func renderVectorPDF`
   - `SequenceViewer.swift`：`enum SequenceSearchEngine`、`struct SequenceFindBar: View`
   - `PlasmidMapView.swift`：必须包含 `.contextMenu`
   - `WorkspaceToolsView.swift`：`struct SequenceDiffView: View`、`struct GlobalSearchView: View`
8. **保留全部原生 `--smoke` 集成验收钩子与独立 `SmokeTestRunner.swift` 边界**：
   - `main.swift` 的 `--smoke`、`--smoke-archive-reopen`、`OPENMOLLAB_DATA_DIR` 临时目录安全隔离守卫、`OPENMOLLAB_SMOKE_FIXTURES`、`OPENMOLLAB_SMOKE_PUBLIC_GENBANK`、`OPENMOLLAB_SMOKE_ADVANCED` 保持不变；全部烟测执行函数（`runFreeDesignSmoke()`、`runMRNAArchiveSmoke(_:)`、`runMeasurementSmoke(_:)`、`runProjectExchangeSmoke()`、`runProjectArchiveSmoke(_:)`、`checkArchiveAfterReopen()`、`runAdvancedSmoke(_:)`）已统一抽离至 **`SmokeTestRunner.swift`**，严禁再复制回 `main.swift`、`ProjectExchange.swift` 或 `Advanced.swift`。
9. **新增模块化与视觉系统机检守卫（`test_macos_modular_architecture_and_design_system_guardrails`）**：
   - 必须保留 5 个独立模块文件：`DesignTokens.swift`、`AppRouter.swift`、`APIServices.swift`、`SmokeTestRunner.swift`、`DesignStudioDemo.swift`。
   - `WorkspaceView.swift` **只能包含 1 处 `.sheet(` 修饰符**，且必须为统一路由 `.sheet(item: c.workspaceSheetBinding)`（禁止退回 23 处零散 `.sheet(isPresented:)`）。
   - 全部 `apps/macos/*.swift` **严禁出现 `.controlSize(.mini)`**。

---

## 1. 应用壳层、进程生命周期、国际化与 macOS 菜单栏

### 1.1 启动、窗口与本地服务 Watchdog（`main.swift`）
- **窗口与偏好**：
  - 启动先执行 `UserDefaults.standard.set(150, forKey: "NSInitialToolTipDelay")`，并在 `NSApplication.shared` 就绪后与主窗口展示前调用 `AppAppearance.shared.apply()`，通过 `AppearanceRootView` 观察 `AppAppearance.shared` 包装根视图 `Workspace`。
  - 主窗口：`NSWindow(1320×860)`，`minSize = 960×640`，`styleMask = [.titled, .closable, .miniaturizable, .resizable]`，`title = "OpenMolLab"`，`isReleasedWhenClosed = false`，居中打开。
  - `smoke` 模式用 `.accessory` 激活策略且不弹出窗口；正常桌面态用 `.regular` 并前置聚焦。
  - `triggerImportSequence()` (`⌘O`) 与 `triggerPasteSequence()` (`⇧⌘V`) 在空工作区下不再阻断，直接由 `Client.ensureProjectForImport` 无缝创建默认项目后执行导入。
- **工作区路径解析**：优先 `OPENMOLLAB_DATA_DIR`，否则 `~/<Info.plist["OpenMolLabWorkspace"] ?? ".local/share/openmollab">`。`smoke` 模式严格限制路径必须位于 `/private/tmp/`、`/tmp/`、`/private/var/folders/` 或 `/var/folders/`，普通 `--smoke` 要求目录尚不存在，`--smoke-archive-reopen` 要求目录内存在 `archived-project-smoke.json`。
- **Python 侧车拉起与父进程死亡 Watchdog（严禁回退）**：
  - 入口解析 `appPython()`：优先 `Info.plist["OpenMolLabBundledPython"]`（限定 `"PythonRuntime/bin/python3.13"`），回退 `OpenMolLabPython`。
  - 启动参数必须保留：`["-I", "-B", "-m", "openmollab.cli", "--data-dir", root.path, "serve", "--port", "0", "--parent-pid", appPid, "--watch-stdin"]`。
  - **必须向 `Process.standardInput` 绑定真实 `Pipe()` 并强引用保存为 `serviceStdinPipe`**（不要改成 `FileHandle.nullDevice`！App 遭遇 `kill -9` 时内核自动关闭该管道写端，侧车凭 stdin EOF 在 ~0.8 秒内自毁并释放 `.launcher.lock`）。
  - 通过 `errPipe` 正则 `(?<=http://127\.0\.0\.1:)\d+` 捕获端口并读取 `<root>/session-token` 完成握手，随后调用 `client.initial()`。
  - **40s 启动超时**检查：若 `client.ready == false` 调用 `fail(...)`。
  - **异常退出精准诊断（`terminationHandler`）**：先读尽剩余 stderr；若 `code == 2` 或 stderr 含 `"WORKSPACE_LOCKED"` / `"Timeout"`，给出准确双语提示（说明另一桌面端或 CLI 正在占用该工作区）；否则展示退出码与 stderr 末行。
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

### 1.3 macOS 原生菜单栏（全部 7 大菜单、36 主项 + 1 Alternate 项）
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
| | 切换双链六框 / 区段文本视图 / Toggle dsDNA / Plain View | `⌥⌘T` | 切换 `ed.sequenceViewMode` (`dsdna`/`plain`) |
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

### 2.2 `Client.swift` & `ClientStates.swift` 核心行为契约
- **`Client` 13 个 `@Published`**（须维持 `<= 15`）：`lang`, `status`, `lastError`, `ready`, `busy`, `currentJob`, `jobProgress`, `jobStage`, `showReferenceLibrary`, `showPluginWorkbench`, `showDesignStudio`, `showExcelWizard`, `showRDMLWizard`。
- **24 个细粒度子 Store**：`nav`, `ed`, `design`, `meas`, `referenceState`, `pluginState`, `studioState`, `wizardState`, `viewerState`, `sangerAssemblyState`, `crisprEditState`, `workflowState`, `featureEditorState`, `diffState`, `globalSearchState`, `proposalState`, `wholePlasmidState`, `universalPrimerState`, `isoformState`, `m7State`, `m8State`, `pipelinesState`, `plansState`, `envState`。
- **网络与安全**：`URLSessionConfiguration.ephemeral`（禁 Cookie、禁代理、35s 超时）；`raw()` 强制断言 `url.host == "127.0.0.1" && url.port == origin.port` 并附带 `Authorization: Bearer <token>`；非 2xx 解析 JSON `error.code` + `error.message`。
- **大型归档流式下载与 SHA-256 校验（build 20 新增，严禁改为内存 `Data`）**：`Client.swift` 引入 `CryptoKit` 并提供 `saveArchivedFile(_ uri: String, suggested: String)`，通过 `session.download(for:)` 直接流式落盘暂存，按 1 MiB 分块计算 `SHA256` 核对响应头 `X-Content-SHA256`，校验通过后原子替换目标文件（用于数百 MiB 的 `bam` / `matrix` / `droplet_analysis` 归档导出）。
- **非静默任务调度 `Client.work(_:_:)`（严禁改回静默丢弃）**：
  - `!ready` 时写入明确提示 `"本地服务仍在启动，请稍候再试。"` / `"Local service is still starting; please try again shortly."`。
  - `isWorking == true` 时立即置 `busy = true` 并写入 `"正在执行「\(activeTaskTitle)」，请稍候完成后再操作。"`，不静默吞掉用户点击。
  - 正常执行：180ms 延迟才置 `busy = true`（防短请求闪烁）；成功清零 `lastError` 并设状态 `"…：完成"`；抛错时同时写入 `lastError` 与 `status`。
- **轻量静默区间刷新 `inspectRangeQuietly()`**：切换特征/步进时取消前序任务刷新 `ed.metrics`/`ed.display`，不闪烁 `busy`。
- **异步作业轮询 `job(_:_:)`**：最多 650 次 × 200ms 轮询 `GET /api/v1/jobs/{id}`，实时更新 `currentJob`、`jobProgress`（0–100）、`jobStage`。
- **弹窗互斥与管理**：`dismissActiveSheet()` 覆盖全部 25 个弹窗开关；`hasBlockingSheetOpen` 覆盖除 `viewerState.showExpandedMap` 外的 24 个弹窗（让大图窗内依然可用 `←`/`→` 切特征）；`presentSheet(_:)` 先关旧弹窗再异步开新弹窗。

---

## 3. 主工作区与全应用弹窗注册表（`WorkspaceView.swift` & `WorkspaceToolsView.swift`）

### 3.1 全应用全部 28 个 `.sheet` 注册与归属（严禁重复绑定同一开关！）
1. **主窗口 `Workspace` 经 `AppRouter.swift` 单一 `.sheet(item: c.workspaceSheetBinding)` 统一挂载的弹窗（以下沿用原 23 项说明；当前 WorkspaceSheet 共 25 个路由）**（`WorkspaceSheet` 枚举 + `WorkspaceSheetRouterView`，严禁在 `WorkspaceView.swift` 新增第二处 `.sheet(`）：
   - `$nav.showNewProject`：新建项目表单（`TextField` + `取消` + `创建`）
   - `$nav.showPaste`：粘贴导入序列（`TextEditor` 520×220 + `取消` + `导入`）
   - `$nav.showEdit`：编辑当前序列（名称 `TextField` + mRNA 只读说明或 `TextEditor` + `取消` + `保存`）
   - `$m.showMeasurements` → `MeasurementsView`
   - `$c.showReferenceLibrary` → `ReferenceLibraryView`
   - `$c.showPluginWorkbench` → `PluginWorkbenchView`
   - `$c.showDesignStudio` → `DesignStudioView`
   - `$c.showExcelWizard` → `ExcelMappingWizardView`
   - `$c.showRDMLWizard` → `RDMLMappingWizardView`
   - `$nav.showFeatureEditor` → `FeatureEditorView`
   - `$nav.showLineage` → `ConstructLineageView`
   - `$nav.showDiff` → `SequenceDiffView`
   - `$nav.showGlobalSearch` → `GlobalSearchView`
   - `$nav.showProposalReview` → `AIDesignProposalView`
   - `$nav.showUniversalPrimers` → `UniversalPrimerMatchSheet`
   - `$nav.showHotBackups` → `HotBackupSheet`
   - `$nav.showPipelines` → `PipelinesSheetView`
   - `$nav.showExperimentPlans` → `ExperimentPlansSheetView`
   - `$nav.showEnvironmentSettings` → `EnvironmentSettingsSheetView`
   - `$nav.showShortcuts` → `KeyboardShortcutsSheetView`
   - `$m.showWholePlasmid` → `WholePlasmidVerifySheet`（**主界面入口专用开关**）
   - `$d.showCurve`：qPCR 标准曲线 JSON（`TextEditor` 550×200 + `取消` + `计算`）
   - `$d.showValidation`：实验复核记录（批次/方法/日期/备注 4 个 `TextField` + 结论 `Picker` [`untested`/`passed`/`failed`/`review`] + `取消` + `保存`）
2. **`MeasurementsView` 内部嵌套注册的 4 个 `.sheet`**：
   - `$m.showAI` → `AIExportView`
   - `$m.showSangerAssembly` → `SangerAssemblyView`
   - `$m.showCrisprEdit` → `CrisprEditView`
   - `$m.showMeasurementsWholePlasmid` → `WholePlasmidVerifySheet`（**必须使用独立开关 `showMeasurementsWholePlasmid`，绝不可复绑 `showWholePlasmid`！**）
3. **`InteractiveSequenceMap` 内部注册的 1 个 `.sheet`**：
   - `$v.showExpandedMap` → 全尺寸质粒/线性大图窗（`760×560` 最小 / `920×680` 默认）。

### 3.2 主界面顶栏 `WorkspaceHeaderBar`（4 档 `ViewThatFits` 自适应，零折行）
- 左侧：左栏开关按钮 (`sidebar.left`)、品牌标题 `OpenMolLab`、（宽屏）副标题、全局检索按钮 (`全局检索`/`检索`/放大镜 → `nav.showGlobalSearch`)。
- 中/右主入口（宽→窄依次退化，最窄折叠为 `工具`/`Tools` 下拉菜单）：
  - `实验方案` / `Plans` (`showExperimentPlans`)
  - `序列对比` / `Diff` (`showDiff`)
  - `自动流水线` / `Pipelines` (`showPipelines`)
  - `设计工作台` / `Design Studio` (`showDesignStudio`)
  - 窄屏 `工具` 菜单包含全部 5 项：`设计工作台… (⌘1)`、`自动流水线… (⌘2)`、`序列对比… (⌘3)`、`实验记录与质控… (⌘4)`、`实验方案中心… (⌘5)`。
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
- 右侧：`设置` / `Settings` (`gearshape` → `nav.showEnvironmentSettings`)、条件 `取消作业` / `Cancel`（`currentJob` 非空时显示，`POST /jobs/{id}/cancel`）、右栏开关按钮 (`sidebar.right`)。

### 3.3 主界面三栏 `HSplitView` 全部控件
1. **左栏 `NavigationPane`（215–320 pt）**：
   - `TextField("项目名称"/"Project name")`（支持回车提交）+ `Button("新建"/"New")`。
   - 项目列表（点击切换 `selectProject`）与当前项目序列列表（点击切换 `selectSequence`）。
   - 格式 `Picker` 6 项：`FASTA` (`fasta`)、`GenBank` (`genbank`)、`EMBL` (`embl`)、`SnapGene (.dna)` (`snapgene`)、`GFF3` (`gff3`)、`DNA 文本`/`Raw DNA` (`raw`)。
   - `Button("从文件导入"/"Import File")`、`Button("粘贴"/"Paste")`（`snapgene` 禁用）。
   - `Menu("内置参考转录本"/"Built-in Transcripts")`（动态遍历 `nav.catalog` → `importCatalog`）。
   - `Menu("经典基础载体"/"Classic Vectors")`（动态遍历 `nav.presetVectors` → `importPresetVector`）。
2. **中栏 `EditorPane`（min 380 pt，`layoutPriority(1)`）**：
   - 序列名 + `Button("查找"/"Find")`（切 `ed.findVisible`）+ 元信息 + 条件 `SequenceFindBar`。
   - 区间与视图模式条（2 档自适应）：`起点`/`Start`、`终点`/`End` `TextField`、`反链`/`Rev` & `翻译`/`Translate` `Toggle`、`Button("查看区间"/"Inspect")`、视图模式分段 `Picker`（`"dsdna"` 双链六框 / `"plain"` 区段文本）。
   - `InteractiveSequenceMap`（线性/环状图谱）+ `ed.metrics` + `DoubleStrandSequenceView`（或纯文本滚动区）。
   - 折叠抽屉 `DisclosureGroup("注释（N）"/"Annotations (N)")` → `AnnotationsDrawerView`（前 80 条可点击行 + `RawJSONDisclosure`）。
   - 底部 `sequenceActionBar`（3 档自适应，窄屏折入 `更多操作`/`更多` 菜单，全部 8 个动作）：
     1. `Menu("历史版本"/"Revisions")`（遍历 `nav.revisions` 切换历史修订）
     2. `Button("编辑"/"Edit")`
     3. `Button("编辑特征…"/"Features…")`（mRNA 禁用）
     4. `Button("自动注释"/"Auto-Annotate")`（mRNA 禁用）
     5. `Button("血缘谱系…"/"Lineage…")`
     6. `Button("通用引物…"/"Univ. Primers…")`（mRNA 禁用）
     7. `Button("恢复旧版"/"Restore")`
     8. `Menu("导出"/"Export")` 5 项：`FASTA`、`GENBANK` (`.gb`)、`EMBL`、`GFF3`、`ORIGINAL` (`.dat`)。
3. **右栏 `AnalysisPane`（295–420 pt）**：
   - 预设 `Picker` 4 项（`standard-pcr-v1`、`short-qpcr-v1`、`cloning-pcr-v1`、`custom-v1`）+ `上限`/`Max` `TextField`。
   - 折叠区 `高级设计参数` / `Advanced Parameters`：产物最小/最大 `TextField`、`Tm min/opt/max` & `ΔTm` 4 个 `TextField`、`跨外显子接头` & `TaqMan 探针` 2 个 `Toggle`、`聚合酶 Tm` 7 项 `Picker`（`standard`, `neb_q5`, `phusion_hf`, `phusion_gc`, `taq`, `kapa_hifi`, `primestar_gxl`）、`避让模板发夹` `Toggle` + `扫描发夹`/`Scan` 按钮、`F 5' 接头` & `R 5' 接头` 2 个 `TextField`。
   - `Toggle("使用目标区段"/"Target Range")` + 主按钮 `自由设计` / `Design Primers` (`.borderedProminent`)。
   - 候选引物列表 + 当前候选序列条 + `复制`/`Copy` 按钮。
   - 3 个复核按钮：`热力学`/`Thermo`、`模板模拟`/`PCR Sim`、`BLAST 匹配`/`BLAST`。
   - `Menu` BLAST 参考库 2 项：`内置参考面板（3 条转录本）`、`索引当前项目全部序列（BLAST）`。
   - `保存报告`/`Save Report` + `实验记录`/`Validation`（开 `d.showValidation`）+ `Toggle("报告附当前候选的最近 20 条测量归档")`。
   - `MainAnalysisSummaryView`（空态 / 所选引物 / 热力学 / PCR 模拟 / BLAST / 标准曲线卡片 + `RawJSONDisclosure`）。
   - 历史报告列表 + 底部 3 控件（2 档自适应）：
     - `Button("打开导入报告"/"Open Imported")`
     - `Menu("下载报告"/"Download")`（普通报告 `JSON`/`HTML`/`CSV`/`FASTA`；归档报告 `JSON`/`HTML`/`ORIGINAL`）
     - `Menu("实测质控"/"Measured QC")` 3 项：`qPCR 标准曲线`、`Sanger / qPCR 实验与归档… (⌘4)`、`全质粒长读长核验 (Nanopore)…`（mRNA 或无序列禁用）。
4. **底部状态栏**：作业进度条（0–100% + `jobStage`）或 `busy` spinner + `c.status`（报错红色且可选中）+ 报错清除按钮 (`xmark.circle.fill` 清 `c.lastError`) + 3 档自适应快捷键提示。

### 3.4 `WorkspaceToolsView.swift`（2 个独立 Sheet）
- **`SequenceDiffView`**（`740×540` min / `880×620` ideal）：
  - `关闭` (`.cancelAction`)；左/右序列选择器（各含分段 `Picker` `项目序列`/`粘贴 DNA`、序列 `Picker` + 修订 `Picker` 或 `TextEditor`）；`Toggle("仅显示含差异的比对块")`、`Button("交换 A/B")`、主按钮 `执行序列对比` (`POST /tools/sequence-diff`)。
  - 结果：5 张 KPI 卡、全等提示或前 100 处变异（含 CDS 蛋白效应色标 `silent/missense/nonsense/frameshift/start_lost`）、前 120 块彩色差异对齐块、`RawJSONDisclosure`。
- **`GlobalSearchView`**（`720×500` min / `820×560` ideal）：
  - `关闭` (`.cancelAction`)；搜索 `TextField`（回车触发）+ `搜索` 按钮 (`GET /search`)；`Toggle("仅当前项目")`、`Toggle("包含已归档项目")`；6 个分类药丸按钮（`all`/`project`/`sequence`/`primer_pair`/`report`/`evidence_run`）；点击结果行自动跨项目切换并跳转至对应序列、Design Studio 引物库、报告或实测归档。

---

## 4. 交互式图谱、双链六框序列视图、特征/血缘与矢量导出

### 4.1 交互式质粒/线性图谱（`PlasmidMapView.swift`）
- **性能与交互契约（重构不可回退）**：
  - 环状图采用双状态隔离：`SettledCircularCanvasHost`（仅观察 `MapRenderState.renderedZoom`，像素面积 `<= 6_000_000 px²` 开 Metal `.drawingGroup()`）+ `PannableCircularViewport`（仅观察 `MapPanState`，纯 GPU `.scaleEffect` + `.offset`，120ms 防抖后高清重绘）。
  - 环状原生层 `CircularMapInteractionNSView`（`NSViewRepresentable`）：放大且 `"pan"` 模式左键拖拽平移（光标 `.openHand`↔`.closedHand`）；否则角度拖拽环状选区（`.crosshair`，支持跨原点）；双击复位 `1.0×`；放大态双指 `scrollWheel` 平移；触控板 `magnify` 捏合缩放并在松手提交。
  - 线性图：`layoutLinearMap` **严格按基因组坐标分配最多 4 条箭头轨道（Zoom-invariant，缩放 1.0×–5.0× 永不跳轨）**，下方独立错列呼出标签带 + 直线/三次 Bézier 引线；`DragGesture` `<4px` 点击命中箭头或标签，`≥4px` 水平框选；支持 `MagnifyGesture` 捏合缩放。
  - 本地键盘监听（非文本焦点、非阻塞弹窗且已选特征时）：`←`/`→` 步进特征并静默刷新区间；非大图窗 `Esc` 取消选中。
- **全部控件**：
  - 固定 2 行头栏：标题 + `hoveredInfo`；缩小 (`-0.25`)、`Slider(1.0...5.0)`、放大 (`+0.25`)、倍率复位按钮、环状拖拽模式分段 `Picker` (`pan`/`select`)、大图窗按钮 (`showExpandedMap`)、`Toggle("单切限制酶")`（首次自动加载单切酶）、`Button("设为目标")`、`Menu("导出图谱")` 2 项（`导出高清矢量 SVG…`、`导出论文级 PDF…`）。
  - 条件发夹高亮条：`清除高亮`/`Clear` 按钮。
  - 特征丝带（前 80 条）：上一特征 `‹`、下一特征 `›`、序号 `i/N`、特征药丸按钮（每个带 **6 项右键 `.contextMenu`**：`以此特征设计 PCR 引物`、`设计 CRISPR gRNA`、`以此位点定点突变`、`加入 Gibson / Golden Gate 克隆部件`、`蛋白理化性质 & SDS-PAGE` [非 mRNA]、`编辑序列特征…`）。
  - 单切酶位点栏列出全部已载入的标签，可点选或用左右箭头切换。点击聚焦 ±3 bp，普通图和大图同步突出选中的名称、位置和引线。同坐标名称可单独切换，每个带 **3 项右键 `.contextMenu`**：`设为双酶切克隆 5′ 酶`、`设为双酶切克隆 3′ 酶`、`加入虚拟酶切电泳`。
  - 大图窗 `expandedMapSheet`：含缩放条、单切酶 Toggle、导出图谱 Menu、`关闭` 按钮、大图与双丝带。

### 4.2 高性能双链六框序列视图与序列内查找（`SequenceViewer.swift`）
- **性能契约（严禁回退至每帧 `Array(seq)`）**：
  - `DoubleStrandSeqCache` 按 `sid:rev:utf8Count` 缓存大写 ASCII `[UInt8]`；`FastSeqCodec` 使用 64 项查表位运算翻译 + 二分命中检测 + `O(1)` 全选/未选快路径 + run-length 合并高亮（支持环状跨原点选区与粉红搜索命中覆盖黄色选区）。
  - `DoubleStrandRowView: Equatable` 配合 `.equatable()` 防无关行重绘；超过 2400 bp 自动分页。
- **控件**：
  - `SequenceFindBar`（固定 2 行）：`TextField`（实时/回车搜索）、`×` 关闭、分段 `Picker`（`dna` / `iupac` / `aa` 6 框）、命中计数 `i/N`、`◀` 上一处、`▶` 下一处。
  - 工具栏：`Picker("翻译框")`（0 / 1 / 3 / 6 框）、`Picker("每行")`（`60 bp` / `90 bp`）、`Button("跳转到选区")`。每次点击均滚动到选区起点所在行并短暂描边，跨页时先切换到目标页。
  - 超过 2400 bp 显示分页栏：`上页`/`Prev`、`下页`/`Next`。
  - 拖拽跨碱基框选或点击行选中后显示局部选区条：`Button("设为设计目标")`、`Button("复制序列")`、`Button("全选重置")`。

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
  - 左栏：`最短氨基酸` + `扫描 ORF`；自定义蛋白序列 + `pH` + `蛋白性质`；ORF 列表（点击联动主编辑器与蛋白性质）；`VirtualSDSPageView`（浅色考马斯胶 + 深色墨水，容器扩至 `204×236`，共享 `GelLabelLayout` PAV 防重叠 + 三段折线引线 + `<10 kDa` 染料前沿带）+ `SVG`/`PDF` 导出按钮 + ProtParam 摘要卡。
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

## 7. 转换向导、AI 交接/提案、项目包、参考库、插件与设置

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
  - `importSequencePackage()`：≤6 MiB 一次性读入内存防 TOCTOU，遇 `PACKAGE_PASSPHRASE_REQUIRED` 弹密码框重试预览，再经带 SHA-256 的 `NSAlert` 确认导入为新项目。
- **`Advanced.swift`**：
  - `importLaboratoryBatch()`：≤6 MiB ZIP 预览 + `NSAlert` 确认摘要归档。
  - `ReferenceLibraryView`（`700×480` min / `800×540` ideal）：`关闭`、库检索、左栏集合列表、右栏不可变版本 `Menu`、版本内筛选、`建为 BLAST 索引`、记录列表 + `上一页`/`下一页`（40 条分页）、详情摘要 + 外置 `RawJSONDisclosure`、底部库标识/标题/FASTA·GenBank `Picker` + `从文件归档新版本…`。
- **`PluginWorkbench.swift`**：
  - `PluginWorkbenchView`（`660×420` min / `740×460` ideal）：`关闭`、`选插件 JSON…`（64 KB）、`选输入表 JSON…`（1 MB）、`使用合成示例`、`预览并运行…`（带摘要二次确认弹窗）、`导出结果…`；展示能力胶囊或结果表 + 外置 `RawJSONDisclosure`。
- **`EnvironmentSettingsView.swift`**：
  - `EnvironmentSettingsSheetView`（`⌘,`，`680×600` min / `720×660` ideal）：顶栏 `快捷键` (`⌘/`)、`重新检测`、`关闭`；分段 `Picker` 实时切换语言（`跟随系统 / 中文 / English`）与**外观模式（`跟随系统 / 浅色（白天）/ 深色（夜间）` | `Follow System / Light / Dark`，实时显示当前 macOS 系统外观并持久化至 `openmollab.appearance`）**；应用/Python/SQLite/Primer3/长链折叠诊断（全部状态色统一使用 `DesignTokens.statusPass/Warn/Error`）；NCBI BLAST+ 状态（带 `instantTooltip`）、路径文本框 + `选择目录…` + `应用并即时校验` + `恢复自动探测`；MSA 与 CRISPR ONNX 诊断。
  - `KeyboardShortcutsSheetView`（`⌘/`，`660×460` min / `700×500` ideal）：双栏 4 组完整快捷键速查表（`⌘,` 文案同步为“语言、外观与环境”）+ `关闭`。

---

## 8. 全局视觉统一蓝图、概念图落地细则与对比度/排版契约

本次前端重构采取**一步到位的全应用全局视觉统一**（主窗口 + 全部工作台/弹窗共享同一套 Design System），按概念图的美学方向整体升级，同时严守以下工程与体验标准：

### 8.1 统一设计令牌文件：`apps/macos/DesignTokens.swift`（新建并登记至 `apps/macos/build.sh`）
- **真 sRGB 与 WCAG-AA 双模式精度（`0.5.0` 已升级）**：
  - 全量动态色已由旧 `calibratedRed`/`calibratedWhite` 迁移至**真 sRGB `NSColor(srgbRed:green:blue:alpha:)`**，确保色值与十六进制标注 100% 一致并通过 WCAG AA 实测校验：
    - 主品牌深蓝青（Deep Teal）：`brandTeal`（Light `#0F766E` 5.47:1 / Dark `#14B8A6` 7.00:1）、高对比青绿文字墨水 `brandTealInk`（Light `#0D6962` 6.53:1 / Dark `#2DD4BF` 9.34:1）、白字按钮专用填充 `brandTealButtonFill`（Light 5.47:1 / Dark 4.81:1）。
    - 语义状态色：`statusPass`（5.02:1 / 9.04:1）、`statusWarn`（5.03:1 / 10.42:1）、`statusError`（5.74:1 / 6.29:1）、`statusInfo`（7.90:1 / 5.83:1）。
    - **元件文字高对比墨水**：新增 `DesignTokens.featureInkColor(type:label:index:)` / `featureInkColor(for:label:index:)` 与 `FeatureLegendEntry.inkColor`（8 类元件 Light 均 ≥ 5.02–7.59:1，Dark 均 ≥ 6.29–11.71:1），专用于浅色画布/PDF 呼出标签、徽章与抽屉文案，而 `featureColor` 保留明亮图元弧带填充。
    - **浅色 / 深色分层表面与语义别名**：浅色模式按顶栏 `#EDF1F5` → 侧栏 `#F1F4F8` → 窗口/右栏 `#F4F6F9` → 纯白主画布/卡片 `#FFFFFF`（配冷灰蓝描边与微投影 `cardShadow`）与代码块 `#EEF2F6` 分层；深色模式保持三层碳灰阶；同步提供语义别名（`panelBackground`、`elevatedCardBackground`、`hairlineBorder`、`subtleBorder`、`accent`、`accentSoft`、`selectionHighlight`、`codeBackground`）。
    - **共享交互药丸样式**：新增 `TealTintedButtonStyle` 与 `View.tealTintedPill(enabled:active:horizontalPadding:verticalPadding:cornerRadius:)`，在浅色与深色模式下均赋予可点按钮/菜单清晰青绿高亮与鲜明禁用灰态区分（匹配右栏 `实测质控 ▾` 视觉反馈）。
- **专用科学画布色彩隔离（不受普通 Light/Dark 表面色覆盖）**：
  - **暗色 UV 凝胶**（`VirtualGelView`、`IsoformVirtualGelView`、`RealGelSizingView`）：固定暗底配高亮青/白/绿（`RealGelSizingView` 空态文案已修正为高对比浅白文字）。
  - **浅色考马斯 SDS-PAGE 凝胶**（`VirtualSDSPageView`）：固定淡蓝底 `RGB(0.90, 0.94, 0.99)` 配深蓝灰墨水 `RGB(0.22, 0.28, 0.42)`（深色模式下绝不可退回浅灰 `.secondary`）。
  - **qPCR 96/384 孔热图与多重 PCR 交叉二聚体热图**：`QpcrPlateHeatmapView` 已升级不透明高对比孔底色（白字 ≥ 5.5:1），`undetermined` 孔改用 `.primary` 文字并加 `rowLetters` 越界守卫。
- **字号、间距、圆角与按钮尺寸阶梯**：
  - 全应用 **零 `.controlSize(.mini)`**；有充裕空间的按钮一律使用常规尺寸（`.regular`），仅在紧凑单行卡片内辅助动作保留 `.small`。
  - 语义正文最低 `.subheadline`（主力 `.callout` / `.body`），严禁出现 `< 9.5 pt` 不可读微字（Canvas 微标下限 `9.5–10.5 pt`）。
  - 统一 KPI 卡片等高定宽居中（`72–76 pt` 或 `62 pt` 家族），并排二级结构框保持 1:1 等宽等高。

### 8.2 主窗口概念图 ①–⑩ 精确落地与防漏映射（`WorkspaceView.swift` + `PlasmidMapView.swift` + `SequenceViewer.swift`）
1. **① 统一原生标题栏**：左侧栏切换按钮 + **动态显示当前序列名为主标题**（如 `pUC19 Demo Backbone`）与副标题（`项目名 · 长度 bp`，无序列时回退 `OpenMolLab`）；右上角务必保留一个低调的**齿轮图标（`设置 ⌘,`）**方便进入语言与 BLAST+ 设置，后台有异步作业时动态展示 `取消作业`。
2. **② 去边框原生工具栏**：改为极简无框图标 + 短标签按钮：**`工作台` (`⌘1`)、`流水线` (`⌘2`)、`方案` (`⌘5`)、`对比` (`⌘3`)、`质控` (`⌘4`)、`数据 ▾`（完整保留原 14 项）**，窄屏优雅折入 `工具 ▾`，零折行抖动。
3. **③ 顶栏全局检索框 + 右栏开关**：原生风格的 `🔍 检索  ⌘K` 伪搜索框（点击打开 `GlobalSearchView`）+ 右侧 Inspector 栏切换按钮。
4. **④⑤ 极简 Source List 左侧栏与空工作区无缝起步（`0.5.0` 已升级）**：
   - `项目` 区段头右侧放 Deep Teal 药丸 `+ 新建` 按钮（打开新建项目弹窗 `⌘N`），移除原占高行的常驻新建输入框。
   - `序列` 区段头带数量徽标；列表项左侧显示**环状 (`○`) / 线性 (`├─┤`) 拓扑微图标**，右侧等宽千分位长度（如 `2,749`），选中态用低饱和品牌青绿。
   - 底部固定条收敛为 **`+ 导入 ▾` Deep Teal 药丸下拉菜单**（`c.ready` 即始终可点，空工作区点击任何导入项均由 `Client.ensureProjectForImport(defaultName:)` 自动建项，取消文件/粘贴弹窗零孤儿项目），完整承接：从文件导入…（FASTA/GenBank/EMBL/SnapGene `.dna`/GFF3）、粘贴序列… (`⇧⌘V`)、内置参考转录本（`nav.catalog`）、经典基础载体（`nav.presetVectors`）。**不要渲染无后端接口的假 `−` 删除按钮**。
   - **中央空工作区起步卡 `emptyWorkspaceStarterView`**：无选中序列时提供一键起步 CTA（`+ 新建项目`、`+ 导入序列 ▾`、`载入 pET-28a(+)`、`载入 pUC19`）。
   - **全工作区可点按钮药丸高亮**：顶栏工具按钮、检索框、设置、侧栏按钮、编辑操作栏与右栏动作统一应用 `TealTintedButtonStyle` / `.tealTintedPill(...)`，与禁用灰态一眼可辨。
5. **⑥ 中栏标题区、可拖动 `VSplitView` 与坐标基准**：
   - 标题行：当前序列名 + 精炼一行元数据（修订、拓扑、长度、GC%）；右侧放 **`⌘F` 查找图标按钮**（开关 `SequenceFindBar`）+ 分段视图切换 **`分屏 | 仅图谱 | 仅双链 | 文本`**（保留「图谱 + 双链同屏联动」体验）。
   - **默认分屏模式中间使用可上下拖拽调节比例的原生 `VSplitView`**（上半图谱 `minHeight: isCirc ? 290 : 250`、`idealHeight: isCirc ? 396 : 330`；下半双链六框 `minHeight: 140`、`idealHeight: 230`），注释抽屉徽章使用 `DesignTokens.featureInkColor`。
   - **严格保持 `0-based half-open [start, end)` 坐标体系**：区段输入框与前后端全链路保持 0-based（不要改成 1-based，避免与 Diff、Sanger 比对、AI 协议产生 1 bp 偏移）。
6. **⑦ 环状 / 线性图谱视觉升级与防裁切/浅色可读契约（`0.5.0` 已落地，不动底层高性能引擎）**：
   - 环状图谱右侧展示**元件类型色彩图例**（启动子 / CDS / 复制起点 / 抗性标记 / 多克隆位点 / 引物 / 调控元件 / 终止子，支持双语），圆心副标题支持双语并自动适配小半径空间；呼出标签、限制酶标签与药丸统一使用 `DesignTokens.featureInkColor` / `featureResistanceInk`，具备 CJK 宽度估算、径向折线引线（`kneePt`）与按行区间占用的优先选中排布；`expandedMapSheet` 统一 `windowBackground` 与图例。
   - **非遮挡底栏控制条 `mapBottomControlsRow`（严禁改回画布右下角浮动遮挡）**：缩放滑块/倍率、拖拽平移 vs 框选模式切换与大图窗按钮 `⤢` 独立置于画布下方、特征丝带正上方；环状画布保留安全上下呼出留白 `safeMarginY`，保证窄高状态下顶部/底部元件标签零裁切、零遮挡。
   - **严禁重写或回退**：120 fps Metal 缓存 (`SettledCircularCanvasHost` + `PannableCircularViewport`)、AppKit `CircularMapInteractionNSView` 拖拽/双指平移/捏合/角度选区/双击复位、线性图谱缩放不变 4 轨算法、`←`/`→`/`Esc` 键盘导航、以及特征 6 项 & 单切酶 3 项右键 `.contextMenu`。
7. **⑧⑨ 双链六框视图与底部收束栏（不动底层 O(1) 缓存）**：
   - 选区高亮切换为低饱和品牌青绿（替代刺眼亮黄）；**完整保留** `DoubleStrandSeqCache` + `FastSeqCodec` + `DoubleStrandRowView: Equatable` + `2400 bp` 分页 + `翻译框 (0/1/3/6)` / `每行 (60/90 bp)` / `跳转到选区` + 拖拽框选浮条（`设为设计目标` / `复制序列` / `全选重置`）。
   - 底部操作栏收束为 5 组清晰入口，完整覆盖原 8 项动作：**`历史版本 ▾`**（动态修订）、**`编辑`**、**`注释 ▾`**（编辑特征… / 自动注释 / 导入 GFF3… / 展开注释列表）、**`···`**（血缘谱系… / 通用引物… / 恢复旧版）、右对齐 **`导出 ▾`**（FASTA / GenBank / EMBL / GFF3 / **SnapGene `.dna`［build 20 后端已支持 `?format=snapgene`］** / ORIGINAL）。
8. **⑩ 右栏渐进披露 Inspector**：
   - 顶部区段头 `引物设计` + `···` 菜单；参数区紧凑呈现 `预设`、`候选数`、折叠 `高级参数`（完整保留原 7 聚合酶等全部高级控件）、`使用目标区段`、通栏**品牌深青绿主按钮 `自由设计`**。
   - 候选区采用**渐进披露**：未设计/未选中时呈现极简空态（如概念图）；**选中任意候选引物后**自然展开当前序列条 + `复制` + `热力学 / 模板模拟 / BLAST 匹配` 复核按钮组 + `BLAST 参考库 ▾` + `实验记录` + `MainAnalysisSummaryView`。
   - 报告区：`历史报告` 折叠栏带数量徽标 + `保存报告` + `实测质控 ▾`（3 项），`报告附最近 20 条归档`、`下载报告 ▾`、`打开导入报告` 顺畅收纳在报告区或 `···` 菜单内零遗漏。
9. **底栏状态条**：左侧圆点状态灯（就绪绿点 / 运行中进度条或转圈 / 报错红点 + 红字 + 一键清除 `xmark.circle.fill`），右侧精炼快捷键提示（如 `⌘K 检索 · ⌘1 工作台 · ⌘/ 快捷键`）。

### 8.3 全应用工作台与全部弹窗一步到位视觉统一
将以下全部二级工作台与弹窗统一切换至 `DesignTokens.swift` 视觉体系（**只升级视觉皮肤、层次与错误提示，不改动底层算法、API 字段与交互逻辑**）：
- **工作台与核心窗口**：`DesignStudio.swift` + `DesignStudioTabs.swift` + `DesignStudioVisuals.swift`（10 页签）、`PrimerWorkflowsView.swift` + `PrimerWorkflowsVisuals.swift`（8 子模式含 Primer Premier 6 微调）、`PipelinesView.swift`（3 流水线分屏）、`ExperimentPlansView.swift`（方案中心 + To-Do + 11 导出）、`Measurements.swift`（实测质控 + Sanger 拼接 + CRISPR 编辑）、`M6ToolsView.swift` / `M7ToolsView.swift` / `M8ToolsView.swift`、`WorkspaceToolsView.swift`（序列对比 + 全局检索）。
- **工具与设置弹窗**：`Conversion.swift`、`AIExport.swift`、`Advanced.swift`、`PluginWorkbench.swift`、`EnvironmentSettingsView.swift`（含 `KeyboardShortcutsSheetView`）。
- **全应用统一纪律**：
  - 所有弹窗顶部对齐（`.frame(..., alignment: .topLeading)`）、统一头栏样式（标题 + 副标题 + 操作 + 关闭）、统一药丸 Tab 栏与青绿主按钮、**`RawJSONDisclosure` 严格置于主结果 `ScrollView` 外部下方**。
  - **显式错误横幅全覆盖**：所有主要工作台与弹窗顶部统一展示 `InlineErrorBanner(c: c)`，杜绝报错后界面空白无提示。
  - **全中文零英文残留**：中文模式不得残留未译标签（如 `"FORWARD"`、`"REVERSE"`、`"FWD +"`、`"REV −"`、`"Hairpin"`、`"Homodimer"`、`"Heterodimer"`、`"Digest"`、`"validation: untested"` 均已有对应中文文案；保留学术缩写 `Tm`/`GC`/`ΔG`/`PCR`/`CRISPR`/`BLAST+`/`SDS-PAGE`/`CSV`/`SVG`/`PDF`）。
  - **零逻辑回退禁区**：不要重写 `Client.swift` 网络鉴权/轮询/并发提示、`main.swift` Watchdog/退出超时/Smoke 流程、`VectorExporter.swift` SVG/PDF 生成器、`ProjectExchange.swift` 一次性读盘与加密导出、`DoubleStrandSeqCache`/`FastSeqCodec` 与 `PlasmidMapView` Metal/AppKit 交互引擎。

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
- **本地 CLI 子进程委托**（`python -I -B -m openmollab.cli --data-dir <workspaceRoot>`）：`serve`（含 `--parent-pid` / `--watch-stdin`）、`backup`、`restore`、`conversion-brief`、`conversion-preview`、`conversion-import --confirm`、`call`（仅 smoke）。

---

## 10. 重构交付与验收对账流程

1. **Claude 交付前自检（仅限 Swift 编译检查，不触碰后端）**：
   - 运行 `MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift` 确保 **0 error、0 warning**。
   - 对照第 0 节核对：无 `@State`/`@Observable`/`#Preview`、无 `SequenceMap`、无 `.controlSize(.mini)`、仅 `Support.swift` 扩展 `Dictionary`、`Client.swift` `<= 15` `@Published`、`WorkspaceView.swift` 仅 1 处 `.sheet(item:)`、锁定的 17 个符号名与 5 个模块化文件完整保留、`apps/macos/build.sh` 已同步全部 `.swift` 文件且版本号保持 `0.5.0`（build `22+`）。
   - 在回复中给出变更文件清单（新增/删除/重命名的 `.swift`）以及改动摘要。
2. **交付后由验收方（Antigravity）执行的完整回归与功能对账**：
   - 同步 `tools/build-source-archive.py`（若有增删文件）并做结构化基线比对（逐项核对 28 弹窗、36+1 菜单项、14 项数据菜单、11 种方案导出、全部 96+ HTTP 路由与按钮覆盖率）。
   - 跑全套 `ruff` + `mypy` + **573+ 项 `pytest`**（含 `test_architecture.py`、`test_engineering_resilience.py`、`test_r5_baseline.py`、`test_m3_extensions.py`、`test_m5_distribution.py` 与 schema v17 迁移测试）。
   - 原子重编并签名 **`OpenMolLab 0.5.0 Dev.app`**（build `22+`，含原生 `minimap2`、`mappy`、`pysam`），运行中英双语 `--smoke --lang zh/en`、`tools/openmollab-local --help`（验证冷启动 `< 150 ms`）、`tools/openmollab-mcp`（107 工具）及 `kill -9` 侧车自退出复现测试。

---

## 11. `0.5.0+` 给 Claude 的前端后续精修路线图（可选增量任务，勿重复已完成的模块化重构）

以下 4 项是 `0.5.0` 之后最有价值的纯前端增量改进，按优先级排序，Claude 可按需分批实施：

1. **拆解 `DesignStudioState` 巨型状态对象（高收益、低风险）**：
   - 当前 `ClientStates.swift` 中的 `DesignStudioState` 仍集中持有约 `125` 个 `@Published` 属性，任何 Tab 内输入变化都会触发 `DesignStudioView` 较大范围重绘。
   - 建议拆分为 5 个领域子 Store（如 `ThermoPCRStore`、`CloningStore`、`CodonCrisprStore`、`WetlabBenchStore`、`MSAMultiplexStore`），在 `Client` 中按需注入，保持零 `@State` 宏和现有 API 字段完全不变。
2. **浅色模式（Light Mode）深度视觉巡检（✅ 主体已于 `0.5.0` 完成，剩余仅增量回归）**：
   - 已完成全应用真 sRGB WCAG-AA 令牌升级、外观切换器（`跟随系统 / 浅色 / 深色`）、`PlasmidMapView` 浅色呼出文字与径向折线、`QpcrPlateHeatmapView` 高对比孔底色、`SignalPlot` 去 `.drawingGroup()` 失真与 `°C` 刻度、`PrimerWorkflowsView` 双侧 `VSplitView` 与动态 `baseTint`、`PrimerWorkflowsVisuals` 多泳道重叠错列与巢式真实偏移、`DesignStudioVisuals`/`Tabs` 可滚动 KPI 与 2 行工具栏、`FeatureEditorView` 2 行表单、`ExperimentPlansView` 强制 `.aqua` PDF 打印、`PipelinesView` 可滚动预览、`ExcelMappingWizardView` 弹性选择器，以及 12 文件残余硬编码色值清零。
   - 后续仅需在新增任何视图或实测摘要卡片时延续 `DesignTokens` 语义色阶与浅色实机截屏抽检即可。
3. **原生拖拽文件导入增强**：
   - 为主窗口 `WorkspaceView` 增加 `.onDrop(of: [.fileURL])` 快捷导入支持，按扩展名自动识别 `.fa/.fasta`、`.gb/.gbk`、`.embl`、`.dna`（SnapGene）、`.gff/.gff3` 并直接调用现有导入流程（复用既有文件大小上限校验，绝不自动导入未知二进制）。
4. **macOS 无障碍与键盘导航增强**：
   - 为顶栏图标按钮、质粒图谱控制条、双链碱基选区条及各弹窗关键操作补充双语 `.accessibilityLabel` / `.accessibilityHint`，改善 VoiceOver 与键盘焦点切换体验。
