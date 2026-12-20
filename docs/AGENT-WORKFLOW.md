# One local workflow, two interfaces

For tool discovery without workspace access, open **⌘7 → CLI and MCP** in OpenMolLab 0.6.0 or later. Copy the read-only configuration, or run `/Applications/OpenMolLab.app/Contents/Resources/bin/openmollab-mcp --compact`. Use the full MCP server only when the client should work with project data. See the [bilingual catalog and reference guide](TOOLUNIVERSE.md) for local ToolUniverse files, optional preselected bibliography, CLI examples and Python integration.

OpenMolLab is a Mac application first. The local API and CLI use the same project store and evidence, so a person can open and review the result without rerunning the work. Both **free deterministic sequence design** (Primer3, thermodynamics, in-silico PCR, ORFs, restriction digest, Gibson, Golden Gate, mutagenesis, codon optimization, custom BLAST+ indexing) and **existing measurement QC** run completely locally and offline, and never claim experimental validation.

## Free sequence design from Claude Code, Codex, AGY or another local agent

Inspect the free sequence design contract and run any deterministic tool locally without Computer Use:

```sh
tools/openmollab-local design-contract
tools/openmollab-local design-primers --fasta ./my_plasmid.fa --topology circular \
  --profile short-qpcr-v1 --probe --project-name "AI Plasmid Primers" --out-dir ./primer-out
tools/openmollab-local gibson --part Vec=vector.fa --part Insert=gene.fa \
  --project-name "Gibson Build" --construct-name "pBuild" --out-dir ./gibson-out
tools/openmollab-local codon-optimize --protein MASKGEELFT --host ecoli --avoid-enzyme BsaI \
  --project-name "Opt Build" --construct-name "GFP_opt"
tools/openmollab-local index-reference --dataset-id my-ref --name "My FASTA DB" --fasta ./ref.fa
tools/openmollab-local specificity --release-id <RELEASE_ID> --forward <F> --reverse <R> --max-mismatches 1
```

Other free sequence design commands: `thermo`, `pcr`, `orfs`, `restriction`, `golden-gate`, `mutagenesis`, `compose`. Passing `--save-project <PROJECT_ID>` or `--project-name <NAME>` saves designed sequences, constructs, and primer pairs directly into the shared local OpenMolLab workspace so the researcher can immediately inspect, visualize, and verify them in the native macOS app.

## Measurement QC workflow from Claude Code, Codex or another local agent

Ask the agent: “Use OpenMolLab CLI in this project to run a complete QC and archive workflow for this local file, then give me the result to review. Do not use Computer Use or send the source anywhere.”

With OpenMolLab 0.6.0 installed as `/Applications/OpenMolLab.app` or built as `OpenMolLab.app` in the project folder:

```sh
tools/openmollab-local workflow-contract
tools/openmollab-local workflow /path/to/samples.zip --project-name "QC review" --out-dir ./qc-output
```

The output directory must not exist. The CLI can start and shut down its own loopback service when the Mac app is closed, or use the one already open in the same workspace. Reuse a project with `--project <id>` only when requested. Known inputs: measured qPCR JSON, AB1, flat laboratory ZIP, Excel with an explicit column mapping, RDML with explicit run and control selection. See `surface` for callable local API routes and `call` to use them, with JSON, multipart or byte input. Native dialogs are not remote-controlled. Project and workspace are local; no remote API origin is accepted by `call`.

A completed workflow writes `REPORT.md`, `result.json`, and, where within budget, a `.omlp` package. Open the results from **数据 → 打开 AI 流程验收结果** to find the matching project and evidence on the Mac. A result is a QC analysis, not a verdict.

## If conversion is needed

Exit 3 and `needs_conversion` mean no archive was created. Read the generated `conversion-prompt.md` locally. If the supplied file is an acquired qPCR export with unambiguous fields, stage a qPCR JSON without changing or guessing values, and resume:

```sh
tools/openmollab-local workflow /path/to/unknown.vendor --project-name "QC review" \
  --converted ./converted.json --allow-ai-converted --expect-source-sha256 <initial-hash> \
  --out-dir ./qc-output-complete
```

