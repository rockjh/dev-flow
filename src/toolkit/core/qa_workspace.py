"""独立测试仓的已提交服务映射与固定提交目标。"""

from __future__ import annotations

import hashlib
import json
import keyword
import ntpath
import os
import re
import stat
import shutil
import subprocess
import tempfile
import unicodedata
import zlib
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from pathlib import Path, PureWindowsPath

from yaml import SafeLoader, YAMLError, load
from yaml.nodes import MappingNode

from .errors import DevflowError, ExitCode
from .redaction import redact

MAPPING_PATH = Path("qa/conf/config.yaml")
LEGACY_MAPPING_PATH = Path("qa/configuration/repositories.yaml")
ENV_PATH = Path("qa/env")
PUBLISH_DOMAIN = "qa-workspace-publish"
SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_READ_CACHE = ContextVar("devflow_git_read_cache", default=None)
_FIXED_REF = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})(?:\^\{(?:commit|tree)\})?\Z")


def git_executable() -> str:
    """Windows 直接调用真实 Git，避免 cmd/git.exe 包装器的额外进程。"""
    found = shutil.which("git")
    if found and os.name == "nt" and Path(found).parent.name.casefold() == "cmd":
        direct = Path(found).parent.parent / "ucrt64/bin/git.exe"
        if direct.is_file():
            return str(direct)
    return found or "git"


@contextmanager
def command_context():
    """仅在一条命令内复用不可变对象，HEAD 和工作树状态始终实时读取。"""
    token = _READ_CACHE.set({})
    try:
        yield
    finally:
        _READ_CACHE.reset(token)


@contextmanager
def reuse_command_context():
    """复用已经开启的只读缓存；没有时开启一条新命令的缓存。"""
    if _READ_CACHE.get() is not None:
        yield
        return
    with command_context():
        yield


def cached_command(function):
    """在公开命令入口内复用固定 Git 对象，可安全嵌套。"""
    @wraps(function)
    def wrapped(*args, **kwargs):
        with reuse_command_context():
            return function(*args, **kwargs)
    return wrapped


def cached_context(function):
    """contextmanager 版本的 cached_command，缓存持续到 with 块退出。"""
    @wraps(function)
    @contextmanager
    def wrapped(*args, **kwargs):
        with reuse_command_context():
            with function(*args, **kwargs) as value:
                yield value
    return wrapped


def cached_git_read(root, args, read):
    cache = _READ_CACHE.get()
    values = list(args)
    if values and values[0] == "--literal-pathspecs":
        values.pop(0)
    fixed = (
        values == ["rev-parse", "--show-toplevel"]
        or len(values) == 2 and values[0] == "rev-parse" and _FIXED_REF.fullmatch(values[1])
        or len(values) == 3 and values[:2] == ["rev-parse", "--verify"] and _FIXED_REF.fullmatch(values[2])
        or len(values) == 4 and values[:3] == ["rev-parse", "--verify", "--end-of-options"] and _FIXED_REF.fullmatch(values[3])
        or len(values) == 4 and values[:2] == ["rev-parse", "--show-toplevel"] and all(_FIXED_REF.fullmatch(v) for v in values[2:])
        or len(values) == 3 and values[:2] == ["cat-file", "blob"] and SHA.fullmatch(values[2])
        or len(values) >= 5 and values[:2] == ["ls-tree", "-z"] and SHA.fullmatch(values[2])
        or len(values) == 2 and values[0] == "show" and re.match(r"^(?:[0-9a-f]{40}|[0-9a-f]{64}):", values[1])
        or len(values) == 3 and values[0] == "merge-base" and all(SHA.fullmatch(v) for v in values[1:])
    )
    if cache is None or not fixed:
        return read()
    key = (str(Path(root).absolute()), tuple(args))
    if key not in cache:
        cache[key] = read()
    return cache[key]


def fail(message: str) -> None:
    raise DevflowError("QA_WORKSPACE_INVALID", message, ExitCode.GATE_FAILED)


def git(root: Path, *args: str, stdin=None, stdout=None, allow_missing=False) -> bytes:
    # 只读取本机真实对象，避免隐式拉取、替换对象或继承仓库重定向。
    def run():
        return _git(root, *args, stdin=stdin, stdout=stdout, allow_missing=allow_missing)

    if stdin is None and stdout is None:
        return cached_git_read(root, args, run)
    return run()


def _git(root: Path, *args: str, stdin=None, stdout=None, allow_missing=False) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
               GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run([git_executable(), "-c", "core.fsmonitor=false", *args], cwd=root, env=env,
                                stdin=stdin or subprocess.DEVNULL, stdout=stdout or output, stderr=errors)
        if result.returncode and not (allow_missing and result.returncode == 1):
            fail(f"本地 Git 操作失败（{args[0]}，退出码 {result.returncode}）：{root}")
        output.seek(0)
        return output.read()


