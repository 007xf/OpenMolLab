import AppKit
import Foundation
import UniformTypeIdentifiers

@MainActor extension Client {
    func exportSequencePackage(includeArchive: Bool = false) async throws {
        guard !pid.isEmpty else { throw AppError(text: t("请先选择项目。", "Please select a project first.")) }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = includeArchive ? "OpenMolLab-archive.omlp" : "OpenMolLab-sequences.omlp"
        panel.message = includeArchive
            ? t("包含测量原件及报告 JSON，可能有样本名称或其他研究信息。不会上传或发送。",
                "Includes original measurements and report JSON, which may contain sample names or study identifiers. Nothing is uploaded.")
            : t("仅导出序列、修订和导入原件；不含报告或实验归档。",
                "Exports sequences, revisions, and original imports only; excludes reports and lab archives.")
        if let type = UTType(filenameExtension:"omlp") { panel.allowedContentTypes = [type] }

        // Optional AES-256-GCM + scrypt passphrase accessory inside the native Save panel
        let accessory = NSView(frame: NSRect(x: 0, y: 0, width: 420, height: 68))
        let hint = NSTextField(labelWithString: t(
            "可选加密口令（AES-256-GCM + scrypt；留空则导出未加密兼容 .omlp）：",
            "Optional encryption passphrase (AES-256-GCM + scrypt; leave blank for plain .omlp):"
        ))
        hint.frame = NSRect(x: 8, y: 44, width: 404, height: 18)
        hint.font = NSFont.systemFont(ofSize: 11)
        let passField = NSSecureTextField(frame: NSRect(x: 8, y: 12, width: 196, height: 24))
        passField.placeholderString = t("输入加密口令（可选）", "Passphrase (optional)")
        let confirmField = NSSecureTextField(frame: NSRect(x: 214, y: 12, width: 196, height: 24))
        confirmField.placeholderString = t("再次确认口令", "Confirm passphrase")
        accessory.addSubview(hint)
        accessory.addSubview(passField)
        accessory.addSubview(confirmField)
        panel.accessoryView = accessory

        guard panel.runModal() == .OK, let url = panel.url else { return }
        let pass = passField.stringValue
        if !pass.isEmpty {
            guard pass == confirmField.stringValue else {
                throw AppError(text: t("两次输入的加密口令不一致。", "Encryption passphrases do not match."))
            }
        }
        var headers: [String: String] = [:]
        if !pass.isEmpty { headers["X-OpenMolLab-Package-Passphrase"] = pass }
        let bytes = try await raw("/api/v1/projects/" + pid + "/sequence-package" + (includeArchive ? "?include_archive=true" : ""), headers: headers)
        try bytes.write(to:url,options:.atomic)
    }

    func packageRequest(_ data: Data,_ action: String,checksum: String? = nil,passphrase: String? = nil) async throws -> Object {
        guard action == "preview" || action == "import" else { throw AppError(text: t("未知项目包操作。", "Unknown package action.")) }
        var headers: [String:String] = [:]
        if let checksum { headers["X-OpenMolLab-Package-SHA256"] = checksum }
        if let passphrase, !passphrase.isEmpty { headers["X-OpenMolLab-Package-Passphrase"] = passphrase }
        let result = try await raw("/api/v1/sequence-packages/" + action,method:"POST",payload:data,
                                   contentType:"application/octet-stream",headers:headers)
        return try measurementJSON(result)
    }

    private func promptPackagePassphrase() -> String? {
        let alert = NSAlert()
        alert.messageText = t("此项目包已加密", "Encrypted Project Package")
        alert.informativeText = t(
            "请输入导出时设置的解密口令（AES-256-GCM + scrypt）：",
            "Enter the decryption passphrase set when exporting this package (AES-256-GCM + scrypt):"
        )
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        alert.accessoryView = field
        alert.addButton(withTitle: t("解锁并预览", "Unlock & Preview"))
        alert.addButton(withTitle: t("取消", "Cancel"))
        guard alert.runModal() == .alertFirstButtonReturn else { return nil }
        return field.stringValue
    }

