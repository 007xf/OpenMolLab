import AppKit
import Foundation
import SwiftUI

enum WorkflowSubMode: String, CaseIterable, Identifiable {
    case manual, templateStruct, degenerate, walking, nested, snp, homology, isoform
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .manual: return lang == .en ? "Manual & False Priming" : "手工微调与假引发"
        case .templateStruct: return lang == .en ? "Template Hairpins" : "模板发夹避让"
        case .degenerate: return lang == .en ? "Degenerate" : "简并引物"
        case .walking: return lang == .en ? "Primer Walking" : "测序步行"
        case .nested: return lang == .en ? "Nested PCR" : "巢式 PCR"
        case .snp: return lang == .en ? "SNP Genotyping" : "SNP 分型"
        case .homology: return lang == .en ? "Homology Masking" : "同源屏蔽"
        case .isoform: return lang == .en ? "Isoform RT-PCR" : "异构体 RT-PCR"
        }
    }
}

struct ManualPrimerSnapshot: Equatable {
    let start: Int
    let length: Int
    let strand: Int
    let coupled: Bool
    let partnerStart: Int
    let partnerLength: Int
}

@MainActor final class PrimerWorkflowsState: ObservableObject {
    @Published var mode: WorkflowSubMode = .manual

    // Manual Search & False Priming (Primer Premier 6-style single & dual-side visual tuner + Auto-Optimize + Undo/Reset)
    @Published var manualStart = "20"
    @Published var manualLength = "20"
    @Published var manualStrand = 1
    @Published var manualCoupledMode = false
    @Published var partnerStart = "320"
    @Published var partnerLength = "20"
    @Published var partnerResult: Object = [:]
    @Published var pairSaveName = ""
    @Published var pairSavedNotice = ""
    @Published var manualPolymerase = "standard"
    @Published var manualTargetTm = "60"
    @Published var manualMaxMM = "5"
    @Published var manualPartner = ""
    @Published var manualOptRadius = "30"
    @Published var manualResult: Object = [:]
    @Published var manualOptResult: Object = [:]
    @Published var manualMatchResult: Object = [:]
    @Published var manualMatchOutput = ""
    @Published var manualShowRawJSON = false
    @Published var manualBaseline: ManualPrimerSnapshot?
    @Published var manualHistory: [ManualPrimerSnapshot] = []
    @Published var manualBaselineSeqID = ""
    var manualEvalTask: Task<Void, Never>?

    // Template Structure
    @Published var tsWindow = "60"
    @Published var tsStep = "15"
    @Published var tsDgThreshold = "-4.5"
    @Published var tsResult: Object = [:]
    @Published var tsOutput = ""

    // Degenerate Primers
    @Published var degSourceMode = "protein"
    @Published var degInput = ""
    @Published var degMaxDegeneracy = "64"
    @Published var degThreePrimeExact = "5"
    @Published var degTargetTm = "58"
    @Published var degResult: Object = [:]
    @Published var degOutput = ""

    // Sequencing Walking
    @Published var walkReadLen = "600"
    @Published var walkOverlap = "100"
    @Published var walkStrandMode = "both"
    @Published var walkTargetTm = "58"
    @Published var walkOrderCSV = ""
    @Published var walkResult: Object = [:]
    @Published var walkOutput = ""

    // Nested / Semi-Nested PCR
    @Published var nestedMode = "nested"
    @Published var nestedOuterMin = "350"
    @Published var nestedOuterMax = "1000"
    @Published var nestedInnerMin = "100"
    @Published var nestedInnerMax = "300"
    @Published var nestedResult: Object = [:]
    @Published var nestedOutput = ""

    // SNP Genotyping
    @Published var snpSpecs = "100:A:G:SNP1"
    @Published var snpMode = "both"
    @Published var snpMismatch = "auto"
    @Published var snpResult: Object = [:]
    @Published var snpOutput = ""

    // Pre-design BLAST Homology Masking
    @Published var homMinIdentity = "80"
    @Published var homMinHitLen = "25"
    @Published var homResult: Object = [:]
    @Published var homOutput = ""

    func reset() {
        manualResult = [:]
        partnerResult = [:]
        pairSavedNotice = ""
        manualOptResult = [:]
        manualMatchResult = [:]
        manualMatchOutput = ""
        manualShowRawJSON = false
        manualBaseline = nil
        manualHistory = []
        manualBaselineSeqID = ""
        tsResult = [:]
        tsOutput = ""
        degResult = [:]
        degOutput = ""
        walkOrderCSV = ""
        walkResult = [:]
        walkOutput = ""
        nestedResult = [:]
        nestedOutput = ""
        snpResult = [:]
        snpOutput = ""
        homResult = [:]
        homOutput = ""
    }

    func currentSnapshot() -> ManualPrimerSnapshot {
        ManualPrimerSnapshot(
            start: Int(manualStart) ?? 0,
            length: Int(manualLength) ?? 20,
            strand: manualCoupledMode ? 1 : manualStrand,
            coupled: manualCoupledMode,
            partnerStart: Int(partnerStart) ?? 320,
            partnerLength: Int(partnerLength) ?? 20
        )
    }

    func ensureBaseline(seqID: String) {
        if manualBaseline == nil || manualBaselineSeqID != seqID {
            manualBaseline = currentSnapshot()
            manualBaselineSeqID = seqID
            manualHistory = []
        }
    }

    func pushHistoryBeforeChange(seqID: String) {
        ensureBaseline(seqID: seqID)
        let cur = currentSnapshot()
        if manualHistory.last != cur {
            manualHistory.append(cur)
            if manualHistory.count > 40 { manualHistory.removeFirst() }
        }
    }
}

@MainActor struct PrimerWorkflowsView: View {
    @ObservedObject var c: Client
    @ObservedObject var w: PrimerWorkflowsState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollablePillTabBar(items: WorkflowSubMode.allCases, selection: $w.mode) { $0.title(c.lang) }

