"""本地提交快照、已验收设计、项目内输出封印。调用方在一次生成事务内持有项目锁。"""
from __future__ import annotations

import hashlib
import json
import ntpath
import os
import re
import stat
import subprocess
import tempfile
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from ..core import artifacts, qa_workspace
from ..core.errors import DevflowError, ExitCode
from ..core.redaction import redact

DOMAIN = "python-api"
_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_HASH = re.compile(r"[0-9a-f]{64}")
_RUN = re.compile(r"[0-9a-f]{32}")
_PROTECTED = {"api", "services", "tests", "contracts", "fixtures", "constraints", "scenarios", "execution"}
_PYTEST_FILES = {"pytest.ini", ".pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"}
_EXEC_SUFFIXES = {".py", ".pyw", ".pyc", ".pyd", ".so", ".sh", ".cmd", ".bat", ".ps1", ".exe", ".dll"}


def _fail(reason):
    raise DevflowError("GATE_FAILED", str(reason), ExitCode.GATE_FAILED)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _digest(value):
    return _hash(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _part(name):
    if (not name or name in {".", ".."} or name.endswith((".", " ")) or name.casefold() == ".git"
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or (ntpath.isreserved(name) if hasattr(ntpath, "isreserved") else PureWindowsPath(name).is_reserved())):
        _fail(f"unsafe path component: {name!r}")


def _relative(value):
    text = value.as_posix() if isinstance(value, Path) else str(value)
    for part in text.split("/"):
        _part(part)
    return Path(text)


def _absolute(value):
    path = Path(value).absolute()
    if ".." in path.parts or str(path).startswith(("\\\\", "//")):
        _fail(f"unsafe local path: {path}")
    for part in path.parts[1:]:
        _part(part)
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            _fail(f"symlink or reparse point: {item}")
    return path


def checked_path(project_root, path):
    """只返回授权根内且现有各层均非别名的路径。"""
    root = _absolute(project_root)
    target = _absolute(root / path)
    if not target.is_relative_to(root):
        _fail(f"path outside project: {target}")
    return target


def _regular(root, relative):
    path = checked_path(root, _relative(relative))
    if not path.is_file():
        _fail(f"required regular file missing: {relative}")
    return path


def version_path(project_root, qa_root):
    relative = Path(artifacts.VERSION_FILES[DOMAIN]).relative_to("qa")
    path = checked_path(project_root, checked_path(project_root, qa_root) / relative)
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            _fail("version lock must be a regular file with a single link")
    return path


def _git(root, *args, stdin=None, stdout=None, allow_missing=False):
    def run():
        return _run_git(root, *args, stdin=stdin, stdout=stdout, allow_missing=allow_missing)

    if stdin is None and stdout is None:
        return qa_workspace.cached_git_read(root, args, run)
    return run()


def _run_git(root, *args, stdin=None, stdout=None, allow_missing=False):
    # 禁止重定向仓库、替换对象及部分克隆的隐式拉取。
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_OPTIONAL_LOCKS="0")
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run([qa_workspace.git_executable(), "-c", "core.fsmonitor=false", *args], cwd=root, stdin=stdin or subprocess.DEVNULL,
                              stdout=stdout or out, stderr=err, env=env)
        if proc.returncode and not (allow_missing and proc.returncode == 1):
            _fail(f"local Git operation failed for {root} (exit {proc.returncode})")
        out.seek(0)
        return out.read()


def _oid(root, ref):
    value = _git(root, "rev-parse", "--verify", "--end-of-options", ref).decode("ascii").strip()
    if not _SHA.fullmatch(value):
        _fail("invalid Git object identifier")
    return value


def _diagnostics(root):
    # status 可能调用用户配置的 clean/process 过滤器，静态诊断关闭它们。
    filters = _git(root, "config", "--name-only", "--null", "--get-regexp", r"^filter\..*\.(clean|process|required)$", allow_missing=True)
    options = []
    for key in filters.decode("utf-8").split("\0"):
        if key:
            options.extend(["-c", key + ("=false" if key.endswith(".required") else "=")])
    data = _git(root, *options, "status", "--porcelain=v2", "--branch", "--no-renames", "--untracked-files=all", "-z")
    head = branch = None
    dirty = []
    for row in data.rstrip(b"\x00").split(b"\x00"):
        if row.startswith(b"# branch.oid "):
            head = row[13:].decode("ascii")
        elif row.startswith(b"# branch.head "):
            branch = row[14:].decode("utf-8")
        elif row.startswith((b"1 ", b"u ", b"? ")):
            fields = 8 if row[:1] == b"1" else 10 if row[:1] == b"u" else 1
            dirty.append(row.split(b" ", fields)[fields].decode("utf-8"))
        elif not row.startswith(b"# "):
            _fail("unrecognized Git status record")
    if not branch or not _SHA.fullmatch(head or ""):
        _fail("missing Git status branch or commit")
    return {"head": head, "branch": branch, "dirty": bool(dirty), "dirty_files": sorted(dirty)}


