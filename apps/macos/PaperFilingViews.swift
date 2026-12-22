import SwiftUI

// Suggested minimums: 530 pt for filters, 320 pt for the detail row.
private func filingText(_ lang: AppLang, _ zh: String, _ en: String) -> String {
    lang == .zh ? zh : en
}

@MainActor
struct PaperFilingFilterBar: View {
    @ObservedObject var filing: PaperFiling
    let lang: AppLang

    var body: some View {
        FilingFilterContent(filing: filing, lang: lang, epoch: filing.scopeEpoch)
            .id(filing.scopeEpoch)
    }
}

@MainActor
struct PaperFilingEditor: View {
    @ObservedObject var filing: PaperFiling
    let key: String
    let lang: AppLang

    var body: some View {
        FilingEditorContent(filing: filing, key: key, lang: lang, epoch: filing.scopeEpoch)
            .id(FilingIdentity(epoch: filing.scopeEpoch, key: key))
    }
}

private struct FilingIdentity: Hashable {
    let epoch: Int
    let key: String
}

private enum FilingKind: Hashable {
    case folders, groups, tags
}

@MainActor
private final class FilingDraft: ObservableObject {
    @Published var presented = false
    @Published var kind: FilingKind = .folders
    @Published var name = ""
    @Published var replacement = ""
    @Published var renameTarget: String?
    @Published var deleteTarget: String?
    @Published var group = ""
    @Published var tags = ""
    @Published var failed = false
    var active = true

    func clear() {
        name = ""
        replacement = ""
        renameTarget = nil
        deleteTarget = nil
        group = ""
        tags = ""
        failed = false
    }
}

@MainActor
private struct FilingFilterContent: View {
    @ObservedObject var filing: PaperFiling
    let lang: AppLang
    let epoch: Int
    @StateObject private var draft = FilingDraft()

    private func t(_ zh: String, _ en: String) -> String { filingText(lang, zh, en) }
    private var current: Bool { draft.active && filing.scopeEpoch == epoch }
    private var all: String { t("全部", "All") }
    private var unfiled: String { t("未归档", "Unfiled") }
    private var names: [String] {
        switch draft.kind {
        case .folders: return filing.folderNames
        case .groups: return filing.groupNames
        case .tags: return filing.tagNames
        }
    }

    private var folderValue: String {
        switch filing.folderFilter {
        case .all: return t("文件夹", "Folder")
        case .unfiled: return unfiled
        case .named(let name): return name
        }
    }

    var body: some View {
        HStack(spacing: 6) {
            Menu {
                Button { if current { filing.setFolderFilter(.all) } } label: {
                    filingOption(all, filing.folderFilter == .all)
                }
                Button { if current { filing.setFolderFilter(.unfiled) } } label: {
                    filingOption(unfiled, filing.folderFilter == .unfiled)
                }
                if !filing.folderNames.isEmpty { Divider() }
                ForEach(filing.folderNames, id: \.self) { name in
                    Button { if current { filing.setFolderFilter(.named(name)) } } label: {
                        filingOption(name, filing.folderFilter == .named(name))
                    }
                }
            } label: {
                filterLabel(folderValue, icon: "folder", active: filing.folderFilter != .all)
            }
            .frame(maxWidth: 120)
            .accessibilityLabel(Text(t("文件夹筛选", "Folder filter")))
            .accessibilityValue(Text(filing.folderFilter == .all ? all : folderValue))
            facet(t("分组", "Group"), icon: "person.2", names: filing.groupNames,
                  selection: filing.groupFilter) { filing.setGroupFilter($0) }
            facet(t("标签", "Tag"), icon: "tag", names: filing.tagNames,
                  selection: filing.tagFilter) { filing.setTagFilter($0) }
            Button { if current { filing.clearFilters() } } label: {
                Image(systemName: "xmark.circle")
            }
            .disabled(!filing.hasFilters)
            .help(t("清除筛选", "Clear filters"))
            .accessibilityLabel(Text(t("清除筛选", "Clear filters")))
            Button(t("管理", "Manage")) { if current { draft.presented.toggle() } }
                .help(t("管理文件夹、分组和标签", "Manage folders, groups and tags"))
                .popover(isPresented: $draft.presented, arrowEdge: .bottom) { manager }
            if filing.loadProblem {
                Image(systemName: "exclamationmark.triangle")
                    .foregroundStyle(DesignTokens.statusWarn)
                    .help(t("无法载入归档信息。", "Couldn’t load filing information."))
                    .accessibilityLabel(Text(t("无法载入归档信息", "Filing information unavailable")))
            }
        }
        .controlSize(.small)
        .onAppear { draft.active = true }
        .onDisappear { draft.active = false; draft.presented = false; draft.clear() }
        .onChange(of: draft.presented) { _, open in if !open { draft.clear() } }
        .onChange(of: draft.kind) { _, _ in draft.clear() }
    }

