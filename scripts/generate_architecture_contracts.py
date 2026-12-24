"""显式开发命令：重新生成架构图领域的静态 schema JSON。

运行时只导入生成的 core JSON，不在运行时发现领域模型。
"""
from __future__ import annotations

from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
import json
import re
import sys
import types
from typing import Union, get_args, get_origin, get_type_hints

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from toolkit.architecture_diagram_generator import models  # noqa: E402
from toolkit.architecture_diagram_generator import SCHEMA_VERSION  # noqa: E402


def scope(name: str) -> str:
    return "architecture-diagram-generator." + re.sub(r"(?<!^)(?=[A-Z])", "-", name).lower()


def field_schema(kind):
    origin, args = get_origin(kind), get_args(kind)
    if origin in (Union, types.UnionType):
        return {"anyOf": [field_schema(item) for item in args]}
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return {"type": "array", "items": field_schema(args[0])}
        return {"type": "array", "prefixItems": [field_schema(item) for item in args],
                "minItems": len(args), "maxItems": len(args)}
    if is_dataclass(kind):
        return {"$ref": scope(kind.__name__)}
    if isinstance(kind, type) and issubclass(kind, Enum):
        return {"type": "string", "enum": [item.value for item in kind]}
    return {"type": {str: "string", Path: "string", int: "integer", bool: "boolean",
                     float: "number", type(None): "null"}[kind]} if kind is not object else {}


def main() -> None:
    contracts = {}
    for name, kind in vars(models).items():
        if not isinstance(kind, type) or not is_dataclass(kind):
            continue
        if name.endswith("Request"):
            continue  # CLI 内部请求对象不作为宿主可见契约发布。
        hints = get_type_hints(kind)
        properties = {f.name: field_schema(hints[f.name]) for f in fields(kind)
                      if not (name == "SourceSnapshot" and f.name == "contents")}
        for field in ("run_id", "accepted_run_id"):
            if field in properties:
                properties[field]["pattern"] = r"^[0-9a-f]{32}$" if field == "run_id" else r"^(|[0-9a-f]{32})$"
        if name == "RunManifest":
            properties["schema_version"] = {"const": SCHEMA_VERSION}
            properties["intent"]["enum"] = ["implementation"]
            properties["execution_mode"]["enum"] = ["", "native", "serial"]
        if name == "TaskPackage":
            properties["protocol_version"] = {"const": SCHEMA_VERSION}
            properties["execution_mode"]["enum"] = ["native", "serial"]
        if name == "HostReceipt":
            properties["status"]["enum"] = ["success", "failed", "interrupted", "timeout", "spawn_failed"]
            properties["record_origin"]["enum"] = ["host-attested", "fixture"]
            properties["attempt"]["minimum"] = 1
            properties["child_count"]["minimum"] = 0
        if name == "HostTaskResult":
            properties["attempt"]["minimum"] = 1
        if name == "HostSubmission":
            properties["completed_child_agents"]["minimum"] = 0
            properties["permission_enforcement"]["enum"] = ["shared_workspace_instructions", "host_sandbox", "staging_patch", "worktree"]
        if name in {"HostReceipt", "HostActiveObservation"}:
            properties["time_source"]["enum"] = ["host", "coordinator_observed"] + (["unavailable"] if name == "HostReceipt" else [])
        if name == "RenderReport":
            properties["status"]["enum"] = ["passed", "not_run", "failed"]
            properties["geometry"]["enum"] = ["passed", "not_run", "failed"]
        if name == "ArchitectureNode":
            properties["layer"]["enum"] = [item.value for item in models.Layer]
            for field in ("name", "node_id"):
                properties[field]["minLength"] = 1
        if name == "ArchitectureEdge":
            properties["kind"]["enum"] = [item.value for item in models.EdgeKind]
            properties["label"]["minLength"] = 1
        contracts[scope(name)] = {"contract": scope(name), "schema_version": str(SCHEMA_VERSION),
            "document": {"type": "object", "properties": properties,
                         "required": list(properties), "additionalProperties": False}}
    path = ROOT / "src" / "toolkit" / "core" / "architecture-contracts.json"
    path.write_text(json.dumps(contracts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
