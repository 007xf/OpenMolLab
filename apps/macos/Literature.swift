import AppKit
import Foundation

struct ReferenceRecord: Codable, Identifiable, Hashable, Sendable {
    let id, title, year, venue, doi, url, citation: String
    let authors, sources: [String]
    let pmid: String?
    let arxivID: String?

    enum CodingKeys: String, CodingKey {
        case id, title, year, venue, doi, url, citation, authors, sources, pmid
        case arxivID = "arxiv_id"
    }

    /// The bundled reader builds canonical links from IDs. Keep the UI allow-list
    /// independent so newer index formats cannot silently open a different site.
    var trustedLink: URL? {
        guard let link = URL(string: url), link.scheme == "https",
              link.user == nil, link.password == nil, link.port == nil,
              link.query == nil, link.fragment == nil,
              !link.path.split(separator: "/").contains("..") else { return nil }
        switch link.host {
        case "doi.org":
            guard !doi.isEmpty, id == "doi:" + doi, link.path(percentEncoded: true).removingPercentEncoding == "/" + doi else { return nil }
        case "pubmed.ncbi.nlm.nih.gov":
            guard id.hasPrefix("pmid:"), link.absoluteString == "https://pubmed.ncbi.nlm.nih.gov/" + id.dropFirst(5) + "/" else { return nil }
        case "arxiv.org":
            guard id.hasPrefix("arxiv:"), link.absoluteString == "https://arxiv.org/abs/" + id.dropFirst(6) else { return nil }
        default: return nil
        }
        return link
    }
}

struct ReferencePage: Codable, Sendable {
    let schema: String
    let total, offset: Int
    let hasMore: Bool
    let records: [ReferenceRecord]
    let warnings: [String]

    enum CodingKeys: String, CodingKey {
        case schema, total, offset, records, warnings
        case hasMore = "has_more"
    }
}

enum LiteratureLoader {
    static let pageSize = 20

    static func search(query: String, files: [URL], provider: String?, offset: Int = 0) async throws -> ReferencePage {
        let request = Task.detached(priority: .userInitiated) {
            let invalid = AppError(text: "Invalid reference request")
            let keywords = query.trimmingCharacters(in: .whitespacesAndNewlines)
            guard keywords.unicodeScalars.count <= 200, offset >= 0 else { throw invalid }
            var args = ["literature", "--query-stdin", "--limit", String(pageSize)]
            if let provider {
                guard !keywords.isEmpty, files.isEmpty, offset == 0,
                      ["both", "crossref", "europepmc"].contains(provider) else { throw invalid }
                args += ["--online", "--provider", provider]
            } else {
                guard (1...8).contains(files.count), files.allSatisfy(CatalogProcess.localJSON) else { throw invalid }
                for url in files { args += ["--input", url.path] }
                args += ["--offset", String(offset)]
            }
            let data = try CatalogProcess.run(args, inputText: keywords)
            let page = try JSONDecoder().decode(ReferencePage.self, from: data)
            guard page.schema == "openmollab.references/v1", page.offset == offset, page.total >= 0,
                  page.total <= 10_000, page.records.count <= pageSize, page.records.count <= page.total,
                  Set(page.records.map(\.id)).count == page.records.count else { throw invalid }
            return page
        }
        let page = try await withTaskCancellationHandler {
            try await request.value
        } onCancel: {
            request.cancel()
        }
        try Task.checkCancellation()
        return page
    }
}

