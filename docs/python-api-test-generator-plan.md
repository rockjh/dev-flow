# 统一 Python 接口与 E2E 测试 Skill 修改方案

## 需求目标

`python-api-test-generator` 统一提供接口测试与独立 E2E 测试能力。生成项目交付可阅读、可调试的 pytest 脚本。接口用例按微服务和业务模块分包，独立 E2E 按中文业务场景组织，两者直接调用同一份服务接口封装。开发者无需安装外部接口测试工具即可生成、检查和执行新项目。

API 的业务规则、Agent 分析要求、模块委派、样例、锁和报告，以及独立 E2E 的场景证据、环境控制、隔离、恢复及真实执行验收，均由 `python-api` 领域统一承接。现行命令为 `devflow python-api` 及 `devflow python-api e2e-*` 子命令，资产与版本锁以当前 Skill 文档为准。

该 Skill 沿用 biz-flow 的通用工作模式。业务服务可以用 Java、Go、Python 或其他技术栈实现，Python 用在自动化测试侧。入口、服务归属、业务分支和预期结果由各项目已验收的 biz-flow、对应 OpenAPI 及固定提交证据决定。Agent 主导针对用户目标的业务分析、用例和场景设计及脚本落地。CLI 负责冻结输入、检查覆盖与所有权，按获得授权的范围运行和报告。任务管理、订单和支付作为教学与回归样例，由测试侧显式提供。详见 [biz-flow 的 Agent 交接规则](../skills/biz-flow-doc-generator/references/agent-orchestration.md)。

## 涉及改动的服务

| 模块 | 拟修改内容 | 复用依据 |
| --- | --- | --- |
| Skill 及 Agent 提示词 | 只维护规范目录 `skills/python-api-test-generator/`，包含 `SKILL.md`、`agents/openai.yaml`、`references/` 和 `example/qa/`。默认提示词只路由到本 Skill。 | [Skill 规范](../skills/python-api-test-generator/SKILL.md) 与 [Agent 默认提示词](../skills/python-api-test-generator/agents/openai.yaml)。 |
| 接口契约和 Python 生成器 | 在 `src/toolkit/python_api_test_generator/` 统一提供 OpenAPI 解析、设计规则、值解析、模块清单、fixture、增量指纹与 QA 锁。测试定位由可校验的 Python 用例及函数承载。 | [OpenAPI 解析](../src/toolkit/python_api_test_generator/parse_openapi.py)、[设计规则](../src/toolkit/python_api_test_generator/design_rules.py)、[增量约定](../skills/python-api-test-generator/references/incremental-generation.md)。 |
| 执行器与报告 | 使用 Python HTTP 调用、pytest 和逐请求回执。统一客户端负责超时、目标限制、认证、按协议签名和脱敏。业务项目只放业务封装、测试、配置和轻量启动器。 | [运行入口](../src/toolkit/python_api_test_generator/runner.py)、[受控运行时](../src/toolkit/python_api_test_generator/runtime.py)及[报告要求](../skills/python-api-test-generator/references/execution-evidence.md)。优先复用现有 Python 依赖与标准库。 |
| E2E 生成与执行 | 独立 E2E 承接发现、控制矩阵、场景所有者、受限 pytest 调用、步骤证据和恢复校验。与 API 共用 HTTP、fixture 和报告写入，按各自的验收条件计算结果。 | [场景定义](../skills/python-api-test-generator/references/standalone-e2e/workflow.md)、[场景资产](../skills/python-api-test-generator/references/standalone-e2e/scenario-artifact-policy.md)、[独立 E2E 运行器](../src/toolkit/python_api_test_generator/e2e/runner.py)。 |
| devflow 发布面 | 更新仓库领域清单、CLI 静态注册、schema、doctor、Skill 安装与发布测试。新增领域联用已有 `core` 的信封、退出码、脱敏和工件契约。 | [仓库规则](../AGENTS.md)、[CLI 注册](../src/toolkit/cli.py)、[发布脚本](../scripts/release.py)。 |

### 生成项目与写入边界

用 `--project` 指定与业务源码仓库分开的测试项目根目录。`init` 建立项目的 `pyproject.toml`、`README.md` 和 `.gitignore`，并用 `--source-root` 登记相应业务服务的 Git 仓库。环境模板及用例生成到测试项目内部。业务仓库作为只读取证输入。

