# 论文库与论文包 · Paper library and packs

[下载通用示例 / Download a sample pack](https://raw.githubusercontent.com/007xf/OpenMolLab/v0.7.0/examples/03%20Paper%20Packs/01%20Typography.omlpapers) · [查看示例源文件 / View source](../examples/03%20Paper%20Packs/01%20Typography.omlpapers) · [Anthropic 的 270 条导读 / Anthropic guide](../examples/01%20Claude%20Conjectures/README.md)

## 试用论文库

1. 按 **⌘6 → 论文库 → 导入…**，选择 PDF 或 `.omlpapers` 文件。在访达中双击论文包也可以打开。全新阅读库为空。
2. 选中资料并点 **整理**。每份 PDF、每个论文包、每条包内条目和每条笔记都能单独整理。可以选择一个文件夹，同时加入多个分组。
3. 输入 `#本周 #精读`，按回车一次添加两个标签。输入 `小组 阅读` 会保留为一个标签。已有标签可以从菜单选取。
4. 在顶部选择文件夹、分组或标签。多个条件同时生效。搜索框也支持 `排版 #精读`、`#"小组 阅读"` 或 `#本周 #精读`。`#4` 定位包内编号，搜索纯数字标签可输入 `#"4"`。
5. 默认列表把每个包折叠成一行。切到 **包内条目** 或输入搜索词即可跨包查找。打开条目后，点左上角的 **论文库** 返回。
6. 点 **管理** 可以重命名或移除文件夹、分组和标签。移除分类只解除关联，原文件和笔记会保留。外部修改过阅读库后，在论文库点刷新按钮重新读取。

在 **查文献** 里点 **将本页加入论文库**，可以把当前页的题录保存为本地论文包。选择 **导出当前页 → 论文包** 可另存一份，文件名会用作新包的标题。导出的题录不含 PDF、私人笔记、查询记录或归档信息。只分享你有权分发的材料。

## Try the library

1. Open **⌘6 → Library → Import…** and select a PDF or an `.omlpapers` file. You can also double-click a pack in Finder. A new library starts empty.
2. Select an item and click **Organize**. A PDF, a whole pack, each entry and each note can have a separate folder, multiple groups and multiple tags.
3. Enter `#weekly #review` and press Return to add two tags. Enter `Book club` without a hash to keep it as one tag. Use **Add existing tag** to reuse a tag.
4. Combine the folder, group and tag menus. Search with `spacing #review`, `#"Book club"` or `#weekly #review`. Use `#4` for an entry number or `#"4"` for a numeric tag.
5. The library shows one row per pack by default. Choose **Pack entries** or use search to find entries across packs. Use the **Library** button to return.
6. **Manage** lets you rename or remove folders, groups and tags. Removing a category keeps the files and notes. Use the refresh button to reload a library changed outside the app.

In **References**, choose **Add page to library** to keep the current records. **Export page → Paper pack** saves them under a title taken from the file name. The exported bibliography excludes PDFs, notes, search history and filing details. Share only material you have permission to distribute.

## 文件格式 · File format

通用论文包使用 UTF-8 JSON。可以将下面的文本另存为 `01 示例.omlpapers`。标题必填，摘要、引文和 DOI 可省略。导入时按纯文本处理，不请求外部链接。

Save this UTF-8 JSON as `01 Example.omlpapers`. The pack and its entries need nonempty titles. Summaries, citations and DOIs are optional. The reader treats them as text and opens no links during import.

```json
{
  "schema": "openmollab.paper-pack/v1",
  "title": "排版观察 · Typography notes",
  "entries": [
    {
      "title": "行距对照 · Comparing line spacing",
      "summary": "用不同的行距对比同一段文字。 / Compare the same text at two line spacings.",
      "citation": "自写示例 / Original example"
    }
  ]
}
```

| 对象 / Item | 限制 / Limit |
| --- | ---: |
| 单个论文包 / Pack file | 2 MiB |
| 每包条目 / Entries per pack | 1–500 |
| 每个收件箱或项目 / Stored packs per scope | 128 |
| 包标题 / Pack title | 256 bytes |
| 条目标题 / Entry title | 2,048 bytes |
| 摘要 / Summary | 8,192 bytes |
| 引文 / Citation | 8,192 bytes |
| DOI | 512 bytes |

## 存储与恢复 · Storage and recovery

通用包、PDF、笔记和归档信息按项目或本地收件箱隔离。应用按原文件字节的 SHA-256 判重。改文件名不会产生重复条目，重新排版 JSON 会产生不同的文件。应用在 `packs/` 保存通用包，在同级 `organization.json` 保存归档信息。请用新版备份功能一起保存这些文件。

**Anthropic 猜想包**是单独下载的双语导读。0.7.0 不预装论文包，也不附带 Anthropic 原文 PDF。旧版已导入的共享包会保留。导读内容在同一工作区内共享，整理方式和笔记仍按项目隔离。

如果备份提示论文包损坏，请把提示指出的受损文件移到阅读库以外的安全位置，保留原件。在原项目或收件箱重新导入完整包，刷新并核对后重试备份。

Generic packs, PDFs, notes and filing details belong to the current project or local inbox. Duplicate detection uses the SHA-256 of the source bytes. Renaming a file has no effect. Reformatting JSON changes those bytes. Workspace backups include `packs/` and the adjacent `organization.json`.

The **Anthropic conjecture pack** is a separate bilingual download. OpenMolLab 0.7.0 ships without any paper packs or the Anthropic PDF. An existing import remains available across the workspace. Its filing details and notes stay specific to the project or inbox.

If backup reports a damaged pack, move the named file to a safe place outside the library. Keep that copy. Reimport the intact pack in the same project or inbox, refresh the library, check its contents and retry the backup.
