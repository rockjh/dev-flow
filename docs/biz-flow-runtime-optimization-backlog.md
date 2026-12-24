# biz-flow 运行时优化问题与修复建议

状态：已实施，验收收口完成
整理日期：2026-10-29
适用范围：`D:\code\dev-flow` 的 `biz-flow-doc-generator` 与 `sequence-diagram-generator` Skill、共享时序图规范、devflow runtime 与静态适配器
基线契约：devflow 9.2.1、biz-flow Skill 6.0.0、sequence-diagram Skill 4.1.0、biz-flow schema 7、宿主协议 5.0、adapter 6.0.0
实跑证据项目：`D:\code\sd\mno\mno-rcp`，target `b4d30b615d863cd2333e2dd08bbaa6f79d5b135a`
最终验收运行：`23c526cde18e44bfb7d2318f21dcd7f8`

## 1. 文档目的

本文把 `mno-rcp` 全量业务流生成过程中实际遇到的问题、根因和修复建议沉淀为可评审的 backlog，重点回答三个问题：

1. 修复是否会改变 Skill 的两阶段流程；
2. 修复是否按通用 Skill 设计，而不是把 `mno-rcp` 的项目细节写进 core；
3. 修复是否坚持“Agent 为分析基准、Skill 只做约束与验收”。

本文不记录已实施结论，也不替代 `biz-flow-agent-first-remediation.md`、`biz-flow-platform-contract-coverage.md` 等既有方案；它只列本轮运行时暴露的增量问题。

## 2. 结论摘要

- 两阶段主流程（`init → discover → check entries → 用户确认 → prepare → collect → check → verify×2 → accept`）不需要改变；“用户确认”是总览确认标记，不新增 `confirm` 命令。
- 大部分问题是工具、可观测性和证据契约问题，不是流程问题。
- 本 backlog 先处理可复现的契约问题：统一 `content_hash` 的固定提交片段口径、结构化 inspect 错误和 layout gate 绑定，并通过 adapter 版本断代；run 级 proof 池、ID-only 结果引用和未复现的快照闭包问题暂不实施。
- layout 验证已经是 Skill 的交付门禁；本 backlog 将同一 `verify-layout.mjs` 结果接入 runtime 的 `layout` gate，不把几何检查降级为可选，也不新增第二套几何算法。
- 通用性需要分层：core 只放跨语言/跨框架约束；Java/Spring/JPA/QueryDSL 细节放领域适配；`com.platform.sp`、`mno-operator` 等平台契约放项目扩展，不引入项目业务词典。
- 本轮优化清单中，有 6 项按原始表述实施会违背“Agent 为基准、Skill 为约束”，统一改写为“测量/报告/约束 + Agent 决策”，不能由 CLI 或脚本替 Agent 决定业务身份、gap 分组或分类。
- 生命线严格限制为调用方、真实业务微服务、外部服务、消息队列、Redis 和 xxl-job；表、线程池、内部任务、Controller、Application、领域类、Repository、Mapper、SDK 包装器和普通函数都不建立生命线。表名及业务含义写在服务发出的查询/写入连线（必要时为服务自调用）和矩阵中，线程池通过异步时序表达。业务时序图禁止 `Note`，前提、转换、分支、异步交接和未确认完成都必须用真实消息、控制结构、子流程或矩阵表达。

本次修订的实施基准：proof 哈希、layout 报告、错误结构和生命线/No-Note 规则必须有唯一实现入口与可执行门禁；旧运行、旧回执和既有业务资产不静默迁移；没有复现证据的性能或快照问题只保留为观察项；宿主能力不足时允许明确授权的串行实施。

## 3. 本轮实跑指标

| 指标 | 结果 |
| --- | ---: |
| 业务入口 | 157 |
| 排除入口 | 7 |
| 未解析入口 | 0 |
| 业务模块 | 11 |
| 单入口最大 gap | 223 |
| 单入口最大 facts.sources | 891 |
| 单入口最大输入包 | 约 1.3 MB |
| 最终 submission | 约 3.9 MB |
| 最终 manifest | 约 16.6 MB |
| 最终任务包 | 约 11.4 MB |
| collect / verify 单轮耗时 | 约 1.5 小时（Windows，本地 MySQL 无关） |
| 157 张图的排版检查 | 11/11 模块通过 |
| 首次 collect 哈希不匹配 | 2590 条 `BUSINESS_SOURCE_HASH_MISMATCH` |
| 会话期间 HEAD 变化 | `b4d30b` → `9e7ad6a9` → `7ecca857` → `c15a0743` |

最终产物与报告：

- 总览：`D:\code\sd\mno\mno-rcp\docs\biz-flow\业务流程覆盖总览.md`
- 模块文档：`D:\code\sd\mno\mno-rcp\docs\biz-flow\00-公共运营支撑.md` ～ `10-用量统计与套餐运营数据.md`
- 版本锁：`D:\code\sd\mno\mno-rcp\docs\biz-flow\biz-flow-doc-generator-version.json`
- manifest：`C:\Users\306533\.local\state\devflow\artifacts\biz-flow\23c526cde18e44bfb7d2318f21dcd7f8.json`
- check：`...\23c526cde18e44bfb7d2318f21dcd7f8.check.json`
- verify：`...\23c526cde18e44bfb7d2318f21dcd7f8.verify.json`
- layout：`...\23c526cde18e44bfb7d2318f21dcd7f8-layout\<模块>\layout-report.json`

## 4. 问题与修复建议清单

严重度定义：

- **P0**：直接导致整轮失败或需要数小时人工补救；
- **P1**：显著增加耗时、体积或排障成本；
- **P2**：影响体验、可维护性或通用性，但不阻塞交付。

### BF-OPT-01：`facts.sources.content_hash` 与 `collect` 重算口径不一致

