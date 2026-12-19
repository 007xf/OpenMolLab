import AppKit
import SwiftUI
import UniformTypeIdentifiers

enum PaperSection: String, CaseIterable, Identifiable {
    case catalog, pdf, notes, literature
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .catalog: return lang.paper("猜想目录", "Conjectures")
        case .pdf: return lang.paper("论文阅读", "PDF reader")
        case .notes: return lang.paper("阅读笔记", "Notes")
        case .literature: return lang.paper("查文献", "References")
        }
    }
}

enum PaperFilter: String, CaseIterable, Identifiable {
    case all, related, reading, conjectures, findings, figures
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .all: return lang.paper("全部条目", "All entries")
        case .related: return lang.paper("相关数据类型", "Related data types")
        case .reading: return lang.paper("仅阅读", "Reading only")
        case .conjectures: return lang.paper("待验证猜想", "Conjectures")
        case .findings: return lang.paper("已有发现", "Findings")
        case .figures: return lang.paper("论文图示", "Paper figures")
        }
    }
    func includes(_ row: Conjecture) -> Bool {
        switch self {
        case .all: return true
        case .related: return row.hasRelatedData
        case .reading: return !row.hasRelatedData
        case .conjectures: return !row.isFinding
        case .findings: return row.isFinding
        case .figures: return row.page != nil
        }
    }
}

struct PaperJump: Equatable {
    let id = UUID()
    let page: Int
    var highlight: String = ""
}

@MainActor final class PaperAssistantState: ObservableObject {
    @Published var lang: AppLang = .en {
        didSet { if oldValue != lang { preview = nil } }
    }
    let literature = LiteratureState()
    @Published var section: PaperSection = .catalog
    @Published var mode: PaperReadingMode = .evidence
    @Published private(set) var catalog: PaperCatalog?
    @Published var chapter = 0 { didSet { filterCatalog() } }
    @Published var filter: PaperFilter = .all { didSet { filterCatalog() } }
    @Published var query = "" { didSet { filterCatalog() } }
    @Published private(set) var matches: [Conjecture] = []
    @Published var entryID: Int?
    @Published private(set) var records: [PaperRecord] = []
    @Published private(set) var document: PaperDocument?
    @Published var search = ""
    @Published private(set) var submittedSearch = ""
    @Published private(set) var sourcePage: Int?
    @Published private(set) var sourceFigure: String?
    @Published private(set) var hits: [PaperExcerpt] = []
    @Published private(set) var chosen: Set<Int> = []
    @Published var jump = PaperJump(page: 1)
    @Published var currentPage = 1
    @Published private(set) var notes: [PaperNote] = []
    @Published var noteID: String?
    @Published var preview: PaperRequest?
    @Published private(set) var loading = false
    @Published var error: PaperError?
    @Published var message: (String, String)?
    private struct DraftKey: Hashable {
        let workspace: URL
        let project: String
        let target: String
    }

    static let memoLimit = 6000
    @Published private var memos: [DraftKey: String] = [:]
    @Published var recordFilter = ""
    @Published var noteFilter = "" { didSet { if oldValue != noteFilter { noteID = nil } } }
    @Published var libraryExpanded = false
    @Published private(set) var skippedDocuments = 0
    @Published private(set) var skippedNotes = 0
    @Published private(set) var unqueuedCatalogCount = 0
    private(set) var library: PaperLibrary?
    private var session = UUID()
    private var workspaceLang: AppLang?
    private var documentWorker: Task<PaperDocument, Error>?