            Group {
                switch w.mode {
                case .manual: manualView
                case .templateStruct: templateStructView
                case .degenerate: degenerateView
                case .walking: walkingView
                case .nested: nestedView
                case .snp: snpView
                case .homology: homologyView
                case .isoform: IsoformPCRView(c: c, iso: c.isoformState)
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .clipped()
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .onAppear {
            if let s = Int(c.ed.start), s >= 0, w.manualBaselineSeqID != c.sid {
                w.manualStart = String(s)
            }
            if !c.sid.isEmpty { w.ensureBaseline(seqID: c.sid) }
        }
        .onChange(of: c.sid) { _, newSid in
            if !newSid.isEmpty {
                w.manualBaseline = nil
                w.manualHistory = []
                w.manualOptResult = [:]
                w.manualMatchResult = [:]
                w.ensureBaseline(seqID: newSid)
            }
        }
    }

    // MARK: - 14. Manual Search & False Priming (Primer Premier 6-Style Interactive Sequence Strip + Auto-Optimize)

    private var manualView: some View {
        let primer = w.manualResult["primer"] as? Object ?? [:]
        let revPrimer = w.partnerResult["primer"] as? Object ?? [:]
        let scoreVal = w.manualResult["quality_score"] as? Double
        let revScoreVal = w.partnerResult["quality_score"] as? Double
        let curSnap = w.currentSnapshot()
        let canReset = (w.manualBaseline != nil && w.manualBaseline != curSnap)
        let tplSeq = str(c.nav.sequence, "sequence").uppercased()
        let isCirc = str(c.nav.sequence, "topology") == "circular"

        return VStack(alignment: .leading, spacing: 7) {
            manualTopControlsRow(canReset: canReset)
            manualSecondControlsRow(primer: primer, revPrimer: revPrimer)
            if w.manualCoupledMode {
                VSplitView {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 6) {
                            if !c.sid.isEmpty {
                                PrimerSequenceTunerStrip(
                                    c: c,
                                    templateSeq: tplSeq,
                                    isCircular: isCirc,
                                    start: Int(w.manualStart) ?? 0,
                                    length: Int(w.manualLength) ?? 20,
                                    strand: 1,
                                    sideBadge: c.t("正向 F+", "FWD +"),
                                    scoreVal: scoreVal,
                                    primerObj: primer,
                                    onNudge: { dStart, dLen in nudgeManual(dStart: dStart, dLen: dLen) },
                                    onJumpStart: { newStart in jumpManual(start: newStart, length: Int(w.manualLength) ?? 20, strand: 1) },
                                    onQuickOptimize: { c.work(c.t("智能调优正向引物", "Optimize Forward")) { try await runManualOptimize(targetReverse: false) } }
                                )
                                PrimerSequenceTunerStrip(
                                    c: c,
                                    templateSeq: tplSeq,
                                    isCircular: isCirc,
                                    start: Int(w.partnerStart) ?? 320,
                                    length: Int(w.partnerLength) ?? 20,
                                    strand: -1,
                                    sideBadge: c.t("反向 R−", "REV −"),
                                    scoreVal: revScoreVal,
                                    primerObj: revPrimer,
                                    onNudge: { dStart, dLen in nudgePartner(dStart: dStart, dLen: dLen) },
                                    onJumpStart: { newStart in jumpPartner(start: newStart, length: Int(w.partnerLength) ?? 20) },
                                    onQuickOptimize: { c.work(c.t("智能调优反向引物", "Optimize Reverse")) { try await runManualOptimize(targetReverse: true) } }
                                )
                                coupledPairMetricsBar(fwdPrimer: primer, revPrimer: revPrimer, seqLen: tplSeq.count, isCircular: isCirc)
                            }
                            if !w.manualOptResult.isEmpty {
                                manualAutoOptBanner
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.bottom, 4)
                    }
                    .frame(minHeight: 175, idealHeight: 245, maxHeight: 380)

                    manualResultsSplitView(scoreVal: scoreVal)
                        .frame(minHeight: 200, maxHeight: .infinity)
                        .padding(.top, 4)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                if !c.sid.isEmpty {
                    PrimerSequenceTunerStrip(
                        c: c,
                        templateSeq: tplSeq,
                        isCircular: isCirc,
                        start: Int(w.manualStart) ?? 0,
                        length: Int(w.manualLength) ?? 20,
                        strand: w.manualStrand,
                        sideBadge: "",
                        scoreVal: scoreVal,
                        primerObj: primer,
                        onNudge: { dStart, dLen in nudgeManual(dStart: dStart, dLen: dLen) },
                        onJumpStart: { newStart in jumpManual(start: newStart, length: Int(w.manualLength) ?? 20, strand: w.manualStrand) },
                        onQuickOptimize: nil
                    )
                }
                if !w.manualOptResult.isEmpty {
                    manualAutoOptBanner
                }
                manualResultsSplitView(scoreVal: scoreVal)
            }
        }
    }

    private func manualResultsSplitView(scoreVal: Double?) -> some View {
        HSplitView {
            manualLeftBreakdownPane(scoreVal: scoreVal)
                .frame(minWidth: 270, idealWidth: 370, maxWidth: .infinity, maxHeight: .infinity)
                .background(.regularMaterial.opacity(0.4), in: RoundedRectangle(cornerRadius: 6))
                .padding(.trailing, 5)
                .clipped()

            ManualRightResultsPane(
                c: c,
                w: w,
                onPickCandidate: { st, ln, strnd in
                    if w.manualCoupledMode && strnd < 0 {
                        jumpPartner(start: st, length: ln)
                    } else {
                        jumpManual(start: st, length: ln, strand: w.manualCoupledMode ? 1 : strnd)
                    }
                },
                onLoadPairToDual: { fSt, fLn, rSt, rLn in
                    loadPairIntoDualTuner(fStart: fSt, fLen: fLn, rStart: rSt, rLen: rLn)
                }
            )
            .frame(minWidth: 300, idealWidth: 460, maxWidth: .infinity, maxHeight: .infinity)
            .padding(.leading, 5)
            .clipped()
        }
    }

    private func manualTopControlsRow(canReset: Bool) -> some View {
        HStack(spacing: 6) {
            Picker("", selection: $w.manualCoupledMode) {
                Text(c.t("单侧微调", "Single")).tag(false)
                Text(c.t("双侧 F+R", "Dual F+R")).tag(true)
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .fixedSize()
            .onChange(of: w.manualCoupledMode) { _, enabled in
                w.pairSavedNotice = ""
                if enabled {
                    w.manualStrand = 1
                    ensureSensiblePartnerCoords()
                }
                if !c.sid.isEmpty && !c.busy {
                    c.work(enabled ? c.t("双侧联动评估", "Dual pair eval") : c.t("单侧引物评估", "Single primer eval")) {
                        try await runManualEval()
                    }
                }
            }

            HStack(spacing: 4) {
                Text(w.manualCoupledMode ? "F" : c.t("起点", "Start"))
                    .font(.callout.bold())
                    .foregroundStyle(w.manualCoupledMode ? .blue : .primary)
                    .fixedSize()
                TextField("20", text: $w.manualStart)
                    .frame(width: 48)
                    .font(.system(.callout, design: .monospaced))
                Text(w.manualCoupledMode ? "×" : c.t("长", "Len"))
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .fixedSize()
                TextField("20", text: $w.manualLength)
                    .frame(width: 36)
                    .font(.system(.callout, design: .monospaced))

                if w.manualCoupledMode {
                    Text("R")
                        .font(.callout.bold())
                        .foregroundStyle(.purple)
                        .padding(.leading, 3)
                        .fixedSize()
                    TextField("320", text: $w.partnerStart)
                        .frame(width: 48)
                        .font(.system(.callout, design: .monospaced))
                    Text("×")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .fixedSize()
                    TextField("20", text: $w.partnerLength)
                        .frame(width: 36)
                        .font(.system(.callout, design: .monospaced))
                } else {
                    Picker("", selection: $w.manualStrand) {
                        Text(c.t("正链 (+)", "Fwd (+)")).tag(1)
                        Text(c.t("反链 (-)", "Rev (-)")).tag(-1)
                    }
                    .labelsHidden()
                    .frame(width: 100)
                    .padding(.leading, 2)
                    .onChange(of: w.manualStrand) { _, _ in
                        if !c.sid.isEmpty && !c.busy {
                            c.work(c.t("切换链向评估", "Eval strand")) { try await runManualEval() }
                        }
                    }
                }
            }

            Divider().frame(height: 18)

            HStack(spacing: 4) {
                Button { undoManual() } label: {
                    Label(c.t("撤销", "Undo"), systemImage: "arrow.uturn.backward")
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(w.manualHistory.isEmpty || c.busy)
                .help(c.t("撤销上一次微调（支持多步回退）", "Undo last nudge step"))

                Button { resetManualToBaseline() } label: {
                    Label(c.t("还原", "Reset"), systemImage: "arrow.counterclockwise")
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(!canReset || c.busy)
                .help(c.t("一键还原到开始手动微调前的原始位置与长度", "Restore original primer position & length before tuning"))
            }

            Spacer(minLength: 4)

            HStack(spacing: 5) {
                Picker("", selection: $w.manualOptRadius) {
                    Text("±15 bp").tag("15")
                    Text("±30 bp").tag("30")
                    Text("±60 bp").tag("60")
                    Text("±100 bp").tag("100")
                }
                .labelsHidden()
                .frame(width: 90)

                Button {
                    c.work(c.t("智能搜索最高分引物", "Auto-optimize primer")) { try await runManualOptimize(targetReverse: false) }
                } label: {
                    Label(w.manualCoupledMode ? c.t("调优 F", "Opt F") : c.t("智能调优", "Auto-Optimize"), systemImage: "sparkles")
                }
                .buttonStyle(.borderedProminent).tint(.indigo)
                .fixedSize(horizontal: true, vertical: false)
                .disabled(c.sid.isEmpty || c.busy)

                Button(c.t("评估", "Eval")) {
                    c.work(c.t("手工引物评估", "Manual primer eval")) { try await runManualEval() }
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(c.sid.isEmpty || c.busy)
            }
        }
    }

    private func manualSecondControlsRow(primer: Object, revPrimer: Object) -> some View {
        let canSavePair = !c.pid.isEmpty && !resolvedPairSequences(fwdPrimer: primer, revPrimer: revPrimer).forward.isEmpty
            && !resolvedPairSequences(fwdPrimer: primer, revPrimer: revPrimer).reverse.isEmpty
        return HStack(spacing: 8) {
            Picker(c.t("酶", "Pol"), selection: $w.manualPolymerase) {
                Text(c.t("标准", "Std")).tag("standard")
                Text("NEB Q5").tag("neb_q5")
                Text("Phusion HF").tag("phusion_hf")
                Text("Phusion GC").tag("phusion_gc")
                Text("Taq").tag("taq")
                Text("KAPA HiFi").tag("kapa_hifi")
                Text("PrimeSTAR").tag("primestar_gxl")
            }.frame(width: 142)
            Text(c.t("目标 Tm", "Tm")).font(.callout).fixedSize()
            TextField("60", text: $w.manualTargetTm).frame(width: 44).font(.system(.callout, design: .monospaced))
            Text(c.t("错配≤", "MM≤")).font(.callout).fixedSize()
            TextField("5", text: $w.manualMaxMM).frame(width: 36).font(.system(.callout, design: .monospaced))
            if !w.manualCoupledMode {
                TextField(c.t("可选：对侧引物 5'-3'（检查异二聚体）", "Optional: partner primer 5'-3' (heterodimer)"), text: $w.manualPartner)
                    .font(.system(.callout, design: .monospaced))
                Button(c.t("锁定并反配对", "Match Partner")) {
                    c.work(c.t("锁定引物反配对", "Match partner primer")) { try await runMatchPartner() }
                }.fixedSize(horizontal: true, vertical: false).disabled(c.sid.isEmpty || str(primer, "sequence").isEmpty || c.busy)
            } else {
                TextField(c.t("引物对名称（可选，默认自动命名）", "Pair name (optional)"), text: $w.pairSaveName)
                    .font(.callout)
                Button(c.t("锁定 F 重找 R", "Find Best R")) {
                    c.work(c.t("锁定正向引物搜索反向", "Match reverse primer")) { try await runMatchPartner() }
                }.fixedSize(horizontal: true, vertical: false).disabled(c.sid.isEmpty || str(primer, "sequence").isEmpty || c.busy)
            }
            Button {
                c.work(c.t("存入项目引物库", "Save pair to Primer Library")) { try await saveManualPairToLibrary() }
            } label: {
                Label(c.t("存入引物库", "Save Pair"), systemImage: "tray.and.arrow.down")
            }
            .buttonStyle(.borderedProminent).tint(DesignTokens.brandTeal)
            .fixedSize(horizontal: true, vertical: false)
            .disabled(!canSavePair || c.busy)
            if !w.pairSavedNotice.isEmpty {
                Text(w.pairSavedNotice).font(.callout.bold()).foregroundStyle(DesignTokens.statusPass).lineLimit(1)
            }
        }
    }

    private func coupledPairMetricsBar(fwdPrimer: Object, revPrimer: Object, seqLen: Int, isCircular: Bool) -> some View {
        let fStart = Int(w.manualStart) ?? 0
        let rStart = Int(w.partnerStart) ?? 0
        let rLen = Int(w.partnerLength) ?? 20
        let rEnd = rStart + rLen
        let ampLen: Int = {
            guard seqLen > 0 else { return 0 }
            if rEnd > fStart { return rEnd - fStart }
            return isCircular ? ((rEnd - fStart) % seqLen + seqLen) % seqLen : 0
        }()
        let fTm = fwdPrimer["tm_c"] as? Double
        let rTm = revPrimer["tm_c"] as? Double
        let dTm = (fTm != nil && rTm != nil) ? abs((fTm ?? 0) - (rTm ?? 0)) : nil
        let pe = w.manualResult["partner_evaluation"] as? Object ?? [:]
        let het = pe["heterodimer"] as? Object ?? [:]
        let hetDg = het["delta_g_kcal_mol"] as? Double
        let kin = pe["pcr_kinetics"] as? Object ?? [:]
        let recTa = kin["recommended_anneal_tm_c"] as? Double

        return HStack(spacing: 10) {
            Label(c.t("双侧联动实时指标", "Live Coupled Pair"), systemImage: "link")
                .font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal).fixedSize()
            Text(ampLen > 0 ? c.t("产物 \(ampLen) bp", "Amplicon \(ampLen) bp") : c.t("产物坐标倒置", "Inverted coords"))
                .font(.system(.callout, design: .monospaced).bold())
                .foregroundStyle(ampLen > 0 ? Color.blue : DesignTokens.statusError)
            if let dTm {
                Text(String(format: "ΔTm %.1f°C", dTm))
                    .font(.system(.callout, design: .monospaced).bold())
                    .foregroundStyle(dTm <= 3.0 ? DesignTokens.statusPass : DesignTokens.statusWarn)
            }
            if let hetDg {
                Text(String(format: c.t("异二聚体 %.1f kcal/mol", "Heterodimer %.1f kcal/mol"), hetDg))
                    .font(.system(.callout, design: .monospaced).bold())
                    .foregroundStyle(hetDg <= -6.0 ? DesignTokens.statusError : DesignTokens.statusPass)
            }
            if let recTa {
                Text(String(format: c.t("推荐 Ta %.1f°C", "Suggested Ta %.1f°C"), recTa))
                    .font(.system(.callout, design: .monospaced))
                    .foregroundStyle(DesignTokens.statusInfo)
            }
            Spacer(minLength: 4)
            Button(c.t("复制 F+R", "Copy F+R")) {
                let pair = resolvedPairSequences(fwdPrimer: fwdPrimer, revPrimer: revPrimer)
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString("F: \(pair.forward)\nR: \(pair.reverse)", forType: .string)
                c.status = c.t("已复制 F+R 引物对", "Copied F+R primer pair")
            }.fixedSize()
        }
        .padding(.horizontal, 9).padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.teal.opacity(0.25), lineWidth: 0.8))
    }

    private var manualAutoOptBanner: some View {
        let imp = w.manualOptResult["score_improvement"] as? Double ?? 0.0
        let summary = c.lang == .en ? str(w.manualOptResult, "summary_en") : str(w.manualOptResult, "summary_zh")
        let tint: Color = imp > 0 ? DesignTokens.statusPass : DesignTokens.statusInfo
        return HStack(spacing: 8) {
            Image(systemName: "sparkles").foregroundStyle(tint)
            Text(summary).font(.callout.bold()).foregroundStyle(.primary).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            if let base = w.manualOptResult["baseline"] as? Object, let bp = base["primer"] as? Object {
                Button(c.t("回退调优前", "Revert")) {
                    let st = num(bp, "start"), ln = str(bp, "sequence").count, strnd = num(bp, "strand")
                    if w.manualCoupledMode && strnd < 0 {
                        jumpPartner(start: st, length: ln)
                    } else {
                        jumpManual(start: st, length: ln, strand: strnd)
                    }
                }
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tint.opacity(0.11), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(tint.opacity(0.32), lineWidth: 0.8))
    }

    private func manualLeftBreakdownPane(scoreVal: Double?) -> some View {
        let fp = w.manualResult["false_priming"] as? Object ?? [:]
        let fpSites = fp["sites"] as? [Object] ?? []
        let breakdown = w.manualResult["score_breakdown"] as? Object ?? [:]
        return ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                if !breakdown.isEmpty {
                    ManualScoreBreakdownView(c: c, scoreVal: scoreVal ?? 0, breakdown: breakdown)
                }
                Text(c.t(
                    "模板内假引发位点（共 \(num(fp, "total_sites")) 处 · 高危 \(num(fp, "high_risk_count"))）",
                    "Template False Priming (\(num(fp, "total_sites")) sites · \(num(fp, "high_risk_count")) high-risk)"
                )).font(.callout.bold())
                if fpSites.isEmpty {
                    Text(w.manualResult.isEmpty
                         ? c.t("在上方序列条点击碱基或使用 5′/平移/3′ 按钮，或点“智能调优”自动选取最高分引物。",
                               "Click any base on the sequence strip, use 5′/Slide/3′ controls, or click Auto-Optimize.")
                         : c.t("在允许的错配阈值内未发现模板内假引发位点（特异性良好）。",
                               "No secondary false-priming sites detected within the mismatch limit."))
                        .font(.callout).foregroundStyle(.secondary)
                } else {
                    ForEach(Array(fpSites.enumerated()), id: \.offset) { _, site in
                        let risk = str(site, "extension_risk")
                        let dgStr = (site["three_prime_end_dg_kcal_mol"] as? Double).map { String(format: "%.2f", $0) } ?? "—"
                        HStack {
                            Text("[\(num(site, "start"))–\(num(site, "end"))) (\(num(site, "strand") > 0 ? "+" : "-"))")
                                .font(.system(.subheadline, design: .monospaced).bold())
                            Text(c.t("错配 \(num(site, "mismatches")) · 3′5nt \(num(site, "three_prime_5nt_mismatches")) · ΔG \(dgStr)",
                                     "MM \(num(site, "mismatches")) · 3′5nt \(num(site, "three_prime_5nt_mismatches")) · ΔG \(dgStr)"))
                                .font(.subheadline).lineLimit(1)
                            Spacer()
                            Text(risk.uppercased()).font(.subheadline.bold())
                                .foregroundStyle(risk == "high" ? DesignTokens.statusError : (risk == "medium" ? DesignTokens.statusWarn : .secondary))
                        }
                        .padding(5).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(6)
        }
    }

    // MARK: - 8. Template Secondary Structure Avoidance

    private var templateStructView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "扫描当前模板的局部高稳定发夹区（自动合并重叠窗口），生成 Primer3 排除区间并在主图谱上高亮标注，也可在主窗口“高级设计参数”勾选“避让模板发夹”。",
                "Scan the active template for stable local hairpins, emit merged Primer3 exclusion spans, and highlight avoided regions on the main sequence map."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Text(c.t("窗口 bp", "Window bp")); TextField("60", text: $w.tsWindow).frame(width: 48)
                Text(c.t("步长 bp", "Step bp")); TextField("15", text: $w.tsStep).frame(width: 44)
                Text(c.t("ΔG 阈值", "ΔG Cutoff")); TextField("-4.5", text: $w.tsDgThreshold).frame(width: 52)
                Spacer()
                Button(c.t("扫描模板二级结构并高亮主图谱", "Scan & Highlight on Map")) {
                    c.work(c.t("模板发夹扫描", "Template hairpin scan")) { try await runTemplateStructure() }
                }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.busy)
            }
            TemplateStructureVisualView(c: c, res: w.tsResult, rawText: w.tsOutput)
        }
    }

