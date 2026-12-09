# OpenMolLab 后端

本地研究记录服务。默认绑定 `127.0.0.1`，启动时生成本地会话令牌；所有业务接口需要 Bearer 凭证。运行不要求联网。首次安装依赖以及单独获取 BLAST+ 需要网络，或使用已准备好的安装包。

## 运行

```sh
cd services/api
# 完整环境（含可选 GPL-2.0-or-later 的 primer3-py 引擎）
uv sync --locked --python 3.13 --extra engines
# 若仅需核心功能（无 primer3-py，纯宽松依赖）：
# uv sync --locked --python 3.13
uv run openmollab doctor --json
uv run openmollab serve
```

本机界面：打开 http://127.0.0.1:8765/ui，在页面填入本机的 session-token。令牌不写入浏览器持久存储。可从项目历史报告中重新打开旧报告。

本机可用的专用 BLAST+ 安装位置是 ~/.local/share/openmollab-tools/blast-2.17.0/bin，无需修改 PATH。其他机器如 BLAST+ 没有在 PATH 中，在启动服务前将 `OPENMOLLAB_BLAST_BIN_DIR` 指向包含同一版本 `blastn` 和 `makeblastdb` 的本地目录。首次获取请使用 [NCBI 官方下载说明](https://www.ncbi.nlm.nih.gov/books/NBK279671/)。Primer3 可使用锁定的 `primer3-py` 提供的原生程序及参数表；适配器会探测并报告本机状态。

```sh
TOKEN="$(cat "$HOME/.local/share/openmollab/session-token")"
curl -s http://127.0.0.1:8765/health/live
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/api/v1/capabilities
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/openapi.json
```

默认数据库写入本机数据目录，不把活动中的 SQLite/WAL 数据放到 OneDrive 同步目录。通过 `OPENMOLLAB_DATA_DIR` 或全局选项 `--data-dir` 指定其他本机数据目录。源码可以通过 OneDrive 同步。

## 测试和恢复

```sh
uv run pytest -m 'contract or recovery'
uv run --extra engines pytest -m real_engine
PYTHONPATH=. uv run --extra engines python scripts/smoke_backend.py --output evidence/demo
uv run openmollab --data-dir /path/to/live backup /path/to/new-backup
uv run openmollab --data-dir /path/to/new-workspace restore /path/to/new-backup
```

跨平台安装包、真实湿实验和大型参考库验证与本机软件验证分别记录。后端支持对任意线性/环状 DNA 或 cDNA 序列进行离线确定性设计与分析；内置审阅转录本参考面板仅作示范与回归基准，参考结果只表示所选本地参考库/面板范围内的匹配，不代表全基因组特异性。未安装可选引擎 `primer3-py`（`--extra engines`）时，核心管理与非 Primer3 分析可正常运行，调用 Primer3 相关功能会返回结构化 `503 PRIMER3_UNAVAILABLE` 提示。报告会固定运行、参数和人工验证快照，请勿把计算预测当作实验确认。


### 实测归档与轮转范围

- 热备份目录可以由多个工作区共用。新快照带工作区归属，自动清单和 `keep_last` 只作用于当前工作区。旧版无归属快照不显示在自动清单中，也绝不会被自动轮转；仍可用上面的 `restore` 命令按路径恢复到新目录。请保留活动工作区内的 `.hot-backup-id`。恢复副本、复制到其他目录或换卷后的工作区会建立独立轮转范围，不会删除原目录的历史副本。
- 新导入的 RDML 在 `provenance.converter_provenance` 中记录每个 `well_id + assay` 的 Cq 来源（`acquired` / `estimated` / `undetermined`）和三类计数；已有数值与估算数值同时出现时 `cq_source=mixed`。原来的实测值不被估算覆盖。旧记录如无逐项来源则为未知，不能按整板标签反推。
- 新导入的 Excel 保留验证后的完整 `mapping`、`mapping_schema_version` 和 `mapping_sha256`。可从原始 `source` 重新按该映射转换，并与 `input_sha256` 比对。旧记录若只含映射摘要，仅能核对提供的原映射，不能从摘要还原映射。
- 同一实验批次在相同来源与解析版本下重试，会核对冻结结果摘要，使用完全一致的字节修复丢失或损坏的归档；如重新计算的结果不同，返回 `409 LAB_IMPORT_INTEGRITY_CONFLICT`，不覆盖旧数据。旧版缺少新增来源字段的归档保持原样，再导入可生成带完整来源信息的新记录。
- 新建 Sanger 拼接及整质粒核对证据时，即使请求使用“当前版本”，归档输入也保存当时实际使用的参考版本号。既有归档不重写。
