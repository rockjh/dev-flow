"""资源折行与完整 HTTP 契约门禁的轻量回归；内联数据，不渲染、不联网。"""
import pytest

from toolkit.core.sequence import display_width, url_break_offsets, wrap_label
from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.caption_layout import caption_wrap_problems
from toolkit.sequence_diagram_generator.resource_layout import (
    RESOURCE_ACTION_LOST, RESOURCE_DESCRIPTION_SPLIT, RESOURCE_ID_SPLIT, RESOURCE_ORDER_INTERLEAVED,
    HTTP_CONTRACT_LOST, HTTP_CONTRACT_SPLIT, http_contract_problems, resource_wrap_problems,
)

# 资源标识只有在自身超过默认 32 显示单位时才允许在已有分隔符后折行。
LONG_ID = "mno_traffic_device_iccid_member_history_archive_table"
SHORT_ID = "mno_traffic_device"
DESCRIPTION = "订单历史记录"
ACTION = "按生效时间倒序查询"
PUBLIC_URL = "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}&include=customer"
# 原生 caption.text 的真实换行形态（与 Mermaid 的 <br/> 等价）。
NATIVE_URL = "POST /api/v1/orders/{orderId}/items?<br/>tenantId={tenantId}&include=customer"


def messages_for(caption, identifier="c-message"):
    """与 NativeSequenceAdapter.extract() 返回的形状对齐；captions 原样传入以免去空白。"""
    return [{"id": identifier, "captions": (caption,)}]


def one_resource(resource_id=SHORT_ID, description=DESCRIPTION, action=ACTION):
    return [{"resource_id": resource_id, "description": description, "action": action}]


def codes(problems):
    return [item.split(":", 1)[0] for item in problems if ":" in item]


@pytest.mark.parametrize("resource_id", [SHORT_ID, "orders_2024_archive", "订单明细表", "user-profile:v1"])
def test_short_resource_id_description_and_action_stay_on_one_semantic_line(resource_id):
    caption = f"{resource_id}（{DESCRIPTION}）<br/>{ACTION}"
    problems = resource_wrap_problems(messages_for(caption), one_resource(resource_id))
    assert problems == []


def test_long_resource_id_may_break_only_after_existing_separator_and_reassembles_exactly():
    wrapped_id = "mno_traffic_device_iccid_member_<br/>history_archive_table"
    caption = f"{wrapped_id}（{DESCRIPTION}）<br/>{ACTION}"
    assert wrap_label(LONG_ID + f"（{DESCRIPTION}）<br/>{ACTION}") == caption
    assert caption.replace("<br/>", "") == f"{LONG_ID}（{DESCRIPTION}）{ACTION}"
    assert resource_wrap_problems(messages_for(caption), one_resource(LONG_ID)) == []


def test_mid_word_break_fails_even_if_whitespace_removed_still_concatenates():
    broken_id = "mno_traffic_device_iccid_member_history_ar<br/>chive_table"
    caption = f"{broken_id}（{DESCRIPTION}）<br/>{ACTION}"
    assert caption.replace("<br/>", "") == f"{LONG_ID}（{DESCRIPTION}）{ACTION}"
    problems = resource_wrap_problems(messages_for(caption, "c-broken"), one_resource(LONG_ID))
    assert codes(problems) == [RESOURCE_ID_SPLIT]
    assert "消息 c-broken" in problems[0] and "resource_id" in problems[0]
    # 断点两侧文本必须可定位：前一行尾与后一行头。
    assert "history_ar" in problems[0] and "chive_table" in problems[0]


def test_short_resource_id_must_not_break_at_its_own_separator():
    caption = f"mno_traffic_<br/>device（{DESCRIPTION}）<br/>{ACTION}"
    problems = resource_wrap_problems(messages_for(caption), one_resource(SHORT_ID))
    assert codes(problems) == [RESOURCE_ID_SPLIT]
    assert "未超过行宽预算" in problems[0]


