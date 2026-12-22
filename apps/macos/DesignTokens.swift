import AppKit
import Foundation
import SwiftUI

// MARK: - Application Appearance Preference (Follow System / Light / Dark)

enum AppAppearancePreference: String, CaseIterable, Identifiable {
    case system = "system"
    case light = "light"
    case dark = "dark"

    var id: String { rawValue }

    var nsAppearance: NSAppearance? {
        switch self {
        case .system: return nil
        case .light: return NSAppearance(named: .aqua)
        case .dark: return NSAppearance(named: .darkAqua)
        }
    }

    var preferredColorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }

    var systemImage: String {
        switch self {
        case .system: return "circle.lefthalf.filled"
        case .light: return "sun.max.fill"
        case .dark: return "moon.fill"
        }
    }

    func shortTitle(_ current: AppLang) -> String {
        switch self {
        case .system: return current == .en ? "Follow System" : "跟随系统"
        case .light: return current == .en ? "Light" : "浅色（白天）"
        case .dark: return current == .en ? "Dark" : "深色（夜间）"
        }
    }

    nonisolated static func parse(_ raw: String) -> AppAppearancePreference? {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() {
        case "system", "auto": return .system
        case "light", "day", "aqua": return .light
        case "dark", "night", "darkaqua": return .dark
        default: return nil
        }
    }
}

@MainActor final class AppAppearance: ObservableObject {
    static let shared = AppAppearance()
    nonisolated static let defaultsKey = "openmollab.appearance"

    @Published var preference: AppAppearancePreference
    @Published private(set) var systemIsDark: Bool

    var onChange: ((AppAppearancePreference) -> Void)?
    private var themeObserver: NSObjectProtocol?

    var nsAppearance: NSAppearance? { preference.nsAppearance }
    var preferredColorScheme: ColorScheme? { preference.preferredColorScheme }

    /// Reads the macOS system appearance preference independently of any in-app NSApp.appearance override.
    nonisolated static func detectSystemIsDark() -> Bool {
        UserDefaults.standard.string(forKey: "AppleInterfaceStyle")?
            .caseInsensitiveCompare("dark") == .orderedSame
    }

    nonisolated static func resolveInitialPreference() -> AppAppearancePreference {
        if let argIdx = CommandLine.arguments.firstIndex(of: "--appearance"),
           argIdx + 1 < CommandLine.arguments.count,
           let parsed = AppAppearancePreference.parse(CommandLine.arguments[argIdx + 1]) {
            return parsed
        }
        if let env = ProcessInfo.processInfo.environment["OPENMOLLAB_APPEARANCE"],
           let parsed = AppAppearancePreference.parse(env) {
            return parsed
        }
        if let saved = UserDefaults.standard.string(forKey: defaultsKey),
           let pref = AppAppearancePreference.parse(saved) {
            return pref
        }
        return .system
    }

    private init() {
        self.preference = Self.resolveInitialPreference()
        self.systemIsDark = Self.detectSystemIsDark()
        self.themeObserver = DistributedNotificationCenter.default().addObserver(
            forName: Notification.Name("AppleInterfaceThemeChangedNotification"),
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor [weak self] in
                guard let self else { return }
                self.systemIsDark = Self.detectSystemIsDark()
                if self.preference == .system {
                    self.apply()
                }
            }
        }
    }

    func setPreference(_ pref: AppAppearancePreference) {
        preference = pref
        UserDefaults.standard.set(pref.rawValue, forKey: Self.defaultsKey)
        apply()
        onChange?(pref)
    }

    /// Applies the active appearance cleanly across NSApp, all open windows, sheets, panels, menus, and alerts.
    /// Keeping per-window `.appearance = nil` guarantees live inheritance of `NSApp.appearance` (including
    /// instant Light/Dark/System transitions without SwiftUI `.preferredColorScheme(nil)` stale-state glitches).
    func apply() {
        guard let app = NSApp else { return }
        let target = preference.nsAppearance
        app.appearance = target
        for win in app.windows {
            if win.appearance != nil {
                win.appearance = nil
            }
            win.invalidateShadow()
            win.contentView?.needsLayout = true
            win.contentView?.needsDisplay = true
            for sheet in win.sheets {
                if sheet.appearance != nil {
                    sheet.appearance = nil
                }
                sheet.invalidateShadow()
                sheet.contentView?.needsLayout = true
                sheet.contentView?.needsDisplay = true
            }
        }
    }
}

