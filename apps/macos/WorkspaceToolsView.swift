import AppKit
import Foundation
import SwiftUI

// MARK: - 1. Visual Sequence Diff View (DNA + Spliced-CDS Protein Impact)

@MainActor struct SequenceDiffView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var diff: SequenceDiffState

    private func bootstrapIfNeeded() {
        if diff.leftSeqID.isEmpty && !c.sid.isEmpty {
            diff.leftSeqID = c.sid
            diff.leftRevisions = nav.revisions
            if nav.revisions.count >= 2 {
                let sortedRevs = nav.revisions.map { num($0, "revision") }.sorted()
                diff.leftRevision = sortedRevs[sortedRevs.count - 2]
                diff.rightMode = "sequence"
                diff.rightSeqID = c.sid
                diff.rightRevisions = nav.revisions
                diff.rightRevision = sortedRevs.last ?? 0
            } else {
                diff.leftRevision = 0
                if let other = nav.sequences.first(where: { str($0, "id") != c.sid }) {
                    diff.rightMode = "sequence"
                    diff.rightSeqID = str(other, "id")
                    diff.rightRevision = 0
                } else {
                    diff.rightMode = "raw"
                }
            }
        }
    }

    private func loadRevisions(for seqID: String, isLeft: Bool) {
        guard !seqID.isEmpty else { return }
        Task {
            if let resp = try? await c.api("/sequences/" + seqID + "/revisions") {
                let revs = items(resp)
                if isLeft { diff.leftRevisions = revs } else { diff.rightRevisions = revs }
            }
        }
    }

    private func buildSource(mode: String, seqID: String, rev: Int, raw: String, fallbackName: String) throws -> Object {
        if mode == "raw" {
            let clean = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !clean.isEmpty else {
                throw AppError(text: c.t("请粘贴用于对比的 DNA 序列。", "Paste a DNA sequence to compare."))
            }
            return ["name": fallbackName, "sequence": clean]
        }
        guard !seqID.isEmpty else {
            throw AppError(text: c.t("请选择用于对比的项目序列。", "Select a project sequence to compare."))
        }
        var src: Object = ["project_id": c.pid, "sequence_id": seqID]
        if rev > 0 { src["revision"] = rev }
        return src
    }

    private func runDiff() async throws {
        let left = try buildSource(mode: diff.leftMode, seqID: diff.leftSeqID, rev: diff.leftRevision, raw: diff.leftRaw, fallbackName: "Left")
        let right = try buildSource(mode: diff.rightMode, seqID: diff.rightSeqID, rev: diff.rightRevision, raw: diff.rightRaw, fallbackName: "Right")
        diff.result = try await c.api("/tools/sequence-diff", "POST", ["left": left, "right": right])
    }

    private func styledDiffLine(_ seq: String, matchLine: String, isLeft: Bool) -> AttributedString {
        var out = AttributedString()
        let chars = Array(seq)
        let matches = Array(matchLine)
        for i in 0..<chars.count {
            var ch = AttributedString(String(chars[i]))
            let m: Character = i < matches.count ? matches[i] : "|"
            if m != "|" {
                if chars[i] == "-" {
                    ch.foregroundColor = .secondary
                    ch.backgroundColor = Color.gray.opacity(0.18)
                } else {
                    ch.foregroundColor = isLeft ? .red : .blue
                    ch.backgroundColor = (isLeft ? Color.red : Color.blue).opacity(0.18)
                }
            }
            out.append(ch)
        }
        return out
    }

    private func consequenceColor(_ cons: String) -> Color {
        switch cons {
        case "silent": return .secondary
        case "missense": return .orange
        case "nonsense", "frameshift", "start_lost": return .red
        default: return .purple
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("序列 Diff 对比视图（碱基与蛋白变异分析）", "Visual Sequence Diff (Nucleotide & Protein Impact)")).font(.title2.bold())
                Spacer()
                Button(c.t("关闭", "Close")) { nav.showDiff = false }.keyboardShortcut(.cancelAction)
            }
            InlineErrorBanner(c: c)
            Text(c.t(
                "对比任意两条 DNA 序列或同一序列的不同历史修订，精确展示碱基替换、插入/缺失及参考序列 CDS 翻译后的氨基酸影响。",
                "Compare any two DNA sequences or two revisions of the same sequence to inspect substitutions, indels, and spliced-CDS amino-acid consequences."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(alignment: .top, spacing: 12) {
                leftSelectorCard
                rightSelectorCard
            }

            HStack {
                Toggle(c.t("仅显示含差异的比对块", "Show Only Blocks With Differences"), isOn: $diff.onlyDiffBlocks).font(.callout)
                Spacer()
                Button(c.t("交换 A/B", "Swap A/B")) {
                    swap(&diff.leftMode, &diff.rightMode)
                    swap(&diff.leftSeqID, &diff.rightSeqID)
                    swap(&diff.leftRevision, &diff.rightRevision)
                    swap(&diff.leftRaw, &diff.rightRaw)
                    swap(&diff.leftRevisions, &diff.rightRevisions)
                }
                Button(c.t("执行序列对比", "Run Sequence Diff")) {
                    c.work(c.t("计算序列 Diff", "Compute sequence diff")) { try await runDiff() }
                }.buttonStyle(.borderedProminent).disabled(c.busy)
            }

            if !diff.result.isEmpty {
                diffResultsSection
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            } else {
                ReadableEmptyState(
                    icon: "arrow.left.arrow.right.square",
                    title: c.t("尚未运行序列对比", "No Sequence Diff Yet"),
                    message: c.t("选择两条项目序列（或同一序列的旧版与最新版）后点击“执行序列对比”，将逐位展示 SNP、插入/缺失与蛋白错义效应。",
                                 "Choose two sequences (or two revisions of the active sequence) and click Run Sequence Diff.")
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
            }
            Text(c.status).font(.callout).foregroundStyle(.secondary)
        }
        .padding(14)
        .frame(minWidth: 740, idealWidth: 880, minHeight: 540, idealHeight: 620, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
        .onAppear { bootstrapIfNeeded() }
    }

    private var leftSelectorCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t("参考序列 (A / Left)", "Reference (A / Left)")).font(.callout.bold())
                Spacer()
                Picker("", selection: $diff.leftMode) {
                    Text(c.t("项目序列", "Project Seq")).tag("sequence")
                    Text(c.t("粘贴 DNA", "Paste DNA")).tag("raw")
                }.labelsHidden().pickerStyle(.segmented).fixedSize()
            }
            if diff.leftMode == "sequence" {
                HStack {
                    Picker(c.t("序列", "Seq"), selection: $diff.leftSeqID) {
                        Text(c.t("选择序列…", "Select…")).tag("")
                        ForEach(Array(nav.sequences.enumerated()), id: \.offset) { _, row in
                            Text(str(row, "name") + " (\(num(row, "length")) bp)").tag(str(row, "id"))
                        }
                    }
                    .onChange(of: diff.leftSeqID) { _, next in
                        diff.leftRevision = 0
                        loadRevisions(for: next, isLeft: true)
                    }
                    Picker(c.t("修订", "Rev"), selection: $diff.leftRevision) {
                        Text(c.t("最新", "Latest")).tag(0)
                        ForEach(Array(diff.leftRevisions.enumerated()), id: \.offset) { _, r in
                            Text("Rev \(num(r, "revision"))").tag(num(r, "revision"))
                        }
                    }.frame(width: 132)
                }
            } else {
                TextEditor(text: $diff.leftRaw).font(.system(.callout, design: .monospaced)).frame(height: 84).border(.secondary.opacity(0.3))
            }
        }
        .padding(8).frame(maxWidth: .infinity).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private var rightSelectorCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t("目标序列 (B / Right)", "Query (B / Right)")).font(.callout.bold())
                Spacer()
                Picker("", selection: $diff.rightMode) {
                    Text(c.t("项目序列", "Project Seq")).tag("sequence")
                    Text(c.t("粘贴 DNA", "Paste DNA")).tag("raw")
                }.labelsHidden().pickerStyle(.segmented).fixedSize()
            }
            if diff.rightMode == "sequence" {
                HStack {
                    Picker(c.t("序列", "Seq"), selection: $diff.rightSeqID) {
                        Text(c.t("选择序列…", "Select…")).tag("")
                        ForEach(Array(nav.sequences.enumerated()), id: \.offset) { _, row in
                            Text(str(row, "name") + " (\(num(row, "length")) bp)").tag(str(row, "id"))
                        }
                    }
                    .onChange(of: diff.rightSeqID) { _, next in
                        diff.rightRevision = 0
                        loadRevisions(for: next, isLeft: false)
                    }
                    Picker(c.t("修订", "Rev"), selection: $diff.rightRevision) {
                        Text(c.t("最新", "Latest")).tag(0)
                        ForEach(Array(diff.rightRevisions.enumerated()), id: \.offset) { _, r in
                            Text("Rev \(num(r, "revision"))").tag(num(r, "revision"))
                        }
                    }.frame(width: 132)
                }
            } else {
                TextEditor(text: $diff.rightRaw).font(.system(.callout, design: .monospaced)).frame(height: 84).border(.secondary.opacity(0.3))
            }
        }
        .padding(8).frame(maxWidth: .infinity).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private var diffResultsSection: some View {
        let res = diff.result
        let diffs = res["differences"] as? [Object] ?? []
        let allBlocks = res["alignment_blocks"] as? [Object] ?? []
        let shownBlocks = diff.onlyDiffBlocks ? allBlocks.filter { ($0["has_difference"] as? Bool) == true } : allBlocks
        let leftMeta = res["left"] as? Object ?? [:]
        let rightMeta = res["right"] as? Object ?? [:]
        let idPct = (res["identity_fraction"] as? Double).map { String(format: "%.2f%%", $0 * 100) } ?? "—"
        let isIdentical = (res["identical"] as? Bool) == true

        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                diffKpi(c.t("一致率", "Identity"), idPct, isIdentical ? .green : .blue)
                diffKpi(c.t("差异事件", "Differences"), "\(num(res, "difference_count"))", num(res, "difference_count") == 0 ? .green : .orange)
                diffKpi(c.t("替换 / 插入 / 缺失", "Sub / Ins / Del"), "\(num(res, "mismatch_count")) / +\(num(res, "insertion_bp")) / -\(num(res, "deletion_bp")) bp", .primary)
                diffKpi(c.t("蛋白改变变异", "Protein-Altering"), "\(num(res, "protein_altering_count"))", num(res, "protein_altering_count") > 0 ? .red : .green)
                diffKpi(c.t("长度对比", "Lengths"), "\(num(leftMeta, "length_bp")) vs \(num(rightMeta, "length_bp")) bp", .secondary)
                Spacer()
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if isIdentical {
                        Label(c.t("两条序列碱基 100% 完全一致。", "Both sequences are 100% nucleotide-identical."), systemImage: "checkmark.seal.fill")
                            .foregroundStyle(.green).font(.headline)
                    } else {
                        diffVariantsList(diffs)
                    }
                    Divider()
                    diffBlocksList(shownBlocks, totalCount: allBlocks.count)
                }
                .padding(4)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            if !res.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(res))
            }
        }
    }

    private func diffVariantsList(_ diffs: [Object]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(c.t("差异位点与蛋白效应明细（共 \(diffs.count) 处）", "Variant & Protein Consequence Table (\(diffs.count) events)")).font(.headline)
            ForEach(Array(diffs.prefix(100).enumerated()), id: \.offset) { idx, d in
                let kind = str(d, "kind")
                let lSpan = (d["left_span"] as? [Int] ?? []).map(String.init).joined(separator: "–")
                let rSpan = (d["right_span"] as? [Int] ?? []).map(String.init).joined(separator: "–")
                let lB = str(d, "left_bases"), rB = str(d, "right_bases")
                let effects = d["cds_effects"] as? [Object] ?? []
                HStack(alignment: .top, spacing: 8) {
                    Text("#\(idx + 1)").font(.subheadline).foregroundStyle(.secondary).frame(width: 32, alignment: .trailing)
                    Text(kind.uppercased()).font(.subheadline.bold())
                        .padding(.horizontal, 5).padding(.vertical, 1)
                        .background((kind == "substitution" ? Color.orange : Color.red).opacity(0.16), in: Capsule())
                    Text("A[\(lSpan)] → B[\(rSpan)]: \(lB.isEmpty ? "∅" : String(lB.prefix(18))) → \(rB.isEmpty ? "∅" : String(rB.prefix(18))) (\(num(d, "length_bp")) bp)")
                        .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                    Spacer()
                    if !effects.isEmpty {
                        HStack(spacing: 4) {
                            ForEach(Array(effects.prefix(3).enumerated()), id: \.offset) { _, eff in
                                let cons = str(eff, "consequence")
                                let aa = (eff["amino_acid_changes"] as? [String] ?? []).joined(separator: ",")
                                Text("\(str(eff, "cds_label")): \(cons)" + (aa.isEmpty ? "" : " (\(aa))"))
                                    .font(.subheadline.bold())
                                    .foregroundStyle(consequenceColor(cons))
                                    .padding(.horizontal, 5).padding(.vertical, 1)
                                    .background(consequenceColor(cons).opacity(0.12), in: Capsule())
                            }
                        }
                    }
                }.padding(5).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
            }
        }
    }

    private func diffBlocksList(_ shownBlocks: [Object], totalCount: Int) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(c.t("碱基对齐视图（\(shownBlocks.count) / \(totalCount) 块 · 红=A差异 · 蓝=B差异）",
                     "Aligned Base Diff (\(shownBlocks.count) / \(totalCount) blocks · Red=Ref diff · Blue=Query diff)")).font(.headline)
            ForEach(Array(shownBlocks.prefix(120).enumerated()), id: \.offset) { _, blk in
                let mLine = str(blk, "match_line")
                let hasDiff = (blk["has_difference"] as? Bool) == true
                ScrollView(.horizontal, showsIndicators: false) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("A [\(num(blk, "left_start"))–\(num(blk, "left_end"))]   vs   B [\(num(blk, "right_start"))–\(num(blk, "right_end"))]")
                            .font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                        Text(AttributedString("A  ") + styledDiffLine(str(blk, "left_seq"), matchLine: mLine, isLeft: true))
                            .font(.system(size: 12.5, design: .monospaced))
                        Text("   " + mLine).font(.system(size: 12.5, design: .monospaced)).foregroundStyle(.secondary)
                        Text(AttributedString("B  ") + styledDiffLine(str(blk, "right_seq"), matchLine: mLine, isLeft: false))
                            .font(.system(size: 12.5, design: .monospaced))
                    }
                }
                .textSelection(.enabled)
                .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                .background((hasDiff ? Color.orange.opacity(0.06) : Color.clear), in: RoundedRectangle(cornerRadius: 5))
                .overlay(RoundedRectangle(cornerRadius: 5).stroke(hasDiff ? Color.orange.opacity(0.35) : Color.secondary.opacity(0.15), lineWidth: 0.8))
            }
        }
    }

    private func diffKpi(_ title: String, _ value: String, _ tint: Color) -> some View {
        VStack(alignment: .center, spacing: 3) {
            Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary).lineLimit(1)
            Text(value).font(.system(size: 16, weight: .bold, design: .rounded)).foregroundStyle(tint).lineLimit(1).minimumScaleFactor(0.82)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .frame(minWidth: 112, minHeight: 62, maxHeight: 62, alignment: .center)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 7))
    }
}

