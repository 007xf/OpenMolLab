import AppKit
import Foundation
import SwiftUI

private func pwFmt(_ val: Any?, _ fmt: String = "%.1f") -> String {
    (val as? Double).map { String(format: fmt, $0) } ?? "—"
}

@MainActor private func pwCopy(_ c: Client, _ text: String, _ zh: String, _ en: String) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(text, forType: .string)
    c.status = c.t(zh, en)
}

@MainActor private func pwJumpToRange(_ c: Client, start: Int, end: Int) {
    c.ed.start = String(max(0, start))
    c.ed.end = String(max(start + 1, end))
    c.status = c.t("已在主序列图谱定位区间 [\(start)–\(end))", "Focused range [\(start)–\(end)) on sequence map")
}

// MARK: - Shared Horizontal Feature Track Bar

@MainActor private struct LinearSpanTrackBar: View {
    let totalLength: Int
    let spans: [(start: Int, end: Int, color: Color, label: String)]
    let emptyLabel: String
    var staggerOverlaps: Bool = false

    private struct PlacedSegment {
        let start: Int
        let end: Int
        let color: Color
        let label: String
        let lane: Int
    }

    private func layoutSegments() -> (segments: [PlacedSegment], laneCount: Int) {
        let n = max(1, totalLength)
        var raw: [(start: Int, end: Int, color: Color, label: String)] = []
        for sp in spans {
            let s = min(n, max(0, sp.start))
            let e = min(n, max(0, sp.end))
            if e < s && staggerOverlaps {
                // Circular wrap-around read: split into [s, n) and [0, e)
                if s < n { raw.append((s, n, sp.color, sp.label)) }
                if e > 0 { raw.append((0, e, sp.color, sp.label)) }
            } else {
                let endClamped = min(n, max(s + 1, e > s ? e : n))
                raw.append((s, endClamped, sp.color, sp.label))
            }
        }
        if !staggerOverlaps {
            return (raw.map { PlacedSegment(start: $0.start, end: $0.end, color: $0.color, label: $0.label, lane: 0) }, 1)
        }
        let sorted = raw.sorted { ($0.start, $0.end) < ($1.start, $1.end) }
        let maxLanes = 4
        var laneEnds = Array(repeating: Int.min / 4, count: maxLanes)
        var usedLanes = 1
        var out: [PlacedSegment] = []
        out.reserveCapacity(sorted.count)
        for seg in sorted {
            var chosen = -1
            for l in 0..<maxLanes {
                if seg.start >= laneEnds[l] {
                    chosen = l
                    break
                }
            }
            if chosen == -1 {
                chosen = (0..<maxLanes).min(by: { laneEnds[$0] < laneEnds[$1] }) ?? 0
            }
            laneEnds[chosen] = max(laneEnds[chosen], seg.end)
            usedLanes = max(usedLanes, chosen + 1)
            out.append(PlacedSegment(start: seg.start, end: seg.end, color: seg.color, label: seg.label, lane: chosen))
        }
        return (out, usedLanes)
    }