/// Single Source of Truth for OpenMolLab's global macOS Light & Dark visual language.
/// Brand Deep Teal is strictly separated from semantic status hues (Emerald / Amber / Coral / Indigo),
/// and specialized scientific canvases (UV gel, Coomassie SDS-PAGE) retain isolated palettes.
enum DesignTokens {
    // MARK: - Dynamic Light / Dark Color Factory

    static func dynamic(light: NSColor, dark: NSColor) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let match = appearance.bestMatch(from: [.darkAqua, .aqua])
            return match == .darkAqua ? dark : light
        })
    }

    /// sRGB hex pair with optional alpha, e.g. `hex(0x007B67, 0x14B79C)`.
    static func hex(_ light: UInt32, _ dark: UInt32, lightAlpha: CGFloat = 1, darkAlpha: CGFloat = 1) -> Color {
        func rgb(_ value: UInt32, _ alpha: CGFloat) -> NSColor {
            NSColor(srgbRed: CGFloat((value >> 16) & 0xFF) / 255,
                    green: CGFloat((value >> 8) & 0xFF) / 255,
                    blue: CGFloat(value & 0xFF) / 255, alpha: alpha)
        }
        return dynamic(light: rgb(light, lightAlpha), dark: rgb(dark, darkAlpha))
    }

    // MARK: - Brand Accent (Nature / NPG green #00A087, deepened for text contrast)

    static let brandTeal = hex(0x007B67, 0x14B79C)
    /// Text and icons on tinted or plain surfaces (>= 4.5:1 on every selection tint below).
    static let brandTealInk = hex(0x006654, 0x3CCBB0)
    /// Filled buttons that carry white labels in both appearances.
    static let brandTealButtonFill = hex(0x007B67, 0x00806B)
    static let brandTealSelection = hex(0x00A087, 0x00A087, lightAlpha: 0.15, darkAlpha: 0.24)
    static let brandTealSelectionStrong = hex(0x00A087, 0x00A087, lightAlpha: 0.24, darkAlpha: 0.34)
    static let brandTealBorder = hex(0x007B67, 0x14B79C, lightAlpha: 0.38, darkAlpha: 0.48)

    // MARK: - Semantic Status Colors (Strictly Distinct from Brand Teal, WCAG AA Light & Dark)

    static let statusPass = dynamic(
        light: NSColor(srgbRed: 0.082, green: 0.502, blue: 0.239, alpha: 1.0), // #15803D (5.0:1 on white)
        dark: NSColor(srgbRed: 0.204, green: 0.827, blue: 0.600, alpha: 1.0)   // #34D399 (9.5:1 on dark)
    )

    static let statusWarn = dynamic(
        light: NSColor(srgbRed: 0.706, green: 0.325, blue: 0.035, alpha: 1.0), // #B45309 (5.0:1 on white)
        dark: NSColor(srgbRed: 0.984, green: 0.749, blue: 0.141, alpha: 1.0)   // #FBBF24 (10.5:1 on dark)
    )

    static let statusError = dynamic(
        light: NSColor(srgbRed: 0.784, green: 0.118, blue: 0.118, alpha: 1.0), // #C81E1E (5.7:1 on white)
        dark: NSColor(srgbRed: 0.973, green: 0.443, blue: 0.443, alpha: 1.0)   // #F87171 (6.4:1 on dark)
    )

    static let statusInfo = dynamic(
        light: NSColor(srgbRed: 0.263, green: 0.220, blue: 0.792, alpha: 1.0), // #4338CA (6.8:1 on white)
        dark: NSColor(srgbRed: 0.506, green: 0.549, blue: 0.973, alpha: 1.0)   // #818CF8 (6.7:1 on dark)
    )

    // MARK: - Layered Surfaces (neutral greys; colour is reserved for data and state)

    static let windowBackground = hex(0xF6F6F6, 0x1E1E1F)
    static let chromeBackground = hex(0xF0F0F0, 0x232324)
    static let sidebarBackground = hex(0xF4F4F4, 0x222223)
    static let canvasBackground = hex(0xFFFFFF, 0x1E1E1E)
    static let inspectorBackground = hex(0xF6F6F6, 0x212122)
    static let cardBackground = hex(0xFFFFFF, 0x2B2B2C)
    static let cardSubtleBackground = hex(0xF5F5F5, 0x272728)
    static let codeSurface = hex(0xF1F1F1, 0x242425)
    static let toolbarPillBackground = hex(0x000000, 0xFFFFFF, lightAlpha: 0.06, darkAlpha: 0.085)
    static let borderSubtle = hex(0x000000, 0xFFFFFF, lightAlpha: 0.13, darkAlpha: 0.12)
    static let borderHairline = hex(0x000000, 0xFFFFFF, lightAlpha: 0.09, darkAlpha: 0.08)

    static let cardShadow = dynamic(
        light: NSColor(srgbRed: 0.0, green: 0.0, blue: 0.0, alpha: 0.05),
        dark: NSColor(srgbRed: 0.0, green: 0.0, blue: 0.0, alpha: 0.22)
    )

    // MARK: - Semantic Surface & Accent Aliases

    static let accent = brandTeal
    static let accentSoft = brandTealSelection
    static let selectionHighlight = brandTealSelectionStrong

    // MARK: - Sequence Canvas Inks

    /// Amino-acid frames and the internal probe (NPG navy #3C5488).
    static let translationInk = hex(0x3C5488, 0x8FA5DC)
    /// Find-in-sequence hits; always paired with black text in the strand view.
    static let searchHit = hex(0xFFD54A, 0xFFD54A)
    static let backboneInk = Color.primary.opacity(0.30)

    // MARK: - Feature Lookup

    /// The record's own feature key decides first; the label only refines coding regions, INSDC `regulatory`
    /// annotations, and free-form features. Short symbols and multi-character motifs match whole tokens so
    /// substrings never collide (e.g. `TetR` is the tetracycline repressor protein rather than an antibiotic
    /// resistance marker and `tetramerization` is unrelated, whereas `tetA`/`tetM`/`tet(A)` are resistance genes;
    /// similarly `tetO` is the tet operator while parenthesized `tet(O)` denotes the resistance determinant).
    static func featureCategory(type rawType: String, label rawLabel: String) -> FeatureCategory {
        let t = rawType.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let l = rawLabel.lowercased()
        let words = Set(l.split { !$0.isLetter && !$0.isNumber }.map(String.init))
        func named(_ names: String...) -> Bool { !words.isDisjoint(with: names) }
        func hasPhrase(_ phrases: String...) -> Bool {
            for phrase in phrases {
                var search = l.startIndex..<l.endIndex
                while let range = l.range(of: phrase, range: search) {
                    let beforeOK = range.lowerBound == l.startIndex
                        || !(l[l.index(before: range.lowerBound)].isLetter || l[l.index(before: range.lowerBound)].isNumber)
                    let afterOK = range.upperBound == l.endIndex
                        || !(l[range.upperBound].isLetter || l[range.upperBound].isNumber)
                    if beforeOK && afterOK { return true }
                    search = range.upperBound..<l.endIndex
                }
            }
            return false
        }

        // Matches numbered markers (`KanR2`, `AmpR2`, `KanMX4`, `aadA1`) and concatenated dual markers
        // (`NeoKanR`, `KanRNeoR`, `SmSpecR`) without matching substrings inside unrelated names (`TetR`,
        // `tetramerization`, `OSMR`, `SMRT`, `resistin`, `campr`, `SPR`).
        let numberedResistanceStems: Set<String> = [
            "ampr", "kanr", "neor", "puror", "hygr", "hygror", "specr", "smr",
            "cmr", "camr", "bsr", "bsdr", "blastr", "zeor", "bler", "bleor",
            "gentr", "natr", "aprar", "ermr", "kanmx", "hphmx", "natmx", "aada",
        ]
        let resistanceRoots = [
            "amp", "kan", "neo", "puro", "hyg", "hygro", "spec", "sm", "sp",
            "cm", "cam", "bsd", "blast", "zeo", "ble", "bleo", "gent", "nat", "apra", "erm",
        ]
        func isResistanceToken(_ word: String) -> Bool {
            var stem = word[...]
            while stem.last?.isNumber == true { stem = stem.dropLast() }
            if numberedResistanceStems.contains(String(stem)) { return true }
            guard stem.count >= 5, stem.last == "r" else { return false }
            for first in resistanceRoots where stem.hasPrefix(first) {
                var rest = stem.dropFirst(first.count)
                if rest.first == "r", rest.count > 1 { rest = rest.dropFirst() }
                if rest.last == "r", resistanceRoots.contains(String(rest.dropLast())) {
                    return true
                }
            }
            return false
        }

        let resistance = words.contains(where: isResistanceToken) || named(
            "ampicillin", "carbenicillin", "bla", "lactamase",
            "kanamycin", "neomycin", "nptii", "npt2", "g418", "apha1", "apha2", "apha3",
            "chloramphenicol", "puromycin",
            "hygb", "hygromycin", "hph",
            "spectinomycin", "streptomycin",
            "blasticidin", "zeocin", "bleomycin", "phleomycin",
            "gentamicin", "gentamycin", "aacc1",
            "nourseothricin", "clonnat", "apramycin",
            "ermb", "ermc", "erythromycin",
            "teta", "tetb", "tetc", "tetd", "tete", "tetg", "teth",
            "tetk", "tetl", "tetm", "tetq", "tets", "tetw", "tetx",
            "resistance", "resistant"
        ) || hasPhrase(
            "tet(a)", "tet(b)", "tet(c)", "tet(d)", "tet(e)", "tet(g)", "tet(h)",
            "tet(k)", "tet(l)", "tet(m)", "tet(o)", "tet(q)", "tet(s)", "tet(w)", "tet(x)",
            "sh ble", "aph(3')", "aph(3)", "aac(3)"
        )

        let labelTerminator = named("terminator", "terminators", "polya", "polyadenylation")
            || hasPhrase("poly(a)")
        let labelPromoter = named("promoter", "promoters")

        // 1. Specific GenBank / INSDC / SnapGene feature keys decide first.
        if t.contains("primer") { return .primer }
        if (t.contains("terminator") && !t.contains("antiterminator")) || t == "polya_signal" || t == "polya_site" || t == "polya" {
            return .terminator
        }
        if t.contains("promoter") { return .promoter }
        if t.contains("origin") || t == "orit" { return .origin }
        if t == "mcs" || t == "polylinker" { return .mcs }
        if t == "cds" || t == "gene" || t == "orf" { return resistance ? .resistance : .cds }
        if t == "mat_peptide" || t == "sig_peptide" || t == "transit_peptide" || t == "propeptide" { return .cds }
        if t == "rbs" || t.contains("operator") || t.contains("enhancer") || t.contains("protein_bind")
            || t == "attenuator" || t == "antiterminator" || t == "insulator" || t == "silencer"
            || t == "caat_signal" || t == "gc_signal" || t == "tata_signal"
            || t == "-35_signal" || t == "-10_signal" {
            return .regulatory
        }
        // INSDC consolidates promoters, terminators, poly(A) signals, and other cis-elements under `regulatory`.
        if t.contains("regulatory") {
            if labelTerminator { return .terminator }
            if labelPromoter { return .promoter }
            return .regulatory
        }

        // 2. Free-form feature keys (e.g. `misc_feature`) are refined by label.
        if labelTerminator { return .terminator }
        if labelPromoter { return .promoter }
        if named(
            "origin", "origins", "ori", "orit", "oriv", "oric", "orip", "orif", "oris", "orie", "orir", "ori2",
            "cole1", "pmb1", "p15a", "r6k", "r6kgamma",
            "f1ori", "pucori", "sv40ori", "m13ori", "p15aori", "cole1ori"
        ) || hasPhrase("cen/ars", "2 micron", "2-micron") {
            return .origin
        }
        if named("mcs", "mcs1", "mcs2", "mcs3", "polylinker") || hasPhrase("multiple cloning") { return .mcs }
        // Bare `M13` names the phage (origin, packaging, coat genes); require an explicit primer or direction token
        // so `M13/pUC Forward`, `M13-R`, etc. match `.primer` while `M13 packaging signal` / `M13 gene III` do not.
        let m13Primer = named("m13f", "m13r", "m13fwd", "m13rev")
            || (named("m13") && named("f", "r", "fwd", "rev", "forward", "reverse"))
        if l.contains("primer") || m13Primer {
            return .primer
        }
        if resistance { return .resistance }
        if named(
            "rbs", "kozak", "enhancer", "enhancers", "operator", "operators",
            "laco", "laco1", "laco2", "laco3", "teto", "teto2", "teto7", "tre", "tre3g",
            "ires", "wpre", "insulator", "silencer", "attenuator", "riboswitch", "antiterminator"
        ) || hasPhrase("shine-dalgarno", "shine dalgarno") {
            return .regulatory
        }
        return .other
    }

    // MARK: - Spacing & Radius Ladder

    enum Spacing {
        static let sm: CGFloat = 8
        static let md: CGFloat = 12
        static let lg: CGFloat = 16
    }

    enum Radius {
        static let sm: CGFloat = 6
        static let md: CGFloat = 8
        static let lg: CGFloat = 10
    }
}

