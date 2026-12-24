# Python API 与场景测试的组件直连数据控制方案

## 需求目标

业务接口是否真正把结果写进 MySQL、Redis、Elasticsearch，或是否向 Kafka 发出了正确的业务消息，不能总靠另一个 HTTP 查询接口证明。部分正常业务路径需要在调用前直接准备组件里的前置数据，在调用后直接读取组件结果，并清理业务接口或消息消费者产生的测试数据。

当前 `python-api-test-generator` 的缺口比“只支持 SQLite”更靠前：

- CLI 默认的 `qa/api`、`qa/scenarios` 业务包布局只允许脚本调用受控 HTTP 原语。`business.generate` 遇到旧 `controls_input` 直接拒绝，`business_run.select` 不把 `data_controls` 装配到 `Case`，因此当前业务包没有任何组件直连能力。
- 旧布局路径的 `data_controls.py` 只支持 SQLite，只支持“用例开始前准备、结束后断言”的固定时序，不能表达中途准备、观察、恢复和有限轮询。
- 独立 `qa/e2e` 的 `controlled_database_*` 是回调式入口，没有随 devflow 发布、可直接配置使用的 MySQL、Redis、Elasticsearch、Kafka 驱动。

本方案为当前业务包布局增加**受控组件数据操作**，满足以下目标：

1. **直接准备、观察与清理**：测试可按业务阶段查询、准备、修改、清理组件数据，按业务唯一键核对结果；部分正常业务路径必须直连数据库，不再因缺少 HTTP 查询接口而记为覆盖缺口。
2. **完整生命周期**：覆盖准备前观察、触发业务、业务回查、清理或还原、恢复回查。业务接口或消息消费者产生的新数据也必须在清理阶段按归属处理，不只清理 `prepare` 操作创建的数据。
3. **证据与可审计**：控制脚本、连接配置、预检、实际读取或写入、断言、恢复及恢复回查分别留痕；凭据、业务值、原始查询和消息体不进报告。
4. **不降低现有安全和证据要求**：脚本不接触连接和原始命令；组件断言与 HTTP 断言按业务证据配合使用；生成、检查和收集阶段不连接任何组件。

| 项 | 范围决定 |
| --- | --- |
| 第一实现目标 | 当前 CLI 使用的 `qa/api`、`qa/scenarios` 业务包（共用 `business_run` / `business_scripts`） |
| 支持组件 | MySQL、Redis、Elasticsearch、Kafka，保留并统一现有 SQLite 能力 |
| 声明位置 | 业务脚本内调用受控组件原语；包内静态业务入参继续放 `data.json`，连接与资源授权在 `qa/env/<env>.yaml` 的 `data_sources` |
| 执行方式 | 新增受控原语：观察断言、准备、清理；由现有脚本分析和运行时适配器执行，不新增第二个业务流程文件 |
| 安全边界 | 仅非受保护测试环境；独立冻结的目标白名单；按资源登记可读、可写字段；写入另行授权 |
| 独立 `qa/e2e` | 后续阶段复用同一驱动内核，现有 `database_control` 语义保持兼容 |
| 明确不做 | 任意 SQL 或原生命令、DDL、批量改数、修改业务表结构、把组件断言当作唯一业务断言、生产或受保护环境直连 |

## 涉及改动的服务

无业务服务改动。只改 devflow 的 Python API 测试领域及配套 Skill、依赖和发布面。

