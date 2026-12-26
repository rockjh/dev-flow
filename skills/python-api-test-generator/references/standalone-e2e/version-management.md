# 独立 E2E 的版本与基线管理

独立 E2E 不再拥有独立的版本文件。它唯一的权威版本文件是统一版本锁
`qa/contracts/python-api-test-generator-version.json`：顶层由 python-api Skill 维护
（`skill=python-api-test-generator`、`skill_version=2.1.0`、`artifact_root=qa/contracts`、
领域 `schema_version` 等），E2E 的业务字段全部位于其 `e2e` 段。旧的独立 E2E 版本文件
已删除，不再存在，也不读取或迁移旧锁。

`e2e` 段的形状（不再包含 `skill`、`skill_version`、`artifact_root`；写入它们会被校验
拒绝）：

```json
{
  "version": 1,
  "document_baseline": {"git_commit": "<40 位提交 SHA>"},
  "design": {},
  "protocol": {},
  "source": [],
  "support": {},
  "scenario_generation": {},
  "changes": {},
  "scenarios": {},
  "biz_flow": {}
}
```

- `version` 为 E2E 输入锁格式版本（固定为 1）；`design`、`protocol`、`source`、`support`
  是生成输入摘要，`scenarios` 记录场景业务数据与清理契约指纹，`changes` 记录本次相对
  上次的变化标记。`biz_flow` 仅在关联已验收业务文档时出现。
- 顶层发布版本 `skill_version` 是 python-api 的 `2.1.0`；E2E 门禁 schema 版本（12）是
  内存结构常量，不再由 `devflow version` 单独输出。领域 schema 名为
  `python-api.e2e.*`，用 `devflow schema python-api.e2e.version-lock` 等查询。
- 运行时只接受当前 schema 的该 JSON，并校验 python-api 元数据与 `e2e` 段；不读取、转换
  或自动删除其他版本文件。缺少、损坏、技能元数据不匹配或任一指纹过期都会停止。

## 生成与基线推进

`e2e-init` 在需要时创建只带 `e2e.version` 与 `document_baseline.git_commit: null` 的
`e2e` 段。`e2e-generate` 物化设计/协议/场景后写入全部业务字段，并保留已记录的
`document_baseline`。`e2e-check`、`e2e-source-status`、`e2e-run` 先校验统一版本锁的
python-api 元数据与 `e2e` 段，再校验每个文件摘要与状态。

文档基线只有在文档门禁和下游检查成功后才推进；`e2e-init`、`e2e-source-status` 或
聚合 `--gate contracts` 不推进基线。存在原生或串行交接任务时，prepare 和聚合 contracts
检查也不推进；全部 owner 成功收集、当前输入的有序静态验收通过后才推进，pending、失败
或陈旧结果保留旧基线及 `pending_changes`。首次基线为 `null` 的原生运行可以经
`e2e-check --host-results` 正常收集和验收，不能用未验收状态建立成功基线。

文档基线变化使用 `git diff --name-status <e2e.document_baseline.git_commit> HEAD`。
`qa/e2e/` 下的自有资产、门禁状态、`qa/contracts/python-api-test-generator-version.json`
以及 `qa/` 下的其他生成资产不算源码影响；`docs/biz-flow/` 仍按业务文档影响处理；
除这些生成前缀外的未知提交文件按源码影响处理，避免按语言扩展名漏报。影响分析读取
HEAD 提交快照，不读取工作区文件。场景 `source` 声明的仓库提交和锚点用于收窄受影响
场景，无法解析时按全部场景保守处理。基线只在生成、检查和下游门禁全部通过后推进。

## 源码快照门禁

项目由 Git 管理时，生成只读取记录的已提交快照（未记录基线时为已提交 HEAD），从不读取
已修改或未跟踪的源码文件；被修改但未提交的已跟踪文件使用其修改前提交的内容并记录该
提交，Git 证据缺失或无效时停止。`e2e-source-status` 对每个场景报告：
`unchanged`（当前提交等于基线且工作区干净）、`affected`（有尚未人工审查的提交变更）、
`dirty_review_required`（源码工作区存在未提交改动，不能声明同步）或
`full_rediscovery_required`（基线提交、当前提交、源码锚点或 Git 状态无法解析）。
`e2e-check` 遇到未提交源码改动会报 `DOCUMENT_RELEVANT_DIRTY_SOURCE`。

安装版能力缺失或版本/契约不匹配时停止相应操作，返回脱敏诊断和权威锁路径，详见
[版本同步](version-sync-policy.md)。
