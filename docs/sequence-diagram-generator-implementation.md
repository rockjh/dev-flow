# sequence-diagram-generator 实施与验证记录

规则来源为根目录 AGENTS.md。Skill 4.1.0；领域 schema 5；宿主任务协议 5；工具版本见 `pyproject.toml`。本文记录实际结果；验收范围限定为本地时序图工作流。

## 目标形态

该领域为语言无关的本地时序图工作流：CLI 不再解析任何语言，语言识别与分析深度由宿主子代理承担，CLI 只负责图形格式契约、证据锚点解析、工件所有权、版本锁与渲染验收。

## 已实现

`init` 记录版本基线；`discover --intent implementation|proposal|description` 记录提交快照、声明的入口名（自由文本，CLI 不解析）与需求/描述输入；`prepare --entry ... --confirm` 冻结声明范围、快照指纹与执行模式，并生成宿主任务包；`collect` 收下子代理返回的分析事实与标注，组装运行时序模型，解析证据锚点、校验结构/顺序/需求映射、渲染并记录业务资产；`check` 严格只读；`verify` 重新解析冻结锚点并从冻结事实确定性重建文档包；`accept` 在项目域锁下提交并维护版本锁。唯一入口仍为 `devflow = toolkit.cli:console_main`。

规范 Skill 位于 `skills/sequence-diagram-generator/`，含相对引用资料与 revision-zero 示例，不含伪造执行或线上记录。项目基线只使用 `docs/sequence-diagram/sequence-diagram-generator-version.json`。

## 移除的本地分析层

删除 `src/toolkit/sequence_diagram_generator/adapters/`（python/java/javascript/typescript/go/rust 六个适配器与私有分析骨架），并删除 `scanner.discover/analyze`、`AdapterRegistry`、`AdapterCapabilities`、`DiscoveryCatalog`、`FlowModel.adapter_fingerprint`、`RunManifest.adapter_fingerprint` 与 `TaskPackage.facts/model_hash`。`SourceSnapshot` 只保留提交快照清单（文本文件），不再按语言分类。

`core/syntax.py` 与 tree-sitter 依赖保持不动：biz-flow 的源码证据仍依赖它们（`biz_flow_doc_generator/{evidence,discovery,java_behavior,supplement,tree_behavior}.py`），`scripts/verify_sequence_dependencies.py` 继续校验其 wheel 可用性。`core/doctor.py` 去掉 `sequence.<language>` 语法 smoke，改为单一 `tree-sitter` 检查（required_for: biz-flow），保留 `mermaid` 与 `feishu`；`npm/scripts/install.js` 同步去掉逐语言门禁。

`control_flow.build_control_flow` 保留：它只遍历结构化控制树，与语言无关，CLI 仍用它从子代理返回的树派生证据 CFG，供顺序门禁与原生布局使用。

## 门禁语义

替代被移除的确定性重建的主门禁是证据锚点解析：每条证据的 `line:N`/`line:N-M` 锚点必须在记录的提交快照中落在该路径的行范围内、文本非空，且步骤、控制出口与参与者角色只绑定属于自身目标的证据。不可解析即阻断该单元。`verify` 的 `reproducible` 现在是「锚点仍可解析 + 从冻结事实确定性重建的文档包摘要一致」，不再声称独立重建语义；CLI 不证明业务解释绝对正确，也无法证明语义完备性，未取证区域必须由子代理显式声明为缺口。

所有领域的时序图共享文字排版契约：参与者、消息、便签和控制标签按显示宽度用显式 `<br/>` 折行，`core.sequence.validate_sequence` 拒绝超过 40 显示宽度且未断行的可见文字；未显式配置的图由 `ensure_sequence_layout` 补 `wrap=false`、`useMaxWidth=false`、`actorMargin=260`、`diagramMarginX=120`、`messageMargin=80`、`noteMargin=30`、`messageAlign=left`、`mirrorActors=false` 等默认值，避免渲染器自动折断参与者身份、文字压线或画布裁切。各 Skill 同步 `scripts/verify-layout.mjs`，在真实渲染后测量文字与生命线、激活条、箭头及其他文字的碰撞；控制框/分区/便签标签在自己的框内时，背后经过的框线不算压字。`passed=true` 才算几何验收，缺少 Node/mmdc 只能报告 `not_run`，可用渲染器或检查器失败即阻断。