| 模块 | 改动点 | 复用的现有能力 |
| --- | --- | --- |
| 新包 `src/toolkit/python_api_test_generator/component_controls/` | 统一控制内核：短连接驱动协议、MySQL/Redis/Elasticsearch/Kafka/SQLite 适配器、资源校验、操作登记、持久恢复日志、归属和恢复回查 | `data_controls.py` 的 SQLite 语义与现有测试、`core/redaction.py`、`core/errors.py`、`mock_controls.py` 的持久恢复日志和阻塞思路 |
| `business_scripts.py`、`business.py` | 扩展受控原语白名单与 AST 分析；识别组件的 `prepare` / `observe` / `cleanup` / `verify` 阶段、调用顺序、业务入参、响应关联与依赖；把组件操作摘要纳入包摘要和候选复核 | 现有业务脚本分析、`scenario_step`、`design_rule`、候选重新绑定 |
| `business_run.py`、`runner.py`、`runtime.py`、`reporting.py` | 把组件操作绑定到 `Case`；每次测试建立组件会话；按逆向登记顺序恢复；记录独立回执和汇总；对工厂残留状态做预检 | `_PytestPlugin`、`runtime.request` / `assert_case`、`Environment` 指纹、检查点和脱敏报告 |
| `runtime.py`、`data_controls.py` | `qa/env/<env>.yaml` 的 `data_sources` 连接与资源声明；独立目标白名单、凭据引用、预检、交互确认和授权 | 现有 `preflight`、`confirm_execution`、`safety` 开关；目标解析后固定并参与指纹 |
| 时序图与文档校验 | 支持组件参与者、准备、观察、断言、恢复及恢复回查消息和图校验；更新 `verify-layout.mjs` 相关约定 | 公共 `diagram-conventions.md`、业务包图文绑定 |
| 独立 E2E（后续阶段） | `e2e.runtime` 的数据库/组件控制复用同一驱动内核，补齐真实驱动和契约映射 | `controlled_database_operations` 的逆序恢复和回执语义 |
| `pyproject.toml`、npm 安装器、Skill 文档与版本 | 驱动可选依赖；缺少某驱动只阻塞该驱动用例和 `doctor` 的对应 `required_for`，不影响其他 Skill；同步 Skill 和版本锁 | `scripts/release.py`、版本同步与安装验收流程 |

## 验收要点

| 场景 | 预期结果 |
| --- | --- |
| 接口返回成功但 MySQL 行没有更新 | 组件观察按同一业务键读取登记字段，发现不符失败；不会只凭 HTTP 200 通过 |
| 业务规则必须验证持久化，脚本漏声明组件观察 | 静态检查或复核报缺口；不能发布为完整可执行覆盖 |
| 接口返回订单 A 的 ID，组件错误查询已付款的订单 B | 组件断言必须与同一业务批次、同一资源关联键匹配；B 的命中不能使 A 通过 |
| 业务只做修改，准备前需读取原订单状态 | 准备前组件只读与业务触发步骤合法；脚本 AST 与状态机允许前序观察 |
| MySQL 准备后 API 成功但断言失败 | 无论失败发生在 HTTP、组件断言还是脚本异常，已准备和本次产生的资源在同一 `finally` 中清理，随后独立回查恢复状态 |
| 业务接口自己写入了组件数据 | 清理计划包含 API/消息产生的资源并核实归属，不仅删除 `prepare` 创建的行 |
| MySQL 恢复前该行被其他操作修改 | 原值条件或所有权不满足时拒绝覆盖，报告 `restoration: failed` 和资源引用，不把用例计为成功 |
| 准备或清理写入响应丢失、进程中断 | 写前恢复意图已持久化；重启后未验证恢复被识别并阻塞相关运行，按已保存状态重试或报告残留，不重复写入或伪报清理完成 |
| 新增行未登记可写字段或表有未允许的写入范围 | 静态检查或预检阻塞，不发送 INSERT/UPDATE；不通过未审核的表触发器等改变恢复语义 |
| Redis 准备覆盖有 TTL 的已有键，测试运行超过原 TTL | 保存原绝对过期点；恢复前按类型和归属比较，原数据已过期时不复活并准确报告 |
| Redis 准备前后他人已修改同一键 | 原值/归属不满足时拒绝覆盖并单独报告，不写入丢失更新 |
| Redis 断言读取错误类型或缺失字段 | 用例失败，不把类型不符或空结果当通过 |
| Elasticsearch 文档延迟可见 | 在声明的时限内有限轮询可成功；超时失败，错误摘要不含文档内容 |
| Elasticsearch 当前文档版本在业务调用后变化 | 专属测试文档可由本批次业务修改并核对恢复；既有文档无法区分业务版本变化与并发他改时保留现场并报恢复失败 |
| Kafka 业务触发前已有同 key 同内容旧消息 | 只从**对应业务步骤之前**记录的基线 offset 后读取并绑定本次唯一关联键，旧消息不被误当本次结果 |
| Kafka 期望一条但实际重复两条 | 精确条数断言在完整观察窗口结束后失败；不能在首条匹配后提前通过 |
| Kafka 期望不存在但需等完整窗口 | 只有读取完整有界窗口且结束仍不存在才通过；超时清楚区分 |
| Kafka 下游消费者写入了 MySQL/ES | 下游资源被列为本次拥有资源并清理、回查；Kafka 消息留存不豁免恢复门禁 |
| Kafka 准备写入普通业务 Topic 或非 disposable Topic | 连接前阻塞；仅登记 disposable 的测试 Topic 可受控发布 |
| Kafka 发布成功后的恢复 | 回执为 `restoration: not_applicable` 并说明不可撤销消息留存，不宣称清理成功 |
| 环境变量把数据库 host 指向其他实例 | 独立冻结的 `allowed_targets` 不匹配，预检在连接前拒绝；解析后的端口、库名、资源和 Kafka broker 元数据同样受校验 |
| 一个用例同时使用 MySQL、Redis、Elasticsearch、Kafka | 各组件分别记录准备/观察/清理/回查；任一断言失败仍逆序恢复所有已准备资源和可归属的业务产物 |
| 脚本直接 import 驱动、写 SQL、读取连接环境变量或改变未登记组件 | AST 静态检查拒绝，不进入可执行候选；运行时也不开放原始驱动 |
| 生成、检查、导入或收集阶段 | 没有任何组件连接或网络 I/O |
| 生产/受保护环境、缺少授权、目标不在白名单、缺少单驱动 | 在业务请求和组件连接前阻塞；`doctor` 缺某驱动不影响其他组件或 Skill |
| 旧 SQLite 项目 | 现有 SQLite 测试和行为不退化；SQLite 由同一内核提供，不保留第二套执行器 |
| 版本、文档和安装 | 公开 schema、领域 Skill、参考资料、时序图规则和 npm 载荷同步更新并通过既有发布验证 |

