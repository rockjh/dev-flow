"""Git metadata and read-only source snapshots for biz-flow analysis."""

from __future__ import annotations

import os
import subprocess
import shutil
import re
import sys
import tempfile
import zipfile
import atexit
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Iterator

from .models import GitInfo
from .paths import io_path
from ..core.qa_workspace import cached_git_read, git_executable


def _run(root: Path, *args: str) -> str:
    return _run_raw(root, *args).strip()


def _git_env():
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    return {**env, "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1",
            "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false"}


def _run_raw(root: Path, *args: str) -> str:
    return cached_git_read(root, args, lambda: _run_raw_uncached(root, *args))


def _run_raw_uncached(root: Path, *args: str) -> str:
    """保留原始输出的 Git 调用；读取文件内容时不能裁剪首尾空白。"""
    if sys.platform == "win32":
        # Windows 下 Git 的管道捕获可能成功退出却丢失输出；文件句柄同时保护提交号和工作区状态。
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
            result = subprocess.run([git_executable(), *args], cwd=root, env=_git_env(), stdout=output, stderr=error)
            output.seek(0)
            error.seek(0)
            result.stdout = output.read().decode("utf-8", errors="replace")
            result.stderr = error.read().decode("utf-8", errors="replace")
        result.check_returncode()
        return result.stdout
    result = subprocess.run(
        [git_executable(), *args], cwd=root, env=_git_env(), check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    return result.stdout


def committed_text(root: Path, target: str, relative: str) -> str:
    """读取固定提交中的文件内容；工作区未提交改动不影响证明。"""
    return _run_raw(root, "show", f"{target}:{relative}")


def _status_paths(root: Path) -> list[str]:
    """通过必有的分支表头验证输出完整性，禁止把空输出解释为干净工作区。"""
    lines = _run(root, "status", "--porcelain", "--branch").splitlines()
    if not lines or not lines[0].startswith("## "):
        raise RuntimeError("Git 工作区状态读取失败：缺少分支表头")
    return [line for line in lines[1:] if line.strip()]


def git_directory(root: Path) -> Path:
    """Resolve the common repository layout without spawning Git."""
    marker = root / ".git"
    if marker.is_dir():
        return marker.resolve()
    if marker.is_file():
        text = marker.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            return (root / text.split(":", 1)[1].strip()).resolve()
    return Path(_run(root, "rev-parse", "--absolute-git-dir"))


def head_commit(root: Path) -> str | None:
    """Read HEAD from the repository files when a lightweight cache needs it."""
    directory = git_directory(root)
    try:
        value = (directory / "HEAD").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if value.startswith("ref: "):
        reference = value[6:]
        ref_file = directory / reference
        try:
            commit = ref_file.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            commit = ""
        if not commit:
            try:
                for line in (directory / "packed-refs").read_text(encoding="ascii").splitlines():
                    if line and not line.startswith("#") and " " in line and line.split(" ", 1)[1] == reference:
                        commit = line.split(" ", 1)[0]
                        break
            except (OSError, UnicodeError):
                pass
        return commit if re.fullmatch(r"[0-9a-f]{40,64}", commit) else None
    return value if re.fullmatch(r"[0-9a-f]{40,64}", value) else None


def git_info(root: Path, target: str | None = None) -> GitInfo:
    # porcelain v2 同时给出 HEAD、分支和工作区状态；一次 Git 进程即可
    # 完成原先三次查询，Windows 下可显著降低测试及 CLI 启动开销。
    try:
        status = _run(root, "status", "--porcelain=v2", "--branch").splitlines()
    except subprocess.CalledProcessError:
        status = _run(root, "status", "--porcelain", "--branch").splitlines()
    head = next((line[len("# branch.oid "):] for line in status
                 if line.startswith("# branch.oid ")), "")
    branch = next((line[len("# branch.head "):] for line in status
                   if line.startswith("# branch.head ")), "(detached)")
    if not re.fullmatch(r"[0-9a-f]{40,64}", head):
        # 兼容旧 Git/宿主测试替身只返回 v1 状态；真实仓库优先走上面的
        # 单进程路径，替身则保留原有重试与错误语义。
        def commit(reference: str) -> str:
            for _ in range(2):
                value = _run(root, "rev-parse", "--verify", reference)
                if re.fullmatch(r"[0-9a-f]{40,64}", value):
                    return value
            raise RuntimeError(f"Git 提交号读取失败：{reference}")

        head = commit("HEAD")
        branch = _run(root, "branch", "--show-current") or "(detached)"
        dirty = bool(_status_paths(root))
    else:
        dirty = any(line and not line.startswith("# ") for line in status)

    if target:
        target_hash = _run(root, "rev-parse", "--verify", target)
        if not re.fullmatch(r"[0-9a-f]{40,64}", target_hash):
            raise RuntimeError(f"Git 提交号读取失败：{target}")
    else:
        target_hash = head
    return GitInfo(
        branch=branch,
        head=head,
        target=target_hash,
        dirty=dirty,
        includes_uncommitted=dirty and target_hash == head,
        comparison="current" if target_hash == head else "snapshot",
    )


_ARCHIVE_CACHE: OrderedDict[tuple[str, str], Path] = OrderedDict()
_ARCHIVE_CACHE_LIMIT = 32


def _clear_archive_cache() -> None:
    while _ARCHIVE_CACHE:
        _, directory = _ARCHIVE_CACHE.popitem(last=False)
        shutil.rmtree(directory, ignore_errors=True)


atexit.register(_clear_archive_cache)


def _archive_view(root: Path, info: GitInfo) -> Path:
    key = (str(root.resolve()), info.target)
    cached = _ARCHIVE_CACHE.get(key)
    if cached is not None and cached.is_dir():
        _ARCHIVE_CACHE.move_to_end(key)
        return cached

    temporary = Path(tempfile.mkdtemp(prefix="devflow-biz-flow-"))
    view = io_path(temporary)
    archive = temporary / "source.zip"
    try:
        subprocess.run([git_executable(), "archive", "--format=zip", "-o", str(archive), info.target], cwd=root, env=_git_env(), check=True)
        with zipfile.ZipFile(archive) as zipped:
            zipped.extractall(view)
        archive.unlink(missing_ok=True)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

    _ARCHIVE_CACHE[key] = temporary
    _ARCHIVE_CACHE.move_to_end(key)
    while len(_ARCHIVE_CACHE) > _ARCHIVE_CACHE_LIMIT:
        _, expired = _ARCHIVE_CACHE.popitem(last=False)
        shutil.rmtree(expired, ignore_errors=True)
    return temporary


@contextmanager
def source_view(root: Path, target: str | None = None, *, info: GitInfo | None = None,
                force_archive: bool = True) -> Iterator[tuple[Path, GitInfo]]:
    """Yield a committed read-only view whenever a Git baseline is available.

    A dirty worktree must never feed generation: changed files are read from the
    committed target and untracked files are absent from the archive.
    """

    info = replace(info or git_info(root, target), includes_uncommitted=False)
    # 干净工作区且目标就是 HEAD 时，工作树与提交内容相同；避免为每次
    # 只读分析再次启动 git archive。脏工作区仍走归档快照以隔离未提交文件。
    if not force_archive and not info.dirty and info.target == info.head:
        yield io_path(root), info
        return
    yield io_path(_archive_view(root, info)), info


def changed_paths(root: Path, old: str, new: str) -> tuple[list[str], str | None]:
    try:
        old_hash = _run(root, "rev-parse", old)
        new_hash = _run(root, "rev-parse", new)
        output = _run(root, "diff", "--name-status", old_hash, new_hash)
    except (OSError, subprocess.CalledProcessError) as exc:
        return [], str(exc)
    return [line for line in output.splitlines() if line.strip()], None


def working_tree_paths(root: Path) -> list[str]:
    """Return porcelain paths so uncommitted business edits affect incremental review."""

    return _status_paths(root)


def changed_file_paths(root: Path, old: str, new: str) -> tuple[list[str] | None, str | None]:
    """返回两个提交之间新增、修改、删除或重命名文件的仓库相对路径（使用 / 分隔）。

    整个比较只调用一次，供影响报告按入口拆分；失败时返回 ``None`` 与错误信息，
    调用方必须按"无法判定"保守处理，不能把空列表当作没有变化。
    """

    try:
        old_hash = _run(root, "rev-parse", old)
        new_hash = _run(root, "rev-parse", new)
        # 关闭路径转义，保证非 ASCII 路径与扫描结果的相对路径一致。
        output = _run(root, "-c", "core.quotePath=false", "diff", "--name-only", "--no-renames", old_hash, new_hash)
    except (OSError, subprocess.CalledProcessError) as exc:
        return None, str(exc)
    return sorted({line.strip().replace("\\", "/") for line in output.splitlines() if line.strip()}), None


# git diff --name-status 的状态字母与变更核对使用的英文变更类型一一对应。
CHANGE_STATUSES = {"A": "added", "M": "modified", "D": "deleted"}


def changed_file_changes(root: Path, old: str, new: str) -> tuple[list[tuple[str, str]] | None, str | None]:
    """返回两个提交之间每个变化文件的 ``(仓库相对路径, 变更类型)``，按路径排序。

    整个比较只调用一次 ``git diff --name-status --no-renames``：重命名表现为
    一删一增，结果中不会出现重命名专用的多路径行。``change`` 取值为
    ``added`` / ``modified`` / ``deleted``。路径使用 ``/`` 分隔；通过
    ``core.quotePath=false`` 关闭转义，中文等非 ASCII 路径以原始 UTF-8 形式返回。

    失败时返回 ``(None, 错误信息)``；调用方必须按"差异不可用"处理，
    不能把失败当作"没有变化"。
    """

    try:
        old_hash = _run(root, "rev-parse", old)
        new_hash = _run(root, "rev-parse", new)
        output = _run(root, "-c", "core.quotePath=false", "diff", "--name-status", "--no-renames", old_hash, new_hash)
    except (OSError, subprocess.CalledProcessError) as exc:
        return None, str(exc)
    changes = []
    for line in output.splitlines():
        if not line.strip():
            continue
        status, separator, path = line.partition("\t")
        # --no-renames 下每行只有一个路径；出现无法识别的状态或格式时按失败处理，不静默丢弃。
        change = CHANGE_STATUSES.get(status)
        if not separator or change is None or not path or "\t" in path:
            return None, f"git diff --name-status 返回了无法解析的行：{line!r}"
        changes.append((path.replace("\\", "/"), change))
    return sorted(changes), None
