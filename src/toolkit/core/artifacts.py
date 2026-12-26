"""Small helpers for redacted devflow artifacts and version locks."""

from __future__ import annotations

import json
import os
import tempfile
import time
import hashlib
from pathlib import Path
from typing import Any

from .errors import DevflowError, ExitCode
from .redaction import redact


SKILL_VERSION = "1.0.0"
DOMAIN_SKILL_VERSIONS = {"biz-flow": "6.11.0"}
DOMAIN_SKILL_VERSIONS["sequence-diagram-generator"] = "6.2.0"
DOMAIN_SKILL_VERSIONS["architecture-diagram-generator"] = "2.0.0"
DOMAIN_SKILL_VERSIONS["python-api"] = "2.2.0"
VERSION_FILES = {
    "biz-flow": "docs/biz-flow/biz-flow-doc-generator-version.json",
    "sequence-diagram-generator": "docs/sequence-diagram/sequence-diagram-generator-version.json",
    "architecture-diagram-generator": "docs/architecture-diagram/architecture-diagram-generator-version.json",
    "python-api": "qa/contracts/python-api-test-generator-version.json",
}
SKILL_NAMES = {
    "biz-flow": "biz-flow-doc-generator",
    "python-api": "python-api-test-generator",
    "sequence-diagram-generator": "sequence-diagram-generator",
    "architecture-diagram-generator": "architecture-diagram-generator",
}
ARTIFACT_ROOTS = {"biz-flow": "docs/biz-flow"}
ARTIFACT_ROOTS["sequence-diagram-generator"] = "docs/sequence-diagram"
ARTIFACT_ROOTS["architecture-diagram-generator"] = "docs/architecture-diagram"
ARTIFACT_ROOTS["python-api"] = "qa/contracts"


class ProjectDomainLock:
    """Nonblocking OS lock. A surviving lock file is not a surviving lock."""

    def __init__(self, project_root: Path, domain: str):
        identity = os.path.normcase(str(project_root.resolve())) + "\0" + domain
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        self.path = state_root() / "locks" / f"{key}.lock"
        self._stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if stream.seek(0, os.SEEK_END) == 0:
                    stream.write(b"\0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            raise DevflowError("GATE_FAILED", "concurrent project/domain operation", ExitCode.GATE_FAILED,
                               "Retry after the other operation releases its OS lock.") from exc
        self._stream = stream
        return self

    def __exit__(self, *_):
        stream = self._stream
        if stream is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()
                self._stream = None


def version_file(project_root: Path, domain: str) -> Path:
    relative = VERSION_FILES[domain]
    return project_root / relative


def version_metadata(domain: str) -> dict[str, str]:
    return {"skill": SKILL_NAMES[domain], "skill_version": DOMAIN_SKILL_VERSIONS[domain], "artifact_root": ARTIFACT_ROOTS[domain]}


def state_root() -> Path:
    return Path.home() / ".local" / "state" / "devflow" / "artifacts"


def io_path(path: Path) -> Path:
    """Windows 的工件和快照文件可超过普通路径长度。"""
    if os.name != "nt":
        return path
    value = os.path.abspath(path)
    if value.startswith("\\\\?\\"):
        return Path(value)
    return Path("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value)


def write_json(path: Path, value: Any) -> Path:
    target = io_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(redact(value), ensure_ascii=False, indent=2) + "\n"
    fd, temporary_name = tempfile.mkstemp(prefix=".devflow-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows 的并发扫描可能短时占用目标。重试同一个原子替换。
        for delay in (0.02, 0.05, 0.1, 0.2, None):
            try:
                os.replace(temporary_name, target)
                break
            except OSError as exc:
                if delay is None or os.name != "nt" or getattr(exc, "winerror", None) not in {5, 32, 33}:
                    raise
                time.sleep(delay)
    except Exception:
        try:
            Path(temporary_name).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def _validate_version_metadata(value: Any, domain: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict) or any(value.get(key) != expected for key, expected in version_metadata(domain).items()):
        raise DevflowError(
            "GATE_FAILED",
            f"skill version file has mismatched skill, skill_version, or artifact_root: {path}",
            ExitCode.GATE_FAILED,
            "Reinitialize the project with the installed skill version.",
        )
    return value


def write_version_file(project_root: Path, domain: str, business: dict[str, Any], *, path: Path | None = None) -> Path:
    target = path or version_file(project_root, domain)
    return write_json(target, {**business, **version_metadata(domain)})


def require_version_file(project_root: Path, domain: str, *, path: Path | None = None) -> dict[str, Any]:
    path = path or version_file(project_root, domain)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DevflowError("GATE_FAILED", f"cannot read skill version file {path}: {exc}", ExitCode.GATE_FAILED) from exc
    return _validate_version_metadata(value, domain, path)
