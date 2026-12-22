import AppKit
import Foundation
import SwiftUI

// MARK: - Milestone M7 Unified State (Zero @State / @Observable / #Preview; CLT Safe)

enum M7SubTab: String, CaseIterable, Identifiable {
    case epigenetics, isothermal, translation, ivtQc, sirna
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .epigenetics: return lang == .en ? "CpG & BSP/MSP" : "CpG 与 BSP/MSP"
        case .isothermal: return lang == .en ? "LAMP & RPA" : "等温 LAMP/RPA"
        case .translation: return lang == .en ? "RBS & Kozak" : "RBS 与 Kozak"
        case .ivtQc: return lang == .en ? "IVT mRNA QC" : "IVT mRNA 质控"
        case .sirna: return lang == .en ? "siRNA / shRNA" : "siRNA / shRNA"
        }
    }
}

@MainActor final class M7ToolsState: ObservableObject {
    @Published var subTab: M7SubTab = .epigenetics

    // 1. Epigenetics (CpG Islands / Bisulfite Conversion / BSP & MSP)
    @Published var epiSeqInput = ""
    @Published var cpgMinLen = "200"
    @Published var cpgMinGC = "50"
    @Published var cpgMinOE = "0.60"
    @Published var cpgResult: Object = [:]
    @Published var bisulfiteResult: Object = [:]
    @Published var bsMode = "bsp"          // bsp | msp
    @Published var bsStrand = "sense"      // sense | antisense
    @Published var bsTargetTm = "58"
    @Published var bsMinNonCpG = "3"
    @Published var bsPrimerResult: Object = [:]
    @Published var epiShowRaw = false

    // 2. Isothermal (LAMP / RPA)
    @Published var isoMode = "lamp"        // lamp | rpa
    @Published var isoSeqInput = ""
    @Published var lampIncludeLoops = true
    @Published var lampLinker = ""
    @Published var lampResult: Object = [:]
    @Published var rpaProdMin = "100"
    @Published var rpaProdMax = "500"
    @Published var rpaTemp = "39"
    @Published var rpaIncludeExo = true
    @Published var rpaResult: Object = [:]
    @Published var isoShowRaw = false

    // 3a. Translation Initiation (RBS & Kozak)
    @Published var rnaSeqInput = ""
    @Published var transMode = "both"      // both | rbs | kozak
    @Published var transStartIdx = ""
    @Published var transScanAll = false
    @Published var transResult: Object = [:]

    // 3b. IVT mRNA Template QC
    @Published var ivtSeqInput = ""
    @Published var ivtCapping = "auto"     // auto | cleancap_ag | canonical_ggg
    @Published var ivtMinPolyA = "80"
    @Published var ivtResult: Object = [:]

    // 3c. siRNA / shRNA Design
    @Published var siSeqInput = ""
    @Published var siLength = 19
    @Published var siFilterPol3 = true
    @Published var siVector = "plko1_agei_ecori"
    @Published var siLoop = ""
    @Published var siReleaseID = ""
    @Published var siResult: Object = [:]
    @Published var rnaShowRaw = false

    func reset() {
        cpgResult = [:]; bisulfiteResult = [:]; bsPrimerResult = [:]
        lampResult = [:]; rpaResult = [:]
        transResult = [:]; ivtResult = [:]; siResult = [:]
        epiShowRaw = false; isoShowRaw = false; rnaShowRaw = false
    }

    func loadCpGDemo() {
        // Non-repetitive CpG-free flanks (with non-CpG C's) + central 240 bp CpG island (GC > 65%, O/E > 0.85)
        let leftFlank = "TGACCTTCCTAGCACTGAATCACTCACTTGGATAGTCCTCAACTGGTCCAGTCACTTACCATGACCTCCATTCAACTGGCATTCCTAGCAATAGTCACTCATGGTCAGACCTTCCTACCAAACTCCATCACTGGTCATTCCAGCAATACTCACTTAG"
        let island = "CGCGTAGCGCTAGCCGATCGATCGCGCTAGCGTACGCGATCGCTAGCGCGATCGTACGCGCTAGCCGATCGCGATACGCTAGCGATCGCGTAGCGCTAGCCGATCGATCGCGCTAGCGTACGCGATCGCTAGCGCGATCGTACGCGCTAGCCGATCGCGATACGCTAGCGATCGCGTAGCGCTAGCCGATCGATCGCGCTAGCGTACGCGATCGCTAGCGCGATCGTACGCGCTAGCCGATCG"
        let rightFlank = "GTCATCAACTGACCTTCCTACCAGTAGTCACTCACTTGGAGTCCAGTCCTCAACTGTCATCCAGCAATAGTCACTGGTTGGAGATCCTCAACTTGACCTCCATAGCAATAGTCACTCACTTAGTCAGTCCTCAACTGACCTTCCTAGCATTAGTCAC"
        epiSeqInput = leftFlank + island + rightFlank
    }

    func loadTransDemo() {
        rnaSeqInput = "TCTAGAAATAATTTTGTTTAACTTTAAGAAGGAGATATACCATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATAA"
    }

    func loadIvtDemo() {
        let t7 = "TAATACGACTCACTATAAG"
        let utr5 = "GGAAATAAGAGAGAAAAGAAGAGTAAGAAGAAATATAAGAGCCACC"
        let cds = "ATGGCCAGCAAGGGCGAAGAACTGTTCACCGGCGTGGTGCCCATCCTGGTGGAGCTGGACGGCGACGTGAACGGCCACAAGTTCAGCGTGAGCGGCGAGGGCGAGGGCGACGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTGGTGACCACCTTCAGCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTAA"
        let utr3 = "GCTCGCTTTCTTGCTGTCCAATTTCTATTAAAGGTTCCTTTGTTCCCTAAGTCCAACTACTAAACTGGGGGATATTATGAAGGGCCTTGAGCATCTGGATTCTGCCTAATAAAAAACATTTATTTTCATTGC"
        let polyA = String(repeating: "A", count: 30) + "GCATATGACT" + String(repeating: "A", count: 70)
        let lin = "CGAAGAGCGGATCC"  // 1-nt spacer + reverse BspQI/SapI (GAAGAGC) -> exact 0-nt flush tail!
        ivtSeqInput = t7 + utr5 + cds + utr3 + polyA + lin
    }
}

// MARK: - Main Container View inside Design Studio

