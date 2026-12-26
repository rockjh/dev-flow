# 领域集成与兼容边界

项目允许任意服务技术栈。先消费 `biz-flow-doc-generator` 已验收的业务矩阵、设计图和锁及绑定的固定提交，并通过各服务在 QA 仓已提交的离线 OpenAPI 建立请求绑定，路径和维护步骤见 [离线协议](offline-swagger.md)。业务设计、源码和独立图由各自领域管理。将接口和 E2E 测试约束分配给正确 owner。

## API 契约覆盖与场景业务结果覆盖的职责边界

- **API 契约覆盖**（`qa/api/`）：依据冻结 OpenAPI，覆盖成功响应与协议声明的失败响应，断言协议层事实：声明的 HTTP 状态、响应媒体类型、响应体结构或字段、协议声明的错误码与错误结构。场景值为 `success`、`normal`、`query`、`validation`、`authentication`、`authorization`、`file`。
- **场景业务结果覆盖**（`qa/scenarios` 或 `qa/e2e`）：依据已验收 biz-flow 业务设计，覆盖业务成功、业务规则拒绝、业务冲突、幂等/并发、依赖故障、补偿/回滚、异步终态，断言最终业务状态、同一资源回查、关联数据、消息或补偿结果。设计中的 `business_error`、`safety`、`conflict` 属于这一层，不在 API 包生成，只在覆盖索引 `excluded_cases` 记录理由。
- **判定**：预期来自 OpenAPI 或协议契约且断言落在响应契约 → API；预期来自已验收业务设计且断言落在最终业务结果、关联资源、消息或补偿 → 场景。同一接口可两层都有用例，但断言目标不重复：API 不重复证明业务最终状态，场景不枚举全部参数组合。
- **操作复用、不重复**：相同操作由 API 和 E2E 导入同一份业务封装，其序列化、空值和省略值、上传、非 JSON 及场景或独立 E2E 所需的响应按实际协议审查。已审核的 API 契约操作和封装可被场景复用，不重复维护第二套客户端；但两层用例与覆盖分别统计，不混算。API 契约覆盖只统计 `qa/api/` 契约层用例，场景业务结果覆盖单独统计。

公共头、目标和授权处理使用受控客户端与配置；服务模块不保存凭据或承载第二套运行框架。

## 固定提交的上游交接

1. 先核对独立测试项目、各服务仓库及授权范围，按 [Git 版本](version-management.md) 固定目标。新服务登记后、任何生成前，先运行只读 `devflow python-api version-check --project <独立测试项目> [--target service=fullSHA]`。按真实仓库去重，把同一 SHA 供该仓库的所有服务使用。先读 `changed_files`、`affected_scenarios`、`affected_custom` 判断本次增量影响，并核对 `target_commit`、`biz_commit`、`test_commit`。只有完整验收的文档和已封印的测试输入可以分别作为 `biz_commit`、`test_commit`。登记 pin 无法证明测试已生成。
2. 根据 `biz_status`、`next_action`、实际输入及作用域决定下一步。`accepted` 时复用文档。`up_to_date` 仍需确认本次涉及的协议、业务包归属、脚本、项目依赖和场景未变，并检查[覆盖状态](coverage-manifest.md)。`update_tests` 时确认冻结输入已就绪，再准备测试候选。同一 SHA 的验收批次变更也要核对已封印的验收回执和摘要。只读查询返回差异与建议。
3. `stale`、`missing` 或 `unaccepted` 时，先核对测试仓文档写入授权。主 Agent 在宿主切换到 `biz-flow-doc-generator`，传入测试仓、服务、只读业务仓路径、固定完整 SHA、全仓入口范围和权限。分支名、最新/历史模式不再属于交接身份。缺授权、手改、归属不明或锁不兼容时，报告受影响的仓库、服务、目标和诊断，暂停相关工作。
4. 核对安装版 `devflow biz-flow` 支持 `--project <独立测试项目> --service <服务ID>`。其文档写入测试仓 `docs/biz-flow/<service_id>/`。必要时 `init`，再用同一绑定运行 `discover --commit <固定SHA>`、`check --stage entries --commit <固定SHA>`。展示完整分类和不确定项，取得或复用有效确认，`prepare --commit <固定SHA> --confirm`。省略 `--commit` 时只取业务仓当前 `HEAD` 一次并冻结；显式提交只要求本地存在该提交对象。宿主真实派发、等待及收集，完成 `collect`、`check`、连续两次成功 `verify` 和 `accept`。遇到失败先定位并修复，重新 `check` 及两次 `verify` 后才调用 `accept`。用户明确要求修订同一提交时，按安装版帮助使用 `discover --refresh --project <测试仓根> --service <服务ID>`。
5. 再对同一目标执行 `version-check`，核对匹配的规范仓库及文档根、目标提交、唯一 biz-flow 版本锁及验收摘要、模块映射、总览和全部模块文档摘要、本机全范围 `accepted` manifest 及其验证报告。按报告版本核对全部必需门禁。原摘要和绑定仍有效的旧版正式五项报告可继续使用，布局标记为 `mermaid_layout=not_run`。新版报告必须通过 `mermaid_render` 和 `mermaid_layout`。仅 Markdown、仅模块验收、缺少本机记录、必需渲染未执行或材料被改都无法建立验收，包括 `contract-draft`。必须收齐所有依赖仓库的验收才能继续 [测试候选与发布](incremental-generation.md)。

