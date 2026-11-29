# ADR-0001: Centralize Immutable SQLite DDL in `schema.py`

- **Date**: 2026-11-28
- **Status**: Accepted (Implemented in R1)

## Context
`storage.py:Store.initialize()` lazily imported 7 domain modules (`sequences`, `jobs`, `references`, `reports`, `evidence_runs`, `exchange_archive`, `library_catalog`) solely to concatenate their `SCHEMA` DDL strings. Because all 7 modules import `storage.py`, this created a hidden 10-module strongly connected cycle across Layer 0 and Layers 2–3.

## Options Considered
1. **Centralized Layer-0 `schema.py` (Chosen)**: Place immutable v1–v4 DDL constants and `MIGRATIONS` in `openmollab/schema.py` (zero internal imports). `storage.py` imports only `schema.py`. Domain modules retain a 1-line `SCHEMA = schema.<NAME>_SCHEMA` alias where existing contract tests (`test_next_delivery.py`) expect `<module>.SCHEMA`.
2. **Runtime schema registration from `app.py`**: Register each table DDL at app startup. *Rejected*: breaks standalone CLI, MCP, and unit tests that instantiate `Store(root).initialize()` without constructing FastAPI `app.py`, adding hidden initialization-order fragility.
3. **Leave lazy imports in `storage.py`**: *Rejected*: preserves a 7-edge upward cycle from the lowest storage layer into high-level domain routers.

## Complexity & Deletion Test
- **Eliminated complexity**: Removes 7 upward cyclic edges from `storage.py` and gives SQLite migrations v1–v4 one single auditable source of truth.
- **Introduced complexity**: One pure-data Layer-0 file (`schema.py`) with zero logic and zero dependencies.
- **Deletion Test**: Deleting `schema.py` immediately reintroduces upward cyclic imports from `storage.py` into 7 domain modules.

## Consequences & Enforcement
- `SCHEMA_VERSION = 4` and all v1→v4 SQLite DDL remain byte-for-byte compatible.
- Enforced automatically by `test_architecture.py::test_foundation_and_transport_layer_boundaries` (`schema` has 0 internal imports; `storage` imports only `schema`).