    func openImportedReport() async throws {
        guard isArchivedReport else { throw AppError(text: t("请先选择导入的报告。", "Please select an imported archived report.")) }
        do {
            let report = try await api("/reports/" + design.activeReport)
            guard str(report,"project_id") == pid else { throw AppError(text: t("报告不属于当前项目。", "Report does not belong to the active project.")) }
            design.output = pretty(report)
            if let first = (report["measured_evidence"] as? [Object])?.first {
                try await openEvidence(first)
            }
        }
    }

    func importSequencePackage() async throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        if let type = UTType(filenameExtension:"omlp") { panel.allowedContentTypes = [type] }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        guard (try url.resourceValues(forKeys:[.fileSizeKey]).fileSize ?? Int.max) <= 6 * 1024 * 1024 else {
            throw AppError(text: t("项目包超过 6 MiB。", "Project package exceeds 6 MiB."))
        }
        // The exact bytes that were previewed are sent again. A file replacement
        // between preview and confirmation cannot change the approved import.
        let file = try FileHandle(forReadingFrom:url)
        defer { try? file.close() }
        guard let data = try file.read(upToCount:6 * 1024 * 1024 + 1), !data.isEmpty,
              data.count <= 6 * 1024 * 1024 else { throw AppError(text: t("项目包为空或超过 6 MiB。", "Project package is empty or exceeds 6 MiB.")) }
        var usedPassphrase: String? = nil
        let info: Object
        do {
            info = try await packageRequest(data,"preview")
        } catch {
            if error.localizedDescription.contains("PACKAGE_PASSPHRASE_REQUIRED") {
                guard let pass = promptPackagePassphrase(), !pass.isEmpty else { return }
                usedPassphrase = pass
                info = try await packageRequest(data,"preview",passphrase:pass)
            } else {
                throw error
            }
        }
        let digest = str(info,"package_sha256")
        let isEncrypted = (info["encrypted"] as? Bool) == true
        let dialog = NSAlert()
        dialog.messageText = t("将项目包导入为新项目？", "Import package as a new project?")
        let hasArchive = info["evidence_count"] != nil
        let seqCount = num(info,"sequence_count"), revCount = num(info,"revision_count"), origCount = num(info,"original_count")
        let evCount = num(info,"evidence_count"), repCount = num(info,"report_count")
        let encBannerZh = isEncrypted ? "🔐 已通过 AES-256-GCM + scrypt 口令解密并完整性验证\n" : ""
        let encBannerEn = isEncrypted ? "🔐 Decrypted & authenticated via AES-256-GCM + scrypt\n" : ""
        dialog.informativeText = t(
            """
            \(encBannerZh)\(str(info,"name").prefix(256))
            \(seqCount) 条序列 · \(revCount) 个版本 · \(origCount) 个原件

            \(hasArchive ? "\(evCount) 条实验归档 · \(repCount) 份只读报告。不恢复可运行任务、引物库、批次附件或参考库。" : "不含报告、候选、实验归档或参考库。")
            不覆盖现有项目。
            校验和通过不代表发送者身份已验证。
            """,
            """
            \(encBannerEn)\(str(info,"name").prefix(256))
            \(seqCount) sequences · \(revCount) revisions · \(origCount) originals

            \(hasArchive ? "\(evCount) evidence archives · \(repCount) read-only reports. Does not restore runnable jobs, primer libraries, batch attachments, or reference libraries." : "Excludes reports, candidates, evidence archives, and reference libraries.")
            Will not overwrite existing projects.
            Checksum verification does not verify sender identity.
            """
        )
        dialog.addButton(withTitle: t("取消", "Cancel"))
        dialog.addButton(withTitle: t("导入为新项目", "Import as New Project"))
        guard dialog.runModal() == .alertSecondButtonReturn else { return }
        let result = try await packageRequest(data,"import",checksum:digest,passphrase:usedPassphrase)
        guard let imported = result["project"] as? Object else { throw AppError(text: t("没有返回导入项目。", "Import response did not return a project.")) }
        nav.projects = items(try await api("/projects"))
        try await selectProject(imported)
    }
}

