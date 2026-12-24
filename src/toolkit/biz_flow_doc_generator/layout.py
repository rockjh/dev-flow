"""绑定本次运行的时序图及其实际渲染和几何结果。"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.redaction import redact
from .evidence import digest

REPORT_VERSION = 2
GEOMETRY = ("collisions", "text_overlaps", "clipped_text", "small_text")
_GRAPH = re.compile(r"```mermaid\s*\n(.*?)```", re.S)
_ENTRY = re.compile(r"^<!-- biz-flow-entry: (.+) -->\s*$", re.M)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def diagrams_in(module, markdown, analyses):
    """使用入口与子流程身份定位阅读图，保留模块内的原顺序。"""
    diagrams = []
    entries = list(_ENTRY.finditer(markdown))
    for index, entry in enumerate(entries):
        section = markdown[entry.end():entries[index + 1].start() if index + 1 < len(entries) else len(markdown)]
        flow = analyses.get(entry[1], {}).get("business_flow") or {}
        children = (flow.get("presentation") or {}).get("subflows", [])
        identities = ["overview", *(child["id"] for child in children)] if flow else []
        graphs = _GRAPH.findall(section)
        if len(graphs) != len(identities):
            raise ValueError(f"MERMAID_DIAGRAM_COUNT_MISMATCH: {module} {entry[1]}")
        diagrams.extend({"id": f"{module}#{entry[1]}#{name}", "diagram": graph}
                        for name, graph in zip(identities, graphs, strict=True))
    if len(diagrams) != len(_GRAPH.findall(markdown)):
        raise ValueError(f"MERMAID_DIAGRAM_COUNT_MISMATCH: {module}")
    return diagrams


def renderer_fingerprint():
    from ..core.mermaid import renderer_fingerprint as current

    return current()


def _render(working, diagrams):
    from ..core.mermaid import inspect_layout

    return inspect_layout(working, diagrams)


def passed(evidence):
    return (isinstance(evidence, dict) and set(evidence) == {"environment", "diagrams"}
            and isinstance(evidence["environment"], str) and bool(evidence["environment"])
            and isinstance(evidence["diagrams"], list)
            and all(isinstance(row, dict) and set(row) == {"id", "sha256", "render_error", *GEOMETRY}
                    and isinstance(row["id"], str) and isinstance(row["sha256"], str)
                    and re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) is not None
                    and row["render_error"] == "" and all(row[key] == [] for key in GEOMETRY)
                    for row in evidence["diagrams"])
            and len({row["id"] for row in evidence["diagrams"]}) == len(evidence["diagrams"]))


def covers(evidence, diagrams):
    return (passed(evidence) and [(row["id"], row["sha256"]) for row in evidence["diagrams"]]
            == [(row["id"], _sha(row["diagram"])) for row in diagrams])


def verify_layout(diagrams, work: Path, cached=None, *, reuse_only=False):
    """核对当前环境和全部图的摘要，按缺失范围运行真实测量。"""
    if not diagrams:
        empty = {"environment": "no-diagrams", "diagrams": []}
        if reuse_only and cached != empty:
            raise ValueError("MERMAID_LAYOUT_VERIFICATION_REQUIRED: 请对当前候选连续执行两次 verify")
        return empty
    environment = renderer_fingerprint()
    expected = {row["id"]: _sha(row["diagram"]) for row in diagrams}
    rows = {}
    if passed(cached) and cached["environment"] == environment:
        rows = {row["id"]: row for row in cached["diagrams"] if row["sha256"] == expected.get(row["id"])}
    pending = [row for row in diagrams if row["id"] not in rows]
    if reuse_only:
        if not passed(cached) or pending or list(rows) != list(expected) or len(cached["diagrams"]) != len(expected):
            raise ValueError("MERMAID_LAYOUT_VERIFICATION_REQUIRED: 请对当前候选连续执行两次 verify")
    elif pending:
        work.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="layout-", dir=work) as temporary:
            report = _render(Path(temporary), pending)
        if report["fingerprint"] != environment or renderer_fingerprint() != environment:
            raise ValueError("MERMAID_LAYOUT_ENVIRONMENT_CHANGED: 渲染环境已变，请重新 verify")
        for row in report["results"]:
            invalid_geometry = any(not isinstance(row.get(key), list) for key in GEOMETRY)
            failure = row.get("render_error") or ("Mermaid 几何结果不完整" if invalid_geometry else "")
            rows[row["id"]] = {"id": row["id"], "sha256": expected[row["id"]],
                               "render_error": str(failure), **{key: row.get(key, []) for key in GEOMETRY}}
    return redact({"environment": environment, "diagrams": [rows[key] for key in expected]})


def verification_digest(manifest, layout=None):
    inputs = {"facts": manifest["entry_facts"], "results": manifest["results"], "documents": manifest["document_hashes"]}
    if "sources_hash" in manifest:
        inputs.update(sources_hash=manifest["sources_hash"], interaction_review=manifest["interaction_review"])
    if layout is not None:
        inputs.update(report_version=REPORT_VERSION, mermaid_layout=layout)
    return digest(inputs)
