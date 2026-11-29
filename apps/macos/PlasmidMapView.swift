import AppKit
import Foundation
import SwiftUI

@MainActor struct InteractiveSequenceMap: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var v: SequenceViewerState

    private var seqLength: Int { max(1, num(nav.sequence, "length")) }
    private var isCircular: Bool { str(nav.sequence, "topology") == "circular" }

    private var parsedFeatures: [MapFeatureSpan] {
        let raw = nav.sequence["features"] as? [Object] ?? []
        let palette: [Color] = [.teal, .blue, .indigo, .orange, .pink, .mint]
        var out: [MapFeatureSpan] = []
        for (i, f) in raw.prefix(160).enumerated() {
            for part in (f["segments"] as? [Object] ?? []) {
                if part["ref"] is String { continue }
                let s = num(part, "start"), e = num(part, "end")
                guard s >= 0, e <= seqLength, e > s else { continue }
                let strand = (part["strand"] as? Int) ?? 1
                let fType = str(f, "type")
                let color: Color = fType == "CDS" ? .blue : (fType == "promoter" ? .orange : (fType == "exon" ? .teal : palette[i % palette.count]))
                out.append(MapFeatureSpan(id: out.count, label: featureLabel(f), type: fType, start: s, end: e, strand: strand, color: color))
            }
        }
        return out
    }

    private var sortedUniqueSites: [(enzyme: String, pos: Int)] {
        ed.mapRestrictionSites.compactMap { row -> (String, Int)? in
            guard let pos = (row["cut_positions"] as? [Int])?.first else { return nil }
            return (str(row, "enzyme"), pos)
        }.sorted { $0.1 < $1.1 }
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
        let sites = ed.showMapRestriction ? sortedUniqueSites : []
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
                linearCanvas(canvasW: 860, height: 210)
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
        ed.start = String(feat.start)
        ed.end = String(feat.end)
        ed.reverse = (feat.strand == -1)
        v.pageStart = (feat.start / 2400) * 2400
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
            .font(.caption.bold())
            .lineLimit(1)
            .fixedSize(horizontal: true, vertical: false)
    }

    private func selectFeature(at index: Int) {
        let feats = parsedFeatures
        guard !feats.isEmpty else { return }
        let wrapped = ((index % feats.count) + feats.count) % feats.count
        let feat = feats[wrapped]
        v.selectedFeatureIndex = wrapped
        focusFeature(feat)
        c.inspectRangeQuietly()
    }

    private func stepSelectedFeature(delta: Int) {
        let feats = parsedFeatures
        guard !feats.isEmpty else { return }
        let base = v.selectedFeatureIndex ?? (delta >= 0 ? -1 : 0)
        selectFeature(at: base + delta)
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
            guard v.selectedFeatureIndex != nil else { return event }
            if code == 53 {
                if !v.showExpandedMap {
                    v.selectedFeatureIndex = nil
                    return nil
                }
                return event
            }
            stepSelectedFeature(delta: code == 123 ? -1 : 1)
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
    private var mapControlsGroup: some View {
        mapZoomControls
        Button {
            v.showExpandedMap = true
        } label: {
            Image(systemName: "arrow.up.left.and.arrow.down.right")
        }
        .controlSize(.small)
        .fixedSize()
        .disabled(c.sid.isEmpty)
        .help(c.t("大图窗口查看细节", "Open Enlarged Map View"))

        Toggle(c.t("单切限制酶", "Unique Cutters"), isOn: $ed.showMapRestriction)
            .toggleStyle(.checkbox)
            .font(.caption)
            .fixedSize()
            .onChange(of: ed.showMapRestriction) { _, enabled in
                if enabled && ed.mapRestrictionSites.isEmpty && !c.sid.isEmpty {
                    c.work(c.t("扫描单切限制酶", "Scan unique cutters")) { try await c.loadUniqueCuttersForMap() }
                }
            }
        Button(c.t("设为目标", "Set Target")) {
            d.useTarget = true
            c.status = c.t("已将选区 [\(ed.start), \(ed.end)) 设为引物设计目标区",
                           "Set target region to [\(ed.start), \(ed.end)) for primer design")
        }.controlSize(.small).fixedSize(horizontal: true, vertical: false).disabled(c.sid.isEmpty)
        Menu(c.t("导出图谱", "Export Map")) {
            Button(c.t("导出高清矢量 SVG…", "Export Vector SVG…")) { exportMapSVG() }
            Button(c.t("导出论文级 PDF…", "Export Vector PDF…")) { exportMapPDF() }
        }.controlSize(.small).fixedSize(horizontal: true, vertical: false).disabled(c.sid.isEmpty)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            mapHeaderBar
                .zIndex(2)
            if isCircular {
                circularMap
                    .frame(height: 278)
                    .clipped()
                    .zIndex(0)
            } else {
                linearMap
                    .frame(height: 186)
                    .clipped()
                    .zIndex(0)
            }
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
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
        .onAppear { installFeatureKeyMonitor() }
        .onDisappear { removeFeatureKeyMonitor() }
        .onChange(of: c.sid) { _, _ in
            v.hoveredInfo = ""
            v.selectedFeatureIndex = nil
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
                    .toggleStyle(.checkbox).font(.caption).fixedSize()
                Menu(c.t("导出图谱", "Export")) {
                    Button(c.t("导出高清矢量 SVG…", "Export Vector SVG…")) { exportMapSVG() }
                    Button(c.t("导出论文级 PDF…", "Export Vector PDF…")) { exportMapPDF() }
                }.controlSize(.small).fixedSize()
                Button(c.t("关闭", "Close")) { v.showExpandedMap = false }
                    .keyboardShortcut(.cancelAction)
                    .fixedSize()
            }
            .zIndex(2)
            Divider()
            if isCircular {
                circularMap
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 8))
                    .clipped()
                    .zIndex(0)
            } else {
                linearMap
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 8))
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
    }

    private var mapHeaderBar: some View {
        // Fixed 2-row header so changing hovered/selected feature names or zoom level
        // NEVER flips between 1-row and 2-row layout and shifts the map vertically.
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                mapTitleText
                Spacer(minLength: 6)
                Text(v.hoveredInfo.isEmpty ? " " : v.hoveredInfo)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .help(v.hoveredInfo)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    mapControlsGroup
                }
            }
        }
    }

    private var hairpinBanner: some View {
        HStack(spacing: 8) {
            Label(
                c.t("已标出模板高稳定发夹区：\(ed.templateStructureRegions.count) 处",
                    "Highlighted template hairpin regions: \(ed.templateStructureRegions.count)"),
                systemImage: "waveform.path.ecg"
            ).font(.caption2).foregroundStyle(.orange)
            Spacer()
            Button(c.t("清除高亮", "Clear")) { ed.templateStructureRegions = [] }.controlSize(.mini)
        }
    }

    private var featuresRibbon: some View {
        let feats = Array(parsedFeatures.prefix(80))
        return HStack(spacing: 6) {
            HStack(spacing: 3) {
                Button {
                    stepSelectedFeature(delta: -1)
                } label: {
                    Image(systemName: "chevron.left")
                }
                .controlSize(.mini)
                .buttonStyle(.bordered)
                .help(c.t("上一个特征 (←)", "Previous feature (←)"))

                Button {
                    stepSelectedFeature(delta: 1)
                } label: {
                    Image(systemName: "chevron.right")
                }
                .controlSize(.mini)
                .buttonStyle(.bordered)
                .help(c.t("下一个特征 (→)", "Next feature (→)"))

                if let sel = v.selectedFeatureIndex, sel < feats.count {
                    Text("\(sel + 1)/\(feats.count)")
                        .font(.system(.caption2, design: .monospaced).bold())
                        .monospacedDigit()
                        .foregroundStyle(Color.accentColor)
                        .lineLimit(1)
                        .frame(minWidth: 42, alignment: .center)
                } else {
                    Text(c.t("特征:", "Features:"))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .frame(minWidth: 42, alignment: .center)
                }
            }
            .fixedSize()

            ScrollViewReader { proxy in
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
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
        .controlSize(.mini)
        .tint(feat.color)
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
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 5) {
                Text(c.t("单切酶位点：", "Unique cutters:")).font(.caption2).foregroundStyle(.purple)
                ForEach(Array(sortedUniqueSites.prefix(28).enumerated()), id: \.offset) { _, site in
                    Button("\(site.enzyme) (\(site.pos))") {
                        ed.start = String(max(0, site.pos - 3))
                        ed.end = String(min(seqLength, site.pos + 3))
                        v.pageStart = (site.pos / 2400) * 2400
                        v.hoveredInfo = c.t("单切限制酶 \(site.enzyme) @ \(site.pos) bp", "Unique cutter \(site.enzyme) @ \(site.pos) bp")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .tint(.purple)
                    .contextMenu {
                        Button(c.t("设为双酶切克隆 5′ 酶", "Set as 5′ Restriction Cloning Enzyme")) { assignRestrictionEnzyme(site.enzyme, asFivePrime: true) }
                        Button(c.t("设为双酶切克隆 3′ 酶", "Set as 3′ Restriction Cloning Enzyme")) { assignRestrictionEnzyme(site.enzyme, asFivePrime: false) }
                        Button(c.t("加入虚拟酶切电泳", "Add to Virtual Digest Gel")) { addEnzymeToVirtualDigest(site.enzyme) }
                    }
                }
            }
        }
    }

    private struct LinearFeatureLayout {
        let feat: MapFeatureSpan
        let x1: CGFloat
        let x2: CGFloat
        let y: CGFloat
        let labelInside: Bool
        let drawLabel: Bool
        let labelX: CGFloat
    }

    private struct CircularArcLayout {
        let feat: MapFeatureSpan
        let radius: CGFloat
        let startRad: Double
        let endRad: Double
        let midRad: Double
    }

    private struct CircularCallout {
        let featureID: Int?
        let label: String
        let color: Color
        let anchorPt: CGPoint
        let kneeR: CGFloat
        let midRad: Double
        let idealY: CGFloat
        var finalY: CGFloat
        let isRight: Bool
    }

    private func layoutLinearFeatures(pad: CGFloat, usable: CGFloat, canvasW: CGFloat, backboneY: CGFloat) -> [LinearFeatureLayout] {
        let n = Double(seqLength)
        func xFor(_ bp: Int) -> CGFloat { pad + CGFloat(Double(bp) / n) * usable }
        let sorted = parsedFeatures.sorted { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }
        let laneCount = 3
        var laneEnds = Array(repeating: CGFloat(-1_000_000), count: laneCount)
        let baseY = backboneY + 46.0
        let pitch: CGFloat = 27.0
        var placed: [LinearFeatureLayout] = []
        placed.reserveCapacity(sorted.count)

        for feat in sorted {
            let x1 = xFor(feat.start)
            let x2 = max(x1 + 5, xFor(feat.end))
            let barW = x2 - x1
            let estLabelW = CGFloat(min(feat.label.count, 26)) * 5.6 + 8.0
            let inside = barW >= estLabelW + 14.0
            let rawCenter = (x1 + x2) / 2.0
            let labelX = min(max(rawCenter, pad + estLabelW / 2.0), canvasW - pad - estLabelW / 2.0)
            let occLeft = inside ? x1 : min(x1, labelX - estLabelW / 2.0)
            let occRight = inside ? x2 : max(x2, labelX + estLabelW / 2.0)

            var chosen = -1
            for lane in 0..<laneCount {
                if occLeft >= laneEnds[lane] + 8.0 {
                    chosen = lane
                    break
                }
            }
            var drawLabel = true
            if chosen == -1 {
                chosen = (0..<laneCount).min(by: { laneEnds[$0] < laneEnds[$1] }) ?? 0
                drawLabel = inside || (occLeft >= laneEnds[chosen] + 3.0)
            }
            let effectiveRight = drawLabel ? occRight : x2
            laneEnds[chosen] = max(laneEnds[chosen], effectiveRight)
            placed.append(LinearFeatureLayout(
                feat: feat,
                x1: x1,
                x2: x2,
                y: baseY + CGFloat(chosen) * pitch,
                labelInside: inside,
                drawLabel: drawLabel,
                labelX: inside ? rawCenter : labelX
            ))
        }
        return placed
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

    private func linearCanvas(canvasW: CGFloat, height: CGFloat) -> some View {
        let pad: CGFloat = 20
        let usable = max(1, canvasW - 2 * pad)
        let backboneY: CGFloat = 56
        let featureLayouts = layoutLinearFeatures(pad: pad, usable: usable, canvasW: canvasW, backboneY: backboneY)

        return Canvas { ctx, size in
            let n = Double(seqLength)
            func xFor(_ bp: Int) -> CGFloat { pad + CGFloat(Double(bp) / n) * usable }

            if isPartialSelection && selEnd > selStart {
                let rx = xFor(selStart), rw = max(2, xFor(selEnd) - rx)
                ctx.fill(Path(CGRect(x: rx, y: 10, width: rw, height: size.height - 18)), with: .color(.yellow.opacity(0.22)))
            }

            for m in ed.findMatches.prefix(160) {
                let rx = xFor(m.start), rw = max(3, xFor(m.end) - rx)
                ctx.fill(Path(CGRect(x: rx, y: backboneY - 9, width: rw, height: 18)), with: .color(.pink.opacity(0.42)))
            }

            for reg in ed.templateStructureRegions {
                let rs = num(reg, "start"), re = num(reg, "end")
                if re > rs {
                    let rx = xFor(rs), rw = max(3, xFor(re) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 19, width: rw, height: 12)), with: .color(.orange.opacity(0.36)))
                    ctx.stroke(Path(CGRect(x: rx, y: backboneY - 19, width: rw, height: 12)), with: .color(.orange), lineWidth: 1)
                }
            }

            var line = Path()
            line.move(to: CGPoint(x: pad, y: backboneY))
            line.addLine(to: CGPoint(x: size.width - pad, y: backboneY))
            ctx.stroke(line, with: .color(.secondary), lineWidth: 1.6)

            let tickCount = max(4, min(18, Int(canvasW / 90)))
            var lastTickX: CGFloat = -100
            for i in 0...tickCount {
                let bp = Int((Double(i) / Double(tickCount)) * n)
                let x = xFor(bp)
                var tick = Path()
                tick.move(to: CGPoint(x: x, y: backboneY - 4))
                tick.addLine(to: CGPoint(x: x, y: backboneY + 4))
                ctx.stroke(tick, with: .color(.secondary.opacity(0.75)), lineWidth: 1)
                if x - lastTickX >= 40 || i == tickCount {
                    ctx.draw(Text("\(bp)").font(.system(size: 9, design: .monospaced)).foregroundColor(.secondary),
                             at: CGPoint(x: x, y: backboneY + 13))
                    lastTickX = x
                }
            }

            if ed.showMapRestriction {
                var rowRightEdge: [CGFloat] = [-100, -100]
                for (enz, pos) in sortedUniqueSites.prefix(60) {
                    let x = xFor(pos)
                    var cut = Path()
                    cut.move(to: CGPoint(x: x, y: backboneY - 14))
                    cut.addLine(to: CGPoint(x: x, y: backboneY))
                    ctx.stroke(cut, with: .color(.purple.opacity(0.75)), lineWidth: 1)
                    let estW = CGFloat(enz.count) * 5.2 + 8.0
                    let leftX = x - estW / 2.0
                    let chosenRow: Int? = leftX >= rowRightEdge[0] + 4 ? 0 : (leftX >= rowRightEdge[1] + 4 ? 1 : nil)
                    if let r = chosenRow {
                        let y: CGFloat = (r == 0) ? 14.0 : 26.0
                        ctx.draw(Text(enz).font(.system(size: 8.2, weight: .semibold)).foregroundColor(.purple),
                                 at: CGPoint(x: min(max(x, pad + estW / 2), size.width - pad - estW / 2), y: y))
                        rowRightEdge[r] = x + estW / 2.0
                    }
                }
            }

            for item in featureLayouts {
                let feat = item.feat
                let x1 = item.x1, x2 = item.x2, y = item.y
                let w = max(5, x2 - x1)
                let arrowHead = min(8, w * 0.35)
                let halfH: CGFloat = 6.5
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
                ctx.fill(arrow, with: .color(feat.color.opacity(isSelFeat ? 1.0 : 0.84)))
                if isSelFeat {
                    ctx.stroke(arrow, with: .color(.primary), lineWidth: 2.0)
                }
                if item.drawLabel {
                    let display = feat.label.count > 26 ? String(feat.label.prefix(25)) + "…" : feat.label
                    if item.labelInside {
                        ctx.draw(Text(display).font(.system(size: 8.5, weight: .bold)).foregroundColor(.white),
                                 at: CGPoint(x: item.labelX, y: y))
                    } else {
                        ctx.draw(Text(display).font(.system(size: isSelFeat ? 9.2 : 8.5, weight: isSelFeat ? .bold : .semibold)).foregroundColor(feat.color),
                                 at: CGPoint(x: item.labelX, y: y - 12.5))
                    }
                }
            }

            if let prod = d.selection["product"] as? Object {
                let ps = num(prod, "start"), pe = num(prod, "end")
                if pe > ps {
                    let rx = xFor(ps), rw = max(2, xFor(pe) - rx)
                    ctx.fill(Path(CGRect(x: rx, y: backboneY - 11, width: rw, height: 6)), with: .color(.green.opacity(0.35)))
                }
            }
            if let fwd = d.selection["forward"] as? Object {
                let x1 = xFor(num(fwd, "start")), x2 = max(x1 + 6, xFor(num(fwd, "end")))
                var p = Path()
                p.move(to: CGPoint(x: x1, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2, y: backboneY - 14))
                p.addLine(to: CGPoint(x: x2 - 4, y: backboneY - 17))
                ctx.stroke(p, with: .color(.green), lineWidth: 2.2)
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

    private var linearMap: some View {
        LinearMapZoomContainer(
            c: c,
            ed: ed,
            v: v,
            pan: v.mapPan,
            seqLength: seqLength,
            canvasBuilder: { canvasW in linearCanvas(canvasW: canvasW, height: 182) }
        )
        .accessibilityLabel(c.t("可缩放拖拽选区的交互式线性序列图谱", "Interactive zoomable linear sequence map"))
    }

    private func circularCanvas(width: CGFloat, height: CGFloat, zoom: CGFloat = 1.0) -> some View {
        let center = CGPoint(x: width / 2.0, y: height / 2.0)
        let maxRByH = height / 2.0 - 44.0
        let maxRByW = width * 0.25
        let radiusCap = max(94.0 * max(1.0, zoom), height * 0.36)
        let radius = max(50.0, min(radiusCap, min(maxRByH, maxRByW)))
        let fontScale = min(1.35, 1.0 + max(0.0, zoom - 1.0) * 0.14)
        let n = Double(seqLength)
        let arcPlan = layoutCircularArcs(radius: radius)
        let outerR = arcPlan.maxOuterR
        let minCalloutGap = 13.5 * fontScale
        let maxPerSide = max(4, min(28, Int((height - 26.0) / minCalloutGap)))
        let selectedIdx = v.selectedFeatureIndex

        func radFor(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi - .pi / 2.0 }
        func ptRad(_ a: Double, _ r: CGFloat) -> CGPoint {
            CGPoint(x: center.x + cos(a) * r, y: center.y + sin(a) * r)
        }
        func pt(_ bp: Int, _ r: CGFloat) -> CGPoint { ptRad(radFor(bp), r) }

        // Build non-overlapping callouts for left & right hemispheres (selected feature always prioritized)
        var rightRaw: [CircularCallout] = []
        var leftRaw: [CircularCallout] = []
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
                featureID: arc.feat.id,
                label: arc.feat.label,
                color: arc.feat.color,
                anchorPt: anchor,
                kneeR: outerR + 9.0,
                midRad: arc.midRad,
                idealY: idealY,
                finalY: idealY,
                isRight: isRight
            )
            if isRight { rightRaw.append(item) } else { leftRaw.append(item) }
        }

        if ed.showMapRestriction {
            var lastA = -10.0
            let minAngGap = max(0.10, 0.28 / Double(max(1.0, zoom)))
            for (enz, pos) in sortedUniqueSites.prefix(60) {
                let a = radFor(pos)
                if a - lastA < minAngGap { continue }
                let isRight = cos(a) >= 0
                if isRight && rightRaw.count >= maxPerSide { continue }
                if !isRight && leftRaw.count >= maxPerSide { continue }
                let anchor = ptRad(a, outerR + 3.0)
                let idealY = center.y + sin(a) * (outerR + 16.0)
                let item = CircularCallout(
                    featureID: nil,
                    label: "\(enz) (\(pos))",
                    color: .purple,
                    anchorPt: anchor,
                    kneeR: outerR + 11.0,
                    midRad: a,
                    idealY: idealY,
                    finalY: idealY,
                    isRight: isRight
                )
                if isRight { rightRaw.append(item) } else { leftRaw.append(item) }
                lastA = a
            }
        }

        let rightCallouts = relaxCircularCallouts(rightRaw, minY: 14.0, maxY: height - 14.0, minGap: minCalloutGap)
        let leftCallouts = relaxCircularCallouts(leftRaw, minY: 14.0, maxY: height - 14.0, minGap: minCalloutGap)
        let safeInnerW = max(56.0, (radius - 33.0) * 1.8)
        let titleLines = fitCenterLines(str(nav.sequence, "name"), maxChars: Int(safeInnerW / (6.3 * fontScale)))
        let rightLabelX = min(width - 14.0, center.x + outerR + 22.0)
        let leftLabelX = max(14.0, center.x - outerR - 22.0)
        let maxRightChars = max(8, Int((width - rightLabelX - 10.0) / (5.2 * fontScale)))
        let maxLeftChars = max(8, Int((leftLabelX - 10.0) / (5.2 * fontScale)))
        let tickDivs = radius >= 210.0 ? 12 : (radius >= 140.0 ? 8 : 4)

        return Canvas { ctx, _ in
            func cRad(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi - .pi / 2.0 }
            func cPtRad(_ a: Double, _ r: CGFloat) -> CGPoint {
                CGPoint(x: center.x + cos(a) * r, y: center.y + sin(a) * r)
            }
            func cPt(_ bp: Int, _ r: CGFloat) -> CGPoint { cPtRad(cRad(bp), r) }

            let ringRect = CGRect(x: center.x - radius, y: center.y - radius, width: 2 * radius, height: 2 * radius)
            ctx.stroke(Path(ellipseIn: ringRect), with: .color(.secondary.opacity(0.75)), lineWidth: 2.0)

            // Center plasmid title + length (guaranteed clear of ticks & arcs)
            if titleLines.count == 1 {
                ctx.draw(Text(titleLines[0]).font(.system(size: 10.5 * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 8.5 * fontScale))
                ctx.draw(Text("\(seqLength) bp · circular").font(.system(size: 9.0 * fontScale)).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + 8.5 * fontScale))
            } else {
                ctx.draw(Text(titleLines[0]).font(.system(size: 10.0 * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 14.5 * fontScale))
                ctx.draw(Text(titleLines[1]).font(.system(size: 10.0 * fontScale, weight: .bold)),
                         at: CGPoint(x: center.x, y: center.y - 2.0 * fontScale))
                ctx.draw(Text("\(seqLength) bp · circular").font(.system(size: 8.8 * fontScale)).foregroundColor(.secondary),
                         at: CGPoint(x: center.x, y: center.y + 12.5 * fontScale))
            }

            if isPartialSelection {
                var selPath = Path()
                selPath.addArc(center: center, radius: radius, startAngle: .radians(cRad(selStart)),
                               endAngle: .radians(cRad(selEnd)), clockwise: false)
                ctx.stroke(selPath, with: .color(.yellow.opacity(0.5)), style: StrokeStyle(lineWidth: 9, lineCap: .butt))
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
                ctx.draw(Text("\(bp)").font(.system(size: 7.5 * min(1.2, fontScale), design: .monospaced)).foregroundColor(.secondary),
                         at: lblPt, anchor: anchor)
            }

            if ed.showMapRestriction {
                for (_, pos) in sortedUniqueSites.prefix(60) {
                    var tick = Path()
                    tick.move(to: cPt(pos, radius - 2))
                    tick.addLine(to: cPt(pos, outerR + 3))
                    ctx.stroke(tick, with: .color(.purple.opacity(0.55)), lineWidth: 0.9)
                }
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

            // Non-overlapping elbow leader-line callouts (right & left hemispheres)
            for item in rightCallouts {
                let isSel = (item.featureID != nil && item.featureID == selectedIdx)
                let kneePt = cPtRad(item.midRad, item.kneeR)
                let elbowX = max(kneePt.x + 5.0, rightLabelX - 10.0)
                var leader = Path()
                leader.move(to: item.anchorPt)
                leader.addLine(to: CGPoint(x: elbowX, y: item.finalY))
                leader.addLine(to: CGPoint(x: rightLabelX - 3.0, y: item.finalY))
                ctx.stroke(leader, with: .color(item.color.opacity(isSel ? 0.95 : 0.55)), lineWidth: isSel ? 1.8 : 0.9)
                let clipped = item.label.count > maxRightChars ? String(item.label.prefix(max(4, maxRightChars - 1))) + "…" : item.label
                if isSel {
                    let estW = CGFloat(clipped.count) * 5.6 * fontScale + 10.0
                    let pill = CGRect(x: rightLabelX - 3.0, y: item.finalY - 6.5 * fontScale, width: estW, height: 13.0 * fontScale)
                    ctx.fill(Path(roundedRect: pill, cornerRadius: 3.5), with: .color(item.color.opacity(0.18)))
                    ctx.stroke(Path(roundedRect: pill, cornerRadius: 3.5), with: .color(item.color), lineWidth: 1.0)
                }
                ctx.draw(Text(clipped).font(.system(size: 8.5 * fontScale, weight: isSel ? .bold : .semibold)).foregroundColor(item.color),
                         at: CGPoint(x: rightLabelX + (isSel ? 2.0 : 0.0), y: item.finalY), anchor: .leading)
            }
            for item in leftCallouts {
                let isSel = (item.featureID != nil && item.featureID == selectedIdx)
                let kneePt = cPtRad(item.midRad, item.kneeR)
                let elbowX = min(kneePt.x - 5.0, leftLabelX + 10.0)
                var leader = Path()
                leader.move(to: item.anchorPt)
                leader.addLine(to: CGPoint(x: elbowX, y: item.finalY))
                leader.addLine(to: CGPoint(x: leftLabelX + 3.0, y: item.finalY))
                ctx.stroke(leader, with: .color(item.color.opacity(isSel ? 0.95 : 0.55)), lineWidth: isSel ? 1.8 : 0.9)
                let clipped = item.label.count > maxLeftChars ? String(item.label.prefix(max(4, maxLeftChars - 1))) + "…" : item.label
                if isSel {
                    let estW = CGFloat(clipped.count) * 5.6 * fontScale + 10.0
                    let pill = CGRect(x: leftLabelX - estW + 3.0, y: item.finalY - 6.5 * fontScale, width: estW, height: 13.0 * fontScale)
                    ctx.fill(Path(roundedRect: pill, cornerRadius: 3.5), with: .color(item.color.opacity(0.18)))
                    ctx.stroke(Path(roundedRect: pill, cornerRadius: 3.5), with: .color(item.color), lineWidth: 1.0)
                }
                ctx.draw(Text(clipped).font(.system(size: 8.5 * fontScale, weight: isSel ? .bold : .semibold)).foregroundColor(item.color),
                         at: CGPoint(x: leftLabelX - (isSel ? 2.0 : 0.0), y: item.finalY), anchor: .trailing)
            }

            func drawOverlayArc(_ s: Int, _ e: Int, _ color: Color, _ lineW: CGFloat, _ rOff: CGFloat) {
                var arc = Path()
                arc.addArc(center: center, radius: radius + rOff, startAngle: .radians(cRad(s)),
                           endAngle: .radians(cRad(e)), clockwise: false)
                ctx.stroke(arc, with: .color(color), style: StrokeStyle(lineWidth: lineW, lineCap: .round))
            }
            if let prod = d.selection["product"] as? Object {
                drawOverlayArc(num(prod, "start"), num(prod, "end"), .green.opacity(0.35), 5.0, -3.5)
            }
            if let fwd = d.selection["forward"] as? Object {
                drawOverlayArc(num(fwd, "start"), num(fwd, "end"), .green, 3.2, -5.5)
            }
            if let rev = d.selection["reverse"] as? Object {
                drawOverlayArc(num(rev, "start"), num(rev, "end"), .red, 3.2, -9.0)
            }
            if let probe = d.selection["probe"] as? Object {
                drawOverlayArc(num(probe, "start"), num(probe, "end"), .purple, 3.0, -2.0)
            }
        }
        .frame(width: width, height: height)
    }

    private var circularMap: some View {
        GeometryReader { geo in
            let baseW = max(geo.size.width, 360)
            let baseH = max(geo.size.height, 274)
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
                        circularCanvas(width: baseW * rZoom, height: baseH * rZoom, zoom: rZoom)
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
            .controlSize(.small)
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
            .controlSize(.small)
            .disabled(pan.zoom >= 5.0)
            .help(c.t("放大图谱 (⌘+)", "Zoom In (⌘+)"))

            Button(String(format: "%.1f×", pan.zoom)) {
                pan.reset()
            }
            .buttonStyle(.plain)
            .font(.system(.caption2, design: .monospaced).weight(pan.zoom > 1.0 ? .semibold : .regular))
            .monospacedDigit()
            .foregroundStyle(pan.zoom > 1.0 ? Color.accentColor : Color.secondary)
            .frame(width: 34, alignment: .center)
            .help(c.t("点击恢复 1.0× 并居中 (⌘0)", "Click to reset to 1.0× & center (⌘0)"))

            if isCircular {
                let zoomed = pan.zoom > 1.0
                Picker("", selection: $v.mapDragMode) {
                    Image(systemName: "hand.draw").tag("pan")
                    Image(systemName: "selection.pin.in.out").tag("select")
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 58)
                .controlSize(.mini)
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
    let canvasBuilder: (CGFloat) -> Content

    var body: some View {
        GeometryReader { geo in
            let baseW = max(geo.size.width, 320)
            let canvasW = baseW * CGFloat(max(1.0, pan.zoom))
            ScrollView(.horizontal) {
                canvasBuilder(canvasW)
                    .contentShape(Rectangle())
                    .gesture(
                        DragGesture(minimumDistance: 0)
                            .onChanged { val in
                                let pad: CGFloat = 20
                                let usable = max(1, canvasW - 2 * pad)
                                let bp = Int(round(min(max(0, (val.location.x - pad) / usable), 1.0) * Double(seqLength)))
                                if v.dragAnchor == nil { v.dragAnchor = bp }
                                let a = min(v.dragAnchor ?? bp, bp)
                                let b = max(v.dragAnchor ?? bp, bp)
                                if b > a {
                                    let newS = String(a)
                                    let newE = String(b)
                                    if ed.start != newS || ed.end != newE {
                                        ed.start = newS
                                        ed.end = newE
                                        v.hoveredInfo = c.t("选区 [\(a), \(b)) · \(b - a) bp", "Selection [\(a), \(b)) · \(b - a) bp")
                                    }
                                }
                            }
                            .onEnded { _ in v.dragAnchor = nil }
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
        let baseW = max(bounds.width, 360)
        let baseH = max(bounds.height, 274)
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

