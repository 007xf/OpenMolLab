import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

@MainActor final class ExperimentPlansState: ObservableObject {
    @Published var plans: [Object] = []
    @Published var projectEvidenceRuns: [Object] = []
    @Published var selectedPlanID: String = ""
    @Published var activePlan: Object = [:]
    @Published var loading: Bool = false
    @Published var editing = false
    fileprivate var listVersion: UInt64 = 0
    fileprivate var detailVersion: UInt64 = 0
    @Published var exporting: Bool = false
    @Published var feedback: String = ""
    @Published var feedbackIsError: Bool = false
    @Published var detailTab: String = "todo"     // "todo" | "protocol"
    @Published var todoFilter: String = "all"     // "all" | "pending" | "done"
    @Published var newTodoTitle: String = ""
    @Published var newTodoPhase: String = "custom"

    func reset() {
        listVersion &+= 1
        detailVersion &+= 1
        editing = false
        plans = []
        projectEvidenceRuns = []
        selectedPlanID = ""
        activePlan = [:]
        loading = false
        exporting = false
        feedback = ""
        feedbackIsError = false
        detailTab = "todo"
        todoFilter = "all"
        newTodoTitle = ""
        newTodoPhase = "custom"
    }
}

extension Client {
    func loadExperimentPlans(selectFirstIfEmpty: Bool = true) async throws {
        guard !pid.isEmpty else {
            plansState.reset()
            return
        }
        guard !plansState.editing else { return }
        let projectID = pid
        plansState.listVersion &+= 1
        let version = plansState.listVersion
        plansState.loading = true
        defer { if version == plansState.listVersion { plansState.loading = false } }
        async let plansReq = api("/projects/" + projectID + "/plans")
        async let evReq = api("/projects/" + projectID + "/evidence-runs?limit=100")
        let res: Object
        do { res = try await plansReq }
        catch {
            guard version == plansState.listVersion, projectID == pid else { return }
            throw error
        }
        let evidence = try? await evReq
        guard version == plansState.listVersion, projectID == pid else { return }
        plansState.projectEvidenceRuns = items(evidence ?? [:])
        let list = items(res)
        plansState.plans = list
        if !plansState.selectedPlanID.isEmpty,
           list.contains(where: { str($0, "plan_id") == plansState.selectedPlanID }) {
            try await openExperimentPlan(id: plansState.selectedPlanID)
        } else if selectFirstIfEmpty, let first = list.first {
            try await openExperimentPlan(id: str(first, "plan_id"))
        } else {
            plansState.detailVersion &+= 1
            plansState.selectedPlanID = ""
            plansState.activePlan = [:]
        }
    }

    func openExperimentPlan(id: String) async throws {
        guard !pid.isEmpty, !id.isEmpty, !plansState.editing else { return }
        let projectID = pid
        plansState.detailVersion &+= 1
        let version = plansState.detailVersion
        if id != plansState.selectedPlanID {
            plansState.activePlan = [:]
            plansState.newTodoTitle = ""
        }
        plansState.selectedPlanID = id
        do {
            let plan = try await api("/projects/" + projectID + "/plans/" + id)
            guard version == plansState.detailVersion, projectID == pid else { return }
            guard str(plan, "plan_id") == id else {
                throw AppError(text: t("返回的方案与所选方案不符。", "The returned plan does not match the selection."))
            }
            plansState.activePlan = plan
        } catch {
            guard version == plansState.detailVersion, projectID == pid else { return }
            throw error
        }
    }

    // Serialize edits: each response is a full snapshot, not a delta to apply out of order.
    private func editPlan(_ id: String, path: String, method: String, body: Object? = nil) async throws -> Object? {
        guard !pid.isEmpty, !id.isEmpty, plansState.selectedPlanID == id, str(plansState.activePlan, "plan_id") == id,
              !plansState.editing, !plansState.loading else { return nil }
        // A same-row refresh can still be in flight; its older snapshot must not undo this edit.
        plansState.detailVersion &+= 1
        let projectID = pid, version = plansState.detailVersion
        plansState.editing = true
        defer { if version == plansState.detailVersion { plansState.editing = false } }
        do {
            let updated = try await api("/projects/" + projectID + "/plans/" + id + path, method, body)
            guard version == plansState.detailVersion, projectID == pid else { return nil }
            if !path.isEmpty && str(updated, "plan_id") != id {
                throw AppError(text: t("返回的方案与所选方案不符。", "The returned plan does not match the selection."))
            }
            return updated
        } catch {
            guard version == plansState.detailVersion, projectID == pid else { return nil }
            throw error
        }
    }

    func deleteExperimentPlan(id: String) async throws {
        guard try await editPlan(id, path: "", method: "DELETE") != nil else { return }
        plansState.feedbackIsError = false
        plansState.feedback = t("已删除实验方案。", "Deleted experiment plan.")
        if plansState.selectedPlanID == id {
            plansState.selectedPlanID = ""
            plansState.activePlan = [:]
        }
        try await loadExperimentPlans(selectFirstIfEmpty: true)
    }

    func exportExperimentPlan(id: String, format: String, suggested: String) async throws {
        guard !pid.isEmpty, !id.isEmpty else { return }
        plansState.exporting = true
        defer { plansState.exporting = false }
        guard try await save("/projects/" + pid + "/plans/" + id + "/export?format=" + format, suggested: suggested) else { return }
        plansState.feedbackIsError = false
        plansState.feedback = t("已导出分发文件（\(format)）。", "Exported protocol (\(format)).")
    }

    func copyExperimentPlanText(id: String, format: String, label: String) async throws {
        guard !pid.isEmpty, !id.isEmpty else { return }
        plansState.exporting = true
        defer { plansState.exporting = false }
        let data = try await raw("/api/v1/projects/" + pid + "/plans/" + id + "/export?format=" + format)
        let text = String(decoding: data, as: UTF8.self)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        plansState.feedbackIsError = false
        plansState.feedback = t("已复制 \(label) 到剪贴板。", "Copied \(label) to clipboard.")
    }

    func previewExperimentPlanInBrowser(id: String, format: String = "html") async throws {
        guard !pid.isEmpty, !id.isEmpty else { return }
        plansState.exporting = true
        defer { plansState.exporting = false }
        let data = try await raw("/api/v1/projects/" + pid + "/plans/" + id + "/export?format=" + format)
        let tempDir = FileManager.default.temporaryDirectory
        let suffix = format == "todo_html" ? "todo" : "plan"
        let fileURL = tempDir.appendingPathComponent("openmollab-\(suffix)-\(id.prefix(12)).html")
        try data.write(to: fileURL, options: .atomic)
        guard NSWorkspace.shared.open(fileURL) else {
            throw AppError(text: t("无法打开打印预览。", "Could not open print preview."))
        }
        plansState.feedbackIsError = false
        plansState.feedback = format == "todo_html"
            ? t("已在系统浏览器打开可打印实验待办清单。", "Opened printable To-Do checklist in browser.")
            : t("已在系统浏览器打开可打印实验方案。", "Opened printable protocol in browser.")
    }

