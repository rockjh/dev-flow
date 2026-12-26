# Online Feishu sequence whiteboards: validate converter output, normalize activation edges, size control frames by business scope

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
size the control frames by business scope, let the installed Feishu writer
submit the resulting source-derived JSON, then re-export and accept the actual
target. The helpers consume the converter's local `{"nodes":[...]}` result (the
`data.result` envelope is accepted too), not a remote export or a saved wide
board.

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
node <skill-root>/scripts/widen-frames.mjs <diagram.mmd> <diagram.normalized.json> <diagram.widened.json>
# 4. native_sequence_report(mermaid, widened_nodes, unified_style=True).passed
#    (default require_edge_padding=True; every rule, including
#     native.sequence_style, native.business_language, native.frame_nesting,
#     native.frame_scope, native.resource_wrap, native.message_resource,
#     native.message_sequence, native.arrow_attachment, native.caption_wrap
#     and native.semantic_baseline, must pass; pass structured
#     boundary_roles/message_resources and the semantic baseline input)
```

Keep the raw conversion, the normalized JSON and the widened JSON as three
distinct files, plus the source Mermaid they were converted from. The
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
unification and business-scope control-frame sizing happen next, then the full
report with `unified_style=True` must pass `native.sequence_style`,
`native.business_language`, `native.frame_nesting`, `native.frame_scope`,
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`,
`native.arrow_attachment`, `native.caption_wrap` and
`native.semantic_baseline` as well. The raw structure check with
`require_edge_padding=False` is a converter-structure check only; it does not
require these final rules and cannot replace the final gate.

Never overwrite the original converter result, hand-edit native nodes, feed a
normalized or widened JSON back into the converter, or feed a previously widened
file to the frame-sizing helper. The helper requires all three arguments
(`<source.mmd> <diagram.normalized.json> <diagram.widened.json>`), keeps the
normalized draft intact, refuses to overwrite any input or an existing output,
and refuses a call without the source Mermaid. For a retry, start from the same
Mermaid and a fresh conversion so that normalization or frame sizing cannot
compound. The only authorized raw write consumes `<diagram.widened.json>` with
`--input_format raw` and records the actual post-write export, as required by
the installed Feishu Skill.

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
2. **Control-frame business scope** (`scripts/widen-frames.mjs`): despite its
   historical file name, this is no longer a global widener. Every native
   `combined_fragment` whose first-row title is `alt`, `loop` or `opt` is
   resized to the business lifelines its own control logic actually involves.
   Never derive frame bounds from all top-level `life_line` nodes, and never
   union with the original range or keep an originally wider frame. An
   originally over-wide frame may shrink to its computed local range.

   **Direct participants.** Take the deduplicated sender and receiver
   endpoints of all real messages bound to that control frame in the source
   Mermaid control tree; a self-call contributes one participant. Activation
   bars, messages outside the frame, connectors that cross it, declared
   lifelines and label text do not add participants. Preserve the global
   entry-leftmost, first-access lifeline order; do not reorder to avoid a
   collision and do not guess roles from labels. A leaf frame's target range is
   computed from the actual left/right bounds of its direct participants'
   lifelines, with `FRAME_SIDE_INSET = 24` px on each side. Only edges proven
   necessary by the same-version real raw/SVG fixture may extend further; a
   whole-label-box assumption is not yet proof.

   **Nesting.** A parent is the union of its own direct participants, every
   directly nested child's range, and the participants of all its branches
   (including a different participant introduced by an `else` arm); it then
   extends at least `FRAME_NEST_INSET = 16` px beyond that union on both sides,
   computed inside out. A participant used only by a sibling branch does not
   enter an unrelated sibling frame. For a leaf (innermost) target the left
   edge remains `max(0, left - 24)`; enclosing parents may have negative `x`
   because Feishu board nodes allow it. Sibling frames may share a width, but a
   parent and its direct child never share a left or right border.

   **Sources and structure.** The CLI is
   `node <skill-root>/scripts/widen-frames.mjs <source.mmd>
   <diagram.normalized.json> <diagram.widened.json>`, not the old two-argument
   form. The source Mermaid is mandatory: the helper combines the control tree
   and block/branch IDs with the native rows to distinguish real nesting from
   `alt`/`else` siblings. Without the source it refuses. Strict vertical
   containment of `y` through `y + sum(row_sizes)` is only a consistency check,
   not the parent relation; identical or partially overlapping frame ranges, a
   control tree inconsistent with the raw, or an ambiguous mapping stops with no
   candidate written. whiteboard-cli 0.2.13 exports nested Mermaid frames as
   flat top-level single-column tables with no `parent_id`, so that missing
   field is expected; this helper supports only that confirmed structure and
   the `alt`/`loop`/`opt` kinds. It does not claim support for `par` or other
   unknown structures: stop with an explicit error.

   **Both sources and empty frames.** A frame's range comes from both its
   `messages` and `children` sources, recorded as `range_source` (`messages`,
   `children` or `messages+children`). Stop without writing when an `opt`/`loop`
   (or any other frame) has no binding message and no direct child: an
   unprovable business scope must not be hidden by a global range, and no
   message may be fabricated. A legitimate `alt` branch with no business
   messages is retained; never delete it or add a placeholder, and compute its
   parent from the real remaining branches.

   **Written fields.** The helper writes `node.x`, `node.width`,
   `table.meta.col_sizes[0]` and `table.meta.row_sizes[0] = max(old, 56)` — the
   title row has a minimum of 56 px and is not measured from text and does not
   prove readability. `row_sizes[1:]`, `row_num`, `col_num`, `cells`,
   table/node styles, `y`, `node.height` (normally 0 in 0.2.13; real vertical
   geometry is in `row_sizes`, so it is not rewritten to a row sum) and every
   other node — messages, lifelines, normalized activation bars, including
   their `y` and `height` — remain unchanged. Mermaid `sequence.boxMargin` and
   `messageMargin` do not control the Feishu converter's native frame columns
   (whiteboard-cli 0.2.13 produces the same row heights and coordinates for a
   changed `boxMargin`), and accepted Mermaid artifacts must not be rewritten
   for this purpose.

