---
name: python-api-test-generator
description: 根据已验收的业务设计、离线 OpenAPI 和固定提交，为任意技术栈的服务设计、生成和维护 Python API 契约测试、场景业务结果测试与端到端测试。使用 devflow python-api 检查候选，经独立授权后执行并核对脱敏回执。
---

# Python API 与端到端测试

从调用方目标出发，先理解调用方目标及能证明目标达成的可观察结果。API 契约覆盖依据冻结 OpenAPI，场景业务结果覆盖依据已验收业务设计，两者分别统计、不混算。初筛的待确认项是查证起点。协议缺少预期、材料未套模板或提取不完整时，主动查阅已授权的固定提交源码、已验收设计、离线协议或既有测试，自主决定查证路径、深度和用例写法。禁止绑定项目特征、按实现语言解析业务语义，或规定阅读顺序和次数。

## API 契约用例与场景业务结果分层

- API 契约覆盖追求接口契约覆盖：依据冻结 OpenAPI，覆盖成功响应与协议声明的失败响应（validation、authentication、authorization、file 等），断言是协议层事实：声明的 HTTP 状态、响应媒体类型、响应体结构或字段、协议声明的错误码与错误结构。协议未声明失败响应时不猜状态码，只记为契约缺口或待确认。协议只声明状态码、未声明响应体结构时仅断言状态码，不编造业务字段或业务码；不再要求 API 契约用例做业务结果回查或业务成功断言。
- 场景业务结果覆盖追求业务结果覆盖：依据已验收 biz-flow 业务设计，覆盖业务成功、业务规则拒绝、业务冲突、幂等/并发、依赖故障、补偿/回滚、异步终态等业务结果，断言最终业务状态、同一资源回查、关联数据、消息或补偿结果。设计里明确的业务拒绝、冲突、补偿属于场景业务结果范围，不属于 API 契约包。
- 判定规则：预期来自 OpenAPI 或协议契约且断言落在响应契约 → API；预期来自已验收业务设计且断言落在最终业务结果、关联资源、消息或补偿 → 场景。同一接口可两层都有用例，但断言目标不重复：API 不重复证明业务最终状态，场景不枚举全部参数组合。
- API 业务包（`qa/api/`）可生成的 API 契约层场景值为 `success`、`normal`、`query`、`validation`、`authentication`、`authorization`、`file`。属于场景业务结果层的 `business_error`、`safety`、`conflict` 不出现在 API 可执行脚本、`data.json` 或待补集合中，只在覆盖索引的 `excluded_cases` 记录理由（“场景业务结果层：…分支由场景测试覆盖”），不计入 API 契约覆盖的通过、待补或应执行，由场景测试（`qa/scenarios` 或 `qa/e2e`）覆盖。设计规则若标为非 API 契约层场景，同样按场景业务结果层记录。
- 脚本文件名和测试函数均用 `test_` 加中文动作、业务对象和可验证结果。保留必要的业务缩写和稳定 `case_id`；重名按条件或效果区分，不使用随机后缀或只加一个中文字。
- 证据充分时直接补齐候选脚本、数据和说明。交代触发条件、实际生效路径，以及哪个断言会失败：API 契约用例说明协议声明的状态、媒体类型、结构或字段中哪条断言会失败；场景业务结果用例说明最终业务状态、关联资源、消息或补偿中哪条断言会失败。复用结论前核实当前场景的适用条件和例外。查证后仍有冲突或缺口时保留已查依据、所缺事实和影响，继续独立部分。合并同类问题，仅询问现有材料无法回答且会改变结论的事项。禁止把现状观察写成业务规范，禁止要求用户新增配置、映射或改写材料来适配生成器。`characterization` 仅能证明当前实现，不计入规范覆盖。
- 每个有测试脚本的 API 业务包只在同级维护一份 `data.json`，按稳定 `case_id` 和步骤 ID 归集全部静态入参（API 契约异常入参同样放 `data.json`）。脚本用 `case_data()` 读取当前用例的数据副本，不写死请求样本；方法、协议路径模板、调用次序、动态关联、断言和恢复留在 Python 中。上传样本放在本包 `data/` 并由 JSON 引用。凭据、环境地址和运行产生的 ID、原值由受控运行环境或当次上下文管理，不写入 JSON。详细约定见[工件规则](references/qa-artifact-policy.md)和[数据准备](references/fixture-policy.md)。
- 写入类（非只读方法）用例仍需审核写入影响、资源归属、清理与恢复；未审核的写方法用例保留 `pending`，不能凭“预期拒绝”就免清理。新增、修改、删除在清理前用关联查询验证同一目标属于场景业务结果层要求；API 写入契约用例同样安全准备专属数据并保存恢复依据，无论断言成败都在 `finally` 中清理或还原，再精确复查恢复结果。恢复回查与业务回查分开记录，恢复失败单独报告。不能证明准备、清理或安全恢复时，查证后仍缺证据则只报缺口，不交付空脚本。

