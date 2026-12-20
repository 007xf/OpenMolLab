import Combine
import Darwin
import Foundation

@MainActor
final class PaperFiling: ObservableObject {
    enum FolderFilter: Equatable {
        case all, unfiled, named(String)
    }

    enum FilingError: Error {
        case noScope, loadFailed, invalidKey, invalidName, duplicateName, missingName
        case invalidFile, unsupportedVersion, tooLarge, changedOnDisk, io(Int32)
    }

    private struct Paper: Codable, Equatable {
        var folder: String?
        var groups: [String] = []
        var tags: [String] = []
        var isEmpty: Bool { folder == nil && groups.isEmpty && tags.isEmpty }
    }

    private struct Organization: Codable, Equatable {
        var version = 1
        var folders: [String] = []
        var groups: [String] = []
        var papers: [String: Paper] = [:]
    }

    private struct DirectoryID: Equatable {
        let device: dev_t
        let inode: ino_t
    }

    private static let fileName = "organization.json"
    private static let byteLimit = 8 * 1024 * 1024
    private var scope: URL?
    private var directoryID: DirectoryID?
    private var baseline: Data?
    private var organization = Organization()
    private var tagsByKey: [String: String] = [:]

    @Published private(set) var revision: Int = 0
    private(set) var scopeEpoch = 0
    private(set) var loadProblem: Bool = false
    private(set) var folderFilter: FolderFilter = .all
    private(set) var groupFilter: String?
    private(set) var tagFilter: String?

    init() {}

    var folderNames: [String] { Self.sorted(organization.folders) }
    var groupNames: [String] { Self.sorted(organization.groups) }
    private(set) var tagNames: [String] = []
    var hasFilters: Bool { folderFilter != .all || groupFilter != nil || tagFilter != nil }

    func reset(for scope: URL?) {
        scopeEpoch &+= 1
        self.scope = scope
        directoryID = nil
        baseline = nil
        organization = Organization()
        folderFilter = .all
        groupFilter = nil
        tagFilter = nil
        loadProblem = false
        defer {
            refreshTags()
            revision &+= 1
        }
        guard let scope else { return }
        do {
            let fd = try Self.openScope(scope)
            defer { _ = Darwin.close(fd) }
            let id = try Self.getDirectoryID(fd)
            let data = try Self.read(fd)
            let state = try data.map { try Self.decode($0) } ?? Organization()
            directoryID = id
            baseline = data
            organization = state
        } catch {
            loadProblem = true
        }
    }

    func folder(for key: String) -> String? { organization.papers[key]?.folder }
    func groups(for key: String) -> [String] { Self.sorted(organization.papers[key]?.groups ?? []) }
    func tags(for key: String) -> [String] { Self.sorted(organization.papers[key]?.tags ?? []) }

    // Immutable copy-on-write values let large searches leave the main actor.
    // The predicate never outlives the project ticket that requested the search.
    func predicate(required: [String]) -> @Sendable (String) -> Bool {
        guard hasFilters || !required.isEmpty else { return { _ in true } }
        let tags = required.compactMap { tagsByKey[Self.fold($0)] }
        guard tags.count == required.count else { return { _ in false } }
        let papers = organization.papers
        return { [folderFilter, groupFilter, tagFilter] key in
            let paper = papers[key]
            switch folderFilter {
            case .all: break
            case .unfiled: guard paper?.folder == nil else { return false }
            case let .named(name): guard paper?.folder == name else { return false }
            }
            if let groupFilter, paper?.groups.contains(groupFilter) != true { return false }
            if let tagFilter, paper?.tags.contains(tagFilter) != true { return false }
            return tags.allSatisfy { paper?.tags.contains($0) == true }
        }
    }

    func includes(_ key: String) -> Bool { predicate(required: [])(key) }

    func matchesTags(_ key: String, query: String) -> Bool {
        let required = Self.splitTagQuery(query).tags
        return required.allSatisfy { name in
            guard let stored = tagsByKey[Self.fold(name)] else { return false }
            return organization.papers[key]?.tags.contains(stored) == true
        }
    }