    var body: some View {
        let plan = layoutSegments()
        let barH: CGFloat = 12
        let pitch: CGFloat = 15
        let trackH: CGFloat = staggerOverlaps ? (CGFloat(plan.laneCount) * pitch + 3) : 16

        VStack(alignment: .leading, spacing: 4) {
            GeometryReader { geo in
                let w = max(1, geo.size.width)
                let n = max(1, totalLength)
                ZStack(alignment: .topLeading) {
                    RoundedRectangle(cornerRadius: 5)
                        .fill(Color.secondary.opacity(0.14))
                        .frame(height: trackH)
                    ForEach(Array(plan.segments.enumerated()), id: \.offset) { _, seg in
                        let x = w * CGFloat(seg.start) / CGFloat(n)
                        let bw = max(4, w * CGFloat(seg.end - seg.start) / CGFloat(n))
                        let y = staggerOverlaps ? (2 + CGFloat(seg.lane) * pitch) : 1
                        RoundedRectangle(cornerRadius: 3)
                            .fill(seg.color.opacity(0.82))
                            .overlay(
                                RoundedRectangle(cornerRadius: 3)
                                    .stroke(Color.primary.opacity(staggerOverlaps ? 0.16 : 0.0), lineWidth: 0.6)
                            )
                            .frame(width: max(0, min(bw, w - x)), height: staggerOverlaps ? barH : 14)
                            .offset(x: x, y: y)
                            .help(seg.label)
                    }
                }
            }
            .frame(height: trackH)

            HStack {
                Text("0 bp").font(.subheadline).foregroundStyle(.secondary)
                Spacer()
                if spans.isEmpty {
                    Text(emptyLabel).font(.subheadline).foregroundStyle(.secondary)
                    Spacer()
                }
                Text("\(totalLength) bp").font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(8)
        .background(.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 7))
    }
}

// MARK: - 1. Template Secondary Structure Visual View

@MainActor struct TemplateStructureVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    var body: some View {
        let regions = res["regions"] as? [Object] ?? []
        let totalLen = max(1, num(res, "template_length_bp"))
        let foldedBp = num(res, "total_folded_bp")
        let foldedPct = (res["folded_fraction"] as? Double ?? 0) * 100.0

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "waveform.path.ecg.rectangle",
                            title: c.t("尚未扫描模板发夹折叠区", "No Template Hairpin Scan Yet"),
                            message: c.t("点击上方“扫描模板二级结构并高亮主图谱”，将可视化标出高稳定发夹区段、ΔG 与 Tm，并自动生成 Primer3 避让区间。",
                                         "Click Scan & Highlight on Map above to visualize stable local hairpins, ΔG, Tm, and Primer3 exclusion spans.")
                        )
                    } else {
                        headerKpis(regionCount: regions.count, foldedBp: foldedBp, foldedPct: foldedPct)
                        LinearSpanTrackBar(
                            totalLength: totalLen,
                            spans: regions.map { r in
                                let dg = pwFmt(r["min_delta_g_kcal_mol"], "%.2f")
                                return (num(r, "start"), num(r, "end"), Color.red, "[\(num(r, "start"))–\(num(r, "end"))) · ΔG \(dg) kcal/mol")
                            },
                            emptyLabel: c.t("未检出超过阈值的高稳定发夹区（模板二级结构良好）", "No stable hairpins above threshold")
                        )
                        if regions.isEmpty {
                            ReadableEmptyState(
                                icon: "checkmark.seal",
                                title: c.t("模板未发现高危发夹折叠区", "No High-Stability Template Hairpins Found"),
                                message: c.t("在当前 ΔG 阈值下整条模板二级结构平缓，可直接正常设计引物。",
                                             "No local windows exceeded the ΔG threshold; the template is clean for standard primer design."),
                                minHeight: 110
                            )
                        } else {
                            Text(c.t("合并后的 Primer3 避让区间（共 \(regions.count) 处）",
                                     "Merged Primer3 Exclusion Spans (\(regions.count))"))
                                .font(.headline)
                            ForEach(Array(regions.enumerated()), id: \.offset) { idx, r in
                                regionCard(idx: idx + 1, r: r)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func headerKpis(regionCount: Int, foldedBp: Int, foldedPct: Double) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                StudioKpiCard(title: c.t("高稳定发夹区", "Hairpin Spans"), value: "\(regionCount)", tint: regionCount > 0 ? DesignTokens.statusWarn : DesignTokens.statusPass)
                StudioKpiCard(title: c.t("避让总长度", "Masked Length"), value: "\(foldedBp) bp", subtitle: String(format: "%.1f%%", foldedPct), tint: DesignTokens.statusError)
                StudioKpiCard(title: c.t("滑窗 / 步长", "Window / Step"), value: "\(num(res, "window_bp")) / \(num(res, "step_bp")) bp", tint: DesignTokens.statusInfo)
                StudioKpiCard(title: c.t("ΔG 阈值", "ΔG Cutoff"), value: "\(pwFmt(res["dg_threshold_kcal_mol"], "%.1f")) kcal", tint: .blue)
            }
        }
    }

    private func regionCard(idx: Int, r: Object) -> some View {
        let s = num(r, "start")
        let e = num(r, "end")
        let dg = r["min_delta_g_kcal_mol"] as? Double ?? 0
        let tm = pwFmt(r["max_tm_c"], "%.1f")
        let ascii = str(r, "structure")
        let severe = dg <= -7.0
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Text("#\(idx)").font(.callout.bold()).foregroundStyle(severe ? DesignTokens.statusError : DesignTokens.statusWarn)
                Text("[\(s)–\(e))").font(.system(.callout, design: .monospaced).bold())
                Text("\(num(r, "length_bp")) bp").font(.callout).foregroundStyle(.secondary)
                Text(String(format: c.t("最差 ΔG %.2f kcal/mol", "Worst ΔG %.2f kcal/mol"), dg))
                    .font(.system(.callout, design: .monospaced).bold())
                    .foregroundStyle(severe ? DesignTokens.statusError : DesignTokens.statusWarn)
                Text("Tm \(tm)°C").font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button(c.t("定位图谱", "Locate")) {
                    pwJumpToRange(c, start: s, end: e)
                }.controlSize(.small)
            }
            if !ascii.isEmpty {
                DisclosureGroup(c.t("查看局部发夹碱基配对图", "Show Hairpin Folding Diagram")) {
                    ScrollView(.horizontal, showsIndicators: false) {
                        Text(ascii)
                            .font(.system(size: 12, design: .monospaced))
                            .textSelection(.enabled)
                            .padding(6)
                    }
                    .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 5))
                }
                .font(.callout)
                .foregroundStyle(.secondary)
            }
        }
        .padding(8)
        .background(.background.opacity(0.65), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke((severe ? Color.red : Color.orange).opacity(0.28), lineWidth: 0.8))
    }
}

// MARK: - 2. Degenerate Primers Visual View

