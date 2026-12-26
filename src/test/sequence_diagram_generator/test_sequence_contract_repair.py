"""证据归属、归档扫描及发布授权回归，不依赖渲染器或真实画板。"""
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from toolkit.core.errors import DevflowError
from toolkit.sequence_diagram_generator import SCHEMA_VERSION, delivery, scanner
from toolkit.sequence_diagram_generator.control_flow import build_control_flow
from toolkit.sequence_diagram_generator.feishu import FeishuPublisher
from toolkit.sequence_diagram_generator.host import HostHandoff
from toolkit.sequence_diagram_generator.models import (
    BusinessLabel, ExternalOperation, FlowModel, HostReceipt, HostSubmission, HostTaskResult,
    ProjectContext, PublicationManifest, PublicationReceipt, PublishRequest, ReferenceBundle,
    Requirement, RequirementLink, RequirementSegment, RequirementSnapshot, SemanticAnnotations,
)
from toolkit.sequence_diagram_generator.repository import digest, from_dict
from toolkit.sequence_diagram_generator.requirements import RequirementMapper
from toolkit.sequence_diagram_generator.validation import FlowValidator, resolve_evidence, target_evidence

from model_factory import branch_scope, linear_scope, model, source


@pytest.mark.parametrize("kind", ("step", "control", "external"))
@pytest.mark.parametrize("proof", ("empty", "missing", "foreign", "requirement"))
def test_facts_require_own_code_evidence(kind, proof):
    scope = branch_scope()
    other = linear_scope()
    known = scope.evidence[0].evidence_id
    external = ExternalOperation("external", scope.steps[0].step_id, "服务", (known,),
                                 "boundary", "外部交互", "unknown", "not_observed")
    scope = replace(scope, external=(external,))
    assert FlowValidator().validate_model(model(scope, other)).passed
    foreign = next(item.evidence_id for item in other.evidence if item.evidence_id not in {e.evidence_id for e in scope.evidence})
    refs = {"empty": (), "missing": ("E-missing",), "foreign": (foreign,), "requirement": (known,)}[proof]
    if proof == "requirement":
        scope = replace(scope, evidence=(replace(scope.evidence[0], origin="requirement"), *scope.evidence[1:]))
    if kind == "step":
        scope = replace(scope, steps=(replace(scope.steps[0], evidence_ids=refs), *scope.steps[1:]))
        target = scope.steps[0].step_id
    elif kind == "control":
        scope = replace(scope, controls=(replace(scope.controls[0], evidence_ids=refs),))
        target = scope.controls[0].control_id
    else:
        scope = replace(scope, external=(replace(external, evidence_ids=refs),))
        target = external.operation_id
    scope = replace(scope, control_flow=build_control_flow(scope.sequence, scope.steps, scope.controls, scope.contexts))
    report = FlowValidator().validate_model(model(scope, other))
    assert not report.passed
    assert any(target in rule.detail for rule in report.rules if not rule.passed)
    assert not target_evidence((scope, other))[target]
    if kind == "control":
        assert all(not target_evidence((scope, other))[exit_id] for exit_id in scope.controls[0].exit_ids)


