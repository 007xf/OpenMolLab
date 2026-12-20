import Foundation

@MainActor
enum PaperFilingSmoke {
    static func run(in root: URL) throws {
        do {
            try verify(in: root)
            try verifyGlobalTags(in: root)
        }
        catch let error as AppError { throw error }
        catch { throw AppError(text: "Paper filing smoke: fixture I/O or filing mutation failed.") }
    }

    private static func verify(in root: URL) throws {
        let fm = FileManager.default
        try expect(try fm.contentsOfDirectory(atPath: root.path).isEmpty, "Expected an empty, isolated root.")
        func makeScope(_ name: String) throws -> URL {
            let scope = root.appendingPathComponent(name, isDirectory: true)
            try fm.createDirectory(at: scope, withIntermediateDirectories: false)
            return scope
        }
        func metadata(_ scope: URL) -> URL {
            scope.appendingPathComponent("organization.json", isDirectory: false)
        }

        let first = try makeScope("first")
        let second = try makeScope("second")
        let a = String(repeating: "a", count: 64), b = String(repeating: "b", count: 64)
        let c = String(repeating: "c", count: 64), d = String(repeating: "d", count: 64)
        let e = String(repeating: "e", count: 64)
        let keys = [a, b, c, d, e]
        let documents: [(URL, Data)] = try keys.enumerated().map { index, _ in
            let url = first.appendingPathComponent("document-\(index).bin")
            let bytes = Data([0x00, UInt8(index), 0xFF])
            try bytes.write(to: url)
            return (url, bytes)
        }

        let filing = PaperFiling()
        let initialEpoch = filing.scopeEpoch
        filing.reset(for: first)
        try expect(filing.scopeEpoch > initialEpoch && !filing.loadProblem && !filing.hasFilters,
                   "A fresh scope did not start clean.")
        let initialRevision = filing.revision
        try filing.createFolder("Inbox", for: a)
        try filing.addFolder("Later")
        try filing.assignFolder("Inbox", to: b)
        try filing.assignFolder("Later", to: c)
        try filing.assignFolder("Inbox", to: d)
        try filing.createGroup("Review", for: a)
        try filing.addGroup("Shared")
        try filing.setGroup("Shared", for: a, included: true)
        try filing.setGroup("Shared", for: b, included: true)
        try filing.setGroup("Review", for: c, included: true)
        try filing.setGroup("Review", for: d, included: true)

        for key in [a, b, c, d] { try filing.addTags("priority", to: key) }
        for key in [a, b, c] { try filing.addTags("中文 标签", to: key) }
        try filing.addTags("#Café #🧪", to: a)
        try filing.addTags("CAFE\u{0301}", to: a)
        try expect(filing.revision > initialRevision, "Mutations did not advance the revision.")
        try expect(Set(filing.groups(for: a)) == Set(["Review", "Shared"]), "Multiple group memberships were lost.")
        let aTags = filing.tags(for: a)
        try expect(aTags.count == 4 && aTags.contains("priority") && aTags.contains("中文 标签")
                   && aTags.contains("🧪"), "Tags lost a space or emoji, or failed case/NFC deduplication.")
        try expect(Set(filing.tagNames) == Set(aTags), "Aggregate tags disagree with assignments.")
        try expect(filing.matchesTags(a, query: "ordinary prose #café #priority"), "Ordinary search words filtered tags.")
        try expect(!filing.matchesTags(b, query: "#café #priority"), "Tag predicates did not intersect.")
        try expect(filing.matchesTags(a, query: "#\"中文 标签\" #🧪"), "A quoted tag with spaces did not match.")
        try expect(filing.matchesTags(b, query: "#4 #priority"), "An unquoted catalog number was consumed.")

        filing.setFolderFilter(.named("Inbox"))
        try expect(keys.filter { filing.includes($0) } == [a, b, d], "Folder filtering failed.")
        filing.setGroupFilter("Review")
        try expect(keys.filter { filing.includes($0) } == [a, d], "Folder and group did not intersect.")
        filing.setTagFilter("中文 标签")
        try expect(filing.hasFilters && keys.filter { filing.includes($0) } == [a], "Three facets did not intersect.")
        filing.clearFilters()
        try expect(!filing.hasFilters && keys.allSatisfy { filing.includes($0) }, "Clearing filters did not restore results.")
        filing.setFolderFilter(.unfiled)
        try expect(keys.filter { filing.includes($0) } == [e], "Unfiled included a filed document.")
        try filing.assignFolder(nil, to: d)
        try expect(keys.filter { filing.includes($0) } == [d, e], "Removing a folder assignment did not unfile the document.")
        try filing.assignFolder("Inbox", to: d)
        filing.clearFilters()

        try filing.renameFolder("Inbox", to: "Archive")
        try filing.renameGroup("Review", to: "Featured")
        try expect(Set(filing.folderNames) == Set(["Archive", "Later"])
                   && [a, b, d].allSatisfy { filing.folder(for: $0) == "Archive" }, "Folder rename lost assignments.")
        try expect(Set(filing.groupNames) == Set(["Featured", "Shared"])
                   && Set(filing.groups(for: a)) == Set(["Featured", "Shared"])
                   && filing.groups(for: c) == ["Featured"], "Group rename lost memberships.")
        try rejects("folder naming conflict") { try filing.renameFolder("Archive", to: "later") }
        try expect(filing.folder(for: a) == "Archive", "A rejected rename changed assignments.")
        try filing.removeFolder("Archive")
        try filing.removeGroup("Featured")
        try filing.setGroup("Shared", for: b, included: false)
        try filing.removeTag("priority", from: b)
        try expect(filing.folderNames == ["Later"] && [a, b, d].allSatisfy { filing.folder(for: $0) == nil }
                   && filing.folder(for: c) == "Later", "Folder removal changed unrelated documents.")
        try expect(filing.groupNames == ["Shared"] && filing.groups(for: a) == ["Shared"]
                   && filing.groups(for: b).isEmpty && filing.groups(for: c).isEmpty, "Group removal changed unrelated membership.")
        try expect(!filing.tags(for: b).contains("priority") && filing.tags(for: a).contains("priority"),
                   "Removing a tag from one document changed another.")
        for (url, bytes) in documents {
            try expect(try Data(contentsOf: url) == bytes, "A filing mutation altered original document bytes.")
        }

        let firstMetadata = metadata(first)
        let good = try Data(contentsOf: firstMetadata)
        let baselineRevision = filing.revision
        try rejects("invalid document key") { try filing.assignFolder("Later", to: "invalid") }
        try expect(filing.revision == baselineRevision, "A rejected mutation published a revision.")
        try expect(try Data(contentsOf: firstMetadata) == good, "A rejected mutation changed persisted metadata.")

        let reloaded = PaperFiling()
        reloaded.reset(for: first)
        try expect(!reloaded.loadProblem && reloaded.folder(for: c) == "Later"
                   && reloaded.folder(for: a) == nil && reloaded.groups(for: a) == ["Shared"]
                   && Set(reloaded.tags(for: a)) == Set(aTags) && reloaded.tags(for: b) == ["中文 标签"],
                   "A fresh instance did not reload the assignments.")

        let stale = PaperFiling()
        stale.reset(for: first)
        try reloaded.addFolder("Concurrent")
        let refreshedBytes = try Data(contentsOf: firstMetadata)
        try rejects("stale writer") { try stale.addFolder("Stale") }
        try expect(try Data(contentsOf: firstMetadata) == refreshedBytes, "A stale instance overwrote newer metadata.")
        try reloaded.removeFolder("Concurrent")
        try expect(try Data(contentsOf: firstMetadata) == good, "Restoring the fixture changed its original state.")

        filing.setGroupFilter("Shared")
        let firstEpoch = filing.scopeEpoch
        filing.reset(for: second)
        try expect(filing.scopeEpoch > firstEpoch && !filing.loadProblem && !filing.hasFilters
                   && filing.folderNames.isEmpty && filing.groupNames.isEmpty && filing.tagNames.isEmpty
                   && filing.folder(for: c) == nil && filing.tags(for: a).isEmpty, "Projects leaked filing state.")
        try filing.createFolder("Second project only", for: a)
        let secondMetadata = metadata(second)
        let secondBytes = try Data(contentsOf: secondMetadata)
        let firstEntries = try fm.contentsOfDirectory(atPath: first.path).sorted()
        let secondEntries = try fm.contentsOfDirectory(atPath: second.path).sorted()
        let secondEpoch = filing.scopeEpoch
        filing.reset(for: nil)
        try expect(filing.scopeEpoch > secondEpoch && !filing.loadProblem && !filing.hasFilters
                   && filing.folderNames.isEmpty && filing.folder(for: a) == nil, "Nil reset kept the previous scope.")
        try rejects("mutation without a scope") { try filing.addFolder("No project") }
        try expect(try fm.contentsOfDirectory(atPath: first.path).sorted() == firstEntries, "Nil reset changed first scope files.")
        try expect(try fm.contentsOfDirectory(atPath: second.path).sorted() == secondEntries, "Nil reset changed second scope files.")
        try expect(try Data(contentsOf: firstMetadata) == good, "Switching scope modified the first store.")
        try expect(try Data(contentsOf: secondMetadata) == secondBytes, "Nil reset modified the second store.")

        for (name, contents) in [("malformed-json", "{"), ("invalid-schema", "[]")] {
            let broken = try makeScope(name)
            let file = metadata(broken)
            let bad = Data(contents.utf8)
            try bad.write(to: file)
            filing.reset(for: broken)
            try expect(filing.loadProblem && filing.folderNames.isEmpty, "An invalid store was accepted.")
            try rejects("mutation after invalid load") { try filing.addFolder("Must not overwrite") }
            try expect(try Data(contentsOf: file) == bad, "Invalid original metadata was overwritten.")
        }

        let linked = try makeScope("linked-metadata")
        let link = metadata(linked)
        try fm.createSymbolicLink(at: link, withDestinationURL: firstMetadata)
        filing.reset(for: linked)
        try expect(filing.loadProblem && filing.folderNames.isEmpty, "The store followed a metadata symlink.")
        try rejects("mutation through a symlink") { try filing.addFolder("Must not overwrite") }
        try expect(try fm.destinationOfSymbolicLink(atPath: link.path) == firstMetadata.path,
                   "The metadata symlink was changed.")
        try expect(try Data(contentsOf: firstMetadata) == good, "The symlink target was changed.")

        filing.reset(for: first)
        try expect(!filing.loadProblem && filing.folder(for: c) == "Later", "The store did not recover after switching back.")
    }

