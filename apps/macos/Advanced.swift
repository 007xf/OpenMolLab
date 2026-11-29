import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

func advancedInput(_ url: URL, limit: Int) throws -> Data {
    let metadata = try url.resourceValues(forKeys: [.fileSizeKey,.isRegularFileKey])
    guard metadata.isRegularFile == true, let size = metadata.fileSize,
          size > 0, size <= limit else {
        throw AppError(text: trAny("请选择符合大小限制的普通文件。", "Please select a regular file within the size limit."))
    }
    let file = try FileHandle(forReadingFrom:url)
    defer { try? file.close() }
    var data = Data()
    while data.count <= limit {
        guard let chunk = try file.read(upToCount:min(262144,limit + 1 - data.count)), !chunk.isEmpty else { break }
        data.append(chunk)
    }
    guard !data.isEmpty, data.count <= limit else {
        throw AppError(text: trAny("文件为空或超过大小限制。", "File is empty or exceeds the size limit."))
    }
    return data
}

@MainActor extension Client {
    func advancedChoose(_ message: String, types: [UTType] = []) -> URL? {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.message = message
        if !types.isEmpty { panel.allowedContentTypes = types }
        return panel.runModal() == .OK ? panel.url : nil
    }

    func labRequest(_ data: Data, confirm digest: String? = nil) async throws -> Object {
        guard !pid.isEmpty else { throw AppError(text: t("请先选择项目。", "Please select a project first.")) }
        let path = "/api/v1/projects/" + pid + "/lab-import/" + (digest == nil ? "preview" : "commit")
        let headers = digest.map { ["X-OpenMolLab-Lab-Import-SHA256": $0] } ?? [:]
        return try measurementJSON(await raw(path,method:"POST",payload:data,contentType:"application/zip",headers:headers))
    }

    func importLaboratoryBatch() async throws {
        guard let url = advancedChoose(t("选择本地 ZIP。仅导入已经实测的文件，不上传。", "Choose a local ZIP of measured lab files. Nothing is uploaded."),types:[.zip]) else { return }
        let data = try advancedInput(url,limit:6 * 1024 * 1024)
        let p = try await labRequest(data)
        let files = p["files"] as? [Object] ?? []
        let names = files.map { str($0,"filename") + " (" + str($0,"kind") + ")" }.joined(separator:"\n")
        let alert = NSAlert()
        alert.messageText = t("归档 \(num(p,"count")) 条实测记录？", "Archive \(num(p,"count")) measured records?")
        alert.informativeText = names + t("\n\n导入到当前项目，不改写原文件。", "\n\nImports into the current project without modifying source files.")
        alert.addButton(withTitle: t("取消", "Cancel"))
        alert.addButton(withTitle: t("确认归档", "Confirm Archive"))
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        let digest = str(p,"sha256")
        guard !digest.isEmpty else { throw AppError(text: t("未收到可确认的预览摘要。", "Preview response missing confirmation digest.")) }
        let result = try await labRequest(data,confirm:digest)
        try await loadEvidence()
        design.output = t("已归档 \(num(result,"count")) 条实测记录。", "Archived \(num(result,"count")) measured records.")
        meas.showMeasurements = true
    }

    func libraryCall(_ suffix: String = "", _ method: String = "GET", _ body: Object? = nil) async throws -> Object {
        guard !pid.isEmpty else { throw AppError(text: t("请先选择项目。", "Please select a project first.")) }
        return try await api("/projects/" + pid + "/reference-library" + suffix,method,body)
    }
}

@MainActor final class ReferenceLibraryState: ObservableObject {
    @Published var collections: [Object] = []
    @Published var versions: [Object] = []
    @Published var records: [Object] = []
    @Published var activeKey = ""
    @Published var activeVersion = 0
    @Published var query = ""
    @Published var recordQuery = ""
    @Published var draftKey = ""
    @Published var draftTitle = ""
    @Published var fileFormat = "fasta"
    @Published var detail: Object = [:]
    @Published var recordOffset = 0
    @Published var recordTotal = 0

    func reset() {
        collections = []; versions = []; records = []; detail = [:]
        activeKey = ""; activeVersion = 0; query = ""; recordQuery = ""
        draftKey = ""; draftTitle = ""; fileFormat = "fasta"
        recordOffset = 0; recordTotal = 0
    }
}

@MainActor struct ReferenceLibraryView: View {
    @ObservedObject var c: Client
    @ObservedObject var state: ReferenceLibraryState
    private let pageSize = 40

    private func queryPath(_ path: String, _ args: [URLQueryItem]) -> String {
        var components = URLComponents()
        components.path = path
        components.queryItems = args
        return components.string ?? path
    }

