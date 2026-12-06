import AppKit
import Foundation
import SwiftUI

// MARK: - 1. Whole-Plasmid Nanopore / Plasmidsaurus Verification

@MainActor final class WholePlasmidState: ObservableObject {
    @Published var consensusText = ""
    @Published var consensusFilename = ""
    @Published var inputFormat = "auto"
    @Published var geneticCode = "1"
    @Published var lowQualityPhred = "20"
    @Published var svMinBp = "30"
    @Published var archiveLabel = ""
    @Published var archiveInstrument = "Nanopore"
    @Published var linkSelectedPair = false
    @Published var showRawJSON = false
    @Published var result: Object = [:]

    func reset() {
        consensusText = ""
        consensusFilename = ""
        archiveLabel = ""
        showRawJSON = false
        result = [:]
    }
}

@MainActor extension Client {
    func chooseWholePlasmidConsensusFile(_ wp: WholePlasmidState) throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        let raw = try advancedInput(url, limit: 4 * 1024 * 1024)
        guard let text = String(data: raw, encoding: .utf8) else {
            throw AppError(text: t("全质粒共识文件必须为 UTF-8 编码的 FASTA/FASTQ 文本。", "Consensus file must be UTF-8 FASTA/FASTQ text."))
        }
        wp.consensusText = text
        wp.consensusFilename = url.lastPathComponent
        let ext = url.pathExtension.lowercased()
        if ext == "fastq" || ext == "fq" {
            wp.inputFormat = "fastq"
        } else if ext == "fasta" || ext == "fa" || ext == "fna" {
            wp.inputFormat = "fasta"
        } else {
            wp.inputFormat = "auto"
        }
    }

    func runWholePlasmidVerify(_ wp: WholePlasmidState, archive: Bool) async throws {
        guard !pid.isEmpty, !sid.isEmpty else {
            throw AppError(text: t("请先在主界面打开预期设计质粒序列。", "Open the expected design plasmid sequence in the main window first."))
        }
        let cleaned = wp.consensusText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cleaned.count >= 50 else {
            throw AppError(text: t("请先加载或粘贴全质粒共识序列（.fasta / .fastq）。", "Load or paste a whole-plasmid consensus (.fasta / .fastq) first."))
        }
        if archive {
            var body: Object = [
                "sequence_id": sid,
                "revision": num(nav.sequence, "revision"),
                "consensus_text": cleaned,
                "input_format": wp.inputFormat,
                "genetic_code": Int(wp.geneticCode) ?? 1,
                "low_quality_phred": Int(wp.lowQualityPhred) ?? 20,
                "sv_min_bp": Int(wp.svMinBp) ?? 30,
                "label": wp.archiveLabel.trimmingCharacters(in: .whitespacesAndNewlines),
                "instrument": wp.archiveInstrument.trimmingCharacters(in: .whitespacesAndNewlines),
            ]
            if !wp.consensusFilename.isEmpty { body["consensus_name"] = wp.consensusFilename }
            if wp.linkSelectedPair && !design.selection.isEmpty {
                body["saved_pair_id"] = try await savePair()
            }
            let record = try await api("/projects/" + pid + "/evidence-runs/whole-plasmid", "POST", body)
            try await loadEvidence()
            let full = try await api("/projects/" + pid + "/evidence-runs/" + str(record, "id"))
            if let wrapped = full["result"] as? Object, let analysis = wrapped["analysis"] as? Object {
                wp.result = analysis
                meas.wholePlasmidResult = analysis
                meas.activeEvidence = full
                meas.viewingWholePlasmidArchive = true
                meas.viewingAssemblyArchive = false
                meas.measurementResult = analysis
            }
        } else {
            var body: Object = [
                "project_id": pid,
                "sequence_id": sid,
                "revision": num(nav.sequence, "revision"),
                "consensus_text": cleaned,
                "input_format": wp.inputFormat,
                "genetic_code": Int(wp.geneticCode) ?? 1,
                "low_quality_phred": Int(wp.lowQualityPhred) ?? 20,
                "sv_min_bp": Int(wp.svMinBp) ?? 30,
            ]
            if !wp.consensusFilename.isEmpty { body["consensus_name"] = wp.consensusFilename }
            let res = try await api("/quality/plasmid/verify", "POST", body)
            wp.result = res
            meas.wholePlasmidResult = res
        }
    }
}

@MainActor struct WholePlasmidSummaryView: View {
    @ObservedObject var c: Client
    let res: Object