@MainActor struct DegeneratePrimersVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    private func sourceLabel(_ mode: String) -> String {
        switch mode {
        case "protein_back_translation": return c.t("蛋白反译", "Protein Back-Trans")
        case "msa_consensus": return c.t("多序列共识", "MSA Consensus")
        default: return "IUPAC DNA"
        }
    }

    var body: some View {
        let cands = res["candidates"] as? [Object] ?? []
        let constraints = res["constraints"] as? Object ?? [:]
        let iupac = str(res, "iupac_consensus")

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "textformat.abc.dottedunderline",
                            title: c.t("尚未设计简并引物", "No Degenerate Primers Yet"),
                            message: c.t("在上方输入蛋白氨基酸序列、IUPAC 简并 DNA 或多条同源 DNA 序列，点击“设计简并引物”即可获得严格控制简并度与 Tm 范围的候选引物对。",
                                         "Enter a protein sequence, IUPAC DNA, or multiple homologous sequences above and click Design Degenerate.")
                        )
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                StudioKpiCard(title: c.t("候选引物对", "Primer Pairs"), value: "\(cands.count)", tint: cands.isEmpty ? DesignTokens.statusWarn : DesignTokens.statusPass)
                                StudioKpiCard(title: c.t("共识模板长", "Consensus"), value: "\(num(res, "iupac_template_length_bp")) bp", subtitle: sourceLabel(str(res, "source_mode")), tint: DesignTokens.statusInfo)
                                StudioKpiCard(title: c.t("最大简并度", "Max Deg."), value: "×\(num(constraints, "max_degeneracy"))", tint: .blue)
                                StudioKpiCard(title: c.t("3′ 锚定区", "3′ Anchor"), value: "\(num(constraints, "three_prime_exact_bp")) bp", subtitle: "≤×\(num(constraints, "max_three_prime_degeneracy"))", tint: DesignTokens.brandTeal)
                            }
                        }

                        if !iupac.isEmpty {
                            iupacStripCard(iupac)
                        }

                        if cands.isEmpty {
                            ReadableEmptyState(
                                icon: "exclamationmark.triangle",
                                title: c.t("当前约束下未找到符合条件的简并引物对", "No Degenerate Pairs Matched Current Constraints"),
                                message: c.t("提示：蛋白反译序列至少需 ≥35 aa（≥105 bp）且包含保守区段（如 Met/Trp 或多序列比对保守区）；也可适当提高“最大简并度”（如 128/256）或降低“3′ 锚定 bp”（如 3–4 bp）。",
                                             "Tip: Protein input needs ≥35 aa (≥105 bp) with low-degeneracy motifs (e.g. M/W or conserved MSA blocks), or try raising Max Degeneracy / lowering 3′ Anchor bp."),
                                minHeight: 110
                            )
                        } else {
                            Text(c.t("优选简并引物对（\(cands.count) 组）",
                                     "Ranked Degenerate Primer Pairs (\(cands.count))"))
                                .font(.headline)
                            ForEach(Array(cands.enumerated()), id: \.offset) { _, cand in
                                degeneratePairCard(cand)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func iupacStripCard(_ iupac: String) -> some View {
        let shown = String(iupac.prefix(240))
        return VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(c.t("IUPAC 简并共识模板（紫色=简并碱基）", "IUPAC Degenerate Consensus (Purple = Degenerate Bases)"))
                    .font(.callout.bold())
                Spacer()
                Button(c.t("复制共识序列", "Copy Consensus")) {
                    pwCopy(c, iupac, "已复制 IUPAC 共识序列", "Copied IUPAC consensus")
                }.controlSize(.small)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 0) {
                    ForEach(Array(shown.enumerated()), id: \.offset) { _, ch in
                        let isExact = ch == "A" || ch == "C" || ch == "G" || ch == "T"
                        Text(String(ch))
                            .font(.system(size: 12, weight: isExact ? .regular : .bold, design: .monospaced))
                            .foregroundStyle(isExact ? Color.primary.opacity(0.78) : Color.indigo)
                            .padding(.horizontal, isExact ? 0.5 : 1)
                            .background(isExact ? Color.clear : Color.indigo.opacity(0.14), in: RoundedRectangle(cornerRadius: 2))
                    }
                    if iupac.count > 240 {
                        Text(" … (\(iupac.count) bp)").font(.callout).foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 4)
            }
        }
        .padding(8)
        .background(.background.opacity(0.65), in: RoundedRectangle(cornerRadius: 6))
    }

    private func degeneratePairCard(_ cand: Object) -> some View {
        let f = cand["forward"] as? Object ?? [:]
        let r = cand["reverse"] as? Object ?? [:]
        let fSeq = str(f, "sequence")
        let rSeq = str(r, "sequence")
        let hetDg = pwFmt(cand["representative_heterodimer_dg_kcal_mol"], "%.2f")
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text("#\(num(cand, "rank"))").font(.callout.bold()).foregroundStyle(.indigo)
                Text(c.t("产物 \(num(cand, "product_length_bp")) bp", "Product \(num(cand, "product_length_bp")) bp"))
                    .font(.callout.bold())
                Text(c.t("总简并度 ×\(num(cand, "combined_degeneracy"))", "Total Deg ×\(num(cand, "combined_degeneracy"))"))
                    .font(.callout.bold())
                    .padding(.horizontal, 6).padding(.vertical, 2)
                    .background(Color.indigo.opacity(0.14), in: Capsule())
                    .foregroundStyle(.indigo)
                Text("ΔTm \(pwFmt(cand["delta_tm_mean_c"], "%.1f"))°C · Het \(hetDg) kcal")
                    .font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button(c.t("复制引物对", "Copy Pair")) {
                    pwCopy(c, "F: \(fSeq)\nR: \(rSeq)", "已复制简并引物对 #\(num(cand, "rank"))", "Copied degenerate pair #\(num(cand, "rank"))")
                }.controlSize(.small)
            }
            degenerateOligoRow(tag: "F", tint: .blue, oligo: f)
            degenerateOligoRow(tag: "R", tint: DesignTokens.brandTeal, oligo: r)
        }
        .padding(8)
        .background(.background.opacity(0.68), in: RoundedRectangle(cornerRadius: 7))
    }

    private func degenerateOligoRow(tag: String, tint: Color, oligo: Object) -> some View {
        HStack(spacing: 8) {
            Text(tag).font(.callout.bold())
                .frame(width: 22)
                .padding(.vertical, 2)
                .background(tint.opacity(0.16), in: RoundedRectangle(cornerRadius: 4))
                .foregroundStyle(tint)
            Text("5'-\(str(oligo, "sequence"))-3'")
                .font(.system(.callout, design: .monospaced).bold())
                .textSelection(.enabled)
            Spacer(minLength: 4)
            Text("×\(num(oligo, "degeneracy")) · \(num(oligo, "length_bp")) nt · Tm \(pwFmt(oligo["tm_min_c"], "%.1f"))–\(pwFmt(oligo["tm_max_c"], "%.1f"))°C · GC \(pwFmt(oligo["gc_min_percent"], "%.0f"))–\(pwFmt(oligo["gc_max_percent"], "%.0f"))%")
                .font(.callout)
                .foregroundStyle(.secondary)
        }
    }
}

// MARK: - 3. Sequencing / Primer Walking Visual View

