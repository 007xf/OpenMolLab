# Claude Code / Codex：OpenMolLab 命令行

同一套命令适用于任意能调用本机命令行的代理。无需 MCP、代理 API 密钥或数据库令牌。输出是 JSON；输入路径由操作者明确提供，没有网络访问，不会自动遍历工作区。会话是否把命令输出发送给模型，由你使用的代理产品、设置和权限控制，不由 OpenMolLab 控制。

## 从 Mac 客户端交接

1. 打开项目 →「已有数据质控」→「Sanger / qPCR 实验与归档」。
2. 选「导出给 AI」，勾选要交接的记录或当前分析，选择保存位置。
3. 让代理调用 `./tools/openmollab-ai list /path/to/export`，再用 `read`、`review` 或 `compare`。也可以把 `README.md` 和 `measurements.json` 作为明确选中的附件交给 AI。CSV 是人方便核对的摘要，不替代 JSON。

交接包不含原始 AB1、碱基序列、归档标签和数据库，但保留样本/测定项/孔号，分享前应检查是否含识别信息。同步目录仍会按其同步设置工作。空值是未知或未计算，不是 0；比较结果不是显著性检验或自动实验判定。

## 让代理直接分析测量文件

先按主 README 安装锁定环境。以下是从仓库根目录运行的**合成数据**示例，命令不会启动应用或后端服务：

```sh
CLI="$PWD/tools/openmollab-ai"
API="$PWD/services/api"
OUT="$(mktemp -d)"
uv run --project "$API" python "$CLI" analyze qpcr examples/qpcr-batch-a.json --record-id A > "$OUT/a.json"
uv run --project "$API" python "$CLI" analyze qpcr examples/qpcr-batch-b.json --record-id B > "$OUT/b.json"
"$CLI" combine "$OUT/a.json" "$OUT/b.json" > "$OUT/both.json"
"$CLI" review "$OUT/both.json" A
"$CLI" compare "$OUT/both.json" A B
```

`analyze` 类型是 `sanger`（AB1）、`qpcr`（已测 Cq JSON）或 `melt`（已测温度和荧光 JSON）。输出的 Sanger 摘要不含碱基或波形；四通道峰图和当前参考区间比对在客户端查看。qPCR 只在参数与方法匹配且无阻断理由时计算相对指标差值；熔解峰并排显示，不假定峰一一对应。

## 让代理准备项目修改

当前项目选「数据 → 导出项目上下文给 AI」。代理可用：

```sh
./tools/openmollab-ai draft-project /path/to/openmollab-project-context.json \
  --name '批次复核' --description '待人工复核对照与缺失值' > change.json
```

在原项目选「数据 → 审核并应用 AI 草稿」，检查预览后应用。只允许改名称和说明，项目标识或版本不匹配时拒绝，不能归档项目、修改序列或直接写数据库。公开资料由代理独立查找；不要把本地测量数据、项目说明或样本名自动放入搜索查询。

## 自由序列设计与分子克隆（0.7.0+）

AI 代理不再局限于内置参考转录本，可通过 `tools/openmollab-local`（支持直连共享项目工作区）或 `tools/openmollab-ai`（纯离线单次计算）对**任意线性/环状 DNA 或 cDNA 序列**调用本地确定性引擎：

