import AppKit
import SwiftUI

// MARK: - Right column

@MainActor struct WorkspaceInspector: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState

    private func title(_ tab: InspectorTab) -> String {
        switch tab {
        case .primers: return c.t("引物", "Primers")
        case .features: return c.t("注释", "Features")
        case .reports: return c.t("报告", "Reports")
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            Picker(c.t("分析栏", "Inspector"), selection: $nav.inspectorTab) {
                ForEach(InspectorTab.allCases) { Text(title($0)).tag($0) }
            }
            .labelsHidden()
            .pickerStyle(.segmented)
            .tint(DesignTokens.brandTealButtonFill)
            .padding(.horizontal, 14)
            .padding(.vertical, 9)
            Divider()
            Group {
                switch nav.inspectorTab {
                case .primers: PrimerInspector(c: c, nav: nav, d: d, ed: ed)
                case .features: FeatureInspector(c: c, nav: nav, ed: ed, v: c.viewerState, f: c.featureEditorState)
                case .reports: ReportInspector(c: c, nav: nav, d: d)
                }
            }
            .frame(maxHeight: .infinity, alignment: .top)
            if d.hasStandaloneOutput {
                Divider()
                LatestResultStrip(c: c, d: d)
            }
        }
    }
}

// MARK: - Primers: set up, choose, check, save

@MainActor private struct PrimerInspector: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var ed: SequenceEditorState

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    PrimerSetup(c: c, nav: nav, d: d, ed: ed)
                    if d.candidates.isEmpty {
                        Text(emptyMessage)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        CandidateList(c: c, nav: nav, d: d)
                        if !d.selection.isEmpty {
                            CandidateReview(c: c, nav: nav, d: d)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14)
            }
            if !d.selection.isEmpty {
                Divider()
                HStack(spacing: 8) {
                    Toggle(c.t("附最近 20 条归档", "Attach 20 archives"), isOn: $d.includeMeasurements)
                        .toggleStyle(.checkbox)
                        .tint(DesignTokens.brandTealButtonFill)
                        .lineLimit(1)
                        .help(c.t("保存报告附最近 20 条关联归档", "Attach latest 20 linked archives"))
                    Spacer(minLength: 4)
                    Button(c.t("保存报告", "Save Report")) {
                        c.work(c.t("保存报告", "Save report")) { try await c.report(includeEvidence: d.includeMeasurements) }
                    }
                    .fixedSize()
                    .help(c.t("冻结并保存当前引物分析报告 (⌘S)", "Freeze and save primer report (⌘S)"))
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 9)
            }
        }
    }

    private var emptyMessage: String {
        if !d.output.isEmpty && !d.hasStandaloneOutput { return d.output }
        return nav.sid.isEmpty
            ? c.t("打开一条序列后，设计出的候选引物会列在这里。", "Open a sequence, and designed primer pairs will appear here.")
            : c.t("点“自由设计”后，候选会列在这里；选中一对即可做热力学、模板模拟与 BLAST。",
                  "Choose Design Primers to list candidates here, then pick one to run Thermo, PCR Sim, and BLAST.")
    }
}

