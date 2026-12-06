import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

// MARK: - Milestone M8 Models & State (Zero @State / @Observable / #Preview; CLT Safe)

struct GelMarkerPin: Identifiable {
    let id = UUID()
    var xNorm: Double
    var yNorm: Double
    var sizeBp: Int
}

struct GelSamplePin: Identifiable {
    let id = UUID()
    var xNorm: Double
    var yNorm: Double
    var lane: String
    var label: String
}

enum BenchSubTool: String, CaseIterable, Identifiable {
    case solution, nanodrop, culture, centrifuge, buffers
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .solution: return lang == .en ? "Solutions & Serial" : "溶液与梯度稀释"
        case .nanodrop: return lang == .en ? "NanoDrop & Copies" : "NanoDrop 与拷贝数"
        case .culture: return lang == .en ? "OD₆₀₀ & Transf." : "菌液与转化效率"
        case .centrifuge: return lang == .en ? "RPM ↔ RCF" : "离心机换算"
        case .buffers: return lang == .en ? "Buffer Recipes" : "常用缓冲液配方"
        }
    }
}

@MainActor final class M8ToolsState: ObservableObject {
    // 1. Real Electrophoresis Gel Sizing (Raw photo strictly stays local in memory)
    @Published var gelImage: NSImage? = nil
    @Published var gelImageName = ""
    @Published var gelPixelHeight: Double = 1000.0
    @Published var gelLadderPreset = "neb_1kb_plus"
    @Published var gelClickMode = "marker"          // well | marker | sample
    @Published var gelWellYNorm: Double = 0.08
    @Published var gelNextMarkerBp = "10000"
    @Published var gelMarkerCursor = 0
    @Published var gelNextSampleLane = "Lane 2"
    @Published var gelNextSampleLabel = "Band 1"
    @Published var gelMarkers: [GelMarkerPin] = []
    @Published var gelSamples: [GelSamplePin] = []
    @Published var gelMethod = "auto"               // auto | piecewise_monotone | log_linear | log_quadratic
    @Published var gelExpectedMode = "manual"       // manual | digest | pcr
    @Published var gelExpectedManual = ""
    @Published var gelExpectedEnzymes = "EcoRI,PstI"
    @Published var gelExpectedFwd = ""
    @Published var gelExpectedRev = ""
    @Published var gelTolerancePct = "10"
    @Published var gelResult: Object = [:]
    @Published var gelShowRaw = false
    var gelSizeTask: Task<Void, Never>?

    // 2. Daily Lab Bench Toolkit
    @Published var benchTool: BenchSubTool = .solution
    @Published var benchShowRaw = false

    // 2a. Solution Prep & Serial Dilution
    @Published var solMode = "mass_prep"            // mass_prep | c1v1 | serial_dilution
    @Published var solMW = "121.14"
    @Published var solTargetConc = "50"
    @Published var solTargetConcUnit = "mM"
    @Published var solTargetVol = "500"
    @Published var solTargetVolUnit = "mL"
    @Published var solC1 = "1"
    @Published var solC1Unit = "M"
    @Published var solC2 = "50"
    @Published var solC2Unit = "mM"
    @Published var solV2 = "100"
    @Published var solV2Unit = "mL"
    @Published var solSerialStart = "1000"
    @Published var solSerialUnit = "ng/uL"
    @Published var solSerialFactor = "10"
    @Published var solSerialSteps = "6"
    @Published var solSerialFinalUl = "100"
    @Published var solResult: Object = [:]

    // 2b. NanoDrop & Copy Number
    @Published var ndAnalyte = "dsDNA"              // dsDNA | ssDNA | RNA | ssOligo | protein_a280
    @Published var ndA260 = "2.0"
    @Published var ndA280 = "1.08"
    @Published var ndA230 = "0.95"
    @Published var ndConcNgUl = ""
    @Published var ndLenBp = "3000"
    @Published var ndPathMm = "10"
    @Published var ndDilFactor = "1"
    @Published var ndProtEps = "55000"
    @Published var ndProtMwKda = "45.0"
    @Published var ndResult: Object = [:]

    // 2c. Culture OD600 & Transformation Efficiency
    @Published var culMode = "od600_dilution"       // od600_dilution | transformation_efficiency
    @Published var culCurOD = "2.0"
    @Published var culTargetOD = "0.1"
    @Published var culFinalMl = "50"
    @Published var culColonies = "200"
    @Published var culDnaNg = "0.1"
    @Published var culRecoveryUl = "1000"
    @Published var culPlatedUl = "100"
    @Published var culDilFactor = "1"
    @Published var culResult: Object = [:]

    // 2d. Centrifuge RPM <-> RCF
    @Published var cfgDirection = "rpm_to_rcf"      // rpm_to_rcf | rcf_to_rpm
    @Published var cfgRadiusCm = "8.4"
    @Published var cfgRPM = "13000"
    @Published var cfgRCF = "15871"
    @Published var cfgResult: Object = [:]

    // 2e. Standard Buffer Recipes
    @Published var bufID = "50x_tae"
    @Published var bufTargetMl = "500"
    @Published var bufResult: Object = [:]

    // 3. Local Hot Backups Manager
    @Published var backupDir = ""
    @Published var backupItems: [Object] = []
    @Published var backupIntervalMin = 0
    @Published var backupKeepLast = "5"
    @Published var backupLabel = "manual"
    @Published var backupSelectedPath = ""
    @Published var backupMessage = ""

    static let ladderPresets: [(id: String, name: String, bands: [Int])] = [
        ("neb_1kb_plus", "NEB 1 kb Plus (0.1–10 kb)", [10000, 8000, 6000, 5000, 4000, 3000, 2000, 1500, 1200, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100]),
        ("neb_1kb", "NEB 1 kb (0.5–10 kb)", [10000, 8000, 6000, 5000, 4000, 3000, 2000, 1500, 1000, 500]),
        ("neb_100bp", "NEB 100 bp (0.1–1.5 kb)", [1517, 1200, 1000, 900, 800, 700, 600, 500, 400, 300, 200, 100]),
        ("thermo_generuler_1kb_plus", "GeneRuler 1 kb Plus (75 bp–20 kb)", [20000, 10000, 7000, 5000, 4000, 3000, 2000, 1500, 1000, 700, 500, 400, 300, 200, 75]),
        ("lambda_hindiii", "λ-HindIII Digest (125 bp–23.1 kb)", [23130, 9416, 6557, 4361, 2322, 2027, 564, 125]),
    ]

    static let standardBuffers: [(id: String, zh: String, en: String)] = [
        ("50x_tae", "50× TAE 电泳缓冲液", "50X TAE Buffer"),
        ("1x_tae", "1× TAE 工作液（50× 稀释）", "1X TAE Working Buffer"),
        ("10x_tbe", "10× TBE 电泳缓冲液", "10X TBE Buffer"),
        ("1x_tbe", "1× TBE 工作液（10× 稀释）", "1X TBE Working Buffer"),
        ("10x_pbs", "10× PBS 缓冲液 (pH 7.4)", "10X PBS (pH 7.4)"),
        ("1x_pbs", "1× PBS 缓冲液 (pH 7.4)", "1X PBS (pH 7.4)"),
        ("lb_broth", "LB 液体培养基 (Miller)", "LB Broth (Miller)"),
        ("lb_agar", "LB 琼脂固体培养基", "LB Agar Plates"),
        ("tris_hcl_1m", "1 M Tris-HCl 母液 (pH 8.0)", "1 M Tris-HCl Stock"),
        ("edta_0_5m_ph8", "0.5 M EDTA 母液 (pH 8.0)", "0.5 M EDTA Stock"),
        ("te_buffer_1x", "1× TE DNA 保存液", "1X TE Buffer"),
        ("soc_medium", "SOC 转化复苏培养基", "SOC Recovery Medium"),
    ]

    func currentPresetBands() -> [Int] {
        Self.ladderPresets.first(where: { $0.id == gelLadderPreset })?.bands ?? []
    }

    func syncNextMarkerBp() {
        let bands = currentPresetBands()
        let used = Set(gelMarkers.map(\.sizeBp))
        if let next = bands.first(where: { !used.contains($0) }) {
            gelNextMarkerBp = String(next)
        }
    }

    func reset() {
        gelResult = [:]
        solResult = [:]; ndResult = [:]; culResult = [:]; cfgResult = [:]; bufResult = [:]
    }