    var body: some View {
        let status = str(res, "match_status")
        let exact = res["exact_match"] as? Bool == true
        let variants = res["variants"] as? [Object] ?? []
        let warnings = res["warnings"] as? [String] ?? []
        let badgeColor: Color = exact ? .green : (status == "homopolymer_slips_only" ? .orange : .red)

        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(exact ? c.t("完全一致 (EXACT MATCH)", "EXACT MATCH") : status.uppercased())
                    .font(.callout.bold())
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(badgeColor.opacity(0.16), in: RoundedRectangle(cornerRadius: 4))
                    .foregroundStyle(badgeColor)
                Text(c.t("计算预测 · 未经湿实验验证（仅计算比对，不自动代替实验签发）", "validation: untested (computational comparison only; not experimental sign-off)"))
                    .font(.callout).foregroundStyle(.secondary)
            }
            wpMetricsBlock
            if !warnings.isEmpty {
                Text(c.t("告警：", "Warnings: ") + warnings.joined(separator: " · "))
                    .font(.callout).foregroundStyle(.orange)
                    .padding(6).background(.orange.opacity(0.1), in: RoundedRectangle(cornerRadius: 5))
            }
            wpVariantsBlock(variants)
        }
    }

    @ViewBuilder private var wpMetricsBlock: some View {
        let ref = res["reference"] as? Object ?? [:]
        let cons = res["consensus"] as? Object ?? [:]
        let cn = res["circular_normalization"] as? Object ?? [:]
        let summ = res["summary"] as? Object ?? [:]
        let qual = res["quality_summary"] as? Object ?? [:]
        HStack(spacing: 12) {
            wpMetric(c.t("方向", "Orientation"), str(cn, "orientation"))
            wpMetric(c.t("原点旋转", "Origin Shift"), "\(num(cn, "origin_rotation_bp")) bp")
            wpMetric(c.t("预期 / 实测", "Ref / Obs"), "\(num(ref, "length_bp")) / \(num(cons, "length_bp")) bp")
            wpMetric(c.t("覆盖率", "Coverage"), percentage(summ["coverage_fraction"], c.lang))
            wpMetric(c.t("一致性", "Identity"), String(format: "%.3f%%", (summ["identity_fraction"] as? Double ?? 0) * 100.0))
            if qual["has_quality"] as? Bool == true {
                wpMetric("Mean Q / Q30", String(format: "Q%.1f · %@", qual["mean_phred"] as? Double ?? 0, percentage(qual["q30_fraction"], c.lang)))
            }
        }
        HStack(spacing: 12) {
            wpMetric(c.t("总变异", "Variants"), "\(num(summ, "total_variants"))")
            wpMetric("SNV/MNV", "\(num(summ, "substitution_count"))")
            wpMetric(c.t("小 Indel", "Small Indels"), "\(num(summ, "small_indel_count"))")
            wpMetric(c.t("同聚物滑移", "Homopolymer"), "\(num(summ, "homopolymer_slip_count"))")
            wpMetric(c.t("结构变异 SV", "Structural SV"), "\(num(summ, "structural_variant_count"))")
            wpMetric(c.t("影响蛋白 CDS", "CDS-Altering"), "\(num(summ, "protein_altering_count"))")
        }
    }

    @ViewBuilder private func wpVariantsBlock(_ variants: [Object]) -> some View {
        if variants.isEmpty {
            Text(c.t("未检出与预期质粒的碱基差异或结构变异。", "No base differences or structural variants detected relative to the expected plasmid."))
                .font(.callout).foregroundStyle(.green)
        } else {
            Text(c.t("变异与结构事件列表（\(variants.count)）", "Variants & Structural Events (\(variants.count))")).font(.headline)
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(variants.prefix(80).enumerated()), id: \.offset) { _, v in
                    wpVariantRow(v)
                }
            }
        }
    }

    private func wpVariantRow(_ v: Object) -> some View {
        let effects = (v["cds_effects"] as? [Object] ?? []).map { eff in
            let aas = (eff["amino_acid_changes"] as? [String] ?? []).joined(separator: ",")
            return "\(str(eff, "cds_label")):\(str(eff, "consequence"))" + (aas.isEmpty ? "" : "(\(aas))")
        }.joined(separator: "; ")
        let isSV = v["is_structural"] as? Bool == true
        let isHP = v["is_homopolymer_slip"] as? Bool == true
        return HStack(alignment: .top, spacing: 8) {
            Text("#\(num(v, "index"))").font(.system(.subheadline, design: .monospaced)).frame(width: 34, alignment: .trailing)
            Text(str(v, "kind")).font(.system(.subheadline, design: .monospaced).bold())
                .foregroundStyle(isSV ? .red : (isHP ? .orange : .primary))
                .frame(width: 126, alignment: .leading)
            Text("[\(num(v, "ref_start")), \(num(v, "ref_end")))").font(.system(.subheadline, design: .monospaced)).frame(width: 134, alignment: .leading)
            Text("Δ\(num(v, "length_delta_bp"))bp").font(.system(.subheadline, design: .monospaced)).frame(width: 72, alignment: .trailing)
            VStack(alignment: .leading, spacing: 2) {
                Text("\(str(v, "ref").prefix(24)) → \(str(v, "alt").prefix(24))")
                    .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                HStack(spacing: 6) {
                    if isHP {
                        Text(c.t(
                            "同聚物滑移 \(str(v, "homopolymer_base"))(\(num(v, "homopolymer_ref_len"))→\(num(v, "homopolymer_obs_len")))",
                            "Homopolymer \(str(v, "homopolymer_base"))(\(num(v, "homopolymer_ref_len"))→\(num(v, "homopolymer_obs_len")))"
                        )).font(.subheadline).foregroundStyle(.orange)
                    }
                    if let qm = v["obs_mean_phred"] as? Double {
                        Text(String(format: "Q%.1f", qm)).font(.subheadline).foregroundStyle(.secondary)
                    }
                    if !effects.isEmpty {
                        Text(effects).font(.subheadline.bold()).foregroundStyle(.red)
                    }
                }
            }
            Spacer()
        }
        .padding(4)
        .background((isSV ? Color.red : (isHP ? Color.orange : Color.secondary)).opacity(0.06), in: RoundedRectangle(cornerRadius: 4))
    }

    private func wpMetric(_ title: String, _ value: String) -> some View {
        VStack(alignment: .center, spacing: 3) {
            Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary).lineLimit(1)
            Text(value).font(.system(size: 15, weight: .bold, design: .monospaced)).lineLimit(1).minimumScaleFactor(0.82).truncationMode(.tail)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .frame(minWidth: 114, minHeight: 62, maxHeight: 62, alignment: .center)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 7))
        .help("\(title): \(value)")
    }
}

