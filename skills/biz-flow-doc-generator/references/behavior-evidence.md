# 行为事实与补证

只支持领域 schema 12、宿主交接协议 5.3、Skill 6.11.0、adapter 6.8.0。字符串 outcomes、复制事实数组、review.steps 以及不符合当前 schema 的版本锁和回执一律拒绝。保留人工内容及失败诊断，按当前 init/discover/prepare 流程准备有效输入，不转换历史运行。

业务验收使用 `analysis.business_flow`（title、lifelines、sources、diagram、matrix、使用 `finding_ids` 的分组 `gap_assessments`、unknowns、必需的 interaction_coverage 和 interactions，可选 presentation）。精确 `annotations` 模式保留用于逐事实审查，但只有注释没有新交互证据不能通过验收；独立结构 schema 的可选字段不等于最终门禁可选。两者绑定同一入口、源码指纹、`facts_hash`、`sources_hash` 与宿主回执，都不能修改冻结事实。business_flow 的阅读生命线只允许 caller、当前项目微服务、源码证明的远程服务/远程中间件和源码证明的数据库边界（可多个）；不能声明领域服务、表/视图/集合、定时任务处理器、线程池或 executor 为生命线。全部可证持久化交互必须通过正确的边界消息表达：消息写出精确表/视图/集合名、中文业务描述和动作。外部服务调用必须单独声明，服务之间不能合并。阅读层拆分、排版预算和检查方式见 [presentation.md](presentation.md)。

## 固定来源集合

协调者从固定主仓声明、装配和版本证据确认哪些同运行边界内的实现需纳入来源。新增来源时先读安装版 `devflow schema biz-flow.dependency-sources`，再通过 `prepare --dependency-sources <state JSON>` 显式提交来源绑定数组；该文件放共享 state，不是项目配置、业务字典或另一个版本锁。仅允许已知本地 Git 仓库的完整提交，或明确提供的不可变文本源码归档，不自动搜索依赖目录、下载、执行构建、调用包管理器或读取依赖仓 dirty 工作树。输入没有运行时计算的文件清单，来源范围和内容摘要由 CLI 冻结与复核。

每个依赖需要唯一 `source_id`（保留 `project` 指主仓）、真实 `identity`、实际选择的 `version`、不可变 `revision`、定位 `locator`、来源种类 `kind` 及完整 `binding_refs`，具体形状以该 schema 为准。`locator` 是明确的本机绝对路径；Git 用完整 commit SHA，声明版本不是 SHA 时还须提供与实际版本一致、精确指向该提交的 `release_ref`。归档用明确本机 ZIP 路径及内容 SHA-256。Git 的固定父来源 binding proof 至少有一个片段同时支持 identity 和 version；若同片段还绑定 revision，可省略 `release_proofs`（version 本身等于 revision 时亦满足）。否则，Git 输入必须通过 `release_proofs` 提供依赖自身固定提交中的发布元数据完整 proof，至少一个片段同时支持 identity 和 version，source_id 指向该依赖，并严格核验文件范围、行区间及哈希；仍须满足发布标签与精确提交的对应要求。ZIP 必须由固定主仓同一证明片段绑定 identity、version 和归档 SHA-256。Git 逐级依赖可从此前已冻结父来源证明，binding_refs 不允许自引或用尚未绑定的来源自证。协调者必须独立核对固定主仓/父来源的组件引用、依赖选择、装配、真实版本、所选仓的真正发行来源及可靠的发布记录与源码对应关系；版本号一致、相似文件、可移动标签或自洽归档摘要单独都不能证明实际依赖。机器验证绑定和哈希的一致性不等于证明所选仓的发行身份，不能可靠对应时保留未决。归档只读文本，拒绝越界、路径重名、链接/重解析点及超限文件，不执行内容。主仓、依赖仓和归档只读，发现新来源由协调者补证并新 prepare，不允许入口代理自行扩大来源或跨包复制回执。