| 项 | 内容 |
| --- | --- |
| 严重度 | P0 |
| 本轮证据 | 首次 `collect` 报 2590 条 `BUSINESS_SOURCE_HASH_MISMATCH`；适配器用语义摘要，collect 用固定提交片段的规范化文本 SHA-256 |
| 根因 | `facts.sources` 的 `content_hash` 与业务结果 proof 的重算口径不一致；当前 collect 实际对 `splitlines()` 后的行区间用 LF 拼接，不是原始文件字节哈希 |
| 影响 | 每个入口都要重建 proof、重映射矩阵/gap/review/图内 evidence，人工数小时；首个 collect 基本不可用 |
| 修复建议 | 在 biz-flow evidence 层提供唯一 `canonical_source_fragment(text, line, end_line)`，统一使用 `sha256("\\n".join(splitlines()[line-1:end_line]).encode("utf-8"))`；`Facts.source`、`source_document`、Java/Python/Tree 适配器、`registration_assessment` 校验、`collect` 和 `business_flow.sources` 全部路由到该函数。适配器只改变生成口径，不新增第二套 proof 字段。需要保留语义摘要时只作为 adapter 内部稳定 ID 输入，不进入业务 proof 契约 |
| 流程影响 | adapter 契约升级，不改阶段 |
| 通用性 | 通用 core |
| Agent 基准评估 | 只约束证据，不替 Agent 判断，符合 |

建议 proof 口径：

```json
{
  "evidence_id": "S-...",
  "file": "relative/path.java",
  "line": 1,
  "end_line": 10,
  "declaration_id": "...",
  "content_hash": "sha256-of-canonical-committed-line-fragment"
}
```

`facts.sources`、`business_flow.sources`、注册评估的 `evidence_refs` 继续使用完整 proof 对象和同一个 `content_hash`；旧 adapter 运行在新的读取入口拒绝并重新 prepare，不做静默转换。实现必须同步递增 `ADAPTER_VERSION` 并使事实缓存失效；不改变旧运行、旧回执和旧资产字节。换行、编码、行区间、行内空白、Unicode 换行符和尾部空白规则必须写入 references 和回归测试；fixture 必须覆盖每个适配器、evidence request、注册评估和手工业务 proof。

### BF-OPT-02：`collect` 全有或全无，错误无法定位到入口

| 项 | 内容 |
| --- | --- |
| 严重度 | P0 |
| 本轮证据 | 一次失败返回数千条错误拼接字符串，无 `entry_id`/模块上下文；修正结果后不能重收，报 `COLLECT_CONFLICT_NEW_RUN_REQUIRED` |
| 根因 | collect 是 run 级原子操作；错误聚合为单个 `ValueError`；已 collected 运行的 submission_hash 被冻结 |
| 影响 | 无法只修一个入口再重试；每次调整都要新 prepare/collect，放大耗时 |
| 修复建议 | ① 在 `inspect` 中提供只读 `--validate-result`，复用 collect 的同一校验函数；② 定义带 `scope` 的结构化错误：入口错误为 `{scope:"entry",entry_id,module,code,detail}`，运行级错误为 `{scope:"run",entry_id:null,module:null,code,detail}`，保留完整错误工件路径；③ 保留当前失败提交和已有 supersede 关联，不增加普通结果的覆盖式 `--supersede` |
| 流程影响 | 可选前置不改流程；失败后按现有 retry/resume 规则继续，已收集运行仍保持不可变 |
| 通用性 | 通用 core |
| Agent 基准评估 | 增强 Agent 自检与恢复，符合 |

### BF-OPT-03：缺少面向 Agent 的输入查询与结果校验工具

| 项 | 内容 |
| --- | --- |
| 严重度 | P0 |
| 本轮证据 | 单入口输入包最大约 1.3 MB；实际临时编写 `show_facts.py`、`group_gaps.py`、`copy_sources.py`、`make_proof.py`、`validate_result.py` 才跑顺 |
| 根因 | prepare 只给整包 JSON，没有分页/摘要/校验命令；Skill 假设 Agent 能整读 |
| 影响 | 子代理上下文被大 JSON 占满，易遗漏 gap/来源；错误只能靠 collect 全量暴露 |
| 修复建议 | 静态注册一个只读 `devflow biz-flow inspect --run-id <id> [--entry <id>] [--module <name>] [--section facts|gaps|sources|results] [--offset N --limit N] [--validate-result <result-file>]`；默认返回摘要和共享 state 下的权威工件路径，分页只读取所需 section，不把整包装入输出。所有输出遵守核心 envelope、脱敏和 pointer-first，验证错误使用 BF-OPT-02 的结构化错误工件；脚本只放规范 Skill 的 `scripts/`，不在目标项目落临时文件 |
| 流程影响 | 不改主流程；`inspect --validate-result` 作为可选前置 |
| 通用性 | 通用 core |
| Agent 基准评估 | 赋能 Agent，不替 Agent 判断，符合 |

### BF-OPT-04：固定提交快照闭包（待复现观察项）

| 项 | 内容 |
| --- | --- |
| 严重度 | P2（未复现，不排期） |
| 本轮证据 | 当前 `snapshot_sources` 按 `result.files` 建立快照，`_validate_business_sources` 已拒绝不在 `result.files` 中的 proof 文件；最终 accepted run 的源码快照会在 accept 后清理，但 canonical facts 仍按固定提交重建 |
| 根因 | 尚无证据证明扫描文件集合遗漏，或适配器引用了扫描范围外文件；不能把假设当作本轮缺陷 |
| 影响 | 仅当后续 fixture 复现扫描闭包缺失时，才会导致 Agent/协调者读取固定提交快照时证据中断 |
| 修复建议 | 暂不加入 v6.0.x。先增加一个能复现“适配器 proof 文件不在扫描闭包”的 fixture；只有复现后，才在 prepare 处校验 `facts.sources.file ⊆ snapshot files`，缺失时结构化阻断并报告 scan/adapter 责任，不读取工作区或引入隐式 `git show` 回退 |
| 流程影响 | 不改 |
| 通用性 | 通用 core |
| Agent 基准评估 | 只约束证据来源，符合 |