@MainActor struct PrimerWalkingVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    var body: some View {
        let primers = res["primers"] as? [Object] ?? []
        let cov = res["coverage_summary"] as? Object ?? [:]
        let totalLen = max(1, num(res, "template_length_bp"))
        let cov1x = (cov["covered_1x_fraction"] as? Double ?? 0) * 100.0
        let covBi = (cov["bidirectional_fraction"] as? Double ?? 0) * 100.0
        let fwdPrimers = primers.filter { str($0, "direction") == "forward" }
        let revPrimers = primers.filter { str($0, "direction") != "forward" }

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "arrow.left.and.right.righttriangle.left.righttriangle.right",
                            title: c.t("尚未铺设 Sanger 测序步行引物", "No Sequencing Walking Set Yet"),
                            message: c.t("打开长 DNA 或环状质粒序列后，点击上方“铺设测序引物”，将自动规划全覆盖正向/反向测序引物并生成可视化覆盖图与订购表。",
                                         "Open a DNA or plasmid sequence and click Design Walking Set to tile full-coverage Sanger primers.")
                        )
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                StudioKpiCard(title: c.t("引物总数", "Total Primers"), value: "\(primers.count)", subtitle: "F \(fwdPrimers.count) / R \(revPrimers.count)", tint: .blue)
                                StudioKpiCard(title: c.t("1× 覆盖率", "1× Coverage"), value: String(format: "%.1f%%", cov1x), subtitle: "\(num(cov, "covered_1x_bp")) bp", tint: cov1x >= 99.0 ? DesignTokens.statusPass : DesignTokens.statusWarn)
                                StudioKpiCard(title: c.t("双链双向覆盖", "Bidirectional"), value: String(format: "%.1f%%", covBi), subtitle: "\(num(cov, "bidirectional_bp")) bp", tint: covBi >= 95.0 ? DesignTokens.statusPass : DesignTokens.brandTeal)
                                StudioKpiCard(title: c.t("读长 / 重叠", "Read / Overlap"), value: "\(num(res, "read_length_bp")) / \(num(res, "overlap_bp")) bp", tint: DesignTokens.statusInfo)
                            }
                        }

                        walkingCoverageMap(totalLen: totalLen, fwd: fwdPrimers, rev: revPrimers)

                        Text(c.t("Sanger 测序引物订购清单（共 \(primers.count) 条）", "Sequencing Walking Oligo List (\(primers.count))"))
                            .font(.headline)

                        ForEach(Array(primers.enumerated()), id: \.offset) { _, p in
                            walkingPrimerRow(p)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func walkingCoverageMap(totalLen: Int, fwd: [Object], rev: [Object]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(c.t("测序读段覆盖示意（蓝色 = 正向读段 → · 青色 = 反向读段 ← · 重叠读段错行展示）",
                     "Sequencing Read Coverage Map (Blue = Forward → · Teal = Reverse ← · Overlaps staggered)"))
                .font(.callout.bold())
            if !fwd.isEmpty {
                LinearSpanTrackBar(
                    totalLength: totalLen,
                    spans: fwd.map { p in
                        let s = num(p, "usable_read_start")
                        let e = num(p, "usable_read_end")
                        return (s, e, Color.blue, "\(str(p, "name")): [\(s)–\(e))")
                    },
                    emptyLabel: "",
                    staggerOverlaps: true
                )
            }
            if !rev.isEmpty {
                LinearSpanTrackBar(
                    totalLength: totalLen,
                    spans: rev.map { p in
                        let s = num(p, "usable_read_start")
                        let e = num(p, "usable_read_end")
                        return (s, e, DesignTokens.brandTeal, "\(str(p, "name")): [\(s)–\(e))")
                    },
                    emptyLabel: "",
                    staggerOverlaps: true
                )
            }
        }
    }

    private func walkingPrimerRow(_ p: Object) -> some View {
        let isFwd = str(p, "direction") == "forward"
        let seq = str(p, "sequence")
        let uniq = p["unique_on_template"] as? Bool ?? true
        return HStack(spacing: 8) {
            Text(str(p, "name"))
                .font(.system(.callout, design: .monospaced).bold())
                .frame(width: 92, alignment: .leading)
            Text(isFwd ? c.t("正向 F", "Fwd") : c.t("反向 R", "Rev"))
                .font(.callout.bold())
                .padding(.horizontal, 6).padding(.vertical, 2)
                .background((isFwd ? Color.blue : DesignTokens.brandTeal).opacity(0.16), in: Capsule())
                .foregroundStyle(isFwd ? Color.blue : DesignTokens.brandTeal)
            Text(seq)
                .font(.system(.callout, design: .monospaced))
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            Text("[\(num(p, "start"))–\(num(p, "end"))) · Tm \(pwFmt(p["tm_c"], "%.1f"))°C · GC \(pwFmt(p["gc_percent"], "%.0f"))%")
                .font(.callout)
                .foregroundStyle(.secondary)
            if uniq {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(DesignTokens.statusPass).help(c.t("模板唯一结合位点", "Unique on template"))
            }
            Button(c.t("复制", "Copy")) {
                pwCopy(c, seq, "已复制 \(str(p, "name"))", "Copied \(str(p, "name"))")
            }.controlSize(.small)
        }
        .padding(.horizontal, 8).padding(.vertical, 6)
        .background(.background.opacity(0.68), in: RoundedRectangle(cornerRadius: 6))
    }
}

// MARK: - 4. Nested / Semi-Nested PCR Visual View