## 测试夹具

`src/test/sequence_diagram_generator/fixtures/recorded-facts.json` 是移除适配器前（commit `1c80a02`）在一次性 worktree 中真实运行旧分析器得到的输出，作为测试输入长期保留；`model_factory.py` 通过 `repository.from_dict` 还原这些事实。旧适配器/语言语义/边界/CFG/线程完成等测试模块随之删除，其余格式、所有权、交接与布局测试改为使用记录事实，覆盖保持不变。

## 兼容性

这是一次不保留兼容的契约升级：Skill 3.1.0 → 4.0.0，领域 schema 4 → 5，宿主协议 4 → 5，`core/SEQUENCE_SCHEMA_VERSION` 4 → 5。旧 run 因 `workflow._load` 的版本比对被直接拒绝，没有迁移代码。CLI 命令面变化：`prepare` 的 `--entry-id` 改为 `--entry`，移除 `--all-entries`（入口在 discover 声明、prepare 选择）。

## 验证

```text
python -m pytest -q
python -m compileall -q src/toolkit src/test
git diff --check
python scripts/release.py
```

全量回归与发布验证结果见下表；`dist/`、npm wheel/vendor/tgz、缓存与本地状态均未加入提交。

| 检查 | 结果 |
| --- | --- |
| 定向回归 `sequence_diagram_generator` + `core` + CLI/Skill/release 契约 | **174 passed, 1 skipped, 4 subtests passed**（202 秒，2 次复跑结果一致） |
| 其余领域全量 | 未跑完：本机 Git 被 TRAE 的 `core.hooksPath` 包装，单次 commit 约 22–58 秒，下游各领域全量需数小时。两次部分运行分别到达 9 项（全 PASSED）与 190 项（无 F/E）后中止；先前 3 个 biz-flow 失败单独复跑均通过，属环境计时抖动 |
| `compileall` / `git diff --check` | 均 exit 0 |
| `scripts/verify_git_snapshot_policy.py` / `sync_sequence_conventions.py` | 均 exit 0 |
| `python scripts/release.py` | 通过：wheel 仅含 `toolkit/` 与唯一 `devflow` 入口，无 adapter 模块；三个注册 Skill 各一个规范目录进入 npm 载荷 |
| CLI 冒烟 | `init → discover --entry → prepare --entry --confirm → check --stage entries` 与 `schema …scope-analysis` 实际执行通过 |

## 4.1.0 文字排版增补验证

- `python -m pytest -q src/test/sequence_diagram_generator src/test/core src/test/test_skill_contract.py`：**152 passed, 1 skipped**。
- biz-flow 定向排版/渲染回归：**81 passed, 1 skipped**。
- `node skills/sequence-diagram-generator/scripts/verify-layout.mjs <mmdc> ...`：biz-flow 示例 6/6、sequence renderer 5/5、E2E 生成图 3/3 全部 `passed=true`，碰撞、文字重叠、裁切和过小文字均为 0。
- `python scripts/release.py`：通过；npm 载荷包含三个 Skill 及各自同步的 `scripts/verify-layout.mjs`。
- 全量 `python -m pytest -q` 在当前并发工作区未完成（既有 Git 夹具耗时较长）；上述定向套件、领域回归和真实浏览器几何检查均通过。

## 验证边界

- 宿主真实性仍为 host-attested：CLI 只验证结构与一致性，子代理返回的事实是其自身判断，CLI 只证明锚点可解析与结构自洽。
- 不再有适配器能力清单可查询；未覆盖语义（动态分派、未观察并发、未展开宏等）由子代理显式声明，不再由固定 critical gap 兜底。
- 飞书线上发布仍不属于本 Skill 的完成门槛；运行时保留的发布协议未在本轮重新验收。

## 飞书在线大框横向留白增补

