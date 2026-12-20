import AppKit
import PDFKit
import SwiftUI

@MainActor struct PaperAssistantView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var s: PaperAssistantState

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            InlineErrorBanner(c: c)
            if let preview = s.preview {
                PaperPromptPreview(s: s, request: preview)
            } else {
                content
            }
            Divider()
            footer
        }
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .frame(minWidth: 890, idealWidth: 1120, minHeight: 560, idealHeight: 730)
        .onChange(of: s.loading || s.scanningPacks || s.preview != nil) { _, blocked in
            if !blocked && nav.showPaperAssistant {
                c.receivePendingCatalogs()
                s.resumePicker()
            }
        }
        .onChange(of: c.lang) { _, _ in c.showPaperReader() }
        .onChange(of: c.pid) { _, _ in c.showPaperReader() }
        .onAppear {
            c.receivePendingCatalogs()
            s.resumePicker()
        }
        .onDisappear { s.preview = nil; s.cancelPicker() }
    }

    @ViewBuilder private var content: some View {
        switch s.section {
        case .catalog:
            filingBar
            if s.openedPackID == PaperCatalog.digest, let catalog = s.catalog {
                PaperCatalogPanel(s: s, book: catalog)
            } else {
                PaperShelf(s: s)
            }
        case .pdf:
            if !s.records.isEmpty { filingBar }
            PaperReaderPanel(s: s)
        case .notes:
            if !s.notes.isEmpty { filingBar }
            PaperNotesPanel(s: s)
        case .literature:
            LiteratureView(s: s.literature, lang: s.lang, addPack: { s.importPack($0) })
        }
    }

    @ViewBuilder private var filingBar: some View {
        HStack(spacing: 12) {
            if s.section == .catalog && s.openedPackID != nil {
                Button { s.showShelf() } label: {
                    Label(s.t("论文库", "Library"), systemImage: "chevron.left")
                }.fixedSize()
            }
            PaperFilingFilterBar(filing: s.filing, lang: s.lang)
            Spacer(minLength: 0)
            if s.section == .catalog && s.openedPackID == nil {
                Button { s.reloadShelf() } label: { Image(systemName: "arrow.clockwise") }
                    .disabled(s.scanningPacks || s.loading)
                    .help(s.t("重新读取本机论文库", "Reload local library"))
                    .accessibilityLabel(s.t("重新读取本机论文库", "Reload local library"))
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .background(DesignTokens.chromeBackground)
        Divider()
    }

    private var header: some View {
        HStack(spacing: 9) {
            VStack(alignment: .leading, spacing: 3) {
                Label(s.t("AI 论文助手", "AI Paper Assistant"), systemImage: "books.vertical.fill")
                    .font(.headline).foregroundStyle(DesignTokens.brandTealInk)
                Text(nav.pid.isEmpty ? s.t("本地收件箱", "Local inbox") : str(nav.project, "name"))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }.frame(minWidth: 118, maxWidth: 190, alignment: .leading)
            Picker(s.t("视图", "View"), selection: $s.section) {
                ForEach(PaperSection.allCases) { section in Text(section.title(s.lang)).tag(section) }
            }.pickerStyle(.segmented).labelsHidden().fixedSize().disabled(s.preview != nil)
            Spacer(minLength: 3)
            Picker(s.t("语言", "Language"), selection: $s.lang) {
                Text("中文").tag(AppLang.zh)
                Text("EN").tag(AppLang.en)
            }.pickerStyle(.segmented).labelsHidden().fixedSize().disabled(s.preview != nil)
            Button { s.choose() } label: {
                Label(s.t("导入…", "Import…"), systemImage: "square.and.arrow.down")
            }.buttonStyle(TealTintedButtonStyle()).disabled(s.loading || s.preview != nil || s.scanningPacks)
            .help(s.t("导入 PDF 或 .omlpapers 论文包", "Import a PDF or .omlpapers paper pack"))
            Button(s.t("关闭", "Close")) { nav.showPaperAssistant = false }
                .keyboardShortcut(.cancelAction)
        }
        .padding(.horizontal, 16).padding(.vertical, 13)
        .background(DesignTokens.chromeBackground)
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 6) {
            if s.catalogProblem, let library = s.library {
                HStack {
                    Label(s.t("本机的 Anthropic 猜想包损坏。先将原件移到库外，再导入完整文件。",
                              "The saved Anthropic pack is damaged. Move it out of the library and import a fresh copy."),
                          systemImage: "exclamationmark.triangle")
                    Spacer()
                    Button(s.t("在访达中查看", "Show in Finder")) {
                        NSWorkspace.shared.activateFileViewerSelecting([library.base.appendingPathComponent("genome-gazing.omlpapers")])
                    }
                }
            }
            if s.skippedDocuments + s.skippedNotes + s.skippedPacks > 0 {
                HStack(spacing: 10) {
                    Label(s.t("跳过 \(s.skippedDocuments) 份 PDF、\(s.skippedPacks) 个论文包和 \(s.skippedNotes) 条笔记。原文件已保留。",
                              "Skipped \(s.skippedDocuments) PDFs, \(s.skippedPacks) paper packs and \(s.skippedNotes) notes. Originals are unchanged."),
                          systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    if let library = s.library {
                        Spacer(minLength: 4)
                        Button(s.t("在访达中查看", "Show in Finder")) {
                            var folders: [URL] = []
                            if s.skippedDocuments > 0 { folders.append(library.documents) }
                            if s.skippedPacks > 0 { folders.append(library.scope.appendingPathComponent("packs")) }
                            if s.skippedNotes > 0 { folders.append(library.notes) }
                            NSWorkspace.shared.activateFileViewerSelecting(folders)
                        }.fixedSize()
                        if s.skippedDocuments > 0 {
                            Button(s.t("重新导入原 PDF…", "Reimport original PDF…")) { s.choose() }
                                .fixedSize().disabled(s.loading || s.preview != nil)
                        }
                    }
                }
            }
            if s.unqueuedCatalogCount > 0 {
                HStack {
                    Label(s.t("\(s.unqueuedCatalogCount) 个论文包未加入队列，请分批重试。",
                              "\(s.unqueuedCatalogCount) paper packs were not queued. Try smaller batches."),
                          systemImage: "exclamationmark.triangle")
                    Spacer()
                    Button { s.dismissUnqueuedCatalogs() } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(s.t("关闭队列提示", "Dismiss queue notice"))
                }
            }
            HStack(spacing: 8) {
                if s.loading {
                    ProgressView().controlSize(.small)
                    Text(s.t("正在读取论文…", "Opening paper…"))
                } else if let error = s.error {
                    Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(DesignTokens.statusError)
                    Text(error.message(s.lang)).foregroundStyle(DesignTokens.statusError).textSelection(.enabled)
                } else if let message = s.message {
                    Image(systemName: "checkmark.circle.fill").foregroundStyle(DesignTokens.brandTeal)
                    Text(s.t(message.0, message.1))
                } else if s.section == .literature {
                    Image(systemName: "lock.shield")
                    Text(s.t("论文和笔记保留在本机", "Your PDFs and notes stay on this Mac"))
                } else {
                    Image(systemName: "lock.shield")
                    Text(s.t("本地阅读 · 提示词可预览并复制", "Local reading · Preview and copy a prompt"))
                }
                Spacer(minLength: 6)
                if s.error != nil || s.message != nil {
                    Button { s.error = nil; s.message = nil } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(s.t("关闭提示", "Dismiss"))
                }
                Text(s.t("\(s.notes.count) 条笔记", s.notes.count == 1 ? "1 note" : "\(s.notes.count) notes")).monospacedDigit()
            }
        }.font(.callout).foregroundStyle(.secondary).padding(.horizontal, 16).padding(.vertical, 9)
    }
}

@MainActor private struct PaperCatalogPanel: View {
    @ObservedObject var s: PaperAssistantState
    let book: PaperCatalog
    @FocusState private var resultsFocused: Bool

    var body: some View {
        HSplitView {
            sidebar.frame(minWidth: 326, idealWidth: 360, maxWidth: 440, maxHeight: .infinity)
                .background(DesignTokens.sidebarBackground)
            if let item = s.entry, let chapter = book.chapters.first(where: { $0.id == item.chapter }) {
                PaperCatalogDetail(s: s, chapter: chapter, item: item)
                    .id(item.id).frame(minWidth: 500, maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ContentUnavailableView {
                    Label(s.t("没有匹配条目", "No matching entries"), systemImage: "magnifyingglass")
                } actions: {
                    Button(s.t("清除筛选", "Clear filters")) { s.resetFilters() }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("Genome Gazing").font(.system(.title2, design: .serif).weight(.semibold))
                    Spacer()
                    Text("\(s.matches.count) / \(book.entries.count)")
                        .font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
                }
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                    TextField(s.t("中英文、#标签、#ID 或 I.IV", "Keywords, #tags, #ID or I.IV"), text: $s.query)
                        .textFieldStyle(.plain)
                    if !s.query.isEmpty {
                        Button { s.query = "" } label: { Image(systemName: "xmark.circle.fill") }
                            .buttonStyle(.plain).accessibilityLabel(s.t("清除", "Clear"))
                    }
                }.padding(8).background(DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 7))
                .overlay(RoundedRectangle(cornerRadius: 7).stroke(DesignTokens.borderSubtle))
                Picker(s.t("章节", "Chapter"), selection: $s.chapter) {
                    Text(s.t("全部八章", "All eight chapters")).tag(0)
                    ForEach(book.chapters) { c in Text("\(PaperCatalog.roman(c.id)) · \(c.title(s.lang))").tag(c.id) }
                }.labelsHidden().frame(maxWidth: .infinity)
                HStack {
                    Picker(s.t("筛选", "Filter"), selection: $s.filter) {
                        ForEach(PaperFilter.allCases) { f in Text(f.title(s.lang)).tag(f) }
                    }.labelsHidden()
                    Button(s.t("重置", "Reset")) { s.resetFilters() }
                        .disabled(s.query.isEmpty && s.chapter == 0 && s.filter == .all && !s.filing.hasFilters)
                }
            }.padding(14)
            Divider()
            ScrollViewReader { proxy in
                let rows = s.matches
                let selection = s.entry?.id
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(rows) { row in
                            Button {
                                s.entryID = row.id
                                resultsFocused = true
                            } label: {
                                VStack(alignment: .leading, spacing: 4) {
                                    HStack(spacing: 6) {
                                        Text("\(row.number)   #\(row.id)").font(.system(.caption, design: .monospaced).weight(.medium))
                                        if row.isFinding { Text(s.t("发现", "Finding")).font(.caption.bold()) }
                                        Spacer()
                                        if let fig = row.figure { Text(s.t("图 ", "Fig. ") + fig).font(.caption) }
                                    }.opacity(0.8)
                                    Text(row.question(s.lang)).lineLimit(3).fixedSize(horizontal: false, vertical: true)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 8)
                                .padding(.vertical, 5)
                                .background {
                                    RoundedRectangle(cornerRadius: 6)
                                        .fill(selection == row.id ? DesignTokens.selectionHighlight : Color.clear)
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(selection == row.id ? .isSelected : [])
                            .id(row.id)
                        }
                    }.padding(.horizontal, 4)
                }
                .focusable()
                .focused($resultsFocused)
                .onMoveCommand { direction in
                    guard resultsFocused, !rows.isEmpty else { return }
                    let delta: Int
                    switch direction {
                    case .up: delta = -1
                    case .down: delta = 1
                    default: return
                    }
                    let index = rows.firstIndex(where: { $0.id == selection }) ?? 0
                    s.entryID = rows[min(max(index + delta, 0), rows.count - 1)].id
                }
                .task(id: selection) {
                    guard let id = selection else { return }
                    await Task.yield()
                    guard !Task.isCancelled else { return }
                    proxy.scrollTo(id, anchor: id == rows.first?.id ? .top : .center)
                }
            }
            Divider()
            HStack {
                Link(s.t("官方目录 ↗", "Live catalog ↗"), destination: PaperCatalog.home)
                Spacer()
                Text(book.publication).foregroundStyle(.secondary).monospacedDigit()
            }.font(.callout).padding(12)
        }
    }
}

