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
    let inkColor: Color
}

// Two labels at the same position are distinct ribbon choices.
struct MapSite: Hashable {
    let enzyme: String
    let pos: Int
    var label: String { "\(enzyme) (\(pos))" }

    func displayRange(length: Int) -> Range<Int> {
        let center = min(max(0, pos), length)
        return max(0, center - 3)..<min(length, center + 3)
    }
}

enum MapFocus: Equatable {
    case feature(Int)
    case site(MapSite)
}

// Each request has its own identity so a second click can reveal the same row
// after the user scrolls away. Rows always start relative to their page.
struct SequenceJump: Equatable {
    static let pageSize = 2400
    let id = UUID()
    let position: Int
    let highlight: Bool

    var pageStart: Int { position / Self.pageSize * Self.pageSize }

    func rowStart(width: Int) -> Int {
        pageStart + (position - pageStart) / width * width
    }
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
    @Published private(set) var pageStart = 0
    @Published private(set) var pendingJump: SequenceJump?

    func revealBase(_ position: Int, highlight: Bool = true) {
        let jump = SequenceJump(position: max(0, position), highlight: highlight)
        pageStart = jump.pageStart
        pendingJump = jump
    }

    func finishJump(_ jump: SequenceJump) {
        if pendingJump == jump { pendingJump = nil }
    }

    func resetSequence() {
        clearMapFocus()
        revealBase(0, highlight: false)
    }

    @Published var mapFocus: MapFocus? {
        didSet { focusChange &+= 1 }
    }
    private(set) var focusChange = 0
    var selectedFeatureIndex: Int? {
        if case .feature(let index) = mapFocus { return index }
        return nil
    }
    var selectedSite: MapSite? {
        if case .site(let site) = mapFocus { return site }
        return nil
    }

