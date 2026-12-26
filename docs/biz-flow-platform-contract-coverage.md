# biz-flow 业务流文档生成能力改造

状态：通用改造、发布与覆盖安装已完成，目标项目业务文档已全范围验收。完整回归已执行；E2E 源码快照比较仍有原始提交亦可复现的失败，不计为通过。本文使用仓库相对路径与 CLI 返回的工件指针，不预设项目、框架、模块数或入口数。

## 1. 目标与职责

按目标项目的主要业务域生成 `docs/biz-flow` 文档。设计资料指导业务归属和命名，固定提交的源码证明当前生效行为。一个业务域对应一个有序号的 Markdown，域内各触发方式和业务场景保留独立入口章节。正文包含业务标题、触发、功能、输入、时序图、分支矩阵、结果和失败边界。

Skill 主要指导 Agent 如何完成工作。Agent 选择适当的只读工具探索源码、配置、调用链和相关依赖契约，判断业务动作、条件和保证；静态适配器提供注册清单、可达事实索引与疑点位置。静态适配器未展开某个框架或语言结构，不等于业务行为不存在，也不能自动替 Agent 判定最终阻塞。

通用规则只约束证据、安全、交付和验收，不引入项目业务词典、包名前缀白名单、固定 Controller 名称、模块名或预期解锁率。不预建未出现的框架适配，不要求每个内部方法对应一条图消息。

## 2. 两阶段流程

第一阶段扫描注册的 HTTP、消息、任务、事件、导入、CLI 和受支持的平台触发。辅助方法、线程池提交和 Lambda 不独立计入口；同一触发链去重，独立注册的回调、消费者和恢复任务分别保留。每个候选只能有一个业务归属、有证据的排除或明确的待识别结论。

总览保留完整入口清单、排除、注册覆盖和分析状态，模块骨架仅含标题。对话直接展示业务模块文件名、业务描述、入口数量三列表，以及排除与识别疑点。`check --stage entries` 独立验收入口目录，不以深调用链分析成功为前提。沿用会话中已有的分类授权，只有源码/映射绑定实质变化才重新核验。

第二阶段 prepare 冻结所选入口任务，当前会话实际执行只读原生代理分析，再 collect 结果。代理必须读取提交快照，沿入口追踪结果相关的校验、状态保护、读写、外部调用、失败、清理、异步和恢复；共享链可以复用已核实证据，各入口差异仍须独立核对。原生执行能力和并行结论以当前宿主实际工具记录为准。

## 3. Agent 源码复核结果

默认业务表达使用可选 `analysis.business_flow`，精确 `annotations` 模式保留用于细粒度审查。两种模式绑定相同入口、源码指纹、facts_hash 和宿主回执，均不能修改冻结事实。

| 结果部分 | 要求 |
| --- | --- |
| review | 触发、具体业务目的、输入、结果和失败边界，中文表述及来源引用 |
| business_flow.title | 明确业务对象和动作，避免泛化套话或技术类全名 |
| business_flow.sources | 相对路径、唯一 evidence_id、行区间、声明身份和片段 SHA-256；至少覆盖入口及支撑结论的源码 |
| business_flow.diagram | sequenceDiagram、autonumber；按业务动作表达，每个参与方、消息、Note 和控制语义行前有 `%% evidence:<source-id>` |
| business_flow.matrix | 每个主要条件的行为、数据读取与比较、写入或副作用、业务结果，以及结构化 evidence_refs |
| business_flow.gap_assessments | 与冻结 gaps 逐项对账，结论为 resolved、boundary 或 unresolved，并解释实际条件、影响和保证 |
| business_flow.unknowns | 仍不能确认且会影响结果、状态或副作用的问题；存在时阻断相关入口 |

source proof 由 CLI 对固定提交复核，哈希算法为 UTF-8 编码的 `sha256('\n'.join(splitlines()[line-1:end_line]))`。技术声明、路径和行号保留在结构化证明、Mermaid 注释及外部 manifest；可见正文不铺源码类名或独立证据章节。

多个技术调用可以合并为一个业务动作，但不能改变实际执行顺序、条件、存储对象、结果和入口/后台边界。构造、映射、上下文、模板生命周期等只有在影响业务结果时进入可见图，证据中仍保留其影响。已证明抛出后停止正常继续路径，catch 与 finally 按真实控制关系表达。

## 4. 逐项判断适配器疑点