用户确认的是飞书在线白板，不是本地 Markdown 的 Mermaid 排版。`whiteboard-cli`
0.2.13 从时序图转换的 `alt / loop / opt` 是 `combined_fragment` 单列表格，原表
宽由 `table.meta.col_sizes` 决定，消息坐标始终不动；直接调 Mermaid 的
`boxMargin` 不会改变这些表列的宽高。用户确认横向放宽幅度后，新增 Skill 脚本
`scripts/widen-frames.mjs` 与 [在线白板说明](../skills/sequence-diagram-generator/references/online-whiteboard.md)：
在授权的飞书画板写入前，对刚由安装版 `whiteboard-cli` 转换出的原始 JSON
精准扩边，每个 `alt / loop / opt` 的 `x` 减 24 px、`width` 和单列
`table.meta.col_sizes[0]` 各加 48 px；纵向、消息、生命线、激活条、样式、
文字、绑定和其它节点均不变。原始转换件不可覆盖，只接收未扩边文件，异常
结构/已存在的输出不写回。`SKILL.md`、默认提示词和参考说明要求显式授权时执行
此步骤；在线保存与回读仍由安装的飞书 Skills 负责，不把本地调试或重绘样张
当作在线验收证据。此增补保留既有 Skill 版本 4.1.0，不改变 schema 和项目基线兼容性；
不修改用户文档，也不把离线检查记为在线验收。


## 交付类型与证据护栏（9.15.0 / Skill 5.0.0）

按[交付护栏方案](sequence-diagram-generator-delivery-guardrails-plan.md)实施。当前 `publish` 协议仍只实现独立类型 `native-board-cards` 的实验性原生布局，不是时序图的等价排版；原始 `sequence-diagram` 当前没有已验证的线上发布路径，`prepare` 关闭并保留本地已验收基线。未新增任何真实飞书写入或线上验收。

- 写前请求把目标覆盖授权、发布方式、替代类型选择分开；`--type-change-selection` 必须是明确选择的类型 `native-board-cards`，不能用“拆图、缩写、改画法”或写目标权限替代。发布 manifest、回执和 `publication/delivery-report.json` 分别记录原类型、所选类型、实际类型，以及本地事实、渲染、几何和线上结构、几何、类型结果。`original_goal_complete` 只在原时序图完整通过时成立；独立授权替代类型有独立验收位，不继承原目标。
- 线上原始节点、实际预览几何是独立证据。几何报告必须绑定本次目标的场景、预览路径及摘要、节点版本摘要和测量工具，零告警但类型不符不能通过；缺测量、旧预览、错误类型和已失败的收集回执均为终态，不能用重交的另一份成功回执翻案。原类型线上失败保持本地 accepted 不变。
- `delivery.py` 的 `sequence_expectation` 从已验收 Mermaid 独立推导参与者、有序消息、方向／返回／异步箭头、控制框及激活跨度；`NativeSequenceAdapter` 是安装版 `whiteboard-cli 0.2.13` 的版本化结构适配器，按实际本地导出夹具核对，不硬编码为所有工具的通用标准。新增 `async/par/self/br` 中性夹具及 `test_delivery_guardrails.py`、发布失败终态和几何绑定回归；所有线上证据均为合成协议输入，不能当作真实线上验收。
- 规范 `SKILL.md`、`online-whiteboard.md`、`feishu-publish.md`、`verification.md`、`diagram-conventions.md` 及默认提示词同步；后两者通过现有同步脚本更新到 biz-flow、python-api 的副本。版本升级为工具 9.15.0、Skill 5.0.0、domain schema 6；静态契约同时更新 `TaskPackage.protocol_version`。历史 run 由现有 tool/skill/schema 三元组门禁拒绝继续使用；旧发布记录缺新字段时只按未授权替代类型／缺几何证据处理，不推断类型变更同意，也不改写旧历史。旧 `online_verified` 字段仍表示保存的发布协议结果，不能代替原交付类型完成位。

本地验证（本任务结束时）：完整 sequence_diagram_generator 定向套件 **159 passed, 1 skipped**；新交付护栏回归通过；本地真实 mmdc/verify-layout 集成组 **5 passed, 1609 deselected**；Skill/发布/CLI/Mermaid 标记等契约定向 **70 passed, 24 subtests passed**；core 定向 **46 passed, 2 deselected, 4 subtests passed**；`compileall`、`git diff --check` 均 exit 0（后者只有既有未提交文件的 CRLF 转 LF 告警）。全量 `python -m pytest -q` 在本轮持续运行至交付结束时仍未完成，因此不声称全量通过。以上不包含任何真实飞书平台回读或线上验收。
发布：`python scripts/release.py` exit 0。wheel 仅含 `toolkit/` 与 `dist-info`，唯一入口 `devflow = toolkit.cli:console_main`；tgz 内嵌 wheel 与 dist 相同，三 Skill 载荷与规范源逐字节相同。在 `%TEMP%` 外的本任务隔离目录执行 npm→pipx→Skill→doctor，exit 0、`healthy=true`、tree-sitter/mermaid 检查通过；再用同一 tgz 正式 `npm install -g` 覆盖当前用户环境，`devflow version --json` 为 **9.15.0 / sequence schema 6**，`doctor --json` healthy=true；pipx 安装的127个运行时文件与 wheel 一致，用户三个 Skill（18/48/16文件）与规范源一致，npm 解析的 pipx 绝对路径为 `C:\Users\306533\.local\bin\devflow.exe`。用户 venv 原有 10 个非本次创建的 `*.bak-*` 残留未删除。

