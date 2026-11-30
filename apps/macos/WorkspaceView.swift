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
            Divider()
            HSplitView {
                if nav.showLeftSidebar {
                    NavigationPane(c: c, nav: nav)
                        .frame(minWidth: 215, idealWidth: 248, maxWidth: 320, maxHeight: .infinity)
                        .clipped()
                }
                EditorPane(c: c, nav: nav, ed: ed, d: d)
                    .frame(minWidth: 380, idealWidth: 640, maxWidth: .infinity, maxHeight: .infinity)
                    .layoutPriority(1)
                    .clipped()
                if nav.showRightInspector {
                    AnalysisPane(c: c, nav: nav, d: d, m: m)
                        .frame(minWidth: 295, idealWidth: 336, maxWidth: 420, maxHeight: .infinity)
                        .clipped()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .disabled(!c.ready)
            Divider()
            HStack(spacing: 8) {
                if !c.currentJob.isEmpty && c.jobProgress > 0 {
                    ProgressView(value: Double(c.jobProgress), total: 100.0).frame(width: 110)
                    Text("\(c.jobProgress)%").font(.system(.caption2, design: .monospaced).bold()).foregroundStyle(.blue)
                    if !c.jobStage.isEmpty {
                        Text(c.jobStage).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                } else if c.busy {
                    ProgressView().controlSize(.small)
                }
                Text(c.status)
                    .font(.caption)
                    .foregroundStyle(c.lastError.isEmpty ? Color.primary : Color.red)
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
                    Text(c.t("⌘K 检索 · ⌘1 工作台 · ⌘, 设置 · ⌘/ 快捷键", "⌘K Search · ⌘1 Studio · ⌘, Settings · ⌘/ Shortcuts"))
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    Text(c.t("⌘, 设置 · ⌘/ 快捷键", "⌘, Settings · ⌘/ Shortcuts"))
                        .font(.caption2)
                        .foregroundStyle(.tertiary)
                        .lineLimit(1)
                        .fixedSize(horizontal: true, vertical: false)
                    EmptyView()
                }
                .layoutPriority(1)
            }
            .frame(minHeight: 18)
            .padding(.horizontal, 12).padding(.vertical, 7)
        }
        .sheet(isPresented: $nav.showNewProject) {
            VStack(alignment: .leading, spacing: 12) {
                Text(c.t("新建项目", "New Project")).font(.title3.bold())
                TextField(c.t("输入项目名称", "Enter project name"), text: $nav.newProjectModalName)
                    .onSubmit {
                        let name = nav.newProjectModalName.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !name.isEmpty else { return }
                        nav.showNewProject = false
                        nav.newProjectModalName = ""
                        c.work(c.t("新建项目", "Create project")) { try await c.newProject(name) }
                    }
                HStack {
                    Button(c.t("取消", "Cancel")) { nav.showNewProject = false }
                        .keyboardShortcut(.cancelAction)
                    Spacer()
                    Button(c.t("创建", "Create")) {
                        let name = nav.newProjectModalName.trimmingCharacters(in: .whitespacesAndNewlines)
                        nav.showNewProject = false
                        nav.newProjectModalName = ""
                        c.work(c.t("新建项目", "Create project")) { try await c.newProject(name) }
                    }
                    .buttonStyle(.borderedProminent)
                    .keyboardShortcut(.defaultAction)
                    .disabled(nav.newProjectModalName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }.padding(16).frame(width: 380)
        }
        .sheet(isPresented: $nav.showPaste) { VStack(alignment: .leading, spacing: 10) {
            Text(c.t("粘贴序列", "Paste Sequence")).font(.title3.bold())
            TextEditor(text: $nav.pasted).font(.system(.body, design: .monospaced)).frame(width: 520, height: 220)
            HStack {
                Button(c.t("取消", "Cancel")) { nav.showPaste = false }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("导入", "Import")) {
                    let value = nav.pasted; nav.showPaste = false; c.work(c.t("导入序列", "Import sequence")) { try await c.importText(value, nav.format) }
                }.buttonStyle(.borderedProminent)
            }
        }.padding() }
        .sheet(isPresented: $nav.showEdit) { VStack(alignment: .leading, spacing: 10) {
            Text(c.t("保存为新修订", "Save as New Revision")).font(.title3.bold())
            TextField(c.t("名称", "Name"), text: $nav.editName)
            if nav.isMRNA { Text(c.t("mRNA 原始碱基与注释为只读。", "Original mRNA bases and annotations are read-only.")).font(.callout) }
            else { TextEditor(text: $nav.editDNA).font(.system(.body, design: .monospaced)).frame(width: 520, height: 220) }
            HStack {
                Button(c.t("取消", "Cancel")) { nav.showEdit = false }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("保存", "Save")) {
                    nav.showEdit = false; c.work(c.t("保存新修订", "Save revision")) { try await c.edit(nav.editName, nav.editDNA) }
                }.buttonStyle(.borderedProminent)
            }
        }.padding() }
        .sheet(isPresented: $m.showMeasurements) { MeasurementsView(c: c, nav: nav, d: d, m: m) }
        .sheet(isPresented: $c.showReferenceLibrary) { ReferenceLibraryView(c: c, state: c.referenceState) }
        .sheet(isPresented: $c.showPluginWorkbench) { PluginWorkbenchView(c: c, state: c.pluginState) }
        .sheet(isPresented: $c.showDesignStudio) { DesignStudioView(c: c, s: c.studioState) }
        .sheet(isPresented: $c.showExcelWizard) { ExcelMappingWizardView(c: c, w: c.wizardState) }
        .sheet(isPresented: $c.showRDMLWizard) { RDMLMappingWizardView(c: c, w: c.wizardState) }
        .sheet(isPresented: $nav.showFeatureEditor) { FeatureEditorView(c: c, nav: nav, f: c.featureEditorState) }
        .sheet(isPresented: $nav.showLineage) { ConstructLineageView(c: c, nav: nav) }
        .sheet(isPresented: $nav.showDiff) { SequenceDiffView(c: c, nav: nav, diff: c.diffState) }
        .sheet(isPresented: $nav.showGlobalSearch) { GlobalSearchView(c: c, nav: nav, s: c.globalSearchState) }
        .sheet(isPresented: $nav.showProposalReview) { AIDesignProposalView(c: c, nav: nav, p: c.proposalState) }
        .sheet(isPresented: $nav.showUniversalPrimers) { UniversalPrimerMatchSheet(c: c, nav: nav, s: c.universalPrimerState) }
        .sheet(isPresented: $nav.showHotBackups) { HotBackupSheet(c: c, nav: nav, m8: c.m8State) }
        .sheet(isPresented: $nav.showPipelines) { PipelinesSheetView(c: c, nav: nav, st: c.pipelinesState) }
        .sheet(isPresented: $nav.showExperimentPlans) { ExperimentPlansSheetView(c: c, nav: nav, s: c.plansState) }
        .sheet(isPresented: $nav.showEnvironmentSettings) { EnvironmentSettingsSheetView(c: c, nav: nav, s: c.envState, locale: AppLocale.shared) }
        .sheet(isPresented: $nav.showShortcuts) { KeyboardShortcutsSheetView(c: c, nav: nav) }
        .sheet(isPresented: $m.showWholePlasmid) { WholePlasmidVerifySheet(c: c, nav: nav, d: d, m: m, wp: c.wholePlasmidState) }
        .sheet(isPresented: $d.showCurve) { VStack(alignment: .leading, spacing: 10) {
            Text(c.t("qPCR 质控：粘贴已测浓度 / Cq 数据（JSON）", "qPCR QC: Paste Measured Quantity / Cq Data (JSON)")).font(.title3.bold())
            TextEditor(text: $d.curveJSON).font(.system(.body, design: .monospaced)).frame(width: 550, height: 200)
            HStack {
                Button(c.t("取消", "Cancel")) { d.showCurve = false }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("计算", "Compute")) {
                    d.showCurve = false; c.work(c.t("计算标准曲线", "Standard curve")) { try await c.curve(d.curveJSON) }
                }.buttonStyle(.borderedProminent)
            }
        }.padding() }
        .sheet(isPresented: $d.showValidation) { VStack(alignment: .leading, spacing: 10) {
            Text(c.t("保存已有实验复核", "Record Experimental Validation")).font(.title3.bold())
            TextField(c.t("批次", "Batch"), text: $d.vBatch)
            TextField(c.t("方法", "Method"), text: $d.vMethod)
            TextField(c.t("日期 YYYY-MM-DD", "Date YYYY-MM-DD"), text: $d.vDate)
            Picker(c.t("结论", "Status"), selection: $d.vState) {
                Text(c.t("未验证", "Untested")).tag("untested")
                Text(c.t("通过", "Passed")).tag("passed")
                Text(c.t("未通过", "Failed")).tag("failed")
                Text(c.t("待复核", "Review")).tag("review")
            }
            TextField(c.t("备注", "Notes"), text: $d.vNotes)
            HStack {
                Button(c.t("取消", "Cancel")) { d.showValidation = false }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("保存", "Save")) {
                    d.showValidation = false; c.work(c.t("保存批次", "Save validation")) { try await c.validation(d.vBatch, d.vMethod, d.vDate, d.vState, d.vNotes) }
                }.buttonStyle(.borderedProminent)
            }
        }.padding().frame(width: 460) }
    }
}

