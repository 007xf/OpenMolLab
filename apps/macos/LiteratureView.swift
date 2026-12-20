import AppKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor final class LiteratureState: ObservableObject {
    @Published var query = ""
    @Published var provider = "both"
    @Published var onlineQuery = ""
    @Published private(set) var page: ReferencePage?
    @Published var selectedID: String?
    @Published private(set) var loading = false
    @Published private(set) var problem: String?
    @Published private(set) var notice: String?
    @Published private(set) var pageProvider: String?
    @Published private(set) var fileCount = 0

    static let pageSize = LiteratureLoader.pageSize
    static let queryLimit = 200
    private static let providers: Set<String> = ["both", "crossref", "europepmc"]
    private var files: [URL] = []
    private var activeLocalQuery = ""
    private var ticket = UUID()
    private var displayedTicket = UUID()
    private var request: Task<ReferencePage, Error>?

    init() {}

    var selected: ReferenceRecord? {
        page?.records.first(where: { $0.id == selectedID })
    }
    var localQueryIsValid: Bool { query.unicodeScalars.count <= Self.queryLimit }
    var onlineQueryIsValid: Bool {
        onlineQuery.unicodeScalars.count <= Self.queryLimit
            && !onlineQuery.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && Self.providers.contains(provider)
    }

    func reset() {
        request?.cancel()
        request = nil
        ticket = UUID()
        displayedTicket = UUID()
        query = ""
        onlineQuery = ""
        provider = "both"
        page = nil
        selectedID = nil
        loading = false
        problem = nil
        notice = nil
        pageProvider = nil
        fileCount = 0
        files = []
        activeLocalQuery = ""
    }

    func load(files candidate: [URL]) async {
        guard !loading else { return }
        guard (1...8).contains(candidate.count), candidate.allSatisfy({
            $0.isFileURL && ($0.host ?? "").isEmpty && $0.pathExtension.lowercased() == "json"
        }) else {
            problem = "files"
            notice = nil
            return
        }
        var unique: Set<URL> = []
        let chosen = candidate.filter { unique.insert($0).inserted }
        await perform(query: "", files: chosen, provider: nil, offset: 0, replacingFiles: true)
    }

    func filterLocal(offset: Int = 0) async {
        await localSearch(query, offset: offset)
    }

    func clearLocalQuery() async {
        guard !loading else { return }
        query = ""
        if !files.isEmpty { await filterLocal() }
    }

    func movePage(forward: Bool) async {
        guard let page, pageProvider == nil, !loading, !files.isEmpty else { return }
        if forward {
            guard page.hasMore else { return }
            await localSearch(activeLocalQuery, offset: page.offset + Self.pageSize)
        } else {
            guard page.offset > 0 else { return }
            await localSearch(activeLocalQuery, offset: max(0, page.offset - Self.pageSize))
        }
    }

    private func localSearch(_ term: String, offset: Int) async {
        guard !loading else { return }
        guard !files.isEmpty, offset >= 0, term.unicodeScalars.count <= Self.queryLimit else {
            problem = files.isEmpty ? "files" : "query"
            notice = nil
            return
        }
        await perform(query: term, files: files, provider: nil, offset: offset)
    }

    // Only called by the explicit public-search button. Do not connect this to typing,
    // a default button, local search, file loading, project switching or pagination.
    func searchPublic() async {
        guard !loading else { return }
        guard onlineQueryIsValid else {
            problem = "query"
            notice = nil
            return
        }
        let term = onlineQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        await perform(query: term, files: [], provider: provider, offset: 0)
    }

    private func perform(
        query term: String, files source: [URL], provider chosen: String?, offset: Int,
        replacingFiles: Bool = false
    ) async {
        guard !loading else { return }
        ticket = UUID()
        let current = ticket
        loading = true
        problem = nil
        notice = nil
        let worker = Task {
            try await LiteratureLoader.search(query: term, files: source, provider: chosen, offset: offset)
        }
        request = worker
        defer {
            if current == ticket {
                request = nil
                loading = false
            }
        }
        do {
            let result = try await worker.value
            guard current == ticket, !Task.isCancelled else { return }
            guard result.schema == "openmollab.references/v1", result.offset == offset,
                  result.total >= 0, result.records.count <= Self.pageSize,
                  Set(result.records.map(\.id)).count == result.records.count else {
                problem = "result"
                return
            }
            if replacingFiles {
                files = source
                fileCount = source.count
                query = ""
            }
            if chosen == nil { activeLocalQuery = term }
            page = result
            pageProvider = chosen
            displayedTicket = current
            if !result.records.contains(where: { $0.id == selectedID }) {
                selectedID = result.records.first?.id
            }
        } catch {
            guard current == ticket, !Task.isCancelled, !(error is CancellationError) else { return }
            if case CatalogProcess.Failure.timedOut = error {
                problem = "timeout"
            } else {
                problem = chosen == nil ? "local" : "online"
            }
        }
    }

    func chooseFiles() async {
        guard !loading else { return }
        let current = ticket
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = true
        panel.resolvesAliases = false
        guard panel.runModal() == .OK, current == ticket else { return }
        await load(files: panel.urls)
    }

    func packData(_ page: ReferencePage, title: String? = nil) throws -> Data {
        guard let first = page.records.first else { throw PaperError.invalid }
        let prefix = String(first.title.unicodeScalars.prefix(48))
        let name = title ?? (page.records.count == 1 ? prefix : prefix + " · \(page.records.count)")
        let entries = page.records.map { row in
            let otherIDs = [row.pmid.map { "PMID " + $0 }, row.arxivID.map { "arXiv " + $0 }]
                .compactMap { $0 }.joined(separator: " · ")
            let citation = [row.citation, otherIDs].filter { !$0.isEmpty }.joined(separator: "\n")
            return PaperPack.Entry(title: row.title, citation: citation, doi: row.doi)
        }
        return try PaperPack.encode(title: name, entries: entries)
    }

    func addPage(_ receive: (Data) -> Void) {
        guard !loading, let page else { return }
        do {
            let bytes = try packData(page)
            dismissFeedback()
            receive(bytes)
        } catch { notice = nil; problem = "pack" }
    }

    func exportPage(title: String, paperPack: Bool = false) {
        guard !loading, let page else { return }
        let shown = displayedTicket
        let panel = NSSavePanel()
        panel.allowedContentTypes = paperPack ? [UTType(filenameExtension: "omlpapers") ?? .json] : [.json]
        panel.nameFieldStringValue = paperPack ? "OpenMolLab-References.omlpapers" : "OpenMolLab-References.json"
        panel.message = title
        guard panel.runModal() == .OK, displayedTicket == shown, !loading,
              let url = panel.url, url.isFileURL else { return }
        guard !files.contains(where: { $0.resolvingSymlinksInPath() == url.resolvingSymlinksInPath() }) else {
            notice = nil
            problem = "overwrite"
            return
        }
        do {
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
            let bytes = try paperPack ? packData(page, title: url.deletingPathExtension().lastPathComponent) : encoder.encode(page)
            try bytes.write(to: url, options: .atomic)
            problem = nil
            notice = "saved"
        } catch {
            notice = nil
            problem = paperPack ? "pack" : "export"
        }
    }

    func copyCitation(to pasteboard: NSPasteboard = .general) {
        guard let selected, !selected.citation.isEmpty else { return }
        pasteboard.prepareForNewContents(with: .currentHostOnly)
        if pasteboard.setString(selected.citation, forType: .string) {
            problem = nil
            notice = "copied"
        } else {
            notice = nil
            problem = "copy"
        }
    }

    func trustedLink(for item: ReferenceRecord) -> URL? {
        guard let url = item.trustedLink, url.scheme?.lowercased() == "https",
              let host = url.host?.lowercased(),
              ["doi.org", "pubmed.ncbi.nlm.nih.gov", "arxiv.org"].contains(host),
              url.user == nil, url.password == nil, url.port == nil,
              url.query == nil, url.fragment == nil else { return nil }
        if host == "arxiv.org" && !url.path.hasPrefix("/abs/") { return nil }
        return url
    }

    func openSelectedLink() {
        guard let selected, let url = trustedLink(for: selected) else { return }
        if !NSWorkspace.shared.open(url) {
            notice = nil
            problem = "link"
        }
    }

    func dismissFeedback() { problem = nil; notice = nil }
}

