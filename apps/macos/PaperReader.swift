import Foundation
import PDFKit

struct PaperIndex {
    typealias Hit = (page: Int, excerpt: String, score: Double)
    private struct Window {
        let text: String
        let counts: [String: Int]
        let length: Int
    }
    private let pages: [[Window]]

    init(_ input: [String]) {
        pages = input.prefix(PaperDocument.maxPages).map { page in
            let s = Array(page.unicodeScalars.prefix(PaperDocument.maxScalars))
            var windows: [Window] = []
            var start = 0
            while start < s.count {
                let end = min(start + 360, s.count)
                // Keep exactly the original text but avoid cutting an English
                // word in half at either edge of an overlapping passage.
                var lower = start, upper = end
                if start > 0 && Self.word(s[start - 1]) {
                    while lower < min(start + 32, end) && Self.word(s[lower]) { lower += 1 }
                    if lower == start + 32 { lower = start }
                }
                if end < s.count && Self.word(s[end]) {
                    while upper > max(end - 32, lower) && Self.word(s[upper - 1]) { upper -= 1 }
                    if end - upper == 32 { upper = end }
                }
                let raw = String(String.UnicodeScalarView(s[lower..<upper])).trimmingCharacters(in: .whitespacesAndNewlines)
                let terms = Self.tokens(raw)
                if !terms.isEmpty {
                    var counts: [String: Int] = [:]
                    for t in terms { counts[t, default: 0] += 1 }
                    windows.append(Window(text: raw, counts: counts, length: terms.count))
                }
                if end == s.count { break }
                start += 276
            }
            return windows
        }
    }

    func search(_ query: String, limit: Int = 5) -> [Hit] {
        guard limit > 0, query.unicodeScalars.prefix(129).count <= 128 else { return [] }
        let terms = Set(Self.tokens(query).filter { !Self.stopWords.contains($0) })
        guard !terms.isEmpty else { return [] }
        var hits: [Hit] = []
        for (i, windows) in pages.enumerated() {
            var best: Hit?
            for w in windows {
                var matched = 0, frequency = 0
                for t in terms {
                    if let n = w.counts[t] {
                        matched += 1
                        frequency += min(4, n)
                    }
                }
                guard matched > 0 else { continue }
                let coverage = Double(matched) / Double(terms.count)
                let f = Double(frequency)
                let score = 10 * coverage + (w.text.localizedCaseInsensitiveContains(query) ? 4 : 0) + f / (f + 1 + Double(w.length) / 80)
                if score > (best?.score ?? -1) { best = (i + 1, w.text, score) }
            }
            if let best = best { hits.append(best) }
        }
        hits.sort { $0.score == $1.score ? $0.page < $1.page : $0.score > $1.score }
        return Array(hits.prefix(min(limit, 20)))
    }

    private static func word(_ scalar: Unicode.Scalar) -> Bool {
        scalar.isASCII && CharacterSet.alphanumerics.contains(scalar)
    }

    private static let stopWords: Set<String> = ["a", "an", "of", "the", "in", "do", "does", "did", "is", "are", "and", "to", "for", "this", "what", "how", "which", "的", "在", "是", "了", "吗", "与"]

    private static func tokens(_ raw: String) -> [String] {
        let s = raw.folding(options: [.caseInsensitive, .widthInsensitive],
                            locale: Locale(identifier: "en_US_POSIX"))
        var out: [String] = [], word = ""
        var previousHan: String?
        func flush() {
            if !word.isEmpty { out.append(word); word = "" }
        }
        for c in s.unicodeScalars {
            switch c.value {
            case 0x3400...0x4DBF, 0x4E00...0x9FFF, 0xF900...0xFAFF,
                 0x20000...0x2FA1F, 0x30000...0x323AF:
                flush()
                let h = String(c)
                out.append(h)
                if let p = previousHan { out.append(p + h) }
                previousHan = h
            default:
                previousHan = nil
                if CharacterSet.alphanumerics.contains(c) {
                    word.unicodeScalars.append(c)
                } else { flush() }
            }
        }
        flush()
        return out
    }
}


