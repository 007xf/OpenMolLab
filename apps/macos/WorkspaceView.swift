import AppKit
import SwiftUI

@MainActor struct Workspace: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    var body: some View {
        VStack(spacing: 0) {
            WorkspaceHeaderBar(c: c, nav: nav, m: m)
                .background(DesignTokens.chromeBackground)
            Divider().overlay(DesignTokens.borderHairline)
            HSplitView {
                if nav.showLeftSidebar {
                    NavigationPane(c: c, nav: nav)
                        .frame(minWidth: 215, idealWidth: 248, maxWidth: 320, maxHeight: .infinity)
                        .background(DesignTokens.sidebarBackground)
                        .clipped()
                }
                EditorPane(c: c, nav: nav, ed: ed, d: d)
                    .frame(minWidth: 400, idealWidth: 660, maxWidth: .infinity, maxHeight: .infinity)
                    .background(DesignTokens.canvasBackground)
                    .layoutPriority(1)
                    .clipped()
                if nav.showRightInspector {
                    AnalysisPane(c: c, nav: nav, d: d, m: m)
                        .frame(minWidth: 295, idealWidth: 332, maxWidth: 420, maxHeight: .infinity)
                        .background(DesignTokens.inspectorBackground)
                        .clipped()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .disabled(!c.ready)
            Divider().overlay(DesignTokens.borderHairline)
            WorkspaceStatusFooterBar(c: c)
                .background(DesignTokens.chromeBackground)
        }
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .sheet(item: c.workspaceSheetBinding, onDismiss: { c.receivePendingCatalogs() }) { sheet in
            WorkspaceSheetRouterView(sheet: sheet, c: c, nav: nav, d: d, m: m)
        }
    }
}

// MARK: - ①②③ Unified Concept Mockup Top Bar

@MainActor private struct WorkspaceHeaderBar: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var m: MeasurementSessionState

    private var headerTitle: String {
        nav.sid.isEmpty ? "OpenMolLab" : str(nav.sequence, "name")
    }

    private var headerSubtitle: String {
        if nav.sid.isEmpty {
            return c.t("分子生物学自由设计与质控平台", "Molecular Biology Design & QC Platform")
        }
        let projName = str(nav.project, "name")
        let lenStr = SequenceFormatting.formattedLength(num(nav.sequence, "length"))
        if projName.isEmpty {
            return "\(lenStr) \(nav.baseUnit)"
        }
        return "\(projName) · \(lenStr) \(nav.baseUnit)"
    }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            headerRow(showSubtitle: true, foldToolsMenu: false, showSearchPillText: true)
            headerRow(showSubtitle: false, foldToolsMenu: false, showSearchPillText: true)
            headerRow(showSubtitle: false, foldToolsMenu: false, showSearchPillText: false)
            headerRow(showSubtitle: false, foldToolsMenu: true, showSearchPillText: false)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
    }

    private func headerRow(showSubtitle: Bool, foldToolsMenu: Bool, showSearchPillText: Bool) -> some View {
        HStack(spacing: 8) {
            Button {
                nav.showLeftSidebar.toggle()
            } label: {
                Image(systemName: "sidebar.left")
                    .font(.system(size: 13, weight: .semibold))
            }
            .buttonStyle(TealTintedButtonStyle(active: nav.showLeftSidebar, horizontalPadding: 7, verticalPadding: 5))
            .help(c.t("显示 / 隐藏左侧项目栏 (⌥⌘S)", "Toggle Left Sidebar (⌥⌘S)"))
            .fixedSize()

            VStack(alignment: .leading, spacing: 1) {
                Text(headerTitle)
                    .font(.system(size: 13.5, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                if showSubtitle {
                    Text(headerSubtitle)
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
            }
            .frame(minWidth: 110, maxWidth: 250, alignment: .leading)

            Spacer(minLength: 8)

            // ② Tinted pill icon + short-label primary workbench toolbar
            if foldToolsMenu {
                Menu {
                    Button(c.t("设计工作台… (⌘1)", "Design Studio… (⌘1)")) { c.openSheet(.designStudio) }
                    Button(c.t("自动流水线… (⌘2)", "Automated Pipelines… (⌘2)")) { c.openSheet(.pipelines) }
                    Button(c.t("实验方案中心… (⌘5)", "Experiment Plans… (⌘5)")) { c.openSheet(.experimentPlans) }.disabled(nav.pid.isEmpty)
                    Button(c.t("AI 论文助手… (⌘6)", "AI Paper Assistant… (⌘6)")) { c.showPaperReader() }
                    Button(c.t("工具目录… (⌘7)", "Tool Catalog… (⌘7)")) { c.openSheet(.toolCatalog) }
                    Button(c.t("序列对比… (⌘3)", "Sequence Diff… (⌘3)")) { c.openSheet(.diff) }.disabled(nav.pid.isEmpty)
                    Button(c.t("实验记录与质控… (⌘4)", "Measurements & QC… (⌘4)")) { c.openSheet(.measurements) }.disabled(nav.pid.isEmpty)
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "wrench.and.screwdriver").font(.system(size: 11.5, weight: .semibold))
                        Text(c.t("工具", "Tools")).font(.system(size: 12.5, weight: .semibold))
                        Image(systemName: "chevron.down").font(.system(size: 8.5, weight: .bold))
                    }
                    .tealTintedPill(enabled: c.ready, horizontalPadding: 8, verticalPadding: 5)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
            } else {
                HStack(spacing: 5) {
                    toolbarButton(c.t("工作台", "Studio"), icon: "wrench.and.screwdriver", active: c.showDesignStudio) {
                        c.openSheet(.designStudio)
                    }
                    .disabled(!c.ready)
                    .help(c.t("打开分子生物学设计工作台 (⌘1)", "Open Design Studio (⌘1)"))

                    toolbarButton(c.t("流水线", "Pipelines"), icon: "point.3.connected.trianglepath.dotted", active: nav.showPipelines) {
                        c.openSheet(.pipelines)
                    }
                    .disabled(!c.ready)
                    .help(c.t("端到端分子生物学自动流水线 (⌘2)", "End-to-End Automated Pipelines (⌘2)"))

                    toolbarButton(c.t("论文", "Papers"), icon: "doc.text.magnifyingglass", active: nav.showPaperAssistant) {
                        c.showPaperReader()
                    }
                    .disabled(!c.ready)
                    .help(c.t("AI 论文助手与猜想目录 (⌘6)", "AI Paper Assistant and conjectures (⌘6)"))

                    toolbarButton(c.t("工具目录", "Catalog"), icon: "square.grid.2x2", active: nav.showToolCatalog) {
                        c.openSheet(.toolCatalog)
                    }
                    .disabled(!c.ready)
                    .help(c.t("检索本机工具与 ToolUniverse 清单 (⌘7)", "Browse local tools and ToolUniverse catalogs (⌘7)"))

                    toolbarButton(c.t("方案", "Plans"), icon: "checklist", active: nav.showExperimentPlans) {
                        c.openSheet(.experimentPlans)
                    }
                    .disabled(!c.ready || nav.pid.isEmpty)
                    .help(c.t("查看 AI / 流水线持久化实验方案并一键导出分发包 (⌘5)", "View Saved AI / Pipeline Experiment Plans & Multi-Format Exports (⌘5)"))

                    toolbarButton(c.t("对比", "Diff"), icon: "arrow.left.arrow.right", active: nav.showDiff) {
                        c.openSheet(.diff)
                    }
                    .disabled(!c.ready || nav.pid.isEmpty)
                    .help(c.t("序列对比与差异分析 (⌘3)", "Sequence Diff & Comparison (⌘3)"))

                    toolbarButton(c.t("质控", "QC"), icon: "waveform.path.ecg", active: m.showMeasurements) {
                        c.openSheet(.measurements)
                    }
                    .disabled(!c.ready || nav.pid.isEmpty)
                    .help(c.t("实验记录、Sanger / qPCR 与组学质控中心 (⌘4)", "Measurements & QC Center (⌘4)"))

                    dataMenu
                        .disabled(!c.ready)
                        .fixedSize(horizontal: true, vertical: false)
                }
            }

            Spacer(minLength: 6)

            // ③ Spotlight-style Search Pill (⌘K)
            Button {
                c.openSheet(.globalSearch)
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 11.5, weight: .semibold))
                    if showSearchPillText {
                        Text(c.t("检索", "Search"))
                            .font(.system(size: 12, weight: .semibold))
                        Spacer(minLength: 14)
                        Text("⌘K")
                            .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            .padding(.horizontal, 4)
                            .padding(.vertical, 1)
                            .background(
                                c.ready ? DesignTokens.brandTealSelectionStrong : DesignTokens.toolbarPillBackground,
                                in: RoundedRectangle(cornerRadius: 4)
                            )
                    }
                }
                .frame(minWidth: showSearchPillText ? 112 : 16)
            }
            .buttonStyle(TealTintedButtonStyle(active: nav.showGlobalSearch, horizontalPadding: 9, verticalPadding: 4.5))
            .disabled(!c.ready)
            .fixedSize(horizontal: true, vertical: false)
            .help(c.t("跨项目全局检索 (⌘K)", "Cross-Project Global Search (⌘K)"))

            // Settings gear pill (⌘,)
            Button {
                c.openSheet(.environmentSettings)
            } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 13, weight: .semibold))
            }
            .buttonStyle(TealTintedButtonStyle(active: nav.showEnvironmentSettings, horizontalPadding: 7, verticalPadding: 5))
            .disabled(!c.ready)
            .fixedSize()
            .help(c.t("界面语言、快捷键与本地环境自检 (⌘,)", "Language, Shortcuts & Local Environment Settings (⌘,)"))

            if !c.currentJob.isEmpty {
                Button(c.t("取消作业", "Cancel")) {
                    Task {
                        do { _ = try await c.api("/jobs/" + c.currentJob + "/cancel", "POST", [:]) }
                        catch { c.status = error.localizedDescription }
                    }
                }
                .controlSize(.small)
                .fixedSize(horizontal: true, vertical: false)
            }

            Button {
                nav.showRightInspector.toggle()
            } label: {
                Image(systemName: "sidebar.right")
                    .font(.system(size: 13, weight: .semibold))
            }
            .buttonStyle(TealTintedButtonStyle(active: nav.showRightInspector, horizontalPadding: 7, verticalPadding: 5))
            .help(c.t("显示 / 隐藏右侧分析栏 (⌥⌘I)", "Toggle Right Inspector (⌥⌘I)"))
            .fixedSize()
        }
    }

    private func toolbarButton(_ title: String, icon: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 4) {
                Image(systemName: icon).font(.system(size: 11.5, weight: .semibold))
                Text(title).lineLimit(1)
            }
        }
        .buttonStyle(TealTintedButtonStyle(active: active, horizontalPadding: 8, verticalPadding: 5))
        .fixedSize(horizontal: true, vertical: false)
    }

    private var dataMenu: some View {
        Menu {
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
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "cylinder.split.1x2").font(.system(size: 11.5, weight: .semibold))
                Text(c.t("数据", "Data")).font(.system(size: 12.5, weight: .semibold))
                Image(systemName: "chevron.down").font(.system(size: 8.5, weight: .bold))
            }
            .tealTintedPill(enabled: c.ready, horizontalPadding: 8, verticalPadding: 5)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
    }
}

