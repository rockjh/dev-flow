# 任务管理 API 业务设计

本文件是任务管理示例的业务输入。它只描述业务规则，不包含传输实现。

示例只覆盖任务管理的创建、查询和取消，不代表真实业务验收。
API version: 1.0.0

## POST /tasks
Rule ID: TASK_CREATE_ACCEPTED  
Scenario: success  
Condition: authenticated tenant member sends a valid task and a new idempotency key  
Request: {body: {taskType: export, payload: {format: csv}}}  
HTTP status: 201  
Business code: TASK_ACCEPTED  
State: queued  
Side effect: one task record is created for the caller tenant  
Assert: $.status = queued

Rule ID: TASK_CREATE_CONFLICT  
Scenario: business_error  
Condition: the same idempotency key is reused with a different body  
HTTP status: 409  
Business code: IDEMPOTENCY_CONFLICT  
Assert: the error envelope identifies the idempotency conflict
Request: {headers: {Idempotency-Key: reused}, body: {taskType: reindex, payload: {scope: all}}}  
Assert: $.code = IDEMPOTENCY_CONFLICT

## GET /tasks

Rule ID: TASK_LIST_PAGE  
Scenario: query  
Condition: authenticated tenant member requests a valid page and optional filters  
HTTP status: 200  
Business code: 0  
Request: {query: {page: 1, pageSize: 20, sort: createdAt.desc}}  
Assert: $.page = 1

Rule ID: TASK_LIST_EMPTY  
Scenario: query  
Condition: valid filters match no task  
HTTP status: 200  
Business code: 0  
Request: {query: {page: 1, pageSize: 20, status: completed}}  
Assert: $.total = 0


## GET /tasks/{taskId}
Rule ID: TASK_GET_OWNED  
Scenario: success  
Condition: task exists in the caller tenant  
HTTP status: 200  
Business code: 0  
State: queued  
Assert: $.taskId = 00000000-0000-4000-8000-000000000001
Request: {path_parameters: {taskId: "00000000-0000-4000-8000-000000000001"}}  
Assert: $.status = queued

Rule ID: TASK_GET_MISSING  
Scenario: business_error  
Condition: task ID does not exist in the caller tenant  
HTTP status: 404  
Business code: TASK_NOT_FOUND  
Assert: the error envelope contains TASK_NOT_FOUND
Request: {path_parameters: {taskId: "00000000-0000-4000-8000-000000000099"}}  
Assert: $.code = TASK_NOT_FOUND

## POST /tasks/{taskId}/cancel

Rule ID: TASK_CANCEL_QUEUED  
Scenario: success  
Condition: an owned task is still queued  
HTTP status: 202  
Business code: TASK_CANCEL_REQUESTED  
State: cancelling  
State transition: queued -> cancelling  
Assert: $.status = cancelling
Request: {path_parameters: {taskId: "00000000-0000-4000-8000-000000000001"}}  
Assert: $.status = cancelling

Rule ID: TASK_CANCEL_RUNNING  
Scenario: business_error  
Condition: an owned task is already running  
HTTP status: 409  
Business code: TASK_NOT_CANCELLABLE  
Assert: the error envelope contains TASK_NOT_CANCELLABLE
Request: {path_parameters: {taskId: "00000000-0000-4000-8000-000000000002"}}  
Assert: $.code = TASK_NOT_CANCELLABLE

## Test Flow

## Security decisions

- Missing or invalid `Authorization` returns `401`.
- An authenticated member cannot read or cancel another tenant's task and gets
  `403` when the target contract exposes that distinction.
- `X-Tenant-Id` is a required application header, not authentication evidence.
