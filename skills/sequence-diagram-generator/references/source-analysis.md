# Source analysis

Run `devflow sequence-diagram-generator init --project <absolute-root>`, then `discover --project <root> --intent implementation --entry <name>` for each declared unit. Use `--intent proposal` with one requirement input or `--intent description` with one description input; those paths select input segments and never masquerade as source symbols. Check the declared scope with `check --project <root> --run-id <id> --stage entries --full`.

The Skill's `example/` keeps only the revision-zero baseline at `example/docs/sequence-diagram/sequence-diagram-generator-version.json`. The minimal amount-decision source project and its requirement proposal live in the test tree at `src/test/sequence_diagram_generator/example/amount_decision/` (`app.py` and `requirements.md`). Copy those inputs to an isolated workspace, commit them as the source snapshot, then run init, discover and prepare there. Neither the Skill-side baseline nor any practice run contains host execution or online publication records, and neither is acceptance evidence.

## Who analyses the source

The CLI records the committed snapshot and the declared entries, then hands each declared entry to a native child agent. The child agent identifies the language itself, chooses the analysis depth, and returns the analysis facts: symbols, evidence anchors, call contexts, control nodes, flow steps, external operations and the structured sequence tree. Nothing in the CLI knows a language, a framework or a grammar; no adapter capability list exists to inspect, and no local parser result can be requested.

Declared entry names are free text. The CLI never resolves them against a symbol table, so the child must report a fact whose `scope.entry_id` equals the declared name, and must report anything it could not establish as `evidence_queries` instead of guessing. An unresolvable entry is a stop condition, not a licence to substitute a similar symbol.

## Evidence rules

Use the committed source snapshot and full commit SHA frozen at discover for source facts. Staged and unstaged changes, local deletions and untracked files are diagnostic only. For an explicitly associated QA workspace, use its validated service target and check that the standalone CLI can bind that commit before proceeding. Without a QA association, use this domain's normal snapshot selection. Requirement and description text stays a separate evidence type.

Every fact carries evidence. The gate that replaces the removed deterministic analysis is anchor resolution: each cited anchor (`line:N` or `line:N-M`) must fall inside the recorded committed snapshot of the cited path, the evidence text must be non-blank, and steps, controls, exits and external operations must bind non-empty evidence IDs from their own entry's `scope.evidence` with `origin=code`. Exits inherit their control's evidence. Labels may only cite resolved evidence bound to their own target, including participant symbol bindings. A missing ID, a reference from another entry, an unresolvable anchor or an input segment substituted for code evidence blocks the unit.

Because the analysis is agent-led, the CLI cannot prove semantic completeness. Coverage means the exits, steps and controls the child actually established inside the declared scope; it never proves every input, loop count or scheduling interleaving. Boundaries the child did not establish must be reported as explicit gaps with a stated basis, and an unresolved critical gap blocks the affected unit. Do not present a name, a framework convention or an unobserved completion as a fact.

Call instances have distinct contexts, even when they reference the same evidence. Recursion stays an explicit boundary. Frozen source ordering records bind each control arm's label and ordered step/control IDs separately from the document tree. Reordering complete IDs, relabeling an exit, continuing after all nested paths terminate, or citing another target's evidence fails delivery. Labels and requirement links must cite proofs belonging to their actual targets.

Return business labels, not raw source symbols, for every visible participant,
step, control block and branch/exit label. `BusinessLabel` entries bind
`target_id`, the visible business wording, `evidence_ids` belonging to that
target, and an explanation; labels for control exits use the exit IDs. Name a
participant by its interaction boundary (see
[diagram-conventions](diagram-conventions.md)); a boundary is one lifeline, and
a resource inside it, an execution unit or a code-level construct is not a
lifeline. Put the concrete resource name, its human-readable description and
the evidenced action on the message that actually interacts with the technical
boundary, not on the lifeline label, a note or another message; keep a complete
HTTP method plus path when the interaction is an HTTP contract, without
abbreviating or truncating it. Resource names, descriptions and actions must
come from evidence; when the boundary identity or the concrete resource is not
proved, record the gap and block the affected unit instead of guessing a name
or substituting a generic word. Do not put class names, method names, exception
classes, framework APIs or code expressions into a visible label; the host
handoff and the native/document gates reject them.

