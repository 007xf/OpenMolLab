# ADR-0003: Split Layer-2 `primer_library.py` from Layer-3 `reports.py`

- **Date**: 2026-11-28
- **Status**: Accepted (Implemented in R1)

## Context
`reports.py` (700 LOC) combined two distinct architectural layers:
- **Layer 2 (Entities)**: `primer_entities`, `saved_pairs`, `validations` — depended on by `evidence_runs`, `multiplex`, `design_cli`, `mcp_server`, and `reports`.
- **Layer 3 (Aggregation)**: frozen RUO `report_snapshots`, which aggregate `saved_pairs`, `analysis_runs`, `validations`, and `evidence_runs`.

Because `evidence_runs.py` imported `reports._saved_pair` and `reports._download` while `reports.py` lazy-imported `evidence_runs.require_evidence`, the two modules were mutually cyclic. In addition, `reports.py` duplicated `sequences.ensure_project` / `ensure_active_project` and exposed private `_saved_pair`, `_candidate`, `_primer_id`, `_download`, and `_spreadsheet_cell` to 5 other modules.

## Options Considered
1. **Extract `primer_library.py` (Layer 2) + move pure helpers to `storage.py` (Chosen)**:
   - Move `attachment_response` and `spreadsheet_cell` to `storage.py`.
   - Move `saved_pairs`, `primer_entities`, `validations`, `save_sync_design_pair`, and their routes into `primer_library.py` with public API (`get_saved_pair`, `get_candidate`, `ensure_primer_entity`, `selected_validations`).
   - Keep `reports.py` purely on Layer 3 report snapshot generation, rendering, and `/reports` routes.
2. **Extract only DB query helpers into a tiny `pair_queries.py` while keeping routes in `reports.py`**: *Rejected*: fails the Deletion Test—splits one entity's queries from its mutations/routes across two files (hurts Locality of Change).

## Complexity & Deletion Test
- **Eliminated complexity**: Breaks `reports ↔ evidence_runs` cycle, eliminates 45-LOC duplicate sync design pair persistence across `mcp_server.py` and `design_cli.py`, removes duplicated `_project`/`_active_project` guards, and eliminates 7 cross-module private `_` accesses.
- **Introduced complexity**: One cohesive Layer-2 module (`primer_library.py`) aligned cleanly with `sequences`, `jobs`, and `evidence_runs`.
- **Deletion Test**: Merging `primer_library.py` back into `reports.py` immediately restores the `reports ↔ evidence_runs` cycle.

## Consequences & Enforcement
- Exact HTTP routes, OpenAPI tags (`"Library and reports"`), and OpenAPI 3.1 schema are 100% preserved (`openapi.json` exact match verified).
- Enforced by `test_architecture.py` (`reports` forbidden in `evidence_runs` and `primer_library`, plus `test_openapi_snapshot_matches_live_app`).
