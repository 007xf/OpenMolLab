# OpenMolLab 依赖盘点、开源许可证审计与 `primer3-py` 工程边界

本文档面向 OpenMolLab **0.13.1** 开源分发与合规审计，数据直接核自 `services/api/uv.lock` 与本机已安装 wheel 元数据（CPython 3.13.5 / Apple Silicon macOS；SQLite 版本以 `openmollab doctor` 输出为准）。

> **项目许可证现状声明**：截至 `0.13.1`，项目所有者尚未最终选定并提交根级 `LICENSE` 文件。下表提供完整的直接与传递依赖 SPDX 清单及强著佐权（`GPL-2.0-or-later`）边界评估，供项目所有者在公开仓库前做出合规决策。

---

## 一、完整 Python 依赖与 SPDX 许可证清单（全量覆盖 `uv.lock` 全部 38 个包条目）

### 1.1 直接运行时依赖（`[project.dependencies]`，随 `.app` 打包，全部宽松许可）

| 包名 | 锁定版本 | 角色与架构边界 | SPDX 许可证表达式（实测 wheel 元数据） |
|---|---:|---|---|
| `biopython` | `1.88` | 序列格式解析、REBASE 限制酶、ProtParam、`PairwiseAligner` | `LicenseRef-Biopython-License-Agreement`（与 `BSD-3-Clause` 双许可，宽松） |
| `cryptography` | `46.0.7` | `package_crypto.py` 可选 `.omlp` 项目包加解密（`scrypt` + `AES-256-GCM`） | `Apache-2.0 OR BSD-3-Clause` |
| `fastapi` | `0.165.0` | 仅本机回环 HTTP API（`127.0.0.1`）与 OpenAPI 3.1 | `MIT` |
| `filelock` | `3.32.7` | 单实例工作区锁（`.instance.lock` / `.launcher.lock`） | `MIT` |
| `pydantic` | `2.14.4` | 严格模型与边界校验（`StrictModel`） | `MIT` |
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
| `packaging` | `26.4` | `pytest` 传递依赖 | `Apache-2.0 OR BSD-2-Clause` |
| `pathspec` | `1.1.1` | `mypy` 传递依赖 | `MPL-2.0` |
| `pluggy` | `1.7.0` | `pytest` 传递依赖 | `MIT` |
| `pygments` | `2.21.0` | `pytest` 传递依赖 | `BSD-2-Clause` |
| `pytest` | `9.2.0` | 自动化测试与架构契约守卫 | `MIT` |
| `ruff` | `0.17.6` | 零容忍代码规范检查 | `MIT` |

> 注：`uv.lock` 第 38 个条目为本项目自身 `openmollab==0.12.0`；构建工具 `setuptools==80.9.0`（`MIT`）仅用于打包阶段。

---

## 二、`primer3-py`（`GPL-2.0-or-later`）开源许可证影响与解耦工程评估

### 2.1 对 OpenMolLab 开源协议选择的影响

当前 `OpenMolLab` 的核心运行时（21 个直接+传递包）全部为宽松许可，**唯一**触发强著佐权条款的依赖是 `primer3-py==2.4.0`（`GPL-2.0-or-later`，其底层为 Primer3 / libprimer3 C 扩展，在 Python 进程内通过 Cython/C-API 直接链接加载）。这为主项目许可证选择划出两条清晰边界：

| 方案 | 主项目可选协议 | 对 `primer3-py` 的分发方式 | 适用场景与法律后果 |
|---|---|---|---|
| **方案 A：Copyleft 开源（最简单、零改造）** | `GPL-2.0-or-later` 或 `GPL-3.0-or-later` | 直接保留 `--extra engines` 并将 `primer3-py` 打入独立 `.app` / `.dmg` | 与 `primer3-py` 及所有宽松依赖完全兼容；二进制分发须附带对应源码获取方式与 GPL 许可文本。 |
| **方案 B：宽松核心（`MIT` / `Apache-2.0`）** | `MIT` 或 `Apache-2.0` | **禁止**在默认二进制分发包内进程内链接 `primer3-py`；须改用独立子进程调用用户自行准备的 `primer3_core` / `ntthal` / `oligotm`（或将 `primer3-py` 维持为可选外部插件，不随宽松许可二进制打包） | 若仅通过标准输入/输出（stdin/stdout）与独立 Primer3 可执行文件通信，通常被视为“聚合/独立程序边界”而非派生作品（具体仍建议在商业发布前做法律复核）。 |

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
