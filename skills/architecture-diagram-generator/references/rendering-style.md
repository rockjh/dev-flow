# Architecture rendering style

This file is the normative style reference for this Skill. It contains visual rules only; no business names, module names, colors beyond the shared palette or project-specific examples belong here.

## Local files: Mermaid flowchart LR

A local architecture diagram is a Mermaid `flowchart LR`. The first line is the exact `%%{init: ...}%%` directive built from these tokens (serialized as compact JSON):

- `theme: "base"`; `themeVariables`: `fontSize: "16px"`, `primaryColor: "#ffffff"`, `primaryTextColor: "#191919"`, `primaryBorderColor: "#191919"`, `lineColor: "#64748B"`, `edgeLabelBackground: "#ffffff"`, `clusterBkg: "#f5f3fc"`, `clusterBorder: "#c9c7cd"`, `textColor: "#191919"`.
- `flowchart`: `htmlLabels: true`, `curve: "basis"`, `nodeSpacing: 40`, `rankSpacing: 70`, `padding: 20`, `diagramPadding: 24`, `subGraphTitleMargin: {top: 8, bottom: 8}`.
- `themeCSS`: `path.edge-thickness-normal { stroke-width: 2.4px !important; } .marker { fill: #64748B !important; stroke: #64748B !important; }`.

Structure:

- One `subgraph` per layer that has at least one node, ordered caller → module → downstream → infra. Each subgraph title is a 20px bold HTML span; node text is a 26px icon line followed by the node name, using explicit `<br/>`. Responsibility descriptions are shown in the online DSL and Markdown, not in the local node label.
- Node borders: caller uses `#191919`; module uses `#1808BE`; downstream and infra use `#191919`; fill `#ffffff`; text `#191919`; `font-size: 15px`; `stroke-width: 1.5px`. Infrastructure nodes use the cylinder shape; other nodes use rectangles.
- Subgraph fills and titles: caller `#F7F8FA` / title `#191919`; module `#F5F3FC` / title `#1808BE`; downstream `#FCF3FB` / title `#D000AA`; infra `#F4F4F4` / title `#191919`. All subgraph borders are `#c9c7cd` at 1.2px.
- Edges: `-->` for one-way, `<-->` for bidirectional. The label sits on the edge (`-->|label|`). Long labels wrap with `<br/>`. Edge labels centered on their own connector with the Mermaid background are the reference style; the shared geometry checker's collision entry for that own-edge label is therefore allowed, while every other collision, text overlap, clipping or undersized text blocks delivery.
- Keep diagram content limited to the selected scope. Never invent missing layers, nodes, edges or labels.

The exact Python constants are in `src/toolkit/architecture_diagram_generator/rendering.py` (`FLOWCHART_STYLE`, `LAYER_PALETTE`, `ONLINE_PALETTE`, `LAYER_ORDER`, `LAYER_LABELS`). Change both together; the domain's tests assert the init directive contains the reference tokens and that local and online palettes stay separate.

## Feishu online whiteboard

When and only when the user explicitly authorizes a Feishu online document or whiteboard, follow `online-whiteboard.md`. The online style is the reference whiteboard's visual language, not the local Mermaid layout:

- Canvas: white; top title 34px bold `#191919`, optional subtitle 31px bold `#191919`.
- Each layer has a colored title pill: caller `#1808BE`, module `#191919`, downstream `#C900A6`, infra `#087969`; white bold 23px text. Layer frames are light fills with `#c9c7cd` borders and 12px radius: caller `#F5F3FC`, module `#F6F6F6`, downstream `#FCF3FB`, infra `#F0F9F6`.
- Node cards are white with a colored thin border (caller/module `#1808BE` or `#191919`; downstream `#191919`; infra `#191919` or `#087969`), 21px bold title, 19px regular description, optional 23-26px icon.
- Connectors are `#191919` solid, 1.5px, right-angle polyline with arrowheads; labels 18px regular `#191919`. The DSL builder uses `lineShape: rightAngle`, `lineColor: #191919`, `lineWidth: 1.5`, `endArrow: arrow` and `startArrow: arrow` only for bidirectional relations.
- The palette carries structural role only. Do not reuse a business-specific label, icon, organization name or screenshot from the reference in a generated project.

The shared DSL builder is `dsl_document(model)` in `rendering.py`; it is source-derived layout input for `whiteboard-cli`, never hand-edited native nodes. Online publication is a separate delivery: local acceptance does not imply online acceptance, and online success cannot substitute for local evidence.

## Validation

- Static: every node and edge cites evidence IDs that exist in the model; evidence anchors resolve in the frozen committed snapshot; endpoints exist; no self-loops; unique relation labels; style tokens present.
- Local render: use the shared `scripts/verify-layout.mjs` through the CLI. `passed` requires zero non-allowed collisions, text overlaps, clipped text and small text. Missing renderer → `not_run`.
- Online: re-export preview and raw nodes after writing, then compare type, labels, styles and geometry against the requested delivery type; stop on failure rather than switching diagram types.