Use automatic continuation only if the owner's task authorizes it, and report the machine-generated conversion as unverified against the source. If format cannot be decoded or source values or controls cannot be mapped, do not fill them in. Keep legacy originals; converted archive carries the normalized version and the source digest, not the original spreadsheet or vendor binary. Do not use external conversion sites or send the source elsewhere. The interactive Mac import instead previews a conversion before committing.

## Formats and connectors

- Open XML Excel: values-only .xlsx with sheet/header settings, columns for well/sample/assay/Cq and optional role. Selected formulas are rejected, even if a cached value exists. No macros/links or legacy .xls.
- RDML 1.2–1.4: measured qPCR Cq, explicitly selected by experiment and run; can list selections with `rdml-runs`. No proprietary binaries or digital-PCR partitions.
- LIMS: `lims-fetch --port PORT --batch BATCH --out lims-preview.json` uses a compatible read-only localhost bridge. `lims-package lims-preview.json --confirm HASH --out lab.zip` creates a local archive, then use the same `workflow` command. This bridge has not been connected to the user's production LIMS.
- The separate `openmollab.elab_read` tool implements single-experiment read-only eLabFTW metadata for explicitly configured HTTPS and reviewed connection settings; no real instance has been contacted. It is not a generic lab data converter and does not retrieve attachments or edit experiments.

### 本机只读 LIMS 桥接与现场验收

CLI 的 `lims-fetch` 和 MCP 的 `fetch_lims_preview` 接收本机端口与批次号。保存预览时会返回标准化批次的 SHA-256 和记录数。核对预览后，将该摘要交给 `lims-package` 或 MCP 的 `package_lims_preview`。生成的 ZIP 可以通过 `workflow` 或 `run_measurement_workflow` 归档。预览和 ZIP 均写入新文件，同一批次可以在两个入口之间交接。

现场确认需要系统方提供以下材料。

- 一个已部署且可读的本机桥接端口，能通过 `GET /openmollab/v1/measurements/<批次号>` 返回 `openmollab.lims-measurements/v1` 格式的 qPCR 读数。生产端点、供应商版本、字段映射及上游只读认证由桥接维护者配置。OpenMolLab 访问回环地址，验收报告只记录桥接版本和批次编号。
- 一批获准使用的脱敏读数，以及系统方独立导出的对照记录。双方逐项核对孔位、样本、测定项、Cq 与未检出值、对照角色、批次数和时间范围，再核对归档的输入和结果。需由系统所有者确认所读实例、字段单位及批次完整性。
- 真实酶标仪验收另需仪器型号、采集软件版本、原始导出、板图、标准品浓度及单位、空白孔和样品稀释倍数，以及同批次的仪器软件结果。已有原始导出可在本机复核，独立采集或跨设备一致性需能操作相应仪器。

### 扩增曲线、序列交换和 ELISA

