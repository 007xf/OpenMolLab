import SwiftUI

/// Centralized type-safe workspace sheet router replacing 23 scattered `.sheet(isPresented:)` registrations.
/// Synchronizes seamlessly with existing state flags so keyboard shortcuts, menu bar items, and nested views
/// remain 100% compatible without any duplicate sheet mount conflicts.
enum WorkspaceSheet: String, Identifiable, CaseIterable {
    case newProject
    case paste
    case edit
    case measurements
    case referenceLibrary
    case pluginWorkbench
    case designStudio
    case excelWizard
    case rdmlWizard
    case featureEditor
    case lineage
    case diff
    case globalSearch
    case proposalReview
    case universalPrimers
    case hotBackups
    case pipelines
    case experimentPlans
    case paperAssistant
    case toolCatalog
    case environmentSettings
    case shortcuts
    case wholePlasmid
    case curve
    case validation

    var id: String { rawValue }
}

@MainActor extension Client {
    /// Deterministic resolution of the single currently active workspace-level sheet.
    var activeWorkspaceSheet: WorkspaceSheet? {
        if nav.showNewProject { return .newProject }
        if nav.showPaste { return .paste }
        if nav.showEdit { return .edit }
        if meas.showMeasurements { return .measurements }
        if showReferenceLibrary { return .referenceLibrary }
        if showPluginWorkbench { return .pluginWorkbench }
        if showDesignStudio { return .designStudio }
        if showExcelWizard { return .excelWizard }
        if showRDMLWizard { return .rdmlWizard }
        if nav.showFeatureEditor { return .featureEditor }
        if nav.showLineage { return .lineage }
        if nav.showDiff { return .diff }
        if nav.showGlobalSearch { return .globalSearch }
        if nav.showProposalReview { return .proposalReview }
        if nav.showUniversalPrimers { return .universalPrimers }
        if nav.showHotBackups { return .hotBackups }
        if nav.showPipelines { return .pipelines }
        if nav.showExperimentPlans { return .experimentPlans }
        if nav.showPaperAssistant { return .paperAssistant }
        if nav.showToolCatalog { return .toolCatalog }
        if nav.showEnvironmentSettings { return .environmentSettings }
        if nav.showShortcuts { return .shortcuts }
        if meas.showWholePlasmid { return .wholePlasmid }
        if design.showCurve { return .curve }
        if design.showValidation { return .validation }
        return nil
    }

    func openSheet(_ sheet: WorkspaceSheet) {
        presentSheet { self.setWorkspaceSheetFlag(sheet, true) }
    }

    func setWorkspaceSheetFlag(_ sheet: WorkspaceSheet, _ visible: Bool) {
        switch sheet {
        case .newProject: nav.showNewProject = visible
        case .paste: nav.showPaste = visible
        case .edit: nav.showEdit = visible
        case .measurements: meas.showMeasurements = visible
        case .referenceLibrary: showReferenceLibrary = visible
        case .pluginWorkbench: showPluginWorkbench = visible
        case .designStudio: showDesignStudio = visible
        case .excelWizard: showExcelWizard = visible
        case .rdmlWizard: showRDMLWizard = visible
        case .featureEditor: nav.showFeatureEditor = visible
        case .lineage: nav.showLineage = visible
        case .diff: nav.showDiff = visible
        case .globalSearch: nav.showGlobalSearch = visible
        case .proposalReview: nav.showProposalReview = visible
        case .universalPrimers: nav.showUniversalPrimers = visible
        case .hotBackups: nav.showHotBackups = visible
        case .pipelines: nav.showPipelines = visible
        case .experimentPlans: nav.showExperimentPlans = visible
        case .paperAssistant: nav.showPaperAssistant = visible
        case .toolCatalog: nav.showToolCatalog = visible
        case .environmentSettings: nav.showEnvironmentSettings = visible
        case .shortcuts: nav.showShortcuts = visible
        case .wholePlasmid: meas.showWholePlasmid = visible
        case .curve: design.showCurve = visible
        case .validation: design.showValidation = visible
        }
    }

    /// Single `Binding<WorkspaceSheet?>` driving WorkspaceView's unified `.sheet(item:)` mount.
    var workspaceSheetBinding: Binding<WorkspaceSheet?> {
        Binding(
            get: { self.activeWorkspaceSheet },
            set: { next in
                if let next {
                    self.dismissWorkspaceSheetsOnly()
                    self.setWorkspaceSheetFlag(next, true)
                } else {
                    self.dismissWorkspaceSheetsOnly()
                }
            }
        )
    }

