# ADR-0014: Lazy CLI Command Dispatch and Vectorized Bio-Compute Kernels

- **Status**: Accepted & Amended (0.5.0 Vectorized Python/NumPy + Native C99 Compute Kernels)
- **Context**:
  - Phase 0 profiling on Apple Silicon (bundled CPython 3.13.5) identified four concrete latency bottlenecks that dominate user-visible and AI-agent turnaround:
    1. `msa._align_profiles` (built-in UPGMA progressive+iterative MSA on 6 × 720 bp): **54,178 ms** (49.4 MiB peak) due to pure-Python inner-loop `Counter` pairwise scoring across ~9M DP cells.
    2. `thermo.fold_dna_mfe` (full-chain Zuker DNA MFE folding on 130 bp oligo): **7,967 ms** (2,563 ms at 90 bp) due to string/set allocations inside the quartic bulge/internal-loop DP (`d × i × p × q`).
    3. `openmollab --help` CLI cold startup: **1,218 ms** due to eager top-level imports of `uvicorn`, `app.create_app` (FastAPI + all routers), `crispr`, `engines`, `msa`, `references`, `thermo`, and all `design_cli_*` domain modules before argument parsing.
    4. `jobs.Worker` polling latency: up to **100 ms** idle sleep (`stopping.wait(0.1)`) before claiming newly submitted in-process jobs, plus `codon_opt` SA repeat/GC re-evaluation overhead and `fastq_qc` per-record overhead.
- **Options Considered & Decisions**:
  1. **Phase 1 — Lazy Transport Dispatch + NumPy/Integer-Indexed Kernels with Differential Equivalence Tests (Adopted as Universal Fallback)**:
     - Defer heavy imports in `cli.py` and `design_cli.py` into command-specific execution paths while keeping `argparse` parser registration lightweight and maintaining zero circular imports (verified by AST graph check in `test_architecture.py`).
     - In `msa._align_profiles`: compute the `(len_a, len_b)` profile-profile column substitution matrix via NumPy BLAS (`freq_a @ sub @ freq_b.T`) and wavefront affine-gap DP with packed 1-byte/cell tracebacks; vectorize `_sum_of_pairs_score` (exact integer pair counting) and `_strip_all_gap_cols`; skip unnecessary external binary `capability()` probes when `engine` is `"progressive"` or `"center_star"`.
     - In `thermo.fold_dna_mfe`: encode DNA bases as `0..3` integers, precompute flat 256-entry stacking energies, pair compatibility masks, vectorized NumPy closing bonuses, and compact `int32` trace tables.
     - Verify mathematical and output equivalence via automated differential tests (`tests/test_engineering_resilience.py`) comparing optimized kernels against exact reference implementations across randomized edge cases.
  2. **Phase 2 Amendment — Zero-Dependency ISO C99 Native Compute Library with Seamless Fallback (Adopted in 0.5.0)**:
     - After Phase 1 reduced MSA/MFE/FASTQ to `287 ms` / `33 ms` / `150 ms`, the remaining hotspots were still dominated by Python/NumPy loop dispatch overhead. Rather than adding Rust/Cython toolchains, we introduced a single self-contained ISO C99 shared library (`services/api/openmollab/csrc/bio_kernels.c`, compiled with built-in `/usr/bin/clang -O3 -std=c99 -Wall -Wextra -Werror -fPIC -shared` via `tools/build-bio-kernels.py`, zero dependencies beyond libc/libm):
       - `oml_kernels_abi_version()` (ABI v1 handshake).
       - `oml_msa_align_profiles(...)`: rolling 1D row affine-gap Needleman-Wunsch DP (`O(len_b)` working RAM) producing the exact packed 1-byte/cell traceback and tie-breaking of `msa._align_profiles`.
       - `oml_zuker_mfe_dp(...)`: flat C99 SantaLucia (2004) Zuker MFE DP fill (hairpin, stack, bulges, internal loops, multiloops, `WM`, `W`) writing the exact `int32` trace tables consumed by `thermo.fold_dna_mfe`'s Python traceback (producing bit-identical `dg`, `tm`, `dh`, `ds`, `dot_bracket`, `base_pairs`).
       - `oml_fastq_scan_chunk(...)`: atomic streaming 4-line FASTQ validator & per-base/Phred/cycle accumulator (256 KiB chunks over both `.fastq` and `.fastq.gz`), falling back seamlessly mid-stream via `_PrefixReader` to Python `records()` for multi-line wrapped records and paired-end files.
     - **Layer-0 Discovery (`bio.load_native_bio_kernels()`)**: lives in `openmollab/bio.py` (preserving `graph["bio"] == set()`, `graph["thermo"] <= {"bio"}`, and 0 cross-module `_` private access). Search order: (1) `OPENMOLLAB_NATIVE_KERNELS` env var (regular file, or `"0"`/`"off"`/`"none"`/`"false"`/`"disabled"` to force Python/NumPy fallback), (2) `<sys.executable>/../../../Tools/libopenmollab_kernels.{dylib,so}` (bundled inside `OpenMolLab.app/Contents/Resources/Tools/` by `apps/macos/build.sh`), (3) `<pkg>/csrc/libopenmollab_kernels.{dylib,so}` (local dev build; `*.dylib`/`*.so` gitignored and never committed).
- **Measured Performance Progression (Apple Silicon arm64, `scripts/benchmark_local.py --full`)**:

| Benchmark | Phase 0 (Pure Python) | Phase 1 (NumPy/Vectorized) | Phase 2 (Native C99 `-O3`) | Phase 1 -> Phase 2 Speedup |
|---|---:|---:|---:|---:|
| `msa_progressive_6x720` | `54,178 ms` | `286.76 ms` (4.662 MiB) | `25.33 ms` (4.584 MiB) | **11.3x** (2,139x vs Phase 0) |
| `thermo_mfe_90bp` | `2,563 ms` | `15.87 ms` (0.573 MiB) | `1.76 ms` (0.482 MiB) | **9.0x** (1,456x vs Phase 0) |
| `thermo_mfe_130bp` | `7,967 ms` | `33.27 ms` (1.177 MiB) | `1.41 ms` (0.993 MiB) | **23.6x** (5,650x vs Phase 0) |
| `thermo_mfe_200bp` | — | `85.30 ms` (`dg=-15469.58`) | `3.71 ms` (`dg=-15469.58`) | **23.0x** |
| `codon_opt_egfp_239aa` *(via MFE)* | — | `1,088.38 ms` (0.094 MiB) | `97.37 ms` (0.092 MiB) | **11.2x** |
| `fastq_qc_50k_150bp` | — | `150.27 ms` (2.396 MiB) | `21.71 ms` (1.030 MiB) | **6.9x** (2.3x less peak RAM) |

- **Consequences**:
  - Zero new external language toolchains or third-party dependencies; `apps/macos/build.sh` compiles and codesigns `libopenmollab_kernels.dylib` alongside `minimap2` in `< 0.5 s`, and environments without a compiled library fall back transparently to Phase 1 NumPy/Python.
  - Both `tools/build-bio-kernels.py` and `services/api/openmollab/csrc/bio_kernels.c` are registered in `tools/build-source-archive.py`; compiled binaries (`*.dylib`, `*.so`) are excluded via `.gitignore`.
  - Every kernel carries bit-exact C99-vs-Python/NumPy differential tests, chunk-boundary & malformed-input fuzz tests, C ABI bounds/error safety tests, and bounded performance-regression guardrails in `services/api/tests/test_engineering_resilience.py`.
