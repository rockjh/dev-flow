<!-- Generated from the sequence-diagram-generator Skill by scripts/sync_sequence_conventions.py; do not edit. -->

# Shared sequence diagram conventions

The sequence-diagram-generator Skill owns this common contract. It applies to
every Skill that produces sequence diagrams, including embedded overview, module,
case and scenario diagrams. Domain policies may add evidence and layout rules;
they must preserve this contract. Release synchronizes this reference into each
consumer Skill so installed Skills remain self-contained. A domain may also forbid
nested activation of the same alias: follow that stricter rule where it applies,
never reopen an already-active alias merely for layout, and split only at an
independently evidenced processing boundary. Edit only the owner's reference;
regenerate consumer copies with scripts/sync_sequence_conventions.py.

## Participants and evidence

Every diagram uses `sequenceDiagram`, `autonumber` and balanced activation
blocks. Preserve the domain's rendering configuration and label wrapping. Every
declared participant must have at least one activation block, including every
`actor`: users, business callers, operator staff, test initiators and test
scripts. An `actor` declaration describes the role; it is never an exemption
from activation. Services, middleware, databases, storage boundaries where the domain admits
them, and external technical dependencies keep `participant` declarations and
use activation for their evidenced processing spans. Execution units such as
executors, thread pools and handlers are not lifelines; they stay inside the
service boundary that owns them. Every message must have both its sender
and its receiver on their own activation bars at that message, including
notifications and asynchronous receivers. No participant is permanently active
merely to satisfy this rule: open its bar for the evidenced window and close it
in return order. Keep the original processor active through its downstream work
and result; at a task boundary without an observed result, close only the
evidenced span.

Order lifelines left to right. The entry (the declared entry or the initiating
participant) is always leftmost; every other declared participant follows in
first-access order. Read the displayed messages from top to bottom, including
control arms and loops, and add each participant when it first appears as a
sender or receiver. Return messages and declaration order never reorder an
already placed lifeline. This order governs both Mermaid declarations and
native-board lanes through the same shared helper; never sort lifelines
alphabetically by name or alias. A declared participant that no message
references still needs an explicit evidence-backed first-access/position basis;
when the order cannot be derived from the frozen model, stop instead of
guessing a position.