    private func dismissWorkspaceSheetsOnly() {
        for sheet in WorkspaceSheet.allCases {
            setWorkspaceSheetFlag(sheet, false)
        }
    }
}

@MainActor struct WorkspaceSheetRouterView: View {
    let sheet: WorkspaceSheet
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    @ViewBuilder
    var body: some View {
        switch sheet {
        case .newProject:
            NewProjectModalSheet(c: c, nav: nav)
        case .paste:
            PasteSequenceModalSheet(c: c, nav: nav)
        case .edit:
            EditRevisionModalSheet(c: c, nav: nav)
        case .measurements:
            MeasurementsView(c: c, nav: nav, d: d, m: m)
        case .referenceLibrary:
            ReferenceLibraryView(c: c, state: c.referenceState)
        case .pluginWorkbench:
            PluginWorkbenchView(c: c, state: c.pluginState)
        case .designStudio:
            DesignStudioView(c: c, s: c.studioState)
        case .excelWizard:
            ExcelMappingWizardView(c: c, w: c.wizardState)
        case .rdmlWizard:
            RDMLMappingWizardView(c: c, w: c.wizardState)
        case .featureEditor:
            FeatureEditorView(c: c, nav: nav, f: c.featureEditorState)
        case .lineage:
            ConstructLineageView(c: c, nav: nav)
        case .diff:
            SequenceDiffView(c: c, nav: nav, diff: c.diffState)
        case .globalSearch:
            GlobalSearchView(c: c, nav: nav, s: c.globalSearchState)
        case .proposalReview:
            AIDesignProposalView(c: c, nav: nav, p: c.proposalState)
        case .universalPrimers:
            UniversalPrimerMatchSheet(c: c, nav: nav, s: c.universalPrimerState)
        case .hotBackups:
            HotBackupSheet(c: c, nav: nav, m8: c.m8State)
        case .pipelines:
            PipelinesSheetView(c: c, nav: nav, st: c.pipelinesState)
        case .experimentPlans:
            ExperimentPlansSheetView(c: c, nav: nav, s: c.plansState)
        case .paperAssistant:
            PaperAssistantView(c: c, nav: nav, s: c.paperState)
        case .toolCatalog:
            ToolCatalogView(c: c, s: c.toolCatalogState) { nav.showToolCatalog = false }
        case .environmentSettings:
            EnvironmentSettingsSheetView(c: c, nav: nav, s: c.envState, locale: AppLocale.shared)
        case .shortcuts:
            KeyboardShortcutsSheetView(c: c, nav: nav)
        case .wholePlasmid:
            WholePlasmidVerifySheet(c: c, nav: nav, d: d, m: m, wp: c.wholePlasmidState)
        case .curve:
            StandardCurveModalSheet(c: c, d: d)
        case .validation:
            ValidationRecordModalSheet(c: c, d: d)
        }
    }
}

// MARK: - Lightweight Cohesive Workspace Modal Sheets

@MainActor private struct NewProjectModalSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(c.t("新建项目", "New Project")).font(.title3.bold())
            TextField(c.t("输入项目名称", "Enter project name"), text: $nav.newProjectModalName)
                .textFieldStyle(.roundedBorder)
                .onSubmit { createIfValid() }
            InlineErrorBanner(c: c)
            HStack {
                Button(c.t("取消", "Cancel")) { nav.showNewProject = false }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("创建", "Create")) { createIfValid() }
                    .buttonStyle(DeepTealProminentButtonStyle())
                    .keyboardShortcut(.defaultAction)
                    .disabled(nav.newProjectModalName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(18)
        .frame(width: 400)
        .background(DesignTokens.windowBackground)
    }

    private func createIfValid() {
        let name = nav.newProjectModalName.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !name.isEmpty else { return }
        nav.showNewProject = false
        nav.newProjectModalName = ""
        c.work(c.t("新建项目", "Create project")) { try await c.newProject(name) }
    }
}

