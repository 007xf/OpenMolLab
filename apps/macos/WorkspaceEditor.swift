import AppKit
import SwiftUI

// MARK: - Center column

@MainActor struct WorkspaceEditor: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState

    private var isCircular: Bool { str(nav.sequence, "topology") == "circular" }

    var body: some View {
        VStack(spacing: 0) {
            if nav.sid.isEmpty {
                WorkspaceStartPage(c: c, nav: nav)
            } else {
                EditorHeader(c: c, nav: nav, ed: ed)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 9)
                if ed.findVisible {
                    SequenceFindBar(c: c, nav: nav, ed: ed, v: c.viewerState)
                        .padding(.horizontal, 16)
                        .padding(.bottom, 8)
                }
                Divider()
                SelectionBar(c: c, nav: nav, ed: ed, v: c.viewerState)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 7)
                Divider()
                content
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(DesignTokens.canvasBackground)
        .onAppear(perform: installKeyMonitor)
        .onDisappear(perform: removeKeyMonitor)
        // The map is absent in the dsDNA and text modes, so the editor drives both of these.
        .onChange(of: ed.showMapRestriction) { _, enabled in
            if enabled {
                c.scanUniqueCutters()
            } else if c.viewerState.selectedSite != nil {
                c.viewerState.clearMapFocus()
            }
        }
        .onChange(of: [ed.start, ed.end], initial: true) { _, _ in
            SequenceMapActions(c).clearStaleSiteFocus()
        }
        .onChange(of: nav.sid) { _, _ in
            c.viewerState.clearMapFocus()
        }
    }

    /// Owned here rather than by the map, so the keys keep working when the view mode changes or hides the map.
    private func installKeyMonitor() {
        removeKeyMonitor()
        c.viewerState.keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            guard event.modifierFlags.intersection([.command, .option, .control, .shift]).isEmpty,
                  !(NSApp.keyWindow?.firstResponder is NSTextView),
                  !c.sid.isEmpty, !c.hasBlockingSheetOpen else { return event }
            return SequenceMapActions(c).handleKey(event.keyCode) ? nil : event
        }
    }

    private func removeKeyMonitor() {
        guard let monitor = c.viewerState.keyMonitor else { return }
        NSEvent.removeMonitor(monitor)
        c.viewerState.keyMonitor = nil
    }

    @ViewBuilder
    private var content: some View {
        switch ed.sequenceViewMode {
        case "map":
            map
        case "dsdna":
            strands(showsRuler: true)
        case "plain":
            PlainSequenceView(c: c, ed: ed)
        default:
            VSplitView {
                map
                    .frame(minHeight: isCircular ? 215 : 240, idealHeight: isCircular ? 440 : 330, maxHeight: .infinity)
                // A linear map is already an end-to-end overview, so the ruler would only repeat it.
                strands(showsRuler: isCircular)
                    .frame(minHeight: isCircular ? 160 : 120, idealHeight: 260, maxHeight: .infinity)
            }
        }
    }

    private var map: some View {
        InteractiveSequenceMap(c: c, nav: nav, ed: ed, d: d, v: c.viewerState)
    }

    private func strands(showsRuler: Bool) -> some View {
        VStack(spacing: 0) {
            if showsRuler {
                OverviewRuler(c: c, nav: nav, ed: ed, d: d, v: c.viewerState)
                Divider()
            }
            DoubleStrandSequenceView(c: c, nav: nav, ed: ed, v: c.viewerState)
        }
        .background(DesignTokens.canvasBackground)
    }
}

// MARK: - Header: name once, view mode, sequence actions

