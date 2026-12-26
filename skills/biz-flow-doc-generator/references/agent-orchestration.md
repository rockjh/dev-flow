# 代理编排与证据协议

## 两阶段角色和写入权

第一阶段的 CLI/协调者维护注册入口清单、模块归属、总览及 仅含标题的 Markdown 骨架，不需要代理执行器。第二阶段按已确认入口创建只读分析任务，使用有界并发；每个模块绑定唯一写入者，等待所需入口结果并验证合并后才提交最终文档。禁止多个代理共同编辑同一文件。

module 对应一级业务域而不是单个动作或渠道；同域的不同链路通过独立 entry 结果和章节保留，跨域入口只提交主业务结果域的写入者。运行记录保留 `coordinator -> module -> entry` 所有权关系，但不要求每个角色都启动独立模型进程；真实并行发生于只读 entry 子代理。批次可以按并发上限分批调度，不得把一个大模块一次启动无限子进程，也不能串行运行后宣称 parallel=true。模块任务提交、等待及写入事件必须可核查。协调者不代替失败入口代理编写业务行为；入口代理不修改源码、Markdown、映射或版本文件。渲染与文件替换由模块写入能力持有者完成。注册覆盖复核属于第一阶段协调任务，不能由入口代理伪造为行为结果。

## 注册覆盖复核

`discover` 发现的 `coverage_gaps` 必须逐条由协调者或原生只读 Agent 复核。复核记录使用
`registration_assessments`，每条包含：

```json
{
  "assessment_id": "RA-<stable-id>",
  "target_commit": "<40-hex-sha>",
  "source_fingerprint": "<sha256>",
  "file": "relative/path",
  "line": 84,
  "conclusion": "not_an_entry",
  "reason": "调用普通对象方法，不是框架注册或触发声明。",
  "evidence_refs": [{
    "evidence_id": "<source-proof-id>",
    "file": "relative/path",
    "line": 84,
    "end_line": 84,
    "content_hash": "<sha256>",
    "declaration_id": "<fully-qualified-declaration>"
  }]
}
```

`assessment_id` 为 `RA-` 加上 `sha256(target_commit + "\0" + file + "\0" + str(line))` 的
前 24 个十六进制字符，保证同一目标重复扫描稳定。评估必须引用固定提交源码片段；`file`/`line` 必须唯一匹配一个当前 coverage gap，
`reason` 非空，`evidence_refs` 必须是完整源码 proof 对象数组（`evidence_id`、`file`、`line`、`end_line`、`content_hash`、`declaration_id`），并由当前固定提交和 `source_fingerprint` 重新校验。协调者将脱敏 JSON 数组写入总览的
`devflow:registration-assessments` 元数据块，并将其摘要绑定到确认签名和后续 manifest；
不得创建第二个项目状态文件。`not_an_entry` 只关闭同一候选，不能改变入口目录或用
`.devflow-biz-flow.json exclude` 静默删除；`entry` 结论必须重新运行 `discover`，由新扫描
生成入口 ID、模块归属和任务，不能在 assessment 中直接追加入口。任何缺少评估、来源哈希
不匹配、重复候选、错误 target 或未重新 discover 的 `entry` 结论都会阻止
`check --stage entries` 及全范围验收。

## 入口结果

每个任务绑定入口身份、确认归属、指纹、提交快照、依赖固定来源及 `sources_hash` 和冻结 `entry_facts`，只读取相关可达行为和待复核项。先读取 `devflow schema biz-flow.entry-result`、`biz-flow.entry-analysis` 和 `biz-flow.entry-facts`。当前为领域 schema 12、宿主协议 5.3。下面仅为 **逐事实审查的部分 fixture 形状示例**，不是可验收的完整结果；必须按实际 schema 提交 business_flow 的交互、来源和覆盖证据，占位 ID/哈希不可提交生产验收：

```json
{
  "kind": "analysis",
  "analysis": {
    "entry_id": "<task.entry_id>",
    "source_fingerprint": "<facts.source_fingerprint>",
    "sources_hash": "<task.sources_hash>",
    "facts_hash": "<canonical digest of facts>",
    "review": {
      "trigger": {"text": "已核对的业务触发", "evidence_refs": ["<source-id>"]},
      "purpose": {"text": "源码支持的业务目的", "evidence_refs": ["<source-id>"]},
      "input": {"text": "实际接收的业务输入", "evidence_refs": ["<source-id>"]},
      "outcome": {"text": "源码支持的结果边界", "evidence_refs": ["<source-id>"]},
      "failure": {"text": "源码支持的失败边界", "evidence_refs": ["<source-id>"]}
    },
    "annotations": [
      {"target_id": "<fact-or-participant-id>", "text": "源码支持的业务表述", "evidence_refs": ["<related-source-id>"]}
    ]
  }
}
```

