"""生命线边界与消息资源结构化门禁回归；只使用中性合成名称。"""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from toolkit.core.lifeline import (
    BOUNDARY_ROLES, lifeline_boundary_problems, message_resource_consistency_problems,
)
from toolkit.core.errors import DevflowError
from toolkit.sequence_diagram_generator import delivery
from toolkit.sequence_diagram_generator.documents import SequenceRenderer
from toolkit.sequence_diagram_generator.models import (
    BoundaryDeclaration, BusinessLabel, MessageResource, Requirement, RequirementReport,
    SemanticAnnotations, ValidationReport,
)
from toolkit.sequence_diagram_generator.validation import (
    FlowValidator, proposal_lifeline_problems, scope_lifeline_problems,
)

from model_factory import branch_scope, linear_scope, model

FIXTURES = Path(__file__).parent / "fixtures"


def _boundary(alias, role, identity=None):
    return BoundaryDeclaration(alias, role, identity or f"boundary:{alias}", ("e",))


def _resource(resource_id="orders", description="订单记录", action="读取订单", refs=("e",)):
    return MessageResource(resource_id, description, action, refs)


def test_allowed_boundary_categories_pass_and_resource_roles_are_narrowed():
    allowed = ("actor", "caller", "service", "external", "middleware", "database", "storage")
    assert allowed == tuple(sorted(BOUNDARY_ROLES, key=allowed.index))
    declarations = [_boundary(f"P{i}", role) for i, role in enumerate(allowed)]
    assert lifeline_boundary_problems(declarations) == []
    # 领域可把允许类别收窄；资源级类别或执行器永远不能被共享规则接受。
    assert lifeline_boundary_problems([_boundary("A", "database"), _boundary("B", "service")]) == []
    for role in ("executor", "table", "topic", "thread_pool", "component"):
        assert any("FORBIDDEN" in problem for problem in lifeline_boundary_problems([_boundary("X", role)]))


def test_duplicate_aliases_identities_and_missing_evidence_fail():
    assert any("DUPLICATE_IDENTITY" in problem for problem in lifeline_boundary_problems([
        _boundary("T1", "database", "orders"), _boundary("T2", "database", "orders")]))
    assert any("ROLE_CONFLICT" in problem for problem in lifeline_boundary_problems([
        _boundary("X", "database"), _boundary("X", "service")]))
    assert any("EVIDENCE_REQUIRED" in problem for problem in lifeline_boundary_problems([
        BoundaryDeclaration("X", "database", "orders", ())]))
    assert any("IDENTITY_REQUIRED" in problem for problem in lifeline_boundary_problems([
        BoundaryDeclaration("X", "database", "", ("e",))]))


def test_message_resource_requires_concrete_resource_description_action_and_evidence():
    assert message_resource_consistency_problems([{
        "sender": "S", "receiver": "D", "sender_role": "service", "receiver_role": "database",
        "sender_resource": None, "receiver_resource": _resource(),
    }], [_boundary("S", "service"), _boundary("D", "database")]) == []
    for field, token in (("resource_id", "RESOURCE_ID"), ("description", "DESCRIPTION"),
                         ("action", "ACTION"), ("evidence_ids", "EVIDENCE_IDS")):
        resource = _resource()
        value = {field: () if field == "evidence_ids" else ""}[field]
        bad = replace(resource, **{field: value})
        problems = message_resource_consistency_problems([{
            "sender": "S", "receiver": "D", "sender_role": "service", "receiver_role": "database",
            "sender_resource": None, "receiver_resource": bad,
        }], [_boundary("S", "service"), _boundary("D", "database")])
        assert any(token in problem for problem in problems), (field, problems)
    missing = message_resource_consistency_problems([{
        "sender": "S", "receiver": "D", "sender_role": "service", "receiver_role": "database",
        "sender_resource": None, "receiver_resource": None,
    }], [_boundary("S", "service"), _boundary("D", "database")])
    assert any("RESOURCE_REQUIRED" in problem for problem in missing)
    # 同一资源必须保持同一标识与描述；不同动作是不同消息语义。
    inconsistent = message_resource_consistency_problems([{
        "sender": "S", "receiver": "D", "sender_role": "service", "receiver_role": "database",
        "sender_resource": None, "receiver_resource": _resource(description="订单记录"),
    }, {
        "sender": "S", "receiver": "D", "sender_role": "service", "receiver_role": "database",
        "sender_resource": None, "receiver_resource": _resource(description="库存记录", action="写入订单"),
    }], [_boundary("S", "service"), _boundary("D", "database")])
    assert any("INCONSISTENT" in problem for problem in inconsistent)


def test_one_database_boundary_serves_multiple_resources_on_their_messages():
    scope = linear_scope()
    step = next(item for item in scope.steps if item.kind == "call")
    step = replace(step, sender="linear.flow", receiver="db-boundary", sender_role="service",
                   receiver_role="database", receiver_resource=_resource("orders", "订单记录", "读取订单", step.evidence_ids))
    returned = next(item for item in scope.steps if item.kind == "call_return")
    returned = replace(returned, sender="linear.flow", receiver="db-boundary", sender_role="service",
                       receiver_role="database", receiver_resource=None)
    other = replace(step, step_id="second", receiver_resource=_resource("invoices", "发票记录", "查询发票", step.evidence_ids))
    steps = tuple(step if item.step_id == step.step_id else returned if item.step_id == returned.step_id else item
                  for item in scope.steps) + (other,)
    boundaries = (BoundaryDeclaration("linear.flow", "service", "linear.flow", (step.evidence_ids[0],)),
                  BoundaryDeclaration("linear.lookup", "service", "linear.lookup", (step.evidence_ids[0],)),
                  BoundaryDeclaration("db-boundary", "database", "db:orders", (step.evidence_ids[0],)))
    changed = replace(scope, steps=steps, boundaries=boundaries)
    # 两条消息访问不同对象但共用同一条数据库生命线，结构化校验应通过资源部分。
    _, resource_errors = __import__("toolkit.sequence_diagram_generator.validation", fromlist=["scope_lifeline_report"]).scope_lifeline_report(changed)
    assert not [problem for problem in resource_errors if "RESOURCE" in problem]