@MainActor private struct PrimerSetup: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var ed: SequenceEditorState

    private static let polymerases = [
        ("neb_q5", "NEB Q5"), ("phusion_hf", "Phusion HF"), ("phusion_gc", "Phusion GC"),
        ("taq", "Taq"), ("kapa_hifi", "KAPA HiFi"), ("primestar_gxl", "PrimeSTAR GXL"),
    ]

    private var advancedSummary: String {
        let polymerase = Self.polymerases.first { $0.0 == d.polymerase }?.1 ?? c.t("标准盐校正", "standard salt")
        return c.t("Tm \(d.tmMin)–\(d.tmMax) °C，\(polymerase)", "Tm \(d.tmMin)–\(d.tmMax) °C, \(polymerase)")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 8) {
                GridRow {
                    label(c.t("预设", "Profile"))
                    Picker(c.t("预设", "Profile"), selection: $d.profile) {
                        Text(c.t("常规 PCR", "Standard PCR")).tag("standard-pcr-v1")
                        Text(c.t("qPCR 短扩增子", "qPCR Short Amplicon")).tag("short-qpcr-v1")
                        Text(c.t("克隆扩增", "Cloning PCR")).tag("cloning-pcr-v1")
                        Text(c.t("自定义", "Custom")).tag("custom-v1")
                    }
                    .labelsHidden()
                }
                GridRow {
                    label(c.t("范围", "Target"))
                    Picker(c.t("范围", "Target"), selection: $d.useTarget) {
                        Text(c.t("全长", "Full length")).tag(false)
                        Text(c.t("选区", "Range")).tag(true)
                    }
                    .labelsHidden()
                    .pickerStyle(.segmented)
                    .tint(DesignTokens.brandTealButtonFill)
                    .disabled(nav.sid.isEmpty)
                    .help(d.useTarget
                          ? c.t("围绕选区 \(ed.start)–\(ed.end) 设计", "Design around \(ed.start)–\(ed.end)")
                          : c.t("在整条序列里挑选", "Search the whole sequence"))
                }
                GridRow {
                    label(c.t("候选数", "Limit"))
                    TextField(c.t("候选数", "Limit"), text: $d.candidateLimit)
                        .labelsHidden()
                        .textFieldStyle(.roundedBorder)
                        .monospacedDigit()
                        .frame(width: 54)
                }
            }
            DisclosureGroup {
                advanced.padding(.top, 6)
            } label: {
                VStack(alignment: .leading, spacing: 1) {
                    Text(c.t("高级参数", "Advanced Parameters"))
                    Text(advancedSummary).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Button {
                c.work(c.t("Primer3 设计", "Primer3 design")) { try await c.designPrimers() }
            } label: {
                Text(c.t("自由设计", "Design Primers")).fontWeight(.semibold).frame(maxWidth: .infinity)
            }
            .buttonStyle(.tealProminent)
            .controlSize(.large)
            .disabled(nav.sid.isEmpty)
            .help(c.t("使用 Primer3 设计候选引物对 (⇧⌘D)", "Design primer pairs with Primer3 (⇧⌘D)"))
        }
    }

    private func label(_ text: String) -> some View {
        Text(text).foregroundStyle(.secondary).fixedSize()
    }

    private func numberField(_ prompt: String, _ text: Binding<String>, width: CGFloat, name: String) -> some View {
        TextField(prompt, text: text)
            .textFieldStyle(.roundedBorder)
            .monospacedDigit()
            .frame(width: width)
            .accessibilityLabel(name)
            .help(name)
    }

    private var advanced: some View {
        VStack(alignment: .leading, spacing: 9) {
            Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 8) {
                GridRow {
                    label(c.t("产物 bp", "Product bp"))
                    HStack(spacing: 4) {
                        numberField(c.t("最小", "Min"), $d.productMin, width: 58, name: c.t("最小产物长度", "Minimum product length"))
                        Text("–").foregroundStyle(.secondary)
                        numberField(c.t("最大", "Max"), $d.productMax, width: 58, name: c.t("最大产物长度", "Maximum product length"))
                    }
                }
                GridRow {
                    label("Tm °C")
                    HStack(spacing: 4) {
                        numberField("57", $d.tmMin, width: 42, name: c.t("最低 Tm", "Minimum Tm"))
                        numberField("60", $d.tmOpt, width: 42, name: c.t("最适 Tm", "Optimal Tm"))
                        numberField("63", $d.tmMax, width: 42, name: c.t("最高 Tm", "Maximum Tm"))
                    }
                }
                GridRow {
                    label("ΔTm °C")
                    numberField("3", $d.maxDiffTm, width: 42, name: c.t("引物对最大 Tm 差", "Maximum Tm difference within a pair"))
                }
                GridRow {
                    label(c.t("聚合酶", "Polymerase"))
                    Picker(c.t("聚合酶 Tm", "Pol Tm"), selection: $d.polymerase) {
                        Text(c.t("标准盐校正", "Standard")).tag("standard")
                        ForEach(Self.polymerases, id: \.0) { Text($0.1).tag($0.0) }
                    }
                    .labelsHidden()
                }
                GridRow {
                    label(c.t("F 5′ 接头", "F 5′ tail"))
                    tailField($d.tailForward, name: c.t("F 5′ 接头（可选）", "F 5′ Tail (optional)"))
                }
                GridRow {
                    label(c.t("R 5′ 接头", "R 5′ tail"))
                    tailField($d.tailReverse, name: c.t("R 5′ 接头（可选）", "R 5′ Tail (optional)"))
                }
                GridRow {
                    label(c.t("参考库", "BLAST ref"))
                    ReferenceMenu(c: c, nav: nav, d: d)
                }
            }
            VStack(alignment: .leading, spacing: 6) {
                Toggle(c.t("跨外显子接头", "Exon Junction"), isOn: $d.requireExonJunction)
                Toggle(c.t("TaqMan 探针", "TaqMan Probe"), isOn: $d.pickInternalProbe)
                HStack {
                    Toggle(c.t("避让模板发夹", "Avoid Hairpins"), isOn: $d.avoidTemplateHairpins)
                    Spacer(minLength: 4)
                    Button(c.t("扫描发夹", "Scan")) {
                        c.work(c.t("模板发夹扫描", "Scan template hairpins")) { try await c.scanTemplateHairpinsForMap() }
                    }
                    .controlSize(.small)
                    .disabled(nav.sid.isEmpty || c.busy)
                    .help(c.t("扫描模板高稳定发夹，并在图谱上标出", "Find stable template hairpins and mark them on the map"))
                }
            }
            .toggleStyle(.checkbox)
            .tint(DesignTokens.brandTealButtonFill)
        }
    }

    private func tailField(_ text: Binding<String>, name: String) -> some View {
        TextField(c.t("可选", "Optional"), text: text)
            .textFieldStyle(.roundedBorder)
            .font(.system(.callout, design: .monospaced))
            .accessibilityLabel(name)
            .help(name)
    }
}