## 业务执行顺序

### 静态入参与组件操作的分工

不新增 `controls.json`。每个有测试脚本的 API 业务包仍只有同级一份 `data.json` 存静态业务入参：HTTP 请求参数、组件查询定位值、准备值、写入字段值、期望业务值都按现有 `case_id` 和步骤 ID 归集。包内 Python 脚本写调用次序、组件操作、动态关联、业务断言和恢复。配置中的连接、资源白名单和安全策略不属于业务入参，只放 `qa/env/<env>.yaml`。

组件操作原语放在 `toolkit.python_api_test_generator.runtime`：

- `component_observe(...)`：执行组件只读查询并按业务预期断言；可作为前置条件检查、业务结果断言或恢复回查。
- `component_prepare(...)`：在受控环境写入或修改本次运行专属资源，写入前保存恢复依据，返回本次资源句柄。
- `component_cleanup(...)`：清理本次测试产生的组件资源或还原准备前状态，必须在 `finally` 中执行；与 `verify` 回查分开。

现有 `request` / `assert_case` 继续承担 HTTP 业务请求与响应断言；`scenario_step` 和已有阶段名 `prepare`、`business`、`observe`、`cleanup`、`verify` 扩展到组件操作。`component_observe` 可在 `prepare` 阶段读取原值，也可在 `observe` 阶段核对业务结果，还可在 `verify` 阶段回查恢复。因而不再把组件操作限制为“HTTP 响应断言之后才允许执行”。

静态检查规则：

