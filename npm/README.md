# dev-flow 安装器

默认安装保留最小依赖。需要直连 MySQL、Redis、Elasticsearch 或 Kafka 的组件控制用例时，安装时显式加入组件驱动：

```text
npx dev-flow install --component-controls
```

也可在安装前设置 `DEVFLOW_COMPONENT_CONTROLS=1`。该入口通过同一 pipx 应用安装 `PyMySQL`、`redis`、`elasticsearch` 和 `kafka-python`；未安装组件驱动只影响对应组件的预检和 `devflow doctor` 可选诊断，不影响 HTTP 测试及其他 Skill。连接授权、独立目标白名单和写入恢复规则仍由 `qa/env/<环境>.yaml` 的 `data_sources` 与包内测试脚本控制。
