import AppKit
import Foundation
import SwiftUI

/// Actions shared by the map, its focus menu and the inspector lists, so every entry point behaves the same.
@MainActor struct SequenceMapActions {
    let c: Client
    let nav: NavigationState
    let ed: SequenceEditorState
    let d: PrimerDesignState
    let v: SequenceViewerState

    init(_ client: Client) {
        c = client
        nav = client.nav
        ed = client.ed
        d = client.design
        v = client.viewerState
    }

    static let featureLimit = 160

    var length: Int { max(1, num(nav.sequence, "length")) }

    /// One entry per located segment; the entry index is the id used by `MapFocus.feature`.
    var features: [MapFeatureSpan] {
        let raw = nav.sequence["features"] as? [Object] ?? []
        var out: [MapFeatureSpan] = []
        var uncategorized = 0
        for f in raw.prefix(Self.featureLimit) {
            let label = featureLabel(f)
            let type = str(f, "type")
            let category = DesignTokens.featureCategory(type: type, label: label)
            let swatch = category == .other ? FeatureSwatch.uncategorized(uncategorized) : category.swatch
            if category == .other { uncategorized += 1 }
            for part in (f["segments"] as? [Object] ?? []) {
                if part["ref"] is String { continue }
                let s = num(part, "start"), e = num(part, "end")
                guard s >= 0, e <= length, e > s else { continue }
                out.append(MapFeatureSpan(
                    id: out.count, label: label, type: type, start: s, end: e,
                    strand: (part["strand"] as? Int) ?? 1,
                    category: category, swatch: swatch
                ))
            }
        }
        return out
    }

    var uniqueSites: [MapSite] {
        ed.mapRestrictionSites.compactMap { row -> MapSite? in
            guard let pos = (row["cut_positions"] as? [Int])?.first, (0...length).contains(pos) else { return nil }
            return MapSite(enzyme: str(row, "enzyme"), pos: pos)
        }.sorted { $0.pos < $1.pos }
    }

    // MARK: Stepping

    func stepFeature(_ delta: Int) {
        let feats = features
        guard !feats.isEmpty else { return }
        let base = v.selectedFeatureIndex ?? (delta >= 0 ? -1 : 0)
        select(feats[((base + delta) % feats.count + feats.count) % feats.count])
    }

    func stepSite(_ delta: Int) {
        let sites = uniqueSites
        guard !sites.isEmpty else { return }
        let base = v.selectedSite.flatMap { sites.firstIndex(of: $0) } ?? (delta >= 0 ? -1 : 0)
        select(sites[((base + delta) % sites.count + sites.count) % sites.count])
    }

    /// Left/right step around the map in every view mode. Up/down step the inspector's vertical list while it is showing,
    /// and otherwise stay with whatever would scroll. Returns whether the key was used.
    func handleKey(_ code: UInt16) -> Bool {
        let vertical = code == 125 || code == 126
        let listVisible = nav.showRightInspector && nav.inspectorTab == .features && !v.showExpandedMap
        switch code {
        case 53:
            guard v.mapFocus != nil, !v.showExpandedMap else { return false }
            v.clearMapFocus()
            return true
        case 123, 124, 125, 126:
            if vertical {
                guard listVisible, !(NSApp.keyWindow?.firstResponder is NSTableView) else { return false }
            } else {
                guard v.mapFocus != nil else { return false }
            }
            let delta = code == 123 || code == 126 ? -1 : 1
            if v.selectedSite != nil { stepSite(delta) } else { stepFeature(delta) }
            return true
        default:
            return false
        }
    }

    // MARK: Focus

    func focus(_ feat: MapFeatureSpan) {
        v.mapFocus = .feature(feat.id)
        ed.start = String(feat.start)
        ed.end = String(feat.end)
        ed.reverse = (feat.strand == -1)
        v.revealBase(feat.start)
        v.hoveredInfo = c.t("已选特征 \(feat.label) (\(feat.end - feat.start) \(c.baseUnit))",
                            "Feature \(feat.label) (\(feat.end - feat.start) \(c.baseUnit))")
    }

    func select(_ feat: MapFeatureSpan) {
        focus(feat)
        c.inspectRangeQuietly()
    }

    func select(_ site: MapSite) {
        v.mapFocus = .site(site)
        let range = site.displayRange(length: length)
        ed.start = String(range.lowerBound)
        ed.end = String(range.upperBound)
        v.revealBase(range.lowerBound)
        v.hoveredInfo = c.t("单切限制酶 \(site.enzyme) @ \(site.pos) bp", "Unique cutter \(site.enzyme) @ \(site.pos) bp")
        c.inspectRangeQuietly()
    }

    func useSelectionAsTarget() {
        d.useTarget = true
        nav.inspectorTab = .primers
        nav.showRightInspector = true
        c.status = c.t("已将选区 [\(ed.start), \(ed.end)) 设为引物设计目标区",
                       "Set target region to [\(ed.start), \(ed.end)) for primer design")
    }

    // MARK: Feature shortcuts

    func designPrimers(for feat: MapFeatureSpan) {
        focus(feat)
        d.useTarget = true
        nav.inspectorTab = .primers
        c.work(c.t("以特征 \(feat.label) 设计引物", "Design primers for \(feat.label)")) {
            try await c.inspect()
            try await c.designPrimers()
        }
    }

    private func openCrispr(for feat: MapFeatureSpan) {
        focus(feat)
        c.studioState.tab = .crispr
        c.showDesignStudio = true
    }

    private func openMutagenesis(for feat: MapFeatureSpan) {
        focus(feat)
        c.studioState.tab = .cloning
        c.studioState.cloningKind = "mutagenesis"
        c.studioState.mutStart = String(feat.start)
        c.studioState.mutEnd = String(min(feat.start + 3, feat.end))
        if feat.type == "CDS" {
            c.studioState.mutCdsStart = String(feat.start)
            c.studioState.mutCdsEnd = String(feat.end)
        }
        c.showDesignStudio = true
    }

    private func addToCloning(_ feat: MapFeatureSpan) {
        let chars = Array(str(nav.sequence, "sequence").uppercased())
        guard feat.start >= 0, feat.end <= chars.count, feat.end > feat.start else { return }
        let rawSlice = feat.strand < 0 ? reverseComplement(String(chars[feat.start..<feat.end])) : String(chars[feat.start..<feat.end])
        c.studioState.cloneParts.append((name: feat.label, sequenceID: nil, rawSeq: rawSlice))
        c.studioState.tab = .cloning
        c.studioState.cloningKind = "gibson"
        c.showDesignStudio = true
        c.status = c.t("已将特征 \(feat.label) (\(rawSlice.count) bp) 加入克隆部件", "Added feature \(feat.label) (\(rawSlice.count) bp) to cloning assembly")
    }

    private func openProtein(for feat: MapFeatureSpan) {
        let chars = Array(str(nav.sequence, "sequence").uppercased())
        guard feat.start >= 0, feat.end <= chars.count, feat.end > feat.start else { return }
        let aa = translateSlice(Array(chars[feat.start..<feat.end]), reverseStrand: feat.strand < 0)
        c.studioState.proteinInput = aa
        c.studioState.tab = .orfDigest
        c.showDesignStudio = true
    }

    private func assignEnzyme(_ enzyme: String, asFivePrime: Bool) {
        c.studioState.tab = .cloning
        c.studioState.cloningKind = "restriction"
        c.studioState.rcVectorID = c.sid
        c.studioState.rcVectorName = str(nav.sequence, "name")
        c.studioState.rcVectorRaw = ""
        if asFivePrime { c.studioState.rcEnzyme5 = enzyme } else { c.studioState.rcEnzyme3 = enzyme }
        c.showDesignStudio = true
    }

    private func addToVirtualDigest(_ enzyme: String) {
        let existing = c.studioState.restDigestInput.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        if !existing.contains(enzyme) {
            c.studioState.restDigestInput = (existing + [enzyme]).joined(separator: ",")
        }
        c.studioState.tab = .orfDigest
        c.showDesignStudio = true
    }

    @ViewBuilder
    func menuItems(for feat: MapFeatureSpan) -> some View {
        Button(c.t("以此特征设计 PCR 引物", "Design PCR Primers for Feature")) { designPrimers(for: feat) }
        Button(c.t("设计 CRISPR gRNA", "Design CRISPR gRNAs")) { openCrispr(for: feat) }
        Button(c.t("以此位点定点突变", "Site-Directed Mutagenesis")) { openMutagenesis(for: feat) }
        Button(c.t("加入 Gibson / Golden Gate 克隆部件", "Add to Cloning Assembly")) { addToCloning(feat) }
        if !c.isMRNA {
            Button(c.t("蛋白理化性质 & SDS-PAGE", "Protein Biophysics & SDS-PAGE")) { openProtein(for: feat) }
        }
        Divider()
        Button(c.t("编辑序列特征…", "Edit Sequence Features…")) {
            c.featureEditorState.load(from: nav.sequence)
            nav.showFeatureEditor = true
        }.disabled(c.isMRNA)
    }

    @ViewBuilder
    func menuItems(for site: MapSite) -> some View {
        Button(c.t("设为双酶切克隆 5′ 酶", "Set as 5′ Restriction Cloning Enzyme")) { assignEnzyme(site.enzyme, asFivePrime: true) }
        Button(c.t("设为双酶切克隆 3′ 酶", "Set as 3′ Restriction Cloning Enzyme")) { assignEnzyme(site.enzyme, asFivePrime: false) }
        Button(c.t("加入虚拟酶切电泳", "Add to Virtual Digest Gel")) { addToVirtualDigest(site.enzyme) }
    }
}