In the `whiteboard-cli` native layer, first preserve the converter's original
output, then apply the shared normalizer
`toolkit.sequence_diagram_generator.delivery.normalize_activation_edges` to a
copy of `raw["nodes"]` (see
[Native activation edges and normalization](#native-activation-edges-and-normalization)).
It adjusts activation `y`/`height` so the first block's top edge is exactly 20
whiteboard-cli native units above the first message and the last block's bottom
edge is exactly 20 units below the last message. Every activation that covers a
message must also have at least 40 native units of readable height. The
normalizer expands a short bar outward, never shrinks it below that minimum, and
never extends a bar with no message coverage (for example the converter's short
bar after a self-call). This shared post-conversion step is required; never
hand-edit native nodes and never overwrite the original converter output. In this
native whiteboard workflow, split an intervening long activation when it
obscures a cross-lane message, keeping the same logical processing window,
correctly paired activation statements and the required edge padding and readable
height after normalization. That geometry remedy does not relax a domain's
stricter rule against duplicate or fragmented activation windows.

The converter's drawing cursor still explains the raw geometry before
normalization: a self-call anchor is 50 units above the bar it opens, and
`Note`/control-frame boundaries reset the cursor. Do not try to obtain the
20-unit edge padding with Mermaid spacing or by editing the raw conversion;
normalization is a separate, deterministic native step.

Bind participant identity and role to source, design or requirement evidence;
never classify from a display name or invent a component to satisfy the gate.
Structured roles name boundary categories: `actor`, `caller`, `service`,
`middleware`, `database`, `storage` (only where the domain admits a storage
boundary), and `external`. `executor` is not a lifeline role: execution units
belong to the service boundary that owns them. Conflicting roles for one
identity fail. Source steps freeze sender_role/receiver_role; proposal steps
supply those roles with the same requirement/source evidence as the step.

### Lifeline selection and granularity

A lifeline is an interaction boundary: an independently evidenced participant
that sends or receives messages and owns an execution or state span. Draw the
boundary, not the resources inside it.

Allowed lifeline categories are the initiating actor or caller; a deployable
service at its application boundary, identified from committed build,
deployment, module or configuration evidence; an external system or service
boundary; a middleware boundary; a database boundary; and, only when the domain
admits it, a storage boundary. One boundary is one lifeline.

Never draw a resource inside a boundary as a lifeline. This includes tables,
views, materialized views, collections, indexes, shards, partitions and other
objects inside a store; topics, queues, consumer groups, partitions, cache keys,
locks, counters and other resources inside a middleware boundary; buckets,
prefixes, objects and files inside a storage boundary; thread pools, executors,
task chains, jobs, handlers, batch steps and other execution units inside a
service; and classes, interfaces, methods, functions, modules, DTOs, entities,
repositories, mappers, controllers, handlers, SDK wrappers or other code-level
constructs. Do not create a lifeline for every resource of one boundary, and
never draw a boundary and its resource as two lifelines. Multiple lifelines of
the same category are allowed only when each is a separately evidenced
boundary. If the evidence does not establish a boundary, do not invent one:
record the unresolved fact and stop the affected delivery. Background
infrastructure that neither sends nor receives an evidenced message is not a
lifeline.

Structured roles name boundary categories: `service`, `middleware`, `database`,
`storage`, `external`, `actor` and `caller`. `executor` is not a lifeline role;
keep execution inside the service that owns it. A consuming domain may narrow
the allowed categories and add evidence or wording rules; it may not allow a
resource-level lifeline.

### Resource identity on messages

When a message interacts with a technical boundary, its caption must identify
the concrete resource at that boundary's own resource level, a human-readable
description of that resource, and the action. Use the level the boundary
exposes: for a database, the exact physical object; for middleware, the concrete
topic, queue, key, lock or other addressed resource; for storage, the concrete
bucket, prefix, object or file; for an external contract, the complete endpoint
or equivalent contract identity where applicable. The resource name and its
description belong with the action on that message itself; a note, control
frame, legend, matrix row, another message or the lifeline label does not
substitute. Keep the name and its description together and wrap only at
semantic boundaries. One message carries one semantic. Do not invent a resource
name; when the concrete resource is not proved, record the gap and stop instead
of using a generic word for the boundary. Names and descriptions follow the
language of the document or the user; this contract requires no particular
natural language, punctuation or wording pattern. Use the same resource identity
consistently wherever it appears. Structured `message_resources` records
(`resource_id`, `description`, `action`) are the acceptance input, not a guess
made from native labels. Keep a complete short resource name, URL, topic or
table name on one line. Only when one resource identifier alone exceeds the
line budget may it wrap after an existing `_`, `.`, `/`, `:` or `-` separator,
with that separator kept at the end of the previous line. Concatenating the
trimmed wrapped lines in order must equal `resource_id` exactly; a break inside
a word is `RESOURCE_ID_SPLIT` even when whitespace-free joining reconstructs
the text. Description and action stay present, in order, and interleaved only
within their own message; losing them is `RESOURCE_DESCRIPTION_SPLIT` /
`RESOURCE_ACTION_LOST`. Keep the complete HTTP method, path, query parameters
and `{placeholder}` tokens; a URL may wrap only at a whole `/` segment or
whole query-parameter boundary, and a segment that cannot fit even in the
shortest legal layout stops the layout delivery (`HTTP_CONTRACT_SPLIT`). Never
shorten, reword, elide or use `...` to evade these rules; an equivalent wording
is allowed only when evidence and business meaning are unchanged and no
resource or HTTP contract is lost. If wording must change business meaning,
return to the source for a new confirmed baseline.

## Text and lifeline geometry

Visible diagram text uses business language. Name lifelines by their boundary
identity (a readable description may accompany it when needed); concrete
resource names belong on the messages that interact with that boundary, not in
the lifeline label. Keep the complete HTTP method plus path
when an interaction is an HTTP contract (for example
`POST /v0/admin/esim/sim-operate-sync-records/{businessNo}/retry`): this is the
interface contract, not code-level wording, and must never be abbreviated,
renamed or truncated. Class names, method names, exception classes, framework
APIs and code expressions are not business language. Do not put
`tryLock(...)`, `findByBusinessNo`, `TerminalCenterService.syncSims`,
`CommonResponse.success(null)` or `updateResult` on a visible message, note,
participant or control frame; rewrite the same evidenced action in business
terms. A long HTTP path wraps only at semantic boundaries with explicit
`<br/>`. The host supplies evidence-linked business labels for every visible
step, control block, branch/exit label and participant symbol; never fall back
to a source symbol or raw method name as the display label. The native report
`native.business_language` and the document gate `document.business_language`
reject high-confidence code identifiers and expressions; they supplement, not
replace, evidence-based semantic review.

Message and participant text must never cross or touch a lifeline, activation
bar, arrow or another label, except that the shared reference visual style
centers each message caption on its own connector at 14px regular dark text,
not floating above it. Control-frame, section and
note labels must stay
inside their own frame or box; a frame line passing behind such a label is not a
text collision, but text escaping its frame is. Wrap participant labels,
messages, notes and control labels with explicit `<br/>` breaks at semantic
boundaries. Keep the full evidence-backed wording: never abbreviate or delete
text, and do not split an identifier when a shorter business label can express
the same fact. For a message caption that interacts with a technical boundary,
keep the resource name and its human-readable description together: the resource
name, its description and the action form one semantic. When the width allows,
keep them on one line; otherwise wrap only at semantic boundaries, keeping the
resource name and its description bound to the action, and never split the
name or its description itself. When the resource identity alone exceeds the
per-line budget, wrap it only after its own `_`, `.`, `/`, `:` or `-`
separators (separator stays on the previous line) instead of renaming,
truncating or abbreviating it; see
[Resource identity on messages](#resource-identity-on-messages) for the URL and
`RESOURCE_ID_SPLIT` rules. One message carries one semantic. A note that spans several
participants is allowed only when it applies to all of them; prefer
`Note right of` for long notes. A consuming domain may prohibit notes entirely;
the shared contract only defines their syntax and geometry when a domain allows
them.

Explicit `<br/>` breaks must also be semantic. The final native report's
`native.caption_wrap` rejects fragmented message caption wrapping: three or
more lines with any line of display width at most 2 (an orphan character or
punctuation), or four or more lines whose widest line is at most 12 display
units; display width counts CJK full-width characters as 2
(`toolkit.core.sequence.display_width`). `native.message_sequence` ignores
`<br/>` and whitespace when comparing text, so its pass is not wrap
acceptance. When a connector's midpoint meets an intervening lifeline and
leaves too little column width, change the Mermaid source: adjust participant
order (still first-occurrence order), rearrange semantic `<br/>` breaks, or
use an equivalent caption wording only when evidence and business meaning are
unchanged and no resource identity, action or complete HTTP contract is lost.
When the wording would change business meaning, return to the source for a new
baseline and user confirmation; never delete an evidenced step or resource to
pass. Never split identifiers, words or parenthetical explanations, and do not
rely on smaller fonts, turning wrap off or deleting line breaks. After a source
change, re-convert and run the final native gate and actual SVG measurement.

Disable automatic renderer wrapping (`sequence.wrap=false`) so participant
identities are not re-broken into overlapping lines, and wrap explicitly.
Configure enough room instead of shrinking text: `useMaxWidth=false`,
`actorMargin`, `diagramMarginX/Y`, `messageMargin`, `noteMargin`,
`activationWidth`, `messageAlign=left` and `mirrorActors=false`. The shared
defaults are `actorMargin=260`, `diagramMarginX=120`, `messageMargin=80`,
`noteMargin=30` and `messageAlign=left`; adjust upward when the measured report
shows a collision. Opaque fills, CSS offsets or font sizes below the domain
minimum must not hide a collision. Long labels must remain readable at the
normal font size.

For biz-flow's own generated Mermaid with `activate` before the first actual
statement, the generator inserts the minimum number of fully transparent,
text-free outer `rect rgba(0, 0, 0, 0)` backgrounds (each closed by `end`) to
give the leading activation bars native top spacing. This is a biz-flow render
output normalization only: do not hand-author it for other diagrams, do not
add a visible fill, stroke, label, fake message or note, and do not use it to
replace missing activation or hide a collision. The shared validator accepts
only these outermost, full-diagram transparent backgrounds. The native
whiteboard normalizer above is a separate workflow and is never applied to
local Mermaid output.

After rendering, measure actual geometry with the local
`scripts/verify-layout.mjs` installed in every Skill that consumes this contract.
Write the final Markdown or a `[{"id": "...", "diagram": "..."}]` array under the
domain state directory and run:

```text
node <skill root>/scripts/verify-layout.mjs <installed mmdc> <input> <state directory>
```

`passed=true` with one result per diagram is required. Any `collisions`,
`text_overlaps`, `clipped_text` or `small_text` entry blocks delivery. Missing Node
or an installed Mermaid CLI is `not_run` and must be reported as unverified; an
available renderer or inspector failure blocks delivery. The report stays outside
the generated project assets. A successful render alone is not geometry
verification.

For online SVG acceptance, inspect the actual connector path and marker, not only
raw node coordinates. A horizontal connector may reserve a short `stroke-dasharray`
gap for its arrowhead; that gap is not an arrow crossing text or a lifeline. Check
that the visible path stays between the two participant lifelines, that the
arrowhead points toward the receiver, and that text is not crossed or clipped.
The one permitted text/line overlap is a message caption centered on its own
connector under the shared reference style; every other text crossing remains
a defect.
Do not reverse a valid return message merely because its arrowhead gap looks like
an extra line.
Measure the full arrowhead, including its back edge, against the receiver's
activation bar; checking only the connector endpoint misses a triangle extending
past that bar. whiteboard-cli 0.2.13 draws a triangle beyond the target bar in
either direction. Repair every message with the shared `normalize_sequence_arrow_styles` after conversion and before
activation normalization, preserving the evidenced message direction, endpoints,
caption and line style.
That arrow-repair step itself leaves the stroke style untouched; the following
shared visual-style normalization unifies every connector to black solid.
The native SVG must additionally connect every message's complete line-arrow
head and shaft to the receiver's activation boundary. The installed 0.2.13
renderer uses a 7-unit marker reference and tail gap, but the supported
line-arrow tip is 6. The refX=7 and solid tail gap=7 seen in Feishu SVG
read-back are the export baseline: run
`node scripts/normalize-arrow-svg.mjs <input.svg> <output.svg>` only on an
independent copy of that read-back SVG and use the shared executable arrow gate
`_line_arrow_problems` for geometry measurement; never write the normalized SVG
back to the board. The arrow gate checks non-self message endpoints at legal
activation edges, no longer whitelists center endpoints, parses self-call
rounded paths and checks the dash tail length. Do not use SVG
write-back to a native board: it loses structure. If no structure-preserving
write of this correction is available, fail online acceptance instead of
claiming that raw node or preview success proves the arrow connection.

### Shared Feishu visual style

The reference Feishu board style is part of the shared contract for every
sequence diagram. After arrow repair and activation normalization, apply
`toolkit.sequence_diagram_generator.delivery.normalize_sequence_styles(raw_nodes)`
to a separate copy; it returns a new list without mutating its input and changes
only visual fields:

- all connectors are black `narrow` **solid** lines with `none` at the start
  and a single `line_arrow` at the end; return messages keep their direction
  and wording, and the return semantics stay in the Mermaid source rather
  than the stroke dash;
- life lines and actor nodes use `#f0f4fc`, activation bars `#d6dcf3`, note
  shapes `#fef1ce`, all with black narrow borders; control frames keep their
  existing neutral `#f5f5f5` fill (the reference flow board has no control
  frames) and take black narrow borders;
- participant, actor and note labels use 14px regular dark `#1f2329` text;
  control-frame labels also use 14px regular dark text so their typography
  matches the reference;
- connector captions use 14px regular dark `#1f2329` text, centered **on** the
  connector (`caption_position_type=0`, `caption_position=0.5`), exactly as
  the reference board; this is a deliberate exception to the generic
  "text must not touch a line" rule for message captions only. A caption must
  still not overlap another label, a lifeline or an activation bar.

Verify the normalized copy with
`native_sequence_report(mermaid, styled_nodes, unified_style=True)`; its
`native.sequence_style` rule rejects any connector that is still dashed or
non-black, any caption not at 14px centered on the line, or any node with the
wrong fill/border/text size or font weight. Structure rules, message text,
direction, endpoints, activation spans and frame geometry must remain unchanged.
Local SVG checks that
reject any stroke crossing a caption are not authoritative for this style:
the reference style intentionally draws the caption over its own connector.

## Activation and control flow

Give every declared participant, including actors, operators, users, test
initiators and test scripts, at least one balanced `activate` / `deactivate`
span. A span may stay open from before the first message, or open on the message
whose receiver starts processing; either way, both the sending and receiving
ends of every message must be on that participant's own activation bar at that
message. This applies to requests, returns, self-calls, notifications and
asynchronous delivery alike; an asynchronous notification's receiver still has
its own activation block over the delivery. Do not treat an actor as exempt or
keep every participant permanently active to pass the gate: activation marks a
real processing window, and messages outside it are invalid. Use `activate` /
`deactivate` or Mermaid's equivalent `+` / `-` message syntax. Pair
synchronous activations with the exact call dependency, including repeated and
nested calls; close nested calls in return order. Database spans cover the
evidenced read/write operation. Each control arm and loop body preserves its
entering activation depth; no span may leak across an alternative branch or
remain open at diagram end. Keeping a participant active through its return is
required: do not deactivate it before the response it sends.

Message endpoints must attach to the legal edge of their activation bar. For a
non-self message, the sender endpoint sits on the bar's far edge (`leftward` →
`x0`, otherwise `x1`) and the receiver endpoint on the near edge (`leftward` →
`x1`, otherwise `x0`); a center endpoint fails and prompts pre-activation. For a
self-call (`sender == receiver`), the converter's native rounded path is valid
with its arrow tip at the bar's right edge `x1`. whiteboard-cli 0.2.13 puts the
tip at the center of the receiver's new activation bar (bar width 30, tip 15 px
inside) when `activate receiver` follows the triggering message, and the fill
hides the arrow. Fix the Mermaid source: place `activate receiver` before the
triggering message (pre-activation), or use inline activation such as
`A->>+B: caption`; never leave `activate` after the message and rely on it. Do
not edit raw JSON endpoints or write SVG back. The full
`native_sequence_report(..., unified_style=True)` adds `native.arrow_attachment`
to check these raw-geometry endpoints; the raw structure report
`native_sequence_report(mermaid, raw["nodes"], require_edge_padding=False)` is a
converter-structure check only and does not require that rule.

Dispatch is asynchronous; it does not prove completion. At an unobserved boundary,
close the visible span with an explicit domain-approved statement and no invented
return or success. A domain that disallows notes must express that boundary with
a real message, control block, asynchronous stage or subflow instead.
Keep entry and background stages distinct. A root activation represents the
selected analysis window, not measured duration. When only one actor or one
technical component is evidenced, show its activation with an evidence-linked
note instead of inventing a caller, dependency or response.

### Native activation edges and normalization

After the original conversion, apply the shared normalizer
`toolkit.sequence_diagram_generator.delivery.normalize_activation_edges(raw_nodes)`
to the converter's `nodes` array and keep the original converter output
untouched. The default `ACTIVATION_EDGE_PADDING` is 20 whiteboard-cli native
units: every activation block that covers the first message gets its top edge
at `first message y - 20`, and every block that covers the last message gets its
bottom edge at `last message y + 20`. The normalizer changes only the `y` and
`height` of activation nodes when an edge or readable-height adjustment is
needed; messages, lifelines, labels, styles and frames are not changed, and the
returned copy does not mutate the input. The default
`ACTIVATION_MIN_HEIGHT` is 40 native units. A short covering bar is expanded
outward without swallowing another message; an empty short bar stays unchanged.
It is the only shared way to obtain this edge padding and readable height; do
not assume the raw converter geometry already has either, do not use Mermaid
margin or box settings as a substitute, and never hand-edit native activation
coordinates.

Validate the normalized native structure with
`native_sequence_report(mermaid, normalized_nodes)` using its default
`require_edge_padding=True`. All rules must pass: `native.participant_activation`
(every declared participant, including actors, has a bar), the message-span
rules, `native.activation_spans`, `native.activation_endpoints`,
`native.cross_lane_activation` and `native.activation_edge_padding` (first and
last gaps both 20), plus `native.activation_min_height` (covering bars at least
40). The raw, unnormalized conversion is expected to fail the padding or
readable-height rule when the converter did not produce them; that is not a
reason to edit it. Return-to-sender spans stay active until their return message
ends.
The final report with default `require_edge_padding=True` also requires
`native.arrow_attachment` (raw-geometry endpoint edges, see Activation and
control flow), `native.caption_wrap` (fragmented caption wrapping, see Text
and lifeline geometry), `native.resource_wrap` (legal resource wrapping; it
needs structured `message_resources`), `native.message_resource` (resource
content presence), `native.message_sequence` (current-Mermaid conversion
consistency), `native.semantic_baseline` (ordered business semantics against the
frozen baseline) and `native.frame_scope` (local business frame range). These
are independent gates and never substitute for one another. None of these raw
rules is an online SVG measurement.
In this native whiteboard workflow, when a long activation obscures a cross-lane
message, split that activation in the Mermaid into separate spans around the
intervening exchange, keep the logical processing window and balanced pairs,
freshly convert, then normalize again. Never use the normalizer to mask a structural defect: missing activation,
endpoint outside its own bar, wrong span, cross-lane occlusion or any text
collision other than a caption on its own connector still blocks delivery.
The full online sequence is defined in
[online-whiteboard](online-whiteboard.md).

### Nested control frames

whiteboard-cli 0.2.13 exports Mermaid nested `alt`/`loop`/`opt` frames as
separate top-level single-column tables with no `parent_id`. After activation
normalization and visual-style unification, run the shared helper as
`node <skill-root>/scripts/widen-frames.mjs <source.mmd>
<diagram.normalized.json> <diagram.widened.json>`. It is not a global
lifeline-span widener: every control frame covers only the business lifelines
that control logic actually involves. The source Mermaid is required; without
it the helper refuses rather than inferring structure from the raw JSON alone.
Keep the original conversion and the normalized draft untouched and write the
widened candidate to a new third path; never overwrite an input, reuse an
existing output or feed a previously widened file back in. Retry from a fresh
conversion of the same Mermaid.

**Direct participants.** A frame's direct participants are the deduplicated
sender and receiver endpoints of all real messages that belong to that control
frame in the Mermaid control tree. A self-call has one participant. Activation
bars, messages outside the frame, connectors that cross it, declared
participants or text inside a label never add a participant; do not parse
labels to guess roles. Record each frame's `frame_participant_ids`,
`direct_message_ids`, `child_ids` and `range_source` (`messages`, `children`,
`messages+children`) for independent acceptance. Participants keep the global
entry-leftmost, first-access order; never reorder them to avoid a collision.

**Range calculation.** A leaf frame's range comes from the actual left/right
bounds of its direct participants' lifelines (and only edges proven necessary
by the same-version real raw/SVG fixture; a label box is not presumed to be
included). It keeps `FRAME_SIDE_INSET = 24` px on each side; for a leaf
(innermost) frame the left edge stays clamped to `max(0, left - 24)`. A parent is the union
of its own direct participants, every directly nested child's computed range,
and the participants of all branches of that control logic, then at least
`FRAME_NEST_INSET = 16` px outward on both sides, computed inside out. Siblings
may share a width, but a parent and a direct child never share a left or right
border. Outer frames may have negative `x` because Feishu board nodes allow
it. Compute from this business range only: an originally wider frame must be
allowed to shrink, and no union with the old frame or with global bounds is
kept. Do not keep irrelevant lifelines because they are declared, activated or
crossed by a connector.

