import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers

@MainActor final class PluginWorkbenchState: ObservableObject {
    @Published var manifest: Object = [:]
    @Published var table: Object = [:]
    @Published var pluginFile = ""
    @Published var tableFile = ""
    @Published var result: Object = [:]
    @Published var capabilities: Object = [:]

    func reset() {
        manifest = [:]; table = [:]; result = [:]; pluginFile = ""; tableFile = ""
    }
}

@MainActor struct PluginWorkbenchView: View {
    @ObservedObject var c: Client
    @ObservedObject var state: PluginWorkbenchState

    private func choose(_ plugin: Bool) throws {
        let prompt = plugin
            ? c.t("选择声明式插件 JSON，不是脚本。", "Choose a declarative plugin JSON manifest (not a script).")
            : c.t("选择本次允许插件处理的 JSON 表。不要选含隐私的数据。", "Choose a JSON table for this plugin run. Avoid sensitive private data.")
        guard let url = c.advancedChoose(prompt, types:[.json]) else { return }
        let value = try c.measurementJSON(advancedInput(url,limit:plugin ? 64 * 1024 : 1024 * 1024))
        if plugin { state.manifest = value; state.pluginFile = url.lastPathComponent }
        else { state.table = value; state.tableFile = url.lastPathComponent }
        state.result = [:]
    }

    private func confirmAndRun() async throws {
        let request: Object = ["manifest":state.manifest, "table":state.table]
        let preview = try await c.api("/safe-plugins/preview","POST",request)
        let digest = str(preview,"confirmation_sha256")
        guard !digest.isEmpty else { throw AppError(text: c.t("预览缺少确认摘要。", "Preview missing confirmation digest.")) }
        let alert = NSAlert()
        let pluginName = str(state.manifest,"name").prefix(90)
        alert.messageText = c.t("运行插件「\(pluginName)」？", "Run plugin \"\(pluginName)\"?")
        let columns = (state.table["columns"] as? [String] ?? []).prefix(12).joined(separator: c.t("、", ", "))
        let rowCount = (state.table["rows"] as? [Any] ?? []).count
        alert.informativeText = c.t(
            "仅处理你选中的表格：\(rowCount) 行，列：\(columns)。\n不会访问项目数据库或打开其他文件。\n\n",
            "Processes only the selected table: \(rowCount) rows, columns: \(columns).\nCannot access project databases or open other files.\n\n"
        ) + pretty(preview).prefix(1300)
        alert.addButton(withTitle: c.t("取消", "Cancel"))
        alert.addButton(withTitle: c.t("运行", "Run"))
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        var approved = request
        approved["confirmation_sha256"] = digest
        state.result = try await c.api("/safe-plugins/run","POST",approved)
    }

    private func saveResult() throws {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "OpenMolLab-plugin-result.json"
        panel.allowedContentTypes = [.json]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        try JSONSerialization.data(withJSONObject:state.result,options:[.prettyPrinted,.sortedKeys]).write(to:url,options:.atomic)
    }