    private func containsValidKey(_ value: String) -> Bool {
        value.range(of:#"^[a-z0-9][a-z0-9_-]{0,63}$"#,options:.regularExpression) != nil
    }

    private func refresh() async throws {
        state.collections = items(try await c.libraryCall(queryPath("",[.init(name:"q",value:state.query),.init(name:"limit",value:"100")])))
    }

    private func showCollection(_ row: Object) async throws {
        let key = str(row,"key")
        guard containsValidKey(key) else { throw AppError(text: c.t("参考库标识无效。", "Invalid reference library key.")) }
        let v = items(try await c.libraryCall("/" + key + "/versions"))
        state.activeKey = key
        state.versions = v
        state.draftKey = key
        state.draftTitle = str(row,"title")
        state.activeVersion = 0
        state.records = []; state.detail = [:]
        let latest = num(row,"latest_version")
        if latest != 0 { try await showVersion(latest) }
    }

    private func showVersion(_ version: Int, offset: Int = 0) async throws {
        guard containsValidKey(state.activeKey), version > 0 else { return }
        let suffix = "/" + state.activeKey + "/versions/" + String(version) + "/records"
        let page = try await c.libraryCall(queryPath(suffix,[
            .init(name:"q",value:state.recordQuery),.init(name:"limit",value:String(pageSize)),.init(name:"offset",value:String(offset))
        ]))
        state.records = items(page)
        state.recordTotal = num(page,"total")
        state.recordOffset = offset
        state.activeVersion = version
        state.detail = [:]
    }

    private func saveNewVersion() async throws {
        let key = state.draftKey.trimmingCharacters(in:.whitespaces)
        let title = state.draftTitle.trimmingCharacters(in:.whitespaces)
        guard containsValidKey(key), !title.isEmpty else {
            throw AppError(text: c.t("标识以小写字母或数字开头，只含字母、数字、连字符或下划线。请填写标题。",
                                     "Key must start with a lowercase letter/digit and contain only a-z, 0-9, -, or _. Title is required."))
        }
        let exact = items(try await c.libraryCall(queryPath("",[.init(name:"q",value:key),.init(name:"limit",value:"100")])))
            .first { str($0,"key") == key }
        let expected = num(exact ?? [:],"latest_version")
        guard let url = c.advancedChoose(c.t("选择要归档的本地 FASTA 或 GenBank 文件。", "Choose a local FASTA or GenBank file to archive.")) else { return }
        let bytes = try advancedInput(url,limit:2_000_000)
        guard let text = String(data:bytes,encoding:.utf8) else { throw AppError(text: c.t("参考文件必须以 UTF-8 编码。", "Reference file must be UTF-8 encoded.")) }
        let a = NSAlert()
        a.messageText = expected == 0
            ? c.t("创建参考库 \(key)？", "Create reference library \(key)?")
            : c.t("写入参考库 \(key) 的新版本？", "Write a new version to reference library \(key)?")
        a.informativeText = c.t("保留旧版本；归档后可检索元数据，也可一键建为本地 BLAST+ 特异性索引。",
                                "Previous versions are preserved. Search metadata or build a local BLAST+ specificity index in one click.")
        a.addButton(withTitle: c.t("取消", "Cancel"))
        a.addButton(withTitle: c.t("归档", "Archive"))
        guard a.runModal() == .alertSecondButtonReturn else { return }
        _ = try await c.libraryCall("","POST",["key":key,"title":title,"format":state.fileFormat,"text":text,"expected_version":expected])
        state.query = ""
        try await refresh()
        if let row = state.collections.first(where:{str($0,"key") == key}) { try await showCollection(row) }
    }

    var body: some View {
        VStack(alignment:.leading,spacing:10) {
            HStack {
                Text(c.t("本地参考库", "Local Reference Library")).font(.title2.bold())
                Spacer()
                Button(c.t("关闭", "Close")) { c.showReferenceLibrary = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t("按项目归档 FASTA / GenBank，版本不可原地覆盖。支持一键构建本地 BLAST+ 参考索引。",
                     "Archives FASTA/GenBank per project with immutable versions and one-click local BLAST+ indexing.")).foregroundStyle(.secondary)
            HStack {
                TextField(c.t("检索标题、物种或记录号", "Search title, organism, or accession"),text:$state.query)
                Button(c.t("查找", "Search")) { c.work(c.t("检索参考库", "Search library")) { try await refresh() } }
            }
            HStack(alignment:.top,spacing:12) {
                ScrollView {
                    LazyVStack(alignment:.leading) {
                        ForEach(Array(state.collections.enumerated()),id:\.offset) { _, row in
                            Button(str(row,"title") + " · v" + String(num(row,"latest_version"))) {
                                c.work(c.t("读取参考库", "Load library")) { try await showCollection(row) }
                            }
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading)
                }.frame(width:195)
                Divider()
                VStack(alignment:.leading) {
                    Menu(state.activeVersion > 0 ? c.t("当前版本 v", "Version v") + String(state.activeVersion) : c.t("选择版本", "Select Version")) {
                        ForEach(Array(state.versions.enumerated()),id:\.offset) { _, v in
                            let version = num(v,"version")
                            Button("v" + String(version) + " · " + str(v,"created_at")) {
                                c.work(c.t("查看参考版本", "Load version")) { try await showVersion(version) }
                            }
                        }
                    }.disabled(state.versions.isEmpty)
                    HStack {
                        TextField(c.t("在当前版本内检索", "Filter records in this version"),text:$state.recordQuery)
                        Button(c.t("筛选", "Filter")) { c.work(c.t("筛选参考记录", "Filter records")) { try await showVersion(state.activeVersion) } }.disabled(state.activeVersion == 0)
                        Button(c.t("建为 BLAST 索引", "Build BLAST Index")) {
                            c.work(c.t("建立参考库 BLAST 索引", "Build BLAST index")) {
                                let dsID = "lib-" + state.activeKey
                                let job = try await c.job("/references/custom", [
                                    "dataset_id": dsID,
                                    "name": c.t("参考库：", "Library: ") + state.activeKey + " v\(state.activeVersion)",
                                    "project_id": c.pid,
                                    "library_key": state.activeKey,
                                    "library_version": state.activeVersion,
                                ])
                                c.design.refRelease = str(job, "reference_release_id")
                                c.design.refLabel = dsID
                            }
                        }.disabled(state.activeVersion == 0 || c.busy)
                    }
                    ScrollView {
                        LazyVStack(alignment:.leading) {
                            ForEach(Array(state.records.enumerated()),id:\.offset) { _, row in
                                let n = num(row,"record_number")
                                Button(str(row,"record_id") + "  ·  " + str(row,"description")) {
                                    c.work(c.t("读取注释", "Load annotations")) {
                                        state.detail = try await c.libraryCall("/" + state.activeKey + "/versions/" + String(state.activeVersion) + "/records/" + String(n))
                                    }
                                }
                            }
                        }.frame(maxWidth:.infinity,alignment:.leading)
                    }.frame(minHeight:110,maxHeight:155)
                    HStack {
                        Button(c.t("上一页", "Prev")) { c.work(c.t("读取参考记录", "Load records")) { try await showVersion(state.activeVersion,offset: max(0,state.recordOffset-pageSize)) } }.disabled(state.recordOffset == 0)
                        Text(c.t("共 \(state.recordTotal) 条 · 偏移 \(state.recordOffset)", "Total \(state.recordTotal) · Offset \(state.recordOffset)")).font(.callout)
                        Button(c.t("下一页", "Next")) { c.work(c.t("读取参考记录", "Load records")) { try await showVersion(state.activeVersion,offset:state.recordOffset+pageSize) } }.disabled(state.recordOffset+pageSize >= state.recordTotal)
                    }
                    ScrollView {
                        VStack(alignment: .leading, spacing: 6) {
                            if state.detail.isEmpty {
                                ReadableEmptyState(
                                    icon: "doc.text.magnifyingglass",
                                    title: c.t("点击上方参考记录查看详情", "Select a Record Above"),
                                    message: c.t("选中任意一条参考记录后，将在此展示序列长度、物种注释与特征清单。", "Click any record above to inspect sequence length, metadata, and annotations."),
                                    minHeight: 90
                                )
                            } else {
                                HStack(spacing: 8) {
                                    Text(str(state.detail, "record_id")).font(.callout.bold())
                                    Text("\(num(state.detail, "length")) bp").font(.callout.bold())
                                        .padding(.horizontal, 6).padding(.vertical, 2)
                                        .background(Color.blue.opacity(0.14), in: Capsule())
                                    Text(c.t("注释 \(num(state.detail, "annotation_count")) 条", "\(num(state.detail, "annotation_count")) annotations"))
                                        .font(.callout).foregroundStyle(.secondary)
                                    Spacer()
                                }
                                if !str(state.detail, "description").isEmpty {
                                    Text(str(state.detail, "description")).font(.callout).foregroundStyle(.secondary)
                                }
                                let anns = state.detail["annotations"] as? [Object] ?? []
                                ForEach(Array(anns.prefix(15).enumerated()), id: \.offset) { _, a in
                                    HStack(spacing: 6) {
                                        Text(str(a, "type")).font(.subheadline.bold()).foregroundStyle(.indigo)
                                        Text(str(a, "label").isEmpty ? str(a, "name") : str(a, "label")).font(.callout).lineLimit(1)
                                        Spacer()
                                        Text("[\(num(a, "start"))–\(num(a, "end")))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary)
                                    }
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(6)
                    }
                    .frame(height: 150)
                    .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))
                    if !state.detail.isEmpty {
                        RawJSONDisclosure(c: c, rawText: pretty(state.detail))
                    }
                }
            }
            Divider()
            HStack {
                TextField(c.t("库标识", "Key"),text:$state.draftKey).frame(width:110)
                TextField(c.t("库标题", "Title"),text:$state.draftTitle)
                Picker(c.t("格式", "Format"),selection:$state.fileFormat) { Text("FASTA").tag("fasta"); Text("GenBank").tag("genbank") }.frame(width:156)
                Button(c.t("从文件归档新版本…", "Archive New Version…")) { c.work(c.t("归档参考库", "Archive library")) { try await saveNewVersion() } }
            }
            Text(c.status).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
        }.padding(14).frame(minWidth: 700, idealWidth: 800, minHeight: 480, idealHeight: 540, alignment: .topLeading).clipped()
        .onAppear { c.work(c.t("读取参考库", "Load reference library")) { try await refresh() } }
    }
}

@MainActor extension Desktop {
    func runAdvancedSmoke(_ fixtureDir: String) async throws {
        let folder = URL(fileURLWithPath:fixtureDir,isDirectory:true)
        func fixture(_ name: String) throws -> Data {
            try advancedInput(folder.appendingPathComponent(name),limit:2_000_000)
        }
        let archived = try fixture("M77789.2.gb")
        let publicGenBank = try String(data:archived,encoding:.utf8).unwrapForAdvancedSmoke()
        try await client.newProject("Native isolated advanced smoke")
        let v1 = try await client.libraryCall("","POST",["key":"public-records","title":"Public records","format":"genbank",
                                                        "text":publicGenBank,"expected_version":0])
        let v2 = try await client.libraryCall("","POST",["key":"public-records","title":"Public records","format":"fasta",
                                                        "text":">synthetic_safe_record\nACGTACGT\n","expected_version":1])
        let old = try await client.libraryCall("/public-records/versions/1/records/1")
        let list = try await client.libraryCall("/public-records/versions")
        guard num(v1,"version") == 1, num(v2,"version") == 2, num(list,"total") == 2,
              num(old,"length") == 2686, num(old,"annotation_count") == 8, old["sequence"] == nil else {
            throw AppError(text:"Native reference library version or annotation mismatch.")
        }
        let labZIP = try fixture("measurements.zip")
        let labPre = try await client.labRequest(labZIP)
        let lab = try await client.labRequest(labZIP,confirm:str(labPre,"sha256"))
        guard num(lab,"count") == 2, let runs = lab["runs"] as? [Object], runs.count == 2 else {
            throw AppError(text:"Native laboratory batch did not archive both measured files.")
        }
        for run in runs {
            let ext = str(run,"kind") == "sanger" ? "trace.ab1" : "qpcr.json"
            let inputURL = str(run["artifacts"] as? Object ?? [:],"input")
            let actual = try await client.raw(inputURL)
            guard actual == (try fixture(ext)) else { throw AppError(text:"Native batch input byte mismatch.") }
        }
        let manifest: Object = ["schema":"openmollab.table-plugin/v1","name":"Native QC example",
                                "steps":[["op":"summarize","column":"cq","group_by":"sample"]]]
        let table: Object = ["columns":["sample","cq"],"rows":[["A",19],["A",21],["B",25]]]
        let preview = try await client.api("/safe-plugins/preview","POST",["manifest":manifest,"table":table])
        let result = try await client.api("/safe-plugins/run","POST",["manifest":manifest,"table":table,
                                                                     "confirmation_sha256":str(preview,"confirmation_sha256")])
        guard num(result,"output_rows") == 2, let rows = result["rows"] as? [[Any]],
              let first = rows.first, first.count > 3, first[3] as? Double == 20 else {
            throw AppError(text:"Native isolated plugin result mismatch.")
        }
        let shared = try await client.runConversionCLI(["call","GET","/projects/" + client.pid])
        guard str(shared,"id") == client.pid else { throw AppError(text:"Native and CLI workspace did not match.") }
        let brief = try await client.runConversionCLI(["conversion-brief",folder.appendingPathComponent("qpcr.json").path])
        guard str(brief,"prompt").contains("SHA-256"), str(brief,"prompt").contains("workflow") else {
            throw AppError(text:"Native conversion prompt handoff missing.")
        }
        print("Native Mac · reference versions and annotations, mixed lab ZIP exact source bytes, isolated QC worker, same CLI workspace: PASS")
    }
}

private extension Optional where Wrapped == String {
    func unwrapForAdvancedSmoke() throws -> String {
        guard let self else { throw AppError(text:"Missing UTF-8 smoke fixture.") }
        return self
    }
}