@MainActor struct InteractiveSequenceMap: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var v: SequenceViewerState

    private var actions: SequenceMapActions { SequenceMapActions(c) }
    private var seqLength: Int { actions.length }
    private var isCircular: Bool { str(nav.sequence, "topology") == "circular" }
    private var parsedFeatures: [MapFeatureSpan] { actions.features }
    private var sortedUniqueSites: [MapSite] { actions.uniqueSites }

    private func estimatedVisualWidth(_ text: String, asciiCharW: CGFloat) -> CGFloat {
        var total: CGFloat = 0
        for scalar in text.unicodeScalars {
            total += scalar.isASCII ? asciiCharW : (asciiCharW * 1.72)
        }
        return total
    }

    private func truncateVisual(_ text: String, maxWidth: CGFloat, asciiCharW: CGFloat) -> String {
        if estimatedVisualWidth(text, asciiCharW: asciiCharW) <= maxWidth { return text }
        let ellW = asciiCharW * 1.15
        let budget = max(asciiCharW * 2.5, maxWidth - ellW)
        var acc: CGFloat = 0
        var out = ""
        for ch in text {
            let cw = estimatedVisualWidth(String(ch), asciiCharW: asciiCharW)
            if acc + cw > budget { break }
            out.append(ch)
            acc += cw
        }
        return (out.isEmpty ? String(text.prefix(2)) : out) + "…"
    }

    private var activeSite: MapSite? {
        ed.showMapRestriction ? v.selectedSite : nil
    }

    private var selStart: Int { min(max(0, Int(ed.start) ?? 0), seqLength) }
    private var selEnd: Int { min(max(0, Int(ed.end) ?? seqLength), seqLength) }
    private var isPartialSelection: Bool {
        selStart != selEnd && !(selStart == 0 && selEnd == seqLength)
    }

    // MARK: Export

    private func exportFeatureItems() -> [ExportFeatureItem] {
        parsedFeatures.map { f in
            ExportFeatureItem(label: f.label, type: f.type, start: f.start, end: f.end, strand: f.strand,
                              hexColor: f.swatch.exportFill, inkHex: f.swatch.exportInk)
        }
    }

    private var exportBaseName: String {
        let name = str(nav.sequence, "name").replacingOccurrences(of: "/", with: "_")
        return name.isEmpty ? "plasmid-map" : name
    }

    private func exportMapSVG() {
        let name = str(nav.sequence, "name")
        let sites = ed.showMapRestriction ? sortedUniqueSites.map { (enzyme: $0.enzyme, pos: $0.pos) } : []
        let svg = isCircular
            ? VectorExporter.circularMapSVG(name: name, length: seqLength, features: exportFeatureItems(), restrictionSites: sites, selection: d.selection, hairpins: ed.templateStructureRegions, searchMatches: ed.findMatches)
            : VectorExporter.linearMapSVG(name: name, length: seqLength, features: exportFeatureItems(), restrictionSites: sites, selection: d.selection, hairpins: ed.templateStructureRegions, searchMatches: ed.findMatches)
        do { try c.saveTextToDisk(svg, suggested: "\(exportBaseName)-map.svg") }
        catch { c.status = error.localizedDescription }
    }

    private func exportMapPDF() {
        let name = str(nav.sequence, "name")
        let pdfView = VStack(alignment: .leading, spacing: 8) {
            Text("\(name) — \(seqLength) \(c.baseUnit) (\(str(nav.sequence, "topology")))")
                .font(.system(size: 14, weight: .bold)).foregroundStyle(.black)
            if isCircular {
                circularCanvas(width: 640, height: 420, showsName: true)
            } else {
                let pad: CGFloat = 24
                let plan = layoutLinearMap(pad: pad, usable: 860 - 2 * pad, canvasW: 860, height: 228)
                linearCanvas(canvasW: 860, height: 228, plan: plan, pad: pad)
            }
        }
        .padding(18)
        .background(Color.white)
        .environment(\.colorScheme, .light)

        let w: CGFloat = isCircular ? 680 : 900
        let h: CGFloat = isCircular ? 480 : 270
        guard let pdf = VectorExporter.renderVectorPDF(pdfView, width: w, height: h) else {
            c.status = c.t("生成矢量 PDF 失败。", "Failed to render vector PDF.")
            return
        }
        do { try c.saveDataToDisk(pdf, suggested: "\(exportBaseName)-map.pdf") }
        catch { c.status = error.localizedDescription }
    }

    // MARK: Stepping and keyboard

    private func selectFeature(at index: Int) {
        let feats = parsedFeatures
        guard !feats.isEmpty else { return }
        actions.select(feats[((index % feats.count) + feats.count) % feats.count])
    }

    private func stepSelectedFeature(delta: Int) { actions.stepFeature(delta) }
    private func stepSelectedSite(delta: Int) { actions.stepSite(delta) }

    // MARK: Chrome around the canvas

    /// Only the categories present in this sequence, each with its own glyph. Uncategorized
    /// features have no shared colour to explain; the map labels each of them.
    private func legendRow(expanded: Bool) -> some View {
        let present = Set(parsedFeatures.map(\.category)).subtracting([.other]).sorted { $0.rawValue < $1.rawValue }
        return HStack(spacing: 12) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 14) {
                    ForEach(present) { category in
                        HStack(spacing: 5) {
                            FeatureGlyph(category: category)
                            Text(category.title(c.lang)).font(.subheadline).foregroundStyle(.secondary).fixedSize()
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
            Toggle(c.t("单切酶", "Unique cutters"), isOn: $ed.showMapRestriction)
                .toggleStyle(.checkbox)
                .tint(DesignTokens.brandTealButtonFill)
                .fixedSize()
                .help(c.t("标出只切一次的限制酶", "Mark enzymes that cut this sequence once"))
            Menu {
                Button(c.t("导出高清矢量 SVG…", "Export Vector SVG…")) { exportMapSVG() }
                Button(c.t("导出论文级 PDF…", "Export Vector PDF…")) { exportMapPDF() }
            } label: {
                if expanded {
                    Text(c.t("导出图谱", "Export Map"))
                } else {
                    Image(systemName: "square.and.arrow.up")
                }
            }
            .menuStyle(.button)
            .buttonStyle(.borderless)
            .menuIndicator(expanded ? .visible : .hidden)
            .fixedSize()
            .disabled(c.sid.isEmpty)
            .accessibilityLabel(c.t("导出矢量图谱", "Export vector map"))
            .help(c.t("导出矢量图谱 (SVG / PDF)", "Export Vector Map (SVG / PDF)"))
        }
        .frame(height: 22)
    }

    @ViewBuilder
    private var focusSummary: some View {
        let feats = parsedFeatures
        if let site = activeSite {
            Menu { actions.menuItems(for: site) } label: {
                Text("\(Image(systemName: "scissors")) \(site.enzyme)  \(SequenceFormatting.formattedLength(site.pos))").fontWeight(.medium)
            }
            .menuStyle(.button).buttonStyle(.borderless)
            .fixedSize()
            .help(c.t("对这个位点继续操作", "Actions for this site"))
        } else if let index = v.selectedFeatureIndex, feats.indices.contains(index) {
            let feat = feats[index]
            HStack(spacing: 6) {
                Text("\(index + 1)/\(feats.count)").monospacedDigit().foregroundStyle(.secondary).fixedSize()
                FeatureGlyph(feat)
                Menu { actions.menuItems(for: feat) } label: {
                    Text(feat.label).fontWeight(.medium).lineLimit(1).truncationMode(.tail)
                }
                .menuStyle(.button).buttonStyle(.borderless)
                .help(c.t("对“\(feat.label)”继续操作", "Actions for “\(feat.label)”"))
            }
        } else {
            Text(v.hoveredInfo.isEmpty ? c.t("\(feats.count) 条特征", "\(feats.count) features") : v.hoveredInfo)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .help(c.t("点元件聚焦，拖动框选区间，双指缩放", "Click a feature to focus, drag to select a range, pinch to zoom"))
        }
    }

    private var mapBar: some View {
        ViewThatFits(in: .horizontal) {
            mapBarRow(compact: false)
            mapBarRow(compact: true)
        }
    }

    private func mapBarRow(compact: Bool) -> some View {
        let sites = activeSite != nil
        let previous = sites ? c.t("上一个位点 (←)", "Previous site (←)") : c.t("上一个特征 (←)", "Previous feature (←)")
        let next = sites ? c.t("下一个位点 (→)", "Next site (→)") : c.t("下一个特征 (→)", "Next feature (→)")
        let move = sites ? stepSelectedSite(delta:) : stepSelectedFeature(delta:)
        return HStack(spacing: 8) {
            ControlGroup {
                Button { move(-1) } label: { Image(systemName: "chevron.left") }
                    .accessibilityLabel(previous).help(previous)
                Button { move(1) } label: { Image(systemName: "chevron.right") }
                    .accessibilityLabel(next).help(next)
            }
            .fixedSize()
            .disabled(sites ? sortedUniqueSites.isEmpty : parsedFeatures.isEmpty)
            focusSummary
                .frame(minWidth: 80, idealWidth: compact ? 80 : 170, maxWidth: .infinity, alignment: .leading)
            MapZoomControlsView(c: c, v: v, pan: v.mapPan, isCircular: isCircular, showsSlider: !compact)
            Button {
                v.showExpandedMap = true
            } label: {
                Image(systemName: "arrow.up.left.and.arrow.down.right")
            }
            .disabled(c.sid.isEmpty)
            .accessibilityLabel(c.t("大图窗口", "Enlarged map"))
            .help(c.t("大图窗口查看细节", "Open Enlarged Map View"))
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            legendRow(expanded: false)
                .padding(.horizontal, 16)
                .padding(.top, 7)
            Group {
                if isCircular {
                    circularMap(expanded: false)
                } else {
                    linearMap
                }
            }
            .frame(minHeight: isCircular ? 150 : 175, maxHeight: .infinity)
            .clipped()
            if !ed.templateStructureRegions.isEmpty {
                hairpinBanner
                    .padding(.horizontal, 16)
                    .padding(.bottom, 6)
            }
            mapBar
                .padding(.horizontal, 16)
                .padding(.bottom, 7)
        }
        .background(DesignTokens.canvasBackground)
        .onChange(of: ed.showMapRestriction) { _, enabled in
            if !enabled, v.selectedSite != nil { v.clearMapFocus() }
            if enabled && ed.mapRestrictionSites.isEmpty && !c.sid.isEmpty {
                c.work(c.t("扫描单切限制酶", "Scan unique cutters")) { try await c.loadUniqueCuttersForMap() }
            }
        }
        .onChange(of: [ed.start, ed.end], initial: true) { _, _ in
            guard let site = v.selectedSite else { return }
            let range = site.displayRange(length: seqLength)
            if selStart != range.lowerBound || selEnd != range.upperBound {
                v.clearMapFocus()
            }
        }
        .onChange(of: nav.sid) { _, _ in
            v.clearMapFocus()
            v.resetPan()
        }
        .sheet(isPresented: $v.showExpandedMap) {
            expandedMapSheet
        }
    }

    private var expandedMapSheet: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(str(nav.sequence, "name")).font(.title2.bold()).lineLimit(1).truncationMode(.tail)
                    Text("\(seqLength) \(c.baseUnit) · \(isCircular ? c.t("环状", "Circular") : c.t("线性", "Linear"))" + (v.hoveredInfo.isEmpty ? "" : " · \(v.hoveredInfo)"))
                        .font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
                }
                .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
                MapZoomControlsView(c: c, v: v, pan: v.mapPan, isCircular: isCircular, showsSlider: true)
                SheetCloseButton(c.t("关闭", "Close")) { v.showExpandedMap = false }
            }
            legendRow(expanded: true)
            Group {
                if isCircular {
                    circularMap(expanded: true)
                } else {
                    linearMap
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(DesignTokens.canvasBackground, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
            .clipped()
            if !parsedFeatures.isEmpty { featuresRibbon }
            if ed.showMapRestriction && !sortedUniqueSites.isEmpty { uniqueCuttersRibbon }
        }
        .padding(14)
        .frame(minWidth: 760, idealWidth: 920, minHeight: 560, idealHeight: 680, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .sheetControls()
    }

    private var hairpinBanner: some View {
        HStack(spacing: 8) {
            Label(
                c.t("已标出模板高稳定发夹区：\(ed.templateStructureRegions.count) 处",
                    "Highlighted template hairpin regions: \(ed.templateStructureRegions.count)"),
                systemImage: "waveform.path.ecg"
            ).font(.subheadline).foregroundStyle(DesignTokens.statusWarn)
            Spacer()
            Button(c.t("清除高亮", "Clear")) { ed.templateStructureRegions = [] }
        }
    }

    // MARK: Pill ribbons (enlarged map only; the main window lists the same items in the inspector)

    private func ribbonNavigation(sites: Bool, index: Int?, count: Int) -> some View {
        let previous = sites ? c.t("上一个位点 (←)", "Previous site (←)") : c.t("上一个特征 (←)", "Previous feature (←)")
        let next = sites ? c.t("下一个位点 (→)", "Next site (→)") : c.t("下一个特征 (→)", "Next feature (→)")
        let move = sites ? stepSelectedSite(delta:) : stepSelectedFeature(delta:)
        return HStack(spacing: 6) {
            ControlGroup {
                Button { move(-1) } label: { Image(systemName: "chevron.left") }
                    .accessibilityLabel(previous).help(previous)
                Button { move(1) } label: { Image(systemName: "chevron.right") }
                    .accessibilityLabel(next).help(next)
            }
            .fixedSize()
            Group {
                if let index, index < count {
                    Text("\(index + 1)/\(count)").monospacedDigit().fontWeight(.medium)
                } else {
                    Text(sites ? c.t("单切酶位点", "Unique cutters") : c.t("特征", "Features")).foregroundStyle(.secondary)
                }
            }
            .lineLimit(1)
            .frame(minWidth: 64, alignment: .leading)
        }
        .fixedSize()
    }

    private var featuresRibbon: some View {
        let feats = Array(parsedFeatures.prefix(80))
        return HStack(spacing: 6) {
            ribbonNavigation(sites: false, index: v.selectedFeatureIndex, count: feats.count)
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(feats) { feat in
                            let button = Button { actions.select(feat) } label: {
                                HStack(spacing: 5) {
                                    FeatureGlyph(feat)
                                    Text(feat.label)
                                    Text("\(feat.start)–\(feat.end)").monospacedDigit().foregroundStyle(.secondary)
                                }
                            }
                            .contextMenu { actions.menuItems(for: feat) }
                            .id(feat.id)
                            if v.selectedFeatureIndex == feat.id {
                                button.buttonStyle(.bordered).tint(DesignTokens.brandTeal).accessibilityAddTraits(.isSelected)
                            } else {
                                button.buttonStyle(.bordered)
                            }
                        }
                    }
                    .padding(.vertical, 1)
                }
                .onChange(of: v.selectedFeatureIndex) { _, newIdx in
                    if let newIdx {
                        withAnimation(.easeInOut(duration: 0.16)) { proxy.scrollTo(newIdx, anchor: .center) }
                    }
                }
            }
        }
    }

    private var uniqueCuttersRibbon: some View {
        let sites = sortedUniqueSites
        let index = activeSite.flatMap { sites.firstIndex(of: $0) }
        return HStack(spacing: 6) {
            ribbonNavigation(sites: true, index: index, count: sites.count)
            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    LazyHStack(spacing: 6) {
                        ForEach(sites, id: \.self) { site in
                            let button = Button(site.label) { actions.select(site) }
                                .contextMenu { actions.menuItems(for: site) }
                                .id(site)
                            if activeSite == site {
                                button.buttonStyle(.bordered).tint(DesignTokens.brandTeal).accessibilityAddTraits(.isSelected)
                            } else {
                                button.buttonStyle(.bordered)
                            }
                        }
                    }
                    .padding(.vertical, 1)
                }
                .frame(height: 28)
                .onChange(of: activeSite, initial: true) { _, site in
                    if let site { proxy.scrollTo(site, anchor: .center) }
                }
            }
        }
    }

    // MARK: Layout models

    private struct LinearArrowLayout {
        let feat: MapFeatureSpan
        let x1: CGFloat
        let x2: CGFloat
        let y: CGFloat
        let track: Int
    }

    private struct LinearCalloutLayout {
        let feat: MapFeatureSpan
        let anchorX: CGFloat
        let arrowBottomY: CGFloat
        let labelX: CGFloat
        let labelY: CGFloat
        let estW: CGFloat
        let display: String
        let isSelected: Bool
    }

    private struct LinearMapPlan {
        let arrows: [LinearArrowLayout]
        let callouts: [LinearCalloutLayout]
        let backboneY: CGFloat
        let arrowHalfH: CGFloat
        let scale: CGFloat
    }

    private struct CircularArcLayout {
        let feat: MapFeatureSpan
        let radius: CGFloat
        let startRad: Double
        let endRad: Double
        var midRad: Double { (startRad + endRad) / 2 }
    }

    private enum MapTarget {
        case feature(MapFeatureSpan)
        case site(MapSite)
    }

    private struct CircularLabel {
        let target: MapTarget
        let title: String
        let detail: String
        let color: Color
        let isSelected: Bool
        let angle: Double
        let anchorRadius: CGFloat
        let isRight: Bool
        let idealY: CGFloat
        var rect: CGRect = .zero
        var shownTitle = ""
    }

    private struct CircularPlan {
        let center: CGPoint
        let radius: CGFloat
        let outerRadius: CGFloat
        let arcWidth: CGFloat
        let fontScale: CGFloat
        let arcs: [CircularArcLayout]
        let labels: [CircularLabel]
        let showsDetail: Bool
    }

    // Coordinates are relative to the centre of the settled canvas. Move just enough
    // to reveal a new selection, without following subsequent manual pan gestures.
    private struct SiteReveal: Equatable {
        let change: Int
        let viewport: CGSize
        let label: CGRect
        let marker: CGPoint

        func offset(from current: CGSize) -> CGSize {
            let span = label.union(CGRect(origin: marker, size: .zero)).insetBy(dx: -12, dy: -12)
            func adjust(_ value: CGFloat, _ limit: CGFloat, _ low: CGFloat, _ high: CGFloat, _ middle: CGFloat) -> CGFloat {
                if high - low > limit { return -middle }
                return min(limit / 2 - high, max(-limit / 2 - low, value))
            }
            return CGSize(width: adjust(current.width, viewport.width, span.minX, span.maxX, label.midX),
                          height: adjust(current.height, viewport.height, span.minY, span.maxY, label.midY))
        }
    }

    /// Decoupled linear map layout:
    /// 1) Feature arrow tracks are assigned strictly from genomic [start, end] bp coordinates,
    ///    so arrows NEVER jump vertically between tracks when zooming 1.0× ↔ 5.0×.
    /// 2) Feature labels live in a dedicated staggered callout band beneath the arrow tracks with
    ///    clean straight-vertical (or smooth curved) connectors — never flipping inside/outside arrows,
    ///    and scaling + vertically centering gracefully inside the enlarged modal window.
    private func layoutLinearMap(pad: CGFloat, usable: CGFloat, canvasW: CGFloat, height: CGFloat) -> LinearMapPlan {
        let isExpanded = height > 260.0
        let scale: CGFloat = isExpanded ? 1.32 : 1.0
        let n = Double(max(1, seqLength))
        func xFor(_ bp: Int) -> CGFloat { pad + CGFloat(Double(bp) / n) * usable }
        let sorted = parsedFeatures.sorted { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }
        let arrowPitch: CGFloat = 20.0 * scale
        let arrowHalfH: CGFloat = 7.0 * scale
        let maxArrowTracks = 4
        let bpGap = max(1, Int(Double(seqLength) * 0.004))
        var trackEndBp = Array(repeating: Int.min / 4, count: maxArrowTracks)
        var usedTracks = 1

        var trackAssign: [(feat: MapFeatureSpan, x1: CGFloat, x2: CGFloat, track: Int)] = []
        trackAssign.reserveCapacity(sorted.count)
        for feat in sorted {
            var chosen = -1
            for t in 0..<maxArrowTracks {
                if feat.start >= trackEndBp[t] + bpGap {
                    chosen = t
                    break
                }
            }
            if chosen == -1 {
                chosen = (0..<maxArrowTracks).min(by: { trackEndBp[$0] < trackEndBp[$1] }) ?? 0
            }
            trackEndBp[chosen] = max(trackEndBp[chosen], feat.end)
            usedTracks = max(usedTracks, chosen + 1)
            let x1 = xFor(feat.start)
            let x2 = max(x1 + 5.0 * scale, xFor(feat.end))
            trackAssign.append((feat, x1, x2, chosen))
        }

        // Compute horizontal callout rows first so enlarged sheets can vertically balance the whole diagram.
        // Place selected feature first using interval occupancy per row so it is always visible and NEVER overlaps another label.
        let charW: CGFloat = 6.5 * scale
        let labelPitch: CGFloat = 19.0 * scale
        let maxCandidateRows = isExpanded ? 12 : 5
        var rowIntervals: [[(CGFloat, CGFloat)]] = Array(repeating: [], count: maxCandidateRows)

        struct RawAnchor {
            let feat: MapFeatureSpan
            let track: Int
            let anchorX: CGFloat
            let idealX: CGFloat
            let estW: CGFloat
            let display: String
            let isSelected: Bool
        }

        var rawAnchors: [RawAnchor] = []
        rawAnchors.reserveCapacity(trackAssign.count)
        let repeatThreshold: CGFloat = 440.0 * scale
        let repeatStride: CGFloat = 360.0 * scale
        for entry in trackAssign {
            let feat = entry.feat
            let barW = entry.x2 - entry.x1
            let display = feat.label.count > 28 ? String(feat.label.prefix(27)) + "…" : feat.label
            let estW = estimatedVisualWidth(display, asciiCharW: charW) + 14.0 * scale
            let isSel = (v.selectedFeatureIndex == feat.id)
            if barW > repeatThreshold {
                let leadOffset = min(barW * 0.25, max(estW / 2.0 + 16.0 * scale, 72.0 * scale))
                let trailMargin = max(estW / 2.0 + 12.0 * scale, 48.0 * scale)
                var ax = entry.x1 + leadOffset
                while ax <= entry.x2 - trailMargin {
                    let idealX = min(max(ax, pad + estW / 2.0), canvasW - pad - estW / 2.0)
                    rawAnchors.append(RawAnchor(feat: feat, track: entry.track, anchorX: ax, idealX: idealX, estW: estW, display: display, isSelected: isSel))
                    ax += repeatStride
                }
            } else {
                let midX = (entry.x1 + entry.x2) / 2.0
                let idealX = min(max(midX, pad + estW / 2.0), canvasW - pad - estW / 2.0)
                rawAnchors.append(RawAnchor(feat: feat, track: entry.track, anchorX: midX, idealX: idealX, estW: estW, display: display, isSelected: isSel))
            }
        }
        rawAnchors.sort { a, b in
            if a.isSelected != b.isSelected { return a.isSelected }
            return (a.idealX, a.track) < (b.idealX, b.track)
        }

        let hGap = 10.0 * scale
        var assignedCallouts: [(raw: RawAnchor, row: Int)] = []
        assignedCallouts.reserveCapacity(rawAnchors.count)
        var usedLabelRows = 1
        for raw in rawAnchors {
            let leftEdge = raw.idealX - raw.estW / 2.0
            let rightEdge = raw.idealX + raw.estW / 2.0
            var chosenRow = -1
            for r in 0..<maxCandidateRows {
                let collides = rowIntervals[r].contains { existing in
                    !(rightEdge + hGap <= existing.0 || leftEdge >= existing.1 + hGap)
                }
                if !collides {
                    chosenRow = r
                    break
                }
            }
            guard chosenRow >= 0 else { continue }
            rowIntervals[chosenRow].append((leftEdge, rightEdge))
            usedLabelRows = max(usedLabelRows, chosenRow + 1)
            assignedCallouts.append((raw, chosenRow))
        }

        // Vertically balance inside enlarged sheets instead of gluing to the top with dead space below.
        let topZone: CGFloat = ed.showMapRestriction ? (44.0 * scale) : (20.0 * scale)
        let rulerToArrow: CGFloat = 28.0 * scale
        let arrowsBlockH = CGFloat(usedTracks - 1) * arrowPitch + arrowHalfH
        let labelGap: CGFloat = 18.0 * scale
        let labelsBlockH = CGFloat(usedLabelRows - 1) * labelPitch + 12.0 * scale
        let totalDiagramH = topZone + rulerToArrow + arrowsBlockH + labelGap + labelsBlockH
        let backboneY: CGFloat = isExpanded
            ? max(topZone + 12.0, (height - totalDiagramH) * 0.42 + topZone)
            : (ed.showMapRestriction ? 46.0 : 32.0)

        let arrowTopY = backboneY + rulerToArrow
        let arrows: [LinearArrowLayout] = trackAssign.map { entry in
            LinearArrowLayout(
                feat: entry.feat,
                x1: entry.x1,
                x2: entry.x2,
                y: arrowTopY + CGFloat(entry.track) * arrowPitch,
                track: entry.track
            )
        }

        let deepestArrowBottom = arrowTopY + CGFloat(usedTracks - 1) * arrowPitch + arrowHalfH
        let labelBandTopY = deepestArrowBottom + labelGap
        let maxVisibleRows = max(1, Int(floor((height - labelBandTopY - 8.0) / labelPitch)) + 1)

        var callouts: [LinearCalloutLayout] = []
        callouts.reserveCapacity(assignedCallouts.count)
        for item in assignedCallouts {
            guard item.row < maxVisibleRows else { continue }
            let arrowY = arrowTopY + CGFloat(item.raw.track) * arrowPitch
            callouts.append(LinearCalloutLayout(
                feat: item.raw.feat,
                anchorX: item.raw.anchorX,
                arrowBottomY: arrowY + arrowHalfH,
                labelX: item.raw.idealX,
                labelY: labelBandTopY + CGFloat(item.row) * labelPitch,
                estW: item.raw.estW,
                display: item.raw.display,
                isSelected: item.raw.isSelected
            ))
        }

        return LinearMapPlan(arrows: arrows, callouts: callouts, backboneY: backboneY, arrowHalfH: arrowHalfH, scale: scale)
    }

    // MARK: Circular layout

    /// Greedy interval packing: overlapping features move outward, at most three tracks.
    private func circularTracks() -> (items: [(feat: MapFeatureSpan, start: Double, end: Double, track: Int)], maxTrack: Int) {
        let n = Double(seqLength)
        let sorted = parsedFeatures.sorted { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }
        let maxTracks = 3
        var trackEnds = Array(repeating: -1.0, count: maxTracks)
        var maxTrack = 0
        var items: [(feat: MapFeatureSpan, start: Double, end: Double, track: Int)] = []
        items.reserveCapacity(sorted.count)
        for feat in sorted {
            let start = Double(feat.start) / n * 2 * .pi
            let end = start + max(0.045, Double(feat.end - feat.start) / n * 2 * .pi)
            let free = (0..<maxTracks).first { start >= trackEnds[$0] + 0.02 }
            let track = free ?? (0..<maxTracks).min { trackEnds[$0] < trackEnds[$1] } ?? 0
            trackEnds[track] = max(trackEnds[track], end)
            maxTrack = max(maxTrack, track)
            items.append((feat, start - .pi / 2, end - .pi / 2, track))
        }
        return (items, maxTrack)
    }

    private func textWidth(_ text: String, size: CGFloat, weight: NSFont.Weight) -> CGFloat {
        ceil((text as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: size, weight: weight)]).width)
    }

    private func circularPlan(width: CGFloat, height: CGFloat, zoom: CGFloat) -> CircularPlan {
        let center = CGPoint(x: width / 2, y: height / 2)
        let fontScale = min(1.35, 1 + max(0, zoom - 1) * 0.14)
        let arcScale = min(1.6, 1 + max(0, zoom - 1) * 0.2)
        let arcWidth = 11 * arcScale, trackPitch = 15 * arcScale
        let tracks = circularTracks()
        let trackSpan = CGFloat(tracks.maxTrack) * trackPitch + arcWidth / 2 + 4
        let radius = max(40, min(height / 2 - trackSpan - 14, width * 0.225, 200 * max(1, zoom)))
        let outerRadius = radius + trackSpan
        let n = Double(seqLength)
        func angle(_ bp: Int) -> Double { Double(bp) / n * 2 * .pi - .pi / 2 }

        let arcs = tracks.items.map {
            CircularArcLayout(feat: $0.feat, radius: radius + CGFloat($0.track) * trackPitch, startRad: $0.start, endRad: $0.end)
        }

        let singleGap = 16 * fontScale, detailGap = 30 * fontScale
        let marginY = 12 * fontScale
        let usableH = max(40, height - 2 * marginY)
        let maxPerSide = max(3, min(28, Int(usableH / singleGap)))
        var sides: [Bool: [CircularLabel]] = [true: [], false: []]
        func add(_ target: MapTarget, title: String, detail: String, color: Color, selected: Bool, at a: Double, from r: CGFloat) {
            let right = cos(a) >= 0
            sides[right, default: []].append(CircularLabel(
                target: target, title: title, detail: detail, color: color, isSelected: selected,
                angle: a, anchorRadius: r, isRight: right, idealY: center.y + sin(a) * (outerRadius + 18)
            ))
        }

        // The focused site keeps its slot before the per-side cap and the angular filter apply,
        // so a neighbouring label at the same point can never replace it.
        let selectedSite = activeSite
        if let site = selectedSite {
            add(.site(site), title: site.enzyme, detail: SequenceFormatting.formattedLength(site.pos), color: DesignTokens.brandTealInk,
                selected: true, at: angle(site.pos), from: outerRadius + 2)
        }
        let selectedIndex = v.selectedFeatureIndex
        let prioritized = arcs.sorted { a, b in
            let aSel = a.feat.id == selectedIndex, bSel = b.feat.id == selectedIndex
            if aSel != bSel { return aSel }
            return (a.feat.end - a.feat.start) > (b.feat.end - b.feat.start)
        }
        for arc in prioritized where sides[cos(arc.midRad) >= 0, default: []].count < maxPerSide {
            add(.feature(arc.feat), title: arc.feat.label,
                detail: "\(SequenceFormatting.formattedLength(arc.feat.start))–\(SequenceFormatting.formattedLength(arc.feat.end))",
                color: arc.feat.color, selected: arc.feat.id == selectedIndex, at: arc.midRad, from: arc.radius + arcWidth / 2 + 2)
        }
        if ed.showMapRestriction {
            let minGap = max(0.10, 0.28 / Double(max(1, zoom)))
            var last = -10.0
            for site in sortedUniqueSites.prefix(60) where site != selectedSite {
                let a = angle(site.pos)
                if let selectedSite {
                    let gap = abs(a - angle(selectedSite.pos))
                    if min(gap, 2 * .pi - gap) < minGap { continue }
                }
                guard a - last >= minGap, sides[cos(a) >= 0, default: []].count < maxPerSide else { continue }
                add(.site(site), title: site.enzyme, detail: SequenceFormatting.formattedLength(site.pos), color: Color.secondary,
                    selected: false, at: a, from: outerRadius + 2)
                last = a
            }
        }

        let most = max(sides[true, default: []].count, sides[false, default: []].count)
        let showsDetail = CGFloat(most) * detailGap <= usableH
        let gap = showsDetail ? detailGap : singleGap
        let half = gap / 2
        let lead = min(max(width * 0.055, 20), 52 * fontScale)
        var labels: [CircularLabel] = []
        for right in [true, false] {
            let side = sides[right, default: []].sorted { $0.idealY < $1.idealY }
            let ys = GelLabelLayout.relaxVertical(side.map { Double($0.idealY) }, minY: Double(marginY + half - 6),
                                                  maxY: Double(height - marginY - half + 6), minGap: Double(gap))
            for (var label, y) in zip(side, ys) {
                let size = 12 * fontScale
                let titleText = showsDetail || label.detail.isEmpty ? label.title : {
                    if case .site = label.target { return "\(label.title) \(label.detail)" }
                    return label.title
                }()
                var x = right ? center.x + outerRadius + lead : center.x - outerRadius - lead
                let room = max(24, right ? width - x - 6 : x - 6)
                let weight: NSFont.Weight = label.isSelected ? .semibold : .medium
                let full = textWidth(titleText, size: size, weight: weight)
                let detailW = showsDetail ? textWidth(label.detail, size: 10.5 * fontScale, weight: .regular) : 0
                // The focused label moves inward rather than being shortened.
                let w = label.isSelected ? max(full, detailW) : min(max(full, detailW), room)
                if label.isSelected && w > room { x = right ? width - w - 6 : w + 6 }
                label.shownTitle = full <= w + 1 ? titleText
                    : truncateVisual(titleText, maxWidth: w, asciiCharW: full / max(1, estimatedVisualWidth(titleText, asciiCharW: 1)))
                label.rect = CGRect(x: right ? x : x - w, y: CGFloat(y) - half, width: w, height: gap)
                labels.append(label)
            }
        }
        return CircularPlan(center: center, radius: radius, outerRadius: outerRadius, arcWidth: arcWidth, fontScale: fontScale,
                            arcs: arcs, labels: labels, showsDetail: showsDetail)
    }

    /// Directional block arrow along the ring.
    private func arcArrow(center: CGPoint, from t0: Double, to t1: Double, strand: Int, radius: CGFloat, width: CGFloat) -> Path {
        func point(_ t: Double, _ r: CGFloat) -> CGPoint { CGPoint(x: center.x + cos(t) * r, y: center.y + sin(t) * r) }
        let head = min(Double(width * 1.15 / max(1, radius)), (t1 - t0) * 0.6)
        let b0 = strand < 0 ? t0 + head : t0, b1 = strand < 0 ? t1 : t1 - head
        let outer = radius + width / 2, inner = radius - width / 2, barb = width * 0.27
        let steps = max(6, min(90, Int((b1 - b0) * 36)))
        var p = Path()
        for k in 0...steps {
            let pt = point(b0 + (b1 - b0) * Double(k) / Double(steps), outer)
            if k == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
        }
        if strand >= 0 {
            p.addLine(to: point(b1, outer + barb)); p.addLine(to: point(t1, radius)); p.addLine(to: point(b1, inner - barb))
        }
        for k in 0...steps { p.addLine(to: point(b1 - (b1 - b0) * Double(k) / Double(steps), inner)) }
        if strand < 0 {
            p.addLine(to: point(b0, inner - barb)); p.addLine(to: point(t0, radius)); p.addLine(to: point(b0, outer + barb))
        }
        p.closeSubpath()
        return p
    }

    private func circularCanvas(width: CGFloat, height: CGFloat, zoom: CGFloat = 1.0, viewport: CGSize? = nil, showsName: Bool = false) -> some View {
        let plan = circularPlan(width: width, height: height, zoom: zoom)
        let center = plan.center, radius = plan.radius, fs = plan.fontScale
        let n = Double(seqLength)
        let selectedIndex = v.selectedFeatureIndex
        let reveal: SiteReveal? = {
            guard let viewport, viewport.width > 0, viewport.height > 0, zoom > 1, let site = activeSite,
                  let label = plan.labels.first(where: { $0.isSelected }) else { return nil }
            let a = Double(site.pos) / n * 2 * .pi - .pi / 2
            return SiteReveal(change: v.focusChange, viewport: viewport,
                              label: label.rect.offsetBy(dx: -center.x, dy: -center.y),
                              marker: CGPoint(x: cos(a) * radius, y: sin(a) * radius))
        }()

        return Canvas { ctx, _ in
            func rad(_ bp: Int) -> Double { Double(bp) / n * 2 * .pi - .pi / 2 }
            func point(_ t: Double, _ r: CGFloat) -> CGPoint { CGPoint(x: center.x + cos(t) * r, y: center.y + sin(t) * r) }
            func band(_ s: Int, _ e: Int, _ r: CGFloat, _ w: CGFloat, _ color: Color) {
                var p = Path()
                p.addArc(center: center, radius: r, startAngle: .radians(rad(s)), endAngle: .radians(rad(e)), clockwise: false)
                ctx.stroke(p, with: .color(color), style: StrokeStyle(lineWidth: w, lineCap: .butt))
            }

            if isPartialSelection { band(selStart, selEnd, radius, plan.arcWidth + 12, DesignTokens.brandTealSelectionStrong) }
            for m in ed.findMatches.prefix(120) {
                band(m.start, m.end, radius, plan.arcWidth + 12, DesignTokens.searchHit)
            }
            ctx.stroke(Path(ellipseIn: CGRect(x: center.x - radius, y: center.y - radius, width: 2 * radius, height: 2 * radius)),
                       with: .color(DesignTokens.backboneInk), lineWidth: 1.5)

            // Interior ticks: 4 labelled quarters, more divisions as the ring grows.
            let divisions = radius >= 420 ? 16 : 8
            let labelEvery = radius >= 300 ? 1 : 2
            for i in 0..<divisions {
                let bp = Int(Double(i) / Double(divisions) * n), a = rad(bp), major = i % labelEvery == 0
                var tick = Path()
                tick.move(to: point(a, radius - plan.arcWidth / 2 - 3))
                tick.addLine(to: point(a, radius - plan.arcWidth / 2 - (major ? 9 : 6)))
                ctx.stroke(tick, with: .color(Color.primary.opacity(0.35)), lineWidth: 1)
                if major && radius >= 78 {
                    ctx.draw(Text(SequenceFormatting.formattedLength(bp)).font(.system(size: 10 * fs).monospacedDigit()).foregroundColor(.secondary),
                             at: point(a, radius - plan.arcWidth / 2 - 22 * fs))
                }
            }

            for reg in ed.templateStructureRegions {
                let s = num(reg, "start"), e = num(reg, "end")
                if e > s { band(s, e, radius - plan.arcWidth / 2 - 5, 3.5, DesignTokens.statusWarn) }
            }

            if ed.showMapRestriction {
                for site in sortedUniqueSites.prefix(60) where site != activeSite {
                    var tick = Path()
                    tick.move(to: point(rad(site.pos), radius - 3))
                    tick.addLine(to: point(rad(site.pos), plan.outerRadius + 2))
                    ctx.stroke(tick, with: .color(Color.primary.opacity(0.45)), lineWidth: 1)
                }
            }

            for arc in plan.arcs {
                let selected = arc.feat.id == selectedIndex
                let path = arcArrow(center: center, from: arc.startRad, to: arc.endRad, strand: arc.feat.strand, radius: arc.radius, width: plan.arcWidth)
                if selected { ctx.stroke(path, with: .color(arc.feat.color.opacity(0.34)), style: StrokeStyle(lineWidth: 7, lineJoin: .round)) }
                ctx.fill(path, with: .color(arc.feat.color))
                ctx.stroke(path, with: .color(showsName ? .white : DesignTokens.canvasBackground), lineWidth: 0.8)
            }

            // Amplicon and primers sit inside the ring, always in the accent colour.
            let inner = radius - plan.arcWidth / 2 - 7
            if let product = d.selection["product"] as? Object {
                band(num(product, "start"), num(product, "end"), inner, 5, DesignTokens.brandTeal.opacity(0.35))
            }
            for (key, strand) in [("forward", 1), ("reverse", -1)] {
                guard let oligo = d.selection[key] as? Object else { continue }
                let s = rad(num(oligo, "start")), e = rad(num(oligo, "end"))
                let span = max(0.05, e - s)
                let path = strand > 0 ? arcArrow(center: center, from: s, to: s + span, strand: 1, radius: inner, width: 5.5)
                                      : arcArrow(center: center, from: e - span, to: e, strand: -1, radius: inner, width: 5.5)
                ctx.fill(path, with: .color(DesignTokens.brandTeal))
            }
            if let probe = d.selection["probe"] as? Object {
                band(num(probe, "start"), num(probe, "end"), inner, 5, DesignTokens.translationInk)
            }

            if let site = activeSite {
                var mark = Path()
                mark.move(to: point(rad(site.pos), radius - plan.arcWidth / 2 - 2))
                mark.addLine(to: point(rad(site.pos), plan.outerRadius + 2))
                ctx.stroke(mark, with: .color(DesignTokens.brandTeal.opacity(0.28)), style: StrokeStyle(lineWidth: 7, lineCap: .round))
                ctx.stroke(mark, with: .color(DesignTokens.brandTeal), style: StrokeStyle(lineWidth: 2.4, lineCap: .round))
            }

            // Leaders leave radially first, so they never cut through a neighbouring arc.
            for label in plan.labels {
                let sign: CGFloat = label.isRight ? 1 : -1
                let edge = label.isRight ? label.rect.minX : label.rect.maxX
                let y = label.rect.midY
                let knee = point(label.angle, plan.outerRadius + 8)
                let elbow = sign * max(min(sign * edge - 5, sign * knee.x + 10), sign * edge - 16)
                var leader = Path()
                leader.move(to: point(label.angle, label.anchorRadius))
                leader.addLine(to: knee)
                leader.addLine(to: CGPoint(x: elbow, y: y))
                leader.addLine(to: CGPoint(x: edge - 4 * sign, y: y))
                ctx.stroke(leader, with: .color(label.color), lineWidth: label.isSelected ? 1.7 : 1)
                if label.isSelected {
                    ctx.fill(Path(roundedRect: label.rect.insetBy(dx: -4, dy: plan.showsDetail ? 0 : 0.5), cornerRadius: 4),
                             with: .color(DesignTokens.brandTealSelection))
                }
                let anchor: UnitPoint = label.isRight ? .leading : .trailing
                let title = Text(label.shownTitle).font(.system(size: 12 * fs, weight: label.isSelected ? .semibold : .medium)).foregroundColor(.primary)
                if plan.showsDetail {
                    ctx.draw(title, at: CGPoint(x: edge, y: y - 6.5 * fs), anchor: anchor)
                    ctx.draw(Text(label.detail).font(.system(size: 10.5 * fs).monospacedDigit()).foregroundColor(.secondary),
                             at: CGPoint(x: edge, y: y + 7.5 * fs), anchor: anchor)
                } else {
                    ctx.draw(title, at: CGPoint(x: edge, y: y), anchor: anchor)
                }
            }

            // The window already shows the name above the map; exported figures carry it in the ring.
            let count = SequenceFormatting.formattedLength(seqLength)
            if showsName {
                let lines = fitCenterLines(str(nav.sequence, "name"), maxChars: max(8, Int((radius - 34) * 1.7 / 6.4)))
                for (i, line) in lines.enumerated() {
                    ctx.draw(Text(line).font(.system(size: 11.5, weight: .bold)).foregroundColor(.primary),
                             at: CGPoint(x: center.x, y: center.y - 8 + CGFloat(i - lines.count + 1) * 13))
                }
                ctx.draw(Text("\(count) bp · \(c.t("环状", "circular"))").font(.system(size: 10)).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + 9))
            } else {
                let size = min(26 * fs, max(13, radius * 0.22))
                ctx.draw(Text(count).font(.system(size: size, weight: .semibold).monospacedDigit()).foregroundColor(.primary),
                         at: CGPoint(x: center.x, y: center.y - size * 0.27))
                ctx.draw(Text(c.t("bp，环状", "bp, circular")).font(.system(size: max(10, size * 0.44))).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + size * 0.55))
            }
        }
        .frame(width: width, height: height)
        .onChange(of: reveal, initial: true) { _, target in
            if let target {
                let offset = target.offset(from: v.mapPan.offset)
                if offset != v.mapPan.offset { v.mapPan.offset = offset }
            }
        }
    }

    private func circularTarget(at pt: CGPoint, viewSize: CGSize, pan: CGSize) -> MapTarget? {
        let zoom = CGFloat(max(1.0, v.mapRender.renderedZoom))
        let width = max(viewSize.width, 280) * zoom, height = max(viewSize.height, 160) * zoom
        let plan = circularPlan(width: width, height: height, zoom: zoom)
        let x = pt.x - viewSize.width / 2 - pan.width, y = pt.y - viewSize.height / 2 - pan.height
        let canvasPoint = CGPoint(x: x + width / 2, y: y + height / 2)
        if let label = plan.labels.first(where: { $0.rect.insetBy(dx: -5, dy: 0).contains(canvasPoint) }) { return label.target }
        let r = hypot(x, y)
        var a = atan2(Double(y), Double(x))
        if a < -.pi / 2 { a += 2 * .pi }
        let slack = Double(3 / max(1, plan.radius))
        return plan.arcs
            .filter { abs(r - $0.radius) <= plan.arcWidth / 2 + 3 && a >= $0.startRad - slack && a <= $0.endRad + slack }
            .min { ($0.endRad - $0.startRad) < ($1.endRad - $1.startRad) }
            .map { .feature($0.feat) }
    }

    private func fitCenterLines(_ name: String, maxChars: Int) -> [String] {
        let cap = max(8, maxChars)
        if name.count <= cap { return [name] }
        let chars = Array(name)
        var splitIdx = min(cap, chars.count / 2 + 2)
        for offset in 0..<6 {
            let i1 = min(cap, max(4, chars.count / 2 - offset))
            if i1 < chars.count && (chars[i1] == "_" || chars[i1] == "-" || chars[i1] == " ") {
                splitIdx = i1 + 1
                break
            }
            let i2 = min(cap, max(4, chars.count / 2 + offset))
            if i2 < chars.count && (chars[i2] == "_" || chars[i2] == "-" || chars[i2] == " ") {
                splitIdx = i2 + 1
                break
            }
        }
        let l1 = String(chars[0..<min(splitIdx, cap)]).trimmingCharacters(in: .whitespaces)
        let remStart = min(splitIdx, chars.count)
        let rem = String(chars[remStart..<chars.count]).trimmingCharacters(in: .whitespaces)
        if rem.isEmpty { return [l1] }
        let l2 = rem.count <= cap ? rem : String(rem.prefix(max(4, cap - 1))) + "…"
        return [l1, l2]
    }

    private func linearCanvas(canvasW: CGFloat, height: CGFloat, plan: LinearMapPlan, pad: CGFloat) -> some View {
        let usable = max(1, canvasW - 2 * pad)
        let backboneY = plan.backboneY
        let scale = plan.scale
        let tickFontSize: CGFloat = scale > 1.1 ? 12.0 : 10.5
        let labelFontSize: CGFloat = scale > 1.1 ? 13.0 : 11.0
        let enzymeFontSize: CGFloat = scale > 1.1 ? 12.0 : 10.5
        let selected = activeSite

        return Canvas { ctx, size in
            let n = Double(max(1, seqLength))
            func xFor(_ bp: Int) -> CGFloat { pad + CGFloat(Double(bp) / n) * usable }

            if isPartialSelection && selEnd > selStart {
                let rx = xFor(selStart), rw = max(2, xFor(selEnd) - rx)
                ctx.fill(Path(CGRect(x: rx, y: 10, width: rw, height: size.height - 18)), with: .color(DesignTokens.brandTealSelection))
            }

            for m in ed.findMatches.prefix(160) {
                let rx = xFor(m.start), rw = max(3, xFor(m.end) - rx)
                ctx.fill(Path(CGRect(x: rx, y: backboneY - 9, width: rw, height: 18)), with: .color(DesignTokens.searchHit))
            }

            for reg in ed.templateStructureRegions {
                let rs = num(reg, "start"), re = num(reg, "end")
                if re > rs {
                    let rx = xFor(rs), rw = max(3, xFor(re) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 19 * scale, width: rw, height: 12 * scale)), with: .color(DesignTokens.statusWarn.opacity(0.30)))
                    ctx.stroke(Path(CGRect(x: rx, y: backboneY - 19 * scale, width: rw, height: 12 * scale)), with: .color(DesignTokens.statusWarn), lineWidth: 1)
                }
            }

            var line = Path()
            line.move(to: CGPoint(x: pad, y: backboneY))
            line.addLine(to: CGPoint(x: size.width - pad, y: backboneY))
            ctx.stroke(line, with: .color(.secondary), lineWidth: 1.6 * min(1.25, scale))

            let tickCount = max(5, min(28, Int(canvasW / (88 * min(1.2, scale)))))
            var lastTickX: CGFloat = -100
            for i in 0...tickCount {
                let bp = Int((Double(i) / Double(tickCount)) * n)
                let x = xFor(bp)
                var tick = Path()
                tick.move(to: CGPoint(x: x, y: backboneY - 4.5 * scale))
                tick.addLine(to: CGPoint(x: x, y: backboneY + 4.5 * scale))
                ctx.stroke(tick, with: .color(.secondary.opacity(0.75)), lineWidth: 1)
                if x - lastTickX >= 46 * min(1.2, scale) || i == tickCount {
                    ctx.draw(Text(SequenceFormatting.formattedLength(bp)).font(.system(size: tickFontSize).monospacedDigit()).foregroundColor(.secondary),
                             at: CGPoint(x: x, y: backboneY + 13.0 * scale))
                    lastTickX = x
                }
            }

            if ed.showMapRestriction {
                var rowRightEdge: [CGFloat] = [-100, -100]
                // Keep the first row free under the selected label, even near either edge.
                let ink = DesignTokens.brandTealInk
                let activeText = ctx.resolve(Text(selected?.label ?? "")
                    .font(.system(size: enzymeFontSize, weight: .bold)).foregroundColor(ink))
                let activeWidth = activeText.measure(in: size).width + 10
                let activeX = min(max(xFor(selected?.pos ?? 0), pad + activeWidth / 2), size.width - pad - activeWidth / 2)
                let pill = CGRect(x: activeX - activeWidth / 2, y: backboneY - 40 * scale,
                                  width: activeWidth, height: 14 * scale)
                for site in sortedUniqueSites.prefix(60) where site.pos != selected?.pos {
                    let enz = site.enzyme
                    let x = xFor(site.pos)
                    var cut = Path()
                    cut.move(to: CGPoint(x: x, y: backboneY - 15 * scale))
                    cut.addLine(to: CGPoint(x: x, y: backboneY))
                    ctx.stroke(cut, with: .color(Color.primary.opacity(0.45)), lineWidth: 1)
                    let estW = CGFloat(enz.count) * (6.3 * scale) + 10.0
                    let drawX = min(max(x, pad + estW / 2.0), size.width - pad - estW / 2.0)
                    let leftX = drawX - estW / 2.0
                    let reserved = selected != nil && leftX < pill.maxX + 4 && leftX + estW > pill.minX - 4
                    let chosenRow: Int? = !reserved && leftX >= rowRightEdge[0] + 4 ? 0 : (leftX >= rowRightEdge[1] + 4 ? 1 : nil)
                    if let r = chosenRow {
                        let y: CGFloat = backboneY - (r == 0 ? 33.0 : 21.0) * scale
                        ctx.draw(Text(enz).font(.system(size: enzymeFontSize, weight: .medium)).foregroundColor(.secondary),
                                 at: CGPoint(x: drawX, y: y))
                        rowRightEdge[r] = drawX + estW / 2.0
                    }
                }
                if let selected {
                    let x = xFor(selected.pos)
                    var leader = Path()
                    leader.move(to: CGPoint(x: x, y: backboneY))
                    leader.addLine(to: CGPoint(x: x, y: backboneY - 15 * scale))
                    leader.addLine(to: CGPoint(x: activeX, y: pill.maxY))
                    ctx.stroke(leader, with: .color(ink), lineWidth: 1.8)
                    ctx.fill(Path(ellipseIn: CGRect(x: x - 3, y: backboneY - 3, width: 6, height: 6)), with: .color(ink))
                    let box = Path(roundedRect: pill, cornerRadius: 3.5)
                    ctx.fill(box, with: .color(ink.opacity(0.14)))
                    ctx.stroke(box, with: .color(ink), lineWidth: 1)
                    ctx.draw(activeText, at: CGPoint(x: activeX, y: pill.midY))
                }
            }

            // 1) Draw clean straight-vertical connectors whenever anchorX lies above the label span
            //    (zero ugly horizontal staircases!), falling back to a silky cubic Bézier curve otherwise.
            for callout in plan.callouts {
                let labelLeft = callout.labelX - callout.estW / 2.0
                let labelRight = callout.labelX + callout.estW / 2.0
                let labelTopY = callout.labelY - 7.5 * scale
                var leader = Path()
                if callout.anchorX >= labelLeft + 4.0 && callout.anchorX <= labelRight - 4.0 {
                    leader.move(to: CGPoint(x: callout.anchorX, y: callout.arrowBottomY))
                    leader.addLine(to: CGPoint(x: callout.anchorX, y: labelTopY))
                } else {
                    let midY = (callout.arrowBottomY + labelTopY) / 2.0
                    leader.move(to: CGPoint(x: callout.anchorX, y: callout.arrowBottomY))
                    leader.addCurve(
                        to: CGPoint(x: callout.labelX, y: labelTopY),
                        control1: CGPoint(x: callout.anchorX, y: midY),
                        control2: CGPoint(x: callout.labelX, y: midY)
                    )
                }
                ctx.stroke(leader,
                           with: .color(callout.feat.color.opacity(callout.isSelected ? 1 : 0.7)),
                           lineWidth: callout.isSelected ? 1.7 : 1.0)
            }

            // 2) Draw zoom-invariant directional feature arrows on their genomic tracks
            let halfH = plan.arrowHalfH
            for item in plan.arrows {
                let feat = item.feat
                let x1 = item.x1, x2 = item.x2, y = item.y
                let w = max(5, x2 - x1)
                let arrowHead = min(9.5 * scale, w * 0.35)
                var arrow = Path()
                if feat.strand >= 0 {
                    arrow.move(to: CGPoint(x: x1, y: y - halfH))
                    arrow.addLine(to: CGPoint(x: x2 - arrowHead, y: y - halfH))
                    arrow.addLine(to: CGPoint(x: x2, y: y))
                    arrow.addLine(to: CGPoint(x: x2 - arrowHead, y: y + halfH))
                    arrow.addLine(to: CGPoint(x: x1, y: y + halfH))
                    arrow.closeSubpath()
                } else {
                    arrow.move(to: CGPoint(x: x2, y: y - halfH))
                    arrow.addLine(to: CGPoint(x: x1 + arrowHead, y: y - halfH))
                    arrow.addLine(to: CGPoint(x: x1, y: y))
                    arrow.addLine(to: CGPoint(x: x1 + arrowHead, y: y + halfH))
                    arrow.addLine(to: CGPoint(x: x2, y: y + halfH))
                    arrow.closeSubpath()
                }
                let isSelFeat = (v.selectedFeatureIndex == feat.id)
                if isSelFeat {
                    ctx.stroke(arrow, with: .color(feat.color.opacity(0.35)), lineWidth: 5.0 * min(1.2, scale))
                }
                ctx.fill(arrow, with: .color(feat.color))
            }

            // 3) Draw dedicated callout labels cleanly in the label band below (label text stays in the system text colour)
            for callout in plan.callouts {
                if callout.isSelected {
                    let pillH = 15.0 * scale
                    let pill = CGRect(
                        x: callout.labelX - callout.estW / 2.0,
                        y: callout.labelY - pillH / 2.0,
                        width: callout.estW,
                        height: pillH
                    )
                    ctx.fill(Path(roundedRect: pill, cornerRadius: 4.0), with: .color(DesignTokens.brandTealSelection))
                }
                ctx.draw(
                    Text(callout.display)
                        .font(.system(size: callout.isSelected ? (labelFontSize + 0.5) : labelFontSize, weight: callout.isSelected ? .semibold : .medium))
                        .foregroundColor(.primary),
                    at: CGPoint(x: callout.labelX, y: callout.labelY)
                )
            }

            if let prod = d.selection["product"] as? Object {
                let ps = num(prod, "start"), pe = num(prod, "end")
                if pe > ps {
                    let rx = xFor(ps), rw = max(2, xFor(pe) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 11, width: rw, height: 6)), with: .color(DesignTokens.brandTeal.opacity(0.35)))
                }
            }
            if let fwd = d.selection["forward"] as? Object {
                let x1 = xFor(num(fwd, "start")), x2 = max(x1 + 6, xFor(num(fwd, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x1, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2 - 4, y: backboneY - 17))
                ctx.stroke(p, with: .color(DesignTokens.brandTeal), lineWidth: 2.2)
            }
            if let rev = d.selection["reverse"] as? Object {
                let x1 = xFor(num(rev, "start")), x2 = max(x1 + 6, xFor(num(rev, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x2, y: backboneY + 5))
                p.addLine(to: CGPoint(x: x1, y: backboneY + 5))
                p.addLine(to: CGPoint(x: x1 + 4, y: backboneY + 8))
                ctx.stroke(p, with: .color(DesignTokens.brandTeal), lineWidth: 2.2)
            }
            if let probe = d.selection["probe"] as? Object {
                let x1 = xFor(num(probe, "start")), x2 = max(x1 + 5, xFor(num(probe, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x1, y: backboneY - 9))
                p.addLine(to: CGPoint(x: x2, y: backboneY - 9))
                ctx.stroke(p, with: .color(DesignTokens.translationInk), lineWidth: 3)
            }
        }
        .frame(width: canvasW, height: height)
    }

    private func hitTestLinearFeature(at point: CGPoint, plan: LinearMapPlan) -> Int? {
        for arrow in plan.arrows {
            let rect = CGRect(
                x: arrow.x1 - 3.0,
                y: arrow.y - plan.arrowHalfH - 4.0,
                width: max(12.0, arrow.x2 - arrow.x1 + 6.0),
                height: plan.arrowHalfH * 2.0 + 8.0
            )
            if rect.contains(point) { return arrow.feat.id }
        }
        for callout in plan.callouts {
            let hitH = 18.0 * plan.scale
            let rect = CGRect(
                x: callout.labelX - callout.estW / 2.0 - 4.0,
                y: callout.labelY - hitH / 2.0,
                width: callout.estW + 8.0,
                height: hitH
            )
            if rect.contains(point) { return callout.feat.id }
        }
        return nil
    }

    private var linearMap: some View {
        let pad: CGFloat = 24
        return LinearMapZoomContainer(
            c: c,
            ed: ed,
            v: v,
            pan: v.mapPan,
            seqLength: seqLength,
            canvasBuilder: { canvasW, canvasH in
                let usable = max(1, canvasW - 2 * pad)
                let plan = layoutLinearMap(pad: pad, usable: usable, canvasW: canvasW, height: canvasH)
                return linearCanvas(canvasW: canvasW, height: canvasH, plan: plan, pad: pad)
            },
            onTapLocation: { pt, canvasW, canvasH in
                let usable = max(1, canvasW - 2 * pad)
                let plan = layoutLinearMap(pad: pad, usable: usable, canvasW: canvasW, height: canvasH)
                if let featIdx = hitTestLinearFeature(at: pt, plan: plan) {
                    selectFeature(at: featIdx)
                }
            }
        )
        .accessibilityLabel(c.t("可缩放拖拽选区的交互式线性序列图谱", "Interactive zoomable linear sequence map"))
    }

    private func circularMap(expanded: Bool) -> some View {
        GeometryReader { geo in
            let baseW = max(geo.size.width, 280)
            let baseH = max(geo.size.height, 160)
            let dragMode = v.mapDragMode
            let n = Double(seqLength)

            ZStack {
                PannableCircularViewport(
                    pan: v.mapPan,
                    viewportSize: geo.size,
                    baseSize: CGSize(width: baseW, height: baseH)
                ) {
                    SettledCircularCanvasHost(
                        render: v.mapRender,
                        baseSize: CGSize(width: baseW, height: baseH)
                    ) { rZoom in
                        circularCanvas(width: baseW * rZoom, height: baseH * rZoom, zoom: rZoom,
                                       viewport: expanded == v.showExpandedMap ? geo.size : nil)
                            .allowsHitTesting(false)
                    }
                }
                CircularMapInteractionLayer(
                    pan: v.mapPan,
                    dragMode: dragMode,
                    onSelectDrag: { pt, viewSize, currentPan, isEnd in
                        if isEnd {
                            v.dragAnchor = nil
                            return
                        }
                        let cx = viewSize.width / 2.0 + currentPan.width
                        let cy = viewSize.height / 2.0 + currentPan.height
                        let dx = pt.x - cx
                        let dy = pt.y - cy
                        var a = atan2(dy, dx) + .pi / 2.0
                        if a < 0 { a += 2.0 * .pi }
                        let bp = Int(round((a / (2.0 * .pi)) * n)) % seqLength
                        if v.dragAnchor == nil { v.dragAnchor = bp }
                        if let anchor = v.dragAnchor, anchor != bp {
                            let newS = String(anchor)
                            let newE = String(bp)
                            if ed.start != newS || ed.end != newE {
                                v.mapFocus = nil
                                ed.start = newS
                                ed.end = newE
                                let spanLen = bp > anchor ? (bp - anchor) : (seqLength - anchor + bp)
                                let wrapTag = bp < anchor ? c.t("（跨原点）", " (wraps origin)") : ""
                                v.hoveredInfo = c.t("质粒选区 [\(anchor), \(bp)) · \(spanLen) bp", "Plasmid arc [\(anchor), \(bp)) · \(spanLen) bp") + wrapTag
                            }
                        }
                    },
                    onTap: { pt, viewSize, currentPan in
                        switch circularTarget(at: pt, viewSize: viewSize, pan: currentPan) {
                        case .feature(let feat): actions.select(feat)
                        case .site(let site): actions.select(site)
                        case nil: break
                        }
                    }
                )
                .frame(width: geo.size.width, height: geo.size.height)
            }
            .frame(width: geo.size.width, height: geo.size.height)
            .clipped()
            .contentShape(Rectangle())
        }
        .accessibilityLabel(c.t("可自由缩放平移与拖拽选区的交互式环状质粒图谱", "Interactive zoomable and pannable circular plasmid map"))
    }
}