    // Keep numeric catalog selectors such as #4; quote a numeric tag to filter it.
    nonisolated static func splitTagQuery(_ query: String) -> (text: String, tags: [String]) {
        var text = ""
        var tags: [String] = []
        var seen = Set<String>()
        var cursor = query.startIndex
        var atBoundary = true
        var ordinaryQuote = false
        var escaped = false
        while cursor < query.endIndex {
            let ch = query[cursor]
            if atBoundary, !ordinaryQuote, ch == "#",
               let token = Self.hashtag(in: query, at: cursor),
               let name = try? Self.normalizedName(token.body),
               token.quoted || !name.utf8.allSatisfy({ $0 >= 48 && $0 <= 57 }) {
                if seen.insert(Self.fold(name)).inserted { tags.append(name) }
                if let last = text.last, !last.isWhitespace { text.append(" ") }
                cursor = token.end
                while cursor < query.endIndex, Self.isTagPunctuation(query[cursor]) {
                    query.formIndex(after: &cursor)
                }
                atBoundary = true
                escaped = false
                continue
            }
            text.append(ch)
            if ch == "\"", !escaped { ordinaryQuote.toggle() }
            escaped = ch == "\\" && !escaped
            atBoundary = Self.isTagBoundary(ch)
            query.formIndex(after: &cursor)
        }
        return (text.trimmingCharacters(in: .whitespacesAndNewlines), tags)
    }

    /// A newly saved note must be visible, without discarding compatible filters.
    func reveal(_ key: String) {
        guard !includes(key) else { return }
        let paper = organization.papers[key]
        switch folderFilter {
        case .named(let name) where paper?.folder != name: folderFilter = .all
        case .unfiled where paper?.folder != nil: folderFilter = .all
        default: break
        }
        if let groupFilter, paper?.groups.contains(groupFilter) != true { self.groupFilter = nil }
        if let tagFilter, paper?.tags.contains(tagFilter) != true { self.tagFilter = nil }
        revision &+= 1
    }

    func clearFilters() {
        guard hasFilters else { return }
        folderFilter = .all
        groupFilter = nil
        tagFilter = nil
        revision &+= 1
    }

    func setFolderFilter(_ filter: FolderFilter) {
        let next: FolderFilter
        switch filter {
        case let .named(name):
            next = Self.find(name, in: organization.folders).map(FolderFilter.named) ?? .all
        default:
            next = filter
        }
        guard next != folderFilter else { return }
        folderFilter = next
        revision &+= 1
    }

    func setGroupFilter(_ name: String?) {
        let next = name.flatMap { Self.find($0, in: organization.groups) }
        guard next != groupFilter else { return }
        groupFilter = next
        revision &+= 1
    }

    func setTagFilter(_ name: String?) {
        let next = name.flatMap { tagsByKey[Self.lookupKey($0)] }
        guard next != tagFilter else { return }
        tagFilter = next
        revision &+= 1
    }

    func addFolder(_ name: String) throws { try makeFolder(name, key: nil) }
    func createFolder(_ name: String, for key: String) throws { try makeFolder(name, key: key) }

    private func makeFolder(_ input: String, key: String?) throws {
        let name = try Self.normalizedName(input)
        try mutate { next in
            try Self.appendName(name, to: &next.folders)
            if let key { try Self.editPaper(key, in: &next) { $0.folder = name } }
        }
    }

    func renameFolder(_ name: String, to input: String) throws {
        let replacement = try Self.normalizedName(input)
        try mutate({ next in
            let old = try Self.replaceName(name, with: replacement, in: &next.folders)
            for key in Array(next.papers.keys) where next.papers[key]?.folder == old {
                try Self.editPaper(key, in: &next) { $0.folder = replacement }
            }
        }, afterCommit: {
            if case let .named(selected) = self.folderFilter, Self.fold(selected) == Self.lookupKey(name) {
                self.folderFilter = .named(replacement)
            }
        })
    }

    func removeFolder(_ name: String) throws {
        try mutate { next in
            let old = try Self.deleteName(name, from: &next.folders)
            for key in Array(next.papers.keys) where next.papers[key]?.folder == old {
                try Self.editPaper(key, in: &next) { $0.folder = nil }
            }
        }
    }

    func assignFolder(_ name: String?, to key: String) throws {
        try mutate { next in
            let stored = try name.map { try Self.require($0, in: next.folders) }
            try Self.editPaper(key, in: &next) { $0.folder = stored }
        }
    }

    func addGroup(_ name: String) throws { try makeGroup(name, key: nil) }
    func createGroup(_ name: String, for key: String) throws { try makeGroup(name, key: key) }

    private func makeGroup(_ input: String, key: String?) throws {
        let name = try Self.normalizedName(input)
        try mutate { next in
            try Self.appendName(name, to: &next.groups)
            if let key { try Self.editPaper(key, in: &next) { $0.groups.append(name) } }
        }
    }

