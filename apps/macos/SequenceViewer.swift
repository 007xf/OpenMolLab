import AppKit
import Foundation
import SwiftUI

let geneticCodeTable1: [String: Character] = [
    "TTT": "F", "TTC": "F", "TTA": "L", "TTG": "L",
    "CTT": "L", "CTC": "L", "CTA": "L", "CTG": "L",
    "ATT": "I", "ATC": "I", "ATA": "I", "ATG": "M",
    "GTT": "V", "GTC": "V", "GTA": "V", "GTG": "V",
    "TCT": "S", "TCC": "S", "TCA": "S", "TCG": "S",
    "CCT": "P", "CCC": "P", "CCA": "P", "CCG": "P",
    "ACT": "T", "ACC": "T", "ACA": "T", "ACG": "T",
    "GCT": "A", "GCC": "A", "GCA": "A", "GCG": "A",
    "TAT": "Y", "TAC": "Y", "TAA": "*", "TAG": "*",
    "CAT": "H", "CAC": "H", "CAA": "Q", "CAG": "Q",
    "AAT": "N", "AAC": "N", "AAA": "K", "AAG": "K",
    "GAT": "D", "GAC": "D", "GAA": "E", "GAG": "E",
    "TGT": "C", "TGC": "C", "TGA": "*", "TGG": "W",
    "CGT": "R", "CGC": "R", "CGA": "R", "CGG": "R",
    "AGT": "S", "AGC": "S", "AGA": "R", "AGG": "R",
    "GGT": "G", "GGC": "G", "GGA": "G", "GGG": "G",
]

private let iupacRegexMap: [Character: String] = [
    "A": "A", "C": "C", "G": "G", "T": "T", "U": "T",
    "R": "[AG]", "Y": "[CT]", "S": "[GC]", "W": "[AT]",
    "K": "[GT]", "M": "[AC]", "B": "[CGT]", "D": "[AGT]",
    "H": "[ACT]", "V": "[ACG]", "N": "[ACGT]",
]

func complementBase(_ ch: Character) -> Character {
    switch ch {
    case "A": return "T"
    case "T", "U": return "A"
    case "C": return "G"
    case "G": return "C"
    case "R": return "Y"
    case "Y": return "R"
    case "S": return "S"
    case "W": return "W"
    case "K": return "M"
    case "M": return "K"
    case "B": return "V"
    case "V": return "B"
    case "D": return "H"
    case "H": return "D"
    default: return "N"
    }
}

func reverseComplement(_ s: String) -> String {
    String(s.uppercased().reversed().map(complementBase))
}

func translateSlice(_ chars: [Character], reverseStrand: Bool) -> String {
    let oriented = reverseStrand ? chars.reversed().map(complementBase) : chars
    var aa = ""
    var i = 0
    while i + 2 < oriented.count {
        let codon = String([oriented[i], oriented[i + 1], oriented[i + 2]])
        aa.append(geneticCodeTable1[codon] ?? "X")
        i += 3
    }
    return aa
}

func featureLabel(_ feature: Object) -> String {
    let quals = feature["qualifiers"] as? Object ?? [:]
    for key in ["label", "gene", "product", "note"] {
        if let vals = quals[key] as? [String], let first = vals.first, !first.isEmpty {
            return String(first.prefix(24))
        }
    }
    return str(feature, "type")
}

struct MapFeatureSpan: Identifiable {
    let id: Int
    let label: String
    let type: String
    let start: Int
    let end: Int
    let strand: Int
    let color: Color
}

@MainActor final class MapRenderState: ObservableObject {
    @Published var renderedZoom: Double = 1.0
}

@MainActor final class MapPanState: ObservableObject {
    @Published var zoom: Double = 1.0
    @Published var settledZoom: Double = 1.0
    @Published var offset: CGSize = .zero
    weak var renderState: MapRenderState?
    private var settleTask: Task<Void, Never>?