@MainActor private struct EditorHeader: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState

    private enum Density { case full, compact, minimal }

    private var facts: [String] {
        var parts = [
            str(nav.sequence, "topology") == "circular" ? c.t("环状", "Circular") : c.t("线性", "Linear"),
            "\(SequenceFormatting.formattedLength(num(nav.sequence, "length"))) \(nav.baseUnit)",
        ]
        if let gc = SequenceFormatting.gcPercent(of: str(nav.sequence, "sequence")) {
            parts.append(String(format: "GC %.1f%%", gc))
        }
        if nav.isMRNA { parts.append(c.t("mRNA（原件只读）", "mRNA (read-only original)")) }
        return parts
    }

    var body: some View {
        let title = SequenceTitle(str(nav.sequence, "name"))
        let facts = facts
        ViewThatFits(in: .horizontal) {
            row(title, facts, .full)
            row(title, facts, .compact)
            row(title, facts, .minimal)
        }
    }

    private func row(_ title: SequenceTitle, _ facts: [String], _ density: Density) -> some View {
        let revision = c.t("修订 \(num(nav.sequence, "revision"))", "Rev \(num(nav.sequence, "revision"))")
        let separator = c.t("，", ", ")
        var details = density == .full ? facts : facts + [revision]
        if !title.note.isEmpty { details.append(title.note) }
        let titleWidth: CGFloat = density == .full ? 210 : (density == .compact ? 130 : 90)
        return HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title.short)
                    .font(.system(size: 17, weight: .semibold))
                    .lineLimit(1)
                    .truncationMode(.tail)
                Text(details.joined(separator: separator))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
            .frame(minWidth: titleWidth, idealWidth: titleWidth, maxWidth: .infinity, alignment: .leading)
            .help(str(nav.sequence, "name") + "\n" + (facts + [revision]).joined(separator: separator))

            if density == .minimal {
                viewModePicker.pickerStyle(.menu).fixedSize()
            } else {
                viewModePicker.pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill).fixedSize()
            }
            if density == .full {
                Menu(revision) { revisionItems }
                    .fixedSize()
                    .help(c.t("切换历史修订", "Switch to another revision"))
            }
            Toggle(isOn: $ed.findVisible) { icon("text.magnifyingglass") }
                .toggleStyle(.button)
                .accessibilityLabel(c.t("序列内查找", "Find in sequence"))
                .help(c.t("序列内查找 (⌘F)", "Find in Sequence (⌘F)"))
            if density == .full {
                Button(action: edit) { icon("pencil") }
                    .accessibilityLabel(c.t("编辑序列", "Edit sequence"))
                    .help(c.t("编辑序列名称与碱基", "Edit the sequence name and bases"))
            }
            Menu {
                ForEach(SequenceExportFormat.allCases) { format in
                    Button(format.label(c.lang)) {
                        c.work(c.t("导出序列", "Export sequence")) {
                            try await c.exportSequence(id: nav.sid, format: format)
                        }
                    }
                }
            } label: {
                icon("square.and.arrow.up")
            }
            .menuIndicator(.hidden)
            .fixedSize()
            .accessibilityLabel(c.t("导出序列", "Export sequence"))
            .help(c.t("导出序列", "Export sequence"))
            Menu {
                if density != .full {
                    Menu(c.t("历史修订", "Revisions")) { revisionItems }
                    Button(c.t("编辑序列…", "Edit Sequence…"), action: edit)
                    Divider()
                }
                moreItems
            } label: {
                icon("ellipsis")
            }
            .menuIndicator(.hidden)
            .fixedSize()
            .accessibilityLabel(c.t("更多序列操作", "More sequence actions"))
            .help(c.t("血缘谱系、通用引物与修订恢复", "Lineage, Universal Primers & Restore"))
        }
    }

    /// Symbols differ in height; a fixed box keeps the buttons in one row the same size.
    private func icon(_ name: String) -> some View {
        Image(systemName: name).frame(width: 16, height: 16)
    }

    private var viewModePicker: some View {
        Picker(c.t("视图", "View"), selection: $ed.sequenceViewMode) {
            Text(c.t("分屏", "Split")).tag("split")
            Text(c.t("图谱", "Map")).tag("map")
            Text(c.t("双链", "dsDNA")).tag("dsdna")
            Text(c.t("文本", "Text")).tag("plain")
        }
        .labelsHidden()
    }

    private func edit() {
        nav.editName = str(nav.sequence, "name")
        nav.editDNA = str(nav.sequence, "sequence")
        c.openSheet(.edit)
    }

    private var revisionItems: some View {
        ForEach(Array(nav.revisions.enumerated()), id: \.offset) { _, row in
            Button(c.t("修订 \(num(row, "revision"))", "Rev \(num(row, "revision"))")) {
                c.work(c.t("读取修订", "Load revision")) {
                    try await c.selectSequence(nav.sequence, rev: num(row, "revision"))
                }
            }
        }
    }

    @ViewBuilder
    private var moreItems: some View {
        Button(c.t("血缘谱系…", "Construct Lineage…")) {
            c.work(c.t("读取构建血缘谱系", "Load construct lineage")) {
                try await c.loadSequenceLineage()
                c.openSheet(.lineage)
            }
        }
        Button(c.t("通用测序引物匹配…", "Universal Primers…")) {
            c.work(c.t("匹配通用测序引物", "Match universal primers")) {
                try await c.runUniversalPrimerMatch(c.universalPrimerState)
                c.openSheet(.universalPrimers)
            }
        }.disabled(nav.isMRNA)
        Divider()
        Button(c.t("恢复为当前修订副本", "Restore This Revision")) {
            c.work(c.t("恢复旧修订", "Restore revision")) { try await c.restore() }
        }
    }
}

