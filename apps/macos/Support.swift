import Foundation
import SwiftUI

typealias Object = [String: Any]
func str(_ row: Object, _ key: String) -> String { row[key] as? String ?? "" }
func num(_ row: Object, _ key: String) -> Int { row[key] as? Int ?? 0 }
func items(_ row: Object) -> [Object] { row["items"] as? [Object] ?? [] }
func pretty(_ row: Object) -> String {
    guard let data = try? JSONSerialization.data(withJSONObject: row, options: [.prettyPrinted, .sortedKeys]) else { return "" }
    return String(decoding: data, as: UTF8.self)
}
func appPython() -> String? {
    if let relative = Bundle.main.object(forInfoDictionaryKey: "OpenMolLabBundledPython") as? String {
        guard relative == "PythonRuntime/bin/python3.13", let resources = Bundle.main.resourceURL else { return nil }
        return resources.appendingPathComponent(relative).path
    }
    return Bundle.main.object(forInfoDictionaryKey: "OpenMolLabPython") as? String
}

struct AppError: LocalizedError {
    let text: String
    var errorDescription: String? { text }
}

extension Dictionary where Key == String, Value == Any {
    var idKey: String { self["id"] as? String ?? "" }
}

/// Horizontally scrollable pill tab strip that never expands or clips its parent sheet/pane.
@MainActor struct ScrollablePillTabBar<Item: Identifiable & Hashable>: View {
    let items: [Item]
    @Binding var selection: Item
    let title: (Item) -> String

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 3) {
                ForEach(items) { item in
                    let active = (selection == item)
                    Button {
                        selection = item
                    } label: {
                        Text(title(item))
                            .font(.system(size: 12.5, weight: active ? .semibold : .medium))
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5.5)
                            .foregroundStyle(active ? Color.white : Color.primary.opacity(0.86))
                            .background(
                                active ? DesignTokens.brandTeal : Color.clear,
                                in: RoundedRectangle(cornerRadius: DesignTokens.Radius.sm)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(3)
        }
        .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
        .background(DesignTokens.cardSubtleBackground, in: RoundedRectangle(cornerRadius: DesignTokens.Radius.md))
        .overlay(RoundedRectangle(cornerRadius: DesignTokens.Radius.md).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
    }
}

/// String-keyed horizontally scrollable pill tab bar for sub-modes and compact form selectors.
@MainActor struct ScrollableStringTabBar: View {
    let options: [(id: String, title: String)]
    @Binding var selection: String

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 4) {
                ForEach(options, id: \.id) { opt in
                    let active = (selection == opt.id)
                    Button {
                        selection = opt.id
                    } label: {
                        Text(opt.title)
                            .font(.system(size: 12.5, weight: active ? .semibold : .medium))
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 5)
                            .foregroundStyle(active ? Color.white : Color.primary.opacity(0.86))
                            .background(
                                active ? DesignTokens.brandTeal : Color.clear,
                                in: RoundedRectangle(cornerRadius: 5)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(3)
        }
        .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
        .background(DesignTokens.cardSubtleBackground, in: RoundedRectangle(cornerRadius: 7))
        .overlay(RoundedRectangle(cornerRadius: 7).stroke(DesignTokens.borderSubtle, lineWidth: 0.75))
    }
}

/// Centered, comfortably sized empty-state panel used across all result panes instead of tiny top-left hints.
@MainActor struct ReadableEmptyState: View {
    let icon: String
    let title: String
    let message: String
    var minHeight: CGFloat = 170

    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: icon)
                .font(.system(size: 30, weight: .light))
                .foregroundStyle(.secondary.opacity(0.72))
            Text(title)
                .font(.system(size: 15.5, weight: .semibold))
                .foregroundStyle(.primary.opacity(0.88))
                .multilineTextAlignment(.center)
            if !message.isEmpty {
                Text(message)
                    .font(.system(size: 13.5))
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .lineSpacing(3.5)
                    .frame(maxWidth: 500)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.vertical, 26)
        .padding(.horizontal, 22)
        .frame(maxWidth: .infinity, minHeight: minHeight, alignment: .center)
    }
}

