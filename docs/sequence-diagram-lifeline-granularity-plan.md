# sequence-diagram-generator 生命线粒度与资源命名规则修改方案

## 1. 状态与范围

- 文档状态：已实施（本地验证通过；未提交、未推送）。本次修改共享规范、领域文案、运行时结构化校验、Python API 生成器与回归测试；未修改任何线上画板。
- 规范归属：共享时序图规范唯一维护于 `skills/sequence-diagram-generator/`；`biz-flow-doc-generator`、`python-api-test-generator` 的 `references/diagram-conventions.md` 由 `scripts/sync_sequence_conventions.py` 生成，不手工维护副本。
- 规则必须保持通用：只用「交互边界、资源、消息、动作、证据」这些结构概念，不写任何项目名、服务名、表名、topic、业务角色或固定图数，不要求自然语言种类、中文、英文、标点或固定措辞。示例只使用中性占位符（如 `<service>`、`<resource>`）。
- 领域 Skill 可以比共享规则更严格（例如只允许某些边界类别、要求某种文档语言）；不得放宽本方案的生命线粒度和消息资源命名规则。
- 当前工作区有大量未提交的并行修改，实施时只对目标段落做局部编辑，不得 reset、checkout、stash 或 clean。

## 2. 问题定义

### 2.1 共享规范与领域规范直接矛盾

