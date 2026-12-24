# biz-flow 通用 Agent 优先修复方案

状态：已实施、覆盖安装并完成当前固定提交的全范围验收；权威结果见第 11 节。
适用代码：`D:\code\dev-flow`；方案实施基线为 `624676e`，最终跨平台稳定性修复已落入本地提交 `2b3b0b7`（未 push）。
基线契约：devflow 9.2.1、biz-flow Skill/adapter 5.3.0、领域 schema 6、宿主协议 5.0
目标契约：biz-flow Skill/adapter 6.0.0、领域 schema 7、宿主协议 5.0；升级采用严格断代，旧运行只读对照并重新 prepare。
目标项目证据：`D:\code\sd\mno\mno-traffic`，当前复验 target `6ba5e72e77c526bddcddb19a556089fd7641d9bc`

历史最终验收运行：`eed2c7930646476f9184ee0fe63f847d`。权威 manifest 为
`C:\Users\306533\.local\state\devflow\artifacts\biz-flow\eed2c7930646476f9184ee0fe63f847d.json`；check、verify 权威结果分别为同目录下的 `.check.json` 与 `.verify.json`。

当前复验运行：`17a4faec9df6424f9af598e18b5d6d34`，任务包绑定上述 target 和 source fingerprint
`affe65ca207aeca106cecfda14b32f23790a2a83afaa78c188cf49397edc699a`；重绑定 submission 权威路径为
`C:\Users\306533\.local\state\devflow\artifacts\biz-flow\17a4faec9df6424f9af598e18b5d6d34\revalidated-submission.json`。

## 1. 结论

当前 biz-flow Skill 的文档已经写明“静态适配器只是提示，不能替 Agent 判定最终阻塞”，但运行时报告、恢复文案和 Skill 操作说明仍把静态适配器的每个 gap 当成 `blocked`，并优先引导修复语言适配器。这与“通用 Skill、Agent 自行探索”的定位冲突，也是 mno-traffic 在 prepare 后停手、没有进入逐入口 Agent 分析的原因。

本方案不扩展任何语言或框架适配器，不新增 `com.platform.sp`、Spring、XXL-Job、Lombok、MapStruct、QueryDSL、Maven BOM 等专用规则。修复集中在三层：

1. **Skill 层**：只约束输出格式、证据格式和强制门禁；明确静态 gap 是 Agent 的待核对问题，不是最终阻塞。
2. **Runtime 层**：prepare 报告区分 `analysis_required` 与真正的 `blocked`；允许 Agent 用 `business_flow.gap_assessments` 对 gap 分组给出 `resolved|boundary|unresolved`；只有 `unresolved` 或缺失证据才阻塞。
3. **Static adapter 层**：保持现有语言解析能力不变，只提供注册清单、可达事实索引和 gap 位置；不因目标项目使用某个框架而增加适配代码。

修复分三步交付：

| 步骤 | 契约变化 | 目标 | 是否必须 |
| --- | --- | --- | --- |
| P0 | Skill 5.3.1 / schema 6 / adapter 5.3.0（事实结构不变，过渡） | 修正报告语义、恢复文案、Skill 说明和静态 outcome 否决 | 否，未单独发布 |
| P1 | Skill 6.0.0 / schema 7 / adapter 6.0.0 | 增加 gap 分组对账，解决大规模逐 finding 对账不可操作的问题 | 已实施 |
| P2 | Skill 6.0.0 / schema 7 | 增加注册覆盖缺口的通用 Agent 复核，不引入语言规则 | 已实施 |

### 1.1 与既有方案的关系

- [biz-flow-platform-contract-coverage.md](biz-flow-platform-contract-coverage.md) 第 1 节的“Skill 指导 Agent、静态适配器只提供索引和疑点”是本方案的直接依据，继续有效。
- [biz-flow-business-capability-implementation.md](biz-flow-business-capability-implementation.md) 中“扩展 Java 平台委托、Lombok/MapStruct、QueryDSL、事务代理、执行器等适配能力”的工作，降级为**可选增强**，不再是 biz-flow 交付的前置条件。目标项目不应为了生成文档先补齐语言/框架适配器。
- 本方案不扩展 `java_behavior.py`、`python_behavior.py`、`tree_behavior.py` 的语言或框架语义；实现中仅保留必要的通用事实重建 `disposition` 标注（例如标准 JDK 路径调用和明确配置的命名策略），不替 Agent 解释业务行为。

## 2. 实跑证据

### 2.1 mno-traffic 的 prepare 结果

