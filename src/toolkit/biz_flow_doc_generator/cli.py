"""CLI for source-backed biz-flow design documents."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from subprocess import SubprocessError
from collections import Counter
from contextlib import ExitStack
from contextvars import ContextVar
from pathlib import Path

from ..core import qa_workspace
from ..core.artifacts import ProjectDomainLock, require_version_file, write_json, write_version_file, state_root
from ..core.errors import DevflowError
from ..core.redaction import redact
from ..core.schema import (BIZ_FLOW_SCHEMA_VERSION, BIZ_FLOW_HANDOFF_SCHEMA, BIZ_FLOW_ENTRY_FACTS_SCHEMA,
                            BIZ_FLOW_CHANGE_REVIEW_SCHEMA, validate_schema)
from .discovery import scan, _EXCLUDED_DIRS_CASEFOLD, _config_excluded, _is_generated_doc_strict
from .supplement import rebuild_verified
from .documents import (write_discovery, write_entry_directory, readable_inventory, module_overview, registration_overview,
                        exclusion_categories, _split_entry_ids, _display, _is_chinese_module_filename, render_module,
                        confirmation_signature, confirmation_valid, validate_inventory, analysis_status_overview,
                        validate_registration_assessments)
from .evidence import ADAPTER_VERSION, canonical_source_hash, digest, group_gaps
from .git import changed_file_paths, changed_file_changes, committed_text, git_info, source_view
from .delegation import delegation_errors
from .models import EntryPoint, GitInfo, ScanResult
from .orchestration import FileWriteGuard
from .host import (PROTOCOL_VERSION, SUBMISSION_FIELDS, run_path, source_path, snapshot_sources, protected_hashes,
                    validate_package, validate_execution, validate_interaction_reviews, review_requires_reanalysis)
from .dependency_sources import freeze_dependencies, restore_dependencies, dependency_source_view, clean_dependencies
from .interactions import interaction_status
from .paths import io_path, is_alias, snapshot_cleanup_files, snapshot_files
from .validation import (validate_markdown_structure, validate_entry_analysis, validate_evidence_request,
                         validate_lifeline_labels, DOCUMENT_BODY_DIGEST_VERSION, document_body_digest, digest)
from . import layout, workspace


_SCOPE: ContextVar[workspace.Scope | None] = ContextVar("biz_flow_scope", default=None)
_PROTECTED_NAMES = {"prod", "prd", "live", "production"}


@qa_workspace.cached_command
def _locked(argv: list[str], action, *, init=False, publish=False, report_input_gates=False, clean=False, discover=False):
    if any(value in {"-h", "--help"} for value in argv):
        return action()
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    _project(parser)
    _target_args(parser)
    parser.add_argument("--run-id")
    parser.add_argument("--resume")
    args, _ = parser.parse_known_args(argv)

    def fail(error):
        if report_input_gates:
            print(json.dumps({"gates": _failed_input_report(error), "errors": [str(error)]}, ensure_ascii=False))
        print(f"ERROR: {error}", file=sys.stderr)
        return 8

    if clean and not args.service and "--project" not in argv and not any(arg.startswith("--project=") for arg in argv):
        return action()
    try:
        marker = args.project / ".git"
        configuration = (qa_workspace.load_workspace(args.project, required=False)
                         if args.service or marker.is_file() or (marker / "HEAD").is_file()
                         or os.path.lexists(args.project / qa_workspace.MAPPING_PATH)
                         or qa_workspace.legacy_mapping_present(args.project) else None)
        scope = None
        if args.service or configuration is not None:
            if not args.service:
                return fail("独立测试仓的 biz-flow 命令需要 --service <服务ID>")
            run = args.run_id or args.resume
            frozen = workspace.read_json(workspace.state_path(run)) if run else None
            target = args.commit
            # discover/init/clean 不继承旧记录；其余命令未传 --commit 且未指定运行或恢复时
            # 沿用最近一次 discover 冻结的目标，避免业务仓 HEAD 前进使在途候选失配。
            if target is None and not run and not (init or clean or discover):
                target = workspace.read_discovery_target(args.project, args.service, configuration)
            scope = workspace.resolve_scope(args.project, args.service, target=target,
                                            frozen=frozen, configuration=configuration)
            requested = args.docs_root
            if requested is not None and (".." in requested.parts or qa_workspace.local_path(scope.project / requested) != scope.docs()):
                return fail(f"biz-flow 文档根固定为 {scope.docs()}")
            project, docs_root = scope.project, scope.candidate
            if error := _write_scope_error(project, scope.docs()):
                return fail(error)
        else:
            project = args.project.resolve()
            docs_root = _docs_root(project, args.docs_root)
            if error := _write_scope_error(project, docs_root):
                return fail(error)
            if init and not (project / ".git").exists():
                return action()
            if not init and not clean and not docs_root.is_dir():
                return fail(f"biz-flow is not initialized: {docs_root}; run devflow biz-flow init --project {project}")
            if not init and not clean:
                require_version_file(project, "biz-flow")
        with ExitStack() as stack:
            if scope and (publish or init):
                stack.enter_context(ProjectDomainLock(project, qa_workspace.PUBLISH_DOMAIN))
            stack.enter_context(ProjectDomainLock(project, f"biz-flow:{scope.source}" if scope else "biz-flow"))
            if scope:
                scope.check_recovery()
                workspace.assert_candidate_safe(scope)
                if not init and not clean:
                    scope.lock_contents(allow_committed=True)
            token = _SCOPE.set(scope)
            try:
                return action()
            finally:
                try:
                    if not clean:
                        _remove_transient_artifacts(docs_root)
                finally:
                    _SCOPE.reset(token)
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, SubprocessError, DevflowError) as exc:
        return fail(exc)


def _paths(args):
    if (scope := _SCOPE.get()) is not None:
        return scope.source, scope.candidate
    project = args.project.resolve()
    return project, _docs_root(project, args.docs_root)


_OVERVIEW_GIT_VERSION = re.compile(r"^Git 版本：([0-9a-f]{40}|[0-9a-f]{64})$", re.M)


def _recorded_overview_target(docs_root: Path) -> str | None:
    """读取单仓总览记录的发现提交；总览缺失或格式不符时返回 None，由调用方回退当前 HEAD。"""
    try:
        text = (docs_root / "业务流程覆盖总览.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    match = _OVERVIEW_GIT_VERSION.search(text)
    return match.group(1) if match else None


def _target(args, *, recorded=True, docs_root=None):
    scope = _SCOPE.get()
    if scope is None:
        if args.commit:
            return args.commit
        if not recorded:
            return None
        if docs_root is None:
            docs_root = _docs_root(args.project.resolve(), args.docs_root)
        # 单仓模式的冻结基线记录在总览的 “Git 版本：<sha>” 行；仅显式 --commit 或
        # discover 本身才按当前 HEAD 重新确定目标。
        return _recorded_overview_target(docs_root)
    if args.commit and args.commit != scope.target:
        raise ValueError("TARGET_SCOPE_MISMATCH")
    return scope.target


def _match_run(project, docs_root, manifest):
    if (scope := _SCOPE.get()) is not None:
        workspace.verify_scope(scope, manifest)
    elif manifest.get("workspace") or manifest.get("project_root") != str(project) or manifest.get("docs_root") != str(docs_root):
        raise ValueError("PROJECT_SCOPE_MISMATCH")


def _layout_status(accepted):
    report = workspace.read_json(Path(accepted["verify_report"]))
    return "passed" if report.get("report_version") == layout.REPORT_VERSION else "not_run"


def _published(scope):
    try:
        return workspace.read_accepted(scope.project, scope.service, target=scope.target)[0]
    except DevflowError as exc:
        if exc.code not in {"BIZ_FLOW_MISSING", "BIZ_FLOW_UNACCEPTED", "BIZ_FLOW_STALE"}:
            raise
        return None


_REVIEW_DISPOSITIONS = ("doc_updated", "doc_unchanged", "not_business_change")


def _change_review_summary(accepted):
    """已验收运行的变更核对摘要：只读取已落盘的核对记录，不扫描、不对比、不推断。

    记录缺失、损坏或结构不符时按“旧运行无核对记录”处理，绝不输出暗示“变更已核对”的内容；
    任何读取失败都不能影响 up_to_date 早退。
    """
    def empty(status):
        return {"baseline_commit": None, "baseline_kind": "unavailable", "changed_file_count": None,
                "reviewed_item_count": None, "reviewed_run_id": accepted["run_id"], "review_status": status,
                "disposition_counts": dict.fromkeys(_REVIEW_DISPOSITIONS, 0), "review_path": None}

    try:
        # 运行清单是权威来源：其中没有 change_review 字段的运行不做核对记录，不回退到其他位置推断。
        manifest = _read_json(workspace.state_path(accepted["run_id"]))
        dispositions = manifest.get("change_review")
        if not isinstance(dispositions, list):
            return empty("legacy_run_without_review")
        # 核对记录与运行清单同目录：由清单路径推导，保证两者始终来自同一状态根。
        path = workspace.state_path(accepted["run_id"]).with_name(f"{accepted['run_id']}.review.json")
        review = _read_json(path)
        changed = review.get("changed_files")
        if (not review or not isinstance(review.get("target_commit"), str) or not isinstance(changed, list)
                or review.get("baseline_kind") not in {"accepted", "previous_accepted", "unavailable"}
                or not (review.get("baseline_commit") is None or isinstance(review["baseline_commit"], str))):
            return empty("legacy_run_without_review")
        if review["target_commit"] != accepted["source_commit"]:
            # 核对记录与这次验收不对应：同样不展示任何计数，避免被误读为本次验收的核对结论。
            return empty("review_target_mismatch")
        counts = dict.fromkeys(_REVIEW_DISPOSITIONS, 0)
        for item in dispositions:
            if isinstance(item, dict) and item.get("disposition") in counts:
                counts[item["disposition"]] += 1
        return redact({"baseline_commit": review["baseline_commit"], "baseline_kind": review["baseline_kind"],
                       "changed_file_count": len(changed), "reviewed_item_count": len(dispositions),
                       "reviewed_run_id": accepted["run_id"], "review_status": "reviewed",
                       "disposition_counts": counts, "review_path": str(path)})
    except Exception:
        # 摘要只是附加信息：任何读取失败都退化为“没有记录”，不影响早退的退出码。
        return empty("legacy_run_without_review")


def _write_scope_error(project: Path, docs_root: Path) -> str | None:
    """Refuse document writes in names conventionally reserved for production."""
    path_parts = {part.casefold() for part in (*project.resolve().parts, *docs_root.resolve().parts)}
    if path_parts & _PROTECTED_NAMES:
        return "biz-flow writes are blocked for protected production paths"
    for name in ("DEVFLOW_ENV", "APP_ENV", "DEPLOY_ENV", "RUNTIME_ENV", "ENVIRONMENT"):
        if os.environ.get(name, "").strip().casefold() in _PROTECTED_NAMES:
            return f"biz-flow writes are blocked for protected environment {name}"
    if os.environ.get("DEVFLOW_PROTECTED", "").strip().casefold() in {"1", "true", "yes", "on"}:
        return "biz-flow writes are blocked by DEVFLOW_PROTECTED"
    return None


def _markdown_snapshot(docs_root: Path) -> dict[str, bytes]:
    return {
        path.name: path.read_bytes()
        for path in docs_root.glob("*.md")
        if path.is_file()
    }


def _restore_markdown_snapshot(docs_root: Path, snapshot: dict[str, bytes]) -> None:
    for path in docs_root.glob("*.md"):
        if path.name not in snapshot:
            path.unlink(missing_ok=True)
    for name, content in snapshot.items():
        temporary = docs_root / f".{name}.restore.tmp"
        temporary.write_bytes(content)
        temporary.replace(docs_root / name)


def _project(parser: argparse.ArgumentParser) -> None:
    parser.allow_abbrev = False
    parser.add_argument("--project", type=Path, default=Path("."))
    parser.add_argument("--service")
    parser.add_argument("--docs-root", type=Path)


def _target_args(parser):
    parser.add_argument("--commit")


def _docs_root(project: Path, value: Path | None) -> Path:
    project = project.resolve()
    for path in (project / "docs", project / "docs" / "biz-flow"):
        if path.is_symlink() or hasattr(path, "is_junction") and path.is_junction():
            raise ValueError(f"DOCS_PATH_UNSAFE: business asset directories cannot be aliases: {path}")
    canonical = (project / "docs" / "biz-flow").resolve()
    if not canonical.is_relative_to(project):
        raise ValueError("DOCS_PATH_UNSAFE: business assets must stay inside the project")
    value = value or Path("docs/biz-flow")
    requested = (value if value.is_absolute() else project / value).resolve()
    if requested != canonical:
        raise ValueError(f"biz-flow docs root is fixed at {canonical}")
    return canonical


def init_command(argv: list[str]) -> int:
    return _locked(argv, lambda: _init_command_unlocked(argv), init=True)


def _ignore_workspace_candidates(project: Path):
    ignore = qa_workspace.local_path(project / ".gitignore")
    previous = workspace.read_file(ignore) if os.path.lexists(ignore) else b""
    rule = b"/.dsh-tmp/biz-flow/"
    lines = previous.splitlines()
    if any(line in {rule, b".dsh-tmp/", b"/.dsh-tmp/"} for line in lines):
        return
    newline = b"\r\n" if b"\r\n" in previous else b"\n"
    separator = newline if previous and not previous.endswith(b"\n") else b""
    workspace._replace(ignore, previous + separator + rule + newline)


def _init_command_unlocked(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="devflow biz-flow init")
    _project(parser)
    args = parser.parse_args(argv)
    if (scope := _SCOPE.get()) is not None:
        if scope.version.exists():
            scope.lock_contents(allow_committed=True)
        _ignore_workspace_candidates(scope.project)
        if not scope.version.exists():
            write_version_file(scope.project, "biz-flow", {"services": {}, "published_run_id": None})
        print(json.dumps({"status": "initialized", "project": str(scope.project), "docs_root": str(scope.docs()),
                          "version_lock": str(scope.version), "artifact_path": str(scope.version)}, ensure_ascii=False))
        return 0
    root = args.project.resolve()
    if not (root / ".git").exists() and not (root / ".git").is_file():
        parser.error(f"git repository does not exist: {root}")
    docs_root = _docs_root(root, args.docs_root)
    if error := _write_scope_error(root, docs_root):
        print(f"ERROR: {error}", file=sys.stderr)
        return 8
    docs_root.mkdir(parents=True, exist_ok=True)
    lock = _version_lock_path(docs_root)
    if lock.exists():
        if _version_lock_error(lock):
            print(f"ERROR: unsupported biz-flow version lock: {lock}; archive the old project and run init again", file=sys.stderr)
            return 8
    else:
        write_version_file(root, "biz-flow", {"source": {"git_commit": None}})
    print(f"initialized biz-flow project={root} docs_root={docs_root}")
    return 0


_VERSION_LOCK_NAME = "biz-flow-doc-generator-version.json"


def _remove_transient_artifacts(docs_root: Path) -> None:
    """Remove only transient names owned by this workflow."""
    for name in ("biz-flow-discovery.json", "biz-flow-modules.json"):
        path = docs_root / name
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    for name in {"biz-flow-failures.log"}:
        try:
            (docs_root / name).unlink()
        except FileNotFoundError:
            pass


def _overview_confirmed(docs_root: Path) -> bool:
    for path in docs_root.glob("*.md"):
        if re.match(r"^\d+-", path.name):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if confirmation_valid(text):
            return True
    return False


def _overview_source_matches(docs_root: Path, result: ScanResult) -> bool:
    """重建瞬态映射之前核对持久清单，不能借重写绕过过期确认。"""
    path = docs_root / "业务流程覆盖总览.md"
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    fingerprint = re.search(r'<!-- devflow:source-fingerprint value="([^"]+)" -->', text)
    return bool(fingerprint and fingerprint.group(1) == result.source_fingerprint
                and f"Git 版本：{result.git.target}\n" in text)


def _confirm_overview(docs_root: Path) -> None:
    path = docs_root / "业务流程覆盖总览.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else "# 业务流程覆盖总览\n"
    text = re.sub(r"模块划分状态：[^\n]+", "模块划分状态：已确认", text, count=1)
    text = text.replace("请在生成前确认模块边界。确认后将本节改为 `模块划分状态：已确认`，或使用 CLI 的显式确认选项。", "确认人：CLI 显式确认")
    if "<!-- devflow:module-confirmed -->" not in text:
        text += "\n<!-- devflow:module-confirmed -->\n"
    text = re.sub(r'<!-- devflow:confirmation value="[^"]+" -->\n?', "", text)
    text = text.rstrip() + f'\n<!-- devflow:confirmation value="{confirmation_signature(text)}" -->\n'
    path.write_text(text, encoding="utf-8")




def _apply_overview_mapping(
    docs_root: Path,
    module_path: Path,
    result: ScanResult,
    *,
    allow_partition_change: bool = False,
) -> list[str]:
    """Apply user-edited Markdown module directives to the transient map."""
    overview = next((item for item in docs_root.glob("*.md") if not re.match(r"^\d+-", item.name)), None)
    if overview is None:
        return ["business-flow overview is missing"]
    text = overview.read_text(encoding="utf-8")
    directives = re.findall(r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="([^"]*)"\s*-->', text)
    if not directives:
        return ["overview contains no module directives"]
    document = _read_json(module_path)
    if not document:
        return ["transient module map is missing; rerun discovery"]
    candidates = list(result.all_entries or result.entries)
    by_id = {entry.entry_id: entry for entry in candidates}
    existing_exclusions = {
        str(item.get("candidate")) for item in document.get("exclusions", [])
        if isinstance(item, dict) and item.get("candidate")
    }
    exclusions = re.findall(r'<!--\s*devflow:exclude\s+id="([^"]+)"\s+reason="([^"]+)"\s+evidence="([^"]+)"\s*-->', text)
    exclude_markers = re.findall(r"<!--\s*devflow:exclude\b.*?-->", text)
    if len(exclusions) != len(exclude_markers):
        return ["invalid devflow:exclude syntax; use id=\"...\" reason=\"...\" evidence=\"file:line\""]
    excluded_ids = set()
    exclusion_values = []
    for entry_id, reason, evidence in exclusions:
        if entry_id not in by_id:
            return [f"exclusion references unknown entry {entry_id}"]
        if entry_id in excluded_ids:
            return [f"entry {entry_id} is excluded more than once"]
        source_file, separator, source_line = evidence.rpartition(":")
        if not separator or not source_file or not source_line.isdigit() or not (1 <= int(source_line) <= result.source_lines.get(source_file, 0)):
            return [f"exclusion {entry_id} evidence must be a valid scanned file:line: {evidence}"]
        if any(entry_id in _split_entry_ids(raw) for _, _, raw in directives):
            return [f"excluded entry {entry_id} must not also appear in a devflow:module directive"]
        excluded_ids.add(entry_id)
        candidate = by_id[entry_id]
        exclusion_values.append({
            "candidate": entry_id, "reason": reason, "evidence": [evidence],
            "module": candidate.module,
        })
    assigned: dict[str, str] = {}
    modules: list[dict[str, object]] = []
    for name, filename, raw_entries in directives:
        entry_ids = _split_entry_ids(raw_entries)
        if not entry_ids:
            return [f"module {name} has no entries"]
        for entry_id in entry_ids:
            if entry_id not in by_id:
                return [f"module {name} references unknown entry {entry_id}"]
            if entry_id in assigned:
                return [f"entry {entry_id} is assigned to multiple modules"]
            assigned[entry_id] = name
        modules.append({"name": name, "file": filename, "entry_ids": entry_ids})
    existing_signature = {
        (str(item.get("name")), str(item.get("file")), tuple(sorted(str(value) for value in item.get("entry_ids", []))))
        for item in document.get("modules", [])
        if isinstance(item, dict)
    }
    proposed_signature = {
        (str(item["name"]), str(item["file"]), tuple(sorted(str(value) for value in item["entry_ids"])))
        for item in modules
    }
    # A discovery-created map is only a proposal. The first explicit overview
    # confirmation is allowed to establish its user-owned partition; later
    # changes to an already confirmed partition must be reviewed again.
    if document.get("confirmed") is True and existing_signature != proposed_signature and not allow_partition_change:
        document["confirmed"] = False
        module_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        overview.write_text(overview.read_text(encoding="utf-8").replace("<!-- devflow:module-confirmed -->", ""), encoding="utf-8")
        return ["module partition changed; review the proposal and explicitly confirm it again"]
    missing = sorted(set(by_id) - set(assigned) - excluded_ids)
    if missing:
        return ["entries are not assigned to a module: " + ", ".join(missing)]
    template = {str(item.get("name")): item for item in document.get("modules", []) if isinstance(item, dict)}
    rebuilt = []
    for item in modules:
        old = dict(template.get(str(item["name"]), {}))
        old.update(item)
        old.setdefault("display_name", _display(str(item["name"])))
        old.setdefault("rationale", f"依据入口归属和源码调用关系确认模块边界：{item['name']}。")
        old.setdefault("responsibility", f"{old['display_name']}：处理已确认的业务入口。")
        rebuilt.append(old)
    document["modules"] = rebuilt
    document["exclusions"] = exclusion_values
    document["confirmed"] = True
    # 模块分类确认只确认入口归属，不提升行为草稿的审核状态。
    # 显式用户审核及代理审核原样保留，行为草稿由第二阶段重新分析。
    module_path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return []



def _version_lock_path(docs_root: Path) -> Path:
    return docs_root / _VERSION_LOCK_NAME




def _version_lock_error(path: Path) -> bool:
    try:
        value = require_version_file(path.parent.parent.parent, "biz-flow", path=path)
    except DevflowError:
        return True
    source = value.get("source")
    if not isinstance(source, dict) or "git_commit" not in source:
        return True
    commit = source.get("git_commit")
    return commit is not None and (not isinstance(commit, str) or not re.fullmatch(r"[0-9a-fA-F]{7,64}", commit))


def _write_recorded_commit(docs_root: Path, commit: str) -> None:
    write_version_file(docs_root.parent.parent, "biz-flow", {"source": {"git_commit": commit}})


def _read_json(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_manifest(path: Path) -> dict[str, object]:
    value = _read_json(path)
    if not value:
        raise ValueError(f"RUN_MANIFEST_UNAVAILABLE: {path}; choose a run listed by devflow biz-flow clean, or prepare a new run")
    if value.get("workspace") and value.get("run_id") != path.stem:
        raise ValueError("RUN_ID_MISMATCH")
    if value.get("protocol_version") != PROTOCOL_VERSION or value.get("schema_version") != int(BIZ_FLOW_SCHEMA_VERSION):
        raise ValueError(f"UNSUPPORTED_PROTOCOL_SCHEMA: {path}; requires protocol={PROTOCOL_VERSION}, schema={BIZ_FLOW_SCHEMA_VERSION}; prepare a new run, do not rewrite stored versions")
    errors = validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, value)
    if errors:
        raise ValueError("HANDOFF_INVALID: " + "; ".join(errors))
    if value["adapter_version"] != ADAPTER_VERSION:
        raise ValueError("ADAPTER_VERSION_CHANGED: prepare a new run, do not reuse old adapter evidence")
    return value








def discover_command(argv: list[str]) -> int:
    print("progress stage=discover", file=sys.stderr)
    return _locked(argv, lambda: _discover_command_unlocked(argv), discover=True)


def _conversation_overview(result: ScanResult, proposal: dict[str, object], docs_root: Path) -> str:
    """输出模块、跳过项和待复核分类；逐条证据保留在 Markdown。"""
    def clean(value: object) -> str:
        return str(redact(value)).replace("|", "\\|").replace("\n", " ")

    lines = ["业务模块总览", "", f"Git 版本：`{result.git.target}`；包含未提交变更：{'是' if result.git.includes_uncommitted else '否'}。", "", *module_overview(proposal)]
    lines.extend(["", *registration_overview(result)])
    exclusions = proposal.get("exclusions", [])
    lines.extend(["", "建议忽略项（仅排除独立入口身份，调用链仍保留）", "", "| 类别 | 数量 | 原因 |", "| --- | ---: | --- |"])
    for category, count, reason in exclusion_categories(exclusions):
        lines.append(f"| {category} | {count} | {reason} |")
    if not exclusions:
        lines.append("| 无 | 0 | 未发现建议忽略项。 |")
    categories = Counter()
    for finding in result.unresolved:
        if "unknown receiver" in finding:
            category = "调用接收者类型未解析"
        elif "multiple possible definitions" in finding:
            category = "调用声明存在多个候选"
        elif "handler for " in finding or "registered business entry" in finding:
            category = "入口注册与处理器待核对"
        elif "identifier is not statically resolvable" in finding:
            category = "触发标识待核对"
        else:
            category = "其他源码证据待核对"
        categories[category] += 1
    lines.extend(["", "待源码复核", "", "| 不确定项类别 | 数量 | 处理方式 |", "| --- | ---: | --- |"])
    for category, count in sorted(categories.items()):
        lines.append(f"| {category} | {count} | CLI 只读入口代理核对源码并提交证据；无法证明时保留未决。 |")
    if not categories:
        lines.append("| 无 | 0 | 未发现静态待复核记录。 |")
    lines.extend(["", f"待源码复核：{len(result.unresolved)} 项静态未解析记录，不需要用户逐条解答。",
                  "第一阶段只核对入口注册、业务归属和完整性，不分析业务调用链。确认分类后运行 prepare，再由宿主会话选择原生子代理或明确授权串行分析，随后 collect、check 和 verify。",
                  "完整入口、忽略项明细和逐条待复核证据保留在总览 Markdown；本次对话必须展示上述表格，不能仅回复文件链接。",
                  "", f"总览文件：{docs_root / '业务流程覆盖总览.md'}"])
    return "\n".join(lines)


def _discover_command_unlocked(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="devflow biz-flow discover")
    _project(parser)
    _target_args(parser)
    parser.add_argument("--refresh", action="store_true", help="为当前服务准备同提交修订候选")
    args = parser.parse_args(argv)
    project, docs_root = _paths(args)
    scope = _SCOPE.get()
    if args.refresh and (not scope or not any(arg == "--project" or arg.startswith("--project=") for arg in argv)):
        parser.error("--refresh 需要显式指定 --project 和 --service")
    if scope:
        if args.refresh and scope.candidate_record.exists():
            workspace.record_discovery(scope)
            print(json.dumps({"status": "candidate_exists", "stage": "entries",
                              "artifact_path": str(docs_root / workspace.OVERVIEW)}, ensure_ascii=False))
            return 0
        if not args.refresh and not scope.candidate_record.exists() and (accepted := _published(scope)):
            workspace.record_discovery(scope)
            print(json.dumps({**accepted, "status": "up_to_date", "stage": "entries",
                              "mermaid_layout": _layout_status(accepted),
                              "change_review_summary": _change_review_summary(accepted)}, ensure_ascii=False))
            return 0
        workspace.seed_candidate(scope)
    if error := _write_scope_error(project if not scope else scope.project, docs_root):
        print(f"ERROR: {error}", file=sys.stderr)
        return 8
    try:
        result = scan(project, _target(args, recorded=False), entry_only=True)
    except Exception as exc:
        print(f"ERROR: biz-flow entry scan failed: {exc}", file=sys.stderr)
        return 8
    discovery_path, module_map_path = write_discovery(result, docs_root)
    proposal = _read_json(module_map_path) or {}
    directory_errors = write_entry_directory(result, docs_root, proposal)
    if scope:
        workspace.record_discovery(scope)
    print(_conversation_overview(result, proposal, docs_root))
    _remove_transient_artifacts(docs_root)
    print(
        f"discovered entries={len(result.entries)} unresolved={len(result.unresolved)} "
        f"overview={docs_root / '业务流程覆盖总览.md'} status=pending-confirmation stage=entries modules={len(proposal.get('modules', []))}"
    )
    if scope:
        print(json.dumps({"status": "pending-confirmation", "stage": "entries", "source_commit": scope.target,
                          "artifact_path": str(docs_root / workspace.OVERVIEW), "docs_root": str(scope.docs()),
                          "services": list(scope.services)}, ensure_ascii=False))
    else:
        print(json.dumps({"status": "pending-confirmation", "stage": "entries", "source_commit": result.git.target,
                          "artifact_path": str(docs_root / workspace.OVERVIEW), "docs_root": str(docs_root)},
                         ensure_ascii=False))
    for error in directory_errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 8 if directory_errors or result.unresolved else 0


def _check_entry_directory(project: Path, docs_root: Path, target: str | None) -> int:
    """第一阶段独立验收，不要求代理、时序图或已推进的版本基线。"""
    result = scan(project, target, entry_only=True)
    overview = docs_root / "业务流程覆盖总览.md"
    if not overview.is_file():
        print("ERROR: business entry overview is missing", file=sys.stderr)
        return 1
    text = overview.read_text(encoding="utf-8")
    # entries 阶段建立入口目录并暴露注册候选；项目级覆盖缺口由 full-scope
    # check/verify/accept 阻断，模块级交付仍可先行，随后必须补齐复核。
    registration_result = validate_registration_assessments(result, text, require_complete=False)
    result = registration_result["scan"]
    errors = list(result.unresolved) + [error for error in registration_result["errors"]
                                       if not error.startswith(("REGISTRATION_ASSESSMENT_MISSING:",
                                                                "REGISTRATION_COVERAGE_UNRESOLVED"))]
    for registration in result.registration_audit:
        if registration["status"] not in {"business", "excluded"} and registration not in result.coverage_gaps:
            errors.append(f"注册候选尚未完成处理：{registration['file']}:{registration['line']}")
    fingerprint = re.search(r'<!-- devflow:source-fingerprint value="([^"]+)" -->', text)
    if not fingerprint or fingerprint.group(1) != result.source_fingerprint:
        errors.append("入口目录源码指纹已失效，请重新 discover")
    directives = re.findall(r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="([^"]*)"\s*-->', text)
    candidates = {entry.entry_id: entry for entry in result.entries}
    exclusions = re.findall(r'<!--\s*devflow:exclude\s+id="([^"]+)"\s+reason="([^"]+)"\s+evidence="([^"]+)"\s*-->', text)
    if len(exclusions) != len(re.findall(r"<!--\s*devflow:exclude\b.*?-->", text)):
        errors.append("排除指令格式不完整，必须包含原因和注册证据")
    excluded = {entry_id for entry_id, _, _ in exclusions}
    if len(excluded) != len(exclusions):
        errors.append("存在重复排除记录")
    for entry_id, reason, evidence in exclusions:
        file, separator, line = evidence.rpartition(":")
        if not reason.strip() or entry_id not in candidates or not separator or not line.isdigit() or not (1 <= int(line) <= result.source_lines.get(file, 0)):
            errors.append(f"排除记录没有有效源码证据：{entry_id}")
    assigned = []
    try:
        metadata = {item["name"]: item for raw in re.findall(r"<!-- devflow:module-meta (.+?) -->", text)
                    for item in [json.loads(raw)]}
    except (ValueError, KeyError, TypeError):
        metadata = {}
        errors.append("总览模块元数据格式无效")
    modules = []
    for name, filename, raw in directives:
        ids = _split_entry_ids(raw)
        assigned.extend(ids)
        module = metadata.get(name)
        if not module or module.get("file") != filename or set(module.get("entry_ids", [])) != set(ids):
            errors.append(f"总览模块元数据与归属不一致：{name}")
        else:
            modules.append(module)
        if not ids:
            errors.append(f"模块入口清单为空：{name}")
        if not _is_chinese_module_filename(filename):
            errors.append(f"模块文件名不合法：{filename}")
            continue
        path = docs_root / filename
        if not path.is_file():
            errors.append(f"模块清单缺失：{filename}")
            continue
        module_text = path.read_text(encoding="utf-8")
        if f"<!-- biz-flow-module: {name} -->" not in module_text:
            errors.append(f"模块文件所有权与总览不一致：{filename}")
        if "<!-- devflow:entry-directory -->" in module_text:
            errors.append(f"业务范围及入口清单应集中在总览：{filename}")
    if len(modules) == len(directives):
        errors.extend(validate_inventory(result, text, {"modules": modules, "exclusions": [
            {"candidate": entry_id, "reason": reason, "evidence": [proof]}
            for entry_id, reason, proof in exclusions]}))
    if len(assigned) != len(set(assigned)):
        errors.append("业务入口存在多个模块所有者")
    if set(assigned) != set(candidates) - excluded or excluded - set(candidates):
        errors.append("业务入口目录没有完整对账")
    for entry_id in set(assigned) & set(candidates):
        entry = candidates[entry_id]
        if not entry.business_name or entry.business_name == "待确认" or not entry.source_evidence:
            errors.append(f"入口业务名称或注册证据缺失：{entry_id}")
    print(json.dumps({"stage": "entries", "git_commit": result.git.target,
                      "workspace_dirty": result.git.dirty, "module_count": len(directives),
                      "business_entry_count": len(set(assigned)), "excluded_count": len(excluded),
                      "coverage_complete": not result.coverage_gaps, "coverage_gaps": result.coverage_gaps,
                      "entry_reconciliation": not errors, "gates": _gate_report(errors),
                      "errors": errors}, ensure_ascii=False))
    return 1 if errors else 0


def _current_manifest(project):
    scope = _SCOPE.get()
    for path in sorted((state_root() / "biz-flow").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name) or is_alias(path):
            continue
        value = _read_json(path)
        if value.get("project_root") != str(project) or value.get("status") == "superseded":
            continue
        if scope and value.get("docs_root") != str(scope.candidate) or not scope and value.get("workspace"):
            continue
        return path, _read_manifest(path)
    raise ValueError("CURRENT_RUN_MISSING: run prepare/collect")


def _mapping_signature(mapping):
    return sorted((m["name"], m["file"], tuple(sorted(m["entry_ids"]))) for m in mapping["modules"])


def _validate_mapping_surface(docs_root, manifest):
    overview = (docs_root / "业务流程覆盖总览.md").read_text(encoding="utf-8")
    directives = re.findall(r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="([^"]*)"\s*-->', overview)
    signature = sorted((name, file, tuple(sorted(_split_entry_ids(raw)))) for name, file, raw in directives)
    if signature != _mapping_signature(manifest["mapping"]) or not confirmation_valid(overview):
        raise ValueError("MAPPING_CHANGED_AFTER_PREPARE")
    exclusions = re.findall(r'<!--\s*devflow:exclude\s+id="([^"]+)"\s+reason="([^"]+)"\s+evidence="([^"]+)"\s*-->', overview)
    if sorted(exclusions) != sorted((e["candidate"], e["reason"], e["evidence"][0]) for e in manifest["mapping"]["exclusions"]):
        raise ValueError("EXCLUSIONS_CHANGED_AFTER_PREPARE")
    marker = re.search(r"<!--\s*devflow:registration-assessments\s+(.+?)\s*-->", overview)
    try:
        assessments = json.loads(marker.group(1)) if marker else []
    except (TypeError, ValueError, json.JSONDecodeError):
        raise ValueError("REGISTRATION_ASSESSMENTS_CHANGED_AFTER_PREPARE")
    if digest(assessments) != digest(manifest["mapping"].get("registration_assessments", [])):
        raise ValueError("REGISTRATION_ASSESSMENTS_CHANGED_AFTER_PREPARE")


def _canonical(project, manifest, *, shallow=None):
    ids = {t["entry_id"] for t in manifest["tasks"]}
    if shallow is None:
        shallow = scan(project, manifest["source_commit"], entry_only=True)
    result = scan(project, manifest["source_commit"], entry_ids=ids)
    if shallow.source_fingerprint != result.source_fingerprint or result.source_fingerprint != manifest["source_fingerprint"]:
        raise ValueError(f"SOURCE_CHANGED_AFTER_PREPARE: SOURCE_FINGERPRINT_MISMATCH at target={manifest['source_commit']}; check committed exclude policy and .git/info/exclude, then discover/prepare again; checkout edits do not change this target")
    source_ids = {e.entry_id for e in shallow.entries}
    if not ids <= source_ids or {e.entry_id for e in result.entries} != ids:
        raise ValueError("ENTRY_SCOPE_MISMATCH")
    by_id = {e.entry_id: e for e in shallow.entries}
    for entry in result.entries:
        registered = by_id[entry.entry_id]
        if (entry.handler, entry.source_evidence) != (registered.handler, registered.source_evidence):
            raise ValueError("ENTRY_REGISTRATION_CHANGED")
    facts = rebuild_verified(result, manifest["verified_evidence"])
    if facts != manifest["entry_facts"]:
        raise ValueError("CANONICAL_FACTS_MISMATCH")
    if manifest["adapter_version"] != ADAPTER_VERSION:
        raise ValueError("ADAPTER_VERSION_CHANGED")
    return result, facts


def _validate_business_sources(result: ScanResult, analyses: dict, *, facts: dict | None = None,
                               manifest: dict | None = None) -> list[str]:
    """从固定主仓和已绑定的依赖材料复核，不读取工作区或提交者指定的路径。"""
    if not any((analysis or {}).get("business_flow") for analysis in analyses.values()):
        return []
    with ExitStack() as stack:
        root, _ = stack.enter_context(source_view(result.root, result.git.target, info=result.git, force_archive=True))
        dependencies = stack.enter_context(dependency_source_view(manifest["dependency_sources"], manifest["run_id"],
            snapshot_cleaned=manifest.get("snapshot_cleaned", False))) if manifest else {}
        return _validate_business_proofs(root, result.files, analyses, facts, dependencies=dependencies,
                                         strict=manifest is not None)


def _validate_business_proofs(root, files, analyses, facts, *, dependencies=None, strict=False):
    errors: list[str] = []
    roots = {"project": (root, {str(name).replace("\\", "/") for name in files}), **(dependencies or {})}
    cache: dict[tuple[str, str], str | None] = {}

    def committed(source_id: str, relative: str) -> str | None:
        key = (source_id, relative)
        if key not in cache:
            try:
                cache[key] = (roots[source_id][0] / relative).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                cache[key] = None
        return cache[key]

    for entry_id, analysis in analyses.items():
        flow = (analysis or {}).get("business_flow") or {}
        if not flow:
            continue
        proofs: dict[str, str] = {}
        frozen = {}
        for p in (facts or {}).get(entry_id, {}).get("sources", []):
            frozen.setdefault(p["evidence_id"], []).append({"source_id": "project", **p})
        for proof in flow.get("sources") or []:
            source_id = proof.get("source_id", "project")
            file = str(proof.get("file") or "").replace("\\", "/")
            if (strict and not proof.get("source_id")) or source_id not in roots:
                errors.append(f"ENTRY_SOURCE_INVALID {entry_id}: BUSINESS_SOURCE_IDENTITY_UNBOUND: {source_id}")
                continue
            if (not file or (strict and proof.get("file") != file) or file.startswith("/") or re.match(r"^[A-Za-z]:", file)
                    or ".." in Path(file).parts or file not in roots[source_id][1]):
                errors.append(f"BUSINESS_SOURCE_OUT_OF_SCOPE: {source_id}:{file}")
                continue
            if (proof.get("evidence_id") in frozen and {"source_id": "project", **proof} not in frozen[proof["evidence_id"]]):
                errors.append(f"ENTRY_SOURCE_INVALID {entry_id}: BUSINESS_SOURCE_FROZEN_ID_CONFLICT: {proof['evidence_id']}")
                continue
            text = committed(source_id, file)
            if text is None:
                errors.append(f"BUSINESS_SOURCE_OUT_OF_SCOPE: {file}")
                continue
            lines = text.splitlines()
            if not 1 <= proof["line"] <= proof["end_line"] <= len(lines):
                errors.append(f"BUSINESS_SOURCE_RANGE_INVALID: {file}")
                continue
            try:
                content = "\n".join(lines[proof["line"] - 1:proof["end_line"]])
                content_hash = canonical_source_hash(text, proof["line"], proof["end_line"])
            except (KeyError, TypeError, ValueError):
                errors.append(f"BUSINESS_SOURCE_RANGE_INVALID: {file}")
                continue
            if content_hash != proof["content_hash"]:
                errors.append(f"BUSINESS_SOURCE_HASH_MISMATCH: {file}:{proof['line']}")
                continue
            if proof.get("evidence_id"):
                proofs[proof["evidence_id"]] = content
        if facts is not None and entry_id in facts:
            errors.extend(f"ENTRY_SOURCE_INVALID {entry_id}: {error}"
                          for error in delegation_errors(flow, facts[entry_id], fragments=proofs))
        for lifeline in flow.get("lifelines") or []:
            name = str(lifeline.get("name") or "")
            if lifeline.get("kind") == "caller":
                # 外部发起方不是源码声明的组件；其身份来自入口触发方式。
                continue
            cited = [proofs[ref] for ref in lifeline.get("evidence_refs") or [] if ref in proofs]
            if name and not any(name in content for content in cited):
                errors.append(f"BUSINESS_LIFELINE_NAME_NOT_IN_SOURCE: {name}")
    errors.extend(validate_lifeline_labels(analyses))
    return sorted(set(errors))


def _change_review_errors(entry_id, analysis, task, manifest):
    """校验一个入口结果的变更核对记录（方案第 3 节门禁规则 1-4）。

    以任务包中冻结的核对项为准（经 task_hash -> package_hash -> 提交绑定保护）：
    - 关联到该入口的每个核对项必须恰好出现一次，缺失或重复都拒绝；
    - 不得出现未关联的核对项。唯一例外：范围外变化文件（undetermined_files）的核对项
      不属于任何任务，需要由入口结果给出处置，因此允许出现在任意入口的结果中；
    - doc_unchanged 与 not_business_change 必须引用该入口分析中的有效来源证明；
    - 入口直接可达的文件（relation=reachable）不能用 not_business_change 处置。
    返回不带入口前缀的错误列表；结构由 schema 校验，这里对畸形输入保持容忍。
    """
    review = (analysis or {}).get("change_review")
    if review is None:
        review = []
    if not isinstance(review, list):
        return ["CHANGE_REVIEW_INVALID: change_review 必须是数组"]
    frozen = {item["item_id"]: item for item in manifest.get("change_review_items") or []}
    undetermined = set(manifest.get("undetermined_files") or [])
    expected = {item["item_id"]: item for item in (task or {}).get("change_review_items") or []}
    # 范围外变化文件的核对项：不属于任何任务，允许由任意入口处置，但必须是清单中真实存在的核对项。
    shared_ids = {key for key, item in frozen.items() if item["file"] in undetermined}
    flow = (analysis or {}).get("business_flow") or {}
    known = {proof["evidence_id"] for proof in flow.get("sources") or []}
    known |= {proof["evidence_id"] for proof in manifest["entry_facts"][entry_id]["sources"]}
    errors, seen = [], {}
    for record in review:
        if not isinstance(record, dict):
            errors.append("CHANGE_REVIEW_INVALID: 核对记录必须是对象")
            continue
        item_id, disposition, evidence = record.get("item_id"), record.get("disposition"), record.get("evidence_ids")
        seen[item_id] = seen.get(item_id, 0) + 1
        if item_id not in expected and item_id not in shared_ids:
            # 既不关联该入口，也不是范围外变化文件的核对项：不得出现在该入口结果中。
            errors.append(f"CHANGE_REVIEW_ITEM_UNRELATED: {item_id}")
            continue
        if disposition in {"doc_unchanged", "not_business_change"}:
            # 只用文字说明不能通过：必须引用固定提交上的来源证明。
            if not evidence:
                errors.append(f"CHANGE_REVIEW_EVIDENCE_REQUIRED: {item_id}: 处置 {disposition} 必须引用来源证明")
            elif not set(evidence) <= known:
                errors.append(f"CHANGE_REVIEW_EVIDENCE_UNKNOWN: {item_id}: " + ",".join(sorted(set(evidence) - known)))
        # 入口直接可达的文件不能用"不是业务变更"处置。
        if disposition == "not_business_change" and expected.get(item_id, {}).get("relation") == "reachable":
            errors.append(f"CHANGE_REVIEW_NOT_BUSINESS_FORBIDDEN: {item_id}: 文件 {expected[item_id]['file']} 在该入口的可达集合中")
    for item_id in sorted(expected):
        if seen.get(item_id, 0) == 0:
            errors.append(f"CHANGE_REVIEW_ITEM_MISSING: {item_id}")
        elif seen[item_id] > 1:
            errors.append(f"CHANGE_REVIEW_ITEM_DUPLICATE: {item_id}")
    return errors


def _change_review_document_errors(entry_id, analysis, docs_root, manifest):
    """校验 disposition=doc_updated 的核对项：对应模块文档的正文必须真的发生变化（方案第 3 节）。

    比较 prepare 时冻结的正文摘要（上一次已验收文档的正文）与当前文档的正文摘要，
    两者都用 document_body_digest 计算：机器证据注释和纯空白变化不算变化。
    基线中没有该模块文档（首次生成）时没有可比对象，按新文档处理，不报错。
    """
    review = (analysis or {}).get("change_review") or []
    if not isinstance(review, list):
        return []
    frozen_items = {item["item_id"]: item for item in manifest.get("change_review_items") or []}
    baseline = manifest.get("document_body_digests") or {}
    errors = []
    for record in review:
        if not isinstance(record, dict) or record.get("disposition") != "doc_updated":
            continue
        item_id = record.get("item_id")
        for module_file in frozen_items.get(item_id, {}).get("modules") or []:
            if module_file not in baseline:
                # 上一次验收没有这份文档：它是本次新生成的，正文必然是新增内容。
                continue
            path = docs_root / module_file
            current = document_body_digest(path.read_text(encoding="utf-8")) if path.is_file() else None
            if current == baseline[module_file]:
                errors.append(f"CHANGE_REVIEW_DOC_NOT_UPDATED: {item_id}: 模块文档 {module_file} 的正文摘要相对已验收版本没有变化，"
                              "不能用 doc_updated 处置；证据注释、格式或行号变化不算正文变化")
    return errors


def _unhandled_undetermined_files(entry_id, analysis, manifest):
    """返回该入口结果未处理的范围外变化文件（方案第 3 节，未处理的 undetermined_files）。

    任务包中存在 undetermined_files 时，每个入口的结果都必须对每个这样的文件给出处理：
    对应核对项有带证据的 not_business_change 处置，或在 unknowns 中写明该文件、承认无法判断。
    两者都没有的文件按"未处理"返回，由 check/verify 把该入口判为未决。
    unknowns 非空本身会被 BEHAVIOR_COVERAGE_INCOMPLETE 拒绝，因此把它算作"已处理"
    不会让入口通过验收，只是把未决原因如实归到入口结果上。
    """
    undetermined = set(manifest.get("undetermined_files") or [])
    if not undetermined:
        return []
    analysis = analysis if isinstance(analysis, dict) else {}
    flow = analysis.get("business_flow") or {}
    notes = " ".join(str(note) for note in flow.get("unknowns") or []).replace("\\", "/")
    handled = {item["file"] for item in manifest.get("change_review_items") or []
               if item["file"] in undetermined and any(
                   record.get("item_id") == item["item_id"] and record.get("disposition") == "not_business_change"
                   and record.get("evidence_ids")
                   for record in analysis.get("change_review") or [] if isinstance(record, dict))}
    return sorted(name for name in undetermined if name not in handled and name not in notes)


def _validate_submission_result(project: Path, docs_root: Path, manifest: dict, submitted: dict,
                                *, result: ScanResult | None = None, facts: dict | None = None) -> list[str]:
    """复用 collect 的结果校验，供只读 inspect 预检。"""
    if not isinstance(submitted, dict):
        return ["RESULT_INPUT_INVALID: expected a JSON object"]
    errors = validate_execution(manifest, submitted) + validate_package(manifest)
    if submitted != redact(submitted):
        errors.append("RESULT_NOT_REDACTED")
    if errors:
        return sorted(set(errors))
    if _protected_hashes(project, docs_root) != manifest["protected_hashes"]:
        errors.append("READ_ONLY_SCOPE_CHANGED")
    _validate_version_input(docs_root, manifest)
    _validate_mapping_surface(docs_root, manifest)
    if result is None or facts is None:
        result, facts = _canonical(project, manifest)
    tasks = {task["entry_id"]: task for task in manifest["tasks"]}
    analyses = {}
    for entry_id, value in submitted.get("results", {}).items():
        if entry_id not in facts or entry_id not in tasks:
            errors.append(f"ENTRY_RESULT_UNKNOWN {entry_id}")
            continue
        if value.get("kind") == "analysis":
            item_errors = validate_entry_analysis(value.get("analysis"), facts[entry_id],
                reading_policy=bool(_SCOPE.get()) and not manifest.get("submission_hash"), sources_hash=manifest["sources_hash"])
            errors.extend(f"ENTRY_RESULT_INVALID {entry_id}: {error}" for error in item_errors)
            # 变更核对记录与结构校验相互独立：结构有误时仍继续报告核对问题，便于一次定位到入口和核对项。
            errors.extend(f"ENTRY_RESULT_INVALID {entry_id}: {error}"
                          for error in _change_review_errors(entry_id, value.get("analysis"), tasks[entry_id], manifest))
            if not item_errors:
                analyses[entry_id] = value["analysis"]
        elif value.get("kind") == "evidence_request":
            for request in value.get("evidence_requests", []):
                errors.extend(f"ENTRY_EVIDENCE_REQUEST_INVALID {entry_id}: {error}"
                              for error in validate_evidence_request(request, manifest, tasks[entry_id], facts[entry_id]))
        else:
            errors.append(f"ENTRY_RESULT_INVALID {entry_id}: RESULT_KIND_INVALID")
    expected = set(facts)
    supplied = set(submitted.get("results", {}))
    errors.extend(f"ENTRY_RESULT_MISSING {entry_id}" for entry_id in sorted(expected - supplied))
    # 一次复核整批源码证据及跨入口标签。
    errors.extend(_validate_business_sources(result, analyses, facts=facts, manifest=manifest))
    errors.extend(validate_interaction_reviews(manifest, submitted))
    return sorted(set(errors))


def _structured_validation_errors(errors: list[str], manifest: dict) -> list[dict[str, object]]:
    """将校验信息映射到入口或运行级 scope，保留原始 code/detail。"""
    owners = {entry_id: module["name"] for module in manifest.get("mapping", {}).get("modules", [])
              for entry_id in module.get("entry_ids", [])}
    structured = []
    pattern = re.compile(r"^(?:ENTRY_RESULT_INVALID|ENTRY_SOURCE_INVALID|ENTRY_EVIDENCE_REQUEST_INVALID)\s+(.+?):\s+(.*)$")
    for value in errors:
        match = pattern.match(str(value))
        if match:
            entry_id, detail = match.groups()
            code = detail.split(":", 1)[0].strip().upper().replace(" ", "_") or "ENTRY_RESULT_INVALID"
            structured.append({"scope": "entry", "entry_id": entry_id,
                               "module": owners.get(entry_id), "code": code, "detail": detail})
        else:
            code, _, detail = str(value).partition(":")
            structured.append({"scope": "run", "entry_id": None, "module": None,
                               "code": code.strip().upper().replace(" ", "_"), "detail": detail.strip() or str(value)})
    return structured


def _source_status_payload(project: Path, manifest: dict) -> dict[str, object]:
    current = git_info(project)
    target = manifest.get("source_commit")
    data = {"target_commit": target, "head_commit": current.head,
            "head_drift": bool(target and current.head != target)}
    if (scope := _SCOPE.get()) is not None:
        try:
            qa_workspace.source_commit(scope.configuration, scope.service, target)
            target_missing = False
        except DevflowError:
            target_missing = True
        return {**data, "checkout_branch": current.branch, "target_missing": target_missing,
                "hint": "业务仓目标提交已不可解析，请重新 discover/prepare" if target_missing else ""}
    return {**data, "hint": "源码目标已固定；HEAD 变化时请使用 --commit 重新 discover/prepare" if data["head_drift"] else ""}


def _expected_diagrams(analyses: dict) -> int:
    """阅读层每张图独立计数：总览加各子流程；annotations 模式只输出事实矩阵。"""
    total = 0
    for analysis in analyses.values():
        flow = (analysis or {}).get("business_flow") or {}
        if not flow:
            continue
        presentation = flow.get("presentation") or {}
        total += 1 + len(presentation.get("subflows") or []) if presentation else 1
    return total


def _validate_manifest(project, docs_root, manifest, *, gates=None, report=None, reuse_only=False):
    from .documents import _validate_mermaid
    # 单仓与工作区的 generate 运行都使用当前六门禁与几何证据；audit 不生成文档，保留只读流程。
    layout_run = manifest.get("purpose") == "generate"
    reports = [{"gate": name, "executed": False, "passed": False, "errors": []}
               for name in (workspace.LAYOUT_GATES if layout_run else workspace.FLOW_GATES)]
    if report is not None and layout_run:
        report["report_version"] = layout.REPORT_VERSION
    if gates is not None:
        gates.extend(reports)
    def concluded(name, findings):
        report = next(item for item in reports if item["gate"] == name)
        report.update(executed=True, passed=not findings, errors=list(findings))
        return findings
    errors = validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, manifest)
    if errors:
        concluded("input_contract", errors)
        return errors
    try:
        _match_run(project, docs_root, manifest)
        if scope := _SCOPE.get():
            scope.recheck()
        else:
            require_version_file(project, "biz-flow")
        _validate_version_input(docs_root, manifest)
        if manifest["status"] not in {"collected", "verified", "accepted"}:
            raise ValueError("RUN_NOT_COLLECTED")
        errors.extend(validate_package(manifest))
        if manifest.get("change_review_available") is False:
            # 无已验收基线的首次运行会显式写入 True；False 只表示基线存在或基线状态无法确认时
            # 报告生成失败。旧任务包缺少该字段时保持兼容，不在此拒绝。
            reason = redact(str(manifest.get("change_review_unavailable_reason") or "原因未记录"))
            # 原因先单独脱敏且放在末尾：通用工件写盘会再次脱敏，不能让原因中的敏感词
            # 吞掉后续中文门禁说明。实际诊断仍完整保留。
            errors.append("CHANGE_REVIEW_UNAVAILABLE: 不能推进已验收基线，请重新 prepare 并完成变更核对。"
                          f"不可用原因：{reason}")
        submitted = {key: manifest[key] for key in SUBMISSION_FIELDS}
        errors.extend(validate_execution(manifest, submitted))
        if manifest.get("submission_hash") != digest(submitted):
            errors.append("SUBMISSION_HASH_MISMATCH")
        if _protected_hashes(project, docs_root) != manifest["protected_hashes"]:
            raise ValueError("READ_ONLY_SCOPE_CHANGED")
        _validate_mapping_surface(docs_root, manifest)
        shallow = scan(project, manifest["source_commit"], entry_only=True)
        result, facts = _canonical(project, manifest, shallow=shallow)
        overview_text = (docs_root / "业务流程覆盖总览.md").read_text(encoding="utf-8")
        registration_result = validate_registration_assessments(
            shallow, overview_text, require_complete=manifest["module_filter"] is None)
        inventory_scan = registration_result["scan"]
        inventory_errors = list(registration_result["errors"])
        if manifest["module_filter"] is not None:
            # 模块级交付允许保留项目级注册候选；完整项目验收仍必须逐项
            # 复核，避免把局部交付误报为 full-scope accepted。
            inventory_errors = [error for error in inventory_errors
                                if not error.startswith(("REGISTRATION_ASSESSMENT_MISSING:",
                                                         "REGISTRATION_COVERAGE_UNRESOLVED"))]
        inventory_errors.extend(validate_inventory(
            inventory_scan, overview_text, manifest["mapping"]))
        if manifest["module_filter"] is None:
            inventory_errors.extend(
                f"REGISTRATION_COVERAGE_UNRESOLVED: {item['file']}:{item['line']}: {item['reason']}"
                for item in inventory_scan.coverage_gaps)
        errors.extend(inventory_errors)
        concluded("input_contract", list(errors))
        reconciliation = [*inventory_errors]
        concluded("entry_reconciliation", reconciliation)
        analyses = {}
        analysis_errors = []
        tasks = {task["entry_id"]: task for task in manifest["tasks"]}
        for entry_id, value in manifest["results"].items():
            if value["kind"] != "analysis":
                raise ValueError("FINAL_ANALYSIS_REQUIRED")
            analyses[entry_id] = value["analysis"]
            analysis_errors.extend(f"ENTRY_RESULT_INVALID {entry_id}: {error}" for error in
                                   validate_entry_analysis(value["analysis"], facts[entry_id], sources_hash=manifest["sources_hash"]))
            # 变更核对记录（方案第 3 节）：核对项必须齐全、处置必须有证据、doc_updated 必须有正文变化。
            analysis_errors.extend(f"ENTRY_RESULT_INVALID {entry_id}: {error}" for error in
                                   _change_review_errors(entry_id, value["analysis"], tasks.get(entry_id), manifest))
            analysis_errors.extend(_change_review_document_errors(entry_id, value["analysis"], docs_root, manifest))
            if digest(value) != manifest["result_hashes"][entry_id]:
                analysis_errors.append("RESULT_HASH_MISMATCH")
            # 未处理的范围外变化文件：该入口按未决处理。沿用入口级错误格式，
            # inspect --validate-result 才能把它定位到具体入口。
            reconciliation.extend(f"ENTRY_RESULT_INVALID {entry_id}: CHANGE_REVIEW_UNDETERMINED_FILE_UNHANDLED: {name}: "
                                  "范围外变化文件既没有带证据的处置，也没有写入 unknowns"
                                  for name in _unhandled_undetermined_files(entry_id, value["analysis"], manifest))
        # 入口循环会补充未处理项：用完整列表重新报告同一门禁，而不是覆盖掉它。
        errors.extend(concluded("entry_reconciliation", reconciliation))
        analysis_errors.extend(_validate_business_sources(result, analyses, facts=facts, manifest=manifest))
        analysis_errors.extend(validate_interaction_reviews(manifest, submitted))
        errors.extend(concluded("business_copy", analysis_errors))
        document_errors, diagram_errors, diagrams = [], [], []
        if manifest["purpose"] == "generate":
            overview_path = docs_root / "业务流程覆盖总览.md"
            # 总览是协调者维护的共享资产：后续模块 collect 会更新分析状态块，因此
            # 模块范围运行不以总览摘要判篡改；全范围运行仍校验它。
            if (manifest["module_filter"] is None
                    and hashlib.sha256(overview_path.read_bytes()).hexdigest()
                    != manifest["document_hashes"].get(overview_path.name)):
                document_errors.append("DOCUMENT_HASH_MISMATCH: 业务流程覆盖总览.md")
            for module in manifest["mapping"]["modules"]:
                ids = set(module["entry_ids"]) & set(facts)
                if not ids:
                    continue
                path = docs_root / module["file"]
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != manifest["document_hashes"].get(path.name):
                    document_errors.append(f"DOCUMENT_HASH_MISMATCH: {module['file']}; restore the collected document or prepare a new run")
                if path.is_file():
                    markdown = path.read_text(encoding="utf-8")
                    document_errors.extend(validate_markdown_structure(markdown,
                        {i: analyses[i] for i in ids}, {i: facts[i] for i in ids}))
                    graphs = re.findall(r"```mermaid\s*\n(.*?)```", markdown, re.S)
                    if len(graphs) != _expected_diagrams({i: analyses[i] for i in ids}):
                        document_errors.append("MERMAID_DIAGRAM_COUNT_MISMATCH: " + module["file"])
                    for graph in graphs:
                        document_errors.extend(_validate_mermaid(graph, render=False))
                    if layout_run:
                        try:
                            diagrams.extend(layout.diagrams_in(module["file"], markdown, analyses))
                        except ValueError as exc:
                            document_errors.append(str(exc))
                    else:
                        diagrams.extend(graphs)
            errors.extend(concluded("markdown_structure", document_errors))
            if layout_run:
                if not errors:
                    try:
                        path = run_path(manifest["run_id"])
                        cached = None
                        if manifest.get("verification_report_hash"):
                            try:
                                cached = workspace.verified_layout(path.with_suffix(".verify.json"), manifest)
                            except (OSError, ValueError, DevflowError):
                                if reuse_only:
                                    raise
                        geometry = layout.verify_layout(diagrams, path.parent, cached, reuse_only=reuse_only)
                        if report is not None:
                            report["layout"] = geometry
                        render_errors = [f"{row['id']}: {row['render_error']}" for row in geometry["diagrams"] if row["render_error"]]
                        layout_errors = [f"{row['id']}: {', '.join(key for key in layout.GEOMETRY if row[key])}"
                                         for row in geometry["diagrams"] if any(row[key] for key in layout.GEOMETRY)]
                        errors.extend(concluded("mermaid_render", render_errors))
                        errors.extend(concluded("mermaid_layout", layout_errors + render_errors))
                    except (OSError, ValueError, DevflowError) as exc:
                        errors.append(redact(str(exc)))
                        for name in ("mermaid_render", "mermaid_layout"):
                            gate = next(row for row in reports if row["gate"] == name)
                            gate["errors"] = [redact(str(exc))]
            elif shutil.which("mmdc.cmd") or shutil.which("mmdc"):
                if _expected_diagrams(analyses) and not diagrams:
                    diagram_errors.append("MERMAID_DIAGRAM_MISSING")
                for graph in diagrams:
                    diagram_errors.extend(_validate_mermaid(graph))
                errors.extend(concluded("mermaid_render", diagram_errors))
            else:
                reports[-1]["warning"] = "renderer unavailable; structural validation only"
                reports[-1]["errors"] = ["MERMAID_RENDERER_UNAVAILABLE: install Mermaid CLI and repeat check/verify"]
                errors.extend(reports[-1]["errors"])
                print("WARNING: gate=mermaid_render executed=false; only structural validation", file=sys.stderr)
        else:
            reports[-2]["warning"] = "audit scope does not generate Markdown"
            reports[-1]["warning"] = "audit scope does not generate diagrams"
    except (OSError, ValueError, KeyError, RuntimeError, SubprocessError, DevflowError) as exc:
        errors.append(str(exc))
        if not reports[0]["executed"]:
            concluded("input_contract", [str(exc)])
    for report in reports:
        if not report["executed"]:
            report.setdefault("warning", "prerequisite failed; gate not executed")
    return sorted(set(errors))


def _gate_report(errors: list[str]) -> list[dict[str, object]]:
    return [{"gate": "entry_reconciliation", "executed": True,
             "passed": not errors, "errors": sorted(set(errors))}]


def _failed_input_report(error):
    return [{"gate": name, "executed": name == "input_contract", "passed": False,
             "errors": [str(error)] if name == "input_contract" else [],
             "warning": "input contract failed; dependent gate not executed"}
            for name in workspace.LAYOUT_GATES]


def _protected_hashes(project, docs_root):
    scope = _SCOPE.get()
    if scope:
        return protected_hashes(scope.project, docs_root, include_version=False)
    return protected_hashes(project, docs_root)


def _version_hash(docs_root):
    if (scope := _SCOPE.get()) is not None:
        return scope.scoped_version_hash()
    path = docs_root / _VERSION_LOCK_NAME
    if path.is_symlink() or not path.resolve().is_relative_to(docs_root.resolve()):
        raise ValueError("VERSION_PATH_UNSAFE")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _validate_version_input(docs_root, manifest):
    expected = manifest["accepted_version_hash"] if manifest["status"] == "accepted" else manifest["version_input_hash"]
    if _version_hash(docs_root) != expected:
        raise ValueError("VERSION_CHANGED_AFTER_PREPARE")


def _document_inputs(docs_root, mapping, module):
    """模块范围运行只绑定本模块 Markdown；全范围运行绑定全部文档。

    总览等共享资产由协调者在其它模块的收集过程中更新，不能把一个模块的
    人工编辑快照强加给其它模块运行。
    """
    snapshot = _markdown_snapshot(docs_root)
    if module is None:
        return {name: hashlib.sha256(content).hexdigest() for name, content in snapshot.items()}
    files = {item["file"] for item in mapping.get("modules") or [] if item.get("name") == module}
    return {name: hashlib.sha256(content).hexdigest() for name, content in snapshot.items() if name in files}


def _document_body_digests(docs_root, mapping, module):
    """冻结 prepare 时各模块文档的正文摘要，即上一次已验收文档的正文。

    范围与 _document_inputs 一致。摘要及算法版本均冻结进任务包；旧算法不得用于验收。
    """
    snapshot = _markdown_snapshot(docs_root)
    files = None if module is None else {item["file"] for item in mapping.get("modules") or [] if item.get("name") == module}
    return {name: document_body_digest(content.decode("utf-8")) for name, content in snapshot.items()
            if files is None or name in files}


def _change_review_report(target, baseline, baseline_kind, entry_facts, mapping, excluded_patterns, changes):
    """由基线到目标的文件差异生成变更核对报告（纯计算，不读写状态）。

    这是 review-changes 命令与 prepare 共用的报告生成入口：判定规则全部来自
    _review_impact，本函数只负责组织输入并校验输出结构。``changes`` 是
    changed_file_changes 的结果；差异不可用时由调用方按"无法判定"处理并传入 None，
    本函数返回 (None, 错误信息)，绝不把失败当作"没有变化"。
    """
    if changes is None:
        return None, "DIFF_UNAVAILABLE: 无法获取基线到目标的文件差异"
    review = redact({"baseline_commit": baseline, "target_commit": target, "baseline_kind": baseline_kind,
                     **_review_impact(target, changes, entry_facts, mapping, excluded_patterns)})
    errors = validate_schema(BIZ_FLOW_CHANGE_REVIEW_SCHEMA, review)
    if errors:
        return None, "CHANGE_REVIEW_INVALID: " + "; ".join(errors)
    return review, None


def _change_review_items(review):
    """把报告中的核对项与 file_impacts 的 relation 合并，返回带 relation 的核对项列表。

    _review_impact 生成的核对项不含 relation；collect 需要 relation 判断
    "入口直接可达的文件不能用 not_business_change 处置"，因此在这里按文件名补上。
    """
    relations = {impact["file"]: impact["relation"] for impact in review["file_impacts"]}
    return [{**item, "relation": relations.get(item["file"], "outside_reachable")} for item in review["review_items"]]


def _freeze_change_review(project, target, facts, mapping):
    """为一次运行生成变更核对报告，供 _freeze_run 冻结进任务包。

    基线取已验收基线（与 _source_comparison 一致，见 _review_baseline）。本函数的任何
    失败都不能让 prepare 失败：差异不可用、报告结构无效等情况下返回的核对项为空，
    并通过 unavailable_reason 说明原因，由调用方在任务包与输出中标注"核对不可用"。
    返回 (报告或 None, 带关联的核对项列表, 不可用原因或 None)。
    """
    try:
        baseline, _, _ = _review_baseline(project, _SCOPE.get())
        if baseline is None:
            # 没有已验收基线：不执行 git diff，不推断任何变更。
            review = {"baseline_commit": None, "target_commit": target, "baseline_kind": "unavailable",
                      "changed_files": [], "file_impacts": [], "module_impacts": [], "undetermined_files": [],
                      "review_items": []}
            return review, [], None
        excluded = _review_config_excludes(project, target)
        # prepare 核对的是"已验收基线 -> 本次目标"的变化；目标与基线相同时没有需要核对的变化。
        changes, diff_error = changed_file_changes(project, baseline, target)
        review, error = _change_review_report(target, baseline, "accepted", facts, mapping, excluded, changes)
        # 差异失败的实际错误信息比通用的 DIFF_UNAVAILABLE 更具体，优先保留它。
        if changes is None:
            error = "DIFF_UNAVAILABLE: 无法获取基线到目标的文件差异；" + redact(str(diff_error))
        if review is None:
            return None, [], error
        return review, _change_review_items(review), None
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, SubprocessError, DevflowError) as exc:
        # 报告生成失败只影响核对项，不影响任务派发；失败不能被当作"没有变更"。
        return None, [], "CHANGE_REVIEW_UNAVAILABLE: 变更核对报告生成失败；" + redact(str(exc))


def _freeze_run(project, docs_root, result, mapping, *, purpose="generate", module=None, hints=(), supersedes=None,
                dependency_input=None, dependency_bindings=None):
    run_id = uuid.uuid4().hex
    scope = _SCOPE.get()
    workspace_value = {}
    if scope:
        inputs = workspace.read_json(scope.candidate_record)
        if inputs != workspace.published_inputs(scope):
            raise ValueError("PUBLISHED_DOCUMENT_CHANGED")
        workspace_value["workspace"] = {**scope.binding(), "published_inputs": inputs}
    facts = rebuild_verified(result, hints)
    for item in facts.values():
        errors = validate_schema(BIZ_FLOW_ENTRY_FACTS_SCHEMA, item)
        if errors:
            raise ValueError("ENTRY_FACTS_INVALID: " + "; ".join(errors))
    # 变更核对报告：复用 review-changes 的判定，失败不影响 prepare（见 _freeze_change_review）。
    review, review_items, review_error = _freeze_change_review(project, result.git.target, facts, mapping)
    if dependency_bindings is not None:
        bindings = dependency_bindings
        if bindings:
            restore_dependencies(project, result.git.target, result.files, run_id, bindings)
    else:
        bindings = freeze_dependencies(project, result.git.target, result.files, run_id, dependency_input)
    if bindings != redact(bindings):
        clean_dependencies(run_id)
        raise ValueError("DEPENDENCY_SOURCES_NOT_REDACTED: 来源绑定包含不能原样持久化的敏感标识")
    sources_hash = digest(bindings)
    snapshot, snapshot_hash = snapshot_sources(project, result.git.target, result.files, run_id)
    owners = {i: m["name"] for m in mapping["modules"] for i in m["entry_ids"]}
    by_id = {e.entry_id: e for e in result.entries}
    tasks = []
    for i, entry_id in enumerate(sorted(facts)):
        destination = state_root() / "biz-flow" / run_id / "results" / f"{i}.json"
        destination.parent.mkdir(parents=True, exist_ok=True)
        # 每个任务附带与其入口关联的核对项：核对项的 entry_ids 包含该入口 ID。
        entry_items = [item for item in review_items if entry_id in item["entry_ids"]]
        task = {"task_id": f"entry:{entry_id}", "entry_id": entry_id, "module_id": owners[entry_id],
            "registration_evidence": by_id[entry_id].source_evidence,
            "reachable_analysis": ["calls", "branches", "persistence_actions", "effects", "outcomes", "flow"],
            "unresolved_questions": facts[entry_id]["gaps"], "source_commit": result.git.target,
            "source_snapshot": str(snapshot), "snapshot_hash": snapshot_hash, "input_hash": digest(facts[entry_id]),
            "sources_hash": sources_hash,
            "result_path": str(destination), "permissions": {"read_only_source": True,
            "write_scope": str(destination), "enforcement": "coordinator_scope_check"},
            "result_schema": "biz-flow.entry-result", "status": "pending",
            "change_review_items": entry_items}
        task["task_hash"] = digest(task)
        tasks.append(task)
    if not tasks:
        raise ValueError("TASK_COVERAGE_INVALID")
    mapping_hash = digest(mapping)
    source_status = {"target_commit": result.git.target, "head_commit": result.git.head,
        "workspace_dirty": result.git.dirty, "includes_uncommitted_changes": False}
    package = {"protocol_version": PROTOCOL_VERSION, "domain": "biz-flow", "run_id": run_id,
        "project_root": str(project), "source_commit": result.git.target,
        "source_status": source_status,
        "source_fingerprint": result.source_fingerprint, "mapping_hash": mapping_hash,
        "adapter_version": ADAPTER_VERSION, "verified_evidence": list(hints),
        "dependency_sources": bindings, "sources_hash": sources_hash,
        "tasks": tasks, "entry_facts": facts, "result_schema": "biz-flow.entry-result",
        "submission_schema": "biz-flow.submission", "version_input_hash": _version_hash(docs_root), **workspace_value,
        "change_review_available": review_error is None,
        "change_review_unavailable_reason": review_error,
        "document_body_digest_version": DOCUMENT_BODY_DIGEST_VERSION,
        "document_body_digests": _document_body_digests(docs_root, mapping, module)}
    manifest = {"protocol_version": PROTOCOL_VERSION, "schema_version": int(BIZ_FLOW_SCHEMA_VERSION),
        "run_id": run_id, "project_root": str(project), "docs_root": str(docs_root),
        "source_commit": result.git.target, "source_fingerprint": result.source_fingerprint,
        "source_status": source_status,
        "mapping_hash": mapping_hash, "mapping": mapping, "package_hash": digest(package),
        "dependency_sources": bindings, "sources_hash": sources_hash,
        "adapter_version": ADAPTER_VERSION, "verified_evidence": list(hints), "supersedes_run_id": supersedes,
        "protected_hashes": _protected_hashes(project, docs_root),
         **workspace_value,
         "version_input_hash": package["version_input_hash"],
         "document_inputs": _document_inputs(docs_root, mapping, module),
         "purpose": purpose, "module_filter": module, "mode": None, "parallel": False, "degraded": False,
         "status": "prepared", "host_capability": "unknown", "tasks": tasks, "completed_child_agents": 0,
         "entry_facts": facts, "comparison": _source_comparison(project, result, facts, module=module, sources_hash=sources_hash),
         "serial_approval": None, "execution": {"receipts": [], "active_observations": []},
         "results": {}, "interaction_review": {}, "verification_runs": 0, "errors": [],
         # 本次运行的全部核对项（含 relation），供 collect 校验；报告不可用时为空列表。
         "change_review_items": review_items,
         # 范围外变化文件：每个入口的结果都必须处置它们或写入 unknowns，否则入口按未决处理。
         "undetermined_files": list((review or {}).get("undetermined_files") or []),
         # prepare 时各模块文档的正文摘要（即上一次已验收文档的正文），供 check 校验 doc_updated。
          "document_body_digests": package["document_body_digests"],
         "change_review_available": review_error is None,
         "change_review_unavailable_reason": review_error}
    errors = validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, manifest)
    if errors:
        raise ValueError("HANDOFF_INVALID: " + "; ".join(errors))
    path = run_path(run_id)
    package_path = path.with_suffix(".tasks.json")
    # 报告落盘到以本次运行 ID 命名的文件；验收后 up_to_date 摘要读取的正是这个文件。
    if review is not None:
        write_json(path.with_suffix(".review.json"), review)
    write_json(package_path, package)
    write_json(path, manifest)
    return path, manifest


def _prepared_output(path, manifest):
    reusable = set()
    review_required = set()
    rejected_analysis = set()
    source = None
    facts_by_entry = manifest["entry_facts"]
    if manifest["results"]:
        submission = {key: manifest[key] for key in SUBMISSION_FIELDS}
        if manifest.get("submission_hash") != digest(submission):
            raise ValueError("RESUME_SUBMISSION_HASH_MISMATCH")
        errors = _validate_submission_result(Path(manifest["project_root"]), Path(manifest["docs_root"]), manifest, submission)
        if errors:
            raise ValueError("RESUME_ANALYSIS_INVALID: " + "; ".join(errors))
        reusable.update(manifest["results"])
    previous_rejections = []
    tasks = {task["entry_id"]: task for task in manifest["tasks"]}
    for rejected in manifest.get("rejected_submissions", []):
        history = {**manifest, "rejected_submissions": previous_rejections.copy()}
        previous_rejections.append(rejected)
        if not isinstance(rejected, dict) or validate_execution(history, {**rejected, "interaction_review": {}}):
            continue
        for entry_id, response in rejected.get("results", {}).items():
            if entry_id in manifest["results"] or entry_id not in facts_by_entry or response.get("kind") != "analysis":
                continue
            # 只承认最新一次有效执行对应的复核状态，旧结论不掩盖后续未决。
            reusable.discard(entry_id)
            review_required.discard(entry_id)
            rejected_analysis.discard(entry_id)
            analysis = response["analysis"]
            if validate_entry_analysis(analysis, facts_by_entry[entry_id], sources_hash=manifest["sources_hash"]):
                rejected_analysis.add(entry_id)
                continue
            if rejected.get("mode") != "serial" and not any(
                    r.get("status") == "success" and r.get("result_hash") == digest(response)
                    and r.get("task_id") == "entry:" + entry_id for r in rejected.get("execution", {}).get("receipts", [])):
                continue
            if analysis.get("business_flow"):
                if source is None:
                    source = scan(Path(manifest["project_root"]), manifest["source_commit"], entry_only=True)
                if _validate_business_sources(source, {entry_id: analysis}, facts=facts_by_entry, manifest=manifest):
                    rejected_analysis.add(entry_id)
                    continue
            if validate_interaction_reviews(manifest, rejected, entry_ids=[entry_id]):
                if review_requires_reanalysis(manifest, rejected, tasks[entry_id], response):
                    rejected_analysis.add(entry_id)
                else:
                    review_required.add(entry_id)
                continue
            reusable.add(entry_id)
            review_required.discard(entry_id)
            rejected_analysis.discard(entry_id)
    modules = []
    for module in manifest["mapping"]["modules"]:
        entries = []
        for entry_id in module["entry_ids"]:
            if entry_id not in manifest["entry_facts"]:
                continue
            facts = manifest["entry_facts"][entry_id]
            gaps = []
            for gap in facts["gaps"]:
                calls = [call["details"] for call in facts["calls"]
                         if gap["target_id"] in {call["fact_id"], call["context_id"]}]
                gaps.append({**gap, "call_bindings": calls,
                    "sources": [source for source in facts["sources"] if source["evidence_id"] in gap["evidence_refs"]]})
            status = ("reusable" if entry_id in reusable else
                      "review_required" if entry_id in review_required else
                      "blocked" if entry_id in rejected_analysis else "analysis_required")
            groups = group_gaps(gaps, facts)
            entries.append({"entry_id": entry_id, "registration": facts["registration"],
                "status": status, "static_persistence": facts["coverage"]["persistence"],
                "adapter_dependencies": facts.get("adapter_dependencies", {}), "gaps": gaps,
                "gap_groups": groups,
                "recovery": ("入口已有 Agent 未决项；补充固定提交证据或保留 unresolved/unknowns，不能用 boundary 掩盖入口结果"
                             if status == "blocked" else
                             "保留同包原始分析和回执；须实际独立复核并提交绑定当前结果摘要的记录"
                             if status == "review_required" else
                             "派发 Agent，按 gap_groups 核对并提交 resolved/boundary/unresolved；仅 fact_rebuild_required 可提交 evidence_request"
                             if gaps else "继续分析全部可达行为；零 gap 不代表已验收")})
        if entries:
            codes = Counter(gap["code"] for entry in entries for gap in entry["gaps"])
            modules.append({"name": module["name"], "file": module["file"], "selected_entries": len(entries),
                "zero_gap_entries": sum(not entry["gaps"] for entry in entries),
                "blocked_entries": sum(entry["status"] == "blocked" for entry in entries),
                "analysis_required_entries": sum(entry["status"] == "analysis_required" for entry in entries),
                "assessable_gap_entries": sum(bool(entry["gaps"]) for entry in entries),
                "unresolved_entries": sum(entry["status"] == "blocked" for entry in entries),
                "gap_groups": sum(len(entry["gap_groups"]) for entry in entries),
                "gap_codes": dict(sorted(codes.items())), "entries": entries})
    report = path.with_suffix(".diagnostics.json")
    write_json(report, {"run_id": manifest["run_id"], "source_commit": manifest["source_commit"],
        "source_fingerprint": manifest["source_fingerprint"], "adapter_version": manifest["adapter_version"],
        "package_hash": manifest["package_hash"], "sources_hash": manifest["sources_hash"], "modules": modules})
    return {"run_id": manifest["run_id"], "status": manifest["status"], "manifest": str(path),
        "task_package": str(path.with_suffix(".tasks.json")), "package_hash": manifest["package_hash"],
        "behavior_report": str(report),
        "business_modules": [{key: value for key, value in module.items() if key != "entries"} for module in modules],
        "host_capability": "unknown", "supersedes_run_id": manifest["supersedes_run_id"],
        "source_status": manifest["source_status"], "comparison": manifest["comparison"],
        "behavior_gaps": sum(len(f["gaps"]) for f in manifest["entry_facts"].values()),
        "analysis_required_entries": sum(m["analysis_required_entries"] for m in modules),
        "assessable_gap_entries": sum(m["assessable_gap_entries"] for m in modules),
        "unresolved_entries": sum(m["unresolved_entries"] for m in modules),
        "gap_groups": sum(m["gap_groups"] for m in modules),
        "sources_hash": manifest["sources_hash"], "dependency_source_ids": [b["source_id"] for b in manifest["dependency_sources"]],
        "reusable_entry_ids": sorted(reusable), "review_required_entry_ids": sorted(review_required - reusable),
        "pending_entry_ids": sorted(set(manifest["entry_facts"]) - reusable - review_required),
        # 变更核对概要：明确区分"没有需要核对的变更"与"核对不可用"，后者不能被读成没有变更。
        "change_review": {
            "available": manifest.get("change_review_available", True),
            "unavailable_reason": manifest.get("change_review_unavailable_reason"),
            "item_count": len(manifest.get("change_review_items") or []),
            "undetermined_file_count": len(manifest.get("undetermined_files") or []),
            "review_path": str(report) if (report := path.with_suffix(".review.json")).is_file() else None}}


_IMPACT_STATUSES = ("added", "entry_changed", "reachable_source_changed", "unaffected", "undetermined")
# 这些扩展名只承载说明文字，不参与源码行为；它们的变化不把入口降级为"无法判定"。
_IMPACT_DOCUMENT_SUFFIXES = {".md", ".txt", ".rst", ".adoc"}


def _impact_entry(entry_id, status, reasons, *, changed_files=(), reachable_files=(), outside_changed_files=()):
    return {"entry_id": entry_id, "status": status, "reasons": sorted(set(reasons)),
            "changed_files": sorted(set(changed_files)), "reachable_files": sorted(set(reachable_files)),
            "outside_changed_files": sorted(set(outside_changed_files))}


def _impact_report(result, previous, facts, old, *, changed_scope_files, diff_error=None):
    """为所选范围内每个入口给出相对已验收基线的影响判定；只报告，不改变任务派发范围。

    判定依据只使用路径和哈希，不包含源码内容。entry_facts.sources 只登记适配器
    静态可证明的内容，不覆盖配置文件、模块级代码、框架模板、反射和动态派发，
    因此"没有 gaps"不能当作可达闭包完整。保守原则：只有入口自身未变、可达
    源码文件内容均未变化，且整个扫描范围内没有任何非文档文件变化时才输出
    unaffected；其余存在范围外变化文件、静态未解析项或差异信息不可用的情况一律
    输出 undetermined 或受影响，宁可多报不可漏报。
    """
    current, baseline_ids = set(facts), set(old)
    # 只有两侧扫描范围内都存在的文件才能可靠比较；路径限定为仓库相对路径，拒绝越界。
    scope_files = set(result.files) & set(previous.files)
    safe_files = {name for name in scope_files if not Path(name).is_absolute() and ".." not in Path(name).parts
                  and not re.match(r"^[A-Za-z]:", name)}
    all_reachable = {s["file"] for value in (facts, old) for item in value.values()
                     for s in item.get("sources", []) if s.get("file")}
    readable = {name for name in all_reachable if name in safe_files}
    # 基线侧与当前侧各只读取一次可达文件并计算归一化哈希，再按入口拆分。
    with source_view(result.root, result.git.target, info=result.git) as (view, _):
        current_hashes = _impact_file_hashes(view, sorted(readable))
    with source_view(result.root, previous.git.target, info=previous.git) as (view, _):
        baseline_hashes = _impact_file_hashes(view, sorted(readable))
    changed_files = sorted({name for name in readable
                             if current_hashes.get(name) != baseline_hashes.get(name)})
    # 任何一侧读取失败的可达文件都按"内容不同"处理，不能把读取失败当作未变化。
    changed_files = sorted(set(changed_files) | {name for name in readable
                          if current_hashes.get(name) is None or baseline_hashes.get(name) is None})
    scoped = None if changed_scope_files is None else sorted(
        name for name in changed_scope_files if name in set(result.files) | set(previous.files)
        and Path(name).suffix.casefold() not in _IMPACT_DOCUMENT_SUFFIXES)
    entries = []
    for entry_id in sorted(current):
        item = facts[entry_id]
        reachable = {s["file"] for s in item.get("sources", []) if s.get("file")}
        if entry_id not in baseline_ids:
            entries.append(_impact_entry(entry_id, "added", ["ADDED: 入口不在已验收基线中"],
                                         reachable_files=reachable, outside_changed_files=scoped or []))
            continue
        prior = old[entry_id]
        reasons = []
        if digest(item.get("registration")) != digest(prior.get("registration")):
            reasons.append("ENTRY_REGISTRATION_CHANGED: registration 的语义摘要与基线不同（字段 kind/identifier/handler/business_name/trigger_summary/source_evidence）")
        touched = sorted(name for name in reachable if name in changed_files)
        if touched:
            reasons.append("REACHABLE_SOURCE_CHANGED: 入口可达的源码文件内容与基线不同")
        # 范围外变化文件：扫描范围内有变化，但不在该入口的静态可达集合中（按本入口的 reachable 判断）。
        outside = [name for name in (scoped or []) if name not in reachable]
        # 无法在两侧扫描范围内可靠比较的可达文件，同样属于不能排除的变化。
        unverifiable = sorted(name for name in reachable if name not in readable)
        if not reasons:
            if scoped is not None and not scoped and not unverifiable:
                reasons.append("UNAFFECTED: 入口自身未变，可达源码文件内容与基线一致，且扫描范围内没有任何非文档文件变化")
            elif unverifiable:
                # 可达文件不在两侧扫描范围内或无法读取，不能把"读不到"当作"没有变化"。
                reasons.append("REACHABLE_FILE_UNVERIFIABLE: 入口自身未变，但存在无法在基线与目标两侧可靠比较的可达源码文件；"
                               "文件=" + ",".join(unverifiable))
            elif scoped is None:
                # 差异信息不可用：不能证明范围外没有与入口相关的变化。
                reasons.append("DIFF_UNAVAILABLE: 入口自身未变且可达源码文件内容与基线一致，但无法获取基线到目标的文件差异；"
                               + redact(str(diff_error or "unknown error")))
            else:
                gaps = sorted({g["code"] for g in [*item.get("gaps", []), *prior.get("gaps", [])]})
                # sources 只登记静态可证明的内容；配置、模块级代码、框架模板、反射和
                # 动态派发都不在其中，范围外的变化文件无法被排除，因此不能判定为未受影响。
                detail = ("存在无法静态追踪的调用或未决项，无法证明可达集合完整；gap codes=" + ",".join(gaps)
                          if gaps else "entry_facts.sources 不覆盖配置文件、模块级代码、框架模板、反射和动态派发")
                reasons.append(("STATIC_GAP_UNRESOLVED" if gaps else "OUTSIDE_REACHABLE_CHANGE")
                               + ": 入口自身未变且可达源码文件内容与基线一致，但扫描范围内存在不属于该入口静态可达集合的变化文件；"
                               + detail + "；范围外变化文件=" + ",".join(outside))
        entries.append(_impact_entry(entry_id, "entry_changed" if any(r.startswith("ENTRY_REGISTRATION_CHANGED") for r in reasons)
            else "reachable_source_changed" if any(r.startswith("REACHABLE_SOURCE_CHANGED") for r in reasons)
            else "unaffected" if any(r.startswith("UNAFFECTED") for r in reasons) else "undetermined",
            reasons, changed_files=[name for name in reachable if name in changed_files], reachable_files=reachable,
            outside_changed_files=outside))
    summary = {status: sum(1 for entry in entries if entry["status"] == status) for status in _IMPACT_STATUSES}
    return redact({"basis": "entry_facts.registration 语义摘要、entry_facts.sources[].file 的归一化整文件哈希、gaps 以及 git diff --name-only(基线, 目标) 中扫描范围内的文件；"
                           "只有扫描范围内没有任何非文档文件变化时才判定 unaffected，不把缺少 gaps 当作可达集合完整",
                   "summary": summary, "changed_scope_files": scoped,
                   "entries": entries})


def _impact_file_hashes(view, names):
    """读取一次视图中的可达文件并返回归一化内容哈希；缺失或不可读的文件记为 None。"""
    hashes = {}
    for name in names:
        try:
            hashes[name] = hashlib.sha256((view / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")).hexdigest()
        except OSError:
            hashes[name] = None
    return hashes


def _impact_unavailable(entry_ids, reason):
    """基线或差异信息不可用时的保守输出：所选范围内每个入口都无法判定。"""
    entries = [_impact_entry(entry_id, "undetermined", [reason], outside_changed_files=[]) for entry_id in sorted(entry_ids)]
    return redact({"basis": "无可用的已验收基线或基线证据，未执行影响判定；所选范围全部入口都无法判定",
                   "summary": {status: sum(1 for entry in entries if entry["status"] == status) for status in _IMPACT_STATUSES},
                   "changed_scope_files": None, "entries": entries})


def _source_comparison(project, result, facts, *, module=None, sources_hash=None):
    scope = _SCOPE.get()
    baseline_run = None
    if scope:
        entry = scope.lock_contents(allow_committed=True)["services"].get(scope.primary, {})
        baseline = entry.get("source_commit") if entry.get("repository") == str(scope.source) else None
        baseline_run = entry.get("run_id")
    else:
        baseline = require_version_file(project, "biz-flow")["source"]["git_commit"]
    current = set(facts)
    if baseline is None:
        return {"baseline_commit": None, "available": False, "reason": "no accepted baseline",
            "dependency_sources_changed": None,
            "added_entry_ids": sorted(current), "changed_entry_ids": [], "deleted_entry_ids": [],
            "reuse": "none; every selected task requires new execution",
            "impact": _impact_unavailable(current, "BASELINE_UNAVAILABLE: 没有已验收基线，无法判定影响")}
    try:
        old = None
        for path in sorted((state_root() / "biz-flow").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                continue
            value = _read_json(path)
            if value.get("protocol_version") != PROTOCOL_VERSION or value.get("schema_version") != int(BIZ_FLOW_SCHEMA_VERSION):
                continue
            if value.get("project_root") != str(project) or value.get("status") != "accepted" or value.get("source_commit") != baseline:
                continue
            if scope and (value.get("run_id") != baseline_run or value.get("workspace", {}).get("project_root") != str(scope.project)):
                continue
            errors = validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, value)
            if errors or value["adapter_version"] != ADAPTER_VERSION:
                raise ValueError("accepted baseline evidence is invalid or uses a different adapter")
            prior_ids = {i for m in value["mapping"]["modules"] if module is None or m["name"] == module for i in m["entry_ids"]}
            if not prior_ids or not prior_ids <= set(value["entry_facts"]):
                continue
            previous = scan(project, baseline, entry_ids=prior_ids)
            old = rebuild_verified(previous, [r for r in value["verified_evidence"] if r["entry_id"] in prior_ids])
            break
        if old is None:
            raise ValueError("accepted baseline scope and verified evidence unavailable")
        dependencies_changed = sources_hash != value.get("sources_hash") if sources_hash is not None else None
        def semantic(value):
            value = {k: v for k,v in value.items() if k not in {"source_commit", "source_fingerprint"}}
            value["sources"] = [{k:v for k,v in s.items() if k not in {"line", "end_line"}} for s in value["sources"]]
            return digest(value)
        # 基线与目标之间只做一次 git diff，再由 _impact_report 按入口拆分。
        changed, diff_error = changed_file_paths(project, baseline, result.git.target)
        try:
            impact = _impact_report(result, previous, facts, old, changed_scope_files=changed, diff_error=diff_error)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
            # 影响报告只是附加信息：自身失败时退化为全部无法判定，不改变原有的 ID 列表与 available。
            impact = _impact_unavailable(current, "IMPACT_REPORT_UNAVAILABLE: 影响判定失败，无法判定影响；" + redact(str(exc)))
        if dependencies_changed:
            for item in impact["entries"]:
                if item["status"] == "unaffected":
                    item["status"] = "undetermined"
                    item["reasons"] = ["DEPENDENCY_SOURCES_CHANGED: 固定依赖来源绑定或内容摘要发生变化；需重新核对入口实际可达交互"]
            impact["summary"] = {status: sum(item["status"] == status for item in impact["entries"])
                                 for status in _IMPACT_STATUSES}
        return {"baseline_commit": baseline, "available": True, "reason": "source-rebuilt comparison; no receipt reuse",
            "dependency_sources_changed": dependencies_changed,
            "added_entry_ids": sorted(current - set(old)), "changed_entry_ids": sorted(i for i in current & set(old) if semantic(facts[i]) != semantic(old[i])),
            "deleted_entry_ids": sorted(set(old) - current), "reuse": "none; every selected task requires new execution",
            "impact": impact}
    except (OSError, ValueError, KeyError, RuntimeError, SubprocessError) as exc:
        return {"baseline_commit": baseline, "available": False, "reason": redact(str(exc)),
            "dependency_sources_changed": None,
            "added_entry_ids": [], "changed_entry_ids": sorted(current), "deleted_entry_ids": [],
            "reuse": "none; full selected scope requires new execution",
            "impact": _impact_unavailable(current, "BASELINE_UNAVAILABLE: 基线证据不可用，无法判定影响；" + redact(str(exc)))}


def _delivery_summary(manifest):
    accepted = set()
    full_accepted = False
    required = {module["name"] for module in manifest["mapping"]["modules"]}
    docs = Path(manifest["docs_root"])
    for path in (state_root() / "biz-flow").glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            continue
        other = _read_json(path)
        if (other.get("status") != "accepted" or other.get("project_root") != manifest["project_root"]
                or other.get("docs_root") != manifest["docs_root"]
                or other.get("source_commit") != manifest["source_commit"] or other.get("mapping_hash") != manifest["mapping_hash"]
                or other.get("source_fingerprint") != manifest["source_fingerprint"]
                or other.get("sources_hash") != manifest["sources_hash"]
                or other.get("adapter_version") != ADAPTER_VERSION or validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, other)):
            continue
        # 历史验收不能为本轮提供未按当前正文规则绑定的模块完成证明。
        try:
            if validate_package(other) or validate_execution(other, {key: other[key] for key in SUBMISSION_FIELDS}):
                continue
        except (OSError, ValueError, KeyError, RuntimeError, DevflowError):
            continue
        matched = set()
        for module in manifest["mapping"]["modules"]:
            target = docs / module["file"]
            if (set(module["entry_ids"]) <= set(other.get("results", {})) and target.is_file()
                    and other.get("document_hashes", {}).get(target.name) == hashlib.sha256(target.read_bytes()).hexdigest()):
                accepted.add(module["name"])
                matched.add(module["name"])
        full_accepted |= other["module_filter"] is None and other["purpose"] == "generate" and matched == required
    blocked = [{"module": module["name"], "reason": "not accepted for this target and mapping",
                "findings": [gap for i in module["entry_ids"] for gap in manifest["entry_facts"].get(i, {}).get("gaps", [])]}
               for module in manifest["mapping"]["modules"] if module["name"] not in accepted]
    return {"overall_status": "success" if accepted == required and full_accepted else "partial",
            "full_scope_accepted": full_accepted,
            "accepted_modules": sorted(accepted), "blocked_modules": blocked}


def prepare_command(argv):
    print("progress stage=prepare", file=sys.stderr)
    return _locked(argv, lambda: _prepare(argv))


def _prepare(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow prepare")
    _project(parser)
    parser.add_argument("--module")
    _target_args(parser)
    parser.add_argument("--purpose", choices=("generate", "audit"), default="generate")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--resume", metavar="RUN_ID")
    parser.add_argument("--dependency-sources", type=Path, help="本次明确绑定的固定依赖源码 JSON")
    args = parser.parse_args(argv)
    project, docs_root = _paths(args)
    scope = _SCOPE.get()
    try:
        if args.resume:
            if args.dependency_sources is not None:
                raise ValueError("RESUME_DEPENDENCY_SOURCES_FORBIDDEN: 来源变更需要重新 prepare")
            path = run_path(args.resume)
            manifest = _read_manifest(path)
            _match_run(project, docs_root, manifest)
            if args.module and args.module != manifest["module_filter"] or args.commit and args.commit != manifest["source_commit"]:
                raise ValueError("RESUME_SCOPE_MISMATCH: reuse the prepared target and module")
            if manifest["status"] not in {"prepared", "collected", "verified"}:
                raise ValueError("RUN_NOT_RESUMABLE: prepare a new run")
            errors = validate_package(manifest)
            if errors:
                raise ValueError("; ".join(errors))
            _validate_mapping_surface(docs_root, manifest)
            _validate_version_input(docs_root, manifest)
            print(json.dumps(_prepared_output(path, manifest), ensure_ascii=False))
            return 0
        if scope:
            if (args.dependency_sources is None and not args.module and args.purpose == "generate"
                    and not scope.candidate_record.exists() and (accepted := _published(scope))):
                print(json.dumps({**accepted, "status": "up_to_date",
                                  "change_review_summary": _change_review_summary(accepted)}, ensure_ascii=False))
                return 0
            if not scope.candidate_record.is_file():
                raise ValueError("ENTRY_DIRECTORY_STALE: rerun discover")
        shallow = scan(project, _target(args, docs_root=docs_root), entry_only=True)
        if shallow.unresolved and not args.module:
            raise ValueError("ENTRY_CLASSIFICATION_UNRESOLVED: " + "; ".join(shallow.unresolved))
        if not _overview_source_matches(docs_root, shallow):
            raise ValueError("ENTRY_DIRECTORY_STALE: rerun discover")
        if not args.confirm and not _overview_confirmed(docs_root):
            raise ValueError("CLASSIFICATION_CONFIRMATION_REQUIRED: mapping or snapshot confirmation is missing/stale; review the overview and rerun prepare --confirm once")
        mapping_path = docs_root / "biz-flow-modules.json"
        write_discovery(shallow, docs_root)
        _confirm_overview(docs_root)
        errors = _apply_overview_mapping(docs_root, mapping_path, shallow)
        if errors:
            raise ValueError("; ".join(errors))
        mapping = _read_json(mapping_path)
        ids = {i for m in mapping["modules"] if not args.module or m["name"] == args.module for i in m["entry_ids"]}
        if args.module and not ids:
            raise ValueError(f"MODULE_NOT_FOUND: {args.module}; choose a module name from the overview")
        selected_entries = [entry for entry in shallow.entries if entry.entry_id in ids]
        selected_errors = [finding for finding in shallow.unresolved if any(
            entry.entry_id in finding or finding.startswith(f"{entry.file}:{entry.line}:") for entry in selected_entries)]
        if selected_errors:
            raise ValueError("ENTRY_CLASSIFICATION_UNRESOLVED: " + "; ".join(selected_errors))
        result = scan(project, shallow.git.target, entry_ids=ids)
        if result.source_fingerprint != shallow.source_fingerprint or {e.entry_id for e in result.entries} != ids:
            raise ValueError("TWO_STAGE_SCOPE_MISMATCH")
        path, manifest = _freeze_run(project, docs_root, result, mapping, purpose=args.purpose, module=args.module,
                                    dependency_input=args.dependency_sources)
        print(json.dumps(_prepared_output(path, manifest), ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, SubprocessError) as exc:
        print(f"ERROR: prepare failed: {exc}", file=sys.stderr)
        return 8


def _verify_requests(manifest, submitted, result):
    """Only registered, source-rebuildable hints can alter the next run."""
    tasks = {t["entry_id"]: t for t in manifest["tasks"]}
    verified = list(manifest["verified_evidence"])
    for entry_id, response in submitted["results"].items():
        facts = manifest["entry_facts"][entry_id]
        if response["kind"] == "analysis":
            errors = validate_entry_analysis(response["analysis"], facts, sources_hash=manifest["sources_hash"])
            if errors:
                raise ValueError("ENTRY_RESULT_INVALID: " + "; ".join(errors))
            continue
        for request in response["evidence_requests"]:
            errors = validate_evidence_request(request, manifest, tasks[entry_id], facts)
            if errors:
                raise ValueError("EVIDENCE_REQUEST_INVALID: " + "; ".join(errors))
            verified.append(request)
    rebuilt = rebuild_verified(result, verified)
    if rebuilt == manifest["entry_facts"]:
        raise ValueError("EVIDENCE_REQUEST_NO_PROGRESS")
    return verified


def _collected_change_review(submitted):
    """汇总各入口结果中的核对结论，作为本次运行最终确认的 change_review 写入运行清单。

    按核对项 ID 去重：范围外变化文件的核对项不属于任何任务，可能由多个入口各自给出
    处置，保留首次出现的记录。collect 已保证每条记录都满足证据与关联规则。

    运行没有任何核对项时不写入该键：up_to_date 摘要把"没有核对记录"的运行报告为
    legacy_run_without_review，不得写成 reviewed（方案第 4 节：不推断为"已核对"）。
    """
    merged = {}
    for value in submitted.get("results", {}).values():
        for record in ((value or {}).get("analysis") or {}).get("change_review") or []:
            if isinstance(record, dict) and record.get("item_id") not in merged:
                merged[record["item_id"]] = record
    if not merged:
        return {}
    return {"change_review": [merged[key] for key in sorted(merged)]}


def collect_command(argv):
    print("progress stage=collect", file=sys.stderr)
    return _locked(argv, lambda: _collect(argv))


def _collect(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow collect")
    _project(parser)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args(argv)
    project, docs_root = _paths(args)
    path = submitted = manifest = None
    try:
        path = run_path(args.run_id)
        manifest = _read_manifest(path)
        if manifest["status"] not in {"prepared", "collected", "verified", "accepted"}:
            raise ValueError("RUN_NOT_COLLECTABLE")
        _match_run(project, docs_root, manifest)
        submitted = json.loads(args.results.read_text(encoding="utf-8"))
        errors = validate_execution(manifest, submitted) + validate_package(manifest)
        if errors:
            raise ValueError("; ".join(errors))
        if submitted != redact(submitted):
            raise ValueError("RESULT_NOT_REDACTED")
        if _protected_hashes(project, docs_root) != manifest["protected_hashes"]:
            raise ValueError("READ_ONLY_SCOPE_CHANGED")
        _validate_version_input(docs_root, manifest)
        _validate_mapping_surface(docs_root, manifest)
        result, facts = _canonical(project, manifest)
        submission_errors = _validate_submission_result(project, docs_root, manifest, submitted,
                                                         result=result, facts=facts)
        if submission_errors:
            raise ValueError("; ".join(submission_errors))
        submission_hash = digest(submitted)
        if manifest.get("submission_hash"):
            if submission_hash != manifest["submission_hash"]:
                raise ValueError("COLLECT_CONFLICT_NEW_RUN_REQUIRED")
            errors = _validate_manifest(project, docs_root, manifest)
            if errors:
                raise ValueError("; ".join(errors))
            print(json.dumps({"run_id": args.run_id, "status": manifest["status"], "manifest": str(path),
                              "source_status": _source_status_payload(project, manifest), "idempotent": True}))
            return 0
        current_documents = {n: hashlib.sha256(b).hexdigest() for n, b in _markdown_snapshot(docs_root).items()}
        if any(current_documents.get(name) != value for name, value in manifest["document_inputs"].items()):
            raise ValueError("HUMAN_DOCUMENT_CHANGED")
        if any(v["kind"] == "evidence_request" for v in submitted["results"].values()):
            verified = _verify_requests(manifest, submitted, result)
            new_path, replacement = _freeze_run(project, docs_root, result, manifest["mapping"],
                purpose=manifest["purpose"], module=manifest["module_filter"], hints=verified, supersedes=args.run_id,
                dependency_bindings=manifest["dependency_sources"])
            manifest.update(status="superseded", superseded_by_run_id=replacement["run_id"],
                evidence_submission=submitted, verified_output_hashes={i: digest(f) for i, f in replacement["entry_facts"].items()})
            write_json(path, manifest)
            print(json.dumps(_prepared_output(new_path, replacement), ensure_ascii=False))
            return 0
        analyses = {entry_id: value["analysis"] for entry_id, value in submitted["results"].items()}
        modules, owners = manifest["mapping"]["modules"], {}
        for module in modules:
            for entry_id in module["entry_ids"]:
                owners[entry_id] = module
        for entry in result.entries:
            entry.module = owners[entry.entry_id]["name"]
        contents = {}
        if manifest["purpose"] == "generate":
            for module in modules:
                entries = [e for e in result.entries if e.entry_id in module["entry_ids"]]
                if entries:
                    contents[module["file"]] = render_module(module["name"], entries, result.git, result,
                        facts=facts, analyses=analyses, module_meta=module)
            # Validate all assets before invoking the single writer.
            for module in modules:
                ids = set(module["entry_ids"]) & set(analyses)
                if ids:
                    errors = validate_markdown_structure(contents[module["file"]], {i: analyses[i] for i in ids}, {i: facts[i] for i in ids})
                    if errors:
                        raise ValueError("; ".join(errors))
            before = _markdown_snapshot(docs_root)
            try:
                overview_path = docs_root / "业务流程覆盖总览.md"
                overview = overview_path.read_text(encoding="utf-8")
                contents[overview_path.name] = re.sub(r"(?s)<!-- devflow:analysis-status -->.*?<!-- /devflow:analysis-status -->",
                    lambda _: analysis_status_overview(result, manifest["mapping"], docs_root, completed=contents), overview)
                for name, content in contents.items():
                    FileWriteGuard("coordinator", name, str(docs_root)).assert_allowed("coordinator", name)
                    temporary = docs_root / (name + ".tmp")
                    temporary.write_text(content, encoding="utf-8")
                    temporary.replace(docs_root / name)
            except Exception:
                _restore_markdown_snapshot(docs_root, before)
                raise
        # 总览是协调者维护的共享资产：后续模块 collect 会更新分析状态，因此模块
        # 范围运行只绑定自己模块的文档摘要，避免已验收模块被其它模块的收集判为篡改。
        overview_name = "业务流程覆盖总览.md"
        bound_documents = {n for n in contents
                           if manifest["module_filter"] is None or n != overview_name}
        manifest.update({key: submitted[key] for key in ("mode", "parallel", "completed_child_agents", "serial_approval", "execution", "results", "interaction_review")})
        manifest.update(status="collected", degraded=submitted["mode"] == "serial", submission_hash=submission_hash,
            comparison=_source_comparison(project, result, facts, module=manifest["module_filter"], sources_hash=manifest["sources_hash"]),
            result_hashes={i: digest(v) for i, v in submitted["results"].items()},
            document_hashes={n: hashlib.sha256((docs_root / n).read_bytes()).hexdigest() for n in bound_documents},
            host_capability="available" if submitted["mode"] == "native" else "session_reported_unavailable",
            trust_boundary="host-attested" if submitted["mode"] == "native" else "coordinator-attested",
            validation_scope="source-rebuilt-facts-and-canonical-assets",
            # 本次运行最终确认的核对结论；验收后 up_to_date 摘要读取的就是这份记录。
            **_collected_change_review(submitted))
        write_json(path, manifest)
        print(json.dumps({"run_id": args.run_id, "status": "collected", "manifest": str(path),
                          "source_status": _source_status_payload(project, manifest)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, RuntimeError, SubprocessError) as exc:
        if manifest is not None and path and path.is_file():
            failed = _read_json(path)
            if failed.get("protocol_version") == PROTOCOL_VERSION and failed.get("schema_version") == int(BIZ_FLOW_SCHEMA_VERSION):
                failed.setdefault("collection_errors", []).append(redact(str(exc)))
                if isinstance(submitted, dict):
                    failed.setdefault("rejected_submissions", []).append(redact(submitted))
                write_json(path, failed)
        print(f"ERROR: collect failed: {exc}", file=sys.stderr)
        return 8


def inspect_command(argv):
    """只读查询运行工件，并可在提交前复用 collect 校验。"""
    print("progress stage=inspect", file=sys.stderr)
    return _locked(argv, lambda: _inspect(argv))


def _inspect(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow inspect")
    _project(parser)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--entry")
    parser.add_argument("--module")
    parser.add_argument("--section", choices=("summary", "facts", "gaps", "sources", "results", "impact"), default="summary")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--validate-result", type=Path)
    args = parser.parse_args(argv)
    if args.offset < 0 or args.limit < 1:
        raise ValueError("INSPECT_PAGE_INVALID: offset must be >= 0 and limit must be > 0")
    project, docs_root = _paths(args)
    path = run_path(args.run_id)
    manifest = _read_manifest(path)
    _match_run(project, docs_root, manifest)
    modules = manifest.get("mapping", {}).get("modules", [])
    module_entries = {entry_id for module in modules if not args.module or module.get("name") == args.module
                      for entry_id in module.get("entry_ids", [])}
    if args.module and not module_entries:
        raise ValueError(f"MODULE_NOT_FOUND: {args.module}")
    entry_ids = sorted(module_entries)
    if args.entry:
        if args.entry not in module_entries:
            raise ValueError(f"ENTRY_NOT_FOUND: {args.entry}")
        entry_ids = [args.entry]
    section = args.section
    source_status = _source_status_payload(project, manifest)
    current_head = source_status["head_commit"]
    # impact 是 comparison 的可选键：旧 manifest 没有 comparison 或没有 impact 时按"没有判定"处理，不抛出异常。
    impact = (manifest.get("comparison") or {}).get("impact")
    if section == "summary":
        data = {"run_id": manifest["run_id"], "status": manifest["status"],
                "source_status": {**manifest.get("source_status", {}),
                                  "current_head_commit": current_head, **source_status},
                "target_commit": manifest["source_commit"], "head_commit": current_head,
                "head_drift": current_head != manifest["source_commit"],
                "manifest": str(path), "task_package": str(path.with_suffix(".tasks.json")),
                "entry_count": len(entry_ids), "module_count": len(modules),
                "sources_hash": manifest["sources_hash"], "dependency_source_ids": [record["source_id"] for record in manifest["dependency_sources"]],
                "interaction_status": {entry: interaction_status(manifest["results"][entry]["analysis"])
                    for entry in entry_ids if manifest["results"].get(entry, {}).get("kind") == "analysis"},
                # 影响判定概要：只追加新键，不改动上方已有键；旧 manifest 中没有影响报告时为 None。
                "impact_summary": redact(impact["summary"]) if impact else None,
                "impact_basis": redact(impact["basis"]) if impact else None}
    elif section == "impact":
        # 每一项对应 comparison.impact.entries 中的一个入口判定，字段原样保留；按 entry_id 排序后分页。
        impact_by_id = {item["entry_id"]: item for item in (impact or {}).get("entries", [])}
        values = [redact(impact_by_id[entry_id]) for entry_id in entry_ids if entry_id in impact_by_id]
        data = {"run_id": manifest["run_id"], "section": section,
                "offset": args.offset, "limit": args.limit,
                "total": len(values), "items": values[args.offset:args.offset + args.limit]}
    else:
        values = []
        for entry_id in entry_ids:
            facts = manifest.get("entry_facts", {}).get(entry_id, {})
            if section == "facts":
                values.append({"entry_id": entry_id, "facts": facts})
            elif section == "gaps":
                values.extend({"entry_id": entry_id, **gap} for gap in facts.get("gaps", []))
            elif section == "sources":
                values.extend({"entry_id": entry_id, **source} for source in facts.get("sources", []))
            else:
                if entry_id in manifest.get("results", {}):
                    values.append({"entry_id": entry_id, "result": manifest["results"][entry_id]})
        data = {"run_id": manifest["run_id"], "section": section,
                "offset": args.offset, "limit": args.limit,
                "total": len(values), "items": values[args.offset:args.offset + args.limit]}
    if args.validate_result:
        try:
            submitted = json.loads(args.validate_result.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors = [f"RESULT_INPUT_INVALID: {exc}"]
        else:
            try:
                errors = _validate_submission_result(project, docs_root, manifest, submitted)
            except (OSError, ValueError, KeyError, RuntimeError, SubprocessError, DevflowError) as exc:
                errors = [str(exc)]
        structured = _structured_validation_errors(errors, manifest)
        report = path.with_suffix(f".inspect-{digest(structured)[:12]}.json")
        write_json(report, {"run_id": manifest["run_id"], "result_file": str(args.validate_result),
                            "valid": not structured, "errors": structured})
        data["validation"] = {"valid": not structured, "errors": structured, "report": str(report)}
        if structured:
            print(json.dumps(data, ensure_ascii=False))
            return 1
    print(json.dumps(data, ensure_ascii=False))
    return 0


def check_command(argv):
    print("progress stage=check", file=sys.stderr)
    return _locked(argv, lambda: _check(argv), report_input_gates=True)


def _check(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow check")
    _project(parser)
    parser.add_argument("--stage", choices=("entries", "flows"), default="flows")
    _target_args(parser)
    parser.add_argument("--run-id")
    args = parser.parse_args(argv)
    project, docs = _paths(args)
    try:
        scope = _SCOPE.get()
        if not scope:
            require_version_file(project, "biz-flow")
        if scope and not args.run_id and not scope.candidate_record.exists() and (accepted := _published(scope)):
            print(json.dumps({**accepted, "status": "up_to_date", "stage": args.stage, "errors": [],
                              "mermaid_layout": _layout_status(accepted),
                              "change_review_summary": _change_review_summary(accepted),
                              "gates": workspace.read_json(Path(accepted["verify_report"]))["gates"]}, ensure_ascii=False))
            return 0
        if args.stage == "entries":
            return _check_entry_directory(project, docs, _target(args, docs_root=docs))
        path, manifest = (run_path(args.run_id), _read_manifest(run_path(args.run_id))) if args.run_id else _current_manifest(project)
        _match_run(project, docs, manifest)
        if (scope := _SCOPE.get()) is not None and manifest["status"] == "accepted" and manifest["module_filter"] is None and manifest["purpose"] == "generate":
            accepted = workspace.read_accepted(scope.project, scope.service, target=scope.target, run_id=manifest["run_id"])[0]
            report = workspace.read_json(Path(accepted["verify_report"]))
            print(json.dumps({**accepted, "status": "accepted", "report": accepted["verify_report"], "gates": report["gates"],
                              "errors": [], "verification_runs": manifest["verification_runs"], "stable": True,
                               "mermaid_layout": _layout_status(accepted)}, ensure_ascii=False))
            return 0
        gates, report = [], {}
        errors = _validate_manifest(project, docs, manifest, gates=gates, report=report)
        report_path = path.with_suffix(".check.json")
        write_json(report_path, {"run_id": manifest["run_id"], "gates": gates, "errors": errors, **report})
        print(json.dumps({"run_id": manifest["run_id"], "manifest": str(path),
                          "report": str(report_path), "gates": gates, "errors": errors}, ensure_ascii=False))
        return 1 if errors else 0
    except (ValueError, OSError, KeyError, DevflowError) as exc:
        print(json.dumps({"gates": _failed_input_report(exc), "errors": [str(exc)]}, ensure_ascii=False))
        print(f"ERROR: check failed: {exc}", file=sys.stderr)
        return 1


def verify_command(argv):
    print("progress stage=verify", file=sys.stderr)
    return _locked(argv, lambda: _verify(argv), report_input_gates=True)


def _verify(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow verify")
    _project(parser)
    parser.add_argument("--run-id")
    args = parser.parse_args(argv)
    project, docs = _paths(args)
    gates = []
    try:
        path, manifest = (run_path(args.run_id), _read_manifest(run_path(args.run_id))) if args.run_id else _current_manifest(project)
        _match_run(project, docs, manifest)
        if (scope := _SCOPE.get()) is not None and manifest["status"] == "accepted" and manifest["module_filter"] is None and manifest["purpose"] == "generate":
            accepted = workspace.read_accepted(scope.project, scope.service, target=scope.target, run_id=manifest["run_id"])[0]
            report = workspace.read_json(Path(accepted["verify_report"]))
            print(json.dumps({**accepted, "status": "accepted", "report": accepted["verify_report"], "gates": report["gates"],
                              "errors": [], "verification_runs": manifest["verification_runs"], "stable": True,
                               "mermaid_layout": _layout_status(accepted)}, ensure_ascii=False))
            return 0
        report_path = path.with_suffix(".verify.json")
        previous = manifest.get("verify_digest")
        if manifest.get("verification_report_hash"):
            try:
                if workspace.sha(workspace.read_file(report_path)) != manifest["verification_report_hash"]:
                    previous = None
            except (OSError, DevflowError):
                previous = None
        report = {}
        errors = _validate_manifest(project, docs, manifest, gates=gates, report=report)
        write_json(report_path, {"run_id": manifest["run_id"], "gates": gates, "errors": errors, **report})
        if errors:
            if (manifest.get("status") == "verified" and manifest.get("project_root") == str(project)
                    and manifest.get("docs_root") == str(docs) and not validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, manifest)):
                manifest.update(status="collected", verification_runs=0)
                manifest.pop("verify_digest", None)
                manifest.pop("verification_report_hash", None)
                write_json(path, manifest)
            print(json.dumps({"run_id": manifest["run_id"], "manifest": str(path),
                              "report": str(report_path), "gates": gates, "errors": errors}, ensure_ascii=False))
            print("ERROR: verify failed: " + "; ".join(errors), file=sys.stderr)
            return 1
        value = layout.verification_digest(manifest, report.get("layout"))
        manifest["verification_runs"] = manifest["verification_runs"] + 1 if previous == value else 1
        manifest.update(status="accepted" if manifest["status"] == "accepted" else "verified", verify_digest=value)
        if "layout" in report:
            manifest["verification_report_hash"] = workspace.sha(workspace.read_file(report_path))
        write_json(path, manifest)
        print(json.dumps({"run_id": manifest["run_id"], "verification_runs": manifest["verification_runs"],
            "canonical_facts_verified": True, "stable": manifest["verification_runs"] >= 2,
            "gates": gates, "report": str(report_path), "manifest": str(path)}))
        return 0
    except (ValueError, OSError, KeyError, DevflowError) as exc:
        print(json.dumps({"gates": gates or _failed_input_report(exc), "errors": [str(exc)]}, ensure_ascii=False))
        print(f"ERROR: verify failed: {exc}", file=sys.stderr)
        return 1


def accept_command(argv):
    print("progress stage=accept", file=sys.stderr)
    return _locked(argv, lambda: _accept(argv), publish=True)


def _accept(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow accept")
    _project(parser)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--confirm-deletions", action="store_true")
    args = parser.parse_args(argv)
    project, docs = _paths(args)
    scope = _SCOPE.get()
    try:
        path = run_path(args.run_id)
        manifest = _read_manifest(path)
        _match_run(project, docs, manifest)
        if scope:
            scope.recheck()
        if manifest.get("status") != "verified" or manifest["verification_runs"] < 2:
            raise ValueError("TWO_STABLE_VERIFY_RUNS_REQUIRED")
        require_layout = manifest["purpose"] == "generate"
        if require_layout:
            workspace.verified_layout(path.with_suffix(".verify.json"), manifest)
        errors = _validate_manifest(project, docs, manifest, reuse_only=require_layout)
        if errors:
            raise ValueError("; ".join(errors))
        source_root = source_path(args.run_id)
        files = []
        # Cleanup must succeed before changing the accepted source baseline.
        if io_path(source_root).is_dir():
            files = [p.relative_to(io_path(source_root)).as_posix() for p in snapshot_files(source_root)]
            try:
                shutil.rmtree(io_path(source_root))
                if manifest["dependency_sources"]:
                    clean_dependencies(args.run_id)
            except (OSError, ValueError):
                # Restore a partially removed snapshot from its fixed commit for retry.
                snapshot_sources(project, manifest["source_commit"], files, args.run_id)
                if manifest["dependency_sources"]:
                    restore_dependencies(project, manifest["source_commit"], files, args.run_id, manifest["dependency_sources"])
                raise
        # A module-filtered run cannot advance the whole project's baseline.
        covered = set(manifest["entry_facts"])
        full = (manifest["purpose"] == "generate" and manifest["module_filter"] is None
                and covered == {i for m in manifest["mapping"]["modules"] for i in m["entry_ids"]})
        if scope and full:
            try:
                workspace.publish(scope, manifest, path, confirm_deletions=args.confirm_deletions)
            except BaseException:
                if not scope.recovery.exists() and not io_path(source_root).is_dir():
                    snapshot_sources(project, manifest["source_commit"], files, args.run_id)
                    if manifest["dependency_sources"]:
                        restore_dependencies(project, manifest["source_commit"], files, args.run_id, manifest["dependency_sources"])
                raise
            try:
                shutil.rmtree(scope.candidate.parent)
            except OSError as exc:
                print(f"WARNING: 已验收，候选清理失败 {scope.candidate.parent}: {exc}", file=sys.stderr)
            print(json.dumps({"run_id": args.run_id, "status": "accepted", "manifest": str(path),
                "report": str(path.with_suffix(".verify.json")), "version_lock": str(scope.version),
                "docs_root": str(scope.docs()), "services": list(scope.services), "full_scope_accepted": True,
                "overall_status": "success", "accepted_modules": [module["name"] for module in manifest["mapping"]["modules"]],
                "blocked_modules": []}, ensure_ascii=False))
            return 0
        if full:
            _write_recorded_commit(docs, manifest["source_commit"])
            version = _version_lock_path(docs)
            manifest["protected_hashes"][version.relative_to(project).as_posix()] = hashlib.sha256(version.read_bytes()).hexdigest()
            # 与工作区发布一致：单仓验收也保存验收报告字节摘要，供下游严格核对。
            manifest["accepted_report_hash"] = workspace.sha(workspace.read_file(path.with_suffix(".verify.json")))
        manifest["status"] = "accepted"
        manifest["accepted_version_hash"] = _version_hash(docs)
        manifest["snapshot_cleaned"] = True
        write_json(path, manifest)
        print(json.dumps({"run_id": args.run_id, "status": "accepted", "manifest": str(path),
                          **_delivery_summary(manifest)}, ensure_ascii=False))
        return 0
    except (ValueError, OSError, KeyError, DevflowError) as exc:
        print(f"ERROR: accept failed: {exc}", file=sys.stderr)
        return 8


def clean_command(argv):
    return _locked(argv, lambda: _clean(argv), clean=True)


def _clean(argv):
    parser = argparse.ArgumentParser(prog="devflow biz-flow clean")
    _project(parser)
    parser.add_argument("--run-id")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    if args.run_id and args.all:
        parser.error("provide at most one of --run-id or --all")
    root = (state_root() / "biz-flow").resolve()
    if not root.is_dir():
        print(json.dumps({"removed": 0, "state_root": str(root)}, ensure_ascii=False))
        return 0
    scope = _SCOPE.get()

    def belongs(path):
        binding = _read_json(path).get("workspace", {})
        if scope:
            return (binding.get("project_root") == str(scope.project)
                    and binding.get("repository") == str(scope.source) and scope.service in binding.get("services", []))
        return not binding

    manifests = {path.stem: path for path in sorted(root.glob("*.json"))
                 if workspace.RUN_ID.fullmatch(path.stem) and not is_alias(path) and belongs(path)}
    if not args.run_id and not args.all:
        runs = [{"run_id": path.stem, "status": _read_json(path).get("status", "unknown"),
                 "manifest": str(path)} for path in manifests.values()]
        print(json.dumps({"runs": runs, "state_root": str(root)}, ensure_ascii=False))
        return 0
    if args.run_id:
        run_path(args.run_id)
        if os.path.lexists(root / (args.run_id + ".json")) and args.run_id not in manifests:
            raise ValueError("RUN_SCOPE_MISMATCH")
    if scope:
        lock = scope.lock_contents(allow_committed=True)
        active = {entry["run_id"] for entry in lock["services"].values()}
        if args.run_id in active:
            raise ValueError("Cannot clean a run referenced by the published biz-flow version")
        targets = []
        identifiers = (set(manifests) - active) if args.all else {args.run_id}
    else:
        targets = [root / name for name in {"scan-cache", "facts-cache", "render-cache"}] if args.all else []
        identifiers = set(manifests) if args.all else {args.run_id}
        if args.all:
            identifiers |= {p.name for p in root.iterdir() if workspace.RUN_ID.fullmatch(p.name)
                            and not (root / f"{p.name}.json").exists()}
    for identifier in sorted(identifiers):
        targets.extend((root / identifier, root / (identifier + ".json"), *root.glob(identifier + ".*.json")))
    removed = 0
    for target in targets:
        if is_alias(io_path(target)) or target.resolve().parent != root:
            print("ERROR: invalid run id", file=sys.stderr)
            return 8
        if target.is_dir():
            if workspace.RUN_ID.fullmatch(target.name):
                # 运行目录可能包含依赖快照；拒绝硬链接别名，链接/junction 本身由 rmtree 删除。
                for file in snapshot_cleanup_files(target):
                    if file.stat().st_nlink != 1:
                        raise ValueError("RUN_PATH_UNSAFE")
            shutil.rmtree(io_path(target))
            removed += 1
        elif target.is_file():
            target.unlink()
            removed += 1
    if scope and args.all and scope.candidate.parent.is_dir():
        for path in snapshot_cleanup_files(scope.candidate.parent):
            if path.stat().st_nlink != 1:
                raise ValueError("CANDIDATE_PATH_UNSAFE")
        shutil.rmtree(scope.candidate.parent)
        removed += 1
    if scope and args.all:
        try:
            discovered = workspace.read_discovery_target(scope.project, scope.service, scope.configuration)
            if discovered and discovered != scope.target:
                other = workspace.resolve_scope(scope.project, scope.service, target=discovered,
                                                configuration=scope.configuration)
                if other.candidate.parent.is_dir():
                    for path in snapshot_cleanup_files(other.candidate.parent):
                        if path.stat().st_nlink != 1:
                            raise ValueError("CANDIDATE_PATH_UNSAFE")
                    shutil.rmtree(other.candidate.parent)
                    removed += 1
        except (DevflowError, OSError, ValueError, SubprocessError):
            pass
        removed += workspace.clear_discoveries(scope)
    print(json.dumps({"removed": removed, "state_root": str(root)}, ensure_ascii=False))
    return 0


# ---- 只读命令 review-changes：按变更文件给出入口与文档模块的反向视图 ----

def _review_test_path(relative: str) -> bool:
    """判断仓库相对路径是否位于测试目录下（只按目录判定，不按文件名判定）。

    测试目录指路径中包含名为 ``test`` / ``tests`` 的目录段（``src/test``、
    ``src/tests`` 自然包含在内），目录名按大小写折叠比较。

    这里刻意不沿用 discovery._exclusion_reason / documents._non_business_reason
    中"文件名以 test / tests / it / architecturetest 结尾"的规则：那条规则用于
    排除入口候选，漏判的代价只是多一个候选；而本命令用它来免除变更核对，漏判
    的代价是真实的业务变更（如 submit.py、audit.py、latest.py）不被核对。两者
    风险方向不同，因此这里只按目录判定，业务目录下以 Test 结尾的文件仍会被核对。
    """
    return bool({"test", "tests"} & {part.casefold() for part in Path(relative.replace("\\", "/")).parts[:-1]})


def _review_non_business(relative: str, excluded_patterns: list[str]) -> bool:
    """保守判定变更文件是否明确属于非业务文件；只有命中下列任一条件才成立。

    - 位于测试目录下（只按目录判定，见 _review_test_path）；
    - 位于 discovery.EXCLUDED_DIRS 列出的目录下；
    - 命中已提交的 .devflow-biz-flow.json 中 exclude 列表的某一项；
    - 后缀属于 _IMPACT_DOCUMENT_SUFFIXES；
    - 是 devflow 自己生成的 biz-flow 文档资产（见 discovery._is_generated_doc_strict，
      只按 docs/biz-flow 目录和版本锁文件名判定，目录名与文件名均取自核心常量）。
      这里刻意比源码扫描范围的 _is_generated_doc 更严格：不按 biz-flow- 文件名前缀
      免除核对，避免把业务代码排除在变更核对之外。
    其余一律不判定为 non_business。reachable 的优先级由调用方保证。
    """
    posix = relative.replace("\\", "/")
    parts = Path(posix).parts
    if any(part.casefold() in _EXCLUDED_DIRS_CASEFOLD for part in parts[:-1]):
        return True
    if _config_excluded(posix, excluded_patterns):
        return True
    return (_review_test_path(posix) or Path(posix).suffix.casefold() in _IMPACT_DOCUMENT_SUFFIXES
            or _is_generated_doc_strict(posix))


def _review_config_excludes(project: Path, target: str | None) -> list[str]:
    """读取固定提交中的 .devflow-biz-flow.json 的 exclude 列表；配置缺失或无效时返回空列表。

    只读：不读取工作区文件，只读取固定提交的内容。
    """
    try:
        raw = committed_text(project, target, ".devflow-biz-flow.json")
    except (OSError, SubprocessError):
        # 配置文件不在固定提交中（git show 失败）时视为没有排除项。
        return []
    try:
        settings = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(settings, dict) or set(settings) != {"exclude"} or not isinstance(settings.get("exclude"), list):
        return []
    return [pattern for pattern in settings["exclude"] if isinstance(pattern, str)]


def _review_baseline(project: Path, scope) -> tuple[str | None, str | None, dict | None]:
    """返回 (基线提交, 已验收运行 ID, 已验收运行清单)；没有可用基线时三者均为 None。

    QA 工作区模式从版本锁中该服务的条目读取；非 QA 模式沿用 _source_comparison
    的做法，从版本锁的 source.git_commit 读取，并在状态目录中查找与基线提交
    匹配、修改时间最新的已验收运行清单（经 _read_manifest 校验协议与 schema）。
    """
    if scope is not None:
        entry = scope.lock_contents(allow_committed=True)["services"].get(scope.primary, {})
        if entry.get("repository") != str(scope.source):
            return None, None, None
        baseline, run_id = entry.get("source_commit"), entry.get("run_id")
        try:
            manifest = _read_manifest(workspace.state_path(run_id)) if run_id else None
        except (ValueError, OSError, DevflowError):
            manifest = None
        return baseline, run_id, manifest
    baseline = require_version_file(project, "biz-flow")["source"]["git_commit"]
    if baseline is None:
        return None, None, None
    candidates = []
    for path in (state_root() / "biz-flow").glob("*.json"):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name) or is_alias(path):
            continue
        try:
            manifest = _read_manifest(path)
        except (ValueError, OSError):
            continue
        if (manifest.get("project_root") != str(project) or manifest.get("status") != "accepted"
                or manifest.get("source_commit") != baseline):
            continue
        candidates.append((path.stat().st_mtime_ns, path, manifest))
    if not candidates:
        return baseline, None, None
    _, path, manifest = max(candidates, key=lambda item: item[0])
    return baseline, manifest["run_id"], manifest


def _review_impact(target: str, changes, entry_facts: dict, mapping: dict, excluded_patterns: list[str]) -> dict:
    """把基线到目标的文件差异映射到入口与文档模块，生成变更核对报告。

    relation 判定（reachable 优先）：
    - reachable：文件出现在某入口的 entry_facts.sources[].file 中；
    - non_business：明确属于测试目录、EXCLUDED_DIRS、.devflow-biz-flow.json
      排除项或文档后缀（见 _review_non_business）；
    - outside_reachable：其余文件一律归入 undetermined_files 交由模型判断，
      不在这里推断为"不影响文档"。
    """
    owners = {entry_id: module for module in mapping.get("modules", []) for entry_id in module.get("entry_ids", [])}
    reachable_by_file: dict[str, set[str]] = {}
    for entry_id, facts in entry_facts.items():
        for source in facts.get("sources", []):
            if source.get("file"):
                reachable_by_file.setdefault(source["file"], set()).add(entry_id)
    # 每个模块的可达集合是其全部入口可达文件的并集，用于判断变更文件是否在模块范围外。
    module_reachable = {module["file"]: {source["file"] for entry_id in module.get("entry_ids", [])
                        for source in entry_facts.get(entry_id, {}).get("sources", []) if source.get("file")}
                        for module in mapping.get("modules", [])}
    file_impacts, review_items, undetermined = [], [], []
    module_changed: dict[str, set[str]] = {}
    module_outside: dict[str, set[str]] = {}
    for relative, change in changes:
        entry_ids = sorted(reachable_by_file.get(relative, set()))
        if entry_ids:
            # reachable 优先：文件被某个入口的静态可达集合覆盖时，不再判定为 non_business。
            relation = "reachable"
        elif _review_non_business(relative, excluded_patterns):
            relation = "non_business"
        else:
            # 扫描范围内但不在任何入口可达集合中的文件由模型判断；扫描范围外的文件
            # 同样没有非业务证据，按保守原则一并归入 undetermined_files，不推断为无影响。
            relation = "outside_reachable"
        modules = sorted({owners[entry_id]["file"] for entry_id in entry_ids if entry_id in owners})
        doc_only = Path(relative).suffix.casefold() in _IMPACT_DOCUMENT_SUFFIXES
        file_impacts.append({"file": relative, "entry_ids": entry_ids, "modules": modules, "relation": relation})
        if relation == "outside_reachable":
            undetermined.append(relative)
        if relation != "non_business" and not doc_only:
            # 核对项 ID 由目标提交与文件路径直接拼接后取 SHA-256 前 16 位，稳定且可去重。
            review_items.append({"item_id": "CR-" + hashlib.sha256((target + relative).encode("utf-8")).hexdigest()[:16],
                                 "file": relative, "entry_ids": entry_ids, "modules": modules})
        if relation == "non_business" or doc_only:
            continue
        for entry_id in entry_ids:
            module_changed.setdefault(owners[entry_id]["file"], set()).add(entry_id)
        for module_file, reachable in module_reachable.items():
            if relative not in reachable:
                module_outside.setdefault(module_file, set()).add(relative)
    module_impacts = []
    for module in mapping.get("modules", []):
        module_file = module["file"]
        changed_ids = sorted(module_changed.get(module_file, set()))
        outside = sorted(module_outside.get(module_file, set()))
        # 范围外变化文件需要模型逐入口判断：尚未被可达变化覆盖的入口按未决列出。
        undetermined_ids = sorted(set(module.get("entry_ids", [])) - set(changed_ids)) if outside else []
        module_impacts.append({"module": module_file, "changed_entry_ids": changed_ids,
                               "undetermined_entry_ids": undetermined_ids, "outside_changed_files": outside})
    return {"changed_files": [{"file": relative, "change": change,
                               "doc_only": Path(relative).suffix.casefold() in _IMPACT_DOCUMENT_SUFFIXES}
                              for relative, change in changes],
            "file_impacts": file_impacts, "module_impacts": module_impacts,
            "undetermined_files": sorted(undetermined), "review_items": review_items}


def review_changes_command(argv: list[str]) -> int:
    print("progress stage=review-changes", file=sys.stderr)
    return _review_changes(argv)


def _review_changes(argv: list[str]) -> int:
    """只读核对基线到目标的变更文件；不写项目文件、版本锁或运行清单。"""
    parser = argparse.ArgumentParser(prog="devflow biz-flow review-changes")
    _project(parser)
    parser.add_argument("--commit")
    parser.add_argument("--run-id")
    args = parser.parse_args(argv)
    try:
        project = qa_workspace.local_path(args.project)
        configuration = qa_workspace.load_workspace(project, required=False)
        # 与 _locked 的判定一致：提供 --service 或检测到测试仓映射时按 QA 工作区模式解析。
        scope = None
        if args.service or configuration is not None:
            if not args.service:
                raise ValueError("独立测试仓的 biz-flow 命令需要 --service <服务ID>")
            scope = workspace.resolve_scope(project, args.service, target=args.commit, configuration=configuration)
            source, target = scope.source, scope.target
        else:
            source = project
            target = git_info(project, args.commit).target
        if args.run_id and not workspace.RUN_ID.fullmatch(args.run_id):
            raise ValueError("RUN_ID_INVALID")
        # 目标提交先于基线解析：回退基线需要比较目标与已验收提交是否相同。
        baseline, accepted_run, manifest = _review_baseline(project, scope)
        if args.run_id and args.run_id != accepted_run:
            raise ValueError("RUN_SCOPE_MISMATCH: --run-id 必须是版本锁引用的已验收运行")
        if baseline is not None and target == baseline:
            # 回顾视图：读取该已验收运行清单记录的上一基线，输出上一次验收所核对的变化。
            previous = ((manifest or {}).get("comparison") or {}).get("baseline_commit")
            if isinstance(previous, str) and previous:
                baseline, kind = previous, "previous_accepted"
            else:
                baseline, kind = None, "unavailable"
        else:
            kind = "accepted" if baseline is not None else "unavailable"
        # 没有基线时不做 git diff，也不推断任何变更；差异信息只来自一次 git diff。
        changed, diff_error = changed_file_changes(source, baseline, target) if baseline is not None else ([], None)
        if diff_error is not None:
            # 差异失败不能当作"没有变化"：明确报错且不写 review 报告。
            raise ValueError("DIFF_UNAVAILABLE: 无法获取基线到目标的文件差异；" + redact(str(diff_error)))
        entry_facts = (manifest or {}).get("entry_facts") or {}
        mapping = (manifest or {}).get("mapping") or {}
        review = redact({"baseline_commit": baseline, "target_commit": target, "baseline_kind": kind,
                         **_review_impact(target, changed, entry_facts, mapping, _review_config_excludes(source, target))})
        errors = validate_schema(BIZ_FLOW_CHANGE_REVIEW_SCHEMA, review)
        if errors:
            raise ValueError("CHANGE_REVIEW_INVALID: " + "; ".join(errors))
        # 没有已验收运行时用目标提交前 32 位作为文件名标识，避免覆盖其它目标的结果。
        # 文件名带 .changes：prepare 冻结的核对报告占用 <run_id>.review.json（up_to_date 摘要读取它），
        # 两者内容不同，本命令必须使用独立文件名，避免覆盖后破坏只读性。
        identifier = accepted_run or target[:32]
        review_path = state_root() / "biz-flow" / f"{identifier}.changes.review.json"
        write_json(review_path, review)
        print(json.dumps({**review, "review_path": str(review_path), "artifact_path": str(review_path)}, ensure_ascii=False))
        return 0
    except (RuntimeError, ValueError, OSError, KeyError, TypeError, SubprocessError, DevflowError) as exc:
        print(f"ERROR: review-changes failed: {redact(str(exc))}", file=sys.stderr)
        return 8


def main(argv=None):
    commands = {"init": init_command, "discover": discover_command, "prepare": prepare_command,
        "collect": collect_command, "inspect": inspect_command, "check": check_command, "verify": verify_command, "accept": accept_command,
        "clean": clean_command, "review-changes": review_changes_command}
    args = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="devflow biz-flow")
    parser.add_argument("command", nargs="?", choices=tuple(commands))
    if not args or args[0] in {"-h", "--help"}:
        parser.parse_args(args)
        return 0
    if args[0] not in commands:
        parser.error(f"unsupported command: {args[0]}")
    if args[0] == "clean":
        try:
            return clean_command(args[1:])
        except (ValueError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 8
    return commands[args[0]](args[1:])