def oid(root: Path, ref: str) -> str:
    value = git(root, "rev-parse", "--verify", "--end-of-options", ref).decode("ascii").strip()
    if not SHA.fullmatch(value):
        fail(f"未取得有效 Git 对象：{root}")
    return value


def local_path(value: Path | str) -> Path:
    path = Path(os.path.abspath(value))
    if str(path).startswith(("\\\\", "//")):
        fail("测试仓和业务仓须使用本地路径")
    for part in (*reversed(path.parents), path):
        try:
            entry = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            fail(f"仓库路径包含链接或目录联接：{part}")
    return path


def repository_root(value: Path | str) -> Path:
    root = local_path(value)
    if not root.is_dir() or not (root / ".git").exists():
        fail(f"需要本地 Git 工作树根目录：{root}")
    reported = Path(git(root, "rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n"))
    if reported != root:
        fail(f"需要 Git 工作树根目录：{root}")
    return root


class _MappingLoader(SafeLoader):
    def construct_mapping(self, node, deep=False):
        if isinstance(node, MappingNode):
            keys = [key.value for key, _ in node.value]
            if any(key.tag != "tag:yaml.org,2002:str" for key, _ in node.value) or len(keys) != len(set(keys)):
                fail("工作区配置包含重复或非法键")
        return super().construct_mapping(node, deep)


def service_id(value: str) -> str:
    if (not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value)
            or keyword.iskeyword(value)
            or (ntpath.isreserved(value) if hasattr(ntpath, "isreserved") else PureWindowsPath(value).is_reserved())):
        fail("服务标识需使用可移植的小写 Python 名称")
    return value


def config_document(raw: bytes) -> dict:
    try:
        value = load(raw.decode("utf-8"), Loader=_MappingLoader)
    except (UnicodeError, YAMLError, RecursionError) as exc:
        raise DevflowError("QA_WORKSPACE_INVALID", "工作区配置不是有效的 UTF-8 YAML", ExitCode.GATE_FAILED) from exc
    if not isinstance(value, dict):
        fail("工作区配置必须是 YAML 映射")
    return value