| 指标 | 结果 |
| --- | ---: |
| 业务入口 | 94 |
| 排除入口 | 1 |
| 静态 gap 入口 | 94 / 94 |
| 静态 gap 总数 | 2855 |
| 单入口最大 gap | 372（`SalablePlanFulfillmentReceiver#receive`） |
| 单入口最小 gap | 4（`OperationLogResourceController#modules`） |
| `business_flow` 可用的冻结 outcome | 最小入口仍有 1 条 `entry_response` |

本次运行的 `run_id=f7bf6f7cb9c046b4965bbf010ac42105` 仅作为问题证据，不作为后续验收复用；Skill/schema/adapter 升级后必须重新 `prepare`。

最小入口的 4 条 gap 全部是 `CALL_CONTRACT_UNSUPPORTED`，`candidates=[]`：

- `com.platform.sp.framework.common.util.CHeaderUtil.buildCHeader`
- `QueryOperationLogModulesApplication.setHeader`（继承自平台基类）
- `com.platform.sp.application.base.ApplicationDelegator.apply`
- `com.platform.sp.common.model.CommonResponse.success`

这些 gap 说明静态适配器没有展开平台框架，不等于入口业务行为不存在。Agent 完全可以根据入口源码把“委托平台执行”解释为 `boundary`；这正是 `business_flow.gap_assessments` 已支持的语义。

### 2.2 当前实现与通用设计的偏差

| 位置（HEAD 624676e） | 当前行为 | 影响 |
| --- | --- | --- |
| `evidence.py::Facts.gap` | 每个 gap 固定写入 `critical: True` | 所有技术 gap 在报告里都呈现为同等严重 |
| `evidence.py::Facts.finish` | `coverage.complete = not gaps` | 静态 gap 被误读成业务覆盖不完整 |
| `cli.py::_prepared_output` | 有任意 critical gap 的入口状态为 `blocked` | 94/94 入口在派发前就显示 blocked |
| `cli.py::_prepared_output` 的 `recovery` | 文案要求“精确补证，否则修复适配器并新建运行” | 把协调者推向语言适配器扩展，违反通用定位 |
| `validation.py::_business_gap_errors` | 每个 `gap_assessments` 只能绑定一个 `finding_id`，且必须覆盖全部 gap | 2855 条 gap 需要 2855 条说明，不可操作 |
| `validation.py::validate_business_flow` | `not facts["outcomes"]` 直接判 `BEHAVIOR_COVERAGE_INCOMPLETE` | 静态适配器没证明 outcome 时，Agent 无法用源码证据补齐 |
| `skills/.../behavior-evidence.md` | “blocked 表示存在 critical gap……修复 adapter” | 把静态 gap 与最终阻塞混为一谈 |
| `skills/.../agent-orchestration.md` | “blocked 入口先核对精确补证或修复 adapter” | 缺少“先派发 Agent 做 gap 对账”的默认路径 |
| `skills/.../SKILL.md` | “Critical unknowns block the affected entry/module” | 未区分技术 gap 与业务未知 |
| 注册覆盖门禁 | `SalablePlanInitialFulfillmentPlanner.java:84` 的 `router.route(...)` 被识别为 unsupported 注册 | 第一阶段覆盖缺口没有通用 Agent 复核通道，只能改适配器或排除文件 |

现有测试 `test_business_flow_analysis.py::test_business_flow_review_validates_and_renders` 已经把每个 gap 都评估为 `boundary` 并期望校验通过，说明 Agent 优先路径在代码层已经存在；问题在于报告、文案和规模化对账方式没有跟上。

## 3. 修复原则

1. **通用 Skill**：不引入项目业务词典、包名前缀、框架白名单、固定类名或预期解锁率。
2. **Agent 探索优先**：Agent 读取固定提交快照，自行判断调用链、分支、存储、外部边界和业务结果；静态适配器只提供索引和疑点。
3. **静态 gap 不是最终阻塞**：`prepare` 阶段的 gap 是“待 Agent 核对的问题”；最终阻塞只能来自 Agent 明确给出的 `unresolved`、`unknowns` 或证据不足。
4. **强制门禁不降级**：固定提交、入口对账、来源哈希、证据绑定、业务文案、图格式、排版校验、宿主回执、两次稳定 verify 全部保留。
5. **不做语言/框架扩展**：不因为目标项目使用平台框架、生成代码或第三方库而增加适配分支；仅允许适配器为已注册的通用事实重建能力标记 `fact_rebuild_required`，外部依赖内部行为通过 `boundary` 表达，不伪装成已证明的内部行为。
6. **严格直改、不做兼容层**：P1 的 schema 变更直接替换旧字段，旧运行按当前契约拒绝并重新 prepare，不转换历史回执。