    func printOrSaveExperimentPlanPDF(id: String, format: String, saveAsPDF: Bool, suggested: String) async throws {
        guard !pid.isEmpty, !id.isEmpty else { return }
        plansState.exporting = true
        defer { plansState.exporting = false }

        let htmlData = try await raw("/api/v1/projects/" + pid + "/plans/" + id + "/export?format=" + format)
        let attr = try NSAttributedString(
            data: htmlData,
            options: [
                .documentType: NSAttributedString.DocumentType.html,
                .characterEncoding: String.Encoding.utf8.rawValue,
            ],
            documentAttributes: nil
        )

        let printInfo = (NSPrintInfo.shared.copy() as? NSPrintInfo) ?? NSPrintInfo()
        printInfo.leftMargin = 36
        printInfo.rightMargin = 36
        printInfo.topMargin = 36
        printInfo.bottomMargin = 36
        printInfo.isHorizontallyCentered = false
        printInfo.isVerticallyCentered = false
        printInfo.horizontalPagination = .fit
        printInfo.verticalPagination = .automatic

        let contentW = max(460, printInfo.paperSize.width - printInfo.leftMargin - printInfo.rightMargin)
        let textView = NSTextView(frame: NSRect(x: 0, y: 0, width: contentW, height: 800))
        textView.appearance = NSAppearance(named: .aqua)
        textView.backgroundColor = .white
        textView.drawsBackground = true
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.textContainerInset = NSSize(width: 4, height: 4)
        textView.textContainer?.containerSize = NSSize(width: contentW - 8, height: CGFloat.greatestFiniteMagnitude)
        textView.textContainer?.widthTracksTextView = true
        textView.textStorage?.setAttributedString(attr)
        if let lm = textView.layoutManager, let tc = textView.textContainer {
            lm.ensureLayout(for: tc)
            let used = lm.usedRect(for: tc)
            textView.setFrameSize(NSSize(width: contentW, height: max(200, ceil(used.height) + 24)))
        }

        if saveAsPDF {
            let panel = NSSavePanel()
            panel.allowedContentTypes = [.pdf]
            panel.nameFieldStringValue = suggested
            panel.canCreateDirectories = true
            guard panel.runModal() == .OK, let dest = panel.url else { return }
            printInfo.jobDisposition = .save
            printInfo.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL] = dest
            let op = NSPrintOperation(view: textView, printInfo: printInfo)
            op.showsPrintPanel = false
            op.showsProgressPanel = false
            guard op.run() else {
                throw AppError(text: t("原生 PDF 生成失败，请稍后重试。", "Native PDF export failed."))
            }
            plansState.feedbackIsError = false
            plansState.feedback = t("已直接导出 PDF：\(dest.lastPathComponent)", "Exported native PDF: \(dest.lastPathComponent)")
        } else {
            let op = NSPrintOperation(view: textView, printInfo: printInfo)
            op.showsPrintPanel = true
            op.showsProgressPanel = true
            op.run()
            plansState.feedbackIsError = false
            plansState.feedback = t("已打开系统打印窗口。", "Opened native print dialog.")
        }
    }

    private func syncActivePlanSummary(_ updated: Object) {
        plansState.activePlan = updated
        let updatedID = str(updated, "plan_id")
        if let idx = plansState.plans.firstIndex(where: { str($0, "plan_id") == updatedID }),
           let ts = updated["todo_summary"] as? Object {
            var copy = plansState.plans[idx]
            copy["todo_summary"] = ts
            plansState.plans[idx] = copy
        }
    }

    func togglePlanTodo(planID: String, todoID: String, done: Bool) async throws {
        guard !pid.isEmpty, !planID.isEmpty, !todoID.isEmpty else { return }
        guard let updated = try await editPlan(planID, path: "/todos/" + todoID, method: "PATCH", body: ["done": done]) else { return }
        syncActivePlanSummary(updated)
        plansState.feedbackIsError = false
        plansState.feedback = done ? t("已勾选完成 ✓", "Marked completed ✓") : t("已恢复待办", "Marked pending")
    }

    func linkPlanTodoEvidence(planID: String, todoID: String, evidenceRunID: String?, clearLink: Bool = false) async throws {
        guard !pid.isEmpty, !planID.isEmpty, !todoID.isEmpty else { return }
        var body: Object = [:]
        if clearLink {
            body["clear_evidence_link"] = true
        } else if let evID = evidenceRunID, !evID.isEmpty {
            body["linked_evidence_run_id"] = evID
            body["done"] = true
        }
        guard let updated = try await editPlan(planID, path: "/todos/" + todoID, method: "PATCH", body: body) else { return }
        syncActivePlanSummary(updated)
        plansState.feedbackIsError = false
        plansState.feedback = clearLink
            ? t("已取消关联实测归档。", "Unlinked archived measurement.")
            : t("已关联实测归档并勾选完成 ✓", "Linked measurement archive & marked done ✓")
    }

    func addPlanTodo(planID: String, title: String, phase: String) async throws {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !pid.isEmpty, !planID.isEmpty, !trimmed.isEmpty else { return }
        guard let updated = try await editPlan(planID, path: "/todos", method: "POST", body: [
            "title": trimmed,
            "phase": phase,
        ]) else { return }
        syncActivePlanSummary(updated)
        plansState.newTodoTitle = ""
        plansState.feedbackIsError = false
        plansState.feedback = t("已添加实验待办事项。", "Added experiment to-do item.")
    }

    func deletePlanTodo(planID: String, todoID: String) async throws {
        guard !pid.isEmpty, !planID.isEmpty, !todoID.isEmpty else { return }
        guard let updated = try await editPlan(planID, path: "/todos/" + todoID, method: "DELETE") else { return }
        syncActivePlanSummary(updated)
        plansState.feedbackIsError = false
        plansState.feedback = t("已删除该待办事项。", "Deleted to-do item.")
    }

    func jumpToLinkedSequence(sequenceID: String) async throws {
        guard !pid.isEmpty, !sequenceID.isEmpty else { return }
        if nav.sequences.isEmpty {
            nav.sequences = items(try await api("/projects/" + pid + "/sequences"))
        }
        if let matched = nav.sequences.first(where: { str($0, "id") == sequenceID }) {
            try await selectSequence(matched)
            nav.showExperimentPlans = false
        } else {
            let fetched = try await api("/sequences/" + sequenceID)
            try await selectSequence(fetched)
            nav.showExperimentPlans = false
        }
    }
}

