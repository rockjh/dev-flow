"""对本目录归档的既有平台回读 SVG/raw 生成只读几何报告；不联网。"""
from __future__ import annotations
import hashlib, json
from pathlib import Path
from toolkit.sequence_diagram_generator import svg_geometry

here = Path(__file__).resolve().parent
svg = (here / "saved-loop-readback.svg").read_text(encoding="utf-8")
raw = json.loads((here / "saved-loop-readback.raw.json").read_text(encoding="utf-8"))
report = svg_geometry.control_text_geometry(svg, raw)
facts = svg_geometry.platform_style_normalization_details(raw)
out = {
    "source": "existing saved read-back; copied read-only from the 2026-12-21 local evidence directory; no network call in this task",
    "inputs": {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
               for name in ("saved-loop-readback.svg", "saved-loop-readback.raw.json")},
    "control_text_geometry": report.as_dict(),
    "platform_style_normalization": facts,
}
(here / "geometry-report.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(report.status, len(report.problems), len(report.rows), len(facts["facts"]))
