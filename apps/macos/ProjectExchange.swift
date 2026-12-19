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
        guard let imported = result["project"] as? Object, !str(imported, "id").isEmpty else {
            throw AppError(text: t("没有返回导入项目。", "Import response did not return a project."))
        }
        let importedID = str(imported, "id")
        if !nav.projects.contains(where: { str($0, "id") == importedID }) { nav.projects.append(imported) }
        do {
            let refreshed = items(try await api("/projects"))
            guard let importedProject = refreshed.first(where: { str($0, "id") == importedID }) else {
                showImportedProjectRefreshNotice(importedID)
                return
            }
            nav.projects = refreshed
            try await selectProject(importedProject)
        } catch {
            showImportedProjectRefreshNotice(importedID)
        }
    }

    private func showImportedProjectRefreshNotice(_ projectID: String) {
        let receipt = t(
            "项目已导入（ID：\(projectID)），但项目列表或视图未能刷新。请用「显示 → 刷新工作区」后重新打开该项目，不要再次导入。",
            "Project imported (ID: \(projectID)), but the list or view could not refresh. Use View → Refresh Workspace, then reopen the project. Do not import it again."
        )
        design.output = receipt
        nav.showRightInspector = true
        // The shared operation wrapper sets its generic completion status on return.
        DispatchQueue.main.async { [weak self] in
            guard let self, self.design.output == receipt else { return }
            self.status = receipt
        }
    }
}
