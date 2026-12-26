---
name: architecture-diagram-generator
description: Generate evidence-linked architecture diagrams from an explicit scope using the installed devflow CLI, with local Mermaid style matched to the team's local reference and optional Feishu online whiteboard style.
---

# architecture-diagram-generator

Skill version (`skill_version`): 2.0.0. Domain schema: 3. Follow the project's root AGENTS.md.

Use only `devflow architecture-diagram-generator <command>` from the installed toolkit. Never copy toolkit source into a project. This domain is independent of other devflow domains; it never writes their assets or version files.

This Skill generates architecture diagrams (components, layers, dependencies) only. It is language- and framework-agnostic and contains no project-specific or business-specific naming, colors, labels or examples. The CLI never parses source code: the current session's native child agents identify the language and produce the analysis facts, and the CLI validates structure, evidence resolution, diagram format, rendering geometry and asset ownership. A resolved anchor is not proof that the business meaning is correct.

Every command requires an explicit absolute `--project`; commands after `init` require the returned 32-character lowercase hex `--run-id`. `init` creates or preserves the sole version/ownership file `docs/architecture-diagram/architecture-diagram-generator-version.json`; `--out` only selects the generated asset root. All generated assets stay under that root. Never overwrite existing user files or manually edited generated assets.

Read [source-analysis](references/source-analysis.md) before discover/prepare, [host-handoff](references/host-handoff.md) before prepare/collect, [verification](references/verification.md) before check/verify/accept, [version-management](references/version-management.md) before init/accept or recovery, and [rendering-style](references/rendering-style.md) before generating or modifying any diagram. Read [online-whiteboard](references/online-whiteboard.md) only when the user explicitly asks for a Feishu online document or whiteboard.

## Workflow

1. `init --project <abs>` then `discover --project <abs> --intent implementation --entry <scope-name> [--entry ...]`. Declare the architecture scope explicitly; never silently widen it. `check --stage entries` inspects the declared scope. `discover` freezes the committed Git source snapshot and its complete commit SHA; staged, unstaged, deleted and untracked content is diagnostic only. Stop when the frozen commit is missing or unresolvable.
2. `prepare --project <abs> --run-id <id> --confirm` (repeat `--entry` to select a subset). Prepare freezes the scope and the host execution mode; every later stage reads only the source commit frozen at discover. New business-repo commits during an in-flight run do not invalidate it or change its target; a new commit requires a new `discover`/run. Default mode is `native`; use `serial` only with an explicit existing session authorization reference passed as `--execution-approval`. A prepared task package is a normal handoff, not completion or a capability failure.
3. Read the task package and installed schemas (`devflow schema architecture-diagram-generator.task-package`, `.architecture-model`, `.host-submission`). Use the current session's actual native agent tools to start each task, retain its returned child identity, coordinate, wait and collect its own evidence-linked result. Dispatch at most 10 independent child agents concurrently (the main Agent is not counted), batch additional tasks and follow a smaller host slot limit. No nested spawning and no probing other CLIs. Source analysis is read-only; each child may write only its `result_path` under the state `handoff_root`.
4. Each task returns one `ArchitectureModel` for exactly its declared scope: nodes with layer, name, responsibility, icon and evidence IDs; edges with source, target, kind (`call` or `bidirectional`), label and evidence IDs; evidence entries with path, `line:start-end` anchor and quoted text; optional gaps. Every node and edge cites evidence that resolves in the frozen committed snapshot. Unproven conclusions go in `evidence_queries` and require a new run. Do not invent layers or edges from a name.
5. Bind actual attempts, package/result hashes, child IDs and session/tool references in `HostSubmission`; never replace a failed child conclusion while keeping its ID. Use host times when available or explicitly sourced coordinator observations; unavailable times stay empty. Submit the redacted JSON file under the run's state directory with `collect --results <file>`.
6. `check`, then `verify` (must pass twice in sequence for the same candidate), then `accept`. Check is strictly read-only. Accept writes owned assets atomically under `docs/architecture-diagram/` and advances the version file. Report preparation, child execution, collection and domain acceptance separately, including gaps, mode, observed parallelism, render status and geometry status.

Only missing/prohibited tools or unrecoverable startup failure permits considering serial fallback; it needs explicit scope authorization, never inferred from "generate directly". Serial requires a new authorized run, real main-agent analysis and zero children; never erase earlier native history. Stop on missing dependencies, ambiguous scopes, credential or path violations, missing host receipts, a changed frozen snapshot or unresolvable frozen commit, unresolvable evidence anchors, edited/unowned assets or conflicting baselines. Do not execute target code, builds, generators or target npm scripts. Never download renderers while scanning.

## Rendering styles

Local files follow the style of the local reference architecture diagram: a Mermaid `flowchart LR` with one `%%{init: ...}%%` directive and `classDef`/`style` palette for caller, module, downstream and infrastructure layers. The exact tokens live in `references/rendering-style.md` and in the domain's `rendering.py` constants; keep them in sync. Do not add project-specific labels, colors, icons or node names to the Skill.

When the user explicitly requests a Feishu online document or whiteboard, use the installed user-level `lark-doc` and `lark-whiteboard` Skills for authenticated target resolution, writes and read-back. The devflow CLI is local only and never authenticates to or writes Feishu. The online style is a separate delivery type and is validated separately from local Mermaid. Read [online-whiteboard](references/online-whiteboard.md) first.

After rendering, run the shared local layout checker when Node and `mmdc` are available. A missing renderer is `not_run`, never a pass. An available renderer that fails blocks delivery. Do not treat local rendering as online verification.

## Git source snapshot gate

`discover` freezes the committed source snapshot and its complete commit SHA for that run. Prepare, collect, check, verify and accept read only that frozen commit: new commits in the business repository during an in-flight run do not invalidate it or change its target, and are handled only by a new `discover`/run. `accept` writes the frozen commit as the baseline `source_commit`. Stop on missing, invalid or unresolvable Git evidence. After successful completion, delete process-only temporary artifacts and retain only owned business assets, the version lock, and authoritative reports or recovery evidence.
