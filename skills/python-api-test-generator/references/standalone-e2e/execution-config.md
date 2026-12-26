# 独立 E2E 执行配置

独立 E2E 项目的配置位于 `qa/e2e/configuration/`。`qa/e2e/configuration/config.yaml` 的
`active_environment` 指定活动测试环境；公共技术默认值放在 `defaults`；环境文件位于
`qa/e2e/configuration/environments/<active_environment>.yaml`；场景目录的
`业务数据.json` 按活动环境根键隔离数据。预检要求三者一致。

```yaml
# 用途：选择 E2E 环境并定义公共技术默认值；禁止保存地址、凭据或业务数据。
active_environment: <selected-test-environment>

# 公共默认值：环境文件只能覆盖对应叶子，不能开启默认关闭的危险能力。
defaults:
  polling:
    # 轮询间隔，单位为秒。
    interval_seconds: 1
    # 单次有限等待上限，单位为秒。
    timeout_seconds: 60
  safety:
    database_control_enabled: false
    mutable_configuration_enabled: false
    message_publish_enabled: false
```

```yaml
# 用途：将已发现的服务和组件映射到当前测试环境；敏感值只允许使用精确占位符。
services:
  <discovered-service-id>:
    base_url: ${<ENVIRONMENT_SPECIFIC_BASE_URL_REFERENCE>}
    auth:
      type: <source-confirmed-auth-type>
      values:
        <source-confirmed-auth-field>: ${<ENVIRONMENT_SPECIFIC_SECRET_REFERENCE>}
    headers:
      <source-confirmed-header-name>: ${<ENVIRONMENT_SPECIFIC_VALUE_REFERENCE>}

components:
  <discovered-component-id>:
    type: <discovered-component-type>
    connection:
      <driver-defined-field>: ${<ENVIRONMENT_SPECIFIC_CONNECTION_REFERENCE>}

# 环境安全边界：值班测试环境才能显式开启；默认全部关闭/受保护。
safety:
  test_environment: false
  side_effects_allowed: false
  protected: true
  component_controls_allowed: false
```

- 提交的 `defaults.safety` 必须恰好包含 `database_control_enabled`、
  `mutable_configuration_enabled`、`message_publish_enabled`，且全部为 `false`。环境文件
  只能覆盖对应叶子值；危险控制是否可用不依赖这些默认开关，而由下面列出的运行时环境
  变量另行授权。
- 环境文件必须明确声明布尔值 `safety.test_environment`、`safety.side_effects_allowed` 与
  `safety.protected`。`test_environment` 与 `protected` 不能同时为 `true`。生产或在线
  环境（名称或标记命中 `prod`/`production`/`prd`/`live` 或 `protected: true`）禁止执行。
- 存在潜在写步骤或危险控制时，预检要求 `test_environment: true`、
  `side_effects_allowed: true`、`protected: false`，且写场景必须有非空
  `isolation.namespace`。
- 凭据仅通过运行时进程环境提供，配置中只能保存精确的 `${ENV_VAR}` 占位符；配置发现
  记录中只保存非敏感值或引用。
- 环境值会与 `defaults` 深合并（只覆盖对应叶子），再按场景 `integrations` 选取实际用到
  的服务和必需组件；缺少映射或占位符时，`ready` 场景阻塞；`pending_environment` 场景
  可带精确 blocker 继续分析，但在运行时使用缺失值会失败。

## 选择与优先级

1. 场景的 `meta.status` 必须是 `ready`；只有 `pending_environment` 且仍存在可执行步骤的
   场景才允许 `preflight` 以部分模式继续，此时缺失占位符保留为未解析并在实际使用时失败。
2. `active_environment` 必须匹配 `^[a-z][a-z0-9_-]*$` 且不能是生产/在线标识；对应的
   `qa/e2e/configuration/environments/<active_environment>.yaml` 必须存在。
3. 合并 `config.yaml` 的 `defaults` 与环境文件（深合并，只覆盖叶子），随后执行上述安全
   与集成检查。
