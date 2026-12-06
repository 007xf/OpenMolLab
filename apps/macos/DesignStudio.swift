import AppKit
import Foundation
import SwiftUI

enum StudioTab: String, CaseIterable, Identifiable {
    case thermoPCR, workflows, orfDigest, cloning, codon, crispr, wetlab, msa, library, specialized
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .thermoPCR: return lang == .en ? "Thermo & PCR" : "热力学与 PCR"
        case .workflows: return lang == .en ? "Primer Workflows" : "专业引物"
        case .orfDigest: return lang == .en ? "ORF & Digest" : "ORF 与酶切"
        case .cloning: return lang == .en ? "Cloning" : "分子克隆"
        case .codon: return lang == .en ? "Codon & Synth" : "密码子与合成"
        case .crispr: return "CRISPR"
        case .wetlab: return lang == .en ? "Wetlab Mix" : "湿实验配液"
        case .msa: return lang == .en ? "MSA" : "多序列比对"
        case .library: return lang == .en ? "Primer Library" : "引物库"
        case .specialized: return lang == .en ? "Epi / Iso / RNA" : "表观/等温/RNA"
        }
    }
}

@MainActor final class DesignStudioState: ObservableObject {
    @Published var tab: StudioTab = .thermoPCR

    @Published var oligoF = ""
    @Published var oligoR = ""
    @Published var oligoP = ""
    @Published var tempC = "37"
    @Published var thermoPoly = "standard"
    @Published var thermoDmso = "0"
    @Published var pcrMaxMismatch = "0"
    @Published var pcrProductMax = "5000"
    @Published var thermoResult: Object = [:]
    @Published var pcrResult: Object = [:]
    @Published var thermoOutput = ""

    @Published var orfMinAA = "30"
    @Published var orfs: [Object] = []
    @Published var proteinInput = ""
    @Published var proteinPH = "7.4"
    @Published var proteinProps: Object = [:]
    @Published var sdsBands: [(label: String, kda: Double)] = []
    @Published var restUnique = true
    @Published var restTypeIIS = false
    @Published var restMinLen = "6"
    @Published var restDigestInput = ""
    @Published var restSites: [Object] = []
    @Published var digestFragments: [Object] = []
    @Published var digestSummary = ""

    @Published var cloningKind = "gibson"
    @Published var cloneParts: [(name: String, sequenceID: String?, rawSeq: String)] = []
    @Published var customPartName = "Insert"
    @Published var customPartSeq = ""
    @Published var cloneCircular = true
    @Published var gibsonAdaptive = true
    @Published var gibsonTargetOverlapTm = "54"
    @Published var gibsonOverlap = "24"
    @Published var ggEnzyme = "BsaI"
    @Published var ggMode = "scarred"
    @Published var ggOptCount = "6"
    @Published var cloneTm = "60"
    @Published var constructName = ""
    @Published var saveConstruct = true
    @Published var cloningResult: Object = [:]
    @Published var cloningOutput = ""

    @Published var rcVectorID = ""
    @Published var rcVectorName = ""
    @Published var rcVectorRaw = ""
    @Published var rcInsertID = ""
    @Published var rcInsertName = ""
    @Published var rcInsertRaw = ""
    @Published var rcEnzyme5 = ""
    @Published var rcEnzyme3 = ""
    @Published var rcVectorCdsStart = ""
    @Published var rcVectorCdsEnd = ""
    @Published var rcAutoFixFrame = false

    @Published var mutStart = "30"
    @Published var mutEnd = "33"
    @Published var mutReplacement = "GCG"
    @Published var mutStrategy = "both"
    @Published var mutCdsStart = ""
    @Published var mutCdsEnd = ""

    @Published var codonInput = ""
    @Published var codonInputIsDNA = false
    @Published var codonHost = "ecoli"
    @Published var codonSolver = "dp_sa"
    @Published var codonAvoid = "BsaI,EcoRI,BamHI"
    @Published var codonGcMin = "45"
    @Published var codonGcMax = "55"
    @Published var codonOpt5pHairpin = true
    @Published var codonIncludeStop = true
    @Published var codonName = ""
    @Published var codonResult: Object = [:]
    @Published var synthResult: Object = [:]
    @Published var codonOutput = ""

    @Published var crisprNuclease = "SpCas9"
    @Published var crisprTracr = "Chen2013"
    @Published var crisprVector = "px330_bbsi"
    @Published var crisprFilterTTTT = true
    @Published var crisprScreenBlast = false
    @Published var crisprGuides: [Object] = []
    @Published var crisprSummary = ""