    // MARK: - 9. Degenerate Primers

    private var degenerateView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "从蛋白序列反译、IUPAC 简并 DNA 或多序列比对共识设计简并引物；严格限制总简并度与 3′ 端锚定简并度，并计算整组简并变体的 Tm（min–max）与最差二级结构。",
                "Design degenerate primers from protein back-translation, IUPAC DNA, or MSA consensus with strict total & 3′-anchor degeneracy bounds and exact variant Tm min–max."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Picker(c.t("输入源", "Source"), selection: $w.degSourceMode) {
                    Text(c.t("蛋白反译", "Protein")).tag("protein")
                    Text("IUPAC DNA").tag("iupac")
                    Text(c.t("多序列 (FASTA/NAME=SEQ)", "MSA Sequences")).tag("msa")
                }.frame(width: 258)
                Text(c.t("最大简并度", "Max Deg")); TextField("64", text: $w.degMaxDegeneracy).frame(width: 48)
                Text(c.t("3′ 锚定 bp", "3′ Anchor")); TextField("5", text: $w.degThreePrimeExact).frame(width: 38)
                Text(c.t("目标 Tm", "Tm")); TextField("58", text: $w.degTargetTm).frame(width: 42)
                Spacer()
                Button(c.t("设计简并引物", "Design Degenerate")) {
                    c.work(c.t("简并引物设计", "Degenerate primers")) { try await runDegenerate() }
                }.buttonStyle(.borderedProminent).disabled(w.degInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || c.busy)
            }
            TextEditor(text: $w.degInput).font(.system(.callout, design: .monospaced)).frame(height: 108).border(.secondary.opacity(0.3))
            DegeneratePrimersVisualView(c: c, res: w.degResult, rawText: w.degOutput)
        }
    }

    // MARK: - 10. Sequencing / Primer Walking

    private var walkingView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "针对线性或环状长质粒/构筑物，按测序读长步长与重叠余量自动铺设全覆盖 Sanger 测序步行引物集，并一键复制订购 CSV。",
                "Tile full-coverage Sanger sequencing walking primers across linear or circular constructs with configurable read length, overlap, and one-click order CSV."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Text(c.t("读长 bp", "Read bp")); TextField("600", text: $w.walkReadLen).frame(width: 55)
                Text(c.t("重叠 bp", "Overlap bp")); TextField("100", text: $w.walkOverlap).frame(width: 50)
                Picker(c.t("链方向", "Strands"), selection: $w.walkStrandMode) {
                    Text(c.t("双链全覆盖", "Bidirectional")).tag("both")
                    Text(c.t("仅正向", "Forward Only")).tag("forward")
                    Text(c.t("仅反向", "Reverse Only")).tag("reverse")
                }.frame(width: 192)
                Text(c.t("目标 Tm", "Tm")); TextField("58", text: $w.walkTargetTm).frame(width: 44)
                Spacer()
                if !w.walkOrderCSV.isEmpty {
                    Button(c.t("复制订购 CSV", "Copy Order CSV")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(w.walkOrderCSV, forType: .string)
                        c.status = c.t("已复制测序步行引物订购 CSV", "Copied sequencing walking primer CSV")
                    }
                }
                Button(c.t("铺设测序引物", "Design Walking Set")) {
                    c.work(c.t("测序步行引物设计", "Primer walking")) { try await runWalking() }
                }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.busy)
            }
            PrimerWalkingVisualView(c: c, res: w.walkResult, rawText: w.walkOutput)
        }
    }

    // MARK: - 11. Nested / Semi-Nested PCR

    private var nestedView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "联动设计外引物对（Outer）与内引物对（Inner），严格校验内对嵌套于外对扩增区间内并检查跨对二聚体。",
                "Co-design outer and inner primer pairs (full nested or semi-nested) with strict coordinate nesting and cross-dimer checks."
            )).font(.callout).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker(c.t("模式", "Mode"), selection: $w.nestedMode) {
                        Text(c.t("全巢式 (Nested)", "Full Nested")).tag("nested")
                        Text(c.t("半巢式 (共用正向)", "Semi-Nested (Fwd)")).tag("semi_nested_forward")
                        Text(c.t("半巢式 (共用反向)", "Semi-Nested (Rev)")).tag("semi_nested_reverse")
                    }.frame(width: 236)
                    Spacer()
                    Button(c.t("设计巢式引物", "Design Nested PCR")) {
                        c.work(c.t("巢式 PCR 设计", "Nested PCR")) { try await runNested() }
                    }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.busy)
                }
                HStack(spacing: 6) {
                    Text(c.t("外产物 bp", "Outer bp")).font(.callout); TextField("350", text: $w.nestedOuterMin).frame(width: 52); Text("–"); TextField("1000", text: $w.nestedOuterMax).frame(width: 56)
                    Text(c.t("内产物 bp", "Inner bp")).font(.callout).padding(.leading, 8); TextField("100", text: $w.nestedInnerMin).frame(width: 52); Text("–"); TextField("300", text: $w.nestedInnerMax).frame(width: 52)
                    Spacer()
                }
            }
            NestedPCRVisualView(c: c, res: w.nestedResult, rawText: w.nestedOutput)
        }
    }

    // MARK: - 12. SNP Genotyping

    private var snpView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "支持侧翼分型扩增（自动避开全部已知 SNP）以及等位基因特异性 ARMS-PCR（3′ 末端精准锚定变异碱基，并可在 3′ 倒数第 2/3 位引入人工错配增强区分度）。",
                "Design SNP flanking primers (avoiding all supplied SNPs) and ARMS-PCR allele-specific primers (3′-terminal SNP anchor + optional -2/-3 destabilizing mismatch)."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Picker(c.t("模式", "Mode"), selection: $w.snpMode) {
                    Text(c.t("侧翼 + 等位基因特异", "Both (Flanking + ARMS)")).tag("both")
                    Text(c.t("仅侧翼扩增", "Flanking Only")).tag("flanking")
                    Text(c.t("仅 ARMS 等位基因特异", "ARMS Allele-Specific")).tag("allele_specific")
                }.frame(width: 254)
                Picker(c.t("人工错配", "Destab. MM"), selection: $w.snpMismatch) {
                    Text(c.t("自动 (-2/-3)", "Auto (-2/-3)")).tag("auto")
                    Text(c.t("倒数第 2 位 (-2)", "Penultimate (-2)")).tag("penultimate_2")
                    Text(c.t("倒数第 3 位 (-3)", "Antepenultimate (-3)")).tag("antepenultimate_3")
                    Text(c.t("无额外错配", "None")).tag("none")
                }.frame(width: 212)
                Spacer()
                Button(c.t("设计 SNP 分型引物", "Design SNP Primers")) {
                    c.work(c.t("SNP 分型引物设计", "SNP genotyping")) { try await runSNP() }
                }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.busy)
            }
            TextField(c.t("SNP 列表（逗号分隔：0起坐标:Ref:Alt[:标签]，如 120:A:G:rs1,180:C:T）", "SNPs (comma-separated: pos0:Ref:Alt[:label], e.g. 120:A:G:rs1)"), text: $w.snpSpecs)
                .font(.system(.callout, design: .monospaced))
            SNPGenotypingVisualView(c: c, res: w.snpResult, rawText: w.snpOutput)
        }
    }

    // MARK: - 13. Pre-Design BLAST Homology Masking

    private var homologyView: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "先使用本地 BLAST+ 扫描当前模板与所选参考库的高同源区段（自动排除模板自身完全匹配），将同源区合并为排除区间传给 Primer3，从设计源头避开交叉扩增。",
                "Scan the active template against the selected local BLAST+ reference panel (skipping exact self-hits), convert homologous spans into Primer3 excluded regions, and design specific primers."
            )).font(.callout).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Menu(c.design.refRelease.isEmpty
                         ? c.t("选择 BLAST 参考库…", "Select BLAST Reference…")
                         : c.t("参考库：", "BLAST Ref: ") + (c.design.refLabel.isEmpty ? c.t("已载入", "Loaded") : c.design.refLabel)) {
                        Button(c.t("内置参考面板（3 条转录本）", "Built-in Panel (3 Transcripts)")) {
                            c.work(c.t("准备内置 BLAST 参考库", "Prepare built-in BLAST panel")) { try await c.prepareReference() }
                        }
                        Button(c.t("索引当前项目全部序列（BLAST）", "Index All Project Sequences (BLAST)")) {
                            c.work(c.t("索引项目 BLAST 参考库", "Index project sequences")) { try await c.indexProjectReference() }
                        }.disabled(c.nav.pid.isEmpty || c.nav.sequences.isEmpty)
                    }
                    .fixedSize(horizontal: true, vertical: false)
                    Text(c.t("最小相似度 %", "Min Identity %")).font(.callout); TextField("80", text: $w.homMinIdentity).frame(width: 48)
                    Text(c.t("最小长度 bp", "Min Hit bp")).font(.callout); TextField("25", text: $w.homMinHitLen).frame(width: 48)
                    Spacer()
                    Button(c.t("屏蔽同源区并设计引物", "Mask & Design")) {
                        c.work(c.t("同源屏蔽引物设计", "Homology-masked design")) { try await runHomologyMasked() }
                    }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.design.refRelease.isEmpty || c.busy)
                }
            }
            HomologyMaskedVisualView(c: c, res: w.homResult, rawText: w.homOutput)
        }
    }

    // MARK: - Helpers & API Calls

    private func sliceOligoFromTemplate(start: Int, length: Int, strand: Int) -> String {
        let chars = Array(str(c.nav.sequence, "sequence").uppercased())
        let n = chars.count
        guard n >= 8 else { return "" }
        let isCirc = str(c.nav.sequence, "topology") == "circular"
        let ln = min(max(8, length), n)
        let st = isCirc ? ((start % n) + n) % n : min(max(0, start), max(0, n - ln))
        var raw = ""
        raw.reserveCapacity(ln)
        for i in 0..<ln {
            let idx = isCirc ? (st + i) % n : (st + i)
            if idx < n { raw.append(chars[idx]) }
        }
        return strand < 0 ? reverseComplement(raw) : raw
    }

    private func ensureSensiblePartnerCoords() {
        let seqLen = max(1, num(c.nav.sequence, "length"))
        guard seqLen >= 60 else { return }
        let fStart = Int(w.manualStart) ?? 20
        let curR = Int(w.partnerStart) ?? -1
        let rLen = min(max(18, Int(w.partnerLength) ?? 20), 26)
        if curR < 0 || curR >= seqLen - rLen || abs(curR - fStart) < 40 {
            let targetR = min(max(fStart + 280, fStart + 60), max(0, seqLen - rLen))
            w.partnerStart = String(targetR)
            w.partnerLength = String(rLen)
        }
    }

    private func resolvedPairSequences(fwdPrimer: Object, revPrimer: Object) -> (forward: String, reverse: String) {
        let fSeq = str(fwdPrimer, "sequence").isEmpty
            ? sliceOligoFromTemplate(start: Int(w.manualStart) ?? 0, length: Int(w.manualLength) ?? 20, strand: w.manualCoupledMode ? 1 : w.manualStrand)
            : str(fwdPrimer, "sequence")
        if w.manualCoupledMode {
            let rSeq = str(revPrimer, "sequence").isEmpty
                ? sliceOligoFromTemplate(start: Int(w.partnerStart) ?? 320, length: Int(w.partnerLength) ?? 20, strand: -1)
                : str(revPrimer, "sequence")
            return (fSeq, rSeq)
        }
        let manualP = w.manualPartner.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        if w.manualStrand >= 0 {
            return (fSeq, manualP)
        }
        return (manualP, fSeq)
    }

    private func scheduleManualEval() {
        guard c.ready, !c.sid.isEmpty else { return }
        w.manualEvalTask?.cancel()
        w.manualEvalTask = Task {
            do {
                try await runManualEval()
            } catch is CancellationError {
                return
            } catch {
                c.status = error.localizedDescription
            }
        }
    }

    private func nudgeManual(dStart: Int, dLen: Int) {
        let seqLen = max(1, num(c.nav.sequence, "length"))
        let curS = Int(w.manualStart) ?? 0
        let curL = Int(w.manualLength) ?? 20
        let nextL = min(80, max(8, curL + dLen))
        let isCirc = str(c.nav.sequence, "topology") == "circular"
        let nextS = isCirc ? ((curS + dStart) % seqLen + seqLen) % seqLen : min(max(0, seqLen - nextL), max(0, curS + dStart))
        if nextS == curS && nextL == curL { return }
        w.pushHistoryBeforeChange(seqID: c.sid)
        w.pairSavedNotice = ""
        w.manualStart = String(nextS)
        w.manualLength = String(nextL)
        c.ed.start = String(nextS)
        c.ed.end = String(min(seqLen, nextS + nextL))
        scheduleManualEval()
    }

    private func nudgePartner(dStart: Int, dLen: Int) {
        let seqLen = max(1, num(c.nav.sequence, "length"))
        let curS = Int(w.partnerStart) ?? 320
        let curL = Int(w.partnerLength) ?? 20
        let nextL = min(80, max(8, curL + dLen))
        let isCirc = str(c.nav.sequence, "topology") == "circular"
        let nextS = isCirc ? ((curS + dStart) % seqLen + seqLen) % seqLen : min(max(0, seqLen - nextL), max(0, curS + dStart))
        if nextS == curS && nextL == curL { return }
        w.pushHistoryBeforeChange(seqID: c.sid)
        w.pairSavedNotice = ""
        w.partnerStart = String(nextS)
        w.partnerLength = String(nextL)
        scheduleManualEval()
    }

    private func jumpManual(start: Int, length: Int, strand: Int, recordHistory: Bool = true) {
        let seqLen = max(1, num(c.nav.sequence, "length"))
        let clampedLen = min(80, max(8, length))
        let isCirc = str(c.nav.sequence, "topology") == "circular"
        let clampedStart = isCirc ? ((start % seqLen) + seqLen) % seqLen : min(max(0, seqLen - clampedLen), max(0, start))
        if recordHistory {
            w.pushHistoryBeforeChange(seqID: c.sid)
        }
        w.pairSavedNotice = ""
        w.manualStart = String(clampedStart)
        w.manualLength = String(clampedLen)
        w.manualStrand = w.manualCoupledMode ? 1 : strand
        c.ed.start = String(clampedStart)
        c.ed.end = String(min(seqLen, clampedStart + clampedLen))
        scheduleManualEval()
    }

    private func jumpPartner(start: Int, length: Int, recordHistory: Bool = true) {
        let seqLen = max(1, num(c.nav.sequence, "length"))
        let clampedLen = min(80, max(8, length))
        let isCirc = str(c.nav.sequence, "topology") == "circular"
        let clampedStart = isCirc ? ((start % seqLen) + seqLen) % seqLen : min(max(0, seqLen - clampedLen), max(0, start))
        if recordHistory {
            w.pushHistoryBeforeChange(seqID: c.sid)
        }
        w.pairSavedNotice = ""
        w.partnerStart = String(clampedStart)
        w.partnerLength = String(clampedLen)
        scheduleManualEval()
    }

    private func loadPairIntoDualTuner(fStart: Int, fLen: Int, rStart: Int, rLen: Int) {
        w.pushHistoryBeforeChange(seqID: c.sid)
        w.manualCoupledMode = true
        w.manualStrand = 1
        w.manualStart = String(max(0, fStart))
        w.manualLength = String(min(80, max(8, fLen)))
        w.partnerStart = String(max(0, rStart))
        w.partnerLength = String(min(80, max(8, rLen)))
        w.pairSavedNotice = ""
        scheduleManualEval()
    }

    private func undoManual() {
        guard let prev = w.manualHistory.popLast() else { return }
        w.manualCoupledMode = prev.coupled
        w.partnerStart = String(prev.partnerStart)
        w.partnerLength = String(prev.partnerLength)
        jumpManual(start: prev.start, length: prev.length, strand: prev.strand, recordHistory: false)
    }

    private func resetManualToBaseline() {
        guard let base = w.manualBaseline else { return }
        w.pushHistoryBeforeChange(seqID: c.sid)
        w.manualOptResult = [:]
        w.manualCoupledMode = base.coupled
        w.partnerStart = String(base.partnerStart)
        w.partnerLength = String(base.partnerLength)
        jumpManual(start: base.start, length: base.length, strand: base.strand, recordHistory: false)
    }

    private func runManualEval() async throws {
        guard let st = Int(w.manualStart), let ln = Int(w.manualLength) else {
            throw AppError(text: c.t("请输入整数起点和长度。", "Enter integer start and length."))
        }
        w.ensureBaseline(seqID: c.sid)
        let strand = w.manualCoupledMode ? 1 : w.manualStrand
        var body: Object = [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "start": st,
            "length": ln,
            "strand": strand,
            "target_tm_c": Double(w.manualTargetTm) ?? 60.0,
            "false_priming_max_mismatches": min(5, max(0, Int(w.manualMaxMM) ?? 5)),
            "conditions": ["polymerase": w.manualPolymerase],
        ]
        if w.manualCoupledMode {
            let rStart = Int(w.partnerStart) ?? 320
            let rLen = Int(w.partnerLength) ?? 20
            let revSeq = sliceOligoFromTemplate(start: rStart, length: rLen, strand: -1)
            let fwdSeq = sliceOligoFromTemplate(start: st, length: ln, strand: 1)
            if !revSeq.isEmpty { body["partner_sequence"] = revSeq }
            var revBody: Object = [
                "project_id": c.pid,
                "sequence_id": c.sid,
                "revision": num(c.nav.sequence, "revision"),
                "start": rStart,
                "length": rLen,
                "strand": -1,
                "target_tm_c": Double(w.manualTargetTm) ?? 60.0,
                "false_priming_max_mismatches": min(5, max(0, Int(w.manualMaxMM) ?? 5)),
                "conditions": ["polymerase": w.manualPolymerase],
            ]
            if !fwdSeq.isEmpty { revBody["partner_sequence"] = fwdSeq }
            w.manualMatchOutput = ""
            let fwdRes = try await c.api("/tools/primers/manual-evaluate", "POST", body)
            let revRes = try await c.api("/tools/primers/manual-evaluate", "POST", revBody)
            w.manualResult = fwdRes
            w.partnerResult = revRes
        } else {
            let partner = w.manualPartner.trimmingCharacters(in: .whitespacesAndNewlines)
            if !partner.isEmpty { body["partner_sequence"] = partner }
            w.manualMatchOutput = ""
            w.manualResult = try await c.api("/tools/primers/manual-evaluate", "POST", body)
            w.partnerResult = [:]
        }
    }

    private func runManualOptimize(targetReverse: Bool) async throws {
        let stStr = targetReverse ? w.partnerStart : w.manualStart
        let lnStr = targetReverse ? w.partnerLength : w.manualLength
        guard let st = Int(stStr), let ln = Int(lnStr) else {
            throw AppError(text: c.t("请输入整数起点和长度。", "Enter integer start and length."))
        }
        w.pushHistoryBeforeChange(seqID: c.sid)
        let rad = max(5, min(200, Int(w.manualOptRadius) ?? 30))
        let strand = targetReverse ? -1 : (w.manualCoupledMode ? 1 : w.manualStrand)
        var body: Object = [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "start": st,
            "length": ln,
            "strand": strand,
            "search_radius_bp": rad,
            "min_length": 18,
            "max_length": 26,
            "target_tm_c": Double(w.manualTargetTm) ?? 60.0,
            "false_priming_max_mismatches": min(5, max(0, Int(w.manualMaxMM) ?? 5)),
            "conditions": ["polymerase": w.manualPolymerase],
            "max_candidates": 8,
        ]
        if w.manualCoupledMode {
            let otherSeq = targetReverse
                ? sliceOligoFromTemplate(start: Int(w.manualStart) ?? 0, length: Int(w.manualLength) ?? 20, strand: 1)
                : sliceOligoFromTemplate(start: Int(w.partnerStart) ?? 320, length: Int(w.partnerLength) ?? 20, strand: -1)
            if !otherSeq.isEmpty { body["partner_sequence"] = otherSeq }
        } else {
            let partner = w.manualPartner.trimmingCharacters(in: .whitespacesAndNewlines)
            if !partner.isEmpty { body["partner_sequence"] = partner }
        }
        let res = try await c.api("/tools/primers/manual-optimize", "POST", body)
        w.manualOptResult = res
        w.manualMatchResult = [:]
        w.manualMatchOutput = ""
        if let best = res["best"] as? Object, let bp = best["primer"] as? Object {
            let bestStart = num(bp, "start")
            let bestLen = str(bp, "sequence").count
            let seqLen = max(1, num(c.nav.sequence, "length"))
            if targetReverse {
                w.partnerStart = String(bestStart)
                w.partnerLength = String(bestLen)
                try await runManualEval()
            } else {
                w.manualStart = String(bestStart)
                w.manualLength = String(bestLen)
                c.ed.start = String(bestStart)
                c.ed.end = String(min(seqLen, bestStart + bestLen))
                if w.manualCoupledMode {
                    try await runManualEval()
                } else {
                    w.manualResult = best
                }
            }
        }
    }

    private func saveManualPairToLibrary() async throws {
        guard !c.pid.isEmpty else {
            throw AppError(text: c.t("请先选择项目。", "Select a project first."))
        }
        let fPrimer = w.manualResult["primer"] as? Object ?? [:]
        let rPrimer = w.partnerResult["primer"] as? Object ?? [:]
        let pair = resolvedPairSequences(fwdPrimer: fPrimer, revPrimer: rPrimer)
        guard pair.forward.count >= 8, pair.reverse.count >= 8 else {
            throw AppError(text: c.t("存入引物库需要同时具备正向与反向引物序列（可切换“双侧联动 F+R”或填写对侧引物）。",
                                     "Both forward and reverse primer sequences are required to save a pair."))
        }
        let seqName = str(c.nav.sequence, "name").isEmpty ? "PrimerPair" : str(c.nav.sequence, "name")
        let defaultName = "\(seqName)_F\(w.manualStart)_R\(w.partnerStart)"
        let chosenName = w.pairSaveName.trimmingCharacters(in: .whitespacesAndNewlines)
        var body: Object = [
            "name": chosenName.isEmpty ? defaultName : chosenName,
            "forward": pair.forward,
            "reverse": pair.reverse,
            "notes": "Manual coupled tuner (pol=\(w.manualPolymerase), F@\(w.manualStart)x\(w.manualLength), R@\(w.partnerStart)x\(w.partnerLength))",
            "tags": ["manual-tuner", w.manualPolymerase],
        ]
        if !c.sid.isEmpty {
            body["sequence_id"] = c.sid
            body["revision"] = max(1, num(c.nav.sequence, "revision"))
        }
        _ = try await c.api("/projects/" + c.pid + "/primer-pairs/custom", "POST", body)
        c.studioState.savedPairs = items(try await c.api("/projects/" + c.pid + "/primer-pairs?limit=200"))
        w.pairSavedNotice = c.t("✓ 已存入引物库", "✓ Saved to Library")
        c.status = c.t("已将引物对「\(chosenName.isEmpty ? defaultName : chosenName)」存入项目引物库",
                       "Saved primer pair '\(chosenName.isEmpty ? defaultName : chosenName)' to Project Primer Library")
    }

    private func runMatchPartner() async throws {
        let primer = w.manualResult["primer"] as? Object ?? [:]
        let seq = str(primer, "sequence")
        guard !seq.isEmpty else { return }
        let body: Object = [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "locked_sequence": seq,
            "locked_side": w.manualStrand == 1 ? "forward" : "reverse",
            "false_priming_max_mismatches": min(5, max(0, Int(w.manualMaxMM) ?? 5)),
            "parameters": ["conditions": ["polymerase": w.manualPolymerase]],
        ]
        let res = try await c.api("/tools/primers/match-partner", "POST", body)
        w.manualMatchResult = res
        w.manualMatchOutput = pretty(res)
    }

    private func runTemplateStructure() async throws {
        let res = try await c.api("/tools/primers/template-structure", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "window_bp": Int(w.tsWindow) ?? 60,
            "step_bp": Int(w.tsStep) ?? 15,
            "dg_threshold_kcal_mol": Double(w.tsDgThreshold) ?? -4.5,
        ])
        c.ed.templateStructureRegions = res["regions"] as? [Object] ?? []
        w.tsResult = res
        w.tsOutput = pretty(res)
    }

    private func runDegenerate() async throws {
        var body: Object = [
            "max_degeneracy": Int(w.degMaxDegeneracy) ?? 64,
            "three_prime_exact_bp": Int(w.degThreePrimeExact) ?? 5,
            "target_tm_c": Double(w.degTargetTm) ?? 58.0,
        ]
        let raw = w.degInput.trimmingCharacters(in: .whitespacesAndNewlines)
        if w.degSourceMode == "protein" {
            body["protein_sequence"] = raw
        } else if w.degSourceMode == "iupac" {
            body["iupac_sequence"] = raw
        } else {
            var seqs: [Object] = []
            if raw.hasPrefix(">") {
                var curN = "", curS = ""
                for line in raw.split(separator: "\n").map({ $0.trimmingCharacters(in: .whitespaces) }) {
                    if line.hasPrefix(">") {
                        if !curN.isEmpty && !curS.isEmpty { seqs.append(["name": curN, "sequence": curS]) }
                        curN = String(line.dropFirst()).trimmingCharacters(in: .whitespaces)
                        curS = ""
                    } else { curS += line }
                }
                if !curN.isEmpty && !curS.isEmpty { seqs.append(["name": curN, "sequence": curS]) }
            } else {
                for line in raw.split(separator: "\n") {
                    let parts = line.split(separator: "=", maxSplits: 1)
                    if parts.count == 2 {
                        seqs.append(["name": parts[0].trimmingCharacters(in: .whitespaces), "sequence": parts[1].trimmingCharacters(in: .whitespaces)])
                    }
                }
            }
            guard seqs.count >= 2 else {
                throw AppError(text: c.t("MSA 模式需至少输入 2 条序列（NAME=DNA 或 FASTA）。", "MSA mode requires at least 2 sequences (NAME=DNA or FASTA)."))
            }
            body["sequences"] = seqs
        }
        let res = try await c.api("/tools/primers/degenerate", "POST", body)
        w.degResult = res
        w.degOutput = pretty(res)
    }

    private func runWalking() async throws {
        let res = try await c.api("/tools/primers/walking", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "read_length_bp": Int(w.walkReadLen) ?? 600,
            "overlap_bp": Int(w.walkOverlap) ?? 100,
            "strand_mode": w.walkStrandMode,
            "target_tm_c": Double(w.walkTargetTm) ?? 58.0,
        ])
        w.walkOrderCSV = str(res, "order_csv")
        w.walkResult = res
        w.walkOutput = pretty(res)
    }

    private func runNested() async throws {
        let res = try await c.api("/tools/primers/nested", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "mode": w.nestedMode,
            "outer_product_min": Int(w.nestedOuterMin) ?? 350,
            "outer_product_max": Int(w.nestedOuterMax) ?? 1000,
            "inner_product_min": Int(w.nestedInnerMin) ?? 100,
            "inner_product_max": Int(w.nestedInnerMax) ?? 300,
        ])
        w.nestedResult = res
        w.nestedOutput = pretty(res)
    }

    private func runSNP() async throws {
        var snps: [Object] = []
        for token in w.snpSpecs.split(separator: ",") {
            let parts = token.split(separator: ":").map { $0.trimmingCharacters(in: .whitespaces) }
            guard parts.count >= 3, let pos = Int(parts[0]) else { continue }
            var item: Object = ["position": pos, "ref_base": parts[1], "alt_base": parts[2]]
            if parts.count >= 4 && !parts[3].isEmpty { item["label"] = parts[3] }
            snps.append(item)
        }
        guard !snps.isEmpty else {
            throw AppError(text: c.t("请按 POS:REF:ALT 格式输入至少 1 个 SNP。", "Enter at least 1 SNP in POS:REF:ALT format."))
        }
        let res = try await c.api("/tools/primers/snp-genotyping", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "snps": snps,
            "mode": w.snpMode,
            "destabilizing_mismatch": w.snpMismatch,
        ])
        w.snpResult = res
        w.snpOutput = pretty(res)
    }

    private func runHomologyMasked() async throws {
        let res = try await c.api("/tools/primers/homology-masked", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "reference_release_id": c.design.refRelease,
            "min_identity_percent": Double(w.homMinIdentity) ?? 80.0,
            "min_hit_length_bp": Int(w.homMinHitLen) ?? 25,
        ])
        w.homResult = res
        w.homOutput = pretty(res)
    }
}