    func setLiveZoom(_ raw: Double, debounceCommit: Bool = true) {
        let clamped = min(5.0, max(1.0, raw))
        let prev = max(1.0, zoom)
        if clamped <= 1.001 {
            zoom = 1.0
            if offset != .zero { offset = .zero }
        } else {
            let ratio = CGFloat(clamped / prev)
            zoom = clamped
            if offset != .zero {
                offset = CGSize(width: offset.width * ratio, height: offset.height * ratio)
            }
        }
        if debounceCommit {
            scheduleSettle()
        }
    }

    func commitZoomNow() {
        settleTask?.cancel()
        settleTask = nil
        let target = zoom <= 1.001 ? 1.0 : zoom
        if zoom != target { zoom = target }
        if target <= 1.0 && offset != .zero { offset = .zero }
        if settledZoom != target {
            settledZoom = target
        }
        if let rs = renderState, rs.renderedZoom != target {
            rs.renderedZoom = target
        }
    }

    func setDiscreteZoom(_ raw: Double) {
        setLiveZoom(raw, debounceCommit: false)
        commitZoomNow()
    }

    func stepZoom(by delta: Double) {
        let stepped = ((zoom + delta) * 4.0).rounded() / 4.0
        setDiscreteZoom(stepped)
    }

    func reset() {
        settleTask?.cancel()
        settleTask = nil
        if zoom != 1.0 { zoom = 1.0 }
        if settledZoom != 1.0 { settledZoom = 1.0 }
        if offset != .zero { offset = .zero }
        if let rs = renderState, rs.renderedZoom != 1.0 {
            rs.renderedZoom = 1.0
        }
    }

    private func scheduleSettle() {
        settleTask?.cancel()
        settleTask = Task {
            try? await Task.sleep(nanoseconds: 120_000_000)
            guard !Task.isCancelled else { return }
            commitZoomNow()
        }
    }
}

@MainActor final class SequenceViewerState: ObservableObject {
    @Published var dragAnchor: Int?
    @Published var hoveredInfo = ""
    @Published var basesPerRow = 60
    @Published var pageStart = 0
    @Published var selectedFeatureIndex: Int?
    @Published var showExpandedMap = false
    @Published var mapDragMode: String = "pan" // "pan" (default when zoomed) or "select"
    let mapPan = MapPanState()
    let mapRender = MapRenderState()
    var pinchStartZoom: CGFloat?
    var seqDragAnchor: Int?
    var keyMonitor: Any?

    init() {
        mapPan.renderState = mapRender
    }

    func resetPan() {
        mapPan.reset()
    }
}

// MARK: - Cmd+F Inline Sequence Search Engine & Bar (DNA / IUPAC Motif / 6-Frame AA)

