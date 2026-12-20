# OpenMolLab × ToolUniverse

[中文](#zh) · [English](#en) · [Python](#python-bridge) · [离线示例 / Offline examples](../examples/02%20ToolUniverse/README.md)

<a name="zh"></a>

## 中文

### 先在 Mac 上试用

OpenMolLab 0.6.0 起内置了两份 JSON 示例。

1. 按 **⌘7** 打开「离线工具目录」，点「查看示例」。选择「工具列表」查看 `tu.list_tools` 的参数和类型。清空筛选后可以同时搜索 107 条内置说明与 4 条外部说明。查看和收藏工具都在本机完成。
2. 按 **⌘6**，进入「查文献」，点「打开离线示例」。来自 Crossref 和 Europe PMC 的两条书目共用一个 DOI，合并为一条引用，保留两个来源。可以复制引用或把当前页导出为 JSON。0.6.1 起，还可点「将本页加入论文库」，或把当前页另存为[论文包](PAPER-PACKS.md)。
3. 需要终端或 MCP 客户端时，在 **⌘7** 窗口底部的「命令行与 MCP」菜单中复制命令或配置。命令会使用当前 App 包里的运行环境。建议把 App 放到最终位置后再复制，移动后重新复制。

### 隐私和格式

- 目录接受完整的 ToolUniverse JSON 数组，或带 `tools` 数组的对象。请导出未分组的完整列表。带有下一页标记、非零偏移或总数不符的分页文件会被拒绝。文件上限 32 MiB，最多 10,000 条工具和 100,000 个字段。导入仅保留标识、参数名、类型和必填状态，用 `tu.` 区分外部项。即使名称含有 execute，目录也不会运行外部工具。
- 查文献支持本地 JSON、Crossref 与 Europe PMC。可导入 1 至 8 个文件，每个不超过 16 MiB。检索词最多 200 个字符，每页 1 至 50 条。使用联网检索时只发送单独输入的公开检索词和搜索设置。不会自动把本地搜索词、PDF、批注或项目数据发给第三方。点击原文链接会打开外部站点。通用 AI 提示词只供预览和手动复制。
- `--compact` 只提供下表中的 4 个只读接口。启动时选择本地书目才增加 `search_literature`。客户端不能通过调用指定文件路径、发起联网请求或打开项目。省略 `--compact` 会启动可读写项目的默认 MCP 服务，提供 107 项工具。

<a name="en"></a>

## English

### Try the examples on a Mac

Both JSON examples ship with OpenMolLab 0.6.0 and later. You can try them offline without installing ToolUniverse.

1. Press **⌘7** and choose **Try example**. Select **List tools** to inspect the fields of `tu.list_tools`. Clear filters to search the four examples alongside 107 built-in entries. You can favorite an entry or copy its ID and fields.
2. Press **⌘6**, select **References**, then **Try offline example**. The two records for the [ToolUniverse paper](https://doi.org/10.1038/s41592-026-03412-3) share a DOI. The reader displays one citation and credits both Crossref and Europe PMC. Copy the citation or export the page as JSON. In 0.6.1 or later, choose **Add page to library** or export the current page as a [paper pack](PAPER-PACKS.md).
3. In the **⌘7** footer, use **CLI and MCP** to copy a Terminal command or a read-only MCP configuration. The paths point inside the running app. Copy them again if you move it.

### Data and privacy

- Choose a complete, ungrouped ToolUniverse JSON array or an object with a `tools` array. A partial page with more results, nonzero offset or a mismatched total is rejected. The limits are 32 MiB, 10,000 entries and 100,000 fields. The catalog keeps identifiers, field names, types and required flags. The `tu.` prefix identifies external entries. Imported definitions never run.
- Local reference search accepts 1–8 JSON files of up to 16 MiB each. Use a query of up to 200 characters and a page size of 1–50. Online search sends only a separately entered public query and search settings. Private searches, PDFs, notes and project data stay on the Mac. Opening a source link visits the publisher. AI prompts require manual copying.
- `--compact` offers the four read-only calls below. A bibliography selected at startup adds `search_literature`. Callers cannot select other files, request network access or open projects. Omitting `--compact` starts the default server with 107 tools and workspace access.

## CLI

以下命令使用安装在「应用程序」中的正式版。若在源码根目录使用配套版本，可将 `bin` 改为 `"$PWD/tools"`。

The examples use an app in Applications. For the matching source checkout and runtime, set `bin="$PWD/tools"` instead.

```sh
resources="/Applications/OpenMolLab.app/Contents/Resources"
bin="$resources/bin"
catalog="$resources/Examples/ToolUniverseCatalog.json"
refs="$resources/Examples/ToolUniverseReferences.json"

"$bin/openmollab-local" tools list --category workspace --limit 10 --offset 0
"$bin/openmollab-local" tools find "工具列表" --tooluniverse "$catalog"
"$bin/openmollab-local" tools info list_projects
"$bin/openmollab-local" tools check
"$bin/openmollab-local" tools export > catalog.json
"$bin/openmollab-local" tools diff catalog.json
"$bin/openmollab-local" literature "ToolUniverse" --input "$refs" --limit 10
"$bin/openmollab-local" literature --input "$refs" --format ris > references.ris
```

`tools info` 仅显示说明。`tools diff` 对比 OpenMolLab 导出的 ID 和参数指纹。返回 `has_more` 时，把 `offset` 增加一页的 `limit`。

`tools info` displays documentation. `tools diff` compares IDs and field fingerprints with an OpenMolLab export. When `has_more` is true, add `limit` to `offset` to fetch the next page.

仅在需要公开检索时运行下列命令。可选 `both`、`crossref` 或 `europepmc`。不支持混用 `--input` 或非零偏移。部分来源失败时会显示警告，全部失败会返回错误。

Run this only for a public search. Select `both`, `crossref` or `europepmc`. Omit `--input` and use zero offset. A provider failure produces a warning if another provider responds. If all providers fail, the command reports an error.

```sh
"$bin/openmollab-local" literature "ToolUniverse" --online --provider both
```

## MCP · stdio

| 操作 / Operation | 用途 / Purpose |
| --- | --- |
| `list_tool_categories` | 按类别计数 · Counts by category |
| `search_tools` | 查工具名称和字段 · Find names and fields |
| `describe_tool` | 查看参数 · Inspect a signature |
| `check_catalog` | 检查目录 · Validate metadata |
| `search_literature` | 选配书目 · Search a preselected bibliography |

```sh
"$bin/openmollab-mcp" --compact --tooluniverse "$catalog" --literature "$refs"
```

仅使用内置目录时，可把以下条目加入兼容 `mcpServers` 格式的客户端。保留已有配置。

To use the built-in catalog alone, merge this entry into a client that supports `mcpServers`.

```json
{
  "mcpServers": {
    "openmollab-catalog": {
      "command": "/Applications/OpenMolLab.app/Contents/Resources/bin/openmollab-mcp",
      "args": ["--compact"]
    }
  }
}
```

<a name="python-bridge"></a>

## Python 桥接 / Python bridge

下面的独立示例在源码根目录运行，使用配套 App 与已装有 [ToolUniverse](https://github.com/mims-harvard/ToolUniverse) 1.6.4 的 Python 环境。适配器只读取启动时给定的目录与可选书目，向该实例注册查询接口。App 不依赖这个 Python 环境。

Run from the OpenMolLab source root with the matching app and a separate Python environment containing ToolUniverse 1.6.4. The adapter registers lookups over the chosen snapshots in this instance. The Mac app runs independently.

```sh
tools/openmollab-local tools export > catalog.json
TOOLUNIVERSE_LIGHT_IMPORT=true PYTHONPATH=services/api python3 - <<'PY'
from pathlib import Path
from tooluniverse import ToolUniverse
from openmollab.tooluniverse_bridge import register_openmollab

tu = ToolUniverse(tool_files={}, keep_default_tools=False, load_workspace=False, log_level="ERROR")
names = register_openmollab(
    tu, Path("catalog.json"),
    bibliography=Path("examples/02 ToolUniverse/02 References.json"),
)
print(names)
print(tu.run({"name": "OpenMolLab_search_tools", "arguments": {"query": "list_projects"}}, verbose=False))
print(tu.run({"name": "OpenMolLab_describe_tool", "arguments": {"name": "list_projects"}}, verbose=False))
print(tu.run({"name": "OpenMolLab_search_literature", "arguments": {"query": "ToolUniverse"}}, verbose=False))
PY
```

[上游目录格式 / Upstream metadata](https://github.com/mims-harvard/ToolUniverse/blob/285ae4debd6d1a51f575049aaea95685684dd731/src/tooluniverse/data/compact_mode_tools.json) · [示例数据 / Sample data](../examples/02%20ToolUniverse/README.md)
