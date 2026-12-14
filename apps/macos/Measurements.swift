import AppKit
import Foundation
import SwiftUI

enum Measurement: String, CaseIterable, Identifiable {
    case sanger, qpcr, melt, elisa, dpcr, gel
    case fastqQC = "fastq_qc"
    case singleCellQC = "single_cell_qc"
    case fastqAlignment = "fastq_alignment"
    case singleCellDownstream = "single_cell_downstream"
    case rnaSeq = "rna_seq"
    case rnaTranscriptQuant = "rna_transcript_quant"
    case rnaCountMerge = "rna_count_merge"
    case bulkRNADE = "bulk_rna_de"
    case singleCellExpression = "single_cell_expression"
    case singleCellUMI = "single_cell_umi"
    var id: String { rawValue }
    func title(_ lang: AppLang) -> String {
        switch self {
        case .sanger: return lang == .en ? "Sanger Trace" : "Sanger 峰图"
        case .qpcr: return lang == .en ? "qPCR Experiment" : "qPCR 实验"
        case .melt: return lang == .en ? "qPCR Melt Curve" : "qPCR 熔解曲线"
        case .elisa: return lang == .en ? "ELISA Calibration" : "ELISA 标曲"
        case .dpcr: return lang == .en ? "Digital PCR" : "数字 PCR"
        case .gel: return lang == .en ? "Gel Image Evidence" : "凝胶原图归档"
        case .fastqQC: return lang == .en ? "FASTQ QC" : "FASTQ 质控"
        case .singleCellQC: return lang == .en ? "Single-cell QC" : "单细胞质控"
        case .fastqAlignment: return lang == .en ? "FASTQ Alignment and Counts" : "FASTQ 比对与计数"
        case .singleCellDownstream: return lang == .en ? "Single-cell Analysis" : "单细胞分析"
        case .rnaSeq: return lang == .en ? "RNA-seq Spliced Alignment" : "RNA-seq 剪接比对"
        case .rnaTranscriptQuant: return lang == .en ? "RNA Transcript Quantification" : "RNA 转录本定量"
        case .rnaCountMerge: return lang == .en ? "RNA Count Merge" : "RNA 多样本计数合并"
        case .bulkRNADE: return lang == .en ? "Bulk RNA Differential Expression" : "Bulk RNA 差异表达"
        case .singleCellExpression: return lang == .en ? "Single-cell Expression" : "单细胞表达分析"
        case .singleCellUMI: return lang == .en ? "Single-cell UMI Counts" : "单细胞 UMI 计数"
        }
    }
    var storesSourceManifest: Bool { [.fastqQC, .fastqAlignment, .rnaSeq, .rnaTranscriptQuant, .rnaCountMerge, .bulkRNADE, .singleCellUMI].contains(self) }
    var acceptsFilePicker: Bool { self == .sanger || self == .qpcr || self == .melt }
    var ext: String { self == .sanger ? "ab1" : self == .elisa ? "csv" : "json" }
    var media: String { self == .sanger ? "application/octet-stream" : self == .elisa ? "text/csv" : "application/json" }
    var bound: Int { self == .sanger ? 2 * 1024 * 1024 : 1024 * 1024 }
}

@MainActor extension Client {
    func loadEvidence() async throws {
        let projectID = pid
        let records: [Object] = projectID.isEmpty ? [] : items(try await api("/projects/" + projectID + "/evidence-runs?limit=200"))
        guard pid == projectID else { return }
        meas.evidence = records
        meas.exportIDs.formIntersection(records.map { str($0, "id") })
    }

    func measurementJSON(_ data: Data) throws -> Object {
        guard let obj = (try? JSONSerialization.jsonObject(with:data)) as? Object else {
            throw AppError(text: t("请选择有效的 JSON 对象文件。", "Please choose a valid JSON object file."))
        }
        return obj
    }

    func evidenceUpload(_ path: String, _ data: Data, _ kind: Measurement, fields: [String:String] = [:]) async throws -> Object {
        guard !data.isEmpty, data.count <= kind.bound else {
            throw AppError(text: t("文件为空或超过大小限制。", "File is empty or exceeds the size limit."))
        }
        let boundary = "openmollab-" + UUID().uuidString
        var payload = Data()
        for (name,value) in fields.sorted(by: { $0.key < $1.key }) {
            payload.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(name)\"\r\n\r\n\(value)\r\n".utf8))
        }
        payload.append(Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"measurement.\(kind.ext)\"\r\nContent-Type: \(kind.media)\r\n\r\n".utf8))
        payload.append(data)
        payload.append(Data("\r\n--\(boundary)--\r\n".utf8))
        return try measurementJSON(await raw("/api/v1" + path,method:"POST",payload:payload,contentType:"multipart/form-data; boundary=" + boundary))
    }

    func measure(_ data: Data, _ kind: Measurement, label: String = "", persist: Bool = false, linkPair: Bool = false) async throws {
        guard !data.isEmpty, data.count <= kind.bound else {
            throw AppError(text: t("文件为空或超过大小限制。", "File is empty or exceeds the size limit."))
        }
        let projectID = pid
        if persist {
            guard !pid.isEmpty, kind != .melt else {
                throw AppError(text: t("请先选择项目，仅 AB1 和 qPCR 实验可归档。", "Select a project first; only AB1 and qPCR experiments can be archived."))
            }
            var fields = ["kind":kind.rawValue, "label":String(label.unicodeScalars.filter { $0.value >= 32 && $0.value != 127 }.prefix(200))]
            if linkPair { fields["saved_pair_id"] = try await savePair() }
            guard pid == projectID else { return }
            let record = try await evidenceUpload("/projects/" + projectID + "/evidence-runs",data,kind,fields:fields)
            guard pid == projectID else { return }
            try await loadEvidence()
            guard pid == projectID else { return }
            try await openEvidence(record)
        } else {
            let result: Object
            switch kind {
            case .sanger:
                let ratio = min(0.95, max(0.05, Double(meas.sangerHetThreshold) ?? 0.20))
                result = try await evidenceUpload(String(format: "/quality/sanger/trace?secondary_peak_ratio=%.2f", ratio), data, kind)
            case .qpcr:
                result = try await api("/quality/qpcr/experiment","POST",measurementJSON(data))
            case .elisa, .dpcr, .gel, .fastqQC, .singleCellQC, .fastqAlignment, .singleCellDownstream, .rnaSeq,
                 .rnaTranscriptQuant, .rnaCountMerge, .bulkRNADE, .singleCellExpression, .singleCellUMI:
                throw AppError(text: t("请通过 CLI 或 MCP 分析该文件。", "Analyze this file with CLI or MCP."))
            case .melt:
                var req = try measurementJSON(data)
                req["enable_smoothing"] = meas.meltEnableSmooth
                req["baseline_correction"] = meas.meltBaseline
                let cleanAmp = meas.meltExpectedAmplicon.trimmingCharacters(in: .whitespacesAndNewlines)
                if !cleanAmp.isEmpty { req["expected_amplicon_sequence"] = cleanAmp }
                result = try await api("/quality/qpcr/melt","POST",req)
            }
            guard pid == projectID else { return }
            meas.displayResult(result, kind: kind, raw: data)
        }
    }

    func reparseLastSanger() async throws {
        guard let raw = meas.lastSangerRawData else {
            throw AppError(text: t("请先打开一条本地 AB1 文件。", "Open a local AB1 file first."))
        }
        try await measure(raw, .sanger, persist: false)
    }

    func reanalyzeLastMelt() async throws {
        guard let raw = meas.lastMeltRawData else {
            throw AppError(text: t("请先打开一条熔解曲线 JSON 文件。", "Open a melt curve JSON file first."))
        }
        try await measure(raw, .melt, persist: false)
    }

    func runCrisprSangerEdit(controlURL: URL, editedURL: URL, guide: String, cutOffset: Int, maxIndel: Int, enableTrim: Bool) async throws {
        let ctrlRaw = try advancedInput(controlURL, limit: 4 * 1024 * 1024)
        let editRaw = try advancedInput(editedURL, limit: 4 * 1024 * 1024)
        let cleanGuide = guide.trimmingCharacters(in: .whitespacesAndNewlines).uppercased()
        guard cleanGuide.count >= 17 && cleanGuide.count <= 25 else {
            throw AppError(text: t("请输入 17–25 nt 的 Guide 靶序列（5′→3′）。", "Enter a 17–25 nt guide spacer sequence (5′→3′)."))
        }
        let body: Object = [
            "control_ab1_base64": ctrlRaw.base64EncodedString(),
            "edited_ab1_base64": editRaw.base64EncodedString(),
            "guide_sequence": cleanGuide,
            "cut_offset_from_3p": cutOffset,
            "max_indel_bp": maxIndel,
            "enable_trimming": enableTrim,
        ]
        meas.crisprEditResult = try await api("/quality/sanger/crispr-edit", "POST", body)
    }

    func chooseMeasurement(_ kind: Measurement, _ persist: Bool, _ linkPair: Bool) async throws {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if url.pathExtension.lowercased() != kind.ext {
            if kind == .qpcr { try await conversionFallback(url); return }
            throw AppError(text: t("该类型暂不支持此文件格式。qPCR Excel 或 RDML 可从数据菜单导入。",
                                   "Unsupported file format for this measurement type. Import qPCR Excel or RDML from the Data menu."))
        }
        guard (try url.resourceValues(forKeys:[.fileSizeKey]).fileSize ?? Int.max) <= kind.bound else {
            throw AppError(text: t("文件超过大小限制。", "File exceeds the size limit."))
        }
        try await measure(Data(contentsOf:url),kind,label:url.lastPathComponent,persist:persist,linkPair:linkPair)
    }

    func openEvidence(_ record: Object) async throws {
        let projectID = pid, recordID = str(record, "id")
        let full = try await api("/projects/" + projectID + "/evidence-runs/" + recordID)
        guard projectID == pid else { return }
        let rawKind = str(full, "kind")
        let kind = Measurement(rawValue: rawKind)
        guard !recordID.isEmpty, str(full, "id") == recordID,
              kind != nil || rawKind == "sanger_assembly" || rawKind == "whole_plasmid",
              let result = full["result"] as? Object, let analysis = result["analysis"] as? Object else {
            throw AppError(text: t("归档结果格式无效。", "Invalid archived result format."))
        }
        meas.displayResult(analysis, kind: kind, archive: full)
    }

    func compareRead() async throws {
        let calls = str(meas.measurementResult,"base_calls")
        guard !pid.isEmpty, !sid.isEmpty, !calls.isEmpty else {
            throw AppError(text: t("请先选定项目序列和 AB1 文件。", "Select a project sequence and AB1 trace first."))
        }
        let n = num(nav.sequence,"length")
        guard let a = Int(ed.start), let b = Int(ed.end), a >= 0, b > a, b <= n else {
            throw AppError(text: t("请输入有效的参考区间（左闭右开）。", "Enter a valid half-open reference range [start, end)."))
        }
        var request: Object = ["project_id":pid,"sequence_id":sid,"revision":num(nav.sequence,"revision"),"start":a,"end":b,"read":calls]
        if let phred = meas.measurementResult["phred"] as? [Int] { request["phred"] = phred }
        meas.alignmentResult = try await api("/quality/sanger/align","POST",request)
    }

    func exportEvidence(_ artifact: String) async throws {
        let id = str(meas.activeEvidence, "id")
        guard !id.isEmpty else { throw AppError(text: t("请先打开一条归档。", "Open an archived record first.")) }
        let media = str(meas.activeEvidence, "input_media_type")
        let archiveKind = meas.activeEvidenceKind
        let matrixKinds: Set<Measurement> = [.singleCellQC, .singleCellDownstream, .singleCellExpression]
        let matrix = archiveKind.map { matrixKinds.contains($0) } ?? false
        let measuredExtension = ["application/xml": "xml", "application/zip": matrix ? "zip" : "rdml",
                                 "text/plain": "mtx", "application/gzip": "mtx.gz", "image/png": "png",
                                 "image/jpeg": "jpg", "image/tiff": "tiff"][media]
        let ext = artifact == "result" ? "json" : measuredExtension ?? archiveKind?.ext ?? "json"
        let alignmentNames = ["bam": "alignments.bam", "bam_index": "alignments.bam.csi", "matrix": "matrix.zip",
                              "droplet_analysis": "droplet-analysis.zip"]
        let suggested = alignmentNames[artifact] ?? "openmollab-" + artifact + "." + ext
        let uri = "/projects/" + pid + "/evidence-runs/" + id + "/artifacts/" + artifact
        if ["bam", "matrix", "droplet_analysis"].contains(artifact) {
            try await saveArchivedFile(uri, suggested: suggested)
        } else {
            try await save(uri, suggested: suggested)
        }
    }

    func runSangerAssembly(evidenceIDs: [String], localFiles: [URL], enableTrim: Bool, errorCutoff: Double) async throws {
        guard !pid.isEmpty, !sid.isEmpty else {
            throw AppError(text: t("请先在主界面打开目标 DNA 参考序列。", "Open a target DNA reference sequence in the main window first."))
        }
        var readsPayload: [Object] = []
        for id in evidenceIDs {
            let label = meas.evidence.first { str($0, "id") == id }.map { str($0, "label") } ?? id
            readsPayload.append(["name": label.isEmpty ? id : label, "evidence_run_id": id])
        }
        for url in localFiles {
            let raw = try advancedInput(url, limit: 4 * 1024 * 1024)
            readsPayload.append(["name": url.lastPathComponent, "base64_ab1": raw.base64EncodedString()])
        }
        guard !readsPayload.isEmpty else {
            throw AppError(text: t("请至少选择 1 条 Sanger AB1 读段。", "Select at least 1 Sanger AB1 read."))
        }
        let body: Object = [
            "project_id": pid,
            "sequence_id": sid,
            "revision": num(nav.sequence, "revision"),
            "reads": readsPayload,
            "enable_trimming": enableTrim,
            "mott_error_cutoff": errorCutoff,
        ]
        meas.sangerAssemblyResult = try await api("/quality/sanger/assemble", "POST", body)
    }

    func archiveSangerAssembly(evidenceIDs: [String], localFiles: [URL], enableTrim: Bool, errorCutoff: Double, label: String, linkPair: Bool) async throws {
        guard !pid.isEmpty, !sid.isEmpty else {
            throw AppError(text: t("请先在主界面打开目标 DNA 参考序列。", "Open a target DNA reference sequence in the main window first."))
        }
        var readsPayload: [Object] = []
        for id in evidenceIDs {
            let lbl = meas.evidence.first { str($0, "id") == id }.map { str($0, "label") } ?? id
            readsPayload.append(["name": lbl.isEmpty ? id : lbl, "evidence_run_id": id])
        }
        for url in localFiles {
            let raw = try advancedInput(url, limit: 4 * 1024 * 1024)
            readsPayload.append(["name": url.lastPathComponent, "base64_ab1": raw.base64EncodedString()])
        }
        guard !readsPayload.isEmpty else {
            throw AppError(text: t("请至少选择 1 条 Sanger AB1 读段。", "Select at least 1 Sanger AB1 read."))
        }
        var body: Object = [
            "sequence_id": sid,
            "revision": num(nav.sequence, "revision"),
            "reads": readsPayload,
            "enable_trimming": enableTrim,
            "mott_error_cutoff": errorCutoff,
            "label": String(label.unicodeScalars.filter { $0.value >= 32 && $0.value != 127 }.prefix(200)),
        ]
        if linkPair { body["saved_pair_id"] = try await savePair() }
        let record = try await api("/projects/" + pid + "/evidence-runs/sanger-assembly", "POST", body)
        try await loadEvidence()
        try await openEvidence(record)
    }
}