## 4. 目标模型

### 4.1 职责分层

| 层 | 职责 | 不做什么 |
| --- | --- | --- |
| Skill / references | 规定输出格式、证据格式、强制门禁和 Agent 操作顺序 | 不判断 Java/Spring/Python 等语言语义 |
| devflow runtime | 冻结提交、扫描注册、生成任务包、校验 Agent 结果、渲染文档、执行门禁 | 不替 Agent 解释业务行为 |
| static adapter | 提供注册清单、可达 calls/branches/persistence/outcomes 索引和 gap 位置 | 不宣称未展开的框架行为不存在，不最终裁决阻塞 |
| host Agent | 读取固定快照，核对每个 gap，产出 `business_flow`、矩阵、图、gap 对账和未决项 | 不修改冻结事实、源码、映射或版本锁 |

### 4.2 Gap 分类与状态机

静态 gap 只携带“问题”和“证据位置”，不再携带最终阻塞结论：

| 阶段 | 状态 | 含义 |
| --- | --- | --- |
| prepare | `analysis_required` | 有静态 gap，等待 Agent 逐组核对；这是默认状态 |
| prepare | `reusable` | 同包已有通过校验的结果和原始回执 |
| collect 前 | `unresolved` | Agent 明确无法证明业务结果、状态、副作用或真实对象；阻塞该入口 |
| collect 前 | `evidence_required` | 冻结事实本身需要重建（如调用绑定错误），Agent 提交 `evidence_request` 后新建运行 |
| collect 后 | `accepted` / `blocked` | 由既有 check/verify/accept 生命周期决定 |

建议在 `behavior_report` 中新增以下计数，保留原字段以免破坏现有消费者：

- `analysis_required_entries`
- `assessable_gap_entries`
- `unresolved_entries`（prepare 阶段为 0）
- `gap_groups`

`blocked` 不再用于 prepare 阶段的静态 gap；它只用于 Agent 已提交 `unresolved` 或 `unknowns` 的入口。

### 4.3 Agent 结果协议

`business_flow` 继续是默认表达，新增两项能力：

1. **gap 分组对账**
   - `gap_assessments` 的 `finding_id` 改为 `finding_ids: string[]`。
   - 每个 `finding_ids` 成员必须存在，且全部 gap 在所有 assessment 中恰好覆盖一次。
   - 一个 assessment 的证据位置必须覆盖其所有成员 gap 的 `evidence_refs` 对应源码位置；不能用一个无关文件“概括”整组。
   - `conclusion` 仍为 `resolved | boundary | unresolved`。
   - `unresolved` 仍直接产生 `BEHAVIOR_COVERAGE_INCOMPLETE`。

2. **Agent 来源的 outcome**
   - 移除 `not facts["outcomes"]` 的静态否决。
   - 改为要求 `review.outcome` 和至少一条矩阵行有有效 `evidence_refs`，且来源通过固定提交哈希校验。
   - 如果 Agent 无法从源码证明结果，必须写入 `business_flow.unknowns`，该入口仍阻塞。

3. **外部边界**
   - 不新增语言字段。`conclusion="boundary"` 的 explanation 必须说明：入口自身承诺的结果已由源码证明，外部依赖内部处理不属于本入口保证范围。
   - 证据至少包含仓库内调用点和依赖声明/客户端声明；不要求仓库外源码。
   - `boundary` 不能掩盖入口必须明确的写入、异常、状态变化或响应结果。

### 4.4 必须保留的强制门禁

- 固定 target commit、dirty 状态、source fingerprint、adapter/version 绑定。
- 入口全量对账、单一归属、排除证据、注册覆盖缺口。
- 来源路径、行区间、片段 SHA-256、声明身份；只读固定提交快照。
- 每个 gap 恰好一次评估；`unresolved`、`unknowns`、无证据结论阻塞。
- 业务文案门禁：无技术术语、无套话、无虚构角色、无占位符、无实现类名生命线。
- 图门禁：`sequenceDiagram`、`autonumber`、每个参与方/消息/Note/控制行有 `%% evidence:<id>`、控制嵌套、分支结果、参与方/消息/嵌套层数上限。
- 矩阵门禁：条件、行为、结果、证据引用完整；阅读层拆分时每行恰好归属一个章节。
- Mermaid 实际渲染和 `verify-layout.mjs` 排版报告。
- 原生宿主回执、attempt/child/task 绑定、完成子代理数、串行授权。
- `check` 后连续两次 `verify` 通过才允许 `accept`；模块验收不推进全项目基线。
- 文档、版本锁、映射、冻结事实不可被 Agent 修改。

### 4.5 注册覆盖复核契约

