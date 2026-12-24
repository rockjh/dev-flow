"""Activation gates shared by all four diagram producers."""
import pytest

from toolkit.core.sequence import (Activations, SEQUENCE_LAYOUT, display_width, ensure_sequence_layout,
                                   text_layout_errors, validate_sequence, wrap_label, wrap_sequence_labels)
from toolkit.python_api_test_generator.parse_openapi import render_case_documentation
from toolkit.sequence_diagram_generator.documents import SequenceRenderer
from toolkit.sequence_diagram_generator.models import FlowStep, SequenceArm, SequenceBlock, SequenceStep


VALID = """sequenceDiagram
autonumber
actor User
participant Service
participant DB
activate User
User->>Service: request
activate Service
alt found
Service->>DB: read
activate DB
DB-->>Service: result
deactivate DB
else empty
Note over Service: no record
end
Service-->>User: response
deactivate Service
deactivate User
"""


@pytest.mark.parametrize("diagram", [
    VALID.replace("activate DB\n", "", 1),
    VALID.replace("deactivate DB\n", "", 1),
    VALID.replace("participant DB", "participant Other"),
    VALID.replace("deactivate DB\nelse", "else"),
    VALID.replace("activate Service", "deactivate Service", 1),
    "sequenceDiagram\nautonumber\nactor User\nUser->>User: action",
])
def test_shared_gate_rejects_missing_illegal_and_branch_leaking_activations(diagram):
    assert validate_sequence(diagram)


def test_valid_branches_and_inline_mermaid_activation():
    assert validate_sequence(VALID) == []
    inline = VALID.replace("User->>Service: request\nactivate Service", "User->>+Service: request")
    inline = inline.replace("Service-->>User: response\ndeactivate Service", "Service-->>-User: response")
    assert validate_sequence(inline) == []


def test_request_triggered_activation_rejects_eager_bars_and_keeps_legacy_check():
    eager = VALID.replace("User->>Service: request\nactivate Service", "activate Service\nUser->>Service: request")
    eager = eager.replace("Service->>DB: read\nactivate DB", "Service->>DB: read").replace("alt found", "activate DB\nalt found")
    eager = eager.replace("deactivate DB\nelse", "else").replace("end\nService-->>User", "end\ndeactivate DB\nService-->>User")
    assert validate_sequence(eager) == []
    # 预激活是首尾留白的必要条件，不再要求 activate 紧跟请求消息。
    assert validate_sequence(eager, activation_on_request=True) == []
    assert validate_sequence(VALID, activation_on_request=True) == []
    inline = VALID.replace("Service->>DB: read\nactivate DB", "Service->>+DB: read")
    assert validate_sequence(inline, activation_on_request=True) == []


def test_shared_gate_keeps_accepting_evidence_bounded_activation_windows():
    # 归档合法稿：处理方在请求前已激活、返回方为 actor、结尾以 Note 记录未确认部分。
    early_open = VALID.replace("User->>Service: request\nactivate Service", "activate Service\nUser->>Service: request")
    assert validate_sequence(early_open) == []
    notification = ("sequenceDiagram\nautonumber\nactor User\nparticipant Service\nactivate User\n"
                    "User->>Service: request\nactivate Service\n"
                    "Service--)User: notification\n"
                    "Service-->>User: accepted\ndeactivate Service\ndeactivate User\n")
    assert validate_sequence(notification) == []
    trailing_note = VALID + "Note over Service: 执行观察到此处，未确认完成\n"
    assert validate_sequence(trailing_note) == []
    # 缺少任何参与者的激活、额外关闭与未闭合激活仍是硬错误。
    assert any("lacks activation" in error for error in validate_sequence(VALID.replace("activate DB\n", "", 1)))
    assert validate_sequence(VALID + "deactivate DB\n")
    assert validate_sequence(VALID.replace("deactivate DB\n", "", 1))


def test_sequence_receiver_activates_after_request_and_root_closes_after_response():
    call = FlowStep("request", "root", "call", "Caller", "Service", "请求", "", ("evidence",),
                    sender_role="actor", receiver_role="service")
    returned = FlowStep("response", "root", "call_return", "Caller", "Service", "结果", "", ("evidence",),
                        ("request",), "observed", sender_role="actor", receiver_role="service")
    tree = SequenceBlock("root", "sequence", "", (SequenceArm("", "", tuple(SequenceStep(step.step_id) for step in (call, returned))),))
    diagram, _ = SequenceRenderer()._diagram(tree, {step.step_id: step for step in (call, returned)},
                                            {}, "example.md", "implementation", {})
    assert validate_sequence(diagram, activation_on_request=True) == []
    lines = diagram.splitlines()
    assert lines[lines.index("P0->>P1: 请求") - 2] == "activate P0"
    assert lines[lines.index("P0->>P1: 请求") - 1] == "activate P1"
    assert lines[lines.index("P1-->>P0: 结果") + 1] == "deactivate P1"
    assert lines[-1] == "deactivate P0"