    private static func verifyGlobalTags(in root: URL) throws {
        let scope = root.appendingPathComponent("global-tags", isDirectory: true)
        try FileManager.default.createDirectory(at: scope, withIntermediateDirectories: false)
        let manifest = scope.appendingPathComponent("organization.json")
        let a = String(repeating: "a", count: 64), b = String(repeating: "b", count: 64)
        let docA = scope.appendingPathComponent("\(a).txt")
        let docB = scope.appendingPathComponent("\(b).txt")
        let contentA = Data("Document A\n".utf8), contentB = Data("Document B\n".utf8)
        try contentA.write(to: docA)
        try contentB.write(to: docB)

        let filing = PaperFiling()
        filing.reset(for: scope)
        let originalTag = "Café, #desk"
        try filing.addTags(originalTag, to: a)
        try filing.addTags("Keep", to: a)
        try filing.attachTag("CAFE\u{0301}, #desk", to: b)
        let attachRevision = filing.revision
        try filing.attachTag(originalTag, to: b)
        try expect(filing.revision == attachRevision && filing.tags(for: b) == [originalTag]
                   && Set(filing.tagNames) == Set([originalTag, "Keep"]),
                   "Reusing a literal Unicode tag must preserve punctuation and deduplicate.")

        try filing.createGroup("Editors", for: a)
        filing.setFolderFilter(.unfiled)
        filing.setGroupFilter("Editors")
        filing.setTagFilter(originalTag)
        let beforeConflict = try Data(contentsOf: manifest)
        let conflictRevision = filing.revision
        try rejects("rename into an existing tag") { try filing.renameTag(originalTag, to: "keep") }
        let afterConflict = try Data(contentsOf: manifest)
        try expect(afterConflict == beforeConflict && filing.revision == conflictRevision
                   && filing.tagFilter == originalTag && Set(filing.tags(for: a)) == Set([originalTag, "Keep"])
                   && filing.tags(for: b) == [originalTag], "A tag conflict must preserve state and bytes.")

        try filing.renameTag(originalTag, to: "Ready to file")
        try expect(filing.tagFilter == "Ready to file", "The selected tag did not follow its rename.")
        let shared = "READY TO FILE"
        try filing.renameTag("Ready to file", to: shared)
        try expect(filing.tagFilter == shared && Set(filing.tagNames) == Set([shared, "Keep"])
                   && Set(filing.tags(for: a)) == Set([shared, "Keep"]) && filing.tags(for: b) == [shared],
                   "A case-only rename did not update every display name.")

        let peer = PaperFiling()
        peer.reset(for: scope)
        try expect(!peer.loadProblem && peer.tags(for: b).contains(shared), "The rename did not survive reload.")
        try peer.renameTag("Keep", to: "Peer edit")
        let peerBytes = try Data(contentsOf: manifest)
        let folder = filing.folderFilter, group = filing.groupFilter, tag = filing.tagFilter
        let revision = filing.revision, names = filing.tagNames
        let tagsA = filing.tags(for: a), tagsB = filing.tags(for: b)
        try rejects("global deletion from a stale writer") { try filing.removeTag(shared) }
        let afterStaleWrite = try Data(contentsOf: manifest)
        try expect(afterStaleWrite == peerBytes && filing.revision == revision && filing.folderFilter == folder
                   && filing.groupFilter == group && filing.tagFilter == tag && filing.tagNames == names
                   && filing.tags(for: a) == tagsA && filing.tags(for: b) == tagsB,
                   "A rejected stale write must preserve both the peer’s bytes and local state.")

        filing.reset(for: scope)
        try expect(!filing.loadProblem && filing.tags(for: a).contains("Peer edit"), "Reload lost the peer’s edit.")
        filing.setFolderFilter(.unfiled)
        filing.setGroupFilter("Editors")
        filing.setTagFilter(shared)
        try filing.removeTag(shared)
        try expect(filing.tagFilter == nil && filing.folderFilter == .unfiled && filing.groupFilter == "Editors",
                   "Deleting the selected tag must clear only its filter.")

        let reopened = PaperFiling()
        reopened.reset(for: scope)
        try expect(!reopened.loadProblem && reopened.tagNames == ["Peer edit"]
                   && reopened.tags(for: a) == ["Peer edit"] && reopened.tags(for: b).isEmpty,
                   "Global deletion did not persist both unlinks and the unrelated tag.")
        let savedA = try Data(contentsOf: docA), savedB = try Data(contentsOf: docB)
        try expect(savedA == contentA && savedB == contentB, "Tag operations changed an original fixture document.")
    }

    private static func expect(_ condition: @autoclosure () throws -> Bool, _ message: String) throws {
        guard try condition() else { throw AppError(text: "Paper filing smoke: \(message)") }
    }

    private static func rejects(_ name: String, _ action: () throws -> Void) throws {
        do { try action() } catch { return }
        throw AppError(text: "Paper filing smoke: unexpectedly accepted \(name).")
    }
}