@MainActor struct ExperimentPlansSheetView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: ExperimentPlansState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            headerBar
            InlineErrorBanner(c: c)
            Divider()
            if nav.pid.isEmpty {
                emptyProjectState
            } else {
                HSplitView {
                    PlanListPane(c: c, nav: nav, s: s)
                        .frame(minWidth: 265, idealWidth: 310, maxWidth: 370, maxHeight: .infinity)
                        .clipped()
                    PlanDetailPane(c: c, nav: nav, s: s)
                        .frame(minWidth: 540, maxWidth: .infinity, maxHeight: .infinity)
                        .clipped()
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .disabled(s.editing || s.loading || s.exporting)
            }
            footerStatusBar
        }
        .padding()
        .frame(minWidth: 860, idealWidth: 1120, minHeight: 620, idealHeight: 760, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .onAppear {
            guard !nav.pid.isEmpty else { return }
            Task {
                do { try await c.loadExperimentPlans(selectFirstIfEmpty: true) }
                catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
            }
        }
    }

    private var headerBar: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(c.t("实验方案中心与多格式分发", "Experiment Plans & Multi-Format Distribution"))
                    .font(.title2.bold())
                Text(c.t(
                    "实时读取 AI 命令行（CLI / MCP）与自动流水线生成的全套实验方案（设计 + 湿实验配液 + 缓冲液 + 孔板），一键导出分发包。",
                    "Live view of full end-to-end protocols composed by AI CLI, MCP, or pipelines (design + wet-lab mixes + buffers + plates) with 1-click distribution exports."
                ))
                .font(.callout)
                .foregroundStyle(.secondary)
                .lineLimit(2)
            }
            Spacer(minLength: 8)
            Button {
                Task {
                    do { try await c.loadExperimentPlans(selectFirstIfEmpty: true) }
                    catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                }
            } label: {
                Label(c.t("刷新", "Refresh"), systemImage: "arrow.clockwise")
            }
            .disabled(nav.pid.isEmpty || s.loading || s.editing || s.exporting)

            Button(c.t("关闭", "Close")) { nav.showExperimentPlans = false }
                .keyboardShortcut(.cancelAction)
        }
    }

    private var emptyProjectState: some View {
        VStack(spacing: 10) {
            Spacer()
            Image(systemName: "doc.text.magnifyingglass")
                .font(.system(size: 36))
                .foregroundStyle(.secondary)
            Text(c.t("请先在主界面选择一个项目", "Select a Project First"))
                .font(.title3.bold())
            Text(c.t(
                "AI 通过 tools/openmollab-local plan compose 或 MCP compose_experiment_plan 创建的项目与实验方案会直接保存在本机共享数据库中，刷新工作区（⌘R）即可查看。",
                "Projects and protocols generated via tools/openmollab-local plan compose or MCP compose_experiment_plan are stored in the shared local workspace. Press ⌘R to refresh."
            ))
            .font(.callout)
            .foregroundStyle(.secondary)
            .multilineTextAlignment(.center)
            .frame(maxWidth: 540)
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var footerStatusBar: some View {
        HStack(spacing: 8) {
            if s.loading || s.exporting { ProgressView().controlSize(.small) }
            if !s.feedback.isEmpty {
                Text(s.feedback)
                    .font(.callout)
                    .foregroundStyle(s.feedbackIsError ? DesignTokens.statusWarn : DesignTokens.statusPass)
                    .lineLimit(1)
            } else {
                Text(c.t(
                    "CLI 一键编排示例：tools/openmollab-local plan compose --project-name \"新实验\" --spec recipe.json",
                    "CLI example: tools/openmollab-local plan compose --project-name \"New Lab Plan\" --spec recipe.json"
                ))
                .font(.system(.callout, design: .monospaced))
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .truncationMode(.middle)
                .textSelection(.enabled)
            }
            Spacer()
            Text(c.t("计算预测 · 未经湿实验验证", "validation: untested"))
                .font(.system(.subheadline, design: .monospaced))
                .padding(.horizontal, 8).padding(.vertical, 2.5)
                .background(Color.orange.opacity(0.16), in: Capsule())
        }
        .frame(minHeight: 20)
    }
}

@MainActor private struct PlanListPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: ExperimentPlansState

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(c.t("项目方案（\(s.plans.count)）", "Project Plans (\(s.plans.count))"))
                    .font(.headline)
                Spacer()
                Text(str(nav.project, "name"))
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            if s.plans.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text(c.t("当前项目暂无持久化实验方案。", "No saved experiment plans in this project yet."))
                        .font(.body.bold())
                    Text(c.t(
                        "你可以：\n1. 让 AI 通过命令行 `plan compose` 或 MCP `compose_experiment_plan` 直接生成并写入本项目；\n2. 在「自动流水线」(⌘2) 或命令行 `plan from-pipeline` 将标准流程保存为方案。",
                        "You can:\n1. Ask an AI agent to run CLI `plan compose` or MCP `compose_experiment_plan` directly into this project;\n2. Save any automated pipeline via `plan from-pipeline`."
                    ))
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    Spacer()
                }
                .padding(10)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
            } else {
                List {
                    ForEach(Array(s.plans.enumerated()), id: \.offset) { _, row in
                        let pid = str(row, "plan_id")
                        let isSelected = (pid == s.selectedPlanID)
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 6) {
                                Text(str(row, "title"))
                                    .font(.body.bold())
                                    .lineLimit(2)
                                Spacer(minLength: 4)
                                Text(creatorBadge(str(row, "created_by")))
                                    .font(.system(size: 11, weight: .semibold))
                                    .padding(.horizontal, 6).padding(.vertical, 2)
                                    .background(badgeColor(str(row, "created_by")).opacity(0.18), in: Capsule())
                                    .foregroundStyle(badgeColor(str(row, "created_by")))
                            }
                            HStack(spacing: 6) {
                                Text(c.t(
                                    "\(num(row, "step_count")) 步 · \(num(row, "oligo_count")) 引物 · \(num(row, "reagent_table_count")) 配液",
                                    "\(num(row, "step_count")) steps · \(num(row, "oligo_count")) oligos · \(num(row, "reagent_table_count")) mixes"
                                ))
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                                Spacer(minLength: 2)
                                if let ts = row["todo_summary"] as? Object, num(ts, "total") > 0 {
                                    let doneC = num(ts, "done")
                                    let totC = num(ts, "total")
                                    let allDone = doneC == totC
                                    HStack(spacing: 2) {
                                        Image(systemName: allDone ? "checkmark.circle.fill" : "checkmark.circle")
                                            .font(.system(size: 11))
                                        Text("\(doneC)/\(totC)")
                                            .font(.system(size: 11, weight: .semibold, design: .rounded))
                                    }
                                    .padding(.horizontal, 6).padding(.vertical, 1.5)
                                    .background((allDone ? DesignTokens.statusPass : (doneC > 0 ? DesignTokens.brandTeal : Color.secondary)).opacity(0.14), in: Capsule())
                                    .foregroundStyle(allDone ? DesignTokens.statusPass : (doneC > 0 ? DesignTokens.brandTeal : .secondary))
                                }
                            }
                            Text(String(str(row, "created_at").prefix(19)).replacingOccurrences(of: "T", with: " "))
                                .font(.system(.subheadline, design: .monospaced))
                                .foregroundStyle(.tertiary)
                        }
                        .padding(.vertical, 4)
                        .padding(.horizontal, 5)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(isSelected ? Color.accentColor.opacity(0.14) : Color.clear, in: RoundedRectangle(cornerRadius: 5))
                        .contentShape(Rectangle())
                        .onTapGesture {
                            Task {
                                do { try await c.openExperimentPlan(id: pid) }
                                catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                            }
                        }
                    }
                }
                .listStyle(.bordered)
            }
        }
        .padding(.trailing, 4)
    }

    private func creatorBadge(_ raw: String) -> String {
        switch raw {
        case "ai_cli": return "AI CLI"
        case "mcp": return "MCP"
        case "pipeline": return c.t("流水线", "Pipeline")
        default: return c.t("用户", "User")
        }
    }

    private func badgeColor(_ raw: String) -> Color {
        switch raw {
        case "ai_cli": return DesignTokens.statusInfo
        case "mcp": return DesignTokens.featureResistanceInk
        case "pipeline": return DesignTokens.brandTeal
        default: return .blue
        }
    }
}