## 时序激活跨度与转换器几何校准（schema 6 修补，2026-12-20）

> 历史记录（已被 2026-12-20「全参与者激活与首尾留白归一化修复」取代）：本节“移除固定 20 单位首尾留白假设及坐标改写”“校验只接受未改写的真实转换稿”以及“仅技术参与者激活”的结论不再有效；保留原文仅作历史追溯。

- 修正 `delivery.sequence_expectation` 的同参与者嵌套激活：每个 `activate` 各自入栈一个未闭合跨度，每次合法 `deactivate` 按 LIFO 弹出并记录结束；多余关闭与最终未闭合仍抛错。旧实现只在 `active==0` 时关闭外层，既丢失内层跨度，又在同一参与者多次显式激活全部关闭后残留旧项误报未闭合。
- 以安装的 whiteboard-cli 0.2.13 真实导出为准：激活条坐标相对其生命线父容器，需叠加父容器绝对原点（含生命线自身 y）。激活条覆盖按 `y0<=消息 y<=y1` 的锚点模型，与 Mermaid 绘制游标期望逐条比对：跨参与者消息后 `activate` 覆盖自该消息起；同参与者自调用锚点位于其开启的激活条上缘之上 50 单位，故自调用后 `activate` 从下一条消息起覆盖；`Note`、`alt/else/loop/par/end` 等绘制边界之后 `activate` 从其后消息起覆盖；`deactivate` 覆盖到此前最后一条消息。该模型在只读归档 120 张合法标准 Mermaid 与真实转换稿上 120/120 跨度一致。
- 移除固定 20 单位首尾留白假设及 `normalize_sequence_activations` 坐标改写（同时删除 `skills/sequence-diagram-generator/scripts/normalize-activations.py`）：真实 0.2.13 的留白随相邻语句、自调用、便签与控制框高度变化，120 张归档只有 54 张为 `(-20,-20)`。校验只接受未改写的真实转换稿；`native.activation_spans` 与 `native.activation_endpoints` 仍拒绝缩短/移动激活条、缺失端点与未覆盖消息，`native.cross_lane_activation` 拒绝跨列连线被中间参与者激活条遮挡。
- 新增中性真实转换夹具 `whiteboard-cli-sequence-{nested,triple,short-self}.mmd/.json`（同一参与者两层/三层嵌套、自调用后短激活）及损坏负例回归。`core.sequence.validate_sequence` 恢复为既有语义：技术参与者请求需激活、嵌套/分支深度与成对性检查；不把“首条消息前不得激活”“technical response sender is not active”或固定 20 留白作为通用 Mermaid 门禁，避免误拒归档的已验收合法写法。`sequence_expectation` 不再被这些非通用 core 规则阻塞。
- 本地定向验证（2026-12-20 21:16 后）：`src/test/core`、`src/test/sequence_diagram_generator`、`src/test/biz_flow_doc_generator/test_layout_script.py` 合计 **214 passed, 1 skipped, 6 deselected, 4 subtests passed**；原接口测试回归组（已移除）历史记录为 **186 passed, 15 subtests passed**；`scripts/sync_sequence_conventions.py --check` exit 0；只读归档 120 张中 `validate_sequence` 120/120 通过、`sequence_expectation` 120/120 可解析、`native_sequence_report` 74/120 全通过、其余 46/120 仅 `native.cross_lane_activation` 失败（真实转换器把长激活条置于中间生命线上，是既有真实遮挡，不是规则误报）。本次未重装、未发布、未写任何线上画板；飞书 SVG 的文字压线/重叠仍需独立的在线渲染验收。


## 2026-12-20 全参与者激活与首尾留白归一化修复

