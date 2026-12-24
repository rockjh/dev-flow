"""让跨目录的测试共享 src/test 下的辅助夹具。"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import threading

import pytest

from toolkit.core.qa_workspace import command_context, git_executable


_REAL_RUN = subprocess.run
_GIT_INIT_LOCK = threading.Lock()
_GIT_INIT_TEMPLATES = {}
_GIT_INIT_ROOT = None


def _git_init_template(object_format):
    """每个测试进程只真实执行一次 git init，后续用复制的空 .git 目录替代。"""
    global _GIT_INIT_ROOT
    with _GIT_INIT_LOCK:
        template = _GIT_INIT_TEMPLATES.get(object_format)
        if template is not None:
            return template
        if _GIT_INIT_ROOT is None:
            _GIT_INIT_ROOT = Path(tempfile.mkdtemp(prefix="devflow-test-git-init-"))
        template = _GIT_INIT_ROOT / f"template-{object_format}"
        template.mkdir()
        _REAL_RUN(["git", "init", "-q", f"--object-format={object_format}"], cwd=template, check=True,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _GIT_INIT_TEMPLATES[object_format] = template
        return template


def _git_init_result(args, kwargs):
    """等价替换测试里常见的 git init 调用，省掉每个临时仓一次进程启动。"""
    if kwargs.get("shell") or not isinstance(args, (list, tuple)) or not args:
        return None
    tokens = [os.fspath(token) for token in args]
    if Path(tokens[0]).name.casefold() not in {"git", "git.exe"}:
        return None
    index, base = 1, Path(kwargs.get("cwd") or os.getcwd())
    while index < len(tokens) and tokens[index] != "init":
        token = tokens[index]
        if token == "-C" and index + 1 < len(tokens):
            choice = Path(tokens[index + 1])
            base = choice if choice.is_absolute() else base / choice
            index += 2
        elif token.startswith("-C") and len(token) > 2:
            choice = Path(token[2:])
            base = choice if choice.is_absolute() else base / choice
            index += 1
        elif token == "--no-pager":
            index += 1
        else:
            return None
    if index >= len(tokens):
        return None
    index += 1
    branch, object_format, directory = None, "sha1", None
    while index < len(tokens):
        token = tokens[index]
        if token in {"-q", "--quiet"}:
            index += 1
        elif token in {"-b", "--initial-branch", "--object-format"} and index + 1 < len(tokens):
            value = tokens[index + 1]
            if token == "--object-format":
                object_format = value
            else:
                branch = value
            index += 2
        elif token.startswith("--initial-branch="):
            branch = token.split("=", 1)[1]
            index += 1
        elif token.startswith("--object-format="):
            object_format = token.split("=", 1)[1]
            index += 1
        elif not token.startswith("-") and directory is None:
            directory = token
            index += 1
        else:
            return None
    if object_format not in {"sha1", "sha256"}:
        return None
    environment = kwargs.get("env")
    if environment is not None and any(environment.get(name) for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        return None
    root = base / directory if directory is not None else base
    if (root / ".git").exists():
        return None
    template = _git_init_template(object_format)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(template / ".git", root / ".git")
    if branch is not None:
        (root / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="ascii")
    text = bool(kwargs.get("text") or kwargs.get("encoding") or kwargs.get("errors"))
    empty = "" if text else b""
    captured = bool(kwargs.get("capture_output"))
    stdout = empty if captured or kwargs.get("stdout") == subprocess.PIPE else None
    stderr = empty if captured or kwargs.get("stderr") == subprocess.PIPE else None
    return subprocess.CompletedProcess(args, 0, stdout, stderr)


def _fast_git_init_run(*popenargs, **kwargs):
    args = popenargs[0] if popenargs else kwargs.get("args")
    result = _git_init_result(args, kwargs)
    if result is not None:
        return result
    return _REAL_RUN(*popenargs, **kwargs)


subprocess.run = _fast_git_init_run

# 测试目录没有 __init__.py；pytest 默认只把测试文件所在目录放到 sys.path 前部。
# Mermaid 假渲染器放在 src/test 下，各领域测试用顶层模块名导入。
_TEST_ROOT = str(Path(__file__).resolve().parent)
if _TEST_ROOT not in sys.path:
    sys.path.insert(0, _TEST_ROOT)

from git_test_support import install_git_info_cache

install_git_info_cache()

# Windows 的 cmd/git.exe 会额外派生真实 Git，令大量临时仓测试产生数十分钟等待。
# 只调整测试进程 PATH，保留 Git 命令、环境隔离和所有提交快照断言。
_GIT = Path(git_executable())
if _GIT.is_file() and _GIT.parent.name.casefold() == "bin":
    os.environ["PATH"] = str(_GIT.parent) + os.pathsep + os.environ.get("PATH", "")

# 每个临时仓的提交都会触发一次后台 git maintenance；测试只需要提交结果，
# 不需要维护任务，关闭它避免大量额外 Git 子进程与 CPU 争用。
_GIT_CONFIG_COUNT = int(os.environ.get("GIT_CONFIG_COUNT", "0") or "0")
_GIT_CONFIG_KEYS = {os.environ.get(f"GIT_CONFIG_KEY_{index}") for index in range(_GIT_CONFIG_COUNT)}
for _key, _value in (("maintenance.auto", "false"), ("gc.auto", "0")):
    if _key not in _GIT_CONFIG_KEYS:
        os.environ[f"GIT_CONFIG_KEY_{_GIT_CONFIG_COUNT}"] = _key
        os.environ[f"GIT_CONFIG_VALUE_{_GIT_CONFIG_COUNT}"] = _value
        _GIT_CONFIG_COUNT += 1
os.environ["GIT_CONFIG_COUNT"] = str(_GIT_CONFIG_COUNT)


@pytest.fixture(autouse=True)
def _reuse_git_reads():
    """整个测试内复用内容寻址的 Git 对象；显式 command_context 仍会隔离新命令。"""
    with command_context():
        yield


def pytest_sessionfinish(session, exitstatus):
    if _GIT_INIT_ROOT is not None:
        shutil.rmtree(_GIT_INIT_ROOT, ignore_errors=True)
