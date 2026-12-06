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

    var effectiveIsDark: Bool {
        switch preference {
        case .light: return false
        case .dark: return true
        case .system: return systemIsDark
        }
    }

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

    // MARK: - Brand Accent (Deep Teal, True sRGB)

    static let brandTeal = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.463, blue: 0.431, alpha: 1.0), // #0F766E (5.4:1 on white)
        dark: NSColor(srgbRed: 0.078, green: 0.722, blue: 0.651, alpha: 1.0)   // #14B8A6 (7.2:1 on dark)
    )

    static let brandTealStrong = dynamic(
        light: NSColor(srgbRed: 0.067, green: 0.369, blue: 0.349, alpha: 1.0), // #115E59
        dark: NSColor(srgbRed: 0.051, green: 0.502, blue: 0.463, alpha: 1.0)   // #0D8076
    )

    /// High-contrast Deep Teal foreground ink for text/icons sitting on tinted pills or subtle surfaces.
    static let brandTealInk = dynamic(
        light: NSColor(srgbRed: 0.051, green: 0.412, blue: 0.384, alpha: 1.0), // #0D6962 (6.5:1 on white)
        dark: NSColor(srgbRed: 0.176, green: 0.831, blue: 0.749, alpha: 1.0)   // #2DD4BF (11.1:1 on dark)
    )

    /// WCAG-AA filled CTA surface supporting crisp pure-white labels in both Light and Dark modes.
    static let brandTealButtonFill = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.463, blue: 0.431, alpha: 1.0), // #0F766E (5.4:1 vs white)
        dark: NSColor(srgbRed: 0.051, green: 0.502, blue: 0.463, alpha: 1.0)   // #0D8076 (4.8:1 vs white)
    )

    static let brandTealButtonPressed = dynamic(
        light: NSColor(srgbRed: 0.067, green: 0.369, blue: 0.349, alpha: 1.0), // #115E59
        dark: NSColor(srgbRed: 0.059, green: 0.420, blue: 0.388, alpha: 1.0)   // #0F6B63
    )

    static let brandTealSelection = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.13),
        dark: NSColor(srgbRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.21)
    )

    static let brandTealSelectionStrong = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.23),
        dark: NSColor(srgbRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.34)
    )

    static let brandTealBorder = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.38),
        dark: NSColor(srgbRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.48)
    )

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

    // MARK: - Layered Surfaces (First-Class Light & Dark, True sRGB)

    static let windowBackground = dynamic(
        light: NSColor(srgbRed: 0.957, green: 0.965, blue: 0.976, alpha: 1.0), // #F4F6F9
        dark: NSColor(srgbRed: 0.114, green: 0.118, blue: 0.133, alpha: 1.0)   // #1D1E22
    )

    static let chromeBackground = dynamic(
        light: NSColor(srgbRed: 0.929, green: 0.945, blue: 0.961, alpha: 1.0), // #EDF1F5
        dark: NSColor(srgbRed: 0.133, green: 0.137, blue: 0.153, alpha: 1.0)   // #222327
    )

    static let sidebarBackground = dynamic(
        light: NSColor(srgbRed: 0.945, green: 0.957, blue: 0.973, alpha: 1.0), // #F1F4F8
        dark: NSColor(srgbRed: 0.129, green: 0.133, blue: 0.149, alpha: 1.0)   // #212226
    )

    static let canvasBackground = dynamic(
        light: NSColor(srgbRed: 1.000, green: 1.000, blue: 1.000, alpha: 1.0), // #FFFFFF
        dark: NSColor(srgbRed: 0.098, green: 0.102, blue: 0.114, alpha: 1.0)   // #191A1D
    )

    static let inspectorBackground = dynamic(
        light: NSColor(srgbRed: 0.957, green: 0.965, blue: 0.976, alpha: 1.0), // #F4F6F9
        dark: NSColor(srgbRed: 0.125, green: 0.129, blue: 0.145, alpha: 1.0)   // #202125
    )

    static let cardBackground = dynamic(
        light: NSColor(srgbRed: 1.000, green: 1.000, blue: 1.000, alpha: 1.0), // #FFFFFF
        dark: NSColor(srgbRed: 0.161, green: 0.169, blue: 0.188, alpha: 1.0)   // #292B30
    )

    static let elevatedCardBackground = dynamic(
        light: NSColor(srgbRed: 1.000, green: 1.000, blue: 1.000, alpha: 1.0), // #FFFFFF
        dark: NSColor(srgbRed: 0.184, green: 0.196, blue: 0.220, alpha: 1.0)   // #2F3238
    )

    static let cardSubtleBackground = dynamic(
        light: NSColor(srgbRed: 0.949, green: 0.961, blue: 0.976, alpha: 1.0), // #F2F5F9
        dark: NSColor(srgbRed: 0.145, green: 0.153, blue: 0.173, alpha: 1.0)   // #25272C
    )

    static let codeSurface = dynamic(
        light: NSColor(srgbRed: 0.933, green: 0.949, blue: 0.965, alpha: 1.0), // #EEF2F6
        dark: NSColor(srgbRed: 0.133, green: 0.141, blue: 0.165, alpha: 1.0)   // #22242A
    )

    static let toolbarPillBackground = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.090, blue: 0.165, alpha: 0.065),
        dark: NSColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 0.085)
    )

    static let floatingCapsuleBackground = dynamic(
        light: NSColor(srgbRed: 0.992, green: 0.996, blue: 1.000, alpha: 0.95),
        dark: NSColor(srgbRed: 0.145, green: 0.153, blue: 0.176, alpha: 0.94)
    )

    static let borderSubtle = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.090, blue: 0.165, alpha: 0.13),
        dark: NSColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 0.12)
    )

    static let borderHairline = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.090, blue: 0.165, alpha: 0.09),
        dark: NSColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 0.08)
    )

    static let cardShadow = dynamic(
        light: NSColor(srgbRed: 0.059, green: 0.090, blue: 0.165, alpha: 0.05),
        dark: NSColor(srgbRed: 0.0, green: 0.0, blue: 0.0, alpha: 0.22)
    )

    // MARK: - Semantic Surface & Accent Aliases

    static let panelBackground = inspectorBackground
    static let hairlineBorder = borderHairline
    static let subtleBorder = borderSubtle
    static let accent = brandTeal
    static let accentSoft = brandTealSelection
    static let selectionHighlight = brandTealSelectionStrong
    static let codeBackground = codeSurface

    // MARK: - Isolated Scientific Canvas Palettes (Invariant across Light & Dark)

    static let uvGelBackground = Color(red: 0.06, green: 0.08, blue: 0.11)
    static let uvGelBandCyan = Color(red: 0.30, green: 0.88, blue: 0.96)
    static let uvGelBandGreen = Color(red: 0.32, green: 0.94, blue: 0.54)
    static let coomassieGelBackground = Color(red: 0.90, green: 0.94, blue: 0.99)
    static let coomassieGelInk = Color(red: 0.22, green: 0.28, blue: 0.42)

    // MARK: - Feature Category Palette (Matched to Plasmid Map Legend)

    struct FeatureLegendEntry: Identifiable {
        let id: String
        let zh: String
        let en: String
        let color: Color
        let inkColor: Color
        func title(_ lang: AppLang) -> String { lang == .en ? en : zh }
    }

    // Vibrant graphic fill hues (used for plasmid arcs, ribbons, and swatch dots)
    static let featurePromoter = Color(red: 0.961, green: 0.620, blue: 0.043)   // Amber
    static let featureCDS = Color(red: 0.231, green: 0.510, blue: 0.965)        // Royal Blue
    static let featureOrigin = Color(red: 0.937, green: 0.267, blue: 0.267)     // Coral Red
    static let featureResistance = Color(red: 0.659, green: 0.333, blue: 0.969) // Violet
    static let featureMCS = Color(red: 0.580, green: 0.639, blue: 0.722)        // Slate
    static let featurePrimer = Color(red: 0.133, green: 0.773, blue: 0.369)     // Emerald
    static let featureRegulatory = Color(red: 0.024, green: 0.714, blue: 0.831) // Sky Cyan
    static let featureTerminator = Color(red: 0.925, green: 0.282, blue: 0.600) // Rose Pink

    // WCAG-AA readable dynamic text ink hues (>= 5.0:1 on #FFFFFF in Light Mode, >= 6.4:1 on #191A1D in Dark Mode)
    static let featurePromoterInk = dynamic(
        light: NSColor(srgbRed: 0.706, green: 0.325, blue: 0.035, alpha: 1.0), // #B45309 (5.0:1)
        dark: NSColor(srgbRed: 0.984, green: 0.749, blue: 0.141, alpha: 1.0)   // #FBBF24 (10.5:1)
    )
    static let featureCDSInk = dynamic(
        light: NSColor(srgbRed: 0.114, green: 0.306, blue: 0.847, alpha: 1.0), // #1D4ED8 (6.7:1)
        dark: NSColor(srgbRed: 0.376, green: 0.647, blue: 0.980, alpha: 1.0)   // #60A5FA (7.2:1)
    )
    static let featureOriginInk = dynamic(
        light: NSColor(srgbRed: 0.725, green: 0.110, blue: 0.110, alpha: 1.0), // #B91C1C (6.5:1)
        dark: NSColor(srgbRed: 0.973, green: 0.443, blue: 0.443, alpha: 1.0)   // #F87171 (6.4:1)
    )
    static let featureResistanceInk = dynamic(
        light: NSColor(srgbRed: 0.494, green: 0.133, blue: 0.808, alpha: 1.0), // #7E22CE (7.0:1)
        dark: NSColor(srgbRed: 0.753, green: 0.518, blue: 0.988, alpha: 1.0)   // #C084FC (6.8:1)
    )
    static let featureMCSInk = dynamic(
        light: NSColor(srgbRed: 0.278, green: 0.333, blue: 0.412, alpha: 1.0), // #475569 (7.6:1)
        dark: NSColor(srgbRed: 0.796, green: 0.835, blue: 0.882, alpha: 1.0)   // #CBD5E1 (11.9:1)
    )
    static let featurePrimerInk = dynamic(
        light: NSColor(srgbRed: 0.082, green: 0.502, blue: 0.239, alpha: 1.0), // #15803D (5.0:1)
        dark: NSColor(srgbRed: 0.290, green: 0.871, blue: 0.502, alpha: 1.0)   // #4ADE80 (10.1:1)
    )
    static let featureRegulatoryInk = dynamic(
        light: NSColor(srgbRed: 0.055, green: 0.455, blue: 0.565, alpha: 1.0), // #0E7490 (5.4:1)
        dark: NSColor(srgbRed: 0.133, green: 0.827, blue: 0.933, alpha: 1.0)   // #22D3EE (10.1:1)
    )
    static let featureTerminatorInk = dynamic(
        light: NSColor(srgbRed: 0.745, green: 0.094, blue: 0.365, alpha: 1.0), // #BE185D (6.1:1)
        dark: NSColor(srgbRed: 0.957, green: 0.447, blue: 0.714, alpha: 1.0)   // #F472B6 (6.6:1)
    )

    static let plasmidLegend: [FeatureLegendEntry] = [
        FeatureLegendEntry(id: "promoter", zh: "启动子", en: "Promoter", color: featurePromoter, inkColor: featurePromoterInk),
        FeatureLegendEntry(id: "cds", zh: "CDS", en: "CDS", color: featureCDS, inkColor: featureCDSInk),
        FeatureLegendEntry(id: "origin", zh: "复制起点", en: "Origin", color: featureOrigin, inkColor: featureOriginInk),
        FeatureLegendEntry(id: "resistance", zh: "抗性标记", en: "Resistance", color: featureResistance, inkColor: featureResistanceInk),
        FeatureLegendEntry(id: "mcs", zh: "多克隆位点", en: "MCS", color: featureMCS, inkColor: featureMCSInk),
        FeatureLegendEntry(id: "primer", zh: "引物", en: "Primer", color: featurePrimer, inkColor: featurePrimerInk),
        FeatureLegendEntry(id: "regulatory", zh: "调控元件", en: "Regulatory", color: featureRegulatory, inkColor: featureRegulatoryInk),
        FeatureLegendEntry(id: "terminator", zh: "终止子", en: "Terminator", color: featureTerminator, inkColor: featureTerminatorInk),
    ]

    private enum FeatureCategory {
        case promoter, origin, resistance, mcs, primer, terminator, regulatory, cds
    }

    private static func classifyFeature(type rawType: String, label rawLabel: String, index: Int) -> FeatureCategory {
        let t = rawType.lowercased()
        let l = rawLabel.lowercased()
        if t.contains("promoter") || l.contains("promoter") { return .promoter }
        if t.contains("rep_origin") || t.contains("origin") || l.contains("ori") || l.contains("cole1") || l.contains("f1 ") {
            return .origin
        }
        if l.contains("ampr") || l.contains("kanr") || l.contains("cmr") || l.contains("puror")
            || l.contains("hygr") || l.contains("specr") || l.contains("bla") || l.contains("resist") {
            return .resistance
        }
        if l.contains("mcs") || l.contains("polylinker") || t.contains("mcs") { return .mcs }
        if t.contains("primer") || l.contains("m13") || l.contains("primer") { return .primer }
        if t.contains("terminator") || t.contains("polya") || l.contains("terminator") || l.contains("polya") {
            return .terminator
        }
        if t.contains("regulatory") || t.contains("operator") || t.contains("enhancer") || t.contains("exon")
            || t.contains("protein_bind") || l.contains("laco") || l.contains("rbs") {
            return .regulatory
        }
        if t == "cds" || t == "gene" || t == "mrna" { return .cds }
        let fallback: [FeatureCategory] = [.regulatory, .cds, .resistance, .promoter, .terminator, .primer]
        return fallback[abs(index) % fallback.count]
    }

    static func featureColor(type rawType: String, label rawLabel: String = "", index: Int = 0) -> Color {
        switch classifyFeature(type: rawType, label: rawLabel, index: index) {
        case .promoter: return featurePromoter
        case .cds: return featureCDS
        case .origin: return featureOrigin
        case .resistance: return featureResistance
        case .mcs: return featureMCS
        case .primer: return featurePrimer
        case .regulatory: return featureRegulatory
        case .terminator: return featureTerminator
        }
    }

    /// WCAG-AA readable Light/Dark ink color for feature callouts, pills, and drawer badges.
    static func featureInkColor(type rawType: String, label rawLabel: String = "", index: Int = 0) -> Color {
        switch classifyFeature(type: rawType, label: rawLabel, index: index) {
        case .promoter: return featurePromoterInk
        case .cds: return featureCDSInk
        case .origin: return featureOriginInk
        case .resistance: return featureResistanceInk
        case .mcs: return featureMCSInk
        case .primer: return featurePrimerInk
        case .regulatory: return featureRegulatoryInk
        case .terminator: return featureTerminatorInk
        }
    }

    /// Convenience alias matching `DesignTokens.featureInkColor(for:label:index:)` call sites.
    static func featureInkColor(for rawType: String, label rawLabel: String = "", index: Int = 0) -> Color {
        featureInkColor(type: rawType, label: rawLabel, index: index)
    }

    // MARK: - Spacing & Radius Ladder

    enum Spacing {
        static let xs: CGFloat = 4
        static let sm: CGFloat = 8
        static let md: CGFloat = 12
        static let lg: CGFloat = 16
    }

    enum Radius {
        static let sm: CGFloat = 6
        static let md: CGFloat = 8
        static let lg: CGFloat = 10
        static let capsule: CGFloat = 999
    }
}

