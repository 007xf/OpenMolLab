# ADR-0004: Move Synchronous Reference Indexing & Specificity to `references.py`

- **Date**: 2026-11-28
- **Status**: Accepted (Implemented in R1)

## Context
`mcp_server.py` duplicated 65 lines of `references.py` (`_collect_reference_entries`) and implemented synchronous BLAST indexing and specificity inside `MCPServer._tool_index_reference` and `_tool_check_specificity`. Consequently, `design_cli.py` imported and instantiated `MCPServer` solely to run the CLI `index-reference` and `specificity` commands—a transport-layer inversion.

## Options Considered
1. **Move canonical sync operations into `references.py` (Chosen)**: Expose `collect_reference_entries`, `entries_to_fasta`, `load_panel_sequences`, `verify_index_manifest`, `index_reference_sync`, and `check_specificity_sync` as public functions in `references.py`. Both `mcp_server.py` and `design_cli.py` delegate directly to `references.py`.
2. **Create a new `references_sync.py` facade**: *Rejected*: fails the Deletion Test—adds an extra module when `references.py` already owns reference schemas, `make_index`, `indexed_search`, and `publish_reference`.

## Complexity & Deletion Test
- **Eliminated complexity**: Deletes 170 lines of duplicated reference-indexing/specificity logic from `mcp_server.py`, removes the `design_cli -> mcp_server` transport inversion, removes `references._entries_to_fasta` / `references._load_panel_sequences` private leaks, and shares `verify_index_manifest` with `crispr.py`.
- **Introduced complexity**: One small `DirectSpecificityInput` Pydantic model inside `references.py` (eliminating `mcp_server`'s lazy import of Layer-3 `analysis.SpecificityInput`).

## Consequences & Enforcement
- CLI and MCP outputs remain 100% identical (verified by `test_mcp_server.py` and `test_phase2_phase3.py`).
- Enforced by `test_architecture.py` (`design_cli` cannot import `mcp_server`; `references` cannot import `analysis`).
