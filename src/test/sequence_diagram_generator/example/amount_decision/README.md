# amount_decision 示例源码与需求输入

本目录是 `sequence-diagram-generator` 示例的**源码与输入源**，不属于 Skill 安装载荷，也不会被测试导入或执行：

- `app.py`：最小金额判定示例源码，只被静态读取并记录提交快照，不运行。
- `requirements.md`：需求提案输入，包含金额判定规则和一条待实现的验收通知。
- 本目录没有 `__init__.py`，是纯静态示例文件，不构成 Python 包。

Skill 侧只保留 revision-zero 版本基线：

```text
skills/sequence-diagram-generator/example/docs/sequence-diagram/sequence-diagram-generator-version.json
```

复核时把本目录的 `app.py` 与 `requirements.md` 复制到独立工作区并提交为 Git 快照，再依次执行 `devflow sequence-diagram-generator init`、`discover`、`prepare`；具体命令见 `skills/sequence-diagram-generator/example/README.md`。

示例没有宿主回执、`verify`/`accept` 记录或线上发布记录，不是验收证据。
