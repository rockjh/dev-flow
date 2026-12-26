# 独立 E2E 工作流

本文件只描述**独立 E2E 模式**：项目以 `<项目>/qa/e2e/` 为资产根，用
`devflow python-api e2e-*` 命令生成、检查和运行端到端场景。QA 测试仓的
`--suite e2e` 场景包流程见 [QA 端到端工作流](../e2e-workflow.md)，两者不要混用。

## 命令与顺序

```text
devflow python-api e2e-init --project <项目>
devflow python-api e2e-discover --project <项目>
devflow python-api e2e-generate --project <项目>
devflow python-api e2e-check --project <项目> --gate <stage>
devflow python-api e2e-source-status --project <项目>
devflow python-api e2e-run --project <项目>
```

- `e2e-init` 建立 `qa/e2e/` 资产目录、模板和统一版本锁的 `e2e` 段；带设计/协议输入时也会进入生成流程并可能返回原生任务交接，不能停在“初始化完成”。
- `e2e-discover` 只做只读文档与协议发现，输出候选、路径和歧义；不写资产。
- `e2e-generate` 从已确认的设计/协议证据物化分析产物与场景起始资产；多场景会返回 `tasks_prepared` 的原生所有者任务。
- `e2e-check` 按门禁阶段验收；`--host-results` 先收集当前会话原生所有者回执（或明确授权的串行结果），再执行门禁。
- `e2e-source-status` 只读比较各场景记录的源码提交与当前仓库状态；输出 `unchanged`、`affected`、`dirty_review_required` 或 `full_rediscovery_required`。
- `e2e-run` 执行有序静态门禁、只读冒烟、业务执行与恢复汇总；生成不授权执行。

通用选项：`--design-root` / `--design-file`、`--openapi-root` / `--openapi-file`、
`--runtime-url` / `--protocol-url`；关联已验收 biz-flow 时使用成对的
`--biz-flow-project <测试仓根>` 与 `--biz-flow-service <服务ID>`，并省略显式设计输入。
`e2e-generate` 支持 `--delegate`（单场景也准备原生任务）与 `--serial-approval <state JSON>`。
`e2e-check` 的 `--gate` 见下文；`e2e-run` 支持 `--scenario <中文场景名称>` 与 `--static-only`。
`e2e-init` 的文档确认选项为 `--requirement`、`--requirement-source user|design|biz-flow`、
`--biz-flow-ref`、`--confirm`、`--reject`、`--confirmation-summary`。

## 契约追踪

每条业务规则应能沿下列链条落到证据，不允许凭空补造：

```text
设计规则 -> 正式协议入口与模型 -> 设计状态变化/结果 -> 设计关联键
         -> 支持性观察方式 -> 控制方式 -> 清理/恢复
```

生成输入只来自用户授权的固定提交设计、正式协议与已提交源码。协议只定义调用结构，
业务预期来自设计；源码只补充构造、观察与恢复的可行路径。缺失、冲突或证据不足时保留
`manual_confirmation`、`conflict`、`missing_evidence` 等诊断并停止对应生成，不能猜测。

覆盖分两层，独立 E2E 属于**场景业务结果范围**：依据已验收 biz-flow 业务设计，覆盖业务成功、业务规则拒绝、业务冲突、幂等/并发、依赖故障、补偿/回滚、异步终态，断言最终业务状态、同一资源回查、关联数据、消息或补偿结果。API 契约范围（`qa/api/`）依据冻结 OpenAPI 覆盖成功响应与协议声明的失败响应，独立 E2E 不替代它，也不与其混算。场景需覆盖设计中的业务异常、补偿和最终状态，不只覆盖成功路径；设计中的 `branches`/`exceptions` 与业务拒绝、冲突、补偿分支由场景层覆盖。详见[分层矩阵](../case-matrix.md)。

## 资产根

以下路径均相对于项目根（`--project` 仍传项目根）：

```text
qa/e2e/analysis/       workspace.yaml、design-rules.yaml、protocol-rules.yaml、
                       logic.yaml、scenario-plan.yaml、exclusions.yaml
qa/e2e/configuration/  config.yaml、environments/<active_environment>.yaml、value-resolution.yaml
qa/e2e/scenarios/<中文业务名称>/
                       场景定义.yaml、业务数据.json、业务流程图.md、test_<中文业务名称>.py
qa/e2e/docs/e2e/       每个场景的 Markdown 文档
qa/e2e/checks/         静态检查与环境测试；checks/runtime/ 放只读冒烟模块
qa/e2e/artifacts/      权威报告与证据；e2e-run.json、evidence/<run_id>/
qa/e2e/shared/         共享适配器
qa/e2e/.devflow/       e2e-document-state.json（文档门禁状态）
qa/e2e/.e2e-state/     <gate>.json 门禁摘要与 session.json
qa/contracts/python-api-test-generator-version.json   唯一版本锁（e2e 段）
```