struct PaperExcerpt: Identifiable, Equatable {
    let page: Int
    let text: String
    var id: Int { page }
    var label: String { "[p. \(page)]" }
}

struct PaperRecord: Identifiable, Codable, Equatable {
    let id: String
    let title: String
    let pages: Int
    let added: Date
    var isCollectionPaper: Bool { id == PaperCatalog.paperSHA }

    static func validKey(_ key: String) -> Bool {
        key.utf8.count == 64 && key.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    static func all(in root: URL) throws -> [Self] {
        let dirs = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        return dirs.compactMap { dir -> Self? in
            let key = dir.lastPathComponent
            guard validKey(key), let checked = try? PaperFile.folder(root, named: key),
                  let bytes = try? PaperFile.read(checked.appendingPathComponent("metadata.json"), limit: 8192),
                  let meta = try? JSONDecoder().decode(Self.self, from: bytes), meta.id == key,
                  (1...PaperDocument.maxPages).contains(meta.pages), !meta.title.isEmpty else { return nil }
            return meta
        }.sorted { $0.added > $1.added }
    }

    func source(in root: URL) throws -> URL {
        guard Self.validKey(id) else { throw PaperError.invalid }
        return try PaperFile.folder(root, named: id).appendingPathComponent("paper.pdf")
    }
}

/// Constructed on a worker using a separate PDFKit instance from the visible view.
/// Excerpts always retain a one-based physical PDF page and exact source text.
struct PaperDocument {
    static let maxPages = 300
    static let maxScalars = 8192
    let record: PaperRecord
    let data: Data
    let index: PaperIndex
    let pages: [String]
    let overview: [PaperExcerpt]
    let truncated: Bool
    let emptyPages: Int

