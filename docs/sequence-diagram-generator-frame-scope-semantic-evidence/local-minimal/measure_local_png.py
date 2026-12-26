"""Measure local whiteboard-cli PNG ink row bands in title cells (actual pixels)."""
import json
from pathlib import Path
from PIL import Image

root = Path(__file__).resolve().parent
raw = json.loads((root / "local-frame.raw.json").read_text(encoding="utf-8"))
im = Image.open(root / "local-frame.original.png").convert("RGB")
scale = im.width / 608.0
print("png", im.size, "scale", scale)


def ink_rows(x0, x1, y0, y1, threshold=128):
    rows = []
    for y in range(int(y0), int(y1)):
        xs = [x for x in range(int(x0), int(x1)) if max(im.getpixel((x, y))) < threshold]
        if xs:
            rows.append((y, min(xs), max(xs), len(xs)))
    return rows


def bands(rows, gap=1):
    out, cur = [], []
    for r in rows:
        if cur and r[0] - cur[-1][0] > gap:
            out.append(cur)
            cur = []
        cur.append(r)
    if cur:
        out.append(cur)
    return [
        {"y0_px": a[0][0], "y1_px": a[-1][0], "x0_px": min(r[1] for r in a),
         "x1_px": max(r[2] for r in a), "dark_pixels": sum(r[3] for r in a)}
        for a in out
    ]


result = {"png": im.size, "scale": scale, "frames": []}
for node in raw["nodes"]:
    if node.get("type") != "combined_fragment":
        continue
    meta = node["table"]["meta"]
    title_h = meta["row_sizes"][0]
    width = meta["col_sizes"][0]
    x = node["x"]
    y = node["y"]
    # 只扫描表格内部，避开外框线；内边距取 6 个源坐标单位。
    left, right = x + 6, x + width - 6
    top, bottom = y + 2, y + title_h - 2
    rows = ink_rows(left * scale, right * scale, top * scale, bottom * scale)
    b = bands(rows)
    title = next(c["text"]["text"] for c in node["table"]["cells"] if c["row_index"] == 1)
    result["frames"].append({
        "id": node["id"], "title": title,
        "raw_box": {"x": x, "y": y, "width": width, "title_row_height": title_h},
        "scan_box_px": [left * scale, top * scale, right * scale, bottom * scale],
        "ink_bands": b, "band_count": len(b),
        "single_glyph_band_guess": all((band["x1_px"] - band["x0_px"]) <= 14 * scale for band in b),
    })
print(json.dumps(result, ensure_ascii=False, indent=2))
(root / "local-frame.original.measurement.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# 同步扫描下一个行（条件行）的顶部若干像素，验证不是只有标题。
result2 = {"frames": []}
for node in raw["nodes"]:
    if node.get("type") != "combined_fragment":
        continue
    meta = node["table"]["meta"]
    width = meta["col_sizes"][0]
    x, y = node["x"], node["y"]
    ycond = y + meta["row_sizes"][0]
    rows = ink_rows((x + 6) * scale, (x + width - 6) * scale, (ycond + 2) * scale, (ycond + 260) * scale)
    b = bands(rows)
    cond = next(c["text"]["text"] for c in node["table"]["cells"] if c["row_index"] == 2)
    result2["frames"].append({"id": node["id"], "condition": cond, "ink_bands": b})
(root / "local-frame.original.condition-measurement.json").write_text(
    json.dumps(result2, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