@MainActor private struct WorkspaceHeaderBar: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var m: MeasurementSessionState

    var body: some View {
        ViewThatFits(in: .horizontal) {
            headerRow(showSubtitle: true, compactLabels: false, foldToolsMenu: false)
            headerRow(showSubtitle: false, compactLabels: false, foldToolsMenu: false)
            headerRow(showSubtitle: false, compactLabels: true, foldToolsMenu: false)
            headerRow(showSubtitle: false, compactLabels: true, foldToolsMenu: true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    private func headerRow(showSubtitle: Bool, compactLabels: Bool, foldToolsMenu: Bool) -> some View {
        HStack(spacing: 8) {
            Button {
                nav.showLeftSidebar.toggle()
            } label: {
                Image(systemName: "sidebar.left")
                    .foregroundStyle(nav.showLeftSidebar ? Color.accentColor : Color.secondary)
            }
            .buttonStyle(.borderless)
            .help(c.t("显示 / 隐藏左侧项目栏 (⌥⌘S)", "Toggle Left Sidebar (⌥⌘S)"))
            .fixedSize()

            Text("OpenMolLab")
                .font(.title3.bold())
                .lineLimit(1)
                .fixedSize(horizontal: true, vertical: false)

            if showSubtitle {
                Text(c.t("分子生物学自由设计与质控平台", "Molecular Biology Design & QC Platform"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
            }

            Spacer(minLength: 10)

            Button {
                c.presentSheet { nav.showGlobalSearch = true }
            } label: {
                if foldToolsMenu {
                    Image(systemName: "magnifyingglass")
                } else {
                    Label(compactLabels ? c.t("检索", "Search") : c.t("全局检索", "Search"), systemImage: "magnifyingglass")
                }
            }
            .disabled(!c.ready)
            .fixedSize(horizontal: true, vertical: false)
            .help(c.t("跨项目全局检索 (⌘K)", "Cross-Project Global Search (⌘K)"))

            if foldToolsMenu {
                Menu {
                    Button(c.t("设计工作台… (⌘1)", "Design Studio… (⌘1)")) { c.presentSheet { c.showDesignStudio = true } }
                    Button(c.t("自动流水线… (⌘2)", "Automated Pipelines… (⌘2)")) { c.presentSheet { nav.showPipelines = true } }
                    Button(c.t("序列对比… (⌘3)", "Sequence Diff… (⌘3)")) { c.presentSheet { nav.showDiff = true } }.disabled(nav.pid.isEmpty)
                    Button(c.t("实验记录与质控… (⌘4)", "Measurements & QC… (⌘4)")) { c.presentSheet { m.showMeasurements = true } }.disabled(nav.pid.isEmpty)
                    Button(c.t("实验方案中心… (⌘5)", "Experiment Plans… (⌘5)")) { c.presentSheet { nav.showExperimentPlans = true } }.disabled(nav.pid.isEmpty)
                } label: {
                    Label(c.t("工具", "Tools"), systemImage: "wrench.and.screwdriver")
                }
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
            } else {
                Button(compactLabels ? c.t("方案", "Plans") : c.t("实验方案", "Plans")) {
                    c.presentSheet { nav.showExperimentPlans = true }
                }
                .disabled(!c.ready || nav.pid.isEmpty)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("查看 AI / 流水线持久化实验方案并一键导出分发包 (⌘5)", "View Saved AI / Pipeline Experiment Plans & Multi-Format Exports (⌘5)"))

                Button(compactLabels ? c.t("对比", "Diff") : c.t("序列对比", "Seq Diff")) {
                    c.presentSheet { nav.showDiff = true }
                }
                .disabled(!c.ready || nav.pid.isEmpty)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("序列对比与差异分析 (⌘3)", "Sequence Diff & Comparison (⌘3)"))

                Button(compactLabels ? c.t("流水线", "Pipelines") : c.t("自动流水线", "Pipelines")) {
                    c.presentSheet { nav.showPipelines = true }
                }
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("端到端分子生物学自动流水线 (⌘2)", "End-to-End Automated Pipelines (⌘2)"))

                Button(compactLabels ? c.t("工作台", "Studio") : c.t("设计工作台", "Design Studio")) {
                    c.presentSheet { c.showDesignStudio = true }
                }
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("打开分子生物学设计工作台 (⌘1)", "Open Design Studio (⌘1)"))
            }

            dataMenu
                .disabled(!c.ready)
                .fixedSize(horizontal: true, vertical: false)

            Button {
                c.presentSheet { nav.showEnvironmentSettings = true }
            } label: {
                if foldToolsMenu {
                    Image(systemName: "gearshape")
                } else {
                    Label(c.t("设置", "Settings"), systemImage: "gearshape")
                }
            }
            .disabled(!c.ready)
            .fixedSize(horizontal: true, vertical: false)
            .help(c.t("界面语言、快捷键与本地环境自检 (⌘,)", "Language, Shortcuts & Local Environment Settings (⌘,)"))

            if !c.currentJob.isEmpty {
                Button(c.t("取消作业", "Cancel")) {
                    Task {
                        do { _ = try await c.api("/jobs/" + c.currentJob + "/cancel", "POST", [:]) }
                        catch { c.status = error.localizedDescription }
                    }
                }
                .fixedSize(horizontal: true, vertical: false)
            }

            Button {
                nav.showRightInspector.toggle()
            } label: {
                Image(systemName: "sidebar.right")
                    .foregroundStyle(nav.showRightInspector ? Color.accentColor : Color.secondary)
            }
            .buttonStyle(.borderless)
            .help(c.t("显示 / 隐藏右侧分析栏 (⌥⌘I)", "Toggle Right Inspector (⌥⌘I)"))
            .fixedSize()
        }
    }

    private var dataMenu: some View {
        Menu(c.t("数据", "Data")) {
            Button(c.t("备份到新目录…", "Backup to New Folder…")) { c.work(c.t("备份", "Backup")) { try await c.archive(restore: false) } }
            Button(c.t("从备份恢复到新目录…", "Restore Backup to New Folder…")) { c.work(c.t("恢复", "Restore")) { try await c.archive(restore: true) } }
            Button(c.t("自动本地热备管理…", "Local Hot Backups…")) { c.presentSheet { nav.showHotBackups = true } }
            Divider()
            Button(c.t("导出序列项目包…", "Export Sequence Package…")) { c.work(c.t("导出项目包", "Export package")) { try await c.exportSequencePackage() } }.disabled(nav.pid.isEmpty)
            Button(c.t("导出项目包（含实验归档和报告）…", "Export Package (with Archives & Reports)…")) { c.work(c.t("导出归档项目包", "Export archive package")) { try await c.exportSequencePackage(includeArchive: true) } }.disabled(nav.pid.isEmpty)
            Button(c.t("导入项目包…", "Import Project Package…")) { c.work(c.t("导入项目包", "Import package")) { try await c.importSequencePackage() } }
            Divider()
            Button(c.t("本地参考库…", "Local Reference Library…")) { c.presentSheet { c.showReferenceLibrary = true } }.disabled(nav.pid.isEmpty)
            Button(c.t("批量导入实验数据（ZIP）…", "Batch Import Lab Data (ZIP)…")) { c.work(c.t("导入实验批次", "Import lab batch")) { try await c.importLaboratoryBatch() } }.disabled(nav.pid.isEmpty)
            Button(c.t("导入 Excel、RDML 或生成转换提示词…", "Import Excel, RDML, or Conversion Brief…")) { c.work(c.t("导入仪器数据", "Import instrument data")) { try await c.chooseInstrumentImport() } }.disabled(nav.pid.isEmpty)
            Button(c.t("隔离插件工作台…", "Isolated Plugin Workbench…")) { c.presentSheet { c.showPluginWorkbench = true } }.disabled(nav.pid.isEmpty)
            Divider()
            Button(c.t("打开 AI 流程验收结果…", "Review AI Workflow Result…")) { c.work(c.t("验收 AI 流程", "Review AI workflow")) { try await c.reviewAgentWorkflow() } }
            Button(c.t("导出项目上下文给 AI…", "Export Project Context for AI…")) { c.work(c.t("导出项目上下文", "Export project context")) { try c.projectContext() } }.disabled(nav.pid.isEmpty)
            Button(c.t("审核并应用 AI 草稿…", "Review & Apply AI Draft…")) { c.work(c.t("审核 AI 草稿", "Review AI draft")) { try await c.chooseProjectDraft() } }.disabled(nav.pid.isEmpty)
            Button(c.t("审阅并批准 AI 实验设计提案…", "Review & Approve AI Design Proposal…")) { c.presentSheet { nav.showProposalReview = true } }.disabled(nav.pid.isEmpty)
        }
    }
}

