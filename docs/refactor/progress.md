# Architectural Governance Progress Log

> Isolated Git worktree branch: `arch/governance` (branched from `main` baseline `70bca0b`).
> All commits remain strictly inside the local isolated worktree (no push, no PR, no merge to `main`).

## Baseline (`70bca0b`)
- Source: 40 Python modules (~17.6k LOC), 10 macOS Swift files (~3.9k LOC), 4 launcher/packaging tools, 25 test files (4,321 LOC).
- Behavior baseline: `190 passed` (real `BLAST+ 2.17.0` + `Primer3` + `primer3-py`), `openapi.json` exact match (87 paths).
- Entropy baseline: 10-module circular import SCC, `design_cli -> mcp_server` transport inversion, 39 cross-module private `_` accesses, 10 SSOT duplications, 42 `ruff` lint warnings, dead Swift `SequenceMap` view, 15-file drift in `tools/build-source-archive.py`.

---

## Round 1 (`R1`) — Eliminate Circular Dependencies & Transport Inversion
- **Status**: **COMPLETED & APPROVED** (`af4fb21`, `caa93b3`, `ca01115`).
- **ADRs**: `0001`, `0002`, `0003`, `0004`.
- **Changes**:
  - Created `schema.py` (Layer 0) and removed 7 upward domain imports from `storage.py`.
  - Added `jobs.register_publisher()` and inverted `"report"` / `"reference_index"` finalization.
  - Split Layer-2 `primer_library.py` from Layer-3 `reports.py`, breaking `reports ↔ evidence_runs`, removing `_project`/`_active_project` duplication, and unifying sync design pair persistence (`save_sync_design_pair`).
  - Moved `attachment_response` and `spreadsheet_cell` to `storage.py`.
  - Moved `collect_reference_entries`, `entries_to_fasta`, `load_panel_sequences`, `verify_index_manifest`, `index_reference_sync`, and `check_specificity_sync` to `references.py`, breaking `design_cli -> mcp_server` and deleting 170 duplicated lines from `mcp_server.py`.
  - Cleaned `exchange_archive.py` (`sqlite3.Row` tagging without `# noqa`).
  - Added `services/api/tests/test_architecture.py` (`@pytest.mark.contract`) locking 0 cycles (relative, absolute, and function-local), Layer 0/1/2/3/4 boundaries, publisher guard, and exact `openapi.json` sync.
- **Verification**: `190` baseline + `4` architecture contract tests = `194 passed`; `ruff check` 0 errors on all R1 files; `openapi.json` exact match (87 paths).
- **Independent Acceptance**:
  - First review (`caa93b3`): `REJECT` — flagged 3 blocking items (absolute `from openmollab...` AST blind spot, uncalled `storage.load_strict_json`, unused `primer_library` import + dead `__all__` in `reports.py`) and 4 improvements.
  - Second review (`ca01115`): **`APPROVE`** — all blocking items and improvements verified resolved; net `+38` LOC solely from module headers/docstrings/types, zero dead exports, zero `# noqa` / test weakening.

---

## Round 2 (`R2`) — Canonical Bio Primitives, Spliced CDS Engine, Strict JSON/CSV & Repo-Wide Ruff Hygiene
- **Status**: **COMPLETED & APPROVED** (`dc0b97c`, `4badfdb`, `bbe993b`).
- **ADRs**: `0005`, `0006`, `0007`.
- **Baseline commit**: `dc0b97c` (`test_r2_baseline.py` locking public behavior boundaries).
- **Changes**:
  - Created Layer-0 `bio.py` (`reverse_complement` IUPAC+gap, `oligo_biophysics`, `is_gt_wobble`, `StrictModel`, `Oligo`, `LongOligo`, `OligoTail`) and deleted 5 parallel `reverse_complement` implementations, 5 duplicate `StrictModel` definitions, and 4 redundant local aliases.
  - Created Layer-1 `cds.py` unifying ~250 LOC of duplicated spliced-CDS consequence code across `sanger.py` and `design_studio.py`, preserving both Sanger empty-translation skipping and mutagenesis full-CDS knockout (`mutant_length_aa=0`).
  - Centralized `load_strict_json` in `storage.py` and migrated all 7 callers, removing 5 cross-domain edges into `project_exchange.py`; migrated `wetlab.py` onto `storage.spreadsheet_cell` and deleted `wetlab._csv_safe`.
  - Promoted cross-module helpers (`resolve_record`, `save_construct`, `build_package`, `write_new`) to public APIs, eliminating all cross-module private `_` accesses.
  - Tightened `references.check_specificity_sync` to `ensure_active_project`.
  - Fixed all 40 baseline `ruff` findings repo-wide (including `B023` late-binding loop variable in `safe_plugins.py:94`) with zero `# noqa`.
  - Expanded `test_architecture.py` enforcing Layer-0/1 purity, `project_exchange` allowlist `<= {"app"}`, 0 cross-module private accesses (including dotted imports & `getattr`), and canonical bio/storage SSOT.