```text
<独立测试项目>/qa/
├── contracts/
│   ├── <service>/openapi.json
│   ├── <service>/<module>/              # endpoints、logic、cases、flows、fixtures 引用、排除项、CASES.md
│   ├── module-map.yaml                   # 经审核的服务与模块归属
│   ├── coverage.yaml                     # 从模块清单汇总的索引
│   ├── generation-state.yaml、qa-lock.yaml
│   └── python-api-test-generator-version.json
├── constraints/                          # 设计规则映射、观测与模拟数据约束
├── services/<service>/<module>/api.py    # 路径、参数及响应，API 和 E2E 共同导入
├── tests/api/<service>/<module>/         # 每个操作一份 test_*.py，用稳定 ID 区分分支
├── scenarios/<中文场景>/                  # 场景定义.yaml、业务数据.json、业务流程图.md、test_<场景>.py
├── fixtures/                             # 已登记的业务测试数据与文件
├── configuration/
│   ├── config.yaml                      # 项目默认环境 active_environment
│   └── environments/<env>.yaml           # 各服务地址、变量引用和环境安全策略
├── conftest.py                           # 薄 fixture 声明，通用实现随 devflow 安装
├── execution/                            # 全局及服务/模块级全部、正向轻量入口
└── reports/                              # latest.md 和按次脱敏的权威执行结果
```

一个已审核的 `service_id` 绑定协议来源和业务仓库提交。服务内按已验收业务设计及模块映射确定唯一 `module_id`，多 Tag、同名服务或 Python 包名归一化冲突时报告候选。路径名使用可导入的稳定包名，中文名称作为展示字段。旧 `case_id` 在原服务内继续使用，跨服务身份以 `(service_id, module_id, case_id)` 对账。API 与 E2E 都从 `services` 导入操作，E2E 的准备和恢复也通过受控 fixture 完成。

## 验收要点

| 场景 | 可观察的预期结果 |
| --- | --- |
| 业务矩阵有多个分支 | 每个范围内 HTTP 入口、每条正常、失败和异常分支都有 case 引用、经证实的不适用理由或具体缺口。故意移掉一条分支证据、一个规则引用或分支断言，严格检查应失败。 |
| 同名模块分属两个服务 | 各自生成可独立收集的 Python 包、用例、契约与回执。按服务运行只收集该服务，按模块运行同时绑定所属服务。另一个服务的锁和结果不被推进。 |
| 任务管理样例迁移 | 对账原 4 个 HTTP 操作和 30 个稳定 case ID，逐项核对请求、预期、断言、来源及就绪状态。覆盖清单列出可执行、待确认及差异原因。查出旧快照的错误也保留原 ID 和纠正依据。 |
| 同一操作被 API 和 E2E 使用 | 两个测试均导入同一份 `api.py`。在隔离样例中改动一次序列化逻辑，两种测试观察到相同请求变化。验证缺失头、空值、文件、非 JSON 响应和 4xx 能到达对应断言。 |
| 有序、异步或跨服务流程 | 用场景自己的资源 ID 串联步骤，校验顺序、实际捕获与使用、最终状态和恢复。有界轮询超时、关联到其他运行或清理失败时，报告具体步骤及恢复线索。 |
| 生成与执行 | 无需外部接口测试工具即可完成隔离样例。静态检查和测试收集期间外部 I/O 次数为零。未授权目标、草稿、空收集、跳过、缺失回执、无断言观察和部分执行均不能产生全量 `verified`。 |
| Git 快照、增量与回退 | 从两个提交生成实际新增、变更、删除清单。同一目标提交下的未提交改动不进入证据和指纹。相同输入再次生成无内容差异。手改脚本保留并标记复核，删除接口先记录清理提示。迁移中断保留旧基线和历史报告。 |
| 切换测试环境 | 对同一套脚本用两个隔离环境运行，API 与 E2E 各自命中选定环境的服务地址。显式切换只对本次运行生效，报告写明环境和配置摘要。缺少环境、服务、凭据或授权时，对应预检拒绝业务请求。环境间不可复用验收结果。 |

### Agent 的分析交付标准

