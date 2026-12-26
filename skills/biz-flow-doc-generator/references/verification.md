# 两阶段可重复验证

修改 Skill/实现后先执行相关测试；只改 Skill 提示词或参考资料时，可运行仓库根 `python scripts/check_skill_update.py` 快速验证。完整 pytest、compileall、git diff --check 在提交或发布前按仓库 AGENTS 要求执行。发布由 scripts/release.py 更新 npm 载荷，验证规范树一致及隔离 npm -> pipx -> Skill -> doctor，最后在实际安装上测试。

## 第一阶段

确认测试仓的 `qa/conf/config.yaml` 已提交，并检查安装版帮助及 schema 中的 `--service`。业务项目（单仓模式，无 QA 工作区映射）不传 `--service`，只传 `--project <业务项目根>`，命令形态相同；全部 Markdown 与唯一版本文件直接在 `<业务项目根>/docs/biz-flow/`，不创建服务名子目录，版本锁为顶层 `source.git_commit` 格式。

```text
devflow biz-flow init --project <测试仓根> --service <服务ID>
devflow biz-flow discover --project <测试仓根> --service <服务ID>
devflow biz-flow check --project <测试仓根> --service <服务ID> --stage entries
```

映射缺失或变更时先列出应提交的配置。初始化或生成文档本身不授予提交权限。同一提交的主动修订使用安装版支持的 `discover --refresh`，并保留 `--project` 和 `--service`。收到 `candidate_exists` 时沿 CLI 指针复核已有候选。

在无代理可用环境也必须完成入口目录。检查只有真实注册业务入口，线程池/普通辅助方法无独立入口身份；同 HTTP 的 Controller/Application 去重，独立消费者和恢复任务保留。覆盖适用注册类型；不支持/动态范围报告缺口，不能虚报无遗漏。

核对全部候选 = 业务 + 排除 + 待识别；业务 ID 集合 = 总览 = 最终模块入口章节，单一归属。每入口有名称、trigger、源证据，排除有原因。所有模块按项目一级业务域建立业务化 Markdown 骨架，同域的配置、查询、回调、恢复及不同渠道在同一文件，跨域入口只归属主结果域；保留各入口业务链路差异，无占位图。对话/CLI 与总览完整三列内容一致。文件名以业务域和主要功能的一句业务化概括让读者大致知道文件内容，不能只写域名或缩写、堆叠技术标识、罗列全量入口动作或按功能拆域；业务描述独立于文件名，参考 Swagger 分组说明、接口摘要和业务注释归纳主要能力；同类接口合并，允许分号和多句，不用“负责 + 文件名摘要”或逐接口清单替代。完整入口清单另表保留，不能把简洁概括当成遗漏入口。排除及识别疑点按类别数量原因显示。

发现产物不得携带深调用链、分支、持久化审核未决。连续两次 discover 保持 ID、排序、归属稳定；用户局部修改不影响其他模块。已发现候选的身份/归属未决阻止该范围定稿；不支持或动态注册单列覆盖缺口，不阻断其他可证明入口。

协调者根据完整入口清单复核文件名是否自然表达业务对象及核心职责、关系或生命周期，描述是否有 Swagger 或源码说明依据、保留主要功能对象并合并同类接口；确认多句内容未被截断、client/HTML 元数据已清理、共享 Controller 的其他域能力未混入。参考项目业务文档时只提取命名风格，不能硬编码其模块名；长域应概括功能族，不能强加“处理”“业务”“流程”等后缀或堆全量功能动词。仅有动作串或“日志查询”等过泛名称时，依据源码业务标签通过现有分类调整路径纠正，保持业务域 ID 和全部入口归属不变，不把可由源码解决的命名问题推给用户。命名摘要负责概括，无遗漏由完整入口清单验收，不新增命名确认机制。

## 第二阶段

取得一次分类授权后。业务项目（单仓模式）执行相同命令，只把 `--project <测试仓根> --service <服务ID>` 换成 `--project <业务项目根>`，不传 `--service`：

