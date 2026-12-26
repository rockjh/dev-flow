"""连线文案折行门禁的轻量回归；只用内联导出片段，不渲染、不联网。"""
import pytest

from toolkit.core.sequence import display_width
from toolkit.sequence_diagram_generator.caption_layout import caption_wrap_problems

# 31 号实测的碎片化折行与正常对照，仅截取 caption 相关字段。
FRAGMENTED_QUERY = "本地查询\n历史订\n单：\n按\nICCID、\n运营商编\n码，\n按生效时\n间倒序取\n全量"
FRAGMENTED_RETURN = "返回订\n单\n列表\n（不\n调用运\n营\n商接\n口）"
NORMAL_RETURN = "返回历史套餐列表\n（套餐编号、名称、订单号、\n统一单号、时间）"


def node(identifier, *texts):
    """构造最小 connector 原始节点，captions 形状与原生导出一致。"""
    return {"id": identifier, "type": "connector",
            "connector": {"captions": {"data": [{"text": text} for text in texts]}}}


def test_31_two_fragmented_captions_are_reported_with_id_widths_and_reasons():
    nodes = [node("c10:25", FRAGMENTED_QUERY), node("c10:21", FRAGMENTED_RETURN),
             node("c10:27", NORMAL_RETURN)]
    problems = caption_wrap_problems(nodes)
    assert len(problems) == 2
    assert sum("c10:25" in item for item in problems) == 1
    assert sum("c10:21" in item for item in problems) == 1
    assert all("c10:27" not in item for item in problems)

    query = next(item for item in problems if "c10:25" in item)
    assert "10 行" in query
    assert "[8, 6, 4, 2, 7, 8, 4, 8, 8, 4]" in query
    assert "孤字行" in query and "窄列塌缩" in query
    returned = next(item for item in problems if "c10:21" in item)
    assert "8 行" in returned
    assert "[6, 2, 4, 4, 6, 2, 4, 4]" in returned
    assert "孤字行" in returned and "窄列塌缩" in returned


@pytest.mark.parametrize("text", [
    "查询结果",
    "按 ICCID 查询\n返回列表",
    NORMAL_RETURN,
    "查询订单\n返回订单\n查询完成",
], ids=["一行", "两行", "31号三行正常文案", "三行等宽正常文案"])
def test_normal_captions_of_one_to_three_lines_are_not_reported(text):
    assert [display_width(line) for line in NORMAL_RETURN.split("\n")] == [16, 26, 16]
    assert caption_wrap_problems([node("c-normal", text)]) == []


@pytest.mark.parametrize("short_line", ["是", "，", "ok"])
def test_exactly_three_lines_with_a_short_orphan_line_are_reported(short_line):
    text = f"查询订单列表\n返回结果\n{short_line}"
    assert [display_width(line) for line in text.split("\n")] == [12, 8, 2]
    problems = caption_wrap_problems([node("c-orphan", text)])
    assert len(problems) == 1
    assert "c-orphan" in problems[0]
    assert "3 行" in problems[0]
    assert "[12, 8, 2]" in problems[0]
    assert "孤字行" in problems[0]
    assert "窄列塌缩" not in problems[0]


def test_three_line_orphan_width_boundary_at_two_and_three():
    # 宽 3 的 ASCII 短行不满足孤字行阈值，三行也不满足窄列塌缩的行数阈值。
    assert caption_wrap_problems([node("c-width-3", "查询订单列表\n返回结果\n100")]) == []
    # 两行文案即使有一行只有单字也不报，避免把正常的两行短答误判为碎片化。
    assert caption_wrap_problems([node("c-two-lines", "返回列表\n无")]) == []


def test_narrow_column_boundary_four_lines_max_width_12_reports_but_13_does_not():
    narrow = "查询订单结果\n返回列表\n返回列表\n返回列表"
    assert [display_width(line) for line in narrow.split("\n")] == [12, 8, 8, 8]
    problems = caption_wrap_problems([node("c-narrow-12", narrow)])
    assert len(problems) == 1
    assert "c-narrow-12" in problems[0]
    assert "4 行" in problems[0]
    assert "[12, 8, 8, 8]" in problems[0]
    assert "窄列塌缩" in problems[0]
    assert "孤字行" not in problems[0]

    wider = "查询订单结果x\n返回列表\n返回列表\n返回列表"
    assert [display_width(line) for line in wider.split("\n")] == [13, 8, 8, 8]
    assert caption_wrap_problems([node("c-narrow-13", wider)]) == []

    # 同样窄但只有三行，不触发窄列塌缩；也没有宽度 ≤ 2 的行。
    assert caption_wrap_problems([node("c-narrow-3-lines", "查询订单结果\n返回列表\n返回列表")]) == []


def test_width_is_measured_before_strip_and_blank_lines_do_not_count():
    # 行尾空格按原行计入宽度，使最宽达到 13，因此不命中 12 的窄列边界。
    padded = "查询订单结果 \n返回列表\n返回列表\n返回列表"
    assert [display_width(line) for line in padded.split("\n")] == [13, 8, 8, 8]
    assert caption_wrap_problems([node("c-trailing-space", padded)]) == []

    # 行尾空白行不计入文案行数，也不应额外制造孤字行。
    padded_breaks = FRAGMENTED_QUERY + "\n\n"
    problems = caption_wrap_problems([node("c-trailing-lines", padded_breaks)])
    assert len(problems) == 1
    assert "10 行" in problems[0]
    assert "[8, 6, 4, 2, 7, 8, 4, 8, 8, 4]" in problems[0]
    assert caption_wrap_problems([node("c-normal-blank-tail", NORMAL_RETURN + "\n \n")]) == []


def test_missing_or_empty_captions_and_non_connector_nodes_are_ignored():
    nodes = [
        {"id": "c-no-connector", "type": "connector"},
        {"id": "c-no-captions", "type": "connector", "connector": {}},
        {"id": "c-empty-data", "type": "connector", "connector": {"captions": {"data": []}}},
        {"id": "c-no-data", "type": "connector", "connector": {"captions": {}}},
        node("c-empty-text", ""),
        node("c-whitespace-text", " \n\t\n"),
        {"id": "c-no-text-key", "type": "connector", "connector": {"captions": {"data": [{}]}}},
        {"id": "text-shape", "type": "text_shape",
         "connector": {"captions": {"data": [{"text": FRAGMENTED_QUERY}]}}},
        {"id": "life-line", "type": "life_line", "text": {"text": FRAGMENTED_QUERY}},
    ]
    assert caption_wrap_problems(nodes) == []


def test_every_caption_is_checked_once_with_actionable_detail():
    nodes = [node("c-multi", FRAGMENTED_QUERY, NORMAL_RETURN, FRAGMENTED_RETURN)]
    problems = caption_wrap_problems(nodes)
    assert len(problems) == 2
    assert all("c-multi" in item for item in problems)
    assert sum("10 行" in item for item in problems) == 1
    assert sum("8 行" in item for item in problems) == 1
    assert not any("3 行" in item for item in problems)
    for item in problems:
        # 同一 caption 同时命中两条规则也只产生一条问题。
        assert item.count("碎片化折行") == 1
        assert "孤字行" in item and "窄列塌缩" in item
        assert "调整参与者顺序" in item
        assert "缩短文案" in item
        assert "<br/>" in item
        assert "逐字硬折行" in item


@pytest.mark.parametrize("bad_nodes", [None, {"nodes": []}, (), "[]"])
def test_non_list_nodes_raise_value_error(bad_nodes):
    with pytest.raises(ValueError, match="nodes"):
        caption_wrap_problems(bad_nodes)