用户明确的新规则取代上文 21:16 的“无固定留白/仅技术参与者激活”结论：

- **所有声明的参与者（包括 actor，例如运营人员、用户、测试脚本）都必须有激活块，不再有 actor 例外。** 每条消息的发送端和接收端都必须处于激活状态，包括请求、返回、自调用、通知和异步投递的接收方；返回消息期间保持激活，控制分支与循环体保持进入时的激活深度。跨列消息被中间参与者的长激活条遮挡时，在 Mermaid 中把该激活拆为多段，保持同一逻辑处理窗口与成对语句；不给每条消息机械开关激活，也不为满足门禁虚构调用或返回。
- **公共 Mermaid 门禁** `toolkit.core.sequence.validate_sequence` 接受所有声明参与者（含 actor）的激活；缺少激活、消息端点不在激活条上、未知参与者、失衡跨度、控制分支边界错误均阻断。`sequence_expectation` 与版本化的 `whiteboard-cli 0.2.13` 原生适配器一同校验结构。
- **共享的通用归一化** `toolkit.sequence_diagram_generator.delivery.normalize_activation_edges(raw_nodes, *, padding=ACTIVATION_EDGE_PADDING)`（发行包/CLI 名为 `devflow`，导入包为 `toolkit`；它是 Python 函数，不是脚本）返回新列表且不修改输入。`ACTIVATION_EDGE_PADDING = 20` 个 whiteboard-cli 原生单位：覆盖首消息的每块激活条上缘调整为首消息 y 减 20，覆盖末消息的每块激活条下缘调整为末消息 y 加 20，只改这些激活节点的 `y`/`height`；中间激活条、消息、生命线、文字、样式与控制框不变。原始转换稿必须原样保留，归一化后的副本另存；不得手改原生节点、不得用 Mermaid 边距代替、不得把归一化或已扩宽的 JSON 再喂给转换器。
- **新流程**：安装版 whiteboard-cli 原始转换 → `native_sequence_report(mermaid, raw["nodes"], require_edge_padding=False)` 校验原始结构 → `normalize_activation_edges` 归一化首尾各 20 → `native_sequence_report(mermaid, normalized_nodes)` 以其默认 `require_edge_padding=True` 全规则通过（含 `native.participant_activation`、`native.activation_spans`、`native.activation_endpoints`、`native.cross_lane_activation`、`native.activation_edge_padding`）→ `node <skill>/scripts/widen-frames.mjs <diagram.normalized.json> <diagram.widened.json>` → 授权 `--input_format raw` 写入 → 回读导出节点结构和实际预览几何验收。写入前还须检查消息端点覆盖、首尾留白与文字交叉遮挡；原生结构检查不等同于在线文字几何验收。
- **扩框脚本更新** `skills/sequence-diagram-generator/scripts/widen-frames.mjs`：目标仍仅顶层单列 `alt`/`loop`/`opt` 组合框，但不再只给每边固定加 24（合计 48）。以同一 raw 中全部顶层 `life_line`（含 `actor_lifeline`）的 `x` 与 `x+width` 求最左/最右范围，目标左界 `max(0, 最左 x - 24)`（贴齐画布原点 0，无 actor 的纯 participant 图常为 0）、右界 `最右 x+width + 24`，并与原框范围取并集（更宽的框不缩小）；有效宽度取 `table.meta.col_sizes[0]`（`node.width` 原生可为 0）。写入框 `x`、`width`、单列列宽与标题行 `table.meta.row_sizes[0] = max(原值, 56)`；其余行高、行/列数、`cells`、样式、`y`、`node.height` 以及消息、生命线、已归一化的激活条等其它节点保持不变。每框宽度增量不同；输出到新文件，不覆盖输入或已有输出。存在父容器、非单列、缺标题/生命线、非法值、输出等于输入或已存在时非零退出且不写输出；目标左界为负时钳制为 0，不拒绝。
- **文档同步**：更新 `skills/sequence-diagram-generator/SKILL.md`、`references/online-whiteboard.md`、`references/diagram-conventions.md`、各业务域相关参考与示例及 `skills/*/agents/openai.yaml` 默认提示词；运行 `scripts/sync_sequence_conventions.py` 将公共规范与布局检查器同步到 `biz-flow-doc-generator` 和 `python-api-test-generator` 的派生副本，`--check` 通过。公共规范中的 Mermaid 示例已加入 actor 首尾激活。
- **验证结果（本地，2026-12-20）**：`python scripts/sync_sequence_conventions.py` 与 `--check` 均 exit 0；负责人维护的非 `example` 时序图示例（公共规范两侧派生副本、`appointment-capacity.md` 两张和 `scenario-artifact-policy.md` 一张）`validate_sequence` 全部通过；`src/test/sequence_diagram_generator/test_widen_frames.py` 22 passed。`python -m pytest -q src/test/test_skill_contract.py --no-header` 为 17 passed、20 subtests passed，唯一失败 `test_all_skill_diagram_examples_pass_the_runtime_gate` 来自仍待其他子代理更新的 `skills/biz-flow-doc-generator/example/user-login/docs/biz-flow/00-用户认证登录及账号绑定与会话建立.md`（6 张图仍缺 actor 激活），本任务未改 `skills/*/example/`。不声称真实飞书在线验收；未改版本号、未提交或推送。

