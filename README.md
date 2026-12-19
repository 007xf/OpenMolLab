<div align="center">

<h1>OpenMolLab</h1>

<p><strong>Local-first macOS molecular biology &amp; bioinformatics workbench, offline by default and built for human–AI co-design.</strong></p>

<p>
  <strong>English</strong> &nbsp;|&nbsp; <a href="README.zh-CN.md">简体中文</a>
</p>

<p>
  <a href="https://github.com/007xf/OpenMolLab/releases/tag/v0.5.3"><img src="https://img.shields.io/badge/version-v0.5.3-0F766E?style=flat-square" alt="Version v0.5.3"></a>
  <img src="https://img.shields.io/badge/platform-macOS%2014%2B%20%C2%B7%20Apple%20Silicon-1E293B?style=flat-square&logo=apple&logoColor=white" alt="macOS 14+ Apple Silicon">
  <a href="LICENSE"><img src="https://img.shields.io/badge/source%20license-MIT-0284C7?style=flat-square" alt="Source License MIT"></a>
  <a href="docs/licenses/GPL-3.0.txt"><img src="https://img.shields.io/badge/bundled%20DMG-GPL--3.0--or--later-7C3AED?style=flat-square" alt="Bundled DMG GPL-3.0-or-later"></a>
  <img src="https://img.shields.io/badge/tests-645%20passed-16A34A?style=flat-square" alt="645 tests passed">
  <img src="https://img.shields.io/badge/privacy-offline%20by%20default-0D9488?style=flat-square" alt="Offline by default">
</p>

<p>
  <a href="#screenshots">Screenshots</a> &bull;
  <a href="#key-capabilities">Capabilities</a> &bull;
  <a href="#installation">Install DMG</a> &bull;
  <a href="#ai-agent--mcp-integration">MCP &amp; CLI</a> &bull;
  <a href="#build-from-source">Build</a> &bull;
  <a href="#acknowledgments">Acknowledgments</a> &bull;
  <a href="#license">License</a>
</p>

</div>

---

**OpenMolLab** pairs a native macOS **SwiftUI / AppKit** desktop client with a local loopback **Python / FastAPI + SQLite WAL** engine (`127.0.0.1`), **zero-dependency ISO C99 compute kernels**, and a standard **stdio MCP server & CLI**. Scientists and AI agents (such as Claude Code, Codex, Cursor, or Antigravity) work directly on the **exact same local SQLite workspace**—running deterministic cloning, primer verification, and wet-lab QC without uploading sequences or assay data to the cloud.

All computational outputs are explicitly tagged `validation: "untested"` (**Research Use Only**) until linked to archived wet-lab experimental evidence.

> **Status:** `v0.5.3` (build `26`, SQLite schema `v17`) — desktop application for Apple Silicon macOS (`arm64`). Bilingual **English / 简体中文** UI with **Light / Dark / System** appearance switching.

---

## Screenshots

| Interactive Plasmid Workbench & Primer Verification | ORF Biophysics, Virtual SDS-PAGE & Digest Gels |
| :---: | :---: |
| ![Interactive Plasmid Workbench](docs/images/en/01-workbench.jpg) | ![ORF Biophysics and Virtual Gels](docs/images/en/02-design-studio.jpg) |
| Circular/linear plasmid map (`pET28a_His_eGFP`), 6-frame dsDNA viewer, Primer3 candidates, SantaLucia thermodynamics, in-silico PCR & local BLAST+ specificity. | 6-frame ORF scan (MW, pI, &epsilon;<sub>280</sub>, GRAVY), REBASE restriction digests, and collision-free virtual SDS-PAGE &amp; agarose gels with SVG/PDF export. |

| Automated End-to-End Pipelines (`Gene → Plasmid`) | Multi-Sequence Alignment & 10-Module Studio |
| :---: | :---: |
| ![Automated Gene-to-Plasmid Pipeline](docs/images/en/03-pipeline.jpg) | ![Multi-Sequence Alignment](docs/images/en/04-msa.jpg) |
| `eGFP → pET-28a` Golden Gate (`BsaI`) + Q5 run: codon optimization, assembly, master mixes, 100%-coverage walking primers &amp; bench-ready reports. | Color-coded DNA/protein MSA (MAFFT or C99-accelerated UPGMA) with conserved-block extraction straight into Primer3. |