The helper is a required deterministic step, not a suggestion and not an online
publisher. Its summary reports `side_inset_px: 24`, `nest_inset_px: 16`,
`title_row_min_height_px: 56`, global `lifeline_left_px`/`lifeline_right_px`
(diagnosis only, never a frame bound) and a per-frame `frames[]` list with
before/after `x`, `width` (effective width), column width, title row height,
`node.height` and `width_increase_px` (no fixed 48 px total), plus
`frame_participant_ids`, `direct_message_ids`, `child_ids`, `range_source` and
`nest_depth`. It accepts only top-level single-column table fragments without a
parent container; `node.width` must be 0 or equal to the column width,
`node.height` is non-negative, all row heights are positive, and every
`life_line` must be top-level with valid non-negative finite coordinates and
positive width. It exits non-zero without writing an output when the source
Mermaid is missing, the structure is missing or unsupported (including
multi-column frames, frames with a parent, a lifeline with a parent, `par` or
unknown control structures), a title/lifeline is missing, a value is invalid,
frame ranges overlap without strict containment, parentage is ambiguous or
inconsistent with the source control tree, a required participant cannot be
bound, or a frame has no provable message or child scope. It also refuses an
output path equal to any input, an existing output, or a previously widened
input; the original raw and the normalized draft are kept unchanged. Stop
there; do not repair the JSON by hand, drop a frame, or silently fall back to
direct Mermaid writing.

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

