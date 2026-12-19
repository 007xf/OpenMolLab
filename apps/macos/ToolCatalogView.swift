import AppKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor final class ToolCatalogState: ObservableObject {
    @Published var query = "" {
        didSet {
            if query.unicodeScalars.count > 200 { query = String(query.unicodeScalars.prefix(200)) }
            filterCatalog()
        }
    }
    @Published var category = "" { didSet { filterCatalog() } }
    @Published var favoritesOnly = false { didSet { filterCatalog() } }
    @Published var selectedName: String?
    @Published private(set) var problem = ""
    @Published private(set) var isLoading = false
    @Published private(set) var hasExternal = false
    @Published private(set) var feedback: String?
    @Published private(set) var copyFailed = false
    @Published private var index: ToolIndex?
    @Published private var favorites: Set<String>

    private let defaults: UserDefaults
    private var triedInitialLoad = false
    private static let favoritesKey = "OpenMolLab.ToolCatalog.Favorites.v1"
    @Published private(set) var matches: [ToolIndexEntry] = []
    private var searchable: [ToolSearchRecord] = []
    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        favorites = Set(defaults.stringArray(forKey: Self.favoritesKey) ?? [])
    }

    var version: String { index?.version ?? "" }
    var isLoaded: Bool { index != nil }
    var total: Int { index?.total ?? 0 }
    var categories: [String] {
        let present = Set(searchable.map { $0.item.category })
        return index?.categories.filter { present.contains($0) } ?? []
    }
    var entry: ToolIndexEntry? { matches.first { $0.name == selectedName } }

    private func filterCatalog() {
        let query = ToolSearchRecord.normalize(query)
        let options = query.split(separator: " ").map { word in
            [String(word)] + (index?.aliases[String(word)] ?? [])
        }
        let candidates = searchable.filter { record in
            (category.isEmpty || record.item.category == category)
                && (!favoritesOnly || isFavorite(record.item))
        }
        if query.isEmpty {
            matches = candidates.map(\.item)
        } else {
            matches = candidates.compactMap { record -> (ToolIndexEntry, Int)? in
                let score = record.rank(query, options)
                return score > 0 ? (record.item, score) : nil
            }.sorted {
                $0.1 != $1.1 ? $0.1 > $1.1 : $0.0.name < $1.0.name
            }.map { $0.0 }
        }
        if !matches.contains(where: { $0.name == selectedName }) { selectedName = matches.first?.name }
    }

    func resetFilters() {
        query = ""
        category = ""
        favoritesOnly = false
    }

    func title(_ item: ToolIndexEntry, language: AppLang) -> String {
        if let titles = index?.titles[item.name], titles.count == 2 {
            return titles[language == .zh ? 0 : 1]
        }
        let label = item.description.replacingOccurrences(of: "_", with: " ")
        return label.prefix(1).uppercased() + label.dropFirst()
    }

    func isFavorite(_ item: ToolIndexEntry) -> Bool { favorites.contains(item.name) }

    func toggleFavorite(_ item: ToolIndexEntry) {
        guard entry == item else { return }
        if !favorites.insert(item.name).inserted { favorites.remove(item.name) }
        defaults.set(favorites.sorted(), forKey: Self.favoritesKey)
        filterCatalog()
    }

    func loadOnce() async {
        guard !triedInitialLoad && !isLoaded else { return }
        triedInitialLoad = true
        await load()
    }

    func load(external: URL? = nil) async {
        guard !isLoading else { return }
        isLoading = true
        triedInitialLoad = true
        problem = ""
        feedback = nil
        copyFailed = false
        defer { isLoading = false }
        do {
            let candidate = try await ToolIndexLoader.load(external: external)
            let records = await Task.detached(priority: .userInitiated) {
                candidate.tools.sorted { $0.name < $1.name }.map(ToolSearchRecord.init)
            }.value
            guard !Task.isCancelled else { return }
            guard Set(candidate.tools.map(\.name)).count == candidate.tools.count else {
                problem = "duplicate"
                return
            }
            if external != nil && !candidate.tools.contains(where: {
                $0.source == "ToolUniverse"
            }) {
                problem = "external_empty"
                return
            }
            let removing = hasExternal && external == nil
            searchable = records
            index = candidate
            hasExternal = external != nil
            if !category.isEmpty && !categories.contains(category) { category = "" }
            if hasExternal {
                query = ""
                favoritesOnly = false
                category = "external"
                if external == CatalogExamples.tools { selectedName = "tu.list_tools" }
            }
            filterCatalog()
            if hasExternal { feedback = "imported" }
            else if removing { feedback = "removed" }
        } catch CatalogProcess.Failure.timedOut {
            if !Task.isCancelled { problem = "timeout" }
        } catch {
            if !Task.isCancelled { problem = external == nil ? "builtin" : "external" }
        }
    }

    func pickExternal() async {
        guard !isLoading else { return }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.resolvesAliases = false
        guard panel.runModal() == .OK, let url = panel.url, url.isFileURL else { return }
        await load(external: url)
    }

    func dismissProblem() { problem = "" }
    func dismissFeedback() { feedback = nil }

    fileprivate func copyBundledCatalog(
        _ action: CatalogBundleCopy, resources: URL? = Bundle.main.resourceURL,
        to pasteboard: NSPasteboard = .general
    ) {
        guard let text = action.payload(resources) else {
            copyFailed = true
            feedback = "bundle_unavailable"
            return
        }
        pasteboard.prepareForNewContents(with: .currentHostOnly)
        copyFailed = !pasteboard.setString(text, forType: .string)
        feedback = copyFailed ? "copy_failed" : "copied"
    }

    func copy(_ item: ToolIndexEntry, signature: Bool, to pasteboard: NSPasteboard = .general) {
        guard entry == item else { return }
        let safeFields = item.parameters
        let lines = safeFields.map { "\($0.name): \($0.type)\($0.required ? " [required]" : "")" }
        let text = signature && !lines.isEmpty ? ([item.name] + lines).joined(separator: "\n") : item.name
        pasteboard.prepareForNewContents(with: .currentHostOnly)
        copyFailed = !pasteboard.setString(text, forType: .string)
        feedback = copyFailed ? "copy_failed" : "copied"
    }
}