    var entry: Conjecture? { matches.first { $0.id == entryID } ?? matches.first }
    var visibleRecords: [PaperRecord] {
        let query = recordFilter.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return records }
        let titleAlias = "Anthropic paper · Claude Conjectures · Genome Gazing · Anthropic 论文 · 猜想"
        return records.filter { $0.title.localizedStandardContains(query)
            || ($0.isCollectionPaper && titleAlias.localizedStandardContains(query)) }
    }
    var visibleNotes: [PaperNote] {
        let query = noteFilter.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return notes }
        return notes.filter { $0.title.localizedStandardContains(query) || $0.markdown.localizedStandardContains(query) }
    }
    var note: PaperNote? {
        let available = visibleNotes
        return available.first { $0.id == noteID } ?? available.first
    }

    func noteUnqueuedCatalogs(_ count: Int) { unqueuedCatalogCount += count }
    func dismissUnqueuedCatalogs() { unqueuedCatalogCount = 0 }
    var bundled: URL? { Bundle.main.url(forResource: "Claude-Conjectures", withExtension: "omlpapers") }
    var paperOnDisk: Bool { records.contains(where: \.isCollectionPaper) }
    var reading: PaperReading? {
        switch section {
        case .catalog:
            guard let entry else { return nil }
            return PaperReading(item: entry, lang: lang)
        case .pdf:
            guard let record = document?.record else { return nil }
            let selected = hits.filter { chosen.contains($0.page) }
            guard !selected.isEmpty else { return nil }
            return PaperReading(record: record, excerpts: selected, lang: lang)
        case .notes, .literature:
            return nil
        }
    }

    func t(_ zh: String, _ en: String) -> String { lang.paper(zh, en) }

    func prepare(workspace: URL, project: String, lang: AppLang) {
        let base = workspace.appendingPathComponent("paper-reader-v1", isDirectory: true)
        if let library, library.project == project && library.base == base {
            if workspaceLang != lang {
                workspaceLang = lang
                self.lang = lang
            }
            return
        }
        documentWorker?.cancel()
        documentWorker = nil
        session = UUID()
        literature.reset()
        workspaceLang = lang
        self.lang = lang
        library = nil
        document = nil
        records = []
        notes = []
        recordFilter = ""
        noteFilter = ""
        libraryExpanded = false
        skippedDocuments = 0
        skippedNotes = 0
        error = nil
        message = nil
        loading = false
        preview = nil
        section = .catalog
        noteID = nil
        search = ""
        submittedSearch = ""
        sourcePage = nil
        sourceFigure = nil
        hits = []
        chosen.removeAll()
        currentPage = 1
        jump = PaperJump(page: 1)
        catalog = nil
        resetFilters()
        do {
            library = try PaperLibrary(workspace: workspace, project: project)
        } catch { report(error) }
        guard let library else { return }
        do { try reloadRecords(in: library) } catch { report(error) }
        do { try reloadNotes(in: library) } catch { report(error) }
        do {
            catalog = try library.savedCatalog()
            filterCatalog()
        } catch { report(error) }
    }

    private func reloadRecords(in library: PaperLibrary) throws {
        let result = try PaperRecord.scan(in: library.documents)
        records = result.records
        skippedDocuments = result.skipped
    }

    private func reloadNotes(in library: PaperLibrary) throws {
        let result = try PaperNote.scan(in: library.notes)
        notes = result.notes
        skippedNotes = result.skipped
    }

    private func report(_ issue: Error) {
        message = nil
        error = (issue as? PaperError) ?? PaperError("操作未完成，请检查本地文件与可用空间。", "Check the local file and available storage.")
    }

    private func inform(_ zh: String, _ en: String) {
        error = nil
        message = (zh, en)
    }

    func resetFilters() {
        chapter = 0
        filter = .all
        query = ""
    }

    private func filterCatalog() {
        matches = (catalog?.entries ?? []).filter {
            (chapter == 0 || $0.chapter == chapter) && filter.includes($0) && $0.matches(query)
        }
        if !matches.contains(where: { $0.id == entryID }) { entryID = matches.first?.id }
    }

    func showEntry(_ id: Int) {
        resetFilters()
        entryID = id
        section = .catalog
    }

    func importPack(_ url: URL) {
        guard let library else { report(PaperError.unreadable); return }
        do {
            let (book, installed) = try PaperCatalog.install(url, to: library.base)
            catalog = book
            resetFilters()
            preview = nil
            section = .catalog
            inform(installed ? "已导入 \(book.entries.count) 条双语导读。" : "已打开同一份猜想包，无重复条目。",
                   installed ? "Imported \(book.entries.count) bilingual entries." : "Reopened the verified catalog without duplicates.")
        } catch { report(error) }
    }

    func choose() {
        guard !loading, preview == nil else { return }
        let ticket = session
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, UTType(filenameExtension: "omlpapers") ?? .json]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.resolvesAliases = true
        panel.message = t("选择猜想包或 PDF。PDF 会复制到当前项目的本地阅读库。",
                          "Choose a catalog or PDF. PDFs are copied into the current local reading library.")
        guard panel.runModal() == .OK, ticket == session, let url = panel.url, url.isFileURL else { return }
        switch url.pathExtension.lowercased() {
        case "pdf": openPDF(url: url)
        case "omlpapers": importPack(url)
        default: report(PaperError.invalid)
        }
    }

    func showCollectionPaper(page: Int? = nil, figure: String? = nil) {
        if let record = records.first(where: \.isCollectionPaper) {
            reopen(record, page: page, figure: figure)
        } else {
            openPDF(url: nil, expected: PaperCatalog.paperSHA, page: page, figure: figure)
        }
    }

    func reopen(_ record: PaperRecord, page: Int? = nil, figure: String? = nil) {
        guard !loading else { return }
        if document?.record.id == record.id {
            section = .pdf
            if let page { openPassage(page, figure: figure) }
            else {
                search = ""
                runSearch(jumpToFirst: false)
                go(1)
            }
            return
        }
        guard let library else { return }
        do { openPDF(url: try record.source(in: library.documents), expected: record.id, page: page, figure: figure) }
        catch { report(error) }
    }

    private func openPassage(_ page: Int, figure: String?) {
        guard let document, (1...document.record.pages).contains(page) else {
            report(PaperError("找不到引用页，请核对原文。", "The cited page is unavailable. Check the original PDF."))
            return
        }
        go(page)
        showPagePassage(figure: figure)
    }

    /// A nil URL is reserved for the explicit, labeled download button.
    func openPDF(url: URL?, expected: String? = nil, page: Int? = nil, figure: String? = nil) {
        guard let library, !loading else { return }
        let ticket = session
        preview = nil
        loading = true
        error = nil
        message = nil
        let worker = Task.detached(priority: .userInitiated) {
            try Task.checkCancellation()
            if let url {
                return try PaperDocument.load(url, in: library.documents, expected: expected)
            }
            guard expected == PaperCatalog.paperSHA else { throw PaperError.invalid }
            let data = try await PaperDownload.fetch()
            try Task.checkCancellation()
            return try PaperDocument.load(data, filename: PaperCatalog.paperTitle, in: library.documents, expected: expected)
        }
        documentWorker = worker
        Task {
            defer {
                if ticket == session {
                    documentWorker = nil
                    loading = false
                }
            }
            do {
                let result = try await worker.value
                guard ticket == session else { return }
                document = result
                search = ""
                runSearch(jumpToFirst: false)
                go(1)
                section = .pdf
                inform("已在本机打开 \(result.record.pages) 页 PDF。", "Opened \(result.record.pages) PDF pages locally.")
                if let page { openPassage(page, figure: figure) }
                do { try reloadRecords(in: library) } catch { report(error) }
            } catch {
                guard ticket == session, !(error is CancellationError) else { return }
                if url == nil && !(error is PaperError) {
                    report(PaperError("下载失败，可在官网获取 PDF 后导入。", "Download failed. Try importing the PDF from the source site."))
                } else { report(error) }
            }
        }
    }

    func go(_ page: Int, highlight: String = "") {
        guard let count = document?.record.pages, (1...count).contains(page) else { return }
        jump = PaperJump(page: page, highlight: highlight)
        currentPage = page
    }

    func showPagePassage(figure: String? = nil) {
        preview = nil
        error = nil
        search = ""
        submittedSearch = ""
        sourcePage = currentPage
        sourceFigure = figure
        hits = document?.passage(on: currentPage, panel: figure).map { [$0] } ?? []
        chosen = Set(hits.map(\.page))
    }

    func runSearch(jumpToFirst: Bool = true) {
        let q = search.trimmingCharacters(in: .whitespacesAndNewlines)
        guard q.unicodeScalars.prefix(129).count <= 128 else {
            report(PaperError("检索词请限制在 128 个字符内。", "Use up to 128 characters in a query."))
            return
        }
        preview = nil
        error = nil
        submittedSearch = q
        sourcePage = nil
        sourceFigure = nil
        hits = document?.excerpts(q, limit: 16) ?? []
        chosen = Set(hits.prefix(4).map(\.page))
        if jumpToFirst, let first = hits.first { go(first.page, highlight: first.text) }
    }

    func toggle(_ hit: PaperExcerpt) {
        if chosen.contains(hit.page) { chosen.remove(hit.page) }
        else if chosen.count < 4 { chosen.insert(hit.page) }
        else { report(PaperError("最多选 4 条，请先取消一条。", "Select up to 4 passages. Deselect one first.")); return }
        preview = nil
        error = nil
    }

    func memo(_ item: PaperReading) -> Binding<String> {
        guard let library else { return .constant("") }
        let target = item.document.map { "pdf:\($0)" } ?? "entry:\(item.entry ?? 0)"
        let key = DraftKey(workspace: library.base.standardizedFileURL, project: library.project, target: target)
        return Binding(get: { self.memos[key] ?? "" }, set: { self.memos[key] = $0 })
    }

    func memoCount(_ item: PaperReading) -> Int { memo(item).wrappedValue.unicodeScalars.count }

    func memoFits(_ item: PaperReading) -> Bool { memoCount(item) <= Self.memoLimit }

    private func validateMemo(_ item: PaperReading) -> Bool {
        guard memoFits(item) else {
            report(PaperError("批注超过 6,000 字符；请先缩短，草稿已保留。",
                              "The note exceeds 6,000 characters. Shorten it first; your draft is kept."))
            return false
        }
        return true
    }

    func review(_ item: PaperReading) {
        guard !loading else { return }
        error = nil
        message = nil
        preview = PaperRequest(lang, mode: mode, material: item.material)
    }

    func copyPreview(to pasteboard: NSPasteboard = .general) {
        copyPreview { text in
            pasteboard.prepareForNewContents(with: .currentHostOnly)
            return pasteboard.setString(text, forType: .string)
        }
    }

    func copyPreview(using write: (String) -> Bool) {
        guard let request = preview, let item = reading, !loading,
              request.text == PaperRequest(lang, mode: mode, material: item.material).text else {
            preview = nil
            report(PaperError("所选材料已变，请重新预览。", "The selection changed. Preview it again."))
            return
        }
        guard write(request.text) else {
            report(PaperError("无法复制到剪贴板。", "Could not copy to the clipboard."))
            return
        }
        preview = nil
        inform("提示词已复制，未发送。", "Prompt copied. Nothing was sent.")
    }

    private func draft(_ item: PaperReading) -> PaperNote {
        item.note(lang, mode: mode, memo: memo(item).wrappedValue)
    }

    func save(_ item: PaperReading) {
        guard let library, validateMemo(item) else { return }
        do {
            let note = draft(item)
            try note.save(to: library.notes)
            try reloadNotes(in: library)
            noteFilter = ""
            noteID = note.id
            inform("已保存到本地阅读笔记。", "Saved to local reading notes.")
        } catch { report(error) }
    }

    func exportDraft(_ item: PaperReading) {
        guard validateMemo(item) else { return }
        export(draft(item))
    }

    func export(_ item: PaperNote) {
        let ticket = session
        let panel = NSSavePanel()
        panel.nameFieldStringValue = t("01 阅读笔记.md", "01 Reading note.md")
        panel.allowedContentTypes = [UTType(filenameExtension: "md") ?? .plainText]
        guard panel.runModal() == .OK, ticket == session, let url = panel.url, url.isFileURL else { return }
        do {
            try item.markdown.write(to: url, atomically: true, encoding: .utf8)
            inform("已导出 Markdown。", "Exported Markdown.")
        } catch { report(error) }
    }

    func openSource(of note: PaperNote) {
        if let id = note.entry, catalog?.entries.contains(where: { $0.id == id }) == true {
            showEntry(id)
        } else if let record = records.first(where: { $0.id == note.document }),
                  let page = note.page, page > 0, page <= record.pages {
            reopen(record, page: page)
        } else { report(PaperError("找不到原始资料或引用页，请核对来源。", "The source or cited page is unavailable. Check the original.")) }
    }
}

