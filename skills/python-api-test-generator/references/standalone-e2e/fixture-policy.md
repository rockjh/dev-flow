# 独立 E2E 的夹具与配置策略

独立 E2E 的配置、业务数据与夹具都位于 `qa/e2e/` 下：环境选择在
`qa/e2e/configuration/config.yaml`，环境映射在
`qa/e2e/configuration/environments/<active_environment>.yaml`，每个场景的输入在
`qa/e2e/scenarios/<中文业务名称>/业务数据.json`，源码派生的执行支持记录在
`qa/e2e/configuration/value-resolution.yaml`，共享适配器放在 `qa/e2e/shared/`。
路径、环境变量与预检规则见 [执行配置](execution-config.md)。

## 配置拆分

- `config.yaml` 只保存 `active_environment` 与公共技术默认值 `defaults`；不保存地址、
  凭据或业务数据。`defaults.safety` 的三个开关必须全部为 `false`；危险控制另行由运行时
  环境变量授权。
- 环境文件保存 `services`、`components` 与 `safety` 映射；敏感值只能是精确的
  `${ENV_VAR}` 占位符，凭据只从运行时进程环境读取。
- `业务数据.json` 仅包含按环境隔离的场景输入：顶层键是精确环境名，所有环境具有相同
  逻辑数据路径；步骤 `data_ref` 只在活动环境根对象内解析。源码有效的字面量与可构造的
  合成模板保持字面值，完全由占位符组成的被引用子树无效。
- `value-resolution.yaml` 只保存 `source: support-only` 的 `values` 列表，不能定义
  `business_expectations`（业务预期只能来自设计规则）。

## 选择与优先级

1. 先确定 `active_environment`，检查它不是生产/在线标识，并加载对应环境文件。
2. 将 `defaults` 与环境文件深合并（只覆盖对应叶子），校验环境 `safety` 的三个布尔值。
3. 按场景 `integrations` 选取本次用到的服务和必需组件；缺少映射或占位符时 `ready`
   场景阻塞，`pending_environment` 场景保留精确 blocker。
4. 加载场景的 `业务数据.json`，只选择其中精确的活动环境根节点，并在该对象内解析
   `data_ref`（RFC 6901）。
5. 精确 `${ENV_VAR}` 占位符按进程环境解析；缺失时报 `PreflightError`（路径 + 变量名，
   不含值），`allow_missing` 仅用于部分可执行场景。

## 无环境时的收集

`pytest --collect-only`、`e2e-check --gate static` 与生成阶段不执行 `preflight`，缺少
活动环境也可以完成收集。无环境时不应用占位符或伪造运行值；`preflight` 会报出缺失的
环境配置。

## 运行时预检

预检在任何副作用前执行，检查活动环境、环境文件、`defaults.safety`、环境安全标记、
业务数据根键、集成映射与占位符，以及危险控制的运行授权（环境变量见
[执行配置](execution-config.md)）。条件不满足即停止，不发起业务请求。

## 隔离与清理

- 写场景必须声明非空 `isolation.namespace` 与至少一个 `owned_resources`，所有场景的
  `namespace`、`correlation_keys`、资源 `identity` 不得冲突。
- 资源创建后立即登记幂等清理；`owned_resources[*].cleanup`/`restore` 必须进入
  `cleanup.actions`，`verify` 必须进入 `cleanup.verifies`。运行时 `cleanup_scenario`
  依据拥有资源调用 `protocol:` 适配器或 `restoration_guard` 执行并记录恢复证据；写场景
  在汇总时必须证明全部资源恢复并验证。
- 环境预置数据仅在明确安全范围内验证或复用，不属于本次恢复。实际业务数据、私有文件、
  运行时凭据不得写入生成资产。数据准备优先使用公开业务 API；受控 SQL 仅用于准备或推进
  测试状态，最终业务结果必须由独立业务步骤触发并验证，详见
  [数据库访问与恢复](database-access.md)。

## 请求构造与签名

协议请求由 `invoke_protocol` 根据已发现的正式协议操作构造：HTTP/GraphQL 由公共客户端
发出，`headers`/`auth` 从环境配置解析，`base_url` 来自服务映射；签名等协议要求的派生值
由已审核的受控适配器（`qa/e2e/shared/` 或场景拥有的适配器）提供，不得在场景脚本中硬编码
端点、凭据或签名密钥。`read_only_rpc` 只能标记绑定有效源码锚点、单次非写 RPC、正数
timeout 且有真实返回值的只读适配器。

## 聚焦的共享测试

`qa/e2e/checks/` 下的环境测试（排除 `read_only_smoke` 与 `business_e2e` 标记）在业务
执行前运行；`qa/e2e/checks/runtime/` 中的只读冒烟模块必须按场景目录名字面量调用
`record_endpoint(..., phase="smoke")`，只允许 `GET`/`HEAD`/`READ` 与可静态证明的只读
HTTP transport 或只读 RPC，并产生真实只读证据。冒烟不得调用潜在写操作、读取业务步骤
引用或内嵌 SQL。共享测试不得引入 `conftest.py` 或隐式 pytest 配置。

组件直连的 SQLite 文件只能位于项目 `test-data/<活动环境>/` 相对路径内，按运行环境
登记表/列权限、单列主键、DELETE journal 与文件身份约束使用。业务数据只保存当前环境
的静态选择器、准备值和期望；动态准备结果以受控句柄引用，不能写回 JSON 或回执。环境
文件中的 `data_sources` 是连接和资源登记，不是业务夹具，凭据不得复制到场景数据。
