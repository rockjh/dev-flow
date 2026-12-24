# 任务管理 pytest 样例输入

原任务管理快照及其 30 条用例固定在提交 `624676ec09e2c88a9b9f0d8a61c740d5f78451ab`。[生成脚本](../../../../../scripts/generate_python_api_example.py)读取该提交的 OpenAPI 和用例清单，补充非空 `payload`、格式合法的 `taskId` 两个请求示例，再将协议与本目录的 [修订设计](design.md)冻结为临时教学 Git 提交。协议的状态定义、响应和安全声明沿用原始内容。

[默认配置](configuration.yaml)及[环境模板](environment.yaml)随生成结果发布。地址使用保留域名 `example.invalid`，公共头仅引用环境变量。回归用例把样例复制到临时目录，在回环地址根据独立的协议校验接收请求并检查回执。每条可运行的原用例必须同时通过 HTTP 状态、业务码与消息断言。设计用例所需的业务码字段绑定、测试数据或恢复证据见生成后的逐项对账。

在仓库根目录使用已能导入 `toolkit` 的 Python 运行以下命令。开发源码可配置 `PYTHONPATH=src`。

```text
python scripts/generate_python_api_example.py
python -m pytest -q src/test/python_api_test_generator/test_example_parity.py
```

第一条命令比较整个静态样例树。更新快照时使用 `--write`。输入与临时 Git 仓库留在测试侧，Skill 中的 `example/qa/` 提供可阅读的生成资产。