冻结 `entry_facts.sources` 的主仓含义不变。分析层 `business_flow.sources` 的 proof 必须显式带 `source_id`（`project` 或已冻结依赖 ID）及原有 `evidence_id/file/line/end_line/content_hash/declaration_id`；file 是该来源内相对路径，不能混淆不同来源的同名文件和行号，也不能用依赖 proof 关闭主仓的静态 gap。依据 task/package 的来源清单与 `sources_hash` 读取固定材料：主仓使用任务的 `source_snapshot`，依赖位于该次运行共享 state 的 `biz-flow/<run_id>/dependencies/<source_id>/`，以冻结清单及运行实际路径为准，不直接使用 locator 的工作树。来源摘要与主仓注册指纹分别绑定，不替换主仓 `source_fingerprint`。片段哈希只证明对应文件内容；binding、真实对象及副作用仍须从源码语义验证。

## 事实、解释与运行

先以浅扫描验证已确认分类，再为选中入口建立可达行为事实。注册身份、分类和源码快照必须一致。entry_facts 包含注册、参与方、sources、calls、branches、persistence_actions、effects、结构化 outcomes、flow、gaps 和 coverage。每次调用有独立 context_id；B/P/O 等事实绑定来源和条件；flow 保留真实位置和入口/后台阶段。无持久化只有在当前可达范围分析完整时才记为 none_in_verified_scope。

Agent 只读取任务指定的冻结来源，不能从 dirty 工作区取得本次行为证据。analysis 绑定 facts_hash 和 sources_hash，按 business_flow 提交业务结果、生命线、来源证明、完整分支时序数据、条件/行为/结果数据、逐 gap 对账及可达交互证据；business_flow 的来源按冻结来源复核文件范围与片段哈希，生命线名称必须出现在自身证据片段中，工作区改动不能改变结论。不复制或修改事实，也不自行编排步骤。入口正常结束、写入尝试、事务边界、提交任务、拒绝和后台结果分别解释；不把存储 API 返回当成事务提交，不把后台结果写成同步响应。每个会改变业务结果的 branch fact 必须在所属时序图出现控制块、各分支动作和分支结果；结构化条件/行为/结果数据不能替代图形中的分支；内嵌 Mermaid 图必须把分支动作和结果画出。catch 不删除 try 内动作；finally 在 try/catch 后表达。未知错误类型传播、控制出口合并或 finally 覆盖尚不能证明时保留缺口。

静态 gap 是 prepare 阶段的 `analysis_required` 输入，不是业务阻塞结论。Agent 必须从
`behavior_report.gap_groups` 读取分组，再在 `business_flow.gap_assessments` 中使用
`finding_ids` 逐组或拆组对账；所有 finding ID 必须恰好出现一次。`resolved` 表示冻结源码
已证明该行为，`boundary` 只表示入口自身的承诺已证明而外部依赖的内部处理不在
保证范围，`unresolved` 表示结果、状态、副作用、真实对象或控制出口仍不可证明。assessment
的 `evidence_refs` 必须覆盖其全部成员 gap 的冻结源码位置；不能用无关文件或只写结论的
文本放行。`review.outcome` 和至少一条矩阵结果必须引用固定提交的来源证明；来源哈希正确
只证明片段未被篡改，不能替代结果语义核对。

任务的 `change_review_items` 必须按 [analysis-policy.md](analysis-policy.md) 在 `analysis.change_review` 中逐项处置。共享 undetermined 文件由每个入口共同处理；写入 `business_flow.unknowns` 不免除原有非空 unknowns 阻断。

## 可达交互证据与清单

每个入口独立提交以下两组数据；先读当前 `devflow schema biz-flow.entry-analysis` 的字段和枚举，不照抄旧版示例：

