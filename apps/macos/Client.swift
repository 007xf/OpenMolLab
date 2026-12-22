import AppKit
import CryptoKit
import Foundation
import SwiftUI

enum ViewerExample: String, CaseIterable {
    case dna = "linear-dna"
    case mrna = "linear-mrna"

    func title(_ language: AppLang) -> String {
        switch self {
        case .dna: return language == .zh ? "线性 DNA · 720 bp" : "Linear DNA · 720 bp"
        case .mrna: return "mRNA · 480 nt"
        }
    }
}

@MainActor final class Client: ObservableObject {
    @Published var lang: AppLang = AppLocale.shared.lang {
        didSet {
            if ready && !busy && (status == "已连接本机 · 默认离线" || status == "Connected locally · Offline by default") {
                status = t("已连接本机 · 默认离线", "Connected locally · Offline by default")
            }
        }
    }
    @Published var status = AppLocale.shared.text("正在启动本地服务…", "Starting local service…")
    @Published var lastError = ""
    @Published var ready = false
    @Published var busy = false
    @Published var currentJob = ""
    @Published var jobProgress = 0
    @Published var jobStage = ""
    @Published var showReferenceLibrary = false
    @Published var showPluginWorkbench = false
    @Published var showDesignStudio = false
    @Published var showExcelWizard = false
    @Published var showRDMLWizard = false

    // Fine-grained ObservableObject sub-stores so typing, map scrubbing, or trace navigation
    // only re-renders the subscribing pane rather than the entire desktop window.
    let nav = NavigationState()
    let ed = SequenceEditorState()
    let design = PrimerDesignState()
    let meas = MeasurementSessionState()

    let referenceState = ReferenceLibraryState()
    let pluginState = PluginWorkbenchState()
    let studioState = DesignStudioState()
    let wizardState = InstrumentWizardState()
    let viewerState = SequenceViewerState()
    let sangerAssemblyState = SangerAssemblyState()
    let crisprEditState = CrisprEditState()
    let workflowState = PrimerWorkflowsState()
    let featureEditorState = FeatureEditorState()
    let diffState = SequenceDiffState()
    let globalSearchState = GlobalSearchState()
    let proposalState = AIProposalState()
    let wholePlasmidState = WholePlasmidState()
    let universalPrimerState = UniversalPrimerMatchState()
    let isoformState = IsoformPCRState()
    let m7State = M7ToolsState()
    let m8State = M8ToolsState()
    let pipelinesState = PipelinesState()
    let plansState = ExperimentPlansState()
    let paperState = PaperAssistantState()
    let toolCatalogState = ToolCatalogState()
    var pendingCatalogs: [URL] = []
    let envState = EnvironmentSettingsState()