enum SequenceSearchEngine {
    static func search(sequence: String, query: String, mode: String, cap: Int = 500) -> [SequenceSearchMatch] {
        let seq = sequence.uppercased().replacingOccurrences(of: "U", with: "T")
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard !seq.isEmpty, !q.isEmpty else { return [] }

        var hits: [SequenceSearchMatch] = []
        if mode == "aa" {
            let chars = Array(seq)
            let n = chars.count
            // +1, +2, +3 frames
            for frame in 0..<3 {
                var aaChars: [Character] = []
                var pos = frame
                while pos + 2 < n {
                    aaChars.append(geneticCodeTable1[String([chars[pos], chars[pos + 1], chars[pos + 2]])] ?? "X")
                    pos += 3
                }
                let protein = String(aaChars)
                var searchRange = protein.startIndex..<protein.endIndex
                while hits.count < cap, let r = protein.range(of: q, range: searchRange) {
                    let aaIdx = protein.distance(from: protein.startIndex, to: r.lowerBound)
                    let s = frame + aaIdx * 3
                    let e = s + q.count * 3
                    hits.append(SequenceSearchMatch(id: hits.count, start: s, end: e, strand: 1, frame: frame + 1, matchedText: q))
                    let nextIdx = protein.index(after: r.lowerBound)
                    if nextIdx < protein.endIndex { searchRange = nextIdx..<protein.endIndex } else { break }
                }
            }
            // -1, -2, -3 frames (on reverse complement)
            let rcChars = chars.reversed().map(complementBase)
            for frame in 0..<3 {
                var aaChars: [Character] = []
                var pos = frame
                while pos + 2 < n {
                    aaChars.append(geneticCodeTable1[String([rcChars[pos], rcChars[pos + 1], rcChars[pos + 2]])] ?? "X")
                    pos += 3
                }
                let protein = String(aaChars)
                var searchRange = protein.startIndex..<protein.endIndex
                while hits.count < cap, let r = protein.range(of: q, range: searchRange) {
                    let aaIdx = protein.distance(from: protein.startIndex, to: r.lowerBound)
                    let rcStart = frame + aaIdx * 3
                    let rcEnd = rcStart + q.count * 3
                    let s = n - rcEnd
                    let e = n - rcStart
                    hits.append(SequenceSearchMatch(id: hits.count, start: s, end: e, strand: -1, frame: -(frame + 1), matchedText: q))
                    let nextIdx = protein.index(after: r.lowerBound)
                    if nextIdx < protein.endIndex { searchRange = nextIdx..<protein.endIndex } else { break }
                }
            }
            return hits.sorted { $0.start < $1.start }
        }

        // DNA exact or IUPAC regex (both + and - strands)
        let patternFwd: String
        let patternRev: String
        if mode == "iupac" {
            let clean = q.filter { iupacRegexMap[$0] != nil }
            guard !clean.isEmpty else { return [] }
            patternFwd = clean.compactMap { iupacRegexMap[$0] }.joined()
            patternRev = reverseComplement(clean).compactMap { iupacRegexMap[$0] }.joined()
        } else {
            let clean = q.replacingOccurrences(of: "U", with: "T")
            patternFwd = NSRegularExpression.escapedPattern(for: clean)
            patternRev = NSRegularExpression.escapedPattern(for: reverseComplement(clean))
        }

        let nsSeq = seq as NSString
        func scan(_ pat: String, strand: Int) {
            guard let regex = try? NSRegularExpression(pattern: "(?=\(pat))") else { return }
            guard let fullRegex = try? NSRegularExpression(pattern: pat) else { return }
            let totalRange = NSRange(location: 0, length: nsSeq.length)
            for m in regex.matches(in: seq, range: totalRange) {
                if hits.count >= cap { break }
                let rem = NSRange(location: m.range.location, length: nsSeq.length - m.range.location)
                if let exact = fullRegex.firstMatch(in: seq, options: [.anchored], range: rem) {
                    let s = exact.range.location, e = s + exact.range.length
                    if e > s {
                        hits.append(SequenceSearchMatch(
                            id: hits.count, start: s, end: e, strand: strand, frame: 0,
                            matchedText: nsSeq.substring(with: exact.range)
                        ))
                    }
                }
            }
        }
        scan(patternFwd, strand: 1)
        if patternRev != patternFwd { scan(patternRev, strand: -1) }
        return hits.sorted { ($0.start, $0.strand) < ($1.start, $1.strand) }
    }
}