子代理必须独立阅读冻结来源，核查完整可达链；不能复制静态清单作为完成分析。业务验收使用 `analysis.business_flow`（业务标题、生命线、带来源 ID 的证明、时序图、矩阵、使用 `finding_ids` 的分组 gap 对账、未决项、`interaction_coverage` 和 `interactions`；字段门禁见 SKILL.md，成品形状见 example/user-login 下的模块文档样例）。精确 `annotations` 审查仍对账 calls、branches、persistence_actions、effects、outcomes 中每个 fact_id 和每个 participant_id，无重复、未知或缺失项，引用与目标相关；但单独 annotations 无法满足新验收门禁。业务流必须覆盖全部冻结交互和真实新增交互；如果适配器把真实边界归为 service 或漏报，子代理必须根据固定源码补充 source-backed 生命线并绑定 proof；表/视图/集合不是生命线，对应消息保留精确对象名与业务描述，服务到服务调用不得折叠到调用方。业务名称、条件、规则及结果不能补写不存在的内容。入口缺少名称、注册证据或归属属于关键未决；已证据充分排除的候选不创建行为任务。

任务带有 `change_review_items` 时，子代理还须按 [analysis-policy.md](analysis-policy.md) 提交对应的 `analysis.change_review`；空 `entry_ids` 的共享未决项由每个入口共同处置，不得因未出现在单个任务中而遗漏。

入口代理要把每个业务动作追到决定其状态、分支或结果的实际实现。调用转到另一个组件、通用能力或封装层时，先核对该动作真正读取、改变和执行了什么，再判断是否需要继续取证；不把委托说明当作行为终点。在当前运行边界内装配的实现归当前服务表达，其真正使用的数据库、中间件或外部服务仍保留对应边界。源码来自依赖时，应能说明它如何绑定到本次入口实际使用的版本，只能引用本次已冻结的来源 ID；不能核定或版本不符时，保留缺失的证明并交协调者处理。不要因为静态事实未列出某项动作就把它排除，也不要把尚未证明有无的持久化写成无条件成功或无持久化。按 behavior-evidence.md 从根逐一核对冻结调用、新发现路径与真实交互直到可证明的终点。代理独立分析，协调者独立复核，不预设某类项目或实现的答案。

## 协调者独立交互复核

收到每个入口 Agent 的结果后，协调者实际阅读同一冻结主仓及必要依赖源码，从注册、调用与选择绑定下钻到真实执行点和可观察结果，再与覆盖节点、交互清单及阅读图逐项比较。不能只检查已经画出的数据库、已给出的 proof 或抽样代替其余入口；无交互结论也必须独立复核。存在疑问可在当前槽位内委托另一个独立只读 Agent 辅助，但不能让入口原作者自行签核。发现真实遗漏、错误边界、条件/阶段错误或证据缺失时保存诊断，重派该入口并记录新 attempt，不由协调者批量补写业务结论而沿用旧 child/result_hash。

复核由协调者填写 submission 顶层 `interaction_review`，以 `entry_id` 为键，按 `devflow schema biz-flow.submission` 提交。每份记录绑定实际 `run_id/task_hash/result_hash/sources_hash`、所查路径和 proof 对应的 `coverage_ids`/`evidence_refs`、核对的 `interaction_ids`（包括对无访问结论的核查）、`findings`、`status` 及真实 `tool_references`。处理差异后重新核对有效结果才可确认；不得制造已执行工具引用或将代理原结果改写后保留原哈希。复核独立于 Agent result hash，但纳入完整交接与验收摘要。缺复核、错绑定、覆盖不全或仍有未处理差异不得验收。CLI 校验记录结构与一致性，复核真实发生及语义正确仍由协调者按实际工具记录负责。明确授权串行时，主 Agent 完成分析后仍须另行查阅固定来源完成该逐入口复核，不把写入结果本身当作复核动作。

## 时序与控制结构

冻结 `entry_facts.flow` 表达真实执行顺序、调用返回、控制结构及入口/后台阶段。子代理只提供证据绑定的业务表述，不能调整事实顺序、条件、对象、控制树或可达性。不能按文件行号/声明顺序重排事实，或把条件平铺后追加无条件成功。