| 字段 | 必须证明的内容 |
| --- | --- |
| `business_flow.interaction_coverage` | 根节点绑定注册、入口实际实现及结果；从根覆盖全部冻结 calls（每个调用上下文唯一对账），追踪相关 branches、persistence_actions、effects、结果相关委托及新发现的下游。保留实际调用绑定、执行条件和阶段，区别同进程委托（继续关联下游）、真正外部交接、实际交互（关联清单 ID）、源码已证无相关交互/不可达（给出终止依据）、未决。每条实际路径都闭合，不能通过悬空节点、重复或遗漏冻结 ID、无证递归/循环来声称完成。 |
| `business_flow.interactions` | 每个实际显著交互的唯一 ID、类型与动作、真实对象和中文说明、真实调用边界、执行条件/阶段、调用点、实际实现或确证外部契约、对象映射及结果保证的 proof 关联。已冻结读写/effects 与交互逐项对应，Agent 新发现者同样入清单；不同对象、不同执行阶段或互斥路径不能用一条通用消息冲抵。 |

`interaction_coverage[].kind` 用 `root/local/external/interaction/none/unresolved` 区分上述结论，通过 `parent_ids` 关联追踪路径，`call_ids` 对账冻结调用，`binding_refs` / `target_refs` 引用有效 proof。每入口唯一根节点，phase 为 entry，`call_ids`、`parent_ids` 和 `conditions` 必须为空，根的 binding 与 target proof 覆盖实际注册、入口和可观察结果；冻结调用由后续节点逐一对账，不在根吞掉调用。条件使用 `<branch fact_id 或 proof ID>:<arm>`，必须绑定冻结分支及其实际 arm，新增的源证明条件也要对应真实控制路径，不能只按文本相似判断。对实际读取或写入，通过固定实现和资源映射证明动作与对象，不从方法名或库名猜 IO；缓存命中/未命中、同步响应/后台执行、请求尝试/成功保证分别取证。按照冻结控制和源码证明的执行顺序安排真实边界消息；不能移到已证明的结果出口之后、颠倒先决交接与后台交互或已证明的先后动作，并发/循环中没有证明的全序也不能猜测。真正独立远端的内部处理未证明时只陈述已观察到的契约与本地效果；不将同进程依赖包装成外部服务。空冻结持久化事实、零 gap、没有数据库生命线或图通过门禁均不证明无访问。无持久化结论要求覆盖路径均闭合且没有相关持久化交互；有交互但仍存在关键未知时同样阻断。`resolved`、`boundary` 或空清单均不能豁免覆盖义务。

交互清单及覆盖仅保留在分析层，实际阅读图中的相应消息必须与 `%% interaction:<id>` 和原 `%% evidence:<id>` 一起紧邻绑定；详见 [presentation.md](presentation.md)。清单与阅读图双向对账，不能把交互只留在矩阵、摘要、完整分析图或无动作的生命线中。协调者在 `interaction_review` 中独立核对新发现交互与无访问结论；具体复核职责见 [agent-orchestration.md](agent-orchestration.md)。

## 委托取证完成条件

画图前沿调用点、接收者、实参、注册配置和回调声明，追到决定入口可观察结果的实现。框架分发本身无法展开时，继续核对被传入或绑定的仓库内处理器、回调或模板钩子。记录实现里改变结果的条件、状态、读写、远程交互和异常映射。入口自身完成工作时，可在同一方法中引用决定结果的源码。

把观察到的动作追到真正执行它的实现，而不是只追到暴露能力的接口、包装方法或另一组件的方法名。一个看起来是内部查询、转换或保存的调用，如果实际执行需要外部状态或委托另一个内聚到当前运行边界的组件，应继续辨别它读了什么、改了什么、由哪个版本实现以及失败能回到入口的哪个结果。只指向转发层、仅列出候选或只摘录调用语句不足以证明已经解释该步的持久化效果。每步以实际交互边界决定是否单列生命线；属于当前运行边界的实现仍压缩在服务内，它真正使用的数据库、消息或外部服务保留独立边界。受版本约束的依赖实现是取证对象，不得拿不同版本的源码或同名的另一组件替代；不能证明实际版本或无法读取所需实现时，固定调用处和缺失的证明，不用无条件成功或据此声称该步没有持久化。

