# 候选生成、增量和发布

## 先查增量，再判影响，最后定向分析

每次生成或更新都按下面的顺序，不得从全量扫描重新开始：

1. 固定上次测试绑定的业务提交与本次目标提交，先只读运行 `devflow python-api version-check --project <独立测试项目> [--target service=fullSHA]`。先读每个服务的 `changed_files`（上次记录到目标的实际 Git 文件差异）、`affected_scenarios`、`affected_custom` 和 `next_action`，形成文件级变更范围。查询不写候选、不改版本锁。
2. 运行 `generate --prepare` 冻结输入并读取返回的 `changes`（按服务）：`changed_modules`、`skipped_modules`、`changed_endpoint_ids`、`new_endpoint_ids`、`deleted_endpoint_ids` 才是模块指纹判定的实际影响。未变模块进入 `skipped_modules`，沿用上次已封印结果，不重新阅读其源码/设计、不重新派 owner；只有 `changed_modules`、仍有未决的待复核项和受影响场景进入 `worker_scopes`/`allowed_worker_scopes`。
3. 只针对上一步列出的变更源码与设计做具体逻辑分析：OpenAPI 契约变化核对受影响操作、包操作和参与服务，并反查依赖它们的 API 契约用例；已验收 biz-flow 分支变化核对关联场景和自定义任务。保持未变章节、已复核数据和人工内容。
4. 基线不可解析、diff 失败、模块指纹缺失或不可校验、来源/协议/验收/归属变化时，不推断无影响也不跳过相关范围。无论是否复用，`check`、两次 `verify` 和发布门禁仍对最终范围完整执行；`up_to_date` 只表示当前契约下无需写文件，仍须核对覆盖状态。

## 固定输入与分析归属

先用只读 `devflow python-api version-check --project <独立测试项目> [--target service=fullSHA]` 核对[上游验收](integration-policy.md)。同时冻结测试仓提交、映射、验收文档、OpenAPI 和业务源码。显式传递冻结目标用 `--target service=fullSHA`；省略时在命令开始时将业务仓 `HEAD` 解析一次并冻结。显式目标只要求本地存在该完整提交对象，不要求属于任何分支历史。多服务可重复传 `--target`。常规入口统一使用 `--project` 读取 QA 仓已提交的 `qa/openapi/<service>/openapi.json`。`up_to_date` 表示当前领域 schema 下版本和输入一致，仍须查本次范围的[覆盖状态](coverage-manifest.md)，包括没有脚本的业务包。旧版本锁、旧布局或旧数据格式不能判为 `up_to_date`，须明确拒绝并提示重建。业务源码仓的目标提交在 `generate` 或候选开始时冻结为完整 SHA；执行期间业务仓再有新提交，不改变在途候选或目标，也不使候选失效，发布仍写冻结的 SHA，这些新提交由下一次 `version-check` 或 `generate` 作为新目标（新候选、新基线）处理。测试仓（QA 仓）的已提交 `HEAD`、映射和输入绑定仍按现有规则复核，不适用业务源码目标的冻结规则。

Agent 按[分支分析](case-matrix.md)决定业务包和角色，自动归属以已验收业务模块为依据。存在归属歧义时，使用可移植的临时 JSON 交付本次分析结论，随 `--business-plan <临时JSON>` 提交。单服务的字段如下。示意 ID、文件与行号须替换为冻结来源实际值。`evidence` 须覆盖每个端点。`operations` 可用精确的 `METHOD /路径模板` 引用操作。`roles` 可选，每项包含 `endpoint_id`、`role`、`reason` 及 `evidence`，用于记录已核实的 `excluded`、`test_support` 或 `requires_mock`。多服务用 `{"services":{"<服务>":{...}}}` 填写各设置。计划属于过程工件，不需要用户维护或提交。

```json
{"modules":[{"id":"package_id","name":"业务包名称","endpoint_ids":["ENDPOINT_ID"],"evidence":[{"file":"docs/biz-flow/示例服务/业务包.md","line":12}]}]}
```

自动提取不完整时，已验收模块、固定 HTTP 登记和相关原文能唯一对应的操作可自动归属。自动归属无法确认时，主 Agent 从 `grouping_candidates` 的 `protocol` 查看 `file`、`pointer`、`method`、`path`、`endpoint_id` 和 `obligation_ids`，用 `design_sources` 中的 `file`、`line` 和 `sha256` 查阅已验收原文。结合原文上下文确认该操作的归属，引用须来自该操作对应的登记范围。

