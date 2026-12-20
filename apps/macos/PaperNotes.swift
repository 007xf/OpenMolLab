import Foundation

struct PaperLibrary {
    let base: URL
    let documents: URL
    let notes: URL
    let project: String
    var scope: URL { documents.deletingLastPathComponent() }

    init(workspace: URL, project: String) throws {
        self.project = project
        base = try PaperFile.folder(workspace, named: "paper-reader-v1")
        let key = project.isEmpty ? "inbox" : PaperFile.hash(Data(project.utf8))
        let scope = try PaperFile.folder(base, named: key)
        documents = try PaperFile.folder(scope, named: "documents")
        notes = try PaperFile.folder(scope, named: "notes")
    }

    func savedCatalog() throws -> PaperCatalog? {
        let url = base.appendingPathComponent("genome-gazing.omlpapers")
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        return try PaperCatalog.decode(PaperFile.read(url, limit: PaperFile.packLimit))
    }
}

struct PaperNote: Identifiable, Codable {
    let id: String
    let title: String
    let date: Date
    let markdown: String
    let document: String?
    let entry: Int?
    let page: Int?

    let pack: String?

    init(title: String, markdown: String, document: String?, entry: Int?, page: Int?, pack: String? = nil) {
        self.pack = pack
        self.title = title
        self.markdown = markdown
        self.document = document
        self.entry = entry
        self.page = page
        date = Date()
        id = PaperFile.hash(Data(markdown.utf8))
    }

    func save(to folder: URL) throws {
        let url = folder.appendingPathComponent(id + ".json")
        guard PaperRecord.validKey(id), id == PaperFile.hash(Data(markdown.utf8)) else { throw PaperError.invalid }
        if let existing = try? Self.read(url), existing.id == id { return }
        let data = try JSONEncoder().encode(self)
        guard data.count <= 256 * 1024 else { throw PaperError.tooLarge }
        try data.write(to: url, options: .atomic)
    }

    static func read(_ url: URL) throws -> Self {
        let data = try PaperFile.read(url, limit: 256 * 1024)
        let note = try JSONDecoder().decode(Self.self, from: data)
        guard note.id == url.deletingPathExtension().lastPathComponent,
              note.id == PaperFile.hash(Data(note.markdown.utf8)) else { throw PaperError.invalid }
        return note
    }

    static func all(in folder: URL) throws -> [Self] { try scan(in: folder).notes }

    static func scan(in folder: URL) throws -> (notes: [Self], skipped: Int) {
        let urls = try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)
        var notes: [Self] = []
        var skipped = 0
        for url in urls where url.pathExtension == "json" && PaperRecord.validKey(url.deletingPathExtension().lastPathComponent) {
            do { notes.append(try read(url)) }
            catch { skipped += 1 }
        }
        return (notes.sorted { $0.date > $1.date }, skipped)
    }
}

/// A reading plan is a local note only. It is never submitted to an analysis,
/// a pipeline or an experiment-plan endpoint. External text stays literal.
struct PaperReading {
    let title: String
    let source: String
    let material: [(String, String)]
    let questions: [String]
    let document: String?
    let entry: Int?
    let page: Int?

    let pack: String?

    init(pack book: PaperPack, position: Int, lang: AppLang) {
        let row = book.entries[position]
        pack = book.id
        document = nil
        entry = position + 1
        page = nil
        title = row.title
        source = lang.paper("论文包", "Paper pack") + " · #\(position + 1) · SHA-256 " + book.id
        let text = [row.title, row.summary, row.citation, row.doi].filter { !$0.isEmpty }.joined(separator: "\n")
        material = [("[#\(position + 1)]", text)]
        questions = [
            lang.paper("题录能支持哪些判断？哪些还需要阅读全文？",
                       "What can the record establish? What requires the full text?"),
            lang.paper("哪些结论有直接证据？原文提出了哪些局限？",
                       "Which claims have direct evidence? What limitations do the authors describe?")
        ]
    }

