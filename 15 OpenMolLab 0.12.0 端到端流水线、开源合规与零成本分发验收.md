# OpenMolLab 0.12.0 端到端流水线、开源合规与零成本分发验收

- **验收日期**：2026-11-28
- **基线版本**：`0.11.0` → **`0.12.0`**（build `14`）
- **交付应用**：`OpenMolLab 0.12.0 Dev.app`（独立开发工作区 `~/.local/share/openmollab-dev-0.12`，完整保留已有 `0.8.0` / `0.9.0` / `0.9.1` / `0.10.0` / `0.11.0 Dev.app` 未覆盖）
- **分发路线**：100% **零成本开源离线自签名方案**（本地 `codesign --force --sign -` + 系统内置 `hdiutil` UDZO DMG；不使用付费 Apple Developer ID 签名与 Apple 公证）

---

## 一、核心交付清单

### 板块 A：3 条高频端到端分子生物学自动流水线（`services/api/openmollab/pipelines.py`）

1. **`gene-to-plasmid`（目标基因/蛋白 → 表达质粒一站式设计与备料）**
   - 串联输入校验（DNA/蛋白序列）、可选密码子优化与合成风险质控、克隆组装规划（`gibson` / `golden_gate` / `restriction_ligation`）、重组质粒自动注释、全长验证引物/测序步行覆盖规划、反应预混与寡核苷酸订购 CSV 生成，支持 `save_to_project` 写回不可变序列修订、引物库与构筑物血缘，并在 `project_id` 对应已归档项目时前置拦截 `409 PROJECT_ARCHIVED`。
2. **`mutagenesis-to-verify`（定点突变 → 菌落 Sanger / 全质粒长读长核验闭环）**
   - 串联定点突变引物设计（支持蛋白位点如 `H12A` 与密码子级精确替换）、突变构筑物自动建模、测序验证引物生成、以及实测 `.ab1` 峰图比对/杂合双峰核查或全质粒长读长环状起点归位核验（支持一键归档进 `evidence_runs` 并嵌入冻结报告）。
3. **`qpcr-assay-to-qc`（qPCR 引物探针设计 → 特异性与板图备料 → 实测 ΔΔCt 质控报告）**
   - 串联 Primer3（含外显子连接区与可选 TaqMan 内探针）、本地 BLAST+ 特异性核查、96/384 孔板图与 Opentrons 移液 CSV 规划，以及可选实测 qPCR 数据解析、多参考基因几何均值 ΔΔCt 定量、熔解曲线 Savitzky-Golay 平滑质控与冻结报告归档。
4. **全栈打通与端到端实跑**
   - 统一 `openmollab.pipeline/v1` 返回契约；同步打通 4 条 HTTP API（`GET /api/v1/pipelines` 与 3 条 `POST /api/v1/pipelines/*`）、CLI（`tools/openmollab-local pipeline ...`）、MCP（`run_pipeline`，总工具数升级至 **82**）及中英双语 macOS 原生界面 `apps/macos/PipelinesView.swift`；
   - 命令行全链路 33/33 实跑核验，定位并修复 6 项真实模块衔接问题，沉淀为 `services/api/tests/test_pipelines.py`。

### 板块 B：开源许可证全量审计与 `primer3-py` 工程边界梳理

1. **38 项 `uv.lock` 依赖精确版本与 SPDX 清单**（`services/api/DEPENDENCIES.md`）
   - 基于实际安装的 wheel 元数据逐项核验全部 **38 项** `uv.lock` 条目（含主包 `openmollab==0.12.0`、7 项直接运行时依赖、14 项传递运行时依赖、1 项可选计算引擎 `primer3-py==2.4.0`、14 项纯开发依赖 `--no-dev` 及 1 项外部非 Python 可选工具清单）；
   - 全部 21 项核心运行时包均为宽松许可证（`MIT` / `MIT-0` / `BSD-3-Clause` / `Apache-2.0` / `PSF-2.0` / `LicenseRef-Biopython-License-Agreement` / `0BSD` / `Zlib` / `CC0-1.0`）。
2. **`primer3-py 2.4.0`（`GPL-2.0-or-later`）边界与解耦蓝图**
   - 明确阐述强 copyleft 对主项目开源协议选择的影响（`GPL-2.0-or-later` / `GPL-3.0-or-later` 直接集成 vs `MIT` / `Apache-2.0` 进程隔离）；
   - 经 `test_architecture.py::test_primer3_encapsulated_in_thermo` 与源码核查确认：全部 `primer3` 导入与 6 处调用严格收敛在 `services/api/openmollab/thermo.py` 单一边界内，零泄漏至其它 63 个模块；
   - 文档给出完整的纯子进程 `ntthal` / `oligotm` / `primer3_core` 解耦工程评估（接口映射、进程池常驻延迟优化与打包策略）。

### 板块 C：零成本开源 macOS 分发与客户端原生环境自检