项目根只保留 `pyproject.toml`、`run-e2e.bat`、`run-e2e.sh`；不创建
`qa/e2e/scripts/`，也不复制门禁引擎或运行时。运行后的权威报告路径为
`qa/e2e/artifacts/e2e-run.json`。领域 schema 名统一为
`python-api.e2e.*`（如 `python-api.e2e.scenario`、`python-api.e2e.host-task`、
`python-api.e2e.host-results`、`python-api.e2e.serial-approval`），用
`devflow schema python-api.e2e.<name>` 查询。

## 场景定义

每个 `qa/e2e/scenarios/<中文业务名称>/场景定义.yaml` 是该场景的权威定义。顶层必须严格使用
以下分区：`meta`、`generation`、`readiness`、`preconditions`、`constructability`、
`integrations`、`controls`、`isolation`、`steps`、`cleanup` 和 `source`。

```yaml
# 用途：定义一个业务 E2E 场景的来源、控制、步骤和恢复契约；禁止保存凭据或连接值。
meta:
  id: <STABLE_SCENARIO_ID>          # ^[A-Z][A-Z0-9_]+$
  name: <中文业务名称>
  status: pending_environment       # ready | pending_environment | contract_blocked
  actor: <业务参与者>
  participants: [<participant-service-a>, <participant-service-b>]

# 生成职责：owner 与 host_task 由 CLI 校验收集后写入，不能手填冒充。
generation:
  mode: delegated                   # delegated | main_agent | sequential_degraded
  owner: <actual-child-agent-id>
  write_scope: qa/e2e/scenarios/<中文业务名称>
  degradation_reason: null
  host_task:
    run_id: <frozen-run-id>
    task_id: <frozen-task-id>

# 就绪判定：四项状态共同决定 meta.status，blockers 只写缺口而不写敏感值。
readiness:
  source_contract: confirmed        # confirmed | blocked
  safe_control: confirmed           # confirmed | blocked
  runtime_configuration: missing    # confirmed | missing
  test_data: missing                # confirmed | missing
  blockers:
    - connection:<MISSING_ENDPOINT_ENVIRONMENT_VARIABLE_NAME>
    - business_data:<MISSING_BUSINESS_DATA_VARIABLE_NAME>

# 业务前置：只写可验证条件，不写连接信息。
preconditions:
  - <design-defined-precondition>

# 可构造性：每个前置与步骤都按顺序完整评估全部 11 类候选路径。
constructability:
  preconditions:
    - id: <design-defined-precondition>
      data_ownership: test_owned    # test_owned | environment_owned | not_data
      constructible: true
      candidates: <11 类候选矩阵，见下文>
  steps:
    - step_id: <step-id>
      candidates: <同一候选矩阵，绑定本步骤的真实证据>

# 运行依赖：类型和 ID 均来自工作区发现，不限定具体技术。
integrations:
  services: [<discovered-service-id>]
  components:
    - id: <discovered-component-id>
      type: <discovered-component-type>
      required: true

# 控制矩阵：10 类控制都必须完成评估，即使能力不存在；decision 单独声明。
# component_controls 只在组件直连场景声明 operations；字段见数据库访问参考。
controls:
  public_api: {status: usable, assessment: <source-backed-conclusion>, evidence: [<repo>#<symbol>], planned_use: [<business-action-symbol>]}
  test_or_admin_api: {status: not_found, assessment: <searched-locations>, evidence: [<repo>#<search>], planned_use: []}
  mocks_and_faults: {status: not_applicable, assessment: <conclusion>, evidence: [], planned_use: []}
  dynamic_configuration: {status: not_applicable, assessment: <conclusion>, evidence: [], planned_use: []}
  scheduled_jobs: {status: not_applicable, assessment: <conclusion>, evidence: [], planned_use: []}
  messages: {status: not_applicable, assessment: <conclusion>, evidence: [], planned_use: []}
  database_read: {status: usable, assessment: <conclusion>, evidence: [<repo>#<symbol>], planned_use: [<business-evidence-symbol>]}
  database_control:
    status: not_applicable
    assessment: <conclusion>
    evidence: []
    planned_use: []
    safety: null                    # usable 时必须给出有界控制安全契约
  observability:
    status: usable
    assessment: <conclusion>
    evidence: [<repo>#<symbol>]
    planned_use: [<business-evidence-symbol>]
    correlation_keys: [<design-defined-correlation-symbol>]
    business_evidence: [<observable-outcome-symbol>]
    recovery: [<idempotent-recovery-symbol>]
  decision:
    safe_control_path: true
    blockers: []

# 隔离边界：关联键、资源和可变控制必须由当前场景真正独占；锁名称不能替代隔离证明。
isolation:
  namespace: <scenario-unique-namespace>
  correlation_keys: [<scenario-owned-correlation-reference>]
  owned_resources:
    - kind: <record|message-client|cache-key|file|other>
      identity: <scenario-unique-resource-reference>
      cleanup: <idempotent-cleanup-symbol>
      restore: <restoration-symbol>
      verify: <restoration-verification-symbol>
  mutable_controls: []              # 必须是 owned_resources identity 的子集
  serial_lock: null                 # 通用门禁不接受共享串行锁

# 业务步骤：control 必须引用控制矩阵类别，side_effect 决定运行时门禁。
steps:
  - id: <step-id>
    action: <business-action-symbol>
    control: public_api
    side_effect: write              # none | read | write
    design_rule_id: <DESIGN_RULE_ID>
    protocol_ref: <FORMAL_PROTOCOL_OPERATION_ID>
    phase: final_business           # request | message_acceptance | processing | final_business | side_effect
    data_ref: 业务数据.json#/<json-pointer>
    expect: [<business-outcome-symbol>]
    status: executable              # executable | environment_missing | authorization_missing | control_gap | product_gap
    status_reason: <design-and-execution-support-backed-reason>
    evidence: [<repository-id>#<source-symbol>]

# 清理恢复：动作必须来源明确、幂等且按资源创建顺序立即注册。
cleanup:
  strategy: <api|fixture|control|composite>
  actions: [<cleanup-symbol>]
  verifies: [<restoration-evidence-symbol>]

# 源码基线：每项对应一个参与本场景的仓库。
source:
  - repo: <repository-id>
    commit: <40-character-git-sha>
    anchors: [<source-symbol>]
```

