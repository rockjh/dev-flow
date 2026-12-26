"""只读的已提交源码清单；语言分析由宿主子代理完成。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path

from ..core.errors import DevflowError, ExitCode
from ..core.qa_workspace import git_executable
from .models import ProjectContext, SourceFile, SourceSnapshot
from .repository import bytes_digest, confined, digest

EXCLUDED = frozenset({".git", ".venv", "venv", "env", "node_modules", "target", "dist", "build", "__pycache__",
                      ".pytest_cache", ".mypy_cache", ".ruff_cache", ".next", ".idea"})
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_FILES = 10000


class ProjectScanner:
    """只清点已提交文本源码，不解码任何语言语法。"""

    def snapshot(self, context: ProjectContext, *, committed=True, commit: str | None = None) -> SourceSnapshot:
        context = replace(context, project=context.project.resolve(), assets=context.assets.resolve())
        git = git_executable()
        source_commit, dirty = "", True
        if committed:
            if not shutil.which(git) or not (context.project / ".git").exists():
                raise DevflowError("GATE_FAILED", "committed source snapshot requires Git; stop instead of reading the worktree", ExitCode.GATE_FAILED)
            arguments = [git, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-C", str(context.project)]
            if commit is not None:
                # 冻结提交必须是完整十六进制 SHA，不接受分支名、缩写或表达式。
                if not isinstance(commit, str) or re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", commit) is None:
                    raise DevflowError("GATE_FAILED", "frozen source commit must be a complete hexadecimal SHA; stop instead of reading the worktree", ExitCode.GATE_FAILED)
                resolved = self._git([*arguments, "rev-parse", "--verify", f"{commit}^{{commit}}"])
                if resolved is None or resolved.returncode != 0 or resolved.stdout.strip().lower() != commit.lower():
                    raise DevflowError("GATE_FAILED", "frozen source commit is not resolvable as a commit; stop instead of reading the worktree", ExitCode.GATE_FAILED)
                source_commit, dirty = commit.lower(), False
            else:
                head = self._git([*arguments, "rev-parse", "HEAD"])
                status = self._git([*arguments, "status", "--porcelain", "--untracked-files=all"])
                if head is not None and head.returncode == 0:
                    source_commit = head.stdout.strip()
                if not source_commit:
                    source_commit = self._head_from_files(context.project)
                dirty = status is None or status.returncode != 0 or bool(status.stdout.strip())
            if len(source_commit) not in {40, 64} or any(char not in "0123456789abcdefABCDEF" for char in source_commit):
                raise DevflowError("GATE_FAILED", "committed source identity is unavailable; stop instead of reading the worktree", ExitCode.GATE_FAILED)
            # 归档不是证据文件；使用独立解压目录，保留仓库中真实的同名文件。
            with tempfile.TemporaryDirectory(prefix="devflow-architecture-snapshot-") as temporary:
                archive = Path(temporary) / "source.zip"
                extracted = Path(temporary) / "source"
                extracted.mkdir()
                try:
                    # 只归档指定提交，绝不读取工作树或索引中的内容。
                    subprocess.run([*arguments, "archive", "--format=zip", "-o", str(archive), source_commit], check=True, timeout=120)
                    with zipfile.ZipFile(archive) as zipped:
                        zipped.extractall(extracted)
                except (OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
                    raise DevflowError("GATE_FAILED", "committed source snapshot is unreadable; stop instead of reading the worktree", ExitCode.GATE_FAILED) from exc
                relative_assets = context.assets.relative_to(context.project)
                snapshot = self.snapshot(replace(context, project=extracted, assets=extracted / relative_assets), committed=False)
                return replace(snapshot, git_commit=source_commit, git_dirty=dirty)
        files, contents = [], []
        size = 0
        for parent, directories, names in os.walk(context.project, followlinks=False):
            parent_path = confined(Path(parent), context.project)
            kept = []
            for name in sorted(directories):
                if name in EXCLUDED:
                    continue
                child = confined(parent_path / name, context.project)
                if child == context.assets:
                    continue
                if (parent_path / name).is_symlink() or (hasattr(Path, "is_junction") and (parent_path / name).is_junction()):
                    raise DevflowError("GATE_FAILED", f"source directory alias requires explicit scope: {name}", ExitCode.GATE_FAILED)
                kept.append(name)
            directories[:] = kept
            for name in sorted(names):
                path = parent_path / name
                resolved = confined(path, context.project)
                if resolved.is_relative_to(context.assets):
                    continue
                if resolved.stat().st_size > MAX_FILE_BYTES:
                    raise DevflowError("GATE_FAILED", f"source file exceeds 10MiB: {name}", ExitCode.GATE_FAILED)
                with resolved.open("rb") as stream:
                    raw = stream.read(MAX_FILE_BYTES + 1)
                if len(raw) > MAX_FILE_BYTES:
                    raise DevflowError("GATE_FAILED", f"source file exceeds 10MiB: {name}", ExitCode.GATE_FAILED)
                try:
                    raw.decode("utf-8")
                except UnicodeDecodeError:
                    # 二进制资源不属于证据清单；宿主自行读取所需源码。
                    continue
                size += len(raw)
                if size > MAX_TOTAL_BYTES or len(files) >= MAX_FILES:
                    raise DevflowError("GATE_FAILED", "source inventory resource limit exceeded; narrow the project", ExitCode.GATE_FAILED)
                relative = path.relative_to(context.project).as_posix()
                files.append(SourceFile(relative, bytes_digest(raw), len(raw)))
                contents.append((relative, raw))
        files.sort(key=lambda item: item.path)
        contents.sort()
        return SourceSnapshot(tuple(files), digest(tuple((item.path, item.digest) for item in files)), source_commit, dirty, tuple(contents))

    @staticmethod
    def _head_from_files(project):
        """Git 进程异常时从本地 HEAD 和引用文件读取提交号。"""
        git_path = project / ".git"
        try:
            if git_path.is_file():
                marker = git_path.read_text(encoding="utf-8").strip()
                if not marker.startswith("gitdir:"):
                    return ""
                git_path = Path(marker.split(":", 1)[1].strip())
                if not git_path.is_absolute():
                    git_path = (project / git_path).resolve()
            head = (git_path / "HEAD").read_text(encoding="utf-8").strip()
            if head.startswith("ref: "):
                reference = head[5:].strip()
                ref_path = git_path / reference
                if ref_path.is_file():
                    head = ref_path.read_text(encoding="utf-8").strip()
                else:
                    for line in (git_path / "packed-refs").read_text(encoding="utf-8").splitlines():
                        value = line.strip().split(" ", 1)
                        if len(value) == 2 and value[1] == reference:
                            head = value[0]
                            break
            return head if len(head) >= 40 and all(char in "0123456789abcdefABCDEF" for char in head) else ""
        except (OSError, UnicodeError):
            return ""

    @staticmethod
    def _git(arguments):
        """Git 探测超时或失败时重试一次，仍失败才视为不可用。"""
        for attempt in range(2):
            try:
                result = subprocess.run(arguments, capture_output=True, text=True, timeout=60, check=False)
                if result.returncode == 0 or attempt:
                    return result
            except (OSError, subprocess.SubprocessError):
                if attempt:
                    return None
        return None