/// Isolated zoom toolbar observing only `MapPanState` so scrubbing zoom never invalidates
/// `InteractiveSequenceMap`, `DoubleStrandSequenceView`, or `Workspace`.
@MainActor private struct MapZoomControlsView: View {
    @ObservedObject var c: Client
    @ObservedObject var v: SequenceViewerState
    @ObservedObject var pan: MapPanState
    let isCircular: Bool
    var showsSlider = true

    private var zoomBinding: Binding<Double> {
        Binding(
            get: { pan.zoom },
            set: { pan.setLiveZoom($0, debounceCommit: true) }
        )
    }

    var body: some View {
        HStack(spacing: 4) {
            Button {
                pan.stepZoom(by: -0.25)
            } label: {
                Image(systemName: "minus.magnifyingglass")
            }
            .buttonStyle(.borderless)
            .disabled(pan.zoom <= 1.0)
            .accessibilityLabel(c.t("缩小图谱", "Zoom out"))
            .help(c.t("缩小图谱 (⌘-)", "Zoom Out (⌘-)"))

            if showsSlider {
                Slider(value: zoomBinding, in: 1.0...5.0, onEditingChanged: { editing in
                    if !editing {
                        pan.commitZoomNow()
                    }
                })
                .controlSize(.small)
                .tint(.secondary)
                .frame(width: 72)
                .accessibilityLabel(c.t("图谱缩放", "Map zoom"))
            }

            Button {
                pan.stepZoom(by: 0.25)
            } label: {
                Image(systemName: "plus.magnifyingglass")
            }
            .buttonStyle(.borderless)
            .disabled(pan.zoom >= 5.0)
            .accessibilityLabel(c.t("放大图谱", "Zoom in"))
            .help(c.t("放大图谱 (⌘+)", "Zoom In (⌘+)"))

            Button(String(format: "%.1f×", pan.zoom)) {
                pan.reset()
            }
            .buttonStyle(.plain)
            .font(.callout.weight(pan.zoom > 1.0 ? .semibold : .regular).monospacedDigit())
            .foregroundStyle(pan.zoom > 1.0 ? DesignTokens.brandTealInk : Color.secondary)
            .frame(width: 42, alignment: .center)
            .help(c.t("点击恢复 1.0× 并居中 (⌘0)", "Click to reset to 1.0× & center (⌘0)"))

            // At 1.0x a drag always selects, so the choice only exists once the map is zoomed in.
            if isCircular && pan.zoom > 1.0 {
                Picker(c.t("拖动方式", "Drag mode"), selection: $v.mapDragMode) {
                    Image(systemName: "hand.draw").accessibilityLabel(c.t("拖动平移", "Drag to pan")).tag("pan")
                    Image(systemName: "selection.pin.in.out").accessibilityLabel(c.t("拖动框选", "Drag to select")).tag("select")
                }
                .pickerStyle(.segmented)
                .tint(DesignTokens.brandTealButtonFill)
                .labelsHidden()
                .frame(width: 72)
                .help(v.mapDragMode == "pan"
                      ? c.t("现在拖动会平移图谱；点右侧图标改为框选", "Dragging pans the map; use the right icon to select instead")
                      : c.t("现在拖动会框选区间；点左侧图标改为平移", "Dragging selects a range; use the left icon to pan instead"))
            }
        }
    }
}