fileprivate enum CatalogBundleCopy {
    case cliList, mcpConfig

    static let executablePaths = [
        "bin/openmollab-local", "bin/openmollab-mcp", "PythonRuntime/bin/python3.13",
    ]

    static func available(_ resources: URL?) -> Bool {
        guard let resources, resources.isFileURL else { return false }
        return executablePaths.allSatisfy { relative in
            let url = resources.appendingPathComponent(relative)
            guard (try? url.resourceValues(forKeys: [.isRegularFileKey]))?.isRegularFile == true else {
                return false
            }
            return FileManager.default.isExecutableFile(atPath: url.path)
        }
    }

    func payload(_ resources: URL?) -> String? {
        guard Self.available(resources), let resources else { return nil }
        switch self {
        case .cliList:
            let path = resources.appendingPathComponent("bin/openmollab-local").path
            return "'" + path.replacingOccurrences(of: "'", with: #"'\''"#) + "' tools list"
        case .mcpConfig:
            let server: [String: Any] = [
                "command": resources.appendingPathComponent("bin/openmollab-mcp").path,
                "args": ["--compact"],
            ]
            let object = ["mcpServers": ["openmollab-catalog": server]]
            guard let data = try? JSONSerialization.data(
                withJSONObject: object, options: [.sortedKeys, .prettyPrinted, .withoutEscapingSlashes]
            ) else { return nil }
            return String(data: data, encoding: .utf8)
        }
    }
}

@MainActor struct ToolCatalogView: View {
    @ObservedObject var c: Client
    @ObservedObject var s: ToolCatalogState
    let close: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            filters
            Divider()
            if !s.isLoaded {
                unloaded
            } else {
                HSplitView {
                    resultList.frame(minWidth: 275, idealWidth: 360, maxWidth: 460, maxHeight: .infinity)
                    detail.frame(minWidth: 395, maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            Divider()
            footer
        }
        .frame(minWidth: 890, idealWidth: 1050, minHeight: 560, idealHeight: 680)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .task { await s.loadOnce() }
    }

    private var header: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Label(c.t("离线工具目录", "Offline tool catalog"), systemImage: "list.bullet.rectangle")
                    .font(.title2.bold()).foregroundStyle(DesignTokens.brandTealInk)
                Text(c.t("只读说明。不运行工具，不上传或联网。",
                         "Reference only. No tools are run and no data is sent."))
                    .font(.callout).foregroundStyle(.secondary)
            }
            Spacer(minLength: 8)
            if s.isLoading { ProgressView().controlSize(.small).accessibilityLabel(c.t("正在加载", "Loading")) }
            Button(c.t("导入 ToolUniverse JSON…", "Import ToolUniverse JSON…")) { Task { await s.pickExternal() } }
                .disabled(s.isLoading)
            if s.hasExternal {
                Button(c.t("移除外部清单", "Remove external catalog")) { Task { await s.load() } }
                    .disabled(s.isLoading)
            } else if let demo = CatalogExamples.tools {
                Button(c.t("查看示例", "Try example")) { Task { await s.load(external: demo) } }
                    .help(c.t("离线打开 4 条 ToolUniverse 目录示例", "Open four ToolUniverse entries offline"))
                    .disabled(s.isLoading)
            }
            Button(c.t("关闭", "Close"), action: close).keyboardShortcut(.cancelAction)
        }.padding(14).background(DesignTokens.chromeBackground)
    }

    private var filters: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField(c.t("搜索标识、参数和双语关键词", "Search IDs, fields and bilingual keywords"), text: $s.query)
                .textFieldStyle(.roundedBorder)
            Picker(c.t("分类", "Category"), selection: $s.category) {
                Text(c.t("全部分类", "All categories")).tag("")
                ForEach(s.categories, id: \.self) { category in Text(categoryTitle(category)).tag(category) }
            }.labelsHidden().fixedSize()
            Toggle(c.t("只看收藏", "Favorites only"), isOn: $s.favoritesOnly)
                .toggleStyle(.checkbox).fixedSize()
            Button(c.t("清空筛选", "Clear filters")) { s.resetFilters() }
                .disabled(s.query.isEmpty && s.category.isEmpty && !s.favoritesOnly)
        }.padding(.horizontal, 14).padding(.vertical, 8)
    }

    private var unloaded: some View {
        VStack(spacing: 10) {
            if s.isLoading {
                ProgressView()
                Text(c.t("正在读取本机目录…", "Loading local documentation…"))
            } else {
                ContentUnavailableView(c.t("尚未加载目录", "No catalog loaded"), systemImage: "books.vertical")
                Button(c.t("重新加载", "Retry")) { Task { await s.load() } }
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var resultList: some View {
        Group {
            if s.matches.isEmpty {
                ContentUnavailableView(
                    s.total == 0 ? c.t("没有可展示条目", "No reference entries")
                        : c.t("没有匹配条目", "No matching tools"),
                    systemImage: "magnifyingglass",
                    description: Text(c.t("可清空筛选后再查看。", "Try clearing the filters."))
                )
            } else {
                CatalogSelectionList(rows: s.matches, selection: $s.selectedName) { item in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(title(item)).font(.headline).lineLimit(1)
                            if s.isFavorite(item) {
                                Image(systemName: "star.fill").foregroundStyle(DesignTokens.brandTealInk)
                                    .accessibilityLabel(c.t("已收藏", "Favorited"))
                            }
                        }
                        Text(verbatim: item.name).font(.caption.monospaced()).lineLimit(1)
                        Text(categoryTitle(item.category) + " · " + item.source)
                            .font(.caption).foregroundStyle(.secondary)
                    }.padding(.vertical, 4)
                }
            }
        }
    }

    @ViewBuilder private var detail: some View {
        if let item = s.entry {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(title(item)).font(.title2.bold()).textSelection(.enabled)
                            Text(verbatim: item.name).font(.callout.monospaced()).textSelection(.enabled)
                        }
                        Spacer()
                        Button { s.toggleFavorite(item) } label: {
                            Label(s.isFavorite(item) ? c.t("取消收藏", "Unfavorite") : c.t("收藏", "Favorite"),
                                  systemImage: s.isFavorite(item) ? "star.fill" : "star")
                        }
                    }
                    HStack(spacing: 10) {
                        Text(c.t("来源：", "Source: ") + item.source)
                        Text(categoryTitle(item.category))
                        if !s.version.isEmpty { Text(c.t("索引版本：", "Index version: ") + s.version) }
                    }.font(.caption).foregroundStyle(.secondary)
                    if item.source == "ToolUniverse" {
                        Label(c.t("外部条目 · 仅供查看", "External entry · Reference only"), systemImage: "eye")
                            .font(.callout)
                    }
                    HStack {
                        Button(c.t("复制标识", "Copy ID")) { s.copy(item, signature: false) }
                        Button(c.t("复制参数列表", "Copy fields")) { s.copy(item, signature: true) }
                    }
                    Divider()
                    Text(c.t("参数字段", "Parameter fields")).font(.headline)
                    let fields = item.parameters
                    if fields.isEmpty {
                        Text(c.t("没有可展示的参数字段。", "No parameter fields are shown.")).foregroundStyle(.secondary)
                    }
                    ForEach(fields, id: \.self) { field in
                        HStack {
                            Text(verbatim: field.name).font(.body.monospaced())
                            Spacer()
                            Text(verbatim: field.type).font(.caption.monospaced())
                            Text(field.required ? c.t("必填", "Required") : c.t("可选", "Optional"))
                                .font(.caption).foregroundStyle(.secondary)
                        }.padding(.vertical, 4)
                    }
                    if validFingerprint(item.fingerprint) {
                        Text(c.t("参数指纹 · SHA-256", "Signature fingerprint · SHA-256"))
                            .font(.caption).foregroundStyle(.secondary)
                        Text(verbatim: item.fingerprint).font(.caption.monospaced()).textSelection(.enabled)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(18)
            }.background(DesignTokens.cardBackground)
        } else {
            ContentUnavailableView(c.t("选择一个工具条目", "Select a tool entry"), systemImage: "doc.text")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 5) {
            if !s.problem.isEmpty {
                HStack {
                    Label(problemLabel, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(DesignTokens.statusError)
                    Spacer()
                    Button { s.dismissProblem() } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(c.t("关闭错误提示", "Dismiss error"))
                }
            }
            if let feedback = s.feedback {
                HStack {
                    Text(feedbackLabel(feedback)).foregroundStyle(s.copyFailed ? DesignTokens.statusError : Color.secondary)
                    Spacer()
                    Button { s.dismissFeedback() } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(c.t("关闭提示", "Dismiss notice"))
                }
            }
            if CatalogBundleCopy.available(Bundle.main.resourceURL) {
                Menu {
                    Button(c.t("复制 CLI 查目录命令", "Copy CLI catalog command")) {
                        s.copyBundledCatalog(.cliList)
                    }
                    Button(c.t("复制只读 MCP 配置", "Copy read-only MCP configuration")) {
                        s.copyBundledCatalog(.mcpConfig)
                    }
                } label: {
                    Label(c.t("命令行与 MCP", "CLI and MCP"), systemImage: "doc.on.clipboard")
                }
                .menuStyle(.borderlessButton)
                .controlSize(.small)
            }
            HStack {
                Text(c.t("显示 \(s.matches.count) / \(s.total) 条说明", "Showing \(s.matches.count) of \(s.total) reference entries"))
                Spacer()
                Text(c.t("目录不安装或执行任何工具", "The catalog never installs or runs tools"))
            }.foregroundStyle(.secondary)
        }.font(.caption).padding(.horizontal, 14).padding(.vertical, 8)
    }

    private var problemLabel: String {
        switch s.problem {
        case "timeout": return c.t("读取超时，原目录已保留。请重试。", "Import timed out. Your catalog was kept. Try again.")
        case "external_empty": return c.t("文件没有可展示的条目，原目录保留。",
                                        "No entries found. The previous catalog was kept.")
        case "external": return c.t("无法导入这份 JSON，原目录保留。",
                                  "Could not import this JSON. The previous catalog was kept.")
        case "duplicate": return c.t("目录含重复标识，未替换当前目录。",
                                   "Duplicate identifiers. The current catalog was not replaced.")
        default: return c.t("无法读取内置目录，请重试。", "Could not load the built-in catalog. Try again.")
        }
    }

    private func feedbackLabel(_ value: String) -> String {
        switch value {
        case "imported": return c.t("外部目录已读取，仅供查看。", "External catalog loaded for reference only.")
        case "removed": return c.t("已返回内置目录。", "Showing the built-in catalog.")
        case "bundle_unavailable": return c.t("此安装包没有可用的本地命令。", "This app bundle has no usable local launchers.")
        case "copied": return c.t("已复制到本机剪贴板，未发送。", "Copied to this Mac’s clipboard. Nothing was sent.")
        default: return c.t("未能复制到剪贴板。", "Could not copy to the clipboard.")
        }
    }

    private func categoryTitle(_ id: String) -> String {
        switch id {
        case "workspace": return c.t("工作区", "Workspace")
        case "files": return c.t("文件", "Files")
        case "analysis": return c.t("分析", "Analysis")
        case "reports": return c.t("报告", "Reports")
        case "utilities": return c.t("实用工具", "Utilities")
        case "external": return c.t("外部参考", "External reference")
        default: return id
        }
    }

    private func title(_ item: ToolIndexEntry) -> String { s.title(item, language: c.lang) }

    private func validFingerprint(_ value: String) -> Bool {
        value.utf8.count == 64 && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }
}

