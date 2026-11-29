# ADR-0010: Single Source of Truth for Shell Launchers and Source Archive Allowlist

- **Status**: Accepted (Round 4)
- **Context**:
  - `tools/openmollab-mcp` (23 lines) duplicated 19 lines of `OpenMolLab 0.9.0/0.8.0/0.7.0/0.6.0 Dev.app` runtime discovery and `OPENMOLLAB_DATA_DIR` export verbatim from `tools/openmollab-local`. Any new app version required editing both scripts in lockstep.
  - `tools/build-source-archive.py` maintained a hardcoded allowlist (`FILES`, `BACKEND`, `TESTS`) that had drifted out of sync with the repository (missing 17+ backend modules, 8+ test files, 3 Swift files, `tools/openmollab-mcp`, and architecture/ADR docs).
- **Options Considered**:
  1. **Option A (Chosen)**:
     - Delegate `tools/openmollab-mcp` directly via `exec "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/openmollab-local" mcp "$@"`, removing 19 duplicated lines and adding zero new files.
     - Keep `tools/build-source-archive.py`'s security-oriented explicit allowlist (offline/non-git safe, prevents bundling `.app`/`.venv`/secrets), organize it clearly (`FILES`, `MACOS_SWIFT`, `BACKEND`, `TESTS`, `DOCS`), bring it to 100% parity with all tracked source files, and lock parity permanently with a `@pytest.mark.contract` check in `services/api/tests/test_architecture.py`.
  2. **Option B (Rejected)**: Create a shared `tools/_resolve_runtime.sh` helper sourced by both scripts. Fails the Deletion Test: adds a third script file when direct `exec` delegation achieves identical behavior with zero indirection.
  3. **Option C (Rejected)**: Replace `tools/build-source-archive.py` allowlist with `git ls-files` or filesystem globs. Unsafe for non-git OneDrive distributions and weakens the security boundary against accidentally packaging local artifacts or secrets.
- **Consequences**:
  - Runtime discovery and default `OPENMOLLAB_DATA_DIR` logic now has a single authoritative owner (`tools/openmollab-local`).
  - Any future module, test, Swift file, or tool script added without updating `tools/build-source-archive.py` immediately fails `pytest -m contract` in CI.