// MARK: - Selection bar: one place for the 0-based half-open range and what to do with it

@MainActor private struct SelectionBar: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState

    private var length: Int { num(nav.sequence, "length") }
    private var start: Int { min(max(0, Int(ed.start) ?? 0), length) }
    private var end: Int { min(max(0, Int(ed.end) ?? length), length) }
    private var hasSubSelection: Bool { start != end && !(start == 0 && end == length) }

    private var summary: String {
        if ed.metricsRange == "\(ed.start)-\(ed.end)", !ed.metrics.isEmpty { return ed.metrics }
        let span = end >= start ? end - start : length - start + end
        return "\(SequenceFormatting.formattedLength(span)) \(nav.baseUnit)"
    }

    private func inspect() {
        c.work(c.t("读取区间", "Inspect range")) { try await c.inspect() }
    }

    private func readingOption(_ path: ReferenceWritableKeyPath<SequenceEditorState, Bool>) -> Binding<Bool> {
        Binding(get: { ed[keyPath: path] }, set: { ed[keyPath: path] = $0; c.inspectRangeQuietly() })
    }

    private func copySelection() {
        let bases = Array(str(nav.sequence, "sequence").utf8)
        guard start != end, max(start, end) <= bases.count else { return }
        let picked = end > start ? bases[start..<end] : bases[start...] + bases[..<end]
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(String(decoding: picked, as: UTF8.self), forType: .string)
        c.status = c.t("已复制选区序列（\(picked.count) bp）", "Copied selected DNA (\(picked.count) bp)")
    }

    private func reset() {
        ed.start = "0"
        ed.end = String(length)
        v.clearMapFocus()
        c.inspectRangeQuietly()
    }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            row(compact: false)
            row(compact: true)
            row(compact: true, labelled: false)
        }
    }

    private func row(compact: Bool, labelled: Bool = true) -> some View {
        HStack(spacing: 8) {
            if labelled {
                Text(c.t("选区", "Range")).foregroundStyle(.secondary).fixedSize()
            }
            coordinateField(c.t("起点", "Start"), text: $ed.start)
            Text("–").foregroundStyle(.secondary)
            coordinateField(c.t("终点", "End"), text: $ed.end)
            Menu(c.t("查看", "Inspect")) {
                Toggle(c.t("读反链", "Read reverse strand"), isOn: readingOption(\.reverse))
                Toggle(c.t("附带翻译", "Include translation"), isOn: readingOption(\.translate))
            } primaryAction: {
                inspect()
            }
            .fixedSize()
            .help(c.t("读取区间的长度、GC 与模糊碱基；箭头里可改读反链或附带翻译",
                      "Read length, GC and ambiguous bases; the arrow adds the reverse strand or a translation"))
            Text(summary)
                .foregroundStyle(.secondary)
                .monospacedDigit()
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(minWidth: 40, idealWidth: compact ? 40 : 150, maxWidth: .infinity, alignment: .leading)
                .help(summary)
            if compact {
                Menu(c.t("操作", "Actions")) { actionButtons }
                    .fixedSize()
                    .disabled(!hasSubSelection)
            } else {
                HStack(spacing: 6) { actionButtons }
                    .fixedSize()
                    .disabled(!hasSubSelection)
            }
        }
    }

    private func coordinateField(_ label: String, text: Binding<String>) -> some View {
        TextField(label, text: text)
            .textFieldStyle(.roundedBorder)
            .labelsHidden()
            .monospacedDigit()
            .frame(width: 62)
            .accessibilityLabel(label)
            .help(c.t("从 0 开始计数，包含起点、不含终点", "0-based, includes the start and excludes the end"))
            .onSubmit(inspect)
    }

    @ViewBuilder
    private var actionButtons: some View {
        Button(c.t("定位", "Locate")) {
            // The strand view does the scrolling, so bring it back when the map or the text fills the window.
            if ed.sequenceViewMode == "map" || ed.sequenceViewMode == "plain" { ed.sequenceViewMode = "split" }
            v.revealBase(min(start, max(0, length - 1)))
        }
        .help(c.t("切换到双链视图并跳到选区", "Show the strand view and jump to the selection"))
        Button(c.t("设为目标", "Set Target")) { SequenceMapActions(c).useSelectionAsTarget() }
            .help(c.t("把选区设为引物设计目标", "Use the selection as the primer design target"))
        Button(c.t("复制", "Copy"), action: copySelection)
            .help(c.t("复制选区的正链序列", "Copy the forward-strand bases of the selection"))
        Button(c.t("重置", "Reset"), action: reset)
            .help(c.t("恢复为全长", "Return to the full length"))
    }
}