Semantics that once came from narrow parser support are no longer asserted: persistence statements, await/join relationships, event listeners, channel producers and thread joins are only shown when the child cites evidence that establishes them. Unknown calls affecting outcomes block; incomplete exception origins, dynamic dispatch and unobserved concurrency remain explicit gaps. A run reads only the committed source snapshot and full commit SHA frozen at discover; later commits in the business repository neither invalidate the in-flight run nor change its target. A new commit requires a new discover/run.

## Semantic baseline and preservation

The frozen business model (or the accepted Mermaid derived from it) is the
publication's semantic baseline. It is never an old online board. The child
must supply stable identity and evidence ownership for every ordered unit, not
only counts: `FlowStep.step_id` for messages with their order, sender/receiver,
direction and kind (request, return, notify, async and so on); control block
and branch IDs with their kind, nesting and labels; participant first-visit
order; structured resource bindings; and activation coverage semantics. A
condition is part of the evidenced control label: do not drop, merge or rewrite
it to make a frame fit. An asynchronous step must not become synchronous; a
proven causal order must not be swapped to reduce collisions.

Keep the complete evidenced business interaction: never delete or merge a
return, lock, external call, retry, failure branch or other proven step to make
layout, activation, geometry or structure gates pass. If the user explicitly
requests a smaller business scope, record it as a new requirement (which
semantics were removed, why and the confirmation), not as a layout repair and
not as the old baseline's completion. `<br/>`, legal spacing, color and
equivalent legal activation spelling may change the rendering without changing
the baseline digest; changing semantic direction, order or kind cannot.
Report it as `semantic_baseline_digest` / `semantic_preserved`, with
`document.semantic_baseline` and `native.semantic_baseline` separate from
`native.message_sequence`, `native.participants` and `native.control_frames`
(those only prove current-Mermaid consistency). A new publication without a
baseline stops; old receipts without one stay `not_recorded`/未提供 and never
inherit `semantic_preserved=true`.

Analyse the participant order from the displayed message order, including
control arms and loops, with the declared entry leftmost. Alphabetical ordering
is never access order. A declared participant that no message references must
carry an explicit evidence-backed first-access/position basis; when the order
cannot be derived, stop rather than guessing or applying a sort fallback. The
same rule governs the generated documents and the Feishu/native-board lanes.

For resource-bearing messages, record `receiver_resource` (`resource_id`,
`description`, `action`, `evidence_ids`) on the `FlowStep` itself. These
structured records are the acceptance input; a caption label, note or legend is
not. `resource_id` is the exact concrete resource identity (complete short
names, table/topic names, URLs and HTTP contracts as evidenced), not a shortened
display name. Descriptions and actions must be real evidence-backed business
wording and stay bound to their own message. The complete HTTP method and path,
query parameters and `{placeholder}` tokens are interface contract, never code
noise to rewrite away; do not invent a path or parameter. If the resource
identity cannot be proved, record the gap and stop.

On conversion toward an online board, legal line breaks for a single over-budget
resource identifier may follow only existing `_`, `.`, `/`, `:` or `-`
separators (separator kept on the previous line; joined lines must equal
`resource_id` exactly) and URLs only at complete `/` segment or whole query
parameter boundaries. If a whole segment cannot fit any legal layout, stop the
layout delivery with the diagnostic instead of truncating, rewording meaning
away or deleting the message. A wording change is allowed only when evidence
and business meaning are unchanged and no resource or HTTP contract is lost.

## Run lifecycle

`discover` freezes the committed source snapshot and its full commit SHA; `prepare` freezes the declared scope, that snapshot's fingerprint and the requirement snapshot. Every later stage rechecks the same frozen commit and fingerprint; business repository commits after discover do not block prepare/collect/verify/accept or change the target. New commits are handled by a new discover/run, and `accept` writes the frozen SHA as the baseline `source_commit`. Collect assembles the returned facts into the run's flow model, resolves every anchor, validates the tree, renders the diagrams and only then records business assets. `verify` re-resolves the frozen anchors against the frozen commit and re-derives the document bundle from the frozen facts; it never asks the host for a fresh interpretation.