// MARK: - Primer Premier 6-Style Interactive Double-Strand Sequence Strip

@MainActor private struct PrimerSequenceTunerStrip: View {
    @ObservedObject var c: Client
    let templateSeq: String
    let isCircular: Bool
    let start: Int
    let length: Int
    let strand: Int
    var sideBadge: String = ""
    let scoreVal: Double?
    let primerObj: Object
    let onNudge: (Int, Int) -> Void
    let onJumpStart: (Int) -> Void
    var onQuickOptimize: (() -> Void)? = nil

    private struct BaseCell: Identifiable {
        let id: Int
        let coord: Int
        let top: Character
        let bot: Character
        let inPrimer: Bool
        let in3pAnchor: Bool
        let isPrimer5p: Bool
        let isPrimer3p: Bool
    }

    private func compChar(_ ch: Character) -> Character {
        switch ch {
        case "A": return "T"
        case "T", "U": return "A"
        case "C": return "G"
        case "G": return "C"
        default: return "N"
        }
    }

    private static let baseColorA = DesignTokens.dynamic(
        light: NSColor(calibratedRed: 0.08, green: 0.49, blue: 0.22, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.29, green: 0.87, blue: 0.50, alpha: 1.0)
    )
    private static let baseColorC = DesignTokens.dynamic(
        light: NSColor(calibratedRed: 0.11, green: 0.35, blue: 0.80, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.40, green: 0.68, blue: 0.99, alpha: 1.0)
    )
    private static let baseColorG = DesignTokens.dynamic(
        light: NSColor(calibratedRed: 0.71, green: 0.34, blue: 0.04, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.98, green: 0.75, blue: 0.20, alpha: 1.0)
    )
    private static let baseColorT = DesignTokens.dynamic(
        light: NSColor(calibratedRed: 0.75, green: 0.13, blue: 0.17, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.97, green: 0.45, blue: 0.45, alpha: 1.0)
    )

