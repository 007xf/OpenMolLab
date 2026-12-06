import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

@MainActor final class InstrumentWizardState: ObservableObject {
    @Published var sourceURL: URL?
    @Published var sourceData = Data()
    @Published var sheets: [String] = []
    @Published var selectedSheet = ""
    @Published var headerRow = 1
    @Published var headers: [String] = []
    @Published var columns: [Object] = []
    @Published var rows: [Object] = []
    @Published var sampleHints: [String] = []
    @Published var assayHints: [String] = []

    @Published var wellCol = ""
    @Published var sampleCol = ""
    @Published var assayCol = ""
    @Published var cqCol = ""
    @Published var kindCol = ""
    @Published var referenceAssay = ""
    @Published var calibratorSample = ""
    @Published var blankCqUndetermined = false

    @Published var rdmlVersion = ""
    @Published var rdmlExperiments: [Object] = []
    @Published var selectedExp = ""
    @Published var selectedRun = ""
    @Published var rdmlReferenceAssay = ""
    @Published var rdmlCalibratorSample = ""

    func reset() {
        sourceURL = nil; sourceData = Data(); sheets = []; selectedSheet = ""; headerRow = 1
        headers = []; columns = []; rows = []; sampleHints = []; assayHints = []
        wellCol = ""; sampleCol = ""; assayCol = ""; cqCol = ""; kindCol = ""
        referenceAssay = ""; calibratorSample = ""; blankCqUndetermined = false
        rdmlVersion = ""; rdmlExperiments = []; selectedExp = ""; selectedRun = ""
        rdmlReferenceAssay = ""; rdmlCalibratorSample = ""
    }
}

