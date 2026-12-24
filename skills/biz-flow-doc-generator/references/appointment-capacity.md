# 预约名额取证示例

示例使用 Python 3.11+ 标准库。可以在临时空目录执行 `python <示例路径>/app.py book morning` 三次，依次观察两次「预约已登记」和一次「名额已满」。程序在当前目录创建 `appointments.sqlite3`。生产分析使用本次固定提交中的实际源码和片段 SHA-256，本页简写 ID 仅用于说明证据如何关联，**不是完整的当前协议分析、宿主回执或验收结果**。[示例源码](../example/appointment-capacity/app.py)

## 合格证据

`book` 把时段交给入口。入口调用标准库 `operator.call` 的别名 `dispatch`，并传入明确的仓内回调 `reserve_slot`。`operator.call` 同步调用这个对象并返回其结果。决定满额、登记和响应的代码都在应用仓内。读取处理器后才能证明它先统计该时段已登记的数量，满额时结束且无写入，有余量时写入并提交。

| 示意 ID | 证明位置 | 证明内容 |
| --- | --- | --- |
| `S-command` | [注册绑定与应用名称](../example/appointment-capacity/app.py#L30-L36) | `appointment-service` 的 `book` 命令绑定到 `request_appointment`。 |
| `S-import` | [分发函数导入](../example/appointment-capacity/app.py#L6) | `dispatch` 对应标准库 `operator.call`。 |
| `S-delegate` | [入口委托](../example/appointment-capacity/app.py#L26-L27) | 将 `reserve_slot` 和时段作为实参传给分发函数，并传播回调结果。 |
| `S-db` | [数据库文件名](../example/appointment-capacity/app.py#L10) | 处理器使用的数据库文件是 `appointments.sqlite3`。 |
| `S-count` | [预约计数](../example/appointment-capacity/app.py#L13-L18) | 读取 `t_appointment` 中对应时段的预约数量。 |
| `S-limit` | [容量常量](../example/appointment-capacity/app.py#L9) | 每个时段最多登记两次。 |
| `S-capacity` | [满额分支](../example/appointment-capacity/app.py#L19-L20) | 达到容量上限时返回满额，未执行写入。 |
| `S-insert` | [写入、提交与返回](../example/appointment-capacity/app.py#L21-L23) | 有余量时登记预约，提交成功后才返回已登记。数据库异常会中断正常返回。 |
| `S-output` | [命令输出](../example/appointment-capacity/app.py#L40) | 命令调用方从标准输出观察到回调结果。 |

对相关委托 finding，使用 `delegation.kind=local` 和 `conclusion=resolved`。`binding_refs` 引用 `S-import` 和 `S-delegate`，`target_refs` 引用 `S-limit`、`S-count`、`S-capacity` 和 `S-insert` 对应的实际片段，`outcome_refs` 引用 `S-delegate`、`S-output` 及两条结果证明。所有角色使用 `business_flow.sources` 的实际 evidence ID，assessment 的 `evidence_refs` 仍须覆盖冻结 finding 位置。

### 6.11.0 交互证据片段

以当前 `biz-flow.entry-analysis` schema 为准。下面展示新增字段中实际读取和条件写入的引用方式，不是可直接 collect 的 JSON。`business_flow.sources` 的读取证明以示例源码第 13–18 行实际计算的片段哈希为例：

```json
{"source_id":"project","evidence_id":"S-count","file":"app.py","line":13,"end_line":18,"content_hash":"7efd51c2e71a8944f4f0578d92e0c55c2ea7fc9c1bb10b2cd8ecc90a53bf3996","declaration_id":"app.py::reserve_slot"}
```

第 21–23 行写入和提交证明 `S-insert` 的同规范 SHA-256 为 `fd7b88a0a3ad10b05b7d24a7b14749a687a6a41357e944b748adc92c1085c57f`。其余证据按上表位置计算，不复制固定 SHA 到其他源码或运行。交互清单的 `boundary` 使用真实数据库生命线的 alias `D`，`conditions` 使用实际所在臂：读库在分支前，写入只发生在未满额的第二臂。

```json
{
  "interactions": [
    {"interaction_id":"I-appointment-count","kind":"persistence","operation":"read","resource_name":"t_appointment","resource_label":"预约表","boundary":"D","phase":"entry","conditions":[],"evidence_refs":["S-db","S-count"],"fact_ids":[],"outcome":"返回对应时段的已登记数量"},
    {"interaction_id":"I-appointment-insert","kind":"persistence","operation":"write","resource_name":"t_appointment","resource_label":"预约表","boundary":"D","phase":"entry","conditions":["S-capacity:2"],"evidence_refs":["S-db","S-insert"],"fact_ids":[],"outcome":"写入预约记录并提交后返回已登记"}
  ]
}
```

此处 `fact_ids: []` 仅示意 Agent 新发现、没有对应冻结 fact 的交互；若实际 prepare 已冻结读写或 effect，必须填其真实 ID，而不能省略。实际根节点及后续 `interaction_coverage` 可按下列取证关系组织；每个冻结调用的 `call_ids` 必须根据本包填写，不能用此表中的示意 ID 冒充冻结 ID：

| coverage_id / kind | parent_ids | 条件 | binding_refs / target_refs 与处置 |
| --- | --- | --- | --- |
| C-root / root | 空 | 空 | `S-command` 绑定注册，`S-command`、`S-delegate`、`S-capacity`、`S-insert`、`S-output` 证明入口及结果；根的 `call_ids`、`interaction_ids` 为空。 |
| C-dispatch / local | C-root | 空 | `S-import`、`S-delegate` / `S-count`、`S-capacity`、`S-insert`：同进程委托必须继续追踪回调。 |
| C-read / interaction | C-dispatch | 空 | `S-delegate`、`S-count` / `S-db`、`S-count`：关联 `I-appointment-count`。 |
| C-full / none | C-dispatch | `S-capacity:1` | `S-capacity` / `S-capacity`：名额已满，返回，不再写入。 |
| C-insert / interaction | C-dispatch | `S-capacity:2` | `S-insert` / `S-db`、`S-insert`：关联 `I-appointment-insert`，写入后提交才返回成功。 |

完整取证还必须核对实际冻结 calls、入口前的数据库初始化（39 行）、事务及失败路径、所有新发现调用与真实结果，以及协调者独立 `interaction_review` 和宿主原回执；本片段故意不伪造这些材料。若分析直接处理进程内对象且所有可达路径闭合，可以没有独立交互，但不能凭空清单宣称无库。真实读写的消息应由执行它的服务 `S` 发往 `D`，不是从入口调用方直接访问数据库；保留读先于条件判定、写入和提交先于成功响应的可证顺序。

**功能**　按时段查已登记人数，满额时拒绝预约，有余量时登记。

```mermaid
%%{init: {"sequence": {"wrap": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "mirrorActors": false, "messageAlign": "left", "useMaxWidth": false}}}%%
sequenceDiagram
    autonumber
    %% evidence:S-command
    actor C as 预约申请方
    %% evidence:S-command
    participant S as 预约服务（appointment-service）
    %% evidence:S-db
    participant D as 预约数据库（appointments.sqlite3）
    %% evidence:S-command
    activate C
    C->>S: 选择时段并申请预约
    activate S
    %% interaction:I-appointment-count
    %% evidence:S-db
    %% evidence:S-count
    S->>D: 查询 t_appointment（预约表）已登记数量
    activate D
    %% evidence:S-count
    D-->>S: 返回该时段预约数
    deactivate D
    %% evidence:S-capacity
    alt 名额已满
        %% evidence:S-capacity
        S-->>C: 告知名额已满
    %% evidence:S-capacity
    else 仍有名额
        %% interaction:I-appointment-insert
        %% evidence:S-db
        %% evidence:S-insert
        S->>D: 写入 t_appointment（预约表）预约记录
        activate D
        %% evidence:S-insert
        D-->>S: 完成预约登记
        deactivate D
        %% evidence:S-insert
        %% evidence:S-output
        S-->>C: 告知预约已登记
    %% evidence:S-capacity
    end
    deactivate S
    deactivate C
```

| 业务条件 | 执行行为 | 业务结果 |
| --- | --- | --- |
| 该时段预约数达到上限 | 结束本次申请 | 告知名额已满 |
| 该时段仍有名额 | 写入 `t_appointment`（预约表）并提交 | 告知预约已登记 |

矩阵中两行分别关联容量和写入证明。数据库异常及事务处理保留在分析层。处理器、`operator.call` 和物理表都没有独立生命线。

## 应拒绝的证据和图

只引用 `S-command` 或调用行 `S-delegate`，将分发器标为 `boundary`，或把另一处同名处理器当作目标，均无法证明实际回调的条件和结果。把 `boundary` 改填 `resolved` 仍缺相同的证明。下面的图虽然具有请求、返回和激活块，仍缺少满额分支、读写对象和可观察结果。

```mermaid
sequenceDiagram
    autonumber
    %% evidence:S-command
    actor C as 预约申请方
    %% evidence:S-command
    participant S as 预约服务
    %% evidence:S-command
    activate C
    C->>S: 发起预约
    activate S
    %% evidence:S-delegate
    S-->>C: 返回处理结果
    deactivate S
    deactivate C
```

如果固定提交表明预约交给仓外服务处理，引用配置或契约和调用方对响应、失败、本地状态的处理，才能按外部边界评估。如果配置不能区分两个会产生不同结果的仓内处理器，保留调用点和缺少的选择证据，标记 `unresolved`。如果入口改为提交后台登记，则按提交证据表达「已受理」，并在后台阶段按处理器及结果证据表达满额或登记成功。