    private func baseTint(_ ch: Character) -> Color {
        switch ch {
        case "A": return Self.baseColorA
        case "C": return Self.baseColorC
        case "G": return Self.baseColorG
        case "T": return Self.baseColorT
        default: return .secondary
        }
    }

    private func buildCells() -> [BaseCell] {
        let chars = Array(templateSeq)
        let n = chars.count
        guard n > 0 else { return [] }
        let flank = 22
        let clampedLen = min(max(8, length), n)
        let clampedStart = isCircular ? ((start % n) + n) % n : min(max(0, start), max(0, n - clampedLen))
        let totalCols = min(n, clampedLen + flank * 2)
        let winStartOffset: Int
        if isCircular {
            winStartOffset = -flank
        } else {
            let idealLeft = max(0, clampedStart - flank)
            let rightBound = min(n, idealLeft + totalCols)
            let adjustedLeft = max(0, rightBound - totalCols)
            winStartOffset = adjustedLeft - clampedStart
        }

        var out: [BaseCell] = []
        out.reserveCapacity(totalCols)
        for i in 0..<totalCols {
            let rel = winStartOffset + i // 0 ..< clampedLen means inside primer
            let coord = isCircular ? (((clampedStart + rel) % n) + n) % n : (clampedStart + rel)
            guard coord >= 0 && coord < n else { continue }
            let topCh = chars[coord]
            let inPrimer = rel >= 0 && rel < clampedLen
            let in3p: Bool
            let is5p: Bool
            let is3p: Bool
            if strand >= 0 {
                in3p = inPrimer && (rel >= clampedLen - 5)
                is5p = (rel == 0)
                is3p = (rel == clampedLen - 1)
            } else {
                in3p = inPrimer && (rel < 5)
                is5p = (rel == clampedLen - 1)
                is3p = (rel == 0)
            }
            out.append(BaseCell(
                id: i,
                coord: coord,
                top: topCh,
                bot: compChar(topCh),
                inPrimer: inPrimer,
                in3pAnchor: in3p,
                isPrimer5p: is5p,
                isPrimer3p: is3p
            ))
        }
        return out
    }

