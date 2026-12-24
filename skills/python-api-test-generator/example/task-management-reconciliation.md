# 任务管理历史快照与当前对账

[当前示例](qa/) 是按新规范生成的 API 契约业务包：两个可运行的列表查询和十二条可运行的协议契约校验（缺参、非法值、越界）。历史任务管理的离线协议、业务设计、模块映射和 30 条旧用例仍由提交中的 Git blob 固定，用于说明证据来源，不再作为静态示例的旧布局文件发布。当前产物和运行证据见[示例说明](README.md)。

## 当前静态示例

[生成状态](qa/contracts/generation-state.yaml) 标明 `layout: business`、`business_schema: 4`。四个接口、八条设计规则和全部用例保留在状态中；当前生成器能够编译的两条 `query` 成功分支和十二条协议契约校验（`validation`）渲染到 [业务包](qa/api/task_service/tasks/)，其余为 `pending` 或场景业务结果层排除：

| 当前用例 ID | 设计规则 | 生成的测试 | 业务结果断言 | 数据 |
| --- | --- | --- | --- | --- |
| 当前 `LISTTASKS_GET_TASKS_TASK_LIST_PAGE` | `TASK_LIST_PAGE` | `test_list_tasks成功_设计规则_task_list_page.py` | 200、`$.page == 1`、`$.code == 0` | `page=1`、`pageSize=20`、`sort=createdAt.desc`，`X-Tenant-Id` 取自环境 |
| 当前 `LISTTASKS_GET_TASKS_TASK_LIST_EMPTY` | `TASK_LIST_EMPTY` | `test_list_tasks成功_设计规则_task_list_empty.py` | 200、`$.total == 0`、`$.code == 0` | `page=1`、`pageSize=20`、`status=completed`，`X-Tenant-Id` 取自环境 |

每项成功响应都断言精确业务值，只有 HTTP 200 不会通过；契约校验断言协议声明的 HTTP 400 与响应字段 `$.code`、`$.message`。所有脚本只从同包 [data.json](qa/api/task_service/tasks/data.json) 的当前用例步骤取入参；断言由脚本和数据的契约共同生成并核对摘要。完整工件只包括该业务包、`qa/contracts/` 的当前索引和锁、`qa/conf/`、`qa/env/` 和教学协议副本；参考对账中的旧目录、旧 `cases.yaml` 和 `parity.json` 已移出静态示例。

其余十五条分支保留为 `pending`，不生成脚本、数据或测试节点（三条成功设计分支、十二条写入方法的协议契约校验）：

| 待确认用例 | 当前待确认原因 |
| --- | --- |
| 待确认 `CREATETASK_POST_TASKS_TASK_CREATE_ACCEPTED` | 需审核写入影响、资源归属、清理与最终验证；请在业务分组 `write_scenarios` 中提供审核后的写入场景。 |
| 待确认 `GETTASK_GET_TASKS_TASKID_TASK_GET_OWNED` | 请求样例仍含 `review` 占位符。 |
| 待确认 `CANCELTASK_POST_TASKS_TASKID_CANCEL_TASK_CANCEL_QUEUED` | 请求样例仍含 `review` 占位符。 |

3 条设计预期业务错误（`TASK_CREATE_CONFLICT`、`TASK_GET_MISSING`、`TASK_CANCEL_RUNNING`，均为 `business_error`）属于场景业务结果层，在 `excluded_cases` 中只保留排除理由，不进入 API 可执行脚本、`data.json` 或待补集合，由场景测试覆盖。`contract-draft` 检查因此为 `ok`、`pending`、14 条可执行；`strict` / `full-matrix` 仍因上述待确认项阻塞。

## 教学协议与原协议的区别

当前示例把 [qa/openapi/task_service/openapi.json](qa/openapi/task_service/openapi.json) 作为合成教学协议冻结，保留原协议的四个 HTTP 操作、请求约束、响应结构（除下方教学补充）、认证和数据规则。为使设计声明的 `Business code: 0` 与当前生成器可编译的查询业务码断言对应，教学构造代码**显式补充了 `TaskPage.properties.code`**（整数，示例 `0`）并写明这是教学补充。原始固定协议没有这个字段，不能用它反推生产服务真的返回 `$.code`。

原协议另外有两类只影响教学输入、不改变协议事实的示例补充：`CreateTask.payload` 补了合法请求示例 `{"scope":"all"}`，`TaskId` 的 schema 补了一个示例 UUID。**这些补充只存在于合成教学输入，不修改历史 blob；对真实项目必须按授权取得的协议和设计独立取证。** 两个可执行查询的静态断言和 `data.json` 是当前生成器对这份教学协议及冻结设计的真实输出，不能当作未经核实的生产响应。

## 历史来源与覆盖