    private func filterLabel(_ title: String, icon: String, active: Bool) -> some View {
        Label(title, systemImage: icon)
            .lineLimit(1)
            .foregroundStyle(active ? DesignTokens.brandTealInk : Color.primary)
    }

    private func facet(_ title: String, icon: String, names: [String], selection: String?,
                       select: @escaping (String?) -> Void) -> some View {
        Menu {
            Button { if current { select(nil) } } label: { filingOption(all, selection == nil) }
            if !names.isEmpty { Divider() }
            ForEach(names, id: \.self) { name in
                Button { if current { select(name) } } label: { filingOption(name, selection == name) }
            }
        } label: {
            filterLabel(selection ?? title, icon: icon, active: selection != nil)
        }
        .frame(maxWidth: 120)
        .accessibilityLabel(Text(title))
        .accessibilityValue(Text(selection ?? all))
    }

    private var manager: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(t("管理归档", "Manage filing")).font(.headline)
            Picker(t("管理类别", "Manage category"), selection: $draft.kind) {
                Text(t("文件夹", "Folders")).tag(FilingKind.folders)
                Text(t("分组", "Groups")).tag(FilingKind.groups)
                Text(t("标签", "Tags")).tag(FilingKind.tags)
            }
            .pickerStyle(.segmented).tint(DesignTokens.brandTealButtonFill)
            .labelsHidden()
            if draft.kind != .tags {
                filingInput(t("新名称", "New name"), $draft.name, t("添加", "Add")) {
                    save {
                        switch draft.kind {
                        case .folders: try filing.addFolder(draft.name)
                        case .groups: try filing.addGroup(draft.name)
                        case .tags: return
                        }
                        draft.name = ""
                    }
                }
            }
            if names.isEmpty {
                Text(draft.kind == .tags
                     ? t("可在资料的整理菜单中添加标签。", "Add tags from an item’s Organize menu.")
                     : t("还没有条目。", "Nothing here yet."))
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(names, id: \.self) { name in managerRow(name) }
                    }
                }
                .frame(height: min(CGFloat(names.count) * 27, 144))
            }
            if let target = draft.renameTarget {
                Text(t("重命名“\(target)”", "Rename “\(target)”")).lineLimit(2)
                HStack {
                    filingInput(t("新名称", "New name"), $draft.replacement, t("保存", "Save")) {
                        guard draft.renameTarget == target else { return }
                        save {
                            switch draft.kind {
                            case .folders: try filing.renameFolder(target, to: draft.replacement)
                            case .groups: try filing.renameGroup(target, to: draft.replacement)
                            case .tags: try filing.renameTag(target, to: draft.replacement)
                            }
                            draft.renameTarget = nil
                            draft.replacement = ""
                        }
                    }
                    Button(t("取消", "Cancel")) { draft.renameTarget = nil }
                }
            }
            if let target = draft.deleteTarget {
                Text(draft.kind == .tags
                     ? t("从此处所有资料解绑标签“\(target)”？原文件、笔记和其他标签都会保留。",
                         "Unlink “\(target)” from all items in this library? Files, notes, and other tags will be kept.")
                     : t("移除“\(target)”并解绑论文？原文件不会删除。",
                         "Remove “\(target)” and its assignments? Original files will not be deleted."))
                    .fixedSize(horizontal: false, vertical: true)
                HStack {
                    Button(t("取消", "Cancel")) { draft.deleteTarget = nil }
                    Button(t("移除", "Remove"), role: .destructive) {
                        guard draft.deleteTarget == target else { return }
                        save {
                            switch draft.kind {
                            case .folders: try filing.removeFolder(target)
                            case .groups: try filing.removeGroup(target)
                            case .tags: try filing.removeTag(target)
                            }
                            draft.deleteTarget = nil
                        }
                    }
                }
            }
            FilingFeedback(lang: lang, loadProblem: filing.loadProblem, failed: draft.failed)
        }
        .padding(12)
        .frame(width: 340)
        .controlSize(.small)
    }

    private func managerRow(_ name: String) -> some View {
        HStack {
            Text(name).lineLimit(1).help(name)
            Spacer(minLength: 4)
            Button {
                draft.deleteTarget = nil
                draft.renameTarget = name
                draft.replacement = name
                draft.failed = false
            } label: { Image(systemName: "pencil") }
            .accessibilityLabel(Text(t("重命名 \(name)", "Rename \(name)")))
            Button {
                draft.renameTarget = nil
                draft.deleteTarget = name
                draft.failed = false
            } label: { Image(systemName: "trash") }
            .accessibilityLabel(Text(t("移除 \(name)", "Remove \(name)")))
        }
        .buttonStyle(.borderless)
        .padding(.trailing, 4)
        .frame(height: 25)
    }

    private func save(_ change: () throws -> Void) {
        guard current, draft.presented, !filing.loadProblem else { return }
        do { try change(); draft.failed = false } catch { draft.failed = true }
    }
}