## 2026-12-21 激活条最小可读高度修复

- 问题根因是通用归一化规则：只调整覆盖首/末消息的激活条到首尾各 20，单消息激活条可能只有 20 单位高；不是对某张业务图做定制修复。
- 新增 `ACTIVATION_MIN_HEIGHT = 40`。`normalize_activation_edges` 保留首尾各 20，并为覆盖消息的短激活条向外补足高度；无消息覆盖的转换器短条（例如自调用后短激活）保持原样。补全必须保持每条激活条覆盖的消息 ID 完全一致，否则抛出错误阻断；安全空间不足时也不产生低于 40 的交付稿。
- `native_sequence_report` 的默认交付门禁新增 `native.activation_min_height`。原始转换稿的 `require_edge_padding=False` 结构预检不检查该高度，仍由归一化后的完整门禁验收。二次归一化不叠加扩展。
- 公共规范、在线白板交接、Skill 与默认提示词同步；`sync_sequence_conventions.py --check` 通过。工具版本为 **9.17.0**，sequence-diagram-generator Skill 版本为 **5.2.0**，领域 schema 保持 6。
- 本次本地回归：核心/原生校验/扩框 **93 passed**；Skill/发布契约 **23 passed，20 subtests passed**；`compileall`、`git diff --check` 通过。
- 真实在线更新（已获用户明确授权）：按原 token 覆盖写入 9 张时序图，逐张 raw 回读均通过 `native_sequence_report`，首尾留白均为 20；原先 20 单位高的单消息激活条补足到至少 40。9 张 SVG 均成功导出，9 张 Mermaid 真实布局检查均通过（文字压线、重叠、裁切告警均为 0）。

## 2026-12-21 时序图视觉风格统一（参考飞书画板）

- 以用户提供的飞书 wiki 参考画板（2.4.3 流量运营和统计）为视觉基线：连线为黑色窄实线、末端 `line_arrow`、起点 `none`；节点文字 14px regular `#1f2329`；连线文字 14px regular、居中压在连线上（`caption_position_type=0`）。
- 新增通用原生后处理 `toolkit.sequence_diagram_generator.delivery.normalize_sequence_styles(raw_nodes)`：在箭头修复和激活条归一化之后，对独立副本统一全部消息连线为 `#000000` narrow solid（含返回线）、消息文字为 14px regular `#1f2329` 居中压线；统一生命线 `#f0f4fc`、激活条 `#d6dcf3`、便签 `#fef1ce` 的黑色窄边；控制框保留原有 `#f5f5f5` 中性底色，边线与文字按参考对齐。只改视觉字段，不改消息文本、方向、端点、激活跨度和控制框几何。
- `native_sequence_report(..., unified_style=True)` 新增 `native.sequence_style` 门禁：拒绝仍为虚线或非黑色的连线、未压在自身连线上的消息文字、非 14px/非居中/非 regular 的消息文字，以及错误的节点填充、边框或字体；普通报告保持既有实虚线语义比较。样式统一不等于箭头几何修复，0.2.13 的 `refX=7`/尾部 gap 问题仍按既有在线验收边界报告，不宣称线上验收通过。
- 通用规范与 `online-whiteboard.md` 明确：仅允许消息文字压在自身连线上，其余文字压线仍阻断；本地 Mermaid 的既有虚线返回写法不变，原生飞书画板按统一后样式交付。
- 同步 `SKILL.md`、`references/online-whiteboard.md`、`references/diagram-conventions.md`、`references/verification.md` 及两个派生 Skill 副本；Skill 版本 **5.6.0**，工具版本 **9.19.2**，领域 schema 保持 6。
- 本次仅修改通用 Skill、运行时与测试并覆盖安装到用户目录，未重写任何线上画板。

