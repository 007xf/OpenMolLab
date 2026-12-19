<div align="center">

<h1>OpenMolLab</h1>

<p><strong>本地优先、默认离线、面向人机协同设计的 macOS 原生分子生物学与生信工作台。</strong></p>

<p>
  <a href="README.md">English</a> &nbsp;|&nbsp; <strong>简体中文</strong>
</p>

<p>
  <a href="https://github.com/007xf/OpenMolLab/releases/tag/v0.5.3"><img src="https://img.shields.io/badge/version-v0.5.3-0F766E?style=flat-square" alt="Version v0.5.3"></a>
  <img src="https://img.shields.io/badge/platform-macOS%2014%2B%20%C2%B7%20Apple%20Silicon-1E293B?style=flat-square&logo=apple&logoColor=white" alt="macOS 14+ Apple Silicon">
  <a href="LICENSE"><img src="https://img.shields.io/badge/源码许可-MIT-0284C7?style=flat-square" alt="MIT License"></a>
  <a href="docs/licenses/GPL-3.0.txt"><img src="https://img.shields.io/badge/打包%20DMG-GPL--3.0--or--later-7C3AED?style=flat-square" alt="GPL-3.0-or-later"></a>
  <img src="https://img.shields.io/badge/tests-645%20passed-16A34A?style=flat-square" alt="645 项测试通过">
  <img src="https://img.shields.io/badge/隐私-默认离线-0D9488?style=flat-square" alt="默认离线">
</p>

<p>
  <a href="#界面预览">界面预览</a> &bull;
  <a href="#核心能力">核心能力</a> &bull;
  <a href="#下载与安装">安装 DMG</a> &bull;
  <a href="#ai-agent-与-mcp-接入">MCP 与 CLI</a> &bull;
  <a href="#从源码构建">源码构建</a> &bull;
  <a href="#致谢">致谢</a> &bull;
  <a href="#许可证">许可证</a>
</p>

</div>

---

**OpenMolLab** 将原生 macOS **SwiftUI / AppKit** 桌面客户端、仅监听本机回环的 **Python / FastAPI + SQLite WAL** 引擎（`127.0.0.1`）、**零外部依赖 ISO C99 计算内核**以及标准 **stdio MCP Server 与 CLI** 整合为一体。科研人员与 AI Agent（如 Claude Code、Codex、Cursor、Antigravity）直接读写**同一份本地 SQLite 工作区**——全程在离线环境中完成确定性分子克隆、引物核验与湿实验质控，无需向云端上传任何序列或实测数据。

所有计算预测结果均显式标注 `validation: "untested"`（**仅限科研使用 / RUO**），直至与归档的湿实验实测证据关联。

> **当前状态：** `v0.5.3`（build `26`，SQLite Schema `v17`）—— 面向 Apple Silicon macOS（`arm64`）的桌面应用。支持 **简体中文 / English** 一键切换与 **浅色 / 深色 / 跟随系统** 外观模式。

---

## 界面预览

| 交互式质粒工作台与引物核验 | ORF 理化、虚拟 SDS-PAGE 与酶切凝胶 |
| :---: | :---: |
| ![交互式质粒工作台](docs/images/zh/01-workbench.jpg) | ![ORF 理化与虚拟凝胶](docs/images/zh/02-design-studio.jpg) |
| 环状/线性质粒图谱（`pET28a_His_eGFP`）、6 框双链序列视图、Primer3 候选、SantaLucia 热力学、模拟 PCR 与本地 BLAST+ 特异性核验。 | 6 框 ORF 扫描（MW、pI、&epsilon;<sub>280</sub>、GRAVY）、REBASE 酶切模拟，以及防重叠虚拟 SDS-PAGE 与琼脂糖凝胶（一键导出 SVG/PDF）。 |

| 端到端自动流水线（`基因 → 质粒`） | 多序列比对与 10 模块设计工作台 |
| :---: | :---: |
| ![端到端自动流水线](docs/images/zh/03-pipeline.jpg) | ![多序列比对](docs/images/zh/04-msa.jpg) |
| `eGFP → pET-28a` Golden Gate（`BsaI`）+ Q5 全通运行：密码子优化、组装设计、配液体系、100% 覆盖步移验证引物与实验报告。 | 彩色 DNA/蛋白多序列比对（MAFFT 或 C99 加速 UPGMA），一键提取保守区直接送入 Primer3 设计保守引物。 |

