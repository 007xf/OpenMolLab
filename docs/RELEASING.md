# OpenMolLab 开源发布、零成本 macOS 分发与合规检查

## 1. 源码仓库发布边界

- **只提交**：源码、锁文件（`services/api/uv.lock`）、`services/api/openapi.json`、公开参考数据来源说明（`services/api/DEPENDENCIES.md`）、原生 Mac 构建与 DMG 脚本（`apps/macos/build.sh`、`tools/build-dmg.sh`）、合成示例与自动化测试。
- **绝不提交**：工作区数据库（`workspace.sqlite3`）、湿实验原件、临时/正式报告、会话令牌（`session-token`）、生成的 `.app`/`.dmg`、私人项目方案与本机日志。
- **许可证核查**：OpenMolLab 源码按 **MIT** 开源（根目录 `LICENSE`，`Copyright (c) 2026 KBH`），`primer3-py==2.4.0`（`GPL-2.0-or-later`）为可选计算引擎且 100% 收敛在 `thermo.py` 单一边界内；包含 `primer3-py` 的独立 macOS `.app` / `.dmg` 二进制发行版整体按 **`GNU GPL-3.0-or-later`** 分发，`tools/build-dmg.sh` 会自动在 DMG 中打入 `LICENSE-GPL-3.0.txt`、`LICENSE-MIT-SOURCE.txt`、`THIRD_PARTY_NOTICES.md` 与中英双语 `LICENSE-DISTRIBUTION-NOTICE.txt`（含 `primer3-py` 与 OpenMolLab 源码获取地址）。详见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) 与 [依赖与许可证审计](../services/api/DEPENDENCIES.md)。
- **科研免责边界**：所有计算设计、特异性评估、流水线汇总报告均明确标注 `validation: "untested"`（Research Use Only），不承诺湿实验成功率或全基因组特异性；实测工具不自动替代人工构建验收。

---

## 2. 零成本开源 macOS 分发流程（无需付费 Apple Developer ID 或公证）

OpenMolLab 采用**零成本开源自签名（ad-hoc signing）+ macOS 系统自带 `hdiutil` 离线 DMG** 分发方案，全程不依赖 Apple Developer 付费计划或 Apple 公证服务。

### 2.1 构建独立 `.app`（内嵌 Apple Silicon Python 3.13 运行时）

```zsh
# 构建全新的开发/候选版 .app（绝不覆盖已有 .app）
apps/macos/build.sh "$PWD/OpenMolLab.app"

# 严格校验本地 ad-hoc 签名
codesign --verify --strict "$PWD/OpenMolLab.app"
```

### 2.2 离线生成可分发的压缩 `.dmg`（附带 `/Applications` 快捷方式、首次打开指南与许可证声明）

```zsh
# 使用系统自带 hdiutil 生成只读 UDZO 压缩 DMG 并自动输出校验与 SHA-256
tools/build-dmg.sh "$PWD/OpenMolLab.app" "/tmp/OpenMolLab-0.6.1-arm64.dmg"
```

**0.6.1（build 28）发布。** 推送与 PR 只跑现有检查；不发布。获准发布后，先核对提交、创建指向该提交的 `v0.6.1` 标签，并在 GitHub 手动创建**同一标签的草稿 Release**。不要从已公开 Release 补发。本工作流在标签上手动触发（`workflow_dispatch`），填写 `release_tag=v0.6.1`。只有明确希望标为 Latest 时才设置 `make_latest=true`；默认不标为 Latest。 0.6.0 沿用原标签与资产，不为补发或更新而重建或覆盖。

**校验和首次发布。** macOS 作业在构建前核对严格的 `v数字.数字.数字` 标签形式、触发 ref、标签解析出的提交与实际 checkout；支持附注标签。打包还会核对 App 版本。Ubuntu 发布作业按标签串行且不会取消运行中的发布，重新解析远端标签，并只接受准确标签的现有草稿。它先校验本地四个文件和三条 payload 校验值，再逐个核实草稿资产的大小和 SHA-256（包括清单文件），仅补传缺失资产。四个资产最后复核通过才发布。

**失败和重跑。** 草稿仍未发布、标签未移动，且已存在的同名资产有可用 SHA-256、内容与本次构建完全一致时，可重跑补齐；不覆盖资产。发现冲突、缺摘要、额外文件、非草稿或标签不符时需停下人工处置，不能再次发布或覆盖旧版本。工作流锁不包含从 GitHub 页面或其他工具手动编辑的操作；运行期间不要修改草稿、资产或标签。如果发布动作响应失败但草稿已经公开，先核对公开资产，不要重跑。现有 0.5.3 发布不受这次改动影响。