- **Verification**: `201` tests passing (including `test_r2_baseline.py` untouched); repo-wide `ruff check` = 0 errors; OpenAPI 3.1 exact match (87 paths).
- **Independent Acceptance**:
  - First review (`4badfdb`): `REJECT` — flagged 2 blocking items (`cds.py` full-CDS mutagenesis knockout empty-translation regression; `test_architecture.py` `Bio.Seq` import & dotted `import openmollab.<mod>`/`getattr` blind spots) and 3 cleanup improvements.
  - Second review (`bbe993b`): **`APPROVE`** — 0 blocking issues, 0 non-blocking issues; net `+47` LOC while deleting ~250 LOC duplicate CDS logic, 5 reverse-complement copies, 2 JSON parsers, 1 CSV sanitizer, 5 `StrictModel` copies, 4 redundant aliases, and 6 unwanted edges.

---

## Round 3 (`R3`) — Extract `thermo.py` & Decompose `design_studio.py`
- **Status**: **COMPLETED & APPROVED** (`3c8e6c0`, `4bd2447`, `e5fa962`).
- **ADRs**: `0008`, `0009`.
- **Baseline commit**: `3c8e6c0` (`test_r3_baseline.py` locking public HTTP `/tools/*` contracts, untouched).
- **Changes**:
  - Extracted pure Layer-1 `thermo.py` (309 LOC, depending solely on `bio.py`) encapsulating `Conditions`, `ThermoParams`, `conditions_kwargs`, `thermo_struct`, `primer3_py_identity`, >60 bp-safe `safe_calc_*` wrappers, `score_primer_binding_risk`, and `predict_amplicon_thermo`.
  - Moved `circular_slice` to Layer-0 `bio.py` and migrated all callers (`engines.py`, `multiplex.py`, `cloning.py`, `orfs_restriction.py`).
  - Decomposed the 2,505-LOC `design_studio.py` god module into cohesive domain modules: `constructs.py` (350 LOC), `orfs_restriction.py` (277 LOC), `cloning.py` (960 LOC), `codon_opt.py` (771 LOC), and thin HTTP router `design_studio.py` (189 LOC).
  - Migrated `crispr.py`, `design_cli.py`, `mcp_server.py`, `analysis.py`, `worker.py`, and `multiplex.py` directly onto domain modules and `thermo.*`; removed dead `bindings` parameter and duplicate `_structure` helper in `multiplex.py`.
  - Expanded `test_architecture.py` enforcing Layer-1 `thermo` purity, `design_studio` allowlist `<= {"app", "mcp_server"}`, zero-exception `primer3*` import ban + manual salt-condition dict ban outside `thermo.py`, and `circular_slice` SSOT.
- **Verification**: `203 passed` (with real BLAST+ 2.17.0 and untouched `test_r3_baseline.py`), `ruff check --no-cache` = 0 errors, OpenAPI 3.1 exact match (87 paths).
- **Independent Acceptance**:
  - First review (`4bd2447`): `REJECT` — flagged 4 blocking items (`primer3` guardrail blind spot via `multiplex.py`, two manual `mv_conc` dicts in `cloning.py`, `engines.circular_slice` left in `multiplex.py`, denylist instead of allowlist for `design_studio`).
  - Second review (`e5fa962`): **`APPROVE`** — 0 blocking issues; airtight allowlist & zero-exception `primer3` encapsulation verified across full cumulative diff `3c8e6c0..e5fa962`.

---