### BF-OPT-05：参与者单行排版约束与渲染器行为不一致

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | `display_lifeline` 用 `label + name + 2` 判断单行，实际全角括号宽度是 2×2；允许的微服务、外部服务、队列、Redis 和 xxl-job 标识过长时，参与者标签折行后 Mermaid 参与者框高度不增长，`verify-layout` 报 `text_overlaps` / 与自身 rect 碰撞 |
| 根因 | 宽度公式少算括号宽度；参与者框不支持多行标签的排版测量 |
| 影响 | 为通过排版，允许的真实服务或三方组件标识可能被截断；同时把 FQCN、表名或 `IRedis` 之类实现名误当成生命线，会造成身份和业务边界失真 |
| 修复建议 | ① 将括号宽度按 4 计入预算；② 以实际浏览器测量校准预算，不先写死 34；③ 允许的生命线保留完整可证明身份，按语义边界显式折行或拆图；④ 表名改写到查询/写入连线，线程池改用异步时序；⑤ 不由 CLI 自动压缩、改写或新增生命线 |
| 流程影响 | 呈现实现修复，不改阶段 |
| 通用性 | 通用 core + 领域指导 |
| Agent 基准评估 | 约束呈现，身份选择仍归 Agent；不能由 CLI 自动改写身份 |

### BF-OPT-06：表名展示位置与生命线边界冲突

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | `mno_rcp_vehicle_project_usage_distribution_daily`（47 字符）等长表名被当成 participant 时会挤压图面；当前用户基准要求表不建立生命线 |
| 根因 | 旧规则把具体表/视图/集合列为可选生命线，导致对象身份、服务边界和排版预算混在一起 |
| 影响 | 图中出现不必要的存储参与方，或为通过排版缩短/丢失精确表名，读者无法知道服务实际查询或写入的业务对象 |
| 修复建议 | 删除表生命线规则。服务发出真实查询/写入连线（必要时使用服务自调用），连线文字写出精确表名和简短业务含义，矩阵继续保留同一对象及来源证据；长表名只在连线或矩阵中显式折行。若表查询没有独立业务边界，不新增 Note 或 participant。 |
| 流程影响 | 不改阶段，属于呈现契约澄清 |
| 通用性 | 通用阅读层规则，具体表名和业务含义仍由领域 Agent 按源码证据填写 |
| Agent 基准评估 | Agent 选择连线中的对象描述；Skill 只校验证据和覆盖，不把表自动提升为生命线 |

### BF-OPT-07：`verify-layout.mjs` 未集成进 `check`/`verify`

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | 中间轮次的 CLI `check`/`verify` 已通过时，外部 `verify-layout` 尚有失败；最终 run `23c526cde18e44bfb7d2318f21dcd7f8` 的 11 份 layout 报告均通过，但 layout 结果没有进入 CLI gate |
| 根因 | 排版检查是 Skill 外部脚本，CLI 的 `mermaid_render` gate 只验证渲染成功和结构，不验证几何碰撞 |
| 影响 | 交付前必须人工再跑 11 个模块的排版检查；失败后才回改结果、重建 run |
| 修复建议 | ① 在现有 `check`/`verify`/`accept` 中增加静态注册的 `layout` gate，调用发布载荷中与 biz-flow Skill 同步的同一 `verify-layout.mjs`，不扫描或动态发现其他脚本；② 将报告写入当前 run 的 state 目录并绑定 `run_id`、最终 Markdown 输入哈希、renderer 版本、inspector SHA-256、图数量和逐图结果；③ 复用脚本已有 renderer 缓存，验证报告 `input_sha256` 与当前文档一致，缺失、stale、缺图、渲染器不可用、几何失败均阻断；④ `check`/`verify` 输出 `layout` gate 和权威报告路径，`accept` 重新核验同一绑定，不把外部手工报告当作通过依据 |
| 流程影响 | 门禁实现补齐，不改变两阶段流程；layout 仍是交付必需门禁 |
| 通用性 | 通用 core |
| Agent 基准评估 | 约束呈现，符合 |

### BF-OPT-08：每个入口复制全量 `facts.sources`，体积与耗时放大

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | 最终 submission 约 3.9 MB、manifest 约 16.6 MB、任务包约 11.4 MB；collect/verify 每轮约 1.5 小时 |
| 根因 | `business_flow.sources` 要求完整 proof 对象，结果必须逐入口复制；每次 collect/check/verify 都会重新执行固定提交校验，当前只在单次调用内按文件缓存，尚未确认哈希读取是否是主要耗时 |
| 影响 | 大项目不可扩展；重复读取和哈希是主要耗时 |
| 修复建议 | 本轮不改 proof 结构，也不先增加新的缓存层。先记录 `committed_text` 调用次数、按文件命中率、canonical hash 次数，以及 `_canonical`、事实重建、结果校验、Mermaid 渲染和 layout 的分项耗时；只有固定 fixture 证明 proof 哈希读取仍是主要瓶颈时，才在现有按文件缓存上增加最小优化，并另立 schema 变更方案 |
| 流程影响 | 实现优化，不改阶段和 schema |
| 通用性 | 通用 core |
| Agent 基准评估 | 不替 Agent 判断，符合 |

### BF-OPT-09：大输入包缺少分页/摘要接口

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | 223 个 gap、891 条 sources 的入口，Agent 无法整读；需要分页查看 |
| 根因 | prepare 只输出完整 facts，没有 summary/paging |
| 影响 | 子代理需要自己写脚本，容易遗漏；不同 Agent 的分页方式不一致 |
| 修复建议 | 与 BF-OPT-03 合并为只读 `devflow biz-flow inspect`：默认返回摘要和权威工件路径，按 `--entry`、`--section`、`--offset/--limit` 查询；不复制或拆写新的项目状态文件 |
| 流程影响 | 不改 |
| 通用性 | 通用 core |
| Agent 基准评估 | 赋能 Agent，符合 |

### BF-OPT-10：目标提交漂移没有显式提醒

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | 会话期间 HEAD 变化 4 次；`prepare` 不带 `--commit` 报 `ENTRY_DIRECTORY_STALE`，需手工回填 overview 中的提交 |
| 根因 | `discover`/`prepare` 默认 committed HEAD，但 overview 冻结的是旧 target；缺少“pin 到 overview 提交”的提示 |
| 影响 | 长会话/并发提交时容易用错 target，或反复 stale |
| 修复建议 | ① 保留现有 `source_status.target_commit/head_commit`；② stale 时直接提示已支持的 `--commit <overview 提交>`，并在 TTY/JSON 中同时返回两个提交号；③ 不新增 `--from-overview`，避免重复的 pin 入口 |
| 流程影响 | 不改 |
| 通用性 | 通用 core |
| Agent 基准评估 | 约束快照，符合 |

### BF-OPT-11：分类调整只能手工改总览 Markdown