    @Published var wetlabMode = "pcr"
    @Published var wlPoly = "Q5"
    @Published var wlFwd = ""
    @Published var wlRev = ""
    @Published var wlAmpLen = "1000"
    @Published var wlRxnVol = "25"
    @Published var wlRxnCount = "4"
    @Published var wlExtra = "1"
    @Published var wlGCEnhancer = false
    @Published var wlDmso = "0"

    @Published var wlAsmMethod = "gibson"
    @Published var wlVecLen = "3000"
    @Published var wlVecConc = "50"
    @Published var wlVecMass = "50"
    @Published var wlInsLines = "Insert1,1000,40,2.0"
    @Published var wlAsmVol = "20"

    @Published var wlOligoLines = "Primer_F,ATGGCTAGCAAAGGAGAAGA,25\nPrimer_R,TTATTTGTATAGTTCATCCA,25"
    @Published var wlStockUM = "100"
    @Published var wlWorkUM = "10"
    @Published var wlVendor = "generic"
    @Published var wlPlateTitle = "PCR Plate"
    @Published var wlPlateFormat = "96"
    @Published var wlPlateFillOrder = "row"
    @Published var wlPlateAnnealTm = "62"
    @Published var wlPlateSamples = "Sample1,TargetA,sample,3\nSample2,TargetA,sample,3\nPosCtrl,TargetA,positive,2\nNTC,TargetA,ntc,2"
    @Published var wlPlateResult: Object = [:]
    @Published var wlPcrResult: Object = [:]
    @Published var wlAsmResult: Object = [:]
    @Published var wlOligoResult: Object = [:]
    @Published var wetlabResult: Object = [:]
    @Published var wetlabOutput = ""

    @Published var msaInputText = ""
    @Published var msaEngine = "auto"
    @Published var msaMoleculeType = "dna"
    @Published var msaResult: Object = [:]
    @Published var msaOutput = ""

    @Published var savedPairs: [Object] = []
    @Published var selectedPairIDs: Set<String> = []
    @Published var customPairName = ""
    @Published var customPairF = ""
    @Published var customPairR = ""
    @Published var customPairTags = ""
    @Published var tileAmpSize = "400"
    @Published var tilePools = "2"
    @Published var multiplexResult: Object = [:]
    @Published var multiplexOutput = ""
    @Published var demoPopulated = false

    func reset() {
        orfs = []; proteinProps = [:]; sdsBands = []
        restSites = []; digestFragments = []; digestSummary = ""
        savedPairs = []; selectedPairIDs = []; cloneParts = []
        crisprGuides = []; crisprSummary = ""
        thermoResult = [:]; pcrResult = [:]; thermoOutput = ""
        cloningResult = [:]; cloningOutput = ""
        codonResult = [:]; synthResult = [:]; codonOutput = ""
        wetlabResult = [:]; wlPlateResult = [:]; wlPcrResult = [:]; wlAsmResult = [:]; wlOligoResult = [:]; wetlabOutput = ""
        msaResult = [:]; msaOutput = ""
        multiplexResult = [:]; multiplexOutput = ""
        demoPopulated = false
    }
}

@MainActor struct DesignStudioView: View {
    @ObservedObject var c: Client
    @ObservedObject var s: DesignStudioState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(c.t("分子生物学设计工作台", "Molecular Biology Design Studio"))
                    .font(.title2.bold())
                    .lineLimit(1)
                    .fixedSize(horizontal: true, vertical: false)
                if !c.sid.isEmpty {
                    Text(c.t("当前序列：", "Active: ") + "\(str(c.nav.sequence, "name")) (\(num(c.nav.sequence, "length")) \(c.baseUnit) · \(str(c.nav.sequence, "topology")))")
                        .font(.callout).foregroundStyle(.secondary)
                        .lineLimit(1).truncationMode(.middle)
                        .frame(minWidth: 0, maxWidth: .infinity, alignment: .trailing)
                } else {
                    Spacer(minLength: 8)
                }
                Menu {
                    Button {
                        c.work(c.t("载入全部 10 个模块实时演示数据", "Populate live demo across all 10 tabs")) {
                            try await populateAllTabsDemo()
                        }
                    } label: {
                        Label(c.t("一键填充全模块演示", "Populate All 10 Tabs"), systemImage: "sparkles")
                    }
                    Divider()
                    Button(role: .destructive) {
                        s.reset()
                        c.workflowState.reset()
                        c.m7State.reset()
                        c.m8State.reset()
                        c.isoformState.reset()
                        c.status = c.t("已清空工作台全部演示与临时计算结果", "Cleared all studio demo & transient outputs")
                    } label: {
                        Label(c.t("清空工作台结果", "Clear Studio Outputs"), systemImage: "trash")
                    }
                } label: {
                    Label(c.t("演示", "Demo"), systemImage: "sparkles")
                }
                .disabled(c.busy)
                .fixedSize(horizontal: true, vertical: false)