def test_right_and_left_notes_are_valid_scoped_notes():
    for position in ("right of", "left of"):
        diagram = VALID.replace("Note over Service: no record", f"Note {position} Service: no record")
        assert validate_sequence(diagram) == []


def test_same_lifeline_nested_calls_must_return_in_order():
    activations = Activations([], {"Service"})
    activations.open("outer", "Service")
    activations.open("inner", "Service")
    with pytest.raises(ValueError, match="ACTIVATION_RETURN_ORDER_INVALID"):
        activations.close("outer")
    activations.close("inner")
    activations.close("outer")
    assert not activations.active


def test_api_templates_generate_activations_for_all_participants():
    import re
    value = render_case_documentation([{"id": "C1", "endpoint_id": "E1", "flow_required": True}],
                                     [{"id": "E1", "method": "GET", "path": "/items"}])
    diagrams = re.findall(r"```mermaid\n(.*?)```", value, re.S)
    assert len(diagrams) == 2
    assert all(validate_sequence(diagram) == [] for diagram in diagrams)
    assert all("actor C" in diagram and "activate C" in diagram and "deactivate C" in diagram for diagram in diagrams)


def test_sequence_call_instances_close_inside_each_control_arm():
    steps = {}
    arms = []
    for index in range(2):
        call_id, return_id = f"call{index}", f"return{index}"
        steps[call_id] = FlowStep(call_id, "root", "call", "Service", "DB", "read", "", ("evidence",), receiver_role="database")
        steps[return_id] = FlowStep(return_id, "root", "call_return", "Service", "DB", "result", "", ("evidence",),
                                   (call_id,), "observed", receiver_role="database")
        arms.append(SequenceArm(f"exit{index}", f"condition{index}", (SequenceStep(call_id), SequenceStep(return_id))))
    tree = SequenceBlock("branch", "alt", "condition", tuple(arms))
    diagram, positions = SequenceRenderer()._diagram(tree, steps, {}, "example.md", "implementation", {})
    assert validate_sequence(diagram) == []
    first, second = diagram.split("else condition1")
    # 入口 Service 最左为 P0，在控制框外保持激活、跨分支共享同一跨度；分支内只开关 P1 DB。
    assert "activate P0" in first.splitlines() and "deactivate P0" not in first.splitlines()
    assert "activate P0" not in second.splitlines() and "deactivate P0" in second.splitlines()
    assert diagram.splitlines().count("activate P1") == diagram.splitlines().count("deactivate P1") == 2
    assert first.splitlines().count("activate P1") == first.splitlines().count("deactivate P1") == 1
    assert second.splitlines().count("activate P1") == second.splitlines().count("deactivate P1") == 1
    assert {position.target_id for position in positions} >= set(steps)


def test_sequence_proposal_actor_activates_and_unobserved_call_does_not_return():
    step = FlowStep("submit", "root", "dispatch", "User", "Queue", "publish", "", ("requirement",),
                    sender_role="actor", receiver_role="middleware")
    tree = SequenceBlock("root", "sequence", "", (SequenceArm("", "", (SequenceStep(step.step_id),)),))
    diagram, _ = SequenceRenderer()._diagram(tree, {step.step_id: step}, {}, "proposal.md", "proposal", {})
    assert validate_sequence(diagram) == []
    assert "actor P0" in diagram and "activate P0" in diagram
    assert "participant P1 as Queue" in diagram
    assert "P0-)P1: [需求方案] publish" in diagram
    assert "-->>" not in diagram