@MainActor
private struct FilingEditorContent: View {
    @ObservedObject var filing: PaperFiling
    let key: String
    let lang: AppLang
    let epoch: Int
    @StateObject private var draft = FilingDraft()

    private func t(_ zh: String, _ en: String) -> String { filingText(lang, zh, en) }
    private var current: Bool { draft.active && filing.scopeEpoch == epoch }
    private var unfiled: String { t("未归档", "Unfiled") }
    private var folder: String? { filing.folder(for: key) }
    private var groups: [String] { filing.groups(for: key) }
    private var tags: [String] { filing.tags(for: key) }

    var body: some View {
        HStack(spacing: 6) {
            Label(folder ?? unfiled, systemImage: "folder").lineLimit(1).help(folder ?? unfiled)
            if !groups.isEmpty {
                let value = groups.joined(separator: ", ")
                Label(value, systemImage: "person.2").lineLimit(1).help(value)
                    .accessibilityLabel(Text(t("分组：\(value)", "Groups: \(value)")))
            }
            if !tags.isEmpty {
                let value = tags.map { "#" + $0 }.joined(separator: " ")
                Label(value, systemImage: "tag").lineLimit(1).help(value)
                    .accessibilityLabel(Text(t("标签：\(value)", "Tags: \(value)")))
            }
            Spacer(minLength: 0)
            Button {
                if current { draft.presented.toggle() }
            } label: {
                Label(t("整理", "Organize"), systemImage: "folder")
            }
            .buttonStyle(.bordered)
            .help(t("整理文件夹、分组和标签", "Organize folders, groups and tags"))
            .accessibilityLabel(Text(t("整理", "Organize")))
            .fixedSize()
            .popover(isPresented: $draft.presented, arrowEdge: .bottom) { editor }
        }
        .font(.caption)
        .controlSize(.small)
        .onAppear { draft.active = true }
        .onDisappear { draft.active = false; draft.presented = false; draft.clear() }
        .onChange(of: draft.presented) { _, open in if !open { draft.clear() } }
    }

