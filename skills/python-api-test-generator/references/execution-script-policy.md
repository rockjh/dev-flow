# 测试选择与两级启动器

| 固定入口 | 执行范围 |
| --- | --- |
| `qa/execution/run_all.py` | 转交 `devflow python-api run --project . --suite all`，选择全部 API 和端到端场景 |
| `qa/execution/<服务>/run_all.py` | 同一命令追加固定的 `--service <服务>`，选择本服务 API 和以该服务为主的场景 |

每项目只生成 `1 + 服务数` 个轻量启动器，项目根根据入口定位。跨服务场景在全量范围只选一次。服务入口提前展示全部参与服务，授权仍须覆盖全部目标和恢复。两个层级均排除自定义任务。API 没有正向筛选标记、`--positive`/`--negative`、运行参数或另一套异常启动器：生成阶段已确定 API 契约层范围，执行时不再过滤，按稳定 `case_id` 精确选择。`contract-draft` 保留 `pending` 并排除执行。

精确选择用 CLI。`--suite api` 可按 `--service`、`--module` 和可重复的 `--case` 筛选；`--case` 只适用于 API，要求同时指定 `--service` 和 `--module`，按稳定 ID 精确匹配，不提供旧 ID 或旧文件路径映射。`--suite e2e` 用 `--scenario` 选场景包，必要时用 `--service` 指定主服务。自定义任务必须显式 `--suite custom --service <主服务> --task <任务>`。静态 `check` 核对同一资产范围，以安装版 `--help` 和 `devflow schema` 为准；旧参数和迁移入口会被明确拒绝，不静默忽略。

API 脚本与唯一 `data.json` 按当前用例和步骤 ID 绑定；执行器只注入所选用例的静态入参，缺失、重复或孤立数据在预检停止。入参改动必须走候选复核与重新绑定。

依照[执行环境](execution-config.md)预检并确认本批。精确选择的验证结果仅覆盖所选用例。收集核对实际 pytest node 与稳定 ID，关闭第三方插件自动加载并清除 `PYTEST_` 环境覆盖。常规 pytest 收集排除自定义任务，缺受控上下文时拒绝业务操作。预检失败禁止发业务请求，保留非零退出码与脱敏诊断。