The native whiteboard follows the same shared contract as local Mermaid; it does
not add a separate lifeline or resource-naming rule. Before conversion, the
source diagram must already satisfy
[diagram-conventions](diagram-conventions.md): a lifeline is an interaction
boundary, never a resource, execution unit or code-level construct inside it,
and one boundary is one lifeline. When a message interacts with a technical
boundary, its caption itself must name the concrete resource, a human-readable
description of that resource and the action, all from evidence. Check the
captions in the native report and in the read-back preview against the source
Mermaid and evidence: a resource name carried only by a native label, note,
legend, matrix or another message does not satisfy the rule. A missing or
unproved boundary identity or resource is unresolved and blocks the affected
delivery; do not add a lifeline or invent a resource name to pass a native gate.
Before the final native acceptance, pass the structured `boundary_roles` (alias
to allowed boundary category) and per-message `message_resources` records to
`native_sequence_report`, so `native.lifeline_boundary` and
`native.message_resource` verify the same categories and resource-bearing
captions. Missing structured declarations fail the gate; a note, another
message or the lifeline label does not substitute. The structured
`message_resources` records (`resource_id`, `description`, `action`, in message
order) are the acceptance input; never guess a resource from native caption
labels. Keep a complete short resource name, URL, topic or table name on one
line. Only when one resource identifier alone exceeds the line budget may it
wrap after an existing `_`, `.`, `/`, `:` or `-`, with the separator kept at
the previous line's end; the wrapped lines joined in order after trimming must
equal `resource_id` exactly. A break inside a word is `RESOURCE_ID_SPLIT` even
when whitespace-free joining reconstructs it.
`native.resource_wrap` checks this legal distribution, while
`native.message_resource` continues to check content presence; neither replaces
the other, and `native.message_sequence`'s whitespace-insensitive comparison is
not a wrap pass. Description and action stay present, ordered, and bound to
their own message without reordering or interleaving. Keep the complete HTTP
method, path, query parameters and `{placeholder}` tokens:
`RESOURCE_DESCRIPTION_SPLIT`, `RESOURCE_ACTION_LOST` and `HTTP_CONTRACT_SPLIT`
name the structural failures. URLs wrap only at complete `/` segment or whole
query-parameter boundaries; if no legal layout fits one complete segment, stop
this layout delivery. Never shorten, reword, elide or use `...` to pass.
Equivalent wording is allowed only when evidence and business meaning are
unchanged and no resource or HTTP contract is lost; a wording change that
alters business meaning returns to source for a newly confirmed baseline. The
report names the message id, resource field, break sides and reason.

Message captions are 14px regular dark text centered on their own connector
(`caption_position_type=0`, `caption_position=0.5`), not floating above it.
After normalization require `native.sequence_style` to pass; the full report
also rejects a caption with the wrong position, size, weight, color or
alignment. Measure the real SVG: the only permitted text/line crossing is a
message caption on its own connector. Any caption overlapping another text,
a different connector, a lifeline or an activation bar is a defect; text
clipped or overlapping another label is a defect. Local Mermaid output keeps
captions off the connector and is not exempt from its own local geometry gate.

`native.caption_wrap` in the final report rejects fragmented caption wrapping:
three or more lines with any line of display width at most 2 (an orphan
character or punctuation), or four or more lines whose widest line is at most
12 display units; CJK full-width characters count as 2
(`toolkit.core.sequence.display_width`). `native.message_sequence` compares
text after removing `<br/>` and whitespace, so its pass does not mean the
wrapping is acceptable. Use explicit semantic `<br/>` breaks in the Mermaid
source; never split identifiers, words or parenthetical explanations. When a
connector's midpoint meets an intervening lifeline and leaves too little
column width, adjust participant order in the Mermaid (still by first-access
order), rearrange the semantic breaks, or use an equivalent caption wording
only when evidence and business meaning are unchanged and no resource, action
or HTTP contract is lost. Never delete a proven step to pass; if wording must
change business meaning, return to source and get the user's confirmation for a
new baseline. Do not rely on smaller fonts, turning wrap off or deleting line
breaks. After a source change, re-convert and run the final native gate and
actual SVG measurement. These are raw text-wrapping statistics, not online SVG
acceptance.

## Semantic baseline and independent gates

The publication baseline is the frozen business model or accepted Mermaid, never
an old online board. Its ordered digest covers message identity (`step_id`),
order, direction and kind, control nesting and branch IDs/labels, participant
first-visit order, resource bindings and activation coverage semantics. Legal
`<br/>`, spacing, color and equivalent activation spelling do not change it.
Deleting or merging a call, return, lock, branch or failure path, changing a
condition, making an asynchronous step synchronous or reordering evidenced
causes fails `native.semantic_baseline`/`document.semantic_baseline` and reports
the reduced, reordered or deleted identities; a self-consistent raw or a zero
collision count cannot excuse it. `native.message_sequence`, `native.participants`
and `native.control_frames` only compare the current Mermaid with the current
raw. New publication requires `semantic_baseline_digest` and
`semantic_preserved`; missing baseline stops. Old receipts without it are
legacy `not_recorded`/未提供, not silently rewritten or `semantic_preserved=true`.
An explicitly user-requested scope reduction is a new requirement change with
the removed semantics, reason and confirmation recorded separately.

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
`widen-frames.mjs` business-scope control-frame sizing (including true nested
frames; requires the source Mermaid) →
full `native_sequence_report(..., unified_style=True)` with default
`require_edge_padding=True` passing every rule, including
`native.sequence_style`, `native.business_language`, `native.frame_nesting`,
`native.frame_scope`, `native.resource_wrap`, `native.message_resource`,
`native.message_sequence`, `native.arrow_attachment`, `native.caption_wrap` and
`native.semantic_baseline` →
authorized raw write → read-back acceptance. These native structural checks are not
online acceptance or text geometry evidence.