CLI 从冻结事实及注释渲染 Mermaid 和矩阵；fact/step/source ID 保留在元数据及注释，可见表述使用业务语言。参与方、资源真实名称、调用方向及返回箭头必须由源码事实支持。图示不能将后台完成描述为入口同步完成；不能仅凭结果概述虚构统一响应。

review 的 trigger、purpose、input、outcome、failure 使用简短中文表述及 evidence_refs，长度遵循实际 schema；路径及实现细节留在证据中。凭据脱敏不影响已证明的控制流时不增加虚假的缺口。普通内存字典不是外部持久化，不能虚构数据库、外部副作用或成功路径。

## 静态证据与代理补证

第二阶段证据层用静态注册的适配器冻结 calls、branches、persistence_actions、effects、outcomes、flow、sources、coverage 和 gaps。代理读取注册及调用方/被调用方证据，不把代码事实转交用户，也不反向编辑 entry_facts、manifest 或源码。

静态 `agent_assessable` gap 不提交 evidence request；它必须由 `business_flow.gap_assessments` 使用 `finding_ids` 对账。只有 `disposition=fact_rebuild_required` 且类型属于适配器已注册语义时，才通过 `kind=evidence_request`、`evidence_requests=[...]` 提交，先读 `devflow schema biz-flow.evidence-request`。请求绑定 run_id、task_id、entry_id、source_fingerprint、facts_hash、finding_id、target_id、type、path、controls、sources 和 binding。sources 使用冻结的完整源码证明；binding 给出声明/接收者/参数及分类，不能仅靠行号声称语义已证实。CLI 验证请求后由注册适配器重建事实，生成关联旧运行的全新任务包；主 Agent 必须实际重新派发，不能用旧分析或旧回执验收新包。对适配器已证明的三类解释，使用 analysis.resolutions 并遵守 behavior-evidence.md 的完整证据、路径和 controls 要求；说明不修改机器事实。无法合法补证时保留关键缺口并停止相关验收，不降级 critical 或手改冻结事实。

每个要求覆盖的事实都必须有注释，并保持结构化事实、Mermaid 注释、矩阵和 manifest 一致。每个会改变业务结果的 branch fact 必须在所属时序图出现控制块、分支动作和分支结果；只写矩阵不算覆盖。无数据库动作不要求数据库参与方。每个 finding 必须恰好属于一个 assessment；`unresolved`、非空 `unknowns`、无关证据或结果证据缺失阻止最终分析验收。静态 gap 本身不阻止 Agent 首次分析；内部无关疑点不能混作已确认业务缺口。

## 宿主交接、失败和局部完成

`prepare` 只导出脱敏任务包，`host_capability=unknown` 是待会话判断，不代表不可用。不探测品牌 CLI 或用已废弃的执行器环境变量判断能力。必须按下列步骤接续，不能在准备后结束任务：

1. 读取 CLI 返回的 task_package、manifest，以及 `devflow schema biz-flow.task`、`biz-flow.entry-result`、`biz-flow.entry-analysis`、`biz-flow.entry-facts`、`biz-flow.receipt`、`biz-flow.submission`。每个 task 的 task_hash、input_hash、冻结 source_commit/source_snapshot、snapshot_hash、冻结来源集合与 sources_hash 和独占 result_path 都由 CLI 给出。
2. 主 Agent 对照当前工具表，为首个真实入口调用宿主原生启动工具（例如当前宿主的 collaboration.spawn_agent）。将该 task、对应 entry_facts、冻结快照、问题、结果 schema 和权限交给子代理。记录真实返回的 child ID。工具要求直接调用时直接调用；名称和调用形式都以宿主说明为准，不通过 Python 或 functions.exec 伪装启动器。
3. 在当前可用槽位内并发启动独立入口，单批最多 10 个子代理（主 Agent 不计入）；宿主少于 10 个槽位时服从宿主上限，超过 10 个任务则分批。满槽时等待或复用已空闲代理。使用实际消息/等待/继续工具收集结果，不把运行中当作失败。每次任务或重试独立记录 attempt，不能混用旧结果或嵌套派生绕过槽位。
4. 对照真实记录核对结果、证据和权限，按上节进行独立交互复核。格式转换须保留代理结论和对应回执。将全部逐入口结果、回执和顶层 `interaction_review` 写到 state 交接文件，先 `inspect --validate-result` 再运行 collect。收集后按顺序执行 check、两次连续成功的 verify、accept。每一步核对退出码与同次运行。失败时保留状态并报告阻塞。