### 可构造性候选矩阵（11 类）

`constructability.preconditions[*].candidates` 与 `constructability.steps[*].candidates` 都必须
**恰好**覆盖以下 10 个 `kind`，每项字段固定为
`kind`、`status`、`component`、`consumer_source`、`control`、`side_effect`、`trigger`、
`observation`、`isolation`、`cleanup`、`impact`、`recovery`、`evidence`：

```text
public_api, test_or_admin_api, database_control, messages, scheduled_jobs,
mocks_and_faults, dynamic_configuration, existing_test_data, database_read, observability
```

- `status`：`usable`、`unusable` 或 `not_found`；`evidence` 必须解析到本场景 `source` 锚点
  （或只读运行探测的 `runtime_probe:*` 引用），不能写空。
- `usable` 且 `side_effect: write` 的候选必须引用本场景 `isolation` 中的隔离标识，以及
  `cleanup` 中的清理/恢复动作，证明写入探针真正被隔离并可恢复。
- 前置 `data_ownership: test_owned` 且 `constructible: true` 时，必须至少有一个可用的非
  `existing_test_data` 构造路径，且不得把可构造测试数据声明成 `business_data:` 缺失。
- `step.status` 为 `executable`、`environment_missing` 或 `authorization_missing` 时，该步骤
  必须至少有一条 `usable` 候选；`control_gap` 或 `product_gap` 时全部候选都必须是
  `unusable` 或 `not_found` 并已给出证据。`runtime_failure` 只能由运行时产生，不能写入
  静态场景定义。
- `contract_blocked` 至少要有一个前置或步骤的全部候选都被证据关闭。

## 控制矩阵与步骤

- 控制类别：`public_api`、`test_or_admin_api`、`mocks_and_faults`、`dynamic_configuration`、
  `scheduled_jobs`、`messages`、`database_read`、`database_control`、`observability`，外加
  `decision`。每类都必须有 `status`、`assessment`、`evidence`、`planned_use`；`observability`
  还必须有 `correlation_keys`、`business_evidence`、`recovery`；`database_control` 必须有
  `safety`（未使用时为 `null`）。
- `evidence` 必须是当前场景 `source` 锚点，且与控制能力语义匹配（例如 `messages` 必须
  定位到消息生产/消费源码，`database_read` 必须定位到数据库读取逻辑）。
- 非 `usable` 控制不得有 `planned_use`。`planned_use` 必须映射到对应步骤的 `action` 或
  `expect`；每个非 `control_gap`/`product_gap` 的步骤 `action` 都必须进入其控制类别的
  `planned_use`（`observability` 覆盖全部步骤的 `action` 与 `expect`）。
