# OpenMolLab 开发约定

开发接手先读 [HANDOFF.md](HANDOFF.md)，并以当前目录的源码和测试为准。产品是人优先的原生 macOS 平台，代理与人使用同一套项目和归档。

实测数据任务用 `tools/openmollab-local workflow-contract`，按 [终端工作流](docs/AGENT-WORKFLOW.md) 用 CLI 完成，无需 Computer Use。只处理用户选定的数据；不可核对的值不补猜，不上传源文件。开发和验收使用新的临时工作区，不覆盖当前 App、旧备份或真实数据。未获用户明确同意不发布 GitHub。
