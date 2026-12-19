# ToolUniverse · Offline examples / 离线示例

Use either example in OpenMolLab 0.6.0 or later. The App includes both files. No account or separate installation is required.

| File | Open on the Mac | Expected result |
| --- | --- | --- |
| [01 Catalog.json](01%20Catalog.json) | ⌘7 → Try example | Four external entries alongside the built-in catalog. Select an entry to see its public fields. |
| [02 References.json](02%20References.json) | ⌘6 → References → Try offline example | One citation for the [ToolUniverse paper](https://doi.org/10.1038/s41592-026-03412-3), with Crossref and Europe PMC as sources. |

The first file lists identifiers, field names and types from the [ToolUniverse compact tools](https://github.com/mims-harvard/ToolUniverse/blob/285ae4debd6d1a51f575049aaea95685684dd731/src/tooluniverse/data/compact_mode_tools.json). These entries describe interfaces only. The second file contains two abbreviated public bibliographic records for the same article. It includes no abstract or full text.

## 中文

两个文件都已内置在 OpenMolLab 0.6.0 中。打开示例无需账号、联网或单独安装 ToolUniverse。

- **工具目录**　按 ⌘7，点「查看示例」。会出现 4 条外部说明，点击可以查看字段。目录只读，名称中含有 execute 的条目也不会运行。
- **文献去重**　按 ⌘6，进入「查文献」，点「打开离线示例」。同一篇 ToolUniverse 论文来自 Crossref 和 Europe PMC 的两份题录会合并为一条，可复制引用。示例只含公开书目字段。

## CLI

Run from the OpenMolLab source folder with the current app installed. 从源码根目录运行，使用配套版本的应用。

```sh
tools/openmollab-local tools list --category external --tooluniverse "examples/02 ToolUniverse/01 Catalog.json"
tools/openmollab-local literature --input "examples/02 ToolUniverse/02 References.json"
```

[Guide for the App, CLI, MCP and Python / 使用指南](../../docs/TOOLUNIVERSE.md)