@MainActor private struct NavigationPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(c.t("项目", "Projects")).font(.headline)
            HStack(spacing: 6) {
                TextField(c.t("项目名称", "Project name"), text: $nav.projectName)
                    .onSubmit {
                        guard !nav.projectName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
                        c.work(c.t("新建项目", "Create project")) { try await c.newProject(nav.projectName); nav.projectName = "" }
                    }
                Button(c.t("新建", "New")) {
                    c.work(c.t("新建项目", "Create project")) { try await c.newProject(nav.projectName); nav.projectName = "" }
                }.fixedSize(horizontal: true, vertical: false)
            }
            paneList(nav.projects, isSelected: { str($0, "id") == nav.pid }, label: { str($0, "name") }) { p in
                c.work(c.t("读取项目", "Open project")) { try await c.selectProject(p) }
            }
            Text(c.t("序列", "Sequences")).font(.headline)
            paneList(nav.sequences, isSelected: { str($0, "id") == nav.sid }, label: { str($0, "name") }) { row in
                c.work(c.t("打开序列", "Open sequence")) { try await c.selectSequence(row) }
            }
            Picker(c.t("格式", "Format"), selection: $nav.format) {
                Text("FASTA").tag("fasta")
                Text("GenBank").tag("genbank")
                Text("EMBL").tag("embl")
                Text("SnapGene (.dna)").tag("snapgene")
                Text("GFF3").tag("gff3")
                Text(c.t("DNA 文本", "Raw DNA")).tag("raw")
            }
            HStack(spacing: 6) {
                Button(c.t("从文件导入", "Import File")) {
                    c.work(c.t("导入序列", "Import sequence")) { try await c.importFile(nav.format) }
                }
                .frame(maxWidth: .infinity)
                .help(c.t("从本地文件导入序列 (⌘O)", "Import sequence from file (⌘O)"))
                Button(c.t("粘贴", "Paste")) { nav.showPaste = true }
                    .disabled(nav.format == "snapgene")
                    .fixedSize(horizontal: true, vertical: false)
                    .help(c.t("粘贴序列文本 (⇧⌘V)", "Paste sequence text (⇧⌘V)"))
            }.disabled(nav.pid.isEmpty)
            Menu(c.t("内置参考转录本", "Built-in Transcripts")) {
                ForEach(Array(nav.catalog.enumerated()), id: \.offset) { _, row in
                    Button(str(row, "name") + " · " + str(row, "accession")) {
                        c.work(c.t("导入内置参考", "Import reference")) { try await c.importCatalog(row) }
                    }
                }
            }.disabled(nav.pid.isEmpty || nav.catalog.isEmpty)
            Menu(c.t("经典基础载体", "Classic Vectors")) {
                ForEach(Array(nav.presetVectors.enumerated()), id: \.offset) { _, row in
                    Button(str(row, "name") + " (\(num(row, "length_bp")) bp)") {
                        c.work(c.t("导入经典载体", "Import preset vector")) { try await c.importPresetVector(row) }
                    }
                }
            }.disabled(nav.pid.isEmpty || nav.presetVectors.isEmpty)
        }
        .padding(12)
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