    var body: some View {
        VStack(alignment:.leading,spacing:10) {
            HStack { Text(c.t("隔离插件工作台", "Isolated Plugin Workbench")).font(.title2.bold()); Spacer()
                Button(c.t("关闭", "Close")) { c.showPluginWorkbench = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "只接受声明式表格操作，不执行 Python、Shell 或第三方程序。仅使用你选择的输入表，不自动读取项目、不修改正式数据。",
                "Accepts declarative table operations only—never runs Python, shell commands, or external binaries. Operates solely on your selected table without mutating project data."
            )).foregroundStyle(.secondary)
            HStack {
                Button(c.t("选插件 JSON…", "Choose Plugin JSON…")) { c.work(c.t("读取插件", "Load plugin")) { try choose(true) } }
                Text(state.pluginFile.isEmpty ? c.t("未选择", "Not selected") : state.pluginFile).lineLimit(1).frame(maxWidth:.infinity,alignment:.leading)
            }
            HStack {
                Button(c.t("选输入表 JSON…", "Choose Table JSON…")) { c.work(c.t("读取输入表", "Load table")) { try choose(false) } }
                Text(state.tableFile.isEmpty ? c.t("未选择", "Not selected") : state.tableFile).lineLimit(1).frame(maxWidth:.infinity,alignment:.leading)
            }
            HStack {
                Button(c.t("使用合成示例", "Load Synthetic Example")) {
                    state.manifest = ["schema":"openmollab.table-plugin/v1","name":c.t("合成结果示例", "Synthetic QC Example"),
                                "steps":[["op":"select","columns":["sample","cq"]]]]
                    state.table = ["columns":["sample","cq"],"rows":[["A",20.1],["B",21.3]]]
                    state.pluginFile = c.t("示例插件", "Example plugin")
                    state.tableFile = c.t("示例测量表", "Example table")
                    state.result = [:]
                }
                Button(c.t("预览并运行…", "Preview & Run…")) { c.work(c.t("运行声明式插件", "Run declarative plugin")) { try await confirmAndRun() } }.disabled(state.manifest.isEmpty || state.table.isEmpty)
                Button(c.t("导出结果…", "Export Result…")) { c.work(c.t("导出插件结果", "Export plugin result")) { try saveResult() } }.disabled(state.result.isEmpty)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if !state.result.isEmpty {
                        let cols = state.result["columns"] as? [String] ?? []
                        let rows = state.result["rows"] as? [[Any]] ?? []
                        HStack(spacing: 8) {
                            StudioKpiCard(title: c.t("输出行数", "Output Rows"), value: "\(num(state.result, "output_rows"))", tint: .green)
                            StudioKpiCard(title: c.t("列数", "Columns"), value: "\(cols.count)", tint: .blue)
                            Spacer()
                        }
                        if !cols.isEmpty {
                            HStack(spacing: 6) {
                                ForEach(cols, id: \.self) { col in
                                    Text(col).font(.callout.bold()).frame(maxWidth: .infinity, alignment: .leading)
                                }
                            }
                            .padding(.horizontal, 8).padding(.vertical, 5)
                            .background(Color.accentColor.opacity(0.12), in: RoundedRectangle(cornerRadius: 5))
                            ForEach(Array(rows.prefix(50).enumerated()), id: \.offset) { _, row in
                                HStack(spacing: 6) {
                                    ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                        Text(String(describing: cell)).font(.system(.callout, design: .monospaced))
                                            .frame(maxWidth: .infinity, alignment: .leading).lineLimit(1)
                                    }
                                }
                                .padding(.horizontal, 8).padding(.vertical, 4)
                                .background(.background.opacity(0.6), in: RoundedRectangle(cornerRadius: 4))
                            }
                        }
                    } else if !state.capabilities.isEmpty {
                        let ops = state.capabilities["operations"] as? [String] ?? []
                        Text(c.t("支持的声明式安全表操作", "Supported Declarative Table Operations"))
                            .font(.headline)
                        if !ops.isEmpty {
                            HStack(spacing: 6) {
                                ForEach(ops, id: \.self) { op in
                                    Text(op).font(.callout.bold())
                                        .padding(.horizontal, 8).padding(.vertical, 3)
                                        .background(Color.indigo.opacity(0.14), in: Capsule())
                                        .foregroundStyle(.indigo)
                                }
                                Spacer()
                            }
                        }
                        Text(c.t("点击上方“使用合成示例”快速体验，或导入本地插件 JSON 与数据表 JSON 后点击“预览并运行…”。",
                                 "Click Load Synthetic Example above, or choose your plugin manifest and table JSON, then click Preview & Run."))
                            .font(.callout).foregroundStyle(.secondary)
                    } else {
                        ReadableEmptyState(
                            icon: "puzzlepiece.extension",
                            title: c.t("正在读取安全插件能力…", "Loading Plugin Capabilities…"),
                            message: c.t("可点击“使用合成示例”测试只读隔离表格处理。", "Click Load Synthetic Example to test isolated table processing.")
                        )
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(8)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.regularMaterial.opacity(0.45), in: RoundedRectangle(cornerRadius: 6))

            if !state.result.isEmpty || !state.capabilities.isEmpty {
                RawJSONDisclosure(c: c, rawText: pretty(state.result.isEmpty ? state.capabilities : state.result))
            }
            Text(c.status).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
        }.padding(14).frame(minWidth: 660, idealWidth: 740, minHeight: 420, idealHeight: 460, alignment: .topLeading)
            .background(DesignTokens.windowBackground)
            .tint(DesignTokens.brandTeal)
            .clipped()
        .onAppear { c.work(c.t("读取插件能力", "Load plugin capabilities")) { state.capabilities = try await c.api("/safe-plugins/capabilities") } }
    }
}
