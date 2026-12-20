import CryptoKit
import Darwin
import Foundation

extension AppLang {
    func paper(_ zh: String, _ en: String) -> String { self == .zh ? zh : en }
}

struct PaperError: LocalizedError {
    let zh: String
    let en: String
    init(_ zh: String, _ en: String) { self.zh = zh; self.en = en }
    var errorDescription: String? { en }
    func message(_ lang: AppLang) -> String { lang.paper(zh, en) }
    static let invalid = PaperError("文件不完整或未通过校验，请重新下载原包。", "This file failed verification. Download a fresh copy.")
    static let unreadable = PaperError("无法读取此本地文件。", "Unable to read this local file.")
    static let tooLarge = PaperError("文件过大，请使用较小的文件。", "This file exceeds the size limit.")
}

enum PaperFile {
    static let pdfLimit = 40 * 1024 * 1024
    static let packLimit = 2 * 1024 * 1024

    static func hash(_ data: Data) -> String {
        let hex = Array("0123456789abcdef".utf8)
        var bytes = [UInt8]()
        bytes.reserveCapacity(64)
        for byte in SHA256.hash(data: data) {
            bytes.append(hex[Int(byte >> 4)])
            bytes.append(hex[Int(byte & 15)])
        }
        return String(decoding: bytes, as: UTF8.self)
    }

    // Open once, then check the descriptor. A pipe, directory or symlink must
    // never be treated as a PDF, and the read limit also applies to growing files.
    static func read(_ url: URL, limit: Int) throws -> Data {
        guard url.isFileURL, (url.host ?? "").isEmpty, limit > 0 else { throw PaperError.unreadable }
        let fd = url.withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else { return -1 }
            return Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        }
        guard fd >= 0 else { throw PaperError.unreadable }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? file.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { throw PaperError.unreadable }
        guard info.st_size <= limit else { throw PaperError.tooLarge }
        var bytes = Data()
        while let chunk = try file.read(upToCount: min(65_536, limit + 1 - bytes.count)), !chunk.isEmpty {
            bytes.append(chunk)
            guard bytes.count <= limit else { throw PaperError.tooLarge }
        }
        return bytes
    }

    static func folder(_ dir: URL, named name: String) throws -> URL {
        let url = dir.appendingPathComponent(name, isDirectory: true)
        let fm = FileManager.default
        if !fm.fileExists(atPath: url.path) {
            try fm.createDirectory(at: url, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        }
        let values = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard values.isDirectory == true, values.isSymbolicLink != true else { throw PaperError.unreadable }
        return url
    }
}

struct PaperChapter: Codable, Identifiable {
    let id: Int
    let slug: String
    let zh: String
    let en: String
    func title(_ lang: AppLang) -> String { lang.paper(zh, en) }
}

enum PaperEvidence: String, Codable, CaseIterable {
    case genomes, dna, rna, structures, protein, spectra, imaging
    var supported: Bool { self == .genomes || self == .dna || self == .rna }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .genomes: return lang.paper("基因组", "Genomes")
        case .dna: return lang.paper("DNA 读段", "DNA reads")
        case .rna: return lang.paper("RNA 读段", "RNA reads")
        case .structures: return lang.paper("结构", "Structures")
        case .protein: return lang.paper("蛋白数据库", "Protein databases")
        case .spectra: return lang.paper("质谱", "Mass spectra")
        case .imaging: return lang.paper("脑电与磁共振", "EEG and MRI")
        }
    }
}

struct Conjecture: Codable, Identifiable {
    let id: Int
    let chapter: Int
    let position: Int
    let version: Int
    let status: String
    let zh: String
    let en: String
    let synopsisZh: String
    let synopsisEn: String
    let keywords: String
    let evidence: [PaperEvidence]
    let figure: String?
    let page: Int?