```text
devflow biz-flow review-changes --project <测试仓根> --service <服务ID>
# 有明确依赖源码绑定时读取 devflow schema biz-flow.dependency-sources，并在 prepare 加 --dependency-sources <state JSON>。
devflow biz-flow prepare --project <测试仓根> --service <服务ID> --confirm
devflow schema biz-flow.submission
# 主 Agent 读取实际任务包，调用原生工具、等待并核对结果，独立复核每入口交互后写入脱敏交接文件。
devflow biz-flow inspect --project <测试仓根> --service <服务ID> --run-id <run-id> --validate-result <state-submission>
devflow biz-flow collect --project <测试仓根> --service <服务ID> --run-id <run-id> --results <state-submission>
devflow biz-flow check --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow verify --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow verify --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow accept --project <测试仓根> --service <服务ID> --run-id <run-id>
```

prepare/collect 阶段使用宿主原生子代理或明确授权的串行会话；必读 behavior-evidence.md、agent-orchestration.md 及实际 entry-result/entry-analysis/entry-facts schema。检查只读冻结来源、每入口独立结果、真实 child/attempt、可得时间来源和实际回收状态及模块单写者。无回收工具记录 unsupported，不编造 reclaimed_at。native + parallel=false 有效，只有实际重叠证据才报告并行。确认所有关键分支、错误映射、异步返回/后台执行、状态变化、真实存储及外部动作；fact/step ID 在事实、结构化分析、内嵌 Mermaid 图和 manifest 一致。独立对照冻结来源和 entry_facts.flow，核对调用/返回顺序、控制块嵌套、跨方箭头及成功/失败路径；必须有 business_flow、interaction_coverage、interactions、来源 ID 和 sources_hash，单独 annotations 不得验收。协调者独立完成逐入口 `interaction_review` 后将完整交接文件传入预校验与 collect；复核记录与真实工具引用及原始结果摘要保持一致。补证经适配器验证或新增来源后新建运行并重新实际分析，不复用旧回执。

工具缺失、明确禁止或无法恢复的启动失败时，沿用当前范围已有明确串行授权；没有授权则一次提供串行/停止选择并保留准备任务。槽位不足应等待或分批，不是无原生能力。“直接生成”不构成串行授权。完全串行结果必须有 serial_approval 范围及选择引用、degraded=true、parallel=false、completed_child_agents=0，不能抹除之前子代理的执行历史。

注入无效源位置、未知结果相关分支、缺少真实存储对象、占位步骤、失效 fingerprint、重复写入者、错误图端点或缺失激活块，相关入口/模块必须失败且不推进基线；其他完整模块可保留，不声称整体完成。

每步检查退出码及权威报告。`check` 和 `verify` 保留全部门禁的 `executed`、`passed` 与 `errors`。针对业务文档，输入绑定、入口对账、业务表达、Markdown 结构、`mermaid_render` 和 `mermaid_layout` 都是验收依据。来源错误、交互覆盖清单、实际阅读图和独立复核错误经现有门禁定位，不新增跳过路径。入口用内嵌 Mermaid 和业务条件三列表格，无业务分支时省略表格。验证覆盖每张图。可复用的结果须与本次运行、固定来源、有效独立复核、候选内容及渲染环境匹配。主仓事实清单与行为缓存的键包含提交、指纹和适配器信息。

`check` 失败时先修复。`verify` 失败后连续成功次数归零，修复后须执行 `check` 及两次连续成功的 `verify` 再 `accept`。已收集的候选在测试仓绑定、业务目标、回执、候选和发布输入均匹配时可用原 `run_id` 续跑。分析结果需要修改时使用新的运行与回执。旧版五项门禁记录只作为旧版只读留档、保持原字节，布局历史状态为 `mermaid_layout=not_run`；schema 12/协议 5.3 要求六项门禁，即使标签为当前协议也不得把缺布局的五门禁记录认作当前验收、up_to_date 或下游输入。局部模块验收不推进全仓基线。源码清理前确认运行归属和目录安全性。清理失败时保留恢复证据并暂停推进基线。

向运行注入旧/缺失协议、旧/缺失 schema 或旧 adapter，prepare --resume、collect、check、verify、accept 均须拒绝并保持旧文件及版本锁原样。最新运行不受支持时默认命令必须停止，不能自动回退到更早运行；其他项目的旧运行不影响本项目诊断。即使重算哈希，错误协议或领域的任务包仍须拒绝。旧/无效 accepted 记录不得计入局部验收汇总。