**Structure and stop conditions.** whiteboard-cli 0.2.13 emits no `parent_id`,
so the helper correlates frames with the Mermaid control tree and its
block/branch IDs. Strict vertical containment (`y` through `y + sum(row_sizes)`)
is only a consistency check; vertical overlap alone never proves parentage,
because an `alt` arm and its `else` arm are siblings, not nested. Reject
identical or partially overlapping ranges, structure inconsistent with Mermaid,
or ambiguous mapping. Stop without writing a candidate when an `opt`/`loop` (or
another frame) has no binding message and no child: an unprovable business
scope must not be hidden by a global range, and no message may be fabricated.
A legitimate empty `alt` branch with no business message is preserved; do not
delete it or add a placeholder, and compute the parent from its real remaining
branches. An unsupported control structure (including `par`, which this helper
does not claim to support) stops with an explicit error; it is never treated as
supported or as an uncertain success.

**Mutated fields.** The helper sets `node.x`, `node.width`,
`table.meta.col_sizes[0]` and `table.meta.row_sizes[0] = max(old, 56)`; the
title-row minimum of 56 px is layout only and never proves readability. Other
rows, row/column counts, `cells`, styles, `y`, `node.height` (normally 0;
vertical geometry lives in `row_sizes`), lifelines, normalized activations and
messages stay unchanged. Its summary keeps global `lifeline_left_px` / right as
diagnosis only, never as frame bounds. It accepts only the supported fresh
top-level single-column table fragments; invalid values, a missing title, a
non-top-level lifeline, a frame with a parent, a missing source Mermaid, an
input/output collision or an existing output exits non-zero without writing.