@MainActor extension Desktop {
    func runCatalogSmoke() async throws {
        func check(_ success: Bool, _ label: String) throws {
            if !success { throw AppError(text: "Tool catalog check failed · " + label) }
        }
        let suite = "org.openmollab.tests.catalog.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else { throw AppError(text: "Missing defaults") }
        defer { defaults.removePersistentDomain(forName: suite) }
        let catalog = ToolCatalogState(defaults: defaults)
        await catalog.load()
        try check(catalog.total == 107 && catalog.matches.count == 107, "full local inventory")
        catalog.query = "项目列表"
        guard let row = catalog.entry, row.name == "list_projects" else { throw AppError(text: "Missing project listing") }
        catalog.toggleFavorite(row)
        let offline = ToolCatalogState(defaults: defaults)
        await offline.loadOnce()
        offline.favoritesOnly = true
        try check(offline.entry == row && offline.matches.count == 1, "favorite round trip")
        catalog.query = "备份"
        try check(catalog.matches.count == 2, "bilingual search")
        catalog.query = "no.such.entry"
        try check(catalog.entry == nil && catalog.matches.isEmpty, "empty search clears selection")
        let url = root.appendingPathComponent("sample-tools.json")
        let payload = #"[{"name":"format_json","parameter":{"properties":{"text":{"type":"string","default":"private"}},"required":["text"]},"description":"private"}]"#
        try Data(payload.utf8).write(to: url)
        await catalog.load(external: url)
        guard let imported = catalog.entry else { throw AppError(text: "Import did not select an entry · \(catalog.problem)") }
        try check(imported.name == "tu.format_json" && catalog.total == 108 && catalog.matches.count == 1, "external namespace")
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        catalog.copy(imported, signature: true, to: board)
        try check(board.string(forType: .string) == "tu.format_json\ntext: string [required]", "only projected metadata")
        catalog.copy(imported, signature: false, to: board)
        try check(board.string(forType: .string) == "tu.format_json", "identifier copy")
        let fixtureResources = root
            .appendingPathComponent("Catalog fixtures \(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("App's Resources", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: fixtureResources.deletingLastPathComponent()) }
        for relative in ["bin/openmollab-local", "bin/openmollab-mcp", "PythonRuntime/bin/python3.13"] {
            let url = fixtureResources.appendingPathComponent(relative)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            try Data().write(to: url)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
        }
        catalog.copyBundledCatalog(.cliList, resources: fixtureResources, to: board)
        let fixtureParent = fixtureResources.deletingLastPathComponent().path
            .replacingOccurrences(of: "'", with: #"'\''"#)
        let expectedCLI = "'" + fixtureParent + #"/App'\''s Resources/bin/openmollab-local' tools list"#
        try check(!catalog.copyFailed && board.string(forType: .string) == expectedCLI, "bundled CLI clipboard")
        catalog.copyBundledCatalog(.mcpConfig, resources: fixtureResources, to: board)
        guard let mcpText = board.string(forType: .string), let mcpBytes = mcpText.data(using: .utf8),
              let mcpObject = try JSONSerialization.jsonObject(with: mcpBytes) as? [String: Any],
              let servers = mcpObject["mcpServers"] as? [String: [String: Any]],
              let entry = servers["openmollab-catalog"] else {
            throw AppError(text: "Tool catalog check failed · MCP clipboard JSON")
        }
        try check(!catalog.copyFailed && mcpObject.count == 1 && servers.count == 1 && entry.count == 2
                  && (entry["args"] as? [String]) == ["--compact"]
                  && (entry["command"] as? String) == fixtureResources.appendingPathComponent("bin/openmollab-mcp").path,
                  "bundled MCP clipboard")
        let fixtureRuntime = fixtureResources.appendingPathComponent("PythonRuntime/bin/python3.13")
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: fixtureRuntime.path)
        catalog.copyBundledCatalog(.cliList, resources: fixtureResources, to: board)
        try check(catalog.copyFailed && board.string(forType: .string) == mcpText,
                  "missing executable leaves clipboard intact")
        catalog.dismissFeedback()
        try Data("[]".utf8).write(to: url)
        await catalog.load(external: url)
        try check(!catalog.problem.isEmpty && catalog.entry == imported, "malformed import retains prior catalog")
        if let fixture = ProcessInfo.processInfo.environment["OPENMOLLAB_TOOLUNIVERSE_FIXTURE"] {
            await catalog.load(external: URL(fileURLWithPath: fixture))
            try check(catalog.matches.count == 4 && catalog.problem.isEmpty, "ToolUniverse compact mode file")
        }
        guard let demo = CatalogExamples.tools else { throw AppError(text: "ToolUniverse example missing") }
        await catalog.load(external: demo)
        try check(catalog.matches.count == 4 && catalog.selectedName == "tu.list_tools" && catalog.total == 111, "bundled example")
        let capture = CommandLine.arguments.contains("--capture-paper-views")
        let previousLanguage = client.lang
        defer { client.lang = previousLanguage }
        let panel = ToolCatalogView(c: client, s: catalog, close: {})
        if capture {
            client.lang = .en
            try await capturePanel(panel, "tools-external", compact: true)
            try await capturePanel(panel, "tools-sample-en")
            client.lang = .zh
            try await capturePanel(panel, "tools-sample-zh")
        }
        await catalog.load()
        catalog.resetFilters()
        catalog.dismissFeedback()
        try check(!catalog.hasExternal && catalog.total == 107 && catalog.problem.isEmpty, "remove external")
        catalog.category = "workspace"
        catalog.selectedName = "search_workspace"
        try check(catalog.entry?.name == "search_workspace", "keyboard selection")
        if capture {
            client.lang = .en
            try await capturePanel(panel, "tools-en")
            client.lang = .zh
            try await capturePanel(panel, "tools-zh")
        }
    }
}
