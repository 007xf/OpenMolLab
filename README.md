# OpenMolLab

**OpenMolLab 0.5.0** —— 本地优先、开源、中英双语、人机共用的 macOS 原生分子生物学工作台。SwiftUI 与 AppKit 提供原生界面，Python 后端仅监听本机回环地址（`127.0.0.1`，155 条 OpenAPI 3.1 路径），默认 100% 离线确定性计算，预测结果与湿实验验证严格区分（`validation: "untested"`）。

## 核心能力一览

- **现代生信引擎与 8 项专业引物工作流**：支持界面一键实时切换 **中文 / English**；覆盖 >60 bp 长寡核苷酸全链 Zuker MFE 折叠、SADDLE 大规模多重 PCR 优化与平铺面板、7 种聚合酶缓冲液表观 Tm 与动力学、Pryor 2020 256×256 Golden Gate 实测保真度矩阵、CRISPR Rule Set 2/3 + CFD 脱靶、DNA Chisel 风格 DP+SA 密码子优化、MAFFT/MUSCLE/UPGMA 多序列比对，以及 8 项专业引物工作流（`primer_workflows.py` 7 项：模板发夹避让、简并引物、测序步行、巢式 PCR、SNP/ARMS 分型、BLAST+ 同源区屏蔽、Primer Premier 6 风格单/双侧联动手工微调与本地智能体调优；加 `isoform_pcr.py` 异构体特异 RT-PCR）。可选引擎 `primer3-py`（`--extra engines`）缺失时，非 Primer3 核心功能与 >60 bp 全链 Zuker 折叠仍可正常运行，调用依赖 Primer3 的接口会返回清晰的 `503 PRIMER3_UNAVAILABLE` 提示。
- **3 条端到端分子生物学自动流水线（Pipelines）与实验方案中心（Experiment Plans）**：一键从起点跑到终点并输出可持久化、可导出的 RUO 实验方案（支持 41 个可编排动作、分阶段可勾选持久化 To-Do 清单与实测归档关联、App 内原生分页打印/PDF 与 11 种分发导出格式，带执行前预检与失败不污染工作区保障）：
  1. `gene-to-plasmid`：目标基因/蛋白 + 载体（项目/内置演示载体，明确标注 `is_canonical_reference` 溯源与 Golden Gate 内部 Type IIS 位点 `execution_readiness` 门控）→ 密码子优化驯化 → Gibson/Golden Gate/双酶切组装 → 扩增引物订购表 + PCR/组装配液单 → 通用+步行全长测序验证计划；
  2. `mutagenesis-to-verify`：定点突变设计 → 测序回传（支持 Sanger `.ab1` 含次峰混菌检测与全质粒 `.fastq`/`.fasta` 环状起点归位联合验收、严格校验目标编辑位点覆盖）一键归档 `evidence_runs`、生成冻结报告并导出完整方案 ZIP；
  3. `qpcr-assay-to-qc`：跨外显子/TaqMan/异构体 qPCR 引物设计 + 本地 BLAST+ 特异性 + 理论 Tm → `.xlsx`/`.rdml`（含期刊单 XML `.zip`、未压缩 RDML `.xml` 与原始扩增荧光 `adp` SDM 估算 Cq）/JSON 实测板分析（支持单/多内参几何平均 `reference_assays`、孔板图与 CSV 导出、非 qPCR 模态拦截、实测熔解峰与理论 Tm 比对、标准曲线效率与冻结报告生成）。