```sh
# 查看完整自由设计能力清单
tools/openmollab-local design-contract
uv run --project "$PWD/services/api" --extra engines python "$PWD/tools/openmollab-ai" capabilities

# 对任意序列设计引物（支持常规 PCR、qPCR、TaqMan 探针、跨外显子接头、克隆 5' 接头、固定引物、环状跨原点）
tools/openmollab-local design-primers --sequence "ATGGCTAGC..." --profile short-qpcr-v1 --probe \
  --tail-f CCGGAATTC --tail-r CGCGGATCC --project-name "AI 设计" --out-dir ./primer-report

# 自由热力学、环状/错配 PCR 模拟、ORF 查找、REBASE 酶切与虚拟电泳
tools/openmollab-local thermo --forward ACGT... --reverse TGCA...
tools/openmollab-local pcr --fasta plasmid.fa --topology circular --forward ... --reverse ... --max-mismatches 1
tools/openmollab-local orfs --fasta plasmid.fa --topology circular --min-aa 50
tools/openmollab-local restriction --fasta plasmid.fa --topology circular --unique --digest EcoRI --digest BamHI

# 分子克隆与序列工程：Gibson、Golden Gate、定点突变、密码子优化、模块化拼装、自定义 BLAST 建库与筛查
tools/openmollab-local gibson --part Vec=vec.fa --part Ins=ins.fa --project-name "Gibson" --construct-name "pConstruct"
tools/openmollab-local golden-gate --part Vec=vec.fa --part Ins=ins.fa --enzyme BsaI --mode seamless
tools/openmollab-local mutagenesis --fasta plasmid.fa --start 42 --end 45 --replacement GCG --cds 0:717
tools/openmollab-local codon-optimize --protein MASKGEELFT --host human --avoid-enzyme BsaI --avoid-enzyme EcoRI
tools/openmollab-local index-reference --dataset-id my-ref --name "My DB" --fasta ref.fa
tools/openmollab-local specificity --release-id <RELEASE_ID> --forward ... --reverse ... --max-mismatches 1
```

仍保留 `design-reviewed` 固定演示命令用于回归测试。所有本地计算均不联网，结果明确标注为计算预测（`validation: untested`），不冒充湿实验验证结论。

## 本地标准 MCP Server（0.8.0+ / M4 全面扩展，JSON-RPC 2.0 over stdio）

OpenMolLab 内置零额外依赖的本地标准 MCP Server（`tools/openmollab-mcp` / `openmollab mcp`），完整支持 **MCP Tools、MCP Resources（只读工作区 URI）与 MCP Prompts（分子生物学 SOP 模板）**。完全离线运行，所有读写与 macOS 原生客户端实时共用同一 `--data-dir` 数据库。

### MCP Resources（只读 URI，1 个静态资源 + 9 个资源模板）

通过 `resources/list`、`resources/templates/list` 与 `resources/read` 暴露本地工作区的只读 JSON 视图（不会修改数据库，且保留 `validation: "untested"`）：

| 资源 URI / 模板 | 说明 |
| --- | --- |
| `openmollab://projects` | 当前工作区所有活跃项目列表（静态资源） |
| `openmollab://projects/{project_id}` | 单个项目元数据及序列/引物库/报告/实验归档计数 |
| `openmollab://projects/{project_id}/sequences` | 项目下全部活跃序列（最新修订摘要、拓扑、长度、SHA-256） |
| `openmollab://projects/{project_id}/primer-pairs` | 项目引物库（正反向寡核苷酸序列、标签与修订） |
| `openmollab://projects/{project_id}/reports` | 项目冻结 RUO 报告列表 |
| `openmollab://projects/{project_id}/plans` | 项目下持久化实验方案列表 |
| `openmollab://projects/{project_id}/plans/{plan_id}` | 指定实验方案的完整步骤、引物表、配液单与 To-Do 清单 |
| `openmollab://sequences/{sequence_id}` | 指定序列最新修订的完整碱基、特征注释与来源信息 |
| `openmollab://sequences/{sequence_id}/revisions/{revision}` | 指定序列的历史不可变修订版本 |
| `openmollab://reports/{report_id}` | 指定冻结报告的完整 JSON 摘要 |

### MCP Prompts（5 套内置分子生物学 SOP 模板）

通过 `prompts/list` 与 `prompts/get` 提供 5 套开箱即用的离线分子生物学标准操作流程模板（均支持传入 `project_id` / `sequence_id` 等参数）：