---

## Human–AI Co-Design Highlights

Unlike "chatbot wrappers" that ask an LLM to guess primer sequences or Tm values, OpenMolLab treats AI agents as **first-class co-pilots operating deterministic laboratory engines on your own machine**:

```mermaid
flowchart LR
    H["Scientist<br/>macOS SwiftUI GUI"] <-->|Live read/write| DB[("Shared Local SQLite WAL<br/>Projects · Sequences · Plans · Evidence")]
    A["AI Agent<br/>Claude Code · Codex · Cursor · AGY"] <-->|stdio MCP / CLI<br/>Zero cloud relay| DB
    DB --> E["Deterministic Local Engines<br/>Primer3 · BLAST+ · Minimap2 · ISO C99"]
    DB --> G["Audit & Safety Gates<br/>Revision Locks · Proposal Review · SHA-256"]
```

- **Zero-Hallucination Deterministic Grounding:** Agents never fabricate sequences, Tm, off-target hits, or digest fragments. Every scientific step executes locally through `Primer3`, `NCBI BLAST+`, `Minimap2`, `REBASE`, or the C99 kernels, and every prediction stays explicitly tagged `validation: "untested"` until archived wet-lab data is linked.
- **One Shared Workspace, Zero Copy-Paste:** Ask your agent to import a construct, screen primers against a local genome, run `gene-to-plasmid`, generate Q5 master mixes, or triage a qPCR/Sanger file—then immediately inspect the exact plasmid map, candidates, and checkable To-Do list in the native macOS app.
- **Full-Lifecycle MCP + CLI Surface:** Zero-dependency JSON-RPC 2.0 `stdio` MCP server (`tools/openmollab-mcp`, **107 domain-grouped tools**, 1 static resource, 9 resource templates, 5 reusable SOP prompts) plus **78 CLI contract commands** (`tools/openmollab-local`) and `tools/openmollab-ai` for offline, privacy-preserving AI handoff packets (omitting raw sequences/archive labels when requested).
- **Safe, Auditable Autonomy:** Transactional writes, optimistic revision checks, human proposal-review sheets for metadata/project edits, and isolated read-only vs. workspace-scoped execution boundaries ensure agents can accelerate workflows without silently corrupting lab records.
- **Verification** includes 645 pytest cases, 23 subtests, Swift type checks with warnings treated as errors, and a native paper reader smoke test.

<details>
<summary><strong>Example prompts you can run once connected via MCP</strong></summary>

1. *"Codon-optimize this protein for E. coli with an N-terminal 6xHis tag, run the `gene-to-plasmid` Golden Gate (`BsaI`) pipeline into `pET-28a`, save the construct and bench experiment plan into my active project, and flag any synthesis risks."*
2. *"Design exon-spanning qPCR primers for `NM_001101.5`, check local BLAST+ specificity against my indexed reference, and verify the top pair's thermodynamics under NEB Q5 conditions."*
3. *"Import `plate_run.rdml` into the project, compute multi-reference ΔΔCq with melt-curve checks, archive the raw input, and link the archived evidence run to the final To-Do step of my current plan."*

</details>

---

## Key Capabilities

OpenMolLab separates its **deep core molecular workbench & wet-lab provenance** from **bench-scale local omics workflows**:

### 1. Human + AI Agent Full-Lifecycle Co-Design
- **Shared Local State:** The native macOS GUI, local CLI (`tools/openmollab-local`), and zero-dependency JSON-RPC 2.0 stdio MCP server (`tools/openmollab-mcp`, **107 tools**, 1 static resource, 9 resource templates, 5 SOP prompts) read and write the exact same SQLite WAL workspace.
- **Auditable Collaboration:** AI agents can participate end-to-end—sequence import, primer/BLAST verification, pipeline execution, experiment plan & bench To-Do composition, and measured evidence triage—backed by transactional writes, revision checks, and human proposal review gates.

