# OpenMolLab Multi-Agent Engineering Guide (`AGENTS.md`)

开发接手先读 [HANDOFF.md](HANDOFF.md) 与 [架构地图](docs/architecture/ARCHITECTURE_MAP.md)，并以当前工作树源码和测试为准。OpenMolLab 是人优先、离线确定性的本地原生 macOS 分子生物学平台，人（原生 macOS 客户端）与 AI Agent（`tools/openmollab-local` CLI / `tools/openmollab-mcp` stdio MCP）共享同一套 SQLite WAL 项目数据库与内容寻址归档。

## 1. 安全与协作硬红线

- **用户数据隔离**：开发、测试与验收一律使用隔离的 `/tmp/...` 临时目录（`OPENMOLLAB_DATA_DIR=/tmp/...`），绝不覆盖或触碰 `~/.local/share/openmollab-dev-*`、已有 `.app` 或旧备份。
- **禁止目录污染**：绝不在 `services/api/.venv` 留存虚拟环境（临时验证使用 `UV_PROJECT_ENVIRONMENT=/tmp/... uv sync ...`，用完清理）。
- **禁止静默联网与发布**：默认 100% 离线运行；严禁上传用户源文件、绕过 `BLAST_USAGE_REPORT=false` 或未经用户明确同意推送 GitHub / 发布软件。
- **实测数据诚信**：实测数据任务使用 `tools/openmollab-local workflow-contract`，按 [终端工作流](docs/AGENT-WORKFLOW.md) 用 CLI 完成；不可核对的值不补猜。
- **前后端职责隔离**：若任务限定为纯前端重构（见 [`apps/macos/FRONTEND_REFACTOR_SPEC.md`](apps/macos/FRONTEND_REFACTOR_SPEC.md)），仅读写 `apps/macos/` 并使用 `xcrun swiftc -typecheck` 自检，不触碰 `services/api/`。

## 2. 分层架构与不可跨越边界（机检强制）

后端 `services/api/openmollab/` 严格遵守 **5 层单向 DAG**（由 `services/api/tests/test_architecture.py` 与 `test_engineering_resilience.py` 在每次 CI 中强制验证）：

| 层级 | 核心模块 | 允许依赖 | 禁止跨越边界 |
|---|---|---|---|
| **Layer 0 基础设施** | `schema`, `bio`, `storage`, `processes`, `jobs`, `backup`, `package_crypto` | 仅标准库 + 同层向下 | `schema`/`bio` 零内部导入（`bio.load_native_bio_kernels()` 统一承载可选 C99 加速库发现）；`storage` 仅导入 `schema`（且不顶层导入 FastAPI）；`jobs` 仅依赖 `processes`/`schema`/`storage` 并通过 `register_publisher()` 倒置依赖 |
| **Layer 1 生物计算引擎** | `cds`, `thermo`, `engines`, `msa`, `orfs_restriction`, `cloning`, `codon_opt`, `crispr`, `sanger`, `fastq_qc`, `rna_*`, `single_cell_*`, `bulk_*` | Layer 0 + 同层纯算法 | `cds`/`thermo` 仅依赖 `bio`；**全部 `primer3` 导入与参数构造严格收敛在 `thermo.py`**；`msa`/`thermo`/`fastq_qc` 经 `bio.load_native_bio_kernels()` 透明加速并保留 100% 比特一致 Python/NumPy 回退；禁止在其他模块重复定义 `reverse_complement`/`load_strict_json`/`spreadsheet_cell` |
| **Layer 2 领域与持久层** | `sequences`, `constructs`, `primer_library`, `evidence_registry`, `evidence_runs`, `references`, `library_catalog`, `workspace_search` | Layer 0–1 | `evidence_registry.py` 为 17 类实测模态唯一真源；`evidence_runs`/`primer_library`/`multiplex` 禁依赖 `reports`；`references` 禁依赖 `analysis` |
| **Layer 3 编排与流水线** | `analysis`, `reports`, `pipelines` (`pipeline_*`), `experiment_plans` (`experiment_plan_*`), `ai_proposals`, `project_exchange` | Layer 0–2 | `project_exchange` 仅允许 `app.py` 挂载；`pipelines` 扇出 `<= 6`；`experiment_plans` 扇出 `<= 8` |
| **Layer 4 传输与接口** | `app`, `design_studio`, `cli`, `local_cli`, `design_cli*`, `mcp_*`, `*_workflow` | Layer 0–3 | **CLI (`design_cli*`) 与 MCP (`mcp_*`) 严格互斥零交叉导入**；`design_studio` 仅允许 `app`/`mcp_server` 导入；`design_cli` 扇出 `<= 7`，`mcp_server` 扇出 `<= 14`；`cli`/`design_cli_parser` 保持懒加载（冷启动 < 150 ms） |

**全局静态纪律**：0 循环依赖（含函数内懒导入）、0 跨模块私有 `_` 符号访问、0 新增 `# noqa` / `# type: ignore`（仅保留 `app.py`/`jobs.py` 顶层 2 处 `BLE001`）、所有新增文件必须同步登记在 [`tools/build-source-archive.py`](tools/build-source-archive.py)；**绝不向 Git 提交编译产物（`*.dylib` / `*.so`）**。