---

## AI 协同使用亮点

与简单把大模型对话框塞进界面的“套壳工具”不同，OpenMolLab 将 AI Agent 视为**直接在你本机驱动确定性生信引擎的一等协作者**：

```mermaid
flowchart LR
    H["科研人员<br/>macOS SwiftUI 原生端"] <-->|实时读写| DB[("共享本地 SQLite WAL<br/>项目 · 序列 · 方案 · 实测归档")]
    A["AI Agent<br/>Claude Code · Codex · Cursor · AGY"] <-->|stdio MCP / CLI<br/>零云端中转| DB
    DB --> E["确定性本地引擎<br/>Primer3 · BLAST+ · Minimap2 · ISO C99"]
    DB --> G["审计与安全门禁<br/>版本锁 · 提案审阅 · SHA-256"]
```

- **零幻觉的确定性科学底座：** AI 绝不凭空编造引物序列、Tm 值、脱靶结果或酶切条带；每一步科学计算均在本地通过 `Primer3`、`NCBI BLAST+`、`Minimap2`、`REBASE` 或 ISO C99 内核确定性执行，所有计算结果在关联归档湿实验证据前均显式标注 `validation: "untested"`。
- **共享同一工作区，告别复制粘贴：** 你可以让 AI Agent 导入序列、跑完本地 BLAST+ 特异性核验、执行 `gene-to-plasmid` 流水线、生成 Q5 配液单并复核 qPCR/Sanger 实测文件——随后打开 macOS 原生客户端，立刻就能看到同一份质粒图谱、候选引物与可勾选的实验待办清单。
- **全生命周期 MCP + CLI 接口：** 零额外依赖的 JSON-RPC 2.0 `stdio` MCP Server（`tools/openmollab-mcp`，按领域分组的 **107 项工具**、1 个静态资源、9 个资源模板、5 套 SOP Prompts）、**78 个 CLI 契约命令**（`tools/openmollab-local`），以及面向隐私脱敏交接的离线数据包工具 `tools/openmollab-ai`（支持剥离原始序列与归档标签）。
- **安全可审计的自主协作：** 全部写入受 SQLite 事务、乐观版本锁与人类提案审阅门禁保护，避免 AI 静默覆盖实验记录；默认离线，序列与实测原件绝不外传。
- 验证覆盖 645 项 pytest 用例、23 个子测试、Swift 零警告类型检查和原生论文阅读器冒烟测试。

<details>
<summary><strong>接入 MCP 后可直接使用的自然语言示例</strong></summary>

1. *“帮我把这段蛋白序列做大肠杆菌密码子优化并加 N 端 6xHis 标签，用 `gene-to-plasmid`（Golden Gate `BsaI`）组装进 `pET-28a`，把构建体和带待办清单的实验方案保存到当前项目，并标出合成风险。”*
2. *“为 `NM_001101.5` 设计跨外显子 qPCR 引物，对照我本机已索引的参考库做 BLAST+ 特异性检查，并核验最优引物对在 NEB Q5 体系下的热力学参数。”*
3. *“把 `plate_run.rdml` 导入当前项目，计算多内参 ΔΔCq 并核对熔解曲线，归档原始文件后将该实测记录关联到当前方案的最后一条待办上。”*

</details>

---

## 核心能力

OpenMolLab 明确区分**核心深度分子工作台与湿实验溯源**和**单机实验组规模的本地组学流程**：

### 1. 人类与 AI Agent 全流程协同设计
- **共享同一份本地状态：** 原生 macOS 界面、本地 CLI（`tools/openmollab-local`）与零额外依赖的 JSON-RPC 2.0 stdio MCP 服务（`tools/openmollab-mcp`，**107 项工具**、1 个静态资源、9 个资源模板、5 套 SOP Prompts）共同读写同一份 SQLite WAL 工作区。
- **可审计的协同闭环：** AI Agent 可全程参与序列导入、引物/BLAST 核验、自动流水线执行、实验方案与分阶段待办清单生成，以及实测证据复核；所有写入均受事务、版本校验与人类审阅门禁保护。