按[查证规则](references/case-matrix.md)和[覆盖索引](references/coverage-manifest.md)复核。`contract-draft` 保留 `pending` 并排除执行，所选 `full-matrix` 对当前 API 契约范围有未决项则阻塞；两者只表示完成度档位，不是正负向开关。覆盖报告 `scope` 为 `api_contract_only`，场景业务结果覆盖单独统计，不混算。

## CLI 与交付门禁

使用已安装的 `devflow python-api <命令> --project <独立测试项目>`，核对 `--help` 和 `devflow schema`。业务仓只读，正式资产限定在独立测试仓 `docs/biz-flow/` 和 `qa/`，交接用 CLI 返回的 `~/.local/state/devflow/` 工件。工具能力缺失、仓库重叠、授权不足或门禁失败时停止相关操作。

- 冻结已提交的 `qa/conf/config.yaml`、同一固定 SHA 的全仓 biz-flow 验收和 QA 已提交的 OpenAPI。生成或补齐前先做增量预检：用只读 `version-check` 读取 `changed_files`、`affected_scenarios`、`affected_custom`，再 `generate --prepare` 读取 `changed_modules`、`skipped_modules`、`changed_endpoint_ids` 等实际影响；只对变更模块、受影响场景和待复核项展开具体分析，未变模块沿用已封印结果，不重新全量扫描。`version-check` 的文件清单是原始 diff，最终影响以模块指纹结果为准，基线或 diff 不可用时不猜影响、不跳过。遵循[版本与归属](references/version-management.md)、[上游交接](references/integration-policy.md)、[离线协议](references/offline-swagger.md)和[增量发布](references/incremental-generation.md)。`generate --prepare` 自动续做未查证范围，显式 `--revisit-pending` 可重开已查证未决事项。
- 没有 `qa/conf/config.yaml` 映射的单仓测试项目：`init --project <项目> --service <服务> --source-root <业务仓>` 不写工作区映射，只固定业务仓 HEAD（完整 SHA）并写版本文件。工作区首次登记用 `init --workspace`；已提交的新版映射会自动沿用工作区模式。业务仓库的完整提交 SHA 是唯一源码版本，任何本地存在的提交对象都可作为目标，不按分支或历史模式选源码；未给 `--target` 时只取业务仓当前 `HEAD` 一次并冻结。上游只读 pin 提交 D 中已提交的 `docs/biz-flow/` 和锁（同一固定提交的六项门禁、layout、完整全仓验收）；`generate --openapi <业务仓相对路径>` 从 D 的固定快照取协议，`--target <服务>=D` 更新 pin。单仓无 QA OpenAPI 路径，workspace 仍拒绝 `--openapi`；详见[版本管理](references/version-management.md)和[上游交接](references/integration-policy.md)。
- 在 `candidate_project` 冻结归属。按[业务包委派](references/parallel-generation.md)和[场景 owner](references/native-scenario-owners.md)交接。独立包达到两个时默认原生委派，按宿主槽位使用最多 10 个子代理（主 Agent 不计入）。owner 独占整包（含唯一 `data.json`）、脚本、文档和真实回执；主 Agent 复核证据、实际影响和所有权，管理共享资产、索引及锁。修改入参走候选复核和重新绑定；包、数据与脚本摘要必须一致。串行接管须明确授权。先静态检查 API、冻结可复用操作，再按[端到端工作流](references/e2e-workflow.md)审核跨包场景，经候选 `check` 后依授权 `publish-update`。
- 按[工件规则](references/qa-artifact-policy.md)一业务包一份 Markdown，关联中文脚本、用例、数据和图。依赖和恢复按需查阅[项目 Mock](references/mock-controls.md)、[控制面](references/discovery-and-control-policy.md)、[数据准备](references/fixture-policy.md)及[数据库](references/database-access.md)。生成、修改或验证时序图前必读本地[公共图规范](references/diagram-conventions.md)，渲染后运行 `scripts/verify-layout.mjs`，门禁失败停止交付。
- 需要直连 MySQL、Redis、Elasticsearch、Kafka 或 SQLite 观察、准备及清理数据时，阅读[数据库与组件观察、准备及恢复](references/database-access.md)。只通过 `component_observe`、`component_prepare`、`component_cleanup` 调用，静态入参留在 `data.json`，连接和授权登记在 `qa/env/<环境>.yaml` 的 `data_sources`；不写原始 SQL、不生成 `controls.json`。写入必须另有当前测试环境的副作用授权，恢复失败或归属不明时停止并报告。
- 生成、静态检查、导入和收集的业务 I/O 为零。执行及副作用须另行授权。按[环境与授权](references/execution-config.md)、[执行入口](references/execution-script-policy.md)及[回执与恢复](references/execution-evidence.md)核对实际作用域。副作用不明时停止相关执行，生产或受保护目标一律停止。`test` 和 `uat` 合法批次由用户本人在已交还的交互终端输入 `确认执行<环境>环境` 并回车。按[自定义任务](references/custom-task-policy.md)显式选择 `--suite custom --service <主服务> --task <任务>`，排除在全量和常规 pytest 收集之外。

