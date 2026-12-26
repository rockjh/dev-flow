# sequence-diagram-generator 控制框范围与业务语义保留修复方案

- 文档状态：待评审 / 待实施。
- 当前 Skill：`sequence-diagram-generator` 6.1.0，Domain schema 9。
- 本文档记录根因、目标契约、最小实现路径、回归验收和后续回修步骤；不表示已修改运行时、Skill 载荷或任何线上画板。
- 规则保持语言无关、项目无关、业务无关。测试使用中性名称，不硬编码真实项目、文档、画板 token、固定参与者数量或固定折行字数。

## 1. 需求目标

修复共享时序图 Skill 的以下交付缺陷：

1. `alt` / `opt` / `loop` 只应覆盖该控制逻辑实际涉及的业务生命线，而不是机械覆盖全图所有生命线；嵌套时父框须完整包住直接子框并保留边距。
2. 资源型消息的具体资源名、可读描述、动作不能被转换器或排版步骤拆成无意义片段；完整 HTTP 方法与路径不能丢失、改写或截短。
3. 为通过排版、激活、几何或结构门禁而删除已证实的业务步骤、返回、分支、锁、外部调用、失败处理或调整其因果顺序，不能视为成功交付。
4. 结构门禁、原生 SVG 测量与真实飞书回读分别验收，任何已知排版缺陷或语义缺口均不能隐藏在“几何通过”“平台归一化”或笼统的 `accepted=true` 后面。

## 2. 现状与根因

### 2.1 控制框范围被错误扩大到全部生命线

`skills/sequence-diagram-generator/scripts/widen-frames.mjs` 的当前实现：

- `lifelineSpan()` 读取全部顶层 `life_line` 的左右边界，不区分框内消息与框外消息。
- `widenNativeFrames()` 对所有控制框使用同一个全局 `bounds`。
- 每个框又执行原范围与全局范围的并集，导致“只扩不缩”，无法保留原本正确的业务局部范围。
- 嵌套恢复仅依赖纵向包含关系；父子层级是几何推导结果，而不是参与方集合的推导结果。

这与 SKILL 中“每个控制框都从全部顶层生命线计算”的现行文字相互一致，但该现行契约本身不符合“只圈住该逻辑实际涉及的业务生命线”的目标。应同时改脚本和规范，不能只改提示词。

一个单框控制逻辑的例子：原始转换框只覆盖服务与外部依赖两条生命线；扩框后却覆盖不参与该分支的调用方。问题来自归一化，不是 Mermaid 消息放置错误。

### 2.2 静态折行检查不能发现资源标识被截断

现有能力及缺口：

- `core/sequence.py` 已有 `wrap_label()`、`_layout_atoms()`、`_split_long_token()` 和按 `_ / . / : / -` 等分隔符折行的实现，应继续复用，不另造一套分词器。
- `core.sequence.text_layout_errors()` 只检查行宽上限。
- `caption_layout.caption_wrap_problems()` 只检查孤字行与窄列塌缩。
- `native.message_sequence` 忽略 `<br/>` 与空白后比较文案，能发现文本丢失，但不能发现连续标识符被拆成 `...HistoryT` 与 `oC...` 这种“拼接后仍相等”的问题。
- `message_resource_consistency_problems()` 使用去空白后的包含关系，会把去空白后拼接完整的资源名误判为布局合格。

因此需要独立的“资源折行合法性”检查，不能放宽现有碎片化折行门禁，也不能把 `wrap_label()` 的输出当作真实原生转换结果的证明。

### 2.3 现有语义保留规范缺少可执行的发布前证据

`documents.py` 的 `SequenceRenderer` 由冻结的结构化业务树生成 Mermaid，能够保留消息、分支及顺序；`validation.py` 的 `document.actual_positions` 对生成流程已有位置覆盖检查。

