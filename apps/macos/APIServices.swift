import Foundation

/// Typed domain DTOs and cohesive API service helpers decoupled from `Client`'s core HTTP transport.
enum SequenceExportFormat: String, CaseIterable, Identifiable {
    case fasta
    case genbank
    case embl
    case gff3
    case snapgene
    case original

    var id: String { rawValue }

    var fileExtension: String {
        switch self {
        case .fasta: return "fasta"
        case .genbank: return "gb"
        case .embl: return "embl"
        case .gff3: return "gff3"
        case .snapgene: return "dna"
        case .original: return "dat"
        }
    }

    func label(_ lang: AppLang) -> String {
        switch self {
        case .fasta: return "FASTA (.fasta)"
        case .genbank: return "GenBank (.gb)"
        case .embl: return "EMBL (.embl)"
        case .gff3: return "GFF3 (.gff3)"
        case .snapgene: return "SnapGene (.dna)"
        case .original: return lang == .en ? "Original Raw (.dat)" : "导入原件 (.dat)"
        }
    }
}

struct ProjectSummaryDTO: Codable, Identifiable, Equatable {
    let id: String
    let name: String
    let description: String?
    let revision: Int?
    let archived: Int?
    let createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, name, description, revision, archived
        case createdAt = "created_at"
    }
}

struct SequenceSummaryDTO: Codable, Identifiable, Equatable {
    let id: String
    let name: String
    let topology: String?
    let length: Int?
    let revision: Int?
}

struct JobStatusDTO: Codable, Equatable {
    let id: String
    let state: String
    let progressPercent: Int?
    let stage: String?

    enum CodingKeys: String, CodingKey {
        case id, state, stage
        case progressPercent = "progress_percent"
    }
}

struct EnvironmentRuntimeDTO: Codable, Equatable {
    let version: String?
    let workspaceDir: String?

    enum CodingKeys: String, CodingKey {
        case version
        case workspaceDir = "workspace_dir"
    }
}

enum SequenceFormatting {
    private static let lengthFormatter: NumberFormatter = {
        let f = NumberFormatter()
        f.numberStyle = .decimal
        f.groupingSeparator = ","
        return f
    }()

    static func formattedLength(_ count: Int) -> String {
        lengthFormatter.string(from: NSNumber(value: count)) ?? String(count)
    }

    static func gcPercent(of sequence: String) -> Double? {
        guard !sequence.isEmpty else { return nil }
        var gc = 0
        var total = 0
        for byte in sequence.utf8 {
            switch byte {
            case 65, 97, 84, 116, 85, 117: // A, a, T, t, U, u
                total += 1
            case 67, 99, 71, 103: // C, c, G, g
                gc += 1
                total += 1
            default:
                continue
            }
        }
        guard total > 0 else { return nil }
        return (Double(gc) / Double(total)) * 100.0
    }
}

@MainActor extension Client {
    /// Decodes a JSON response directly into a strongly typed `Decodable` DTO.
    func decodeAPI<T: Decodable>(_ path: String, method: String = "GET", json: Object? = nil) async throws -> T {
        let data = try await raw("/api/v1" + path, method: method, json: json)
        return try JSONDecoder().decode(T.self, from: data)
    }

    /// Exports the active or given sequence revision in any backend-supported format (including SnapGene `.dna`).
    func exportSequence(id sequenceID: String, format: SequenceExportFormat) async throws {
        guard !sequenceID.isEmpty else {
            throw AppError(text: t("请先打开序列后再导出。", "Open a sequence before exporting."))
        }
        let baseName = str(nav.sequence, "name")
            .replacingOccurrences(of: "/", with: "_")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let prefix = baseName.isEmpty ? "sequence" : String(baseName.prefix(48))
        let revision = sequenceID == sid ? num(nav.sequence, "revision") : 0
        let revisionQuery = revision > 0 ? "&revision=\(revision)" : ""
        try await save(
            "/sequences/" + sequenceID + "/export?format=" + format.rawValue + revisionQuery,
            suggested: "\(prefix).\(format.fileExtension)"
        )
    }

    func fetchEnvironmentSummary() async throws -> EnvironmentRuntimeDTO {
        try await decodeAPI("/environment")
    }
}
