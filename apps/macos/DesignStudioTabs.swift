import AppKit
import Foundation
import SwiftUI

extension DesignStudioView {
    var cloningTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollableStringTabBar(options: [
                ("gibson", c.t("Gibson / HiFi", "Gibson / HiFi")),
                ("golden_gate", "Golden Gate"),
                ("restriction", c.t("双酶切连接", "Restriction-Ligation")),
                ("mutagenesis", c.t("定点突变", "Mutagenesis")),
            ], selection: $s.cloningKind)

            if s.cloningKind == "restriction" {
                HStack {
                    Menu(s.rcVectorName.isEmpty ? c.t("选择载体序列", "Select Vector Seq") : c.t("载体：", "Vec: ") + s.rcVectorName) {
                        ForEach(Array(c.nav.sequences.enumerated()), id: \.offset) { _, row in
                            Button(str(row, "name") + " (\(num(row, "length")) bp)") {
                                s.rcVectorID = str(row, "id"); s.rcVectorName = str(row, "name"); s.rcVectorRaw = ""
                            }
                        }
                    }.disabled(c.nav.sequences.isEmpty)
                    TextField(c.t("或粘贴载体 DNA", "Or paste Vector DNA"), text: $s.rcVectorRaw).font(.system(.callout, design: .monospaced))
                    Menu(s.rcInsertName.isEmpty ? c.t("选择插入片段", "Select Insert Seq") : c.t("插入：", "Ins: ") + s.rcInsertName) {
                        ForEach(Array(c.nav.sequences.enumerated()), id: \.offset) { _, row in
                            Button(str(row, "name") + " (\(num(row, "length")) bp)") {
                                s.rcInsertID = str(row, "id"); s.rcInsertName = str(row, "name"); s.rcInsertRaw = ""
                            }
                        }
                    }.disabled(c.nav.sequences.isEmpty)
                    TextField(c.t("或粘贴插入 DNA", "Or paste Insert DNA"), text: $s.rcInsertRaw).font(.system(.callout, design: .monospaced))
                }
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Text(c.t("5′酶", "5′ Enz")).font(.callout); TextField(c.t("留空自动", "Auto"), text: $s.rcEnzyme5).frame(width: 78)
                        Text(c.t("3′酶", "3′ Enz")).font(.callout); TextField(c.t("留空自动", "Auto"), text: $s.rcEnzyme3).frame(width: 78)
                        Text(c.t("载体CDS", "Vec CDS")).font(.callout); TextField(c.t("起", "S"), text: $s.rcVectorCdsStart).frame(width: 48); TextField(c.t("止", "E"), text: $s.rcVectorCdsEnd).frame(width: 48)
                        Spacer(minLength: 0)
                    }
                    HStack(spacing: 10) {
                        Toggle(c.t("自动补框", "Fix Frame"), isOn: $s.rcAutoFixFrame).font(.callout)
                        Toggle(c.t("环状", "Circular"), isOn: $s.cloneCircular).font(.callout)
                        Toggle(c.t("保存到项目", "Save"), isOn: $s.saveConstruct).font(.callout).disabled(c.pid.isEmpty)
                        Spacer()
                        Button(c.t("设计双酶切克隆", "Design Restriction")) {
                            c.work(c.t("双酶切克隆设计", "Restriction-ligation design")) { try await runRestrictionCloning() }
                        }.buttonStyle(.borderedProminent).disabled(
                            (s.rcVectorID.isEmpty && s.rcVectorRaw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) ||
                            (s.rcInsertID.isEmpty && s.rcInsertRaw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) || c.busy
                        )
                    }
                }
            } else if s.cloningKind == "mutagenesis" {
                HStack {
                    Text(c.t("起点", "Start")); TextField("30", text: $s.mutStart).frame(width: 60)
                    Text(c.t("终点", "End")); TextField("33", text: $s.mutEnd).frame(width: 60)
                    Text(c.t("替换碱基（空=缺失）", "Replacement (empty=del)")); TextField("GCG", text: $s.mutReplacement).font(.system(.body, design: .monospaced)).frame(width: 130)
                    Picker(c.t("策略", "Mode"), selection: $s.mutStrategy) {
                        Text(c.t("双向均生成", "Both")).tag("both")
                        Text(c.t("背靠背 Q5", "Back-to-Back (Q5)")).tag("back_to_back")
                        Text(c.t("重叠 QuikChange", "Overlapping (QuikChange)")).tag("overlapping")
                    }.frame(width: 238)
                }
                HStack {
                    Text(c.t("可选 CDS 校验起止", "Optional CDS [start, end)")); TextField(c.t("起", "Start"), text: $s.mutCdsStart).frame(width: 60); TextField(c.t("止", "End"), text: $s.mutCdsEnd).frame(width: 60)
                    TextField(c.t("突变体名称", "Mutant name"), text: $s.constructName).frame(width: 170)
                    Toggle(c.t("保存到项目", "Save to Project"), isOn: $s.saveConstruct).disabled(c.pid.isEmpty)
                    Spacer()
                    Button(c.t("设计突变引物", "Design Mutagenesis")) { c.work(c.t("定点突变设计", "Mutagenesis design")) { try await runMutagenesis() } }
                        .disabled(c.sid.isEmpty || c.busy)
                }
            } else {
                HStack {
                    Menu(c.t("添加当前项目序列作为部件", "Add Project Sequence Part")) {
                        ForEach(Array(c.nav.sequences.enumerated()), id: \.offset) { _, row in
                            Button(str(row, "name") + " (\(num(row, "length")) bp)") {
                                s.cloneParts.append((name: str(row, "name"), sequenceID: str(row, "id"), rawSeq: ""))
                            }
                        }
                    }.disabled(c.nav.sequences.isEmpty)
                    TextField(c.t("自定义部件名", "Part name"), text: $s.customPartName).frame(width: 100)
                    TextField(c.t("或粘贴 DNA 序列", "Or paste DNA sequence"), text: $s.customPartSeq).font(.system(.callout, design: .monospaced))
                    Button(c.t("加入部件", "Add Part")) {
                        let clean = s.customPartSeq.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !clean.isEmpty else { return }
                        s.cloneParts.append((name: s.customPartName.isEmpty ? "Part\(s.cloneParts.count + 1)" : s.customPartName,
                                             sequenceID: nil, rawSeq: clean))
                        s.customPartSeq = ""
                    }
                    Button(c.t("清空", "Clear")) { s.cloneParts = [] }
                }
                HStack(spacing: 6) {
                    Text(c.t("组装顺序（\(s.cloneParts.count) 部件）：", "Assembly order (\(s.cloneParts.count) parts):")).font(.callout).foregroundStyle(.secondary)
                    ScrollView(.horizontal) {
                        HStack {
                            ForEach(Array(s.cloneParts.enumerated()), id: \.offset) { i, part in
                                HStack(spacing: 3) {
                                    Text("\(i + 1). \(part.name)").font(.callout.bold())
                                    Button("×") { s.cloneParts.remove(at: i) }.buttonStyle(.borderless)
                                }.padding(.horizontal, 6).padding(.vertical, 2).background(.regularMaterial, in: Capsule())
                            }
                        }
                    }.frame(height: 26)
                }
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Toggle(c.t("环状", "Circular"), isOn: $s.cloneCircular).font(.callout).fixedSize()
                        if s.cloningKind == "gibson" {
                            Toggle(c.t("自适应 Tm", "Adaptive Tm"), isOn: $s.gibsonAdaptive).font(.callout).fixedSize()
                            if s.gibsonAdaptive {
                                Text(c.t("目标重叠 Tm", "Overlap Tm")).font(.callout); TextField("54", text: $s.gibsonTargetOverlapTm).frame(width: 44)
                            } else {
                                Text(c.t("固定重叠 bp", "Overlap bp")).font(.callout); TextField("24", text: $s.gibsonOverlap).frame(width: 44)
                            }
                        } else {
                            Picker(c.t("酶", "Enzyme"), selection: $s.ggEnzyme) {
                                ForEach(["BsaI", "BsmBI", "Esp3I", "BbsI", "PaqCI", "SapI"], id: \.self) { Text($0).tag($0) }
                            }.frame(width: 130)
                            Picker(c.t("模式", "Mode"), selection: $s.ggMode) {
                                Text(c.t("标准高保真", "High-Fidelity")).tag("scarred")
                                Text(c.t("无缝", "Seamless")).tag("seamless")
                            }.frame(width: 160)
                            TextField("6", text: $s.ggOptCount).frame(width: 34)
                            Button(c.t("优选末端", "Opt Overhangs")) {
                                c.work(c.t("Pryor 256×256 末端优选", "Optimize GG overhangs")) { try await runOptimizeGGOverhangs() }
                            }.fixedSize(horizontal: true, vertical: false).disabled(s.ggEnzyme == "SapI" || c.busy)
                        }
                        Spacer(minLength: 0)
                    }
                    HStack(spacing: 8) {
                        Text(c.t("退火 Tm", "Anneal Tm")).font(.callout); TextField("60", text: $s.cloneTm).frame(width: 44)
                        TextField(c.t("产物名称", "Construct name"), text: $s.constructName).frame(width: 150)
                        Toggle(c.t("保存到项目", "Save"), isOn: $s.saveConstruct).font(.callout).disabled(c.pid.isEmpty)
                        Spacer()
                        Button(c.t("设计组装", "Design Assembly")) { c.work(c.t("克隆组装设计", "Assembly design")) { try await runAssembly() } }
                            .buttonStyle(.borderedProminent)
                            .disabled(s.cloneParts.count < 2 || c.busy)
                    }
                }
            }
            CloningStructuredView(c: c, res: s.cloningResult, rawText: s.cloningOutput)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    var codonTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "多目标滑窗密码子优化（CAI + 50 bp 滑窗 GC 均衡 + 5′ 端低发夹 + 避开重复/隐性基序/限制酶），并支持 IDT/Twist 风格基因合成复杂度自检。",
                "Multi-objective sliding-window codon optimization (CAI + 50 bp GC balance + 5′ hairpin reduction + repeat/motif/enzyme avoidance) with IDT/Twist-style synthesis complexity check."
            )).font(.callout).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker(c.t("输入类型", "Input"), selection: $s.codonInputIsDNA) {
                        Text(c.t("蛋白质氨基酸序列", "Protein (AA)")).tag(false)
                        Text(c.t("DNA 编码序列 (CDS)", "DNA CDS")).tag(true)
                    }.frame(width: 236)
                    Picker(c.t("宿主", "Host"), selection: $s.codonHost) {
                        Text("E. coli").tag("ecoli")
                        Text("Yeast").tag("yeast")
                        Text("Human").tag("human")
                        Text("Mouse").tag("mouse")
                        Text("CHO").tag("cho")
                    }.frame(width: 145)
                    Picker(c.t("求解器", "Solver"), selection: $s.codonSolver) {
                        Text("DP+SA").tag("dp_sa")
                        Text(c.t("贪心", "Greedy")).tag("greedy")
                    }.frame(width: 150)
                    Spacer(minLength: 0)
                }
                HStack(spacing: 8) {
                    Text(c.t("GC%", "GC%")).font(.callout); TextField("45", text: $s.codonGcMin).frame(width: 38); Text("–"); TextField("55", text: $s.codonGcMax).frame(width: 38)
                    Toggle(c.t("5′ 发夹优化", "5′ HP Opt"), isOn: $s.codonOpt5pHairpin).font(.callout)
                    Toggle(c.t("含终止子", "Stop"), isOn: $s.codonIncludeStop).font(.callout)
                    Text(c.t("避开酶切", "Avoid")).font(.callout); TextField("BsaI,EcoRI,BamHI", text: $s.codonAvoid).frame(minWidth: 130, maxWidth: 200)
                    Spacer(minLength: 0)
                }
            }
            TextEditor(text: $s.codonInput)
                .font(.system(.body, design: .monospaced))
                .frame(height: 92)
                .border(.secondary.opacity(0.3))
            HStack(spacing: 8) {
                TextField(c.t("保存名称", "Save name"), text: $s.codonName).frame(width: 150)
                Toggle(c.t("保存到项目", "Save to Project"), isOn: $s.saveConstruct).font(.callout).disabled(c.pid.isEmpty)
                Spacer()
                Button(c.t("合成复杂度自检", "Synthesis Check")) { c.work(c.t("合成复杂度自检", "Synthesis check")) { try await runSynthesisCheck() } }
                    .disabled(c.sid.isEmpty || c.busy)
                Button(c.t("执行密码子优化", "Optimize Codons")) { c.work(c.t("多目标密码子优化", "Codon optimization")) { try await runCodonOptimize() } }
                    .buttonStyle(.borderedProminent)
                    .disabled(s.codonInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || c.busy)
            }
            CodonStructuredView(
                c: c,
                codon: s.codonResult,
                synth: s.synthResult,
                targetGcMin: Double(s.codonGcMin) ?? 45.0,
                targetGcMax: Double(s.codonGcMax) ?? 55.0,
                rawText: s.codonOutput
            ).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    var crisprTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "在当前打开序列（线性/环状）上设计 SpCas9 (NGG)、SaCas9 (NNGRRT) 或 Cas12a (TTTV) gRNA，过滤 Pol III TTTT 终止子，生成载体克隆退火寡核苷酸对并支持本地 BLAST+ 脱靶筛查。",
                "Design SpCas9 (NGG), SaCas9 (NNGRRT), or Cas12a (TTTV) guides on linear or circular DNA with Pol III TTTT filtering, cloning oligo pairs, and local BLAST+ off-target screening."
            )).font(.callout).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Picker(c.t("核酸酶", "Nuclease"), selection: $s.crisprNuclease) {
                        Text("SpCas9 (NGG)").tag("SpCas9")
                        Text("SaCas9 (NNGRRT)").tag("SaCas9")
                        Text("Cas12a (TTTV)").tag("Cas12a")
                    }.frame(width: 215)
                    .onChange(of: s.crisprNuclease) { _, next in
                        if next == "Cas12a" && s.crisprVector != "cas12a_bbsi" {
                            s.crisprVector = "cas12a_bbsi"
                        } else if next != "Cas12a" && s.crisprVector == "cas12a_bbsi" {
                            s.crisprVector = "px330_bbsi"
                        }
                    }
                    Picker(c.t("克隆载体", "Vector"), selection: $s.crisprVector) {
                        Text("pX330 / BbsI").tag("px330_bbsi")
                        Text("lentiCRISPR / BsmBI").tag("lenticrispr_bsmbi")
                        Text("Cas12a / BbsI").tag("cas12a_bbsi")
                    }.frame(width: 216)
                    Picker("tracrRNA", selection: $s.crisprTracr) {
                        Text("Chen2013").tag("Chen2013")
                        Text("Hsu2013").tag("Hsu2013")
                    }.frame(width: 165)
                    Spacer(minLength: 0)
                }
                HStack(spacing: 10) {
                    Toggle(c.t("过滤 Pol III TTTT", "Filter TTTT"), isOn: $s.crisprFilterTTTT).font(.callout)
                    Toggle(c.t("本地 BLAST+ & CFD 脱靶筛查", "BLAST+ & CFD Off-Target"), isOn: $s.crisprScreenBlast).font(.callout).disabled(c.design.refRelease.isEmpty)
                    Spacer()
                    Button(c.t("设计 gRNA", "Design gRNAs")) { c.work(c.t("CRISPR gRNA 设计", "CRISPR design")) { try await runCrisprDesign() } }
                        .buttonStyle(.borderedProminent)
                        .disabled(c.sid.isEmpty || c.busy)
                }
            }
            if !s.crisprSummary.isEmpty {
                Text(s.crisprSummary).font(.callout.bold())
            }
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 6) {
                    if s.crisprGuides.isEmpty {
                        ReadableEmptyState(
                            icon: "scissors",
                            title: c.t("尚未设计 CRISPR gRNA", "No CRISPR Guides Yet"),
                            message: c.t("在主界面打开 DNA 序列并选择核酸酶与克隆载体后，点击“设计 gRNA”获取打分排序靶点与退火寡核苷酸对。",
                                         "Open a DNA sequence in the main window and click Design gRNAs to get ranked guides and cloning oligo pairs.")
                        )
                    }
                    ForEach(Array(s.crisprGuides.enumerated()), id: \.offset) { _, g in
                        let oligos = g["cloning_oligos"] as? Object ?? [:]
                        let topO = str(oligos, "top_oligo_5to3"), botO = str(oligos, "bottom_oligo_5to3")
                        let score = (g["on_target_score"] as? Double).map { String(format: "%.1f", $0) } ?? "?"
                        let gc = (g["gc_percent"] as? Double).map { String(format: "%.0f%%", $0) } ?? "?"
                        let ot = g["off_target_screen"] as? Object
                        let otText = ot.map { obj -> String in
                            let cfd = (obj["cfd_specificity_score"] as? Double).map { String(format: " · CFD %.1f", $0) } ?? ""
                            return c.t(" · 脱靶 \(num(obj, "off_target_hits_count"))（高危 \(num(obj, "high_risk_off_targets"))）\(cfd)",
                                       " · Off-targets \(num(obj, "off_target_hits_count")) (high-risk \(num(obj, "high_risk_off_targets")))\(cfd)")
                        } ?? ""
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(c.t(
                                    "#\(num(g, "rank")) · 评分 \(score) · \(str(g, "spacer")) [\(str(g, "pam"))] · 链 \(num(g, "strand") > 0 ? "+" : "-") · 切点 \(num(g, "cut_position")) · GC \(gc)\(otText)",
                                    "#\(num(g, "rank")) · Score \(score) · \(str(g, "spacer")) [\(str(g, "pam"))] · Strand \(num(g, "strand") > 0 ? "+" : "-") · Cut \(num(g, "cut_position")) · GC \(gc)\(otText)"
                                )).font(.system(.callout, design: .monospaced).bold()).textSelection(.enabled)
                                Text("Top: \(topO)   |   Bottom: \(botO)")
                                    .font(.system(.subheadline, design: .monospaced)).foregroundStyle(.secondary).textSelection(.enabled)
                            }
                            Spacer()
                            Button(c.t("复制退火引物", "Copy Oligos")) {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString("Top: \(topO)\nBottom: \(botO)", forType: .string)
                                c.status = c.t("已复制 gRNA #\(num(g, "rank")) 退火克隆寡核苷酸对",
                                               "Copied gRNA #\(num(g, "rank")) cloning oligo pair")
                            }.controlSize(.small)
                        }.padding(6).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
                    }
                }
            }
        }
    }

    var wetlabTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollableStringTabBar(options: [
                ("pcr", c.t("PCR 预混", "PCR Mix")),
                ("assembly", c.t("组装摩尔比", "Assembly")),
                ("oligos", c.t("引物复溶", "Oligos")),
                ("plate", c.t("96/384 板图", "Plate")),
                ("bench", c.t("实验台工具", "Lab Bench")),
                ("gel", c.t("真实凝胶测算", "Real Gel")),
            ], selection: $s.wetlabMode)

            if s.wetlabMode == "bench" {
                LabBenchToolkitView(c: c, m8: c.m8State)
            } else if s.wetlabMode == "gel" {
                RealGelSizingView(c: c, m8: c.m8State)
            } else {
                wetlabLegacyBody
            }
        }
    }

    private var wetlabLegacyBody: some View {
        VStack(alignment: .leading, spacing: 8) {
            if s.wetlabMode == "pcr" {
                HStack {
                    Picker(c.t("聚合酶", "Polymerase"), selection: $s.wlPoly) {
                        Text("Q5 High-Fidelity").tag("Q5")
                        Text("Phusion HF").tag("Phusion")
                        Text("Phusion GC").tag("Phusion_GC")
                        Text("Taq").tag("Taq")
                        Text("KAPA HiFi").tag("KAPA_HiFi")
                        Text("PrimeSTAR GXL").tag("PrimeSTAR_GXL")
                    }.frame(width: 215)
                    Text(c.t("扩增子", "Amp")); TextField("1000", text: $s.wlAmpLen).frame(width: 55)
                    Text("µL"); TextField("25", text: $s.wlRxnVol).frame(width: 40)
                    Text("N"); TextField("4", text: $s.wlRxnCount).frame(width: 34)
                    Text("+"); TextField("1", text: $s.wlExtra).frame(width: 32)
                    Text("DMSO%"); TextField("0", text: $s.wlDmso).frame(width: 36)
                    Toggle(c.t("GC 增强", "GC Enh"), isOn: $s.wlGCEnhancer)
                }
                HStack {
                    TextField(c.t("Forward 引物 5'-3'", "Forward primer 5'-3'"), text: $s.wlFwd).font(.system(.callout, design: .monospaced))
                    TextField(c.t("Reverse 引物 5'-3'", "Reverse primer 5'-3'"), text: $s.wlRev).font(.system(.callout, design: .monospaced))
                    Button(c.t("计算 PCR 配液", "Compute PCR Mix")) { c.work(c.t("PCR 配液计算", "PCR mix")) { try await runWetlabPCR() } }
                        .buttonStyle(.borderedProminent).disabled(s.wlFwd.isEmpty || s.wlRev.isEmpty || c.busy)
                }
            } else if s.wetlabMode == "assembly" {
                HStack {
                    Picker(c.t("方法", "Method"), selection: $s.wlAsmMethod) {
                        Text("Gibson / HiFi").tag("gibson")
                        Text("Golden Gate").tag("golden_gate")
                    }.frame(width: 170)
                    Text(c.t("载体 bp", "Vector bp")); TextField("3000", text: $s.wlVecLen).frame(width: 60)
                    Text(c.t("载体 ng/µL", "Conc ng/µL")); TextField("50", text: $s.wlVecConc).frame(width: 55)
                    Text(c.t("载体用量 ng", "Mass ng")); TextField("50", text: $s.wlVecMass).frame(width: 50)
                    Text(c.t("总体系 µL", "Total µL")); TextField("20", text: $s.wlAsmVol).frame(width: 45)
                    Spacer()
                    Button(c.t("计算摩尔比加样", "Compute Assembly Mix")) { c.work(c.t("组装摩尔比计算", "Assembly mix")) { try await runWetlabAssembly() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
                Text(c.t("插入片段列表（每行：名称,长度bp,实测浓度ng/µL,摩尔比）：", "Inserts (one per line: name,length_bp,conc_ng_ul,molar_ratio):")).font(.callout).foregroundStyle(.secondary)
                TextEditor(text: $s.wlInsLines).font(.system(.callout, design: .monospaced)).frame(height: 65).border(.secondary.opacity(0.3))
            } else if s.wetlabMode == "oligos" {
                HStack {
                    Text(c.t("母液 µM", "Stock µM")); TextField("100", text: $s.wlStockUM).frame(width: 55)
                    Text(c.t("工作液 µM", "Working µM")); TextField("10", text: $s.wlWorkUM).frame(width: 50)
                    Picker(c.t("订购表格式", "Vendor Format"), selection: $s.wlVendor) {
                        Text(c.t("通用 CSV", "Generic CSV")).tag("generic")
                        Text("IDT TSV").tag("idt")
                        Text("GenScript CSV").tag("genscript")
                    }.frame(width: 212)
                    Spacer()
                    Button(c.t("计算复溶体积与订购单", "Compute Resuspension")) { c.work(c.t("引物复溶计算", "Oligo resuspension")) { try await runWetlabOligos() } }
                        .buttonStyle(.borderedProminent).disabled(c.busy)
                }
                Text(c.t("引物列表（每行：名称,序列5'->3',合成量nmol）：", "Oligos (one per line: name,sequence_5to3,yield_nmol):")).font(.callout).foregroundStyle(.secondary)
                TextEditor(text: $s.wlOligoLines).font(.system(.callout, design: .monospaced)).frame(height: 75).border(.secondary.opacity(0.3))
            } else {
                HStack {
                    TextField(c.t("板图标题", "Plate title"), text: $s.wlPlateTitle).frame(width: 135)
                    Picker(c.t("规格", "Format"), selection: $s.wlPlateFormat) {
                        Text(c.t("96 孔板", "96-well")).tag("96")
                        Text(c.t("384 孔板", "384-well")).tag("384")
                    }.frame(width: 140)
                    Picker(c.t("排布", "Fill"), selection: $s.wlPlateFillOrder) {
                        Text(c.t("按行", "Row")).tag("row")
                        Text(c.t("按列", "Column")).tag("column")
                    }.frame(width: 126)
                    Picker(c.t("酶", "Pol"), selection: $s.wlPoly) {
                        Text("Q5").tag("Q5")
                        Text("Phusion").tag("Phusion")
                        Text("Taq").tag("Taq")
                        Text("KAPA").tag("KAPA_HiFi")
                    }.frame(width: 132)
                    Text("Ta°C"); TextField("62", text: $s.wlPlateAnnealTm).frame(width: 38)
                    Spacer()
                    Button(c.t("生成板图与工作站表", "Generate Plate")) {
                        c.work(c.t("生成湿实验板图", "Generate plate layout")) { try await runWetlabPlateLayout() }
                    }.buttonStyle(.borderedProminent).disabled(c.busy)
                }
                Text(c.t("孔板样本（每行：样本名,扩增项目,角色[sample/ntc/positive/standard],复孔数）：",
                         "Plate samples (one per line: sample_name,assay_name,role[sample/ntc/positive/standard],replicates):"))
                    .font(.callout).foregroundStyle(.secondary)
                TextEditor(text: $s.wlPlateSamples).font(.system(.callout, design: .monospaced)).frame(height: 68).border(.secondary.opacity(0.3))
                if !s.wlPlateResult.isEmpty {
                    let card = s.wlPlateResult["thermocycler_card"] as? Object ?? [:]
                    HStack(spacing: 6) {
                        Text(c.t(
                            "已排布 \(num(s.wlPlateResult, "used_well_count"))/\(num(s.wlPlateResult, "capacity")) 孔 · Opentrons 移液 \(num(s.wlPlateResult, "opentrons_transfer_count")) 步",
                            "Assigned \(num(s.wlPlateResult, "used_well_count"))/\(num(s.wlPlateResult, "capacity")) wells · \(num(s.wlPlateResult, "opentrons_transfer_count")) Opentrons transfers"
                        )).font(.callout.bold())
                        Spacer()
                        Button(c.t("导出板图 SVG…", "Export SVG…")) {
                            do { try c.saveTextToDisk(str(s.wlPlateResult, "plate_svg"), suggested: "openmollab-plate.svg") }
                            catch { c.status = error.localizedDescription }
                        }.controlSize(.small)
                        Button(c.t("导出板图 CSV…", "Plate CSV…")) {
                            do { try c.saveTextToDisk(str(s.wlPlateResult, "plate_csv"), suggested: "openmollab-plate.csv") }
                            catch { c.status = error.localizedDescription }
                        }.controlSize(.small)
                        Button(c.t("Opentrons CSV…", "Opentrons CSV…")) {
                            do { try c.saveTextToDisk(str(s.wlPlateResult, "opentrons_csv"), suggested: "openmollab-opentrons.csv") }
                            catch { c.status = error.localizedDescription }
                        }.controlSize(.small)
                        Button(c.t("热循环卡 HTML…", "PCR Card HTML…")) {
                            do { try c.saveTextToDisk(str(card, "html"), suggested: "openmollab-thermocycler-card.html") }
                            catch { c.status = error.localizedDescription }
                        }.controlSize(.small)
                    }
                }
            }

            WetlabStructuredView(
                c: c,
                mode: s.wetlabMode,
                res: activeWetlabResult,
                rawText: s.wetlabOutput
            ).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    private var activeWetlabResult: Object {
        switch s.wetlabMode {
        case "pcr": return s.wlPcrResult.isEmpty ? s.wetlabResult : s.wlPcrResult
        case "assembly": return s.wlAsmResult.isEmpty ? s.wetlabResult : s.wlAsmResult
        case "oligos": return s.wlOligoResult.isEmpty ? s.wetlabResult : s.wlOligoResult
        case "plate": return s.wlPlateResult
        default: return s.wetlabResult
        }
    }

    var msaTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(c.t(
                "输入 2–20 条同源 DNA 序列（每行 `名称=序列` 或 FASTA 格式），执行本地 Biopython 多序列比对，识别保守区并一键调用 Primer3 设计通用引物。",
                "Enter 2–20 homologous DNA sequences (`Name=SEQ` per line or FASTA) for local Biopython MSA, conserved block detection, and conserved Primer3 design."
            )).font(.callout).foregroundStyle(.secondary)
            HStack {
                Button(c.t("载入当前项目全部序列", "Load Project Sequences")) {
                    c.work(c.t("载入项目序列到 MSA", "Load sequences for MSA")) { try await loadProjectSeqsForMSA() }
                }.disabled(c.pid.isEmpty || c.nav.sequences.count < 2 || c.busy)
                Picker(c.t("比对引擎", "Engine"), selection: $s.msaEngine) {
                    Text(c.t("自动 (MAFFT/MUSCLE/UPGMA)", "Auto (MAFFT/MUSCLE/UPGMA)")).tag("auto")
                    Text("MAFFT").tag("mafft")
                    Text("MUSCLE v5").tag("muscle")
                    Text(c.t("内置 UPGMA 渐进迭代", "Built-in UPGMA Progressive")).tag("progressive")
                    Text("Center-Star").tag("center_star")
                }.frame(width: 286)
                Spacer()
                Button(c.t("执行多序列比对", "Run MSA")) { c.work(c.t("多序列比对", "Run MSA")) { try await runMSA(designPrimers: false) } }
                    .disabled(s.msaInputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || c.busy)
                Button(c.t("在保守区设计通用引物", "Design Conserved Primers")) { c.work(c.t("保守区通用引物设计", "Conserved primers")) { try await runMSA(designPrimers: true) } }
                    .buttonStyle(.borderedProminent)
                    .disabled(s.msaInputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || c.busy)
            }
            TextEditor(text: $s.msaInputText)
                .font(.system(.callout, design: .monospaced))
                .frame(height: 115)
                .border(.secondary.opacity(0.3))
            MSAStructuredView(c: c, res: s.msaResult, rawText: s.msaOutput)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
        }
    }

    var libraryTab: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text(c.t("引物库与多重 PCR（二聚体筛查 / SADDLE / 平铺面板）", "Primer Library & Multiplex (Check / SADDLE / Tiled)")).font(.headline).lineLimit(1)
                    Spacer()
                    Button(c.t("刷新", "Refresh")) { c.work(c.t("刷新引物库", "Refresh library")) { try await refreshPairs() } }.disabled(c.pid.isEmpty || c.busy)
                    Button(c.t("导出 CSV…", "Export CSV…")) {
                        c.work(c.t("导出引物订购 CSV", "Export primer CSV")) {
                            try await c.save("/projects/" + c.pid + "/primer-pairs/export.csv", suggested: "openmollab-primers.csv")
                        }
                    }.disabled(c.pid.isEmpty || s.savedPairs.isEmpty || c.busy)
                }
                HStack(spacing: 6) {
                    Button(c.t("二聚体检查 (\(s.selectedPairIDs.count))", "Check (\(s.selectedPairIDs.count))")) {
                        c.work(c.t("多重 PCR 筛查", "Multiplex screen")) { try await runMultiplexCheck() }
                    }.disabled(s.selectedPairIDs.count < 2 || c.busy)
                    Button(c.t("SADDLE 多池拆分", "SADDLE Split")) {
                        c.work(c.t("SADDLE 面板优化", "SADDLE optimize")) { try await runSaddleOptimize() }
                    }.disabled(s.selectedPairIDs.count < 2 || c.busy)
                    Spacer(minLength: 8)
                    Text(c.t("扩增子", "Amp")).font(.callout); TextField("400", text: $s.tileAmpSize).frame(width: 48)
                    Text(c.t("池数", "Pools")).font(.callout); TextField("2", text: $s.tilePools).frame(width: 32)
                    Button(c.t("平铺多重面板", "Tiled Panel")) {
                        c.work(c.t("平铺多重 PCR 设计", "Tiled multiplex")) { try await runTiledMultiplex() }
                    }.buttonStyle(.borderedProminent).disabled(c.sid.isEmpty || c.busy)
                }
            }
            HStack {
                TextField(c.t("新引物对名", "Pair name"), text: $s.customPairName).frame(width: 120)
                TextField("Forward 5'-3'", text: $s.customPairF).font(.system(.callout, design: .monospaced))
                TextField("Reverse 5'-3'", text: $s.customPairR).font(.system(.callout, design: .monospaced))
                TextField(c.t("标签(逗号分隔)", "Tags (csv)"), text: $s.customPairTags).frame(width: 110)
                Button(c.t("手动录入", "Add Pair")) { c.work(c.t("保存自定义引物对", "Save primer pair")) { try await saveCustomPair() } }
                    .fixedSize(horizontal: true, vertical: false)
                    .disabled(c.pid.isEmpty || s.customPairName.isEmpty || s.customPairF.isEmpty || s.customPairR.isEmpty || c.busy)
            }
            HSplitView {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 6) {
                        if s.savedPairs.isEmpty {
                            Text(c.t("当前项目尚未保存引物对。设计引物后点击“保存报告”或在上方手动录入。",
                                     "No saved primer pairs yet. Save a report after design or add a custom pair above.")).font(.callout).foregroundStyle(.secondary)
                        }
                        ForEach(Array(s.savedPairs.enumerated()), id: \.offset) { _, row in
                            let id = str(row, "saved_pair_id")
                            HStack(alignment: .top) {
                                Toggle("", isOn: Binding(
                                    get: { s.selectedPairIDs.contains(id) },
                                    set: { if $0 { s.selectedPairIDs.insert(id) } else { s.selectedPairIDs.remove(id) } }
                                )).labelsHidden()
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(str(row, "name")).bold()
                                    Text("F: " + str(row, "forward_sequence")).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                                    Text("R: " + str(row, "reverse_sequence")).font(.system(.callout, design: .monospaced)).textSelection(.enabled)
                                }
                            }.padding(4).frame(maxWidth: .infinity, alignment: .leading)
                                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 4))
                        }
                    }
                }.frame(minWidth: 280, idealWidth: 380, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).clipped()
                MultiplexStructuredView(c: c, res: s.multiplexResult, rawText: s.multiplexOutput)
                    .frame(minWidth: 280, idealWidth: 380, maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).clipped()
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
            }
        }
    }

    // MARK: - Specialized Tab API Calls

    private func runAssembly() async throws {
        let partsPayload: [Object] = s.cloneParts.map { part in
            if let sid = part.sequenceID { return ["name": part.name, "project_id": c.pid, "sequence_id": sid] }
            return ["name": part.name, "sequence": part.rawSeq]
        }
        var body: Object = ["parts": partsPayload, "circular": s.cloneCircular, "target_anneal_tm_c": Double(s.cloneTm) ?? 60.0]
        if s.saveConstruct && !c.pid.isEmpty { body["save_to_project_id"] = c.pid }
        if !s.constructName.trimmingCharacters(in: .whitespaces).isEmpty { body["construct_name"] = s.constructName }
        let endpoint: String
        if s.cloningKind == "gibson" {
            body["adaptive_overlap"] = s.gibsonAdaptive
            if s.gibsonAdaptive { body["target_overlap_tm_c"] = Double(s.gibsonTargetOverlapTm) ?? 54.0 }
            else { body["overlap_bp"] = Int(s.gibsonOverlap) ?? 24 }
            endpoint = "/tools/cloning/gibson"
        } else {
            body["enzyme"] = s.ggEnzyme; body["mode"] = s.ggMode
            endpoint = "/tools/cloning/golden-gate"
        }
        let res = try await c.api(endpoint, "POST", body)
        s.cloningResult = res
        s.cloningOutput = pretty(res)
        if let saved = res["saved_sequence"] as? Object {
            c.nav.sequences = items(try await c.api("/projects/" + c.pid + "/sequences"))
            try await c.selectSequence(saved)
        }
    }

    private func runMutagenesis() async throws {
        guard let a = Int(s.mutStart), let b = Int(s.mutEnd) else {
            throw AppError(text: c.t("请输入整数起止坐标。", "Enter integer start and end coordinates."))
        }
        var body: Object = [
            "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
            "start": a, "end": b, "replacement": s.mutReplacement.trimmingCharacters(in: .whitespacesAndNewlines),
            "strategy": s.mutStrategy,
        ]
        if let cs = Int(s.mutCdsStart), let ce = Int(s.mutCdsEnd) { body["cds_start"] = cs; body["cds_end"] = ce }
        if s.saveConstruct && !c.pid.isEmpty { body["save_to_project_id"] = c.pid }
        if !s.constructName.trimmingCharacters(in: .whitespaces).isEmpty { body["construct_name"] = s.constructName }
        let res = try await c.api("/tools/cloning/mutagenesis", "POST", body)
        s.cloningResult = res
        s.cloningOutput = pretty(res)
        if let saved = res["saved_sequence"] as? Object {
            c.nav.sequences = items(try await c.api("/projects/" + c.pid + "/sequences"))
            try await c.selectSequence(saved)
        }
    }

    private func runOptimizeGGOverhangs() async throws {
        let res = try await c.api("/tools/cloning/golden-gate/overhangs", "POST", [
            "enzyme": s.ggEnzyme,
            "count": max(2, min(30, Int(s.ggOptCount) ?? 6)),
        ])
        s.cloningResult = res
        s.cloningOutput = pretty(res)
    }

    private func runRestrictionCloning() async throws {
        let vecPart: Object = !s.rcVectorRaw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? ["name": s.rcVectorName.isEmpty ? "Vector" : s.rcVectorName, "sequence": s.rcVectorRaw.trimmingCharacters(in: .whitespacesAndNewlines)]
            : ["name": s.rcVectorName.isEmpty ? "Vector" : s.rcVectorName, "project_id": c.pid, "sequence_id": s.rcVectorID]
        let insPart: Object = !s.rcInsertRaw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? ["name": s.rcInsertName.isEmpty ? "Insert" : s.rcInsertName, "sequence": s.rcInsertRaw.trimmingCharacters(in: .whitespacesAndNewlines)]
            : ["name": s.rcInsertName.isEmpty ? "Insert" : s.rcInsertName, "project_id": c.pid, "sequence_id": s.rcInsertID]
        var body: Object = [
            "vector": vecPart,
            "insert": insPart,
            "circular": s.cloneCircular,
            "auto_fix_frame": s.rcAutoFixFrame,
            "target_anneal_tm_c": Double(s.cloneTm) ?? 60.0,
        ]
        let e5 = s.rcEnzyme5.trimmingCharacters(in: .whitespacesAndNewlines)
        let e3 = s.rcEnzyme3.trimmingCharacters(in: .whitespacesAndNewlines)
        if !e5.isEmpty { body["enzyme_5p"] = e5 }
        if !e3.isEmpty { body["enzyme_3p"] = e3 }
        if let cs = Int(s.rcVectorCdsStart), let ce = Int(s.rcVectorCdsEnd) {
            body["vector_cds_start"] = cs; body["vector_cds_end"] = ce
        }
        if s.saveConstruct && !c.pid.isEmpty { body["save_to_project_id"] = c.pid }
        if !s.constructName.trimmingCharacters(in: .whitespaces).isEmpty { body["construct_name"] = s.constructName }
        let res = try await c.api("/tools/cloning/restriction-ligation", "POST", body)
        s.cloningResult = res
        s.cloningOutput = pretty(res)
        if let saved = res["saved_sequence"] as? Object {
            c.nav.sequences = items(try await c.api("/projects/" + c.pid + "/sequences"))
            try await c.selectSequence(saved)
        }
    }

    private func runCodonOptimize() async throws {
        let avoid = s.codonAvoid.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        var body: Object = [
            "host": s.codonHost, "solver": s.codonSolver, "avoid_enzymes": avoid, "include_stop": s.codonIncludeStop,
            "target_gc_min": Double(s.codonGcMin) ?? 45.0,
            "target_gc_max": Double(s.codonGcMax) ?? 55.0,
            "optimize_five_prime_hairpin": s.codonOpt5pHairpin,
        ]
        if s.codonInputIsDNA { body["dna_cds"] = s.codonInput } else { body["protein_sequence"] = s.codonInput }
        if s.saveConstruct && !c.pid.isEmpty { body["save_to_project_id"] = c.pid }
        if !s.codonName.trimmingCharacters(in: .whitespaces).isEmpty { body["construct_name"] = s.codonName }
        let res = try await c.api("/tools/codon-optimize", "POST", body)
        s.codonResult = res
        s.synthResult = [:]
        s.codonOutput = pretty(res)
        if let saved = res["saved_sequence"] as? Object {
            c.nav.sequences = items(try await c.api("/projects/" + c.pid + "/sequences"))
            try await c.selectSequence(saved)
        }
    }

    private func runSynthesisCheck() async throws {
        let res = try await c.api("/tools/synthesis-check", "POST", [
            "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
        ])
        s.synthResult = res
        s.codonResult = [:]
        s.codonOutput = pretty(res)
    }

    private func runCrisprDesign() async throws {
        var body: Object = [
            "project_id": c.pid, "sequence_id": c.sid, "revision": num(c.nav.sequence, "revision"),
            "nuclease": s.crisprNuclease, "tracr_rna": s.crisprTracr,
            "vector_preset": s.crisprVector, "filter_pol3_terminator": s.crisprFilterTTTT,
        ]
        if s.crisprScreenBlast && !c.design.refRelease.isEmpty { body["reference_release_id"] = c.design.refRelease }
        let res = try await c.api("/tools/crispr", "POST", body)
        s.crisprGuides = res["candidates"] as? [Object] ?? []
        s.crisprSummary = c.t(
            "\(str(res, "nuclease")) (\(str(res, "pam_motif")))：共扫描 \(num(res, "total_matching_guides")) 个候选，显示前 \(num(res, "returned_guides")) 个",
            "\(str(res, "nuclease")) (\(str(res, "pam_motif"))): \(num(res, "total_matching_guides")) matched, showing top \(num(res, "returned_guides"))"
        )
    }

    private func runWetlabPCR() async throws {
        let res = try await c.api("/tools/wetlab/pcr-mix", "POST", [
            "polymerase": s.wlPoly,
            "forward_primer": s.wlFwd.trimmingCharacters(in: .whitespacesAndNewlines),
            "reverse_primer": s.wlRev.trimmingCharacters(in: .whitespacesAndNewlines),
            "amplicon_length_bp": Int(s.wlAmpLen) ?? 1000,
            "reaction_volume_ul": Double(s.wlRxnVol) ?? 25.0,
            "reaction_count": Int(s.wlRxnCount) ?? 4,
            "extra_reactions": Double(s.wlExtra) ?? 1.0,
            "include_gc_enhancer": s.wlGCEnhancer,
            "dmso_percent": Double(s.wlDmso) ?? 0.0,
        ])
        s.wlPcrResult = res
        s.wetlabResult = res
        s.wetlabOutput = pretty(res)
    }

    private func runWetlabAssembly() async throws {
        var inserts: [Object] = []
        for line in s.wlInsLines.split(separator: "\n") {
            let parts = line.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
            guard parts.count >= 3, let bp = Int(parts[1]), let conc = Double(parts[2]) else { continue }
            let ratio = parts.count >= 4 ? (Double(parts[3]) ?? 2.0) : 2.0
            inserts.append(["name": parts[0], "length_bp": bp, "conc_ng_ul": conc, "molar_ratio": ratio])
        }
        guard !inserts.isEmpty else {
            throw AppError(text: c.t("请至少填写 1 行格式为 名称,bp,ng/µL,摩尔比 的插入片段。", "Enter at least 1 insert line: name,length_bp,conc_ng_ul,molar_ratio."))
        }
        let res = try await c.api("/tools/wetlab/assembly-mix", "POST", [
            "method": s.wlAsmMethod,
            "vector_length_bp": Int(s.wlVecLen) ?? 3000,
            "vector_conc_ng_ul": Double(s.wlVecConc) ?? 50.0,
            "vector_mass_ng": Double(s.wlVecMass) ?? 50.0,
            "inserts": inserts,
            "total_volume_ul": Double(s.wlAsmVol) ?? 20.0,
        ])
        s.wlAsmResult = res
        s.wetlabResult = res
        s.wetlabOutput = pretty(res)
    }

    private func runWetlabOligos() async throws {
        var oligos: [Object] = []
        for line in s.wlOligoLines.split(separator: "\n") {
            let parts = line.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
            guard parts.count >= 2 else { continue }
            let nmol = parts.count >= 3 ? (Double(parts[2]) ?? 25.0) : 25.0
            oligos.append(["name": parts[0], "sequence": parts[1], "yield_nmol": nmol])
        }
        guard !oligos.isEmpty else {
            throw AppError(text: c.t("请按 名称,序列,nmol 格式填写至少 1 条寡核苷酸。", "Enter at least 1 oligo line: name,sequence,yield_nmol."))
        }
        let res = try await c.api("/tools/wetlab/oligos", "POST", [
            "oligos": oligos,
            "target_stock_um": Double(s.wlStockUM) ?? 100.0,
            "working_stock_um": Double(s.wlWorkUM) ?? 10.0,
            "vendor_format": s.wlVendor,
        ])
        s.wlOligoResult = res
        s.wetlabResult = res
        s.wetlabOutput = str(res, "order_sheet") + "\n---\n" + pretty(res)
    }

    private func runWetlabPlateLayout() async throws {
        var samples: [Object] = []
        let validRoles = Set(["sample", "ntc", "positive", "standard"])
        for rawLine in s.wlPlateSamples.split(separator: "\n") {
            let parts = rawLine.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
            guard !parts.isEmpty, !parts[0].isEmpty else { continue }
            let assay = parts.count >= 2 && !parts[1].isEmpty ? parts[1] : "PCR"
            let rawRole = parts.count >= 3 ? parts[2].lowercased() : "sample"
            let role = validRoles.contains(rawRole) ? rawRole : "sample"
            let reps = parts.count >= 4 ? max(1, min(96, Int(parts[3]) ?? 1)) : 1
            samples.append([
                "sample_name": parts[0],
                "assay_name": assay,
                "role": role,
                "replicates": reps,
            ])
        }
        guard !samples.isEmpty else {
            throw AppError(text: c.t("请至少填写 1 行孔板样本（样本名,项目,角色,复孔数）。", "Enter at least 1 plate sample line (sample,assay,role,replicates)."))
        }
        let res = try await c.api("/tools/wetlab/plate-layout", "POST", [
            "title": s.wlPlateTitle.trimmingCharacters(in: .whitespaces).isEmpty ? "PCR Plate" : s.wlPlateTitle,
            "plate_format": s.wlPlateFormat,
            "fill_order": s.wlPlateFillOrder,
            "samples": samples,
            "polymerase": s.wlPoly,
            "anneal_tm_c": Double(s.wlPlateAnnealTm) ?? 62.0,
            "amplicon_length_bp": Int(s.wlAmpLen) ?? 1000,
            "reaction_volume_ul": Double(s.wlRxnVol) ?? 25.0,
        ])
        s.wlPlateResult = res
        let card = res["thermocycler_card"] as? Object ?? [:]
        s.wetlabOutput = str(card, "markdown") + "\n--- Plate CSV ---\n" + str(res, "plate_csv") + "\n--- Opentrons CSV ---\n" + str(res, "opentrons_csv")
    }

    private func loadProjectSeqsForMSA() async throws {
        var lines: [String] = []
        for row in c.nav.sequences.prefix(12) {
            let full = try await c.api("/sequences/" + str(row, "id"))
            lines.append("\(str(full, "name"))=\(str(full, "sequence"))")
        }
        s.msaInputText = lines.joined(separator: "\n")
    }

    private func parseMSASequences() throws -> [Object] {
        let trimmed = s.msaInputText.trimmingCharacters(in: .whitespacesAndNewlines)
        var out: [Object] = []
        if trimmed.hasPrefix(">") {
            var curName = "", curSeq = ""
            for rawLine in trimmed.split(separator: "\n") {
                let line = rawLine.trimmingCharacters(in: .whitespaces)
                if line.hasPrefix(">") {
                    if !curName.isEmpty && !curSeq.isEmpty { out.append(["name": curName, "sequence": curSeq]) }
                    curName = String(line.dropFirst()).trimmingCharacters(in: .whitespaces)
                    curSeq = ""
                } else {
                    curSeq += line
                }
            }
            if !curName.isEmpty && !curSeq.isEmpty { out.append(["name": curName, "sequence": curSeq]) }
        } else {
            for rawLine in trimmed.split(separator: "\n") {
                let parts = rawLine.split(separator: "=", maxSplits: 1)
                if parts.count == 2 {
                    out.append(["name": parts[0].trimmingCharacters(in: .whitespaces),
                                "sequence": parts[1].trimmingCharacters(in: .whitespaces)])
                }
            }
        }
        guard out.count >= 2 else {
            throw AppError(text: c.t("请提供至少 2 条序列（NAME=DNA 或 FASTA 格式）。", "Provide at least 2 sequences (NAME=DNA or FASTA format)."))
        }
        return out
    }

    private func runMSA(designPrimers: Bool) async throws {
        let seqs = try parseMSASequences()
        let endpoint = designPrimers ? "/tools/msa/primers" : "/tools/msa"
        let res = try await c.api(endpoint, "POST", ["sequences": seqs, "engine": s.msaEngine])
        s.msaResult = res
        s.msaOutput = pretty(res)
    }

    func refreshPairs() async throws {
        guard !c.pid.isEmpty else { return }
        s.savedPairs = items(try await c.api("/projects/" + c.pid + "/primer-pairs?limit=200"))
    }

    private func saveCustomPair() async throws {
        let tags = s.customPairTags.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        var body: Object = [
            "name": s.customPairName.trimmingCharacters(in: .whitespaces),
            "forward": s.customPairF.trimmingCharacters(in: .whitespacesAndNewlines),
            "reverse": s.customPairR.trimmingCharacters(in: .whitespacesAndNewlines),
            "tags": tags,
        ]
        if !c.sid.isEmpty { body["sequence_id"] = c.sid; body["revision"] = num(c.nav.sequence, "revision") }
        _ = try await c.api("/projects/" + c.pid + "/primer-pairs/custom", "POST", body)
        s.customPairName = ""; s.customPairF = ""; s.customPairR = ""; s.customPairTags = ""
        try await refreshPairs()
    }

    private func runMultiplexCheck() async throws {
        let chosen = s.savedPairs.filter { s.selectedPairIDs.contains(str($0, "saved_pair_id")) }
        let pairs: [Object] = chosen.map {
            ["name": str($0, "name"), "forward": str($0, "forward_sequence"), "reverse": str($0, "reverse_sequence")]
        }
        let res = try await c.api("/primers/panel/check", "POST", ["pairs": pairs])
        s.multiplexResult = res
        s.multiplexOutput = pretty(res)
    }

    private func runSaddleOptimize() async throws {
        let chosen = s.savedPairs.filter { s.selectedPairIDs.contains(str($0, "saved_pair_id")) }
        let targets: [Object] = chosen.map {
            [
                "name": str($0, "name"),
                "candidates": [["forward": str($0, "forward_sequence"), "reverse": str($0, "reverse_sequence")]],
            ]
        }
        let pools = max(1, min(8, Int(s.tilePools) ?? 2))
        let res = try await c.api("/primers/panel/optimize", "POST", [
            "targets": targets,
            "pool_count": pools,
        ])
        s.multiplexResult = res
        s.multiplexOutput = pretty(res)
    }

    private func runTiledMultiplex() async throws {
        let res = try await c.api("/primers/panel/tile", "POST", [
            "project_id": c.pid,
            "sequence_id": c.sid,
            "revision": num(c.nav.sequence, "revision"),
            "amplicon_size_bp": max(120, min(5000, Int(s.tileAmpSize) ?? 400)),
            "pool_count": max(1, min(4, Int(s.tilePools) ?? 2)),
        ])
        s.multiplexResult = res
        s.multiplexOutput = pretty(res)
    }

    // MARK: - Full 10-Tab Live Demo Populator (Read-Only Compute, Zero DB Pollution)

    func populateAllTabsDemo() async throws {
        s.demoPopulated = true
        let activeSeq = str(c.nav.sequence, "sequence").uppercased()
        let activeRev = num(c.nav.sequence, "revision")
        let hasActive = !c.pid.isEmpty && !c.sid.isEmpty && activeSeq.count >= 120
        try await demoPopulateTabs1To4(activeSeq: activeSeq, activeRev: activeRev, hasActive: hasActive)
        try await demoPopulateTabs5To7(activeSeq: activeSeq, activeRev: activeRev, hasActive: hasActive)
        try await demoPopulateTabs8To10(activeSeq: activeSeq, hasActive: hasActive)
        c.status = c.t(
            "已为全部 10 个模块（热力学→表观/等温/RNA）载入实时计算演示数据",
            "Populated live computed demo results across all 10 studio tabs"
        )
    }

    private func demoPopulateTabs1To4(activeSeq: String, activeRev: Int, hasActive: Bool) async throws {
        let chars = Array(activeSeq)
        let fPrimer: String
        let rPrimer: String
        let pPrimer: String
        if chars.count >= 380 {
            fPrimer = String(chars[40..<60])
            rPrimer = reverseComplement(String(chars[320..<340]))
            pPrimer = String(chars[150..<174])
        } else {
            fPrimer = "ATGGTGAGCAAGGGCGAGGA"
            rPrimer = "CTTGTACAGCTCGTCCATGC"
            pPrimer = "CACCATCTTCTTCAAGGACGACGG"
        }
        s.oligoF = fPrimer
        s.oligoR = rPrimer
        s.oligoP = pPrimer
        s.thermoPoly = "neb_q5"
        if let res = try? await c.api("/tools/thermo", "POST", [
            "forward": fPrimer,
            "reverse": rPrimer,
            "probe": pPrimer,
            "temperature_c": 37.0,
            "conditions": ["polymerase": "neb_q5", "dmso_percent": 0.0],
        ]) {
            s.thermoResult = res
            s.thermoOutput = pretty(res)
        }
        if hasActive, let res = try? await c.api("/tools/pcr", "POST", [
            "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
            "forward": fPrimer, "reverse": rPrimer,
            "product_min": 50, "product_max": 5000, "max_mismatches": 0,
        ]) {
            s.pcrResult = res
        }

        // Tab 2: Primer Workflows (all sub-tabs)
        let w = c.workflowState
        w.manualStart = "40"
        w.manualLength = "20"
        w.manualStrand = 1
        w.manualPartner = rPrimer
        if hasActive {
            if let res = try? await c.api("/tools/primers/manual-evaluate", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "start": 40, "length": 20, "strand": 1, "target_tm_c": 60.0,
                "false_priming_max_mismatches": 5, "partner_sequence": rPrimer,
                "conditions": ["polymerase": "standard"],
            ]) { w.manualResult = res }
            if let res = try? await c.api("/tools/primers/template-structure", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "window_bp": 60, "step_bp": 15, "dg_threshold_kcal_mol": -4.5,
            ]) {
                w.tsResult = res
                w.tsOutput = pretty(res)
            }
            if let res = try? await c.api("/tools/primers/walking", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "read_length_bp": 600, "overlap_bp": 100, "strand_mode": "both", "target_tm_c": 58.0,
            ]) {
                w.walkOrderCSV = str(res, "order_csv")
                w.walkResult = res
                w.walkOutput = pretty(res)
            }
            if let res = try? await c.api("/tools/primers/nested", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "mode": "nested", "outer_product_min": 300, "outer_product_max": 950,
                "inner_product_min": 100, "inner_product_max": 280,
            ]) {
                w.nestedResult = res
                w.nestedOutput = pretty(res)
            }
            let snpPos = min(180, max(60, chars.count / 2))
            if snpPos < chars.count {
                let refBase = String(chars[snpPos])
                let altMap: [String: String] = ["A": "G", "G": "A", "C": "T", "T": "C"]
                let altBase = altMap[refBase] ?? "G"
                w.snpSpecs = "\(snpPos):\(refBase):\(altBase):DemoSNP"
                if let res = try? await c.api("/tools/primers/snp-genotyping", "POST", [
                    "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                    "snps": [["position": snpPos, "ref_base": refBase, "alt_base": altBase, "label": "DemoSNP"]],
                    "mode": "both", "destabilizing_mismatch": "auto",
                ]) {
                    w.snpResult = res
                    w.snpOutput = pretty(res)
                }
            }
            if !c.design.refRelease.isEmpty, let res = try? await c.api("/tools/primers/homology-masked", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "reference_release_id": c.design.refRelease,
                "min_identity_percent": 80.0, "min_hit_length_bp": 25,
            ]) {
                w.homResult = res
                w.homOutput = pretty(res)
            }
        }
        w.degSourceMode = "protein"
        w.degInput = "MCHYFNKMQWMWCHYFNKMQWYHCFKMDEWYNQFMHCKWMWMWCHYFNKMQWYHCFKMWMW"
        if let res = try? await c.api("/tools/primers/degenerate", "POST", [
            "protein_sequence": w.degInput,
            "max_degeneracy": 64, "three_prime_exact_bp": 5, "target_tm_c": 58.0,
        ]) {
            w.degResult = res
            w.degOutput = pretty(res)
        }

        c.isoformState.loadDemoIsoforms()
        c.isoformState.mode = "discriminating"
        let isoPayload: [Object] = c.isoformState.items.map { ["name": $0.name, "sequence": $0.sequence] }
        if let res = try? await c.api("/tools/primers/isoform-rt-pcr", "POST", [
            "isoforms": isoPayload, "mode": "discriminating", "target_isoform_index": 0,
            "product_min": 80, "product_max": 600, "min_size_difference_bp": 40,
            "target_tm_c": 60.0, "gel_agarose_percent": 2.0, "conditions": ["polymerase": "standard"],
        ]) { c.isoformState.result = res }

        // Tab 3: ORF, Protein & Restriction Digest
        let egfpAA = "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTLTYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITLGMDELYK"
        s.proteinInput = egfpAA
        if hasActive {
            if let res = try? await c.api("/tools/orfs", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev, "min_aa": 30,
            ]) {
                s.orfs = res["orfs"] as? [Object] ?? []
                s.sdsBands = s.orfs.prefix(12).enumerated().compactMap { idx, row in
                    guard let kda = row["molecular_weight_kda"] as? Double else { return nil }
                    return (label: "ORF\(idx + 1)", kda: kda)
                }
            }
            let protSeq = (s.orfs.first.map { str($0, "protein_sequence") }).flatMap { $0.isEmpty ? nil : $0 } ?? egfpAA
            let protName = s.orfs.first.map { "ORF1 (\(num($0, "length_aa")) aa)" } ?? "eGFP (239 aa)"
            if let res = try? await c.api("/tools/protein/properties", "POST", [
                "protein_sequence": protSeq, "ph": 7.4, "name": protName,
            ]) {
                s.proteinProps = res
                if s.sdsBands.isEmpty, let kda = res["molecular_weight_kda"] as? Double {
                    s.sdsBands = [(label: protName, kda: kda)]
                }
            }
            if let scanRes = try? await c.api("/tools/restriction", "POST", [
                "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                "unique_only": true, "type_iis_only": false, "min_recognition_length": 6,
            ]) {
                let sites = scanRes["sites"] as? [Object] ?? []
                s.restSites = sites
                let pickNames = sites.prefix(2).map { str($0, "enzyme") }.filter { !$0.isEmpty }
                if !pickNames.isEmpty {
                    s.restDigestInput = pickNames.joined(separator: ",")
                    if let digRes = try? await c.api("/tools/restriction", "POST", [
                        "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
                        "unique_only": true, "type_iis_only": false, "min_recognition_length": 6,
                        "digest_enzymes": pickNames,
                    ]), let dObj = digRes["digest"] as? Object {
                        s.digestFragments = dObj["fragments"] as? [Object] ?? []
                        let sizes = (dObj["fragment_sizes_bp"] as? [Int] ?? []).map { "\($0) bp" }.joined(separator: ", ")
                        s.digestSummary = c.t(
                            "共 \(num(dObj, "total_cuts")) 个切点 · \(num(dObj, "fragment_count")) 条片段：\(sizes)",
                            "\(num(dObj, "total_cuts")) cuts · \(num(dObj, "fragment_count")) fragments: \(sizes)"
                        )
                    }
                }
            }
        }

        // Tab 4: Cloning (Gibson Assembly — read-only preview, does not spam DB)
        s.cloningKind = "gibson"
        s.saveConstruct = false
        let part1 = "GCTAGCATAACCCCTTGGGGCCTCTAAACGGGTCTTGAGGGGTTTTTTGCTGAAAGGAGGAACTATATCCGGATTGGCGAATGGGACGCGCCCTGTAGCGGCGCATTAAGCGCGGCGGGTGTGGTGGTTACGCGCAGCGTGACCGCTACACTTGCCAGCGCCCTAGCGCCCGCTCCTTTCGCTTTCTTCCCTTCCTTTCTCGCCACGTTCGCCGGCTTTCCCCGTCAAGCTCTAAATCGGGGGCTCCCTTTAGGGTTCCGATTTAGTGCTTTACGGCACCTCGACCCCAAAAAACTTGATTAGGGTGATGGTTCACGTAGTGGGCCATCGCCCTGATAGACGGTTTTTCGCCCTTTGACGTTGGAGTCCACGTTCTTTAATAGTGGACTCTTGTTCCAAACTGGAACAACACTCAACCCTATCTCGGTCTATTCTTTTGATTTATAAGGGATTTTGCCGATTTCGGCCTATTGGTTAAAAAATGAGCTGATTTAACAAAAATTTAACGCGAATTTTAACAAAATATTAACGCTTACAATTTAG"
        let part2 = "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCCGGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTGACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTACGTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTGGTGAACCGCATCGAGCTGAAGGGCATCGACTTCAAGGAGGACGGCAACATCCTGGGGCACAAGCTGGAGTACAACTACAACAGCCACAACGTCTATATCATGGCCGACAAGCAGAAGAACGGCATCAAGGTGAACTTCAAGATCCGCCACAACATCGAGGACGGCAGCGTGCAGCTCGCCGACCACTACCAGCAGAACACCCCCATCGGCGACGGCCCCGTGCTGCTGCCCGACAACCACTACCTGAGCACCCAGTCCGCCCTGAGCAAAGACCCCAACGAGAAGCGCGATCACATGGTCCTGCTGGAGTTCGTGACCGCCGCCGGGATCACTCTCGGCATGGACGAGCTGTACAAGTAA"
        s.cloneParts = [("Vector_Part", nil, part1), ("eGFP_Insert", nil, part2)]
        if let res = try? await c.api("/tools/cloning/gibson", "POST", [
            "parts": [["name": "Vector_Part", "sequence": part1], ["name": "eGFP_Insert", "sequence": part2]],
            "circular": true, "adaptive_overlap": true, "target_overlap_tm_c": 54.0, "target_anneal_tm_c": 60.0,
        ]) {
            s.cloningResult = res
            s.cloningOutput = pretty(res)
        }
    }

    private func demoPopulateTabs5To7(activeSeq: String, activeRev: Int, hasActive: Bool) async throws {
        // Tab 5: Codon Optimization & Synthesis GC% Profile
        let egfpAA = "MVSKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTLTYGVQCFSRYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKTRAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKRDHMVLLEFVTAAGITLGMDELYK"
        s.codonInput = egfpAA
        s.codonInputIsDNA = false
        s.codonHost = "ecoli"
        s.codonAvoid = "BsaI,EcoRI,BamHI"
        if let res = try? await c.api("/tools/codon-optimize", "POST", [
            "protein_sequence": egfpAA, "host": "ecoli", "solver": "dp_sa",
            "avoid_enzymes": ["BsaI", "EcoRI", "BamHI"],
            "target_gc_min": 45.0, "target_gc_max": 55.0,
            "optimize_five_prime_hairpin": true, "include_stop": true,
        ]) {
            s.codonResult = res
            s.codonOutput = pretty(res)
        }

        // Tab 6: CRISPR SpCas9 Guides
        if hasActive, let res = try? await c.api("/tools/crispr", "POST", [
            "project_id": c.pid, "sequence_id": c.sid, "revision": activeRev,
            "nuclease": "SpCas9", "tracr_rna": "Chen2013",
            "vector_preset": "px330_bbsi", "filter_pol3_terminator": true,
        ]) {
            s.crisprGuides = res["candidates"] as? [Object] ?? []
            s.crisprSummary = c.t(
                "\(str(res, "nuclease")) (\(str(res, "pam_motif")))：共扫描 \(num(res, "total_matching_guides")) 个候选，显示前 \(num(res, "returned_guides")) 个",
                "\(str(res, "nuclease")) (\(str(res, "pam_motif"))): \(num(res, "total_matching_guides")) matched, showing top \(num(res, "returned_guides"))"
            )
        }

        // Tab 7: Wetlab Mix (ALL 6 sub-tabs: PCR, Assembly, Oligos, 96-well Plate, Lab Bench x5, Real Gel Sizing!)
        s.wlFwd = s.oligoF.isEmpty ? "ATGGTGAGCAAGGGCGAGGA" : s.oligoF
        s.wlRev = s.oligoR.isEmpty ? "CTTGTACAGCTCGTCCATGC" : s.oligoR
        s.wlAmpLen = "720"
        if let res = try? await c.api("/tools/wetlab/pcr-mix", "POST", [
            "polymerase": "Q5", "forward_primer": s.wlFwd, "reverse_primer": s.wlRev,
            "amplicon_length_bp": 720, "reaction_volume_ul": 25.0, "reaction_count": 4, "extra_reactions": 1.0,
            "include_gc_enhancer": false, "dmso_percent": 0.0,
        ]) {
            s.wlPcrResult = res
            s.wetlabResult = res
            s.wetlabOutput = pretty(res)
        }
        if let res = try? await c.api("/tools/wetlab/assembly-mix", "POST", [
            "method": "gibson", "vector_length_bp": 3366, "vector_conc_ng_ul": 50.0, "vector_mass_ng": 50.0,
            "inserts": [["name": "eGFP_Insert", "length_bp": 720, "conc_ng_ul": 40.0, "molar_ratio": 2.0]],
            "total_volume_ul": 20.0,
        ]) { s.wlAsmResult = res }
        if let res = try? await c.api("/tools/wetlab/oligos", "POST", [
            "oligos": [
                ["name": "eGFP_F", "sequence": s.wlFwd, "yield_nmol": 25.0],
                ["name": "eGFP_R", "sequence": s.wlRev, "yield_nmol": 25.0],
            ],
            "target_stock_um": 100.0, "working_stock_um": 10.0, "vendor_format": "generic",
        ]) { s.wlOligoResult = res }
        if let res = try? await c.api("/tools/wetlab/plate-layout", "POST", [
            "title": "eGFP Colony PCR Plate", "plate_format": "96", "fill_order": "row",
            "samples": [
                ["sample_name": "Clone_1", "assay_name": "eGFP_Check", "role": "sample", "replicates": 3],
                ["sample_name": "Clone_2", "assay_name": "eGFP_Check", "role": "sample", "replicates": 3],
                ["sample_name": "PosCtrl", "assay_name": "eGFP_Check", "role": "positive", "replicates": 2],
                ["sample_name": "NTC", "assay_name": "eGFP_Check", "role": "ntc", "replicates": 2],
            ],
            "polymerase": "Q5", "anneal_tm_c": 62.0, "amplicon_length_bp": 720, "reaction_volume_ul": 25.0,
        ]) { s.wlPlateResult = res }

        let m8 = c.m8State
        if let res = try? await c.api("/tools/wetlab/solution", "POST", [
            "mode": "mass_prep", "molecular_weight_g_mol": 121.14,
            "target_conc": 50.0, "target_conc_unit": "mM", "target_volume": 500.0, "target_volume_unit": "mL",
        ]) { m8.solResult = res }
        if let res = try? await c.api("/tools/wetlab/nanodrop", "POST", [
            "analyte": "dsDNA", "a260": 2.0, "a280": 1.08, "a230": 0.95,
            "length_bp": 3366, "path_length_mm": 10.0, "dilution_factor": 1.0,
        ]) { m8.ndResult = res }
        if let res = try? await c.api("/tools/wetlab/culture", "POST", [
            "mode": "od600_dilution", "current_od": 2.0, "target_od": 0.1, "final_volume_ml": 50.0,
        ]) { m8.culResult = res }
        if let res = try? await c.api("/tools/wetlab/centrifuge", "POST", [
            "radius_cm": 8.4, "rpm": 13000.0,
        ]) { m8.cfgResult = res }
        if let res = try? await c.api("/tools/wetlab/buffers/scale", "POST", [
            "buffer_id": "50x_tae", "target_volume_ml": 500.0,
        ]) { m8.bufResult = res }

        m8.loadSyntheticDemoGel()
        let gh = max(100.0, m8.gelPixelHeight)
        let mkPayload: [Object] = m8.gelMarkers.map { ["y": (($0.yNorm * gh) * 100.0).rounded() / 100.0, "size_bp": $0.sizeBp] }
        let smPayload: [Object] = m8.gelSamples.map { ["lane": $0.lane, "label": $0.label, "y": (($0.yNorm * gh) * 100.0).rounded() / 100.0] }
        if let res = try? await c.api("/tools/gel/size", "POST", [
            "well_y": ((m8.gelWellYNorm * gh) * 100.0).rounded() / 100.0,
            "markers": mkPayload, "samples": smPayload,
            "ladder_preset": m8.gelLadderPreset, "calibration_method": "auto",
            "expected_bands_bp": [2686, 1500, 800], "tolerance_percent": 10.0,
        ]) { m8.gelResult = res }
    }

    private func demoPopulateTabs8To10(activeSeq: String, hasActive: Bool) async throws {
        // Tab 8: MSA Color-Coded Alignment Matrix + Conserved Primers
        let baseMsa = "ATGGTGAGCAAGGGCGAGGAGCTGTTCACCGGGGTGGTGCCCATCCTGGTCGAGCTGGACGGCGACGTAAACGGCCACAAGTTCAGCGTGTCCGGCGAGGGCGAGGGCGATGCCACCTACGGCAAGCTGACCCTGAAGTTCATCTGCACCACCGGCAAGCTGCCCGTGCCCTGGCCCACCCTCGTGACCACCCTGACCTACGGCGTGCAGTGCTTCAGCCGCTACCCCGACCACATGAAGCAGCACGACTTCTTCAAGTCCGCCATGCCCGAAGGCTACGTCCAGGAGCGCACCATCTTCTTCAAGGACGACGGCAACTACAAGACCCGCGCCGAGGTGAAGTTCGAGGGCGACACCCTGGTGAACCGCATCGAGCTGAAGGGCATCGACTTCAAGGAGGACGGCAACATCCTGGGGCACAAGCTGGAGTACAACTACAACAGCCACAACGTCTATATCATGGCCGACAAGCAGAAGAACGGCATCAAGGTGAACTTCAAGATCCGCCACAACATCGAGGACGGCAGCGTGCAGCTCGCCGACCACTACCAGCAGAACACCCCCATCGGCGACGGCCCCGTGCTGCTGCCCGACAACCACTACCTGAGCACCCAGTCCGCCCTGAGCAAAGACCCCAACGAGAAGCGCGATCACATGGTCCTGCTGGAGTTCGTGACCGCCGCCGGGATCACTCTCGGCATGGACGAGCTGTACAAGTAA"
        let var1 = baseMsa.replacingOccurrences(of: "ACCACCCTGACCTAC", with: "ACCACCCTGACCCAC")
        let var2 = baseMsa.replacingOccurrences(of: "TTCATCTGCACCACC", with: "CTCATCTGCACCACC")
        s.msaInputText = "eGFP_WT=\(baseMsa)\neGFP_Y66H_BFP=\(var1)\neGFP_F64L=\(var2)"
        if let res = try? await c.api("/tools/msa/primers", "POST", [
            "sequences": [
                ["name": "eGFP_WT", "sequence": baseMsa],
                ["name": "eGFP_Y66H_BFP", "sequence": var1],
                ["name": "eGFP_F64L", "sequence": var2],
            ],
            "engine": "auto",
        ]) {
            s.msaResult = res
            s.msaOutput = pretty(res)
        }

        // Tab 9: Primer Library & Multiplex Cross-Dimer Heatmap
        if !c.pid.isEmpty {
            try? await refreshPairs()
            let ids = s.savedPairs.prefix(6).map { str($0, "saved_pair_id") }.filter { !$0.isEmpty }
            s.selectedPairIDs = Set(ids)
            if ids.count >= 2 {
                let pairsPayload: [Object] = s.savedPairs.prefix(6).map {
                    ["name": str($0, "name"), "forward": str($0, "forward_sequence"), "reverse": str($0, "reverse_sequence")]
                }
                if let res = try? await c.api("/primers/panel/check", "POST", ["pairs": pairsPayload]) {
                    s.multiplexResult = res
                    s.multiplexOutput = pretty(res)
                }
            } else {
                let demoPairs: [Object] = [
                    ["name": "eGFP_Check", "forward": "ATGGTGAGCAAGGGCGAGGA", "reverse": "CTTGTACAGCTCGTCCATGC"],
                    ["name": "KanR_Check", "forward": "GCATCAGAGCAGCCGATTGT", "reverse": "CGAACTGTTCGCCAGGCTCA"],
                    ["name": "T7_Insert", "forward": "TAATACGACTCACTATAGGG", "reverse": "GCTAGTTATTGCTCAGCGG"],
                ]
                if let res = try? await c.api("/primers/panel/check", "POST", ["pairs": demoPairs]) {
                    s.multiplexResult = res
                    s.multiplexOutput = pretty(res)
                }
            }
        }

        // Tab 10: Epigenetics, Isothermal (LAMP & RPA), RBS/Kozak, IVT mRNA QC, siRNA/shRNA
        let m7 = c.m7State
        m7.loadCpGDemo()
        if let res = try? await c.api("/tools/epigenetics/cpg-islands", "POST", [
            "sequence": m7.epiSeqInput, "min_length_bp": 200, "min_gc_percent": 50.0, "min_obs_exp_cpg": 0.60,
        ]) { m7.cpgResult = res }
        if let res = try? await c.api("/tools/epigenetics/bisulfite-convert", "POST", [
            "sequence": m7.epiSeqInput, "strand": "both",
        ]) { m7.bisulfiteResult = res }
        if let res = try? await c.api("/tools/epigenetics/primers", "POST", [
            "sequence": m7.epiSeqInput, "mode": "bsp", "strand": "sense", "target_tm_c": 58.0, "min_non_cpg_c_converted": 3,
        ]) { m7.bsPrimerResult = res }

        let isoTarget = activeSeq.count >= 300 ? activeSeq : baseMsa
        if let res = try? await c.api("/tools/isothermal/lamp", "POST", [
            "sequence": isoTarget, "include_loop_primers": true, "fip_bip_linker": "",
        ]) { m7.lampResult = res }
        if let res = try? await c.api("/tools/isothermal/rpa", "POST", [
            "sequence": isoTarget, "product_min": 100, "product_max": 500, "reaction_temp_c": 39.0, "include_exo_probe": true,
        ]) { m7.rpaResult = res }

        m7.loadTransDemo()
        if let res = try? await c.api("/tools/rna/translation-initiation", "POST", [
            "sequence": m7.rnaSeqInput, "mode": "both", "scan_all_starts": false,
        ]) { m7.transResult = res }

        m7.loadIvtDemo()
        if let res = try? await c.api("/tools/rna/ivt-mrna-qc", "POST", [
            "sequence": m7.ivtSeqInput, "capping_strategy": "auto", "min_poly_a_bp": 80,
        ]) { m7.ivtResult = res }

        let siTarget = (hasActive && activeSeq.count >= 150) ? activeSeq : baseMsa
        if let res = try? await c.api("/tools/rna/sirna-shrna", "POST", [
            "sequence": siTarget, "target_length": 19, "filter_pol3_terminator": true, "vector_preset": "plko1_agei_ecori",
        ]) { m7.siResult = res }
    }
}