    func renameGroup(_ name: String, to input: String) throws {
        let replacement = try Self.normalizedName(input)
        try mutate({ next in
            let old = try Self.replaceName(name, with: replacement, in: &next.groups)
            for key in Array(next.papers.keys) where next.papers[key]?.groups.contains(old) == true {
                try Self.editPaper(key, in: &next) { paper in
                    paper.groups = paper.groups.map { $0 == old ? replacement : $0 }
                }
            }
        }, afterCommit: {
            if let selected = self.groupFilter, Self.fold(selected) == Self.lookupKey(name) {
                self.groupFilter = replacement
            }
        })
    }

    func removeGroup(_ name: String) throws {
        try mutate { next in
            let old = try Self.deleteName(name, from: &next.groups)
            for key in Array(next.papers.keys) where next.papers[key]?.groups.contains(old) == true {
                try Self.editPaper(key, in: &next) { $0.groups.removeAll { $0 == old } }
            }
        }
    }

    func setGroup(_ name: String, for key: String, included: Bool) throws {
        try mutate { next in
            let stored = try Self.require(name, in: next.groups)
            try Self.editPaper(key, in: &next) { paper in
                if included {
                    if !paper.groups.contains(stored) { paper.groups.append(stored) }
                } else {
                    paper.groups.removeAll { $0 == stored }
                }
            }
        }
    }

    func addTags(_ input: String, to key: String) throws {
        let names = try Self.namesForTagInput(input)
        var index = tagsByKey
        try mutate(tagsChanged: true) { next in
            try Self.editPaper(key, in: &next) { paper in
                for name in names {
                    let id = Self.fold(name)
                    let stored = index[id] ?? name
                    index[id] = stored
                    if !paper.tags.contains(stored) { paper.tags.append(stored) }
                }
            }
        }
    }

    /// Attach a displayed tag verbatim, without interpreting # or punctuation.
    func attachTag(_ name: String, to key: String) throws {
        guard let stored = tagsByKey[Self.lookupKey(name)] else { throw FilingError.missingName }
        try mutate(tagsChanged: true) { next in
            try Self.editPaper(key, in: &next) { paper in
                if !paper.tags.contains(stored) { paper.tags.append(stored) }
            }
        }
    }

    func removeTag(_ name: String, from key: String) throws {
        let id = Self.fold(try Self.normalizedName(name))
        try mutate(tagsChanged: true) { next in
            try Self.editPaper(key, in: &next) { paper in
                paper.tags.removeAll { Self.fold($0) == id }
            }
        }
    }

    func renameTag(_ name: String, to input: String) throws {
        let oldID = Self.lookupKey(name)
        guard let old = tagsByKey[oldID] else { throw FilingError.missingName }
        let replacement = try Self.normalizedName(input)
        let newID = Self.fold(replacement)
        if newID != oldID, tagsByKey[newID] != nil { throw FilingError.duplicateName }
        let followsSelection = tagFilter.map(Self.fold) == oldID
        try mutate(tagsChanged: true, { next in
            // Validation requires one spelling for a tag across the scope.
            for key in Array(next.papers.keys) where next.papers[key]?.tags.contains(old) == true {
                try Self.editPaper(key, in: &next) { paper in
                    paper.tags = paper.tags.map { $0 == old ? replacement : $0 }
                }
            }
        }, afterCommit: {
            if followsSelection { self.tagFilter = replacement }
        })
    }

    /// Remove all associations in this scope, never the associated documents.
    func removeTag(_ name: String) throws {
        guard let stored = tagsByKey[Self.lookupKey(name)] else { throw FilingError.missingName }
        try mutate(tagsChanged: true) { next in
            for key in Array(next.papers.keys) where next.papers[key]?.tags.contains(stored) == true {
                try Self.editPaper(key, in: &next) { paper in
                    paper.tags.removeAll { $0 == stored }
                }
            }
        }
    }

    private func refreshTags() {
        let index = Self.tagIndex(organization)
        tagsByKey = index
        tagNames = Self.sorted(Array(index.values))
    }

