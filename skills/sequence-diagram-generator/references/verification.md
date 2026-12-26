# Verification

`check --project <root> --run-id <id> [--stage entries] [--full]` is strictly read-only. Full reports are returned through the core envelope; check does not write a report or change verification counters. `--stage entries` reports the declared scope recorded at discover.

Collect validates identities, evidence, anchor resolution, requirement mapping, model coverage and the structured sequence tree. Mermaid and matrix come from the same tree. Control exits, call contexts and dependencies must agree. Complete IDs do not justify reordered actions, wrong branches, cleanup loss, actions after termination or dispatch portrayed as completion. Declared gaps are independent of diagram coverage and block their affected units when critical.

Visible labels must be business language. Class names, method names, exception
classes, framework APIs and code expressions block delivery; business roles,
business systems, business table names and the complete HTTP method plus path
(for example `POST /v0/admin/esim/sim-operate-sync-records/{businessNo}/retry`)
are allowed and must not be abbreviated or truncated. The host supplies
evidence-linked business labels for every visible step, control block,
branch/exit label and participant symbol. `document.business_language` checks
the generated Mermaid, `native.business_language` checks the native board and
the host handoff rejects code-level labels. A long path wraps only at semantic
boundaries with `<br/>`. The automated check catches high-confidence code
identifiers and expressions; the agent must still verify that the wording
expresses the evidenced business action rather than a line-by-line translation.

Lifeline order is part of the diagram contract: the entry or initiating participant is leftmost, and every other lifeline follows in first-access order from top-to-bottom displayed messages, including control arms. Alphabetical sorting by name or alias is not access order and must be corrected before delivery.
The same shared ordering helper serves the generated documents and the
Feishu/native-board lanes. A declared participant that no message references
must have an explicit evidence-backed first-access/position basis; when the
order cannot be derived, stop instead of applying alphabetical or arbitrary
fallback order.

Lifeline granularity and message resource naming are part of the shared acceptance scope (see [diagram-conventions](diagram-conventions.md)):

- every lifeline is an allowed interaction boundary category for the domain;
  a resource, execution unit or code-level construct drawn as a lifeline is a
  defect, and one boundary is one lifeline — never a boundary beside its own
  resource, and never one lifeline per resource of the same boundary;
- every message that interacts with a technical boundary names the concrete
  resource at that boundary's own resource level, a human-readable description
  of that resource and the action on that message itself; a generic action, or
  a resource name that appears only in the lifeline label, a note, a control
  frame, a legend, a matrix row or another message, does not pass;
- boundary identity, resource name, description and action are all bound to
  evidence. Missing or unproved evidence is recorded as unresolved and blocks
  the affected delivery; it is never treated as a pass, an invented name or a
  substitute generic word.

`ScopeAnalysis.boundaries` declares each lifeline boundary's alias, role,
identity and code evidence; each `FlowStep` carries a `receiver_resource` on a
message that addresses a resource boundary. `model.lifeline_boundary`,
`document.lifeline_boundary`, `model.message_resource` and
`document.message_resource` check these structured declarations for allowed
categories, coverage, evidence and completeness. `native.lifeline_boundary` and
`native.message_resource` apply the same structured check to the native report
when `boundary_roles` and `message_resources` are supplied. These gates verify
structure and consistency only; whether a claimed boundary or resource is real
still requires evidence review. Missing declarations fail instead of passing by
default; historical runs are not rewritten.

`verify --project <root> --run-id <id>` re-reads only the committed source snapshot frozen at discover (its full commit SHA and fingerprint) and the frozen requirements, re-resolves every cited anchor against that commit, rebuilds the document bundle deterministically from the frozen facts and compares normalized digests. Later commits in the business repository neither invalidate the in-flight run nor change its target; new commits require a new discover/run, and accept records the frozen SHA as the baseline `source_commit`. Verify never calls the host again for a fresh semantic interpretation. Reproducibility proves deterministic reconstruction from the frozen facts plus anchor resolution; it does not prove absolute correctness of business meaning.