// MARK: - Sequence Feature Categories (Nature / NPG palette + SBOL-Visual-style glyphs)

/// Shape carries the category; colour only reinforces it, so the map stays readable without colour vision.
enum FeatureCategory: Int, CaseIterable, Identifiable {
    case promoter, cds, origin, resistance, mcs, primer, regulatory, terminator, other

    var id: Int { rawValue }

    func title(_ lang: AppLang) -> String {
        switch self {
        case .promoter: return lang == .en ? "Promoter" : "启动子"
        case .cds: return "CDS"
        case .origin: return lang == .en ? "Origin" : "复制起点"
        case .resistance: return lang == .en ? "Resistance" : "抗性标记"
        case .mcs: return lang == .en ? "MCS" : "多克隆位点"
        case .primer: return lang == .en ? "Primer" : "引物"
        case .regulatory: return lang == .en ? "Regulatory" : "调控元件"
        case .terminator: return lang == .en ? "Terminator" : "终止子"
        case .other: return lang == .en ? "Other" : "其他"
        }
    }

    var swatch: FeatureSwatch {
        switch self {
        case .promoter: return .init(0xF39B7F, 0xF39B7F, 0xA8492A, 0xF7B49E)
        case .cds: return .init(0x3C5488, 0x5F7FCB, 0x34497A, 0x9DB2E6)
        case .origin: return .init(0xE64B35, 0xE64B35, 0xB8321F, 0xF58A79)
        case .resistance: return .init(0x8491B4, 0x9AA6C6, 0x56638A, 0xB6C0DC)
        case .mcs: return .init(0x7E6148, 0xA1826A, 0x6B5139, 0xCDAE93)
        case .primer: return .init(0x00A087, 0x14B79C, 0x007361, 0x3CCBB0)
        case .regulatory: return .init(0x4DBBD5, 0x4DBBD5, 0x1B6F85, 0x6CCBE0)
        case .terminator: return .init(0x91D1C2, 0x91D1C2, 0x2F7565, 0xA6DDD0)
        case .other: return .uncategorized(0)
        }
    }