@MainActor struct WholePlasmidVerifySheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState
    @ObservedObject var wp: WholePlasmidState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.t("全质粒长读长测序核验 (Nanopore / Plasmidsaurus)", "Whole-Plasmid Long-Read Verification (Nanopore / Plasmidsaurus)")).font(.title2.bold())
                    Text(c.t(
                        "当前预期设计质粒：\(str(nav.sequence, "name")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) bp",
                        "Expected plasmid: \(str(nav.sequence, "name")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) bp"
                    )).font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button(c.t("关闭", "Close")) {
                    m.showWholePlasmid = false
                    m.showMeasurementsWholePlasmid = false
                }.keyboardShortcut(.cancelAction)
            }
            Divider()
            InlineErrorBanner(c: c)
            HStack(spacing: 8) {
                Button(c.t("选择 .fasta / .fastq 文件…", "Choose .fasta / .fastq…")) {
                    do { try c.chooseWholePlasmidConsensusFile(wp) }
                    catch { c.status = error.localizedDescription }
                }
                if !wp.consensusFilename.isEmpty {
                    Text(wp.consensusFilename).font(.callout.bold()).foregroundStyle(.blue)
                }
                Picker(c.t("格式", "Format"), selection: $wp.inputFormat) {
                    Text(c.t("自动识别", "Auto")).tag("auto")
                    Text("FASTA").tag("fasta")
                    Text("FASTQ").tag("fastq")
                    Text("Raw DNA").tag("raw")
                }.frame(width: 150)
                Text(c.t("SV 阈值 bp", "SV min bp")).font(.callout)
                TextField("30", text: $wp.svMinBp).frame(width: 48)
                Spacer()
                Button(c.t("一键核验", "Verify")) {
                    c.work(c.t("全质粒长读长核验", "Whole-plasmid verification")) {
                        try await c.runWholePlasmidVerify(wp, archive: false)
                    }
                }.disabled(c.busy || wp.consensusText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            TextEditor(text: $wp.consensusText)
                .font(.system(.callout, design: .monospaced))
                .frame(height: 126)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.25)))
            HStack(spacing: 8) {
                TextField(c.t("归档名称（可选）", "Archive label (optional)"), text: $wp.archiveLabel).frame(width: 220)
                TextField(c.t("仪器/服务商", "Instrument"), text: $wp.archiveInstrument).frame(width: 130)
                Toggle(c.t("关联当前候选引物", "Link Selected Pair"), isOn: $wp.linkSelectedPair).disabled(d.selection.isEmpty).font(.callout)
                Spacer()
                Button(c.t("核验并归档至证据库", "Verify & Archive Evidence")) {
                    c.work(c.t("归档全质粒核验", "Archive whole-plasmid verification")) {
                        try await c.runWholePlasmidVerify(wp, archive: true)
                    }
                }.disabled(c.busy || nav.pid.isEmpty || wp.consensusText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            Divider()
            ScrollView {
                if wp.result.isEmpty {
                    ReadableEmptyState(
                        icon: "checkmark.shield",
                        title: c.t("尚未运行全质粒长读长核验", "No Whole-Plasmid Verification Yet"),
                        message: c.t("导入或粘贴 Nanopore / Plasmidsaurus 全质粒共识序列（FASTA 或带质量值 FASTQ）后点击“一键核验”。环状质粒会自动旋转原点并匹配正反链。",
                                     "Load or paste a Nanopore / Plasmidsaurus consensus (.fasta or .fastq) and click Verify. Circular plasmids are automatically strand-matched and origin-normalized.")
                    )
                } else {
                    WholePlasmidSummaryView(c: c, res: wp.result)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            if !wp.result.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(wp.result))
            }
        }.padding(14).frame(minWidth: 760, idealWidth: 880, minHeight: 560, idealHeight: 640, alignment: .topLeading)
            .background(DesignTokens.windowBackground)
            .tint(DesignTokens.brandTeal)
            .clipped()
    }
}

// MARK: - 2. Universal Sequencing Primer Matching

@MainActor final class UniversalPrimerMatchState: ObservableObject {
    @Published var maxMismatches = "1"
    @Published var threePrimeExact = "6"
    @Published var readLength = "750"
    @Published var uniqueOnly = false
    @Published var polymerase = "standard"
    @Published var result: Object = [:]

    func reset() {
        result = [:]
    }
}

@MainActor extension Client {
    func runUniversalPrimerMatch(_ s: UniversalPrimerMatchState) async throws {
        guard !pid.isEmpty, !sid.isEmpty else {
            throw AppError(text: t("请先打开一条 DNA / 质粒序列。", "Open a DNA / plasmid sequence first."))
        }
        let body: Object = [
            "project_id": pid,
            "sequence_id": sid,
            "revision": num(nav.sequence, "revision"),
            "max_mismatches": Int(s.maxMismatches) ?? 1,
            "three_prime_exact_bp": Int(s.threePrimeExact) ?? 6,
            "read_length_bp": Int(s.readLength) ?? 750,
            "unique_only": s.uniqueOnly,
            "conditions": ["polymerase": s.polymerase],
        ]
        s.result = try await api("/tools/universal-primers/match", "POST", body)
    }
}