@MainActor private struct PaperCatalogDetail: View {
    @ObservedObject var s: PaperAssistantState
    let chapter: PaperChapter
    let item: Conjecture

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("\(item.number)   #\(item.id)").font(.system(.callout, design: .monospaced).weight(.semibold))
                    Text(chapter.title(s.lang)).lineLimit(2)
                    Spacer(minLength: 3)
                    Text(item.statusLabel(s.lang)).font(.caption.bold()).fixedSize()
                        .padding(.horizontal, 8).padding(.vertical, 4)
                        .background(DesignTokens.accentSoft, in: Capsule())
                }.foregroundStyle(DesignTokens.brandTealInk)
                Text(item.question(s.lang)).font(.system(size: 23, weight: .semibold, design: .serif))
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                PaperFilingEditor(filing: s.filing, key: item.filingKey, lang: s.lang)
                Text(item.synopsis(s.lang)).font(.system(size: 15)).lineSpacing(4)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                VStack(alignment: .leading, spacing: 6) {
                    Label(item.evidence.map { $0.title(s.lang) }.joined(separator: " · "), systemImage: "square.stack.3d.up")
                        .font(.callout.weight(.medium))
                    Text(item.hasRelatedData
                         ? s.t("可查看相关类型的数据。包中只含导读，验证结论需另查原始证据。",
                               "OpenMolLab can inspect related data types. This guide contains no datasets or independent verification.")
                         : s.t("仅供文献阅读。当前应用不分析脑电或磁共振数据。",
                               "Reading only. EEG and MRI analysis are outside the app’s scope."))
                        .font(.callout).foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity, alignment: .leading).padding(12)
                    .background(DesignTokens.cardSubtleBackground, in: RoundedRectangle(cornerRadius: 9))
                HStack(spacing: 14) {
                    Link(s.t("条目原文 v\(item.version) ↗", "Source v\(item.version) ↗"), destination: item.versionURL)
                    Link(s.t("最新版本 ↗", "Latest ↗"), destination: item.url)
                    Link(s.t("论文 PDF ↗", "Paper PDF ↗"), destination: PaperCatalog.paperURL)
                }
                if let page = item.page, let fig = item.figure {
                    Button {
                        s.showCollectionPaper(page: page, figure: fig)
                    } label: {
                        Label((s.paperOnDisk ? s.t("查看图 ", "View Fig. ") : s.t("从 Anthropic 下载论文并查看图 ", "Download paper from Anthropic and open Fig. "))
                              + fig + s.t(" · PDF 第 \(page) 页", " · PDF p. \(page)"), systemImage: s.paperOnDisk ? "doc.richtext" : "arrow.down.circle")
                    }.disabled(s.loading).buttonStyle(TealTintedButtonStyle())
                }
                Divider()
                if let reading = s.reading { PaperReadingPanel(s: s, reading: reading) }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(24)
        }.background(DesignTokens.cardBackground)
    }
}