### 2. 核心分子与引物设计
- **标准底层引擎与生物物理计算：** 集成 `Primer3`（`primer3-py 2.4.0` / `primer3_core 2.6.1`，通过 `--extra engines` 可选安装）、**>60 bp 全链 Zuker DNA MFE 折叠**（SantaLucia 2004）、7 种聚合酶缓冲液表观 Tm 模型、**Pryor et al. (2020) 256×256 Golden Gate 实测保真度矩阵**、**Doench et al. (2016) CFD 与 Rule Set 2/3 CRISPR 评分**（SpCas9 / SaCas9 / Cas12a）、DP+SA 密码子优化、SADDLE 多重 PCR，以及可选本地 **NCBI BLAST+ 2.17+**。
- **8 项专业引物工作流：** 双侧联动 F+R 手工微调与本地确定性调优、模板发夹避让、简并引物、测序步行、巢式 PCR、SNP/ARMS 分型、BLAST+ 同源区屏蔽、异构体特异 RT-PCR。
- **专项实验模块：** 表观遗传（BSP/MSP）、等温扩增（LAMP/RPA）、RNA 调控（RBS/Kozak/IVT/siRNA）及 5 大日常实验台计算器。
- **多格式序列读写：** 支持 SnapGene `.dna`、GenBank（含 mRNA / ss-RNA 处理）、EMBL、GFF3（环状与跨原点特征往返）、FASTA、FASTQ 导入导出，保留逐字节原件并内置质粒元件自动注释。

### 3. 三条端到端自动流水线与实验方案中心
1. **`gene-to-plasmid`**：目标基因/蛋白 + 载体 → 密码子优化与合成复杂度检查 → Gibson / Golden Gate / 双酶切组装 → 扩增引物订购表与 Q5/PCR/组装配液单 → 通用 + 步行全长测序验证计划。
2. **`mutagenesis-to-verify`**：定点突变设计 → Sanger `.ab1`（含次峰混菌检测）与/或全质粒 `.fastq`/`.fasta` 环状起点归位核验 → 归档 `evidence_runs` 与冻结报告。
3. **`qpcr-assay-to-qc`**：跨外显子 / TaqMan / 异构体 qPCR 引物设计 → `.xlsx` / `.rdml`（含原始扩增荧光 `adp` SDM 估算 Cq）/ JSON 孔板分析（单/多内参几何平均、熔解峰与理论 Tm 比对、标准曲线效率与质控汇总）。
- **实验方案中心：** 支持 41 个可编排动作、分阶段持久化可勾选 To-Do 清单（直接关联已归档湿实验记录）、App 内原生分页打印/PDF，以及 11 种分发导出格式（ZIP、HTML、Markdown、JSON、CSV、Opentrons）。

### 4. 湿实验实测质控与数据安全
- **仪器原件直读分析：** Sanger AB1 四通道峰图与 CRISPR ICE/TIDE 反卷积、全质粒长读长核验（`minimap2 2.30`）、qPCR（$\Delta\Delta C_q$、`rdmlpython` LinRegPCR、熔解曲线）、dPCR（RDML 泊松定量与 95% 区间）、ELISA 4PL 拟合、凝胶原图（PNG/JPEG/TIFF）泳道与条带测算。
- **完整性与隐私保护：** SHA-256 不可变实测归档、严格单记录 FASTA/FASTQ 防静默截断校验、写前预检与流式原子 CLI 发布、按工作区隔离的在线 SQLite 轮转热备（不误删用户附加文件），以及 **`scrypt` + `AES-256-GCM` 口令加密 `.omlp`** 项目包。

### 5. 单机实验组规模本地组学流程
- **离线快速分析：** 流式 FASTQ/gzip 质控、短读段比对（`minimap2 2.30` / `mappy`）、剪接 RNA-seq（分块整参考索引复用、`pysam` 坐标排序 BAM/CSI、GTF 外显子计数、转录本 EM 定量、多样本合并、带批次校正与混杂拦截的负二项差异表达），以及单细胞 UMI / 10x MEX 生成（条码纠错、自动细胞识别、无标记环境 RNA 估计与双细胞评分）。
- **边界说明：** 上述统计模块已通过受控合成夹具校验，定位为单机离线实验组快速探索与初筛，尚未在大型公开队列上系统对标 `DESeq2`、`edgeR`、`Salmon`、`SoupX` 或 `Scrublet`。所有标准 **BAM/CSI、计数 CSV 与 10x MEX** 矩阵均可干净导出，无缝衔接 R/Bioconductor 或 Python 发表级分析管线。

