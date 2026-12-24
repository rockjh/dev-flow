"""Installation diagnostics for the shared runtime."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from typing import Any


def diagnose() -> tuple[dict[str, Any], bool]:
    checks = {
        "python": {"ok": sys.version_info >= (3, 11), "value": sys.version.split()[0], "required": ">=3.11"},
        "PyYAML": {"ok": importlib.util.find_spec("yaml") is not None},
        "pytest": {"ok": importlib.util.find_spec("pytest") is not None},
        "git": {"ok": shutil.which("git") is not None},
    }
    required = ("python", "PyYAML", "pytest", "git")
    from ..core.syntax import parser_for
    try:
        root = parser_for("java").parse(b"class A { int f(){ return 1; } }").root_node
        checks["tree-sitter"] = {"ok": not root.has_error, "required_for": "biz-flow source evidence"}
    except Exception as exc:
        checks["tree-sitter"] = {"ok": False, "required_for": "biz-flow source evidence", "diagnostic": str(exc)}
    from .mermaid import mermaid_dependencies

    checks["mermaid"] = {**mermaid_dependencies(), "required_for": "时序图与架构图渲染和几何验证"}
    checks["feishu"] = {"ok": shutil.which("lark-cli") is not None, "required_for": "sequence-diagram-generator.publish (host authentication and double export also required)"}
    from ..python_api_test_generator.component_controls import driver_status
    for driver, state in driver_status().items():
        checks[driver] = {"ok": state, "required_for": f"python-api.component-controls.{driver} (optional dependency)"}
    return {"checks": checks}, all(checks[name]["ok"] for name in required)
