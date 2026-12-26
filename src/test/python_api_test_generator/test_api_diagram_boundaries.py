"""接口时序图的生命线边界与消息资源命名回归；只使用中性合成名称。"""
import re

import pytest

from toolkit.core.lifeline import lifeline_boundary_problems, message_resource_problems
from toolkit.core.sequence import validate_sequence
from toolkit.python_api_test_generator import api_render


ENDPOINT = {
    "id": "item-query", "method": "GET", "path": "/items/{id}",
    "python": {"diagram_file": "api/orders/items-查询条目.md"},
}


def _case(*, prepare=None, observe=None):
    return {"id": "CASE", "data_controls": {
        "prepare": prepare or [],
        "assert": observe or [],
    }}


def _sql_source(table="orders", description="订单记录", label="订单数据库", boundary=None):
    source = {"driver": "sqlite", "path": "test-data/example/orders.db",
              "label": label, "resources": {table: {"table": table, "description": description}}}
    if boundary:
        source["boundary"] = boundary
    return source


def _diagram(cases, sources):
    return api_render.render_endpoint_diagram("order_service", ENDPOINT, cases, data_sources=sources)


def _mermaid(diagram):
    match = re.search(r"```mermaid\n(.*?)```", diagram, re.S)
    assert match, diagram
    return match.group(1)


def _visible(diagram):
    return _mermaid(diagram).replace("<br/>", "\n")


def test_two_resources_on_one_database_boundary_share_one_lifeline_and_name_resources_on_messages():
    cases = [_case(prepare=[
        {"id": "p1", "source": "order-db", "resource": "orders", "values": {"id": 1}},
        {"id": "p2", "source": "order-db", "resource": "invoices", "values": {"id": 2}},
    ], observe=[{"id": "a1", "source": "order-db", "resource": "orders", "selector": 1, "equals": {"id": 1}}])]
    sources = {"order-db": _sql_source("orders", "订单记录", "订单数据库", "db:order-test")}
    sources["order-db"]["resources"]["invoices"] = {"table": "invoices", "description": "发票记录"}
    diagram = _diagram(cases, sources)
    participants = [line for line in diagram.splitlines() if line.strip().startswith(("participant ", "actor "))]
    assert len([line for line in participants if "订单数据库" in line]) == 1
    assert not any("orders" in line or "invoices" in line for line in participants)
    messages = [line for line in diagram.splitlines() if "->>" in line]
    assert any("orders（订单记录）" in line and "准备本次测试数据" in line for line in messages)
    assert any("invoices（发票记录）" in line and "准备本次测试数据" in line for line in messages)
    assert any("orders（订单记录）" in line and "查询待校验数据" in line for line in messages)
    assert any("invoices（发票记录）" in line and "退出时清理本次数据" in line for line in messages)
    assert validate_sequence(_mermaid(diagram)) == []
    assert lifeline_boundary_problems([{"alias": "B1", "role": "database", "identity": "db:order-test",
                                        "evidence_ids": ("source-config",)}]) == []


def test_two_independent_data_sources_are_two_lifelines_and_roles_follow_driver():
    cases = [_case(observe=[{"id": "a1", "source": "order-db", "resource": "orders", "selector": 1, "equals": {"id": 1}},
                            {"id": "a2", "source": "cache", "resource": "session-key", "selector": 1, "equals": {"v": 1}}])]
    cache = {"driver": "redis", "host": "cache.example.invalid", "label": "会话缓存",
             "resources": {"session-key": {"key_template": "session:{key}", "data_type": "string",
                                           "read_fields": ["value"], "description": "会话状态"}}}
    diagram = _diagram(cases, {"order-db": _sql_source(), "cache": cache})
    # 两个独立 source 各一条生命线；别名按排序后的资源集合分配。
    assert "participant B1 as 会话缓存" in diagram
    assert "participant B2 as 订单数据库" in diagram
    assert "B1-->>-T" in diagram and "B2-->>-T" in diagram
    assert "session:{key}（会话状态）" in _visible(diagram)
    assert "session-key" not in "\n".join(line for line in diagram.splitlines() if line.startswith("participant"))
    assert "B2" in diagram and "B1" in diagram
    assert validate_sequence(_mermaid(diagram)) == []


def test_missing_boundary_configuration_description_or_key_template_blocks():
    case = _case(prepare=[{"id": "p1", "source": "order-db", "resource": "orders", "values": {"id": 1}}])
    with pytest.raises(ValueError, match="data_sources"):
        api_render.render_endpoint_diagram("order_service", ENDPOINT, [case])
    source = _sql_source()
    source["resources"]["orders"].pop("description")
    with pytest.raises(ValueError, match="描述"):
        _diagram([case], {"order-db": source})
    # Redis 资源缺少具体 key_template 时不能用资源名冒充。
    redis = {"driver": "redis", "host": "cache.example.invalid", "resources": {
        "session": {"data_type": "string", "read_fields": ["value"], "description": "会话状态"}}}
    observe = _case(observe=[{"id": "a1", "source": "cache", "resource": "session", "selector": 1, "equals": {"v": 1}}])
    with pytest.raises(ValueError, match="资源标识"):
        _diagram([observe], {"cache": redis})
    # 边界身份含凭据时拒绝，不能把连接串写入图。
    bad = _sql_source(boundary="mysql://user:secret@example.invalid/db")
    with pytest.raises(ValueError, match="凭据"):
        _diagram([case], {"order-db": bad})


def test_no_data_controls_keeps_actor_service_diagram_and_requires_no_environment_sources():
    diagram = _diagram([{"id": "CASE"}], None)
    assert "actor T as Python 测试脚本" in diagram
    assert "participant S as order_service" in diagram
    assert "participant B" not in diagram
    assert validate_sequence(_mermaid(diagram)) == []
