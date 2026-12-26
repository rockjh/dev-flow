"""汇总本地最小夹具四份 raw 的真实字段与 (b)/(c) 导出限制；只读。"""
from __future__ import annotations
import json
from pathlib import Path

here = Path(__file__).resolve().parent
out = {"variants": {}, "exports": {
    "a_image": {"status": "produced", "file": "local-frame.original.png", "note": "public whiteboard-cli -i local-frame.mmd -o ...; actual local PNG"},
    "b_image": {"status": "not_run", "note": "widen-frames.mjs only consumes/writes openapi raw; public CLI help only accepts DSL input types dsl/mermaid/svg, not openapi raw. Passing local-widened.raw.json to public CLI is rejected with code=4 (see local-widened.stdout.txt)."},
    "c_image": {"status": "not_run", "note": "same public-input limitation as (b); normalized raw and normalized+widened raw exist. public CLI on normalized raw rejected code=4 (local-normalized.stdout.txt)."},
    "a_b_c_semantic_svg": {"status": "not_run", "note": "whiteboard-cli 0.2.13 public help has only image/openapi target and no public semantic SVG export. This task did not patch or instrument the installed package."},
}}
for label, name in (("a_raw", "local-frame.raw.json"), ("b_raw", "local-widened.raw.json"),
                    ("c_normalized_raw", "local-normalized.raw.json"),
                    ("c_raw", "local-normalized-widened.raw.json")):
    raw = json.loads((here / name).read_text(encoding="utf-8"))
    frames = []
    for node in raw["nodes"]:
        if node.get("type") != "combined_fragment":
            continue
        meta = node["table"]["meta"]
        frames.append({"id": node["id"], "x": node["x"], "node_width": node["width"],
                       "node_height": node["height"], "col_sizes": meta["col_sizes"],
                       "row_sizes": meta["row_sizes"],
                       "top_style": node.get("style", {}),
                       "meta_style": meta.get("style", {}),
                       "cells": [{"row_index": c["row_index"], "col_index": c["col_index"],
                                  "text": c["text"]["text"], "font_size": c["text"].get("font_size"),
                                  "font_weight": c["text"].get("font_weight")}
                                 for c in node["table"]["cells"]]})
    out["variants"][label] = {"file": name, "frames": frames}

(here / "chain-matrix.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("ok", {k: len(v["frames"]) for k, v in out["variants"].items()})
