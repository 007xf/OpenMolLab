import AppKit
import Foundation
import SwiftUI

@MainActor final class EnvironmentSettingsState: ObservableObject {
    @Published var loading = false
    @Published var saving = false
    @Published var env: Object = [:]
    @Published var blastDirInput = ""
    @Published var feedback = ""
    @Published var feedbackIsError = false

    func reset() {
        feedback = ""
        feedbackIsError = false
    }
}

@MainActor extension Client {
    func loadEnvironmentSettings(_ s: EnvironmentSettingsState) async throws {
        s.loading = true
        defer { s.loading = false }
        let res = try await api("/environment")
        s.env = res
        let blast = res["blast"] as? Object ?? [:]
        s.blastDirInput = str(blast, "saved_blast_bin_dir")
    }

    func chooseLocalBlastDirectory(_ s: EnvironmentSettingsState) async throws {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.prompt = t("选择此目录", "Select Folder")
        panel.message = t(
            "请选择包含 blastn 与 makeblastdb 的本地 NCBI BLAST+ bin 目录（不会联网下载）。",
            "Choose a local NCBI BLAST+ bin directory containing blastn and makeblastdb (offline; no download)."
        )
        guard panel.runModal() == .OK, let url = panel.url else { return }
        s.blastDirInput = url.path
        try await saveLocalBlastDirectory(s, dir: url.path)
    }

    func saveLocalBlastDirectory(_ s: EnvironmentSettingsState, dir: String?) async throws {
        s.saving = true
        s.feedback = ""
        s.feedbackIsError = false
        defer { s.saving = false }
        var body: Object = [:]
        if let dir {
            let trimmed = dir.trimmingCharacters(in: .whitespacesAndNewlines)
            body["blast_bin_dir"] = trimmed.isEmpty ? NSNull() : trimmed
        } else {
            body["blast_bin_dir"] = NSNull()
        }
        let res = try await api("/environment/blast", "POST", body)
        if let freshEnv = res["environment"] as? Object {
            s.env = freshEnv
        }
        let blast = res["blast"] as? Object ?? [:]
        s.blastDirInput = str(blast, "saved_blast_bin_dir")
        let ok = (res["available"] as? Bool) == true
        let missing = res["missing_binaries"] as? [String] ?? []
        if dir == nil || (dir?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true) {
            s.feedbackIsError = !ok
            s.feedback = ok
                ? t("已恢复自动探测，BLAST+ \(str(blast, "version")) 可用。", "Reverted to auto-detect; BLAST+ \(str(blast, "version")) is ready.")
                : t("已恢复自动探测，当前未检测到可用的 blastn / makeblastdb。", "Reverted to auto-detect; no matching blastn / makeblastdb found.")
        } else if ok {
            s.feedbackIsError = false
            s.feedback = t(
                "已保存并校验通过：检测到匹配版本 BLAST+ \(str(blast, "version"))（blastn & makeblastdb 均就绪）。",
                "Saved and verified: matching BLAST+ \(str(blast, "version")) (blastn & makeblastdb ready)."
            )
        } else {
            s.feedbackIsError = true
            let missText = missing.isEmpty ? "version mismatch" : missing.joined(separator: ", ")
            s.feedback = t(
                "目录已保存，但未能通过可用性校验（缺失或版本不一致：\(missText)）。请确认选择了 BLAST+ 的 bin 子目录。",
                "Path saved, but validation failed (missing or version mismatch: \(missText)). Ensure you selected the BLAST+ bin folder."
            )
        }
    }
}

