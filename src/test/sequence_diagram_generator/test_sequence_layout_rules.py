"""嵌套控制框、业务文案与压线样式的轻量回归；不访问在线画板。"""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.documents import SequenceRenderer
from toolkit.sequence_diagram_generator.models import FlowStep, SequenceArm, SequenceBlock, SequenceStep
from toolkit.sequence_diagram_generator.semantic_baseline import semantic_baseline_from_mermaid

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "skills/sequence-diagram-generator/scripts/widen-frames.mjs"
FIXTURES = Path(__file__).parent / "fixtures"


def sample(name):
    return ((FIXTURES / f"whiteboard-cli-sequence-{name}.mmd").read_text(encoding="utf-8"),
            json.loads((FIXTURES / f"whiteboard-cli-sequence-{name}.json").read_text(encoding="utf-8")))


def widen(tmp_path, raw, prefix="raw", source=None):
    unit, output = tmp_path / f"{prefix}.json", tmp_path / f"{prefix}-widened.json"
    if source is None:
        source = sample("frames")[0]
    source_path = tmp_path / f"{prefix}.mmd"
    source_path.write_text(source, encoding="utf-8")
    unit.write_text(json.dumps({"nodes": raw["nodes"]}, ensure_ascii=False), encoding="utf-8")
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 来运行随 Skill 安装的 JS 工具")
    result = subprocess.run([node, str(SCRIPT), str(source_path), str(unit), str(output)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    return json.loads(output.read_text(encoding="utf-8"))["nodes"], json.loads(result.stdout)


def test_nested_frames_get_distinct_borders_and_pass_native_gate(tmp_path):
    source, raw = sample("frames")
    frames = [node for node in raw["nodes"] if node["type"] == "combined_fragment"]
    assert len(frames) == 3
    assert delivery.native_frame_geometry_problems(raw["nodes"])
    widened, summary = widen(tmp_path, raw, source=source)
    assert delivery.native_frame_geometry_problems(widened) == []
    geometry = {node["id"]: (node["x"], node["width"], node["table"]["meta"]["col_sizes"][0]) for node in widened
                if node["type"] == "combined_fragment"}
    assert len(set(geometry.values())) == 3
    assert [item["nest_depth"] for item in summary["frames"]] == [2, 1, 0]
    for item in summary["frames"]:
        for child in item["child_ids"]:
            parent_x, parent_width, _ = geometry[item["id"]]
            child_x, child_width, _ = geometry[child]
            assert parent_x <= child_x - 16 + 1e-6
            assert parent_x + parent_width >= child_x + child_width + 16 - 1e-6
    arrows, _ = delivery.normalize_sequence_arrow_styles(source, raw["nodes"])
    normalized, _ = delivery.normalize_activation_edges(arrows)
    styled, _ = delivery.normalize_sequence_styles(normalized)
    styled_raw = {"nodes": styled}
    widened_styled, _ = widen(tmp_path, styled_raw, "styled", source=source)
    report = delivery.native_sequence_report(
        source, widened_styled, unified_style=True,
        message_resources=[None] * len(delivery.sequence_expectation(source)["messages"]),
        semantic_baseline=semantic_baseline_from_mermaid(source))
    assert report.passed, [rule.detail for rule in report.rules if not rule.passed]
    assert {"native.frame_nesting", "native.business_language", "native.sequence_style"} <= {
        rule.rule_id for rule in report.rules if rule.passed}


def test_business_language_rejects_code_but_keeps_contract_path_and_table_name():
    bad = ["execute：立即 tryLock(SIM_OPERATE_SYNC_RETRY_LOCK)",
           "doRetryByBusinessNo：findByBusinessNo 查该流水记录",
           "executeSimSync → TerminalCenterService.syncSims → simCardChange",
           "返回 CommonResponse.success(null)",
           "retrySimSync：findByIccid 查当前码号",
           "updateResult：按领取令牌条件回写 SUCCESS 或 FAILED"]
    for text in bad:
        assert delivery.business_language_problems(text), text
    for text in ("POST /v0/admin/esim/sim-operate-sync-records/{businessNo}/retry",
                 "mno_rcp_sim_operate_sync_record（同步记录表）", "查询运营商详情（未授权时不读 APN）",
                 "运营后台", "eSIM", "Redis（重试互斥锁）", "返回写入结果"):
        assert delivery.business_language_problems(text) == [], text


def test_renderer_uses_business_labels_for_participants_messages_and_controls():
    call = FlowStep("c", "root", "call", "app.flow", "app.helper", "lookup", "", ("e",),
                    sender_role="service", receiver_role="service")
    returned = FlowStep("r", "root", "call_return", "app.flow", "app.helper", "call returned", "", ("e",),
                        ("c",), "observed", sender_role="service", receiver_role="service")
    block = SequenceBlock("B", "alt", "x", (
        SequenceArm("E1", "true", (SequenceStep("c"), SequenceStep("r"))), SequenceArm("E2", "false", ())))
    tree = SequenceBlock("root", "sequence", "", (SequenceArm("", "", (block,)),))
    labels = {"app.flow": "下单服务", "app.helper": "库存服务", "c": "查询可用库存", "r": "返回可用库存",
              "B": "库存是否充足", "E1": "库存充足", "E2": "库存不足"}
    diagram, _ = SequenceRenderer()._diagram(tree, {"c": call, "r": returned}, labels, "x.md",
                                             "implementation", {}, root_name="app.flow")
    for visible in ("participant P0 as 下单服务", "participant P1 as 库存服务", "查询可用库存",
                    "返回可用库存", "alt 库存充足", "else 库存不足"):
        assert visible in diagram, diagram
    assert delivery.mermaid_language_problems(diagram) == []
    bad = diagram.replace("查询可用库存", "findByBusinessNo 查询库存")
    assert delivery.mermaid_language_problems(bad)


def test_native_language_gate_reports_captions_conditions_and_lifelines():
    raw = sample("frames")[1]
    assert delivery.sequence_language_problems(raw["nodes"]) == []
    damaged = deepcopy(raw["nodes"])
    next(node for node in damaged if node["type"] == "connector")["connector"]["captions"]["data"][0]["text"] = "findByBusinessNo 查询"
    next(node for node in damaged if node["type"] == "combined_fragment")["table"]["cells"][1]["text"]["text"] = "[tryLock(x)]"
    assert any("连线文字" in item for item in delivery.sequence_language_problems(damaged))
    assert any("控制框条件" in item for item in delivery.sequence_language_problems(damaged))