- 每个 `component_*` 调用必须绑定已登记的 `source`、`resource` 和本步骤 `data.json` 中静态入参；不写原始 SQL、不内联连接串、不读取连接环境变量、不 import 驱动。
- 调用参数只能来自当前用例步骤的数据键、已校验的前序 HTTP 响应字段、前序组件查询结果，或本次 `prepare`/`business` 返回的受控句柄。`data.json` 不保存运行产生的 ID 和原值。
- `cleanup` 和 `verify` 操作必须在包含业务请求的用例的 `finally` 中；每个产生数据或修改数据的操作都必须登记恢复；业务断言与恢复验证分别记录。
- 每用例的业务入口存在 HTTP 请求时仍必须有 HTTP 状态和业务断言；直连组件断言可以补充或证明 HTTP 无法观察的持久化结果，但不得跳过业务入口本身。用例是否必须有组件观察由设计规则、离线协议、固定源码和复核结论决定。
- 组件的资源关联必须落在本次业务批次内：数据准备阶段只允许查询和准备该用例已审核的前置资源，准备结果以受控句柄传给业务步骤；业务结果断言只能使用业务响应返回或本次业务请求已审核的关联键。不得用准备阶段的待测业务结果或前一个无关测试的同键数据充当本次结果；资源关联证据由主 Agent 按设计规则、固定源码与实际请求路径复核。
- 组件调用及其数据依赖纳入现有业务包摘要、候选复核和重新绑定；修改组件查询或准备入参必须重新绑定，不沿用旧批准。

### 连接与资源授权

**连接与资源**只写在 `qa/env/<env>.yaml` 的 `data_sources`，凭据只能使用 `${ENV_VAR}` 引用。连接实际目标与许可白名单必须来自独立配置，不能由同一个环境变量同时产生：

```yaml
safety:
  test_environment: true
  side_effects_allowed: true
  protected: false
  allowed_targets: ["https://api.example.test"]
  component_controls_allowed: true

data_sources:
  order_mysql:
    driver: mysql
    host: ${ORDER_DB_HOST}
    port: 3306
    database: order_test
    user: ${ORDER_DB_USER}
    password: ${ORDER_DB_PASSWORD}
    allowed_targets: ["10.20.30.40:3306"]
    allowed_databases: ["order_test"]
    resources:
      orders:
        table: orders
        key_column: order_no
        read_columns: [order_no, status, paid_amount]
        write:
          insert_columns: [order_no, status, paid_amount]
          update_columns: [status]
```

- `allowed_targets` 只允许字面主机和端口或独立冻结的目标配置；解析后的每个实际连接目标必须精确命中它，不使用通配符、不关闭 TLS 证书校验。Kafka broker 元数据返回的其他连接地址同样需要命中，不能只验证初始 bootstrap 地址。
- 数据库名、表和资源同样由环境配置冻结白名单；允许读写的字段写入 `read_columns`、`write.*`，只允许已登记的资源名和操作。业务脚本不能读取或修改环境配置。
- MySQL 连接目标、资源、TLS、凭据引用、环境名一起进入配置指纹；目标解析后写进本次已确认配置，隔离执行进程复核同一指纹。执行授权引用需与本次环境绑定；凭据仍只在运行环境变量中解析，不写入配置指纹的明文部分。

| 驱动 | 连接配置 | 资源声明 | 支持的操作 |
| --- | --- | --- | --- |
| MySQL | `host`、`port`、`database`、`user`、`password`、独立 `allowed_targets`、`allowed_databases`、可选 TLS | `table`、`key_column`、`read_columns`、`write.insert_columns` / `update_columns`、可选 `owner_column` | 按唯一键只读观察；新增专属行；快照后修改登记字段；删除专属行或还原原值 |
| Redis | `host`、`port`、`db`、可选 `username` / `password` / TLS、独立 `allowed_targets` | `key_template`、`data_type`（string/hash/list/set/zset）、`read_fields`、`write_fields` | 按完整键只读；写入专属键或登记字段；删除专属键或恢复原值、类型和原过期时间 |
| Elasticsearch | `urls`、`api_key` 或 `username` / `password`、独立 `allowed_targets`、可选 TLS | 精确 `index`（名称或别名）、`id_field`、`read_fields`、`write_fields` | 按 `_id` 或唯一字段精确只读；写入专属文档；按唯一 `_id` 删除专属文档或条件恢复原文档 |
| Kafka | `bootstrap_servers`、`security_protocol`、可选 SASL 用户名/密码、独立 `allowed_targets` | `topic`、可选 `partition`、`key_field`、`value_fields`、`disposable` | 不加入业务消费组的只读观察；仅向专用测试 Topic 准备发布本次消息；记录消息留存，不能清理已发消息 |
| SQLite | 保留现有路径、文件校验和资源声明 | 现有 `table`、`key_column`、`read_columns`、`fixture` | 新增、观察、断言、删除恢复统一使用同一内核 |