def _repository(root, commit):
    root = _absolute(root)
    if not isinstance(commit, str) or not re.fullmatch(r"HEAD|[0-9a-fA-F]{7,64}", commit):
        _fail("expected HEAD or a hexadecimal Git commit SHA")
    ref = commit if commit == "HEAD" else commit.lower()
    # ref 已由上方白名单校验，可安全地与两个 peeling 后缀一起批量解析。
    fields = _git(root, "rev-parse", "--show-toplevel", ref + "^{commit}", ref + "^{tree}")
    top, full, tree = fields.decode("ascii").splitlines()
    if not root.is_dir() or Path(top) != root:
        _fail("service source must name a local Git worktree root")
    if ref != "HEAD" and not full.startswith(ref):
        _fail("expected a commit, not a tag")
    if not _SHA.fullmatch(full) or not _SHA.fullmatch(tree):
        _fail("invalid Git object identifier")
    return {"root": str(root), "commit": full, "tree_digest": tree}


def _service(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", name):
        _fail("invalid service id")
    _part(name)
    return name


def _load(project, qa):
    value = artifacts.require_version_file(Path(project), DOMAIN, path=version_path(project, qa))
    repos = value.get("repositories")
    workspace = value.get("workspace")
    e2e = value.get("e2e")
    # 仅含 e2e 段的独立 E2E 项目允许 repositories 为空。
    if (value.get("schema_version") != 2 or type(repos) is not dict or (not repos and not workspace and not e2e)
            or (workspace is not None and (type(workspace) is not dict
                or not set(workspace) <= {"project", "commit", "mapping_sha256"}
                or not isinstance(workspace.get("project"), str) or not workspace["project"]
                or ("commit" in workspace and not _SHA.fullmatch(str(workspace.get("commit"))))
                or ("mapping_sha256" in workspace and not _HASH.fullmatch(str(workspace.get("mapping_sha256"))))))):
        _fail("invalid python-api version or repositories")
    for name, repo in repos.items():
        _service(name)
        if (not isinstance(repo, dict) or not isinstance(repo.get("root"), str) or not Path(repo["root"]).is_absolute()
                or not _SHA.fullmatch(str(repo.get("commit"))) or not _SHA.fullmatch(str(repo.get("tree_digest")))
                or "branch" in repo):
            _fail("invalid pinned repository record")
    if "seal" in value:
        seal = value["seal"]
        if (not isinstance(seal, dict) or not isinstance(seal.get("outputs"), dict)
                or not isinstance(seal.get("bindings"), dict) or not seal["bindings"]
                or seal.get("digest") != _digest({k: v for k, v in seal.items() if k != "digest"})):
            _fail("invalid or edited output seal")
    return value


def workspace(project, qa):
    """标识由独立测试仓映射管理的 QA 布局。"""
    return version_path(project, qa).is_file() and bool(_load(project, qa).get("workspace"))


def _store(project, qa, value):
    if redact(value) != value:
        _fail("version metadata contains sensitive names or values that cannot be persisted verbatim")
    return artifacts.write_version_file(Path(project), DOMAIN, value, path=version_path(project, qa))


def recovery_path(project):
    return checked_path(project, Path(project) / ".dsh-tmp/python-api-publish.json")


def _check_recovery(project):
    marker = recovery_path(project)
    if marker.exists():
        _fail(f"测试项目有未完成的批发布，请先按恢复记录核对文件和锁：{marker}")


@qa_workspace.cached_command
def init(project_root, qa_root, repositories: Mapping, *, force=False):
    """增补服务和固定提交；相同提交的重新登记不会改写诊断快照。"""
    _check_recovery(project_root)
    path = version_path(project_root, qa_root)
    if not isinstance(repositories, Mapping) or not repositories:
        _fail("at least one service repository is required")
    value = _load(project_root, qa_root) if path.exists() else {"schema_version": 2, "repositories": {}}
    previous = _digest(value)
    registered = value["repositories"]
    for name, spec in repositories.items():
        _service(name)
        if any(other.replace("-", "_").casefold() == name.replace("-", "_").casefold() and other != name for other in registered):
            _fail("service id collides with an already registered package path")
        if not isinstance(spec, Mapping) or not spec.get("root") or not spec.get("commit"):
            _fail("service root and Git SHA are required")
        pinned = _repository(spec["root"], spec["commit"])
        old = registered.get(name)
        if old and all(old[k] == v for k, v in pinned.items()):
            continue
        if old and "seal" in value and not force:
            _fail("sealed repository change requires explicit regeneration")
        observed = _diagnostics(Path(pinned["root"]))
        registered[name] = {**pinned, **{key: item for key, item in observed.items() if key != "branch"}}
    if previous != _digest(value):
        _store(project_root, qa_root, value)
    return _load(project_root, qa_root)


@qa_workspace.cached_command
def check(project_root, qa_root):
    _check_recovery(project_root)
    value = _load(project_root, qa_root)
    for repo in value["repositories"].values():
        pin = _repository(repo["root"], repo["commit"])
        if pin["tree_digest"] != repo["tree_digest"]:
            _fail("pinned Git tree changed")
    return value


def _changed_files(root, old_commit, new_commit):
    changed = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
                   old_commit, new_commit, "--").decode().rstrip("\0")
    return sorted(changed.split("\0")) if changed else []