                Button(c.t("关闭", "Close")) { c.showDesignStudio = false }
                    .keyboardShortcut(.cancelAction)
                    .fixedSize(horizontal: true, vertical: false)
            }
            ScrollablePillTabBar(items: StudioTab.allCases, selection: $s.tab) { $0.title(c.lang) }
                .onChange(of: s.tab) { _, _ in c.lastError = "" }
            Divider()
            InlineErrorBanner(c: c)
            Group {
                switch s.tab {
                case .thermoPCR: thermoTab
                case .workflows: PrimerWorkflowsView(c: c, w: c.workflowState)
                case .orfDigest: orfDigestTab
                case .cloning: cloningTab
                case .codon: codonTab
                case .crispr: crisprTab
                case .wetlab: wetlabTab
                case .msa: msaTab
                case .library: libraryTab
                case .specialized: M7ToolsContainerView(c: c, m7: c.m7State)
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .clipped()
            Divider()
            HStack {
                if c.busy { ProgressView().controlSize(.small) }
                Text(c.status)
                    .font(.callout)
                    .foregroundStyle(c.lastError.isEmpty ? Color.secondary : Color.red)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .textSelection(.enabled)
                Spacer()
            }
            .frame(minHeight: 20)
        }
        .padding(14)
        .frame(minWidth: 920, idealWidth: 1120, minHeight: 660, idealHeight: 760, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
        .onAppear {
            if !c.design.selection.isEmpty && s.oligoF.isEmpty {
                if let f = c.design.selection["forward"] as? Object { s.oligoF = str(f, "sequence"); s.wlFwd = str(f, "sequence") }
                if let r = c.design.selection["reverse"] as? Object { s.oligoR = str(r, "sequence"); s.wlRev = str(r, "sequence") }
            }
            if !s.demoPopulated && !c.pid.isEmpty && !c.sid.isEmpty {
                c.work(c.t("载入全部 10 个模块实时演示数据", "Populate live demo across all 10 tabs")) {
                    try await populateAllTabsDemo()
                }
            } else if !c.pid.isEmpty {
                c.work(c.t("载入引物库", "Load primer library")) { try await refreshPairs() }
            }
        }
    }

    private var thermoTab: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(c.t(
                "自由输入任意寡核苷酸（5′→3′）计算 Primer3 热力学（Tm、发夹、二聚体、MW），并在当前打开序列上模拟 PCR（含 3′ 端热力学延伸风险评分、扩增子理论 Tm 与内部发夹检查）。",
                "Analyze any 5′→3′ oligo with Primer3 thermodynamics (Tm, hairpin, dimers, MW) and simulate PCR on the active sequence with 3′-end extension risk, amplicon Tm, and internal hairpin checks."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Text(c.t("正向 F", "Fwd F")).frame(width: 56, alignment: .leading)
                TextField(c.t("5'-3' 正向引物序列（8–160 nt）", "5'-3' forward primer (8–160 nt)"), text: $s.oligoF).font(.system(.body, design: .monospaced))
            }
            HStack {
                Text(c.t("反向 R", "Rev R")).frame(width: 56, alignment: .leading)
                TextField(c.t("可选：5'-3' 反向引物序列", "Optional: 5'-3' reverse primer"), text: $s.oligoR).font(.system(.body, design: .monospaced))
            }
            HStack {
                Text(c.t("探针 P", "Probe P")).frame(width: 56, alignment: .leading)
                TextField(c.t("可选：qPCR 内部探针序列", "Optional: internal qPCR probe"), text: $s.oligoP).font(.system(.body, design: .monospaced))
            }
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker(c.t("聚合酶缓冲液", "Polymerase"), selection: $s.thermoPoly) {
                        Text(c.t("标准盐校正", "Standard")).tag("standard")
                        Text("NEB Q5").tag("neb_q5")
                        Text("Phusion HF").tag("phusion_hf")
                        Text("Phusion GC").tag("phusion_gc")
                        Text("Taq").tag("taq")
                        Text("KAPA HiFi").tag("kapa_hifi")
                        Text("PrimeSTAR GXL").tag("primestar_gxl")
                    }.frame(width: 226)
                    Text("DMSO %").font(.callout); TextField("0", text: $s.thermoDmso).frame(width: 42)
                    Text(c.t("温度 °C", "Temp °C")).font(.callout); TextField("37", text: $s.tempC).frame(width: 48)
                    Text(c.t("错配", "MM")).font(.callout); TextField("0", text: $s.pcrMaxMismatch).frame(width: 38)
                    Text(c.t("产物≤", "Prod≤")).font(.callout); TextField("5000", text: $s.pcrProductMax).frame(width: 58)
                    Spacer(minLength: 0)
                }
                HStack(spacing: 8) {
                    Spacer()
                    Button(c.t("计算热力学", "Compute Thermo")) { c.work(c.t("自由热力学分析", "Oligo thermo")) { try await runDirectThermo() } }
                        .buttonStyle(.borderedProminent)
                        .disabled(s.oligoF.trimmingCharacters(in: .whitespaces).isEmpty || c.busy)
                    Button(c.t("模拟 PCR", "Simulate PCR")) { c.work(c.t("自由 PCR 模拟", "In-silico PCR")) { try await runDirectPCR() } }
                        .disabled(c.sid.isEmpty || s.oligoF.isEmpty || s.oligoR.isEmpty || c.busy)
                }
            }
            ThermoStructuredView(c: c, thermo: s.thermoResult, pcr: s.pcrResult, rawText: s.thermoOutput)
        }
    }

    private var orfDigestTab: some View {
        HSplitView {
            orfLeftPane
                .padding(.trailing, 8)
                .frame(minWidth: 300, idealWidth: 420, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .clipped()
            digestRightPane
                .padding(.leading, 8)
                .frame(minWidth: 380, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .clipped()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var orfLeftPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("六框 ORF、蛋白理化性质与虚拟 SDS-PAGE", "6-Frame ORFs, Protein Biophysics & Virtual SDS-PAGE")).font(.headline)
            HStack {
                Text(c.t("最短氨基酸", "Min AA")); TextField("30", text: $s.orfMinAA).frame(width: 48)
                Button(c.t("扫描 ORF", "Scan ORFs")) { c.work(c.t("扫描 ORF", "Scan ORFs")) { try await runORFScan() } }.disabled(c.sid.isEmpty || c.busy)
            }
            HStack(spacing: 6) {
                TextField(c.t("输入任意蛋白序列（单字母 AA）", "Or paste protein sequence (1-letter AA)"), text: $s.proteinInput)
                    .font(.system(.callout, design: .monospaced))
                Text("pH"); TextField("7.4", text: $s.proteinPH).frame(width: 42)
                Button(c.t("蛋白性质", "Analyze")) {
                    c.work(c.t("计算蛋白理化性质", "Protein biophysics")) { try await runProteinAnalysis(sequence: s.proteinInput, name: "CustomProtein") }
                }.disabled(s.proteinInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || c.busy)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 5) {
                    if s.orfs.isEmpty {
                        ReadableEmptyState(
                            icon: "text.alignleft",
                            title: c.t("尚未扫描六框阅读框", "No ORFs Scanned Yet"),
                            message: c.t("点击“扫描 ORF”查找阅读框并生成虚拟 SDS-PAGE 条带；点击任一 ORF 可计算详细理化性质并在编辑器定位。",
                                         "Click Scan ORFs to find reading frames & plot virtual SDS-PAGE bands. Click an ORF to view full ProtParam properties."),
                            minHeight: 105
                        )
                    }
                    ForEach(Array(s.orfs.enumerated()), id: \.offset) { idx, row in
                        orfRowButton(idx: idx, row: row)
                    }
                }
            }.frame(minHeight: 140, maxHeight: .infinity)
            if !s.proteinProps.isEmpty || !s.sdsBands.isEmpty {
                HStack(alignment: .top, spacing: 8) {
                    VStack(spacing: 4) {
                        VirtualSDSPageView(bands: s.sdsBands, lang: c.lang).frame(width: 134, height: 168)
                        HStack(spacing: 4) {
                            Button("SVG") {
                                let svg = VectorExporter.virtualSDSPageSVG(bands: s.sdsBands, title: str(c.nav.sequence, "name").isEmpty ? "SDS-PAGE" : str(c.nav.sequence, "name"))
                                do { try c.saveTextToDisk(svg, suggested: "openmollab-sds-page.svg") } catch { c.status = error.localizedDescription }
                            }.controlSize(.small)
                            Button("PDF") {
                                if let pdf = VectorExporter.renderVectorPDF(VirtualSDSPageView(bands: s.sdsBands, lang: c.lang), width: 240, height: 340) {
                                    do { try c.saveDataToDisk(pdf, suggested: "openmollab-sds-page.pdf") } catch { c.status = error.localizedDescription }
                                }
                            }.controlSize(.small)
                        }
                    }
                    if !s.proteinProps.isEmpty {
                        proteinSummaryCard
                    } else {
                        Text(c.t("点击上方 ORF 或输入蛋白序列以查看完整 ProtParam 理化性质卡片。",
                                 "Click an ORF or enter a protein sequence to inspect full ProtParam properties.")).font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    private func orfRowButton(idx: Int, row: Object) -> some View {
        let start = num(row, "start"), end = num(row, "end"), strand = num(row, "strand")
        let aa = num(row, "length_aa"), bp = num(row, "length_bp")
        let mw = (row["molecular_weight_kda"] as? Double).map { String(format: "%.1f kDa", $0) } ?? ""
        let piStr = (row["isoelectric_point"] as? Double).map { String(format: " · pI %.2f", $0) } ?? ""
        return Button {
            c.ed.start = String(start); c.ed.end = String(end)
            c.ed.reverse = (strand == -1); c.ed.translate = true
            let protSeq = str(row, "protein_sequence")
            let label = "ORF\(idx + 1) (\(aa) aa)"
            c.work(c.t("分析 ORF 蛋白性质", "Inspect ORF & protein")) {
                try await c.inspect()
                if !protSeq.isEmpty { try await runProteinAnalysis(sequence: protSeq, name: label) }
            }
        } label: {
            VStack(alignment: .leading, spacing: 3) {
                Text(c.t("框 \(num(row, "frame")) · \(aa) aa (\(bp) bp) · \(mw)\(piStr)",
                         "Frame \(num(row, "frame")) · \(aa) aa (\(bp) bp) · \(mw)\(piStr)")).font(.body.bold())
                Text(c.t("区间", "Span") + " [\(start), \(end)) · \(str(row, "start_codon"))…\(str(row, "stop_codon"))" + ((row["wraps_origin"] as? Bool == true) ? c.t(" · 跨原点", " · wraps origin") : ""))
                    .font(.callout).foregroundStyle(.secondary)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 8).padding(.vertical, 6)
        }.buttonStyle(.plain).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
    }

    private var digestRightPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t("限制酶切分析与虚拟电泳", "Restriction Digest & Virtual Gel")).font(.headline)
            HStack(spacing: 6) {
                Toggle(c.t("单切酶", "Unique"), isOn: $s.restUnique).font(.callout).fixedSize()
                Toggle("Type IIS", isOn: $s.restTypeIIS).font(.callout).fixedSize()
                Text(c.t("≥", "≥")).font(.callout); TextField("6", text: $s.restMinLen).frame(width: 38)
                Spacer(minLength: 4)
                Button(c.t("扫描酶切", "Scan Sites")) { c.work(c.t("限制酶扫描", "Scan restriction sites")) { try await runRestriction(digest: false) } }
                    .fixedSize(horizontal: true, vertical: false)
                    .disabled(c.sid.isEmpty || c.busy)
            }
            HStack {
                TextField(c.t("虚拟酶切酶名（逗号分隔，如 EcoRI,BamHI）", "Digest enzymes (comma-separated, e.g. EcoRI,BamHI)"), text: $s.restDigestInput)
                Button(c.t("运行酶切", "Digest")) { c.work(c.t("虚拟酶切", "Virtual digest")) { try await runRestriction(digest: true) } }
                    .disabled(c.sid.isEmpty || s.restDigestInput.trimmingCharacters(in: .whitespaces).isEmpty || c.busy)
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(s.restSites.prefix(120).enumerated()), id: \.offset) { _, row in
                        let cuts = (row["cut_positions"] as? [Int] ?? []).map(String.init).joined(separator: ", ")
                        HStack(spacing: 8) {
                            Text(str(row, "enzyme")).font(.body.bold()).frame(width: 86, alignment: .leading).lineLimit(1)
                            Text(str(row, "recognition_site")).font(.system(.callout, design: .monospaced)).frame(width: 108, alignment: .leading).lineLimit(1)
                            Text(c.t("\(num(row, "cut_count")) 切点 · \(str(row, "overhang")) · 位置 \(cuts)",
                                     "\(num(row, "cut_count")) cuts · \(str(row, "overhang")) · pos \(cuts)")).font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
                            Spacer(minLength: 4)
                            Button(c.t("+酶切", "+Digest")) {
                                let name = str(row, "enzyme")
                                let existing = s.restDigestInput.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                                if !existing.contains(name) {
                                    s.restDigestInput = (existing.filter { !$0.isEmpty } + [name]).joined(separator: ",")
                                }
                            }.controlSize(.small)
                        }
                        .padding(.horizontal, 6).padding(.vertical, 2)
                    }
                }
            }.frame(minHeight: 140, maxHeight: .infinity).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

            if !s.digestFragments.isEmpty {
                let gelSizes = s.digestFragments.map { num($0, "length_bp") }
                HStack {
                    Text(s.digestSummary).font(.callout.bold())
                    Spacer()
                    Button("SVG") {
                        let svg = VectorExporter.virtualGelSVG(sizes: gelSizes, title: str(c.nav.sequence, "name") + " Digest")
                        do { try c.saveTextToDisk(svg, suggested: "openmollab-gel.svg") } catch { c.status = error.localizedDescription }
                    }.controlSize(.small)
                    Button("PDF") {
                        if let pdf = VectorExporter.renderVectorPDF(VirtualGelView(sizes: gelSizes, lang: c.lang), width: 240, height: 320) {
                            do { try c.saveDataToDisk(pdf, suggested: "openmollab-gel.pdf") } catch { c.status = error.localizedDescription }
                        }
                    }.controlSize(.small)
                }
                HStack(alignment: .top, spacing: 10) {
                    VirtualGelView(sizes: gelSizes, lang: c.lang).frame(width: 176, height: 186)
                    ScrollView {
                        VStack(alignment: .leading, spacing: 5) {
                            ForEach(Array(s.digestFragments.enumerated()), id: \.offset) { _, f in
                                let left = (f["left_enzymes"] as? [String] ?? []).joined(separator: "/")
                                let right = (f["right_enzymes"] as? [String] ?? []).joined(separator: "/")
                                Text(c.t("片段", "Frag") + " #\(num(f, "index")) · \(num(f, "length_bp")) bp · [\(num(f, "start")), \(num(f, "end"))) · \(left) → \(right)")
                                    .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(height: 186)
                }
            }
        }
    }

    private var proteinSummaryCard: some View {
        let p = s.proteinProps
        let mwKda = (p["molecular_weight_kda"] as? Double).map { String(format: "%.2f kDa", $0) } ?? "-"
        let mwDa = (p["molecular_weight_da"] as? Double).map { String(format: "%.1f Da", $0) } ?? "-"
        let pi = (p["isoelectric_point"] as? Double).map { String(format: "%.2f", $0) } ?? "-"
        let epsRed = num(p, "extinction_coeff_reduced_m_cm")
        let epsOx = num(p, "extinction_coeff_oxidized_m_cm")
        let a280Red = (p["abs_0_1_percent_reduced"] as? Double).map { String(format: "%.3f", $0) } ?? "-"
        let a280Ox = (p["abs_0_1_percent_oxidized"] as? Double).map { String(format: "%.3f", $0) } ?? "-"
        let gravy = (p["gravy"] as? Double).map { String(format: "%.3f", $0) } ?? "-"
        let instab = (p["instability_index"] as? Double).map { String(format: "%.1f", $0) } ?? "-"
        let stab = str(p, "stability_class") == "stable" ? c.t("稳定", "Stable") : c.t("不稳定", "Unstable")
        let charge = (p["net_charge_at_ph"] as? Double).map { String(format: "%+.2f", $0) } ?? "-"
        let groups = p["residue_groups"] as? Object ?? [:]
        return ScrollView {
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(str(p, "name")).font(.headline)
                    Spacer()
                    Text("\(num(p, "length_aa")) aa · \(mwKda)").font(.callout.bold()).foregroundStyle(.blue)
                }
                Text(c.t("分子量：\(mwDa) · 等电点 pI：\(pi) · 净电荷(pH \(s.proteinPH))：\(charge)",
                         "MW: \(mwDa) · pI: \(pi) · Charge(pH \(s.proteinPH)): \(charge)"))
                    .font(.system(.callout, design: .monospaced))
                Text(c.t("ε280 还原/氧化：\(epsRed) / \(epsOx) M⁻¹cm⁻¹",
                         "ε280 Red/Ox: \(epsRed) / \(epsOx) M⁻¹cm⁻¹"))
                    .font(.system(.callout, design: .monospaced))
                Text(c.t("A280 (1 mg/mL) 还原/氧化：\(a280Red) / \(a280Ox)",
                         "A280 (1 mg/mL) Red/Ox: \(a280Red) / \(a280Ox)"))
                    .font(.system(.callout, design: .monospaced))
                Text(c.t("GRAVY 疏水性：\(gravy) · 不稳定指数：\(instab)（\(stab)）",
                         "GRAVY: \(gravy) · Instability: \(instab) (\(stab))"))
                    .font(.system(.callout, design: .monospaced))
                Text(c.t("残基：酸性(D/E) \(num(groups, "negatively_charged_de")) · 碱性(K/R) \(num(groups, "positively_charged_kr")) · 疏水 \(num(groups, "hydrophobic_ailmfwv")) · Cys \(num(p, "cysteine_count"))",
                         "Residues: Acidic(D/E) \(num(groups, "negatively_charged_de")) · Basic(K/R) \(num(groups, "positively_charged_kr")) · Hydrophobic \(num(groups, "hydrophobic_ailmfwv")) · Cys \(num(p, "cysteine_count"))"))
                    .font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
            }
            .textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
        }
        .frame(height: 192)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    // MARK: - API Calls

    private func runDirectThermo() async throws {
        var body: Object = [
            "forward": s.oligoF.trimmingCharacters(in: .whitespacesAndNewlines),
            "temperature_c": Double(s.tempC) ?? 37.0,
            "conditions": [
                "polymerase": s.thermoPoly,
                "dmso_percent": Double(s.thermoDmso) ?? 0.0,
            ],
        ]
        let r = s.oligoR.trimmingCharacters(in: .whitespacesAndNewlines)
        let p = s.oligoP.trimmingCharacters(in: .whitespacesAndNewlines)
        if !r.isEmpty { body["reverse"] = r }
        if !p.isEmpty { body["probe"] = p }
        let res = try await c.api("/tools/thermo", "POST", body)
        s.thermoResult = res
        s.thermoOutput = pretty(res)
    }

    private func runDirectPCR() async throws {
        let body: Object = [
            "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
            "forward": s.oligoF.trimmingCharacters(in: .whitespacesAndNewlines),
            "reverse": s.oligoR.trimmingCharacters(in: .whitespacesAndNewlines),
            "product_min": 1, "product_max": Int(s.pcrProductMax) ?? 5000,
            "max_mismatches": Int(s.pcrMaxMismatch) ?? 0,
        ]
        let res = try await c.api("/tools/pcr", "POST", body)
        s.pcrResult = res
        s.thermoOutput = pretty(res)
    }

    private func runORFScan() async throws {
        let body: Object = ["project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"), "min_aa": Int(s.orfMinAA) ?? 30]
        s.orfs = (try await c.api("/tools/orfs", "POST", body))["orfs"] as? [Object] ?? []
        s.sdsBands = s.orfs.prefix(12).enumerated().compactMap { idx, row in
            guard let kda = row["molecular_weight_kda"] as? Double else { return nil }
            return (label: "ORF\(idx + 1)", kda: kda)
        }
        if let first = s.orfs.first, !str(first, "protein_sequence").isEmpty {
            try await runProteinAnalysis(sequence: str(first, "protein_sequence"), name: "ORF1 (\(num(first, "length_aa")) aa)")
        }
    }

    private func runProteinAnalysis(sequence: String, name: String) async throws {
        let res = try await c.api("/tools/protein/properties", "POST", [
            "protein_sequence": sequence.trimmingCharacters(in: .whitespacesAndNewlines),
            "ph": Double(s.proteinPH) ?? 7.4,
            "name": name,
        ])
        s.proteinProps = res
        if let kda = res["molecular_weight_kda"] as? Double, s.sdsBands.isEmpty || name == "CustomProtein" {
            s.sdsBands = [(label: str(res, "name"), kda: kda)]
        }
    }

    private func runRestriction(digest: Bool) async throws {
        var body: Object = [
            "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
            "unique_only": s.restUnique, "type_iis_only": s.restTypeIIS, "min_recognition_length": Int(s.restMinLen) ?? 6,
        ]
        if digest {
            body["digest_enzymes"] = s.restDigestInput.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        }
        let res = try await c.api("/tools/restriction", "POST", body)
        s.restSites = res["sites"] as? [Object] ?? []
        if let d = res["digest"] as? Object {
            s.digestFragments = d["fragments"] as? [Object] ?? []
            let sizes = (d["fragment_sizes_bp"] as? [Int] ?? []).map { "\($0) bp" }.joined(separator: ", ")
            s.digestSummary = c.t("共 \(num(d, "total_cuts")) 个切点 · \(num(d, "fragment_count")) 条片段：\(sizes)",
                                  "\(num(d, "total_cuts")) cuts · \(num(d, "fragment_count")) fragments: \(sizes)")
        }
    }
}

