# 独立 E2E 的版本同步策略

`qa/contracts/python-api-test-generator-version.json` 是独立 E2E 与 python-api 共用的
唯一版本文件。E2E 不再有自己的版本文件：它不保存独立的 `skill`、`skill_version` 或
`artifact_root`，这些元数据由 python-api 统一提供（`python-api-test-generator`、
`2.1.0`、`qa/contracts`）。E2E 的业务字段全部在文件的 `e2e` 段：`version: 1`、
`document_baseline.git_commit`、设计、协议、源码、支持配置、场景数据、清理指纹、变更
标记，以及可选的 `biz_flow` 绑定。没有第二个 version-lock 文件，也不读取文档目录中的
旧 YAML 或已删除的独立 E2E 版本文件。

`e2e-init` 只创建带 `e2e.version` 与 `document_baseline.git_commit: null` 的段。
`e2e-generate` 在物化设计、协议与场景后写入全部业务字段。`e2e-check`、
`e2e-source-status`、`e2e-run` 先校验统一版本锁的 python-api 元数据，再校验 `e2e` 段的
每个文件摘要与状态；下游门禁成功后才推进 `e2e.document_baseline.git_commit`。

- `skill_version` 是 python-api Skill 的发布版本（2.1.0），不再代表独立 E2E 发布版本；
  E2E 的 `version` 是锁格式字段；E2E 门禁 schema 版本是内存结构校验常量，领域 schema
  名统一为 `python-api.e2e.*`。
- 领域 CLI、锁与资产所有权保持各自归属：E2E 字段只由 `devflow python-api e2e-*` 读写，
  python-api 顶层字段由 python-api 命令维护；写入 `e2e` 段时保留顶层其余字段。
- 任何元数据不匹配、JSON 损坏、`e2e` 段缺失、源码基线不可解析或清理指纹过期都必须
  停止并返回脱敏诊断与权威锁路径。
- 独立 E2E 运行时只读取 `qa/e2e/` 布局与统一版本锁的 `e2e` 段，不回退到旧路径或旧版
  本文件，也不提供旧版 E2E 资产的自动转换。归属确认及历史记录保存后，旧 E2E 资产由
  操作员在运行时之外归档，再按当前独立 E2E 流程重建。API 契约范围与场景业务结果范围
  的调整、以及 `data.json` 变更，不改变本独立 E2E 契约；独立 E2E 继续覆盖设计中的
  业务异常、补偿和最终状态，两者数据不混用。npm 发布只包含规范 Skill 目录，仓库侧由构建
  脚本同步，不手写 npm 载荷或权威业务锁。
