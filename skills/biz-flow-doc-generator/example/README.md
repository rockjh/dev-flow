# biz-flow 验收交接示例

以下流程需要安装版支持测试仓和服务绑定，并已获得测试仓文档写入授权。测试仓的已提交映射只确定只读的业务仓；示例传入本地存在的完整提交 SHA，任何分支或 detached HEAD 下都可作为目标。未指定 `--commit` 的 `discover` 取业务仓当前 `HEAD` 一次并冻结为本次运行的基线，后续阶段未传 `--commit` 时沿用该发现提交；业务仓之后的新提交不改变在途运行目标，要纳入须重新 discover（或显式 `--commit`）。同仓服务共用一次全仓验收，先核对并复用仍有效的文档和版本记录。

```text
devflow biz-flow discover --project <测试仓根> --service <服务ID> --commit <完整SHA>
devflow biz-flow check --project <测试仓根> --service <服务ID> --stage entries --commit <完整SHA>
```

首次使用时对已提交映射中的服务执行 `devflow biz-flow init --project <测试仓根> --service <服务ID>`。若映射缺失或变化，列出文件差异并等待用户提交。展示完整模块分类和不确定项，取得或复用与本次目标及分类绑定的授权。然后为同一 SHA 准备任务；可证明的固定依赖源码用 `prepare --dependency-sources <state JSON>` 绑定（先读实际 schema）。主 Agent 使用宿主原生工具分派，检查原始回执、可达交互证据，独立复核每个入口后将顶层 `interaction_review` 写入交接文件，再预校验与 collect。

```text
devflow biz-flow prepare --project <测试仓根> --service <服务ID> --commit <完整SHA> --confirm
devflow schema biz-flow.submission
devflow biz-flow inspect --project <测试仓根> --service <服务ID> --run-id <run-id> --validate-result <state-submission>
devflow biz-flow collect --project <测试仓根> --service <服务ID> --run-id <run-id> --results <state-submission>
devflow biz-flow check --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow verify --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow verify --project <测试仓根> --service <服务ID> --run-id <run-id>
devflow biz-flow accept --project <测试仓根> --service <服务ID> --run-id <run-id>
```

逐条检查退出状态。`check` 失败时先修复。两次 `verify` 必须绑定同一运行与候选，且渲染和布局门禁均通过，再调用 `accept`。验证失败后修复并重新执行 `check` 和两次 `verify`。恢复已收集运行时先核对冻结输入及候选摘要，用原 `run_id` 继续验证。同提交主动修订使用 `discover --refresh --project <测试仓根> --service <服务ID>`，支持情况以安装版帮助为准。

交回同次全范围 `accepted` manifest、已执行通过的验证报告、唯一版本锁、模块映射、总览和模块文档的路径与摘要。手改文档、只有模块验收或缺少验证材料时，反馈脱敏的阻塞原因。交接要求见 [版本管理](../references/version-management.md)。

[用户认证模块示例](user-login/README.md) 是进程内数据与模拟行为的阅读层静态样张，不是完整交互取证结果；[预约名额示例](../references/appointment-capacity.md) 展示真实读写的源码、交互清单和阅读图绑定。真实交接需要目标仓库自身的固定来源、完整交互对账、复核、回执与验收产物。