@MainActor private struct EditorPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(nav.sid.isEmpty ? c.t("打开序列", "Open a Sequence") : str(nav.sequence, "name"))
                    .font(.headline)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
                if !nav.sid.isEmpty {
                    Button {
                        ed.findVisible.toggle()
                    } label: {
                        Label(c.t("查找", "Find"), systemImage: "magnifyingglass")
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    .help(c.t("序列内查找 (⌘F)", "Find in Sequence (⌘F)"))
                }
            }
            Text(nav.sid.isEmpty
                 ? c.t("选择左侧项目与序列，或导入 FASTA / GenBank / EMBL / SnapGene (.dna) / GFF3 / DNA 文本。支持质粒一键自动注释、双酶切克隆、蛋白性质与虚拟 SDS-PAGE 电泳。",
                       "Select a project and sequence on the left, or import FASTA / GenBank / EMBL / SnapGene (.dna) / GFF3 / raw DNA. Supports plasmid auto-annotation, restriction cloning, protein biophysics, and virtual SDS-PAGE.")
                 : c.t("修订 \(num(nav.sequence, "revision")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) \(nav.baseUnit)",
                       "Rev \(num(nav.sequence, "revision")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) \(nav.baseUnit)")
                   + (nav.isMRNA ? c.t(" · mRNA（T 记法，原件只读，支持 cDNA 引物设计）", " · mRNA (T notation, read-only original, cDNA primer design)") : "")
            )
            .font(.caption)
            .foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)

            if !nav.sid.isEmpty && ed.findVisible {
                SequenceFindBar(c: c, nav: nav, ed: ed, v: c.viewerState)
            }

            ViewThatFits(in: .horizontal) {
                // Wide 1-row range & view mode toolbar
                HStack(spacing: 8) {
                    TextField(c.t("起点", "Start"), text: $ed.start).frame(width: 64)
                    TextField(c.t("终点", "End"), text: $ed.end).frame(width: 64)
                    Toggle(c.t("反链", "Rev"), isOn: $ed.reverse).fixedSize()
                    Toggle(c.t("翻译", "Translate"), isOn: $ed.translate).fixedSize()
                    Button(c.t("查看区间", "Inspect")) {
                        c.work(c.t("读取区间", "Inspect range")) { try await c.inspect() }
                    }.fixedSize(horizontal: true, vertical: false)
                    Spacer(minLength: 8)
                    viewModePicker
                }
                // Compact 2-row range & view mode toolbar (zero clipping at narrow widths)
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        viewModePicker
                        Spacer(minLength: 6)
                        Toggle(c.t("反链", "Rev"), isOn: $ed.reverse).fixedSize()
                        Toggle(c.t("翻译", "Translate"), isOn: $ed.translate).fixedSize()
                    }
                    HStack(spacing: 6) {
                        TextField(c.t("起点", "Start"), text: $ed.start).frame(width: 72)
                        Text("–").foregroundStyle(.secondary)
                        TextField(c.t("终点", "End"), text: $ed.end).frame(width: 72)
                        Button(c.t("查看区间", "Inspect")) {
                            c.work(c.t("读取区间", "Inspect range")) { try await c.inspect() }
                        }.fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 0)
                    }
                }
            }.disabled(nav.sid.isEmpty)

            if !nav.sid.isEmpty { InteractiveSequenceMap(c: c, nav: nav, ed: ed, d: d, v: c.viewerState) }
            if !ed.metrics.isEmpty {
                Text(ed.metrics)
                    .font(.caption)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .foregroundStyle(.secondary)
                    .textSelection(.enabled)
                    .help(ed.metrics)
            }
            if !nav.sid.isEmpty && ed.sequenceViewMode == "dsdna" {
                DoubleStrandSequenceView(c: c, nav: nav, ed: ed, v: c.viewerState)
                    .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    Text(ed.display)
                        .font(.system(.body, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(6)
                }
                .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity)
                .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.primary.opacity(0.08), lineWidth: 0.8))
            }
            let featCount = (nav.sequence["features"] as? [Object] ?? []).count
            DisclosureGroup(c.t("注释（\(featCount)）", "Annotations (\(featCount))")) {
                AnnotationsDrawerView(c: c, nav: nav, ed: ed)
            }
            sequenceActionBar.disabled(nav.sid.isEmpty)
        }
        .padding(12)
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var viewModePicker: some View {
        Picker("", selection: $ed.sequenceViewMode) {
            Text(c.t("双链与六框翻译", "dsDNA & 6-Frame")).tag("dsdna")
            Text(c.t("区段文本", "Plain Text")).tag("plain")
        }.labelsHidden().pickerStyle(.segmented).fixedSize()
    }

    private var sequenceActionBar: some View {
        ViewThatFits(in: .horizontal) {
            // Tier 1: Wide layout — all controls shown with full crisp labels
            HStack(spacing: 6) {
                revisionsMenu.fixedSize(horizontal: true, vertical: false)
                editButton.fixedSize(horizontal: true, vertical: false)
                featuresButton.fixedSize(horizontal: true, vertical: false)
                autoAnnotateButton.fixedSize(horizontal: true, vertical: false)
                lineageButton.fixedSize(horizontal: true, vertical: false)
                universalPrimersButton.fixedSize(horizontal: true, vertical: false)
                restoreButton.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 4)
                exportMenu.fixedSize(horizontal: true, vertical: false)
            }
            // Tier 2: Medium layout — primary actions + structured More menu + Export
            HStack(spacing: 6) {
                editButton.fixedSize(horizontal: true, vertical: false)
                featuresButton.fixedSize(horizontal: true, vertical: false)
                autoAnnotateButton.fixedSize(horizontal: true, vertical: false)
                Menu(c.t("更多操作", "More")) {
                    revisionsMenu
                    Divider()
                    lineageButton
                    universalPrimersButton
                    Divider()
                    restoreButton
                }.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 4)
                exportMenu.fixedSize(horizontal: true, vertical: false)
            }
            // Tier 3: Compact layout — 2 primary buttons + More menu + Export (never truncates!)
            HStack(spacing: 6) {
                editButton.fixedSize(horizontal: true, vertical: false)
                autoAnnotateButton.fixedSize(horizontal: true, vertical: false)
                Menu(c.t("更多", "More")) {
                    featuresButton
                    revisionsMenu
                    Divider()
                    lineageButton
                    universalPrimersButton
                    Divider()
                    restoreButton
                }.fixedSize(horizontal: true, vertical: false)
                Spacer(minLength: 4)
                exportMenu.fixedSize(horizontal: true, vertical: false)
            }
        }
    }

    private var revisionsMenu: some View {
        Menu(c.t("历史版本", "Revisions")) {
            ForEach(Array(nav.revisions.enumerated()), id: \.offset) { _, row in
                Button(c.t("修订 \(num(row, "revision"))", "Rev \(num(row, "revision"))")) {
                    c.work(c.t("读取修订", "Load revision")) { try await c.selectSequence(nav.sequence, rev: num(row, "revision")) }
                }
            }
        }
    }

    private var editButton: some View {
        Button(c.t("编辑", "Edit")) {
            nav.editName = str(nav.sequence, "name")
            nav.editDNA = str(nav.sequence, "sequence")
            nav.showEdit = true
        }
    }

    private var featuresButton: some View {
        Button(c.t("编辑特征…", "Features…")) {
            c.featureEditorState.load(from: nav.sequence)
            nav.showFeatureEditor = true
        }.disabled(nav.isMRNA)
    }

    private var autoAnnotateButton: some View {
        Button(c.t("自动注释", "Auto-Annotate")) {
            c.work(c.t("质粒元件自动注释", "Auto-annotate plasmid")) {
                let res = try await c.autoAnnotateSequence(apply: true)
                c.featureEditorState.autoAnnotateSummary = c.t(
                    "匹配 \(num(res, "match_count")) 项，新增 \(num(res, "added_feature_count")) 条注释",
                    "Matched \(num(res, "match_count")), added \(num(res, "added_feature_count")) feature(s)"
                )
            }
        }.disabled(nav.isMRNA)
    }

    private var lineageButton: some View {
        Button(c.t("血缘谱系…", "Lineage…")) {
            c.work(c.t("读取构建血缘谱系", "Load construct lineage")) {
                try await c.loadSequenceLineage()
                nav.showLineage = true
            }
        }
    }

    private var universalPrimersButton: some View {
        Button(c.t("通用引物…", "Univ. Primers…")) {
            c.work(c.t("匹配通用测序引物", "Match universal primers")) {
                try await c.runUniversalPrimerMatch(c.universalPrimerState)
                nav.showUniversalPrimers = true
            }
        }.disabled(nav.isMRNA)
    }

    private var restoreButton: some View {
        Button(c.t("恢复旧版", "Restore")) {
            c.work(c.t("恢复旧修订", "Restore revision")) { try await c.restore() }
        }
    }

    private var exportMenu: some View {
        Menu(c.t("导出", "Export")) {
            ForEach(["fasta", "genbank", "embl", "gff3", "original"], id: \.self) { f in
                let ext = f == "genbank" ? "gb" : (f == "original" ? "dat" : f)
                Button(f.uppercased()) {
                    c.work(c.t("导出序列", "Export sequence")) { try await c.save("/sequences/" + nav.sid + "/export?format=" + f, suggested: "sequence." + ext) }
                }
            }
        }
    }
}

