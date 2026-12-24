# 独立业务包的原生委派

独立业务包达到两个时，主 Agent 先一次冻结完整授权集合与归属，再按 `service/module` 使用原生宿主工具分派。单包可以直接按证据设计。同一候选由 CLI 返回 `candidate_project`，owner 独占其包及任务许可的 state 路径；API 业务包的整包范围包括唯一业务 Markdown、同级唯一 `data.json`、全部中文 `test_*.py`、`data/` 样本和图内容。共享配置、公共 fixture、其他包、全局索引、锁和正式资产由各自 owner 管理。调整主归属先交主 Agent 审核。

```text
devflow python-api worker-start --project <candidate_project> --delegate --scope <服务>/<业务包>
devflow schema python-api.worker-task-package
devflow schema python-api.worker-result
devflow schema python-api.worker-submission
devflow python-api worker-check --project <candidate_project> --scope <服务>/<业务包> --run-id <run-id> --receipt <state-receipt>
devflow python-api worker-merge --project <candidate_project> --run-id <run-id> --package-hash <task-package-hash>
```

1. 对照安装版帮助和领域 schema。每个已冻结包可指定一个 `--scope`。`tasks_prepared` 仅表示等待实际派发。CLI 负责准备与校验，主 Agent 用当前会话宿主工具派发、等待、收集，并核对实际写入者。
2. 原生同时分派上限取 10、宿主可用子代理槽位与就绪任务数的最小值，主 Agent 不计入。单槽位使用原生顺序。空闲代理可绑定新的 task/attempt。同一写入范围同时只有一个 owner。共享工作区的提示词限制须如实记录。
3. Owner 按[分层矩阵](case-matrix.md)主动核实初筛项，只交付 API 契约层用例（`success`、`normal`、`query`、`validation`、`authentication`、`authorization`、`file`）；场景业务结果层分支（`business_error`、`safety`、`conflict` 等）只记入 `excluded_cases` 理由，不在 API 包生成脚本、数据或待补项。在候选直接编写有据的中文脚本、整包唯一 `data.json` 和包文档：静态入参（含 API 契约异常入参）按 `case_id`、步骤 ID 组织，脚本用 `case_data()` 读取；API 契约断言按协议声明的状态、媒体类型、响应结构或字段、错误码与错误结构，不强制业务回查；写入类用例仍需安全准备、清理、恢复并区分恢复回查与业务回查，未审核的写方法用例保留 `pending`。未通过验证前不得用空数据、空脚本或只查返回码的用例凑覆盖。无可执行用例的包仍须查证和提交回执，可仅交结论，禁止制造空壳文件。回执须绑定真实 run、task、owner、attempt、包、输入、文件摘要、改动路径和可查工具记录；有写入或额外只读回查证明时同步提交当前契约要求的证据。失败重试追加记录，跨 run、摘要陈旧、越界和冲突均拒绝。只有宿主活动重叠可证实时报告并行。时间不可得则保留未知。
4. 工具缺失、宿主禁止、槽位不足、启动失败及任务失败分别记录。槽位不足可原生分批。不可恢复且无明确串行授权时停止，有授权时按安装版 serial 契约使用新运行，引用精确范围及真实选择，保留失败历史及真实零子代理记录。
5. 主 Agent 复核每条结论与冻结资料、脚本、唯一 `data.json` 和冻结的 API 契约层范围的双向对应，确认共用结论的适用条件以及受控生效证明。收齐后核对每个用例数据键、内联业务常量、协议契约断言、恢复步骤和 `excluded_cases` 理由；汇总或修改包内数据时确保整包仍由唯一 owner 写入并重新绑定摘要。收集不全报 `partial`。`worker-check` 通过并收齐后合并候选、静态检查 API，冻结复用操作，再交[场景 owner](native-scenario-owners.md)。写入、候选合并、静态检查和有授权的运行分别报告。

## 查证结论

业务 API 包使用 `python-api.worker-result` schema 的可选 `reviews` 列表，随原 `worker-check --receipt` 交接。按照任务中已冻结的用例和接口记录结论。

| 字段 | 含义 |
| --- | --- |
| `case_id`, `endpoint_id` | 冻结任务中的稳定用例和原操作。 |
| `status` | `resolved` 已有充分依据（不再限定正向），`unresolved` 查证后仍缺事实，`conflict` 来源冲突，`characterization` 仅能确认当前实现。只有 `resolved` 且属于 API 契约层、满足协议契约断言与恢复证据的用例才可执行；`characterization` 不计入 API 契约覆盖。 |
| `basis` | `explicit`、`derived` 或 `unknown`。 |
| `conclusion` | 结论或缺口，说明相关条件、可观察结果或影响。 |
| `sources` | 非空引用数组。每项含 `kind`（`source`、`test`、`design` 或 `protocol`）、`file` 和从 1 起计的 `line`，可带 `end_line` 及文件 `sha256`。路径用 `/` 分隔。`source` / `test` 相对于所属业务仓，`design` 相对于验收文档根，`protocol` 使用 `qa/openapi/<service>/openapi.json`。 |
| `question` | 尚需回答的最小问题。`unresolved`、`conflict` 和 `characterization` 必填。 |
| `effect`, `conditions` | 可选的实际操作影响。`effect` 取 `read`、`write` 或 `unknown`，提供时必须有非空 `conditions` 及实际 `source` 证据。由主 Agent 复核具体操作与适用范围。对非主操作且用于业务回查、需要额外证明只读性的查询，按当前 worker 契约及领域 schema 绑定用例、操作和请求条件的来源与影响；不能继承主写接口的读写结论。只接收当前契约的回执。 |

`resolved` 须保留原设计规则或提供 `design` / `protocol` 规范定位。`resolved` 和 `characterization` 至少引用一项 `source` / `test`，并使用 `explicit` 或 `derived`。影响不明时保留未决。`unresolved`、`conflict` 和 `characterization` 仅提交查证结论。冻结内容与提交均无包文件时，须提交至少一条查证结论且每条均为 `unresolved`、`conflict` 或 `characterization`。仅有查证结论的用例不计入可执行或已通过。不属于 API 契约层或明确为场景业务结果层的项只在 `excluded_cases` 保留理由，不生成可执行用例。引用失效、结论无法支持原用例、断言被削弱、缺数据键、缺协议契约断言或恢复证据、资产越界时拒绝合并并保留诊断。