## 不兼容升级与旧项目重建

### 单仓业务仓上游

没有 QA 工作区映射的单仓测试项目，只从业务仓固定提交 D 读取上游，不读取工作树、暂存区或未跟踪文档。操作员先在业务仓用 `devflow biz-flow` 完成当前六项门禁和 `mermaid_layout` 的全仓验收并 `accept`，提交文档、版本锁和锁内记录得到 D；随后在独立测试项目 `devflow python-api init --project <项目> --service <服务> --source-root <业务仓>`（无 `--workspace`，pin HEAD=D）或用 `generate --target <service>=D` 更新 pin。`version-check` 的 `biz_commit` 是锁中的源码分析基线 S，`target_commit` 是 D/T；只有 S==D 或 S 是 D 祖先且 S..D 只改 `docs/biz-flow/` 才接受，含其它文件变化为 stale。单仓验收同样要求当前 schema 的完整 accepted/generate 无模块过滤记录、两次稳定 verify、六门禁（含 `mermaid_layout`）、layout 覆盖、有效交互复核、任务包与验收报告摘要；缺项、旧五项门禁、仅模块验收、手改文档、缺 `verify.json` 或 `tasks.json` 都拒绝。单仓 OpenAPI 用 `generate --openapi <业务仓相对路径>` 从 D 的固定快照读取；`--openapi` 对 workspace 和 check/run/init 仍不可用。单仓没有 QA 映射，因此独立 E2E、自定义任务和 QA 工作区 mock 策略不适用；需要这些能力时使用 QA 工作区模式。

QA 工作区升级本版时必须先由操作员在运行时之外归档旧锁、旧生成物和本机回执；将已提交的 `qa/conf/config.yaml` 删除 `branch` 字段并提交，再按当前规范重新初始化。`init --workspace` 只用于首次创建工作区映射，已有新映射时自动按工作区登记。含 `branch`、`target_mode`、`source_branch`、`target_branch` 等旧字段的配置、版本锁、候选和回执明确拒绝，不转换、不双读。

单仓与工作区使用同一核心信封、退出码、固定提交证据和脱敏边界。不能把工作树中的未提交验收、旧五项报告、仅模块文档或未经提交的锁当作下游输入；诊断只提示原因，不自动提交、改写文档或回退。

本领域只接受当前公开命令 schema、当前持久化工件、当前锁和当前 API 数据格式，版本及工件字段以已安装 `devflow schema` 和 `version-check` 的权威返回为准。公开 schema 与持久化工件各有领域版本，按实际改变分别提升；不因工具发布版本或源码 SHA 未变而接受旧数据。旧版锁、旧布局目录、旧 API 数据文件、内联入参及新旧混放均明确拒绝：不读取为有效输入，不回退，不隐式改写或删除，不开发替代适配器、转换脚本或双版本运行。错误只提示不支持与按新规范重建。

重建由操作员在运行时之外完成，不提供自动转换步骤：

1. 确认当前已提交基线与旧生成资产归属、保留范围和用户授权；未归属文件、手工改动或处置未确认时停止，不删除。
2. 由操作员保存历史记录、原版本与报告并做可恢复快照；在运行时之外移出已确认的旧生成资产和旧锁。它们只作独立归档与人工查证，不作为新运行时输入。
3. 保留有效的 `qa/conf/`、`qa/env/`、`qa/openapi/`、`docs/biz-flow/` 及人工资产；按当前规范用 `init` 重建受影响的服务映射、索引与唯一版本文件。若共享锁还绑定现行 QA 场景包、独立 E2E 或自定义任务，按当前规范重新审核并登记其有效资产和依赖，不读取旧索引补字段。
4. 用 `version-check` 核对当前上游验收和冻结输入，再按[候选和发布](incremental-generation.md)以当前规范重新生成、审核并发布。重新验收业务文档、重建并审核 QA 后，旧文件不得留在 pytest 收集范围。原报告保持原归属与绑定。静态通过不等于实际运行通过，运行及副作用仍须另行授权。

独立 E2E、QA 场景包、自定义任务及其正式入口和专用数据契约继续按现行能力运行，不因本次 API 契约分层与数据契约变更而改写，也不与 API `data.json` 混用。自定义任务（`--suite custom`）保持现状，只复用已审核且可运行的正向 `success`/`normal`/`query` 用例，不纳入异常扩展。若恢复旧工程，由操作员按归档完整恢复匹配的旧工具版本及资产，不能让新版读取旧资产。依据已安装 `devflow python-api` 的帮助和领域 schema 选择工作流。工具未提供的能力需报告；不以旧域命令或临时网络执行冒充新领域执行和验证。隔离示例仅能验证对应样例链路。