    func clearMapFocus() {
        mapFocus = nil
        hoveredInfo = ""
    }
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
        v.clearMapFocus()
        ed.start = String(hit.start)
        ed.end = String(hit.end)
        ed.reverse = (hit.strand == -1)
        v.revealBase(hit.start)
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
                .font(.system(.callout, design: .monospaced))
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
        .fixedSize()
        .onChange(of: ed.findMode) { _, _ in executeSearch() }
    }

    @ViewBuilder
    private var findMatchControls: some View {
        if !ed.findQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            if ed.findMatches.isEmpty {
                Text(c.t("0 匹配", "0 hits")).font(.callout.bold()).foregroundStyle(DesignTokens.statusWarn).fixedSize()
            } else {
                Text("\(ed.findCurrentIndex + 1)/\(ed.findMatches.count)")
                    .font(.system(.callout, design: .monospaced).bold())
                    .monospacedDigit()
                    .foregroundStyle(.pink)
                    .fixedSize()
                Button("◀") {
                    guard !ed.findMatches.isEmpty else { return }
                    ed.findCurrentIndex = (ed.findCurrentIndex - 1 + ed.findMatches.count) % ed.findMatches.count
                    jumpTo(ed.findMatches[ed.findCurrentIndex])
                }.fixedSize()
                Button("▶") {
                    guard !ed.findMatches.isEmpty else { return }
                    ed.findCurrentIndex = (ed.findCurrentIndex + 1) % ed.findMatches.count
                    jumpTo(ed.findMatches[ed.findCurrentIndex])
                }.fixedSize()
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

// MARK: - Fast Byte-Level Double-Strand Sequence Cache & Row View

private final class DoubleStrandSeqCache: ObservableObject {
    private var key: String = ""
    private(set) var bytes: [UInt8] = []

    func resolve(sid: String, revision: Int, rawSequence: String) -> [UInt8] {
        let nextKey = "\(sid):\(revision):\(rawSequence.utf8.count)"
        if nextKey != key {
            key = nextKey
            var out = [UInt8]()
            out.reserveCapacity(rawSequence.utf8.count)
            for b in rawSequence.utf8 {
                // Fast ASCII uppercase (a..z -> A..Z)
                out.append((b >= 97 && b <= 122) ? (b - 32) : b)
            }
            bytes = out
        }
        return bytes
    }
}

private enum FastSeqCodec {
    // 64-entry standard genetic code indexed by (b0 << 4) | (b1 << 2) | b2 with A=0, C=1, G=2, T/U=3
    private static let codonAA: [UInt8] = Array(
        "KNKNTTTTRSRSIIMIQHQHPPPPRRRRLLLLEDEDAAAAGGGGVVVV*Y*YSSSS*CWCLFLF".utf8
    )

    @inline(__always)
    static func base2Bit(_ b: UInt8) -> Int {
        switch b {
        case 65: return 0 // A
        case 67: return 1 // C
        case 71: return 2 // G
        case 84, 85: return 3 // T, U
        default: return -1
        }
    }

    @inline(__always)
    static func complementByte(_ b: UInt8) -> UInt8 {
        switch b {
        case 65: return 84 // A -> T
        case 84, 85: return 65 // T/U -> A
        case 67: return 71 // C -> G
        case 71: return 67 // G -> C
        case 82: return 89 // R -> Y
        case 89: return 82 // Y -> R
        case 75: return 77 // K -> M
        case 77: return 75 // M -> K
        case 66: return 86 // B -> V
        case 86: return 66 // V -> B
        case 68: return 72 // D -> H
        case 72: return 68 // H -> D
        case 83, 87, 78: return b // S, W, N
        default: return 78 // N
        }
    }

    static func forwardFrameLine(bytes: [UInt8], blockStart: Int, blockEnd: Int, frameOffset: Int) -> String {
        let len = blockEnd - blockStart
        guard len > 0 else { return "" }
        let seqLen = bytes.count
        var buf = [UInt8](repeating: 32, count: len) // ASCII space
        var pos = max(blockStart, frameOffset)
        let rem = (pos - frameOffset) % 3
        if rem != 0 { pos += (3 - rem) }
        while pos < blockEnd && pos + 2 < seqLen {
            let i0 = base2Bit(bytes[pos])
            let i1 = base2Bit(bytes[pos + 1])
            let i2 = base2Bit(bytes[pos + 2])
            let aa: UInt8 = (i0 >= 0 && i1 >= 0 && i2 >= 0) ? codonAA[(i0 << 4) | (i1 << 2) | i2] : 88 // 'X'
            let targetIdx = pos - blockStart + 1
            buf[targetIdx < len ? targetIdx : (pos - blockStart)] = aa
            pos += 3
        }
        return String(decoding: buf, as: UTF8.self)
    }

    static func reverseFrameLine(bytes: [UInt8], blockStart: Int, blockEnd: Int, frameOffset: Int) -> String {
        let len = blockEnd - blockStart
        guard len > 0 else { return "" }
        let seqLen = bytes.count
        var buf = [UInt8](repeating: 32, count: len)
        var pos = blockStart
        while pos < blockEnd && pos + 2 < seqLen {
            let revIdxFromEnd = seqLen - 1 - (pos + 2)
            if revIdxFromEnd >= frameOffset && (revIdxFromEnd - frameOffset) % 3 == 0 {
                let i0 = base2Bit(complementByte(bytes[pos + 2]))
                let i1 = base2Bit(complementByte(bytes[pos + 1]))
                let i2 = base2Bit(complementByte(bytes[pos]))
                let aa: UInt8 = (i0 >= 0 && i1 >= 0 && i2 >= 0) ? codonAA[(i0 << 4) | (i1 << 2) | i2] : 88
                let targetIdx = pos - blockStart + 1
                buf[targetIdx < len ? targetIdx : (pos - blockStart)] = aa
                pos += 3
            } else {
                pos += 1
            }
        }
        return String(decoding: buf, as: UTF8.self)
    }

    static func complementSlice(bytes: [UInt8], start: Int, end: Int) -> [UInt8] {
        var out = [UInt8]()
        out.reserveCapacity(max(0, end - start))
        var i = start
        while i < end {
            out.append(complementByte(bytes[i]))
            i += 1
        }
        return out
    }

    private static func rowHasSearchHit(_ matches: [SequenceSearchMatch], rowStart: Int, rowEnd: Int) -> Bool {
        if matches.isEmpty { return false }
        // Binary search for first match with end > rowStart (matches are sorted by start)
        var lo = 0, hi = matches.count
        while lo < hi {
            let mid = (lo + hi) >> 1
            if matches[mid].end <= rowStart { lo = mid + 1 } else { hi = mid }
        }
        while lo < matches.count && matches[lo].start < rowEnd {
            if matches[lo].end > rowStart { return true }
            lo += 1
        }
        return false
    }

    private static func isSearchHit(_ matches: [SequenceSearchMatch], idx: Int) -> Bool {
        var lo = 0, hi = matches.count
        while lo < hi {
            let mid = (lo + hi) >> 1
            if matches[mid].end <= idx { lo = mid + 1 } else { hi = mid }
        }
        return lo < matches.count && idx >= matches[lo].start && idx < matches[lo].end
    }

    static func styledStrand(
        prefix: String,
        strandBytes: [UInt8],
        rowStart: Int,
        selStart: Int,
        selEnd: Int,
        matches: [SequenceSearchMatch]
    ) -> AttributedString {
        let count = strandBytes.count
        let rowEnd = rowStart + count
        var out = AttributedString(prefix)
        guard count > 0 else { return out }

        let hasHit = rowHasSearchHit(matches, rowStart: rowStart, rowEnd: rowEnd)
        // O(1) fast paths when no search match intersects this row
        if !hasHit {
            if selStart == selEnd {
                out.append(AttributedString(String(decoding: strandBytes, as: UTF8.self)))
                return out
            }
            let fullySelected: Bool
            let completelyUnselected: Bool
            if selStart < selEnd {
                fullySelected = (rowStart >= selStart && rowEnd <= selEnd)
                completelyUnselected = (rowEnd <= selStart || rowStart >= selEnd)
            } else {
                // Circular wrap selection: [selStart, seqLen) U [0, selEnd)
                fullySelected = (rowStart >= selStart || rowEnd <= selEnd)
                completelyUnselected = (rowStart >= selEnd && rowEnd <= selStart)
            }
            if completelyUnselected {
                out.append(AttributedString(String(decoding: strandBytes, as: UTF8.self)))
                return out
            }
            if fullySelected {
                var chunk = AttributedString(String(decoding: strandBytes, as: UTF8.self))
                chunk.backgroundColor = DesignTokens.brandTealSelectionStrong
                out.append(chunk)
                return out
            }
        }

        // General run-length path (only hit for rows crossing a selection boundary or search match)
        var runStart = 0
        var runState = -1
        func stateAt(_ offset: Int) -> Int {
            let idx = rowStart + offset
            if hasHit && isSearchHit(matches, idx: idx) { return 2 }
            if selStart == selEnd { return 0 }
            if selStart < selEnd { return (idx >= selStart && idx < selEnd) ? 1 : 0 }
            return (idx >= selStart || idx < selEnd) ? 1 : 0
        }
        func flush(_ endOffset: Int) {
            guard endOffset > runStart else { return }
            var chunk = AttributedString(String(decoding: strandBytes[runStart..<endOffset], as: UTF8.self))
            if runState == 2 { chunk.backgroundColor = DesignTokens.featureTerminator.opacity(0.34) }
            else if runState == 1 { chunk.backgroundColor = DesignTokens.brandTealSelectionStrong }
            out.append(chunk)
        }
        for offset in 0..<count {
            let st = stateAt(offset)
            if runState != -1 && st != runState {
                flush(offset)
                runStart = offset
            }
            runState = st
        }
        flush(count)
        return out
    }
}

private struct DoubleStrandRowView: View, Equatable {
    let rowStart: Int
    let rowEnd: Int
    let topText: AttributedString
    let botText: AttributedString
    let fwdFrames: [String]
    let revFrames: [String]
    let onDragChanged: (CGPoint, CGPoint) -> Void
    let onDragEnded: () -> Void
    let onTap: () -> Void

    static func == (lhs: DoubleStrandRowView, rhs: DoubleStrandRowView) -> Bool {
        lhs.rowStart == rhs.rowStart
            && lhs.rowEnd == rhs.rowEnd
            && lhs.topText == rhs.topText
            && lhs.botText == rhs.botText
            && lhs.fwdFrames == rhs.fwdFrames
            && lhs.revFrames == rhs.revFrames
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            if !fwdFrames.isEmpty {
                ForEach(Array(fwdFrames.enumerated()), id: \.offset) { idx, line in
                    Text(String(format: "  +%d   ", idx + 1) + line)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(.indigo)
                }
            }
            Text(topText)
                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
            Text(botText)
                .font(.system(size: 11.5, design: .monospaced))
                .foregroundStyle(.secondary)
            if !revFrames.isEmpty {
                ForEach(Array(revFrames.enumerated()), id: \.offset) { idx, line in
                    Text(String(format: "  -%d   ", idx + 1) + line)
                        .font(.system(size: 11, design: .monospaced))
                        .foregroundStyle(DesignTokens.brandTeal)
                }
            }
        }
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 3)
                .onChanged { val in onDragChanged(val.startLocation, val.location) }
                .onEnded { _ in onDragEnded() }
        )
        .onTapGesture { onTap() }
    }
}

