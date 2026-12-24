# 任务管理 Python 测试样例设计

业务预期源自仓库旧样例固定提交。本文标记执行仍需绑定的输入，适用范围为教学和回归。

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
Condition: the same tenant reuses a previously used valid idempotency key with a different body
Request: {headers: {Idempotency-Key: review-run-owned-idempotency-key}, body: {taskType: reindex, payload: {scope: all}}}
HTTP status: 409
Business code: IDEMPOTENCY_CONFLICT
Idempotency: the first request creates a run-owned task and a different second request reuses its key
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
Condition: valid filters match no task in the isolated tenant
HTTP status: 200
Business code: 0
Request: {query: {page: 1, pageSize: 20, status: completed}}
Assert: $.total = 0

## GET /tasks/{taskId}

Rule ID: TASK_GET_OWNED
Scenario: success
Condition: task exists in the caller tenant and is queued
HTTP status: 200
Business code: 0
State: queued
Request: {path_parameters: {taskId: review-owned-queued-task-id}}
Assert: $.status = queued

Rule ID: TASK_GET_MISSING
Scenario: business_error
Condition: task ID does not exist in the caller tenant
HTTP status: 404
Business code: TASK_NOT_FOUND
Request: {path_parameters: {taskId: review-absent-task-id}}
Assert: $.code = TASK_NOT_FOUND

## POST /tasks/{taskId}/cancel

Rule ID: TASK_CANCEL_QUEUED
Scenario: success
Condition: an owned task is still queued
HTTP status: 202
Business code: TASK_CANCEL_REQUESTED
State: cancelling
Transition: queued -> cancelling
Request: {path_parameters: {taskId: review-owned-queued-task-id}}
Assert: $.status = cancelling

Rule ID: TASK_CANCEL_RUNNING
Scenario: business_error
Condition: an owned task is already running
HTTP status: 409
Business code: TASK_NOT_CANCELLABLE
Request: {path_parameters: {taskId: review-owned-running-task-id}}
Assert: $.code = TASK_NOT_CANCELLABLE
