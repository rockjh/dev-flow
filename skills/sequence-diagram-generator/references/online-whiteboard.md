# Online Feishu sequence whiteboards: validate converter output, normalize activation edges, widen frames

This handoff applies when the user explicitly authorizes creating or updating a
Feishu online document with a sequence diagram produced by this Skill. The
devflow commands and the local helper do not authenticate, write or read online
content. Use the installed user-level `lark-doc` and `lark-whiteboard` Skills
for target resolution, preview, authorized writes and post-write reads. Follow
their ownership and overwrite gates; a Feishu URL alone is not write authority
and never becomes an input or publication target of the devflow CLI.

## Required source path

Do not hand the Mermaid straight to `lark-cli whiteboard +update --input_format
mermaid` when this layout applies. For sequence whiteboards derived from this
Skill, convert the Mermaid to native JSON with the installed `whiteboard-cli`
0.2.13, validate the raw structure, normalize activation edge padding and readable height,
validate the normalized native structure with the default edge-padding gate,
widen the frames, let the installed Feishu writer submit the resulting
source-derived JSON, then re-export and accept the actual target. The helpers
consume the converter's local `{"nodes":[...]}` result (the `data.result`
envelope is accepted too), not a remote export or a saved wide board.

Keep the run's process-only intermediates outside generated business assets
(for example in its state directory). The normalizer is a Python function, not
a script; import it from
`toolkit.sequence_diagram_generator.delivery.normalize_activation_edges` (the
distribution and CLI are named `devflow`; the import package is `toolkit`).
This is the shared, general post-conversion normalization for every consumer
of the diagram conventions:

```text
<installed whiteboard-cli> -i <diagram.mmd> --to openapi --format json -o <diagram.raw.json>
# 1. structural check of the unmodified conversion (padding gate deferred)
#    native_sequence_report(mermaid, raw["nodes"], require_edge_padding=False).passed
# 2. repair arrowheads in both directions on a separate copy
#    arrow_nodes, _ = normalize_sequence_arrow_styles(mermaid, raw["nodes"])
#    native_sequence_report(mermaid, arrow_nodes, require_edge_padding=False).passed
# 3. normalize in memory and write a separate file; never overwrite the raw export
#    normalized_nodes, summary = normalize_activation_edges(arrow_nodes)
#    (edge padding 20, minimum covering-bar height 40)
#    styled_nodes, style_summary = normalize_sequence_styles(normalized_nodes)
#    (reference visual: black narrow solid lines, pale-blue lifelines,
#     lavender activations, pale-yellow notes, 14px dark labels, 14px
#     centered-on-line captions; only style fields change)
#    json.dump({"nodes": styled_nodes}, <diagram.normalized.json>)
node <skill-root>/scripts/widen-frames.mjs <diagram.normalized.json> <diagram.widened.json>
# 4. native_sequence_report(mermaid, widened_nodes, unified_style=True).passed
#    (default require_edge_padding=True; every rule, including
#     native.sequence_style, native.business_language and native.frame_nesting, must pass)
```

Keep the raw conversion, the normalized JSON and the widened JSON. The
normalizer changes only the `y` and `height` of activation nodes in a returned
copy: the first block's top edge becomes `first message y - 20`, the last block's
bottom edge becomes `last message y + 20` (whiteboard-cli native units,
`ACTIVATION_EDGE_PADDING = 20`). A bar covering any message must have at least
40 native units (`ACTIVATION_MIN_HEIGHT = 40`); a short bar is expanded outward
without swallowing another message. Bars with no message coverage stay fixed.
It does not change messages, lifelines, labels, styles or frames, and it does not
mutate its input. Every declared participant, including actors,
operators, users and test scripts, must have its own activation block, and both
the sender and receiver of every message — requests, returns, self-calls,
notifications and asynchronous deliveries — must have their endpoints on their
own activation bars. Keep return spans active through the return message.

After conversion, before normalization, validate the raw geometry structure with
`native_sequence_report(mermaid, raw["nodes"], require_edge_padding=False)` and
require every structural rule to pass. Raw converter geometry follows the
drawing cursor (a self-call anchor is 50 units above the bar it opens;
`Note`/control-frame boundaries reset it), so raw padding is not assumed to be
20 and the padding rule is deferred until after normalization. Then require the
full `native_sequence_report(mermaid, normalized_nodes)` with its default
  `require_edge_padding=True` to pass: `native.participant_activation`,