/// Reachable before any candidate exists (advanced parameters) and again beside the BLAST check.
@MainActor private struct ReferenceMenu: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        Menu {
            Button(c.t("内置参考面板（3 条转录本）", "Built-in Panel (3 Transcripts)")) {
                c.work(c.t("准备内置面板", "Prepare built-in panel")) { try await c.prepareReference() }
            }
            Button(c.t("索引当前项目全部序列（BLAST）", "Index All Project Sequences (BLAST)")) {
                c.work(c.t("索引项目序列", "Index project sequences")) { try await c.indexProjectReference() }
            }.disabled(nav.pid.isEmpty || nav.sequences.isEmpty)
        } label: {
            Text(d.refRelease.isEmpty
                 ? c.t("选择参考库", "Select reference")
                 : (d.refLabel.isEmpty ? c.t("已载入", "Loaded") : d.refLabel))
                .lineLimit(1)
        }
        .help(c.t("BLAST 特异性检查使用的本机参考库", "Local reference used by the BLAST specificity check"))
    }
}

@MainActor private struct CandidateList: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        let picked = num(d.selection, "rank")
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline) {
                Text(c.t("候选引物", "Candidate Primers")).font(.headline)
                Text("\(d.candidates.count)").monospacedDigit().foregroundStyle(.secondary)
                Spacer()
                Text(c.t("产物位置", "Position")).font(.subheadline).foregroundStyle(.secondary)
            }
            VStack(spacing: 1) {
                ForEach(Array(d.candidates.enumerated()), id: \.offset) { _, candidate in
                    row(candidate, active: !d.selection.isEmpty && num(candidate, "rank") == picked)
                }
            }
            .padding(.horizontal, -8)
        }
    }

    private func tm(_ candidate: Object, _ side: String) -> String {
        ((candidate[side] as? Object)?["tm_c"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
    }

    private func row(_ candidate: Object, active: Bool) -> some View {
        let product = candidate["product"] as? Object ?? [:]
        return Button {
            c.selectCandidate(candidate)
        } label: {
            HStack(spacing: 8) {
                Text("\(num(candidate, "rank"))")
                    .foregroundStyle(active ? DesignTokens.brandTealInk : Color.secondary)
                    .frame(minWidth: 14, alignment: .leading)
                Text("\(num(candidate, "product_length")) bp")
                    .fontWeight(active ? .semibold : .regular)
                    .fixedSize()
                Text("\(tm(candidate, "forward")) / \(tm(candidate, "reverse")) °C"
                     + (candidate["probe"] != nil ? c.t(" +探针", " +probe") : ""))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                Spacer(minLength: 4)
                AmpliconPosition(start: num(product, "start"), end: num(product, "end"),
                                 length: num(nav.sequence, "length"), active: active)
            }
            .monospacedDigit()
            .padding(.horizontal, 8)
            .frame(height: 27)
            .background(active ? DesignTokens.brandTealSelection : Color.clear, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected : [])
    }
}

/// Where the amplicon sits along the template; a product crossing the origin shows as two pieces.
private struct AmpliconPosition: View {
    let start: Int
    let end: Int
    let length: Int
    let active: Bool

    var body: some View {
        Canvas { ctx, size in
            ctx.fill(Path(CGRect(x: 0, y: size.height / 2 - 0.5, width: size.width, height: 1)), with: .color(DesignTokens.backboneInk))
            guard length > 0, start != end else { return }
            let pieces = end > start ? [(start, end)] : [(start, length), (0, end)]
            for (from, to) in pieces where to > from {
                let left = CGFloat(from) / CGFloat(length) * size.width
                let width = max(3, CGFloat(to - from) / CGFloat(length) * size.width)
                let box = CGRect(x: min(left, size.width - width), y: size.height / 2 - 3, width: width, height: 6)
                ctx.fill(Path(roundedRect: box, cornerRadius: 1), with: .color(active ? DesignTokens.brandTeal : .secondary))
            }
        }
        .frame(width: 52, height: 14)
        .accessibilityHidden(true)
    }
}

// MARK: - Checks for the picked pair

@MainActor private struct CandidateReview: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState

    private enum CheckState { case pending, done, attention }

    private func oligo(_ side: String) -> Object { d.selection[side] as? Object ?? [:] }

    private func orderSequence(_ side: String) -> String {
        let order = str(oligo(side), "order_sequence")
        return order.isEmpty ? str(oligo(side), "sequence") : order
    }

    private func value(_ raw: Any?, _ format: String = "%.1f") -> String {
        (raw as? Double).map { String(format: format, $0) } ?? "—"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 8) {
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 8, verticalSpacing: 2) {
                    oligoRows("F", "forward")
                    oligoRows("R", "reverse")
                }
                Spacer(minLength: 0)
                Button(c.t("复制", "Copy")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString("F: \(orderSequence("forward"))\nR: \(orderSequence("reverse"))", forType: .string)
                    c.status = c.t("已复制所选引物对（5'→3'）", "Copied selected primer pair (5'→3')")
                }
                .controlSize(.small)
                .fixedSize()
                .help(c.t("复制两条引物的订购序列（5′→3′）", "Copy both order sequences (5′→3′)"))
            }
            VStack(spacing: 0) {
                thermoRow
                Divider().padding(.leading, 24)
                pcrRow
                Divider().padding(.leading, 24)
                blastRow
                Divider().padding(.leading, 24)
                checkRow(c.t("实验记录", "Validation"), state: .pending, action: c.t("填写…", "Record…")) {
                    c.openSheet(.validation)
                } detail: {
                    Text(c.t("记录批次、方法与结果", "Batch, method and result"))
                }
            }
            RawJSONDisclosure(c: c, rawText: d.selectionOutput)
        }
    }

    @ViewBuilder
    private func oligoRows(_ name: String, _ side: String) -> some View {
        GridRow {
            Text(name).foregroundStyle(.secondary)
            Text(orderSequence(side))
                .font(.system(size: 11.5, design: .monospaced))
                .lineLimit(1)
                .truncationMode(.middle)
                .textSelection(.enabled)
                .help(orderSequence(side))
        }
        GridRow {
            Text("")
            Text("Tm \(value(oligo(side)["tm_c"])) °C\(c.t("，", ", "))GC \(value(oligo(side)["gc_percent"], "%.0f"))%")
                .font(.subheadline)
                .monospacedDigit()
                .foregroundStyle(.secondary)
        }
    }

    private var thermoRow: some View {
        let result = d.reviewResults["thermo"]
        return checkRow(c.t("热力学", "Thermo"), state: result == nil ? .pending : .done) {
            c.work(c.t("热力学", "Thermodynamics")) { try await c.review("thermo", "/primers/analyze") }
        } detail: {
            if let result {
                let oligos = result["oligos"] as? Object ?? [:]
                let forward = value(((oligos["forward"] as? Object)?["hairpin"] as? Object)?["delta_g_kcal_mol"])
                let reverse = value(((oligos["reverse"] as? Object)?["hairpin"] as? Object)?["delta_g_kcal_mol"])
                let dimer = value((result["heterodimer"] as? Object)?["delta_g_kcal_mol"])
                Text(c.t("发夹 F \(forward)、R \(reverse)，异二聚体 \(dimer) kcal/mol",
                         "Hairpin F \(forward), R \(reverse); heterodimer \(dimer) kcal/mol"))
            } else {
                Text(c.t("发夹与二聚体", "Hairpins and dimers"))
            }
        }
    }

    private var pcrRow: some View {
        let result = d.reviewResults["pcr"]
        let products = result?["products"] as? [Object] ?? []
        let total = d.reviewProductTotals["pcr"] ?? products.count
        return checkRow(c.t("模板模拟", "PCR Sim"), state: result == nil ? .pending : (total == 1 ? .done : .attention)) {
            c.work(c.t("模板模拟", "In-silico PCR")) { try await c.review("pcr", "/pcr/simulate") }
        } detail: {
            if result == nil {
                Text(c.t("在模板上模拟扩增", "Simulate amplification on the template"))
            } else if total == 0 {
                Text(c.t("未检出预期产物", "No products detected"))
            } else {
                let sizes = products.prefix(4).map { item in
                    ((item["length"] as? Int) ?? (item["length_bp"] as? Int)).map { "\($0) bp" } ?? "—"
                }.joined(separator: c.t("、", ", "))
                Text(c.t("\(total) 条产物：\(sizes)", "\(total) product(s): \(sizes)") + (total > 4 ? "…" : ""))
            }
        }
    }

    private var blastRow: some View {
        let result = d.reviewResults["specificity"]
        let total = d.reviewProductTotals["specificity"]
        return checkRow("BLAST", state: result == nil ? .pending : ((total ?? 0) > 1 ? .attention : .done)) {
            c.work(c.t("BLAST 特异性", "BLAST specificity")) { try await c.review("specificity", "/primers/specificity") }
        } detail: {
            VStack(alignment: .leading, spacing: 3) {
                if result != nil {
                    let count = total.map(String.init) ?? "—"
                    Text(c.t("参考库内 \(count) 条潜在产物，不代表全基因组特异性",
                             "\(count) potential product(s) in this reference; not genome-wide specificity"))
                }
                ReferenceMenu(c: c, nav: nav, d: d)
                    .menuStyle(.button)
                    .buttonStyle(.borderless)
                    .fixedSize()
            }
        }
    }

    private func checkRow<Detail: View>(
        _ title: String, state: CheckState, action: String? = nil,
        run: @escaping () -> Void, @ViewBuilder detail: () -> Detail
    ) -> some View {
        let symbol = state == .pending ? "circle.dashed" : (state == .done ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
        let tone = state == .pending ? Color.secondary : (state == .done ? DesignTokens.brandTeal : DesignTokens.statusWarn)
        let stateName = state == .pending ? c.t("未检查", "Not run") : (state == .done ? c.t("已完成", "Done") : c.t("需要留意", "Needs attention"))
        let verb = action ?? (state == .pending ? c.t("检查", "Run") : c.t("重跑", "Rerun"))
        return HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: symbol)
                .foregroundStyle(tone)
                .frame(width: 16)
                .accessibilityLabel(action == nil ? stateName : "")
                .accessibilityHidden(action != nil)
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                detail()
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 4)
            Button(verb, action: run)
                .controlSize(.small)
                .fixedSize()
                .accessibilityLabel("\(verb) \(title)")
        }
        .padding(.vertical, 6)
    }
}

