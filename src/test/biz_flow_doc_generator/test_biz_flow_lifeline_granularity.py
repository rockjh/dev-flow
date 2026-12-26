"""业务流生命线边界与消息资源的结构化门禁回归；全部为中性合成名称。"""
from toolkit.biz_flow_doc_generator.validation import _business_lifeline_errors, _business_lifeline_completeness


def _lifeline(alias, kind, name=None, *, evidence=("e",), label="边界"):
    return {"alias": alias, "name": name or f"identity-{alias}", "kind": kind,
            "label": label, "evidence_refs": list(evidence)}


def _flow(lifelines, interactions=()):
    lines = ["sequenceDiagram", "autonumber",
             *[f"participant {item['alias']} as {item['label']}" for item in lifelines]]
    for item in interactions:
        lines += ["%% evidence:e", f"A->>{item['boundary']}: orders（订单记录）读取"]
    return {"diagram": "\n".join(lines), "lifelines": list(lifelines), "interactions": list(interactions)}


def _errors_without_database_usage(flow, facts=None):
    # 这个最小夹具只验证结构化资源字段；数据库图使用性由真实业务流完整校验另行负责。
    return [error for error in _errors(flow, facts) if not error.startswith("BUSINESS_DATABASE_LIFELINE_UNUSED")]


def _errors(flow, facts=None):
    errors = []
    _business_lifeline_errors(flow, errors)
    if facts is not None:
        _business_lifeline_completeness(flow, facts, errors)
    return errors


def _facts(*, services=True, participants=()):
    return {"participants": list(participants), "persistence_actions": [], "sources": [],
            "coverage": {"complete": True}, "outcomes": []}


def test_allowed_domain_boundaries_pass_and_executor_or_storage_are_never_lifelines():
    flow = _flow([_lifeline("A", "caller"), _lifeline("S", "service"),
                  _lifeline("D", "database"), _lifeline("M", "middleware"),
                  _lifeline("X", "external")])
    assert _errors(flow) == []
    for kind in ("executor", "storage", "component"):
        errors = _errors(_flow([_lifeline("X", kind)]))
        assert any("BUSINESS_LIFELINE_BOUNDARY_INVALID" in error for error in errors), (kind, errors)
        assert any("FORBIDDEN" in error for error in errors), (kind, errors)
    # 领域只可更窄，不能放宽共享契约的边界类别；未知 kind 被明确拒绝。
    assert any("BUSINESS_LIFELINE_BOUNDARY_INVALID" in error
               for error in _errors(_flow([_lifeline("X", "topic")])))


def test_boundary_identity_and_evidence_are_required_by_shared_structure_gate():
    missing_name = _flow([{**_lifeline("A", "caller"), "name": ""}])
    assert any("BUSINESS_LIFELINE_BOUNDARY_IDENTITY_REQUIRED" in error for error in _errors(missing_name))
    missing_refs = _flow([{**_lifeline("A", "caller"), "evidence_refs": []}])
    assert any("BUSINESS_LIFELINE_BOUNDARY_EVIDENCE_REQUIRED" in error for error in _errors(missing_refs))


def test_resource_boundary_interaction_requires_resource_name_description_action_and_evidence():
    flow = _flow([_lifeline("A", "caller"), _lifeline("S", "service"), _lifeline("D", "database", label="订单数据库")])
    interaction = {"interaction_id": "I1", "boundary": "D", "resource_name": "orders",
                   "resource_label": "订单记录", "operation": "read", "evidence_refs": ["e"]}
    flow["interactions"] = [interaction]
    facts = _facts(services=True)
    assert _errors_without_database_usage(flow, facts) == []
    for field, token in (("resource_name", "RESOURCE_ID"), ("resource_label", "DESCRIPTION"),
                         ("operation", "ACTION"), ("evidence_refs", "EVIDENCE_IDS")):
        broken = _flow(flow["lifelines"], [{**interaction, field: "" if field != "evidence_refs" else []}])
        errors = _errors_without_database_usage(broken, facts)
        assert any(token in error for error in errors), (field, errors)
    # 非资源边界（服务本地处理）不强制消息资源记录；共享规则只检查资源型边界。
    service_flow = _flow([_lifeline("A", "caller"), _lifeline("S", "service")],
                         [{**interaction, "boundary": "S"}])
    assert _errors(service_flow, facts) == []
