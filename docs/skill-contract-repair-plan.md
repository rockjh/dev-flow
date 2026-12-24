# devflow 四个 Skill 的契约修复与轻量回归方案

## 需求目标

让 CLI 真正执行 Skill 已承诺的安全、证据、所有权和验收规则。优先防止误操作业务数据、丢失恢复材料和错误推进验收基线；保留日常快速测试，不恢复已删除的重型测试套件。

**范围**：按已确认的 `origin/main`（`1c80a02`）→ `feature/biz-flow-sequence-subflow`（`d4a6af1`）及其本地工作区两层审查结果设计。实施对象是当前 9.21.0 工作区，含尚未跟踪的领域源码，不以 9.11.0 的 HEAD 覆盖本地内容。下文 P1/P2 编号沿用审查结果，未编号项按业务命名。

**实施边界**：依据[仓库规则](../AGENTS.md#L9-L51)，保留单一 `devflow` 入口、静态注册、领域隔离、现有核心信封、退出码、脱敏和项目锁。只在现有业务函数补校验；不加新运行服务、配置开关、兼容入口或依赖。新增注释用中文，诊断使用入口、步骤、资源和证据等业务标识，不输出凭据、原始业务值或整份回执。方案不授权执行真实业务、写入线上画板、变更用户安装、提交或推送。

**建议分四批实施**，每批先让对应反例失败，再修复并跑该批正反例；前两批任何一项失败都不进入发布验证。

1. **执行安全**：受保护环境、清理凭据、SQL 数据归属、正向用例、候选写权限。
2. **验收与恢复**：架构图中断恢复及连续验证，biz-flow 矩阵归属、独立复核和正文核对。
3. **图表与交付证据**：时序图证据、两个图表领域的快照扫描、线上交付声明。
4. **契约同步与发布验证**：版本、说明、示例、静态 schema、npm 安装参数和分层回归。

## 涉及改动的服务

无远程服务改动。以下均为本仓库模块，链接指向方案编写时的实现。

| 模块 | 改动点 | 复用能力 |
| --- | --- | --- |
| `python-api` 执行 | P1-01、06：环境预检、步骤数据及清理凭据 | [preflight](../src/toolkit/python_api_test_generator/runtime.py#L131-L150)、[load_execution_data](../src/toolkit/python_api_test_generator/business_run.py#L144-L199)、[批次预检](../src/toolkit/python_api_test_generator/runner.py#L615-L670) |
| `python-api` 组件及独立 E2E | P1-05：写入、清理和恢复使用同一归属判断 | [validate_operations](../src/toolkit/python_api_test_generator/component_controls.py#L368-L392)、[恢复记录和回查](../src/toolkit/python_api_test_generator/component_controls.py#L1111-L1176)、[E2E 操作配对](../src/toolkit/python_api_test_generator/e2e/component_controls.py#L94-L137) |
| `python-api` 候选和用例 | P1-07、P2-01：收紧可执行状态和写任务范围 | [查证与脚本绑定](../src/toolkit/python_api_test_generator/case_evidence.py#L80-L169)、[候选检查](../src/toolkit/python_api_test_generator/cli.py#L631-L651)、[合并门禁](../src/toolkit/python_api_test_generator/baseline.py#L734-L750) |
| `biz-flow` | P1-03、09：唯一归属、重派；正文摘要和协议说明 | [validate_presentation](../src/toolkit/biz_flow_doc_generator/presentation.py#L121-L182)、[执行历史](../src/toolkit/biz_flow_doc_generator/host.py#L262-L354)、[正文摘要](../src/toolkit/biz_flow_doc_generator/validation.py#L966-L974) |
| `architecture-diagram-generator` | P1-08：连续验收、固定锁路径、清理保护 | [验证与清理](../src/toolkit/architecture_diagram_generator/workflow.py#L240-L311)、[事务与恢复](../src/toolkit/architecture_diagram_generator/acceptance.py#L131-L206)、[核心版本路径](../src/toolkit/core/artifacts.py#L86-L93) |
| `sequence-diagram-generator` | P1-02：事实引用；写前、写后授权一致性 | [事实校验](../src/toolkit/sequence_diagram_generator/validation.py#L14-L55)、[发布请求](../src/toolkit/sequence_diagram_generator/delivery.py#L48-L68)、[回执收集](../src/toolkit/sequence_diagram_generator/feishu.py#L660-L683) |
| 两个图表领域的 `ProjectScanner` | P1-04：归档文件与扫描根分离 | [时序图扫描](../src/toolkit/sequence_diagram_generator/scanner.py#L41-L85)、[架构图扫描](../src/toolkit/architecture_diagram_generator/scanner.py#L40-L83)，保留原有资源限制和 Git 失败处理 |
| `core`、规范 Skill、npm 及测试 | 同步公开契约、修正安装参数、增加轻量反例 | [静态注册](../src/toolkit/cli.py#L33-L43)、[规范载荷构建](../scripts/release.py#L16-L45)、[安装入口](../npm/bin/devflow.js#L6-L14)、[安装器](../npm/scripts/install.js#L28-L49) |

## 验收要点

### 必须通过的行为检查

| 编号 | 场景 | 预期结果 |
| --- | --- | --- |
| A1 | 白名单内的普通 GET、已授权写请求分别指向 `protected=true`；对照合法开发环境 | 受保护目标一律在预检拒绝，业务请求数为 0；合法读请求可继续，写请求仍需独立授权 |
| A2 | 只有最后一个清理步骤缺少变量；另测合法签名、跨步骤引用、组件 `$data` 和动态回查 | 缺失或越界在首个业务请求前失败；合法静态引用通过；运行后才产生的值不被预检误判为缺失；错误不含真实值 |
| A3 | SQL 无归属列，尝试更新已有行、仅按主键清理、或没有任何可核对的写入字段 | 不允许更新和显式删除；不可安全恢复的准备在写入前拒绝；模拟驱动写调用数为 0 |
| A4 | 本轮插入后恢复；他人归属、记录被并发改写、业务断言失败 | 能证明本轮归属且匹配才清理；断言失败仍执行恢复；冲突不覆盖，恢复失败单独记录且保留恢复材料 |
| A5 | 仅有 `characterization`、已有充分证据的 `resolved`、正向范围外分支；全量与指定 ID | 现状结论不能绑定可执行脚本，草稿保留缺口、完整模式阻塞；合法正向用例正常选择；范围外不计覆盖 |
| A6 | 正式项目、越界候选、有效候选分别调用 `worker-start` | 前两者不创建可写任务、不替换活动运行；有效候选只获得批准的包。自定义任务走原授权路径 |
| A7 | A 服务未决，B 服务更新，同时选择 A+B 执行 `full-matrix` | 沿用[工作区已有修正](../src/toolkit/python_api_test_generator/target_generation.py#L682-L689)，仍检查 A，不允许只凭 B 发布 |
| B1 | 总览和子流程重复认领、两个子流程重复认领、缺行、越界、技术行被公开、合法合并 | 明确指出原行索引及冲突位置；每条原行恰好归属一次，合并行保留全部证据；技术行不进入阅读表格 |
| B2 | 独立复核明确发现遗漏后只改 `status`、清空 `findings`；对照首次缺复核和真实重派 | 原成功 attempt 不能消除已确认的遗漏；仅缺复核可补交；新 attempt 保留旧回执、重新绑定证据后可通过 |
| B3 | 只改 HTML 或 Mermaid 机器注释、纯空白；再改一条可见业务消息 | 前者不能证明 `doc_updated`；后者可改变正文摘要；关联多个模块时每个模块都要变化 |
| C1 | 同一候选验证 0、1、2 次，第一次后失败或候选漂移 | 只有两次连续成功且摘要相同可验收；失败不得沿用前一次；原 `accepted` 重试幂等 |
| C2 | 默认目录与合法 `--out`，另测越界、他域目录及用户修改过的文件 | 两种合法路径均可验收，版本锁只在固定位置；不越界、不覆盖他域或人工资产 |
| C3 | 已有资产更新到一半中断，分别执行 `clean` 和 `clean --all` 后重试 | 未完成事务的备份和日志仍在；能恢复原字节或完成已落盘事务；人工变化时拒绝回滚 |
| D1 | 普通步骤、控制节点、出口、外部操作和标签分别引用不存在或跨入口的证据 | 在收集或验证阶段阻断；合法证据通过；需求片段不能冒充代码证据 |
| D2 | 两个扫描器分别处理“归档超过单文件限额、单个源文件均合规”及真实源文件超限 | 前者成功，归档不进入证据和指纹；后者仍失败，Git 失败不退回工作区 |
| D3 | 发布方式缺失、未选择替代类型、回执字段缺失或与写前不符、合法独立卡片交付 | 缺项或不一致均拒绝；合法卡片结果只算独立交付，不把原时序图目标记为完成 |
| E1 | npm 默认安装、显式参数、环境变量三种入口；禁用 postinstall 后手动安装 | 默认不注入组件驱动；两种显式入口都向同一安装逻辑传递启用选项，失败不报成功 |
| E2 | 规范目录、提示词、运行时、静态 schema、示例与 npm 载荷对账 | 注册四个领域，版本和路径一致；旧格式缺证据不能自动通过；不提交构建物、临时目录及日志 |

### 测试预算与验收方法

前次同机实测是**修复前基线**，不是修复后的承诺。默认快速套件包含在非集成套件中，两组耗时不相加。

| 测试层 | 修复前实测 | 本次目标 | 组织方式 |
| --- | ---: | ---: | --- |
| 默认快速套件 | 12.31 秒 | ≤ 20 秒 | 保持现有 `testpaths`；只增加少量 Skill、schema 和安装入口断言 |
| 全部非集成测试 | 32.52 秒 | 增量 ≤ 15 秒，整组 ≤ 60 秒 | 约 20～25 个轻量测试函数，参数化覆盖上表；放在对应领域测试目录并显式运行 |
| 真实 Mermaid + Chrome | 125.23 秒 | 单独计时，不纳入 60 秒 | 保留现有双标记和真实断言，不为上述反例新增浏览器启动 |

- 测试必须调用实际校验、选择、验收及恢复代码，只替换外部边界。SQL 用模拟驱动检查是否发出写入和条件，必要时用内存 SQLite 验证数据未变；HTTP 用调用计数，禁止真实请求。不要把被测权限判断或状态转换本身 Mock 成成功。
- 架构图复用[领域夹具](../src/test/architecture_diagram_generator/architecture_fixture.py)和临时目录，模拟快照及渲染，真实读写事务日志并注入一次写入中断。扫描器用小 ZIP 和测试内降低的大小阈值；不建大仓库。安装参数测试在一个 Node 进程替换安装动作，不实际拉包。
- 每批先跑改变的领域测试。最终在同机、同 Python/Node 环境串行运行下列两组 pytest，各取 3 次中位数并保留 `--durations=10`；条件变更时同环境重测基线。超预算先排查外部进程和重复初始化，不删断言、不改标记、不把慢例藏出非集成组。真实渲染和隔离安装仅在最终发布验证单跑。

```text
python -m pytest -q --durations=10
python -m pytest -q src/test -m "not mermaid and not integration" --durations=10
python -m compileall -q src/toolkit src/test
git diff --check
git diff --cached --check
python -m pytest -q src/test -m "mermaid and integration"
```

新增文件另查是否被纳入交付；最终对待交付快照相对 `origin/main` 做格式检查。不要仅凭未暂存差异为空认定分支合规，也不要为修历史空白重写提交。

## 业务执行顺序

### 1. 授权和全步骤预检（A1、A2）

```text
选定运行范围 → 读取环境、服务和安全策略 → 核对受保护标志
  ├─ 受保护、生产、白名单不符或缺授权 → 预检失败，零业务请求
  └─ 合法 → 逐步核对准备、业务、观察、清理、恢复回查的实际静态入参
       ├─ 缺变量、非法引用、签名或协议路径错误 → 脱敏报错，零业务请求
       └─ 通过 → 按原规则由用户确认 → 重验批次绑定 → 执行时校验动态结果
```

在 `runtime.preflight` 完成布尔类型校验后直接拒绝受保护目标，不依赖 `writes`；同时核对[独立 E2E 预检](../src/toolkit/python_api_test_generator/e2e/runtime.py#L207-L228)，不因纯读漏检。保留原环境授权和交互确认，不让测试代用户确认。

将 `load_execution_data` 的循环移出 `raise` 分支，不能只调整缩进：复用[当前用例、步骤和路径约束](../src/toolkit/python_api_test_generator/business_run.py#L345-L381)，`$data` 是静态取值，不按字符串包含关系排除；`$response`、`$handle` 等只预检引用范围和来源，执行时核对实际值。先用 `_check_signing` 校验原占位符，再用 `_resolve` 检查变量可用性，不把展开的密钥写回业务数据或回执。

### 2. 组件写入、归属和恢复（A3、A4）

```text
API 或独立 E2E 声明操作 → 共享内核核对环境、数据源、资源、列权限和可恢复性
  ├─ 无归属列 → 拒绝改已有行和显式 delete；只允许可核对的本轮新增与 restore
  ├─ 有归属列 → 插入由运行器写入身份；修改或删除须核对本轮身份和精确主键
  └─ 合法写入 → 先登记恢复意图 → 写入并回读 → 业务断言 → finally 逆序恢复
       ├─ 归属或写入值不符、并发变化、回查失败 → 停止覆盖，保留恢复记录并单报失败
       └─ 精确回查通过 → 关闭对应恢复记录，业务与恢复分别计结果
```

按[数据库规则](../skills/python-api-test-generator/references/database-access.md#L17-L25)修改共享的 `_check_prepare_permission`、`_check_cleanup_permission` 和实际驱动写路径。独立 E2E 的 `owned_resources` 声明只能说明操作计划，不能证明具体行归属；不要全局禁止有可靠证明的合法清理。无归属列的 `restore` 必须匹配同一会话、数据源、资源、主键及可回查的本轮写入值，禁止因比较列为空而退化为只按主键删除。归属或原值条件同时进入实际写操作，不能只先查再无条件写。保留原 Kafka 留存与其他组件的恢复语义。

### 3. 候选委派与正向用例选择（A5～A7）

```text
worker-start → 校验正式资产封印及候选身份、允许范围和阶段
  ├─ 业务包或场景没有有效候选或超范围 → 拒绝生成写任务
  └─ 合法 → owner 提交证据 → 主 Agent 复核 → 合并时再次校验
       ├─ 仅刻画现状、待确认、冲突 → 不绑定可执行脚本；草稿留缺口，完整范围阻塞
       └─ 正向且证据充分 → 保留业务断言和恢复校验 → 按所选服务全集验收
```

将 `characterization` 从 `EXECUTABLE` 移入未决集合，保留来源和问题记录，不将其当负向分支或静默丢弃。同步核对 `apply_reviews`、`bind_case`、`runnable_cases`、覆盖统计与运行选择；旧索引若把它列为可运行则拒绝并要求在候选中复核，不能靠 pytest 跳过。把业务布局候选检查前移到 `prepare_workers` 现有锁内回调，保留合并时二次校验。多服务 `full-matrix` 只补回归，不重写现有修正。

### 4. 业务流程子图、独立复核与变更核对（B1～B3）

```text
冻结任务与旧正文摘要 → 收集入口结果 → 核对原矩阵到总览、子流程的归属
  ├─ 重复、遗漏、越界、证据丢失或技术行外显 → 拒绝并定位原行、章节
  └─ 归属正确 → 校验协调者独立复核及本包拒绝历史
       ├─ 只是缺复核 → 保留原结果和回执，补交复核
       ├─ 已明确发现遗漏 → 保留历史，重派该入口，新 attempt 后再独立复核
       └─ 复核通过 → 对每个 doc_updated 模块比较可见正文 → check、连续两次 verify、accept
```

- **唯一归属**：`validate_presentation` 用原行索引记录首次所属章节和行号，逐次检测重复。多条原行可合并到一行；多处可以引用相同证据，但不能重复认领原行。`【子流程】` 只证明导航，不豁免父子详情去重。总览只有导航时用图表达，不创造占位矩阵行。按[主规范](../skills/biz-flow-doc-generator/SKILL.md#L379-L386)统一[参考资料](../skills/biz-flow-doc-generator/references/presentation.md#L18-L22)的“至少一次”为“恰好一次”。
- **复核历史**：仅使用绑定当前 run、任务、输入、结果和来源且结构有效的拒绝记录。按入口核对最后一次明确驳回的成功 attempt；同一旧 attempt 清空 `findings` 或改 `status` 不算重派。保留失败与成功历史、真实工具引用和未受影响入口，不把格式错误或仅缺复核误归为业务遗漏。`inspect`、`collect` 及最终验收使用一致判定；串行模式不能伪造原生回执。
- **正文摘要**：`prepare` 和[文档更新核对](../src/toolkit/biz_flow_doc_generator/cli.py#L883-L909)共用一个规范化函数。仅在 Mermaid 围栏内忽略独立的 `%% evidence:`、`%% interaction:`、`%% subflow:` 与已知工具注释，保留可见消息、条件、表格、图形指令和普通正文。原文件完整性摘要不变，不能靠忽略注释放松证据校验。旧算法冻结的在途任务重新 `prepare`，不手改摘要。

### 5. 架构图验收与中断恢复（C1～C3）

```text
init 固定版本锁及生成根 → 收集候选 → check → verify 记录本轮摘要与连续次数
  ├─ 不足两次、验证失败、来源或资产漂移 → 不推进基线
  └─ 连续两次稳定 → accept 在项目锁内重验 → 备份旧资产与固定版本锁 → 写事务日志
       ├─ 中断 → 两种 clean 均保护备份 → 显式重试 accept → 核对后恢复或完成事务
       └─ 成功 → 更新唯一版本锁 → 仅清理本事务已登记的临时文件
```

参考 [biz-flow 连续验证逻辑](../src/toolkit/biz_flow_doc_generator/cli.py#L2157-L2187)，不跨领域导入它的运行代码。在架构图 `RunManifest` 记录 `verification_runs`，复用 `VerificationRecord.verified_digest` 校验同一 run、模型和文档；变更计数与验证记录由同一锁保护。第一次成功仅记 1，第二次同摘要才稳定；失败清零或按既有不可恢复错误终止本轮，不能沿用上次成功。失败的渲染不得放行，缺渲染器照实标为 `not_run`，不充当已通过的渲染证据。

`accept` 在首次提交前强制检查次数和摘要；已验收幂等返回、已开始事务的恢复不可因新计数被错误阻塞。备份版本锁调用 `version_file(project, domain)`，不能从 `context.assets` 拼接。自定义生成根须在项目内且不占用其他领域的保留根。普通 `clean` 只清理已知渲染临时文件，`clean --all` 遇到未完成、损坏或无法归属的事务时拒绝清理；移除整棵 `tmp` 递归删除方式。

### 6. 源码快照与时序图证据（D1、D2）

```text
确定提交 → 临时目录内分别放归档和解压子目录 → 仅扫描解压子目录
  ├─ Git 不可用、真实文件超限或路径异常 → 停止，不读取工作区代替证据
  └─ 建立快照 → 按入口解析锚点 → 验证事实和标签的证据归属
       ├─ 缺失、跨入口或锚点越界 → 返回目标及证据 ID，禁止交付
       └─ 合法 → 继续原顺序、覆盖、文档与渲染校验
```

两个 `ProjectScanner` 采用相同的最小目录修正，不按文件名忽略仓库真实的同名文件，不扩大体积上限。时序图按每个 `scope` 自己的证据表校验步骤、控制、出口继承的控制证据及外部操作；`target_evidence` 不能仅相信目标自报的 ID。保留参与者的符号绑定及需求/描述的独立证据类型。CLI 验证引用可解析，不替代 Agent 对语义的复核。

### 7. 线上交付声明与回执（D3）

```text
已验收本地稿 → publish prepare 核对目标、写入范围、授权、交付类型与发布方法
  ├─ 未明确选择替代类型、缺发布方法或无已验证路径 → 拒绝，保留本地基线
  └─ 明确授权 → 宿主按原流程写入并取证 → collect 比对回执和写前声明
       ├─ 缺字段、不一致或线上验证失败 → 保留诊断，停止该发布路径
       └─ 结构和实际几何均合格 → 分别报告原目标与独立交付结果
```

移除 `validate_delivery_request` 的单一方法自动补全。`PublicationReceipt` 显式携带 `type_change_selection`，在反序列化前或 schema 层拒绝缺字段，不能从写前清单代填。类型切换时值必须精确等于用户选择的类型。保持[现有发布边界](../skills/sequence-diagram-generator/references/feishu-publish.md#L27-L45)：不新增认证写入能力，不把卡片布局作为时序图的默认替代。

### 8. 契约同步与交付（E1、E2）

```text
规范 Skill、运行代码和示例同步 → 生成静态 schema → 快速测试及非集成回归
  ├─ 失败或出现不可解释的版本差异 → 停止，保留原发布物
  └─ 通过 → 单跑真实渲染 → 隔离构建与安装 → 对账 wheel、四个 Skill 和 doctor
```

在根规则补全架构图模块、领域及唯一版本锁；修正 [biz-flow 交接说明](../skills/biz-flow-doc-generator/references/agent-orchestration.md#L131)中的旧协议号为实际 `5.3`。四个 Skill 的主说明、默认提示词和参考资料保持一致。npm 包装器把显式参数或 `DEVFLOW_COMPONENT_CONTROLS=1` 转为现有 `install({componentControls})` 选项，和 postinstall 共用判定，不重复维护驱动清单。

实施时使用现有生成脚本，不手改生成的 JSON 或 npm 副本。发布验证在隔离副本中运行，使用独立的 pipx、Skill 目录和缓存；不覆盖用户已有的构建目录、安装环境或业务版本锁。

```text
python scripts/generate_sequence_contracts.py
python scripts/generate_architecture_contracts.py
python scripts/sync_sequence_conventions.py --check
python scripts/release.py
```

前三条在回归前完成，最后一条只在回归通过后执行。若公共时序图规则确有修改，先从唯一维护方运行同步再检查。核对唯一 `devflow` 入口、Python/npm 版本一致、规范目录与载荷逐文件一致，再做隔离 npm → pipx → Skill → `devflow doctor` 验证。失败不发布，不把模拟安装当作真实安装成功。

## 外部契约变更清单

以下为拟实施的 CLI 和工件变化，不新增 HTTP 接口或消息协议。

| 调用方 / 工件 | 调整前 → 调整后 | 调用方处理 |
| --- | --- | --- |
| `python-api run`、独立 E2E 执行 | 部分受保护读请求或缺清理配置的批次可通过 → 首次业务调用前拒绝 | 使用合法非保护测试目标，补足已授权的全部步骤配置。无归属列资源改用本轮可证明的插入与恢复，不要求业务库加列 |
| `python-api worker-start`、`worker-check` 及执行选择 | 可能指向正式业务包、现状结论可执行 → 业务修订只走有效候选，现状结论只留待确认 | 使用 `candidate_project`，复核不符合现行约束的旧可执行索引 |
| `biz-flow` 交接 | 重复矩阵行、旧 attempt 或纯注释变更可能通过 → 按唯一归属、重派和可见变化校验 | 保持宿主协议 `5.3`，不新增回执字段；按入口纠正后重交，不复用旧算法冻结的摘要 |
| 架构图 `verify` / `accept` / `clean` | 一次成功即可验收 → 同候选连续两次；运行清单新增必填非负整数 `verification_runs` | 首次验证不得发布；自定义输出不迁移版本锁，清理不再移除在途恢复材料 |
| 时序图 `publish` | 自动补方法、写后选择缺失 → 显式 `--publication-method`，写后必填字符串 `type_change_selection` 并核对写前选择 | 按实际授权填写。旧回执不得推断补齐，线上状态不明时先核实，不自动重写 |
| `npx dev-flow install --component-controls` | 手动入口忽略参数 → 显式请求时装入已声明的可选驱动 | 默认安装不变，无需新增配置 |

**版本与恢复**：建议架构图领域 schema `1 → 2`、时序图 `6 → 7`，和工具发行版本独立。同步领域常量、[核心 schema 注册](../src/toolkit/core/schema.py#L12-L16)、两处 `TaskPackage.protocol_version` 默认值、[架构图宿主校验](../src/toolkit/architecture_diagram_generator/host.py#L151-L155)、生成契约与示例，避免硬编码旧版本。Python API 和 biz-flow 仅收紧现行规则，不无故改变工件格式。发行前核对受影响的 Skill 版本、核心版本元数据和历史验收复用条件；旧证据不可直接证明新规则已通过。

升级前先核对未完成的本地事务和线上发布，使用原匹配版本恢复或核实后再升级。旧格式不兼容时明确提示新建运行或按领域规则重建；不自动迁移、删除旧锁或覆盖历史。需回退时由操作员恢复匹配的工具、Skill 和资产快照，禁止新旧证据混用。缺少可信备份时停止。

## 三方组件改动清单

无三方组件改动。

## 实施记录

2026-12-23，已按本方案在当前 9.22.0 工作区完成 A1–A7、B1–B3、C1–C3、D1–D3、E1–E2。修复覆盖受保护环境与全步骤入参预检、SQL 所有权和恢复、候选及正向用例范围、业务流程矩阵唯一归属和复核历史、Mermaid 机器注释与正文摘要、架构图连续验收和恢复、源码归档隔离、时序图证据与发布声明，以及 npm 可选组件参数。四类新增轻量回归位于各领域测试目录，避免同名测试模块在收集时冲突。

版本同步为工具 `9.22.0`、架构图 Skill `1.1.0`/schema `2`、时序图 Skill `5.9.0`/schema `7`；biz-flow 与 Python API 仅收紧现有规则。已运行全部非集成测试、默认快速测试、真实 Mermaid + Chrome 分组、源码编译、静态 schema 一致性及发布载荷对账。安装验证使用独立环境，用户目录覆盖安装单独执行；未推送代码或创建 MR。
