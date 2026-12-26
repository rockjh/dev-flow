"""Read-only committed source inventories. Language analysis belongs to the host agent."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path

from ..core.errors import DevflowError, ExitCode
from .models import ProjectContext, SourceFile, SourceSnapshot
from .repository import bytes_digest, confined, digest

EXCLUDED = frozenset({".git", ".venv", "venv", "env", "node_modules", "target", "dist", "build", "__pycache__",
                      ".pytest_cache", ".mypy_cache", ".ruff_cache", ".next", ".idea"})
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_FILES = 10000


class ProjectScanner:
    """Inventory committed text sources without decoding any language grammar."""

    def snapshot(self, context: ProjectContext, *, committed=True, commit: str | None = None) -> SourceSnapshot:
        # Windows temporary roots may use 8.3 aliases; keep relative paths on one identity.
        context = replace(context, project=context.project.resolve(), assets=context.assets.resolve())
        git = shutil.which("git")
        if commit is not None and not committed:
            raise DevflowError("INVALID_ARGUMENT", "commit requires a committed source snapshot", ExitCode.ARGUMENT)
        selected, dirty = "", True
        if committed:
            if not git or not (context.project / ".git").exists():
                raise DevflowError("GATE_FAILED", "committed source snapshot requires Git; stop instead of reading the worktree", ExitCode.GATE_FAILED)
            arguments = [git, "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-C", str(context.project)]
            if commit is not None:
                if not isinstance(commit, str) or len(commit) not in {40, 64} or any(char not in "0123456789abcdefABCDEF" for char in commit):
                    raise DevflowError("GATE_FAILED", "frozen source commit must be a full hexadecimal SHA; stop instead of reading the current HEAD or worktree", ExitCode.GATE_FAILED)
                selected = commit
                resolved = self._git([*arguments, "rev-parse", "--verify", f"{selected}^{{commit}}"])
                if resolved is None or resolved.returncode != 0 or resolved.stdout.strip().lower() != selected.lower():
                    raise DevflowError("GATE_FAILED", "frozen source commit is not resolvable as a commit; stop instead of reading the current HEAD or worktree", ExitCode.GATE_FAILED)
                # 冻结提交的源码身份与当前工作树无关，不读取 HEAD/status。
                dirty = False
            else:
                head = self._git([*arguments, "rev-parse", "HEAD"])
                status = self._git([*arguments, "status", "--porcelain", "--untracked-files=all"])
                if head is not None and head.returncode == 0:
                    selected = head.stdout.strip()
                if not selected:
                    selected = self._head_from_files(context.project)
                # An unreadable status counts as dirty: reading the commit is the safe side.
                dirty = status is None or status.returncode != 0 or bool(status.stdout.strip())
                if len(selected) not in {40, 64} or any(char not in "0123456789abcdefABCDEF" for char in selected):
                    raise DevflowError("GATE_FAILED", "committed source identity is unavailable; stop instead of reading the worktree", ExitCode.GATE_FAILED)
            # 归档不是证据文件；使用独立解压目录，保留仓库中真实的同名文件。
            with tempfile.TemporaryDirectory(prefix="devflow-sequence-snapshot-") as temporary:
                archive = Path(temporary) / "source.zip"
                extracted = Path(temporary) / "source"
                extracted.mkdir()
                try:
                    subprocess.run([*arguments, "archive", "--format=zip", "-o", str(archive), selected], check=True, timeout=120)
                    with zipfile.ZipFile(archive) as zipped:
                        zipped.extractall(extracted)
                except (OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
                    raise DevflowError("GATE_FAILED", "committed source snapshot is unreadable; stop instead of reading the worktree", ExitCode.GATE_FAILED) from exc
                relative_assets = context.assets.relative_to(context.project)
                snapshot = self.snapshot(replace(context, project=extracted, assets=extracted / relative_assets), committed=False)
                return replace(snapshot, git_commit=selected, git_dirty=dirty)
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
                # Junctions within the project still risk cycles: do not traverse aliases.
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
                    # Binary resources are outside the evidence inventory; the host reads sources itself.
                    continue
                size += len(raw)
                if size > MAX_TOTAL_BYTES or len(files) >= MAX_FILES:
                    raise DevflowError("GATE_FAILED", "source inventory resource limit exceeded; narrow the project", ExitCode.GATE_FAILED)
                relative = path.relative_to(context.project).as_posix()
                files.append(SourceFile(relative, bytes_digest(raw), len(raw)))
                contents.append((relative, raw))
        files.sort(key=lambda item: item.path)
        contents.sort()
        return SourceSnapshot(tuple(files), digest(tuple((item.path, item.digest) for item in files)), selected, dirty, tuple(contents))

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
