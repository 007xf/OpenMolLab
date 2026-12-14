import AppKit
import Foundation
import SwiftUI

private func fmtD(_ val: Any?, _ fmt: String = "%.2f") -> String {
    (val as? Double).map { String(format: fmt, $0) } ?? "—"
}

@MainActor struct RawJSONDisclosure: View {
    @ObservedObject var c: Client
    let rawText: String
    var body: some View {
        if !rawText.isEmpty {
            DisclosureGroup {
                VStack(alignment: .trailing, spacing: 4) {
                    Button {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(rawText, forType: .string)
                        c.status = c.t("已复制原始 JSON", "Copied raw JSON")
                    } label: {
                        Label(c.t("复制 JSON", "Copy JSON"), systemImage: "doc.on.doc")
                    }
                    ScrollView {
                        Text(rawText)
                            .font(.system(.callout, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(6)
                    }
                    .frame(maxHeight: 180)
                    .background(DesignTokens.codeSurface, in: RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderHairline, lineWidth: 0.7))
                }
                .padding(.top, 4)
            } label: {
                Label(c.t("查看底层代码 / 原始 JSON", "Raw JSON"), systemImage: "chevron.left.forwardslash.chevron.right")
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            .padding(.top, 2)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

@MainActor private struct KpiCard: View {
    let title: String
    let value: String
    var subtitle: String = ""
    var tint: Color = .primary
    var helpText: String = ""

    var body: some View {
        VStack(alignment: .center, spacing: 4) {
            Text(title)
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(.secondary)
                .lineLimit(1)
            Text(value)
                .font(.system(size: 17, weight: .bold, design: .rounded))
                .foregroundStyle(tint)
                .lineLimit(1)
                .minimumScaleFactor(0.82)
                .truncationMode(.tail)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .frame(minWidth: 128, minHeight: 72, maxHeight: 76, alignment: .center)
        .surfaceCard(cornerRadius: DesignTokens.Radius.md)
        .help(helpText.isEmpty ? (subtitle.isEmpty ? "\(title): \(value)" : "\(title): \(value) · \(subtitle)") : helpText)
    }
}

private func friendlyTmModel(_ raw: String, _ lang: AppLang) -> (short: String, detail: String) {
    let lo = raw.lowercased()
    if lo.contains("neb_q5") { return ("NEB Q5", lang == .en ? "NEB Q5 Empirical" : "NEB Q5 经验盐校正") }
    if lo.contains("phusion_gc") { return ("Phusion GC", lang == .en ? "Phusion GC Buffer" : "Phusion GC 缓冲液") }
    if lo.contains("phusion") { return ("Phusion HF", lang == .en ? "Phusion HF Buffer" : "Phusion HF 缓冲液") }
    if lo.contains("kapa") { return ("KAPA HiFi", lang == .en ? "KAPA HiFi Buffer" : "KAPA HiFi 缓冲液") }
    if lo.contains("primestar") { return ("PrimeSTAR", lang == .en ? "PrimeSTAR GXL" : "PrimeSTAR GXL") }
    if lo.contains("taq") { return ("Taq", lang == .en ? "Standard Taq" : "标准 Taq 缓冲液") }
    if lo.contains("santalucia") || lo.isEmpty { return ("SantaLucia", lang == .en ? "SantaLucia 2004 + Owczarzy" : "SantaLucia 2004 标准盐校正") }
    return (String(raw.prefix(18)), raw)
}

private func friendlyCloningMethod(_ raw: String, _ lang: AppLang) -> String {
    let lo = raw.lowercased()
    if lo.contains("golden_gate") { return "Golden Gate" }
    if lo.contains("gibson") { return "Gibson Assembly" }
    if lo.contains("restriction") { return lang == .en ? "Restriction" : "双酶切连接" }
    if lo.contains("mutagenesis") || lo.contains("sdm") { return lang == .en ? "Mutagenesis" : "定点突变" }
    if lo.contains("primer_extension") || lo.contains("overhang") { return lang == .en ? "Overhang PCR" : "接头克隆" }
    return raw.isEmpty ? "Cloning" : raw
}

private func fmtDimerTm(_ val: Any?, _ lang: AppLang) -> String {
    guard let tm = val as? Double else { return "—" }
    if tm <= 0.0 { return lang == .en ? "<0°C (unstable)" : "<0°C (无稳定配对)" }
    return String(format: "%.1f°C", tm)
}

// MARK: - 1. Thermo & In-Silico PCR Structured View

@MainActor struct ThermoStructuredView: View {
    @ObservedObject var c: Client
    let thermo: Object
    let pcr: Object
    let rawText: String

    var body: some View {
        let hasData = !thermo.isEmpty || !pcr.isEmpty
        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if !thermo.isEmpty {
                    let oligos = thermo["oligos"] as? Object ?? [:]
                    let eng = thermo["engine"] as? Object ?? [:]
                    let hetero = thermo["heterodimer"] as? Object
                    let endStab = thermo["three_prime_stability"] as? Object
                    let warnings = ((thermo["evidence"] as? Object)?["warnings"] as? [String]) ?? []

                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            let rawModel = str(eng, "tm_model")
                            let tmInfo = friendlyTmModel(rawModel, c.lang)
                            KpiCard(title: c.t("Tm 模型", "Tm Model"), value: tmInfo.short, subtitle: tmInfo.detail, tint: DesignTokens.statusInfo, helpText: rawModel.isEmpty ? tmInfo.detail : rawModel)
                            if let dtm = thermo["delta_tm_c"] as? Double {
                                KpiCard(
                                    title: c.t("引物对 ΔTm", "Pair ΔTm"),
                                    value: String(format: "%.2f °C", dtm),
                                    subtitle: dtm <= 3.0 ? c.t("匹配良好 (≤3°C)", "Matched (≤3°C)") : c.t("偏大 (>3°C)", "Wide (>3°C)"),
                                    tint: dtm <= 3.0 ? DesignTokens.statusPass : DesignTokens.statusWarn
                                )
                            }
                            if let h = hetero {
                                let hDg = h["delta_g_kcal_mol"] as? Double ?? 0
                                let found = h["structure_found"] as? Bool == true
                                KpiCard(
                                    title: c.t("异二聚体 ΔG", "Heterodimer ΔG"),
                                    value: found ? String(format: "%.2f kcal", hDg) : c.t("无配对", "None"),
                                    subtitle: found ? "Tm \(fmtDimerTm(h["tm_c"], c.lang))" : c.t("无显著异二聚体", "Clean"),
                                    tint: hDg <= -6.0 ? DesignTokens.statusError : DesignTokens.statusPass
                                )
                            }
                            if let es = endStab, let fr = es["forward_on_reverse"] as? Object, let rf = es["reverse_on_forward"] as? Object {
                                let worst = min(fr["delta_g_kcal_mol"] as? Double ?? 0, rf["delta_g_kcal_mol"] as? Double ?? 0)
                                KpiCard(
                                    title: c.t("3′ 端最差 ΔG", "Worst 3′ ΔG"),
                                    value: String(format: "%.2f kcal", worst),
                                    subtitle: worst <= -5.0 ? c.t("注意引物二聚体", "Check 3′ dimer") : c.t("3′ 端风险低", "Low 3′ risk"),
                                    tint: worst <= -5.0 ? DesignTokens.statusWarn : DesignTokens.statusPass
                                )
                            }
                        }
                    }

                    ForEach(["forward", "reverse", "probe"], id: \.self) { side in
                        if let o = oligos[side] as? Object {
                            let hp = o["hairpin"] as? Object ?? [:]
                            let hd = o["homodimer"] as? Object ?? [:]
                            let hpDg = hp["delta_g_kcal_mol"] as? Double ?? 0
                            let hdDg = hd["delta_g_kcal_mol"] as? Double ?? 0
                            let shift = o["buffer_tm_shift_c"] as? Double ?? 0
                            let sideTitle: String = side == "forward"
                                ? c.t("正向引物 F", "FORWARD")
                                : (side == "reverse" ? c.t("反向引物 R", "REVERSE") : c.t("内探针 P", "PROBE"))
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(sideTitle).font(.callout.bold())
                                        .padding(.horizontal, 7).padding(.vertical, 2)
                                        .background(Color.blue.opacity(0.15), in: Capsule())
                                    Text("5'-\(str(o, "sequence"))-3'").font(.system(.body, design: .monospaced).bold()).textSelection(.enabled)
                                    Spacer()
                                    Button(c.t("复制", "Copy")) {
                                        NSPasteboard.general.clearContents()
                                        NSPasteboard.general.setString(str(o, "sequence"), forType: .string)
                                    }.controlSize(.small)
                                }
                                HStack(spacing: 12) {
                                    Text(c.t("Tm \(fmtD(o["tm_c"]))°C（标准 \(fmtD(o["standard_tm_c"]))°C，偏移 \(String(format: "%+.1f", shift))°C）",
                                             "Tm \(fmtD(o["tm_c"]))°C (Std \(fmtD(o["standard_tm_c"]))°C, shift \(String(format: "%+.1f", shift))°C)"))
                                        .font(.callout)
                                    Text(c.t("长度 \(num(o, "length_bp")) nt · GC \(fmtD(o["gc_percent"], "%.1f"))% · 分子量 \(fmtD(o["molecular_weight_da"], "%.0f")) Da",
                                             "Len \(num(o, "length_bp")) nt · GC \(fmtD(o["gc_percent"], "%.1f"))% · MW \(fmtD(o["molecular_weight_da"], "%.0f")) Da"))
                                        .font(.callout).foregroundStyle(.secondary)
                                }
                                HStack(alignment: .top, spacing: 10) {
                                    asciiStructBox(
                                        title: c.t("发夹 · ΔG \(fmtD(hp["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(hp["tm_c"], c.lang))",
                                                   "Hairpin · ΔG \(fmtD(hp["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(hp["tm_c"], c.lang))"),
                                        ascii: str(hp, "structure"),
                                        warn: hpDg <= -3.0
                                    )
                                    asciiStructBox(
                                        title: c.t("同二聚体 · ΔG \(fmtD(hd["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(hd["tm_c"], c.lang))",
                                                   "Homodimer · ΔG \(fmtD(hd["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(hd["tm_c"], c.lang))"),
                                        ascii: str(hd, "structure"),
                                        warn: hdDg <= -6.0
                                    )
                                }
                                .fixedSize(horizontal: false, vertical: true)
                            }
                            .padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    if let h = hetero, !str(h, "structure").isEmpty {
                        asciiStructBox(
                            title: c.t("正反向异二聚体碱基配对 · ΔG \(fmtD(h["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(h["tm_c"], c.lang))",
                                       "Forward–Reverse Heterodimer Pairing (ΔG \(fmtD(h["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtDimerTm(h["tm_c"], c.lang)))"),
                            ascii: str(h, "structure"),
                            warn: (h["delta_g_kcal_mol"] as? Double ?? 0) <= -6.0
                        )
                    }
                    if !warnings.isEmpty {
                        Text(warnings.joined(separator: " · ")).font(.callout).foregroundStyle(DesignTokens.statusWarn)
                    }
                }

                if !pcr.isEmpty {
                    let products = pcr["products"] as? [Object] ?? []
                    let hits = pcr["hits"] as? [Object] ?? []
                    Text(c.t("模拟 PCR 扩增产物（共 \(products.count) 条 · 引物结合位点 \(hits.count) 处）",
                             "In-Silico PCR Products (\(products.count) amplicons · \(hits.count) binding hits)")).font(.headline)
                    if products.isEmpty {
                        Text(c.t("当前序列与参数下未产生扩增产物。", "No PCR products found with the current template and mismatch settings.")).font(.callout).foregroundStyle(.secondary)
                    } else {
                        ForEach(Array(products.enumerated()), id: \.offset) { idx, prod in
                            HStack {
                                Text("#\(idx + 1)").font(.callout.bold()).frame(width: 34, alignment: .leading)
                                Text("\(num(prod, "length_bp")) bp").font(.callout.bold()).foregroundStyle(.blue).frame(width: 82, alignment: .leading)
                                Text("[\(num(prod, "start")), \(num(prod, "end")))").font(.system(.callout, design: .monospaced)).frame(width: 132, alignment: .leading)
                                Text("Tm \(fmtD(prod["amplicon_tm_c"], "%.1f"))°C · GC \(fmtD(prod["amplicon_gc_percent"], "%.1f"))% · MM \(num(prod, "total_mismatches"))")
                                    .font(.callout).foregroundStyle(.secondary)
                                Spacer()
                                let amp = str(prod, "amplicon_sequence")
                                if !amp.isEmpty {
                                    Button(c.t("复制产物", "Copy Amplicon")) {
                                        NSPasteboard.general.clearContents()
                                        NSPasteboard.general.setString(amp, forType: .string)
                                    }
                                }
                            }
                            .padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                        }
                    }
                }

                if thermo.isEmpty && pcr.isEmpty {
                    ReadableEmptyState(
                        icon: "thermometer.medium",
                        title: c.t("尚未运行热力学或 PCR 模拟", "No Thermodynamics or PCR Simulation Yet"),
                        message: c.t("输入引物后点击“计算热力学”或“模拟 PCR”，将在此展示结构化指标卡片与 ASCII 碱基配对图。",
                                     "Enter primers and click Compute Thermo or Simulate PCR to view structured metrics and ASCII base-pairing diagrams.")
                    )
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

        if hasData && !rawText.isEmpty {
            RawJSONDisclosure(c: c, rawText: rawText)
        }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func asciiStructBox(title: String, ascii: String, warn: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.subheadline.bold()).foregroundStyle(warn ? DesignTokens.statusWarn : .secondary).lineLimit(1).truncationMode(.tail)
            VStack(alignment: .leading, spacing: 0) {
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(ascii.isEmpty ? c.t("无显著二级结构", "No significant structure") : ascii)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(ascii.isEmpty ? .secondary : .primary)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: true, vertical: true)
                        .padding(6)
                }
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(Color.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 4))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

// MARK: - 2. Codon Optimization & 50 bp Sliding Window GC% Chart

@MainActor struct CodonStructuredView: View {
    @ObservedObject var c: Client
    let codon: Object
    let synth: Object
    let targetGcMin: Double
    let targetGcMax: Double
    let rawText: String