全驱动约束：

- 读取要能精确定位：MySQL 按主键或唯一键；Redis 按完整键；Elasticsearch 按 `_id` 或唯一字段的精确查询并核对命中数为 0 或 1；Kafka 按前序事件基线和唯一关联键。禁止全表扫描、`KEYS`/`SCAN` 全库遍历、模糊查询和无界拉取。
- 写入只作用于环境配置明确登记的可写资源、表和字段。不能修改未登记的共享业务记录；只能新增运行专属键，或对标记为测试拥有的精确目标行做快照后修改。对象是否存在、字段签名和归属需在写入前核对。
- 连接按操作短生命周期创建并关闭，不跨 HTTP 请求持有事务或锁。关闭时提交或回滚明确，避免半成功。保存的恢复依据只存受控运行状态，不写入 `data.json` 和报告。
- 断言和恢复有连接、操作、轮询超时上限；Elasticsearch 刷新、主副本延迟或 Kafka 异步到达时只在声明时限内有限重试。超时、类型不符或确认不到明确失败。

### 组件观察与业务断言

```text
准备阶段或业务触发前，脚本调用 component_observe(...)
  ↓
运行时核对当前用例的组件调用、资源、选择器、字段授权和绑定来源
  ├─ 未登记、字段未授权、绑定不是已校验响应/静态入参/本次句柄 → 阻塞，不建立连接
  └─ 合法 → 通过短连接按精确业务键只读查询
  ↓
与本次业务规则、静态预期或前后值比较
  ├─ 前置条件不满足、业务结果不符 → 断言失败，记录步骤和脱敏引用
  ├─ 业务迟延允许有限轮询 → 按有界超时与间隔检查，仍不符则失败
  └─ 通过 → 记录 source/resource/字段与耗时，不记录实测值
```

业务结果断言必须能区分“接口返回成功但业务没完成”的实现。新增对象要在清理前证明目标原先不存在，再按唯一键或返回 ID 回查；修改要先读原值、确认新旧不同，再回查目标字段是新值且必要不变字段未变；删除要精确回查不可见或符合约定的状态。REST、RPC 等业务入口仍先有响应断言，直连组件观察补充持久化结果，不代替业务入口本身。误查其他业务对象、分页未命中、查询失败或权限错误不能当作成功或合法空结果。

### 准备、业务触发、清理与恢复回查

```text
脚本执行 prepare/observe
  ├─ 先读取前置状态和归属
  ├─ 通过组件原语写入本次运行命名空间的专属数据，或按真实业务规则准备前置数据
  └─ 写入前保存恢复依据，写入后核对只影响一行并回读
  ↓
真实业务入口触发（HTTP 或已审核消息发布），消费者在后台可能修改 MySQL/Redis/ES
  ↓
observe：HTTP 断言与组件断言在同一业务批次完成
  ├─ 使用本次业务唯一键或响应 ID 关联同一资源
  └─ 记录业务触发步骤、组件观察步骤、关联键和实际结果
  ↓
成功、断言失败或中途异常 → finally 清理
  ├─ 清理本次准备/业务产生、且归属已核实的资源
  ├─ MySQL：删除本次专属行；修改类按原值或所有权条件写回原值
  ├─ Redis：比较当前值后删除专属键，或恢复原值与剩余有效期
  ├─ Elasticsearch：比较当前版本/归属后删除专属文档，或恢复原文档
  ├─ Kafka：消息不可删除，登记不可恢复；核对消费者造成的下游组件资源是否已按归属清理
  └─ 不能证明本次产生或恢复依据时，拒绝覆盖，记录 restoration: failed
  ↓
verify：清理和恢复完成后，用独立只读组件操作回查恢复结果
  ├─ 已恢复或已删除、前置对象完好 → restoration passed
  ├─ 冲突、归属变化、超时或回查不符 → restoration failed，单独报告
```

