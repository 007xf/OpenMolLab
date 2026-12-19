# Third-Party Notices & License Compatibility Audit (`OpenMolLab 0.6.0`)

## Reading catalog / 论文导读目录

The Claude Conjectures example provides a bilingual reading index and source references. The original paper is available separately from Anthropic. This notice does not extend OpenMolLab’s source license to the paper or to any user-imported material.

Claude Conjectures 示例仅提供双语阅读索引与来源引用，不分发论文全文。OpenMolLab 的源码许可不适用于论文原文或用户自行导入的资料。

## 1. Licensing Architecture Summary / 许可证结构说明

- **OpenMolLab Source Code (MIT License)**: OpenMolLab's own source code in this repository is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
- **Optional Engine `primer3-py` (`GPL-2.0-or-later`)**: `primer3-py` is declared strictly as an **optional dependency** (`[project.optional-dependencies.engines]` / `--extra engines`). All Python imports and C-binding calls to `primer3` are isolated in a single module, [`services/api/openmollab/thermo.py`](services/api/openmollab/thermo.py) (enforced in CI by `services/api/tests/test_architecture.py::test_primer3_encapsulated_in_thermo`). Running `uv sync --locked --python 3.13` (without `--extra engines`) installs **only permissive dependencies**; non-Primer3 core functionality and >60 bp full-chain Zuker MFE folding continue to work, while Primer3-dependent features return a structured `503 PRIMER3_UNAVAILABLE` guidance message.
- **Bundled macOS Distributions Containing `primer3-py` (`GPL-3.0-or-later`)**: Standalone macOS `.app` / `.dmg` distributions built with `--extra engines` bundle `primer3-py` (`GPL-2.0-or-later`) together with `Apache-2.0` runtime dependencies (`python-multipart`, `opentelemetry-api`). Because `Apache-2.0` is compatible with **GPLv3** (and not GPLv2-only) and `primer3-py` is `GPL-2.0-or-later`, any combined binary/DMG distribution that includes `primer3-py` is distributed as a whole under **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. Full GPL-3.0 license text is stored at [`docs/licenses/GPL-3.0.txt`](docs/licenses/GPL-3.0.txt) and automatically bundled into every DMG by [`tools/build-dmg.sh`](tools/build-dmg.sh).

---

## 2. Optional GPL Engine Boundary: `primer3-py`

| Field | Detail |
|---|---|
| Package & Locked Version | `primer3-py` `2.4.0` (`[project.optional-dependencies.engines]`) |
| License | **`GPL-2.0-or-later`** (GNU General Public License v2 or any later version; includes libprimer3 / `primer3_core` 2.6.1 / `ntthal` / `oligotm` & thermodynamic parameter tables) |
| Upstream Source Code | GitHub: https://github.com/libnano/primer3-py<br>PyPI: https://pypi.org/project/primer3-py/2.4.0/<br>Underlying Primer3: https://github.com/primer3-org/primer3 |
| Confinement Boundary | **100% isolated inside `services/api/openmollab/thermo.py`** (6 guarded entrypoints: `primer3_py_identity`, `safe_calc_tm`, `safe_calc_hairpin`, `safe_calc_homodimer`, `safe_calc_heterodimer`, `safe_calc_end_stability`); `engines.py` invokes `primer3_core` via bounded subprocess (`processes.execute`) when installed or configured via `OPENMOLLAB_PRIMER3_BIN_DIR`. |
| Behavior When Omitted | Core app, projects, sequence I/O, ORFs, restriction digest, Sanger/whole-plasmid/qPCR/melt/gel QC, wet-lab bench calculators, MSA, backups, encrypted `.omlp`, and >60 bp full-chain Zuker MFE folding work normally. Primer3-dependent endpoints/CLI/MCP return friendly `PRIMER3_UNAVAILABLE` (`503`) errors with install instructions. |

---

## 3. Complete `uv.lock` Dependency & Compatibility Audit (All 54 Entries)

Every entry in [`services/api/uv.lock`](services/api/uv.lock) (54 lock entries, including Python-version alternatives for several numerical dependencies) was verified directly against locked wheel metadata (`CPython 3.13.5 / Apple Silicon macOS`) and evaluated against **both** (a) **MIT source code** and (b) **GPL-3.0-or-later combined binary/DMG distribution**.

### Compatibility Audit Verdict