@MainActor struct MeasurementsView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState

    var body: some View {
        VStack(alignment:.leading,spacing:12) {
            HStack(spacing: 8) {
                Text(c.t("已有数据质控", "Measured Data QC")).font(.title2.bold())
                Spacer()
                Button(c.t("导出给 AI…", "Export for AI…")) { m.showAI = true }.disabled(c.busy || (m.evidence.isEmpty && m.measurementResult.isEmpty))
                Button(c.t("关闭", "Close")) { m.showMeasurements = false }.keyboardShortcut(.cancelAction)
            }
            HStack(spacing: 8) {
                Button(c.t("CRISPR 编辑分析 (ICE/TIDE)…", "CRISPR Edit (ICE/TIDE)…")) { m.showCrisprEdit = true }
                    .fixedSize(horizontal: true, vertical: false).disabled(c.busy)
                Button(c.t("Sanger 多读段拼接…", "Sanger Multi-Read…")) { m.showSangerAssembly = true }
                    .fixedSize(horizontal: true, vertical: false).disabled(c.busy || nav.sid.isEmpty || nav.isMRNA)
                Button(c.t("全质粒长读长核验…", "Whole-Plasmid Verify…")) { m.showMeasurementsWholePlasmid = true }
                    .fixedSize(horizontal: true, vertical: false).disabled(c.busy || nav.sid.isEmpty || nav.isMRNA)
                Spacer(minLength: 0)
            }
            HStack {
                Picker(c.t("类型", "Type"),selection:$m.measurementChoice) { ForEach(Measurement.allCases.filter(\.acceptsFilePicker)) { Text($0.title(c.lang)).tag($0) } }
                Button(c.t("选择 .\(m.measurementChoice.ext) 文件…", "Choose .\(m.measurementChoice.ext) File…")) {
                    let k = m.measurementChoice, save = m.archiveChoice && m.measurementChoice != .melt && !nav.pid.isEmpty, pair = m.pairChoice && !d.selection.isEmpty
                    c.work(c.t("读取测量文件", "Read measurement")) {
                        try await c.chooseMeasurement(k,save,pair)
                    }
                }.disabled(c.busy)
                Toggle(c.t("归档到项目", "Archive to Project"),isOn:$m.archiveChoice).disabled(nav.pid.isEmpty || m.measurementChoice == .melt)
                Toggle(c.t("关联当前候选", "Link Selected Pair"),isOn:$m.pairChoice).disabled(!m.archiveChoice || d.selection.isEmpty || m.measurementChoice == .melt)
            }
            if c.busy { ProgressView().controlSize(.small) }
            InlineErrorBanner(c: c)
            Text(c.status).font(.callout).foregroundStyle(c.lastError.isEmpty ? Color.primary : Color.red).textSelection(.enabled)
            Text(c.t(
                "只分析已有仪器数据，不自动判定实验成功。未勾选归档时，不保存本次输入。",
                "Analyzes measured instrument data only—never certifies experimental success. Inputs are not saved unless archiving is checked."
            )).font(.callout).foregroundStyle(.secondary)
            Divider()
            HSplitView {
                VStack(alignment:.leading) {
                    Text(c.t("归档历史", "Archive History")).font(.headline)
                    if m.evidence.isEmpty { Text(c.t("当前项目没有归档", "No archives in this project")).foregroundStyle(.secondary) }
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 4) {
                            ForEach(m.evidence, id: \.idKey) { row in
                                let active = str(m.activeEvidence, "id") == str(row, "id") && !str(row, "id").isEmpty
                                Button {
                                    c.work(c.t("打开测量归档", "Open archive")) { try await c.openEvidence(row) }
                                } label: {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(str(row, "label"))
                                            .font(.callout.weight(active ? .semibold : .regular))
                                            .lineLimit(2)
                                        Text(str(row, "kind") + " · " + str(row, "created_at"))
                                            .font(.caption)
                                            .foregroundStyle(.secondary)
                                    }
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 6)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(active ? DesignTokens.brandTealSelection : DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 6))
                                    .overlay(RoundedRectangle(cornerRadius: 6).stroke(active ? DesignTokens.brandTealBorder : DesignTokens.borderHairline, lineWidth: 0.7))
                                }.buttonStyle(.plain)
                            }
                        }
                    }
                    HStack {
                        Button(m.activeEvidenceKind?.storesSourceManifest == true ? c.t("导出来源清单", "Export Source Manifest") : c.t("导出原件", "Export Raw")) { c.work(c.t("导出原件", "Export raw")) { try await c.exportEvidence("input") } }
                        Button(c.t("导出分析", "Export Analysis")) { c.work(c.t("导出分析", "Export analysis")) { try await c.exportEvidence("result") } }
                    }.disabled(m.activeEvidence.isEmpty || c.busy)
                    if m.activeEvidenceKind == .rnaSeq {
                        Button(c.t("导出 BAM", "Export BAM")) {
                            c.work(c.t("导出 BAM", "Export BAM")) { try await c.exportEvidence("bam") }
                        }.disabled(c.busy)
                        if let artifacts = m.activeEvidence["artifacts"] as? Object, artifacts["bam_index"] != nil {
                            Button(c.t("导出 BAM 索引", "Export BAM Index")) {
                                c.work(c.t("导出 BAM 索引", "Export BAM Index")) { try await c.exportEvidence("bam_index") }
                            }.disabled(c.busy)
                        }
                    }
                    if m.activeEvidenceKind == .singleCellUMI {
                        Button(c.t("导出计数矩阵", "Export Count Matrix")) {
                            c.work(c.t("导出计数矩阵", "Export count matrix")) { try await c.exportEvidence("matrix") }
                        }.disabled(c.busy)
                        if let artifacts = m.activeEvidence["artifacts"] as? Object, artifacts["droplet_analysis"] != nil {
                            Button(c.t("导出液滴分析", "Export Droplet Analysis")) {
                                c.work(c.t("导出液滴分析", "Export Droplet Analysis")) { try await c.exportEvidence("droplet_analysis") }
                            }.disabled(c.busy)
                        }
                    }
                }.padding(.trailing, 8).frame(minWidth: 190, idealWidth: 220, maxWidth: 280, maxHeight: .infinity, alignment: .topLeading).clipped()
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if m.measurementResult.isEmpty {
                            Text(c.t("打开文件或选择一条归档。", "Open a file or select an archive.")).foregroundStyle(.secondary)
                        } else if m.viewingAssemblyArchive {
                            Text(c.t("已归档 Sanger 多读段拼接核验", "Archived Sanger Multi-Read Assembly")).font(.headline)
                            SangerAssemblySummaryView(c: c, res: m.measurementResult)
                        } else if m.viewingWholePlasmidArchive {
                            Text(c.t("已归档全质粒长读长核验 (Nanopore)", "Archived Whole-Plasmid Verification (Nanopore)")).font(.headline)
                            WholePlasmidSummaryView(c: c, res: m.measurementResult)
                        } else {
                            Text(m.measurementKind.title(c.lang)).font(.headline)
                            switch m.measurementKind {
                            case .sanger: trace
                            case .qpcr: qpcr
                            case .melt: melt
                            case .elisa: elisaSummary
                            case .dpcr: partitionSummary
                            case .gel: gelArchiveSummary
                            case .fastqQC: omicsSummary(m.measurementResult["combined"] as? Object ?? [:],
                                                        fields: [("read_count", c.t("读段数", "Reads")), ("base_count", c.t("碱基数", "Bases"))])
                            case .singleCellQC: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                             fields: [("cell_count", c.t("细胞索引数", "Barcode slots")), ("feature_count", c.t("特征数", "Features")), ("total_counts", c.t("总计数", "Total counts"))])
                            case .fastqAlignment: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                               fields: [("fragment_count", c.t("输入片段", "Input fragments")), ("counted_fragments", c.t("计数片段", "Counted fragments"))])
                            case .singleCellDownstream: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                                     fields: [("retained_cells", c.t("保留细胞", "Retained cells")), ("retained_features", c.t("保留特征", "Retained features"))])
                            case .rnaSeq: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                       fields: [("assigned_fragments", c.t("基因计数片段", "Assigned fragments")), ("spliced_reads", c.t("剪接比对读段", "Spliced reads"))])
                            case .rnaTranscriptQuant: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                       fields: [("assigned_fragments", c.t("已分配片段", "Assigned fragments")), ("ambiguous_fragments", c.t("多匹配片段", "Ambiguous fragments"))])
                            case .rnaCountMerge: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                       fields: [("sample_count", c.t("样本数", "Samples")), ("gene_count", c.t("基因数", "Genes")), ("transcript_count", c.t("转录本数", "Transcripts"))])
                            case .bulkRNADE: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                       fields: [("sample_count", c.t("样本数", "Samples")), ("tested_genes", c.t("检验基因数", "Genes tested")), ("significant_genes_fdr_0_05", c.t("FDR ≤ 0.05", "FDR ≤ 0.05"))])
                            case .singleCellExpression: omicsSummary(m.measurementResult["summary"] as? Object ?? [:],
                                                                     fields: [("included_cells", c.t("纳入细胞", "Included cells")), ("tested_rows", c.t("完成检验", "Tested comparisons"))])
                            case .singleCellUMI: singleCellDropletSummary
                            }
                        }
                    }.frame(minWidth: 0, maxWidth: .infinity, alignment: .leading).padding(8)
                }.frame(minWidth: 400, idealWidth: 620, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).layoutPriority(1).clipped()
            }
        }.padding(14).frame(minWidth: 760, idealWidth: 900, minHeight: 560, idealHeight: 620, alignment: .topLeading)
            .background(DesignTokens.windowBackground)
            .tint(DesignTokens.brandTeal)
            .clipped()
            .sheet(isPresented:$m.showAI) { AIExportView(c:c, m:m) }
            .sheet(isPresented:$m.showSangerAssembly) { SangerAssemblyView(c:c, nav:nav, d:d, m:m, s:c.sangerAssemblyState) }
            .sheet(isPresented:$m.showCrisprEdit) { CrisprEditView(c:c, m:m, s:c.crisprEditState) }
            .sheet(isPresented:$m.showMeasurementsWholePlasmid) { WholePlasmidVerifySheet(c:c, nav:nav, d:d, m:m, wp:c.wholePlasmidState) }
    }

    func omicsSummary(_ values: Object, fields: [(String, String)]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(fields.indices, id: \.self) { i in
                        let (key, label) = fields[i]
                        StudioKpiCard(title: label, value: SequenceFormatting.formattedLength(num(values, key)), tint: DesignTokens.brandTeal)
                    }
                }
            }
            measurementWarnings(m.measurementResult)
        }.textSelection(.enabled)
    }

    var singleCellDropletSummary: some View {
        let result = m.measurementResult
        let summary = result["summary"] as? Object ?? [:]
        return VStack(alignment: .leading, spacing: 10) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    StudioKpiCard(title: c.t("条码数", "Barcodes"), value: SequenceFormatting.formattedLength(num(summary, "barcode_count")), tint: DesignTokens.brandTeal)
                    StudioKpiCard(title: c.t("分子数", "UMIs"), value: SequenceFormatting.formattedLength(num(summary, "distinct_umis")), tint: DesignTokens.statusInfo)
                    if let calls = result["cell_calling"] as? Object {
                        StudioKpiCard(title: c.t("识别细胞", "Called cells"), value: SequenceFormatting.formattedLength(num(calls, "called_barcodes")), tint: DesignTokens.statusPass)
                    }
                    if let ambient = result["ambient_correction"] as? Object, let fraction = ambient["fraction"] as? Double {
                        StudioKpiCard(title: c.t("环境 RNA 比例", "Ambient RNA fraction"), value: String(format: "%.1f%%", 100 * fraction), tint: fraction > 0.25 ? DesignTokens.statusWarn : DesignTokens.statusPass)
                    }
                    if let candidates = result["homotypic_doublet_detection"] as? Object, candidates["candidate_doublets"] != nil {
                        StudioKpiCard(title: c.t("同型双细胞候选", "Homotypic doublet candidates"), value: String(num(candidates, "candidate_doublets")), tint: DesignTokens.statusWarn)
                    }
                }
            }
            measurementWarnings(result)
        }.textSelection(.enabled)
    }

    var partitionSummary: some View {
        let result = m.measurementResult
        let wells = result["wells"] as? [Object] ?? []
        return VStack(alignment: .leading, spacing: 8) {
            Text(str(result, "experiment") + " · " + str(result, "run") + " · " + str(result, "assay"))
                .font(.callout.bold())
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 5) {
                ForEach(wells.indices, id: \.self) { index in
                    let row = wells[index]
                    let concentration = decimal(row["copies_per_ul_reaction"], c.lang)
                    HStack {
                        Text(str(row, "sample_id") + " · #" + str(row, "reaction_id")).font(.callout.weight(.medium))
                        Spacer()
                        Text(concentration + " copies/µL")
                            .font(.system(.callout, design: .monospaced).bold())
                            .foregroundStyle(DesignTokens.brandTeal)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .surfaceCard(cornerRadius: 6)
                }
            }
            measurementWarnings(result)
        }.textSelection(.enabled)
    }

    var gelArchiveSummary: some View {
        let result = m.measurementResult
        let lanes = result["lanes"] as? [Object] ?? []
        return VStack(alignment: .leading, spacing: 8) {
            StudioKpiCard(title: c.t("识别泳道", "Lanes Recognized"), value: "\(lanes.count)", tint: DesignTokens.brandTeal)
            VStack(alignment: .leading, spacing: 5) {
                ForEach(lanes.indices, id: \.self) { index in
                    let bands = lanes[index]["bands"] as? [Object] ?? []
                    HStack {
                        Text(str(lanes[index], "label")).font(.callout.weight(.medium))
                        Spacer()
                        Text(c.t("\(bands.count) 条条带", "\(bands.count) bands"))
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .surfaceCard(cornerRadius: 6)
                }
            }
            measurementWarnings(result)
        }.textSelection(.enabled)
    }

    func measurementWarnings(_ result: Object) -> some View {
        let warnings = result["warnings"] as? [String] ?? []
        return ForEach(warnings.indices, id: \.self) { index in
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(DesignTokens.statusWarn).font(.caption)
                Text(warnings[index]).font(.callout).foregroundStyle(.secondary)
            }
            .padding(8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DesignTokens.statusWarn.opacity(0.08), in: RoundedRectangle(cornerRadius: 6))
        }
    }

    var elisaSummary: some View {
        let result = m.measurementResult
        let fit = result["fit"] as? Object ?? [:]
        let samples = result["samples"] as? [Object] ?? []
        let unit = str(result, "concentration_unit")
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                StudioKpiCard(title: "4PL R²", value: decimal(fit["r_squared"], c.lang), tint: DesignTokens.brandTeal)
                StudioKpiCard(title: c.t("样本数", "Samples"), value: "\(samples.count)", tint: DesignTokens.statusInfo)
                Spacer()
            }
            VStack(alignment: .leading, spacing: 5) {
                ForEach(samples.indices, id: \.self) { index in
                    let sample = samples[index]
                    let concentration = sample["concentration"] as? Double
                    let value = concentration.map { decimal($0, c.lang) + " " + unit }
                        ?? c.t("超出标定范围", "Outside calibration range")
                    HStack {
                        Text(str(sample, "sample")).font(.callout.weight(.medium))
                        Spacer()
                        Text(value)
                            .font(.system(.callout, design: .monospaced))
                            .foregroundStyle(concentration != nil ? DesignTokens.brandTeal : DesignTokens.statusWarn)
                    }
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .surfaceCard(cornerRadius: 6)
                }
            }
            measurementWarnings(result)
        }.textSelection(.enabled)
    }

    var trace: some View {
        let r = m.measurementResult
        let channels = r["channels"] as? [String:[Int]] ?? [:]
        let available = ["A","C","G","T"].compactMap { channels[$0]?.count }.max() ?? 0
        let total = min(available, max(0, num(r, "sample_count")))
        let peaks = r["peak_locations"] as? [Int] ?? []
        let calls = Array(str(r,"base_calls"))
        let hetPeaks = r["heterozygous_peaks"] as? [Object] ?? []
        let colors: [String:Color] = ["A": DesignTokens.statusPass, "C": .blue, "G": .secondary, "T": DesignTokens.statusError]
        let a = min(max(0, m.traceOffset), max(0, total - 1)), b = min(total, a + 500)
        let lines: [SignalLine] = ["A","C","G","T"].compactMap { base in
            guard let samples = channels[base], a < min(b, samples.count) else { return nil }
            return SignalLine(color:colors[base] ?? .primary, points:(a..<min(b, samples.count)).map { CGPoint(x:$0,y:samples[$0]) })
        }
        let labels = zip(peaks,calls).filter { $0.0 >= a && $0.0 < b }.map { ($0.0,String($0.1)) }
        let mixedClone = r["mixed_clone_detected"] as? Bool == true
        let traceLabel = str(m.activeEvidence, "label").isEmpty ? c.t("Sanger 峰图", "Sanger Chromatogram") : str(m.activeEvidence, "label")
        return VStack(alignment:.leading,spacing:8) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 8) {
                    Text(c.t(
                        "\(calls.count) 个碱基 · \(total) 个信号样点 · Q20 \(percentage(r["q20_fraction"], c.lang)) · 杂合双峰 \(hetPeaks.count) 处",
                        "\(calls.count) bases · \(total) trace samples · Q20 \(percentage(r["q20_fraction"], c.lang)) · Het double peaks: \(hetPeaks.count)"
                    )).font(.callout).lineLimit(1)
                    Spacer(minLength: 4)
                    Text(c.t("次峰阈值", "Het ratio")).font(.callout).fixedSize()
                    TextField("0.20", text: $m.sangerHetThreshold).frame(width: 44).font(.callout)
                    Button(c.t("重算", "Re-scan")) {
                        c.work(c.t("重算次峰杂合位点", "Re-scan secondary peaks")) { try await c.reparseLastSanger() }
                    }.fixedSize().disabled(m.lastSangerRawData == nil || c.busy)
                }
                VStack(alignment: .leading, spacing: 5) {
                    Text(c.t(
                        "\(calls.count) 个碱基 · \(total) 个信号样点 · Q20 \(percentage(r["q20_fraction"], c.lang)) · 杂合双峰 \(hetPeaks.count) 处",
                        "\(calls.count) bases · \(total) trace samples · Q20 \(percentage(r["q20_fraction"], c.lang)) · Het double peaks: \(hetPeaks.count)"
                    )).font(.callout)
                    HStack(spacing: 8) {
                        Text(c.t("次峰阈值", "Het ratio")).font(.callout).fixedSize()
                        TextField("0.20", text: $m.sangerHetThreshold).frame(width: 44).font(.callout)
                        Button(c.t("重算", "Re-scan")) {
                            c.work(c.t("重算次峰杂合位点", "Re-scan secondary peaks")) { try await c.reparseLastSanger() }
                        }.fixedSize().disabled(m.lastSangerRawData == nil || c.busy)
                        Spacer(minLength: 0)
                    }
                }
            }
            if mixedClone {
                Text(c.t(
                    "⚠ 检测到连续密集次峰杂合区（疑似混菌或 CRISPR Indel），建议点击右上角“CRISPR 编辑分析 (ICE/TIDE)”做反卷积解析。",
                    "⚠ Dense overlapping secondary peaks detected (mixed clone or CRISPR indel). Use CRISPR Edit (ICE/TIDE) above for deconvolution."
                )).font(.callout).foregroundStyle(DesignTokens.statusWarn).padding(6).background(DesignTokens.statusWarn.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(["A","C","G","T"],id:\.self) { base in Text(base).bold().foregroundStyle(colors[base] ?? .primary) }
                    Text("·").foregroundStyle(.tertiary)
                    Text(c.t("样点 \(a)–\(max(a,b-1))", "Samples \(a)–\(max(a,b-1))")).font(.callout).monospacedDigit().fixedSize()
                    Button(c.t("上一段", "Prev")) { m.traceOffset = max(0,a-500) }.fixedSize().disabled(a == 0)
                    Button(c.t("下一段", "Next")) { m.traceOffset = b }.fixedSize().disabled(b >= total)
                    Button(c.t("峰图 SVG…", "SVG…")) {
                        let svg = VectorExporter.sangerTraceSVG(channels: channels, peaks: peaks, calls: calls, startSample: a, endSample: b, highlightSample: m.traceHighlightSample, title: traceLabel)
                        do { try c.saveTextToDisk(svg, suggested: "sanger-trace-\(a)-\(b).svg") }
                        catch { c.status = error.localizedDescription }
                    }.fixedSize().disabled(lines.isEmpty)
                    Button(c.t("峰图 PDF…", "PDF…")) {
                        let pdfView = VStack(alignment: .leading, spacing: 6) {
                            Text(traceLabel + c.t(" · 样点 ", " · Samples ") + "\(a)–\(max(a, b - 1))").font(.system(size: 13, weight: .bold)).foregroundStyle(.black)
                            SignalPlot(lines: lines, labels: labels, highlightSample: m.traceHighlightSample).frame(width: 820, height: 220)
                        }.padding(16).background(Color.white).environment(\.colorScheme, .light)
                        if let pdf = VectorExporter.renderVectorPDF(pdfView, width: 860, height: 280) {
                            do { try c.saveDataToDisk(pdf, suggested: "sanger-trace-\(a)-\(b).pdf") }
                            catch { c.status = error.localizedDescription }
                        }
                    }.fixedSize().disabled(lines.isEmpty)
                }
            }
            SignalPlot(lines:lines,labels:labels,highlightSample:m.traceHighlightSample).frame(height:190).accessibilityLabel(c.t("Sanger 四通道峰图", "Sanger 4-channel trace plot"))
            if !hetPeaks.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 5) {
                        Text(c.t("双峰杂合位点：", "Het double peaks:")).font(.subheadline).foregroundStyle(DesignTokens.statusWarn)
                        ForEach(Array(hetPeaks.prefix(30).enumerated()), id: \.offset) { _, hp in
                            let pkLoc = num(hp, "peak_location")
                            let baseIdx = num(hp, "base_index")
                            let ratioStr = (hp["secondary_ratio"] as? Double).map { String(format: "%.0f%%", $0 * 100) } ?? ""
                            Button("#\(baseIdx) \(str(hp, "iupac_code")) (\(str(hp, "primary_base"))/\(str(hp, "secondary_base")) \(ratioStr))") {
                                m.traceOffset = min(max(0, total - 500), max(220, pkLoc) - 220)
                                m.traceHighlightSample = pkLoc
                            }.buttonStyle(.bordered).controlSize(.small).tint(DesignTokens.statusWarn)
                        }
                    }
                }
            }
            Text((r["warnings"] as? [String] ?? []).joined(separator:" · ")).font(.callout)
            Button(c.t("与当前序列区间比对", "Align to Current Sequence Range")) { c.work(c.t("比对 AB1", "Align AB1")) { try await c.compareRead() } }.disabled(nav.sid.isEmpty || nav.isMRNA || c.busy)
            if !m.alignmentResult.isEmpty {
                let x = m.alignmentResult["alignment"] as? Object ?? [:]
                Text(x.isEmpty
                     ? c.t("未找到可报告的比对", "No reportable alignment found")
                     : c.t(
                         "方向 \(str(m.alignmentResult,"orientation")) · 一致率 \(percentage(x["identity_fraction_alignment_columns"], c.lang)) · 读段覆盖 \(percentage(x["read_coverage_fraction"], c.lang))",
                         "Orientation \(str(m.alignmentResult,"orientation")) · Identity \(percentage(x["identity_fraction_alignment_columns"], c.lang)) · Read coverage \(percentage(x["read_coverage_fraction"], c.lang))"
                     ))
                if m.alignmentResult["multiple_optimal_alignments"] as? Bool == true {
                    Text(c.t("存在多个同分最优比对，请复核。", "Multiple equal-score optimal alignments found; review carefully.")).foregroundStyle(DesignTokens.statusWarn)
                }
                if !x.isEmpty {
                    alignmentBlocks(str(x,"aligned_reference"),str(x,"aligned_read_in_reference_direction"))
                    let differences = x["differences"] as? [Object] ?? []
                    Text(c.t("差异 \(differences.count) 处 · 点击某项跳转到对应测序峰图并高亮", "\(differences.count) differences · click any item to jump & highlight its trace peak")).font(.callout)
                    ForEach(Array(differences.prefix(50).enumerated()),id:\.offset) { _,diffRow in
                        let readSpan = diffRow["read_span"] as? [Int] ?? []
                        let origReadIdx = peaks.isEmpty ? -1 : min(max(0, readSpan.first ?? 0), peaks.count - 1)
                        let pkForDiff = peaks.indices.contains(origReadIdx) ? peaks[origReadIdx] : -1
                        let isHighlighted = (m.traceHighlightSample != nil && m.traceHighlightSample == pkForDiff)
                        Button {
                            if peaks.indices.contains(origReadIdx) {
                                let pkLoc = peaks[origReadIdx]
                                m.traceOffset = min(max(0, total - 500), max(220, pkLoc) - 220)
                                m.traceHighlightSample = pkLoc
                            }
                        } label: {
                            Text(c.t(
                                "↳ \(str(diffRow,"kind")) · 参考 \(span(diffRow["reference_span"])) · 读段 \(span(diffRow["read_span"])) (\(str(diffRow, "reference"))→\(str(diffRow, "read_in_reference_direction")))",
                                "↳ \(str(diffRow,"kind")) · Ref \(span(diffRow["reference_span"])) · Read \(span(diffRow["read_span"])) (\(str(diffRow, "reference"))→\(str(diffRow, "read_in_reference_direction")))"
                            ))
                            .font(.callout.monospaced())
                            .padding(.horizontal, 4).padding(.vertical, 1)
                            .background(isHighlighted ? DesignTokens.statusWarn.opacity(0.20) : Color.clear, in: RoundedRectangle(cornerRadius: 4))
                        }.buttonStyle(.plain).foregroundStyle(isHighlighted ? DesignTokens.statusWarn : .blue)
                    }
                    if differences.count > 50 { Text(c.t("这里只展示前 50 处差异。", "Showing first 50 differences only.")).font(.callout) }
                }
            }
        }
    }

    func alignmentBlocks(_ ref: String,_ read: String) -> some View {
        let a = Array(ref), b = Array(read)
        let refLbl = c.t("参考 ", "Ref  "), readLbl = c.t("读段 ", "Read ")
        return LazyVStack(alignment:.leading,spacing:6) {
            ForEach(Array(stride(from:0,to:min(a.count,b.count),by:60)),id:\.self) { offset in
                let end = min(offset + 60,a.count,b.count)
                Text(refLbl + String(a[offset..<end]) + "\n" + readLbl + String(b[offset..<end])).font(.system(.callout,design:.monospaced)).textSelection(.enabled)
            }
        }
    }

    var qpcr: some View {
        let r = m.measurementResult
        let refsUsed = r["reference_assays_used"] as? [String] ?? []
        let bioStats = r["biological_statistics"] as? Object
        let plateLayout = r["plate_layout"] as? Object
        return VStack(alignment:.leading,spacing:8) {
            if refsUsed.count > 1 {
                Text(c.t(
                    "多内参几何平均归一化：\(refsUsed.joined(separator: " + "))",
                    "Multi-Reference Geometric Mean Normalization: \(refsUsed.joined(separator: " + "))"
                )).font(.callout.bold()).foregroundStyle(DesignTokens.brandTeal)
            }
            if let plate = plateLayout, num(plate, "mapped_well_count") > 0 {
                QpcrPlateHeatmapView(c: c, m: m, plate: plate)
            }
            Text(c.t("技术重复", "Technical Replicates")).font(.headline)
            rows(r["groups"]) { row in
                c.t(
                    "\(str(row,"sample_id")) / \(str(row,"assay")) · Cq \(decimal(row["mean_cq"], c.lang)) · SD \(decimal(row["sd_cq"], c.lang)) · 检出 \(num(row,"detected_wells"))/\(num(row,"total_wells"))",
                    "\(str(row,"sample_id")) / \(str(row,"assay")) · Cq \(decimal(row["mean_cq"], c.lang)) · SD \(decimal(row["sd_cq"], c.lang)) · Detected \(num(row,"detected_wells"))/\(num(row,"total_wells"))"
                )
            }
            Text(c.t("对照", "Controls")).font(.headline)
            rows(r["controls"]) { row in
                c.t(
                    "\(str(row,"kind")) / \(str(row,"assay")) · 检出 \(num(row,"detected_wells"))/\(num(row,"total_wells")) · \(str(row,"assessment"))",
                    "\(str(row,"kind")) / \(str(row,"assay")) · Detected \(num(row,"detected_wells"))/\(num(row,"total_wells")) · \(str(row,"assessment"))"
                )
            }
            Text(c.t("相对定量", "Relative Quantification")).font(.headline)
            rows(r["comparisons"]) { row in
                c.t(
                    "\(str(row,"sample_id")) / \(str(row,"target_assay")) · ΔΔCq \(decimal(row["delta_delta_cq"], c.lang)) · 倍数 \(decimal(row["fold_change"], c.lang))",
                    "\(str(row,"sample_id")) / \(str(row,"target_assay")) · ΔΔCq \(decimal(row["delta_delta_cq"], c.lang)) · Fold \(decimal(row["fold_change"], c.lang))"
                )
            }
            if let bio = bioStats {
                let gSums = bio["group_summaries"] as? [Object] ?? []
                let contrasts = bio["contrasts"] as? [Object] ?? []
                Divider()
                Text(c.t("生物重复组统计（严格按独立生物样本 n 计算）", "Biological Replicate Statistics (Independent Samples)")).font(.headline)
                rows(gSums) { row in
                    let ci = (row["ci95_delta_cq"] as? [Double]).map { "[\(String(format: "%.2f", $0[0])), \(String(format: "%.2f", $0[1]))]" } ?? "-"
                    return c.t(
                        "\(str(row, "group_name")) / \(str(row, "target_assay")) · 生物重复 n=\(num(row, "n_biological_replicates"))（\(num(row, "total_technical_wells")) 技术孔）· 均值 ΔCq \(decimal(row["mean_delta_cq"], c.lang)) · 95%CI \(ci)",
                        "\(str(row, "group_name")) / \(str(row, "target_assay")) · Bio n=\(num(row, "n_biological_replicates")) (\(num(row, "total_technical_wells")) tech wells) · Mean ΔCq \(decimal(row["mean_delta_cq"], c.lang)) · 95%CI \(ci)"
                    )
                }
                if !contrasts.isEmpty {
                    Text(c.t("组间统计检验（Welch t 检验 + Mann-Whitney U + 95% 置信区间）", "Between-Group Hypothesis Tests (Welch t + Mann-Whitney U + 95% CI)")).font(.headline)
                    rows(contrasts) { row in
                        let fcCI = (row["ci95_fold_change"] as? [Double]).map { "[\(String(format: "%.2f", $0[0])), \(String(format: "%.2f", $0[1]))]" } ?? "-"
                        return c.t(
                            "\(str(row, "treatment_group")) vs \(str(row, "control_group")) (\(str(row, "target_assay")), n=\(num(row, "n_treatment_biological")) vs \(num(row, "n_control_biological"))) · 倍数 \(decimal(row["estimated_fold_change"], c.lang)) 95%CI \(fcCI) · Welch t=\(decimal(row["welch_t_statistic"], c.lang)) (p=\(decimal(row["welch_p_value"], c.lang))) · MW U=\(decimal(row["mann_whitney_u"], c.lang)) (p=\(decimal(row["mann_whitney_p_value"], c.lang)))",
                            "\(str(row, "treatment_group")) vs \(str(row, "control_group")) (\(str(row, "target_assay")), n=\(num(row, "n_treatment_biological")) vs \(num(row, "n_control_biological"))) · Fold \(decimal(row["estimated_fold_change"], c.lang)) 95%CI \(fcCI) · Welch t=\(decimal(row["welch_t_statistic"], c.lang)) (p=\(decimal(row["welch_p_value"], c.lang))) · MW U=\(decimal(row["mann_whitney_u"], c.lang)) (p=\(decimal(row["mann_whitney_p_value"], c.lang)))"
                        )
                    }
                }
            }
            Text(((r["flags"] as? [String] ?? []) + (r["limitations"] as? [String] ?? [])).joined(separator:" · ")).font(.callout).foregroundStyle(.secondary)
        }
    }

    func rows(_ value: Any?, _ describe: @escaping (Object)->String) -> some View {
        let data = value as? [Object] ?? []
        return Group {
            if data.isEmpty { Text(c.t("无", "None")).foregroundStyle(.secondary) }
            else {
                LazyVStack(alignment:.leading,spacing:5) {
                    ForEach(Array(data.enumerated()),id:\.offset) { _,row in
                        let flags = ["flags","warnings","blocking_flags","blocking_reasons"].flatMap { row[$0] as? [String] ?? [] }
                        Text(describe(row)).textSelection(.enabled)
                        if !flags.isEmpty { Text(flags.joined(separator:" · ")).font(.callout).foregroundStyle(DesignTokens.statusWarn) }
                    }
                }
            }
        }
    }

    var melt: some View {
        let curves = m.measurementResult["curves"] as? [Object] ?? []
        let current = curves.indices.contains(m.meltWell) ? curves[m.meltWell] : [:]
        let samples = (current["intervals"] as? [Object] ?? []).compactMap { row -> CGPoint? in
            guard let x = row["midpoint_c"] as? Double, let y = row["negative_slope"] as? Double else { return nil }
            return CGPoint(x:x,y:y)
        }
        let smoothedSamples = (current["smoothed_derivative"] as? [Object] ?? []).compactMap { row -> CGPoint? in
            guard let x = row["temperature_c"] as? Double else { return nil }
            let yKey = (m.measurementResult["baseline_correction_enabled"] as? Bool == true) ? "baseline_corrected_derivative" : "negative_derivative"
            guard let y = row[yKey] as? Double else { return nil }
            return CGPoint(x: x, y: y)
        }
        var plotLines: [SignalLine] = []
        if !samples.isEmpty { plotLines.append(SignalLine(color: .blue.opacity(smoothedSamples.isEmpty ? 1.0 : 0.45), points: samples)) }
        if !smoothedSamples.isEmpty { plotLines.append(SignalLine(color: DesignTokens.statusWarn, points: smoothedSamples)) }
        let theoComp = current["theoretical_comparison"] as? Object
        return VStack(alignment:.leading, spacing: 8) {
            HStack(spacing: 8) {
                Toggle(c.t("SG 平滑导数", "SG Smooth"), isOn: $m.meltEnableSmooth).font(.callout)
                Toggle(c.t("基线校正", "Baseline"), isOn: $m.meltBaseline).font(.callout)
                TextField(c.t("可选：预期扩增子 DNA（理论 Tm 对照）", "Optional: amplicon DNA (theory Tm)"), text: $m.meltExpectedAmplicon)
                    .font(.system(.callout, design: .monospaced))
                Button(c.t("重算", "Re-run")) {
                    c.work(c.t("重算熔解曲线", "Re-analyze melt curve")) { try await c.reanalyzeLastMelt() }
                }.disabled(m.lastMeltRawData == nil || c.busy)
            }
            Picker(c.t("测量孔", "Well"),selection:$m.meltWell) {
                ForEach(Array(curves.enumerated()),id:\.offset) { i,row in Text(str(row,"well_id")).tag(i) }
            }
            if let first = samples.first, let last = samples.last {
                HStack {
                    Text(c.t(
                        "温度 \(decimal(Double(first.x), c.lang))–\(decimal(Double(last.x), c.lang)) °C · 蓝=原始 −ΔF/ΔT" + (smoothedSamples.isEmpty ? "" : " · 橙=SG 平滑导数"),
                        "Temp \(decimal(Double(first.x), c.lang))–\(decimal(Double(last.x), c.lang)) °C · Blue=Raw −dF/dT" + (smoothedSamples.isEmpty ? "" : " · Orange=SG Smoothed")
                    )).font(.callout)
                }
                SignalPlot(lines:plotLines,labels:[],xAxisUnit:"°C").frame(height:186).accessibilityLabel(c.t("熔解曲线负斜率", "Melt curve negative derivative"))
            }
            if let tc = theoComp {
                let ok = tc["within_3c"] as? Bool == true
                Text(c.t(
                    "理论扩增子 Tm 对照：实测主峰 \(decimal(tc["observed_primary_tm_c"], c.lang)) °C vs 理论 \(decimal(tc["predicted_amplicon_tm_c"], c.lang)) °C · ΔTm = \(decimal(tc["delta_tm_c"], c.lang)) °C（\(ok ? "≤3 °C 吻合" : ">3 °C 偏离")）",
                    "Theoretical Amplicon Tm: Observed \(decimal(tc["observed_primary_tm_c"], c.lang)) °C vs Predicted \(decimal(tc["predicted_amplicon_tm_c"], c.lang)) °C · ΔTm = \(decimal(tc["delta_tm_c"], c.lang)) °C (\(ok ? "within ±3 °C" : ">3 °C deviation"))"
                ))
                .font(.callout.bold())
                .foregroundStyle(ok ? DesignTokens.statusPass : DesignTokens.statusWarn)
                .padding(6).background((ok ? DesignTokens.statusPass : DesignTokens.statusWarn).opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
            }
            if let smPeaks = current["smoothed_peaks"] as? [Object], !smPeaks.isEmpty {
                Text(c.t("Savitzky-Golay 平滑观测峰", "Savitzky-Golay Smoothed Peaks")).font(.headline)
                rows(smPeaks) { row in
                    c.t("\(decimal(row["temperature_c"], c.lang)) °C · 峰高 \(decimal(row["height"], c.lang))",
                        "\(decimal(row["temperature_c"], c.lang)) °C · Height \(decimal(row["height"], c.lang))")
                }
            }
            Text(c.t("原始无平滑观测峰", "Raw Unsmoothed Peaks")).font(.headline)
            rows(current["observed_local_peaks"]) { row in
                c.t("\(decimal(row["temperature_c"], c.lang)) °C · 峰高 \(decimal(row["height"], c.lang))",
                    "\(decimal(row["temperature_c"], c.lang)) °C · Height \(decimal(row["height"], c.lang))")
            }
            Text((m.measurementResult["limitations"] as? [String] ?? []).joined(separator:" · ")).font(.callout).foregroundStyle(.secondary)
        }
    }
}
private func decimal(_ value: Any?, _ lang: AppLang) -> String { (value as? Double).map { String(format:"%.3g",$0) } ?? (lang == .en ? "N/A" : "未计算") }
func percentage(_ value: Any?, _ lang: AppLang) -> String { (value as? Double).map { String(format:"%.1f%%",$0 * 100) } ?? (lang == .en ? "Unknown" : "未知") }
private func span(_ value: Any?) -> String { (value as? [Int] ?? []).map(String.init).joined(separator:"–") }