    private func gcWindows(seq: String, window: Int = 50, step: Int = 10) -> [(pos: Int, gc: Double)] {
        let chars = Array(seq.uppercased())
        guard chars.count >= 10 else { return [] }
        let win = min(window, chars.count)
        let st = max(1, min(step, max(1, chars.count / 40)))
        var pts: [(Int, Double)] = []
        var i = 0
        while i + win <= chars.count {
            var gc = 0
            for j in i..<(i + win) where chars[j] == "G" || chars[j] == "C" { gc += 1 }
            pts.append((i + win / 2, Double(gc) * 100.0 / Double(win)))
            i += st
        }
        return pts
    }

    var body: some View {
        let hasData = !codon.isEmpty || !synth.isEmpty
        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if !codon.isEmpty {
                    let ba = codon["before_after"] as? Object ?? [:]
                    let caiBA = ba["cai"] as? Object ?? [:]
                    let hp = codon["five_prime_hairpin"] as? Object ?? [:]
                    let synthSum = codon["synthesis_summary"] as? Object ?? [:]
                    let constraints = codon["constraint_report"] as? [Object] ?? []
                    let dna = str(codon, "dna_sequence")
                    let windows = gcWindows(seq: dna)

                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            KpiCard(title: "CAI", value: "\(fmtD(caiBA["before"], "%.3f")) → \(fmtD(codon["cai"], "%.3f"))", subtitle: str(codon, "host"), tint: .blue)
                            KpiCard(
                                title: c.t("5′ 发夹 ΔG", "5′ Hairpin ΔG"),
                                value: "\(fmtD(hp["before_dg_kcal_mol"], "%.1f")) → \(fmtD(hp["after_dg_kcal_mol"], "%.1f"))",
                                subtitle: "kcal/mol (\(num(hp, "window_nt")) nt)",
                                tint: (hp["after_dg_kcal_mol"] as? Double ?? 0) >= -3.0 ? DesignTokens.statusPass : DesignTokens.statusWarn
                            )
                            KpiCard(
                                title: c.t("整体 / 滑窗 GC%", "GC% (Win Min–Max)"),
                                value: "\(fmtD(codon["gc_percent"], "%.1f"))%",
                                subtitle: "\(fmtD(codon["window_gc_min_percent"], "%.0f"))–\(fmtD(codon["window_gc_max_percent"], "%.0f"))%",
                                tint: DesignTokens.brandTeal
                            )
                            KpiCard(
                                title: c.t("可合成性", "Synthesizability"),
                                value: str(synthSum, "synthesizability").uppercased(),
                                subtitle: c.t("复杂度 \(fmtD(synthSum["complexity_score"], "%.1f"))", "Score \(fmtD(synthSum["complexity_score"], "%.1f"))"),
                                tint: str(synthSum, "synthesizability") == "standard" ? DesignTokens.statusPass : DesignTokens.statusWarn
                            )
                        }
                    }

