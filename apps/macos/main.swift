import AppKit
import Darwin
import Foundation
import SwiftUI

@MainActor private struct AppearanceRootView<Content: View>: View {
    @ObservedObject var appearance: AppAppearance
    let content: Content

    var body: some View {
        content
            .onChange(of: appearance.preference) { _, _ in
                appearance.apply()
            }
    }
}

// Serialize the two stderr consumers so termination classifies the full final line,
// even when the readiness callback is still waiting to run on the main actor.
private final class ServiceStderrTail: @unchecked Sendable {
    private let lock = NSLock()
    private var bytes = Data()
    private var finished = false

    private func append(_ data: Data) {
        bytes.append(data)
        if bytes.count > 32768 { bytes.removeFirst(bytes.count - 32768) }
    }

    func read(from handle: FileHandle) -> Data? {
        lock.lock()
        defer { lock.unlock() }
        guard !finished else { return nil }
        let chunk = handle.availableData
        append(chunk)
        return chunk
    }

    func finish(from handle: FileHandle) -> String {
        lock.lock()
        defer { lock.unlock() }
        finished = true
        if let trailing = try? handle.readToEnd() { append(trailing) }
        return String(decoding: bytes, as: UTF8.self)
    }
}

@MainActor final class Desktop: NSObject, NSApplicationDelegate {
    let reopenArchiveSmoke = CommandLine.arguments.contains("--smoke-archive-reopen")
    let paperSmoke = CommandLine.arguments.contains("--smoke-papers")
    var smoke: Bool { paperSmoke || reopenArchiveSmoke || CommandLine.arguments.contains("--smoke") }
    let client = Client()
    var window: NSWindow!
    var service: Process?
    var serviceStdinPipe: Pipe?
    var received = Data()
    var root: URL!
    var closed = false
    var starting = false

    // Dynamically localized macOS menu bar items
    var settingsMenuItem: NSMenuItem?
    var hideMenuItem: NSMenuItem?
    var hideOthersMenuItem: NSMenuItem?
    var showAllMenuItem: NSMenuItem?
    var quitMenuItem: NSMenuItem?

    var fileSubmenu: NSMenu?
    var newProjectMenuItem: NSMenuItem?
    var importSeqMenuItem: NSMenuItem?
    var pasteSeqMenuItem: NSMenuItem?
    var saveReportMenuItem: NSMenuItem?
    var exportSeqMenuItem: NSMenuItem?
    var closeMenuItem: NSMenuItem?

    var editSubmenu: NSMenu?
    var undoMenuItem: NSMenuItem?
    var redoMenuItem: NSMenuItem?
    var cutMenuItem: NSMenuItem?
    var copyMenuItem: NSMenuItem?
    var pasteMenuItem: NSMenuItem?
    var selectAllMenuItem: NSMenuItem?
    var findMenuItem: NSMenuItem?
    var searchMenuItem: NSMenuItem?

    var viewSubmenu: NSMenu?
    var toggleSidebarMenuItem: NSMenuItem?
    var toggleInspectorMenuItem: NSMenuItem?
    var toggleViewModeMenuItem: NSMenuItem?
    var zoomInMenuItem: NSMenuItem?
    var zoomOutMenuItem: NSMenuItem?
    var zoomResetMenuItem: NSMenuItem?
    var refreshMenuItem: NSMenuItem?
    var fullScreenMenuItem: NSMenuItem?

    var toolsSubmenu: NSMenu?
    var studioMenuItem: NSMenuItem?
    var pipelinesMenuItem: NSMenuItem?
    var diffMenuItem: NSMenuItem?
    var measurementsMenuItem: NSMenuItem?
    var plansMenuItem: NSMenuItem?
    var papersMenuItem: NSMenuItem?
    var catalogMenuItem: NSMenuItem?
    var designPrimersMenuItem: NSMenuItem?
    var autoAnnotateMenuItem: NSMenuItem?

    var windowSubmenu: NSMenu?
    var minimizeMenuItem: NSMenuItem?
    var zoomWindowMenuItem: NSMenuItem?

    var helpSubmenu: NSMenu?
    var shortcutsMenuItem: NSMenuItem?

    // MARK: - Standard macOS Shortcut Actions

    @objc func triggerSettings() {
        guard client.ready else { return }
        if client.nav.showEnvironmentSettings {
            client.nav.showEnvironmentSettings = false
        } else {
            client.presentSheet { self.client.nav.showEnvironmentSettings = true }
        }
    }