Then require the full native report with `unified_style=True` to pass,
including `native.frame_nesting` (strict parent/child borders),
`native.frame_scope` (this local business range, re-derived independently from
the declared participants, not trusted from the helper summary),
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`,
`native.semantic_baseline` and `native.business_language`. A raw or widened
report with overlapping nested frame borders or code-level labels must fail.
After the authorized write, verify the actual target's frame geometry and text
again; the helper itself does not render or measure online content. An online
control title/condition rendered one character per line is an independent real
text-geometry defect; see [online-whiteboard](online-whiteboard.md) for the
minimum reproduction and stop rule.

```mermaid
sequenceDiagram
    autonumber
    actor C as 业务调用方
    participant S as 业务服务
    participant D as 数据库
    activate C
    activate S
    C->>S: 提交请求
    activate D
    S->>D: 查询 <resource>（<description>）<action>
    D-->>S: 返回查询结果
    deactivate D
    S-->>C: 返回业务结果
    deactivate S
    deactivate C
```

## Acceptance

All domain document gates use the shared `toolkit.core.sequence.validate_sequence`
validator. Generators follow its participant and activation contract; domain
checks additionally bind messages and roles to their evidence and may add
domain-specific lifeline, no-note and business-copy gates.
Missing activation on any declared participant (including an actor), a message
whose sender or receiver is not active, unknown participants, unbalanced spans
or invalid control boundaries block delivery. Acceptance must also check
lifeline granularity and message resource naming:

- every lifeline is one of the allowed boundary categories for that domain;
  a resource, execution unit or code-level construct used as a lifeline fails;
- one boundary has one lifeline: a boundary and its internal resource are not
  two lifelines, and one boundary is not split into one lifeline per resource;
- every message that interacts with a technical boundary names the concrete
  resource at that boundary's own resource level, its human-readable
  description and the action on that message itself; a generic action, a
  resource name in the lifeline label, a note, a legend or another message does
  not substitute;
- a missing or unproved boundary identity or concrete resource is recorded as
  unresolved and blocks the affected delivery; it is never filled with an
  invented name, a generic word or an extra lifeline to pass a gate.

Run the owning domain's existing verification and report actual render status.
A missing renderer is `not_run`; an available renderer failing blocks delivery.
Before source-derived publication, check activation span coverage, endpoint
ownership (both message ends on their own participant's activation bar),
cross-lane activation occlusion, first/last 20-unit edge padding after the
shared normalization, minimum 40-unit height for covering activations, and text
crossings with activations, lifelines and connectors other than the unified
style's caption on its own connector. The versioned native
validator is wired through
[online-whiteboard](online-whiteboard.md); native structure checks and actual
preview text geometry remain separate gates.

Consuming these conventions does not change the domain CLI, project scope,
version file, lock or asset ownership, and grants no cross-domain write authority.

## Type preservation and alternative expressions

Requested diagram type is part of the delivery contract. Reflowing, wrapping,
spacing, reducing a same-type diagram or changing display wording is a layout
repair only when it keeps the sequence diagram type and its evidenced message
semantics. Removing an evidenced business step, return, branch, lock, external
call or failure handling is not a layout repair; the user explicitly requesting
such a reduction is a new requirement change, recorded with the removed
semantics, reason and confirmation. Re-expressing the interactions as swimlane
cards, state flows or a node flowchart changes the delivery type: it is not an
equivalent layout of a sequence diagram, must have an explicit user choice for
that type and its own delivery record, and never inherits or completes the
original sequence goal. Every consumer of this contract must apply the same
type lock and stop on failed or unavailable online verification; no domain adds
an exception. Shared reference copies are generated by
`scripts/sync_sequence_conventions.py`.

## Semantic baseline and delivery gates

The baseline for preservation is the frozen business model or accepted Mermaid
from which the publication is derived, never an old online board. Its ordered
semantic digest covers message identity (`step_id`), order, sender/receiver,
direction and kind; control block and branch IDs, nesting and labels; participant
first-visit order; resource bindings; and activation coverage and meaning.
`<br/>`, legal spacing, colors and equivalent legal activation spelling do not
change the digest. Deleting or merging a message or branch, deleting a return,
changing a condition, turning an asynchronous step into a synchronous one, or
reordering evidenced causality must fail `native.semantic_baseline` (and
`document.semantic_baseline` for the generated Mermaid) with the reduced,
reordered or deleted identities reported. Identity is the step ID, control or
branch ID and its evidence ownership, not "the Nth message". Changing only
display labels of lifelines while preserving the same business interaction may
be compared by step ID and semantic endpoint roles, not by display aliases.

`native.participants`, `native.message_sequence` and `native.control_frames` are
consistency checks between the current Mermaid and the current native raw; they
do not prove the baseline was preserved. `native.message_resource` checks
resource content presence, `native.resource_wrap` checks legal visual line
distribution, and `native.semantic_baseline` checks ordered business semantics.
None substitutes for another. The semantic baseline is carried as
`semantic_baseline_digest` and `semantic_preserved`, with
`native.semantic_baseline` and `document.semantic_baseline` in their reports.
A new publication (local delivery or online release) without a baseline digest
stops. Historical reports without one are readable only as
`not_recorded`/未提供 legacy; they never inherit `semantic_preserved=true` and
are never rewritten. If the user explicitly asks to remove business scope, that
is a new requirement baseline with the deletion, reason and confirmation
recorded separately.

Report these fields separately and never collapse them: `semantic_baseline_digest`,
`semantic_preserved`, `frame_scope`, `resource_wrap`, `online_structure`,
`online_geometry`, `online_text_geometry`, `converter_defects` (with
`platform_normalizations` when the platform reports a separate normalization).
Within the native report keep `native.frame_nesting`, `native.frame_scope`,
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`
and `native.caption_wrap` distinct. A missing required item (`not_recorded` or
`not_run`) cannot yield `accepted`, `original_goal_complete=true` or
`independent_delivery_accepted=true`; a missing renderer or measurement is
`not_run`, never a pass.