| 项 | 内容 |
| --- | --- |
| 严重度 | P2 |
| 本轮证据 | 将 CLI 自动 48 个控制器模块合并为 `docs/design` 的 11 个业务域，需要手写 `devflow:module` 与 `devflow:module-meta` 指令，再重新 discover |
| 根因 | 没有 mapping 输入命令；总览机器块是唯一入口 |
| 影响 | 大项目分类调整易错、不可复用、review 困难 |
| 修复建议 | 可提供 `map --file` 作为一次性导入工具；文件只作用户输入，导入后仍写入总览机器区块并重新计算确认签名，不成为第二个权威状态文件；校验入口全覆盖、单一归属和文件名安全；仍只要求一次分类确认 |
| 流程影响 | 不改主流程；改变分类输入方式，保持总览为唯一归属真相源 |
| 通用性 | 通用 core |
| Agent 基准评估 | 分类由用户确认，Agent 不替用户决定，符合 |

### BF-OPT-12：子代理回执与并行能力缺少宿主元数据

| 项 | 内容 |
| --- | --- |
| 严重度 | P2 |
| 本轮证据 | 实际最多 10 个并发，但宿主不提供每个 child 的起止时间，只能保守记录 `parallel=false`；`reclaim_state` 只能写 `unsupported` |
| 根因 | 宿主工具没有批量启动/等待/时间/回收元数据；Skill 的 receipt 契约要求真实值 |
| 影响 | 无法准确声明并行；审计信息不完整 |
| 修复建议 | ① 宿主可选提供批量启动/等待、start/end、close/reclaim 元数据；② Skill 保留 `parallel=false`/`unavailable` 的合法降级；③ 不要求 Agent 伪造时间；④ 若新增字段进入 submission/receipt，必须同步升级 host protocol，否则只作为可选宿主观察数据 |
| 流程影响 | 默认不改；宿主能力增强时按 host protocol 版本规则处理 |
| 通用性 | 通用 host adapter |
| Agent 基准评估 | 保留 Agent 编排自由，Skill 只记录事实，符合 |

### BF-OPT-13：业务文案规则与 lifeline 命名规则偏硬

| 项 | 内容 |
| --- | --- |
| 严重度 | P2 |
| 本轮证据 | `线程池`、`兜底`、`回调链` 等词在本项目业务文档中常见；FQCN、Application 类名和表名被误当成 lifeline 时，既不符合生命线范围，也会被迫缩短成不可读标识 |
| 根因 | 业务词黑名单、源码证据身份和可见生命线范围没有分开；技术声明名不应直接成为生命线名称 |
| 影响 | Agent 反复改写技术名称；图中混入实现类、表或线程池，读者无法区分业务微服务与内部实现 |
| 修复建议 | ① 保持通用黑名单，不增加项目业务词典或 allowlist；② 生命线只选择有证据的真实业务微服务、外部服务、消息队列、Redis 或 xxl-job；③ FQCN、Application 类名和表名只保留在来源证据、连线或矩阵中，线程池只通过异步时序表达；④ 在领域 reference 中说明如何选择可证明且可读的微服务/三方组件名称 |
| 流程影响 | 不改 |
| 通用性 | 黑名单保持 core；命名说明放领域 reference |
| Agent 基准评估 | 只约束文案和证据，不允许 Agent 或项目配置绕过通用规则 |

### BF-OPT-14：报告体积过大、缺少查询入口

| 项 | 内容 |
| --- | --- |
| 严重度 | P2 |
| 本轮证据 | `diagnostics.json` 约 4.6 MB、manifest 约 16.6 MB；主 Agent 难以直接消费 |
| 根因 | 报告默认全量输出，没有分页/过滤 |
| 影响 | 排障依赖外部脚本；上下文容易被大文件占满 |
| 修复建议 | 不新增第二个 report 体系，统一由 BF-OPT-03 的 `inspect` 提供 `--module/--entry` 过滤；TTY 输出 Markdown，管道输出核心 JSON envelope，`--full` 才返回完整内容 |
| 流程影响 | 不改 |
| 通用性 | 通用 core |
| Agent 基准评估 | 可观测性增强，符合 |

### BF-OPT-15：平台委托/外部契约无法展开，HTTP 入口偏浅

| 项 | 内容 |
| --- | --- |
| 严重度 | P2 |
| 本轮证据 | 大量 HTTP 入口的 `ApplicationDelegator.apply`、`com.platform.sp` 基类、`mno-operator` 能力在 facts 中是 `CALL_CONTRACT_UNSUPPORTED`，只能由 Agent 判 `boundary`，文档主要覆盖 Controller 层 |
| 根因 | 静态适配器只读源码，不展开外部 JAR/平台基座；没有契约描述包 |
| 影响 | HTTP 入口的业务流深度有限；Agent 需要手工补源码 proof 才能覆盖 Application/domain |
| 修复建议 | ① 作为领域/项目 extension 提供“平台契约描述包”（类、方法签名、模板语义），由 adapter 版本化并记录来源、版本和摘要；② 不把 `com.platform.sp` 等具体平台写进 core；③ 只把描述包作为待核对证据索引，Agent 仍负责 boundary/resolved 判断；④ 描述包缺失、过期或与 target 不匹配时保留 gap，不静默放行 |
| 流程影响 | 不改阶段；adapter 能力增强 |
| 通用性 | 领域/项目扩展，非 core |
| Agent 基准评估 | adapter 提供事实索引，Agent 判断边界，符合 |