`native.activation_spans`, `native.activation_endpoints`,
`native.cross_lane_activation`, `native.activation_edge_padding` and
`native.activation_min_height`, among others. The normalizer never
manufactures calls, returns or spans to satisfy
these checks. The validator rejects a horizontal message crossing an
intervening activation; split that activation into separate spans in the
Mermaid (keeping the same logical processing window, balanced pairs and return
coverage) and freshly convert and normalize instead.
This structural report is not the final style/geometry acceptance: style
unification and nested-frame widening happen next, then the full report with
`unified_style=True` must pass `native.sequence_style`,
`native.business_language` and `native.frame_nesting` as well.

Never overwrite the original converter result, hand-edit native nodes, feed a
normalized or widened JSON back into the converter, or feed a previously widened
file to the widening helper. For a retry, start from the same Mermaid and a
fresh conversion so that normalization or widening cannot compound. The only
authorized raw write consumes `<diagram.widened.json>` with `--input_format raw`
and records the actual post-write export, as required by the installed Feishu
Skill.

## Geometry contract

The native sequence geometry contract has two deterministic steps, applied in
this order to the validated normalized conversion.

1. **Activation edge normalization** (shared
   `normalize_activation_edges`): every activation block that covers the first
   message gets its top edge at `first message y - 20`; every block covering the
   last message gets its bottom edge at `last message y + 20`. Only the `y` and
   `height` of activation nodes needing an edge or readable-height adjustment
   change; every bar covering a message must be at least 40 native units high.
   A short covering bar is expanded outward, without covering another message;
   a bar with no message coverage stays unchanged. Do not assume a fixed padding
   or minimum height from the raw converter and do
   not try to obtain it through local Mermaid spacing or by manually rewriting
   the raw export.
2. **Frame widening** (`scripts/widen-frames.mjs`): every native
   `combined_fragment` whose first-row title is `alt`, `loop` or `opt` is
   widened to the lifeline span and gets a taller title row, instead of adding
   only a fixed 48 px. From all top-level `life_line` nodes in the same raw
   export (including `actor_lifeline`), let `minLifeX = min(x)` and
   `maxLifeRight = max(x + width)`; the innermost desired range is
   `[max(0, minLifeX - 24), maxLifeRight + 24]`, i.e. 24 px beyond each side of
   the lifelines. A pure `participant` diagram whose leftmost lifeline is at
   x=0 has its innermost left edge at 0; enclosing parent frames may extend to
   negative x because Feishu board nodes allow negative coordinates.
   Each frame takes the union of its original range and that desired range:
   `newX = min(oldX, minLifeX - 24)`, `newRight = max(oldX + effectiveWidth,
   maxLifeRight + 24)`, `newWidth = newRight - newX`; an originally wider frame
   never shrinks. The effective width is `table.meta.col_sizes[0]`
   (`node.width` may be 0 or equal to it).

   whiteboard-cli 0.2.13 exports nested Mermaid frames as separate top-level
   single-column tables with no `parent_id`. Infer nesting only from strict
   vertical containment of `y` through `y + sum(row_sizes)`: frames whose
   vertical ranges overlap must be strictly nested; identical or partially
   overlapping ranges are rejected rather than guessed. The innermost frame
   gets the lifeline range above; each enclosing frame extends at least
   `FRAME_NEST_INSET = 16` px beyond every direct child on both sides, computed
   from the inside out. Thus sibling frames may keep equal widths, but a parent
   and its child never share a left or right border and deeper nesting steps
   outward. The helper writes `node.x = newX`, `node.width = newWidth`,
   `table.meta.col_sizes[0] = newWidth`, and `table.meta.row_sizes[0] =
   max(oldTitleRow, 56)` — the title row has a minimum of 56 px and is not
   measured from text. `row_sizes[1:]`, `row_num`, `col_num`, `cells`,
   table/node styles, `y`, `node.height` (normally 0 in 0.2.13; real vertical
   geometry is in `row_sizes`, so it is not rewritten to a row sum) and every
   other node — messages, lifelines, normalized activation bars, including
   their `y` and `height` — remain unchanged. Mermaid
   `sequence.boxMargin` and `messageMargin`
   do not control the Feishu converter's native frame columns (whiteboard-cli
   0.2.13 produces the same row heights and coordinates for a changed
   `boxMargin`), and accepted Mermaid artifacts must not be rewritten for this
   purpose.