@MainActor struct UniversalPrimerMatchSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: UniversalPrimerMatchState

    var body: some View {
        let matches = s.result["matches"] as? [Object] ?? []
        let cov = s.result["coverage_summary"] as? Object ?? [:]
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.t("实验室通用测序引物一键匹配", "Universal Laboratory Sequencing Primer Match")).font(.title2.bold())
                    Text(c.t(
                        "目标序列：\(str(nav.sequence, "name")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) bp",
                        "Target: \(str(nav.sequence, "name")) · \(str(nav.sequence, "topology")) · \(num(nav.sequence, "length")) bp"
                    )).font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button(c.t("关闭", "Close")) { nav.showUniversalPrimers = false }.keyboardShortcut(.cancelAction)
            }
            HStack(spacing: 10) {
                Text(c.t("允许错配", "Max MM")).font(.callout)
                TextField("1", text: $s.maxMismatches).frame(width: 36)
                Text(c.t("3′ 精确 bp", "3' exact")).font(.callout)
                TextField("6", text: $s.threePrimeExact).frame(width: 36)
                Text(c.t("有效读长 bp", "Read bp")).font(.callout)
                TextField("750", text: $s.readLength).frame(width: 55)
                Toggle(c.t("仅唯一位点", "Unique only"), isOn: $s.uniqueOnly).font(.callout)
                Spacer()
                Button(c.t("重新匹配", "Match Primers")) {
                    c.work(c.t("匹配通用测序引物", "Match universal primers")) {
                        try await c.runUniversalPrimerMatch(s)
                    }
                }.disabled(c.busy || nav.sid.isEmpty)
            }
            if !s.result.isEmpty {
                HStack(spacing: 14) {
                    Text(c.t("可用唯一引物：\(num(s.result, "usable_primer_count")) 条", "Usable unique primers: \(num(s.result, "usable_primer_count"))")).font(.callout.bold()).foregroundStyle(.green)
                    Text(c.t("多位点冲突：\(num(s.result, "non_unique_primer_count")) 条", "Multi-site: \(num(s.result, "non_unique_primer_count"))")).font(.callout).foregroundStyle(.orange)
                    Text(c.t("预测 ≥1× 覆盖：\(percentage(cov["covered_1x_fraction"], c.lang))", "Predicted ≥1x cov: \(percentage(cov["covered_1x_fraction"], c.lang))")).font(.callout)
                    Text(c.t("双向覆盖：\(percentage(cov["bidirectional_fraction"], c.lang))", "Bidirectional: \(percentage(cov["bidirectional_fraction"], c.lang))")).font(.callout)
                }
                .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
            }
            Divider()
            ScrollView {
                if matches.isEmpty {
                    ReadableEmptyState(
                        icon: "magnifyingglass.circle",
                        title: c.t("未匹配到内置通用测序引物", "No Built-In Universal Primers Matched"),
                        message: c.t("可尝试调高允许错配数，或前往设计工作台的“测序步行”模块自动铺设自定义测序引物。",
                                     "Try increasing max mismatches or use Primer Walking in Design Studio to tile custom sequencing primers.")
                    )
                } else {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(Array(matches.enumerated()), id: \.offset) { _, m in
                            let usable = m["usable"] as? Bool == true
                            let uniq = m["unique"] as? Bool == true
                            let strandTxt = num(m, "strand") == -1 ? "(-)" : "(+)"
                            let seqStr = str(m, "sequence")
                            HStack(spacing: 8) {
                                Text(usable ? c.t("可用", "USABLE") : (uniq ? c.t("受限", "LIMITED") : c.t("非唯一", "MULTI")))
                                    .font(.subheadline.bold())
                                    .padding(.horizontal, 6).padding(.vertical, 2)
                                    .background((usable ? Color.green : Color.orange).opacity(0.18), in: RoundedRectangle(cornerRadius: 4))
                                    .foregroundStyle(usable ? .green : .orange)
                                    .frame(width: 58)
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Text(str(m, "name")).font(.headline)
                                        Text(strandTxt).font(.system(.callout, design: .monospaced)).foregroundStyle(.blue)
                                        Text("[\(num(m, "start")), \(num(m, "end")))").font(.system(.callout, design: .monospaced))
                                        Text(c.t("错配 \(num(m, "mismatches")) · 位点 \(num(m, "hit_count"))", "MM \(num(m, "mismatches")) · Hits \(num(m, "hit_count"))")).font(.callout).foregroundStyle(.secondary)
                                        Text(String(format: "Tm %.1f°C", m["tm_c"] as? Double ?? 0)).font(.system(.callout, design: .monospaced))
                                    }
                                    Text("5′-\(seqStr)-3′  ·  " + c.t(
                                        "预测有效读长覆盖 [\(num(m, "coverage_start")), \(num(m, "coverage_end"))) (\(num(m, "effective_read_length_bp")) bp)",
                                        "Predicted read coverage [\(num(m, "coverage_start")), \(num(m, "coverage_end"))) (\(num(m, "effective_read_length_bp")) bp)"
                                    )).font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
                                }
                                Spacer()
                                Button(c.t("复制", "Copy")) {
                                    NSPasteboard.general.clearContents()
                                    NSPasteboard.general.setString(seqStr, forType: .string)
                                    c.status = c.t("已复制引物 \(str(m, "name"))", "Copied primer \(str(m, "name"))")
                                }.controlSize(.small)
                            }
                            .padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }
                }
            }
        }.padding(14).frame(minWidth: 740, idealWidth: 840, minHeight: 500, idealHeight: 560, alignment: .topLeading)
            .background(DesignTokens.windowBackground)
            .tint(DesignTokens.brandTeal)
            .clipped()
    }
}

// MARK: - 3. Isoform-Specific & Discriminating RT-PCR

struct IsoformDraftItem: Identifiable {
    let id = UUID()
    var name: String
    var projectID: String?
    var sequenceID: String?
    var sequence: String
}

@MainActor final class IsoformPCRState: ObservableObject {
    @Published var items: [IsoformDraftItem] = []
    @Published var selectedProjectSeqID = ""
    @Published var newName = "Isoform_A"
    @Published var newSeq = ""
    @Published var mode = "specific"          // specific | discriminating
    @Published var targetIndex = 0
    @Published var productMin = "80"
    @Published var productMax = "600"
    @Published var minDiffBp = "40"
    @Published var targetTm = "60"
    @Published var gelPercent = "2.0"
    @Published var polymerase = "standard"
    @Published var showRawJSON = false
    @Published var result: Object = [:]

    func reset() {
        items = []
        result = [:]
        showRawJSON = false
    }

