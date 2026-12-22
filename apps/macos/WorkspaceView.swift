import AppKit
import SwiftUI

/// Main window: source list, sequence editor and inspector in the standard macOS three-column shell.
/// The toolbar is bridged into the window by `NSHostingView.sceneBridgingOptions` (see main.swift).
@MainActor struct Workspace: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    private var columns: Binding<NavigationSplitViewVisibility> {
        Binding(
            get: { nav.showLeftSidebar ? .all : .detailOnly },
            set: { visibility in
                let shown = visibility != .detailOnly
                if nav.showLeftSidebar != shown { nav.showLeftSidebar = shown }
            }
        )
    }

    var body: some View {
        NavigationSplitView(columnVisibility: columns) {
            WorkspaceSidebar(c: c, nav: nav)
                .disabled(!c.ready)
                .navigationSplitViewColumnWidth(min: 200, ideal: 232, max: 320)
        } detail: {
            VStack(spacing: 0) {
                WorkspaceEditor(c: c, nav: nav, ed: ed, d: d)
                    .disabled(!c.ready)
                Divider()
                WorkspaceStatusBar(c: c)
            }
            .frame(minWidth: 440)
            .toolbar { workspaceToolbar }
            .inspector(isPresented: $nav.showRightInspector) {
                WorkspaceInspector(c: c, nav: nav, ed: ed, d: d)
                    .disabled(!c.ready)
                    .inspectorColumnWidth(min: 280, ideal: 304, max: 400)
                    .toolbar {
                        Spacer()
                        Button {
                            nav.showRightInspector.toggle()
                        } label: {
                            Label(c.t("分析栏", "Inspector"), systemImage: "sidebar.right")
                        }
                        .help(c.t("显示 / 隐藏右侧分析栏 (⌥⌘I)", "Toggle Right Inspector (⌥⌘I)"))
                    }
            }
        }
        .navigationTitle("OpenMolLab")
        .toolbar(removing: .title)
        .sheet(item: c.workspaceSheetBinding, onDismiss: { c.receivePendingCatalogs() }) { sheet in
            WorkspaceSheetRouterView(sheet: sheet, c: c, nav: nav, d: d, m: m)
        }
    }

    // MARK: Toolbar

    /// Four groups by task: build, compare and record, look things up, move data.
    @ToolbarContentBuilder
    private var workspaceToolbar: some ToolbarContent {
        ToolbarItemGroup {
            tool(c.t("工作台", "Studio"), "wrench.and.screwdriver",
                 help: c.t("打开分子生物学设计工作台 (⌘1)", "Open Design Studio (⌘1)")) { c.openSheet(.designStudio) }
            tool(c.t("流水线", "Pipelines"), "point.3.connected.trianglepath.dotted",
                 help: c.t("端到端分子生物学自动流水线 (⌘2)", "End-to-End Automated Pipelines (⌘2)")) { c.openSheet(.pipelines) }
        }
        if #available(macOS 26, *) { ToolbarSpacer(.fixed) }
        ToolbarItemGroup {
            tool(c.t("对比", "Diff"), "arrow.left.arrow.right", needsProject: true,
                 help: c.t("序列对比与差异分析 (⌘3)", "Sequence Diff & Comparison (⌘3)")) { c.openSheet(.diff) }
            tool(c.t("质控", "QC"), "waveform.path.ecg", needsProject: true,
                 help: c.t("实验记录、Sanger / qPCR 与组学质控中心 (⌘4)", "Measurements & QC Center (⌘4)")) { c.openSheet(.measurements) }
            tool(c.t("方案", "Plans"), "checklist", needsProject: true,
                 help: c.t("查看 AI / 流水线持久化实验方案并一键导出分发包 (⌘5)",
                           "View Saved AI / Pipeline Experiment Plans & Multi-Format Exports (⌘5)")) { c.openSheet(.experimentPlans) }
        }
        if #available(macOS 26, *) { ToolbarSpacer(.fixed) }
        ToolbarItemGroup {
            tool(c.t("论文", "Papers"), "doc.text.magnifyingglass",
                 help: c.t("AI 论文助手与论文库 (⌘6)", "AI Paper Assistant and library (⌘6)")) { c.showPaperReader() }
            tool(c.t("工具目录", "Catalog"), "square.grid.2x2",
                 help: c.t("检索本机工具与 ToolUniverse 清单 (⌘7)", "Browse local tools and ToolUniverse catalogs (⌘7)")) { c.openSheet(.toolCatalog) }
        }
        if #available(macOS 26, *) { ToolbarSpacer(.fixed) }
        ToolbarItem {
            Menu {
                dataMenuItems
            } label: {
                Label(c.t("数据", "Data"), systemImage: "cylinder.split.1x2").labelStyle(.titleAndIcon)
            }
            .disabled(!c.ready)
            .help(c.t("备份、项目包、参考库、批量导入与 AI 交接", "Backups, packages, references, batch import and AI handoff"))
        }
        if #available(macOS 26, *) { ToolbarSpacer(.flexible) }
        ToolbarItemGroup {
            Button { c.openSheet(.globalSearch) } label: { Label(c.t("检索", "Search"), systemImage: "magnifyingglass") }
                .disabled(!c.ready)
                .help(c.t("跨项目全局检索 (⌘K)", "Cross-Project Global Search (⌘K)"))
            Button { c.openSheet(.environmentSettings) } label: { Label(c.t("设置", "Settings"), systemImage: "gearshape") }
                .disabled(!c.ready)
                .help(c.t("界面语言、快捷键与本地环境自检 (⌘,)", "Language, Shortcuts & Local Environment Settings (⌘,)"))
        }
    }

    private func tool(_ title: String, _ icon: String, needsProject: Bool = false, help: String,
                      action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(title, systemImage: icon).labelStyle(.titleAndIcon)
        }
        .disabled(!c.ready || (needsProject && nav.pid.isEmpty))
        .help(help)
    }

    @ViewBuilder
    private var dataMenuItems: some View {
        Button(c.t("备份到新目录…", "Backup to New Folder…")) { c.work(c.t("备份", "Backup")) { try await c.archive(restore: false) } }
        Button(c.t("从备份恢复到新目录…", "Restore Backup to New Folder…")) { c.work(c.t("恢复", "Restore")) { try await c.archive(restore: true) } }
        Button(c.t("自动本地热备管理…", "Local Hot Backups…")) { c.openSheet(.hotBackups) }
        Divider()
        Button(c.t("导出序列项目包…", "Export Sequence Package…")) { c.work(c.t("导出项目包", "Export package")) { try await c.exportSequencePackage() } }.disabled(nav.pid.isEmpty)
        Button(c.t("导出项目包（含实验归档和报告）…", "Export Package (with Archives & Reports)…")) { c.work(c.t("导出归档项目包", "Export archive package")) { try await c.exportSequencePackage(includeArchive: true) } }.disabled(nav.pid.isEmpty)
        Button(c.t("导入项目包…", "Import Project Package…")) { c.work(c.t("导入项目包", "Import package")) { try await c.importSequencePackage() } }
        Divider()
        Button(c.t("本地参考库…", "Local Reference Library…")) { c.openSheet(.referenceLibrary) }.disabled(nav.pid.isEmpty)
        Button(c.t("批量导入实验数据（ZIP）…", "Batch Import Lab Data (ZIP)…")) { c.work(c.t("导入实验批次", "Import lab batch")) { try await c.importLaboratoryBatch() } }.disabled(nav.pid.isEmpty)
        Button(c.t("导入 Excel、RDML 或生成转换提示词…", "Import Excel, RDML, or Conversion Brief…")) { c.work(c.t("导入仪器数据", "Import instrument data")) { try await c.chooseInstrumentImport() } }.disabled(nav.pid.isEmpty)
        Button(c.t("隔离插件工作台…", "Isolated Plugin Workbench…")) { c.openSheet(.pluginWorkbench) }.disabled(nav.pid.isEmpty)
        Divider()
        Button(c.t("打开 AI 流程验收结果…", "Review AI Workflow Result…")) { c.work(c.t("验收 AI 流程", "Review AI workflow")) { try await c.reviewAgentWorkflow() } }
        Button(c.t("导出项目上下文给 AI…", "Export Project Context for AI…")) { c.work(c.t("导出项目上下文", "Export project context")) { try c.projectContext() } }.disabled(nav.pid.isEmpty)
        Button(c.t("审核并应用 AI 草稿…", "Review & Apply AI Draft…")) { c.work(c.t("审核 AI 草稿", "Review AI draft")) { try await c.chooseProjectDraft() } }.disabled(nav.pid.isEmpty)
        Button(c.t("审阅并批准 AI 实验设计提案…", "Review & Approve AI Design Proposal…")) { c.openSheet(.proposalReview) }.disabled(nav.pid.isEmpty)
    }
}