@MainActor extension Client {
    func multipartUpload(_ path: String, fileData: Data, filename: String, fields: [String: String] = [:]) async throws -> Object {
        let boundary = "openmollab-" + UUID().uuidString
        var payload = Data()
        for (name, value) in fields.sorted(by: { $0.key < $1.key }) {
            payload.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(value)\r\n".utf8))
        }
        payload.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(filename)\"\r\nContent-Type: application/octet-stream\r\n\r\n".utf8))
        payload.append(fileData)
        payload.append(Data("\r\n--\(boundary)--\r\n".utf8))
        return try measurementJSON(await raw("/api/v1" + path, method: "POST", payload: payload, contentType: "multipart/form-data; boundary=" + boundary))
    }

    func runConversionCLI(_ argv: [String]) async throws -> Object {
        guard let python = appPython(), let workspaceRoot else {
            throw AppError(text: t("本地 CLI 尚未就绪。", "Local CLI is not ready."))
        }
        let failFallback = t("本地转换失败。", "Local conversion failed.")
        let data = try await Task.detached { () throws -> Data in
            let process = Process()
            let out = Pipe()
            let err = Pipe()
            process.executableURL = URL(fileURLWithPath: python)
            process.arguments = ["-I", "-B", "-m", "openmollab.cli", "--data-dir", workspaceRoot.path] + argv
            process.standardInput = FileHandle.nullDevice
            process.standardOutput = out
            process.standardError = err
            try process.run()
            let stderrTask = Task.detached { err.fileHandleForReading.readDataToEndOfFile() }
            let bytes = out.fileHandleForReading.readDataToEndOfFile()
            let errors = await stderrTask.value
            process.waitUntilExit()
            guard process.terminationStatus == 0 else {
                let message = String(decoding: errors.prefix(500), as: UTF8.self)
                throw AppError(text: message.isEmpty ? failFallback : message)
            }
            return bytes
        }.value
        return try measurementJSON(data)
    }

    func conversionFallback(_ source: URL) async throws {
        let response = try await runConversionCLI(["conversion-brief", source.path])
        let prompt = str(response, "prompt")
        let alert = NSAlert()
        alert.messageText = t("无法直接导入此格式", "Cannot Import This Format Directly")
        alert.informativeText = t(
            "如果这是已有的 qPCR 测量，复制转换提示词给你选的 AI。OpenMolLab 不会把原文件发送出去。转换后必须和原件核对，再由 CLI 校验并归档。",
            "If this is a measured qPCR file, copy the conversion prompt for your AI assistant. OpenMolLab never uploads source files. Verify the converted JSON against the original before archiving via CLI."
        )
        alert.addButton(withTitle: t("关闭", "Close"))
        alert.addButton(withTitle: t("复制转换提示词", "Copy Conversion Prompt"))
        if alert.runModal() == .alertSecondButtonReturn {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(prompt, forType: .string)
        }
    }

    func loadExcelPreview(sheet: String? = nil, headerRow: Int? = nil) async throws {
        var fields: [String: String] = ["max_rows": "15"]
        if let sheet, !sheet.isEmpty { fields["sheet"] = sheet }
        if let headerRow, headerRow >= 1 { fields["header_row"] = String(headerRow) }
        let name = wizardState.sourceURL?.lastPathComponent ?? "plate.xlsx"
        let prev = try await multipartUpload("/conversions/excel-preview", fileData: wizardState.sourceData, filename: name, fields: fields)
        wizardState.sheets = prev["sheets"] as? [String] ?? []
        wizardState.selectedSheet = str(prev, "selected_sheet")
        wizardState.headerRow = max(1, num(prev, "header_row"))
        wizardState.headers = prev["headers"] as? [String] ?? []
        wizardState.columns = prev["columns"] as? [Object] ?? []
        wizardState.rows = prev["rows"] as? [Object] ?? []
        wizardState.sampleHints = prev["sample_values_preview"] as? [String] ?? []
        wizardState.assayHints = prev["assay_values_preview"] as? [String] ?? []
        let hints = prev["mapping_hints"] as? Object ?? [:]
        wizardState.wellCol = str(hints, "well_id").isEmpty ? (wizardState.headers.first ?? "") : str(hints, "well_id")
        wizardState.sampleCol = str(hints, "sample_id")
        wizardState.assayCol = str(hints, "assay")
        wizardState.cqCol = str(hints, "cq")
        wizardState.kindCol = str(hints, "kind")
        if wizardState.referenceAssay.isEmpty, let firstAssay = wizardState.assayHints.first { wizardState.referenceAssay = firstAssay }
        if wizardState.calibratorSample.isEmpty, let firstSample = wizardState.sampleHints.first { wizardState.calibratorSample = firstSample }
    }

    func commitExcelWizard() async throws {
        guard let source = wizardState.sourceURL else { return }
        var cols: Object = [
            "well_id": wizardState.wellCol,
            "sample_id": wizardState.sampleCol,
            "assay": wizardState.assayCol,
            "cq": wizardState.cqCol,
        ]
        if !wizardState.kindCol.isEmpty { cols["kind"] = wizardState.kindCol }
        let mapping: Object = [
            "sheet": wizardState.selectedSheet,
            "header_row": wizardState.headerRow,
            "columns": cols,
            "settings": [
                "reference_assay": wizardState.referenceAssay.trimmingCharacters(in: .whitespaces),
                "calibrator_sample_id": wizardState.calibratorSample.trimmingCharacters(in: .whitespaces),
            ],
            "blank_cq_is_undetermined": wizardState.blankCqUndetermined,
        ]
        let mappingData = try JSONSerialization.data(withJSONObject: mapping)
        let mappingStr = String(decoding: mappingData, as: UTF8.self)
        let result = try await multipartUpload(
            "/conversions/excel-convert",
            fileData: wizardState.sourceData,
            filename: source.lastPathComponent,
            fields: ["mapping_json": mappingStr]
        )
        showExcelWizard = false
        try await approveConvertedMeasurement(source, result)
    }

    func commitRDMLWizard() async throws {
        guard let source = wizardState.sourceURL else { return }
        let result = try await multipartUpload(
            "/conversions/rdml-convert",
            fileData: wizardState.sourceData,
            filename: source.lastPathComponent,
            fields: [
                "experiment": wizardState.selectedExp,
                "run": wizardState.selectedRun,
                "reference_assay": wizardState.rdmlReferenceAssay,
                "calibrator_sample_id": wizardState.rdmlCalibratorSample,
            ]
        )
        showRDMLWizard = false
        try await approveConvertedMeasurement(source, result)
    }

    func chooseInstrumentImport() async throws {
        guard !pid.isEmpty,
              let source = advancedChoose(t("选择已测数据：.xlsx、.rdml 或未知格式。", "Choose measured instrument data: .xlsx, .rdml, or another format.")) else { return }
        switch source.pathExtension.lowercased() {
        case "xlsx":
            let data = try advancedInput(source, limit: 8 * 1024 * 1024)
            wizardState.reset()
            wizardState.sourceURL = source
            wizardState.sourceData = data
            try await loadExcelPreview()
            showExcelWizard = true
        case "rdml", "rdm":
            let data = try advancedInput(source, limit: 8 * 1024 * 1024)
            wizardState.reset()
            wizardState.sourceURL = source
            wizardState.sourceData = data
            let prev = try await multipartUpload("/conversions/rdml-preview", fileData: data, filename: source.lastPathComponent)
            wizardState.rdmlVersion = str(prev, "version")
            let exps = prev["experiments"] as? [Object] ?? []
            wizardState.rdmlExperiments = exps
            if let firstExp = exps.first {
                wizardState.selectedExp = str(firstExp, "id")
                if let firstRun = (firstExp["runs"] as? [Object])?.first {
                    wizardState.selectedRun = str(firstRun, "id")
                    wizardState.rdmlReferenceAssay = (firstRun["assays"] as? [String])?.first ?? ""
                    wizardState.rdmlCalibratorSample = (firstRun["samples"] as? [String])?.first ?? ""
                }
            }
            showRDMLWizard = true
        default:
            try await conversionFallback(source)
        }
    }

    private func approveConvertedMeasurement(_ source: URL, _ result: Object) async throws {
        guard let m = result["measurement"] as? Object else {
            throw AppError(text: t("转换器没有返回可归档的测量数据。", "Converter did not return an archivable measurement."))
        }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("openmollab-conversion-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        defer { try? FileManager.default.removeItem(at: folder) }
        let file = folder.appendingPathComponent("converted.json")
        let owner = pid
        try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]).write(to: file, options: .atomic)
        let info = try await runConversionCLI(["conversion-preview", owner, source.path, file.path])
        let alert = NSAlert()
        alert.messageText = t("归档 \(num(info, "well_count")) 条转换后的测量？", "Archive \(num(info, "well_count")) converted wells?")
        alert.informativeText = t(
            "参考测定：\(str(m, "reference_assay")) · 校准样本：\(str(m, "calibrator_sample_id"))\n确认摘要：\(str(info, "confirmation_sha256"))\n请先核对原件。归档保留转换数据和来源摘要，原文件仍留在当前路径。",
            "Reference assay: \(str(m, "reference_assay")) · Calibrator: \(str(m, "calibrator_sample_id"))\nConfirmation SHA-256: \(str(info, "confirmation_sha256"))\nVerify against the original file first. The source file remains untouched."
        )
        alert.addButton(withTitle: t("取消", "Cancel"))
        alert.addButton(withTitle: t("确认归档", "Confirm Archive"))
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        _ = try await runConversionCLI(["conversion-import", owner, source.path, file.path, "--confirm", str(info, "confirmation_sha256")])
        try await loadEvidence()
        meas.showMeasurements = true
    }

    func reviewAgentWorkflow() async throws {
        guard let file = advancedChoose(t("选择代理输出的 result.json。只在本机打开。", "Choose the agent workflow result.json file (opened locally)."), types: [.json]) else { return }
        let result = try measurementJSON(advancedInput(file, limit: 24 * 1024 * 1024))
        guard str(result, "schema") == "openmollab.terminal-workflow/v1" else {
            throw AppError(text: t("这不是 OpenMolLab 的 AI 验收结果。", "This file is not an OpenMolLab AI workflow result."))
        }
        let status = str(result, "status")
        let alert = NSAlert()
        alert.messageText = status == "completed"
            ? t("查看 AI 流程的验收结果", "Review AI Workflow Result")
            : t("该流程还未完成", "Workflow Incomplete")
        let runs = result["measurements"] as? [Object] ?? []
        let count = runs.count
        let notes = status == "completed"
            ? t("\(count) 条归档 · 来源 SHA-256：\(str(result, "source_sha256"))", "\(count) archives · Source SHA-256: \(str(result, "source_sha256"))")
            : str(result, "next")
        let caution = str(result, "conversion") == "agent_converted_unverified_against_original"
            ? t("\nAI 转换的数据通过了格式校验，但未独立核对原件。", "\nAI-converted data passed schema validation but was not independently verified against the original file.") : ""
        alert.informativeText = notes + caution + t("\n测量分析不等于实验结论。", "\nMeasurement QC does not imply experimental proof.")
        nav.projects = items(try await api("/projects?limit=250"))
        let match = nav.projects.first { str($0, "id") == str(result, "project_id") }
        alert.addButton(withTitle: t("关闭", "Close"))
        if match != nil { alert.addButton(withTitle: t("打开归档项目", "Open Project")) }
        guard alert.runModal() == .alertSecondButtonReturn, let match else { return }
        try await selectProject(match)
        meas.showMeasurements = true
    }
}

