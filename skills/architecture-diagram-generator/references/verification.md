# Verification and acceptance

Commands, in order:

```text
devflow architecture-diagram-generator check --project <abs> --run-id <id>
devflow architecture-diagram-generator verify --project <abs> --run-id <id>
devflow architecture-diagram-generator verify --project <abs> --run-id <id>
devflow architecture-diagram-generator accept --project <abs> --run-id <id>
```

`check` is strictly read-only. `verify` re-resolves every evidence anchor against the committed snapshot frozen at discover, never the current HEAD, rebuilds the document bundle from the frozen model, checks determinism, validates the model gates and runs the local renderer/geometry checker. It records `verification_runs` for the same verified digest; only two consecutive successes for the same candidate permit accepting. A changed candidate or failed verification resets the count, and a revised rendering must be verified again.

Prepare, collect, check, verify and accept read only the frozen commit. New commits in the business repository during an in-flight run neither invalidate it nor change its target; they require a new `discover`/run. Stop when the frozen commit is unresolvable or its snapshot no longer matches.

Gates:

- Model: unique node/edge IDs, non-empty nodes, known edge endpoints, no self-loops, non-empty edge labels, every node and edge cites existing evidence IDs, evidence anchors resolve inside the frozen committed inventory, static Mermaid style tokens present, node/edge limits respected.
- Bundle: one scene per selected scope, Mermaid rebuilt from the same model, positions cover every node and edge, Markdown embeds the same Mermaid, overview and matrix present.
- Render: shared `scripts/verify-layout.mjs` with `mmdc`. `passed` means a real render plus zero disallowed collisions, text overlaps, clipped text and undersized text. The reference style's edge label centered on its own connector is the only allowed collision class; all other collisions block delivery. A missing renderer is `not_run`, not a pass. An available renderer that fails blocks delivery. Do not claim geometry passed unless the report says `geometry: passed`.
- Host: real task attempts, package/result hashes, child identities, scope coverage, diagnostics and execution mode are validated; fixtures are rejected in production.

`accept` checks the verification digest still binds the frozen model and bundle, refuses to overwrite user files or manually edited generated assets, writes owned assets atomically under `docs/architecture-diagram/`, advances the version lock and records the discover-frozen commit as the baseline `source_commit`. Local acceptance is not online acceptance: `online_accepted` and `original_goal_complete` remain false until a separately authorized and actually verified online delivery exists.

Report preparation, child execution, collection and domain acceptance separately. Mention the renderer status, geometry status and any gaps. A resolved anchor is not proof the business meaning is correct.
