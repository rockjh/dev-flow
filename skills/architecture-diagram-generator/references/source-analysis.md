# Source analysis and scope

Run `devflow architecture-diagram-generator init --project <absolute-project>`, then `discover --project <absolute-project> --intent implementation --entry <scope-name>`. Repeat `--entry` for every declared scope; never silently widen it. `discover` freezes the committed source snapshot and its complete commit SHA for this run. `check --project <absolute-project> --run-id <id> --stage entries` is read-only.

The CLI never parses source code. The current session's native child agents read the frozen committed snapshot and identify the language and architecture themselves. A committed Git snapshot is mandatory: staged, unstaged, deleted and untracked content is diagnostic only and must not become evidence. Later stages read only the commit frozen at discover. New commits in the business repository during an in-flight run do not invalidate the run or change its target; they require a new `discover`/run.

Each declared scope becomes one task. The child returns one `ArchitectureModel` with exactly its declared `scope_id`:

- `nodes`: unique `node_id`, `name`, `layer` (`caller`, `module`, `downstream`, `infra`), `responsibility`, an optional `icon` character, and non-empty `evidence_ids`.
- `edges`: unique `edge_id`, `source_id`, `target_id`, `kind` (`call` or `bidirectional`), non-empty `label`, and non-empty `evidence_ids`. No self-loops; one edge per source/target/label tuple.
- `evidence`: unique `evidence_id`, project-relative `path`, anchor `line:<start>-<end>` (1-based, inclusive), and quoted `text`.
- `gaps`: optional unresolved scope gaps with `reason_code`, `path`, `anchor`, `scope_id`, `critical`, `basis`; critical gaps block delivery.
- `excluded`: optional names of out-of-scope parts.

Architecture facts come only from code or configuration evidence. Do not infer a dependency from a class name or a directory name alone. Nodes represent responsibility boundaries, not temporal ordering; edges represent observed calls or dependencies, not ordered interactions. Do not claim full data flow, runtime topology or deployment behavior without evidence. Every returned fact must cite an anchor resolving in the frozen committed snapshot. Unproven conclusions belong in `evidence_queries` and require a new run.

Keep scope names language- and project-agnostic in the Skill: do not hard-code a framework, repository, organization or business term. If the declared scope is ambiguous or cannot be resolved, stop rather than guessing.