// MARK: - Reusable Design System Controls

struct DeepTealProminentButtonStyle: ButtonStyle {
    var fullWidth: Bool = false
    var verticalPadding: CGFloat = 7
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(Color.white.opacity(isEnabled ? 1.0 : 0.72))
            .padding(.horizontal, 12)
            .padding(.vertical, verticalPadding)
            .frame(maxWidth: fullWidth ? .infinity : nil)
            .background(
                (configuration.isPressed ? DesignTokens.brandTealButtonPressed : DesignTokens.brandTealButtonFill)
                    .opacity(isEnabled ? 1.0 : 0.45),
                in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
            )
            .overlay(
                RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                    .stroke(Color.white.opacity(isEnabled ? 0.16 : 0.06), lineWidth: 0.75)
            )
            .contentShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
    }
}

/// Interactive Deep Teal tinted pill button style with unmistakable enabled vs disabled affordance
/// in both Light Mode and Dark Mode.
struct TealTintedButtonStyle: ButtonStyle {
    var active: Bool = false
    var fullWidth: Bool = false
    var horizontalPadding: CGFloat = 9
    var verticalPadding: CGFloat = 5
    var cornerRadius: CGFloat = DesignTokens.Radius.sm
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        let fg: Color = isEnabled ? DesignTokens.brandTealInk : Color.secondary.opacity(0.45)
        let bg: Color = {
            if !isEnabled { return DesignTokens.toolbarPillBackground.opacity(0.45) }
            if configuration.isPressed { return DesignTokens.brandTealSelectionStrong }
            return active ? DesignTokens.brandTealSelectionStrong : DesignTokens.brandTealSelection
        }()
        let border: Color = {
            if !isEnabled { return DesignTokens.borderHairline }
            return active ? DesignTokens.brandTeal.opacity(0.68) : DesignTokens.brandTealBorder
        }()