    private func mutate(
        tagsChanged: Bool = false,
        _ edit: (inout Organization) throws -> Void,
        afterCommit: () -> Void = {}
    ) throws {
        guard let scope else { throw FilingError.noScope }
        guard !loadProblem, let directoryID else { throw FilingError.loadFailed }
        var next = organization
        try edit(&next)
        guard next != organization else { return }
        try Self.validate(next)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let bytes = try encoder.encode(next)
        guard bytes.count <= Self.byteLimit else { throw FilingError.tooLarge }

        let fd = try Self.openScope(scope)
        defer { _ = Darwin.close(fd) }
        guard try Self.getDirectoryID(fd) == directoryID else { throw FilingError.changedOnDisk }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { throw FilingError.io(errno) }
        try Self.write(bytes, expecting: baseline, in: fd)

        baseline = bytes
        organization = next
        if tagsChanged { refreshTags() }
        afterCommit()
        if case let .named(name) = folderFilter, !organization.folders.contains(name) { folderFilter = .all }
        if let groupFilter, !organization.groups.contains(groupFilter) { self.groupFilter = nil }
        if tagsChanged, let tagFilter { self.tagFilter = tagsByKey[Self.fold(tagFilter)] }
        revision &+= 1
    }

    private static func editPaper(_ key: String, in state: inout Organization, _ edit: (inout Paper) -> Void) throws {
        guard Self.validKey(key) else { throw FilingError.invalidKey }
        var paper = state.papers[key] ?? Paper()
        edit(&paper)
        state.papers[key] = paper.isEmpty ? nil : paper
    }

