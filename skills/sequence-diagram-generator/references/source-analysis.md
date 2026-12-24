# Source analysis

Run `devflow sequence-diagram-generator init --project <absolute-root>`, then `discover --project <root> --intent implementation --entry <name>` for each declared unit. Use `--intent proposal` with one requirement input or `--intent description` with one description input; those paths select input segments and never masquerade as source symbols. Check the declared scope with `check --project <root> --run-id <id> --stage entries --full`.

The Skill's `example/` keeps only the revision-zero baseline at `example/docs/sequence-diagram/sequence-diagram-generator-version.json`. The minimal amount-decision source project and its requirement proposal live in the test tree at `src/test/sequence_diagram_generator/example/amount_decision/` (`app.py` and `requirements.md`). Copy those inputs to an isolated workspace, commit them as the source snapshot, then run init, discover and prepare there. Neither the Skill-side baseline nor any practice run contains host execution or online publication records, and neither is acceptance evidence.

## Who analyses the source

The CLI records the committed snapshot and the declared entries, then hands each declared entry to a native child agent. The child agent identifies the language itself, chooses the analysis depth, and returns the analysis facts: symbols, evidence anchors, call contexts, control nodes, flow steps, external operations and the structured sequence tree. Nothing in the CLI knows a language, a framework or a grammar; no adapter capability list exists to inspect, and no local parser result can be requested.

Declared entry names are free text. The CLI never resolves them against a symbol table, so the child must report a fact whose `scope.entry_id` equals the declared name, and must report anything it could not establish as `evidence_queries` instead of guessing. An unresolvable entry is a stop condition, not a licence to substitute a similar symbol.

## Evidence rules

Use the fixed committed snapshot of the declared Git project for source facts. Staged and unstaged changes, local deletions and untracked files are diagnostic only. For an explicitly associated QA workspace, use its validated service target and check that the standalone CLI can bind that commit before proceeding. Without a QA association, use this domain's normal snapshot selection. Requirement and description text stays a separate evidence type.

Every fact carries evidence. The gate that replaces the removed deterministic analysis is anchor resolution: each cited anchor (`line:N` or `line:N-M`) must fall inside the recorded committed snapshot of the cited path, the evidence text must be non-blank, and steps, controls, exits and external operations must bind non-empty evidence IDs from their own entry's `scope.evidence` with `origin=code`. Exits inherit their control's evidence. Labels may only cite resolved evidence bound to their own target, including participant symbol bindings. A missing ID, a reference from another entry, an unresolvable anchor or an input segment substituted for code evidence blocks the unit.

Because the analysis is agent-led, the CLI cannot prove semantic completeness. Coverage means the exits, steps and controls the child actually established inside the declared scope; it never proves every input, loop count or scheduling interleaving. Boundaries the child did not establish must be reported as explicit gaps with a stated basis, and an unresolved critical gap blocks the affected unit. Do not present a name, a framework convention or an unobserved completion as a fact.

Call instances have distinct contexts, even when they reference the same evidence. Recursion stays an explicit boundary. Frozen source ordering records bind each control arm's label and ordered step/control IDs separately from the document tree. Reordering complete IDs, relabeling an exit, continuing after all nested paths terminate, or citing another target's evidence fails delivery. Labels and requirement links must cite proofs belonging to their actual targets.

Return business labels, not raw source symbols, for every visible participant,
step, control block and branch/exit label. `BusinessLabel` entries bind
`target_id`, the visible business wording, `evidence_ids` belonging to that
target, and an explanation; labels for control exits use the exit IDs. Write the
business role or system for a participant, the real business table name and its
Chinese description for a data object, and the evidenced business action for a
message. Keep a complete HTTP method plus path when the interaction is an HTTP
contract; it must not be abbreviated or truncated. Do not put class names,
method names, exception classes, framework APIs or code expressions into a
visible label; the host handoff and the native/document gates reject them.

Semantics that once came from narrow parser support are no longer asserted: persistence statements, await/join relationships, event listeners, channel producers and thread joins are only shown when the child cites evidence that establishes them. Unknown calls affecting outcomes block; incomplete exception origins, dynamic dispatch and unobserved concurrency remain explicit gaps. Source changes require discover in a new run.

## Run lifecycle

`prepare` freezes the declared scope, the committed snapshot fingerprint and the frozen requirement snapshot; none of them can change afterwards, and a changed source requires a new run. Collect assembles the returned facts into the run's flow model, resolves every anchor, validates the tree, renders the diagrams and only then records business assets. `verify` re-resolves the frozen anchors against the committed snapshot and re-derives the document bundle from the frozen facts; it never asks the host for a fresh interpretation.
