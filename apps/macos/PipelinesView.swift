import AppKit
import Foundation
import SwiftUI

@MainActor final class PipelinesState: ObservableObject {
    @Published var activePipeline = "gene-to-plasmid"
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

    func reset() {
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
        } else if kind == "melt", let text = String(data: raw, encoding: .utf8) {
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
        st.running = true
        st.errorText = ""
        st.exportNotice = ""
        defer { st.running = false }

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
            st.result = res
            if st.g2pSaveToProject && !pid.isEmpty {
                nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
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
            st.result = res
            if !pid.isEmpty {
                nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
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
        st.result = res
        if !pid.isEmpty {
            try await loadEvidence()
            design.reports = items(try await api("/projects/" + pid + "/reports"))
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

            Divider()

            HSplitView {
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if st.activePipeline == "gene-to-plasmid" {
                            geneToPlasmidForm
                        } else if st.activePipeline == "mutagenesis-to-verify" {
                            mutagenesisForm
                        } else {
                            qpcrForm
                        }

                        Divider()
                        HStack {
                            Button {
                                Task {
                                    do { try await c.runActivePipeline(st) }
                                    catch { st.errorText = error.localizedDescription }
                                }
                            } label: {
                                Label(
                                    st.running ? c.t("正在执行流水线…", "Running pipeline…") : c.t("一键运行流水线", "Run Pipeline"),
                                    systemImage: "play.fill"
                                )
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(st.running || !c.ready)

                            if st.running { ProgressView().controlSize(.small) }
                            Spacer()
                        }

                        if !st.errorText.isEmpty {
                            Text(st.errorText)
                                .font(.callout)
                                .foregroundStyle(.red)
                                .textSelection(.enabled)
                        }
                    }.padding(10).frame(minWidth: 0, maxWidth: .infinity, alignment: .topLeading)
                }
                .frame(minWidth: 300, idealWidth: 350, maxWidth: 420, maxHeight: .infinity, alignment: .topLeading)
                .clipped()

                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if st.result.isEmpty {
                            Text(c.t("在左侧配置参数后点击「一键运行流水线」，此处将实时展示每步校验状态、引物订购表、配液/核验指标并支持导出 HTML/JSON/CSV 报告。",
                                     "Configure parameters on the left and click Run Pipeline to view step-by-step verification status, oligo order sheets, wet-lab/QC metrics, and export HTML/JSON/CSV reports."))
                                .foregroundStyle(.secondary)
                                .padding()
                        } else {
                            pipelineResultView
                        }
                    }.padding(10).frame(minWidth: 0, maxWidth: .infinity, alignment: .topLeading)
                }
                .frame(minWidth: 360, idealWidth: 500, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .layoutPriority(1)
                .clipped()
            }
        }
        .padding(14)
        .frame(minWidth: 780, idealWidth: 900, minHeight: 580, idealHeight: 650, alignment: .topLeading)
        .clipped()
    }