业务回查在清理之前，恢复回查在清理之后，两者是不同步骤、不同断言、不同回执。业务接口自身产生的组件数据也必须进入清理计划：由脚本登记清理目标和归属证明，或在无法处理时按覆盖缺口阻塞。只清理 `prepare` 原语创建的资源不够。

恢复并发与残留规则：

- MySQL 用事务、精确键、所有权列及必要的原值条件；写入或清理失败不得假定结果，必须从实际读取状态再决定回滚或登记失败。表结构外键、触发器或写入范围会影响恢复的，需在设计证据中确认；不满足时拒绝准备或清理。
- Redis 保存原绝对过期时间（区分永不过期与不存在），恢复前原子比较当前值的归属和类型，只写回尚未过期的原值，不能把已过期数据复活。原值已自然过期时记录真实状态，不伪称写回成功。
- Elasticsearch 不能把“准备时版本已经过期”直接等同于并发冲突：业务接口正常修改同一文档就会改变 `_seq_no` / `_primary_term`。恢复需区分业务本次产生的版本变化与其他并发修改，核对 `_id`、运行命名空间、业务键、原值和当前归属；无法区分时保留现场并报 `restoration failed`。准备使用可辨识本批次归属的专属 `_id` 与查询条件，确有修改既有测试文档时先证明归属与可接受恢复规则。
- 准备或清理动作在发出写入前先持久化恢复意图和必要定位信息；动作结果未知、进程中断或清理失败时保留状态和恢复引用，后续同一项目运行须在连接前识别未验证恢复并阻塞。复用现有 `mock_controls` 的持久恢复日志、恢复引用及锁思路，不要求另一套独立的恢复调度器。

### Kafka 观察与发布

```text
对应业务触发步骤之前，而不是整个测试用例开始前
  ↓
记录该步骤实际使用 Topic/分区的起始 offset（不消费、不加入业务消费组）
  ↓
真实业务入口触发或向测试专用 Topic 发布本次消息
  ↓
按记录的起始 offset 手动分配分区并读取新增记录
  ├─ 使用本次运行独立身份，不加入业务 consumer group，不提交业务 offset
  ├─ 匹配本次业务唯一键、Trace/消息关联值和 payload 字段
  ├─ 每条观察断言明确期望：至少一条、精确条数或规定窗口内不存在
  └─ 不删除消息、不修改业务消费位点
  ↓
仅在事件完整观察窗口结束且读完有界范围后才判定：
  ├─ 精确条数相符、匹配消息来自本次目标步骤 → passed
  ├─ 数量不符、匹配到了前置步骤消息、超时或内容不符 → failed
  └─ 消息不存在仍在下游产生副作用时，不能把“未找到消息”当业务成功
```

- 每个 Kafka 断言使用**对应业务步骤之前**记录的分区 offset，不使用整个用例的起点；不能把准备步骤发出的同 key 同内容消息当成本次业务结果。
- 同一 key 的旧消息、重复消息和乱序都要核对；匹配首条不等于满足精确条数或不存在断言。读取范围、条数上限、观察窗口、轮询超时均显式登记并在回执记录实际范围。
- Kafka 准备发布只允许登记为 `disposable: true` 的测试专用 Topic，仍须业务证据和副作用授权；普通生产/业务 Topic 只允许只读观察。消息不可撤销，恢复回执如实记 `not_applicable` 并说明留存范围，不宣称消息已清理。
- 若消息消费者会修改业务库、Redis 或 ES，清理和恢复回查必须覆盖这些下游组件的影响；不能因 Topic 可处置就跳过下游资源门禁。脚本在对应业务步骤前可先查询下游本次资源基线，再在 cleanup 中登记精确清理动作和 verify 回查；未证明归属或无法清理时按覆盖或恢复缺口阻塞。
- 独立 E2E 既有 `messages` 控制与 `database_control` 语义保持各自契约；后续复用同一内核时不得把 Kafka 不可恢复等同为其他组件恢复通过，也不得用组件直连替代其正式业务入口证据。