    var body: some View {
        let cells = buildCells()
        let accent: Color = strand >= 0 ? .blue : .indigo
        VStack(alignment: .leading, spacing: 6) {
            metricsHeaderBar
            sequenceScrollStrip(cells: cells, accent: accent)
            nudgeControlsBar
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private var metricsHeaderBar: some View {
        let seqStr = str(primerObj, "sequence")
        let tmVal = (primerObj["tm_c"] as? Double).map { String(format: "%.1f°C", $0) } ?? "—"
        let gcVal = (primerObj["gc_percent"] as? Double).map { String(format: "%.0f%%", $0) } ?? "—"
        let hpDg = ((primerObj["hairpin"] as? Object)?["delta_g_kcal_mol"] as? Double).map { String(format: "%.1f", $0) } ?? "0.0"
        let hdDg = ((primerObj["homodimer"] as? Object)?["delta_g_kcal_mol"] as? Double).map { String(format: "%.1f", $0) } ?? "0.0"
        let clamp3p = num(primerObj, "three_prime_gc_in_last_5")
        return HStack(spacing: 8) {
            if !sideBadge.isEmpty {
                Text(sideBadge)
                    .font(.subheadline.bold())
                    .padding(.horizontal, 6).padding(.vertical, 2)
                    .background((strand >= 0 ? Color.blue : Color.purple).opacity(0.16), in: Capsule())
                    .foregroundStyle(strand >= 0 ? Color.blue : Color.purple)
                    .fixedSize()
            }
            if let sc = scoreVal {
                let sCol: Color = sc >= 85 ? DesignTokens.statusPass : (sc >= 65 ? DesignTokens.statusWarn : DesignTokens.statusError)
                Text(String(format: "%.1f / 100", sc))
                    .font(.system(.callout, design: .rounded).bold())
                    .padding(.horizontal, 8).padding(.vertical, 2)
                    .background(sCol.opacity(0.14), in: Capsule())
                    .foregroundStyle(sCol)
                    .fixedSize()
            }
            if !seqStr.isEmpty {
                Text("5'-\(seqStr)-3'")
                    .font(.system(.callout, design: .monospaced).bold())
                    .lineLimit(1).truncationMode(.middle)
                    .textSelection(.enabled)
                Button(c.t("复制", "Copy")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(seqStr, forType: .string)
                    c.status = c.t("已复制引物序列", "Copied primer sequence")
                }.controlSize(.small).fixedSize()
            }
            if let onQuickOptimize {
                Button {
                    onQuickOptimize()
                } label: {
                    Label(c.t("调优", "Opt"), systemImage: "sparkles")
                }
                .controlSize(.small)
                .disabled(c.busy)
                .fixedSize()
            }
            Spacer(minLength: 4)
            Text("Tm \(tmVal) · GC \(gcVal) · 3′GC \(clamp3p)/5 · HP \(hpDg) · HD \(hdDg)")
                .font(.system(.subheadline, design: .monospaced))
                .foregroundStyle(.secondary)
                .lineLimit(1)
        }
    }

    private func sequenceScrollStrip(cells: [BaseCell], accent: Color) -> some View {
        ScrollView(.horizontal, showsIndicators: true) {
            HStack(spacing: 0) {
                ForEach(cells) { cell in
                    baseCellColumn(cell: cell, accent: accent)
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 4)
        }
        .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 5))
        .overlay(RoundedRectangle(cornerRadius: 5).stroke(accent.opacity(0.25), lineWidth: 0.8))
    }

    private func baseCellColumn(cell: BaseCell, accent: Color) -> some View {
        let colBg: Color = cell.in3pAnchor ? accent.opacity(0.24) : (cell.inPrimer ? accent.opacity(0.11) : Color.clear)
        return VStack(spacing: 1) {
            Text(cell.coord % 10 == 0 ? "\(cell.coord)" : "")
                .font(.system(size: 9.5, design: .monospaced))
                .foregroundStyle(.secondary)
                .frame(height: 12)
                .fixedSize(horizontal: true, vertical: false)
            Group {
                if strand >= 0 && cell.inPrimer {
                    Text(cell.isPrimer5p ? "5" : (cell.isPrimer3p ? "▸" : "─"))
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(cell.in3pAnchor ? DesignTokens.statusPass : accent)
                } else {
                    Text(" ").font(.system(size: 10))
                }
            }.frame(height: 12)
            Text(String(cell.top))
                .font(.system(size: 12.5, weight: cell.inPrimer && strand >= 0 ? .bold : .regular, design: .monospaced))
                .foregroundStyle(cell.inPrimer && strand >= 0 ? baseTint(cell.top) : baseTint(cell.top).opacity(0.65))
            Text(String(cell.bot))
                .font(.system(size: 12.5, weight: cell.inPrimer && strand < 0 ? .bold : .regular, design: .monospaced))
                .foregroundStyle(cell.inPrimer && strand < 0 ? baseTint(cell.bot) : baseTint(cell.bot).opacity(0.58))
            Group {
                if strand < 0 && cell.inPrimer {
                    Text(cell.isPrimer3p ? "◂" : (cell.isPrimer5p ? "5" : "─"))
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundStyle(cell.in3pAnchor ? DesignTokens.statusPass : accent)
                } else {
                    Text(" ").font(.system(size: 10))
                }
            }.frame(height: 12)
        }
        .frame(width: 14)
        .padding(.vertical, 2)
        .background(colBg)
        .contentShape(Rectangle())
        .onTapGesture { onJumpStart(cell.coord) }
        .help(c.t("坐标 \(cell.coord) (\(cell.top)) · 点击直接跳到此起点", "Position \(cell.coord) (\(cell.top)) · Click to jump primer start here"))
    }

    private var nudgeControlsBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                HStack(spacing: 4) {
                    Text("5′").font(.callout.bold()).foregroundStyle(.secondary)
                    Button(c.t("◀ 延伸", "◀ Ext")) {
                        if strand >= 0 { onNudge(-1, 1) } else { onNudge(0, 1) }
                    }.controlSize(.small)
                    Button(c.t("缩短 ▶", "Trim ▶")) {
                        if strand >= 0 { onNudge(1, -1) } else { onNudge(0, -1) }
                    }.controlSize(.small).disabled(length <= 8)
                }
                Divider().frame(height: 16)
                HStack(spacing: 4) {
                    Text(c.t("滑动", "Slide")).font(.callout.bold()).foregroundStyle(.secondary)
                    Button("◀◀ -5") { onNudge(-5, 0) }.controlSize(.small)
                    Button("◀ -1") { onNudge(-1, 0) }.controlSize(.small)
                    Button("+1 ▶") { onNudge(1, 0) }.controlSize(.small)
                    Button("+5 ▶▶") { onNudge(5, 0) }.controlSize(.small)
                }
                Divider().frame(height: 16)
                HStack(spacing: 4) {
                    Text("3′").font(.callout.bold()).foregroundStyle(DesignTokens.statusPass)
                    Button(c.t("◀ 缩短", "◀ Trim")) {
                        if strand >= 0 { onNudge(0, -1) } else { onNudge(1, -1) }
                    }.controlSize(.small).disabled(length <= 8)
                    Button(c.t("延伸 ▶", "Ext ▶")) {
                        if strand >= 0 { onNudge(0, 1) } else { onNudge(-1, 1) }
                    }.controlSize(.small)
                }
                Divider().frame(height: 16)
                Text(c.t("点击任意碱基定位 · 深色=3′ 5bp 锚定区", "Click any base to jump · Dark=3′ 5bp anchor"))
                    .font(.callout).foregroundStyle(.secondary).lineLimit(1)
            }
            .padding(.vertical, 1)
        }
    }
}