    func loadDemoIsoforms() {
        // High-complexity synthetic exons yielding 5 verified candidates in Specific (exon & junction) AND 3-band Discriminating modes.
        let ex1 = "GTGAGTTCCCGTGCGTGAGGAGAGAGCACGGCAGTGGTTCAGGTATAGTTTCATCTTATCTGCACTATTGGTCCGAATAGCCTTATCATACTGATATCCTGTTCGTTCGCGCCTCTGTTGCTCCCAAGTCCTTAGTTGACGCACCAACCAAGCTCAACGGATAAGTTATTACGAGATCCGAGGAGGAGGAATACCGGGATCATATACCGTCCCATATACAGCCTACTTACTTACGGATCC"
        let ex2 = "GCAGGCACGGGTGCTTCTCTGGCCTAGTCGGCCGAGGACTGGACGATATCAATAAACTTCACCCATAGGTCGAATCCGACTGGGTCCGACTGCAGGAATGAAACAGTTCCCTAGAACGCACCGCTTAGTCTGTTAGCGGTGTCCTGCTCCTCTTGAGCTCGATGGCCACCCTATATGCTG"
        let ex2a = "GTGTGTCGTTGCCCAGAGAATGCATTTGCGCCTTCCTCGCTGCATCGCTTCAGAAGCTTGGCCGTTACACTGATATCCCAATGCTGAACG"
        let ex3 = "GCTCGCGTAATTACACTCACCGCTGGAACTCCATCCAGATCGTGAGCTTCGTCCTACTTGTAGAGGAAGTGGTGGCGCCGGAGATAACGAGACAAAGCATGCTCCAGACACATTGGCTACCCTAAACCGCAATTCACCTTATACCCATGTCATGGTGCCTTTACATGTCCATTCCCGCCTAGCTACGAGAATGCCCATGCACTGTCATGACACGGCGCCTAGCCGAGAAAGAGGTATGCG"
        items = [
            IsoformDraftItem(name: "GeneX_Long (E1-E2-E3)", projectID: nil, sequenceID: nil, sequence: ex1 + ex2 + ex3),
            IsoformDraftItem(name: "GeneX_Alt (E1-E2b-E3)", projectID: nil, sequenceID: nil, sequence: ex1 + ex2a + ex3),
            IsoformDraftItem(name: "GeneX_SkipE2 (E1-E3)", projectID: nil, sequenceID: nil, sequence: ex1 + ex3),
        ]
        targetIndex = 0
        result = [:]
    }
}

@MainActor struct IsoformVirtualGelView: View {
    @ObservedObject var c: Client
    let gel: Object