@MainActor struct LiteratureView: View {
    @ObservedObject var s: LiteratureState
    let lang: AppLang
    let addPack: (Data) -> Void

    var body: some View {
        VStack(spacing: 0) {
            controls
            Divider()
            if let page = s.page, !page.records.isEmpty {
                HSplitView {
                    results(page).frame(minWidth: 290, idealWidth: 340, maxWidth: 445, maxHeight: .infinity)
                    details.frame(minWidth: 375, maxWidth: .infinity, maxHeight: .infinity)
                }
            } else {
                empty
            }
            Divider()
            footer
        }.background(DesignTokens.windowBackground).tint(DesignTokens.brandTeal)
    }

    private func t(_ zh: String, _ en: String) -> String { lang.paper(zh, en) }

    private var controls: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Label(t("本地题录", "Local records"), systemImage: "tray")
                    .font(.headline).foregroundStyle(DesignTokens.brandTealInk)
                Text(t("\(s.fileCount) 个文件", s.fileCount == 1 ? "1 file" : "\(s.fileCount) files"))
                    .font(.caption).foregroundStyle(.secondary).fixedSize()
                Button(t("导入 JSON…", "Import JSON…")) { Task { await s.chooseFiles() } }.disabled(s.loading)
                TextField(t("离线筛选题名、作者或 DOI", "Filter titles, authors or DOI offline"), text: $s.query)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { if s.localQueryIsValid && s.fileCount > 0 { Task { await s.filterLocal() } } }
                Button(t("离线查找", "Find offline")) { Task { await s.filterLocal() } }
                    .disabled(s.loading || s.fileCount == 0 || !s.localQueryIsValid)
                Button(t("清空", "Clear")) { Task { await s.clearLocalQuery() } }
                    .disabled(s.loading || s.query.isEmpty)
                if s.isPresentingResults {
                    Button(t("重置", "Reset")) { s.reset() }
                }
            }
            HStack(spacing: 8) {
                Label(t("公开检索", "Public search"), systemImage: "globe").font(.headline)
                TextField(t("单独输入公开关键词", "Enter a separate public query"), text: $s.onlineQuery)
                    .textFieldStyle(.roundedBorder).onSubmit { }
                Picker(t("公开数据源", "Public providers"), selection: $s.provider) {
                    Text(t("两个来源", "Both providers")).tag("both")
                    Text(verbatim: "Crossref").tag("crossref")
                    Text(verbatim: "Europe PMC").tag("europepmc")
                }.labelsHidden().fixedSize().disabled(s.loading)
                Button(t("联网检索", "Search online")) { Task { await s.searchPublic() } }
                    .buttonStyle(TealTintedButtonStyle()).disabled(s.loading || !s.onlineQueryIsValid)
            }
            Text(t("点击「联网检索」只发送公开关键词给所选数据库。论文、文件和笔记始终留在本机。",
                   "Search online sends only the public query to the selected providers. Your files and notes stay on this Mac."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !s.localQueryIsValid || s.onlineQuery.unicodeScalars.count > LiteratureState.queryLimit {
                Text(t("每个查询最多 200 个 Unicode 字符。", "Each query accepts up to 200 Unicode characters."))
                    .font(.caption).foregroundStyle(DesignTokens.statusError)
            }
        }.padding(.horizontal, 14).padding(.vertical, 8)
    }

    private func results(_ page: ReferencePage) -> some View {
        CatalogSelectionList(rows: page.records, selection: $s.selectedID) { item in
            VStack(alignment: .leading, spacing: 5) {
                Text(verbatim: item.title.isEmpty ? item.id : item.title).font(.headline).lineLimit(2)
                let authors = item.authors.prefix(3).joined(separator: ", ")
                if !authors.isEmpty {
                    Text(verbatim: authors).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Text(verbatim: [item.year, item.venue, item.sources.joined(separator: ", ")]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }.padding(.vertical, 5)
        }
    }

    @ViewBuilder private var details: some View {
        if let item = s.selected {
            ScrollView {
                VStack(alignment: .leading, spacing: 9) {
                    Text(verbatim: item.title.isEmpty ? item.id : item.title)
                        .font(.title3.bold()).textSelection(.enabled)
                    if !item.authors.isEmpty { Text(verbatim: item.authors.joined(separator: "; ")).textSelection(.enabled) }
                    if !item.year.isEmpty || !item.venue.isEmpty {
                        Text(verbatim: [item.year, item.venue].filter { !$0.isEmpty }.joined(separator: " · "))
                            .foregroundStyle(.secondary)
                    }
                    if !item.sources.isEmpty {
                        Text(verbatim: t("来源：", "Sources: ") + item.sources.joined(separator: " · "))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if !item.doi.isEmpty {
                        Text(verbatim: "DOI: " + item.doi).font(.caption.monospaced()).textSelection(.enabled)
                    }
                    HStack {
                        Button(t("复制引用", "Copy citation")) { s.copyCitation() }.disabled(item.citation.isEmpty)
                        if s.trustedLink(for: item) != nil {
                            Button(t("打开原始来源", "Open source link")) { s.openSelectedLink() }
                                .help(t("在浏览器打开记录的可信来源", "Open the record’s trusted source in your browser"))
                        }
                    }
                    if !item.citation.isEmpty {
                        Divider()
                        Text(verbatim: item.citation).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(14)
            }.background(DesignTokens.cardBackground)
        } else {
            ContentUnavailableView(t("选择一条题录", "Select a reference"), systemImage: "quote.bubble")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var empty: some View {
        Group {
            if s.loading && s.page == nil {
                ProgressView(t("正在读取题录…", "Loading bibliographic records…"))
            } else if s.page != nil {
                ContentUnavailableView(t("没有匹配题录", "No matching references"), systemImage: "magnifyingglass",
                                       description: Text(t("试试更短的关键词或清除离线筛选。",
                                                           "Try a shorter query or clear the offline filter.")))
            } else {
                VStack(spacing: 13) {
                    Image(systemName: "books.vertical").font(.system(size: 34)).foregroundStyle(DesignTokens.brandTealInk)
                    Text(t("导入本地题录或检索公开文献", "Import references or search public records"))
                        .font(.title3.bold())
                    Text(t("用 ToolUniverse 论文试一试。两个来源的题录将按 DOI 合并为一条引用。",
                           "Try the ToolUniverse paper. Two records with the same DOI become one citation."))
                        .foregroundStyle(.secondary).multilineTextAlignment(.center)
                    if let demo = CatalogExamples.references {
                        Button(t("打开离线示例", "Try offline example")) { Task { await s.load(files: [demo]) } }
                            .buttonStyle(.borderedProminent)
                    }
                }.padding()
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let problem = s.problem {
                HStack {
                    Label(problemLabel(problem), systemImage: "exclamationmark.triangle")
                        .foregroundStyle(DesignTokens.statusError)
                    Spacer()
                    dismissButton
                }
            }
            if let notice = s.notice {
                HStack {
                    Text(notice == "saved" ? t("已导出当前页。", "Current page exported.")
                         : t("引用已复制到此 Mac。", "Citation copied to this Mac."))
                    Spacer()
                    dismissButton
                }
            }
            if let page = s.page, !page.warnings.isEmpty {
                Label(warnings(page), systemImage: "exclamationmark.circle")
                    .foregroundStyle(DesignTokens.statusWarn)
            }
            HStack(spacing: 10) {
                if s.loading {
                    ProgressView().controlSize(.small)
                    Text(t("正在加载…", "Loading…"))
                }
                if let page = s.page {
                    if s.pageProvider != nil {
                        Text(t("公开结果 · 本页 \(page.records.count) 条", "Public results · \(page.records.count) on this page"))
                    } else {
                        Text(t("离线 · \(page.total) 条", page.total == 1 ? "Offline · 1 record" : "Offline · \(page.total) records"))
                        Button(t("上一页", "Previous")) { Task { await s.movePage(forward: false) } }
                            .disabled(s.loading || page.offset == 0)
                        Button(t("下一页", "Next")) { Task { await s.movePage(forward: true) } }
                            .disabled(s.loading || !page.hasMore)
                    }
                    Spacer()
                    Button(t("将本页加入论文库", "Add page to library")) {
                        s.addPage(addPack)
                    }.buttonStyle(TealTintedButtonStyle()).disabled(s.loading || page.records.isEmpty)
                    Menu(t("导出当前页", "Export page")) {
                        Button(t("论文包 (.omlpapers)…", "Paper pack (.omlpapers)…")) {
                            s.exportPage(title: t("文件名将用作论文包标题。仅保存当前页的题录。",
                                                  "The file name becomes the pack title. Only records on this page are saved."),
                                         paperPack: true)
                        }.disabled(page.records.isEmpty)
                        Button("JSON…") {
                            s.exportPage(title: t("仅保存当前页题录，不包含私人笔记或查询历史。",
                                                  "Save only this page of references, without private notes or query history."))
                        }
                    }.fixedSize().disabled(s.loading)
                } else {
                    Spacer()
                }
            }
        }.font(.caption).padding(.horizontal, 14).padding(.vertical, 7)
    }

    private var dismissButton: some View {
        Button { s.dismissFeedback() } label: { Image(systemName: "xmark.circle.fill") }
            .buttonStyle(.plain).accessibilityLabel(t("关闭提示", "Dismiss notice"))
    }

    private func warnings(_ page: ReferencePage) -> String {
        if s.pageProvider == nil {
            return t("部分本地题录未能读取。", "Some local reference records could not be read.")
        }
        let providers = page.warnings.compactMap { warning -> String? in
            if warning.lowercased().hasPrefix("crossref") { return "Crossref" }
            if warning.lowercased().hasPrefix("europepmc") { return "Europe PMC" }
            return nil
        }
        let names = Array(Set(providers)).sorted().joined(separator: ", ")
        return names.isEmpty
            ? t("部分公开来源不可用，仍显示可用结果。", "Some providers were unavailable; available results are shown.")
            : t("\(names) 暂不可用，仍显示可用结果。", "\(names) unavailable; available results are shown.")
    }

    private func problemLabel(_ code: String) -> String {
        switch code {
        case "files": return t("请选择 1 至 8 个本地 JSON 文件。", "Choose 1–8 local JSON files.")
        case "query": return t("请检查关键词长度或公开数据源。", "Check the query length or public provider.")
        case "timeout": return t("检索超时，原结果已保留。请重试。", "Search timed out. Previous results were kept. Try again.")
        case "online": return t("公开查询失败。若已有结果，仍显示上一页。", "Public search failed. Previous results, if any, are kept.")
        case "local": return t("无法读取这些本地资料。若已有结果，仍显示上一页。", "Could not read the local records. Previous results, if any, are kept.")
        case "overwrite": return t("请选择新文件名，保留导入的题录。", "Choose a different name to preserve the imported records.")
        case "pack": return t("无法创建论文包。请检查题录长度或导出 JSON。", "Could not create the paper pack. Check record lengths or export JSON.")
        case "export": return t("无法导出当前页 JSON。", "Could not export the current page JSON.")
        case "copy": return t("无法复制引用。", "Could not copy the citation.")
        case "link": return t("无法打开原始来源。", "Could not open the source.")
        default: return t("返回的题录格式不符合预期。", "The returned reference page has an unexpected format.")
        }
    }
}

@MainActor private extension LiteratureState {
    var isPresentingResults: Bool { page != nil || fileCount > 0 || loading }
}