@MainActor struct PaperReadingPanel: View {
    @ObservedObject var s: PaperAssistantState
    let reading: PaperReading

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            Picker(s.t("导读方式", "Reading mode"), selection: $s.mode) {
                ForEach(PaperReadingMode.allCases) { mode in Text(mode.title(s.lang)).tag(mode) }
            }.pickerStyle(.segmented).labelsHidden()
            if s.mode == .questions {
                ForEach(reading.questions, id: \.self) { question in
                    Label(question, systemImage: "questionmark.circle")
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
            HStack {
                Button { s.review(reading) } label: {
                    Label(s.t("预览导读提示词", "Preview reading prompt"), systemImage: "doc.on.clipboard")
                }.buttonStyle(TealTintedButtonStyle()).disabled(s.loading)
                Text(s.t("仅在本机复制", "Local copy only")).font(.caption).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 6) {
                Text(s.t("我的批注", "My notes")).font(.headline)
                TextField(s.t("记录想核对的证据或其他解释…", "Note evidence to verify or another explanation…"),
                          text: s.memo(reading), axis: .vertical)
                    .textFieldStyle(.roundedBorder).lineLimit(2...6)
                let count = s.memoCount(reading)
                Text(s.t("\(count) / 6,000 字符", "\(count) / 6,000 characters"))
                    .font(.caption).monospacedDigit()
                    .foregroundStyle(s.memoFits(reading) ? Color.secondary : DesignTokens.statusError)
                if !s.memoFits(reading) {
                    Text(s.t("草稿未截断。请缩短后再保存或导出。",
                             "Your draft is intact. Shorten it before saving or exporting."))
                        .font(.caption).fixedSize(horizontal: false, vertical: true)
                }
            }
            HStack(spacing: 10) {
                Button(s.t("保存阅读笔记", "Save reading note")) { s.save(reading) }
                    .buttonStyle(.borderedProminent)
                Button(s.t("导出 Markdown…", "Export Markdown…")) { s.exportDraft(reading) }
            }.disabled(!s.memoFits(reading))
            Text(s.t("笔记仅保存在本机阅读库，不会启动实验或加入项目导出包。",
                     "Notes stay in this local library. They do not start experiments or enter project exports."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}

@MainActor private struct PaperPromptPreview: View {
    @ObservedObject var s: PaperAssistantState
    let request: PaperRequest
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(s.t("复制前核对", "Review before copying"), systemImage: "doc.on.clipboard")
                .font(.title2.bold()).foregroundStyle(DesignTokens.brandTealInk)
            Text(s.t("以下文字只复制到本机剪贴板。应用不会发送给 AI。粘贴前请确认你有权分享。未附加 PDF、项目、批注或本机路径。",
                     "This text is copied to the clipboard only. The app does not send it to an AI. Check that you may share it before pasting. No PDF, project, notes or file paths are attached."))
                .fixedSize(horizontal: false, vertical: true)
            ScrollView {
                Text(verbatim: request.text).font(.system(.body, design: .monospaced))
                    .lineSpacing(3).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading).padding(16)
            }
            .background(DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(DesignTokens.borderSubtle))
            HStack {
                Text(s.t("仅限文献导读，引用需要人工复核。", "For literature review. Verify all citations manually."))
                    .foregroundStyle(.secondary)
                Spacer()
                Button(s.t("返回", "Back")) { s.preview = nil }
                Button(s.t("复制提示词", "Copy prompt")) { s.copyPreview() }
                    .buttonStyle(.borderedProminent)
            }
        }.padding(24).frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

@MainActor private struct PaperNotesPanel: View {
    @ObservedObject var s: PaperAssistantState
    var body: some View {
        if !s.notes.isEmpty {
            HSplitView {
                VStack(alignment: .leading, spacing: 6) {
                    PaperLocalFilter(label: s.t("笔记标题、内容或 #标签", "Title, text or #tags"),
                                     clearLabel: s.t("清除筛选", "Clear filter"), text: $s.noteFilter)
                        .padding(.horizontal, 10).padding(.top, 8)
                    List(s.visibleNotes, selection: Binding(get: { s.note?.id }, set: { s.noteID = $0 })) { item in
                        VStack(alignment: .leading, spacing: 5) {
                            Text(verbatim: item.title).lineLimit(3).font(.headline)
                            Text(verbatim: s.noteDate(item.date)).font(.caption).opacity(0.8)
                        }.padding(.vertical, 6).tag(item.id)
                    }.listStyle(.sidebar)
                }.frame(minWidth: 240, idealWidth: 290, maxWidth: 380)
                if let note = s.note {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Text(s.t("已保存的笔记", "Saved note")).font(.title3.bold())
                        Spacer()
                        Button(s.t("回到原文", "Open source")) { s.openSource(of: note) }.disabled(s.loading)
                        Button(s.t("导出 Markdown…", "Export Markdown…")) { s.export(note) }
                            .buttonStyle(TealTintedButtonStyle())
                    }
                    PaperFilingEditor(filing: s.filing, key: note.id, lang: s.lang)
                    Divider()
                    ScrollView {
                        Text(verbatim: note.markdown).lineSpacing(4).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }.id(note.id)
                }.padding(20).frame(minWidth: 480, maxWidth: .infinity, maxHeight: .infinity)
                    .background(DesignTokens.cardBackground)
                } else {
                    ContentUnavailableView(s.t("没有匹配的笔记", "No matching notes"), systemImage: "magnifyingglass",
                                           description: Text(s.t("清除或修改筛选词。", "Clear or change the filter.")))
                        .frame(minWidth: 480, maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        } else {
            ContentUnavailableView(s.t("还没有阅读笔记", "No reading notes yet"), systemImage: "note.text",
                                   description: Text(s.t("选择论文包条目或 PDF 摘录，再点“保存阅读笔记”。",
                                                         "Choose an entry or select PDF passages, then save a reading note.")))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

@MainActor struct PaperLocalFilter: View {
    let label: String
    let clearLabel: String
    @Binding var text: String

    var body: some View {
        HStack(spacing: 6) {
            TextField(label, text: $text).textFieldStyle(.roundedBorder)
            if !text.isEmpty {
                Button { text = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.plain).accessibilityLabel(clearLabel)
            }
        }
    }
}

@MainActor private struct PaperReaderPanel: View {
    @ObservedObject var s: PaperAssistantState
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Text(s.document?.record.title ?? s.t("本地论文库", "Local PDF library"))
                    .lineLimit(1).truncationMode(.middle).font(.headline)
                Spacer()
                if let doc = s.document {
                    HStack(spacing: 6) {
                        Button { s.go(s.currentPage - 1) } label: { Image(systemName: "chevron.left") }
                            .disabled(s.currentPage <= 1).accessibilityLabel(s.t("上一页", "Previous page"))
                        Text("\(s.currentPage) / \(doc.record.pages)").monospacedDigit()
                        Button { s.go(s.currentPage + 1) } label: { Image(systemName: "chevron.right") }
                            .disabled(s.currentPage >= doc.record.pages).accessibilityLabel(s.t("下一页", "Next page"))
                    }.fixedSize()
                }
                if let record = s.document?.record {
                    PaperFilingEditor(filing: s.filing, key: record.id, lang: s.lang)
                        .frame(minWidth: 320, maxWidth: 425)
                }
            }.padding(.horizontal, 14).padding(.vertical, 10)
            Divider()
            if let doc = s.document {
                if !s.records.isEmpty {
                    DisclosureGroup(s.t("选择本地 PDF", "Choose a local PDF"), isExpanded: $s.libraryExpanded) {
                        localPDFList.frame(height: 112)
                    }.padding(.horizontal, 14).padding(.vertical, 4)
                    Divider()
                }
                HSplitView {
                    PaperPDFView(document: doc, jump: s.jump, page: $s.currentPage)
                        .frame(minWidth: 410, idealWidth: 640, maxWidth: .infinity, maxHeight: .infinity)
                    PaperPassagesPanel(s: s, document: doc)
                        .frame(minWidth: 358, idealWidth: 405, maxWidth: 540, maxHeight: .infinity)
                }
            } else {
                VStack(spacing: 14) {
                    Image(systemName: "doc.text.magnifyingglass").font(.system(size: 42)).foregroundStyle(DesignTokens.brandTeal)
                    Text(s.t("导入一篇论文", "Read a paper")).font(.title2.weight(.semibold))
                    Text(s.t("在本机检索原文，按 PDF 页码核对摘录，整理证据和后续阅读问题。",
                             "Search locally, check passages against PDF pages, and organize evidence and open questions."))
                    Text(s.t("每篇最多 40 MiB、300 页。扫描件可浏览，文字检索需要文本层。",
                             "Up to 40 MiB and 300 pages. Scans are viewable. Search requires a text layer."))
                        .foregroundStyle(.secondary)
                    Button(s.t("选择 PDF…", "Choose PDF…")) { s.choose() }
                        .buttonStyle(.borderedProminent).controlSize(.large).disabled(s.loading)
                     if !s.records.isEmpty {
                        Divider().frame(maxWidth: 540)
                        localPDFList.frame(maxWidth: 540, maxHeight: 220)
                    }
                }.padding(20).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private var localPDFList: some View {
        VStack(alignment: .leading, spacing: 6) {
            PaperLocalFilter(label: s.t("PDF 标题或 #标签", "PDF title or #tags"),
                             clearLabel: s.t("清除筛选", "Clear filter"), text: $s.recordFilter)
            if s.visibleRecords.isEmpty {
                Text(s.t("没有匹配的 PDF。", "No matching PDFs.")).foregroundStyle(.secondary)
            } else {
                List(s.visibleRecords) { record in
                    Button(record.title) { s.reopen(record) }
                        .buttonStyle(.link).lineLimit(1).disabled(s.loading)
                }.listStyle(.plain)
            }
        }
    }
}

@MainActor private struct PaperPassagesPanel: View {
    @ObservedObject var s: PaperAssistantState
    let document: PaperDocument
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 9) {
                HStack {
                    TextField(s.t("检索论文用语", "Search paper text"), text: $s.search)
                        .textFieldStyle(.roundedBorder).onSubmit { s.runSearch() }
                    Button(s.t("检索", "Search")) { s.runSearch() }.buttonStyle(TealTintedButtonStyle())
                    Button(s.t("本页", "This page")) { s.showPagePassage() }
                    Button(s.t("概览", "Overview")) { s.search = ""; s.runSearch() }
                }
                HStack {
                    if let page = s.sourcePage {
                        Text((s.sourceFigure.map { s.t("图 ", "Fig. ") + $0 + " · " } ?? "") + s.t("第 \(page) 页", "Page \(page)"))
                            .font(.headline)
                    } else {
                        Text(s.submittedSearch.isEmpty ? s.t("章节摘录", "Section excerpts") : s.t("匹配摘录", "Matching passages"))
                            .font(.headline)
                    }
                    Text(s.t("·  已选 \(s.chosen.count)/4", "·  \(s.chosen.count)/4 selected")).foregroundStyle(.secondary)
                }
                if document.emptyPages > 0 {
                    Text(s.t("\(document.emptyPages) 页没有可检索文字，未执行 OCR。",
                             "\(document.emptyPages) pages have no searchable text. OCR is unavailable."))
                        .font(.caption).foregroundStyle(.secondary)
                }
                if document.truncated {
                    Text(s.t("长页面仅索引前 8,192 个字符。", "Long pages are indexed up to 8,192 characters."))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }.padding(13)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let reading = s.reading {
                        PaperReadingPanel(s: s, reading: reading)
                        Divider()
                    }
                    if s.hits.isEmpty {
                        Text(s.t("未找到可引用的摘录，请换用原文关键词。", "No citable passages. Try a keyword from the original text."))
                            .foregroundStyle(.secondary).padding(.vertical)
                    }
                    ForEach(s.hits) { hit in
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Toggle(s.t("选取", "Select"), isOn: Binding(get: { s.chosen.contains(hit.page) }, set: { _ in s.toggle(hit) }))
                                    .toggleStyle(.checkbox)
                                Spacer()
                                Button(s.t("定位 PDF 第 \(hit.page) 页", "Go to PDF p. \(hit.page)")) { s.go(hit.page, highlight: hit.text) }
                                    .buttonStyle(TealTintedButtonStyle(active: hit.page == s.currentPage))
                            }
                            Text(verbatim: hit.text).textSelection(.enabled).lineSpacing(2)
                                .fixedSize(horizontal: false, vertical: true)
                        }.padding(12).background(DesignTokens.cardBackground, in: RoundedRectangle(cornerRadius: 9))
                            .overlay(RoundedRectangle(cornerRadius: 9).stroke(DesignTokens.borderSubtle))
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).padding(14)
            }.id("\(s.submittedSearch)·\(s.sourcePage ?? 0)·\(s.sourceFigure ?? "")")
        }.background(DesignTokens.inspectorBackground)
    }
}

/// Restrict interactive PDF actions to navigation inside this document.
/// External links in the catalog are separate, explicit SwiftUI buttons.
@MainActor final class PaperPDFCanvas: PDFView {
    var recordID: String?
    var jumpID: UUID?

    override func perform(_ action: PDFAction) {
        if action is PDFActionGoTo { super.perform(action) }
    }

    func display(_ source: PaperDocument, _ jump: PaperJump) {
        if recordID != source.record.id {
            guard let pdf = PDFDocument(data: source.data) else { return }
            document = pdf
            recordID = source.record.id
            jumpID = nil
            autoScales = true
        }
        guard jumpID != jump.id, let page = document?.page(at: jump.page - 1) else { return }
        jumpID = jump.id
        highlightedSelections = nil
        clearSelection()
        go(to: page)
        if !jump.highlight.isEmpty, let string = page.string,
           let match = string.range(of: jump.highlight), let selection = page.selection(for: NSRange(match, in: string)) {
            setCurrentSelection(selection, animate: false)
            selection.color = NSColor.systemYellow.withAlphaComponent(0.38)
            highlightedSelections = [selection]
            go(to: selection)
        }
    }
}

@MainActor struct PaperPDFView: NSViewRepresentable {
    let document: PaperDocument
    let jump: PaperJump
    @Binding var page: Int

    @MainActor final class Coordinator: NSObject, PDFViewDelegate {
        var page: Binding<Int>
        init(page: Binding<Int>) { self.page = page }
        nonisolated func pdfViewWillClick(onLink sender: PDFView, with url: URL) {}
        @objc func changed(_ notification: Notification) {
            guard let view = notification.object as? PaperPDFCanvas else { return }
            DispatchQueue.main.async { [weak self, weak view] in
                guard let self, let view, let pdf = view.document, let visible = view.currentPage else { return }
                let index = pdf.index(for: visible)
                if index >= 0 && index < pdf.pageCount && self.page.wrappedValue != index + 1 {
                    self.page.wrappedValue = index + 1
                }
            }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(page: $page) }
    func makeNSView(context: Context) -> PaperPDFCanvas {
        let view = PaperPDFCanvas()
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        view.delegate = context.coordinator
        view.displaysPageBreaks = true
        NotificationCenter.default.addObserver(context.coordinator, selector: #selector(Coordinator.changed(_:)),
                                               name: .PDFViewPageChanged, object: view)
        return view
    }

    func updateNSView(_ view: PaperPDFCanvas, context: Context) {
        context.coordinator.page = $page
        view.display(document, jump)
    }

    static func dismantleNSView(_ view: PaperPDFCanvas, coordinator: Coordinator) {
        NotificationCenter.default.removeObserver(coordinator)
        view.delegate = nil
        view.document = nil
    }
}