    func passage(on page: Int, panel: String? = nil) -> PaperExcerpt? {
        guard (1...pages.count).contains(page) else { return nil }
        var text = pages[page - 1].trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if record.isCollectionPaper, let panel, let letter = panel.first(where: \.isLetter),
           let last = panel.last(where: \.isLetter),
           let range = text.range(of: "(\(letter))") {
            text = String(text[range.lowerBound...])
            if let lastLabel = text.range(of: "(\(last))"),
               let stop = text.range(of: #"\([a-z]\)"#, options: .regularExpression, range: lastLabel.upperBound..<text.endIndex) {
                text = String(text[..<stop.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        return PaperExcerpt(page: page, text: String(text.unicodeScalars.prefix(600)))
    }

    func excerpts(_ query: String, limit: Int = 8) -> [PaperExcerpt] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if q.isEmpty { return Array(overview.prefix(max(0, limit))) }
        return index.search(q, limit: limit).map { PaperExcerpt(page: $0.page, text: $0.excerpt) }
    }

    static func load(_ url: URL, in root: URL, expected: String? = nil) throws -> Self {
        let data = try PaperFile.read(url, limit: PaperFile.pdfLimit)
        return try load(data, filename: url.deletingPathExtension().lastPathComponent, in: root, expected: expected)
    }

    static func load(_ data: Data, filename: String, in root: URL, expected: String? = nil) throws -> Self {
        guard data.count <= PaperFile.pdfLimit else { throw PaperError.tooLarge }
        let id = PaperFile.hash(data)
        guard expected == nil || expected == id else { throw PaperError.invalid }
        guard data.prefix(1024).range(of: Data("%PDF-".utf8)) != nil, let pdf = PDFDocument(data: data) else {
            throw PaperError("无法解析 PDF，请检查文件是否完整。", "Unable to parse this PDF. Check the file.")
        }
        guard !pdf.isLocked, pdf.allowsCopying else {
            throw PaperError("PDF 已加密或禁止提取文字。", "This PDF is locked or prohibits text extraction.")
        }
        guard (1...maxPages).contains(pdf.pageCount) else {
            throw PaperError("请选择 1 至 300 页的 PDF。", "Select a PDF with 1 to 300 pages.")
        }
        var truncated = false, empty = 0
        var pages: [String] = []
        for i in 0..<pdf.pageCount {
            try Task.checkCancellation()
            let page = autoreleasepool { () -> String in
                guard let text = pdf.page(at: i)?.string else { return "" }
                let prefix = text.unicodeScalars.prefix(maxScalars)
                if prefix.endIndex != text.unicodeScalars.endIndex { truncated = true }
                return String(prefix)
            }
            if page.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { empty += 1 }
            pages.append(page)
        }
        let dir = try PaperFile.folder(root, named: id)
        let meta = dir.appendingPathComponent("metadata.json")
        let copy = dir.appendingPathComponent("paper.pdf")
        let old = try? JSONDecoder().decode(PaperRecord.self, from: PaperFile.read(meta, limit: 8192))
        let pdfTitle = (pdf.documentAttributes?[PDFDocumentAttribute.titleAttribute] as? String) ?? ""
        let candidate = !pdfTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? pdfTitle : filename
        let brief = String(candidate.unicodeScalars.prefix(200)).components(separatedBy: .controlCharacters)
            .joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
        let clean = brief.isEmpty ? "PDF · \(id.prefix(8))" : brief
        let title = id == PaperCatalog.paperSHA ? PaperCatalog.paperTitle : clean
        let record: PaperRecord
        if let old, old.id == id, old.pages == pdf.pageCount, !old.title.isEmpty { record = old }
        else { record = PaperRecord(id: id, title: title, pages: pdf.pageCount, added: Date()) }
        let index = PaperIndex(pages)
        let overview = Self.representativePassages(pages)
        try Task.checkCancellation()
        if (try? PaperFile.read(copy, limit: PaperFile.pdfLimit)) != data {
            try data.write(to: copy, options: .atomic)
        }
        if record != old { try JSONEncoder().encode(record).write(to: meta, options: .atomic) }
        return Self(record: record, data: data, index: index, pages: pages, overview: overview, truncated: truncated, emptyPages: empty)
    }

    private static func representativePassages(_ pages: [String]) -> [PaperExcerpt] {
        var out: [PaperExcerpt] = []
        let groups = [["abstract", "summary", "摘要"], ["introduction", "background", "引言", "背景"],
                      ["results", "findings", "we found", "结果", "发现"],
                      ["limitations", "limitations of", "uncertain", "局限", "不足"],
                      ["discussion", "conclusion", "讨论", "结论"]]
        for terms in groups {
            for (i, text) in pages.prefix(100).enumerated() where !out.contains(where: { $0.page == i + 1 }) {
                guard let start = terms.compactMap({ text.range(of: $0, options: .caseInsensitive)?.lowerBound }).min() else { continue }
                let sample = String(text[start...].prefix(540))
                guard sample.count > 60 else { continue }
                out.append(PaperExcerpt(page: i + 1, text: sample))
                break
            }
        }
        for (i, page) in pages.enumerated() where out.count < 4 && !out.contains(where: { $0.page == i + 1 }) {
            let text = page.trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { out.append(PaperExcerpt(page: i + 1, text: String(text.prefix(540)))) }
        }
        return out.sorted { $0.page < $1.page }
    }
}

/// This is the only PDF network path. A human must request the fixed, public
/// paper. Refuse redirects and verify the published snapshot before parsing.
private final class PaperDownloadPolicy: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

enum PaperDownload {
    static func fetch() async throws -> Data {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 45
        config.timeoutIntervalForResource = 100
        config.httpShouldSetCookies = false
        config.urlCredentialStorage = nil
        config.urlCache = nil
        let session = URLSession(configuration: config, delegate: PaperDownloadPolicy(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        let (stream, response) = try await session.bytes(from: PaperCatalog.paperURL)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              http.url == PaperCatalog.paperURL, http.expectedContentLength <= PaperFile.pdfLimit else {
            throw PaperError("论文下载失败，可从官网手动下载并导入。", "Download failed. You can import the PDF from the source site.")
        }
        var bytes = Data()
        for try await byte in stream {
            guard bytes.count < PaperFile.pdfLimit else { throw PaperError.tooLarge }
            bytes.append(byte)
        }
        guard PaperFile.hash(bytes) == PaperCatalog.paperSHA else { throw PaperError.invalid }
        return bytes
    }
}