    private var geneToPlasmidForm: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("目标基因与表达宿主", "Target Gene & Expression Host")).font(.headline)
            HStack {
                TextField(c.t("基因名称", "Gene name"), text: $st.g2pGeneName)
                Picker(c.t("输入类型", "Input"), selection: $st.g2pInputMode) {
                    Text(c.t("蛋白序列", "Protein")).tag("protein")
                    Text("DNA CDS").tag("dna_cds")
                }.frame(width: 150)
            }
            TextEditor(text: $st.g2pSequence)
                .font(.system(.callout, design: .monospaced))
                .frame(height: 82)
                .border(Color.secondary.opacity(0.25))
            HStack {
                Picker(c.t("宿主", "Host"), selection: $st.g2pHost) {
                    Text("E. coli").tag("ecoli")
                    Text("Yeast").tag("yeast")
                    Text("Human").tag("human")
                    Text("Mouse").tag("mouse")
                    Text("CHO").tag("cho")
                }
                Picker(c.t("N端标签", "N-Tag"), selection: $st.g2pNTag) {
                    Text(c.t("无", "None")).tag("none")
                    Text("6xHis").tag("his6")
                    Text("GS-6xHis").tag("gs_his6")
                    Text("FLAG").tag("flag")
                    Text("HA").tag("ha")
                    Text("Myc").tag("myc")
                    Text("Strep").tag("strep")
                }
                Picker(c.t("C端标签", "C-Tag"), selection: $st.g2pCTag) {
                    Text(c.t("无", "None")).tag("none")
                    Text("6xHis").tag("his6")
                    Text("FLAG").tag("flag")
                    Text("HA").tag("ha")
                    Text("Strep").tag("strep")
                }
            }
            Divider()
            Text(c.t("载体与克隆策略", "Vector & Cloning Strategy")).font(.headline)
            Text(c.t("载体来源", "Vector Source")).font(.callout).foregroundStyle(.secondary)
            ScrollableStringTabBar(options: [
                ("preset", c.t("内置经典载体", "Preset Vector")),
                ("project", c.t("当前项目序列", "Active Project")),
            ], selection: $st.g2pVectorMode)
            if st.g2pVectorMode == "preset" {
                Picker(c.t("内置载体", "Preset"), selection: $st.g2pVectorPreset) {
                    Text("pET-28a(+) (E. coli T7)").tag("pet28a")
                    Text("pUC19 (Cloning)").tag("puc19")
                    Text("pcDNA3.1(+) (Mammalian)").tag("pcdna31")
                    Text("pU6-EF1a-CRISPR").tag("pu6_ef1a_crispr")
                }
            } else {
                Text(nav.sid.isEmpty
                     ? c.t("尚未在主窗口打开载体序列", "No sequence selected in main window")
                     : c.t("当前载体：", "Active vector: ") + str(nav.sequence, "name"))
                    .font(.callout).foregroundStyle(.secondary)
            }
            HStack {
                Picker(c.t("克隆方式", "Method"), selection: $st.g2pCloningMethod) {
                    Text("Gibson / HiFi").tag("gibson")
                    Text("Golden Gate").tag("golden_gate")
                    Text(c.t("酶切连接", "Restriction")).tag("restriction_ligation")
                }
                if st.g2pCloningMethod == "golden_gate" {
                    Picker(c.t("酶", "Enzyme"), selection: $st.g2pGGEnzyme) {
                        Text("BsaI").tag("BsaI")
                        Text("BsmBI").tag("BsmBI")
                        Text("BbsI").tag("BbsI")
                        Text("Esp3I").tag("Esp3I")
                    }.frame(width: 120)
                }
                Picker(c.t("聚合酶", "Poly"), selection: $st.g2pPolymerase) {
                    Text("Q5").tag("Q5")
                    Text("Phusion").tag("Phusion")
                    Text("KAPA HiFi").tag("KAPA_HiFi")
                    Text("Taq").tag("Taq")
                }.frame(width: 120)
            }
            TextField(c.t("构筑物名称（可选）", "Construct name (optional)"), text: $st.g2pConstructName)
            Toggle(c.t("自动保存构筑物与血缘到当前项目", "Save assembled construct & lineage to active project"), isOn: $st.g2pSaveToProject)
                .disabled(nav.pid.isEmpty)
        }
    }

    private var mutagenesisForm: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("阶段与模板", "Stage & Template")).font(.headline)
            Text(c.t("执行阶段", "Execution Stage")).font(.callout).foregroundStyle(.secondary)
            ScrollableStringTabBar(options: [
                ("design", c.t("仅设计 (A)", "Design Only")),
                ("verify", c.t("仅验收 (B)", "Verify Only")),
                ("full", c.t("完整联跑 (A+B)", "Full (A+B)")),
            ], selection: $st.m2vStage)

            if st.m2vStage != "verify" {
                Text(c.t("模板来源", "Template Source")).font(.callout).foregroundStyle(.secondary)
                ScrollableStringTabBar(options: [
                    ("project", c.t("当前项目序列", "Active Seq")),
                    ("preset_puc19", "pUC19"),
                    ("inline", c.t("粘贴 DNA", "Inline DNA")),
                ], selection: $st.m2vTemplateMode)
                if st.m2vTemplateMode == "inline" {
                    TextEditor(text: $st.m2vInlineSequence)
                        .font(.system(.callout, design: .monospaced))
                        .frame(height: 64)
                        .border(Color.secondary.opacity(0.25))
                }
                HStack {
                    TextField(c.t("起点 (0-based)", "Start"), text: $st.m2vStart)
                    TextField(c.t("终点 (半开)", "End"), text: $st.m2vEnd)
                    TextField(c.t("替换碱基", "Replacement"), text: $st.m2vReplacement)
                }
                HStack {
                    Picker(c.t("引物策略", "Strategy"), selection: $st.m2vStrategy) {
                        Text(c.t("双策略", "Both")).tag("both")
                        Text("Q5 Back-to-Back").tag("back_to_back")
                        Text("Overlapping").tag("overlapping")
                    }
                    Picker(c.t("聚合酶", "Poly"), selection: $st.m2vPolymerase) {
                        Text("Q5").tag("Q5")
                        Text("Phusion").tag("Phusion")
                        Text("KAPA HiFi").tag("KAPA_HiFi")
                    }.frame(width: 120)
                }
                Toggle(c.t("保存预期突变体构筑物到当前项目", "Save expected mutant construct to active project"), isOn: $st.m2vSaveMutant)
                    .disabled(nav.pid.isEmpty)
            }

            if st.m2vStage != "design" {
                Divider()
                Text(c.t("阶段 B：回传测序证据", "Stage B: Returned Sequencing Evidence")).font(.headline)
                Text(c.t("测序类型", "Evidence Type")).font(.callout).foregroundStyle(.secondary)
                ScrollableStringTabBar(options: [
                    ("sanger", "Sanger (.ab1)"),
                    ("whole_plasmid", c.t("全质粒 (.fastq/.fasta)", "Whole Plasmid")),
                ], selection: $st.m2vEvidenceMode)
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
                    .disabled(nav.pid.isEmpty)
            }
        }
    }

    private var qpcrForm: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("阶段与目标基因", "Stage & Target Assay")).font(.headline)
            Text(c.t("执行阶段", "Execution Stage")).font(.callout).foregroundStyle(.secondary)
            ScrollableStringTabBar(options: [
                ("design", c.t("仅设计 (A)", "Design Only")),
                ("qc", c.t("仅质控 (B)", "QC Only")),
                ("full", c.t("完整联跑 (A+B)", "Full (A+B)")),
            ], selection: $st.q2qStage)

            if st.q2qStage != "qc" {
                TextField(c.t("检测名称", "Assay name"), text: $st.q2qName)
                Text(c.t("模板来源", "Template Source")).font(.callout).foregroundStyle(.secondary)
                ScrollableStringTabBar(options: [
                    ("catalog", c.t("内置转录本", "Catalog mRNA")),
                    ("project", c.t("当前项目序列", "Active Seq")),
                    ("inline", c.t("自定义 DNA", "Inline DNA")),
                ], selection: $st.q2qTemplateMode)
                if st.q2qTemplateMode == "catalog" {
                    TextField(c.t("参考转录本编号（如 NM_001101.5）", "Catalog accession (e.g. NM_001101.5)"), text: $st.q2qCatalogAccession)
                } else if st.q2qTemplateMode == "inline" {
                    TextEditor(text: $st.q2qInlineSequence)
                        .font(.system(.callout, design: .monospaced))
                        .frame(height: 60)
                        .border(Color.secondary.opacity(0.25))
                }
                HStack {
                    TextField(c.t("最小产物 bp", "Min bp"), text: $st.q2qProductMin)
                    TextField(c.t("最大产物 bp", "Max bp"), text: $st.q2qProductMax)
                }
                HStack {
                    Toggle(c.t("跨外显子接头", "Exon junction"), isOn: $st.q2qRequireExonJunction)
                    Toggle(c.t("设计 TaqMan 探针", "TaqMan probe"), isOn: $st.q2qPickProbe)
                }
                TextField(c.t("本地 BLAST+ 参考版本 ID（可选）", "Local BLAST+ release_id (optional)"), text: $st.q2qReleaseId)
                Toggle(c.t("保存首选引物对到当前项目", "Save top primer pair to active project"), isOn: $st.q2qSavePair)
                    .disabled(nav.pid.isEmpty)
            }

            if st.q2qStage != "design" {
                Divider()
                Text(c.t("阶段 B：实测板与熔解曲线", "Stage B: Measured Plate & Melt Curves")).font(.headline)
                Text(c.t("实测数据格式", "Plate Data Format")).font(.callout).foregroundStyle(.secondary)
                ScrollableStringTabBar(options: [
                    ("json", "JSON"),
                    ("xlsx", "Excel .xlsx"),
                    ("rdml", "RDML .rdml"),
                ], selection: $st.q2qPlateSource)
                if st.q2qPlateSource == "json" {
                    TextEditor(text: $st.q2qPlateJSON)
                        .font(.system(.callout, design: .monospaced))
                        .frame(height: 70)
                        .border(Color.secondary.opacity(0.25))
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
                        .frame(height: 54)
                        .border(Color.secondary.opacity(0.25))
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
                        .frame(height: 54)
                        .border(Color.secondary.opacity(0.25))
                }
                HStack {
                    Button(c.t("加载熔解曲线 JSON（可选）…", "Load Melt Curves JSON (opt.)…")) {
                        do { try c.pickPipelineBinaryFile(st, kind: "melt") }
                        catch { st.errorText = error.localizedDescription }
                    }
                    Spacer()
                }
                Toggle(c.t("归档实测数据并生成冻结报告", "Archive measured run & create frozen report"), isOn: $st.q2qArchiveAndReport)
                    .disabled(nav.pid.isEmpty)
            }
        }
    }

    private var pipelineResultView: some View {
        let overall = str(st.result, "overall_status")
        let steps = st.result["steps"] as? [Object] ?? []
        let primers = st.result["order_primers"] as? [Object] ?? []
        let warnings = st.result["warnings"] as? [String] ?? []
        let statusColor: Color = overall == "ok" ? .green : (overall == "failed" ? .red : .orange)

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
                Text("RUO · validation: " + str(st.result, "validation"))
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
                Toggle(c.t("原始 JSON", "Raw JSON"), isOn: $st.showRawJSON).toggleStyle(.checkbox)
            }
            if !st.exportNotice.isEmpty {
                Text(st.exportNotice).font(.callout).foregroundStyle(.green)
            }

            Divider()
            Text(c.t("步骤校验清单", "Step Verification Checklist")).font(.headline)
            ForEach(Array(steps.enumerated()), id: \.offset) { idx, step in
                let stStr = str(step, "status")
                let icon = stStr == "ok" ? "checkmark.circle.fill"
                    : (stStr == "failed" ? "xmark.octagon.fill"
                       : (stStr == "skipped" ? "minus.circle" : "exclamationmark.triangle.fill"))
                let col: Color = stStr == "ok" ? .green : (stStr == "failed" ? .red : (stStr == "skipped" ? .secondary : .orange))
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
                Text(c.t("告警与质控提示", "Warnings & QC Notices")).font(.headline).foregroundStyle(.orange)
                ForEach(warnings, id: \.self) { w in
                    Text("• " + w).font(.callout.monospaced()).foregroundStyle(.orange)
                }
            }

            if st.showRawJSON {
                Divider()
                let clean: Object = st.result.filter { $0.key != "report_html" }
                Text(pretty(clean))
                    .font(.system(.subheadline, design: .monospaced))
                    .textSelection(.enabled)
            }
        }
    }
}
