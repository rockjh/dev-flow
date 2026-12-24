# 任务管理

| API 契约用例 | 测试脚本和方法 | 用例 ID |
| --- | --- | --- |
| [Get a task失败：参数 taskId 格式非法](#case-GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID) | [test_get_a_task失败_参数_taskid_格式非法.py](test_get_a_task失败_参数_taskid_格式非法.py) · `test_get_a_task失败_参数_taskid_格式非法` | `GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID` |
| [Get a task失败：参数 X-Tenant-Id 短于最小长度](#case-GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID) | [test_get_a_task失败_参数_x_tenant_id_短于最小长度.py](test_get_a_task失败_参数_x_tenant_id_短于最小长度.py) · `test_get_a_task失败_参数_x_tenant_id_短于最小长度` | `GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID` |
| [Get a task失败：缺少必填 Header X-Tenant-Id](#case-GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID) | [test_get_a_task失败_缺少必填_header_x_tenant_id.py](test_get_a_task失败_缺少必填_header_x_tenant_id.py) · `test_get_a_task失败_缺少必填_header_x_tenant_id` | `GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID` |
| [List tasks：分页参数 page 取边界值 0](#case-LISTTASKS_GET_TASKS_BOUNDARY_PAGE) | [test_list_tasks_分页参数_page_取边界值_0.py](test_list_tasks_分页参数_page_取边界值_0.py) · `test_list_tasks_分页参数_page_取边界值_0` | `LISTTASKS_GET_TASKS_BOUNDARY_PAGE` |
| [List tasks：分页参数 pageSize 取边界值 0](#case-LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE) | [test_list_tasks_分页参数_pagesize_取边界值_0.py](test_list_tasks_分页参数_pagesize_取边界值_0.py) · `test_list_tasks_分页参数_pagesize_取边界值_0` | `LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE` |
| [List tasks失败：参数 pageSize 大于最大值](#case-LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE) | [test_list_tasks失败_参数_pagesize_大于最大值.py](test_list_tasks失败_参数_pagesize_大于最大值.py) · `test_list_tasks失败_参数_pagesize_大于最大值` | `LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE` |
| [List tasks失败：参数 page 小于最小值](#case-LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE) | [test_list_tasks失败_参数_page_小于最小值.py](test_list_tasks失败_参数_page_小于最小值.py) · `test_list_tasks失败_参数_page_小于最小值` | `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE` |
| [List tasks失败：参数 pageSize 小于最小值](#case-LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE) | [test_list_tasks失败_参数_pagesize_小于最小值.py](test_list_tasks失败_参数_pagesize_小于最小值.py) · `test_list_tasks失败_参数_pagesize_小于最小值` | `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE` |
| [List tasks失败：参数 X-Tenant-Id 短于最小长度](#case-LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID) | [test_list_tasks失败_参数_x_tenant_id_短于最小长度.py](test_list_tasks失败_参数_x_tenant_id_短于最小长度.py) · `test_list_tasks失败_参数_x_tenant_id_短于最小长度` | `LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID` |
| [List tasks失败：参数 sort 使用非法枚举值](#case-LISTTASKS_GET_TASKS_INVALID_SORT) | [test_list_tasks失败_参数_sort_使用非法枚举值.py](test_list_tasks失败_参数_sort_使用非法枚举值.py) · `test_list_tasks失败_参数_sort_使用非法枚举值` | `LISTTASKS_GET_TASKS_INVALID_SORT` |
| [List tasks失败：参数 status 使用非法枚举值](#case-LISTTASKS_GET_TASKS_INVALID_STATUS) | [test_list_tasks失败_参数_status_使用非法枚举值.py](test_list_tasks失败_参数_status_使用非法枚举值.py) · `test_list_tasks失败_参数_status_使用非法枚举值` | `LISTTASKS_GET_TASKS_INVALID_STATUS` |
| [List tasks失败：缺少必填 Header X-Tenant-Id](#case-LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID) | [test_list_tasks失败_缺少必填_header_x_tenant_id.py](test_list_tasks失败_缺少必填_header_x_tenant_id.py) · `test_list_tasks失败_缺少必填_header_x_tenant_id` | `LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID` |
| [List tasks成功 - 设计规则 TASK\_LIST\_EMPTY](#case-LISTTASKS_GET_TASKS_TASK_LIST_EMPTY) | [test_list_tasks成功_设计规则_task_list_empty.py](test_list_tasks成功_设计规则_task_list_empty.py) · `test_list_tasks成功_设计规则_task_list_empty` | `LISTTASKS_GET_TASKS_TASK_LIST_EMPTY` |
| [List tasks成功 - 设计规则 TASK\_LIST\_PAGE](#case-LISTTASKS_GET_TASKS_TASK_LIST_PAGE) | [test_list_tasks成功_设计规则_task_list_page.py](test_list_tasks成功_设计规则_task_list_page.py) · `test_list_tasks成功_设计规则_task_list_page` | `LISTTASKS_GET_TASKS_TASK_LIST_PAGE` |

<a id="case-GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID"></a>

## Get a task失败：参数 taskId 格式非法

**用例 ID** `GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID`

验证Get a task的参数 taskId 格式非法场景。

请求 `GET /tasks/{taskId}`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases GETTASK_GET_TASKS_TASKID_INVALID_FORMAT_TASKID -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks/{taskId}
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID"></a>

## Get a task失败：参数 X-Tenant-Id 短于最小长度

**用例 ID** `GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID`

验证Get a task的参数 X-Tenant-Id 短于最小长度场景。

请求 `GET /tasks/{taskId}`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases GETTASK_GET_TASKS_TASKID_INVALID_MINLENGTH_X_TENANT_ID -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks/{taskId}
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID"></a>

## Get a task失败：缺少必填 Header X-Tenant-Id

**用例 ID** `GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID`

验证Get a task的缺少必填 Header X-Tenant-Id场景。

请求 `GET /tasks/{taskId}`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases GETTASK_GET_TASKS_TASKID_MISSING_X_TENANT_ID -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks/{taskId}
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_BOUNDARY_PAGE"></a>

## List tasks：分页参数 page 取边界值 0

**用例 ID** `LISTTASKS_GET_TASKS_BOUNDARY_PAGE`

验证List tasks的分页参数 page 取边界值 0场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_BOUNDARY_PAGE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE"></a>

## List tasks：分页参数 pageSize 取边界值 0

**用例 ID** `LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE`

验证List tasks的分页参数 pageSize 取边界值 0场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_BOUNDARY_PAGESIZE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE"></a>

## List tasks失败：参数 pageSize 大于最大值

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE`

验证List tasks的参数 pageSize 大于最大值场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_MAXIMUM_PAGESIZE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE"></a>

## List tasks失败：参数 page 小于最小值

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE`

验证List tasks的参数 page 小于最小值场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE"></a>

## List tasks失败：参数 pageSize 小于最小值

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE`

验证List tasks的参数 pageSize 小于最小值场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_MINIMUM_PAGESIZE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID"></a>

## List tasks失败：参数 X-Tenant-Id 短于最小长度

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID`

验证List tasks的参数 X-Tenant-Id 短于最小长度场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_MINLENGTH_X_TENANT_ID -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_SORT"></a>

## List tasks失败：参数 sort 使用非法枚举值

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_SORT`

验证List tasks的参数 sort 使用非法枚举值场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_SORT -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_INVALID_STATUS"></a>

## List tasks失败：参数 status 使用非法枚举值

**用例 ID** `LISTTASKS_GET_TASKS_INVALID_STATUS`

验证List tasks的参数 status 使用非法枚举值场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_INVALID_STATUS -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID"></a>

## List tasks失败：缺少必填 Header X-Tenant-Id

**用例 ID** `LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID`

验证List tasks的缺少必填 Header X-Tenant-Id场景。

请求 `GET /tasks`。验证 HTTP 400，并核对$.code、$.message的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_MISSING_X_TENANT_ID -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 400<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_TASK_LIST_EMPTY"></a>

## List tasks成功 - 设计规则 TASK\_LIST\_EMPTY

**用例 ID** `LISTTASKS_GET_TASKS_TASK_LIST_EMPTY`

验证List tasks的正常场景。

请求 `GET /tasks`。验证 HTTP 200，并核对$.total、$.code的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_TASK_LIST_EMPTY -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 200<br/>核对契约声明字段
    deactivate T
```

<a id="case-LISTTASKS_GET_TASKS_TASK_LIST_PAGE"></a>

## List tasks成功 - 设计规则 TASK\_LIST\_PAGE

**用例 ID** `LISTTASKS_GET_TASKS_TASK_LIST_PAGE`

验证List tasks的正常场景。

请求 `GET /tasks`。验证 HTTP 200，并核对$.page、$.code的契约预期。

<!-- devflow: cases LISTTASKS_GET_TASKS_TASK_LIST_PAGE -->
```mermaid
%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, "diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, "activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%
sequenceDiagram
    autonumber
    actor T as Python 测试脚本
    %% devflow: service S task_service
    participant S as task_service
    activate T
    T->>S: GET /tasks
    activate S
    S-->>T: 返回契约响应
    deactivate S
    Note right of T: 校验 HTTP 200<br/>核对契约声明字段
    deactivate T
```