### 静态检查、候选冻结与运行预检

```text
候选脚本 + data.json + qa/env/<env>.yaml
  ↓
devflow python-api check / generate（不建立任何组件连接）
  ├─ 业务脚本 AST 只出现批准原语；观察/准备/清理/验证的阶段和顺序正确
  ├─ 每次组件操作有静态来源、资源和行为证据；data.json 绑定一致
  ├─ 业务入口及必需的业务结果观察未被遗漏；规则要求组件验证时缺步骤阻塞
  └─ 摘要和候选绑定覆盖组件调用、数据键和依赖；人工修改需候选复核和重新绑定
  ↓
执行 devflow python-api run ... --env <env>
  ├─ 按选定用例声明解析完整 qa/env/<env>.yaml data_sources、safety 和凭据引用
  ├─ 受保护/生产环境 → 拒绝，不建立组件连接
  ├─ safety.component_controls_allowed 未启用、缺少本次环境授权、目标不在独立白名单、库/资源未登记、驱动缺失 → 阻塞
  ├─ 有 prepare/cleanup 写入但未允许副作用、资源不可写、动作不满足归属或恢复要求 → 阻塞
  └─ 通过 → 展示服务与组件读写数量和脱敏目标 → 用户输入“确认执行test环境”
        ↓
       隔离执行进程复核配置指纹、解析目标、脚本/数据摘要和授权 → 执行
```

- `safety.component_controls_allowed` 在环境模板中默认 `false`；使用方显式开启后仍需本次环境授权。只读组件操作也要求当前环境授权引用；写入另外要求 `side_effects_allowed: true`。`PYTHON_API_AUTHORIZED_ENVIRONMENT` 和 `PYTHON_API_AUTHORIZATION_REF` 继续是权威授权入口。检查、生成、导入和收集不解析真实凭据、不打开组件连接；环境白名单和资源定义在静态阶段核对。
- `test`、`uat` 继续使用现有交互终端确认，提示中增加组件只读、写入、清理、发布数量和脱敏目标；`local`/`dev` 沿用既有授权和校验。隔离进程复核实际连接目标及整个配置指纹，任一项变动取消执行。
- 生成、静态检查、导入、收集阶段业务与组件 I/O 都为零；缺少驱动或连接配置在首个业务请求和组件连接前阻塞。
- `devflow doctor` 只把已安装驱动标记为可选诊断项，用现有 `required_for` 归属到对应驱动和场景；缺少某驱动不使无关 Skill 失败，运行该组件用例时才阻塞。

### 回执、脱敏与版本

- 回执按用例和步骤记录 `component_controls`：`case_id`、`step_id`、阶段、`source`、`driver`、`resource`、操作类型、结果、尝试次数、耗时、轮询范围、恢复引用摘要和 `restoration` 状态。
- 不记录连接串、用户名、密码、Token、原始查询、参数值、文档内容、消息体、响应正文或驱动原始异常。驱动异常映射为稳定错误码，诊断先脱敏再落盘。
- 准备、业务断言、恢复和恢复回查分开记录；恢复失败保留实际状态与可查恢复引用。Kafka 消息留存记 `not_applicable`，不能写成其他组件的恢复成功。
- 现有 `qa/api`、`qa/scenarios` 业务包的 `data.json` 仍只放静态业务入参；新原语改变公开运行、报告和脚本契约，按仓库政策提升 `PYTHON_API_SCHEMA_VERSION`、领域 Skill 版本和报告契约版本，同步规范 Skill、参考资料、时序图和 npm 载荷。独立 `qa/e2e` 契约按自身 `e2e` 段同步，不增加旧格式转换或兼容读取。
- 保留现有 SQLite 数据库控制测试契约和错误语义，同一内核的旧 SQLite 路径只做受控迁移，不建立第二套扩展发现或执行机制。旧锁/旧资产策略继续按仓库规则处理，不把“保留 SQLite”解释为读取旧版不兼容资产。