### BF-OPT-16：生命线边界、时序表达与业务文案需要明确

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 本轮证据 | `07-运营商与APN管理.md` 中出现 `运营商APN查询（OperatorApn）`、`APN类（ApnTypeOptions）`、`RCP运（AvailableOperator）` 等带有类/用例特征的显示名；`Note right of S: 转换领域结果并补齐 APN类型展示名称` 位于外部查询返回和接口响应之间；文档还把表和授权校验缓存作为 participant 展示，矩阵中出现 `OperatorController`、`QueryAvailableOperatorApplication`、`doServe`、`IOperatorService`、`CommonResponse` 等实现名称 |
| 根因 | 现有规则没有把允许的生命线范围收紧到“调用方、真实业务微服务、外部服务、消息队列、Redis、xxl-job”，也没有禁止用 Note 代替真实时序，容易把 Controller、Application、领域类、表、线程池或内部任务直接画成生命线，或把内部动作塞进 Note |
| 修复建议 | 公共 `diagram-conventions.md` 继续维护跨领域的最小语法/排版契约，`biz-flow-doc-generator` 在自己的 Skill、默认提示词、`validation.py` 和 `documents.py` 中增加更窄的业务规则，再由同步/发布脚本生成消费者副本。biz-flow 的 `business_flow` 和 `annotations` 阅读层均禁止 `Note`；通用 sequence Skill 仍可保留 Note 语义，不把业务规则扩散到其他领域。允许的业务生命线只有调用方、真实业务微服务、外部服务、消息队列、Redis 和 xxl-job。表名及业务含义写入服务发出的查询/写入连线（必要时服务自调用）和矩阵，线程池及内部任务通过异步时序表达，不建立 participant；Controller、Application、领域类、Repository、Mapper、SDK 包装器和普通函数压缩到所属微服务。运行时新增 `BUSINESS_NOTE_FORBIDDEN`、`BUSINESS_LIFELINE_KIND_FORBIDDEN` 和对应 evidence/覆盖校验；CLI 不自动改名、加箭头或把表/线程池转换成生命线。子流程使用 `%% subflow:<id>` 加带 `<子流程标题>【子流程】` 的真实阶段消息，不能用 Note 导航。旧 accepted 运行和既有业务 Markdown 只读保留，不原地迁移；新版本必须重新生成示例和目标项目资产后才能验收。 |
| 示例解释 | `O-->>S: 返回 APN 配置列表` 后出现“转换领域结果并补齐 APN 类型展示名称”，通常改成 `S-->>C: 返回 APN 列表（含类型展示名称）`，并在矩阵/证据中说明转换；只有该转换本身是独立业务动作时才使用有证据的 `S->>S` 自调用。若名称来自另一个服务/资源，必须增加真实调用和对应外部服务生命线。表查询应写成服务连线，例如“查询 `mno_xxx` 表（运营商 APN 配置）”；线程池应改为异步阶段/异步时序，不单独画线程池。 |
| 文案要求 | 目标是基于业务语义尽可能简洁：一条消息只表达一个业务动作，保留会影响条件、结果、失败或副作用的事实，隐藏框架委托、方法名和纯技术搬运。`CHeader`、`ApnTypeOptions`、`OperatorDetail`、表名和线程池实现名不作为生命线身份；表名保留在查询/写入连线和矩阵，异步事实保留在异步消息或子流程。简洁不等于删除失败分支、真实外部写入或关键业务对象。 |
| Agent 基准评估 | Agent 根据固定提交源码选择业务身份、时序消息和子流程边界；Skill 只校验参与者边界、顺序、证据、覆盖和排版，CLI 不自动改名、添加 Note 或把 Note 转成消息。 |

### BF-OPT-17：通用 Skill 缺少多子代理实施与安装后 example 闭环

| 项 | 内容 |
| --- | --- |
| 严重度 | P1 |
| 根因 | 方案只描述规则和代码改动，没有把公共时序规范、biz-flow 消费者 Skill、runtime 门禁、发布安装和示例回归串成一个可重复的交付闭环；直接在源码目录验证不能证明安装后的 Skill 已生效 |
| 修复建议 | 按文件所有权拆成可并行或串行的三个实施范围：①公共时序规范与共享测试；②`biz-flow-doc-generator` 的 Skill、提示词、references 和 example 形状；③ runtime/CLI 校验、No-Note/生命线门禁和回归测试。宿主具备原生子代理能力时，每个子代理只写自己的授权路径并保留真实 child/attempt/receipt；能力不足时使用明确授权的串行实施，不伪造并行。公共 reference 只由其 owner 修改，消费者副本由同步/发布脚本生成。主 Agent 收齐结果后运行相关测试和完整仓库检查，再执行 `python scripts/release.py`，按既有隔离 `npm → pipx → Skill 同步 → devflow doctor` 流程安装实际 Skill。 |
| Example 验证 | 使用安装后的 Skill 在隔离 fixture 中验证 `biz-flow-doc-generator/example/user-login`，并按 `sequence-diagram-generator/example/README.md` 验证 `amount_decision` fixture；运行 `python src/test/biz_flow_doc_generator/test_example_sample.py` 及两个 Skill 的结构/排版 smoke。检查 biz-flow 两种阅读层均无 `Note`、生命线只命中允许集合、表名位于查询/写入连线或矩阵、异步流程没有线程池 participant、子流程由真实阶段消息导航；layout 报告必须绑定当前 run 和最终 Markdown。随后执行现有 check、连续两次 verify 和 example 自带校验。示例通过只是回归证据，不替代真实项目验收。 |
| 失败循环 | 任一子代理结果、发布载荷、隔离安装、doctor、example、结构校验或 layout gate 失败，都保留报告并回到对应 owner 修复；重新生成载荷、重新安装并重新验证，不能跳过失败、手工改 npm 载荷或用旧安装结果证明新 Skill。直到全部门禁通过后，才进入真实项目的 prepare/collect/check/verify×2/accept。 |
| Agent 基准评估 | 子代理负责实现和验证各自技术范围，主 Agent 负责源码语义、结果合并和最终验收；Skill 不自动替 Agent 选择业务身份、消息语义、子流程边界或失败结论。 |

## 5. 三轴分类矩阵

