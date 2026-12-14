import AppKit
import Foundation
import SwiftUI

@MainActor final class PipelinesState: ObservableObject {
    private(set) var generation: UInt64 = 0
    @Published var activePipeline = "gene-to-plasmid" {
        didSet {
            if activePipeline != oldValue { clearOutput() }
        }
    }
    @Published var running = false
    @Published var errorText = ""
    @Published var exportNotice = ""
    @Published var showRawJSON = false
    @Published var result: Object = [:]

    // Pipeline 1: gene-to-plasmid
    @Published var g2pGeneName = "eGFP_Demo"
    @Published var g2pInputMode = "protein"
    @Published var g2pSequence = "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTLTYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITLGMDELYK"
    @Published var g2pHost = "ecoli"
    @Published var g2pNTag = "his6"
    @Published var g2pCTag = "none"
    @Published var g2pVectorMode = "preset"
    @Published var g2pVectorPreset = "pet28a"
    @Published var g2pCloningMethod = "gibson"
    @Published var g2pGGEnzyme = "BsaI"
    @Published var g2pPolymerase = "Q5"
    @Published var g2pSaveToProject = true
    @Published var g2pConstructName = ""

    // Pipeline 2: mutagenesis-to-verify
    @Published var m2vStage = "design"
    @Published var m2vTemplateMode = "project"
    @Published var m2vInlineSequence = ""
    @Published var m2vStart = "120"
    @Published var m2vEnd = "123"
    @Published var m2vReplacement = "GCG"
    @Published var m2vStrategy = "both"
    @Published var m2vPolymerase = "Q5"
    @Published var m2vSaveMutant = true
    @Published var m2vEvidenceMode = "sanger"
    @Published var m2vSangerReads: [Object] = []
    @Published var m2vSangerSummary = ""
    @Published var m2vWholePlasmidText = ""
    @Published var m2vWholePlasmidName = ""
    @Published var m2vArchiveEvidence = true

    // Pipeline 3: qpcr-assay-to-qc
    @Published var q2qStage = "design"
    @Published var q2qTemplateMode = "catalog"
    @Published var q2qCatalogAccession = "NM_001101.5"
    @Published var q2qInlineSequence = ""
    @Published var q2qName = "ACTB_qPCR"
    @Published var q2qRequireExonJunction = true
    @Published var q2qPickProbe = false
    @Published var q2qProductMin = "75"
    @Published var q2qProductMax = "180"
    @Published var q2qReleaseId = ""
    @Published var q2qSavePair = true
    @Published var q2qPlateSource = "json"
    @Published var q2qPlateJSON = ""
    @Published var q2qXlsxBase64 = ""
    @Published var q2qXlsxFilename = ""
    @Published var q2qXlsxMappingJSON = ""
    @Published var q2qRdmlBase64 = ""
    @Published var q2qRdmlFilename = ""
    @Published var q2qRdmlSelectionJSON = ""
    @Published var q2qMeltCurvesJSON = ""
    @Published var q2qArchiveAndReport = true
    @Published var q2qRequireQuantification = false
    @Published var q2qSortMeltByTemp = false

    func reset() {
        generation &+= 1
        running = false
        clearOutput()
        // Files and reference IDs selected in a different project must not be resubmitted here.
        m2vSangerReads = []; m2vSangerSummary = ""
        m2vWholePlasmidText = ""; m2vWholePlasmidName = ""
        q2qReleaseId = ""
        q2qXlsxBase64 = ""; q2qXlsxFilename = ""; q2qXlsxMappingJSON = ""
        q2qRdmlBase64 = ""; q2qRdmlFilename = ""; q2qRdmlSelectionJSON = ""
        q2qPlateJSON = ""; q2qMeltCurvesJSON = ""
    }

    func clearOutput() {
        errorText = ""
        exportNotice = ""
        showRawJSON = false
        result = [:]
    }
}