    @objc func triggerNewProject() {
        guard client.ready && !client.busy else { return }
        client.presentSheet {
            self.client.nav.newProjectModalName = ""
            self.client.nav.showNewProject = true
        }
    }

    @objc func triggerImportSequence() {
        guard client.ready && !client.busy else { return }
        client.work(client.t("导入序列", "Import sequence")) { try await self.client.importFile(self.client.nav.format) }
    }

    @objc func triggerPasteSequence() {
        guard client.ready && !client.busy else { return }
        if client.nav.format == "snapgene" { client.nav.format = "fasta" }
        client.presentSheet { self.client.nav.showPaste = true }
    }

    @objc func triggerSaveReport() {
        guard client.ready && !client.busy else { return }
        guard !client.design.selection.isEmpty else {
            client.status = client.t("请先设计并选中一组候选引物后再保存报告。", "Design and select a primer pair before saving a report.")
            return
        }
        client.work(client.t("保存报告", "Save report")) { try await self.client.report(includeEvidence: self.client.design.includeMeasurements) }
    }

    @objc func triggerExportSequence() {
        guard client.ready && !client.busy else { return }
        guard !client.sid.isEmpty else {
            client.status = client.t("请先打开序列后再导出。", "Open a sequence before exporting.")
            return
        }
        client.work(client.t("导出序列", "Export sequence")) {
            try await self.client.exportSequence(id: self.client.sid, format: .genbank)
        }
    }

    @objc func triggerCloseSheetOrWindow() {
        if client.dismissActiveSheet() { return }
        window?.performClose(nil)
    }

    @objc func triggerSequenceFind() {
        guard client.ready else { return }
        guard !client.sid.isEmpty else {
            client.status = client.t("请先打开序列以使用序列内查找。", "Open a sequence to search inside it.")
            return
        }
        client.ed.findVisible.toggle()
    }

    @objc func triggerGlobalSearch() {
        guard client.ready else { return }
        if client.nav.showGlobalSearch {
            client.nav.showGlobalSearch = false
        } else {
            client.presentSheet { self.client.nav.showGlobalSearch = true }
        }
    }

    @objc func triggerToggleLeftSidebar() {
        client.nav.showLeftSidebar.toggle()
    }

    @objc func triggerToggleRightInspector() {
        client.nav.showRightInspector.toggle()
    }

    @objc func triggerToggleViewMode() {
        let modes = ["split", "map", "dsdna", "plain"]
        let current = modes.firstIndex(of: client.ed.sequenceViewMode) ?? 0
        client.ed.sequenceViewMode = modes[(current + 1) % modes.count]
    }

    @objc func triggerZoomIn() {
        client.viewerState.mapPan.stepZoom(by: 0.5)
    }

    @objc func triggerZoomOut() {
        client.viewerState.mapPan.stepZoom(by: -0.5)
    }

    @objc func triggerZoomReset() {
        client.viewerState.mapPan.reset()
    }

    @objc func triggerRefreshWorkspace() {
        guard client.ready && !client.busy else { return }
        client.work(client.t("刷新工作区", "Refresh workspace")) { try await self.client.refreshWorkspace() }
    }

    @objc func triggerDesignStudio() {
        guard client.ready else { return }
        if client.showDesignStudio {
            client.showDesignStudio = false
        } else {
            client.presentSheet { self.client.showDesignStudio = true }
        }
    }

    @objc func triggerPipelines() {
        guard client.ready else { return }
        if client.nav.showPipelines {
            client.nav.showPipelines = false
        } else {
            client.presentSheet { self.client.nav.showPipelines = true }
        }
    }

    @objc func triggerSequenceDiff() {
        guard client.ready else { return }
        guard !client.pid.isEmpty else {
            client.status = client.t("请先选择项目以使用序列对比。", "Select a project to open Sequence Diff.")
            return
        }
        if client.nav.showDiff {
            client.nav.showDiff = false
        } else {
            client.presentSheet { self.client.nav.showDiff = true }
        }
    }

    @objc func triggerMeasurements() {
        guard client.ready else { return }
        guard !client.pid.isEmpty else {
            client.status = client.t("请先选择项目以打开实验记录。", "Select a project to open Measurements & QC.")
            return
        }
        if client.meas.showMeasurements {
            client.meas.showMeasurements = false
        } else {
            client.presentSheet { self.client.meas.showMeasurements = true }
        }
    }