静态扫描无法确认的注册候选必须由 Agent 复核，结果写入总览的 `devflow:registration-assessments` 机器元数据块；不能用项目配置的 `exclude` 静默删除。`check --stage entries` 只负责建立并暴露候选，允许模块级 prepare/accept 先行；完整项目的 `check/verify/accept` 必须在所有候选复核后才通过。每条 assessment 固定绑定如下字段：

```json
{
  "assessment_id": "RA-<sha256 前 24 位>",
  "target_commit": "<40 位提交 SHA>",
  "source_fingerprint": "<sha256>",
  "file": "relative/path.java",
  "line": 84,
  "conclusion": "not_an_entry",
  "reason": "该调用是已确认入口内的内部委托，不是独立注册处理器",
  "evidence_refs": [{
    "evidence_id": "<source-proof-id>",
    "file": "relative/path.java",
    "line": 84,
    "end_line": 84,
    "content_hash": "<sha256>",
    "declaration_id": "<fully-qualified-declaration>"
  }]
}
```

`assessment_id` 为 `RA-` 加 `sha256(target_commit + "\\0" + file + "\\0" + str(line))` 的前 24 位。`evidence_refs` 必须是完整 proof 对象数组（`evidence_id`、`file`、`line`、`end_line`、`content_hash`、`declaration_id`），每个 proof 来自固定提交且哈希与源码片段一致。`not_an_entry` 只关闭同一候选的 coverage gap，并使最终 `coverage_gaps=0`；`entry` 表示真实入口，必须重新 discover、确认模块归属并重新 prepare，不能由 assessment 直接改写入口目录。缺少 assessment、固定提交/指纹不匹配、证据引用越界或理由为空时，全范围 `check/verify/accept` 必须失败；未决时全范围 accept 也必须失败。assessment 本身只说明注册身份，不代替第二阶段业务行为分析。

## 5. 具体修改

### 5.1 Skill 文档

| 文件 | 修改 |
| --- | --- |
| `skills/biz-flow-doc-generator/SKILL.md` | 把“Critical unknowns block”改为“Agent 明确 unresolved 或 unknowns 才阻塞”；明确 prepare 的静态 gap 必须逐组核对，不能直接停手；明确禁止为技术 gap 扩展语言适配器 |
| `references/behavior-evidence.md` | 将 `blocked` 定义改为“Agent 已确认 unresolved”；新增 gap 分组对账、boundary 语义、Agent outcome 证据；删除“缺证就修复 adapter”的默认引导 |
| `references/agent-orchestration.md` | 第 99 行改为：有 gap 的入口先派发 Agent，按 behavior_report 的 gap_groups 逐组给出 resolved/boundary/unresolved；只有需要重建冻结事实时才提交 evidence_request；不要为技术 gap 修改语言适配器 |
| `references/analysis-policy.md` | 保留“影响业务结果、状态、副作用或真实对象名称才阻断”的原则，并补充静态适配器 gap 不等于业务未知；明确 `boundary` 不得掩盖入口义务 |
| `references/requirements-matrix.md` | 第二阶段“源行为证据”改为 Agent 分组对账；增加“静态 gap 可评估”“Agent outcome 证据”和 boundary 门禁 |
| `references/verification.md` | 增加 gap 分组覆盖、boundary 证据、Agent outcome 证据和注册 assessment 的负向用例说明 |
| `agents/openai.yaml` | 同步默认提示词，禁止把静态 gap 直接转成阻塞结论 |

### 5.2 Schema（P1，schema 7）

`src/toolkit/core/schema.py`：

```python
BIZ_FLOW_GAP_ASSESSMENT_SCHEMA = _object({
    "finding_ids": _array(NONEMPTY_STRING, minimum=1),
    "conclusion": {"enum": ["resolved", "boundary", "unresolved"]},
    "explanation": {"type": "string", "minLength": 1, "maxLength": 200},
    "evidence_refs": _array(NONEMPTY_STRING, minimum=1),
})
```

同时：

- `BIZ_FLOW_SCHEMA_VERSION` 从 `"6"` 升到 `"7"`。
- `BIZ_FLOW_ENTRY_FACTS_SCHEMA` 保留 `critical` 仅供 `annotations` 严格模式；新增 `disposition: "agent_assessable" | "fact_rebuild_required"`，`business_flow` 校验不读取 `critical`。
- `BIZ_FLOW_BUSINESS_FLOW_SCHEMA` 的 `gap_assessments` 改用新结构。
- 增加 `gap_groups` 的运行时结构（可放在 task package/diagnostics，不必进入事实 schema）：