1. `pcr-primer-design-specificity` — **PCR 引物设计与特异性核验**（模板发夹避让 → 聚合酶缓冲液 Tm → Primer3 → 模拟 PCR → 本地 BLAST+ 特异性 → 湿实验预混）
2. `cloning-assembly-planning` — **分子克隆组装规划**（自动注释 → 酶切筛查 → Golden Gate Pryor 256×256 保真度 / Gibson 自适应 Tm / 双酶切同框校验 → 序列 Diff → 提案审阅）
3. `sanger-construct-verification` — **Sanger 测序验证构筑物**（AB1 质控与双峰杂合检测 → Mott 裁剪与多读段双向 ≥2× 覆盖拼接 → CDS 氨基酸效应 → CRISPR ICE/TIDE 反卷积）
4. `qpcr-qc-relative-quantification` — **qPCR 质控与相对定量**（Excel/RDML 预览 → 对照与多内参几何平均归一化 → 独立生物重复 Welch t / Mann-Whitney U / 95% CI → SG 熔解曲线与理论 Tm 对照）
5. `full-experiment-plan-protocol` — **完整实验方案编排与分发包**（端到端多模块编排 → 持久化至 `experiment_plans` → 分阶段 To-Do 清单 → 11 格式导出）

### AI 结构化实验设计提案审阅流（`openmollab.design-proposal/v1`）

AI 代理除修改项目元数据草稿（`openmollab.project-change/v1`）外，还可输出包含**推荐构筑物/修订、引物对与定点突变方案**的结构化实验设计提案 JSON（`schema: "openmollab.design-proposal/v1"`）：

- AI 可先调用只读 MCP 工具 `preview_design_proposal` 或 CLI `tools/openmollab-local preview-proposal proposal.json` 让 OpenMolLab 本地引擎独立计算**完整碱基与 CDS 蛋白 Diff、合成复杂度评分、Primer3 聚合酶 Tm 与二聚体 ΔG、突变引物**，生成确定性 `preview_sha256`（不写入数据库）；
- 研究人员在 macOS 客户端选择「**数据 → 审阅并批准 AI 实验设计提案…**」导入该 JSON，查看所有本地独立计算的 Diff 与热力学指标后，勾选人工复核确认并点击「批准并入库」，按 `validation: "untested"` 写入共享项目数据库（归档项目与过期指纹均自动拦截）。

### 一键配置片段

将 `/ABS/PATH/TO/OpenMolLab` 替换为本机 OpenMolLab 目录绝对路径（如需绑定特定工作区可调整 `--data-dir`）：

**Claude Code（CLI 或 `.mcp.json`）：**
```sh
claude mcp add openmollab -- /ABS/PATH/TO/OpenMolLab/tools/openmollab-mcp
```
或在项目根 `.mcp.json` 中写入：
```json
{
  "mcpServers": {
    "openmollab": {
      "command": "/ABS/PATH/TO/OpenMolLab/tools/openmollab-mcp",
      "args": []
    }
  }
}
```

**Codex（`~/.codex/config.toml`）：**
```toml
[mcp_servers.openmollab]
command = "/ABS/PATH/TO/OpenMolLab/tools/openmollab-mcp"
args = []
```

**Cursor（`.cursor/mcp.json` 或 `~/.cursor/mcp.json`）：**
```json
{
  "mcpServers": {
    "openmollab": {
      "command": "/ABS/PATH/TO/OpenMolLab/tools/openmollab-mcp",
      "args": []
    }
  }
}
```

**Antigravity / AGY（`mcp_config.json`）：**
```json
{
  "mcpServers": {
    "openmollab": {
      "command": "/ABS/PATH/TO/OpenMolLab/tools/openmollab-mcp",
      "args": []
    }
  }
}
```

> 若从源码虚拟环境运行而非 `.app` 内嵌运行时，可设置环境变量 `OPENMOLLAB_PYTHON=/path/to/venv/bin/python`，或直接调用 `uv run --project /ABS/PATH/TO/OpenMolLab/services/api --extra engines openmollab mcp --data-dir ~/.local/share/openmollab-dev-0.13`。

运行 `./tools/openmollab-ai capabilities` 获取可供代理选择的机器可读命令清单。标准曲线命令是 `standard-curve measured-levels.json`，只拟合已有浓度与 Cq 值，不做自动通过判定。

在开发版，`inspect-project-package file.omlp` 可检查指定源项目包的摘要和引用，并仅返回项目名称、说明、条目计数与校验和，不输出序列。它需要与开发版对应的运行环境，不会导入文件。

开发版也支持按清单处理已有测量。下面以合成数据为例：