    @objc func triggerPapers() { client.showPaperReader() }

    @objc func triggerToolCatalog() {
        if client.nav.showToolCatalog { client.nav.showToolCatalog = false }
        else if client.ready && !client.hasBlockingSheetOpen { client.openSheet(.toolCatalog) }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        client.queueCatalogs(urls)
    }

    @objc func triggerExperimentPlans() {
        guard client.ready else { return }
        guard !client.pid.isEmpty else {
            client.status = client.t("请先选择项目以查看实验方案。", "Select a project to view Experiment Plans.")
            return
        }
        if client.nav.showExperimentPlans {
            client.nav.showExperimentPlans = false
        } else {
            client.presentSheet { self.client.nav.showExperimentPlans = true }
        }
    }

    @objc func triggerDesignPrimers() {
        guard client.ready && !client.busy else { return }
        guard !client.sid.isEmpty else {
            client.status = client.t("请先打开序列以设计引物。", "Open a sequence to design primers.")
            return
        }
        client.work(client.t("Primer3 设计", "Primer3 design")) { try await self.client.designPrimers() }
    }

    @objc func triggerAutoAnnotate() {
        guard client.ready && !client.busy else { return }
        guard !client.sid.isEmpty && !client.isMRNA else {
            client.status = client.t("请先打开 DNA / 质粒序列进行自动注释。", "Open a DNA / plasmid sequence to auto-annotate.")
            return
        }
        client.work(client.t("质粒元件自动注释", "Auto-annotate plasmid")) {
            let res = try await self.client.autoAnnotateSequence(apply: true)
            self.client.featureEditorState.autoAnnotateSummary = self.client.t(
                "匹配 \(num(res, "match_count")) 项，新增 \(num(res, "added_feature_count")) 条注释",
                "Matched \(num(res, "match_count")), added \(num(res, "added_feature_count")) feature(s)"
            )
        }
    }

    @objc func triggerShortcutsHelp() {
        if client.nav.showShortcuts {
            client.nav.showShortcuts = false
        } else {
            client.presentSheet { self.client.nav.showShortcuts = true }
        }
    }

