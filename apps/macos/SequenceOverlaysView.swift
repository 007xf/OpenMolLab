import AppKit
import Foundation
import SwiftUI

struct EditableFeature: Identifiable {
    let id = UUID()
    var sourceIndex: Int
    var type: String
    var label: String
    var note: String
    var start: Int
    var end: Int
    var strand: Int
    var rawPreserved: Object?
}

@MainActor final class FeatureEditorState: ObservableObject {
    @Published var items: [EditableFeature] = []
    @Published var selectedIndex: Int? = nil
    @Published var editType = "CDS"
    @Published var editLabel = ""
    @Published var editNote = ""
    @Published var editStart = "0"
    @Published var editEnd = "90"
    @Published var editStrand = 1
    @Published var autoAnnotateSummary = ""

    func load(from sequence: Object) {
        let raw = sequence["features"] as? [Object] ?? []
        items = raw.enumerated().map { idx, f in
            let fType = str(f, "type").isEmpty ? "misc_feature" : str(f, "type")
            let quals = f["qualifiers"] as? Object ?? [:]
            let noteStr = (quals["note"] as? [String])?.first ?? ""
            let segs = f["segments"] as? [Object] ?? []
            if segs.count == 1, segs[0]["ref"] == nil {
                let s = num(segs[0], "start")
                let e = num(segs[0], "end")
                let st = (segs[0]["strand"] as? Int) == -1 ? -1 : 1
                return EditableFeature(sourceIndex: idx, type: fType, label: featureLabel(f), note: noteStr, start: s, end: e, strand: st, rawPreserved: nil)
            }
            let s = segs.first.map { num($0, "start") } ?? 0
            let e = segs.last.map { num($0, "end") } ?? max(s + 1, 1)
            return EditableFeature(sourceIndex: idx, type: fType, label: featureLabel(f), note: noteStr, start: s, end: e, strand: 1, rawPreserved: f)
        }
        selectedIndex = nil
        editType = "CDS"
        editLabel = ""
        editNote = ""
        editStart = "0"
        editEnd = String(min(max(1, num(sequence, "length")), 90))
        editStrand = 1
    }

    func buildFeatureObject(type: String, label: String, note: String, start: Int, end: Int, strand: Int) -> Object {
        var quals: Object = [:]
        let lbl = label.trimmingCharacters(in: .whitespacesAndNewlines)
        if !lbl.isEmpty { quals["label"] = [lbl] }
        let nt = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !nt.isEmpty { quals["note"] = [nt] }
        return [
            "type": type,
            "segments": [["start": start, "end": end, "strand": strand]],
            "qualifiers": quals,
        ]
    }
}