将以下要求同时写入 Skill 主指令和默认提示词，详细示例放在新版 `references/case-matrix.md` 和模块交接说明中。检查器验证 ID、来源、范围和覆盖计数，主 Agent 按原文核实业务语义。参考[现有矩阵](../skills/python-api-test-generator/references/case-matrix.md)及[模块交接规则](../skills/python-api-test-generator/references/parallel-generation.md)。

1. **确定覆盖范围。** 读取已验收的 biz-flow 矩阵和版本锁。逐入口、逐分支核对调用方请求、API 返回及流程图中的分支消息，再用该服务的 OpenAPI 绑定方法、路径、实际参数和响应。固定提交源码补充绑定、数据准备和实现事实。设计决定业务预期，运行观测记录偏差。CLI 未提取的正文由 Agent 阅读原文核实。
2. **逐分支交回可复核结果。** 每行包含 `service/module → endpoint → branch/design_rule → case_id`、来源文件/行号/必要引文/提交、前置状态、请求值、调用方可观察的差异、精确断言或缺失事实。保留 `explicit / derived / unknown` 的依据。覆盖成功、认证、授权、参数校验、查询、文件、业务错误、幂等/并发八类适用项。成功分支须有业务结果或状态断言。
3. **确定能否执行。** 对数据准备、有序调用、轮询、并发、故障控制和清理逐项核实可行性。`contract-draft` 把缺证分支保留为 `review_required` 并报告 `pending`，执行器排除它们。`full-matrix` 遇到未解决缺口即阻塞。来源缺失、归属冲突、过期锁和不安全目标属于结构性失败。单模块的有序接口流程沿用旧规则，跨模块或跨服务流程由 E2E 场景承接并反链到原分支。
4. **确定谁写、谁验。** 两个及以上独立 API 模块一次冻结授权集合，按 `service/module` 委派；独立 E2E 场景按场景委派。模块 owner 只写自己契约、服务封装、API 用例和 state 交接位置，场景 owner 只写自己的场景。先收齐模块产物、冻结共享接口，再生成依赖它们的场景。主 Agent 负责公共配置、锁、全局覆盖和最终报告。
5. **保留真实交接。** 每批最多 10 个原生子代理且服从实际槽位。`tasks_prepared` 后继续派发、收集，用真实 run、task、owner、attempt、文件摘要与宿主记录核验结果。单槽位的原生顺序执行与显式串行接管分别记录。失败重试保留历史，收集不全报告 partial，只有真实重叠可宣称并行。主 Agent 核对每条分支结论及未决项，单纯生成了脚本不构成执行回执。

**模块任务书示例。** “你负责 `task_service/tasks`。逐一核对已冻结矩阵中的创建、列表、详情和取消入口及其所有分支。针对幂等冲突，列出第一次请求的状态、第二次变化的字段、共用的合法 key、预期错误和两次请求的关联证据。每条结论交回来源和 case ID，缺项注明究竟缺哪份证据。只在任务包指定的模块目录写入，返回实际工件摘要和本次 attempt。”主 Agent 验收时从矩阵抽取分支反查脚本，再从脚本反查业务规则；能从任一方向查出遗漏，才接受模块交接。

**参考资料。** 本 Skill 的 `references/` 覆盖离线 Swagger、覆盖、增量、执行配置/入口/证据、fixture、数据库、集成、版本管理与同步；独立 E2E 另有场景工件、发现/控制、原生场景交接规则。主指令和默认提示词均要求先读本 Skill 的 `references/diagram-conventions.md` 再处理时序图，使用仓库同步机制、现有领域校验及排版检查。

### 样例如何迁移

以仓库内任务管理快照为逐项对账清单。原样例有创建、列表、详情、取消 4 个操作，30 条用例中有 22 条协议校验、8 条设计用例。原始输入位于测试侧的任务管理样例夹具中，Skill 的 `example/qa/` 仅发布生成产物。样例证据采用仓库相对位置和固定提交，移除快照中的机器临时路径。输入说明、业务规则与用例清单由测试侧维护。

