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

enum VectorExporter {
    static func xmlEscape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;")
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
            return palette[index % palette.count]
        }
    }

    @MainActor
    static func renderVectorPDF<V: View>(_ view: V, width: CGFloat, height: CGFloat) -> Data? {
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
        let w = 960.0, pad = 42.0, usable = w - 2.0 * pad, backboneY = 108.0
        let n = Double(max(1, length))
        func xFor(_ bp: Int) -> Double { pad + (Double(bp) / n) * usable }

        // 1) Assign genomic-coordinate arrow tracks (decoupled from label width)
        let sortedFeatures = features.sorted { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }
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
                if f.start >= trackEndBp[t] + bpGap {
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

        // 2) Assign staggered callout label rows cleanly beneath arrow tracks
        let labelBandTopY = arrowTopY + Double(usedTracks - 1) * arrowPitch + arrowHalfH + 22.0
        let labelPitch = 20.0
        var rowRightEdge = Array(repeating: -1_000_000.0, count: 6)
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
            for r in 0..<6 {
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
        let ticks = 10
        for i in 0...ticks {
            let bp = Int((Double(i) / Double(ticks)) * n)
            let x = xFor(bp)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#64748b\" stroke-width=\"1\"/>", x, backboneY - 5, x, backboneY + 5))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#475569\">%d</text>", x, backboneY + 18, bp))
        }

        var siteRowRight = [-100.0, -100.0]
        for site in restrictionSites.sorted(by: { $0.pos < $1.pos }).prefix(60) {
            let x = xFor(site.pos)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#7c3aed\" stroke-width=\"1\"/>", x, backboneY - 20, x, backboneY))
            let txt = "\(site.enzyme) (\(site.pos))"
            let estW = Double(txt.count) * 5.8 + 10.0
            let leftX = x - estW / 2.0
            let row = leftX >= siteRowRight[0] + 6 ? 0 : (leftX >= siteRowRight[1] + 6 ? 1 : -1)
            if row >= 0 {
                let y = row == 0 ? 52.0 : 68.0
                let clampedX = min(max(x, pad + estW / 2.0), w - pad - estW / 2.0)
                parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"9.5\" font-weight=\"600\" fill=\"#6d28d9\">%@</text>", clampedX, y, xmlEscape(txt)))
                siteRowRight[row] = clampedX + estW / 2.0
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
        let w = 840.0, h = 680.0, cx = w / 2.0, cy = h / 2.0, r = 178.0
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
            return String(format: "M %.2f %.2f A %.2f %.2f 0 %d 1 %.2f %.2f", x1, y1, rad, rad, large, x2, y2)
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
            String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"11.5\" fill=\"#475569\">%d bp · circular</text>", cx, cy + 14, length),
        ]

        // Clean inner quadrant ticks with inward-safe anchors
        let q1 = Int(0.25 * n), q2 = Int(0.5 * n), q3 = Int(0.75 * n)
        for bp in [0, q1, q2, q3] {
            let (x1, y1) = pt(bp, r - 5), (x2, y2) = pt(bp, r + 5)
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#64748b\" stroke-width=\"1.2\"/>", x1, y1, x2, y2))
        }
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">0</text>", cx, cy - r + 18))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%d</text>", cx + r - 11, cy + 3.5, q1))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%d</text>", cx, cy + r - 11, q2))
        parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"start\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#64748b\">%d</text>", cx - r + 11, cy + 3.5, q3))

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
        for f in features.sorted(by: { ($0.start, -($0.end - $0.start)) < ($1.start, -($1.end - $1.start)) }) {
            let sA = (Double(f.start) / n) * 2.0 * .pi
            let span = max(0.045, (Double(max(1, f.end - f.start)) / n) * 2.0 * .pi)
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
        for rec in arcRecords.sorted(by: { ($0.f.end - $0.f.start) > ($1.f.end - $1.f.start) }) {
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

        func relax(_ raw: [SvgCallout]) -> [SvgCallout] {
            var arr = raw.sorted { $0.idealY < $1.idealY }
            let minY = 26.0, maxY = h - 26.0, gap = 18.0
            for i in 0..<arr.count { arr[i].finalY = min(max(arr[i].idealY, minY), maxY) }
            if arr.count > 1 {
                for i in 1..<arr.count where arr[i].finalY < arr[i - 1].finalY + gap {
                    arr[i].finalY = arr[i - 1].finalY + gap
                }
                if arr[arr.count - 1].finalY > maxY {
                    arr[arr.count - 1].finalY = maxY
                    for i in stride(from: arr.count - 2, through: 0, by: -1) where arr[i].finalY > arr[i + 1].finalY - gap {
                        arr[i].finalY = arr[i + 1].finalY - gap
                    }
                }
            }
            return arr
        }

        let rightX = cx + outerR + 34.0
        let leftX = cx - outerR - 34.0
        for item in relax(rightList) {
            let (kx, _) = ptA(item.midA, outerR + 14.0)
            let ex = max(kx + 8.0, rightX - 14.0)
            parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1.1\"/>", item.ax, item.ay, ex, item.finalY, rightX - 4.0, item.finalY, item.hex))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"start\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"10.5\" font-weight=\"600\" fill=\"%@\">%@</text>", rightX, item.finalY + 3.5, item.hex, xmlEscape(item.label)))
        }
        for item in relax(leftList) {
            let (kx, _) = ptA(item.midA, outerR + 14.0)
            let ex = min(kx - 8.0, leftX + 14.0)
            parts.append(String(format: "<polyline points=\"%.1f,%.1f %.1f,%.1f %.1f,%.1f\" fill=\"none\" stroke=\"%@\" stroke-opacity=\"0.55\" stroke-width=\"1.1\"/>", item.ax, item.ay, ex, item.finalY, leftX + 4.0, item.finalY, item.hex))
            parts.append(String(format: "<text x=\"%.1f\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"10.5\" font-weight=\"600\" fill=\"%@\">%@</text>", leftX, item.finalY + 3.5, item.hex, xmlEscape(item.label)))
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
        let w = 280.0, h = 380.0
        let ladder = [10000, 5000, 3000, 2000, 1000, 500, 250, 100]
        let minLog = log10(80.0), maxLog = log10(15000.0)
        func yPos(_ bp: Int) -> Double {
            let v = min(max(log10(Double(max(bp, 80))), minLog), maxLog)
            return 48.0 + ((maxLog - v) / (maxLog - minLog)) * (h - 72.0)
        }
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" rx=\"8\" fill=\"#0f172a\"/>",
            "<text x=\"16\" y=\"24\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#f8fafc\">\(xmlEscape(title))</text>",
            "<text x=\"76\" y=\"40\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#94a3b8\">Ladder (bp)</text>",
            "<text x=\"196\" y=\"40\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#38bdf8\">Digest</text>",
        ]
        for bp in ladder {
            let y = yPos(bp)
            parts.append(String(format: "<line x1=\"56\" y1=\"%.1f\" x2=\"108\" y2=\"%.1f\" stroke=\"#e2e8f0\" stroke-width=\"2.2\" stroke-opacity=\"0.75\"/>", y, y))
            parts.append(String(format: "<text x=\"48\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9.5\" fill=\"#cbd5e1\">%d</text>", y + 3, bp))
        }
        for bp in sizes {
            let y = yPos(bp)
            parts.append(String(format: "<line x1=\"146\" y1=\"%.1f\" x2=\"226\" y2=\"%.1f\" stroke=\"#22d3ee\" stroke-width=\"3.2\"/>", y, y))
            parts.append(String(format: "<text x=\"234\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9.5\" fill=\"#67e8f9\">%d</text>", y + 3, bp))
        }
        parts.append("</svg>")
        return parts.joined(separator: "\n") + "\n"
    }

    static func virtualSDSPageSVG(bands: [(label: String, kda: Double)], title: String) -> String {
        let w = 300.0, h = 400.0
        let ladder: [Double] = [250, 150, 100, 75, 50, 37, 25, 20, 15, 10]
        let minLog = log10(10.0), maxLog = log10(250.0)
        func yPos(_ kda: Double) -> Double {
            let v = min(max(log10(max(kda, 8.0)), minLog), maxLog)
            return 50.0 + ((maxLog - v) / (maxLog - minLog)) * (h - 74.0)
        }
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" rx=\"8\" fill=\"#e8f0fc\" stroke=\"#94a3b8\" stroke-width=\"1\"/>",
            "<text x=\"16\" y=\"24\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#1e293b\">\(xmlEscape(title))</text>",
            "<text x=\"82\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#475569\">Marker (kDa)</text>",
            "<text x=\"200\" y=\"42\" text-anchor=\"middle\" font-family=\"Menlo,monospace\" font-size=\"10\" fill=\"#1d4ed8\">SDS-PAGE</text>",
        ]
        for kda in ladder {
            let y = yPos(kda)
            let isRef = (kda == 75 || kda == 25)
            let color = isRef ? "#db2777" : "#4f46e5"
            parts.append(String(format: "<line x1=\"56\" y1=\"%.1f\" x2=\"110\" y2=\"%.1f\" stroke=\"%@\" stroke-width=\"%.1f\" stroke-opacity=\"0.85\"/>", y, y, color, isRef ? 3.0 : 2.0))
            parts.append(String(format: "<text x=\"48\" y=\"%.1f\" text-anchor=\"end\" font-family=\"Menlo,monospace\" font-size=\"9.5\" fill=\"#334155\">%d</text>", y + 3, Int(kda)))
        }
        for band in bands {
            let y = yPos(band.kda)
            parts.append(String(format: "<line x1=\"146\" y1=\"%.1f\" x2=\"228\" y2=\"%.1f\" stroke=\"#1d4ed8\" stroke-width=\"3.8\"/>", y, y))
            parts.append(String(format: "<text x=\"234\" y=\"%.1f\" font-family=\"Menlo,monospace\" font-size=\"9\" fill=\"#1e3a8a\">%@ (%.1f)</text>", y + 3, xmlEscape(String(band.label.prefix(8))), band.kda))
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
        let a = max(0, startSample), b = max(a + 1, endSample)
        var ymax = 10.0
        for base in ["A", "C", "G", "T"] {
            if let arr = channels[base], b <= arr.count {
                if let m = arr[a..<b].max() { ymax = max(ymax, Double(m)) }
            }
        }
        func xFor(_ sample: Int) -> Double { padL + (Double(sample - a) / Double(max(1, b - a - 1))) * plotW }
        func yFor(_ val: Int) -> Double { padT + plotH * (1.0 - Double(max(0, val)) / ymax) }

        let colors: [String: String] = ["A": "#16a34a", "C": "#2563eb", "G": "#334155", "T": "#dc2626"]
        var parts = [
            "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"\(Int(w))\" height=\"\(Int(h))\" viewBox=\"0 0 \(Int(w)) \(Int(h))\">",
            "<rect x=\"0\" y=\"0\" width=\"100%\" height=\"100%\" fill=\"#ffffff\"/>",
            "<text x=\"\(Int(padL))\" y=\"22\" font-family=\"Helvetica Neue,sans-serif\" font-size=\"13\" font-weight=\"700\" fill=\"#0f172a\">\(xmlEscape(title)) (samples \(a)–\(b - 1))</text>",
        ]
        for i in 0...4 {
            let y = padT + plotH * Double(i) / 4.0
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#e2e8f0\" stroke-width=\"1\"/>", padL, y, w - padR, y))
        }
        if let hl = highlightSample, hl >= a, hl < b {
            let xh = xFor(hl)
            parts.append(String(format: "<rect x=\"%.1f\" y=\"%.1f\" width=\"10\" height=\"%.1f\" fill=\"#f97316\" fill-opacity=\"0.22\"/>", xh - 5, padT - 12, plotH + 12))
            parts.append(String(format: "<line x1=\"%.1f\" y1=\"%.1f\" x2=\"%.1f\" y2=\"%.1f\" stroke=\"#ea580c\" stroke-width=\"1.8\" stroke-dasharray=\"4,2\"/>", xh, padT - 12, xh, padT + plotH))
        }
        for base in ["A", "C", "G", "T"] {
            guard let arr = channels[base], b <= arr.count else { continue }
            let pts = (a..<b).map { String(format: "%.1f,%.1f", xFor($0), yFor(arr[$0])) }.joined(separator: " ")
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
