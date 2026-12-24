# Feishu online whiteboard handoff

Only when the user explicitly authorizes creating or updating a Feishu online document or whiteboard with an architecture diagram from this Skill, use the installed user-level `lark-doc` and `lark-whiteboard` Skills for authentication, target resolution, writes and read-back acceptance. A Feishu URL alone is not write authority and is never an input or publication target of the devflow CLI. The devflow CLI is local only: it does not authenticate to or write Feishu.

## Source-derived online style

The online style is the reference Feishu whiteboard's visual language, distinct from the local Mermaid style:

- Canvas white; top title 34px bold `#191919`; optional subtitle 31px bold.
- Colored layer title pills: caller `#1808BE`, module `#191919`, downstream `#C900A6`, infra `#087969`; white bold 23px labels.
- Layer frames with 12px radius and `#c9c7cd` borders: caller `#F5F3FC`, module `#F6F6F6`, downstream `#FCF3FB`, infra `#F0F9F6`.
- White node cards with colored thin borders, 21px bold title, 19px regular description, optional 23-26px icon.
- Connectors `#191919` solid 1.5px right-angle polylines with line arrows; edge labels 18px regular `#191919`.
- The palette carries structural role only. Never copy business labels, icons, organization names or screenshots from the reference into generated output.

Build the layout input from the frozen model with `dsl_document(model)` in the domain's `rendering.py`. Do not hand-edit native nodes or hand-write raw whiteboard JSON. Convert with the installed `whiteboard-cli` (the version the installed `lark-whiteboard` Skill requires) to `openapi` raw nodes, write with `lark-cli whiteboard +update --input_format raw` under the `lark-whiteboard` ownership and overwrite gates, then re-export preview and raw nodes to verify.

Online publication is a separate delivery type from local Mermaid. A successful local verify/accept does not authorize or prove online delivery; online failure does not permit switching to another diagram type or claiming the local diagram completed the online goal. Report local and online status separately. Never claim a write or read-back you did not perform.
