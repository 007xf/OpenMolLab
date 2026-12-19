import Foundation

/// Automated end-to-end native macOS smoke test suite decoupled from app lifecycle (`main.swift`),
/// project exchange (`ProjectExchange.swift`), and reference library (`Advanced.swift`).
@MainActor extension Desktop {
    private func checkViewerNavigation() throws {
        let viewer = SequenceViewerState()
        let first = MapSite(enzyme: "A", pos: 44)
        let second = MapSite(enzyme: "B", pos: 44)
        viewer.mapFocus = .feature(0)
        viewer.mapFocus = .site(second)
        guard viewer.selectedSite == second, viewer.selectedSite != first, viewer.selectedFeatureIndex == nil,
              second.displayRange(length: 3366) == 41..<47 else {
            throw AppError(text: "Map selection lost the chosen label at a shared position.")
        }
        viewer.revealBase(342)
        guard let initial = viewer.pendingJump, initial.rowStart(width: 60) == 300 else {
            throw AppError(text: "Selection did not resolve to its row.")
        }
        viewer.revealBase(342)
        viewer.finishJump(initial)
        guard let repeated = viewer.pendingJump, repeated.id != initial.id else {
            throw AppError(text: "Repeated jump was ignored or cancelled by the previous request.")
        }
        viewer.revealBase(3365)
        guard viewer.pageStart == 2400, viewer.pendingJump?.rowStart(width: 90) == 3300 else {
            throw AppError(text: "Last-page jumps must use page-relative row numbers.")
        }
        viewer.resetSequence()
        guard viewer.pageStart == 0, viewer.mapFocus == nil else {
            throw AppError(text: "Sequence switch retained stale viewer state.")
        }
    }