```json
{
  "group_id": "GG-...",
  "code": "CALL_CONTRACT_UNSUPPORTED",
  "question": "Unresolved declaration or external contract: ...",
  "finding_ids": ["G-...", "G-..."],
  "source_refs": ["S-..."],
  "suggested_review": "核对调用点、声明签名和入口业务边界；可给出 resolved/boundary/unresolved"
}
```

分组键建议使用稳定的 `(code, target_owner/receiver_type)` 组合；`question` 只用于无法归入同一外部边界的单例。runtime 可同时给出粗分组和单例清单，Agent 可在 `finding_ids` 中自行拆分或合并，只要每个 finding 恰好覆盖一次。分组不写入冻结事实。

### 5.3 Runtime 代码

#### `evidence.py`（P1）

- P0 不修改 `evidence.py`；`critical` 字段保留，但 `cli.py` 不再用它决定 prepare 状态。
- P1 `Facts.gap`：保留 gap 的 `code/question/target_id/evidence_refs/candidates/controls`，新增 `disposition="agent_assessable" | "fact_rebuild_required"`；`critical` 仅供 `annotations` 严格模式。
- P1 `Facts.finish`：`coverage.complete` 继续表示静态完整度；新增 `coverage.assessment_required = bool(gaps)`，并在报告和 Skill 中明确 `complete` 不代表业务验收。
- P1 新增纯函数 `gap_group_key(gap)` 和 `group_gaps(gaps)`，供 prepare 报告使用；不得包含任何语言/框架判断。
- P1 将 `evidence.py:47` 的硬编码 `"schema_version": 6` 改为 `int(BIZ_FLOW_SCHEMA_VERSION)`，避免升版遗漏。

#### `validation.py`

- P0 `validate_business_flow`：
  - 删除 `not facts["outcomes"]` 否决。
  - 增加 Agent outcome 检查：`review.outcome` 必须有有效来源，`matrix` 至少一行有非空 `result` 和 `evidence_refs`；否则 `BEHAVIOR_COVERAGE_INCOMPLETE`。
  - `unknowns` 非空仍阻塞。
- P1 `_business_gap_errors`：
  - 展开 `finding_ids`，校验每个 ID 存在且无重复。
  - 校验所有 gap 恰好覆盖一次；新增 `BUSINESS_GAP_ASSESSMENT_COVERAGE`。
  - 每个分组的 `evidence_refs` 必须覆盖该组所有 gap 的证据位置；沿用 `BUSINESS_GAP_EVIDENCE_UNRELATED`。
  - `unresolved` 仍产生 `BEHAVIOR_COVERAGE_INCOMPLETE`。
- `validate_no_critical_unresolved` 仅保留给 `annotations` 严格模式；`business_flow` 模式不调用它。

#### `cli.py`

- P0 `_prepared_output`：
  - `status`：已有通过校验结果和原始回执时保持 `reusable`；其余有 gap 的入口默认 `analysis_required`；只有已有 `unresolved` 结果时为 `blocked`。
  - `recovery`：改为“派发 Agent，逐条核对 gap 并提交 resolved/boundary/unresolved；boundary 需证明入口业务边界；只有需要重建冻结事实时才提交 evidence_request；不要为技术 gap 修改语言适配器”。P1 再改为按 `gap_groups` 逐组核对。
  - P0 增加 `assessable_entries`、`unresolved_entries` 字段；P1 增加 `gap_groups` 字段。
- `_validate_manifest`：
  - `business_copy` 门禁改为使用新的分组断言。
  - 注册覆盖门禁在 P2 接入 `registration_assessments`；在 P2 之前保持原样并明确报告。
- `collect`：
  - 不需要新增“zero gap”检查；现有 `validate_entry_analysis` 在 `business_flow` 模式下已按 assessment 决定通过/阻塞。
  - P0 不改 manifest 结构；如需审计 outcome 来源，P1 在 manifest schema 增加 `outcome_basis: "agent" | "adapter"`，不能直接追加未声明字段。
- `_validate_business_sources`：保持固定提交哈希校验；允许 `boundary` 评估引用仓库内调用点和依赖声明，不要求仓库外源码。

#### `documents.py`

- `_render_business_entry` 不渲染 gap 明细，保持当前阅读层简洁。
- 可在“验证范围”行增加“外部边界与未决项已核对”的固定措辞，但不能把技术 gap 数量写进业务正文。

#### `discovery.py`（P2，必须）