但源生 Mermaid → whiteboard-cli → 归一化 → 扩框 → 发布之间，缺少一份绑定的语义基线。当前报告可以证明“当前 Mermaid 与当前原生结构一致”，却不能证明“交付稿相对已验收业务模型没有减少消息、分支或改变顺序”。应复用 `sequence_expectation()` 和既有 `document.actual_positions` 思路，补齐发布前基线比对，而不是重新设计业务分析器。

### 2.4 控制框标题竖排应作为独立转换器问题处理

已观察到线上 SVG 将 `alt` / `opt` / `loop` 标题和条件逐字纵排；原始未重画与上一轮画板也有相同现象。它不能简单归因于本次业务生命线重画。

现有扩框脚本只修改 `x` / `width` / `col_sizes[0]` 与 `row_sizes[0]`，不修改单元格 `x`、文字盒尺寸或富文本布局；平台清空 `combined_fragment.style` 导致 `native.sequence_style` 失败，又是另一个独立问题。不能用 `table.meta.style` 正常或几何碰撞数为零证明标题可读，也不能未经复现就猜测新的内部宽度常量。

## 3. 涉及改动的服务

| 服务 / 模块 | 改动点 | 复用能力 |
| --- | --- | --- |
| `sequence-diagram-generator` Skill 脚本 | `widen-frames.mjs` 改为“框内消息参与方 + 子框并集”的局部范围计算，并输出参与方审计信息 | 现有单列控制框结构、纵向嵌套恢复、`FRAME_NEST_INSET`、标题行最小高度、只写新输出文件的保护 |
| `toolkit.sequence_diagram_generator.delivery` | 增加控制框范围、语义基线与资源折行校验；为既有 Mermaid / 原生报告提供独立规则结果 | `sequence_expectation()`、`NativeSequenceAdapter`、`native_frame_geometry_problems()`、`ValidationReport` |
| `toolkit.core.sequence` 与 `caption_layout` | 补齐资源原子折行的判定与可定位诊断；不改动正常短文案的既有门禁 | `_IDENTIFIER`、`_IDENTIFIER_SEPARATORS`、`display_width()`、`_split_long_token()` |
| Skill 规范与提示词 | 统一局部控制框、语义保留、资源折行、外部转换器缺陷报告和停止条件 | 共享 `diagram-conventions.md` 同步机制、`SKILL.md`、`online-whiteboard.md`、`verification.md`、`agents/openai.yaml` |
| 发布 / 回修流程 | 发布前记录语义基线与几何报告；旧画板按独立重画任务回读、备份、覆盖和回滚 | `online-whiteboard.md` 的 fresh read-back、`geometry_evidence_problems()`、`delivery_report` 的本地/线上分离 |

不修改 `biz-flow`、`python-api`、E2E 的业务逻辑；它们仅通过既有共享规范同步机制获得相同的时序图约束。不引入新的服务、动态插件、在线规则发现或外部布局器。

## 4. 目标契约

### 4.1 控制框参与方范围