@MainActor extension Client {
    func showPaperReader() {
        guard ready, let workspaceRoot, !hasBlockingSheetOpen || nav.showPaperAssistant else { return }
        paperState.prepare(workspace: workspaceRoot, project: pid, lang: lang)
        nav.showPaperAssistant = true
    }

    func queueCatalogs(_ urls: [URL]) {
        var seen = Set(pendingCatalogs)
        var dropped = 0
        for url in urls where url.isFileURL && url.pathExtension.lowercased() == "omlpapers" {
            guard seen.insert(url).inserted else { continue }
            if pendingCatalogs.count < 8 { pendingCatalogs.append(url) }
            else { dropped += 1 }
        }
        if dropped > 0 { paperState.noteUnqueuedCatalogs(dropped) }
        receivePendingCatalogs()
    }

    func receivePendingCatalogs() {
        guard ready, workspaceRoot != nil, !pendingCatalogs.isEmpty,
              !hasBlockingSheetOpen || nav.showPaperAssistant,
              !paperState.loading, paperState.preview == nil else { return }
        showPaperReader()
        while nav.showPaperAssistant, !paperState.loading,
              paperState.preview == nil, !pendingCatalogs.isEmpty {
            paperState.importPack(pendingCatalogs.removeFirst())
        }
    }
}