    func loadLocalGelImage(from url: URL) throws {
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        guard size > 0 && size <= 25 * 1024 * 1024 else {
            throw AppError(text: "Gel image must be non-empty and <= 25 MB.")
        }
        guard let img = NSImage(contentsOf: url) else {
            throw AppError(text: "Unsupported image format. Please choose a PNG, JPEG, TIFF, or HEIC gel photo.")
        }
        let pxH = img.representations.first.map { Double($0.pixelsHigh) } ?? Double(img.size.height)
        gelImage = img
        gelImageName = url.lastPathComponent
        gelPixelHeight = pxH > 10 ? pxH : max(Double(img.size.height), 1000.0)
        gelMarkers = []
        gelSamples = []
        gelResult = [:]
        gelWellYNorm = 0.08
        gelClickMode = "marker"
        syncNextMarkerBp()
    }

    func loadSyntheticDemoGel() {
        // Generate a realistic local agarose gel photo using CoreGraphics so users can test click-calibration offline immediately.
        let w = 480, h = 520
        let img = NSImage(size: NSSize(width: w, height: h))
        img.lockFocus()
        NSColor(calibratedWhite: 0.09, alpha: 1.0).setFill()
        NSRect(x: 0, y: 0, width: w, height: h).fill()

        // Draw gel wells at top (yNorm = 0.08 -> top-down y = 42 px)
        let wellYTop = CGFloat(h) * (1.0 - 0.08)
        NSColor(calibratedWhite: 0.22, alpha: 1.0).setFill()
        for laneX in [68.0, 178.0, 288.0, 390.0] {
            NSRect(x: laneX - 28, y: wellYTop - 6, width: 56, height: 11).fill()
        }

        // Synthetic NEB 1 kb Plus ladder positions (log-linear + realistic agarose slight curvature)
        let demoMarkers: [(bp: Int, yNorm: Double, bright: Bool)] = [
            (10000, 0.20, false),
            (6000, 0.26, false),
            (3000, 0.36, true),
            (2000, 0.43, false),
            (1500, 0.49, false),
            (1000, 0.57, true),
            (500, 0.72, true),
            (200, 0.88, false),
        ]
        for m in demoMarkers {
            let cy = CGFloat(h) * (1.0 - CGFloat(m.yNorm))
            let alpha: CGFloat = m.bright ? 0.95 : 0.65
            NSColor(calibratedRed: 0.92, green: 0.96, blue: 1.0, alpha: alpha).setFill()
            NSBezierPath(roundedRect: NSRect(x: 42, y: cy - (m.bright ? 3.0 : 2.0), width: 52, height: m.bright ? 6.0 : 4.0), xRadius: 2, yRadius: 2).fill()
        }

        // Draw synthetic sample bands across Lanes 2, 3, 4
        let demoSamples: [(lane: String, label: String, xNorm: Double, yNorm: Double)] = [
            ("Lane 2", "Vector_Digest", 178.0 / Double(w), 0.375),
            ("Lane 2", "Insert_Digest", 178.0 / Double(w), 0.535),
            ("Lane 3", "PCR_Amplicon", 288.0 / Double(w), 0.635),
        ]
        for sb in demoSamples {
            let cx = CGFloat(sb.xNorm) * CGFloat(w)
            let cy = CGFloat(h) * (1.0 - CGFloat(sb.yNorm))
            NSColor(calibratedRed: 0.85, green: 1.0, blue: 0.92, alpha: 0.90).setFill()
            NSBezierPath(roundedRect: NSRect(x: cx - 25, y: cy - 2.5, width: 50, height: 5.0), xRadius: 2, yRadius: 2).fill()
        }
        img.unlockFocus()

        gelImage = img
        gelImageName = "demo-agarose-gel.png"
        gelPixelHeight = Double(h)
        gelLadderPreset = "neb_1kb_plus"
        gelWellYNorm = 0.08
        gelMarkers = demoMarkers.map { GelMarkerPin(xNorm: 68.0 / Double(w), yNorm: $0.yNorm, sizeBp: $0.bp) }
        gelSamples = demoSamples.map { GelSamplePin(xNorm: $0.xNorm, yNorm: $0.yNorm, lane: $0.lane, label: $0.label) }
        gelExpectedMode = "manual"
        gelExpectedManual = "2686, 1200, 750"
        gelClickMode = "sample"
        gelResult = [:]
        syncNextMarkerBp()
    }
}

// MARK: - 1. Real Electrophoresis Gel Sizing View