        configuration.label
            .font(.system(size: 12.5, weight: .semibold))
            .foregroundStyle(fg)
            .padding(.horizontal, horizontalPadding)
            .padding(.vertical, verticalPadding)
            .frame(maxWidth: fullWidth ? .infinity : nil)
            .background(bg, in: RoundedRectangle(cornerRadius: cornerRadius))
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius)
                    .stroke(border, lineWidth: 0.85)
            )
            .contentShape(RoundedRectangle(cornerRadius: cornerRadius))
    }
}

struct ToolbarGhostButtonStyle: ButtonStyle {
    var active: Bool = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 12.5, weight: active ? .semibold : .medium))
            .foregroundStyle(
                active
                    ? DesignTokens.brandTealInk
                    : Color.primary.opacity(isEnabled ? 0.88 : 0.36)
            )
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(
                (configuration.isPressed
                    ? DesignTokens.toolbarPillBackground
                    : (active ? DesignTokens.brandTealSelection : Color.clear)),
                in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
            )
            .overlay(
                RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                    .stroke(active ? DesignTokens.brandTealBorder : Color.clear, lineWidth: 0.75)
            )
            .contentShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
    }
}

@MainActor struct WorkspaceStatusDot: View {
    let ready: Bool
    let busy: Bool
    let hasError: Bool