    var ink: Color { swatch.ink }
}

struct FeatureSwatch: Equatable {
    private let light: UInt32, dark: UInt32, inkLight: UInt32, inkDark: UInt32

    init(_ light: UInt32, _ dark: UInt32, _ inkLight: UInt32, _ inkDark: UInt32) {
        (self.light, self.dark, self.inkLight, self.inkDark) = (light, dark, inkLight, inkDark)
    }

    /// Graphic fill for arcs, arrows and glyphs.
    var color: Color { DesignTokens.hex(light, dark) }
    /// Text and thin leader lines (>= 5:1 on the canvas in both appearances).
    var ink: Color { DesignTokens.hex(inkLight, inkDark) }
    /// Print-ready hex strings for SVG export, matching the light canvas.
    var exportFill: String { String(format: "#%06x", light) }
    var exportInk: String { String(format: "#%06x", inkLight) }

    /// Features without a known category take these in turn, only to tell neighbours apart.
    /// None of them is a category colour, and any two in sequence stay distinct for colour-blind readers.
    private static let uncategorized: [FeatureSwatch] = [
        .init(0xC08A00, 0xC2912E, 0x7D5C00, 0xE0B65C),
        .init(0x7446A8, 0x9068C4, 0x65408F, 0xBFA0E4),
        .init(0x7A9A1E, 0x86A030, 0x536E17, 0xB4C96A),
        .init(0xB5306E, 0xD0588F, 0x99305F, 0xEE94BB),
    ]