### 2. Core Molecular & Primer Design
- **Standard Engines & Biophysics:** Embedded `Primer3` (`primer3-py 2.4.0` / `primer3_core 2.6.1`, optional via `--extra engines`), full-chain **>60 bp Zuker DNA MFE folding** (SantaLucia 2004), 7 polymerase buffer apparent-Tm models, **Pryor et al. (2020) 256×256 Golden Gate fidelity matrix**, **Doench et al. (2016) CFD & Rule Set 2/3 CRISPR scoring** (SpCas9 / SaCas9 / Cas12a), DP+SA codon optimization, SADDLE multiplex PCR, and optional local **NCBI BLAST+ 2.17+**.
- **8 Specialized Primer Workflows:** Dual-strand manual F+R primer tuning with deterministic local optimizer, template hairpin avoidance, degenerate primers, sequencing walking, nested PCR, SNP/ARMS genotyping, BLAST+ homology masking, and isoform-specific RT-PCR.
- **Specialized Lab Modules:** Epigenetics (BSP/MSP), isothermal amplification (LAMP/RPA), RNA regulation (RBS/Kozak/IVT/siRNA), and 5 everyday wet-lab bench calculators.
- **Rich Sequence I/O:** SnapGene `.dna`, GenBank (including mRNA / ss-RNA handling), EMBL, GFF3 (circular & origin-spanning round-trip), FASTA, and FASTQ with byte-exact original retention and built-in plasmid feature auto-annotation.

### 3. Automated End-to-End Pipelines & Experiment Plans
1. **`gene-to-plasmid`**: Gene/protein + vector → codon optimization & synthesis check → Gibson / Golden Gate / restriction-ligation assembly → oligo order table & Q5/PCR/assembly master mixes → universal + primer-walking sequencing verification plan.
2. **`mutagenesis-to-verify`**: Site-directed mutagenesis design → Sanger `.ab1` (with secondary-peak detection) and/or whole-plasmid `.fastq`/`.fasta` circular-origin-aligned verification → archived `evidence_runs` & frozen report.
3. **`qpcr-assay-to-qc`**: Exon-junction / TaqMan / isoform qPCR design → `.xlsx` / `.rdml` (including raw `adp` fluorescence SDM Cq estimation) / JSON plate analysis (single/multi-reference geometric mean, melt-curve vs. theoretical Tm comparison, standard curve efficiency, and plate QC).
- **Experiment Plan Hub:** Compose multi-step plans (41 composable actions), persistent phased To-Do checklists linked directly to archived wet-lab runs, native macOS print/PDF, and 11 export formats (ZIP, HTML, Markdown, JSON, CSV, Opentrons).

### 4. Wet-Lab Evidence QC & Data Security
- **Direct Instrument Analysis:** Sanger AB1 four-channel traces & CRISPR ICE/TIDE deconvolution, whole-plasmid long-read verification (`minimap2 2.30`), qPCR ($\Delta\Delta C_q$, LinRegPCR via `rdmlpython`, melt curves), dPCR (RDML Poisson quantification with 95% CI), ELISA 4PL calibration, and direct gel-image (PNG/JPEG/TIFF) lane/band sizing.
- **Integrity & Privacy:** Immutable SHA-256 evidence archives, strict single-record FASTA/FASTQ guardrails, atomic write-preflight & streaming CLI exports, workspace-scoped online SQLite hot backups (safe rotation that preserves extra user files), and **`scrypt` + `AES-256-GCM` password-encrypted `.omlp`** project packages.

### 5. Bench-Scale Local Omics Workflows
- **Single-Machine Offline Triage:** Streaming FASTQ/gzip QC, short-read alignment (`minimap2 2.30` / `mappy`), spliced RNA-seq (chunked whole-reference index reuse, coordinate-sorted BAM/CSI via `pysam`, GTF exon counts, transcript EM quantification, sample merging, and batch-adjusted negative-binomial DE with confounding rejection), and single-cell UMI/10x MEX generation (barcode correction, droplet thresholding, marker-free ambient RNA estimation, and doublet scoring).
- **Scope Note:** These statistical modules are validated against controlled synthetic fixtures and designed for fast, offline bench-scale exploration; they have not yet been formally benchmarked on large public cohorts against `DESeq2`, `edgeR`, `Salmon`, `SoupX`, or `Scrublet`. Standard **BAM/CSI, count CSV, and 10x MEX** outputs export cleanly for publication-grade analysis in R/Bioconductor or Python ecosystems.