    private var editor: some View {
        VStack(alignment: .leading, spacing: 7) {
            Text(t("整理", "Organize")).font(.headline)
            Text(t("文件夹", "Folder")).font(.subheadline.weight(.semibold))
            Menu {
                Button { save { try filing.assignFolder(nil, to: key) } } label: {
                    filingOption(unfiled, folder == nil)
                }
                if !filing.folderNames.isEmpty { Divider() }
                ForEach(filing.folderNames, id: \.self) { name in
                    Button { save { try filing.assignFolder(name, to: key) } } label: {
                        filingOption(name, folder == name)
                    }
                }
            } label: { Text(folder ?? unfiled).lineLimit(1) }
            .accessibilityLabel(Text(t("所在文件夹", "Assigned folder")))
            .accessibilityValue(Text(folder ?? unfiled))
            filingInput(t("新建文件夹", "New folder"), $draft.name, t("创建并移动", "Create & move")) {
                save { try filing.createFolder(draft.name, for: key); draft.name = "" }
            }

            Divider()
            Text(t("分组（可多选）", "Groups (select any)")).font(.subheadline.weight(.semibold))
            if !filing.groupNames.isEmpty {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(filing.groupNames, id: \.self) { name in
                            Toggle(isOn: Binding(
                                get: { filing.groups(for: key).contains(name) },
                                set: { included in save { try filing.setGroup(name, for: key, included: included) } }
                            )) { Text(name).lineLimit(1).help(name) }
                            .toggleStyle(.checkbox).tint(DesignTokens.brandTealButtonFill)
                            .frame(height: 21)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: min(CGFloat(filing.groupNames.count) * 23, 100))
            }
            filingInput(t("新建分组", "New group"), $draft.group, t("创建并加入", "Create & join")) {
                save { try filing.createGroup(draft.group, for: key); draft.group = "" }
            }

            Divider()
            HStack {
                Text(t("标签", "Tags")).font(.subheadline.weight(.semibold))
                Spacer(minLength: 4)
                reusableTagsMenu
            }
            if !tags.isEmpty {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(tags, id: \.self) { name in
                            HStack {
                                Text("#" + name).lineLimit(1).help(name)
                                Spacer(minLength: 4)
                                Button { save { try filing.removeTag(name, from: key) } } label: {
                                    Image(systemName: "xmark.circle")
                                }
                                .buttonStyle(.borderless)
                                .accessibilityLabel(Text(t("移除标签 \(name)", "Remove tag \(name)")))
                            }
                            .padding(.trailing, 4)
                            .frame(height: 21)
                        }
                    }
                }
                .frame(height: min(CGFloat(tags.count) * 23, 100))
            }
            filingInput(t("找标签或输入 #新标签", "Find a tag or enter #new-tag"),
                        $draft.tags, t("添加", "Add")) {
                save { try filing.addTags(draft.tags, to: key); draft.tags = "" }
            }
            FilingFeedback(lang: lang, loadProblem: filing.loadProblem, failed: draft.failed)
        }
        .font(.body)
        .padding(12)
        .frame(width: 320)
        .controlSize(.small)
    }

    private var reusableTagsMenu: some View {
        let assigned = Set(tags)
        let typed = draft.tags.trimmingCharacters(in: .whitespacesAndNewlines)
        let query = typed.hasPrefix("#") ? String(typed.dropFirst()) : typed
        let limit = 40
        let candidates = Array(filing.tagNames.lazy.filter {
            !assigned.contains($0) && (query.isEmpty || $0.localizedStandardContains(query))
        }.prefix(limit + 1))
        return Menu {
            ForEach(Array(candidates.prefix(limit)), id: \.self) { name in
                Button("#" + name) {
                    save { try filing.attachTag(name, to: key); draft.tags = "" }
                }
            }
            if candidates.isEmpty {
                Text(query.isEmpty
                     ? t("没有未添加的已有标签", "No existing tags left to add")
                     : t("未找到标签", "No matching tags"))
            } else if candidates.count > limit {
                Text(t("请在输入框输入关键字缩小范围", "Type in the tag field to narrow this list"))
            }
        } label: {
            Label(t("添加已有标签", "Add existing tag"), systemImage: "tag")
                .lineLimit(1)
        }
        .disabled(filing.tagNames.isEmpty || filing.loadProblem)
    }

    private func save(_ change: () throws -> Void) {
        guard current, draft.presented, !filing.loadProblem else { return }
        do { try change(); draft.failed = false } catch { draft.failed = true }
    }
}

@MainActor
private func filingInput(_ title: String, _ text: Binding<String>, _ button: String,
                         action: @escaping () -> Void) -> some View {
    let submit = {
        if !text.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { action() }
    }
    return HStack {
        TextField(title, text: text).textFieldStyle(.roundedBorder).onSubmit { submit() }
        Button(button, action: submit)
            .fixedSize()
            .disabled(text.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }
}

@MainActor
private func filingOption(_ text: String, _ selected: Bool) -> some View {
    HStack {
        Text(text)
        if selected { Image(systemName: "checkmark") }
    }
}

private struct FilingFeedback: View {
    let lang: AppLang
    let loadProblem: Bool
    let failed: Bool

    var body: some View {
        if loadProblem {
            Label(filingText(lang, "无法载入归档信息。", "Couldn’t load filing information."),
                  systemImage: "exclamationmark.triangle")
                .font(.caption).foregroundStyle(DesignTokens.statusWarn)
        }
        if failed {
            Label(filingText(lang, "未能保存更改。请检查名称是否重复，或重新打开后重试。",
                             "Couldn’t save. Check for duplicate names or reopen and try again."),
                  systemImage: "exclamationmark.circle")
                .font(.caption).foregroundStyle(DesignTokens.statusError)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