/// Isolated zoom container for linear sequence maps so zoom changes only re-render the linear canvas.
@MainActor private struct LinearMapZoomContainer<Content: View>: View {
    @ObservedObject var c: Client
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState
    @ObservedObject var pan: MapPanState
    let seqLength: Int
    let canvasBuilder: (CGFloat, CGFloat) -> Content
    let onTapLocation: (CGPoint, CGFloat, CGFloat) -> Void

    var body: some View {
        GeometryReader { geo in
            let baseW = max(geo.size.width, 320)
            let canvasW = baseW * CGFloat(max(1.0, pan.zoom))
            let canvasH = max(175, geo.size.height)
            ScrollView(.horizontal) {
                canvasBuilder(canvasW, canvasH)
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { val in
                                guard abs(val.translation.width) >= 4 else { return }
                                let pad: CGFloat = 24
                                let usable = max(1, canvasW - 2 * pad)
                                let startBp = Int(round(min(max(0, (val.startLocation.x - pad) / usable), 1.0) * Double(seqLength)))
                                let curBp = Int(round(min(max(0, (val.location.x - pad) / usable), 1.0) * Double(seqLength)))
                                if v.dragAnchor == nil { v.dragAnchor = startBp }
                                let a = min(v.dragAnchor ?? startBp, curBp)
                                let b = max(v.dragAnchor ?? startBp, curBp)
                                if b > a {
                                    let newS = String(a)
                                    let newE = String(b)
                                    if ed.start != newS || ed.end != newE {
                                        v.mapFocus = nil
                                        ed.start = newS
                                        ed.end = newE
                                        v.hoveredInfo = c.t("选区 [\(a), \(b)) · \(b - a) bp", "Selection [\(a), \(b)) · \(b - a) bp")
                                    }
                                }
                            }
                            .onEnded { val in
                                let wasTap = abs(val.translation.width) < 4 && abs(val.translation.height) < 4
                                v.dragAnchor = nil
                                if wasTap {
                                    onTapLocation(val.location, canvasW, canvasH)
                                }
                            }
                    )
            }
        }
        .simultaneousGesture(
            MagnifyGesture()
                .onChanged { val in
                    if v.pinchStartZoom == nil { v.pinchStartZoom = CGFloat(pan.zoom) }
                    let base = Double(v.pinchStartZoom ?? 1.0)
                    pan.setLiveZoom(base * Double(val.magnification), debounceCommit: true)
                }
                .onEnded { _ in
                    v.pinchStartZoom = nil
                    pan.commitZoomNow()
                }
        )
    }
}