    private static func validKey(_ key: String) -> Bool {
        key.utf8.count == 64 && key.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    private nonisolated static func isTagPunctuation(_ ch: Character) -> Bool {
        ch == "," || ch == "，" || ch == "、"
    }

    private nonisolated static func isTagBoundary(_ ch: Character) -> Bool {
        ch.isWhitespace || Self.isTagPunctuation(ch)
    }

    private nonisolated static func hashtag(in input: String, at hash: String.Index)
        -> (body: String, end: String.Index, quoted: Bool)? {
        var cursor = input.index(after: hash)
        guard cursor < input.endIndex else { return nil }
        if input[cursor] == "\"" {
            input.formIndex(after: &cursor)
            var body = ""
            while cursor < input.endIndex {
                let ch = input[cursor]
                input.formIndex(after: &cursor)
                if ch == "\"" {
                    guard cursor == input.endIndex || Self.isTagBoundary(input[cursor]) else { return nil }
                    return (body, cursor, true)
                }
                if ch == "\\", cursor < input.endIndex,
                   input[cursor] == "\"" || input[cursor] == "\\" {
                    body.append(input[cursor])
                    input.formIndex(after: &cursor)
                } else {
                    body.append(ch)
                }
            }
            return nil
        }
        let start = cursor
        while cursor < input.endIndex, !Self.isTagBoundary(input[cursor]) {
            if input[cursor] == "#" || input[cursor] == "\"" { return nil }
            input.formIndex(after: &cursor)
        }
        guard start < cursor else { return nil }
        return (String(input[start..<cursor]), cursor, false)
    }

    private nonisolated static func namesForTagInput(_ input: String) throws -> [String] {
        let raw = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard raw.first == "#" else { return [try Self.normalizedName(raw)] }
        var cursor = raw.startIndex
        var names: [String] = []
        while cursor < raw.endIndex {
            guard raw[cursor] == "#", let token = Self.hashtag(in: raw, at: cursor) else {
                throw FilingError.invalidName
            }
            names.append(try Self.normalizedName(token.body))
            cursor = token.end
            while cursor < raw.endIndex, Self.isTagBoundary(raw[cursor]) {
                raw.formIndex(after: &cursor)
            }
        }
        return names
    }

    private nonisolated static func normalizedName(_ raw: String) throws -> String {
        let name = raw.trimmingCharacters(in: .whitespacesAndNewlines).precomposedStringWithCanonicalMapping
        guard !name.isEmpty, name.utf8.count <= 256,
              !name.unicodeScalars.contains(where: { scalar in
                  switch scalar.value {
                  case 0x200C, 0x200D: return false
                  case 0x061C, 0x200E, 0x200F, 0x202A...0x202E, 0x2066...0x2069: return true
                  default: return CharacterSet.controlCharacters.contains(scalar)
                  }
              }) else { throw FilingError.invalidName }
        return name
    }

    private nonisolated static func fold(_ name: String) -> String {
        name.folding(options: .caseInsensitive, locale: Locale(identifier: "en_US_POSIX"))
            .precomposedStringWithCanonicalMapping
    }

    private static func lookupKey(_ raw: String) -> String {
        Self.fold(raw.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    private static func sorted(_ names: [String]) -> [String] { names.sorted { Self.fold($0) < Self.fold($1) } }

    private static func find(_ name: String, in names: [String]) -> String? {
        let id = Self.lookupKey(name)
        return names.first { Self.fold($0) == id }
    }

    private static func require(_ name: String, in names: [String]) throws -> String {
        guard let stored = Self.find(name, in: names) else { throw FilingError.missingName }
        return stored
    }

    private static func appendName(_ name: String, to names: inout [String]) throws {
        guard Self.find(name, in: names) == nil else { throw FilingError.duplicateName }
        names.append(name)
    }

    private static func replaceName(_ name: String, with replacement: String, in names: inout [String]) throws -> String {
        let old = try Self.require(name, in: names)
        if let other = Self.find(replacement, in: names), other != old { throw FilingError.duplicateName }
        names = names.map { $0 == old ? replacement : $0 }
        return old
    }

    private static func deleteName(_ name: String, from names: inout [String]) throws -> String {
        let old = try Self.require(name, in: names)
        names.removeAll { $0 == old }
        return old
    }

    private static func tagIndex(_ state: Organization) -> [String: String] {
        var index: [String: String] = [:]
        for paper in state.papers.values {
            for name in paper.tags { index[Self.fold(name)] = name }
        }
        return index
    }

    private static func decode(_ bytes: Data) throws -> Organization {
        guard let root = try JSONSerialization.jsonObject(with: bytes) as? [String: Any],
              let records = root["papers"] as? [String: Any] else { throw FilingError.invalidFile }
        let state = try JSONDecoder().decode(Organization.self, from: bytes)
        guard state.version == 1 else { throw FilingError.unsupportedVersion }
        guard Set(root.keys) == Set(["version", "folders", "groups", "papers"]) else { throw FilingError.unsupportedVersion }
        for raw in records.values {
            guard let fields = raw as? [String: Any] else { throw FilingError.invalidFile }
            let keys = Set(fields.keys)
            guard keys == Set(["groups", "tags"]) || keys == Set(["folder", "groups", "tags"]) else {
                throw FilingError.unsupportedVersion
            }
        }
        try Self.validate(state)
        return state
    }

    private static func validate(_ state: Organization) throws {
        func validNames(_ names: [String]) throws {
            var seen = Set<String>()
            for name in names {
                let normalized = try Self.normalizedName(name)
                guard normalized.utf8.elementsEqual(name.utf8), seen.insert(Self.fold(name)).inserted else {
                    throw FilingError.invalidFile
                }
            }
        }

        guard state.version == 1 else { throw FilingError.unsupportedVersion }
        try validNames(state.folders)
        try validNames(state.groups)
        let folders = Set(state.folders)
        let groups = Set(state.groups)
        var tagDisplays: [String: String] = [:]
        for (key, paper) in state.papers {
            guard Self.validKey(key), !paper.isEmpty, paper.folder.map({ folders.contains($0) }) ?? true,
                  paper.groups.allSatisfy({ groups.contains($0) }) else { throw FilingError.invalidFile }
            if let folder = paper.folder,
               !folder.utf8.elementsEqual(folder.precomposedStringWithCanonicalMapping.utf8) {
                throw FilingError.invalidFile
            }
            try validNames(paper.groups)
            try validNames(paper.tags)
            for tag in paper.tags {
                let id = Self.fold(tag)
                if let old = tagDisplays[id], old != tag { throw FilingError.invalidFile }
                tagDisplays[id] = tag
            }
        }
    }

    private static func openScope(_ scope: URL) throws -> Int32 {
        guard scope.isFileURL, (scope.host ?? "").isEmpty else { throw FilingError.invalidFile }
        let name = scope.lastPathComponent
        guard !name.isEmpty, name != "/", name != ".", name != "..",
              !name.utf8.contains(0) else { throw FilingError.invalidFile }
        // Allow system ancestor aliases (e.g. /var), but not a symbolic link as the scope itself.
        let parent = try scope.deletingLastPathComponent().withUnsafeFileSystemRepresentation { path -> Int32 in
            guard let path else { throw FilingError.invalidFile }
            let fd = Darwin.open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
            guard fd >= 0 else { throw FilingError.io(errno) }
            return fd
        }
        defer { _ = Darwin.close(parent) }
        let fd = name.withCString {
            Darwin.openat(parent, $0, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, mode_t(0))
        }
        guard fd >= 0 else { throw FilingError.io(errno) }
        return fd
    }

    private static func getDirectoryID(_ fd: Int32) throws -> DirectoryID {
        var info = stat()
        guard Darwin.fstat(fd, &info) == 0 else { throw FilingError.io(errno) }
        return DirectoryID(device: info.st_dev, inode: info.st_ino)
    }

    private static func read(_ dir: Int32) throws -> Data? {
        var listed = stat()
        let probed = Self.fileName.withCString { Darwin.fstatat(dir, $0, &listed, AT_SYMLINK_NOFOLLOW) }
        if probed != 0 {
            let code = errno
            if code == ENOENT { return nil }
            throw FilingError.io(code)
        }
        guard (listed.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG) else { throw FilingError.invalidFile }
        let fd = Self.fileName.withCString {
            Darwin.openat(dir, $0, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC, mode_t(0))
        }
        guard fd >= 0 else { throw FilingError.io(errno) }
        defer { _ = Darwin.close(fd) }
        var before = stat()
        guard Darwin.fstat(fd, &before) == 0 else { throw FilingError.io(errno) }
        guard (before.st_mode & mode_t(S_IFMT)) == mode_t(S_IFREG) else { throw FilingError.invalidFile }
        guard listed.st_dev == before.st_dev, listed.st_ino == before.st_ino else { throw FilingError.changedOnDisk }
        guard before.st_size >= 0, before.st_size <= off_t(Self.byteLimit) else { throw FilingError.tooLarge }

        var data = Data()
        data.reserveCapacity(Int(before.st_size))
        var buffer = [UInt8](repeating: 0, count: 8192)
        while true {
            let count = buffer.withUnsafeMutableBytes {
                Darwin.read(fd, $0.baseAddress, min($0.count, Self.byteLimit - data.count + 1))
            }
            if count == 0 { break }
            if count < 0 {
                let code = errno
                if code == EINTR { continue }
                throw FilingError.io(code)
            }
            guard count <= Self.byteLimit - data.count else { throw FilingError.tooLarge }
            data.append(contentsOf: buffer.prefix(count))
        }
        var after = stat()
        guard Darwin.fstat(fd, &after) == 0 else { throw FilingError.io(errno) }
        guard before.st_size == after.st_size, after.st_size == off_t(data.count),
              before.st_mtimespec.tv_sec == after.st_mtimespec.tv_sec,
              before.st_mtimespec.tv_nsec == after.st_mtimespec.tv_nsec,
              before.st_ctimespec.tv_sec == after.st_ctimespec.tv_sec,
              before.st_ctimespec.tv_nsec == after.st_ctimespec.tv_nsec else { throw FilingError.changedOnDisk }
        return data
    }

    private static func write(_ data: Data, expecting prior: Data?, in dir: Int32) throws {
        let stagedName = ".organization-\(UUID().uuidString).tmp"
        let fd = stagedName.withCString {
            Darwin.openat(dir, $0, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode_t(0o600))
        }
        guard fd >= 0 else { throw FilingError.io(errno) }
        var needsUnlink = true
        defer {
            _ = Darwin.close(fd)
            if needsUnlink {
                stagedName.withCString { path in
                    while Darwin.unlinkat(dir, path, 0) != 0 && errno == EINTR {}
                }
            }
        }
        try data.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            guard let start = bytes.baseAddress else { return }
            var offset = 0
            while offset < bytes.count {
                let count = Darwin.write(fd, start.advanced(by: offset), bytes.count - offset)
                if count < 0 {
                    let code = errno
                    if code == EINTR { continue }
                    throw FilingError.io(code)
                }
                guard count > 0 else { throw FilingError.io(EIO) }
                offset += count
            }
        }
        while Darwin.fsync(fd) != 0 {
            let code = errno
            if code != EINTR { throw FilingError.io(code) }
        }
        // The directory lock serializes cooperating instances. Non-cooperating
        // writers can still race the last check and replacement of an existing store.
        guard try Self.read(dir) == prior else { throw FilingError.changedOnDisk }
        let result = stagedName.withCString { staged in
            Self.fileName.withCString { target in
                if prior == nil { return Darwin.renameatx_np(dir, staged, dir, target, UInt32(RENAME_EXCL)) }
                return Darwin.renameat(dir, staged, dir, target)
            }
        }
        guard result == 0 else { throw FilingError.io(errno) }
        needsUnlink = false
        // The rename has committed; this directory sync is best effort.
        _ = Darwin.fsync(dir)
    }
}
