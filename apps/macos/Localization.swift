import AppKit
import Foundation

enum AppLang: String, CaseIterable, Identifiable {
    case zh = "zh"
    case en = "en"

    var id: String { rawValue }
    var shortLabel: String { self == .zh ? "中文" : "EN" }
    var displayName: String { self == .zh ? "中文 (Chinese)" : "English" }
}

enum AppLangPreference: String, CaseIterable, Identifiable {
    case system = "system"
    case zh = "zh"
    case en = "en"

    var id: String { rawValue }

    func shortTitle(_ current: AppLang) -> String {
        switch self {
        case .system: return current == .en ? "System" : "跟随系统"
        case .zh: return "中文"
        case .en: return "English"
        }
    }
}

@MainActor final class AppLocale: ObservableObject {
    static let shared = AppLocale()
    nonisolated static let defaultsKey = "openmollab.language"

    @Published var preference: AppLangPreference
    @Published var lang: AppLang {
        didSet {
            if oldValue != lang {
                onChange?(lang)
            }
        }
    }

    var onChange: ((AppLang) -> Void)?

    /// Detect the user's preferred macOS language: Chinese (`zh*`) -> `.zh`; all non-Chinese languages -> `.en`.
    nonisolated static func detectSystemLanguage(
        preferredLanguages: [String] = Locale.preferredLanguages,
        fallbackIdentifier: String = Locale.current.identifier
    ) -> AppLang {
        if let primary = preferredLanguages.first?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
           !primary.isEmpty {
            return primary.hasPrefix("zh") ? .zh : .en
        }
        return fallbackIdentifier.lowercased().hasPrefix("zh") ? .zh : .en
    }

    nonisolated static func resolveLanguage(
        preference: AppLangPreference,
        preferredLanguages: [String] = Locale.preferredLanguages,
        fallbackIdentifier: String = Locale.current.identifier
    ) -> AppLang {
        switch preference {
        case .system:
            return detectSystemLanguage(preferredLanguages: preferredLanguages, fallbackIdentifier: fallbackIdentifier)
        case .zh:
            return .zh
        case .en:
            return .en
        }
    }

    private init() {
        if let argIdx = CommandLine.arguments.firstIndex(of: "--lang"),
           argIdx + 1 < CommandLine.arguments.count,
           let parsed = AppLang(rawValue: CommandLine.arguments[argIdx + 1].lowercased()) {
            self.preference = parsed == .zh ? .zh : .en
            self.lang = parsed
            return
        }
        if let env = ProcessInfo.processInfo.environment["OPENMOLLAB_LANG"]?.lowercased(),
           let parsed = AppLang(rawValue: env) {
            self.preference = parsed == .zh ? .zh : .en
            self.lang = parsed
            return
        }
        if let saved = UserDefaults.standard.string(forKey: Self.defaultsKey),
           let pref = AppLangPreference(rawValue: saved) {
            self.preference = pref
            self.lang = Self.resolveLanguage(preference: pref)
            return
        }
        // First launch: detect user's system language (Chinese -> zh, non-Chinese -> en).
        self.preference = .system
        self.lang = Self.detectSystemLanguage()
    }

    func setPreference(_ pref: AppLangPreference) {
        preference = pref
        UserDefaults.standard.set(pref.rawValue, forKey: Self.defaultsKey)
        let resolved = Self.resolveLanguage(preference: pref)
        if lang != resolved {
            lang = resolved
        } else {
            onChange?(resolved)
        }
    }

    func text(_ zh: String, _ en: String) -> String {
        lang == .en ? en : zh
    }
}

@MainActor func tr(_ zh: String, _ en: String) -> String {
    AppLocale.shared.text(zh, en)
}

func trAny(_ zh: String, _ en: String) -> String {
    if let argIdx = CommandLine.arguments.firstIndex(of: "--lang"),
       argIdx + 1 < CommandLine.arguments.count,
       let parsed = AppLang(rawValue: CommandLine.arguments[argIdx + 1].lowercased()) {
        return parsed == .en ? en : zh
    }
    if let env = ProcessInfo.processInfo.environment["OPENMOLLAB_LANG"]?.lowercased(),
       let parsed = AppLang(rawValue: env) {
        return parsed == .en ? en : zh
    }
    if let saved = UserDefaults.standard.string(forKey: AppLocale.defaultsKey),
       let pref = AppLangPreference(rawValue: saved) {
        return AppLocale.resolveLanguage(preference: pref) == .en ? en : zh
    }
    return AppLocale.detectSystemLanguage() == .en ? en : zh
}