@MainActor private struct AnalysisPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("分析与报告", "Analysis & Reports")).font(.headline)
            HStack(spacing: 6) {
                Picker(c.t("预设", "Profile"), selection: $d.profile) {
                    Text(c.t("常规 PCR", "Standard PCR")).tag("standard-pcr-v1")
                    Text(c.t("qPCR 短扩增子", "qPCR Short Amplicon")).tag("short-qpcr-v1")
                    Text(c.t("克隆扩增", "Cloning PCR")).tag("cloning-pcr-v1")
                    Text(c.t("自定义", "Custom")).tag("custom-v1")
                }
                TextField(c.t("上限", "Max"), text: $d.candidateLimit).frame(width: 44)
            }
            DisclosureGroup(c.t("高级设计参数", "Advanced Parameters")) {
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 4) {
                        Text(c.t("产物 bp", "Product bp")).font(.caption)
                        TextField(c.t("最小", "Min"), text: $d.productMin).frame(width: 52)
                        Text("–")
                        TextField(c.t("最大", "Max"), text: $d.productMax).frame(width: 58)
                    }
                    HStack(spacing: 4) {
                        Text("Tm °C").font(.caption)
                        TextField("57", text: $d.tmMin).frame(width: 40)
                        TextField("60", text: $d.tmOpt).frame(width: 40)
                        TextField("63", text: $d.tmMax).frame(width: 40)
                        Text("ΔTm").font(.caption)
                        TextField("3", text: $d.maxDiffTm).frame(width: 32)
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
                        }.controlSize(.small).disabled(nav.sid.isEmpty || c.busy)
                    }
                    HStack(spacing: 6) {
                        TextField(c.t("F 5' 接头（可选）", "F 5' Tail (optional)"), text: $d.tailForward).font(.system(.caption, design: .monospaced))
                        TextField(c.t("R 5' 接头（可选）", "R 5' Tail (optional)"), text: $d.tailReverse).font(.system(.caption, design: .monospaced))
                    }
                }
            }.font(.caption)

            HStack(spacing: 8) {
                Toggle(c.t("使用目标区段", "Target Range"), isOn: $d.useTarget)
                Spacer()
                Button(c.t("自由设计", "Design Primers")) {
                    c.work(c.t("Primer3 设计", "Primer3 design")) { try await c.designPrimers() }
                }
                .buttonStyle(.borderedProminent)
                .fixedSize(horizontal: true, vertical: false)
                .help(c.t("使用 Primer3 设计候选引物对 (⇧⌘D)", "Design primer pairs with Primer3 (⇧⌘D)"))
            }.disabled(nav.sid.isEmpty)

            let selRank = num(d.selection, "rank")
            paneList(d.candidates, isSelected: { !d.selection.isEmpty && num($0, "rank") == selRank }, label: { row in
                let f = row["forward"] as? Object ?? [:], r = row["reverse"] as? Object ?? [:]
                let ftm = (f["tm_c"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
                let rtm = (r["tm_c"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
                let probeTag = row["probe"] != nil ? c.t(" · 含探针", " · +Probe") : ""
                return c.t("候选 \(num(row, "rank"))", "Pair #\(num(row, "rank"))") + " · \(num(row, "product_length")) bp · Tm \(ftm)/\(rtm)°C" + probeTag
            }) { c.selectCandidate($0) }

            if !d.selection.isEmpty {
                let f = d.selection["forward"] as? Object ?? [:], r = d.selection["reverse"] as? Object ?? [:]
                let fs = str(f, "order_sequence").isEmpty ? str(f, "sequence") : str(f, "order_sequence")
                let rs = str(r, "order_sequence").isEmpty ? str(r, "sequence") : str(r, "order_sequence")
                HStack(spacing: 6) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("F: \(fs)").font(.system(.caption, design: .monospaced)).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                        Text("R: \(rs)").font(.system(.caption, design: .monospaced)).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                    }
                    Spacer(minLength: 4)
                    Button(c.t("复制", "Copy")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString("F: \(fs)\nR: \(rs)", forType: .string)
                        c.status = c.t("已复制所选引物对（5'→3'）", "Copied selected primer pair (5'→3')")
                    }.fixedSize(horizontal: true, vertical: false)
                }
            }

            HStack(spacing: 6) {
                Button(c.t("热力学", "Thermo")) { c.work(c.t("热力学", "Thermodynamics")) { try await c.review("thermo", "/primers/analyze") } }
                    .frame(maxWidth: .infinity)
                Button(c.t("模板模拟", "PCR Sim")) { c.work(c.t("模板模拟", "In-silico PCR")) { try await c.review("pcr", "/pcr/simulate") } }
                    .frame(maxWidth: .infinity)
                Button(c.t("BLAST 匹配", "BLAST")) { c.work(c.t("BLAST 特异性", "BLAST specificity")) { try await c.review("specificity", "/primers/specificity") } }
                    .frame(maxWidth: .infinity)
            }.disabled(d.selection.isEmpty)

            Menu(d.refRelease.isEmpty
                 ? c.t("选择 BLAST 参考库", "Select BLAST Reference")
                 : c.t("BLAST 参考：", "BLAST Ref: ") + (d.refLabel.isEmpty ? c.t("已载入", "Loaded") : d.refLabel)) {
                Button(c.t("内置参考面板（3 条转录本）", "Built-in Panel (3 Transcripts)")) { c.work(c.t("准备内置面板", "Prepare built-in panel")) { try await c.prepareReference() } }
                Button(c.t("索引当前项目全部序列（BLAST）", "Index All Project Sequences (BLAST)")) { c.work(c.t("索引项目序列", "Index project sequences")) { try await c.indexProjectReference() } }.disabled(nav.pid.isEmpty || nav.sequences.isEmpty)
            }

            HStack(spacing: 6) {
                Button(c.t("保存报告", "Save Report")) {
                    c.work(c.t("保存报告", "Save report")) { try await c.report(includeEvidence: d.includeMeasurements) }
                }
                .frame(maxWidth: .infinity)
                .disabled(d.selection.isEmpty)
                .help(c.t("冻结并保存当前引物分析报告 (⌘S)", "Freeze and save primer report (⌘S)"))

                Button(c.t("实验记录", "Validation")) { d.showValidation = true }
                    .frame(maxWidth: .infinity)
                    .disabled(d.selection.isEmpty)
            }

            Toggle(c.t("报告附当前候选的最近 20 条测量归档", "Attach latest 20 linked measurement archives"), isOn: $d.includeMeasurements)
                .font(.caption)
                .disabled(d.selection.isEmpty)

            MainAnalysisSummaryView(c: c, d: d)
                .frame(minHeight: 82)
                .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            Text(c.t("历史报告", "Report History")).font(.subheadline.bold())
            paneList(d.reports, isSelected: { str($0, "report_id") == d.activeReport }, label: {
                str($0, "created_at") + (num($0, "archived_import") == 1 ? c.t(" · 导入归档", " · Imported") : "")
            }) { d.activeReport = str($0, "report_id") }

            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) {
                    openImportedButton.fixedSize(horizontal: true, vertical: false)
                    downloadReportMenu.fixedSize(horizontal: true, vertical: false)
                    measuredQCMenu.fixedSize(horizontal: true, vertical: false)
                }
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        downloadReportMenu.frame(maxWidth: .infinity)
                        measuredQCMenu.frame(maxWidth: .infinity)
                    }
                    openImportedButton.frame(maxWidth: .infinity)
                }
            }
        }
        .padding(12)
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var openImportedButton: some View {
        Button(c.t("打开导入报告", "Open Imported")) {
            c.work(c.t("读取导入报告", "Open imported report")) { try await c.openImportedReport() }
        }.disabled(!d.isArchivedReport)
    }

    private var downloadReportMenu: some View {
        Menu(c.t("下载报告", "Download")) {
            ForEach(d.isArchivedReport ? ["json", "html", "original"] : ["json", "html", "csv", "fasta"], id: \.self) { f in
                Button(f.uppercased()) {
                    c.work(c.t("保存报告文件", "Save report")) {
                        try await c.save("/reports/" + d.activeReport + "?format=" + f, suggested: f == "original" ? "openmollab-report-original.json" : "openmollab-report." + f)
                    }
                }
            }
        }.disabled(d.activeReport.isEmpty)
    }

    private var measuredQCMenu: some View {
        Menu(c.t("实测质控", "Measured QC")) {
            Button(c.t("qPCR 标准曲线", "qPCR Standard Curve")) {
                if d.curveJSON.isEmpty { d.curveJSON = "{\"levels\":[{\"quantity\":1,\"cq\":[30,30]},{\"quantity\":10,\"cq\":[26.7]},{\"quantity\":100,\"cq\":[23.4]}]}" }
                d.showCurve = true
            }
            Button(c.t("Sanger / qPCR 实验与归档… (⌘4)", "Sanger / qPCR Experiments & Archives… (⌘4)")) { m.showMeasurements = true }
            Button(c.t("全质粒长读长核验 (Nanopore)…", "Whole-Plasmid Verify (Nanopore)…")) { m.showWholePlasmid = true }.disabled(nav.sid.isEmpty || nav.isMRNA)
        }
    }
}

