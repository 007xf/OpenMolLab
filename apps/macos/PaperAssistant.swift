import AppKit
import Combine
import SwiftUI
import UniformTypeIdentifiers

enum PaperSection: String, CaseIterable, Identifiable {
    case catalog, pdf, notes, literature
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .catalog: return lang.paper("论文库", "Library")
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
    let filing = PaperFiling()
    private var filingChanges: AnyCancellable?
    @Published private(set) var packs: [PaperPack] = [] { didSet { updatePackResults() } }
    @Published private(set) var matchedPackEntries: [ShelfRow] = []
    @Published private(set) var scanningPacks = false
    @Published private(set) var searchingPacks = false
    @Published private(set) var catalogProblem = false
    private var packReader: Task<(packs: [PaperPack], skipped: Int), Error>?
    private var pickerRequested = false
    private var packSearch: Task<[ShelfRow], Never>?
    private var savedFilters: (PaperFiling.FolderFilter, String?, String?)?
    @Published private(set) var skippedPacks = 0
    @Published private(set) var openedPackID: String? { didSet { updatePackResults() } }
    @Published var shelfQuery = "" { didSet { updatePackResults() } }
    @Published var shelfKind: ShelfKind = .all { didSet { updatePackResults() } }
    @Published var shelfSelection: String?
    @Published var packQuery = ""
    @Published var packSelection: String?