@MainActor struct EnvironmentSettingsSheetView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: EnvironmentSettingsState
    @ObservedObject var locale: AppLocale
    @ObservedObject var appearance: AppAppearance = AppAppearance.shared

    var body: some View {
        let py = s.env["python"] as? Object ?? [:]
        let sq = s.env["sqlite"] as? Object ?? [:]
        let p3 = s.env["primer3"] as? Object ?? [:]
        let th = s.env["thermodynamics"] as? Object ?? [:]
        let longFold = th["long_oligo_folding"] as? Object ?? [:]
        let blast = s.env["blast"] as? Object ?? [:]
        let blastTools = blast["tool_versions"] as? Object ?? [:]
        let blastPaths = blast["binary_paths"] as? Object ?? [:]
        let msa = s.env["msa"] as? Object ?? [:]
        let onnx = s.env["crispr_onnx"] as? Object ?? [:]

        let p3Ready = (p3["available"] as? Bool) == true
        let blastReady = (blast["available"] as? Bool) == true
        let msaDefault = str(msa, "default_engine")
        let onnxReady = (onnx["onnx_inference_ready"] as? Bool) == true
        let detectedSys = AppLocale.detectSystemLanguage()

        let languageBinding = Binding<AppLangPreference>(
            get: { locale.preference },
            set: { pref in
                locale.setPreference(pref)
                c.lang = locale.lang
            }
        )

        let appearanceBinding = Binding<AppAppearancePreference>(
            get: { appearance.preference },
            set: { pref in
                appearance.setPreference(pref)
            }
        )

        let detectedAppearanceZh = appearance.systemIsDark ? "深色（夜间）" : "浅色（白天）"
        let detectedAppearanceEn = appearance.systemIsDark ? "Dark" : "Light"

        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.t("设置与本地环境自检", "Settings & Local Environment"))
                        .font(.title2.bold())
                    Text(c.t(
                        "管理界面语言、外观模式、快捷键以及 100% 离线 Python / Primer3 / NCBI BLAST+ 工具链校验。",
                        "Configure interface language, appearance, shortcuts, and 100% offline Python / Primer3 / NCBI BLAST+ diagnostics."
                    ))
                    .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    c.presentSheet { nav.showShortcuts = true }
                } label: {
                    Label(c.t("快捷键", "Shortcuts"), systemImage: "keyboard")
                }.help(c.t("查看全部 macOS 快捷键 (⌘/)", "View all macOS keyboard shortcuts (⌘/)"))
                Button {
                    Task {
                        do { try await c.loadEnvironmentSettings(s) }
                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                    }
                } label: {
                    Label(c.t("重新检测", "Re-check"), systemImage: "arrow.clockwise")
                }.disabled(s.loading || s.saving)
                SheetCloseButton(c.t("关闭", "Close")) { nav.showEnvironmentSettings = false }
            }

            Divider()

            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    // 0. Language Preference (Auto-detect on first launch: Chinese -> zh, non-Chinese -> en)
                    GroupBox(c.t("界面语言 (Language)", "Interface Language")) {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 12) {
                                Text(c.t("显示语言", "Display Language")).font(.headline)
                                Spacer()
                                Picker("", selection: languageBinding) {
                                    ForEach(AppLangPreference.allCases) { pref in
                                        Text(pref.shortTitle(c.lang)).tag(pref)
                                    }
                                }
                                .labelsHidden()
                                .pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill)
                                .fixedSize()
                            }
                            Text(c.t(
                                "首次启动自动检测系统语言（检测到：\(detectedSys == .zh ? "中文" : "非中文 → English")）。中文系统默认使用中文，非中文系统全部默认使用 English；可随时在此切换并实时生效。",
                                "Auto-detects macOS language on first launch (detected: \(detectedSys == .zh ? "Chinese" : "Non-Chinese → English")). Chinese macOS defaults to Chinese; all other languages default to English. Switch anytime here with instant update."
                            ))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        }.padding(4)
                    }

                    // 0b. Appearance Mode (Follow System / Light / Dark)
                    GroupBox(c.t("外观模式 (Appearance)", "Appearance")) {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack(spacing: 12) {
                                HStack(spacing: 6) {
                                    Image(systemName: appearance.preference.systemImage)
                                        .foregroundStyle(DesignTokens.brandTeal)
                                    Text(c.t("界面主题", "Interface Theme")).font(.headline)
                                }
                                Spacer()
                                Picker("", selection: appearanceBinding) {
                                    ForEach(AppAppearancePreference.allCases) { pref in
                                        Text(pref.shortTitle(c.lang)).tag(pref)
                                    }
                                }
                                .labelsHidden()
                                .pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill)
                                .fixedSize()
                            }
                            Text(c.t(
                                "当前 macOS 系统外观：\(detectedAppearanceZh)。可随时在浅色（白天，高对比明亮工作区）、深色（夜间）与跟随系统之间切换；所有主窗口、弹窗与菜单栏即时生效并自动保存。",
                                "Detected macOS appearance: \(detectedAppearanceEn). Switch anytime between Light (high-contrast daytime workspace), Dark, and Follow System — updates all windows, sheets, and menus immediately and persists across launches."
                            ))
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        }.padding(4)
                    }

                    // 1. Runtime & Workspace Summary
                    GroupBox(c.t("应用与工作区", "Application & Workspace")) {
                        VStack(alignment: .leading, spacing: 6) {
                            envRow(
                                icon: "checkmark.seal.fill", color: DesignTokens.statusPass,
                                title: "OpenMolLab",
                                value: "v\(str(s.env, "version")) · " + c.t("完全离线 · 开源自签名分发", "Offline · Zero-Cost Ad-Hoc Signed"),
                                detail: c.t("工作区：", "Workspace: ") + str(s.env, "workspace_dir")
                            )
                            Divider()
                            envRow(
                                icon: "checkmark.circle.fill", color: DesignTokens.statusPass,
                                title: "Python & SQLite",
                                value: "Python \(str(py, "version")) · SQLite \(str(sq, "version")) (schema v\(num(sq, "schema_version")))",
                                detail: str(py, "executable")
                            )
                        }.padding(4)
                    }

                    // 2. Primer3 & Thermodynamics
                    GroupBox(c.t("引物与热力学引擎（内置）", "Primer3 & Thermodynamics (Bundled)")) {
                        VStack(alignment: .leading, spacing: 6) {
                            envRow(
                                icon: p3Ready ? "checkmark.circle.fill" : "xmark.octagon.fill",
                                color: p3Ready ? DesignTokens.statusPass : DesignTokens.statusError,
                                title: "Primer3 Core",
                                value: p3Ready
                                    ? "libprimer3 \(str(p3, "version")) · " + c.t("就绪", "Ready")
                                    : c.t("不可用", "Unavailable"),
                                detail: c.t("长链折叠 (>60 bp)：", "Long-oligo folding (>60 bp): ") + str(longFold, "primary_engine")
                            )
                        }.padding(4)
                    }

                    // 3. NCBI BLAST+ Configuration & Live Validation
                    GroupBox(c.t("本地 NCBI BLAST+ 配置（可选外部工具）", "Local NCBI BLAST+ Configuration (Optional External Tool)")) {
                        VStack(alignment: .leading, spacing: 8) {
                            envRow(
                                icon: blastReady ? "checkmark.circle.fill" : "exclamationmark.triangle.fill",
                                color: blastReady ? DesignTokens.statusPass : DesignTokens.statusWarn,
                                title: "NCBI BLAST+",
                                value: blastReady
                                    ? "BLAST+ \(str(blast, "version")) · " + c.t("可用", "Available")
                                    : c.t("未就绪（仅特异性检索与同源屏蔽需要）", "Not Ready (only needed for specificity & homology masking)"),
                                detail: blastSourceLabel(str(blast, "source"))
                                    + (str(blast, "configured_dir").isEmpty ? "" : " · " + str(blast, "configured_dir"))
                            )
                            .instantTooltip(
                                blastReady
                                ? c.t("本地 NCBI BLAST+ 已就绪，可离线执行特异性筛查与同源屏蔽。", "Local NCBI BLAST+ is ready for offline specificity screening.")
                                : c.t("未检测到 blastn / makeblastdb。如需运行 BLAST 特异性或同源屏蔽，请在下方选择本地 BLAST+ bin 目录。", "blastn / makeblastdb not found. Choose a local BLAST+ bin directory below to enable BLAST specificity."),
                                owner: "env-blast-status"
                            )

                            VStack(alignment: .leading, spacing: 3) {
                                Text("blastn: \(str(blastTools, "blastn").isEmpty ? c.t("未找到", "Not found") : str(blastTools, "blastn"))  \(str(blastPaths, "blastn"))")
                                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
                                Text("makeblastdb: \(str(blastTools, "makeblastdb").isEmpty ? c.t("未找到", "Not found") : str(blastTools, "makeblastdb"))  \(str(blastPaths, "makeblastdb"))")
                                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
                            }

                            Divider()

                            Text(c.t("自定义本地 BLAST+ bin 目录（持久化保存至当前工作区）", "Custom Local BLAST+ bin Directory (Persisted in Current Workspace)"))
                                .font(.callout.bold())
                            HStack(spacing: 8) {
                                TextField(c.t("例如：/Users/.../blast-2.17.0/bin", "e.g. /Users/.../blast-2.17.0/bin"), text: $s.blastDirInput)
                                    .font(.system(.callout, design: .monospaced))
                                Button(c.t("选择目录…", "Browse…")) {
                                    Task {
                                        do { try await c.chooseLocalBlastDirectory(s) }
                                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                                    }
                                }.disabled(s.saving)
                            }
                            HStack(spacing: 8) {
                                Button(c.t("应用并即时校验", "Apply & Verify")) {
                                    Task {
                                        do { try await c.saveLocalBlastDirectory(s, dir: s.blastDirInput) }
                                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                                    }
                                }
                                .buttonStyle(.tealProminent)
                                .disabled(s.saving)

                                Button(c.t("恢复自动探测", "Reset to Auto-Detect")) {
                                    Task {
                                        do { try await c.saveLocalBlastDirectory(s, dir: nil) }
                                        catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
                                    }
                                }.disabled(s.saving)

                                if s.saving { ProgressView().controlSize(.small) }
                                Spacer()
                            }

                            if !s.feedback.isEmpty {
                                Text(s.feedback)
                                    .font(.callout)
                                    .foregroundStyle(s.feedbackIsError ? DesignTokens.statusWarn : DesignTokens.statusPass)
                                    .textSelection(.enabled)
                            }

                            Text(c.t(
                                "提示：请从 NCBI 官方途径自行安装对应架构的 BLAST+（建议 2.17.0+），本应用仅执行本地探测与校验，禁止后台联网下载，且始终强制设置 BLAST_USAGE_REPORT=false。",
                                "Note: Install NCBI BLAST+ (2.17.0+ recommended) manually from NCBI. OpenMolLab only probes local binaries (never downloads automatically) and always sets BLAST_USAGE_REPORT=false."
                            ))
                            .font(.subheadline).foregroundStyle(.secondary)
                        }.padding(4)
                    }

                    // 4. Optional Accelerators (MSA / ONNX)
                    GroupBox(c.t("其他可选本地加速工具（缺失时自动确定性回退）", "Other Optional Local Tools (Deterministic Built-in Fallbacks)")) {
                        VStack(alignment: .leading, spacing: 6) {
                            envRow(
                                icon: "checkmark.circle.fill", color: DesignTokens.statusPass,
                                title: c.t("多序列比对 (MSA)", "Multiple Sequence Alignment"),
                                value: c.t("当前引擎：", "Active engine: ") + msaDefault,
                                detail: c.t("自动探测本地 MAFFT / MUSCLE v5，未安装时回退内置 UPGMA 渐进迭代比对。",
                                            "Auto-detects local MAFFT / MUSCLE v5; falls back to built-in UPGMA progressive+iterative MSA.")
                            )
                            Divider()
                            envRow(
                                icon: onnxReady ? "checkmark.circle.fill" : "info.circle",
                                color: onnxReady ? DesignTokens.statusPass : .secondary,
                                title: "CRISPR ONNX",
                                value: onnxReady
                                    ? c.t("离线 ONNX 推理就绪", "Offline ONNX inference ready")
                                    : c.t("使用内置 Rule Set 2/3 + CFD 确定性模型", "Using built-in deterministic Rule Set 2/3 + CFD"),
                                detail: c.t("可选配置 OPENMOLLAB_CRISPR_ONNX_MODEL 启用自定义离线 ONNX 权重。",
                                            "Optionally configure OPENMOLLAB_CRISPR_ONNX_MODEL for custom offline ONNX weights.")
                            )
                        }.padding(4)
                    }
                }
            }
        }
        .padding()
        .frame(minWidth: 680, idealWidth: 720, minHeight: 600, idealHeight: 660, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .sheetControls()
        .onAppear {
            Task {
                do { try await c.loadEnvironmentSettings(s) }
                catch { s.feedbackIsError = true; s.feedback = error.localizedDescription }
            }
        }
    }

    private func blastSourceLabel(_ src: String) -> String {
        switch src {
        case "workspace_setting": return c.t("来源：工作区已保存目录", "Source: Saved Workspace Setting")
        case "env_var": return c.t("来源：环境变量 OPENMOLLAB_BLAST_BIN_DIR", "Source: Env OPENMOLLAB_BLAST_BIN_DIR")
        case "default_tools_dir": return c.t("来源：本机默认工具目录 (~/.local/share/openmollab-tools)", "Source: Default Tools Dir")
        default: return c.t("来源：系统 PATH", "Source: System PATH")
        }
    }

    private func envRow(icon: String, color: Color, title: String, value: String, detail: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: icon).foregroundStyle(color).frame(width: 18)
            VStack(alignment: .leading, spacing: 2) {
                HStack {
                    Text(title).font(.headline)
                    Spacer()
                    Text(value).font(.callout.bold()).foregroundStyle(color)
                }
                if !detail.isEmpty {
                    Text(detail).font(.subheadline).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
        }
    }
}