private struct SignalLine { let color: Color; let points: [CGPoint] }
private struct SignalPlot: View {
    let lines: [SignalLine]
    let labels: [(Int,String)]
    var highlightSample: Int? = nil
    var xAxisUnit: String = ""
    var body: some View {
        Canvas { ctx,size in
            let all = lines.flatMap(\.points)
            guard let xmin = all.map(\.x).min(), let xmax = all.map(\.x).max(),
                  let ymin = all.map(\.y).min(), let ymax = all.map(\.y).max() else { return }
            let padTop: CGFloat = labels.isEmpty ? 12 : 23
            let padBot: CGFloat = xAxisUnit.isEmpty ? 12 : 22
            let w = max(1,size.width-24), h = max(1,size.height - padTop - padBot)
            let flatY = abs(ymax - ymin) < 1e-6
            func x(_ v: CGFloat) -> CGFloat {
                xmax > xmin ? 12 + w * (v - xmin) / (xmax - xmin) : 12 + w * 0.5
            }
            func y(_ v:CGFloat)->CGFloat {
                flatY ? (padTop + h * 0.5) : (padTop + h*(ymax-v)/(ymax-ymin))
            }
            for i in 0...4 {
                let k = padTop + h * CGFloat(i)/4
                var grid = Path(); grid.move(to:CGPoint(x:12,y:k)); grid.addLine(to:CGPoint(x:w+12,y:k))
                ctx.stroke(grid,with:.color(.secondary.opacity(0.28)))
            }
            if !xAxisUnit.isEmpty && xmax > xmin {
                let tickCount = 4
                for i in 0...tickCount {
                    let frac = CGFloat(i) / CGFloat(tickCount)
                    let val = xmin + (xmax - xmin) * frac
                    let tx = 12 + w * frac
                    let anchor: UnitPoint = i == 0 ? .leading : (i == tickCount ? .trailing : .center)
                    ctx.draw(
                        Text(String(format: "%.1f%@", Double(val), xAxisUnit))
                            .font(.system(size: 10, design: .monospaced))
                            .foregroundColor(.secondary),
                        at: CGPoint(x: tx, y: size.height - 9),
                        anchor: anchor
                    )
                }
            }
            if let hl = highlightSample, CGFloat(hl) >= xmin, CGFloat(hl) <= xmax {
                let xh = x(CGFloat(hl))
                ctx.fill(Path(CGRect(x: xh - 5, y: padTop - 4, width: 10, height: h + 8)), with: .color(DesignTokens.statusWarn.opacity(0.20)))
                var marker = Path(); marker.move(to: CGPoint(x: xh, y: padTop - 4)); marker.addLine(to: CGPoint(x: xh, y: padTop + h + 4))
                ctx.stroke(marker, with: .color(DesignTokens.statusWarn.opacity(0.95)), style: StrokeStyle(lineWidth: 2, dash: [4, 2]))
            }
            for line in lines {
                guard let pt = line.points.first else { continue }
                if line.points.count == 1 {
                    let dot = CGRect(x: x(pt.x) - 1.6, y: y(pt.y) - 1.6, width: 3.2, height: 3.2)
                    ctx.fill(Path(ellipseIn: dot), with: .color(line.color))
                    continue
                }
                var path = Path(); path.move(to:CGPoint(x:x(pt.x),y:y(pt.y)))
                for pt in line.points.dropFirst() { path.addLine(to:CGPoint(x:x(pt.x),y:y(pt.y))) }
                ctx.stroke(path,with:.color(line.color),lineWidth:1.4)
            }
            var last = -CGFloat.infinity
            let minLabelStep: CGFloat = labels.count > 45 && w < 520 ? 9.5 : 11.5
            let baseFontSize: CGFloat = minLabelStep < 10.5 ? 9.5 : 11.0
            for (offset,label) in labels {
                let xp = x(CGFloat(offset))
                guard xp-last >= minLabelStep else { continue }
                ctx.draw(Text(label).font(.system(size:baseFontSize,design:.monospaced)).foregroundColor(.primary),at:CGPoint(x:xp,y:10))
                last = xp
            }
        }
        .background(DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
    }
}

@MainActor final class SangerAssemblyState: ObservableObject {
    @Published var selectedArchivedIDs: Set<String> = []
    @Published var localAB1Files: [URL] = []
    @Published var enableTrim = true
    @Published var errorCutoff = 0.05
    @Published var archiveLabel = ""
    @Published var linkSelectedPair = false
}

@MainActor struct SangerAssemblyView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var d: PrimerDesignState
    @ObservedObject var m: MeasurementSessionState
    @ObservedObject var s: SangerAssemblyState