### 6. 桌面交互级延迟（ISO C99 计算内核）
`services/api/openmollab/csrc/bio_kernels.c` 通过 `/usr/bin/clang -O3 -std=c99 -Wall -Wextra -Werror` 编译为 `libopenmollab_kernels.dylib`（ABI v1），并保留**逐比特一致的 Python/NumPy 回退**（`OPENMOLLAB_NATIVE_KERNELS=0`）：

| 任务（Apple Silicon 实测） | 原生 ISO C99 耗时 | 相对 NumPy 加速 | 说明 |
| :--- | ---: | ---: | :--- |
| Zuker DNA MFE（`130 bp`） | **1.41 ms** | 23.6× | 与参考实现逐比特一致 |
| Zuker DNA MFE（`200 bp`） | **3.71 ms** | 23.0× | 逐比特一致（`ΔG = -15469.58`） |
| 流式 FASTQ QC（`50k × 150 bp`） | **21.71 ms** | 6.9× | 峰值 Python 内存 `2.40 → 1.03 MiB`（**降 2.3×**） |
| 渐进式 UPGMA MSA（`6 × 720 bp`） | **25.33 ms** | 11.3× | 较原始纯 Python 提速 >2,100× |
| 密码子优化（`eGFP 239 aa`） | **97.37 ms** | 11.2× | 经 MFE 内核联动加速 |

---

## 下载与安装

### 下载 macOS DMG 安装包（推荐 · Apple Silicon）