自动化夹具至少检查 Java/Spring+JPA、Python/FastAPI+SQLAlchemy、TypeScript/Nest+Prisma 的 prepare → collect → check → verify×2 → accept，并在串行、原生顺序和带并行观察回执的模式运行。夹具回执仅用于测试，不是实际会话执行证据。对同 target 加脏文件、移动 HEAD、加入 agent worktree 后指纹与基线仍相同；快照篡改必须失败。用户改名、描述和归属经过两轮 prepare/collect 保持稳定。模块范围含阻断入口时其余模块可独立验收。重复生成的模块字节一致，失败 collect 不丢映射。

## 增量、版本和交付

在 Git 夹具提交新增/修改/删除入口或共享调用变化后，新建 discover/prepare 运行并实际分析，再 collect、check、两次 verify 和 accept。只支持当前 prepare/collect 流程。必须覆盖先 `review-changes` 看文件与模块影响、prepare 后读 `comparison.impact`、对 undetermined 读实际 diff 再决定分析深度的顺序；新增归属需确认、受影响入口重分析、删除章节同步清理、未变内容保留；无法读取已验收 commit 时报告无法增量比较，重新分析完整范围。增量沿用按 analysis-policy.md 逐入口判定，夹具需覆盖：`unaffected` 或经实际 diff 证明无影响的 `undetermined` 且满足全部前提的入口可按受控流程沿用上次已验收分析；注册事实或可达源码变化、动态注册或反射等静态无法追踪、范围外变化或 adapter 变化的入口必须重新分析。当前 6.11.0 的 CLI 不自动复用且 `comparison.reuse=none`，但当前 run 仍应为全部入口建立任务并收齐本轮新结果和回执；沿用入口也须有本轮独立复核。无论沿用与否，check、两次 verify 和 accept 都必须对最终文档完整执行，报告列出沿用入口数、重新分析入口数及依据。核对 commit、dirty、fingerprint、固定来源摘要、交互/复核摘要和唯一版本 JSON，任何失败保持原 source.git_commit。

`comparison.impact` 影响报告的夹具需覆盖：没有已验收基线时 `available` 为 false 且所选范围内全部入口为 `undetermined`；新增入口为 `added`；注册事实变化为 `entry_changed`；入口自身未变但可达源码文件内容与基线不同为 `reachable_source_changed`，`changed_files` 列出变化文件路径；只有扫描范围内没有任何非文档文件变化时，入口自身与可达源码均未变的入口才是 `unaffected`；`unaffected` 表示基线到目标之间没有可能影响该入口的源码变化，只有再满足 analysis-policy.md 的受控沿用全部前提时才可沿用，否则重新分析；范围内存在不属于入口静态可达集合的变化文件时，无论是否存在静态未解析项均为 `undetermined`（`OUTSIDE_REACHABLE_CHANGE` 或 `STATIC_GAP_UNRESOLVED`），`outside_changed_files` 列出这些文件；`git diff` 不可用时为 `DIFF_UNAVAILABLE`，可达源码文件不在两侧扫描范围内或无法读取时为 `REACHABLE_FILE_UNVERIFIABLE`，同样不得输出 `unaffected`；某一侧读取失败的可达文件按 `reachable_source_changed` 报告。基线扫描与 `git diff` 在每次比较中只执行一次。报告只含路径与哈希并经脱敏，不改变 CLI 的 `reuse`、自动任务派发范围以及 collect、check、verify、accept 的行为，旧 manifest 不含 `impact` 时仍能通过校验。

最终对话直接输出完整三列模块表及排除/疑点类别，不用链接替代；同时返回已脱敏外部 manifest、退出状态、各入口类型覆盖、逐入口未决、两次稳定性。实际目标项目的扫描及流程文档证据是验收依据，夹具通过不能代替实际项目验证。

## 6.11.0 可达交互、来源及独立复核门禁

针对当前领域 schema 12、宿主协议 5.3（adapter 仍为 6.8.0），以同一业务证据逻辑验证以下通用场景；不因语言、框架、项目名称、调用深度、静态 gap 数或数据库出现比例判定通过。旧版本运行不升级原字节，不作为当前有效验收。