### 6. Interactive Local Latency (ISO C99 Kernels)
`services/api/openmollab/csrc/bio_kernels.c` compiles with `/usr/bin/clang -O3 -std=c99 -Wall -Wextra -Werror` into `libopenmollab_kernels.dylib` (ABI v1) with a **bit-exact Python/NumPy fallback** (`OPENMOLLAB_NATIVE_KERNELS=0`):

| Workload (Apple Silicon) | Native ISO C99 | Speedup vs. NumPy | Notes |
| :--- | ---: | ---: | :--- |
| Zuker DNA MFE (`130 bp`) | **1.41 ms** | 23.6× | Bit-exact vs. reference |
| Zuker DNA MFE (`200 bp`) | **3.71 ms** | 23.0× | Bit-exact (`ΔG = -15469.58`) |
| Streaming FASTQ QC (`50k × 150 bp`) | **21.71 ms** | 6.9× | Peak Python RAM `2.40 → 1.03 MiB` (**2.3× lower**) |
| Progressive UPGMA MSA (`6 × 720 bp`) | **25.33 ms** | 11.3× | >2,100× vs. original pure Python |
| Codon Optimization (`eGFP 239 aa`) | **97.37 ms** | 11.2× | Accelerated via MFE kernel |

---

## Installation

### Download macOS DMG (Recommended · Apple Silicon)

