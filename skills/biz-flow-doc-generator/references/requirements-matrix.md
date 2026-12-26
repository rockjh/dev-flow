# Biz-flow 两阶段验收矩阵

第一阶段入口目录和第二阶段业务分析分别验收。证据必须来自本次源码；CLI schema、Markdown 与外部 manifest 一致才能宣布完成。

| 阶段 / 需求 | 必需门禁 | 权威证据 |
| --- | --- | --- |
| 1 全量注册扫描 | 扫描源码/配置及适用 HTTP、消息、任务、事件、导入、CLI、平台注册；报告不支持/动态注册范围 | 扫描范围、适配器及注册位置 |
| 1 真正业务入口 | 有注册及业务用途证据；辅助方法/线程池不独立计数；同触发链去重，独立恢复/消费保留 | 候选触发和身份、排除依据 |
| 1 全量对账 | 全候选归属/排除/待识别相加一致；业务入口总览=最终模块入口章节，无遗漏且单一归属 | ID 集合及数量对账 |
| 1 注册覆盖复核 | 每个 `coverage_gap` 都有 coordinator/Agent 的 `registration_assessment`；`evidence_refs` 是固定提交 proof 对象（`evidence_id/file/line/end_line/content_hash/declaration_id`）；`not_an_entry` 仅关闭同一候选，`entry` 必须重新 discover | `devflow:registration-assessments` 元数据、assessment ID、source fingerprint、源码哈希 |
| 1 业务化归组 | 一级业务域单一 Markdown，域内全部场景/渠道/触发按入口章节，不按动作拆文件；跨域入口归属主结果域；文件名用自然业务对象加核心职责、关系或生命周期，长域概括功能族，不固定后缀或堆动词；业务描述参考 Swagger 和源码说明归纳能力，独立于文件名，合并同类接口并允许标点分段，完整入口另表保留 | 源业务词汇、项目文档命名风格、模块映射、总览清单 |
| 1 持久化与展示 | 总览保留完整清单，模块骨架仅有标题；对话直接展示完整三列概览和类别排除/疑点，不只给链接 | 总览、模块骨架、CLI 输出 |
| 1 独立完成 | `check --stage entries` 独立通过；不展开深调用链/分支/存储、不需要代理；疑点仅入口触发/身份/用途/归属 | discovery 内容、入口目录 check 报告 |
| 1 确认 | 分类只确认一次，已有授权有效；确认绑定 source/mapping fingerprint，调整不影响其他归属 | 确认标记、映射 fingerprint |
| 2 有界真实委派 | 每确认入口一个只读结果；按宿主槽位分批，native 顺序执行有效；模块唯一写入者验证合并后提交 | 冻结任务、实际 child/attempt、工具引用、观察来源及实际回收状态；host-attested 一致性报告 |
| 2 源行为证据 | 仅入口可达链；所有结果相关分支、读写、外部副作用、异步、结果、活动错误完整；静态 gap 必须由 Agent 按 `gap_groups` 逐组给出 `resolved`、`boundary` 或 `unresolved`；缺口通过类型化补证和新运行处理 | 冻结 entry_facts、源码证明、独立 analysis/annotations、验证的 gap assessments/evidence_requests |
| 2 依赖来源绑定 | 显式固定本地 Git commit 或不可变文本源码归档；证明实际选择版本、装配及真实源码对应；主仓/依赖路径按来源区分；不扫描工作树或自动解依赖，不猜对象和 IO | `prepare --dependency-sources` 输入、冻结来源及文件摘要、`sources_hash`、`business_flow.sources[].source_id` 和完整 proof |
| 2 可达交互对账 | 根和每个冻结调用上下文各自有覆盖，相关分支/副作用以及新发现下游均追至实际实现或可证终点；关键未知阻断，同进程委托不可冒充外部服务；无库结论要求路径闭合且无相关持久化交互 | `interaction_coverage`、静态及新增 `interactions`、来源/路径/对象/动作/条件/阶段与结果证据；仅 annotations 不通过 |
| 2 独立交互复核 | 协调者逐入口独立核对真实可达路径、遗漏及无访问结论，复核绑定本任务和原始结果/来源；缺复核、未处理差异或错绑定不验收。绑定有效且明确驳回的结果必须重新分析并提交更高成功 attempt（串行重新 prepare），不能改状态掩盖遗漏；仅缺复核可补交 | submission 顶层逐入口 `interaction_review`、run/task/result/source 摘要、核对的覆盖/交互/证据 ID、实际工具引用及 `rejected_submissions` 历史 |
| 2 静态 gap 可评估 | `analysis_required` 只表示等待 Agent 核对；技术/外部委托 gap 不得直接变为 `blocked`，`blocked` 只能来自 Agent 的 `unresolved`、`unknowns` 或无效证据 | prepare diagnostics 的 status、gap_groups、Agent submission |
| 2 委托结果证据 | 沿实际绑定追到仓内处理器或证明外部契约，核对调用方可观察结果。无法区分会改变结果的候选时阻断该入口。 | `gap_assessments[].delegation` 的绑定、目标和结果引用，固定提交与入口/finding 诊断 |
| 2 Agent outcome 证据 | `review.outcome` 和存在业务行时至少一条业务矩阵结果必须引用固定提交上的有效 `evidence_refs`。适配器缺少 outcome 事实时从源码取证，无法证明结果则记录 `unknowns`。 | review/matrix 来源证明、source fingerprint、BEHAVIOR_COVERAGE_INCOMPLETE |
| 2 阅读图复核 | 实际渲染的单图、总览或子图落实其负责的业务条件、动作、结果和交互清单每项真实交互；实际阅读消息和交互清单双向对账，不以矩阵/完整分析图或空生命线替代；条件/阶段/边界/对象/动作一致。内部委托或薄封装不能遮蔽实际依赖；缺数据库生命线须是已分析实际行为无此交互，而不是冻结事实未提供，并有源码证明的闭合覆盖支持该结论。 | 同图控制、`%% interaction:<id>` 和 `%% evidence:<id>` 绑定真实对象消息，源码复核与矩阵证据 |
| 2 问题范围 | 排除候选与无关源码不计行为未决；关键未决阻断受影响入口，整体不假成功 | 按阶段/入口的 unresolved、模块状态 |
| 2 图与结构 | 每入口业务标题、触发、功能和内嵌 Mermaid 时序图及只含业务分支的表格；图保持冻结 flow 的调用/返回顺序、控制嵌套、分支动作和各路径结果，无统一假成功；正文不得出现输入/结果/失败段落 | 入口 Markdown、Mermaid 图、entry_facts.flow、渲染/排版校验及源码复核 |
| 2 阅读矩阵归属 | 所有原行在总览及全部子流程中通过 `covers` 恰好归属一次，合法合并保留全部证据，技术行不得公开，父子详情不能重复；导航只通过真实阶段消息表达 | 原始行索引及所属章节行号，重复、缺失、越界、证据丢失、不当可见性诊断 |
| 2 存储与覆盖 | 真实对象及中文标签；fact/step ID 在结果、图注释、矩阵、manifest 一致；无存储不强加参与方 | 冻结事实与完整注释覆盖集合 |
| 2 prepare/collect | prepare 导出任务包，collect 校验运行身份、入口结果和执行证据；audit 不写最终文档 | 脱敏任务包、结果 manifest、文档哈希 |
| 2 宿主交接及失败 | 任务准备后主 Agent 接续启动、等待、收集；区分工具缺失/禁止、槽位不足、启动失败及任务失败；明确串行授权才降级 | 当前会话真实工具记录、serial_approval、mode/parallel/degraded、退出码；不探测品牌 CLI |
| 共同 安全与版本 | 安全路径、锁、单一归属、脱敏、sole JSON、外部 manifest；commit+dirty+fingerprint 真实；当前 6.11.0/schema 12/协议 5.3/adapter 6.8.0，旧契约不转换、不认作当前验收，只有固定来源及复核仍有效才允许早退 | 核心验证、版本、固定来源/交互及复核摘要与运行报告 |
| 共同 增量稳定 | 新增/变化/删除及共享依赖影响准确；按 analysis-policy.md 分层过滤逐入口判定，只有注册事实未变、可达源码与已验收基线一致、adapter 一致且基线证据可校验时沿用上次已验收的分析结果，否则重新分析；未变内容稳定；无论是否沿用，check 后连续两次 verify stable=true 才推进基线 | Git 比较、`comparison` 的复用/重新分析入口数及依据、覆盖、两次 verify |
| 共同 Mermaid 验证 | 新发布的每张内嵌图必须通过 `mermaid_render` 和 `mermaid_layout` 门禁。所有声明生命线（含 actor/caller）配对激活，每条消息两端均落在各自激活条上，数据库消息写表名与动作，Kafka 消息写 topic | 同次运行的 Markdown、渲染结果、几何报告与源码复核 |
| 共同 影响报告 | `comparison.impact` 给出所选范围内每个入口的 added、entry_changed、reachable_source_changed、unaffected 或 undetermined 及路径/哈希依据；只有扫描范围内没有任何非文档文件变化时才为 unaffected，基线或差异不可用、存在静态未解析项或范围外变化文件时为 undetermined 或受影响；按 analysis-policy.md，必须继续读取实际 diff 对 undetermined 做影响判定，只有确认无影响且全部受控沿用前提满足时才可沿用已验收分析，否则重新分析；不改变 CLI 的自动 `reuse` 与任务派发 | `comparison.impact` 的 summary、entries[].status/reasons/changed_files/reachable_files/outside_changed_files、报告级 basis 与 changed_scope_files、Git 比较、影响报告夹具 |
| 共同 变更核对 | 分析前按变更文件读取 `review_items`；每项以 `doc_updated`、`doc_unchanged` 或 `not_business_change` 恰好处置一次，后两者必须有有效固定提交来源，reachable 文件不得称为非业务变化；`doc_updated` 要求所有关联模块正文摘要变化，纯 HTML/Mermaid 机器注释或空白变化不算更新，旧摘要算法须重新 prepare；共享 undetermined 文件由每个入口处置或列入 unknowns；完成报告直接展示逐文件核对表。核对不替代影响报告、分层过滤或重新分析；报告不可用时不得推进验收基线（以最终 CLI 门禁为准） | `<run_id>.review.json`、独立 `.changes.review.json`、任务/清单核对项及 `relation`、`analysis.change_review`、冻结算法版本和旧/新 `document_body_digests`、逐入口诊断、含状态和验收运行 ID 的 `change_review_summary` |

