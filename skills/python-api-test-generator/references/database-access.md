# 数据库与组件观察、准备及恢复

业务设计已经证明需要直接检查持久化结果或准备组件数据时，可使用安装版的 MySQL、Redis、Elasticsearch、Kafka 与本地 SQLite 受控组件操作，不因缺少 HTTP 查询接口而放弃测试。业务 API、离线协议和固定提交源码仍用于证明目标、资源、预期和恢复条件；不把代码现状或一次运行结果当作业务规范。只读取最小字段和本次资源对应数据，连接凭据只由受控运行时读取。

业务脚本只使用 `toolkit.python_api_test_generator.runtime` 的 `component_observe`、`component_prepare`、`component_cleanup`，并在 `scenario_step` 中按 `prepare`、`business`、`observe`、`cleanup`、`verify` 阶段调用。组件静态入参与到业务包同级 `data.json`，通过 `case_data()` 读取；连接和资源授权只放 `qa/env/<环境>.yaml` 的 `data_sources`。脚本不得写原始 SQL、自行连接或读取凭据，也不生成 `controls.json`。`component_observe` 可在准备阶段读取原值、在业务后核对结果、在清理后回查恢复；`component_cleanup` 和恢复回查必须在 `finally` 中。

读取要能定位精确单条资源并核对同一业务批次和关联键：MySQL 按主键或唯一键；Redis 按完整键；Elasticsearch 按 `_id` 或唯一字段的精确查询；Kafka 从**对应业务触发步骤之前**记录的分区 offset 读取，不加入业务消费组、不提交业务 offset。每条观察明确断言至少一条、精确条数或完整窗口内不存在，不能在首条命中后提前判定。组件观察补充业务 HTTP 结果，不替代响应对业务入口本身的验证。

组件原语的关键字均由当前 `scenario_step` 对应的 `data.json` 步骤或受控动态绑定提供。`component_observe` 的 `expect` 支持 `equals`（登记字段的精确比较）、`absent: true` 或 `exists: false`（按唯一键不存在），以及仅在已声明 `timeout_seconds` 内的有限轮询（`interval_seconds` 可选）；既不支持模糊匹配，也不会把类型不符或查询失败当作目标不存在。命令 `devflow schema python-api.component-source`、`python-api.component-operation` 和 `python-api.component-event` 可查看公开契约。

组件连接配置仅允许在 `qa/env/<环境>.yaml` 的 `data_sources` 中使用 `${ENV_VAR}` 引用凭据；目标白名单独立于实际连接变量，MySQL 还需 `allowed_databases`，Kafka broker 元数据也必须命中 `allowed_targets`。依赖按需安装：Python 可选依赖组为 `devflow[component-controls]`，npm 安装入口为 `npx dev-flow install --component-controls`（或设置 `DEVFLOW_COMPONENT_CONTROLS=1`）；默认安装不要求任何数据库驱动，缺少某个驱动只阻塞对应组件并在 `doctor` 中列为可选诊断。

Redis 资源须登记实际 `data_type`、`read_fields`、`write_fields`，聚合类型还须以 `max_items` 限制完整读取范围。string 的观察与准备使用 `value`；list 使用 `items`（顺序有意义）；set 使用排序后的 `members`；zset 使用按成员排序的 `members` 与 `scores`；hash 的准备值是需更新的登记字段映射，未列出的字段保持原值。哈希的 `fields` 不存在与字段值为空并不相同；观察不得把缺失字段当作匹配。覆盖已有 Redis 键须登记 `allow_update: true`。原键的绝对过期点优先于 `invoke` 之类测试行为，不能通过测试脚本延长寿命来伪造恢复。

Elasticsearch 的 selector 只能精确使用 `_id` 或登记的 `id_field`：前者按文档路径读取，后者使用有界的 `term` 查询并核对总数与唯一命中。写入新增专属文档并保存运行归属标记；修改已有文档须登记 `allow_update: true`，且只能修改带有本次运行归属标记的文档。清理、恢复使用当前版本条件写入，不把业务正常修改专属文档的版本变化视为冲突；归属标记缺失、他改或恢复回查不符时保留现场并报告失败。

MySQL 和 SQLite 的 `write.insert_columns`、`write.update_columns`、`write.delete` 决定脚本可写范围；登记 `owner_column`（或 `write.owner_column`）时该列须在 `read_columns` 中，由运行器写入本次运行身份并核对归属，脚本不能直接写该列，也不能修改或删除其他运行或非本次运行的记录。没有登记归属列的 SQL 资源禁止更新和显式 `delete`；只能新增、观察和 `restore` 本次准备写入且逐字段回查相符的行，新增须含可读取的非主键写入字段。不要通过精确主键假定已有业务行可以安全改写。当前 Redis、Elasticsearch 的显式 `delete` 未实现可核查归属，会被预检拒绝；使用准备资源的 `restore` 清理。

Kafka 观察可按登记的唯一 `key_field` 关联业务触发前的分区基线，`equals` 仅允许比较 `value_fields`；`count` 为真实匹配的新增消息精确条数，`absent: true` 必须给出 `timeout_seconds` 完整窗口。`max_messages`（1–10000，默认 1000）限制本次从基线起最多读取的新增记录数，超过上限失败。准备发布仅允许 `disposable: true` 的测试 Topic，不把发布消息计入业务观察；消息留存回执为 `not_applicable`，下游组件的清理仍需单独登记并验证。旧 SQLite `DataControls` 声明入口已适配到同一组件内核，现有 `data_controls` 回执字段与错误语义保留。

准备、业务回查、清理和恢复回查是不同步骤与回执。业务接口或消息消费者产生的组件数据也要纳入清理和恢复回查；只清理准备时创建的行不够。Kafka 消息不可撤销，回执记 `not_applicable`，不能宣称已清理消息，也不能因此跳过消费者在其他组件中产生的数据清理。

写入仅允许非受保护测试环境的明确授权和 `safety.side_effects_allowed: true`，资源可写列、目标、库名或 Topic 必须已在环境配置独立登记。执行前先在写入前持久化恢复意图；恢复按登记逆序，核对原值、归属或版本，无法证明归属、碰上并发修改或恢复回查不符时拒绝覆盖并单独报告 `restoration: failed`。Redis 保存原绝对过期点，原数据已过期时不复活；Elasticsearch 修改既有文档前需有可恢复依据。旧 SQLite 数据控制资产遵循现有版本规则，同一 SQLite 能力由该组件内核提供。

独立 `qa/e2e` 复用上述受控组件原语和统一配置/授权语义时，按[独立 E2E 数据库访问](standalone-e2e/database-access.md)声明 `component_controls.operations`、将写操作纳入拥有资源并在 `finally` 调用 `cleanup_scenario`；不把业务包 `data.json` 与环境文件两套布局混用。E2E 的旧 `database_control` 回调与语义保留，不能把 Kafka 留存记成恢复通过。