4. 加载场景的 `业务数据.json`，选择其中精确的活动环境根节点，并且只在该对象内解析
   `data_ref`。
5. 所有值必须是精确的 `${ENV_VAR}` 完整占位符才解析为进程环境变量；不存在的变量报
   `PreflightError`（路径 + 变量名，不泄露值）。不允许部分替换或嵌套占位符。

## 无环境时的收集

未配置活动环境、缺少环境文件或 `active_environment` 无效时，`preflight` 抛
`PreflightError`；静态检查与 `pytest --collect-only` 不执行 `preflight`，因此可以完成
收集。生成与静态检查期间业务 I/O 为零。无环境时不应用占位符伪造运行值。

## 运行时预检

- 预检在任何副作用前完成；缺少环境、凭据变量、安全策略或安全目标时停止。
- 数据库控制只在运行时显式授权下执行：`PYTHON_API_E2E_ENABLE_DATABASE_CONTROL=true`、
  `PYTHON_API_E2E_CONTROL_AUTHORIZATION_REF` 非空，且
  `PYTHON_API_E2E_CONTROL_ENVIRONMENT` 等于活动环境与契约 `target_environment`；目标必须
  是明确的非受保护测试环境。详见 [数据库访问与恢复](database-access.md)。
- 其他危险控制（`dynamic_configuration`、`messages`、`test_or_admin_api`、
  `mocks_and_faults`、`scheduled_jobs`）需要本次运行授权：
  - 可变配置：`PYTHON_API_E2E_ENABLE_MUTABLE_CONFIGURATION=true` 与
    `PYTHON_API_E2E_MUTABLE_CONFIGURATION_AUTHORIZATION_REF`；
  - 消息发布：`PYTHON_API_E2E_ENABLE_MESSAGE_PUBLISH=true` 与
    `PYTHON_API_E2E_MESSAGE_PUBLISH_AUTHORIZATION_REF`；
  - 其他危险控制（含测试/管理 API、模拟与故障、调度作业）：
    `PYTHON_API_E2E_ENABLE_DANGEROUS_CONTROL=true` 与
    `PYTHON_API_E2E_DANGEROUS_CONTROL_AUTHORIZATION_REF`；
  - 以上都需要 `PYTHON_API_E2E_CONTROL_ENVIRONMENT` 与活动环境一致。
  旧 `E2E_*` 前缀不再读取。授权值来自用户实际决定，环境变量只引用已核验事实，报告不
  保留原值。
- 组件控制需要单独的 `PYTHON_API_E2E_ENABLE_COMPONENT_CONTROLS=true` 和
  `PYTHON_API_E2E_COMPONENT_CONTROL_AUTHORIZATION_REF`，并共用
  `PYTHON_API_E2E_CONTROL_ENVIRONMENT`；环境 `safety.component_controls_allowed`
  还须为 `true`。只读观察也要逐次授权，写入另需 `side_effects_allowed: true`。
  连接与白名单位于环境 `data_sources`，结构见[数据库访问与恢复](database-access.md)；
  内核在内存中映射本次授权，不写入配置、报告或进程环境。
- `preflight` 返回 `active_environment`、`configuration`（已解析的选定服务/组件及
  其他配置）、`business_data`、`definition`、`partial` 与 `executable_steps`。
  组件场景的 `_component_preflight` 只含已审操作计划、规范场景名和一次性会话引用；
  完整数据源、凭据占位符和进程环境放在同进程私有存储，首次组件调用即消费引用，不放入
  返回对象、业务数据、证据或磁盘。公开的 `configuration` 不返回 `data_sources`。
  脚本只能把上下文原样传给 `component_*` 原语，不能读出、拼造或记录原始连接配置。
  预检只检查驱动安装、不导入驱动、不解析或连接组件。

通过[执行入口](execution-script-policy.md)进行预检及获授权的运行。检查场景、服务目标、
数据隔离和恢复条件；缺失配置或权限时停止，保留[脱敏执行报告](execution-evidence.md)。
