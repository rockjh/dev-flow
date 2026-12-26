# 独立 E2E 的工作区发现与控制策略

独立 E2E 的发现产物位于 `qa/e2e/analysis/workspace.yaml`，受
`python-api.e2e.workspace` schema 与 `devflow python-api e2e-check --gate discovery`
约束。发现只读，不发起业务请求；默认也不探测运行环境。控制矩阵与受控 SQL 的规则
与 [工作流](workflow.md) 配套使用。

## 工作区契约

```yaml
# 用途：记录工作区、依赖、配置和只读运行探测证据；禁止保存凭据值或业务数据。
schema_version: 1

# 工作区清单：列出扫描范围内全部仓库、构建工程、模块和已有 E2E 工程。
inventory:
  roots:
    - <workspace-root-reference>
  repositories:
    - id: <repository-id>
      root: <relative-or-resolvable-path>
      commit: <40-character-git-sha>
      build_files:
        - <build-descriptor-path>
      modules:
        - id: <module-id>
          path: <module-path>
          kind: <application|sdk|starter|client|facade|library|e2e|other>
  existing_e2e:
    - <relative-path>

# 依赖拓扑：每条边必须有构建描述或源码调用证据。
topology:
  nodes:
    - id: <repository-id>:<module-id>
      relevant: true
  edges:
    - from: <node-id>
      to: <node-id>
      mechanism: <build|http|rpc|message|database|cache|job|configuration|embedded>
      evidence:
        - <from-repository-id>#<source-anchor>
  searches:
    http_rpc:
      queries: [<search-expression-or-symbol-family>]
      evidence: [<repository-id>#<source-anchor>]
      conclusion: <source-backed-conclusion-or-explicit-not-found>
    messages:
      queries: [<search-expression-or-symbol-family>]
      evidence: []
      conclusion: <source-backed-conclusion-or-explicit-not-found>
    database:
      queries: [<search-expression-or-symbol-family>]
      evidence: []
      conclusion: <source-backed-conclusion-or-explicit-not-found>
    cache:
      queries: [<search-expression-or-symbol-family>]
      evidence: []
      conclusion: <source-backed-conclusion-or-explicit-not-found>
    jobs:
      queries: [<search-expression-or-symbol-family>]
      evidence: []
      conclusion: <source-backed-conclusion-or-explicit-not-found>
    configuration:
      queries: [<search-expression-or-symbol-family>]
      evidence: [<repository-id>#<source-anchor>]
      conclusion: <source-backed-conclusion-or-explicit-not-found>

# 配置发现：只记录非敏感值或敏感值来源；precedence 稳定列出来源，同一 owner 内从低到高排列。
configuration:
  sources:
    - id: <configuration-source-id>
      owner: <node-id>
      kind: <file|profile|environment|config-center|command-line|local-override|other>
      location: <path-or-non-secret-reference>
      profile: <profile-or-null>
      overrides: [<lower-priority-source-id>]
      evidence: [<repository-id>#<source-anchor>]
  precedence:
    - <configuration-source-id>
  services:
    - id: <service-id>
      owner: <node-id>
      port: {value: <non-secret-value-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
      context_path: {value: <non-secret-value-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
      health: {value: <non-secret-value-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
      openapi: {value: <non-secret-value-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
  data_sources:
    - id: <data-source-id>
      owner: <node-id>
      type: <discovered-type>
      name: {value: <non-secret-value-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
      connection_source: {reference: <credential-or-config-reference-only>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
  middleware:
    - id: <middleware-id>
      owner: <node-id>
      capability: <messages|cache>
      type: <discovered-type>
      logical_name: {value: <non-secret-name-or-null>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
      connection_source: {reference: <credential-or-config-reference-only>, effective_source: <configuration-source-id>, resolution: <resolved|unresolved>, source_key: <exact-key>}
  controls:
    - id: <control-id>
      owner: <node-id>
      capability: <jobs|test_or_admin_api|mocks_and_faults|dynamic_configuration|scheduled_jobs>
      type: <mock|test-api|fault-injection|job|dynamic-config|other>
      source: <repository-id>#<source-anchor>

# 运行探测：用户未说明服务已启动时 outcome 必须为 not_requested。
runtime_probe:
  requested: false
  outcome: not_requested
  blockers: []
  listeners: []
  processes: []
  associations: []
  read_only_smoke: []

# 阶段门禁：仅在相应证据完整后由主代理置为 true。
gates:
  inventory_complete: true
  topology_complete: true
  configuration_complete: true
  runtime_probe_complete: true
```