                    if !windows.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(c.t("50 bp 滑窗 GC% 分布折线图（绿色阴影为目标区间 \(Int(targetGcMin))–\(Int(targetGcMax))%）",
                                         "50 bp Sliding-Window GC% Profile (Green band: \(Int(targetGcMin))–\(Int(targetGcMax))% target)")).font(.callout.bold())
                                Spacer()
                                Text("\(dna.count) bp").font(.callout).foregroundStyle(.secondary)
                            }
                            Canvas { ctx, size in
                                let padL: CGFloat = 38, padR: CGFloat = 10, padT: CGFloat = 10, padB: CGFloat = 18
                                let w = max(1, size.width - padL - padR), h = max(1, size.height - padT - padB)
                                let maxX = CGFloat(max(1, dna.count))
                                func px(_ pos: Int) -> CGFloat { padL + w * CGFloat(pos) / maxX }
                                func py(_ gc: Double) -> CGFloat { padT + h * CGFloat(1.0 - min(100.0, max(0.0, gc)) / 100.0) }

                                let yTop = py(targetGcMax), yBot = py(targetGcMin)
                                ctx.fill(Path(CGRect(x: padL, y: yTop, width: w, height: max(2, yBot - yTop))), with: .color(.green.opacity(0.16)))

                                for tick in [0.0, 25.0, 50.0, 75.0, 100.0] {
                                    let y = py(tick)
                                    var g = Path(); g.move(to: CGPoint(x: padL, y: y)); g.addLine(to: CGPoint(x: padL + w, y: y))
                                    ctx.stroke(g, with: .color(.secondary.opacity(0.25)), lineWidth: 0.7)
                                    ctx.draw(Text("\(Int(tick))%").font(.system(size: 11, design: .monospaced)).foregroundColor(.secondary),
                                             at: CGPoint(x: 18, y: y))
                                }

                                if let first = windows.first {
                                    var line = Path()
                                    line.move(to: CGPoint(x: px(first.pos), y: py(first.gc)))
                                    for pt in windows.dropFirst() {
                                        line.addLine(to: CGPoint(x: px(pt.pos), y: py(pt.gc)))
                                    }
                                    ctx.stroke(line, with: .color(.blue), lineWidth: 1.8)
                                }
                            }
                            .frame(height: 124)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    if !constraints.isEmpty {
                        Text(c.t("约束求解满足报告", "Constraint Satisfaction Report")).font(.headline)
                        LazyVStack(alignment: .leading, spacing: 5) {
                            ForEach(Array(constraints.enumerated()), id: \.offset) { _, row in
                                CodonConstraintRowView(c: c, row: row, targetGcMin: targetGcMin, targetGcMax: targetGcMax)
                            }
                        }
                    }