/// Re-rasterizes the vector plasmid `Canvas` ONLY when `MapRenderState.renderedZoom` settles
/// (after pinch/slider ends or on discrete step clicks), never during 120fps pinch/pan frames.
@MainActor private struct SettledCircularCanvasHost<Content: View>: View {
    @ObservedObject var render: MapRenderState
    let baseSize: CGSize
    let build: (CGFloat) -> Content

    var body: some View {
        let rZoom = CGFloat(max(1.0, render.renderedZoom))
        let useMetalCache = (baseSize.width * rZoom * baseSize.height * rZoom) <= 6_000_000
        Group {
            if useMetalCache {
                build(rZoom).drawingGroup()
            } else {
                build(rZoom)
            }
        }
    }
}

/// Leaf viewport observing ONLY `MapPanState` to perform pure GPU `.scaleEffect` and `.offset`
/// during active pinch zoom, slider scrubbing, drag pan, and two-finger trackpad scrolling.
@MainActor private struct PannableCircularViewport<Content: View>: View {
    @ObservedObject var pan: MapPanState
    let viewportSize: CGSize
    let baseSize: CGSize
    let content: Content

    init(
        pan: MapPanState,
        viewportSize: CGSize,
        baseSize: CGSize,
        @ViewBuilder content: () -> Content
    ) {
        self.pan = pan
        self.viewportSize = viewportSize
        self.baseSize = baseSize
        self.content = content()
    }

