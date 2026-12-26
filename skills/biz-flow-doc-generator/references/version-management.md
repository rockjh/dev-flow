# 版本与源码基线

唯一权威版本文件为 `docs/biz-flow/biz-flow-doc-generator-version.json`。在业务项目（单仓模式，无 QA 工作区映射）下生成时只传 `--project <业务项目根>`，不传 `--service`；全部 Markdown、总览和该版本文件都直接位于 `docs/biz-flow/`，不再按服务名创建子目录（例如 `D:\code\<业务项目>\docs\biz-flow\`）。业务项目使用下面的单仓格式；测试仓（QA 工作区）才使用后文的服务级格式，文档位于 `docs/biz-flow/<service_id>/`。

```json
{
  "skill": "biz-flow-doc-generator",
  "skill_version": "6.11.0",
  "artifact_root": "docs/biz-flow",
  "source": {"git_commit": "<40 位提交 SHA 或 null>"}
}
```

Skill 发布版本与 source.git_commit 分别表示工具能力和已验收源码基线，不得互相覆盖。Git dirty 及 source fingerprint 在总览/外部 manifest 中报告。确认绑定 target commit、归一化提交快照指纹及模块映射签名；绑定变化才失效。工作区 dirty、未跟踪文件或 HEAD 前进不改变已冻结 target，也不单独撤销确认。discover 时固定的完整提交 SHA 是本次运行的唯一冻结基线：后续阶段只读该提交，期间业务仓的新提交不使在途运行失效或改变其目标，`head_drift` 仅为诊断。要纳入新提交须重新 discover（或显式 `--commit <SHA>` 重新 discover/prepare）。项目仅持久化业务 Markdown 和此 JSON；扫描/证据机器结构不得另建项目 JSON；执行及审核 manifest 在共享状态目录。

init 创建版本文件；只接受当前 schema 和 Skill 版本，不转换其他格式。discover 创建目录但不推进接受基线；prepare 只创建任务包，collect 校验结果并生成文档，只有 check 和连续两次 verify 通过后 accept 才推进 source.git_commit。失败、部分入口完成、关键证据缺失、变更核对报告不可用或不稳定时保留原基线；报告不可用时不得最终 accept，实际执行以最终 CLI 门禁为准。

prepare 将唯一版本 JSON 的完整字节摘要绑定为 version_input_hash，任务包和 manifest 都保存该值，即使 docs 被 Git 忽略也受保护。collect、check、verify 和 accept 拒绝任务准备后任何外部版本文件改写，包括基线、其他字段和格式。accept 自身合法推进基线后保存 accepted_version_hash，后续验收核对该值；原始任务包保持不变。旧运行缺少此保护项时须重新准备，不手工补写历史。并发操作使用共享状态目录中的 ProjectDomainLock OS 锁；持锁进程退出后由操作系统释放，不以 PID 探活、删除锁文件或终止其他进程恢复。

项目根目录按真实克隆位置解析；项目内 docs 及 docs/biz-flow 不得是符号链接或 Windows junction，不能把业务资产写到项目外。父目录尚不存在时可正常初始化，别名或逃逸则在创建资产前停止。

源码注册或模块映射改变后重新发现并校验确认；纯说明变更不机械撤销未变入口归属。不可解析已验收基线时明确报告无法增量比较，按 analysis-policy.md 的分层过滤规则退化为重新分析完整范围。版本升级（Skill 版本、领域 schema、宿主协议或 adapter 任一变化）即视为基线证据不再匹配，全部入口重新分析，旧回执不得并入新包。运行时只读取上述权威 JSON 和共享状态目录，不读取其他版本文件或状态路径。

历史 6.8.0 使用领域 schema 9、宿主协议 5.0：入口目录确认后 prepare/collect，冻结源码事实与业务表达分离；默认业务表达为可选 business_flow（业务标题、生命线、来源证明、内嵌 Mermaid 时序图、矩阵、按 `finding_ids` 分组逐 gap 对账、未决项，可选阅读层拆分），精确 annotations 模式保留用于逐事实审查且不再生成技术时序图。矩阵每行必须声明 `visibility: business|technical`；阅读层只渲染业务分支表，技术校验行保留在分析层参与覆盖但不输出，输入/结果/失败段落不再写入 Markdown。静态 gap 默认是 `analysis_required`，必须交给 Agent 按组核对；只有 Agent 的 `unresolved`、`unknowns` 或证据校验失败阻断入口。`boundary` 只允许已证明的外部依赖，不能覆盖入口写入、状态、异常、响应和真实对象。表/视图/集合、领域服务、定时任务处理器 和线程池不能成为生命线；持久化对象写入数据库消息的精确名称、中文描述和动作。只有明显过长、过大的独立业务分支才拆分，父流程不复制子流程条件、执行行为和结果；每个 branch fact 必须在图内控制块中出现。补证经适配器校验后新建运行。行为分析只能来自宿主原生子代理或明确授权的串行会话。其他协议、执行器、review、generate、update 和 allow-degraded 入口均不支持；不符合当前契约的运行须重新准备。

历史 6.9.0 使用领域 schema 10、宿主协议 5.1、adapter 6.8.0。6.9.0 在入口分析中新增可选 `change_review`，任务包及运行清单新增可选 `change_review_available`、`change_review_unavailable_reason`、`change_review_items`、`undetermined_files`、`document_body_digests`；其中任务核对项保留 `relation`。这些变更核对约束继续适用，但旧 Skill、schema、协议或 adapter 的运行按上述严格读取规则拒绝并重新 prepare，不迁移、不补字段。

当前 6.11.0 使用领域 schema 12、宿主协议 5.3、adapter 6.8.0；不改变静态适配器提取逻辑，不对语言、框架或项目专门适配。本版把源码版本统一为业务仓库完整提交 SHA：工作区映射删除 `branch`，版本锁服务条目、运行清单 `workspace`、验收读取结果和总览不再记录分支；删除 `--require-head`、`target_mode`、`source_branch`、`target_branch`。未给 `--commit` 的 `discover` 把业务仓 `HEAD` 解析一次为完整 SHA 并冻结为本次运行基线：单仓模式记录在总览 `Git 版本：<sha>` 行，QA 工作区记录在共享状态目录 `biz-flow/discovery/` 下（键含项目、服务与已提交映射绑定）；之后 `prepare`、`check --stage entries` 等阶段未传 `--commit` 时沿用该目标，不重新解析当前 `HEAD`。显式提交只要求本地存在该提交对象，不要求属于任何分支历史；`discover` 之后的业务仓新提交不使在途运行失效或改变目标，`head_drift` 仅为诊断，要纳入新提交须重新 `discover` 或显式 `--commit <SHA>`。发现记录只保存在共享状态目录，项目与业务仓内不新增持久化文件；记录随下一次未传 `--commit` 的 `discover`（取当前 HEAD）覆盖，项目、服务或已提交映射绑定变化即不匹配而被忽略，`clean --all` 清理该测试仓服务的记录及对应候选目录，不删除用户文件。增量比较取同一仓库、同一服务上次已验收的 `source_commit`，直接比较到目标的实际 diff，不要求祖先关系。含旧分支字段的配置、锁、候选和回执按不兼容格式拒绝。沿用唯一版本锁、原始宿主回执和发布事务，无第二套项目状态文件。具体结构读当前 schema 及 [behavior-evidence.md](behavior-evidence.md)、[agent-orchestration.md](agent-orchestration.md)。

`prepare` 使用本次目标侧的 entry_facts/mapping，以已验收提交为基线生成 `<run_id>.review.json`；无基线时核对项为空，目标等于基线时 `baseline_kind=accepted` 且没有变化，不回退上一基线。diff 失败或报告不可用时仍可 prepare，保留脱敏诊断、空核对项且不写报告，但最终不得 accept 或推进基线，以最终 CLI 门禁为准。collect 保存各入口非空 `change_review` 结论；没有任何核对结论的运行不写该字段，即使存在首次无基线的空报告也不能显示已核对。

当前正文摘要算法版本为 `document_body_digest_version=2`，与 `document_body_digests` 一起纳入任务包哈希绑定。缺少当前算法版本的旧运行不用于当前验收或 `up_to_date`；保留历史字节和版本锁，重新 discover/prepare，不补写标记或旧摘要。

`review-changes` 只在共享状态目录另写 `<标识>.changes.review.json`：有已验收运行时标识为已验收 run_id，否则为 target_commit 前 32 位。它不得覆盖 prepare 的 `<run_id>.review.json`，后者是 up_to_date 摘要的报告来源。无已验收运行时的 target 派生标识不是运行 ID，`clean` 不保证清理这类报告，不能把它当作运行清单删除依据。

discover、prepare、check 的 `up_to_date` 早退必须先满足当前契约、固定来源绑定和有效交互及独立复核，不能仅凭旧记录、主仓 SHA 或文档字节相同判断。来源新增、版本变化、固定材料无法重读或文件摘要漂移均不能作为同次当前有效验收。变更核对摘要读取已验收清单的 `change_review` 和 `<run_id>.review.json`。没有处置字段或报告损坏/不可读时为 `legacy_run_without_review`；报告 `target_commit` 与验收提交不一致时为 `review_target_mismatch`，`review_path=null`。只有记录及目标完整匹配时才为 `reviewed`，展示 changed_file_count、reviewed_item_count、disposition_counts 和 review_path；核对记录不授予复用，`comparison.reuse=none` 表示 CLI 未自动复用，按 analysis-policy.md 完成影响判定并满足全部沿用前提的入口仍由当前任务核对绑定后沿用已验收分析，并取得本轮新结果、新回执和独立复核。

所有运行读取入口（包括 prepare --resume）在读取业务结构前检查当前协议和 schema，再按核心 handoff schema 和当前 adapter 校验。任务包还必须属于 biz-flow 且声明当前宿主协议；哈希一致不替代契约校验。默认选择本项目最新的非 superseded 运行，若该运行不受支持则停止，不自动回退到较早的运行；需要选择另一份合法当前运行时显式提供 run-id。验收汇总只计入当前契约有效、adapter 一致、项目/文档/target/source fingerprint/mapping 匹配且文档哈希未变的 accepted 记录。拒绝旧记录时保留原始字节和版本锁，不补字段、不改版本、不迁移状态；操作员可显式清理或重新 prepare。当前 adapter 为 6.8.0；旧事实缓存失效，旧 adapter 运行在所有读取入口拒绝。`finding_id` 单值 assessment 不兼容，schema 9 接受 `finding_ids` 数组。影响结果的委托按当前 schema 提交 `delegation` 取证，结构见 [behavior-evidence.md](behavior-evidence.md)。旧锁和旧运行保留原数据，升级后明确初始化并重新 prepare。

入口扫描发现的 `coverage_gaps` 必须在总览机器区块写入 `devflow:registration-assessments` 元数据后才能关闭。每条复核固定绑定 target commit、source fingerprint、相对路径、行号、稳定 assessment ID 和源码证据：

```json
{
  "assessment_id": "RA-<sha256 前 24 位>",
  "target_commit": "<40 位提交 SHA>",
  "source_fingerprint": "<sha256>",
  "file": "relative/path",
  "line": 84,
  "conclusion": "not_an_entry",
  "reason": "...",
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

`assessment_id` 固定为 `RA-` 加 `sha256(target_commit + "\\0" + file + "\\0" + str(line))` 的前 24 位。`evidence_refs` 中每个 proof 必须来自固定提交，`content_hash` 与源码片段一致，`file` 为项目内相对路径，`declaration_id` 为完整声明身份。`not_an_entry` 只能关闭同一候选的 coverage gap；`entry` 不能直接修改入口映射，必须重新运行 discover、确认归属并重新 prepare。未决或缺证 assessment 继续阻断全范围 `check/verify/accept`；局部模块验收不得掩盖它。

升级在运行时之外显式执行：通过核心工件机制备份/归档工具拥有的旧锁与资产，保留人工内容和已确认归属，init 新版本，再恢复分类并 discover/check 对账。不得把未验收 target 写入 source.git_commit，不自动改写旧 manifest、缓存或回执。适配器与注册缓存绑定 ADAPTER_VERSION；升级后新建运行，旧运行只读对照。

## 关联测试仓与下游测试生成交接

先核对安装版帮助。关联流程使用 `devflow biz-flow <命令> --project <测试仓根> --service <服务ID>`。从测试仓已提交的 `qa/conf/config.yaml` 读取 `repositories`；含 `branch` 的旧映射明确拒绝。映射摘要只覆盖仓库字段，运行环境和测试仓分支不参与。提供 `--docs-root` 时须匹配 `docs/biz-flow/<service_id>/`。缺映射、别名或越界时停止并报告。关联测试仓流程中业务仓旧文档仅用于显式迁移；业务项目单仓模式直接生成到业务项目的 `docs/biz-flow/`。测试仓、服务、源码仓、完整提交 SHA、全仓入口范围与文档写入授权一起交接。

`discover --commit`、`check --stage entries --commit` 和 `prepare --commit` 使用显式指定的完整 SHA；`discover` 省略 `--commit` 时取业务仓当前 `HEAD` 一次并冻结为本次运行基线，之后 `prepare`/`check --stage entries` 等未传 `--commit` 时沿用该冻结目标（单仓读总览的 `Git 版本：<sha>`；QA 工作区读共享状态目录中按项目、服务、映射绑定的发现记录，映射或服务变化即忽略），不再取新的 `HEAD`；只有显式 `--commit` 才改用指定提交。discover 之后业务仓的新提交不使在途运行失效、不改变其目标，`head_drift` 只是诊断；要纳入新提交须重新 `discover`（或显式 `--commit` 重新 discover/prepare）。任何本地存在的提交对象都可作为目标，不要求位于当前分支或任何指定分支的历史；提交对象不可解析时停止。按 CLI 返回的路径审阅分类，分类确认绑定提交、源码指纹及模块映射。同仓服务共用一次全入口扫描与验收，每个入口只在归属的服务文档内定义。收集、检查和连续两次验证完成后，同仓服务文档及版本记录整批验收。增量基线与影响核对按上次验收 `source_commit` 到目标的实际差异计算，不按分支筛选，也不要求两提交有祖先关系。

同一提交主动修订时使用 `discover --refresh --project <测试仓根> --service <服务ID>`，以安装版帮助为准。来源绑定变化即使主仓提交不变也需重新准备，不能提前返回旧验收结果。已有候选时沿 `candidate_exists` 的返回路径核对。先按模块验证样张，再完成全范围验收。保留原运行证据和正式文档，按现有发布事务写入修订内容。已收集候选可核对原目标、测试仓绑定、固定来源、适配器、回执、交互与独立复核、候选摘要与发布输入后按原 `run_id` 接续验证。候选分析变化时使用新运行和真实回执。验收后清理运行提取快照，但保留固定原材料定位、源码/绑定及验证摘要，用于之后重验；原始材料失去或校验失败时只报告历史及当前不可复核，不宣称新契约验收有效。

唯一版本 JSON 在 `docs/biz-flow/biz-flow-doc-generator-version.json`，关联流程通过 `services[service_id]` 记录来源仓库、已验收提交、运行 ID 和文档摘要。交回测试仓与服务文档根、目标 SHA、本机当前契约全范围 `accepted` manifest、验证报告、版本 JSON、模块映射、总览及文档路径与摘要。核对服务条目、整锁发布来源及同次验证摘要，包含固定源与交互复核的绑定。当前 schema 12/协议 5.3 要求包括 `mermaid_render` 和 `mermaid_layout` 在内的六项门禁；任何五门禁记录均不得作为当前验收、up_to_date 或下游输入，即使标签为当前协议。旧版五门禁记录只作旧版只读历史留档，布局历史状态为 `mermaid_layout=not_run`，不转换、不重写。共享版本锁可能保留不同历史验证报告版本，但不作为当前契约下的下游验收。局部验收、缺本机报告、旧协议、来源或复核不成立、必需验证未执行或摘要漂移时，交回脱敏阻塞原因。

业务项目的单仓模式使用同一 `docs/biz-flow/` 根和全仓锁格式（顶层 `source.git_commit`，无 `workspace`/`services`）。`accept` 同样要求当前 schema 的完整 `accepted`/`generate`、无模块过滤、连续两次稳定 verify、六项门禁和 `mermaid_layout`，并写入 `accepted_report_hash` 与文档摘要；下游只读取已提交到业务仓 Git 的锁、总览和全部模块文档字节，绝不读取工作树。锁的 S（`source.git_commit`/manifest `source_commit`）是源码分析基线，操作员将已验收文档与锁提交得到 D 后由 `devflow python-api init` 或 `generate --target service=D` pin D。S==D 或 S 是 D 祖先且 S..D 只改 `docs/biz-flow/` 才接受；S..D 含其它路径或文档摘要不符拒绝，`version-check` 报 stale/blocked。缺报告、旧五项门禁、仅模块验收、手改文档或锁内记录不完整均不能作为单仓下游验收；工作树脏、未跟踪内容不改变 committed 判定。

首次使用新版发布前保存匹配的版本锁、正式文档和本机回执备份。工具降级时先在隔离副本核对成套恢复，按摘要检查其它服务条目和对应文件。`accept` 发布本地测试仓文档和验收记录。生产部署、业务执行、Git 提交与推送分别遵循所在项目和明确授权的操作流程。