// MARK: - Plain text of the inspected range

@MainActor private struct PlainSequenceView: View {
    @ObservedObject var c: Client
    @ObservedObject var ed: SequenceEditorState

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Toggle(c.t("反链", "Rev"), isOn: $ed.reverse)
                Toggle(c.t("翻译", "Translate"), isOn: $ed.translate)
                Spacer()
            }
            .toggleStyle(.checkbox)
            .tint(DesignTokens.brandTealButtonFill)
            .onChange(of: [ed.reverse, ed.translate]) { _, _ in c.inspectRangeQuietly() }
            .padding(.horizontal, 16)
            .padding(.vertical, 7)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(ed.display)
                        .font(.system(.body, design: .monospaced))
                    if ed.translate && !ed.metrics.isEmpty {
                        Text(ed.metrics)
                            .font(.system(.callout, design: .monospaced))
                            .foregroundStyle(DesignTokens.translationInk)
                    }
                }
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(16)
            }
        }
    }
}

// MARK: - Overview ruler

/// The whole sequence at a glance: features, selection, the picked amplicon, and the part the strand view shows.
/// Click or drag to move the strand view.
@MainActor private struct OverviewRuler: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    let v: SequenceViewerState

    private static let height: CGFloat = 48
    nonisolated private static let inset: CGFloat = 16

    nonisolated private static func x(_ base: Int, _ length: Int, _ width: CGFloat) -> CGFloat {
        inset + CGFloat(base) / CGFloat(max(1, length)) * (width - 2 * inset)
    }

    /// A range that crosses the origin becomes two spans.
    private static func spans(_ start: Int, _ end: Int, _ length: Int) -> [Range<Int>] {
        if end > start { return [start..<min(end, length)] }
        return start == end ? [] : [start..<length, 0..<end].filter { !$0.isEmpty }
    }

    var body: some View {
        let length = max(1, num(nav.sequence, "length"))
        GeometryReader { geo in
            ZStack {
                ViewportFrame(viewport: v.strandViewport, length: length)
                content(length: length)
            }
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 0).onChanged { value in
                    let usable = max(1, geo.size.width - 2 * Self.inset)
                    let base = Int((value.location.x - Self.inset) / usable * CGFloat(length))
                    move(to: min(max(0, base), length - 1))
                }
            )
        }
        .frame(height: Self.height)
        .help(c.t("全长概览：点按或拖动，移动下方双链视图", "Overview: click or drag to move the strand view below"))
        .accessibilityElement()
        .accessibilityLabel(c.t("全长概览", "Sequence overview"))
        .accessibilityValue(viewportDescription)
        .accessibilityAdjustableAction { direction in
            let step = max(v.basesPerRow, v.strandViewport.range.count)
            let base = v.strandViewport.range.lowerBound + (direction == .increment ? step : -step)
            v.revealBase(min(max(0, base), length - 1), highlight: false)
        }
    }

    private var viewportDescription: String {
        let range = v.strandViewport.range
        return c.t("正在显示 \(range.lowerBound) 到 \(range.upperBound)", "Showing \(range.lowerBound) to \(range.upperBound)")
    }

    private func move(to base: Int) {
        // Centre the visible window on the pointer, and only jump when the target row changes.
        let window = v.strandViewport.range
        let top = max(0, base - window.count / 2)
        let row = top / v.basesPerRow * v.basesPerRow
        if let pending = v.pendingJump, pending.position == row { return }
        if window.lowerBound == row { return }
        v.revealBase(row, highlight: false)
    }

    private func content(length: Int) -> some View {
        let features = SequenceMapActions(c).features
        let start = min(max(0, Int(ed.start) ?? 0), length), end = min(max(0, Int(ed.end) ?? length), length)
        let selected = start == 0 && end == length ? [] : Self.spans(start, end, length)
        let product = d.selection["product"] as? Object ?? [:]
        let amplicon = product.isEmpty ? [] : Self.spans(num(product, "start"), num(product, "end"), length)
        return Canvas { ctx, size in
            let middle: CGFloat = 17
            func x(_ base: Int) -> CGFloat { Self.x(base, length, size.width) }
            for span in selected {
                let left = x(span.lowerBound), width = max(3, x(span.upperBound) - left)
                ctx.fill(Path(CGRect(x: left, y: 2, width: width, height: 30)), with: .color(DesignTokens.brandTealSelection))
                ctx.fill(Path(CGRect(x: left, y: 30, width: width, height: 2.5)), with: .color(DesignTokens.brandTeal))
            }
            ctx.fill(Path(CGRect(x: Self.inset, y: middle - 0.75, width: size.width - 2 * Self.inset, height: 1.5)),
                     with: .color(DesignTokens.backboneInk))
            for feature in features where feature.category != .primer {
                ctx.fill(Self.arrow(from: x(feature.start), to: x(feature.end), forward: feature.strand >= 0, middle: middle),
                         with: .color(feature.color))
            }
            for span in amplicon {
                let left = x(span.lowerBound)
                ctx.fill(Path(roundedRect: CGRect(x: left, y: middle - 1.5, width: max(3, x(span.upperBound) - left), height: 3), cornerRadius: 1),
                         with: .color(DesignTokens.brandTeal))
            }
            for tick in Self.ticks(length: length, width: size.width - 2 * Self.inset) {
                let anchor: UnitPoint = tick == 0 ? .leading : (tick == length ? .trailing : .center)
                ctx.draw(Text(SequenceFormatting.formattedLength(tick)).font(.system(size: 10).monospacedDigit()).foregroundStyle(.secondary),
                         at: CGPoint(x: x(tick), y: 41), anchor: anchor)
            }
        }
    }

    private static func arrow(from x0: CGFloat, to x1: CGFloat, forward: Bool, middle: CGFloat) -> Path {
        let height: CGFloat = 7, top = forward ? middle - 9.5 : middle + 2.5
        let width = max(2, x1 - x0), head = min(5, width * 0.6)
        var p = Path()
        if forward {
            p.move(to: CGPoint(x: x0, y: top))
            p.addLine(to: CGPoint(x: x0 + width - head, y: top))
            p.addLine(to: CGPoint(x: x0 + width, y: top + height / 2))
            p.addLine(to: CGPoint(x: x0 + width - head, y: top + height))
            p.addLine(to: CGPoint(x: x0, y: top + height))
        } else {
            p.move(to: CGPoint(x: x0 + width, y: top))
            p.addLine(to: CGPoint(x: x0 + head, y: top))
            p.addLine(to: CGPoint(x: x0, y: top + height / 2))
            p.addLine(to: CGPoint(x: x0 + head, y: top + height))
            p.addLine(to: CGPoint(x: x0 + width, y: top + height))
        }
        p.closeSubpath()
        return p
    }

    /// Round 1/2/5 steps at least 70 pt apart, always ending on the true length.
    private static func ticks(length: Int, width: CGFloat) -> [Int] {
        guard width > 80 else { return [0, length] }
        let rough = Double(length) * 70 / Double(width)
        let magnitude = pow(10, floor(log10(max(1, rough))))
        let step = max(1, Int([1, 2, 5, 10].map { $0 * magnitude }.first { $0 >= rough } ?? rough))
        let clearance = Int(64 / width * CGFloat(length))
        return Array(stride(from: 0, through: max(0, length - clearance), by: step)) + [length]
    }

    /// Redrawn while the strand view scrolls; everything else on the ruler stays put.
    private struct ViewportFrame: View {
        @ObservedObject var viewport: StrandViewport
        let length: Int

        var body: some View {
            Canvas { ctx, size in
                guard !viewport.range.isEmpty else { return }
                let left = OverviewRuler.x(viewport.range.lowerBound, length, size.width)
                let right = OverviewRuler.x(min(viewport.range.upperBound, length), length, size.width)
                let box = Path(roundedRect: CGRect(x: left, y: 2, width: max(4, right - left), height: 30), cornerRadius: 4)
                ctx.fill(box, with: .color(.primary.opacity(0.08)))
                ctx.stroke(box, with: .color(.primary.opacity(0.38)), lineWidth: 1)
            }
        }
    }
}