    var body: some View {
        let color: Color = hasError
            ? DesignTokens.statusError
            : (busy ? DesignTokens.brandTeal : (ready ? DesignTokens.statusPass : DesignTokens.statusWarn))
        Circle()
            .fill(color)
            .frame(width: 7.5, height: 7.5)
            .shadow(color: color.opacity(0.55), radius: 2.5)
    }
}

@MainActor struct DesignSectionHeader<Trailing: View>: View {
    let title: String
    var count: Int? = nil
    let trailing: () -> Trailing

    init(_ title: String, count: Int? = nil, @ViewBuilder trailing: @escaping () -> Trailing) {
        self.title = title
        self.count = count
        self.trailing = trailing
    }

    var body: some View {
        HStack(spacing: 6) {
            Text(title)
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(.secondary)
                .lineLimit(1)
            Spacer(minLength: 4)
            if let count {
                Text("\(count)")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(.tertiary)
                    .monospacedDigit()
            }
            trailing()
        }
    }
}

extension DesignSectionHeader where Trailing == EmptyView {
    init(_ title: String, count: Int? = nil) {
        self.title = title
        self.count = count
        self.trailing = { EmptyView() }
    }
}

@MainActor struct SheetHeaderBar<Actions: View>: View {
    let title: String
    var subtitle: String = ""
    let onClose: () -> Void
    let closeTitle: String
    let actions: () -> Actions