The widening helper is a required deterministic step, not a suggestion and not
an online publisher. Its summary reports `side_inset_px: 24`,
`nest_inset_px: 16`, `title_row_min_height_px: 56`, `lifeline_left_px`,
`lifeline_right_px`,
`target_left_px`, `target_right_px` (the desired bounds actually used; null
without target frames) and a per-frame `frames[]` list with the before/after
`x`, `width` (effective width), column width, title row height and `node.height`
plus each frame's own `width_increase_px` (no fixed 48 px total), `nest_depth`
and `child_ids`. It accepts
only top-level single-column table fragments without a parent container;
`node.width` must be 0 or equal to the column width, `node.height` is
non-negative, all row heights are positive, and every `life_line` must be
top-level with valid non-negative finite coordinates and positive width. It
exits non-zero without writing an output when the structure is missing or
unsupported (including multi-column frames, frames with a parent, or a lifeline
with a parent), a title/lifeline is missing, a value is invalid, vertical
frame ranges overlap without strict containment, the output path equals the
input, or the output path already exists. A desired left edge at or beyond the
canvas origin is clamped to 0 for the innermost target only; nested outer
frames may extend to negative x. Stop there; do
not repair the JSON by hand, drop a frame, or silently fall back to direct
Mermaid writing.

## Business-language and on-line caption gate

The visible text of the delivered diagram uses business language. Business
roles, business systems, business table names, and the complete HTTP method plus
path (for example `POST /v0/admin/esim/sim-operate-sync-records/{businessNo}/retry`)
are allowed and the full path must be preserved; never abbreviate or truncate
it. Class names, method names, exception classes, framework APIs, code
expressions and literals such as `tryLock(...)`, `doRetryByBusinessNo`,
`findByBusinessNo`, `TerminalCenterService.syncSims`, `CommonResponse.success(null)`
or `updateResult` are not business wording and must not be shown. Rewrite them
as business actions with the same evidenced meaning, not as a line-by-line
translation. A long HTTP path wraps only at semantic boundaries with `<br/>`.
The host supplies evidence-linked `BusinessLabel` annotations for each visible
step, control block, branch/exit label and participant symbol; the generated
Mermaid uses them instead of raw source symbols. `native.business_language`
(full native report) and `document.business_language` (Mermaid) reject
high-confidence code identifiers and expressions; they do not replace
human/agent verification of the business meaning. A label without evidence
still blocks the host handoff.

Message captions are 14px regular dark text centered on their own connector
(`caption_position_type=0`, `caption_position=0.5`), not floating above it.
After normalization require `native.sequence_style` to pass; the full report
also rejects a caption with the wrong position, size, weight, color or
alignment. Measure the real SVG: the only permitted text/line crossing is a
message caption on its own connector. Any caption overlapping another text,
a different connector, a lifeline or an activation bar is a defect; text
clipped or overlapping another label is a defect. Local Mermaid output keeps
captions off the connector and is not exempt from its own local geometry gate.

## Verification and delivery

Before an authorized write, keep the usual Mermaid render/preview evidence and
authorization record; mark what it does and does not cover. The helpers do not
render or measure the normalized/widened native layout, so a local Mermaid render
or a redrawn schematic is not evidence that the native board has no overlap.
Use the installed Feishu tools and explicit authorization for any native preview
or scratch board; never create extra remote boards just to probe.

The end-to-end sequence is fixed: original conversion → structural check of the
raw conversion → `normalize_sequence_arrow_styles` repairs arrowheads in both directions →
`normalize_activation_edges` first/last 20-unit normalization →
`normalize_sequence_styles` unifies the reference Feishu visual style →
`widen-frames.mjs` frame widening (including nested frames) →
full `native_sequence_report(..., unified_style=True)` with default
`require_edge_padding=True` passing every rule, including
`native.sequence_style`, `native.business_language` and `native.frame_nesting` →
authorized raw write → read-back acceptance. These native structural checks are not
online acceptance or text geometry evidence.

