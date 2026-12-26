# 控制框标题/条件竖排：独立几何检查与最小本地复现事实

日期：2026-12-26（Asia/Shanghai）。范围：方案 §2.4、§5、§6/§7 的 P2 子任务；不改线上画板，不联网，不改转换器二进制，不改其它代理文件。

## 1. 可复用检查（已落盘）

- 模块：[`src/toolkit/sequence_diagram_generator/svg_geometry.py`](../../../src/toolkit/sequence_diagram_generator/svg_geometry.py)
- 回归：[`src/test/sequence_diagram_generator/test_control_text_geometry.py`](../../../src/test/sequence_diagram_generator/test_control_text_geometry.py)
- 运行：`python -X utf8 -m pytest -q src/test/sequence_diagram_generator/test_control_text_geometry.py` → **33 passed in 0.54s**。

该模块只用标准库 `ElementTree`，以实际 SVG `<text>` 的**视觉行**核对同一 raw 的 `combined_fragment` 表格行：

- 标题行只认首行 `alt`/`opt`/`loop`（允许常见包装括号，真实 raw 是 `'loop'`）；其余非空 `col_index=1` 行只认条件/分支行。
- 每个表格单元格各有一个 `<text>` 是 0.2.13 的真实导出形状；同一 `<text>` 内处于同一基线的多个富文本 run 合并成一个视觉行；不同 `<text>` 不跨组件合并。
- “逐字纵排”的判据：**一个 `<text>` 中至少 3 行，每行去除空白后只有 1 个字符，且行基线严格逐行下移**。两个单字短行（例如 `是` / `否`）不算；整句在一条基线上、或中文按语义分为 3 行（如 `[条件满足且` / `请求参数完整` / `时才继续]`）均不报。
- 只从同 `id` 的控制框 SVG `<g>` 取文本，并跳过属于其它 raw 控制框 id 的嵌套 `<g>`，避免父框误用子框文字。
- 每行明细含：`frame_id`、`frame_kind`、`role`（`title`/`condition`）、`row_index`、`raw_text`、`svg_text`、`line_count`、`single_glyph_lines`、`lines`（每行 `text`、`x`、`baseline_y`、`font_size`、`character_count`、`single_glyph`）、`layout_bbox`、`vertical_character_stacking`、`status`、`problems`。
- `layout_bbox` 是由实际 SVG 行基线、x 和字号估算的定位盒，明确标记 `basis: estimated-from-actual-svg-lines`，**不是浏览器实测像素框，也不参与纵排判定**。真正判据是实际 SVG 行结构及基线；不是 raw 的 `font_size`、列宽或碰撞数。
- fail closed：SVG 为空/坏 XML/根不是 `svg`、缺 `raw_nodes`、raw 不是节点列表、`table.cells` 缺首行标题或标题为空、同 id SVG 组缺失/不唯一、raw 文案与 SVG 可见文本不匹配、SVG 文本无基线或不可解析坐标、`<foreignObject>` 内文字（当前不实现其行几何）、框内存在未绑定到任何 raw 标题/条件行的额外文本，都返回 `status='unverified'` 和明细；该框不留下部分看似通过的行报告。显式 SVG `writing-mode` 竖向声明判 `failed`，问题文本含 `writing-mode`。坏输入绝不返回通过。
- `status='not_applicable'` 只用于 raw 确实没有 `alt`/`opt`/`loop` 目标且无结构错误；它不是对任意未识别控制框的通过。`passed`/`failed`/`unverified`/`not_applicable` 返回值。调用方在要求控制框文字证据的场景应只把 `passed` 记为通过，其余均不能记通过。

### API 签名

```python
from toolkit.sequence_diagram_generator.svg_geometry import (
    control_text_geometry,            # (svg_text, raw_nodes=None) -> ControlTextGeometryReport
    control_text_geometry_problems,   # (svg_text, raw_nodes=None) -> list[str]；通过时 []
    platform_style_normalization_facts,   # (raw_nodes) -> list[str]
    platform_style_normalization_details, # (raw_nodes) -> dict
)

report.status                 # passed | failed | unverified | not_applicable
report.measurement_basis      # actual-svg-text-tspans-line-baselines
report.targets, report.rows, report.problems
report.as_dict()              # 可序列化进几何/线上报告的明细
```