@MainActor struct RealGelSizingView: View {
    @ObservedObject var c: Client
    @ObservedObject var m8: M8ToolsState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Button(c.t("打开凝胶照片…", "Open Gel Photo…")) { openGelPhoto() }
                    Button(c.t("载入示例凝胶", "Demo Gel")) {
                        m8.loadSyntheticDemoGel()
                        c.work(c.t("计算示例凝胶条带", "Size demo gel")) { try await runGelSize() }
                    }
                    Spacer()
                    Button(c.t("计算条带大小", "Size Bands")) {
                        c.work(c.t("凝胶条带校准测算", "Real gel sizing")) { try await runGelSize() }
                    }.buttonStyle(.borderedProminent).disabled(m8.gelMarkers.count < 3 || c.busy)
                }
                HStack(spacing: 8) {
                    Picker(c.t("Marker 预设", "Ladder"), selection: $m8.gelLadderPreset) {
                        ForEach(M8ToolsState.ladderPresets, id: \.id) { Text($0.name).tag($0.id) }
                        Text(c.t("自定义 Ladder", "Custom Ladder")).tag("custom")
                    }.frame(width: 242).onChange(of: m8.gelLadderPreset) { _, _ in m8.syncNextMarkerBp() }
                    Picker(c.t("校准", "Fit"), selection: $m8.gelMethod) {
                        Text(c.t("自动 (PCHIP)", "Auto (PCHIP)")).tag("auto")
                        Text("PCHIP").tag("piecewise_monotone")
                        Text(c.t("对数线性", "Log-Linear")).tag("log_linear")
                        Text(c.t("对数二次", "Log-Quad")).tag("log_quadratic")
                    }.frame(width: 176)
                    Spacer(minLength: 0)
                }
            }

            // Annotation click-mode toolbar
            HStack(spacing: 6) {
                Picker("", selection: $m8.gelClickMode) {
                    Text(c.t("设加样孔线", "Well Line")).tag("well")
                    Text(c.t("标 Marker", "Mark Ladder")).tag("marker")
                    Text(c.t("标样本条带", "Mark Sample")).tag("sample")
                }.labelsHidden().pickerStyle(.segmented).fixedSize()

                if m8.gelClickMode == "marker" {
                    Text("bp").font(.callout)
                    TextField("3000", text: $m8.gelNextMarkerBp).frame(width: 68).font(.system(.callout, design: .monospaced))
                } else if m8.gelClickMode == "sample" {
                    TextField(c.t("泳道", "Lane"), text: $m8.gelNextSampleLane).frame(width: 72).font(.callout)
                    TextField(c.t("名称", "Label"), text: $m8.gelNextSampleLabel).frame(width: 88).font(.callout)
                }

                Spacer()
                Button(c.t("撤销 Marker", "Undo M")) { if !m8.gelMarkers.isEmpty { m8.gelMarkers.removeLast(); m8.syncNextMarkerBp() } }
                    .disabled(m8.gelMarkers.isEmpty)
                Button(c.t("撤销样本", "Undo S")) { if !m8.gelSamples.isEmpty { m8.gelSamples.removeLast() } }
                    .disabled(m8.gelSamples.isEmpty)
                Button(c.t("清空标注", "Clear")) { m8.gelMarkers = []; m8.gelSamples = []; m8.gelResult = [:]; m8.syncNextMarkerBp() }
                    .disabled(m8.gelMarkers.isEmpty && m8.gelSamples.isEmpty)
            }

            HStack(alignment: .top, spacing: 10) {
                gelPhotoCanvas
                    .frame(minWidth: 260, idealWidth: 340, maxWidth: 400, maxHeight: .infinity)
                    .clipped()
                gelResultsPane
                    .frame(minWidth: 300, maxWidth: .infinity, maxHeight: .infinity)
                    .clipped()
            }
        }
    }

    private var gelPhotoCanvas: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(m8.gelImageName.isEmpty
                     ? c.t("拖入本地 PNG/JPEG 凝胶照片，或点击“打开凝胶照片”", "Drop local PNG/JPEG gel photo here, or click Open Gel Photo")
                     : "\(m8.gelImageName) · M:\(m8.gelMarkers.count) · S:\(m8.gelSamples.count)")
                    .font(.callout.bold())
                    .lineLimit(1)
                Spacer()
                Text(c.t("图像仅存本机", "Local only")).font(.subheadline).foregroundStyle(.secondary)
            }

            ZStack {
                RoundedRectangle(cornerRadius: 6)
                    .fill(Color.black.opacity(0.88))
                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.secondary.opacity(0.35), lineWidth: 1))

                if let img = m8.gelImage {
                    let aspect = max(0.25, min(4.0, img.size.width / max(1.0, img.size.height)))
                    Image(nsImage: img)
                        .resizable()
                        .aspectRatio(aspect, contentMode: .fit)
                        .overlay {
                            GeometryReader { geo in
                                let sizedList = m8.gelResult["sized_samples"] as? [Object] ?? []
                                ZStack(alignment: .topLeading) {
                                    ZStack(alignment: .topLeading) {
                                        // Well origin dashed yellow line
                                        Path { p in
                                            let wy = CGFloat(m8.gelWellYNorm) * geo.size.height
                                            p.move(to: CGPoint(x: 0, y: wy))
                                            p.addLine(to: CGPoint(x: geo.size.width, y: wy))
                                        }
                                        .stroke(Color.yellow.opacity(0.85), style: StrokeStyle(lineWidth: 1.2, dash: [5, 4]))

                                        Text(c.t("加样孔 y₀", "Wells y₀"))
                                            .font(.system(size: 10.5, weight: .bold, design: .monospaced))
                                            .foregroundStyle(.yellow)
                                            .position(x: 42, y: max(11, CGFloat(m8.gelWellYNorm) * geo.size.height - 9))

                                        // Marker pins (cyan) with balanced PAV relaxation & elbow leader lines
                                        let markerYs = relaxPinLabelYs(m8.gelMarkers.map { CGFloat($0.yNorm) * geo.size.height }, minY: 13, maxY: max(22, geo.size.height - 13), minGap: 17)
                                        ForEach(Array(m8.gelMarkers.enumerated()), id: \.element.id) { idx, pin in
                                            let px = CGFloat(pin.xNorm) * geo.size.width
                                            let py = CGFloat(pin.yNorm) * geo.size.height
                                            let ly = idx < markerYs.count ? markerYs[idx] : py
                                            let tickL = max(0, px - 18)
                                            let tickR = min(geo.size.width, px + 18)
                                            let placeRight = (px + 68 <= geo.size.width)
                                            let labelX = placeRight ? min(geo.size.width - 26, px + 44) : max(26, px - 44)
                                            let edgeStart = placeRight ? tickR + 1 : tickL - 1
                                            let edgeEnd = placeRight ? (labelX - 20) : (labelX + 20)
                                            Path { p in
                                                p.move(to: CGPoint(x: tickL, y: py))
                                                p.addLine(to: CGPoint(x: tickR, y: py))
                                            }
                                            .stroke(Color.cyan, lineWidth: 2.0)
                                            if abs(ly - py) > 1.5 {
                                                let midX = (edgeStart + edgeEnd) * 0.5
                                                Path { p in
                                                    p.move(to: CGPoint(x: edgeStart, y: py))
                                                    p.addLine(to: CGPoint(x: midX, y: py))
                                                    p.addLine(to: CGPoint(x: midX, y: ly))
                                                    p.addLine(to: CGPoint(x: edgeEnd, y: ly))
                                                }
                                                .stroke(Color.cyan.opacity(0.75), lineWidth: 1.0)
                                            }
                                            Text("\(pin.sizeBp)")
                                                .font(.system(size: 10.5, weight: .bold, design: .monospaced))
                                                .padding(.horizontal, 4).padding(.vertical, 1)
                                                .background(Color.black.opacity(0.78), in: RoundedRectangle(cornerRadius: 3))
                                                .foregroundStyle(.cyan)
                                                .position(x: labelX, y: ly)
                                        }

                                        // Sample pins (bright green) + live estimated bp with horizontal-clustered balanced PAV & leader lines
                                        let sampleLabels: [String] = m8.gelSamples.enumerated().map { idx, pin in
                                            if idx < sizedList.count, let bp = sizedList[idx]["estimated_bp_int"] as? Int {
                                                return "\(pin.label): \(bp) bp"
                                            }
                                            return pin.label
                                        }
                                        let sampleMeta: [(px: CGFloat, py: CGFloat, lx: CGFloat, halfW: CGFloat)] = m8.gelSamples.enumerated().map { idx, pin in
                                            let px = CGFloat(pin.xNorm) * geo.size.width
                                            let py = CGFloat(pin.yNorm) * geo.size.height
                                            let estW = min(max(36, geo.size.width - 12), CGFloat(sampleLabels[idx].count) * 6.4 + 14)
                                            let halfW = estW * 0.5
                                            let lx = min(max(halfW + 4, px), max(halfW + 4, geo.size.width - halfW - 4))
                                            return (px, py, lx, halfW)
                                        }
                                        let sampleYs = relaxClusteredSampleYs(
                                            idealYs: sampleMeta.map { max(13, $0.py - 14) },
                                            xSpans: sampleMeta.map { ($0.lx - $0.halfW - 4, $0.lx + $0.halfW + 4) },
                                            minY: 13,
                                            maxY: max(22, geo.size.height - 13),
                                            minGap: 18
                                        )
                                        ForEach(Array(m8.gelSamples.enumerated()), id: \.element.id) { idx, _ in
                                            let meta = sampleMeta[idx]
                                            let ly = idx < sampleYs.count ? sampleYs[idx] : max(13, meta.py - 14)
                                            let displaced = abs(ly - (meta.py - 14)) > 1.5 || abs(meta.lx - meta.px) > 4.0
                                            if abs(ly - meta.py) > 1.5 {
                                                let targetY = ly < meta.py ? (ly + 8) : (ly - 8)
                                                Path { p in
                                                    p.move(to: CGPoint(x: meta.px, y: meta.py))
                                                    p.addLine(to: CGPoint(x: meta.lx, y: targetY))
                                                }
                                                .stroke(Color.green.opacity(displaced ? 0.85 : 0.55), lineWidth: displaced ? 1.15 : 0.95)
                                            }
                                            Circle()
                                                .fill(Color.green)
                                                .frame(width: 8, height: 8)
                                                .position(x: meta.px, y: meta.py)
                                            Text(sampleLabels[idx])
                                                .font(.system(size: 10.5, weight: .bold, design: .monospaced))
                                                .padding(.horizontal, 5).padding(.vertical, 1.5)
                                                .background(Color.black.opacity(0.80), in: RoundedRectangle(cornerRadius: 3))
                                                .foregroundStyle(.green)
                                                .position(x: meta.lx, y: ly)
                                        }
                                    }
                                    .allowsHitTesting(false)
                                }
                                .frame(width: geo.size.width, height: geo.size.height)
                                .contentShape(Rectangle())
                                .onTapGesture(coordinateSpace: .local) { pt in
                                    let xn = max(0.02, min(0.98, Double(pt.x / max(1, geo.size.width))))
                                    let yn = max(0.01, min(0.99, Double(pt.y / max(1, geo.size.height))))
                                    handleGelTap(xNorm: xn, yNorm: yn)
                                }
                            }
                        }
                } else {
                    VStack(spacing: 8) {
                        Image(systemName: "photo.on.rectangle.angled").font(.largeTitle).foregroundStyle(Color.white.opacity(0.78))
                        Text(c.t(
                            "拖拽本地 PNG / JPEG 电泳凝胶照片到此处\n或点击上方“打开凝胶照片” / “载入示例凝胶”",
                            "Drag a local PNG / JPEG agarose gel photo here\nor click Open Gel Photo / Demo Gel above"
                        )).font(.callout).multilineTextAlignment(.center).foregroundStyle(Color.white.opacity(0.80))
                    }.padding()
                }
            }
            .onDrop(of: [UTType.fileURL], isTargeted: nil) { providers in
                guard let first = providers.first else { return false }
                _ = first.loadObject(ofClass: URL.self) { fileURL, _ in
                    guard let fileURL else { return }
                    Task { @MainActor in
                        do {
                            try m8.loadLocalGelImage(from: fileURL)
                            c.status = c.t("已载入本地凝胶照片：\(fileURL.lastPathComponent)", "Loaded local gel photo: \(fileURL.lastPathComponent)")
                        } catch {
                            c.status = error.localizedDescription
                        }
                    }
                }
                return true
            }
        }
    }

    private var gelResultsPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            // Expected bands comparison bar
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(c.t("预期条带比对", "Expected Compare")).font(.callout.bold()).fixedSize()
                    ScrollableStringTabBar(options: [
                        ("manual", c.t("手动 bp", "Manual bp")),
                        ("digest", c.t("虚拟酶切", "Digest")),
                        ("pcr", "PCR"),
                    ], selection: $m8.gelExpectedMode)
                    Text("±%").font(.callout).fixedSize()
                    TextField("10", text: $m8.gelTolerancePct).frame(width: 36).font(.callout)
                }
                if m8.gelExpectedMode == "manual" {
                    TextField(c.t("逗号分隔预期大小 (bp)，如 2686, 1500, 800（可留空）", "Comma-separated expected bp, e.g. 2686, 1500, 800 (optional)"),
                              text: $m8.gelExpectedManual).font(.system(.callout, design: .monospaced))
                } else if m8.gelExpectedMode == "digest" {
                    HStack {
                        Text(c.t("限制酶", "Enzymes")).font(.callout)
                        TextField("EcoRI,PstI", text: $m8.gelExpectedEnzymes).font(.system(.callout, design: .monospaced))
                        if c.sid.isEmpty {
                            Text(c.t("（请先在主窗打开序列）", "(Open a sequence first)")).font(.subheadline).foregroundStyle(.orange)
                        }
                    }
                } else {
                    HStack {
                        TextField("Forward 5'-3'", text: $m8.gelExpectedFwd).font(.system(.callout, design: .monospaced))
                        TextField("Reverse 5'-3'", text: $m8.gelExpectedRev).font(.system(.callout, design: .monospaced))
                    }
                }
            }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

            // Calibration metrics & sample results
            if m8.gelResult.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(c.t(
                        "使用步骤：\n1. 打开或拖入凝胶照片（或点“载入示例凝胶”体验）。\n2. 在图上标出至少 3 条 Marker 条带（自动按 Ladder 预设步进 bp）和任意样本条带。\n3. 点击“计算条带大小”获取校准 R²、实测 bp 及与预期酶切/PCR 条带的偏差。",
                        "Quick Guide:\n1. Open or drop a local gel photo (or click Demo Gel).\n2. Click at least 3 Marker bands (auto-advancing through your chosen Ladder) and any Sample bands.\n3. Click Size Bands to compute calibration R², estimated bp, and expected digest/PCR deltas."
                    )).font(.callout).foregroundStyle(.secondary)
                    Spacer()
                }.padding(8).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
            } else {
                let cal = m8.gelResult["calibration"] as? Object ?? [:]
                let lin = cal["log_linear"] as? Object ?? [:]
                let r2 = (lin["r_squared"] as? Double).map { String(format: "%.5f", $0) } ?? "—"
                let rmse = (lin["rmse_log10"] as? Double).map { String(format: "%.4f", $0) } ?? "—"
                let warnings = m8.gelResult["warnings"] as? [String] ?? []
                let sized = m8.gelResult["sized_samples"] as? [Object] ?? []
                let expObj = m8.gelResult["expected_comparison"] as? Object ?? [:]
                let expList = (expObj["expected_bands_bp"] as? [Int]) ?? []
                let residuals = cal["marker_residuals"] as? [Object] ?? []

                HStack(spacing: 8) {
                    gelMetricBox(c.t("线性 R²", "Linear R²"), r2, accent: (lin["r_squared"] as? Double ?? 0) >= 0.96 ? .green : .orange)
                    gelMetricBox("RMSE (log₁₀)", rmse, accent: .blue)
                    gelMetricBox(c.t("模型", "Method"), str(m8.gelResult, "calibration_method"), accent: .purple)
                    Spacer()
                    Button(c.t("导出 CSV…", "Export CSV…")) {
                        do { try c.saveTextToDisk(str(m8.gelResult, "csv_report"), suggested: "openmollab-gel-sizing.csv") }
                        catch { c.status = error.localizedDescription }
                    }
                    Button(c.t("导出 JSON…", "Export JSON…")) {
                        do { try c.saveTextToDisk(pretty(m8.gelResult), suggested: "openmollab-gel-sizing.json") }
                        catch { c.status = error.localizedDescription }
                    }
                }

                if !warnings.isEmpty {
                    Text(warnings.joined(separator: " · "))
                        .font(.subheadline.bold()).foregroundStyle(.orange)
                        .padding(5).frame(maxWidth: .infinity, alignment: .leading)
                        .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                }
                if !expList.isEmpty {
                    Text(c.t("预期条带 (\(str(expObj, "source"))): ", "Expected (\(str(expObj, "source"))): ")
                         + expList.map(String.init).joined(separator: ", ") + " bp")
                        .font(.subheadline).foregroundStyle(.secondary)
                }

                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(c.t("样本条带测算结果（\(sized.count) 条）", "Sized Sample Bands (\(sized.count))")).font(.callout.bold())
                        ForEach(Array(sized.enumerated()), id: \.offset) { _, row in
                            let est = (row["estimated_bp"] as? Double).map { String(format: "%.1f bp", $0) } ?? "—"
                            let extrap = (row["extrapolated"] as? Bool) == true
                            let expBp = row["nearest_expected_bp"] as? Int
                            let dPct = row["delta_percent"] as? Double
                            let ok = row["within_tolerance"] as? Bool
                            HStack(spacing: 6) {
                                Text("\(str(row, "lane")) · \(str(row, "label"))").font(.callout.bold())
                                Spacer()
                                Text(est).font(.system(.callout, design: .monospaced).bold()).foregroundStyle(.green)
                                if extrap {
                                    Text(c.t("外推", "EXTRAP")).font(.subheadline.bold()).foregroundStyle(.orange)
                                }
                                if let expBp, let dPct {
                                    Text(String(format: "vs %d bp (%+.1f%%)", expBp, dPct))
                                        .font(.system(.subheadline, design: .monospaced))
                                        .foregroundStyle(ok == true ? .green : .orange)
                                }
                            }
                            .padding(5).background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 5))
                        }

                        DisclosureGroup(c.t("Marker 校准残差（\(residuals.count) 点）", "Marker Calibration Residuals (\(residuals.count))")) {
                            VStack(alignment: .leading, spacing: 2) {
                                ForEach(Array(residuals.enumerated()), id: \.offset) { _, r in
                                    let fitBp = (r["linear_fit_bp"] as? Double).map { String(format: "%.0f", $0) } ?? "—"
                                    let pct = (r["residual_percent"] as? Double).map { String(format: "%+.1f%%", $0) } ?? "—"
                                    Text("#\(num(r, "index"))  \(num(r, "standard_bp")) bp  (y=\(String(format: "%.1f", r["y"] as? Double ?? 0)))  fit=\(fitBp) bp  Δ=\(pct)")
                                        .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                }
                            }
                        }.font(.callout)
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(8)
                }.frame(maxWidth: .infinity, maxHeight: .infinity).background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

                RawJSONDisclosure(c: c, rawText: pretty(m8.gelResult))
            }
        }
    }

    private func relaxPinLabelYs(_ rawYs: [CGFloat], minY: CGFloat, maxY: CGFloat, minGap: CGFloat) -> [CGFloat] {
        GelLabelLayout.relaxVerticalCG(rawYs, minY: minY, maxY: maxY, minGap: minGap)
    }

    /// Relax sample pin labels only within horizontally overlapping lane/pill clusters so unrelated lanes keep exact Y.
    private func relaxClusteredSampleYs(idealYs: [CGFloat], xSpans: [(CGFloat, CGFloat)], minY: CGFloat, maxY: CGFloat, minGap: CGFloat) -> [CGFloat] {
        let n = idealYs.count
        guard n > 1 else { return idealYs.map { min(max($0, minY), maxY) } }
        var visited = Array(repeating: false, count: n)
        var result = idealYs.map { min(max($0, minY), maxY) }
        for i in 0..<n where !visited[i] {
            var component: [Int] = []
            var stack = [i]
            visited[i] = true
            while let cur = stack.popLast() {
                component.append(cur)
                let (l1, r1) = xSpans[cur]
                for j in 0..<n where !visited[j] {
                    let (l2, r2) = xSpans[j]
                    if l1 <= r2 && l2 <= r1 {
                        visited[j] = true
                        stack.append(j)
                    }
                }
            }
            let localYs = GelLabelLayout.relaxVerticalCG(component.map { idealYs[$0] }, minY: minY, maxY: maxY, minGap: minGap)
            for (pos, idx) in component.enumerated() {
                result[idx] = localYs[pos]
            }
        }
        return result
    }

    private func gelMetricBox(_ title: String, _ val: String, accent: Color) -> some View {
        VStack(alignment: .center, spacing: 3) {
            Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary).lineLimit(1)
            Text(val).font(.system(size: 15, weight: .bold, design: .monospaced)).foregroundStyle(accent).lineLimit(1).minimumScaleFactor(0.82).truncationMode(.tail)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .frame(minWidth: 114, minHeight: 62, maxHeight: 62, alignment: .center)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 7))
        .help("\(title): \(val)")
    }

    private func openGelPhoto() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.png, .jpeg, .tiff, .heic, .image]
        panel.message = c.t("选择本地电泳凝胶照片（仅在本地内存显示，不会上传）", "Choose a local gel photo (kept strictly in local memory, never uploaded)")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            try m8.loadLocalGelImage(from: url)
            c.status = c.t("已载入本地凝胶照片：\(url.lastPathComponent)", "Loaded local gel photo: \(url.lastPathComponent)")
        } catch {
            c.status = error.localizedDescription
        }
    }

    private func handleGelTap(xNorm: Double, yNorm: Double) {
        if m8.gelClickMode == "well" {
            m8.gelWellYNorm = yNorm
            c.status = c.t("已更新加样孔基线 y₀", "Updated well baseline y₀")
            return
        }
        if m8.gelClickMode == "marker" {
            guard let bp = Int(m8.gelNextMarkerBp.trimmingCharacters(in: .whitespaces)), bp >= 10 else {
                c.status = c.t("请输入有效的 Marker bp 整数。", "Enter a valid integer Marker size in bp.")
                return
            }
            m8.gelMarkers.append(GelMarkerPin(xNorm: xNorm, yNorm: yNorm, sizeBp: bp))
            m8.syncNextMarkerBp()
            return
        }
        let lane = m8.gelNextSampleLane.trimmingCharacters(in: .whitespaces).isEmpty ? "Lane 2" : m8.gelNextSampleLane
        let label = m8.gelNextSampleLabel.trimmingCharacters(in: .whitespaces).isEmpty ? "Band \(m8.gelSamples.count + 1)" : m8.gelNextSampleLabel
        m8.gelSamples.append(GelSamplePin(xNorm: xNorm, yNorm: yNorm, lane: lane, label: label))
        m8.gelNextSampleLabel = "Band \(m8.gelSamples.count + 1)"
        if m8.gelMarkers.count >= 3 && c.ready {
            m8.gelSizeTask?.cancel()
            m8.gelSizeTask = Task {
                do { try await runGelSize() }
                catch is CancellationError { return }
                catch { c.status = error.localizedDescription }
            }
        }
    }

    private func runGelSize() async throws {
        guard m8.gelMarkers.count >= 3 else {
            throw AppError(text: c.t("请至少标注 3 条 Marker 条带。", "Please annotate at least 3 Marker bands."))
        }
        let h = max(100.0, m8.gelPixelHeight)
        let markersPayload: [Object] = m8.gelMarkers.map {
            ["y": (($0.yNorm * h) * 100.0).rounded() / 100.0, "size_bp": $0.sizeBp]
        }
        let samplesPayload: [Object] = m8.gelSamples.map {
            ["lane": $0.lane, "label": $0.label, "y": (($0.yNorm * h) * 100.0).rounded() / 100.0]
        }
        var body: Object = [
            "well_y": ((m8.gelWellYNorm * h) * 100.0).rounded() / 100.0,
            "markers": markersPayload,
            "samples": samplesPayload,
            "calibration_method": m8.gelMethod,
            "tolerance_percent": max(1.0, min(50.0, Double(m8.gelTolerancePct) ?? 10.0)),
        ]
        if m8.gelLadderPreset != "custom" { body["ladder_preset"] = m8.gelLadderPreset }

        if m8.gelExpectedMode == "manual" {
            let parsed = m8.gelExpectedManual.split(separator: ",").compactMap { Int($0.trimmingCharacters(in: .whitespaces)) }.filter { $0 > 0 }
            if !parsed.isEmpty { body["expected_bands_bp"] = parsed }
        } else if m8.gelExpectedMode == "digest" && !c.sid.isEmpty {
            let enzs = m8.gelExpectedEnzymes.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            if !enzs.isEmpty {
                body["expected_digest"] = [
                    "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"), "enzymes": enzs,
                ]
            }
        } else if m8.gelExpectedMode == "pcr" && !c.sid.isEmpty {
            let f = m8.gelExpectedFwd.trimmingCharacters(in: .whitespacesAndNewlines)
            let r = m8.gelExpectedRev.trimmingCharacters(in: .whitespacesAndNewlines)
            if f.count >= 10 && r.count >= 10 {
                body["expected_pcr"] = [
                    "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
                    "forward": f, "reverse": r,
                ]
            }
        }

        m8.gelResult = try await c.api("/tools/gel/size", "POST", body)
    }
}

