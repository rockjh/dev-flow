"""新增专项门禁的回归：原生报告分项独立可用，不相互替代。"""
import json
from pathlib import Path

from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.frame_scope import native_frame_scope_problems
from toolkit.sequence_diagram_generator.semantic_baseline import (
    build_semantic_baseline, semantic_baseline_from_mermaid, semantic_problems_for_mermaid,
)
from toolkit.sequence_diagram_generator.svg_geometry import control_text_geometry
from toolkit.sequence_diagram_generator.semantic_baseline import semantic_baseline_problems
from model_factory import linear_scope, model
from toolkit.sequence_diagram_generator.models import SemanticAnnotations, RequirementReport, ValidationReport

ROOT = Path(__file__).resolve().parents[3]
FIX = Path(__file__).parent / "fixtures"
ANNOT = SemanticAnnotations((), (), (), (), ())
REPORT = RequirementReport((), (), 0, 0, "", ValidationReport(()))


def frames():
    return ((FIX / "whiteboard-cli-sequence-frames.mmd").read_text(encoding="utf-8"),
            json.loads((FIX / "whiteboard-cli-sequence-frames.json").read_text(encoding="utf-8"))["nodes"])


def rules(report):
    return {item.rule_id: item for item in report.rules}


def test_native_unified_report_separates_semantic_resource_and_frame_scope(tmp_path):
    import shutil
    import subprocess

    source, raw = frames()
    arrows, _ = delivery.normalize_sequence_arrow_styles(source, raw)
    normalized, _ = delivery.normalize_activation_edges(arrows)
    styled, _ = delivery.normalize_sequence_styles(normalized)
    # 旧转换稿是全局宽度，不能直接通过局部范围；由真实 Node 脚本生成候选。
    raw_path, source_path, out_path = tmp_path / "raw.json", tmp_path / "source.mmd", tmp_path / "out.json"
    source_path.write_text(source, encoding="utf-8")
    raw_path.write_text(json.dumps({"nodes": styled}, ensure_ascii=False), encoding="utf-8")
    node = shutil.which("node")
    assert node, "需要 Node.js 执行随 Skill 安装的控制框范围调整脚本"
    result = subprocess.run([node, str(ROOT / "skills/sequence-diagram-generator/scripts/widen-frames.mjs"),
                             str(source_path), str(raw_path), str(out_path)], capture_output=True,
                            text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    widened = json.loads(out_path.read_text(encoding="utf-8"))["nodes"]
    assert native_frame_scope_problems(source, widened, unified_style=True) == []
    semantic = semantic_baseline_from_mermaid(source, view="implementation")
    resources = [None] * len(delivery.sequence_expectation(source)["messages"])
    report = delivery.native_sequence_report(
        source, widened, unified_style=True, message_resources=resources, semantic_baseline=semantic)
    assert report.passed, [item.detail for item in report.rules if not item.passed]
    assert {"native.frame_nesting", "native.frame_scope", "native.resource_wrap",
            "native.semantic_baseline", "native.message_sequence"} <= set(rules(report))
    # 资源记录是独立输入；缺失不能被当作“没有资源消息”通过。
    without = rules(delivery.native_sequence_report(source, widened, unified_style=True))["native.resource_wrap"]
    assert not without.passed and "缺少结构化消息资源记录" in without.detail
    # 无冻结基线时原生转换自洽也不通过语义保持。
    missing = rules(delivery.native_sequence_report(
        source, widened, unified_style=True, message_resources=resources))["native.semantic_baseline"]
    assert not missing.passed and "缺少冻结语义基线" in missing.detail


def test_scope_checks_business_union_not_a_global_lifeline_span():
    source, raw = frames()
    # 真实 frames 三框的本地业务参与方仅 O/D，不应因为调用方 U 被激活而圈入。
    source_obj = raw
    for node in source_obj:
        if node.get("type") == "combined_fragment":
            assert node["x"] <= 230 and node["x"] + node["table"]["meta"]["col_sizes"][0] >= 550
            assert node["x"] > 25 - 24  # 排除全图 left：U x=25 - 24 = 1 的全局扩框
    assert native_frame_scope_problems(source, raw)  # 未扩框旧稿不满足局部几何，但错误是范围而非结构绑定


def test_semantic_baseline_without_frozen_model_is_not_current_model_identity():
    scope = linear_scope()
    baseline = build_semantic_baseline(model(scope), ANNOT, "implementation", REPORT)
    source = baseline["scenes"][0]
    from toolkit.sequence_diagram_generator.documents import SequenceRenderer
    candidate = SequenceRenderer().build(model(scope), ANNOT, "implementation", REPORT).scenes[0].mermaid
    assert semantic_problems_for_mermaid(candidate, source) == []
    # 从已验收 Mermaid 冻结的基线没有模型资源/证据身份，不能因该图自洽冒充完整模型基线。
    loose = semantic_baseline_from_mermaid(candidate, view="implementation")
    assert semantic_baseline_problems(baseline, loose)


def test_svg_geometry_unbound_svg_is_not_zero_collisions_pass():
    source, raw = frames()
    report = control_text_geometry("<svg xmlns='http://www.w3.org/2000/svg'/>", raw)
    assert report.status == "unverified" and report.problems
    assert not control_text_geometry("<svg/>", raw).status == "passed"