// MARK: - Visual Score Breakdown Bars (Replaces Raw Penalty JSON)

@MainActor private struct ManualScoreBreakdownView: View {
    @ObservedObject var c: Client
    let scoreVal: Double
    let breakdown: Object

    private var rows: [(label: String, pen: Double, cap: Double)] {
        [
            (c.t("Tm 偏差", "Tm Offset"), breakdown["tm_penalty"] as? Double ?? 0, 25),
            (c.t("GC 含量", "GC Content"), breakdown["gc_penalty"] as? Double ?? 0, 18),
            (c.t("3′ GC 夹", "3′ GC Clamp"), breakdown["clamp_penalty"] as? Double ?? 0, 6),
            (c.t("长同聚物", "Homopolymer"), breakdown["homopolymer_penalty"] as? Double ?? 0, 20),
            (c.t("发夹 ΔG", "Hairpin ΔG"), breakdown["hairpin_penalty"] as? Double ?? 0, 20),
            (c.t("同二聚体", "Homodimer"), breakdown["homodimer_penalty"] as? Double ?? 0, 20),
            (c.t("异二聚体", "Heterodimer"), breakdown["heterodimer_penalty"] as? Double ?? 0, 15),
            (c.t("模板假引发", "False Priming"), breakdown["false_priming_penalty"] as? Double ?? 0, 30),
        ]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(c.t("评分扣分明细", "Quality Score Breakdown")).font(.callout.bold())
                Spacer()
                Text(String(format: "%.1f / 100", scoreVal))
                    .font(.system(.callout, design: .monospaced).bold())
                    .foregroundStyle(scoreVal >= 85 ? DesignTokens.statusPass : (scoreVal >= 65 ? DesignTokens.statusWarn : DesignTokens.statusError))
            }
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 6) {
                    Text(row.label).font(.subheadline).frame(width: 82, alignment: .leading)
                    GeometryReader { geo in
                        let frac = min(1.0, max(0.0, row.pen / max(1.0, row.cap)))
                        ZStack(alignment: .leading) {
                            RoundedRectangle(cornerRadius: 3).fill(Color.secondary.opacity(0.14))
                            if row.pen > 0.05 {
                                RoundedRectangle(cornerRadius: 3)
                                    .fill(row.pen >= 10 ? DesignTokens.statusError.opacity(0.85) : DesignTokens.statusWarn.opacity(0.85))
                                    .frame(width: max(4, geo.size.width * CGFloat(frac)))
                            }
                        }
                    }
                    .frame(height: 7)
                    Text(row.pen <= 0.05 ? "✓ 0" : String(format: "-%.1f", row.pen))
                        .font(.system(.subheadline, design: .monospaced).weight(row.pen > 0.05 ? .semibold : .regular))
                        .foregroundStyle(row.pen <= 0.05 ? DesignTokens.statusPass : (row.pen >= 10 ? DesignTokens.statusError : DesignTokens.statusWarn))
                        .frame(width: 38, alignment: .trailing)
                }
            }
        }
        .padding(7)
        .background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 6))
    }
}