                    if !dna.isEmpty {
                        HStack {
                            Text(c.t("优化后 DNA 序列（\(dna.count) bp，已验证翻译 100% 一致）", "Optimized DNA (\(dna.count) bp, 100% back-translation verified)")).font(.callout.bold())
                            Spacer()
                            Button(c.t("复制优化 DNA", "Copy DNA")) {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(dna, forType: .string)
                                c.status = c.t("已复制优化后 DNA 序列", "Copied optimized DNA sequence")
                            }
                        }
                        Text(dna).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                    }
                }

                if !synth.isEmpty {
                    let counts = synth["summary_counts"] as? Object ?? [:]
                    let issues = synth["issues"] as? [Object] ?? []
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            KpiCard(title: c.t("合成复杂度等级", "Synthesizability"), value: str(synth, "synthesizability").uppercased(), tint: str(synth, "synthesizability") == "standard" ? DesignTokens.statusPass : DesignTokens.statusWarn)
                            KpiCard(title: c.t("复杂度评分", "Complexity Score"), value: fmtD(synth["complexity_score"], "%.1f"))
                            KpiCard(title: c.t("整体 GC%", "Global GC%"), value: "\(fmtD(synth["gc_percent"], "%.1f"))%")
                            KpiCard(title: c.t("问题数", "Issues"), value: "\(issues.count)", subtitle: "HP \(num(counts, "hairpin")) · Rep \(num(counts, "direct_repeat") + num(counts, "inverted_repeat"))")
                        }
                    }
                    ForEach(Array(issues.prefix(40).enumerated()), id: \.offset) { _, iss in
                        HStack {
                            Text(str(iss, "severity").uppercased()).font(.subheadline.bold())
                                .foregroundStyle(str(iss, "severity") == "high" ? DesignTokens.statusError : DesignTokens.statusWarn).frame(width: 62, alignment: .leading)
                            Text(str(iss, "kind")).font(.callout.bold()).frame(width: 142, alignment: .leading)
                            Text("[\(num(iss, "start")), \(num(iss, "end")))").font(.system(.callout, design: .monospaced)).frame(width: 112, alignment: .leading)
                            Text(str(iss, "detail")).font(.callout).foregroundStyle(.secondary).lineLimit(2)
                            Spacer()
                        }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
                    }
                }

                if codon.isEmpty && synth.isEmpty {
                    ReadableEmptyState(
                        icon: "waveform.path.ecg",
                        title: c.t("尚未运行密码子优化或合成检查", "No Codon Optimization or Synthesis Check Yet"),
                        message: c.t("输入蛋白或 DNA 编码序列后点击上方按钮，将展示 CAI/5′ 发夹对比卡片、50 bp 滑窗 GC% 折线图与约束求解报告。",
                                     "Enter a protein or DNA CDS and click Optimize to view CAI/5′ hairpin cards, a 50 bp sliding-window GC% chart, and the constraint report.")
                    )
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

        if hasData && !rawText.isEmpty {
            RawJSONDisclosure(c: c, rawText: rawText)
        }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

@MainActor private struct CodonConstraintRowView: View {
    @ObservedObject var c: Client
    let row: Object
    let targetGcMin: Double
    let targetGcMax: Double

    private func friendlyRuleTitle(_ name: String) -> String {
        switch name {
        case "EnforceTranslation": return c.t("保持翻译 100% 一致", "Exact Translation")
        case "AvoidForbiddenSitesAndHomopolymers": return c.t("避开酶切位点与长同聚物", "Avoid Sites & Homopolymers")
        case "MaximizeCAI": return c.t("宿主密码子适配 (CAI)", "Host Codon Adaptation (CAI)")
        case "EnforceGCWindow": return c.t("50 bp 滑窗 GC 均衡", "50 bp Sliding GC Window")
        case "MinimizeFivePrimeHairpin": return c.t("降低 5′ 端发夹折叠", "Minimize 5′ Hairpin")
        case "AvoidCrypticMotifs": return c.t("避开隐性调控基序", "Avoid Cryptic Motifs")
        case "AvoidRepeats": return c.t("避开重复序列", "Avoid Repeats")
        default: return name
        }
    }

    private func fmtMetricVal(_ raw: Any?, ruleName: String) -> String {
        guard let raw else { return "—" }
        if let dict = raw as? Object {
            let minG = (dict["min_gc"] as? Double).map { String(format: "%.0f", $0) } ?? "?"
            let maxG = (dict["max_gc"] as? Double).map { String(format: "%.0f", $0) } ?? "?"
            let oob = num(dict, "out_of_bounds_windows")
            return c.t("\(minG)–\(maxG)%（越界 \(oob) 窗）", "\(minG)–\(maxG)% (\(oob) OOB)")
        }
        if let d = raw as? Double {
            if ruleName == "MinimizeFivePrimeHairpin" { return String(format: "%.2f kcal/mol", d) }
            if ruleName == "MaximizeCAI" { return String(format: "%.3f", d) }
            if d == d.rounded() { return "\(Int(d))" }
            return String(format: "%.2f", d)
        }
        if let i = raw as? Int { return "\(i)" }
        if let s = raw as? String { return s }
        return "—"
    }

    private func tooltipText(name: String, ok: Bool, kind: String, beforeStr: String, afterStr: String) -> String {
        let header = "\(friendlyRuleTitle(name)) (\(name)) · \(beforeStr) → \(afterStr)"
        if ok {
            return header + "\n" + c.t("已完全满足该约束条件。", "Constraint satisfied.")
        }
        if name == "EnforceGCWindow" {
            let afterDict = row["after"] as? Object ?? [:]
            let oob = num(afterDict, "out_of_bounds_windows")
            return header + "\n" + c.t(
                "软约束提示：仍有 \(oob) 个 50 bp 滑窗超出设定目标区间 \(Int(targetGcMin))–\(Int(targetGcMax))%（例如蛋白局部富含高/低 GC 氨基酸如 Gly/Pro/Lys 时难以完全压进窄窗）。不影响翻译一致；如需消除可适当放宽目标 GC 范围。",
                "Soft constraint warning: \(oob) sliding 50 bp window(s) remain outside the \(Int(targetGcMin))–\(Int(targetGcMax))% GC target (common in Gly/Pro/Lys-rich motifs). Translation remains 100% exact; widen GC bounds if stricter compliance is needed."
            )
        }
        if name == "MaximizeCAI" {
            return header + "\n" + c.t(
                "软约束提示：优化后 CAI 略低于 0.70（为满足 GC 均衡、酶切避让或 5′ 发夹约束作了权衡）。",
                "Soft constraint warning: CAI is below 0.70 due to trade-offs with GC balance, enzyme avoidance, or 5′ hairpin reduction."
            )
        }
        if name == "MinimizeFivePrimeHairpin" {
            return header + "\n" + c.t(
                "软约束提示：5′ 起始区二级结构 ΔG 仍较负（稳定发夹可能降低翻译起始效率），建议检查前 30 nt 同义密码子。",
                "Soft constraint warning: 5′ hairpin ΔG remains relatively stable; review synonymous codons in the first 30 nt."
            )
        }
        return header + "\n" + c.t(
            kind == "hard" ? "硬约束未满足：请检查输入参数或禁用位点冲突。" : "软约束未完全达标：不影响蛋白翻译一致，属于多目标优化权衡提示。",
            kind == "hard" ? "Hard constraint violated: review conflicting constraints or forbidden sites." : "Soft optimization target not fully met; translation remains exact."
        )
    }

    var body: some View {
        let ok = row["passed"] as? Bool == true
        let kind = str(row, "kind")
        let name = str(row, "name")
        let beforeStr = fmtMetricVal(row["before"], ruleName: name)
        let afterStr = fmtMetricVal(row["after"], ruleName: name)
        let tip = tooltipText(name: name, ok: ok, kind: kind, beforeStr: beforeStr, afterStr: afterStr)

        return HStack(spacing: 8) {
            Image(systemName: ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                .foregroundStyle(ok ? DesignTokens.statusPass : DesignTokens.statusWarn)
            Text(kind == "hard" ? c.t("硬约束", "HARD") : c.t("软目标", "SOFT"))
                .font(.subheadline.bold())
                .padding(.horizontal, 6).padding(.vertical, 2)
                .background((kind == "hard" ? DesignTokens.statusError : DesignTokens.statusInfo).opacity(0.13), in: Capsule())
                .foregroundStyle(kind == "hard" ? DesignTokens.statusError : DesignTokens.statusInfo)
                .frame(width: 58, alignment: .center)
            Text(friendlyRuleTitle(name))
                .font(.callout.bold())
                .frame(width: 196, alignment: .leading)
                .lineLimit(1)
            Text("\(beforeStr) → \(afterStr)")
                .font(.system(.callout, design: .monospaced))
                .foregroundStyle(ok ? Color.secondary : DesignTokens.statusWarn)
                .lineLimit(1)
                .truncationMode(.tail)
            Spacer(minLength: 4)
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background((ok ? Color.secondary.opacity(0.08) : DesignTokens.statusWarn.opacity(0.09)), in: RoundedRectangle(cornerRadius: 5))
        .instantTooltip(tip, owner: "codon-constraint-\(name)")
    }
}

// MARK: - 3. MSA Color-Coded Alignment Matrix & Conserved Blocks

@MainActor struct MSAStructuredView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    private func baseColor(_ ch: Character) -> Color {
        switch ch {
        case "A": return DesignTokens.statusPass
        case "C": return .blue
        case "G": return DesignTokens.statusWarn
        case "T": return DesignTokens.statusError
        default: return .secondary
        }
    }

    private func styledAlignedSlice(_ chars: ArraySlice<Character>, conservedFlags: ArraySlice<Bool>) -> AttributedString {
        var out = AttributedString()
        for (ch, isCons) in zip(chars, conservedFlags) {
            var piece = AttributedString(String(ch))
            piece.foregroundColor = baseColor(ch)
            if isCons { piece.backgroundColor = DesignTokens.brandTealSelection }
            out.append(piece)
        }
        return out
    }

    private func buildConservedFlags(blocks: [Object], alnLen: Int) -> [Bool] {
        var consFlags = Array(repeating: false, count: max(0, alnLen))
        for b in blocks {
            let s = max(0, num(b, "start")), e = min(alnLen, num(b, "end"))
            if e > s { for idx in s..<e { consFlags[idx] = true } }
        }
        return consFlags
    }

    var body: some View {
        let msaObj = (res["msa"] as? Object) ?? res
        let alignedSeqs = msaObj["aligned_sequences"] as? [Object] ?? []
        let blocks = msaObj["conserved_blocks"] as? [Object] ?? []
        let rawMaj = str(msaObj, "consensus_majority")
        let consStr = rawMaj.isEmpty ? str(msaObj, "consensus_iupac") : rawMaj
        let alnLen = num(msaObj, "alignment_length")
        let primersObj = (res["design"] as? Object) ?? (res["primers"] as? Object)
        let cands = primersObj?["candidates"] as? [Object] ?? []
        let hasData = !alignedSeqs.isEmpty || alnLen > 0 || !blocks.isEmpty || !cands.isEmpty

        // The preview renders only this prefix. Do not materialize the entire alignment as Characters.
        let previewLength = min(1200, max(0, alnLen))
        let consFlags = buildConservedFlags(blocks: blocks, alnLen: previewLength)
        let consChars = Array(consStr.prefix(previewLength))
        let rowChars = alignedSeqs.map { (name: str($0, "name"), chars: Array(str($0, "aligned_sequence").prefix(previewLength))) }
        let blockWidth = 60
        let blockOffsets = Array(stride(from: 0, to: previewLength, by: blockWidth))

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if hasData {
                        let idPct = (msaObj["overall_identity_fraction"] as? Double).map { String(format: "%.1f%%", $0 * 100) } ?? "—"
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 8) {
                                KpiCard(title: c.t("比对引擎", "Engine"), value: str(msaObj, "engine_used").uppercased(), tint: DesignTokens.statusInfo)
                                KpiCard(title: c.t("序列数 / 长度", "Seqs / Len"), value: "\(num(msaObj, "sequence_count")) · \(alnLen) bp")
                                KpiCard(title: c.t("整体一致率", "Identity"), value: idPct, tint: DesignTokens.statusPass)
                                KpiCard(title: c.t("保守区 / 变异位点", "Conserved / Vars"), value: "\(blocks.count) / \(num(msaObj, "variant_site_count"))", tint: DesignTokens.brandTeal)
                            }
                        }

                        if !blocks.isEmpty {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 6) {
                                    Text(c.t("保守区段：", "Conserved blocks:")).font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
                                    ForEach(Array(blocks.prefix(20).enumerated()), id: \.offset) { idx, b in
                                        Text("#\(idx + 1) [\(num(b, "start"))–\(num(b, "end"))] \(num(b, "length_bp")) bp")
                                            .font(.system(.subheadline, design: .monospaced))
                                            .padding(.horizontal, 7).padding(.vertical, 2.5)
                                            .background(DesignTokens.brandTealSelection, in: Capsule())
                                    }
                                }
                            }
                        }

                        if !rowChars.isEmpty {
                            VStack(alignment: .leading, spacing: 8) {
                                HStack {
                                    Text(c.t("彩色碱基对齐矩阵（浅青底=保守区 · A绿 C蓝 G橙 T红）", "Color-Coded Alignment Matrix (Teal tint = Conserved · A/C/G/T)")).font(.callout.bold())
                                    Spacer()
                                    if alnLen > 1200 {
                                        Text(c.t("展示前 1,200 列", "Showing first 1,200 cols")).font(.subheadline).foregroundStyle(.secondary)
                                    }
                                }
                                ForEach(blockOffsets, id: \.self) { offset in
                                    let end = min(offset + blockWidth, previewLength)
                                    ScrollView(.horizontal, showsIndicators: false) {
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(String(repeating: " ", count: 14) + "\(offset)–\(end)").font(.system(size: 11, design: .monospaced)).foregroundStyle(.secondary)
                                            ForEach(Array(rowChars.enumerated()), id: \.offset) { _, row in
                                                let paddedName = String(row.name.prefix(12)).padding(toLength: 13, withPad: " ", startingAt: 0)
                                                if end <= row.chars.count {
                                                    Text(AttributedString(paddedName + " ") + styledAlignedSlice(row.chars[offset..<end], conservedFlags: consFlags[offset..<end]))
                                                        .font(.system(size: 12.5, design: .monospaced))
                                                }
                                            }
                                            if end <= consChars.count {
                                                let stars = String((offset..<end).map { consFlags[$0] ? Character("*") : Character("·") })
                                                Text("Consensus     " + String(consChars[offset..<end]))
                                                    .font(.system(size: 12.5, weight: .bold, design: .monospaced)).foregroundStyle(.primary)
                                                Text("Conserved     " + stars)
                                                    .font(.system(size: 12, design: .monospaced)).foregroundStyle(DesignTokens.brandTeal)
                                            }
                                        }
                                    }
                                    .textSelection(.enabled)
                                    .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                                }
                            }
                        }

                        if !cands.isEmpty {
                            Text(c.t("保守区通用引物候选（\(cands.count) 对）", "Universal Conserved Primer Candidates (\(cands.count))")).font(.headline)
                            ForEach(Array(cands.prefix(10).enumerated()), id: \.offset) { idx, pair in
                                let f = pair["forward"] as? Object ?? [:], r = pair["reverse"] as? Object ?? [:]
                                HStack {
                                    Text("#\(idx + 1)").font(.callout.bold()).frame(width: 32)
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text("F: \(str(f, "sequence")) (Tm \(fmtD(f["tm_c"], "%.1f"))°C)").font(.system(.callout, design: .monospaced))
                                        Text("R: \(str(r, "sequence")) (Tm \(fmtD(r["tm_c"], "%.1f"))°C) · \(num(pair, "product_length")) bp").font(.system(.callout, design: .monospaced))
                                    }
                                    Spacer()
                                    Button(c.t("复制", "Copy")) {
                                        NSPasteboard.general.clearContents()
                                        NSPasteboard.general.setString("F: \(str(f, "sequence"))\nR: \(str(r, "sequence"))", forType: .string)
                                    }.controlSize(.small)
                                }.padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                            }
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "align.horizontal.left",
                            title: c.t("尚未执行多序列比对", "No Multiple Sequence Alignment Yet"),
                            message: c.t("输入至少 2 条同源序列后点击运行，将展示彩色碱基对齐矩阵、保守区高亮与通用简并/保守引物候选。",
                                         "Enter at least 2 homologous sequences and run MSA to view the color-coded alignment matrix and conserved highlights.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if hasData && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - 4. Multiplex Cross-Dimer ΔG Heatmap Matrix & SADDLE/Tiled Views

@MainActor struct MultiplexStructuredView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    private func dgColor(_ dg: Double?) -> Color {
        guard let v = dg else { return Color.secondary.opacity(0.15) }
        if v <= -8.0 { return Color.red.opacity(0.68) }
        if v <= -6.0 { return Color.orange.opacity(0.58) }
        if v <= -4.0 { return Color(red: 0.88, green: 0.66, blue: 0.10).opacity(0.42) }
        return Color.green.opacity(0.32)
    }

    private func buildDimerMatrix(_ interactions: [Object]) -> (keys: [String], matrix: [String: Double]) {
        var keys: [String] = []
        var matrix: [String: Double] = [:]
        for item in interactions {
            let f = item["first"] as? Object ?? [:]
            let s = item["second"] as? Object ?? [:]
            let k1 = "\(str(f, "saved_pair_id"))_\(str(f, "side").prefix(1).uppercased())"
            let k2 = "\(str(s, "saved_pair_id"))_\(str(s, "side").prefix(1).uppercased())"
            if !keys.contains(k1) { keys.append(k1) }
            if !keys.contains(k2) { keys.append(k2) }
            let dg = (item["dimer"] as? Object)?["delta_g_kcal_mol"] as? Double ?? 0.0
            matrix["\(k1)|\(k2)"] = dg
            matrix["\(k2)|\(k1)"] = dg
        }
        return (Array(keys.prefix(16)), matrix)
    }

    var body: some View {
        let interactions = res["interactions"] as? [Object] ?? []
        let flagged = res["flagged_interactions"] as? [Object] ?? []
        let pools = res["pools"] as? [Object] ?? []
        let matrixData = buildDimerMatrix(interactions)
        let hasData = !interactions.isEmpty || !pools.isEmpty

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if !interactions.isEmpty {
                        dimerHeatmapSection(cappedKeys: matrixData.keys, matrix: matrixData.matrix, flagged: flagged)
                    } else if !pools.isEmpty {
                        poolsSection(pools)
                    } else {
                        ReadableEmptyState(
                            icon: "square.grid.3x3.fill",
                            title: c.t("尚未生成交叉二聚体矩阵或多重分池", "No Multiplex Analysis Yet"),
                            message: c.t("勾选至少 2 对引物运行“二聚体检查”或“SADDLE 多池拆分”，或对当前序列生成平铺多重面板。",
                                         "Select ≥2 pairs for Cross-Dimer Heatmap / SADDLE Split, or click Tiled Panel on the active sequence.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if hasData && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func compactKey(_ key: String, maxChars: Int) -> String {
        guard key.count > maxChars, maxChars >= 5 else { return key }
        if key.hasSuffix("_F") || key.hasSuffix("_R") {
            let suffix = String(key.suffix(2))
            return String(key.prefix(maxChars - 3)) + "…" + suffix
        }
        return String(key.prefix(maxChars - 1)) + "…"
    }

    @ViewBuilder private func dimerHeatmapSection(cappedKeys: [String], matrix: [String: Double], flagged: [Object]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                KpiCard(title: c.t("检查引物对", "Pairs"), value: "\(num(res, "pair_count"))")
                KpiCard(title: c.t("跨对交互数", "Cross Pairs"), value: "\(num(res, "interaction_count"))")
                KpiCard(title: c.t("风险二聚体", "Flagged"), value: "\(num(res, "flagged_interaction_count"))", tint: num(res, "flagged_interaction_count") > 0 ? DesignTokens.statusError : DesignTokens.statusPass)
            }
        }
        Text(c.t("跨对交叉二聚体 ΔG 热力矩阵（kcal/mol · 绿>-4 黄-4~-6 橙-6~-8 红≤-8）",
                 "Cross-Pair Heterodimer ΔG Heatmap (kcal/mol · Green>-4, Yellow -4..-6, Orange -6..-8, Red ≤-8)")).font(.callout.bold())
        ScrollView(.horizontal) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 2) {
                    Text("").frame(width: 96)
                    ForEach(cappedKeys, id: \.self) { colKey in
                        Text(compactKey(colKey, maxChars: 8)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            .frame(width: 54).lineLimit(1)
                            .help(colKey)
                    }
                }
                ForEach(cappedKeys, id: \.self) { rowKey in
                    HStack(spacing: 2) {
                        Text(compactKey(rowKey, maxChars: 13)).font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                            .frame(width: 96, alignment: .trailing).lineLimit(1)
                            .help(rowKey)
                        ForEach(cappedKeys, id: \.self) { colKey in
                            let val = matrix["\(rowKey)|\(colKey)"]
                            ZStack {
                                RoundedRectangle(cornerRadius: 3).fill(rowKey == colKey ? Color.secondary.opacity(0.18) : dgColor(val))
                                Text(rowKey == colKey ? "—" : (val.map { String(format: "%.1f", $0) } ?? "·"))
                                    .font(.system(size: 10.5, design: .monospaced))
                            }
                            .frame(width: 54, height: 26)
                            .accessibilityElement(children: .combine)
                            .accessibilityLabel("\(rowKey) × \(colKey)")
                            .accessibilityValue(rowKey == colKey ? "—" : (val.map { String(format: "%.1f kcal/mol", $0) } ?? c.t("未计算", "Not calculated")))
                        }
                    }
                }
            }
            .padding(6)
        }
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

        if !flagged.isEmpty {
            Text(c.t("高风险跨对交互（\(flagged.count) 处）", "Flagged Risky Cross-Dimers (\(flagged.count))")).font(.headline).foregroundStyle(DesignTokens.statusError)
            ForEach(Array(flagged.prefix(15).enumerated()), id: \.offset) { _, item in
                let f = item["first"] as? Object ?? [:], s = item["second"] as? Object ?? [:]
                let dm = item["dimer"] as? Object ?? [:]
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(str(f, "saved_pair_id")).\(str(f, "side")) × \(str(s, "saved_pair_id")).\(str(s, "side")) · ΔG \(fmtD(dm["delta_g_kcal_mol"])) kcal/mol · Tm \(fmtD(dm["tm_c"], "%.1f"))°C")
                        .font(.callout.bold())
                    if !str(dm, "structure").isEmpty {
                        Text(str(dm, "structure")).font(.system(size: 11.5, design: .monospaced)).textSelection(.enabled)
                    }
                }.padding(7).background(DesignTokens.statusError.opacity(0.08), in: RoundedRectangle(cornerRadius: 5))
            }
        }
    }

    @ViewBuilder private func poolsSection(_ pools: [Object]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                KpiCard(title: c.t("分池数", "Pools"), value: "\(pools.count)", tint: DesignTokens.statusInfo)
                if let cov = res["coverage_fraction"] as? Double {
                    KpiCard(title: c.t("平铺覆盖率", "Coverage"), value: String(format: "%.1f%%", cov * 100), tint: DesignTokens.statusPass)
                }
                if let red = res["overall_loss_reduction_percent"] as? Double {
                    KpiCard(title: c.t("SADDLE 损失降幅", "Loss Reduction"), value: String(format: "%.1f%%", red), tint: .blue)
                }
            }
        }
        if !str(res, "order_csv").isEmpty {
            HStack {
                Text(c.t("多重 PCR 分池方案（\(pools.count) 池）", "Multiplex Pool Assignments (\(pools.count) pools)"))
                    .font(.callout.bold())
                Spacer()
                Button(c.t("复制订购 CSV", "Copy Order CSV")) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(str(res, "order_csv"), forType: .string)
                    c.status = c.t("已复制平铺多重 PCR 订购 CSV", "Copied tiled multiplex order CSV")
                }
                .fixedSize()
            }
        }
        ForEach(Array(pools.enumerated()), id: \.offset) { idx, pool in
            let sel = pool["selected_pairs"] as? [Object] ?? []
            VStack(alignment: .leading, spacing: 4) {
                Text(c.t("池 #\(idx + 1) · \(sel.count) 对引物 · 最差 ΔG \(fmtD(pool["worst_verified_dimer_dg_kcal_mol"])) kcal/mol · 损失降幅 \(fmtD(pool["loss_reduction_percent"], "%.1f"))%",
                         "Pool #\(idx + 1) · \(sel.count) pairs · Worst ΔG \(fmtD(pool["worst_verified_dimer_dg_kcal_mol"])) kcal/mol · Loss -\(fmtD(pool["loss_reduction_percent"], "%.1f"))%"))
                    .font(.callout.bold()).foregroundStyle(.blue)
                ForEach(Array(sel.prefix(30).enumerated()), id: \.offset) { _, p in
                    Text("• \(str(p, "target_name")): F \(str(p, "forward")) | R \(str(p, "reverse"))")
                        .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                }
            }.padding(7).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
        }
    }
}