**macOS 前端（`apps/macos/*.swift`，44 文件，扁平目录）**：
- 零 Swift 宏（禁止 `@State`、`@Observable`、`#Preview`，保障 Xcode CLT `swiftc` 兼容）；
- 零 `.controlSize(.mini)`、零 `SequenceMap`、`extension Dictionary` 仅允许存在于 `Support.swift`；
- `Client.swift` 的 `@Published` `<= 15`；主窗口弹窗统一经 `AppRouter.swift` 单一 `.sheet(item:)` 挂载；视觉令牌统一经 `DesignTokens.swift`；
- 增删 `.swift` 文件时同步更新 `apps/macos/build.sh` 的 Swift 编译清单与 `tools/build-source-archive.py`。

## 3. 统一构建、测试与基准命令

```zsh
# 1. 创建隔离 Python 3.13 验证环境（勿在 services/api/.venv 留存）
(cd services/api && UV_PROJECT_ENVIRONMENT=/tmp/openmollab-dev-venv uv sync --locked --extra engines --python 3.13)

# 2. 零容忍静态检查 + 类型检查 + OpenAPI/架构契约 + 全量 pytest
(cd services/api && \
  /tmp/openmollab-dev-venv/bin/ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/openmollab-ai && \
  /tmp/openmollab-dev-venv/bin/mypy openmollab && \
  /tmp/openmollab-dev-venv/bin/pytest -q)

# 3. 编译原生 C99 生物计算核心并运行性能基准（支持 OPENMOLLAB_NATIVE_KERNELS=0 切换回纯 Python/NumPy）
/tmp/openmollab-dev-venv/bin/python tools/build-bio-kernels.py /tmp/openmollab-c99-build
(cd services/api && OPENMOLLAB_NATIVE_KERNELS=/tmp/openmollab-c99-build/libopenmollab_kernels.dylib \
  /tmp/openmollab-dev-venv/bin/python scripts/benchmark_local.py --full)

# 4. macOS 原生前端零警告类型检查
MACOSX_DEPLOYMENT_TARGET=14.0 xcrun swiftc -swift-version 5 -typecheck -warnings-as-errors apps/macos/*.swift

# 5. 构建并签名独立开发包 + 隔离双语冒烟验收
apps/macos/build.sh "$PWD/OpenMolLab 0.5.0 Dev.app"
codesign --verify --deep --strict "$PWD/OpenMolLab 0.5.0 Dev.app"
OPENMOLLAB_DATA_DIR="/tmp/openmollab-smoke-zh-$$" "OpenMolLab 0.5.0 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang zh
OPENMOLLAB_DATA_DIR="/tmp/openmollab-smoke-en-$$" "OpenMolLab 0.5.0 Dev.app/Contents/MacOS/OpenMolLab" --smoke --lang en
```

## 4. 标准功能扩展配方

- **新增实测/组学归档类型**：在 `evidence_registry.py` 注册新的 `Kind` 与 `EvidenceModality` 元数据（输入上限、MIME、解析器、manifest 与归档选项）→ 同步 `Measurements.swift` `Measurement` 枚举与 `AIExport.swift` 脱敏投影 → 补齐归档与恢复测试。
- **新增 MCP 工具**：在对应的领域文件（`mcp_core_tools.py` / `mcp_design_tools.py` / `mcp_omics_tools.py` / `mcp_workspace_tools.py`）实现并注册，不要把业务逻辑塞回 `mcp_server.py`。
- **新增 CLI 子命令**：在 `design_cli_parser.py` 添加纯标准库 `argparse` 参数（不引入重依赖），在 `design_cli_{workspace,molecular,evidence}.py` 实现分发，并保持 `design_cli.py` 懒导入。
- **新增 macOS 弹窗/视图**：在 `AppRouter.swift` 的 `WorkspaceSheet` 枚举新增路由分支，样式复用 `DesignTokens.swift`，顶部包含 `InlineErrorBanner(c: c)`。
- **新增/修改原生 C99 加速内核**：所有 C99 计算内核收敛在 `services/api/openmollab/csrc/bio_kernels.c`（严格 ISO C99，零 libc/libm 外依赖，`-O3 -Wall -Wextra -Werror`），由 `tools/build-bio-kernels.py` 编译并在 `apps/macos/build.sh` 自动打包进 `Contents/Resources/Tools/`；通过 Layer-0 `bio.load_native_bio_kernels()` 加载，必须在 `tests/test_engineering_resilience.py` 补充与 `OPENMOLLAB_NATIVE_KERNELS=0` 回退路径的比特一致差分测试与边界安全测试（见 [ADR-0014](docs/adr/0014-lazy-cli-dispatch-and-vectorized-bio-kernels.md)）。
- **并行多 Agent 协作**：跨领域任务使用 `git worktree add ../openmollab-<task> -b <task>` 隔离工作树，并在合并前统一执行第 3 节全量检查与源码归档白名单校验；重要架构决策记录在 `docs/adr/NNNN-*.md` 并登记至 `tools/build-source-archive.py`。