After the authorized write, re-export the actual target's preview and raw nodes.
On that bound result verify programmatically that all expected `alt`, `loop` and
`opt` frames match the widening helper's expected lifeline-span geometry
(including union with original bounds, 24 px beyond the life-lines on both sides
where needed, and each nested parent at least 16 px outside every direct child
on both sides) and title row minimum 56 px, the other geometry stayed fixed
(`node.height` remains its original value; real vertical geometry is in
`row_sizes`), captions/bindings and all lines remain present, all declared
participant activation spans and both-end message endpoints remain intact,
first/last edge padding is preserved at 20 native units and every covering
    activation is at least 40 native units high, every message's full marker and
    path connect to the receiver activation boundary, no intervening
activation obscures a message, and no text is crossed by activations, lifelines
or connectors, clipped or overlapping. The single permitted crossing is a
message caption centered on its own connector under the shared reference
style; exclude only that intentional overlap from the text-crossing count and
keep every other crossing as a defect. Measure the actual SVG path and marker:
a short `stroke-dasharray` gap reserved for an arrowhead is not a path crossing
text or a lifeline; do not reverse a valid return because of that gap. The local
Check the complete arrowhead bounds against the receiver activation bar, not
only the connector endpoint; reject a detached tail or any part that extends
beyond that bar. For the installed 0.2.13 renderer, the supported
`line_arrow` has path `M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0`, refX=6 (not 7), and
a solid connector reserves exactly 6 units for its tail (not 7). Apply
`scripts/normalize-arrow-svg.mjs` only to a separate SVG copy and use
`_line_arrow_problems(svg_text, raw_nodes)` to check every message. This does
not authorize SVG write-back: it loses native semantics. If a structure-
preserving write of the geometry correction is unavailable, report
`online_accepted=false`; do not substitute the lossy SVG route.
Mermaid checks do not cover the widened native board; native preview/raw geometry
must be measured on the actual target. Missing renderer/export capability is
`not_run`, never a pass.
An available verifier failure or an unexplained delta blocks online delivery and
must be reported with the actual read/write evidence. The local devflow run,
its accepted baseline and its render report are not changed by this publication
handoff. For the separate devflow `publish --stage ...` protocol, including its
own native-layout path, keep reading [feishu-publish](feishu-publish.md).

## 交付契约与失败终态

1. **写入前声明。** 分别记录请求的交付类型、目标与范围、允许的写入方式、是否有替代类型授权；不要把这些混成一个布尔值。请求的图表类型在交付全过程保持不变。覆盖目标写权限、拆图、缩写标签或调整内部布局，均不包含更改为另一种主导图型的授权。用户含糊地说“改画法”不等于选择替代类型；只有明确选择替代类型并说明目标与范围，才可把它作为独立交付。
2. **写入前结构不变量。** 从已验收的原始模型推导同类结构期望，再与本次转换或真实回读比较。只验证节点自洽不够：参与者交互、有序消息及方向、激活／执行跨度、必要的调用与返回边界、分支与控制关系都必须仍存在。针对已安装转换器的实际输出建立版本化适配器与中性夹具，不按名称猜角色，不在规范中硬编码外部节点字段或只数节点总数。当前转换器（whiteboard-cli 0.2.13）的时序适配器只适用于它实际产出的结构；升级或未知结构必须停止。
3. **发布后双证据。** 平台原始节点用于检查结构、绑定和样式；平台实际 SVG／预览的测量用于检查文字、描边、箭头、可见路径和裁切。两者分别列出结果，并绑定本次真实目标与回读版本；旧预览、缓存、本地渲染、API 成功或节点一致都不能替代。
4. **失败后处理。** 保存失败证据，优先恢复已授权的原画板；不得把本地已验收改为失败，也不得把平台写成功升级为线上验收。报告原交付类型未上线、当前页面的实际状态与 `online_accepted=false`。已经失败的发布路径不能靠重交另一份成功回执翻案，也不能自动切换到直接提交、其他 DSL、其他布局器或原生手绘节点。
5. **门禁边界。** 结构化几何检查只能判断它实际覆盖的几何对象；对业务因果和类型“看起来像不像”的最终判断，不能由自定义几何脚本的 `passed=true` 代替。替代稿的可读成功不继承原时序图的完成状态。

请求的图表类型在交付全过程保持不变。违反时序交互的替代结构不能仅因步骤映射完整或几何通过而验收。若无法在不改变类型的前提下满足线上门禁，停止并报告未完成；另行授权或另行交付不能回写原完成状态。