// MARK: - Start page

@MainActor private struct WorkspaceStartPage: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    private var quickStartVectors: [Object] {
        let picked = ["pet28a", "puc19"].compactMap { id in nav.presetVectors.first { str($0, "id") == id } }
        return picked.isEmpty ? Array(nav.presetVectors.prefix(2)) : picked
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(c.t("从一条序列开始", "Start with a sequence"))
                        .font(.system(size: 26, weight: .semibold))
                    Text(c.t("支持 FASTA、GenBank、EMBL、SnapGene、GFF3 和 DNA 文本。没有项目时会自动新建一个。",
                             "Open FASTA, GenBank, EMBL, SnapGene, GFF3 or raw DNA. A project is created if you have none."))
                        .foregroundStyle(.secondary)
                }
                HStack(spacing: 10) {
                    Menu(c.t("导入序列", "Import Sequence")) { ImportMenuItems(c: c, nav: nav) }
                        .menuStyle(.button)
                        // Menus ignore custom primitive button styles.
                        .buttonStyle(.borderedProminent)
                        .tint(DesignTokens.brandTealButtonFill)
                        .fixedSize()
                    Button(c.t("新建项目", "New Project")) {
                        nav.newProjectModalName = ""
                        c.openSheet(.newProject)
                    }
                    .help(c.t("新建项目 (⌘N)", "New Project (⌘N)"))
                }
                .controlSize(.large)
                Divider()
                Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 10) {
                    if !quickStartVectors.isEmpty {
                        GridRow {
                            Text(c.t("环状质粒", "Plasmids")).foregroundStyle(.secondary)
                            HStack {
                                ForEach(Array(quickStartVectors.enumerated()), id: \.offset) { _, vector in
                                    Button(c.shortVectorLabel(vector)) {
                                        c.work(c.t("导入经典载体", "Import preset vector")) { try await c.importPresetVector(vector) }
                                    }
                                }
                            }
                        }
                    }
                    GridRow {
                        Text(c.t("线性示例", "Linear demos")).foregroundStyle(.secondary)
                        HStack {
                            ForEach(ViewerExample.allCases, id: \.self) { ViewerExampleButton(c: c, example: $0) }
                        }
                    }
                    if !nav.catalog.isEmpty {
                        GridRow {
                            Text(c.t("参考转录本", "Transcripts")).foregroundStyle(.secondary)
                            HStack {
                                ForEach(Array(nav.catalog.prefix(3).enumerated()), id: \.offset) { _, row in
                                    let name = str(row, "name")
                                    Button(name.split(separator: " ").last.map(String.init) ?? name) {
                                        c.work(c.t("导入内置参考", "Import reference")) { try await c.importCatalog(row) }
                                    }
                                    .help(name + " · " + str(row, "accession"))
                                }
                            }
                        }
                    }
                }
                Text(c.t("线性示例使用合成占位序列，仅供查看标注。", "Linear demos use synthetic placeholders for viewing annotations."))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: 430, alignment: .leading)
            .padding(24)
            .frame(maxWidth: .infinity)
        }
        .defaultScrollAnchor(.center)
        .disabled(!c.ready)
    }
}