执行 manifest、任务包和结果位于 `~/.local/state/devflow/artifacts/biz-flow/`。子代理只读冻结来源快照、资产及锁，只写自己的 result_path。实际权限保障为 `coordinator_scope_check`：共享工作区没有 OS 隔离，CLI 核对冻结源码快照及来源摘要、业务资产、映射及版本锁。工作区由用户或其他任务产生的源码编辑不影响固定 target。不能在被分析项目创建临时脚本或结果 JSON。主 Agent/CLI 是最终模块写入者。

回执至少绑定 run_id、task_id、task_hash、input_hash、child_agent_id、result_hash、attempt、status 和 tool_references。record_origin 为 host-attested；宿主事实由主 Agent 对照当前宿主提供的实际工具记录确认，CLI 只校验结构与一致性，不提供 JSON 防伪。宿主没有精确时间时，time_source 使用 coordinator_observed（仅是调用前后/收到结果的观察时间）或 unavailable（时间均为 null）；只取得开始或结束之一时保留该真实时间，另一项为 null，不补造完整区间，也不据此证明重叠。不要把观察时间称为子代理内部时间。reclaim_state 为 unsupported/not_observed 时 reclaimed_at 必须为 null；reclaimed 仅用于实际回收工具结果。任务完成、代理空闲与代理关闭分别说明。

mode=native 与 parallel 独立。单任务、单槽位、任务依赖或快速完成均可 native+parallel=false。parallel=true 需要宿主实际时间区间重叠，或 active_observations 中带 observed_at、time_source、tool_reference 和至少两个不同任务、不同 child 对应的 active_task_ids。每个 active_task_ids 值必须为 `<task_id>:<attempt>`，精确绑定该次已实际启动的回执、真实 child 及观察区间；真实启动后失败的 attempt 可保留活动证据，但不能将旧快照改绑到重试。spawn_failed 不可出现在活动快照。不带 attempt 的观察记录不符合当前契约，不能作为新运行证据。单凭分派/接收时间包围的区间不能证明重叠。同一来源的重试观察不得早于前次结束；同一 child 不可拥有不同任务的重叠宿主内部时间区间。不要延长任务制造重叠。

活动观察只与相同 time_source 的已知起止端点比较，不混用宿主内部时间和主 Agent 观察时间；只有一侧端点时仍检查该侧，缺失时间不补造。

无工具、宿主禁止或无法恢复的启动失败才进入串行授权流程。已有本范围明确授权继续使用；“直接生成/不用确认”不等于串行授权。serial_approval 保存 choice_reference 和精确入口 scope，mode=serial、degraded=true、parallel=false、completed_child_agents=0、receipts=[]。主 Agent 必须真实取证。先前有原生任务参与而后需要串行时，新建明确授权的运行并关联旧诊断，不清零历史。

以下是 **fixture 字段示例**，不能作为真实执行记录提交；ID、哈希、引用须从当前任务包与实际工具结果取得。生产 collect 明确拒绝 record_origin=fixture：

```json
{
  "run_id": "<prepared-run>", "task_id": "<prepared-task>",
  "task_hash": "<task.task_hash>", "input_hash": "<task.input_hash>", "batch_id": "<host batch identifier>",
  "child_agent_id": "fixture-child", "attempt": 1, "status": "success",
  "result_hash": "<sha256 of canonical result JSON>", "error": null,
  "record_origin": "fixture", "tool_references": ["fixture://spawn", "fixture://result"],
  "time_source": "unavailable", "started_at": null, "finished_at": null,
  "reclaim_state": "unsupported", "reclaimed_at": null
}
```

提交顶层使用 protocol_version="5.3"、run_id、source_fingerprint、mapping_hash、package_hash、mode、parallel、completed_child_agents、serial_approval、execution={receipts,active_observations}、results={entry_id:entry-result} 和 interaction_review={entry_id:review}，具体以实际 schema 为准。结果哈希覆盖完整 kind/analysis 或 kind/evidence_requests 包装，采用 UTF-8 JSON（ensure_ascii=false、sort_keys=true、separators 为逗号/冒号）的 SHA-256；协调者复核独立绑定结果摘要及 sources_hash，不更改原结果。completed_child_agents 是成功回执的唯一 child 集合大小，不能用入口数替代。失败 attempt 保留错误与输入绑定，只允许每任务一个最终成功结果。

