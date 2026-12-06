import AppKit
import SwiftUI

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

    // MARK: - Brand Accent (Deep Teal)

    static let brandTeal = dynamic(
        light: NSColor(calibratedRed: 0.059, green: 0.463, blue: 0.431, alpha: 1.0), // #0F766E
        dark: NSColor(calibratedRed: 0.078, green: 0.722, blue: 0.651, alpha: 1.0)   // #14B8A6
    )

    static let brandTealStrong = dynamic(
        light: NSColor(calibratedRed: 0.067, green: 0.369, blue: 0.349, alpha: 1.0), // #115E59
        dark: NSColor(calibratedRed: 0.059, green: 0.569, blue: 0.525, alpha: 1.0)   // #0F9186
    )

    static let brandTealSelection = dynamic(
        light: NSColor(calibratedRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.14),
        dark: NSColor(calibratedRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.24)
    )

    static let brandTealSelectionStrong = dynamic(
        light: NSColor(calibratedRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.24),
        dark: NSColor(calibratedRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.36)
    )

    static let brandTealBorder = dynamic(
        light: NSColor(calibratedRed: 0.059, green: 0.463, blue: 0.431, alpha: 0.32),
        dark: NSColor(calibratedRed: 0.078, green: 0.722, blue: 0.651, alpha: 0.44)
    )

    // MARK: - Semantic Status Colors (Strictly Distinct from Brand Teal)

    static let statusPass = dynamic(
        light: NSColor(calibratedRed: 0.082, green: 0.502, blue: 0.239, alpha: 1.0), // #15803D
        dark: NSColor(calibratedRed: 0.204, green: 0.827, blue: 0.600, alpha: 1.0)   // #34D399
    )

    static let statusWarn = dynamic(
        light: NSColor(calibratedRed: 0.706, green: 0.325, blue: 0.035, alpha: 1.0), // #B45309
        dark: NSColor(calibratedRed: 0.984, green: 0.749, blue: 0.141, alpha: 1.0)   // #FBBF24
    )

    static let statusError = dynamic(
        light: NSColor(calibratedRed: 0.863, green: 0.149, blue: 0.149, alpha: 1.0), // #DC2626
        dark: NSColor(calibratedRed: 0.973, green: 0.443, blue: 0.443, alpha: 1.0)   // #F87171
    )

    static let statusInfo = dynamic(
        light: NSColor(calibratedRed: 0.263, green: 0.220, blue: 0.792, alpha: 1.0), // #4338CA
        dark: NSColor(calibratedRed: 0.506, green: 0.549, blue: 0.973, alpha: 1.0)   // #818CF8
    )

    // MARK: - Layered Surfaces (First-Class Light & Dark)

    static let windowBackground = dynamic(
        light: NSColor(calibratedRed: 0.969, green: 0.973, blue: 0.980, alpha: 1.0), // #F7F8FA
        dark: NSColor(calibratedRed: 0.114, green: 0.118, blue: 0.133, alpha: 1.0)   // #1D1E22
    )

    static let chromeBackground = dynamic(
        light: NSColor(calibratedRed: 0.953, green: 0.961, blue: 0.973, alpha: 1.0), // #F3F5F8
        dark: NSColor(calibratedRed: 0.133, green: 0.137, blue: 0.153, alpha: 1.0)   // #222327
    )

    static let sidebarBackground = dynamic(
        light: NSColor(calibratedRed: 0.957, green: 0.961, blue: 0.969, alpha: 1.0), // #F4F5F7
        dark: NSColor(calibratedRed: 0.129, green: 0.133, blue: 0.149, alpha: 1.0)   // #212226
    )

    static let canvasBackground = dynamic(
        light: NSColor(calibratedRed: 1.000, green: 1.000, blue: 1.000, alpha: 1.0), // #FFFFFF
        dark: NSColor(calibratedRed: 0.098, green: 0.102, blue: 0.114, alpha: 1.0)   // #191A1D
    )

    static let inspectorBackground = dynamic(
        light: NSColor(calibratedRed: 0.969, green: 0.973, blue: 0.980, alpha: 1.0), // #F7F8FA
        dark: NSColor(calibratedRed: 0.125, green: 0.129, blue: 0.145, alpha: 1.0)   // #202125
    )

    static let cardBackground = dynamic(
        light: NSColor(calibratedRed: 1.000, green: 1.000, blue: 1.000, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.161, green: 0.169, blue: 0.188, alpha: 1.0)   // #292B30
    )

    static let cardSubtleBackground = dynamic(
        light: NSColor(calibratedRed: 0.957, green: 0.965, blue: 0.976, alpha: 1.0),
        dark: NSColor(calibratedRed: 0.145, green: 0.153, blue: 0.173, alpha: 1.0)
    )

    static let codeSurface = Color.primary.opacity(0.055)

    static let toolbarPillBackground = dynamic(
        light: NSColor(calibratedWhite: 0.0, alpha: 0.055),
        dark: NSColor(calibratedWhite: 1.0, alpha: 0.08)
    )

    static let floatingCapsuleBackground = dynamic(
        light: NSColor(calibratedRed: 0.99, green: 0.995, blue: 1.0, alpha: 0.92),
        dark: NSColor(calibratedRed: 0.145, green: 0.153, blue: 0.176, alpha: 0.92)
    )

    static let borderSubtle = dynamic(
        light: NSColor(calibratedWhite: 0.0, alpha: 0.09),
        dark: NSColor(calibratedWhite: 1.0, alpha: 0.11)
    )

    static let borderHairline = dynamic(
        light: NSColor(calibratedWhite: 0.0, alpha: 0.06),
        dark: NSColor(calibratedWhite: 1.0, alpha: 0.07)
    )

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
        func title(_ lang: AppLang) -> String { lang == .en ? en : zh }
    }

    static let featurePromoter = Color(red: 0.961, green: 0.620, blue: 0.043)   // Amber
    static let featureCDS = Color(red: 0.231, green: 0.510, blue: 0.965)        // Royal Blue
    static let featureOrigin = Color(red: 0.937, green: 0.267, blue: 0.267)     // Coral Red
    static let featureResistance = Color(red: 0.659, green: 0.333, blue: 0.969) // Violet
    static let featureMCS = Color(red: 0.580, green: 0.639, blue: 0.722)        // Slate
    static let featurePrimer = Color(red: 0.133, green: 0.773, blue: 0.369)     // Emerald
    static let featureRegulatory = Color(red: 0.024, green: 0.714, blue: 0.831) // Sky Cyan
    static let featureTerminator = Color(red: 0.925, green: 0.282, blue: 0.600) // Rose Pink

    static let plasmidLegend: [FeatureLegendEntry] = [
        FeatureLegendEntry(id: "promoter", zh: "启动子", en: "Promoter", color: featurePromoter),
        FeatureLegendEntry(id: "cds", zh: "CDS", en: "CDS", color: featureCDS),
        FeatureLegendEntry(id: "origin", zh: "复制起点", en: "Origin", color: featureOrigin),
        FeatureLegendEntry(id: "resistance", zh: "抗性标记", en: "Resistance", color: featureResistance),
        FeatureLegendEntry(id: "mcs", zh: "多克隆位点", en: "MCS", color: featureMCS),
        FeatureLegendEntry(id: "primer", zh: "引物", en: "Primer", color: featurePrimer),
        FeatureLegendEntry(id: "regulatory", zh: "调控元件", en: "Regulatory", color: featureRegulatory),
        FeatureLegendEntry(id: "terminator", zh: "终止子", en: "Terminator", color: featureTerminator),
    ]

    static func featureColor(type rawType: String, label rawLabel: String = "", index: Int = 0) -> Color {
        let t = rawType.lowercased()
        let l = rawLabel.lowercased()
        if t.contains("promoter") || l.contains("promoter") { return featurePromoter }
        if t.contains("rep_origin") || t.contains("origin") || l.contains("ori") || l.contains("cole1") || l.contains("f1 ") {
            return featureOrigin
        }
        if l.contains("ampr") || l.contains("kanr") || l.contains("cmr") || l.contains("puror")
            || l.contains("hygr") || l.contains("specr") || l.contains("bla") || l.contains("resist") {
            return featureResistance
        }
        if l.contains("mcs") || l.contains("polylinker") || t.contains("mcs") { return featureMCS }
        if t.contains("primer") || l.contains("m13") || l.contains("primer") { return featurePrimer }
        if t.contains("terminator") || t.contains("polya") || l.contains("terminator") || l.contains("polya") {
            return featureTerminator
        }
        if t.contains("regulatory") || t.contains("operator") || t.contains("enhancer") || t.contains("exon")
            || t.contains("protein_bind") || l.contains("laco") || l.contains("rbs") {
            return featureRegulatory
        }
        if t == "cds" || t == "gene" || t == "mrna" { return featureCDS }
        let fallback: [Color] = [featureRegulatory, featureCDS, featureResistance, featurePromoter, featureTerminator, featurePrimer]
        return fallback[abs(index) % fallback.count]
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
                (configuration.isPressed ? DesignTokens.brandTealStrong : DesignTokens.brandTeal)
                    .opacity(isEnabled ? 1.0 : 0.45),
                in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
            )
            .overlay(
                RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                    .stroke(Color.white.opacity(isEnabled ? 0.14 : 0.05), lineWidth: 0.75)
            )
            .contentShape(RoundedRectangle(cornerRadius: DesignTokens.Radius.sm))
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
                    ? DesignTokens.brandTeal
                    : Color.primary.opacity(isEnabled ? 0.86 : 0.38)
            )
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(
                (configuration.isPressed
                    ? DesignTokens.toolbarPillBackground
                    : (active ? DesignTokens.brandTealSelection : Color.clear)),
                in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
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
    }
}
