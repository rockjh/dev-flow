# user-login 示例源码与业务内容

本目录是 biz-flow 阅读层示例的**代码与内容源**，不属于 Skill 安装载荷：

- `app.py`：两个注册入口（密码登录、OAuth2 登录）的示例源码，只被静态扫描，不执行。
- `analysis.py`：示例的业务流程内容，包括时序图、业务条件矩阵、生命线、触发/功能/输入/结果/失败文案和逐 gap 对账说明。真实运行时这些内容由宿主子代理产出，这里固化为可复核的示例数据。
- `__init__.py`：使本目录可作为 `example.user_login` 包被测试导入。

生成与校验：

```text
python src/test/biz_flow_doc_generator/test_example_sample.py
```

脚本会扫描 `app.py` 得到冻结事实，绑定 `analysis.py` 中的业务内容，渲染完整模块文档，并写回 Skill 示例目录：

```text
skills/biz-flow-doc-generator/example/user-login/docs/biz-flow/
├── 00-用户认证登录及账号绑定与会话建立.md
└── 业务流程覆盖总览.md
```

`src/test/biz_flow_doc_generator/test_example_sample.py` 同时是守护测试：源码、业务内容或渲染器变化后未重新生成时会失败。

示例没有宿主回执与 `verify`/`accept` 基线，不是验收证据。