- 不增加语言规则。
- 新增通用 `registration_assessments` 输入：Agent 对每个 unresolved 注册标记给出 `not_an_entry` 或 `entry`，附仓库内证据；`check --stage entries` 报告候选但允许模块级继续，完整范围的 `check/verify/accept` 仅在所有缺口被覆盖时通过。
- 如果标记被判定为真实入口，必须回到 `discover` 重新生成入口目录，不能在 assessment 中直接新增入口。
- assessment 写入总览 `devflow:registration-assessments` 元数据块，固定包含 assessment_id、target_commit、source_fingerprint、file、line、conclusion、reason、evidence_refs；`not_an_entry` 后最终 `coverage_gaps=0`，未决或缺证不得关闭。
- 不用 `.devflow-biz-flow.json` 的 `exclude` 静默掩盖覆盖缺口。

### 5.4 静态适配器

`java_behavior.py`、`python_behavior.py`、`tree_behavior.py` 本轮不增加任何项目框架或语言语义：

- 不新增 `com.platform.sp`、Spring、XXL-Job、Lombok、MapStruct、QueryDSL、Maven BOM 等分支。
- 现有 gap 保留，作为 Agent 的待核对问题。
- 只有通用 gap 元数据（分组键、disposition）以及已注册的、可证明的通用事实重建标注可以进入语言解析器；不引入项目规则。
- 任何“某框架调用的内部行为”由 Agent 在 assessment 中按 `boundary` 解释，不由适配器猜测。

### 5.5 测试

新增/修改测试位置：`src/test/biz_flow_doc_generator/`。

| 测试 | 断言 |
| --- | --- |
| `test_business_flow_analysis.py` | 分组 `finding_ids` 覆盖全部 gap 时通过；重复、遗漏、未知 ID 失败 |
| 新增 `test_business_flow_grouped_gaps.py` | 372 条同构 gap 可用少量分组通过；每组成员证据位置必须被覆盖 |
| 新增 `test_business_flow_outcome.py` | `facts["outcomes"]` 为空但 Agent 提供源码证据 outcome 时通过；无证据 outcome 失败；`unknowns` 非空失败 |
| 新增 `test_business_flow_boundary.py` | 平台委托类 gap 以 `boundary` 通过；用 boundary 掩盖入口写入/异常/状态时失败 |
| `test_behavior_report`（可在 `test_generic_acceptance.py`） | P0：prepare 报告状态为 `analysis_required`，不是 `blocked`；P1：`gap_groups` 数量与 finding 覆盖一致 |
| 新增 `test_registration_assessment.py`（P2） | `router.route` 类误识别可由源码评估为 `not_an_entry`；未覆盖缺口仍阻断 |
| 既有 `test_behavior_integrity.py` / `test_generic_acceptance.py` | 确保固定快照、来源哈希、Mermaid 渲染、两次 verify、accept 不回归 |
| `test_generic_acceptance.py::test_prepare_diagnostics_bind_blocked_entries_to_sources_and_receiver` | P0 起把期望状态从 `blocked` 改为 `analysis_required`，同时保留来源/receiver 绑定断言 |
| `test_execution_contract.py` | `annotations` 模式的 `critical` 行为保持不变；`business_flow` 模式不读取 `critical` |
| 负向门禁 | 伪造来源、越界路径、无证据 boundary、未覆盖 gap、缺回执仍失败 |

## 6. 版本与迁移

| 项 | P0 | P1 | P2 |
| --- | --- | --- | --- |
| Skill | 5.3.1（过渡） | 6.0.0 | 6.0.x |
| 领域 schema | 6（过渡） | 7 | 7 |
| adapter | 5.3.0（过渡） | 6.0.0 | 6.0.x |
| 宿主协议 | 5.0 | 5.0 | 5.0 |

版本落点：

- `src/toolkit/core/artifacts.py::DOMAIN_SKILL_VERSIONS`
- `src/toolkit/core/schema.py::BIZ_FLOW_SCHEMA_VERSION`
- `src/toolkit/biz_flow_doc_generator/evidence.py::ADAPTER_VERSION`
- `evidence.py` 中 schema_version 必须引用 `BIZ_FLOW_SCHEMA_VERSION`，不得硬编码
- `skills/biz-flow-doc-generator/SKILL.md` 的 `skill_version`
- `scripts/release.py` 生成 npm/pipx 载荷并校验字节一致

迁移规则：

- P0 是可选的过渡修复；若直接交付最终版本，不发布 5.3.1 中间载荷。由于 `artifacts.py::_validate_version_metadata` 要求项目锁的 `skill_version` 精确匹配，目标项目必须按 `version-management.md` 归档旧锁并 init 6.0.0；旧 manifest 可按 schema 6 只读对照，不能继续作为当前项目锁。
- P1 是 schema 7 严格断代：旧运行拒绝，不转换、不补字段；项目锁按既有升级流程归档并 init，adapter 6.0.0 使旧 facts 缓存失效。
- 旧 `finding_id` 不保留兼容；`finding_ids` 是唯一字段。
- 版本变更后必须重新 `discover/prepare`，不能复用旧任务包或旧回执。注册 assessment 也必须绑定新的 target commit/source fingerprint；`entry` assessment 不得绕过 discover。

