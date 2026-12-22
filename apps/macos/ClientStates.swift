import Foundation
import SwiftUI

struct SequenceSearchMatch: Identifiable, Equatable {
    let id: Int
    let start: Int
    let end: Int
    let strand: Int
    let frame: Int
    let matchedText: String
}

enum InspectorTab: String, CaseIterable, Identifiable {
    case primers, features, reports
    var id: String { rawValue }
}

@MainActor final class NavigationState: ObservableObject {
    @Published var format = "fasta"
    @Published var pasted = ""
    @Published var showPaste = false
    @Published var showEdit = false
    @Published var editName = ""
    @Published var editDNA = ""
    @Published var showFeatureEditor = false
    @Published var showLineage = false
    @Published var showDiff = false
    @Published var showGlobalSearch = false
    @Published var showProposalReview = false
    @Published var showUniversalPrimers = false
    @Published var showHotBackups = false
    @Published var showPipelines = false
    @Published var showExperimentPlans = false
    @Published var showPaperAssistant = false
    @Published var showToolCatalog = false
    @Published var showEnvironmentSettings = false
    @Published var showNewProject = false
    @Published var newProjectModalName = ""
    @Published var showShortcuts = false
    @Published var showLeftSidebar = true
    @Published var showRightInspector = true
    @Published var inspectorTab = InspectorTab.primers
    @Published var collapsedProjectID = ""

    @Published var projects: [Object] = []
    @Published var sequences: [Object] = []
    @Published var revisions: [Object] = []
    @Published var catalog: [Object] = []
    @Published var presetVectors: [Object] = []
    @Published var project: Object = [:]
    @Published var sequence: Object = [:]
    @Published var sequenceLineage: Object = [:]

    var pid: String { str(project, "id") }
    var sid: String { str(sequence, "id") }
    var isMRNA: Bool { (sequence["source"] as? Object)?["molecule_type"] as? String == "mRNA" }
    var baseUnit: String { isMRNA ? "nt" : "bp" }
}

@MainActor final class SequenceEditorState: ObservableObject {
    @Published var display = ""
    @Published var metrics = ""
    /// The "start-end" range `metrics` was computed for; the window hides stale numbers while a drag moves on.
    @Published var metricsRange = ""
    @Published var details = ""
    @Published var start = "0"
    @Published var end = "0"
    @Published var reverse = false
    @Published var translate = false
    @Published var sequenceViewMode = "split"
    @Published var translationFrames = 3
    @Published var showMapRestriction = false
    @Published var mapRestrictionSites: [Object] = []
    /// "" until a scan of this sequence settles, then "done" or "failed".
    @Published var mapRestrictionScan = ""
    @Published var templateStructureRegions: [Object] = []

    // Cmd+F sequence search (DNA, IUPAC motif, 6-frame translated amino acid substring)
    @Published var findVisible = false
    @Published var findQuery = ""
    @Published var findMode = "dna"
    @Published var findMatches: [SequenceSearchMatch] = []
    @Published var findCurrentIndex = 0

    func resetForProject() {
        display = ""; metrics = ""; metricsRange = ""; details = ""
        mapRestrictionSites = []; mapRestrictionScan = ""; templateStructureRegions = []
        findMatches = []; findCurrentIndex = 0
    }

    func resetForSequence(length: Int) {
        display = ""; metrics = ""; metricsRange = ""
        start = "0"; end = String(length)
        mapRestrictionSites = []; mapRestrictionScan = ""; templateStructureRegions = []
        findMatches = []; findCurrentIndex = 0
    }
}

@MainActor final class PrimerDesignState: ObservableObject {
    @Published var profile = "standard-pcr-v1"
    @Published var candidateLimit = "5"
    @Published var useTarget = false
    @Published var productMin = ""
    @Published var productMax = ""
    @Published var tmMin = "57"
    @Published var tmOpt = "60"
    @Published var tmMax = "63"
    @Published var maxDiffTm = "3"
    @Published var requireExonJunction = false
    @Published var pickInternalProbe = false
    @Published var polymerase = "standard"
    @Published var avoidTemplateHairpins = false
    @Published var tailForward = ""
    @Published var tailReverse = ""

