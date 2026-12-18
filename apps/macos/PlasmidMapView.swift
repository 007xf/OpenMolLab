import AppKit
import Foundation
import SwiftUI

@MainActor struct InteractiveSequenceMap: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var v: SequenceViewerState
    var fillVerticalSpace: Bool = false

    private var seqLength: Int { max(1, num(nav.sequence, "length")) }
    private var isCircular: Bool { str(nav.sequence, "topology") == "circular" }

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

    private var parsedFeatures: [MapFeatureSpan] {
        let raw = nav.sequence["features"] as? [Object] ?? []
        var out: [MapFeatureSpan] = []
        for (i, f) in raw.prefix(160).enumerated() {
            for part in (f["segments"] as? [Object] ?? []) {
                if part["ref"] is String { continue }
                let s = num(part, "start"), e = num(part, "end")
                guard s >= 0, e <= seqLength, e > s else { continue }
                let strand = (part["strand"] as? Int) ?? 1
                let fType = str(f, "type")
                let lbl = featureLabel(f)
                let color = DesignTokens.featureColor(type: fType, label: lbl, index: i)
                let ink = DesignTokens.featureInkColor(type: fType, label: lbl, index: i)
                out.append(MapFeatureSpan(id: out.count, label: lbl, type: fType, start: s, end: e, strand: strand, color: color, inkColor: ink))
            }
        }
        return out
    }

    private var sortedUniqueSites: [MapSite] {
        ed.mapRestrictionSites.compactMap { row -> MapSite? in
            guard let pos = (row["cut_positions"] as? [Int])?.first, (0...seqLength).contains(pos) else { return nil }
            return MapSite(enzyme: str(row, "enzyme"), pos: pos)
        }.sorted { $0.pos < $1.pos }
    }

    private var activeSite: MapSite? {
        ed.showMapRestriction ? v.selectedSite : nil
    }

    private var selStart: Int { min(max(0, Int(ed.start) ?? 0), seqLength) }
    private var selEnd: Int { min(max(0, Int(ed.end) ?? seqLength), seqLength) }
    private var isPartialSelection: Bool {
        selStart != selEnd && !(selStart == 0 && selEnd == seqLength)
    }

    private func exportFeatureItems() -> [ExportFeatureItem] {
        parsedFeatures.enumerated().map { idx, f in
            ExportFeatureItem(label: f.label, type: f.type, start: f.start, end: f.end, strand: f.strand, hexColor: VectorExporter.featureHex(type: f.type, index: idx))
        }
    }

    private func exportMapSVG() {
        let name = str(nav.sequence, "name")
        let sites = ed.showMapRestriction ? sortedUniqueSites.map { (enzyme: $0.enzyme, pos: $0.pos) } : []
        let svg = isCircular
            ? VectorExporter.circularMapSVG(name: name, length: seqLength, features: exportFeatureItems(), restrictionSites: sites, selection: d.selection, hairpins: ed.templateStructureRegions, searchMatches: ed.findMatches)
            : VectorExporter.linearMapSVG(name: name, length: seqLength, features: exportFeatureItems(), restrictionSites: sites, selection: d.selection, hairpins: ed.templateStructureRegions, searchMatches: ed.findMatches)
        let safeName = name.replacingOccurrences(of: "/", with: "_").isEmpty ? "plasmid-map" : name.replacingOccurrences(of: "/", with: "_")
        do { try c.saveTextToDisk(svg, suggested: "\(safeName)-map.svg") }
        catch { c.status = error.localizedDescription }
    }

    private func exportMapPDF() {
        let name = str(nav.sequence, "name")
        let safeName = name.replacingOccurrences(of: "/", with: "_").isEmpty ? "plasmid-map" : name.replacingOccurrences(of: "/", with: "_")
        let pdfView = VStack(alignment: .leading, spacing: 8) {
            Text("\(name) — \(seqLength) \(c.baseUnit) (\(str(nav.sequence, "topology")))")
                .font(.system(size: 14, weight: .bold)).foregroundStyle(.black)
            if isCircular {
                circularCanvas(width: 640, height: 420)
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
        do { try c.saveDataToDisk(pdf, suggested: "\(safeName)-map.pdf") }
        catch { c.status = error.localizedDescription }
    }

    private func focusFeature(_ feat: MapFeatureSpan) {
        v.mapFocus = .feature(feat.id)
        ed.start = String(feat.start)
        ed.end = String(feat.end)
        ed.reverse = (feat.strand == -1)
        v.revealBase(feat.start)
        v.hoveredInfo = c.t("已选特征 \(feat.label) (\(feat.end - feat.start) bp)", "Feature \(feat.label) (\(feat.end - feat.start) bp)")
    }

    private func designPrimersForFeature(_ feat: MapFeatureSpan) {
        focusFeature(feat)
        d.useTarget = true
        c.work(c.t("以特征 \(feat.label) 设计引物", "Design primers for \(feat.label)")) {
            try await c.inspect()
            try await c.designPrimers()
        }
    }

    private func openCrisprForFeature(_ feat: MapFeatureSpan) {
        focusFeature(feat)
        c.studioState.tab = .crispr
        c.showDesignStudio = true
    }

    private func openMutagenesisForFeature(_ feat: MapFeatureSpan) {
        focusFeature(feat)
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

    private func addFeatureToCloning(_ feat: MapFeatureSpan) {
        let chars = Array(str(nav.sequence, "sequence").uppercased())
        guard feat.start >= 0, feat.end <= chars.count, feat.end > feat.start else { return }
        let rawSlice = feat.strand < 0 ? reverseComplement(String(chars[feat.start..<feat.end])) : String(chars[feat.start..<feat.end])
        c.studioState.cloneParts.append((name: feat.label, sequenceID: nil, rawSeq: rawSlice))
        c.studioState.tab = .cloning
        c.studioState.cloningKind = "gibson"
        c.showDesignStudio = true
        c.status = c.t("已将特征 \(feat.label) (\(rawSlice.count) bp) 加入克隆部件", "Added feature \(feat.label) (\(rawSlice.count) bp) to cloning assembly")
    }

    private func openProteinForFeature(_ feat: MapFeatureSpan) {
        let chars = Array(str(nav.sequence, "sequence").uppercased())
        guard feat.start >= 0, feat.end <= chars.count, feat.end > feat.start else { return }
        let aa = translateSlice(Array(chars[feat.start..<feat.end]), reverseStrand: feat.strand < 0)
        c.studioState.proteinInput = aa
        c.studioState.tab = .orfDigest
        c.showDesignStudio = true
    }

    private func assignRestrictionEnzyme(_ enzyme: String, asFivePrime: Bool) {
        c.studioState.tab = .cloning
        c.studioState.cloningKind = "restriction"
        c.studioState.rcVectorID = c.sid
        c.studioState.rcVectorName = str(nav.sequence, "name")
        c.studioState.rcVectorRaw = ""
        if asFivePrime { c.studioState.rcEnzyme5 = enzyme } else { c.studioState.rcEnzyme3 = enzyme }
        c.showDesignStudio = true
    }

    private func addEnzymeToVirtualDigest(_ enzyme: String) {
        let existing = c.studioState.restDigestInput.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        if !existing.contains(enzyme) {
            c.studioState.restDigestInput = (existing + [enzyme]).joined(separator: ",")
        }
        c.studioState.tab = .orfDigest
        c.showDesignStudio = true
    }

    private var mapTitleText: some View {
        Text(isCircular
             ? c.t("交互式环状质粒图谱", "Interactive Circular Plasmid Map")
             : c.t("交互式线性序列图谱", "Interactive Linear Sequence Map"))
            .font(.callout.bold())
            .lineLimit(1)
            .fixedSize(horizontal: true, vertical: false)
    }

    private func selectFeature(at index: Int) {
        let feats = parsedFeatures
        guard !feats.isEmpty else { return }
        let wrapped = ((index % feats.count) + feats.count) % feats.count
        let feat = feats[wrapped]
        focusFeature(feat)
        c.inspectRangeQuietly()
    }

    private func selectSite(_ site: MapSite) {
        v.mapFocus = .site(site)
        let range = site.displayRange(length: seqLength)
        ed.start = String(range.lowerBound)
        ed.end = String(range.upperBound)
        v.revealBase(range.lowerBound)
        v.hoveredInfo = c.t("单切限制酶 \(site.enzyme) @ \(site.pos) bp", "Unique cutter \(site.enzyme) @ \(site.pos) bp")
        c.inspectRangeQuietly()
    }

    private func stepSelectedFeature(delta: Int) {
        let feats = parsedFeatures
        guard !feats.isEmpty else { return }
        let base = v.selectedFeatureIndex ?? (delta >= 0 ? -1 : 0)
        selectFeature(at: base + delta)
    }

    private func stepSelectedSite(delta: Int) {
        let sites = sortedUniqueSites
        guard !sites.isEmpty else { return }
        let base = activeSite.flatMap { sites.firstIndex(of: $0) } ?? (delta >= 0 ? -1 : 0)
        selectSite(sites[(base + delta + sites.count) % sites.count])
    }

    private func installFeatureKeyMonitor() {
        removeFeatureKeyMonitor()
        v.keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            let code = event.keyCode
            guard code == 123 || code == 124 || code == 53 else { return event }
            let mods = event.modifierFlags.intersection([.command, .option, .control])
            guard mods.isEmpty else { return event }
            if NSApp.keyWindow?.firstResponder is NSTextView { return event }
            guard !c.sid.isEmpty, !c.hasBlockingSheetOpen else { return event }
            guard v.mapFocus != nil else { return event }
            if code == 53 {
                if !v.showExpandedMap {
                    v.clearMapFocus()
                    return nil
                }
                return event
            }
            let delta = code == 123 ? -1 : 1
            if activeSite != nil {
                stepSelectedSite(delta: delta)
            } else {
                stepSelectedFeature(delta: delta)
            }
            return nil
        }
    }

    private func removeFeatureKeyMonitor() {
        if let mon = v.keyMonitor {
            NSEvent.removeMonitor(mon)
            v.keyMonitor = nil
        }
    }

    private var mapZoomControls: some View {
        MapZoomControlsView(c: c, v: v, pan: v.mapPan, isCircular: isCircular)
    }

    @ViewBuilder
    private var mapHeaderUtilityControls: some View {
        Toggle(c.t("单切酶", "Unique Cutters"), isOn: $ed.showMapRestriction)
            .toggleStyle(.checkbox)
            .fixedSize()
        Button(c.t("设为目标", "Set Target")) {
            d.useTarget = true
            c.status = c.t("已将选区 [\(ed.start), \(ed.end)) 设为引物设计目标区",
                           "Set target region to [\(ed.start), \(ed.end)) for primer design")
        }
        .fixedSize(horizontal: true, vertical: false)
        .disabled(c.sid.isEmpty)

        Menu {
            Button(c.t("导出高清矢量 SVG…", "Export Vector SVG…")) { exportMapSVG() }
            Button(c.t("导出论文级 PDF…", "Export Vector PDF…")) { exportMapPDF() }
        } label: {
            Image(systemName: "square.and.arrow.up")
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .disabled(c.sid.isEmpty)
        .help(c.t("导出矢量图谱 (SVG / PDF)", "Export Vector Map (SVG / PDF)"))
    }

    private var mapBottomControlsRow: some View {
        HStack(spacing: 8) {
            Text(v.hoveredInfo.isEmpty
                 ? c.t("滚轮/双指缩放平移 · 点击特征聚焦 · 右键快捷设计", "Pinch/scroll to zoom & pan · Click feature to focus · Right-click for actions")
                 : v.hoveredInfo)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
                .help(v.hoveredInfo)

            HStack(spacing: 6) {
                mapZoomControls
                Divider().frame(height: 14)
                Button {
                    v.showExpandedMap = true
                } label: {
                    Image(systemName: "arrow.up.left.and.arrow.down.right")
                        .font(.system(size: 11.5, weight: .medium))
                }
                .buttonStyle(.borderless)
                .fixedSize()
                .disabled(c.sid.isEmpty)
                .help(c.t("大图窗口查看细节", "Open Enlarged Map View"))
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 4)
            .background(DesignTokens.floatingCapsuleBackground, in: Capsule())
            .overlay(Capsule().stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
            .fixedSize()
        }
    }

    private var plasmidFeatureLegend: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(DesignTokens.plasmidLegend) { entry in
                HStack(spacing: 6) {
                    RoundedRectangle(cornerRadius: 2.5)
                        .fill(entry.color)
                        .frame(width: 8, height: 8)
                    Text(entry.title(c.lang))
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
            }
        }
        .padding(.vertical, 7)
        .padding(.horizontal, 9)
        .background(DesignTokens.cardSubtleBackground.opacity(0.65), in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
        .overlay(RoundedRectangle(cornerRadius: DesignTokens.Radius.sm).stroke(DesignTokens.borderHairline, lineWidth: 0.6))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            mapHeaderBar
                .zIndex(2)
            Group {
                if isCircular {
                    GeometryReader { geo in
                        HStack(alignment: .center, spacing: 8) {
                            circularMap(expanded: false)
                                .frame(maxWidth: .infinity, maxHeight: .infinity)
                            if geo.size.width >= 500 {
                                plasmidFeatureLegend
                                    .padding(.trailing, 2)
                            }
                        }
                    }
                    .frame(minHeight: 190, idealHeight: fillVerticalSpace ? 440 : 284, maxHeight: fillVerticalSpace ? .infinity : 460)
                    .clipped()
                } else {
                    linearMap
                        .frame(minHeight: 175, idealHeight: fillVerticalSpace ? 320 : 204, maxHeight: fillVerticalSpace ? .infinity : 340)
                        .clipped()
                }
            }
            .zIndex(0)
            mapBottomControlsRow
                .zIndex(2)
            if !ed.templateStructureRegions.isEmpty {
                hairpinBanner
                    .zIndex(2)
            }
            if !parsedFeatures.isEmpty {
                featuresRibbon
                    .zIndex(2)
            }
            if ed.showMapRestriction && !sortedUniqueSites.isEmpty {
                uniqueCuttersRibbon
                    .zIndex(2)
            }
        }
        .padding(8)
        .surfaceCard(cornerRadius: DesignTokens.Radius.md, subtle: true)
        .onAppear { installFeatureKeyMonitor() }
        .onDisappear { removeFeatureKeyMonitor() }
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
                    Text("\(seqLength) \(c.baseUnit) · \(str(nav.sequence, "topology"))" + (v.hoveredInfo.isEmpty ? "" : " · \(v.hoveredInfo)"))
                        .font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
                }
                .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
                mapZoomControls
                Toggle(c.t("单切限制酶", "Unique Cutters"), isOn: $ed.showMapRestriction)
                    .toggleStyle(.checkbox).fixedSize()
                Menu(c.t("导出图谱", "Export Map")) {
                    Button(c.t("导出高清矢量 SVG…", "Export Vector SVG…")) { exportMapSVG() }
                    Button(c.t("导出论文级 PDF…", "Export Vector PDF…")) { exportMapPDF() }
                }.fixedSize()
                Button(c.t("关闭", "Close")) { v.showExpandedMap = false }
                    .keyboardShortcut(.cancelAction)
                    .fixedSize()
            }
            .zIndex(2)
            Divider()
            if isCircular {
                HStack(alignment: .center, spacing: 10) {
                    circularMap(expanded: true)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    plasmidFeatureLegend
                        .padding(.trailing, 4)
                }
                .background(DesignTokens.canvasBackground, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
                .clipped()
                .zIndex(0)
            } else {
                linearMap
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(DesignTokens.canvasBackground, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
                    .clipped()
                    .zIndex(0)
            }
            if !parsedFeatures.isEmpty {
                featuresRibbon
                    .zIndex(2)
            }
            if ed.showMapRestriction && !sortedUniqueSites.isEmpty {
                uniqueCuttersRibbon
                    .zIndex(2)
            }
        }
        .padding(14)
        .frame(minWidth: 760, idealWidth: 920, minHeight: 560, idealHeight: 680, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
    }

    private var mapHeaderBar: some View {
        // Fixed 1-row calm utility header so hovered feature changes never shift map vertically.
        HStack(spacing: 8) {
            mapTitleText
            Text(v.hoveredInfo.isEmpty ? " " : "· \(v.hoveredInfo)")
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
                .help(v.hoveredInfo)
            mapHeaderUtilityControls
        }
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

    private func ribbonNavigation(sites: Bool, index: Int?, count: Int) -> some View {
        let previous = sites ? c.t("上一个位点 (←)", "Previous site (←)") : c.t("上一个特征 (←)", "Previous feature (←)")
        let next = sites ? c.t("下一个位点 (→)", "Next site (→)") : c.t("下一个特征 (→)", "Next feature (→)")
        let move = sites ? stepSelectedSite(delta:) : stepSelectedFeature(delta:)
        return HStack(spacing: 4) {
            Button { move(-1) } label: { Image(systemName: "chevron.left") }
                .accessibilityLabel(previous).help(previous)
            Button { move(1) } label: { Image(systemName: "chevron.right") }
                .accessibilityLabel(next).help(next)
            Group {
                if let index, index < count {
                    Text("\(index + 1)/\(count)")
                        .font(.system(.callout, design: .monospaced).bold())
                        .foregroundStyle(sites ? DesignTokens.featureResistanceInk : Color.accentColor)
                } else {
                    Text(sites ? c.t("单切酶位点", "Unique cutters") : c.t("特征", "Features"))
                        .font(.callout)
                        .foregroundStyle(sites ? DesignTokens.featureResistanceInk : Color.secondary)
                }
            }
            .lineLimit(1)
            .frame(minWidth: 56)
        }
        .controlSize(.small)
        .buttonStyle(.bordered)
        .fixedSize()
    }

    private var featuresRibbon: some View {
        let feats = Array(parsedFeatures.prefix(80))
        return HStack(spacing: 6) {
            ribbonNavigation(sites: false, index: v.selectedFeatureIndex, count: feats.count)

            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(Array(feats.enumerated()), id: \.element.id) { idx, feat in
                            let isSelected = (v.selectedFeatureIndex == idx)
                            featurePillButton(feat: feat, idx: idx, isSelected: isSelected)
                                .id(idx)
                        }
                    }
                    .padding(.vertical, 1)
                }
                .onChange(of: v.selectedFeatureIndex) { _, newIdx in
                    if let newIdx {
                        withAnimation(.easeInOut(duration: 0.16)) {
                            proxy.scrollTo(newIdx, anchor: .center)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func featurePillButton(feat: MapFeatureSpan, idx: Int, isSelected: Bool) -> some View {
        let btn = Button("\(feat.strand < 0 ? "◀" : "▶") \(feat.label) [\(feat.start)–\(feat.end)]") {
            selectFeature(at: idx)
        }
        .controlSize(.small)
        .tint(feat.inkColor)
        .contextMenu {
            Button(c.t("以此特征设计 PCR 引物", "Design PCR Primers for Feature")) { designPrimersForFeature(feat) }
            Button(c.t("设计 CRISPR gRNA", "Design CRISPR gRNAs")) { openCrisprForFeature(feat) }
            Button(c.t("以此位点定点突变", "Site-Directed Mutagenesis")) { openMutagenesisForFeature(feat) }
            Button(c.t("加入 Gibson / Golden Gate 克隆部件", "Add to Cloning Assembly")) { addFeatureToCloning(feat) }
            if !c.isMRNA {
                Button(c.t("蛋白理化性质 & SDS-PAGE", "Protein Biophysics & SDS-PAGE")) { openProteinForFeature(feat) }
            }
            Divider()
            Button(c.t("编辑序列特征…", "Edit Sequence Features…")) {
                c.featureEditorState.load(from: nav.sequence)
                nav.showFeatureEditor = true
            }
        }
        if isSelected {
            btn.buttonStyle(.borderedProminent)
        } else {
            btn.buttonStyle(.bordered)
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
                            sitePillButton(site).id(site)
                        }
                    }
                    .padding(.vertical, 1)
                }
                .frame(height: 24)
                .onChange(of: activeSite, initial: true) { _, site in
                    if let site { proxy.scrollTo(site, anchor: .center) }
                }
            }
        }
    }

    @ViewBuilder
    private func sitePillButton(_ site: MapSite) -> some View {
        let button = Button(site.label) { selectSite(site) }
            .controlSize(.small)
            .tint(DesignTokens.featureResistanceInk)
            .contextMenu {
                Button(c.t("设为双酶切克隆 5′ 酶", "Set as 5′ Restriction Cloning Enzyme")) { assignRestrictionEnzyme(site.enzyme, asFivePrime: true) }
                Button(c.t("设为双酶切克隆 3′ 酶", "Set as 3′ Restriction Cloning Enzyme")) { assignRestrictionEnzyme(site.enzyme, asFivePrime: false) }
                Button(c.t("加入虚拟酶切电泳", "Add to Virtual Digest Gel")) { addEnzymeToVirtualDigest(site.enzyme) }
            }
        if activeSite == site {
            button.buttonStyle(.borderedProminent).accessibilityAddTraits(.isSelected)
        } else {
            button.buttonStyle(.bordered)
        }
    }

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
        let midRad: Double
    }

    private struct CircularCallout {
        let isSelected: Bool
        let label: String
        let inkColor: Color
        let anchorPt: CGPoint
        let kneeR: CGFloat
        let midRad: Double
        let idealY: CGFloat
        var finalY: CGFloat
        let isRight: Bool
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

    private func layoutCircularArcs(radius: CGFloat) -> (arcs: [CircularArcLayout], maxOuterR: CGFloat) {
        let n = Double(seqLength)
        func normAngle(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi }
        let sorted = parsedFeatures.sorted { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }
        let maxTracks = 3
        var trackEnds = Array(repeating: -1.0, count: maxTracks)
        var usedMaxTrack = 0
        var arcs: [CircularArcLayout] = []
        arcs.reserveCapacity(sorted.count)

        for feat in sorted {
            let sA = normAngle(feat.start)
            let rawSpan = max(0.0, normAngle(feat.end) - sA)
            let visSpan = max(0.045, rawSpan)
            let eA = sA + visSpan
            var chosen = 0
            var found = false
            for t in 0..<maxTracks {
                if sA >= trackEnds[t] + 0.028 {
                    chosen = t
                    found = true
                    break
                }
            }
            if !found {
                chosen = (0..<maxTracks).min(by: { trackEnds[$0] < trackEnds[$1] }) ?? 0
            }
            trackEnds[chosen] = max(trackEnds[chosen], eA)
            usedMaxTrack = max(usedMaxTrack, chosen)
            let r = radius + 6.5 + CGFloat(chosen) * 7.2
            let startRad = sA - .pi / 2.0
            let endRad = eA - .pi / 2.0
            let midRad = (startRad + endRad) / 2.0
            arcs.append(CircularArcLayout(feat: feat, radius: r, startRad: startRad, endRad: endRad, midRad: midRad))
        }
        let outerR = parsedFeatures.isEmpty ? (radius + 6.0) : (radius + 6.5 + CGFloat(usedMaxTrack) * 7.2 + 5.0)
        return (arcs, outerR)
    }

    private func relaxCircularCallouts(_ raw: [CircularCallout], minY: CGFloat, maxY: CGFloat, minGap: CGFloat) -> [CircularCallout] {
        guard !raw.isEmpty else { return [] }
        var arr = raw.sorted { $0.idealY < $1.idealY }
        for i in 0..<arr.count {
            arr[i].finalY = min(max(arr[i].idealY, minY), maxY)
        }
        if arr.count > 1 {
            for i in 1..<arr.count {
                if arr[i].finalY < arr[i - 1].finalY + minGap {
                    arr[i].finalY = arr[i - 1].finalY + minGap
                }
            }
            if arr[arr.count - 1].finalY > maxY {
                arr[arr.count - 1].finalY = maxY
                for i in stride(from: arr.count - 2, through: 0, by: -1) {
                    if arr[i].finalY > arr[i + 1].finalY - minGap {
                        arr[i].finalY = arr[i + 1].finalY - minGap
                    }
                }
            }
            if arr[0].finalY < minY {
                arr[0].finalY = minY
                for i in 1..<arr.count {
                    if arr[i].finalY < arr[i - 1].finalY + minGap {
                        arr[i].finalY = min(maxY, arr[i - 1].finalY + minGap)
                    }
                }
            }
        }
        return arr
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
        let enzymeFontSize: CGFloat = scale > 1.1 ? 11.0 : 9.5
        let selected = activeSite

        return Canvas { ctx, size in
            let n = Double(max(1, seqLength))
            func xFor(_ bp: Int) -> CGFloat { pad + CGFloat(Double(bp) / n) * usable }

            if isPartialSelection && selEnd > selStart {
                let rx = xFor(selStart), rw = max(2, xFor(selEnd) - rx)
                ctx.fill(Path(CGRect(x: rx, y: 10, width: rw, height: size.height - 18)), with: .color(Color.accentColor.opacity(0.18)))
            }

            for m in ed.findMatches.prefix(160) {
                let rx = xFor(m.start), rw = max(3, xFor(m.end) - rx)
                ctx.fill(Path(CGRect(x: rx, y: backboneY - 9, width: rw, height: 18)), with: .color(.pink.opacity(0.42)))
            }

            for reg in ed.templateStructureRegions {
                let rs = num(reg, "start"), re = num(reg, "end")
                if re > rs {
                    let rx = xFor(rs), rw = max(3, xFor(re) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 19 * scale, width: rw, height: 12 * scale)), with: .color(.orange.opacity(0.36)))
                    ctx.stroke(Path(CGRect(x: rx, y: backboneY - 19 * scale, width: rw, height: 12 * scale)), with: .color(.orange), lineWidth: 1)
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
                    ctx.draw(Text("\(bp)").font(.system(size: tickFontSize, design: .monospaced)).foregroundColor(.secondary),
                             at: CGPoint(x: x, y: backboneY + 13.0 * scale))
                    lastTickX = x
                }
            }

            if ed.showMapRestriction {
                var rowRightEdge: [CGFloat] = [-100, -100]
                // Keep the first row free under the selected label, even near either edge.
                let ink = DesignTokens.featureResistanceInk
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
                    ctx.stroke(cut, with: .color(DesignTokens.featureResistanceInk.opacity(0.75)), lineWidth: 1)
                    let estW = CGFloat(enz.count) * (5.8 * scale) + 10.0
                    let drawX = min(max(x, pad + estW / 2.0), size.width - pad - estW / 2.0)
                    let leftX = drawX - estW / 2.0
                    let reserved = selected != nil && leftX < pill.maxX + 4 && leftX + estW > pill.minX - 4
                    let chosenRow: Int? = !reserved && leftX >= rowRightEdge[0] + 4 ? 0 : (leftX >= rowRightEdge[1] + 4 ? 1 : nil)
                    if let r = chosenRow {
                        let y: CGFloat = backboneY - (r == 0 ? 33.0 : 21.0) * scale
                        ctx.draw(Text(enz).font(.system(size: enzymeFontSize, weight: .semibold)).foregroundColor(DesignTokens.featureResistanceInk),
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
                           with: .color(callout.feat.color.opacity(callout.isSelected ? 0.92 : 0.48)),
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
                ctx.fill(arrow, with: .color(feat.color.opacity(isSelFeat ? 1.0 : 0.88)))
                if isSelFeat {
                    ctx.stroke(arrow, with: .color(.primary), lineWidth: 1.8)
                }
            }

            // 3) Draw dedicated callout labels cleanly in the label band below (WCAG-AA dynamic ink)
            for callout in plan.callouts {
                if callout.isSelected {
                    let pillH = 15.0 * scale
                    let pill = CGRect(
                        x: callout.labelX - callout.estW / 2.0,
                        y: callout.labelY - pillH / 2.0,
                        width: callout.estW,
                        height: pillH
                    )
                    ctx.fill(Path(roundedRect: pill, cornerRadius: 4.0), with: .color(callout.feat.inkColor.opacity(0.14)))
                    ctx.stroke(Path(roundedRect: pill, cornerRadius: 4.0), with: .color(callout.feat.inkColor), lineWidth: 1.0)
                }
                ctx.draw(
                    Text(callout.display)
                        .font(.system(size: callout.isSelected ? (labelFontSize + 0.5) : labelFontSize, weight: callout.isSelected ? .bold : .semibold))
                        .foregroundColor(callout.feat.inkColor),
                    at: CGPoint(x: callout.labelX, y: callout.labelY)
                )
            }

            if let prod = d.selection["product"] as? Object {
                let ps = num(prod, "start"), pe = num(prod, "end")
                if pe > ps {
                    let rx = xFor(ps), rw = max(2, xFor(pe) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 11, width: rw, height: 6)), with: .color(DesignTokens.statusPass.opacity(0.32)))
                }
            }
            if let fwd = d.selection["forward"] as? Object {
                let x1 = xFor(num(fwd, "start")), x2 = max(x1 + 6, xFor(num(fwd, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x1, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2 - 4, y: backboneY - 17))
                ctx.stroke(p, with: .color(DesignTokens.statusPass), lineWidth: 2.2)
            }
            if let rev = d.selection["reverse"] as? Object {
                let x1 = xFor(num(rev, "start")), x2 = max(x1 + 6, xFor(num(rev, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x2, y: backboneY + 5))
                p.addLine(to: CGPoint(x: x1, y: backboneY + 5))
                p.addLine(to: CGPoint(x: x1 + 4, y: backboneY + 8))
                ctx.stroke(p, with: .color(.red), lineWidth: 2.0)
            }
            if let probe = d.selection["probe"] as? Object {
                let x1 = xFor(num(probe, "start")), x2 = max(x1 + 5, xFor(num(probe, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x1, y: backboneY - 9))
                p.addLine(to: CGPoint(x: x2, y: backboneY - 9))
                ctx.stroke(p, with: .color(.purple), lineWidth: 3)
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

    private func circularCanvas(width: CGFloat, height: CGFloat, zoom: CGFloat = 1.0, viewport: CGSize? = nil) -> some View {
        let center = CGPoint(x: width / 2.0, y: height / 2.0)
        let fontScale = min(1.35, 1.0 + max(0.0, zoom - 1.0) * 0.14)
        let safeMarginY = max(20.0, 18.0 * fontScale)
        let maxRByH = max(44.0, height / 2.0 - 46.0)
        let maxRByW = max(44.0, width * 0.24)
        let radiusCap = max(84.0 * max(1.0, zoom), height * 0.32)
        let radius = max(44.0, min(radiusCap, min(maxRByH, maxRByW)))
        let n = Double(seqLength)
        let arcPlan = layoutCircularArcs(radius: radius)
        let outerR = arcPlan.maxOuterR
        let minCalloutGap = 15.0 * fontScale
        let maxPerSide = max(4, min(28, Int(max(52.0, height - 2.0 * safeMarginY) / minCalloutGap)))
        let selectedIdx = v.selectedFeatureIndex

        func radFor(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi - .pi / 2.0 }
        func ptRad(_ a: Double, _ r: CGFloat) -> CGPoint {
            CGPoint(x: center.x + cos(a) * r, y: center.y + sin(a) * r)
        }
        // Reserve a slot before applying either the per-side cap or the angular filter.
        // A neighbouring label (including another name at the same point) must not win.
        let sites = ed.showMapRestriction ? Array(sortedUniqueSites.prefix(60)) : []
        let selected = activeSite
        var rightRaw: [CircularCallout] = []
        var leftRaw: [CircularCallout] = []
        func addSite(_ site: MapSite) {
            let a = radFor(site.pos)
            let idealY = center.y + sin(a) * (outerR + 16.0)
            let item = CircularCallout(
                isSelected: site == selected, label: site.label,
                inkColor: DesignTokens.featureResistanceInk,
                anchorPt: ptRad(a, outerR + 3.0), kneeR: outerR + 11.0,
                midRad: a, idealY: idealY, finalY: idealY, isRight: cos(a) >= 0
            )
            if item.isRight { rightRaw.append(item) } else { leftRaw.append(item) }
        }
        if let selected { addSite(selected) }
        let prioritizedArcs = arcPlan.arcs.sorted { a, b in
            let aSel = (a.feat.id == selectedIdx)
            let bSel = (b.feat.id == selectedIdx)
            if aSel != bSel { return aSel }
            return (a.feat.end - a.feat.start) > (b.feat.end - b.feat.start)
        }
        for arc in prioritizedArcs {
            let isRight = cos(arc.midRad) >= 0
            if isRight && rightRaw.count >= maxPerSide { continue }
            if !isRight && leftRaw.count >= maxPerSide { continue }
            let anchor = ptRad(arc.midRad, arc.radius + 3.0)
            let idealY = center.y + sin(arc.midRad) * (outerR + 12.0)
            let item = CircularCallout(
                isSelected: arc.feat.id == selectedIdx,
                label: arc.feat.label,
                inkColor: arc.feat.inkColor,
                anchorPt: anchor,
                kneeR: outerR + 9.0,
                midRad: arc.midRad,
                idealY: idealY,
                finalY: idealY,
                isRight: isRight
            )
            if isRight { rightRaw.append(item) } else { leftRaw.append(item) }
        }

        var lastA = -10.0
        let minAngGap = max(0.10, 0.28 / Double(max(1.0, zoom)))
        for site in sites {
            let a = radFor(site.pos)
            if let selected {
                let gap = abs(a - radFor(selected.pos))
                if min(gap, 2 * .pi - gap) < minAngGap { continue }
            }
            if a - lastA < minAngGap { continue }
            if (cos(a) >= 0 ? rightRaw.count : leftRaw.count) >= maxPerSide { continue }
            addSite(site)
            lastA = a
        }

        let rightCallouts = relaxCircularCallouts(rightRaw, minY: safeMarginY, maxY: height - safeMarginY, minGap: minCalloutGap)
        let leftCallouts = relaxCircularCallouts(leftRaw, minY: safeMarginY, maxY: height - safeMarginY, minGap: minCalloutGap)
        let tickClearance: CGFloat = radius >= 82.0 ? 34.0 : 28.0
        let safeInnerW = max(36.0, (radius - tickClearance) * 1.72)
        let titleLines = fitCenterLines(str(nav.sequence, "name"), maxChars: max(6, Int(safeInnerW / (6.3 * fontScale))))
        let rightLabelX = min(width - 28.0, center.x + outerR + 22.0)
        let leftLabelX = max(28.0, center.x - outerR - 22.0)
        let maxRightLabelW = max(22.0, width - rightLabelX - 10.0)
        let maxLeftLabelW = max(22.0, leftLabelX - 10.0)
        let calloutCharW: CGFloat = 5.9 * fontScale
        let tickDivs = radius >= 210.0 ? 12 : (radius >= 140.0 ? 8 : 4)
        let showSideTicks = radius >= 60.0

        let callouts = (rightCallouts + leftCallouts).sorted { !$0.isSelected && $1.isSelected }
        let activeLabelWidth = selected.map { site in
            ceil((site.label as NSString).size(withAttributes: [.font: NSFont.boldSystemFont(ofSize: 10 * fontScale)]).width) + 10
        } ?? 0
        let activeRightX = min(rightLabelX, width - activeLabelWidth - 3)
        let activeLeftX = max(leftLabelX, activeLabelWidth + 3)
        let reveal: SiteReveal? = {
            guard let viewport, viewport.width > 0, viewport.height > 0, zoom > 1,
                  let site = selected, let item = callouts.last, item.isSelected else { return nil }
            let x = item.isRight ? activeRightX - 3 : activeLeftX + 3 - activeLabelWidth
            let label = CGRect(x: x - center.x, y: item.finalY - center.y - 7 * fontScale,
                               width: activeLabelWidth, height: 14 * fontScale)
            let marker = ptRad(radFor(site.pos), radius)
            return SiteReveal(change: v.focusChange, viewport: viewport, label: label,
                              marker: CGPoint(x: marker.x - center.x, y: marker.y - center.y))
        }()

        return Canvas { ctx, _ in
            func cRad(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi - .pi / 2.0 }
            func cPtRad(_ a: Double, _ r: CGFloat) -> CGPoint {
                CGPoint(x: center.x + cos(a) * r, y: center.y + sin(a) * r)
            }
            func cPt(_ bp: Int, _ r: CGFloat) -> CGPoint { cPtRad(cRad(bp), r) }

            let ringRect = CGRect(x: center.x - radius, y: center.y - radius, width: 2 * radius, height: 2 * radius)
            ctx.stroke(Path(ellipseIn: ringRect), with: .color(.secondary.opacity(0.75)), lineWidth: 2.0)

            // Center plasmid title + length (guaranteed clear of ticks & arcs even at compact radii)
            let rawCenterSub = radius >= 80.0
                ? "\(SequenceFormatting.formattedLength(seqLength)) bp · \(c.t("环状", "circular"))"
                : "\(SequenceFormatting.formattedLength(seqLength)) bp"
            let subFontSize: CGFloat = (radius < 68.0 ? 8.8 : 9.8) * fontScale
            let centerSub = truncateVisual(rawCenterSub, maxWidth: max(safeInnerW + 10.0, radius * 1.35), asciiCharW: subFontSize * 0.56)
            if titleLines.count == 1 {
                ctx.draw(Text(titleLines[0]).font(.system(size: (radius < 68.0 ? 9.8 : 11.0) * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 8.5 * fontScale))
                ctx.draw(Text(centerSub).font(.system(size: subFontSize)).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + 8.5 * fontScale))
            } else {
                ctx.draw(Text(titleLines[0]).font(.system(size: (radius < 68.0 ? 9.5 : 10.5) * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 14.5 * fontScale))
                ctx.draw(Text(titleLines[1]).font(.system(size: (radius < 68.0 ? 9.5 : 10.5) * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 2.0 * fontScale))
                ctx.draw(Text(centerSub).font(.system(size: subFontSize)).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + 12.5 * fontScale))
            }

            if isPartialSelection {
                var selPath = Path()
                selPath.addArc(center: center, radius: radius, startAngle: .radians(cRad(selStart)),
                               endAngle: .radians(cRad(selEnd)), clockwise: false)
                ctx.stroke(selPath, with: .color(Color.accentColor.opacity(0.45)), style: StrokeStyle(lineWidth: 9, lineCap: .butt))
            }

            for m in ed.findMatches.prefix(120) {
                var mPath = Path()
                mPath.addArc(center: center, radius: radius, startAngle: .radians(cRad(m.start)),
                             endAngle: .radians(cRad(m.end)), clockwise: false)
                ctx.stroke(mPath, with: .color(.pink.opacity(0.75)), style: StrokeStyle(lineWidth: 7, lineCap: .butt))
            }

            for reg in ed.templateStructureRegions {
                let rs = num(reg, "start"), re = num(reg, "end")
                if re > rs {
                    var hpPath = Path()
                    hpPath.addArc(center: center, radius: radius - 5.0, startAngle: .radians(cRad(rs)),
                                  endAngle: .radians(cRad(re)), clockwise: false)
                    ctx.stroke(hpPath, with: .color(.orange.opacity(0.8)), style: StrokeStyle(lineWidth: 4, lineCap: .butt))
                }
            }

            // Adaptive interior ticks (4 at 1x, 8 at ~2x, 12 at >=3x) with inward-safe anchors
            for i in 0..<tickDivs {
                let bp = Int((Double(i) / Double(tickDivs)) * n)
                let a = cRad(bp)
                var tick = Path()
                tick.move(to: cPtRad(a, radius - 4))
                tick.addLine(to: cPtRad(a, radius + 3))
                ctx.stroke(tick, with: .color(.secondary.opacity(0.85)), lineWidth: 1)

                let ca = cos(a), sa = sin(a)
                if !showSideTicks && abs(ca) >= 0.25 { continue }
                let anchor: UnitPoint
                let lblPt: CGPoint
                if abs(ca) < 0.25 {
                    anchor = .center
                    lblPt = CGPoint(x: center.x + ca * (radius - 11), y: center.y + sa * (radius - 11.5))
                } else if ca > 0 {
                    anchor = .trailing
                    lblPt = CGPoint(x: center.x + ca * (radius - 7.5), y: center.y + sa * (radius - 7.5))
                } else {
                    anchor = .leading
                    lblPt = CGPoint(x: center.x + ca * (radius - 7.5), y: center.y + sa * (radius - 7.5))
                }
                ctx.draw(Text("\(bp)").font(.system(size: 9.5 * min(1.15, fontScale), design: .monospaced)).foregroundColor(.secondary),
                         at: lblPt, anchor: anchor)
            }

            for site in sites where site.pos != selected?.pos {
                var tick = Path()
                tick.move(to: cPt(site.pos, radius - 2))
                tick.addLine(to: cPt(site.pos, outerR + 3))
                ctx.stroke(tick, with: .color(.purple.opacity(0.55)), lineWidth: 0.9)
            }

            // Exterior greedy-packed feature arcs + crisp directional arrowheads + active selection glow
            for arc in arcPlan.arcs {
                let isSel = (selectedIdx == arc.feat.id)
                var p = Path()
                p.addArc(center: center, radius: arc.radius, startAngle: .radians(arc.startRad),
                         endAngle: .radians(arc.endRad), clockwise: false)
                if isSel {
                    ctx.stroke(p, with: .color(arc.feat.color.opacity(0.32)), style: StrokeStyle(lineWidth: 10.5, lineCap: .round))
                }
                ctx.stroke(p, with: .color(arc.feat.color.opacity(isSel ? 1.0 : 0.88)), style: StrokeStyle(lineWidth: isSel ? 6.2 : 4.8, lineCap: .butt))

                let tipRad = arc.feat.strand >= 0 ? arc.endRad : arc.startRad
                let tipPt = cPtRad(tipRad, arc.radius)
                let dir = arc.feat.strand >= 0 ? 1.0 : -1.0
                let tang = tipRad + dir * (.pi / 2.0)
                let hScale: CGFloat = isSel ? 1.2 : 1.0
                var head = Path()
                head.move(to: CGPoint(x: tipPt.x + cos(tang) * 4.2 * hScale, y: tipPt.y + sin(tang) * 4.2 * hScale))
                head.addLine(to: CGPoint(x: tipPt.x - cos(tang) * 2.5 * hScale + cos(tipRad) * 3.4 * hScale, y: tipPt.y - sin(tang) * 2.5 * hScale + sin(tipRad) * 3.4 * hScale))
                head.addLine(to: CGPoint(x: tipPt.x - cos(tang) * 2.5 * hScale - cos(tipRad) * 3.4 * hScale, y: tipPt.y - sin(tang) * 2.5 * hScale - sin(tipRad) * 3.4 * hScale))
                head.closeSubpath()
                ctx.fill(head, with: .color(arc.feat.color))
            }

            if let selected {
                // Keep the active mark visible over feature arcs, including very short spans.
                let ink = DesignTokens.featureResistanceInk
                let anchor = cPt(selected.pos, outerR + 3)
                var mark = Path()
                mark.move(to: cPt(selected.pos, radius - 3))
                mark.addLine(to: anchor)
                ctx.stroke(mark, with: .color(ink.opacity(0.28)), style: StrokeStyle(lineWidth: 7, lineCap: .round))
                ctx.stroke(mark, with: .color(ink), style: StrokeStyle(lineWidth: 2.6, lineCap: .round))
                ctx.fill(Path(ellipseIn: CGRect(x: anchor.x - 3, y: anchor.y - 3, width: 6, height: 6)), with: .color(ink))
            }

            // Non-overlapping elbow leader-line callouts (radial knee clears outer arcs; WCAG-AA dynamic ink)
            for item in callouts {
                let isSel = item.isSelected
                let isSite = isSel && selected != nil
                let sign: CGFloat = item.isRight ? 1 : -1
                let labelX = item.isRight ? (isSite ? activeRightX : rightLabelX) : (isSite ? activeLeftX : leftLabelX)
                let maxWidth = item.isRight ? maxRightLabelW : maxLeftLabelW
                let knee = cPtRad(item.midRad, item.kneeR)
                let edge = labelX - 3 * sign
                let elbow = sign * min(sign * edge - 3, max(sign * knee.x + 4, sign * labelX - 10))
                var leader = Path()
                leader.move(to: item.anchorPt)
                if sign * knee.x <= sign * elbow { leader.addLine(to: knee) }
                leader.addLine(to: CGPoint(x: elbow, y: item.finalY))
                leader.addLine(to: CGPoint(x: edge, y: item.finalY))
                ctx.stroke(leader, with: .color(item.inkColor.opacity(isSel ? 0.95 : 0.60)), lineWidth: isSel ? 1.8 : 0.95)
                let clipped = isSite ? item.label : truncateVisual(item.label, maxWidth: maxWidth, asciiCharW: calloutCharW)
                if isSel {
                    let pillWidth = isSite ? activeLabelWidth : min(maxWidth + 6, estimatedVisualWidth(clipped, asciiCharW: calloutCharW) + 10)
                    let rect = CGRect(x: item.isRight ? edge : edge - pillWidth, y: item.finalY - 7 * fontScale,
                                      width: pillWidth, height: 14 * fontScale)
                    let pill = Path(roundedRect: rect, cornerRadius: 3.5)
                    ctx.fill(pill, with: .color(DesignTokens.canvasBackground))
                    ctx.fill(pill, with: .color(item.inkColor.opacity(0.14)))
                    ctx.stroke(pill, with: .color(item.inkColor), lineWidth: 1)
                }
                ctx.draw(Text(clipped).font(.system(size: 10 * fontScale, weight: isSel ? .bold : .semibold)).foregroundColor(item.inkColor),
                         at: CGPoint(x: labelX + (isSel ? 2 * sign : 0), y: item.finalY), anchor: item.isRight ? .leading : .trailing)
            }

            func drawOverlayArc(_ s: Int, _ e: Int, _ color: Color, _ lineW: CGFloat, _ rOff: CGFloat) {
                var arc = Path()
                arc.addArc(center: center, radius: radius + rOff, startAngle: .radians(cRad(s)),
                           endAngle: .radians(cRad(e)), clockwise: false)
                ctx.stroke(arc, with: .color(color), style: StrokeStyle(lineWidth: lineW, lineCap: .round))
            }
            if let prod = d.selection["product"] as? Object {
                drawOverlayArc(num(prod, "start"), num(prod, "end"), DesignTokens.statusPass.opacity(0.32), 5.0, -3.5)
            }
            if let fwd = d.selection["forward"] as? Object {
                drawOverlayArc(num(fwd, "start"), num(fwd, "end"), DesignTokens.statusPass, 3.2, -5.5)
            }
            if let rev = d.selection["reverse"] as? Object {
                drawOverlayArc(num(rev, "start"), num(rev, "end"), .red, 3.2, -9.0)
            }
            if let probe = d.selection["probe"] as? Object {
                drawOverlayArc(num(probe, "start"), num(probe, "end"), .purple, 3.0, -2.0)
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
            .help(c.t("缩小图谱 (⌘-)", "Zoom Out (⌘-)"))

            Slider(value: zoomBinding, in: 1.0...5.0, onEditingChanged: { editing in
                if !editing {
                    pan.commitZoomNow()
                }
            })
            .frame(width: 72)

            Button {
                pan.stepZoom(by: 0.25)
            } label: {
                Image(systemName: "plus.magnifyingglass")
            }
            .buttonStyle(.borderless)
            .disabled(pan.zoom >= 5.0)
            .help(c.t("放大图谱 (⌘+)", "Zoom In (⌘+)"))

            Button(String(format: "%.1f×", pan.zoom)) {
                pan.reset()
            }
            .buttonStyle(.plain)
            .font(.system(.callout, design: .monospaced).weight(pan.zoom > 1.0 ? .semibold : .regular))
            .monospacedDigit()
            .foregroundStyle(pan.zoom > 1.0 ? Color.accentColor : Color.secondary)
            .frame(width: 42, alignment: .center)
            .help(c.t("点击恢复 1.0× 并居中 (⌘0)", "Click to reset to 1.0× & center (⌘0)"))

            if isCircular {
                let zoomed = pan.zoom > 1.0
                Picker("", selection: $v.mapDragMode) {
                    Image(systemName: "hand.draw").tag("pan")
                    Image(systemName: "selection.pin.in.out").tag("select")
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 72)
                .disabled(!zoomed)
                .opacity(zoomed ? 1.0 : 0.45)
                .help(!zoomed
                      ? c.t("放大 (>1.0×) 后可切换拖拽平移 / 环状选区模式（1.0× 时可直接拖拽选区）",
                            "Zoom in (>1.0×) to toggle pan vs. arc-select drag modes (drag-select works directly at 1.0×)")
                      : (v.mapDragMode == "pan"
                         ? c.t("当前：拖拽平移图谱（切换右侧图标可拖拽选区）", "Mode: Drag to pan map (switch icon to drag-select arc)")
                         : c.t("当前：拖拽环状选区（切换左侧图标可平移图谱）", "Mode: Drag to select arc (switch icon to pan map)")))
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
    }
}

private final class CircularMapInteractionNSView: NSView {
    var pan: MapPanState?
    var dragMode: String = "pan"
    var onSelectDrag: ((CGPoint, CGSize, CGSize, Bool) -> Void)?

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
        } else {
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