    var origin: URL?
    var token = ""
    var workspaceRoot: URL?
    private var isWorking = false
    private var activeTaskTitle = ""
    private var busyDelayTask: Task<Void, Never>?
    private var inspectTask: Task<Void, Never>?
    let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 35
        config.httpShouldSetCookies = false
        config.connectionProxyDictionary = [:]
        return URLSession(configuration: config)
    }()

    func t(_ zh: String, _ en: String) -> String { lang == .en ? en : zh }

    var pid: String { nav.pid }
    var sid: String { nav.sid }
    var isMRNA: Bool { nav.isMRNA }
    var baseUnit: String { nav.baseUnit }
    var isArchivedReport: Bool { design.isArchivedReport }

    func work(_ title: String, _ task: @escaping () async throws -> Void) {
        if !ready {
            status = t("本地服务尚未就绪，请稍候…", "Local service is not ready yet…")
            return
        }
        if isWorking {
            busy = true
            let cur = activeTaskTitle.isEmpty ? t("当前任务", "current task") : activeTaskTitle
            status = t("正在执行「\(cur)」，请等待完成后再操作…", "Running \"\(cur)\", please wait for it to finish…")
            return
        }
        isWorking = true
        activeTaskTitle = title
        lastError = ""
        busyDelayTask?.cancel()
        busyDelayTask = Task {
            try? await Task.sleep(nanoseconds: 180_000_000)
            guard !Task.isCancelled, isWorking else { return }
            busy = true
            status = title + "…"
        }
        Task {
            defer {
                busyDelayTask?.cancel()
                busyDelayTask = nil
                isWorking = false
                activeTaskTitle = ""
                if busy { busy = false }
            }
            do {
                try await task()
                lastError = ""
                status = title + t("：完成", ": Done")
            } catch {
                let errMsg = "\(title)\(t("失败：", " failed: "))\(error.localizedDescription)"
                lastError = errMsg
                status = errMsg
            }
        }
    }

    /// Lightweight, cancelable range inspection for rapid feature/map navigation
    /// without toggling `busy` or re-rendering unrelated workspace panes.
    func inspectRangeQuietly() {
        guard ready, !sid.isEmpty else { return }
        inspectTask?.cancel()
        inspectTask = Task {
            do {
                try await inspect()
            } catch is CancellationError {
                return
            } catch {
                // URLSession may surface cancellation as URLError.cancelled instead.
                guard !Task.isCancelled else { return }
                status = error.localizedDescription
            }
        }
    }

    func raw(_ path: String, method: String = "GET", json: Object? = nil,
             payload: Data? = nil, contentType: String? = nil, headers: [String:String] = [:]) async throws -> Data {
        guard let origin, let url = URL(string: path, relativeTo: origin) else {
            throw AppError(text: t("本地服务尚未就绪。", "Local service is not ready yet."))
        }
        guard url.host == "127.0.0.1", url.port == origin.port else {
            throw AppError(text: t("不允许连接非本机地址。", "Refusing non-loopback address."))
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        for (key,value) in headers { req.setValue(value,forHTTPHeaderField:key) }
        if let json {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: json)
        } else if let payload, let contentType {
            req.setValue(contentType, forHTTPHeaderField: "Content-Type")
            req.httpBody = payload
        }
        let (data, response) = try await session.data(for: req)
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200...299).contains(code) else {
            let value = (try? JSONSerialization.jsonObject(with: data)) as? Object
            let err = value?["error"] as? Object ?? [:]
            throw AppError(text: err.isEmpty
                           ? t("本地服务返回 HTTP \(code)", "Local service returned HTTP \(code)")
                           : str(err,"code") + t("：", ": ") + str(err,"message"))
        }
        return data
    }

    func api(_ path: String, _ method: String = "GET", _ body: Object? = nil) async throws -> Object {
        let data = try await raw("/api/v1" + path, method: method, json: body)
        guard let obj = try JSONSerialization.jsonObject(with: data) as? Object else {
            throw AppError(text: t("本地响应格式无效。", "Invalid JSON response from local service."))
        }
        return obj
    }

    func initial() async throws {
        nav.projects = items(try await api("/projects"))
        nav.catalog = items(try await api("/references/catalog"))
        nav.presetVectors = items(try await api("/catalog/vectors"))
        ready = true
        status = t("已连接本机 · 默认离线", "Connected locally · Offline by default")
    }

    func selectProject(_ p: Object) async throws {
        inspectTask?.cancel()
        if str(p,"id") != pid {
            nav.sequences = []; design.reports = []
            sangerAssemblyState.selectedArchivedIDs = []; sangerAssemblyState.localAB1Files = []
            sangerAssemblyState.archiveLabel = ""; sangerAssemblyState.linkSelectedPair = false
            crisprEditState.controlURL = nil; crisprEditState.editedURL = nil; crisprEditState.guideSequence = ""
            referenceState.reset(); pluginState.reset(); studioState.reset(); workflowState.reset(); diffState.reset(); proposalState.reset()
            wholePlasmidState.reset(); universalPrimerState.reset(); isoformState.reset(); m7State.reset(); m8State.reset(); pipelinesState.reset(); plansState.reset()
        }
        nav.project = p; nav.sequence = [:]; nav.revisions = []; nav.sequenceLineage = [:]
        viewerState.resetSequence()
        ed.resetForProject()
        design.clearDesign()
        meas.resetForProject()
        try await loadEvidence()
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        design.reports = items(try await api("/projects/" + pid + "/reports"))
    }

    func newProject(_ name: String) async throws {
        guard !name.trimmingCharacters(in: .whitespaces).isEmpty else {
            throw AppError(text: t("请输入项目名称。", "Please enter a project name."))
        }
        let p = try await api("/projects","POST",["name":name])
        nav.projects = items(try await api("/projects"))
        try await selectProject(p)
    }

    func clearDesign() { design.clearDesign() }

    func selectSequence(_ row: Object, rev: Int? = nil) async throws {
        let id = str(row,"id")
        let uri = "/sequences/" + id
        let projectID = pid
        let selected = try await api(uri + (rev.map { "?revision=\($0)" } ?? ""))
        let revisions = items(try await api(uri + "/revisions"))
        guard pid == projectID else { throw CancellationError() }
        inspectTask?.cancel()
        nav.sequence = selected
        viewerState.resetSequence()
        nav.revisions = revisions
        nav.sequenceLineage = [:]
        ed.resetForSequence(length: num(nav.sequence,"length"))
        design.clearDesign()
        meas.sangerAssemblyResult = [:]
        ed.details = pretty(["features":nav.sequence["features"] ?? []])
        if ed.showMapRestriction { scanUniqueCutters() }
        try await inspect()
    }

    /// Runs outside `work`, so ticking Cutters is never refused while another task holds the queue.
    func scanUniqueCutters() {
        guard !pid.isEmpty, !sid.isEmpty, ed.mapRestrictionScan != "done" else { return }
        guard ready else { ed.mapRestrictionScan = "failed"; return }
        let project = pid, sequence = sid, revision = num(nav.sequence, "revision")
        ed.mapRestrictionScan = ""
        Task {
            var sites: [Object]?
            var failure = ""
            do {
                let res = try await api("/tools/restriction", "POST", [
                    "project_id": project, "sequence_id": sequence, "revision": revision,
                    "unique_only": true, "min_recognition_length": 6,
                ])
                sites = res["sites"] as? [Object] ?? []
            } catch {
                failure = error.localizedDescription
            }
            // A late answer for another sequence or revision must not touch the one on screen.
            guard pid == project, sid == sequence, num(nav.sequence, "revision") == revision,
                  ed.mapRestrictionScan != "done" else { return }
            if let sites {
                ed.mapRestrictionSites = sites
                ed.mapRestrictionScan = "done"
            } else {
                ed.mapRestrictionScan = "failed"
                status = t("扫描单切限制酶失败：", "Scan unique cutters failed: ") + failure
            }
        }
    }

    func inspect() async throws {
        guard !sid.isEmpty, let a = Int(ed.start), let b = Int(ed.end) else {
            throw AppError(text: t("请打开序列并输入整数坐标。", "Open a sequence and enter integer coordinates."))
        }
        let sequenceID = sid, revision = num(nav.sequence, "revision")
        let reverse = ed.reverse, translate = ed.translate
        let result = try await api("/sequences/" + sequenceID + "/inspect","POST",
                                   ["revision":revision,"start":a,"end":b,"strand":reverse ? -1 : 1,"translate":translate])
        guard !Task.isCancelled, sid == sequenceID, num(nav.sequence, "revision") == revision,
              Int(ed.start) == a, Int(ed.end) == b, ed.reverse == reverse, ed.translate == translate else { return }
        ed.display = str(result,"sequence")
        let gc = (result["gc_percent_known_acgt"] as? Double).map { String(format:"%.2f%%", $0) } ?? t("不适用", "N/A")
        ed.metrics = t(
            "\(SequenceFormatting.formattedLength(num(result,"length"))) \(baseUnit) · GC \(gc) · 模糊碱基 \(num(result,"ambiguous_bases"))",
            "\(SequenceFormatting.formattedLength(num(result,"length"))) \(baseUnit) · GC \(gc) · Ambiguous \(num(result,"ambiguous_bases"))"
        )
        if let tObj = result["translation"] as? Object { ed.metrics += " · " + str(tObj,"amino_acids") }
        ed.metricsRange = "\(a)-\(b)"
    }

    func shortVectorLabel(_ row: Object) -> String {
        switch str(row, "id") {
        case "puc19": return "pUC19"
        case "pet28a": return "pET-28a(+)"
        case "pcdna3_1": return "pcDNA3.1(+)"
        case "pu6_ef1a_crispr": return "pU6-EF1a-CRISPR"
        default:
            let raw = str(row, "name").trimmingCharacters(in: .whitespacesAndNewlines)
            if let range = raw.range(of: " Demo") {
                return String(raw[..<range.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
            if let range = raw.range(of: " (") {
                return String(raw[..<range.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines)
            }
            return raw.isEmpty ? t("默认项目", "Default Project") : String(raw.prefix(40))
        }
    }

    func ensureProjectForImport(defaultName: String? = nil) async throws {
        if !pid.isEmpty { return }
        let trimmed = (defaultName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let targetName = trimmed.isEmpty ? t("默认项目", "Default Project") : String(trimmed.prefix(80))
        if let existing = nav.projects.first(where: { str($0, "name") == targetName }) {
            try await selectProject(existing)
            return
        }
        try await newProject(targetName)
    }

    func importViewerExample(_ example: ViewerExample) async throws {
        guard let url = Bundle.main.url(forResource: example.rawValue, withExtension: "gb", subdirectory: "Examples") else {
            throw AppError(text: t("应用中缺少示例文件。", "The bundled example file is missing."))
        }
        let text = try String(contentsOf: url, encoding: .utf8)
        try await importText(text, "genbank", defaultProjectName: t("图谱示例", "Map examples"))
    }

    func importDemo() async throws {
        try await ensureProjectForImport()
        let b = try await api("/projects/" + pid + "/sequences/import-reviewed","POST",["accession":"NM_001101.5"])
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        if let row = (b["records"] as? [Object])?.first { try await selectSequence(row) }
    }

    func importCatalog(_ row: Object) async throws {
        let label = str(row, "name").trimmingCharacters(in: .whitespacesAndNewlines)
        try await ensureProjectForImport(defaultName: label.isEmpty ? nil : label)
        let result = try await api("/projects/" + pid + "/sequences/from-catalog/" + str(row,"accession"),"POST",
                                   ["expected_sha256":str(row,"sha256")])
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        if let row = (result["records"] as? [Object])?.first { try await selectSequence(row) }
    }

    func importPresetVector(_ row: Object) async throws {
        try await ensureProjectForImport(defaultName: shortVectorLabel(row))
        let res = try await api("/projects/" + pid + "/sequences/from-vector/" + str(row, "id"), "POST", [:])
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        if let rec = res["record"] as? Object { try await selectSequence(rec) }
    }

    func importText(_ text: String, _ format: String, defaultProjectName: String? = nil) async throws {
        try await ensureProjectForImport(defaultName: defaultProjectName)
        let b = try await api("/projects/" + pid + "/sequences/import","POST",["format":format,"text":text])
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        if let row = (b["records"] as? [Object])?.first { try await selectSequence(row) }
    }

    func importFile(_ format: String) async throws {
        let panel = NSOpenPanel(); panel.canChooseDirectories = false
        guard panel.runModal() == .OK, let file = panel.url else { return }
        let values = try file.resourceValues(forKeys:[.fileSizeKey])
        guard (values.fileSize ?? Int.max) <= 4_000_000 else {
            throw AppError(text: t("文件超过 4 MB。", "File exceeds 4 MB."))
        }
        let stem = file.deletingPathExtension().lastPathComponent
        if format == "snapgene" {
            try await ensureProjectForImport(defaultName: stem.isEmpty ? nil : stem)
            let rawBytes = try Data(contentsOf: file)
            let b64 = rawBytes.base64EncodedString()
            var payload: Object = ["format": "snapgene", "base64_data": b64]
            if !stem.isEmpty { payload["name"] = stem }
            let b = try await api("/projects/" + pid + "/sequences/import", "POST", payload)
            nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
            if let row = (b["records"] as? [Object])?.first { try await selectSequence(row) }
            return
        }
        try await importText(String(contentsOf:file,encoding:.utf8), format, defaultProjectName: stem.isEmpty ? nil : stem)
    }

    func edit(_ newName: String, _ newSequence: String) async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        var body: Object = ["expected_revision":num(prev,"revision"),"name":newName]
        if newSequence != str(prev,"sequence") { body["sequence"] = newSequence }
        _ = try await api("/sequences/" + sid,"PATCH",body)
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func saveFeatures(_ updatedFeatures: [Object]) async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        let body: Object = ["expected_revision": num(prev, "revision"), "features": updatedFeatures]
        _ = try await api("/sequences/" + sid, "PATCH", body)
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func addFeature(_ feature: Object) async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        let body: Object = ["expected_revision": num(prev, "revision"), "feature": feature]
        _ = try await api("/sequences/" + sid + "/features", "POST", body)
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func updateFeature(index: Int, feature: Object) async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        let body: Object = ["expected_revision": num(prev, "revision"), "feature": feature]
        _ = try await api("/sequences/" + sid + "/features/\(index)", "PATCH", body)
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func deleteFeature(index: Int) async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        let rev = num(prev, "revision")
        _ = try await api("/sequences/" + sid + "/features/\(index)?expected_revision=\(rev)", "DELETE")
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func autoAnnotateSequence(apply: Bool) async throws -> Object {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let prev = nav.sequence
        var body: Object = ["apply": apply, "merge_mode": "skip_overlapping"]
        if apply { body["expected_revision"] = num(prev, "revision") }
        let res = try await api("/sequences/" + sid + "/features/auto-annotate", "POST", body)
        if apply {
            nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
            try await selectSequence(prev)
        }
        design.output = pretty(res)
        return res
    }

    func importGFF3Annotations() async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        let panel = NSOpenPanel(); panel.canChooseDirectories = false
        guard panel.runModal() == .OK, let file = panel.url else { return }
        let values = try file.resourceValues(forKeys: [.fileSizeKey])
        guard (values.fileSize ?? Int.max) <= 4_000_000 else {
            throw AppError(text: t("文件超过 4 MB。", "File exceeds 4 MB."))
        }
        let text = try String(contentsOf: file, encoding: .utf8)
        let prev = nav.sequence
        _ = try await api("/sequences/" + sid + "/features/import-gff3", "POST", [
            "expected_revision": num(prev, "revision"),
            "text": text,
            "mode": "append",
        ])
        nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        try await selectSequence(prev)
    }

    func scanTemplateHairpinsForMap() async throws {
        guard !pid.isEmpty, !sid.isEmpty else { return }
        let res = try await api("/tools/primers/template-structure", "POST", [
            "project_id": pid,
            "sequence_id": sid,
            "revision": num(nav.sequence, "revision"),
            "conditions": ["polymerase": design.polymerase],
        ])
        ed.templateStructureRegions = res["regions"] as? [Object] ?? []
        design.output = pretty(res)
    }

    func restore() async throws {
        let prev = nav.sequence
        let latest = try await api("/sequences/" + sid)
        guard num(latest,"revision") != num(prev,"revision") else {
            throw AppError(text: t("请先打开历史修订。", "Please open an older revision first."))
        }
        _ = try await api("/sequences/" + sid + "/restore","POST",["expected_revision":num(latest,"revision"),"revision":num(prev,"revision")])
        try await selectSequence(prev)
    }

    func job(_ path: String, _ input: Object) async throws -> Object {
        let submission = try await api(path,"POST",input)
        let id = str(submission,"job_id")
        currentJob = id
        jobProgress = max(0, min(100, num(submission, "progress_percent")))
        jobStage = str(submission, "stage")
        defer { currentJob = ""; jobProgress = 0; jobStage = "" }
        for _ in 0..<650 {
            let r = try await api("/jobs/" + id)
            let state = str(r,"state")
            let pct = num(r, "progress_percent")
            jobProgress = state == "succeeded" ? 100 : max(0, min(100, pct))
            jobStage = str(r, "stage")
            if state == "succeeded" { return r }
            if ["failed","cancelled","interrupted","timed_out"].contains(state) {
                let failure = r["error"] as? Object ?? [:]
                throw AppError(text: failure.isEmpty ? state : str(failure,"code") + t("：", ": ") + str(failure,"message"))
            }
            try await Task.sleep(nanoseconds: 200_000_000)
        }
        throw AppError(text: t("等待超时。作业编号：", "Timed out. Job ID: ") + id)
    }

    func designPrimers() async throws {
        guard !sid.isEmpty, let count = Int(design.candidateLimit) else {
            throw AppError(text: t("请打开序列，输入候选数量。", "Open a sequence and enter a valid candidate limit."))
        }
        var params: Object = [
            "profile": design.profile,
            "candidate_count": count,
            "require_exon_junction": design.requireExonJunction,
            "pick_internal_oligo": design.pickInternalProbe,
            "avoid_template_hairpins": design.avoidTemplateHairpins,
            "conditions": ["polymerase": design.polymerase],
        ]
        if let pmin = Int(design.productMin), let pmax = Int(design.productMax) {
            params["product_size_bp"] = ["min": pmin, "max": pmax]
        }
        if let tmin = Double(design.tmMin), let topt = Double(design.tmOpt), let tmax = Double(design.tmMax) {
            params["tm_celsius"] = ["min": tmin, "opt": topt, "max": tmax]
        }
        if let dtm = Double(design.maxDiffTm) { params["max_pair_tm_difference_c"] = dtm }
        let tf = design.tailForward.trimmingCharacters(in: .whitespacesAndNewlines)
        let trTail = design.tailReverse.trimmingCharacters(in: .whitespacesAndNewlines)
        if !tf.isEmpty { params["five_prime_tail_forward"] = tf }
        if !trTail.isEmpty { params["five_prime_tail_reverse"] = trTail }

        var input: Object = ["project_id":pid,
                             "template":["sequence_id":sid,"revision":num(nav.sequence,"revision")],
                             "parameters":params]
        if design.useTarget, let a = Int(ed.start), let b = Int(ed.end) {
            if a > b && str(nav.sequence, "topology") == "circular" {
                let n = num(nav.sequence, "length")
                input["target"] = ["segments":[["start":a,"end":n],["start":0,"end":b]],"strand":1]
            } else {
                input["target"] = ["segments":[["start":a,"end":b]],"strand":1]
            }
        }
        design.clearDesign()
        design.designRun = str(try await job("/primers/design",input),"run_id")
        if let runObj = try? await api("/runs/" + design.designRun),
           let resObj = runObj["result"] as? Object,
           let avoided = resObj["avoided_template_structures"] as? Object,
           let regs = avoided["regions"] as? [Object] {
            ed.templateStructureRegions = regs
        }
        design.candidates = items(try await api("/runs/" + design.designRun + "/candidates"))
        if let first = design.candidates.first { selectCandidate(first) }
        else {
            design.output = t("真实引擎未找到符合约束的候选。", "No primer candidates matched the requested constraints.")
            design.selectionOutput = design.output
        }
    }

    func selectCandidate(_ c: Object) {
        design.selection = c; design.reviews = [:]; design.reviewResults = [:]; design.activeReport = ""; design.output = pretty(c)
        design.selectionOutput = design.output
    }

    func chosen() throws -> Object {
        let id = str(design.selection,"id")
        guard !id.isEmpty else { throw AppError(text: t("请先选择一个候选。", "Please select a candidate first.")) }
        return ["project_id":pid,"design_run_id":design.designRun,"candidate_id":id]
    }

    func review(_ kind: String, _ endpoint: String) async throws {
        let selectionVersion = design.selectionVersion
        var body = try chosen()
        if kind == "specificity" {
            guard !design.refRelease.isEmpty else { throw AppError(text: t("请先建立参考面板。", "Please prepare or select a BLAST reference panel first.")) }
            body["reference_release_id"] = design.refRelease
        }
        let id = str(try await job(endpoint,body),"run_id")
        guard var obj = (try await api("/runs/" + id))["result"] as? Object else {
            throw AppError(text: t("检查结果格式无效。", "Invalid review result."))
        }
        var productTotal: Int?
        if kind != "thermo" {
            let page = try await api("/runs/" + id + "/products")
            obj["products"] = items(page)
            productTotal = page["total"] as? Int
        }
        guard design.selectionVersion == selectionVersion else { return }
        design.reviews[kind] = id
        design.reviewProductTotals[kind] = productTotal
        design.reviewResults[kind] = obj
        design.output = pretty(obj)
        design.selectionOutput = design.output
    }

    func prepareReference() async throws {
        let datasets = items(try await api("/references"))
        let builtin = datasets.first { str($0, "id") == "reviewed-transcripts-v1" }
        design.refRelease = builtin.map { str($0,"active_release_id") } ?? ""
        if design.refRelease.isEmpty { design.refRelease = str(try await job("/references/import",[:]),"reference_release_id") }
        design.refLabel = t("内置参考面板", "Built-in Panel")
    }

    func indexProjectReference() async throws {
        guard !pid.isEmpty else { throw AppError(text: t("请先选择项目。", "Please select a project first.")) }
        let dsID = "proj-" + String(pid.prefix(12))
        let res = try await job("/references/custom", [
            "dataset_id": dsID,
            "name": t("项目序列库：", "Project sequences: ") + str(nav.project, "name"),
            "project_id": pid,
        ])
        design.refRelease = str(res, "reference_release_id")
        design.refLabel = t("当前项目序列库", "Project Sequences")
    }

    func savePair() async throws -> String {
        var body = try chosen()
        body.removeValue(forKey:"project_id")
        return str(try await api("/projects/" + pid + "/primer-pairs","POST",body),"saved_pair_id")
    }

    func validation(_ batch: String, _ method: String, _ date: String, _ state: String, _ notes: String) async throws {
        let pair = try await savePair()
        _ = try await api("/projects/" + pid + "/validations","POST",
                          ["saved_pair_id":pair,"batch":batch,"method":method,"date":date,"status":state,"notes":notes])
    }

    func report(includeEvidence: Bool = false) async throws {
        let selectionVersion = design.selectionVersion
        let reviews = design.reviews
        let projectID = pid
        let id = try await savePair()
        guard pid == projectID else { return }
        var body: Object = ["saved_pair_id":id]
        if includeEvidence {
            let rows = items(try await api("/projects/" + pid + "/evidence-runs?saved_pair_id=" + id + "&limit=20"))
            body["evidence_run_ids"] = rows.map { str($0,"id") }
        }
        for (kind, key) in ["thermo":"thermo_run_id","pcr":"simulation_run_id","specificity":"specificity_run_id"] {
            if let chosen = reviews[kind] { body[key] = chosen }
        }
        guard pid == projectID else { return }
        let reportID = str(try await job("/projects/" + projectID + "/reports",body),"report_id")
        let reports = items(try await api("/projects/" + projectID + "/reports"))
        guard pid == projectID else { return }
        design.reports = reports
        guard design.selectionVersion == selectionVersion else { return }
        design.activeReport = reportID
        design.output = t("报告已保存：", "Report saved: ") + design.activeReport
    }

    @discardableResult
    func save(_ uri: String, suggested: String) async throws -> Bool {
        let data = try await raw("/api/v1" + uri)
        let panel = NSSavePanel(); panel.nameFieldStringValue = suggested
        guard panel.runModal() == .OK, let url = panel.url else { return false }
        try data.write(to: url, options: .atomic)
        return true
    }

    func saveArchivedFile(_ uri: String, suggested: String) async throws {
        guard let origin, let url = URL(string: "/api/v1" + uri, relativeTo: origin),
              url.host == "127.0.0.1", url.port == origin.port else {
            throw AppError(text: t("本地服务尚未就绪。", "Local service is not ready yet."))
        }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggested
        guard panel.runModal() == .OK, let target = panel.url else { return }
        var request = URLRequest(url: url)
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        let (download, response) = try await session.download(for: request)
        let fm = FileManager.default
        defer { try? fm.removeItem(at: download) }
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              let checksum = http.value(forHTTPHeaderField: "X-Content-SHA256") else {
            throw AppError(text: t("归档文件下载失败。", "The archived file could not be downloaded."))
        }
        let staging = target.deletingLastPathComponent().appendingPathComponent(".openmollab-" + UUID().uuidString)
        defer { try? fm.removeItem(at: staging) }
        try fm.copyItem(at: download, to: staging)
        let stream = try FileHandle(forReadingFrom: staging)
        defer { try? stream.close() }
        var digest = SHA256()
        while let block = try stream.read(upToCount: 1024 * 1024), !block.isEmpty { digest.update(data: block) }
        let actual = digest.finalize().map { String(format: "%02x", $0) }.joined()
        guard actual == checksum else {
            throw AppError(text: t("归档文件校验失败。", "The archived file failed its checksum."))
        }
        if fm.fileExists(atPath: target.path) { _ = try fm.replaceItemAt(target, withItemAt: staging) }
        else { try fm.moveItem(at: staging, to: target) }
    }

    func saveTextToDisk(_ text: String, suggested: String) throws {
        let panel = NSSavePanel(); panel.nameFieldStringValue = suggested
        if panel.runModal() == .OK, let url = panel.url { try Data(text.utf8).write(to: url, options: .atomic) }
    }

    func saveDataToDisk(_ data: Data, suggested: String) throws {
        let panel = NSSavePanel(); panel.nameFieldStringValue = suggested
        if panel.runModal() == .OK, let url = panel.url { try data.write(to: url, options: .atomic) }
    }

    func loadSequenceLineage() async throws {
        guard !sid.isEmpty else { throw AppError(text: t("请先打开序列。", "Please open a sequence first.")) }
        nav.sequenceLineage = try await api("/sequences/" + sid + "/lineage")
    }

    func archive(restore: Bool) async throws {
        guard let root = workspaceRoot,
              let python = appPython() else { return }
        var source = root
        if restore {
            let open = NSOpenPanel(); open.canChooseFiles = false; open.canChooseDirectories = true
            open.message = t("选择 OpenMolLab 备份目录", "Choose an OpenMolLab backup folder")
            guard open.runModal() == .OK, let folder = open.url else { return }
            source = folder
        }
        let save = NSSavePanel()
        save.nameFieldStringValue = restore ? t("OpenMolLab-恢复数据", "OpenMolLab-Restored") : t("OpenMolLab-备份", "OpenMolLab-Backup")
        save.message = t("请选择一个尚不存在的目标。不会覆盖当前项目。", "Choose a new destination path. Current projects will not be overwritten.")
        guard save.runModal() == .OK, let target = save.url else { return }
        let args = ["-I","-B","-m","openmollab.cli","--data-dir",restore ? target.path : source.path,
                    restore ? "restore" : "backup",restore ? source.path : target.path]
        let failFallback = t("备份或恢复失败。", "Backup or restore failed.")
        let result = try await Task.detached { () throws -> String in
            let process = Process()
            process.executableURL = URL(fileURLWithPath:python)
            process.arguments = args
            let pipe=Pipe(); process.standardOutput=pipe; process.standardError=pipe; process.standardInput=FileHandle.nullDevice
            try process.run()
            let text=String(decoding:pipe.fileHandleForReading.readDataToEndOfFile(),as:UTF8.self)
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw AppError(text:text.isEmpty ? failFallback : text) }
            return text
        }.value
        design.output = (restore
                         ? t("已恢复到新目录，不替换当前数据。\n", "Restored to new directory without replacing current data.\n")
                         : t("备份完成。\n", "Backup complete.\n")) + result
    }

    func restoreHotBackup(from sourcePath: String) async throws {
        guard let python = appPython() else { return }
        let save = NSSavePanel()
        save.nameFieldStringValue = t("OpenMolLab-热备恢复", "OpenMolLab-HotBackup-Restored")
        save.message = t("请选择一个尚不存在的目标目录。不会覆盖当前活跃工作区。", "Choose a brand-new destination directory. Current active workspace will not be overwritten.")
        guard save.runModal() == .OK, let target = save.url else { return }
        let args = ["-I", "-B", "-m", "openmollab.cli", "--data-dir", target.path, "restore", sourcePath]
        let failFallback = t("从热备恢复失败。", "Restore from hot backup failed.")
        let result = try await Task.detached { () throws -> String in
            let process = Process()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = args
            let pipe = Pipe(); process.standardOutput = pipe; process.standardError = pipe; process.standardInput = FileHandle.nullDevice
            try process.run()
            let text = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw AppError(text: text.isEmpty ? failFallback : text) }
            return text
        }.value
        design.output = t("已从本地热备恢复到新目录，不替换当前数据。\n", "Restored hot backup to a new directory without modifying current data.\n") + result
    }

    func curve(_ input: String) async throws {
        guard let json = try JSONSerialization.jsonObject(with:Data(input.utf8)) as? Object else {
            throw AppError(text: t("请提供有效 JSON。", "Please provide valid JSON."))
        }
        design.output = pretty(try await api("/quality/qpcr/standard-curve","POST",json))
    }

    func refreshWorkspace() async throws {
        let currentPid = pid
        let currentSid = sid
        let currentRev = num(nav.sequence, "revision")
        nav.projects = items(try await api("/projects"))
        nav.catalog = items(try await api("/references/catalog"))
        nav.presetVectors = items(try await api("/catalog/vectors"))
        if !currentPid.isEmpty, let matchedProj = nav.projects.first(where: { str($0, "id") == currentPid }) {
            nav.project = matchedProj
            try await loadEvidence()
            nav.sequences = items(try await api("/projects/" + currentPid + "/sequences"))
            design.reports = items(try await api("/projects/" + currentPid + "/reports"))
            if !currentSid.isEmpty, let matchedSeq = nav.sequences.first(where: { str($0, "id") == currentSid }) {
                try await selectSequence(matchedSeq, rev: currentRev > 0 ? currentRev : nil)
            }
        }
    }

    @discardableResult
    func dismissActiveSheet() -> Bool {
        var dismissed = false
        func clear(_ flag: inout Bool) {
            if flag { flag = false; dismissed = true }
        }
        clear(&nav.showShortcuts)
        clear(&nav.showEnvironmentSettings)
        clear(&nav.showNewProject)
        clear(&nav.showPaste)
        clear(&nav.showEdit)
        clear(&nav.showFeatureEditor)
        clear(&nav.showLineage)
        clear(&nav.showDiff)
        clear(&nav.showGlobalSearch)
        clear(&nav.showProposalReview)
        clear(&nav.showUniversalPrimers)
        clear(&nav.showHotBackups)
        clear(&nav.showPipelines)
        clear(&nav.showExperimentPlans)
        clear(&nav.showPaperAssistant)
        clear(&nav.showToolCatalog)
        clear(&viewerState.showExpandedMap)
        clear(&meas.showMeasurements)
        clear(&meas.showWholePlasmid)
        clear(&meas.showMeasurementsWholePlasmid)
        clear(&design.showCurve)
        clear(&design.showValidation)
        clear(&showReferenceLibrary)
        clear(&showPluginWorkbench)
        clear(&showDesignStudio)
        clear(&showExcelWizard)
        clear(&showRDMLWizard)
        return dismissed
    }

    var hasBlockingSheetOpen: Bool {
        nav.showShortcuts || nav.showEnvironmentSettings || nav.showNewProject || nav.showPaste
            || nav.showEdit || nav.showFeatureEditor || nav.showLineage || nav.showDiff
            || nav.showGlobalSearch || nav.showProposalReview || nav.showUniversalPrimers
            || nav.showHotBackups || nav.showPipelines || nav.showExperimentPlans || nav.showPaperAssistant || nav.showToolCatalog
            || meas.showMeasurements || meas.showWholePlasmid || meas.showMeasurementsWholePlasmid || design.showCurve || design.showValidation
            || showReferenceLibrary || showPluginWorkbench || showDesignStudio || showExcelWizard || showRDMLWizard
    }

    func presentSheet(_ open: @escaping @MainActor () -> Void) {
        if dismissActiveSheet() {
            DispatchQueue.main.async { open() }
        } else {
            open()
        }
    }
}