@MainActor struct FeatureEditorView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState
    @ObservedObject var f: FeatureEditorState

    private let featureTypes = [
        "CDS", "promoter", "terminator", "polyA_signal", "rep_origin",
        "regulatory", "misc_feature", "primer_bind", "exon", "protein_bind",
    ]

    var body: some View {
        let seqLen = max(1, num(nav.sequence, "length"))
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("序列特征注释与质粒自动注释", "Sequence Feature Editor & Plasmid Auto-Annotate")).font(.title2.bold())
                Spacer()
                Text("\(str(nav.sequence, "name")) · Rev \(num(nav.sequence, "revision")) · \(seqLen) bp").font(.callout).foregroundStyle(.secondary)
                Button(c.t("关闭", "Close")) { nav.showFeatureEditor = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "直接新增、修改、删除特征，或一键匹配内置离线质粒元件库（Ori、抗性基因、启动子、终止子、标签与荧光蛋白）并导入 GFF3 注释；每次操作都会写入新的不可变修订版本。",
                "Add, edit, or delete features, run one-click offline plasmid auto-annotation (Ori, resistance, promoters, terminators, tags, reporters), or overlay GFF3 annotations. Every change commits an immutable new revision."
            )).font(.callout).foregroundStyle(.secondary)

            HStack(spacing: 8) {
                Button(c.t("一键自动注释质粒元件", "Auto-Annotate Plasmid")) {
                    c.work(c.t("自动注释质粒元件", "Auto-annotate plasmid")) {
                        let res = try await c.autoAnnotateSequence(apply: true)
                        f.load(from: nav.sequence)
                        f.autoAnnotateSummary = c.t(
                            "离线元件库匹配 \(num(res, "match_count")) 项，写入 \(num(res, "added_feature_count")) 条新注释（当前修订 Rev \(num(nav.sequence, "revision"))）",
                            "Matched \(num(res, "match_count")) element(s), added \(num(res, "added_feature_count")) feature(s) (now Rev \(num(nav.sequence, "revision")))"
                        )
                    }
                }.buttonStyle(.borderedProminent).disabled(c.busy || nav.isMRNA)
                Button(c.t("导入 GFF3 注释…", "Import GFF3…")) {
                    c.work(c.t("导入 GFF3 注释", "Import GFF3 features")) {
                        try await c.importGFF3Annotations()
                        f.load(from: nav.sequence)
                    }
                }.disabled(c.busy || nav.isMRNA)
                if !f.autoAnnotateSummary.isEmpty {
                    Text(f.autoAnnotateSummary).font(.callout).foregroundStyle(DesignTokens.brandTeal).lineLimit(1)
                }
                Spacer()
            }

            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker(c.t("类型", "Type"), selection: $f.editType) {
                        ForEach(featureTypes, id: \.self) { Text($0).tag($0) }
                    }.frame(width: 165)
                    TextField(c.t("标签名称（如 GFP_CDS）", "Label (e.g. GFP_CDS)"), text: $f.editLabel)
                        .frame(minWidth: 140, maxWidth: .infinity)
                    TextField(c.t("备注（可选）", "Note (optional)"), text: $f.editNote)
                        .frame(minWidth: 130, maxWidth: .infinity)
                }
                HStack(spacing: 8) {
                    Text(c.t("起", "Start")).fixedSize()
                    TextField("0", text: $f.editStart).frame(width: 68)
                    Text(c.t("止", "End")).fixedSize()
                    TextField("90", text: $f.editEnd).frame(width: 68)
                    Picker(c.t("链", "Strand"), selection: $f.editStrand) {
                        Text("+").tag(1)
                        Text("-").tag(-1)
                    }.frame(width: 102)
                    Spacer(minLength: 4)
                    if f.selectedIndex != nil {
                        Button(c.t("取消选择", "Clear")) { f.selectedIndex = nil; f.editLabel = ""; f.editNote = "" }
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    Button(f.selectedIndex == nil ? c.t("新增", "Add") : c.t("保存修改", "Update")) {
                        guard let sVal = Int(f.editStart), let eVal = Int(f.editEnd), sVal >= 0, eVal > sVal, eVal <= seqLen else {
                            c.status = c.t("特征起止坐标须满足 0 ≤ start < end ≤ \(seqLen)。", "Coordinates must satisfy 0 ≤ start < end ≤ \(seqLen).")
                            return
                        }
                        let lbl = f.editLabel.trimmingCharacters(in: .whitespacesAndNewlines)
                        let finalLbl = lbl.isEmpty ? f.editType : lbl
                        let payload = f.buildFeatureObject(type: f.editType, label: finalLbl, note: f.editNote, start: sVal, end: eVal, strand: f.editStrand)
                        let editIdx = f.selectedIndex
                        c.work(editIdx == nil ? c.t("新增序列特征", "Add feature") : c.t("更新序列特征", "Update feature")) {
                            if let idx = editIdx {
                                try await c.updateFeature(index: idx, feature: payload)
                            } else {
                                try await c.addFeature(payload)
                            }
                            f.load(from: nav.sequence)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .fixedSize(horizontal: true, vertical: false)
                    .disabled(c.busy || nav.isMRNA)
                }
            }

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 5) {
                    if f.items.isEmpty {
                        Text(c.t("当前序列尚无注释特征。可点击“一键自动注释质粒元件”或在上方手动添加特征。",
                                 "No features yet. Click Auto-Annotate Plasmid above or add a feature manually.")).font(.callout).foregroundStyle(.secondary)
                    }
                    ForEach(f.items) { item in
                        HStack {
                            Text(item.strand >= 0 ? "▶" : "◀").foregroundStyle(.secondary)
                            Text(item.type).font(.callout.bold()).frame(width: 112, alignment: .leading)
                            Text(item.label).font(.callout).frame(width: 180, alignment: .leading)
                            Text("[\(item.start), \(item.end)) (\(item.end - item.start) bp)")
                                .font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
                            if !item.note.isEmpty {
                                Text(item.note).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                            }
                            Spacer()
                            if item.rawPreserved == nil {
                                Button(c.t("编辑", "Edit")) {
                                    f.selectedIndex = item.sourceIndex
                                    f.editType = item.type
                                    f.editLabel = item.label
                                    f.editNote = item.note
                                    f.editStart = String(item.start)
                                    f.editEnd = String(item.end)
                                    f.editStrand = item.strand
                                }.controlSize(.small)
                            } else {
                                Text(c.t("复合注释", "Multi-seg")).font(.subheadline).foregroundStyle(.secondary)
                            }
                            Button(c.t("删除", "Delete")) {
                                let delIdx = item.sourceIndex
                                c.work(c.t("删除序列特征", "Delete feature")) {
                                    try await c.deleteFeature(index: delIdx)
                                    f.load(from: nav.sequence)
                                }
                            }.controlSize(.small).foregroundStyle(.red).disabled(c.busy || nav.isMRNA)
                        }
                        .padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                    }
                }
            }.frame(minHeight: 210)

            HStack {
                Text(c.t("共 \(f.items.count) 条注释特征 · 当前修订 Rev \(num(nav.sequence, "revision"))",
                         "\(f.items.count) feature(s) · Rev \(num(nav.sequence, "revision"))")).font(.callout).foregroundStyle(.secondary)
                Spacer()
            }
        }
        .padding(14)
        .frame(minWidth: 720, idealWidth: 820, minHeight: 460, idealHeight: 520, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }
}