@MainActor private struct PasteSequenceModalSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(c.t("粘贴序列", "Paste Sequence")).font(.title3.bold())
                Spacer()
                Picker(c.t("格式", "Format"), selection: $nav.format) {
                    Text("FASTA").tag("fasta")
                    Text("GenBank").tag("genbank")
                    Text("EMBL").tag("embl")
                    Text("GFF3").tag("gff3")
                    Text(c.t("DNA 文本", "Raw DNA")).tag("raw")
                }.frame(width: 170)
            }
            TextEditor(text: $nav.pasted)
                .font(.system(.body, design: .monospaced))
                .frame(width: 540, height: 240)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderSubtle, lineWidth: 1))
            InlineErrorBanner(c: c)
            HStack {
                Button(c.t("取消", "Cancel")) { nav.showPaste = false }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("导入", "Import")) {
                    let value = nav.pasted
                    nav.showPaste = false
                    c.work(c.t("导入序列", "Import sequence")) { try await c.importText(value, nav.format) }
                }
                .buttonStyle(DeepTealProminentButtonStyle())
                .disabled(nav.pasted.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(18)
        .background(DesignTokens.windowBackground)
    }
}

@MainActor private struct EditRevisionModalSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(c.t("保存为新修订", "Save as New Revision")).font(.title3.bold())
            TextField(c.t("名称", "Name"), text: $nav.editName)
                .textFieldStyle(.roundedBorder)
            if nav.isMRNA {
                Text(c.t("mRNA 原始碱基与注释为只读。", "Original mRNA bases and annotations are read-only."))
                    .font(.callout)
                    .foregroundStyle(.secondary)
            } else {
                TextEditor(text: $nav.editDNA)
                    .font(.system(.body, design: .monospaced))
                    .frame(width: 540, height: 240)
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderSubtle, lineWidth: 1))
            }
            InlineErrorBanner(c: c)
            HStack {
                Button(c.t("取消", "Cancel")) { nav.showEdit = false }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("保存", "Save")) {
                    nav.showEdit = false
                    c.work(c.t("保存新修订", "Save revision")) { try await c.edit(nav.editName, nav.editDNA) }
                }
                .buttonStyle(DeepTealProminentButtonStyle())
            }
        }
        .padding(18)
        .background(DesignTokens.windowBackground)
    }
}

@MainActor private struct StandardCurveModalSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(c.t("qPCR 质控：粘贴已测浓度 / Cq 数据（JSON）", "qPCR QC: Paste Measured Quantity / Cq Data (JSON)"))
                .font(.title3.bold())
            TextEditor(text: $d.curveJSON)
                .font(.system(.body, design: .monospaced))
                .frame(width: 560, height: 210)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderSubtle, lineWidth: 1))
            InlineErrorBanner(c: c)
            HStack {
                Button(c.t("取消", "Cancel")) { d.showCurve = false }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("计算", "Compute")) {
                    d.showCurve = false
                    c.work(c.t("计算标准曲线", "Standard curve")) { try await c.curve(d.curveJSON) }
                }
                .buttonStyle(DeepTealProminentButtonStyle())
            }
        }
        .padding(18)
        .background(DesignTokens.windowBackground)
    }
}

@MainActor private struct ValidationRecordModalSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(c.t("保存已有实验复核", "Record Experimental Validation")).font(.title3.bold())
            TextField(c.t("批次", "Batch"), text: $d.vBatch).textFieldStyle(.roundedBorder)
            TextField(c.t("方法", "Method"), text: $d.vMethod).textFieldStyle(.roundedBorder)
            TextField(c.t("日期 YYYY-MM-DD", "Date YYYY-MM-DD"), text: $d.vDate).textFieldStyle(.roundedBorder)
            Picker(c.t("结论", "Status"), selection: $d.vState) {
                Text(c.t("未验证", "Untested")).tag("untested")
                Text(c.t("通过", "Passed")).tag("passed")
                Text(c.t("未通过", "Failed")).tag("failed")
                Text(c.t("待复核", "Review")).tag("review")
            }
            TextField(c.t("备注", "Notes"), text: $d.vNotes).textFieldStyle(.roundedBorder)
            InlineErrorBanner(c: c)
            HStack {
                Button(c.t("取消", "Cancel")) { d.showValidation = false }
                    .keyboardShortcut(.cancelAction)
                Spacer()
                Button(c.t("保存", "Save")) {
                    d.showValidation = false
                    c.work(c.t("保存批次", "Save validation")) { try await c.validation(d.vBatch, d.vMethod, d.vDate, d.vState, d.vNotes) }
                }
                .buttonStyle(DeepTealProminentButtonStyle())
            }
        }
        .padding(18)
        .frame(width: 460)
        .background(DesignTokens.windowBackground)
    }
}