保留核心信封、退出码、模式、所有权和脱敏。唯一版本文件为 `qa/contracts/python-api-test-generator-version.json`，`qa/contracts/qa-lock.yaml` 记录状态，按[版本同步](references/version-sync-policy.md)核对 `skill_version` 与领域模式。分别报告版本、API 契约覆盖、场景业务结果覆盖、静态检查、运行和恢复，附 CLI 返回的权威脱敏路径。采用项目术语和使用者的文档语言；覆盖报告按 `api_contract_only` 只描述 API 契约范围，场景业务结果覆盖单独报告。

## 不兼容升级与旧项目重建

本版是严格不兼容的领域升级：公开命令 schema、受影响的持久化工件和复核回执只接受当前版本与当前格式，以已安装 `devflow schema` 和 `version-check` 的实际返回为准。只接受中文业务脚本、同级 `data.json` 和当前目录、当前锁结构。旧版锁、旧目录、旧数据文件、内联入参及新旧混放均明确拒绝，不读取为有效输入，不回退、不隐式改写或删除；旧版本不能因源码 SHA 未变而被判为 `up_to_date`。

不提供自动转换或旧格式适配入口。操作员在运行时之外确认旧生成物归属、保存历史记录与可恢复快照、移出已确认的旧生成资产及旧锁，保留有效的 `qa/conf/`、`qa/env/`、`qa/openapi/`、`docs/biz-flow/` 和人工资产，再按当前规范初始化并重新生成。共享锁还绑定现行 E2E 或自定义任务时，按当前规范重新审核、登记其有效资产和依赖，不读取旧索引补字段。旧文件不得留在 pytest 收集范围；归属不明或没有安全恢复依据时停止重建。独立 E2E、QA 场景包和自定义任务继续按各自现行契约运行，不与 API `data.json` 混用。