## 7. 验收标准

### 7.1 工具级

1. 一个包含 4 条平台委托 gap 的入口，Agent 用 1 个分组 `boundary` assessment 即可 `collect` 通过，不需要修改任何语言适配器。
2. 一个包含 372 条 gap 的入口，按同一外部边界或同一 gap 语义分组后，Agent 用少量分组（建议 ≤ 20）即可通过；语义不同的 gap 必须拆分，每个 finding 在 manifest 中仍可追溯。
3. 一个真实业务未知（例如外部系统结果不可观测）写入 `unresolved` 或 `unknowns` 时仍阻塞。
4. 用 `boundary` 掩盖入口必须明确的写入、异常或状态变化时，`business_copy`/`BUSINESS_GAP_EVIDENCE_UNRELATED` 失败。
5. 伪造来源、越界路径、哈希不匹配、缺少 `evidence_refs`、缺少宿主回执仍失败。
6. Java/Python/TS/Go 既有夹具全部回归；`git diff` 不包含新的框架专用解析分支。

### 7.2 真实项目级

用 mno-traffic 重新执行（完整项目验收前必须补齐注册复核；模块级验收可以在候选未决时独立交付）：

```text
discover → check --stage entries → prepare --confirm
→ 原生 Agent 逐入口分析（按 gap_groups 分组）
→ collect → check → verify ×2 → accept
```

验收时必须报告：

- 14 个设计模块 / 95 个业务入口 / 1 个排除入口 / 1 个注册覆盖复核的最终处理。
- 每个入口的 gap 分组数、`resolved` / `boundary` / `unresolved` 数量。
- 实际派发的 child agent、attempt、回执和并行观察。
- 实际 Mermaid 渲染与 `verify-layout` 报告。
- 连续两次 verify 的稳定性和最终 `source.git_commit`。
- 任何仍未解决的业务未知，不得用整体成功率掩盖。

## 8. 实施顺序

| 顺序 | 内容 | 产出 |
| --- | --- | --- |
| 1 | P0 文案和报告语义 | `cli.py::_prepared_output`、Skill references、outcome 否决修复、回归测试 |
| 2 | P1 gap 分组 | schema 7、`validation.py`、`evidence.py`、grouped-gap 测试、版本升级 |
| 3 | P2 注册复核 | `discovery.py`/`check --stage entries` 的通用 registration assessment、测试 |
| 4 | 发布与安装 | `pytest`、`compileall`、`release.py`、隔离 npm/pipx/Skill/doctor |
| 5 | 真实项目复跑 | mno-traffic 全流程及最终报告 |

## 9. 明确不做

- 不为 `com.platform.sp`、Spring、XXL-Job、Lombok、MapStruct、QueryDSL、Maven BOM 或任何具体框架新增适配规则。
- 不新增语言解析器、项目业务词典、包名前缀白名单或预期解锁率。
- 不降低固定提交、来源哈希、业务文案、图格式、排版、宿主回执和两次 verify 门禁。
- 不用 `boundary` 放行真实的业务结果、状态、副作用或存储对象未知。
- 不把 `.devflow-biz-flow.json` 的 `exclude` 当作注册覆盖缺口的默认处理方式。
- 不转换历史 manifest/回执，不为旧 schema 提供兼容层。

## 10. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 分组对账掩盖个别 gap | 每个 finding 必须在 `finding_ids` 中恰好出现一次；manifest 保留逐 finding 记录；组成员证据位置必须被分组证据覆盖 |
| `boundary` 被滥用 | boundary 必须证明入口自身结果；用负向用例验证“掩盖写入/异常/状态”会失败 |
| 移除静态 outcome 否决导致猜测 | `review.outcome` 和矩阵结果必须有固定提交来源和哈希；无法证明时写入 `unknowns` 并阻断 |
| Agent 不按分组执行，仍逐条写 | behavior_report 直接给出 `gap_groups` 和 `suggested_review`；Skill 明确按组对账；测试覆盖大 gap 入口 |
| Windows Git 探测瞬时返回空 listing/head | sequence scanner 固定读取 HEAD 归档，必要时从本地 HEAD/ref/packed-refs 回退；E2E 关键 `ls-files`/`rev-parse`/`status` 只读重试，失败仍阻断，不读取未知源码 |
| Mermaid CLI 在 Windows 高负载下慢启动或渲染超时 | 版本探测 60 秒、渲染 180 秒；`DEVFLOW_MERMAID_TIMEOUT` 可覆盖 biz-flow 校验；成功结果按图与渲染器缓存，并保留超时重试测试 |
| 版本升级导致旧运行不可用 | 按既有严格契约拒绝旧运行并重新 prepare；项目锁显式归档，不静默转换 |
| 注册覆盖复核变成人工放行 | assessment 必须绑定固定提交、来源哈希和理由；只接受 `not_an_entry`/`entry` 两种结论，不接受空理由 |

