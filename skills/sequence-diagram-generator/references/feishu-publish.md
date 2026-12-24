# Feishu publication — online acceptance pending

The publish prepare/collect/check protocol and native layout builder are implemented. Real authenticated online acceptance has not been completed. Do not claim that a simulated receipt, local layout or CLI structure test proves online success.

Only publish when the user explicitly supplies a writable target, allowed range and authorization reference. Use the built-in default style when no reference bundle is explicitly supplied. URLs are not automatically used as style references; there is no default online reference or mandatory reference fetch. If the user explicitly supplies a reference bundle, validate its preview and raw nodes. Missing native semantic export capability still blocks online delivery.

Use `publish --stage prepare` with accepted run, `--target`, `--write-scope` and `--execution-approval`. `--reference-bundle` is optional. Use the authoritative task/layout, locally render that same native layout and inspect it before writing. Host tools perform authenticated writes; Python never impersonates session authentication or visual inspection.

Convert the bound DSL with the installed whiteboard-cli, then use the installed domain's `FeishuLayoutBuilder.normalize_native(scene, converter_raw)` before writing. This checked conversion retains actual generated nodes and bindings, corrects zero-radius headers to native `rect`, preserves bold text and caption styles, and adds real `group` lane containers with `parent_id` and relative child coordinates. Preserve both the original converter export and normalized local native export. The normalized native JSON and preview of the same DSL layout form the local evidence; export actual remote JSON and preview separately. A background rectangle alone is not a lane container. Conflicting rich-text styles, missing parents, cyclic containers and changed bindings fail validation.

White background, horizontal participant lanes and vertical progression; one centered 26px bold title; 18px bold lane headers; consistent 228x72 rounded nodes with regular 15px text, at most two lines. Ordinary pale blue, decision/wait pale yellow, success pale green. Native black narrow solid polyline connectors have start/end bindings, no start arrow, line_arrow end, centered 14px captions. An explicit reference bundle must bind each overridden role (title/header/lane/step/control/wait/exit) to actual native shape_id and text_id using style_bindings. The CLI derives colors, dimensions, shape and typography from those exported nodes, validates plain/rich typography and geometry, and reflows lanes and vertical spacing. A title binds only text_id; a lane binds only shape_id. Unspecified roles use defaults. Missing, duplicate, ambiguous or unsupported bindings and claimed node_styles differing from actual evidence fail; no role guessing or silent reference substitution. Connectors retain the required black narrow solid polyline and caption/arrow defaults. Preserve branches, loopbacks, merge points and real waits; split complex scenes instead of discarding semantics or shrinking text.

Record IDs and written hashes immediately after write, even if visual review fails. Re-export online preview and raw native nodes, validate bindings/captions/styles/coverage, and visually compare against the bound default layout or explicitly supplied reference. Collect the receipt with `--stage collect --receipt <file>`; check saved evidence with `--stage check`. Successful output must record actual target, revision and visual/tool references.

Retry reads remote state first: reuse identical written objects, stop on user edits/out-of-range changes, and reconcile unknown network write outcomes before inserting again. Never overwrite the whole document. SVG overlay requires explicit informed authorization for semantic loss; no automatic fallback. Remote failure cannot change local accepted baseline.

## 实验性原生布局与独立交付类型

The native horizontal-lane / vertical-step-card layout is a separate diagram
family (`native-board-cards`), not an equivalent typesetting variant of a
sequence diagram or its Mermaid rendering. This protocol, its native layout
builder and any external unverified extension must never be used as an
automatic fallback after sequence-diagram online verification fails. Passing
structural tests, matching node fields, or readable cards does not replace
real platform acceptance.

This capability remains internal and experimental until it has an independent
delivery type, explicit request entry, applicable scope and real online
acceptance evidence. Until then it does not change the completion definition
of a sequence-diagram task. To invoke it, record an explicit user choice of
`--delivery-type native-board-cards` with `--type-change-selection native-board-cards`
and the allowed `--publication-method native-board-cards-v1`; the selection must
be the exact chosen type token, not a generic approval or wording such as
"split, abbreviate or redraw". Target write permission alone is not that choice. A selected alternate delivery is
recorded separately and cannot make `original_goal_complete` true. The default
delivery type (`sequence-diagram`) has no verified online publish path here:
`publish --stage prepare` fails closed and keeps the accepted local baseline.

Prepare records the independent dimensions in the publication manifest and
requires an explicit `--publication-method`; no single-method default is inferred.
Collect requires the receipt to carry the same declaration, including the
explicit `type_change_selection` string. Missing or different fields fail;
the coordinator may not infer a missing field from the prepared manifest. Recover
unfinished prior-version publications with their matching runtime before upgrading.
Raw structure and actual
preview geometry are checked separately; a missing, stale or wrong-target
geometry report blocks online acceptance. The existing `nodes`, `group`,
`text_shape` and `connector` contracts belong only to this native card layout,
not to a universal hard-coded sequence format or the local sequence acceptance
gate. Validated adapter rules are versioned in the runtime's delivery module
against the installed converter's fixture; do not widen the verified official
input range to make an experiment pass, nor credit a custom extension to the
official path.

New accepted revisions follow finalized commit ancestry to find the prior publication in the same target and scope. Host reads must match its bound expected_remote_digest before updating registered owned_objects; existing scene boards cannot be replaced or reassigned. Preserve retired scenes and unregistered nodes. An identical publication identity reuses verified evidence without another write. Finish/reconcile a previous incomplete publication first. A superseded run can collect final visual/structure review only for its already recorded, unchanged write; fresh or changed writes require the current accepted baseline.