/// Shared compact metric card for structured biology result views with uniform height across every row.
@MainActor struct StudioKpiCard: View {
    let title: String
    let value: String
    var subtitle: String = ""
    var tint: Color = .primary
    var helpText: String = ""

    var body: some View {
        VStack(alignment: .center, spacing: 4) {
            Text(title)
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(.secondary)
                .lineLimit(1)
            Text(value)
                .font(.system(size: 17, weight: .bold, design: .rounded))
                .foregroundStyle(tint)
                .lineLimit(1)
                .minimumScaleFactor(0.82)
                .truncationMode(.tail)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.system(size: 11.5))
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .frame(minWidth: 128, minHeight: 72, maxHeight: 76, alignment: .center)
        .surfaceCard(cornerRadius: DesignTokens.Radius.md)
        .help(helpText.isEmpty ? (subtitle.isEmpty ? "\(title): \(value)" : "\(title): \(value) · \(subtitle)") : helpText)
    }
}

/// Fast (~80 ms) non-activating floating macOS tooltip panel for status/warning hover details.
@MainActor final class InstantTooltipController {
    static let shared = InstantTooltipController()

    private var panel: NSPanel?
    private var label: NSTextField?
    private var pendingWork: DispatchWorkItem?
    private var activeOwner: String = ""
    private var eventMonitor: Any?

    private init() {}

    func scheduleShow(text: String, owner: String, delay: TimeInterval = 0.08) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        pendingWork?.cancel()
        activeOwner = owner
        let work = DispatchWorkItem { [weak self] in
            MainActor.assumeIsolated {
                guard let self, self.activeOwner == owner else { return }
                self.present(text: trimmed)
            }
        }
        pendingWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + delay, execute: work)
    }

    func hide(owner: String? = nil) {
        if let owner, activeOwner != owner { return }
        pendingWork?.cancel()
        pendingWork = nil
        activeOwner = ""
        panel?.orderOut(nil)
    }

    private func ensurePanel() -> (NSPanel, NSTextField) {
        if let p = panel, let l = label { return (p, l) }
        let p = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: 260, height: 48),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: true
        )
        p.level = .popUpMenu
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = true
        p.ignoresMouseEvents = true
        p.hidesOnDeactivate = true
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]

        let bg = NSVisualEffectView(frame: p.contentRect(forFrameRect: p.frame))
        bg.material = .popover
        bg.blendingMode = .behindWindow
        bg.state = .active
        bg.wantsLayer = true
        bg.layer?.cornerRadius = 7
        bg.layer?.masksToBounds = true
        bg.layer?.borderWidth = 0.75
        bg.layer?.borderColor = NSColor.separatorColor.cgColor

        let tf = NSTextField(wrappingLabelWithString: "")
        tf.font = NSFont.systemFont(ofSize: 12)
        tf.textColor = .labelColor
        tf.isEditable = false
        tf.isSelectable = false
        tf.drawsBackground = false
        tf.lineBreakMode = .byWordWrapping
        tf.maximumNumberOfLines = 0
        tf.preferredMaxLayoutWidth = 340
        tf.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(tf)
        NSLayoutConstraint.activate([
            tf.leadingAnchor.constraint(equalTo: bg.leadingAnchor, constant: 10),
            tf.trailingAnchor.constraint(equalTo: bg.trailingAnchor, constant: -10),
            tf.topAnchor.constraint(equalTo: bg.topAnchor, constant: 7),
            tf.bottomAnchor.constraint(equalTo: bg.bottomAnchor, constant: -7),
        ])
        p.contentView = bg

        eventMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .scrollWheel, .keyDown]) { [weak self] ev in
            MainActor.assumeIsolated {
                self?.hide()
            }
            return ev
        }

        panel = p
        label = tf
        return (p, tf)
    }

    private func present(text: String) {
        guard NSApp.isActive else { return }
        let (p, tf) = ensurePanel()
        tf.stringValue = text
        let maxW: CGFloat = 340
        let cellSize = tf.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: maxW, height: 1000)) ?? NSSize(width: 240, height: 40)
        let w = min(maxW, ceil(cellSize.width)) + 22
        let h = ceil(cellSize.height) + 16
        let mouse = NSEvent.mouseLocation
        let screenFrame = (NSScreen.screens.first { $0.frame.contains(mouse) } ?? NSScreen.main)?.visibleFrame
            ?? NSRect(x: 0, y: 0, width: 1440, height: 900)

        var x = mouse.x + 12
        var y = mouse.y - h - 18
        if x + w > screenFrame.maxX - 8 { x = max(screenFrame.minX + 8, screenFrame.maxX - w - 8) }
        if y < screenFrame.minY + 8 { y = min(screenFrame.maxY - h - 8, mouse.y + 18) }

        p.contentView?.layer?.borderColor = NSColor.separatorColor.cgColor
        p.setFrame(NSRect(x: x, y: y, width: w, height: h), display: true)
        p.orderFront(nil)
    }
}