def test_resource_id_split_by_description_or_action_is_still_rejected():
    caption = f"mno_traffic_device（{DESCRIPTION}）<br/>mno_traffic_device"
    problems = resource_wrap_problems(messages_for(caption), one_resource("mno_traffic_device mnorder"))
    assert RESOURCE_ID_SPLIT in codes(problems) or "RESOURCE_ID_LOST" in " ".join(problems)
    # 语义单元本身含空白的分隔表达可以跨行，但拼接后的连续文本必须一致。
    record = {"resource_id": LONG_ID, "description": DESCRIPTION, "action": ACTION}
    odd = f"{LONG_ID[:20]}（{DESCRIPTION}）<br/>{LONG_ID[20:]}<br/>{ACTION}"
    problems = resource_wrap_problems(messages_for(odd), [record])
    assert RESOURCE_ID_SPLIT in codes(problems)


def test_whitespace_inside_identifier_never_makes_mid_word_break_legal():
    caption = f"mno_traffic_device_iccid_member_history_ar<br/>chive_table（{DESCRIPTION}）<br/>{ACTION}"
    # 即使结构化字段本身被空白打断，原生也必须在单词内部保留连读。
    record = [{"resource_id": LONG_ID[:39] + " " + LONG_ID[39:], "description": DESCRIPTION, "action": ACTION}]
    problems = resource_wrap_problems(messages_for(caption), record)
    assert RESOURCE_ID_SPLIT in codes(problems)


@pytest.mark.parametrize("caption,code", [
    (f"{LONG_ID}<br/>{ACTION}", "RESOURCE_DESCRIPTION_LOST"),
    (f"{LONG_ID}（{DESCRIPTION}）", RESOURCE_ACTION_LOST),
    (f"{LONG_ID}", "RESOURCE_DESCRIPTION_LOST"),
])
def test_description_or_action_missing_fails_with_message_id(caption, code):
    problems = resource_wrap_problems(messages_for(caption, "c-lost"), one_resource(LONG_ID))
    assert code in codes(problems)
    assert any("消息 c-lost" in item for item in problems)


def test_description_and_action_interleaved_or_reordered_fails():
    # 描述被动作插在中间，随后残缺的描述又继续：不能当完整顺序出现。
    interleaved = f"{LONG_ID}（{DESCRIPTION[:2]}{ACTION}{DESCRIPTION[2:]}）"
    problems = resource_wrap_problems(messages_for(interleaved, "c-order"), one_resource(LONG_ID))
    assert RESOURCE_ORDER_INTERLEAVED in codes(problems) or RESOURCE_DESCRIPTION_SPLIT in codes(problems)
    # 先动作、再描述、再资源名：字段虽都完整，但顺序被重排。
    reordered = f"{ACTION}<br/>{DESCRIPTION}<br/>{LONG_ID}"
    problems = resource_wrap_problems(messages_for(reordered, "c-reordered"), one_resource(LONG_ID))
    assert RESOURCE_ORDER_INTERLEAVED in codes(problems)
    # 资源名夹在描述/动作的半句之间。
    split_mid = f"{LONG_ID[:24]}（{DESCRIPTION}）<br/>动作<br/>{LONG_ID[24:]}{ACTION}"
    record = [{"resource_id": LONG_ID, "description": DESCRIPTION, "action": f"动作{LONG_ID[24:]}{ACTION}"}]
    problems = resource_wrap_problems(messages_for(split_mid, "c-mid"), record)
    assert problems


def test_description_or_action_atom_can_wrap_naturally_without_false_positive():
    description = "订单明细的历史记录"
    action = "按客户编号查询订单明细"
    caption = f"{LONG_ID}<br/>（{description}）<br/>{action}"
    assert resource_wrap_problems(messages_for(caption), one_resource(LONG_ID, description, action)) == []
    # 动作长到需要自然折行，但资源标识与描述保持完整、顺序不变。
    long_action = "按订单创建时间倒序分页查询客户订单明细并返回统一单号"
    wrapped_action = "按订单创建时间倒序分页查询<br/>客户订单明细并返回统一单号"
    caption = f"{LONG_ID}（{DESCRIPTION}）<br/>{wrapped_action}"
    assert resource_wrap_problems(messages_for(caption), one_resource(LONG_ID, DESCRIPTION, long_action)) == []


