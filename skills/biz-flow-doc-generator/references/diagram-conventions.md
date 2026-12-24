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
from activation. Services, middleware, databases, storage, external technical
dependencies and executors keep `participant` declarations and use activation
for their evidenced processing spans. Every message must have both its sender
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
native-board lanes; never sort lifelines alphabetically by name or alias.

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
Structured roles are `actor`, `caller`, `service`, `middleware`, `database`,
`storage`, `external` (technical dependency) and `executor`. Conflicting roles for
one identity fail. Source steps freeze sender_role/receiver_role; proposal steps
supply those roles with the same requirement/source evidence as the step.

### Lifeline selection and granularity

A lifeline is an interaction-level entity, not a class, method or whole cluster.
Select a technical participant only when all of the following hold:

- **Addressable**: a stable identifier resolves to source, design or requirement
  evidence, such as a table name, topic, cache key, service name, pool name or
  job handler.
- **Interactive**: it sends or receives at least one evidenced message, or
  executes one evidenced operation. Background infrastructure is not a lifeline.
- **Bearing execution or state**: an activation is meaningful because the span
  holds execution time or data state.
- **Same abstraction level**: draw the layer where the interaction actually
  happens. Never place a database instance beside its tables, an MQ cluster
  beside its topic, or a JVM beside its thread pool.

Name a lifeline with its business label plus the technical identifier when the
domain needs both forms. Resource-level candidates by role:

| Role | Resource-level lifeline examples |
| --- | --- |
| `service` | business service, gateway/BFF, MQ consumer service, scheduled-job entry service, workflow or rule engine, ID/segment service, inference service |
| `middleware` | MQ topic/queue/partition, consumer group, dead-letter or delay queue, Redis cache key, distributed lock, rate-limit counter, config dataId, registry entry, ZooKeeper/Etcd node, Seata transaction coordinator, search index, CDC/binlog stream, WebSocket/SSE push channel, xxl-job scheduler |
| `database` | table, view/materialized view, shard/physical table, time-series/OLAP table, idempotency/deduplication table, sequence/segment table |
| `storage` | object-storage bucket or prefix (OSS/S3/MinIO), NAS share, FTP/SFTP directory |
| `external` | third-party HTTP API, SSO/OAuth center, SMS/mail/voice gateway, vendor push channel, carrier capability (USSD/IVR/billing/Northbound platform), CDN |
| `executor` | thread pool, asynchronous task chain, Quartz/Spring Scheduler job, xxl-job handler, batch job/step, data-sync job (DataX/Flink), compensation/retry task |

Do not create a lifeline for objects without an independent interaction
boundary: constants, enums, DTOs, utilities, AOP aspects, interceptors, ORM
executors, logging/metrics/tracing hooks, load balancers, DNS or connection
pools. Express local transactions and database locks as a note or frame. A
middleware product and one of its resources are not two lifelines; a topic, its
consumer group and the consuming service usually describe the same arrival, so
keep the layer where the message actually arrives. When in doubt, omit the
infrastructure lifeline and keep the evidenced interaction.

Each consuming domain may impose a narrower participant set or a stricter
representation rule. Those rules belong to that domain's own reference and
runtime gate; this shared contract does not promote a class, table, thread or
helper into a lifeline and does not choose a business identity for the agent.

## Text and lifeline geometry

Visible diagram text uses business language. Name participants by business role
or business system, and name data objects by their real business table names;
these business identities are allowed. Keep the complete HTTP method plus path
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
the same fact. Keep a resource name and its business description together: a
`table_name（中文说明）`, topic name or service identity with its parenthetical
stays on one line when the width allows; otherwise put the resource name alone
and keep `（中文说明）动作` on the next line, never splitting the name or the
parenthetical itself. When the resource identity alone exceeds the per-line
budget, wrap it at its own separators (`_`, `.`, `/`, `-`) instead of renaming,
truncating or abbreviating it. One message carries one semantic. A note that spans several
participants is allowed only when it applies to all of them; prefer
`Note right of` for long notes. A consuming domain may prohibit notes entirely;
the shared contract only defines their syntax and geometry when a domain allows
them.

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
line-arrow tip is 6; use `scripts/normalize-arrow-svg.mjs` on a separate copy
and the shared executable arrow gate to verify every direction. Do not use SVG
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
normalization and visual-style unification, run the shared
`scripts/widen-frames.mjs` helper. It infers nesting only from strict vertical
containment (`y` through `y + sum(row_sizes)`); identical or partially
overlapping frame ranges are rejected rather than guessed. The innermost frame
gets the lifeline range `[max(0, minLifeX - 24), maxLifeRight + 24]`; every
enclosing parent extends at least `FRAME_NEST_INSET = 16` px beyond each direct
child on both sides, computed from the inside out. Siblings may share a width,
but a parent and child never share a left or right border. Outer frames may
have negative `x` because Feishu board nodes allow it; only the innermost
target is clamped to canvas origin 0. Each frame still takes the union with its
original range and never shrinks; its title row is at least 56 px. Messages,
lifelines, labels, styles, `y`, `node.height` and normalized activation bars
remain unchanged. Then require the full native report with
`unified_style=True` to pass, including `native.frame_nesting` (strict
parent/child borders) and `native.business_language`. A raw or widened report
with overlapping nested frame borders, or with code-level labels, must fail.
After the authorized write, verify the actual target's frame geometry and text
again; the helper itself does not render or measure online content.

```mermaid
sequenceDiagram
    autonumber
    actor C as 业务调用方
    participant S as 业务服务
    participant D as 数据库
    activate C
    C->>S: 提交请求
    activate S
    S->>D: 查询业务数据
    activate D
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
or invalid control boundaries block delivery. Run the owning domain's existing
verification and report actual render status. A missing renderer is `not_run`;
an available renderer failing blocks delivery.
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
semantics. Re-expressing the interactions as swimlane cards, state flows or a
node flowchart changes the delivery type: it is not an equivalent layout of a
sequence diagram, must have an explicit user choice for that type and its own
delivery record, and never inherits or completes the original sequence goal.
Every consumer of this contract must apply the same type lock and stop on
failed or unavailable online verification; no domain adds an exception. Shared
reference copies are generated by `scripts/sync_sequence_conventions.py`.