@MainActor struct ConstructLineageView: View {
    @ObservedObject var c: Client
    @ObservedObject var nav: NavigationState

    var body: some View {
        let lin = nav.sequenceLineage
        let records = lin["lineage_records"] as? [Object] ?? []
        let ancestors = lin["ancestors"] as? [Object] ?? []
        let descendants = lin["descendants"] as? [Object] ?? []
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(c.t("构筑物克隆血缘谱系", "Construct Cloning Lineage")).font(.title2.bold())
                Spacer()
                Text("\(str(lin, "name")) · Rev \(num(lin, "revision")) · \(String(str(lin, "sha256").prefix(12)))")
                    .font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
                Button(c.t("关闭", "Close")) { nav.showLineage = false }.keyboardShortcut(.cancelAction)
            }
            Text(c.t(
                "追踪该构筑物的克隆来源（母本序列、扩增引物与反应参数）、多代上游祖先与下游衍生构筑物。",
                "Tracks this construct's cloning provenance (parent sequences, amplification primers, and reaction parameters), multi-generation ancestors, and downstream derived constructs."
            )).font(.callout).foregroundStyle(.secondary)

            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(c.t("直接克隆反应记录（\(records.count) 条）", "Direct Cloning Provenance (\(records.count))")).font(.headline)
                    if records.isEmpty {
                        Text(c.t("该序列为原始导入序列，尚无上游组装/双酶切/突变血缘记录。",
                                 "This sequence was imported directly and has no upstream cloning/assembly lineage records."))
                            .font(.callout).foregroundStyle(.secondary)
                    } else {
                        ForEach(Array(records.enumerated()), id: \.offset) { _, rec in
                            let parents = rec["parents"] as? [Object] ?? []
                            let primers = rec["primers"] as? [Object] ?? []
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(str(rec, "operation").uppercased()).font(.callout.bold())
                                        .padding(.horizontal, 6).padding(.vertical, 2)
                                        .background(.blue.opacity(0.15), in: Capsule())
                                    Text(str(rec, "method")).font(.system(.callout, design: .monospaced)).foregroundStyle(.secondary)
                                    Spacer()
                                    Text(str(rec, "created_at")).font(.subheadline).foregroundStyle(.secondary)
                                }
                                Text(c.t("母本序列 (\(parents.count))：", "Parent Sequences (\(parents.count)):")).font(.callout.bold())
                                ForEach(Array(parents.enumerated()), id: \.offset) { _, p in
                                    let pSid = str(p, "sequence_id")
                                    HStack(spacing: 6) {
                                        Text("• [\(str(p, "role"))] \(str(p, "name")) (\(num(p, "length_bp")) bp)")
                                            .font(.system(.callout, design: .monospaced))
                                        if !pSid.isEmpty {
                                            Button(c.t("打开母本", "Open")) {
                                                nav.showLineage = false
                                                c.work(c.t("打开母本序列", "Open parent sequence")) {
                                                    try await c.selectSequence(["id": pSid])
                                                }
                                            }.controlSize(.small)
                                        } else {
                                            Text(c.t("内联 DNA", "Inline DNA")).font(.subheadline).foregroundStyle(.secondary)
                                        }
                                    }
                                }
                                if !primers.isEmpty {
                                    Text(c.t("反应引物 (\(primers.count))：", "Reaction Primers (\(primers.count)):")).font(.callout.bold())
                                    ForEach(Array(primers.prefix(16).enumerated()), id: \.offset) { _, pr in
                                        let tmStr = (pr["tm_c"] as? Double).map { String(format: " · Tm %.1f°C", $0) } ?? ""
                                        Text("  \(str(pr, "name")): \(str(pr, "sequence"))\(tmStr)")
                                            .font(.system(.subheadline, design: .monospaced)).textSelection(.enabled)
                                    }
                                }
                            }
                            .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                        }
                    }

                    Divider()
                    Text(c.t("上游祖先谱系（\(ancestors.count) 项）", "Upstream Ancestors (\(ancestors.count))")).font(.headline)
                    if ancestors.isEmpty {
                        Text(c.t("无", "None")).font(.callout).foregroundStyle(.secondary)
                    } else {
                        ForEach(Array(ancestors.enumerated()), id: \.offset) { _, anc in
                            let aSid = str(anc, "sequence_id")
                            HStack {
                                Text(c.t("第 \(num(anc, "depth")) 代", "Gen -\(num(anc, "depth"))"))
                                    .font(.subheadline.bold()).foregroundStyle(.indigo).frame(width: 72, alignment: .leading)
                                Text(str(anc, "name")).font(.callout.bold())
                                Text("(\(num(anc, "length")) bp)").font(.callout).foregroundStyle(.secondary)
                                Spacer()
                                if !aSid.isEmpty {
                                    Button(c.t("跳转", "Open")) {
                                        nav.showLineage = false
                                        c.work(c.t("打开祖先序列", "Open ancestor sequence")) {
                                            try await c.selectSequence(["id": aSid])
                                        }
                                    }.controlSize(.small)
                                }
                            }.padding(5).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                        }
                    }

                    Divider()
                    Text(c.t("下游衍生构筑物（\(descendants.count) 项）", "Downstream Derived Constructs (\(descendants.count))")).font(.headline)
                    if descendants.isEmpty {
                        Text(c.t("无下游衍生记录。", "No downstream derived constructs yet.")).font(.callout).foregroundStyle(.secondary)
                    } else {
                        ForEach(Array(descendants.enumerated()), id: \.offset) { _, desc in
                            let dSid = str(desc, "sequence_id")
                            HStack {
                                Text("→ \(str(desc, "name"))").font(.callout.bold())
                                Text("[\(str(desc, "operation"))]").font(.subheadline).foregroundStyle(DesignTokens.brandTeal)
                                Text(str(desc, "created_at")).font(.subheadline).foregroundStyle(.secondary)
                                Spacer()
                                if !dSid.isEmpty {
                                    Button(c.t("打开衍生体", "Open")) {
                                        nav.showLineage = false
                                        c.work(c.t("打开衍生构筑物", "Open derived construct")) {
                                            try await c.selectSequence(["id": dSid])
                                        }
                                    }.controlSize(.small)
                                }
                            }.padding(5).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 5))
                        }
                    }
                }
            }
        }
        .padding(14)
        .frame(minWidth: 700, idealWidth: 780, minHeight: 480, idealHeight: 540, alignment: .topLeading)
        .background(DesignTokens.windowBackground)
        .tint(DesignTokens.brandTeal)
        .clipped()
    }
}