// MARK: - Structured Right Pane (Top Auto-Optimize Candidates, Secondary Structures, Matched Partners & Collapsible JSON)

@MainActor private struct ManualRightResultsPane: View {
    @ObservedObject var c: Client
    @ObservedObject var w: PrimerWorkflowsState
    let onPickCandidate: (Int, Int, Int) -> Void
    let onLoadPairToDual: (Int, Int, Int, Int) -> Void

    var body: some View {
        let topCands = w.manualOptResult["top_candidates"] as? [Object] ?? []
        let primer = w.manualResult["primer"] as? Object ?? [:]
        let matchCands = ((w.manualMatchResult["design"] as? Object)?["candidates"] as? [Object]) ?? []

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !topCands.isEmpty {
                        topCandidatesSection(topCands)
                    }
                    if !matchCands.isEmpty {
                        matchedPartnersSection(matchCands)
                    }
                    if !primer.isEmpty {
                        secondaryStructuresSection(primer)
                    } else {
                        ReadableEmptyState(
                            icon: "sparkles.rectangle.stack",
                            title: c.t("尚未评估当前引物", "No Primer Evaluation Yet"),
                            message: c.t("点击上方“评估”或“智能调优 (最高分)”，将在此展示结构化扣分明细、Top 候选榜与二级结构碱基配对图。",
                                         "Click Eval or Auto-Optimize above to view ranked candidates and secondary structure diagrams."),
                            minHeight: 130
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(6)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.4), in: RoundedRectangle(cornerRadius: 6))

            if !w.manualResult.isEmpty || !w.manualMatchOutput.isEmpty {
                RawJSONDisclosure(c: c, rawText: w.manualMatchOutput.isEmpty ? pretty(w.manualResult) : w.manualMatchOutput)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder
    private func topCandidatesSection(_ topCands: [Object]) -> some View {
        Text(c.t("智能调优 Top \(topCands.count) 候选", "Auto-Optimize Top \(topCands.count) Candidates"))
            .font(.callout.bold()).foregroundStyle(.indigo)
        ForEach(Array(topCands.enumerated()), id: \.offset) { _, cand in
            topCandidateRow(cand)
        }
    }

    private func topCandidateRow(_ cand: Object) -> some View {
        let st = num(cand, "start")
        let ln = num(cand, "length_bp")
        let strnd = num(cand, "strand")
        let sc = cand["quality_score"] as? Double ?? 0
        let tm = cand["tm_c"] as? Double ?? 0
        let gc = cand["gc_percent"] as? Double ?? 0
        let dSt = num(cand, "delta_start_bp")
        let isCur = (w.manualCoupledMode && strnd < 0)
            ? (Int(w.partnerStart) == st && Int(w.partnerLength) == ln)
            : (Int(w.manualStart) == st && Int(w.manualLength) == ln && (w.manualCoupledMode ? 1 : w.manualStrand) == strnd)
        let scColor: Color = sc >= 85 ? DesignTokens.statusPass : (sc >= 65 ? DesignTokens.statusWarn : DesignTokens.statusError)
        let shiftTag = dSt >= 0 ? "+\(dSt)" : "\(dSt)"
        return Button {
            onPickCandidate(st, ln, strnd)
        } label: {
            HStack(spacing: 6) {
                Text("#\(num(cand, "rank"))").font(.subheadline.bold()).frame(width: 28, alignment: .leading)
                Text(String(format: "%.1f", sc))
                    .font(.system(.callout, design: .monospaced).bold())
                    .foregroundStyle(scColor)
                    .frame(width: 42, alignment: .trailing)
                Text("@\(st) (\(shiftTag)) · \(ln)nt")
                    .font(.system(.subheadline, design: .monospaced)).frame(width: 130, alignment: .leading)
                Text(String(format: "Tm %.1f° · GC %.0f%%", tm, gc))
                    .font(.subheadline).foregroundStyle(.secondary)
                Spacer(minLength: 2)
                if num(cand, "high_risk_false_priming") > 0 {
                    Text("FP:\(num(cand, "high_risk_false_priming"))").font(.subheadline.bold()).foregroundStyle(.red)
                }
            }
            .padding(.horizontal, 12).padding(.vertical, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(isCur ? Color.indigo.opacity(0.16) : Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 5))
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(isCur ? Color.indigo : Color.clear, lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private func matchedPartnersSection(_ matchCands: [Object]) -> some View {
        Text(c.t("锁定反配对候选（\(matchCands.count) 对）", "Matched Partner Candidates (\(matchCands.count))"))
            .font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
        ForEach(Array(matchCands.prefix(5).enumerated()), id: \.offset) { idx, pair in
            let f = pair["forward"] as? Object ?? [:]
            let r = pair["reverse"] as? Object ?? [:]
            VStack(alignment: .leading, spacing: 3) {
                HStack {
                    Text("#\(idx + 1) · \(num(pair, "product_length")) bp").font(.callout.bold())
                    Spacer()
                    Button(c.t("双侧微调", "Tune F+R")) {
                        let fSt = num(f, "start")
                        let fLn = max(8, str(f, "sequence").count)
                        let rSt = num(r, "start")
                        let rLn = max(8, str(r, "sequence").count)
                        onLoadPairToDual(fSt, fLn, rSt, rLn)
                    }.controlSize(.small).buttonStyle(.borderedProminent).tint(DesignTokens.brandTeal)
                    Button(c.t("复制引物对", "Copy Pair")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString("F: \(str(f, "sequence"))\nR: \(str(r, "sequence"))", forType: .string)
                        c.status = c.t("已复制反配对引物", "Copied matched primer pair")
                    }.controlSize(.small)
                }
                Text("F: \(str(f, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                Text("R: \(str(r, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
            }
            .padding(6).background(.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 5))
        }
    }

    @ViewBuilder
    private func secondaryStructuresSection(_ primer: Object) -> some View {
        let hp = primer["hairpin"] as? Object ?? [:]
        let hd = primer["homodimer"] as? Object ?? [:]
        let partnerEval = w.manualResult["partner_evaluation"] as? Object
        let het = partnerEval?["heterodimer"] as? Object
        let hpDg = hp["delta_g_kcal_mol"] as? Double ?? 0
        let hdDg = hd["delta_g_kcal_mol"] as? Double ?? 0
        Text(c.t("二级结构碱基配对图", "Secondary Structure Pairing")).font(.callout.bold())
        structMiniCard(
            title: c.t("发夹", "Hairpin") + String(format: " · ΔG %.2f kcal/mol", hpDg),
            ascii: str(hp, "structure"),
            warn: hpDg <= -2.5
        )
        structMiniCard(
            title: c.t("同二聚体", "Homodimer") + String(format: " · ΔG %.2f kcal/mol", hdDg),
            ascii: str(hd, "structure"),
            warn: hdDg <= -5.5
        )
        if let het {
            let hetDg = het["delta_g_kcal_mol"] as? Double ?? 0
            structMiniCard(
                title: c.t("对侧异二聚体", "Partner Heterodimer") + String(format: " · ΔG %.2f kcal/mol", hetDg),
                ascii: str(het, "structure"),
                warn: hetDg <= -5.5
            )
        }
    }

    private func structMiniCard(title: String, ascii: String, warn: Bool) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.subheadline.bold()).foregroundStyle(warn ? DesignTokens.statusWarn : .secondary)
            ScrollView(.horizontal, showsIndicators: false) {
                Text(ascii.isEmpty ? c.t("无显著二级结构", "No significant structure") : ascii)
                    .font(.system(size: 12, design: .monospaced))
                    .textSelection(.enabled)
                    .padding(5)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 4))
        }
        .padding(5).background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 5))
    }
}