- **原生实验工具、质控与数据安全**：支持 120 fps Metal 缓存缩放平移与缩放不变折线标注的交互式线性/环状质粒图谱、字节级缓存加速的平滑双链 6 框拖拽框选序列视图与特征编辑器、内置质粒元件自动注释与通用载体/引物库、SnapGene `.dna`/EMBL/GFF3（支持环状与跨原点特征往返）/GenBank（含 mRNA 与病毒 `ss-RNA` 按 cDNA 导入并显式告警）/FASTA 导入导出、全质粒长读长核验、Sanger 四通道峰图与 CRISPR 编辑效率反卷积（ICE/TIDE，兼容 DNA/RNA `U` 记法 sgRNA）、表观遗传 BSP/MSP、等温扩增 LAMP/RPA、RNA 表达调控（RBS/Kozak/IVT/siRNA）、真实凝胶照片条带测算（含预期条带缺失检测）、5 大日常实验台计算器、在线 SQLite 轮转热备、`scrypt` + `AES-256-GCM` 口令加密 `.omlp` 项目包，以及 **设置 (`⌘,`)** 内置环境自检（一键检测 Python/Primer3/BLAST+ 并持久化本地 BLAST+ 目录，绝不自动联网下载）。
- **数字 PCR 与凝胶原图**：RDML 预分类分区的泊松定量与 95% 区间，PNG、JPEG、TIFF 凝胶图的泳道及条带识别和梯度内大小估算，支持本地 CLI/MCP 和项目原件归档。
- **FASTQ 和单细胞分析**：从普通或 gzip FASTQ 流式计算读段与碱基质量，用内置 minimap2 将短读段比对到本地 FASTA，并按 contig 或 BED 注释计数。RNA-seq 支持复用全参考索引、BAM／CSI、转录本定量、多样本合并以及带批次协变量的负二项模型。单细胞可从双端 FASTQ 生成 UMI 矩阵，进行条码纠错、自动细胞识别、无需手工标记的环境 RNA 估计及双细胞候选评分，随后进行质控、聚类和表达统计。报告、计数表和矩阵可导出并从项目归档恢复。
- **本地标准 MCP Server & CLI**：零额外依赖的 JSON-RPC 2.0 `stdio` MCP Server（`tools/openmollab-mcp`，实测 **107 个工具 + 1 个静态 Resource + 9 个 Resource 模板 + 5 套 SOP Prompts**）与本地 CLI（`tools/openmollab-local`，实测 `design-contract` **78 个契约命令**、含提案审阅共 80 个设计命令），Claude Code、Codex、Cursor、AGY 与原生客户端共享同一本地 SQLite 工作区（Schema v1–v17）。前后端均采用高内聚低耦合模块化架构（107 个 Python 模块 + 33 个 macOS SwiftUI 模块与统一 `DesignTokens` 浅/深双色设计系统），已通过 **573 项自动化测试**（含差分、模糊、并发与故障注入测试）、**47 项独立黑盒验收**及 **10 篇已发表论文 41 项端到端真实数据复现验证**。详见 [AI CLI 与 MCP 指南](docs/AI-CLI.md)、[终端工作流](docs/AGENT-WORKFLOW.md) 与 [架构地图](docs/architecture/ARCHITECTURE_MAP.md)。

## 当前本机开发版与新 Mac 首次打开指引（零成本开源自签名）

当前项目目录中的现行开发版为 **`OpenMolLab 0.5.0 Dev.app`**（build `22`，独立开发工作区 `~/.local/share/openmollab-dev-0.5`）。

本应用采用**零成本开源本地 ad-hoc 签名**（不使用付费 Apple Developer ID 签名与 Apple 公证）。在新 Mac 上通过 `.dmg` 或 `.app` 首次打开时，如遇 macOS Gatekeeper 提示“无法验证开发者”或“已损坏”，请按以下任一方式放行：

1. **终端放行（推荐）**：将应用拖入 `/Applications` 后运行一次：
   ```zsh
   xattr -cr "/Applications/OpenMolLab 0.5.0 Dev.app"
   ```
2. **图形界面放行**：右键点击应用图标 → 选择 **「打开（Open）」**，或在 **「系统设置 → 隐私与安全性」** 底部点击 **「仍要打开（Open Anyway）」**。

启动后可打开 **设置 (`⌘,`)** 检查本地 Python、Primer3、BLAST+ 状态，并选择您本机安装的 NCBI BLAST+ `bin` 目录。详见 [开源发布与分发说明](docs/RELEASING.md) 与 [依赖与许可证审计](services/api/DEPENDENCIES.md)。

## 本地构建与离线 DMG 打包

需要 Apple Silicon macOS、Xcode Command Line Tools（无需完整 Xcode）、Python 3.13 和 `uv`。NCBI BLAST+（推荐 2.17.0+）由用户单独安装，不随包分发。

```zsh
# 1. 构建独立 ad-hoc 签名 .app（内嵌 Apple Silicon Python 3.13 运行时）
apps/macos/build.sh "$PWD/OpenMolLab 0.5.0 Dev.app"
codesign --verify --strict "$PWD/OpenMolLab 0.5.0 Dev.app"

# 2. 使用系统自带 hdiutil 离线打包压缩 .dmg（无需付费签名或联网）
tools/build-dmg.sh "$PWD/OpenMolLab 0.5.0 Dev.app" "/tmp/OpenMolLab-0.5.0-arm64.dmg"
```