`raw_nodes` 既可传 `raw["nodes"]` 列表，也可传整个含 `nodes` 的 raw 字典。函数**不自行证明** SVG 和 raw 来自同一回读/同一版本；调用方须先用自己的摘要/版本绑定它们（例如 `geometry_evidence_problems` 已有的 preview/placement digest），再传入同一来源的 SVG 文本和 raw。`control_text_geometry_problems` 可直接接受字面调用，但报告应保存以上结构化明细。

### 平台归一化事实（独立，不覆盖几何）

`platform_style_normalization_facts(raw)` 只统计：`combined_fragment.style` 缺失或为空，而 `table.meta.style` 仍非空。返回中文事实及 `table.meta.style` 的 `border_color`/`border_width`/`border_style` 保留值；同时返回 `not_observed`/`invalid` 状态。它不判断是谁清空的、不修改 normalizer，也不并入 `report.problems`：测试中同一 raw 的**可读横排**几何为 `passed`，仍会得到样式清空事实；**逐字纵排**几何为 `failed`，事实仍单独存在，不抵消失败。`paste` 语义之外的其它 raw 样式问题仍由原门禁负责，本函数不遮蔽。

## 2. 归档的真实平台回读证据（非本次新线上动作）

将已有 `.dsh-tmp/republish-style-9-20261221/evidence/final-svg/07-批量.restored.svg` 与 `final-raw-readback/07-批量.raw.json` **只读复制**为中性名，保留在 [`existing-saved-readback/`](existing-saved-readback/)；SHA-256：

- SVG `c5a58bbe118a76156ef405ec6bf30be2b460e3031eb296341c39c94b9ecc6a9c`
- raw `350ce9df00f664360848946f36758b3fd1ca96968ebaa8f843fbba5c4736afb3`

来源为 2026-12-21 既有保存的飞书服务端导出，不是本任务新回读；没有在线调用。

用新模块读取该 SVG 与 raw，结果保存于 [`existing-saved-readback/geometry-report.json`](existing-saved-readback/geometry-report.json)：

- `status = failed`，`targets = 1`，2 条问题；`f7:6` 为 `loop`。
- 标题 `loop`：**4 行，4/4 单字符行**，每行分别是 `l`、`o`、`o`、`p`，基线 `[24.471, 44.743, 65.015, 85.287]`，估算布局盒 `x=3.49,y=11.871,width=10.705,height=76.916`。
- 条件行 `row_index=2` 文案 `[每个批次]`：**6 行，6/6 单字符行**，分别是 `[`、`每`、`个`、`批`、`次`、`]`，基线 `[24.471, 44.743, 65.015, 85.287, 105.559, 125.831]`，估算布局盒 `x=8,y=11.871,width=14,height=117.46`。
- 同一 raw 的独立样式事实：`f7:6.style == {}`，`table.meta.style` 仍为 `border_color=#000000`、`border_width=narrow`、`border_style=solid`（另有 `fill_color=#f5f5f5`）。raw 顶层 `width=0`，`meta.col_sizes=[1111]`，`meta.row_sizes[0]=56`。几何失败和平台归一化事实分别输出，均未把 `collisions=0` 或样式事实当成可读性通过。

此单一样本可确认“**这份既有平台导出 SVG 的确将标题/条件拆成一字一行**”；没有重新执行写入、没有多张线上样本、没有对照平台写入前后同一节点，**不能独立证明根因归属或影响范围**。

## 3. 本地最小 raw→PNG 复现（中性，不联网）

目录：[`local-minimal/`](local-minimal/)。工具为已安装的全局 `whiteboard-cli 0.2.13`、Node `v24.22.3`、`mmdc 12.0.0`、Python `3.13.14`。全局 `@larksuite/whiteboard-cli` 的 `dist/chunk.B5pg3CB8.js` SHA-256 是既有已修补 line-arrow 状态 `1C851A31EF500B82C252FD653F7643AB44A5A11C8481DC1F0D01DA7C02EAADC4`；本任务未改它，也未升级/安装依赖。它并非 npm 原始字节，不能把本地结果无条件外推到未打补丁的 0.2.13 安装。