| ID | 流程影响 | 通用性 | Agent 基准评估 | 建议版本 |
| --- | --- | --- | --- | --- |
| BF-OPT-01 | adapter 契约升级 | core + adapter | 只统一证据口径，不替 Agent 判断 | v6.1.0 |
| BF-OPT-02 | 可选前置 | core | 符合 | v6.0.x（inspect 校验） |
| BF-OPT-03 | 不改主流程 | core | 符合 | v6.0.x（inspect） |
| BF-OPT-04 | 快照闭包观察 | core + adapter | 先复现再决定，不隐式回退 | 后续观察 |
| BF-OPT-05 | 呈现实现修复 | core + 领域 | 不替 Agent 选身份 | v6.0.x |
| BF-OPT-06 | 领域呈现规则 | Java/JPA 领域 | 保留精确对象名 | 领域 reference |
| BF-OPT-07 | 现有 gate 集成 | core | layout 报告绑定 run 和文档 | v6.0.x |
| BF-OPT-08 | 性能基线后优化 | core | 暂不改变 proof 契约 | v6.0.x（基线） |
| BF-OPT-09 | 与 BF-OPT-03 合并 | core | 符合 | v6.0.x |
| BF-OPT-10 | 不改流程 | core | 复用现有 `--commit` | v6.0.x |
| BF-OPT-11 | 分类输入方式 | core | 用户确认，符合 | 后续观察 |
| BF-OPT-12 | 不改 | host adapter | 符合 | 后续观察 |
| BF-OPT-13 | reference 澄清 | core + 领域 | 不引入项目词典 | 后续观察 |
| BF-OPT-14 | 与 BF-OPT-03 合并 | core | 符合 | v6.0.x |
| BF-OPT-15 | adapter 能力 | 领域/项目 | 符合 | 后续观察 |
| BF-OPT-16 | reference 澄清、No-Note 与示例校验 | core + 时序图公共规范 + biz-flow 领域 | 不替 Agent 选择身份、消息或子流程 | v6.0.x |
| BF-OPT-17 | 多子代理实施与安装后 example 闭环 | 通用 Skill 发布与验证 | 子代理按范围实施，主 Agent 汇总验收 | v6.0.x |

## 6. 需要改写的提议

以下 6 项如果按第一版表述实施，会让 CLI/脚本替 Agent 做业务判断，违背“Agent 为基准、Skill 为约束”的原则。

| 原提议 | 问题 | 改写建议 |
| --- | --- | --- |
| `normalize-lifelines` 自动缩短身份 | CLI 替 Agent 选择业务身份 | 只复用 layout 报告；Agent 选择短标识，Skill 只约束证据和可读性 |
| prepare 输出 `gap_groups` 并建议证据并集 | 可能诱导 Agent 的 gap 结论和分组 | 只输出中性统计与 evidence ID；分组与结论由 Agent 决定 |
| `--design-dir` 自动按设计文档分类 | 设计文档只能指导命名，不能证明当前行为 | 只接受用户提供的 mapping 文件；`docs/design` 仅作命名风格参考 |
| 把“平台契约包”放进 core | 会把特定平台/项目能力变成通用假设 | 作为领域/项目 extension，版本化、按项目启用；Agent 仍负责 boundary 判断 |
| 项目级业务词白名单 | 与禁止项目业务词典冲突，也可能绕过文案约束 | 删除该提议；保持通用黑名单，必要术语由 Agent 用源码证据解释 |
| 强制 34 单位参与者预算 | 会迫使 Agent 缩短真实微服务/三方组件身份，并把表名错误地塞进 participant | 删除固定数值；表名放在连线/矩阵，允许的生命线以实际 layout 报告和完整身份为准，必要时拆图 |

## 7. 版本与落地计划

### 7.1 v6.0.x：不改流程、不改 domain schema

目标：先解决本次最痛的可用性与排障问题。旧运行和回执只读保留，不改写；新增门禁缺少历史工件时要求新 prepare，不做静默补写。

- BF-OPT-02：`inspect --validate-result` 只读校验，结构化错误。
- BF-OPT-03/BF-OPT-09/BF-OPT-14：提供一个 `inspect` 查询入口，支持摘要、分页、模块/入口过滤。
- BF-OPT-04：本版本不实施；保留复现 fixture 作为观察项，确认扫描闭包缺失后再排期。
- BF-OPT-05：修正显示宽度测量并以 layout 报告驱动 Agent 选择。
- BF-OPT-06：补充领域 reference，表名保留在查询/写入连线和矩阵中，不建立表生命线，也不以 Note 替代表名。
- BF-OPT-16：在 biz-flow 的领域 reference、生成器和 runtime/domain gate 中收紧生命线范围，业务两种阅读层禁止 `Note`，要求用真实消息、控制结构、异步阶段、子流程和矩阵表达；公共 sequence contract 只保留跨领域语法与排版规则。对 `07-运营商与APN管理.md` 这类产物只按源码证据复核，不批量自动改名。
- BF-OPT-17：按文件所有权实施公共规范、biz-flow Skill 和 runtime 门禁；宿主具备原生子代理能力时可并行，能力不足时使用明确授权的串行实施，不伪造并行。主 Agent 收齐结果后执行发布、隔离安装、`doctor` 和 example 回归，失败就回到对应范围修复并重复链路。
- BF-OPT-07：在现有 `check`/`verify`/`accept` 中复用 `verify-layout`，新增绑定的 `layout` gate，不新增第二套几何算法。
- BF-OPT-08：先完成固定 fixture 的分项性能基线；只有 proof 哈希读取被证明为主要瓶颈时才增加最小缓存，不改 proof schema。
- BF-OPT-10：所有命令打印 `target_commit` 与 `head_commit`，stale 时提示 `--commit`。
验收：不改 domain schema 和 host protocol；新增命令只读，使用核心 envelope、脱敏和工件指针；结构化错误允许 run/entry 两种 scope；layout 报告绑定当前 run 和最终 Markdown；旧运行、旧 submission、旧回执和既有业务资产字节不变并可只读对照；Skill 规范目录、默认提示词、references、scripts、npm 载荷和测试同步更新。

### 7.2 v6.1.0：证据哈希口径升级

目标：统一固定提交片段的 proof 哈希口径。

- BF-OPT-01：统一 `facts.sources` 与 `business_flow.sources` 的 `content_hash` 规范化口径。
- proof 池和 ID-only 结果引用暂不实施，待性能基线证明仍有必要后另立方案。
- Skill 6.0.0 → 6.1.0、adapter 6.0.0 → 6.1.0；domain schema 保持 7，不为版本号增加字段。同步 `DOMAIN_SKILL_VERSIONS`、`ADAPTER_VERSION`、项目唯一版本锁和 npm 载荷；未来若需要新字段，另立 schema 变更方案。
- 严格断代：旧运行只读对照，显式归档后重新 `init`/`prepare`；不做静默转换。

验收：

