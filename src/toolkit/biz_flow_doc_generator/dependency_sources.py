"""Explicit, fixed dependency sources for biz-flow evidence (no dependency discovery)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path

from ..core.artifacts import state_root
from .evidence import canonical_source_fragment, canonical_source_hash
from .git import _git_env, _run, _run_raw, git_executable
from .paths import io_path, is_alias


MAX_SOURCES = 32
MAX_FILES = 20_000
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_INPUT_BYTES = 2 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_FIELDS = {"source_id", "identity", "version", "kind", "locator", "revision", "binding_refs"}
_PROOF_FIELDS = {"source_id", "evidence_id", "file", "line", "end_line", "content_hash", "declaration_id"}


def _fail(code: str):
    raise ValueError("DEPENDENCY_SOURCE_" + code)


def _alias(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (is_alias(path) or bool(getattr(info, "st_file_attributes", 0) & 0x400)
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1))


def _check_path(path: Path):
    if any(_alias(item) for item in (path, *path.parents)):
        _fail("PATH_UNSAFE")


def dependency_root(run_id: str) -> Path:
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("RUN_ID_INVALID")
    root = state_root() / "biz-flow" / run_id / "dependencies"
    _check_path(io_path(root))
    return root


def _relative(name: str) -> tuple[str, ...]:
    if not isinstance(name, str) or not name:
        _fail("PATH_UNSAFE")
    parts = tuple(name.split("/"))
    for part in parts:
        if (not part or part in {".", ".."} or part.casefold() == ".git"
                or part.endswith((".", " ")) or re.search(r'[<>:"\\|?*~\x00-\x1f\x7f\ufffd]', part)
                or re.fullmatch(r"(?:con|conin\$|conout\$|clock\$|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])",
                                part.split(".")[0].strip(), re.I)):
            _fail("PATH_UNSAFE")
    return parts


def _register_path(paths: dict, name: str, directory: bool = False):
    # 同一目录的不同大小写/Unicode 写法也会在实际文件系统发生别名冲突。
    parts = _relative(name)
    for index in range(1, len(parts) + 1):
        subpath = "/".join(parts[:index])
        key = unicodedata.normalize("NFC", subpath).casefold()
        final = index == len(parts)
        is_dir = not final or directory
        old = paths.get(key)
        if old and (old[:2] != (subpath, is_dir) or (final and old[2])):
            _fail("PATH_COLLISION")
        paths[key] = (subpath, is_dir, final or bool(old and old[2]))


def _string(value) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip() and not any(ord(c) < 32 for c in value)


def _proof_records(refs, allowed_sources):
    if not isinstance(refs, list) or not refs:
        _fail("UNBOUND")
    evidence_ids = set()
    for proof in refs:
        if not isinstance(proof, dict) or proof.keys() != _PROOF_FIELDS:
            _fail("PROOF_INVALID")
        if (not all(_string(proof[k]) for k in _PROOF_FIELDS - {"line", "end_line"})
                or not _SHA256.fullmatch(proof["content_hash"])
                or type(proof["line"]) is not int or type(proof["end_line"]) is not int
                or not 1 <= proof["line"] <= proof["end_line"]
                or proof["evidence_id"] in evidence_ids):
            _fail("PROOF_INVALID")
        evidence_ids.add(proof["evidence_id"])
        _relative(proof["file"])
        if proof["source_id"] not in allowed_sources:
            _fail("PROOF_OUT_OF_SCOPE")


def _records(bindings, *, frozen: bool):
    if not isinstance(bindings, list) or len(bindings) > MAX_SOURCES:
        _fail("INPUT_INVALID")
    ids = {"project"}
    preceding = {"project"}
    identities = set()
    for item in bindings:
        if not isinstance(item, dict):
            _fail("INPUT_INVALID")
        required = _FIELDS | ({"files"} if frozen else set())
        if not required <= item.keys() <= required | {"release_ref", "release_proofs"}:
            _fail("INPUT_INVALID")
        for key in ("source_id", "identity", "version", "kind", "locator", "revision"):
            if not _string(item[key]):
                _fail("INPUT_INVALID")
        sid = item["source_id"]
        if not _SOURCE_ID.fullmatch(sid) or sid.casefold() in ids:
            _fail("ID_INVALID")
        _relative(sid)
        ids.add(sid.casefold())
        key = (item["identity"], item["revision"])
        if key in identities:
            _fail("DUPLICATE_IDENTITY")
        identities.add(key)
        if item["kind"] == "git":
            if not _COMMIT.fullmatch(item["revision"]) or ("release_ref" in item and not _string(item["release_ref"])):
                _fail("REVISION_INVALID")
            if "release_proofs" in item:
                _proof_records(item["release_proofs"], {sid})
        elif item["kind"] == "archive":
            if not _SHA256.fullmatch(item["revision"]) or "release_ref" in item or "release_proofs" in item:
                _fail("REVISION_INVALID")
        else:
            _fail("KIND_INVALID")
        _proof_records(item["binding_refs"], preceding)
        if frozen:
            files = item["files"]
            if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
                _fail("FILES_INVALID")
            paths = {}
            for name, value in files.items():
                _register_path(paths, name)
                if not isinstance(value, str) or not _SHA256.fullmatch(value):
                    _fail("FILES_INVALID")
        preceding.add(sid)


def _locator(item: dict) -> Path:
    path = Path(item["locator"])
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\\\"):
        _fail("LOCATOR_UNSAFE")
    _check_path(io_path(path))
    if not (path.is_dir() if item["kind"] == "git" else path.is_file()):
        _fail("MATERIAL_UNAVAILABLE")
    return path


def _git_revision(root: Path, item: dict):
    revision, version = item["revision"], item["version"]
    if _run(root, "rev-parse", "--is-bare-repository") == "true":
        actual_root = Path(_run(root, "rev-parse", "--absolute-git-dir"))
    else:
        actual_root = Path(_run(root, "rev-parse", "--show-toplevel"))
    if actual_root.resolve() != root.resolve():
        _fail("LOCATOR_NOT_REPOSITORY_ROOT")
    if _run(root, "rev-parse", "--verify", revision + "^{commit}") != revision:
        _fail("REVISION_INVALID")
    reference = item.get("release_ref")
    if reference is None:
        if version != revision:
            _fail("VERSION_UNBOUND")
        return
    tag = reference.removeprefix("refs/tags/")
    if tag not in {version, "v" + version}:
        _fail("VERSION_UNBOUND")
    full_ref = "refs/tags/" + tag
    _run(root, "check-ref-format", full_ref)
    if _run(root, "rev-parse", "--verify", full_ref + "^{commit}") != revision:
        _fail("VERSION_UNBOUND")


def _git_tree(root: Path, revision: str, *paths: str) -> list[tuple[str, str, int]]:
    output = _run_raw(root, "ls-tree", "-r", "-l", "-z", "--full-tree", revision, "--", *paths)
    entries = []
    names = {}
    total = 0
    for record in output.split("\0"):
        if not record:
            continue
        metadata, name = record.split("\t", 1)
        mode, kind, oid, size = metadata.split()
        if mode not in {"100644", "100755"} or kind != "blob" or not _COMMIT.fullmatch(oid):
            _fail("PATH_UNSAFE")
        _register_path(names, name)
        size = int(size)
        total += size
        if not 0 <= size <= MAX_FILE_BYTES or total > MAX_TOTAL_BYTES or len(entries) >= MAX_FILES:
            _fail("SIZE_LIMIT")
        entries.append((name, oid, size))
    return entries


def _write_file(root: Path, name: str, content: bytes) -> str:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    # 独占新文件：即使底层文件系统另有别名规则，也不能覆盖已提取文件。
    with path.open("xb") as stream:
        stream.write(content)
    return hashlib.sha256(content).hexdigest()


def _git_blob_contents(locator: Path, entries):
    # 直接导出不可变树中的 blob，避免工作树、export-subst 和可变 info/attributes。
    with tempfile.TemporaryFile() as requests, tempfile.TemporaryFile() as output:
        requests.write("".join(oid + "\n" for _, oid, _ in entries).encode("ascii"))
        requests.seek(0)
        subprocess.run([git_executable(), "cat-file", "--batch"], cwd=locator, env=_git_env(), stdin=requests,
                       stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=120)
        output.seek(0)
        for name, oid, size in entries:
            header = f"{oid} blob {size}\n".encode("ascii")
            if output.read(len(header)) != header:
                _fail("MATERIAL_CHANGED")
            content = output.read(size)
            blob = hashlib.new("sha1" if len(oid) == 40 else "sha256")
            blob.update(f"blob {size}\0".encode("ascii"))
            blob.update(content)
            if len(content) != size or output.read(1) != b"\n" or blob.hexdigest() != oid:
                _fail("MATERIAL_CHANGED")
            yield name, content
        if output.read(1):
            _fail("MATERIAL_CHANGED")


def _git_files(locator: Path, item: dict, root: Path) -> dict:
    _git_revision(locator, item)
    entries = _git_tree(locator, item["revision"])
    return {name: _write_file(root, name, content) for name, content in _git_blob_contents(locator, entries)}


def _archive_files(locator: Path, item: dict, root: Path) -> dict:
    hashes, paths = {}, {}
    total = 0
    # 校验与解包使用同一份复制的字节，不会在两次打开原材料之间换包。
    with tempfile.TemporaryFile() as copied, locator.open("rb") as original:
        sha = hashlib.sha256()
        size = 0
        while chunk := original.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_TOTAL_BYTES:
                _fail("SIZE_LIMIT")
            sha.update(chunk)
            copied.write(chunk)
        if sha.hexdigest() != item["revision"]:
            _fail("REVISION_MISMATCH")
        copied.seek(0)
        # 在 ZipFile 分配全部中央目录对象之前限制其规模（包含 ZIP64 的真实目录大小）。
        directory_info = zipfile._EndRecData(copied)
        if (not directory_info or directory_info[zipfile._ECD_ENTRIES_TOTAL] > MAX_FILES
                or directory_info[zipfile._ECD_SIZE] > MAX_FILES * 512):
            _fail("SIZE_LIMIT")
        copied.seek(0)
        with zipfile.ZipFile(copied) as zipped:
            members = zipped.infolist()
            if len(members) > MAX_FILES:
                _fail("SIZE_LIMIT")
            for member in members:
                directory = member.is_dir()
                name = member.filename[:-1] if directory else member.filename
                mode = stat.S_IFMT(member.external_attr >> 16)
                if (member.orig_filename != member.filename or member.flag_bits & 1
                        or member.external_attr & 0x400
                        or mode not in {0, stat.S_IFDIR if directory else stat.S_IFREG}):
                    _fail("PATH_UNSAFE")
                _register_path(paths, name, directory)
                if directory:
                    if member.file_size:
                        _fail("ARCHIVE_INVALID")
                    continue
                total += member.file_size
                if member.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    _fail("SIZE_LIMIT")
                with zipped.open(member) as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                if len(content) != member.file_size or b"\0" in content:
                    _fail("ARCHIVE_NOT_TEXT")
                try:
                    content.decode("utf-8")
                except UnicodeError:
                    _fail("ARCHIVE_NOT_TEXT")
                hashes[name] = _write_file(root, name, content)
    return hashes


def _contains(fragment: str, value: str) -> bool:
    return re.search(r"(?<![\w.+/-])" + re.escape(value) + r"(?![\w.+/-])", fragment) is not None


def _verified_fragment(text, proof, prefix="PROOF_"):
    try:
        actual = canonical_source_hash(text, proof["line"], proof["end_line"])
        fragment = canonical_source_fragment(text, proof["line"], proof["end_line"])
    except ValueError:
        _fail(prefix + "RANGE_INVALID")
    if actual != proof["content_hash"]:
        _fail(prefix + "HASH_MISMATCH")
    return fragment


def _binding(item, project, commit, project_files, earlier):
    bound = False
    revision_bound = False
    for proof in item["binding_refs"]:
        relative, sid = proof["file"], proof["source_id"]
        if sid == "project":
            if relative not in project_files:
                _fail("PROOF_OUT_OF_SCOPE")
            entries = _git_tree(project, commit, ":(literal)" + relative)
            if len(entries) != 1 or entries[0][0] != relative:
                _fail("PROOF_OUT_OF_SCOPE")
            _, content = list(_git_blob_contents(project, entries))[0]
            text = content.decode("utf-8")
        elif sid in earlier and relative in earlier[sid][1]:
            text = (earlier[sid][0] / relative).read_text(encoding="utf-8")
        else:
            _fail("PROOF_OUT_OF_SCOPE")
        fragment = _verified_fragment(text, proof)
        if _contains(fragment, item["identity"]) and _contains(fragment, item["version"]):
            fixed_revision = _contains(fragment, item["revision"])
            # 归档本身没有可独立解析的发布标签，因此必须由固定主仓片段绑定全部三项。
            if item["kind"] == "git" or (sid == "project" and fixed_revision):
                bound = True
                revision_bound = revision_bound or fixed_revision
    if not bound:
        _fail("UNBOUND")
    return revision_bound


def _release_binding(item, root, files, *, required):
    refs = item.get("release_proofs", [])
    bound = False
    for proof in refs:
        relative = proof["file"]
        if relative not in files:
            _fail("RELEASE_PROOF_OUT_OF_SCOPE")
        text = (root / relative).read_text(encoding="utf-8")
        fragment = _verified_fragment(text, proof, "RELEASE_PROOF_")
        if _contains(fragment, item["identity"]) and _contains(fragment, item["version"]):
            bound = True
    # 标签可在无关仓中伪造；上游未锁提交时还需固定提交自身的发布元数据。
    if (required or refs) and not bound:
        _fail("RELEASE_UNBOUND")


def _materialize(bindings, root: Path, *, frozen: bool, project=None, commit=None, project_files=()):
    _records(bindings, frozen=frozen)
    if bindings and project is not None and (not isinstance(commit, str) or not _COMMIT.fullmatch(commit)):
        _fail("REVISION_INVALID")
    earlier = {}
    result = []
    seen = set()
    total = 0
    for item in bindings:
        try:
            revision_bound = False
            if project is not None:
                revision_bound = _binding(item, project, commit, project_files, earlier)
                if item["kind"] == "git" and not revision_bound and not item.get("release_proofs"):
                    _fail("RELEASE_UNBOUND")
            locator = _locator(item)
            key = (item["kind"], locator.resolve(), item["revision"])
            if key in seen:
                _fail("DUPLICATE_LOCATOR")
            seen.add(key)
            destination = root / item["source_id"]
            destination.mkdir()
            hashes = (_git_files(locator, item, destination) if item["kind"] == "git"
                      else _archive_files(locator, item, destination))
            if not hashes:
                _fail("FILES_EMPTY")
            if item["kind"] == "git":
                _release_binding(item, destination, hashes, required=project is not None and not revision_bound)
            total += sum((destination / name).stat().st_size for name in hashes)
            if total > MAX_TOTAL_BYTES:
                _fail("SIZE_LIMIT")
            if frozen and hashes != item["files"]:
                _fail("FILES_CHANGED")
            result.append({**item, "files": dict(sorted(hashes.items()))})
            earlier[item["source_id"]] = (destination, set(hashes))
        except (OSError, subprocess.SubprocessError, zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError,
                ValueError, EOFError, zlib.error) as exc:
            detail = str(exc) if str(exc).startswith("DEPENDENCY_SOURCE_") else "DEPENDENCY_SOURCE_MATERIAL_INVALID"
            raise ValueError(f"{detail}: {item['source_id']}") from exc
    return result, earlier


def _snapshot_entries(root: Path):
    # 遍历前检查符号链接、挂载点、其它重解析点及硬链接，不跟随别名。
    _check_path(root)
    if not root.is_dir():
        _fail("SNAPSHOT_CHANGED")
    stack = [root]
    directories = set()
    files = []
    while stack:
        directory = stack.pop()
        for path in directory.iterdir():
            if _alias(path):
                _fail("PATH_UNSAFE")
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                directories.add(path.relative_to(root).as_posix())
                stack.append(path)
            elif stat.S_ISREG(mode):
                files.append(path)
            else:
                _fail("PATH_UNSAFE")
    return files, directories


def _check_snapshot(root: Path, bindings):
    root = io_path(root)
    _check_path(root)
    if not root.is_dir() or {p.name for p in root.iterdir()} != {item["source_id"] for item in bindings}:
        _fail("SNAPSHOT_CHANGED")
    for item in bindings:
        directory = root / item["source_id"]
        if not directory.is_dir() or _alias(directory):
            _fail("PATH_UNSAFE")
        files, directories = _snapshot_entries(directory)
        actual = {p.relative_to(directory).as_posix(): p for p in files}
        expected_directories = {parent.as_posix() for name in item["files"] for parent in Path(name).parents
                                if parent != Path(".")}
        if set(actual) != set(item["files"]) or directories != expected_directories:
            _fail("SNAPSHOT_CHANGED")
        total = 0
        for relative, path in actual.items():
            _check_path(path)
            info = path.lstat()
            total += info.st_size
            if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES
                    or hashlib.sha256(path.read_bytes()).hexdigest() != item["files"][relative]):
                _fail("SNAPSHOT_CHANGED")


def _load_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            _fail("INPUT_INVALID")
        value[key] = item
    return value


def _prepare(project, commit, project_files, run_id, bindings, *, frozen, replace=False):
    root = io_path(dependency_root(run_id))
    root.parent.mkdir(parents=True, exist_ok=True)
    if root.exists():
        if not replace:
            _fail("SNAPSHOT_ALREADY_EXISTS")
        _snapshot_entries(root)
    with tempfile.TemporaryDirectory(prefix=".dependencies-", dir=root.parent) as directory:
        stage = io_path(Path(directory)) / "sources"
        stage.mkdir()
        records, _ = _materialize(bindings, stage, frozen=frozen, project=project, commit=commit,
                                  project_files=set(project_files))
        if root.exists():
            if not replace:
                _fail("SNAPSHOT_ALREADY_EXISTS")
            # 只有重新核验原始材料成功后，才能清理本次运行中损坏的专属快照。
            _snapshot_entries(root)
            shutil.rmtree(root)
        stage.rename(root)
    return records


def freeze_dependencies(project, commit, project_files, run_id, input_path=None) -> list[dict]:
    """验证显式绑定并冻结证据文件清单；原始材料从不修改。"""
    if input_path is None:
        return []
    try:
        path = io_path(Path(input_path).absolute())
        _check_path(path)
        if not path.is_file():
            _fail("INPUT_INVALID")
        with path.open("rb") as stream:
            content = stream.read(MAX_INPUT_BYTES + 1)
        if len(content) > MAX_INPUT_BYTES:
            _fail("SIZE_LIMIT")
        bindings = json.loads(content, object_pairs_hook=_load_object)
        _records(bindings, frozen=False)
        return _prepare(project, commit, project_files, run_id, bindings, frozen=False) if bindings else []
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("DEPENDENCY_SOURCE_INPUT_INVALID") from exc


def validate_dependencies(project, commit, project_files, run_id, bindings, *, snapshot_cleaned=False) -> list[str]:
    if bindings == []:
        return []
    try:
        with tempfile.TemporaryDirectory(prefix="devflow-dependencies-") as directory:
            _materialize(bindings, io_path(Path(directory)), frozen=True, project=project, commit=commit,
                         project_files=set(project_files))
        if not snapshot_cleaned or dependency_root(run_id).exists():
            _check_snapshot(dependency_root(run_id), bindings)
    except (OSError, ValueError, RuntimeError) as exc:
        detail = str(exc) if str(exc).startswith(("DEPENDENCY_SOURCE_", "RUN_ID_INVALID")) else "DEPENDENCY_SOURCE_INVALID"
        return [detail]
    return []


@contextmanager
def dependency_source_view(bindings, run_id, *, snapshot_cleaned=False):
    """由可信冻结清单重建临时取证视图，不读取 Agent 指定的路径或可写快照。"""
    if bindings == []:
        yield {}
        return
    with tempfile.TemporaryDirectory(prefix="devflow-dependencies-") as directory:
        _, views = _materialize(bindings, io_path(Path(directory)), frozen=True)
        if not snapshot_cleaned or dependency_root(run_id).exists():
            _check_snapshot(dependency_root(run_id), bindings)
        yield views


def restore_dependencies(project, commit, project_files, run_id, bindings):
    if bindings == []:
        return
    _prepare(project, commit, project_files, run_id, bindings, frozen=True, replace=True)


def clean_dependencies(run_id):
    root = io_path(dependency_root(run_id))
    if root.exists():
        _snapshot_entries(root)
        shutil.rmtree(root)
