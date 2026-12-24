# Native converter fixture

`whiteboard-cli-0.2.13.json` is an actual local OpenAPI export made by the installed whiteboard-cli 0.2.13 on 2026-10-08. Input is the built-in layout of `def flow(x): if x: return True; return False` in app.py. It exercises zero-radius rectangle export, rich-text bold inheritance, caption styles and omitted container parents. It contains no online publication or host execution record.

`whiteboard-cli-sequence-frames.mmd` and `whiteboard-cli-sequence-frames.json` are a source sample and its actual local `--to openapi` export by the installed whiteboard-cli 0.2.13, captured while implementing horizontal frame spacing. They contain a `loop` with nested `alt` and `opt`, and exercise native `combined_fragment` table widths. The JSON is the converter's pre-widening fixture, never an edited online export or online acceptance evidence.

Container and relative-coordinate normalization follows the official board-v1 data-structure specification checked during implementation. Tests use synthetic export receipts only to exercise rejection rules; they are not online acceptance evidence.

# Recorded analysis facts

`recorded-facts.json` holds the real output of the Python language adapter that existed before commit `1c80a02` removed the local analysis layer. It was produced by running that adapter in a throwaway worktree at that commit, so domain tests replay analyzer facts instead of hand-written ones. Each entry records the source text, its committed path, the declared entry name and the serialized `ScopeAnalysis`. The production flow obtains the same shapes from a host sub-agent; nothing in the CLI re-derives them.

`whiteboard-cli-sequence-{async,par,self,br}.mmd/.json` are neutral synthetic inputs and actual local `whiteboard-cli 0.2.13 --to openapi` exports, captured in the task's temporary probe directory on 2026-12-20. They cover async delivery arrows, parallel/branch labels, self calls and explicitly wrapped labels. The JSON is the unmodified converter export, not a real platform read-back or online verification.

`whiteboard-cli-sequence-activation-{blocked,split}.mmd/.json` are local synthetic exports for the activation geometry gate. The first covers a cross-lane message occluded by a long intermediate activation; the second splits that processing window around the message. Neither fixture contains an online write or online verification receipt.

`whiteboard-cli-sequence-{nested,triple,short-self}.mmd/.json` are neutral synthetic inputs converted by the installed whiteboard-cli 0.2.13 `--to openapi --format json`. They capture the real activation geometry for same-actor nested activation (each `activate` produces its own bar, at depths 2 and 3) and for a short activation opened after a self-call (its bar starts 50 units below the self-call anchor and covers no message). Their JSON is the unmodified converter export; it is not an edited online export or online acceptance evidence. The adapter derives the expected coverage from the converter's drawing cursor, not from a fixed padding constant.

# Activation coverage and edge padding

Every `.mmd` fixture activates all declared participants, including actors, and keeps each message sender and receiver inside its activation bar. The `.json` files stay the raw, unmodified converter exports; `delivery.normalize_activation_edges` must be applied to a copy before the default `native_sequence_report(mermaid, nodes)` gate. That gate requires every activation covering the first message to start 20 native units above it and every activation covering the last message to end 20 native units below it, while other bars keep their raw coordinates unless a short covering bar needs the minimum readable height below. Raw fixtures are therefore expected to pass only `require_edge_padding=False`; the blocked fixture still fails `native.cross_lane_activation` after normalization. These fixtures are local converter evidence, not online read-back or online acceptance evidence.

The normalizer also guarantees `ACTIVATION_MIN_HEIGHT = 40` for every bar covering a message, expanding a short bar outward without changing its covered message IDs. Bars with no message coverage, including the converter's short bar after a self-call, stay unchanged. `native.activation_min_height` is part of the default post-normalization gate; the raw structural-only check does not require it.

# Activation overlap fixtures

`whiteboard-cli-sequence-same-alias-002.mmd` and `.json` are copied from the accepted package's `Mermaid/002.mmd` and online read-back `线上证据/002-online.raw.json` (read-only, newline-normalized; the test does not depend on the package path). They preserve 002's two overlapping activation windows for each repeated alias: 5 same-lane overlap pairs, each y-overlap 40 and x-overlap 30, reported by `native.activation_overlap` even with `require_edge_padding=False`.

`whiteboard-cli-sequence-adjacent-padding.mmd` and `.json` are a neutral synthetic input and its unmodified local whiteboard-cli 0.2.13 export. Its two adjacent Service windows are exactly touching in the raw export and both cover the first message; expanding both to `first message y - 20` would overlap by 40. `normalize_activation_edges` must therefore raise a `ValueError` naming the conflicting bar and lifeline rather than emit overlapping bars, while `native.activation_overlap` still rejects any manually created overlap.

`whiteboard-cli-sequence-adjacent-safe-{2,3}.mmd` and `.json` are neutral synthetic inputs converted by the installed whiteboard-cli 0.2.13. They contain two/three same-lane windows with separate message spans (a `Note` and another participant's exchange between windows); the normalizer expands each outward without changing coverage, adding cross-lane occlusion, or creating a new overlap, and the default gate and idempotence pass.