1. **直接参与方**：控制框纵向范围内所有消息的 sender 与 receiver。两条消息同一参与方只计一次；自调用只产生一个直接参与方。
2. **不含无关参与者**：仅被全局激活条、另一条框外消息、长连线跨越或声明在图中的参与者，不因这些事实被纳入控制框。
3. **不含控制标签中的名称**：不能用标签文本猜测参与方。业务角色和边界仍由结构化声明、Mermaid alias 与原生绑定确定。
4. **局部顺序**：只在该控制逻辑内部按首次访问顺序排列参与方。不得为规避碰撞而违反全图既有的“入口最左、其余按首次访问”规则。
5. **横向范围**：由直接参与方生命线的实际左右边界确定。最小安全范围应覆盖每条参与方生命线中心及其关联激活条；标签/激活条是否需整体容纳，须由同一版本的真实 raw/SVG 最小夹具证明，不能直接沿用“全部标签盒必须进框”的未经验证假设。
6. **嵌套父框**：父框覆盖自身各分支的直接参与方、所有直接子框及其分支参与方的并集，并向每侧至少外扩 `FRAME_NEST_INSET`。不同分支可以引入不同参与方；它们都属于该父控制逻辑，不等于“全图所有参与方”。只与一个兄弟分支有关的参与方不得被并入另一个独立兄弟控制框。
7. **空框**：没有直接消息也没有直接子框的 `opt` / `loop` 应视为缺少可证实业务范围，停止该交付并回到结构化业务树补齐或明确删除该空控制块；不得用全图范围掩盖。没有业务消息的 `alt` 分支按源语义保留，不能把该分支删除或伪造一条占位消息；父 `alt` 仍按其余真实分支的参与方计算。
8. **原始范围**：不能继续使用 `min(原左界, 全局左界)` 与 `max(原右界, 全局右界)`。以计算出的业务范围为准；如果原始转换覆盖更多无关生命线，应允许收窄。只允许为激活条、文字几何或嵌套边距保留必要扩展，不允许“原始范围多宽就永远多宽”。
9. **不可推导即停止**：纵向范围部分相交、同高重叠无法确定父子关系、消息无法绑定参与方、框内没有可证实消息或子框、控制框结构与 Mermaid 不一致时，输出错误且不写候选 JSON。

建议在 `widenNativeFrames()` 内按以下流程计算，而不是新增另一套布局器：

```text
版本化原生结构解析
  → 按框 y / row_sizes 计算直接消息参与方
  → 按严格纵向包含恢复直接父子框
  → 自内向外合并“自身参与方 + 直接子框范围”
  → 每侧保留已验证的安全边距；父框再保留嵌套边距
  → 写入 frame.x / width / col_sizes，保留其他业务节点不变
  → 输出 frame_participant_ids / direct_message_ids / child_ids / range_source 供验收复核
```

其中 `range_source` 只表达计算来源（如 `messages`、`children`、`messages+children`），不作为另一份业务事实源。输出摘要仍可保留全局 `lifeline_left/right` 作为诊断，但不得用它决定框宽。

### 4.2 资源标识与文案折行

1. **资源型消息的结构化资源记录是验收输入**：`resource_id`、`description`、`action` 继续按消息顺序绑定。校验不能只去掉全部空白后判断包含关系。
2. **资源名折行规则**：资源标识必须整体出现在同一行；当且仅当单条资源标识本身超过行宽预算时，才允许在其已有分隔符 `_`、`.`、`/`、`:`、`-` 之后折行，分隔符保留在前一行末尾。不得在中间任意拆词、插入连字符或省略字符；不能把描述或动作拼接进资源标识内部。URL 还须遵守第 4 点的 segment 完整性，不能因允许 `/` 断点而把 segment 截成两段。
3. **描述与动作**：保持在同一消息中，优先与资源名处于相邻语义行；括号说明、业务动作与资源标识不能被重排成“先描述半句、资源名插在中间、再接动作”的形式。
4. **完整 HTTP 契约**：方法、完整路径、必要的业务参数含义和资源描述都要保留；不拆 URL 的单个 segment、主机名、占位符或 query 键值，不因长度改写成 `...` 或删除路径。因此 URL 只能在完整 segment 边界（`/` 后）或完整 query 参数边界折行；如果连最短可行布局也无法容纳一个完整 segment，必须停止当前布局交付，不能退化为 segment 内断词。
5. **不以字数门槛替代语义校验**：不同平台实际行宽不同，不能设定“超过 N 字就任意截断”的通用规则。N 只可作为静态预算与真实 SVG 测量的输入。
6. **门禁输出**：报告具体消息 id、资源字段、断点两侧文本和失败原因，例如 `RESOURCE_ID_SPLIT`、`RESOURCE_DESCRIPTION_SPLIT`、`RESOURCE_ACTION_LOST`、`HTTP_CONTRACT_SPLIT`。对合法多行资源名，证明各行按顺序拼接后与原 `resource_id` 完全一致，且断点只在分隔符之后。