用 `--business-plan` 提交有据的归属再准备候选。无法引用已提取的结构化分支时，在所属包的 `evidence` 中提供 `endpoint_id`、验收模块文档相对路径 `file`、`line`、`quote` 和完整文档 `sha256`。`quote` 是该行非空且不含敏感信息的原文片段。缺少验收、引用与冻结来源不一致或归属仍不明时，停止相关写入。用户无需为补证重写上游材料。

## 完成候选

1. 用 `devflow python-api generate --project <独立测试项目> --prepare` 准备候选。即使来源未变，也会续做尚未查证的已选范围。已查证但仍缺同一事实的事项保留结论，明确要求复核时加 `--revisit-pending` 重开。来源、协议、验收或归属变化时按受影响范围核对。一次生成不重复为同一材料准备候选，查询、检查及执行不会发起续做。保留 `candidate_project` 和 `candidate_id`，派发 `worker_scopes` 内的必需业务包。`allowed_worker_scopes` 还可包含授权范围内可选的初次生成包。正式服务 pin 在发布时更新，审核期间无需占正式项目锁。旧格式项目、旧锁或旧状态在触及相关资产时明确报不支持，不读取、不改写、不自动迁移；由操作员在运行时之外保存历史记录、归档旧生成资产后按新规范初始化。
2. 在候选中冻结业务包范围，按[模块委派](parallel-generation.md)收齐中文脚本、整包唯一 `data.json`、包文档、证据和真实回执。主 Agent 核对 API 契约层范围、分支和脚本/数据的双向覆盖，复核协议契约断言（声明的状态、媒体类型、响应结构或字段、错误码与错误结构）与恢复是否足以识别错误实现；场景业务结果层另核对业务结果断言、关联查询与补偿。静态检查 API 并冻结场景将复用的操作。仅更新场景时，所用 API 操作及绑定需已就绪。联合更新在同一候选内完成必要场景和全范围 `check`。
3. 按[场景流程](e2e-workflow.md)审核跨包或跨服务场景。自定义任务以 `--suite custom --service <主服务> --task <任务>` 明确选择，生成时可用 `--custom-data` 冻结测试仓已提交的输入。`contract-draft` 可将缺证项标 `review_required`，在覆盖索引报告 `pending` 并排除执行。`full-matrix` 只对所选 API 契约范围要求无未决项，有则阻塞发布；两者只是完成度档位，不是正负向开关。场景能否执行依本次安全门禁另行确认。
4. 输入变化分别评估：**OpenAPI 契约变化**（路径、方法、请求参数或 schema、响应状态码、媒体类型、响应结构、错误结构、安全声明）触发 API 契约用例重审，按受影响操作、包操作和参与服务反查关联的 API 契约用例；**设计业务分支变化**（已验收 biz-flow 的业务规则、拒绝、冲突、补偿、终态等）触发场景业务结果用例重审，反查 `qa/scenarios` 与 `qa/e2e` 的关联场景和自定义任务，列清增删改、缺口及复核范围。两类变化可同时发生，分别报告各自覆盖影响。人工修改 `data.json`、脚本或文档时走候选复核与重新绑定；依赖摘要变化、归属不明、人工冲突及未确认删除时停止。仅更新 API 时标记受影响的依赖待复核。删除前查所有引用。保持同包其他章节及人工内容，必要时按[业务包委派](parallel-generation.md)让唯一 owner 重整包内数据、脚本和说明的一致性。

## 持锁发布和恢复

通过必要门禁后，用 `devflow python-api publish-update --project <独立测试项目> --candidate <candidate_id>` 发布。CLI 持正式项目锁复核旧版本、文件摘要、QA 仓当前已提交 `HEAD` 和已提交映射、所有冻结输入和候选封印，最后写唯一版本文件。拟删除资产时按 CLI 支持的 `--confirm-deletions` 流程提交已获授权的删除。测试仓提交、映射、输入摘要变化或目标提交对象不能再解析时重新规划。候选不完整、检查失败或并发改动时保留正式资产和诊断。联合交付须收齐关联范围。

发布中断按本批回滚，恢复不完整时保留恢复记录并阻止相关执行。文档已验收但测试更新失败时，保留上游验收及原测试，报告两者状态。原测试执行前仍须复核原绑定。旧工作区不提供自动转换或双版本运行，操作员按[不兼容升级与旧项目重建](integration-policy.md#不兼容升级与旧项目重建)归档后重建。