    var number: String { "\(PaperCatalog.roman(chapter)).\(PaperCatalog.roman(position))" }
    var url: URL { PaperCatalog.home.appendingPathComponent(String(id)) }
    var versionURL: URL { url.appendingPathComponent("v\(version)") }
    var isFinding: Bool { status == "finding" }
    var hasRelatedData: Bool { evidence.contains(where: \.supported) }
    func statusLabel(_ lang: AppLang) -> String {
        isFinding ? lang.paper("已有实验支持", "Finding") : lang.paper("待验证猜想", "Conjecture")
    }
    func question(_ lang: AppLang) -> String { lang.paper(zh, en) }
    func synopsis(_ lang: AppLang) -> String { lang.paper(synopsisZh, synopsisEn) }
    func matches(_ query: String) -> Bool {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if q.isEmpty { return true }
        if q.hasPrefix("#") { return Int(q.dropFirst()) == id }
        if let exact = Int(q) { return exact == id }
        if q.contains(".") && (q.uppercased() == number || q == "\(chapter).\(position)") { return true }
        let text = [zh, en, synopsisZh, synopsisEn, keywords, figure ?? ""].joined(separator: " ")
        return q.split(whereSeparator: \.isWhitespace).allSatisfy { text.localizedCaseInsensitiveContains(String($0)) }
    }
}

struct PaperCatalog: Codable {
    static let home = URL(string: "https://conjectures.claude.com/genome-gazing")!
    static let introduction = URL(string: "https://www.anthropic.com/conjectures")!
    static let paperURL = URL(string: "https://assets.claude.com/2f8597c2309bb90e3d0ff585508583bc4a045f3b.pdf")!
    static let paperSHA = "ebfa569e18e406e709184356c5f143b25c93129565b8b4c78cdb4bfde1c3a44c"
    static let paperTitle = "Scaling agentic discovery reveals anomalous biological phenomena"
    // Pin the unmodified release payload. The package never supplies executable
    // instructions, filesystem paths, URLs to open, or a trust key of its own.
    static let digest = "47d2d8f9e80fafdfbbaef4e6db6a431af0dd8e92f01f2fec1d9d8bfba1d99f13"
    let schema: String
    let publication: String
    let revision: Int
    let chapters: [PaperChapter]
    let entries: [Conjecture]

    static func roman(_ value: Int) -> String {
        guard (1...99).contains(value) else { return "" }
        var n = value, result = ""
        for (base, token) in [(90,"XC"), (50,"L"), (40,"XL"), (10,"X"), (9,"IX"), (5,"V"), (4,"IV"), (1,"I")] {
            while n >= base { result += token; n -= base }
        }
        return result
    }

    static func decode(_ bytes: Data) throws -> Self {
        guard bytes.count <= PaperFile.packLimit, PaperFile.hash(bytes) == digest else { throw PaperError.invalid }
        let book = try JSONDecoder().decode(Self.self, from: bytes)
        guard book.schema == "openmollab.paper-catalog/v1", book.chapters.map(\.id) == Array(1...8),
              book.entries.count == 270, Set(book.entries.map(\.id)).count == book.entries.count,
              book.entries.allSatisfy({ (1...8).contains($0.chapter) && (1...99).contains($0.position)
                  && $0.id > 0 && $0.version > 0 && ["conjecture", "finding"].contains($0.status)
                  && $0.zh.isEmpty == false && $0.en.isEmpty == false && ($0.page == nil) == ($0.figure == nil)
                  && (1...53).contains($0.page ?? 1) }) else { throw PaperError.invalid }
        return book
    }

    static func install(_ url: URL, to folder: URL) throws -> (Self, Bool) {
        try install(PaperFile.read(url, limit: PaperFile.packLimit), to: folder)
    }

    static func install(_ bytes: Data, to folder: URL) throws -> (Self, Bool) {
        let book = try decode(bytes)
        return (book, try PaperPack.storeCatalog(bytes, in: folder))
    }
}
