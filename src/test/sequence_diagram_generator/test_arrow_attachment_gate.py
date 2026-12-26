"""箭头端点遮挡门禁、自调用圆角路径及统一视觉最终门禁的离线回归。"""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.semantic_baseline import semantic_baseline_from_mermaid

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[3]
WIDEN_SCRIPT = ROOT / "skills/sequence-diagram-generator/scripts/widen-frames.mjs"
SELF_PATH = "M 0 -20 L 52 -20 A 8 8 0 0 1 60 -12 L 60 32 A 8 8 0 0 1 52 40 L 0 40"
MARKER = (
    '<marker id="connector-arrow-0" refX="6" refY="0" orient="auto" markerUnits="userSpaceOnUse">'
    '<path d="M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0"/></marker>'
)


def sample(name):
    source = (FIXTURES / f"whiteboard-cli-sequence-{name}.mmd").read_text(encoding="utf-8")
    raw = json.loads((FIXTURES / f"whiteboard-cli-sequence-{name}.json").read_text(encoding="utf-8"))
    return source, raw["nodes"]


def rule(report, identifier):
    return next(item for item in report.rules if item.rule_id == identifier)


def arrow_group(identifier, *, d, dash, translate):
    tx, ty = translate
    return (
        f'<g id="{identifier}" transform="translate({tx}, {ty})">'
        f'<path marker-end="url(#connector-arrow-0)" stroke-dasharray="{dash}" d="{d}"/></g>'
    )


def svg_document(*groups):
    """最小语义 SVG：marker 为修后 refX=6，path 与原始消息端点对齐。"""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg"><defs>'
        f'{MARKER}</defs>{"".join(groups)}</svg>'
    )


def message_raw(*, start_x=105.0, end_x=265.0, y=150.0, receiver_bar_y=110.0, receiver_bar_height=120.0):
    """两个参与者、各一条激活条；激活条 y0=y-20，正对应旧白名单曾豁免的预激活形状。

    发送方生命线 x=25、激活条相对 x=50，故绝对条为 x=75..105，右向消息发送端接
    远侧边 x1=105；接收方激活条 x=265..295，近侧边 x0=265、中心 x=280。
    连接器父容器是发送方生命线，因此其本地 start.x=start_x-25、end.x=end_x-25。
    """
    sender_id, receiver_id = "actor:sender", "actor:receiver"
    raw = []
    for actor_id, x, label, bar_id, bar_x in (
            (sender_id, 25.0, "发送方", "activation:sender", 50.0),
            (receiver_id, 220.0, "接收方", "activation:receiver", 45.0)):
        raw.extend([
            {"id": actor_id, "type": "life_line", "x": x, "y": 20.0, "width": 120.0, "height": 60.0,
             "lifeline": {"size": 260.0, "type": "round_rect"}, "text": {"text": label}},
            {"id": bar_id, "type": "activation", "parent_id": actor_id, "x": bar_x,
             "y": receiver_bar_y if actor_id == receiver_id else 110.0,
             "width": 30.0, "height": receiver_bar_height if actor_id == receiver_id else 120.0},
        ])
    raw.append({
        "id": "c001:1", "type": "connector", "parent_id": sender_id,
        "style": {"border_style": "solid"},
        "connector": {
            "shape": "straight",
            "start": {"position": {"x": start_x - 25.0, "y": y - 20.0}, "arrow_style": "none"},
            "end": {"position": {"x": end_x - 25.0, "y": y - 20.0}, "arrow_style": "line_arrow"},
            "captions": {"data": [{"text": "请求", "font_size": 14, "text_color": "#1f2329",
                                   "font_weight": "regular", "horizontal_align": "center"}]},
            "caption_position_type": 0, "caption_position": 0.5,
        },
    })
    return raw


def self_call_raw():
    """仅一条自调用的真实 0.2.13 形状：原始 start.y=150、end.y=210，均垂直。"""
    return [
        {"id": "actor:self", "type": "life_line", "x": 220.0, "y": 20.0, "width": 120.0, "height": 60.0,
         "lifeline": {"size": 260.0, "type": "round_rect"}, "text": {"text": "服务"}},
        {"id": "activation:self", "type": "activation", "parent_id": "actor:self", "x": 45.0, "y": 110.0,
         "width": 30.0, "height": 120.0},
        {"id": "c001:1", "type": "connector", "parent_id": "actor:self",
         "style": {"border_style": "solid"},
         "connector": {
             "shape": "polyline",
             "start": {"position": {"x": 75.0, "y": 130.0}, "arrow_style": "none"},
             "end": {"position": {"x": 75.0, "y": 190.0}, "arrow_style": "line_arrow"},
             "captions": {"data": [{"text": "自调用", "font_size": 14, "text_color": "#1f2329",
                                    "font_weight": "regular", "horizontal_align": "center"}]},
             "caption_position_type": 0, "caption_position": 0.5,
         }},
    ]


