# biz-flow 通用可达交互取证与验收补强方案

状态：通用运行时及规范已修改，已安装至用户目录。关键专项和安装验证通过，全仓默认测试未跑完，真实项目全量重生成尚未执行。适用仓库：`dev-flow`。设计基线：biz-flow Skill 6.9.0、领域 schema 10、宿主协议 5.1、adapter 6.8.0。实施版本：devflow 9.14.0 / Skill 6.10.0 / schema 11 / protocol 5.2 / adapter 6.8.0。

## 需求目标

解决业务时序图漏画真实数据库访问、以及漏画后仍通过验收的问题。要求每个入口从注册触发追到决定业务结果的实际实现，完整表达可达的存储读写、远程调用、消息及后台交接。**数据库不是每张图的必选参与方，实际访问才必须画出；无法证明有无访问时不得声称完整。**

本次方案只调整通用证据协议、Agent 分析流程和验收，不增加或修改任何语言、框架、ORM、构建工具或项目专属适配逻辑。不写死业务仓名称、包名、方法名、表名、关键字白名单或数据库出现比例；不要求目标业务仓改代码配合工具。现有静态适配器仍是事实线索提供方，不是分析工作的上限。具体依赖解析及源码语义由 Agent 根据目标自身的声明、装配和版本证据理解。

### 实际问题和根因

使用 RCP 当前固定提交 `7b7bd8e820620403ead4b4fecb112f0450ce736f` 和已接受运行 `3019bbc8bc5044c591d36267c2dc85f5` 对照：81 个入口中，58 个有数据库生命线，23 个入口的全部阅读图都没有数据库生命线。13 个确认存在遗漏，其中 11 个为嵌入运营商组件的管理入口，1 个为旧卡套餐订单查询（条件性读取运营商授权配置），1 个为日用量文件申请调度（实际保存批任务、身份查询缓存未命中时查用户表）。其余 10 个未发现 RCP 业务层数据库访问；其中两个隐私还原入口的平台前置处理仍有取证边界。该结论不等于远程服务内部无库访问。

已核对主仓锁定的嵌入组件版本为 `1.0.7`，本地发布标签所指完整提交为 `4cd7f6c8ce073ae0defc957ee1c00127c08530fd`，相关实现与当前工作树内容一致。该记录是实测取证线索，不单独证明实际依赖制品与源码一一对应；正式重新验收仍需完成来源绑定。样本的名称、表名和统计只用于验收对照，不进入通用程序、提示词或测试通过条件。

