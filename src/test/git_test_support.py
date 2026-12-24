"""测试里创建临时 Git 仓时的进程内快路径。"""
from __future__ import annotations

import hashlib
import os
import struct
import sys
from dataclasses import replace
from functools import wraps
from pathlib import Path

from toolkit.biz_flow_doc_generator.paths import io_path


def write_intent_index(root: Path) -> bool:
    """为尚未提交的测试仓写入 intent-to-add 索引，让 ``git commit -a`` 一步完成 add+commit。

    只在结果与 ``git add .`` 等价的简单仓库里启用；包含忽略规则、属性文件、
    符号链接或非 SHA-1 仓库时返回 False，调用方继续走真实 Git 命令。
    """
    root = Path(root)
    git_dir = root / ".git"
    if not git_dir.is_dir() or (git_dir / "index").exists():
        return False
    if "objectformat = sha256" in (git_dir / "config").read_text(encoding="utf-8", errors="replace").replace("\t", " ").lower():
        return False
    paths = []
    # Windows 普通路径超过 MAX_PATH 时 Path.rglob 会漏掉文件；使用扩展长度前缀枚举。
    walk_root = io_path(root)
    for path in walk_root.rglob("*"):
        if not path.is_file() or ".git" in path.parts:
            continue
        relative = path.relative_to(walk_root).as_posix()
        if path.name == ".gitignore" or path.is_symlink():
            return False
        encoded = relative.encode("utf-8")
        if len(encoded) >= 0xFFF:
            return False
        paths.append((encoded, path))
    if not paths:
        return False
    paths.sort(key=lambda item: item[0])
    entries = []
    for encoded, _path in paths:
        entry = struct.pack(">IIIIIIIIII20sHH", 0, 0, 0, 0, 0, 0, 0o100644, 0, 0, 0,
                            hashlib.sha1(b"blob 0\0").digest(), 0x4000 | len(encoded), 0x2000)
        entry += encoded + b"\0"
        entry += b"\0" * ((8 - len(entry) % 8) % 8)
        entries.append(entry)
    body = b"DIRC" + struct.pack(">II", 3, len(entries)) + b"".join(entries)
    (git_dir / "index").write_bytes(body + hashlib.sha1(body).digest())
    return True


def _git_info_signature(root: Path, target):
    """用文件系统状态生成可失效签名；签名变化才重新运行 git status/rev-parse。"""
    root = Path(root)
    entries = []
    for directory, dirnames, names in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if name != ".git")
        for name in names:
            path = Path(directory) / name
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((path.relative_to(root).as_posix(), stat.st_mtime_ns, stat.st_size))
    entries.sort()
    from toolkit.core import qa_workspace

    git_dir = qa_workspace._project_git_directory(root)
    if git_dir is None:
        return None
    metadata = []
    for relative in ("HEAD", "config", "packed-refs", "info/exclude"):
        path = git_dir / relative
        try:
            stat = path.stat()
            metadata.append((relative, stat.st_mtime_ns, stat.st_size, path.read_bytes()))
        except OSError:
            metadata.append((relative, None, None, None))
    try:
        index = git_dir / "index"
        stat = index.stat()
        metadata.append(("index", stat.st_mtime_ns, stat.st_size, None))
    except OSError:
        metadata.append(("index", None, None, None))
    refs = git_dir / "refs"
    if refs.is_dir():
        for path in sorted(refs.rglob("*")):
            if path.is_file():
                try:
                    stat = path.stat()
                    metadata.append((path.relative_to(git_dir).as_posix(), stat.st_mtime_ns,
                                     stat.st_size, path.read_bytes()))
                except OSError:
                    continue
    return str(root.resolve()), target, tuple(entries), tuple(metadata)


def install_git_info_cache():
    """仅在测试进程内缓存 git_info；仓库文件或 Git 元数据一旦变化立即失效。"""
    from toolkit.biz_flow_doc_generator import git as biz_git

    if getattr(biz_git.git_info, "_devflow_cached", False):
        return
    original = biz_git.git_info
    cache = {}

    @wraps(original)
    def cached_git_info(root: Path, target: str | None = None):
        try:
            signature = _git_info_signature(root, target)
        except OSError:
            signature = None
        if signature is None:
            return original(root, target)
        info = cache.get(signature)
        if info is not None:
            return replace(info)
        info = original(root, target)
        cache[signature] = replace(info)
        if len(cache) > 512:
            cache.clear()
        return replace(info)

    cached_git_info._devflow_cached = True
    biz_git.git_info = cached_git_info
    for module in list(sys.modules.values()):
        if (getattr(module, "__name__", "").startswith("toolkit.biz_flow_doc_generator")
                and getattr(module, "git_info", None) is original):
            setattr(module, "git_info", cached_git_info)