def rounded_self_svg(dash="0 0 174 6"):
    # 局部路径起点 (0,-20)、终点 (0,40)；group 原点 (295,170) 使其与原始连线对齐。
    return svg_document(arrow_group("c001:1", d=SELF_PATH, dash=dash, translate=(295.0, 170.0)))


def test_trailing_activate_is_rejected_by_final_attachment_gate():
    """真实 trailing-activate 转换稿：中心端点必须被最终视觉门禁逐条拒绝。"""
    source, raw = sample("async")
    assert source.index("U->>O: 提交") < source.index("activate O")
    report = delivery.native_sequence_report(source, raw, require_edge_padding=False, unified_style=True)
    result = rule(report, "native.arrow_attachment")
    assert not result.passed
    assert not report.passed
    for fragment in ("c001:1", "用户→服务", "接收端", "x=280", "中心", "遮挡", "activate", "->>+"):
        assert fragment in result.detail, result.detail
    assert "c001:2" in result.detail and "队列" in result.detail
    # c001:3 返回消息的端点仍在近侧/远侧边，不应被误报。
    assert "c001:3" not in result.detail
    # 只检查原始几何；新规则不在 raw structural gate 中。
    structural = delivery.native_sequence_report(source, raw, require_edge_padding=False, unified_style=False)
    assert "native.arrow_attachment" not in {item.rule_id for item in structural.rules}