对影响业务结果的委托调用，在 `business_flow.gap_assessments` 相应项的 `delegation` 对象中引用 `business_flow.sources` 里的 evidence ID。三个角色数组均须非空。等价调用可共享证据，同组各 finding 的 `target_id`、调用上下文、声明、接收者、参数和 `candidates` 仍须独立对齐。通过 `inspect --section facts` 查看 `entry_facts.calls[].details.delegation` 中的静态取证提示，沿只转发的处理器继续核对真正返回结果或映射失败的源码。

| 字段 | 证据要求 |
| --- | --- |
| `kind` | `local` 表示结果由本地运行边界内实际实现决定，结论为 `resolved`。`external` 表示已证明的外部交接，结论可为 `boundary` 或 `resolved`，两者适用相同取证门禁。 |
| `binding_refs` | 委托调用点及确定实际目标的必要绑定或选择代码，例如实参、注入配置、注册或模板钩子声明。 |
| `target_refs` | 本地目标中实际决定结果的实现，或证明外部交接的接口、配置或依赖契约。 |
| `outcome_refs` | 入口可观察的响应、失败、受理或本地状态变化。异步交接和后台完成须按各自阶段分别证明。 |

如果固定提交无法区分会改变结果的候选，提交 `unresolved`，保留相应 `finding_ids`、调用点 `evidence_refs`，在 `explanation` 中说明缺少的证明。仅有候选、同名声明或入口注册行无法证明绑定。普通已解释短链和纯技术缺口无需 `delegation`。协调者对照固定提交核对机器尚不能证明的实参、配置、目标和结果的语义连接，再检查实际阅读图中的业务分支和交互。来源哈希只验证片段内容。见[预约名额示例](appointment-capacity.md)。

prepare 报告状态含义：`analysis_required` 表示需要 Agent 分析，`reusable` 表示同包已有通过校验、原始回执及有效复核的结果，`review_required` 表示同包分析及回执有效但仍须独立复核。`blocked` 定位明确的 `unresolved`、`unknowns` 或复核未决；其他证据校验失败仍拒绝验收，按报告诊断重试。被拒绝的提交保留在诊断中，不能作为完成回执。静态 gap 永远不单独产生 blocked。

## 静态适配器能力（实现细节）

本 Skill 与语言无关：分析对象是固定提交中的真实源码，Agent 用项目自身的语言与框架理解调用链、分支、读写和外部边界，再按同一证据协议提交结论。下面列出的适配器能力只说明当前静态扫描能机证到什么程度、哪些缺口可走补证通道，不构成语言或框架白名单，也不是分析范围的上限；适配器未能绑定的调用、分支或存储对象，由 Agent 在源码中核对后用来源证明补进业务流。缺口按 `gap code` 与 `disposition` 处理，不按语言或项目区分。

### 当前实现

Java 使用 tree-sitter，解析器版本写入 adapter_dependencies；行为适配器版本为 6.8.0。字段、参数、局部变量、唯一接口实现、继承方法、基本重载和链式返回按全限定类型绑定，精确重载优先于可证明的基本数值拓宽/Object；不能按类型短名跨包绑定。仓内继承调用及方法引用保留实际接收者，super 绑定父声明，private/static 调用按词法声明绑定；库外模板生命周期仍须具体契约。接收者先于实参求值；仓内普通类构造按实参、this/super 委托、父构造、实例字段/初始化块、构造体顺序展开，this 委托不重复初始化，初始化器不能读取构造参数。库外父构造器、静态初始化时机、生成构造器和 record/enum 生命周期未证明时继续阻断。

已证明没有正常返回的仓内调用、构造或同步回调会终止当前直线继续路径；赋值与响应不能在实参/右值抛出后发生。catch 和 finally 仍保留；条件、循环、短路和 finally 覆盖需要未实现的出口合流语义时保留 critical gap。同步回调仅在形参实际调用处展开，保存回调不执行；集合 forEach 方法引用按参数数量绑定。已知 Executor 类型将提交、拒绝和候选后台阶段分别记录；接口及线程池声明类型均不能证明实际调度和拒绝策略，未证明时保留 EXECUTOR_SCHEDULING_UNRESOLVED；直线后续动作与正常返回受 accepted 条件约束，图中保留该条件。条件/循环提交的继续路径合并、拒绝的 catch 映射尚不能证明时阻断。动态派发、反射、复杂泛型、未知外部库、递归和预算耗尽不能宣称完整。