实现时新增小函数，建议放在 `caption_layout.py`，由 delivery 调用；不在原生节点上反向“猜资源”。由调用方传入与原生消息对齐的 `message_resources`，检查该消息 caption 的真实换行文本。完整 HTTP 方法/路径也必须能从已验收 Mermaid 中提取并校验，不能只依赖结构声明中已有的 endpoint。若 URL 本身就是 `resource_id`，通用分隔符规则和 URL segment 规则取更严格者。

### 4.3 业务语义基线与保留

以**冻结业务模型 / 已验收 Mermaid 中的有序语义**为基线，不以旧线上画板为事实源：

```text
有序消息身份、sender/receiver、请求或返回类型
  + 控制块类型、嵌套与分支标签
  + 参与者声明、资源型消息绑定
  + 消息与控制的先后顺序
  + 激活覆盖语义
  = 本次发布语义基线 digest
```

- Mermaid 允许 `<br/>`、字号、颜色、合法激活写法与必要的间距调整；`native_sequence_report()` 继续负责转换后的实际结构比对。
- 任何减少消息、删除返回、删除或合并控制分支、把条件步骤改为无条件步骤、把异步步骤改为同步顺序、调换有证据的因果顺序，均须使发布门禁失败。
- 仅内部代码构件的消失不等于业务步骤可删除。若需要省略确有证据的业务交互，必须回源分析形成新的明确范围与未决记录，并由用户确认；不能将其作为“排版简化”。
- 如果用户明确要求删减业务，则它是独立需求变更，须记录被删语义、原因与确认，而不是沿用旧基线声称保持完整。
- `native.participants`、`native.message_sequence`、`native.control_frames` 是与当前 Mermaid 的一致性检查，不是完整性证明。新增独立的 `native.semantic_baseline` / `document.semantic_baseline`，避免混用。
- 旧任务不自动获得新的基线。对没有基线 digest 的历史发布，只能按 legacy 报告其结构状态，不能伪造 `semantic_preserved=true`；新发布路径必须提供基线，否则停止。

基线按 `FlowStep.step_id`、控制块 / 分支 ID 及其证据归属表达，不能用“第 N 条消息”作为身份。`SequenceRenderer` 当前 `_ordered_participants()` 对未被消息引用的名称进行字母排序兜底，实施时须改为由冻结模型中的参与者首次访问信息完整生成；新增参与者也必须显式给出位置依据，不能把排序兜底当作合法的业务顺序。该函数由 `documents.py` 与 `feishu.py` 共用，修改应同时保持两条现有渲染路径的参与者顺序契约，不另建排序逻辑。

对于获准改变生命线的布局调整，消息身份仍按原 step ID 与语义端点角色比较。合并两个内部服务边界时，可以证明同一业务交互被保留；不能把 sender/receiver 的显示标签集合相等误判为语义保持。

## 5. 外部转换器与平台缺陷的处理边界

### 5.1 控制框标题竖排

建立一个最小 raw → SVG 复现包，固定 `whiteboard-cli 0.2.13` 的实际版本、原始 raw、归一化 raw、扩框 raw、最终 SVG 和单元格/文本盒测量，分别保留以下三组对照：

1. 原始转换输出；
2. 仅调整控制框横向范围及标题行高度后的输出；
3. 执行现有箭头/激活/样式归一化，再调整控制框范围与标题行高度后的完整链路输出。

目标是证明究竟是原始转换、归一化还是平台导出产生竖排。确认前禁止手工填写控制框 cell `x` / `width` 或文本宽度，禁止通过把 `alt` 改名、缩短条件文字或放到另一消息中规避。

若确认是 whiteboard-cli 或飞书导出的内部布局缺陷：