- 冻结 `persistence_actions` 为空但调用实现含读写：补齐可达路径、对象/动作/条件及图中的真实交互才通过；空覆盖/仅矩阵/服务自调用拒绝。真正纯内部或仅有真实独立外部交接的流程，闭合路径且无本地存储时不强加数据库。
- 同进程固定依赖的实际读/写须由宿主服务指向正确边界；固定版本或源码对应证据缺失、来源同名路径混淆、路径越界/别名/归档哈希/内容不一致均拒绝。固定 Git 内容不受依赖仓 dirty 或普通分支前进影响；不能用同版本名相似目录证明生效源码。
- 缺根、重复或漏掉冻结调用、新发现下游不闭合、关键实现不明、空 `interactions` 与已有交互冲突、使用 `boundary`/`resolved` 隐藏实际未知均拒绝。已证无持久化的完整闭合路径必须能够通过。
- 数据库生命线存在却少了另一表、另一条件或后台动作，图中的声明性交互未入清单、证据/交互注释未绑定实际消息、端点/对象/动作/控制路径不符、仅完整分析图含交互而实际子图遗漏，均拒绝；真实子图覆盖允许父图仅表达阶段边界。
- 缺 `interaction_review`、复核范围漏项、未处理差异、伪造或错绑到旧结果/任务/来源的复核、缺宿主回执均不得 accept。有效分析仅待独立复核不能报告完成；真实绑定的明确驳回不可只清空差异后沿用原 attempt，必须有新的成功 attempt 且保留旧回执，串行重新 prepare。缺复核可在原有效分析和回执上补交。
- 原始矩阵行在总览、各子流程中重复认领、缺失、越界、丢失证据或将技术行合并进可见业务行时拒绝；合法合并及只有导航消息的空总览矩阵可通过。导航标记不豁免父子详情重复校验。
- 同一交接由 inspect 预校验、collect、check、verify×2、accept 及同包恢复共用证据规则，不因审计/生成或阅读层是否拆分而跳过。固定来源摘要或复核变化不允许历史候选早退；已收集失败及旧验收资产保持不变，下游不能消费旧契约。

除机器门禁外，对实际目标独立复核代表性的嵌入依赖、条件交互、主仓真实读写及确实不访问本地存储的路径，再全范围覆盖入口；门禁只证明提交的证据一致性，不能自动发现未被任何分析提出的语义交互。执行状态及通过范围以实际报告为准。

## 6.9.0 变更核对门禁（相关约束继续适用）

先运行 `review-changes` 读取核对项，再按任务逐项提交 `analysis.change_review`。`collect` 及 `inspect --validate-result` 逐项校验，后续 `check`、两次 `verify` 和 `accept` 复核。下列情况必须失败并定位到入口/核对项，不能用手工补字段绕过：

- 任务关联的核对项缺失、重复或包含无关项；
- `doc_unchanged` 或 `not_business_change` 没有有效来源证明，或引用了未知 proof；
- 对 `relation=reachable` 的文件使用 `not_business_change`；
- `doc_updated` 的任一关联模块文档正文摘要未变；仅修改 HTML 注释、Mermaid 围栏内已知 evidence/interaction/subflow/devflow 机器注释、空白或证据行号不算更新；图形指令、可见内容及普通正文仍计入摘要。旧算法任务包拒绝，重新 prepare；
- 任一入口未对共享 `undetermined_files` 给出带证据的 `not_business_change`，也未在 `business_flow.unknowns` 中写明文件。unknowns 非空仍按既有规则阻断完整验收。

没有已验收基线时，`prepare` 的正常空核对项不等于报告不可用。diff 失败或报告不可用时，`prepare` 可继续并保留 `change_review_available=false`、脱敏原因和空核对项，不写报告；目标规则是不得最终 `accept` 或推进验收基线，实际执行以最终 CLI 门禁为准。当前最终 CLI 在 `check` 报告 `CHANGE_REVIEW_UNAVAILABLE`，`verify` 不推进且 `accept` 拒绝；旧协议任务包不得转作当前契约。