@MainActor struct SequenceFindBar: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState

    private func executeSearch() {
        let raw = str(nav.sequence, "sequence")
        ed.findMatches = SequenceSearchEngine.search(sequence: raw, query: ed.findQuery, mode: ed.findMode)
        ed.findCurrentIndex = 0
        if let first = ed.findMatches.first { jumpTo(first) }
    }

    private func jumpTo(_ hit: SequenceSearchMatch) {
        ed.start = String(hit.start)
        ed.end = String(hit.end)
        ed.reverse = (hit.strand == -1)
        v.pageStart = (hit.start / 2400) * 2400
        let frameTag = hit.frame != 0 ? " (F\(hit.frame > 0 ? "+\(hit.frame)" : "\(hit.frame)"))" : (hit.strand < 0 ? " (−)" : " (+)")
        v.hoveredInfo = c.t("匹配 [\(hit.start), \(hit.end))\(frameTag)", "Match [\(hit.start), \(hit.end))\(frameTag)")
    }

    var body: some View {
        // Fixed 2-row compact search bar so typing a query or changing hit counts
        // never flips between 1-row and 2-row layout and shifts views below.
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                findInputField
                findCloseButton
            }
            HStack(spacing: 8) {
                findModePicker
                Spacer(minLength: 4)
                findMatchControls
            }
            .frame(minHeight: 20)
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(Color.pink.opacity(0.08), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.pink.opacity(0.30), lineWidth: 0.8))
    }

    private var findInputField: some View {
        HStack(spacing: 5) {
            Image(systemName: "magnifyingglass").foregroundStyle(.pink)
            TextField(c.t("搜索 DNA、IUPAC 基序 (如 GAATTC/RGYW) 或 6 框氨基酸 (如 MSKGE)…", "Search DNA, IUPAC motif (e.g. GAATTC/RGYW), or 6-frame AA (e.g. MSKGE)…"), text: $ed.findQuery)
                .textFieldStyle(.roundedBorder)
                .font(.system(.caption, design: .monospaced))
                .onSubmit { executeSearch() }
                .onChange(of: ed.findQuery) { _, _ in executeSearch() }
        }
    }

    private var findModePicker: some View {
        Picker("", selection: $ed.findMode) {
            Text("DNA").tag("dna")
            Text("IUPAC").tag("iupac")
            Text(c.t("6框蛋白", "6-Frame AA")).tag("aa")
        }
        .labelsHidden()
        .pickerStyle(.segmented)
        .controlSize(.small)
        .fixedSize()
        .onChange(of: ed.findMode) { _, _ in executeSearch() }
    }

    @ViewBuilder
    private var findMatchControls: some View {
        if !ed.findQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            if ed.findMatches.isEmpty {
                Text(c.t("0 匹配", "0 hits")).font(.caption2.bold()).foregroundStyle(.orange).fixedSize()
            } else {
                Text("\(ed.findCurrentIndex + 1)/\(ed.findMatches.count)")
                    .font(.system(.caption2, design: .monospaced).bold())
                    .monospacedDigit()
                    .foregroundStyle(.pink)
                    .fixedSize()
                Button("◀") {
                    guard !ed.findMatches.isEmpty else { return }
                    ed.findCurrentIndex = (ed.findCurrentIndex - 1 + ed.findMatches.count) % ed.findMatches.count
                    jumpTo(ed.findMatches[ed.findCurrentIndex])
                }.controlSize(.mini).fixedSize()
                Button("▶") {
                    guard !ed.findMatches.isEmpty else { return }
                    ed.findCurrentIndex = (ed.findCurrentIndex + 1) % ed.findMatches.count
                    jumpTo(ed.findMatches[ed.findCurrentIndex])
                }.controlSize(.mini).fixedSize()
            }
        }
    }

    private var findCloseButton: some View {
        Button("×") {
            ed.findVisible = false
            ed.findMatches = []
        }.buttonStyle(.borderless).fixedSize()
    }
}

// MARK: - Interactive Plasmid & Linear Map (Context Menus + Vector SVG/PDF Export)

