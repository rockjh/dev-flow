"""为已生成的 QA 根写入固定范围的跨平台启动器。"""

from __future__ import annotations

import argparse
import ntpath
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

from .api_render import package_id


def _node(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("QA 路径包含链接或重解析点")
    if not stat.S_ISDIR(info.st_mode) and not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
        raise ValueError("QA 路径包含非普通文件或多重硬链接")
    return info


def _root_path(root: Path) -> Path:
    root = Path(root)
    info = _node(root)
    if info is not None and not stat.S_ISDIR(info.st_mode):
        raise ValueError("QA 根必须是目录")
    return root.resolve()


def _reserved(part: str) -> bool:
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()


def _qa_path(root: Path, relative: str) -> Path:
    path = PurePosixPath(relative)
    if path.is_absolute() or not path.parts or any(c in relative for c in "\\:\x00") or any(
        part == ".." or _reserved(part) for part in path.parts
    ):
        raise ValueError("QA 相对路径不安全")
    for part in path.parts:
        root /= part
        _node(root)
    return root


def _forward(project: Path, suite: str, arguments: list[str]) -> int:
    directories = {Path(item) for item in os.get_exec_path() if Path(item).is_absolute()}
    path = os.pathsep.join(item for item in os.get_exec_path() if Path(item) in directories)
    executable = shutil.which("devflow", path=path) if path else None
    if executable is None or Path(executable).parent not in directories:
        print("未找到已安装的 devflow CLI", file=sys.stderr)
        return 4
    return subprocess.run([executable, "python-api", "run", "--project", ".", "--suite", suite, *arguments],
                          cwd=project, check=False).returncode


_SELECTORS = {
    "all": (), "api": ("service", "module"), "e2e": ("service", "scenario"),
    "custom": ("service", "task", "retry_run"),
}
_PATTERNS = {"env": r"[a-z][a-z0-9_-]*", "service": r"[a-z_][a-z0-9_]*", "module": r"[a-z_][a-z0-9_]*",
             "scenario": r"[\w.-]+", "task": r"[\w](?:[\w -]{0,62}[\w-])?", "retry_run": r"[a-f0-9]{32}"}


def _python_launcher(suite: str, *, service: str | None = None) -> bytes:
    selectors = ("env", *_SELECTORS[suite])
    lines = [
        'from argparse import ArgumentParser', 'from os import get_exec_path, pathsep', 'from pathlib import Path',
        'from re import fullmatch', 'from shutil import which', 'from subprocess import run', 'from sys import stderr',
        '', '', 'if __name__ == "__main__":', '    parser = ArgumentParser()'
    ]
    for name in selectors:
        flag = '--' + name.replace('_', '-')
        settings = ', required=True' if suite == 'custom' and name in {'service', 'task'} else ''
        lines.append(f'    parser.add_argument({flag!r}{settings})')
    patterns = {name: _PATTERNS[name] for name in selectors if name in _PATTERNS}
    lines += [
        '    options = []', '    for name, value in vars(parser.parse_args()).items():',
        '        flag = "--" + name.replace("_", "-")', '        if value is True:', '            options.append(flag)',
        '        elif value is not None and value is not False:',
        f'            if not fullmatch({patterns!r}[name], value):',
        '                parser.error(f"{flag}: invalid value")', '            options.extend((flag, value))',
        '    directories = [item for item in get_exec_path() if Path(item).is_absolute()]',
        '    executable = which("devflow", path=pathsep.join(directories)) if directories else None',
        '    if executable is None or Path(executable).parent not in {Path(item) for item in directories}:',
        '        print("Installed devflow CLI was not found", file=stderr)', '        raise SystemExit(4)',
        f'    command = [executable, "python-api", "run", "--project", ".", "--suite", {suite!r}, *options]',
    ]
    if service is not None:
        lines.append(f'    command.extend(["--service", {service!r}])')
    depth = 3 if service is not None else 2
    lines.extend([f'    raise SystemExit(run(command, cwd=Path(__file__).resolve().parents[{depth}], check=False).returncode)', ''])
    return "\n".join(lines).encode("ascii")


def _script_arguments(suite: str) -> list[str]:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env")
    if suite == "custom":
        parser.add_argument("--retry-run")
    if suite == "api":
        parser.add_argument("--case", action="append", default=[], metavar="CASE_ID")
    arguments = vars(parser.parse_args())
    case_ids = arguments.pop("case", [])
    options = []
    for name, value in arguments.items():
        if value is not None:
            flag = "--" + name.replace("_", "-")
            if not re.fullmatch(_PATTERNS[name], value):
                parser.error(f"{flag} 不符合预期标识格式")
            options.extend((flag, value))
    if any(not re.fullmatch(r"[\w.-]+", case_id) for case_id in case_ids):
        parser.error("--case 不符合预期标识格式")
    options.extend(f"--case={case_id}" for case_id in case_ids)
    return options


def run_script(file: str, suite: str, service: str, scope: str) -> int:
    """将直接调用固定到当前脚本的已登记作用域。"""
    group, flag = {"api": ("api", "--module"), "e2e": ("scenarios", "--scenario"),
                   "custom": ("custom", "--task")}[suite]
    script = Path(file).absolute()
    root = script.parents[3]
    scope_pattern = _PATTERNS[flag[2:]]
    if (script.resolve() != script or root.name != "qa" or script.relative_to(root).parts[:3] != (group, service, scope)
            or not re.fullmatch(_PATTERNS["service"], service) or not re.fullmatch(scope_pattern, scope)
            or (script.name != f"run_{scope}.py" if suite == "custom" else not re.fullmatch(r"test_[\w-]+\.py", script.name))):
        raise ValueError("QA 脚本不属于已登记目录")
    options = ["--service", service, flag, scope]
    if suite == "api":
        options.extend(("--script", script.relative_to(root).as_posix()))
    return _forward(root.parent, suite, [*options, *_script_arguments(suite)])


def write_launchers(qa_root: Path, *, services: Iterable[str] | None = None) -> list[Path]:
    """为独立工作区生成全局和每服务 run_all.py 入口。"""
    root = _root_path(qa_root)
    if services is None:
        index = _qa_path(root, "contracts/generation-state.yaml")
        if index.is_file():
            state = yaml.safe_load(index.read_bytes())
            if not isinstance(state, dict):
                raise ValueError("启动器索引必须是映射")
            if state.get("layout") != "business":
                raise ValueError("仅支持独立测试仓业务布局生成启动器，旧项目请重建")
            services = state.get("services")
            if not isinstance(services, dict):
                raise ValueError("启动器索引缺少工作区服务映射")
    service_ids = set(services or ())
    if not all(isinstance(name, str) and package_id(name) == name for name in service_ids):
        raise ValueError("启动器作用域必须使用规范 Python 服务标识")
    files = {_qa_path(root, "execution/run_all.py"): _python_launcher("all")}
    files.update({_qa_path(root, f"execution/{name}/run_all.py"): _python_launcher("all", service=name)
                  for name in sorted(service_ids)})
    for target, content in files.items():
        if target.exists() and (not target.is_file() or target.read_bytes() != content):
            raise ValueError(f"启动器已存在不同内容，请检查 {target.relative_to(root).as_posix()}")
    return _write_launchers(files)


def _write_launchers(files: dict[Path, bytes]) -> list[Path]:
    for target, content in files.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            with target.open("xb") as stream:
                stream.write(content)
        if target.suffix == ".sh" and not target.stat().st_mode & stat.S_IXUSR:
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return list(files)