@MainActor extension Client {
    func pickPipelineSangerFiles(_ st: PipelinesState) throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK, !panel.urls.isEmpty else { return }
        var loaded: [Object] = []
        var names: [String] = []
        for url in panel.urls {
            let raw = try advancedInput(url, limit: 4 * 1024 * 1024)
            let name = url.deletingPathExtension().lastPathComponent
            let ext = url.pathExtension.lowercased()
            if ext == "ab1" || ext == "abi" || (raw.count >= 4 && raw.prefix(4) == Data("ABIF".utf8)) {
                loaded.append(["name": name, "base64_ab1": raw.base64EncodedString()])
            } else if let text = String(data: raw, encoding: .utf8) {
                loaded.append(["name": name, "read": text.trimmingCharacters(in: .whitespacesAndNewlines)])
            } else {
                throw AppError(text: t("文件不是 AB1 或 UTF-8 文本：", "Not an AB1 or UTF-8 file: ") + url.lastPathComponent)
            }
            names.append(url.lastPathComponent)
        }
        st.m2vSangerReads = loaded
        st.m2vSangerSummary = names.joined(separator: ", ")
    }

    func pickPipelineWholePlasmidFile(_ st: PipelinesState) throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let raw = try advancedInput(url, limit: 4 * 1024 * 1024)
        guard let text = String(data: raw, encoding: .utf8) else {
            throw AppError(text: t("全质粒共识文件必须为 UTF-8 文本。", "Whole-plasmid file must be UTF-8 text."))
        }
        st.m2vWholePlasmidText = text
        st.m2vWholePlasmidName = url.lastPathComponent
    }

    func pickPipelineBinaryFile(_ st: PipelinesState, kind: String) throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let raw = try advancedInput(url, limit: 8 * 1024 * 1024)
        if kind == "xlsx" {
            st.q2qXlsxBase64 = raw.base64EncodedString()
            st.q2qXlsxFilename = url.lastPathComponent
        } else if kind == "rdml" {
            st.q2qRdmlBase64 = raw.base64EncodedString()
            st.q2qRdmlFilename = url.lastPathComponent
        } else if kind == "melt" {
            guard let text = String(data: raw, encoding: .utf8) else {
                throw AppError(text: t("熔解曲线文件必须为 UTF-8 文本。", "The melt curve file must be UTF-8 text."))
            }
            st.q2qMeltCurvesJSON = text
        }
    }

    func exportPipelineArtifact(_ st: PipelinesState, format: String) throws {
        let panel = NSSavePanel()
        let pipeId = str(st.result, "pipeline").isEmpty ? st.activePipeline : str(st.result, "pipeline")
        if format == "html" {
            panel.nameFieldStringValue = "\(pipeId)-report.html"
        } else if format == "csv" {
            panel.nameFieldStringValue = "\(pipeId)-primers.csv"
        } else {
            panel.nameFieldStringValue = "\(pipeId)-report.json"
        }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let payload: Data
        if format == "html" {
            payload = Data(str(st.result, "report_html").utf8)
        } else if format == "csv" {
            payload = Data(str(st.result, "primers_csv").utf8)
        } else {
            var clean = st.result
            clean.removeValue(forKey: "report_html")
            payload = Data((pretty(clean) + "\n").utf8)
        }
        try payload.write(to: url, options: .atomic)
        st.exportNotice = t("已导出：", "Exported: ") + url.lastPathComponent
    }

    func runActivePipeline(_ st: PipelinesState) async throws {
        guard !st.running else { return }
        let generation = st.generation
        let projectID = pid, pipeline = st.activePipeline
        func isCurrent() -> Bool {
            st.generation == generation && projectID == pid && pipeline == st.activePipeline
        }
        st.running = true
        st.clearOutput()
        defer { if st.generation == generation { st.running = false } }

        if st.activePipeline == "gene-to-plasmid" {
            var body: Object = [
                "gene_name": st.g2pGeneName.trimmingCharacters(in: .whitespacesAndNewlines),
                "host": st.g2pHost,
                "n_term_tag": st.g2pNTag,
                "c_term_tag": st.g2pCTag,
                "cloning_method": st.g2pCloningMethod,
                "golden_gate_enzyme": st.g2pGGEnzyme,
                "polymerase": st.g2pPolymerase,
            ]
            let cleanSeq = st.g2pSequence.trimmingCharacters(in: .whitespacesAndNewlines)
            if st.g2pInputMode == "protein" {
                body["protein_sequence"] = cleanSeq
            } else {
                body["dna_cds"] = cleanSeq
            }
            if st.g2pVectorMode == "project" {
                guard !pid.isEmpty, !sid.isEmpty else {
                    throw AppError(text: t("请先在主窗口选择一个项目载体序列，或改用内置载体。", "Select a project vector sequence first, or switch to a preset vector."))
                }
                body["vector_project_id"] = pid
                body["vector_sequence_id"] = sid
                body["vector_revision"] = num(nav.sequence, "revision")
            } else {
                body["vector_preset_id"] = st.g2pVectorPreset
            }
            if st.g2pSaveToProject && !pid.isEmpty {
                body["save_to_project_id"] = pid
            }
            let cname = st.g2pConstructName.trimmingCharacters(in: .whitespacesAndNewlines)
            if !cname.isEmpty { body["construct_name"] = cname }

            let res = try await api("/pipelines/gene-to-plasmid", "POST", body)
            guard isCurrent() else { return }
            st.result = res
            if body["save_to_project_id"] != nil {
                let sequences = items(try await api("/projects/" + projectID + "/sequences"))
                guard isCurrent() else { return }
                nav.sequences = sequences
            }
            return
        }

        if st.activePipeline == "mutagenesis-to-verify" {
            var body: Object = [
                "stage": st.m2vStage,
                "strategy": st.m2vStrategy,
                "polymerase": st.m2vPolymerase,
                "archive_evidence": st.m2vArchiveEvidence,
            ]
            if st.m2vStage == "design" || st.m2vStage == "full" {
                body["start"] = Int(st.m2vStart) ?? 0
                body["end"] = Int(st.m2vEnd) ?? 0
                body["replacement"] = st.m2vReplacement.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
                if st.m2vTemplateMode == "project" {
                    guard !pid.isEmpty, !sid.isEmpty else {
                        throw AppError(text: t("请先在主窗口选择模板序列，或切换为内置载体。", "Select a template sequence in the main window, or switch to a preset vector."))
                    }
                    body["project_id"] = pid
                    body["sequence_id"] = sid
                    body["revision"] = num(nav.sequence, "revision")
                } else if st.m2vTemplateMode == "preset_puc19" {
                    body["vector_preset_id"] = "puc19"
                } else {
                    body["sequence"] = st.m2vInlineSequence.trimmingCharacters(in: .whitespacesAndNewlines)
                }
                if st.m2vSaveMutant && !pid.isEmpty {
                    body["save_to_project_id"] = pid
                }
            } else {
                if !pid.isEmpty && !sid.isEmpty {
                    body["expected_project_id"] = pid
                    body["expected_sequence_id"] = sid
                    body["expected_revision"] = num(nav.sequence, "revision")
                } else {
                    body["expected_mutant_sequence"] = st.m2vInlineSequence.trimmingCharacters(in: .whitespacesAndNewlines)
                }
            }
            if st.m2vStage == "verify" || st.m2vStage == "full" {
                if st.m2vEvidenceMode == "sanger" {
                    guard !st.m2vSangerReads.isEmpty else {
                        throw AppError(text: t("请先选择至少一个 Sanger .ab1 / 序列文件。", "Select at least one Sanger .ab1 or sequence file first."))
                    }
                    body["sanger_reads"] = st.m2vSangerReads
                } else {
                    guard !st.m2vWholePlasmidText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                        throw AppError(text: t("请先加载全质粒 .fastq / .fasta 文件。", "Load a whole-plasmid .fastq / .fasta file first."))
                    }
                    body["whole_plasmid_text"] = st.m2vWholePlasmidText
                }
            }
            let res = try await api("/pipelines/mutagenesis-to-verify", "POST", body)
            guard isCurrent() else { return }
            st.result = res
            if !projectID.isEmpty {
                let sequences = items(try await api("/projects/" + projectID + "/sequences"))
                guard isCurrent() else { return }
                nav.sequences = sequences
                try await loadEvidence()
            }
            return
        }

        // Pipeline 3: qpcr-assay-to-qc
        var body: Object = [
            "stage": st.q2qStage,
            "name": st.q2qName.trimmingCharacters(in: .whitespacesAndNewlines),
            "require_exon_junction": st.q2qRequireExonJunction,
            "pick_internal_oligo": st.q2qPickProbe,
            "product_min": Int(st.q2qProductMin) ?? 75,
            "product_max": Int(st.q2qProductMax) ?? 180,
            "archive_evidence": st.q2qArchiveAndReport,
            "generate_frozen_report": st.q2qArchiveAndReport,
            "require_quantification": st.q2qRequireQuantification,
            "sort_melt_by_temperature": st.q2qSortMeltByTemp,
        ]
        if !pid.isEmpty && st.q2qSavePair {
            body["save_to_project_id"] = pid
        }
        let relId = st.q2qReleaseId.trimmingCharacters(in: .whitespacesAndNewlines)
        if !relId.isEmpty { body["reference_release_id"] = relId }
        if st.q2qStage == "design" || st.q2qStage == "full" {
            if st.q2qTemplateMode == "catalog" {
                body["catalog_accession"] = st.q2qCatalogAccession
            } else if st.q2qTemplateMode == "project" {
                guard !pid.isEmpty, !sid.isEmpty else {
                    throw AppError(text: t("请先打开项目序列，或选择内置参考转录本。", "Open a project sequence or choose a bundled transcript."))
                }
                body["project_id"] = pid
                body["sequence_id"] = sid
                body["revision"] = num(nav.sequence, "revision")
            } else {
                body["sequence"] = st.q2qInlineSequence.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        if st.q2qStage == "qc" || st.q2qStage == "full" {
            if st.q2qPlateSource == "xlsx" {
                guard !st.q2qXlsxBase64.isEmpty,
                      let mapObj = try JSONSerialization.jsonObject(with: Data(st.q2qXlsxMappingJSON.utf8)) as? Object else {
                    throw AppError(text: t("请先加载 .xlsx 文件并提供合法的映射 JSON。", "Load an .xlsx file and supply valid mapping JSON."))
                }
                body["xlsx_base64"] = st.q2qXlsxBase64
                body["xlsx_mapping"] = mapObj
            } else if st.q2qPlateSource == "rdml" {
                guard !st.q2qRdmlBase64.isEmpty,
                      let selObj = try JSONSerialization.jsonObject(with: Data(st.q2qRdmlSelectionJSON.utf8)) as? Object else {
                    throw AppError(text: t("请先加载 .rdml 文件并提供合法的选择 JSON。", "Load an .rdml file and supply valid selection JSON."))
                }
                body["rdml_base64"] = st.q2qRdmlBase64
                body["rdml_selection"] = selObj
            } else {
                guard let expObj = try JSONSerialization.jsonObject(with: Data(st.q2qPlateJSON.utf8)) as? Object else {
                    throw AppError(text: t("请提供合法的 qPCR 实验板 JSON。", "Provide valid qPCR experiment plate JSON."))
                }
                body["qpcr_experiment"] = expObj
            }
            let meltRaw = st.q2qMeltCurvesJSON.trimmingCharacters(in: .whitespacesAndNewlines)
            if !meltRaw.isEmpty {
                let parsed = try JSONSerialization.jsonObject(with: Data(meltRaw.utf8))
                if let obj = parsed as? Object, let curves = obj["curves"] {
                    body["melt_curves"] = curves
                } else if let arr = parsed as? [Object] {
                    body["melt_curves"] = arr
                }
            }
        }

        let res = try await api("/pipelines/qpcr-assay-to-qc", "POST", body)
        guard isCurrent() else { return }
        st.result = res
        if !projectID.isEmpty {
            try await loadEvidence()
            guard isCurrent() else { return }
            let reports = items(try await api("/projects/" + projectID + "/reports"))
            guard isCurrent() else { return }
            design.reports = reports
        }
    }
}

