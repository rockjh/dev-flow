# 用户认证模块示例（产物）

当前阅读层门禁：业务时序图必须把源码证明的独立交互边界表达清楚；表/视图/集合、消息 topic 和线程池不作为独立生命线，真实存储读写保留边界、精确对象名、中文业务描述和动作。普通实现类仍归并到所属服务，文字不得压线或遮挡图形。图后只输出 `visibility: business` 的业务分支表，技术校验行不渲染；正文不再输出“输入/结果/失败”段落。本例源码的账号和会话均为进程内字典，OAuth2 提供方函数也只是进程内返回模拟数据，因此不画数据库或远程交互，不添加虚假的 `%% interaction:<id>`。

本目录只保存渲染后的业务文档，是 `biz-flow-doc-generator` 阅读层示例的**输出**：

- `docs/biz-flow/00-用户认证登录及账号绑定与会话建立.md`：完整模块文档，覆盖两个入口（OAuth2 登录与账号绑定、密码登录与会话建立）。OAuth2 登录分为授权校验和账号绑定，密码登录分为凭据校验和会话登记。两个入口各含总览和两张子图，共 6 张时序图。
- `docs/biz-flow/业务流程覆盖总览.md`：业务范围、完整入口清单、注册覆盖审计与样张状态。
- `docs/biz-flow/biz-flow-doc-generator-version.json`：唯一版本/所有权基线。

示例源码与业务流程内容位于仓库测试侧：

```text
src/test/biz_flow_doc_generator/example/user_login/
├── app.py        # 示例源码（静态扫描，不执行）
└── analysis.py   # 时序图、矩阵、生命线、review 与 gap 对账
```

重新生成并校验：

```text
python src/test/biz_flow_doc_generator/test_example_sample.py
```

示例绑定示例源码的冻结事实与片段哈希，供阅读层和来源校验器复核；它只展示文档样式，未提交 6.11.0 的完整 `interaction_coverage`、`interactions` 和协调者复核。没有宿主回执与 `verify`/`accept` 记录，**不能作为验收证据**，也不能复制回真实项目的 `docs/biz-flow/`（真实文档只能由 `collect` 在通过 `check`、两次 `verify`、`accept` 后写入）。实际数据库读写的交互标记与来源证明结构参见 [预约名额取证示例](../../references/appointment-capacity.md)。

真实项目的模块文件名必须是 `NN-业务对象及核心职责概括.md`，由总览模块清单/CLI 生成；本示例的文件名符合该规则。
