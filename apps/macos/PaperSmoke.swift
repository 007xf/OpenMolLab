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
        guard let bundled = reader.bundled else { throw AppError(text: "Missing bundled reading catalog") }
        let sample = root.appendingPathComponent("test.pdf")
        try Self.samplePaper().write(to: sample)
        let pack = root.appendingPathComponent("download.omlpapers")
        try FileManager.default.copyItem(at: bundled, to: pack)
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
        let link = root.appendingPathComponent("link.omlpapers")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: pack)
        try check(rejected { _ = try PaperFile.read(link, limit: PaperFile.packLimit) }, "reject symlink")
        try check(rejected { _ = try PaperFile.read(pack, limit: 10) }, "enforce size limit")
        try check(rejected { _ = try PaperDocument.load(corrupted, in: library.documents) }, "malformed PDF")
        reader.error = nil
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

    private func waitForReader(_ state: PaperAssistantState? = nil) async throws {
        let reader = state ?? client.paperState
        for _ in 0..<1500 where reader.loading { try await Task.sleep(nanoseconds: 20_000_000) }
        if reader.loading { throw AppError(text: "PDF timeout") }
        if let error = reader.error { throw error }
    }

    private static func samplePaper() throws -> Data {
        let data = NSMutableData()
        var media = CGRect(x: 0, y: 0, width: 420, height: 560)
        guard let consumer = CGDataConsumer(data: data), let cg = CGContext(consumer: consumer, mediaBox: &media, nil) else {
            throw AppError(text: "Could not create sample PDF")
        }
        for line in ["Introduction to the night sky", "An observatory reports a clear view", "Uncertainties remain"] {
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
        let content = PaperAssistantView(c: client, nav: client.nav, s: client.paperState)
        let view = NSHostingView(rootView: content)
        let rect = NSRect(x: 0, y: 0, width: 1120, height: 730)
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