// MARK: - 2. Daily Lab Bench Toolkit View (5 High-Frequency Calculators)

@MainActor struct LabBenchToolkitView: View {
    @ObservedObject var c: Client
    @ObservedObject var m8: M8ToolsState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollablePillTabBar(items: BenchSubTool.allCases, selection: $m8.benchTool) { $0.title(c.lang) }

            Group {
                switch m8.benchTool {
                case .solution: solutionPane
                case .nanodrop: nanodropPane
                case .culture: culturePane
                case .centrifuge: centrifugePane
                case .buffers: buffersPane
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .clipped()
        }
        .frame(minWidth: 0, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private var solutionPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollableStringTabBar(options: [
                ("mass_prep", c.t("称量配液 (m = C·V·MW)", "Mass Prep (m = C·V·MW)")),
                ("c1v1", c.t("稀释公式 (C₁V₁ = C₂V₂)", "Dilution (C₁V₁ = C₂V₂)")),
                ("serial_dilution", c.t("多步梯度稀释", "Serial Dilution")),
            ], selection: $m8.solMode)

            if m8.solMode == "mass_prep" {
                HStack {
                    Text("MW (g/mol)"); TextField("121.14", text: $m8.solMW).frame(width: 72)
                    Text(c.t("目标浓度", "Conc")); TextField("50", text: $m8.solTargetConc).frame(width: 60)
                    Picker("", selection: $m8.solTargetConcUnit) {
                        ForEach(["M", "mM", "uM", "nM"], id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().frame(width: 78)
                    Text(c.t("体积", "Vol")); TextField("500", text: $m8.solTargetVol).frame(width: 60)
                    Picker("", selection: $m8.solTargetVolUnit) {
                        ForEach(["L", "mL", "uL"], id: \.self) { Text($0).tag($0) }
                    }.labelsHidden().frame(width: 78)
                    Spacer()
                    Button(c.t("计算称量质量", "Compute Mass")) { c.work(c.t("溶液称量计算", "Solution mass")) { try await runSolution() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
            } else if m8.solMode == "c1v1" {
                HStack {
                    Text("C₁"); TextField("1", text: $m8.solC1).frame(width: 55)
                    Picker("", selection: $m8.solC1Unit) { ForEach(["M", "mM", "uM", "nM"], id: \.self) { Text($0).tag($0) } }.labelsHidden().frame(width: 78)
                    Text("→ C₂"); TextField("50", text: $m8.solC2).frame(width: 55)
                    Picker("", selection: $m8.solC2Unit) { ForEach(["M", "mM", "uM", "nM"], id: \.self) { Text($0).tag($0) } }.labelsHidden().frame(width: 78)
                    Text("V₂"); TextField("100", text: $m8.solV2).frame(width: 55)
                    Picker("", selection: $m8.solV2Unit) { ForEach(["L", "mL", "uL"], id: \.self) { Text($0).tag($0) } }.labelsHidden().frame(width: 78)
                    Spacer()
                    Button(c.t("计算稀释体积", "Compute C₁V₁")) { c.work(c.t("C1V1 稀释计算", "C1V1 dilution")) { try await runSolution() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
            } else {
                HStack {
                    Text(c.t("起始浓度", "Start")); TextField("1000", text: $m8.solSerialStart).frame(width: 65)
                    TextField("ng/uL", text: $m8.solSerialUnit).frame(width: 60)
                    Text(c.t("每步倍数", "Factor")); TextField("10", text: $m8.solSerialFactor).frame(width: 45)
                    Text(c.t("管数", "Steps")); TextField("6", text: $m8.solSerialSteps).frame(width: 38)
                    Text(c.t("终留体积 µL", "Final µL")); TextField("100", text: $m8.solSerialFinalUl).frame(width: 55)
                    Spacer()
                    Button(c.t("生成梯度表", "Compute Serial")) { c.work(c.t("梯度稀释计算", "Serial dilution")) { try await runSolution() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    if !m8.solResult.isEmpty {
                        let mode = str(m8.solResult, "mode")
                        if mode == "mass_prep" {
                            HStack(spacing: 12) {
                                benchMetric(c.t("称量质量 (g)", "Mass (g)"), String(format: "%.5f g", m8.solResult["mass_g"] as? Double ?? 0), .blue)
                                benchMetric(c.t("称量质量 (mg)", "Mass (mg)"), String(format: "%.3f mg", m8.solResult["mass_mg"] as? Double ?? 0), .green)
                                benchMetric(c.t("摩尔量 (mol)", "Moles"), String(format: "%.4e", m8.solResult["moles"] as? Double ?? 0), .purple)
                            }
                            Text(str(m8.solResult, "instruction")).font(.callout).textSelection(.enabled)
                        } else if mode == "c1v1" {
                            HStack(spacing: 12) {
                                benchMetric(c.t("母液体积 V₁", "Stock V₁"), String(format: "%.2f µL (%.4f mL)", m8.solResult["stock_volume_ul"] as? Double ?? 0, m8.solResult["stock_volume_ml"] as? Double ?? 0), .blue)
                                benchMetric(c.t("稀释液体积", "Diluent"), String(format: "%.2f µL (%.4f mL)", m8.solResult["diluent_volume_ul"] as? Double ?? 0, m8.solResult["diluent_volume_ml"] as? Double ?? 0), .green)
                                benchMetric(c.t("稀释倍数", "Fold"), String(format: "%.2f×", m8.solResult["dilution_factor"] as? Double ?? 0), .orange)
                            }
                        } else if let series = m8.solResult["series"] as? [Object] {
                            Text(c.t(
                                "Tube 1 初始配制 \(String(format: "%.2f", m8.solResult["tube1_initial_volume_ul"] as? Double ?? 0)) µL；后续每管先加 \(String(format: "%.2f", m8.solResult["diluent_per_tube_ul"] as? Double ?? 0)) µL 稀释液，再从上一管移取 \(String(format: "%.2f", m8.solResult["transfer_volume_ul"] as? Double ?? 0)) µL 混匀。",
                                "Start Tube 1 with \(String(format: "%.2f", m8.solResult["tube1_initial_volume_ul"] as? Double ?? 0)) µL; add \(String(format: "%.2f", m8.solResult["diluent_per_tube_ul"] as? Double ?? 0)) µL diluent to subsequent tubes and transfer \(String(format: "%.2f", m8.solResult["transfer_volume_ul"] as? Double ?? 0)) µL serially."
                            )).font(.callout.bold())
                            ForEach(Array(series.enumerated()), id: \.offset) { _, row in
                                Text("\(str(row, "tube")) · \(String(format: "%.4g", row["concentration"] as? Double ?? 0)) \(str(row, "unit")) (\(String(format: "%.4g", row["fold_from_start"] as? Double ?? 1))×) · transfer \(String(format: "%.2f", row["transfer_from_prev_ul"] as? Double ?? 0)) µL + diluent \(String(format: "%.2f", row["diluent_ul"] as? Double ?? 0)) µL → remain \(String(format: "%.2f", row["remaining_volume_ul"] as? Double ?? 0)) µL")
                                    .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                            }
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "scalemass",
                            title: c.t("尚未执行溶液配液 / 稀释计算", "No Solution Calculation Yet"),
                            message: c.t("设置参数后点击上方按钮，查看称量质量、母液稀释或梯度移液步骤表。",
                                         "Configure parameters and click Compute to calculate reagent mass, C₁V₁ dilution, or serial transfer steps.")
                        )
                    }
                }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m8.solResult.isEmpty {
                rawJSONDisclosure(m8.solResult)
            }
        }
    }

    private var nanodropPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Picker(c.t("分子类型", "Analyte"), selection: $m8.ndAnalyte) {
                    Text("dsDNA (50)").tag("dsDNA")
                    Text("ssDNA (33)").tag("ssDNA")
                    Text("RNA (40)").tag("RNA")
                    Text("ssOligo (33)").tag("ssOligo")
                    Text(c.t("蛋白 A280", "Protein A280")).tag("protein_a280")
                }.frame(width: 192)
                Text("A260"); TextField("2.0", text: $m8.ndA260).frame(width: 48)
                Text("A280"); TextField("1.08", text: $m8.ndA280).frame(width: 48)
                Text("A230"); TextField("0.95", text: $m8.ndA230).frame(width: 48)
                Text(c.t("或 ng/µL", "or ng/µL")); TextField("", text: $m8.ndConcNgUl).frame(width: 58)
                Spacer()
                Button(c.t("计算定量与拷贝数", "Compute NanoDrop")) { c.work(c.t("NanoDrop 定量计算", "NanoDrop calc")) { try await runNanoDrop() } }
                    .buttonStyle(.borderedProminent).disabled(c.busy)
            }
            HStack {
                if m8.ndAnalyte == "protein_a280" {
                    Text("ε (M⁻¹cm⁻¹)"); TextField("55000", text: $m8.ndProtEps).frame(width: 72)
                    Text("MW (kDa)"); TextField("45.0", text: $m8.ndProtMwKda).frame(width: 60)
                } else {
                    Text(c.t("长度 (bp/nt)", "Length (bp/nt)")); TextField("3000", text: $m8.ndLenBp).frame(width: 68)
                }
                Text(c.t("光程 mm", "Path mm")); TextField("10", text: $m8.ndPathMm).frame(width: 42)
                Text(c.t("稀释倍数", "Dilution")); TextField("1", text: $m8.ndDilFactor).frame(width: 42)
                Spacer()
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    if !m8.ndResult.isEmpty {
                        let warns = m8.ndResult["warnings"] as? [String] ?? []
                        HStack(spacing: 10) {
                            benchMetric(c.t("浓度", "Concentration"),
                                        m8.ndAnalyte == "protein_a280"
                                        ? String(format: "%.3f mg/mL", m8.ndResult["concentration_mg_ml"] as? Double ?? 0)
                                        : String(format: "%.2f ng/µL", m8.ndResult["concentration_ng_ul"] as? Double ?? 0), .blue)
                            if let r280 = m8.ndResult["a260_a280"] as? Double {
                                benchMetric("A260/A280", String(format: "%.2f", r280), warns.isEmpty ? .green : .orange)
                            }
                            if let r230 = m8.ndResult["a260_a230"] as? Double {
                                benchMetric("A260/A230", String(format: "%.2f", r230), r230 >= 1.8 ? .green : .orange)
                            }
                            if let nm = m8.ndResult["molarity_nm"] as? Double {
                                benchMetric(c.t("摩尔浓度", "Molarity"), String(format: "%.2f nM", nm), .purple)
                            } else if let um = m8.ndResult["molarity_um"] as? Double {
                                benchMetric(c.t("摩尔浓度", "Molarity"), String(format: "%.2f µM", um), .purple)
                            }
                            if let copies = m8.ndResult["copies_per_ul"] as? Double {
                                benchMetric(c.t("拷贝数 / µL", "Copies / µL"), String(format: "%.3e", copies), .teal)
                            }
                        }
                        if !warns.isEmpty {
                            Text(c.t("纯度提示：", "Purity warnings: ") + warns.joined(separator: " · "))
                                .font(.callout.bold()).foregroundStyle(.orange)
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "drop.halffull",
                            title: c.t("尚未执行 NanoDrop 定量换算", "No NanoDrop Calculation Yet"),
                            message: c.t("输入 NanoDrop A260/A280/A230 或浓度后点击计算，查看纯度警告、摩尔浓度与拷贝数/µL。",
                                         "Enter NanoDrop A260/A280/A230 or concentration and click Compute for purity warnings, molarity, and copies/µL.")
                        )
                    }
                }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m8.ndResult.isEmpty {
                rawJSONDisclosure(m8.ndResult)
            }
        }
    }

    private var culturePane: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollableStringTabBar(options: [
                ("od600_dilution", c.t("菌液 OD₆₀₀ 稀释与细胞数估算", "OD₆₀₀ Dilution & Cell Estimate")),
                ("transformation_efficiency", c.t("质粒转化效率 (CFU/µg DNA)", "Transformation Efficiency (CFU/µg)")),
            ], selection: $m8.culMode)

            if m8.culMode == "od600_dilution" {
                HStack {
                    Text(c.t("当前 OD₆₀₀", "Current OD")); TextField("2.0", text: $m8.culCurOD).frame(width: 55)
                    Text(c.t("目标 OD₆₀₀", "Target OD")); TextField("0.1", text: $m8.culTargetOD).frame(width: 55)
                    Text(c.t("终体积 mL", "Final mL")); TextField("50", text: $m8.culFinalMl).frame(width: 55)
                    Spacer()
                    Button(c.t("计算稀释方案", "Compute Dilution")) { c.work(c.t("菌液 OD600 稀释", "OD600 dilution")) { try await runCulture() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
            } else {
                HStack {
                    Text(c.t("菌落数", "Colonies")); TextField("200", text: $m8.culColonies).frame(width: 58)
                    Text("DNA ng"); TextField("0.1", text: $m8.culDnaNg).frame(width: 50)
                    Text(c.t("复苏 µL", "Recov µL")); TextField("1000", text: $m8.culRecoveryUl).frame(width: 55)
                    Text(c.t("涂板 µL", "Plate µL")); TextField("100", text: $m8.culPlatedUl).frame(width: 50)
                    Text(c.t("稀释倍数", "Dil")); TextField("1", text: $m8.culDilFactor).frame(width: 44)
                    Spacer()
                    Button(c.t("计算转化效率", "Compute Efficiency")) { c.work(c.t("转化效率计算", "Transformation efficiency")) { try await runCulture() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    if !m8.culResult.isEmpty {
                        if str(m8.culResult, "mode") == "od600_dilution" {
                            HStack(spacing: 10) {
                                benchMetric(c.t("取菌液", "Culture Vol"), String(format: "%.2f mL (%.0f µL)", m8.culResult["culture_volume_ml"] as? Double ?? 0, m8.culResult["culture_volume_ul"] as? Double ?? 0), .blue)
                                benchMetric(c.t("补加新鲜培养基", "Fresh Media"), String(format: "%.2f mL", m8.culResult["fresh_media_ml"] as? Double ?? 0), .green)
                                benchMetric(c.t("估算细胞/mL", "Est. Cells/mL"), String(format: "%.2e", m8.culResult["estimated_cells_per_ml"] as? Double ?? 0), .purple)
                            }
                        } else {
                            HStack(spacing: 10) {
                                benchMetric(c.t("转化效率", "Efficiency"), String(format: "%.2e CFU/µg", m8.culResult["efficiency_cfu_per_ug"] as? Double ?? 0), .green)
                                benchMetric(c.t("感受态等级", "Competence"), str(m8.culResult, "competence_tier"), .blue)
                                benchMetric(c.t("涂板 DNA (µg)", "Plated DNA"), String(format: "%.2e µg", m8.culResult["dna_plated_ug"] as? Double ?? 0), .purple)
                            }
                        }
                    } else {
                        ReadableEmptyState(
                            icon: "allergens",
                            title: c.t("尚未执行菌液 / 转化效率计算", "No Culture / Transformation Calculation Yet"),
                            message: c.t("设置菌液 OD₆₀₀ 或涂板菌落参数后点击计算，查看稀释方案或转化效率（CFU/µg DNA）。",
                                         "Enter OD₆₀₀ or colony counts and click Compute for dilution volumes or transformation efficiency (CFU/µg DNA).")
                        )
                    }
                }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m8.culResult.isEmpty {
                rawJSONDisclosure(m8.culResult)
            }
        }
    }

    private var centrifugePane: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker("", selection: $m8.cfgDirection) {
                        Text("RPM → RCF (×g)").tag("rpm_to_rcf")
                        Text("RCF (×g) → RPM").tag("rcf_to_rpm")
                    }.labelsHidden().pickerStyle(.segmented).fixedSize()
                    Spacer()
                    Button(c.t("换算", "Convert")) { c.work(c.t("离心机 RPM/RCF 换算", "Centrifuge convert")) { try await runCentrifuge() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
                HStack(spacing: 8) {
                    Text(c.t("转子半径 r (cm)", "Radius (cm)")).font(.callout); TextField("8.4", text: $m8.cfgRadiusCm).frame(width: 55)
                    Menu(c.t("常用转子", "Rotors")) {
                        Button(c.t("台式微量离心机 (8.4 cm)", "Microcentrifuge 24×1.5mL (8.4 cm)")) { m8.cfgRadiusCm = "8.4" }
                        Button(c.t("96孔微板转子 (12.5 cm)", "Microplate Rotor (12.5 cm)")) { m8.cfgRadiusCm = "12.5" }
                        Button(c.t("50 mL 水平转子 (16.0 cm)", "50 mL Swinging Bucket (16.0 cm)")) { m8.cfgRadiusCm = "16.0" }
                    }.fixedSize(horizontal: true, vertical: false)
                    if m8.cfgDirection == "rpm_to_rcf" {
                        Text("RPM").font(.callout); TextField("13000", text: $m8.cfgRPM).frame(width: 72)
                    } else {
                        Text("RCF (g)").font(.callout); TextField("15871", text: $m8.cfgRCF).frame(width: 72)
                    }
                    Spacer(minLength: 0)
                }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    if !m8.cfgResult.isEmpty {
                        HStack(spacing: 12) {
                            benchMetric("RPM", String(format: "%.1f RPM", m8.cfgResult["rpm"] as? Double ?? 0), .blue)
                            benchMetric("RCF (×g)", String(format: "%.1f × g", m8.cfgResult["rcf_g"] as? Double ?? 0), .green)
                            benchMetric(c.t("半径", "Radius"), String(format: "%.1f cm", m8.cfgResult["radius_cm"] as? Double ?? 0), .purple)
                        }
                        Text(str(m8.cfgResult, "formula")).font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
                    } else {
                        ReadableEmptyState(
                            icon: "arrow.triangle.2.circlepath.circle",
                            title: c.t("尚未执行离心机 RPM / RCF 换算", "No Centrifuge Conversion Yet"),
                            message: c.t("选择转子半径并输入 RPM 或 RCF 后点击换算。",
                                         "Choose rotor radius and enter RPM or RCF, then click Convert.")
                        )
                    }
                }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m8.cfgResult.isEmpty {
                rawJSONDisclosure(m8.cfgResult)
            }
        }
    }

    private var buffersPane: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Picker(c.t("缓冲液/培养基", "Buffer / Media"), selection: $m8.bufID) {
                    ForEach(M8ToolsState.standardBuffers, id: \.id) { b in
                        Text(c.t(b.zh, b.en)).tag(b.id)
                    }
                }.frame(width: 280)
                Text(c.t("配制体积 (mL)", "Target Vol (mL)"))
                TextField("500", text: $m8.bufTargetMl).frame(width: 70)
                Button("250 mL") { m8.bufTargetMl = "250" }
                Button("500 mL") { m8.bufTargetMl = "500" }
                Button("1000 mL") { m8.bufTargetMl = "1000" }
                Spacer()
                Button(c.t("按体积缩放配方", "Scale Recipe")) { c.work(c.t("缓冲液配方缩放", "Scale buffer")) { try await runBufferScale() } }
                    .buttonStyle(.borderedProminent).disabled(c.busy)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 6) {
                    if !m8.bufResult.isEmpty {
                        let comps = m8.bufResult["components"] as? [Object] ?? []
                        HStack {
                            Text("\(str(m8.bufResult, "name")) · \(String(format: "%.0f mL", m8.bufResult["target_volume_ml"] as? Double ?? 0)) (pH \(String(format: "%.1f", m8.bufResult["target_ph"] as? Double ?? 7.0)))")
                                .font(.headline)
                            Spacer()
                            Button(c.t("复制配方", "Copy Recipe")) {
                                let lines = comps.map { "- \(str($0, "reagent")): \($0["display_amount"] ?? "") \(str($0, "display_unit"))" }
                                let text = "\(str(m8.bufResult, "name")) (\(m8.bufResult["target_volume_ml"] ?? "") mL)\n" + lines.joined(separator: "\n") + "\n" + str(m8.bufResult, "notes")
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(text, forType: .string)
                                c.status = c.t("已复制配方到剪贴板", "Copied buffer recipe to clipboard")
                            }
                        }
                        ForEach(Array(comps.enumerated()), id: \.offset) { _, comp in
                            HStack {
                                Text(str(comp, "reagent")).font(.body)
                                Spacer()
                                Text("\(String(format: "%g", comp["display_amount"] as? Double ?? 0)) \(str(comp, "display_unit"))")
                                    .font(.system(.body, design: .monospaced).bold()).foregroundStyle(.blue)
                            }.padding(5).background(.background.opacity(0.55), in: RoundedRectangle(cornerRadius: 5))
                        }
                        Text(str(m8.bufResult, "notes")).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                    } else {
                        ReadableEmptyState(
                            icon: "flask.fill",
                            title: c.t("尚未生成缓冲液配制清单", "No Buffer Recipe Scaled Yet"),
                            message: c.t("选择常用标准缓冲液与配制体积后点击“按体积缩放配方”，支持一键复制称量清单。",
                                         "Select a standard buffer/media and target volume, then click Scale Recipe.")
                        )
                    }
                }.padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !m8.bufResult.isEmpty {
                rawJSONDisclosure(m8.bufResult)
            }
        }
    }

    private func benchMetric(_ title: String, _ value: String, _ accent: Color) -> some View {
        VStack(alignment: .center, spacing: 3) {
            Text(title).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary).lineLimit(1)
            Text(value).font(.system(size: 15, weight: .bold, design: .monospaced)).foregroundStyle(accent).lineLimit(1).minimumScaleFactor(0.82).truncationMode(.tail).textSelection(.enabled)
        }
        .padding(.horizontal, 12).padding(.vertical, 7)
        .frame(minWidth: 116, minHeight: 62, maxHeight: 62, alignment: .center)
        .background(.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 7))
        .help("\(title): \(value)")
    }

    private func rawJSONDisclosure(_ obj: Object) -> some View {
        RawJSONDisclosure(c: c, rawText: pretty(obj))
    }

    private func runSolution() async throws {
        var body: Object = ["mode": m8.solMode]
        if m8.solMode == "mass_prep" {
            body["molecular_weight_g_mol"] = Double(m8.solMW) ?? 121.14
            body["target_conc"] = Double(m8.solTargetConc) ?? 50.0
            body["target_conc_unit"] = m8.solTargetConcUnit
            body["target_volume"] = Double(m8.solTargetVol) ?? 500.0
            body["target_volume_unit"] = m8.solTargetVolUnit
        } else if m8.solMode == "c1v1" {
            body["stock_conc"] = Double(m8.solC1) ?? 1.0
            body["stock_conc_unit"] = m8.solC1Unit
            body["target_conc"] = Double(m8.solC2) ?? 50.0
            body["target_conc_unit"] = m8.solC2Unit
            body["target_volume"] = Double(m8.solV2) ?? 100.0
            body["target_volume_unit"] = m8.solV2Unit
        } else {
            body["start_conc"] = Double(m8.solSerialStart) ?? 1000.0
            body["start_conc_unit"] = m8.solSerialUnit.isEmpty ? "ng/uL" : m8.solSerialUnit
            body["dilution_factor"] = max(1.01, Double(m8.solSerialFactor) ?? 10.0)
            body["steps"] = max(2, min(24, Int(m8.solSerialSteps) ?? 6))
            body["final_volume_ul"] = max(1.0, Double(m8.solSerialFinalUl) ?? 100.0)
        }
        m8.solResult = try await c.api("/tools/wetlab/solution", "POST", body)
    }

    private func runNanoDrop() async throws {
        var body: Object = [
            "analyte": m8.ndAnalyte,
            "path_length_mm": max(0.05, Double(m8.ndPathMm) ?? 10.0),
            "dilution_factor": max(0.01, Double(m8.ndDilFactor) ?? 1.0),
        ]
        if let v = Double(m8.ndA260) { body["a260"] = v }
        if let v = Double(m8.ndA280) { body["a280"] = v }
        if let v = Double(m8.ndA230) { body["a230"] = v }
        if let v = Double(m8.ndConcNgUl), !m8.ndConcNgUl.trimmingCharacters(in: .whitespaces).isEmpty {
            body["concentration_ng_ul"] = v
        }
        if m8.ndAnalyte == "protein_a280" {
            if let eps = Double(m8.ndProtEps) { body["protein_extinction_m"] = eps }
            if let mw = Double(m8.ndProtMwKda) { body["protein_mw_kda"] = mw }
        } else if let bp = Int(m8.ndLenBp) {
            body["length_bp"] = bp
        }
        m8.ndResult = try await c.api("/tools/wetlab/nanodrop", "POST", body)
    }

    private func runCulture() async throws {
        var body: Object = ["mode": m8.culMode]
        if m8.culMode == "od600_dilution" {
            body["current_od"] = Double(m8.culCurOD) ?? 2.0
            body["target_od"] = Double(m8.culTargetOD) ?? 0.1
            body["final_volume_ml"] = Double(m8.culFinalMl) ?? 50.0
        } else {
            body["colonies_counted"] = Int(m8.culColonies) ?? 200
            body["dna_ng"] = Double(m8.culDnaNg) ?? 0.1
            body["recovery_volume_ul"] = Double(m8.culRecoveryUl) ?? 1000.0
            body["plated_volume_ul"] = Double(m8.culPlatedUl) ?? 100.0
            body["dilution_factor"] = max(1.0, Double(m8.culDilFactor) ?? 1.0)
        }
        m8.culResult = try await c.api("/tools/wetlab/culture", "POST", body)
    }

    private func runCentrifuge() async throws {
        var body: Object = ["radius_cm": max(1.0, Double(m8.cfgRadiusCm) ?? 8.4)]
        if m8.cfgDirection == "rpm_to_rcf" {
            body["rpm"] = max(1.0, Double(m8.cfgRPM) ?? 13000.0)
        } else {
            body["rcf_g"] = max(1.0, Double(m8.cfgRCF) ?? 15871.0)
        }
        m8.cfgResult = try await c.api("/tools/wetlab/centrifuge", "POST", body)
    }

    private func runBufferScale() async throws {
        m8.bufResult = try await c.api("/tools/wetlab/buffers/scale", "POST", [
            "buffer_id": m8.bufID,
            "target_volume_ml": max(1.0, Double(m8.bufTargetMl) ?? 500.0),
        ])
    }
}

// MARK: - 3. Local Hot Backup Manager Sheet

@MainActor struct HotBackupSheet: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var m8: M8ToolsState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("本地自动热备与轮转快照管理", "Local SQLite Hot Backups & Rotation")).font(.title2.bold())
                Spacer()
                Button(c.t("刷新", "Refresh")) { c.work(c.t("读取热备列表", "List hot backups")) { try await refreshBackups() } }
                Button(c.t("关闭", "Close")) { nav.showHotBackups = false }.keyboardShortcut(.cancelAction)
            }

            Text(c.t(
                "基于在线 sqlite3.backup() 无锁热备并校验全部 SHA-256，快照保存在工作区同级隔离目录，恢复严格写入全新目录，绝不覆盖当前活跃数据。",
                "Uses online sqlite3.backup() with full SHA-256 verification into a sibling directory; restores strictly to a new folder and never overwrites the active workspace."
            )).font(.callout).foregroundStyle(.secondary)

            if !m8.backupDir.isEmpty {
                Text(c.t("热备目录：", "Backup dir: ") + m8.backupDir)
                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
            }

            HStack {
                Text(c.t("保留最近", "Keep last")); TextField("5", text: $m8.backupKeepLast).frame(width: 42)
                Text(c.t("份 · 标签", "copies · Label")); TextField("manual", text: $m8.backupLabel).frame(width: 100)
                Spacer()
                Button(c.t("立即执行在线热备", "Run Hot Backup Now")) {
                    c.work(c.t("执行在线热备", "Run hot backup")) { try await triggerBackup() }
                }.buttonStyle(.borderedProminent).disabled(c.busy)
            }

            if !m8.backupMessage.isEmpty {
                Text(m8.backupMessage).font(.callout).foregroundStyle(.green)
            }

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    if m8.backupItems.isEmpty {
                        ReadableEmptyState(
                            icon: "externaldrive.badge.checkmark",
                            title: c.t("当前尚无热备快照", "No Hot Backups Yet"),
                            message: c.t("点击上方“立即创建热备快照”按钮，可立即创建第一份在线校验热备。",
                                         "Click Run Hot Backup Now above to create your first verified SQLite hot backup snapshot."),
                            minHeight: 110
                        )
                    }
                    ForEach(Array(m8.backupItems.enumerated()), id: \.offset) { _, row in
                        let path = str(row, "path")
                        let selected = m8.backupSelectedPath == path
                        let bytes = num(row, "total_bytes")
                        let kb = String(format: "%.1f KB", Double(bytes) / 1024.0)
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(str(row, "name")).font(.system(.callout, design: .monospaced).bold())
                                Text("\(str(row, "created_at")) · \(num(row, "files")) files · \(kb) · db:\(String(str(row, "db_sha256").prefix(12)))")
                                    .font(.subheadline).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button(c.t("恢复到新目录…", "Restore to New Folder…")) {
                                c.work(c.t("从热备恢复到新目录", "Restore hot backup")) {
                                    try await c.restoreHotBackup(from: path)
                                    m8.backupMessage = c.t("已成功恢复到全新目录（当前工作区未修改）。", "Restored to a brand-new folder (active workspace untouched).")
                                }
                            }.disabled(c.busy)
                        }
                        .padding(8)
                        .background(selected ? Color.accentColor.opacity(0.14) : Color.secondary.opacity(0.08),
                                    in: RoundedRectangle(cornerRadius: 6))
                        .onTapGesture { m8.backupSelectedPath = path }
                    }
                }
            }.frame(height: 260).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
        .padding(16).frame(width: 680, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .onAppear {
            c.work(c.t("读取热备列表", "List hot backups")) { try await refreshBackups() }
        }
    }

    private func refreshBackups() async throws {
        let res = try await c.api("/workspace/backups")
        m8.backupDir = str(res, "backup_dir")
        m8.backupItems = res["items"] as? [Object] ?? []
        m8.backupIntervalMin = num(res, "auto_backup_interval_min")
    }

    private func triggerBackup() async throws {
        let keep = max(1, min(50, Int(m8.backupKeepLast) ?? 5))
        let label = m8.backupLabel.trimmingCharacters(in: .whitespaces).isEmpty ? "manual" : m8.backupLabel.trimmingCharacters(in: .whitespaces)
        let res = try await c.api("/workspace/backups/run", "POST", ["keep_last": keep, "label": label])
        m8.backupMessage = c.t(
            "热备完成：\(str(res, "backup_name"))（保留 \(num(res, "kept_count")) 份，轮转清理 \(num(res, "pruned_count")) 份）",
            "Hot backup complete: \(str(res, "backup_name")) (kept \(num(res, "kept_count")), pruned \(num(res, "pruned_count")))"
        )
        try await refreshBackups()
    }
}