    var body: some View {
        let ladder = gel["ladder"] as? [Object] ?? []
        let lanes = gel["lanes"] as? [Object] ?? []
        let agar = gel["agarose_percent"] as? Double ?? 2.0
        let minDiff = gel["min_pairwise_size_diff_bp"] as? Int
        let resolvable = gel["gel_resolvable"] as? Bool == true

        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t(
                    String(format: "虚拟琼脂糖凝胶电泳 (%.1f%% Agarose · 100 bp Ladder)", agar),
                    String(format: "Virtual Agarose Gel (%.1f%% Agarose · 100 bp Ladder)", agar)
                )).font(.callout.bold())
                Spacer()
                if let md = minDiff {
                    Text(c.t("最小条带差：\(md) bp", "Min band Δ: \(md) bp") + (resolvable ? c.t(" · 可清晰区分", " · Resolvable") : ""))
                        .font(.subheadline.bold()).foregroundStyle(resolvable ? .green : .orange)
                }
            }
            Canvas { ctx, size in
                let bg = CGRect(origin: .zero, size: size)
                ctx.fill(Path(bg), with: .color(Color(red: 0.06, green: 0.09, blue: 0.14)))
                let padTop: CGFloat = 30
                let padBot: CGFloat = 14
                let padLeft: CGFloat = 46
                let gelH = max(44, size.height - padTop - padBot)
                let colCount = max(2, lanes.count + 1)
                let colW = max(72, (size.width - padLeft - 12) / CGFloat(colCount))

                // Ladder lane (column 0) — balanced PAV labels strictly on left margin
                let lx = padLeft + colW * 0.5
                let ladderBW = min(40, colW * 0.50)
                ctx.draw(Text("Ladder").font(.system(size: 10.5, weight: .bold)).foregroundStyle(.white), at: CGPoint(x: lx, y: 11))
                ctx.stroke(Path(roundedRect: CGRect(x: lx - min(15, ladderBW * 0.42), y: 20, width: min(30, ladderBW * 0.84), height: 4.5), cornerRadius: 1),
                           with: .color(.white.opacity(0.32)), lineWidth: 0.9)

                let sortedLadder = ladder.sorted { num($0, "size_bp") > num($1, "size_bp") }
                let ladderYs = sortedLadder.map { padTop + CGFloat(min(1.0, max(0.0, ($0["rf"] as? Double ?? 0.5)))) * gelH }
                let preferredRungs: Set<Int> = [100, 200, 300, 500, 750, 1000, 1500, 2000, 3000]
                var labelIndices: [Int] = []
                for (idx, rung) in sortedLadder.enumerated() {
                    let bp = num(rung, "size_bp")
                    let y = ladderYs[idx]
                    let isRef = (bp == 500 || bp == 1000)
                    let rect = CGRect(x: lx - ladderBW / 2, y: y - (isRef ? 1.5 : 1.0), width: ladderBW, height: isRef ? 3.0 : 2.0)
                    ctx.fill(Path(roundedRect: rect, cornerRadius: 1), with: .color(Color.cyan.opacity(isRef ? 0.95 : 0.58)))
                    if sortedLadder.count <= 8 || preferredRungs.contains(bp) {
                        labelIndices.append(idx)
                    }
                }
                if !labelIndices.isEmpty {
                    let rawLadYs = labelIndices.map { ladderYs[$0] }
                    let relaxedLadYs = GelLabelLayout.relaxVerticalCG(rawLadYs, minY: padTop + 2, maxY: size.height - 10, minGap: 13.0)
                    for (pos, idx) in labelIndices.enumerated() {
                        let bp = num(sortedLadder[idx], "size_bp")
                        let y = ladderYs[idx]
                        let ly = relaxedLadYs[pos]
                        let isRef = (bp == 500 || bp == 1000)
                        if abs(ly - y) > 1.5 {
                            var lp = Path()
                            lp.move(to: CGPoint(x: padLeft - 2, y: ly))
                            lp.addLine(to: CGPoint(x: lx - ladderBW / 2 - 2, y: y))
                            ctx.stroke(lp, with: .color(.cyan.opacity(0.45)), lineWidth: 0.85)
                        }
                        ctx.draw(Text("\(bp)").font(.system(size: 9.8, weight: isRef ? .bold : .regular, design: .monospaced)).foregroundStyle(isRef ? Color(red: 0.55, green: 0.95, blue: 1.0) : Color.cyan.opacity(0.85)),
                                 at: CGPoint(x: padLeft - 5, y: ly), anchor: .trailing)
                    }
                }

                // Isoform sample lanes with balanced PAV collision resolution & leader lines
                let useSideLabels = colW >= 104
                let maxHeaderChars = max(8, Int(colW / 7.2))
                for (idx, lane) in lanes.enumerated() {
                    let colLeft = padLeft + colW * CGFloat(idx + 1)
                    let headerX = colLeft + colW * 0.5
                    let rawTitle = str(lane, "isoform")
                    let title = rawTitle.count > maxHeaderChars ? String(rawTitle.prefix(max(4, maxHeaderChars - 1))) + "…" : rawTitle
                    ctx.draw(Text(title).font(.system(size: 10.5, weight: .bold)).foregroundStyle(.white), at: CGPoint(x: headerX, y: 11))

                    let bw: CGFloat = useSideLabels ? min(44, colW * 0.36) : min(40, colW * 0.54)
                    let bandCX: CGFloat = useSideLabels ? (colLeft + colW * 0.30) : headerX
                    let bandX1 = bandCX - bw / 2
                    let bandX2 = bandCX + bw / 2
                    let well = CGRect(x: bandCX - min(14, bw * 0.42), y: 20, width: min(28, bw * 0.84), height: 4.5)
                    ctx.stroke(Path(roundedRect: well, cornerRadius: 1), with: .color(.white.opacity(0.35)), lineWidth: 0.9)

                    let bands = (lane["bands"] as? [Object] ?? []).sorted {
                        let r0 = $0["rf"] as? Double ?? 0.5
                        let r1 = $1["rf"] as? Double ?? 0.5
                        if r0 != r1 { return r0 < r1 }
                        return num($0, "size_bp") > num($1, "size_bp")
                    }
                    if bands.isEmpty {
                        ctx.draw(Text("—").font(.system(size: 11, design: .monospaced)).foregroundStyle(.white.opacity(0.30)),
                                 at: CGPoint(x: bandCX, y: padTop + gelH * 0.5))
                        continue
                    }

                    let bandYs = bands.map { padTop + CGFloat(min(1.0, max(0.0, ($0["rf"] as? Double ?? 0.5)))) * gelH }
                    let minDists = GelLabelLayout.minNeighborDistances(bandYs.map { Double($0) })
                    let idealLblYs = useSideLabels ? bandYs : bandYs.map { max(padTop + 8, $0 - 11) }
                    let labelYs = GelLabelLayout.relaxVerticalCG(idealLblYs, minY: padTop + 6, maxY: size.height - 10, minGap: 13.5)

                    for (bIdx, band) in bands.enumerated() {
                        let bp = num(band, "size_bp")
                        let y = bandYs[bIdx]
                        let ly = labelYs[bIdx]
                        let isClose = minDists[bIdx] < 4.5
                        let isLow = bp > 0 && bp < 100
                        let bandColor = isLow ? Color(red: 0.99, green: 0.80, blue: 0.30) : Color(red: 0.35, green: 0.95, blue: 0.55)
                        let glowH: CGFloat = isClose ? 3.2 : 5.0
                        let coreH: CGFloat = isClose ? 1.8 : 2.8
                        ctx.fill(Path(roundedRect: CGRect(x: bandX1, y: y - glowH / 2, width: bw, height: glowH), cornerRadius: 1.5),
                                 with: .color(bandColor.opacity(isClose ? 0.20 : 0.25)))
                        ctx.fill(Path(roundedRect: CGRect(x: bandX1, y: y - coreH / 2, width: bw, height: coreH), cornerRadius: 1.0),
                                 with: .color(bandColor))

                        let lblText = isLow ? "\(bp) (<100)" : "\(bp) bp"
                        if useSideLabels {
                            let gutter: CGFloat = min(16, max(10, colW * 0.11))
                            let lStart = bandX2 + 2
                            let lMid1 = bandX2 + gutter * 0.32
                            let lMid2 = bandX2 + gutter * 0.78
                            let lEnd = bandX2 + gutter
                            let labelX = lEnd + 3
                            if abs(ly - y) > 1.5 {
                                var lp = Path()
                                lp.move(to: CGPoint(x: lStart, y: y))
                                lp.addLine(to: CGPoint(x: lMid1, y: y))
                                lp.addLine(to: CGPoint(x: lMid2, y: ly))
                                lp.addLine(to: CGPoint(x: lEnd, y: ly))
                                ctx.stroke(lp, with: .color(bandColor.opacity(0.68)), lineWidth: 0.95)
                            }
                            ctx.draw(Text(lblText).font(.system(size: 10.0, weight: .bold, design: .monospaced)).foregroundStyle(isLow ? bandColor : .white),
                                     at: CGPoint(x: labelX, y: ly), anchor: .leading)
                        } else {
                            if abs(ly - y) > 1.5 {
                                var lp = Path()
                                lp.move(to: CGPoint(x: bandCX, y: y))
                                lp.addLine(to: CGPoint(x: bandCX, y: ly + (ly < y ? 6 : -6)))
                                ctx.stroke(lp, with: .color(bandColor.opacity(0.65)), lineWidth: 0.95)
                            }
                            let pillW = min(colW - 6, CGFloat(lblText.count) * 6.0 + 8)
                            ctx.fill(Path(roundedRect: CGRect(x: bandCX - pillW / 2, y: ly - 6.5, width: pillW, height: 13), cornerRadius: 3),
                                     with: .color(Color.black.opacity(0.72)))
                            ctx.draw(Text(lblText).font(.system(size: 9.8, weight: .bold, design: .monospaced)).foregroundStyle(isLow ? bandColor : .white),
                                     at: CGPoint(x: bandCX, y: ly))
                        }
                    }
                }
            }
            .frame(height: 256)
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.white.opacity(0.14), lineWidth: 0.8))
            .clipShape(RoundedRectangle(cornerRadius: 8))
        }
    }
}