    func refreshMenuLanguage(_ lang: AppLang) {
        let en = (lang == .en)
        settingsMenuItem?.title = en ? "Settings…" : "设置…"
        hideMenuItem?.title = en ? "Hide OpenMolLab" : "隐藏 OpenMolLab"
        hideOthersMenuItem?.title = en ? "Hide Others" : "隐藏其他"
        showAllMenuItem?.title = en ? "Show All" : "全部显示"
        quitMenuItem?.title = en ? "Quit OpenMolLab" : "退出 OpenMolLab"

        fileSubmenu?.title = en ? "File" : "文件"
        newProjectMenuItem?.title = en ? "New Project…" : "新建项目…"
        importSeqMenuItem?.title = en ? "Import Sequence…" : "从文件导入序列…"
        pasteSeqMenuItem?.title = en ? "Paste Sequence…" : "粘贴序列…"
        saveReportMenuItem?.title = en ? "Save Report" : "保存报告"
        exportSeqMenuItem?.title = en ? "Export Sequence (GenBank)…" : "导出当前序列 (GenBank)…"
        closeMenuItem?.title = en ? "Close" : "关闭"

        editSubmenu?.title = en ? "Edit" : "编辑"
        undoMenuItem?.title = en ? "Undo" : "撤销"
        redoMenuItem?.title = en ? "Redo" : "重做"
        cutMenuItem?.title = en ? "Cut" : "剪切"
        copyMenuItem?.title = en ? "Copy" : "拷贝"
        pasteMenuItem?.title = en ? "Paste" : "粘贴"
        selectAllMenuItem?.title = en ? "Select All" : "全选"
        findMenuItem?.title = en ? "Find in Sequence…" : "序列内查找 (DNA / IUPAC / 6框)…"
        searchMenuItem?.title = en ? "Global Workspace Search…" : "跨项目全局检索…"

        viewSubmenu?.title = en ? "View" : "显示"
        toggleSidebarMenuItem?.title = en ? "Toggle Left Sidebar" : "显示 / 隐藏左侧栏"
        toggleInspectorMenuItem?.title = en ? "Toggle Right Inspector" : "显示 / 隐藏右侧分析栏"
        toggleViewModeMenuItem?.title = en ? "Next Sequence View" : "切换到下一种序列视图"
        zoomInMenuItem?.title = en ? "Zoom In Sequence Map" : "放大序列图谱"
        zoomOutMenuItem?.title = en ? "Zoom Out Sequence Map" : "缩小序列图谱"
        zoomResetMenuItem?.title = en ? "Actual Size" : "实际大小"
        refreshMenuItem?.title = en ? "Refresh Workspace" : "刷新工作区"
        fullScreenMenuItem?.title = en ? "Toggle Full Screen" : "进入 / 退出全屏"

        toolsSubmenu?.title = en ? "Tools" : "工具"
        studioMenuItem?.title = en ? "Design Studio…" : "设计工作台…"
        pipelinesMenuItem?.title = en ? "Automated Pipelines…" : "自动流水线…"
        diffMenuItem?.title = en ? "Sequence Diff…" : "序列对比…"
        measurementsMenuItem?.title = en ? "Measurements & QC…" : "实验记录与质控…"
        plansMenuItem?.title = en ? "Experiment Plans & Export…" : "实验方案中心与分发…"
        papersMenuItem?.title = en ? "AI Paper Assistant…" : "AI 论文助手…"
        catalogMenuItem?.title = en ? "Tool Catalog…" : "工具目录…"
        designPrimersMenuItem?.title = en ? "Run Primer Design" : "自由设计引物"
        autoAnnotateMenuItem?.title = en ? "Auto-Annotate Sequence" : "质粒元件自动注释"

        windowSubmenu?.title = en ? "Window" : "窗口"
        minimizeMenuItem?.title = en ? "Minimize" : "最小化"
        zoomWindowMenuItem?.title = en ? "Zoom" : "缩放"

        helpSubmenu?.title = en ? "Help" : "帮助"
        shortcutsMenuItem?.title = en ? "Keyboard Shortcuts…" : "键盘快捷键一览…"
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let chosen = ProcessInfo.processInfo.environment["OPENMOLLAB_DATA_DIR"].map { URL(fileURLWithPath: $0) }
        if smoke {
            guard let isolated = chosen?.standardizedFileURL.resolvingSymlinksInPath(),
                  ["/private/tmp/", "/tmp/", "/private/var/folders/", "/var/folders/"]
                    .contains(where: { isolated.path.hasPrefix($0) }),
                  (reopenArchiveSmoke && !paperSmoke
                    ? FileManager.default.fileExists(atPath: isolated.appendingPathComponent("archived-project-smoke.json").path)
                    : !FileManager.default.fileExists(atPath: isolated.path)) else {
                fail("Native smoke requires an explicit temporary workspace (new, or carrying the reopen fixture).")
                return
            }
        }
        root = chosen ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
            (Bundle.main.object(forInfoDictionaryKey: "OpenMolLabWorkspace") as? String) ?? ".local/share/openmollab")
        if paperSmoke {
            Task {
                do {
                    try await runPaperSmoke()
                    try await runCatalogSmoke()
                    try await runReferenceSmoke()
                    print("Native bibliography · offline merge, DOI lookup, JSON export and privacy checks: PASS")
                    print("Native tool catalog · local and external metadata, filters, favorites and copy: PASS")
                    print("Native paper reader · offline catalog, PDF search, source locations, notes and consent checks: PASS")
                    exit(0)
                } catch { fail(error.localizedDescription) }
            }
            return
        }
        let frame = NSRect(x: 0, y: 0, width: 1320, height: 860)
        window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.title = "OpenMolLab"
        window.minSize = NSSize(width: 960, height: 640)
        window.isReleasedWhenClosed = false
        window.center()
        AppAppearance.shared.apply()
        let hosting = NSHostingView(rootView: AppearanceRootView(
            appearance: AppAppearance.shared,
            content: Workspace(c: client, nav: client.nav, ed: client.ed, d: client.design, m: client.meas)
        ))
        // Let the SwiftUI split view drive the native window toolbar.
        hosting.sceneBridgingOptions = [.toolbars, .title]
        window.titleVisibility = .hidden
        window.toolbarStyle = .unified
        window.contentView = hosting
        if !smoke { window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true) }
        start()
        DispatchQueue.main.asyncAfter(deadline: .now() + 40) { [weak self] in
            if self?.client.ready == false { self?.fail(tr("本地服务启动超时。", "Local service startup timed out.")) }
        }
    }

    private func stopServiceSync(timeoutSeconds: Double = 2.5) {
        if let pipe = serviceStdinPipe {
            try? pipe.fileHandleForWriting.close()
            serviceStdinPipe = nil
        }
        guard let p = service, p.isRunning else { return }
        let pid = p.processIdentifier
        p.terminate()
        let deadline = Date().addingTimeInterval(timeoutSeconds)
        while p.isRunning && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.05)
        }
        if p.isRunning && pid > 1 {
            _ = Darwin.kill(pid, SIGKILL)
            let killDeadline = Date().addingTimeInterval(0.5)
            while p.isRunning && Date() < killDeadline {
                Thread.sleep(forTimeInterval: 0.02)
            }
        }
    }

    func start() {
        guard let python = appPython(),
              FileManager.default.isExecutableFile(atPath: python) else {
            fail(tr("找不到本机运行环境，请重新构建。", "Bundled Python runtime not found; please rebuild the app."))
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        let appPid = String(ProcessInfo.processInfo.processIdentifier)
        p.arguments = ["-I", "-B", "-m", "openmollab.cli", "--data-dir", root.path,
                       "serve", "--port", "0", "--parent-pid", appPid, "--watch-stdin"]
        p.currentDirectoryURL = FileManager.default.homeDirectoryForCurrentUser
        let errPipe = Pipe()
        let inPipe = Pipe()
        p.standardError = errPipe
        p.standardInput = inPipe
        p.standardOutput = FileHandle.nullDevice
        serviceStdinPipe = inPipe
        let stderrTail = ServiceStderrTail()
        errPipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            guard let data = stderrTail.read(from: h) else { return }
            if data.isEmpty { h.readabilityHandler = nil; return }
            Task { @MainActor [weak self] in self?.load(data) }
        }
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            errPipe.fileHandleForReading.readabilityHandler = nil
            let stderrText = stderrTail.finish(from: errPipe.fileHandleForReading)
            Task { @MainActor [weak self] in
                guard let self, !self.closed else { return }
                let lockMarker = "OpenMolLab: WORKSPACE_LOCKED: Another OpenMolLab instance is already using this workspace."
                let isLocked = code == 2 && stderrText.split(whereSeparator: \.isNewline).contains(Substring(lockMarker))
                if isLocked {
                    self.fail(tr(
                        "当前工作区正被另一个 OpenMolLab 实例（桌面版或终端版）占用，请先关闭另一个实例后重新打开。",
                        "This workspace is already locked by another OpenMolLab instance (Desktop or CLI). Close the other instance and reopen."
                    ))
                } else {
                    let tailLine = stderrText
                        .split(whereSeparator: \.isNewline)
                        .last
                        .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) } ?? ""
                    let detail = tailLine.isEmpty ? "" : "\n\n\(tailLine)"
                    self.fail(tr(
                        "本地服务意外退出（退出码 \(code)）。请检查工作区权限或重新构建应用。\(detail)",
                        "Local service exited unexpectedly (exit code \(code)). Check workspace permissions or rebuild the app.\(detail)"
                    ))
                }
            }
        }
        do { try p.run(); service = p }
        catch { fail(tr("不能启动本地服务：\(error.localizedDescription)", "Failed to start local service: \(error.localizedDescription)")) }
    }

    func load(_ data: Data) {
        guard !starting else { return }
        received.append(data); if received.count > 32768 { received.removeFirst(received.count - 32768) }
        let message = String(decoding: received, as: UTF8.self)
        guard let port = message.range(of: #"(?<=http://127\.0\.0\.1:)\d+"#, options: .regularExpression),
              let url = URL(string: "http://127.0.0.1:" + message[port]),
              let token = try? String(contentsOf: root.appendingPathComponent("session-token"), encoding: .utf8) else { return }
        starting = true
        client.origin = url
        client.workspaceRoot = root
        client.token = token.trimmingCharacters(in: .whitespacesAndNewlines)
        Task {
            do {
                try await client.initial()
                client.receivePendingCatalogs()
                if reopenArchiveSmoke {
                    try await checkArchiveAfterReopen()
                    print("Native Mac · archived report and measured input persisted after full app restart: PASS")
                    closed = true
                    stopServiceSync(timeoutSeconds: 2.5)
                    exit(0)
                }
                if smoke {
                    try await client.newProject("Native Mac smoke")
                    try await client.importDemo()
                    try await client.designPrimers()
                    try await client.review("thermo", "/primers/analyze")
                    try await client.review("pcr", "/pcr/simulate")
                    try await client.prepareReference()
                    try await client.review("specificity", "/primers/specificity")
                    try await client.report()
                    let snapshot = try await client.api("/reports/" + client.design.activeReport)
                    guard !client.design.candidates.isEmpty, !client.design.activeReport.isEmpty,
                          let report = snapshot["reviews"] as? Object, report.count == 3 else { throw AppError(text: "Native smoke did not complete.") }
                    if let fixtureDir = ProcessInfo.processInfo.environment["OPENMOLLAB_SMOKE_FIXTURES"] {
                        try await runMeasurementSmoke(fixtureDir)
                        try await runProjectExchangeSmoke()
                        try await runProjectArchiveSmoke(fixtureDir)
                    }
                    if let archiveDir = ProcessInfo.processInfo.environment["OPENMOLLAB_SMOKE_PUBLIC_GENBANK"] {
                        try await runMRNAArchiveSmoke(archiveDir)
                    }
                    if let advancedDir = ProcessInfo.processInfo.environment["OPENMOLLAB_SMOKE_ADVANCED"] {
                        try await runAdvancedSmoke(advancedDir)
                    }
                    try await runFreeDesignSmoke()
                    print("SwiftUI macOS native client · authenticated ACTB + free sequence design workflow and report: PASS")
                    closed = true
                    stopServiceSync(timeoutSeconds: 2.5)
                    exit(0)
                }
            } catch { fail(error.localizedDescription) }
        }
    }

    func fail(_ message: String) {
        guard !closed else { return }; closed = true
        client.status = message
        client.lastError = message
        if let pipe = serviceStdinPipe {
            try? pipe.fileHandleForWriting.close()
            serviceStdinPipe = nil
        }
        if let p = service, p.isRunning { p.terminate() }
        if smoke { FileHandle.standardError.write(Data((message + "\n").utf8)); exit(1) }
        let alert = NSAlert(); alert.messageText = "OpenMolLab"; alert.informativeText = message; alert.runModal()
        NSApp.terminate(nil)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        closed = true
        if let pipe = serviceStdinPipe {
            try? pipe.fileHandleForWriting.close()
            serviceStdinPipe = nil
        }
        if let p = service, p.isRunning {
            let pid = p.processIdentifier
            p.terminate()
            DispatchQueue.global(qos: .userInitiated).async {
                let deadline = Date().addingTimeInterval(2.5)
                while p.isRunning && Date() < deadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
                if p.isRunning && pid > 1 {
                    _ = Darwin.kill(pid, SIGKILL)
                    let killDeadline = Date().addingTimeInterval(0.5)
                    while p.isRunning && Date() < killDeadline {
                        Thread.sleep(forTimeInterval: 0.02)
                    }
                }
                DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
            }
            return .terminateLater
        }
        return .terminateNow
    }
}