    func runFreeDesignSmoke() async throws {
        try checkViewerNavigation()
        // Verify language auto-detection rules (Chinese -> zh, all non-Chinese -> en).
        guard AppLocale.detectSystemLanguage(preferredLanguages: ["zh-Hans-CN", "en-US"]) == .zh,
              AppLocale.detectSystemLanguage(preferredLanguages: ["zh-Hant-TW"]) == .zh,
              AppLocale.detectSystemLanguage(preferredLanguages: ["en-US", "zh-Hans-CN"]) == .en,
              AppLocale.detectSystemLanguage(preferredLanguages: ["ja-JP"]) == .en,
              AppLocale.detectSystemLanguage(preferredLanguages: ["de-DE"]) == .en else {
            throw AppError(text: "System language auto-detection contract failed.")
        }
        // Verify unrestricted custom DNA design, circular plasmid PCR, ORFs, restriction digest, Gibson, and codon optimization.
        let customDNA = "ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCAACATACGGAAAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCTCTTATGGTGTTCAATGCTTTTCAAGATACCCAGATCATATGAAACGGCATGACTTTTTCAAGAGTGCCATGCCCGAAGGTTATGTACAGGAAAGAACTATATTTTTCAAAGATGACGGGAACTACAAGACACGTGCTGAAGTCAAGTTTGAAGGTGATACCCTTGTTAATAGAATCGAGTTAAAAGGTATTGATTTTAAAGAAGATGGAAACATTCTTGGACACAAATTGGAATACAACTATAACTCACACAATGTATACATCATGGCAGACAAACAAAAGAATGGAATCAAAGTTAACTTCAAAATTAGACACAACATTGAAGATGGAAGCGTTCAACTAGCAGACCATTATCAACAAAATACTCCAATTGGCGATGGCCCTGTCCTTTTACCAGACAACCATTACCTGTCCACACAATCTGCCCTTTCGAAAGATCCCAACGAAAAGAGAGACCACATGGTCCTTCTTGAGTTTGTAACAGCTGCTGGGATTACACATGGCATGGATGAACTATACAAATAA"
        try await client.newProject("Native Free Design Smoke")
        let imported = try await client.api("/projects/" + client.pid + "/sequences/import", "POST", [
            "format": "raw", "text": customDNA, "name": "Synthetic GFP Plasmid", "topology": "circular",
        ])
        guard let seq = (imported["records"] as? [Object])?.first else { throw AppError(text: "Free design import failed.") }
        try await client.selectSequence(seq)
        try await client.designPrimers()
        guard !client.design.candidates.isEmpty else { throw AppError(text: "Free design produced no candidates on custom sequence.") }
        try await client.indexProjectReference()
        try await client.review("specificity", "/primers/specificity")
        let orfs = try await client.api("/tools/orfs", "POST", ["project_id": client.pid, "sequence_id": client.sid, "min_aa": 100])
        guard num(orfs, "total_orfs") >= 1 else { throw AppError(text: "ORF scan failed in native smoke.") }
        let rest = try await client.api("/tools/restriction", "POST", ["project_id": client.pid, "sequence_id": client.sid, "digest_enzymes": ["NheI", "NcoI"]])
        guard let digest = rest["digest"] as? Object, num(digest, "fragment_count") >= 2 else { throw AppError(text: "Restriction digest failed.") }
        let opt = try await client.api("/tools/codon-optimize", "POST", [
            "protein_sequence": "MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFSYGVQCFSRYPDHMKRHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITHGMDELYK",
            "host": "ecoli", "avoid_enzymes": ["BsaI", "EcoRI"], "include_stop": true, "save_to_project_id": client.pid, "construct_name": "GFP_ecoli_opt",
        ])
        guard opt["translation_verified"] as? Bool == true, opt["saved_sequence"] != nil else { throw AppError(text: "Codon optimization failed.") }
        let synth = try await client.api("/tools/synthesis-check", "POST", ["sequence": str(opt, "dna_sequence")])
        guard str(synth, "synthesizability") == "standard" else { throw AppError(text: "Synthesis check failed.") }
        let crispr = try await client.api("/tools/crispr", "POST", ["project_id": client.pid, "sequence_id": client.sid, "nuclease": "SpCas9"])
        guard num(crispr, "returned_guides") >= 1 else { throw AppError(text: "CRISPR gRNA design failed.") }
        let pcrMix = try await client.api("/tools/wetlab/pcr-mix", "POST", ["polymerase": "Q5", "forward_tm_c": 60.0, "reverse_tm_c": 61.0, "amplicon_length_bp": 1000])
        guard (pcrMix["recommended_anneal_tm_c"] as? Double) == 63.0 else { throw AppError(text: "Wetlab PCR mix failed.") }
        let sangerAsm = try await client.api("/quality/sanger/assemble", "POST", [
            "project_id": client.pid, "sequence_id": client.sid,
            "reads": [["name": "SmokeRead1", "read": String(customDNA.prefix(120)), "phred": Array(repeating: 35, count: 120)]],
        ])
        guard num(sangerAsm, "aligned_read_count") == 1 else { throw AppError(text: "Sanger multi-read assembly failed.") }
        // M3 smoke: Sequence Diff + Cross-Project Global Search
        let mutBase = Array(customDNA)[13] == "G" ? "T" : "G"
        let diffRes = try await client.api("/tools/sequence-diff", "POST", [
            "left": ["project_id": client.pid, "sequence_id": client.sid],
            "right": ["sequence": String(customDNA.prefix(13)) + mutBase + String(customDNA.dropFirst(14)), "name": "Mutated"],
        ])
        guard num(diffRes, "difference_count") >= 1 else { throw AppError(text: "Sequence diff failed in native smoke.") }
        let searchRes = try await client.api("/search?q=GFP")
        guard num(searchRes, "total") >= 1 else { throw AppError(text: "Cross-project global search failed in native smoke.") }
        try await checkSearchNavigation()
        print("Native Mac · M3 full workflow (Primer3, BLAST, ORFs, digest, codon opt, CRISPR, wetlab, Sanger, Diff & Global Search): PASS")
    }

    private func checkSearchNavigation() async throws {
        let state = GlobalSearchState()
        state.query = "R&D + 50% = #α / 工作区"
        state.currentProjectOnly = true
        state.includeArchived = true
        let request = state.request(projectID: client.pid)
        let echo = try await client.api(request.path())
        guard str(echo, "query") == state.query, str(echo, "project_id") == client.pid else {
            throw AppError(text: "Search did not preserve the literal query and project scope.")
        }
        state.filterType = "report"
        let scoped = state.request(projectID: client.pid)
        try await state.perform(scoped) { path in
            if path.contains("types=report") {
                return ["results": [["entity_type": "report", "id": "test-match"]]]
            }
            return ["counts": ["report": 1, "project": 100], "total": 101, "results": []]
        }
        guard state.completed == scoped, state.results.count == 1, state.total == 101 else {
            throw AppError(text: "A category outside the combined search page was not accessible.")
        }
        state.includeArchived = false
        guard state.completed != state.request(projectID: client.pid) else {
            throw AppError(text: "Stale search results survived a scope change.")
        }
        print("Workspace search · literal query, scope and category fallback: PASS")
    }