## 独立 E2E 模式

项目以 `<项目>/qa/e2e/` 为独立 E2E 资产根（`analysis/`、`configuration/`、`scenarios/<中文场景>/`、`docs/e2e/`、`checks/`、`artifacts/`、`shared/`），只通过 `devflow python-api` 的独立 E2E 子命令操作，不保留已移除的独立 E2E 入口或独立 E2E Skill。需要建立或续做独立 E2E 工程时：用 `devflow python-api e2e-init` 初始化资产与模板，用 `e2e-discover` 只读发现设计与正式协议，用 `e2e-generate` 物化分析产物和场景起始资产，用 `e2e-check --gate <stage>` 按有序门禁验收并用 `--host-results <交接JSON>` 收集原生/串行所有者结果，用 `e2e-source-status` 只读比较源码基线与当前仓库状态，用 `e2e-run` 在另行授权后执行静态、冒烟、业务与恢复检查。版本锁统一为 `qa/contracts/python-api-test-generator-version.json`，E2E 业务字段位于其 `e2e` 段；领域 schema 为 `python-api.e2e.*`，危险控制授权使用 `PYTHON_API_E2E_*` 环境变量。生成前必读[独立 E2E 工作流](references/standalone-e2e/workflow.md)，并按需阅读同目录的[发现与控制](references/standalone-e2e/discovery-and-control-policy.md)、[场景工件](references/standalone-e2e/scenario-artifact-policy.md)、[原生场景所有者](references/standalone-e2e/native-scenario-owners.md)、[执行配置](references/standalone-e2e/execution-config.md)、[执行入口](references/standalone-e2e/execution-script-policy.md)、[执行证据](references/standalone-e2e/execution-evidence.md)、[数据库](references/standalone-e2e/database-access.md)、[夹具](references/standalone-e2e/fixture-policy.md)、[集成](references/standalone-e2e/integration-policy.md)、[版本管理](references/standalone-e2e/version-management.md)和[版本同步](references/standalone-e2e/version-sync-policy.md)。独立 E2E 的生成同样不授权远程测试、数据库改写、消息发布或部署；需执行时另行核对授权。 独立 E2E 的组件直连不新增原语：场景 `controls.component_controls.operations` 绑定静态业务数据和已审步骤，由 `e2e.runtime` 的 `component_observe/prepare/cleanup`（只传 `scenario`、`scenario_context`、`project_root`、`operation_id`）经共享内核执行；环境必须显式开启 `safety.component_controls_allowed`，并按[数据库访问](references/standalone-e2e/database-access.md)另获运行授权与目标/资源白名单，`cleanup_scenario` 统一恢复并区分 Kafka 留存。旧 `database_control` 不转换、不改语义。上文以 `--suite e2e`、`qa/scenarios/<主服务>/<场景包>/` 描述的 QA 测试仓场景包流程仍然保留，与独立 E2E 模式不要混用。

## Git 已提交快照门禁

证据只读按版本规则冻结的已提交快照。暂存、未提交及未跟踪内容只作诊断。基线缺失或不可解析时停止。成功后清理仅供过程使用的临时工件，保留有归属的资产、锁、权威报告和恢复证据。

业务源码仓的目标提交在 `generate` 或候选开始时冻结为完整 SHA；执行期间业务仓再有新提交，不改变在途候选或目标，也不使候选失效，发布仍写冻结的 SHA，这些新提交由下一次 `version-check` 或 `generate` 作为新目标（新候选、新基线）处理。测试仓（QA 仓）的已提交 `HEAD`、映射和输入绑定仍按现有规则复核，不适用业务源码目标的冻结规则。
