"""控制框标题/条件文字的真实 SVG 几何检查；只读输入，不联网、不写画板。

本模块只使用标准库解析实际 SVG 的 <text>/<tspan> 行结构，并以同一次 raw 导出里的
``combined_fragment`` 表格行作为标题/条件文案的绑定依据。它不依赖浏览器碰撞测量，
也不从 raw 的 font_size 或列宽反推渲染结果：逐字纵排的结论只来自 SVG 文本被拆成
多行、每行只有一个可见字符且基线逐行下移这一实际结构。

限制与失败行为：

* 只覆盖 ``alt`` / ``opt`` / ``loop`` 控制框的首行标题和其余条件/分支行。
* 找不到对应 frame id 的 SVG 组、文案对不上、文本为空、行基线无法解析或 SVG 内出现
  当前未实现的 ``foreignObject`` 文字时，返回“无法验证”的问题而不是静默通过。
* ``bbox`` 是由实际 SVG 行基线、起始 x 和字号估算的布局盒，仅用于报告定位，不是
  浏览器渲染像素框；真正的逐字纵排判定不依赖这个估算。
* ``platform_style_normalization_*`` 只报告 raw 自身可复核的顶层/表元样式事实，
  不判定是谁清空的，也不参与控制框文字几何的通过/失败。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import re
import unicodedata
import xml.etree.ElementTree as ET

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
CONTROL_FRAME_KINDS = frozenset({"alt", "opt", "loop"})
CONTROL_TEXT_GEOMETRY_BASIS = "actual-svg-text-tspans-line-baselines"
CONTROL_TEXT_GEOMETRY_BASIS_VERSION = "1"
# 与 plan §2.4/§5.1 的原始缺陷对应：至少 3 行、每一行只有一个可见字符。
# 两个字各占一行的短条件（例如“满\n足”）不按逐字纵排处理，避免把自然的短行误报。
VERTICAL_STACK_MIN_LINES = 3

_TITLE_ROLE = "title"
_CONDITION_ROLE = "condition"
_SKIP_TAGS = frozenset({"defs", "marker", "clippath", "mask", "pattern", "symbol", "title", "desc", "script", "style"})
_UNVERIFIED = "unverified"
_PASSED = "passed"
_FAILED = "failed"
_NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class SvgTextLine:
    """实际 SVG <text> 中的一行文字及其局部坐标。"""

    index: int
    text: str
    x: float | None
    baseline_y: float | None
    font_size: float | None
    character_count: int
    single_glyph: bool


@dataclass(frozen=True)
class ControlTextRowGeometry:
    """一个 combined_fragment 标题/条件行与对应 SVG 文本的核对明细。"""

    frame_id: str
    frame_kind: str
    role: str
    row_index: int | None
    raw_text: str
    svg_text: str
    line_count: int
    single_glyph_lines: int
    lines: tuple[SvgTextLine, ...]
    layout_bbox: dict[str, float | str] | None
    vertical_character_stacking: bool
    status: str
    problems: tuple[str, ...]

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ControlTextGeometryReport:
    """控制框文字几何总报告；每个专项问题和无法验证原因均独立保存。"""

    status: str
    measurement_basis: str
    targets: int
    rows: tuple[ControlTextRowGeometry, ...]
    problems: tuple[str, ...]

    def as_dict(self) -> dict:
        return asdict(self)


def _local(tag: object) -> str:
    """去掉 ElementTree 的命名空间前缀，兼容带前缀和带默认 xmlns 的 SVG。"""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _length(value: object, font_size: float | None = None) -> float | None:
    """解析导出器实际使用的 px/无单位/em 长度；不支持的写法返回 None。"""
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("px"):
            number = float(text[:-2].strip())
        elif text.endswith("em"):
            number = float(text[:-2].strip())
            if font_size is None:
                return None
            number *= font_size
        else:
            number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _style_property(element: ET.Element, name: str) -> str | None:
    """读取内联 style 的单个属性（实际导出一般用 SVG 属性）。"""
    style = element.get("style", "")
    for item in style.split(";"):
        key, separator, value = item.partition(":")
        if separator and key.strip().lower() == name:
            return value.strip()
    return None


def _font_size(element: ET.Element, inherited: float | None) -> float | None:
    value = element.get("font-size")
    if value is None:
        value = _style_property(element, "font-size")
    if value is None:
        return inherited
    parsed = _length(value, inherited)
    return parsed if parsed is not None and parsed > 0 else inherited


def _vertical_writing(element: ET.Element) -> bool:
    """SVG 显式声明竖排时也是不可读的控制框标签，交给同一专项报告。"""
    for item in [element, *list(element.iter())[1:]]:
        for value in (item.get("writing-mode"), _style_property(item, "writing-mode")):
            if value and value.strip().lower() in {"vertical-rl", "vertical-lr", "tb", "tb-rl"}:
                return True
    return False


@dataclass(frozen=True)
class _Run:
    text: str
    x: float | None
    baseline_y: float | None
    font_size: float | None


def _collect_runs(element: ET.Element, x: float | None, baseline_y: float | None,
                  font_size: float | None, runs: list[_Run], unsupported: list[str]) -> None:
    """按实际 SVG 树收集文本 run 和其继承后的 x/基线 y/字号。"""
    tag = _local(element.tag)
    if not tag or tag in {"defs", "title", "desc", "script", "style"}:
        return
    current_font = _font_size(element, font_size)
    current_x = x
    current_y = baseline_y
    if element.get("x") is not None:
        parsed = _length(element.get("x"), current_font)
        if parsed is None:
            unsupported.append(f"<{tag}> 的 x 属性无法解析：{element.get('x')!r}")
        else:
            current_x = parsed
    if element.get("y") is not None:
        parsed = _length(element.get("y"), current_font)
        if parsed is None:
            unsupported.append(f"<{tag}> 的 y 属性无法解析：{element.get('y')!r}")
        else:
            current_y = parsed
    if element.get("dy") is not None:
        parsed = _length(element.get("dy"), current_font)
        if parsed is None or current_y is None:
            unsupported.append(f"<{tag}> 的 dy 属性无法解析或缺少基线：{element.get('dy')!r}")
        else:
            current_y += parsed
    if element.get("dx") is not None:
        parsed = _length(element.get("dx"), current_font)
        if parsed is None or current_x is None:
            unsupported.append(f"<{tag}> 的 dx 属性无法解析或缺少起点：{element.get('dx')!r}")
        else:
            current_x += parsed

    if element.text and element.text.strip():
        runs.append(_Run(element.text, current_x, current_y, current_font))
    for child in element:
        _collect_runs(child, current_x, current_y, current_font, runs, unsupported)
        # tail 属于父元素的坐标状态。纯排版换行/缩进不属于可见文字。
        if child.tail and child.tail.strip():
            runs.append(_Run(child.tail, current_x, current_y, current_font))


@dataclass
class _LineDraft:
    text: str
    x: float | None
    baseline_y: float | None
    font_size: float | None


def _draft_lines(text_element: ET.Element) -> tuple[list[_LineDraft], list[str]]:
    """把 <text> 实际子节点整理成视觉行；同一基线上的多个 run 归为一行。"""
    runs: list[_Run] = []
    unsupported: list[str] = []
    _collect_runs(text_element, None, None, None, runs, unsupported)
    drafts: list[_LineDraft] = []
    for run in runs:
        sample = "".join(run.text.split())
        if not sample:
            continue
        baseline = run.baseline_y
        font = run.font_size
        if drafts:
            previous = drafts[-1]
            tolerance = max(0.01, 0.2 * (font or previous.font_size or 1.0))
            if (baseline is not None and previous.baseline_y is not None
                    and abs(baseline - previous.baseline_y) <= tolerance):
                previous.text += run.text
                previous.font_size = previous.font_size or font
                x_values = [value for value in (previous.x, run.x) if value is not None]
                previous.x = min(x_values) if x_values else None
                continue
        drafts.append(_LineDraft(run.text, run.x, baseline, font))
    # 去掉 XML 缩进形成的首尾空白，保留一行内部的自然空格。
    cleaned: list[_LineDraft] = []
    for draft in drafts:
        line_text = draft.text.strip()
        if line_text:
            cleaned.append(_LineDraft(line_text, draft.x, draft.baseline_y, draft.font_size))
    return cleaned, unsupported


def _character_count(text: str) -> int:
    return len("".join(text.split()))


def _estimated_advance(text: str, font_size: float | None) -> float:
    """仅用于报告中的布局盒估算；不参与纵排判定，也不是渲染像素测量。"""
    size = font_size or 14.0
    total = 0.0
    for character in text:
        if character.isspace():
            total += 0.33 * size
        elif unicodedata.east_asian_width(character) in {"W", "F", "A"}:
            total += 1.0 * size
        else:
            # 拉丁字符按常见平均宽度估算，和真实字体字形宽度可能略有出入。
            total += 0.6 * size
    return total


def _layout_bbox(lines: tuple[SvgTextLine, ...]) -> dict[str, float | str] | None:
    if not lines or any(line.x is None for line in lines):
        return None
    top = min(line.baseline_y - 0.9 * (line.font_size or 14.0) for line in lines if line.baseline_y is not None)
    bottom = max(line.baseline_y + 0.25 * (line.font_size or 14.0) for line in lines if line.baseline_y is not None)
    left = min(line.x for line in lines if line.x is not None)
    right = max(line.x + _estimated_advance(line.text, line.font_size)
                for line in lines if line.x is not None)
    return {"x": round(left, 3), "y": round(top, 3), "width": round(right - left, 3),
            "height": round(bottom - top, 3), "basis": "estimated-from-actual-svg-lines"}


def _svg_lines(text_element: ET.Element) -> tuple[tuple[SvgTextLine, ...], list[str]]:
    drafts, unsupported = _draft_lines(text_element)
    lines: list[SvgTextLine] = []
    for index, draft in enumerate(drafts):
        count = _character_count(draft.text)
        lines.append(SvgTextLine(index=index, text=draft.text, x=draft.x,
                                 baseline_y=draft.baseline_y, font_size=draft.font_size,
                                 character_count=count, single_glyph=count == 1))
    if not lines:
        unsupported.append("SVG <text> 没有可见文字")
    for line in lines:
        if line.baseline_y is None:
            unsupported.append(f"SVG 文本行缺少可解析的 y/基线：{line.text!r}")
    return tuple(lines), unsupported


def _vertical_stacking(lines: tuple[SvgTextLine, ...]) -> bool:
    """逐字纵排：至少三行、每行仅一个非空白字符、基线逐行下移。"""
    if len(lines) < VERTICAL_STACK_MIN_LINES:
        return False
    if any(line.character_count != 1 for line in lines):
        return False
    baselines = [line.baseline_y for line in lines]
    if any(value is None for value in baselines):
        return False
    return all(later > earlier for earlier, later in zip(baselines, baselines[1:]))


def _visible(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _raw_items(raw_nodes: object) -> list[dict] | None:
    if isinstance(raw_nodes, dict):
        raw_nodes = raw_nodes.get("nodes")
    if not isinstance(raw_nodes, (list, tuple)) or any(not isinstance(item, dict) for item in raw_nodes):
        return None
    return list(raw_nodes)


def _cells(frame: dict) -> list[dict] | None:
    table = frame.get("table")
    if not isinstance(table, dict):
        return None
    cells = table.get("cells")
    if not isinstance(cells, list):
        return None
    selected: list[dict] = []
    for cell in cells:
        if not isinstance(cell, dict):
            return None
        row, column = cell.get("row_index"), cell.get("col_index")
        if isinstance(row, bool) or not isinstance(row, int) or row < 1:
            return None
        if column != 1:
            text = (cell.get("text") or {}).get("text") if isinstance(cell.get("text"), dict) else ""
            if isinstance(text, str) and text.strip():
                # 当前适配器仅覆盖单列控制框表格；多列有文字时无法可靠绑定标题/条件。
                return None
            continue
        text_value = cell.get("text")
        text = text_value.get("text") if isinstance(text_value, dict) else None
        if not isinstance(text, str):
            return None
        selected.append({"row_index": row, "text": text})
    selected.sort(key=lambda item: item["row_index"])
    return selected


def _title_kind(text: str) -> str | None:
    stripped = re.sub(r"^[\[【（(]\s*|\s*[\]】）)]$", "", text.strip()).strip().lower()
    return stripped if stripped in CONTROL_FRAME_KINDS else None


def _find_frame_group(root: ET.Element, frame_id: str) -> list[ET.Element]:
    return [element for element in root.iter() if element.get("id") == frame_id]


def _frame_text_nodes(group: ET.Element, frame_id: str, other_frame_ids: set[str]) -> tuple[list[ET.Element], list[str]]:
    """只取该控制框自己的文字；嵌套子框的文字归属于子框，不重复归到父框。"""
    found: list[ET.Element] = []
    unsupported: list[str] = []

    def visit(element: ET.Element, is_root: bool = False) -> None:
        tag = _local(element.tag)
        if not tag or tag in _SKIP_TAGS:
            return
        if not is_root and element.get("id") in other_frame_ids and element.get("id") != frame_id:
            return
        if tag == "text":
            found.append(element)
            return
        if tag == "foreignobject":
            unsupported.append(f"控制框 {frame_id} 含 foreignObject 文字；当前无法从 SVG 树确认其逐行几何")
            return
        for child in element:
            visit(child)

    visit(group, True)
    return found, unsupported


def _problem_for_row(row: ControlTextRowGeometry) -> str:
    baselines = [line.baseline_y for line in row.lines]
    label = "标题" if row.role == _TITLE_ROLE else f"条件/分支行（row_index={row.row_index}）"
    return (f"控制框 {row.frame_id} 的{label}文案 {row.raw_text!r} 被排成 {row.line_count} 行，"
            f"单字符行 {row.single_glyph_lines}/{row.line_count}，"
            f"SVG 基线 y={baselines!r}，布局盒={row.layout_bbox!r}：逐字纵排，不是可读的横排/语义多行")


def _analyze_row(frame_id: str, frame_kind: str, role: str, row_index: int | None,
                 raw_text: str, lines: tuple[SvgTextLine, ...], svg_text: str) -> ControlTextRowGeometry:
    vertical = _vertical_stacking(lines)
    row = ControlTextRowGeometry(
        frame_id=frame_id, frame_kind=frame_kind, role=role, row_index=row_index,
        raw_text=raw_text, svg_text=svg_text, line_count=len(lines),
        single_glyph_lines=sum(line.single_glyph for line in lines), lines=lines,
        layout_bbox=_layout_bbox(lines), vertical_character_stacking=vertical,
        status=_FAILED if vertical else _PASSED, problems=())
    if not vertical:
        return row
    from dataclasses import replace
    return replace(row, problems=(_problem_for_row(row),))


def _unverified_report(problem: str, *, targets: int = 0) -> ControlTextGeometryReport:
    return ControlTextGeometryReport(status=_UNVERIFIED, measurement_basis=CONTROL_TEXT_GEOMETRY_BASIS,
                                     targets=targets, rows=(), problems=(problem,))


def control_text_geometry(svg_text: str, raw_nodes: object = None) -> ControlTextGeometryReport:
    """独立核对控制框标题/条件文字在真实 SVG 中的逐字纵排风险。

    参数 ``svg_text`` 是实际读回的 SVG 文本；``raw_nodes`` 可以是节点列表，或含
    ``nodes`` 的 raw 字典。两者必须能把同一 raw 控制框 id 的标题/条件行与实际 SVG
    文本逐字绑定。缺少绑定或不可解析时返回 ``status='unverified'`` 与问题明细，
    不当作通过。``status='not_applicable'`` 仅表示 raw 中没有目标控制框，不是对
    任何未被识别控制框的通过。
    """
    if not isinstance(svg_text, str) or not svg_text.strip():
        return _unverified_report("控制框文字几何无法验证：SVG 文本为空或不是字符串")
    try:
        root = ET.fromstring(svg_text)
    except (ET.ParseError, ValueError, TypeError) as error:
        return _unverified_report(f"控制框文字几何无法验证：SVG 无法解析（{error}）")
    if _local(root.tag) != "svg":
        return _unverified_report("控制框文字几何无法验证：解析结果根元素不是 SVG")
    if raw_nodes is None:
        return _unverified_report("控制框文字几何无法验证：缺少 raw_nodes，无法核验控制框标题/条件绑定")
    items = _raw_items(raw_nodes)
    if items is None:
        return _unverified_report("控制框文字几何无法验证：raw_nodes 不是可识别的节点列表或含 nodes 的 raw 字典")

    frames = [item for item in items if item.get("type") == "combined_fragment"]
    candidates: list[tuple[dict, str, list[dict]]] = []
    problems: list[str] = []
    for frame in frames:
        frame_id = frame.get("id")
        if not isinstance(frame_id, str) or not frame_id.strip():
            problems.append("控制框文字几何无法验证：combined_fragment 缺少可用于绑定的 id")
            continue
        cells = _cells(frame)
        if cells is None:
            problems.append(f"控制框文字几何无法验证：{frame_id} 的 table.cells 不是可识别的单列表格结构")
            continue
        title_cells = [cell for cell in cells if cell["row_index"] == 1]
        if not title_cells:
            problems.append(f"控制框文字几何无法验证：{frame_id} 缺少首行标题单元格")
            continue
        title_text = title_cells[0]["text"]
        if not title_text.strip():
            problems.append(f"控制框文字几何无法验证：{frame_id} 的首行标题为空，无法确认 alt/opt/loop 绑定")
            continue
        kind = _title_kind(title_text)
        if kind is None:
            # par、critical 等不属于本专项范围；不把它们错当成 alt/opt/loop。
            continue
        candidates.append((frame, kind, cells))

    if not candidates:
        if problems:
            return ControlTextGeometryReport(status=_UNVERIFIED, measurement_basis=CONTROL_TEXT_GEOMETRY_BASIS,
                                             targets=0, rows=(), problems=tuple(problems))
        return ControlTextGeometryReport(status=_NOT_APPLICABLE, measurement_basis=CONTROL_TEXT_GEOMETRY_BASIS,
                                         targets=0, rows=(), problems=())

    all_frame_ids = {item.get("id") for item in frames if isinstance(item.get("id"), str)}
    rows: list[ControlTextRowGeometry] = []
    unverified_details: list[str] = []
    for frame, kind, cells in candidates:
        frame_id = frame["id"]
        matches = _find_frame_group(root, frame_id)
        if len(matches) != 1 or _local(matches[0].tag) != "g":
            unverified_details.append(
                f"控制框文字几何无法验证：raw 控制框 {frame_id}（{kind}）在 SVG 中"
                f"{'缺少唯一的 <g id> 对应组' if len(matches) != 1 else '对应元素不是 <g> 组'}，无法绑定标题/条件文本")
            continue
        group = matches[0]
        text_elements, unsupported = _frame_text_nodes(group, frame_id, all_frame_ids)
        if unsupported:
            unverified_details.extend(f"控制框文字几何无法验证：{item}" for item in unsupported)
            continue
        parsed: list[tuple[ET.Element, tuple[SvgTextLine, ...], str]] = []
        parse_issues: list[str] = []
        for element in text_elements:
            if _vertical_writing(element):
                # 显式 writing-mode 同样不是正常的逐行横排，保留为独立失败证据。
                lines, issues = _svg_lines(element)
                parsed.append((element, lines, "".join(line.text for line in lines)))
                parse_issues.extend(issues)
                continue
            lines, issues = _svg_lines(element)
            parsed.append((element, lines, "".join(line.text for line in lines)))
            parse_issues.extend(issues)
        if parse_issues:
            unverified_details.append(
                f"控制框文字几何无法验证：控制框 {frame_id} 的 SVG 文本结构不能确认实际行几何："
                + "；".join(dict.fromkeys(parse_issues)))
            continue
        expected = [("title", 1, cells[0]["text"])]
        expected.extend((_CONDITION_ROLE, cell["row_index"], cell["text"]) for cell in cells[1:] if cell["text"].strip())
        used: set[int] = set()
        cursor = 0
        frame_bad = False
        frame_rows: list[ControlTextRowGeometry] = []
        for role, row_index, raw_text in expected:
            match_index = None
            for index in range(cursor, len(parsed)):
                if re.sub(r"\s+", "", parsed[index][2]) == re.sub(r"\s+", "", raw_text):
                    match_index = index
                    break
            if match_index is None:
                label = "首行标题" if role == _TITLE_ROLE else f"条件/分支行 row_index={row_index}"
                unverified_details.append(
                    f"控制框文字几何无法验证：控制框 {frame_id}（{kind}）的{label}文案 {raw_text!r} "
                    "在对应 SVG 组内找不到同文案文本；拒绝把未绑定文字当作通过")
                frame_bad = True
                break
            used.add(match_index)
            cursor = match_index + 1
            element, lines, svg_text = parsed[match_index]
            row = _analyze_row(frame_id, kind, role, row_index if role == _CONDITION_ROLE else None,
                               raw_text, lines, svg_text)
            if _vertical_writing(element):
                problem = (f"控制框 {frame_id} 的{'标题' if role == _TITLE_ROLE else '条件/分支行'}文案 "
                           f"{raw_text!r} 使用 SVG writing-mode 竖向排版，不是可读的横排/语义多行")
                row = ControlTextRowGeometry(
                    frame_id=row.frame_id, frame_kind=row.frame_kind, role=row.role,
                    row_index=row.row_index, raw_text=row.raw_text, svg_text=row.svg_text,
                    line_count=row.line_count, single_glyph_lines=row.single_glyph_lines,
                    lines=row.lines, layout_bbox=row.layout_bbox, vertical_character_stacking=True,
                    status=_FAILED, problems=(problem,) + row.problems)
            frame_rows.append(row)
        if frame_bad:
            continue
        if used != set(range(len(parsed))):
            extras = [parsed[index][2] for index in range(len(parsed)) if index not in used]
            unverified_details.append(
                f"控制框文字几何无法验证：控制框 {frame_id}（{kind}）内存在未绑定到 raw 标题/条件行的 SVG 文本 {extras!r}")
            continue
        # 一个控制框只有全部标题/条件行都已绑定，才把它的明细视为已验证的证据；
        # 缺行或有多余未绑定文字时不会留下半份看似通过的行报告。
        rows.extend(frame_rows)
        problems.extend(problem for row in frame_rows for problem in row.problems)

    problems = list(dict.fromkeys(problems + unverified_details))
    status = _FAILED if any(row.status == _FAILED for row in rows) else (_UNVERIFIED if problems else _PASSED)
    return ControlTextGeometryReport(status=status, measurement_basis=CONTROL_TEXT_GEOMETRY_BASIS,
                                     targets=len(candidates), rows=tuple(rows), problems=tuple(problems))


def control_text_geometry_problems(svg_text: str, raw_nodes: object = None) -> list[str]:
    """返回控制框标题/条件文字几何问题（逐字纵排或无法验证）；通过时为空列表。"""
    return list(control_text_geometry(svg_text, raw_nodes).problems)


def platform_style_normalization_details(raw_nodes: object) -> dict:
    """只读取 raw 的样式事实，不修改 normalizer，也不把事实当作几何通过。

    观察目标：``combined_fragment.style`` 为空/缺失，而 ``table.meta.style`` 仍保留
    样式字段。是否由平台清空需要与写入前 raw 对照，本函数自身不归因。
    """
    items = _raw_items(raw_nodes)
    if items is None:
        return {"status": "invalid", "facts": [], "frames": [],
                "reason": "raw_nodes 不是可识别的节点列表或含 nodes 的 raw 字典"}
    frames = []
    facts: list[str] = []
    for frame in items:
        if frame.get("type") != "combined_fragment":
            continue
        frame_id = str(frame.get("id", "combined_fragment"))
        has_top = "style" in frame
        top_style = frame.get("style")
        top_empty = (not has_top) or top_style is None or top_style == {}
        table = frame.get("table") if isinstance(frame.get("table"), dict) else {}
        meta = table.get("meta") if isinstance(table.get("meta"), dict) else {}
        meta_style = meta.get("style") if isinstance(meta.get("style"), dict) else {}
        meta_border = {key: meta_style[key] for key in ("border_color", "border_width", "border_style")
                       if key in meta_style}
        observed = bool(top_empty and meta_style)
        frames.append({
            "frame_id": frame_id,
            "top_level_style_state": ("missing" if not has_top else "empty" if top_empty else "present"),
            "table_meta_style_present": bool(meta_style),
            "table_meta_border": meta_border,
            "observed": observed,
        })
        if observed:
            border_text = "、".join(f"{key}={value!r}" for key, value in meta_border.items())
            facts.append(
                f"{frame_id}：combined_fragment.style "
                f"{'缺失' if not has_top else '为空'}，table.meta.style 仍保留"
                f"{'（' + border_text + '）' if border_text else '字段'}；"
                "这是独立的顶层/表元样式归一化事实，不代表控制框标题可读或几何通过")
    return {"status": "observed" if facts else "not_observed", "facts": facts,
            "frames": frames}


def platform_style_normalization_facts(raw_nodes: object) -> list[str]:
    """返回可单独写入报告的样式清空事实；几何问题由另一函数独立给出。"""
    return list(platform_style_normalization_details(raw_nodes)["facts"])


__all__ = [
    "CONTROL_FRAME_KINDS",
    "CONTROL_TEXT_GEOMETRY_BASIS",
    "CONTROL_TEXT_GEOMETRY_BASIS_VERSION",
    "VERTICAL_STACK_MIN_LINES",
    "ControlTextGeometryReport",
    "ControlTextRowGeometry",
    "SvgTextLine",
    "control_text_geometry",
    "control_text_geometry_problems",
    "platform_style_normalization_details",
    "platform_style_normalization_facts",
]