struct VirtualGelView: View {
    let sizes: [Int]
    var lang: AppLang = .zh
    private let ladder = [10000, 5000, 3000, 2000, 1000, 500, 250, 100]

    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(.black.opacity(0.90)))
            let minLog = log10(80.0), maxLog = log10(15000.0)
            func yPos(_ bp: Int) -> CGFloat {
                let v = min(max(log10(Double(max(bp, 80))), minLog), maxLog)
                let frac = (maxLog - v) / (maxLog - minLog)
                return 22 + CGFloat(frac) * (size.height - 32)
            }
            ctx.draw(Text("bp").font(.system(size: 10.5, weight: .bold, design: .monospaced)).foregroundColor(.white.opacity(0.80)),
                     at: CGPoint(x: 18, y: 11))
            ctx.draw(Text("M").font(.system(size: 10.5, weight: .bold, design: .monospaced)).foregroundColor(.white.opacity(0.88)),
                     at: CGPoint(x: 54, y: 11))
            ctx.draw(Text(lang == .en ? "Digest" : "酶切").font(.system(size: 10.5, weight: .bold, design: .monospaced)).foregroundColor(.cyan),
                     at: CGPoint(x: 100, y: 11))

            var lastLadY: CGFloat = -100
            for bp in ladder {
                let y = yPos(bp)
                var p = Path()
                p.move(to: CGPoint(x: 40, y: y)); p.addLine(to: CGPoint(x: 68, y: y))
                ctx.stroke(p, with: .color(.white.opacity(bp == 3000 || bp == 1000 ? 0.85 : 0.45)), lineWidth: bp == 3000 || bp == 1000 ? 2.0 : 1.4)
                if [10000, 3000, 1000, 500, 100].contains(bp) && (y - lastLadY >= 13) {
                    let lbl = bp >= 1000 ? "\(bp / 1000)k" : "\(bp)"
                    ctx.draw(Text(lbl).font(.system(size: 10.5, design: .monospaced)).foregroundColor(.white.opacity(0.82)),
                             at: CGPoint(x: 36, y: y), anchor: .trailing)
                    lastLadY = y
                }
            }
            let sortedSizes = sizes.sorted(by: >)
            var lastSampleY: CGFloat = 15
            for bp in sortedSizes {
                let y = yPos(bp)
                var p = Path()
                p.move(to: CGPoint(x: 80, y: y)); p.addLine(to: CGPoint(x: 118, y: y))
                ctx.stroke(p, with: .color(.cyan), lineWidth: 2.5)
                let lblY = min(size.height - 9, max(lastSampleY + 13, y))
                ctx.draw(Text("\(bp)").font(.system(size: 10.5, weight: .semibold, design: .monospaced)).foregroundColor(.cyan),
                         at: CGPoint(x: 122, y: lblY), anchor: .leading)
                lastSampleY = lblY
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .accessibilityLabel(lang == .en ? "Virtual agarose gel electrophoresis" : "虚拟琼脂糖凝胶电泳")
    }
}