1. 从 [v0.5.3](https://github.com/007xf/OpenMolLab/releases/tag/v0.5.3) 下载 [`OpenMolLab-0.5.3-arm64.dmg`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/OpenMolLab-0.5.3-arm64.dmg)，用 [`SHA256SUMS.txt`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/SHA256SUMS.txt) 校验。旧版见 [GitHub Releases](https://github.com/007xf/OpenMolLab/releases)。
2. 双击打开 `.dmg`，将 **`OpenMolLab.app`** 拖入 **`Applications`（应用程序）** 文件夹。
3. **首次打开 Gatekeeper 提示说明（零成本开源自签名）：** 本应用采用免费的本地 ad-hoc 签名（未使用付费 Apple Developer ID 签名与公证）。首次启动如遇 macOS 提示“无法验证开发者”或“已损坏”，在终端运行一次以下命令清除下载隔离属性即可：
   ```zsh
   xattr -cr "/Applications/OpenMolLab.app"
   ```
   *（或右键点击 `OpenMolLab.app` → **打开**；或在 **系统设置 → 隐私与安全性** 底部点击 **仍要打开**。）*
4. 启动后打开 **设置 (`⌘,`)**，可查看 Python、Primer3 状态并指定本机已安装的 **NCBI BLAST+ 2.17+** `bin` 目录（绝不自动联网下载）。

> **运行要求：** macOS 14.0+（Apple Silicon `arm64`）。可选外部工具（`NCBI BLAST+`、`MAFFT`）由用户自行安装，不随包分发。

---

## 论文导读

按 **⌘6** 打开「AI 论文助手」，选择「猜想目录 → 导入内置猜想包」，也可在 Finder 双击 `.omlpapers` 文件。共享双语目录含 266 条待验证猜想与 4 条已有发现，其中 269 条关联数据类型，1 条仅供阅读。导入自行取得的 PDF 后可在本机搜索，并对照官方 53 页版本核查已关联图示。PDF 副本与阅读笔记按项目或阅读收件箱隔离，保存在本机。不随项目分发论文全文。

导读默认离线。可预览并复制包含所选摘录的通用提示词，再自行粘贴到任意 AI。OpenMolLab 不会发送提示词、PDF 或私人批注。App 内无需 Dot Bridge、AI 账号或 API 密钥。主动请求下载原文 PDF 则需要联网。

参见[独立示例](<examples/01 Claude Conjectures/README.md>)。也可单独下载 [`Claude-Conjectures.omlpapers`](https://github.com/007xf/OpenMolLab/releases/download/v0.5.3/Claude-Conjectures.omlpapers)。

## AI Agent 与 MCP 接入

OpenMolLab 无需任何云端中转即可将本地工作区安全暴露给 AI 编程代理：

- **MCP Server（stdio，JSON-RPC 2.0）：** `tools/openmollab-mcp`
- **本地 CLI：** `tools/openmollab-local`（78 个 `design-contract` 契约命令）
- **离线 AI 数据包工具：** `tools/openmollab-ai`

MCP 客户端配置示例（Claude Code / Cursor / Codex）：

```json
{
  "mcpServers": {
    "openmollab": {
      "command": "/path/to/OpenMolLab/tools/openmollab-mcp"
    }
  }
}
```

使用隔离临时目录快速自检：

```zsh
qa=$(mktemp -d /tmp/openmollab-check.XXXXXX)
OPENMOLLAB_DATA_DIR="$qa" tools/openmollab-local doctor --json
rm -rf "$qa"
```

完整文档见 [docs/AI-CLI.md](docs/AI-CLI.md) 与 [docs/AGENT-WORKFLOW.md](docs/AGENT-WORKFLOW.md)。

---

## 从源码构建

需要 Apple Silicon macOS、Xcode Command Line Tools（无需完整 Xcode）、Python 3.13 与 [`uv`](https://docs.astral.sh/uv/)。

```zsh
# 1. 构建独立 ad-hoc 签名 .app（内嵌 Python 3.13、Minimap2 2.30 与 C99 内核）
apps/macos/build.sh "$PWD/OpenMolLab.app"
codesign --verify --strict "$PWD/OpenMolLab.app"

# 2. 使用系统自带 hdiutil 离线打包压缩 DMG（自动附带 GPL-3.0 与 MIT 声明）
tools/build-dmg.sh "$PWD/OpenMolLab.app" "/tmp/OpenMolLab-0.5.3-arm64.dmg"
```

### 运行测试与静态检查

建议使用位于 `services/api/` 之外的隔离临时虚拟环境：

```zsh
qa=$(mktemp -d /tmp/openmollab-venv.XXXXXX)
export UV_PROJECT_ENVIRONMENT="$qa/venv"
cd services/api

# 完整环境（含可选 GPL-2.0-or-later 的 primer3-py）
uv sync --locked --python 3.13 --extra engines
# 若只需纯宽松许可的核心环境（不含 primer3-py）：
# uv sync --locked --python 3.13

uv run --no-sync ruff check --no-cache openmollab tests scripts ../../tools/build-source-archive.py ../../tools/build-bio-kernels.py ../../tools/openmollab-ai
uv run --no-sync mypy openmollab
uv run --no-sync pytest -q

unset UV_PROJECT_ENVIRONMENT
rm -rf "$qa"
```

---

## 致谢

OpenMolLab 的诞生离不开开源生物信息学、科学 Python 与 macOS 开发者社区的基石项目与研究成果：

- **生物信息学引擎与工具：**
  - [Primer3](https://github.com/primer3-org/primer3) 与 [`primer3-py`](https://github.com/libnano/primer3-py) —— 引物设计与最近邻热力学引擎（`GPL-2.0-or-later`，可选依赖）
  - [Minimap2](https://github.com/lh3/minimap2) 与 `mappy`（Heng Li）—— 高速序列与剪接 RNA-seq 比对（`MIT`）
  - [`pysam`](https://github.com/pysam-developers/pysam) 与 [HTSlib](https://github.com/samtools/htslib) —— BAM/CSI 读写与坐标排序（`MIT`）
  - [Biopython](https://biopython.org/) —— 序列格式解析、注释与分子生物学工具
  - [REBASE](http://rebase.neb.com/) —— 限制性内切酶识别位点参考数据
  - [`rdmlpython`](https://github.com/RDML-consortium/rdmlpython) 与 RDML Consortium —— RDML 解析与 LinRegPCR 扩增分析（`MIT`）
  - [NCBI BLAST+](https://blast.ncbi.nlm.nih.gov/) 与 [MAFFT](https://mafft.cbrc.jp/alignment/software/) —— 可选由用户本地安装的特异性检索与多序列比对引擎
- **科学方法与参考数据：**
  - SantaLucia, J., Jr. & Hicks, D. (2004). *Annu. Rev. Biophys. Biomol. Struct.*, 33, 415–440（DNA 最近邻热力学）
  - Zuker, M. & Stiegler, P. (1981). *Nucleic Acids Research*, 9(1), 133–148（最小自由能折叠）
  - Pryor, J. M. et al. (2020). *PLOS ONE*, 15(9):e0238592（256×256 T4 连接酶保真度矩阵，CC-BY-4.0）
  - Doench, J. G. et al. (2016). *Nature Biotechnology*, 34, 184–191（CRISPR sgRNA 评分与 CFD 脱靶模型）
  - Ruijter, J. M. et al. (2009). *Nucleic Acids Research*, 37(6):e45（LinRegPCR）
  - Ng, N. G. et al. (2022). *Nature Communications*（SADDLE 多重 PCR 二聚体优化）
- **核心运行时与界面生态：** [FastAPI](https://fastapi.tiangolo.com/)、[Starlette](https://www.starlette.io/)、[Uvicorn](https://www.uvicorn.org/)、[Pydantic](https://docs.pydantic.dev/)、[NumPy](https://numpy.org/)、[SciPy](https://scipy.org/)、[Matplotlib](https://matplotlib.org/)、[Pillow](https://python-pillow.org/)、[cryptography](https://cryptography.io/)、[SQLite](https://www.sqlite.org/)、[Model Context Protocol (MCP)](https://modelcontextprotocol.io/)、[`uv`](https://docs.astral.sh/uv/) 及 Apple SwiftUI / AppKit。
- **开发说明：** 本项目由 **KBH** 在 AI 编程与代码审查工具（包括 Claude、GPT/Codex/Dot 与 Gemini）的协助下创建与维护。软件运行时的全部科学计算均在用户本机离线、确定性地执行。

全部 54 项锁定依赖的逐项许可证核查与上游声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 与 [`services/api/DEPENDENCIES.md`](services/api/DEPENDENCIES.md)。

---

## 许可证

- **OpenMolLab 源码（`MIT`）：** 本仓库中的 OpenMolLab 源代码按 **MIT License** 开源，详见根目录 [`LICENSE`](LICENSE)。
- **可选引擎 `primer3-py`（`GPL-2.0-or-later`）：** `primer3-py` 仅为可选计算引擎（`[project.optional-dependencies.engines]` / `--extra engines`），其全部导入与调用严格收敛于 [`services/api/openmollab/thermo.py`](services/api/openmollab/thermo.py)。不安装 `--extra engines` 时（`uv sync --locked --python 3.13`），核心环境仅包含宽松许可依赖，非 Primer3 功能与 >60 bp 全链 Zuker 折叠均可正常运行，调用 Primer3 相关功能会返回清晰的 `503 PRIMER3_UNAVAILABLE` 提示。
- **包含 `primer3-py` 的打包发行版（`GPL-3.0-or-later`）：** 通过 `apps/macos/build.sh` 与 `tools/build-dmg.sh` 构建并打包了 `primer3-py` 的独立 macOS `.app` / `.dmg` 发行版，因同时包含 `Apache-2.0` 运行时依赖与 `GPL-2.0-or-later` 的 `primer3-py`，**整体按 GNU GPL-3.0-or-later 许可证分发**。DMG 镜像内随附完整的 [`docs/licenses/GPL-3.0.txt`](docs/licenses/GPL-3.0.txt)（`LICENSE-GPL-3.0.txt`）、`LICENSE-MIT-SOURCE.txt`、双语 `LICENSE-DISTRIBUTION-NOTICE.txt`（含 `primer3-py` 源码地址 <https://github.com/libnano/primer3-py>）及 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 科研免责声明

OpenMolLab **仅限科研使用（Research Use Only, RUO）**，不得用于临床、诊断或治疗决策。切勿将湿实验原件、项目数据库、报告、会话令牌或构建生成的 `.app`/`.dmg` 提交至公开代码库。
