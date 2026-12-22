# OpenMolLab macOS 原生客户端

当前版本为 **OpenMolLab 0.7.0**（build `29`，应用名 `OpenMolLab.app`，沿用工作区 `~/.local/share/openmollab-dev-0.5`）。界面用 SwiftUI 和 AppKit 构建（支持实时中英文切换与零成本 ad-hoc 签名分发），不使用 WebView、浏览器或网页。FastAPI 仍作为内部本地进程，由应用启动和退出，随机选择回环端口并在应用进程内传递会话令牌。

普通图和大图共享当前选择。同一位置可按名称切换标签，位点行的左右按钮可逐个浏览。点击「跳转到选区」会把下方双链序列滚到选区起点，并短暂标出所在行。空工作区和「导入 → 示例模板」提供线性 DNA 和只读 mRNA 占位示例，供浏览图谱与标注。

## 工具目录与查文献 / Tool catalog and references

按 **⌘7** 浏览工具说明、试用 ToolUniverse 示例，或复制本包的 CLI 命令与只读 MCP 配置。按 **⌘6 → 查文献** 合并本地题录并导出 JSON，也可将当前页另存为 `.omlpapers`，只含题录，不含 PDF。联网检索使用单独输入的公开关键词，支持 Crossref 和 Europe PMC。详见[使用指南](../../docs/TOOLUNIVERSE.md)。