@MainActor private func paneList(
    _ values: [Object],
    isSelected: @escaping (Object) -> Bool = { _ in false },
    label: @escaping (Object) -> String,
    select: @escaping (Object) -> Void
) -> some View {
    ScrollView {
        LazyVStack(alignment: .leading, spacing: 3) {
            ForEach(Array(values.enumerated()), id: \.offset) { _, row in
                let active = isSelected(row)
                Button {
                    select(row)
                } label: {
                    Text(label(row))
                        .font(.callout)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 3)
                        .background(active ? Color.accentColor.opacity(0.20) : Color.clear, in: RoundedRectangle(cornerRadius: 4))
                }
                .buttonStyle(.plain)
            }
        }.padding(4)
    }
    .frame(minHeight: 48)
    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
}

/// Structured feature annotations drawer (replaces raw feature JSON in main workspace).
@MainActor private struct AnnotationsDrawerView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState

    var body: some View {
        let feats = nav.sequence["features"] as? [Object] ?? []
        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    if feats.isEmpty {
                        Text(c.t("当前序列暂无特征注释（可点击下方“自动注释”或“编辑特征”添加）。",
                                 "No feature annotations yet (click Auto-Annotate or Edit Features below)."))
                            .font(.callout).foregroundStyle(.secondary).padding(6)
                    } else {
                        ForEach(Array(feats.prefix(80).enumerated()), id: \.offset) { idx, f in
                            annotationRow(idx: idx, f: f)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(4)
            }.frame(height: 120)

            if !ed.details.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                RawJSONDisclosure(c: c, rawText: ed.details)
            }
        }
    }

    private func annotationRow(idx: Int, f: Object) -> some View {
        let fStart = num(f, "start")
        let fEnd = num(f, "end")
        let fType = str(f, "type").isEmpty ? "feature" : str(f, "type")
        let fLabel = str(f, "label").isEmpty ? fType : str(f, "label")
        let strandSign = num(f, "strand") < 0 ? "-" : "+"
        let spanTxt = "[\(fStart)–\(fEnd)) (\(strandSign))"
        return Button {
            ed.start = String(fStart)
            ed.end = String(fEnd)
            c.viewerState.selectedFeatureIndex = idx
        } label: {
            HStack(spacing: 6) {
                Text(fType).font(.caption2.bold())
                    .padding(.horizontal, 5).padding(.vertical, 1)
                    .background(Color.accentColor.opacity(0.14), in: Capsule())
                    .foregroundStyle(Color.accentColor)
                Text(fLabel).font(.callout).lineLimit(1)
                Spacer()
                Text(spanTxt).font(.system(.caption, design: .monospaced)).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 6).padding(.vertical, 3)
            .background(.regularMaterial.opacity(0.55), in: RoundedRectangle(cornerRadius: 4))
        }
        .buttonStyle(.plain)
    }
}