- 在对应外部工具的 issue / 升级路径中提交最小复现；
- 报告 `online_text_geometry=failed` 或 `not_run`，保持交付未完成，不把“无文字相交”表述为“文字可读”；
- 只有存在经最小复现证明的、源码生成链内的确定性修复时才实现；不修改外部工具二进制、不手工编辑线上节点、不把 SVG 覆盖写回。

### 5.2 平台归一化

平台清空 `combined_fragment.style` 但 `table.meta.style` 保持 black/narrow/solid 的现状，只能作为单独、可复核的服务端归一化事实报告。不能将其与局部控制框范围、资源折行、标题可读性或业务完整性合并为一个“全部通过”。

## 6. 验收要点

| 场景 | 预期结果 |
| --- | --- |
| 三条生命线，`opt` 中只有两条生命线收发消息 | 该框只覆盖两条相关业务生命线；调用方不被圈入 |
| 自调用是唯一框内消息 | 仅覆盖该参与方，不能因全图激活或其他连线扩展到其他生命线 |
| `alt` 的 `else` 分支引入另一参与方 | 该参与方属于父控制逻辑，应纳入父框；不自动纳入另一个独立兄弟控制框 |
| 嵌套 `alt` 内有局部 `opt` | 内框只覆盖自身参与方；父框包住直接子框且至少多 16px，不扩大到其他无关生命线 |
| 两个框纵向相交但不是严格包含 | 拒绝输出；不得借用全局范围伪造合法嵌套 |
| 纵向严格包含但来自 `alt` / `else` 兄弟分支而非嵌套块 | 不得仅按纵向包含推断父子关系；须以 Mermaid 控制树/分支行信息区分并正确恢复范围 |
| 空 `opt` 或没有可绑定消息的框 | 阻断交付并报告业务范围无法确定 |
| 原始框很宽但框内业务仅两条生命线 | 允许按业务范围收窄，不保留无关原始宽度 |
| 长表名/主题名/URL 短于行宽预算 | 保持完整，不拆分 |
| 单个资源标识超过行宽预算 | 只在 `_ . / : -` 等已存在分隔符后折行；顺序拼接完整，描述与动作不丢失 |
| 资源名跨行后去空白可拼接，但断点在单词中间 | `native.resource_wrap` 失败，并指出断点 |
| 长 HTTP 路径、查询参数或 `{placeholder}` | 方法、完整路径与占位符保留；没有中间截断或替换 |
| 正常短中文文案 | 现有 `native.caption_wrap` 行为不回归，不产生误报 |
| 从基线删除一个调用、返回、锁操作或失败分支 | `semantic_baseline` 失败，即使当前 Mermaid 与 raw 自洽且 SVG 无碰撞 |
| 调换有证据的数据库写入与外部通知顺序 | `semantic_baseline` 失败，不能称布局调整 |
| 只修改 `<br/>`、合法间距、颜色、箭头端点归一化 | 语义基线 digest 保持不变 |
| 历史报告没有语义基线 | 明确标为未提供/不可证明，不能自动继承完整通过 |
| 线上 SVG 标题一字一行 | 报告独立的可读性失败；不允许用 0 collisions 抵消 |
| 平台只清空顶层 style、其余证据均通过 | 单独记录服务端归一化，不覆盖其他缺陷 |

## 7. 实施顺序与测试

### P0：先用回归夹具锁定规则

新增中性 fixture，包含局部 `opt`、嵌套 `alt`、自调用、空分支、长资源标识与完整 HTTP 路径。先增加以下失败用例，再修改实现：

- `test_sequence_layout_rules.py`：控制框参与方、局部收窄、父子边距、空框、纵向歧义、节点不变量。
- `test_caption_wrap_gate.py` 或新的资源折行测试文件：合法分隔符折行、词中间折断、资源描述/动作丢失、完整 HTTP 契约。
- `test_arrow_attachment_gate.py`：重新运行，证明局部框范围修复没有破坏箭头与激活门禁。
- `test_skill_contract.py`：规范、同步副本与发布契约包含局部控制框、语义保留、资源折行与外部失败停止规则。