@qa_workspace.cached_command
def version_check(project_root, qa_root):
    result = {}
    for name, repo in sorted(check(project_root, qa_root)["repositories"].items()):
        root = Path(repo["root"])
        current = _diagnostics(root)
        result[name] = {**current, "commit": repo["commit"], "tree_digest": repo["tree_digest"],
                        "changed_files": _changed_files(root, repo["commit"], current["head"]),
                        "outcome": "affected" if current["head"] != repo["commit"] else "dirty" if current["dirty"] else "unchanged"}
    return {"repositories": result}


def _entries(repo):
    data = _git(Path(repo["root"]), "ls-tree", "-rz", "--full-tree", repo["commit"])
    for row in data.split(b"\0"):
        if row:
            meta, name = row.split(b"\t", 1)
            mode, kind, oid = meta.split()
            if mode not in {b"100644", b"100755"} or kind != b"blob":
                _fail("fixed source tree contains a symlink, submodule or special file")
            yield _relative(name.decode()), oid


def _extract(repo, root):
    root.mkdir()
    entries = list(_entries(repo))
    # 直接批量读取 blob，以保留二进制内容及带 export-ignore/export-subst 属性的原始材料。
    with tempfile.TemporaryFile() as refs, tempfile.TemporaryFile() as blobs:
        for _, oid in entries:
            refs.write(oid + b"\n")
        refs.seek(0)
        _git(Path(repo["root"]), "cat-file", "--batch", stdin=refs, stdout=blobs)
        blobs.seek(0)
        for relative, oid in entries:
            header = blobs.readline().split()
            if len(header) != 3 or header[:2] != [oid, b"blob"] or not header[2].isdigit():
                _fail("invalid Git blob stream")
            size = int(header[2])
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                while size:
                    chunk = blobs.read(min(1024 * 1024, size))
                    if not chunk:
                        _fail("incomplete Git blob stream")
                    target.write(chunk)
                    size -= len(chunk)
            if blobs.read(1) != b"\n":
                _fail("incomplete Git blob stream")


def _accepted(repo, docs, *, run_id=None):
    """单仓非 workspace 上游：只读固定提交中的当前契约全仓验收。"""
    from . import biz_flow_single

    root = Path(repo["root"])
    if docs is not None and checked_path(root, docs) != checked_path(root, "docs/biz-flow"):
        _fail("biz-flow docs root must match the source repository")
    return biz_flow_single.read(repo, run_id=run_id)


def accepted_for(project, service, repo, *, workspace=False, run_id=None):
    if workspace:
        from ..biz_flow_doc_generator.workspace import read_accepted

        return read_accepted(Path(project), service, target=repo["commit"], run_id=run_id)
    if run_id is None:
        return _accepted(repo, None)
    return _accepted(repo, None, run_id=run_id)