- **Incompatible packages with MIT source + GPL-3.0-or-later combined distribution**: **0 / 54 (None)**.
- **Critical compatibility boundary flagged during audit**:
  1. **`Apache-2.0` runtime packages (`python-multipart==0.0.34`, `opentelemetry-api==1.45.2`) + `primer3-py==2.4.0` (`GPL-2.0-or-later`)**: Per the FSF license compatibility matrix, `Apache-2.0` is **incompatible with `GPL-2.0-only`**, and **compatible with `GPL-3.0-or-later`**. Therefore, bundled distributions containing `primer3-py` **MUST** be distributed under **`GPL-3.0-or-later`** (never `GPL-2.0-only`). (`cryptography==46.0.7` is dual-licensed `Apache-2.0 OR BSD-3-Clause`, compatible with both.)
  2. **`biopython==1.88` (`LicenseRef-Biopython-License-Agreement`)**: Verified directly from `biopython-1.88.dist-info/licenses/LICENSE.rst` — the Biopython License Agreement is a permissive BSD/HPND-style notice-retention license (with selected files dual-licensed `BSD-3-Clause`), compatible with both MIT source and `GPL-3.0-or-later` distribution provided copyright and permission notices are preserved (included in Section 5 below).
  3. **`MPL-2.0` dev-only packages (`certifi==2026.11.20`, `pathspec==1.1.1`)**: Both belong strictly to `[dependency-groups.dev]` and are **never** bundled into `.app` / `.dmg` (`apps/macos/build.sh` runs `uv sync --no-dev`). Additionally, standard `MPL-2.0` is compatible with `GPL-3.0-or-later`.

### 3.1 Direct Runtime Dependencies (`[project.dependencies]`, bundled into `.app`)

| # | Package | Version | Verified License (SPDX / Wheel Metadata) | MIT Source Compat | GPL-3.0+ DMG Compat | Upstream Source |
|---:|---|---:|---|---|---|---|
| 1 | `biopython` | `1.88` | `LicenseRef-Biopython-License-Agreement` (permissive; select files dual `BSD-3-Clause`) | Compatible | Compatible | https://biopython.org/ |
| 2 | `cryptography` | `46.0.7` | `Apache-2.0 OR BSD-3-Clause` | Compatible | Compatible | https://github.com/pyca/cryptography |
| 3 | `fastapi` | `0.165.0` | `MIT` | Compatible | Compatible | https://github.com/fastapi/fastapi |
| 4 | `filelock` | `3.32.7` | `MIT` | Compatible | Compatible | https://github.com/tox-dev/py-filelock |
| 5 | `pydantic` | `2.14.4` | `MIT` | Compatible | Compatible | https://github.com/pydantic/pydantic |
| 6 | `python-multipart` | `0.0.34` | `Apache-2.0` | Compatible | Compatible (`GPL-3.0+` required; not GPLv2-only) | https://github.com/Kludex/python-multipart |
| 7 | `uvicorn` | `0.54.0` | `BSD-3-Clause` | Compatible | Compatible | https://github.com/encode/uvicorn |

### 3.2 Transitive Runtime Dependencies (bundled into `.app`)