    private var archivedSanger: [Object] {
        m.evidence.filter { str($0, "kind") == "sanger" }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("Sanger 多读段自动拼接与构建全长核验", "Sanger Multi-Read Assembly & Construct Verification")).font(.title2.bold())
                Spacer()
                Text(c.t("参考序列：\(str(nav.sequence, "name")) (\(num(nav.sequence, "length")) bp)",
                         "Reference: \(str(nav.sequence, "name")) (\(num(nav.sequence, "length")) bp)")).font(.callout).foregroundStyle(.secondary)
                Button(c.t("关闭", "Close")) { m.showSangerAssembly = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "自动执行 Mott 质量裁剪、正反向自动定向比对、质量加权一致性拼接、0× / 单向 1× / 双向 ≥2× 覆盖区间统计及 CDS 氨基酸变异效应注释。",
                "Performs Mott quality trimming, auto-oriented forward/reverse alignment, quality-weighted consensus calling, 0× / 1× / bidirectional ≥2× coverage tracks, and CDS amino-acid consequence annotation."
            )).font(.callout).foregroundStyle(.secondary)
            InlineErrorBanner(c: c)

            HStack(spacing: 10) {
                Button(c.t("从本机添加多个 .ab1 文件…", "Add Local .ab1 Files…")) {
                    let panel = NSOpenPanel()
                    panel.canChooseDirectories = false
                    panel.allowsMultipleSelection = true
                    if panel.runModal() == .OK {
                        for url in panel.urls where url.pathExtension.lowercased() == "ab1" {
                            if !s.localAB1Files.contains(url) { s.localAB1Files.append(url) }
                        }
                    }
                }
                Button(c.t("清空本地文件", "Clear Local Files")) { s.localAB1Files = [] }.disabled(s.localAB1Files.isEmpty)
                Toggle(c.t("Mott 质量裁剪", "Mott Trimming"), isOn: $s.enableTrim)
                Picker(c.t("裁剪阈值", "Cutoff"), selection: $s.errorCutoff) {
                    Text("Q13 (p=0.05)").tag(0.05)
                    Text("Q20 (p=0.01)").tag(0.01)
                }.frame(width: 174).disabled(!s.enableTrim)
                Spacer()
                Button(c.t("拼接并核验", "Assemble & Verify")) {
                    let ids = Array(s.selectedArchivedIDs).sorted()
                    let files = s.localAB1Files
                    let trim = s.enableTrim, cut = s.errorCutoff
                    c.work(c.t("Sanger 多读段拼接", "Sanger assembly")) {
                        try await c.runSangerAssembly(evidenceIDs: ids, localFiles: files, enableTrim: trim, errorCutoff: cut)
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(c.busy || (s.selectedArchivedIDs.isEmpty && s.localAB1Files.isEmpty))
            }

            HStack(spacing: 8) {
                TextField(c.t("归档名称（可选，如 质粒全长拼接核验）", "Archive label (optional)"), text: $s.archiveLabel).frame(width: 240)
                Toggle(c.t("关联当前候选引物对（供报告嵌入）", "Link selected primer pair (for reports)"), isOn: $s.linkSelectedPair)
                    .disabled(d.selection.isEmpty)
                Spacer()
                Button(c.t("一键归档到项目证据库", "Archive to Project")) {
                    let ids = Array(s.selectedArchivedIDs).sorted()
                    let files = s.localAB1Files
                    let trim = s.enableTrim, cut = s.errorCutoff, lbl = s.archiveLabel, link = s.linkSelectedPair && !d.selection.isEmpty
                    c.work(c.t("归档 Sanger 拼接", "Archive Sanger assembly")) {
                        try await c.archiveSangerAssembly(evidenceIDs: ids, localFiles: files, enableTrim: trim, errorCutoff: cut, label: lbl, linkPair: link)
                    }
                }
                .disabled(c.busy || nav.pid.isEmpty || (s.selectedArchivedIDs.isEmpty && s.localAB1Files.isEmpty))
            }

            HSplitView {
                VStack(alignment: .leading, spacing: 6) {
                    Text(c.t("已归档 AB1（勾选 \(s.selectedArchivedIDs.count) 条）", "Archived AB1 (\(s.selectedArchivedIDs.count) selected)")).font(.headline)
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 4) {
                            if archivedSanger.isEmpty {
                                Text(c.t("当前项目暂无已归档 AB1；也可直接点击上方添加本机 .ab1 文件。",
                                         "No archived AB1 reads in this project; add local .ab1 files above.")).font(.callout).foregroundStyle(.secondary)
                            }
                            ForEach(archivedSanger, id: \.idKey) { row in
                                let id = str(row, "id")
                                Toggle(str(row, "label"), isOn: Binding(
                                    get: { s.selectedArchivedIDs.contains(id) },
                                    set: { if $0 { s.selectedArchivedIDs.insert(id) } else { s.selectedArchivedIDs.remove(id) } }
                                )).toggleStyle(.checkbox)
                            }
                        }
                    }.frame(height: 120).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

                    Text(c.t("本地待拼接 AB1（\(s.localAB1Files.count) 个）", "Local AB1 Files (\(s.localAB1Files.count))")).font(.headline)
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 3) {
                            ForEach(s.localAB1Files, id: \.self) { url in
                                HStack {
                                    Text(url.lastPathComponent).font(.callout).lineLimit(1)
                                    Spacer()
                                    Button("×") { s.localAB1Files.removeAll { $0 == url } }.buttonStyle(.borderless)
                                }
                            }
                        }.padding(4)
                    }.background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                }.frame(minWidth: 220, idealWidth: 255, maxWidth: 320, maxHeight: .infinity, alignment: .topLeading).padding(.trailing, 8).clipped()

                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        if m.sangerAssemblyResult.isEmpty {
                            Text(c.t("选择多条正/反向 AB1 读段并点击“拼接并核验”。", "Select forward/reverse AB1 reads and click Assemble & Verify.")).foregroundStyle(.secondary)
                        } else {
                            SangerAssemblySummaryView(c: c, res: m.sangerAssemblyResult)
                        }
                    }.frame(minWidth: 0, maxWidth: .infinity, alignment: .leading).padding(6)
                }.frame(minWidth: 380, idealWidth: 560, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).layoutPriority(1).clipped()
            }
            Text(c.status).font(.callout).foregroundStyle(.secondary)
        }
        .padding(14)
        .frame(minWidth: 760, idealWidth: 880, minHeight: 560, idealHeight: 620, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }
}