历史输入保存在固定 Git blob 中，不再依赖已退役的 Skill 路径。旧快照包含 4 个操作、30 个稳定 case ID、22 条协议负向校验和 8 条设计用例。8 条设计用例中，5 条成功分支属于 API 契约层（其中两条列表查询已编译，一条创建写入和两条取消/详情查询待确认），3 条为预期业务错误，属于场景业务结果层。协议契约校验中，9 条只读接口的校验已编译为可执行用例，写入方法的 12 条校验因写入影响、归属与清理未审核而保留 `pending`；另有 2 条分页边界校验进入契约层。当前结果为 14 条 API 契约可执行用例、15 条待确认和 3 条场景业务结果层排除项。旧 30 条 ID 全部可在当前 `cases` 与 `excluded_cases` 中找到；旧请求样例和负向状态断言不再作为当前产品的有效输入或验收标准。

原快照的设计规则及其当前可执行状态详见 [generation-state.yaml](qa/contracts/generation-state.yaml) 的 `rules`、`cases`、`excluded_cases` 和 `pending_cases`。表中保留的是**历史来源**，不是当前脚本清单。

## 历史 22 条协议校验

以下三组 400 响应在旧快照中断言 `$.code == INVALID_REQUEST`；列表的 `$.message` 为 `invalid query`，创建为 `invalid request`，详情和取消为 `invalid task id`。错误媒体类型使用独立的 415 断言。这些协议契约校验现为 API 契约层用例：只读接口的可执行项已渲染，写入方法的校验因写入影响、归属与清理未审核而保留 `pending`；旧依据如下：

| 原稳定 case ID | 原请求差异 | 原状态 | 原 OpenAPI 依据 |
| --- | --- | --- | --- |
| `LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID` | 从公共头合并结果省略 `X-Tenant-Id` | 400 | `listTasks`、`TenantId.required` |
| `LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID` | 显式空 `X-Tenant-Id` | 400 | `TenantId.minLength=1` |
| `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE` | `page=0` | 400 | `Page.minimum=1` |
| `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE` | `pageSize=0` | 400 | `PageSize.minimum=1` |
| `LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE` | `pageSize=101` | 400 | `PageSize.maximum=100` |
| `LISTTASKS_GET_TASKS_INVALID_STATUS` | `status=__INVALID_ENUM__` | 400 | `Status.enum` |
| `LISTTASKS_GET_TASKS_INVALID_SORT` | `sort=__INVALID_ENUM__` | 400 | `Sort.enum` |
| `CREATETASK_POST_TASKS_MISSING_X_TENANT_ID` | 从公共头合并结果省略 `X-Tenant-Id` | 400 | `createTask`、`TenantId.required` |
| `CREATETASK_POST_TASKS_INVALID_MINLENGTH_X_TENANT_ID` | 显式空 `X-Tenant-Id` | 400 | `TenantId.minLength=1` |
| `CREATETASK_POST_TASKS_MISSING_IDEMPOTENCY_KEY` | 省略 `Idempotency-Key` | 400 | `IdempotencyKey.required` |
| `CREATETASK_POST_TASKS_INVALID_MINLENGTH_IDEMPOTENCY_KEY` | 7 字符 `Idempotency-Key` | 400 | `IdempotencyKey.minLength=8` |
| `CREATETASK_POST_TASKS_INVALID_MAXLENGTH_IDEMPOTENCY_KEY` | 81 字符 `Idempotency-Key` | 400 | `IdempotencyKey.maxLength=80` |
| `CREATETASK_POST_TASKS_MISSING_BODY_TASKTYPE` | 请求体省略 `taskType` | 400 | `CreateTask.required` |
| `CREATETASK_POST_TASKS_MISSING_BODY_PAYLOAD` | 请求体省略 `payload` | 400 | `CreateTask.required` |
| `CREATETASK_POST_TASKS_INVALID_BODY_ENUM_TASKTYPE` | `taskType=__INVALID_ENUM__` | 400 | `CreateTask.properties.taskType.enum` |
| `CREATETASK_POST_TASKS_INVALID_CONTENT_TYPE` | `Content-Type: text/plain` | 415 | `createTask` 请求媒体类型及响应 415 |
| `GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID` | 从公共头合并结果省略 `X-Tenant-Id` | 400 | `getTask`、`TenantId.required` |
| `GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID` | 显式空 `X-Tenant-Id` | 400 | `TenantId.minLength=1` |
| `GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID` | `taskId=__INVALID_FORMAT__` | 400 | `TaskId.format=uuid` |
| `CANCELTASK_POST_TASKS_TASKID_CANCEL_MISSING_X_TENANT_ID` | 从公共头合并结果省略 `X-Tenant-Id` | 400 | `cancelTask`、`TenantId.required` |
| `CANCELTASK_POST_TASKS_TASKID_CANCEL_INVALID_MINLENGTH_X_TENANT_ID` | 显式空 `X-Tenant-Id` | 400 | `TenantId.minLength=1` |
| `CANCELTASK_POST_TASKS_TASKID_CANCEL_INVALID_FORMAT_TASKID` | `taskId=__INVALID_FORMAT__` | 400 | `TaskId.format=uuid` |