| 样例 | Python 产物与评审条件 |
| --- | --- |
| 列表缺少 `X-Tenant-Id` | `tests/api/task_service/tasks/test_list_tasks.py` 保留 `LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID`。fixture 提供其他合法配置，仅移除这个公共头。断言 HTTP 400、`code == "INVALID_REQUEST"`、`message == "invalid query"`。该业务头与认证凭据分别处理。 |
| 创建幂等冲突 | `TASK_CREATE_CONFLICT` 要求同租户、同一个已使用的有效 key、不同请求体。旧快照的 `reused` 只有 6 个字符，协议最少 8 个字符，直接照抄可能先触发 400。用本次运行专属的合法 key，准备第一次创建并记录资源，再提交不同请求体，断言 409 与 `IDEMPOTENCY_CONFLICT`。准备或恢复无法证明时保留草稿。业务错误以实际分类展示和筛选。 |
| 创建成功 | 设计指定 `201`、`queued` 和业务码 `TASK_ACCEPTED`，协议的 `Task` 列出了 `status` 等字段，未声明业务码路径。Agent 须注明字段绑定证据，不能沿用旧快照假定 `$.code` 或悄悄删掉该期望。未能补证时记录具体缺口。 |
| E2E 正例与反例 | 旧样例的流程清单为空。另建明确标为合成的测试输入，给出已验收的场景设计、两个服务协议、固定源码、资源关联和恢复方式，生成“下单支付成功”。下单取得 `order_id`，支付引用同一 ID，再按设计观察订单最终状态并清理。反例移除最终状态或关联证据时应阻塞。受控本地服务的执行结果只证明样例链路。 |

以上具体数值和边界取自测试侧维护的任务管理样例输入与流程清单。新增回归再用一小组 fixture 覆盖服务重名、文件上传、签名及数据恢复等原样例未覆盖的能力。

拟生成的列表用例如下。`task_api` 由同一服务封装提供，`omit_headers` 在合并公共头之后生效。标记绑定稳定 ID，便于覆盖矩阵和实际执行回执对账。

```python
import pytest


@pytest.mark.case_id("LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID")
def test_缺少租户头时返回参数错误(task_api):
    response = task_api.list_tasks(omit_headers={"X-Tenant-Id"})
    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert body["message"] == "invalid query"
```

## 业务执行顺序

```text
选择服务、模块或 E2E 场景，冻结设计、OpenAPI、配置和各业务仓库的提交
  ↓
Agent 逐入口和分支核实证据 → 服务/模块 owner 输出契约、共享操作、pytest 用例
  ├─ 草稿存在缺口 → 输出 pending、引用和待确认项
  ├─ 严格模式存在缺口或归属冲突 → 阻塞并返回脱敏诊断
  └─ 模块校验通过 → 场景 owner 绑定共享操作、逐步证据和恢复 → 主 Agent 合并
      ↓
离线静态检查、资产所有权与源码指纹校验 → 生成报告
      ↓ 有对应目标与操作的执行授权
环境预检 → 受控 pytest 收集 → E2E 按规定只读冒烟 → 选定 API/场景执行 → 恢复
      ↓
稳定 ID 对账实际请求、断言、JUnit、流程步骤和清理记录 → 按测试范围出具报告
```

**Python 运行边界。** 共用客户端处理公共 Header 覆盖与省略、变量解析、文件上传、负向 HTTP 响应、协议指定的签名。生成代码只接受受支持的请求和断言结构，模板安全编码字符串及路径。脚本和 fixture 在导入、收集阶段须通过既有静态安全检查，业务请求在授权运行上下文中才开放。现有 E2E 使用场景级 `--confcutdir`，根 `conftest.py` 的自动发现无法跨过这一边界。统一执行器显式载入随已安装 devflow 发布的受控 fixture，按已封印的服务包绑定业务操作，并验证同名模块收集。继续禁用第三方插件自动加载，限制可改变选择或成功语义的 pytest 参数。

**执行范围和报告。** 全局、单服务、服务内单模块支持全部与正向。正向只选 `success/normal` 且无需人工确认的用例。独立 API 用例按增、查、改、删排序，显式流程遵循声明的步骤和关联值。E2E 按场景选择，沿用控制矩阵、环境探测、隔离、业务步骤、恢复和最终校验。带副作用的操作按具体环境授权。输出脱敏中文报告，列总数、已执行、通过、失败、未执行、实际差异和恢复标识。保留数据库断言与 run-owned 模拟数据能力及授权检查。局部执行只推进相应范围，完整验收才可推进整体状态。