    func runMRNAArchiveSmoke(_ fixtureDir: String) async throws {
        try await client.newProject("Native Mac mRNA archive smoke")
        let root = URL(fileURLWithPath: fixtureDir, isDirectory: true)
        for (accession, length) in [("NM_001179927.1", 1128), ("NM_001101.5", 1812)] {
            let input = try Data(contentsOf: root.appendingPathComponent(accession + ".gb"))
            try await client.importText(String(decoding: input, as: UTF8.self), "genbank")
            guard client.isMRNA, client.ed.display.count == length, client.baseUnit == "nt",
                  let features = client.nav.sequence["features"] as? [Object], !features.isEmpty else {
                throw AppError(text: "Native mRNA archival smoke: type, coordinates, or features missing.")
            }
            let path = "/api/v1/sequences/" + client.sid + "/export?format="
            let original = try await client.raw(path + "original")
            let exported = try await client.raw(path + "genbank")
            guard original == input, let locus = String(decoding: exported, as: UTF8.self).components(separatedBy: "\n").first,
                  locus.contains("mRNA") else {
                throw AppError(text: "Native mRNA archival smoke: original or molecule type changed.")
            }
            print("Native mRNA archive: \(accession), \(length) nt, \(features.count) features, original byte-match: PASS")
        }
    }

    func runMeasurementSmoke(_ fixtureDir: String) async throws {
        let folder = URL(fileURLWithPath: fixtureDir, isDirectory: true)
        func fixture(_ name: String) throws -> Data { try Data(contentsOf: folder.appendingPathComponent(name)) }
        func check(_ passed: Bool, _ label: String) throws { if !passed { throw AppError(text: "Smoke failed: " + label) } }
        try await client.measure(fixture("qpcr.json"), .qpcr, label: "Synthetic measured wells", persist: true, linkPair: true)
        let qpcr = client.meas.measurementResult
        let archiveID = str(client.meas.activeEvidence, "id")
        try check(!archiveID.isEmpty && !(qpcr["groups"] as? [Object] ?? []).isEmpty, "qPCR result and archive")
        try await client.report(includeEvidence: true)
        let report = try await client.api("/reports/" + client.design.activeReport)
        try check(items(["items": report["measured_evidence"] ?? []]).contains { str($0, "id") == archiveID } && str(report, "experimental_status") == "untested", "evidence report")
        let source = try fixture("trace.ab1")
        try await client.measure(source, .sanger, label: "Synthetic AB1", persist: true)
        let trace = client.meas.measurementResult
        let id = str(client.meas.activeEvidence, "id")
        let exact = try await client.raw("/api/v1/projects/" + client.pid + "/evidence-runs/" + id + "/artifacts/input")
        try check(exact == source && str(trace, "base_calls") == "ACGTA", "archived AB1 original")
        try await client.importText("TTGACGTTACGTACCCTAA", "raw")
        try await client.compareRead()
        try check(str(client.meas.alignmentResult, "status") == "aligned", "trace comparison")
        try await client.measure(fixture("melt.json"), .melt)
        let melt = client.meas.measurementResult
        try check(!(melt["curves"] as? [Object] ?? []).isEmpty, "melt preview")
        let packet = root.appendingPathComponent("ai-smoke-packet")
        try AIPacket.write([AIPacket.record(.qpcr, qpcr, "M1"), AIPacket.record(.qpcr, qpcr, "M2"),
                            AIPacket.record(.sanger, trace, "M3"), AIPacket.record(.melt, melt, "M4")], to: packet)
        let exported = try String(contentsOf: packet.appendingPathComponent("measurements.json"), encoding: .utf8)
        try check(!exported.contains("base_calls") && !exported.contains("ACGTA") && !exported.contains("Synthetic measured wells"), "AI export omits raw sequences and archive labels")
        let draft: Object = ["schema": "openmollab.project-change/v1", "project_id": client.pid,
                             "expected_revision": num(client.nav.project, "revision"), "updates": ["name": "Native AI smoke metadata"]]
        try await client.applyProjectDraft(draft, confirm: false)
        try check(str(client.nav.project, "name") == "Native AI smoke metadata" && (try? client.validateProjectDraft(draft)) == nil, "metadata change and stale revision rejection")
        print("Native Mac · archive, Sanger comparison, qPCR, melt, AI handoff and project draft: PASS")
    }