`schema_version` 必须为 `1`；`runtime_probe` 可以带有只读探测工具产生的附加字段
（`component_probes`、`protocol_candidates`、`protocol_sources`、`classifications`、
`failure_details`、`configuration_checks`）。`gates` 的四个布尔值必须全为 `true`。

## 清单与拓扑

1. 枚举 `inventory.roots` 下全部 Git 仓库、构建工程、模块与已有 E2E 工程，遗漏会被
   `inventory-*-complete` 拒绝。仓库必须有 `.git`，提交必须存在；构建描述必须位于仓库内
   且能解析出工程或依赖语义；模块路径必须存在。`build_files` 与模块条目不能凭空省略。
2. 为每个模块建立 `repository-id:module-id` 拓扑节点，节点集合必须与模块清单完全一致。
   每条依赖边必须给出机制和 `from` 仓库中的源码或构建证据，不允许自环、重复边，也不能
   漏掉构建描述声明的本地模块依赖。
3. 六个 `topology.searches` 类别（`http_rpc`、`messages`、`database`、`cache`、`jobs`、
   `configuration`）都必须有查询、证据与结论。源码扫描发现某类别信号时证据不得为空；
   锚点必须邻近匹配机制的源码，并能归属到具体模块。确实不存在时在 `conclusion` 中写
   明确的 not found 结论。
4. 配置只记录非敏感值与引用。每个值给出 `effective_source`、`source_key` 与
   `resolution`（`resolved`/`unresolved`）；连接信息只能记录凭据或配置引用，不能写凭据值。
   `precedence` 按从低到高列出配置来源，与 `overrides` 一致。
5. `gates.*` 仅在对应证据完整后置为 `true`，由主 Agent 负责；`e2e-check --gate
   workspace_inventory|dependency_topology|initial_configuration|runtime_probe` 按顺序校验。

## 只读运行时探测

默认 `requested: false`、`outcome: not_requested`，空列表即可。只有用户明确要求并
授权只读探测时才记录真实观察；结果分为 `completed` 或 `blocked`，不允许伪造。

```yaml
processes:
  - id: <process-id>
    pid: <positive-observed-process-id>
    command_reference: <non-secret-command-or-artifact-reference>
    startup_arguments: [<non-secret-effective-argument>]
    working_directory: <observed-working-directory-reference>
    profile: <effective-profile-or-null>
    evidence: [<read-only-observation>]
listeners:
  - id: <listener-id>
    host: <observed-local-bind-or-loopback-host>
    port: <observed-port>
    protocol: <observed-protocol>
    evidence: [<read-only-observation>]
associations:
  - process: <process-id>
    listener: <listener-id>
    node: <topology-node-id>
read_only_smoke:
  - node: <topology-node-id>
    method: <GET|HEAD|READ>
    target_ref: <credential-free-local-url-or-source-proven-read-reference>
    result: <status:NNN-for-http-or-bounded-read-result>
configuration_checks:
  - id: <service-or-component-id>
    node: <topology-node-id>
    profile: <effective-profile-or-null>
    sources: [<low-to-high-source-id>]
    effective: <confirmed|unconfirmed>
    evidence: [<runtime-behavior-or-read-only-observation>]
```