`review-changes` 报告为 `<已验收 run_id 或 target_commit 前 32 位>.changes.review.json`，`prepare` 报告为 `<run_id>.review.json`。验证两者可同时存在且字节不被另一命令覆盖；`up_to_date` 的变更核对摘要只读取后者及已验收清单，不把无处置字段的空报告当作 `reviewed`，并必须先确认固定来源和交互复核有效。当前协议包中的可选核对项可为空，但不能补写旧协议包或省略新合同的交互证据。

V1–V14 的范围如下，分别由对应测试文件覆盖；不在未执行时宣称通过：

| 用例 | 验证范围与预期 |
| --- | --- |
| V1 | 无已验收基线：`baseline_kind=unavailable`、核对项为空，不推断。 |
| V2 | 基线到目标无变化：变化文件和核对项均为空。 |
| V3 | 可达源码变化：文件为 `reachable`，入口和模块关联正确。 |
| V4 | 测试目录及明确非业务证据：只看目录段，不按测试样式文件名免除核对。 |
| V5 | 非可达业务文件：为 `outside_reachable` 并进入 `undetermined_files`。 |
| V6 | 文档后缀及严格工具资产规则：`doc_only` 正确，`biz-flow-` 文件名前缀不免除核对。 |
| V7 | 目标等于已验收提交：回退到清单的 `comparison.baseline_commit`，为 `previous_accepted`。 |
| V8 | 没有更早基线：`unavailable` 且正常退出，不推断。 |
| V9 | 核对项缺失、重复或无关：`collect` 拒绝。 |
| V10 | 无证据或未知证据的处置：`collect` 拒绝。 |
| V11 | `doc_updated` 但任一关联模块正文摘要未变：`check` 失败，不能验收。 |
| V12 | 共享未决文件未处理：`check`/`verify` 失败，`accept` 拒绝。 |
| V13 | 已验收运行无 `change_review`、报告损坏或目标不匹配：分别为 `legacy_run_without_review` 或 `review_target_mismatch`，不推断 reviewed。 |
| V14 | 只读核对不改变项目文件、版本锁或运行清单，只新增自己的 `.changes.review.json` 报告。 |

V1–V8、V13、V14 在 Git 夹具上覆盖 Java/Spring、Python/FastAPI、TypeScript/Nest；V9–V12 通过 `inspect --validate-result`、`collect`、`check`、`verify`、`accept` 定位失败。报告不可用的最终 accept 拒绝门禁也由对应核对测试文件覆盖。

## 历史 6.8.0 补充门禁（相关约束在 6.9.0 继续适用）

用[预约名额示例](appointment-capacity.md)核对分发器与仓内处理器的证据角色。回归覆盖只有入口证明、混入无关目标、将 `boundary` 改为 `resolved` 规避校验、候选无法区分、漏画子图读写和把后台完成画成同步成功。仓内委托补齐后、真正外部边界证明充分后及直接返回固定结果的入口均可通过。在代表性流程上独立复核结果语义，结合 `inspect --validate-result`、`collect`、`check`、`verify` 和 `accept` 诊断定位失败入口。

静态 facts 漏报或误分类但由固定源码补充的 middleware、external 或 database 生命线，同样必须绑定有效来源证明；它们不能被折叠到当前服务。本领域只允许 [diagram-conventions](diagram-conventions.md) 所列边界类别中更窄的调用方、微服务、外部服务、中间件、数据库和 Kafka；`storage`、`executor` 及其他执行单元、代码构件不是生命线，也不得用它们补齐交互。消息 caption 上的资源名、描述与动作按共享规范核对，缺失证据保留未决。

