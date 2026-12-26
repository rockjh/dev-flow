"""Analysis facts for domain tests.

`fixtures/recorded-facts.json` holds real output of the language adapter that was
removed when the local analysis layer was dropped; the production flow now receives
the same shapes from a host sub-agent. Tests replay those recorded facts.
"""
import json
from dataclasses import replace
from pathlib import Path

from toolkit.sequence_diagram_generator.models import FlowModel, ScopeAnalysis
from toolkit.sequence_diagram_generator.repository import from_dict

RECORDED = json.loads((Path(__file__).parent / "fixtures" / "recorded-facts.json").read_text(encoding="utf-8"))


def entry(key="branch"):
    return RECORDED[key]["entry"]


def source(key="branch"):
    return RECORDED[key]["source"]


def write_sources(root, keys=("branch",)):
    for key in keys:
        (root / RECORDED[key]["path"]).write_text(RECORDED[key]["source"], encoding="utf-8")


def scope(key="branch", name=None):
    # 旧录制事实没有边界/资源字段；回归夹具仅在内存中补同源证据声明，不修改录制文件。
    raw = json.loads(json.dumps(RECORDED[key]["scope"], ensure_ascii=False))
    evidence = {item["evidence_id"] for item in raw["evidence"] if item["origin"] == "code"}
    symbols = {item["symbol_id"]: item["qualified_name"] for item in raw["symbols"]}
    names = {raw["scope"]["symbol"]["qualified_name"]}
    names.update(alias for step in raw["steps"] for alias in (step["sender"], step["receiver"]))
    boundaries = []
    for alias in sorted(names):
        refs = {ref for step in raw["steps"] if alias in (step["sender"], step["receiver"]) for ref in step["evidence_ids"]}
        refs |= {item["evidence_id"] for item in raw["evidence"] if symbols.get(item.get("symbol_id")) == alias}
        role = next((step["sender_role"] if step["sender"] == alias else step["receiver_role"]
                     for step in raw["steps"] if alias in (step["sender"], step["receiver"])), "service")
        boundaries.append({"alias": alias, "role": role, "identity": alias,
                           "evidence_ids": sorted(ref for ref in refs if ref in evidence)})
    for step in raw["steps"]:
        step.setdefault("sender_resource", None)
        step.setdefault("receiver_resource", None)
        if step["receiver_role"] in {"external", "database", "middleware", "storage"} and step["kind"] not in {
                "call_return", "return", "raise", "throw", "panic", "break", "continue"}:
            step["receiver_resource"] = {"resource_id": "resource", "description": "resource description",
                                         "action": "action", "evidence_ids": step["evidence_ids"]}
    raw["boundaries"] = boundaries
    value = from_dict(ScopeAnalysis, raw)
    # 测试用入口 ID 与生命线身份分开：边界别名保持符号限定名。
    return replace(value, scope=replace(value.scope, entry_id=name or RECORDED[key]["entry"]))


def linear_scope(name=None):
    return scope("linear", name)


def branch_scope(name=None):
    return scope("branch", name)


def loop_scope(name=None):
    return scope("loop", name)


def nested_scope(name=None):
    return scope("inline", name)


def resume_scope(name=None):
    return scope("resume", name)


def model(*scopes, fingerprint="fixture-source-fingerprint"):
    return FlowModel(tuple(scopes) or (branch_scope(),), fingerprint)