// MARK: - Features and unique cutters

@MainActor private struct FeatureInspector: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState
    @ObservedObject var f: FeatureEditorState

    var body: some View {
        let actions = SequenceMapActions(c)
        let features = actions.features
        let total = (nav.sequence["features"] as? [Object] ?? []).count
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 1) {
                        if features.isEmpty {
                            Text(nav.sid.isEmpty
                                 ? c.t("打开一条序列后，它的特征会列在这里。", "Open a sequence to list its features here.")
                                 : c.t("当前序列暂无特征注释。可以用下方的“自动注释”识别质粒元件，或手动编辑。",
                                       "No feature annotations yet. Auto-annotate below to find plasmid parts, or edit by hand."))
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(6)
                        }
                        ForEach(features) { feature in
                            featureRow(feature, active: v.selectedFeatureIndex == feature.id, actions: actions)
                                .id(feature.id)
                        }
                        if total > SequenceMapActions.featureLimit {
                            Text(c.t("共 \(total) 条，这里列出前 \(SequenceMapActions.featureLimit) 条。",
                                     "Showing the first \(SequenceMapActions.featureLimit) of \(total)."))
                                .font(.subheadline).foregroundStyle(.secondary).padding(8)
                        }
                        if ed.showMapRestriction, !nav.sid.isEmpty { siteSection(actions) }
                        if !ed.details.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            RawJSONDisclosure(c: c, rawText: ed.details).padding(8)
                        }
                    }
                    .padding(8)
                }
                .onChange(of: v.selectedFeatureIndex) { _, index in
                    if let index { withAnimation(.easeInOut(duration: 0.16)) { proxy.scrollTo(index) } }
                }
            }
            if !nav.sid.isEmpty {
                Divider()
                footer
            }
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Button(c.t("自动注释", "Auto-Annotate")) {
                    c.work(c.t("质粒元件自动注释", "Auto-annotate plasmid")) {
                        let result = try await c.autoAnnotateSequence(apply: true)
                        f.autoAnnotateSummary = c.t(
                            "匹配 \(num(result, "match_count")) 项，新增 \(num(result, "added_feature_count")) 条注释",
                            "Matched \(num(result, "match_count")), added \(num(result, "added_feature_count")) feature(s)"
                        )
                    }
                }
                .help(c.t("质粒元件自动注释 (⇧⌘A)", "Auto-Annotate Plasmid (⇧⌘A)"))
                Button(c.t("编辑特征…", "Edit…")) {
                    f.load(from: nav.sequence)
                    c.openSheet(.featureEditor)
                }
                .help(c.t("新增、修改或删除特征注释", "Add, change or delete feature annotations"))
                Spacer(minLength: 4)
                Toggle(c.t("单切酶", "Cutters"), isOn: $ed.showMapRestriction)
                    .toggleStyle(.checkbox)
                    .tint(DesignTokens.brandTealButtonFill)
                    .fixedSize()
                    .help(c.t("列出并在图谱上标出只切一次的限制酶", "List enzymes that cut once and mark them on the map"))
            }
            .disabled(nav.isMRNA)
            if !f.autoAnnotateSummary.isEmpty {
                Text(f.autoAnnotateSummary).font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
    }

    private func featureRow(_ feature: MapFeatureSpan, active: Bool, actions: SequenceMapActions) -> some View {
        Button {
            actions.select(feature)
        } label: {
            HStack(spacing: 9) {
                FeatureGlyph(feature)
                VStack(alignment: .leading, spacing: 1) {
                    Text(feature.label).fontWeight(active ? .semibold : .regular).lineLimit(1).truncationMode(.tail)
                    Text(feature.kindTitle(c.lang)).font(.subheadline).foregroundStyle(.secondary)
                }
                Spacer(minLength: 6)
                VStack(alignment: .trailing, spacing: 1) {
                    Text("\(SequenceFormatting.formattedLength(feature.start))–\(SequenceFormatting.formattedLength(feature.end))")
                    Text("\(SequenceFormatting.formattedLength(feature.end - feature.start)) \(nav.baseUnit)\(c.t("，", ", "))"
                         + (feature.strand < 0 ? c.t("反链", "reverse") : c.t("正链", "forward")))
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                .monospacedDigit()
                .fixedSize()
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(active ? DesignTokens.brandTealSelection : Color.clear, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu { actions.menuItems(for: feature) }
        .accessibilityAddTraits(active ? .isSelected : [])
        .help("\(feature.type) \(feature.label)")
    }

    private var siteEmptyText: String {
        switch ed.mapRestrictionScan {
        case "done": return c.t("没有只切一次的限制酶。", "No enzyme cuts this sequence exactly once.")
        case "failed": return c.t("扫描未完成，请重新勾选「单切酶」。", "The scan did not finish. Tick Cutters again.")
        default: return c.t("正在扫描单切限制酶…", "Scanning for unique cutters…")
        }
    }

    @ViewBuilder
    private func siteSection(_ actions: SequenceMapActions) -> some View {
        let sites = actions.uniqueSites
        Text(c.t("单切酶位点", "Unique cutters")).font(.headline).padding(.horizontal, 8).padding(.top, 14).padding(.bottom, 4)
        if sites.isEmpty {
            Text(siteEmptyText).foregroundStyle(.secondary).padding(.horizontal, 8)
        }
        ForEach(sites, id: \.self) { site in
            let active = v.selectedSite == site
            Button {
                actions.select(site)
            } label: {
                HStack {
                    Text(site.enzyme).fontWeight(active ? .semibold : .regular)
                    Spacer()
                    Text(SequenceFormatting.formattedLength(site.pos)).monospacedDigit().foregroundStyle(.secondary)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(active ? DesignTokens.brandTealSelection : Color.clear, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .contextMenu { actions.menuItems(for: site) }
            .accessibilityAddTraits(active ? .isSelected : [])
        }
    }
}

// MARK: - Reports and measured QC

@MainActor private struct ReportInspector: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(c.t("历史报告", "Report History")).font(.headline)
                        if !d.reports.isEmpty { Text("\(d.reports.count)").monospacedDigit().foregroundStyle(.secondary) }
                    }
                    if d.reports.isEmpty {
                        Text(c.t("当前项目还没有保存过报告。在“引物”页选中一对候选后，点“保存报告”。",
                                 "No saved reports in this project. Pick a candidate under Primers, then choose Save Report."))
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        VStack(spacing: 1) {
                            ForEach(Array(d.reports.enumerated()), id: \.offset) { _, row in reportRow(row) }
                        }
                        .padding(.horizontal, -8)
                    }
                    HStack(spacing: 8) {
                        downloadMenu
                        Button(c.t("打开导入报告", "Open Imported")) {
                            c.work(c.t("读取导入报告", "Open imported report")) { try await c.openImportedReport() }
                        }
                        .disabled(!d.isArchivedReport)
                        .help(c.t("打开导入的归档报告", "Open Imported Report"))
                    }
                    .fixedSize()
                }
                Divider()
                VStack(alignment: .leading, spacing: 8) {
                    Text(c.t("实测质控", "Measured QC")).font(.headline)
                    Button(c.t("qPCR 标准曲线…", "qPCR Standard Curve…")) {
                        if d.curveJSON.isEmpty {
                            d.curveJSON = "{\"levels\":[{\"quantity\":1,\"cq\":[30,30]},{\"quantity\":10,\"cq\":[26.7]},{\"quantity\":100,\"cq\":[23.4]}]}"
                        }
                        c.openSheet(.curve)
                    }
                    Button(c.t("Sanger / qPCR 实验与归档…", "Sanger / qPCR Experiments & Archives…")) { c.openSheet(.measurements) }
                        .help(c.t("实验记录、Sanger / qPCR 与组学质控中心 (⌘4)", "Measurements & QC Center (⌘4)"))
                    Button(c.t("全质粒长读长核验 (Nanopore)…", "Whole-Plasmid Verify (Nanopore)…")) { c.openSheet(.wholePlasmid) }
                        .disabled(nav.sid.isEmpty || nav.isMRNA)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(14)
        }
    }

    private func reportRow(_ row: Object) -> some View {
        let id = str(row, "report_id")
        let active = id == d.activeReport
        let imported = num(row, "archived_import") == 1
        return Button {
            d.activeReport = id
        } label: {
            HStack(spacing: 8) {
                Image(systemName: imported ? "archivebox" : "doc.text")
                    .foregroundStyle(active ? DesignTokens.brandTealInk : Color.secondary)
                    .frame(width: 16)
                Text(str(row, "created_at")).monospacedDigit().lineLimit(1).truncationMode(.tail)
                Spacer(minLength: 4)
                if imported { Text(c.t("导入归档", "Imported")).font(.subheadline).foregroundStyle(.secondary).fixedSize() }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(active ? DesignTokens.brandTealSelection : Color.clear, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private var downloadMenu: some View {
        Menu(c.t("下载报告", "Download")) {
            ForEach(d.isArchivedReport ? ["json", "html", "original"] : ["json", "html", "csv", "fasta"], id: \.self) { format in
                Button(format.uppercased()) {
                    c.work(c.t("保存报告文件", "Save report")) {
                        try await c.save("/reports/" + d.activeReport + "?format=" + format,
                                         suggested: format == "original" ? "openmollab-report-original.json" : "openmollab-report." + format)
                    }
                }
            }
        }
        .disabled(d.activeReport.isEmpty)
    }
}

// MARK: - Results that do not belong to a primer pair (backups, imports, curves, annotation runs)

@MainActor private struct LatestResultStrip: View {
    @ObservedObject var c: Client
    @ObservedObject var d: PrimerDesignState

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t("最近结果", "Latest Result")).font(.headline)
                Spacer()
                Button { d.output = d.selectionOutput } label: { Image(systemName: "xmark") }
                    .buttonStyle(.borderless)
                    .accessibilityLabel(c.t("关闭结果", "Dismiss result"))
                    .help(c.t("关闭结果", "Dismiss result"))
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    summary
                    if parsed != nil { RawJSONDisclosure(c: c, rawText: d.output) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 190)
            .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
    }

    private var parsed: Object? {
        d.output.data(using: .utf8).flatMap { try? JSONSerialization.jsonObject(with: $0) as? Object }
    }

    @ViewBuilder
    private var summary: some View {
        if let result = parsed {
            if let efficiency = result["efficiency_percent"] as? Double {
                let slope = (result["slope"] as? Double).map { String(format: "%.3f", $0) } ?? "—"
                let fit = (result["r_squared"] as? Double).map { String(format: "%.4f", $0) } ?? "—"
                Text(c.t("qPCR 标准曲线：效率 \(String(format: "%.1f", efficiency))%，斜率 \(slope)，R² \(fit)",
                         "qPCR standard curve: efficiency \(String(format: "%.1f", efficiency))%, slope \(slope), R² \(fit)"))
                    .monospacedDigit()
            } else {
                Text(c.t("分析结果已更新，完整字段在下方的原始 JSON 里。", "Analysis updated. Expand Raw JSON below to inspect fields."))
                    .foregroundStyle(.secondary)
            }
        } else {
            Text(d.output).textSelection(.enabled)
        }
    }
}
