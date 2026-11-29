# Refactoring Task Pool (Sorted by Benefit / Risk / Blast Radius)

> Scan coverage across repository domains: Business Logic & Domain Models, API & Data Contracts, Data Access & Persistence, UI Components & Design System (macOS SwiftUI + Web UI), State Management, Configuration & Env Vars, Error Handling, Naming & Module Boundaries, Shared Infrastructure/Utils, Testing/Build/Toolchain.
> (Domains not present in this local-only offline app: distributed caching, multi-tenant RBAC/OAuth, cloud telemetry.)

## Prioritized Queue

| ID | Task | Domain | Benefit | Risk | Blast Radius | Status |
|---|---|---|---|---|---|---|
| **R1** | Eliminate 10-module circular dependency SCC (`schema.py`, `jobs` publisher registry, split `primer_library.py` from `reports.py`, move sync BLAST ops to `references.py`, break `design_cli -> mcp_server`) | Module Boundaries, Data Access | Very High | Medium | 16 Python files | `done (APPROVED ca01115)` |
| **R2** | Canonical primitives & CDS engine (`bio.py` for `reverse_complement`, `oligo_biophysics`, `is_gt_wobble`, `StrictModel`/`Oligo`/`LongOligo`; `cds.py` unifying 120-LOC duplicate spliced-CDS engine in `sanger.py` & `design_studio.py`; unify `spreadsheet_cell` in `wetlab.py` & `load_strict_json` in `project_exchange.py`/`safe_plugins.py`; eliminate ALL remaining cross-module private `_` calls; fix `safe_plugins.py:97` `B023` & all 42 baseline `ruff` findings) | Business Logic, Shared Utils, Lint | Very High | Low-Med | ~14 Python files | `done (APPROVED bbe993b)` |
| **R3** | Decompose god modules: split `design_studio.py` (2,505 LOC → `constructs.py`, `orfs_restriction.py`, `cloning.py`, `codon_opt.py`, thin `design_studio.py` router) + extract `thermo.py` from `engines.py` (1,443 LOC) and encapsulate all `primer3` access behind `thermo.py` | Business Logic, Module Boundaries | High | Medium | ~15 Python files | `done (APPROVED e5fa962)` |
| **R4** | Tooling & Launcher Single Source of Truth: delegate `tools/openmollab-mcp` to `tools/openmollab-local mcp "$@"`; update drifted `tools/build-source-archive.py` allowlist; enforce archive completeness & BLAST env guards | Build & Dev Toolchain | High | Very Low | 2–3 tool scripts | `done (APPROVED 5abaf5c)` |
| **R5** | Decouple macOS SwiftUI monoliths (`Support.swift` unifying duplicate `Dictionary` & JSON helpers; delete dead `SequenceMap` view in `main.swift`; split `main.swift` → `Client.swift` + `WorkspaceView.swift` + `main.swift`; split `DesignStudio.swift` → `DesignStudio.swift` + `DesignStudioTabs.swift`; update `apps/macos/build.sh` & verify 0-warning compile + bilingual `--smoke`) | UI Components, State Management | High | Medium | `apps/macos/*.swift`, `build.sh` | `done (APPROVED 6934232)` |
| **R6** | Deterministic `[tool.ruff]` config in `pyproject.toml`, clean `scripts/benchmark_local.py` & `tests/` import grouping, wire `ruff check` into `.github/workflows/backend.yml`, and enforce CI/noqa contract guardrails in `test_architecture.py` | Enforceable Architecture & CI | Very High | Very Low | `pyproject.toml`, `backend.yml`, `benchmark_local.py`, `test_architecture.py` | `done (APPROVED 0b1d276)` |
| **R7** | Final full-suite verification, source archive integrity check, QA `.app` verification + cleanup, governance doc wrap-up | Verification | High | Low | Governance docs & verification | `done` |

## Post-Convergence Follow-Ups (Completed on `0.9.1`)
- `done`: Onboarded extensionless standalone Python script `tools/openmollab-ai` (544 LOC) to `ruff check` (fixed `TRY004` at lines 41 & 74 and `BLE001` at line 514; wired into `.github/workflows/backend.yml` and `test_architecture.py`).
- `done`: Migrated `test_workflow_regressions.py` directly onto `cloning.evaluate_gg_fidelity`, `codon_opt.find_repeats`, and `orfs_restriction.find_orfs_in_sequence`, and removed the 2 private compatibility aliases from `design_studio.py`.
- `done`: Executed approved decisions `PD-001`–`PD-004` (`0.9.1` version SSOT + `OpenMolLab 0.9.1 Dev.app` launcher & bundle, `quality.py` PD-002 docstring, flat package layout, `SCHEMA` alias retention).

## Evaluated & Explicitly Skipped (Deletion Test / Semantics)
- **Merging `quality.summarize_ab1` into `sanger.parse_trace`**: Different external acceptance contracts (minimal PBAS+PCON vs full chromatogram PLOC+DATA9-12). Recorded in `pending-decisions.md`.
- **Creating a separate `config.py` for 4 env vars**: Each env var (`OPENMOLLAB_DATA_DIR`, `OPENMOLLAB_BLAST_BIN_DIR`, `OPENMOLLAB_PRIMER3_BIN_DIR`, `OPENMOLLAB_PRIMER3_CONFIG`) is owned by a single cohesive subsystem (`cli`, `references`, `engines`). Adding an indirection layer fails the Deletion Test.
- **Replacing `tools/openmollab-ai`'s local JSON helper**: Must remain a standalone zero-import executable without `openmollab` on `sys.path`.