入口目录成功不代表流程文档成功。证据不足不得猜测规则、泛化未知资源或伪造并行来满足表格。

历史 6.8.0（相关约束在 6.9.0 继续适用）：默认业务表达为可选 business_flow（业务标题、生命线身份、来源证明、时序图、矩阵、按 finding_ids 分组对账和未决项）；矩阵每行必须声明 `visibility: business|technical`，阅读层只输出业务分支表并省略空表，不再输出输入/结果/失败段落，精确 annotations 模式保留；两种模式绑定同一入口、源码指纹、facts_hash 和宿主回执，都不能修改冻结事实。来源按固定提交复核路径、行区间和片段 SHA-256，生命线名称必须出现在自身证据片段中，跨入口同一组件标签必须一致。只有明显过长、过大的独立业务分支才拆总览和子流程，父流程不重复子流程条件、执行行为和结果；每个 branch fact 必须有图内控制块和分支结果；入口 Markdown 直接内嵌 Mermaid 图和只含业务分支的表格；表/视图/集合不是生命线，精确对象名、中文业务描述和读写动作必须出现在数据库消息中，Kafka 消息必须写 topic；领域服务、定时任务处理器、线程池和执行器不成为生命线；每个微服务、外部服务、中间件和数据库都可作为有源码证据的生命线；外部服务之间的调用也必须分别声明；每个声明生命线（含 actor/caller）必须出现成对激活块，每条消息两端均须落在各自激活条上；每个参与方、消息和控制行都要有 `%% evidence:<id>`，每个 finding 必须在 assessments 中恰好覆盖一次，组证据必须覆盖组内全部 finding 的来源位置。`boundary` 只能解释已证明的外部依赖，不能掩盖入口写入、状态、异常、响应或真实对象；`unresolved`/`unknowns` 阻断入口。全范围注册 coverage_gaps 独立阻断验收，数量对账不能代替覆盖证明；模块验收汇总不能替代全范围新运行。prepare/resume 的 behavior_report 按模块/入口保留绑定、来源、gap_groups 和恢复动作。执行器类型不能证明调度/拒绝策略，未证明时关键 gap 保留。Windows 长子路径及内部目录别名由运行时和实际 IO 回归校验；缺少 Mermaid 图、激活块、数据库表名、Kafka topic、中文业务文件名或渲染/排版校验失败阻断交付。分析契约与语言/框架无关：静态适配器事实只是机器可证的下限，框架委派、模板方法、动态或生成调用必须由 Agent 在项目自身语言中追到真实实现并用来源证明表达；当前微服务身份由构建元数据、模块布局或配置证明，不依赖包名或命名约定，也不要求先扩展语言适配器。

仓内普通类的 this/super 构造链、实例字段及初始化块须按执行顺序对账；接收者求值不能遗漏构造副作用。private/static 调用不能误选子类同名方法，super 和继承方法引用不能丢失实际接收者。已证明抛出后的直线动作、赋值与响应不得继续生成；catch/finally 保留。库外父构造、静态初始化、复杂出口合流及未解析父 POM 继续阻断，不能把这些回归通过当作外部框架生命周期已实现。
