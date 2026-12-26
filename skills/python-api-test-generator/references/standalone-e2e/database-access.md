# 独立 E2E 的场景数据库控制与恢复

优先通过已授权的业务接口或测试控制面准备数据、验证结果。仅当这些入口无法建立必要
前提或验证持久化状态时，才依据固定提交证据评估数据库控制。数据库断言不得替代调用方
可观察的响应断言。

在场景定义的 `controls.database_control` 声明可用性、安全条件和操作依赖（字段见
[发现与控制策略](discovery-and-control-policy.md)）。每个操作需要可验证的精确选择器，
且 `expected_rows` 必须为 1；`exact_selector` 必须属于当前场景的隔离关联键或拥有资源。
标记 `usable` 需要源码证据；条件不明时保留阻塞，不得写成可用。生成或静态检查不得
连接数据库。

## 授权与执行

仅在得到显式授权的测试环境执行。运行时要求：

- `PYTHON_API_E2E_ENABLE_DATABASE_CONTROL=true`；
- `PYTHON_API_E2E_CONTROL_AUTHORIZATION_REF` 非空；
- `PYTHON_API_E2E_CONTROL_ENVIRONMENT` 与契约 `target_environment`、当前活动环境三者一致。

生产及受保护环境禁止执行；禁止在项目和报告中保存连接凭据、授权值或未脱敏数据。
旧 `E2E_*` 环境变量不再读取。

## 运行时接口

使用共享运行时 `toolkit.python_api_test_generator.e2e.runtime` 中的
`controlled_database_operations`（多操作）或 `controlled_database_state`（单操作）。
它们是上下文管理器，在 `with` 正文执行真实的业务触发、观察和断言，而不是在回调里直接
写业务结果：

- `controlled_database_operations(scenario, *, scenario_context, operations)`：`operations`
  是回调序列，每项给出 `id` 及 `snapshot`、`mutate`、`restore`、`verify_restored`，
  多操作时还需 `verify`；回调必须是当前模块的命名函数，不能是 lambda 或动态回调。
- `controlled_database_state(scenario, *, scenario_context, snapshot, mutate, restore,
  verify_restored)`：单操作形式，同样通过公共上下文执行；`snapshot(selector)` 返回原值，
  `mutate(selector)` 返回受影响行数，`restore(snapshot, selector)` 返回恢复行数，
  `verify_restored(snapshot, selector)` 返回布尔值。多操作的 `operations` 每项字段为
  `id`、`snapshot`、`mutate`、`restore`、`verify_restored`，并可按契约给出 `verify`。

执行时按契约依赖顺序逐项快照并执行限定操作，`mutate` 必须返回受影响的精确行数 1，
恢复按逆序执行并校验恢复结果。运行时要求目标环境匹配且未受保护，逐项记录
`database_control` 控制证据并绑定精确选择器关联键；恢复结果写入 `restoration` 事件。
条件不符、超出预期行数、清理或验证出错时停止并保留脱敏诊断。未验证恢复成功不得宣称
已恢复。SQL 只能在受控数据库模块或只读仓库中，必须参数化、使用精确 WHERE、禁止 DDL、
TRUNCATE、REPLACE 与模糊/子查询批量选择；场景和冒烟测试不得内嵌 SQL。静态门禁会按
回调角色和真实操作检查这些约束。

恢复失败时保留真实状态、归属与已尝试动作；报告不得转为成功。更多运行证据规则见
[执行证据](execution-evidence.md)。

## 组件直连（统一内核）

独立 E2E 的组件场景在场景定义的控制矩阵新增 `controls.component_controls`。
`status: usable` 时必须按执行顺序声明 `operations`；每项字段恰为 `id`、`action`
（`observe`/`prepare`/`cleanup`）、`source`、`resource`、`step_id`、`side_effect`
（观察为 `read`，准备与清理为 `write`）和 `data_ref`（`业务数据.json#/...`，只读当前
活动环境中的请求参数）。观察请求有 `selector`、`expect`，准备有 `operation`、`values`
以及更新/Redis 等需要的 `selector`，清理可带 `selector`。步骤的 `control` 指向
`component_controls`，`action` 绑定操作的 `id`；计划用途与步骤映射仍须完整。
每个 prepare 的实际拥有身份列入 `isolation.owned_resources`。可恢复项用
`kind: component-control`，`cleanup`/`restore`/`verify` 指向随后唯一一个可逆的
cleanup 操作（其 `cleanup` 字段通常与操作 ID 同名；若不同，由 `cleanup` 引用定位）；
`cleanup` 必须与随后同源同资源的 prepare 对应。顶层 `cleanup.actions`/`verifies`
覆盖 cleanup 及 prepare 的身份。Kafka prepare 不可撤销，以
`kind: component-retained` 声明精确拥有身份，不得声明 `cleanup`。恢复事件按这些
实际拥有身份的 `resources`（已回查恢复）和 `not_applicable`（仅留存）分别汇总，不混加。
清理失败的准备未获回查通过前不得计已恢复。旧 `database_control` 的安全契约及回调入口保持原样。

预检返回的 `_component_preflight` 仅保留操作计划、规范场景名和一次性会话引用；
连接配置与进程环境在进程内私有存储，首次组件调用消费引用。公开 `configuration`
不返回 `data_sources`，脚本不得记录或拼造内部运行上下文。

连接在活动环境文件的 `data_sources` 中，结构与业务包一致（`driver`、`resources`，
以及对应驱动的连接字段、独立冻结的 `allowed_targets`、`allowed_database(s)` 等）。
凭据、TLS 证书路径只写 `${ENV_VAR}`；TLS 主机名校验不得关闭。环境 `safety` 还需
`component_controls_allowed: true`、`test_environment: true`、`protected: false`，
写入另需 `side_effects_allowed: true` 和隔离 `namespace`。即使只读观察也要求本次逐次
授权：`PYTHON_API_E2E_ENABLE_COMPONENT_CONTROLS=true`、
`PYTHON_API_E2E_COMPONENT_CONTROL_AUTHORIZATION_REF` 非空，且
`PYTHON_API_E2E_CONTROL_ENVIRONMENT` 等于活动环境。

场景脚本只从 `toolkit.python_api_test_generator.e2e.runtime` 调用
`component_observe`、`component_prepare`、`component_cleanup`；每个调用只传
`scenario`、`scenario_context=...`、`project_root=...` 与已审核的
`operation_id=...`，原语按共享内核执行并返回脱敏结果。准备只暴露受控 key/句柄；
`{"$handle": "<prepare 操作 id>"}` 只能用于后续 `selector`，不接受响应插值、SQL、
原始驱动、连接、任意命令或凭据。场景、适配器和冒烟不得直接导入驱动或建立原始连接，
也不得自写 `component_controls` 控件回执。静态检查不解析真实凭据、不导入驱动、不建立
连接；预检只校验授权、配置、目标白名单和驱动安装。驱动缺失只阻止对应操作。

`cleanup_scenario` 在 `finally` 中先按统一内核逆序恢复尚未释放的组件写操作并独立回查，
再执行该场景的协议清理（组件拥有资源跳过协议回调）；即使业务在准备后中途失败也不会
跳过恢复。Kafka 留存与可恢复组件分开统计。报告和逐事件证据保留脱敏的驱动、资源、
动作、状态、有限轮询范围及恢复结果，不保存查询值、写入值、选择器值或原始异常。
