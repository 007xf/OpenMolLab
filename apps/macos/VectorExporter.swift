import AppKit
import CoreGraphics
import Foundation
import SwiftUI

struct ExportFeatureItem {
    let label: String
    let type: String
    let start: Int
    let end: Int
    let strand: Int
    let hexColor: String
}

enum GelLabelLayout {
    struct BandGroup {
        let sizeBp: Int
        let count: Int
        let isOffScaleLow: Bool
    }

    struct DNAPlan {
        let ladder: [Int]
        let refBands: Set<Int>
        let scaleMinBp: Double
        let scaleMaxBp: Double
        let resolving: [BandGroup]
        let offScaleLow: [BandGroup]
    }

    struct SDSBandItem {
        let label: String
        let kda: Double
        let isOffScaleLow: Bool
    }

    struct SDSPlan {
        let ladder: [Double]
        let refBands: Set<Double>
        let scaleMinKda: Double
        let scaleMaxKda: Double
        let resolving: [SDSBandItem]
        let offScaleLow: [SDSBandItem]
    }

    /// Exact L2-optimal balanced vertical label collision resolution (bounded Pool-Adjacent-Violators).
    /// Spreads overlapping clusters symmetrically upward and downward within `[minY, maxY]`
    /// while guaranteeing minimum vertical separation between adjacent labels.
    static func relaxVertical(_ idealYs: [Double], minY: Double, maxY: Double, minGap: Double) -> [Double] {
        let n = idealYs.count
        guard n > 0 else { return [] }
        guard minY.isFinite, maxY.isFinite else {
            let fallback = minY.isFinite ? minY : (maxY.isFinite ? maxY : 0)
            return Array(repeating: fallback, count: n)
        }
        let lo = min(minY, maxY)
        let hi = max(minY, maxY)
        let midpoint = lo * 0.5 + hi * 0.5
        let targets = idealYs.map { $0.isFinite ? $0 : midpoint }
        if n == 1 {
            return [min(max(targets[0], lo), hi)]
        }

        let order = targets.indices.sorted {
            if targets[$0] != targets[$1] { return targets[$0] < targets[$1] }
            return $0 < $1
        }
        let maxPossibleGap = (hi - lo) / Double(n - 1)
        let gap = min(minGap.isFinite ? max(0, minGap) : 0, maxPossibleGap)

        struct Block {
            var start: Int
            var count: Int
            var sum: Double
            var mean: Double { sum / Double(count) }
        }

        var blocks: [Block] = []
        blocks.reserveCapacity(n)
        for (pos, origIdx) in order.enumerated() {
            let shifted = targets[origIdx] - Double(pos) * gap
            blocks.append(Block(start: pos, count: 1, sum: shifted))
            while blocks.count >= 2 && blocks[blocks.count - 2].mean > blocks[blocks.count - 1].mean {
                let last = blocks.removeLast()
                blocks[blocks.count - 1].count += last.count
                blocks[blocks.count - 1].sum += last.sum
            }
        }

        let lowBound = lo
        let highBound = hi - Double(n - 1) * gap
        var placed = Array(repeating: 0.0, count: n)
        for blk in blocks {
            let clamped = min(max(blk.mean, lowBound), highBound)
            for offset in 0..<blk.count {
                let pos = blk.start + offset
                let origIdx = order[pos]
                placed[origIdx] = min(max(clamped + Double(pos) * gap, lo), hi)
            }
        }
        return placed
    }

    static func relaxVerticalCG(_ idealYs: [CGFloat], minY: CGFloat, maxY: CGFloat, minGap: CGFloat) -> [CGFloat] {
        relaxVertical(idealYs.map { Double($0) }, minY: Double(minY), maxY: Double(maxY), minGap: Double(minGap)).map { CGFloat($0) }
    }

    /// Group co-migrating identical fragment sizes in descending order and choose a matching DNA ladder range.
    static func dnaPlan(for sizes: [Int]) -> DNAPlan {
        var counts: [Int: Int] = [:]
        for sz in sizes where sz > 0 {
            counts[sz, default: 0] += 1
        }
        let sortedDistinct = counts.keys.sorted(by: >)
        let resolving = sortedDistinct.filter { $0 >= 100 }.map {
            BandGroup(sizeBp: $0, count: counts[$0] ?? 1, isOffScaleLow: false)
        }
        let offScaleLow = sortedDistinct.filter { $0 < 100 }.map {
            BandGroup(sizeBp: $0, count: counts[$0] ?? 1, isOffScaleLow: true)
        }

        let maxResolving = resolving.first?.sizeBp ?? 0
        let ladder: [Int]
        let refBands: Set<Int>
        let scaleMax: Double
        if maxResolving > 10500 {
            let upper = max(15000.0, Double(maxResolving) * 1.18)
            var rungs = [20000, 10000, 5000, 3000, 2000, 1000, 500, 250, 100].filter { Double($0) <= upper }
            if maxResolving > 20000 {
                let increment = (5000 - maxResolving % 5000) % 5000
                let topRung = maxResolving <= Int.max - increment ? maxResolving + increment : maxResolving
                rungs.insert(topRung, at: 0)
            }
            scaleMax = max(upper, Double(rungs.first ?? 0))
            ladder = rungs
            refBands = [3000, 1000]
        } else if maxResolving > 4500 || (resolving.isEmpty && offScaleLow.isEmpty) {
            ladder = [10000, 5000, 3000, 2000, 1000, 500, 250, 100]
            refBands = [3000, 1000]
            scaleMax = 12000.0
        } else if maxResolving > 1800 {
            ladder = [5000, 3000, 2000, 1500, 1000, 500, 250, 100]
            refBands = [3000, 1000, 500]
            scaleMax = 6000.0
        } else {
            ladder = [2000, 1500, 1000, 750, 500, 250, 100]
            refBands = [1000, 500]
            scaleMax = 2400.0
        }

        return DNAPlan(
            ladder: ladder,
            refBands: refBands,
            scaleMinBp: 100.0,
            scaleMaxBp: scaleMax,
            resolving: resolving,
            offScaleLow: offScaleLow
        )
    }

