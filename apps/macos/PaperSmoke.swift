import AppKit
import CoreText
import PDFKit
import SwiftUI

/// Runs in a fresh temporary workspace before a backend or visible window is
/// created. Does not use the network or modify the user's clipboard.
@MainActor extension Desktop {
    func runPaperSmoke() async throws {
        func check(_ value: Bool, _ label: String) throws {
            guard value else { throw AppError(text: "Paper check failed · " + label) }
        }
        func rejected(_ action: () throws -> Void) -> Bool {
            do { try action(); return false } catch { return true }
        }
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let reader = client.paperState
        try check(Bundle.main.urls(forResourcesWithExtension: "omlpapers", subdirectory: nil)?.isEmpty != false,
                  "paper packs are separate downloads")
        try PaperFilingSmoke.run(in: PaperFile.folder(root, named: "filing-tests"))
        try await runShelfSmoke()
        try await runLargeShelfSmoke()
        guard let input = ProcessInfo.processInfo.environment["OPENMOLLAB_CATALOG_FIXTURE"] else { return }
        let external = URL(fileURLWithPath: input)
        let sample = root.appendingPathComponent("test.pdf")
        try Self.samplePaper().write(to: sample)
        let pack = root.appendingPathComponent("download.omlpapers")
        try FileManager.default.copyItem(at: external, to: pack)
        application(NSApp, open: [sample, pack, pack])
        try check(client.pendingCatalogs == [pack] && !client.nav.showPaperAssistant, "defer until ready")
        client.workspaceRoot = root
        client.ready = true
        client.nav.showEdit = true
        client.receivePendingCatalogs()
        try check(client.activeWorkspaceSheet == .edit && reader.catalog == nil, "preserve edit")
        client.nav.showEdit = false
        client.receivePendingCatalogs()
        try check(client.activeWorkspaceSheet == .paperAssistant && client.pendingCatalogs.isEmpty, "cold launch")
        guard let book = reader.catalog, let library = reader.library else { throw AppError(text: "No catalog") }
        try check(book.entries.count == 270 && book.chapters.count == 8, "catalog size")
        try check(book.entries.filter(\.hasRelatedData).count == 269, "reading-only boundary")
        try check(book.entries.filter(\.isFinding).count == 4, "finding status")
        try check(book.entries.filter { $0.figure != nil }.count == 10, "figure anchors")
        try check(try !PaperCatalog.install(pack, to: library.base).1, "repeat import")
        try check(client.dismissActiveSheet(), "dismiss")
        application(NSApp, open: [pack])
        try check(client.activeWorkspaceSheet == .paperAssistant, "warm launch")
        let corrupted = root.appendingPathComponent("bad.omlpapers")
        try Data("{}".utf8).write(to: corrupted)
        application(NSApp, open: [corrupted])
        try check(reader.error != nil && reader.catalog?.entries.count == 270, "reject corruption")
        try check(try library.savedCatalog()?.entries.count == 270, "retain original")
        let isolated = try PaperFile.folder(root, named: "interrupted-catalog")
        let partial = isolated.appendingPathComponent(".paper-pack-incomplete.tmp")
        try Data("partial".utf8).write(to: partial)
        try check(try PaperCatalog.install(pack, to: isolated).1, "staging residue does not block import")
        let damaged = isolated.appendingPathComponent("genome-gazing.omlpapers")
        try Data("preserve".utf8).write(to: damaged)
        try check(rejected { _ = try PaperCatalog.install(pack, to: isolated) }, "protect damaged copy")
        try check(try Data(contentsOf: damaged) == Data("preserve".utf8), "damaged catalog unchanged")
        try FileManager.default.moveItem(at: damaged, to: isolated.appendingPathComponent("saved-copy"))
        try check(try PaperCatalog.install(pack, to: isolated).1, "manual recovery after preserving the old copy")
        let batch = try (0..<10).map { index in
            let copy = root.appendingPathComponent("batch-\(index).omlpapers")
            try FileManager.default.copyItem(at: pack, to: copy)
            return copy
        }
        application(NSApp, open: batch + [batch[9]])
        try check(reader.unqueuedCatalogCount == 2 && client.pendingCatalogs.isEmpty, "Finder overflow is counted")
        try check(try library.savedCatalog()?.entries.count == 270, "batch keeps valid local catalog")
        reader.dismissUnqueuedCatalogs()
        let link = root.appendingPathComponent("link.omlpapers")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: pack)
        try check(rejected { _ = try PaperFile.read(link, limit: PaperFile.packLimit) }, "reject symlink")
        try check(rejected { _ = try PaperFile.read(pack, limit: 10) }, "enforce size limit")
        try check(rejected { _ = try PaperDocument.load(corrupted, in: library.documents) }, "malformed PDF")
        reader.error = nil
        let key = PaperKeys.entry(PaperCatalog.digest, 4)
        try reader.filing.addTags("#reading #复核", to: key)
        reader.filing.setTagFilter("复核")
        try check(reader.matches.map(\.id) == [4], "filter a tagged entry in the imported catalog")
        reader.filing.clearFilters()
        reader.query = "#4 #reading"
        try check(reader.matches.map(\.id) == [4], "combine a tag with the original ID")
        reader.query = "#4"
        try check(reader.matches.count == 1 && reader.entry?.number == "I.I", "source numbering")
        reader.query = "I.II"
        try check(reader.entry?.id == 72, "roman search")
        reader.query = "鲨鱼"
        try check(reader.matches.contains { $0.id == 22 }, "Chinese search")
        reader.query = "shark"
        try check(reader.matches.contains { $0.id == 22 }, "English search")
        reader.query = ""
        reader.filter = .reading
        try check(reader.matches.map(\.id) == [233], "filter reference")
        reader.filter = .figures
        try check(reader.matches.count == 10, "filter figures")
        reader.showEntry(4)
        guard let reading = reader.reading else { throw AppError(text: "No catalog reading") }
        reader.memo(reading).wrappedValue = "private annotation"
        reader.review(reading)
        guard let req = reader.preview else { throw AppError(text: "No prompt preview") }
        try check(req.references == ["[ID 4]"] && !req.text.contains("private annotation"), "preview privacy")
        var copied: String?
        reader.copyPreview(using: { _ in false })
        try check(reader.preview?.text == req.text && reader.message == nil, "copy failure keeps preview")
        reader.copyPreview(using: { copied = $0; return true })
        try check(copied == req.text && reader.preview == nil, "copy exactly the preview")
        let scratchBoard = NSPasteboard.withUniqueName()
        defer { scratchBoard.releaseGlobally() }
        reader.review(reading)
        reader.copyPreview(to: scratchBoard)
        try check(scratchBoard.string(forType: .string) == req.text && reader.preview == nil, "local pasteboard")
        reader.review(reading)
        reader.mode = .questions
        reader.copyPreview(using: { _ in false })
        try check(reader.preview == nil && reader.error != nil && copied == req.text, "require new preview after mode change")
        reader.mode = .questions
        reader.save(reading)
        reader.save(reading)
        try check(reader.notes.count == 1 && reader.notes[0].markdown.contains("[ID 4]"), "save once")
        let second = try PaperLibrary(workspace: root, project: "../second-project")
        try check(try PaperNote.all(in: second.notes).isEmpty && second.notes != library.notes, "project isolation")
        try check(try second.savedCatalog()?.entries.count == 270, "catalog shared locally")
        let draftProbe = PaperAssistantState()
        draftProbe.prepare(workspace: root, project: "", lang: .en)
        draftProbe.showEntry(4)
        let oversized = String(repeating: "e\u{301}", count: 3000) + "x"
        draftProbe.memo(reading).wrappedValue = oversized
        try check(draftProbe.memoCount(reading) == 6001 && !draftProbe.memoFits(reading), "count draft scalars")
        draftProbe.save(reading)
        draftProbe.exportDraft(reading)
        try check(draftProbe.notes.count == 1 && draftProbe.error != nil, "oversized draft does not save or export")
        draftProbe.review(reading)
        try check(draftProbe.preview != nil && draftProbe.preview?.text.contains(oversized) == false, "draft stays out of prompt")
        draftProbe.prepare(workspace: root, project: "../second-project", lang: .en)
        try check(draftProbe.memo(reading).wrappedValue.isEmpty, "drafts isolated by project")
        draftProbe.memo(reading).wrappedValue = "second project draft"
        draftProbe.prepare(workspace: root, project: "", lang: .en)
        try check(draftProbe.memo(reading).wrappedValue == oversized, "draft restored without truncation")
        draftProbe.memo(reading).wrappedValue = String(oversized.dropLast())
        try check(draftProbe.memoCount(reading) == 6000 && draftProbe.memoFits(reading), "exact draft limit")
        let captures = CommandLine.arguments.contains("--capture-paper-views")
        if captures {
            reader.memo(reading).wrappedValue = ""
            reader.lang = .zh
            try await captureReader("catalog-zh")
            if let selected = reader.reading { reader.review(selected) }
            try await captureReader("prompt-zh")
            reader.lang = .en
            try check(reader.preview == nil, "language clears previous prompt")
            reader.mode = .evidence
            try await captureReader("catalog-en")
            if let selected = reader.reading { reader.review(selected) }
            try await captureReader("prompt-en")
            reader.preview = nil
        }
        reader.openPDF(url: sample)
        try await waitForReader()
        guard let paper = reader.document else { throw AppError(text: "Missing sample document") }
        try check(paper.record.pages == 3 && reader.records.count == 1, "import PDF")
        do {
            let fm = FileManager.default
            let testRoot = try PaperFile.folder(root, named: "paper-import-\(UUID().uuidString)")
            defer { try? fm.removeItem(at: testRoot) }
            let bytes = try PaperFile.read(sample, limit: PaperFile.pdfLimit)
            func put(_ filename: String) throws -> PaperRecord {
                try PaperDocument.load(bytes, filename: filename, in: testRoot).record
            }
            let first = try put("First")
            let doc = testRoot.appendingPathComponent(first.id, isDirectory: true)
            let pdf = doc.appendingPathComponent("paper.pdf")
            let metadata = doc.appendingPathComponent("metadata.json")
            let leaves = try fm.contentsOfDirectory(atPath: doc.path)
            try check(Set(leaves) == Set(["paper.pdf", "metadata.json"]), "new import publishes both files")
            let originalMeta = try Data(contentsOf: metadata)
            let duplicate = try put("Another filename")
            let duplicateMeta = try Data(contentsOf: metadata)
            try check(first == duplicate && originalMeta == duplicateMeta, "duplicate preserves original record")

            try fm.removeItem(at: pdf)
            let repairedPDF = try put("Repair PDF")
            let restoredBytes = try PaperFile.read(pdf, limit: PaperFile.pdfLimit)
            let untouchedMeta = try Data(contentsOf: metadata)
            try check(repairedPDF == first && restoredBytes == bytes && untouchedMeta == originalMeta,
                      "legacy missing PDF repaired without changing metadata")

            let inode = try fm.attributesOfItem(atPath: pdf.path)[.systemFileNumber] as? NSNumber
            try fm.removeItem(at: metadata)
            let repairedMeta = try put("Repair metadata")
            let inodeAfter = try fm.attributesOfItem(atPath: pdf.path)[.systemFileNumber] as? NSNumber
            let diskRecord = try JSONDecoder().decode(PaperRecord.self, from: Data(contentsOf: metadata))
            try check(inode != nil && inode == inodeAfter && repairedMeta == diskRecord,
                      "legacy missing metadata repaired without replacing PDF")

            let bad = Data("invalid JSON".utf8)
            try bad.write(to: metadata)
            let refused = rejected { _ = try put("Do not replace") }
            let untouchedBad = try Data(contentsOf: metadata)
            let children = try fm.contentsOfDirectory(atPath: testRoot.path)
            try check(refused && untouchedBad == bad && Set(children) == Set([first.id]),
                      "invalid existing metadata preserved; only a single published document directory")
        }
        reader.search = "observatory"
        reader.runSearch()
        try check(reader.hits.first?.page == 2 && reader.jump.page == 2 && reader.hits.count == 1, "source hit")
        let firstJump = reader.jump
        reader.runSearch()
        try check(reader.jump.id != firstJump.id && reader.jump.page == 2, "repeat jump")
        let canvas = PaperPDFCanvas(frame: NSRect(x: 0, y: 0, width: 420, height: 360))
        canvas.displayMode = .singlePage
        canvas.display(paper, reader.jump)
        try check(canvas.currentPage == canvas.document?.page(at: 1) && canvas.currentSelection != nil, "PDFKit selection")
        guard let selected = reader.reading else { throw AppError(text: "No passages") }
        reader.review(selected)
        try check(reader.preview?.references == ["[p. 2]"] && reader.preview?.text.contains("private annotation") == false, "scoped passages")
        reader.preview = nil
        reader.save(selected)
        try check(reader.notes.count == 2 && reader.note?.page == 2, "PDF note")
        reader.search = "nosuchword"
        reader.runSearch()
        try check(reader.reading == nil && reader.hits.isEmpty, "no invented hits")
        try check(PaperIndex(["目录", "中文文献检索"]).search("中文").first?.page == 2, "Han indexing")
        try check(rejected { _ = try PaperDocument.load(sample, in: library.documents, expected: PaperCatalog.paperSHA) }, "no foreign anchors")
        let restored = PaperAssistantState()
        restored.prepare(workspace: root, project: "", lang: .en)
        try check(restored.notes.count == 2 && restored.catalog?.entries.count == 270 && restored.records.count == 1, "restore after restart")
        guard let saved = reader.notes.first(where: { $0.document != nil }) else { throw AppError(text: "Saved note missing") }
        restored.openSource(of: saved)
        try await waitForReader(restored)
        try check(restored.currentPage == 2 && restored.document?.record.id == paper.record.id, "reopen at citation")
        let firstPage = PaperNote(title: "第一页 Note", markdown: "独立批注 · citation marker", document: paper.record.id,
                                  entry: nil, page: 1)
        try firstPage.save(to: library.notes)
        restored.openSource(of: firstPage)
        try check(restored.currentPage == 1 && restored.sourcePage == 1 && restored.hits.first?.page == 1
                  && restored.sourceFigure == nil, "same PDF citation returns to physical page one")
        let secondPDF = root.appendingPathComponent("第二份 Field Notes.pdf")
        try Self.samplePaper(firstLine: "Different synthetic document").write(to: secondPDF)
        restored.openPDF(url: secondPDF)
        try await waitForReader(restored)
        try check(restored.records.count == 2 && restored.document?.record.id != paper.record.id
                  && restored.sourcePage == nil, "ordinary PDF open shows overview without stale citation")
        restored.recordFilter = "第二份"
        try check(restored.visibleRecords.count == 1, "Chinese PDF title filter")
        restored.recordFilter = "FIELD NOTES"
        try check(restored.visibleRecords.count == 1, "case-insensitive English PDF filter")
        restored.recordFilter = "zz-no-match"
        try check(restored.visibleRecords.isEmpty, "PDF filter empty state")
        restored.openSource(of: firstPage)
        try await waitForReader(restored)
        try check(restored.document?.record.id == paper.record.id && restored.sourcePage == 1
                  && restored.hits.first?.page == 1, "cross-document page one has correct citation")
        let brokenNote = library.notes.appendingPathComponent(String(repeating: "a", count: 64) + ".json")
        let brokenDocument = try PaperFile.folder(library.documents, named: String(repeating: "b", count: 64))
        let brokenMetadata = brokenDocument.appendingPathComponent("metadata.json")
        let brokenBytes = Data("invalid JSON".utf8)
        try brokenBytes.write(to: brokenNote)
        try brokenBytes.write(to: brokenMetadata)
        let health = PaperAssistantState()
        health.prepare(workspace: root, project: "", lang: .zh)
        try check(health.notes.count == 3 && health.records.count == 2 && health.skippedNotes == 1
                  && health.skippedDocuments == 1, "report corrupt items without hiding healthy records")
        health.noteFilter = "独立批注"
        try check(health.visibleNotes.map(\.id) == [firstPage.id], "search notes by Chinese annotation")
        health.noteFilter = "CITATION MARKER"
        try check(health.visibleNotes.map(\.id) == [firstPage.id], "search notes by English annotation")
        health.noteFilter = "not in this library"
        try check(health.note == nil, "empty note filter does not select hidden note")
        try check(try Data(contentsOf: brokenNote) == brokenBytes && Data(contentsOf: brokenMetadata) == brokenBytes,
                  "corrupt files unchanged")
        health.openPDF(url: sample)
        health.prepare(workspace: root, project: "../second-project", lang: .en)
        health.openPDF(url: secondPDF)
        try await waitForReader(health)
        try check(health.records.count == 1 && health.document?.record.id != paper.record.id
                  && health.visibleNotes.isEmpty && health.noteFilter.isEmpty, "obsolete PDF result cannot cross projects")
        if let path = ProcessInfo.processInfo.environment["OPENMOLLAB_PAPER_FIXTURE"] {
            reader.openPDF(url: URL(fileURLWithPath: path), expected: PaperCatalog.paperSHA)
            try await waitForReader()
            guard let official = reader.document, official.record.isCollectionPaper else { throw AppError(text: "Incorrect official fixture") }
            try check(official.record.pages == 53 && official.emptyPages == 0 && !official.truncated, "official PDF extraction")
            try check(Set(official.excerpts("sharks").map(\.page)) == [15, 16], "paper search")
            for item in book.entries {
                guard let page = item.page else { continue }
                reader.showCollectionPaper(page: page, figure: item.figure)
                try check(reader.chosen == [page] && reader.hits.first?.page == page, "citation for figure \(item.id)")
                if let fig = item.figure, let first = fig.first(where: \.isLetter), let last = fig.last(where: \.isLetter) {
                    try check(reader.hits[0].text.hasPrefix("(\(first))") && reader.hits[0].text.contains("(\(last))"), "panel \(fig)")
                }
                canvas.display(official, reader.jump)
                try check(canvas.currentPage == canvas.document?.page(at: page - 1), "figure \(item.id)")
            }
            print("Official PDF · 53 pages, 10 verified source jumps, query matches pages 15 and 16")
            if captures {
                reader.search = "sharks"
                reader.runSearch()
                try await captureReader("pdf-en")
                reader.lang = .zh
                reader.showCollectionPaper(page: 18, figure: "5d")
                try await captureReader("pdf-zh")
            }
        }
    }

    private func runShelfSmoke() async throws {
        func check(_ success: Bool, _ label: String) throws {
            guard success else { throw AppError(text: "Paper library check failed · " + label) }
        }
        let home = try PaperFile.folder(root, named: "new-library")
        let state = PaperAssistantState()
        state.prepare(workspace: home, project: "", lang: .en)
        guard let library = state.library else { throw AppError(text: "No local inbox") }
        try check(!state.hasShelfItems && state.catalog == nil && state.openedPackID == nil, "no preinstalled packs")
        let captures = CommandLine.arguments.contains("--capture-paper-views")
        func snapshot(_ name: String, _ compact: Bool = false) async throws {
            try await capturePanel(PaperAssistantView(c: client, nav: client.nav, s: state), name, compact: compact)
        }
        if captures { try await snapshot("empty-library-en", true) }
        if let file = ProcessInfo.processInfo.environment["OPENMOLLAB_PAPER_PACK_FIXTURE"] {
            let sample = PaperAssistantState()
            sample.prepare(workspace: home, project: "example", lang: .zh)
            sample.importPack(URL(fileURLWithPath: file))
            try check(sample.packs.count == 1 && sample.shelfRows.count == 3 && sample.catalog == nil,
                      "read a standalone generic example without the Anthropic catalog")
            sample.packQuery = "双语标点"
            try check(sample.reading?.entry == 2, "find a Chinese term in a generic pack")
            sample.packQuery = "punctuation"
            try check(sample.reading?.entry == 2, "find an English term in a generic pack")
        }
        let first = try PaperPack.encode(title: "Reading list · Typography", entries: [
            .init(title: "Reading on small screens", summary: "A reading list on type size, line length and contrast."),
            .init(title: "Typography in bilingual documents", summary: "Compare punctuation and spacing across editions."),
            .init(title: "Text and page layout"),
            .init(title: "Space between lines", summary: "Compare the examples on pages 8 and 12.")
        ])
        let second = try PaperPack.encode(title: "Observing the night sky", entries: [
            .init(title: "The northern sky"), .init(title: "Seasonal changes"),
            .init(title: "Cloud cover"), .init(title: "Reading a star chart")
        ])
        let file = home.appendingPathComponent("Reading list.omlpapers")
        try first.write(to: file)
        state.importPack(file)
        let firstID = PaperFile.hash(first)
        let secondID = PaperFile.hash(second)
        let key = PaperKeys.entry(firstID, 4)
        state.importPack(file)
        try check(state.error == nil && state.packs.count == 1 && state.shelfRows.count == 4, "read and deduplicate a pack")
        state.packSelection = key
        guard let reading = state.reading, reading.entry == 4 else { throw AppError(text: "Expected paper pack entry 4") }
        state.memo(reading).wrappedValue = "private library annotation"
        state.review(reading)
        try check(state.preview?.text.contains("Space between lines") == true
                  && state.preview?.text.contains("private library annotation") == false, "preview uses only pack source")
        state.preview = nil
        state.save(reading)
        guard let note = state.note else { throw AppError(text: "Expected a saved note") }
        try check(note.pack == firstID && note.entry == 4, "save exact source")
        try state.filing.createFolder("Reading", for: key)
        try state.filing.createGroup("Reading club", for: key)
        try state.filing.addTags("#review #排版", to: key)
        try state.filing.assignFolder("Reading", to: firstID)
        try state.filing.setGroup("Reading club", for: firstID, included: true)
        try state.filing.addTags("#reading #design", to: firstID)
        try state.filing.addTags("#review #note", to: note.id)
        state.packQuery = "#review #排版"
        try check(state.shelfRows.map(\.id) == [key] && state.reading?.entry == 4, "entry tag search")
        state.packQuery = "#no-match"
        try check(state.shelfRows.isEmpty && state.reading == nil, "no selection under empty filters")
        state.importPack(second)
        state.packSelection = PaperKeys.entry(secondID, 4)
        guard let other = state.reading else { throw AppError(text: "Expected second source") }
        try check(other.entry == 4 && other.pack == secondID && state.memo(other).wrappedValue.isEmpty,
                  "same entry number keeps independent drafts")
        state.openSource(of: note)
        try check(state.openedPackID == firstID && state.reading?.entry == 4 && state.memo(reading).wrappedValue == "private library annotation",
                  "return from note to original entry")
        state.filing.setTagFilter("排版")
        state.save(reading)
        try check(state.note?.id == note.id && !state.filing.hasFilters && state.packSelection == key,
                  "saving a note reveals it without changing the selected source")
        state.showShelf()
        try check(state.shelfRows.count == 3, "summary rows")
        let previousLanguage = state.lang
        state.lang = .en
        let englishDate = state.noteDate(note.date)
        state.lang = .zh
        let chineseDate = state.noteDate(note.date)
        try check(englishDate != chineseDate && !englishDate.contains("年")
                  && state.shelfRows.first(where: { $0.id == note.id })?.detail.contains(chineseDate) == true,
                  "shelf and note dates follow the reader language")
        state.lang = previousLanguage
        state.filing.setFolderFilter(.named("Reading"))
        state.filing.setGroupFilter("Reading club")
        state.filing.setTagFilter("review")
        try check(state.shelfRows.map(\.id) == [key], "combine folder, group and tag across packs")
        state.filing.clearFilters()
        state.shelfQuery = "lines #review"
        state.shelfKind = .entries
        try check(state.shelfRows.map(\.id) == [key], "combined keyword and tag")
        state.shelfKind = .all
        state.shelfQuery = ""
        let sample = home.appendingPathComponent("Field notes.pdf")
        try Self.samplePaper().write(to: sample)
        state.openPDF(url: sample)
        try await waitForReader(state)
        guard let record = state.document?.record else { throw AppError(text: "Expected a local PDF") }
        try state.filing.addTags("#sky #review", to: record.id)
        state.recordFilter = "Field #sky"
        state.noteFilter = "private #note"
        try check(state.visibleRecords.map(\.id) == [record.id] && state.visibleNotes.map(\.id) == [note.id], "PDF and note filters")
        state.showShelf()
        state.shelfQuery = "#review"
        try check(Set(state.shelfRows.map(\.id)) == [note.id, record.id, key], "search across sources")
        state.shelfQuery = ""
        state.shelfSelection = firstID
        state.message = nil
        if captures {
            for lang in [AppLang.en, .zh] {
                state.lang = lang
                let source = lang == .zh ? "待读" : "Reading"
                let club = lang == .zh ? "读书会" : "Reading club"
                if let assigned = state.filing.folder(for: firstID), assigned != source {
                    try state.filing.renameFolder(assigned, to: source)
                }
                if let assigned = state.filing.groups(for: firstID).first, assigned != club {
                    try state.filing.renameGroup(assigned, to: club)
                }
                if lang == .zh {
                    try state.filing.renameTag("design", to: "设计")
                    try state.filing.renameTag("reading", to: "本周")
                }
                try await snapshot("library-" + lang.rawValue)
                try await snapshot("library-small-" + lang.rawValue, true)
                state.openPack(firstID, entry: 4)
                try await snapshot("pack-" + lang.rawValue, true)
                state.showShelf()
                if lang == .zh {
                    try state.filing.renameFolder(source, to: "Reading")
                    try state.filing.renameGroup(club, to: "Reading club")
                    try state.filing.renameTag("设计", to: "design")
                    try state.filing.renameTag("本周", to: "reading")
                }
            }
        }
        state.prepare(workspace: home, project: "different", lang: .zh)
        try check(!state.hasShelfItems && state.filing.folderNames.isEmpty && state.filing.tagNames.isEmpty, "isolated project")
        state.prepare(workspace: home, project: "", lang: .en)
        try await waitForShelf(state)
        state.shelfQuery = "#review #排版"
        try check(state.packs.count == 2 && state.shelfRows.map(\.id) == [key] && state.filing.folder(for: key) == "Reading",
                  "reopen organization and pack content")
        let bad = [
            #"{"schema":"openmollab.paper-pack/v1","title":"A","entries":[]}"#,
            #"{"schema":"openmollab.paper-pack/v1","title":"A","entries":[{"title":"one","title":"two"}]}"#,
            #"{"schema":"openmollab.paper-pack/v1","title":"A","entries":[{"title":"Q","url":"file:///untrusted"}]}"#,
            #"{"schema":"openmollab.paper-catalog/v1","title":"A","entries":[{"title":"Q"}]}"#
        ]
        for value in bad {
            state.error = nil
            state.importPack(Data(value.utf8))
            try check(state.error != nil && state.catalog == nil && state.packs.count == 2 && state.openedPackID == nil, "reject malformed packs")
        }
        try check(try PaperPack.scan(in: library.scope).skipped == 0, "no partial file")
        let badScope = try PaperFile.folder(root, named: "damaged-packs")
        let dir = try PaperFile.folder(badScope, named: "packs")
        let conflict = dir.appendingPathComponent(firstID + ".omlpapers")
        try second.write(to: conflict)
        let link = dir.appendingPathComponent(secondID + ".omlpapers")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: file)
        for data in [first, second] {
            var refused = false
            do { _ = try PaperPack.install(data, in: badScope) } catch { refused = true }
            try check(refused, "corrupt or linked name must not be replaced")
        }
        let scanned = try PaperPack.scan(in: badScope)
        try check(try scanned.packs.isEmpty && scanned.skipped == 2 && Data(contentsOf: conflict) == second
                  && Data(contentsOf: file) == first, "preserve both conflicting files")
        print("Paper library · empty start, two packs, PDF, note, #tag search, isolation, source links and corrupt-file guards: PASS")
    }

    private func runLargeShelfSmoke() async throws {
        let home = try PaperFile.folder(root, named: "large-library")
        let inbox = try PaperLibrary(workspace: home, project: "")
        let state = PaperAssistantState()
        for prefix in ["Book A", "Book B"] {
            let items = (1...500).map { PaperPack.Entry(title: "\(prefix) · \($0)") }
            let data = try PaperPack.encode(title: prefix, entries: items)
            _ = try PaperPack.install(data, in: inbox.scope)
        }
        state.prepare(workspace: home, project: "", lang: .en)
        state.prepare(workspace: home, project: "other", lang: .zh)
        try await waitForShelf(state)
        guard state.packs.isEmpty else { throw AppError(text: "Stale packs after changing projects") }
        state.prepare(workspace: home, project: "", lang: .en)
        try await waitForShelf(state)
        state.shelfKind = .entries
        try await waitForShelf(state)
        guard state.shelfRows.count == 1000, let last = state.shelfRows.last else {
            throw AppError(text: "Large library scan lost rows")
        }
        try state.filing.createFolder("Priority", for: last.id)
        try state.filing.addTags("#review", to: last.id)
        state.filing.setFolderFilter(.named("Priority"))
        state.shelfQuery = "Non-matching"
        state.shelfQuery = "500 #review"
        try await waitForShelf(state)
        guard state.shelfRows.map(\.id) == [last.id] else { throw AppError(text: "Stale search in large library") }
        state.openShelfRow(last)
        guard state.reading?.title == last.title, state.reading?.entry == 500 else {
            throw AppError(text: "Large library jump did not reveal exact entry")
        }
        state.showShelf()
        try await waitForShelf(state)
        guard state.filing.folderFilter == .named("Priority"), state.shelfRows.map(\.id) == [last.id] else {
            throw AppError(text: "Library filters were lost on return")
        }
        state.shelfQuery = "Book"
        state.prepare(workspace: home, project: "other", lang: .zh)
        try await Task.sleep(nanoseconds: 140_000_000)
        guard state.matchedPackEntries.isEmpty && !state.searchingPacks && state.shelfRows.isEmpty else {
            throw AppError(text: "Late result reached an unrelated project")
        }
        print("Paper library · 1,000 entries, latest search, filter history and project changes: PASS")
    }

    private func waitForShelf(_ state: PaperAssistantState) async throws {
        for _ in 0..<1500 where state.scanningPacks || state.searchingPacks {
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        if state.scanningPacks || state.searchingPacks { throw AppError(text: "Library scan timed out") }
        if let error = state.error { throw error }
    }

    private func waitForReader(_ state: PaperAssistantState? = nil) async throws {
        let reader = state ?? client.paperState
        for _ in 0..<1500 where reader.loading { try await Task.sleep(nanoseconds: 20_000_000) }
        if reader.loading { throw AppError(text: "PDF timeout") }
        if let error = reader.error { throw error }
    }

    private static func samplePaper(firstLine: String = "Introduction to the night sky") throws -> Data {
        let data = NSMutableData()
        var media = CGRect(x: 0, y: 0, width: 420, height: 560)
        guard let consumer = CGDataConsumer(data: data), let cg = CGContext(consumer: consumer, mediaBox: &media, nil) else {
            throw AppError(text: "Could not create sample PDF")
        }
        for line in [firstLine, "An observatory reports a clear view", "Uncertainties remain"] {
            cg.beginPDFPage(nil)
            cg.textPosition = CGPoint(x: 20, y: 500)
            let styled = NSAttributedString(string: line, attributes: [.font: NSFont.systemFont(ofSize: 14)])
            CTLineDraw(CTLineCreateWithAttributedString(styled), cg)
            cg.endPDFPage()
        }
        cg.closePDF()
        return data as Data
    }

    private func captureReader(_ name: String) async throws {
        try await capturePanel(PaperAssistantView(c: client, nav: client.nav, s: client.paperState), name)
    }

    func capturePanel<V: View>(_ content: V, _ name: String, compact: Bool = false) async throws {
        let view = NSHostingView(rootView: content)
        let rect = NSRect(x: 0, y: 0, width: compact ? 890 : 1120, height: compact ? 560 : 730)
        let host = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
        host.isReleasedWhenClosed = false
        host.contentView = view
        view.frame = rect
        view.layoutSubtreeIfNeeded()
        try await Task.sleep(nanoseconds: 320_000_000)
        view.layoutSubtreeIfNeeded()
        guard let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { throw AppError(text: "No bitmap") }
        view.cacheDisplay(in: view.bounds, to: bitmap)
        guard let bytes = bitmap.representation(using: .png, properties: [:]) else { throw AppError(text: "No PNG") }
        try bytes.write(to: root.appendingPathComponent(name + ".png"))
        host.contentView = nil
    }
}