prepare/resume 的 behavior_report 和 entry_facts 是分诊输入。Agent 根据 target、receiver、声明签名、来源、controls、配置和依赖证据回到冻结源码判断，不按整类 gap 统一放行或统一阻塞。

- `resolved`：源码证明真实业务语义，具体说明条件、动作及结果。
- `boundary`：源码证明入口承诺的边界，例如只完成提交，远端处理由独立回调反馈；不能用边界隐藏本入口必须明确的写入、异常或状态。
- `unresolved`：源码与合法契约仍不能证明关键语义，保留受影响入口的阻塞和下一恢复动作。

精确模式继续支持 `ADAPTER_GAP_REVIEWED|finding_id` 的结构化源码复核，以及已实现的 typed `evidence_request`。请求需精确匹配现有语义；CLI 重建事实而生成新任务包时，全部所需任务重新分析并使用真实新回执。同包 resume 才能复用有效结果及原回执。

外部接口只证明本仓库可见的请求与响应契约，不虚构外部项目内部处理。存储参与方使用真实表、集合、键、文件或对象名称，查询构造不等于 IO，存储返回不等于事务提交。执行器接口不证明异步执行，任务接受不证明后台完成。真正未知的关键结果、状态、副作用、对象或调度保证继续阻断。

## 5. 验收与恢复

全范围完成必须满足：注册候选对账、注册覆盖无关键未决、全部所需入口实际分析、业务文档完整、源码证明与回执有效、实际 Mermaid 渲染通过，以及连续两次 verify 后 accept。入口目录、prepare、gap 下降或部分模块 accepted 均不能替代全范围验收。

所有生成命令保留固定 target、commit/dirty/fingerprint、归属、唯一写入者、锁与脱敏。项目只留业务 Markdown 和 `docs/biz-flow/biz-flow-doc-generator-version.json`；过程数据使用 CLI 返回的共享工件路径。目录外路径、软链接/junction 别名、陈旧指纹、关键证据缺失或失败门禁不得推进基线。

验收前 verify 失败后修复并重新连续执行两次；accepted 运行的后续 verify 保持 accepted。模块范围验收只证明该范围，不推进全项目基线。清理失败不推进基线；Windows 长子路径及目录别名使用既有受保护实现与平台回归验证。

## 6. 版本、发布与覆盖安装

本轮 biz-flow Skill/adapter 目标为 5.3.0，领域 schema 6、宿主协议 5.0。可选 business_flow 在核心权威 schema 正式声明，既有必需事实与宿主交接结构保留；旧 adapter 缓存失效，旧运行不转换为本轮证据。

同步 `skills/biz-flow-doc-generator/` 的主 Skill、默认提示词与相关参考；公共 diagram-conventions 仍由 sequence-diagram-generator 维护并通过同步脚本生成副本。发布脚本生成 npm 载荷，不手工维护副本。

在工具仓库执行相关回归及完整要求：

```text
python -m pytest -q
python -m compileall -q src/toolkit src/test
git diff --check
python scripts/release.py
```

核验唯一 devflow 入口、Python/npm 版本一致、各 Skill 单一规范目录及载荷字节一致；覆盖 npm → pipx → Skill 安装后运行 doctor。实际目标项目使用本次安装版重新 discover/prepare/collect/check/verify×2/accept，不以夹具或其他环境历史记录替代。

升级项目锁时显式归档工具旧资产和锁，保留人工内容、已确认归属及原已验收基线，再初始化当前版本并对账。不得写入未验收 target、改写历史 manifest 或回执。

## 7. 实现与验证定位

| 能力 | 位置 |
| --- | --- |
| 入口注册和归属 | src/toolkit/biz_flow_doc_generator/discovery.py、documents.py |
| 静态可达事实和索引 | evidence.py、java_behavior.py、python_behavior.py、tree_behavior.py |
| 业务复核、精确注解和补证 | core/schema.py、validation.py、supplement.py |
| 固定提交 proof 复核 | cli.py 的 _validate_business_sources |
| 确定性文档、渲染与验收 | documents.py、cli.py、orchestration.py |
| 原生任务、回执与快照安全 | host.py、core/agents.py、core/artifacts.py |
| Skill、公共图规范和发布 | skills/biz-flow-doc-generator/、scripts/release.py、scripts/sync_sequence_conventions.py |

最终报告提供完整模块表、入口/排除/覆盖结论、验收数量、两次稳定性、实际渲染结果、target/dirty/fingerprint、退出状态和脱敏权威指针。仍有必需入口未完成时继续恢复，不能仅凭结构校验通过宣布完整业务文档交付。
