"""独立 E2E 资产在测试项目内的统一路径定义。

所有 E2E 函数参数与 ``--project`` 均指测试项目根目录；本模块只负责把
相对资产根固定到 ``qa/e2e``，不改变调用方传入的项目根语义。
"""

from __future__ import annotations

from pathlib import Path


# 相对项目根的 POSIX 前缀，供 git diff、write_scope 等字符串判断使用。
E2E_PREFIX = "qa/e2e/"
ANALYSIS_PREFIX = "qa/e2e/analysis/"
CONFIGURATION_PREFIX = "qa/e2e/configuration/"
SCENARIOS_PREFIX = "qa/e2e/scenarios/"
CHECKS_PREFIX = "qa/e2e/checks/"
ARTIFACTS_PREFIX = "qa/e2e/artifacts/"
SHARED_PREFIX = "qa/e2e/shared/"
DOCS_PREFIX = "qa/e2e/docs/e2e/"
STATE_PREFIX = "qa/e2e/.e2e-state/"
DOCUMENT_STATE_PREFIX = "qa/e2e/.devflow/"
VERSION_LOCK = "qa/contracts/python-api-test-generator-version.json"
VERSION_LOCK_PREFIX = "qa/contracts/"
GATE_MANIFEST = "qa/e2e/.e2e-gates.json"
DOCUMENT_STATE = "qa/e2e/.devflow/e2e-document-state.json"


def e2e_root(project: Path) -> Path:
    """返回项目内 E2E 资产根目录。"""

    return project / "qa" / "e2e"


def analysis_root(project: Path) -> Path:
    """返回发现与分析资产目录。"""

    return e2e_root(project) / "analysis"


def configuration_root(project: Path) -> Path:
    """返回运行配置目录。"""

    return e2e_root(project) / "configuration"


def scenarios_root(project: Path) -> Path:
    """返回场景资产目录。"""

    return e2e_root(project) / "scenarios"


def checks_root(project: Path) -> Path:
    """返回静态检查与环境测试目录。"""

    return e2e_root(project) / "checks"


def artifacts_root(project: Path) -> Path:
    """返回运行报告与证据目录。"""

    return e2e_root(project) / "artifacts"


def shared_root(project: Path) -> Path:
    """返回共享适配器目录。"""

    return e2e_root(project) / "shared"


def docs_root(project: Path) -> Path:
    """返回场景 Markdown 文档目录。"""

    return e2e_root(project) / "docs" / "e2e"


def state_dir(project: Path) -> Path:
    """返回有序门禁摘要与会话文件目录。"""

    return e2e_root(project) / ".e2e-state"


def document_state_path(project: Path) -> Path:
    """返回文档门禁状态文件路径。"""

    return project / "qa" / "e2e" / ".devflow" / "e2e-document-state.json"


def gate_manifest_path(project: Path) -> Path:
    """返回旧本地门禁清单路径。"""

    return e2e_root(project) / ".e2e-gates.json"


def scenario_scope(name: str) -> str:
    """返回场景独占写范围（相对项目根）。"""

    return f"{SCENARIOS_PREFIX}{name}"


__all__ = [
    "ANALYSIS_PREFIX", "ARTIFACTS_PREFIX", "CHECKS_PREFIX", "CONFIGURATION_PREFIX", "DOCS_PREFIX",
    "DOCUMENT_STATE", "DOCUMENT_STATE_PREFIX", "E2E_PREFIX", "GATE_MANIFEST", "SCENARIOS_PREFIX",
    "SHARED_PREFIX", "STATE_PREFIX", "VERSION_LOCK", "VERSION_LOCK_PREFIX",
    "analysis_root", "artifacts_root", "checks_root", "configuration_root", "document_state_path", "docs_root",
    "e2e_root", "gate_manifest_path", "scenario_scope", "scenarios_root", "shared_root", "state_dir",
]