### External converter and platform defects

A control frame's `alt` / `opt` / `loop` title and condition laid out one
character per line in the real online SVG is an independent SVG text-geometry
defect. A `collisions=0` count, `table.meta.style` being correct, or a
successful raw write does not make that title readable. Verify it with a minimum
raw→SVG reproduction at fixed `whiteboard-cli` 0.2.13 in three arms: the original
conversion; only the frame width/title-row height adjusted; and the complete
existing normalization chain with those adjustments. Retain the raw,
normalized and widened raw, final SVG and measured cell/text boxes. Until the
experiment confirms the cause, never hand-fill a control-fragment cell `x` /
`width` or text box; never rename `alt`, shorten the condition, or move it to
another message to hide the symptom. If the cause is the external converter or
platform export, report `online_text_geometry=failed` or `not_run`, keep delivery
incomplete, and file the minimal reproduction upstream. Only a minimal-
reproduction-proven deterministic repair inside the source-generated chain may
be implemented; never edit the tool binary, native nodes by hand, or write an
SVG back. A platform clearing `combined_fragment.style` while `table.meta.style`
stays correct is recorded as an independent server-normalization blocker; it
does not override any other failed gate, and `accepted-server-normalized` never
means the other gates passed. Do not invent CLI commands or claim real online
evidence that was not collected.
