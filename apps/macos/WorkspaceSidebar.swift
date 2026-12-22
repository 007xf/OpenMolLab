import SwiftUI

/// Long construct names carry a parenthetical note; the window shows the short name large and the note small.
struct SequenceTitle {
    let short: String
    let note: String

    init(_ name: String) {
        if let open = name.range(of: " ("), name.hasSuffix(")") {
            short = String(name[..<open.lowerBound])
            note = String(name[open.upperBound...].dropLast())
        } else {
            short = name
            note = ""
        }
    }
}

// MARK: - Import menu (shared by the sidebar and the empty start page)

@MainActor struct ViewerExampleButton: View {
    @ObservedObject var c: Client
    let example: ViewerExample

    var body: some View {
        Button {
            c.work(c.t("载入图谱示例", "Load map example")) { try await c.importViewerExample(example) }
        } label: {
            Text(example.title(c.lang)).lineLimit(1)
        }
        .help(example == .dna
              ? c.t("合成示例，展示重叠标注和反向区段。", "Synthetic example with overlapping and reverse annotations.")
              : c.t("只读的合成 mRNA 示例，展示分段标注。", "Read-only synthetic mRNA example with labelled segments."))
    }
}

@MainActor struct ImportMenuItems: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        Menu(c.t("从文件导入… (⌘O)", "Import from File… (⌘O)")) {
            formatButton("FASTA (.fa / .fasta)", tag: "fasta")
            formatButton("GenBank (.gb / .gbk)", tag: "genbank")
            formatButton("EMBL (.embl)", tag: "embl")
            formatButton("SnapGene (.dna)", tag: "snapgene")
            formatButton("GFF3 (.gff3)", tag: "gff3")
            formatButton(c.t("DNA 纯文本 (.txt)", "Raw DNA (.txt)"), tag: "raw")
        }
        Button(c.t("粘贴序列文本… (⇧⌘V)", "Paste Sequence Text… (⇧⌘V)")) {
            if nav.format == "snapgene" { nav.format = "fasta" }
            c.openSheet(.paste)
        }
        Divider()
        Button(c.t("论文 PDF 或论文包…", "PDF or Paper Pack…")) {
            c.showPaperReader()
            if nav.showPaperAssistant { c.paperState.choose() }
        }
        Menu(c.t("示例模板", "Example Templates")) {
            ForEach(ViewerExample.allCases, id: \.self) { example in
                ViewerExampleButton(c: c, example: example)
            }
        }
        Menu(c.t("内置参考转录本", "Built-in Transcripts")) {
            ForEach(Array(nav.catalog.enumerated()), id: \.offset) { _, row in
                Button(str(row, "name") + " · " + str(row, "accession")) {
                    c.work(c.t("导入内置参考", "Import reference")) { try await c.importCatalog(row) }
                }
            }
        }.disabled(nav.catalog.isEmpty)
        Menu(c.t("经典基础载体", "Classic Vectors")) {
            ForEach(Array(nav.presetVectors.enumerated()), id: \.offset) { _, row in
                Button(c.shortVectorLabel(row) + " (\(SequenceFormatting.formattedLength(num(row, "length_bp"))) bp)") {
                    c.work(c.t("导入经典载体", "Import preset vector")) { try await c.importPresetVector(row) }
                }
            }
        }.disabled(nav.presetVectors.isEmpty)
    }

    private func formatButton(_ label: String, tag: String) -> some View {
        Button(label) {
            nav.format = tag
            c.work(c.t("导入序列", "Import sequence")) { try await c.importFile(tag) }
        }
    }
}

// MARK: - Source list

