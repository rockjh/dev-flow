"""统一 python-api 版本锁中 E2E 段的读写。

版本文件只有 ``qa/contracts/python-api-test-generator-version.json`` 一个。
E2E 的业务字段全部位于顶层 ``e2e`` 段内，不再写入独立的 ``skill`` 元数据。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...core.artifacts import require_version_file, version_file, write_version_file
from ...core.errors import DevflowError


DOMAIN = "python-api"
SECTION = "e2e"


def lock_path(project: Path) -> Path:
    """返回统一版本锁文件路径。"""

    return version_file(Path(project), DOMAIN)


def read_document(project: Path) -> dict[str, Any]:
    """原始读取完整统一版本锁；文件不存在返回空映射，损坏时抛出 ValueError。"""

    target = lock_path(project)
    if not target.is_file():
        return {}
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot parse {target}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{target} must contain a mapping")
    return value


def read_section(project: Path) -> dict[str, Any]:
    """宽容读取 e2e 段；缺失、损坏或形状不符时返回空映射。"""

    try:
        value = read_document(project).get(SECTION)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def has_section(project: Path) -> bool:
    """判断统一版本锁是否已有 e2e 段。"""

    return bool(read_section(project))


def require_document(project: Path) -> dict[str, Any]:
    """校验统一版本锁的 python-api 元数据并返回完整文档。"""

    return require_version_file(Path(project), DOMAIN, path=lock_path(project))


def require_section(project: Path) -> dict[str, Any]:
    """校验统一版本锁元数据并返回 e2e 段（缺失时为空映射）。"""

    value = require_document(project).get(SECTION)
    return value if isinstance(value, dict) else {}


def write_section(project: Path, value: dict[str, Any]) -> Path:
    """写回 e2e 段并保留 python-api 顶层字段与元数据。"""

    document = read_document(project)
    if not document:
        # 独立 E2E 项目只有 e2e 段；python-api 的 _load 要求这两个顶层键存在。
        document = {"schema_version": 2, "repositories": {}}
    document[SECTION] = value
    return write_version_file(Path(project), DOMAIN, document)


def write_document(project: Path, value: dict[str, Any]) -> Path:
    """按给定完整文档写入统一版本锁，自动补充 python-api 元数据。"""

    document = dict(value)
    document.setdefault("schema_version", 2)
    document.setdefault("repositories", {})
    return write_version_file(Path(project), DOMAIN, document)


__all__ = [
    "DOMAIN", "SECTION", "has_section", "lock_path", "read_document", "read_section",
    "require_document", "require_section", "write_document", "write_section",
]
