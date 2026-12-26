"""交付报告必须分别持有语义、范围、资源与真实文字几何证据，旧回执不得继承通过。"""
import json
from pathlib import Path

from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.models import (
    BoardExport, DeliveryReport, NativeGeometryReport,
)
from toolkit.sequence_diagram_generator.repository import from_dict, to_dict


def complete_report(**overrides):
    values = dict(
        original_delivery_type=delivery.SEQUENCE, delivery_type=delivery.SEQUENCE,
        delivered_delivery_type=delivery.SEQUENCE,
        local_status={"structure": "passed", "render": "passed", "geometry": "passed"},
        online_structure="passed", online_geometry="passed",
        semantic_baseline_digest="a" * 64, semantic_preserved="passed",
        frame_scope="passed", resource_wrap="passed", online_text_geometry="passed",
    )
    values.update(overrides)
    return delivery.delivery_report(**values)


def test_each_new_sequence_gate_is_required_for_both_completion_flags():
    report = complete_report()
    assert report.online_ok if hasattr(report, "online_ok") else report.online_accepted
    assert report.original_goal_complete
    assert report.independent_delivery_accepted is False
    # 替代类型使用新字段时也必须合规且通过语义门禁。
    assert complete_report(converter_defects=()).original_goal_complete
    for field in ("semantic_preserved", "frame_scope", "resource_wrap", "online_text_geometry"):
        missing = complete_report(**{field: "not_run"})
        assert not missing.online_accepted and not missing.original_goal_complete, field
        assert any(field == "semantic_preserved" or "未通过" in item for item in missing.blockers), field
        for bad in ("failed", "not_recorded"):
            assert not complete_report(**{field: bad}).online_accepted
    assert not complete_report(semantic_baseline_digest="").online_accepted
    assert not complete_report(converter_defects=("whiteboard-cli: 控制框标题竖排",)).online_accepted
    # 另一交付类型同样不能绕过语义保持；仍需该项通过才有独立交付完成位。
    alternate = complete_report(original_delivery_type=delivery.NATIVE_CARDS,
                               delivery_type=delivery.NATIVE_CARDS,
                               delivered_delivery_type=delivery.NATIVE_CARDS,
                               semantic_preserved="not_recorded")
    assert not alternate.independent_delivery_accepted and not alternate.original_goal_complete
    independent = complete_report(original_delivery_type=delivery.SEQUENCE, delivery_type=delivery.NATIVE_CARDS,
                                  delivered_delivery_type=delivery.NATIVE_CARDS,
                                  type_change_selection=delivery.NATIVE_CARDS,
                                  frame_scope="not_run", resource_wrap="not_run", online_text_geometry="not_run")
    assert independent.independent_delivery_accepted and not independent.original_goal_complete


def test_new_sequence_report_ignores_legacy_online_pass_when_specialized_evidence_missing():
    old = {
        "original_delivery_type": "sequence-diagram", "selected_delivery_type": "sequence-diagram",
        "delivered_delivery_type": "sequence-diagram", "original_type_match": True,
        "selected_type_match": True, "type_change_authorized": False,
        "local_structure": "passed", "local_render": "passed", "local_geometry": "passed",
        "online_structure": "passed", "online_geometry": "passed", "online_type": "passed",
        "online_accepted": True, "original_goal_complete": True,
        "independent_delivery_accepted": True, "blockers": [],
    }
    restored = from_dict(DeliveryReport, old)
    assert restored.semantic_preserved == "not_recorded"
    assert restored.frame_scope == restored.resource_wrap == restored.online_text_geometry == "not_recorded"
    assert not restored.online_accepted and not restored.original_goal_complete
    assert not restored.independent_delivery_accepted
    # 读取本身不重写历史数据中的旧通过位。
    assert to_dict(restored)["online_accepted"] is False