    @Published var candidates: [Object] = []
    private(set) var selectionVersion: UInt64 = 0
    @Published var selection: Object = [:] {
        didSet { selectionVersion &+= 1; reviewProductTotals = [:] }
    }
    @Published var reviewResults: [String: Object] = [:]
    @Published var output = ""
    /// Text that `output` had when it last described the selected pair, so other results can be told apart.
    var selectionOutput = ""
    var hasStandaloneOutput: Bool {
        !output.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && output != selectionOutput
    }
    @Published var reports: [Object] = []
    @Published var activeReport = ""
    @Published var includeMeasurements = false
    @Published var refRelease = ""
    @Published var refLabel = ""

    @Published var showCurve = false
    @Published var curveJSON = ""
    @Published var showValidation = false
    @Published var vBatch = ""
    @Published var vMethod = ""
    @Published var vDate = ""
    @Published var vState = "untested"
    @Published var vNotes = ""

    var designRun = ""
    var reviews: [String: String] = [:]
    var reviewProductTotals: [String: Int] = [:]

    var isArchivedReport: Bool {
        reports.contains { str($0, "report_id") == activeReport && num($0, "archived_import") == 1 }
    }

    func clearDesign() {
        designRun = ""; candidates = []; selection = [:]; reviews = [:]; reviewResults = [:]; activeReport = ""; output = ""; selectionOutput = ""
    }
}

@MainActor final class MeasurementSessionState: ObservableObject {
    @Published var showMeasurements = false
    @Published var showSangerAssembly = false
    @Published var showCrisprEdit = false
    @Published var showWholePlasmid = false
    @Published var showMeasurementsWholePlasmid = false
    @Published var showAI = false

    @Published var measurementChoice = Measurement.sanger
    @Published var archiveChoice = false
    @Published var pairChoice = false
    @Published var traceOffset = 0
    @Published var traceHighlightSample: Int? = nil
    @Published var meltWell = 0
    @Published var sangerHetThreshold = "0.20"
    @Published var lastSangerRawData: Data? = nil
    @Published var meltEnableSmooth = true
    @Published var meltBaseline = true
    @Published var meltExpectedAmplicon = ""
    @Published var lastMeltRawData: Data? = nil
    @Published var selectedQpcrWellID = ""

    @Published var evidence: [Object] = []
    @Published var activeEvidence: Object = [:]
    @Published var measurementKind = Measurement.sanger
    @Published var measurementResult: Object = [:]
    @Published var alignmentResult: Object = [:]
    @Published var sangerAssemblyResult: Object = [:]
    @Published var viewingAssemblyArchive = false
    @Published var wholePlasmidResult: Object = [:]
    @Published var viewingWholePlasmidArchive = false
    @Published var crisprEditResult: Object = [:]

    @Published var exportIDs: Set<String> = []
    @Published var exportCurrent = false
    @Published var exportMessage = ""

    var activeEvidenceKind: Measurement? { Measurement(rawValue: str(activeEvidence, "kind")) }
    var hasLocalResult: Bool { activeEvidence.isEmpty && !measurementResult.isEmpty }

    // Publish a coherent selection only after the file or archive was validated successfully.
    func displayResult(_ result: Object, kind: Measurement?, archive: Object = [:], raw: Data? = nil) {
        if raw == nil || raw != lastSangerRawData { traceOffset = 0; traceHighlightSample = nil }
        if raw == nil || raw != lastMeltRawData { meltWell = 0 }
        selectedQpcrWellID = ""
        alignmentResult = [:]
        activeEvidence = archive
        lastSangerRawData = kind == .sanger ? raw : nil
        lastMeltRawData = kind == .melt ? raw : nil
        viewingAssemblyArchive = str(archive, "kind") == "sanger_assembly"
        viewingWholePlasmidArchive = str(archive, "kind") == "whole_plasmid"
        if viewingAssemblyArchive { sangerAssemblyResult = result }
        if viewingWholePlasmidArchive { wholePlasmidResult = result }
        if let kind { measurementKind = kind }
        measurementResult = result
        exportCurrent = false
        exportMessage = ""
    }