## 11. 最终实施与验收记录

- 已完成 `python scripts/release.py`，生成 devflow 9.2.1 发布载荷，并覆盖安装 npm、pipx 及规范 Skill；`devflow doctor --json` 通过。
- 历史运行曾在固定提交 `68a173fc1cd29d6ffd7ec1c7553d667165b25544` 上完成 `discover → prepare → Agent 分析 → collect → check → verify → verify → accept`；当前提交另行重新执行完整流程。
- 历史验收运行包含 12 个模块、94 个业务入口和 1 个排除入口；静态 gap 共 2855 条。当前复验运行包含 14 个模块、95 个业务入口和 1 个排除入口，静态 gap 共 2861 条；95 个任务均已生成当前提交绑定的分析结果，注册覆盖复核已写入总览。
- 历史验收的 `check` 的 `input_contract`、`entry_reconciliation`、`business_copy`、`markdown_structure`、`mermaid_render` 五项门禁全部通过；`verify` 连续两次通过（`verification_runs=2`），最终 `accept` 的 12 个模块全部 accepted，`full_scope_accepted=true`，`blocked_modules=[]`。
- 当前复验已完成 `discover → prepare → Agent 分析 → collect → check → verify → verify → accept`：submission 包含 95/95 个 host-attested 成功回执，由 3 个原生子代理完成；另经三批并行复核覆盖全部 95 个入口，模块 `05-车辆流量用量查询` 的 2 个入口补核通过（52 条 source proof 全部通过）。`check` 五项门禁全部通过，两次 `verify` 均通过且第二次 `stable=true`，`accept` 返回 `status=accepted`、`full_scope_accepted=true`、14 个 accepted 模块、`blocked_modules=[]`。权威工件为当前 run，不能用历史 run 替代：manifest `C:\Users\306533\.local\state\devflow\artifacts\biz-flow\17a4faec9df6424f9af598e18b5d6d34.json`，check/verify 报告在同目录对应 `.check.json`、`.verify.json`。
- 当前 submission 的 `results` 对 95 个入口逐项保留 gap assessment；汇总为 139 个 gap 组，其中 `resolved=44`、`boundary=95`、`unresolved=0`，单入口 1–2 组。逐入口的组数和结论以 submission `results[*].analysis.business_flow.gap_assessments` 为权威，不能只用汇总成功率替代。
- 本轮同时验证了 finding ID 碰撞修复、facts-cache 版本键升级为 `2`，以及更高 attempt 的成功回执可以替换较早成功回执；这些修复已纳入运行时回归测试。
- 最终复核又加固了 native 回执审计：每个成功 attempt 都必须匹配当前结果哈希，attempt 连续性按排序后的集合校验，且成功子代理数只按最终成功 attempt 统计；entry scan 的内存缓存同时绑定 dirty 状态和 `.git/info/exclude` 内容。
- 历史目标仓库原有工作区修改保持原样，未纳入 dev-flow 的修改或提交；当前复验 manifest 的 source status 为 `workspace_dirty=true`、`includes_uncommitted_changes=false`，来源提交为 `6ba5e72e77c526bddcddb19a556089fd7641d9bc`。
- 最终全量回归为 `937 passed, 6 skipped, 139 warnings, 51 subtests passed`；`python -m compileall -q src/toolkit src/test` 与 `git diff --check` 均通过。
- 最终发布重新执行 `python scripts/release.py`，并覆盖安装 npm、pipx 及四个规范 Skill；逐文件载荷一致性复核通过，`devflow doctor --json` 返回 `healthy=true`。
- 本轮针对 Windows Git 瞬时空 listing/head 的 sequence scanner HEAD 归档/本地引用回退、E2E 关键 Git 探测有限重试，以及 Mermaid 默认 180 秒超时完成修复；相关针对性回归和完整回归均通过。验收 manifest 中保留的 1 条无效 active observation/rejected submission 属于失败历史，最终有效提交仍为 95/95 成功并 accepted。