@MainActor extension Desktop {
    func runReferenceSmoke() async throws {
        func check(_ success: Bool, _ label: String) throws {
            if !success { throw AppError(text: "Reference check failed · " + label) }
        }
        let state = client.paperState.literature
        let folder = root.appendingPathComponent("sample-bibliography")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let first = folder.appendingPathComponent("first.json")
        let second = folder.appendingPathComponent("second.json")
        let a = #"[{"DOI":"10.1234/Sample","title":["Local star atlas"],"author":[{"given":"Ada","family":"Example"}],"issued":{"date-parts":[[2025]]},"url":"file:///untrusted"}]"#
        let b = #"[{"doi":"10.1234/sample","title":"Local star atlas","journalTitle":"Sky","pubYear":"2025"},{"title":"夜空","year":"2024","url":"https://untrusted.invalid/"}]"#
        try Data(a.utf8).write(to: first)
        try Data(b.utf8).write(to: second)
        await state.load(files: [first, second])
        try check(state.page?.total == 2 && !state.loading, "merge local bibliographies")
        state.query = "10.1234/sample"
        await state.filterLocal()
        guard let item = state.selected else { throw AppError(text: "Expected a reference") }
        try check(state.page?.total == 1 && item.sources == ["Crossref", "Europe PMC"]
                  && item.trustedLink?.absoluteString == "https://doi.org/10.1234/sample", "DOI and source merge")
        let exported = folder.appendingPathComponent("roundtrip.json")
        try JSONEncoder().encode(state.page).write(to: exported)
        let saved = try await LiteratureLoader.search(query: "", files: [exported], provider: nil)
        try check(saved.records == [item], "export and reopen current page")
        let scope = try PaperFile.folder(folder, named: "local-packs")
        let packData = try state.packData(saved)
        let (book, added) = try PaperPack.install(packData, in: scope)
        try check(added && book.entries.count == 1 && book.entries[0].doi == item.doi
                  && book.entries[0].citation == item.citation, "page to paper pack")
        var addedData: Data?
        state.addPage { addedData = $0 }
        try check(addedData == packData, "add current page locally")
        let aliasesA = folder.appendingPathComponent("aliases-a.json")
        let aliasesB = folder.appendingPathComponent("aliases-b.json")
        let aliasesExport = folder.appendingPathComponent("aliases-export.json")
        let seed = #"[{"title":"Quartz queue harness","doi":"10.1234/fixture-alias","pmid":"98765432","arxiv_id":"2401.01234"}]"#
        let alias = #"[{"title":"Scheduler validation notes","pmid":"98765432"}]"#
        try Data(seed.utf8).write(to: aliasesA)
        try Data(alias.utf8).write(to: aliasesB)
        let merged = try await LiteratureLoader.search(query: "", files: [aliasesA, aliasesB], provider: nil)
        try check(merged.total == 1 && merged.records.first?.pmid == "98765432"
                  && merged.records.first?.arxivID == "2401.01234", "secondary identifiers survive separate imports")
        try JSONEncoder().encode(merged).write(to: aliasesExport)
        let roundtrip = try await LiteratureLoader.search(query: "", files: [aliasesExport, aliasesB], provider: nil)
        try check(roundtrip.records == merged.records, "secondary identifiers survive both Codable directions")
        state.query = "夜空"
        await state.filterLocal()
        try check(state.selected?.title == "夜空" && state.selected?.trustedLink == nil, "untrusted URL ignored")
        guard let demo = CatalogExamples.references else { throw AppError(text: "Reference example missing") }
        await state.load(files: [demo])
        try check(state.page?.total == 1 && state.selected?.sources == ["Crossref", "Europe PMC"]
                  && state.selected?.trustedLink?.host == "doi.org", "bundled two-source example")
        let board = NSPasteboard.withUniqueName()
        defer { board.releaseGlobally() }
        state.copyCitation(to: board)
        try check(board.string(forType: .string) == state.selected?.citation, "copy exact citation")
        if CommandLine.arguments.contains("--capture-paper-views") {
            let reader = client.paperState
            reader.prepare(workspace: folder, project: "", lang: client.lang)
            if let fixture = ProcessInfo.processInfo.environment["OPENMOLLAB_REFERENCE_FIXTURE"] {
                await state.load(files: [URL(fileURLWithPath: fixture)])
                state.selectedID = "doi:10.1038/s41592-026-03412-3"
                try check(state.selected?.sources == ["Crossref", "Europe PMC"], "public index match")
            }
            await state.load(files: [demo])
            reader.section = .literature
            reader.error = nil
            reader.message = nil
            for lang in [AppLang.en, .zh] {
                reader.lang = lang
                let panel = PaperAssistantView(c: client, nav: client.nav, s: reader)
                try await capturePanel(panel, "references-" + lang.rawValue)
                try await capturePanel(panel, "references-small-" + lang.rawValue, compact: true)
            }
        }
        state.reset()
        try check(state.page == nil && state.selected == nil && state.query.isEmpty, "reset")
    }
}
