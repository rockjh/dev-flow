# Host handoff

Prepare returns the authoritative task-package path and digest with `handoff_state=tasks_prepared`, `host_capability=unknown` and `execution_evidence=not_started`. CLI cannot access session tools. Continue in the coordinating session: read `devflow schema sequence-diagram-generator.task-package`, `devflow schema sequence-diagram-generator.scope-analysis` and `devflow schema sequence-diagram-generator.host-submission`, then the package itself. Only protocol/schema 10 is supported; a run outside that contract must be prepared again. Recover an unfinished prior-version transaction with its matching runtime before upgrading; never synthesize missing evidence or rewrite history.

Each task binds run, declared entry names, requirement segments and an exclusive relative `result_path`. `source_project` and the full `source_commit` SHA identify the committed source frozen at discover; the package no longer carries frozen analysis facts because the child produces them. Read committed files with that recorded commit when further inspection is needed, never modified or untracked source. `handoff_root` is under the run in `~/.local/state/devflow/artifacts/sequence-diagram/runs/`; manifests and handoff files do not belong in the analyzed project's root. A code task returns one `ScopeAnalysis` per declared entry, including symbols, evidence, call contexts, control nodes, flow steps, external operations, the structured sequence tree, source ordering, the evidence control-flow graph and `boundaries`, plus host annotations; it may label facts, explain business meaning, map requirements and supply evidence-linked proposals, but it cannot invent facts without anchors, replace control edges, remove exits or downgrade a declared critical gap. Each `BoundaryDeclaration` names one allowed interaction boundary with its `alias`, `role`, `identity` and `evidence_ids`; one boundary is one lifeline, never a table, topic, key, thread or code construct. Each `FlowStep` addressing a resource boundary carries `receiver_resource` with `resource_id`, `description`, `action` and `evidence_ids`; proposal steps and `SemanticAnnotations.proposed_boundaries` use the same fields with requirement/source evidence. Missing or unbound declarations fail collection; they are not filled from display labels or generic resource names. A requirement task receives only the selected `segment_ids` and returns no code analysis; the full input snapshot stays frozen, while mapping and coverage account only for the selected subset. Every returned fact must cite an anchor that resolves in the recorded committed snapshot; unproven conclusions belong in `evidence_queries` and require a new run.

The returned facts must preserve the ordered semantic baseline, not just the
diagram's structure: stable `FlowStep.step_id` identities with order,
sender/receiver, direction and kind (request/return/notify/async); control block
and branch IDs with kind, nesting and evidenced labels; participant first-visit
order; resource bindings; and activation coverage semantics. A native child
must not drop, merge or reorder proven messages, returns, branches, locks,
external calls or failure paths, turn an asynchronous step synchronous, or
change a condition to make layout or geometry pass. If the user explicitly asks
to reduce business scope, record that as a new requirement with removed
semantics, reason and confirmation; it is not layout repair. `<br/>`, legal
spacing, colors and equivalent legal activation spelling may differ without
changing the baseline digest. Report `semantic_baseline_digest` and
`semantic_preserved` plus `native.semantic_baseline` / `document.semantic_baseline`
separately from `native.message_sequence`, `native.participants` and
`native.control_frames`, which prove only current-Mermaid consistency. A new
publication without a baseline stops; old receipts without one stay
`not_recorded`/未提供 legacy and are never rewritten.

Participant order is derived from the displayed message order with the entry
leftmost, the same for generated documents and Feishu/native-board lanes through
one shared helper. A declared participant never referenced by a message needs an
explicit evidence-backed first-access/position basis; if order cannot be
derived, stop instead of alphabetical fallback. For `receiver_resource`, keep
the exact `resource_id`, a human-readable `description` and the `action`, all
evidence-linked and bound to their own message. These structured records, not
native caption labels, are the acceptance input for resource checks. Never
abbreviate, truncate, drop or elide a resource identity or the complete HTTP
method/path/query/placeholders: only a single identifier exceeding the line
budget may wrap after an existing `_`, `.`, `/`, `:` or `-` (separator at the
previous line end; joined lines equal `resource_id` exactly), and a URL only at
a complete `/` segment or whole query-parameter boundary. `RESOURCE_ID_SPLIT`
(even if whitespace-free joining reconstructs it), `RESOURCE_DESCRIPTION_SPLIT`,
`RESOURCE_ACTION_LOST` and `HTTP_CONTRACT_SPLIT` are failures; if no legal
layout fits, stop the layout delivery instead of changing business meaning.
Equivalent wording is allowed only with unchanged evidence and business meaning
and no lost resource/HTTP contract; otherwise return to source for a new
confirmed baseline.

Before native online acceptance, the host supplies structured `boundary_roles`
and each ordered `message_resources` record so `native.frame_scope`,
`native.resource_wrap`, `native.message_resource` and `native.semantic_baseline`
can be checked independently. `native.frame_nesting`, `native.frame_scope`,
`native.resource_wrap`, `native.message_resource`, `native.message_sequence`
and `native.caption_wrap` never replace one another. Control frames cover only
the business lifelines involved in their own control logic; never include all
declared lifelines, activation bars, outside messages, crossings or label text.
Keep delivery fields separate: `semantic_baseline_digest`, `semantic_preserved`,
`frame_scope`, `resource_wrap`, `online_structure`, `online_geometry`,
`online_text_geometry`, `converter_defects` (and `platform_normalizations` when
reported). A missing required item (`not_recorded`/`not_run`) cannot be
accepted, `original_goal_complete` or `independent_delivery_accepted`.