## 2026-12-22 生命线按入口与首次访问顺序排列

- 问题根因：`SequenceRenderer` 用 `sorted(roles)` 按名称排序生命线，`FeishuLayoutBuilder` 也用 `sorted(...)` 排原生泳道，因此图从左到右只是字母序，不是访问顺序。
- 修复：Mermaid 声明、参与方文字清单和原生泳道共用 `_ordered_participants`。入口（声明的入口或发起方）固定最左；其余按图中从上到下展示的消息（含 `alt`/`else`/`loop` 等控制分支）首次作为发送方或接收方出现的顺序排列，未出现的声明参与者才按名称兜底。返回消息不会重排已确定的生命线；删除按名称排序生命线的行为。
- 提示词与参考同步：`SKILL.md`、`agents/openai.yaml` 默认提示词、`references/diagram-conventions.md`、`references/verification.md` 写入同一规则；`scripts/sync_sequence_conventions.py` 同步到 biz-flow 和 python-api 的公共约定副本。
- 回归：新增 `src/test/sequence_diagram_generator/test_lifeline_order.py`（Mermaid 控制分支、提案发起方、原生泳道），修正 `src/test/core/test_sequence.py` 对旧名称排序别名的断言；核心/顺序/原生/技能/发布/CLI 定向测试 314 passed、1 skipped、23 subtests passed。真实 mmdc 渲染的多生命线示例几何报告 `passed=true`、`collisions=0`。
- 发布与安装：工具版本 **9.19.3**，sequence-diagram-generator Skill **5.7.0**，领域 schema 保持 6。`scripts/release.py` 生成 wheel 与 npm 载荷；在隔离目录验证 npm → pipx → Skill 同步 → `doctor` 通过，随后用同一发布包覆盖安装当前用户目录。用户目录 `devflow version --json` 为 9.19.3，`doctor --json` healthy=true；安装版已按同一消息顺序验证 Mermaid 与原生泳道输出，三个 Skill 文件与规范树逐字节一致。未写任何线上画板。

## 2026-12-23 嵌套控制框、业务文案与压线文字（Skill 5.8.0）

- 根因：whiteboard-cli 0.2.13 把嵌套 `alt/loop/opt` 导出为无 `parent_id` 的顶层单列 `combined_fragment`；旧扩框脚本对每层都计算同一生命线范围，导致父子框左右边框完全重合。现在按 `y` 到 `y + sum(row_sizes)` 的严格纵向包含恢复父子层级（相同或部分相交的框拒绝猜测），从最内层向外计算；内层目标为生命线范围 `[max(0, minLifeX - 24), maxLifeRight + 24]`，每个父框至少比直接子框每边多 `FRAME_NEST_INSET = 16` px，因此不会共享左右边框。外层允许负 `x`（飞书画板节点允许负坐标），每框仍与原范围取并集且不缩窄，标题行仍至少 56 px；`y`、`node.height`、`row_sizes[1:]`、`cells`、样式及其它节点不变。summary 增加 `nest_inset_px`、逐框 `nest_depth`/`child_ids`。
- 新门禁 `native.frame_nesting` 检查真正纵向嵌套的控制框：父框必须严格包住子框，边线不得共用或越过；互不重叠的框不误伤。新增 `native.business_language`（原生）与 `document.business_language`（Mermaid）拒绝高置信度类名、方法名、异常类、框架 API、代码字面量和表达式；完整 HTTP 方法与路径、业务角色/系统、业务表名和常见业务产品名（如 eSIM）保留。业务语言门禁不替代人工对业务语义的复核。
- `SequenceRenderer` 现在用 host 提供的 `BusinessLabel` 渲染生命线名称、消息、控制框及分支标签；host 标注允许分支退出 ID 作为目标，并拒绝含代码级表述的 `BusinessLabel`。host 仍要求标签有目标所属证据。
- `native_sequence_report(..., unified_style=True)` 仍检查 `native.sequence_style`：消息文字必须 14px regular 深色、居中压在自身连线上（`caption_position_type=0`、`caption_position=0.5`），不能浮在线上方；只允许消息文字压自身连线，其它交叉仍阻断。流程顺序改为箭头修复 → 激活条归一化 → 样式统一 → 扩框（含嵌套）→ 完整原生报告（含 `native.sequence_style`、`native.business_language`、`native.frame_nesting`）→ 授权写入 → 回读验收。
- 同步 `SKILL.md`、默认提示词、`references/online-whiteboard.md`、`references/diagram-conventions.md`、`references/verification.md`、`references/source-analysis.md`，并用同步脚本更新 biz-flow/python-api 的派生公共规范。Skill 版本升级 **5.8.0**，领域 schema 保持 6。
- 回归：新增 `src/test/sequence_diagram_generator/test_sequence_layout_rules.py` 覆盖真实嵌套夹具、原生/文档业务文案门禁、渲染器业务标签和样式/嵌套门禁。本次未重写用户线上画板。