JPA 支持直接或源码可追踪的泛型仓储、绑定到 JPA 的显式 Table/Column，以及源码实现的适配层；自定义同名注解不能证明映射。当前固定 API 版本为 spring-data-jpa 3.3.0、querydsl-jpa 5.1.0。从 API 所属源码模块的最近 Maven POM 解析直接依赖、本地父 POM、属性及 dependencyManagement；无关模块不参与版本证明。外部 BOM、激活 profile、其他版本、自定义物理命名、未解析 schema 和动态查询保留缺口。QueryDSL 支持可绑定 EntityPathBase 的 update/delete、set/where/execute；条件字段必须绑定实体和生成路径，保留 where、赋值和行数关联。默认命名仅接受下述补证。事务注解只构成声明证据；代理/容器激活、传播及回滚尚不能证明时产生 TRANSACTION_ACTIVATION_UNRESOLVED，不能宣称已提交。普通 execute/save/send、注释 SQL、内存 Map 和 Path 构造不因名称变成存储动作。

Python 支持同文件顶层/类方法、简单接收者、if/循环、and/or 短路、条件表达式、字面量或通配符 match、内建异常的 catch 转换和结构化返回，按求值顺序检查参数。局部函数/Lambda 声明不执行函数体；不能绑定的调用、协程/await、生成器、推导式、match 守卫或结构模式、动态展开、未证明装饰器、自定义异常匹配、try-else、覆盖结果的 finally 和上下文管理器保留缺口。仅在导入类型与字面对象可证明时识别 sqlite3/SQLAlchemy SQL、Redis、文件 open 和 mypy_boto3_s3.S3Client 的 Bucket/Key。SQLAlchemy 要求 DeclarativeBase 模型的显式 __tablename__，query 构造不记 IO，支持直接 query(Model).all/first/one/count。

TypeScript/JavaScript 与 Go 使用静态 tree-sitter 适配器，支持唯一同文件委托、有界语法的 if/循环/switch、短路、返回及抛出；JavaScript catch 记录转换结果。Prisma 只接受已导入且唯一绑定 PrismaClient 的调用和显式 @@map 表名；Go GORM 要求导入的 DB 类型、已绑定实体及字面 TableName 方法。无法证明的派发、fallthrough、异步/defer、复杂控制或外部契约保留缺口。不会把 model 名猜成物理表名。

外部 HTTP 仅识别可绑定的 requests/httpx、全局 fetch、Go net/http 字面 URL，或具有导入、字面客户端名及映射的 Java Feign。目标名和调用位置来自源码；只证明调用尝试，不证明远端送达或业务成功。动态目标、遮蔽绑定和未知客户端契约保留缺口。

SQL 字面量只支持明确单语句对象，不支持 CTE、子查询、逗号连接和引号对象名；字符串值中的 SQL 词不构成表名。Java 对绑定 JdbcTemplate/Statement、Jedis/StringRedisTemplate 采用同一字面规则。不能解析时报告 PERSISTENCE_OBJECT_UNRESOLVED。

## 有证据的误判说明

analysis 可增量提交 resolutions；无需回抄机器事实。每项 finding 使用 CODE|fact_id，evidence 使用本次冻结的完整来源对象，path 是下节所述可达路径，controls 必须精确为 [entry_id, ...目标 conditions] 且非空，unknowns=[]，explanation 写明确说明。仅接受适配器已证明的三类：OUTCOME_UNRESOLVED + normal_completion（入口 void 正常结束）；PERSISTENCE_OBJECT_UNRESOLVED + non_persistence（纯内存/路径构造或已证明任务提交）；BRANCH_LINE_UNRESOLVED + non_business_decision（短路连接符或三元表达式）。说明随结果保存到 manifest，并在文档中标出正常完成、误判或非业务决策行。此通道不删除真实分支，不免除未知 IO；真实缺口仍需下面的可验证补证，不能用空 unknowns 伪造解决。

