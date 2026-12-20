# OpenMolLab Architecture Map & Governance Baseline

> Baseline snapshot: OpenMolLab `0.9.0` (87 OpenAPI endpoints, 31 MCP tools, 190 passing pytest cases, 40 Python modules, 10 macOS Swift files, 4 shell/Python launcher scripts).
> Current `0.6.1` (build `28`) source inventory: 155 OpenAPI paths, 107 MCP tools, 78 CLI contract commands, 112 Python modules, 49 macOS Swift files, 25 `WorkspaceSheet` routes and SQLite `SCHEMA_VERSION = 17`. The local suite passed 755 tests and 23 subtests. See [HANDOFF.md](../../HANDOFF.md).

The native literature reader uses `PaperPrompt.swift` for provider-neutral prompt text and `PaperAssistant.swift` for preview and explicit local clipboard copy, with no embedded AI transport. `PaperShelf.swift` groups locally imported `PaperPack.swift` metadata, PDFs and notes in the current project or inbox. `PaperFiling.swift` persists folder, group and tag assignments in the same scope. A separately imported Anthropic catalog remains available workspace-wide. Its filing metadata remains project-specific. No paper packs ship inside the App. Explicit source-PDF downloads are separate from offline reading.

The packaged CLI and MCP launchers live in `Contents/Resources/bin`. The build projects the 107 default tool definitions into `ToolCatalog.json`. The desktop catalog, CLI and compact MCP share the versioned index. `tools check` compares it with the live registry. Compact mode offers four metadata queries and an optional bibliography query without creating a store. The [ToolUniverse adapter](../TOOLUNIVERSE.md#python-bridge) receives explicit local snapshots.

## 1. Ideal Target Layer Architecture (Acyclic DAG)

Every module has one authoritative responsibility and may only import from its own layer (without cycles) or strictly lower layers:

```mermaid
flowchart TD
    L4["Layer 4: Transports & Entrypoints<br/>app, worker, cli, local_cli, design_cli, conversion_cli, terminal_workflow, mcp_server"]
    L3["Layer 3: Higher-Order Workflows & Aggregation<br/>reports, analysis, design_studio (facade/router), constructs, orfs_restriction, cloning, codon_opt, crispr, multiplex, msa, wetlab"]
    L2["Layer 2: Domain Entities & Persistence Services<br/>sequences, jobs, primer_library, evidence_runs, references, catalog, library_catalog, exchange_archive, project_exchange, backup, lab_*, lims_import, elab_read, safe_plugins"]
    L1["Layer 1: Pure Bio & Computation Engines<br/>thermo, engines, cds, sequence_io, sanger, quality, melt, qpcr_experiment"]
    L0["Layer 0: Foundation & Contracts<br/>schema, storage, bio, sequence_models, processes"]

    L4 --> L3
    L4 --> L2
    L3 --> L2
    L3 --> L1
    L2 --> L1
    L2 --> L0
    L1 --> L0
```

## 2. Baseline Entropy & Deviation Inventory (Pre-Refactoring)

### 2.1 Hidden Circular Dependencies (10-Module SCC + Transport Inversion)
While top-level imports were acyclic, AST analysis including function-local imports revealed:
1. **10-module SCC**: `storage ↔ {sequences, jobs, references, reports, evidence_runs, exchange_archive, library_catalog}` + `jobs ↔ {references, reports}` + `reports ↔ evidence_runs`.
   - `storage.py:73` lazy-imported 7 domain modules solely to collect DDL `SCHEMA` strings.
   - `jobs.py:152-153` lazy-imported `references.publish_reference` and `reports.publish_report` inside `finalize()`.
   - `evidence_runs.py:13` imported `reports._download` and `reports._saved_pair`, while `reports.py:468,666` lazy-imported `evidence_runs.require_evidence`.
2. **CLI-to-MCP transport inversion**: `design_cli.py:1217,1234` instantiated `MCPServer` from `mcp_server.py` solely to run synchronous BLAST indexing (`_tool_index_reference`) and specificity (`_tool_check_specificity`).

### 2.2 Cross-Module Private (`_`) Accesses (39 Boundary Leaks)
- `engines._reverse_complement` (26 call sites across `crispr`, `design_studio`, `multiplex`, `references`)
- `engines._is_gt_wobble` (`design_studio`)
- `engines._oligo_biophysics` (`wetlab`)
- `references._load_panel_sequences` (`crispr`)
- `references._entries_to_fasta` (`mcp_server`)
- `reports._saved_pair`, `reports._candidate` (`evidence_runs`, `multiplex`)
- `reports._download` (`evidence_runs`)
- `reports._spreadsheet_cell` (`design_cli`)
- `reports._primer_id` (`design_cli`, `mcp_server`)
- `evidence_runs._parse_measurement` (`lab_import`)

### 2.3 Parallel / Duplicated Implementations (SSOT Violations)
| Concept | Duplicated Locations | Canonical Target |
|---|---|---|
| DNA reverse complement | `engines._reverse_complement`, `sanger` (`Bio.Seq.reverse_complement`), `references.py:463` inline `maketrans`, `design_studio.py` & `sequence_io.py` (`Seq.reverse_complement`) | `bio.reverse_complement` |
| Spliced CDS variant consequence engine | `sanger.py:_annotate_variant_on_cds` (~135 LOC) vs `design_studio.py:design_mutagenesis` (~115 LOC) | `cds.py` (`annotate_variant_on_cds`, `evaluate_cds_edit`) |
| CSV formula-injection sanitizer | `reports.py:_spreadsheet_cell` vs `wetlab.py:_csv_safe` (identical logic) | `storage.spreadsheet_cell` |
| Strict JSON parser (no duplicate keys / NaN) | `project_exchange.py:load_json` vs `safe_plugins.py:233-249` | `storage.load_strict_json` |
| Project & active-project guard | `sequences.ensure_project`/`ensure_active_project` vs `reports._project`/`_active_project` | `sequences.ensure_project` / `ensure_active_project` |
| Reference entry collection (text / library / project) | `references.py:170-233` vs `mcp_server.py:681-745` (65 LOC copy-paste) | `references.collect_reference_entries` + `index_reference_sync` + `check_specificity_sync` |
| Common Pydantic base & oligo types | `StrictModel`/`Params`/`Model`/`Input`/`ToolModel`/`WetlabModel`/`MSAModel` + `Oligo`/`LongOligo`/`MultiplexOligo`/`WetlabOligo` | `bio.py` / `sequence_models.py` |
| Shell launcher Dev.app runtime discovery | `tools/openmollab-local` (23 lines) vs `tools/openmollab-mcp` (23 lines) | `tools/openmollab-mcp` delegates via `exec .../openmollab-local mcp "$@"` |
| Source archive allowlist | `tools/build-source-archive.py` missing 7 backend modules, 4 test files, 3 Swift files, `tools/openmollab-mcp` | Synced allowlist + `test_architecture.py` completeness gate |
| Swift `Dictionary` helper + dead view | `Conversion.swift:460` & `Measurements.swift:357` duplicate `Dictionary` ext; `main.swift:763` dead `SequenceMap` view (~70 LOC) | Shared `Support.swift` + delete dead `SequenceMap` |

### 2.4 Verified Intentional Non-Merges (Different Semantics)
- **`quality.summarize_ab1` vs `sanger.parse_trace`**: `quality.summarize_ab1` accepts minimal ABIF files containing only `PBAS`+`PCON` (without `PLOC` or `DATA9-12` channels, verified by `test_quality.py:test_synthetic_abi_read_summary`), while `sanger.parse_trace` enforces full analyzed chromatogram channels + peak coordinates (`PLOC`, `DATA9-12`, `FWO_1`) and permits missing `PCON`. Keeping both distinct preserves external contract honesty.
- **`tools/openmollab-ai`**: Standalone zero-dependency script meant to run without `openmollab` installed on `sys.path`; keeps its own local `unique`/`load_json` helper.

### 2.5 God Modules & Complexity Hotspots
- `services/api/openmollab/design_studio.py`: **2,602 LOC** spanning 6 distinct domains (construct I/O, ORFs & restriction, Gibson/Golden Gate/mutagenesis cloning, codon optimization & synthesis screening, construct composition, HTTP router).
- `services/api/openmollab/engines.py`: **1,486 LOC** mixing oligonucleotide thermodynamics/biophysics (`primer3-py` safe wrappers), Primer3 boulder subprocess driver, and in-silico PCR simulator.
- `services/api/openmollab/reports.py`: **700 LOC** mixing Layer-2 Primer Library & Validations (`primer_entities`, `saved_pairs`, `validations`) with Layer-3 Frozen RUO Report Snapshots & Renderers.
- `apps/macos/main.swift`: **1,120 LOC** (81 `@Published` properties in `Client`, dead `SequenceMap`, `Workspace` UI, `Desktop` app lifecycle + `--smoke` runner).
- `apps/macos/DesignStudio.swift`: **990 LOC** (82 `@Published` properties in one `DesignStudioState`, 8 tab views + 18 async actions + `VirtualGelView`).

### 2.6 Baseline Quality & Hygiene Gaps
- `ruff check --no-cache`: **42 violations** (30 `I001`, 5 `F401`, 3 `PLW1510`, 1 `B023` loop-variable capture in `safe_plugins.py:97`, 1 `SIM114`, 1 `ISC004`, 1 `SIM118` false-positive on `sqlite3.Row`).
- `.github/workflows/backend.yml`: did not run `ruff check` or architectural invariant tests.

## 3. State Ownership Map

| State Domain | Authoritative Owner | Storage / Lifetime |
|---|---|---|
| SQLite Schema DDL (v1–v4) | `schema.py` | Immutable migrations (`SCHEMA_VERSION = 4`) |
| Transactions & Content-Addressed Blobs | `storage.Store` | `workspace.sqlite3` + `blobs/<sha256>` |
| Projects, Sequences & Immutable Revisions | `sequences.py` | Tables `projects`, `sequence_imports`, `sequences`, `sequence_revisions` |
| Async Queue & Analysis Runs | `jobs.py` | Tables `jobs`, `job_attempts`, `idempotency_records`, `analysis_runs` |
| Primer Entities, Saved Pairs & Append-Only Validations | `primer_library.py` | Tables `primer_entities`, `saved_pairs`, `validations` |
| Measured Evidence Archives | `evidence_runs.py` | Table `evidence_runs` + immutable blobs |
| Reference Datasets & Indexed Releases | `references.py` | Tables `reference_datasets`, `reference_releases` + `references/<release_id>/` |
| Frozen RUO Reports & Imported Archives | `reports.py`, `exchange_archive.py` | Tables `report_snapshots`, `imported_reports` + immutable blobs |
| Local Reference Library Catalogs | `library_catalog.py` | Tables `library_versions`, `library_records` |
| macOS Core Session & Workspace State | `Client` (`Client.swift`) | `@MainActor ObservableObject` |
| macOS Localization (`zh`/`en`) | `AppLocale` (`Localization.swift`) | `UserDefaults` + synced `Client.lang` |
| macOS Feature Sub-Stores | `SequenceViewerState`, `ReferenceLibraryState`, `PluginWorkbenchState`, `InstrumentWizardState`, `SangerAssemblyState`, `DesignStudioState` | Owned by `Client`, injected via `@ObservedObject` (no `@State` macro for Xcode CLT compatibility) |
| Web Fallback UI State | `data/ui.js` | Single client state object + session token in browser memory |

## 4. Technical Stack & External Engine Inventory

| Subsystem | Technology / Binary | Role & Constraints |
|---|---|---|
| Local HTTP API | Python 3.13 + FastAPI + Uvicorn + Pydantic v2 | Loopback-only (`127.0.0.1`), Bearer session token, strict host/origin guard, no outbound network |
| Persistence | SQLite 3 (WAL, `foreign_keys=ON`, `synchronous=FULL`) + SHA-256 content-addressed blobs | Schema v1–v4 immutable migrations (`SCHEMA_VERSION = 4`) |
| Primer Design & Thermo | `primer3_core`, `ntthal`, `oligotm` + `primer3-py` | Deterministic offline thermodynamic calculations (`>60 bp` requires safe wrappers) |
| Sequence Alignment / IO | Biopython (`Bio.SeqIO`, `Bio.Align.PairwiseAligner`, `Bio.Data.CodonTable`) | FASTA/GenBank/ABIF parsing, Sanger alignment, translation |
| Specificity & Off-Target | Local `BLAST+ 2.17.0` (`makeblastdb`, `blastn`) | Offline indexed panels/custom references (`BLAST_USAGE_REPORT=false` mandatory) |
| Native Desktop UI | macOS SwiftUI + AppKit (`swiftc -swift-version 5`, deployment target 14.0) | Compiled via Xcode CLT (`@ObservedObject` + `@MainActor ObservableObject`, NO `@State` macro) |
| Fallback Web UI | Vanilla HTML/CSS/JS (`services/api/openmollab/data/ui.{html,css,js}`) | Strict CSP `default-src 'none'; script-src 'self'` |
| AI / CLI Transports | `openmollab.cli`, `openmollab.mcp_server` (JSON-RPC 2.0 stdio, 31 tools), `tools/openmollab-{local,mcp,ai}` | Zero-dependency offline stdio MCP + headless CLI sharing the exact SQLite workspace |
| Test & Lint Toolchain | `pytest` (`contract`, `recovery`, `real_engine` markers), `ruff`, `uv` | Verified locally + GitHub Actions macOS workflow (`.github/workflows/backend.yml`) |

---

## 5. Converged Post-Governance State (`arch/governance`, Rounds 1–6)

Every architectural target in Sections 1–4 has been converged safely across six independently accepted rounds (`ADR-0001` through `ADR-0012`) and locked into CI:

| Metric | Baseline (`70bca0b`) | Converged (`arch/governance`) |
|---|---|---|
| Circular import SCCs (incl. absolute & lazy) | 10-module SCC + CLI→MCP inversion | **0 cycles** (machine-enforced) |
| Cross-module private (`_`) accesses | 39 boundary leaks | **0 leaks** (AST-enforced incl. aliases/dotted/`getattr`) |
| Canonical SSOT duplications | 10 parallel implementations | **0** (`bio.py`, `cds.py`, `thermo.py`, `storage.py`, `references.py`, `primer_library.py`, `Support.swift`, `openmollab-local`) |
| Direct `primer3` imports outside `thermo.py` | Spread across `engines`, `design_studio`, `multiplex`, `cloning` | **0** (all `primer3*` & salt-condition dicts hermetically inside `thermo.py`) |
| Largest backend module (`design_studio.py`) | 2,602 LOC | **189 LOC** thin router + 4 cohesive domain modules (`constructs`, `orfs_restriction`, `cloning`, `codon_opt`) |
| Largest macOS Swift files (`main.swift`, `DesignStudio.swift`) | 1,120 LOC / 990 LOC (+ 69 LOC dead `SequenceMap`) | **292 LOC** / **384 LOC** (+ `Support.swift`, `Client.swift`, `WorkspaceView.swift`, `DesignStudioTabs.swift`; dead `SequenceMap` deleted) |
| `tools/build-source-archive.py` drift | 96 files (42+ missing) | **146 files** (100% parity across all 12 shipped dirs, contract-enforced) |
| `ruff check` findings (backend + tests + scripts + archive) | 42+ violations (not in CI) | **0 violations** (deterministic `[tool.ruff]`, wired into `.github/workflows/backend.yml`) |
| Architecture contract tests (`test_architecture.py`) | 0 | **14 `@pytest.mark.contract` tests** (run automatically on every push/PR) |
| OpenAPI 3.1 contract (`services/api/openapi.json`) | 87 paths | **87 paths (exact byte-for-byte match)** |

---

## 6. Full-Stack High-Cohesion Low-Coupling Modular Architecture & Performance Upgrade (`0.5.0`, 2026-12-06)

Following build 22 architectural governance and engineering optimization (155 OpenAPI 3.1 paths, 107 MCP tools, schema `v17`, 16 measurement/omics modalities, ADRs `0013`–`0014`), both Python backend and macOS SwiftUI frontend are converged under strict machine-enforced architecture, differential, and performance gates:

### 6.1 Backend Modular Decoupling (107 Python Modules, 0 Cycles, 0 Private Leaks)
- **Declarative Evidence Modality SSOT (`evidence_registry.py`)**: Centralizes all 17 `Kind` definitions, provenance models, size/media-type registries, and archive/manifest validators as frozen `EvidenceModalitySpec` metadata; `evidence_runs.py` stays focused strictly on persistence, content-addressed blob storage, and HTTP routes.
- **Pipelines Facade (`pipelines.py` fan-out 24 → 5)**: Split into `pipeline_gene_to_plasmid.py`, `pipeline_mutagenesis.py`, and `pipeline_qpcr.py` (shared helpers in `pipeline_common.py`).
- **Experiment Plans Facade (`experiment_plans.py` fan-out 27 → 6)**: Extracted 41-action `$ref` declarative recipe engine & preflight checks into `experiment_plan_composer.py` alongside `experiment_plan_exports.py`.
- **MCP Pure JSON-RPC 2.0 Transport (`mcp_server.py` fan-out 49 → 11)**: Split 107 tools cleanly into `mcp_registry.py`, `mcp_core_tools.py`, `mcp_omics_tools.py`, `mcp_design_tools.py`, and `mcp_workspace_tools.py`, keeping `design_studio` imported strictly by `app` and `mcp_server`.
- **Design CLI Thin Router (`design_cli.py` fan-out 39 → 6)**: Split into `design_cli_common.py`, `design_cli_workspace.py`, `design_cli_molecular.py`, and `design_cli_evidence.py`, with strict zero cross-import isolation between CLI and MCP modules.

### 6.2 macOS SwiftUI Modular Architecture & Global Visual Unification (33 Swift Files, 0 Warnings)
- **`DesignTokens.swift`**: First-class Light & Dark dynamic surfaces, Deep Teal brand accent (`#0F766E` / `#14B8A6`) cleanly separated from semantic status hues (Emerald / Amber / Coral / Indigo), isolated scientific canvas palettes (UV gel vs Coomassie SDS-PAGE), unified 8-category plasmid feature color palette + legend, and reusable `DeepTealProminentButtonStyle` / `ToolbarGhostButtonStyle` / `WorkspaceStatusDot` / `DesignSectionHeader` / `SheetHeaderBar` / `surfaceCard`.
- **`AppRouter.swift`**: Single type-safe `WorkspaceSheet` enum + `WorkspaceSheetRouterView` consolidating 23 scattered `.sheet(isPresented:)` mounts in `WorkspaceView.swift` into ONE `.sheet(item: c.workspaceSheetBinding)` mount (while keeping nested sheets in `MeasurementsView` isolated).
- **`APIServices.swift`**: Strongly typed `Codable` domain DTOs (`ProjectSummaryDTO`, `SequenceSummaryDTO`, `JobStatusDTO`, `EnvironmentRuntimeDTO`), `SequenceExportFormat` (including SnapGene `.dna`), and `SequenceFormatting` helpers.
- **`SmokeTestRunner.swift` & `DesignStudioDemo.swift`**: Extracted all native `--smoke` test suites out of `main.swift` / `ProjectExchange.swift` / `Advanced.swift`, and extracted the 10-tab live demo populator out of `DesignStudioTabs.swift`.
- **Global Concept Mockup ①–⑩ Shell, Plasmid Min-Height Fix & Build-22 Hooks**: Unified dynamic titlebar, borderless icon+label toolbar, `⌘K` search pill, minimalist Source List sidebar (`+` modal & `+ 导入 ▾` menu), resizable `VSplitView` (`minHeight: 330` for map pane; `分屏 | 图谱 | 双链 | 文本`), bilingual circular plasmid legend + non-overlapping bottom `mapBottomControlsRow` control bar (zero callout clipping even at minimum split height), low-saturation Deep Teal dsDNA highlight, 5-group collapsed bottom action bar (with SnapGene `.dna` export), progressive-disclosure right Inspector, MSA `DNA / Protein` selector, qPCR Stage B `require_quantification` & `sort_melt_by_temperature` toggles, and `StudioKpiCard`-styled measurement/omics archive views.
- **Performance & Reliability Engineering (`0.5.0`, ADR-0013 & ADR-0014)**:
  - Layer-0 `storage.py` decoupled from top-level `fastapi` imports + lazy CLI dispatch across `cli.py`/`design_cli.py`/`design_cli_parser.py`/`*_workflow.py` → CLI `--help` cold startup `417.89 ms → 87.65 ms` (**4.8× faster**).
  - Vectorized NumPy BLAS + wavefront anti-diagonal DP with 1-byte packed traceback in `msa._align_profiles` → 6×720 bp MSA `2,586.38 ms → 278.89 ms` (**9.3× faster**), peak RAM `49.37 MiB → 4.66 MiB` (**10.6× lower**), 100% character-identical to scalar reference.
  - Integer-encoded + NumPy-vectorized Zuker MFE DP with compact `int32` trace tables in `thermo.fold_dna_mfe` → 130 bp `76.63 ms → 32.41 ms` (**2.4× faster**), 200 bp `248.38 ms → 84.24 ms` (**3.0× faster**).
  - C-level `bytes.translate` + single-line fast path in `fastq_qc.py` (`242.90 ms → 148.39 ms`, **1.64× faster**, flat `2.40 MiB` RAM) & SA state caching in `codon_opt.py` (`127.18 ms → 95.49 ms`).
  - Streaming `file_identity` blob dedup + SQLite cache/temp PRAGMAs (`storage.py`), event-driven `jobs.Worker` wake-up (< 50 ms claim latency), and bounded chunk-loop archive reader (`tools/build-minimap2-engine.py`).
- **Machine-Enforced Guardrails**: `test_evidence_registry_ssot_and_facade_fanout_limits`, `test_macos_modular_architecture_and_design_system_guardrails`, and `test_engineering_resilience.py` (differential, fuzz, concurrency stress, fault injection, perf guardrails) locked in CI (**573 tests**, 273 source archive files).