    static func sdsPlan(for bands: [(label: String, kda: Double)]) -> SDSPlan {
        let valid = bands.filter { $0.kda.isFinite && $0.kda > 0 }.sorted { $0.kda > $1.kda }
        let resolving = valid.filter { $0.kda >= 10.0 }.map {
            SDSBandItem(label: $0.label, kda: $0.kda, isOffScaleLow: false)
        }
        let offScaleLow = valid.filter { $0.kda < 10.0 }.map {
            SDSBandItem(label: $0.label, kda: $0.kda, isOffScaleLow: true)
        }
        let maxKda = resolving.first?.kda ?? 250.0
        let scaleMax = maxKda > 250.0 ? min(Double.greatestFiniteMagnitude, max(300.0, maxKda * 1.15)) : 275.0
        let ladder: [Double] = [250, 150, 100, 75, 50, 37, 25, 20, 15, 10]
        return SDSPlan(
            ladder: ladder,
            refBands: [75, 25],
            scaleMinKda: 10.0,
            scaleMaxKda: scaleMax,
            resolving: resolving,
            offScaleLow: offScaleLow
        )
    }

    static func logY(_ value: Double, scaleMin: Double, scaleMax: Double, topY: Double, bottomY: Double) -> Double {
        let midpoint = topY * 0.5 + bottomY * 0.5
        guard scaleMin > 0, scaleMax.isFinite, scaleMax > scaleMin, value.isFinite else { return midpoint }
        let minLog = log10(scaleMin)
        let maxLog = log10(scaleMax)
        guard maxLog > minLog else { return midpoint }
        let v = log10(min(max(value, scaleMin), scaleMax))
        let frac = (maxLog - v) / (maxLog - minLog)
        return topY + frac * (bottomY - topY)
    }

    static func offScaleLowY(_ value: Double, minVal: Double, maxVal: Double, zoneTop: Double, zoneBottom: Double) -> Double {
        guard zoneBottom > zoneTop + 1.0, maxVal > minVal * 1.001 else {
            return zoneTop * 0.5 + zoneBottom * 0.5
        }
        // Distinct positive values below 0.1 must not collapse onto a zero-width log range.
        return logY(value, scaleMin: minVal, scaleMax: maxVal, topY: zoneTop, bottomY: zoneBottom)
    }

    static func kdaLabel(_ value: Double) -> String {
        guard value.isFinite, value > 0 else { return "—" }
        // Never turn a positive band into 0.0 or label an off-scale band "10.0 <10".
        if value < 0.1 || value >= 10000 { return String(format: "%.3g", value) }
        if value < 10 && value >= 9.95 { return String(value) }
        return String(format: "%.1f", value)
    }

    static func minNeighborDistances(_ ys: [Double]) -> [Double] {
        guard ys.count > 1 else { return ys.map { _ in Double.infinity } }
        return ys.indices.map { i in
            var best = Double.infinity
            if i > 0 { best = min(best, abs(ys[i] - ys[i - 1])) }
            if i + 1 < ys.count { best = min(best, abs(ys[i + 1] - ys[i])) }
            return best
        }
    }
}

enum VectorExporter {
    static func xmlEscape(_ s: String) -> String {
        // A text node containing a forbidden XML 1.0 control invalidates the entire SVG.
        let valid = s.unicodeScalars.filter { scalar in
            switch scalar.value {
            case 0x9, 0xA, 0xD, 0x20...0xD7FF, 0xE000...0xFFFD, 0x10000...0x10FFFF: return true
            default: return false
            }
        }
        return String(valid).replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
            .replacingOccurrences(of: "\"", with: "&quot;")
            .replacingOccurrences(of: "'", with: "&apos;")
    }

    static func featureHex(type: String, index: Int) -> String {
        switch type {
        case "CDS": return "#2563eb"
        case "promoter": return "#ea580c"
        case "terminator", "polyA_signal": return "#dc2626"
        case "rep_origin": return "#7c3aed"
        case "exon": return "#0d9488"
        default:
            let palette = ["#0d9488", "#2563eb", "#4f46e5", "#d97706", "#db2777", "#059669"]
            return palette[(index % palette.count + palette.count) % palette.count]
        }
    }