@MainActor struct NestedPCRVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    private func modeLabel(_ m: String) -> String {
        switch m {
        case "semi_nested_forward": return c.t("半巢式 (共用 F)", "Semi-Nested (Fwd)")
        case "semi_nested_reverse": return c.t("半巢式 (共用 R)", "Semi-Nested (Rev)")
        default: return c.t("全巢式 (Nested)", "Full Nested")
        }
    }

    var body: some View {
        let cands = res["candidates"] as? [Object] ?? []
        let best = cands.first
        let bestCross = best?["outer_inner_worst_dimer_dg_kcal_mol"] as? Double

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "rectangle.inset.filled.and.person.filled",
                            title: c.t("尚未设计巢式 PCR 引物组合", "No Nested PCR Design Yet"),
                            message: c.t("打开模板序列并设置外/内扩增子长度范围后，点击“设计巢式引物”，将自动联动设计外对 + 内对引物并校验跨对二聚体。",
                                         "Set outer/inner amplicon ranges and click Design Nested PCR to co-design nested primer sets.")
                        )
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                StudioKpiCard(title: c.t("设计模式", "Mode"), value: modeLabel(str(res, "mode")), tint: DesignTokens.statusInfo)
                                StudioKpiCard(title: c.t("候选组合", "Nested Sets"), value: "\(cands.count)", tint: cands.isEmpty ? DesignTokens.statusWarn : DesignTokens.statusPass)
                                if let bc = bestCross {
                                    StudioKpiCard(title: c.t("最优跨对 ΔG", "Best Cross ΔG"), value: String(format: "%.2f kcal", bc), tint: bc <= -6.0 ? DesignTokens.statusWarn : DesignTokens.statusPass)
                                }
                                StudioKpiCard(title: c.t("模板长度", "Template"), value: "\(num(res, "template_length_bp")) bp", tint: .blue)
                            }
                        }

                        if cands.isEmpty {
                            ReadableEmptyState(
                                icon: "exclamationmark.triangle",
                                title: c.t("当前长度范围内未找到嵌套引物组合", "No Nested Sets Found for Selected Ranges"),
                                message: c.t("请尝试放宽外产物或内产物长度区间后重试。", "Try widening the outer or inner amplicon size bounds."),
                                minHeight: 110
                            )
                        } else {
                            ForEach(Array(cands.enumerated()), id: \.offset) { _, cand in
                                nestedCandidateCard(cand)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func nestedCandidateCard(_ cand: Object) -> some View {
        let outer = cand["outer_pair"] as? Object ?? [:]
        let inner = cand["inner_pair"] as? Object ?? [:]
        let oF = outer["forward"] as? Object ?? [:]
        let oR = outer["reverse"] as? Object ?? [:]
        let iF = inner["forward"] as? Object ?? [:]
        let iR = inner["reverse"] as? Object ?? [:]
        let oLen = num(outer, "product_length_bp")
        let iLen = num(inner, "product_length_bp")
        let crossDg = cand["outer_inner_worst_dimer_dg_kcal_mol"] as? Double ?? 0

        let oStart = min(num(oF, "start"), num(oR, "start"))
        let iStart = min(num(iF, "start"), num(iR, "start"))

        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(c.t("巢式组合 #\(num(cand, "rank"))", "Nested Set #\(num(cand, "rank"))"))
                    .font(.headline).foregroundStyle(DesignTokens.statusInfo)
                Text(c.t("外扩增 \(oLen) bp ⊃ 内扩增 \(iLen) bp", "Outer \(oLen) bp ⊃ Inner \(iLen) bp"))
                    .font(.callout.bold())
                Text(String(format: c.t("跨对最差 ΔG %.2f kcal/mol", "Worst cross-pair ΔG %.2f kcal/mol"), crossDg))
                    .font(.callout)
                    .padding(.horizontal, 6).padding(.vertical, 2)
                    .background((crossDg <= -6.0 ? DesignTokens.statusWarn : DesignTokens.statusPass).opacity(0.14), in: Capsule())
                    .foregroundStyle(crossDg <= -6.0 ? DesignTokens.statusWarn : DesignTokens.statusPass)
                Spacer()
                Button(c.t("复制全部 4 条引物", "Copy All 4 Primers")) {
                    let txt = "Outer_F: \(str(oF, "sequence"))\nOuter_R: \(str(oR, "sequence"))\nInner_F: \(str(iF, "sequence"))\nInner_R: \(str(iR, "sequence"))"
                    pwCopy(c, txt, "已复制巢式组合 #\(num(cand, "rank")) 全部引物", "Copied all 4 nested primers")
                }.controlSize(.small)
            }

            // Visual schematic of outer enclosing inner positioned by true coordinate offset
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(c.t("第一轮外扩增 (Outer)", "Round 1 Outer")).font(.subheadline.bold()).foregroundStyle(DesignTokens.statusInfo).frame(width: 138, alignment: .leading)
                    RoundedRectangle(cornerRadius: 4)
                        .fill(DesignTokens.statusInfo.opacity(0.18))
                        .overlay(RoundedRectangle(cornerRadius: 4).stroke(DesignTokens.statusInfo.opacity(0.45), lineWidth: 0.75))
                        .frame(height: 16)
                        .overlay(Text("\(oLen) bp").font(.system(size: 10.5, weight: .bold)).foregroundStyle(DesignTokens.statusInfo))
                }
                HStack {
                    Text(c.t("第二轮内扩增 (Inner)", "Round 2 Inner")).font(.subheadline.bold()).foregroundStyle(DesignTokens.statusPass).frame(width: 138, alignment: .leading)
                    GeometryReader { geo in
                        let ratio = max(0.12, min(1.0, CGFloat(iLen) / CGFloat(max(1, oLen))))
                        let barW = max(14.0, geo.size.width * ratio)
                        let rawOffsetFrac: CGFloat = (oLen > 0 && iStart >= oStart && iStart <= oStart + oLen)
                            ? CGFloat(iStart - oStart) / CGFloat(oLen)
                            : max(0.0, (1.0 - ratio) * 0.5)
                        let xOff = min(max(0.0, geo.size.width * rawOffsetFrac), max(0.0, geo.size.width - barW))
                        ZStack(alignment: .leading) {
                            RoundedRectangle(cornerRadius: 4).fill(Color.secondary.opacity(0.09)).frame(height: 16)
                            RoundedRectangle(cornerRadius: 4)
                                .fill(DesignTokens.statusPass.opacity(0.18))
                                .overlay(RoundedRectangle(cornerRadius: 4).stroke(DesignTokens.statusPass.opacity(0.48), lineWidth: 0.75))
                                .frame(width: barW, height: 16)
                                .overlay(
                                    Group {
                                        if barW >= 54 {
                                            Text("\(iLen) bp").font(.system(size: 10.5, weight: .bold)).foregroundStyle(DesignTokens.statusPass)
                                        }
                                    }
                                )
                                .offset(x: xOff)
                            if barW < 54 {
                                let placeRight = (xOff + barW + 52) <= geo.size.width
                                Text("\(iLen) bp")
                                    .font(.system(size: 10.5, weight: .bold))
                                    .foregroundStyle(DesignTokens.statusPass)
                                    .offset(x: placeRight ? (xOff + barW + 5) : max(2, xOff - 48))
                            }
                        }
                    }.frame(height: 16)
                }
            }
            .padding(6).background(Color.secondary.opacity(0.06), in: RoundedRectangle(cornerRadius: 5))

            nestedOligoRow(label: c.t("外正向 Outer F", "Outer F"), tint: DesignTokens.statusInfo, p: oF)
            nestedOligoRow(label: c.t("外反向 Outer R", "Outer R"), tint: DesignTokens.statusInfo, p: oR)
            nestedOligoRow(label: c.t("内正向 Inner F", "Inner F"), tint: DesignTokens.statusPass, p: iF)
            nestedOligoRow(label: c.t("内反向 Inner R", "Inner R"), tint: DesignTokens.statusPass, p: iR)
        }
        .padding(9)
        .background(.background.opacity(0.7), in: RoundedRectangle(cornerRadius: 7))
    }

    private func nestedOligoRow(label: String, tint: Color, p: Object) -> some View {
        let seq = str(p, "sequence")
        return HStack(spacing: 8) {
            Text(label).font(.callout.bold()).foregroundStyle(tint).frame(width: 108, alignment: .leading)
            Text("5'-\(seq)-3'").font(.system(.callout, design: .monospaced)).textSelection(.enabled)
            Spacer(minLength: 4)
            Text("[\(num(p, "start"))–\(num(p, "end"))) · Tm \(pwFmt(p["tm_c"], "%.1f"))°C · GC \(pwFmt(p["gc_percent"], "%.0f"))%")
                .font(.callout).foregroundStyle(.secondary)
            Button(c.t("复制", "Copy")) {
                pwCopy(c, seq, "已复制 \(label)", "Copied \(label)")
            }.controlSize(.small)
        }
    }
}