@MainActor struct ExcelMappingWizardView: View {
    @ObservedObject var c: Client
    @ObservedObject var w: InstrumentWizardState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("Excel qPCR 可视化列映射向导", "Excel qPCR Visual Column Mapping Wizard")).font(.title2.bold())
                Spacer()
                Text(w.sourceURL?.lastPathComponent ?? "").font(.callout).foregroundStyle(.secondary)
                Button(c.t("取消", "Cancel")) { c.showExcelWizard = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "纯本地只读解析无公式 .xlsx，预览前 15 行并通过下拉菜单选择语义列，无需手写 JSON。",
                "Parses formula-free .xlsx locally in read-only mode, previews the first 15 rows, and maps columns visually without hand-writing JSON."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 12) {
                Picker(c.t("工作表", "Sheet"), selection: $w.selectedSheet) {
                    ForEach(w.sheets, id: \.self) { Text($0).tag($0) }
                }.frame(width: 240)
                Stepper(c.t("表头行：第 \(w.headerRow) 行", "Header row: \(w.headerRow)"), value: $w.headerRow, in: 1...50)
                Button(c.t("刷新预览", "Refresh Preview")) {
                    c.work(c.t("刷新工作表预览", "Refresh Excel preview")) { try await c.loadExcelPreview(sheet: w.selectedSheet, headerRow: w.headerRow) }
                }.disabled(c.busy)
                Spacer()
            }

            ScrollView([.horizontal, .vertical]) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 2) {
                        Text(c.t("行", "Row")).font(.subheadline.bold()).frame(width: 42, alignment: .trailing).padding(3)
                        ForEach(Array(w.columns.enumerated()), id: \.offset) { _, col in
                            Text(str(col, "col_letter"))
                                .font(.subheadline.bold())
                                .frame(width: 128, alignment: .leading)
                                .padding(3)
                                .background(.secondary.opacity(0.15))
                        }
                    }
                    ForEach(Array(w.rows.enumerated()), id: \.offset) { _, row in
                        let rno = num(row, "row_number")
                        let isHdr = (rno == w.headerRow)
                        let cells = row["cells"] as? [Object] ?? []
                        HStack(spacing: 2) {
                            Text("\(rno)").font(.system(.subheadline, design: .monospaced))
                                .frame(width: 42, alignment: .trailing).padding(3)
                                .foregroundStyle(isHdr ? .blue : .secondary)
                            ForEach(Array(cells.enumerated()), id: \.offset) { _, cell in
                                Text(str(cell, "value"))
                                    .font(.system(.callout, design: .monospaced))
                                    .lineLimit(1)
                                    .frame(width: 128, alignment: .leading)
                                    .padding(3)
                                    .background(isHdr ? Color.blue.opacity(0.16) : Color.clear)
                            }
                        }
                    }
                }.padding(6)
            }
            .frame(height: 220)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

            Divider()
            Text(c.t("列语义映射（来自第 \(w.headerRow) 行文本表头）", "Column Mapping (from header row \(w.headerRow))")).font(.headline)
            HStack(spacing: 8) {
                colPicker(c.t("孔位 well_id", "Well (well_id)"), selection: $w.wellCol, optional: false)
                colPicker(c.t("样本 sample_id", "Sample (sample_id)"), selection: $w.sampleCol, optional: false)
                colPicker(c.t("测定项 assay", "Assay"), selection: $w.assayCol, optional: false)
                colPicker(c.t("Cq 值", "Cq"), selection: $w.cqCol, optional: false)
                colPicker(c.t("角色 kind", "Role (kind)"), selection: $w.kindCol, optional: true)
            }

            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 4) {
                        TextField(c.t("参考基因 (reference_assay)", "Reference Assay (reference_assay)"), text: $w.referenceAssay)
                        if !w.assayHints.isEmpty {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 4) {
                                    ForEach(w.assayHints.prefix(10), id: \.self) { a in
                                        Button(a) { w.referenceAssay = a }.controlSize(.small)
                                    }
                                }
                            }.frame(height: 22)
                        }
                    }.frame(maxWidth: .infinity)
                    VStack(alignment: .leading, spacing: 4) {
                        TextField(c.t("校准样本 (calibrator_sample_id)", "Calibrator Sample (calibrator_sample_id)"), text: $w.calibratorSample)
                        if !w.sampleHints.isEmpty {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 4) {
                                    ForEach(w.sampleHints.prefix(10), id: \.self) { s in
                                        Button(s) { w.calibratorSample = s }.controlSize(.small)
                                    }
                                }
                            }.frame(height: 22)
                        }
                    }.frame(maxWidth: .infinity)
                }
                HStack(spacing: 10) {
                    Toggle(c.t("空白 Cq 视为未检出", "Treat blank Cq as undetermined"), isOn: $w.blankCqUndetermined)
                    Spacer()
                    Button(c.t("转换并预览归档", "Convert & Preview Archive")) {
                        c.work(c.t("转换 Excel qPCR", "Convert Excel qPCR")) { try await c.commitExcelWizard() }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(c.busy || w.wellCol.isEmpty || w.sampleCol.isEmpty || w.assayCol.isEmpty || w.cqCol.isEmpty
                              || w.referenceAssay.isEmpty || w.calibratorSample.isEmpty)
                }
            }
            if c.busy { ProgressView().controlSize(.small) }
            Spacer(minLength: 0)
            Text(c.status).font(.callout).foregroundStyle(.secondary)
        }
        .padding(14)
        .frame(minWidth: 740, idealWidth: 860, minHeight: 540, idealHeight: 580, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }

    private func colPicker(_ title: String, selection: Binding<String>, optional: Bool) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.callout).lineLimit(1).truncationMode(.tail)
            Picker("", selection: selection) {
                if optional { Text(c.t("（未映射）", "(Unmapped)")).tag("") }
                else { Text(c.t("请选择…", "Select…")).tag("") }
                ForEach(w.headers, id: \.self) { Text($0).tag($0) }
            }.labelsHidden().frame(minWidth: 112, maxWidth: .infinity)
        }
        .frame(minWidth: 112, maxWidth: .infinity, alignment: .leading)
    }
}