def mermaid_with(caption):
    return ("sequenceDiagram\nautonumber\nparticipant C as 调用方\nparticipant S as 订单服务\n"
            "activate C\nactivate S\nC->>S: " + caption + "\ndeactivate S\ndeactivate C\n")


def test_http_method_path_placeholder_and_query_must_be_preserved_and_ordered():
    assert http_contract_problems(mermaid_with(PUBLIC_URL), messages_for(PUBLIC_URL)) == []
    assert http_contract_problems(mermaid_with(PUBLIC_URL), messages_for(NATIVE_URL)) == []
    # Mermaid 与原生在合法边界换行都不得误报。
    assert http_contract_problems(mermaid_with(NATIVE_URL), messages_for(NATIVE_URL)) == []


@pytest.mark.parametrize("bad_caption", [
    "POST /api/v1/ord<br/>ers/{orderId}/items?tenantId={tenantId}&include=customer",
    "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}&include=cu<br/>stomer",
    "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}&include=custom",
    "POST /api/v1/orders/.../items?tenantId={tenantId}&include=customer",
    "POST /api/v1/orders/{id}/items?tenantId={tenantId}&include=customer",
    "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}",
])
def test_http_split_truncated_substituted_or_dropped_query_fails(bad_caption):
    problems = http_contract_problems(mermaid_with(PUBLIC_URL), messages_for(bad_caption))
    assert HTTP_CONTRACT_SPLIT in codes(problems) or HTTP_CONTRACT_LOST in codes(problems)
    assert any("c-message" in item for item in problems)


def test_http_contract_in_mermaid_broken_at_segment_boundary_passes_only_at_valid_boundaries():
    broken_segment = mermaid_with("POST /api/v1/orders/{orderId}/it<br/>ems?tenantId={tenantId}&include=customer")
    problems = http_contract_problems(broken_segment, messages_for(PUBLIC_URL))
    assert HTTP_CONTRACT_SPLIT in codes(problems)
    # 在完整 segment 的“/”后折行，以及在完整 query 参数边界折行，均合法。
    for legal in ("POST /api/v1/orders/{orderId}/<br/>items?tenantId={tenantId}&include=customer",
                  "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}<br/>&include=customer",
                  "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}&<br/>include=customer",
                  "POST /api/v1/orders/{orderId}/items<br/>?tenantId={tenantId}&include=customer"):
        assert http_contract_problems(mermaid_with(legal), messages_for(legal)) == []


def test_http_contract_problems_do_not_trust_structured_endpoint_only():
    record = [{"resource_id": PUBLIC_URL, "description": "创建订单", "action": "提交"}]
    wrong = "POST /api/v1/orders/{orderId}/items?tenantId={tenantId}&include=short"
    problems = http_contract_problems(mermaid_with(PUBLIC_URL), messages_for(wrong), record)
    assert HTTP_CONTRACT_LOST in codes(problems)
    assert http_contract_problems(mermaid_with(PUBLIC_URL), messages_for(wrong)) != []


def test_http_structured_target_separates_same_line_english_description():
    url = "POST /v0/public/orders/activation-result/receive"
    record = [{"resource_id": url, "description": "CPSP订购结果回调接口", "action": "重新投递"}]
    for separator in ("", "\n"):
        caption = f"{url}{separator}CPSP订购结果回调接口重新投递"
        assert http_contract_problems(mermaid_with(url), messages_for(caption), record) == []
    # 没有结构化边界时不能猜测同行英文是路径还是描述；其它后缀也不能被资源记录豁免。
    assert http_contract_problems(mermaid_with(url), messages_for(url + "CPSP订购结果回调接口重新投递"))
    changed = url + "ExtraCPSP订购结果回调接口重新投递"
    assert HTTP_CONTRACT_LOST in codes(http_contract_problems(mermaid_with(url), messages_for(changed), record))