    func runProjectExchangeSmoke() async throws {
        let source = client.pid
        try await client.edit("Synthetic package revision", str(client.nav.sequence, "sequence"))
        let package = try await client.raw("/api/v1/projects/" + source + "/sequence-package")
        let info = try await client.packageRequest(package, "preview")
        let imported = try await client.packageRequest(package, "import", checksum: str(info, "package_sha256"))
        guard num(info, "sequence_count") == 2, num(info, "revision_count") == 3,
              let project = imported["project"] as? Object, !str(project, "id").isEmpty,
              str(project, "id") != source else { throw AppError(text: "Native sequence package did not restore to fresh records.") }
        let copy = try await client.raw("/api/v1/projects/" + str(project, "id") + "/sequence-package")
        guard copy == package else { throw AppError(text: "Native sequence package changed after round trip.") }
        try package.write(to: root.appendingPathComponent("synthetic-roundtrip.omlp"), options: .atomic)
        print("Native Mac · portable sequence project: exact round-trip PASS")
    }

    func runProjectArchiveSmoke(_ fixtureDir: String) async throws {
        let pid = client.pid
        var reportSource: Data?
        for item in client.design.reports {
            let raw = try await client.raw("/api/v1/reports/" + str(item, "report_id"))
            if let links = try client.measurementJSON(raw)["measured_evidence"] as? [Object],
               links.contains(where: { str($0, "kind") == "qpcr" }) { reportSource = raw; break }
        }
        guard let reportSource else { throw AppError(text: "Native source report missing.") }
        let bytes = try await client.raw("/api/v1/projects/" + pid + "/sequence-package?include_archive=true")
        let info = try await client.packageRequest(bytes, "preview")
        let restored = try await client.packageRequest(bytes, "import", checksum: str(info, "package_sha256"))
        guard num(info, "evidence_count") == 2, let project = restored["project"] as? Object,
              str(project, "id") != pid else { throw AppError(text: "Native archive package did not restore.") }
        try await client.selectProject(project)
        let expected = try Data(contentsOf: URL(fileURLWithPath: fixtureDir).appendingPathComponent("qpcr.json"))
        for item in client.design.reports where num(item, "archived_import") == 1 {
            let id = str(item, "report_id")
            let view = try await client.api("/reports/" + id)
            guard let linked = (view["measured_evidence"] as? [Object])?.first else { continue }
            let links = linked["artifacts"] as? Object ?? [:]
            let raw = try await client.raw(str(links, "input"))
            let original = try await client.raw("/api/v1/reports/" + id + "?format=original")
            guard raw == expected, original == reportSource, str(linked, "project_id") == client.pid else {
                throw AppError(text: "Native archive links or original bytes changed.")
            }
            client.design.activeReport = id
            try await client.openImportedReport()
            guard str(client.meas.activeEvidence, "id") == str(linked, "id") else {
                throw AppError(text: "Cannot reopen imported measurement from report.")
            }
            let marker: Object = ["project": client.pid, "report": id, "run": str(linked, "id"),
                                  "input": expected.base64EncodedString()]
            try JSONSerialization.data(withJSONObject: marker).write(
                to: root.appendingPathComponent("archived-project-smoke.json"), options: .atomic)
            print("Native Mac · imported archived report, destination links, original measurement and report: PASS")
            return
        }
        throw AppError(text: "Native archive linked report not found.")
    }