@MainActor struct PipelinesSheetView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var st: PipelinesState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.t("分子生物学自动流水线（Pipelines）", "Automated Molecular Biology Pipelines"))
                        .font(.title2.bold())
                    Text(c.t("100% 离线确定性串联设计、配液、测序核验与 RUO 汇总报告",
                             "100% offline deterministic end-to-end design, wet-lab prep, verification & RUO reports"))
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button(c.t("关闭", "Close")) { nav.showPipelines = false }
                    .keyboardShortcut(.cancelAction)
            }

            ScrollableStringTabBar(options: [
                ("gene-to-plasmid", c.t("1. 基因 → 表达质粒", "1. Gene → Plasmid")),
                ("mutagenesis-to-verify", c.t("2. 定点突变 → 测序验收", "2. Mutagenesis → Verify")),
                ("qpcr-assay-to-qc", c.t("3. qPCR 设计 → 实测质控", "3. qPCR → Plate QC")),
            ], selection: $st.activePipeline)
            .disabled(st.running)

            Divider()

            HSplitView {
                // Left configuration pane with sticky bottom CTA footer
                VStack(alignment: .leading, spacing: 0) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 10) {
                            if st.activePipeline == "gene-to-plasmid" {
                                geneToPlasmidForm
                            } else if st.activePipeline == "mutagenesis-to-verify" {
                                mutagenesisForm
                            } else {
                                qpcrForm
                            }
                        }
                        .padding(10)
                        .frame(minWidth: 0, maxWidth: .infinity, alignment: .topLeading)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .disabled(st.running)

                    Divider()

                    VStack(alignment: .leading, spacing: 6) {
                        InlineErrorBanner(c: c)
                        if !st.errorText.isEmpty {
                            Text(st.errorText)
                                .font(.callout)
                                .foregroundStyle(DesignTokens.statusError)
                                .textSelection(.enabled)
                        }
                        Button {
                            let generation = st.generation
                            Task {
                                guard generation == st.generation else { return }
                                do { try await c.runActivePipeline(st) }
                                catch {
                                    guard generation == st.generation else { return }
                                    st.errorText = error.localizedDescription
                                }
                            }
                        } label: {
                            HStack(spacing: 7) {
                                if st.running {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Image(systemName: "play.fill")
                                }
                                Text(st.running ? c.t("正在执行流水线…", "Running pipeline…") : c.t("一键运行流水线", "Run Pipeline"))
                                    .fontWeight(.semibold)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 2)
                        }
                        .buttonStyle(DeepTealProminentButtonStyle(fullWidth: true, verticalPadding: 8))
                        .disabled(st.running || !c.ready)
                    }
                    .padding(10)
                    .background(DesignTokens.chromeBackground.opacity(0.65))
                }
                .frame(minWidth: 360, idealWidth: 410, maxWidth: 470, maxHeight: .infinity, alignment: .topLeading)
                .clipped()

                // Right result pane with structured blueprint empty state & bottom-pinned RawJSONDisclosure
                VStack(alignment: .leading, spacing: 4) {
                    if st.result.isEmpty {
                        ScrollView {
                            pipelineEmptyPreview
                                .frame(minWidth: 0, maxWidth: .infinity)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.regularMaterial.opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
                    } else {
                        ScrollView {
                            pipelineResultView
                                .padding(12)
                                .frame(minWidth: 0, maxWidth: .infinity, alignment: .topLeading)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(.regularMaterial.opacity(0.35), in: RoundedRectangle(cornerRadius: 8))

                        let clean: Object = st.result.filter { $0.key != "report_html" }
                        RawJSONDisclosure(c: c, rawText: pretty(clean))
                    }
                }
                .padding(.leading, 10)
                .frame(minWidth: 420, idealWidth: 560, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .layoutPriority(1)
                .clipped()
            }
        }
        .padding(14)
        .frame(minWidth: 880, idealWidth: 1020, minHeight: 620, idealHeight: 720, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }

    private func formCard<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            content()
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .surfaceCard(cornerRadius: DesignTokens.Radius.md, subtle: true)
    }

    private func fieldGroup<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var activeSequenceBanner: some View {
        HStack(spacing: 6) {
            Image(systemName: nav.sid.isEmpty ? "exclamationmark.circle" : "doc.text.fill")
                .foregroundStyle(nav.sid.isEmpty ? .orange : .blue)
            Text(nav.sid.isEmpty
                 ? c.t("尚未在主窗口打开项目序列", "No sequence selected in main window")
                 : "\(str(nav.sequence, "name")) · \(num(nav.sequence, "length")) bp · \(str(nav.sequence, "topology"))")
                .font(.callout)
                .foregroundStyle(nav.sid.isEmpty ? .secondary : .primary)
                .lineLimit(1)
                .truncationMode(.middle)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 9).padding(.vertical, 6)
        .background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 6))
    }

    private var geneToPlasmidForm: some View {
        let cleanLen = st.g2pSequence.unicodeScalars.filter { CharacterSet.letters.contains($0) }.count
        let seqUnit = st.g2pInputMode == "protein" ? "aa" : "bp"
        return VStack(alignment: .leading, spacing: 10) {
            formCard {
                Text(c.t("目标基因与表达宿主", "Target Gene & Expression Host")).font(.headline)
                HStack(alignment: .bottom, spacing: 8) {
                    fieldGroup(c.t("基因名称", "Gene Name")) {
                        TextField(c.t("基因名称", "Gene name"), text: $st.g2pGeneName)
                    }
                    fieldGroup(c.t("输入类型", "Input Type")) {
                        Picker("", selection: $st.g2pInputMode) {
                            Text(c.t("蛋白序列", "Protein")).tag("protein")
                            Text("DNA CDS").tag("dna_cds")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                    .frame(width: 132)
                }

                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(st.g2pInputMode == "protein"
                             ? c.t("目标蛋白氨基酸序列", "Target Protein Sequence")
                             : c.t("目标基因 DNA 编码序列 (CDS)", "Target DNA Coding Sequence (CDS)"))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                        Spacer()
                        Text("\(cleanLen) \(seqUnit)")
                            .font(.system(.subheadline, design: .monospaced))
                            .foregroundStyle(.secondary)
                    }
                    TextEditor(text: $st.g2pSequence)
                        .font(.system(.callout, design: .monospaced))
                        .frame(height: 162)
                        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                }

                fieldGroup(c.t("表达宿主", "Expression Host")) {
                    Picker("", selection: $st.g2pHost) {
                        Text("E. coli (BL21 / K-12)").tag("ecoli")
                        Text(c.t("酵母 (S. cerevisiae)", "Yeast (S. cerevisiae)")).tag("yeast")
                        Text(c.t("人 (HEK293)", "Human (HEK293)")).tag("human")
                        Text(c.t("小鼠 (Mus musculus)", "Mouse (Mus musculus)")).tag("mouse")
                        Text("CHO (C. griseus)").tag("cho")
                    }
                    .labelsHidden()
                    .frame(maxWidth: .infinity)
                }

                HStack(spacing: 8) {
                    fieldGroup(c.t("N 端融合标签", "N-Term Tag")) {
                        Picker("", selection: $st.g2pNTag) {
                            Text(c.t("无", "None")).tag("none")
                            Text("6xHis").tag("his6")
                            Text("GS-6xHis").tag("gs_his6")
                            Text("FLAG").tag("flag")
                            Text("HA").tag("ha")
                            Text("Myc").tag("myc")
                            Text("Strep").tag("strep")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                    fieldGroup(c.t("C 端融合标签", "C-Term Tag")) {
                        Picker("", selection: $st.g2pCTag) {
                            Text(c.t("无", "None")).tag("none")
                            Text("6xHis").tag("his6")
                            Text("FLAG").tag("flag")
                            Text("HA").tag("ha")
                            Text("Strep").tag("strep")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                }
            }

            formCard {
                Text(c.t("载体与克隆策略", "Vector & Cloning Strategy")).font(.headline)
                fieldGroup(c.t("载体来源", "Vector Source")) {
                    ScrollableStringTabBar(options: [
                        ("preset", c.t("内置经典载体", "Preset Vector")),
                        ("project", c.t("当前项目序列", "Active Project")),
                    ], selection: $st.g2pVectorMode)
                }
                if st.g2pVectorMode == "preset" {
                    fieldGroup(c.t("内置表达载体", "Preset Vector")) {
                        Picker("", selection: $st.g2pVectorPreset) {
                            Text(c.t("pET-28a(+) 演示骨架 (E. coli T7 · 3,366 bp)", "pET-28a(+) Demo Backbone (3,366 bp)")).tag("pet28a")
                            Text(c.t("pUC19 演示骨架 (Cloning · 2,749 bp)", "pUC19 Demo Backbone (2,749 bp)")).tag("puc19")
                            Text(c.t("pcDNA3.1(+) 演示骨架 (Mammalian · 5,131 bp)", "pcDNA3.1(+) Demo Backbone (5,131 bp)")).tag("pcdna3_1")
                            Text(c.t("pU6-EF1a-CRISPR 演示骨架 (4,511 bp)", "pU6-EF1a-CRISPR Demo Backbone (4,511 bp)")).tag("pu6_ef1a_crispr")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                } else {
                    activeSequenceBanner
                }
                HStack(spacing: 8) {
                    fieldGroup(c.t("克隆组装方式", "Cloning Method")) {
                        Picker("", selection: $st.g2pCloningMethod) {
                            Text("Gibson / HiFi").tag("gibson")
                            Text("Golden Gate").tag("golden_gate")
                            Text(c.t("双酶切连接", "Restriction")).tag("restriction_ligation")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                    fieldGroup(c.t("扩增聚合酶", "Polymerase")) {
                        Picker("", selection: $st.g2pPolymerase) {
                            Text("Q5 High-Fidelity").tag("Q5")
                            Text("Phusion HF").tag("Phusion")
                            Text("KAPA HiFi").tag("KAPA_HiFi")
                            Text("Taq").tag("Taq")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                }
                if st.g2pCloningMethod == "golden_gate" {
                    fieldGroup(c.t("Type IIS 限制酶", "Type IIS Enzyme")) {
                        Picker("", selection: $st.g2pGGEnzyme) {
                            Text("BsaI").tag("BsaI")
                            Text("BsmBI").tag("BsmBI")
                            Text("BbsI").tag("BbsI")
                            Text("Esp3I").tag("Esp3I")
                        }
                        .labelsHidden()
                        .frame(maxWidth: .infinity)
                    }
                }
                fieldGroup(c.t("构筑物名称（可选）", "Construct Name (Optional)")) {
                    TextField(c.t("留空自动按载体与基因命名", "Leave blank to auto-name"), text: $st.g2pConstructName)
                }
                Toggle(c.t("自动保存构筑物与血缘到当前项目", "Save assembled construct & lineage to active project"), isOn: $st.g2pSaveToProject)
                    .font(.callout)
                    .disabled(nav.pid.isEmpty)
            }
        }
    }

    private var mutagenesisForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            formCard {
                Text(c.t("阶段与模板", "Stage & Template")).font(.headline)
                fieldGroup(c.t("执行阶段", "Execution Stage")) {
                    ScrollableStringTabBar(options: [
                        ("design", c.t("仅设计 (A)", "Design Only")),
                        ("verify", c.t("仅验收 (B)", "Verify Only")),
                        ("full", c.t("完整联跑 (A+B)", "Full (A+B)")),
                    ], selection: $st.m2vStage)
                }

                if st.m2vStage != "verify" {
                    fieldGroup(c.t("模板来源", "Template Source")) {
                        ScrollableStringTabBar(options: [
                            ("project", c.t("当前项目序列", "Active Seq")),
                            ("preset_puc19", c.t("pUC19 演示骨架", "pUC19 Demo")),
                            ("inline", c.t("粘贴 DNA", "Inline DNA")),
                        ], selection: $st.m2vTemplateMode)
                    }
                    if st.m2vTemplateMode == "project" {
                        activeSequenceBanner
                    } else if st.m2vTemplateMode == "inline" {
                        fieldGroup(c.t("模板 DNA 序列", "Template DNA Sequence")) {
                            TextEditor(text: $st.m2vInlineSequence)
                                .font(.system(.callout, design: .monospaced))
                                .frame(height: 124)
                                .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                        }
                    }
                }
            }

            if st.m2vStage != "verify" {
                formCard {
                    Text(c.t("突变位点与引物策略", "Mutation Locus & Primer Strategy")).font(.headline)
                    HStack(spacing: 8) {
                        fieldGroup(c.t("起点 (0起)", "Start (0-based)")) {
                            TextField("120", text: $st.m2vStart)
                                .font(.system(.callout, design: .monospaced))
                        }
                        fieldGroup(c.t("终点 (半开)", "End (half-open)")) {
                            TextField("123", text: $st.m2vEnd)
                                .font(.system(.callout, design: .monospaced))
                        }
                        fieldGroup(c.t("替换碱基 (空=缺失)", "Replacement")) {
                            TextField("GCG", text: $st.m2vReplacement)
                                .font(.system(.callout, design: .monospaced))
                        }
                    }
                    HStack(spacing: 8) {
                        fieldGroup(c.t("引物设计策略", "Primer Strategy")) {
                            Picker("", selection: $st.m2vStrategy) {
                                Text(c.t("双策略 (Q5+QC)", "Both (Q5 + QC)")).tag("both")
                                Text("Q5 Back-to-Back").tag("back_to_back")
                                Text("Overlapping (QC)").tag("overlapping")
                            }
                            .labelsHidden()
                            .frame(maxWidth: .infinity)
                        }
                        fieldGroup(c.t("扩增聚合酶", "Polymerase")) {
                            Picker("", selection: $st.m2vPolymerase) {
                                Text("Q5 High-Fidelity").tag("Q5")
                                Text("Phusion HF").tag("Phusion")
                                Text("KAPA HiFi").tag("KAPA_HiFi")
                            }
                            .labelsHidden()
                            .frame(maxWidth: .infinity)
                        }
                    }
                    Toggle(c.t("保存预期突变体构筑物到当前项目", "Save expected mutant construct to active project"), isOn: $st.m2vSaveMutant)
                        .font(.callout)
                        .disabled(nav.pid.isEmpty)
                }
            }

            if st.m2vStage != "design" {
                formCard {
                    Text(c.t("阶段 B：回传测序证据", "Stage B: Returned Sequencing Evidence")).font(.headline)
                    fieldGroup(c.t("测序类型", "Evidence Type")) {
                        ScrollableStringTabBar(options: [
                            ("sanger", "Sanger (.ab1)"),
                            ("whole_plasmid", c.t("全质粒 (.fastq/.fasta)", "Whole Plasmid")),
                        ], selection: $st.m2vEvidenceMode)
                    }
                    if st.m2vEvidenceMode == "sanger" {
                        HStack {
                            Button(c.t("选择 Sanger .ab1 / FASTA…", "Choose Sanger .ab1 / FASTA…")) {
                                do { try c.pickPipelineSangerFiles(st) }
                                catch { st.errorText = error.localizedDescription }
                            }
                            Text(st.m2vSangerSummary.isEmpty ? c.t("未选择文件", "No files loaded") : st.m2vSangerSummary)
                                .font(.callout).foregroundStyle(.secondary).lineLimit(1)
                        }
                    } else {
                        HStack {
                            Button(c.t("加载全质粒 FASTQ/FASTA…", "Load Whole-Plasmid FASTQ/FASTA…")) {
                                do { try c.pickPipelineWholePlasmidFile(st) }
                                catch { st.errorText = error.localizedDescription }
                            }
                            Text(st.m2vWholePlasmidName.isEmpty ? c.t("未选择文件", "No file loaded") : st.m2vWholePlasmidName)
                                .font(.callout).foregroundStyle(.secondary).lineLimit(1)
                        }
                    }
                    Toggle(c.t("自动归档核验结果至 evidence_runs", "Archive verification to evidence_runs"), isOn: $st.m2vArchiveEvidence)
                        .font(.callout)
                        .disabled(nav.pid.isEmpty)
                }
            }
        }
    }

    private var qpcrForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            formCard {
                Text(c.t("阶段与目标基因", "Stage & Target Assay")).font(.headline)
                fieldGroup(c.t("执行阶段", "Execution Stage")) {
                    ScrollableStringTabBar(options: [
                        ("design", c.t("仅设计 (A)", "Design Only")),
                        ("qc", c.t("仅质控 (B)", "QC Only")),
                        ("full", c.t("完整联跑 (A+B)", "Full (A+B)")),
                    ], selection: $st.q2qStage)
                }

                if st.q2qStage != "qc" {
                    fieldGroup(c.t("检测项目名称", "Assay Name")) {
                        TextField(c.t("检测名称", "Assay name"), text: $st.q2qName)
                    }
                    fieldGroup(c.t("模板来源", "Template Source")) {
                        ScrollableStringTabBar(options: [
                            ("catalog", c.t("内置转录本", "Catalog mRNA")),
                            ("project", c.t("当前项目序列", "Active Seq")),
                            ("inline", c.t("自定义 DNA", "Inline DNA")),
                        ], selection: $st.q2qTemplateMode)
                    }
                    if st.q2qTemplateMode == "catalog" {
                        fieldGroup(c.t("参考转录本编号 (RefSeq)", "Catalog Accession")) {
                            TextField(c.t("如 NM_001101.5", "e.g. NM_001101.5"), text: $st.q2qCatalogAccession)
                                .font(.system(.callout, design: .monospaced))
                        }
                    } else if st.q2qTemplateMode == "project" {
                        activeSequenceBanner
                    } else {
                        fieldGroup(c.t("自定义 DNA / cDNA 序列", "Custom DNA / cDNA Sequence")) {
                            TextEditor(text: $st.q2qInlineSequence)
                                .font(.system(.callout, design: .monospaced))
                                .frame(height: 120)
                                .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                        }
                    }
                }
            }

            if st.q2qStage != "qc" {
                formCard {
                    Text(c.t("扩增子与特异性参数", "Amplicon & Specificity Parameters")).font(.headline)
                    HStack(spacing: 8) {
                        fieldGroup(c.t("最小产物 (bp)", "Min Amplicon (bp)")) {
                            TextField("75", text: $st.q2qProductMin)
                                .font(.system(.callout, design: .monospaced))
                        }
                        fieldGroup(c.t("最大产物 (bp)", "Max Amplicon (bp)")) {
                            TextField("180", text: $st.q2qProductMax)
                                .font(.system(.callout, design: .monospaced))
                        }
                    }
                    HStack(spacing: 14) {
                        Toggle(c.t("跨外显子接头", "Exon junction"), isOn: $st.q2qRequireExonJunction).font(.callout)
                        Toggle(c.t("设计 TaqMan 探针", "TaqMan probe"), isOn: $st.q2qPickProbe).font(.callout)
                    }
                    fieldGroup(c.t("本地 BLAST+ 参考版本 ID（可选）", "Local BLAST+ Release ID (Optional)")) {
                        TextField(c.t("留空跳过脱靶筛查", "Leave blank to skip"), text: $st.q2qReleaseId)
                            .font(.system(.callout, design: .monospaced))
                    }
                    Toggle(c.t("保存首选引物对到当前项目", "Save top primer pair to active project"), isOn: $st.q2qSavePair)
                        .font(.callout)
                        .disabled(nav.pid.isEmpty)
                }
            }

            if st.q2qStage != "design" {
                formCard {
                    Text(c.t("阶段 B：实测板与熔解曲线", "Stage B: Measured Plate & Melt Curves")).font(.headline)
                    fieldGroup(c.t("实测数据格式", "Plate Data Format")) {
                        ScrollableStringTabBar(options: [
                            ("json", "JSON"),
                            ("xlsx", "Excel .xlsx"),
                            ("rdml", "RDML .rdml"),
                        ], selection: $st.q2qPlateSource)
                    }
                    if st.q2qPlateSource == "json" {
                        TextEditor(text: $st.q2qPlateJSON)
                            .font(.system(.callout, design: .monospaced))
                            .frame(height: 112)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                    } else if st.q2qPlateSource == "xlsx" {
                        HStack {
                            Button(c.t("选择 .xlsx…", "Choose .xlsx…")) {
                                do { try c.pickPipelineBinaryFile(st, kind: "xlsx") }
                                catch { st.errorText = error.localizedDescription }
                            }
                            Text(st.q2qXlsxFilename.isEmpty ? c.t("未选择", "None") : st.q2qXlsxFilename).font(.callout).foregroundStyle(.secondary)
                        }
                        TextEditor(text: $st.q2qXlsxMappingJSON)
                            .font(.system(.callout, design: .monospaced))
                            .frame(height: 84)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                    } else {
                        HStack {
                            Button(c.t("选择 .rdml…", "Choose .rdml…")) {
                                do { try c.pickPipelineBinaryFile(st, kind: "rdml") }
                                catch { st.errorText = error.localizedDescription }
                            }
                            Text(st.q2qRdmlFilename.isEmpty ? c.t("未选择", "None") : st.q2qRdmlFilename).font(.callout).foregroundStyle(.secondary)
                        }
                        TextEditor(text: $st.q2qRdmlSelectionJSON)
                            .font(.system(.callout, design: .monospaced))
                            .frame(height: 84)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.secondary.opacity(0.28), lineWidth: 1))
                    }
                    HStack {
                        Button(c.t("加载熔解曲线 JSON（可选）…", "Load Melt Curves JSON (opt.)…")) {
                            do { try c.pickPipelineBinaryFile(st, kind: "melt") }
                            catch { st.errorText = error.localizedDescription }
                        }
                        Spacer()
                    }
                    Toggle(c.t("严格定量门禁（缺少参考/校准组时报错）", "Require strict quantification (fail if reference/calibrator missing)"), isOn: $st.q2qRequireQuantification)
                        .font(.callout)
                    Toggle(c.t("熔解曲线按温度自动排序", "Sort melt curve points by temperature"), isOn: $st.q2qSortMeltByTemp)
                        .font(.callout)
                    Toggle(c.t("归档实测数据并生成冻结报告", "Archive measured run & create frozen report"), isOn: $st.q2qArchiveAndReport)
                        .font(.callout)
                        .disabled(nav.pid.isEmpty)
                }
            }
        }
    }

    private var pipelineEmptyPreview: some View {
        let info = activePipelineBlueprint()
        return VStack(spacing: 18) {
            Spacer(minLength: 12)
            VStack(spacing: 8) {
                Image(systemName: info.icon)
                    .font(.system(size: 32, weight: .light))
                    .foregroundStyle(.blue)
                    .padding(12)
                    .background(Color.blue.opacity(0.12), in: Circle())
                Text(info.title)
                    .font(.title3.bold())
                    .multilineTextAlignment(.center)
                Text(info.subtitle)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 440)
            }

            VStack(alignment: .leading, spacing: 8) {
                ForEach(Array(info.stages.enumerated()), id: \.offset) { idx, stage in
                    HStack(alignment: .top, spacing: 10) {
                        Text("\(idx + 1)")
                            .font(.system(.subheadline, design: .rounded).bold())
                            .foregroundStyle(.white)
                            .frame(width: 24, height: 24)
                            .background(Color.blue.opacity(0.85), in: Circle())
                        VStack(alignment: .leading, spacing: 2) {
                            Text(stage.name)
                                .font(.callout.bold())
                            Text(stage.detail)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, 12).padding(.vertical, 9)
                    .background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 8))
                }
            }
            .frame(maxWidth: 480)

            HStack(spacing: 8) {
                ForEach(info.artifacts, id: \.self) { tag in
                    Label(tag, systemImage: "doc.badge.gearshape")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 9).padding(.vertical, 4)
                        .background(Color.secondary.opacity(0.12), in: Capsule())
                }
            }

            Text(c.t("确认左侧参数后，点击左下角「一键运行流水线」即可在此查看实时校验清单与导出报告。",
                     "Review parameters on the left and click Run Pipeline below to view live checklists and export reports."))
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 430)

            Spacer(minLength: 12)
        }
        .padding(22)
    }

    private func activePipelineBlueprint() -> (icon: String, title: String, subtitle: String, stages: [(name: String, detail: String)], artifacts: [String]) {
        if st.activePipeline == "gene-to-plasmid" {
            return (
                icon: "wand.and.stars",
                title: c.t("基因 → 表达质粒全自动流水线", "Gene → Expression Plasmid Pipeline"),
                subtitle: c.t("从蛋白/CDS 出发，一次性串联密码子优化、无缝克隆引物设计与湿实验配液程序。",
                              "End-to-end codon optimization, vector cloning design, and wet-lab prep from protein or CDS."),
                stages: [
                    (c.t("密码子优化与 5′ 发夹控制", "Codon Optimization & 5′ Hairpin Control"),
                     c.t("按所选宿主密码子偏好均衡 50 bp 滑窗 GC%，自动附加 N/C 端融合标签并避开酶切位点。",
                         "Balances 50 bp sliding GC% for the chosen host, appends N/C tags, and removes forbidden cut sites.")),
                    (c.t("载体克隆组装与保真度校验", "Vector Cloning & Fidelity Verification"),
                     c.t("生成 Gibson / Golden Gate / 双酶切扩增引物，自动校核同框翻译与最终环状质粒序列。",
                         "Generates Gibson, Golden Gate, or restriction primers and verifies reading frame & final plasmid.")),
                    (c.t("湿实验配液单与热循环程序", "Wet-Lab Master Mix & Cycling Program"),
                     c.t("按聚合酶体系计算退火温度 Ta、PCR 预混体积、组装摩尔比加样及引物复溶体积。",
                         "Calculates polymerase-calibrated Ta, PCR master mix, assembly molar ratios, and oligo resuspension.")),
                    (c.t("汇总引物订购单与 RUO 报告", "Aggregated Oligos & RUO Report"),
                     c.t("一键保存构筑物与血缘到当前项目，支持导出 HTML / JSON / 引物 CSV 交付包。",
                         "Saves construct lineage to the project and exports HTML, JSON, and oligo order CSV.")),
                ],
                artifacts: [c.t("HTML 报告", "HTML Report"), c.t("引物 CSV", "Primers CSV"), c.t("构筑物血缘", "Lineage")]
            )
        } else if st.activePipeline == "mutagenesis-to-verify" {
            return (
                icon: "arrow.triangle.2.circlepath",
                title: c.t("定点突变设计 → 测序验收闭环", "Site-Directed Mutagenesis → Verification"),
                subtitle: c.t("串联点突变/缺失引物设计（阶段 A）与回传 Sanger / 全质粒测序自动核验（阶段 B）。",
                              "Chains mutagenesis primer design (Stage A) with Sanger or whole-plasmid verification (Stage B)."),
                stages: [
                    (c.t("阶段 A · 突变位点与蛋白效应模拟", "Stage A · Locus Edit & Protein Impact"),
                     c.t("在模板坐标区间构建预期突变构筑物，自动校验编码框、错义/无义/缺失蛋白变化。",
                         "Constructs the expected mutant template and verifies reading frame & amino acid consequences.")),
                    (c.t("阶段 A · Q5 背靠背 / QuikChange 引物", "Stage A · Q5 Back-to-Back / QuikChange Primers"),
                     c.t("同时给出聚合酶校正 Tm、发夹/二聚体评估以及标准 PCR 扩增与 DpnI 消化配液。",
                         "Generates polymerase-adjusted primers with hairpin/dimer QC plus PCR & DpnI protocol.")),
                    (c.t("阶段 B · Sanger (.ab1) / 全质粒核验", "Stage B · Sanger (.ab1) / Whole-Plasmid Verify"),
                     c.t("自动质量修剪、环状原点旋转对齐，核查目标突变是否 100% 命中且骨架无非预期变异。",
                         "Performs Mott trimming, circular origin alignment, target confirmation, and off-target mutation scan.")),
                    (c.t("证据归档与验收汇总报告", "Evidence Archiving & Summary Report"),
                     c.t("将验收结论归档至项目 evidence_runs，并导出完整可追溯的 RUO HTML/JSON/CSV 报告。",
                         "Archives results to evidence_runs and exports traceable RUO HTML/JSON/CSV reports.")),
                ],
                artifacts: [c.t("突变引物表", "Mutant Oligos"), c.t("测序验收单", "Verify Report"), c.t("证据归档", "Evidence")]
            )
        } else {
            return (
                icon: "chart.xyaxis.line",
                title: c.t("qPCR 检测设计 → 实测板质控闭环", "qPCR Assay Design → Plate QC Pipeline"),
                subtitle: c.t("从参考转录本或 DNA 出发，自动设计跨外显子 qPCR 引物/探针并串联 MIQE 风格实测质控。",
                              "Designs exon-spanning qPCR primers/probes and runs MIQE-style measured plate & melt-curve QC."),
                stages: [
                    (c.t("阶段 A · 跨外显子 qPCR 引物 / 探针设计", "Stage A · Exon-Spanning Primers & Probe"),
                     c.t("优先跨剪接接头防止 gDNA 干扰，严格控制短扩增子区间与可选 TaqMan 内部探针。",
                         "Prioritizes splice junctions against gDNA with tight amplicon bounds and optional TaqMan probe.")),
                    (c.t("阶段 A · 本地 BLAST+ 特异性筛查", "Stage A · Local BLAST+ Specificity Screen"),
                     c.t("如指定本地参考库版本，自动校验非靶标结合与脱靶扩增风险，输出排序优选引物对。",
                         "Screens against your local BLAST+ reference when provided to flag off-target amplicons.")),
                    (c.t("阶段 B · 标准曲线效率与复孔质控", "Stage B · Standard Curve & Replicate QC"),
                     c.t("解析 JSON / Excel / RDML 实测板，计算扩增效率 E%、决定系数 R²、NTC 污染与复孔 SD。",
                         "Parses JSON, Excel, or RDML plates to compute efficiency E%, R², NTC checks, and replicate SD.")),
                    (c.t("阶段 B · 熔解峰核查与冻结报告", "Stage B · Melt-Curve QC & Frozen Report"),
                     c.t("检查单峰特异性熔解曲线，自动归档实测批次并生成可导出 HTML/JSON/CSV 交付报告。",
                         "Audits single-peak melt specificity, archives the run, and builds exportable RUO reports.")),
                ],
                artifacts: [c.t("qPCR 引物/探针", "qPCR Assay"), c.t("效率 / R² 质控", "MIQE QC"), c.t("冻结报告", "Frozen Report")]
            )
        }
    }

    private var pipelineResultView: some View {
        let overall = str(st.result, "overall_status")
        let steps = st.result["steps"] as? [Object] ?? []
        let primers = st.result["order_primers"] as? [Object] ?? []
        let warnings = st.result["warnings"] as? [String] ?? []
        let statusColor: Color = overall == "ok" ? DesignTokens.statusPass : (overall == "failed" ? DesignTokens.statusError : DesignTokens.statusWarn)

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(overall.uppercased())
                    .font(.callout.bold())
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(statusColor.opacity(0.18))
                    .foregroundStyle(statusColor)
                    .clipShape(Capsule())
                Text(str(st.result, "pipeline")).font(.headline)
                Spacer()
                Text(c.t("仅供研究 · 验证状态：", "RUO · Validation: ") + str(st.result, "validation"))
                    .font(.subheadline).foregroundStyle(.secondary)
            }

            Text(str(st.result, "summary_text"))
                .font(.callout)
                .textSelection(.enabled)

            HStack(spacing: 8) {
                Button(c.t("导出 HTML 报告…", "Export HTML…")) {
                    do { try c.exportPipelineArtifact(st, format: "html") }
                    catch { st.errorText = error.localizedDescription }
                }
                Button(c.t("导出 JSON…", "Export JSON…")) {
                    do { try c.exportPipelineArtifact(st, format: "json") }
                    catch { st.errorText = error.localizedDescription }
                }
                if !str(st.result, "primers_csv").isEmpty {
                    Button(c.t("导出引物 CSV…", "Export Primers CSV…")) {
                        do { try c.exportPipelineArtifact(st, format: "csv") }
                        catch { st.errorText = error.localizedDescription }
                    }
                }
                Spacer()
            }
            if !st.exportNotice.isEmpty {
                Text(st.exportNotice).font(.callout).foregroundStyle(DesignTokens.statusPass)
            }

            Divider()
            Text(c.t("步骤校验清单", "Step Verification Checklist")).font(.headline)
            ForEach(Array(steps.enumerated()), id: \.offset) { idx, step in
                let stStr = str(step, "status")
                let icon = stStr == "ok" ? "checkmark.circle.fill"
                    : (stStr == "failed" ? "xmark.octagon.fill"
                       : (stStr == "skipped" ? "minus.circle" : "exclamationmark.triangle.fill"))
                let col: Color = stStr == "ok" ? DesignTokens.statusPass : (stStr == "failed" ? DesignTokens.statusError : (stStr == "skipped" ? .secondary : DesignTokens.statusWarn))
                HStack(alignment: .top, spacing: 8) {
                    Image(systemName: icon).foregroundStyle(col)
                        .instantTooltip("\(str(step, "title")) (\(stStr)): \(str(step, "summary"))", owner: "pipeline-step-\(idx)")
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(str(step, "title")).font(.headline)
                            Text(stStr).font(.subheadline).foregroundStyle(col)
                        }
                        Text(str(step, "summary")).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                    }
                }
                .padding(6)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.secondary.opacity(0.06))
                .clipShape(RoundedRectangle(cornerRadius: 6))
            }

            if !primers.isEmpty {
                Divider()
                Text(c.t("汇总引物清单（\(primers.count) 条）", "Aggregated Oligo Order List (\(primers.count))"))
                    .font(.headline)
                ForEach(Array(primers.enumerated()), id: \.offset) { _, p in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(str(p, "name")).font(.callout.bold())
                            Text(str(p, "role")).font(.subheadline).foregroundStyle(.secondary)
                            Spacer()
                            if let tm = (p["annealing_tm_c"] as? Double) ?? (p["tm_c"] as? Double) {
                                Text(String(format: "Tm %.1f °C", tm)).font(.subheadline.monospaced())
                            }
                        }
                        Text(str(p, "sequence"))
                            .font(.system(.subheadline, design: .monospaced))
                            .textSelection(.enabled)
                    }
                    .padding(6)
                    .background(Color.blue.opacity(0.05))
                    .clipShape(RoundedRectangle(cornerRadius: 5))
                }
            }

            if !warnings.isEmpty {
                Divider()
                Text(c.t("告警与质控提示", "Warnings & QC Notices")).font(.headline).foregroundStyle(DesignTokens.statusWarn)
                ForEach(warnings, id: \.self) { w in
                    Text("• " + w).font(.callout.monospaced()).foregroundStyle(DesignTokens.statusWarn)
                }
            }
        }
    }
}