After the authorized write, re-export the actual target's preview and raw nodes.
On that bound result verify programmatically that all expected `alt`, `loop` and
`opt` frames match the helper's computed business-scope geometry independently
re-derived from the source control tree and bound participants (leaf
`FRAME_SIDE_INSET = 24` with leaf left `max(0, ...)`, parent union of its
direct participants and children plus `FRAME_NEST_INSET = 16` on both sides,
outer frames allowed negative `x`, originally wider frames allowed to shrink,
never a global lifeline span or a union with the old bounds) and title row
minimum 56 px, the other geometry stayed fixed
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
text or a lifeline; do not reverse a valid return because of that gap. Check
the complete arrowhead bounds against the receiver activation bar, not
only the connector endpoint; reject a detached tail or any part that extends
beyond that bar. For the installed 0.2.13 renderer, the supported
`line_arrow` has path `M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0`, refX=6 (not 7), and
a solid connector reserves exactly 6 units for its tail (not 7). Apply
`node scripts/normalize-arrow-svg.mjs <input.svg> <output.svg>` only to a
separate copy of the Feishu SVG read-back; never write the normalized SVG back
to the board. Feishu SVG read-back showing refX=7 and solid gap=7 is the export
baseline; normalize only the independent copy, then use
`_line_arrow_problems(svg_text, raw_nodes)` to measure every message's
geometry. The gate requires each non-self message sender endpoint at its
activation bar's far edge (`leftward` → `x0`, otherwise `x1`) and receiver
endpoint at the near edge (`leftward` → `x1`, otherwise `x0`); center endpoints
now fail with a prompt to pre-activate. A self-call (`sender == receiver`) is
valid with the converter's native rounded path ending at the bar's right edge
`x1`; the gate parses that rounded path and checks the dash tail length. Fix
center endpoints in the Mermaid source: put `activate receiver` before the
triggering message (pre-activation), or use inline activation such as
`A->>+B: caption`; never leave `activate` after the message and rely on it.
whiteboard-cli 0.2.13 otherwise draws the arrow tip at the center of the
receiver's new activation bar (bar width 30, tip 15 px inside), where the fill
hides it. Do not edit raw JSON endpoints or write SVG back: SVG write-back loses
native semantics. If a structure-preserving write of the geometry correction
is unavailable, report
`online_accepted=false`; do not substitute the lossy SVG route.
Mermaid checks do not cover the widened native board; native preview/raw geometry
must be measured on the actual target. Missing renderer/export capability is
`not_run`, never a pass.
An available verifier failure or an unexplained delta blocks online delivery and
must be reported with the actual read/write evidence. The local devflow run,
its accepted baseline and its render report are not changed by this publication
handoff. For the separate devflow `publish --stage ...` protocol, including its
own native-layout path, keep reading [feishu-publish](feishu-publish.md).

### Converter/export defects and report fields

A control fragment's `alt` / `opt` / `loop` title and condition laid out one
character per line in the actual exported SVG is an independent text-geometry
defect; `collisions=0`, node equality or `table.meta.style` being correct does
not prove readability. Build a minimal raw→SVG reproduction at fixed
`whiteboard-cli` 0.2.13 with three arms: original conversion only; only frame
width/title row height adjusted; and the complete existing normalization chain
with those adjustments. Retain the raw, normalized and widened raw, final SVG
and measured cell/text boxes for each arm. Until the cause is confirmed, never
hand-fill a control fragment cell `x` / `width` or text box; never rename
`alt`, shorten the condition, or move it onto another message to hide the
symptom. When the cause lies in the external converter or platform export, file
the minimal reproduction upstream and report `online_text_geometry=failed` or
`not_run` with delivery incomplete. Only a minimal-reproduction-proven
deterministic repair inside the source-generated chain may be implemented; never
edit the tool binary, hand-edit native nodes or write an SVG back. A platform
clearing `combined_fragment.style` while `table.meta.style` stays
black/narrow/solid is a separate, reviewable server-normalization fact/blocker:
record it in `platform_normalizations`/blockers and `converter_defects` as
applicable, never as an `accepted-server-normalized` pass for another gate. Do
not invent CLI commands or claim real online evidence that was not collected.

