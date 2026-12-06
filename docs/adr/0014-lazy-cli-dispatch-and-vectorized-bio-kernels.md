# ADR-0014: Lazy CLI Command Dispatch and Vectorized Bio-Compute Kernels

- **Status**: Accepted (0.5.0 Performance Engineering)
- **Context**:
  - Phase 0 profiling on Apple Silicon (bundled CPython 3.13.5) identified four concrete latency bottlenecks that dominate user-visible and AI-agent turnaround:
    1. `msa._align_profiles` (built-in UPGMA progressive+iterative MSA on 6 × 720 bp): **54,178 ms** (49.4 MiB peak) due to pure-Python inner-loop `Counter` pairwise scoring across ~9M DP cells.
    2. `thermo.fold_dna_mfe` (full-chain Zuker DNA MFE folding on 130 bp oligo): **7,967 ms** (2,563 ms at 90 bp) due to string/set allocations inside the quartic bulge/internal-loop DP (`d × i × p × q`).
    3. `openmollab --help` CLI cold startup: **1,218 ms** due to eager top-level imports of `uvicorn`, `app.create_app` (FastAPI + all routers), `crispr`, `engines`, `msa`, `references`, `thermo`, and all `design_cli_*` domain modules before argument parsing.
    4. `jobs.Worker` polling latency: up to **100 ms** idle sleep (`stopping.wait(0.1)`) before claiming newly submitted in-process jobs, plus `codon_opt` SA repeat/GC re-evaluation overhead and `fastq_qc` per-record overhead.
- **Options Considered**:
  1. **Option A — Lazy Transport Dispatch + NumPy/Integer-Indexed Kernels with Differential Equivalence Tests (Chosen)**:
     - Defer heavy imports in `cli.py` and `design_cli.py` into command-specific execution paths while keeping `argparse` parser registration lightweight and maintaining zero circular imports (verified by AST graph check in `test_architecture.py`).
     - In `msa._align_profiles`: compute the entire `(len_a, len_b)` profile-profile column substitution matrix via a single NumPy BLAS matrix multiplication (`freq_a @ score_mat @ freq_b.T`) and optimize the affine-gap DP inner loop with compact flat arrays and direct float indexing.
     - In `thermo.fold_dna_mfe`: encode DNA bases as `0..3` integers, precompute flat 256-entry stacking energies, pair compatibility masks, closing bonuses, and per-row valid paired `q` index lists so the internal-loop scan visits **only** actually paired `(p, q)` states instead of every `(p, q)` coordinate, and vectorize/tighten multiloop and `W` splits.
     - Verify mathematical and output equivalence via automated differential tests (`tests/test_engineering_resilience.py`) comparing optimized kernels against exact reference implementations across randomized edge cases.
  2. **Option B — Compile a Custom C99/Cython Extension Module (Deferred)**:
     - Would require platform-specific binary compilation, packaging inside `apps/macos/build.sh`, and Linux/macOS CI wheel builds. Only justified if pure Python + NumPy fails to meet interactive latency targets (< 1.5 s for 6×720 bp MSA, < 500 ms for 130 bp Zuker MFE).
- **Consequences**:
  - Zero new external dependencies or build steps; identical behavior on macOS `.app` and Linux CI.
  - Every optimized algorithm carries both differential correctness tests and bounded performance-regression guardrails in `services/api/tests/test_engineering_resilience.py` and repeatable measurements in `services/api/scripts/benchmark_local.py`.