    func resetForProject() {
        evidence = []; activeEvidence = [:]; measurementResult = [:]; alignmentResult = [:]
        traceOffset = 0; meltWell = 0
        exportIDs = []; exportCurrent = false; exportMessage = ""
        sangerAssemblyResult = [:]; viewingAssemblyArchive = false; traceHighlightSample = nil
        wholePlasmidResult = [:]; viewingWholePlasmidArchive = false
        lastSangerRawData = nil; lastMeltRawData = nil; selectedQpcrWellID = ""; crisprEditResult = [:]
    }
}

@MainActor final class SequenceDiffState: ObservableObject {
    @Published var leftMode = "sequence"   // "sequence" | "raw"
    @Published var rightMode = "sequence"  // "sequence" | "raw"
    @Published var leftSeqID = ""
    @Published var leftRevision = 0        // 0 = latest
    @Published var leftRaw = ""
    @Published var rightSeqID = ""
    @Published var rightRevision = 0       // 0 = latest
    @Published var rightRaw = ""
    @Published var leftRevisions: [Object] = []
    @Published var rightRevisions: [Object] = []
    @Published var onlyDiffBlocks = false
    @Published var result: Object = [:]

    func reset() {
        leftSeqID = ""; leftRevision = 0; leftRaw = ""; leftRevisions = []
        rightSeqID = ""; rightRevision = 0; rightRaw = ""; rightRevisions = []
        result = [:]
    }
}

struct WorkspaceSearchRequest: Hashable {
    let text: String
    let projectID: String
    let archived: Bool
    let category: String
    let revision: Int

    func path(onlyCategory: Bool = false) -> String {
        var fields = [URLQueryItem(name: "q", value: text), URLQueryItem(name: "limit", value: "100")]
        if !projectID.isEmpty { fields.append(URLQueryItem(name: "project_id", value: projectID)) }
        if archived { fields.append(URLQueryItem(name: "include_archived", value: "true")) }
        if onlyCategory && category != "all" { fields.append(URLQueryItem(name: "types", value: category)) }
        var url = URLComponents()
        url.path = "/search"
        url.queryItems = fields
        // Form decoders treat a literal plus as a space, even in a URLQueryItem.
        return (url.string ?? "/search").replacingOccurrences(of: "+", with: "%2B")
    }
}

@MainActor final class GlobalSearchState: ObservableObject {
    @Published var query = ""
    @Published var currentProjectOnly = false
    @Published var filterType = "all"      // all | project | sequence | primer_pair | report | evidence_run
    @Published var includeArchived = false
    @Published var results: [Object] = []
    @Published var counts: Object = [:]
    @Published var total = 0
    @Published var revision = 0
    @Published var loading = false
    @Published var problem = ""
    @Published private(set) var completed: WorkspaceSearchRequest?

    func request(projectID: String) -> WorkspaceSearchRequest {
        WorkspaceSearchRequest(text: query.trimmingCharacters(in: .whitespacesAndNewlines),
                               projectID: currentProjectOnly ? projectID : "", archived: includeArchived,
                               category: filterType, revision: revision)
    }

    func perform(_ request: WorkspaceSearchRequest, fetch: (String) async throws -> Object) async throws {
        let response = try await fetch(request.path())
        try Task.checkCancellation()
        let totals = response["counts"] as? Object ?? [:]
        var rows = response["results"] as? [Object] ?? []
        if request.category != "all" {
            rows = rows.filter { str($0, "entity_type") == request.category }
            // The combined list is capped independently of each category's count.
            if rows.count < num(totals, request.category) {
                let page = try await fetch(request.path(onlyCategory: true))
                try Task.checkCancellation()
                rows = page["results"] as? [Object] ?? []
            }
        }
        results = rows
        counts = totals
        total = num(response, "total")
        completed = request
    }

    func reset() {
        results = []; counts = [:]; total = 0; completed = nil; problem = ""; loading = false
    }
}

@MainActor final class AIProposalState: ObservableObject {
    @Published var proposalJSON = ""
    @Published var preview: Object = [:]
    @Published var parsedProposal: Object = [:]
    @Published var confirmed = false
    @Published var applyResult: Object = [:]

    func reset() {
        proposalJSON = ""; preview = [:]; parsedProposal = [:]; confirmed = false; applyResult = [:]
    }
}