- `linregpcr <RDML文件> --experiment <实验ID> --run <运行ID> --out <新TSV>` 使用本地内嵌的 RDML Consortium `rdmlpython` 1.7.2 分析 RDML 1.2/1.3 原始扩增曲线。先用 `rdml-runs` 核对编号。MCP 的 `analyze_linregpcr` 返回同一结果表。Cq、N0 和扩增效率来自 LinRegPCR，结果适用于选定运行的扩增曲线复核。相对表达需要可用的内参、校准样本和重复。参考 [论文及公开补充数据](https://doi.org/10.1186/s12859-021-04306-1)。
- `export-sequence --project <项目ID> --sequence-id <序列ID> --format snapgene --out <新.dna>` 写出所选修订。MCP `export_sequence` 以 Base64 返回同一二进制内容。特征需要同一链上的精确本地坐标。项目所保存的历史原文件仍可按原格式取回。
- `msa --molecule-type protein --seq <名称=序列> ... --out-dir <新目录>` 同时生成 aligned FASTA 和 Clustal 文件。DNA 使用默认模式。MCP `align_sequences` 可通过 `molecule_type` 和 `alignment_format` 返回对应文本，无本机 MAFFT/MUSCLE 时可使用内置渐进比对。
- `elisa <孔板.csv> --project-id <项目ID>` 运行 4PL 拟合并保存输入 CSV 和结果。省略项目 ID 可只计算。CSV 使用 `well,role,sample,concentration,od450,unit` 和可选 `dilution` 列。角色为 `standard`、`blank`、`sample`，提供单一浓度单位和至少五个标准浓度。选定项目的档案可通过 MCP `get_elisa_measurement` 和 App 归档历史读取，MCP `analyze_elisa` 接受同样的输入和可选项目 ID。模型报告残差和 R²。超出标定范围的样品保留原始测量，不返回外推浓度。

### 数字 PCR 分区和凝胶原图

- 数字 PCR 走 `dpcr <RDML路径> [--experiment ID --run ID --assay ID] [--project-id 项目ID]` 或 MCP `analyze_dpcr`。支持 RDML 1.3/1.4 的预分类分区计数。若有多个实验、运行或测定项，传入确切 ID。带端点 TSV 的标准 RDML ZIP 会校对分区评分和报告计数。每个反应独立使用有效阴性比例和声明的 nL 分区体积，输出反应液 copies/µL 与双侧 95% 精确区间。饱和反应的点估计为空。原始荧光不代入自行推断的阈值。区间仅覆盖分区计数误差。 [dMIQE 2020](https://doi.org/10.1093/clinchem/hvaa125) · [RDML 1.4 规范](https://github.com/RDML-consortium/rdml-schema/blob/main/RDML_v1_4_CR.xsd)
- 凝胶识别走 `gel-image <PNG/JPEG/TIFF路径> [--options 设置.json] [--project-id 项目ID]` 或 MCP `analyze_gel_image`。自动找竖直泳道及光学峰，默认亮条带，暗条带设 `"polarity":"dark"`。图上坐标为方向校正后从 0 起的像素坐标。可传 `roi`（`left,top,right,bottom`）、`expected_lanes` 或从左到右的 `lane_ranges`（`left,right,label`）供核对。提供从 1 起的 `ladder_lane`，以及按从上到下严格递减的 `ladder_bands_bp` 或 `ladder_preset`，才会计算梯度范围内的大小。复杂背景、条带重叠、泳道间距异常或梯度不符时返回 `needs_review`，可调整 ROI 或泳道范围，也可以用人工坐标入口 `gel-size`。 [ImageJ 凝胶分析说明](https://imagej.net/ij/docs/menus/analyze.html)
- 建议先只传原件和分析选项查看结果，再指定项目归档。归档保存原文件字节、分析选项、摘要和冻结结果。复送相同项目、原件、设置和标签会复用该记录。用 `measurement-evidence <项目ID> <记录ID> --export-input <新文件>` 或 MCP `get_measurement_evidence` 的 `output_input_path` 逐字节取回原件。超出便携项目包预算时，可用完整工作区备份取回。

### FASTQ 与单细胞基础质控

- `fastq-qc <reads.fq.gz> [--mate <reads2.fq.gz>] [--phred-offset 33|64] [--out-dir 新目录] [--project-id 项目ID]`，MCP 对应 `analyze_fastq_qc`。支持普通和 gzip FASTQ。默认 Phred+33，旧格式可明确指定 +64。双端输入按顺序核对身份及可用的 mate 标记。输出读数、碱基数、读长摘要、GC、质量直方图、Q20/Q30、逐周期均值与 Q30。默认报告前 500 周期，最多 2000，整文件统计始终覆盖全部读段。每个源文件最多 64 GiB，展开最多 256 GiB，单条读段最多 100 万碱基。该工作流覆盖基础读段质控。
- `single-cell-qc <matrix.mtx.gz 或 10x-MEX.zip> [--features features.tsv.gz --barcodes barcodes.tsv.gz] [--orientation features_by_cells|cells_by_features] [--mitochondrial-prefix MT-] [--out-dir 新目录] [--project-id 项目ID]`，MCP 对应 `analyze_single_cell_qc`。Matrix Market 需使用 `coordinate integer general` 非负计数。默认按 10x MEX 的特征行、条码列解释。无标签时保留一基索引。有 Feature Type 时用 Gene Expression 及无类型行计算表达计数，显式前缀匹配线粒体特征。输出每个条码的总计数、检出特征数及可计算的线粒体比例，以及各特征的计数和检出细胞数。零计数保留。支持每轴 50,000、200 万条坐标，源文件合计至多 32 MiB、展开至多 64 MiB。AnnData、Loom 和 10x HDF5 可先在本机导出计数矩阵。 [10x MEX 格式](https://www.10xgenomics.com/support/software/cell-ranger/latest/analysis/outputs/cr-outputs-mex-matrices) · [Scanpy 基础质控指标](https://scanpy.readthedocs.io/en/1.11.x/generated/scanpy.pp.calculate_qc_metrics.html)
- 指定项目 ID 会保存冻结结果。FASTQ 归档的输入是包含文件名、大小和 SHA-256 的清单。矩阵归档保存原矩阵和标签文件字节，分开输入会装入 ZIP。两类报告均可通过 `measurement-evidence <项目ID> <记录ID> --export-report <新目录>` 或 MCP `get_measurement_evidence` 的 `output_report_dir` 再导出。FASTQ 生成 `report.json`、`reads.csv` 和 `cycles.csv`。单细胞生成 `report.json`、`cells.csv` 和 `features.csv`。超出便携项目包预算时可用完整工作区备份，冻结报告本身上限 12 MiB。

### FASTQ 比对计数与单细胞下游分析

```sh
tools/openmollab-local fastq-align reads1.fq.gz --mate reads2.fq.gz \
  --reference reference.fa --features markers.bed --project-id "$PROJECT_ID" --out-dir ./alignment-report
tools/openmollab-local single-cell-analyze matrix.mtx.gz --features features.tsv.gz --barcodes barcodes.tsv.gz \
  --min-counts 10 --min-features 3 --mitochondrial-prefix MT- --max-mito-pct 20 \
  --min-cells-per-feature 2 --target-sum 10000 --n-components 10 --n-clusters 3 \
  --project-id "$PROJECT_ID" --out-dir ./cell-analysis
```

- `fastq-align` 对应 MCP `align_fastq`。内置 minimap2 2.30 `sr` 做连续短读段比对。`--mate` 可省略。默认最低 MAPQ 为 20，读段比对覆盖率至少 80%。双端片段需要两端在同一 contig、相向且片段跨度在 `--max-fragment-bases` 内，默认 1,000 bp。每个通过的片段计一次。可选 BED 使用零基半开区间，按实际比对碱基重叠做非链特异计数，同时命中多个特征的片段记为歧义。输出 `report.json`、`alignments.tsv`、`contig-counts.csv`、`feature-counts.csv`。`--max-alignment-rows` 控制逐读段明细，默认 10,000 行，上限 20,000 行，计数覆盖全部已处理的片段。每次最多 200 万片段，本地 FASTA 上限 128 MiB，BED 上限 16 MiB。项目归档保存结果及 FASTQ、FASTA、BED 的文件名、字节数和 SHA-256。剪接 RNA 比对及 BAM/CRAM 交接需另行处理。 [minimap2 Python 接口](https://pypi.org/project/mappy/2.30/)
- `single-cell-analyze` 对应 MCP `analyze_single_cell_downstream`，沿用基础质控的 Matrix Market 和 10x MEX 输入格式与大小限制。先按读数、检出特征、可选线粒体比例筛条码，再按检出细胞数筛基因。按各细胞保留计数缩放到 `--target-sum` 后做 `log1p`，执行中心化 PCA 和固定种子的 k-means。选择阈值和簇数时依据所用数据。输出 `report.json`、`cells.csv`、`features.csv`，以及存在可归一化数据时的 `normalized.mtx.gz`（细胞行、特征列，按两个表中一基 `analysis_index` 对齐）。过滤原因和 PCA、聚类状态保留在报告中，无法完成聚类时给出 `partial_analysis`，CLI 退出码为 3。项目归档保留原始矩阵、标签及冻结结果。细胞类型注释及差异表达分析另行处理。 [库大小归一化](https://scanpy.readthedocs.io/en/stable/api/generated/scanpy.pp.normalize_total.html) · [中心化 PCA](https://scanpy.readthedocs.io/en/stable/api/generated/scanpy.pp.pca.html)
- 两个流程都支持 `measurement-evidence --export-input`、`--export-report` 和 MCP `get_measurement_evidence` 再导出。便携项目包和完整工作区备份可转移归档。冻结报告上限为 12 MiB，便携包另有 6 MiB 明文包上限。

### RNA-seq 剪接比对与基因计数

```sh
tools/openmollab-local rna-seq reads1.fq.gz --mate reads2.fq.gz \
  --reference reference.fa.gz --annotation annotation.gtf --library-strand unstranded \
  --project-id "$PROJECT_ID" --out-dir ./rna-report
```

- MCP 使用 `analyze_rna_seq`。单端输入省略 `--mate`。本机 minimap2 `splice:sr` 做单轮短读段剪接比对。GTF 提供外显子与 `gene_id`，通过的片段按实际比对碱基与外显子重叠分配。重叠多个基因的片段单独报告。`--library-strand forward|reverse` 指 read 1 或单端读段的方向相对于转录本的一致或相反。双端分别比对，满足同 contig、相向和参考跨度阈值的唯一片段计一次。 [minimap2 2.30](https://github.com/lh3/minimap2/releases/tag/v2.30)
- 输出 `report.json`、`gene-counts.csv`、坐标排序的 `alignments.bam` 与对应的 `alignments.bam.csi`。每条输入读段保留一个主记录或未比对记录。CSI 用于按区间随机访问，支持单条序列上超过 512 MiB 的坐标。归档保存 BAM、CSI、冻结报告和 FASTQ、FASTA、GTF 的源文件 SHA-256，支持从 `measurement-evidence --export-report` 或 MCP `get_measurement_evidence` 一并取回。旧版无索引的归档可继续读出原 BAM。 [SAM/BAM 规范](https://samtools.github.io/hts-specs/SAMv1.pdf) · [CSI 规范](https://samtools.github.io/hts-specs/CSIv1.pdf)
- 本机 FASTA 及其展开上限均为 4 GiB。超过 512 MiB 展开大小时，包内 minimap2 用 512M 索引分块，并在所有分块间合并候选后计算比对质量。GTF 支持普通与 gzip，文件及展开各至多 2 GiB、400 万条外显子。同一 `gene_id` 的外显子应属于同一 contig 和链。工作区的 `rna-indexes` 缓存按参考内容摘要及引擎参数对应索引，命令结果 `reference_index.status` 显示 `built` 或 `hit`。用 `--no-reference-cache` 或 MCP `no_reference_cache` 可跳过缓存。缓存可从原参考重建，工作区备份保留归档数据。
- 默认 CLI 和 MCP 流式生成、排序、导出和归档 BAM，保存失败时不留下新的完成记录。单份 FASTQ 上限 64 GiB、展开上限 256 GiB，运行需要足够的临时及目标磁盘空间，CSI 上限 64 MiB。大归档用完整工作区备份，便携 `.omlp` 总上限 6 MiB。可用 `measurement-evidence --export-report` 或本机 `call GET <BAM归档路径> --out <新文件>` 流式取回 BAM。 [minimap2 分块选项](https://lh3.github.io/minimap2/minimap2.html)

### RNA-seq 转录本定量与多样本计数合并

```sh
tools/openmollab-local rna-transcript-quant reads.fastq.gz \
  --transcriptome transcripts.fa.gz --transcript-map transcript-to-gene.tsv \
  --project-id "$PROJECT_ID" --out-dir ./sample-a --summary-only
tools/openmollab-local rna-count-merge samples.json \
  --project-id "$PROJECT_ID" --out-dir ./rna-count-tables --summary-only
```

- MCP 工具分别为 `quantify_rna_transcripts` 和 `merge_rna_counts`，支持 `summary_only`。转录本定量读取成熟转录本 FASTA、含 `transcript_id`、`gene_id` 和可选 `gene_name` 的 TSV 及单端或双端 FASTQ。用兼容转录本集合和 EM 分配歧义片段，输出有效长度、小数估计片段数、TPM、唯一片段数和分辨能力提示。单端默认以有效读长估计平均片段长度，也可显式给定 `--mean-fragment-length`。结果以本机简化模型计算，未建模 GC、序列或位置偏差。 [Salmon 原论文的兼容集合和偏差模型](https://pmc.ncbi.nlm.nih.gov/articles/PMC5600148/)
- `samples.json` 形如 `{"samples":[{"sample_id":"sample-a","report_file":"sample-a/report.json"},{"sample_id":"sample-b","report_file":"sample-b/report.json"}]}`，相对路径从清单所在目录解析。可合并兼容的转录本报告或兼容的基因组剪接计数报告，每次选择同一类。样本顺序沿用清单，参考及注释摘要、计数设置和特征经核对，缺失特征和部分完成结果会被拒绝。报告导出估计计数及有效长度矩阵，基因组剪接报告导出整数基因计数。 [tximport 关于计数与有效长度的说明](https://bioconductor.org/packages/release/bioc/vignettes/tximport/inst/doc/tximport.html)
- 定量输出 `transcript-quant.csv`、`gene-quant.csv` 与 JSON。合并输出 `gene-counts.csv`、`samples.csv`、JSON，合并转录本报告时还含 `transcript-counts.csv` 与 `transcript-effective-lengths.csv`。可从项目归档逐字节再导出，归档保留来源摘要和冻结结果。每份 RNA 表格报告或冻结结果的上限为 96 MiB，合并支持 2–128 个样本和最多 200 万个特征与样本计数值。大归档可用完整工作区备份。

### Bulk RNA-seq 差异表达与批次

```sh
tools/openmollab-local bulk-rna-de ./rna-count-tables/report.json \
  --metadata samples.tsv --test-condition treated --reference-condition control \
  --method negative-binomial --adjust-batch \
  --project-id "$PROJECT_ID" --out-dir ./bulk-de --summary-only
```

- MCP 使用 `analyze_bulk_rna_de`。输入为 `rna-count-merge` 的报告，支持基因组比对整数计数与转录本估计片段数。CSV 或 TSV 元数据用 `sample_id`、`condition`、可选 `batch`，样本标识与报告对应。启用批次模型后，条件和批次完全混杂会被拦截。独立样本默认每组至少三个，重复或残差自由度不足时保留可计算的结果。
- `--method negative-binomial` 用基因整数计数拟合带文库大小偏置项的负二项模型。设置 `--adjust-batch` 时在同一设计矩阵上估计批次与条件效应。输出收缩后的离散度、Wald 检验、区间和 BH 校正。转录本估计计数需显式设置 `--round-estimated-counts`，分析记录取整和有效长度偏置。 [负二项计数与离散度建模](https://doi.org/10.1186/S13059-014-0550-8) · [转录本有效长度校正](https://pmc.ncbi.nlm.nih.gov/articles/PMC4712774/)
- `--method ols` 是兼容既有分析的默认入口。在 `log2(归一化计数+0.5)` 上做最小二乘和 t 检验，保留转录本小数计数。两种模型都优先使用中位比值归一化，共有基因不足时按文库总深度缩放并记录原因。 [中位比值归一化](https://pmc.ncbi.nlm.nih.gov/articles/PMC3218662/)
- 导出差异表达、样本、设计及归一化 log 表达 CSV。批次可估计时另导出扣除中心化批次效应后的 log 表达矩阵，用于探索和可视化。归档保存输入摘要、样本设计和冻结结果，可使用 `measurement-evidence --export-report` 或 MCP `get_measurement_evidence` 重取。

### 单细胞 FASTQ 到 UMI 计数矩阵

```sh
tools/openmollab-local single-cell-umi R1.fastq.gz --mate R2.fastq.gz \
  --transcriptome transcripts.fa.gz --transcript-map transcript-to-gene.tsv \
  --barcode-whitelist whitelisted-barcodes.txt --barcode-length 16 --umi-length 12 \
  --project-id "$PROJECT_ID" --out-dir ./umi-report
tools/openmollab-local single-cell-qc ./umi-report/matrix.zip --out-dir ./umi-qc
```

- MCP 使用 `count_single_cell_umis`。R1 的开头依次是细胞条码和 UMI，R2 是 cDNA。参数长度应按文库设置，默认 16 和 12。条码白名单每行一个精确 ACGT 条码，转录本映射为 `transcript_id`、`gene_id` 和可选 `gene_name` 的 TSV。R2 比对到本机成熟转录本参考。多个兼容转录本属于同一基因时可归入该基因，跨基因歧义不计入。用 SQLite 在磁盘上按条码、基因和 UMI 去重。
- 输出基因行、条码列的稀疏整数 MEX 与分项报告，包括 `matrix.mtx.gz`、`features.tsv.gz`、`barcodes.tsv.gz` 和 `matrix.zip`。归档保留 MEX、冻结报告和五个输入的 SHA-256 清单。内置 QC 可直接读取符合其规模限制的矩阵。无通过分子时仍导出空结果，CLI 返回 3。参考限成熟转录本。 [10x MEX 说明](https://www.10xgenomics.com/support/software/cell-ranger/latest/analysis/outputs/cr-outputs-mex-matrices)
- `--barcode-correction hamming1 --max-correction-phred 20` 可启用条码纠错。仅将一个错配、唯一白名单邻居且错配碱基满足质量上限的条码修正，并统计歧义邻居和高质量错配。MCP 用相同参数的下划线形式。UMI 按修正后的条码、基因与精确标签去重。 [Cell Ranger 条码质量建模与识别说明](https://www.10xgenomics.com/support/cn/software/cell-ranger/9.0/algorithms-overview/cr-gex-algorithm)
- `--cell-min-umis` 显式设置被识别为细胞的最少 UMI 数。手动环境 RNA 校正使用 `--ambient-fraction` 和低于细胞阈值的 `--background-max-umis`。程序从低 UMI 条码合并背景表达，以给定污染比例做上限约束的整数扣减。默认要求至少 3 个背景条码和 10 个背景 UMI，可用 `--min-background-barcodes` 和 `--min-background-umis` 修改。背景不足或无识别细胞时输出部分结果。
- `matrix.zip` 保存细胞识别和环境扣减前的观测矩阵，含已启用的条码纠错。伴随的 `droplet-analysis.zip` 含细胞识别表、识别后 MEX，背景证据足够时也含环境 RNA 谱和校正 MEX。两份 ZIP 可从归档取回，识别后和校正后的 MEX 可交给已有单细胞质控。
- `--auto-cell-calling` 从条码总 UMI 的秩序列寻找有支持的深度分界。分界不明确时给出部分结果并保留观测矩阵。低 RNA 细胞和背景深度重叠时可能漏检。 [EmptyDrops 对深度分界的讨论](https://pmc.ncbi.nlm.nih.gov/articles/PMC6431044/)
- `--auto-ambient --ambient-marker-gene GENE_ID` 通过低深度背景和细胞群中的阴性标记占比估计污染率。可重复提供确定在细胞中应无内源表达的标记基因，用 `--background-max-umis` 指定背景上限。结果报告比例和采样区间。缺少阴性标记、背景证据不足或估计超出支持范围时保留已完成结果。 [空液滴与阴性标记模型](https://pmc.ncbi.nlm.nih.gov/articles/PMC7763177/)
- `--marker-free-ambient` 使用低深度背景和样本内表达群自动推断环境 RNA 比例。表达分群和比例估计使用分开的证据，结果保留留出校验与区间。分群、背景或估计一致性不足时保留观测和识别矩阵，报告部分完成。该入口可与显式细胞阈值或自动细胞识别联合使用。 [基于表达群的环境 RNA 建模](https://pmc.ncbi.nlm.nih.gov/articles/PMC7763177/)
- `--detect-doublets` 在识别矩阵上用模拟混合及近邻比较报告候选细胞，`--expected-doublet-rate` 可传入预期比例作为评分先验。候选保留在矩阵中，`doublet-scores.csv` 随派生 ZIP 归档。表达相近的同型混合仍可能漏检。MCP 使用同名下划线参数，阴性标记由 `ambient_marker_genes` 列表传入。 [Scrublet 模拟混合方法](https://pmc.ncbi.nlm.nih.gov/articles/PMC6625319/)
- `--detect-homotypic-doublets` 结合相近表达状态内的 RNA 深度、基因复杂度和双细胞叠加证据，导出 `homotypic-doublet-scores.csv`。评分是候选标记，高 RNA 单细胞和同型混合在表达数据上仍可能重叠。MCP 使用 `detect_homotypic_doublets` 和 `marker_free_ambient`。 [同型双细胞的可分辨性](https://pmc.ncbi.nlm.nih.gov/articles/PMC6853612/)

### 单细胞标记基因与条件差异表达

```sh
tools/openmollab-local single-cell-expression counts.zip --mode markers \
  --metadata filtered-clusters.csv --project-id "$PROJECT_ID" --out-dir ./markers
tools/openmollab-local single-cell-expression counts.zip --mode contrast \
  --metadata sample-labels.tsv --cluster A --test-condition treated --reference-condition control \
  --project-id "$PROJECT_ID" --out-dir ./condition-de
```

- MCP 使用 `analyze_single_cell_expression`。两个模式使用原始整数计数。标记模式读取 `barcode`、`cluster` 列，可直接接用前一步 `single-cell-analyze` 的 `cells.csv` 和原始矩阵。每簇与其他细胞比较，在簇内对 Mann–Whitney U 的 p 值做 BH 校正，导出 `marker-genes.csv`，供探索性排序。 [Scanpy 标记基因文档](https://scanpy.readthedocs.io/en/stable/api/generated/scanpy.tl.rank_genes_groups.html)
- 条件比较读取 `barcode`、`sample`、`condition`，指定 `--cluster` 时还需 `cluster`。`sample` 是独立生物样本标识。每组至少 3 个独立样本。先按样本加总原始表达计数，再对 `log2(CPM+1)` 做双侧 Welch 检验及 BH 校正。输出 `differential-expression.csv`、样本与特征索引表和稀疏原始聚合计数表。检验不具备可估计方差或重复数不足时，保留状态和可用数据。 [独立重复与 pseudobulk](https://www.nature.com/articles/s41467-021-25960-2)
- 配对比较增加 `--paired`，元数据添加 `pair` 作为供者或配对标识。同一对的两个条件各有一个独立 `sample`，默认至少 3 个完整对。加入 `--adjust-batch` 时从 `batch` 读取分类协变量，可与 `--paired` 联用。MCP 对应 `paired`、`adjust_batch`。模型以样本的 `log2(CPM+1)` 拟合条件系数。批次列完全由配对固定效应解释时记录其吸收状态，条件被配对或批次完全解释时拒绝分析。完整配对或残差自由度不足会保留样本汇总、并报告部分完成。设计 CSV 和扩展样本表可复核模型列、纳入和排除情况。原始计数与聚合计数保留。 [设计矩阵中的配对与混杂](https://www.bioconductor.org/packages/release/bioc/vignettes/DESeq2/inst/doc/DESeq2.html)
- 归档保存完整报告、原矩阵及原样元数据，可再次导出。`partial_analysis` 时 CLI 退出 3，样本聚合已经完成时仍可得到计数。条件标签和数据不会发送到网络。