@MainActor struct WorkspaceSidebar: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    private enum Row: Hashable {
        case project(String)
        case sequence(String)
    }

    private var selection: Binding<Row?> {
        Binding(
            get: {
                if !nav.sid.isEmpty { return .sequence(nav.sid) }
                return nav.pid.isEmpty ? nil : .project(nav.pid)
            },
            set: { row in
                switch row {
                case .project(let id): openProject(id)
                case .sequence(let id): openSequence(id)
                case nil: break
                }
            }
        )
    }

    private func openProject(_ id: String) {
        // The open project's row only unfolds: reloading it would discard the current candidates.
        if id == nav.pid {
            nav.collapsedProjectID = ""
            return
        }
        guard let project = nav.projects.first(where: { $0.idKey == id }) else { return }
        nav.collapsedProjectID = ""
        c.work(c.t("读取项目", "Open project")) { try await c.selectProject(project) }
    }

    private func openSequence(_ id: String) {
        guard id != nav.sid, let row = nav.sequences.first(where: { $0.idKey == id }) else { return }
        c.work(c.t("打开序列", "Open sequence")) { try await c.selectSequence(row) }
    }

    private func isExpanded(_ id: String) -> Binding<Bool> {
        Binding(
            get: { id == nav.pid && nav.collapsedProjectID != id },
            set: { open in
                if id != nav.pid {
                    if open { openProject(id) }
                } else {
                    nav.collapsedProjectID = open ? "" : id
                }
            }
        )
    }

    var body: some View {
        List(selection: selection) {
            Section {
                if nav.projects.isEmpty {
                    hint(c.t("还没有项目。点右上角的加号新建，或直接从下方导入，会自动建好项目。",
                             "No projects yet. Use the plus button above, or import below to create one automatically."))
                }
                ForEach(nav.projects, id: \.idKey) { project in
                    DisclosureGroup(isExpanded: isExpanded(project.idKey)) {
                        if project.idKey == nav.pid {
                            if nav.sequences.isEmpty {
                                hint(c.t("这个项目还没有序列。", "This project has no sequences yet."))
                            }
                            ForEach(nav.sequences, id: \.idKey) { sequenceRow($0) }
                        }
                    } label: {
                        projectRow(project)
                    }
                    .tag(Row.project(project.idKey))
                }
            } header: {
                HStack {
                    Text(c.t("项目", "Projects"))
                    Spacer()
                    Button {
                        nav.newProjectModalName = ""
                        c.openSheet(.newProject)
                    } label: {
                        Image(systemName: "plus")
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel(c.t("新建项目", "New project"))
                    .help(c.t("新建项目 (⌘N)", "New Project (⌘N)"))
                }
                .padding(.trailing, 14)
            }
            .collapsible(false)
        }
        .listStyle(.sidebar)
        .safeAreaInset(edge: .bottom, spacing: 0) {
            HStack {
                Menu {
                    ImportMenuItems(c: c, nav: nav)
                } label: {
                    Label(c.t("导入", "Import"), systemImage: "plus")
                }
                .menuStyle(.button)
                .buttonStyle(.bordered)
                .controlSize(.large)
                .fixedSize()
                .help(c.t("导入序列文件、粘贴文本或载入内置载体（无项目时自动创建默认项目）",
                          "Import sequence files, pasted text, or preset vectors (auto-creates a project if needed)"))
                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
        }
    }

    private func hint(_ text: String) -> some View {
        Text(text)
            .font(.callout)
            .foregroundStyle(.secondary)
            .lineLimit(nil)
            .fixedSize(horizontal: false, vertical: true)
            .selectionDisabled()
    }

    private func projectRow(_ project: Object) -> some View {
        Label {
            Text(str(project, "name")).lineLimit(1).truncationMode(.tail)
        } icon: {
            Image(systemName: "folder").foregroundStyle(.secondary)
        }
        .badge(project.idKey == nav.pid ? nav.sequences.count : 0)
        .help(str(project, "name"))
    }

    private func sequenceRow(_ row: Object) -> some View {
        let circular = str(row, "topology") == "circular"
        let length = SequenceFormatting.formattedLength(num(row, "length"))
        return Label {
            HStack(spacing: 6) {
                // Constructs often share a prefix and differ only at the end.
                Text(SequenceTitle(str(row, "name")).short).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 4)
                Text(length).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
        } icon: {
            Image(systemName: circular ? "circle" : "arrow.left.and.right")
                .foregroundStyle(.secondary)
                .accessibilityLabel(circular ? c.t("环状", "Circular") : c.t("线性", "Linear"))
        }
        .tag(Row.sequence(row.idKey))
        .help(str(row, "name"))
    }
}