    init() {
        filingChanges = filing.$revision.dropFirst().sink { [weak self] _ in
            self?.filterCatalog()
            self?.updatePackResults()
        }
    }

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
        let search = ShelfSearch(recordFilter, filing)
        return records.filter { search.accepts($0.id) && search.matches($0) }
    }

    var visibleNotes: [PaperNote] {
        let search = ShelfSearch(noteFilter, filing)
        return notes.filter { search.accepts($0.id) && search.matches($0) }
    }

    var note: PaperNote? {
        let available = visibleNotes
        return available.first { $0.id == noteID } ?? available.first
    }

    func noteUnqueuedCatalogs(_ count: Int) { unqueuedCatalogCount += count }
    func dismissUnqueuedCatalogs() { unqueuedCatalogCount = 0 }
    var paperOnDisk: Bool { records.contains(where: \.isCollectionPaper) }
    var reading: PaperReading? {
        switch section {
        case .catalog:
            if let pack = openedPack, let position = selectedPosition {
                return PaperReading(pack: pack, position: position, lang: lang)
            }
            guard openedPackID == PaperCatalog.digest, let entry else { return nil }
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
        pickerRequested = false
        packReader?.cancel()
        packReader = nil
        scanningPacks = false
        catalogProblem = false
        savedFilters = nil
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
        packs = []
        openedPackID = nil
        skippedPacks = 0
        shelfQuery = ""
        shelfKind = .all
        shelfSelection = nil
        packQuery = ""
        packSelection = nil
        filing.reset(for: nil)
        resetFilters()
        do {
            library = try PaperLibrary(workspace: workspace, project: project)
        } catch { report(error) }
        reloadShelf()
    }

    // Called by project changes, Finder imports and manual refresh. A result
    // from an old project can never repopulate a new project's shelf.
    private func scanPacks(in library: PaperLibrary) {
        let scope = library.scope
        guard FileManager.default.fileExists(atPath: scope.appendingPathComponent("packs").path) else {
            packs = []
            skippedPacks = 0
            return
        }
        scanningPacks = true
        let ticket = session
        let worker = Task.detached(priority: .userInitiated) { try PaperPack.scan(in: scope) }
        packReader = worker
        Task { [weak self] in
            let result = await worker.result
            guard let self, ticket == self.session, !worker.isCancelled else { return }
            self.packReader = nil
            switch result {
            case let .success(saved):
                self.packs = saved.packs
                self.skippedPacks = saved.skipped
            case let .failure(issue): self.report(issue)
            }
            self.scanningPacks = false
        }
    }

    func reloadShelf() {
        guard let library, !loading, !scanningPacks, preview == nil else { return }
        error = nil
        message = nil
        savedFilters = nil
        filing.reset(for: library.scope)
        showShelf()
        scanPacks(in: library)
        do { try reloadRecords(in: library) } catch { report(error) }
        do { try reloadNotes(in: library) } catch { report(error) }
        do {
            catalog = try library.savedCatalog()
            catalogProblem = false
        } catch {
            catalog = nil
            catalogProblem = true
            report(error)
        }
        filterCatalog()
    }

    private func updatePackResults() {
        packSearch?.cancel()
        packSearch = nil
        let search = ShelfSearch(shelfQuery, filing)
        guard openedPackID == nil, !packs.isEmpty,
              shelfKind == .entries || (shelfKind == .all && (search.needsFiling || !search.text.isEmpty)) else {
            if searchingPacks { searchingPacks = false }
            if !matchedPackEntries.isEmpty { matchedPackEntries = [] }
            return
        }
        let books = packs
        if books.reduce(0, { $0 + $1.entries.count }) <= 500 {
            searchingPacks = false
            matchedPackEntries = books.flatMap { Self.rows(in: $0, search: search) }
            return
        }
        searchingPacks = true
        matchedPackEntries = []
        let worker = Task.detached(priority: .userInitiated) { () -> [ShelfRow] in
            if !search.text.isEmpty { try? await Task.sleep(nanoseconds: 90_000_000) }
            var rows = [ShelfRow]()
            for book in books {
                guard !Task.isCancelled else { return [] }
                rows += Self.rows(in: book, search: search)
            }
            return rows
        }
        packSearch = worker
        Task { [weak self] in
            let rows = await worker.value
            guard let self, !worker.isCancelled else { return }
            self.matchedPackEntries = rows
            self.searchingPacks = false
            self.packSearch = nil
        }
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
        filing.clearFilters()
        chapter = 0
        filter = .all
        query = ""
        packQuery = ""
    }

    private func filterCatalog() {
        let search = ShelfSearch(query, filing)
        matches = (catalog?.entries ?? []).filter {
            (chapter == 0 || $0.chapter == chapter) && filter.includes($0) && $0.matches(search.text)
            && (!search.needsFiling || search.accepts($0.filingKey))
        }
        if !matches.contains(where: { $0.id == entryID }) { entryID = matches.first?.id }
    }

    func showEntry(_ id: Int) { openPack(PaperCatalog.digest, entry: id) }

    func openPack(_ id: String, entry: Int? = nil, fromShelf: Bool = false) {
        savedFilters = fromShelf ? (filing.folderFilter, filing.groupFilter, filing.tagFilter) : nil
        preview = nil
        resetFilters()
        openedPackID = id
        if id == PaperCatalog.digest {
            entryID = entry ?? matches.first?.id
        } else {
            packSelection = entry.map { PaperKeys.entry(id, $0) }
        }
        section = .catalog
    }

    func showShelf() {
        resetFilters()
        if let savedFilters {
            filing.setFolderFilter(savedFilters.0)
            filing.setGroupFilter(savedFilters.1)
            filing.setTagFilter(savedFilters.2)
        }
        savedFilters = nil
        openedPackID = nil
        section = .catalog
    }

    func importPack(_ url: URL) {
        do { importPack(try PaperFile.read(url, limit: PaperFile.packLimit)) }
        catch { report(error) }
    }

    func importPack(_ data: Data) {
        guard let library else { report(PaperError.unreadable); return }
        guard !scanningPacks else {
            report(PaperError("请等待论文库读取完成后再导入。", "Wait for the library to finish loading, then import again."))
            return
        }
        do {
            let id = PaperFile.hash(data)
            let added: Bool
            let count: Int
            if id == PaperCatalog.digest {
                let (book, installed) = try PaperCatalog.install(data, to: library.base)
                catalog = book
                catalogProblem = false
                count = book.entries.count
                added = installed
            } else {
                let (book, installed) = try PaperPack.install(data, in: library.scope)
                packs = [book] + packs.filter { $0.id != id }
                count = book.entries.count
                added = installed
            }
            shelfKind = .all
            shelfSelection = id
            shelfQuery = ""
            openPack(id)
            inform(added ? "已导入论文包，共 \(count) 条。" : "已打开同一份论文包，无重复条目。",
                   added ? "Imported a paper pack with \(count) entries." : "Reopened the paper pack without duplicates.")
        } catch { report(error) }
    }

    func resumePicker() {
        if pickerRequested && !scanningPacks { choose() }
    }

    func cancelPicker() { pickerRequested = false }

    func choose() {
        guard !loading, preview == nil else { return }
        if scanningPacks {
            pickerRequested = true
            return
        }
        pickerRequested = false
        let ticket = session
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, UTType(filenameExtension: "omlpapers") ?? .json]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.resolvesAliases = true
        panel.message = t("选择论文包或 PDF。副本会保存在本机阅读库。",
                          "Choose a paper pack or PDF. A copy is saved in the local library.")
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
            if !visibleRecords.contains(where: { $0.id == record.id }) {
                recordFilter = ""
                filing.reveal(record.id)
            }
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
                if !visibleRecords.contains(where: { $0.id == result.record.id }) {
                    recordFilter = ""
                    filing.reveal(result.record.id)
                }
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
        let target = item.document.map { "pdf:\($0)" } ?? "entry:\(item.pack ?? PaperCatalog.digest):\(item.entry ?? 0)"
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
            let previouslyHidden = !filing.includes(note.id)
            if previouslyHidden {
                if let pack = item.pack, let entry = item.entry { packSelection = PaperKeys.entry(pack, entry) }
                filing.reveal(note.id)
            }
            noteID = note.id
            if previouslyHidden {
                inform("笔记已保存，已清除会隐藏它的筛选。", "Saved. Cleared the filters hiding this note.")
            } else { inform("已保存到本地阅读笔记。", "Saved to local reading notes.") }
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
        if let packID = note.pack {
            if let id = note.entry, let pack = packs.first(where: { $0.id == packID }),
               id > 0, id <= pack.entries.count {
                openPack(packID, entry: id)
            } else { report(PaperError("找不到原论文包，请重新导入。", "Reimport the original paper pack to open this entry.")) }
        } else if let id = note.entry, catalog?.entries.contains(where: { $0.id == id }) == true {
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
        while nav.showPaperAssistant, !paperState.loading, !paperState.scanningPacks,
              paperState.preview == nil, !pendingCatalogs.isEmpty {
            paperState.importPack(pendingCatalogs.removeFirst())
        }
    }
}