@MainActor struct SangerAssemblySummaryView: View {
    @ObservedObject var c: Client
    let res: Object

    var body: some View {
        let cov = res["coverage_summary"] as? Object ?? [:]
        let intervals = res["coverage_intervals"] as? [Object] ?? []
        let reads = res["reads"] as? [Object] ?? []
        let variants = res["variants"] as? [Object] ?? []
        let refObj = res["reference"] as? Object ?? [:]
        let totalLen = max(1, num(refObj, "length_bp"))

        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "覆盖度总览：已比对 \(num(res, "aligned_read_count"))/\(num(res, "read_count")) 条读段 · ≥1× \(percentage(cov["fraction_covered_1x"], c.lang)) · 双向 ≥2× \(percentage(cov["fraction_bidirectional_2x"], c.lang)) · 平均深度 \(decimal(cov["mean_depth"], c.lang))×",
                "Coverage: \(num(res, "aligned_read_count"))/\(num(res, "read_count")) reads aligned · ≥1× \(percentage(cov["fraction_covered_1x"], c.lang)) · Bidirectional ≥2× \(percentage(cov["fraction_bidirectional_2x"], c.lang)) · Mean depth \(decimal(cov["mean_depth"], c.lang))×"
            )).font(.headline)

            HStack(spacing: 12) {
                Label(c.t("双向 ≥2× (\(num(cov, "bidirectional_2x_plus_bp")) bp)", "Bidirectional ≥2× (\(num(cov, "bidirectional_2x_plus_bp")) bp)"), systemImage: "square.fill").foregroundStyle(DesignTokens.statusPass).font(.callout)
                Label(c.t("单向覆盖 (\(num(cov, "single_strand_bp")) bp)", "Single-strand (\(num(cov, "single_strand_bp")) bp)"), systemImage: "square.fill").foregroundStyle(DesignTokens.statusWarn).font(.callout)
                Label(c.t("未覆盖 0× (\(num(cov, "uncovered_bp")) bp)", "Uncovered 0× (\(num(cov, "uncovered_bp")) bp)"), systemImage: "square.fill").foregroundStyle(DesignTokens.statusError).font(.callout)
            }
            VStack(spacing: 3) {
                Canvas { ctx, size in
                    ctx.fill(Path(CGRect(x: 0, y: 2, width: size.width, height: size.height - 4)), with: .color(Color.secondary.opacity(0.14)))
                    let offset = (refObj["interval"] as? [Int])?.first ?? 0
                    for iv in intervals {
                        let s = num(iv, "start") - offset
                        let e = num(iv, "end") - offset
                        let x1 = CGFloat(Double(s) / Double(totalLen)) * size.width
                        let x2 = CGFloat(Double(e) / Double(totalLen)) * size.width
                        let cls = str(iv, "coverage_class")
                        let color: Color = cls == "bidirectional_2x_plus" ? DesignTokens.statusPass : (cls == "single_strand" ? DesignTokens.statusWarn : DesignTokens.statusError.opacity(0.82))
                        ctx.fill(Path(CGRect(x: x1, y: 2, width: max(1, x2 - x1), height: size.height - 4)), with: .color(color))
                    }
                }.frame(height: 22).clipShape(RoundedRectangle(cornerRadius: 4))
                HStack {
                    Text("0 bp").font(.caption2.monospaced()).foregroundStyle(.secondary)
                    Spacer()
                    Text("\(totalLen) bp").font(.caption2.monospaced()).foregroundStyle(.secondary)
                }
            }

            Text(c.t("读段比对详情", "Read Alignments")).font(.headline)
            ForEach(Array(reads.enumerated()), id: \.offset) { _, r in
                let st = str(r, "status")
                Text(c.t(
                    "\(str(r, "name")) · \(st) · 方向 \(str(r, "orientation").isEmpty ? "—" : str(r, "orientation")) · 裁剪 \(span(r["trimmed_span"])) · 参考 \(span(r["reference_span"])) · 一致率 \(percentage(r["identity_fraction"], c.lang))",
                    "\(str(r, "name")) · \(st) · Dir \(str(r, "orientation").isEmpty ? "—" : str(r, "orientation")) · Trim \(span(r["trimmed_span"])) · Ref \(span(r["reference_span"])) · Id \(percentage(r["identity_fraction"], c.lang))"
                )).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
            }

            Divider()
            Text(c.t(
                "全长一致性变异汇总（共 \(variants.count) 处，其中蛋白改变 \(num(res, "protein_altering_variant_count")) 处）",
                "Consensus Variants (\(variants.count) total, \(num(res, "protein_altering_variant_count")) protein-altering)"
            )).font(.headline)
            if variants.isEmpty {
                Text(c.t("已覆盖区间内未检出与参考构建体不一致的变异。", "No mismatches or indels detected across covered regions.")).foregroundStyle(DesignTokens.statusPass).font(.callout)
            } else {
                ForEach(Array(variants.prefix(100).enumerated()), id: \.offset) { _, v in
                    let effects = (v["cds_effects"] as? [Object] ?? []).map { eff in
                        let aa = (eff["amino_acid_changes"] as? [String] ?? []).joined(separator: ",")
                        return "\(str(eff, "cds_label")):\(str(eff, "consequence"))" + (aa.isEmpty ? "" : "(\(aa))")
                    }.joined(separator: "; ")
                    HStack(alignment: .top) {
                        Text(c.t(
                            "[\(span(v["reference_span"]))] \(str(v, "kind")) \(str(v, "reference_base"))→\(str(v, "consensus_base")) · 深度 \(num(v, "depth")) (F\(num(v, "forward_depth"))/R\(num(v, "reverse_depth"))) · Q\(decimal(v["mean_phred"], c.lang))",
                            "[\(span(v["reference_span"]))] \(str(v, "kind")) \(str(v, "reference_base"))→\(str(v, "consensus_base")) · Depth \(num(v, "depth")) (F\(num(v, "forward_depth"))/R\(num(v, "reverse_depth"))) · Q\(decimal(v["mean_phred"], c.lang))"
                        )).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                        if !effects.isEmpty {
                            Text(effects).font(.callout.bold())
                                .foregroundStyle(effects.contains("silent") ? Color.secondary : Color.red)
                        }
                    }
                }
            }
        }
    }
}