extension View {
    /// Shows an instant (~80 ms) floating tooltip without macOS's ~1.5 s default hover delay.
    func instantTooltip(_ text: String, owner: String) -> some View {
        self
            .contentShape(Rectangle())
            .onHover { inside in
                if inside {
                    InstantTooltipController.shared.scheduleShow(text: text, owner: owner)
                } else {
                    InstantTooltipController.shared.hide(owner: owner)
                }
            }
            .onDisappear {
                InstantTooltipController.shared.hide(owner: owner)
            }
    }
}

@MainActor struct InlineErrorBanner: View {
    @ObservedObject var c: Client

    var body: some View {
        if !c.lastError.isEmpty {
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(DesignTokens.statusError)
                    .padding(.top, 1)
                Text(c.lastError)
                    .font(.callout)
                    .foregroundStyle(.primary)
                    .fixedSize(horizontal: false, vertical: true)
                    .textSelection(.enabled)
                Spacer(minLength: 8)
                Button(c.t("关闭提示", "Dismiss")) {
                    c.lastError = ""
                }
                .fixedSize()
            }
            .padding(.horizontal, 10).padding(.vertical, 7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(DesignTokens.statusError.opacity(0.10), in: RoundedRectangle(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(DesignTokens.statusError.opacity(0.35), lineWidth: 1))
        }
    }
}

/// A selection stays legible in an inactive sheet, including keyboard navigation.
@MainActor struct CatalogSelectionList<Item: Identifiable, Content: View>: View where Item.ID == String {
    let rows: [Item]
    @Binding var selection: String?
    @ViewBuilder let content: (Item) -> Content
    @FocusState private var focused: Bool

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 3) {
                    ForEach(rows) { item in
                        Button {
                            selection = item.id
                            focused = true
                        } label: {
                            content(item)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 10).padding(.vertical, 4)
                                .background {
                                    RoundedRectangle(cornerRadius: 7)
                                        .fill(selection == item.id ? DesignTokens.selectionHighlight : Color.clear)
                                }
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(selection == item.id ? .isSelected : [])
                        .id(item.id)
                    }
                }.padding(6)
            }
            .focusable()
            .focused($focused)
            .onMoveCommand { direction in
                guard focused, !rows.isEmpty, direction == .up || direction == .down else { return }
                let current = rows.firstIndex { $0.id == selection } ?? 0
                let delta = direction == .up ? -1 : 1
                selection = rows[min(max(0, current + delta), rows.count - 1)].id
            }
            .task(id: selection) {
                guard let selection else { return }
                await Task.yield()
                guard !Task.isCancelled else { return }
                proxy.scrollTo(selection, anchor: rows.first?.id == selection ? .top : .center)
            }
        }
    }
}