## 测试与接手开发

开发者或 AI 代理请先阅读 [HANDOFF.md](HANDOFF.md)、[AGENTS.md](AGENTS.md) 与 [架构地图](docs/architecture/ARCHITECTURE_MAP.md)。

```zsh
cd services/api
# 完整环境（含可选 GPL-2.0-or-later 的 primer3-py 引擎）
uv sync --locked --python 3.13 --extra engines
# 若只需无 primer3-py 的核心环境（纯宽松依赖）：
# uv sync --locked --python 3.13
uv run ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/openmollab-ai
uv run mypy openmollab
uv run pytest -q
```

仅支持 macOS（Apple Silicon）；示例均采用合成数据。切勿将实验原件、项目数据库、报告、会话令牌、构建 `.app`/`.dmg` 或本机日志提交至公开代码库。

## 许可证 / License

### 中文说明

- **OpenMolLab 源码（MIT 许可证）**：本仓库中的 OpenMolLab 源代码按 **MIT License** 开源，详见根目录 [`LICENSE`](LICENSE)。
- **可选引擎 `primer3-py`（`GPL-2.0-or-later`）**：`primer3-py` 仅为可选计算引擎（`[project.optional-dependencies.engines]` / `--extra engines`），其全部导入与调用严格收敛于单文件 [`services/api/openmollab/thermo.py`](services/api/openmollab/thermo.py)。不安装 `--extra engines` 时（`uv sync --locked --python 3.13`），核心环境仅包含宽松许可依赖，非 Primer3 功能与 >60 bp 全链 Zuker 折叠均可正常运行，调用 Primer3 相关功能会返回友好提示。
- **包含 `primer3-py` 的打包发行版（`GPL-3.0-or-later`）**：通过 `apps/macos/build.sh` 与 `tools/build-dmg.sh` 构建并打包了 `primer3-py` 的独立 macOS `.app` / `.dmg` 发行版，因同时包含 `Apache-2.0` 运行时依赖与 `GPL-2.0-or-later` 的 `primer3-py`，**整体按 GNU GPL-3.0-or-later 许可证分发**。DMG 镜像内随附完整的 [`LICENSE-GPL-3.0.txt`](docs/licenses/GPL-3.0.txt)、双语分发说明 `LICENSE-DISTRIBUTION-NOTICE.txt`、`primer3-py` 源码获取地址（<https://github.com/libnano/primer3-py>）及 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。
- 全部 54 项 `uv.lock` 依赖的逐项许可证核查与兼容说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 与 [`services/api/DEPENDENCIES.md`](services/api/DEPENDENCIES.md)。

### English

- **OpenMolLab Source Code (MIT License)**: OpenMolLab's own source code in this repository is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
- **Optional Engine `primer3-py` (`GPL-2.0-or-later`)**: `primer3-py` is strictly an optional extra (`[project.optional-dependencies.engines]` / `--extra engines`), with all imports and calls isolated in [`services/api/openmollab/thermo.py`](services/api/openmollab/thermo.py). Installing without `--extra engines` (`uv sync --locked --python 3.13`) uses only permissive dependencies; core features and >60 bp full-chain Zuker folding continue to work while Primer3-dependent features return clear `PRIMER3_UNAVAILABLE` guidance.
- **Bundled macOS Distributions Including `primer3-py` (`GPL-3.0-or-later`)**: Standalone macOS `.app` / `.dmg` distributions that bundle `primer3-py` (`GPL-2.0-or-later`) alongside `Apache-2.0` runtime dependencies are **distributed as a whole under the GNU General Public License v3.0 or later (`GPL-3.0-or-later`)**. Every DMG built by `tools/build-dmg.sh` includes the full GNU GPL-3.0 text ([`docs/licenses/GPL-3.0.txt`](docs/licenses/GPL-3.0.txt)), a bilingual `LICENSE-DISTRIBUTION-NOTICE.txt` with `primer3-py` source links (<https://github.com/libnano/primer3-py>), and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
- For the complete 54-entry `uv.lock` license compatibility audit, see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and [`services/api/DEPENDENCIES.md`](services/api/DEPENDENCIES.md).