```sh
uv run --project "$PWD/services/api" python "$PWD/tools/openmollab-ai" analyze-batch examples/measurement-batch.json --input-dir examples
```

清单最多 20 个任务，每项包含 `id`、`kind`（`sanger`、`qpcr`、`melt`）和该目录下的相对 `file`。绝对路径、目录逃逸和指向外部的符号链接不会被读取；失败项用 `--only ID` 重试。批量成功和部分成功输出可供 `list`、`review`、`compare` 继续读取。不自动写实验结论或项目。

## 里程碑 M6 扩展工具（全质粒长读长核验、通用引物与载体预置、异构体特异 RT-PCR）

- **全质粒 Nanopore / Plasmidsaurus 核验**：
  - CLI：`tools/openmollab-local verify-plasmid --project <PID> --sequence-id <SID> --consensus consensus.fastq --out-dir /tmp/wp-out`
  - 不可变归档（`kind='whole_plasmid'`，可嵌入冻结报告）：`tools/openmollab-local archive-plasmid-verification --project <PID> --sequence-id <SID> --consensus consensus.fastq --label "Nanopore Clone1"`
  - MCP 工具：`verify_whole_plasmid`、`archive_whole_plasmid`
- **通用测序引物库与经典载体预置**：
  - CLI：`tools/openmollab-local universal-primers`（列出 21 条标准通用引物）、`tools/openmollab-local universal-primers --match --project <PID> --sequence-id <SID>`（一键匹配可用唯一引物与预测读长覆盖）、`tools/openmollab-local preset-vectors [--import-vector puc19 --project <PID>]`
  - MCP 工具：`list_universal_primers`、`match_universal_primers`、`list_preset_vectors`、`import_preset_vector`
- **转录本异构体特异性 RT-PCR（双模式）**：
  - CLI：`tools/openmollab-local isoform-rt-pcr --mode specific --target-index 0 --isoform IsoA=isoA.fa --isoform IsoB=isoB.fa` 或 `--mode discriminating --min-diff 50 --isoform ...`
  - MCP 工具：`design_isoform_rt_pcr`（自动识别目标独有外显子/剪接接头并做全异构体交叉扩增校验，区分模式额外输出虚拟琼脂糖凝胶迁移 `Rf` 与 100 bp Ladder 对照）

## 里程碑 M7 扩展工具（表观遗传学 BSP/MSP、等温扩增 LAMP/RPA 与 RNA 表达调控）

- **CpG 岛识别与亚硫酸氢盐 PCR（BSP / MSP）**：
  - CLI：`tools/openmollab-local cpg-islands --fasta promoter.fa [--convert]`、`tools/openmollab-local bisulfite-primers --fasta promoter.fa --mode bsp|msp [--out-dir /tmp/bs]`
  - MCP 工具：`detect_cpg_islands`、`bisulfite_convert`、`design_bisulfite_primers`
- **等温扩增引物设计（LAMP / RPA）**：
  - CLI：`tools/openmollab-local lamp-primers --fasta target.fa [--no-loops] [--linker TTTT]`、`tools/openmollab-local rpa-primers --fasta target.fa [--no-exo-probe]`
  - MCP 工具：`design_lamp_primers`、`design_rpa_primers`（30–35 nt 长引物与 46–52 nt 内部 exo 探针）
- **RNA 表达调控与核酸设计（RBS / Kozak / IVT mRNA QC / siRNA & shRNA）**：
  - CLI：`tools/openmollab-local rna-initiation --sequence ... --mode both|rbs|kozak`、`tools/openmollab-local ivt-mrna-qc --fasta template.fa`、`tools/openmollab-local sirna-design --fasta gene.fa [--release-id <RID>] [--vector plko1_agei_ecori]`
  - MCP 工具：`evaluate_translation_initiation`、`qc_ivt_mrna_template`、`design_sirna_shrna`（Reynolds + Ui-Tei + 5′ 热力学不对称性 + 本地 BLAST+ 脱靶筛查 + pLKO.1/pSUPER 退火克隆寡核苷酸对）

## 里程碑 M8 扩展工具（真实凝胶测算、实验台计算器、本地自动热备与加密 `.omlp`）