// MARK: - ④⑤ Minimalist Source List Sidebar

@MainActor private struct ViewerExampleButton: View {
    @ObservedObject var c: Client
    let example: ViewerExample

    var body: some View {
        Button {
            c.work(c.t("载入图谱示例", "Load map example")) { try await c.importViewerExample(example) }
        } label: {
            Label(example.title(c.lang), systemImage: example == .dna ? "arrow.left.and.right" : "waveform.path")
                .lineLimit(1)
        }
        .help(example == .dna
              ? c.t("合成示例，展示重叠标注和反向区段。", "Synthetic example with overlapping and reverse annotations.")
              : c.t("只读的合成 mRNA 示例，展示分段标注。", "Read-only synthetic mRNA example with labelled segments."))
    }
}

@MainActor private struct BundledImportMenus: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        Button(c.t("论文 PDF 或猜想包…", "Paper PDF or Conjecture Pack…")) {
            c.showPaperReader()
            if nav.showPaperAssistant { c.paperState.choose() }
        }
        Menu(c.t("示例模板", "Example Templates")) {
            ForEach(ViewerExample.allCases, id: \.self) { example in
                ViewerExampleButton(c: c, example: example)
            }
        }
        Menu(c.t("内置参考转录本", "Built-in Transcripts")) {
            ForEach(Array(nav.catalog.enumerated()), id: \.offset) { _, row in
                Button(str(row, "name") + " · " + str(row, "accession")) {
                    c.work(c.t("导入内置参考", "Import reference")) { try await c.importCatalog(row) }
                }
            }
        }.disabled(nav.catalog.isEmpty)
        Menu(c.t("经典基础载体", "Classic Vectors")) {
            ForEach(Array(nav.presetVectors.enumerated()), id: \.offset) { _, row in
                Button(c.shortVectorLabel(row) + " (\(SequenceFormatting.formattedLength(num(row, "length_bp"))) bp)") {
                    c.work(c.t("导入经典载体", "Import preset vector")) { try await c.importPresetVector(row) }
                }
            }
        }.disabled(nav.presetVectors.isEmpty)
    }
}