def test_http_structured_target_separates_mermaid_and_raw_english_description_lines():
    url = "POST /com-api/sim/detail"
    record = [{"resource_id": url, "description": "C003接口（联通查卡详情接口）", "action": "查询固定测试卡信息"}]
    mermaid = mermaid_with(f"{url}<br/>C003接口（联通查卡详情接口）<br/>查询固定测试卡信息")
    raw_nodes = [{"id": "c-message", "type": "connector",
                  "connector": {"captions": {"data": [{"text": f"{url}\nC003接口（联通查卡详情接口）\n查询固定测试卡信息"}]}}}]
    assert HTTP_CONTRACT_SPLIT in codes(http_contract_problems(mermaid, messages_for(url), raw_nodes=raw_nodes))
    assert http_contract_problems(mermaid, messages_for(url), record, raw_nodes=raw_nodes) == []
    # 资源边界不能吞掉真实 URL 内部断行。
    illegal = mermaid_with("POST /v0/public/activation-<br/>result/receive<br/>CPSP回调接口")
    record = [{"resource_id": "POST /v0/public/activation-result/receive",
               "description": "CPSP回调接口", "action": "重新投递"}]
    assert codes(http_contract_problems(
        illegal, messages_for("POST /v0/public/activation-\nresult/receive\nCPSP回调接口"), record)
    ) == [HTTP_CONTRACT_SPLIT, HTTP_CONTRACT_SPLIT]


def test_http_boundary_from_another_resource_does_not_hide_changed_path():
    record = [{"resource_id": "GET /v1/orders", "description": "Order查询", "action": "查询"}]
    mermaid = mermaid_with("GET /v1/orders<br/>Order查询")
    assert http_contract_problems(mermaid, messages_for("GET /v1/ordersExtra\nOrder查询"), record)


def test_unfittable_url_never_breaks_inside_segment_and_keeps_identifier_intact():
    segment = "/api/v1/organization-tenant-settings/" + "x" * 60
    wrapped = wrap_label(segment)
    assert "".join(wrapped.split("<br/>")) == segment
    offsets = url_break_offsets(segment)
    ends = set()
    position = 0
    for line in wrapped.split("<br/>")[:-1]:
        position += len(line)
        ends.add(position)
    assert ends <= offsets
    # 过长的单个 segment 不拆；如果不能整体容纳，交由宽度门禁拒绝。
    assert wrapped.split("<br/>")[-1] == "x" * 60
    too_long = "GET " + segment
    assert len(wrap_label(too_long).split("<br/>")) >= 2
    # 主机与占位符内部不可断行。
    host = "https://orders.example.com/api/{tenantId}/detail"
    for offset in url_break_offsets(host):
        assert offset >= host.index(".com") + len(".com")
    assert not any(host[:offset].endswith("{ten") for offset in url_break_offsets(host))


def test_url_wrapping_reassembles_exactly_and_never_shortens():
    raw = "GET " + PUBLIC_URL.split(" ", 1)[1]
    wrapped = wrap_label(raw)
    assert wrapped.replace("<br/>", "") == raw
    assert "..." not in wrapped and "…" not in wrapped
    assert all(display_width(line) <= 32 or "{" in line or "}" in line for line in wrapped.split("<br/>"))


def test_non_resource_message_without_record_is_ignored():
    caption = "这是一条普通消息，不需要资源记录"
    assert resource_wrap_problems(messages_for(caption), [None]) == []
    # 整包未提供资源输入时不重复诊断；缺失由接线门禁单独处理。
    assert resource_wrap_problems(messages_for(caption), None) == []


def test_real_caption_text_line_breaks_are_read_not_flattened_captions():
    raw_nodes = [{"id": "c-native", "type": "connector",
                  "connector": {"captions": {"data": [{"text": f"{LONG_ID[:35]}\n{LONG_ID[35:]}（{DESCRIPTION}）\n{ACTION}"}]}}}]
    # 适配器已去空白的 captions 不能证明真实换行；有 raw 时必须读 caption.text。
    messages = messages_for("去空白的旧值", "c-native")
    assert resource_wrap_problems(messages, one_resource(LONG_ID), raw_nodes=raw_nodes)
    first_line, rest = wrap_label(LONG_ID + f"（{DESCRIPTION}）<br/>{ACTION}").split("<br/>", 1)
    legal_raw = [{"id": "c-native", "type": "connector",
                  "connector": {"captions": {"data": [{"text": f"{first_line}\n{rest}"}]}}}]
    assert resource_wrap_problems(messages, one_resource(LONG_ID), raw_nodes=legal_raw) == []