### Git 版本与增量更新

每次生成固定各业务仓库的目标 Git 提交，默认使用已提交的 `HEAD`。证据、模块归属与输入指纹绑定到这些提交。版本文件分开记录 Skill 发布版本和已验收的业务源码提交，QA 状态锁记录输入和生成资产摘要。增量核对基于两端实际 Git 差异，列出新增、变更、删除的文件和受影响用例。工作区未提交修改仅作诊断，无法解析基线时停止增量更新。局部或失败运行保留原全局基线。生成的 Python 脚本、契约和不含密钥的环境配置可在测试项目的 Git 仓库中独立提交，评审时用 Git diff 查看用例与业务规则的联动变更。参照 [biz-flow 版本管理](../skills/biz-flow-doc-generator/references/version-management.md) 和 [Python API 版本管理](../skills/python-api-test-generator/references/version-management.md)。

### 测试环境切换

项目配置中的 `active_environment` 指定默认环境。运行时可通过 `--env <name>` 临时覆盖，选择顺序为显式参数、配置中的默认环境。缺少可用环境时，预检返回明确错误。环境名称由项目定义，例如 `local`、`test`、`staging`。[Python API 环境约定](../skills/python-api-test-generator/references/execution-config.md)

```text
devflow python-api run --project . --suite api --service task_service --env test
devflow python-api run --project . --suite e2e --env staging
```

每次运行选定一套环境配置，API 解析所选服务，E2E 要求该场景中的所有服务和依赖均有同一环境下的映射。配置可记录服务地址、引用的凭据环境变量和环境安全策略。凭据值在运行时读取。预检锁定本次目标并核对目标白名单、授权和必要变量，遇到缺失或目标不一致即阻塞。受保护环境继续禁止模拟数据写入和清理。报告记录环境名、脱敏的目标摘要和配置指纹，验收结果按环境绑定。切换环境仅影响本次执行，Git 基线由验收流程推进。

**实施顺序与退出条件**

1. **冻结迁移清单。** 对当前工作区的 Skill、默认提示词、参考资料、生成模板、既有回归及 npm 安装面形成逐项映射。纳入正在修改的分支证据与模块交接规则，实施前复核最终落点。冻结任务管理的 30 个 ID 和断言基线，补齐共享客户端和 E2E 样例输入。
2. **先贯通一个模块。** 完成 `task_service/tasks` 的生成、静态检查、受控 pytest 执行和报告，在不依赖外部接口测试工具的隔离环境中验证。对比公共头省略、签名、mock 数据、文件、手工修改保护和命令筛选。原能力有缺口时记录阻塞，不能以删减用例通过迁移。
3. **接入 E2E 和多服务。** 用第二个服务验证同名操作分包、模块交接和场景复用。运行通过、故意断言失败、缺证、越界写、超时、清理失败等回归，验证各自的退出码与权威报告。
4. **只支持当前契约与发布。** 不保留历史资产格式、旧命令入口或兼容转换；当前版本只接受现行目录和锁。发布前同步规范目录与 npm 载荷，核验唯一 CLI 入口与当前启用的三个 Skill。
5. **发布验证。** 先跑生成器、运行器、Skill、CLI、安装器和上述样例的定向测试，再执行 `python -m pytest -q`、`python -m compileall -q src/toolkit src/test`、`git diff --check`。运行 `python scripts/release.py`，复核单一 `devflow` 控制台入口和规范目录/载荷一致，再完成隔离 npm → pipx → Skill 同步 → doctor 及安装版样例验证。生成、静态通过、样例执行、真实业务验收分别记录。

## 外部契约变更清单