只读探测只允许本地绑定/回环地址、`GET`/`HEAD`/`READ` 方法、已由源码证实的只读目标；
不得触发副作用或访问外部地址。运行探测门禁会重新核对当前系统监听、进程与工作目录，
不一致或已过期时阻塞。没有授权或探测失败时保留 `blocked` 与脱敏原因，不能把它们写成
已完成。

## 控制矩阵与受控 SQL

控制矩阵在 `场景定义.yaml` 的 `controls` 中逐类评估（10 类控制 + `decision`），
类别、状态、证据与步骤映射的完整规则见 [工作流](workflow.md)。发现阶段先在工作状态
记录控制评估并据此决定实现是否安全；分配后由场景所有者复核，只能收紧或按源码修正。

`database_control` 只在业务接口或测试控制面无法准备/验证必要状态时评估，且每个操作
都必须有可验证的精确选择器、`expected_rows: 1` 与可逆恢复。数据库断言不得替代调用方
可观察的响应断言。`safety` 未使用时为 `null`；可用时为以下两种形状之一：

```yaml
# 单操作：所有字段均为必填字符串（expected_rows 必须为 1，authorization_required 必须为 true）
safety:
  authorization_required: true
  target_environment: <exact-test-environment>
  purpose: <preparation|time_advance|expiry_simulation|state_trigger>
  consumer_source: <repository-id>#<source-symbol>
  exact_selector: <scenario-owned-selector-symbol>
  expected_rows: 1
  snapshot: <snapshot-operation-symbol>
  mutation: <bounded-control-operation-symbol>
  trigger: <business-trigger-or-wait-symbol>
  verification: <business-verification-symbol>
  restoration: <restoration-operation-symbol>
  restoration_verification: <restoration-verification-symbol>
```

```yaml
# 多操作：公共字段 + trigger/verification + 非空有序 operations
safety:
  authorization_required: true
  target_environment: <exact-test-environment>
  purpose: <preparation|time_advance|expiry_simulation|state_trigger>
  trigger: <business-trigger-or-wait-symbol>
  verification: <business-verification-symbol>
  operations:
    - id: <operation-id>
      depends_on: []                 # 只能引用此前声明的操作 ID
      consumer_source: <repository-id>#<source-symbol>
      exact_selector: <scenario-owned-selector-symbol>
      expected_rows: 1
      snapshot: <snapshot-operation-symbol>
      mutation: <bounded-control-operation-symbol>
      verification: <post-mutation-verification-symbol>
      restoration: <restoration-operation-symbol>
      restoration_verification: <restoration-verification-symbol>
```

约束：

- `exact_selector` 必须属于当前场景 `isolation` 的 `correlation_keys` 或拥有资源标识；
  `consumer_source` 必须解析到场景源码锚点且语义属于数据库/作业消费逻辑；单操作的
  `snapshot`、`mutation`、`trigger`、`verification`、`restoration`、
  `restoration_verification` 都必须出现在场景的前置、步骤动作/预期或清理动作中。
- 受控 SQL 只能准备或推进测试状态，必须由独立的正常业务步骤以 `trigger` 动作触发并
  以 `verification` 作为预期；不得用数据库写入直接制造最终业务结果。
- 生成与静态检查不得连接数据库，也不得执行测试；真正的控制只能在获得显式授权的测试
  环境由运行时执行（见 [数据库访问与恢复](database-access.md)）。
- 权限或能力不足、数据归属不明或恢复无法验证时，保留阻塞并停止对应执行。

`component_controls` 是组件直连能力的独立控制类别；其 `operations` 逐项绑定已审核
步骤与当前环境业务数据，写操作同时进入拥有资源、清理与验证合同。旧
`database_control` 的分级安全契约和回调入口不转换、不改写；两种控制可以同时存在于
同一控制矩阵，但每条步骤只声明实际使用的控制。源码语义证据可按数据源相应使用
数据库/缓存/消息类别；仅凭存在连接配置不能标记为可用，须有固定提交的来源证据和
实现目标白名单。
