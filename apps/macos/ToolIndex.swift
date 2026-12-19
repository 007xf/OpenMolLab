import Darwin
import Foundation

enum CatalogExamples {
    static var tools: URL? {
        Bundle.main.url(forResource: "ToolUniverseCatalog", withExtension: "json", subdirectory: "Examples")
    }

    static var references: URL? {
        Bundle.main.url(forResource: "ToolUniverseReferences", withExtension: "json", subdirectory: "Examples")
    }
}

struct ToolIndexField: Decodable, Hashable, Sendable {
    let name: String
    let type: String
    let required: Bool
}

struct ToolIndexEntry: Decodable, Identifiable, Hashable, Sendable {
    var id: String { name }
    let name: String
    let description: String
    let category: String
    let source: String
    let parameters: [ToolIndexField]
    let fingerprint: String
}

struct ToolIndex: Decodable, Sendable {
    let schema: String
    let version: String
    let total: Int
    let categories: [String]
    let tools: [ToolIndexEntry]
    let aliases: [String: [String]]
    let titles: [String: [String]]
}

/// A text index over the validated local projection. No remote descriptions or defaults.
struct ToolSearchRecord: Sendable {
    let item: ToolIndexEntry
    let name: String
    let short: String
    let words: Set<String>
    let metadata: String

    static func normalize(_ value: String) -> String {
        value.precomposedStringWithCompatibilityMapping.lowercased()
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }

    init(_ item: ToolIndexEntry) {
        self.item = item
        name = Self.normalize(item.name)
        short = name.hasPrefix("tu.") ? String(name.dropFirst(3)) : name
        words = Set(name.split(separator: "_").map(String.init))
        let fields = item.parameters.map(\.name).joined(separator: " ")
        metadata = Self.normalize([item.description, item.category, item.source, fields].joined(separator: " "))
    }

    func rank(_ query: String, _ options: [[String]]) -> Int {
        if name == query || short == query { return 5 }
        if name.hasPrefix(query) || short.hasPrefix(query) { return 4 }
        var allNamed = true
        for terms in options {
            guard terms.contains(where: { name.contains($0) || metadata.contains($0) }) else { return 0 }
            if !terms.contains(where: { words.contains($0) }) { allNamed = false }
        }
        return allNamed ? 3 : 2
    }
}

/// Isolated bundled interpreter. Only fixed subcommands supplied by this app.
/// The search text is sent through stdin, outside of argv and process listings.
enum CatalogProcess {
    enum Failure: Error { case timedOut }

    private static func withReaderArgv<T>(
        _ strings: [String],
        _ body: (UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>) throws -> T
    ) throws -> T {
        var pointers: [UnsafeMutablePointer<CChar>?] = []
        defer { for pointer in pointers { Darwin.free(pointer) } }
        for string in strings {
            guard !string.utf8.contains(0), let pointer = Darwin.strdup(string) else {
                throw AppError(text: "Could not prepare local reader")
            }
            pointers.append(pointer)
        }
        pointers.append(nil)
        return try pointers.withUnsafeMutableBufferPointer { try body($0.baseAddress!) }
    }

    // This launcher owns waitpid for its direct child. Once reaped or no
    // longer ours, its numeric PID must never be signalled.
    private static func stopReader(_ pid: pid_t) {
        func stillOwned() -> Bool {
            var status: Int32 = 0
            while true {
                let result = Darwin.waitpid(pid, &status, WNOHANG)
                if result == 0 { return true }
                if result == -1 && errno == EINTR { continue }
                return false
            }
        }

        guard stillOwned() else { return }
        _ = Darwin.kill(pid, SIGTERM)
        let clock = ContinuousClock()
        let stop = clock.now + .milliseconds(200)
        while clock.now < stop {
            guard stillOwned() else { return }
            _ = Darwin.poll(nil, 0, 10)
        }
        guard stillOwned() else { return }
        _ = Darwin.kill(pid, SIGKILL)
        var status: Int32 = 0
        while Darwin.waitpid(pid, &status, 0) == -1 && errno == EINTR {}
    }