- 写步骤只能使用 `public_api`、`test_or_admin_api`、`mocks_and_faults`、
  `dynamic_configuration`、`scheduled_jobs`、`messages`、`database_control` 中的控制；
  `test_or_admin_api`、`mocks_and_faults`、`dynamic_configuration`、`scheduled_jobs`、
  `messages`、`database_control` 只要出现在步骤中就必须声明 `side_effect: write`。
  `database_read` 与 `observability` 不得承担写步骤。
- `decision.safe_control_path: true` 且 `blockers: []` 才允许场景成为 `ready`；`ready`
  还要求 `observability` 为 `usable`，运行配置与测试数据均 `confirmed`。
- 所有 `not_found`/`not_applicable` 的控制仍必须写入矩阵并给出搜索范围与结论，不能省略。
- 分配前由主 Agent 保存控制矩阵作为发现状态；分配后场景所有者复核并只能收紧或按源码
  修正。安全控制决策变化时必须在生成代码前返回主 Agent 审查。

## 隔离、清理与来源

- 写步骤必须至少声明一个 `owned_resources`；`namespace`、`correlation_keys`、
  资源 `identity` 在所有场景间不得冲突。
- 资源 `cleanup` 与 `restore` 必须进入 `cleanup.actions`，`verify` 必须进入
  `cleanup.verifies`；`cleanup.actions` 与 `cleanup.verifies` 都不得为空。
- `serial_lock` 只能是 `null`，通用门禁不接受未验证的共享串行锁。
- `source` 中每个仓库的 `commit` 必须等于 `qa/e2e/analysis/workspace.yaml` 的发现快照；
  锚点必须在该提交中真实存在。拓扑中 `relevant: true` 的仓库都必须被场景 `source` 覆盖。
- 写步骤的 `action`、`expect` 必须可追溯到 `design_rule_id`；协议调用步骤必须带
  `protocol_ref` 且属于该设计规则映射的协议操作；业务成功步骤不能只断言 HTTP 状态等
  传输结果。异步规则必须覆盖接入与最终阶段，并区分 `acceptance_status` 与 `final_status`。
- 设计中的业务异常、拒绝、冲突、依赖故障、补偿回滚分支必须映射到场景步骤并断言最终
  业务状态、关联数据、消息或补偿结果，不能只覆盖成功路径；协议声明的失败响应由 API
  契约用例覆盖，场景不重复枚举参数组合。业务回查与恢复回查分开。
- 每条设计规则都要映射到场景步骤，或由 `qa/e2e/analysis/exclusions.yaml` 中经用户批准的
  排除项覆盖（排除项必须有精确范围、`reason`、`manual_followup` 与受影响设计范围）。

## 文档门禁

`e2e-init`、`e2e-generate`、`e2e-check`、`e2e-source-status`、`e2e-run` 都先运行文档门禁；
状态保存在 `qa/e2e/.devflow/e2e-document-state.json`。

- `qa/e2e/docs/e2e/*.md` 每个场景文档必须以 Markdown 标题（1–3 级）声明场景，并按顺序包含
  以下中文（或对应英文）小节且内容非空：`场景名称`、`测试目标`、`业务入口`、`前置条件`、
  `测试数据`、`关键步骤`、`预期结果`、`异常和补偿`、`biz-flow 引用`、`Mermaid 时序图`。
- 文档内 YAML 元数据必须提供 `id`、`name`、`document`（等于相对项目根的真实路径）、
  `owner`、`status: active` 与至少一个 `biz_flow_refs`（`docs/biz-flow/` 下真实存在的
  Markdown 标题）。文档中不得出现凭据或环境变量赋值样式，也不得复制测试代码块。
- 每个场景文档**恰好一个** Mermaid `sequenceDiagram`，必须含 `autonumber`、请求与响应消息、
  真实参与者及配对激活；`alt/else` 分支必须标注“分支1/分支2”等，每个分支有独立结果；
  关键结果行需同时表达“协议成功/协议失败”、落库/未落库以及投递/未投递语义；
  降级或非中断观察使用 `Note`；消息文字不得压线，长标签用显式 `<br/>` 折行。
  渲染后按 [公共时序图规范](../diagram-conventions.md) 运行已安装 Skill 的
  `scripts/verify-layout.mjs` 校验几何。
- 文档中的场景 `id` 必须与 `场景定义.yaml` 的 `meta.id` 一一对应且不重复；YAML 的
  `meta.name` 必须与 Markdown 标题一致。
