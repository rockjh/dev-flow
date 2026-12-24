# 独立 E2E 的场景工件策略

本文件描述独立 E2E 模式下每个场景目录的文件、所有权、测试入口、流程图和数据契约。
路径统一以 `qa/e2e/` 为根；场景契约字段见 [工作流](workflow.md)。

## 必需布局

```text
qa/e2e/scenarios/<中文业务名称>/
  场景定义.yaml
  业务数据.json
  业务流程图.md
  test_<中文业务名称>.py
```

只有在可执行编排明显不同于业务流程时，才添加 `自动化测试流程图.md`。对于长场景，
只添加能提升可读性的场景专属模块（如 `步骤.py`、`断言.py`、`清理.py`），不要生成叙述性
场景文件、版本历史文件、占位模块或全局清单。源码提交、锚点、控制矩阵和生成所有权保存在
`场景定义.yaml` 中，历史由 Git 提供。场景文档位于 `qa/e2e/docs/e2e/<场景文档>.md`，
必须满足 [工作流](workflow.md) 中的文档门禁。

## 所有权边界

场景子代理只能创建或修改分配给它的 `qa/e2e/scenarios/<中文业务名称>/` 目录，以及任务
核准的 state 交接位置。不得编辑 `qa/e2e/shared/`、`qa/e2e/configuration/`、
`qa/e2e/analysis/`、其他场景、项目依赖文件或权威版本锁。需要公共变更时，向主代理报告
源码锚点和预期调用点；主代理决定是否确实可复用，应用共享变更并检查场景间隔离。

`generation.write_scope` 必须是 `qa/e2e/scenarios/<场景>`。原生所有者按
[native-scenario-owners.md](native-scenario-owners.md) 的冻结任务执行，`generation.owner`
由 CLI 收集后写入实际 child ID，`generation.host_task` 绑定 run/task。独占的是场景任务
及目录；空闲代理可按新的 task/attempt 复用，但同一目录不得有两个活动写入者。宿主无法
强制文件系统隔离时主 Agent 可按风险采用已有工作树或暂存补丁，并对照真实工具记录核验
写入者；CLI 校验目录及输入摘要不能替代这一宿主事实。

明确授权的串行运行通过 `devflow python-api e2e-generate --serial-approval
<state授权JSON>` 准备；主 Agent 同样仅写任务场景。收集后
`generation.mode=sequential_degraded`、`owner=main-agent`，保留真实 `host_task`、原因和
`serial_approval={reference,scope}`。手填授权或删除 `host_task` 不能绕过收集、所有权及
有序静态验收。

## 测试入口

测试函数使用运行时辅助函数，不在场景内重新实现门禁、证据或控制逻辑：

```python
"""编排当前目录定义的业务端到端场景。"""

from pathlib import Path

import pytest

from toolkit.python_api_test_generator.e2e.runtime import (
    assert_business_expectations,
    cleanup_scenario,
    invoke_protocol,
    poll_until,
    preflight,
    record_business_entry,
    report_control_gap,
    step_guard,
)


def _project_root():
    """定位生成工程根目录。"""
    return Path(__file__).resolve().parents[4]


@pytest.mark.business_e2e
@pytest.mark.scenario_id("<STABLE_SCENARIO_ID>")
def test_业务链路():
    """验证设计定义的业务动作、下游结果和恢复要求。"""
    scenario_context = preflight(_project_root(), "<中文业务名称>")
    scenario_context["scenario"] = "<中文业务名称>"
    project_root = _project_root()
    body_error = None
    try:
        record_business_entry(scenario_context["scenario"])
        with step_guard(scenario_context["scenario"], step_id="<step-id>", evidence=["<repo>#<anchor>"]):
            payload = scenario_context["business_data"][scenario_context["active_environment"]]["<step-data-key>"]
            result = invoke_protocol(project_root, scenario_context, "<protocol-operation-id>", payload, step_id="<step-id>")
            assert assert_business_expectations(result, ["<business-outcome-symbol>"])
    except BaseException as exc:
        body_error = exc
        raise
    finally:
        try:
            cleanup_scenario(project_root, scenario_context, scenario_context["scenario"])
        except BaseException as cleanup_error:
            if body_error is None:
                raise
            if hasattr(body_error, "add_note"):
                body_error.add_note(f"cleanup failed: {cleanup_error}")
```

运行时约定（`toolkit.python_api_test_generator.e2e.runtime`）：

- `preflight(project_root, scenario_name)` 读取场景定义、活动环境配置与业务数据，校验
  环境安全边界、控制授权与集成映射；返回含 `active_environment`、`configuration`、
  `business_data`、`definition`、`executable_steps` 的上下文，失败抛 `PreflightError`。
- `invoke_protocol(project_root, scenario_context, protocol_ref, payload, *, step_id, phase,
  timeout_seconds)` 只执行已发现正式协议中的 HTTP/GraphQL 操作，并自动记录 `endpoint`
  证据；非 2xx/未声明状态会断言失败。状态为 `pending_environment` 且仍有可执行步骤时，
  允许缺占位符的配置，并在实际使用缺失值时失败。
- `record_business_entry(scenario)`、`step_guard(...)`/`record_step(...)`、
  `report_control_gap(...)`、`record_endpoint(...)`、`record_control(...)`、
  `poll_until(...)`、`restoration_guard(...)`、`cleanup_scenario(...)`、
  `controlled_database_state(...)`、`controlled_database_operations(...)`、
  `read_only_rpc(...)` 是公共证据与控制入口；场景、fixture 和普通模块不得直接写运行
  证据文件，也不得直接执行写操作或 SQL，必须通过公共适配器。