### P1：实现局部控制框范围

1. 在 `widen-frames.mjs` 内按 §4.1 实现；保持输入必须是原始或尚未扩框的转换结果，禁止覆盖输入、重复扩框或把新输出当业务证据。CLI 输入扩展为 `<原始 Mermaid> <原始或归一化 raw.json> <新输出.json>`，使用源控制树区分真实嵌套与 `alt` / `else` 兄弟分支；没有源 Mermaid 的调用明确拒绝，不能回退到“只看 y 范围猜嵌套”。
2. 在 delivery 增加 `native.frame_scope`：独立复核局部范围与父子关系，不只相信脚本输出的 `participant_ids`。
3. 保留 `native.frame_nesting`；不要把它改成全局框宽检查。
4. 每框保存实际参与方和计算来源，便于诊断。若真实 raw 无法提供可靠参与方绑定，停止，而不是用标签文本猜测。
5. 将标题行高度问题与业务范围解耦；不能用增高行高解决框范围错误。

### P1：实现资源折行与语义基线门禁

1. 复用 `core.sequence` 的分隔符和原子定义，新增资源折行检查；不开发自然语言“语义打分器”。
2. 由 `native_sequence_report()` 在 `unified_style=True` 和提供 `message_resources` 时执行 `native.resource_wrap`；不提供的调用属于缺少结构化验收输入，按当前最终契约处理。
3. 生成/冻结有序语义基线，让发布前候选、归一化候选与线上回读都能与其比较。输出明确的减少/重排/删除清单。
4. 让 `native.message_resource` 继续验证资源内容存在；`native.resource_wrap` 验证资源在视觉行中的合法分布；`native.message_sequence` 验证转换一致。三者不可相互替代。
5. 发布记录分别保存 `semantic_baseline_digest`、`semantic_preserved`、`frame_scope`、`resource_wrap`、`online_structure`、`online_geometry`、`converter_defects`。缺少任一必要项时不能以单值 `accepted` 完成。

这些字段需要进入当前 `models.py` 的交付模型 / 发布回执或与之绑定的版本化工件，不能只写在一份可绕过的旁路 JSON 里。实施时选择最小 schema 扩展：在 `DeliveryReport` 中增加语义保留和各专项结果，在 `PublicationManifest` 或 `NativeGeometryReport` 中增加基线 digest 与测量依据；旧回执缺少这些字段一律 `not_recorded`，不能进入新的 `original_goal_complete=true`。

`delivery_report()` 与 `geometry_evidence_problems()` 也要同步实施，不能只新增不被总报告读取的检查函数：

- `online_ok`、原目标完成及独立交付完成都必须要求语义基线通过；缺基线不能沿用当前只凭 `online_structure + online_geometry` 完成的计算。
- `NativeGeometryReport` 除交叉、重叠、裁切、小字外，增加“控制框标题/条件逐字纵排”和“控制框业务范围不符”的独立状态 / 明细；它们任一失败均使 `online_geometry` 失败。
- 实际 SVG 测量须识别同一 `combined_fragment` 标题与条件的文字盒布局。只测文字是否互相碰撞无法发现逐字纵排，不能把当前 `collisions=0` 继续当作完整可读性结论。
- 平台归一化事实与专项缺陷在 `blockers` / 明细中分别记录，不用 `accepted-server-normalized` 掩盖其他门禁失败。

### P2：同步规范、安装载荷与最小转换器复现