    var body: some View {
        let liveZoom = CGFloat(max(1.0, pan.zoom))
        let baseZoom = CGFloat(max(1.0, pan.settledZoom))
        let liveScale = liveZoom / baseZoom
        let maxPanX = max(0, (baseSize.width * liveZoom - baseSize.width) / 2.0 + 48.0)
        let maxPanY = max(0, (baseSize.height * liveZoom - baseSize.height) / 2.0 + 48.0)
        let cx = min(maxPanX, max(-maxPanX, pan.offset.width))
        let cy = min(maxPanY, max(-maxPanY, pan.offset.height))
        content
            .scaleEffect(liveScale)
            .offset(x: cx, y: cy)
            .frame(width: viewportSize.width, height: viewportSize.height)
            .clipped()
    }
}

/// Native AppKit interaction overlay for the circular plasmid map.
/// Handles click-drag panning, two-finger trackpad scroll panning, arc selection,
/// smooth GPU pinch zoom with settle-on-release, double-click reset, and hand cursors.
@MainActor private struct CircularMapInteractionLayer: NSViewRepresentable {
    var pan: MapPanState
    var dragMode: String
    var onSelectDrag: (CGPoint, CGSize, CGSize, Bool) -> Void
    var onTap: (CGPoint, CGSize, CGSize) -> Void