// MARK: - 5. Cloning Structured Primer Table & Fidelity View

@MainActor struct CloningStructuredView: View {
    @ObservedObject var c: Client
    let res: Object
    let rawText: String

    private func extractPrimers() -> [(name: String, seq: String, coreTm: String, fullTm: String, note: String)] {
        var rows: [(String, String, String, String, String)] = []
        if let parts = res["parts"] as? [Object] {
            for p in parts {
                let pName = str(p, "name")
                for (k, tag) in [("forward", "F"), ("reverse", "R")] {
                    if let pr = p[k] as? Object {
                        rows.append(("\(pName)_\(tag)", str(pr, "sequence"), fmtD(pr["annealing_tm_c"], "%.1f"), fmtD(pr["tm_c"], "%.1f"), str(pr, "overhang_4nt")))
                    }
                }
            }
        } else if let prObj = res["primers"] as? Object {
            for (k, tag) in [("forward", "F"), ("reverse", "R")] {
                if let pr = prObj[k] as? Object {
                    let note = "\(str(pr, "enzyme")) (\(str(pr, "restriction_site")))"
                    rows.append(("Insert_\(tag)", str(pr, "sequence"), fmtD(pr["annealing_tm_c"], "%.1f"), fmtD(pr["tm_c"], "%.1f"), note))
                }
            }
        } else if let designs = res["designs"] as? Object {
            for strat in designs.keys.sorted() {
                if let pair = designs[strat] as? Object {
                    for (k, tag) in [("forward", "F"), ("reverse", "R")] {
                        if let pr = pair[k] as? Object {
                            rows.append(("\(strat)_\(tag)", str(pr, "sequence"), fmtD(pr["tm_c"], "%.1f"), fmtD(pr["tm_c"], "%.1f"), "GC \(fmtD(pr["gc_percent"], "%.0f"))%"))
                        }
                    }
                }
            }
        }
        return rows
    }

