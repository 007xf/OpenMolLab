import Foundation
import SwiftUI

/// Live 10-tab read-only demo populator decoupled from `DesignStudioTabs.swift`.
@MainActor extension DesignStudioView {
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

        // Tab 7: Wetlab Mix (ALL 6 sub-tabs: PCR, Assembly, Oligos, 96-well Plate, Lab Bench x5, Real Gel Sizing)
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
