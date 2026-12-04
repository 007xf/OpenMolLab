# OpenMolLab 依赖盘点、开源许可证审计与 `primer3-py` 工程边界

本文档面向 OpenMolLab **0.13.1** 开源分发与合规审计，数据直接核自 `services/api/uv.lock` 与本机已安装 wheel 元数据（CPython 3.13.5 / Apple Silicon macOS；SQLite 版本以 `openmollab doctor` 输出为准）。

> **已落地许可证结构（`0.13.1`）**：OpenMolLab **自身源码采用 MIT 许可证**（见根目录 [`LICENSE`](../../LICENSE)，`Copyright (c) 2026 Wenfeng Gao`）；`primer3-py==2.4.0`（`GPL-2.0-or-later`）严格作为**可选计算引擎**（`--extra engines`），全部调用收敛于 `thermo.py` 单文件；**包含 `primer3-py` 的独立 macOS `.app`/`.dmg` 二进制发行版整体按 `GNU GPL-3.0-or-later` 分发**（完整文本见 [`docs/licenses/GPL-3.0.txt`](../../docs/licenses/GPL-3.0.txt)，54 项依赖逐项兼容审查见根目录 [`THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md)）。

---

## 一、完整 Python 依赖与 SPDX 许可证清单（全量覆盖 `uv.lock` 全部 54 个包条目）

### 1.1 直接运行时依赖（`[project.dependencies]`，随 `.app` 打包，全部宽松许可）

| 包名 | 锁定版本 | 角色与架构边界 | SPDX 许可证表达式（实测 wheel 元数据） |
|---|---:|---|---|
| `biopython` | `1.88` | 序列格式解析、REBASE 限制酶、ProtParam、`PairwiseAligner` | `LicenseRef-Biopython-License-Agreement`（与 `BSD-3-Clause` 双许可，宽松） |
| `cryptography` | `46.0.7` | `package_crypto.py` 可选 `.omlp` 项目包加解密（`scrypt` + `AES-256-GCM`） | `Apache-2.0 OR BSD-3-Clause` |
| `fastapi` | `0.165.0` | 仅本机回环 HTTP API（`127.0.0.1`）与 OpenAPI 3.1 | `MIT` |
| `filelock` | `3.32.7` | 单实例工作区锁（`.instance.lock` / `.launcher.lock`） | `MIT` |
| `pydantic` | `2.14.4` | 严格模型与边界校验（`StrictModel`） | `MIT` |
| `pysam` | `0.24.1` | RNA-seq BAM 写出、坐标排序与读取 | `MIT`，保留 wheel 许可证 |
| `python-multipart` | `0.0.34` | 本地文件上传表单解析（AB1 / XLSX / RDML / `.omlp`） | `Apache-2.0` |
| `uvicorn` | `0.54.0` | 本地 ASGI 服务器 | `BSD-3-Clause` |

### 1.2 传递运行时依赖（随 `.app` 打包，全部宽松许可）

| 包名 | 锁定版本 | 引入来源 | SPDX 许可证表达式 |
|---|---:|---|---|
| `annotated-doc` | `0.0.7` | `fastapi` | `MIT` |
| `annotated-types` | `0.8.0` | `pydantic` | `MIT` |
| `anyio` | `4.16.0` | `starlette` | `MIT` |
| `cffi` | `2.1.1` | `cryptography` | `MIT-0` |
| `click` | `8.5.1` | `uvicorn` | `BSD-3-Clause` |
| `h11` | `0.16.0` | `uvicorn` | `MIT` |
| `idna` | `3.20` | `anyio` | `BSD-3-Clause` |
| `numpy` | `2.4.6`（Python 3.11）<br>`2.5.5`（Python ≥3.12） | `biopython` / 数值计算（NNLS、SG 平滑、Zuker DP、PCHIP） | `BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0` |
| `opentelemetry-api` | `1.45.2` | `fastapi` / `starlette`（仅本地接口，零外网遥测） | `Apache-2.0` |
| `pycparser` | `3.12` | `cffi` | `BSD-3-Clause` |
| `pydantic-core` | `2.50.5` | `pydantic` | `MIT` |
| `starlette` | `1.10.0` | `fastapi` | `BSD-3-Clause` |
| `typing-extensions` | `4.16.0` | `fastapi` / `pydantic` | `PSF-2.0` |
| `typing-inspection` | `0.4.5` | `pydantic` | `MIT` |

### 1.3 可选计算引擎依赖（`[project.optional-dependencies.engines]`，独立 `.app` 默认包含）

| 包名 | 锁定版本 | 角色与架构边界 | SPDX 许可证表达式 | 合规提醒 |
|---|---:|---|---|---|
| `primer3-py` | `2.4.0` | 进程内 libprimer3 C 绑定与内嵌 `primer3_core` 2.6.1 / `ntthal` / `oligotm` 可执行程序及热力学参数表 | **`GPL-2.0-or-later`** | **整个运行时闭包中唯一的强著佐权（Copyleft）组件**；详见第二节 |

### 1.4 仅开发与测试依赖（`[dependency-groups.dev]`，`apps/macos/build.sh` 使用 `--no-dev`，**绝不打入 `.app`**）

| 包名 | 锁定版本 | 用途 | SPDX 许可证表达式 |
|---|---:|---|---|
| `certifi` | `2026.11.20` | `httpx` 传递依赖（测试用） | `MPL-2.0` |
| `colorama` | `0.4.6` | Windows 终端标记依赖（macOS 不安装） | `BSD-3-Clause` |
| `httpcore` | `1.0.9` | `httpx` 传递依赖 | `BSD-3-Clause` |
| `httpx` | `0.28.1` | FastAPI `TestClient` 测试 | `BSD-3-Clause` |
| `iniconfig` | `2.3.1` | `pytest` 传递依赖 | `MIT` |
| `librt` | `0.17.0` | `mypy` 传递依赖 | `MIT` |
| `mypy` | `1.20.2` | 静态类型检查 | `MIT` |
| `mypy-extensions` | `1.2.0` | `mypy` 传递依赖 | `MIT` |
| `packaging` | `26.4` | `pytest` / Matplotlib 传递依赖 | `Apache-2.0 OR BSD-2-Clause` |
| `pathspec` | `1.1.1` | `mypy` 传递依赖 | `MPL-2.0` |
| `pluggy` | `1.7.0` | `pytest` 传递依赖 | `MIT` |
| `pygments` | `2.21.0` | `pytest` 传递依赖 | `BSD-2-Clause` |
| `pytest` | `9.2.0` | 自动化测试与架构契约守卫 | `MIT` |
| `ruff` | `0.17.6` | 零容忍代码规范检查 | `MIT` |

> 注：`uv.lock` 包含本项目自身 `openmollab==0.13.1`；构建工具 `setuptools==80.9.0`（`MIT`）仅用于打包阶段。

---

## 二、`primer3-py`（`GPL-2.0-or-later`）开源许可证影响与解耦工程评估

### 2.1 已采纳的许可证结构与 54 项依赖兼容性结论

当前 `OpenMolLab` 的核心运行时全部为宽松许可，**唯一**触发强著佐权条款的依赖是可选引擎 `primer3-py==2.4.0`（`GPL-2.0-or-later`，其底层为 Primer3 / libprimer3 C 扩展，在 Python 进程内通过 Cython/C-API 直接链接加载）。经逐项核对 `uv.lock` 全部 54 个条目：

- **与「MIT 源码 + GPL-3.0-or-later 完整发行版」不兼容的包数量**：**0 / 54**；
- **关键合规边界（为何打包发行版必须为 `GPL-3.0-or-later` 而非 `GPL-2.0-only`）**：运行时依赖 `python-multipart==0.0.34` 与 `opentelemetry-api==1.45.2` 为 `Apache-2.0` 协议。按 FSF 许可证兼容性矩阵，`Apache-2.0` 与 `GPL-2.0-only` **不兼容**，但与 **`GPL-3.0-or-later` 完全兼容**；`primer3-py` 采用 `GPL-2.0-or-later` 允许升级至 GPLv3，因此包含 `primer3-py` 的组合发行版统一按 **`GPL-3.0-or-later`** 分发；
- 仅开发/测试依赖中的 `certifi==2026.11.20` 与 `pathspec==1.1.1` 为 `MPL-2.0`，不仅通过 `apps/macos/build.sh` 的 `--no-dev` 严格排除在 `.app`/`.dmg` 之外，且标准 `MPL-2.0` 本身亦兼容 `GPL-3.0-or-later`。

| 分发形态 | 适用许可证 | `primer3-py` 状态 | 合规交付物 |
|---|---|---|---|
| **OpenMolLab 源码仓库 / 核心安装（不装 `--extra engines`）** | **`MIT`**（[`LICENSE`](../../LICENSE)） | 不安装（仅纯宽松依赖；缺失时返回 `503 PRIMER3_UNAVAILABLE` 友好提示） | 根目录 `LICENSE` + `THIRD_PARTY_NOTICES.md` |
| **含 `primer3-py` 的独立 macOS `.app` / `.dmg` 发行版** | **`GPL-3.0-or-later`**（整体组合作品） | 通过 `--extra engines` 打包内置 | `tools/build-dmg.sh` 自动打入 `LICENSE-GPL-3.0.txt`、`LICENSE-MIT-SOURCE.txt`、`THIRD_PARTY_NOTICES.md` 与中英双语 `LICENSE-DISTRIBUTION-NOTICE.txt`（附 `primer3-py` 与 OpenMolLab 源码获取地址） |
| **（可选远期）纯宽松独立 `.app` 发行版** | `MIT` | 不在二进制内链接 `primer3-py`，按 2.3 节改用外部子进程 `ntthal`/`oligotm` | 仅在未来确有纯 MIT 二进制分发需求时按 2.3 节实施 |

### 2.2 架构单一边界确认（ADR-0008 机检守卫）

OpenMolLab 已通过 `services/api/tests/test_architecture.py::test_primer3_encapsulated_in_thermo`（CI 强制执行）确认：

- **100% 进程内 `primer3` 导入与调用均收敛于单一文件 `services/api/openmollab/thermo.py`**（共 6 个封装入口：`primer3_py_identity`、`safe_calc_tm`、`safe_calc_hairpin`、`safe_calc_homodimer`、`safe_calc_heterodimer`、`safe_calc_end_stability`）；
- `engines.py`、`cloning.py`、`multiplex.py`、`primer_workflows.py`、`isoform_pcr.py`、`epigenetics.py`、`isothermal.py`、`rna_regulation.py`、`wetlab.py`、`pipelines.py` 等所有上层模块**零直接导入 `primer3`**；
- **超过 60 bp 的长寡核苷酸全链 MFE 折叠**（`fold_long_dna_mfe`）采用内置纯 Python/NumPy SantaLucia 2004 Zuker DP 实现，不依赖 `primer3-py` 进程内 C 扩展；
- `engines.py` 的核心引物设计（`primer3_core`）本身已经采用标准 stdin/stdout 子进程模式（`processes.execute`），且 `_binaries()` 已自动探测同目录下的 `primer3_core`、`ntthal`、`oligotm` 三个二进制文件与 `primer3_config/` 热力学参数目录。

### 2.3 未来切换纯子进程 `ntthal` / `oligotm` 解耦的工程评估

若项目所有者最终选择 **方案 B（MIT / Apache-2.0 宽松许可核心）**，仅需在 `thermo.py` 内部新增 `SubprocessThermoBackend` 即可完成 100% 进程内解耦，上层全部 60+ 模块与 HTTP/CLI/MCP 契约无需改动：

1. **接口映射关系（1:1 覆盖）**：
   - `safe_calc_tm` → 调用 `oligotm -mv <mv> -dv <dv> -n <dntp> -d <dna> -tp 1 -sc 1 <seq>`（输出单行浮点 Tm）；
   - `safe_calc_hairpin` → 调用 `ntthal -a HAIRPIN -path <primer3_config> -mv <mv> -dv <dv> -n <dntp> -d <dna> -t <temp_c> -s1 <seq>`；
   - `safe_calc_homodimer` / `safe_calc_heterodimer` → 调用 `ntthal -a ANY ... -s1 <seq1> -s2 <seq2>`；
   - `safe_calc_end_stability` → 调用 `ntthal -a END1 ... -s1 <seq1> -s2 <seq2>`；
   - `primer3_py_identity()` → 回退为 `ntthal --version` / `oligotm --version` 与二进制 SHA-256 指纹。
2. **性能与延迟影响评估**：
   - 单次 `primer3-py` 进程内调用约 `0.03–0.08 ms`，而单次 macOS `posix_spawn` 调用 `ntthal` 约 `3–8 ms`（相差约 100 倍）；
   - 普通单对引物分析（`/tools/thermo`、`/tools/pcr`）仅调用 4–6 次，总耗时 `< 50 ms`，用户体验无明显感知；
   - 高频批量模块（`multiplex.py` SADDLE 模拟退火、`primer_workflows.py` 简并/步行引物扫描、`isothermal.py` LAMP 6 区段筛选）单次请求可触发数百至上千次热力学评分，直接逐次 `spawn` 会将耗时从 `< 0.3 s` 拉长至 `3–12 s`。
3. **推荐工程解耦缓解策略**：
   - **批量 stdin 模式**：对 `ntthal` / `oligotm` 优先采用单进程或按需缓存（`functools.lru_cache` 键为 `(op, seq1, seq2, cond_tuple)`）消除重复引物评估；
   - **粗筛 + 精算两级漏斗**：在 SADDLE / LAMP / 步行引物内部循环先用纯 Python/NumPy SantaLucia 2004 最近邻（NN）解析 Tm（`thermo.py` 已有完整盐校正与 NN 参数）与 3′ 端互补度快速初筛，仅对 Top-K 候选调用 `ntthal` 精算二聚体/发夹 ΔG；
   - **预计工作量**：约 1–2 天（仅改 `thermo.py` 与补充双后端数值一致回归测试，误差控制在 `±0.05 °C` / `±0.05 kcal/mol` 内）。

---

## 三、外部可选本地二进制与内置离线科研数据表

### 3.1 外部可选本地二进制（**不打包进 wheel 或 `.app`**，零自动联网下载）

- **NCBI BLAST+ 2.17.0+**（美国公共领域作品 / NCBI Public Domain）：用于本地特异性核验、自定义参考库索引与设计前同源区屏蔽。应用支持自动探测 `~/.local/share/openmollab-tools/blast-2.17.0/bin`、系统 `PATH`、环境变量 `OPENMOLLAB_BLAST_BIN_DIR` 以及 macOS 客户端「环境自检与设置」面板中用户手动选择并持久化的本地目录。运行期间强制注入 `BLAST_USAGE_REPORT=false`。
- **MAFFT / MUSCLE v5 / ONNX Runtime / ViennaRNA**：全部为可选外部增强，仅做本地自动探测，绝不随包分发、绝不联网下载；缺失时确定性回退至内置纯 Python/NumPy 实现（UPGMA 渐进迭代 MSA、Rule Set 2/3 评分、Zuker 长链折叠）。

### 3.2 内置离线科研数据表（`services/api/openmollab/data/`）

- `golden_gate_matrices.json`：Pryor et al. (2020, *PLOS ONE* 15(9):e0238592, **CC-BY-4.0**) 实测 T4 DNA 连接酶 256×256 粘性末端连接频率矩阵（BsaI-HFv2、BsmBI-v2、Esp3I、BbsI-HF）。
- `crispr_scoring.json`：Doench et al. (2016, *Nature Biotechnology* 34:184–191) CFD 错配/PAM 惩罚矩阵与 30-mer 位置特征权重表。
- `templates.json`：公开审阅转录本参考面板（每条记录均保留 `accession.version`、来源 URL 与使用条件；小面板不构成全基因组特异性验证）。
- `plasmid_features.json`、`universal_primers.json`、`preset_vectors.json`：开源常用基础质粒元件、实验室通用测序引物及经典载体参考图谱。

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

`mappy` is pinned to `2.30` for local short-read alignment. The Apple Silicon build uses its published source package and bundles the resulting native Python extension with its upstream MIT license. The extension links macOS system libraries and uses no external service at runtime.

| Package | Version | Role | License |
|---|---:|---|---|
| `mappy` | `2.30` | Minimap2 Python binding for short-read alignment | `MIT` ([source and license](https://github.com/lh3/minimap2/tree/v2.30)) |