MainActor.assumeIsolated {
UserDefaults.standard.set(150, forKey: "NSInitialToolTipDelay")
let app = NSApplication.shared
AppAppearance.shared.apply()
let desktop = Desktop()
app.delegate = desktop
let menu = NSMenu()

func addItem(_ submenu: NSMenu, _ title: String, _ action: Selector?, _ key: String = "",
             mods: NSEvent.ModifierFlags = [.command], target: AnyObject? = nil, alternate: Bool = false) -> NSMenuItem {
    let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
    if !key.isEmpty { item.keyEquivalentModifierMask = mods }
    item.target = target
    item.isAlternate = alternate
    submenu.addItem(item)
    return item
}

// 1. App Menu (OpenMolLab)
let appMenuItem = NSMenuItem()
menu.addItem(appMenuItem)
let appSubmenu = NSMenu(title: "OpenMolLab")
desktop.settingsMenuItem = addItem(appSubmenu, "Settings…", #selector(Desktop.triggerSettings), ",", target: desktop)
appSubmenu.addItem(NSMenuItem.separator())
desktop.hideMenuItem = addItem(appSubmenu, "Hide OpenMolLab", #selector(NSApplication.hide(_:)), "h")
desktop.hideOthersMenuItem = addItem(appSubmenu, "Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", mods: [.command, .option])
desktop.showAllMenuItem = addItem(appSubmenu, "Show All", #selector(NSApplication.unhideAllApplications(_:)))
appSubmenu.addItem(NSMenuItem.separator())
desktop.quitMenuItem = addItem(appSubmenu, "Quit OpenMolLab", #selector(NSApplication.terminate(_:)), "q")
appMenuItem.submenu = appSubmenu

// 2. File Menu
let fileMenuItem = NSMenuItem()
menu.addItem(fileMenuItem)
let fileSubmenu = NSMenu(title: "File")
desktop.fileSubmenu = fileSubmenu
desktop.newProjectMenuItem = addItem(fileSubmenu, "New Project…", #selector(Desktop.triggerNewProject), "n", target: desktop)
fileSubmenu.addItem(NSMenuItem.separator())
desktop.importSeqMenuItem = addItem(fileSubmenu, "Import Sequence…", #selector(Desktop.triggerImportSequence), "o", target: desktop)
desktop.pasteSeqMenuItem = addItem(fileSubmenu, "Paste Sequence…", #selector(Desktop.triggerPasteSequence), "v", mods: [.command, .shift], target: desktop)
fileSubmenu.addItem(NSMenuItem.separator())
desktop.saveReportMenuItem = addItem(fileSubmenu, "Save Report", #selector(Desktop.triggerSaveReport), "s", target: desktop)
desktop.exportSeqMenuItem = addItem(fileSubmenu, "Export Sequence (GenBank)…", #selector(Desktop.triggerExportSequence), "e", mods: [.command, .shift], target: desktop)
fileSubmenu.addItem(NSMenuItem.separator())
desktop.closeMenuItem = addItem(fileSubmenu, "Close", #selector(Desktop.triggerCloseSheetOrWindow), "w", target: desktop)
fileMenuItem.submenu = fileSubmenu

// 3. Edit Menu
let editMenuItem = NSMenuItem()
menu.addItem(editMenuItem)
let editSubmenu = NSMenu(title: "Edit")
desktop.editSubmenu = editSubmenu
desktop.undoMenuItem = addItem(editSubmenu, "Undo", Selector(("undo:")), "z")
desktop.redoMenuItem = addItem(editSubmenu, "Redo", Selector(("redo:")), "z", mods: [.command, .shift])
editSubmenu.addItem(NSMenuItem.separator())
desktop.cutMenuItem = addItem(editSubmenu, "Cut", #selector(NSText.cut(_:)), "x")
desktop.copyMenuItem = addItem(editSubmenu, "Copy", #selector(NSText.copy(_:)), "c")
desktop.pasteMenuItem = addItem(editSubmenu, "Paste", #selector(NSText.paste(_:)), "v")
desktop.selectAllMenuItem = addItem(editSubmenu, "Select All", #selector(NSText.selectAll(_:)), "a")
editSubmenu.addItem(NSMenuItem.separator())
desktop.findMenuItem = addItem(editSubmenu, "Find in Sequence…", #selector(Desktop.triggerSequenceFind), "f", target: desktop)
desktop.searchMenuItem = addItem(editSubmenu, "Global Workspace Search…", #selector(Desktop.triggerGlobalSearch), "k", target: desktop)
editMenuItem.submenu = editSubmenu

// 4. View Menu
let viewMenuItem = NSMenuItem()
menu.addItem(viewMenuItem)
let viewSubmenu = NSMenu(title: "View")
desktop.viewSubmenu = viewSubmenu
desktop.toggleSidebarMenuItem = addItem(viewSubmenu, "Toggle Left Sidebar", #selector(Desktop.triggerToggleLeftSidebar), "s", mods: [.command, .option], target: desktop)
desktop.toggleInspectorMenuItem = addItem(viewSubmenu, "Toggle Right Inspector", #selector(Desktop.triggerToggleRightInspector), "i", mods: [.command, .option], target: desktop)
desktop.toggleViewModeMenuItem = addItem(viewSubmenu, "Next Sequence View", #selector(Desktop.triggerToggleViewMode), "t", mods: [.command, .option], target: desktop)
viewSubmenu.addItem(NSMenuItem.separator())
desktop.zoomInMenuItem = addItem(viewSubmenu, "Zoom In Sequence Map", #selector(Desktop.triggerZoomIn), "=", mods: [.command], target: desktop)
_ = addItem(viewSubmenu, "Zoom In Sequence Map", #selector(Desktop.triggerZoomIn), "+", mods: [.command, .shift], target: desktop, alternate: true)
desktop.zoomOutMenuItem = addItem(viewSubmenu, "Zoom Out Sequence Map", #selector(Desktop.triggerZoomOut), "-", mods: [.command], target: desktop)
desktop.zoomResetMenuItem = addItem(viewSubmenu, "Actual Size", #selector(Desktop.triggerZoomReset), "0", mods: [.command], target: desktop)
viewSubmenu.addItem(NSMenuItem.separator())
desktop.refreshMenuItem = addItem(viewSubmenu, "Refresh Workspace", #selector(Desktop.triggerRefreshWorkspace), "r", target: desktop)
desktop.fullScreenMenuItem = addItem(viewSubmenu, "Toggle Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", mods: [.command, .control])
viewMenuItem.submenu = viewSubmenu

// 5. Tools Menu
let toolsMenuItem = NSMenuItem()
menu.addItem(toolsMenuItem)
let toolsSubmenu = NSMenu(title: "Tools")
desktop.toolsSubmenu = toolsSubmenu
desktop.studioMenuItem = addItem(toolsSubmenu, "Design Studio…", #selector(Desktop.triggerDesignStudio), "1", target: desktop)
desktop.pipelinesMenuItem = addItem(toolsSubmenu, "Automated Pipelines…", #selector(Desktop.triggerPipelines), "2", target: desktop)
desktop.diffMenuItem = addItem(toolsSubmenu, "Sequence Diff…", #selector(Desktop.triggerSequenceDiff), "3", target: desktop)
desktop.measurementsMenuItem = addItem(toolsSubmenu, "Measurements & QC…", #selector(Desktop.triggerMeasurements), "4", target: desktop)
desktop.plansMenuItem = addItem(toolsSubmenu, "Experiment Plans & Export…", #selector(Desktop.triggerExperimentPlans), "5", target: desktop)
desktop.papersMenuItem = addItem(toolsSubmenu, "AI Paper Assistant…", #selector(Desktop.triggerPapers), "6", target: desktop)
desktop.catalogMenuItem = addItem(toolsSubmenu, "Tool Catalog…", #selector(Desktop.triggerToolCatalog), "7", target: desktop)
toolsSubmenu.addItem(NSMenuItem.separator())
desktop.designPrimersMenuItem = addItem(toolsSubmenu, "Run Primer Design", #selector(Desktop.triggerDesignPrimers), "d", mods: [.command, .shift], target: desktop)
desktop.autoAnnotateMenuItem = addItem(toolsSubmenu, "Auto-Annotate Sequence", #selector(Desktop.triggerAutoAnnotate), "a", mods: [.command, .shift], target: desktop)
toolsMenuItem.submenu = toolsSubmenu

// 6. Window Menu
let windowMenuItem = NSMenuItem()
menu.addItem(windowMenuItem)
let windowSubmenu = NSMenu(title: "Window")
desktop.windowSubmenu = windowSubmenu
desktop.minimizeMenuItem = addItem(windowSubmenu, "Minimize", #selector(NSWindow.performMiniaturize(_:)), "m")
desktop.zoomWindowMenuItem = addItem(windowSubmenu, "Zoom", #selector(NSWindow.performZoom(_:)))
windowMenuItem.submenu = windowSubmenu
app.windowsMenu = windowSubmenu

// 7. Help Menu
let helpMenuItem = NSMenuItem()
menu.addItem(helpMenuItem)
let helpSubmenu = NSMenu(title: "Help")
desktop.helpSubmenu = helpSubmenu
desktop.shortcutsMenuItem = addItem(helpSubmenu, "Keyboard Shortcuts…", #selector(Desktop.triggerShortcutsHelp), "/", target: desktop)
helpMenuItem.submenu = helpSubmenu
app.helpMenu = helpSubmenu

desktop.refreshMenuLanguage(AppLocale.shared.lang)
AppLocale.shared.onChange = { [weak desktop] newLang in
    guard let desktop else { return }
    if desktop.client.lang != newLang {
        desktop.client.lang = newLang
    }
    desktop.refreshMenuLanguage(newLang)
}

app.mainMenu = menu
app.setActivationPolicy(desktop.smoke ? .accessory : .regular)
app.run()
}