    static func uncategorized(_ ordinal: Int) -> FeatureSwatch { uncategorized[ordinal % uncategorized.count] }
}

struct FeatureGlyph: View {
    let category: FeatureCategory
    let color: Color

    /// The category itself, as in the legend.
    init(category: FeatureCategory) {
        self.category = category
        color = category.swatch.color
    }

    /// One feature, in the colour it has on the map.
    init(_ feature: MapFeatureSpan) {
        category = feature.category
        color = feature.color
    }

    var body: some View {
        Canvas { ctx, size in
            let w = size.width, h = size.height
            let shading = GraphicsContext.Shading.color(color)
            let line = StrokeStyle(lineWidth: 1.8, lineCap: .round, lineJoin: .round)
            var p = Path()
            switch category {
            case .promoter:
                p.move(to: CGPoint(x: 2, y: h - 1))
                p.addLine(to: CGPoint(x: 2, y: 3.5))
                p.addLine(to: CGPoint(x: w - 2, y: 3.5))
                p.move(to: CGPoint(x: w - 5, y: 1))
                p.addLine(to: CGPoint(x: w - 1.5, y: 3.5))
                p.addLine(to: CGPoint(x: w - 5, y: 6))
                ctx.stroke(p, with: shading, style: line)
            case .cds, .resistance:
                let notch: CGFloat = category == .resistance ? 3.5 : 0
                p.move(to: CGPoint(x: 0.5, y: 2))
                p.addLine(to: CGPoint(x: w - 5, y: 2))
                p.addLine(to: CGPoint(x: w - 0.5, y: h / 2))
                p.addLine(to: CGPoint(x: w - 5, y: h - 2))
                p.addLine(to: CGPoint(x: 0.5, y: h - 2))
                p.addLine(to: CGPoint(x: 0.5 + notch, y: h / 2))
                p.closeSubpath()
                ctx.fill(p, with: shading)
            case .origin:
                ctx.fill(Path(ellipseIn: CGRect(x: w / 2 - 5, y: h / 2 - 5, width: 10, height: 10)), with: shading)
            case .mcs:
                ctx.stroke(Path(CGRect(x: 1.5, y: 2.5, width: w - 3, height: h - 5)), with: shading,
                           style: StrokeStyle(lineWidth: 1.6, dash: [2.6, 1.8]))
            case .primer:
                p.move(to: CGPoint(x: 1, y: h / 2 + 1.5))
                p.addLine(to: CGPoint(x: w - 1, y: h / 2 + 1.5))
                p.addLine(to: CGPoint(x: w - 5.5, y: h / 2 - 3))
                ctx.stroke(p, with: shading, style: line)
            case .regulatory:
                ctx.fill(Path(roundedRect: CGRect(x: w / 2 - 4.5, y: h / 2 - 4.5, width: 9, height: 9), cornerRadius: 1), with: shading)
            case .terminator:
                p.move(to: CGPoint(x: w / 2, y: h - 1))
                p.addLine(to: CGPoint(x: w / 2, y: 2.5))
                p.move(to: CGPoint(x: 2.5, y: 2.5))
                p.addLine(to: CGPoint(x: w - 2.5, y: 2.5))
                ctx.stroke(p, with: shading, style: line)
            case .other:
                ctx.stroke(Path(roundedRect: CGRect(x: 2, y: 3, width: w - 4, height: h - 6), cornerRadius: 1.5), with: shading, style: line)
            }
        }
        .frame(width: 15, height: 12)
        .accessibilityHidden(true)
    }
}