@MainActor private struct PlanDetailPane: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: ExperimentPlansState

    var body: some View {
        let plan = s.activePlan
        let planID = str(plan, "plan_id")
        if planID.isEmpty {
            ReadableEmptyState(
                icon: "checklist",
                title: c.t("从左侧选择一个实验方案", "Select an Experiment Plan"),
                message: c.t("选中任一 AI 生成或流水线方案后，即可勾选实验待办清单、查看完整湿实验配液表并一键导出分发。",
                             "Select a plan on the left to check off bench To-Do items, inspect mixes, and export.")
            )
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            let ts = plan["todo_summary"] as? Object ?? [:]
            let doneCnt = num(ts, "done")
            let totCnt = num(ts, "total")
            let todoBadge = totCnt > 0 ? " (\(doneCnt)/\(totCnt))" : ""
            VStack(alignment: .leading, spacing: 10) {
                PlanExportToolbar(c: c, s: s, plan: plan)
                ScrollableStringTabBar(options: [
                    ("todo", c.t("✓ 实验待办清单\(todoBadge)", "✓ Bench To-Do\(todoBadge)")),
                    ("protocol", c.t("完整实验方案与配液表", "Full Protocol & Mixes")),
                ], selection: $s.detailTab)

                if s.detailTab == "todo" {
                    PlanTodoChecklistView(c: c, s: s, plan: plan)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 12) {
                            PlanOverviewCard(c: c, plan: plan)
                            PlanLinkedSequencesSection(c: c, s: s, seqs: plan["linked_sequences"] as? [Object] ?? [])
                            PlanOligosSection(c: c, oligos: plan["oligos"] as? [Object] ?? [])
                            PlanReagentsSection(c: c, tables: plan["reagent_tables"] as? [Object] ?? [])
                            PlanThermocyclerSection(c: c, programs: plan["thermocycler_programs"] as? [Object] ?? [])
                            PlanStepsSection(c: c, steps: plan["steps"] as? [Object] ?? [])
                            PlanChecklistSection(c: c, checks: plan["qc_checklist"] as? [Object] ?? [])
                            let notes = str(plan, "notes")
                            if !notes.isEmpty {
                                GroupBox(c.t("附加备注", "Additional Notes")) {
                                    Text(notes)
                                        .font(.callout)
                                        .textSelection(.enabled)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(4)
                                }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(4)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            .padding(.leading, 6)
        }
    }
}

@MainActor private struct PlanExportToolbar: View {
    @ObservedObject var c: Client
    @ObservedObject var s: ExperimentPlansState
    let plan: Object

    private var planID: String { str(plan, "plan_id") }
    private var slug: String {
        let raw = str(plan, "title").lowercased().map { ch -> Character in
            (ch.isASCII && (ch.isLetter || ch.isNumber || ch == "-")) ? ch : "_"
        }
        let sVal = String(raw).trimmingCharacters(in: CharacterSet(charactersIn: "_"))
        return sVal.isEmpty ? "experiment-plan" : String(sVal.prefix(40))
    }

    var body: some View {
        let hasPlate = !((plan["plate_layouts"] as? [Object]) ?? []).isEmpty
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                Button {
                    Task {
                        do { try await c.exportExperimentPlan(id: planID, format: "zip", suggested: "\(slug)-protocol-pack.zip") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("一键导出完整分发包 (.zip)", "Export Full Pack (.zip)"), systemImage: "archivebox.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(s.exporting)

                Button {
                    Task {
                        do { try await c.printOrSaveExperimentPlanPDF(id: planID, format: "html", saveAsPDF: true, suggested: "\(slug).pdf") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("导出 PDF", "Export PDF"), systemImage: "doc.richtext")
                }
                .disabled(s.exporting)

                Button {
                    Task {
                        do { try await c.printOrSaveExperimentPlanPDF(id: planID, format: "html", saveAsPDF: false, suggested: "\(slug).pdf") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("打印", "Print"), systemImage: "printer")
                }
                .disabled(s.exporting)

                Button(c.t("导出 HTML", "HTML")) {
                    Task {
                        do { try await c.exportExperimentPlan(id: planID, format: "html", suggested: "\(slug).html") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                }.disabled(s.exporting)

                Button(c.t("导出 Markdown", "Markdown")) {
                    Task {
                        do { try await c.exportExperimentPlan(id: planID, format: "markdown", suggested: "\(slug).md") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                }.disabled(s.exporting)

                Menu(c.t("更多分发格式", "More Formats")) {
                    Button(c.t("在浏览器中预览实验方案", "Preview Protocol in Browser")) {
                        Task {
                            do { try await c.previewExperimentPlanInBrowser(id: planID, format: "html") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Divider()
                    Button(c.t("导出美观待办清单 (HTML)…", "Export Printable To-Do (HTML)…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_html", suggested: "\(slug)-todo.html") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出待办清单 Markdown (.md)…", "Export To-Do Markdown (.md)…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_markdown", suggested: "\(slug)-todo.md") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出待办清单 CSV…", "Export To-Do CSV…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_csv", suggested: "\(slug)-todo.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Divider()
                    Button(c.t("导出标准 JSON…", "Export Canonical JSON…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "json", suggested: "\(slug).json") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出引物订购/复溶 CSV…", "Export Oligo Order CSV…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "oligos_csv", suggested: "\(slug)-oligos.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出湿实验配液 CSV…", "Export Reagents CSV…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "reagents_csv", suggested: "\(slug)-reagents.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Divider()
                    Button(c.t("导出 96/384 孔板布局 CSV…", "Export Plate Layout CSV…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "plate_csv", suggested: "\(slug)-plate.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }.disabled(!hasPlate)
                    Button(c.t("导出 Opentrons 移液 CSV…", "Export Opentrons Worklist CSV…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "opentrons_csv", suggested: "\(slug)-opentrons.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }.disabled(!hasPlate)
                    Divider()
                    Button(c.t("复制 Markdown 到剪贴板", "Copy Markdown to Clipboard")) {
                        Task {
                            do { try await c.copyExperimentPlanText(id: planID, format: "markdown", label: "Markdown") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("复制引物表 CSV 到剪贴板", "Copy Oligos CSV to Clipboard")) {
                        Task {
                            do { try await c.copyExperimentPlanText(id: planID, format: "oligos_csv", label: c.t("引物 CSV", "Oligos CSV")) }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                }.disabled(s.exporting)

                Button(role: .destructive) {
                    Task {
                        do { try await c.deleteExperimentPlan(id: planID) }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Image(systemName: "trash")
                }
                .accessibilityLabel(c.t("删除当前实验方案", "Delete this experiment plan"))
                .help(c.t("删除当前实验方案", "Delete this experiment plan"))
            }
            .padding(.vertical, 2)
        }
    }
}

@MainActor private struct PlanOverviewCard: View {
    @ObservedObject var c: Client
    let plan: Object

    var body: some View {
        let warnings = plan["warnings"] as? [String] ?? []
        let tags = plan["tags"] as? [String] ?? []
        VStack(alignment: .leading, spacing: 6) {
            Text(str(plan, "title")).font(.title3.bold()).textSelection(.enabled)
            if !str(plan, "objective").isEmpty {
                Text(str(plan, "objective")).font(.body).textSelection(.enabled)
            }
            if !str(plan, "summary").isEmpty {
                Text(str(plan, "summary")).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
            }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    Text("ID: \(String(str(plan, "plan_id").prefix(12)))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).fixedSize()
                    Text("SHA256: \(String(str(plan, "plan_sha256").prefix(12)))").font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).fixedSize()
                    ForEach(tags.prefix(6), id: \.self) { tag in
                        Text(tag).font(.subheadline).padding(.horizontal, 7).padding(.vertical, 1.5)
                            .background(DesignTokens.brandTealSelection, in: Capsule())
                            .fixedSize()
                    }
                }
            }
            if !warnings.isEmpty {
                Text(c.t("注意事项：", "Warnings: ") + warnings.joined(separator: " · "))
                    .font(.callout)
                    .foregroundStyle(DesignTokens.statusWarn)
                    .textSelection(.enabled)
            }
        }
        .padding(11)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
    }
}

@MainActor private struct PlanLinkedSequencesSection: View {
    @ObservedObject var c: Client
    @ObservedObject var s: ExperimentPlansState
    let seqs: [Object]

    var body: some View {
        if !seqs.isEmpty {
            GroupBox(c.t("关联项目序列与构筑物", "Linked Project Sequences & Constructs")) {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(seqs.enumerated()), id: \.offset) { _, row in
                        HStack(spacing: 8) {
                            Text(str(row, "name")).font(.body.bold())
                            Text("\(num(row, "length_bp")) bp · \(str(row, "topology")) · \(str(row, "role"))")
                                .font(.callout).foregroundStyle(.secondary)
                            Spacer()
                            Button(c.t("在主窗口打开", "Open in Editor")) {
                                Task {
                                    do { try await c.jumpToLinkedSequence(sequenceID: str(row, "sequence_id")) }
                                    catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                                }
                            }.controlSize(.small)
                        }
                        .padding(.vertical, 2)
                    }
                }.padding(4)
            }
        }
    }
}

@MainActor private struct PlanOligosSection: View {
    @ObservedObject var c: Client
    let oligos: [Object]

    var body: some View {
        if !oligos.isEmpty {
            GroupBox(c.t("引物订购与 TE 复溶总表（\(oligos.count) 条）", "Oligo Order & TE Resuspension Table (\(oligos.count))")) {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(oligos.enumerated()), id: \.offset) { _, o in
                        let seq = str(o, "sequence")
                        let tm = (o["tm_c"] as? Double).map { String(format: "Tm %.1f°C", $0) } ?? ""
                        let te = (o["resuspension_buffer_ul"] as? Double).map { String(format: "+%.1f µL TE", $0) } ?? ""
                        HStack(spacing: 8) {
                            Text(str(o, "name")).font(.callout.bold()).frame(width: 134, alignment: .leading).lineLimit(1)
                            Text(seq).font(.system(.callout, design: .monospaced)).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                            Text("\(seq.count) nt").font(.subheadline).foregroundStyle(.secondary).frame(width: 54, alignment: .trailing)
                            if !tm.isEmpty { Text(tm).font(.subheadline).foregroundStyle(DesignTokens.statusInfo).fixedSize() }
                            if !te.isEmpty { Text(te).font(.system(.subheadline, design: .monospaced).bold()).foregroundStyle(.blue).fixedSize() }
                            Button(c.t("复制", "Copy")) {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(seq, forType: .string)
                            }.controlSize(.small).fixedSize()
                        }
                        .padding(.horizontal, 8).padding(.vertical, 4)
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
                    }
                }.padding(4)
            }
        }
    }
}

@MainActor private struct PlanReagentsSection: View {
    @ObservedObject var c: Client
    let tables: [Object]

    var body: some View {
        if !tables.isEmpty {
            GroupBox(c.t("湿实验配液、缓冲液与反应体系（\(tables.count) 组）", "Wet-Lab Master Mixes, Buffers & Solutions (\(tables.count))")) {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(tables.enumerated()), id: \.offset) { _, tbl in
                        let rows = tbl["rows"] as? [Object] ?? []
                        VStack(alignment: .leading, spacing: 5) {
                            Text(str(tbl, "title")).font(.headline).foregroundStyle(.blue)
                            if !str(tbl, "notes").isEmpty {
                                Text(str(tbl, "notes")).font(.callout).foregroundStyle(.secondary)
                            }
                            ForEach(Array(rows.enumerated()), id: \.offset) { _, r in
                                HStack(spacing: 8) {
                                    Text(str(r, "component")).font(.body).frame(maxWidth: .infinity, alignment: .leading)
                                    Text(str(r, "amount")).font(.system(.body, design: .monospaced).bold()).foregroundStyle(.primary)
                                    if !str(r, "final_conc").isEmpty {
                                        Text(str(r, "final_conc")).font(.callout).foregroundStyle(.secondary)
                                    }
                                    if !str(r, "notes").isEmpty {
                                        Text(str(r, "notes")).font(.callout).foregroundStyle(.secondary)
                                    }
                                }
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
                            }
                        }
                    }
                }.padding(4)
            }
        }
    }
}

@MainActor private struct PlanThermocyclerSection: View {
    @ObservedObject var c: Client
    let programs: [Object]

    var body: some View {
        if !programs.isEmpty {
            GroupBox(c.t("PCR 热循环程序（\(programs.count) 套）", "Thermocycler Programs (\(programs.count))")) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(programs.enumerated()), id: \.offset) { _, prog in
                        let steps = prog["steps"] as? [Object] ?? []
                        VStack(alignment: .leading, spacing: 4) {
                            Text(str(prog, "title")).font(.headline).foregroundStyle(.indigo)
                            ForEach(Array(steps.enumerated()), id: \.offset) { _, st in
                                HStack {
                                    Text(str(st, "step")).font(.body).frame(maxWidth: .infinity, alignment: .leading)
                                    let temp = (st["temp_c"] as? Double).map { String(format: "%.1f °C", $0) } ?? "—"
                                    Text(temp).font(.system(.body, design: .monospaced).bold()).frame(width: 82, alignment: .trailing)
                                    Text(st["duration_s"] == nil ? "∞" : "\(num(st, "duration_s")) s")
                                        .font(.system(.body, design: .monospaced)).frame(width: 68, alignment: .trailing)
                                    Text("×\(num(st, "cycles"))").font(.callout).foregroundStyle(.secondary).frame(width: 48, alignment: .trailing)
                                }
                                .padding(.horizontal, 8).padding(.vertical, 3)
                            }
                        }
                    }
                }.padding(4)
            }
        }
    }
}

@MainActor private struct PlanStepsSection: View {
    @ObservedObject var c: Client
    let steps: [Object]

    var body: some View {
        if !steps.isEmpty {
            GroupBox(c.t("分步实验操作流程（\(steps.count) 步）", "Step-by-Step Protocol (\(steps.count) Steps)")) {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(steps.enumerated()), id: \.offset) { _, st in
                        let insts = st["instructions"] as? [String] ?? []
                        let warns = st["warnings"] as? [String] ?? []
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 6) {
                                Text(c.t("步骤 \(num(st, "index"))", "Step \(num(st, "index"))"))
                                    .font(.system(.subheadline, design: .monospaced).bold())
                                    .padding(.horizontal, 7).padding(.vertical, 1.5)
                                    .background(Color.accentColor.opacity(0.16), in: Capsule())
                                Text(str(st, "title")).font(.body.bold())
                                Spacer()
                                Text(str(st, "module")).font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary)
                            }
                            if !str(st, "summary").isEmpty {
                                Text(str(st, "summary")).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                            }
                            ForEach(Array(insts.enumerated()), id: \.offset) { _, line in
                                Text("☐ \(line)").font(.body).textSelection(.enabled)
                            }
                            if !warns.isEmpty {
                                Text("⚠️ " + warns.joined(separator: " · ")).font(.callout).foregroundStyle(DesignTokens.statusWarn)
                            }
                        }
                        .padding(9)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    }
                }.padding(4)
            }
        }
    }
}

@MainActor private struct PlanChecklistSection: View {
    @ObservedObject var c: Client
    let checks: [Object]

    var body: some View {
        if !checks.isEmpty {
            GroupBox(c.t("实验验收 QC 清单", "Experimental QC Acceptance Checklist")) {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(checks.enumerated()), id: \.offset) { _, q in
                        VStack(alignment: .leading, spacing: 3) {
                            Text("☐ \(str(q, "item")) (\(str(q, "target")))").font(.body.bold())
                            Text(str(q, "acceptance_criteria")).font(.callout).foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 3)
                    }
                }.padding(4)
            }
        }
    }
}

// MARK: - Minimalist Interactive Bench To-Do Checklist

@MainActor private struct PlanTodoChecklistView: View {
    @ObservedObject var c: Client
    @ObservedObject var s: ExperimentPlansState
    let plan: Object

    private let phaseOrder = ["prep", "design", "wetlab", "reaction", "verification", "custom"]

    private var planID: String { str(plan, "plan_id") }
    private var slug: String {
        let raw = str(plan, "title").lowercased().map { ch -> Character in
            (ch.isASCII && (ch.isLetter || ch.isNumber || ch == "-")) ? ch : "_"
        }
        let sVal = String(raw).trimmingCharacters(in: CharacterSet(charactersIn: "_"))
        return sVal.isEmpty ? "experiment-plan" : String(sVal.prefix(40))
    }

    private func phaseTitle(_ ph: String) -> String {
        switch ph {
        case "prep": return c.t("准备与引物订购", "Prep & Oligo Orders")
        case "design": return c.t("序列与引物核对", "Sequence & Design Check")
        case "wetlab": return c.t("湿实验配液与加样", "Wet-Lab Mix & Pipetting")
        case "reaction": return c.t("扩增 / 组装 / 孵育", "Amplification & Incubation")
        case "verification": return c.t("电泳与测序验证", "Gel & Sequencing QC")
        default: return c.t("自定义实验待办", "Custom Bench Tasks")
        }
    }

    private func phaseTint(_ ph: String) -> Color {
        switch ph {
        case "prep": return .blue
        case "design": return DesignTokens.statusInfo
        case "wetlab": return DesignTokens.brandTeal
        case "reaction": return DesignTokens.statusWarn
        case "verification": return DesignTokens.statusPass
        default: return .secondary
        }
    }

    var body: some View {
        let allItems = plan["todo_list"] as? [Object] ?? []
        let ts = plan["todo_summary"] as? Object ?? [:]
        let doneCount = num(ts, "done")
        let totalCount = max(allItems.count, num(ts, "total"))
        let pct = totalCount > 0 ? Double(doneCount) / Double(totalCount) : 0.0
        let filtered: [Object] = allItems.filter { it in
            let isDone = it["done"] as? Bool == true
            if s.todoFilter == "pending" { return !isDone }
            if s.todoFilter == "done" { return isDone }
            return true
        }

        VStack(alignment: .leading, spacing: 10) {
            todoProgressHeader(doneCount: doneCount, totalCount: totalCount, pct: pct)
            todoFilterAndExportBar(allCount: allItems.count, doneCount: doneCount)

            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    if filtered.isEmpty {
                        ReadableEmptyState(
                            icon: s.todoFilter == "pending" ? "checkmark.seal.fill" : "checklist",
                            title: s.todoFilter == "pending"
                                ? c.t("全部实验待办已完成！", "All Bench Tasks Completed!")
                                : c.t("当前筛选下暂无待办项", "No To-Do Items in This Filter"),
                            message: s.todoFilter == "pending"
                                ? c.t("所有步骤均已勾选完成，可点击右上角“导出待办清单”留档或打印。", "Every step is checked off. Export or print your completed bench record above.")
                                : c.t("切换“全部”查看所有任务，或在下方添加一条新的实验待办。", "Switch to All or add a custom bench task below."),
                            minHeight: 140
                        )
                    } else {
                        ForEach(phaseOrder, id: \.self) { ph in
                            let grp = filtered.filter { str($0, "phase") == ph }
                            if !grp.isEmpty {
                                phaseCard(phase: ph, items: grp)
                            }
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 2)
                .padding(.trailing, 2)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            addTodoBar
        }
    }

    private func todoProgressHeader(doneCount: Int, totalCount: Int, pct: Double) -> some View {
        let allDone = totalCount > 0 && doneCount == totalCount
        return VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(str(plan, "title"))
                    .font(.headline)
                    .lineLimit(1)
                    .truncationMode(.tail)
                Spacer(minLength: 6)
                HStack(spacing: 4) {
                    Image(systemName: allDone ? "checkmark.circle.fill" : "circle.dashed")
                        .foregroundStyle(allDone ? DesignTokens.statusPass : DesignTokens.brandTeal)
                    Text(allDone
                         ? c.t("全部完成 · \(doneCount)/\(totalCount)", "All Done · \(doneCount)/\(totalCount)")
                         : c.t("已完成 \(doneCount) / \(totalCount) · \(Int((pct * 100).rounded()))%",
                               "\(doneCount) / \(totalCount) done · \(Int((pct * 100).rounded()))%"))
                        .font(.system(.callout, design: .rounded).bold())
                        .foregroundStyle(allDone ? DesignTokens.statusPass : .primary)
                }
                .padding(.horizontal, 9).padding(.vertical, 3)
                .background((allDone ? DesignTokens.statusPass : DesignTokens.brandTeal).opacity(0.12), in: Capsule())
            }

            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.secondary.opacity(0.15))
                    Capsule()
                        .fill(LinearGradient(colors: [.teal, .green], startPoint: .leading, endPoint: .trailing))
                        .frame(width: max(pct > 0 ? 8 : 0, geo.size.width * CGFloat(min(1, max(0, pct)))))
                }
            }
            .frame(height: 7)
        }
        .padding(11)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10))
    }

    private func todoFilterAndExportBar(allCount: Int, doneCount: Int) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                HStack(spacing: 4) {
                    filterPill(id: "all", label: c.t("全部 \(allCount)", "All \(allCount)"))
                    filterPill(id: "pending", label: c.t("待办 \(max(0, allCount - doneCount))", "To Do \(max(0, allCount - doneCount))"))
                    filterPill(id: "done", label: c.t("已完成 \(doneCount)", "Done \(doneCount)"))
                }
                Divider().frame(height: 16)
                Button {
                    Task {
                        do { try await c.printOrSaveExperimentPlanPDF(id: planID, format: "todo_html", saveAsPDF: true, suggested: "\(slug)-todo.pdf") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("导出 PDF", "Export PDF"), systemImage: "doc.richtext")
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(s.exporting)

                Button {
                    Task {
                        do { try await c.printOrSaveExperimentPlanPDF(id: planID, format: "todo_html", saveAsPDF: false, suggested: "\(slug)-todo.pdf") }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("打印", "Print"), systemImage: "printer")
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(s.exporting)

                Menu {
                    Button(c.t("导出美观清单 (HTML)…", "Export Printable Checklist (HTML)…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_html", suggested: "\(slug)-todo.html") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("在浏览器中预览待办清单", "Preview Checklist in Browser")) {
                        Task {
                            do { try await c.previewExperimentPlanInBrowser(id: planID, format: "todo_html") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出任务清单 Markdown (.md)…", "Export Markdown Checklist (.md)…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_markdown", suggested: "\(slug)-todo.md") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Button(c.t("导出清单表格 (CSV)…", "Export Checklist Table (CSV)…")) {
                        Task {
                            do { try await c.exportExperimentPlan(id: planID, format: "todo_csv", suggested: "\(slug)-todo.csv") }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                    Divider()
                    Button(c.t("复制 Markdown 清单到剪贴板", "Copy Markdown Checklist")) {
                        Task {
                            do { try await c.copyExperimentPlanText(id: planID, format: "todo_markdown", label: c.t("待办 Markdown", "To-Do Markdown")) }
                            catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                        }
                    }
                } label: {
                    Label(c.t("导出待办清单", "Export To-Do"), systemImage: "square.and.arrow.up")
                }
                .fixedSize(horizontal: true, vertical: false)
                .disabled(s.exporting)
            }
            .padding(.vertical, 2)
        }
    }

    private func filterPill(id: String, label: String) -> some View {
        let active = (s.todoFilter == id)
        return Button {
            s.todoFilter = id
        } label: {
            Text(label)
                .font(.callout.weight(active ? .semibold : .regular))
                .padding(.horizontal, 10).padding(.vertical, 4.5)
                .foregroundStyle(active ? Color.white : Color.primary)
                .background(active ? DesignTokens.brandTeal : Color.secondary.opacity(0.12), in: Capsule())
        }
        .buttonStyle(.plain)
        .fixedSize()
    }

    private func phaseCard(phase: String, items: [Object]) -> some View {
        let tint = phaseTint(phase)
        let doneIn = items.filter { $0["done"] as? Bool == true }.count
        return VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 6) {
                Circle().fill(tint).frame(width: 8, height: 8)
                Text(phaseTitle(phase)).font(.headline)
                Spacer()
                Text("\(doneIn)/\(items.count)")
                    .font(.system(.callout, design: .rounded).weight(.semibold))
                    .foregroundStyle(.secondary)
            }
            .padding(.bottom, 4)

            ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                if idx > 0 {
                    Divider().opacity(0.35).padding(.leading, 30)
                }
                todoRow(item: item, tint: tint)
            }
        }
        .padding(12)
        .background(.regularMaterial.opacity(0.65), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.primary.opacity(0.06), lineWidth: 0.8))
    }

    private func todoRow(item: Object, tint: Color) -> some View {
        let tid = str(item, "id")
        let done = item["done"] as? Bool == true
        let title = str(item, "title")
        let detail = str(item, "detail")
        let badge = str(item, "badge")
        let linkedEvID = str(item, "linked_evidence_run_id")
        let linkedEvSummary = str(item, "linked_evidence_summary")

        return HStack(alignment: .top, spacing: 10) {
            Button {
                Task {
                    do { try await c.togglePlanTodo(planID: planID, todoID: tid, done: !done) }
                    catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                }
            } label: {
                Image(systemName: done ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 19, weight: done ? .semibold : .regular))
                    .foregroundStyle(done ? DesignTokens.statusPass : Color.secondary.opacity(0.65))
                    .frame(width: 22, height: 22)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(done ? c.t("点击取消勾选", "Mark as pending") : c.t("点击勾选完成", "Mark as completed"))

            VStack(alignment: .leading, spacing: 3) {
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 7) {
                        Text(title)
                            .font(.system(size: 14, weight: done ? .regular : .medium))
                            .strikethrough(done, color: .secondary)
                            .foregroundStyle(done ? .secondary : .primary)
                            .fixedSize(horizontal: false, vertical: true)
                        if !badge.isEmpty {
                            Text(badge)
                                .font(.subheadline.bold())
                                .padding(.horizontal, 7).padding(.vertical, 2)
                                .background(tint.opacity(done ? 0.08 : 0.14), in: Capsule())
                                .foregroundStyle(done ? .secondary : tint)
                                .fixedSize()
                        }
                    }
                    if !detail.isEmpty {
                        Text(detail)
                            .font(.callout)
                            .foregroundStyle(done ? .tertiary : .secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
                .onTapGesture {
                    Task {
                        do { try await c.togglePlanTodo(planID: planID, todoID: tid, done: !done) }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                }

                if !linkedEvID.isEmpty {
                    HStack(spacing: 6) {
                        Button {
                            c.nav.showExperimentPlans = false
                            c.presentSheet { c.meas.showMeasurements = true }
                        } label: {
                            Label(c.t("实测归档：\(linkedEvSummary)", "Evidence: \(linkedEvSummary)"), systemImage: "checkmark.seal.fill")
                                .font(.subheadline.bold())
                                .padding(.horizontal, 7).padding(.vertical, 2)
                                .background(DesignTokens.statusPass.opacity(0.14), in: Capsule())
                                .foregroundStyle(DesignTokens.statusPass)
                        }
                        .buttonStyle(.plain)
                        .help(c.t("打开实测与质控归档面板", "Open Measurements & QC Archive"))

                        Button {
                            Task {
                                do { try await c.linkPlanTodoEvidence(planID: planID, todoID: tid, evidenceRunID: nil, clearLink: true) }
                                catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                            }
                        } label: {
                            Text(c.t("解绑", "Unlink")).font(.subheadline).foregroundStyle(.secondary)
                        }
                        .buttonStyle(.plain)
                    }
                    .padding(.top, 2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            Menu {
                if s.projectEvidenceRuns.isEmpty {
                    Text(c.t("当前项目暂无实测归档", "No archived measurements yet"))
                } else {
                    ForEach(Array(s.projectEvidenceRuns.prefix(15).enumerated()), id: \.offset) { _, ev in
                        let evID = str(ev, "id")
                        let evKind = str(ev, "kind")
                        let evLabel = str(ev, "label").isEmpty ? str(ev, "filename") : str(ev, "label")
                        Button("[\(evKind)] \(evLabel)") {
                            Task {
                                do { try await c.linkPlanTodoEvidence(planID: planID, todoID: tid, evidenceRunID: evID) }
                                catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                            }
                        }
                    }
                }
                Divider()
                Button(c.t("前往实测与质控归档上传…", "Open Measurements & QC…")) {
                    c.nav.showExperimentPlans = false
                    c.presentSheet { c.meas.showMeasurements = true }
                }
            } label: {
                Image(systemName: linkedEvID.isEmpty ? "paperclip" : "checkmark.seal")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(linkedEvID.isEmpty ? Color.secondary.opacity(0.7) : DesignTokens.statusPass)
                    .padding(4)
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .help(c.t("关联实测测序 / qPCR 归档记录", "Link archived measurement run"))

            Button {
                Task {
                    do { try await c.deletePlanTodo(planID: planID, todoID: tid) }
                    catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                }
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.secondary.opacity(0.6))
                    .padding(5)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(c.t("删除该待办项", "Delete to-do item"))
            .help(c.t("删除该待办项", "Delete to-do item"))
        }
        .padding(.vertical, 4)
    }

    private var addTodoBar: some View {
        HStack(spacing: 8) {
            Image(systemName: "plus.circle.fill")
                .foregroundStyle(Color.accentColor)
                .font(.system(size: 16))
            TextField(c.t("添加新的实验待办事项…", "Add a custom bench to-do item…"), text: $s.newTodoTitle)
                .textFieldStyle(.plain)
                .font(.body)
                .onSubmit {
                    Task {
                        do { try await c.addPlanTodo(planID: planID, title: s.newTodoTitle, phase: s.newTodoPhase) }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                }
            Picker(c.t("待办阶段", "Task phase"), selection: $s.newTodoPhase) {
                Text(c.t("准备", "Prep")).tag("prep")
                Text(c.t("配液", "Mix")).tag("wetlab")
                Text(c.t("扩增", "Run")).tag("reaction")
                Text(c.t("验证", "QC")).tag("verification")
                Text(c.t("自定义", "Custom")).tag("custom")
            }
            .labelsHidden()
            .frame(width: 108)

            Button(c.t("添加", "Add")) {
                Task {
                    do { try await c.addPlanTodo(planID: planID, title: s.newTodoTitle, phase: s.newTodoPhase) }
                    catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                }
            }
            .disabled(s.newTodoTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(.horizontal, 10).padding(.vertical, 7)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.primary.opacity(0.08), lineWidth: 0.8))
    }
}