@MainActor struct RDMLMappingWizardView: View {
    @ObservedObject var c: Client
    @ObservedObject var w: InstrumentWizardState

    private var currentRuns: [Object] {
        let exp = w.rdmlExperiments.first { str($0, "id") == w.selectedExp }
        return exp?["runs"] as? [Object] ?? []
    }

    private var currentRunObj: Object? {
        currentRuns.first { str($0, "id") == w.selectedRun }
    }

    var body: some View {
        let assays = currentRunObj?["assays"] as? [String] ?? []
        let samples = currentRunObj?["samples"] as? [String] ?? []

        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(c.t("RDML 可视化运行与对照选择", "RDML Run & Control Selector")).font(.title2.bold())
                Spacer()
                Text("RDML v\(w.rdmlVersion) · \(w.sourceURL?.lastPathComponent ?? "")").font(.callout).foregroundStyle(.secondary)
                Button(c.t("取消", "Cancel")) { c.showRDMLWizard = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "从 RDML 文件直接选择实验、运行、参考测定与校准样本，纯本地解析并归档。",
                "Select experiment, run, reference assay, and calibrator sample directly from the RDML archive locally."
            )).font(.callout).foregroundStyle(.secondary)

            Form {
                Picker(c.t("实验 (experiment)", "Experiment"), selection: $w.selectedExp) {
                    ForEach(w.rdmlExperiments.map { str($0, "id") }, id: \.self) { Text($0).tag($0) }
                }.onChange(of: w.selectedExp) { _, _ in
                    if let r = currentRuns.first {
                        w.selectedRun = str(r, "id")
                        w.rdmlReferenceAssay = (r["assays"] as? [String])?.first ?? ""
                        w.rdmlCalibratorSample = (r["samples"] as? [String])?.first ?? ""
                    }
                }
                Picker(c.t("运行 (run)", "Run"), selection: $w.selectedRun) {
                    ForEach(currentRuns, id: \.idKey) { r in
                        Text("\(str(r, "id")) (\(num(r, "reactions")) " + c.t("反应孔", "reactions") + ")").tag(str(r, "id"))
                    }
                }.onChange(of: w.selectedRun) { _, _ in
                    if let r = currentRunObj {
                        w.rdmlReferenceAssay = (r["assays"] as? [String])?.first ?? ""
                        w.rdmlCalibratorSample = (r["samples"] as? [String])?.first ?? ""
                    }
                }
                Picker(c.t("参考基因 (reference_assay)", "Reference Assay"), selection: $w.rdmlReferenceAssay) {
                    ForEach(assays, id: \.self) { Text($0).tag($0) }
                }
                Picker(c.t("校准样本 (calibrator_sample_id)", "Calibrator Sample"), selection: $w.rdmlCalibratorSample) {
                    ForEach(samples, id: \.self) { Text($0).tag($0) }
                }
            }.formStyle(.grouped)

            HStack {
                Text(c.status).font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button(c.t("转换并预览归档", "Convert & Preview Archive")) {
                    c.work(c.t("转换 RDML qPCR", "Convert RDML qPCR")) { try await c.commitRDMLWizard() }
                }
                .buttonStyle(.borderedProminent)
                .disabled(c.busy || w.selectedExp.isEmpty || w.selectedRun.isEmpty || w.rdmlReferenceAssay.isEmpty || w.rdmlCalibratorSample.isEmpty)
            }
        }
        .padding(16)
        .frame(width: 540, height: 340, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
    }
}