- 状态机：`draft` → `awaiting_confirmation`（带候选）→ `confirmed` → `generated`；
  `--reject` 回到 `draft`。未确认（`draft`/`awaiting_confirmation`/`missing`）不能进入生成
  或检查。`--requirement` 与其来源一一对应，`biz-flow` 来源必须给出真实的
  `--biz-flow-ref docs/biz-flow/<文件>#<标题>`。
- 文档基线：`qa/e2e/.devflow/...` 记录 `pending_changes`；基线来自统一版本锁
  `e2e.document_baseline.git_commit`。只有文档门禁和下游门禁通过后才推进；首次基线为
  `null` 的原生运行可以通过 `e2e-check --host-results` 完成收集与验收后建立，不能借
  `e2e-init`、`e2e-source-status` 或聚合 `--gate contracts` 提前推进。
- 基线之后的源码变更按 `git diff --name-status <baseline> HEAD` 分析；`qa/e2e/` 下资产、
  `qa/contracts/python-api-test-generator-version.json` 等生成物不算源码影响，`docs/biz-flow/`
  仍按业务文档影响处理。未知提交文件按源码影响处理。存在源码变更但没有相应
  `qa/e2e/docs/e2e/` Markdown 更新时，增量门禁报 `DOCUMENT_INCREMENTAL_UPDATE_REQUIRED`。
- 工作区存在未提交的源码变更时，`e2e-check` 报 `DOCUMENT_RELEVANT_DIRTY_SOURCE`（
  `e2e-source-status` 仍可只读诊断）。`qa/e2e/` 与 `qa/` 下的生成资产、状态不算源码脏文件。

## 门禁阶段与判定

`e2e-check --gate` 接受：

```text
workspace_inventory -> dependency_topology -> initial_configuration -> runtime_probe
-> control_matrix -> scenario_split -> scenario_ownership -> shared_integration -> static
```

- 前四个是发现门禁，随后四个是契约门禁，最后 `static` 是静态检查。每个有序阶段校验
  上一阶段的内容寻址摘要（`qa/e2e/.e2e-state/<gate>.json`）与 `session.json` 的顺序，
  会话在一小时内有效，任何跳步、过期或输入变化都要求从 `workspace_inventory` 重新开始。
- 聚合参数 `--gate discovery`、`--gate contracts`、`--gate static`、`--gate all` 只用于诊断：
  聚合 `discovery`/`contracts`/`all` 不写阶段摘要，也不能授权 `static`；只有按顺序通过
  到 `shared_integration` 后，`--gate static` 才被接受。
- `e2e-run` 自动按顺序执行上述全部门禁，然后依次做 `environment_tests`、`source_versions`、
  `collect`、`read_only_smoke`、`business`、`restoration`、`summary`；`--static-only`
  在 `collect` 通过后停止，只证明静态完整。
- 任一必需阶段失败都返回非零并保留诊断；聚合通过不能替代有序通过。不能为了跳过门禁
  而删除 `host_task`、改写 `mode` 或手填 `owner`。
- `e2e-check --host-results <state JSON>` 在门禁前收集原生/串行结果；收集成功不等于领域
  验收通过，仍需继续有序阶段。

## 业务数据与 YAML 注释

`业务数据.json` 按环境隔离，顶层键是精确环境名，每个环境对象只放本场景的输入数据；
步骤的 `data_ref` 严格为 `业务数据.json#/<json-pointer>`，只在活动环境根对象内按 RFC 6901
解析。所有环境必须暴露相同的逻辑数据路径。实际输入应保留源码/协议可构造的字面量或
合成模板；完全由 `${ENV_VAR}` 占位符组成的被引用子树无效，只有确实由环境负责的数据才
使用精确占位符。业务数据不得保存 URL 或 SQL 文本，不得含凭据或敏感值。

`qa/e2e/analysis/workspace.yaml`、`qa/e2e/configuration/config.yaml`、
`qa/e2e/configuration/environments/*.yaml` 与各 `场景定义.yaml` 受 YAML 注释门禁约束：
首个非空行必须是中文用途或敏感值说明注释；每个顶层块键之前必须有一行说明注释。
重写 YAML 后同样要保持这些注释，不能丢失用途头。

## 最终报告

分别报告：任务准备、子代理执行/串行分析、结果收集、领域验收（发现/契约/静态）以及
实际运行（只读冒烟、业务、恢复）。说明命令、退出码、环境、场景、设计规则与协议覆盖、
未决项、失败阶段、恢复结论和权威脱敏路径。收集成功、聚合 contracts 通过或
`--static-only` 通过都不能报告为业务执行通过。证据缺失、目标不安全、所有权不明确或
门禁失败时停止相关操作，保留脱敏诊断，不猜测结论。