    func makeNSView(context: Context) -> CircularMapInteractionNSView {
        let view = CircularMapInteractionNSView()
        apply(to: view)
        return view
    }

    func updateNSView(_ nsView: CircularMapInteractionNSView, context: Context) {
        let modeChanged = (nsView.dragMode != dragMode)
        apply(to: nsView)
        if modeChanged {
            nsView.window?.invalidateCursorRects(for: nsView)
        }
    }

    private func apply(to view: CircularMapInteractionNSView) {
        view.pan = pan
        view.dragMode = dragMode
        view.onSelectDrag = onSelectDrag
        view.onTap = onTap
    }
}

private final class CircularMapInteractionNSView: NSView {
    var pan: MapPanState?
    var dragMode: String = "pan"
    var onSelectDrag: ((CGPoint, CGSize, CGSize, Bool) -> Void)?
    var onTap: ((CGPoint, CGSize, CGSize) -> Void)?

    private var dragStartPoint: CGPoint?
    private var dragStartPan: CGSize = .zero
    private var didMoveDuringDrag: Bool = false

    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        clipsToBounds = true
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func hitTest(_ point: NSPoint) -> NSView? {
        let local = convert(point, from: superview)
        return bounds.contains(local) ? self : nil
    }

    private var effectivePanActive: Bool {
        (pan?.zoom ?? 1.0) > 1.0 && dragMode == "pan"
    }