仅有 Executor/TaskExecutor 接口不能证明延后执行，它们允许同步调用任务；未绑定实现时产生 EXECUTOR_SCHEDULING_UNRESOLVED。任务阶段在清单后段展示是阶段分隔，不证明任务启动晚于入口返回；实际并发交错仍不在静态证明范围。

## 补证与重新冻结

只有冻结 gap 的 `disposition=fact_rebuild_required` 且适配器声明支持的语义才能提交
`kind=evidence_request`；`agent_assessable` gap 必须由 business_flow assessment 处理，
不能通过 typed request 改写事实。读取 biz-flow.evidence-request schema。请求绑定当前
run/task/entry/source/facts_hash、finding/target、源码证明、调用 path、controls 和 binding。

按冻结事实构造 path：末项为 target_id；从目标的 context_id 沿 calls 的 details.parent_context 向入口回溯，将每次调用的 fact_id 依次前置。目标本身是调用时不重复加入。controls 必须精确等于目标的 conditions（包括顺序）；sources 使用冻结的完整来源证明对象，并包含目标的全部 evidence_refs 及下述额外证明。不能用任意合法 ID、行号或自行拼出的声明替代这条调用上下文链。

binding 的 classification 只接受下表字面值，其余字段由相应源码声明证明。parameter_types 使用全限定类型并保持签名顺序，空数组只用于表中明确列出的类型。

| 请求 type | classification | binding 与额外证明 |
| --- | --- | --- |
| branch_classification | constant_true / constant_false | declaration_id 等于目标首个来源的声明；parameter_types=[]。目标必须是对应常量 if，不能把任意条件判为常量。 |
| call_binding / callback_binding | spring_primary | declaration_id 为候选方法完整身份；receiver_type 为该实现的全限定类型；parameter_types 为声明签名。sources 还须包含候选方法和实现类型声明。 |
| behavior_classification | java_se17_path_construction | declaration_id 为 java.nio.file.Path.of(java.lang.String,java.lang.String[]) 或 java.nio.file.Paths.get(java.lang.String,java.lang.String[])；receiver_type 为对应 JDK 类型；parameter_types=["java.lang.String","java.lang.String[]"]。 |
| resource_mapping | jpa_standard_default_table / jpa_standard_default_columns | declaration_id 和 receiver_type 均为已绑定实体的全限定名；parameter_types=[]。sources 还须包含实体及 declaration_id=jpa-naming-configuration 的配置证明。已有显式 JPA Table 使用后者。 |
| outcome_fact | caught_error | declaration_id 等于抛出目标首个来源的声明；receiver_type 为已证明的 java.lang 异常类型；parameter_types=[]。sources 还须包含对应 catch 控制证明。 |

没有额外约束的字段仍必须满足 schema；语法合法不表示语义通过。若冻结候选证据不足以取得准确声明、签名或来源证明，保留具体缺口，不猜测 binding。

当前可验证的补证范围：

- branch_classification：if 的 AST 常量 true/false。
- call_binding / callback_binding：多实现调用或方法引用中，由已导入的 Spring Primary 与 Service/Component 声明证明的唯一实现。引用调用、候选方法和类型声明，准确匹配接收者与全限定签名。
- behavior_classification：JDK 17 API 配置中的 Path.of/Paths.get 字符串重载只构造路径，不执行文件持久化。
- resource_mapping：直接或源码泛型继承的 JPA 实体，由唯一 properties 配置同时明确 Standard physical strategy 与 JpaCompliant implicit strategy，且没有 schema/其他配置冲突，以 jpa_standard_default_table 重建默认表名及字段；已有显式 JPA Table 时，以 jpa_standard_default_columns 补齐默认列。不能提交任意表名或列名替换。
- outcome_fact：源码显式抛出的 JDK IllegalArgumentException/IllegalStateException/RuntimeException，由唯一、最近的可证明兼容 catch 捕获；必须引用抛出和 catch 控制证明，不把内部错误写成对外失败。

