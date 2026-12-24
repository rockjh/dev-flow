# 独立 E2E 的跨服务集成与业务文档关联

## 使用关联测试仓的已验收业务文档

独立 E2E 项目可以只读消费测试仓 `docs/biz-flow/<service_id>/` 中已验收的业务文档。
显式核对测试仓与服务：关联映射按测试仓已提交分支读取，业务证据冻结在对应服务业务仓
本地同名分支的提交。核验文档、版本条目摘要，以及绑定同一仓库、分支和提交的本机全仓
`accepted` 回执与验证报告。局部验收、手改文件或缺回执均阻塞相应场景。

按各服务所用报告版本核查门禁。旧版正式五项报告在校验原有摘要和绑定后仍可复用，
布局标记为 `mermaid_layout=not_run`。新版验收须核对 `mermaid_render` 和 `mermaid_layout`
均通过。需要补做几何验收时，回到 biz-flow 工作流修订同一提交的候选。

安装版 `devflow python-api e2e-init`、`e2e-discover` 或 `e2e-generate` 公开关联取材
选项时，传入成对的 `--biz-flow-project <测试仓根>` 和 `--biz-flow-service <服务ID>`，
同时省略 `--design-root` 和 `--design-file`。关联模式的 `--biz-flow-ref` 使用相对于
测试仓的 `docs/biz-flow/<已验收主服务>/<文件>#<实际标题>`。若缺少该能力或未能验证，
报告受影响的场景和服务，停止该路径。独立 E2E 仍拥有自身的 `qa/e2e/` 生成目录，业务
文档和来源只读，绑定记录在统一版本锁 `qa/contracts/python-api-test-generator-version.json`
的 `e2e.biz_flow` 字段中。生成授权不包含执行授权。

## 边界

- `biz-flow-doc-generator` 维护业务文档、设计图和验收；独立 E2E 只读消费已验收文档，
  不生成或改写它们，也不修改业务源码。测试场景与脚本只写入本项目的 `qa/e2e/`。
- 独立时序图由 `sequence-diagram-generator` 负责；E2E 场景内嵌图受本领域文档门禁和
  [公共时序图规范](../diagram-conventions.md)约束，不另建独立图资产。
- 设计、协议、源码、配置和场景规格均读取本次固定的已提交快照；暂存、未提交删除和
  检出分支变化只作诊断（详见 [版本管理](version-management.md)）。

## HTTP 与 RPC

HTTP/GraphQL 调用只通过 `invoke_protocol` 使用正式协议中的操作；协议操作 ID、方法、
路径、参数、状态码与响应字段由协议发现产物提供，不能硬编码或猜测。RPC 只允许经
`read_only_rpc` 标记并有源码证据的只读适配器。异步消息/任务、调度作业通过
`control` 证据绑定 `step_id` 与 `protocol_ref`，由正式协议与场景契约共同约束。

## 消息

消息控制（`messages`）与调度作业（`scheduled_jobs`）必须声明 `side_effect: write`，
并具备可验证的 `planned_use`、源码证据与当前场景隔离。运行时需
`PYTHON_API_E2E_ENABLE_MESSAGE_PUBLISH`/`PYTHON_API_E2E_ENABLE_DANGEROUS_CONTROL` 及
对应授权引用。消息的接收/投递以可关联业务证据为准，不把投递成功当作完成；异步规则
需区分受理状态与最终业务状态，并用有限轮询等待最终结果。控制步骤必须通过受门禁的
公共适配器记录，不能直接写证据或直接执行未受控写操作。

## 数据库观测

数据库读取（`database_read`）只能使用只读仓库或受控数据库模块中的参数化只读 SQL，
不得替代业务响应断言。数据库控制（`database_control`）仅在业务接口或测试控制面无法
建立前提/验证持久化时使用，授权、精确单行选择器、逆序恢复与恢复验证见
[数据库访问与恢复](database-access.md)。两者都需要源码证据与控制矩阵中的语义匹配锚点。

## 缓存观测

缓存能力通过源码搜索类别 `cache` 与 `observability` 控制记录；缓存键等关联值必须由
当前场景拥有并在 `isolation.correlation_keys` 或 `owned_resources` 中声明。缓存读取属于
只读观察，不得承担写步骤；需要变更缓存时只能通过已授权的业务入口或受控适配器，并纳入
隔离、清理与恢复契约。

## 调度器与作业

调度作业（`scheduled_jobs`）需要源码证据证明触发/消费路径，步骤声明 `side_effect: write`
与正式协议操作，并按危险控制授权执行。时间推进、过期模拟只能通过受控 SQL 的
`purpose` 字段（`time_advance`/`expiry_simulation`）或已授权控制面完成，且必须由独立
业务步骤验证最终结果；不得用盲等或直接写最终业务结果替代。

## 动态配置、模拟与故障注入

动态配置、模拟与故障注入、测试/管理 API 属于危险控制：需要 `side_effect: write`、
源码证据、明确的隔离与恢复，并在运行时获得
`PYTHON_API_E2E_ENABLE_MUTABLE_CONFIGURATION` 或 `PYTHON_API_E2E_ENABLE_DANGEROUS_CONTROL`
及对应授权引用。Mock 由被测项目自身配置，生成器不改项目开关，不生成独立 Mock 文件；
只能声明为场景可用的控制路径并纳入清理恢复。控制能力缺失或无法证明隔离时保留阻塞，
不得降级为直接调用或伪造证据。

## 运行时诊断

`e2e-source-status` 只读比较各场景源码基线与当前仓库状态（`unchanged`、`affected`、
`dirty_review_required`、`full_rediscovery_required`），不写项目资产。实际运行诊断写入
`qa/e2e/artifacts/e2e-run.json` 与 `qa/e2e/artifacts/evidence/<run_id>/`，按
[执行证据](execution-evidence.md)区分准备、静态、冒烟、业务、恢复阶段，并保留脱敏的
失败位置与权威路径。安装版能力缺失时报告缺项和已完成的静态工作，不以旧命令或临时
网络执行冒充新领域执行和验证。
