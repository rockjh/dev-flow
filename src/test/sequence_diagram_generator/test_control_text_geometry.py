"""控制框标题/条件逐字纵排的独立几何回归。

除最后一个用例读取已归档的真实 SVG/raw 外，其余 SVG 都是按 0.2.13 实际导出的
<text><tspan><tspan> 行结构手写的中性合成夹具，不是真实线上验收。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from toolkit.sequence_diagram_generator import svg_geometry

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = ROOT / "docs/sequence-diagram-generator-frame-scope-semantic-evidence/existing-saved-readback"

TEXT_ATTRS = ('font-size="14" font-family="Noto Sans SC" font-weight="bold" '
              'fill="#1f2329" text-anchor="start" dominant-baseline="alphabetic"')
X = 8.0
BASELINE = 24.471
LINE_STEP = 20.272


def raw_frame(identifier: str, rows: list[str], *, frame_kind: str = "alt") -> dict:
    """一份与 whiteboard-cli --to openapi 节点形状一致的最小合成控制框。"""
    cells = [{"row_index": index, "col_index": 1, "text": {"text": text}}
             for index, text in enumerate(rows, 1)]
    return {
        "id": identifier, "type": "combined_fragment", "x": 230, "y": 100,
        "width": 320, "height": 0, "style": {"border_color": "#bbbfc4"},
        "table": {"meta": {"col_num": 1, "row_num": len(rows), "col_sizes": [320],
                           "row_sizes": [36] + [120] * (len(rows) - 1),
                           "style": {"border_width": "narrow", "border_style": "solid"}},
                  "cells": cells},
    }


def raw_nodes(*frames: dict) -> dict:
    return {"nodes": list(frames)}


def one_line_text(text: str) -> str:
    """一整个可读文案在同一基线：一个外层行 tspan，内层是完整字符串。"""
    return (f'<text {TEXT_ATTRS} x="{X}"><tspan x="{X}" y="{BASELINE}">'
            f'<tspan x="{X}">{escape(text)}</tspan></tspan></text>')


def separate_texts(*texts: str, starts: list[float] | None = None) -> str:
    """同一控制框里的多个 <text>，每个是完整的一行可读文案（不是一字一行）。"""
    return "".join(text if starts is None else
                   text.replace(f'y="{BASELINE}"', f'y="{starts[index]}"', 1)
                   for index, text in enumerate(texts))


def multiline_text(lines: list[str], *, x: float = X) -> str:
    """正常语义多行：每个实际行包含完整的一段文字，不是一个字符一行。"""
    spans = "".join(
        f'<tspan x="{x}" y="{BASELINE + index * LINE_STEP}">'
        f'<tspan x="{x}" text-anchor="start">{escape(line)}</tspan></tspan>'
        for index, line in enumerate(lines))
    return f'<text {TEXT_ATTRS} x="{x}">{spans}</text>'


def stacked_text(text: str, *, x: float = X) -> str:
    """逐字纵排：每个可见字符独占一个 tspan 行，基线逐行下移（真实导出的形状）。"""
    spans = []
    for index, character in enumerate(text):
        spans.append(f'<tspan x="{x}" y="{BASELINE + index * LINE_STEP}">'
                     f'<tspan x="{x + index * 0.01}" text-anchor="start">{escape(character)}</tspan></tspan>')
    return f'<text {TEXT_ATTRS} x="{x}">{"".join(spans)}</text>'


def frame_group(identifier: str, texts: list[str], *, transform: str = "translate(230, 100)") -> str:
    return f'<g id="{escape(identifier)}" transform="{transform}"><g>' + "".join(texts) + "</g></g>"


def svg(*groups: str, defs: str = "") -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" '
            'viewBox="0 0 800 600"><defs>' + defs + "</defs>" + "".join(groups) + "</svg>")


def problems(document: str, raw: object) -> list[str]:
    return svg_geometry.control_text_geometry_problems(document, raw)


@pytest.mark.parametrize(
    ("kind", "title", "condition"),
    [("alt", "alt", "[条件满足]"), ("opt", "opt", "[仅服务方处理]"), ("loop", "loop", "[每个批次]")],
)
def test_alt_opt_loop_title_and_condition_stacked_characters_are_reported(kind, title, condition):
    frame = raw_frame("f1", [title, condition], frame_kind=kind)
    document = svg(frame_group("f1", [stacked_text(title), stacked_text(condition, x=8)]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "failed"
    assert report.measurement_basis == svg_geometry.CONTROL_TEXT_GEOMETRY_BASIS
    assert report.targets == 1
    assert len(report.problems) == 2
    assert [row.role for row in report.rows] == ["title", "condition"]
    assert [row.frame_kind for row in report.rows] == [kind, kind]
    assert all(row.frame_id == "f1" and row.vertical_character_stacking for row in report.rows)

    title_row = report.rows[0]
    assert title_row.raw_text == title
    assert title_row.line_count == len(title)
    assert title_row.single_glyph_lines == len(title)
    assert [line.text for line in title_row.lines] == list(title)
    assert all(line.character_count == 1 and line.single_glyph for line in title_row.lines)
    assert [line.baseline_y for line in title_row.lines] == pytest.approx(
        [BASELINE + index * LINE_STEP for index in range(len(title))])
    assert title_row.layout_bbox
    assert title_row.layout_bbox["width"] < title_row.layout_bbox["height"]
    assert title_row.layout_bbox["basis"] == "estimated-from-actual-svg-lines"
    assert "逐字纵排" in title_row.problems[0]
    assert "单字符行" in title_row.problems[0]

    condition_row = report.rows[1]
    assert condition_row.row_index == 2
    assert condition_row.raw_text == condition
    assert condition_row.line_count == len(condition)
    assert condition_row.single_glyph_lines == len(condition)
    assert [line.text for line in condition_row.lines] == list(condition)
    assert "条件/分支行（row_index=2）" in condition_row.problems[0]
    # 每行一个字符但基线向下增长才构成纵排；只数行数会误报普通多行。
    assert all(later > earlier for earlier, later in zip(
        [line.baseline_y for line in condition_row.lines], [line.baseline_y for line in condition_row.lines][1:]))
    json.dumps(report.as_dict(), ensure_ascii=False)


def test_all_alt_branch_rows_are_bound_and_only_the_broken_row_is_reported():
    frame = raw_frame("f-alt", ["alt", "[校验通过]", "[需要补充材料]"])
    document = svg(frame_group("f-alt", [one_line_text("alt"), one_line_text("[校验通过]"),
                                         stacked_text("[需要补充材料]")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "failed"
    assert len(report.problems) == 1
    assert [row.row_index for row in report.rows] == [None, 2, 3]
    assert [row.status for row in report.rows] == ["passed", "passed", "failed"]
    assert report.rows[2].raw_text == "[需要补充材料]"
    assert report.rows[2].single_glyph_lines == 8
    assert "[需要补充材料]" in report.problems[0]


@pytest.mark.parametrize(
    ("title", "condition_lines"),
    [
        ("opt", ["[条件满足]"]),
        ("loop", ["[仅处理服务方返回的结果]"]),
        # 稍窄但可读的中文：整词按语义换行，不是一字一行。
        ("alt", ["[条件满足且", "请求参数完整", "时才继续]"]),
        ("alt", ["[满足]", "[需要]"]),
    ],
    ids=["short-single-line", "longer-single-line", "narrow-semantic-three-lines", "two-short-lines"],
)
def test_horizontal_and_natural_multiline_control_text_are_not_flagged(title, condition_lines):
    frame = raw_frame("f-ok", [title, *condition_lines])
    # 与 whiteboard-cli 0.2.13 的真实导出形状一致：每个表格单元格各有一个 <text>。
    condition_starts = [BASELINE + index * LINE_STEP for index in range(len(condition_lines))]
    document = svg(frame_group("f-ok", [
        one_line_text(title),
        separate_texts(*(one_line_text(line) for line in condition_lines), starts=condition_starts)]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "passed"
    assert report.problems == ()
    assert report.rows and all(row.status == "passed" for row in report.rows)
    assert all(not row.vertical_character_stacking for row in report.rows)


def test_two_single_character_lines_are_not_treated_as_vertical_stacking():
    frame = raw_frame("f2", ["alt", "[否]", "是"])
    document = svg(frame_group("f2", [one_line_text("alt"), multiline_text(["[否]"]), one_line_text("是")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "passed"
    # 两个字的短条件分成两行仍是自然短行；至少三行全部单字才进入纵排判定。
    frame = raw_frame("f2", ["alt", "是\n否"])
    document = svg(frame_group("f2", [one_line_text("alt"), multiline_text(["是", "否"])]))
    assert svg_geometry.control_text_geometry(document, raw_nodes(frame)).status == "passed"


def test_same_baseline_runs_are_merged_and_do_not_look_like_single_character_lines():
    frame = raw_frame("f-run", ["alt", "[条件满足]"])
    # 同一 y 上的两个 run 是同一视觉行；每个单元格是独立的 <text>，
    # 真实导出也用同一行内的相邻 tspan 承载富文本 run。
    condition = ('<text ' + TEXT_ATTRS + ' x="8">'
                 '<tspan x="8" y="24.471"><tspan x="8" text-anchor="start">[条件</tspan>'
                 '<tspan x="92" text-anchor="start">满足]</tspan></tspan></text>')
    document = svg(frame_group("f-run", [one_line_text("alt"), condition]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "passed"
    assert report.rows[1].line_count == 1
    assert report.rows[1].single_glyph_lines == 0
    assert report.rows[1].svg_text == "[条件满足]"


def test_baselines_must_go_down_to_count_as_a_vertical_stack():
    frame = raw_frame("f-up", ["loop"])
    # 同为空字符行但 y 递减/不动：不是“逐行下移”的证据，按无法确认处理而不是纵排通过。
    text = (f'<text {TEXT_ATTRS} x="{X}"><tspan x="8" y="80">l</tspan>'
            f'<tspan x="8" y="60">o</tspan><tspan x="8" y="40">o</tspan><tspan x="8" y="20">p</tspan></text>')
    report = svg_geometry.control_text_geometry(svg(frame_group("f-up", [text])), raw_nodes(frame))
    assert report.status == "passed"
    assert not report.rows[0].vertical_character_stacking


def test_explicit_svg_vertical_writing_mode_is_a_separate_failure():
    frame = raw_frame("f-wm", ["opt"])
    text = (f'<text {TEXT_ATTRS} x="{X}" writing-mode="vertical-rl"><tspan x="8" y="24">o</tspan>'
            f'<tspan x="8" y="44">p</tspan><tspan x="8" y="64">t</tspan></text>')
    report = svg_geometry.control_text_geometry(svg(frame_group("f-wm", [text])), raw_nodes(frame))
    assert report.status == "failed"
    assert "writing-mode" in report.problems[0]


def test_missing_second_condition_text_is_not_a_pass():
    frame = raw_frame("f-miss", ["loop", "[每个批次]"])
    document = svg(frame_group("f-miss", [one_line_text("loop")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "unverified"
    # 该框缺一行，不能留下任何“单独已验证”的行报告。
    assert report.rows == ()
    assert "找不到同文案文本" in report.problems[0]


def test_unbound_extra_svg_text_in_frame_is_reported():
    frame = raw_frame("f-extra", ["opt", "[条件满足]"])
    document = svg(frame_group("f-extra", [one_line_text("opt"), one_line_text("[条件满足]"),
                                           one_line_text("[没有 raw 依据的文字]")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "unverified"
    assert "未绑定" in report.problems[0]
    assert "[没有 raw 依据的文字]" in report.problems[0]


def test_frame_group_id_is_required_for_binding():
    frame = raw_frame("f-id", ["loop", "[每个批次]"])
    document = svg(frame_group("other-id", [one_line_text("loop"), one_line_text("[每个批次]")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "unverified"
    assert "f-id" in report.problems[0]
    assert not any(row.status == "passed" for row in report.rows)


@pytest.mark.parametrize("rows", [["loop", "[每个批次]"], ["alt"]])
def test_foreign_object_control_text_fails_closed(rows):
    frame = raw_frame("f-fo", rows)
    document = svg(frame_group("f-fo", [f"<foreignObject x='0' y='0' width='300' height='100'>{escape(rows[0])}</foreignObject>"]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(frame))
    assert report.status == "unverified"
    assert "foreignObject" in report.problems[0]


def test_missing_text_baseline_or_start_coordinate_cannot_provide_geometry():
    frame = raw_frame("f-noy", ["loop"])
    no_y = ('<text ' + TEXT_ATTRS + ' x="8"><tspan x="8">loop</tspan></text>')
    report = svg_geometry.control_text_geometry(svg(frame_group("f-noy", [no_y])), raw_nodes(frame))
    assert report.status == "unverified"
    assert "基线" in report.problems[0]


@pytest.mark.parametrize("bad_svg", ["", "not xml", "<html><body>loop</body></html>",
                                     "<svg xmlns='http://www.w3.org/2000/svg'><g id='f1'><text"])
def test_bad_or_empty_svg_never_passes(bad_svg):
    report = svg_geometry.control_text_geometry(bad_svg, raw_nodes(raw_frame("f1", ["loop"])))
    assert report.status == "unverified"
    assert report.problems and not report.rows


@pytest.mark.parametrize("bad_raw", [None, "not-a-list", {"nodes": "bad"}, [1, 2],
                                     {"nodes": [{"type": "combined_fragment", "id": "f1"}]}])
def test_missing_or_malformed_raw_binding_never_passes(bad_raw):
    document = svg(frame_group("f1", [one_line_text("loop")]))
    report = svg_geometry.control_text_geometry(document, bad_raw)
    assert report.status == "unverified"
    assert report.problems


def test_frame_without_title_or_with_empty_title_is_unverified():
    no_cells = {"id": "f1", "type": "combined_fragment", "table": {"cells": [], "meta": {}}}
    report = svg_geometry.control_text_geometry(svg(frame_group("f1", [])), raw_nodes(no_cells))
    assert report.status == "unverified"
    assert "缺少首行标题" in report.problems[0]

    empty_title = raw_frame("f1", ["", "[条件满足]"])
    document = svg(frame_group("f1", [one_line_text("[条件满足]")]))
    report = svg_geometry.control_text_geometry(document, raw_nodes(empty_title))
    assert report.status == "unverified"
    assert "首行标题为空" in report.problems[0]


def test_raw_without_alt_opt_loop_is_not_applicable_not_a_silent_geometry_pass():
    document = svg("<g id='f1'>" + one_line_text("note") + "</g>")
    report = svg_geometry.control_text_geometry(document, raw_nodes(raw_frame("f1", ["par"])))
    assert report.status == "not_applicable"
    assert report.targets == 0 and report.rows == ()


def test_nested_child_frame_text_is_not_merged_into_parent_problem():
    parent = raw_frame("parent", ["loop", "[每个批次]"])
    child = raw_frame("child", ["opt", "[条件满足]"])
    # 父组内嵌子组；父框只绑定自己的标题/条件，子框文本归子框。
    document = ('<svg xmlns="http://www.w3.org/2000/svg">'
                '<g id="parent">' + one_line_text("loop") + one_line_text("[每个批次]") +
                '<g id="child">' + stacked_text("opt") + stacked_text("[条件满足]") +
                "</g></g></svg>")
    report = svg_geometry.control_text_geometry(document, raw_nodes(parent, child))
    assert report.status == "failed"
    assert {row.frame_id for row in report.rows if row.status == "failed"} == {"child"}
    assert all(row.frame_id == "parent" and row.status == "passed" for row in report.rows[:2])
    # 子框文字没有导致父框“多出未绑定文字”的误报。
    assert not any("parent" in problem and "未绑定" in problem for problem in report.problems)


def test_platform_style_clearing_fact_is_reported_independently_of_text_geometry():
    frame = raw_frame("f-platform", ["loop", "[每个批次]"])
    frame["style"] = {}
    frame["table"]["meta"]["style"].update({"border_color": "#000000", "border_width": "narrow",
                                            "border_style": "solid", "fill_color": "#f5f5f5"})
    raw = raw_nodes(frame)
    before = copy.deepcopy(raw)

    readable = svg(frame_group("f-platform", [one_line_text("loop"), one_line_text("[每个批次]")]))
    broken = svg(frame_group("f-platform", [stacked_text("loop"), stacked_text("[每个批次]")]))
    assert svg_geometry.control_text_geometry(readable, raw).status == "passed"
    failed = svg_geometry.control_text_geometry(broken, raw)
    assert failed.status == "failed"
    assert len(failed.problems) == 2
    facts = svg_geometry.platform_style_normalization_facts(raw)
    assert len(facts) == 1 and "f-platform" in facts[0]
    assert "table.meta.style" in facts[0] and "不代表控制框标题可读或几何通过" in facts[0]
    assert "narrow" in facts[0] and "#000000" in facts[0]
    # 只读报告；不改 normalizer/raw 语义，事实不混入几何问题列表。
    assert raw == before
    assert all("table.meta.style" not in item for item in failed.problems)
    details = svg_geometry.platform_style_normalization_details(raw)
    assert details["status"] == "observed"
    assert details["frames"][0]["top_level_style_state"] == "empty"
    assert details["frames"][0]["table_meta_border"] == {
        "border_color": "#000000", "border_width": "narrow", "border_style": "solid"}


def test_platform_style_fact_requires_cleared_top_style_and_present_meta_style():
    frame = raw_frame("f-intact", ["loop", "[每个批次]"])
    intact = raw_nodes(frame)
    assert svg_geometry.platform_style_normalization_facts(intact) == []
    missing = copy.deepcopy(intact)
    del missing["nodes"][0]["style"]
    assert "缺失" in svg_geometry.platform_style_normalization_facts(missing)[0]
    no_meta = copy.deepcopy(intact)
    no_meta["nodes"][0]["style"] = {}
    no_meta["nodes"][0]["table"]["meta"]["style"] = {}
    assert svg_geometry.platform_style_normalization_facts(no_meta) == []
    assert svg_geometry.platform_style_normalization_details("bad")["status"] == "invalid"


def test_archived_actual_platform_svg_loop_title_and_condition_are_independently_failed():
    """归档于 2026-12-21 的既有回读：实际飞书导出 SVG + 对应 raw，不是本次新线上动作。"""
    svg_path = ARCHIVE / "saved-loop-readback.svg"
    raw_path = ARCHIVE / "saved-loop-readback.raw.json"
    if not svg_path.is_file() or not raw_path.is_file():
        pytest.skip("既有保存的只读 SVG/raw 归档不在当前检出中")
    document = svg_path.read_text(encoding="utf-8")
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    report = svg_geometry.control_text_geometry(document, raw)
    assert report.status == "failed"
    assert report.targets == 1 and len(report.rows) == 2 and len(report.problems) == 2
    title, condition = report.rows
    assert title.frame_id == condition.frame_id == "f7:6"
    assert title.frame_kind == "loop"
    assert (title.role, title.raw_text, title.line_count, title.single_glyph_lines) == (
        "title", "loop", 4, 4)
    assert (condition.role, condition.row_index, condition.raw_text, condition.line_count,
            condition.single_glyph_lines) == ("condition", 2, "[每个批次]", 6, 6)
    assert [line.text for line in title.lines] == ["l", "o", "o", "p"]
    assert [line.baseline_y for line in title.lines] == pytest.approx(
        [24.471, 44.743, 65.015, 85.287])
    assert [line.text for line in condition.lines] == ["[", "每", "个", "批", "次", "]"]
    assert all(row.vertical_character_stacking for row in report.rows)

    facts = svg_geometry.platform_style_normalization_facts(raw)
    assert len(facts) == 1 and "f7:6" in facts[0] and "table.meta.style" in facts[0]
    # 归档 raw 的顶层 style 已空、表元样式仍在；不修改回读数据。
    frame = next(node for node in raw["nodes"] if node["type"] == "combined_fragment")
    assert frame["style"] == {}
    assert frame["table"]["meta"]["style"]["border_color"] == "#000000"
    assert frame["table"]["meta"]["style"]["border_width"] == "narrow"
    assert frame["table"]["meta"]["style"]["border_style"] == "solid"