For a native Feishu sequence board, the final
`native_sequence_report(..., unified_style=True)` gate (default
`require_edge_padding=True`) also requires `native.arrow_attachment`,
`native.caption_wrap`, `native.frame_nesting`, `native.frame_scope`,
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`
and `native.semantic_baseline`; the raw structure check with
`require_edge_padding=False` is a converter-structure check only and cannot
replace the final gate. `native.arrow_attachment` checks raw geometry: every
message endpoint must sit on the legal edge of its activation bar, not its
center. A self-call's native rounded path ending at the bar's right edge `x1`
is valid. When `activate receiver` follows the triggering message,
whiteboard-cli 0.2.13 draws the tip at the receiver's new bar center (bar width
30, tip 15 px inside) and the fill hides it; fix the Mermaid source with
pre-activation (`activate receiver` before the triggering message) or inline
activation such as `A->>+B: caption`. Never edit raw JSON endpoints or write
SVG back. `native.caption_wrap` rejects fragmented message-caption wrapping:
three or more lines with any line of display width at most 2 (an orphan
character or punctuation), or four or more lines whose widest line is at most
12 display units; CJK full-width characters count as 2
(`toolkit.core.sequence.display_width`). `native.message_sequence` compares
text after removing `<br/>` and whitespace, so a passing structure report does
not mean the wrapping is acceptable. Fix it in the Mermaid source with
semantic `<br/>` breaks, never splitting identifiers, words or parenthetical
explanations; when a connector's midpoint meets a lifeline and leaves too
little column width, adjust participant order (still first-access order),
rearrange semantic breaks, or use an equivalent wording only when evidence and
business meaning are unchanged and no resource identity, action or HTTP
contract is lost. Wording that would change business meaning returns to source
for a new confirmed baseline; never delete a proven step to pass. Do not rely
on smaller fonts, turning wrap off or deleting breaks. Re-convert and rerun the
final native gate and actual SVG measurement after the change. These rules
check raw geometry or caption text statistics; none is online SVG acceptance.

`native.message_resource` checks that the structured resource content is
present, `native.resource_wrap` checks where it is wrapped, and
`native.message_sequence` checks conversion consistency. Structured
`message_resources` (the ordered `resource_id`, `description`, `action`) is
the acceptance input for resource checks; do not infer resources from native
caption labels. Complete short names, URLs, topics and table names stay on one
line. Only when one resource identifier alone exceeds the line budget may it
wrap after an existing `_`, `.`, `/`, `:` or `-` separator, with the separator
kept at the end of the previous line; trimming and joining the lines in order
must equal `resource_id` exactly. A break inside a word is
`RESOURCE_ID_SPLIT`, even when whitespace-free joining reconstructs the text.
Description and action stay present and ordered within their own message;
`RESOURCE_DESCRIPTION_SPLIT`, `RESOURCE_ACTION_LOST` and
`HTTP_CONTRACT_SPLIT` name the failures. Keep the complete HTTP method, path,
query parameters and `{placeholder}` tokens; a URL wraps only at a whole `/`
segment or whole query-parameter boundary, and if one complete segment cannot
fit in the shortest legal layout, stop the layout delivery. Never shorten,
reword, elide or use `...` to pass. Equivalent wording is allowed only when
evidence and business meaning are unchanged and no resource or HTTP contract
is lost; a change of business meaning needs a new source baseline and user
confirmation. The report names the message id, resource field, break sides
and reason. Missing structured input is not a pass.

Installed absolute-path mmdc is invoked directly without npx download or target npm scripts. `passed` means actual render success; `not_run` means missing renderer and may pass local structure acceptance with disclosure; `failed` blocks. Report code scope, source-section accounting, implementation consistency, anchor resolution, host-attested execution, render and acceptance separately.

Rendering alone does not prove text geometry. Before acceptance, write the final Markdown or a `[{"id": "...", "diagram": "..."}]` array under the run state directory and run the local `scripts/verify-layout.mjs <mmdc> <input> <state directory>`. It measures real browser text boxes against lifelines, activation bars, frames, arrows and other text. `passed=true` with one result per diagram is required; `collisions`, `text_overlaps`, `clipped_text` and `small_text` block. Missing Node or mmdc is `not_run` and must be reported as unverified geometry, never as a pass; an available inspector failure blocks. Keep the report and SVG evidence outside generated project assets.

For a native Feishu board normalized with `normalize_sequence_styles`, a
message caption intentionally sits on its own connector. Exclude only that
own-caption crossing from the online `text_crossings` count; crossings by
other text, another connector, a lifeline or an activation bar still block
delivery. Local Mermaid output keeps captions off the connector and remains
subject to the local inspector unchanged.

Message captions must use 14px regular dark text centered on their own
connector (`caption_position_type=0`, `caption_position=0.5`), not above the
line. `native.sequence_style` rejects a wrong position, size, weight, color or
alignment. The single intentional text/connector crossing is a caption on its
own connector; a caption overlapping another label, another connector, a
lifeline or an activation bar is still a defect. Nested `alt`/`loop`/`opt`
frames are checked by `native.frame_nesting`: a parent frame must strictly
enclose each nested child with no shared left or right border.
`native.frame_nesting` says nothing about business scope; `native.frame_scope`
independently verifies that each frame covers only the business lifelines its
control logic actually involves. Direct participants are the deduplicated
message sender/receiver endpoints bound inside that frame (a self-call is one
participant); activation bars, outside messages, crossing connectors,
declarations and label text never add a lifeline. Leaf range is the actual
participant lifelines' bounds plus `FRAME_SIDE_INSET = 24` per side with a
leaf left edge of `max(0, left - 24)`; a parent unions its own direct
participants, all its branches and every direct child's range, then extends at
least `FRAME_NEST_INSET = 16` per side, computed inside out. Outer frames may
have negative `x`; an originally wider frame is allowed to shrink. Parentage
comes from the Mermaid control tree and block/branch IDs, not vertical `y`
alone; an `alt`/`else` sibling is not a child. Stop when an `opt`/`loop` frame
has neither binding message nor child, or when a message cannot be bound,
structure is inconsistent or parentage is ambiguous. A legitimate empty `alt`
branch stays, with its parent computed from the real remaining branches. Never
fabricate a message or hide an unknown scope with a global range. The union
with old bounds and the "never shrinks" rule are gone. `scripts/widen-frames.mjs`
now takes `node <skill-root>/scripts/widen-frames.mjs <source.mmd>
<diagram.normalized.json> <diagram.widened.json>`, keeps the normalized draft,
refuses missing source Mermaid or overwriting an input/existing output, never
reuses a widened file, and reports per-frame `frame_participant_ids`,
`direct_message_ids`, `child_ids` and `range_source`. Its title row minimum
56 px and global lifeline bounds are layout/diagnosis only, never readability
or frame-scope proof. Unknown structures stop.

## Semantic baseline, external defects and report fields

The semantic baseline is the frozen business model or accepted Mermaid, never
an old online board. Its ordered digest covers message identity (`step_id`),
order, direction and kind; control nesting, block/branch IDs and labels;
participant first-visit order; resource bindings; and activation coverage
semantics. Legal `<br/>`, spacing, color and equivalent activation spelling do
not change the digest. Deleting or merging an evidenced message, return, branch,
lock, external call or failure path, changing a condition, making an
asynchronous step synchronous or changing evidenced causal order must fail
`native.semantic_baseline`/`document.semantic_baseline` and report the
reduced/reordered/deleted identities. `native.message_sequence`,
`native.participants` and `native.control_frames` prove only current-Mermaid
consistency, not completeness. A new publication needs
`semantic_baseline_digest` and `semantic_preserved`; missing baseline stops.
Old reports without them are legacy `not_recorded`/未提供 and never inherit
`semantic_preserved=true`. User-requested removal of business scope is a new
requirement with the deletion, reason and confirmation recorded separately.

An `alt`/`opt`/`loop` title or condition rendered one character per line in the
real online SVG is an independent text-geometry defect; `collisions=0` does not
mean readable. Confirm with a minimum raw→SVG three-arm reproduction at fixed
whiteboard-cli 0.2.13 (original; only frame width/title row adjusted; full
existing normalization with those adjustments). Until confirmed, never
hand-fill a control fragment cell `x`/`width` or text box, rename `alt`, shorten
a condition, or move it to another message to hide the symptom. While root
cause is unconfirmed or the external defect unfixed, report
`online_text_geometry=failed` or `not_run` and keep delivery incomplete. A
platform clearing `combined_fragment.style` while `table.meta.style` stays
correct is a separate normalization fact/blocker; `accepted-server-normalized`
never proves other gates. Do not invent CLI commands or claim online evidence
that was not collected.

For actual SVG acceptance, normalize only an independent copy of the read-back
SVG with `node scripts/normalize-arrow-svg.mjs <input.svg> <output.svg>`; never
write the normalized SVG back to the board. Feishu SVG read-back showing
refX=7 and solid tail gap=7 is the export baseline, and normalizing the copy
brings refX to 6 and the dash tail length in line with the supported tip. Use
`_line_arrow_problems(svg_text, raw_nodes)` on that copy to check every
message's arrow attachment and the dash tail. The gate rejects center
endpoints on non-self messages and requires the sender endpoint at the far
edge (`leftward` → `x0`, otherwise `x1`) and receiver endpoint at the near edge
(`leftward` → `x1`, otherwise `x0`). Self-calls are parsed as the converter's
native rounded path with the arrow tip at the right edge `x1`. This is a
separate read-back geometry check, not a substitute for the final native raw
gate or for online text-geometry measurement.

## Certification scope

A delivery report must show these scopes separately; none substitutes for another:

- local facts, evidence, order and structure validation;
- lifeline boundary categories, boundary granularity and message resource
  naming (concrete resource, description and action) checked against evidence,
  with missing evidence kept unresolved rather than passing;
- local real rendering and geometry acceptance;
- the platform's actually saved native structure and bindings;
- the platform's actual readability (including control-title/condition text
  geometry), connectors and delivery-type acceptance;
- the user's explicit choice of an alternate delivery type.

Do not collapse them into a single `accepted=true`. At minimum report whether the
delivered type matches the request, the local result (`local_structure`,
`local_render`, `local_geometry`) and the online result (`online_structure`,
`online_geometry`, `online_type`, `online_accepted`). `original_goal_complete`
is true only for an actually delivered sequence diagram consistent with all
scopes. `independent_delivery_accepted` may be true for a separately authorized
alternate type while the original sequence goal remains incomplete. Any missing
scope is `not_run`/not passed, never inferred from another scope. Reports are
data, not a new CLI command or exit code; the deprecated `online_verified`
field reports the saved protocol result and cannot stand for the original type.

Keep the new report fields separate: `semantic_baseline_digest`,
`semantic_preserved`, `frame_scope`, `resource_wrap`, `online_structure`,
`online_geometry`, `online_text_geometry`, `converter_defects` (plus
`platform_normalizations` for a separately observed normalization). Within the
native report keep `native.frame_nesting`, `native.frame_scope`,
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`
and `native.caption_wrap` as independent rule results; none substitutes for
another, and `native.semantic_baseline` is separate from all current-Mermaid
consistency checks. Missing any required field (`not_recorded`/`not_run`) means
no `accepted`, `original_goal_complete=true` or
`independent_delivery_accepted=true`. Historical data lacking these fields
stays readable as legacy/not_recorded and is not rewritten.