| 缺口 | 当前实现依据 | 后果 |
| --- | --- | --- |
| 静态未识别到读写 | [evidence.py:268–271](../src/toolkit/biz_flow_doc_generator/evidence.py#L268-L271) 根据静态读写事实和 gaps 生成 `coverage.persistence`；申请调度的冻结 facts 中 `persistence_actions=[]`、`persistence=unknown`，却有仓储 `save` 调用证据 | 空数组只表示机器未证明，现有 `business_flow` 可以没有数据库生命线仍通过 |
| 来源只能引用主仓快照 | [cli.py::_validate_business_sources / _validate_business_proofs](../src/toolkit/biz_flow_doc_generator/cli.py#L749-L799) 只允许 `result.files` 中的路径；[BIZ_FLOW_PROOF_SCHEMA](../src/toolkit/core/schema.py#L1646-L1650) 无来源身份 | 即使 Agent 找到同一运行边界内的依赖实现，也不能把其源码作为合法的固定版本证明提交 |
| 委托校验依赖静态提示 | [delegation.py::delegation_errors](../src/toolkit/biz_flow_doc_generator/delegation.py#L300-L327) 无 `expected` 且无声明的 `delegation` 时跳过；[validation.py::_business_gap_errors](../src/toolkit/biz_flow_doc_generator/validation.py#L398-L411) 的隐藏副作用检查仅对已冻结事实生效 | 只引用委托调用或响应、标记 `boundary` 或 `resolved`，可能未查到同进程实现仍被接受 |
| 阅读层仅对账静态交互 | [validation.py::_business_lifeline_completeness](../src/toolkit/biz_flow_doc_generator/validation.py#L277-L299) 和 [_reader_interaction_errors](../src/toolkit/biz_flow_doc_generator/validation.py#L531-L584) 仅从冻结的 persistence/effects 取必画交互；[validate_business_flow](../src/toolkit/biz_flow_doc_generator/validation.py#L727-L790) 没有 Agent 独立交互清单的强制对账 | 已在摘要或矩阵写出的「保存任务」可以在实际图中退化成服务自调用；有一个数据库生命线也不能证明所有表的读写齐全 |
| 验收早退 | [workspace.py::read_accepted](../src/toolkit/biz_flow_doc_generator/workspace.py#L301-L380) / [cli.py::_published](../src/toolkit/biz_flow_doc_generator/cli.py#L146-L152) 核对历史工件一致性，已通过的旧候选可直接返回 `up_to_date` | 删除 Markdown 或重跑当前版本不解决证据缺口，反而可能破坏已接受的摘要与归属 |

继承既有 [通用 Agent 优先方案](biz-flow-agent-first-remediation.md) 和 [分析深度改进方案](biz-flow-evidence-depth-plan.md)：现有文字规范已基本覆盖所需原则，本次将其变为可核对、不可缺省的结构化约束，不重复设计一套流程。源码哈希不能证明业务语义正确，门禁通过也不等于程序行为已被数学证明；必须保留实际语义复核责任。

## 涉及改动的服务

开发改动仅在 `dev-flow`，不直接修改业务服务、数据库、已有 QA 正式文档或版本锁；后续重新生成时只由现有验收发布事务更新其正式资产。

| 模块 | 改动点 | 复用能力 |
| --- | --- | --- |
| 规范 Skill、默认提示词和 references | 每入口必做可达交互核对，补充多来源取证及未知即阻断的工作顺序；协调者独立复核、真实阅读图对账 | 原有两阶段、原生子代理、gap 分组、委托及阅读层规范 |
| `toolkit.biz_flow_doc_generator` 通用运行时 | 冻结主仓及有证明的依赖源码范围；校验多来源证明、完整交互清单、实际阅读图覆盖和复核记录 | `source_view`、`snapshot_sources`、`validate_package`、`validate_entry_analysis`、`_validate_business_sources`、`_reader_interaction_errors` |
| `toolkit.core` 的 biz-flow 契约 | 新增必要的来源身份、交互覆盖和复核证据结构，升级领域版本；不改变其他领域 | 既有 schema、摘要、脱敏、工件和锁 |
| 测试与发布 | 补充负例、跨语言既有夹具回归、发布一致性及真项目验收 | 现有 `pytest`、Mermaid 门禁、`scripts/release.py` 和隔离安装流程 |

## 验收要点

| 编号 | 场景 | 预期结果 |
| --- | --- | --- |
| V1 | 冻结读写清单为空，但固定源码存在实际存储访问 | 运行时不直接判无库；Agent 补充真实对象及动作，图覆盖后才通过。缺读写结论、只画服务自调用或仅写矩阵必须拒绝 |
| V2 | 入口通过同进程装配组件执行数据库读写，主仓不含实现 | 允许绑定对应固定版本的依赖证明，访问仍从宿主服务发往真实数据库；不得把组件画成独立微服务或利用 `boundary` 跳过实现 |
| V3 | 依赖版本不明、源码不可取得、匹配多个实现或真实对象不明 | 相关入口有明确 `unresolved`/`unknowns` 及阻塞位置；无需先改任何语言适配器，不得推进全范围基线 |
| V4 | 缓存命中不读库、未命中时读取授权/业务数据 | 保留条件分支和真实对象，处理缓存与数据库的真实边界；读库既不能省略，也不能写成无条件执行 |
| V5 | 只调用独立远程服务、只处理内存对象或直接生成响应 | 以固定源码证明实际边界或无本地存储；不虚构本地数据库，不要求数据库生命线。远端内部行为未证明时仅陈述已观察到的契约 |
| V6 | 已有数据库生命线但缺少第二张表、另一条件分支或后台读写 | 逐项拒绝；不能用一条通用数据库箭头、另一支路的证据或父图的自调用代替 |
| V7 | 交互由阅读子流程承担 | 允许父图不画该具体访问；必须在负责该行为的实际子图中存在来源、对象、动作、条件及正确参与方；只画在未渲染的完整分析图则拒绝 |
| V8 | 来自主仓或依赖的证据路径重名、片段不匹配、依赖范围或版本漂移 | 按来源身份区分；伪造、绝对路径越界、别名、未授权目录或摘要变化均拒绝；历史记录不改写 |
| V9 | Agent 用空清单、无效果说明、`resolved` 或 `boundary` 隐藏未知分支，或者复核记录缺失 | 不通过入口验收；诊断给出入口及对应调用、来源或交互 ID，不把失败归因于特定语言解析器 |
| V10 | 已验收旧版本、同提交修订或仅依赖来源绑定发生变化 | 保留旧文档和回执；不得返回当前契约 `up_to_date` 或复用旧任务；新候选独立准备，验收失败不覆盖正式资产 |
| V11 | 从 `inspect --validate-result` 到 `collect/check/verify/accept` 同一内容 | 相同证据规则得到一致结论；同一候选两次稳定 verify 后才 accept，整锁发布和下游消费保持原子及绑定一致 |
| V12 | 未知静态 gap、纯内部调用和已知无库流程 | 仍能派发 Agent 并通过真实证据关闭技术问题；不把 gap 数、调用层数、语言类型或出现数据库生命线的比例作为通过标准 |

## 业务执行顺序

### 1. 固定并绑定可取证的源实现

```text
discover / check entries → 按现有规则确认模块归属
  ↓
review-changes → prepare：冻结主仓 target 与已明确的依赖源码绑定
  ├─ 主仓自身实现可读 → 直接分析
  ├─ 同运行边界的固定版本依赖源码可证明 → 纳入只读来源集合
  └─ 依赖目标/版本/实现无法证明 → 记录实际缺证，派发入口分析
                                    └─ 停止相关入口验收；补证后重新 prepare
  ↓
任务包绑定来源集合摘要 → native Agent 独立分析
```

通用来源协议不自动扫描用户机器、不调用包管理器、不下载源码、不按语言选择解析器。优先复用 `source_view` 与 `snapshot_sources`，只新增一个显式输入能力：建议 `prepare --dependency-sources <本次来源绑定 JSON>`，可由协调者在共享 state 中准备。它仅描述**事实来源**，不是业务字典或项目持久配置，也不是第二个版本锁。

来源绑定的最小形状（字段名可在实施时沿用现有命名，以下为建议，不是现行 CLI/schema）：

| 字段 | 约束 |
| --- | --- |
| `source_id` | 运行内唯一稳定身份；`project` 保留给主仓，依赖身份包含实际引用的不可变版本，不使用裸名称碰撞 |
| `identity` / `revision` | 源组件的真实身份与不可变版本（完整提交 SHA 或源制品 SHA-256）；版本声明、分支名或可移动标签不能单独作为固定来源 |
| `locator` | 经协调者确认的本地 Git 仓库加完整提交，或明确提供的不可变源码归档加内容摘要；仅从该定位读取，不读取依赖工作树或随意目录 |
| `binding_refs` | 固定主仓的依赖选择、装配或引用证据，以及必要的可信发布记录与源码对应证明；能验证依赖身份、实际版本和当前运行边界；必要时记录多级依赖的逐级绑定 |
| `release_proofs` | 仅 Git 来源：上游未明确绑定完整 revision 时必需，固定依赖提交内的发布元数据证明身份和版本，配合 `release_ref` 精确解析到 revision；协调者仍需独立证明实际发行来源，不把标签/内容一致性当成来源真实性 |
| `files` | 运行时对来源实际读取的文件清单和每份字节计算 SHA-256，不采用提交者自行声称的哈希；冻结来源清单摘要 `sources_hash` |

只支持可验证的本地 Git 归档和明确的文本源码归档这两种通用输入；无需制品下载器、反编译器或自动依赖发现器。声明版本、相似目录、当前分支内容一致、归档 SHA 自洽均不能独立证明它是实际生效依赖：必须能将固定主仓引用与固定来源版本对应，若缺少可靠的发布对应证据即保留未决。归档入口拒绝越界、链接/重解析点、重名和不安全路径，限制文件范围和解包大小，不执行归档内容。主仓、依赖仓及制品只读，子代理不得扩展来源集合；发现新依赖时由协调者复核并重新 prepare，不把旧包回执移入新包。

为了不影响现有静态事实或适配器，主仓 `entry_facts.sources` 保持当前语义；为分析层 `business_flow.sources` 增加来源身份，保留现有 `evidence_id/file/line/end_line/content_hash/declaration_id`。冻结事实的来源隐含 `project`，新分析证明显式填写来源 ID。所有 proof 的位置匹配及去重改用 `(source_id, file, line, end_line, declaration_id)`；不能让依赖文件中的同名路径或行号关闭主仓的 gap。声明、调用绑定和资源映射的片段均按原有规范计算哈希；跨来源调用关系由 Agent 与协调者依据真实声明核对，不能用合法哈希替代符号语义。

在现有 `cli.py::_freeze_run`、`host.py::validate_package` 及 `_validate_business_sources/_validate_business_proofs` 接入同一来源集合。快照、来源清单与摘要位于现有运行 state，进入每个 task、package、manifest、result 绑定及验证摘要；不改变主仓 registration/source_fingerprint 的语义。检查/重试读取同一冻结输入，不重新选择版本。accept 前重读固定来源、重验文件和绑定；accept 后清理提取的工作快照，保留必要的权威来源定位及摘要，后续可以从不可变原始材料重建。材料失去或校验失败时报告不可复核，不宣称当前验收有效；旧历史仍可只读查阅。

### 2. Agent 独立查明实际交互，而非只解释静态 gap

```text
逐入口读取冻结 facts、gaps、来源集合
  ↓
从真实触发沿调用、回调、装配、参数绑定追到实际执行点
  ├─ 同运行边界的委托 → 继续追踪实现，包含有证明的嵌入依赖
  ├─ 真正独立外部边界 → 证明调用契约及调用方的可观察结果
  ├─ 持久化或中间件 → 证明真实对象、操作、条件、结果与执行阶段
  ├─ 纯内存 / 不执行的分支 → 给出源码支持的无交互或不可达结论
  └─ 影响结果但目标、对象、行为或出口不可证明 → 保留未决
  ↓
对账所有必查调用和新发现的下游实现 → 绘制完整分析图及实际阅读图
```

在既有 `analysis.business_flow` 增加两组必填数据（结构化数据只存在运行分析中，不渲染给读者）：

| 字段 | 最小信息 | 用途 |
| --- | --- | --- |
| `interaction_coverage` | 每行稳定 ID、冻结 call/相关 finding ID 或来源锚点、调用上下文/父级 ID、阶段/条件（复用冻结 ID，新增条件使用源码 proof）、处理结论、具体绑定及目标 proof、终止依据或下游覆盖 ID；持久化/外部交互引用下行 `interaction_id` | 独立检查从入口到行为终点。结论区分同进程委托、真实外部交接、实际交互、已证明无相关交互、未决。等价调用可分组，但保留每个冻结绑定和实际执行路径，不复制整份静态事实 |
| `interactions` | 每项稳定 `interaction_id`、类型/动作、真实对象身份与中文名称、所在真实边界、阶段、条件、调用点/实际执行/真实对象映射的 proof 引用、结果保证（尝试/响应/后台结果等）、关联 `fact_id`（若静态已证明） | 表达 Agent 发现的全部显著交互，既含静态已知动作，也含独立查证的新增动作；每个对象和动作可追溯 |

需检查的冻结集合：当前入口全部 `calls`、与交互相关的 branches、`persistence_actions`、effects 以及结果相关委托。每个入口还有一个绑定注册、实际入口实现及结果的根覆盖节点，即使静态 calls 为空，也不能提交空覆盖来声明无库。覆盖行以 call 的 `fact_id` 和上下文对账；同一冻结调用只归入一个覆盖行，其多条互斥路径在该行下分别明确，不同真实对象不能仅因来自同一方法就合并。允许等价纯内部调用复用结论，但必须具体引用目标或可验证契约与真实条件，不要求为每个无副作用取值单独画箭头。对静态未展开的调用，必须继续记录实际下游证明；图外的调用核对保持在分析层，只有必要业务交互进入图。Agent 自己发现的交互，即使不对应任何静态 fact，也必须提交独立 ID 和证据；冻结事实只读不改、不把 Agent 的新结果伪装成更改后的静态事实。

无库结论不再从 `persistence_actions=[]`、`coverage.persistence=unknown`、没有 database 生命线或没有 gap 推导。运行时根据覆盖记录汇总 `has_persistence / no_persistence_in_reviewed_scope / unresolved`，无库结论要求路径均闭合且无持久化交互；有持久化但仍有关键未知同样是 `unresolved`。已有 `gap_assessments` 保留，每项与覆盖记录一致：不能由独立的 `boundary` 或 `resolved` 文本豁免后续行为。来源外的技术契约只在已证明其不影响相关交互、结果和真实对象时可按现有规则结束，不能把“本仓找不到代码”直接判为外部服务或无持久化。将此要求写入规范 [behavior-evidence.md](../skills/biz-flow-doc-generator/references/behavior-evidence.md)、[analysis-policy.md](../skills/biz-flow-doc-generator/references/analysis-policy.md) 及 [SKILL.md](../skills/biz-flow-doc-generator/SKILL.md)，并同步默认提示词。

### 3. 协调者独立复核与统一验收

```text
入口 Agent 返回分析、交互覆盖与原生执行回执
  ↓
协调者独立查阅同一固定来源，下钻实际交互位置，再与 Agent 结果比对
  ├─ 新发现遗漏 / 证据或边界不成立 → 拒绝该入口，保留诊断，重新派发
  └─ 确认全部可证明交互及无交互结论 → 提交逐入口复核记录
  ↓
inspect --validate-result → collect 共享校验
  ├─ 某实际交互未画 / 图证据、对象、动作、条件或边界不符 → 阻断
  └─ 证据与真实阅读图均覆盖 → check → verify → verify → accept
```

协调者复用现有独立源码复核职责，增加一条与 `run_id/task_hash/result_hash/sources_hash` 绑定的逐入口 `interaction_review` 正式记录：实际核对的路径及 proof ID、核对的交互 ID 集合、无库/有库结论、已发现差异及处理状态、真实复核工具引用。复核记录放在 submission 顶层，以 `entry_id` 为键，纳入 submission 摘要、运行清单与验证摘要；这样不改变分析 Agent 已返回的结果哈希。复核记录由协调者维护，不由同一入口 Agent 自行勾选。每入口都需要对实际交互完整性做独立检查，不仅抽检已有数据库图；可在现有宿主槽位内使用独立只读 Agent 辅助有疑点的入口，不另建执行体系。存在遗漏时先重派原分析任务并保存实际 attempt，不能由协调者批量补写源码结论而沿用旧回执。任何无实际核对的记录、哈希不一致、缺失覆盖、未处理差异都不得接受。工具只校验记录绑定和证据一致性，复核是否真的发生仍由协调者按实际宿主记录负责，不声称 JSON 可以自动证明模型执行或完整源码语义。

通用门禁实现复用 [validation.py::validate_entry_analysis](../src/toolkit/biz_flow_doc_generator/validation.py#L797-L832)、[delegation.py::delegation_errors](../src/toolkit/biz_flow_doc_generator/delegation.py#L300) 的结果校验部分（不修改其中已有的语言语义代码）和 [validation.py::_reader_interaction_errors](../src/toolkit/biz_flow_doc_generator/validation.py#L531-L602)：

1. 静态已证明交互必须在 `interactions` 中一一有对应记录，绑定实际 fact/位置/对象/动作/阶段/条件；同时接受 Agent 新增交互，但必须附可验证的固定来源及可达路径。禁止替换、降级或遗漏静态事实。
2. 复用当前阅读图解析和生命线判定，以同一份对账后的交互清单作为必画集合。每个交互都必须在**实际渲染的阅读图**里有通往正确边界的消息，保留对象、业务说明、读写动作、所在条件及阶段，并以证据/交互 ID 绑定该消息（可在现有 `%% evidence:` 旁增加机器注释）。本地数据库的表、远端服务、消息目标等继续遵守现行规范。对象名称由多段常量或配置拼接时允许提交组合映射的证明，而非要求任何单片段字面值恰好包含完整名称；语义仍独立复核。复用相同调用的多次操作不能借一条错误分支的箭头冲抵。
3. 每条新补充交互的实际控制条件、调用先后及响应/后台状态与阅读图对齐；允许父图由子流程承接，但不得只出现于完整分析图、文字摘要、矩阵、空数据库生命线或服务自调用中。反向检查图中的声明性交互也有清单与来源，防止为过门禁虚构存储对象。
4. 每个冻结调用定位必须有唯一覆盖声明；每个内部委托必须能追到已有覆盖节点或可核实的终点。拒绝重复/遗漏的冻结 ID、无实际绑定的下游、悬空引用、跨来源混淆以及不能证明结束的循环/递归闭合。检查图、证据和清单是同一 `entry_id` 与当前任务。只引用接口或调用点而无真实读写实现不算已完成持久化分析。
5. `annotations` 模式不得绕过新门禁：生成模式如仍保留该表达，则同样提交并校验交互覆盖、清单、实际渲染图和协调复核；若无法满足，返回需使用 `business_flow` 的明确诊断，不接受旧式注释作为替代验收证据。

沿用现有门禁集合（QA 生成范围六项）；来源绑定错误归入 `input_contract`，入口对账保持不变，交互覆盖、图义和复核错误归入 `business_copy`。例如 `INTERACTION_COVERAGE_MISSING`、`INTERACTION_UNRESOLVED`、`DEPENDENCY_SOURCE_UNBOUND`、`BUSINESS_READER_INTERACTION_MISSING`、`INTERACTION_REVIEW_MISSING`，均定位入口和对应证明/对象 ID，且经脱敏。共同校验用于 `inspect --validate-result`、collect、check、两次 verify、accept 和同包恢复，不受 `reading_policy`、QA/独立仓运行模式或已收集状态影响。缺复核的有效分析可保留同包原始结果及回执，状态为待复核，不能当成已完成的 `reusable`；实际未决、拒绝或分析内容变更按原失败重试规则处理。无需新增渲染器、门禁名称、命令或配置系统；生成后保持现有 Markdown 结构、激活分支和几何校验。

### 4. 发布与同提交修订

```text
锁定并归档旧版本锁、正式 Markdown、权威清单及报告
  ↓
升级工具与 Skill → discover / check entries → 确认未变分类
  ↓
prepare 当前目标及来源绑定 → 新分析、新回执与复核
  ├─ 任一入口不完整 → 保留候选诊断，旧正式文档与基线不动
  └─ 全范围校验通过 → 两次稳定 verify → accept 发布
  ↓
后续 up_to_date 复核当前契约、同一来源绑定及验收摘要
```

建议升版：Skill `6.9.0 → 6.10.0`、领域 schema `10 → 11`、宿主协议 `5.1 → 5.2`；**adapter 版本保持 `6.8.0`，静态适配器实现及事实提取逻辑不动。** 按仓库现行版本规则处理域 schema 变化导致的缓存失效，具体工具发行版以实施时统一版本为准。共用 schema、任务包、结果、回执和 manifest 必须携带新契约；旧运行拒绝当前契约验收，不补写、不转换、不以删除文件强制重建。用于其他领域的共享协议或证据字段不扩散变更，只调整 biz-flow 专属结构和检查。

来源集合与交互、复核摘要须进入 [layout.py::verification_digest](../src/toolkit/biz_flow_doc_generator/layout.py#L100)、[workspace.py::publish/read_accepted](../src/toolkit/biz_flow_doc_generator/workspace.py#L301) 及服务验收记录的必要绑定（仍只用原版本锁）。依赖版本或可验证来源不同，即使主仓 SHA 不变也不能只凭旧记录返回当前 `up_to_date`；已明确的依赖固定内容可从原始版本重验，工作区 dirty 和依赖仓普通分支前进不影响已冻结提交。对无新增需求的同源读操作复用现有验收记录，不额外派发 Agent。若需主动修订或依赖绑定变化，沿用 `discover --refresh` 的候选准备、唯一写入、原子发布及清理恢复路径；新增来源参数的绑定必须在 prepare 早退前检查，不能悄悄忽略。`review-changes` 仍以主仓文件为轴；同时报告来源绑定的变化并保守标记关联入口待核对，`comparison.reuse` 保持 `none`。已验收历史材料仍按原版本可查，旧契约不得作为当前完整验收供下游复用。

## 实施清单与验证

| 顺序 | 代码/文档位置 | 最小交付 |
| --- | --- | --- |
| 1 | [test_reading_depth.py](../src/test/biz_flow_doc_generator/test_reading_depth.py)、[test_delegation_evidence.py](../src/test/biz_flow_doc_generator/test_delegation_evidence.py)、[test_business_sources.py](../src/test/biz_flow_doc_generator/test_business_sources.py) | 先复现三类通用反例：空静态持久化但实际读写、依赖同进程执行、条件交互被省略，确认当前契约不能接受正确的跨来源证明或会放行漏画 |
| 2 | [core/schema.py](../src/toolkit/core/schema.py)、[biz-flow/host.py](../src/toolkit/biz_flow_doc_generator/host.py)、[biz-flow/git.py](../src/toolkit/biz_flow_doc_generator/git.py)、[biz-flow/cli.py](../src/toolkit/biz_flow_doc_generator/cli.py) | 通用来源绑定、冻结、来源身份区分和摘要；使用现有状态及归档能力。不得由子代理写入任何额外路径 |
| 3 | [validation.py](../src/toolkit/biz_flow_doc_generator/validation.py)、[delegation.py](../src/toolkit/biz_flow_doc_generator/delegation.py) 的通用校验部分、[cli.py](../src/toolkit/biz_flow_doc_generator/cli.py) | 新的清单和交互覆盖反查、阅读图对账、逐入口复核门禁；不修改已有语言适配器或语言分支 |
| 4 | [workspace.py](../src/toolkit/biz_flow_doc_generator/workspace.py)、[layout.py](../src/toolkit/biz_flow_doc_generator/layout.py)、[core/artifacts.py](../src/toolkit/core/artifacts.py) | 新版来源、核对摘要、早退、恢复、接受记录与版本一致性；保持下游固定提交和全范围验收契约 |
| 5 | [Skill](../skills/biz-flow-doc-generator/SKILL.md)、[默认提示词](../skills/biz-flow-doc-generator/agents/openai.yaml)、[行为证据](../skills/biz-flow-doc-generator/references/behavior-evidence.md)、[代理编排](../skills/biz-flow-doc-generator/references/agent-orchestration.md)、[阅读层](../skills/biz-flow-doc-generator/references/presentation.md)、[验收矩阵](../skills/biz-flow-doc-generator/references/requirements-matrix.md)、[验证](../skills/biz-flow-doc-generator/references/verification.md)、[版本管理](../skills/biz-flow-doc-generator/references/version-management.md) | 精简入口说明，同步字段、来源安全、验收和恢复规则；更新已有通用示例与现有测试夹具，不增加项目定制词条 |
| 6 | [scripts/release.py](../scripts/release.py) 及发布载荷 | 升版并同步规范 Skill、实际安装载荷、版本及 schema；执行完整测试，不安装或发布有缺陷的版本 |

自动化测试除 V1–V12 外应验证：源材料哈希修改、别名/归档越界、来源同名文件、伪造版本证明、缺失及重复调用对账、从一个互斥分支借用另一个分支的交互、真实子图缺箭头、旧结果哈希与复核不匹配、缺回执、恢复后结果校验一致和下游读取旧契约失败。用不同业务命名及现有多语言通用夹具复用**同一份**验收逻辑；不通过语言类型识别新行为。对冻结 `persistence_actions=[]` 的通用负例，可直接使用现有 facts fixture 与真实源码 proof 形成该受控条件，不为制造测试特例修改生产解析器。正例必须含真正无本地库访问的入口，确保不强加数据库生命线。单纯通过测试形状不证明真实业务链完整。

验证命令按仓库规则：先运行相关 biz-flow 测试，再 `python -m pytest -q`、`python -m compileall -q src/toolkit src/test`、`git diff --check`，以及 `python -m pytest -q -m "mermaid and integration"` 的真实渲染组；实施发布阶段运行 `python scripts/release.py` 和隔离安装验证，核对 npm → pipx → 规范 Skill → `devflow doctor`。不提交构建产物，不 push。

真项目验收：先以当前 RCP 已知 13 个漏画入口中的独立代表性场景（嵌入管理读写、条件读库、本仓保存任务）验证，再抽查已证明不访问本地库的对应入口。确认没有项目或语言条件进入运行时代码后，按原目标全范围重新分析 81 个已归属入口，含之前已有数据库生命线的 58 个，防止遗漏其他读写；同时按原注册覆盖规则重新核对，若发现现有发现器无法覆盖的实际注册入口，单列覆盖缺口并阻断全范围验收，不将本次统计当成固定入口上限。注册适配器扩展不属于本方案。最终新运行必须覆盖全部所需入口、同次真实回执、逐入口独立复核、精确存储对象与动作、全量 Mermaid 排版、check 与两次稳定 verify；不能以局部样张成功替代。对不能取得真实依赖证据的入口明确报告阻塞而不是追求固定的数据库出现率。

**实施边界与风险**：通用机器门禁可以强制对账、来源绑定和提出的交互实际进入图，但不可能靠哈希和结构验证自动发现所有未被任何 Agent 提出的动态行为。独立源码复核与反例实测是必要的语义保障；仍无法证明时必须留下真实缺口。现有语言适配器与业务仓保持不变；新增机制不承诺识别任意依赖、执行任意构建脚本或自动解决全部动态绑定问题。

### 已执行验证与安装记录

- 通用交互、证据、委托及阅读深度门禁回归：47 项通过；Skill、CLI 和发布契约：49 项通过、23 个子测试通过。新增交互专项包含已冻结和 Agent 补充的真实交互、源身份、条件臂、实际阅读子图、发起方、可证顺序及无库入口，不依赖语言分支。
- 实际 RCP 固定提交的依赖绑定只读烟测：使用主仓第 14–31 行的固定依赖声明、依赖发布提交相应模块发布元数据的片段哈希和精确标签，冻结并重验 554 个依赖源码文件，确认实际管理实现及表名常量可读取。仅使用临时状态并清理，未修改任何业务库、业务文档或验收基线。此烟测证明通用来源通道可用，不代表实际 RCP 的 81 条流程已经重新分析或验收。
- 新版运行时 9 项端到端回归通过（其中固定依赖源码示例在发布元数据绑定加强后另行复测通过），独立复核驳回重试、生成与补证重建、下游验收读取等 5 项回归通过。QA 同仓多服务完整发布、拒绝五门禁伪降级并恢复六门禁的测试通过。示例 2 项通过，真实 Mermaid 渲染和几何验证 5 项全部通过，`compileall`、`git diff --check` 通过。全仓默认 `python -m pytest -q` 已启动，运行超过 80 分钟后停止，未取得全仓最终结论，不计为通过。
- `scripts/release.py` 已构建 9.14.0 发行包。隔离及实际用户版 npm → pipx → Skill 安装均验证成功，`doctor healthy=true`，已安装 Skill 的 18 份文件与规范树逐字节一致，关键运行时源码、schema 11 与协议 5.2 已回读。原用户版 Skill 及 9.13.0 wheel 保留于本机共享状态的 `backups/biz-flow-6.9.0-20261220-before-6.10.0/`；没有覆盖其他用户 Skill。未提交、未推送。

## 三方组件改动清单

无三方组件改动。