@MainActor struct QpcrPlateHeatmapView: View {
    @ObservedObject var c: Client
    @ObservedObject var m: MeasurementSessionState
    let plate: Object

    private func cqColor(_ cq: Double?, status: String, minCq: Double, maxCq: Double) -> Color {
        if status == "control" { return Color(red: 0.30, green: 0.24, blue: 0.72) }
        if status == "undetermined" || cq == nil { return Color.secondary.opacity(0.22) }
        let span = max(1.0, maxCq - minCq)
        let norm = min(1.0, max(0.0, ((cq ?? minCq) - minCq) / span))
        // Deep high-contrast gradient (>= 5.5:1 against white text across [0, 1])
        let r = 0.09 + 0.62 * norm
        let g = 0.36 + 0.02 * (1.0 - abs(norm - 0.5) * 2.0) - 0.10 * norm
        let b = 0.64 * (1.0 - norm) + 0.06 * norm
        return Color(red: r, green: g, blue: b)
    }

    var body: some View {
        let fmt = str(plate, "plate_format")
        let rowLetters = Array("ABCDEFGHIJKLMNOP")
        let rowCount = min(rowLetters.count, max(8, num(plate, "rows")))
        let colCount = max(12, num(plate, "cols"))
        let wells = plate["wells"] as? [Object] ?? []
        var byCoord: [String: Object] = [:]
        var cqVals: [Double] = []
        for w in wells {
            let wid = str(w, "well_id")
            if byCoord[wid] == nil { byCoord[wid] = w }
            if let v = w["cq"] as? Double { cqVals.append(v) }
        }
        let minCq = cqVals.min() ?? 15.0
        let maxCq = cqVals.max() ?? 35.0
        let cellSize: CGFloat = fmt == "384" ? 18 : 26
        let selectedWell = wells.first { str($0, "well_id") == m.selectedQpcrWellID }

        return VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(c.t("\(fmt) 孔板 Cq / 熔解 / QC 热图",
                         "\(fmt)-Well Plate Cq / Melt / QC Heatmap")).font(.headline)
                Spacer()
                Text(c.t("红框=QC异常 · 紫=对照 · 灰=未检出", "Red ring=QC flag · Purple=Ctrl · Gray=Undet")).font(.subheadline).foregroundStyle(.secondary)
            }
            ScrollView(.horizontal) {
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 2) {
                        Text("").frame(width: 18)
                        ForEach(1...colCount, id: \.self) { col in
                            Text("\(col)").font(.system(size: fmt == "384" ? 8.5 : 10.5, design: .monospaced))
                                .foregroundStyle(.secondary).frame(width: cellSize)
                        }
                    }
                    ForEach(0..<rowCount, id: \.self) { r in
                        let rChar = String(rowLetters[r])
                        HStack(spacing: 2) {
                            Text(rChar).font(.system(size: fmt == "384" ? 9.0 : 11.0, weight: .semibold, design: .monospaced))
                                .foregroundStyle(.secondary).frame(width: 18)
                            ForEach(1...colCount, id: \.self) { col in
                                let wid = "\(rChar)\(col)"
                                let cell = byCoord[wid]
                                let status = cell.map { str($0, "qc_status") } ?? "empty"
                                let cqVal = cell?["cq"] as? Double
                                let isFlagged = (status == "flagged" || status == "warning")
                                let isSelected = (m.selectedQpcrWellID == wid)
                                let wellDescription = cell.map { "\(wid): \(str($0, "sample_id")) / \(str($0, "assay")) · Cq \(decimal($0["cq"], c.lang)) · \(status)" } ?? wid
                                Button {
                                    if cell != nil { m.selectedQpcrWellID = wid }
                                } label: {
                                    ZStack {
                                        Circle()
                                            .fill(cell == nil ? Color.clear : cqColor(cqVal, status: status, minCq: minCq, maxCq: maxCq))
                                            .overlay(
                                                Circle().stroke(
                                                    isSelected ? Color.primary : (status == "flagged" ? Color.red : (status == "warning" ? Color.orange : Color.secondary.opacity(0.35))),
                                                    lineWidth: (isSelected || isFlagged) ? 2.0 : 0.8
                                                )
                                            )
                                        if fmt == "96", let v = cqVal {
                                            Text(String(format: "%.0f", v))
                                                .font(.system(size: 9.5, weight: .bold, design: .monospaced))
                                                .foregroundStyle(status == "undetermined" ? Color.primary : Color.white)
                                        }
                                    }
                                    .frame(width: cellSize, height: cellSize)
                                }
                                .buttonStyle(.plain)
                                .disabled(cell == nil)
                                .accessibilityHidden(cell == nil)
                                .accessibilityLabel(wellDescription)
                                .accessibilityAddTraits(isSelected ? .isSelected : [])
                                .help(wellDescription)
                            }
                        }
                    }
                }
                .padding(6)
            }
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))

            if let sel = selectedWell {
                let peaks = (sel["melt_peaks_c"] as? [Double] ?? []).map { String(format: "%.1f°C", $0) }.joined(separator: ", ")
                let fl = (sel["flags"] as? [String] ?? []).joined(separator: " · ")
                Text(c.t(
                    "孔 \(str(sel, "well_id")) · 样本 \(str(sel, "sample_id")) / \(str(sel, "assay")) (\(str(sel, "kind"))) · Cq \(decimal(sel["cq"], c.lang)) · 熔解峰 \(peaks.isEmpty ? "无" : peaks) · 状态 \(str(sel, "qc_status"))" + (fl.isEmpty ? "" : " · \(fl)"),
                    "Well \(str(sel, "well_id")) · \(str(sel, "sample_id")) / \(str(sel, "assay")) (\(str(sel, "kind"))) · Cq \(decimal(sel["cq"], c.lang)) · Melt \(peaks.isEmpty ? "none" : peaks) · Status \(str(sel, "qc_status"))" + (fl.isEmpty ? "" : " · \(fl)")
                )).font(.system(.callout, design: .monospaced)).foregroundStyle(.primary).textSelection(.enabled)
            }
        }
    }
}

