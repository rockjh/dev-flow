# 自定义业务任务

## 准备与登记

由用户明确选择一个主服务和任务。先确认所属业务包的可复用操作已验收，按安装版帮助使用以下候选流程。省略 `--custom-data` 时，使用任务目录下已提交的同名业务 JSON，或复用已封印的数据。新增数据可用 `--custom-data <测试仓内的已提交业务JSON>` 显式指定。路径相对于测试仓根解析，文件须已纳入当前提交，工作区原件须与提交一致。发布前重新核对显式来源与候选数据摘要。

```text
devflow python-api generate --project <测试仓> --suite custom --service <主服务> --task <任务> --prepare --custom-data <仓内业务JSON>
devflow python-api check --project <candidate_project> --suite custom --service <主服务> --task <任务>
devflow python-api publish-update --project <测试仓> --candidate <candidate_id>
```

在 `qa/custom/<主服务>/<任务>/` 按业务名关联任务脚本、业务数据和说明文档，以安装版返回的工件路径和摘要为准。保留已提交的手写原件，在候选登记人工所有权、依赖和文件摘要。手写脚本只允许 `run_item(operation, request)` 调用一次 `return operation(**request)`，可附说明和受控主入口。候选只做静态审阅。主 Agent 核对实际范围，未登记、改动未复核或依赖过期时停止执行。

## 支持的批次

自定义任务（`--suite custom`）保持现状：**只复用已审核且可运行的正向 `success`/`normal`/`query` 用例，不纳入本次 API 契约异常扩展**。`validation`、`authentication`、`authorization`、`file` 等 API 契约异常用例以及场景业务结果层分支都不进入自定义任务。

每批只调用一个已验收的共享 HTTP 操作，每条记录调用一次，串行执行并保留业务结果。业务 JSON 仅包含 `endpoint_id`、`case_id`、`max_items` 和以稳定业务键组织的 `items`。`case_id` 必须是有设计依据且可运行的正向 `normal` 或 `success` 用例，运行复用其成功状态与业务断言。批次非空，条目数不超过 `max_items`，上限为 1000。输入限于已审核的路径参数、查询参数及 JSON 或表单请求体。路径参数须静态绑定，认证和凭据由受控环境配置提供。用例需要多次调用、额外夹具、数据准备、关联流程或清理时，当前自定义任务入口会阻止该批次。

## 执行与重试

另行授权后用 `run --suite custom --service <主服务> --task <任务>` 选择任务并遵循环境预检。首次请求前核对变量、条数、目标与工件摘要。常规 pytest 和 `--suite all` 均排除自定义任务。交互规则见 [执行配置](execution-config.md)。

使用 `--retry-run <原运行ID>` 时，核对原批任务、环境、目标、依赖、脚本和数据摘要。只选择已有明确拒绝回执且受已封印 OpenAPI 幂等保障的条目，成功、未知或中断条目不重提。OpenAPI 操作须有 `x-idempotent: true`，在 `x-devflow-custom-retry` 中声明幂等头及拒绝状态，并在协议内声明相应头和响应。重试前重新展示条数并按生效环境完成确认。新报告关联原批并使用脱敏的业务键摘要。
