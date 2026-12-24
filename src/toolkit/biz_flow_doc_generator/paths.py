"""Filesystem paths for committed snapshots; public artifact pointers stay normal."""
from __future__ import annotations

import os
import stat
from pathlib import Path

from ..core.artifacts import io_path as io_path


def normal_path(path: Path) -> Path:
    """Git for Windows expects ordinary paths at its process boundary."""
    value = str(path)
    if os.name == "nt" and value.startswith("\\\\?\\"):
        return Path("\\\\" + value[8:] if value.startswith("\\\\?\\UNC\\") else value[4:])
    return path


def is_alias(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", None) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def snapshot_files(root: Path) -> list[Path]:
    """Inspect aliases before opening files, including junctions on Python 3.11."""
    root = io_path(root)
    if is_alias(root):
        raise ValueError("SOURCE_PATH_UNSAFE")
    files = []
    def fail(error):
        raise error
    for directory, children, names in os.walk(root, followlinks=False, onerror=fail):
        paths = [Path(directory) / name for name in [*children, *names]]
        if any(is_alias(path) for path in paths):
            raise ValueError("SOURCE_PATH_UNSAFE")
        files.extend(Path(directory) / name for name in names)
    return sorted(files)


def snapshot_cleanup_files(root: Path) -> list[Path]:
    """清理运行目录时列出需检查硬链接的普通文件，不跟随任何别名。

    与 ``snapshot_files`` 不同，这里允许目录内出现符号链接或 junction：
    它们由 ``shutil.rmtree`` 只删除链接本身而不会跟随到外部目标；本函数
    跳过这些别名，绝不 stat/读取其目标。
    """
    root = io_path(root)
    if is_alias(root):
        raise ValueError("SOURCE_PATH_UNSAFE")
    files = []
    def fail(error):
        raise error
    for directory, children, names in os.walk(root, followlinks=False, onerror=fail):
        # Windows 上 os.walk 仍会进入 junction；必须在下降前剪掉别名目录。
        children[:] = [name for name in children if not is_alias(Path(directory) / name)]
        for name in names:
            path = Path(directory) / name
            if not is_alias(path):
                files.append(path)
    return sorted(files)