旧快照的逐条迁移对账不再随静态示例发布。旧 415 断言还包括 `$.code == UNSUPPORTED_MEDIA_TYPE` 和 `$.message == "content type must be application/json"`。

## 历史 8 条设计用例

| 原稳定 case ID | 原请求与精确预期 | 当前规范状态与依据 |
| --- | --- | --- |
| `CREATETASK_POST_TASKS_TASK_CREATE_ACCEPTED` | `taskType=export`、`payload.format=csv`、新 key。201、`$.status=queued`、业务码 `TASK_ACCEPTED`。规则 `TASK_CREATE_ACCEPTED`。 | API 契约待确认：当前生成器支持审核后的 `write_scenarios`，但本示例没有为任务创建提供可证明准备、归属、回查及清理恢复的证据，因此不生成写入脚本。 |
| `CREATETASK_POST_TASKS_TASK_CREATE_CONFLICT` | 同一租户重复 key、第二次 `taskType=reindex`、`payload.scope=all`。409、`$.code=IDEMPOTENCY_CONFLICT`。规则 `TASK_CREATE_CONFLICT`。 | 场景业务结果层：预期业务错误，由场景测试覆盖，不在 API 契约包生成单接口用例。 |
| `LISTTASKS_GET_TASKS_TASK_LIST_PAGE` | `page=1`、`pageSize=20`、`sort=createdAt.desc`。200、`$.page=1`、业务码 `0`。规则 `TASK_LIST_PAGE`。 | **当前可执行**；使用合成教学协议的 `TaskPage.code`，断言 200、`$.page=1`、`$.code=0`。 |
| `LISTTASKS_GET_TASKS_TASK_LIST_EMPTY` | `page=1`、`pageSize=20`、`status=completed`。200、`$.total=0`、业务码 `0`。规则 `TASK_LIST_EMPTY`。 | **当前可执行**；同上。旧 `$.status=completed` 只能作为已完成任务的过滤输入，不当作 TaskPage 响应字段。 |
| `GETTASK_GET_TASKS_TASKID_TASK_GET_OWNED` | 查询租户内已知 queued 任务。200、`$.status=queued`、业务码 `0`。规则 `TASK_GET_OWNED`。 | API 契约待确认：原样例的 `review` 路径参数没有绑定真实隔离 fixture 和归属证据。 |
| `GETTASK_GET_TASKS_TASKID_TASK_GET_MISSING` | 查询该租户不存在的有效 UUID。404、`$.code=TASK_NOT_FOUND`。规则 `TASK_GET_MISSING`。 | 场景业务结果层：预期业务错误。 |
| `CANCELTASK_POST_TASKS_TASKID_CANCEL_TASK_CANCEL_QUEUED` | 对本租户 queued 任务取消。202、`$.status=cancelling`、业务码 `TASK_CANCEL_REQUESTED`。规则 `TASK_CANCEL_QUEUED`。 | API 契约待确认：原样例的 `review` 路径参数没有绑定本次运行独占任务及恢复证据。旧快照的 `$.status=transition` 是误取，原文明确 queued → cancelling。 |
| `CANCELTASK_POST_TASKS_TASKID_CANCEL_TASK_CANCEL_RUNNING` | 对本租户 running 任务取消。409、`$.code=TASK_NOT_CANCELLABLE`。规则 `TASK_CANCEL_RUNNING`。 | 场景业务结果层：预期业务错误。 |

## 对账门禁

1. 对照固定原始设计与协议，检查当前 4 个接口、8 条设计规则和全部用例的来源、排除/待确认原因与稳定 ID。设计规则原文、历史用例和教学构造说明用于审核，不把旧快照的请求样例当作有效输入。
2. `pending` 由当前生成器及共享静态检查给出；下表的旧描述只作历史说明，执行状态以当前状态索引及实际回执为准。`contract-draft` 可保留 `pending`，`full-matrix` 遇到未决项阻塞。
3. 静态对账测试从固定 Git blob 重建并逐字节比较当前示例，核对中文脚本和函数标记、包级唯一 `data.json`、请求/断言/图/状态一致性、锁与指纹，拒绝绝对路径或凭据。受控回环执行只验证 `qa/` 副本的可执行用例，并另以 HTTP 200 但业务值错误的合成响应证明失败会报告；不访问真实服务，也不会把 15 条待确认或 3 条场景业务结果层排除项算作通过。