## Round 4 (`R4`) — Launcher Delegation & Source Archive SSOT
- **Status**: **COMPLETED & APPROVED** (`87bfbc4`, `cb984ab`, `5abaf5c`).
- **ADRs**: `0010`.
- **Baseline commit**: `87bfbc4` (`test_r4_baseline.py` locking `tools/openmollab-mcp` stdio JSON-RPC + missing-runtime exit and `tools/build-source-archive.py` ZIP creation & overwrite refusal, untouched).
- **Changes**:
  - Replaced 19 duplicated lines of Dev.app runtime discovery in `tools/openmollab-mcp` with `exec "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/openmollab-local" mcp "$@"`.
  - Updated `tools/build-source-archive.py` allowlist from 96 stale files to 138 tracked source/asset/test/tool/example/doc/workflow files organized into named tuples (`FILES`, `DOCS`, `MACOS_SWIFT`, `BACKEND`, `TESTS`) with a `source_files()` helper.
  - Added 3 `@pytest.mark.contract` guardrails in `services/api/tests/test_architecture.py`:
    - `test_openmollab_mcp_delegates_to_openmollab_local` (non-comment exec check + live `--data-dir` CLI forwarding test via `Store(cli_dir).database`).
    - `test_source_archive_allowlist_covers_repository_sources` (100% parity across all 12 shipped source/asset/test/tool/example/doc/workflow directories + symlink/ROOT containment checks with `dont_write_bytecode=True`).
    - `test_subprocess_boundary_and_blast_usage_report_disabled` (package-wide process-spawner allowlist covering `subprocess`, `os.{system,popen,spawn*,exec*}`, `asyncio.create_subprocess_*`; `references.probe()`-only direct subprocess AST check + live runtime `BLAST_USAGE_REPORT=false` tests for both `references.probe()` and `processes.execute()`).
- **Verification**: `104 passed` on `pytest -m 'contract or recovery'`, `ruff check --no-cache` = 0 errors, `tools/__pycache__` absent, `test_r4_baseline.py` untouched.
- **Independent Acceptance**:
  - First review (`cb984ab`): `REJECT` — production tooling changes passed cleanly, flagged 3 guardrail blind spots in `test_architecture.py` (decoupled `BLAST_USAGE_REPORT` AST check + missing `references.probe()` runtime test, `os`/`asyncio`/`getoutput` process-spawner gaps, 5 unchecked shipped directories in archive parity check).
  - Second review (`5abaf5c`): **`APPROVE`** — 0 blocking issues, 0 non-blocking issues.

---

## Round 5 (`R5`) — Decouple macOS SwiftUI Monoliths & Unify Support Helpers
- **Status**: **COMPLETED & APPROVED** (`0cbc353`, `09a8ace`, `6934232`).
- **ADRs**: `0011`.
- **Baseline commit**: `0cbc353` (`test_r5_baseline.py` locking 0-warning Swift 5 `-typecheck -warnings-as-errors` on all `apps/macos/build.sh` sources, untouched).
- **Changes**:
  - Deleted dead `struct SequenceMap: View` (69 LOC, 0 callers) from `apps/macos/main.swift`.
  - Extracted `apps/macos/Support.swift` (26 LOC: `Object`, `str`, `num`, `items`, `pretty`, `appPython`, `AppError`, canonical `Dictionary.idKey`) and deleted duplicate private `Dictionary` extensions (`runKey`, `evidenceKey`) from `Conversion.swift` and `Measurements.swift`.
  - Split `apps/macos/main.swift` (1,120 → 292 LOC) into `Client.swift` (458 LOC), `WorkspaceView.swift` (284 LOC), and `main.swift` (`Desktop` lifecycle, smoke runner, app bootstrap).
  - Split `apps/macos/DesignStudio.swift` (990 → 384 LOC) into `DesignStudio.swift` (state, shell, core tabs, `VirtualGelView`) and `DesignStudioTabs.swift` (613 LOC `extension DesignStudioView` for specialized workflow tabs & API helpers).
  - Updated `apps/macos/build.sh` and `tools/build-source-archive.py` to all 14 Swift sources.
  - Added 2 `@pytest.mark.contract` Swift guardrails in `services/api/tests/test_architecture.py`: `shlex`-parsed `build.sh` 100% Swift parity check and a stateful Swift lexical scanner (nested block comments, extended raw strings, recursive interpolations) enforcing zero `@State`/`@Observable`/`#Preview` macros, zero `SequenceMap`, and single `Support.swift` `Dictionary` extension.