Press **⌘7** to browse the catalog, try the ToolUniverse example or copy the bundled CLI command and read-only MCP configuration. Use **⌘6 → References** to merge local records and export JSON, or save the current page as a metadata-only `.omlpapers` file. Public searches use a separate input. See the [guide](../../docs/TOOLUNIVERSE.md#en).

## 论文导读 / Literature reader

按 **⌘6** 打开「AI 论文助手」，在「论文库 → 导入…」选择[论文包](../../docs/PAPER-PACKS.md)或自行取得的 PDF，也可在 Finder 双击 `.omlpapers`。应用不内置任何论文包，也不附带 Anthropic 原文 PDF。已导入的共享 Claude Conjectures 猜想包仍保留，未导入则不显示。主动下载 Anthropic 原文才需要联网。

Press **⌘6** to open **AI Paper Assistant**. Choose **Library → Import…** for a [paper pack](../../docs/PAPER-PACKS.md) or a PDF, or double-click an `.omlpapers` file in Finder. The app ships without paper packs or the Anthropic PDF. An existing shared Claude Conjectures import stays available. The catalog appears only after import, and fetching the original Anthropic PDF requires an explicit download.

论文包、各包条目、PDF 和笔记可单独整理。每项可选一个平级文件夹和任意多个分组与 `#标签`，并在当前项目或收件箱组合筛选。归档信息保存在各自的 `organization.json`，通用包保存在 `packs/`，PDF 副本和笔记仍在 `documents/` 与 `notes/`。共享猜想包仍保存在 `paper-reader-v1/genome-gazing.omlpapers`。

Organize paper packs, individual entries, PDFs, and notes with one folder per item, multiple groups, and multiple `#tags`. Combine filters in the current project or inbox. Filing data stays in the scope’s `organization.json`, with generic packs in `packs/`, PDF copies in `documents/`, and notes in `notes/`. The legacy shared conjecture pack stays in `paper-reader-v1/genome-gazing.omlpapers`.

通用导读提示词仅供预览和复制到本机剪贴板。应用不会发送内容或要求 AI 账号、密钥和 Dot Bridge。

Reading prompts can be previewed and copied to the local clipboard. The app does not send them or require an AI account, API key, or Dot Bridge.

## 构建、离线 DMG 打包与首次打开

```zsh
# 构建与严格签名验证
apps/macos/build.sh /path/to/new/OpenMolLab.app
codesign --verify --strict /path/to/new/OpenMolLab.app

# 离线打包压缩 DMG（基于系统自带 hdiutil，无需付费 Apple Developer ID 或公证）
tools/build-dmg.sh /path/to/new/OpenMolLab.app /tmp/OpenMolLab-arm64.dmg

# 隔离目录原生冒烟测试（支持 --lang zh|en）
scratch=$(mktemp -d /tmp/openmollab-smoke.XXXXXX)
OPENMOLLAB_DATA_DIR="$scratch/data-zh" /path/to/new/OpenMolLab.app/Contents/MacOS/OpenMolLab --smoke --lang zh
OPENMOLLAB_DATA_DIR="$scratch/data-en" /path/to/new/OpenMolLab.app/Contents/MacOS/OpenMolLab --smoke --lang en
rm -rf "$scratch"
```

在新 Mac 上首次打开自签名 `.app`/`.dmg` 时，如遇 Gatekeeper 提示，可将应用拖入 `/Applications` 后在终端执行 `xattr -cr "/Applications/OpenMolLab.app"`，或右键「打开」/「系统设置 → 隐私与安全性 → 仍要打开」。应用 **设置 (`⌘,`)** 内置环境自检面板，可实时校验 Python / Primer3 / BLAST+ 并持久化选择本地 BLAST+ 目录（绝不自动联网下载）。详见 [开源发布与分发说明](../../docs/RELEASING.md)。

构建需要本机 Xcode Command Line Tools 和 uv，首次依赖准备可能需要联网。构建会把锁定版本的服务安装到本机专用环境；默认将 Apple Silicon Python 运行时与依赖嵌入 .app；设 OPENMOLLAB_EMBED_RUNTIME=0 可构建绑定本机开发运行环境的版本。首次依赖准备之后，运行与科学计算不依赖网络。BLAST+ 单独安装，不随 .app 分发。不需要将数据库放到 OneDrive。

用默认设置双击时，数据继续使用现有本机 OpenMolLab 数据目录。不要同时用终端版与原生版打开同一目录。应用的「数据」菜单能备份或恢复到一个新路径，不会覆盖当前活动数据。

## 交付范围

原生界面覆盖项目、DNA/mRNA 导入和检视、可缩放平移的线性/环状注释图谱、双链 6 框拖拽框选序列视图、修订和原件导出、设计工作台（热力学、8 项专业引物工作流含 Primer Premier 6 风格手工微调、ORF 与酶切、分子克隆、密码子优化、CRISPR、湿实验配液、多序列比对、引物库、表观/等温/RNA）、3 条端到端自动流水线、实验方案中心（`⌘5`）与可勾选 To-Do 清单及实测归档关联、批次记录、历史报告、多格式导出与原生 PDF 打印、备份恢复，以及已有实验数据的 Sanger/全质粒/qPCR/熔解曲线/真实凝胶复核。计算特异性仅覆盖所选本地 BLAST+ 数据库或参考面板，不能据此直接宣称全基因组特异性；qPCR 与 Sanger/全质粒比对结果均需人工复核，不自动替代湿实验结论。

目前是本机 ad-hoc 签名，非 Apple notarized、也不是无依赖的通用安装包。Windows/Linux 不在项目交付范围。正式 macOS 分发、其他 Mac 上的安装验证，以及原方案的全部 P1/P2 功能不应算作已完成。

## 0.2.0 功能

「已有数据质控」增加四通道 Sanger 峰图、与当前参考序列区间比对、qPCR 技术重复与对照、熔解曲线。AB1 和 qPCR 实验可归档，历史记录可以重开并导出原件/分析。与当前候选关联的归档可以显式加入报告。熔解曲线会话暂不归档。

「导出给 AI」生成 Markdown、JSON、CSV；`tools/openmollab-ai` 可读取交接包，也可从已测文件直接计算。详见 [AI CLI](../../docs/AI-CLI.md)。公开发布前不要把默认数据目录、项目资料和测试输出打进仓库。

## 0.3.0 开发版：序列项目交换

选择「数据 → 导出序列项目包」生成 `.omlp`。另一端用「导入序列项目包」先看项目及计数，再导入为新项目。保留各条序列的修订、注释和导入原件，不带报告、候选计算、实验归档或参考缓存。上限为 6 MiB、250 条序列和 2,000 个修订；更大的数据或完整迁移仍应使用工作区备份。校验和不是签名。文件包含内容原件，正常分享前先检查。

## 0.3.1 开发版：mRNA GenBank 归档

在序列导入里选择 **GenBank**，可打开带注释的线性 mRNA。客户端用 nt 显示长度，沿用 GenBank 的 T 记法（输入若使用 U 则归一为 T，原件不修改）。原件、再生成的 GenBank、项目包三种导出均可用；普通 FASTA 不保留分子类型和注释。少见、不能再生成的 GenBank 注释仍以原文件为准，并由导出警告提示。可以重命名和浏览修订，但不能编辑输入碱基及注释，也不加入设计面板或 Sanger DNA 比对。旧项目包仍可读；含 mRNA 的新包需用 0.3.1 或更新版本。


## 0.4.0 开发版：项目归档迁移

「数据 → 导出项目包（含实验归档和报告）」包含序列历史、Sanger/qPCR 测量原件与解析结果、冻结的报告 JSON。导入为新项目；归档报告仍可下载逐字节原件，另有使用新项目链接的只读视图和安全生成的 HTML。不会恢复可执行的历史任务、引物库、实验批次附件、参考缓存或报告的原版 HTML/CSV/FASTA，整个工作区迁移请使用备份。项目包仍有 6 MiB 上限，超过时不会悄悄省略内容。

此开发版使用独立工作区；旧版数据不自动迁移，也不会升级旧版数据库。项目归档包含原件及标签，仅在确实需要时分享。


## 0.5.0 开发版：本地参考库、ZIP 实验归档和声明式插件

使用「数据」菜单。参考库按项目保留版本并检索元数据，独立于已审核设计面板。实验 ZIP 平铺 AB1/qPCR JSON，可有 `manifest.json` 或 `manifest.csv`（字段 `filename,kind,label,instrument` ，仅文件名必填）。插件工作台只运行内置表格操作，不加载第三方程序；需显式选择输入表和确认。仍未做 Apple 公证及第二台 Mac 的实机验收。