- [diagram-conventions.md](../skills/sequence-diagram-generator/references/diagram-conventions.md#L70-L110) 的 `### Lifeline selection and granularity` 明确允许 **resource-level lifelines**：`database` 下允许 table、view、materialized view、shard；`middleware` 下允许 topic、queue、partition、consumer group、cache key、lock、counter；`storage` 下允许 bucket、prefix；`executor` 下允许 thread pool、job handler、batch step 等。同段还写「Never place a database instance beside its tables, an MQ cluster beside its topic」以及「keep the layer where the message actually arrives」，实际是在鼓励画到资源级。
- [biz-flow-doc-generator/SKILL.md](../skills/biz-flow-doc-generator/SKILL.md#L325-L347) 却规定生命线只能是调用方、参与微服务、外部服务、中间件、数据库边界和 Kafka；明确写着物理表、视图、集合、线程池、执行器、领域服务、Repository、Controller 等永远不是生命线；数据库消息要写精确物理对象名、业务说明和动作，消息中间件消息要写具体 topic。
- [analysis-policy.md](../skills/biz-flow-doc-generator/references/analysis-policy.md#L39-L43) 和 [presentation.md](../skills/biz-flow-doc-generator/references/presentation.md#L5) 也是边界级口径，但同一个包里的 `references/diagram-conventions.md` 是共享规范同步副本，仍带资源级允许段。因此 biz-flow Skill 自身、以及使用共享规范的 python-api Skill 都会读到互相冲突的规则。

### 2.2 通用规范混入了语言与业务样例

- 共享规范在讲资源命名时写了 `table_name（中文说明）`、`（中文说明）动作` 等语言/标点绑定写法（[diagram-conventions.md](../skills/sequence-diagram-generator/references/diagram-conventions.md#L143-L149)）；[source-analysis.md](../skills/sequence-diagram-generator/references/source-analysis.md#L23-L32) 写的是「real business table name and its Chinese description」。
- 这些内容把「数据对象的描述用哪种语言、什么标点」写进了通用契约。通用规则只应要求「名称 + 可读描述 + 动作一起出现」；语言和排版风格属于领域文档或用户要求，不是共享规则的一部分。

### 2.3 现有门禁没有检查粒度或消息资源名

- `toolkit.core.sequence.validate_sequence`（[sequence.py](../src/toolkit/core/sequence.py#L294)）只检查参与者声明、角色枚举、激活与消息端点、控制流、文字布局；角色枚举里甚至仍有 `executor`、`storage`（[sequence.py](../src/toolkit/core/sequence.py#L7-L8)），没有生命线粒度规则。
- `sequence_diagram_generator` 的文档校验只覆盖结构、布局、business_language、激活等（[validation.py](../src/toolkit/sequence_diagram_generator/validation.py#L156-L186)），不区分「数据库边界」和「数据库里的表」。
- biz-flow 的校验只按结构化 `kind` 拒绝 `storage`、`executor`、`component`（[validation.py](../src/toolkit/biz_flow_doc_generator/validation.py#L67-L69)、[validation.py](../src/toolkit/biz_flow_doc_generator/validation.py#L227-L255)）；把一张表标成 `kind: database` 就能通过。
- `python-api-test-generator` 生成的接口时序图会把数据控制资源（`source/resource`）直接当作 `database` 生命线的显示名（[api_render.py](../src/toolkit/python_api_test_generator/api_render.py#L368-L372)），消息文案只有「准备本次测试数据」「查询待校验数据」「退出时清理本次数据」（[api_render.py](../src/toolkit/python_api_test_generator/api_render.py#L374-L418)），既没有边界级生命线，也没有在消息上写出具体资源。这条生成路径也要纳入对齐范围。

## 3. 目标规则（规范要点）

以下规则是共享契约的语义，不包含任何业务名、项目名、语言或固定措辞。

### R1 生命线是交互边界，不是边界内部的资源

生命线是能够发起或接收消息、并具有证据支撑的执行/状态时段的独立交互边界。画边界，不画边界里面的表、topic、key、线程或对象。

### R2 允许的生命线边界类别

| 边界类别 | 生命线代表的边界 |
| --- | --- |
| 发起方（actor / caller） | 发起交互的人、外部调用方或测试发起者等独立参与方 |
| 服务（service） | 一个可部署的应用/服务边界，身份由提交内的构建、部署、模块或配置证据确定 |
| 外部系统（external） | 一个有独立证据的外部系统或外部服务边界 |
| 中间件（middleware） | 一个中间件边界（一个消息、缓存、注册、调度等中间件服务/集群/命名空间） |
| 数据库（database） | 一个独立有证据的数据库边界 |
| 存储（storage，仅当领域允许时） | 一个存储服务或命名空间边界，不是 bucket、prefix、object 或 file |

结构化角色只表达边界类别：`service` 是服务边界，`middleware` 是中间件边界，`database` 是数据库边界，`storage` 是存储边界，`external` 是外部系统边界，`actor`/`caller` 是发起边界。`executor` 不再表示生命线角色：线程池、执行器、任务链属于其所属服务的执行时段，不应单独成为生命线。若为了读取历史运行而保留枚举值，也只能作为兼容字段，新生成的图不得再使用它。

### R3 永远不是生命线的对象

- 存储内部对象：表、视图、物化视图、集合、索引、分片、分区、序列等。
- 中间件内部资源：topic、queue、consumer group、partition、cache key、锁、计数器等。
- 存储资源：bucket、prefix、object、file 等。
- 服务内部执行单元：线程、线程池、executor、任务链、定时任务 handler、批处理 step、补偿/重试任务等。
- 代码级或逻辑构件：类、接口、方法、函数、模块、DTO、实体、领域对象、Repository、Mapper、DAO、Controller、Handler、SDK 包装器、适配器等。
- 没有独立证据证明交互边界的内部组件或后台基础设施。

### R4 粒度规则

- 一个边界一条生命线；不要为同一个边界的每个资源各建一条生命线。
- 不要把边界和它的内部资源画成两条生命线（例如数据库和表、中间件和 topic、存储和 bucket）。
- 同一类别可以有多条生命线，但只有当每条都是独立有证据的边界时（例如两个独立数据库、两个独立外部系统）；不能因为同一数据库里有多张表就画多条。
- 生命线标签写边界身份（必要时带可读说明），不写具体资源名来代替边界名。
- 证据不足以判断是边界还是内部资源时，不猜测、不新建生命线；记录未决并阻断受影响交付。
- 不因「没有可见交互」而创建背景基础设施生命线。

### R5 具体资源名、描述和动作写在消息上

- 消息与数据库、中间件、存储等资源型边界交互时，消息 caption 必须写出**该边界的资源级精确标识**、**该资源的可读描述**和**动作**。资源层级由边界本身决定：数据库写物理对象（表、视图、集合等，按实际证据）；中间件写具体 topic、queue、key、锁等被寻址资源；存储写具体 bucket、prefix、object、file；外部 HTTP 契约写完整方法加路径（或等价契约身份）。
- 资源名必须出现在真正发生该交互的那条消息上；不能只放在生命线标签、note、控制框、图例、矩阵、其他消息或说明文档里。
- 名称、描述和动作一起构成该消息的语义，折行时不得拆开标识符、描述或它们的绑定关系；只在语义边界折行。
- 一条消息只表达一个语义。一条消息不能写成「发送消息」「访问数据库」「准备数据」这类不含具体资源名的泛化动作。
- 资源名必须来自证据。拿不到具体资源时，记录缺口并阻断受影响交付，不能虚构名称或用泛化词代替。
- 名称与描述使用文档/用户的语言；共享契约不要求中文、英文或任何特定自然语言，也不规定括号、标点或固定句式。
- 同一资源在图上多处出现时保持同一标识与一致的描述。

### R6 证据与失败行为

边界身份、资源标识、描述和动作都要绑定可核对的来源证据。无法证明边界身份或具体资源时，不能为了通过门禁补一条虚构生命线或编造资源名；按所在领域的未决/阻断规则停止交付。领域可以增加更严格的证据或语言要求，但不能允许资源级生命线。

## 4. 共享规范文本草案

建议把 [diagram-conventions.md](../skills/sequence-diagram-generator/references/diagram-conventions.md#L70-L110) 的 `### Lifeline selection and granularity` 整段替换为下面的边界级契约（英文原文，保持通用、无业务名、无语言绑定）；实际措辞可评审调整。

```markdown
### Lifeline selection and granularity

A lifeline is an interaction boundary: an independently evidenced participant
that sends or receives messages and owns an execution or state span. Draw the
boundary, not the resources inside it.

Allowed lifeline categories are the initiating actor or caller; a deployable
service at its application boundary, identified from committed build,
deployment, module or configuration evidence; an external system or service
boundary; a middleware boundary; a database boundary; and, only when the domain
admits it, a storage boundary. One boundary is one lifeline.

Never draw a resource inside a boundary as a lifeline. This includes tables,
views, materialized views, collections, indexes, shards, partitions and other
objects inside a store; topics, queues, consumer groups, partitions, cache keys,
locks, counters and other resources inside a middleware boundary; buckets,
prefixes, objects and files inside a storage boundary; thread pools, executors,
task chains, jobs, handlers, batch steps and other execution units inside a
service; and classes, interfaces, methods, functions, modules, DTOs, entities,
repositories, mappers, controllers, handlers, SDK wrappers or other code-level
constructs. Do not create a lifeline for every resource of one boundary, and
never draw a boundary and its resource as two lifelines. Multiple lifelines of
the same category are allowed only when each is a separately evidenced
boundary. If the evidence does not establish a boundary, do not invent one:
record the unresolved fact and stop the affected delivery. Background
infrastructure that neither sends nor receives an evidenced message is not a
lifeline.

Structured roles name boundary categories: `service`, `middleware`, `database`,
`storage`, `external`, `actor` and `caller`. `executor` is not a lifeline role;
keep execution inside the service that owns it. A consuming domain may narrow
the allowed categories and add evidence or wording rules; it may not allow a
resource-level lifeline.

### Resource identity on messages

When a message interacts with a technical boundary, its caption must identify
the concrete resource at that boundary's own resource level, a human-readable
description of that resource, and the action. Use the level the boundary
exposes: for a database, the exact physical object; for middleware, the concrete
topic, queue, key, lock or other addressed resource; for storage, the concrete
bucket, prefix, object or file; for an external contract, the complete endpoint
or equivalent contract identity where applicable. The resource name and its
description belong with the action on that message itself; a note, control
frame, legend, matrix row, another message or the lifeline label does not
substitute. Keep the name and its description together and wrap only at
semantic boundaries. One message carries one semantic. Do not invent a resource
name; when the concrete resource is not proved, record the gap and stop instead
of using a generic word for the boundary. Names and descriptions follow the
language of the document or the user; this contract requires no particular
natural language, punctuation or wording pattern. Use the same resource identity
consistently wherever it appears.
```

同时修改同一文件的相关段落：

- [diagram-conventions.md](../skills/sequence-diagram-generator/references/diagram-conventions.md#L63-L68)：把角色定义改为边界类别，明确 `executor` 不是生命线角色。
- 同文件 [L114-L115](../skills/sequence-diagram-generator/references/diagram-conventions.md#L114-L115)：把「Name participants by business role ... and name data objects by their real business table names」改为「生命线按边界身份命名；具体数据对象名写在对应消息上」。
- 同文件 [L143-L149](../skills/sequence-diagram-generator/references/diagram-conventions.md#L143-L149)：把「table_name（中文说明）」等语言/标点示例改成语言无关的「resource name and its description」，并说明该折行规则针对消息 caption。
- 同文件 [L406-L425](../skills/sequence-diagram-generator/references/diagram-conventions.md#L406-L425) 的 Acceptance：把生命线边界与消息资源命名列入共享验收范围。
- 改写 [L107-L110](../skills/sequence-diagram-generator/references/diagram-conventions.md#L107-L110)：该段已写「domain may impose a narrower participant set」「does not promote a class, table, thread or helper into a lifeline」，与上方的资源级允许表相互矛盾。保留「领域只可更窄、更严」，删除「does not promote ...」这种与上文冲突的补充，改为与本方案的 R2、R3 一致的边界类别表述。

## 5. 修改文件清单

| 文件 | 位置 | 修改 |
| --- | --- | --- |
| `skills/sequence-diagram-generator/references/diagram-conventions.md` | L70-L110 | 用第 4 节草案替换资源级允许段，删除 Resource-level candidates 表格和「数据库旁不画表、MQ 旁不画 topic」等反向鼓励措辞 |
| 同上 | L63-L68、L114-L115、L143-L149、L406-L425 | 统一角色为边界类别；生命线名与消息资源名分离；去语言绑定；验收范围补粒度与资源命名 |
| `skills/sequence-diagram-generator/SKILL.md` | L45-L54 或 L66-L70 之后 | 加一段简短强约束：生命线只画交互边界；表/视图/集合/topic/queue/key/lock/bucket/线程池/executor/handler 等不是生命线；资源名、描述、动作写在消息上；指向共享规范 |
| `skills/sequence-diagram-generator/agents/openai.yaml` | `default_prompt` | 补同一句边界级规则，保持默认提示词与 SKILL/参考一致 |
| `skills/sequence-diagram-generator/references/source-analysis.md` | L23-L32 | 改写 participant 命名与数据对象命名：participant 是边界；资源名和描述放消息；删去「Chinese description」等语言要求 |
| `skills/sequence-diagram-generator/references/verification.md` | L20 附近、L87 的 Certification scope | 验收清单增加：生命线是否全为允许的边界类别、是否存在资源/执行单元/代码构件生命线、技术边界消息是否写出具体资源+描述+动作；缺失资源证据必须未决而非通过 |
| `skills/sequence-diagram-generator/references/online-whiteboard.md` | L177-L190 的 Business-language gate 附近 | 说明原生画板沿用同一规则，不另立规则；若新增 native 规则，与文档规则同名同义 |
| `skills/biz-flow-doc-generator/SKILL.md`、`references/analysis-policy.md`、`presentation.md`、`verification.md`、`agents/openai.yaml` | SKILL L325-L355；analysis-policy L39-L43；presentation L5、L15；verification L118-L120；openai L139-L147 | 保留其边界级、更严格的领域要求；删掉与自身校验冲突的 `storage`/`executor` 生命线措辞（presentation L15、verification L118）；避免重复定义共享规则，改为引用共享规范并只写领域增量。其文档语言要求属于领域约束，不写回通用 Skill |
| `skills/python-api-test-generator` | 同步副本由脚本更新 | 不手改 `references/diagram-conventions.md`；检查 Skill 文案是否需要同步引用新的共享规则 |
| `src/toolkit/python_api_test_generator/api_render.py` | L368-L418 | 数据控制资源不得作为 database 生命线标签；生命线按证据命名数据边界，消息 caption 写具体资源、描述和动作。需要的边界身份来自环境/数据源配置，不从资源名反推 |
| 生成的副本与载荷 | `skills/biz-flow-doc-generator/references/diagram-conventions.md`、`skills/python-api-test-generator/references/diagram-conventions.md`、`npm/skills/**` | 只通过 `scripts/sync_sequence_conventions.py` 与 `scripts/release.py` 生成，不手工编辑 |

## 6. 机器门禁与实施顺序

### 6.1 先做规范（P0）

1. 只修改 `skills/sequence-diagram-generator/` 的 owner 文档、SKILL 与默认提示词。
2. 运行 `python scripts/sync_sequence_conventions.py`，确认 biz-flow、python-api 副本按预期更新；运行 `--check` 确认一致。
3. 对齐 biz-flow 自身的矛盾措辞；不改变其已有的边界级硬门禁。
4. 增加防回归的文档契约测试（`src/test/test_skill_contract.py` 已有共享规范同步测试）：断言 owner 共享规范不再出现 `Resource-level candidates`/资源级允许表，且包含边界级规则；断言各消费者副本与 owner 一致；断言通用规范不含语言限定词（如「中文描述」作为硬性要求）。测试夹具只使用中性占位符。

### 6.2 再把规则变成结构化门禁（P1，推荐）

自然语言标签不能靠关键词判断（会变成语言/业务定制），因此机器门禁应读结构化字段：

- 在宿主分析结果中为每条生命线提供边界声明：名称/别名、边界类别（复用或收紧现有 role 枚举）、边界身份、证据引用；为每条触及资源型边界的消息提供资源记录：资源标识、可读描述、动作、证据引用。
- 新增校验（名称示例）：`document.lifeline_boundary`（只允许边界类别，拒绝 `executor`/资源级类别）、`document.message_resource`（资源型边界的消息必须有具体资源标识、描述和动作）；原生报告对应 `native.lifeline_boundary`、`native.message_resource`，从 Mermaid 期望结构与原生节点两侧核对。
- 结构化门禁只做可判定的完整性/枚举/一致性检查；是否为真正边界、资源名是否真实由证据评审负责，不能靠字符串猜测替代。
- 若要修改宿主协议/模型 schema：按仓库规则提升 `SCHEMA_VERSION` 与 `skill_version`，用 `scripts/generate_sequence_contracts.py` 重新生成 `src/toolkit/core/sequence-contracts.json`，更新 `src/toolkit/core/schema.py` 与宿主交接说明，不得只改 schema JSON。
- 更新 `python-api` 生成器后，补齐它的接口图生成测试与示例产物（按仓库现有生成流程），并确认业务渲染与场景渲染路径不受影响。

### 6.3 回归用例（全部使用中性合成名称）

| 用例 | 预期 |
| --- | --- |
| 允许的调用方、服务、外部系统、中间件、数据库边界生命线 | 通过 |
| 把表/视图/集合声明为 database 生命线 | 失败：资源级生命线 |
| 把 topic/queue/cache key 声明为 middleware 生命线 | 失败：资源级生命线 |
| 把线程池/executor/job handler 声明为生命线 | 失败：执行单元不是生命线 |
| 一个数据库边界、多条消息分别访问不同物理对象 | 通过，前提是每条消息都带具体对象名、描述和动作 |
| 数据库边界消息缺少对象名，或只有「访问数据库」式泛化词 | 失败：消息资源名缺失 |
| 数据库消息有对象名但缺可读描述或缺动作 | 失败：资源描述/动作缺失 |
| 两个独立有证据的数据库边界 | 通过：允许两条 database 生命线 |
| 同一数据库拆成多条表生命线 | 失败：一个边界只能一条生命线 |
| 资源证据不足、无法确认边界身份 | 未决/阻断，不通过 |
| 领域额外要求更窄的类别或更严格的证据 | 允许 |
| 领域试图放宽为资源级生命线 | 失败：领域不得放宽共享粒度规则 |

### 6.4 验证命令

只改 Skill 文案时：

```text
python scripts/sync_sequence_conventions.py
python scripts/sync_sequence_conventions.py --check
python scripts/check_skill_update.py
```

涉及 `src/toolkit`、schema 或生成器时，按仓库规则追加：

```text
python -m pytest -q
python -m compileall -q src/toolkit src/test
git diff --check
```

发布载荷由 `scripts/release.py` 重建；不手工修改 `npm/` 下 Skill 副本，不推送代码。

## 7. 兼容性与不在范围

- 已有已验收运行、历史图、历史文档不自动改写；新规则适用于新的生成、校验与验收。若要对既有图重新验收，应通过新的运行/明确的迁移流程，不原地改历史证据。
- 本方案不授权、也不包含对线上画板的读写或重画。
- 不把领域特有的语言（例如中文描述）和业务示例写进通用 Skill；这些只能作为领域增量存在。
- 不新增动态插件、运行时提示词发现或外部依赖；所有规则由现有 Skill 参考与静态校验承载。
- 若 P1 的结构化字段需要改宿主协议，必须单独评审版本兼容；P0 的规范与文档测试不依赖该字段。

## 8. 完成判定

- `sequence-diagram-generator` 的共享规范不再允许任何资源级生命线，也没有「数据库旁不画表」式的反向鼓励；通用文本不含语言/业务定制。
- `biz-flow-doc-generator`、`python-api-test-generator` 的同步副本由脚本生成且通过 `--check`；biz-flow 内部不再有 storage/executor 生命线措辞与其校验冲突。
- 通用 Skill 的 SKILL、默认提示词、source-analysis、verification、online-whiteboard 都指向同一规则且不互相矛盾。
- `python-api` 接口时序图不再把数据控制资源当数据库生命线；消息包含具体资源、描述和动作。
- 第 6.3 节回归用例全部通过；只做 P0 时明确记录运行时门禁尚未实现，不把文档修改报告为已执行门禁。

## 9. 实施记录

- 实施范围：P0 规范与文档契约已落地；P1 结构化门禁与 Python API 生成器已对齐，按本方案完成本地实施。
- 共享规范：`skills/sequence-diagram-generator/` 的 owner 规范、SKILL、默认提示词、source-analysis、verification、online-whiteboard 与 host-handoff 已统一为边界级生命线；`biz-flow-doc-generator` 与 `python-api-test-generator` 的共享规范副本由 `scripts/sync_sequence_conventions.py` 生成并通过 `--check`。
- 运行时结构：新增 `toolkit.core.lifeline`；时序范围新增 `BoundaryDeclaration`、`MessageResource`、`ScopeAnalysis.boundaries`、`SemanticAnnotations.proposed_boundaries` 与步骤资源字段。宿主收集校验边界声明和资源消息；`FlowValidator` 输出 `model.lifeline_boundary`、`model.message_resource`、`document.lifeline_boundary`、`document.message_resource`；原生报告支持 `boundary_roles`/`message_resources` 并输出 `native.lifeline_boundary`、`native.message_resource`。业务流结构化声明与交互已接入同一共享边界规则并保留领域更严的中文/证据要求。
- 版本：sequence `SKILL_VERSION=6.1.0`、`SCHEMA_VERSION=9`；`SEQUENCE_SCHEMA_VERSION=9`；`src/toolkit/core/sequence-contracts.json` 已通过 `scripts/generate_sequence_contracts.py` 重建；示例版本锁已同步。
- Python API：`api_render.render_endpoint_diagram` 按环境数据源配置生成边界级生命线（同一 source 一条边界），消息 caption 带具体资源标识、描述和动作；`component_controls` 接受可选 `label`/`boundary`/资源 `description`；生成、检查与复核调用点传递同一份静态数据源登记，不解析凭据或连接数据库。
- 回归：新增时序、业务流、Python API 的中性名称测试；测试夹具仅在内存中补充结构化声明，不改录制事实文件或历史运行。
- 验证：`python scripts/sync_sequence_conventions.py --check`、`python scripts/check_skill_update.py`、`python -m pytest -q`、`python -m compileall -q src/toolkit src/test`、`git diff --check` 通过；领域测试按目录运行（全量跨目录收集存在既有的同名测试模块冲突）。
- 交付边界：未执行 git commit/push、未发布 npm/wheel 载荷、未读写或重画线上画板。