// MARK: - 5. SNP Genotyping Visual View (Flanking + ARMS-PCR)

@MainActor struct SNPGenotypingVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    var body: some View {
        let primary = res["primary_snp"] as? Object ?? [:]
        let flanking = (res["flanking"] as? Object)?["candidates"] as? [Object] ?? []
        let arms = (res["allele_specific"] as? Object)?["designs"] as? [Object] ?? []
        let snpLbl = str(primary, "label").isEmpty ? "SNP" : str(primary, "label")
        let snpDesc = "\(snpLbl) @ \(num(primary, "position")) (\(str(primary, "ref_base"))→\(str(primary, "alt_base")))"

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "point.3.connected.trianglepath.dotted",
                            title: c.t("尚未设计 SNP 分型引物", "No SNP Genotyping Design Yet"),
                            message: c.t("在上方输入 SNP 坐标与参考/变异碱基（格式：0起坐标:Ref:Alt[:标签]），点击“设计 SNP 分型引物”生成侧翼扩增和 ARMS-PCR 等位基因特异性方案。",
                                         "Enter SNP positions (pos0:Ref:Alt[:label]) above and click Design SNP Primers.")
                        )
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                StudioKpiCard(title: c.t("主目标 SNP", "Primary SNP"), value: snpDesc, tint: DesignTokens.statusInfo)
                                StudioKpiCard(title: c.t("避让已知 SNP", "Avoided SNPs"), value: "\(num(res, "avoided_snp_count"))", tint: .blue)
                                StudioKpiCard(title: c.t("ARMS 特异方案", "ARMS Designs"), value: "\(arms.count)", tint: arms.isEmpty ? .secondary : DesignTokens.statusPass)
                                StudioKpiCard(title: c.t("侧翼扩增方案", "Flanking Pairs"), value: "\(flanking.count)", tint: flanking.isEmpty ? .secondary : DesignTokens.brandTeal)
                            }
                        }

                        if !arms.isEmpty {
                            Text(c.t("ARMS-PCR 等位基因特异性分型引物（3′ 端精准锚定变异位点）",
                                     "ARMS-PCR Allele-Specific Assays (3′-Terminal SNP Anchor)"))
                                .font(.headline).foregroundStyle(DesignTokens.statusInfo)
                            ForEach(Array(arms.enumerated()), id: \.offset) { idx, d in
                                armsDesignCard(idx: idx + 1, d: d, refBase: str(primary, "ref_base"), altBase: str(primary, "alt_base"))
                            }
                        }

                        if !flanking.isEmpty {
                            Text(c.t("侧翼扩增分型引物（自动避开全部已知 SNP，适用于 Sanger / 熔解曲线）",
                                     "SNP Flanking Assays (Avoiding All Known SNPs)"))
                                .font(.headline).foregroundStyle(DesignTokens.brandTeal)
                            ForEach(Array(flanking.enumerated()), id: \.offset) { idx, cand in
                                flankingCard(idx: idx + 1, cand: cand)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func armsDesignCard(idx: Int, d: Object, refBase: String, altBase: String) -> some View {
        let refP = d["ref_specific_primer"] as? Object ?? [:]
        let altP = d["alt_specific_primer"] as? Object ?? [:]
        let comP = d["common_partner_primer"] as? Object ?? [:]
        let ddg = d["specificity_delta_dg_kcal_mol"] as? Double ?? 0
        let orient = str(d, "allele_primer_orientation") == "forward" ? c.t("正向特异 + 反向通用", "Fwd Allele + Rev Common") : c.t("反向特异 + 正向通用", "Rev Allele + Fwd Common")
        let mmOff = d["destabilizing_mismatch_offset_from_3p"] as? Int

        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(c.t("ARMS 方案 #\(idx) · \(orient)", "ARMS Assay #\(idx) · \(orient)"))
                    .font(.callout.bold())
                    .lineLimit(1)
                Spacer()
                Button(c.t("复制全部 3 条引物", "Copy 3 Primers")) {
                    let txt = "WT(\(refBase)): \(str(refP, "sequence"))\nMUT(\(altBase)): \(str(altP, "sequence"))\nCommon: \(str(comP, "sequence"))"
                    pwCopy(c, txt, "已复制 ARMS-PCR 分型引物组", "Copied ARMS-PCR primer trio")
                }.controlSize(.small).fixedSize()
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    Text(c.t("产物 \(num(comP, "product_length_bp")) bp", "Product \(num(comP, "product_length_bp")) bp"))
                        .font(.callout.bold())
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background(Color.blue.opacity(0.14), in: Capsule())
                        .fixedSize()
                    Text(String(format: c.t("热力学区分 ΔΔG %+.2f kcal/mol", "Discrimination ΔΔG %+.2f kcal/mol"), ddg))
                        .font(.callout.bold())
                        .padding(.horizontal, 6).padding(.vertical, 2)
                        .background((ddg >= 1.5 ? DesignTokens.statusPass : DesignTokens.statusWarn).opacity(0.14), in: Capsule())
                        .foregroundStyle(ddg >= 1.5 ? DesignTokens.statusPass : DesignTokens.statusWarn)
                        .fixedSize()
                    if let off = mmOff {
                        Text(c.t("人工错配 -3′第\(off)位", "Destab. MM -\(off) from 3′"))
                            .font(.callout).foregroundStyle(.secondary).fixedSize()
                    }
                }
            }
            armsPrimerLine(badge: c.t("野生型 (\(refBase))", "WT (\(refBase))"), tint: .blue, seq: str(refP, "sequence"),
                           meta: armsPrimerMeta(refP))
            armsPrimerLine(badge: c.t("突变型 (\(altBase))", "MUT (\(altBase))"), tint: DesignTokens.statusWarn, seq: str(altP, "sequence"),
                           meta: armsPrimerMeta(altP))
            armsPrimerLine(badge: c.t("通用配对", "Common"), tint: DesignTokens.brandTeal, seq: str(comP, "sequence"),
                           meta: "Tm \(pwFmt(comP["tm_c"], "%.1f"))°C · GC \(pwFmt(comP["gc_percent"], "%.0f"))% · [\(num(comP, "start"))–\(num(comP, "end")))")
        }
        .padding(8)
        .background(.background.opacity(0.7), in: RoundedRectangle(cornerRadius: 7))
    }

    private func armsPrimerMeta(_ primer: Object) -> String {
        let tm = pwFmt(primer["tm_c"])
        let matched = pwFmt(primer["matched_3p_dg_kcal_mol"], "%.2f")
        let mismatched = pwFmt(primer["mismatched_3p_dg_kcal_mol"], "%.2f")
        return c.t("Tm \(tm)°C · 匹配 3′ ΔG \(matched) / 错配 \(mismatched)",
                   "Tm \(tm)°C · Matched 3′ ΔG \(matched) / Mismatched \(mismatched)")
    }

    private func armsPrimerLine(badge: String, tint: Color, seq: String, meta: String) -> some View {
        HStack(spacing: 8) {
            Text(badge).font(.callout.bold())
                .frame(width: 78, alignment: .center)
                .padding(.vertical, 2)
                .background(tint.opacity(0.16), in: RoundedRectangle(cornerRadius: 4))
                .foregroundStyle(tint)
            Text("5'-\(seq)-3'").font(.system(.callout, design: .monospaced).bold()).textSelection(.enabled)
            Spacer(minLength: 4)
            Text(meta).font(.callout).foregroundStyle(.secondary)
        }
    }

    private func flankingCard(idx: Int, cand: Object) -> some View {
        let f = cand["forward"] as? Object ?? [:]
        let r = cand["reverse"] as? Object ?? [:]
        let fSeq = str(f, "sequence")
        let rSeq = str(r, "sequence")
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Text("#\(idx)").font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
                Text(c.t("扩增子 \(num(cand, "product_length")) bp · SNP 距 F 3′ 端 \(num(cand, "distance_from_forward_3p")) bp · 距 R 3′ 端 \(num(cand, "distance_from_reverse_3p")) bp",
                         "Amplicon \(num(cand, "product_length")) bp · SNP \(num(cand, "distance_from_forward_3p")) bp from F 3′ · \(num(cand, "distance_from_reverse_3p")) bp from R 3′"))
                    .font(.callout)
                Spacer()
                Button(c.t("复制引物对", "Copy Pair")) {
                    pwCopy(c, "F: \(fSeq)\nR: \(rSeq)", "已复制侧翼分型引物对 #\(idx)", "Copied flanking pair #\(idx)")
                }.controlSize(.small)
            }
            Text("F: 5'-\(fSeq)-3'  (Tm \(pwFmt(f["tm_c"], "%.1f"))°C)   |   R: 5'-\(rSeq)-3'  (Tm \(pwFmt(r["tm_c"], "%.1f"))°C)")
                .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
        }
        .padding(8)
        .background(.background.opacity(0.68), in: RoundedRectangle(cornerRadius: 6))
    }
}