- **真实电泳凝胶条带测算**：
  - CLI：`tools/openmollab-local gel-size --ladders`、`tools/openmollab-local gel-size --marker 120:3000 --marker 220:1000 --marker 310:500 --sample S1:200:PCR --expected 1200 --out-dir /tmp/gel`
  - MCP 工具：`list_gel_ladders`、`size_gel_bands`
- **日常实验台高频计算器合集**：
  - CLI：`bench-solution`（$m=C\cdot V\cdot MW$ / $C_1V_1=C_2V_2$ / 梯度稀释）、`bench-nanodrop`（定量/纯度/拷贝数）、`bench-culture`（$OD_{600}$ 稀释 / 转化效率 $\text{CFU}/\mu\text{g}$）、`bench-centrifuge`（RPM ↔ RCF）、`bench-buffer`（12 种标准缓冲液缩放）
  - MCP 工具：`calculate_solution`、`calculate_nanodrop`、`calculate_culture`、`calculate_centrifuge`、`scale_standard_buffer`
- **本地自动热备与可选口令加密 `.omlp`**：
  - CLI：`tools/openmollab-local hot-backup --run --keep 5` / `--list` / `--restore <BACKUP_DIR> --dest <NEW_DIR>`；`tools/openmollab-local package-crypto --encrypt in.omlp --out enc.omlp --passphrase ...` / `--decrypt`
  - HTTP 环境变量：`OPENMOLLAB_AUTO_BACKUP_INTERVAL_MIN`（自动热备周期分钟数）、`OPENMOLLAB_AUTO_BACKUP_KEEP`（轮转保留份数，默认 5）；项目包导出/导入支持可选 `X-OpenMolLab-Package-Passphrase` 头（`scrypt` + `AES-256-GCM` 认证加密）
  - MCP 工具：`list_hot_backups`、`run_hot_backup`、`encrypt_project_package`、`decrypt_project_package`
- **端到端分子生物学自动流水线（Pipelines）**：
  - HTTP API：`GET /api/v1/pipelines`、`POST /api/v1/pipelines/gene-to-plasmid`、`POST /api/v1/pipelines/mutagenesis-to-verify`、`POST /api/v1/pipelines/qpcr-assay-to-qc`
  - CLI：`tools/openmollab-local pipeline list` 与 `tools/openmollab-local pipeline {gene-to-plasmid|mutagenesis-to-verify|qpcr-assay-to-qc} --spec SPEC.json [--project-name "项目名" --save-plan] [--out-dir DIR]`（同步导出 `pipeline-report.json`、`pipeline-report.html`、`primers.csv` 与 `construct.fasta`）
  - 自动化脚本可加 `--fail-on-blocked`。当 `overall_status=failed` 或 `execution_readiness=blocked_requires_action` 时，CLI 输出完整 JSON 后以退出码 4 结束。显式请求的草案和报告按常规流程保存。MCP 调用方可读取相同的两个业务字段。
  - MCP 工具：`run_pipeline`（支持 `pipeline` + `params` + `save_as_plan` 及本地文件快捷路径参数）

## 全模块 CLI 控制与持久化实验方案（Experiment Plans，0.13.0+）

AI 代理可通过命令行（`tools/openmollab-local`）或 MCP（`tools/openmollab-mcp`）100% 离线调用 OpenMolLab 的**全部**生物信息与湿实验计算模块，并将整套端到端方案直接写入共享本地 SQLite 工作区（`experiment_plans` 表）。用户打开 `OpenMolLab.app`（按 `⌘5` 或点击顶部「实验方案」）即可立即浏览完整步骤、引物订购/复溶表、PCR/组装/缓冲液配液单、热循环程序与孔板图，并一键导出多种分发格式。

### 1. 用 CLI / AI 一键编排完整实验方案并导出分发包

