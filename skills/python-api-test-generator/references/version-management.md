# Git 版本与 QA 所有权

先对照安装版帮助。用 `devflow python-api init --project <独立测试项目> --workspace --service <服务标识> --source-root <现有业务Git仓库>` 登记工作区首个服务；已有新版已提交工作区映射时自动沿用工作区模式。后续服务指向同一测试仓，映射只登记业务仓路径。`init` 可补建缺少的 `pyproject.toml`、`README.md`、`.gitignore`。新映射提交后生效。正式项目入口统一使用同一 `--project`，不提供旧目录或旧布局入口。已确认归属的旧生成工件与旧锁由操作员在运行时之外归档后按[不兼容升级与重建](integration-policy.md#不兼容升级与旧项目重建)重建，现有历史记录保留但不作为有效输入。

`init` 和 `generate` 在输出与任一已登记业务源 Git 仓库同路径或互为父子路径时拒绝操作。另选不重叠的测试项目路径。业务仓库只提供已提交的证据。CLI 不执行 `git init`，用户可对测试项目独立做版本管理。

以下路径均相对于独立测试项目根。`qa/contracts/python-api-test-generator-version.json` 是唯一版本文件，记录 `skill=python-api-test-generator`、`skill_version`、领域 `schema_version` 和 `artifact_root=qa/contracts`。领域 schema 独立于发布版本，公开命令 schema 与持久化工件 schema 分别按实际改变提升并统一读写校验；具体当前值只以安装版 `devflow schema` 和 `version-check` 为准。业务版本、状态、各服务仓库提交、设计/协议和资产指纹以当前运行版本认可的锁结构为准。`qa/contracts/qa-lock.yaml` 单独维护 QA 状态和生成摘要。只接受当前 schema 与当前工件格式：旧版本锁、旧目录、旧数据文件和内联入参明确拒绝，不迁移、不转换、不回退，也不因源码 SHA 未变而判为 `up_to_date`。唯一版本文件路径不变，不保留双套状态。

QA 工作区模式从测试仓当前提交读取 `qa/conf/config.yaml` 的 `repositories`；每条映射含 `service_id` 和相对测试仓根的 `path`。顶层 `branch` 是已移除的旧字段，含该字段的旧映射明确拒绝，不静默忽略。登记新服务时保留已有默认环境，不改其他服务。重复键、相互歧义的路径或同名冲突停止。测试仓可处于任意分支或 detached HEAD，仍只读取当前已提交的 `HEAD` 快照；缺已提交映射时停止。暂存、未提交修改或删除、未跟踪文件以及业务仓当前检出分支只作诊断。已验收工件须核对记录与摘要。

无 `--workspace`、测试仓也没有已提交 `qa/conf/config.yaml` 映射时是单仓模式：`init --project <独立测试项目> --service <服务> --source-root <业务仓>` 只写版本文件 `repositories`，固定业务仓当前 `HEAD` 的完整 SHA 与树摘要，不写 `qa/conf/config.yaml`。单仓不从工作树读取 `docs/biz-flow/` 或版本锁，只读取 pin 提交 D 的 Git blob；业务仓工作树的暂存、未提交、未跟踪内容不改变判定。D 必须包含已验收的 `docs/biz-flow/` 全仓文档和 biz-flow 版本锁；当前单仓验收与 QA 工作区同级，要求当前 schema 的完整 `accepted`、`generate`、无模块过滤、连续两次稳定 verify、六项门禁（含 `mermaid_render` 与 `mermaid_layout`）、当前 adapter、有效交互复核、任务包和 `accepted_report_hash`。文档摘要、总览/全部模块摘要或几何报告不匹配、缺报告、旧五项门禁、仅模块验收或手改文档均拒绝，不回退读取工作树。

单仓锁的 `source.git_commit` 是源码分析基线 S（完整 40 位 SHA），D 是 pin 的文档提交，不要求 S 等于 D。S 等于 D，或 S 是 D 的祖先且 S..D 只修改 `docs/biz-flow/` 下路径时才接受；S..D 含任何其它路径变化时拒绝为 stale。`version-check` 非工作区模式同样读取目标提交 T 的固定锁/文档快照：接受时 `biz_commit` 报 S、`target_commit` 报 T；T 改了非 `docs/biz-flow/` 文件或文档摘要不符时 stale/blocked。`accept` 只在工作树发布文档与锁，操作员须先提交得到 D，再 `init` 或 `generate --target <service>=D` 绑定 D。更新目标不提供 `--commit`/`--force`。

先用只读 `devflow python-api version-check --project <独立测试项目> [--target service=fullSHA]` 核对映射、`target_commit`、`biz_commit`、`test_commit` 及实际变更。未指定目标时在命令开始时将业务仓当前 `HEAD` 解析一次为完整 SHA 并冻结；显式目标只要求该完整提交对象存在于本地，不要求属于当前分支或任何指定分支的历史，不再有 `--require-head` 或最新/历史模式。提交对象不可解析或同仓目标冲突时列出受影响服务并停止相关范围。相同仓库和 SHA 只核对一次。`version-check` 不输出 `target_branch`。业务源码仓的目标提交在 `generate` 或候选开始时冻结为完整 SHA；执行期间业务仓再有新提交，不改变在途候选或目标，也不使候选失效，发布仍写冻结的 SHA，这些新提交由下一次 `version-check` 或 `generate` 作为新目标（新候选、新基线）处理。测试仓（QA 仓）的已提交 `HEAD`、映射和输入绑定仍按现有规则复核，不适用业务源码目标的冻结规则。

Git 取材同时固定 QA 仓当前已提交快照和业务仓目标 SHA。版本锁在 `seal.bindings["service:<service>"].openapi` 记录 `path`（QA 仓内 `qa/openapi/<service>/openapi.json`）、`qa_commit`（可读取这份协议的 QA 提交）、`source_commit`（已核对的冻结业务源码提交）和 `sha256`（协议原始字节摘要）。原始字节相同可复用先前的 `qa_commit`。字节变化须由操作员在 QA 仓提交新版本后才能取材，`source_commit` 始终与本次核对的冻结业务提交一致。不再有独立于 QA 仓协议路径的旧项目协议入口，也不从业务仓旧布局读取协议。

单仓模式没有 QA 仓协议路径：`generate --project <独立测试项目> --service <服务> --openapi <业务仓相对路径>` 从固定提交 D 的快照取业务仓内 OpenAPI，绑定在 `seal.bindings["service:<service>"].materials.openapi`（`relative_path`、`sha256`），不接受 `--openapi` 的 `check`/`run`/`init` 或 QA 工作区 `generate`。单仓 `generate --prepare --target <service>=D [--openapi <路径>]` 可冻结并返回候选，准备后 `HEAD` 前进不影响固定目标；缺省 `--openapi` 时复用已封印材料路径。单仓只支持当前 API 契约业务包流程（API 契约层用例；场景业务结果覆盖属于 QA 场景包或独立 E2E，单仓不适用），独立 E2E、自定义任务等需要 QA 工作区映射。

候选绑定测试仓当前已提交 `HEAD`、映射摘要、来源仓库、目标提交和 Git 树摘要。接受或发布前复查这些绑定：测试仓提交、映射、候选文件或输入摘要变化时拒绝发布；仅切换测试仓分支名不改变绑定。业务仓当前检出分支、`HEAD` 前进或进入 detached HEAD 不改变已冻结目标，但目标提交对象必须仍可解析。映射摘要仅取规范化后的仓库字段。环境选择独立，执行指纹绑定实际环境。交接禁止自动 fetch、checkout 或代用户提交。更新在候选内推进。基线和发布时机见[增量](incremental-generation.md)，上游验收见[集成](integration-policy.md)。
