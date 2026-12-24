#!/usr/bin/env python3
"""为已安装的 @larksuite/whiteboard-cli 0.2.13 修补 line_arrow 箭头几何。

只修改全局安装包 dist 中已核验 SHA-256 的压缩产物；默认不联网、不触碰
线上画板，也不修改任何安装包之外的业务文件。重复执行是幂等的。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


PACKAGE_NAME = "@larksuite/whiteboard-cli"
PACKAGE_VERSION = "0.2.13"
CHUNK_RELATIVE = Path("dist") / "chunk.B5pg3CB8.js"
BACKUP_SUFFIX = ".whiteboard-line-arrow-0.2.13.orig"

# 0.2.13 原始 npm tarball 解包后的字节哈希；不是源码格式化或重排后的哈希。
ORIGINAL_SHA256 = "7663C2D308ABD9C8AB08626717DE1E991C45089442DFA425784C4F90704275B8"
# 只把 getArrowLengthMagnification 中 LINE_ARROW（类型 1）的 3.5 改为 3。
PATCHED_SHA256 = "1C851A31EF500B82C252FD653F7643AB44A5A11C8481DC1F0D01DA7C02EAADC4"
ORIGINAL_SITE = b"case 0x1:return 3.5+ck1;"
PATCHED_SITE = b"case 0x1:return 3+ck1;"


class PatchError(RuntimeError):
    """安装包不满足版本、字节或备份前置条件。"""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def discover_package_dir() -> Path:
    """按 PATH 中的 whiteboard-cli 启动器推断全局安装目录。"""
    configured = os.environ.get("WHITEBOARD_CLI_PACKAGE_DIR")
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    executable = shutil.which("whiteboard-cli")
    if executable:
        launcher = Path(executable)
        candidates.append(launcher.parent / "node_modules" / "@larksuite" / "whiteboard-cli")
        # POSIX 的全局 bin/whiteboard-cli 通常是指向包内 bin/cli.js 的软链接。
        candidates.append(launcher.resolve().parent.parent)
    for candidate in candidates:
        if (candidate / "package.json").is_file():
            return candidate.resolve()
    raise PatchError("无法定位已安装的 whiteboard-cli；请传 --package-dir 或设置 WHITEBOARD_CLI_PACKAGE_DIR")


def _read_package(package_dir: Path) -> dict:
    package_dir = Path(package_dir).resolve()
    package_json = package_dir / "package.json"
    try:
        package = json.loads(package_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PatchError(f"无法读取安装包清单：{package_json}（{exc}）") from exc
    if package.get("name") != PACKAGE_NAME or package.get("version") != PACKAGE_VERSION:
        raise PatchError(
            f"只支持 {PACKAGE_NAME}@{PACKAGE_VERSION}；实际为 {package.get('name')}@{package.get('version')}"
        )
    return package


def inspect_package(package_dir: Path) -> dict:
    """返回 original/patched 状态及哈希；未知字节一律拒绝。"""
    package_dir = Path(package_dir).resolve()
    _read_package(package_dir)
    chunk = package_dir / CHUNK_RELATIVE
    try:
        data = chunk.read_bytes()
    except OSError as exc:
        raise PatchError(f"无法读取 whiteboard-cli 渲染分块：{chunk}（{exc}）") from exc
    digest = sha256(data)
    if digest == ORIGINAL_SHA256:
        state = "original"
    elif digest == PATCHED_SHA256:
        state = "patched"
    else:
        raise PatchError(f"未知的 whiteboard-cli 分块内容（SHA-256 {digest}），拒绝修改")
    return {
        "package_dir": str(package_dir),
        "chunk": str(chunk),
        "state": state,
        "sha256": digest,
        "backup": str(chunk.with_name(chunk.name + BACKUP_SUFFIX)),
    }


def patch_bytes(data: bytes) -> bytes:
    """仅替换唯一一处 LINE_ARROW 放大系数，并核对完整产物的已知哈希。"""
    if sha256(data) != ORIGINAL_SHA256:
        raise PatchError("输入不是已核验的 whiteboard-cli 0.2.13 原始分块")
    if data.count(ORIGINAL_SITE) != 1:
        raise PatchError(f"预期唯一的 LINE_ARROW 常量出现 {data.count(ORIGINAL_SITE)} 次")
    patched = data.replace(ORIGINAL_SITE, PATCHED_SITE, 1)
    if sha256(patched) != PATCHED_SHA256:
        raise PatchError("替换后的完整分块哈希与预期不符")
    return patched


def _replace_atomically(path: Path, data: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        try:
            os.replace(temp_name, path)
            return
        except PermissionError:
            # Windows 上安装目录内的文件可能被扫描/索引短暂占用：同目录替换
            # 会报 WinError 5，但允许就地写入。已先核验备份和完整目标哈希，
            # 此回退只会在 os.replace 明确失败时执行。
            with open(path, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.unlink(temp_name)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def apply_patch(package_dir: Path) -> dict:
    info = inspect_package(package_dir)
    if info["state"] == "patched":
        return {**info, "changed": False}
    chunk = Path(info["chunk"])
    backup = Path(info["backup"])
    data = chunk.read_bytes()
    patched = patch_bytes(data)
    if backup.exists():
        if sha256(backup.read_bytes()) != ORIGINAL_SHA256:
            raise PatchError(f"已有备份不是原始分块，拒绝覆盖：{backup}")
    else:
        backup.write_bytes(data)
        if sha256(backup.read_bytes()) != ORIGINAL_SHA256:
            raise PatchError(f"备份校验失败：{backup}")
    _replace_atomically(chunk, patched)
    result = inspect_package(package_dir)
    if result["state"] != "patched":
        raise PatchError("替换后的安装分块未处于已修补状态")
    return {**result, "changed": True}


def restore_patch(package_dir: Path) -> dict:
    info = inspect_package(package_dir)
    if info["state"] == "original":
        return {**info, "changed": False}
    chunk = Path(info["chunk"])
    backup = Path(info["backup"])
    try:
        original = backup.read_bytes()
    except OSError as exc:
        raise PatchError(f"缺少可用于还原的备份：{backup}") from exc
    if sha256(original) != ORIGINAL_SHA256:
        raise PatchError(f"备份不是已核验的原始分块，拒绝还原：{backup}")
    _replace_atomically(chunk, original)
    result = inspect_package(package_dir)
    if result["state"] != "original":
        raise PatchError("还原后的安装分块未处于原始状态")
    backup.unlink()
    return {**result, "changed": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="只检查安装包状态，不写文件")
    action.add_argument("--apply", action="store_true", help="备份并应用 line_arrow 几何补丁")
    action.add_argument("--restore", action="store_true", help="从备份还原原始分块")
    parser.add_argument("--package-dir", type=Path, default=None, help="whiteboard-cli 包目录；默认按 PATH 推断")
    args = parser.parse_args(argv)
    try:
        package_dir = args.package_dir or discover_package_dir()
        if args.check:
            result = inspect_package(package_dir)
        elif args.apply:
            result = apply_patch(package_dir)
        else:
            result = restore_patch(package_dir)
    except PatchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
