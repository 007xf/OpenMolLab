# ADR-0013: Local-First Two-Tier Architecture and Global Tech-Stack Selection (0.5.0)

- **Status**: Accepted (0.5.0 Architecture Audit)
- **Context**:
  - OpenMolLab is an offline-first molecular biology design, experimental verification, and local omics workbench shipping as a single self-contained macOS `.app` bundle (`OpenMolLab 0.5.0 Dev.app`) with an identical headless CLI (`tools/openmollab-local`) and stdio MCP server (`tools/openmollab-mcp`) sharing one SQLite WAL + content-addressed blob workspace.
  - Across `2309f5f` (backend modularization: 107 Python modules, 0 circular imports, 0 cross-module private accesses, declarative `evidence_registry.py`) and `95f2894` (macOS SwiftUI modularization: 33 Swift files, `DesignTokens`, `AppRouter`, `APIServices`, `SmokeTestRunner`, `DesignStudioDemo`), structural coupling was reduced to strict unidirectional layers.
  - Before optimizing performance or considering any cross-language rewrites, Phase 2–3 evaluated the whole system from first principles across runtime latency, memory footprint, safety, bioinformatics library coverage, packaging complexity, and AI-agent maintainability.
- **Architectural Options Considered**:
  1. **Option A — Retain & Harden Local-First Two-Tier Architecture (Chosen)**:
     - Native macOS Swift 5 + SwiftUI + AppKit/Metal desktop client (`apps/macos/*.swift`) communicating over loopback HTTP+JSON (`127.0.0.1` + owner-only bearer token + stdin/PID watchdog) with a single bundled Python 3.13 + FastAPI + SQLite WAL sidecar, subprocess-isolated worker queue (`jobs.py` + `worker.py`), and shared direct-Python CLI/MCP entrypoints.
     - Keep heavy numerical and bioinformatics kernels inside existing C/C++ libraries (`NumPy/SciPy` BLAS, `primer3-py`, `mappy`/`minimap2`, `pysam`/`htslib`, optional local `BLAST+`/`MAFFT`/`MUSCLE`) and accelerate the two remaining pure-Python quadratic/quartic hotspots (`msa._align_profiles` and `thermo.fold_dna_mfe`) via NumPy vectorization + integer-indexed DP without adding a third compiled language toolchain.
  2. **Option B — Rewrite Backend Core in Rust (PyO3 or Axum Server) (Rejected)**:
     - Adding a Cargo/Rust toolchain alongside Xcode CLT (`swiftc`), CPython 3.13 (`uv`), and native `minimap2` C builds would require maintaining a third compiler/ABI boundary, rewriting or FFI-bridging Biopython (GenBank/EMBL/SnapGene/ProtParam/REBASE), `primer3-py`, `pysam`, `rdmlpython`, and SciPy statistical models, and inflating CI/release packaging complexity for gains already achievable inside NumPy + existing C extensions.
  3. **Option C — Cross-Platform Electron / WebView Shell + Node/TypeScript (Rejected)**:
     - Sacrifices native 120fps AppKit/Canvas plasmid/chromatogram responsiveness, doubles bundle footprint with Chromium, and introduces a fourth runtime while the primary interactive client is native Apple Silicon macOS.
  4. **Option D — Microservices / Multi-Daemon Split (Rejected)**:
     - Violates single-workspace SQLite WAL transactional atomicity, complicates sidecar lifecycle/watchdog cleanup, and adds pure IPC overhead on a single-user local machine.
- **Module-Level Tech-Stack Decisions (Retain / Refactor / Replace / Rewrite / Remove)**:
  - **Retain**:
    - `apps/macos/*.swift` (Swift 5 + SwiftUI/AppKit): native rendering, zero Electron overhead, single `swiftc` build, Xcode CLT safe (`@ObservedObject` only).
    - `services/api/openmollab/{storage,schema,backup,package_crypto,processes}.py` (Python + SQLite WAL + `cryptography`): atomic single-file durability, audited `scrypt` + AES-256-GCM.
    - `services/api/openmollab/{app,mcp_*,local_cli,conversion_cli,measurement_workflow,omics_workflow}.py` (FastAPI + Pydantic v2 + stdio JSON-RPC): 155 OpenAPI paths + 107 MCP tools with automatic OpenAPI contract lock.
    - Existing native C/C++ bioinformatics bindings (`mappy`/`minimap2`, `primer3-py`, `pysam`, `NumPy/SciPy`, optional `BLAST+`).
  - **Refactor (Targeted Engineering & Performance)**:
    - `services/api/openmollab/cli.py` & `design_cli.py`: defer heavy imports (`uvicorn`, `create_app`, `crispr`, `msa`, `thermo`, domain CLI dispatchers) to command execution so CLI cold start drops by ~8×–10×.
    - `services/api/openmollab/msa.py` & `thermo.py`: vectorize profile scoring (`S = freq_a @ sub_mat @ freq_b.T`) and optimize DP inner loops with integer base encodings and precomputed pair indices, verified via differential tests against the original reference algorithms.
    - `services/api/openmollab/storage.py` & `jobs.py`: streaming SHA-256 blob deduplication (`file_identity`), safe SQLite cache/temp PRAGMAs, and event-driven in-process `Worker` wake-up (< 1 ms claim latency).
    - `tools/build-minimap2-engine.py`: bounded chunk-reading loop to eliminate partial HTTP read failures during archive download.
    - `apps/macos/{PlasmidMapView,WorkspaceView}.swift`: non-overlapping bottom map control bar and minimum-height callout margins.
  - **Replace / Rewrite / Remove**:
    - **None forced**: no module requires cross-language rewrite once `msa.py` and `thermo.py` are vectorized in Python+NumPy (see ADR-0014); dead code (`SequenceMap`, duplicate bio/JSON helpers) was already removed in prior rounds and locked by `test_architecture.py`.
- **Consequences**:
  - Total toolchain footprint stays minimal (Swift 5 + CPython 3.13 + Clang for pinned `minimap2`), keeping builds, offline reproducibility, and multi-agent code maintenance fast and low-risk.
  - If future workloads ever demand > 5,000 bp built-in MSA without MAFFT/MUSCLE or > 400 bp full-chain DNA folding without ViennaRNA, an isolated C99 shared library behind `msa.py`/`thermo.py` remains a clean, drop-in upgrade path because both modules sit behind stable Layer-1/2 contracts.