@dataclass(frozen=True)
class Snapshot:
    root: Path
    docs_root: Path | None
    binding: dict
    module_map: dict | None

    def source_path(self, relative, *, role=None):
        path = _regular(self.root, relative)
        name = path.relative_to(self.root).as_posix()
        self.binding.setdefault("materials", {})[role or name] = {"relative_path": name, "sha256": _hash(path.read_bytes())}
        return path

    def document_path(self, relative):
        if self.docs_root is None:
            _fail("snapshot has no accepted design")
        return _regular(self.docs_root, relative)


@qa_workspace.cached_context
@contextmanager
def snapshot_context(project_root, qa_root, *, service, biz_flow_root=None, require_design=True, draft=False):
    value = check(project_root, qa_root)
    repo = value["repositories"].get(_service(service))
    if not repo:
        _fail("service repository not registered")
    with tempfile.TemporaryDirectory(prefix="devflow-python-api-snapshot-") as temp:
        root = Path(temp) / "source"
        _extract(repo, root)
        binding = {"service": service, "root": repo["root"], "commit": repo["commit"],
                   "tree_digest": repo["tree_digest"], "design": None}
        docs = mapping = None
        if require_design and not draft:
            workspace = value.get("workspace")
            if workspace:
                design, materials, mapping = accepted_for(workspace["project"], service, repo, workspace=True)
            else:
                design, materials, mapping = _accepted(repo, biz_flow_root)
            docs = Path(temp) / "design"
            for name, data in materials.items():
                path = docs / _relative(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            binding["design"] = design
        yield Snapshot(root, docs, binding, mapping)


def _walk(root, directory):
    for child in sorted(directory.iterdir()):
        child = checked_path(root, child)
        if child.is_dir():
            yield from _walk(root, child)
        else:
            yield child


def _outputs(qa):
    qa = _absolute(qa)
    ignored = version_path(qa, qa)
    hashes = {}
    if qa.exists() and not qa.is_dir():
        _fail("QA root is not a directory")
    for item in sorted(qa.iterdir()) if qa.exists() else []:
        protected = item.name.casefold() in _PROTECTED
        # 报告与操作员配置可变，但任何会被导入或执行的额外文件都需要检查。
        if item.name == ".git":
            continue
        if item.name == "custom":
            from .api_generation import _state

            for task in _state(qa).get("custom_tasks", {}).values():
                for name in task["files"]:
                    if not name.startswith("custom/"):
                        _fail("自定义任务登记含目录外工件")
                    path = checked_path(qa, _relative(name))
                    if path.is_file() and path.stat().st_nlink == 1:
                        hashes[name] = _hash(path.read_bytes())
            continue
        item = checked_path(qa, item)
        if protected and not item.is_dir():
            _fail(f"protected asset root is not a directory: {item.name}")
        files = _walk(qa, item) if item.is_dir() else [item]
        for path in files:
            if path == ignored:
                continue
            mode = path.lstat()
            if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1:
                _fail(f"unsafe non-regular or hard-linked QA asset: {path.name}")
            executable = path.suffix.lower() in _EXEC_SUFFIXES or (os.name != "nt" and mode.st_mode & 0o111)
            if protected or executable or path.name in _PYTEST_FILES:
                hashes[path.relative_to(qa).as_posix()] = _hash(path.read_bytes())
    return hashes


def _match_outputs(expected, actual):
    if expected != actual:
        changed = sorted(name for name in set(expected) | set(actual) if expected.get(name) != actual.get(name))
        _fail(f"unowned, changed or missing QA outputs: {', '.join(changed[:12])}")


@qa_workspace.cached_command
def check_outputs(project_root, qa_root, *, allow_unsealed=False, review_sources=(), skip_custom=False):
    value = _load(project_root, qa_root)
    seal = value.get("seal")
    if not seal and not allow_unsealed:
        _fail("accepted QA output seal is required")
    actual = _outputs(checked_path(project_root, qa_root))
    expected = seal["outputs"] if seal else {}
    if value.get("workspace") and (review_sources or skip_custom):
        # 已登记原件允许单独复核，受控执行前还要按任务验证数据和脚本。
        if not all(name.startswith("custom/") and name in actual for name in review_sources):
            _fail("待审核的自定义原件缺失或不在作用域内")
        expected = {**expected, **{name: actual[name] for name in review_sources}}
        if skip_custom:
            actual = {name: digest for name, digest in actual.items() if not name.startswith("custom/")}
            expected = {name: digest for name, digest in expected.items() if not name.startswith("custom/")}
    _match_outputs(expected, actual)
    return actual


def _material_bytes(repo, relative, *, optional=False):
    relative = _relative(relative).as_posix()
    root = Path(repo["root"])
    row = _git(root, "--literal-pathspecs", "ls-tree", "-z", repo["commit"], "--", relative)
    if optional and not row:
        return None
    if not row.startswith((b"100644 blob ", b"100755 blob ")) or row.split(b"\t", 1)[1] != relative.encode() + b"\0":
        _fail(f"fixed input must be a tracked regular file: {root} {repo['commit']} {relative}")
    return _git(root, "cat-file", "blob", row.split(b"\t", 1)[0].split()[2].decode())


def _material_digest(repo, relative):
    return _hash(_material_bytes(repo, relative))


def openapi_path(service):
    from ..core.qa_workspace import service_id

    return f"qa/openapi/{service_id(service)}/openapi.json"


def qa_openapi(project, qa_commit, service, source_commit, previous=None):
    """读取测试仓的 Git blob，协议字节相同时保留可达的原取材提交。"""
    path = openapi_path(service)
    try:
        payload = _material_bytes({"root": str(project), "commit": qa_commit}, path)
    except DevflowError as exc:
        raise DevflowError("QA_OPENAPI_MISSING", f"{service} 需要在 QA 仓提交完整的 {path}：{exc}",
                           ExitCode.GATE_FAILED) from exc
    return _qa_binding(project, qa_commit, source_commit, path, payload, previous), payload


def _qa_binding(project, qa_commit, source_commit, path, payload, previous):
    checksum = _hash(payload)
    if previous and previous["sha256"] == checksum and previous["qa_commit"] != qa_commit:
        prior = previous["qa_commit"]
        if _git(Path(project), "merge-base", prior, qa_commit, allow_missing=True).decode().strip() == prior:
            qa_commit = prior
    return {"path": path, "qa_commit": qa_commit, "source_commit": source_commit, "sha256": checksum}


def mock_policy_path(service):
    from ..core.qa_workspace import service_id

    return f"qa/configuration/mock-controls/{service_id(service)}.yaml"


def qa_mock_policy(project, qa_commit, service, source_commit, previous=None):
    """仅从 QA 提交取材，未提交的执行限制不能被静默忽略。"""
    import yaml
    from .e2e.document_gate import _UniqueLoader

    path = mock_policy_path(service)
    payload = _material_bytes({"root": str(project), "commit": qa_commit}, path, optional=True)
    local = checked_path(project, path)
    if payload is None and not local.exists():
        return None, None
    if (payload is None or not local.is_file() or local.stat().st_nlink != 1
            or local.read_bytes().replace(b"\r\n", b"\n") != payload.replace(b"\r\n", b"\n")):
        _fail(f"Mock 控制文件与 QA 提交不一致，请先提交或还原：{path}")
    try:
        raw = yaml.load(payload.decode("utf-8"), Loader=_UniqueLoader)
    except (UnicodeError, yaml.YAMLError, TypeError, ValueError, RecursionError):
        _fail(f"Mock 控制文件必须是无重复键的 UTF-8 YAML：{path}")
    if not isinstance(raw, dict):
        _fail(f"Mock 控制文件需要映射：{path}")
    return _qa_binding(project, qa_commit, source_commit, path, payload, previous), raw


def verify_mock_policy(project, qa_commit, service, binding):
    previous = binding.get("mock_policy")
    current, _ = qa_mock_policy(project, qa_commit, service, binding.get("commit"), previous)
    if current != previous:
        _fail(f"{service} 的 Mock 控制已变化，旧版 Mock 限制不再迁移；请在运行时之外归档旧资产后按新规范重新初始化并生成 API 测试")


def _check_qa_input(workspace, service, repo, record, path):
    if (not workspace or not workspace.get("project") or not isinstance(record, dict)
            or set(record) != {"path", "qa_commit", "source_commit", "sha256"}
            or record["path"] != path or record["source_commit"] != repo["commit"]
            or not isinstance(record["qa_commit"], str) or not _SHA.fullmatch(record["qa_commit"])
            or not isinstance(record["sha256"], str) or not _HASH.fullmatch(record["sha256"])):
        _fail(f"无效的 QA 取材绑定：{service} {path}")
    project = _absolute(workspace["project"])
    commit, workspace_commit = record["qa_commit"], workspace.get("commit")
    if (_oid(project, commit + "^{commit}") != commit or
            (commit != workspace_commit and _git(project, "merge-base", commit, workspace_commit).decode().strip() != commit)):
        _fail(f"取材提交不属于已绑定的 QA Git 历史：{service} {path}")
    _check_material({"root": str(project), "commit": commit},
                    {"relative_path": record["path"], "sha256": record["sha256"]})


def _check_material(repo, material):
    if not isinstance(material, dict) or not _HASH.fullmatch(str(material.get("sha256"))):
        _fail("invalid fixed material digest")
    relative = material.get("relative_path", "")
    if _material_digest(repo, relative) != material["sha256"]:
        _fail(f"fixed material digest mismatch: {relative}")


def _check_binding(repos, service, binding, *, require_design, workspace=None):
    if not isinstance(binding, dict) or service not in repos or binding.get("service") != service:
        _fail("service input binding missing")
    repo = repos[service]
    if any(binding.get(key) != repo[key] for key in ("root", "commit", "tree_digest")):
        _fail("service input pin changed after generation")
    design = binding.get("design")
    if design is not None:
        if not isinstance(design, dict) or not design.get("run_id"):
            _fail("invalid design binding")
        if workspace:
            current, _, _ = accepted_for(workspace["project"], service, repo, workspace=True, run_id=design["run_id"])
        else:
            current, _, _ = _accepted(repo, None, run_id=design["run_id"])
        if design != current:
            _fail("accepted business inputs changed after generation")
    elif require_design:
        _fail(f"accepted biz-flow design required for running service {service}")
    if "openapi" in binding:
        _check_qa_input(workspace, service, repo, binding["openapi"], openapi_path(service))
        if "openapi" in binding.get("materials", {}):
            _fail(f"OpenAPI 同时绑定测试仓和业务仓：{service}")
    if "mock_policy" in binding:
        _check_qa_input(workspace, service, repo, binding["mock_policy"], mock_policy_path(service))
    for material in binding.get("materials", {}).values():
        _check_material(repo, material)


def _scenario_key(repositories, scenario):
    if not isinstance(scenario, dict) or not isinstance(scenario.get("service_id"), str):
        _fail("scenario must bind a service and a tracked input")
    name = scenario["service_id"]
    repo = repositories.get(name)
    if not repo or scenario.get("commit") != repo["commit"] or scenario.get("root", repo["root"]) != repo["root"]:
        _fail("scenario source commit or root does not match registered service")
    _check_material(repo, scenario)
    return f"scenario:{name}:{_relative(scenario['relative_path']).as_posix()}"


def _service_owner(path):
    parts = path.casefold().split("/")
    for prefix in (("api",), ("services",), ("tests", "api"), ("contracts",), ("fixtures",), ("constraints",), ("execution", "services")):
        if tuple(parts[:len(prefix)]) == prefix and len(parts) > len(prefix) + 1:
            return parts[len(prefix)]
    return None


def _new_seal(outputs, bindings, **extra):
    value = {"outputs": outputs, "bindings": bindings, **extra}
    return {**value, "digest": _digest(value)}


def _seal_metadata(seal):
    return {key: value for key, value in seal.items() if key in {"stale_scenarios", "reviewed_scopes"}}


@qa_workspace.cached_command
def seal(project_root, qa_root, *, service=None, binding=None, scenario=None, staged_root, expected_outputs):
    """验证旧资产和已生成的完整候选目录，返回晋升后传给 write_seal 的令牌。"""
    value = check(project_root, qa_root)
    old = check_outputs(project_root, qa_root, allow_unsealed=True)
    _match_outputs(expected_outputs, old)
    qa = checked_path(project_root, qa_root)
    stage = checked_path(project_root, staged_root)
    if stage.is_relative_to(qa) or qa.is_relative_to(stage) or not stage.is_dir():
        _fail("stage must be a separate project directory")
    outputs = _outputs(stage)
    if not outputs:
        _fail("cannot seal an empty output set")
    repos = value["repositories"]
    bindings = value.get("seal", {}).get("bindings", {}).copy()
    selected = {}
    if service is not None:
        _check_binding(repos, service, binding, require_design=False, workspace=value.get("workspace"))
        selected[f"service:{service}"] = binding
    if scenario is not None:
        selected[_scenario_key(repos, scenario)] = {**scenario, "root": repos[scenario["service_id"]]["root"]}
    bindings.update(selected)
    if service is None and scenario is None:
        _fail("an input binding is required")
    for name in set(old) | set(outputs):
        if old.get(name) == outputs.get(name):
            continue
        owner = _service_owner(name)
        if owner and (service is None or owner != service.replace("-", "_").casefold()):
            _fail(f"output outside selected service scope: {name}")
        if name.casefold().startswith("scenarios/") and scenario is None:
            _fail(f"output lacks a selected scenario input: {name}")
    metadata = _seal_metadata(value.get("seal", {}))
    metadata.pop("reviewed_scopes", None)
    return {**value, "previous_version_sha256": _digest(value), "selected": sorted(selected),
            "seal": _new_seal(outputs, bindings, **metadata)}


@qa_workspace.cached_command
def write_seal(project_root, qa_root, payload):
    value = _load(project_root, qa_root)
    if payload.get("previous_version_sha256") != _digest(value):
        _fail("version changed during generation")
    proposed = payload["seal"]
    if proposed != _new_seal(proposed["outputs"], proposed["bindings"], **_seal_metadata(proposed)):
        _fail("invalid proposed seal")
    _match_outputs(proposed["outputs"], _outputs(checked_path(project_root, qa_root)))
    for key in payload["selected"]:
        binding = proposed["bindings"][key]
        if key.startswith("service:"):
            _check_binding(value["repositories"], key.removeprefix("service:"), binding, require_design=False,
                           workspace=value.get("workspace"))
        elif key != _scenario_key(value["repositories"], binding):
            _fail("invalid scenario identity in seal")
    return _store(project_root, qa_root, {**value, "seal": proposed})


@qa_workspace.cached_command
def verify(project_root, qa_root, *, service=None, scenario=None, require_design=True, skip_custom=False):
    """每次执行前检查完整资产集合、固定 Git 树、所选服务或场景的输入。"""
    value = check(project_root, qa_root)
    check_outputs(project_root, qa_root, skip_custom=skip_custom)
    repos = value["repositories"]
    bindings = value["seal"]["bindings"]
    if service is not None and f"service:{service}" not in bindings:
        _fail("selected service has no accepted output seal")
    if isinstance(scenario, dict):
        key = _scenario_key(repos, scenario)
        if bindings.get(key) != {**scenario, "root": repos[scenario["service_id"]]["root"]}:
            _fail("scenario input does not match the accepted seal")
    if scenario is not None and not any(k.startswith("scenario:") for k in bindings):
        _fail("no sealed scenario input")
    for key, binding in bindings.items():
        if key.startswith("service:"):
            name = key.removeprefix("service:")
            if name == service or service is None and scenario is None:
                _check_binding(repos, name, binding, require_design=require_design, workspace=value.get("workspace"))
        elif key.startswith("scenario:"):
            if (service is None or scenario is not None) and key not in value["seal"].get("stale_scenarios", {}).values():
                if key != _scenario_key(repos, binding):
                    _fail("invalid scenario identity in seal")
        else:
            _fail("unknown input binding")
    return value


@qa_workspace.cached_command
def reseal_collected(project_root, qa_root, *, run_id, package_hash):
    """仅接纳已收集回执中归属明确的文件变化，调用方持有项目锁。"""
    from .host import collected_outputs

    value = check(project_root, qa_root)
    previous = value.get("seal")
    if not previous:
        _fail("worker changes require a previously accepted output seal")
    qa = checked_path(project_root, qa_root)
    receipt = collected_outputs(qa, run_id, package_hash)
    if receipt.get("run_id") != run_id or receipt.get("package_hash") != package_hash:
        _fail("worker receipt identity mismatch")
    scopes = [_relative(name) for name in receipt["write_scopes"]]
    allowed = {"contracts", "services", "tests", "scenarios", "api", "custom"}
    if not scopes or any(len(scope.parts) < 2 or scope.parts[0] not in allowed for scope in scopes):
        _fail("invalid worker write scopes")
    def selected(name):
        return any(_relative(name).is_relative_to(scope) for scope in scopes)
    old, actual = previous["outputs"], _outputs(qa)
    _match_outputs(receipt["before"], {k: v for k, v in old.items() if selected(k)})
    _match_outputs(receipt["after"], {k: v for k, v in actual.items() if selected(k)})
    _match_outputs({k: v for k, v in old.items() if not selected(k)}, {k: v for k, v in actual.items() if not selected(k)})
    for key, binding in previous["bindings"].items():
        if key.startswith("service:"):
            _check_binding(value["repositories"], key.removeprefix("service:"), binding, require_design=False,
                           workspace=value.get("workspace"))
        elif key not in previous.get("stale_scenarios", {}).values() and key != _scenario_key(value["repositories"], binding):
            _fail("invalid scenario identity in seal")
    from .target_generation import candidate_metadata

    candidate = candidate_metadata(qa)
    if candidate:
        if not set(receipt["scopes"]) <= set(candidate["allowed_worker_scopes"]):
            _fail("worker 作用域不属于本次候选")
        if any(scope.startswith("scenario:") for scope in receipt["scopes"]):
            api_required = {scope for scope in candidate["worker_scopes"] if not scope.startswith(("scenario:", "custom:"))}
            if not api_required <= set(previous.get("reviewed_scopes", [])):
                _fail("E2E worker 合并前需完成本批 API worker 验收")
    api_scopes = [scope for scope in receipt["scopes"] if not scope.startswith(("scenario:", "custom:"))]
    indexes = {}
    from . import business
    if business.active(qa) and any(not scope.startswith("custom:") for scope in receipt["scopes"]):
        if not candidate:
            _fail("业务包修订仅允许在候选中合并")
        indexes = business.worker_indexes(qa, receipt["scopes"], reviews=receipt.get("reviews"))
        if indexes.keys() != business.INDEXES or not indexes.keys() <= old.keys():
            _fail("业务包修订只能更新已冻结的共享索引")
    elif api_scopes:
        from .api_review import worker_api_indexes

        indexes = worker_api_indexes(qa, api_scopes)
        permitted = {f"contracts/{name}.yaml" for name in ("coverage", "module-map", "generation-state", "qa-lock")}
        service_indexes = {f"contracts/{scope.split('/', 1)[0]}/coverage.yaml" for scope in api_scopes} if value.get("workspace") else set()
        if (indexes and (not permitted <= indexes.keys() or not indexes.keys() <= permitted | service_indexes)
                or not all(isinstance(data, bytes) for data in indexes.values())):
            _fail("coordinator indexes must match shared and selected service API indexes")
        if not permitted <= old.keys() or not indexes.keys() <= old.keys():
            _fail("coordinator cannot adopt unowned shared indexes")
    # 仅可替换原封印拥有的共享索引。版本文件最后原子提交，此前失败全部回滚。
    expected = {**actual, **{name: _hash(data) for name, data in indexes.items()}}
    with tempfile.TemporaryDirectory(prefix="devflow-indexes-", dir=qa.parent) as temporary:
        saved = []
        try:
            for number, (name, data) in enumerate(sorted(indexes.items())):
                path = _regular(qa, name)
                before = path.read_bytes()
                if _hash(before) != old[name]:
                    _fail("coordinator index was edited after collection")
                if before == data:
                    continue
                backup = Path(temporary) / f"{number}.old"
                replacement = Path(temporary) / f"{number}.new"
                backup.write_bytes(before)
                replacement.write_bytes(data)
                replacement.replace(path)
                saved.append((path, backup, expected[name]))
            _match_outputs(expected, _outputs(qa))
            if _load(project_root, qa_root) != value:
                _fail("version changed during worker collection")
            metadata = _seal_metadata(previous)
            if candidate:
                metadata["reviewed_scopes"] = sorted(set(metadata.get("reviewed_scopes", [])) | set(receipt["scopes"]))
            path = _store(project_root, qa_root, {**value, "seal": _new_seal(expected, previous["bindings"], **metadata)})
        except BaseException:
            for target, backup, generated_hash in reversed(saved):
                if target.is_file() and _hash(target.read_bytes()) == generated_hash:
                    backup.replace(target)
            raise
    return {"status": "merged", "run_id": run_id, "package_hash": package_hash, "scopes": receipt["scopes"],
            "artifact_path": str(path)}