实际启动失败且宿主未创建子代理时使用 status=spawn_failed、child_agent_id=null、result_hash=null，保留非空 error 和真实失败调用的 tool_references；不得编造 child ID 或回收记录。仅 spawn_failed 允许 null child，其余状态必须有真实非空 child ID。重试继续同一 task 的连续 attempt，提交时同时保留启动失败与后续成功；未创建的 child 不计入 completed_child_agents，也不能作为活动重叠证据。只有启动失败回执、缺少必需成功结果的运行仍被拒绝，不写业务资产或推进基线。

collect 拒绝后，已绑定本 run/task/input 的有效失败 attempt 保存在 rejected_submissions；`unresolved`、非空 `unknowns` 或独立复核未决定位为 `blocked`，证据校验失败同样拒绝验收并保留诊断和恢复动作。`review_required` 表明结果及原回执有效、独立复核尚未完成，保留同包材料继续复核。后续提交必须继续携带相同的身份、状态、错误、工具引用、时间来源、有效时间与回收状态，再以递增 attempt 重试；不能省略旧失败、重写有效观察或用相同编号换成成功。无效时间格式可以纠正；未绑定、时间不一致或包含虚构 child 的无效回执不冻结为真实失败。

如果绑定本 run/task/input/result/sources 的有效独立复核明确标记 `unresolved` 并记录差异，后续最终成功 attempt 必须高于该次驳回；保留旧成功回执，不能只改 `status`、清空 `findings` 后沿用原结果与回执。仅缺失、格式无效或错绑的复核可以在原有效分析基础上补交正确复核。串行模式没有可核对的递增 attempt，明确复核驳回后仍需串行时重新 prepare 并重新分析，不伪造原生回执。

相同包及相同提交幂等；不同结果、陈旧输入、跨运行、未知/缺失任务或重复成功全部拒绝。可纠正格式失败保留诊断和原准备状态，不手改 manifest。范围、提交或映射实质变化必须重新 prepare。跨会话恢复只复用既有已收集事实；旧 child ID 不能当作新会话的工具执行证明。

`collect` 重新校验运行身份、源码和映射指纹、逐入口覆盖、结果 schema、证据完整性及执行记录。失败保留诊断、提交和入口目录；可纠正交接错误不伪造完成或手改状态，不自动降级。成功生成模式复用同一业务分析校验、Mermaid 渲染和模块唯一写入；`audit` 只保存审核结果，不写最终文档。

`check` 和每次 `verify` 都核验当前运行的提交事实、来源绑定、交互与独立复核、工件和逐图证据。相同 target/fingerprint/adapter 下可复用规范事实缓存，图形报告须复核同次运行及内容摘要。两次 `verify` 连续通过且稳定后，`accept` 才可推进全仓基线。使用 `prepare --resume` 时只重派待分析入口；有效原始结果及回执若仅缺独立复核，保留待复核材料，完成后最终提交仍包含完整范围及对应回执、复核。已收集候选可在绑定匹配时按原 `run_id` 接续验证；修改了已收集的分析内容则新建运行。

每个服务保留最新阶段、运行 ID、报告路径和实际耗时。缺任务起止或重叠证明时报告可用的观察。取消当前操作时使用宿主的本批任务句柄及启动记录，按本批进程归属处理。Windows Mermaid 使用标准 npm 入口和 Node，系统性启动失败时暂停该批。全量渲染与几何由正式命令检查。

## 分诊后执行

各 Skill 共用宿主槽位。并发上限取 10、实际可用子代理槽位和就绪任务数的最小值，主 Agent 不计入。有任务完成且出现空槽时可立即启动独立就绪任务。用可核查的重叠记录报告实际并行，保留各 task/attempt 与失败记录。

启动当前包任务前读取 prepare/resume 的 behavior_report、冻结 facts 和 `comparison.impact`，并按 analysis-policy.md 的增量顺序先判定影响范围。无 gap 仍须独立分析提交快照中的全部可达行为；`analysis_required` 入口按 gap_groups 逐组对账，`blocked` 入口先修正被拒绝的分析或按 disposition 判断是否需要 evidence_request。其他完整模块可另建 --module 运行推进。影响判定确认受影响的入口使用新的真实分析结果及回执；仅按 analysis-policy.md 先读实际 diff 证明无影响且满足全部沿用前提的入口，才可在当前任务中核对绑定后沿用上次已验收分析，并且仍须提交本轮新结果、取得当前 run 的真实新回执和独立复核。旧包的已完成子代理身份、旧回执不能成为新包执行证明。check、两次 verify 和 accept 对最终文档完整执行。当前 6.11.0 的 CLI 不自动复用，`comparison.reuse` 为 `none`，但所有入口仍必须出现在当前 collect 中。原生能力及可用槽位仅以当前会话工具为准。