最小输入 [`local-frame.mmd`](local-minimal/local-frame.mmd)：三位中性参与者，含 `opt`、`alt`（else）、`loop`，各有一个中文短条件。实际产出与对照：

| 组 | 本地 raw | 状态 |
| --- | --- | --- |
| (a) 原始转换 | [`local-frame.raw.json`](local-minimal/local-frame.raw.json)，真实的 `whiteboard-cli -i local-frame.mmd -t openapi` 导出 | 得到原始中间件与公开 CLI 实际 PNG [`local-frame.original.png`](local-minimal/local-frame.original.png)（1216×2352，scale 2）；没有公开语义 SVG |
| (b) 仅扩框/标题行高 | [`local-widened.raw.json`](local-minimal/local-widened.raw.json)，最小复现时用当时的 `skills/sequence-diagram-generator/scripts/widen-frames.mjs` 从 (a) 生成 | raw 快照三框 `x=0`、`col_sizes=[584]`、标题行 36→56；**该变体的 PNG/语义 SVG `not_run`** |
| (c) 现有归一化后再扩框 | [`local-normalized.raw.json`](local-minimal/local-normalized.raw.json) → [`local-normalized-widened.raw.json`](local-minimal/local-normalized-widened.raw.json) | 归一化调用 `normalize_sequence_arrow_styles → normalize_activation_edges → normalize_sequence_styles`；widened raw 三框 `x=0, width=584, row_sizes[0]=56`、`style.border_color=#000000`；**该变体的 PNG/语义 SVG `not_run`** |

raw 对照的机器可读字段汇总在 [`local-minimal/chain-matrix.json`](local-minimal/chain-matrix.json)，文件摘要与版本在 [`manifest.json`](local-minimal/manifest.json)。原始与扩框/归一化 raw 三组均保留，没有手写修改 raw 几何字段。

### 为什么 (b)/(c) 的最终图未取得

- `whiteboard-cli --help` 显示公开 `--to` 只有 `image`、`openapi`，没有 `--to svg`；`--from` 是 `dsl/mermaid/svg`。公开 CLI 对 raw 包装对象当 DSL 校验，`-i local-widened.raw.json -o …png` 和 `-i local-normalized.raw.json -o …png` 均返回 `code=4`、DSL validation failed（见 `local-widened.stdout.txt`、`local-normalized.stdout.txt`）；这不是转换成功。
- 本任务未对安装包做内存探针、未改二进制，**没有任何本地新生成的语义 SVG**。`mmdc 12.0.0` 未用于生成控制框 SVG；不把 Mermaid SVG 当 whiteboard-cli 或飞书输出。
- 采集本证据时 `widen-frames.mjs` 还是旧的全部生命线并集策略。主代理随后实施的局部控制框版本和独立 `native.frame_scope` 另有现行代码与回归证明；本目录保存的 widened raw 是当时用于控制框文字几何的原始范围/行高对照快照，**不用于证明局部业务范围正确**，也不由该旧快照推导现行脚本输出。

### (a) 本地 PNG 的实际像素测量

脚本 [`measure_local_png.py`](local-minimal/measure_local_png.py) 在本地 PNG 中用阈值 `max(R,G,B)<128` 找暗像素行，只在每个框的标题行内部扫描（每侧留 6 个源单位避开框线），输出 [`local-frame.original.measurement.json`](local-minimal/local-frame.original.measurement.json)。scale=2，全部坐标为真实 PNG 物理像素：

| 框标题 | raw 标题盒（x,width,row_height） | PNG 标题墨迹带 | 带数 |
| --- | --- | --- | --- |
| `opt` / `f001:1` | 230, 320, 36 | y 401–427，x 578–621 | 1 |
| `alt` / `f001:2` | 10, 320, 36 | y 959–981，x 144–175 | 1 |
| `loop` / `f001:3` | 10, 320, 36 | y 1670–1699，x 132–188 | 1 |