// MARK: - Status bar

@MainActor private struct WorkspaceStatusBar: View {
    @ObservedObject var c: Client

    var body: some View {
        HStack(spacing: 7) {
            stateIcon
            if !c.currentJob.isEmpty && c.jobProgress > 0 {
                ProgressView(value: Double(c.jobProgress), total: 100).frame(width: 90).tint(DesignTokens.brandTeal)
                Text("\(c.jobProgress)%").monospacedDigit()
                if !c.jobStage.isEmpty { Text(c.jobStage).lineLimit(1) }
            }
            Text(c.status)
                .foregroundStyle(c.lastError.isEmpty ? Color.secondary : DesignTokens.statusError)
                .lineLimit(1)
                .truncationMode(.tail)
                .textSelection(.enabled)
                .help(c.status)
                .frame(minWidth: 80, maxWidth: .infinity, alignment: .leading)
            if !c.currentJob.isEmpty {
                Button(c.t("取消作业", "Cancel")) {
                    Task {
                        do { _ = try await c.api("/jobs/" + c.currentJob + "/cancel", "POST", [:]) }
                        catch { c.status = error.localizedDescription }
                    }
                }
                .controlSize(.small)
                .fixedSize()
            }
            if !c.lastError.isEmpty {
                Button { c.lastError = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain)
                    .accessibilityLabel(c.t("清除错误提示", "Dismiss error"))
                    .help(c.t("清除错误提示", "Dismiss error"))
            }
            Button(c.t("快捷键 ⌘/", "Shortcuts ⌘/")) { c.openSheet(.shortcuts) }
                .buttonStyle(.plain)
                .fixedSize()
                .help(c.t("键盘快捷键一览", "Keyboard shortcuts"))
        }
        .font(.subheadline)
        .foregroundStyle(.secondary)
        .padding(.horizontal, 16)
        .frame(height: 26)
        .background(DesignTokens.canvasBackground)
    }

    /// Shape, not only colour, tells the states apart.
    @ViewBuilder
    private var stateIcon: some View {
        if !c.lastError.isEmpty {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(DesignTokens.statusError)
                .accessibilityLabel(c.t("出错", "Error"))
        } else if c.busy || !c.ready {
            ProgressView().controlSize(.small).scaleEffect(0.7).frame(width: 14, height: 14)
                .accessibilityLabel(c.t("处理中", "Working"))
        } else {
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(DesignTokens.brandTeal)
                .accessibilityLabel(c.t("就绪", "Ready"))
        }
    }
}