def test_preactivated_real_frames_fixture_passes_attachment_gate(tmp_path):
    """修正后的真实 frames 稿：接收方预激活，统一视觉最终报告全部通过。"""
    source, raw = sample("frames")
    assert source.index("activate O") < source.index("U->>O: 提交退款申请")
    assert source.index("activate D") < source.index("O->>D: 读取退款明细")
    arrows, _ = delivery.normalize_sequence_arrow_styles(source, raw)
    normalized, _ = delivery.normalize_activation_edges(arrows)
    styled, _ = delivery.normalize_sequence_styles(normalized)
    node = shutil.which("node")
    assert node, "需要 Node.js 运行仓库内的扩框脚本"
    source_path, widened_path = tmp_path / "frames-styled.json", tmp_path / "frames-widened.json"
    source_mmd = tmp_path / "frames.mmd"
    source_mmd.write_text(source, encoding="utf-8")
    source_path.write_text(json.dumps({"nodes": styled}, ensure_ascii=False), encoding="utf-8")
    widen = subprocess.run(
        [node, str(WIDEN_SCRIPT), str(source_mmd), str(source_path), str(widened_path)],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert widen.returncode == 0, widen.stderr
    widened = json.loads(widened_path.read_text(encoding="utf-8"))["nodes"]
    report = delivery.native_sequence_report(
        source, widened, unified_style=True,
        message_resources=[None] * len(delivery.sequence_expectation(source)["messages"]),
        semantic_baseline=semantic_baseline_from_mermaid(source))
    result = rule(report, "native.arrow_attachment")
    assert result.passed, result.detail
    assert "接收端近侧边" in result.detail and "发送端远侧边" in result.detail
    assert "无中心端点遮挡" in result.detail
    assert rule(report, "native.caption_wrap").passed
    assert report.passed, [item.detail for item in report.rules if not item.passed]
    actors, activations, _, messages = delivery.NativeSequenceAdapter(raw).extract()
    assert len(messages) == 8 and len(actors) == 3
    assert all(delivery._arrow_endpoint_issues(message, activations) == [] for message in messages)


@pytest.mark.parametrize("end_x, expected", [
    (265.0, None),
    (280.0, "中心"),
    (290.0, "未连接所属激活块"),
])
def test_line_arrow_problems_rejects_center_and_off_edge_accepts_near_edge(end_x, expected):
    """raw 激活条上缘=y-20、接收端 x=280 正是旧白名单放过的中心遮挡；现在必须拒绝。"""
    raw = message_raw(end_x=end_x)
    _, activations, _, _ = delivery.NativeSequenceAdapter(raw).extract()
    receiver_bar = next(item for item in activations if item["actor_id"] == "actor:receiver")
    assert abs(receiver_bar["y0"] + delivery.ACTIVATION_EDGE_PADDING - 150.0) <= delivery.EPSILON
    assert abs((receiver_bar["x0"] + receiver_bar["x1"]) / 2 - 280.0) <= delivery.EPSILON
    start_x = 105.0
    length = end_x - start_x
    svg = svg_document(arrow_group(
        "c001:1", d=f"M {start_x:g} 150 L {end_x:g} 150", dash=f"0 0 {length - 6:g} 6",
        translate=(0.0, 0.0)))
    problems = delivery._line_arrow_problems(svg, raw)
    if expected is None:
        assert problems == []
    elif expected == "中心":
        assert len(problems) == 1, problems
        assert "c001:1" in problems[0] and "接收端" in problems[0]
        for fragment in ("中心", "遮挡", "activate", "->>+"):
            assert fragment in problems[0], problems[0]
    else:
        assert problems == ["消息 c001:1 的接收端未连接所属激活块"], problems


def test_real_self_fixture_rounded_path_no_longer_raises_and_flags_only_center():
    """真实 self 原始节点：保留 start_y/end_y，圆角路径可测；只报仍 trailing 的中心端点。"""
    source, raw = sample("self")
    normalized, summary = delivery.normalize_sequence_arrow_styles(source, raw)
    assert summary["changed"] == 3
    _, _, _, messages = delivery.NativeSequenceAdapter(normalized).extract()
    self_message = next(item for item in messages if item["sender_id"] == item["receiver_id"])
    assert self_message["start_y"] == pytest.approx(224.336)
    assert self_message["end_y"] == pytest.approx(284.336)
    assert self_message["y"] == pytest.approx(254.336)
    valid_groups = [
        arrow_group("c001:1", d="M 0 0 L 205 0", dash="0 0 199 6", translate=(75.0, 172.168)),
        arrow_group("c001:2", d=SELF_PATH, dash="0 0 174 6", translate=(295.0, 244.336)),
        arrow_group("c001:3", d="M 0 0 L -190 0", dash="2 4", translate=(265.0, 376.504)),
    ]
    problems = delivery._line_arrow_problems(svg_document(*valid_groups), normalized)
    assert len(problems) == 1, problems
    assert "c001:1" in problems[0] and "接收端" in problems[0] and "中心" in problems[0]
    # 真实原始导出是 0 0 n 7（旧 dash），仍应只多报自调用尾部不连续，不再抛 ValueError。
    old_groups = deepcopy(valid_groups)
    old_groups[1] = arrow_group("c001:2", d=SELF_PATH, dash="0 0 174 7", translate=(295.0, 244.336))
    old_problems = delivery._line_arrow_problems(svg_document(*old_groups), normalized)
    assert any("c001:2" in item and "箭杆尾部与箭头不连续" in item for item in old_problems), old_problems
    assert any("c001:1" in item and "中心" in item for item in old_problems), old_problems
    # normalize-arrow-svg 之后为 0 0 174 6，自调用尾部通过、仅剩其他 trailing 中心问题。
    fixed_groups = deepcopy(valid_groups)
    fixed_groups[1] = arrow_group("c001:2", d=SELF_PATH, dash="0 0 174 6", translate=(295.0, 244.336))
    assert delivery._line_arrow_problems(svg_document(*fixed_groups), normalized) == problems


def test_rounded_self_call_dash_tail_must_be_six():
    """自调用只接受 0 0 <n> 6；尾部 7 或非连续 dash 均逐条报箭杆尾部不连续。"""
    raw = self_call_raw()
    _, _, _, messages = delivery.NativeSequenceAdapter(raw).extract()
    assert len(messages) == 1
    assert messages[0]["sender_id"] == messages[0]["receiver_id"]
    assert (messages[0]["start_x"], messages[0]["start_y"], messages[0]["end_x"], messages[0]["end_y"]) == (
        295.0, 150.0, 295.0, 210.0)
    assert delivery._line_arrow_problems(rounded_self_svg("0 0 174 6"), raw) == []
    assert delivery._line_arrow_problems(rounded_self_svg("0 0 173.5 6"), raw) == []
    # 没有 raw 时也仅做几何测量，圆角路径不再触发“不是受支持的直线段”。
    assert delivery._line_arrow_problems(rounded_self_svg("0 0 174 6")) == []
    for dash in ("0 0 174 7", "0 0 174 6.25", "0 1 174 6", "2 4"):
        problems = delivery._line_arrow_problems(rounded_self_svg(dash), raw)
        assert any("箭杆尾部与箭头不连续" in item and "c001:1" in item for item in problems), (dash, problems)


def test_rounded_path_is_rejected_for_non_self_and_unknown_shapes():
    """圆角折线只允许真实自调用；普通消息仍严格 M x y L x y，其它形状拒绝。"""
    assert delivery._arrow_path_points("M 2 3 L 9 3") == ((2.0, 3.0), (9.0, 3.0), False)
    assert delivery._arrow_path_points(SELF_PATH) == ((0.0, -20.0), (0.0, 40.0), True)
    with pytest.raises(ValueError, match="直线段"):
        delivery._arrow_path_points(SELF_PATH, allow_rounded_self=False)
    for bad in ("M 0 0 C 20 0 20 20 0 20", "M 0 0 L 10 0 L 20 0", "M 0 0 L 10 0 Z",
                "M 0 0 L 52 0 A 8 8 0 0 1 60 8 L 60 12"):
        with pytest.raises(ValueError, match="直线段"):
            delivery._arrow_path_points(bad)
    # 普通消息带圆角自调用形状：raw 侧显式拒绝，不按自调用放行。
    raw = message_raw(end_x=280.0)
    svg = svg_document(arrow_group("c001:1", d=SELF_PATH, dash="0 0 174 6", translate=(75.0, 150.0)))
    assert any("不是受支持的直线段" in item for item in delivery._line_arrow_problems(svg, raw))


def test_arrow_attachment_gate_only_in_unified_style():
    """旧结构夹具 raw 模式不因新规则失败；新规则与 caption 规则只在 unified_style 内。"""
    source, raw = sample("async")
    raw_report = delivery.native_sequence_report(source, raw, require_edge_padding=False, unified_style=False)
    assert "native.arrow_attachment" not in {item.rule_id for item in raw_report.rules}
    assert "native.caption_wrap" not in {item.rule_id for item in raw_report.rules}
    for identifier in ("native.participants", "native.message_sequence", "native.activation_spans",
                       "native.activation_endpoints", "native.cross_lane_activation", "native.activation_overlap"):
        assert rule(raw_report, identifier).passed, identifier
    assert raw_report.passed


def test_synthetic_center_uncovered_and_off_edge_are_reported_individually():
    """合成 raw 直接驱动 final gate：中心、未覆盖、不在合法边都有逐条问题和修复提示。"""
    source = (
        "sequenceDiagram\n"
        "    participant S as 发送方\n"
        "    participant R as 接收方\n"
        "    activate S\n"
        "    S->>R: 请求\n"
        "    activate R\n"
        "    deactivate R\n"
        "    deactivate S\n"
    )
    raw = message_raw(end_x=280.0)
    report = delivery.native_sequence_report(source, raw, require_edge_padding=False, unified_style=True)
    result = rule(report, "native.arrow_attachment")
    assert not result.passed
    assert "c001:1" in result.detail and "发送方→接收方" in result.detail and "接收端" in result.detail
    assert "中心" in result.detail and "遮挡" in result.detail and "activate" in result.detail and "->>+" in result.detail
    assert "消息 c001:1（发送方→接收方）的发送端" not in result.detail

    off_edge = message_raw(end_x=290.0)
    detail = rule(delivery.native_sequence_report(
        source, off_edge, require_edge_padding=False, unified_style=True), "native.arrow_attachment").detail
    assert "c001:1（发送方→接收方）的接收端 x=290" in detail
    assert "不在所属激活条合法边界" in detail and "接收端近侧边" in detail

    uncovered = message_raw(end_x=265.0)
    for node in uncovered:
        if node["id"] == "activation:receiver":
            node["y"] = -80.0
            node["height"] = 40.0
    detail = rule(delivery.native_sequence_report(
        source, uncovered, require_edge_padding=False, unified_style=True), "native.arrow_attachment").detail
    assert "c001:1（发送方→接收方）的接收端 x=265" in detail
    assert "没有覆盖" in detail and "激活条" in detail
