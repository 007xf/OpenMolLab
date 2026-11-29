# ADR-0012: Deterministic Ruff Configuration and Automated CI Lint & Architecture Enforcement

- **Status**: Accepted (Round 6)
- **Context**:
  - `services/api/pyproject.toml` included `ruff` in `[dependency-groups].dev`, yet had no `[tool.ruff]` table and `.github/workflows/backend.yml` never executed `ruff check`.
  - Without explicit `[tool.ruff]` `src` / `known-first-party` configuration, running `ruff check` from repository root versus `services/api` (CI's `working-directory`) resolved first-party import grouping differently, producing 26 `I001` mismatches in `tests/` and 5 lint issues in `scripts/benchmark_local.py` (`SIM117`, `B023`).
  - All architectural invariants established across Rounds 1–5 live in `services/api/tests/test_architecture.py` marked `@pytest.mark.contract`, which CI runs via `uv run pytest -m 'contract or recovery'`.
- **Options Considered**:
  1. **Option A (Chosen)**:
     - Add canonical `[tool.ruff]` (`target-version = "py311"`, `src = [".", "tests"]`, `[tool.ruff.lint.isort] known-first-party = ["openmollab"]`) inside `services/api/pyproject.toml` (Single Source of Truth alongside `[tool.setuptools]` and `[tool.pytest.ini_options]`) with zero `ignore` / `per-file-ignores`.
     - Fix the 5 real lint issues in `services/api/scripts/benchmark_local.py` and normalize the `I001` import grouping in `services/api/tests/*.py` so `ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py` passes with 0 errors from any working directory.
     - Wire `uv run ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py` into `.github/workflows/backend.yml` test CI (strictly push/PR test verification, not deployment/release).
     - Add `@pytest.mark.contract` guardrails in `services/api/tests/test_architecture.py` verifying CI lint + contract-test wiring, `[tool.ruff]` zero-ignore configuration, and zero new `# noqa` / `# type: ignore` suppressions.
  2. **Option B (Rejected)**: Add a separate root `ruff.toml` duplicating Python project metadata outside `services/api/pyproject.toml`. Splits Python tool configuration across two files and weakens locality of change.
- **Consequences**:
  - Every PR/push in CI automatically enforces both zero-warning `ruff check` across backend, tests, scripts, and tooling AND every `@pytest.mark.contract` architectural boundary check in `test_architecture.py`.
  - Future developers and agents cannot silently drop CI checks, add lint ignores, or reintroduce eliminated architectural entropy.