    func checkArchiveAfterReopen() async throws {
        let fixture = try client.measurementJSON(Data(contentsOf: root.appendingPathComponent("archived-project-smoke.json")))
        guard let project = client.nav.projects.first(where: { str($0, "id") == str(fixture, "project") }) else {
            throw AppError(text: "Reopened project is missing.")
        }
        try await client.selectProject(project)
        client.design.activeReport = str(fixture, "report")
        try await client.openImportedReport()
        let url = (client.meas.activeEvidence["artifacts"] as? Object) ?? [:]
        let input = try await client.raw(str(url, "input"))
        guard str(client.meas.activeEvidence, "id") == str(fixture, "run"),
              input.base64EncodedString() == str(fixture, "input") else {
            throw AppError(text: "Reopened archive links or original bytes changed.")
        }
    }

    func runAdvancedSmoke(_ fixtureDir: String) async throws {
        let folder = URL(fileURLWithPath: fixtureDir, isDirectory: true)
        func fixture(_ name: String) throws -> Data {
            try advancedInput(folder.appendingPathComponent(name), limit: 2_000_000)
        }
        let archived = try fixture("M77789.2.gb")
        let publicGenBank = try String(data: archived, encoding: .utf8).unwrapForAdvancedSmoke()
        try await client.newProject("Native isolated advanced smoke")
        let v1 = try await client.libraryCall("", "POST", ["key": "public-records", "title": "Public records", "format": "genbank",
                                                           "text": publicGenBank, "expected_version": 0])
        let v2 = try await client.libraryCall("", "POST", ["key": "public-records", "title": "Public records", "format": "fasta",
                                                           "text": ">synthetic_safe_record\nACGTACGT\n", "expected_version": 1])
        let old = try await client.libraryCall("/public-records/versions/1/records/1")
        let list = try await client.libraryCall("/public-records/versions")
        guard num(v1, "version") == 1, num(v2, "version") == 2, num(list, "total") == 2,
              num(old, "length") == 2686, num(old, "annotation_count") == 8, old["sequence"] == nil else {
            throw AppError(text: "Native reference library version or annotation mismatch.")
        }
        let labZIP = try fixture("measurements.zip")
        let labPre = try await client.labRequest(labZIP)
        let lab = try await client.labRequest(labZIP, confirm: str(labPre, "sha256"))
        guard num(lab, "count") == 2, let runs = lab["runs"] as? [Object], runs.count == 2 else {
            throw AppError(text: "Native laboratory batch did not archive both measured files.")
        }
        for run in runs {
            let ext = str(run, "kind") == "sanger" ? "trace.ab1" : "qpcr.json"
            let inputURL = str(run["artifacts"] as? Object ?? [:], "input")
            let actual = try await client.raw(inputURL)
            guard actual == (try fixture(ext)) else { throw AppError(text: "Native batch input byte mismatch.") }
        }
        let manifest: Object = ["schema": "openmollab.table-plugin/v1", "name": "Native QC example",
                                "steps": [["op": "summarize", "column": "cq", "group_by": "sample"]]]
        let table: Object = ["columns": ["sample", "cq"], "rows": [["A", 19], ["A", 21], ["B", 25]]]
        let preview = try await client.api("/safe-plugins/preview", "POST", ["manifest": manifest, "table": table])
        let result = try await client.api("/safe-plugins/run", "POST", ["manifest": manifest, "table": table,
                                                                        "confirmation_sha256": str(preview, "confirmation_sha256")])
        guard num(result, "output_rows") == 2, let rows = result["rows"] as? [[Any]],
              let first = rows.first, first.count > 3, first[3] as? Double == 20 else {
            throw AppError(text: "Native isolated plugin result mismatch.")
        }
        let shared = try await client.runConversionCLI(["call", "GET", "/projects/" + client.pid])
        guard str(shared, "id") == client.pid else { throw AppError(text: "Native and CLI workspace did not match.") }
        let brief = try await client.runConversionCLI(["conversion-brief", folder.appendingPathComponent("qpcr.json").path])
        guard str(brief, "prompt").contains("SHA-256"), str(brief, "prompt").contains("workflow") else {
            throw AppError(text: "Native conversion prompt handoff missing.")
        }
        print("Native Mac · reference versions and annotations, mixed lab ZIP exact source bytes, isolated QC worker, same CLI workspace: PASS")
    }
}

private extension Optional where Wrapped == String {
    func unwrapForAdvancedSmoke() throws -> String {
        guard let self else { throw AppError(text: "Missing UTF-8 smoke fixture.") }
        return self
    }
}