    var body: some View {
        let primers = extractPrimers()
        let fidelity = res["ligation_fidelity"] as? Object
        let domPlans = res["domestication_plans"] as? [Object] ?? []
        let overhangs = res["overhangs"] as? [String] ?? (res["selected_overhangs"] as? [String] ?? [])
        let frameCheck = res["reading_frame_check"] as? Object
        let protEff = res["protein_effect"] as? Object
        let hasData = !res.isEmpty

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if hasData {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 8) {
                            let rawMethod = str(res, "method")
                            KpiCard(title: c.t("方法", "Method"), value: friendlyCloningMethod(rawMethod, c.lang), tint: DesignTokens.statusInfo, helpText: rawMethod.isEmpty ? "Cloning" : rawMethod)
                            let cLen = max(num(res, "construct_length_bp"), num(res, "mutant_length_bp"))
                            if cLen > 0 {
                                KpiCard(title: c.t("产物长度", "Construct"), value: "\(cLen) bp", subtitle: (res["circular"] as? Bool == true) ? "circular" : "linear", tint: .blue)
                            }
                            if let lf = fidelity, let est = lf["estimated_assembly_fidelity"] as? Double {
                                KpiCard(
                                    title: c.t("T4 连接保真度", "T4 Fidelity"),
                                    value: String(format: "%.1f%%", est * 100),
                                    subtitle: "\(str(lf, "fidelity_tier")) · \(num(lf, "conflict_count")) conflicts",
                                    tint: est >= 0.90 ? DesignTokens.statusPass : (est >= 0.70 ? DesignTokens.statusWarn : DesignTokens.statusError)
                                )
                            }
                            if let fc = frameCheck {
                                let ok = fc["in_frame"] as? Bool == true
                                KpiCard(title: c.t("阅读框校验", "Frame Check"), value: ok ? c.t("同框", "IN-FRAME") : c.t("移码", "FRAMESHIFT"), tint: ok ? DesignTokens.statusPass : DesignTokens.statusError)
                            }
                            if !str(res, "self_ligation_risk").isEmpty {
                                let risk = str(res, "self_ligation_risk")
                                KpiCard(title: c.t("自连风险", "Self-Ligation"), value: risk.uppercased(), tint: risk == "low" ? DesignTokens.statusPass : DesignTokens.statusWarn)
                            }
                            if let pe = protEff {
                                KpiCard(title: c.t("蛋白效应", "Protein"), value: str(pe, "consequence"), subtitle: (pe["changes"] as? [String] ?? []).joined(separator: ","), tint: DesignTokens.brandTeal)
                            }
                        }
                    }