struct VirtualSDSPageView: View {
    let bands: [(label: String, kda: Double)]
    var lang: AppLang = .zh
    private let ladder: [Double] = [250, 150, 100, 75, 50, 37, 25, 20, 15, 10]

    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(origin: .zero, size: size)), with: .color(Color(red: 0.90, green: 0.94, blue: 0.99)))
            let minLog = log10(10.0), maxLog = log10(250.0)
            func yPos(_ kda: Double) -> CGFloat {
                let v = min(max(log10(max(kda, 8.0)), minLog), maxLog)
                let frac = (maxLog - v) / (maxLog - minLog)
                return 20 + CGFloat(frac) * (size.height - 30)
            }
            let labelInk = Color(red: 0.22, green: 0.28, blue: 0.42)
            ctx.draw(Text("kDa").font(.system(size: 10.5, weight: .bold, design: .monospaced)).foregroundColor(labelInk),
                     at: CGPoint(x: 18, y: 10))
            ctx.draw(Text("SDS-PAGE").font(.system(size: 10.5, weight: .bold)).foregroundColor(Color(red: 0.18, green: 0.24, blue: 0.62)),
                     at: CGPoint(x: size.width * 0.68, y: 10))
            for kda in ladder {
                let y = yPos(kda)
                var lp = Path()
                lp.move(to: CGPoint(x: 34, y: y)); lp.addLine(to: CGPoint(x: 58, y: y))
                let isRef = (kda == 75 || kda == 25)
                ctx.stroke(lp, with: .color(isRef ? .pink.opacity(0.85) : .indigo.opacity(0.55)), lineWidth: isRef ? 2.2 : 1.5)
                if [250, 100, 50, 25, 10].contains(Int(kda)) {
                    ctx.draw(Text("\(Int(kda))").font(.system(size: 10.5, design: .monospaced)).foregroundColor(labelInk),
                             at: CGPoint(x: 30, y: y), anchor: .trailing)
                }
            }
            for band in bands {
                let y = yPos(band.kda)
                var bp = Path()
                bp.move(to: CGPoint(x: 68, y: y)); bp.addLine(to: CGPoint(x: size.width - 8, y: y))
                ctx.stroke(bp, with: .color(Color(red: 0.11, green: 0.30, blue: 0.72)), lineWidth: 3.0)
            }
        }
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(.indigo.opacity(0.35), lineWidth: 1))
        .clipShape(RoundedRectangle(cornerRadius: 6))
        .accessibilityLabel(lang == .en ? "Virtual SDS-PAGE protein gel" : "虚拟 SDS-PAGE 蛋白电泳对照图")
    }
}