| 调用方关注点 | 拟议契约 |
| --- | --- |
| CLI | `devflow python-api generate/check/run --project <独立测试项目>`。`--suite api\|e2e\|all` 选择套件，`--service <id> --module <id>` 限定 API，`--scenario <id>` 限定 E2E，`--positive` 限于 API。`run --env <name>` 为本次运行选定环境。不兼容的组合报参数错误。保留全局和模块级 `run-all`、`run-positive` 轻量入口，新增服务级筛选。 |
| 可执行资产 | 按服务、模块分包的 pytest 脚本与环境配置。模块清单通过 case ID 绑定相对脚本及测试函数或参数化 ID。由工具收集实际 node ID，对照执行范围验证唯一性。 |
| 版本与状态 | `qa/contracts/python-api-test-generator-version.json` 是本 Skill 唯一版本基线，`artifact_root=qa/contracts`，独立 E2E 的业务字段位于其 `e2e` 段。`qa-lock.yaml` 单独记录 QA 状态。基线记录输入仓库提交、设计/协议、模块、场景及配置指纹。一个 QA 根只允许一个写入所有者。 |
| 报告与安装 | `qa/reports/latest.md` 给出最近一次尝试和权威脱敏报告位置，生成和真实执行使用各自证据。现有 `devflow` 包继续提供唯一入口，新 Skill 目录、frontmatter、版本锁和 npm 载荷统一使用 `python-api-test-generator`。 |

## 实施与安装记录

已发布到本机用户目录的 Skill 版本为 `1.0.0`，对应 `devflow 9.4.0`、`python-api` schema `1`。仓库内的规范 Skill、npm 包和用户安装目录逐文件核对一致（65 个 Skill 文件），内嵌 wheel 与源码逐文件核对一致（101 个运行时文件）。正式 tgz 的 SHA-256 为 `68dd866b92a845c15b15770239dd5049e2d00341c200ed5d0dcf94ed13460d0f`。隔离 npm → pipx 安装及当前用户入口的 `doctor` 均通过。

任务管理样例保留原 30 个稳定 ID，并补充 2 个分页边界。回环 HTTP 服务上 24 个可执行用例通过，8 个设计用例保留待确认。使用用户目录里的运行时复验了公开 CLI 从 Git 固定输入生成到两套环境执行的闭环，也在不依赖外部接口测试工具的进程环境中跑通了双服务 E2E。双服务 E2E 测试覆盖成功、关联错误、轮询超时、恢复失败及缺少环境授权；API 和 E2E 共享操作的请求变化已在两套测试中观察到。SQLite 提供精确单行观察和本次运行独占的数据准备及恢复。其他数据库驱动与自定义脚本交由当前 Skill 的受控执行规则逐项核实。

全仓并发回归首轮为 1081 项通过、6 项跳过、51 项子测试通过、3 项失败。修复 Windows 长路径 JSON 工件写入和场景重封测试夹具后，长路径 worker 回归 23 项通过，核心、快照和时序图交接回归 90 项通过、2 项跳过。旧时序图出现的文件拒绝访问用例已单独复测通过。跨进程样例重建、全仓编译和 Git 差异检查通过。

### 9.4.1 运行时修补

补跑全仓回归时，数据准备测试的原子替换在 Windows 上触发拒绝访问。共享 JSON 写入对 Windows 的拒绝访问、共享冲突和锁冲突执行有限次数的原子替换重试。持续失败时原文件保留，错误照常上报。定向回归通过 10 项。修补版全仓回归通过 1086 项，跳过 6 项，51 项子测试通过，耗时 29 分 49 秒。

`devflow 9.4.1` 已通过隔离 npm → pipx 安装及 `doctor`，并覆盖本机用户目录。已安装的共享写入模块经字节核对，用户目录中的 65 个 Skill 文件与发布载荷一致。修补版 tgz 的 SHA-256 为 `57d451c9e679ed2b2ebf0c95a5d578eeef96bb7d617bf4ca31c2027f23ea2ada`。

### 9.5.0 独立测试项目

`init --project` 在独立路径初始化测试项目，`generate --project` 生成该项目内的测试资产。项目与任一登记的业务源码仓库路径重叠时拒绝初始化和生成。新项目启动器使用 `--project`，旧启动器仍可按原方式运行。测试项目可以独立维护 Git 历史。

通过了项目初始化、生成、检查、环境切换、路径重叠门禁、旧 QA 显式读取和启动器定位验证。全仓并发回归 1083 项通过、6 项跳过、51 项子测试通过。3 项失败来自 biz-flow 缓存及浏览器排版测试，串行复验的 18 项相关用例全部通过。禁用业务源目录内的生成已通过安装版复验。用户目录安装 `devflow 9.5.0` 后 `doctor` 通过，65 个 Skill 文件与规范源逐文件一致。

## 三方组件改动清单

无三方组件改动。