- 每个步骤在 `场景定义.yaml` 中都有唯一 `id`，测试中必须且只能出现一次字面量
  `record_step` 或 `step_guard` 证据（含阻塞步骤），`step_id` 与场景目录名字面量一致；
  阻塞步骤用 `report_control_gap` 记录 `control_gap`，不得用 `skip`/`xfail`。
- 导入期不得有 I/O、连接、请求、解析凭据或业务动作；路径解析与函数调用放在测试函数内。
  不得使用盲等；异步证据用 `poll_until` 做有限轮询并断言最终业务结果。禁止定义 pytest
  hook 或改变收集/执行语义的配置。模块、类和函数必须有简洁中文 docstring。
- 每个 `try/finally` 必须保证清理：`cleanup_scenario` 依据 `isolation.owned_resources`
  的 `protocol:` 适配器或 `restoration_guard` 执行并记录 `restoration` 证据；写场景在运行
  汇总时必须报告全部拥有资源都已恢复并验证，否则不得计为通过。
- 业务测试用 `@pytest.mark.business_e2e` 与唯一一次 `@pytest.mark.scenario_id("...")`；
  稳定 ID 不得复制到 marker 之外的其他文件。

## 业务流程图

`业务流程图.md` 以简短业务说明和精炼编号步骤开头，然后使用 Mermaid `sequenceDiagram`
（恰好一个，必须 `autonumber`）。参与者和分支必须来自设计；调用使用正式协议名称。
图中不能出现 `pytest`、`fixture`、`preflight`、`assert_`、`test_`、`def`、`class`、`.py`、
`::` 等代码级细节。示例：

````markdown
# <中文业务名称>

本图说明设计定义的业务入口、跨服务处理、最终结果和异常分支。

关键步骤：

1. 调用公共业务入口。
2. 关联下游处理证据。
3. 验证最终业务结果。
4. 恢复场景拥有的数据。

```mermaid
sequenceDiagram
    autonumber
    actor P1 as 业务调用方
    participant P2 as 入口模块
    participant P3 as 下游模块
    participant P4 as 证据系统

    activate P1
    P1->>P2: 发起业务动作
    activate P2
    P2->>P3: 执行正式协议定义的下游调用
    activate P3
    alt 分支1：满足设计业务规则
        P3->>P4: 写入或发布业务证据
        activate P4
        Note right of P4: 完成状态由证据确认，不从投递推断
        deactivate P4
        P3-->>P2: 返回业务成功响应
    else 分支2：不满足设计业务规则
        P3-->>P2: 返回设计定义的错误码
    end
    deactivate P3
    P2-->>P1: 返回对应分支的协议结果
    deactivate P2
    deactivate P1
```
````

- 仅在预订阅、偏移量捕获、多证据源、授权时间控制或复杂恢复等有意义的编排场景下创建
  `自动化测试流程图.md`。图中可以显示高层运行器和观察者角色，但动作仍须面向业务。
- 所有场景内嵌时序图遵守 [公共时序图规范](../diagram-conventions.md)，并通过独立 E2E
  文档门禁；场景调用、分支及协议名称仍由本领域设计和协议证据约束。所有声明的参与者
  （包括 actor/业务调用方、测试发起方和测试脚本）都必须有激活块，每条消息的发送方和
  接收方都必须在消息发生时落在各自的激活条上（请求、返回、通知和异步投递均适用）；
  返回期间保持激活，跨列遮挡时拆成多段激活。长标签必须用显式
  `<br/>` 折行并关闭渲染器自动折行；渲染后运行 `scripts/verify-layout.mjs` 检查几何。
  领域文档门禁要求每个场景文档恰好一个 `sequenceDiagram`，带 `autonumber`、请求与响应
  消息及成对激活，`alt/else` 分支带“分支1/分支2”标签且各自有独立结果；关键结果行
  同时表达协议成功/失败、落库/未落库和投递/未投递；降级或非中断观察用 `Note`。
  源码生成在线白板时先用共享
  `toolkit.sequence_diagram_generator.delivery.normalize_activation_edges` 归一化首尾各
  20 个 whiteboard-cli 原生单位并保留原始转换稿，再用默认
  `require_edge_padding=True` 的 `native_sequence_report` 全规则校验后扩框和写入。

## 数据与代码所有权

- `业务数据.json` 负责按环境隔离的业务输入：顶层键是精确环境名，每个环境只放本场景
  输入，各环境必须暴露相同逻辑数据路径。步骤 `data_ref` 严格为
  `业务数据.json#/<json-pointer>`，只在活动环境根对象内按 RFC 6901 解析。源码有效的
  字面量和可构造的合成模板应保持字面值；精确占位符仅用于无法安全创建、且由环境负责的
  数据。完全由占位符组成的被引用数据子树无效。业务数据不得包含 URL、SQL 文本或凭据。
- 场景脚本不得硬编码端点、不得内嵌 SQL；SQL 只能位于只读仓库或受控数据库模块，且必须
  参数化。写操作必须走受门禁的公共适配器；受控变更 SQL 只能位于 `mutate`/`restore`
  回调内，观察 SQL 必须只读且使用精确参数选择器。
- 场景 `source`、控制矩阵、`constructability`、隔离与清理契约的校验规则见
  [工作流](workflow.md)；任何字段都不能为通过门禁而伪造或删除证据。