    override func resetCursorRects() {
        super.resetCursorRects()
        let cursor: NSCursor = effectivePanActive ? .openHand : .crosshair
        addCursorRect(bounds, cursor: cursor)
    }

    private func clamped(_ raw: CGSize) -> CGSize {
        let baseW = max(bounds.width, 280)
        let baseH = max(bounds.height, 160)
        let z = CGFloat(max(1.0, pan?.zoom ?? 1.0))
        let maxPanX = max(0, (baseW * z - baseW) / 2.0 + 48.0)
        let maxPanY = max(0, (baseH * z - baseH) / 2.0 + 48.0)
        return CGSize(
            width: min(maxPanX, max(-maxPanX, raw.width)),
            height: min(maxPanY, max(-maxPanY, raw.height))
        )
    }

    override func mouseDown(with event: NSEvent) {
        let pt = convert(event.locationInWindow, from: nil)
        let cur = clamped(pan?.offset ?? .zero)
        dragStartPoint = pt
        dragStartPan = cur
        didMoveDuringDrag = false
        if effectivePanActive {
            NSCursor.closedHand.set()
        } else if event.clickCount < 2 {
            onSelectDrag?(pt, bounds.size, cur, false)
        }
    }

    override func mouseDragged(with event: NSEvent) {
        let pt = convert(event.locationInWindow, from: nil)
        guard let start = dragStartPoint else { return }
        let dx = pt.x - start.x
        let dy = pt.y - start.y
        if hypot(dx, dy) >= 2.0 {
            didMoveDuringDrag = true
        }
        if effectivePanActive {
            pan?.offset = clamped(CGSize(width: dragStartPan.width + dx, height: dragStartPan.height + dy))
        } else if didMoveDuringDrag {
            onSelectDrag?(pt, bounds.size, clamped(pan?.offset ?? .zero), false)
        }
    }

    override func mouseUp(with event: NSEvent) {
        let pt = convert(event.locationInWindow, from: nil)
        let wasDrag = didMoveDuringDrag
        dragStartPoint = nil
        didMoveDuringDrag = false
        if effectivePanActive {
            NSCursor.openHand.set()
        } else {
            onSelectDrag?(pt, bounds.size, clamped(pan?.offset ?? .zero), true)
        }
        if event.clickCount == 2 && !wasDrag {
            pan?.reset()
            window?.invalidateCursorRects(for: self)
        } else if event.clickCount == 1 && !wasDrag {
            onTap?(pt, bounds.size, clamped(pan?.offset ?? .zero))
        }
    }

    override func scrollWheel(with event: NSEvent) {
        if let pan, pan.zoom > 1.0 {
            let scale: CGFloat = event.hasPreciseScrollingDeltas ? 1.0 : 14.0
            let cur = clamped(pan.offset)
            pan.offset = clamped(CGSize(
                width: cur.width + event.scrollingDeltaX * scale,
                height: cur.height + event.scrollingDeltaY * scale
            ))
        } else {
            super.scrollWheel(with: event)
        }
    }

    override func magnify(with event: NSEvent) {
        guard let pan else { return }
        let wasZoomed = pan.zoom > 1.0
        let next = pan.zoom * (1.0 + Double(event.magnification))
        if event.phase == .ended || event.phase == .cancelled {
            pan.setLiveZoom(next, debounceCommit: false)
            pan.commitZoomNow()
        } else {
            pan.setLiveZoom(next, debounceCommit: true)
        }
        if (pan.zoom > 1.0) != wasZoomed {
            window?.invalidateCursorRects(for: self)
        }
    }
}