// MARK: - Interactive Plasmid & Linear Map (Context Menus + Vector SVG/PDF Export)

@MainActor struct DoubleStrandSequenceView: View {
    private struct RowID: Hashable { let start: Int }

    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var ed: SequenceEditorState
    @ObservedObject var v: SequenceViewerState
    @StateObject private var seqCache = DoubleStrandSeqCache()
    private let pageSize = SequenceJump.pageSize

    private static let monoCharWidth: CGFloat = {
        let font = NSFont.monospacedSystemFont(ofSize: 11.5, weight: .medium)
        return max(6.0, ("A" as NSString).size(withAttributes: [.font: font]).width)
    }()

    private func selectedDNA(bytes: [UInt8], selStart: Int, selEnd: Int) -> String {
        let seqLen = bytes.count
        guard seqLen > 0, selStart != selEnd else { return "" }
        if selEnd > selStart {
            return String(decoding: bytes[selStart..<selEnd], as: UTF8.self)
        }
        return String(decoding: bytes[selStart..<seqLen], as: UTF8.self)
            + String(decoding: bytes[0..<selEnd], as: UTF8.self)
    }

    private func baseIndexForDrag(location: CGPoint, rowStart: Int, rowCount: Int, seqLen: Int, estimatedRowHeight: CGFloat) -> Int {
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

    private func jumpButton(start: Int, length: Int) -> some View {
        Button(c.t("跳转到选区", "Jump to Selection")) {
            v.revealBase(min(start, length - 1))
        }
        .fixedSize(horizontal: true, vertical: false)
        .disabled(length == 0)
        .help(c.t("滚动到选区起点并短暂标出所在行", "Scroll to the selection start and briefly highlight its row"))
    }

    var body: some View {
        let seqBytes = seqCache.resolve(
            sid: nav.sid,
            revision: num(nav.sequence, "revision"),
            rawSequence: str(nav.sequence, "sequence")
        )
        let seqLen = seqBytes.count
        let selStart = min(max(0, Int(ed.start) ?? 0), seqLen)
        let selEnd = min(max(0, Int(ed.end) ?? seqLen), seqLen)
        let selectedSpanLength: Int = {
            guard seqLen > 0 else { return 0 }
            if selEnd > selStart { return selEnd - selStart }
            if selStart > selEnd { return (seqLen - selStart) + selEnd }
            return 0
        }()
        let hasSubSelection = selectedSpanLength > 0 && selectedSpanLength < seqLen
        let clampedStart = min(v.pageStart, max(0, seqLen - 1) / pageSize * pageSize)
        let pageEnd = min(seqLen, clampedStart + pageSize)
        let width = v.basesPerRow
        let rows = stride(from: clampedStart, to: pageEnd, by: width).map(RowID.init)
        let jump = v.pendingJump
        let highlightedRow = jump?.highlight == true ? jump?.rowStart(width: width) : nil
        let framesMode = ed.translationFrames
        let findMatches = ed.findMatches

        VStack(alignment: .leading, spacing: 6) {
            // Responsive primary controls adapt cleanly when center pane narrows to minWidth.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    framesPicker
                    rowWidthPicker
                    Spacer(minLength: 4)
                    jumpButton(start: selStart, length: seqLen)
                }
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 8) {
                        framesPicker
                        rowWidthPicker
                        Spacer(minLength: 0)
                    }
                    jumpButton(start: selStart, length: seqLen)
                }
            }

            if seqLen > pageSize {
                HStack(spacing: 8) {
                    Text(c.t("显示 \(clampedStart)–\(pageEnd) / \(seqLen) bp", "Showing \(clampedStart)–\(pageEnd) / \(seqLen) bp"))
                        .font(.callout)
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Spacer(minLength: 4)
                    Button(c.t("上页", "Prev")) { v.revealBase(clampedStart - pageSize, highlight: false) }
                        .fixedSize().disabled(clampedStart == 0)
                    Button(c.t("下页", "Next")) { v.revealBase(pageEnd, highlight: false) }
                        .fixedSize().disabled(pageEnd >= seqLen)
                }
            }

            if hasSubSelection {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        Text(c.t("已框选 [\(selStart), \(selEnd)) · \(selectedSpanLength) bp",
                                 "Selected [\(selStart), \(selEnd)) · \(selectedSpanLength) bp"))
                            .font(.system(.callout, design: .monospaced).bold())
                            .monospacedDigit()
                            .foregroundStyle(DesignTokens.brandTeal)
                            .lineLimit(1)
                            .truncationMode(.tail)
                        Spacer(minLength: 4)
                        Button(c.t("设为设计目标", "Set as Design Target")) {
                            c.design.useTarget = true
                            c.status = c.t("已将框选区间 [\(selStart), \(selEnd)) 设为引物设计目标区",
                                           "Set primer design target to [\(selStart), \(selEnd))")
                        }
                        .buttonStyle(DeepTealProminentButtonStyle(verticalPadding: 4))
                        .fixedSize(horizontal: true, vertical: false)
                        Button(c.t("复制序列", "Copy DNA")) {
                            let dna = selectedDNA(bytes: seqBytes, selStart: selStart, selEnd: selEnd)
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(dna, forType: .string)
                            c.status = c.t("已复制选区序列（\(dna.count) bp）", "Copied selected DNA (\(dna.count) bp)")
                        }
                        .fixedSize(horizontal: true, vertical: false)
                        Button(c.t("全选重置", "Reset")) {
                            ed.start = "0"
                            ed.end = String(seqLen)
                        }
                        .fixedSize(horizontal: true, vertical: false)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        Text(c.t("已框选 [\(selStart), \(selEnd)) · \(selectedSpanLength) bp",
                                 "Selected [\(selStart), \(selEnd)) · \(selectedSpanLength) bp"))
                            .font(.system(.callout, design: .monospaced).bold())
                            .monospacedDigit()
                            .foregroundStyle(DesignTokens.brandTeal)
                            .lineLimit(1)
                            .truncationMode(.tail)
                        HStack(spacing: 6) {
                            Button(c.t("设为设计目标", "Set as Design Target")) {
                                c.design.useTarget = true
                                c.status = c.t("已将框选区间 [\(selStart), \(selEnd)) 设为引物设计目标区",
                                               "Set primer design target to [\(selStart), \(selEnd))")
                            }
                            .buttonStyle(DeepTealProminentButtonStyle(verticalPadding: 4))
                            .fixedSize(horizontal: true, vertical: false)
                            Button(c.t("复制序列", "Copy DNA")) {
                                let dna = selectedDNA(bytes: seqBytes, selStart: selStart, selEnd: selEnd)
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(dna, forType: .string)
                                c.status = c.t("已复制选区序列（\(dna.count) bp）", "Copied selected DNA (\(dna.count) bp)")
                            }
                            .fixedSize(horizontal: true, vertical: false)
                            Button(c.t("全选重置", "Reset")) {
                                ed.start = "0"
                                ed.end = String(seqLen)
                            }
                            .fixedSize(horizontal: true, vertical: false)
                            Spacer(minLength: 0)
                        }
                    }
                }
                .padding(.horizontal, 10).padding(.vertical, 6)
                .background(DesignTokens.brandTealSelection, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.brandTealBorder, lineWidth: 0.75))
            }

            ScrollViewReader { reader in
                ScrollView([.vertical, .horizontal]) {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        let rowPitch: CGFloat = {
                            let extraLines = framesMode == 0 ? 0 : (framesMode == 1 ? 1 : (framesMode == 3 ? 3 : 6))
                            return CGFloat(2 + extraLines) * 15.0 + 10.0
                        }()
                        ForEach(rows, id: \.self) { rowID in
                            let rowStart = rowID.start
                            let rowEnd = min(rowStart + width, pageEnd)
                            let rowCount = max(1, rowEnd - rowStart)
                            let topBytes = Array(seqBytes[rowStart..<rowEnd])
                            let botBytes = FastSeqCodec.complementSlice(bytes: seqBytes, start: rowStart, end: rowEnd)
                            let headerCoord = String(format: "%6d ", rowStart)
                            let topStyled = FastSeqCodec.styledStrand(
                                prefix: headerCoord, strandBytes: topBytes, rowStart: rowStart,
                                selStart: selStart, selEnd: selEnd, matches: findMatches
                            )
                            let botStyled = FastSeqCodec.styledStrand(
                                prefix: "   3'  ", strandBytes: botBytes, rowStart: rowStart,
                                selStart: selStart, selEnd: selEnd, matches: findMatches
                            )
                            let fwdLines: [String] = {
                                if framesMode == 1 {
                                    return [FastSeqCodec.forwardFrameLine(bytes: seqBytes, blockStart: rowStart, blockEnd: rowEnd, frameOffset: 0)]
                                } else if framesMode >= 3 {
                                    return [0, 1, 2].map { FastSeqCodec.forwardFrameLine(bytes: seqBytes, blockStart: rowStart, blockEnd: rowEnd, frameOffset: $0) }
                                }
                                return []
                            }()
                            let revLines: [String] = framesMode == 6
                                ? [0, 1, 2].map { FastSeqCodec.reverseFrameLine(bytes: seqBytes, blockStart: rowStart, blockEnd: rowEnd, frameOffset: $0) }
                                : []

                            DoubleStrandRowView(
                                rowStart: rowStart,
                                rowEnd: rowEnd,
                                topText: topStyled,
                                botText: botStyled,
                                fwdFrames: fwdLines,
                                revFrames: revLines,
                                onDragChanged: { startLoc, curLoc in
                                    if v.seqDragAnchor == nil {
                                        v.seqDragAnchor = baseIndexForDrag(
                                            location: startLoc, rowStart: rowStart, rowCount: rowCount, seqLen: seqLen, estimatedRowHeight: rowPitch
                                        )
                                    }
                                    let anchor = v.seqDragAnchor ?? rowStart
                                    let cur = baseIndexForDrag(
                                        location: curLoc, rowStart: rowStart, rowCount: rowCount, seqLen: seqLen, estimatedRowHeight: rowPitch
                                    )
                                    let lo = min(anchor, cur)
                                    let hi = min(seqLen, max(anchor, cur) + 1)
                                    let loStr = String(lo)
                                    let hiStr = String(hi)
                                    if ed.start != loStr || ed.end != hiStr {
                                        ed.start = loStr
                                        ed.end = hiStr
                                    }
                                },
                                onDragEnded: {
                                    v.seqDragAnchor = nil
                                    let curLo = min(max(0, Int(ed.start) ?? 0), seqLen)
                                    let curHi = min(max(0, Int(ed.end) ?? seqLen), seqLen)
                                    let span = curHi > curLo ? (curHi - curLo) : (curLo > curHi ? (seqLen - curLo + curHi) : 0)
                                    c.status = c.t("已框选序列 [\(ed.start), \(ed.end)) · \(span) bp",
                                                   "Drag-selected [\(ed.start), \(ed.end)) · \(span) bp")
                                },
                                onTap: {
                                    ed.start = String(rowStart)
                                    ed.end = String(rowEnd)
                                    c.status = c.t("已选中双链块 [\(rowStart), \(rowEnd)) (\(rowEnd - rowStart) bp)",
                                                   "Selected dsDNA block [\(rowStart), \(rowEnd)) (\(rowEnd - rowStart) bp)")
                                }
                            )
                            .equatable()
                            .background {
                                if highlightedRow == rowStart {
                                    RoundedRectangle(cornerRadius: 4)
                                        .fill(DesignTokens.brandTeal.opacity(0.08))
                                        .stroke(DesignTokens.brandTeal, lineWidth: 1)
                                        .padding(-3)
                                }
                            }
                            .id(rowID)
                        }
                    }
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .background(DesignTokens.canvasBackground, in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
                .task(id: jump?.id) { @MainActor in
                    guard let jump, jump.pageStart == clampedStart, jump.position < pageEnd else { return }
                    // The destination page may have been mounted by this very request.
                    await Task.yield()
                    guard !Task.isCancelled, v.pendingJump == jump else { return }
                    let row = jump.rowStart(width: width)
                    let columns = min(width, pageEnd - row)
                    let x = (7.5 + CGFloat(jump.position - row)) / CGFloat(7 + columns)
                    let anchor = jump.highlight ? UnitPoint(x: x, y: 0.5) : .topLeading
                    reader.scrollTo(RowID(start: row), anchor: anchor)
                    if jump.highlight { try? await Task.sleep(nanoseconds: 1_250_000_000) }
                    if !Task.isCancelled { v.finishJump(jump) }
                }
            }
        }
    }
}

