"""架构图测试夹具：合成源码与模型仅用于领域门禁回归，不是真实宿主执行证据。"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from toolkit.architecture_diagram_generator.models import (ArchitectureEdge, ArchitectureModel, ArchitectureNode,
    EdgeKind, Evidence, HostReceipt, HostSubmission, HostTaskResult, Layer)
from toolkit.architecture_diagram_generator.repository import digest, now, to_dict


def evidence(scope_id: str, count: int = 4) -> tuple[Evidence, ...]:
    return tuple(Evidence(f"E{index}", "src/service.py", f"line:{index + 1}-{index + 1}", f"evidence line {index + 1}")
                 for index in range(1, count + 1))


def model(scope_id: str = "scope") -> ArchitectureModel:
    items = evidence(scope_id)
    nodes = (
        ArchitectureNode("caller", "调用方", Layer.CALLER, "发起请求", "🧩", ("E1",)),
        ArchitectureNode("core", "核心模块", Layer.MODULE, "处理业务规则", "⚙️", ("E2",)),
        ArchitectureNode("store", "数据存储", Layer.INFRA, "持久化数据", "🗄️", ("E3",)),
        ArchitectureNode("peer", "外部系统", Layer.DOWNSTREAM, "同步结果", "🔗", ("E4",)),
    )
    edges = (
        ArchitectureEdge("request", "caller", "core", EdgeKind.CALL, "请求", ("E1",)),
        ArchitectureEdge("read_write", "core", "store", EdgeKind.BIDIRECTIONAL, "读写", ("E3",)),
        ArchitectureEdge("notify", "core", "peer", EdgeKind.CALL, "结果同步", ("E4",)),
    )
    return ArchitectureModel(scope_id, "测试系统架构", nodes, edges, items)


def write_sources(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "service.py").write_text("\n".join(f"VALUE_{index} = {index}" for index in range(1, 8)) + "\n", encoding="utf-8")


def submission(package, models) -> HostSubmission:
    results = []
    for task in package.tasks:
        selected = tuple(item for item in models if item.scope_id in task.scope_ids)
        results.append(HostTaskResult(task.task_id, selected[0] if selected else None, (), ("synthetic test receipt",)))
    results = tuple(results)
    receipts = tuple(HostReceipt(
        task_id=result.task_id, package_hash=digest(package), result_hash=digest(result), status="success",
        child_agent_id="", tool_references=(), started_at=now(), ended_at=now(), execution_approval=package.execution_approval,
        scope_ids=next(task.scope_ids for task in package.tasks if task.task_id == result.task_id),
        degraded=True, parallel=False, child_count=0, time_source="coordinator_observed", record_origin="fixture",
    ) for result in results)
    return HostSubmission(package.run_id, digest(package), receipts, results)