    static func run(_ arguments: [String], inputText: String? = nil) throws -> Data {
        let clock = ContinuousClock()
        let deadline = clock.now + .seconds(30)
        let limit = 64 * 1024 * 1024
        guard let python = appPython() else { throw AppError(text: "Missing local reader") }

        func checkDeadline() throws {
            try Task.checkCancellation()
            if clock.now >= deadline { throw Failure.timedOut }
        }

        func closeFD(_ fd: inout Int32) {
            if fd >= 0 { _ = Darwin.close(fd); fd = -1 }
        }

        func makePipe() throws -> (Int32, Int32) {
            var raw: [Int32] = [-1, -1]
            guard raw.withUnsafeMutableBufferPointer({ Darwin.pipe($0.baseAddress!) }) == 0 else {
                throw AppError(text: "Could not prepare local reader")
            }
            defer { _ = Darwin.close(raw[0]); _ = Darwin.close(raw[1]) }
            // Keep our descriptors distinct from stdin, stdout and stderr.
            let readFD = Darwin.fcntl(raw[0], F_DUPFD_CLOEXEC, 3)
            guard readFD >= 0 else { throw AppError(text: "Could not prepare local reader") }
            let writeFD = Darwin.fcntl(raw[1], F_DUPFD_CLOEXEC, 3)
            guard writeFD >= 0 else {
                _ = Darwin.close(readFD)
                throw AppError(text: "Could not prepare local reader")
            }
            return (readFD, writeFD)
        }

        func nonblocking(_ fd: Int32) throws {
            let flags = Darwin.fcntl(fd, F_GETFL)
            guard flags >= 0, Darwin.fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 else {
                throw AppError(text: "Could not prepare local reader")
            }
        }

        func setup(_ result: Int32) throws {
            guard result == 0 else { throw AppError(text: "Could not start local reader") }
        }

        var (outR, outW) = try makePipe()
        defer { closeFD(&outR); closeFD(&outW) }
        try nonblocking(outR)

        var inR: Int32 = -1
        var inW: Int32 = -1
        defer { closeFD(&inR); closeFD(&inW) }
        if let inputText {
            (inR, inW) = try makePipe()
            try nonblocking(inW)
            // The short query fits in the pipe. Fill it before spawn, with
            // our read end open, so an early child exit cannot send SIGPIPE.
            let bytes = Array(inputText.utf8)
            try bytes.withUnsafeBytes { raw in
                var offset = 0
                while offset < raw.count {
                    try checkDeadline()
                    let count = Darwin.write(inW, raw.baseAddress!.advanced(by: offset), raw.count - offset)
                    if count > 0 { offset += count; continue }
                    if count == -1 && errno == EINTR { continue }
                    throw AppError(text: "Could not prepare local reader input")
                }
            }
            closeFD(&inW)
        }

        var actions: posix_spawn_file_actions_t?
        try setup(posix_spawn_file_actions_init(&actions))
        defer { _ = posix_spawn_file_actions_destroy(&actions) }
        if inR >= 0 {
            try setup(posix_spawn_file_actions_adddup2(&actions, inR, STDIN_FILENO))
        } else {
            try setup(posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0))
        }
        try setup(posix_spawn_file_actions_adddup2(&actions, outW, STDOUT_FILENO))
        try setup(posix_spawn_file_actions_addopen(&actions, STDERR_FILENO, "/dev/null", O_WRONLY, 0))
        var attributes: posix_spawnattr_t?
        try setup(posix_spawnattr_init(&attributes))
        defer { _ = posix_spawnattr_destroy(&attributes) }
        try setup(posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_CLOEXEC_DEFAULT)))

        var pid: pid_t = 0
        let argv = [python, "-I", "-B", "-m", "openmollab.cli"] + arguments
        let environment = ProcessInfo.processInfo.environment.map { "\($0.key)=\($0.value)" }
        try withReaderArgv(argv) { pointers in
            try withReaderArgv(environment) { env in
                try checkDeadline()
                try setup(posix_spawn(&pid, python, &actions, &attributes, pointers, env))
            }
        }
        var reaped = false
        defer {
            if !reaped {
                let ownedPID = pid
                DispatchQueue.global(qos: .utility).async { CatalogProcess.stopReader(ownedPID) }
            }
        }
        closeFD(&inR)
        closeFD(&outW)

        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 65_536)
        var sawEOF = false
        var status: Int32 = 0
        while true {
            try checkDeadline()
            if !reaped {
                let result = Darwin.waitpid(pid, &status, WNOHANG)
                if result == pid { reaped = true }
                else if result == -1 {
                    let error = errno
                    if error == EINTR { continue }
                    if error == ECHILD { reaped = true }
                    throw AppError(text: "Could not wait for local reader")
                }
            }
            if sawEOF && reaped {
                guard status == 0 else { throw AppError(text: "Could not load metadata") }
                return data
            }
            if sawEOF {
                _ = Darwin.poll(nil, 0, 20)
                continue
            }
            var event = pollfd(fd: outR, events: Int16(POLLIN), revents: 0)
            let ready = Darwin.poll(&event, 1, 50)
            if ready == 0 { continue }
            if ready == -1 {
                if errno == EINTR { continue }
                throw AppError(text: "Could not read local reader output")
            }
            let count = buffer.withUnsafeMutableBytes {
                Darwin.read(outR, $0.baseAddress!, $0.count)
            }
            if count == 0 { sawEOF = true; closeFD(&outR); continue }
            if count < 0 {
                let error = errno
                if error == EINTR || error == EAGAIN || error == EWOULDBLOCK { continue }
                throw AppError(text: "Could not read local reader output")
            }
            guard count <= limit - data.count else { throw AppError(text: "Reading index is too large") }
            data.append(contentsOf: buffer.prefix(count))
        }
    }

    static func localJSON(_ url: URL) -> Bool {
        url.isFileURL && (url.host ?? "").isEmpty && url.pathExtension.lowercased() == "json"
    }
}

enum ToolIndexLoader {
    static func load(external: URL? = nil) async throws -> ToolIndex {
        let worker = Task.detached(priority: .userInitiated) {
            let data: Data
            if let external {
                guard CatalogProcess.localJSON(external) else { throw AppError(text: "Expected a local JSON file") }
                data = try CatalogProcess.run(["tools", "export", "--tooluniverse", external.path])
            } else {
                guard let url = Bundle.main.url(forResource: "ToolCatalog", withExtension: "json") else {
                    throw AppError(text: "缺少内置工具目录。 / Bundled tool catalog missing.")
                }
                data = try Data(contentsOf: url)
            }
            let index = try JSONDecoder().decode(ToolIndex.self, from: data)
            guard index.schema == "openmollab.tool-index/v1",
                  index.version == Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
                  !index.tools.isEmpty, index.tools.count == index.total,
                  Set(index.tools.map(\.name)).count == index.total,
                  index.tools.allSatisfy({ item in
                      index.categories.contains(item.category) && PaperRecord.validKey(item.fingerprint)
                          && (item.source == "OpenMolLab" || (external != nil && item.source == "ToolUniverse"))
                  }) else {
                throw AppError(text: "工具索引和应用版本不一致。 / The tool index does not match this build.")
            }
            return index
        }
        let index = try await withTaskCancellationHandler {
            try await worker.value
        } onCancel: {
            worker.cancel()
        }
        try Task.checkCancellation()
        return index
    }
}