// MARK: - 2. Cross-Project Global Workspace Search (Cmd+K)

@MainActor struct GlobalSearchView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: GlobalSearchState
    @FocusState private var searchFocused: Bool

    private let categories: [(key: String, zh: String, en: String, icon: String)] = [
        ("all", "全部", "All", "magnifyingglass"),
        ("project", "项目", "Projects", "folder"),
        ("sequence", "序列", "Sequences", "waveform.path"),
        ("primer_pair", "引物对", "Primers", "arrow.left.arrow.right"),
        ("report", "报告", "Reports", "doc.text"),
        ("evidence_run", "实验归档", "Evidence", "chart.xyaxis.line"),
    ]

    private func runSearch(_ request: WorkspaceSearchRequest) async {
        guard !Task.isCancelled else { return }
        let previous = s.completed
        s.reset()
        guard !request.text.isEmpty else { return }
        guard request.text.unicodeScalars.count <= 200 else {
            s.problem = c.t("检索词请限制在 200 个字符内。", "Use up to 200 characters for a search.")
            return
        }
        s.loading = true
        do {
            if previous?.text != request.text { try await Task.sleep(for: .milliseconds(240)) }
            try await s.perform(request) { try await c.api($0) }
        } catch {
            guard !Task.isCancelled else { return }
            s.problem = error.localizedDescription
        }
        if !Task.isCancelled { s.loading = false }
    }

    private func openResult(_ item: Object) {
        let kind = str(item, "entity_type")
        let itemID = str(item, "id")
        let projID = str(item, "project_id")
        nav.showGlobalSearch = false

        c.work(c.t("跳转到检索项", "Jump to search hit")) {
            if !projID.isEmpty && projID != c.pid {
                if let existing = nav.projects.first(where: { str($0, "id") == projID }) {
                    try await c.selectProject(existing)
                } else {
                    let loaded = try await c.api("/projects/" + projID)
                    try await c.selectProject(loaded)
                }
            }
            switch kind {
            case "project":
                break
            case "sequence":
                try await c.selectSequence(["id": itemID])
            case "primer_pair":
                c.studioState.tab = .library
                c.showDesignStudio = true
                c.studioState.savedPairs = items(try await c.api("/projects/" + c.pid + "/primer-pairs?limit=200"))
            case "report":
                c.design.activeReport = itemID
            case "evidence_run":
                c.meas.showMeasurements = true
                try await c.openEvidence(["id": itemID])
            default:
                break
            }
        }
    }

    private func iconFor(_ entityType: String) -> String {
        categories.first { $0.key == entityType }?.icon ?? "doc"
    }

    private func badgeColor(_ entityType: String) -> Color {
        switch entityType {
        case "project": return .indigo
        case "sequence": return .blue
        case "primer_pair": return .teal
        case "report": return .orange
        case "evidence_run": return .purple
        default: return .secondary
        }
    }

    var body: some View {
        let request = s.request(projectID: c.pid)
        let current = s.completed == request
        let filtered = current ? s.results : []

        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(c.t("跨项目全局检索", "Cross-Project Global Search"), systemImage: "magnifyingglass")
                    .font(.title2.bold())
                Spacer()
                Button(c.t("关闭", "Close")) { nav.showGlobalSearch = false }.keyboardShortcut(.cancelAction)
            }
            InlineErrorBanner(c: c)
            Text(c.t(
                "统一检索本地所有项目、DNA/mRNA 序列与特征注释、已保存引物对与寡核苷酸序列、冻结报告及 Sanger/qPCR 实验归档。",
                "Search across all local projects, DNA/mRNA sequences & feature annotations, saved primer pairs & oligo sequences, frozen reports, and Sanger/qPCR evidence archives."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 8) {
                TextField(c.t("输入项目名、基因/特征名、引物序列、报告或实验标签…", "Search projects, genes/features, primer oligos, reports, or evidence labels…"), text: $s.query)
                    .textFieldStyle(.roundedBorder)
                    .focused($searchFocused)
                    .onSubmit { s.revision += 1 }
                if !s.query.isEmpty {
                    Button { s.query = ""; searchFocused = true } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(c.t("清除检索词", "Clear search"))
                }
                Button(c.t("搜索", "Search")) {
                    s.revision += 1
                }.buttonStyle(.borderedProminent).disabled(request.text.isEmpty || s.loading)
            }

            HStack(spacing: 12) {
                Toggle(c.t("仅当前项目", "Current Project Only"), isOn: $s.currentProjectOnly).font(.callout).disabled(c.pid.isEmpty)
                Toggle(c.t("包含已归档项目", "Include Archived"), isOn: $s.includeArchived).font(.callout)
                Spacer()
                if s.loading {
                    ProgressView().controlSize(.small)
                } else if current {
                    Text(c.t("显示 \(filtered.count) 条 · 每类最多 100 条", "Showing \(filtered.count) · Up to 100 per category"))
                        .font(.callout.bold()).foregroundStyle(.secondary)
                }
            }

            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(categories, id: \.key) { cat in
                        let cnt = cat.key == "all" ? s.total : num(s.counts, cat.key)
                        let active = s.filterType == cat.key
                        Button {
                            s.filterType = cat.key
                        } label: {
                            Label(c.t(cat.zh, cat.en) + (current ? " (\(cnt))" : ""), systemImage: cat.icon)
                                .font(.callout)
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(active ? DesignTokens.brandTealSelection : DesignTokens.toolbarPillBackground, in: Capsule())
                                .overlay(Capsule().stroke(active ? DesignTokens.brandTealBorder : Color.clear, lineWidth: 0.7))
                        }.buttonStyle(.plain)
                    }
                }
            }

            Divider()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    if !s.problem.isEmpty {
                        Text(verbatim: s.problem).foregroundStyle(DesignTokens.statusError).textSelection(.enabled)
                    } else if filtered.isEmpty && !s.loading {
                        Text(!current
                             ? c.t("输入关键词即可检索本机工作区。", "Start typing to search the local workspace.")
                             : c.t("当前筛选分类下无匹配结果。", "No matches in the selected category."))
                            .font(.callout).foregroundStyle(.secondary).padding(.vertical, 12)
                    }
                    ForEach(Array(filtered.enumerated()), id: \.offset) { _, item in
                        let kind = str(item, "entity_type")
                        Button {
                            openResult(item)
                        } label: {
                            HStack(spacing: 10) {
                                Image(systemName: iconFor(kind))
                                    .foregroundStyle(badgeColor(kind))
                                    .frame(width: 22)
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Text(str(item, "title")).font(.headline).foregroundStyle(.primary)
                                        Text(kind).font(.subheadline.bold())
                                            .padding(.horizontal, 5).padding(.vertical, 1)
                                            .background(badgeColor(kind).opacity(0.16), in: Capsule())
                                            .foregroundStyle(badgeColor(kind))
                                        if !str(item, "project_name").isEmpty && kind != "project" {
                                            Text(str(item, "project_name")).font(.subheadline).foregroundStyle(.secondary)
                                        }
                                    }
                                    Text(str(item, "subtitle")).font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer()
                                Text(str(item, "matched_in")).font(.subheadline).foregroundStyle(.secondary)
                                Image(systemName: "arrow.right.circle").foregroundStyle(.secondary)
                            }
                            .padding(8)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                        .buttonStyle(.plain).disabled(c.busy)
                    }
                }
            }.id(request)
        }
        .padding(14)
        .frame(minWidth: 720, idealWidth: 820, minHeight: 500, idealHeight: 560, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .onAppear { searchFocused = true }
        .task(id: request) { await runSearch(request) }
        .clipped()
    }
}