def test_native_resource_gate_uses_raw_captions_and_runs_each_check_once(monkeypatch):
    """适配器去空白不能造成 HTTP 误报，资源顺序问题也不能被去重吞掉。"""
    source = mermaid_with("GET /v1/records<br/>查询记录")
    raw_nodes = [{"id": "c-native", "type": "connector",
                  "connector": {"captions": {"data": [{"text": "查询记录\nrecords（记录表）\nGET /v1/records"}]}}}]
    messages = messages_for("GET/v1/records查询记录", "c-native")
    messages[0].update(sender="调用方", receiver="订单服务", sender_id="C", receiver_id="S",
                       start_x=0, end_x=1)
    calls = {"http": 0, "resource": 0}

    def http_check(mermaid, extracted, records, *, raw_nodes=None):
        assert raw_nodes is not None
        calls["http"] += 1
        return http_contract_problems(mermaid, messages, records, raw_nodes=raw_nodes)

    def resource_check(extracted, records, **kwargs):
        assert extracted == messages and kwargs["raw_nodes"] is raw_nodes
        assert set(kwargs) == {"raw_nodes"}
        calls["resource"] += 1
        return resource_wrap_problems(extracted, records, **kwargs)

    monkeypatch.setattr(delivery, "sequence_expectation",
                        lambda source: {"participants": [], "messages": [], "frames": [], "activation_spans": []})
    monkeypatch.setattr(delivery.NativeSequenceAdapter, "extract",
                        lambda self: ([], [], [], messages))
    monkeypatch.setattr(delivery, "sequence_style_problems", lambda nodes: [])
    monkeypatch.setattr(delivery, "sequence_language_problems", lambda nodes: [])
    monkeypatch.setattr(delivery, "native_frame_geometry_problems", lambda nodes: [])
    monkeypatch.setattr(delivery, "caption_wrap_problems", lambda nodes: [])
    monkeypatch.setattr(delivery, "_arrow_endpoint_issues", lambda message, activations: [])
    monkeypatch.setattr("toolkit.sequence_diagram_generator.frame_scope.native_frame_scope_problems",
                        lambda *args, **kwargs: [])
    monkeypatch.setattr("toolkit.sequence_diagram_generator.semantic_baseline.semantic_problems_for_mermaid",
                        lambda *args, **kwargs: [])
    monkeypatch.setattr("toolkit.sequence_diagram_generator.resource_layout.http_contract_problems", http_check)
    monkeypatch.setattr("toolkit.sequence_diagram_generator.resource_layout.resource_wrap_problems", resource_check)

    rule = next(item for item in delivery.native_sequence_report(
        source, raw_nodes, unified_style=True, require_edge_padding=False,
        message_resources=[{"resource_id": "records", "description": "记录表", "action": "查询记录"}],
        semantic_baseline={"version": "sequence-diagram-semantic-baseline.v1",
                           "events": [], "participants": []}).rules
        if item.rule_id == "native.resource_wrap")

    assert not rule.passed
    assert calls == {"http": 1, "resource": 1}
    assert rule.detail.count(RESOURCE_ORDER_INTERLEAVED) == 1
    assert HTTP_CONTRACT_LOST not in rule.detail


def test_short_chinese_captions_keep_existing_caption_wrap_free_of_false_positive():
    normal = "返回历史套餐列表\n（套餐编号、名称、订单号、\n统一单号、时间）"
    assert caption_wrap_problems([{"id": "c-normal", "type": "connector",
                                   "connector": {"captions": {"data": [{"text": normal}]}}}]) == []
    assert wrap_label("查询结果") == "查询结果"