1. From [v0.5.3](https://github.com/007xf/OpenMolLab/releases/tag/v0.5.3), download [`OpenMolLab-0.5.3-arm64.dmg`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/OpenMolLab-0.5.3-arm64.dmg) and verify it against [`SHA256SUMS.txt`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/SHA256SUMS.txt). Earlier published builds are listed under [GitHub Releases](https://github.com/007xf/OpenMolLab/releases).
2. Open the `.dmg` and drag **`OpenMolLab.app`** into **`Applications`**.
3. **First-Open Gatekeeper Note (Zero-Cost Ad-Hoc Signed):** Because OpenMolLab is distributed with a free local ad-hoc signature (not signed with a paid Apple Developer ID or notarized by Apple), macOS may warn *"cannot be verified"* or *"is damaged"* on first launch. Clear the download quarantine flag once in Terminal:
   ```zsh
   xattr -cr "/Applications/OpenMolLab.app"
   ```
   *(Or right-click `OpenMolLab.app` → **Open**, or allow it under **System Settings → Privacy & Security → Open Anyway**.)*
4. Launch OpenMolLab and open **Settings (`⌘,`)** to check Python, Primer3, and optional local **NCBI BLAST+ 2.17+** paths (never auto-downloaded).

> **Requirements:** macOS 14.0+ on Apple Silicon (`arm64`). Optional external binaries (`NCBI BLAST+`, `MAFFT`) are user-installed and never bundled or downloaded automatically.

---

## Literature reader

Press **⌘6** to open **AI Paper Assistant**, then choose **Conjectures → Import bundled catalog**. You can also double-click an `.omlpapers` file in Finder. The shared bilingual catalog contains 266 conjectures and four findings. Of these, 269 entries link to data types and one is for reading only. Import your own PDF to search locally and check mapped figures against the official 53-page edition. Imported PDFs and reading notes stay on this Mac, in their project or the reader inbox. The source PDF is not redistributed.

Reading is offline by default. Preview and copy a reading prompt with your selected excerpts, then paste it into the AI of your choice if you wish. OpenMolLab does not send the prompt, PDF, or private notes to an AI. No Dot Bridge, AI account, or API key is required in the app. Explicitly requesting a source PDF download requires a connection.

See the [standalone example](<examples/01 Claude Conjectures/README.md>). Download [`Claude-Conjectures.omlpapers`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/Claude-Conjectures.omlpapers) separately for one-click import.

## AI Agent & MCP Integration

OpenMolLab exposes its local workspace to AI coding agents without any cloud relay:

- **MCP Server (stdio, JSON-RPC 2.0):** `tools/openmollab-mcp`
- **Local CLI:** `tools/openmollab-local` (78 `design-contract` commands)
- **Offline AI Packet Tool:** `tools/openmollab-ai`

Example MCP client configuration (Claude Code / Cursor / Codex):

```json
{
  "mcpServers": {
    "openmollab": {
      "command": "/path/to/OpenMolLab/tools/openmollab-mcp"
    }
  }
}
```

Quick CLI health check (using an isolated temporary workspace):

```zsh
qa=$(mktemp -d /tmp/openmollab-check.XXXXXX)
OPENMOLLAB_DATA_DIR="$qa" tools/openmollab-local doctor --json
rm -rf "$qa"
```

See [docs/AI-CLI.md](docs/AI-CLI.md) and [docs/AGENT-WORKFLOW.md](docs/AGENT-WORKFLOW.md) for full MCP & CLI documentation.

---

## Build from Source

Prerequisites: Apple Silicon macOS, Xcode Command Line Tools (full Xcode not required), Python 3.13, and [`uv`](https://docs.astral.sh/uv/).

```zsh
# 1. Build standalone ad-hoc signed .app (embeds Python 3.13, Minimap2 2.30 & C99 kernels)
apps/macos/build.sh "$PWD/OpenMolLab.app"
codesign --verify --strict "$PWD/OpenMolLab.app"

# 2. Package offline compressed DMG using built-in hdiutil (includes GPL-3.0 + MIT notices)
tools/build-dmg.sh "$PWD/OpenMolLab.app" "/tmp/OpenMolLab-0.5.3-arm64.dmg"
```

### Run Tests & Static Checks

Use an isolated temporary virtual environment outside `services/api/`:

```zsh
qa=$(mktemp -d /tmp/openmollab-venv.XXXXXX)
export UV_PROJECT_ENVIRONMENT="$qa/venv"
cd services/api

# Full environment (including optional GPL-2.0-or-later primer3-py)
uv sync --locked --python 3.13 --extra engines
# Or permissive-only core (without primer3-py):
# uv sync --locked --python 3.13

uv run --no-sync ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/build-bio-kernels.py ../../tools/openmollab-ai
uv run --no-sync mypy openmollab
uv run --no-sync pytest -q

unset UV_PROJECT_ENVIRONMENT
rm -rf "$qa"
```

---

## Architecture & Repository Layout

```text
OpenMolLab/
├── apps/macos/                 # Native macOS client (40 SwiftUI/AppKit source files, DesignTokens, build.sh)
├── services/api/
│   ├── openmollab/             # 107 acyclic layered Python modules (FastAPI, SQLite WAL, MCP, CLI)
│   │   ├── csrc/bio_kernels.c  # Zero-dependency ISO C99 compute kernels (ABI v1)
│   │   └── data/               # Reference matrices, presets, universal primers & fallback UI
│   ├── tests/                  # Backend test suite, including catalog cases
│   ├── openapi.json            # Frozen OpenAPI 3.1 contract (155 paths)
│   └── DEPENDENCIES.md         # Locked dependency & license audit
├── tools/                      # Launchers (openmollab-local/mcp/ai), build-dmg.sh, source archive builder
├── docs/                       # ADRs, architecture map, AI/CLI guides, releasing guide & GPL-3.0 text
├── examples/                   # Synthetic example datasets
└── THIRD_PARTY_NOTICES.md      # Full 54-entry license compatibility & upstream notices
```

For contributors, see [docs/architecture/ARCHITECTURE_MAP.md](docs/architecture/ARCHITECTURE_MAP.md), [AGENTS.md](AGENTS.md), and [docs/RELEASING.md](docs/RELEASING.md).

---

## Acknowledgments

OpenMolLab stands on the shoulders of the open-source bioinformatics, scientific Python, and macOS developer communities:

- **Bioinformatics Engines & Tools:**
  - [Primer3](https://github.com/primer3-org/primer3) & [`primer3-py`](https://github.com/libnano/primer3-py) — primer selection & nearest-neighbor thermodynamics (`GPL-2.0-or-later`, optional extra)
  - [Minimap2](https://github.com/lh3/minimap2) & `mappy` (Heng Li) — fast sequence and spliced RNA-seq alignment (`MIT`)
  - [`pysam`](https://github.com/pysam-developers/pysam) & [HTSlib](https://github.com/samtools/htslib) — BAM/CSI handling and coordinate sorting (`MIT`)
  - [Biopython](https://biopython.org/) — sequence I/O, annotations, and molecular biology utilities
  - [REBASE](http://rebase.neb.com/) — restriction enzyme recognition data
  - [`rdmlpython`](https://github.com/RDML-consortium/rdmlpython) & the RDML Consortium — RDML parsing and LinRegPCR amplification analysis (`MIT`)
  - [NCBI BLAST+](https://blast.ncbi.nlm.nih.gov/) & [MAFFT](https://mafft.cbrc.jp/alignment/software/) — optional user-installed local specificity search and alignment
- **Scientific Methods & Reference Data:**
  - SantaLucia, J., Jr. & Hicks, D. (2004). *Annual Review of Biophysics and Biomolecular Structure*, 33, 415–440 (nearest-neighbor DNA thermodynamics)
  - Zuker, M. & Stiegler, P. (1981). *Nucleic Acids Research*, 9(1), 133–148 (minimum free energy folding)
  - Pryor, J. M. et al. (2020). *PLOS ONE*, 15(9):e0238592 (256×256 T4 DNA ligase fidelity matrices, CC-BY-4.0)
  - Doench, J. G. et al. (2016). *Nature Biotechnology*, 34, 184–191 (CRISPR sgRNA scoring & CFD off-target model)
  - Ruijter, J. M. et al. (2009). *Nucleic Acids Research*, 37(6):e45 (LinRegPCR)
  - Ng, N. G. et al. (2022). *Nature Communications* (SADDLE multiplex PCR primer-dimer minimization)
- **Core Runtime & UI Ecosystem:** [FastAPI](https://fastapi.tiangolo.com/), [Starlette](https://www.starlette.io/), [Uvicorn](https://www.uvicorn.org/), [Pydantic](https://docs.pydantic.dev/), [NumPy](https://numpy.org/), [SciPy](https://scipy.org/), [Matplotlib](https://matplotlib.org/), [Pillow](https://python-pillow.org/), [cryptography](https://cryptography.io/), [SQLite](https://www.sqlite.org/), [Model Context Protocol (MCP)](https://modelcontextprotocol.io/), [`uv`](https://docs.astral.sh/uv/), and Apple SwiftUI / AppKit.
- **Development Note:** Created and maintained by **KBH** with the assistance of AI coding and code-review tools (including Claude, GPT/Codex/Dot, and Gemini). All runtime scientific calculations inside OpenMolLab are executed deterministically and offline on the user's machine.

Full per-package license texts and upstream notices are maintained in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`services/api/DEPENDENCIES.md`](services/api/DEPENDENCIES.md).

---

## License

- **OpenMolLab Source Code (`MIT`):** OpenMolLab's own source code in this repository is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
- **Optional Engine `primer3-py` (`GPL-2.0-or-later`):** `primer3-py` is strictly an optional extra (`[project.optional-dependencies.engines]` / `--extra engines`), isolated exclusively inside [`services/api/openmollab/thermo.py`](services/api/openmollab/thermo.py). Installing without `--extra engines` (`uv sync --locked --python 3.13`) uses only permissive dependencies; core features and >60 bp full-chain Zuker folding continue to work while Primer3-dependent features return a structured `503 PRIMER3_UNAVAILABLE` message.
- **Bundled macOS Distributions Containing `primer3-py` (`GPL-3.0-or-later`):** Standalone macOS `.app` / `.dmg` distributions that bundle `primer3-py` (`GPL-2.0-or-later`) alongside `Apache-2.0` runtime dependencies are distributed **as a whole under the GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. Every DMG produced by `tools/build-dmg.sh` includes the full GPL-3.0 text ([`docs/licenses/GPL-3.0.txt`](docs/licenses/GPL-3.0.txt)), `LICENSE-MIT-SOURCE.txt`, a bilingual `LICENSE-DISTRIBUTION-NOTICE.txt` with `primer3-py` source links (<https://github.com/libnano/primer3-py>), and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

## Research Use Only Disclaimer

OpenMolLab is intended strictly for **research use only (RUO)**—not for clinical, diagnostic, or therapeutic decision-making. Do not commit experimental originals, workspace databases, reports, session tokens, or built `.app`/`.dmg` artifacts to public repositories.