@MainActor struct KeyboardShortcutsSheetView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.t("macOS 键盘快捷键", "macOS Keyboard Shortcuts")).font(.title2.bold())
                    Text(c.t("支持标准 macOS 菜单栏快捷键与单键工作台切换。", "Standard macOS menu shortcuts and quick workbench navigation."))
                        .font(.callout).foregroundStyle(.secondary)
                }
                Spacer()
                SheetCloseButton(c.t("关闭", "Close")) { nav.showShortcuts = false }
            }
            Divider()
            ScrollView {
                HStack(alignment: .top, spacing: 14) {
                    VStack(alignment: .leading, spacing: 12) {
                        shortcutGroup(c.t("通用与文件", "General & File"), [
                            ("⌘,", c.t("打开设置（语言、外观与环境）", "Open Settings (Language, Appearance & Env)")),
                            ("⌘N", c.t("新建项目", "New Project")),
                            ("⌘O", c.t("从文件导入序列", "Import Sequence from File")),
                            ("⇧⌘V", c.t("粘贴序列文本", "Paste Sequence")),
                            ("⌘S", c.t("保存当前引物分析报告", "Save Primer Analysis Report")),
                            ("⇧⌘E", c.t("导出当前序列 (GenBank)", "Export Sequence (GenBank)")),
                            ("⌘W / Esc", c.t("关闭当前弹窗或窗口", "Close Active Sheet or Window")),
                            ("⌘H / ⌥⌘H", c.t("隐藏应用 / 隐藏其他", "Hide App / Hide Others")),
                            ("⌘M / ⌘Q", c.t("最小化 / 退出应用", "Minimize / Quit OpenMolLab")),
                        ])
                        shortcutGroup(c.t("编辑与检索", "Edit & Search"), [
                            ("⌘Z / ⇧⌘Z", c.t("撤销 / 重做", "Undo / Redo")),
                            ("⌘X / ⌘C / ⌘V / ⌘A", c.t("剪切 / 复制 / 粘贴 / 全选", "Cut / Copy / Paste / Select All")),
                            ("⌘F", c.t("序列内查找 (DNA / IUPAC / 6框)", "Find in Sequence (DNA / IUPAC / 6-Frame)")),
                            ("⌘K", c.t("跨项目全局检索", "Global Workspace Search")),
                        ])
                    }.frame(maxWidth: .infinity, alignment: .topLeading)

                    VStack(alignment: .leading, spacing: 12) {
                        shortcutGroup(c.t("视图与缩放", "View & Zoom"), [
                            ("⌥⌘S", c.t("显示 / 隐藏左侧项目栏", "Toggle Left Sidebar")),
                            ("⌥⌘I", c.t("显示 / 隐藏右侧分析栏", "Toggle Right Inspector")),
                            ("⌥⌘T", c.t("依次切换分屏、图谱、双链、文本", "Cycle Split, Map, dsDNA and Text")),
                            ("⌘+ / ⌘-", c.t("放大 / 缩小质粒与线性图谱", "Zoom In / Zoom Out Plasmid & Linear Map")),
                            ("⌘0", c.t("图谱恢复实际大小 (1.0×)", "Reset Map Zoom (1.0×)")),
                            ("← / →", c.t("选中特征或位点后，切换上一个 / 下一个", "Step to the Previous / Next Feature or Site")),
                            ("↑ / ↓", c.t("在右侧注释列表里逐条移动", "Move Through the Annotations List")),
                            ("Esc", c.t("取消图谱上的选中", "Clear the Map Selection")),
                            ("⌘R", c.t("刷新当前工作区", "Refresh Workspace")),
                            ("⌃⌘F", c.t("切换全屏模式", "Toggle Full Screen")),
                        ])
                        shortcutGroup(c.t("工作台与设计动作", "Workbenches & Actions"), [
                            ("⌘1", c.t("打开设计工作台", "Open Design Studio")),
                            ("⌘2", c.t("打开自动流水线", "Open Automated Pipelines")),
                            ("⌘3", c.t("打开序列对比 (Diff)", "Open Sequence Diff")),
                            ("⌘4", c.t("打开实验记录与质控", "Open Measurements & QC")),
                            ("⌘5", c.t("打开实验方案中心与分发", "Open Experiment Plans & Export")),
                            ("⌘6", c.t("打开 AI 论文助手", "Open AI Paper Assistant")),
                            ("⌘7", c.t("打开工具目录", "Open Tool Catalog")),
                            ("⇧⌘D", c.t("对当前序列运行引物设计", "Run Primer Design")),
                            ("⇧⌘A", c.t("对当前序列一键自动注释", "Auto-Annotate Sequence")),
                            ("⌘/", c.t("显示本快捷键速查表", "Show Keyboard Shortcuts")),
                        ])
                    }.frame(maxWidth: .infinity, alignment: .topLeading)
                }
            }
        }
        .padding()
        .frame(minWidth: 700, idealWidth: 760, minHeight: 460, idealHeight: 660, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .sheetControls()
    }

    private func shortcutGroup(_ title: String, _ rows: [(String, String)]) -> some View {
        GroupBox(title) {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(rows.enumerated()), id: \.offset) { idx, row in
                    if idx > 0 { Divider() }
                    HStack(spacing: 8) {
                        Text(row.1).font(.callout).lineLimit(2)
                        Spacer(minLength: 8)
                        Text(row.0)
                            .font(.system(.callout, design: .monospaced).bold())
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(.quaternary, in: RoundedRectangle(cornerRadius: 4))
                            .fixedSize(horizontal: true, vertical: false)
                    }
                }
            }.padding(4)
        }
    }
}