    init(item: Conjecture, lang: AppLang) {
        pack = nil
        document = nil
        entry = item.id
        page = nil
        title = "\(item.number) · #\(item.id) · \(item.question(lang))"
        source = "\(item.statusLabel(lang)) · \(item.versionURL.absoluteString)"
        material = [("[ID \(item.id)]", "\(item.question(lang)) \(item.synopsis(lang)) — \(item.statusLabel(lang))")]
        let topics = item.evidence.map { $0.title(lang) }.joined(separator: " / ")
        questions = [
            item.isFinding
                ? lang.paper("原文中的证据支持了哪一部分结论？哪些范围仍未覆盖？",
                             "Which part of the claim is supported, and what remains outside the reported evidence?")
                : lang.paper("原文描述了哪些观察？从观察到这条猜想还缺哪一环证据？",
                             "Which observations motivate this conjecture? Where does the inference still lack support?"),
            lang.paper("对照“\(topics)”来源，哪些证据彼此独立，哪些可能来自同一批资料？",
                       "For \(topics), which evidence is independent and which might share the same source?"),
            lang.paper("其他解释能否说明同一现象？\(item.versionURL.lastPathComponent) 与后续版本的判断一致吗？",
                       "What else might account for this observation? Do newer versions agree with \(item.versionURL.lastPathComponent)?")
        ]
    }

    init(record: PaperRecord, excerpts: [PaperExcerpt], lang: AppLang) {
        pack = nil
        document = record.id
        entry = nil
        page = excerpts.first?.page
        title = record.title
        let link = record.isCollectionPaper ? PaperCatalog.paperURL.absoluteString + "\n" : ""
        source = link + "PDF · \(record.pages) " + lang.paper("页", "pages") + " · SHA-256 " + record.id
        material = excerpts.prefix(4).map { ($0.label, $0.text) }
        let first = excerpts.first?.label ?? ""
        let last = excerpts.prefix(4).last?.label ?? ""
        questions = [
            lang.paper("在 \(first) 中，作者作出了什么主张？哪句话是直接观察？",
                       "What does the author claim in \(first)? Which sentence reports a direct observation?"),
            first == last
                ? lang.paper("这一页不能回答什么？还需要核对论文中的哪张图或哪条引用？",
                             "What does this page leave unresolved? Which figure or citation needs checking?")
                : lang.paper("比较 \(first) 和 \(last)，证据是否来自相同对象和条件？",
                             "Compare \(first) with \(last). Do the passages concern the same population and conditions?"),
            lang.paper("哪些混杂因素或其他解释仍然成立？要找哪类独立文献来判断？",
                       "Which confounders or alternative explanations remain? What independent literature could distinguish them?")
        ]
    }

    func note(_ lang: AppLang, mode: PaperReadingMode, memo: String) -> PaperNote {
        // Indented Markdown blocks keep source text and notes inert
        // even when a PDF contains an external image or a Markdown link.
        func literal(_ text: String) -> String {
            text.components(separatedBy: .newlines).map { "    " + $0 }.joined(separator: "\n")
        }
        var parts = ["# " + mode.title(lang), literal(title), source,
                     lang.paper("仅供文献复核。请对照原文核实解读。", "For literature review. Verify interpretations against the original source."),
                     "## " + lang.paper("依据", "Source material")]
        for (key, text) in material { parts.append(literal("\(key) \(text)")) }
        if mode == .questions {
            parts.append("## " + lang.paper("待读问题", "Reading checklist"))
            parts.append(questions.map { "- [ ] " + $0 }.joined(separator: "\n"))
        }
        if !memo.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            parts += ["## " + lang.paper("我的批注", "My notes"), literal(memo)]
        }
        return PaperNote(title: title, markdown: parts.joined(separator: "\n\n") + "\n", document: document, entry: entry, page: page, pack: pack)
    }
}
