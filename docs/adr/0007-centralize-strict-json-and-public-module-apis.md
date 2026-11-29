# ADR-0007: Centralize Strict JSON & CSV Escaping in `storage.py` and Eliminate Cross-Module Private Access

- **Date**: 2026-11-28
- **Status**: Accepted (Round 2)

## Context
1. Six unrelated modules (`conversion_cli`, `elab_read`, `lab_import`, `lims_import`, `project_exchange`, `terminal_workflow`) imported `load_json` from `project_exchange.py` (an `.omlp` archive module), while `safe_plugins.py` re-implemented the exact same duplicate-key / NaN-rejecting JSON parser locally.
2. `wetlab.py:_csv_safe` duplicated `storage.spreadsheet_cell` byte-for-byte.
3. Cross-module private imports persisted: `design_studio._resolve_record` / `_save_construct` (called by `crispr`, `mcp_server`, `design_cli`) and `conversion_cli._package` / `_write` (called by `terminal_workflow`).
4. `references.check_specificity_sync` used `ensure_project` instead of `ensure_active_project` when persisting `jobs`/`analysis_runs`, diverging from HTTP `POST /primers/specificity`.

## Options Considered
1. **Move `load_strict_json` to Layer-0 `storage.py`, migrate all 7 callers, migrate `wetlab.py` to `storage.spreadsheet_cell`, and promote genuine cross-module helpers to public names (Chosen)**.
2. **Keep `load_json` in `project_exchange.py`**: *Rejected*: forces eLabFTW, LIMS, lab-import, and plugins to depend on `.omlp` sequence-project packaging.

## Complexity & Deletion Test
- **Eliminated complexity**: Removes duplicate strict JSON & CSV sanitizers, eliminates 5 unnecessary edges into `project_exchange.py`, eliminates ALL remaining cross-module private (`_`) calls across the entire Python codebase, and fixes all 40 baseline `ruff` findings (including `B023` late-binding loop variable in `safe_plugins.py:97`) with zero `# noqa`.
- **Deletion Test**: Every helper in `storage.py` (`load_strict_json`, `spreadsheet_cell`, `attachment_response`) has multiple direct callers across layers.

## Consequences & Enforcement
- Enforced by `test_architecture.py`: zero cross-module private `_` accesses (alias-aware AST check), single canonical `spreadsheet_cell` / `load_strict_json`, and repo-wide `ruff check` 0 errors.
