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

`verify --project <root> --run-id <id>` re-reads unchanged sources and frozen requirements, re-resolves every cited anchor against the recorded committed snapshot, rebuilds the document bundle deterministically from the frozen facts and compares normalized digests. It never calls the host again for a fresh semantic interpretation. Reproducibility proves deterministic reconstruction from the frozen facts plus anchor resolution; it does not prove absolute correctness of business meaning.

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

## Certification scope

A delivery report must show these scopes separately; none substitutes for another:

- local facts, evidence, order and structure validation;
- local real rendering and geometry acceptance;
- the platform's actually saved native structure and bindings;
- the platform's actual readability, connectors and delivery-type acceptance;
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
