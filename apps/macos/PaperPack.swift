import Darwin
import Foundation

struct PaperPack: Identifiable {
    let id: String
    let title: String
    let entries: [Entry]
    let entryKeys: [String]

    private init(id: String, title: String, entries: [Entry]) {
        self.id = id
        self.title = title
        self.entries = entries
        entryKeys = entries.indices.map { PaperKeys.entry(id, $0 + 1) }
    }

    struct Entry: Encodable {
        let title: String
        let summary: String
        let citation: String
        let doi: String

        init(title: String, summary: String = "", citation: String = "", doi: String = "") {
            self.title = title
            self.summary = summary
            self.citation = citation
            self.doi = doi
        }
    }

    private static let schema = "openmollab.paper-pack/v1"
    private static let byteLimit = PaperFile.packLimit
    private static let entryLimit = 500
    private static let packLimit = 128
    private static let directoryLimit = 512
    private static let suffix = ".omlpapers"
    private static let dirFlags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC

    private struct Wire: Encodable {
        let schema: String
        let title: String
        let entries: [Entry]
    }

    private static func validText(_ value: String, _ limit: Int, required: Bool = false) -> Bool {
        guard value.utf8.count <= limit else { return false }
        if required && value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return false }
        return !value.unicodeScalars.contains {
            let n = $0.value
            return (n < 32 && n != 9 && n != 10 && n != 13) || (127...159).contains(n)
        }
    }

    static func encode(title: String, entries: [Entry]) throws -> Data {
        guard entries.count <= entryLimit else { throw PaperError.tooLarge }
        guard !entries.isEmpty, validText(title, 256, required: true),
              entries.allSatisfy({
                  validText($0.title, 2048, required: true) && validText($0.summary, 8192)
                     && validText($0.citation, 8192) && validText($0.doi, 512)
              }) else { throw PaperError.invalid }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(Wire(schema: schema, title: title, entries: entries))
        guard data.count <= byteLimit else { throw PaperError.tooLarge }
        return data
    }

    // Parse only this document shape. In particular, dictionary decoding must
    // not silently discard duplicate keys or accept nested unknown values.
    private struct Parser {
        let bytes: [UInt8]
        var i = 0

        mutating func space() {
            while i < bytes.count {
                switch bytes[i] {
                case 9, 10, 13, 32: i += 1
                default: return
                }
            }
        }

        mutating func eat(_ c: UInt8) -> Bool {
            space()
            guard i < bytes.count, bytes[i] == c else { return false }
            i += 1
            return true
        }

        mutating func need(_ c: UInt8) throws {
            guard eat(c) else { throw PaperError.invalid }
        }

        mutating func string(_ cap: Int, required: Bool = false) throws -> String {
            space()
            let start = i
            try need(34)
            while i < bytes.count {
                // Six source bytes per decoded UTF-8 byte covers \uXXXX.
                guard i - start <= 6 * cap + 1 else { throw PaperError.invalid }
                let b = bytes[i]
                i += 1
                if b == 34 {
                    guard let value = try? JSONDecoder().decode(String.self, from: Data(bytes[start..<i])),
                          PaperPack.validText(value, cap, required: required) else { throw PaperError.invalid }
                    return value
                }
                guard b >= 32 else { throw PaperError.invalid }
                if b == 92 {
                    guard i < bytes.count else { throw PaperError.invalid }
                    i += 1
                }
            }
            throw PaperError.invalid
        }

        mutating func entry() throws -> Entry {
            try need(123)
            var fields: [String: String] = [:]
            repeat {
                let k = try string(8)
                guard fields[k] == nil else { throw PaperError.invalid }
                try need(58)
                let value: String
                switch k {
                case "title": value = try string(2048, required: true)
                case "summary": value = try string(8192)
                case "citation": value = try string(8192)
                case "doi": value = try string(512)
                default: throw PaperError.invalid
                }
                fields[k] = value
            } while eat(44)
            try need(125)
            guard let title = fields["title"] else { throw PaperError.invalid }
            return Entry(title: title, summary: fields["summary"] ?? "",
                         citation: fields["citation"] ?? "", doi: fields["doi"] ?? "")
        }

        mutating func document(id: String) throws -> PaperPack {
            try need(123)
            var seen = Set<String>()
            var title: String?
            var rows: [Entry] = []
            repeat {
                let k = try string(8)
                guard seen.insert(k).inserted else { throw PaperError.invalid }
                try need(58)
                switch k {
                case "schema":
                    guard try string(32) == PaperPack.schema else { throw PaperError.invalid }
                case "title":
                    title = try string(256, required: true)
                case "entries":
                    try need(91)
                    if !eat(93) {
                        repeat {
                            guard rows.count < PaperPack.entryLimit else { throw PaperError.tooLarge }
                            let row = try entry()
                            rows.append(row)
                        } while eat(44)
                        try need(93)
                    }
                default: throw PaperError.invalid
                }
            } while eat(44)
            try need(125)
            space()
            guard i == bytes.count, seen.count == 3, !rows.isEmpty, let title else { throw PaperError.invalid }
            return PaperPack(id: id, title: title, entries: rows)
        }
    }

    private static func decode(_ data: Data, id: String) throws -> PaperPack {
        guard data.count <= byteLimit else { throw PaperError.tooLarge }
        guard String(data: data, encoding: .utf8) != nil else { throw PaperError.invalid }
        var parser = Parser(bytes: Array(data))
        return try parser.document(id: id)
    }

    // The caller supplies a local scope, never a path taken from the pack.
    // In a real library descend from its reader root without following links.
    private static func openScope(_ scope: URL) throws -> Int32 {
        guard scope.isFileURL, (scope.host ?? "").isEmpty else { throw PaperError.invalid }
        let path = scope.path
        guard path.hasPrefix("/"), !path.utf8.contains(0) else { throw PaperError.invalid }
        let parts = path.split(separator: "/").map(String.init)
        guard !parts.contains("."), !parts.contains(".."), !parts.isEmpty else { throw PaperError.invalid }
        guard let index = parts.lastIndex(of: "paper-reader-v1") else {
            // Standalone isolated scopes are useful for tests.
            let fd = Darwin.open(path, dirFlags)
            guard fd >= 0 else { throw PaperError.unreadable }
            return fd
        }
        guard parts.count == index + 2,
              parts[index + 1] == "inbox" || isDigest(parts[index + 1]) else { throw PaperError.invalid }
        let parent = "/" + parts.prefix(index).joined(separator: "/")
        var fd = Darwin.open(parent, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
        guard fd >= 0 else { throw PaperError.unreadable }
        for name in parts[index...] {
            let next = openRelative(fd, name, dirFlags)
            _ = Darwin.close(fd)
            guard next >= 0 else { throw PaperError.unreadable }
            fd = next
        }
        return fd
    }

    private static func openRelative(_ dir: Int32, _ name: String, _ flags: Int32, mode: mode_t = 0) -> Int32 {
        name.withCString { Darwin.openat(dir, $0, flags, mode) }
    }

    private static func directory(in scope: URL, create: Bool) throws -> Int32? {
        let base = try openScope(scope)
        defer { _ = Darwin.close(base) }
        if create && Darwin.mkdirat(base, "packs", mode_t(0o700)) != 0 && errno != EEXIST {
            throw PaperError.unreadable
        }
        let fd = openRelative(base, "packs", dirFlags)
        if fd < 0 {
            if !create && errno == ENOENT { return nil }
            throw PaperError.unreadable
        }
        return fd
    }

    private static func lock(_ fd: Int32, _ operation: Int32) throws {
        while flock(fd, operation | LOCK_NB) != 0 {
            if errno != EINTR { throw PaperError.unreadable }
        }
    }

    private static func isDigest(_ name: String) -> Bool {
        name.utf8.count == 64 && name.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    private static func canonicalID(_ name: String) -> String? {
        guard name.utf8.count == 64 + suffix.utf8.count, name.hasSuffix(suffix) else { return nil }
        let id = String(name.dropLast(suffix.count))
        return isDigest(id) ? id : nil
    }

    private struct Inventory {
        var ids: [String] = []
        var malformed = 0
        var occupied: Int { ids.count + malformed }
    }

    private static func inventory(_ dir: Int32) throws -> Inventory {
        // Opening "." separately does not share the directory position.
        let fd = openRelative(dir, ".", dirFlags)
        guard fd >= 0 else { throw PaperError.unreadable }
        guard let stream = Darwin.fdopendir(fd) else {
            _ = Darwin.close(fd)
            throw PaperError.unreadable
        }
        defer { _ = Darwin.closedir(stream) }
        var result = Inventory()
        var count = 0
        while true {
            errno = 0
            guard let record = Darwin.readdir(stream) else {
                guard errno == 0 else { throw PaperError.unreadable }
                break
            }
            let length = Int(record.pointee.d_namlen)
            let name = withUnsafeBytes(of: &record.pointee.d_name) {
                String(decoding: $0.prefix(length), as: UTF8.self)
            }
            if name == "." || name == ".." { continue }
            count += 1
            guard count <= directoryLimit else { throw PaperError.tooLarge }
            if let id = canonicalID(name) { result.ids.append(id) }
            else if name.lowercased().hasSuffix(suffix) { result.malformed += 1 }
        }
        result.ids.sort()
        return result
    }

    private static func readAt(_ dir: Int32, _ name: String) throws -> Data? {
        let fd = openRelative(dir, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        if fd < 0 {
            if errno == ENOENT { return nil }
            throw PaperError.unreadable
        }
        defer { _ = Darwin.close(fd) }
        var st = stat()
        guard Darwin.fstat(fd, &st) == 0,
              (st.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG), st.st_size >= 0 else { throw PaperError.unreadable }
        guard st.st_size <= off_t(byteLimit) else { throw PaperError.tooLarge }
        var data = Data()
        data.reserveCapacity(Int(st.st_size))
        var buffer = [UInt8](repeating: 0, count: 32 * 1024)
        while true {
            let n = buffer.withUnsafeMutableBytes {
                Darwin.read(fd, $0.baseAddress, min($0.count, byteLimit - data.count + 1))
            }
            if n < 0 {
                if errno == EINTR { continue }
                throw PaperError.unreadable
            }
            if n == 0 { return data }
            guard n <= byteLimit - data.count else { throw PaperError.tooLarge }
            data.append(contentsOf: buffer.prefix(n))
        }
    }

    private static func writeAll(_ data: Data, to fd: Int32) throws {
        try data.withUnsafeBytes { (raw: UnsafeRawBufferPointer) in
            guard let first = raw.baseAddress else { throw PaperError.invalid }
            var offset = 0
            while offset < raw.count {
                let n = Darwin.write(fd, first.advanced(by: offset), raw.count - offset)
                if n < 0 && errno == EINTR { continue }
                guard n > 0 else { throw PaperError.unreadable }
                offset += n
            }
        }
        while Darwin.fsync(fd) != 0 {
            if errno != EINTR { throw PaperError.unreadable }
        }
    }

    static func install(_ data: Data, in scope: URL) throws -> (PaperPack, Bool) {
        guard data.count <= byteLimit else { throw PaperError.tooLarge }
        let id = PaperFile.hash(data)
        let name = id + suffix
        guard isDigest(id) else { throw PaperError.invalid }
        let pack = try decode(data, id: id)
        guard let dir = try directory(in: scope, create: true) else { throw PaperError.unreadable }
        defer { _ = Darwin.close(dir) }
        try lock(dir, LOCK_EX)

        let existing = try inventory(dir)
        if let baseline = try readAt(dir, name) {
            // Check exact directory spelling, including on case-insensitive APFS.
            guard existing.ids.contains(id), baseline == data else { throw PaperError.invalid }
            return (pack, false)
        }
        guard existing.occupied < packLimit else { throw PaperError.tooLarge }

        let added = try publish(data, name: name, in: dir)
        return (pack, added)
    }

    // Both formats use a fully written private sibling and an exclusive rename.
    // Never replace a modified local catalog while importing a new file.
    static func storeCatalog(_ data: Data, in base: URL) throws -> Bool {
        guard PaperFile.hash(data) == PaperCatalog.digest, base.isFileURL, (base.host ?? "").isEmpty else {
            throw PaperError.invalid
        }
        let dir = Darwin.open(base.path, dirFlags)
        guard dir >= 0 else { throw PaperError.unreadable }
        defer { _ = Darwin.close(dir) }
        try lock(dir, LOCK_EX)
        let name = "genome-gazing.omlpapers"
        if let saved = try readAt(dir, name) {
            guard saved == data else { throw PaperError.invalid }
            return false
        }
        return try publish(data, name: name, in: dir)
    }

    private static func publish(_ data: Data, name: String, in dir: Int32) throws -> Bool {
        let temp = ".paper-pack-" + UUID().uuidString + ".tmp"
        let fd = openRelative(dir, temp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode: 0o600)
        guard fd >= 0 else { throw PaperError.unreadable }
        var published = false
        defer {
            _ = Darwin.close(fd)
            if !published { _ = Darwin.unlinkat(dir, temp, 0) }
        }
        try writeAll(data, to: fd)
        if Darwin.renameatx_np(dir, temp, dir, name, UInt32(RENAME_EXCL)) == 0 {
            published = true
            _ = Darwin.fsync(dir)
            return true
        }
        guard errno == EEXIST else { throw PaperError.unreadable }
        guard let winner = try readAt(dir, name), winner == data else { throw PaperError.invalid }
        return false
    }

    static func scan(in scope: URL) throws -> (packs: [PaperPack], skipped: Int) {
        guard let dir = try directory(in: scope, create: false) else { return ([], 0) }
        defer { _ = Darwin.close(dir) }
        try lock(dir, LOCK_SH)
        let listing = try inventory(dir)
        var skipped = listing.malformed + max(0, listing.ids.count - packLimit)
        var packs: [PaperPack] = []
        for id in listing.ids.prefix(packLimit) {
            try Task.checkCancellation()
            do {
                guard let data = try readAt(dir, id + suffix), PaperFile.hash(data) == id else {
                    skipped += 1
                    continue
                }
                packs.append(try decode(data, id: id))
            } catch {
                skipped += 1
            }
        }
        return (packs, skipped)
    }
}