同一类型的其他语义仍拒绝，保留原缺口；不允许用合法行号、代理身份、空 unknowns 或文字“已解决”放行。签名/路径/控制不匹配、未证明的配置、异常类型遮蔽和无进展请求均拒绝。

CLI 从相同提交重新验证并重建，事实变化才创建 B；A 标记 superseded，B 记录 supersedes_run_id，原包不改。同源与分类未变时不再请求分类或执行方式授权，但必须真实重新执行 B 的全部任务。旧结果与回执不能完成 B：事实被重建即属于“可达源码内容与已验收基线不一致”的退化情形，不在增量复用范围内。重复目标或无变化停止重开。check、每次 verify 和 accept 都核验绑定提交的基础事实、已保存补证、最终事实、结果和文档摘要。同 target/fingerprint/adapter 的基础事实可复用带校验摘要的缓存；有补证时仍逐批验证并重放适配器。不能把旧清单和代理事实取并集。

关键未决只定位受影响入口；collect 对运行范围实行全覆盖和一次写入，范围内任一入口失败不生成该运行的最终文档，也不推进基线。可用 module 范围准备独立运行；局部验收不能推进整个项目的基线。新任务包的入口按 analysis-policy.md 的增量顺序判定：先用 review-changes 与 comparison.impact 确认影响范围，对 undetermined/范围外变化读取实际 diff 做影响判定；只有确认无影响且全部受控沿用前提满足的入口才可在当前任务核对绑定后沿用上次已验收分析，其余入口重新分析；check、两次 verify 和 accept 仍对最终文档完整执行。同一包可用 prepare --resume 复用校验通过的结果、原始回执及独立复核，缺复核时完成待复核项，仅重派待分析入口，最终 collect 必须提交完整范围。任务包绑定 version_input_hash，分析期间修改版本锁会拒绝；accept 写入合法基线后保存 accepted_version_hash，后续 check/verify 仍独立核验。报告阶段一疑点、阶段二 gaps、待验证请求、交互覆盖与复核、按影响沿用与重新分析的入口数及依据、最终验证结果及实际渲染范围。当前 6.11.0 的 CLI 不自动复用，`comparison.reuse` 为 `none`，每个入口仍需当前 run 的新结果、新回执和独立复核。

空控制分支仍保留真实条件和终止结果。内嵌 Mermaid 生成后使用 biz-flow 的 `check` 和 `verify` 检查全量渲染及几何报告。缺少可用渲染器、缺图或几何失败都暂停发布，并按阅读层指引定位模块和图。见 [presentation.md](presentation.md)。

## 逐入口分诊

prepare/resume 返回 behavior_report 权威指针和选中模块摘要；报告绑定 target、fingerprint、adapter、package_hash 和 sources_hash，列出每入口状态、完整 gap、确定性 `gap_groups`、调用绑定、冻结来源和依赖配置。`blocked` 定位已提交的关键未决；`analysis_required` 和零 gap 均不表示验收成功。`review_required_entry_ids` 对应同包保留的有效结果和回执，须进行独立复核，不因缺复核重新分析；`reusable_entry_ids` 才是完整复用范围。报告位于核心共享工件目录，不在业务仓新增过程 JSON。

必须按接收者、完整声明签名、依赖版本、配置、来源、controls 和路径核对补证语义；CALL_CONTRACT_UNSUPPORTED 可包含已实现的 Path 构造补证，不能整类判断可修复性。只有与已实现语义精确匹配时才实际取证并提交 evidence_request；缺证或未实现时保留阻塞，修复 adapter 后重建并重新分析全部必需任务，不空转最终注解任务。

异步拒绝的 possible_handlers 只投影 schema 允许的 branch_id/handlers；内部异常类型绑定不泄漏到该字段。结构验证通过不证明拒绝异常已匹配或传播，原 critical gap 继续阻断。Windows 快照创建、枚举、读取、哈希及删除使用扩展路径；Git 参数保留普通本地路径。内部 symlink/junction 在读取前拒绝，删除沿用 shutil.rmtree 的平台保护，不手写递归删除。