@MainActor struct IsoformPCRView: View {
    @ObservedObject var c: Client
    @ObservedObject var iso: IsoformPCRState

    var body: some View {
        let cands = iso.result["candidates"] as? [Object] ?? []
        let uniqRegs = iso.result["unique_regions"] as? [Object] ?? []
        let uniqJuncs = iso.result["unique_junctions"] as? [Object] ?? []

        return VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "转录本异构体特异性 RT-PCR：特异性模式自动定位独有外显子/剪接接头并验证零交叉扩增；区分模式设计一对共同引物并生成虚拟琼脂糖电泳对照。",
                "Isoform-Specific RT-PCR: Specific mode targets unique exons/splice junctions with zero cross-amplification; Discriminating mode designs one shared primer pair with resolvable virtual gel bands."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 8) {
                Picker(c.t("模式", "Mode"), selection: $iso.mode) {
                    Text(c.t("特异性模式（仅扩增目标）", "Specific (Target Only)")).tag("specific")
                    Text(c.t("区分模式（共同引物电泳区分）", "Discriminating (Shared Primers + Gel)")).tag("discriminating")
                }.frame(width: 332)
                if iso.mode == "specific" && !iso.items.isEmpty {
                    Picker(c.t("目标异构体", "Target"), selection: $iso.targetIndex) {
                        ForEach(Array(iso.items.enumerated()), id: \.offset) { idx, item in
                            Text(item.name).tag(idx)
                        }
                    }.frame(width: 190)
                }
                Spacer()
                Button(c.t("载入 3 异构体示例", "Load 3-Isoform Demo")) { iso.loadDemoIsoforms() }
            }

            HStack(spacing: 8) {
                Text(c.t("产物 bp", "Prod bp")).font(.callout)
                TextField("80", text: $iso.productMin).frame(width: 48)
                Text("–")
                TextField("600", text: $iso.productMax).frame(width: 54)
                if iso.mode == "discriminating" {
                    Text(c.t("最小长度差", "Min Δbp")).font(.callout)
                    TextField("40", text: $iso.minDiffBp).frame(width: 44)
                    Text(c.t("胶浓度%", "Gel %")).font(.callout)
                    TextField("2.0", text: $iso.gelPercent).frame(width: 40)
                }
                Text("Tm °C").font(.callout)
                TextField("60", text: $iso.targetTm).frame(width: 42)
                Spacer()
                Button(c.t("设计异构体引物", "Design Isoform Primers")) {
                    c.work(c.t("异构体 RT-PCR 设计", "Isoform RT-PCR design")) { try await runIsoformDesign() }
                }.disabled(c.busy || iso.items.count < 2)
            }

            // Add isoform from project sequences or inline text
            HStack(spacing: 6) {
                if !c.nav.sequences.isEmpty {
                    Picker(c.t("项目序列", "Project Seq"), selection: $iso.selectedProjectSeqID) {
                        Text(c.t("选择项目序列…", "Select sequence…")).tag("")
                        ForEach(c.nav.sequences, id: \.idKey) { row in
                            Text(str(row, "name")).tag(str(row, "id"))
                        }
                    }.frame(width: 210)
                    Button(c.t("+ 加入项目异构体", "+ Add Project Seq")) {
                        if let row = c.nav.sequences.first(where: { str($0, "id") == iso.selectedProjectSeqID }) {
                            iso.items.append(IsoformDraftItem(name: str(row, "name"), projectID: c.pid, sequenceID: str(row, "id"), sequence: ""))
                        }
                    }.disabled(iso.selectedProjectSeqID.isEmpty)
                }
                TextField(c.t("异构体名", "Name"), text: $iso.newName).frame(width: 110)
                TextField(c.t("粘贴 cDNA/mRNA 序列", "Paste cDNA/mRNA sequence"), text: $iso.newSeq).font(.system(.callout, design: .monospaced))
                Button(c.t("+ 添加", "+ Add")) {
                    let s = iso.newSeq.trimmingCharacters(in: .whitespacesAndNewlines)
                    if s.count >= 60 {
                        iso.items.append(IsoformDraftItem(name: iso.newName.isEmpty ? "Iso_\(iso.items.count + 1)" : iso.newName, projectID: nil, sequenceID: nil, sequence: s))
                        iso.newSeq = ""
                        iso.newName = "Isoform_\(iso.items.count + 1)"
                    }
                }.disabled(iso.newSeq.trimmingCharacters(in: .whitespacesAndNewlines).count < 60)
            }