即 **这份公开 CLI 生成的 (a) PNG 中三个英文标题各只有一个较宽的横向墨迹带，不是每个字母一条竖带**。这是对 PNG 像素的实测，不是 SVG 文本行证据。`local-frame.original.condition-measurement.json` 是条件行顶部区域的探索性扫描，可能混入框线/其它墨迹，未用来做验收结论。裁出的本地预览 [`local-frame.original.frames-preview.png`](local-minimal/local-frame.original.frames-preview.png) 仅帮助查看，不是测量依据。

## 4. 可以说什么、尚不能说什么

**已确认（known）**：

1. 2026-12-21 保存的真实平台导出 SVG 中，存在 `loop` 标题和条件逐字纵排；新模块可从该 SVG 的实际 `<text>/<tspan>` 行与同一 raw 精确复出失败明细。现有 raw 的 `style={}` 与 `table.meta.style` 保留是同一既有回读中可独立复核的事实。
2. 当前 `whiteboard-cli 0.2.13` 公开 CLI 能在本地从同一个最小 Mermaid 生成 `openapi` raw 与 PNG；**该公开 CLI 的原始 (a) PNG 标题是横向单行墨迹带**。因此“所有 whiteboard-cli 输出、包括公开 PNG，都必然竖排”不成立。
3. 增大 raw 的 `col_sizes`/`row_sizes[0]` 到 584/56 后，能否在最终 SVG 中恢复横排，本任务未取得图，不能宣称已修复或未修复。

**未知（unknown，缺证）**：

- 从本地 (a)/(b)/(c) 到最终**语义 SVG** 的三组对照未取得；仅有一个既有平台导出样本。无法凭本证据区分“平台服务端导出器在既有 raw/row=56 几何下排成竖排”“本地语义 SVG 导出路径本身会产生竖排”“更早 raw 与 SVG 不是一次对应回读”等解释。`(a)` 的本地 PNG 横排是事实，但 PNG 与平台 SVG 不是同一种渲染路径，不能单独证明根因。因此不写固定内部宽度常量、不改手写节点、不声称外部工具修复。
- 未做 fresh 线上回读、未写任何在线画板、未收集多张/嵌套/更多字体或语言的线上样本；没有跨平台结论。

## 5. 主代理接线建议

在已完成同版本 raw/SVG 绑定的几何证据路径里：

1. 取得实际读回的 `svg_text` 与同一回读的 `raw`（或其 `nodes`）；先保留它们各自的摘要/版本绑定。
2. 调 `control_text_geometry(svg_text, raw)`；把 `report.as_dict()` 存入几何专项明细，并把 `report.problems` 并入独立的 `native.control_text_geometry` / `ControlTextGeometry` 问题。`failed` 是确定可读性失败；`unverified`/`not_applicable` 在需要控制框证据的交付中按未通过/未证实处理，不能算 `passed`。缺失 SVG/raw 绑定也应被报告为未验证。
3. 把 `platform_style_normalization_facts(raw)` 单独放入 `platform_normalizations` 类字段；不能覆盖或抵消 `control_text_geometry`、`frame_scope`、资源折行、语义基线等其它失败。`report.measurement_basis` 可列入几何报告依据；记得该检查只覆盖控制框文字，不取代现有碰撞、裁切、小字门禁。
4. 新增测试夹具均为**合成**（除归档真实回读专用用例外），不能把它们当线上验收。真正线上通过仍需 fresh 回读的实际 SVG 测量。

## 6. 本子任务未改内容

未修改 `delivery.py`/`models.py`/`feishu.py`/`workflow.py`/`verify-layout.mjs`/规范/已有测试/`widen-frames.mjs`；未 commit、未 push，未运行 release/同步/安装，未联网、未访问真实在线画板。仅新模块、新测试与本证据目录写入；临时复现中间产物在 `.dsh-tmp/frame-semantic/control-text-geometry/`。