def test_scope_and_proposal_gates_reject_resource_lifelines_and_missing_resource():
    scope = branch_scope()
    assert scope_lifeline_problems(scope) == []
    bad = replace(scope, boundaries=(BoundaryDeclaration("app.flow", "database", "orders", ("e",)),))
    assert any("EVIDENCE_INVALID" in problem or "FORBIDDEN" in problem for problem in scope_lifeline_problems(bad))
    no_boundary = replace(scope, boundaries=())
    assert any("DECLARATION_MISSING" in problem for problem in scope_lifeline_problems(no_boundary))
    # 把步骤接收端声明为数据库边界但消息缺少资源记录必须失败。
    step = scope.steps[0]
    changed = replace(scope, boundaries=(
        BoundaryDeclaration("app.flow", "service", "app.flow", step.evidence_ids),
        BoundaryDeclaration("db-boundary", "database", "db:orders", step.evidence_ids),
    ), steps=(replace(step, kind="call", receiver="db-boundary", receiver_role="database", receiver_resource=None),))
    problems = scope_lifeline_problems(changed)
    assert any("RESOURCE_REQUIRED" in problem for problem in problems), problems
    annotations = SemanticAnnotations((), (), (), (), (), proposed_boundaries=())
    # 提案边界声明只允许覆盖实际提案生命线，不能挂无步骤使用的背景边界。
    unused = SemanticAnnotations((), (), (), (), (), proposed_boundaries=(
        BoundaryDeclaration("caller", "caller", "caller", ("R-1",)),
    ))
    assert any("UNUSED" in problem for problem in proposal_lifeline_problems(unused, {"R-1"}))
    assert proposal_lifeline_problems(annotations, {"R-1"}) == []


def test_document_gate_emits_structured_boundary_and_resource_rules():
    scope = branch_scope()
    annotations = SemanticAnnotations((), (), (), (), ())
    report = RequirementReport((), (), 0, 0, "checked", ValidationReport(()))
    renderer = SequenceRenderer()
    bundle = renderer.build(model(scope), annotations, "implementation", report)
    validator = FlowValidator()
    assert {rule.rule_id for rule in validator.validate_model(model(scope)).rules} >= {
        "model.lifeline_boundary", "model.message_resource"}
    passed = validator.validate_bundle(bundle, model(scope), annotations, "implementation", renderer)
    # 旧录制事实的可见步骤标签是代码词；本回归只核对新增结构化边界/资源规则，业务文案规则保持原判定。
    assert all(rule.passed for rule in passed.rules if rule.rule_id in {
        "document.lifeline_boundary", "document.message_resource"}), [rule.detail for rule in passed.rules if not rule.passed]
    # 去掉结构化边界声明后，文档门禁必须报出新的规则且不可被图上的标签蒙混。
    broken_scope = replace(scope, boundaries=())
    broken_model = model(broken_scope)
    broken = validator.validate_bundle(renderer.build(broken_model, annotations, "implementation", report),
                                       broken_model, annotations, "implementation", renderer)
    assert any(rule.rule_id == "document.lifeline_boundary" and not rule.passed for rule in broken.rules)


def _native_sample():
    source = (FIXTURES / "whiteboard-cli-sequence-frames.mmd").read_text(encoding="utf-8")
    raw = json.loads((FIXTURES / "whiteboard-cli-sequence-frames.json").read_text(encoding="utf-8"))["nodes"]
    return source, raw


def test_native_report_checks_structured_boundary_categories_and_message_resources():
    source, raw = _native_sample()
    expected = delivery.sequence_expectation(source)
    # frames 夹具的参与者是服务/数据库语义的通用身份；由调用方提供结构化角色与每条资源消息。
    roles = {alias: "service" for alias in ("U", "O")}
    roles["U"] = "actor"
    roles["D"] = "database"
    resources = []
    for message in expected["messages"]:
        if message.get("receiver_alias") == "D" and not message["caption"].startswith("返回"):
            resources.append({"resource_id": "orders", "description": "订单记录", "action": message["caption"]})
        else:
            resources.append(None)
    # 这里只验证新规则不依赖真实渲染；无资源记录时规则必须失败，有记录但原生文案不含资源也必须失败。
    report = delivery.native_sequence_report(source, raw, require_edge_padding=False,
                                             boundary_roles=roles, message_resources=resources)
    rules = {rule.rule_id: rule for rule in report.rules}
    assert "native.lifeline_boundary" in rules and rules["native.lifeline_boundary"].passed
    assert "native.message_resource" in rules and not rules["native.message_resource"].passed
    bad_roles = {**roles, "D": "executor"}
    assert not next(rule for rule in delivery.native_sequence_report(
        source, raw, require_edge_padding=False, boundary_roles=bad_roles, message_resources=resources).rules
        if rule.rule_id == "native.lifeline_boundary").passed