def test_exit_and_symbol_labels_bind_scope_evidence():
    scope = branch_scope()
    snapshot = SimpleNamespace(contents=(("app.py", source().encode()),))
    assert resolve_evidence(model(scope), snapshot).passed
    other = linear_scope()
    assert not resolve_evidence(model(replace(scope, evidence=(replace(scope.evidence[0], anchor="line:999"),))), snapshot).passed
    bindings = target_evidence((scope,))
    control = scope.controls[0]
    assert all(bindings[exit_id] == set(control.evidence_ids) for exit_id in control.exit_ids)
    handoff = HostHandoff(FlowValidator())
    run = "a" * 32
    package = handoff.prepare(SimpleNamespace(run_id=run, execution_mode="native", execution_approval="", project_path="."),
                              (scope.scope.entry_id,), None)
    assert package.protocol_version == SCHEMA_VERSION
    task = package.tasks[0]

    def submit(facts, labels):
        annotation = SemanticAnnotations(tuple(labels), (), (), (), ())
        result = HostTaskResult(task.task_id, annotation, (), ("分析完成",), analyses=(facts,))
        receipt = HostReceipt(task.task_id, digest(package), digest(result), "success", "child", ("tool",),
                              "", "", "", "", task.scope_ids, False, False, 1)
        return handoff.validate(package, HostSubmission(run, digest(package), (receipt,), (result,), 1))

    label = BusinessLabel(control.exit_ids[0], "条件成立", control.evidence_ids, "对应控制出口")
    symbol = scope.symbols[0]
    symbol_label = BusinessLabel(symbol.symbol_id, "业务系统", tuple(bindings[symbol.symbol_id]), "参与者")
    submit(scope, (label, symbol_label))
    with pytest.raises(DevflowError):
        submit(scope, (replace(label, evidence_ids=(other.evidence[0].evidence_id,)), symbol_label))
    # 仅在控制和标签中声明同一伪证据，未提供可解析的本入口证据记录。
    broken = replace(scope, controls=(replace(control, evidence_ids=("E-missing",)),))
    with pytest.raises(DevflowError):
        submit(broken, (replace(label, evidence_ids=("E-missing",)), symbol_label))


def test_input_segments_stay_separate_from_code_facts():
    segment = RequirementSegment("segment", "line:1", "需求", "digest")
    snapshot = RequirementSnapshot("text", "text", "", "", "digest", "digest", "需求", (segment,))
    requirement = Requirement("R-1", (segment.segment_id,), "需求", "requirement_only", "not_evaluated", "待实现")
    assert RequirementMapper().evaluate((snapshot, (requirement,)), (), FlowModel((), ""), "proposal").validation.passed
    scope = branch_scope()
    code_claim = replace(requirement, status="implemented", implementation_assessment="checked")
    link = RequirementLink(code_claim.requirement_id, (scope.steps[0].step_id,), (segment.segment_id,))
    assert not RequirementMapper().evaluate((snapshot, (code_claim,)), (link,), model(scope), "proposal").validation.passed


def _snapshot_context(tmp_path, monkeypatch, files):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".git").mkdir()
    (root / "dirty.py").write_text("dirty", encoding="utf-8")
    context = ProjectContext(root, root / "docs", tmp_path / "state", "project")
    monkeypatch.setattr(scanner, "MAX_FILE_BYTES", 64)
    monkeypatch.setattr(scanner.shutil, "which", lambda _: "git")
    monkeypatch.setattr(scanner.ProjectScanner, "_git", staticmethod(lambda args: SimpleNamespace(returncode=0, stdout="a" * 40)))

    def archive(args, **kwargs):
        path = Path(args[args.index("-o") + 1])
        with ZipFile(path, "w") as zipped:
            for name, content in files.items():
                zipped.writestr(name, content)
        assert path.stat().st_size > scanner.MAX_FILE_BYTES

    monkeypatch.setattr(scanner.subprocess, "run", archive)
    return context


@pytest.mark.parametrize("same_name", (False, True))
def test_archive_outside_inventory_preserves_real_same_name_file(tmp_path, monkeypatch, same_name):
    files = {"app.py": "def run(): pass"}
    if same_name:
        files["source.zip"] = "原始文件"
    context = _snapshot_context(tmp_path, monkeypatch, files)
    snapshot = scanner.ProjectScanner().snapshot(context)
    assert dict(snapshot.contents) == {name: data.encode() for name, data in files.items()}
    assert snapshot.git_commit == "a" * 40
    assert snapshot.fingerprint == digest(tuple((file.path, file.digest) for file in snapshot.files))