def config_mapping(project: Path, value: dict) -> dict[str, str]:
    # 版本以业务提交标识；旧映射含 branch 时明确拒绝，不静默忽略。
    if "branch" in value:
        fail("工作区映射含旧字段 branch，请按不兼容升级规则归档后重新初始化")
    if not isinstance(value.get("repositories"), list) or not value["repositories"]:
        fail("业务仓映射需定义非空的 repositories")
    if not isinstance(value.get("active_environment"), str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", value["active_environment"]):
        fail("工作区配置需定义有效的 active_environment")
    roots, spellings = {}, {}
    for entry in value["repositories"]:
        if (type(entry) is not dict or set(entry) != {"service_id", "path"}
                or not isinstance(entry["path"], str) or not entry["path"].strip()
                or entry["path"] != entry["path"].strip() or re.search(r'[:*?"<>|\x00-\x1f\x7f]', entry["path"])
                or Path(entry["path"]).is_absolute() or PureWindowsPath(entry["path"]).anchor):
            fail("业务仓记录需定义 service_id 和相对测试仓的 path")
        service = service_id(entry["service_id"])
        relative = Path(entry["path"].replace("\\", "/"))
        if any(part != ".." and (part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()) for part in relative.parts):
            fail(f"业务仓映射包含不可移植的路径：{service}")
        root = local_path(project / relative)
        if service in roots or root.is_relative_to(project) or project.is_relative_to(root):
            fail(f"服务标识重复或业务仓与测试仓路径重叠：{service}")
        spelling = unicodedata.normalize("NFC", str(root)).casefold()
        if spellings.setdefault(spelling, str(root)) != str(root):
            fail(f"业务仓映射包含大小写或 Unicode 歧义路径：{service}")
        roots[service] = str(root)
    if redact(roots) != roots:
        fail("业务仓映射路径必须可安全记录")
    return roots


def parse_mapping(project: Path, raw: bytes) -> dict[str, str]:
    return config_mapping(project, config_document(raw))


def repository_entries(project: Path, roots: dict[str, str]) -> list[dict[str, str]]:
    return [{"service_id": service, "path": Path(os.path.relpath(root, project)).as_posix()}
            for service, root in sorted(roots.items())]


def mapping_digest(project: Path, roots: dict[str, str]) -> str:
    """只覆盖规范化后的仓库映射；运行环境等其余字段不参与摘要。"""
    normalized = json.dumps({"repositories": repository_entries(project, roots)},
                            ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def legacy_mapping_present(project: Path) -> bool:
    return os.path.lexists(project / LEGACY_MAPPING_PATH)


def committed_file(project: Path, commit: str, relative: Path) -> bytes | None:
    name = relative.as_posix()
    row = git(project, "ls-tree", "-z", commit, "--", name)
    if not row:
        return None
    metadata, _, path = row.partition(b"\t")
    if not metadata.startswith((b"100644 blob ", b"100755 blob ")) or path != name.encode() + b"\0":
        fail(f"已提交的工作区配置必须是普通文件：{name}")
    return git(project, "cat-file", "blob", metadata.split()[2].decode("ascii"))


def _project_git_directory(project: Path) -> Path | None:
    marker = project / ".git"
    if marker.is_dir():
        return marker
    if marker.is_file():
        try:
            pointer = marker.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if not pointer.startswith("gitdir:"):
            return None
        directory = Path(pointer.split(":", 1)[1].strip())
        if not directory.is_absolute():
            directory = project / directory
        if not directory.is_dir():
            return None
        return directory
    return None


def _loose_commit(directory: Path, reference: str) -> str | None:
    try:
        commit = (directory / reference).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if not SHA.fullmatch(commit):
        return None
    try:
        with (directory / "objects" / commit[:2] / commit[2:]).open("rb") as stream:
            header = zlib.decompress(stream.read())
    except (OSError, zlib.error):
        return None
    if not header.startswith(b"commit "):
        return None
    return commit


def _workspace_head_from_files(project: Path) -> str | None:
    """普通工作树里直接读当前 HEAD 提交；detached 或打包引用回退到真实 Git。"""
    directory = _project_git_directory(project)
    if directory is None:
        return None
    try:
        head = (directory / "HEAD").read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return None
    if not head.startswith("ref: refs/heads/"):
        return None
    branch = head.removeprefix("ref: refs/heads/")
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", branch) or ".." in branch.split("/") or branch.startswith("/"):
        return None
    commit = _loose_commit(directory, f"refs/heads/{branch}")
    return commit


@dataclass(frozen=True)
class Workspace:
    commit: str
    repositories: dict[str, str]
    digest: str

    def binding(self) -> dict[str, str]:
        return {"commit": self.commit, "mapping_sha256": self.digest}


def load_workspace(project: Path, *, required: bool = True) -> Workspace | None:
    """仅消费测试仓当前提交中的映射，工作区文件仅用于提示先提交。"""
    project = local_path(project)
    pending = os.path.lexists(project / MAPPING_PATH)
    if not (project / ".git").exists():
        if not pending and legacy_mapping_present(project):
            fail("旧独立测试仓需要先执行 migration-preview")
        if required or pending:
            fail(f"独立 QA 项目需要一个 Git 仓库：{project}")
        return None
    repository_root(project)
    fast = _workspace_head_from_files(project)
    if fast is None:
        try:
            head = oid(project, "HEAD^{commit}")
        except DevflowError:
            if not pending and legacy_mapping_present(project):
                fail("旧独立测试仓需要先执行 migration-preview")
            if required or pending:
                fail(f"先提交 {MAPPING_PATH.as_posix()} 再生成")
            return None
    else:
        head = fast
    raw = committed_file(project, head, MAPPING_PATH)
    if raw is None:
        if legacy_mapping_present(project) or git(project, "ls-tree", "-z", head, "--", LEGACY_MAPPING_PATH.as_posix()):
            fail("旧独立测试仓需要先执行 migration-preview")
        if required or pending:
            fail(f"先提交 {MAPPING_PATH.as_posix()} 再生成")
        return None
    roots = parse_mapping(project, raw)
    # 测试仓可检出任意分支或 detached HEAD；只读取当前已提交的 HEAD 快照。
    return Workspace(head, roots, mapping_digest(project, roots))


def source_commit(workspace: Workspace, service: str, target: str | None = None) -> str:
    if service not in workspace.repositories:
        fail(f"已提交映射缺少服务：{service}")
    root = repository_root(workspace.repositories[service])
    try:
        if target is None:
            return oid(root, "HEAD^{commit}")
        if not isinstance(target, str) or not SHA.fullmatch(target):
            fail(f"服务 {service} 需要完整提交 SHA")
        if oid(root, f"{target}^{{commit}}") != target:
            fail(f"服务 {service} 的目标必须是提交对象：{target}")
        return target
    except DevflowError as exc:
        raise DevflowError("QA_WORKSPACE_INVALID", f"服务 {service} 的本地提交不可解析：{target or 'HEAD'}",
                           ExitCode.GATE_FAILED) from exc