1. **零成本离线 DMG 打包工具与 Gatekeeper 文档**
   - 新增 `tools/build-dmg.sh`：严格前置执行 `codesign --verify --strict`，基于 macOS 内置 `/usr/bin/hdiutil` 生成 UDZO 压缩 DMG，内含 `.app`、`/Applications` 软链与中英双语 `README-FIRST-OPEN.txt`，自动校验 `hdiutil verify` 并输出字节数与 `SHA-256`，拒绝覆盖已有 `.dmg`；
   - 同步更新 `docs/RELEASING.md`、`README.md`、`apps/macos/README.md`，提供清晰的零成本首次打开 Gatekeeper 指引（`xattr -cr`、右键 → 打开、隐私与安全性 → 仍要打开）以及与 `0.9`–`0.11` 数据目录平滑兼容说明。
2. **原生双语环境自检与本地 BLAST+ 目录配置**
   - 后端新增 `GET /api/v1/environment` 与 `POST /api/v1/environment/blast`，在 `references.py` 实现工作区级 `<workspace>/local-settings.json`（`0600` 原子写入）持久化本地 BLAST+ `bin` 目录，按优先级 `OPENMOLLAB_BLAST_BIN_DIR` > 工作区已保存路径 > 默认本地路径 > `PATH` 自动解析，严格校验目录及 `blastn`/`makeblastdb` 可执行性，永不自动联网下载任何二进制；
   - macOS 客户端新增 `apps/macos/EnvironmentSettingsView.swift` 并挂入 `WorkspaceView.swift` 工具栏（**环境 / Env** 按钮），实时展示 OpenMolLab 版本、Python、SQLite、Primer3、BLAST+、MAFFT、ONNX 状态与路径，支持 `NSOpenPanel` 浏览选择本地 BLAST+ `bin` 目录、立即保存并验证、重置为自动探测及一键重新检测（严格遵循无 `@State` / `@Observable` / `#Preview` 规范）。

---

## 二、全量工程与实包验收结果

| 验收项目 | 执行命令 / 范围 | 结果 |
|---|---|---|
| **代码规范（零忽略 Ruff）** | `ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/openmollab-ai` | **PASS（0 错误）** |
| **静态类型检查（Mypy）** | `mypy openmollab`（全部 64 个 Python 源码文件） | **PASS（0 错误、0 `# type: ignore`）** |
| **Swift 5 零告警编译校验** | `xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift`（全部 24 个 Swift 文件） | **PASS（0 告警、0 错误）** |
| **全套单元 + 契约 + 架构测试** | `pytest -q`（启用真实 `Primer3 2.6.1`、`BLAST+ 2.17.0+`、`MAFFT v7.526`、`cryptography 46.0.7`；含 `test_pipelines.py` 与 `test_m5_distribution.py`） | **284 passed（0 失败、0 跳过）** |
| **OpenAPI 契约与锁文件同步** | `services/api/openapi.json` vs `create_app().openapi()` + `uv.lock`（`0.12.0`） | **PASS（147 条路径字节一致，`uv.lock` 仅主包升至 `0.12.0`）** |
| **后端与 Web UI 冒烟** | `scripts/smoke_backend.py` + headless Google Chrome `scripts/smoke_ui.mjs` | **均 PASS（`"status": "ok"`）** |
| **源码归档清单完整性** | `python tools/build-source-archive.py /tmp/.../OpenMolLab-0.12.0-source.zip` | **PASS（188 源文件清单 100% 对齐）** |
| **macOS 独立打包与 ad-hoc 签名** | `apps/macos/build.sh "OpenMolLab 0.12.0 Dev.app"` + `codesign --verify --strict --verbose=2` | **PASS（`0.12.0` build `14`，工作区 `.local/share/openmollab-dev-0.12`，`valid on disk`）** |
| **零成本离线 DMG 打包与挂载校验** | `tools/build-dmg.sh` 生成 `/tmp/.../OpenMolLab-0.12.0-arm64.dmg` + `hdiutil attach -readonly` 校验 | **PASS（39,667,343 bytes，UDZO `VALID`，挂载内 `.app` 严格签名、`/Applications` 软链与 `README-FIRST-OPEN.txt` 完整）** |
| **隔离 `/tmp` 中英双语原生冒烟** | `OpenMolLab --smoke --lang zh` & `--smoke --lang en`（均配本地 `BLAST+ 2.17.0`） | **双语均 PASS** |
| **CLI & MCP 自动探测实包联动** | 未设 `OPENMOLLAB_PYTHON` 下执行 `tools/openmollab-local doctor` 与 `tools/openmollab-mcp` stdio | **PASS（均自动命中 `OpenMolLab 0.12.0 Dev.app`，82 MCP 工具含 `run_pipeline` + 1 Resource + 4 Prompts）** |
| **工作区安全与卫生检查** | 无 `.git`、无 `services/api/.venv`、无残留缓存与 `/tmp` 临时文件；`0.8.0`–`0.11.0 Dev.app` 及 `~/.local/share/openmollab-dev-*` 完整保留未动 | **PASS** |
