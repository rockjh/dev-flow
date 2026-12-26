# 独立 E2E 运行证据

以当前项目 `qa/e2e/artifacts/e2e-run.json` 的脱敏报告为准。报告由
`devflow python-api e2e-run` 生成，原始逐事件证据位于
`qa/e2e/artifacts/evidence/<run_id>/`，只属于该次运行。

## 核对报告

先核对 `run_id`、`selected_scenario`、`static_only` 和 `stages`，确认报告属于本次运行
与所选场景：

- `stages` 依次包含 `workspace_inventory`、`dependency_topology`、`initial_configuration`、
  `runtime_probe`、`control_matrix`、`scenario_split`、`scenario_ownership`、
  `shared_integration`、`static`、`environment_tests`、`source_versions`、`collect`、
  `read_only_smoke`、`business`、`restoration`、`summary`；每项记录 `status`
  （`passed`/`failed`/`N/A`）与 `exit_code`。
- `--static-only` 只能证明完成的静态检查与收集，不能作为业务执行通过的证据；
  `business`、`restoration` 等阶段为 `N/A`。
- 报告还包含 `discovery`（仓库、拓扑、配置、运行探测与诊断）、`design`、`protocol`、
  `coverage`（设计规则与协议操作的覆盖/未引用项）、`exclusions`、`support_only`、
  `source_versions`、`scenarios`、`differences` 与 `evidence_diagnostics`。
- 每个场景条目记录 `owner`、`generation_mode`、`status`、`planned_controls`、
  `used_controls`、`endpoint_calls`、`business_entered`、`smoke`、`business`、
  `restoration`、`component_controls`（仅组件场景）、`step_results`、`execution_rate`、
  `coverage_rate`、`business_correctness` 与 `classification`。组件驱动事实不写入业务
  响应、查询或写入值；只有脱敏的源/资源标识、驱动、动作、状态和受控回执引用。

## 事件与判定

- 逐事件 JSON 文件只能由公共运行时写出，顶层固定为 `version`、`run_id`、`kind`、
  `scenario`、`details`，只接受本次运行目录中 `run_id` 匹配的事件。事件类型：
  `endpoint`（`phase` 为 `smoke` 或 `business`，需 `method`、`target_ref`、`status`、
  `summary`、`verified: true`；业务事件还须字面量 `step_id` 与 `protocol_ref`）、
  `business_entered`、`control`（`control_kind`、`action`、`correlation_ref`、
  `side_effect`，可带 `step_id`、`protocol_ref`、`protocol_path`；组件控制还带
  `component_action`、`source`、`resource`、`driver`、`status` 与受限驱动字段）、
  `component_control`（逐次驱动事实，含 started）、`step`
  （`step_id`、`status`、`reason`、`evidence`）、`restoration`（`status` 为
  `passed`/`failed`、`resources`，失败时带 `error`）。组件的 `restoration` 可带
  `not_applicable` 单独列出 Kafka 留存消息身份；该列表中的资源不计入恢复通过数，且
  不能与 `resources` 重叠。恢复阶段仅有留存、没有已验证可恢复资源时为 `N/A`，不宣称
  恢复通过；任一组件失败、资源缺失或验证未通过均为失败。
- 每个业务场景必须进入业务入口并有真实业务接口证据；执行过的步骤都要有与场景契约
  一致的逐步骤证据；写步骤必须产生与计划一致的控制证据，关联键必须来自本次隔离。
  控制缺失、意外关联、其他场景事件、证据结构错误或计划为 `executable` 的步骤被运行期
  改分类，都判业务证据不完整。
- 任一业务步骤报告 `product_gap`/`runtime_failure` 或阻塞分类时，场景按失败或部分执行
  报告；pytest 退出码非零、JUnit 未通过或证据不完整均不得计为通过。
- 恢复：对实际进入且包含写步骤的场景，汇总的 `restoration` 资源集合必须精确等于
  `isolation.owned_resources` 的 `identity` 集合，且全部状态为 `passed`；恢复失败或资源
  不一致使 `restoration` 阶段失败。未进入或未执行的场景不计恢复通过。
- 无环境、控制面不可用、前置条件失败、证据不全或恢复未验证时，报告具体影响，不将
  受阻场景计为通过。只读冒烟阶段失败或缺少只读证据时 `read_only_smoke` 失败。

## 交付

交付范围、运行 ID、失败位置、未决事项、恢复结论和权威报告路径。禁止在日志与报告中
输出凭据、原始令牌或敏感业务数据；报告与证据写盘前经过脱敏。执行需独立授权，详见
[运行入口](execution-script-policy.md)与[环境配置](execution-config.md)。生成、静态检查
与收集期间业务调用为零；不要复制运行时事件或报告到其他资产中。