// MARK: - 6. Pre-Design BLAST+ Homology Masking Visual View

@MainActor struct HomologyMaskedVisualView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    var body: some View {
        let regions = res["masked_homology_regions"] as? [Object] ?? []
        let cands = ((res["design"] as? Object)?["candidates"] as? [Object]) ?? []
        let totalLen = max(1, num(res, "template_length_bp"))
        let maskedPct = (res["masked_fraction"] as? Double ?? 0) * 100.0

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if res.isEmpty {
                        ReadableEmptyState(
                            icon: "shield.lefthalf.filled",
                            title: c.t("设计前同源区屏蔽尚未运行", "Pre-Design BLAST Homology Masking Ready"),
                            message: c.t("在上方选择 BLAST 参考库（或直接点击“选择参考库”构建内置/项目索引），然后点击“屏蔽同源区并设计引物”，系统会自动标出高同源交叉区域并只在高特异性区段设计引物。",
                                         "Select a BLAST reference above and click Mask & Design to exclude homologous cross-hybridization regions before Primer3 design.")
                        )
                    } else {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                StudioKpiCard(title: c.t("BLAST 参考库", "Reference"), value: str(res, "dataset_id"), subtitle: str(res, "blast_version"), tint: DesignTokens.statusInfo)
                                StudioKpiCard(title: c.t("屏蔽同源区", "Masked Spans"), value: "\(regions.count)", subtitle: c.t("跳过自身 \(num(res, "skipped_self_hits")) 处", "Skipped \(num(res, "skipped_self_hits")) self"), tint: regions.isEmpty ? DesignTokens.statusPass : DesignTokens.statusWarn)
                                StudioKpiCard(title: c.t("屏蔽总长度", "Masked bp"), value: "\(num(res, "masked_total_bp")) bp", subtitle: String(format: "%.1f%%", maskedPct), tint: DesignTokens.statusError)
                                StudioKpiCard(title: c.t("特异性引物对", "Specific Pairs"), value: "\(cands.count)", tint: cands.isEmpty ? DesignTokens.statusWarn : DesignTokens.statusPass)
                            }
                        }

                        LinearSpanTrackBar(
                            totalLength: totalLen,
                            spans: regions.map { r in
                                let subjs = (r["matched_subjects"] as? [String] ?? []).joined(separator: ", ")
                                return (num(r, "start"), num(r, "end"), DesignTokens.statusWarn, "[\(num(r, "start"))–\(num(r, "end"))) · \(pwFmt(r["max_identity_percent"], "%.1f"))% · \(subjs)")
                            },
                            emptyLabel: c.t("未检出同源交叉区（整条模板均具备良好特异性）", "No cross-homologous regions detected")
                        )

                        if !regions.isEmpty {
                            Text(c.t("已屏蔽的高同源交叉区段（\(regions.count) 处）", "Masked Homologous Regions (\(regions.count))"))
                                .font(.headline).foregroundStyle(DesignTokens.statusWarn)
                            ForEach(Array(regions.enumerated()), id: \.offset) { idx, r in
                                let subjs = (r["matched_subjects"] as? [String] ?? []).joined(separator: ", ")
                                HStack(spacing: 8) {
                                    Text("#\(idx + 1)").font(.callout.bold()).foregroundStyle(DesignTokens.statusWarn)
                                    Text("[\(num(r, "start"))–\(num(r, "end"))) (\(num(r, "length_bp")) bp)")
                                        .font(.system(.callout, design: .monospaced).bold())
                                    Text(c.t("最高相似度 \(pwFmt(r["max_identity_percent"], "%.1f"))%", "Max ID \(pwFmt(r["max_identity_percent"], "%.1f"))%"))
                                        .font(.callout).foregroundStyle(DesignTokens.statusError)
                                    Text(subjs).font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.tail)
                                    Spacer()
                                    Button(c.t("定位", "Locate")) {
                                        pwJumpToRange(c, start: num(r, "start"), end: num(r, "end"))
                                    }.controlSize(.small)
                                }
                                .padding(7).background(.background.opacity(0.68), in: RoundedRectangle(cornerRadius: 6))
                            }
                        }

                        if !cands.isEmpty {
                            Text(c.t("避开同源区后的特异性引物对（共 \(cands.count) 对）", "Specific Primer Pairs Avoiding Homology (\(cands.count))"))
                                .font(.headline).foregroundStyle(DesignTokens.statusPass)
                            ForEach(Array(cands.enumerated()), id: \.offset) { idx, pair in
                                homologyPairCard(idx: idx + 1, pair: pair)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !res.isEmpty && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func homologyPairCard(idx: Int, pair: Object) -> some View {
        let f = pair["forward"] as? Object ?? [:]
        let r = pair["reverse"] as? Object ?? [:]
        let fSeq = str(f, "sequence")
        let rSeq = str(r, "sequence")
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Text("#\(idx)").font(.callout.bold()).foregroundStyle(DesignTokens.statusPass)
                Text(c.t("扩增子 \(num(pair, "product_length")) bp", "Amplicon \(num(pair, "product_length")) bp")).font(.callout.bold())
                Text("F Tm \(pwFmt(f["tm_c"], "%.1f"))°C · R Tm \(pwFmt(r["tm_c"], "%.1f"))°C").font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button(c.t("复制引物对", "Copy Pair")) {
                    pwCopy(c, "F: \(fSeq)\nR: \(rSeq)", "已复制特异性引物对 #\(idx)", "Copied specific pair #\(idx)")
                }.controlSize(.small)
            }
            Text("F: 5'-\(fSeq)-3'").font(.system(.callout, design: .monospaced)).textSelection(.enabled)
            Text("R: 5'-\(rSeq)-3'").font(.system(.callout, design: .monospaced)).textSelection(.enabled)
        }
        .padding(8).background(.background.opacity(0.7), in: RoundedRectangle(cornerRadius: 6))
    }
}
