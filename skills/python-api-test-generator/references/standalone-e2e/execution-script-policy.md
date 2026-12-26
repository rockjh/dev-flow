# 独立 E2E 的共享执行策略

独立 E2E 生成项目不包含门禁引擎、检查脚本、Python 运行脚本或共享运行时副本。
`qa/e2e/` 下不创建 `scripts/` 目录（`_launcher_errors` 会拒绝其中任何文件）。项目根目录
可选的 `run-e2e.bat` 与 `run-e2e.sh` 启动器仅把参数转发给已安装的
`devflow python-api e2e-run`，不包含门禁逻辑：

```bat
@echo off
devflow python-api e2e-run --project "%~dp0" %*
```

```sh
#!/usr/bin/env sh
set -eu
project_root=$(CDPATH= cd -P -- "$(dirname -- "$0")" && pwd)
exec devflow python-api e2e-run --project "$project_root" "$@"
```

`--project` 始终是项目根；`e2e-run` 会把它解析为 `qa/e2e/` 资产根。只能执行已安装的
命令；场景和共享业务模块从 `toolkit.python_api_test_generator.e2e.runtime` 导入证据、
预检、轮询、恢复与受控数据库辅助函数，禁止在 `qa/e2e/shared/` 或其他位置重新实现
这些辅助函数。生成项目的 `pyproject.toml` 必须声明 `pytest` 与 `PyYAML` 依赖并注册
`business_e2e`、`scenario_id`、`read_only_smoke` 三个 marker；不得配置会改变插件加载、
测试选择或收集语义的 pytest 选项（如 `addopts`、`testpaths`、`python_files`、
`norecursedirs` 等），也不得使用 `conftest.py`、`pytest.ini` 等隐式配置。

```text
devflow python-api e2e-init --project .
devflow python-api e2e-discover --project .
devflow python-api e2e-generate --project .
devflow python-api e2e-check --project . --gate <stage>
devflow python-api e2e-source-status --project .
devflow python-api e2e-run --project .
devflow python-api e2e-run --project . --scenario <中文场景名称>
devflow python-api e2e-run --project . --static-only
```

引擎负责固定阶段顺序、内容寻址摘要与一小时会话边界、每次运行请求的活动只读本地环境
探测、源代码检查、收集、只读冒烟、业务执行、JUnit 校验、恢复和最终报告。
`e2e-run` 会移除继承的 `PYTEST_ADDOPTS`、`PYTEST_PLUGINS` 与旧的 `PYTHON_API_E2E_*`
证据变量，设置 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`、`PYTHONDONTWRITEBYTECODE=1` 与
UTF-8 输出，并在内部把本次运行 ID 与证据目录注入 `PYTHON_API_E2E_RUN_ID`、
`PYTHON_API_E2E_EVIDENCE_DIR`。它不经 shell 调用子进程，并将脱敏权威报告写入
`qa/e2e/artifacts/e2e-run.json`。除非明确指定 `--full`，控制台只输出有界摘要和报告
指针。`e2e-run` 之后可追加的 pytest 参数仅限展示型参数（`-q`、`-v`、`-s`、
`--showlocals`、`--disable-warnings`、`--tb=`、`--durations=`、`--color=`、`--capture=`、
`--log-cli-level=`），不能改变测试选择或成功语义。

`e2e-run` 的阶段依次为：有序门禁（含 `static`）→ `environment_tests`（`qa/e2e/checks`
下排除 `read_only_smoke` 与 `business_e2e` 的测试）→ `source_versions` → `collect`（只做
收集）→ `read_only_smoke`（`qa/e2e/checks/runtime/` 中按场景字面量绑定的冒烟模块，只允许
`GET`/`HEAD`/`READ` 且必须产生只读 `endpoint` 证据）→ `business`（逐场景执行
`qa/e2e/scenarios/<场景>/test_<场景>.py`，限制插件与 `--confcutdir`）→ `restoration`
→ `summary`。执行型场景要求运行探测 `requested: true` 且 `outcome: completed`；缺少时
报告失败并保留诊断。`--static-only` 在 `collect` 后停止，不执行冒烟或业务步骤。

项目的统一版本锁 `qa/contracts/python-api-test-generator-version.json` 将执行绑定到
`python-api-test-generator` 的 `skill_version`（`2.1.0`），E2E 业务字段位于其 `e2e` 段，
不再有独立的 E2E 版本文件或技能元数据。锁缺失、skill 元数据不匹配、e2e 段缺失或业务
指纹过期属于前置条件失败；绝不使用复制的旧代码作为回退。详见
[版本管理](version-management.md)。