@MainActor final class CrisprEditState: ObservableObject {
    @Published var controlURL: URL? = nil
    @Published var editedURL: URL? = nil
    @Published var guideSequence = ""
    @Published var cutOffset = "3"
    @Published var maxIndel = "15"
    @Published var enableTrim = true
}

@MainActor struct CrisprEditView: View {
    @ObservedObject var c: Client
    @ObservedObject var m: MeasurementSessionState
    @ObservedObject var s: CrisprEditState

    private func pickAB1(_ onPick: (URL) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK, let url = panel.url, url.pathExtension.lowercased() == "ab1" {
            onPick(url)
        }
    }

    var body: some View {
        let res = m.crisprEditResult
        let dist = res["indel_distribution"] as? [Object] ?? []
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("CRISPR Sanger 编辑效率反卷积（离线 ICE / TIDE NNLS）", "CRISPR Sanger Editing Efficiency (Offline ICE / TIDE NNLS)")).font(.title2.bold())
                Spacer()
                Button(c.t("关闭", "Close")) { m.showCrisprEdit = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "输入野生型对照（WT）与编辑样本的 .ab1 测序文件及 20 nt 引导序列，离线执行 Mott 裁剪、上游对齐与非负最小二乘（NNLS）反卷积估算 Indel 分布与移码敲除率（计算预测·未经湿实验验证，建议结合 NGS/单克隆复核）。",
                "Select wild-type control and edited .ab1 traces plus the 20-nt guide spacer for offline Mott trimming, upstream alignment, and NNLS indel deconvolution (validation: untested; confirm by NGS or clone sequencing)."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 8) {
                Button(s.controlURL == nil ? c.t("选择野生型对照 .ab1…", "Choose WT Control .ab1…") : "WT: " + (s.controlURL?.lastPathComponent ?? "")) {
                    pickAB1 { s.controlURL = $0 }
                }
                Button(s.editedURL == nil ? c.t("选择编辑样本 .ab1…", "Choose Edited .ab1…") : c.t("编辑: ", "Edited: ") + (s.editedURL?.lastPathComponent ?? "")) {
                    pickAB1 { s.editedURL = $0 }
                }
                Toggle(c.t("Mott 裁剪", "Mott Trim"), isOn: $s.enableTrim)
            }
            HStack(spacing: 8) {
                Text(c.t("Guide (5′→3′)", "Guide (5′→3′)"))
                TextField(c.t("17–25 nt 靶序列（不含 PAM）", "17–25 nt spacer without PAM"), text: $s.guideSequence)
                    .font(.system(.body, design: .monospaced))
                Text(c.t("切点偏移", "Cut off")); TextField("3", text: $s.cutOffset).frame(width: 34)
                Text(c.t("最大 Indel", "Max Indel")); TextField("15", text: $s.maxIndel).frame(width: 38)
                Button(c.t("反卷积分析", "Analyze Editing")) {
                    guard let ctrl = s.controlURL, let edit = s.editedURL else { return }
                    let g = s.guideSequence, off = Int(s.cutOffset) ?? 3, mx = Int(s.maxIndel) ?? 15, trim = s.enableTrim
                    c.work(c.t("CRISPR Sanger 编辑反卷积", "CRISPR editing deconvolution")) {
                        try await c.runCrisprSangerEdit(controlURL: ctrl, editedURL: edit, guide: g, cutOffset: off, maxIndel: mx, enableTrim: trim)
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(c.busy || s.controlURL == nil || s.editedURL == nil || s.guideSequence.trimmingCharacters(in: .whitespacesAndNewlines).count < 17)
            }

            if !res.isEmpty {
                let eff = (res["editing_efficiency_percent"] as? Double).map { String(format: "%.1f%%", $0) } ?? "-"
                let ko = (res["knockout_frameshift_percent"] as? Double).map { String(format: "%.1f%%", $0) } ?? "-"
                let wt = (res["wild_type_percent"] as? Double).map { String(format: "%.1f%%", $0) } ?? "-"
                let r2 = (res["model_fit_r_squared"] as? Double).map { String(format: "%.3f", $0) } ?? "-"
                HStack(spacing: 10) {
                    VStack(alignment: .leading) {
                        Text(c.t("总编辑效率 (Indel%)", "Editing Efficiency")).font(.callout).foregroundStyle(.secondary)
                        Text(eff).font(.title2.bold()).foregroundStyle(.blue)
                    }.padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    VStack(alignment: .leading) {
                        Text(c.t("移码敲除率 (KO%)", "Frameshift KO%")).font(.callout).foregroundStyle(.secondary)
                        Text(ko).font(.title2.bold()).foregroundStyle(.red)
                    }.padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    VStack(alignment: .leading) {
                        Text(c.t("野生型 (WT%)", "Wild-Type (0 bp)")).font(.callout).foregroundStyle(.secondary)
                        Text(wt).font(.title2.bold()).foregroundStyle(DesignTokens.statusPass)
                    }.padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    VStack(alignment: .leading) {
                        Text(c.t("模型拟合 R²", "Model Fit R²")).font(.callout).foregroundStyle(.secondary)
                        Text(r2).font(.title2.bold()).foregroundStyle(.primary)
                    }.padding(8).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    Spacer()
                }
                Text(c.t(
                    "定向：\(str(res, "edited_orientation")) · 上游基线不一致度 \(decimal(res["upstream_mean_discordance"], c.lang)) · 下游不一致度 \(decimal(res["downstream_mean_discordance"], c.lang)) · 状态 \(str(res, "validation"))",
                    "Orientation: \(str(res, "edited_orientation")) · Upstream discordance \(decimal(res["upstream_mean_discordance"], c.lang)) · Downstream \(decimal(res["downstream_mean_discordance"], c.lang)) · validation: \(str(res, "validation"))"
                )).font(.callout).foregroundStyle(.secondary)

                Text(c.t("Indel 贡献分布（NNLS 分解）", "Indel Contribution Spectrum (NNLS)")).font(.headline)
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 5) {
                        ForEach(Array(dist.enumerated()), id: \.offset) { _, row in
                            let bp = num(row, "indel_bp")
                            let pct = (row["percent"] as? Double) ?? 0.0
                            let isFS = row["is_frameshift"] as? Bool == true
                            let barColor: Color = bp == 0 ? DesignTokens.statusPass : (isFS ? DesignTokens.statusError : .blue)
                            HStack(spacing: 8) {
                                Text(bp == 0 ? "WT (0)" : String(format: "%+d bp", bp))
                                    .font(.system(.callout, design: .monospaced).bold()).frame(width: 74, alignment: .trailing)
                                GeometryReader { geo in
                                    ZStack(alignment: .leading) {
                                        RoundedRectangle(cornerRadius: 3)
                                            .fill(Color.secondary.opacity(0.12))
                                            .frame(height: 15)
                                        if pct > 0.05 {
                                            RoundedRectangle(cornerRadius: 3)
                                                .fill(barColor.opacity(0.85))
                                                .frame(width: max(3, geo.size.width * CGFloat(min(1.0, pct / 100.0))), height: 15)
                                        }
                                    }
                                }.frame(height: 15)
                                Text(String(format: "%.1f%%", pct))
                                    .font(.system(.callout, design: .monospaced)).frame(width: 58, alignment: .trailing)
                                Text(bp == 0 ? "WT" : (isFS ? c.t("移码", "FS") : c.t("整框", "In-frame")))
                                    .font(.subheadline).foregroundStyle(.secondary).frame(width: 62, alignment: .leading)
                            }
                        }
                    }
                    .padding(6)
                }
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                Text(((res["warnings"] as? [String] ?? []) + (res["limitations"] as? [String] ?? [])).joined(separator: " · "))
                    .font(.subheadline).foregroundStyle(.secondary)
            } else {
                ReadableEmptyState(
                    icon: "waveform.path.ecg",
                    title: c.t("尚未运行 CRISPR 编辑效率反卷积", "No CRISPR Editing Analysis Yet"),
                    message: c.t("请选择 WT 对照和编辑样本 .ab1 文件并输入 Guide 序列后点击“反卷积分析”。",
                                 "Choose WT control and edited .ab1 files, enter the guide sequence, and click Analyze Editing.")
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .center)
            }
            Text(c.status).font(.callout).foregroundStyle(.secondary)
        }
        .padding(14)
        .frame(minWidth: 720, idealWidth: 820, minHeight: 520, idealHeight: 560, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }
}