@MainActor struct DoubleStrandSequenceView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState
    private let pageSize = 2400

    private static let monoCharWidth: CGFloat = {
        let font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .medium)
        return max(6.0, ("A" as NSString).size(withAttributes: [.font: font]).width)
    }()

    private var fullSeq: [Character] { Array(str(nav.sequence, "sequence").uppercased()) }
    private var seqLen: Int { fullSeq.count }
    private var selStart: Int { min(max(0, Int(ed.start) ?? 0), seqLen) }
    private var selEnd: Int { min(max(0, Int(ed.end) ?? seqLen), seqLen) }
    private var selectedSpanLength: Int {
        guard seqLen > 0 else { return 0 }
        if selEnd > selStart { return selEnd - selStart }
        if selStart > selEnd { return (seqLen - selStart) + selEnd }
        return 0
    }
    private var hasSubSelection: Bool { selectedSpanLength > 0 && selectedSpanLength < seqLen }

    private func selectedDNA() -> String {
        guard seqLen > 0, selectedSpanLength > 0 else { return "" }
        if selEnd > selStart {
            return String(fullSeq[selStart..<selEnd])
        }
        return String(fullSeq[selStart..<seqLen]) + String(fullSeq[0..<selEnd])
    }

    private func baseIndexForDrag(location: CGPoint, rowStart: Int, rowCount: Int, estimatedRowHeight: CGFloat) -> Int {
        let prefixW = 7.0 * Self.monoCharWidth
        let col = max(0, min(max(0, rowCount - 1), Int(floor((location.x - prefixW) / Self.monoCharWidth))))
        let rowDelta: Int
        if location.y < -4 {
            rowDelta = Int(floor(location.y / max(24.0, estimatedRowHeight)))
        } else if location.y > estimatedRowHeight + 4 {
            rowDelta = Int(floor(location.y / max(24.0, estimatedRowHeight)))
        } else {
            rowDelta = 0
        }
        let targetRow = max(0, min(max(0, seqLen - 1), rowStart + rowDelta * v.basesPerRow))
        return max(0, min(max(0, seqLen - 1), targetRow + col))
    }

    private func isSelected(_ idx: Int) -> Bool {
        if selStart == selEnd { return false }
        if selStart < selEnd { return idx >= selStart && idx < selEnd }
        return idx >= selStart || idx < selEnd
    }

    private func isSearchHit(_ idx: Int) -> Bool {
        for m in ed.findMatches {
            if idx >= m.start && idx < m.end { return true }
            if m.start > idx { break }
        }
        return false
    }

    private func forwardFrameLine(blockStart: Int, blockEnd: Int, frameOffset: Int) -> String {
        var chars = Array(repeating: Character(" "), count: blockEnd - blockStart)
        var pos = blockStart
        while pos < blockEnd {
            if pos >= frameOffset && (pos - frameOffset) % 3 == 0 && pos + 2 < seqLen {
                let codon = String([fullSeq[pos], fullSeq[pos + 1], fullSeq[pos + 2]])
                let aa = geneticCodeTable1[codon] ?? "X"
                let targetIdx = pos - blockStart + 1
                if targetIdx < chars.count { chars[targetIdx] = aa }
                else { chars[pos - blockStart] = aa }
            }
            pos += 1
        }
        return String(chars)
    }

    private func reverseFrameLine(blockStart: Int, blockEnd: Int, frameOffset: Int) -> String {
        var chars = Array(repeating: Character(" "), count: blockEnd - blockStart)
        var pos = blockStart
        while pos < blockEnd {
            let revIdxFromEnd = seqLen - 1 - (pos + 2)
            if pos + 2 < seqLen && revIdxFromEnd >= frameOffset && (revIdxFromEnd - frameOffset) % 3 == 0 {
                let codon = String([complementBase(fullSeq[pos + 2]), complementBase(fullSeq[pos + 1]), complementBase(fullSeq[pos])])
                let aa = geneticCodeTable1[codon] ?? "X"
                let targetIdx = pos - blockStart + 1
                if targetIdx < chars.count { chars[targetIdx] = aa }
                else { chars[pos - blockStart] = aa }
            }
            pos += 1
        }
        return String(chars)
    }

    private func styledDNA(_ slice: ArraySlice<Character>, startIdx: Int) -> AttributedString {
        var result = AttributedString()
        var run = ""
        var runState = 0 // 0=none, 1=selected, 2=searchHit
        func flush() {
            guard !run.isEmpty else { return }
            var chunk = AttributedString(run)
            if runState == 2 { chunk.backgroundColor = .pink.opacity(0.38) }
            else if runState == 1 { chunk.backgroundColor = .yellow.opacity(0.35) }
            result.append(chunk)
            run = ""
        }
        for (offset, ch) in slice.enumerated() {
            let idx = startIdx + offset
            let st = isSearchHit(idx) ? 2 : (isSelected(idx) ? 1 : 0)
            if !run.isEmpty && st != runState { flush() }
            runState = st
            run.append(ch)
        }
        flush()
        return result
    }

    private var framesPicker: some View {
        Picker(c.t("翻译框", "Frames"), selection: $ed.translationFrames) {
            Text(c.t("无翻译", "None")).tag(0)
            Text(c.t("1 框 (+1)", "1 Frame (+1)")).tag(1)
            Text(c.t("3 框 (+1/+2/+3)", "3 Frames (+1/+2/+3)")).tag(3)
            Text(c.t("6 框 (±1..±3)", "6 Frames (±1..±3)")).tag(6)
        }.frame(width: 198)
    }

    private var rowWidthPicker: some View {
        Picker(c.t("每行", "Row"), selection: $v.basesPerRow) {
            Text("60 bp").tag(60)
            Text("90 bp").tag(90)
        }.frame(width: 120)
    }

    var body: some View {
        let clampedStart = min(v.pageStart, max(0, seqLen - 1))
        let pageEnd = min(seqLen, clampedStart + pageSize)
        let rowStarts = Array(stride(from: clampedStart, to: pageEnd, by: v.basesPerRow))

        VStack(alignment: .leading, spacing: 6) {
            // Static-width primary controls stay on 1 line; pagination sits on its own
            // dedicated bar for long sequences so changing page digit counts never jumps rows.
            HStack(spacing: 8) {
                framesPicker
                rowWidthPicker
                Spacer(minLength: 4)
                Button(c.t("跳转到选区", "Jump to Selection")) {
                    v.pageStart = (selStart / pageSize) * pageSize
                }
                .controlSize(.mini)
                .fixedSize(horizontal: true, vertical: false)
                .disabled(seqLen == 0)
            }

            if seqLen > pageSize {
                HStack(spacing: 6) {
                    Text(c.t("显示 \(clampedStart)–\(pageEnd) / \(seqLen) bp", "Showing \(clampedStart)–\(pageEnd) / \(seqLen) bp"))
                        .font(.caption2)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Spacer(minLength: 4)
                    Button(c.t("上页", "Prev")) { v.pageStart = max(0, clampedStart - pageSize) }
                        .controlSize(.mini).fixedSize().disabled(clampedStart == 0)
                    Button(c.t("下页", "Next")) { v.pageStart = min(max(0, seqLen - pageSize), clampedStart + pageSize) }
                        .controlSize(.mini).fixedSize().disabled(pageEnd >= seqLen)
                }
            }

            if hasSubSelection {
                HStack(spacing: 8) {
                    Text(c.t("已框选 [\(selStart), \(selEnd)) · \(selectedSpanLength) bp",
                             "Selected [\(selStart), \(selEnd)) · \(selectedSpanLength) bp"))
                        .font(.system(.caption, design: .monospaced).bold())
                        .monospacedDigit()
                        .foregroundStyle(Color.accentColor)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Spacer(minLength: 4)
                    Button(c.t("设为设计目标", "Set as Design Target")) {
                        c.design.useTarget = true
                        c.status = c.t("已将框选区间 [\(selStart), \(selEnd)) 设为引物设计目标区",
                                       "Set primer design target to [\(selStart), \(selEnd))")
                    }
                    .controlSize(.mini)
                    .buttonStyle(.borderedProminent)
                    .fixedSize(horizontal: true, vertical: false)
                    Button(c.t("复制序列", "Copy DNA")) {
                        let dna = selectedDNA()
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(dna, forType: .string)
                        c.status = c.t("已复制选区序列（\(dna.count) bp）", "Copied selected DNA (\(dna.count) bp)")
                    }
                    .controlSize(.mini)
                    .fixedSize(horizontal: true, vertical: false)
                    Button(c.t("全选重置", "Reset")) {
                        ed.start = "0"
                        ed.end = String(seqLen)
                    }
                    .controlSize(.mini)
                    .fixedSize(horizontal: true, vertical: false)
                }
                .padding(.horizontal, 8).padding(.vertical, 4)
                .background(Color.accentColor.opacity(0.09), in: RoundedRectangle(cornerRadius: 6))
            }

            ScrollView([.vertical, .horizontal]) {
                LazyVStack(alignment: .leading, spacing: 10) {
                    let rowPitch: CGFloat = {
                        let extraLines = ed.translationFrames == 0 ? 0 : (ed.translationFrames == 1 ? 1 : (ed.translationFrames == 3 ? 3 : 6))
                        return CGFloat(2 + extraLines) * 15.0 + 10.0
                    }()
                    ForEach(rowStarts, id: \.self) { rowStart in
                        let rowEnd = min(rowStart + v.basesPerRow, seqLen)
                        let rowCount = max(1, rowEnd - rowStart)
                        let topSlice = fullSeq[rowStart..<rowEnd]
                        let botChars = topSlice.map(complementBase)
                        let headerCoord = String(format: "%6d ", rowStart)

                        VStack(alignment: .leading, spacing: 1) {
                            if ed.translationFrames >= 1 {
                                let frames = ed.translationFrames == 1 ? [0] : [0, 1, 2]
                                ForEach(frames, id: \.self) { f in
                                    Text(String(format: "  +%d   ", f + 1) + forwardFrameLine(blockStart: rowStart, blockEnd: rowEnd, frameOffset: f))
                                        .font(.system(size: 11, design: .monospaced))
                                        .foregroundStyle(.indigo)
                                }
                            }
                            Text(AttributedString(headerCoord) + styledDNA(topSlice, startIdx: rowStart))
                                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                            Text(AttributedString("   3'  ") + styledDNA(botChars[...], startIdx: rowStart))
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(.secondary)
                            if ed.translationFrames == 6 {
                                ForEach([0, 1, 2], id: \.self) { f in
                                    Text(String(format: "  -%d   ", f + 1) + reverseFrameLine(blockStart: rowStart, blockEnd: rowEnd, frameOffset: f))
                                        .font(.system(size: 11, design: .monospaced))
                                        .foregroundStyle(.teal)
                                }
                            }
                        }
                        .contentShape(Rectangle())
                        .gesture(
                            DragGesture(minimumDistance: 3)
                                .onChanged { val in
                                    if v.seqDragAnchor == nil {
                                        v.seqDragAnchor = baseIndexForDrag(
                                            location: val.startLocation, rowStart: rowStart, rowCount: rowCount, estimatedRowHeight: rowPitch
                                        )
                                    }
                                    let anchor = v.seqDragAnchor ?? rowStart
                                    let cur = baseIndexForDrag(
                                        location: val.location, rowStart: rowStart, rowCount: rowCount, estimatedRowHeight: rowPitch
                                    )
                                    let lo = min(anchor, cur)
                                    let hi = min(seqLen, max(anchor, cur) + 1)
                                    let loStr = String(lo)
                                    let hiStr = String(hi)
                                    if ed.start != loStr || ed.end != hiStr {
                                        ed.start = loStr
                                        ed.end = hiStr
                                    }
                                }
                                .onEnded { _ in
                                    v.seqDragAnchor = nil
                                    c.status = c.t("已框选序列 [\(ed.start), \(ed.end)) · \(selectedSpanLength) bp",
                                                   "Drag-selected [\(ed.start), \(ed.end)) · \(selectedSpanLength) bp")
                                }
                        )
                        .onTapGesture {
                            ed.start = String(rowStart)
                            ed.end = String(rowEnd)
                            c.status = c.t("已选中双链块 [\(rowStart), \(rowEnd)) (\(rowEnd - rowStart) bp)",
                                           "Selected dsDNA block [\(rowStart), \(rowEnd)) (\(rowEnd - rowStart) bp)")
                        }
                    }
                }
                .padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
        .onChange(of: nav.sid) { _, _ in v.pageStart = 0 }
    }
}