- 构造包含 CRLF/LF、长 FQCN、长表名、平台基座的项目 fixture；
- 哈希校验在 CRLF/LF、长 FQCN、长表名、Unicode 文本和每个已注册适配器 fixture 上结果一致；
- `Facts.source`、`source_document`、注册评估、evidence request、collect 和业务 proof 使用同一 canonical helper；
- 记录 collect 的哈希计算次数和耗时，目标值在基线测量后确定；
- 新 adapter 运行拒绝旧 adapter 事实，原文件和旧回执字节不变。

### 7.3 v6.2.0：暂不排期

BF-OPT-05～07 已纳入 v6.0.x 的小步修复；只有现有实现无法在稳定 fixture 上满足 layout 门禁时，才单独拆分版本。layout 本身仍是交付必需门禁。

验收：

- 保持现有 layout 门禁逐图 `passed=true`；
- 长表名保留在查询/写入连线和矩阵，FQCN 保留在来源证据；允许的微服务和三方组件保留完整可证明身份；
- 不允许通过删除表名、缩写真实身份、缩小字号或 CSS 补丁“通过”排版。

### 7.4 后续观察项（本轮不实施）

需要真实项目需求和固定契约后再单独立项，不进入本轮 core 或 Skill 版本：

- `com.platform.sp`、`mno-operator`、OTI/Feign 契约描述包；
- Java/Spring/JPA/QueryDSL 的 `resolved` vs `boundary` 判定表；
- `docs/design` 只作命名风格参考；分类导入文件只作一次性用户输入，不成为项目状态文件。

### 7.5 Skill 实施、安装与 example 闭环

每次实施本方案的 Skill/runtime 变更都按同一闭环执行，不以源码目录测试代替安装版验证：

1. 主 Agent 按文件所有权拆分多个原生子代理任务，至少分为公共时序规范、biz-flow Skill/示例、runtime/CLI 门禁三个独立范围；子代理只修改自己的授权路径，返回真实 child、attempt、结果路径和失败历史。公共时序规范只由 `sequence-diagram-generator` owner 修改，消费者副本由同步/发布脚本生成。
2. 主 Agent 收齐子代理结果后运行相关测试，再运行 `python -m pytest -q`、`python -m compileall -q src/toolkit src/test` 和 `git diff --check`。任一范围失败都回到对应子代理修复，不由主 Agent 用未授权范围补写掩盖失败。
3. 运行 `python scripts/release.py` 生成载荷，按既有隔离流程完成 `npm → pipx → Skill 同步 → devflow doctor`，确认安装目录、规范目录、npm 载荷和版本锁一致；不得手工修改生成载荷或用旧安装结果验证新版本。
4. 使用安装后的 Skill 验证两个目录示例：对 `skills/biz-flow-doc-generator/example/user-login` 先运行 `python src/test/biz_flow_doc_generator/test_example_sample.py` 校验当前 renderer 形状，再在隔离 fixture 上执行已安装 `devflow` 的完整流程和现有 check、verify×2、accept 门禁；同时按 `skills/sequence-diagram-generator/example/README.md` 使用 `src/test/sequence_diagram_generator/example/amount_decision` 建立隔离 fixture，运行已安装 sequence Skill 的 smoke/结构校验。验证必须确认无业务 `Note`、生命线只在允许集合内、表名只出现在查询/写入连线或矩阵、线程池没有 participant、子流程由真实阶段消息表达。
5. 任一子代理结果、发布、安装、doctor、example、结构、渲染或 layout 门禁失败，都保留权威报告，回到第 1 步对应范围重新实施、重新发布、重新安装和重新验证；不得跳过失败或降低门禁。全部通过后，才可把同一版本用于真实项目。

## 8. 本轮实施记录（2026-10-30）

本方案已按文件所有权拆分为三个范围并完成汇总：

- 公共时序契约：由 `sequence-diagram-generator` owner 更新规范，补充全角括号显示宽度回归，并通过 `scripts/sync_sequence_conventions.py` 同步所有消费者副本。
- `biz-flow-doc-generator` Skill：更新 `SKILL.md`、默认提示词、references、示例和版本锁，明确 No-Note、允许生命线、表名位置、异步阶段和安装后回归门禁。
- runtime/CLI：adapter 与 Skill 版本升至 6.1.0；proof 使用唯一 canonical source fragment/hash；新增只读 `biz-flow inspect` 查询、分页和 `--validate-result` 结构化错误；`collect` 复用同一结果校验；`check`/`verify`/`accept` 接入绑定 run、Markdown 哈希、renderer 和 inspector 哈希的 `layout` gate；补充 No-Note、生命线集合和 target/head drift 校验。

layout 实现复用发布载荷中的 `verify-layout.mjs` 和 mmdc renderer。逐图 SVG 通过 diagram hash 共享缓存，同一运行复用已绑定报告；上游结构或渲染门禁失败时 layout 明确记录为未执行，避免对无效 Mermaid 重复启动渲染器。报告仍逐图要求 `passed=true`，并写入共享 state 的当前 run 目录。

已完成的交付验证：全量 pytest 基线为 940 passed、6 skipped、51 subtests passed；最后两项失败（layout 自调用标签误报、发布载荷同步滞后）已修复并分别重跑通过：Java construction 生命周期 1 passed（82.98 秒），`test_release_contract.py` 5 passed；定向契约回归 49 passed、业务分析/来源回归 29 passed、layout 脚本 2 passed，另有 generic acceptance Java/native 场景 1 passed（118.84 秒）。`python scripts/release.py` 已在最终规范同步后成功生成单 wheel 和四个规范 Skill 的 npm 载荷；隔离 npm → pipx → Skill 同步 → `devflow doctor --json` 全部健康；安装版 biz-flow 示例已完成 `init → discover → check(entries) → prepare`。未执行 git push。

## 9. 回归与验收建议

### 9.1 契约与工具

- `inspect --validate-result` 与 `collect` 的校验结果必须一致；不一致时以 collect 为准并给出差异。
- 结构化错误必须包含 `scope`、`code`、`detail`；`scope=entry` 时还必须包含 `entry_id`、`module`，`scope=run` 时两者为 `null`；不得只返回拼接字符串。
- 旧 schema/adapter/协议的运行在 `prepare --resume`、`collect`、`check`、`verify`、`accept` 全部拒绝，且原文件字节不变。
- 所有新增命令默认只读业务资产；报告写入共享 state 并返回脱敏权威路径，不新增项目状态真相源。
- 新增命令必须静态注册并通过核心 envelope；同步规范 Skill、默认提示词、references、scripts、测试和 npm 载荷。