// MARK: - Reusable Design System Controls

/// Every secondary window closes from the same round glass button in its top-right corner, or with Esc.
struct SheetCloseButton: View {
    private let title: String
    private let action: () -> Void

    init(_ title: String, action: @escaping () -> Void) {
        self.title = title
        self.action = action
    }

    var body: some View {
        styled
            .keyboardShortcut(.cancelAction)
            .fixedSize()
            .accessibilityLabel(title)
            .help(title + " (Esc)")
    }

    @ViewBuilder
    private var styled: some View {
        let button = Button(action: action) {
            Image(systemName: "xmark")
                .font(.system(size: 13, weight: .semibold))
                .frame(width: 16, height: 16)
        }
        .buttonBorderShape(.circle)
        .controlSize(.large)
        if #available(macOS 26, *) {
            button.buttonStyle(.glass)
        } else {
            button.buttonStyle(.bordered)
        }
    }
}

/// The one filled action in a group.
struct TealProminentButtonStyle: PrimitiveButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button(configuration)
            .buttonStyle(.borderedProminent)
            .tint(DesignTokens.brandTealButtonFill)
    }
}

extension PrimitiveButtonStyle where Self == TealProminentButtonStyle {
    static var tealProminent: TealProminentButtonStyle { TealProminentButtonStyle() }
}

private struct TealCheckboxToggleStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Toggle(configuration)
            .toggleStyle(.checkbox)
            .tint(DesignTokens.brandTealButtonFill)
    }
}

extension View {
    /// The main window's rule, for secondary windows: teal marks primary actions, segments and checkboxes; the rest stays neutral.
    func sheetControls() -> some View {
        toggleStyle(TealCheckboxToggleStyle())
    }
}

extension View {
    func surfaceCard(cornerRadius: CGFloat = DesignTokens.Radius.md, subtle: Bool = false) -> some View {
        self
            .background(
                subtle ? DesignTokens.cardSubtleBackground : DesignTokens.cardBackground,
                in: RoundedRectangle(cornerRadius: cornerRadius)
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius)
                    .stroke(DesignTokens.borderSubtle, lineWidth: 0.75)
            )
            .shadow(color: subtle ? Color.clear : DesignTokens.cardShadow, radius: 1.5, x: 0, y: 0.5)
    }
}