def geometry(tmp_path, **overrides):
    native = tmp_path / "native.json"
    preview = tmp_path / "preview.png"
    native.write_bytes(b"current-native")
    preview.write_bytes(b"current-preview")
    values = dict(
        scene_id="scene", target="online", preview_path=str(preview),
        preview_digest="p" * 64, placement_digest="n" * 64, tool_reference="browser@1+file",
        status="passed", control_text_geometry="passed", frame_scope="passed",
        resource_wrap="passed", semantic_baseline_digest="b" * 64, semantic_preserved="passed",
        measurement_basis="SVG text boxes measured with browser@1",
    )
    values.update(overrides)
    return NativeGeometryReport(**values)


def check_geometry(report, tmp_path, **overrides):
    values = dict(target="online", scene_id="scene", preview_path=str(tmp_path / "preview.png"),
                  preview_digest="p" * 64, placement_digest="n" * 64)
    values.update(overrides)
    return delivery.geometry_evidence_problems(report, **values)


def test_geometry_evidence_requires_all_specialized_measurements(tmp_path):
    assert check_geometry(geometry(tmp_path), tmp_path) == ()
    for field in ("control_text_geometry", "frame_scope", "resource_wrap", "semantic_preserved"):
        report = geometry(tmp_path, **{field: "not_recorded"})
        assert any("未通过或未记录" in item for item in check_geometry(report, tmp_path)), field
        report = geometry(tmp_path, **{field: "failed"})
        assert any("未通过或未记录" in item for item in check_geometry(report, tmp_path)), field
    assert any("digest" in item or "语义基线" in item
               for item in check_geometry(geometry(tmp_path, semantic_baseline_digest=""), tmp_path))
    assert any("measurement" in item or "测量" in item or "几何" in item
               for item in check_geometry(geometry(tmp_path, measurement_basis=""), tmp_path))
    for field, values in (("control_text_problems", ("alt f1: 逐字纵排",)),
                          ("frame_scope_problems", ("opt f2: 覆盖无关参与方",)),
                          ("resource_wrap_problems", ("c1: RESOURCE_ID_SPLIT",)),
                          ("semantic_problems", ("缺少返回 r1",)),
                          ("converter_defects", ("whiteboard-cli 标题竖排",))):
        report = geometry(tmp_path, **{field: values})
        assert any(values[0] in item for item in check_geometry(report, tmp_path)), field
    assert any("whiteboard-cli" in item for item in check_geometry(
        geometry(tmp_path, converter_defects=("whiteboard-cli 标题竖排",)), tmp_path))
    # 普通交叉为 0 也不能抵消独立的文字纵排失败。
    report = geometry(tmp_path, text_crossings=0, text_overlaps=0, control_text_geometry="failed",
                      control_text_problems=("alt f1: 标题逐字纵排",))
    assert any("逐字纵排" in item for item in check_geometry(report, tmp_path))


def test_old_geometry_receipt_cannot_retain_board_visual_pass():
    value = {
        "scene_id": "scene", "local_native_path": "a", "local_preview_path": "b",
        "remote_native_path": "c", "remote_preview_path": "d", "local_native_digest": "l",
        "local_preview_digest": "p", "remote_native_digest": "r", "remote_preview_digest": "q",
        "visual_review_reference": "legacy", "visual_review_passed": True,
        "comparison_reference": "legacy",
        "local_geometry_report": {
            "scene_id": "scene", "target": "local", "preview_path": "b",
            "preview_digest": "p", "placement_digest": "l", "tool_reference": "legacy", "status": "passed",
            "text_crossings": 0, "text_overlaps": 0, "clipped_text": 0, "small_text": 0,
        },
        "online_geometry_report": {
            "scene_id": "scene", "target": "online", "preview_path": "d",
            "preview_digest": "q", "placement_digest": "r", "tool_reference": "legacy", "status": "passed",
            "text_crossings": 0, "text_overlaps": 0, "clipped_text": 0, "small_text": 0,
        },
    }
    restored = from_dict(BoardExport, value)
    assert restored.online_geometry_report.control_text_geometry == "not_recorded"
    assert restored.visual_review_passed is False
