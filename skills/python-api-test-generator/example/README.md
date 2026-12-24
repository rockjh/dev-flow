# 按业务包交付测试

本例展示如何按调用方目标确定脚本、断言和图。示例中的服务、路径、返回值与用例 ID 仅用于说明。实际测试取材于授权项目的已验收设计、离线协议和固定提交。

## 当前静态示例

[任务管理示例](qa/) 是当前生成器可直接复现的 API 契约业务包，包含两个可执行的列表查询和十二条可执行的契约校验（缺参、非法值、越界）：

- 业务包位于 [qa/api/task_service/tasks](qa/api/task_service/tasks/)；每个业务包有唯一一份 [tasks.md](qa/api/task_service/tasks/tasks.md)、[data.json](qa/api/task_service/tasks/data.json) 和中文 `test_*.py`。
- 脚本通过 `case_data()` 注入当前用例的入参，方法、协议路径、调用顺序和契约断言留在 Python 中；静态入参由包级 JSON 按 `case_id` 和 `business` 步骤维护。
- [qa/contracts](qa/contracts/) 只保留当前 `business_schema: 4` 的状态、覆盖索引和 QA 锁；`qa/openapi/task_service/openapi.json` 是对应冻结的教学协议，`qa/conf/` 与 `qa/env/` 只含脱敏配置。

该教学协议以历史任务管理协议为底，为演示当前可正常编译的查询用例显式补充了 `TaskPage.code` 响应字段。原冻结协议没有该字段，因此这里不把它当作原协议事实。当前生成器支持带准备、业务写入、回查、清理和恢复校验的审核后 `write_scenarios`，但本示例未提供通过审核的写入场景，所以创建分支（含写入方法的契约校验）仍为 `pending`；两条缺少受控前置数据的正向分支也保留为 `pending`，都不出现在脚本、数据或测试节点中。设计中的业务错误分支（`business_error`）属于场景业务结果层，在覆盖索引中只保留排除理由，由场景测试覆盖；API 契约包只交付协议声明的成功与失败响应。

用仓库根目录的 `python scripts/generate_python_api_example.py` 可以比较静态示例，`--write` 重建 [qa/](qa/)；静态清单及历史来源见[任务管理历史对账](task-management-reconciliation.md)。

## 从业务分支找到断言

假设设计规定库存查询在有货与缺货时均返回 HTTP 200，但显示不同的可售状态。先核实两种状态可以安全准备或从隔离样本中选出，再断言具体可售值。只验证 HTTP 200 会漏掉状态映射错误。如果请求和验证路径相同，两种输入可以参数化，共用一张图。库存变更采用不同的脚本及图，在同一业务文档中分节说明其确认和恢复。没有安全数据或可靠观察点时，将受影响用例保留为待确认。

```text
qa/api/<库存服务>/inventory/
  库存管理.md
  test_库存查询.py
  test_库存变更.py
```

文档先说明共同前提，并给出按实际工件填写的索引。测试名称、协议路径与追踪 ID 各有各的用途。

| 业务目标 | 脚本或测试方法 | 用例 | 图章节 |
| --- | --- | --- | --- |
| 查询库存可售状态 | `test_库存查询.py::test_查询可售状态` | `ITEM_AVAILABLE`、`ITEM_UNAVAILABLE` | 查询可售状态 |
| 更新库存与确认恢复 | `test_库存变更.py::test_调整数量后可查询` | `ITEM_ADJUSTED` | 更新后查询库存 |

查询场景的图可以这样表达。入口路径与响应字段仍需要对应当前协议。发布前检查实际 Markdown 中每张图的渲染与几何。

<!-- devflow: cases ITEM_AVAILABLE ITEM_UNAVAILABLE -->

```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试
    participant S as 库存服务
    activate T
    T->>S: GET /items/{id}
    activate S
    S-->>T: 返回可售状态
    deactivate S
    Note right of T: 核对状态与隔离样本对应
    deactivate T
```

端到端场景使用独立的场景工作流和独立测试集中的合成夹具；本静态示例只覆盖当前 API 业务包，不包含场景静态资产。若某场景依赖项目预置 Mock，在对应图中说明条件、依赖行为和可区分的响应，执行前核实隔离和生效证据。预置状态在图中作为前提。

## 在独立测试仓中准备候选

以实际安装版帮助及 schema 为准。选择与各业务源 Git 仓不重叠的测试仓。首次登记服务后，请操作员提交 `qa/conf/config.yaml`，再比较目标和已有验收。

```text
devflow python-api init --project <独立测试项目> --workspace --service <服务> --source-root <业务仓库>
devflow python-api version-check --project <独立测试项目>
```

如需更新 biz-flow，按授权完成该固定 SHA 的全仓验收，再运行 `version-check` 核对。按同一业务提交审查协议，由操作员提交 `qa/openapi/<服务>/openapi.json`，候选直接从测试仓提交取材。按证据确定归属，必要时随候选提交临时 `--business-plan`。参阅[上游交接](../references/integration-policy.md)和[候选流程](../references/incremental-generation.md)。

```text
devflow python-api generate --project <独立测试项目> --target <服务>=<完整SHA> --prepare --suite api --service <服务> --coverage-profile contract-draft
devflow python-api check --project <candidate_project> --suite api --service <服务>
devflow python-api publish-update --project <独立测试项目> --candidate <candidate_id>
```

在返回的 `candidate_project` 完成 owner 分派、证据核对和工件审核，再做静态检查。`contract-draft` 记录 `pending` 并排除待确认项。确认此次范围全部满足发布条件后，使用同次的 `candidate_id` 发布。单独准备端到端场景时，在所用 API 操作验证就绪后选择 `--suite e2e --service <主服务> --scenario <场景包> --prepare`。联合更新先静态检查 API，再用同一候选审核场景。

配置并取得实际目标和操作授权后，项目或服务 `run_all.py` 可触发全量运行。精确选择用 `devflow python-api run --project <独立测试项目> --suite api --service <服务> --env <环境>`。`test` 与 `uat` 的合法批次须由用户本人在终端按实际环境逐字输入确认词。查看 CLI 返回的脱敏回执与 `qa/logs/api-test.log` 中对应运行 ID。参阅[执行授权](../references/execution-config.md)和[执行回执](../references/execution-evidence.md)。

## 历史来源与对账

当前静态示例不包含历史脚本、旧契约目录或旧场景规格。原任务管理快照、30 个稳定用例 ID 及教学协议的差异说明保留在[任务管理历史对账](task-management-reconciliation.md)中，仅作为来源和覆盖口径说明；执行以当前生成物和实际回执为准。API 契约覆盖与场景业务结果覆盖分别统计，场景层用例在 `qa/scenarios/` 或 `qa/e2e/` 中另行交付。
