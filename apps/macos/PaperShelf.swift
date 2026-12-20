import SwiftUI

enum PaperKeys {
    // The source digest disambiguates identical entry numbers from different packs.
    static func entry(_ pack: String, _ number: Int) -> String {
        PaperFile.hash(Data("\(pack):\(number)".utf8))
    }
}

extension Conjecture {
    var filingKey: String { PaperKeys.entry(PaperCatalog.digest, id) }
}

struct ShelfSearch: Sendable {
    let text: String
    let needsFiling: Bool
    let accepts: @Sendable (String) -> Bool

    @MainActor init(_ query: String, _ filing: PaperFiling) {
        let parsed = PaperFiling.splitTagQuery(query)
        text = parsed.text
        needsFiling = filing.hasFilters || !parsed.tags.isEmpty
        accepts = filing.predicate(required: parsed.tags)
    }

    func matches(_ record: PaperRecord) -> Bool {
        text.isEmpty || record.title.localizedStandardContains(text)
            || (record.isCollectionPaper &&
                "Anthropic paper · Claude Conjectures · Genome Gazing · Anthropic 论文 · 猜想".localizedStandardContains(text))
    }

    func matches(_ note: PaperNote) -> Bool {
        text.isEmpty || note.title.localizedStandardContains(text) || note.markdown.localizedStandardContains(text)
    }
}

enum ShelfKind: String, CaseIterable, Identifiable {
    case all, pdf, packs, entries, notes
    var id: String { rawValue }

    func title(_ lang: AppLang) -> String {
        switch self {
        case .all: return lang.paper("全部类型", "All types")
        case .pdf: return "PDF"
        case .packs: return lang.paper("论文包", "Paper packs")
        case .entries: return lang.paper("包内条目", "Pack entries")
        case .notes: return lang.paper("笔记", "Notes")
        }
    }
}

struct ShelfRow: Identifiable {
    enum Source {
        case pdf(PaperRecord)
        case note(PaperNote)
        case pack(String)
        case entry(String, Int)
    }

    let id: String
    let title: String
    let detail: String
    let source: Source

    var icon: String {
        switch source {
        case .pdf: return "doc.richtext"
        case .note: return "note.text"
        case .pack: return "books.vertical"
        case .entry: return "text.book.closed"
        }
    }

    var number: Int? {
        if case let .entry(_, number) = source { return number }
        return nil
    }
}

@MainActor extension PaperAssistantState {
    // The reader language can differ from the macOS regional setting.
    func noteDate(_ date: Date) -> String {
        let locale = Locale(identifier: lang == .zh ? "zh_CN" : "en_US")
        return date.formatted(Date.FormatStyle(date: .abbreviated, time: .omitted, locale: locale))
    }

    var openedPack: PaperPack? { packs.first { $0.id == openedPackID } }
    var hasShelfItems: Bool { catalog != nil || !packs.isEmpty || !notes.isEmpty || !records.isEmpty }

    var selectedPosition: Int? {
        let rows = shelfRows
        guard let number = (rows.first { $0.id == packSelection } ?? rows.first)?.number else { return nil }
        return number - 1
    }

    var shelfRows: [ShelfRow] {
        if let pack = openedPack { return Self.rows(in: pack, search: ShelfSearch(packQuery, filing)) }
        let search = ShelfSearch(shelfQuery, filing)
        var result = [ShelfRow]()
        let showAll = shelfKind == .all
        if showAll || shelfKind == .packs {
            if let catalog, search.accepts(PaperCatalog.digest),
               search.text.isEmpty || "Anthropic · Claude Conjectures · Genome Gazing · 猜想包".localizedStandardContains(search.text) {
                result.append(ShelfRow(id: PaperCatalog.digest, title: "Anthropic · Claude Conjectures",
                                       detail: t("猜想包 · \(catalog.entries.count) 条双语导读", "Conjectures · \(catalog.entries.count) bilingual entries"),
                                       source: .pack(PaperCatalog.digest)))
            }
            for pack in packs where search.accepts(pack.id) &&
                (search.text.isEmpty || pack.title.localizedStandardContains(search.text)) {
                result.append(ShelfRow(id: pack.id, title: pack.title,
                                       detail: t("论文包 · \(pack.entries.count) 条", "Paper pack · \(pack.entries.count)"),
                                       source: .pack(pack.id)))
            }
        }
        if showAll || shelfKind == .pdf {
            for pdf in records where search.accepts(pdf.id) && search.matches(pdf) {
                result.append(ShelfRow(id: pdf.id, title: pdf.title,
                                       detail: "PDF · \(pdf.pages) " + t("页", pdf.pages == 1 ? "page" : "pages"), source: .pdf(pdf)))
            }
        }
        if showAll || shelfKind == .notes {
            for note in notes where search.accepts(note.id) && search.matches(note) {
                result.append(ShelfRow(id: note.id, title: note.title,
                                       detail: t("阅读笔记", "Reading note") + " · " + noteDate(note.date),
                                       source: .note(note)))
            }
        }
        // Keep the default list short, but surface individual matches across all packs on a search.
        if shelfKind == .entries || (showAll && (search.needsFiling || !search.text.isEmpty)) {
            result += matchedPackEntries
            for item in catalog?.entries ?? [] where item.matches(search.text) {
                let id = item.filingKey
                guard search.accepts(id) else { continue }
                result.append(ShelfRow(id: id, title: item.question(lang), detail: "Anthropic · \(item.number) · #\(item.id)",
                                       source: .entry(PaperCatalog.digest, item.id)))
            }
        }
        return result
    }