    @MainActor
    static func renderVectorPDF<V: View>(_ view: V, width: CGFloat, height: CGFloat) -> Data? {
        guard width.isFinite, height.isFinite, width > 0, height > 0 else { return nil }
        let content = view.frame(width: width, height: height).background(Color.white)
        let renderer = ImageRenderer(content: content)
        renderer.proposedSize = ProposedViewSize(width: width, height: height)
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data as CFMutableData) else { return nil }
        var mediaBox = CGRect(x: 0, y: 0, width: width, height: height)
        guard let pdfCtx = CGContext(consumer: consumer, mediaBox: &mediaBox, nil) else { return nil }
        renderer.render { size, renderFn in
            let pageBox = CGRect(origin: .zero, size: size)
            pdfCtx.beginPDFPage([kCGPDFContextMediaBox as String: NSValue(rect: pageBox)] as CFDictionary)
            renderFn(pdfCtx)
            pdfCtx.endPDFPage()
            pdfCtx.closePDF()
        }
        return data as Data
    }

    static func linearMapSVG(
        name: String,
        length: Int,
        features: [ExportFeatureItem],
        restrictionSites: [(enzyme: String, pos: Int)],
        selection: Object,
        hairpins: [Object],
        searchMatches: [SequenceSearchMatch]
    ) -> String {
        let w = 960.0, pad = 42.0, usable = w - 2.0 * pad, backboneY = 122.0
        let n = Double(max(1, length))
        func xFor(_ bp: Int) -> Double { pad + (Double(bp) / n) * usable }

        // 1) Assign genomic-coordinate arrow tracks (decoupled from label width)
        let sortedFeatures = features.sorted { $0.start == $1.start ? $0.end > $1.end : $0.start < $1.start }
        let arrowTopY = backboneY + 34.0
        let arrowPitch = 22.0
        let arrowHalfH = 7.0
        let bpGap = max(1, Int(Double(max(1, length)) * 0.004))
        var trackEndBp = [Int.min / 4, Int.min / 4, Int.min / 4, Int.min / 4]
        var usedTracks = 1
        var arrowEntries: [(f: ExportFeatureItem, x1: Double, x2: Double, y: Double)] = []
        for f in sortedFeatures {
            var chosen = -1
            for t in 0..<4 {
                if trackEndBp[t] <= Int.max - bpGap, f.start >= trackEndBp[t] + bpGap {
                    chosen = t
                    break
                }
            }
            if chosen == -1 {
                chosen = (0..<4).min(by: { trackEndBp[$0] < trackEndBp[$1] }) ?? 0
            }
            trackEndBp[chosen] = max(trackEndBp[chosen], f.end)
            usedTracks = max(usedTracks, chosen + 1)
            let x1 = xFor(f.start), x2 = max(x1 + 6.0, xFor(f.end))
            arrowEntries.append((f, x1, x2, arrowTopY + Double(chosen) * arrowPitch))
        }

        // 2) Assign staggered callout label rows cleanly beneath arrow tracks (grow dynamically up to 12 rows)
        let labelBandTopY = arrowTopY + Double(usedTracks - 1) * arrowPitch + arrowHalfH + 22.0
        let labelPitch = 20.0
        var rowRightEdge = Array(repeating: -1_000_000.0, count: 12)
        var usedLabelRows = 1
        var labelEntries: [(f: ExportFeatureItem, anchorX: Double, arrowBottomY: Double, labelX: Double, labelY: Double, estW: Double, display: String)] = []
        for a in arrowEntries {
            let display = a.f.label.count > 28 ? String(a.f.label.prefix(27)) + "…" : a.f.label
            let estW = Double(display.count) * 6.2 + 12.0
            let anchorX = (a.x1 + a.x2) / 2.0
            let labelX = min(max(anchorX, pad + estW / 2.0), w - pad - estW / 2.0)
            let leftE = labelX - estW / 2.0
            let rightE = labelX + estW / 2.0
            var chosenRow = -1
            for r in 0..<rowRightEdge.count {
                if leftE >= rowRightEdge[r] + 10.0 {
                    chosenRow = r
                    break
                }
            }
            if chosenRow >= 0 {
                rowRightEdge[chosenRow] = max(rowRightEdge[chosenRow], rightE)
                usedLabelRows = max(usedLabelRows, chosenRow + 1)
                labelEntries.append((a.f, anchorX, a.y + arrowHalfH, labelX, labelBandTopY + Double(chosenRow) * labelPitch, estW, display))
            }
        }

        let h = max(260.0, labelBandTopY + Double(usedLabelRows) * labelPitch + 18.0)

        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>",
            "<text x=\"\(Int(pad))\" y=\"28\" font-family=\"Helvetica Neue,Arial,sans-serif\" font-size=\"15\" font-weight=\"700\" fill=\"#0f172a\">\(xmlEscape(name)) — \(length) bp (linear)</text>",
        ]

        for reg in hairpins {
            let rs = num(reg, "start"), re = num(reg, "end")
            if re > rs {
                let rx = xFor(rs), rw = max(3.0, xFor(re) - rx)
                parts.append(String(format: "<rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"14\" fill=\"#f97316\" fill-opacity=\"0.30\" stroke=\"#ea580c\" stroke-width=\"1\"/>", rx, backboneY - 24, rw))
            }
        }

        for m in searchMatches.prefix(120) {
            let rx = xFor(m.start), rw = max(2.5, xFor(m.end) - rx)
            parts.append(String(format: "<rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"18\" fill=\"#ec4899\" fill-opacity=\"0.42\"/>", rx, backboneY - 9, rw))
        }

        parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#334155\" stroke-width=\"2\"/>", pad, backboneY, w - pad, backboneY))
        let span = max(0, length)
        let ticks = min(10, span)
        for i in 0...ticks {
            let divisor = max(1, ticks)
            let bp = (span / divisor) * i + ((span % divisor) * i) / divisor
            let x = xFor(bp)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#64748b\" stroke-width=\"1\"/>", x, backboneY - 5, x, backboneY + 5))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#475569\">%ld</text>", x, backboneY + 18, bp))
        }

        let siteRowYs = [backboneY - 34.0, backboneY - 50.0, backboneY - 66.0]
        var siteRowRight = Array(repeating: -1_000_000.0, count: siteRowYs.count)
        for site in restrictionSites.sorted(by: { $0.pos < $1.pos }).prefix(60) {
            let x = xFor(site.pos)
            let tickTop = backboneY - 20.0
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#7c3aed\" stroke-width=\"1\"/>", x, tickTop, x, backboneY))
            let txt = "\(site.enzyme) (\(site.pos))"
            let estW = Double(txt.count) * 5.8 + 10.0
            let clampedX = min(max(x, pad + estW / 2.0), w - pad - estW / 2.0)
            let leftX = clampedX - estW / 2.0
            var chosenRow = -1
            for r in 0..<siteRowYs.count {
                if leftX >= siteRowRight[r] + 6.0 {
                    chosenRow = r
                    break
                }
            }
            if chosenRow >= 0 {
                let y = siteRowYs[chosenRow]
                if chosenRow > 0 || abs(clampedX - x) > 1.5 {
                    parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#7c3aed\" stroke-opacity=\"0.42\" stroke-width=\"0.9\"/>", x, tickTop, clampedX, y + 3.0))
                }
                parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"9.5\" font-weight=\"600\" fill=\"#6d28d9\">%@</text>", clampedX, y, xmlEscape(txt)))
                siteRowRight[chosenRow] = clampedX + estW / 2.0
            }
        }

        // Leader lines (straight vertical whenever anchor sits over label span; smooth cubic Bézier otherwise)
        for lbl in labelEntries {
            let labelLeft = lbl.labelX - lbl.estW / 2.0
            let labelRight = lbl.labelX + lbl.estW / 2.0
            let labelTop = lbl.labelY - 8.5
            if lbl.anchorX >= labelLeft + 4.0 && lbl.anchorX <= labelRight - 4.0 {
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1\"/>",
                                    lbl.anchorX, lbl.arrowBottomY, lbl.anchorX, labelTop, lbl.f.hexColor))
            } else {
                let midY = (lbl.arrowBottomY + labelTop) / 2.0
                parts.append(String(format: "<path d=\"M %.1f %.1f C %.1f %.1f %.1f %.1f %.1f %.1f\" fill=\"none\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1\"/>",
                                    lbl.anchorX, lbl.arrowBottomY, lbl.anchorX, midY, lbl.labelX, midY, lbl.labelX, labelTop, lbl.f.hexColor))
            }
        }

        // Feature arrows
        for a in arrowEntries {
            let fw = a.x2 - a.x1
            let head = min(9.0, fw * 0.35)
            let y = a.y
            let pts: String
            if a.f.strand >= 0 {
                pts = String(format: "%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f",
                             a.x1, y - arrowHalfH, a.x2 - head, y - arrowHalfH, a.x2, y, a.x2 - head, y + arrowHalfH, a.x1, y + arrowHalfH)
            } else {
                pts = String(format: "%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f",
                             a.x2, y - arrowHalfH, a.x1 + head, y - arrowHalfH, a.x1, y, a.x1 + head, y + arrowHalfH, a.x2, y + arrowHalfH)
            }
            parts.append("<polygon points=\"\(pts)\" fill=\"\(a.f.hexColor)\" fill-opacity=\"0.88\" stroke=\"#1e293b\" stroke-width=\"0.6\"/>")
        }

        // Callout labels
        for lbl in labelEntries {
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"10\" font-weight=\"600\" fill=\"%@\">%@</text>",
                                lbl.labelX, lbl.labelY + 3.0, lbl.f.hexColor, xmlEscape(lbl.display)))
        }

        if let prod = selection["product"] as? Object {
            let ps = num(prod, "start"), pe = num(prod, "end")
            if pe > ps {
                parts.append(String(format: "<rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"8\" fill=\"#16a34a\" fill-opacity=\"0.35\"/>", xFor(ps), backboneY - 12, max(2.0, xFor(pe) - xFor(ps))))
            }
        }
        if let fwd = selection["forward"] as? Object {
            let x1 = xFor(num(fwd, "start")), x2 = max(x1 + 8, xFor(num(fwd, "end")))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#16a34a\" stroke-width=\"3\"/>", x1, backboneY - 16, x2, backboneY - 16))
        }
        if let rev = selection["reverse"] as? Object {
            let x1 = xFor(num(rev, "start")), x2 = max(x1 + 8, xFor(num(rev, "end")))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#dc2626\" stroke-width=\"3\"/>", x1, backboneY + 14, x2, backboneY + 14))
        }

        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }

    static func circularMapSVG(
        name: String,
        length: Int,
        features: [ExportFeatureItem],
        restrictionSites: [(enzyme: String, pos: Int)],
        selection: Object,
        hairpins: [Object],
        searchMatches: [SequenceSearchMatch]
    ) -> String {
        let w = 880.0, h = 680.0, cx = w / 2.0, cy = h / 2.0, r = 178.0
        let n = Double(max(1, length))
        func angle(_ bp: Int) -> Double { (Double(bp) / n) * 2.0 * .pi - .pi / 2.0 }
        func ptA(_ a: Double, _ rad: Double) -> (Double, Double) {
            (cx + cos(a) * rad, cy + sin(a) * rad)
        }
        func pt(_ bp: Int, _ rad: Double) -> (Double, Double) { ptA(angle(bp), rad) }
        func arcPathA(_ a1: Double, _ a2: Double, _ rad: Double) -> String {
            let span = a2 >= a1 ? (a2 - a1) : (2.0 * .pi - a1 + a2)
            let large = span > .pi ? 1 : 0
            let (x1, y1) = ptA(a1, rad)
            let (x2, y2) = ptA(a2, rad)
            // SVG omits a single arc with coincident endpoints. Use two arcs for a full turn.
            if span >= 2.0 * Double.pi - 1e-10 {
                let (mx, my) = ptA(a1 + .pi, rad)
                return String(format: "M %.2f %.2f A %.2f %.2f 0 0 1 %.2f %.2f A %.2f %.2f 0 0 1 %.2f %.2f",
                              x1, y1, rad, rad, mx, my, rad, rad, x1, y1)
            }
            return String(format: "M %.2f %.2f A %.2f %.2f 0 %ld 1 %.2f %.2f", x1, y1, rad, rad, large, x2, y2)
        }
        func arcPath(_ s: Int, _ e: Int, _ rad: Double) -> String {
            arcPathA(angle(s), angle(e), rad)
        }

        let displayName = name.count > 22 ? String(name.prefix(21)) + "…" : name
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>",
            String(format: "<circle cx=\"%.1f\" cy=\"%.1f\" r=\"%.1f\" fill=\"none\" stroke=\"#334155\" stroke-width=\"2.2\"/>", cx, cy, r),
            String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Helvetica Neue,Arial,sans-serif\" font-size=\"15.5\" font-weight=\"700\" fill=\"#0f172a\">%@</text>", cx, cy - 6, xmlEscape(displayName)),
            String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"11.5\" fill=\"#475569\">%ld bp · circular</text>", cx, cy + 14, length),
        ]

        // Clean inner quadrant ticks with inward-safe anchors
        let q1 = Int(0.25 * n), q2 = Int(0.5 * n), q3 = Int(0.75 * n)
        for bp in [0, q1, q2, q3] {
            let (x1, y1) = pt(bp, r - 5), (x2, y2) = pt(bp, r + 5)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#64748b\" stroke-width=\"1.2\"/>", x1, y1, x2, y2))
        }
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">0</text>", cx, cy - r + 18))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%ld</text>", cx + r - 11, cy + 3.5, q1))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%ld</text>", cx, cy + r - 11, q2))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"start\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%ld</text>", cx - r + 11, cy + 3.5, q3))

        for reg in hairpins {
            let rs = num(reg, "start"), re = num(reg, "end")
            if re > rs {
                parts.append("<path d=\"\(arcPath(rs, re, r - 7))\" fill=\"none\" stroke=\"#f97316\" stroke-width=\"5\" stroke-opacity=\"0.75\"/>")
            }
        }
        for m in searchMatches.prefix(100) {
            parts.append("<path d=\"\(arcPath(m.start, m.end, r))\" fill=\"none\" stroke=\"#ec4899\" stroke-width=\"8\" stroke-opacity=\"0.65\"/>")
        }

        // Exterior greedy-packed feature arcs
        struct SvgCallout {
            let label: String
            let hex: String
            let ax: Double
            let ay: Double
            let midA: Double
            let idealY: Double
            var finalY: Double
        }
        var trackEnds = [-1.0, -1.0, -1.0]
        var maxTrack = 0
        var arcRecords: [(f: ExportFeatureItem, rad: Double, midA: Double)] = []
        for f in features.sorted(by: { $0.start == $1.start ? $0.end > $1.end : $0.start < $1.start }) {
            let sA = (Double(f.start) / n) * 2.0 * .pi
            let span = max(0.045, (max(1, Double(f.end) - Double(f.start)) / n) * 2.0 * .pi)
            let eA = sA + span
            var chosen = 0
            var found = false
            for t in 0..<3 {
                if sA >= trackEnds[t] + 0.028 { chosen = t; found = true; break }
            }
            if !found { chosen = (0..<3).min(by: { trackEnds[$0] < trackEnds[$1] }) ?? 0 }
            trackEnds[chosen] = max(trackEnds[chosen], eA)
            maxTrack = max(maxTrack, chosen)
            let fr = r + 12.0 + Double(chosen) * 14.0
            let startRad = sA - .pi / 2.0
            let endRad = eA - .pi / 2.0
            parts.append("<path d=\"\(arcPathA(startRad, endRad, fr))\" fill=\"none\" stroke=\"\(f.hexColor)\" stroke-width=\"9\" stroke-opacity=\"0.88\"/>")
            arcRecords.append((f, fr, (startRad + endRad) / 2.0))
        }
        let outerR = features.isEmpty ? (r + 12.0) : (r + 12.0 + Double(maxTrack) * 14.0 + 9.0)

        var rightList: [SvgCallout] = []
        var leftList: [SvgCallout] = []
        for rec in arcRecords.sorted(by: {
            Double($0.f.end) - Double($0.f.start) > Double($1.f.end) - Double($1.f.start)
        }) {
            let isRight = cos(rec.midA) >= 0
            if isRight && rightList.count >= 18 { continue }
            if !isRight && leftList.count >= 18 { continue }
            let (ax, ay) = ptA(rec.midA, rec.rad + 5.0)
            let iy = cy + sin(rec.midA) * (outerR + 20.0)
            let item = SvgCallout(label: rec.f.label, hex: rec.f.hexColor, ax: ax, ay: ay, midA: rec.midA, idealY: iy, finalY: iy)
            if isRight { rightList.append(item) } else { leftList.append(item) }
        }

        var lastA = -10.0
        for site in restrictionSites.sorted(by: { $0.pos < $1.pos }).prefix(48) {
            let a = angle(site.pos)
            let (x1, y1) = ptA(a, r - 3), (x2, y2) = ptA(a, outerR + 6)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#7c3aed\" stroke-opacity=\"0.6\" stroke-width=\"1.0\"/>", x1, y1, x2, y2))
            if a - lastA >= 0.24 {
                let isRight = cos(a) >= 0
                if (isRight && rightList.count < 20) || (!isRight && leftList.count < 20) {
                    let iy = cy + sin(a) * (outerR + 24.0)
                    let item = SvgCallout(label: "\(site.enzyme) (\(site.pos))", hex: "#6d28d9", ax: x2, ay: y2, midA: a, idealY: iy, finalY: iy)
                    if isRight { rightList.append(item) } else { leftList.append(item) }
                    lastA = a
                }
            }
        }

        func relax(_ raw: [SvgCallout], isRight: Bool) -> [SvgCallout] {
            var arr = raw.sorted {
                if $0.idealY != $1.idealY { return $0.idealY < $1.idealY }
                return isRight ? ($0.midA < $1.midA) : ($0.midA > $1.midA)
            }
            let ys = GelLabelLayout.relaxVertical(arr.map(\.idealY), minY: 26.0, maxY: h - 26.0, minGap: 18.0)
            for i in arr.indices { arr[i].finalY = ys[i] }
            return arr
        }

        let rightX = cx + outerR + 34.0
        let leftX = cx - outerR - 34.0
        for item in relax(rightList, isRight: true) {
            let (kx, _) = ptA(item.midA, outerR + 14.0)
            let ex = max(kx + 8.0, rightX - 14.0)
            let display = item.label.count > 24 ? String(item.label.prefix(23)) + "…" : item.label
            parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1.1\"/>", item.ax, item.ay, ex, item.finalY, rightX - 4.0, item.finalY, item.hex))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"start\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"10.5\" font-weight=\"600\" fill=\"%@\">%@</text>", rightX, item.finalY + 3.5, item.hex, xmlEscape(display)))
        }
        for item in relax(leftList, isRight: false) {
            let (kx, _) = ptA(item.midA, outerR + 14.0)
            let ex = min(kx - 8.0, leftX + 14.0)
            let display = item.label.count > 24 ? String(item.label.prefix(23)) + "…" : item.label
            parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1.1\"/>", item.ax, item.ay, ex, item.finalY, leftX + 4.0, item.finalY, item.hex))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"10.5\" font-weight=\"600\" fill=\"%@\">%@</text>", leftX, item.finalY + 3.5, item.hex, xmlEscape(display)))
        }

        if let prod = selection["product"] as? Object {
            parts.append("<path d=\"\(arcPath(num(prod, "start"), num(prod, "end"), r - 4))\" fill=\"none\" stroke=\"#16a34a\" stroke-width=\"5\" stroke-opacity=\"0.4\"/>")
        }
        if let fwd = selection["forward"] as? Object {
            parts.append("<path d=\"\(arcPath(num(fwd, "start"), num(fwd, "end"), r - 7))\" fill=\"none\" stroke=\"#16a34a\" stroke-width=\"3.5\"/>")
        }
        if let rev = selection["reverse"] as? Object {
            parts.append("<path d=\"\(arcPath(num(rev, "start"), num(rev, "end"), r - 11))\" fill=\"none\" stroke=\"#dc2626\" stroke-width=\"3.5\"/>")
        }

        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }

    static func virtualGelSVG(sizes: [Int], title: String) -> String {
        let plan = GelLabelLayout.dnaPlan(for: sizes)
        let hasOffScale = !plan.offScaleLow.isEmpty
        let offZoneH = hasOffScale ? max(38.0, Double(plan.offScaleLow.count) * 16.0 + 18.0) : 0.0
        let resolvingMinH = max(292.0, Double(plan.resolving.count) * 19.0 + 42.0)
        let gelTop = 64.0
        let gelBottom = gelTop + resolvingMinH
        let dividerY = gelBottom + 16.0
        let offZoneTop = dividerY + 14.0
        let offZoneBottom = dividerY + offZoneH - 12.0
        let w = 344.0
        let h = hasOffScale ? (dividerY + offZoneH + 10.0) : (gelBottom + 24.0)

        let ladLabelX = 54.0
        let ladX1 = 64.0, ladX2 = 122.0
        let bandX1 = 148.0, bandX2 = 224.0
        let leaderStartX = bandX2 + 2.0
        let leaderMid1X = bandX2 + 7.0
        let leaderMid2X = bandX2 + 20.0
        let leaderEndX = bandX2 + 25.0
        let sampleLabelX = bandX2 + 28.0

        func yPos(_ bp: Int) -> Double {
            GelLabelLayout.logY(Double(bp), scaleMin: plan.scaleMinBp, scaleMax: plan.scaleMaxBp, topY: gelTop, bottomY: gelBottom)
        }

        let displayTitle = title.count > 36 ? String(title.prefix(35)) + "…" : title
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h.rounded(.up)))\" viewBox=\"0 0 \(Int(w)) \(Int(h.rounded(.up)))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" rx=\"8\" fill=\"#0f172a\"/>",
            "<text x=\"16\" y=\"24\" font-family=\"Helvetica Neue,Arial,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#f8fafc\">\(xmlEscape(displayTitle))</text>",
            "<text x=\"\(Int((ladX1 + ladX2) / 2.0))\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" font-weight=\"600\" fill=\"#94a3b8\">Ladder (bp)</text>",
            "<text x=\"\(Int((bandX1 + bandX2) / 2.0))\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" font-weight=\"600\" fill=\"#38bdf8\">Digest</text>",
            String(format: "<rect x=\"%.1f\" y=\"48\" width=\"%.1f\" height=\"5\" rx=\"1\" fill=\"none\" stroke=\"#64748b\" stroke-width=\"1\"/>", ladX1 + 6, ladX2 - ladX1 - 12),
            String(format: "<rect x=\"%.1f\" y=\"48\" width=\"%.1f\" height=\"5\" rx=\"1\" fill=\"none\" stroke=\"#38bdf8\" stroke-opacity=\"0.55\" stroke-width=\"1\"/>", bandX1 + 8, bandX2 - bandX1 - 16),
        ]

        // Ladder lane with balanced non-overlapping labels
        let ladderTrueYs = plan.ladder.map { yPos($0) }
        let ladderLabelYs = GelLabelLayout.relaxVertical(ladderTrueYs, minY: gelTop - 2.0, maxY: gelBottom + 2.0, minGap: 13.0)
        for (idx, bp) in plan.ladder.enumerated() {
            let y = ladderTrueYs[idx]
            let ly = ladderLabelYs[idx]
            let isRef = plan.refBands.contains(bp)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#e2e8f0\" stroke-width=\"%.1f\" stroke-opacity=\"%.2f\" stroke-linecap=\"round\"/>",
                                ladX1, y, ladX2, y, isRef ? 2.4 : 1.5, isRef ? 0.90 : 0.55))
            if abs(ly - y) > 1.5 {
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#94a3b8\" stroke-opacity=\"0.45\" stroke-width=\"0.9\"/>",
                                    ladLabelX + 2.0, ly, ladX1 - 2.0, y))
            }
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9.5\" font-weight=\"%@\" fill=\"%@\">%ld</text>",
                                ladLabelX, ly + 3.2, isRef ? "700" : "400", isRef ? "#f1f5f9" : "#cbd5e1", bp))
        }

        // Resolving sample bands (>= 100 bp) at exact log10(bp) positions with crisp separation & PAV callouts
        let resolvingYs = plan.resolving.map { yPos($0.sizeBp) }
        let resolvingDists = GelLabelLayout.minNeighborDistances(resolvingYs)
        let resolvingLabelYs = GelLabelLayout.relaxVertical(resolvingYs, minY: gelTop - 2.0, maxY: gelBottom + 2.0, minGap: 14.0)
        for (idx, grp) in plan.resolving.enumerated() {
            let y = resolvingYs[idx]
            let ly = resolvingLabelYs[idx]
            let isClose = resolvingDists[idx] < 4.5
            let isMulti = grp.count > 1
            let glowW = isClose ? 2.6 : (isMulti ? 5.6 : 4.4)
            let coreW = isClose ? 1.5 : (isMulti ? 2.8 : 2.1)
            let glowOpacity = isClose ? 0.18 : (isMulti ? 0.34 : 0.24)
            let coreHex = isMulti ? "#a5f3fc" : (isClose ? "#67e8f9" : "#22d3ee")
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#22d3ee\" stroke-width=\"%.1f\" stroke-opacity=\"%.2f\" stroke-linecap=\"round\"/>",
                                bandX1, y, bandX2, y, glowW, glowOpacity))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"%@\" stroke-width=\"%.1f\" stroke-linecap=\"round\"/>",
                                bandX1, y, bandX2, y, coreHex, coreW))
            if abs(ly - y) > 1.5 {
                parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"#38bdf8\" stroke-opacity=\"0.65\" stroke-width=\"1.0\"/>",
                                    leaderStartX, y, leaderMid1X, y, leaderMid2X, ly, leaderEndX, ly))
            }
            let lbl = isMulti ? "\(grp.sizeBp) bp ×\(grp.count)" : "\(grp.sizeBp) bp"
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9.5\" font-weight=\"600\" fill=\"#67e8f9\">%@</text>",
                                sampleLabelX, ly + 3.2, xmlEscape(lbl)))
        }

        // Clearly separated off-scale (<100 bp) dye-front zone
        if hasOffScale {
            parts.append(String(format: "<rect x=\"12\" y=\"%.1f\" width=\"%.1f\" height=\"%.1f\" rx=\"4\" fill=\"#f59e0b\" fill-opacity=\"0.07\"/>",
                                dividerY + 2.0, w - 24.0, offZoneH - 4.0))
            parts.append(String(format: "<line x1=\"16\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#f59e0b\" stroke-opacity=\"0.50\" stroke-width=\"1.0\" stroke-dasharray=\"4,3\"/>",
                                dividerY, w - 16.0, dividerY))
            let offMidY = (offZoneTop + offZoneBottom) * 0.5
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9\" font-weight=\"600\" fill=\"#fbbf24\">&lt;100</text>",
                                ladLabelX, offMidY + 3.0))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"8.5\" fill=\"#94a3b8\">dye front</text>",
                                (ladX1 + ladX2) * 0.5, offMidY + 3.0))

            let minOff = Double(plan.offScaleLow.last?.sizeBp ?? 1)
            let maxOff = Double(plan.offScaleLow.first?.sizeBp ?? 99)
            let offYs = plan.offScaleLow.map {
                GelLabelLayout.offScaleLowY(Double($0.sizeBp), minVal: minOff, maxVal: maxOff, zoneTop: offZoneTop, zoneBottom: offZoneBottom)
            }
            let offLabelYs = GelLabelLayout.relaxVertical(offYs, minY: offZoneTop - 2.0, maxY: offZoneBottom + 2.0, minGap: 14.0)
            for (idx, grp) in plan.offScaleLow.enumerated() {
                let y = offYs[idx]
                let ly = offLabelYs[idx]
                let isMulti = grp.count > 1
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#fbbf24\" stroke-width=\"%.1f\" stroke-opacity=\"0.28\" stroke-linecap=\"round\"/>",
                                    bandX1, y, bandX2, y, isMulti ? 5.0 : 3.8))
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#fcd34d\" stroke-width=\"%.1f\" stroke-dasharray=\"5,2\" stroke-linecap=\"round\"/>",
                                    bandX1, y, bandX2, y, isMulti ? 2.4 : 1.8))
                if abs(ly - y) > 1.5 {
                    parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"#fbbf24\" stroke-opacity=\"0.68\" stroke-width=\"1.0\"/>",
                                        leaderStartX, y, leaderMid1X, y, leaderMid2X, ly, leaderEndX, ly))
                }
                let lbl = isMulti ? "\(grp.sizeBp) bp ×\(grp.count) (<100)" : "\(grp.sizeBp) bp (<100)"
                parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9.5\" font-weight=\"600\" fill=\"#fcd34d\">%@</text>",
                                    sampleLabelX, ly + 3.2, xmlEscape(lbl)))
            }
        }

        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }

    static func virtualSDSPageSVG(bands: [(label: String, kda: Double)], title: String) -> String {
        let plan = GelLabelLayout.sdsPlan(for: bands)
        let hasOffScale = !plan.offScaleLow.isEmpty
        let offZoneH = hasOffScale ? max(38.0, Double(plan.offScaleLow.count) * 16.0 + 18.0) : 0.0
        let resolvingMinH = max(296.0, Double(plan.resolving.count) * 19.0 + 46.0)
        let gelTop = 64.0
        let gelBottom = gelTop + resolvingMinH
        let dividerY = gelBottom + 16.0
        let offZoneTop = dividerY + 14.0
        let offZoneBottom = dividerY + offZoneH - 12.0
        let w = 368.0
        let h = hasOffScale ? (dividerY + offZoneH + 10.0) : (gelBottom + 24.0)

        let ladLabelX = 48.0
        let ladX1 = 58.0, ladX2 = 112.0
        let bandX1 = 138.0, bandX2 = 216.0
        let leaderStartX = bandX2 + 2.0
        let leaderMid1X = bandX2 + 7.0
        let leaderMid2X = bandX2 + 20.0
        let leaderEndX = bandX2 + 25.0
        let sampleLabelX = bandX2 + 28.0

        func yPos(_ kda: Double) -> Double {
            GelLabelLayout.logY(kda, scaleMin: plan.scaleMinKda, scaleMax: plan.scaleMaxKda, topY: gelTop, bottomY: gelBottom)
        }

        let displayTitle = title.count > 38 ? String(title.prefix(37)) + "…" : title
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h.rounded(.up)))\" viewBox=\"0 0 \(Int(w)) \(Int(h.rounded(.up)))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" rx=\"8\" fill=\"#e8f0fc\" stroke=\"#94a3b8\" stroke-width=\"1\"/>",
            "<text x=\"16\" y=\"24\" font-family=\"Helvetica Neue,Arial,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#1e293b\">\(xmlEscape(displayTitle))</text>",
            "<text x=\"\(Int((ladX1 + ladX2) / 2.0))\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" font-weight=\"600\" fill=\"#475569\">Marker (kDa)</text>",
            "<text x=\"\(Int((bandX1 + bandX2) / 2.0))\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" font-weight=\"600\" fill=\"#1d4ed8\">SDS-PAGE</text>",
            String(format: "<rect x=\"%.1f\" y=\"48\" width=\"%.1f\" height=\"5\" rx=\"1\" fill=\"none\" stroke=\"#94a3b8\" stroke-width=\"1\"/>", ladX1 + 6, ladX2 - ladX1 - 12),
            String(format: "<rect x=\"%.1f\" y=\"48\" width=\"%.1f\" height=\"5\" rx=\"1\" fill=\"none\" stroke=\"#3b82f6\" stroke-opacity=\"0.55\" stroke-width=\"1\"/>", bandX1 + 8, bandX2 - bandX1 - 16),
        ]

        let ladderTrueYs = plan.ladder.map { yPos($0) }
        let ladderLabelYs = GelLabelLayout.relaxVertical(ladderTrueYs, minY: gelTop - 2.0, maxY: gelBottom + 2.0, minGap: 13.0)
        for (idx, kda) in plan.ladder.enumerated() {
            let y = ladderTrueYs[idx]
            let ly = ladderLabelYs[idx]
            let isRef = plan.refBands.contains(kda)
            let color = isRef ? "#db2777" : "#4f46e5"
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"%@\" stroke-width=\"%.1f\" stroke-opacity=\"0.85\" stroke-linecap=\"round\"/>",
                                ladX1, y, ladX2, y, color, isRef ? 2.8 : 1.8))
            if abs(ly - y) > 1.5 {
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#64748b\" stroke-opacity=\"0.45\" stroke-width=\"0.9\"/>",
                                    ladLabelX + 2.0, ly, ladX1 - 2.0, y))
            }
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9.5\" font-weight=\"%@\" fill=\"%@\">%ld</text>",
                                ladLabelX, ly + 3.2, isRef ? "700" : "400", isRef ? "#9d174d" : "#334155", Int(kda)))
        }

        let resolvingYs = plan.resolving.map { yPos($0.kda) }
        let resolvingDists = GelLabelLayout.minNeighborDistances(resolvingYs)
        let resolvingLabelYs = GelLabelLayout.relaxVertical(resolvingYs, minY: gelTop - 2.0, maxY: gelBottom + 2.0, minGap: 14.0)
        for (idx, band) in plan.resolving.enumerated() {
            let y = resolvingYs[idx]
            let ly = resolvingLabelYs[idx]
            let isClose = resolvingDists[idx] < 4.5
            let coreW = isClose ? 1.8 : 3.0
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#1d4ed8\" stroke-width=\"%.1f\" stroke-opacity=\"0.20\" stroke-linecap=\"round\"/>",
                                bandX1, y, bandX2, y, isClose ? 3.2 : 5.0))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#1d4ed8\" stroke-width=\"%.1f\" stroke-linecap=\"round\"/>",
                                bandX1, y, bandX2, y, coreW))
            if abs(ly - y) > 1.5 {
                parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"#1d4ed8\" stroke-opacity=\"0.55\" stroke-width=\"1.0\"/>",
                                    leaderStartX, y, leaderMid1X, y, leaderMid2X, ly, leaderEndX, ly))
            }
            let shortLabel = band.label.count > 9 ? String(band.label.prefix(8)) + "…" : band.label
            let txt = "\(shortLabel) (\(GelLabelLayout.kdaLabel(band.kda)) kDa)"
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9.2\" font-weight=\"600\" fill=\"#1e3a8a\">%@</text>",
                                sampleLabelX, ly + 3.2, xmlEscape(txt)))
        }

        if hasOffScale {
            parts.append(String(format: "<rect x=\"12\" y=\"%.1f\" width=\"%.1f\" height=\"%.1f\" rx=\"4\" fill=\"#1e40af\" fill-opacity=\"0.07\"/>",
                                dividerY + 2.0, w - 24.0, offZoneH - 4.0))
            parts.append(String(format: "<line x1=\"16\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#475569\" stroke-opacity=\"0.50\" stroke-width=\"1.0\" stroke-dasharray=\"4,3\"/>",
                                dividerY, w - 16.0, dividerY))
            let offMidY = (offZoneTop + offZoneBottom) * 0.5
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9\" font-weight=\"700\" fill=\"#475569\">&lt;10</text>",
                                ladLabelX, offMidY + 3.0))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"8.5\" fill=\"#64748b\">dye front</text>",
                                (ladX1 + ladX2) * 0.5, offMidY + 3.0))

            let minOff = plan.offScaleLow.last?.kda ?? 1.0
            let maxOff = plan.offScaleLow.first?.kda ?? 9.9
            let offYs = plan.offScaleLow.map {
                GelLabelLayout.offScaleLowY($0.kda, minVal: minOff, maxVal: maxOff, zoneTop: offZoneTop, zoneBottom: offZoneBottom)
            }
            let offLabelYs = GelLabelLayout.relaxVertical(offYs, minY: offZoneTop - 2.0, maxY: offZoneBottom + 2.0, minGap: 14.0)
            for (idx, band) in plan.offScaleLow.enumerated() {
                let y = offYs[idx]
                let ly = offLabelYs[idx]
                parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#2563eb\" stroke-width=\"2.0\" stroke-dasharray=\"5,2\" stroke-linecap=\"round\"/>",
                                    bandX1, y, bandX2, y))
                if abs(ly - y) > 1.5 {
                    parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"#2563eb\" stroke-opacity=\"0.55\" stroke-width=\"1.0\"/>",
                                        leaderStartX, y, leaderMid1X, y, leaderMid2X, ly, leaderEndX, ly))
                }
                let shortLabel = band.label.count > 8 ? String(band.label.prefix(7)) + "…" : band.label
                let txt = "\(shortLabel) (\(GelLabelLayout.kdaLabel(band.kda)) <10)"
                parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9.0\" font-weight=\"600\" fill=\"#1e40af\">%@</text>",
                                    sampleLabelX, ly + 3.2, xmlEscape(txt)))
            }
        }

        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }

    static func sangerTraceSVG(
        channels: [String: [Int]],
        peaks: [Int],
        calls: [Character],
        startSample: Int,
        endSample: Int,
        highlightSample: Int?,
        title: String
    ) -> String {
        let w = 960.0, h = 260.0, padL = 36.0, padR = 20.0, padT = 46.0, padB = 30.0
        let plotW = w - padL - padR, plotH = h - padT - padB
        let legendBases = ["A", "C", "G", "T"]
        let total = legendBases.compactMap { channels[$0]?.count }.max() ?? 0
        let a = min(max(0, startSample), total)
        let b = min(max(a, endSample), total)
        let window = "(samples " + (b > a ? "\(a)–\(b - 1)" : "—") + ")"
        var ymax = 10.0
        for base in legendBases {
            if let arr = channels[base], a < arr.count, let m = arr[a..<min(b, arr.count)].max() {
                ymax = max(ymax, Double(m))
            }
        }
        func xFor(_ sample: Int) -> Double {
            guard b - a > 1 else { return padL + plotW * 0.5 }
            return padL + (Double(sample - a) / Double(b - a - 1)) * plotW
        }
        func yFor(_ val: Int) -> Double { padT + plotH * (1.0 - Double(max(0, val)) / ymax) }

        let colors: [String: String] = ["A": "#16a34a", "C": "#2563eb", "G": "#334155", "T": "#dc2626"]
        let displayTitle = title.count > 64 ? String(title.prefix(63)) + "…" : title
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>",
            "<text x=\"\(Int(padL))\" y=\"22\" font-family=\"Helvetica Neue,Arial,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#0f172a\">\(xmlEscape(displayTitle)) \(window)</text>",
        ]
        for (idx, base) in legendBases.enumerated() {
            let lx = w - padR - Double(legendBases.count - 1 - idx) * 26.0
            parts.append(String(format: "<text x=\"%.1f\" y=\"22\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"10.5\" font-weight=\"700\" fill=\"%@\">%@</text>",
                                lx, colors[base] ?? "#334155", base))
        }
        for i in 0...4 {
            let y = padT + plotH * Double(i) / 4.0
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#e2e8f0\" stroke-width=\"1\"/>", padL, y, w - padR, y))
        }
        let tickCount = min(9, b - a)
        for i in 0..<tickCount {
            let sample = a + Int((Double(i) / Double(max(1, tickCount - 1))) * Double(b - a - 1))
            let xt = xFor(sample)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#cbd5e1\" stroke-width=\"1\"/>", xt, padT + plotH, xt, padT + plotH + 4.0))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"9.5\" fill=\"#64748b\">%ld</text>", xt, padT + plotH + 16.0, sample))
        }
        if let hl = highlightSample, hl >= a, hl < b {
            let xh = xFor(hl)
            parts.append(String(format: "<rect x=\"%.1f\" y=\"%.1f\" width=\"10\" height=\"%.1f\" fill=\"#f97316\" fill-opacity=\"0.22\"/>", xh - 5, padT - 12, plotH + 12))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#ea580c\" stroke-width=\"1.8\" stroke-dasharray=\"4,2\"/>", xh, padT - 12, xh, padT + plotH))
        }
        for base in legendBases {
            guard let arr = channels[base], a < min(b, arr.count) else { continue }
            let end = min(b, arr.count)
            if end - a == 1 {
                parts.append(String(format: "<circle cx=\"%.1f\" cy=\"%.1f\" r=\"1.6\" fill=\"%@\"/>",
                                    xFor(a), yFor(arr[a]), colors[base] ?? "#000000"))
                continue
            }
            let pts = (a..<end).map { String(format: "%.1f,%.1f", xFor($0), yFor(arr[$0])) }.joined(separator: " ")
            parts.append("<polyline fill=\"none\" stroke=\"\(colors[base] ?? "#000000")\" stroke-width=\"1.4\" points=\"\(pts)\"/>")
        }
        var lastX = -100.0
        for (pk, ch) in zip(peaks, calls) where pk >= a && pk < b {
            let xp = xFor(pk)
            if xp - lastX >= 10.0 {
                let s = String(ch)
                parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10.5\" font-weight=\"700\" fill=\"%@\">%@</text>", xp, padT - 6, colors[s] ?? "#334155", xmlEscape(s)))
                lastX = xp
            }
        }
        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }
}