An `alt` / `opt` / `loop` title or condition laid out one character per line in
the real online SVG is an independent text-geometry defect: `collisions=0` does
not mean readable. Confirm with a minimum raw→SVG three-arm reproduction at
fixed whiteboard-cli 0.2.13 (original; only frame width/title row height
adjusted; full existing normalization with those adjustments). Until confirmed,
never hand-fill a control fragment cell `x` / `width` or text box, rename `alt`,
shorten the condition, or move it onto another message. While root cause is
unconfirmed or the external defect unfixed, report
`online_text_geometry=failed` or `not_run` and keep delivery incomplete. A
platform clearing `combined_fragment.style` while `table.meta.style` stays
correct is a separate server-normalization fact/blocker; it never masks another
gate. Do not invent CLI commands or claim real online evidence that was not
collected; this repair's host handoff covers analysis/evidence only, not online
publication.

Native execution procedure:

1. Inspect actual session tools and constraints. No brand CLI, PATH or executor environment variable establishes session capability. Dispatch the first real task to validate startup. For example, a host exposing `collaboration.spawn_agent` expects a direct tool invocation; other hosts can expose different names or calling conventions. Python CLI never launches or impersonates these tools.
2. Pass the exact frozen task, package hash, result schema and exclusive output location to a native child. It must independently inspect source evidence and return HostTaskResult. Read-only restrictions cover source, business assets, version file and manifest. Only its own handoff directory is writable. Report `permission_enforcement` truthfully: `shared_workspace_instructions` is a prompt constraint, while `host_sandbox`, `worktree` and `staging_patch` require their actual protection. CLI rechecks the discover-frozen commit SHA and source fingerprint plus protected business asset hashes and the baseline digest; it does not compare worktree source/config hashes, so later business repository commits do not block the in-flight run.
3. Save the returned child ID and real tool/session references. Start at most 10 independent child tasks concurrently (the coordinating Agent is not counted), accounting for existing agents and any smaller host limit; wait or batch when full or when the tenth child is active. No nested agents to evade slots. “Running” and “idle” are different from failed and reclaimed. Do not turn a task failure into a startup capability error.
4. Wait using the host's actual wait/message/continuation tools. Task results bind `attempt`; each task gets one successful result and one successful receipt. Failed receipts retain `error`, their attempt, child and references, with an empty `result_hash`. Attempts start at 1, advance consecutively and stop at first success. Correct formatting within the same frozen inputs; do not invent a missing business conclusion. The run reads only the committed source snapshot and full commit SHA frozen at discover; later commits in the business repository neither invalidate the in-flight run nor change its target, and new commits require a new discover/run. Changed facts require a new run.
5. Convert the returned results without changing their conclusions. Use `time_source=host` only for actual host lifecycle times; `coordinator_observed` identifies the main agent's observations. Empty times with `unavailable` are valid. `reclaim_state=unsupported|not_observed` requires empty `reclaimed_at`; `reclaimed` requires an actual returned release record, time and tool reference. A completed task is not proof that its child was closed.
6. `mode=native` is independent of parallelism. One slot, one task, dependencies or quick completion can yield valid native sequential execution. Coordinator dispatch/receipt times alone do not prove overlap. For `parallel=true`, use actual host start/end intervals or `active_observations`: an actual status snapshot observing at least two distinct launched task owners running together, with `observed_at`, `active_task_ids`, corresponding `active_attempts` and `active_child_agent_ids`, `tool_reference` and `time_source`. Bind the actual attempts, including failed, interrupted or timed-out attempts and excluding startup failures. Check every available start/end bound against snapshots from the same time source; partial timestamps remain valid. A child cannot own overlapping host intervals across any started attempts. A failed attempt's snapshot cannot prove its retry overlapped. Never delay tasks to manufacture overlap. Count `completed_child_agents` from unique successful child IDs, including reused agents only once.
7. Collect, check, verify and accept. CLI validates task/run/input/result binding, attempts, exact coverage, unique child counts, declared observations, frozen facts and protected writes. `host-execution-report.json` records `record_origin=host-attested` and `trust_boundary=structure-and-consistency-only`: the main agent must match references against this session's actual tools. A valid JSON/UUID is no proof of real execution. Fixtures are explicitly marked and rejected by production handoff validation.

For a schema-based field conversion example, read [host-handoff-example](host-handoff-example.md). The example performs no spawning and is not a production receipt.

Serial mode requires `--execution-mode serial --execution-approval <existing-session-reference>`, task-bound explicit authorization, `degraded=true`, `parallel=false` and zero children. “Direct generation” alone does not authorize it. If native tools are missing, prohibited or unrecoverably fail to start, preserve that distinction and offer serial/stop once; reuse prior explicit authorization. The main agent must truly analyze the source. Static inventory copies are not analysis. A new serial run preserves diagnostics of any earlier native run; never rewrite prior native history as zero children.

Save the complete redacted submission under the state run and use `collect --project <root> --run-id <id> --results <absolute-file>`. Rejected submissions and collection errors preserve prepared state for correction, without writing business assets or advancing the baseline. Valid explicit failed attempts bound to this run/package/task remain immutable on later collections, including after a domain-gate failure; retain them and increment the retry attempt. Foreign or invalid failure records cannot establish this history. Conflicting retry submissions remain as `attempt-history-conflict-*.json` diagnostics and cannot replace earlier failure evidence. A different submission after collection requires a new run; an identical one is idempotent while inputs remain current. Report preparation, actual child execution, collection and domain acceptance separately, and include the execution report, manifest and session references. Missing required tasks or domain failures prevent an overall success claim.