            if !iso.items.isEmpty {
                HStack(spacing: 6) {
                    ForEach(Array(iso.items.enumerated()), id: \.element.id) { idx, item in
                        HStack(spacing: 4) {
                            Text("\(idx + 1). \(item.name)").font(.subheadline.bold())
                            Button("×") {
                                iso.items.remove(at: idx)
                                if iso.targetIndex >= iso.items.count { iso.targetIndex = max(0, iso.items.count - 1) }
                            }.buttonStyle(.plain).font(.subheadline).foregroundStyle(.red)
                        }
                        .padding(.horizontal, 7).padding(.vertical, 3)
                        .background(Color.blue.opacity(0.12), in: RoundedRectangle(cornerRadius: 4))
                    }
                    Spacer()
                }
            }

            Divider()
            ScrollView {
                if iso.result.isEmpty {
                    ReadableEmptyState(
                        icon: "arrow.triangle.branch",
                        title: c.t("尚未设计异构体 RT-PCR 引物", "No Isoform RT-PCR Design Yet"),
                        message: c.t("请添加至少 2 条同一基因的转录本异构体（可从项目序列加入、粘贴或点击“载入 3 异构体示例”），然后点击“设计异构体引物”。",
                                     "Add at least 2 transcript isoforms of the same gene (from project sequences, pasted cDNA, or Load 3-Isoform Demo), then click Design.")
                    )
                } else {
                    VStack(alignment: .leading, spacing: 10) {
                        if iso.mode == "specific" {
                            Text(c.t(
                                "识别到目标独有区段 \(uniqRegs.count) 处 · 独有剪接接头 \(uniqJuncs.count) 处 · 通过零交叉扩增验证候选 \(cands.count) 对",
                                "Detected \(uniqRegs.count) unique exon region(s) · \(uniqJuncs.count) unique splice junction(s) · \(cands.count) verified zero-cross-amp pair(s)"
                            )).font(.callout.bold()).foregroundStyle(cands.isEmpty ? .orange : .green)
                        } else {
                            Text(c.t(
                                "全异构体保守区段 \(num(iso.result, "conserved_block_count")) 处 · 可电泳区分候选 \(cands.count) 对",
                                "Found \(num(iso.result, "conserved_block_count")) conserved block(s) across all isoforms · \(cands.count) discriminating pair(s)"
                            )).font(.callout.bold()).foregroundStyle(cands.isEmpty ? .orange : .green)
                        }

                        if let first = cands.first, let gel = first["virtual_gel"] as? Object {
                            IsoformVirtualGelView(c: c, gel: gel)
                        }

                        ForEach(Array(cands.enumerated()), id: \.offset) { _, cand in
                            let f = cand["forward"] as? Object ?? [:]
                            let r = cand["reverse"] as? Object ?? [:]
                            let amps = cand["amplicons_by_isoform"] as? [Object] ?? []
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(c.t("候选 #\(num(cand, "rank"))", "Pair #\(num(cand, "rank"))")).font(.headline)
                                    if !str(cand, "specificity_mechanism").isEmpty {
                                        Text(str(cand, "specificity_mechanism")).font(.subheadline.bold())
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(.blue.opacity(0.14), in: RoundedRectangle(cornerRadius: 4))
                                    }
                                    if let prodLen = cand["product_length_bp"] as? Int {
                                        Text("\(prodLen) bp").font(.system(.callout, design: .monospaced).bold())
                                    }
                                    if let md = cand["min_size_difference_bp"] as? Int {
                                        Text(c.t("最小差 \(md) bp", "Min Δ \(md) bp")).font(.callout.bold()).foregroundStyle(.green)
                                    }
                                    Spacer()
                                    Text(String(format: "ΔTm %.1f°C · Het %.1f kcal/mol", cand["delta_tm_c"] as? Double ?? 0, cand["heterodimer_dg_kcal_mol"] as? Double ?? 0))
                                        .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary)
                                }
                                Text("F: \(str(f, "sequence"))  (Tm \(String(format: "%.1f", f["tm_c"] as? Double ?? 0))°C, GC \(String(format: "%.1f", f["gc_percent"] as? Double ?? 0))%)")
                                    .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                Text("R: \(str(r, "sequence"))  (Tm \(String(format: "%.1f", r["tm_c"] as? Double ?? 0))°C, GC \(String(format: "%.1f", r["gc_percent"] as? Double ?? 0))%)")
                                    .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                if !amps.isEmpty {
                                    let bandText = amps.map { "\(str($0, "isoform")): \(num($0, "product_length_bp")) bp" }.joined(separator: "  |  ")
                                    Text(bandText).font(.system(.subheadline, design: .monospaced)).foregroundStyle(.blue)
                                }
                            }
                            .padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            if !iso.result.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(iso.result))
            }
        }
    }

    private func runIsoformDesign() async throws {
        let isoPayload: [Object] = iso.items.map { item in
            if let pid = item.projectID, let sid = item.sequenceID {
                return ["name": item.name, "project_id": pid, "sequence_id": sid]
            }
            return ["name": item.name, "sequence": item.sequence]
        }
        let body: Object = [
            "isoforms": isoPayload,
            "mode": iso.mode,
            "target_isoform_index": min(max(0, iso.targetIndex), max(0, iso.items.count - 1)),
            "product_min": Int(iso.productMin) ?? 80,
            "product_max": Int(iso.productMax) ?? 600,
            "min_size_difference_bp": Int(iso.minDiffBp) ?? 40,
            "target_tm_c": Double(iso.targetTm) ?? 60.0,
            "gel_agarose_percent": Double(iso.gelPercent) ?? 2.0,
            "conditions": ["polymerase": iso.polymerase],
        ]
        iso.result = try await c.api("/tools/primers/isoform-rt-pcr", "POST", body)
    }
}