### 9.2 规模与性能

- 157 入口、单入口 223 gap / 891 sources 的 fixture：
  - prepare 与 collect 的耗时、submission/manifest 体积要有基线；
  - 先按阶段记录 `committed_text`、canonical hash、事实重建、结果校验、渲染和 layout 的耗时与调用次数；没有确认 proof 哈希为主要瓶颈前，不增加缓存层；
  - 大输入包分页查询不应把整包读入内存。
- 157 张图的 render/layout 缓存命中率可观测；同一图重复验证不应重复渲染。

### 9.3 排版

- 覆盖长微服务/外部服务名、长物理表名（位于查询/写入连线）、Redis key、topic、xxl-job handler、caller 角色；
- 覆盖实际测量边界、括号宽度和长文本折行；
- 覆盖 biz-flow 两种阅读层禁止 `Note`、`alt/else` 分支结果、激活条成对；No-Note 和生命线集合必须由 runtime/domain gate 执行，不只写在提示词中；
- 覆盖“外部返回后服务内展示转换”的返回消息/自调用规则、需要真实箭头的跨服务转换、异步阶段和子流程可见阶段消息；
- `verify-layout` 报告必须逐图 `passed=true`，不能只抽查。
- `check`/`verify`/`accept` 的 layout gate 与同一脚本结果必须一致；报告必须绑定 run、最终 Markdown 哈希、renderer 版本和 inspector 哈希；layout 缺失、过期、渲染器不可用或几何失败都不能报告验收通过。

### 9.4 Agent 基准

- Agent 可以选择短身份、gap 分组、boundary/resolved；Skill 只校验证据、覆盖和呈现。
- Agent 选择允许集合中的生命线、业务消息和子流程边界，并用业务语义压缩可见文字；Skill 不把类名、方法名、表、线程池或 Note 自动升级为生命线或消息。
- Agent 只能用真实消息、控制结构、异步阶段、子流程和矩阵表达业务过程；业务时序图不得新增 `Note` 作为捷径。
- 不允许 CLI 自动改写 Agent 的 `lifeline.name`、`lifeline.label`、`gap_assessments` 或模块分类。
- 所有“自动修复”建议都必须以“报告问题 + 提供工具”的形式出现，不能静默替 Agent 决策。

### 9.5 仓库与发布

- 代码、schema、Skill 或模板变更后运行 `python -m pytest -q`、`python -m compileall -q src/toolkit src/test` 和 `git diff --check`。
- 修改 Skill 或发布结构时运行 `python scripts/release.py`，核对规范目录、npm 载荷、版本锁和隔离安装后的 `devflow doctor`。
- 旧运行拒绝、proof hash 口径、失败历史保留、脱敏、layout gate、No-Note/生命线门禁和错误 scope 都必须有回归测试；快照来源闭包只有在复现 fixture 建立后才加入必测项。

## 10. 非目标与禁止事项

- 不引入项目业务词典、包名前缀白名单、固定类名或预期解锁率。
- 不把 `com.platform.sp`、`mno-operator`、OTI/Feign 等具体平台写进 core。
- 不为通过排版而删除精确表名、缩写真实微服务或三方组件身份、把完整表名只放进 Note、把表或线程池新增为生命线、缩小字号或使用 CSS 补丁。
- 业务时序图不使用 `Note right of`、`Note over` 或其他 Note 承载业务步骤、子流程导航、响应转换、校验、上下文或异步结果。
- 不静默转换旧 schema、旧 adapter、旧回执或旧运行。
- 不在本轮引入 run 级 proof 池、ID-only proof 或跨 run 证据复用。
- 不降低固定提交、来源哈希、证据绑定、入口对账、业务文案、图结构、宿主回执和两次稳定 verify 的门禁。
- 不让 CLI/脚本替 Agent 选择业务身份、gap 分组或模块分类。

## 11. 与既有文档的关系

- `biz-flow-agent-first-remediation.md`：定义了“静态 gap 不是最终阻塞、Agent 负责 gap 对账”的原则；本文的 BF-OPT-01/02/05 是该原则在运行时证据和排版层的延伸。
- `biz-flow-platform-contract-coverage.md`：定义了平台契约缺口的分级；其中旧版本号仅作历史记录，实施时以当前 `SKILL.md`、核心 schema 和版本锁为准。本文的 BF-OPT-15 将其收敛为领域/项目 extension，不进入 core。
- `biz-flow-generic-v1-implementation.md`：定义了通用 schema/适配器分层；其旧版本描述不作为当前契约。本文的 adapter 6.1.0 口径修复应同步更新现行 Skill、references 和发布载荷。
- `native-agent-migration.md`：定义了宿主原生子代理和回执；本文的 BF-OPT-12 只补充宿主元数据，不改变 Agent 编排原则。

## 12. 实施前置决策

1. proof 规范固定为 UTF-8、LF、指定行区间、保留行内空白，并由唯一 canonical helper 处理所有 proof；不保留第二套 hash 字段。
2. layout 使用发布载荷中静态绑定的 `verify-layout.mjs`，报告绑定 run、最终 Markdown 哈希、renderer 版本和 inspector 哈希；`layout` gate 缺失或未通过时阻断 `check`/`verify`/`accept`。
3. 平台契约描述包仍由 adapter 或项目只读资产维护，必须绑定 target/source fingerprint/adapter 摘要；缺失或过期时保留 gap，不进入 core。
4. 快照闭包只有在专门 fixture 复现后才进入实施范围；未复现前不引入额外快照层或工作区回退。

## 13. 附：本轮关键时间线

| 时间 | 事件 |
| --- | --- |
| 2026-10-28 | 阶段一 discover/check entries 通过；11 个设计业务域确认 |
| 2026-10-28 | prepare 生成 157 个任务；157 个原生子代理分批完成 |
| 2026-10-29 | 首次 collect 报 2590 条来源哈希不匹配；重建原始 proof 并重映射 |
| 2026-10-29 | 多轮排版压缩后 11/11 模块、157/157 图通过 layout |
| 2026-10-29 | check、verify×2、accept 通过；最终运行 `23c526cde18e44bfb7d2318f21dcd7f8` |