    nonisolated static func rows(in book: PaperPack, search: ShelfSearch) -> [ShelfRow] {
        book.entries.enumerated().compactMap { position, item in
            let number = position + 1
            guard search.text.isEmpty || search.text == "#\(number)" ||
                [item.title, item.summary, item.doi, item.citation].contains(where: { $0.localizedStandardContains(search.text) })
            else { return nil }
            let id = book.entryKeys[position]
            guard search.accepts(id) else { return nil }
            return ShelfRow(id: id, title: item.title, detail: "#\(number) · \(book.title)", source: .entry(book.id, number))
        }
    }

    func openShelfRow(_ row: ShelfRow) {
        shelfSelection = row.id
        switch row.source {
        case .pdf(let pdf):
            recordFilter = ""
            reopen(pdf)
        case .note(let saved):
            noteFilter = ""
            noteID = saved.id
            section = .notes
        case .pack(let id): openPack(id, fromShelf: true)
        case .entry(let id, let number): openPack(id, entry: number, fromShelf: true)
        }
    }
}

@MainActor struct PaperShelf: View {
    @ObservedObject var s: PaperAssistantState

    var body: some View {
        if s.scanningPacks {
            ProgressView(s.t("正在读取论文库…", "Loading paper packs…"))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if !s.hasShelfItems {
            welcome
        } else {
            let pack = s.openedPack
            let rows = s.shelfRows
            let selection = pack == nil ? $s.shelfSelection : $s.packSelection
            let selected = rows.first { $0.id == selection.wrappedValue } ?? rows.first
            HSplitView {
                VStack(alignment: .leading, spacing: 0) {
                    controls(pack, count: rows.count)
                    Divider()
                    CatalogSelectionList(rows: rows, selection: Binding(
                        get: { selected?.id }, set: { selection.wrappedValue = $0 }
                    )) { row in
                        rowView(row)
                    }
                    .onKeyPress(.return) {
                        guard pack == nil, let selected, !s.loading else { return .ignored }
                        s.openShelfRow(selected)
                        return .handled
                    }
                }
                .frame(minWidth: 295, idealWidth: 350, maxWidth: 450, maxHeight: .infinity)
                .background(DesignTokens.sidebarBackground)
                if s.searchingPacks && selected == nil {
                    ProgressView(s.t("正在筛选条目…", "Filtering entries…"))
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if let selected {
                    detail(selected, pack: pack)
                        .id(selected.id).frame(minWidth: 473, maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    ContentUnavailableView {
                        Label(s.t("没有匹配的资料", "No matching items"), systemImage: "magnifyingglass")
                    } actions: {
                        Button(s.t("清除筛选", "Clear filters")) {
                            s.resetFilters()
                            if pack == nil { s.shelfKind = .all; s.shelfQuery = "" }
                        }
                    }.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
    }

    private var welcome: some View {
        VStack(spacing: 15) {
            Image(systemName: "books.vertical").font(.system(size: 43)).foregroundStyle(DesignTokens.brandTeal)
            Text(s.t("建立你的论文库", "Start your library")).font(.system(.largeTitle, design: .serif).weight(.semibold))
            Text(s.t("导入 PDF 或论文包，按文件夹、分组和 #标签 整理。也可以从“查文献”添加题录。",
                     "Import a PDF or a paper pack, or add records from References. Organize them with folders, groups and #tags."))
                .foregroundStyle(.secondary).multilineTextAlignment(.center).lineSpacing(4).frame(maxWidth: 420)
            HStack(spacing: 12) {
                Button(s.t("导入论文包或 PDF…", "Import paper pack or PDF…")) { s.choose() }
                    .buttonStyle(.borderedProminent).disabled(s.loading)
                Button(s.t("查文献", "References")) { s.section = .literature }
            }.controlSize(.large)
            Text(s.t("也可以在访达中双击 .omlpapers 文件。", "You can also double-click an .omlpapers file in Finder."))
                .font(.callout).foregroundStyle(.secondary)
        }.padding(22).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func controls(_ pack: PaperPack?, count: Int) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                if let pack {
                    Text(verbatim: pack.title).font(.headline).lineLimit(2)
                } else {
                    Picker(s.t("类型", "Type"), selection: $s.shelfKind) {
                        ForEach(ShelfKind.allCases) { kind in Text(kind.title(s.lang)).tag(kind) }
                    }.labelsHidden().fixedSize()
                }
                Spacer()
                if s.searchingPacks { ProgressView().controlSize(.small) }
                Text(s.t("\(count) 条", count == 1 ? "1 item" : "\(count) items")).monospacedDigit().foregroundStyle(.secondary)
            }
            PaperLocalFilter(label: s.t("搜索标题、内容或 #标签", "Search titles, text or #tags"),
                             clearLabel: s.t("清除", "Clear"), text: pack == nil ? $s.shelfQuery : $s.packQuery)
        }.padding(14)
    }

    private func rowView(_ row: ShelfRow) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Label(row.detail, systemImage: row.icon).foregroundStyle(DesignTokens.brandTealInk).font(.caption).lineLimit(1)
            Text(verbatim: row.title).font(.headline).lineLimit(3)
            let tags = s.filing.tags(for: row.id)
            if !tags.isEmpty {
                Text(verbatim: tags.map { "#" + $0 }.joined(separator: "  ")).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
        }.padding(.vertical, 5)
    }

    private func detail(_ row: ShelfRow, pack: PaperPack?) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Label(row.detail, systemImage: row.icon).foregroundStyle(DesignTokens.brandTealInk).font(.callout.bold())
                Text(verbatim: row.title).font(.system(.title, design: .serif).weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                PaperFilingEditor(filing: s.filing, key: row.id, lang: s.lang)
                Divider()
                if let pack, let number = row.number {
                    let item = pack.entries[number - 1]
                    if !item.summary.isEmpty { Text(verbatim: item.summary).lineSpacing(4).textSelection(.enabled) }
                    if !item.citation.isEmpty { Text(verbatim: item.citation).foregroundStyle(.secondary).textSelection(.enabled) }
                    if !item.doi.isEmpty { Text(verbatim: "DOI  " + item.doi).font(.callout.monospaced()).textSelection(.enabled) }
                    PaperReadingPanel(s: s, reading: PaperReading(pack: pack, position: number - 1, lang: s.lang))
                } else {
                    Button { s.openShelfRow(row) } label: {
                        Label(actionTitle(row), systemImage: "arrow.right.circle")
                    }.buttonStyle(.borderedProminent).controlSize(.large).disabled(s.loading)
                    if case let .note(note) = row.source {
                        Text(verbatim: note.markdown).lineSpacing(3).textSelection(.enabled)
                    } else if case let .pack(id) = row.source {
                        preview(id)
                    }
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(24)
        }.background(DesignTokens.cardBackground)
    }

    private func actionTitle(_ row: ShelfRow) -> String {
        switch row.source {
        case .pdf: return s.t("阅读 PDF", "Read PDF")
        case .pack: return s.t("打开论文包", "Open paper pack")
        case .note: return s.t("打开笔记", "Open note")
        case .entry: return s.t("查看条目", "View entry")
        }
    }

    private func preview(_ id: String) -> some View {
        let items: [(Int, String)] = id == PaperCatalog.digest
            ? (s.catalog?.entries.prefix(5).map { ($0.id, $0.question(s.lang)) } ?? [])
            : (s.packs.first { $0.id == id }?.entries.prefix(5).enumerated().map { ($0.offset + 1, $0.element.title) } ?? [])
        return VStack(alignment: .leading, spacing: 13) {
            Text(s.t("条目预览", "Entry preview")).font(.headline).foregroundStyle(.secondary)
            ForEach(items, id: \.0) { n, title in
                Button { s.openPack(id, entry: n, fromShelf: true) } label: {
                    HStack(alignment: .firstTextBaseline, spacing: 9) {
                        Text(verbatim: "#\(n)").font(.callout.monospaced()).foregroundStyle(DesignTokens.brandTealInk)
                        Text(verbatim: title).lineLimit(2).multilineTextAlignment(.leading)
                    }
                }.buttonStyle(.plain).disabled(s.loading)
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            .background(DesignTokens.cardSubtleBackground, in: RoundedRectangle(cornerRadius: 10))
    }
}