| # | Package | Version | Verified License (SPDX / Wheel Metadata) | MIT Source Compat | GPL-3.0+ DMG Compat | Upstream Source |
|---:|---|---:|---|---|---|---|
| 8 | `annotated-doc` | `0.0.7` | `MIT` | Compatible | Compatible | https://github.com/fastapi/annotated-doc |
| 9 | `annotated-types` | `0.8.0` | `MIT` | Compatible | Compatible | https://github.com/annotated-types/annotated-types |
| 10 | `anyio` | `4.16.0` | `MIT` | Compatible | Compatible | https://github.com/agronholm/anyio |
| 11 | `cffi` | `2.1.1` | `MIT-0` | Compatible | Compatible | https://github.com/python-cffi/cffi |
| 12 | `click` | `8.5.1` | `BSD-3-Clause` | Compatible | Compatible | https://github.com/pallets/click |
| 13 | `h11` | `0.16.0` | `MIT` | Compatible | Compatible | https://github.com/python-hyper/h11 |
| 14 | `idna` | `3.20` | `BSD-3-Clause` | Compatible | Compatible | https://github.com/kjd/idna |
| 15 | `numpy` | `2.4.6` *(Python 3.11 marker)* | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Compatible | Compatible (not installed on Python 3.13) | https://numpy.org/ |
| 16 | `numpy` | `2.5.5` *(Python ≥3.12)* | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` | Compatible | Compatible | https://numpy.org/ |
| 17 | `opentelemetry-api` | `1.45.2` | `Apache-2.0` | Compatible | Compatible (`GPL-3.0+` required; not GPLv2-only) | https://github.com/open-telemetry/opentelemetry-python |
| 18 | `pycparser` | `3.12` | `BSD-3-Clause` | Compatible | Compatible | https://github.com/eliben/pycparser |
| 19 | `pydantic-core` | `2.50.5` | `MIT` | Compatible | Compatible | https://github.com/pydantic/pydantic-core |
| 20 | `starlette` | `1.10.0` | `BSD-3-Clause` | Compatible | Compatible | https://github.com/encode/starlette |
| 21 | `typing-extensions` | `4.16.0` | `PSF-2.0` | Compatible | Compatible (FSF GPL-compatible) | https://github.com/python/typing_extensions |
| 22 | `typing-inspection` | `0.4.5` | `MIT` | Compatible | Compatible | https://github.com/pydantic/typing-inspection |

### 3.3 Optional Calculation Engine Dependency (`[project.optional-dependencies.engines]`)

| # | Package | Version | Verified License (SPDX / Wheel Metadata) | MIT Source Compat | GPL-3.0+ DMG Compat | Upstream Source |
|---:|---|---:|---|---|---|---|
| 23 | `primer3-py` | `2.4.0` | **`GPL-2.0-or-later`** | Optional extra only (isolated in `thermo.py`; not required for MIT core) | **Compatible — triggers `GPL-3.0-or-later` on combined DMG** | https://github.com/libnano/primer3-py |

### 3.4 Development & Test-Only Dependencies (`[dependency-groups.dev]`, NOT bundled into `.app` / `.dmg`)

| # | Package | Version | Verified License (SPDX / Wheel Metadata) | MIT Source Compat | GPL-3.0+ DMG Compat | Upstream Source |
|---:|---|---:|---|---|---|---|
| 24 | `certifi` | `2026.11.20` | `MPL-2.0` | Compatible (dev-only) | Not bundled (also GPL-3.0+ compatible) | https://github.com/certifi/python-certifi |
| 25 | `colorama` | `0.4.6` *(Windows marker only)* | `BSD-3-Clause` | Compatible (dev-only) | Not bundled (Windows-only marker) | https://github.com/tartley/colorama |
| 26 | `httpcore` | `1.0.9` | `BSD-3-Clause` | Compatible (dev-only) | Not bundled | https://github.com/encode/httpcore |
| 27 | `httpx` | `0.28.1` | `BSD-3-Clause` | Compatible (dev-only) | Not bundled | https://github.com/encode/httpx |
| 28 | `iniconfig` | `2.3.1` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/pytest-dev/iniconfig |
| 29 | `librt` | `0.17.0` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/mypyc/librt |
| 30 | `mypy` | `1.20.2` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/python/mypy |
| 31 | `mypy-extensions` | `1.2.0` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/python/mypy_extensions |
| 32 | `packaging` | `26.4` | `Apache-2.0 OR BSD-2-Clause` | Compatible (runtime and dev) | Bundled through Matplotlib | https://github.com/pypa/packaging |
| 33 | `pathspec` | `1.1.1` | `MPL-2.0` | Compatible (dev-only) | Not bundled (also GPL-3.0+ compatible) | https://github.com/cpburnz/python-path-specification |
| 34 | `pluggy` | `1.7.0` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/pytest-dev/pluggy |
| 35 | `pygments` | `2.21.0` | `BSD-2-Clause` | Compatible (dev-only) | Not bundled | https://github.com/pygments/pygments |
| 36 | `pytest` | `9.2.0` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/pytest-dev/pytest |
| 37 | `ruff` | `0.17.6` | `MIT` | Compatible (dev-only) | Not bundled | https://github.com/astral-sh/ruff |

### 3.5 First-Party Project Entry in `uv.lock`

| # | Package | Version | License | Notes |
|---:|---|---:|---|---|
| 38 | `openmollab` | `0.6.0` | `MIT` (source) / `GPL-3.0-or-later` (bundled DMG with `primer3-py`) | Build backend `setuptools` (`MIT`) is used at build time only. |

---

## 4. External Optional Binaries (Not Bundled) & Embedded Scientific Reference Data

- **NCBI BLAST+ 2.17.0+** (U.S. Government Work / Public Domain): User-installed separately, never bundled in `.app` or `.dmg`, never auto-downloaded (`BLAST_USAGE_REPORT=false` always enforced).
- **MAFFT / MUSCLE v5 / ONNX Runtime / ViennaRNA**: Optional local external enhancements discovered only if already installed by the user; never bundled or auto-downloaded.
- **`services/api/openmollab/data/golden_gate_matrices.json`**: Derived from Pryor et al. (2020), *PLOS ONE* 15(9):e0238592 (**CC-BY-4.0**).
- **`services/api/openmollab/data/crispr_scoring.json`**: Derived from Doench et al. (2016), *Nature Biotechnology* 34:184–191.

---

## 5. Preserved Upstream Notice: Biopython License Agreement

Per the `Biopython License Agreement` (`biopython==1.88`), the following permission notice is preserved in supporting documentation:

> Permission to use, copy, modify, and distribute this software and its documentation with or without modifications and for any purpose and without fee is hereby granted, provided that any copyright notices appear in all copies and that both those copyright notices and this permission notice appear in supporting documentation, and that the names of the contributors or copyright holders not be used in advertising or publicity pertaining to distribution of the software without specific prior permission.
>
> THE CONTRIBUTORS AND COPYRIGHT HOLDERS OF THIS SOFTWARE DISCLAIM ALL WARRANTIES WITH REGARD TO THIS SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS, IN NO EVENT SHALL THE CONTRIBUTORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY SPECIAL, INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

### LinRegPCR and ELISA runtime additions

The selected wheels and their license files travel together in the bundled Python runtime. The lock contains alternatives by Python version.

| Package | Locked versions | Role | Wheel license |
|---|---|---|---|
| `rdmlpython` | `1.7.2` | LinRegPCR amplification analysis | MIT |
| `scipy` | `1.17.1` / `1.18.1` | RDML fitting and ELISA calibration | BSD-3-Clause; see the wheel notices for bundled components |
| `contourpy` | `1.3.3` / `1.4.0` | Matplotlib | BSD-3-Clause |
| `cycler` | `0.12.1` | Matplotlib | BSD-3-Clause |
| `fonttools` | `4.69.1` | Matplotlib | MIT |
| `kiwisolver` | `1.5.1` | Matplotlib | BSD-3-Clause |
| `lxml` | `6.2.1` | RDML parsing in rdmlpython | BSD-3-Clause; the wheel also includes XML library notices |
| `matplotlib` | `3.11.2` | rdmlpython import dependency | Matplotlib license (PSF-style); wheel includes font and third-party notices |
| `pillow` | `13.0.0` | Direct gel-image decoder and Matplotlib | MIT-CMU; see wheel notices |
| `pyparsing` | `3.3.3` | Matplotlib | MIT |
| `python-dateutil` | `4.0.0` | Matplotlib | BSD-3-Clause or Apache-2.0 per wheel notices |
| `tzdata` | `2026.6` | python-dateutil | Apache-2.0; wheel includes IANA data notices |
| `packaging` | `26.4` | Matplotlib and dev tooling | Apache-2.0 OR BSD-2-Clause |


### Minimap2 Alignment Engine

`mappy` is pinned to `2.30` for local short-read alignment. The Apple Silicon build uses its locked source archive to bundle the Python extension and the native Minimap2 command for whole-reference RNA-seq. The executable and the upstream Minimap2 and SSE-to-NEON notices are in `Contents/Resources/Tools`. Alignment uses the local runtime.

| Package | Version | Role | License |
|---|---:|---|---|
| `mappy` | `2.30` | Minimap2 Python binding for short-read alignment | `MIT` ([source and license](https://github.com/lh3/minimap2/tree/v2.30)) |
| `pysam` | `0.24.1` | BAM encoding and coordinate sorting for local RNA-seq | `MIT`; preserves the bundled wheel notices ([upstream license](https://github.com/pysam-developers/pysam/blob/master/COPYING)) |

### ToolUniverse interoperability

OpenMolLab includes independently written metadata readers and an optional Python adapter for [ToolUniverse](https://github.com/mims-harvard/ToolUniverse). The [offline sample](examples/02%20ToolUniverse/README.md) records four public interface names and field types from the [compact-mode definitions](https://github.com/mims-harvard/ToolUniverse/blob/285ae4debd6d1a51f575049aaea95685684dd731/src/tooluniverse/data/compact_mode_tools.json) (Apache-2.0). ToolUniverse itself is a separate installation. The bibliography example uses public metadata from Crossref and Europe PMC for [Gao et al., Nature Methods](https://doi.org/10.1038/s41592-026-03412-3).