                    if !overhangs.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack(spacing: 5) {
                                Text(c.t("粘性末端：", "Overhangs:")).font(.callout.bold()).fixedSize()
                                ForEach(overhangs, id: \.self) { oh in
                                    Text(oh).font(.system(.callout, design: .monospaced).bold())
                                        .padding(.horizontal, 7).padding(.vertical, 2)
                                        .background(DesignTokens.statusInfo.opacity(0.15), in: Capsule())
                                        .fixedSize()
                                }
                            }
                        }
                    }

                    if !primers.isEmpty {
                        HStack {
                            Text(c.t("克隆扩增引物表（\(primers.count) 条）", "Cloning Primers (\(primers.count))")).font(.headline)
                            Spacer()
                            Button(c.t("一键复制全部引物 (TSV)", "Copy All Primers (TSV)")) {
                                let tsv = "Name\tSequence_5to3\tLength\tCore_Tm\tFull_Tm\n" +
                                    primers.map { "\($0.name)\t\($0.seq)\t\($0.seq.count)\t\($0.coreTm)\t\($0.fullTm)" }.joined(separator: "\n")
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(tsv, forType: .string)
                                c.status = c.t("已复制全部 \(primers.count) 条克隆引物", "Copied all \(primers.count) cloning primers")
                            }
                        }
                        ForEach(Array(primers.enumerated()), id: \.offset) { _, pr in
                            HStack(spacing: 8) {
                                Text(pr.name).font(.callout.bold()).frame(width: 124, alignment: .leading).lineLimit(1)
                                Text(pr.seq).font(.system(.callout, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                                Text("\(pr.seq.count) nt · Tm \(pr.coreTm)/\(pr.fullTm)°C").font(.subheadline).foregroundStyle(.secondary).fixedSize()
                                if !pr.note.isEmpty { Text(pr.note).font(.subheadline).foregroundStyle(DesignTokens.brandTeal).fixedSize() }
                                Button(c.t("复制", "Copy")) {
                                    NSPasteboard.general.clearContents()
                                    NSPasteboard.general.setString(pr.seq, forType: .string)
                                }.controlSize(.small).fixedSize()
                            }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
                        }
                    }

                    if !domPlans.isEmpty {
                        Text(c.t("内切位点同义驯化方案（\(domPlans.count) 处）", "Silent Domestication Plans (\(domPlans.count))")).font(.headline).foregroundStyle(DesignTokens.statusWarn)
                        ForEach(Array(domPlans.enumerated()), id: \.offset) { _, dp in
                            Text("• \(str(dp, "part_name")) (\(str(dp, "enzyme"))): \(str(dp, "original_codon")) → \(str(dp, "suggested_codon")) (AA \(str(dp, "amino_acid")))")
                                .font(.system(.callout, design: .monospaced))
                        }
                    }
                } else {
                    ReadableEmptyState(
                        icon: "circle.hexagongrid",
                        title: c.t("尚未设计克隆组装方案", "No Cloning Design Yet"),
                        message: c.t("选择组装部件、双酶切载体/插入片段或突变位点后点击设计，将展示结构化引物表、T4 连接保真度与阅读框校验。",
                                     "Configure parts or edit locus and click Design to view structured primer tables, ligation fidelity, and frame verification.")
                    )
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(8)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

        if hasData && !rawText.isEmpty {
            RawJSONDisclosure(c: c, rawText: rawText)
        }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

// MARK: - 6. Wet-Lab Structured Master Mix / Assembly / Oligo / Plate Tables

@MainActor struct WetlabStructuredView: View {
    @ObservedObject var c: Client
    let mode: String
    let res: Object
    let rawText: String

    var body: some View {
        let hasData = (mode == "pcr" && res["master_mix_table"] is [Object])
            || (mode == "assembly" && res["dna_components"] is [Object])
            || (mode == "oligos" && res["oligos"] is [Object])
            || (mode == "plate" && res["wells"] is [Object])

        VStack(alignment: .leading, spacing: 4) {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if mode == "pcr", let mm = res["master_mix_table"] as? [Object] {
                        pcrSection(mm)
                    } else if mode == "assembly", let dnaRows = res["dna_components"] as? [Object] {
                        assemblySection(dnaRows)
                    } else if mode == "oligos", let oligos = res["oligos"] as? [Object] {
                        oligosSection(oligos)
                    } else if mode == "plate", let wells = res["wells"] as? [Object] {
                        plateSection(wells)
                    } else {
                        ReadableEmptyState(
                            icon: "flask",
                            title: c.t("尚未计算湿实验配液方案", "No Wet-Lab Calculation Yet"),
                            message: c.t("配置上方反应体系参数后点击计算，将展示清晰的加样体积表、热循环程序、引物复溶体积或 96/384 孔板排布表。",
                                         "Configure parameters and click Compute to view structured pipetting tables, cycling programs, or plate maps.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if hasData && !rawText.isEmpty {
                RawJSONDisclosure(c: c, rawText: rawText)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder private func pcrSection(_ mm: [Object]) -> some View {
        let proto = res["protocol"] as? [Object] ?? []
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                let rawPcrModel = str(res, "tm_model")
                let pcrTmInfo = friendlyTmModel(rawPcrModel, c.lang)
                KpiCard(title: c.t("聚合酶", "Polymerase"), value: str(res, "polymerase"), subtitle: pcrTmInfo.detail, tint: DesignTokens.statusInfo, helpText: rawPcrModel.isEmpty ? pcrTmInfo.detail : rawPcrModel)
                KpiCard(title: c.t("推荐退火 Ta", "Anneal Ta"), value: "\(fmtD(res["recommended_anneal_tm_c"], "%.1f")) °C", subtitle: "ΔTm \(fmtD(res["delta_tm_c"], "%.1f"))°C", tint: .blue)
                KpiCard(title: c.t("延伸时间", "Extension"), value: "\(num(res, "extension_time_s")) s", subtitle: (res["two_step_pcr"] as? Bool == true) ? "2-step" : "3-step")
                KpiCard(title: c.t("预混分装", "Aliquot"), value: "\(fmtD(res["aliquot_master_mix_per_tube_ul"], "%.1f")) µL", subtitle: "×\(fmtD(res["master_mix_multiplier"], "%.1f")) rxns", tint: DesignTokens.statusPass)
            }
        }
        HStack {
            Text(c.t("PCR 预混液加样表", "PCR Master Mix Table")).font(.headline)
            Spacer()
            Button(c.t("复制加样表", "Copy Mix")) {
                let txt = "Component\tPer_Rxn_uL\tMasterMix_uL\tFinal\n" +
                    mm.map { "\(str($0, "component"))\t\(fmtD($0["per_rxn_ul"], "%.2f"))\t\(fmtD($0["master_mix_ul"], "%.2f"))\t\(str($0, "final_conc"))" }.joined(separator: "\n")
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(txt, forType: .string)
                c.status = c.t("已复制 PCR 预混加样表", "Copied PCR master mix table")
            }
        }
        ForEach(Array(mm.enumerated()), id: \.offset) { _, row in
            HStack {
                Text(str(row, "component")).font(.body).frame(maxWidth: .infinity, alignment: .leading)
                Text("\(fmtD(row["per_rxn_ul"], "%.2f")) µL").font(.system(.body, design: .monospaced)).frame(width: 88, alignment: .trailing)
                Text("\(fmtD(row["master_mix_ul"], "%.2f")) µL").font(.system(.body, design: .monospaced).bold()).foregroundStyle(.blue).frame(width: 98, alignment: .trailing)
                Text(str(row, "final_conc")).font(.callout).foregroundStyle(.secondary).frame(width: 108, alignment: .trailing)
            }.padding(.horizontal, 8).padding(.vertical, 5).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
        }
        if !proto.isEmpty {
            Text(c.t("热循环程序", "Thermocycler Program")).font(.headline)
            ForEach(Array(proto.enumerated()), id: \.offset) { _, step in
                HStack {
                    Text(str(step, "step")).font(.body).frame(maxWidth: .infinity, alignment: .leading)
                    Text("\(fmtD(step["temp_c"], "%.1f")) °C").font(.system(.body, design: .monospaced).bold()).frame(width: 82, alignment: .trailing)
                    Text(step["duration_s"] == nil ? "∞" : "\(num(step, "duration_s")) s").font(.system(.body, design: .monospaced)).frame(width: 68, alignment: .trailing)
                    Text("×\(num(step, "cycles"))").font(.callout).foregroundStyle(.secondary).frame(width: 48, alignment: .trailing)
                }.padding(.horizontal, 8).padding(.vertical, 3.5)
            }
        }
    }

    @ViewBuilder private func assemblySection(_ dnaRows: [Object]) -> some View {
        let reagents = res["reagents"] as? [Object] ?? []
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                KpiCard(title: c.t("总 DNA 摩尔量", "Total DNA"), value: "\(fmtD(res["total_dna_pmol"], "%.3f")) pmol", tint: .blue)
                KpiCard(title: c.t("DNA 总加样", "DNA Vol"), value: "\(fmtD(res["total_dna_volume_ul"], "%.2f")) µL")
                KpiCard(title: c.t("补水体积", "Water"), value: "\(fmtD(res["water_volume_ul"], "%.2f")) µL", tint: (res["volume_feasible"] as? Bool == true) ? DesignTokens.statusPass : DesignTokens.statusError)
            }
        }
        Text(c.t("载体 / 插入片段摩尔比加样表", "Vector & Insert Pipetting Table")).font(.headline)
        ForEach(Array(dnaRows.enumerated()), id: \.offset) { _, row in
            HStack {
                Text(str(row, "role").uppercased()).font(.subheadline.bold()).frame(width: 64, alignment: .leading)
                Text(str(row, "name")).font(.callout.bold()).frame(width: 114, alignment: .leading).lineLimit(1)
                Text("\(num(row, "length_bp")) bp").font(.callout).frame(width: 72, alignment: .trailing)
                Text("\(fmtD(row["amount_pmol"], "%.3f")) pmol").font(.system(.callout, design: .monospaced)).frame(width: 92, alignment: .trailing)
                Text("\(fmtD(row["required_ng"], "%.1f")) ng").font(.system(.callout, design: .monospaced)).frame(width: 78, alignment: .trailing)
                Text("\(fmtD(row["volume_ul"], "%.2f")) µL").font(.system(.callout, design: .monospaced).bold()).foregroundStyle(.blue).frame(width: 78, alignment: .trailing)
                Text(str(row, "pipette_note")).font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
        }
        ForEach(Array(reagents.enumerated()), id: \.offset) { _, r in
            HStack {
                Text(str(r, "component")).font(.body)
                Spacer()
                Text("\(fmtD(r["volume_ul"], "%.2f")) µL").font(.system(.body, design: .monospaced).bold())
            }.padding(.horizontal, 8).padding(.vertical, 2)
        }
        Text(c.t("孵育条件：", "Incubation: ") + str(res, "incubation_protocol")).font(.callout).foregroundStyle(.secondary)
    }

    @ViewBuilder private func oligosSection(_ oligos: [Object]) -> some View {
        HStack {
            Text(c.t("引物复溶与稀释表（母液 \(fmtD(res["target_stock_um"], "%.0f")) µM）",
                     "Oligo Resuspension & Working Dilution (\(fmtD(res["target_stock_um"], "%.0f")) µM Stock)")).font(.headline)
            Spacer()
            Button(c.t("复制厂商订购表", "Copy Order Sheet")) {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(str(res, "order_sheet"), forType: .string)
                c.status = c.t("已复制引物订购单", "Copied oligo order sheet")
            }
        }
        ForEach(Array(oligos.enumerated()), id: \.offset) { _, o in
            let wd = o["working_dilution"] as? Object ?? [:]
            HStack {
                Text(str(o, "name")).font(.callout.bold()).frame(width: 110, alignment: .leading).lineLimit(1)
                Text(str(o, "sequence")).font(.system(.callout, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                Text("\(fmtD(o["yield_nmol"], "%.1f")) nmol").font(.callout).frame(width: 70, alignment: .trailing)
                Text("+\(fmtD(o["resuspension_buffer_ul"], "%.1f")) µL TE").font(.system(.callout, design: .monospaced).bold()).foregroundStyle(.blue).frame(width: 98, alignment: .trailing)
                Text(c.t("工作液 \(fmtD(wd["stock_ul"], "%.1f"))+\(fmtD(wd["water_ul"], "%.1f")) µL",
                         "Work \(fmtD(wd["stock_ul"], "%.1f"))+\(fmtD(wd["water_ul"], "%.1f")) µL")).font(.subheadline).foregroundStyle(.secondary).fixedSize()
            }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
        }
    }

    @ViewBuilder private func plateSection(_ wells: [Object]) -> some View {
        Text(c.t("孔板排布明细（前 \(min(wells.count, 48)) / \(wells.count) 孔）", "Assigned Wells (showing \(min(wells.count, 48)) / \(wells.count))")).font(.headline)
        ForEach(Array(wells.prefix(48).enumerated()), id: \.offset) { _, w in
            HStack {
                Text(str(w, "well_id")).font(.system(.callout, design: .monospaced).bold()).foregroundStyle(.blue).frame(width: 44, alignment: .leading)
                Text(str(w, "role").uppercased()).font(.subheadline.bold()).frame(width: 72, alignment: .leading)
                Text(str(w, "sample_name")).font(.callout).frame(width: 132, alignment: .leading).lineLimit(1)
                Text(str(w, "assay_name")).font(.callout).foregroundStyle(.secondary).frame(width: 112, alignment: .leading).lineLimit(1)
                Text("MM \(fmtD(w["master_mix_ul"], "%.1f")) + Tpl \(fmtD(w["template_ul"], "%.1f")) = \(fmtD(w["total_ul"], "%.1f")) µL")
                    .font(.system(.callout, design: .monospaced))
                Spacer()
            }.padding(.horizontal, 8).padding(.vertical, 4).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
        }
    }
}