## 2026-12-26 控制框局部范围与业务语义保留（工具 9.24.0 / Skill 6.2.0 / schema 10）

- 按[控制框范围与业务语义保留方案](sequence-diagram-generator-frame-scope-and-semantic-preservation-plan.md)实施。该方案中“由全部顶层生命线扩框、与原框取并集、只扩不缩、仅按 y 推断父子”的旧扩框描述和“可任意缩短或改写资源文案”的旧说法，由本次的局部范围与语义保持契约取代；下文旧日记保留历史记录含义。
- `widen-frames.mjs` 的三参数 CLI 为 `<source.mmd> <raw.json> <new-output.json>`；源控制树区分真实嵌套与 alt 兄弟分支，框内直属消息 endpoints 去重决定本地业务参与方，父框为自身范围与直接子框范围并集且每侧至少外扩 16px，允许收窄原宽，叶框每侧保留 24px 且首层左界非负；仍只更改框 x/width、单列宽度与标题行最小 56px，输出新文件并拒绝覆盖/重复扩框/空框/结构不一致。`frame_scope.py` 的 `native_frame_scope_problems` 从源控制树与原生 raw 独立复核，不信任 JS 审计摘要；最终原生报告输出 `native.frame_scope`。
- `resource_layout.py` 校验真实 caption 换行中资源名、描述、动作与完整 HTTP 契约，`native.resource_wrap` 缺结构化资源输入即失败；普通 caption_wrap、message_resource 与 message_sequence 不复用为资源折行证明。`core.sequence.wrap_label` 对 URL 只在完整 segment/query 参数边界折行，超宽不可折时留给宽度门禁阻断，不再任意拆词。
- `semantic_baseline.py` 从冻结模型的有序步骤 ID、控制/分支 ID、参与者首次访问顺序、资源记录和激活覆盖生成可持久化基线，比较候选 Mermaid 的缺失/新增/重排或改动；`document.semantic_baseline` 与 `native.semantic_baseline` 独立于当前 Mermaid–raw 自洽检查。参与者顺序不再按名称排序兜底，缺少位置依据时 `PARTICIPANT_ORDER_UNRESOLVED`。`collect` 保存 `semantic-baseline.json`，`accept` 把摘要绑定到版本锁；缺基线不继承通过。`DeliveryReport`、原生/发布回执与版本锁新增独立的语义、范围、资源、文字几何与转换器缺陷/平台归一化字段；旧缺项为 `not_recorded`，旧通过位不能覆盖缺失的新证据。
- `svg_geometry.control_text_geometry` 用真实 SVG 的文字行/基线识别逐字纵排，未绑定/不可验证不能算通过。既有保存的平台导出只读证据（`docs/sequence-diagram-generator-frame-scope-semantic-evidence/existing-saved-readback/`）确认控制框 `loop` 标题与条件逐字纵排；本地 whiteboard-cli 公开 CLI 的原始 PNG 标题为横向。三组同源最终 SVG 对照尚缺，根因与最终修复效果记为 unknown；未手改原生节点、外部工具二进制或旧线上画板。
- 本轮验证边界：保留 Node、mmdc、whiteboard-cli 的离线定向/接口回归，以及真实 Mermaid 渲染集成组；未获得新的真实飞书线上回读，不改历史画板，不声称 online_acceptance 或语义以外的可读性已修复。只读取归档证据并保留最小复现材料，不提交、不 push。