1. 更新 `SKILL.md`、`references/diagram-conventions.md`、`online-whiteboard.md`、`verification.md`、`source-analysis.md`、`host-handoff.md`、`agents/openai.yaml`，去除“所有控制框必须覆盖全部生命线”和“可以任意 shorten/reword 文案”的歧义。
2. 用 `scripts/sync_sequence_conventions.py` 更新其他 Skill 的共享副本；不手工修改副本。用 `scripts/release.py` 重建 npm 载荷，不直接编辑生成物。
3. 将 `scripts/widen-frames.mjs` 的 CLI 说明从“只放宽分组框”改为“按业务参与范围调整控制框”，避免名称掩盖新语义。
4. 按 §5 采集最小复现，独立处理控制框标题竖排与平台归一化。未解决的外部缺陷必须进入发布报告。
5. 评估规则变化对 Skill 版本的影响；若需要新运行输入（语义基线、结构化控制范围）才能验收，应升级相应 Skill/Domain schema，而不是让旧 schema 的缺失字段默认通过。历史运行不静默重写。

### P3：独立授权后的画板回修

1. 先对每张目标画板 fresh 导出 raw/svg/preview 与当前线上状态，保存 before 备份。
2. 先用修复后的只读审计扫描全部授权范围内的旧画板，按“业务范围错误 / 资源折行错误 / 语义缺失或重排 / 标题纵排 / 其他排版问题”分别列出受影响项；不能用示例缺陷数量代替全量审计。
3. 以已确认的业务基线重画；不得仅把原全宽框手工改窄后发布，也不得用旧画板缺失的步骤当作业务基线。
4. 用新管线生成 raw，执行结构、局部控制框、资源折行、语义基线和本地 SVG 检查。
5. 经用户明确覆盖授权后，仍由 Mermaid 经 whiteboard-cli 生成并 raw 写入；禁止手工节点 JSON 或直接 SVG 写回。
6. fresh 回读 raw/svg/preview，逐项核对本地与线上差异。失败恢复原稿并再回读比对，不留下未验证的中间稿。
7. 将每张画板的 `before`、`after`、`native.frame_scope`、`native.resource_wrap`、`semantic_baseline`、线上几何与未完成项写入独立台账；旧 accepted 记录不被覆盖为已通过。

## 8. 验证命令与完成条件

实现阶段按根 `AGENTS.md` 运行相关定向测试，然后执行：

```text
python -m pytest -q
python -m pytest -q src/test -m "not mermaid and not integration"
python -m compileall -q src/toolkit src/test
python scripts/sync_sequence_conventions.py --check
python scripts/check_skill_update.py
git diff --check
```

已安装 Node、mmdc、Chrome 时，另行运行真实渲染组：

```text
python -m pytest -q src/test -m "mermaid and integration"
```

发布前还须执行 `python scripts/release.py`，确认 wheel、npm 载荷、每个 Skill 的唯一目录与安装后 `devflow doctor`。不能用缺失渲染器、跳过测试或旧成功日志替代这些结果。

本方案自身只新增文档，未修改代码、Skill、业务源或线上内容，因此上述实现验证尚未执行，也不声称 Skill 已修复。

## 9. 非目标与风险

- 不引入支持任意 DSL、自动语义理解、另一套图形类型、第二套布局器或手工原生节点修补。
- 不追求消灭所有“文字与框边线相交”的机械告警；但真实可读性失败不得因此被豁免。
- 不保证所有旧图在不增宽画布、不改变参与方布局的情况下都能容纳完整资源信息。空间不足时应回到同类型源图调整、经明确授权拆图，或保留未完成状态；不能删减事实换通过。
- 不自动修复线上旧画板，不批量改变历史验收，不提交、不 push。
- 仓库当前存在其他未提交修改，实施时必须只触碰本方案列出的文件，不回退、不覆盖他人工作。

## 三方组件改动清单

暂无已确认的三方组件改动。

实施阶段若最小复现证明需要升级 `whiteboard-cli`、浏览器渲染依赖或飞书导出适配版本，应另行列出具体组件、目标版本、最小复现和兼容性验证后，再申请实施；当前不预设升级。