Report `semantic_baseline_digest`, `semantic_preserved`, `frame_scope`,
`resource_wrap`, `online_structure`, `online_geometry`, `online_text_geometry`
and `converter_defects` separately, alongside the independent native rule
results. A required field that is `not_recorded`/`not_run` cannot yield
`accepted`, `original_goal_complete=true` or
`independent_delivery_accepted=true`. Historical receipts without these fields
remain legacy `not_recorded`/未提供 and are not rewritten.

## 交付契约与失败终态

1. **写入前声明。** 分别记录请求的交付类型、目标与范围、允许的写入方式、是否有替代类型授权；不要把这些混成一个布尔值。请求的图表类型在交付全过程保持不变。覆盖目标写权限、拆图、缩写标签或调整内部布局，均不包含更改为另一种主导图型的授权。用户含糊地说“改画法”不等于选择替代类型；只有明确选择替代类型并说明目标与范围，才可把它作为独立交付。
2. **写入前结构不变量。** 从已验收的原始模型推导同类结构期望，再与本次转换或真实回读比较。只验证节点自洽不够：参与者交互、有序消息及方向、激活／执行跨度、必要的调用与返回边界、分支与控制关系都必须仍存在。冻结业务模型或已验收 Mermaid 的有序语义是基线，不是旧线上画板：按 step ID、控制/分支 ID 及证据身份比较消息顺序/方向/类型、控制嵌套与分支标签、参与者首次访问顺序、资源绑定和激活覆盖语义。`<br/>`、合法间距、颜色和等价合法激活写法不改 digest；减少或合并消息/返回/分支、改条件、异步改同步、调换有证据的因果顺序必须失败并报告 reduce/reorder/delete 的身份。`native.message_sequence`、`native.participants`、`native.control_frames` 只证明当前 Mermaid 自洽，不能替代 `native.semantic_baseline` / `document.semantic_baseline`。新发布缺 `semantic_baseline_digest` 必须停止；旧回执缺基线只读作 `not_recorded`/未提供 legacy，不能继承 `semantic_preserved=true`。用户明确删减业务是新需求变更，另记被删语义、原因和确认。针对已安装转换器的实际输出建立版本化适配器与中性夹具，不按名称猜角色，不在规范中硬编码外部节点字段或只数节点总数。当前转换器（whiteboard-cli 0.2.13）的时序适配器只适用于它实际产出的结构；升级或未知结构必须停止。
3. **发布后双证据。** 平台原始节点用于检查结构、绑定和样式；平台实际 SVG／预览的测量用于检查文字、描边、箭头、可见路径和裁切。两者分别列出结果，并绑定本次真实目标与回读版本；旧预览、缓存、本地渲染、API 成功或节点一致都不能替代。
4. **失败后处理。** 保存失败证据，优先恢复已授权的原画板；不得把本地已验收改为失败，也不得把平台写成功升级为线上验收。报告原交付类型未上线、当前页面的实际状态与 `online_accepted=false`。已经失败的发布路径不能靠重交另一份成功回执翻案，也不能自动切换到直接提交、其他 DSL、其他布局器或原生手绘节点。
5. **门禁边界。** 结构化几何检查只能判断它实际覆盖的几何对象；对业务因果和类型“看起来像不像”的最终判断，不能由自定义几何脚本的 `passed=true` 代替。替代稿的可读成功不继承原时序图的完成状态。`native.frame_nesting`、`native.frame_scope`、`native.resource_wrap`、`native.message_resource`、`native.message_sequence` 和 `native.caption_wrap` 各自验收、不能相互替代；交付报告分别保存 `semantic_baseline_digest`、`semantic_preserved`、`frame_scope`、`resource_wrap`、`online_structure`、`online_geometry`、`online_text_geometry`、`converter_defects`。必要项缺一为 `not_recorded`/`not_run` 时不能 `accepted`、`original_goal_complete` 或 `independent_delivery_accepted`；`online_geometry` 为假或 `online_text_geometry` 未通过时，保持原目标未完成，不声称已验证线上标题/条件可读。

请求的图表类型在交付全过程保持不变。违反时序交互的替代结构不能仅因步骤映射完整或几何通过而验收。若无法在不改变类型的前提下满足线上门禁，停止并报告未完成；另行授权或另行交付不能回写原完成状态。
