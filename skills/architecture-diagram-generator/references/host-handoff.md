# Host handoff

`prepare` freezes the declared scope and execution mode for the committed source snapshot frozen at discover, and records that complete commit SHA in the task package. It returns a task package with one `HostTask` per declared entry; this is a normal handoff, not completion or a capability failure. Read the package and installed schemas:

```text
devflow schema architecture-diagram-generator.task-package
devflow schema architecture-diagram-generator.architecture-model
devflow schema architecture-diagram-generator.host-submission
```

Each task has a `task_id`, declared `scope_ids` and an exclusive relative `result_path` under the run's state `handoff_root` (for example `<task_id>/result.json`). The child may write only its own `result_path`; it must not write source, project assets, manifests or baseline files.

Use the current session's actual native child-agent tools to start each task. Retain the returned child identity, tool references and start/end observations. Dispatch at most 10 independent child agents concurrently (the main Agent is not counted), batch additional tasks and follow a smaller host slot limit. Do not nest spawning. Native sequential execution is valid without serial approval; claim parallel only with host interval overlap or simultaneous active-status evidence.

The child returns `HostTaskResult`: `task_id`, exactly one `ArchitectureModel` for its scope, empty `evidence_queries` (unproven facts require a new run), at least one non-blank independent diagnostic, and the `attempt` number. Bind each attempt in `HostReceipt` with the package hash, result hash, status, child agent ID, tool references, times and scope IDs. Failed attempts must be retained and retried with consecutive attempt numbers; never replace a failed conclusion while keeping its ID. Use `record_origin: "host-attested"` for real execution; fixture receipts are rejected in production.

Submit a redacted `HostSubmission` JSON file inside the run's state directory:

```text
devflow architecture-diagram-generator collect --project <abs> --run-id <id> --results <submission.json>
```

Serial mode requires an explicit existing authorization reference passed to `prepare` as `--execution-approval`; it uses zero children and records `degraded: true`. It is only allowed after missing/prohibited tools or unrecoverable startup failure, never merely because the user said "generate directly".

After collect, inspect `host-execution-report.json`, `validation.json`, `render-report.json` and the model. The host report records `record_origin` and `trust_boundary=structure-and-consistency-only`; the CLI validates structure and consistency but cannot prove a child actually ran or that the business interpretation is correct.
