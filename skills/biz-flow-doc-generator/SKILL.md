---
name: biz-flow-doc-generator
description: Inventory registered business entries, then collect source-backed sequence diagrams through native host sub-agents or explicitly authorized serial analysis, with reachable interaction coverage and independent review.
---

Use the installed `devflow` executable and route only through `devflow biz-flow`.
The document root depends on the mode:

- In a business project (single-repository mode, no QA workspace mapping) pass only
  `--project <业务项目根>` and omit `--service`. Markdown modules, the overview and
  the sole version file `biz-flow-doc-generator-version.json` live directly under
  `<业务项目根>/docs/biz-flow/` (for example
  `D:\code\<业务项目>\docs\biz-flow\`). Do not add a service-name subdirectory
  such as `docs/biz-flow/<service_id>/`. The business project is both the
  read-only source and the document root; `--commit` and an omitted `--commit`
  resolve against that project's own Git history.
- For the QA workspace workflow use `--project <测试仓根> --service <服务ID>` after
  checking that the installed CLI supports the binding. Read the business repository
  as a committed snapshot via the QA repository mapping. The business repository is
  read-only. Service Markdown lives under `docs/biz-flow/<service_id>/` in the QA
  workspace, and the sole workspace version file is
  `docs/biz-flow/biz-flow-doc-generator-version.json` with per-service entries.

Use the paths returned by the CLI
for preparation and review. Execution manifests live outside
the project under `~/.local/state/devflow/artifacts/biz-flow/`. The `skill_version`
is `6.11.0` (domain schema 12, host protocol 5.3, adapter 6.8.0). Preserve scope, locks,
ownership, redaction and source fingerprints.

This Skill is language- and framework-agnostic. Read the committed source in whatever
languages the project uses and explain behavior from that source; never assume
Java/Spring, Python, TypeScript, Go or any other runtime, and never require a
project to use a particular naming convention. Adapter facts are a machine-verified
floor, not the boundary of analysis: when the adapter cannot bind a call, branch or
storage object, explore the source yourself and resolve it with source-backed
evidence instead of narrowing the business flow to what the adapter saw.
The interaction evidence contract is independent of language, framework, build tool,
storage library and project naming. Do not extend adapters or require project code
changes to satisfy it.

Accepted business-flow Markdown is a business reading summary with embedded Mermaid
sequence diagrams. It keeps the entry trigger, function, a business-branch table and
an evidence-linked `sequenceDiagram` graph. The table lists only business branches;
technical validation, null/empty guards, parameter checks, lock contention and
infrastructure failures stay in the analysis layer and are never rendered. The
reading layer does not render input, result or failure prose above or below a
diagram: those structured fields remain internal evidence for gates and for the
business wording, not reader-facing sections. It must not depend on
external Draw.io files or a separate diagram generator: the delivered Markdown itself
contains the renderable Mermaid. Every entry uses `sequenceDiagram`, `autonumber` and
paired activation blocks for every declared participant, including the calling
actor. In biz-flow, an alias has at most one open activation window at a time:
never emit another `activate` while it is already active, and never put a bare
`deactivate` immediately before a new `activate` for the same alias with only
blank lines or evidence/interaction comments between. Such repeated or
fragmented windows fail validation with a line-addressed diagnosis; rendering
only collapses provably equivalent duplicates. Split an activation solely at an
independently evidenced processing boundary (a real message, control block or
subflow boundary), not for layout padding. Lifelines are the calling actor, each involved
microservice, source-proved external services, third-party middleware, the database
boundary and Kafka when the source proves it. Database messages must name the exact
table and the read/write action; Kafka messages must name the concrete topic. When a
generated biz-flow reading diagram starts with `activate` before its first actual
statement, `business_diagram` adds only the minimum number of fully transparent,
text-free outer `rect rgba(0, 0, 0, 0)` backgrounds and matching `end` lines
(with a `%% devflow:activation-headroom layers=N` marker) so Mermaid gives the
leading activation bars native top spacing. This is generator output, not a
prompt to hand-edit diagrams: never add a visible fill/stroke/label, fake message
or note, never use it to replace activation or hide a collision, and never apply
the native whiteboard normalizer to local Mermaid. Already compliant or already
normalized diagrams remain unchanged. Read
[diagram-conventions.md](references/diagram-conventions.md) and
[presentation.md](references/presentation.md) before writing diagrams. A missing
diagram, missing activation, unnamed database table, unnamed Kafka topic, non-Chinese
business filename, text crossing a lifeline or a failed Mermaid/layout gate blocks
completion. A missing renderer is reported as unverified; an available renderer that
rejects a diagram blocks delivery.

Read [analysis-policy.md](references/analysis-policy.md) for discovery and business
presentation; before every behavior workflow read
[behavior-evidence.md](references/behavior-evidence.md) and
[agent-orchestration.md](references/agent-orchestration.md)
for analysis/delegation, and [presentation.md](references/presentation.md) before
writing or splitting reading-layer diagrams. See the [appointment capacity walkthrough](references/appointment-capacity.md)
for source, evidence and diagram shape examples, not a current submission schema.
Before acceptance or version changes read
[requirements-matrix.md](references/requirements-matrix.md),
[verification.md](references/verification.md) and
[version-management.md](references/version-management.md).

## 第一步：完整业务入口目录

Run `init` when needed, with `--project <测试仓根> --service <服务ID>` for a QA
workspace or `--project <业务项目根>` only for a business project.
Show a missing or changed QA repository mapping and wait for the committed version.
Git commits and user-level npm changes require their own authorization.
Read [verification.md](references/verification.md)
for the ordered commands and [version-management.md](references/version-management.md)
for version and recovery checks. Then run `discover` and `check --stage entries`.
When `discover`, `prepare` or `check` returns `up_to_date`, read and directly display its
`change_review_summary`, including `review_status` and `reviewed_run_id`, so the report
names the accepted run in which change review occurred. A missing, malformed or
target-mismatched record is not a completed review; never infer one from an empty report.
Current acceptance requires the current source-set binding and valid interaction review;
an older accepted history does not establish current `up_to_date`.
Follow [analysis-policy.md](references/analysis-policy.md) for the report contents. The entry
directory gate must pass independently before classification confirmation. Scan the whole project for registered
business triggers in every language and framework the project uses (HTTP routes,
message listeners, scheduled jobs, CLI commands, webhooks and the project's own
registration mechanisms). Require registration evidence: ordinary helpers,
thread-pool submissions, callback bodies and internal workers are not independent
entries. Preserve them for
reachable behavior analysis in step two. Deduplicate registrations and handler
layers belonging to the same trigger; independently registered recovery jobs and
consumers remain entries even when they share business logic.

This step inspects only registration, handler identity, business purpose and module
ownership. It does not expand full call chains, branches or persistence inventories
and requires no agent executor. Every registered candidate must have exactly one
business module or an evidence-backed exclusion. Unsupported/dynamic registration
coverage must be reported; do not claim complete coverage when it is unproven.
`check --stage entries` exposes unresolved candidates so module-scoped work can
continue; full-scope check/verify/accept requires a source-backed registration
assessment for every unresolved candidate. The coordinator-owned assessment is bound to the
target commit and source fingerprint and contains `assessment_id`, `file`, `line`,
`conclusion` (`not_an_entry` or `entry`), `reason`, and `evidence_refs`. Each
`evidence_refs` item is a complete fixed-commit proof object with
`evidence_id`, `file`, `line`, `end_line`, `content_hash`, and
`declaration_id`; an ID-only reference is invalid.
`not_an_entry` may close only that exact candidate; `entry` requires a new
`discover` and cannot be added directly to the mapping. An unresolved assessment
blocks full-scope check/verify/accept even when known entry counts reconcile.
Module acceptance does not prove full delivery.

For large prepared runs, use the read-only `devflow biz-flow inspect` command with
`--section facts|gaps|sources|results`, `--entry`/`--module` and
`--offset`/`--limit` to query only the needed slice. Before collect,
`inspect --validate-result <file>` reuses the collect validator and writes
structured entry/run errors to shared state. Its summary reports `target_commit`,
`head_commit` and `head_drift`. `discover` fixes one full commit SHA as this run's
frozen baseline; later stages read only that commit. New commits in the business
repository during the run do not invalidate it or change its target; `head_drift`
is diagnostic only. To include new commits, run a new `discover` (or pass an
explicit `--commit <SHA>` to `discover`/`prepare`).

`discover` puts business scope, the complete entry list, trigger/evidence and
analysis status in the overview. Module Markdown skeletons contain only a title.
Do not put guessed flows or placeholder diagrams in skeletons. Preserve completed
content for unchanged entries when updating. Group by the project's broad business
domains: one domain, one Markdown module. Preserve each entry and channel within
that domain, with one owner per entry. Use source-backed business descriptions and
natural filenames under the naming rules in analysis-policy; project design may
guide naming style but cannot prove current behavior.

Before requesting classification confirmation or ending the turn, directly show
the CLI's entire three-column table (`业务模块文件名`, `业务描述`, `入口数量`),
exclusion categories with counts/reasons, and entry-identification uncertainties
with counts and handling plans. Links or totals cannot replace these tables.
The overview preserves every candidate's ID, trigger, source and disposition;
final module entry sections preserve all included entries. Inventory totals must reconcile.

Ask for classification confirmation once, after resolving facts available in source.
Reuse explicit authorization already bound to this service, target and classification.
A general request to initialize or generate documents leaves classification pending.
Adjust only disputed rows and preserve other ownership. Confirmation is recorded with
`<!-- devflow:module-confirmed -->` and bound to the source/mapping fingerprint.
Deep behavior findings do not block inventory delivery or require user classification.

## 第二步：业务分析与时序图

Before analysis, run `devflow biz-flow review-changes --project <测试仓根> --service <服务ID>`
(in a business project omit `--service`)
with `--commit <SHA>` when targeting a commit other than the accepted baseline.
By default it compares the accepted baseline to the current target. Read its returned `review_items`,
`file_impacts` and `module_impacts` to establish the affected entries and document modules
before reading behavior. Then reconcile every assigned item while analyzing the entry and
submit `analysis.change_review` with exactly one disposition per item.
Shared `undetermined_files` require the handling described in
[analysis-policy.md](references/analysis-policy.md), not omission. After `prepare`, read
`comparison.impact` before dispatching analysis: affected entries need fresh source
analysis, and `undetermined` entries first receive the source-diff impact check required
by analysis-policy.md. An entry may keep its accepted analysis only after that impact
decision proves it unaffected and all controlled prerequisites hold. For that path, verify the accepted
analysis against the current task bindings and submit a current-run result with a new
receipt and current independent interaction review. The CLI currently returns
`comparison.reuse=none` and still creates tasks for every selected entry; this means no
automatic CLI reuse, not that all tasks are optional or that an old receipt may be copied.
If the change report is unavailable, do not advance the accepted baseline; the final CLI
gate must reject that candidate.

After classification is authorized, run `prepare --project <测试仓根> --service <服务ID> --confirm`
(in a business project omit `--service`).
When actual behavior uses a dependency assembled into the same execution boundary,
prove its exact selected version and source binding, and pass the explicit
`--dependency-sources <state JSON>` input when freezing the run. Only fixed local Git
commits or explicitly provided immutable source archives with verified binding and
content hashes are eligible; do not read arbitrary dependency working trees, search
installed libraries, download sources or invoke builds/package managers to guess a
version. Read [behavior-evidence.md](references/behavior-evidence.md) for the source
contract. Newly discovered sources require coordinator verification and a new prepare.
Analyze only confirmed business entries and their reachable behavior. The CLI
creates frozen read-only entry tasks. The current main Agent must read the package
and `devflow schema biz-flow.submission`, actually start native host child agents,
wait for their results, independently review each entry's interaction coverage against
the same frozen sources, record the coordinator-owned `interaction_review` by entry ID
in the top-level submission, validate the complete submission with
`inspect --validate-result`, and submit `collect --results`
before `check`, two `verify` calls and `accept`. A prepared package is a normal
handoff requiring continued work. CLI cannot access session tools. Use available
slots with a maximum of 10 concurrent child agents (the main Agent is not counted),
batch independent tasks beyond that budget, and reuse idle agents with a separate
attempt per assignment. If the host exposes fewer than 10 child slots, follow the
host limit; do not spawn nested agents to bypass slots. CLI merges verified
evidence and writes each module through its unique writer. Coordination owns the inventory and final
gates; it must not fabricate agent results, substitute guessed behavior for failed
agents or let multiple tasks edit one module. Only the current prepare/collect
workflow can submit analysis for source baseline acceptance.

Keep each reachable call target as its complete declaring identity: the module or
namespace path, the type (including enclosing scopes), the callable and its
parameter types exactly as declared, bound to the actual declaration source.
Resolve registered receiver layers without treating bare function names, callback
names or caller locations as capability identities; deduplicate layers of the same
registered trigger.
Keep receiver evaluation and local constructor delegation/instance initialization
in execution order. A proven throw stops the normal continuation; preserve catch
and cleanup. Unproven external constructors, class initialization and control
merges remain blocking gaps under behavior-evidence.md.

Every entry requires source-backed participants, ordered business actions, all
result-affecting branches/loops, reads/writes, external side effects, outcomes and
async boundaries. The Agent must trace the reachable source deeply enough to explain
each business branch; the coordinator supplies evidence and ownership gates without
prescribing how the Agent performs that exploration. Treat frozen calls, participants
and persistence actions as leads, not a checklist that bounds the investigation.
In-process assembly, indirection and delegation within a technical boundary do not
end the trace. Content that decides an observable result or persistence effect may
be loaded from another component, resource or versioned dependency assembled into
this boundary; pursue its actual implementation as well as code in the current
project, provided its identity and source are proven. Ask which decisions, state
reads, writes and interactions a business step really depends on, and whether an
apparently simple helper, callback, adapter or generic operation hides them. Do not
treat an internal call target as an independent service or copy a component boundary
into the diagram as a new lifeline. Internal composition does not remove a real
external or persistence boundary from the reading layer.
For every entry submit `business_flow.interaction_coverage` and
`business_flow.interactions` under the actual schema: a source-backed root with empty
`call_ids`, each frozen
call and related branch/effect, and newly discovered downstream paths must be accounted
for until reaching a proven interaction, genuine external boundary, or proven absence
of relevant interaction. Distinguish those conclusions from same-process delegation
(which requires further tracing) and unresolved paths (which block acceptance).
An empty interaction inventory is valid only with positive, closed coverage evidence;
neither a zero-gap entry nor the absence of a database lifeline proves no access.
Do not infer read/write behavior from names.

Before drafting a diagram, follow the entry's call sites, receivers, handler
arguments, configuration and callback or template bindings to the code that decides
the observable result. An opaque dispatcher still requires analysis of each bound
repository-local handler that affects the result. Cite the hand-off and actual
implementation, then trace business conditions, state changes, reads/writes, external
interactions and failure mapping to their results. When the entry performs the work
itself, cite the result within that method. The coordinator checks the binding and
meaning of each proof against the fixed commit.

Use `boundary` for proven external behavior and cite the external contract plus the
caller's observed response, failures and state changes. If the fixed commit cannot
distinguish between result-changing candidates, record the call site and missing
proof in `unresolved` or `unknowns` and block the affected entry. For asynchronous
handoffs, put acceptance and background completion in their actual phases and cite
the guarantee at each phase. Never substitute a plausible implementation or infer
success from dispatch.

Before dispatching entry tasks, form this run's shared naming context: one
consistent Chinese `label` for each real component reused across entries, and pass
it to every Agent. A lifeline `name` is the committed source identity and must
appear verbatim in that lifeline's own cited fragment; the Chinese business
description belongs in `label`, never in `name`. The same `kind:name` must keep the
same `label` in every entry of the run: pre-flight validation and `collect` reject
cross-entry label conflicts, so normalize the table once instead of letting each
entry invent its own wording.
Findings are scoped per entry/module; excluded candidates and unrelated source
parsing issues do not count as business-analysis unresolved findings. A static gap
is `analysis_required` during prepare and must be assessed by the Agent. An
Agent `unresolved`, a non-empty `unknowns`, invalid interaction coverage, missing or
invalid evidence or independent review blocks acceptance of the affected entry. Keep
the rejected analysis's diagnostic, distinguish unresolved `blocked` from reanalysis,
and retain otherwise valid results awaiting `review_required` without calling them
fully reusable. Completed
modules may be retained, but any incomplete required entry prevents an overall
success claim.

Final entry sections use the fixed order: business title, trigger, function summary,
then the embedded Mermaid diagram and the business-branch table. Do not render
`输入`, `结果` or `失败` paragraphs before/after a diagram; `review.input`,
`review.outcome`, `review.failure` and subflow `input`/`outcome`/`failure` remain
internal evidence fields and may stay in the accepted manifest. The default business
expression uses `analysis.business_flow`
(title, lifelines, sources, complete branch diagram, complete analysis matrix,
grouped `gap_assessments` using `finding_ids`, unknowns, interaction coverage and
interaction inventory); the same structured
result is rendered into the Markdown as `sequenceDiagram` blocks and retained in the
accepted manifest. The precise `annotations` mode stays available for fine-grained
review but cannot replace required `business_flow` evidence for acceptance. Both bind
the same entry, source fingerprint, `facts_hash`, frozen `sources_hash` and host
receipts, and neither may change frozen facts.

Every matrix row carries `visibility: business` or `visibility: technical`. The
reader-facing table renders `business` rows only and is omitted when an entry or
subflow has none. Use `technical` for input/protocol validation, null/empty guards,
parameter and format checks, lock contention, retries, serialization, executor
rejection and generic infrastructure failures, even when the runtime required an
evidence row for that frozen branch. Raw source expressions (`x == null`,
`StringUtils.isBlank(x)`, `try_statement`), cache hit/miss, lock ownership, call
return values, thread-pool submit/return, transaction boundaries, trigger/schedule
plumbing and normal-completion rows are technical too. Use `business` only for
decisions that change the business outcome a reader must compare (for example an
order/plan/relation state, a business eligibility or configuration selection, an
external business rejection, a business-visible skip/retry/fail/partial-success
branch, or a business success/failure result). If a frozen technical branch still
needs a matrix row for coverage, mark it `technical`; never promote it into the
reader table. Prefer a short table: a typical entry needs a handful of rows, and an
entry with no business branch must omit the table entirely.

Lifelines keep the real component identity plus one consistent Chinese label across
entries. Follow the shared boundary contract in
[diagram-conventions](references/diagram-conventions.md): a lifeline is an
interaction boundary, one boundary is one lifeline, and a resource inside it,
an execution unit or a code-level construct is never a lifeline. This domain
narrows the allowed boundary kinds to the following and adds stricter evidence
and wording rules:

- the calling actor;
- every microservice that actually participates, including source-proved remote
  microservices; the current application boundary is proved by committed project
  evidence such as build metadata, module layout or application configuration, and is
  never a domain service, controller, handler or entry function;
- source-proved external services and third-party middleware;
- the independently proved database boundary; and
- Kafka or another message middleware when the source proves it.

Controllers, domain services, repositories, mappers, SDK wrappers, workers, scheduled
handlers, thread pools, executors, physical tables/views/collections and other
storage boundaries are never lifelines here. Multiple microservices, middleware and
databases may coexist when each is source-proved. Every database read/write message
must spell out the exact physical object name, its Chinese business description and
the action, for example `查询 t_user（用户表）用户名是否存在` or
`更新 t_order（订单表）履约状态`. Keep the object name and its Chinese description
on one line when the width allows; otherwise put the object name alone and keep
`（中文说明）动作` on the next line, without splitting the name or the parenthetical
itself. Every Kafka/message-middleware message must name the concrete topic, for
example `发送预约取消事件到 topic: appointment_cancelled`; a topic-less `发送消息`
arrow is invalid. Empty or unresolved persistence facts are not proof that no
persistence is reachable: check the otherwise opaque or internal step before omitting
the database boundary. Omit it only when the reachable behavior actually performed by
the entry is proved to perform no relevant persistence in the reviewed scope; lack
of evidence or an analysis boundary is not such a conclusion. If behavior or its
real storage object remains unproved, keep the entry unresolved rather than
presenting an unverified complete flow. If analysis proves no persistence, do not
invent a storage call merely to fill the diagram.

Every declared lifeline — including the calling `actor` and every technical
lifeline (`service`, `middleware`, `database`, `external`) — must carry a balanced
`activate`/`deactivate` span in each diagram; there is no actor exception. Both the
sender and the receiver of every message must be on their own activation bar at
that message. A synchronous request arrow to a technical lifeline must be covered
by its activation (or use `+`/`-` shorthand), repeated and nested calls keep their
own spans, database spans cover the actual read/write, and a participant stays
active through its return. Do not leave an activation open at diagram end or leak
one across an `alt`/`else` boundary.

`business_flow.sources` proofs carry `source_id` (`project` or a frozen dependency
ID), a relative path within that source, line range, declaration identity and fragment
SHA-256 that the CLI rechecks against the frozen source, and the lifeline name must
appear inside its own cited fragment. Every participant, message and control line
needs its `%% evidence:<id>` comment. Each declared interaction also needs an
adjacent `%% interaction:<id>` comment along with its message's evidence comments;
each interaction must appear exactly once in the actual reading diagrams, including
the responsible subflow when split. Do not use a note or placeholder to hide a
prerequisite, conversion, branch, asynchronous hand-off or unconfirmed completion;
express the observed behavior in the diagram, subflow or matrix. Every frozen finding
ID must occur exactly once across grouped assessments; one assessment's evidence must
cover every member finding's frozen source location. `review.outcome` and, when
business rows exist, at least one business matrix result must cite fixed-commit source
proofs. In a delegated chain, a source hash verifies the fragment, while the
coordinator verifies that the fragment binds the actual target and proves the claimed
result. The coordinator independently checks actual implementations, complete paths,
interactions and absence-of-interaction conclusions, not only proofs supplied by the
Agent, and binds the review to the current run/task/result/source hashes. Keep
differences and real review tool references. Reassign incomplete analysis with a
new attempt, never batch-fill business results under old receipts. Remaining
result-affecting unknowns block the entry. The supplied evidence
must cover the state changes and persistence that the explained business step
actually performs, not just the invocation at the receiving interface. A successful
gate or an accepted manifest confirms the evidence and rendering it checked; it
does not prove that no required interaction was overlooked.

Before writing or verifying diagrams, read the shared
[diagram-conventions](references/diagram-conventions.md), the reading-layer rules in
[presentation.md](references/presentation.md), and the domain supplements in
[analysis-policy.md](references/analysis-policy.md). A common or domain gate failure
blocks delivery. The complete accepted business-flow result remains the source for
the one-entry Mermaid diagram; split only at an independent internal
input/result/failure boundary (these fields are not rendered) and preserve every
branch in the relevant diagram.

Never replace a business step, subflow, prerequisite, conversion or asynchronous
hand-off with a placeholder. The Agent chooses the structured business-flow details;
the renderer projects those details into business-labeled participants, messages and
branch edges without inventing a generic template.

Only split when one clearly identifiable business branch is itself long/large and has
an independent internal input/result/failure boundary. Short linear stages, a few
calls, or the mere existence of an async hand-off do not justify subflows. If a split is used, the
parent overview contains only the trigger, branch entry/exit and final result; its
condition/action/result must not repeat the detailed rows assigned to a child subflow.
Each reading diagram keeps at most ten participants, thirty messages and two control
levels; assign every original matrix row, including hidden `technical` rows, to
exactly one matrix row in one section using `covers` and retaining all its evidence.
Navigation alone belongs in the overview diagram, not duplicate matrix rows.
Technical rows cannot be merged into a visible business row; shared proof IDs
may appear in several sections without claiming the same original row.

Use `devflow biz-flow check` and `verify` on the candidate for required Mermaid
rendering and geometry gates. Every diagram must render with no text crossing a
lifeline, activation bar, arrow or another label. Follow [presentation.md](references/presentation.md)
for `scripts/verify-layout.mjs` sample diagnostics. Use the installed Mermaid
launcher on Windows and keep it under Node ownership. A system launch failure or
missing geometry proof blocks publication. Clear the fault using the current
run's recorded process or host handle. Leave other Node and browser processes
alone. The user-login example is a shape reference. Keep the Mermaid embedded.

State what the entry does and which outcomes differ. Use business-specific summary,
condition, action, result and subflow wording. Generic whole phrases (such as repeating
the entry title plus `的完整执行路径` or naming a child `阶段1`) and generic placeholders
fail review. Repeated wording for genuinely shared behavior merits source review.
Check the diagrams actually rendered into Markdown: put each result-affecting condition,
action and result in the responsible diagram with its evidence and matrix row. Put every
proved read/write and significant external interaction in a visible message naming the
real object or destination and action, under the proven condition, phase and execution
order, sent from the actual technical initiator rather than a guessed caller. The
actual reading messages and interaction inventory must agree in both directions.
A child diagram can carry those details; a matrix or unused full analysis diagram
cannot replace them. A
`technical` matrix row counts toward analysis coverage and stays out of the reader table.

Complex entries must provide a `presentation` reading layer; short entries remain a
single complete diagram. Remote services called by another remote service keep their
own lifelines; do not collapse them into the caller or current service. Never change
frozen facts, sort them into a flat sequence or append unconditional success, and never
draw a business action as an external call it does not make. Independently inspect the
committed source. An `agent_assessable` gap is handled in `gap_assessments`; a typed
`evidence_request` is allowed only when the frozen gap is marked
`fact_rebuild_required`, passes adapter validation and creates a new prepared run.
Prose cannot clear a critical gap. Static facts are an inventory, not a reason to
collapse a source-proven remote service into the current microservice. If a fixed
source interaction is an external service or remote middleware, add that separate
lifeline with source proof; if it is a table, executor or internal class, keep it
inside the current microservice and express the table action on the database line.
Source-bound sender/destination and response steps determine message arrows; technical
paths/IDs belong in inventory metadata, source evidence or Mermaid comments, not
visible diagram prose. All real storage objects retain their exact names and supported
Chinese labels. Do not invent rules or replace unknown storage objects with generic
participants. Follow user's explicit diagram requirements; Markdown sequence diagrams
do not implicitly authorize Feishu publication or replacing editable boards with SVG.

After prepare/resume, read the returned `behavior_report`: it records selected
module/entry status (`analysis_required`, `review_required`, `reusable`, `blocked`), gap groups,
gap sources, receiver and declaration bindings, dependency profile and recovery
action. `review_required` retains an otherwise valid same-package result and receipt
for independent review; do not reassign its analysis merely for absent review.
`blocked` identifies a prior explicit unresolved finding, not a static gap. Invalid
evidence still fails acceptance; follow the exact diagnostic and recovery action. Diagnose
each exact binding under
[behavior-evidence.md](references/behavior-evidence.md), never an entire gap code.
Zero gaps still require actual source analysis. Unknown executor scheduling or
rejection policy remains critical, including declared ExecutorService/pool types.

Determine capability from the actual session tools and their responses. Do not
probe brand CLIs or use `DEVFLOW_AGENT_EXECUTOR`; that removed configuration does
not describe session capability. Distinguish unknown, prepared, available but not
started, occupied slots, absent/forbidden tools, launch errors and task failures.
Wait for occupied slots. When tools are absent or launch cannot recover, use an
existing explicit serial choice for this scope, or ask serial/stop once. “Generate
directly” does not authorize serial fallback. Serial requires `serial_approval`
with a choice reference and exact entry scope, and records mode=serial,
degraded=true, parallel=false, completed_child_agents=0. Main Agent must actually
analyze the committed source; static inventory is not an analysis result.

Native mode is valid with parallel=false, including one available slot. Claim
parallel=true only with host intervals or a referenced snapshot observing distinct
children running together. Read the mandatory execution and receipt details in
[agent-orchestration.md](references/agent-orchestration.md). Analysis agents may
write only their exclusive state result path, never source, module documents,
mapping or version locks. Shared workspace plus prompt restrictions is not an OS
sandbox. Preserve actual failures and retries; never take over a failed analysis
while retaining its child ID. Receipts are host-attested: CLI validates binding
and consistency, while the main Agent confirms actual tool calls in this session.
Missing internal times or reclaim tools stay unavailable/unsupported, not invented.

Run `check` and two consecutive successful `verify` calls on the same run and
candidate before `accept`. Preserve Git commit, dirty state, source fingerprints
and incremental entry reporting. Incremental work follows the layered
filter in [analysis-policy.md](references/analysis-policy.md): first use
`review-changes` and, after prepare, `comparison.impact` to identify the affected
scope, then read the actual diff for any unresolved entry and deep-analyze only
the entries proven affected. An entry may reuse the last accepted analysis only
after the impact decision required by analysis-policy.md proves it unaffected and
its registration facts, reachable source including its frozen dependency
binding, adapter version and verifiable baseline evidence and interaction review
are all unchanged. Submit that analysis as the current task's
result only after checking the current facts binding; the current run still
needs a new receipt and an independent interaction review bound to the current
run, task, result and sources. `check`, both `verify` calls and `accept`
always run on the final document regardless of reuse, and every selected entry
must be present in the current collect. Report reused and re-analyzed entry
counts with their reasons. The CLI's `comparison.reuse` is authoritative for
automatic reuse: 6.11.0 returns `none` and does not inject old analysis into the
new task package. Never claim CLI automatic reuse, copy an old receipt, or
merge old results into a new package; the controlled reuse above is a Skill
workflow and any missing or unverifiable prerequisite requires full
re-analysis.
Stop on unsafe paths, stale fingerprints,
ambiguous ownership, redaction failures and failed gates. A failed `verify`
resets the consecutive pass count. Resolve the failure, then run `check` and
both `verify` calls again before asking the CLI to `accept`. Keep existing
accepted records as historical read-only records and report whether their layout gate
ran. Current-contract acceptance requires all six gates, including layout; five-gate
records cannot establish current `up_to_date` or downstream acceptance. Return the
complete business overview plus each service's phase, elapsed time when known,
exit status, coverage, unresolved counts, stability and redacted authoritative
manifest/report paths. Document acceptance writes to the local QA workspace, or to
the business project's `docs/biz-flow/` in single-repository mode.
Production deployment and business execution require their own workflow and explicit authorization.
Human-facing descriptions and reports are Chinese; IDs and Mermaid keywords stay
machine-compatible.

## Cross-skill routing

When the requested output is a standalone sequence diagram, route to the installed `sequence-diagram-generator` Skill. For this Skill's own documents, inspect project code and registered entries through the biz-flow CLI before writing business diagrams. Keep source-symbol evidence separate from requirement or description segment evidence, and never claim source-backed diagrams without completed code analysis and host-attested receipts.

For downstream test generation, bind the authorized QA workspace, service, business
repository and full target SHA. Use `discover --commit`,
`check --stage entries --commit` and `prepare --commit` with that binding. The full
commit SHA is the only source version; branches are never part of the version binding.
Deduplicate same-repository services in a single full-repository workflow and give
each entry one document owner. Return the authoritative full-scope
`accepted` manifest, verification report, sole biz-flow version lock, mapping and
accepted Markdown paths and digests, or redacted blockers. A module-only receipt
cannot establish repository acceptance. Read the handoff contract in
[version-management.md](references/version-management.md).

## Git source snapshot gate

For a QA workspace, use `repositories` from the committed `qa/conf/config.yaml`; mappings that still contain the old `branch` field are rejected as an unsupported format. Execution environment settings do not enter the repository mapping digest. Any full commit SHA present in the local business repository is a valid target, regardless of which branch or detached HEAD is checked out. Stop if the binding is missing or the commit object cannot be resolved. Use only the task's target snapshot. Staged, unstaged, locally deleted and untracked content is diagnostic only. The accepted baseline supplies the comparison. Source, mapping, task and version bindings stay frozen during analysis. Advance only after acceptance.
After successful completion, delete process-only temporary artifacts and retain only owned business assets, the version lock, and authoritative reports or recovery evidence.

## Fixed targets, retries and gates

`discover` fixes one full commit SHA as the frozen baseline for the whole run: in a
business project from the overview's `Git 版本：<sha>` line, in a QA workspace from a
shared-state discovery record keyed by project, service and committed mapping. Later
`prepare`, `check --stage entries`, `collect`, `check`, `verify` and `accept` reuse that
commit without `--commit` and read it through `git archive` or the frozen manifest
target; only an explicit `--commit <SHA>` selects another commit. A later business
commit, checkout change or dirty worktree never fails an in-flight run or changes its
target; `head_drift` is diagnostic only. `discover` without `--commit` still resolves
the current `HEAD` and records it as the new baseline. Before accepting, re-read the QA
bind and confirm the target commit object still exists.
Incremental comparison uses the last accepted `source_commit` and the actual Git diff
to the new target; it never filters the baseline by branch or requires ancestor relation.
Ignore build/dependency/tool directories, committed gitignore rules and repository
info/exclude. A committed `.devflow-biz-flow.json` may add only `exclude: string[]`.
Do not use a project business dictionary. Source labels seed the proposal; user
module names, filenames, descriptions and ownership persist in overview blocks.
Confirmation binds commit, source fingerprint and mapping signature. A changed
binding requires reviewing the overview and one `prepare --confirm`.

All run commands, including resume, require the current domain schema, host
protocol and adapter. Task packages must also declare this domain and protocol and
bind the frozen source-set digest. Even at the same target, changed or unverifiable
dependency binding or missing current interaction review invalidates early acceptance.
Reject unsupported records with a new-prepare diagnostic; never convert stored
versions or silently select an older run when the project's latest run is
unsupported. Delivery summaries count only valid current-contract accepted runs.

`prepare --module <name>` scopes delivery; `check`, `verify` and `accept` select that
run with `--run-id`. Partial acceptance reports accepted and blocked modules and
does not advance the whole-project baseline, even when the selected module contains
every entry. A module-scoped run binds only its own Markdown document, so other
modules can be prepared and collected independently; the shared overview is
coordinator-owned and does not invalidate a finished module. `prepare --resume <run-id>` retains
the same task package and reports reusable, review-required and pending entry IDs. Reuse validated
results with valid original receipts and interaction review from the same package;
retain otherwise valid results only for completing their independent review, not as
fully reusable entries. Retry pending analyses with new attempts and submit complete
scope to collect. Failed
collection preserves mapping and recovery evidence. resolutions explain proven
void completion, memory/submit false positives and conditional connectors under
[behavior-evidence.md](references/behavior-evidence.md); they cannot waive unknowns.

Check/verify return authoritative paths and per-gate `{gate, executed, passed, errors}`.
The Markdown gate checks canonical structure. The `mermaid_render` and
`mermaid_layout` gates cover every candidate diagram and may reuse current-run
proofs that match the complete input and toolchain. Missing or failed proofs block
publication. Registration and behavior caches bind target, fingerprint and adapter.
Use `discover --refresh` only when the installed CLI supports it and the user requests
revision of the selected service's current commit. Use the existing `run_id` for a
collected candidate if the frozen binding still matches. Follow the recovery steps in
[verification.md](references/verification.md).
Progress goes to stderr. Budget: scan stage 300 seconds, full fixture lifecycle
1800 seconds; report measured elapsed time, never assume a budget passed.
`clean` lists shared runs, `clean --run-id <id>` removes one run and
`clean --all` removes runs and caches. Accepted runs remove extracted source while
retaining source proofs, source binding/location digests and manifests so fixed sources
can be rechecked; missing original material blocks current acceptance. Snapshot paths must stay under the run's
state directory without symlink/junction aliases; cleanup failure blocks baseline
advancement. Clean old runs explicitly when no longer
needed; cleaning recovery evidence means a new prepare is required.
Missing diagrams, unbalanced activations, unnamed database tables, unnamed Kafka
topics, text crossings or failed Mermaid/layout validation block completion; repair the
entry analysis and rerun check and both verify calls.
Windows snapshot IO and recursive cleanup prefix even short roots, because their
children may exceed MAX_PATH; internal aliases are rejected before hashing.

The host coordination contract has three requirements:

- Record actual child_agent_id, batch_id, task/attempt bindings and status; never
  invent tools, child identities, timestamps or parallel overlap.
- When parallel execution is unavailable, native sequential execution is valid;
  when native agents are unavailable, retain explicit serial approval and its scope.
- Use a declared per-task timeout; record timed_out or launch failure with tool
  evidence, retain history and reassign only pending tasks with the next attempt.
