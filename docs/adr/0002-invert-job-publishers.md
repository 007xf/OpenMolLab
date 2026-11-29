# ADR-0002: Invert Job Finalization Publishers in `jobs.py`

- **Date**: 2026-11-28
- **Status**: Accepted (Implemented in R1)

## Context
`jobs.py:finalize()` lazily imported `references.publish_reference` and `reports.publish_report`, creating bidirectional import cycles `jobs ↔ references` and `jobs ↔ reports`.

## Options Considered
1. **Explicit publisher registry `jobs.register_publisher(kind, handler)` (Chosen)**: Domain modules register their specialized publication callbacks on module load (`"reference_index"` in `references.py`, `"report"` in `reports.py`). Unknown special kinds fail loudly with `ApiError(500, "PUBLISHER_NOT_REGISTERED", ...)`.
2. **Pass publisher dict into `Worker(...)` and `finalize(...)`**: *Rejected*: requires changing the signature of `jobs.finalize(store, job, result, error)`, which is called directly across multiple test suites (`test_backend.py`, `test_next_delivery.py`, `test_archive_exchange.py`, `test_evidence_runs.py`).
3. **Inline SQL publishing directly into `jobs.py`**: *Rejected*: leaks report and reference domain schemas and invariants into the generic job queue module.

## Complexity & Deletion Test
- **Eliminated complexity**: Breaks two bidirectional cycles (`jobs ↔ references`, `jobs ↔ reports`) and keeps `jobs.py` strictly focused on queue/attempt/run mechanics.
- **Introduced complexity**: 5 lines (`_PUBLISHERS` dict + `register_publisher()`).
- **Deletion Test**: Deleting the registry restores upward imports from the queue layer into domain layers.

## Consequences & Enforcement
- Public signature `jobs.finalize(store, job, result=None, error=None)` is 100% preserved.
- Enforced by `test_architecture.py::test_foundation_and_transport_layer_boundaries`.