@MainActor struct M7ToolsContainerView: View {
    @ObservedObject var c: Client
    @ObservedObject var m7: M7ToolsState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollablePillTabBar(items: M7SubTab.allCases, selection: $m7.subTab) { $0.title(c.lang) }

            Group {
                switch m7.subTab {
                case .epigenetics: epigeneticsView
                case .isothermal: isothermalView
                case .translation: translationView
                case .ivtQc: ivtQcView
                case .sirna: sirnaView
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .clipped()
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    // Helper: construct SequenceSource JSON from inline text or active project sequence.
    private func sequencePayload(_ inlineText: String) -> Object? {
        let clean = inlineText.trimmingCharacters(in: .whitespacesAndNewlines)
        if !clean.isEmpty {
            return ["sequence": clean]
        }
        if !c.pid.isEmpty && !c.sid.isEmpty {
            return ["project_id": c.pid, "sequence_id": c.sid]
        }
        return nil
    }

    private func copyText(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        c.status = c.t("已复制到剪贴板", "Copied to clipboard")
    }

    private func metricPill(_ label: String, _ value: String, color: Color = .primary) -> some View {
        VStack(alignment: .center, spacing: 3) {
            Text(label).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary).lineLimit(1)
            Text(value).font(.system(size: 15, weight: .bold, design: .rounded)).foregroundStyle(color).lineLimit(1).minimumScaleFactor(0.82).truncationMode(.tail).textSelection(.enabled)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .frame(minWidth: 114, minHeight: 62, maxHeight: 62, alignment: .center)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 7))
        .help("\(label): \(value)")
    }

    // MARK: - 1. Epigenetics (CpG Islands / Bisulfite Conversion / BSP & MSP)