/// Human-readable analysis summary for the main window's right pane (replaces raw JSON dump).
@MainActor private struct MainAnalysisSummaryView: View {
    @ObservedObject var c: Client
    @ObservedObject var d: PrimerDesignState

    private func fmt(_ val: Any?, _ f: String = "%.1f") -> String {
        (val as? Double).map { String(format: f, $0) } ?? "—"
    }

    var body: some View {
        let isEmptyState = d.selection.isEmpty && d.reviewResults.isEmpty && d.output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 7) {
                    if isEmptyState {
                        ReadableEmptyState(
                            icon: "checklist",
                            title: c.t("尚未生成引物分析摘要", "No Primer Analysis Yet"),
                            message: c.t("点击上方“自由设计”生成候选引物对，选择任一候选后即可运行热力学、模板 PCR 模拟或 BLAST 特异性检查。",
                                         "Click Design Primers above, pick a candidate pair, and run Thermo, PCR Sim, or BLAST Specificity."),
                            minHeight: 90
                        )
                    } else {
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
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(7)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            if !isEmptyState && !d.output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                RawJSONDisclosure(c: c, rawText: d.output)
                    .padding(.horizontal, 6)
                    .padding(.bottom, 4)
            }
        }
    }

    private var selectedPairCard: some View {
        let f = d.selection["forward"] as? Object ?? [:]
        let r = d.selection["reverse"] as? Object ?? [:]
        let prodLen = num(d.selection, "product_length")
        return VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text(c.t("当前所选：候选 #\(num(d.selection, "rank"))", "Selected: Pair #\(num(d.selection, "rank"))"))
                    .font(.callout.bold()).foregroundStyle(.blue)
                Spacer()
                Text("\(prodLen) bp").font(.callout.bold())
            }
            Text(c.t(
                "F: Tm \(fmt(f["tm_c"]))°C · GC \(fmt(f["gc_percent"], "%.0f"))%   |   R: Tm \(fmt(r["tm_c"]))°C · GC \(fmt(r["gc_percent"], "%.0f"))%",
                "F: Tm \(fmt(f["tm_c"]))°C · GC \(fmt(f["gc_percent"], "%.0f"))%   |   R: Tm \(fmt(r["tm_c"]))°C · GC \(fmt(r["gc_percent"], "%.0f"))%"
            )).font(.caption).foregroundStyle(.secondary)
        }
        .padding(6).background(.background.opacity(0.65), in: RoundedRectangle(cornerRadius: 6))
    }

    private func thermoReviewCard(_ th: Object) -> some View {
        let oligos = th["oligos"] as? Object ?? [:]
        let f = oligos["forward"] as? Object ?? [:]
        let r = oligos["reverse"] as? Object ?? [:]
        let fHp = ((f["hairpin"] as? Object)?["delta_g_kcal_mol"] as? Double) ?? 0
        let rHp = ((r["hairpin"] as? Object)?["delta_g_kcal_mol"] as? Double) ?? 0
        let het = ((th["heterodimer"] as? Object)?["delta_g_kcal_mol"] as? Double) ?? 0
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("热力学检查已通过", "Thermodynamics Checked"), systemImage: "thermometer.medium")
                .font(.caption.bold()).foregroundStyle(.indigo)
            Text(String(format: "F 发夹 %.1f · R 发夹 %.1f · 异二聚体 %.1f kcal/mol", fHp, rHp, het))
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(6).frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.indigo.opacity(0.08), in: RoundedRectangle(cornerRadius: 6))
    }

    private func pcrReviewCard(_ pcr: Object) -> some View {
        let prods = pcr["products"] as? [Object] ?? []
        let sizes = prods.prefix(4).map { "\(num($0, "length")) bp" }.joined(separator: ", ")
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("模板 PCR 模拟：共 \(prods.count) 条扩增产物", "In-Silico PCR: \(prods.count) Amplicon(s)"), systemImage: "waveform.path")
                .font(.caption.bold()).foregroundStyle(prods.count == 1 ? .green : .orange)
            Text(sizes.isEmpty ? c.t("未检出预期产物", "No products detected") : c.t("扩增子大小：", "Sizes: ") + sizes)
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(6).frame(maxWidth: .infinity, alignment: .leading)
        .background((prods.count == 1 ? Color.green : Color.orange).opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
    }

    private func specificityReviewCard(_ sp: Object) -> some View {
        let pairs = sp["amplicons"] as? [Object] ?? (sp["hits"] as? [Object] ?? [])
        let statusStr = str(sp, "status").isEmpty ? c.t("已完成", "Done") : str(sp, "status")
        return VStack(alignment: .leading, spacing: 2) {
            Label(c.t("BLAST 特异性检查：\(statusStr)", "BLAST Specificity: \(statusStr)"), systemImage: "scope")
                .font(.caption.bold()).foregroundStyle(.teal)
            Text(c.t("检出匹配 / 潜在扩增条目：\(pairs.count) 处",
                     "Matched hits/amplicons: \(pairs.count)"))
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(6).frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
    }

    @ViewBuilder private var parsedGenericOutputCard: some View {
        if let data = d.output.data(using: .utf8),
           let obj = try? JSONSerialization.jsonObject(with: data) as? Object {
            if let eff = obj["efficiency_percent"] as? Double {
                VStack(alignment: .leading, spacing: 3) {
                    Text(c.t("qPCR 标准曲线结果", "qPCR Standard Curve")).font(.callout.bold()).foregroundStyle(.blue)
                    Text(String(format: "效率 %.1f%% · 斜率 %.3f · R² %.4f", eff, obj["slope"] as? Double ?? 0, obj["r_squared"] as? Double ?? 0))
                        .font(.callout)
                }
                .padding(6).frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.blue.opacity(0.08), in: RoundedRectangle(cornerRadius: 6))
            } else {
                Text(c.t("分析结果已更新，可展开下方开发者 JSON 查看完整字段。", "Analysis updated. Expand Developer Raw JSON below to inspect raw fields."))
                    .font(.callout).foregroundStyle(.secondary)
            }
        } else {
            Text(d.output).font(.callout).textSelection(.enabled)
        }
    }
}