business_flow 默认模式下，check/verify/accept 额外复核来源证明（固定提交快照的路径、行区间和片段 SHA-256）、生命线身份与跨入口标签一致、当前项目微服务/其他微服务/外部服务/中间件/数据库生命线与跨入口标签一致、禁止表/视图/集合/领域服务/定时任务处理器/线程池生命线、数据库消息是否写出每个持久化对象的精确名称/中文描述/动作、每个声明生命线（含 actor/caller）是否有成对激活块、同一 alias 是否存在已激活时的重复 `activate` 或仅隔空行/证据/交互注释的 `deactivate`→`activate` 碎片窗口（`BUSINESS_ACTIVATION_DUPLICATE` / `BUSINESS_ACTIVATION_FRAGMENTED`，诊断带行号）、每条消息的发送方和接收方是否均落在各自的激活条上、Kafka 等消息中间件是否写出具体 topic、每个 branch fact 是否有图内控制块和分支结果、按 `finding_ids` 分组的 gap 对账证据覆盖每个成员引用位置、图内证据注释、复杂流程拆分与矩阵行分配、矩阵每行是否声明 `visibility`、阅读层是否只渲染业务分支且省略空表、正文是否不再出现“输入/结果/失败”段落，以及排版检查报告。每个 finding 必须恰好出现在一个 assessment；重复、遗漏或未知 ID 均失败。静态 gap 本身只产生 `analysis_required`，不能直接置为 `blocked`；`boundary` 必须说明入口自身结果已由源码证明，并且不能覆盖入口写入、状态、异常、响应或真实对象。`review.outcome` 与至少一条矩阵结果必须带固定提交来源；适配器没有 outcome 事实时，Agent 仍可用源码证据补齐，无法证明则填 `unknowns` 并阻断。源码哈希或路径不安全、gap 未对账或存在 unknowns、结构化图形证据缺失、禁用生命线或激活条不完整、父流程重复子流程业务行、子流程拆分未分配原矩阵行、Mermaid 图缺失、激活条不平衡、数据库表名或 Kafka topic 未写出、渲染或排版校验失败都阻断验收；工作区改动不能改变来源结论。阅读层实现与排版脚本说明见 [presentation.md](presentation.md)。

构造与继承回归须验证接收者先于实参、this 委托只初始化一次、父构造先于子实例初始化、初始化器无构造参数作用域，以及实际接收者与声明所有者分别绑定。库外父构造与静态初始化未证明时仍须产生 gap。内部已证明抛出的直线调用、赋值和响应停止，捕获及最终清理继续保留；复杂出口不因直线修复而放行。新增完整生命周期夹具仍只证明测试语义，不提供生产宿主回执。

入口数量对账与注册覆盖分别判定。存在 coverage_gaps 时，全范围 check/verify/accept 返回 REGISTRATION_COVERAGE_UNRESOLVED；--module 可独立验收并保留其余范围未完成。所有模块分别 accepted 不能替代新全范围运行和回执；汇总仅在存在当前契约有效的全范围 accepted 运行时报告整体 success。总览是协调者维护的共享资产：后续模块 collect 会更新其中的分析状态块，因此模块范围运行的文档摘要只绑定该模块自身的 Markdown，全范围运行才校验总览摘要；已验收模块不会因为其它模块的收集被误判为文档篡改。

注册覆盖复核必须写入总览 `devflow:registration-assessments` 元数据块，并绑定固定提交、source fingerprint、相对源码路径、行号、稳定 `assessment_id` 和 `evidence_refs`。`not_an_entry` 只关闭对应候选的 coverage gap；`entry` 必须重新 discover 并重新确认映射，不能由复核直接追加入口。缺少复核、理由或来源证据时，完整范围的 check/verify/accept 仍返回 `REGISTRATION_COVERAGE_UNRESOLVED`；`check --stage entries` 可先报告候选，供模块级运行继续，但不能据此报告项目整体完成。

验证诊断使用 CLI 报告中的阶段和图 ID。Windows 使用标准 `mmdc.cmd` 所属的 Mermaid 包，由 Node 启动脚本。遇到弹窗或系统启动失败时暂停该批，保留任务标识和权威报告。以本次启动的任务句柄或进程标识处理取消，保留其他 Node 和浏览器进程及用户级 npm 文件。浏览器不可用时反馈安装诊断，修复环境后重试。审计流程报告渲染和几何未执行。`inspect --validate-result` 复用 collect 的逐入口业务校验和跨入口 `label` 一致性检查。模块范围运行绑定本模块 Markdown 的人工编辑快照。

Windows 回归覆盖短根下的长子路径：git archive 解出、扫描、冻结、哈希、collect、verify×2、accept 和 clean；分别验证本地/UNC/已有前缀。内部 symlink/junction 不得读取目录外证据。原清理失败回归拦截实际带前缀的 shutil.rmtree 调用，验证部分删除后从固定提交恢复可重试且基线不动。非 Windows 保留原路径行为，平台用例按环境选择。