    private var epigeneticsView: some View {
        let hasInput = !m7.epiSeqInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !c.sid.isEmpty
        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "Gardiner-Garden & Frommer 滑动窗口 CpG 岛检测、正反链亚硫酸氢盐转化模拟（甲基化 vs 非甲基化），以及 BSP（避开 CpG 位点）与 MSP（M/U 配对 3′ 端锚定 CpG）引物设计。",
                "Gardiner-Garden & Frommer sliding-window CpG island detection, sense/antisense bisulfite conversion simulation, and BSP (CpG-free) or MSP (paired M/U 3'-CpG anchored) primer design."
            )).font(.callout).foregroundStyle(.secondary)
            epiControlsBar(hasInput: hasInput)
            epiResultsScrollView
        }
    }

    @ViewBuilder private func epiControlsBar(hasInput: Bool) -> some View {
        HStack(spacing: 6) {
            TextField(c.t("留空使用当前打开序列，或粘贴 DNA 启动子序列…", "Leave blank to use active sequence, or paste promoter DNA…"), text: $m7.epiSeqInput)
                .font(.system(.callout, design: .monospaced))
            Button(c.t("载入示例", "Demo")) { m7.loadCpGDemo() }
        }
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(c.t("岛长≥", "Len≥")).font(.callout); TextField("200", text: $m7.cpgMinLen).frame(width: 44)
                Text("GC%≥").font(.callout); TextField("50", text: $m7.cpgMinGC).frame(width: 38)
                Text("O/E≥").font(.callout); TextField("0.60", text: $m7.cpgMinOE).frame(width: 42)
                Spacer(minLength: 4)
                Button(c.t("检测 CpG 岛", "Find CpG Islands")) {
                    c.work(c.t("检测 CpG 岛", "Detect CpG islands")) { try await runCpGIslands() }
                }.disabled(!hasInput || c.busy)
                Button(c.t("亚硫酸氢盐转化", "Bisulfite Convert")) {
                    c.work(c.t("亚硫酸氢盐转化模拟", "Bisulfite convert")) { try await runBisulfiteConvert() }
                }.disabled(!hasInput || c.busy)
            }
            HStack(spacing: 8) {
                Picker("", selection: $m7.bsMode) {
                    Text("BSP").tag("bsp")
                    Text("MSP (M/U)").tag("msp")
                }.labelsHidden().pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill).fixedSize()
                Picker("", selection: $m7.bsStrand) {
                    Text(c.t("正链", "Sense")).tag("sense")
                    Text(c.t("反链", "Anti")).tag("antisense")
                }.labelsHidden().frame(width: 98)
                Text("Tm").font(.callout); TextField("58", text: $m7.bsTargetTm).frame(width: 40)
                Spacer(minLength: 4)
                Button(c.t("设计 BSP/MSP 引物", "Design Primers")) {
                    c.work(c.t("亚硫酸氢盐引物设计", "Bisulfite primers")) { try await runBisulfitePrimers() }
                }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
            }
        }
    }

    private var epiResultsScrollView: some View {
        let islands = m7.cpgResult["islands"] as? [Object] ?? []
        let bsCands = m7.bsPrimerResult["candidates"] as? [Object] ?? []
        let bsWarns = m7.bsPrimerResult["warnings"] as? [String] ?? []
        let hasData = !m7.cpgResult.isEmpty || !m7.bisulfiteResult.isEmpty || !m7.bsPrimerResult.isEmpty
        return VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !m7.cpgResult.isEmpty { epiCpgSection(islands) }
                    if !m7.bisulfiteResult.isEmpty { epiBisulfiteSection }
                    if !m7.bsPrimerResult.isEmpty { epiPrimersSection(bsCands: bsCands, bsWarns: bsWarns) }
                    if !hasData {
                        ReadableEmptyState(
                            icon: "chart.bar.xaxis",
                            title: c.t("尚未运行表观遗传 CpG / 亚硫酸氢盐分析", "No Epigenetics Analysis Yet"),
                            message: c.t("点击上方“载入 CpG 示例”后运行 CpG 岛检测、亚硫酸氢盐转化或 BSP/MSP 引物设计。",
                                         "Click Demo CpG above to run CpG island detection, bisulfite conversion, or BSP/MSP primer design.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if hasData {
                let rawObj = !m7.bsPrimerResult.isEmpty ? m7.bsPrimerResult : (!m7.cpgResult.isEmpty ? m7.cpgResult : m7.bisulfiteResult)
                RawJSONDisclosure(c: c, rawText: pretty(rawObj))
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder private func epiCpgSection(_ islands: [Object]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                metricPill(c.t("CpG 岛数", "CpG Islands"), "\(num(m7.cpgResult, "island_count"))", color: num(m7.cpgResult, "island_count") > 0 ? DesignTokens.statusPass : DesignTokens.statusWarn)
                metricPill(c.t("总 CpG 数", "Total CpGs"), "\(num(m7.cpgResult, "total_cpg_count"))")
                metricPill(c.t("全局 GC%", "Overall GC%"), String(format: "%.1f%%", m7.cpgResult["overall_gc_percent"] as? Double ?? 0))
                metricPill("Obs/Exp", String(format: "%.3f", m7.cpgResult["overall_obs_exp_cpg"] as? Double ?? 0))
            }
        }
        ForEach(Array(islands.enumerated()), id: \.offset) { _, isl in
            let gc = isl["gc_percent"] as? Double ?? 0
            let oe = isl["obs_exp_cpg"] as? Double ?? 0
            HStack(spacing: 8) {
                Text("Island #\(num(isl, "index"))").font(.callout.bold()).foregroundStyle(.blue)
                Text("[\(num(isl, "start")), \(num(isl, "end"))) · \(num(isl, "length_bp")) bp").font(.system(.callout, design: .monospaced))
                Text(String(format: "GC %.1f%% · O/E %.3f · %d CpGs", gc, oe, num(isl, "cpg_count"))).font(.callout)
                Spacer()
            }
            .padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    @ViewBuilder private var epiBisulfiteSection: some View {
        if let sense = m7.bisulfiteResult["sense"] as? Object {
            let mSeq = str(sense, "methylated_5to3")
            let uSeq = str(sense, "unmethylated_5to3")
            VStack(alignment: .leading, spacing: 3) {
                Text(c.t("正链亚硫酸氢盐转化（非 CpG C→T：\(num(sense, "non_cpg_c_converted_count")) 个 · CpG 位点：\(num(sense, "cpg_c_count")) 个）",
                         "Sense Bisulfite Conversion (Non-CpG C→T: \(num(sense, "non_cpg_c_converted_count")) · CpG sites: \(num(sense, "cpg_c_count")))")).font(.callout.bold())
                HStack {
                    Text("M: " + String(mSeq.prefix(95)) + (mSeq.count > 95 ? "…" : "")).font(.system(.subheadline, design: .monospaced))
                    Spacer()
                    Button(c.t("复制 M", "Copy M")) { copyText(mSeq) }.controlSize(.small)
                }
                HStack {
                    Text("U: " + String(uSeq.prefix(95)) + (uSeq.count > 95 ? "…" : "")).font(.system(.subheadline, design: .monospaced))
                    Spacer()
                    Button(c.t("复制 U", "Copy U")) { copyText(uSeq) }.controlSize(.small)
                }
            }
            .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    @ViewBuilder private func epiPrimersSection(bsCands: [Object], bsWarns: [String]) -> some View {
        if !bsWarns.isEmpty {
            Text(bsWarns.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn)
        }
        let mode = str(m7.bsPrimerResult, "mode")
        ForEach(Array(bsCands.enumerated()), id: \.offset) { _, cand in
            if mode == "bsp" {
                epiBspCard(cand)
            } else {
                epiMspCard(cand)
            }
        }
    }

    private func epiBspCard(_ cand: Object) -> some View {
        let f = cand["forward"] as? Object ?? [:]
        let r = cand["reverse"] as? Object ?? [:]
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("#\(num(cand, "rank")) BSP · \(num(cand, "amplicon_length_bp")) bp · \(num(cand, "cpg_sites_in_amplicon_count")) CpGs").font(.callout.bold())
                Spacer()
                Text(String(format: "ΔTm %.2f°C · Het %.2f kcal/mol", cand["delta_tm_c"] as? Double ?? 0, cand["heterodimer_dg_kcal_mol"] as? Double ?? 0)).font(.subheadline).foregroundStyle(.secondary)
                Button(c.t("复制", "Copy")) { copyText("BSP_F\t\(str(f, "sequence"))\nBSP_R\t\(str(r, "sequence"))") }.controlSize(.small)
            }
            Text("F (CpG=\(num(f, "cpg_count")), C→T=\(num(f, "non_cpg_converted_count")), Tm \(String(format: "%.1f", f["tm_c"] as? Double ?? 0))°C): \(str(f, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
            Text("R (CpG=\(num(r, "cpg_count")), C→T=\(num(r, "non_cpg_converted_count")), Tm \(String(format: "%.1f", r["tm_c"] as? Double ?? 0))°C): \(str(r, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
        }
        .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private func epiMspCard(_ cand: Object) -> some View {
        let mp = cand["methylated_pair"] as? Object ?? [:]
        let up = cand["unmethylated_pair"] as? Object ?? [:]
        let mf = mp["forward"] as? Object ?? [:]
        let mr = mp["reverse"] as? Object ?? [:]
        let uf = up["forward"] as? Object ?? [:]
        let ur = up["reverse"] as? Object ?? [:]
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(c.t("#\(num(cand, "rank")) MSP 配对 · 建议退火 \(String(format: "%.1f", cand["recommended_annealing_tm_c"] as? Double ?? 0))°C · M/U ΔTm \(String(format: "%.2f", cand["mu_tm_diff_c"] as? Double ?? 0))°C",
                         "#\(num(cand, "rank")) MSP Pair · Ta \(String(format: "%.1f", cand["recommended_annealing_tm_c"] as? Double ?? 0))°C · M/U ΔTm \(String(format: "%.2f", cand["mu_tm_diff_c"] as? Double ?? 0))°C")).font(.callout.bold())
                Spacer()
                Button(c.t("复制 4 条", "Copy 4")) {
                    copyText("MSP_MF\t\(str(mf, "sequence"))\nMSP_MR\t\(str(mr, "sequence"))\nMSP_UF\t\(str(uf, "sequence"))\nMSP_UR\t\(str(ur, "sequence"))")
                }.controlSize(.small)
            }
            Text("M-F (\(num(mp, "amplicon_length_bp")) bp, 3'CpG@\(num(mf, "closest_cpg_from_3p_nt"))): \(str(mf, "sequence"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.blue).textSelection(.enabled)
            Text("M-R (3'CpG@\(num(mr, "closest_cpg_from_3p_nt"))): \(str(mr, "sequence"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.blue).textSelection(.enabled)
            Text("U-F (\(num(up, "amplicon_length_bp")) bp, 3'CpG@\(num(uf, "closest_cpg_from_3p_nt"))): \(str(uf, "sequence"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(DesignTokens.statusPass).textSelection(.enabled)
            Text("U-R (3'CpG@\(num(ur, "closest_cpg_from_3p_nt"))): \(str(ur, "sequence"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(DesignTokens.statusPass).textSelection(.enabled)
        }
        .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    // MARK: - 2. Isothermal Amplification (LAMP / RPA)

    private var isothermalView: some View {
        let hasInput = !m7.isoSeqInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !c.sid.isEmpty
        let lampCands = m7.lampResult["candidates"] as? [Object] ?? []
        let rpaCands = m7.rpaResult["candidates"] as? [Object] ?? []

        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "离线等温扩增设计：LAMP 6 区段（F3/B3/FIP/BIP + 可选环引物 LF/LB，严控 Tm 梯度与末端 ΔG）及 RPA 30–35 nt 长引物 + 内部 exo 荧光探针。",
                "Offline isothermal amplification design: LAMP 6-region sets (F3/B3/FIP/BIP + optional LF/LB loops with Tm gradient & terminal ΔG checks) and RPA 30–35 nt long primers + internal exo probe."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 8) {
                Picker("", selection: $m7.isoMode) {
                    Text(c.t("LAMP 6 引物", "LAMP (6-Primer)")).tag("lamp")
                    Text(c.t("RPA 长引物 + 探针", "RPA + Exo Probe")).tag("rpa")
                }.labelsHidden().pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill).fixedSize()

                TextField(c.t("留空使用当前打开序列，或粘贴靶标 DNA (≥200 bp)…", "Leave blank for active sequence, or paste target DNA (≥200 bp)…"), text: $m7.isoSeqInput)
                    .font(.system(.callout, design: .monospaced))
            }

            HStack(spacing: 8) {
                if m7.isoMode == "lamp" {
                    Toggle(c.t("含环引物 LF/LB", "Include LF/LB Loops"), isOn: $m7.lampIncludeLoops).font(.callout)
                    Picker(c.t("FIP/BIP 连接子", "Linker"), selection: $m7.lampLinker) {
                        Text(c.t("无 (直接拼接)", "None")).tag("")
                        Text("TTTT").tag("TTTT")
                    }.frame(width: 225)
                    Spacer()
                    Button(c.t("设计 LAMP 引物组", "Design LAMP Set")) {
                        c.work(c.t("LAMP 引物设计", "LAMP primer design")) { try await runLamp() }
                    }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
                } else {
                    Text(c.t("产物", "Prod")).font(.callout)
                    TextField("100", text: $m7.rpaProdMin).frame(width: 44)
                    Text("–"); TextField("500", text: $m7.rpaProdMax).frame(width: 44)
                    Text(c.t("反应 °C", "Temp °C")).font(.callout); TextField("39", text: $m7.rpaTemp).frame(width: 38)
                    Toggle(c.t("含内部 exo 探针", "Internal Exo Probe"), isOn: $m7.rpaIncludeExo).font(.callout)
                    Spacer()
                    Button(c.t("设计 RPA 引物", "Design RPA")) {
                        c.work(c.t("RPA 引物设计", "RPA primer design")) { try await runRpa() }
                    }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
                }
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if m7.isoMode == "lamp" {
                        let warns = m7.lampResult["warnings"] as? [String] ?? []
                        if !warns.isEmpty { Text(warns.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn) }
                        ForEach(Array(lampCands.enumerated()), id: \.offset) { _, cand in
                            lampCandidateCard(cand)
                        }
                    } else {
                        let warns = m7.rpaResult["warnings"] as? [String] ?? []
                        if !warns.isEmpty { Text(warns.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn) }
                        ForEach(Array(rpaCands.enumerated()), id: \.offset) { _, cand in
                            let f = cand["forward"] as? Object ?? [:]
                            let r = cand["reverse"] as? Object ?? [:]
                            let probe = cand["exo_probe"] as? Object
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text("#\(num(cand, "rank")) RPA · \(num(cand, "amplicon_length_bp")) bp · F \(num(f, "length_bp")) nt / R \(num(r, "length_bp")) nt").font(.callout.bold())
                                    Spacer()
                                    Text(String(format: "Het %.2f · 3'ΔG %.2f kcal/mol", cand["heterodimer_dg_kcal_mol"] as? Double ?? 0, cand["three_prime_end_dg_kcal_mol"] as? Double ?? 0)).font(.subheadline).foregroundStyle(.secondary)
                                    Button(c.t("复制", "Copy")) {
                                        var lines = ["RPA_F\t\(str(f, "sequence"))", "RPA_R\t\(str(r, "sequence"))"]
                                        if let probe { lines.append("RPA_EXO_PROBE\t\(str(probe, "annotated_sequence"))") }
                                        copyText(lines.joined(separator: "\n"))
                                    }.controlSize(.small)
                                }
                                Text("F (GC \(String(format: "%.0f", f["gc_percent"] as? Double ?? 0))%, HP \(String(format: "%.1f", f["hairpin_dg_kcal_mol"] as? Double ?? 0))): \(str(f, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                Text("R (GC \(String(format: "%.0f", r["gc_percent"] as? Double ?? 0))%, HP \(String(format: "%.1f", r["hairpin_dg_kcal_mol"] as? Double ?? 0))): \(str(r, "sequence"))").font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                if let probe {
                                    Text("Exo (\(num(probe, "length_bp")) nt): \(str(probe, "annotated_sequence"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.purple).textSelection(.enabled)
                                }
                            }
                            .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    if (m7.isoMode == "lamp" && m7.lampResult.isEmpty) || (m7.isoMode == "rpa" && m7.rpaResult.isEmpty) {
                        ReadableEmptyState(
                            icon: "flame",
                            title: c.t("尚未设计等温扩增引物", "No Isothermal Primers Yet"),
                            message: c.t("选择 LAMP 或 RPA 模式并点击设计，将展示完整的 6 引物组（F3/B3/FIP/BIP/LF/LB）或 RPA 30–35 nt 引物 + exo 探针。",
                                         "Choose LAMP or RPA mode and click Design to view complete 6-primer sets or RPA 30–35 nt primers + exo probe.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            let activeIsoRes = m7.isoMode == "lamp" ? m7.lampResult : m7.rpaResult
            if !activeIsoRes.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(activeIsoRes))
            }
        }
    }

    // MARK: - 3a. Translation Initiation (RBS & Kozak)

    private var translationView: some View {
        let hasInput = !m7.rnaSeqInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !c.sid.isEmpty
        let sites = m7.transResult["sites"] as? [Object] ?? []

        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "原核 RBS 翻译起始强度估算（Shine-Dalgarno::16S 反 SD 杂交 ΔG + 对齐间距惩罚 + 70 nt 起始区折叠 ΔG）与真核 Kozak 序列 [-6..+4] 打分及上游 uATG 扫描。",
                "Prokaryotic RBS biophysical strength estimator (SD::16S anti-SD hybridization ΔG + aligned spacing + 70-nt TIR folding ΔG) and eukaryotic Kozak [-6..+4] scoring + uATG scan."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 6) {
                TextField(c.t("留空使用当前序列，或粘贴 5′ UTR + 起始密码子 + 早期 CDS（DNA/RNA）…", "Leave blank for active sequence, or paste 5' UTR + AUG + early CDS (DNA/RNA)…"), text: $m7.rnaSeqInput)
                    .font(.system(.callout, design: .monospaced))
                Button(c.t("示例", "Demo")) { m7.loadTransDemo() }
            }

            HStack(spacing: 8) {
                Picker("", selection: $m7.transMode) {
                    Text(c.t("RBS + Kozak", "Both")).tag("both")
                    Text(c.t("仅原核 RBS", "RBS Only")).tag("rbs")
                    Text(c.t("仅真核 Kozak", "Kozak Only")).tag("kozak")
                }.labelsHidden().pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill).fixedSize()
                Text(c.t("起始坐标(可选)", "Start Idx")).font(.callout)
                TextField("auto", text: $m7.transStartIdx).frame(width: 55)
                Toggle(c.t("扫描全部起始位点", "Scan All Starts"), isOn: $m7.transScanAll).font(.callout)
                Spacer()
                Button(c.t("评估翻译起始", "Evaluate")) {
                    c.work(c.t("翻译起始评估", "Translation initiation")) { try await runTranslationInit() }
                }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(sites.enumerated()), id: \.offset) { _, site in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(c.t("起始位点 @ \(num(site, "start_codon_index")) · 密码子 \(str(site, "start_codon"))",
                                     "Start @ \(num(site, "start_codon_index")) · Codon \(str(site, "start_codon"))")).font(.callout.bold())
                            if let rbs = site["rbs"] as? Object {
                                let tier = str(rbs, "strength_tier")
                                let tierColor: Color = (tier == "very_high" || tier == "high") ? DesignTokens.statusPass : (tier == "medium" ? DesignTokens.statusWarn : DesignTokens.statusError)
                                ScrollView(.horizontal, showsIndicators: false) {
                                    HStack(spacing: 8) {
                                        metricPill(c.t("RBS 强度", "RBS Tier"), tier.uppercased(), color: tierColor)
                                        metricPill("TIR (a.u.)", String(format: "%.0f", rbs["translation_initiation_rate_au"] as? Double ?? 0))
                                        metricPill("SD Motif", str(rbs, "shine_dalgarno_motif").isEmpty ? "—" : str(rbs, "shine_dalgarno_motif"))
                                        metricPill(c.t("间距", "Spacing"), rbs["aligned_spacing_nt"].map { "\($0) nt" } ?? "—")
                                        metricPill("ΔG total", String(format: "%.2f kcal/mol", rbs["dg_total_kcal_mol"] as? Double ?? 0))
                                        metricPill("TIR Fold", String(format: "%.2f", rbs["dg_tir_folding_kcal_mol"] as? Double ?? 0))
                                    }
                                }
                                let rw = rbs["warnings"] as? [String] ?? []
                                if !rw.isEmpty { Text(rw.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn) }
                            }
                            if let kz = site["kozak"] as? Object {
                                let kstr = str(kz, "kozak_strength")
                                let kcol: Color = kstr == "strong" ? DesignTokens.statusPass : (kstr == "adequate" ? DesignTokens.statusWarn : DesignTokens.statusError)
                                ScrollView(.horizontal, showsIndicators: false) {
                                    HStack(spacing: 8) {
                                        metricPill("Kozak", "\(kstr.uppercased()) · \(String(format: "%.0f", kz["kozak_score_0_100"] as? Double ?? 0))/100", color: kcol)
                                        metricPill("[-6..+4]", str(kz, "kozak_rna_10nt"))
                                        metricPill("-3 / +4", "\(str(kz, "pos_minus_3")) / \(str(kz, "pos_plus_4"))")
                                        metricPill("5' uATG", "\(num(kz, "upstream_uatg_count"))", color: num(kz, "upstream_uatg_count") > 0 ? DesignTokens.statusWarn : DesignTokens.statusPass)
                                    }
                                }
                                let kw = kz["warnings"] as? [String] ?? []
                                if !kw.isEmpty { Text(kw.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn) }
                            }
                        }
                        .padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    }
                    if m7.transResult.isEmpty {
                        ReadableEmptyState(
                            icon: "dial.medium",
                            title: c.t("尚未评估翻译起始强度", "No Translation Initiation Evaluation Yet"),
                            message: c.t("点击“示例”或留空使用当前序列，点击“评估翻译起始”查看原核 RBS (ΔG_total) 强度与真核 Kozak 序列打分。",
                                         "Click Demo or use the active sequence, then click Evaluate to score prokaryotic RBS and eukaryotic Kozak initiation.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m7.transResult.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(m7.transResult))
            }
        }
    }

    // MARK: - 3b. IVT mRNA Template QC

    private var ivtQcView: some View {
        let hasInput = !m7.ivtSeqInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !c.sid.isEmpty
        let t7 = m7.ivtResult["t7_promoter"] as? Object ?? [:]
        let polyA = m7.ivtResult["poly_a"] as? Object ?? [:]
        let uStats = m7.ivtResult["uridine_stats"] as? Object ?? [:]
        let linSites = m7.ivtResult["linearization_sites"] as? [Object] ?? []
        let checks = m7.ivtResult["checks"] as? [Object] ?? []
        let warns = m7.ivtResult["warnings"] as? [String] ?? []

        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "IVT mRNA DNA 模板全面质控：检查 T7 +1/+2/+3 起始效率（CleanCap AG / GGG）、Poly(A) 尾长度与防重组分段连接子、无多余 3′ 尾巴的 Type IIS 线性化位点（如 BspQI/SapI）及尿苷 U% 统计。",
                "Comprehensive IVT mRNA template QC: T7 +1/+2/+3 initiation (CleanCap AG / GGG), Poly(A) length & anti-recombination segmented linker, flush Type IIS linearization (BspQI/SapI), and uridine U% metrics."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 6) {
                TextField(c.t("留空使用当前模板序列，或粘贴 IVT DNA 模板…", "Leave blank for active sequence, or paste IVT DNA template…"), text: $m7.ivtSeqInput)
                    .font(.system(.callout, design: .monospaced))
                Button(c.t("载入标准模板示例", "Demo Template")) { m7.loadIvtDemo() }
            }

            HStack(spacing: 8) {
                Picker(c.t("加帽策略", "Capping"), selection: $m7.ivtCapping) {
                    Text(c.t("自动判断", "Auto")).tag("auto")
                    Text("CleanCap AG").tag("cleancap_ag")
                    Text(c.t("经典 GGG", "Canonical GGG")).tag("canonical_ggg")
                }.frame(width: 210)
                Text(c.t("Poly(A) ≥", "Poly(A) ≥")).font(.callout)
                TextField("80", text: $m7.ivtMinPolyA).frame(width: 44)
                Spacer()
                Button(c.t("运行 IVT 质控", "Run IVT QC")) {
                    c.work(c.t("IVT mRNA 模板质控", "IVT mRNA QC")) { try await runIvtQc() }
                }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !m7.ivtResult.isEmpty {
                        let sc = m7.ivtResult["readiness_score_0_100"] as? Double ?? 0
                        let scCol: Color = sc >= 85 ? DesignTokens.statusPass : (sc >= 65 ? DesignTokens.statusWarn : DesignTokens.statusError)
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                metricPill(c.t("质控总分", "Readiness"), String(format: "%.0f / 100", sc), color: scCol)
                                metricPill("T7 +1..+3", "\(str(t7, "initiation_bases_1_to_3")) (\(str(t7, "status")))", color: str(t7, "status") == "pass" ? DesignTokens.statusPass : DesignTokens.statusWarn)
                                metricPill("Poly(A)", "\(num(polyA, "total_a_bp")) nt" + (polyA["is_segmented"] as? Bool == true ? " (\(c.t("分段", "seg")))" : ""), color: str(polyA, "status") == "pass" ? DesignTokens.statusPass : DesignTokens.statusWarn)
                                metricPill(c.t("尿苷 U%", "Uridine U%"), String(format: "%.1f%% (peak %.1f%%)", uStats["uridine_percent"] as? Double ?? 0, uStats["peak_window_uridine_percent"] as? Double ?? 0))
                                metricPill("UU / UA", "\(num(uStats, "uu_dinucleotide_count")) / \(num(uStats, "ua_dinucleotide_count"))")
                            }
                        }

                        if !warns.isEmpty {
                            Text(warns.joined(separator: " · ")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn)
                        }

                        VStack(alignment: .leading, spacing: 3) {
                            Text(c.t("质控检查项", "QC Checklist")).font(.callout.bold())
                            ForEach(Array(checks.enumerated()), id: \.offset) { _, chk in
                                let st = str(chk, "status")
                                let col: Color = st == "pass" ? DesignTokens.statusPass : (st == "warn" ? DesignTokens.statusWarn : DesignTokens.statusError)
                                HStack(spacing: 6) {
                                    Text(st.uppercased()).font(.subheadline.bold()).foregroundStyle(col).frame(width: 54, alignment: .leading)
                                    Text(str(chk, "id")).font(.system(.subheadline, design: .monospaced))
                                    Text("· " + str(chk, "detail")).font(.subheadline).foregroundStyle(.secondary)
                                }
                            }
                        }.padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

                        if !linSites.isEmpty {
                            VStack(alignment: .leading, spacing: 3) {
                                Text(c.t("Poly(A) 下游线性化酶切位点", "Downstream Linearization Sites")).font(.callout.bold())
                                ForEach(Array(linSites.prefix(6).enumerated()), id: \.offset) { _, ls in
                                    let usable = ls["usable"] as? Bool == true
                                    let flush = ls["flush_zero_tail"] as? Bool == true
                                    HStack(spacing: 8) {
                                        Text(str(ls, "enzyme")).font(.subheadline.bold()).foregroundStyle(usable ? (flush ? DesignTokens.statusPass : DesignTokens.statusWarn) : DesignTokens.statusError)
                                        Text("@ \(num(ls, "site_position")) · +\(num(ls, "extra_3p_non_a_bases")) nt 3'").font(.system(.subheadline, design: .monospaced))
                                        Text(flush ? c.t("零多余尾巴", "Flush 0-nt") : "").font(.subheadline.bold()).foregroundStyle(DesignTokens.statusPass)
                                        Text(usable ? c.t("唯一可用", "Unique") : c.t("内部有切点", "Internal cut")).font(.subheadline).foregroundStyle(.secondary)
                                    }
                                }
                            }.padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "waveform.and.magnifyingglass",
                            title: c.t("尚未运行 IVT mRNA 模板质控", "No IVT mRNA QC Yet"),
                            message: c.t("点击“载入标准模板示例”后点击“运行 IVT 质控”，即可检查 T7 +1/+2/+3 起始、分段 Poly(A) 与 Type IIS 零多余尾巴线性化位点。",
                                         "Click Demo Template and Run IVT QC to audit T7 +1/+2/+3 initiation, segmented Poly(A), and flush Type IIS linearization.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m7.ivtResult.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(m7.ivtResult))
            }
        }
    }

    // MARK: - 3c. siRNA / shRNA Design

    private var sirnaView: some View {
        let hasInput = !m7.siSeqInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !c.sid.isEmpty
        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "基于 Reynolds (2004) + Ui-Tei (2004) + 5′ 端热力学不对称性（RISC 引导链偏好）设计 19/21 nt siRNA/shRNA，自动过滤 Pol III 终止子 TTTT、支持本地 BLAST+ 脱靶筛查并生成 pLKO.1/pSUPER 退火克隆寡核苷酸对。",
                "Design 19/21-nt siRNA/shRNA via Reynolds (2004), Ui-Tei (2004) Class I, and 5' thermodynamic asymmetry (RISC guide bias), with Pol III TTTT filtering, optional local BLAST+ off-target screening, and pLKO.1/pSUPER annealed cloning oligos."
            )).font(.callout).foregroundStyle(.secondary)
            sirnaControlsBar(hasInput: hasInput)
            sirnaResultsScrollView
        }
    }

    @ViewBuilder private func sirnaControlsBar(hasInput: Bool) -> some View {
        TextField(c.t("留空使用当前序列，或粘贴目标基因 mRNA / cDNA…", "Leave blank for active sequence, or paste target mRNA / cDNA…"), text: $m7.siSeqInput)
            .font(.system(.callout, design: .monospaced))
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Picker(c.t("长度", "Len"), selection: $m7.siLength) {
                    Text("19 nt").tag(19)
                    Text("21 nt").tag(21)
                }.frame(width: 126)
                Picker(c.t("载体", "Vector"), selection: $m7.siVector) {
                    Text("pLKO.1 (AgeI/EcoRI)").tag("plko1_agei_ecori")
                    Text("pSUPER (BglII/HindIII)").tag("psuper_bglii_hindiii")
                    Text(c.t("自定义", "Custom")).tag("custom")
                }.frame(width: 235)
                Toggle("Pol III TTTT", isOn: $m7.siFilterPol3).font(.callout)
                Spacer(minLength: 0)
            }
            HStack(spacing: 8) {
                TextField(c.t("BLAST 参考库 ID（留空跳过）", "BLAST release_id (optional)"), text: $m7.siReleaseID)
                    .font(.system(.callout, design: .monospaced)).frame(minWidth: 160, maxWidth: 240)
                if !c.design.refRelease.isEmpty && m7.siReleaseID.isEmpty {
                    Button(c.t("用当前库", "Use Active Ref")) { m7.siReleaseID = c.design.refRelease }
                }
                Spacer()
                Button(c.t("设计 siRNA/shRNA", "Design")) {
                    c.work(c.t("siRNA / shRNA 设计", "siRNA/shRNA design")) { try await runSiRna() }
                }.buttonStyle(.tealProminent).disabled(!hasInput || c.busy)
            }
        }
    }

    private var sirnaResultsScrollView: some View {
        let cands = m7.siResult["candidates"] as? [Object] ?? []
        let otSumm = m7.siResult["off_target_summary"] as? Object ?? [:]
        return VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !m7.siResult.isEmpty {
                        HStack(spacing: 8) {
                            metricPill(c.t("候选靶点", "Candidates"), "\(num(m7.siResult, "candidate_count"))")
                            metricPill(c.t("过滤 Pol III TTTT", "Filtered TTTT"), "\(num(m7.siResult, "filtered_pol3_terminator_count"))")
                            if otSumm["screened"] as? Bool == true {
                                metricPill("BLAST+ Off-Target", str(otSumm, "engine"), color: .blue)
                            }
                        }
                        ForEach(Array(cands.prefix(10).enumerated()), id: \.offset) { _, cand in
                            sirnaCandidateCard(cand)
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "scissors.badge.ellipsis",
                            title: c.t("尚未设计 siRNA / shRNA", "No siRNA / shRNA Candidates Yet"),
                            message: c.t("留空使用当前序列或粘贴目标 mRNA，点击“设计 siRNA/shRNA”获取 Reynolds/Ui-Tei 排序候选与克隆寡核苷酸对。",
                                         "Leave blank for the active sequence or paste target mRNA, then click Design for Reynolds/Ui-Tei ranked siRNA/shRNA candidates.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m7.siResult.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(m7.siResult))
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func sirnaCandidateCard(_ cand: Object) -> some View {
        let shrna = cand["shrna_cloning"] as? Object ?? [:]
        let ot = cand["off_target"] as? Object
        let ui1 = cand["ui_tei_class_1"] as? Bool == true
        let ddg = cand["thermo_asymmetry_ddg_kcal_mol"] as? Double ?? 0
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Text("#\(num(cand, "rank")) · \(String(format: "%.1f", cand["score_0_100"] as? Double ?? 0))/100").font(.callout.bold())
                Text("[\(num(cand, "start")), \(num(cand, "end"))) · GC \(String(format: "%.0f", cand["gc_percent"] as? Double ?? 0))%").font(.subheadline).foregroundStyle(.secondary)
                Text("Reynolds \(num(cand, "reynolds_score"))").font(.subheadline).foregroundStyle(.blue)
                if ui1 { Text("Ui-Tei I").font(.subheadline.bold()).foregroundStyle(DesignTokens.statusPass) }
                Text(String(format: "5'ΔΔG %+.2f", ddg)).font(.subheadline).foregroundStyle(ddg > 0 ? DesignTokens.statusPass : DesignTokens.statusWarn)
                if let ot {
                    let okSpec = ot["specificity_ok"] as? Bool == true
                    Text(okSpec ? c.t("BLAST 唯一", "BLAST Clean") : c.t("Seed 脱靶:\(num(ot, "seed_match_off_target_count"))", "Seed OT:\(num(ot, "seed_match_off_target_count"))"))
                        .font(.subheadline.bold()).foregroundStyle(okSpec ? DesignTokens.statusPass : DesignTokens.statusError)
                }
                Spacer()
                Button(c.t("复制 shRNA 对", "Copy shRNA")) {
                    copyText("shRNA_\(num(cand, "rank"))_Top\t\(str(shrna, "top_oligo_5to3"))\nshRNA_\(num(cand, "rank"))_Bottom\t\(str(shrna, "bottom_oligo_5to3"))")
                }.controlSize(.small)
            }
            Text("Sense RNA: 5'-\(str(cand, "sense_rna_5to3"))-3'  ·  Guide RNA: 5'-\(str(cand, "antisense_guide_rna_5to3"))-3'")
                .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
            Text("Top (\(str(shrna, "vector_preset"))): \(str(shrna, "top_oligo_5to3"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
            Text("Bot: \(str(shrna, "bottom_oligo_5to3"))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
        }
        .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    // MARK: - Subviews & API Actions

    @ViewBuilder
    private func lampCandidateCard(_ cand: Object) -> some View {
        let pr = cand["primers"] as? Object ?? [:]
        let geom = cand["geometry"] as? Object ?? [:]
        let grad = cand["tm_gradient"] as? Object ?? [:]
        let dim = cand["dimer_screen"] as? Object ?? [:]
        let f3 = pr["F3"] as? Object ?? [:]
        let b3 = pr["B3"] as? Object ?? [:]
        let fip = pr["FIP"] as? Object ?? [:]
        let bip = pr["BIP"] as? Object ?? [:]
        let lf = pr["LF"] as? Object
        let lb = pr["LB"] as? Object
        let headerTitle = "#\(num(cand, "rank")) LAMP (\(num(cand, "primer_count")) \(c.t("条", "primers"))) · \(c.t("核心", "Core")) \(num(geom, "core_amplicon_f2_b2_bp")) bp · \(c.t("总跨度", "Span")) \(num(geom, "outer_span_bp")) bp"
        let statsLine = String(
            format: "ΔTm F %.1f°C / B %.1f°C · Dimer %.1f",
            grad["f1c_minus_f2_c"] as? Double ?? 0,
            grad["b1c_minus_b2_c"] as? Double ?? 0,
            dim["worst_dimer_dg_kcal_mol"] as? Double ?? 0
        )

        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(headerTitle).font(.callout.bold())
                Spacer()
                Text(statsLine).font(.subheadline).foregroundStyle(.secondary)
                Button(c.t("复制全组", "Copy Set")) {
                    var lines: [String] = [
                        "F3\t\(str(f3, "sequence"))",
                        "B3\t\(str(b3, "sequence"))",
                        "FIP\t\(str(fip, "sequence"))",
                        "BIP\t\(str(bip, "sequence"))",
                    ]
                    if let lf { lines.append("LF\t\(str(lf, "sequence"))") }
                    if let lb { lines.append("LB\t\(str(lb, "sequence"))") }
                    copyText(lines.joined(separator: "\n"))
                }.controlSize(.small)
            }
            Text("F3  (Tm \(String(format: "%.1f", f3["tm_c"] as? Double ?? 0))°C, 3'ΔG \(String(format: "%.1f", f3["terminal_5nt_dg_kcal_mol"] as? Double ?? 0))): \(str(f3, "sequence"))")
                .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
            Text("B3  (Tm \(String(format: "%.1f", b3["tm_c"] as? Double ?? 0))°C, 3'ΔG \(String(format: "%.1f", b3["terminal_5nt_dg_kcal_mol"] as? Double ?? 0))): \(str(b3, "sequence"))")
                .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
            Text("FIP (\(num(fip, "length_bp")) nt): \(str(fip, "sequence"))")
                .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.blue).textSelection(.enabled)
            Text("BIP (\(num(bip, "length_bp")) nt): \(str(bip, "sequence"))")
                .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.blue).textSelection(.enabled)
            if let lf {
                Text("LF  (Tm \(String(format: "%.1f", lf["tm_c"] as? Double ?? 0))°C): \(str(lf, "sequence"))")
                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(DesignTokens.statusPass).textSelection(.enabled)
            }
            if let lb {
                Text("LB  (Tm \(String(format: "%.1f", lb["tm_c"] as? Double ?? 0))°C): \(str(lb, "sequence"))")
                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(DesignTokens.statusPass).textSelection(.enabled)
            }
        }
        .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private func runCpGIslands() async throws {
        guard var body = sequencePayload(m7.epiSeqInput) else { return }
        body["min_length_bp"] = Int(m7.cpgMinLen) ?? 200
        body["min_gc_percent"] = Double(m7.cpgMinGC) ?? 50.0
        body["min_obs_exp_cpg"] = Double(m7.cpgMinOE) ?? 0.60
        m7.cpgResult = try await c.api("/tools/epigenetics/cpg-islands", "POST", body)
    }

    private func runBisulfiteConvert() async throws {
        guard var body = sequencePayload(m7.epiSeqInput) else { return }
        body["strand"] = "both"
        m7.bisulfiteResult = try await c.api("/tools/epigenetics/bisulfite-convert", "POST", body)
    }

    private func runBisulfitePrimers() async throws {
        guard var body = sequencePayload(m7.epiSeqInput) else { return }
        body["mode"] = m7.bsMode
        body["strand"] = m7.bsStrand
        body["target_tm_c"] = Double(m7.bsTargetTm) ?? 58.0
        body["min_non_cpg_c_converted"] = Int(m7.bsMinNonCpG) ?? 3
        m7.bsPrimerResult = try await c.api("/tools/epigenetics/primers", "POST", body)
    }

    private func runLamp() async throws {
        guard var body = sequencePayload(m7.isoSeqInput) else { return }
        body["include_loop_primers"] = m7.lampIncludeLoops
        body["fip_bip_linker"] = m7.lampLinker
        m7.lampResult = try await c.api("/tools/isothermal/lamp", "POST", body)
    }

    private func runRpa() async throws {
        guard var body = sequencePayload(m7.isoSeqInput) else { return }
        body["product_min"] = Int(m7.rpaProdMin) ?? 100
        body["product_max"] = Int(m7.rpaProdMax) ?? 500
        body["reaction_temp_c"] = Double(m7.rpaTemp) ?? 39.0
        body["include_exo_probe"] = m7.rpaIncludeExo
        m7.rpaResult = try await c.api("/tools/isothermal/rpa", "POST", body)
    }

    private func runTranslationInit() async throws {
        guard var body = sequencePayload(m7.rnaSeqInput) else { return }
        body["mode"] = m7.transMode
        body["scan_all_starts"] = m7.transScanAll
        if let sIdx = Int(m7.transStartIdx.trimmingCharacters(in: .whitespaces)) {
            body["start_codon_index"] = sIdx
        }
        m7.transResult = try await c.api("/tools/rna/translation-initiation", "POST", body)
    }

    private func runIvtQc() async throws {
        guard var body = sequencePayload(m7.ivtSeqInput) else { return }
        body["capping_strategy"] = m7.ivtCapping
        body["min_poly_a_bp"] = Int(m7.ivtMinPolyA) ?? 80
        m7.ivtResult = try await c.api("/tools/rna/ivt-mrna-qc", "POST", body)
    }

    private func runSiRna() async throws {
        guard var body = sequencePayload(m7.siSeqInput) else { return }
        body["target_length"] = m7.siLength
        body["filter_pol3_terminator"] = m7.siFilterPol3
        body["vector_preset"] = m7.siVector
        let lp = m7.siLoop.trimmingCharacters(in: .whitespacesAndNewlines)
        if !lp.isEmpty { body["loop_sequence"] = lp }
        let rel = m7.siReleaseID.trimmingCharacters(in: .whitespacesAndNewlines)
        if !rel.isEmpty { body["reference_release_id"] = rel }
        m7.siResult = try await c.api("/tools/rna/sirna-shrna", "POST", body)
    }
}