```sh
# 查看全部 41 个可编排模块动作与 11 种导出格式
tools/openmollab-local plan actions

# 按声明式 JSON 配方离线运行多模块（支持跨步 "$ref" 引用与自动汇总前面步骤的全部引物做复溶计算）
# 自动创建项目并将载体/构筑物与完整实验方案写入共享数据库
tools/openmollab-local plan compose \
  --project-name "His-eGFP 克隆与配液" \
  --spec protocol-recipe.json

# 或直接把标准自动流水线保存为可浏览/可分发的实验方案
tools/openmollab-local plan from-pipeline \
  --project-name "pET28a-eGFP" \
  --pipeline gene-to-plasmid \
  --spec gene-spec.json

# 查看项目内所有实验方案与详情
tools/openmollab-local plan list --project <PROJECT_ID>
tools/openmollab-local plan get --project <PROJECT_ID> --plan-id <PLAN_ID>

# 一键导出为各种分发格式（共 11 种：zip / html / markdown / json / oligos_csv / reagents_csv / plate_csv / opentrons_csv / todo_html / todo_markdown / todo_csv）
tools/openmollab-local plan export --project <PROJECT_ID> --plan-id <PLAN_ID> --format zip --out ./protocol-pack.zip
tools/openmollab-local plan export --project <PROJECT_ID> --plan-id <PLAN_ID> --format html --out ./protocol.html
tools/openmollab-local plan export --project <PROJECT_ID> --plan-id <PLAN_ID> --format markdown --out ./protocol.md
tools/openmollab-local plan export --project <PROJECT_ID> --plan-id <PLAN_ID> --format oligos_csv --out ./oligos.csv
tools/openmollab-local plan export --project <PROJECT_ID> --plan-id <PLAN_ID> --format reagents_csv --out ./reagents.csv
```

其中 `--format zip` 生成带 `MANIFEST.json`（逐文件 SHA-256 校验和）的**完整分发压缩包**，内置：`README.txt`、可打印 `protocol.html`、`protocol.md`、`protocol.json`、`oligos.csv`、`reagents.csv`、`plate_layout.csv` / `plate_opentrons.csv` / `plate_map.svg` 与全部关联构筑物的 `sequences/*.fasta` 和 `sequences/*.gb`。

### 2. 新增单模块 CLI 补全命令

```sh
# 项目引物库管理（列表、保存自定义引物对、导出订购 CSV）
tools/openmollab-local primer-pairs list --project <PID>
tools/openmollab-local primer-pairs save --project <PID> --name "eGFP_qPCR" --forward ... --reverse ... --tag qpcr
tools/openmollab-local primer-pairs export-csv --project <PID> --out ./primers.csv

# 单条 Sanger .ab1 质控/双峰检测与可选参考对齐
tools/openmollab-local sanger-trace --ab1 clone1.ab1 --project <PID> --sequence-id <SID>

# 已测 qPCR JSON 直接质控与多内参 ΔΔCt / 组间统计
tools/openmollab-local qpcr-analyze --spec examples/qpcr-batch-a.json

# 本地离线环境检查与持久化 BLAST+ 路径配置
tools/openmollab-local environment
tools/openmollab-local environment --set-blast-dir "$HOME/.local/share/openmollab-tools/blast-2.17.0/bin"
```

### 3. MCP 新增工具、资源与 SOP 模板（总计 104 工具 + 1 静态资源 + 9 模板 + 5 Prompts）

LinRegPCR、LIMS 预览及打包、ELISA、dPCR、凝胶原图、FASTQ 质控与比对、RNA-seq 基因计数与 BAM、转录本定量、样本计数合并、bulk RNA-seq 差异表达与批次模型、单细胞 UMI 与自动液滴分析、质控和表达统计及归档工具的调用参数见[终端工作流](AGENT-WORKFLOW.md)。序列导出与比对入口分别是 `export_sequence` 和 `align_sequences`。

- **MCP 工具**：`list_experiment_plans`、`get_experiment_plan`、`compose_experiment_plan`、`save_pipeline_as_plan`、`export_experiment_plan`、`update_plan_todo`、`optimize_manual_primer`
- **MCP Resources**：`openmollab://projects/{project_id}/plans`、`openmollab://projects/{project_id}/plans/{plan_id}`
- **MCP Prompt**：`full-experiment-plan-protocol`（引导 AI 编排全流程设计+湿实验方案并导出分发包）