@MainActor private struct NavigationPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    // Projects section
                    VStack(alignment: .leading, spacing: 6) {
                        DesignSectionHeader(c.t("项目", "Projects")) {
                            Button {
                                nav.newProjectModalName = ""
                                c.openSheet(.newProject)
                            } label: {
                                HStack(spacing: 3) {
                                    Image(systemName: "plus")
                                        .font(.system(size: 10.5, weight: .bold))
                                    Text(c.t("新建", "New"))
                                        .font(.system(size: 11.5, weight: .semibold))
                                }
                            }
                            .buttonStyle(TealTintedButtonStyle(horizontalPadding: 7, verticalPadding: 3))
                            .disabled(!c.ready)
                            .fixedSize()
                            .help(c.t("新建项目 (⌘N)", "New Project (⌘N)"))
                        }
                        .padding(.horizontal, 6)

                        if nav.projects.isEmpty {
                            Text(c.t("点击右上角「+ 新建」，或直接点左下角「+ 导入」", "Click + New above, or use + Import below"))
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                        } else {
                            VStack(spacing: 2) {
                                ForEach(Array(nav.projects.enumerated()), id: \.offset) { _, p in
                                    let active = str(p, "id") == nav.pid
                                    Button {
                                        c.work(c.t("读取项目", "Open project")) { try await c.selectProject(p) }
                                    } label: {
                                        HStack(spacing: 7) {
                                            Image(systemName: active ? "folder.fill" : "folder")
                                                .font(.system(size: 12))
                                                .foregroundStyle(active ? DesignTokens.brandTeal : Color.secondary)
                                            Text(str(p, "name"))
                                                .font(.system(size: 12.5, weight: active ? .semibold : .regular))
                                                .foregroundStyle(active ? Color.primary : Color.primary.opacity(0.86))
                                                .lineLimit(1)
                                                .truncationMode(.tail)
                                            Spacer(minLength: 4)
                                        }
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 6)
                                        .background(
                                            active ? DesignTokens.brandTealSelection : Color.clear,
                                            in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                        )
                                        .overlay(
                                            RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                                .stroke(active ? DesignTokens.brandTealBorder : Color.clear, lineWidth: 0.7)
                                        )
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                    }

                    Divider().overlay(DesignTokens.borderHairline)

                    // Sequences section
                    VStack(alignment: .leading, spacing: 6) {
                        DesignSectionHeader(c.t("序列", "Sequences"), count: nav.sequences.count)
                            .padding(.horizontal, 6)

                        if nav.sequences.isEmpty {
                            Text(nav.projects.isEmpty
                                 ? c.t("可直接点击左下角「+ 导入」自动建项目并载入序列", "Use + Import below to auto-create a project & load sequences")
                                 : (nav.pid.isEmpty
                                    ? c.t("选择上方项目，或点击左下角「+ 导入」直接载入", "Select a project above, or use + Import below")
                                    : c.t("点击左下角「+ 导入」添加序列", "Use + Import below to add sequences")))
                                .font(.caption)
                                .foregroundStyle(.tertiary)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 4)
                        } else {
                            VStack(spacing: 2) {
                                ForEach(Array(nav.sequences.enumerated()), id: \.offset) { _, row in
                                    let active = str(row, "id") == nav.sid
                                    let isCirc = str(row, "topology") == "circular"
                                    let lenText = SequenceFormatting.formattedLength(num(row, "length"))
                                    Button {
                                        c.work(c.t("打开序列", "Open sequence")) { try await c.selectSequence(row) }
                                    } label: {
                                        HStack(spacing: 7) {
                                            Image(systemName: isCirc ? "circle" : "arrow.left.and.right")
                                                .font(.system(size: isCirc ? 10.5 : 10, weight: .semibold))
                                                .foregroundStyle(active ? DesignTokens.brandTeal : Color.secondary)
                                                .frame(width: 14)
                                            Text(str(row, "name"))
                                                .font(.system(size: 12.5, weight: active ? .semibold : .regular))
                                                .foregroundStyle(active ? Color.primary : Color.primary.opacity(0.86))
                                                .lineLimit(1)
                                                .truncationMode(.tail)
                                            Spacer(minLength: 4)
                                            Text(lenText)
                                                .font(.system(size: 11, design: .monospaced))
                                                .monospacedDigit()
                                                .foregroundStyle(active ? DesignTokens.brandTeal : Color.secondary)
                                        }
                                        .padding(.horizontal, 8)
                                        .padding(.vertical, 6)
                                        .background(
                                            active ? DesignTokens.brandTealSelection : Color.clear,
                                            in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                        )
                                        .overlay(
                                            RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                                .stroke(active ? DesignTokens.brandTealBorder : Color.clear, lineWidth: 0.7)
                                        )
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                        }
                    }
                }
                .padding(10)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            Divider().overlay(DesignTokens.borderHairline)

            // ⑤ Bottom collapsed "+ 导入 ▾" bar (always enabled when c.ready; auto-creates project if needed)
            HStack(spacing: 8) {
                Menu {
                    Menu(c.t("从文件导入… (⌘O)", "Import from File… (⌘O)")) {
                        importFormatButton("FASTA (.fa / .fasta)", tag: "fasta")
                        importFormatButton("GenBank (.gb / .gbk)", tag: "genbank")
                        importFormatButton("EMBL (.embl)", tag: "embl")
                        importFormatButton("SnapGene (.dna)", tag: "snapgene")
                        importFormatButton("GFF3 (.gff3)", tag: "gff3")
                        importFormatButton(c.t("DNA 纯文本 (.txt)", "Raw DNA (.txt)"), tag: "raw")
                    }
                    Button(c.t("粘贴序列文本… (⇧⌘V)", "Paste Sequence Text… (⇧⌘V)")) {
                        if nav.format == "snapgene" { nav.format = "fasta" }
                        c.openSheet(.paste)
                    }
                    Divider()
                    BundledImportMenus(c: c, nav: nav)
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: "plus").font(.system(size: 11.5, weight: .bold))
                        Text(c.t("导入", "Import")).font(.system(size: 12.5, weight: .semibold))
                        Image(systemName: "chevron.down").font(.system(size: 8.5, weight: .bold))
                    }
                    .tealTintedPill(enabled: c.ready, horizontalPadding: 9, verticalPadding: 4.5)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("导入序列文件、粘贴文本或载入内置载体（无项目时自动创建默认项目）", "Import sequence files, pasted text, or preset vectors (auto-creates a project if needed)"))
                Spacer()
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(DesignTokens.chromeBackground.opacity(0.65))
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func importFormatButton(_ label: String, tag: String) -> some View {
        Button(label) {
            nav.format = tag
            c.work(c.t("导入序列", "Import sequence")) { try await c.importFile(tag) }
        }
    }
}

// MARK: - ⑥⑧⑨ Center Canvas (Header + Range Controls + Resizable VSplitView + 5-Group Bottom Bar)

@MainActor private struct EditorPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState

    private var metadataLine: String {
        guard !nav.sid.isEmpty else {
            return c.t(
                "选择左侧项目与序列，或从左下角导入 FASTA / GenBank / EMBL / SnapGene (.dna) / GFF3 / DNA 文本。",
                "Select a project and sequence on the left, or import FASTA / GenBank / EMBL / SnapGene (.dna) / GFF3 / raw DNA."
            )
        }
        let rev = num(nav.sequence, "revision")
        let topoRaw = str(nav.sequence, "topology")
        let topo = topoRaw == "circular" ? c.t("环状", "Circular") : c.t("线性", "Linear")
        let lenStr = SequenceFormatting.formattedLength(num(nav.sequence, "length"))
        var parts = [
            c.t("修订 \(rev)", "Rev \(rev)"),
            topo,
            "\(lenStr) \(nav.baseUnit)",
        ]
        if let gc = SequenceFormatting.gcPercent(of: str(nav.sequence, "sequence")) {
            parts.append(String(format: "GC %.1f%%", gc))
        }
        if nav.isMRNA {
            parts.append(c.t("mRNA（原件只读）", "mRNA (read-only original)"))
        }
        return parts.joined(separator: " · ")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Top sequence title + segmented layout switcher (⑥)
            VStack(alignment: .leading, spacing: 8) {
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(nav.sid.isEmpty ? c.t("打开或导入序列", "Open or Import a Sequence") : str(nav.sequence, "name"))
                            .font(.system(size: 16, weight: .bold))
                            .lineLimit(1)
                            .truncationMode(.tail)
                        Text(metadataLine)
                            .font(.system(size: 11.5))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                    .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)

                    if !nav.sid.isEmpty {
                        Button {
                            ed.findVisible.toggle()
                        } label: {
                            Image(systemName: "magnifyingglass")
                                .font(.system(size: 12.5, weight: .semibold))
                        }
                        .buttonStyle(TealTintedButtonStyle(active: ed.findVisible, horizontalPadding: 7, verticalPadding: 4.5))
                        .fixedSize()
                        .help(c.t("序列内查找 (⌘F)", "Find in Sequence (⌘F)"))

                        viewModePicker
                    }
                }

                if !nav.sid.isEmpty && ed.findVisible {
                    SequenceFindBar(c: c, nav: nav, ed: ed, v: c.viewerState)
                }

                // 0-based half-open range & translation bar
                if !nav.sid.isEmpty {
                    ViewThatFits(in: .horizontal) {
                        HStack(spacing: 8) {
                            Text(c.t("区间", "Range")).font(.caption).foregroundStyle(.secondary)
                            TextField("0", text: $ed.start).textFieldStyle(.roundedBorder).frame(width: 68)
                            Text("–").foregroundStyle(.tertiary)
                            TextField("0", text: $ed.end).textFieldStyle(.roundedBorder).frame(width: 68)
                            Toggle(c.t("反链", "Rev"), isOn: $ed.reverse).toggleStyle(.checkbox).fixedSize()
                            Toggle(c.t("翻译", "Translate"), isOn: $ed.translate).toggleStyle(.checkbox).fixedSize()
                            Button(c.t("查看区间", "Inspect")) {
                                c.work(c.t("读取区间", "Inspect range")) { try await c.inspect() }
                            }
                            .buttonStyle(TealTintedButtonStyle(horizontalPadding: 9, verticalPadding: 4))
                            .fixedSize(horizontal: true, vertical: false)
                            Spacer(minLength: 4)
                            if !ed.metrics.isEmpty {
                                Text(ed.metrics)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.tail)
                                    .help(ed.metrics)
                            }
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 6) {
                                Text(c.t("区间", "Range")).font(.caption).foregroundStyle(.secondary)
                                TextField("0", text: $ed.start).textFieldStyle(.roundedBorder).frame(width: 68)
                                Text("–").foregroundStyle(.tertiary)
                                TextField("0", text: $ed.end).textFieldStyle(.roundedBorder).frame(width: 68)
                                Button(c.t("查看区间", "Inspect")) {
                                    c.work(c.t("读取区间", "Inspect range")) { try await c.inspect() }
                                }
                                .buttonStyle(TealTintedButtonStyle(horizontalPadding: 9, verticalPadding: 4))
                                .fixedSize(horizontal: true, vertical: false)
                                Spacer(minLength: 0)
                            }
                            HStack(spacing: 10) {
                                Toggle(c.t("反链", "Rev"), isOn: $ed.reverse).toggleStyle(.checkbox).fixedSize()
                                Toggle(c.t("翻译", "Translate"), isOn: $ed.translate).toggleStyle(.checkbox).fixedSize()
                                Spacer(minLength: 0)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 14)
            .padding(.top, 12)
            .padding(.bottom, 8)

            // Main center content area
            Group {
                if nav.sid.isEmpty {
                    emptyWorkspaceStarterView
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if ed.sequenceViewMode == "map" {
                    InteractiveSequenceMap(c: c, nav: nav, ed: ed, d: d, v: c.viewerState, fillVerticalSpace: true)
                        .padding(.horizontal, 14)
                        .padding(.bottom, 8)
                } else if ed.sequenceViewMode == "dsdna" {
                    DoubleStrandSequenceView(c: c, nav: nav, ed: ed, v: c.viewerState)
                        .padding(.horizontal, 14)
                        .padding(.bottom, 8)
                } else if ed.sequenceViewMode == "plain" {
                    plainSequenceView
                        .padding(.horizontal, 14)
                        .padding(.bottom, 8)
                } else {
                    // Default Concept Mockup "split" mode: draggable VSplitView!
                    let isCirc = str(nav.sequence, "topology") == "circular"
                    VSplitView {
                        InteractiveSequenceMap(c: c, nav: nav, ed: ed, d: d, v: c.viewerState)
                            .frame(minHeight: isCirc ? 290 : 250, idealHeight: isCirc ? 396 : 330, maxHeight: .infinity)
                            .padding(.horizontal, 14)
                            .padding(.bottom, 6)
                        DoubleStrandSequenceView(c: c, nav: nav, ed: ed, v: c.viewerState)
                            .frame(minHeight: 140, idealHeight: 230, maxHeight: .infinity)
                            .padding(.horizontal, 14)
                            .padding(.top, 6)
                            .padding(.bottom, 8)
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            // Optional collapsible Annotations Drawer toggled via "注释 ▾"
            if !nav.sid.isEmpty && ed.showAnnotationsDrawer {
                Divider().overlay(DesignTokens.borderHairline)
                AnnotationsDrawerView(c: c, nav: nav, ed: ed)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(DesignTokens.cardSubtleBackground.opacity(0.65))
            }

            Divider().overlay(DesignTokens.borderHairline)

            // ⑨ 5-Group Collapsed Bottom Sequence Action Bar
            sequenceActionBar
                .disabled(!c.ready || nav.sid.isEmpty)
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(DesignTokens.chromeBackground.opacity(0.7))
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var quickStartVectors: [Object] {
        let preferredIDs = ["pet28a", "puc19"]
        var picked: [Object] = []
        for id in preferredIDs {
            if let match = nav.presetVectors.first(where: { str($0, "id") == id }) {
                picked.append(match)
            }
        }
        if picked.isEmpty {
            picked = Array(nav.presetVectors.prefix(2))
        }
        return picked
    }

    private func emptyStateImportFormatButton(_ label: String, tag: String) -> some View {
        Button(label) {
            nav.format = tag
            c.work(c.t("导入序列", "Import sequence")) { try await c.importFile(tag) }
        }
    }

    private var emptyWorkspaceStarterView: some View {
        VStack(spacing: 14) {
            Spacer(minLength: 12)
            ReadableEmptyState(
                icon: "circle.hexagongrid",
                title: c.t("工作区准备就绪", "Workspace Ready"),
                message: c.t(
                    "从左侧选择序列，或载入下方的示例查看图谱和标注。",
                    "Select a sequence on the left or open an example to explore its map and annotations."
                ),
                minHeight: 130
            )

            // Primary one-click workspace entry actions
            HStack(spacing: 10) {
                Button {
                    nav.newProjectModalName = ""
                    c.openSheet(.newProject)
                } label: {
                    Label(c.t("新建项目", "New Project"), systemImage: "folder.badge.plus")
                }
                .buttonStyle(DeepTealProminentButtonStyle(verticalPadding: 6.5))
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("新建项目 (⌘N)", "New Project (⌘N)"))

                Menu {
                    Menu(c.t("从文件导入… (⌘O)", "Import from File… (⌘O)")) {
                        emptyStateImportFormatButton("FASTA (.fa / .fasta)", tag: "fasta")
                        emptyStateImportFormatButton("GenBank (.gb / .gbk)", tag: "genbank")
                        emptyStateImportFormatButton("EMBL (.embl)", tag: "embl")
                        emptyStateImportFormatButton("SnapGene (.dna)", tag: "snapgene")
                        emptyStateImportFormatButton("GFF3 (.gff3)", tag: "gff3")
                        emptyStateImportFormatButton(c.t("DNA 纯文本 (.txt)", "Raw DNA (.txt)"), tag: "raw")
                    }
                    Button(c.t("粘贴序列文本… (⇧⌘V)", "Paste Sequence Text… (⇧⌘V)")) {
                        if nav.format == "snapgene" { nav.format = "fasta" }
                        c.openSheet(.paste)
                    }
                    Divider()
                    BundledImportMenus(c: c, nav: nav)
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "plus").font(.system(size: 11.5, weight: .bold))
                        Text(c.t("导入序列", "Import Sequence")).font(.system(size: 12.5, weight: .semibold))
                        Image(systemName: "chevron.down").font(.system(size: 8.5, weight: .bold))
                    }
                    .tealTintedPill(enabled: c.ready, horizontalPadding: 11, verticalPadding: 6.5)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("导入序列文件或粘贴序列（无项目时自动创建默认项目）", "Import a sequence file or paste sequence text (auto-creates a project if needed)"))
            }

            VStack(spacing: 10) {
                Text(c.t("示例模板", "Example Templates")).font(.callout.bold())
                Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 9) {
                    GridRow {
                        Text(c.t("线性示例", "Linear demos"))
                        HStack(spacing: 6) {
                            ForEach(ViewerExample.allCases, id: \.self) { example in
                                ViewerExampleButton(c: c, example: example)
                            }
                        }
                    }
                    if !nav.catalog.isEmpty {
                        GridRow {
                            Text(c.t("参考转录本", "Transcripts"))
                            HStack(spacing: 6) {
                                ForEach(Array(nav.catalog.prefix(3).enumerated()), id: \.offset) { _, row in
                                    let name = str(row, "name")
                                    Button(name.split(separator: " ").last.map(String.init) ?? name) {
                                        c.work(c.t("导入内置参考", "Import reference")) { try await c.importCatalog(row) }
                                    }
                                    .help(name + " · " + str(row, "accession"))
                                }
                            }
                        }
                    }
                    if !quickStartVectors.isEmpty {
                        GridRow {
                            Text(c.t("环状质粒", "Plasmids"))
                            HStack(spacing: 6) {
                                ForEach(Array(quickStartVectors.enumerated()), id: \.offset) { _, vec in
                                    Button {
                                        c.work(c.t("导入经典载体", "Import preset vector")) { try await c.importPresetVector(vec) }
                                    } label: {
                                        Label(c.shortVectorLabel(vec), systemImage: "circle.dashed")
                                    }
                                }
                            }
                        }
                    }
                }
                .font(.callout)
                .foregroundStyle(.secondary)
                .buttonStyle(TealTintedButtonStyle(horizontalPadding: 8, verticalPadding: 5))
                .disabled(!c.ready)
                Text(c.t("线性示例使用合成占位序列，仅供查看标注。", "Linear demos use synthetic placeholders for viewing annotations."))
                    .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
            }
            .padding(.top, 2)

            Spacer(minLength: 16)
        }
        .padding(.horizontal, 16)
    }

    private var plainSequenceView: some View {
        ScrollView {
            Text(ed.display)
                .font(.system(.body, design: .monospaced))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity)
        .background(DesignTokens.canvasBackground, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
        .overlay(RoundedRectangle(cornerRadius: DesignTokens.Radius.sm).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
    }

    private var viewModePicker: some View {
        Picker("", selection: $ed.sequenceViewMode) {
            Text(c.t("分屏", "Split")).tag("split")
            Text(c.t("图谱", "Map")).tag("map")
            Text(c.t("双链", "dsDNA")).tag("dsdna")
            Text(c.t("文本", "Text")).tag("plain")
        }
        .labelsHidden()
        .pickerStyle(.segmented)
        .fixedSize()
    }

    private var sequenceActionBar: some View {
        let barEnabled = c.ready && !nav.sid.isEmpty
        return ViewThatFits(in: .horizontal) {
            sequenceActionBarRow(compact: false, enabled: barEnabled)
            sequenceActionBarRow(compact: true, enabled: barEnabled)
        }
    }

    private func sequenceActionBarRow(compact: Bool, enabled: Bool) -> some View {
        let featCount = (nav.sequence["features"] as? [Object] ?? []).count
        let hPad: CGFloat = compact ? 6.5 : 8.5
        let vPad: CGFloat = 4.5
        let textSize: CGFloat = compact ? 11.5 : 12.0
        return HStack(spacing: compact ? 5 : 7) {
            // 1. Revisions ▾
            Menu {
                ForEach(Array(nav.revisions.enumerated()), id: \.offset) { _, row in
                    Button(c.t("修订 \(num(row, "revision"))", "Rev \(num(row, "revision"))")) {
                        c.work(c.t("读取修订", "Load revision")) { try await c.selectSequence(nav.sequence, rev: num(row, "revision")) }
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "clock.arrow.circlepath").font(.system(size: compact ? 10.5 : 11.5, weight: .semibold))
                    Text(compact ? c.t("历史", "Rev") : c.t("历史版本", "Revisions")).font(.system(size: textSize, weight: .semibold))
                    Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                }
                .tealTintedPill(enabled: enabled, horizontalPadding: hPad, verticalPadding: vPad)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize(horizontal: true, vertical: false)

            // 2. Edit
            Button {
                nav.editName = str(nav.sequence, "name")
                nav.editDNA = str(nav.sequence, "sequence")
                c.openSheet(.edit)
            } label: {
                Text(c.t("编辑", "Edit")).font(.system(size: textSize, weight: .semibold))
            }
            .buttonStyle(TealTintedButtonStyle(horizontalPadding: hPad, verticalPadding: vPad))
            .fixedSize(horizontal: true, vertical: false)

            // 3. Annotations ▾
            Menu {
                Button(c.t("编辑序列特征…", "Edit Features…")) {
                    c.featureEditorState.load(from: nav.sequence)
                    c.openSheet(.featureEditor)
                }.disabled(nav.isMRNA)

                Button(c.t("质粒元件自动注释 (⇧⌘A)", "Auto-Annotate Plasmid (⇧⌘A)")) {
                    c.work(c.t("质粒元件自动注释", "Auto-annotate plasmid")) {
                        let res = try await c.autoAnnotateSequence(apply: true)
                        c.featureEditorState.autoAnnotateSummary = c.t(
                            "匹配 \(num(res, "match_count")) 项，新增 \(num(res, "added_feature_count")) 条注释",
                            "Matched \(num(res, "match_count")), added \(num(res, "added_feature_count")) feature(s)"
                        )
                    }
                }.disabled(nav.isMRNA)

                Divider()

                Button(ed.showAnnotationsDrawer
                       ? c.t("收起注释列表 (\(featCount))", "Hide Annotations (\(featCount))")
                       : c.t("展开注释列表 (\(featCount))", "Show Annotations (\(featCount))")) {
                    ed.showAnnotationsDrawer.toggle()
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "tag").font(.system(size: compact ? 10.5 : 11.5, weight: .semibold))
                    Text(compact ? c.t("注释(\(featCount))", "Tags(\(featCount))") : c.t("注释 (\(featCount))", "Annotate (\(featCount))"))
                        .font(.system(size: textSize, weight: .semibold))
                    Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                }
                .tealTintedPill(enabled: enabled, active: enabled && ed.showAnnotationsDrawer, horizontalPadding: hPad, verticalPadding: vPad)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize(horizontal: true, vertical: false)

            // 4. More ···
            Menu {
                Button(c.t("血缘谱系…", "Construct Lineage…")) {
                    c.work(c.t("读取构建血缘谱系", "Load construct lineage")) {
                        try await c.loadSequenceLineage()
                        c.openSheet(.lineage)
                    }
                }
                Button(c.t("通用测序引物匹配…", "Universal Primers…")) {
                    c.work(c.t("匹配通用测序引物", "Match universal primers")) {
                        try await c.runUniversalPrimerMatch(c.universalPrimerState)
                        c.openSheet(.universalPrimers)
                    }
                }.disabled(nav.isMRNA)
                Divider()
                Button(c.t("恢复为当前修订副本", "Restore This Revision")) {
                    c.work(c.t("恢复旧修订", "Restore revision")) { try await c.restore() }
                }
            } label: {
                Image(systemName: "ellipsis")
                    .font(.system(size: 12, weight: .bold))
                    .tealTintedPill(enabled: enabled, horizontalPadding: compact ? 6.5 : 8, verticalPadding: vPad)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize(horizontal: true, vertical: false)
            .help(c.t("血缘谱系、通用引物与修订恢复", "Lineage, Universal Primers & Restore"))

            Spacer(minLength: 4)

            // 5. Right-aligned Export ▾ (Includes build-20 SnapGene .dna!)
            Menu {
                ForEach(SequenceExportFormat.allCases) { fmt in
                    Button(fmt.label(c.lang)) {
                        c.work(c.t("导出序列", "Export sequence")) {
                            try await c.exportSequence(id: nav.sid, format: fmt)
                        }
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "square.and.arrow.up").font(.system(size: compact ? 10.5 : 11.5, weight: .semibold))
                    Text(c.t("导出", "Export")).font(.system(size: textSize, weight: .semibold))
                    Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                }
                .tealTintedPill(enabled: enabled, horizontalPadding: hPad, verticalPadding: vPad)
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize(horizontal: true, vertical: false)
        }
    }
}

// MARK: - ⑩ Progressive-Disclosure Right Inspector

@MainActor private struct AnalysisPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                // Section 1: Primer Design
                VStack(alignment: .leading, spacing: 9) {
                    DesignSectionHeader(c.t("引物设计", "Primer Design")) {
                        Menu {
                            Menu(d.refRelease.isEmpty
                                 ? c.t("选择 BLAST 参考库", "Select BLAST Reference")
                                 : c.t("BLAST 参考：", "BLAST Ref: ") + (d.refLabel.isEmpty ? c.t("已载入", "Loaded") : d.refLabel)) {
                                Button(c.t("内置参考面板（3 条转录本）", "Built-in Panel (3 Transcripts)")) {
                                    c.work(c.t("准备内置面板", "Prepare built-in panel")) { try await c.prepareReference() }
                                }
                                Button(c.t("索引当前项目全部序列（BLAST）", "Index All Project Sequences (BLAST)")) {
                                    c.work(c.t("索引项目序列", "Index project sequences")) { try await c.indexProjectReference() }
                                }.disabled(nav.pid.isEmpty || nav.sequences.isEmpty)
                            }
                            Divider()
                            Button(c.t("记录实验验证批次…", "Record Validation…")) { c.openSheet(.validation) }.disabled(d.selection.isEmpty)
                            Button(c.t("打开导入的归档报告", "Open Imported Report")) {
                                c.work(c.t("读取导入报告", "Open imported report")) { try await c.openImportedReport() }
                            }.disabled(!d.isArchivedReport)
                        } label: {
                            Image(systemName: "ellipsis")
                                .font(.system(size: 11.5, weight: .bold))
                                .tealTintedPill(enabled: c.ready, horizontalPadding: 7, verticalPadding: 3.5)
                        }
                        .menuStyle(.borderlessButton)
                        .menuIndicator(.hidden)
                        .disabled(!c.ready)
                        .fixedSize()
                    }

                    HStack(spacing: 8) {
                        Text(c.t("预设", "Profile")).font(.callout).foregroundStyle(.secondary).frame(width: 46, alignment: .leading)
                        Picker("", selection: $d.profile) {
                            Text(c.t("常规 PCR", "Standard PCR")).tag("standard-pcr-v1")
                            Text(c.t("qPCR 短扩增子", "qPCR Short Amplicon")).tag("short-qpcr-v1")
                            Text(c.t("克隆扩增", "Cloning PCR")).tag("cloning-pcr-v1")
                            Text(c.t("自定义", "Custom")).tag("custom-v1")
                        }.labelsHidden()
                    }

                    HStack(spacing: 8) {
                        Text(c.t("候选数", "Limit")).font(.callout).foregroundStyle(.secondary).frame(width: 46, alignment: .leading)
                        TextField("5", text: $d.candidateLimit)
                            .textFieldStyle(.roundedBorder)
                            .frame(width: 58)
                        Spacer()
                    }

                    DisclosureGroup(c.t("高级参数", "Advanced Parameters")) {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(spacing: 4) {
                                Text(c.t("产物 bp", "Product bp")).font(.caption)
                                TextField(c.t("最小", "Min"), text: $d.productMin).textFieldStyle(.roundedBorder).frame(width: 54)
                                Text("–").foregroundStyle(.tertiary)
                                TextField(c.t("最大", "Max"), text: $d.productMax).textFieldStyle(.roundedBorder).frame(width: 60)
                            }
                            HStack(spacing: 4) {
                                Text("Tm °C").font(.caption)
                                TextField("57", text: $d.tmMin).textFieldStyle(.roundedBorder).frame(width: 42)
                                TextField("60", text: $d.tmOpt).textFieldStyle(.roundedBorder).frame(width: 42)
                                TextField("63", text: $d.tmMax).textFieldStyle(.roundedBorder).frame(width: 42)
                                Text("ΔTm").font(.caption)
                                TextField("3", text: $d.maxDiffTm).textFieldStyle(.roundedBorder).frame(width: 34)
                            }
                            HStack(spacing: 8) {
                                Toggle(c.t("跨外显子接头", "Exon Junction"), isOn: $d.requireExonJunction).font(.caption)
                                Toggle(c.t("TaqMan 探针", "TaqMan Probe"), isOn: $d.pickInternalProbe).font(.caption)
                            }
                            Picker(c.t("聚合酶 Tm", "Pol Tm"), selection: $d.polymerase) {
                                Text(c.t("标准盐校正", "Standard")).tag("standard")
                                Text("NEB Q5").tag("neb_q5")
                                Text("Phusion HF").tag("phusion_hf")
                                Text("Phusion GC").tag("phusion_gc")
                                Text("Taq").tag("taq")
                                Text("KAPA HiFi").tag("kapa_hifi")
                                Text("PrimeSTAR GXL").tag("primestar_gxl")
                            }
                            HStack(spacing: 6) {
                                Toggle(c.t("避让模板发夹", "Avoid Hairpins"), isOn: $d.avoidTemplateHairpins).font(.caption)
                                Spacer()
                                Button(c.t("扫描发夹", "Scan")) {
                                    c.work(c.t("模板发夹扫描", "Scan template hairpins")) { try await c.scanTemplateHairpinsForMap() }
                                }
                                .buttonStyle(TealTintedButtonStyle(horizontalPadding: 8, verticalPadding: 3.5))
                                .disabled(nav.sid.isEmpty || c.busy)
                            }
                            HStack(spacing: 6) {
                                TextField(c.t("F 5′ 接头（可选）", "F 5′ Tail (optional)"), text: $d.tailForward)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.system(.caption, design: .monospaced))
                                TextField(c.t("R 5′ 接头（可选）", "R 5′ Tail (optional)"), text: $d.tailReverse)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.system(.caption, design: .monospaced))
                            }
                        }
                        .padding(.top, 4)
                    }
                    .font(.callout)

                    Toggle(c.t("使用目标区段", "Use Target Range"), isOn: $d.useTarget)
                        .toggleStyle(.checkbox)
                        .font(.callout)
                        .disabled(nav.sid.isEmpty)

                    // Full-width Deep Teal primary CTA
                    Button {
                        c.work(c.t("Primer3 设计", "Primer3 design")) { try await c.designPrimers() }
                    } label: {
                        Label(c.t("自由设计", "Design Primers"), systemImage: "wand.and.stars")
                            .frame(maxWidth: .infinity)
                    }
                    .buttonStyle(DeepTealProminentButtonStyle(fullWidth: true, verticalPadding: 8))
                    .disabled(nav.sid.isEmpty)
                    .help(c.t("使用 Primer3 设计候选引物对 (⇧⌘D)", "Design primer pairs with Primer3 (⇧⌘D)"))
                }

                Divider().overlay(DesignTokens.borderHairline)

                // Section 2: Candidate Primers (Progressive Disclosure!)
                VStack(alignment: .leading, spacing: 8) {
                    DesignSectionHeader(c.t("候选引物", "Candidate Primers"), count: d.candidates.count)

                    if d.candidates.isEmpty {
                        VStack(spacing: 6) {
                            Image(systemName: "doc.text")
                                .font(.system(size: 22, weight: .light))
                                .foregroundStyle(.tertiary)
                            Text(c.t("尚无候选引物", "No Candidates Yet"))
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(.primary.opacity(0.85))
                            Text(c.t(
                                "点“自由设计”后，候选会列在这里；选中一对即可做热力学、模板模拟与 BLAST。",
                                "Click Design Primers above; pick any candidate to run Thermo, PCR Sim, and BLAST."
                            ))
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.vertical, 20)
                        .padding(.horizontal, 12)
                        .frame(maxWidth: .infinity)
                        .surfaceCard(cornerRadius: DesignTokens.Radius.md, subtle: true)
                    } else {
                        let selRank = num(d.selection, "rank")
                        VStack(spacing: 4) {
                            ForEach(Array(d.candidates.enumerated()), id: \.offset) { _, row in
                                let active = !d.selection.isEmpty && num(row, "rank") == selRank
                                let f = row["forward"] as? Object ?? [:], r = row["reverse"] as? Object ?? [:]
                                let ftm = (f["tm_c"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
                                let rtm = (r["tm_c"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
                                let probeTag = row["probe"] != nil ? c.t(" · +探针", " · +Probe") : ""
                                Button {
                                    c.selectCandidate(row)
                                } label: {
                                    HStack(spacing: 6) {
                                        Text(c.t("#\(num(row, "rank"))", "#\(num(row, "rank"))"))
                                            .font(.system(size: 11.5, weight: .bold, design: .monospaced))
                                            .foregroundStyle(active ? DesignTokens.brandTeal : Color.secondary)
                                        Text("\(num(row, "product_length")) bp")
                                            .font(.system(size: 12, weight: .semibold))
                                        Spacer(minLength: 4)
                                        Text("Tm \(ftm)/\(rtm)°C\(probeTag)")
                                            .font(.system(size: 11, design: .monospaced))
                                            .foregroundStyle(.secondary)
                                    }
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 6)
                                    .background(
                                        active ? DesignTokens.brandTealSelection : DesignTokens.cardBackground,
                                        in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                    )
                                    .overlay(
                                        RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                                            .stroke(active ? DesignTokens.brandTealBorder : DesignTokens.borderHairline, lineWidth: 0.75)
                                    )
                                }
                                .buttonStyle(.plain)
                            }
                        }

                        // Progressive disclosure: only reveal review controls when a candidate is selected!
                        if !d.selection.isEmpty {
                            selectedCandidateReviewSection
                        }
                    }

                    if d.candidates.isEmpty && !d.output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        MainAnalysisSummaryView(c: c, d: d)
                            .surfaceCard(cornerRadius: DesignTokens.Radius.md, subtle: true)
                    }
                }

                Divider().overlay(DesignTokens.borderHairline)

                // Section 3: Reports & Measured QC
                VStack(alignment: .leading, spacing: 8) {
                    DesignSectionHeader(c.t("报告", "Reports"))

                    DisclosureGroup(isExpanded: $d.showReportHistory) {
                        VStack(alignment: .leading, spacing: 6) {
                            if d.reports.isEmpty {
                                Text(c.t("当前项目暂无冻结报告。", "No frozen reports in this project yet."))
                                    .font(.caption)
                                    .foregroundStyle(.tertiary)
                                    .padding(.vertical, 4)
                            } else {
                                VStack(spacing: 3) {
                                    ForEach(Array(d.reports.enumerated()), id: \.offset) { _, row in
                                        let rid = str(row, "report_id")
                                        let active = rid == d.activeReport
                                        Button {
                                            d.activeReport = rid
                                        } label: {
                                            HStack(spacing: 6) {
                                                Image(systemName: num(row, "archived_import") == 1 ? "archivebox" : "doc.text")
                                                    .font(.system(size: 11))
                                                    .foregroundStyle(active ? DesignTokens.brandTeal : Color.secondary)
                                                Text(str(row, "created_at") + (num(row, "archived_import") == 1 ? c.t(" · 导入归档", " · Imported") : ""))
                                                    .font(.caption)
                                                    .lineLimit(1)
                                                    .truncationMode(.tail)
                                                Spacer(minLength: 4)
                                            }
                                            .padding(.horizontal, 7)
                                            .padding(.vertical, 5)
                                            .background(active ? DesignTokens.brandTealSelection : Color.clear, in: RoundedRectangle(cornerRadius: 5))
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                HStack(spacing: 6) {
                                    downloadReportMenu
                                    if d.isArchivedReport {
                                        Button(c.t("打开导入报告", "Open Imported")) {
                                            c.work(c.t("读取导入报告", "Open imported report")) { try await c.openImportedReport() }
                                        }
                                        .buttonStyle(TealTintedButtonStyle(horizontalPadding: 8, verticalPadding: 4))
                                    }
                                    Spacer(minLength: 0)
                                }
                            }
                        }
                        .padding(.top, 4)
                    } label: {
                        HStack {
                            Text(c.t("历史报告", "Report History")).font(.callout.weight(.medium))
                            Spacer()
                            Text("\(d.reports.count)")
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(.tertiary)
                                .monospacedDigit()
                        }
                    }

                    if !d.selection.isEmpty {
                        Toggle(c.t("保存报告附最近 20 条关联归档", "Attach latest 20 linked archives"), isOn: $d.includeMeasurements)
                            .toggleStyle(.checkbox)
                            .font(.caption)
                    }

                    HStack(spacing: 8) {
                        Button(c.t("保存报告", "Save Report")) {
                            c.work(c.t("保存报告", "Save report")) { try await c.report(includeEvidence: d.includeMeasurements) }
                        }
                        .buttonStyle(TealTintedButtonStyle(fullWidth: true, horizontalPadding: 9, verticalPadding: 5))
                        .disabled(d.selection.isEmpty)
                        .help(c.t("冻结并保存当前引物分析报告 (⌘S)", "Freeze and save primer report (⌘S)"))

                        measuredQCMenu
                            .frame(maxWidth: .infinity)
                    }
                }
            }
            .padding(12)
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var selectedCandidateReviewSection: some View {
        let f = d.selection["forward"] as? Object ?? [:]
        let r = d.selection["reverse"] as? Object ?? [:]
        let fs = str(f, "order_sequence").isEmpty ? str(f, "sequence") : str(f, "order_sequence")
        let rs = str(r, "order_sequence").isEmpty ? str(r, "sequence") : str(r, "order_sequence")

        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("F: \(fs)").font(.system(size: 11, design: .monospaced)).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                    Text("R: \(rs)").font(.system(size: 11, design: .monospaced)).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                }
                Spacer(minLength: 4)
                Button(c.t("复制", "Copy")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString("F: \(fs)\nR: \(rs)", forType: .string)
                    c.status = c.t("已复制所选引物对（5'→3'）", "Copied selected primer pair (5'→3')")
                }
                .buttonStyle(TealTintedButtonStyle(horizontalPadding: 8, verticalPadding: 3.5))
                .fixedSize(horizontal: true, vertical: false)
            }
            .padding(8)
            .surfaceCard(cornerRadius: DesignTokens.Radius.sm)

            HStack(spacing: 6) {
                Button(c.t("热力学", "Thermo")) { c.work(c.t("热力学", "Thermodynamics")) { try await c.review("thermo", "/primers/analyze") } }
                    .buttonStyle(TealTintedButtonStyle(fullWidth: true, horizontalPadding: 6, verticalPadding: 4.5))
                Button(c.t("模板模拟", "PCR Sim")) { c.work(c.t("模板模拟", "In-silico PCR")) { try await c.review("pcr", "/pcr/simulate") } }
                    .buttonStyle(TealTintedButtonStyle(fullWidth: true, horizontalPadding: 6, verticalPadding: 4.5))
                Button(c.t("BLAST", "BLAST")) { c.work(c.t("BLAST 特异性", "BLAST specificity")) { try await c.review("specificity", "/primers/specificity") } }
                    .buttonStyle(TealTintedButtonStyle(fullWidth: true, horizontalPadding: 6, verticalPadding: 4.5))
            }

            HStack(spacing: 6) {
                Menu {
                    Button(c.t("内置参考面板（3 条转录本）", "Built-in Panel (3 Transcripts)")) {
                        c.work(c.t("准备内置面板", "Prepare built-in panel")) { try await c.prepareReference() }
                    }
                    Button(c.t("索引当前项目全部序列（BLAST）", "Index All Project Sequences (BLAST)")) {
                        c.work(c.t("索引项目序列", "Index project sequences")) { try await c.indexProjectReference() }
                    }.disabled(nav.pid.isEmpty || nav.sequences.isEmpty)
                } label: {
                    HStack(spacing: 4) {
                        Text(d.refRelease.isEmpty
                             ? c.t("选择 BLAST 参考库", "Select BLAST Ref")
                             : c.t("参考：", "Ref: ") + (d.refLabel.isEmpty ? c.t("已载入", "Loaded") : d.refLabel))
                            .font(.system(size: 12, weight: .semibold))
                            .lineLimit(1)
                            .truncationMode(.tail)
                        Spacer(minLength: 4)
                        Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
                    }
                    .frame(maxWidth: .infinity)
                    .tealTintedPill(enabled: c.ready, horizontalPadding: 8, verticalPadding: 4.5)
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .disabled(!c.ready)

                Button(c.t("实验记录", "Validation")) { c.openSheet(.validation) }
                    .buttonStyle(TealTintedButtonStyle(horizontalPadding: 9, verticalPadding: 4.5))
                    .fixedSize(horizontal: true, vertical: false)
            }

            MainAnalysisSummaryView(c: c, d: d)
                .surfaceCard(cornerRadius: DesignTokens.Radius.md, subtle: true)
        }
    }

    private var downloadReportMenu: some View {
        Menu {
            ForEach(d.isArchivedReport ? ["json", "html", "original"] : ["json", "html", "csv", "fasta"], id: \.self) { f in
                Button(f.uppercased()) {
                    c.work(c.t("保存报告文件", "Save report")) {
                        try await c.save("/reports/" + d.activeReport + "?format=" + f, suggested: f == "original" ? "openmollab-report-original.json" : "openmollab-report." + f)
                    }
                }
            }
        } label: {
            HStack(spacing: 4) {
                Text(c.t("下载报告", "Download")).font(.system(size: 12, weight: .semibold))
                Image(systemName: "chevron.down").font(.system(size: 8, weight: .bold))
            }
            .tealTintedPill(enabled: !d.activeReport.isEmpty, horizontalPadding: 8, verticalPadding: 4)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .disabled(d.activeReport.isEmpty)
    }

    private var measuredQCMenu: some View {
        Menu {
            Button(c.t("qPCR 标准曲线", "qPCR Standard Curve")) {
                if d.curveJSON.isEmpty {
                    d.curveJSON = "{\"levels\":[{\"quantity\":1,\"cq\":[30,30]},{\"quantity\":10,\"cq\":[26.7]},{\"quantity\":100,\"cq\":[23.4]}]}"
                }
                c.openSheet(.curve)
            }
            Button(c.t("Sanger / qPCR 实验与归档… (⌘4)", "Sanger / qPCR Experiments & Archives… (⌘4)")) {
                c.openSheet(.measurements)
            }
            Button(c.t("全质粒长读长核验 (Nanopore)…", "Whole-Plasmid Verify (Nanopore)…")) {
                c.openSheet(.wholePlasmid)
            }.disabled(nav.sid.isEmpty || nav.isMRNA)
        } label: {
            HStack(spacing: 5) {
                Spacer(minLength: 0)
                Text(c.t("实测质控", "Measured QC"))
                    .font(.system(size: 12.5, weight: .semibold))
                Image(systemName: "chevron.down")
                    .font(.system(size: 8.5, weight: .bold))
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity)
            .tealTintedPill(enabled: c.ready, horizontalPadding: 9, verticalPadding: 5)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .disabled(!c.ready)
    }
}

// MARK: - Bottom Status Footer with Breathing Indicator Dot

@MainActor private struct WorkspaceStatusFooterBar: View {
    @ObservedObject var c: Client

    var body: some View {
        HStack(spacing: 8) {
            WorkspaceStatusDot(ready: c.ready, busy: c.busy, hasError: !c.lastError.isEmpty)
            if !c.currentJob.isEmpty && c.jobProgress > 0 {
                ProgressView(value: Double(c.jobProgress), total: 100.0).frame(width: 110)
                Text("\(c.jobProgress)%")
                    .font(.system(.caption2, design: .monospaced).bold())
                    .foregroundStyle(DesignTokens.brandTeal)
                if !c.jobStage.isEmpty {
                    Text(c.jobStage).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
            } else if c.busy {
                ProgressView().controlSize(.small)
            }
            Text(c.status)
                .font(.caption)
                .foregroundStyle(c.lastError.isEmpty ? Color.secondary : DesignTokens.statusError)
                .lineLimit(1)
                .truncationMode(.tail)
                .textSelection(.enabled)
                .frame(minWidth: 140, maxWidth: .infinity, alignment: .leading)
                .layoutPriority(0)
            if !c.lastError.isEmpty {
                Button {
                    c.lastError = ""
                } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }
                .buttonStyle(.plain)
                .help(c.t("清除错误提示", "Dismiss error"))
            }
            ViewThatFits(in: .horizontal) {
                Text(c.t("⌘K 检索 · ⌘1 工作台 · ⌘/ 快捷键", "⌘K Search · ⌘1 Studio · ⌘/ Shortcuts"))
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                Text(c.t("⌘/ 快捷键", "⌘/ Shortcuts"))
                    .font(.caption2)
                    .foregroundStyle(.tertiary)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                EmptyView()
            }
            .layoutPriority(1)
        }
        .frame(minHeight: 18)
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
    }
}

// MARK: - Structured Annotations Drawer & Analysis Summary

@MainActor private struct AnnotationsDrawerView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState

    var body: some View {
        let feats = nav.sequence["features"] as? [Object] ?? []
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t("特征注释（\(feats.count)）", "Annotations (\(feats.count))"))
                    .font(.caption.bold())
                    .foregroundStyle(.secondary)
                Spacer()
                Button {
                    ed.showAnnotationsDrawer = false
                } label: {
                    Image(systemName: "xmark").font(.caption).foregroundStyle(.secondary)
                }
                .buttonStyle(.borderless)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    if feats.isEmpty {
                        Text(c.t("当前序列暂无特征注释（可点击下方“注释 ▾”进行自动注释或手动编辑）。",
                                 "No feature annotations yet (use Annotate below to auto-annotate or edit features)."))
                            .font(.callout).foregroundStyle(.secondary).padding(6)
                    } else {
                        ForEach(Array(feats.prefix(80).enumerated()), id: \.offset) { idx, f in
                            annotationRow(idx: idx, f: f)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(2)
            }
            .frame(height: 112)

            if !ed.details.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                RawJSONDisclosure(c: c, rawText: ed.details)
            }
        }
    }

    private func annotationRow(idx: Int, f: Object) -> some View {
        let fStart = num(f, "start")
        let fEnd = num(f, "end")
        let fType = str(f, "type").isEmpty ? "feature" : str(f, "type")
        let fLabel = str(f, "label").isEmpty ? featureLabel(f) : str(f, "label")
        let strandSign = num(f, "strand") < 0 ? "-" : "+"
        let spanTxt = "[\(fStart)–\(fEnd)) (\(strandSign))"
        let featColor = DesignTokens.featureColor(type: fType, label: fLabel, index: idx)
        let featInk = DesignTokens.featureInkColor(type: fType, label: fLabel, index: idx)
        return Button {
            ed.start = String(fStart)
            ed.end = String(fEnd)
            c.viewerState.mapFocus = .feature(idx)
            c.viewerState.hoveredInfo = c.t("已选特征 \(fLabel) (\(fEnd - fStart) bp)", "Feature \(fLabel) (\(fEnd - fStart) bp)")
        } label: {
            HStack(spacing: 6) {
                Circle().fill(featColor).frame(width: 7, height: 7)
                Text(fType).font(.caption2.bold())
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(featColor.opacity(0.14), in: Capsule())
                    .foregroundStyle(featInk)
                Text(fLabel).font(.callout).lineLimit(1)
                Spacer()
                Text(spanTxt).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 7).padding(.vertical, 4)
            .background(DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 5))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(DesignTokens.borderHairline, lineWidth: 0.6))
        }
        .buttonStyle(.plain)
    }
}

@MainActor private struct MainAnalysisSummaryView: View {
    @ObservedObject var c: Client
    @ObservedObject var d: PrimerDesignState

    private func fmt(_ val: Any?, _ f: String = "%.1f") -> String {
        (val as? Double).map { String(format: f, $0) } ?? "—"
    }

    var body: some View {
        let isEmptyState = d.selection.isEmpty && d.reviewResults.isEmpty && d.output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        VStack(alignment: .leading, spacing: 6) {
            if !isEmptyState {
                VStack(alignment: .leading, spacing: 7) {
                    if !d.selection.isEmpty {
                        selectedPairCard
                    }
                    if let th = d.reviewResults["thermo"] {
                        thermoReviewCard(th)
                    }
                    if let pcr = d.reviewResults["pcr"] {
                        pcrReviewCard(pcr)
                    }
                    if let sp = d.reviewResults["specificity"] {
                        specificityReviewCard(sp)
                    }
                    if d.selection.isEmpty && d.reviewResults.isEmpty && !d.output.isEmpty {
                        parsedGenericOutputCard
                    }
                }
                .padding(8)
            }

            if !isEmptyState && !d.output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                RawJSONDisclosure(c: c, rawText: d.output)
                    .padding(.horizontal, 8)
                    .padding(.bottom, 6)
            }
        }
    }

    private var selectedPairCard: some View {
        let f = d.selection["forward"] as? Object ?? [:]
        let r = d.selection["reverse"] as? Object ?? [:]
        let prodLen = num(d.selection, "product_length")
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(c.t("候选 #\(num(d.selection, "rank"))", "Pair #\(num(d.selection, "rank"))"))
                    .font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
                Spacer()
                Text("\(prodLen) bp").font(.callout.bold()).monospacedDigit()
            }
            Text("F: Tm \(fmt(f["tm_c"]))°C · GC \(fmt(f["gc_percent"], "%.0f"))%  |  R: Tm \(fmt(r["tm_c"]))°C · GC \(fmt(r["gc_percent"], "%.0f"))%")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(7)
        .surfaceCard(cornerRadius: 6)
    }

    private func thermoReviewCard(_ th: Object) -> some View {
        let oligos = th["oligos"] as? Object ?? [:]
        let f = oligos["forward"] as? Object ?? [:]
        let r = oligos["reverse"] as? Object ?? [:]
        let fHp = fmt((f["hairpin"] as? Object)?["delta_g_kcal_mol"])
        let rHp = fmt((r["hairpin"] as? Object)?["delta_g_kcal_mol"])
        let het = fmt((th["heterodimer"] as? Object)?["delta_g_kcal_mol"])
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("热力学检查结果", "Thermodynamics Results"), systemImage: "thermometer.medium")
                .font(.caption.bold()).foregroundStyle(DesignTokens.statusInfo)
            Text(c.t("F 发夹 \(fHp) · R 发夹 \(rHp) · 异二聚体 \(het) kcal/mol",
                     "F hairpin \(fHp) · R hairpin \(rHp) · Heterodimer \(het) kcal/mol"))
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(7).frame(maxWidth: .infinity, alignment: .leading)
        .background(DesignTokens.statusInfo.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
    }

    private func pcrReviewCard(_ pcr: Object) -> some View {
        let prods = pcr["products"] as? [Object] ?? []
        let total = d.reviewProductTotals["pcr"] ?? prods.count
        let sizes = prods.prefix(4).map { item -> String in
            guard let size = (item["length"] as? Int) ?? (item["length_bp"] as? Int) else { return "—" }
            return "\(size) bp"
        }.joined(separator: ", ")
        let tone = total == 1 ? DesignTokens.statusPass : DesignTokens.statusWarn
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("模板 PCR 模拟：共 \(total) 条扩增产物", "In-Silico PCR: \(total) Amplicon(s)"), systemImage: "waveform.path")
                .font(.caption.bold()).foregroundStyle(tone)
            Text(sizes.isEmpty ? c.t("未检出预期产物", "No products detected") : c.t("扩增子大小：", "Sizes: ") + sizes)
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(7).frame(maxWidth: .infinity, alignment: .leading)
        .background(tone.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
    }

    private func specificityReviewCard(_ sp: Object) -> some View {
        let total = d.reviewProductTotals["specificity"].map { String($0) } ?? "—"
        let statusStr = str(sp, "status").isEmpty ? c.t("已完成", "Done") : str(sp, "status")
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("BLAST 特异性检查：\(statusStr)", "BLAST Specificity: \(statusStr)"), systemImage: "scope")
                .font(.caption.bold()).foregroundStyle(DesignTokens.brandTeal)
            Text(c.t("潜在扩增产物：\(total)", "Potential amplicons: \(total)"))
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(7).frame(maxWidth: .infinity, alignment: .leading)
        .background(DesignTokens.brandTealSelection, in: RoundedRectangle(cornerRadius: 6))
    }

    @ViewBuilder private var parsedGenericOutputCard: some View {
        if let data = d.output.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? Object {
            if let eff = obj["efficiency_percent"] as? Double {
                VStack(alignment: .leading, spacing: 3) {
                    Text(c.t("qPCR 标准曲线结果", "qPCR Standard Curve")).font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
                    let slope = fmt(obj["slope"], "%.3f")
                    let rSquared = fmt(obj["r_squared"], "%.4f")
                    Text(c.t("效率 \(fmt(eff))% · 斜率 \(slope) · R² \(rSquared)",
                             "Efficiency \(fmt(eff))% · Slope \(slope) · R² \(rSquared)"))
                        .font(.callout)
                }
                .padding(7).frame(maxWidth: .infinity, alignment: .leading)
                .background(DesignTokens.brandTealSelection, in: RoundedRectangle(cornerRadius: 6))
            } else {
                Text(c.t("分析结果已更新，可展开下方开发者 JSON 查看完整字段。", "Analysis updated. Expand Raw JSON below to inspect fields."))
                    .font(.callout).foregroundStyle(.secondary)
            }
        } else {
            Text(d.output).font(.callout).textSelection(.enabled)
        }
    }
}