    init(
        title: String,
        subtitle: String = "",
        closeTitle: String,
        onClose: @escaping () -> Void,
        @ViewBuilder actions: @escaping () -> Actions
    ) {
        self.title = title
        self.subtitle = subtitle
        self.closeTitle = closeTitle
        self.onClose = onClose
        self.actions = actions
    }

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.title2.bold())
                    .lineLimit(1)
                    .truncationMode(.tail)
                if !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
            }
            .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
            actions()
            Button(closeTitle) { onClose() }
                .keyboardShortcut(.cancelAction)
                .fixedSize()
        }
    }
}

extension SheetHeaderBar where Actions == EmptyView {
    init(title: String, subtitle: String = "", closeTitle: String, onClose: @escaping () -> Void) {
        self.title = title
        self.subtitle = subtitle
        self.closeTitle = closeTitle
        self.onClose = onClose
        self.actions = { EmptyView() }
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

    /// Matching Deep Teal tinted pill container for Menu / custom clickable triggers.
    func tealTintedPill(
        enabled: Bool = true,
        active: Bool = false,
        horizontalPadding: CGFloat = 9,
        verticalPadding: CGFloat = 5,
        cornerRadius: CGFloat = DesignTokens.Radius.sm
    ) -> some View {
        self
            .foregroundStyle(enabled ? DesignTokens.brandTealInk : Color.secondary.opacity(0.45))
            .padding(.horizontal, horizontalPadding)
            .padding(.vertical, verticalPadding)
            .background(
                enabled
                    ? (active ? DesignTokens.brandTealSelectionStrong : DesignTokens.brandTealSelection)
                    : DesignTokens.toolbarPillBackground.opacity(0.45),
                in: RoundedRectangle(cornerRadius: cornerRadius)
            )
            .overlay(
                RoundedRectangle(cornerRadius: cornerRadius)
                    .stroke(
                        enabled
                            ? (active ? DesignTokens.brandTeal.opacity(0.68) : DesignTokens.brandTealBorder)
                            : DesignTokens.borderHairline,
                        lineWidth: 0.85
                    )
            )
            .contentShape(RoundedRectangle(cornerRadius: cornerRadius))
    }
}
