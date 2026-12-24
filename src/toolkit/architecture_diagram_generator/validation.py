"""纯证据、模型与文档门禁；不访问文件系统或网络。"""
from __future__ import annotations

import re

from .models import ArchitectureModel, CoverageGap, RuleResult, ValidationReport
from .rendering import mermaid_diagram, verify_mermaid_static

ANCHOR = re.compile(r"line:(\d+)(?:-(\d+))?")
MAX_NODES = 80
MAX_EDGES = 160


def resolve_evidence(model: ArchitectureModel, snapshot) -> ValidationReport:
    """每个引用锚点都必须在冻结的已提交快照中可解析。"""
    sources = {path: raw.decode("utf-8", "replace").splitlines() for path, raw in snapshot.contents}
    rules = []
    seen = set()
    for item in model.evidence:
        lines = sources.get(item.path)
        match = ANCHOR.fullmatch(item.anchor or "")
        start = int(match.group(1)) if match else 0
        end = int(match.group(2) or match.group(1)) if match else 0
        resolvable = (lines is not None and match is not None and bool(item.text.strip())
                      and 1 <= start <= end <= len(lines))
        rules.append(RuleResult("evidence.anchor", resolvable, f"{item.evidence_id} @ {item.path} {item.anchor}"))
        rules.append(RuleResult("evidence.unique", item.evidence_id not in seen, item.evidence_id))
        seen.add(item.evidence_id)
    return ValidationReport(tuple(rules))


def _evidence_ids(model: ArchitectureModel) -> set[str]:
    return {item.evidence_id for item in model.evidence}


def validate_model(model: ArchitectureModel) -> ValidationReport:
    rules, gaps = [], list(model.gaps)
    rules.append(RuleResult("model.scope", bool(model.scope_id.strip()) and bool(model.title.strip()), model.scope_id))
    node_ids = [node.node_id for node in model.nodes]
    edge_ids = [edge.edge_id for edge in model.edges]
    rules.append(RuleResult("model.unique_ids", len(set(node_ids)) == len(node_ids) and len(set(edge_ids)) == len(edge_ids), model.scope_id))
    rules.append(RuleResult("model.has_nodes", bool(model.nodes), model.scope_id))
    rules.append(RuleResult("model.size", len(model.nodes) <= MAX_NODES and len(model.edges) <= MAX_EDGES, model.scope_id))
    known = set(node_ids)
    evidence = _evidence_ids(model)
    for node in model.nodes:
        rules.append(RuleResult("node.name", bool(node.name.strip()), node.node_id))
        rules.append(RuleResult("node.evidence", bool(node.evidence_ids) and set(node.evidence_ids) <= evidence, node.node_id))
        rules.append(RuleResult("node.layer", node.layer.value in {"caller", "module", "downstream", "infra"}, node.node_id))
        if any(token in node.name.lower() for token in ("http://", "https://")):
            rules.append(RuleResult("node.no_url", False, node.node_id))
    for edge in model.edges:
        rules.append(RuleResult("edge.endpoints", edge.source_id in known and edge.target_id in known, edge.edge_id))
        rules.append(RuleResult("edge.no_self_loop", edge.source_id != edge.target_id, edge.edge_id))
        rules.append(RuleResult("edge.label", bool(edge.label.strip()), edge.edge_id))
        rules.append(RuleResult("edge.evidence", bool(edge.evidence_ids) and set(edge.evidence_ids) <= evidence, edge.edge_id))
    pairs = [(edge.source_id, edge.target_id, edge.label) for edge in model.edges]
    rules.append(RuleResult("edge.unique_relation", len(set(pairs)) == len(pairs), model.scope_id))
    for field, texts in (("node", [node.name for node in model.nodes] + [node.responsibility for node in model.nodes]),
                         ("edge", [edge.label for edge in model.edges])):
        for text in texts:
            if len(text) > 300:
                rules.append(RuleResult(f"{field}.text_limit", False, "label exceeds 300 characters"))
    static = verify_mermaid_static(model)
    rules.append(RuleResult("diagram.static", not static, "; ".join(static) or "static style and structure"))
    return ValidationReport(tuple(rules), tuple(gaps))


def validate_bundle(bundle, models) -> ValidationReport:
    rules = []
    by_scope = {model.scope_id: model for model in models}
    if len(bundle.scenes) != len(models):
        rules.append(RuleResult("bundle.scenes", False, "scene count differs from selected scope count"))
    for scene, model in zip(bundle.scenes, models):
        mermaid, positions = mermaid_diagram(model)
        rules.append(RuleResult("bundle.mermaid", scene.mermaid == mermaid, scene.scope_id))
        rules.append(RuleResult("bundle.markdown", bool(scene.markdown.strip()) and scene.mermaid in scene.markdown, scene.scope_id))
        targets = {node.node_id for node in model.nodes} | {edge.edge_id for edge in model.edges}
        rules.append(RuleResult("bundle.positions", {p.target_id for p in scene.positions} == targets and len(scene.positions) == len(targets), scene.scope_id))
        rules.append(RuleResult("bundle.scope", scene.scope_id == model.scope_id and model.scope_id in by_scope, scene.scope_id))
    return ValidationReport(tuple(rules))


def gap(code: str, path: str, anchor: str, scope_id: str, critical: bool, basis: str) -> CoverageGap:
    return CoverageGap(code, path, anchor, scope_id, critical, basis)