def test_real_source_limit_and_git_failure_remain_gates(tmp_path, monkeypatch):
    context = _snapshot_context(tmp_path, monkeypatch, {"source.zip": "x" * 65})
    with pytest.raises(DevflowError, match="source.zip"):
        scanner.ProjectScanner().snapshot(context)
    monkeypatch.setattr(scanner.shutil, "which", lambda _: None)
    with pytest.raises(DevflowError):
        scanner.ProjectScanner().snapshot(context)
    monkeypatch.setattr(scanner.shutil, "which", lambda _: "git")
    monkeypatch.setattr(scanner.ProjectScanner, "_git", staticmethod(lambda args: None))
    with pytest.raises(DevflowError):
        scanner.ProjectScanner().snapshot(context)


def test_publication_requires_explicit_method_and_alternate_choice():
    with pytest.raises(ValueError):
        delivery.validate_delivery_request(delivery.SEQUENCE, delivery.NATIVE_CARDS, "", delivery.NATIVE_CARDS)
    with pytest.raises(PermissionError):
        delivery.validate_delivery_request(delivery.SEQUENCE, delivery.NATIVE_CARDS, "native-board-cards-v1", "")
    original, selected, _, choice = delivery.validate_delivery_request(delivery.SEQUENCE, delivery.NATIVE_CARDS,
                                                                      "native-board-cards-v1", delivery.NATIVE_CARDS)
    final = delivery.delivery_report(original_delivery_type=original, delivery_type=selected, delivered_delivery_type=selected,
                                     type_change_selection=choice, local_status={key: "passed" for key in ("structure", "render", "geometry")},
                                     online_structure="passed", online_geometry="passed",
                                     semantic_baseline_digest="a" * 64, semantic_preserved="passed",
                                     frame_scope="passed", resource_wrap="passed", online_text_geometry="passed")
    assert final.independent_delivery_accepted and not final.original_goal_complete


def test_publication_receipt_requires_exact_type_selection(tmp_path):
    # 写前声明已存在；测试写后不一致在读取布局或更新状态前就被拒绝。
    manifest = PublicationManifest("publication", "a" * 32, "accepted", "board", "scope", "approval",
                                   ReferenceBundle("builtin", "", "", "", "", "", ""), "layout", "prepared", (), "", (),
                                   original_delivery_type=delivery.SEQUENCE, delivery_type=delivery.NATIVE_CARDS,
                                   publication_method="native-board-cards-v1", type_change_selection=delivery.NATIVE_CARDS)
    receipt = {"publication_id": "publication", "accepted_digest": "accepted", "target": "board", "write_scope": "scope",
               "execution_approval": "approval", "layout_digest": "layout", "objects": [], "remote_revision": "",
               "exports": [], "status": "written", "remote_precondition_digest": "", "remote_after_digest": "",
               "write_tool_references": [], "original_delivery_type": delivery.SEQUENCE, "delivery_type": delivery.NATIVE_CARDS,
               "publication_method": "native-board-cards-v1", "observed_delivery_type": delivery.NATIVE_CARDS}
    with pytest.raises(DevflowError):
        from_dict(PublicationReceipt, receipt)
    receipt["type_change_selection"] = delivery.NATIVE_CARDS
    assert from_dict(PublicationReceipt, receipt).type_change_selection == manifest.type_change_selection
    with pytest.raises(DevflowError):
        from_dict(PublicationReceipt, {**receipt, "unknown": "x"})
    path = tmp_path / "receipt.json"
    request = PublishRequest(None, manifest.run_id, "collect", receipt_path=path)
    publisher = FeishuPublisher(None, None, None)
    for choice in ("", delivery.SEQUENCE):
        path.write_text(json.dumps({**receipt, "type_change_selection": choice}), encoding="utf-8")
        with pytest.raises(DevflowError, match="写前声明"):
            publisher.collect(request, manifest)
    path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(DevflowError, match="remote write records are incomplete"):
        publisher.collect(request, manifest)