- **Verification**: `ruff check --no-cache` = 0 errors; `test_architecture.py` + `test_r5_baseline.py` = `14 passed` (0-warning Swift 5 typecheck); isolated QA `.app` build in `/tmp` + `codesign --verify --strict` + bilingual `--smoke --lang zh` & `--smoke --lang en` = PASS; net `-60` Swift LOC across touched Swift files.
- **Independent Acceptance**:
  - First review (`09a8ace`): `REJECT` — all Swift refactoring, dead-code removal, and build/archive parity passed cleanly; flagged 2 blocking regex/lexer defects in `_strip_swift_comments_and_strings` (interpolation polarity inversion & raw strings) and token boundary edge cases in `test_architecture.py`.
  - Second review (`6934232`): **`APPROVE`** — 0 blocking issues; stateful Swift scanner verified across all 14 Swift files (0 leaked CJK/quotes/inversions) and 14 adversarial cases.

---

## Round 6 (`R6`) — Deterministic Ruff Config, Zero-Drift CI Wiring & Suppression Guardrails
- **Status**: **COMPLETED & APPROVED** (`8b37c0b`, `dc84ec4`, `0b1d276`).
- **ADRs**: `0012`.
- **Baseline commit**: `8b37c0b` (`test_r6_baseline.py` locking `benchmark_local.py` JSON output, `pyproject.toml` packaging/markers, and core CI workflow stages, untouched).
- **Changes**:
  - Added canonical zero-ignore `[tool.ruff]` (`target-version = "py311"`, `src = [".", "tests"]`, `known-first-party = ["openmollab"]`) to `services/api/pyproject.toml`.
  - Fixed all 5 lint findings in `services/api/scripts/benchmark_local.py` (`SIM117` combined `with` + `B023` direct `measured(call, expected, *args, **kwargs)`) and normalized `I001` import blank-line grouping in `services/api/tests/*.py` (0 test logic/assertion changes).
  - Wired `uv run ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py` into `.github/workflows/backend.yml` strictly before `uv run pytest -m 'contract or recovery'`.
  - Added `@pytest.mark.contract` guardrail `test_ci_enforces_ruff_and_contract_guardrails_without_suppressions` enforcing zero shadow `ruff.toml`/`.ruff.toml`, zero `[tool.ruff]` ignore/select/exclude keys, `shlex`-parsed CI ruff + contract pytest steps without suppression flags, and recursive `tokenize`-based bans on `# ruff: ignore/disable/enable`, `# isort: off/skip/skip_file`, `# type/pyright/ty/mypy` ignores, and new `# noqa` comments.
- **Verification**: `ruff check --no-cache` = 0 errors from both `services/api` and repo root; `16 passed` on `test_architecture.py` + `test_r6_baseline.py`; `test_r6_baseline.py` untouched.
- **Independent Acceptance**:
  - First review (`dc84ec4`): `REJECT` — all config, script, test-import, and CI changes passed cleanly; flagged 4 blocking guardrail blind spots in `test_architecture.py` (Ruff 0.17.6 native `# ruff: ignore/disable` & `# isort: skip` directives, shadow `ruff.toml` / `select` narrowing, CLI `-e`/step-structure checks in `backend.yml`, non-recursive `.glob`).
  - Second review (`0b1d276`): **`APPROVE`** — 0 blocking issues across full cumulative diff `8b37c0b..0b1d276`.

---

## Round 7 (`R7`) — Final End-to-End Verification & Governance Wrap-Up
- **Status**: **COMPLETED** (final docs updated, full E2E verification executed against final HEAD).
- **Scope**: Full `ruff check --no-cache` (both CWDs), full `pytest -q` (including `real_engine` with `BLAST+ 2.17.0` + `Primer3` + `primer3-py` + Swift 5 `-typecheck -warnings-as-errors`), `services/api/scripts/smoke_backend.py`, `tools/build-source-archive.py` integrity test, and macOS QA `.app` build + strict codesign + bilingual `--smoke` (verified on R5's identical Swift/backend tree and clean temp cleanup).