@MainActor extension Desktop {
    func runProjectExchangeSmoke() async throws {
        let source = client.pid
        try await client.edit("Synthetic package revision",str(client.nav.sequence,"sequence"))
        let package = try await client.raw("/api/v1/projects/" + source + "/sequence-package")
        let info = try await client.packageRequest(package,"preview")
        let imported = try await client.packageRequest(package,"import",checksum:str(info,"package_sha256"))
        guard num(info,"sequence_count") == 2, num(info,"revision_count") == 3,
              let project = imported["project"] as? Object, !str(project,"id").isEmpty,
              str(project,"id") != source else { throw AppError(text:"Native sequence package did not restore to fresh records.") }
        let copy = try await client.raw("/api/v1/projects/" + str(project,"id") + "/sequence-package")
        guard copy == package else { throw AppError(text:"Native sequence package changed after round trip.") }
        try package.write(to:root.appendingPathComponent("synthetic-roundtrip.omlp"),options:.atomic)
        print("Native Mac · portable sequence project: exact round-trip PASS")
    }

    func runProjectArchiveSmoke(_ fixtureDir: String) async throws {
        let pid = client.pid
        var reportSource: Data?
        for item in client.design.reports {
            let raw = try await client.raw("/api/v1/reports/" + str(item,"report_id"))
            if let links = try client.measurementJSON(raw)["measured_evidence"] as? [Object],
               links.contains(where:{str($0,"kind") == "qpcr"}) { reportSource = raw; break }
        }
        guard let reportSource else { throw AppError(text:"Native source report missing.") }
        let bytes = try await client.raw("/api/v1/projects/" + pid + "/sequence-package?include_archive=true")
        let info = try await client.packageRequest(bytes,"preview")
        let restored = try await client.packageRequest(bytes,"import",checksum:str(info,"package_sha256"))
        guard num(info,"evidence_count") == 2, let project = restored["project"] as? Object,
              str(project,"id") != pid else { throw AppError(text:"Native archive package did not restore.") }
        try await client.selectProject(project)
        let expected = try Data(contentsOf:URL(fileURLWithPath:fixtureDir).appendingPathComponent("qpcr.json"))
        for item in client.design.reports where num(item,"archived_import") == 1 {
            let id = str(item,"report_id")
            let view = try await client.api("/reports/" + id)
            guard let linked = (view["measured_evidence"] as? [Object])?.first else { continue }
            let links = linked["artifacts"] as? Object ?? [:]
            let raw = try await client.raw(str(links,"input"))
            let original = try await client.raw("/api/v1/reports/" + id + "?format=original")
            guard raw == expected, original == reportSource, str(linked,"project_id") == client.pid else {
                throw AppError(text:"Native archive links or original bytes changed.")
            }
            client.design.activeReport = id
            try await client.openImportedReport()
            guard str(client.meas.activeEvidence,"id") == str(linked,"id") else {
                throw AppError(text:"Cannot reopen imported measurement from report.")
            }
            let marker: Object = ["project":client.pid, "report":id, "run":str(linked,"id"),
                                  "input":expected.base64EncodedString()]
            try JSONSerialization.data(withJSONObject:marker).write(
                to:root.appendingPathComponent("archived-project-smoke.json"),options:.atomic)
            print("Native Mac · imported archived report, destination links, original measurement and report: PASS")
            return
        }
        throw AppError(text:"Native archive linked report not found.")
    }

    func checkArchiveAfterReopen() async throws {
        let fixture = try client.measurementJSON(Data(contentsOf:root.appendingPathComponent("archived-project-smoke.json")))
        guard let project = client.nav.projects.first(where:{str($0,"id") == str(fixture,"project")}) else {
            throw AppError(text:"Reopened project is missing.")
        }
        try await client.selectProject(project)
        client.design.activeReport = str(fixture,"report")
        try await client.openImportedReport()
        let url = (client.meas.activeEvidence["artifacts"] as? Object) ?? [:]
        let input = try await client.raw(str(url,"input"))
        guard str(client.meas.activeEvidence,"id") == str(fixture,"run"),
              input.base64EncodedString() == str(fixture,"input") else {
            throw AppError(text:"Reopened archive links or original bytes changed.")
        }
    }
}