预期资产：[`OpenMolLab-0.6.1-arm64.dmg`](https://github.com/007xf/OpenMolLab/releases/download/v0.6.1/OpenMolLab-0.6.1-arm64.dmg)、[`OpenMolLab-0.6.1-source.zip`](https://github.com/007xf/OpenMolLab/releases/download/v0.6.1/OpenMolLab-0.6.1-source.zip)、[`Claude-Conjectures.omlpapers`](https://github.com/007xf/OpenMolLab/releases/download/v0.6.1/Claude-Conjectures.omlpapers) 和 [`SHA256SUMS.txt`](https://github.com/007xf/OpenMolLab/releases/download/v0.6.1/SHA256SUMS.txt)。发布后确认发布作业实际运行，并从对应标签下载前三个文件，在同一目录用 `shasum -a 256 -c SHA256SUMS.txt` 核对。不要把 Actions 整包摘要当作单个公开资产的校验值。猜想包独立下载，不随 App 安装。目录与 CSV 示例位于 `examples/01 Claude Conjectures`。不要将论文全文、导入的 PDF 或笔记放入发布附件。

如需单独生成源码归档，使用 `python3 tools/build-source-archive.py /tmp/OpenMolLab-0.6.1-source.zip`。请从仓库根目录运行原生阅读验收。猜想包夹具必须在 App 外，工作区必须为临时目录。

```zsh
OPENMOLLAB_PAPER_PACK_FIXTURE="$PWD/examples/03 Paper Packs/01 Typography.omlpapers" \
  OPENMOLLAB_CATALOG_FIXTURE="$PWD/examples/01 Claude Conjectures/01 Claude Conjectures.omlpapers" \
  OPENMOLLAB_DATA_DIR="$(mktemp -d /tmp/openmollab-paper.XXXXXX)/reader" \
  "$PWD/OpenMolLab.app/Contents/MacOS/OpenMolLab" --smoke-papers --lang en
```

**0.6.1 验收 / 0.6.1 release checks**

- 检查独立 `.app` 和 DMG 内的应用，确认没有任何 `.omlpapers` 或 Anthropic 原文 PDF。全新工作区的共享猜想目录应为空，升级时已导入的共享包应保留。 / Check both the standalone app and the app inside the DMG. Neither should contain a `.omlpapers` file or the Anthropic PDF. A clean workspace should have no shared conjecture catalog. An existing import should survive an upgrade.
- 核对单独下载的 `Claude-Conjectures.omlpapers` 与发布清单，再验证 ⌘6 → 论文库 → 导入… 以及 Finder 双击打开 `.omlpapers`。用外部夹具检查中英切换、PDF 页码与图号、关闭预览不改剪贴板、明确复制与预览一致。 / Verify the separate conjecture pack against the release checksums, then exercise **⌘6 → Library → Import…** and opening `.omlpapers` from Finder. Use the external fixture to check both languages, PDF page and figure jumps, no clipboard write on dismissal, and an exact match on explicit copy.
- 使用[普通论文包](PAPER-PACKS.md)及独立 PDF，核对分组、标签、文件夹组合筛选和不同项目或收件箱的隔离。验证「查文献」另存当前页仅含题录，备份恢复应保留新论文包和归档信息。 / Use a [generic paper pack](PAPER-PACKS.md) and a separate PDF to verify combined filters and separation between projects and the inbox. Check that saving the current References page exports only bibliography metadata, and that backup and restore retain the packs and filing information.

---

## 3. 新 Mac 首次打开自签名 `.app` / `.dmg` 操作指引（Gatekeeper）

由于采用免费的开源 ad-hoc 签名（未向 Apple 支付年费公证），从互联网下载 `.dmg` 后 macOS 会自动为文件附加 `com.apple.quarantine` 隔离属性，首次双击可能提示 **“无法验证开发者”** 或 **“已损坏，无法打开”**。开源用户可按以下任一方式一次性放行：

1. **方式一（推荐，终端一步放行）**：将 `OpenMolLab *.app` 拖入「应用程序（`/Applications`）」后，在终端运行一次：
   ```zsh
   xattr -cr "/Applications/OpenMolLab.app"
   ```
   随后即可正常双击启动。
2. **方式二（图形界面右键放行）**：在「应用程序」文件夹中 **右键（Control + 左键）** 点击 `OpenMolLab *.app` → 选择 **「打开（Open）」** → 在弹窗中再次点击 **「打开」**；若系统版本（macOS Sequoia 15+）未弹出确认按钮，请打开 **「系统设置 → 隐私与安全性」**，滚动到底部点击 **「仍要打开（Open Anyway）」**。

---

## 4. 本地 BLAST+ 配置与旧版本数据目录平滑兼容

- **本地 BLAST+ 配置（零自动联网下载）**：NCBI BLAST+ 2.17.0+ 不随 `.app` 打包。首次打开应用后，打开 **设置 (`⌘,`)**（`Environment & Settings…`），可实时查看 Python、Primer3、BLAST+、MAFFT 状态，点击 **「选择本地 BLAST+ 目录…」** 指向本机 `blastn`/`makeblastdb` 所在 `bin` 目录，应用会即时校验并持久化保存至当前工作区 `local-settings.json`（不修改全局 shell 配置）。
- **与历史开发数据目录平滑兼容**：
  - `0.5.0` 开发版默认使用独立工作区目录（`~/.local/share/openmollab-dev-0.5`），绝不会自动覆写或破坏原有 `openmollab-dev-0.13` 等历史数据；
  - OpenMolLab 数据库 Schema（v1–v17）保持向前增量迁移兼容：如需整体迁移旧工作区，推荐在旧版中通过「数据 → 备份到新目录」或在 `0.5.0` 中导出/导入 `.omlp` 项目包（支持明文 v1/v2 与口令加密包），也可显式通过 `OPENMOLLAB_DATA_DIR=~/.local/share/openmollab-dev-0.13` 启动并只读核查。