def test_domain_document_gates_reject_removed_activations(tmp_path):
    from toolkit.biz_flow_doc_generator.documents import _validate_mermaid
    from toolkit.python_api_test_generator.e2e.document_gate import _parse_mermaid

    diagram = VALID.replace("alt found", "alt 分支1 找到数据").replace("else empty", "else 分支2 无数据")
    diagram = diagram.replace("DB-->>Service: result", "DB-->>Service: 协议成功：落库，未投递消息")
    diagram = diagram.replace("no record", "协议成功：未落库，未投递消息")
    diagram = diagram.replace("response", "协议成功：落库，未投递消息")
    markdown = "```mermaid\n" + diagram + "```"
    path = tmp_path / "CASES.md"
    assert _validate_mermaid(diagram, render=False) == []
    assert _parse_mermaid(markdown, path, "查询", 1) == []
    invalid = diagram.replace("activate DB\n", "", 1)
    assert _validate_mermaid(invalid, render=False)
    assert any("activation" in issue.reason for issue in _parse_mermaid("```mermaid\n" + invalid + "```", path, "查询", 1))


def test_e2e_single_service_has_activation_without_invented_response(tmp_path):
    import re
    from toolkit.python_api_test_generator.e2e.materialize import _definition

    _, _, _, content = _definition(tmp_path, {"id": "READ", "participants": ["Service"], "protocol_refs": ["read"]},
                                   {"operations": [{"id": "read", "kind": "http", "method": "GET", "path": "/items"}]}, owner="fixture")
    diagram = re.search(r"```mermaid\n(.*?)```", content, re.S)[1]
    assert validate_sequence(diagram) == []
    assert "-->>" not in diagram


def test_long_visible_labels_must_wrap_and_short_labels_stay_unchanged():
    long_message = "这是一个必须在语义边界折行的很长业务说明用于验证文字不会压住生命线和其他图形"
    assert display_width(long_message) > 40
    assert wrap_label("短消息") == "短消息"
    overflowing = VALID.replace("request", long_message, 1)
    assert any("insert <br/>" in error for error in validate_sequence(overflowing))
    wrapped = wrap_sequence_labels(overflowing)
    assert "<br/>" in wrapped
    assert validate_sequence(wrapped) == []
    for line in wrapped.splitlines():
        if "->>" in line:
            for segment in line.split(": ", 1)[1].split("<br/>"):
                assert display_width(segment) <= 32


def test_display_width_counts_fullwidth_brackets_in_lifeline_labels():
    # 供领域渲染器计算“业务标签（技术身份）”预算时复用同一口径。
    assert display_width("标签（Service）") == 15


def test_participant_note_and_control_labels_wrap_without_losing_text():
    participant = "一个非常长的参与者名称用于验证生命线标签折行且不丢字"
    note = "这是一段非常长的便签说明用于验证便签文字折行后不会压住生命线"
    condition = "这是一个非常长的循环条件说明用于验证控制标签折行"
    diagram = ("sequenceDiagram\nautonumber\n" + f"participant S as {participant}\n" + "activate S\n"
               + f"Note over S: {note}\n" + f"loop {condition}\nS->>S: 执行\ndeactivate S\nend\n")
    assert text_layout_errors(diagram)
    wrapped = wrap_sequence_labels(diagram)
    assert text_layout_errors(wrapped) == []
    assert wrapped.replace("<br/>", "") != wrapped
    for expected in (participant, note, condition):
        assert expected in wrapped.replace("<br/>", "")


def test_label_wrapping_keeps_table_and_interface_identifiers_intact():
    # 表名/主题/接口名是业务对象身份，不能为了 32 宽度把标识符拆成两段。
    message = "新增 mno_traffic_device_iccid_member<br/>记录"
    wrapped = wrap_label(message)
    assert wrapped == "新增 mno_traffic_device_iccid_member<br/>记录"
    assert "iccid_me<br/>mber" not in wrapped
    interface = "同步 IRcpVehicleDeviceSyncService 结果"
    assert "IRcpVehicleDeviceSyncService" in wrap_label(interface).replace("<br/>", "")


def test_overlong_identifier_breaks_only_after_separators():
    token = "SD-MNO-vehicle-device-card-relation-change-name-that-is-too-long"
    wrapped = wrap_label(token)
    segments = wrapped.split("<br/>")
    assert "".join(segments) == token
    assert len(segments) > 1
    assert all(segment[-1] in "_-./:" for segment in segments[:-1])


def test_default_layout_is_added_only_when_the_diagram_has_no_init_directive():
    plain = "sequenceDiagram\nautonumber\nparticipant S as 服务\nactivate S\ndeactivate S\n"
    assert ensure_sequence_layout(plain).startswith(SEQUENCE_LAYOUT + "\n")
    configured = '%%{init: {"sequence": {"wrap": true}}}%%\n' + plain
    assert ensure_sequence_layout(configured) == configured