### 实施顺序

| 阶段 | 内容 | 完成标志 |
| --- | --- | --- |
| 1. 公共内核与 MySQL | 扩展受控组件原语、脚本静态分析、`data.json` 绑定、环境白名单、存档恢复日志、生命周期回执；MySQL 观察、准备、清理和回查 | 现有 SQLite 回归继续通过；MySQL 真实实例集成测试覆盖成功、断言失败、清理失败、进程中断后残留阻塞和越权阻塞 |
| 2. Redis 与 Elasticsearch | Redis 原子归属/TTL 恢复；Elasticsearch 专属 `_id`、版本与归属区分、有限轮询 | 真实 Redis/Elasticsearch 集成测试通过；过期、并发冲突、归属变化和下游业务修改导致的恢复成功/失败均可诊断 |
| 3. Kafka | 按业务步骤记录前 offset、有界观察、精确条数/不存在断言；仅 disposable Topic 发布；核对消息下游数据库/缓存清理 | 不加入业务消费组、不改业务位点；旧消息/重复消息/消费者副作用不会误通过或跳过恢复 |
| 4. 独立 E2E、文档与发布 | `qa/e2e` 复用同一驱动内核，Skill、参考资料、时序图规范和版本同步；可选驱动依赖与安装验证 | `python -m pytest -q`、`compileall`、`git diff --check`；按仓库规则完成发布与隔离安装验证 |

## 外部契约变更清单

| 对象 | 变更 | 说明 |
| --- | --- | --- |
| 业务包静态入参 | `data.json` 增加组件操作引用的静态步骤数据键 | 继续按 `case_id` 和步骤 ID 归集；不保存动态 ID、原值或连接信息；每个 API 业务包仍只有一份 |
| 环境配置 | `qa/env/<env>.yaml` 新增可选 `data_sources` 和 `allowed_databases`/资源白名单；`safety.component_controls_allowed` 默认 `false` | 独立冻结 `allowed_targets` 与实际连接变量；所有凭据仅环境变量引用；未配置环境不可用 |
| 运行原语 | `toolkit.python_api_test_generator.runtime` 新增 `component_observe`、`component_prepare`、`component_cleanup` | 复用既有受控运行时和阶段语义，不开放驱动对象或任意命令；允许准备前观察和 finally 内清理 |
| 报告与回执 | 新增 `component_controls` 事件、汇总与恢复状态；区分业务断言、恢复回查和 Kafka 消息留存 | 只含脱敏字段；准备、业务结果和恢复分别对账，恢复失败与残留运行阻塞 |
| 公开 schema | `devflow schema` 增加组件操作、环境资源和步骤契约 | `PYTHON_API_SCHEMA_VERSION` 由 `5` 提升；按领域变更实际提升持久化工件版本，不增加旧格式转换入口 |
| Python 依赖 | `pyproject.toml` 增加可选组件依赖组（MySQL、Redis、Elasticsearch、Kafka 驱动） | 默认安装保持最小依赖；npm 安装器提供安装入口；缺单驱动仅在对应场景的预检和 `doctor` 的可选诊断阻塞 |
| Skill 与文档 | `python-api-test-generator` 的 `SKILL.md`、参考资料和默认提示词补充组件观察/准备/清理路由与安全门禁 | 同步新的时序图参与者和图文绑定，版本同步及 npm 载荷按仓库规则更新；独立 `e2e` 契约在复用阶段同步 |

## 三方组件改动清单

暂无已确认的三方组件改动。本方案不修改任何业务库表结构、索引、Redis 数据或 Kafka Topic，也不新增权限。实施和使用前需由使用方在测试环境预置精确权限：MySQL 测试账号及受限库表读写权限、Redis 测试实例及 Key 操作权限、Elasticsearch 测试索引及文档读写权限、Kafka 测试 Topic 的生产/消费权限；以及已登记为 disposable 的测试 Topic（如使用消息发布）。未就绪或无法满足安全边界时对应能力阻塞，不由工具自动创建、扩容或扩大授权。
