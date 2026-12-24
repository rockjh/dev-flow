"""单仓 biz-flow 验收的固定提交只读读取器。

与 QA workspace 的 `workspace.read_accepted` 保持同等的当前契约门禁，但只读取
业务仓库某个 Git 提交中的 `docs/biz-flow/` 与版本锁；绝不读取工作树或未跟踪文件。

术语：
- D：调用方 pin 的提交（`repo["commit"]`），应包含已验收文档与版本锁；
- S：版本锁 `source.git_commit` 与 manifest `source_commit`，是 biz-flow 分析的源码基线。
  S 可以是 D 本身，或 D 的祖先；S..D 只允许修改 `docs/biz-flow/` 下的路径。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from ..biz_flow_doc_generator import host, layout, workspace
from ..biz_flow_doc_generator.evidence import ADAPTER_VERSION, digest
from ..biz_flow_doc_generator.interactions import interaction_status
from ..biz_flow_doc_generator.validation import validate_entry_analysis
from ..core import artifacts
from ..core.errors import DevflowError, ExitCode
from ..core.schema import BIZ_FLOW_HANDOFF_SCHEMA, validate_schema
from . import baseline as base

OVERVIEW = workspace.OVERVIEW
_VERSION_PATH = "docs/biz-flow/biz-flow-doc-generator-version.json"
_DOCS_PREFIX = "docs/biz-flow/"


def _fail(message, code="BIZ_FLOW_UNACCEPTED"):
    raise DevflowError(code, message, ExitCode.GATE_FAILED)


def _bytes(repo, relative):
    """从固定提交的普通 blob 读取；缺失、别名或目录项一律拒绝。"""
    return base._material_bytes(repo, relative)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(data, what):
    try:
        value = json.loads(data)
    except (UnicodeError, ValueError) as exc:
        _fail(f"无效的 biz-flow {what}：{exc}", "BIZ_FLOW_CONFLICT")
    if not isinstance(value, dict):
        _fail(f"无效的 biz-flow {what}")
    return value


def _check_source(repo, source):
    """校验 S 为完整 40 位 SHA 且 S == D 或为 D 祖先；S..D 只允许 docs/biz-flow/ 变化。"""
    root = Path(repo["root"])
    commit = repo["commit"]
    if not isinstance(source, str) or not re.fullmatch(r"[0-9a-f]{40}", source):
        _fail("biz-flow 版本锁缺少完整的 40 位源码提交")
    if source == commit:
        return
    try:
        merged = base._git(root, "merge-base", source, commit).decode("ascii").strip()
    except (DevflowError, UnicodeError) as exc:
        _fail(f"biz-flow 源码提交无法与文档提交比较：{exc}")
    if merged != source:
        _fail("biz-flow 源码提交不是文档提交的祖先，验收不能绑定到当前快照")
    try:
        changed = base._changed_files(root, source, commit)
    except (DevflowError, UnicodeError) as exc:
        _fail(f"无法比较 biz-flow 源码提交与文档提交：{exc}")
    outside = [name for name in changed if not name.startswith(_DOCS_PREFIX)]
    if outside:
        _fail("biz-flow 源码提交到文档提交之间包含 docs/biz-flow 以外的变化：" + ", ".join(outside[:8]),
              "BIZ_FLOW_STALE")


def read(repo, *, run_id=None):
    """读取并完整复核单仓固定提交中的全仓 biz-flow 验收。

    返回 `(binding, materials, mapping)`，门禁强度与 workspace.read_accepted 相同；
    `materials` 的键是 `docs/biz-flow/` 下的相对文件名，值是固定提交的原始字节。
    """
    root = Path(repo["root"])
    try:
        raw = base._material_bytes(repo, _VERSION_PATH, optional=True)
    except DevflowError as exc:
        _fail(f"biz-flow 版本锁不可读取：{exc}")
    if raw is None:
        _fail(f"biz-flow 版本锁缺失：{_VERSION_PATH}", "BIZ_FLOW_MISSING")
    version = _json(raw, "版本锁")
    if "services" in version or "workspace" in version:
        _fail("单仓 biz-flow 只接受顶层 source 格式，不接受 QA 工作区服务级版本锁")
    if any(version.get(key) != expected for key, expected in artifacts.version_metadata("biz-flow").items()):
        _fail("biz-flow 版本锁的 skill、版本或 artifact_root 不匹配")
    source = version.get("source")
    if not isinstance(source, dict) or "git_commit" not in source:
        _fail("biz-flow 版本锁缺少 source.git_commit")
    source_commit = source["git_commit"]
    if source_commit is None:
        _fail("biz-flow 尚无全仓验收提交")
    _check_source(repo, source_commit)
    manifest = _manifest(repo, raw, source_commit, run_id=run_id)
    identifier = manifest["run_id"]
    hashes = manifest.get("document_hashes")
    if (not isinstance(hashes, dict) or not hashes
            or not all(isinstance(name, str) and workspace._document_name(name) for name in hashes)):
        _fail("biz-flow 文档摘要无效")
    materials = {}
    for name in hashes:
        if "/" in name or "\\" in name:
            _fail(f"biz-flow 文档名不安全：{name}")
        try:
            materials[name] = _bytes(repo, _DOCS_PREFIX + name)
        except DevflowError as exc:
            _fail(f"biz-flow 文档在固定提交中缺失或不是普通文件：{name}：{exc}")
    if {name: _sha(body) for name, body in materials.items()} != hashes:
        _fail("biz-flow 文档与全仓验收摘要不一致", "BIZ_FLOW_CONFLICT")
    _verify_manifest(manifest, hashes, materials)
    coverage = dict(Counter(interaction_status(value["analysis"]) for value in manifest["results"].values()))
    binding = {"run_id": identifier, "version_sha256": _sha(raw), "version_path": _VERSION_PATH,
               "verify_report_sha256": manifest["verification_report_hash"],
               "manifest": str(workspace.state_path(identifier)),
               "verify_report": str(workspace.state_path(identifier).with_suffix(".verify.json")),
               "verify_digest": manifest["verify_digest"], "mapping_hash": manifest["mapping_hash"],
               "sources_hash": manifest["sources_hash"], "interaction_coverage_summary": coverage,
               "document_hashes": hashes, "source_commit": source_commit,
               "source_root": str(root), "docs_root": "docs/biz-flow", "primary_docs_root": "docs/biz-flow"}
    return binding, materials, manifest["mapping"]


def _manifest(repo, version_bytes, source_commit, *, run_id=None):
    root = str(Path(repo["root"]))
    docs_root = str(Path(root) / "docs" / "biz-flow")
    state = artifacts.state_root() / "biz-flow"
    if run_id is not None and (not isinstance(run_id, str) or not workspace.RUN_ID.fullmatch(run_id)):
        _fail("无效的 biz-flow run id")
    candidates = [state / f"{run_id}.json"] if run_id else [
        path for path in state.glob("*.json") if workspace.RUN_ID.fullmatch(path.stem)]
    candidates = sorted((p for p in candidates if p.exists()), key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
    conflict = False
    conflict_code = None
    for path in candidates:
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            conflict = True
            conflict_code = "BIZ_FLOW_CONFLICT"
            continue
        if not isinstance(manifest, dict):
            continue
        if (manifest.get("status") != "accepted" or manifest.get("project_root") != root
                or manifest.get("docs_root") != docs_root
                or manifest.get("purpose") != "generate" or manifest.get("module_filter") is not None):
            conflict |= run_id is not None
            continue
        # 当前契约要求 accepted_version_hash 精确绑定 D 中锁字节摘要。
        if (manifest.get("run_id") != path.stem
                or manifest.get("accepted_version_hash") != _sha(version_bytes)
                or manifest.get("source_commit") != source_commit):
            conflict = True
            conflict_code = "BIZ_FLOW_CONFLICT"
            continue
        try:
            _validate_manifest(manifest)
        except DevflowError as exc:
            # 记录存在但旧契约/不完整属于未验收；材料摘要或 JSON 冲突属于 blocked。
            if exc.code == "BIZ_FLOW_CONFLICT":
                conflict = True
                conflict_code = "BIZ_FLOW_CONFLICT"
            continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        return manifest
    if conflict:
        _fail("缺少与固定提交、版本锁和当前契约一致的完整全仓 biz-flow 验收回执", conflict_code or "BIZ_FLOW_UNACCEPTED")
    _fail("缺少匹配的全仓已验收 biz-flow 状态、报告和模块摘要")


def source_commit_at(repo):
    """只读目标提交 T 的版本锁中的源码基线 S（用于诊断 stale 目标）。"""
    try:
        raw = _bytes(repo, _VERSION_PATH)
        version = _json(raw, "版本锁")
    except DevflowError:
        return None
    source = version.get("source") if isinstance(version, dict) else None
    value = source.get("git_commit") if isinstance(source, dict) else None
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value) else None


def _validate_manifest(manifest):
    if validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, manifest):
        _fail("biz-flow 验收清单不符合当前 schema")
    if manifest.get("workspace") is not None or manifest.get("services") is not None:
        _fail("单仓 biz-flow 只接受全仓验收，不接受 QA 工作区服务级清单")
    if (manifest.get("status") != "accepted" or manifest.get("purpose") != "generate"
            or manifest.get("module_filter") is not None or manifest["verification_runs"] < 2
            or manifest.get("errors") or manifest.get("adapter_version") != ADAPTER_VERSION
            or not manifest.get("snapshot_cleaned")):
        _fail("缺少当前契约的完整全仓 biz-flow 验收")
    if manifest["mapping_hash"] != digest(manifest["mapping"]):
        _fail("biz-flow 模块映射摘要不一致")
    modules = manifest["mapping"]["modules"]
    ids = {entry for module in modules for entry in module["entry_ids"]}
    if not ids or ids != set(manifest["results"]) or ids != set(manifest["entry_facts"]):
        _fail("biz-flow 验收入口范围不完整")
    hashes = manifest.get("document_hashes")
    if not isinstance(hashes, dict) or set(hashes) != {OVERVIEW, *(module["file"] for module in modules)}:
        _fail("biz-flow 验收缺少总览或模块文档摘要")
    if any(not isinstance(name, str) or "/" in name or "\\" in name or not workspace._document_name(name)
           for name in hashes):
        _fail("biz-flow 模块文档名不安全")
    _verify_manifest(manifest, hashes)


def _verify_manifest(manifest, hashes, materials=None):
    identifier = manifest["run_id"]
    path = workspace.state_path(identifier)
    report_path = path.with_suffix(".verify.json")
    if not report_path.exists():
        _fail("biz-flow 缺少本机验证报告", "BIZ_FLOW_UNACCEPTED")
    try:
        report = workspace.read_json(report_path)
    except DevflowError as exc:
        if exc.code == "BIZ_FLOW_CONFLICT":
            raise
        _fail(f"biz-flow 验证报告不可读取：{exc}")
    if report.get("report_version") != layout.REPORT_VERSION:
        _fail("biz-flow 验收缺少新版几何验证报告")
    if not layout.passed(report.get("layout")):
        _fail("biz-flow 几何验证报告缺失或未通过")
    gates = report.get("gates")
    expected = frozenset(workspace.LAYOUT_GATES)
    if (not isinstance(gates, list) or len(gates) != len(expected) or report.get("run_id") != identifier
            or report.get("errors") != []
            or any(not isinstance(gate, dict) or gate.get("executed") is not True or gate.get("passed") is not True
                   or gate.get("errors") != [] for gate in gates)
            or {gate.get("gate") for gate in gates} != expected):
        _fail("完整 biz-flow 验收要求六项检查实际执行且通过")
    report_hash = _sha(report_path.read_bytes())
    if (manifest.get("verification_report_hash") != report_hash
            or manifest.get("accepted_report_hash") != report_hash):
        _fail("biz-flow 验收回执报告摘要不一致", "BIZ_FLOW_CONFLICT")
    if manifest.get("verify_digest") != layout.verification_digest(manifest, report["layout"]):
        _fail("biz-flow 验收回执验证摘要不一致，请重新执行 verify", "BIZ_FLOW_CONFLICT")
    modules = manifest["mapping"]["modules"]
    if manifest.get("verify_digest") != layout.verification_digest(manifest, report.get("layout")):
        _fail("biz-flow 验收回执摘要与几何证据不一致", "BIZ_FLOW_CONFLICT")
    if materials is not None:
        analyses = {entry: value["analysis"] for entry, value in manifest["results"].items()}
        diagrams = []
        for module in modules:
            markdown = materials[module["file"]].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            diagrams.extend(layout.diagrams_in(module["file"], markdown, analyses))
        if not layout.covers(report["layout"], diagrams):
            _fail("biz-flow 几何报告未覆盖已发布文档及图形")
    submitted = {key: manifest[key] for key in host.SUBMISSION_FIELDS}
    package = path.with_suffix(".tasks.json")
    if not package.exists():
        _fail("biz-flow 缺少本机验收任务包", "BIZ_FLOW_UNACCEPTED")
    try:
        # 运行时读取 host 属性，测试夹具可替换宿主回执校验；生产路径不传 allow_fixture。
        if (host.validate_package(manifest) or host.validate_execution(manifest, submitted)
                or manifest.get("submission_hash") != digest(submitted)
                or host.validate_interaction_reviews(manifest, submitted)):
            _fail("biz-flow 任务包或执行回执失效")
        if any(value.get("kind") != "analysis" or validate_entry_analysis(value["analysis"],
                manifest["entry_facts"][entry], sources_hash=manifest["sources_hash"])
                for entry, value in manifest["results"].items()):
            _fail("biz-flow 可达交互取证或阅读图对账失效")
        if any(digest(value) != manifest.get("result_hashes", {}).get(key) for key, value in manifest["results"].items()):
            _fail("biz-flow 结果摘要不一致")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _fail(f"biz-flow 验收材料无效：{exc}")
