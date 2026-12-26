"""独立测试仓的业务文档候选、发布及跨领域验收读取。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from collections import Counter
from pathlib import Path

from ..core import artifacts, qa_workspace
from ..core.errors import DevflowError, ExitCode
from ..core.redaction import redact
from ..core.schema import BIZ_FLOW_HANDOFF_SCHEMA, validate_schema
from . import layout
from .documents import _is_chinese_module_filename
from .evidence import ADAPTER_VERSION, digest
from .host import SUBMISSION_FIELDS, validate_execution, validate_package, validate_interaction_reviews
from .paths import is_alias
from .validation import validate_entry_analysis
from .interactions import interaction_status

OVERVIEW = "业务流程覆盖总览.md"
FLOW_GATES = ("input_contract", "entry_reconciliation", "business_copy", "markdown_structure", "mermaid_render")
GATES = frozenset(FLOW_GATES)
LAYOUT_GATES = (*FLOW_GATES, "mermaid_layout")
RUN_ID = re.compile(r"[0-9a-f]{32}\Z")
DISCOVERY_DIR = "discovery"
DISCOVERY_SCHEMA_VERSION = 1


def fail(message, code="BIZ_FLOW_CONFLICT"):
    raise DevflowError(code, message, ExitCode.GATE_FAILED)


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def read_file(path: Path) -> bytes:
    path = qa_workspace.local_path(path)
    if not path.is_file() or path.stat().st_nlink != 1:
        fail(f"需要独占的普通文件：{path}")
    return path.read_bytes()


def read_json(path: Path) -> dict:
    try:
        value = json.loads(read_file(path))
    except (UnicodeError, ValueError) as exc:
        raise DevflowError("BIZ_FLOW_CONFLICT", f"无效的 biz-flow JSON：{path}", ExitCode.GATE_FAILED) from exc
    if not isinstance(value, dict):
        fail(f"无效的 biz-flow JSON：{path}")
    return value


def state_path(run_id: str) -> Path:
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        fail("biz-flow 运行 ID 无效")
    return qa_workspace.local_path(artifacts.state_root() / "biz-flow" / f"{run_id}.json")


def _document_name(name: str) -> bool:
    return name == OVERVIEW or _is_chinese_module_filename(name)


def _scope_binding(project: Path, configuration: qa_workspace.Workspace, service: str) -> dict:
    """按已提交映射解析服务对应的仓库绑定；不读取业务仓 HEAD。"""
    project = qa_workspace.local_path(project)
    service = qa_workspace.service_id(service)
    if service not in configuration.repositories:
        fail(f"已提交映射缺少服务：{service}")
    selected = Path(configuration.repositories[service])
    services = tuple(sorted(key for key, path in configuration.repositories.items() if Path(path) == selected))
    source = Path(configuration.repositories[services[0]])
    return {"project_root": str(project), "project_commit": configuration.commit,
            "configuration_digest": configuration.digest, "repository": str(source),
            "primary_service": services[0], "services": list(services)}


@dataclass(frozen=True)
class Scope:
    project: Path
    configuration: qa_workspace.Workspace
    service: str
    source: Path
    services: tuple[str, ...]
    target: str

    @property
    def primary(self) -> str:
        return self.services[0]

    @property
    def version(self) -> Path:
        return qa_workspace.local_path(artifacts.version_file(self.project, "biz-flow"))

    @property
    def recovery(self) -> Path:
        return qa_workspace.local_path(self.project / ".dsh-tmp/biz-flow/recovery.json")

    def docs(self, service: str | None = None) -> Path:
        return qa_workspace.local_path(self.version.parent / (service or self.service))

    def binding(self) -> dict:
        return _scope_binding(self.project, self.configuration, self.service)

    @property
    def candidate(self) -> Path:
        key = digest({**self.binding(), "source_commit": self.target})[:32]
        return qa_workspace.local_path(self.project / ".dsh-tmp/biz-flow" / key / "docs")

    @property
    def candidate_record(self) -> Path:
        return qa_workspace.local_path(self.candidate.with_name("published-inputs.json"))

    def recheck(self):
        current = qa_workspace.load_workspace(self.project)
        if current != self.configuration:
            fail("测试仓提交或已提交映射已变化，请重新准备")
        ref = qa_workspace.source_commit(current, self.service, self.target)
        if ref != self.target:
            fail(f"业务仓目标提交 {self.target} 不可再核验，请重新准备")

    def check_recovery(self):
        if self.recovery.exists():
            fail(f"biz-flow 发布尚待恢复：{self.recovery}")

    def lock_contents(self, *, allow_committed=False) -> dict:
        self.check_recovery()
        if not self.version.exists():
            fail(f"biz-flow 版本锁缺失：{self.version}", "BIZ_FLOW_MISSING")
        raw = read_file(self.version)
        value = artifacts.require_version_file(self.project, "biz-flow")
        if json.loads(raw) != value:
            fail("biz-flow 版本锁在读取期间发生变化")
        services = value.get("services")
        latest = value.get("published_run_id")
        if (not isinstance(services, dict) or set(value) != {*artifacts.version_metadata("biz-flow"), "services", "published_run_id"}
                or bool(services) != (latest is not None) or any(not _valid_entry(row) for row in services.values())):
            fail(f"biz-flow 版本锁格式不受支持，请先核对迁移：{self.version}")
        if latest:
            path = state_path(latest)
            if not path.exists() and allow_committed:
                # 新克隆可从字节一致的已提交版本重新验收，该版本本身不能供下游读取。
                committed = qa_workspace.git(self.project, "show", f"{self.configuration.commit}:{artifacts.VERSION_FILES['biz-flow']}")
                if raw == committed:
                    return value
            if not path.exists():
                fail("biz-flow 缺少最近发布的本机验收记录", "BIZ_FLOW_UNACCEPTED")
            previous = read_json(path)
            if (previous.get("status") != "accepted" or previous.get("run_id") != latest
                    or previous.get("workspace", {}).get("project_root") != str(self.project)
                    or previous.get("accepted_version_hash") != sha(raw)
                    or validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, previous)):
                fail(f"整份 biz-flow 版本锁与最近一次发布不一致：{self.version}")
        return value

    def scoped_version_hash(self) -> str:
        entries = self.lock_contents(allow_committed=True)["services"]
        return digest({service: entries.get(service) for service in self.services})


def resolve_scope(project: Path, service: str, *, target=None, frozen=None, configuration=None) -> Scope:
    project = qa_workspace.local_path(project)
    config = configuration or qa_workspace.load_workspace(project)
    service = qa_workspace.service_id(service)
    binding = _scope_binding(project, config, service)
    if frozen:
        target = frozen["source_commit"]
        if not frozen.get("workspace"):
            fail("运行缺少独立测试仓绑定，请重新准备")
        commit = qa_workspace.source_commit(config, service, target)
    else:
        commit = qa_workspace.source_commit(config, service, target)
    services = tuple(binding["services"])
    source = Path(binding["repository"])
    scope = Scope(project, config, service, source, services, commit)
    if frozen:
        verify_scope(scope, frozen)
    return scope


def discovery_path(project: Path, service: str, configuration: qa_workspace.Workspace) -> Path:
    """discover 冻结目标的共享状态记录路径；键含项目、服务与已提交映射绑定。"""
    binding = _scope_binding(project, configuration, service)
    key = digest({"kind": "biz-flow.discovery", "service": qa_workspace.service_id(service), **binding})[:32]
    return qa_workspace.local_path(artifacts.state_root() / "biz-flow" / DISCOVERY_DIR / f"{key}.json")


def record_discovery(scope: Scope) -> Path:
    """记录本次 discover 固定的完整提交 SHA；后续阶段未传 --commit 时沿用。"""
    path = discovery_path(scope.project, scope.service, scope.configuration)
    return artifacts.write_json(path, {"schema_version": DISCOVERY_SCHEMA_VERSION, "service": scope.service,
                                       "source_commit": scope.target, **scope.binding()})


def read_discovery_target(project: Path, service: str, configuration: qa_workspace.Workspace) -> str | None:
    """读取与当前项目、服务、映射绑定一致的 discover 目标；不匹配或记录损坏时忽略。"""
    try:
        project = qa_workspace.local_path(project)
        service = qa_workspace.service_id(service)
        path = discovery_path(project, service, configuration)
        if is_alias(path) or not path.is_file():
            return None
        value = read_json(path)
        binding = _scope_binding(project, configuration, service)
    except (DevflowError, OSError, ValueError):
        return None
    if (value.get("schema_version") != DISCOVERY_SCHEMA_VERSION or value.get("service") != service
            or any(value.get(key) != expected for key, expected in binding.items())):
        return None
    target = value.get("source_commit")
    return target if isinstance(target, str) and qa_workspace.SHA.fullmatch(target) else None


def clear_discoveries(scope: Scope) -> int:
    """clean --all 时只删除属于该测试仓项目与服务的发现记录。"""
    root = qa_workspace.local_path(artifacts.state_root() / "biz-flow" / DISCOVERY_DIR)
    if not root.is_dir():
        return 0
    resolved_root = root.resolve()
    removed = 0
    for path in sorted(root.glob("*.json")):
        try:
            if is_alias(path) or path.resolve().parent != resolved_root:
                continue
            value = read_json(path)
        except (DevflowError, OSError, ValueError):
            continue
        if value.get("project_root") == str(scope.project) and value.get("service") == scope.service:
            path.unlink()
            removed += 1
    try:
        root.rmdir()
    except OSError:
        pass
    return removed


def verify_scope(scope: Scope, manifest: dict):
    binding = manifest.get("workspace")
    if (not isinstance(binding, dict) or any(binding.get(key) != value for key, value in scope.binding().items())
            or manifest.get("project_root") != str(scope.source) or manifest.get("docs_root") != str(scope.candidate)
            or manifest.get("source_commit") != scope.target):
        fail("运行与当前测试仓、服务、业务仓或目标提交不匹配")


def _valid_entry(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"repository", "source_commit", "run_id", "primary_service", "document_hashes", "sources_hash"}
            and all(isinstance(value.get(k), str) and value[k] for k in ("repository", "primary_service"))
            and isinstance(value["source_commit"], str) and qa_workspace.SHA.fullmatch(value["source_commit"])
            and isinstance(value["sources_hash"], str) and re.fullmatch(r"[0-9a-f]{64}", value["sources_hash"])
            and isinstance(value["run_id"], str) and RUN_ID.fullmatch(value["run_id"])
            and isinstance(value["document_hashes"], dict) and OVERVIEW in value["document_hashes"]
            and all(_document_name(name) and isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                    for name, value in value["document_hashes"].items()))


def _owned_documents(root: Path, entry: dict | None) -> dict[str, str]:
    if entry:
        hashes = entry["document_hashes"]
        if any(sha(read_file(root / name)) != value for name, value in hashes.items()):
            fail(f"已验收文档被修改：{root}")
        return hashes
    # 迁移导入资料可作为候选种子，需已有总览指令和模块所有权声明。
    overview = root / OVERVIEW
    if not overview.exists():
        return {}
    data = read_file(overview)
    if not data.startswith("# 业务流程覆盖总览".encode()) or b"<!-- devflow:machine-map -->" not in data:
        fail(f"总览文件所有权无法确认：{overview}")
    output = {OVERVIEW: sha(data)}
    directives = re.findall(r'<!--\s*devflow:module\s+name="([^"]+)"\s+file="([^"]+)"\s+entries="[^"]*"\s*-->', data.decode("utf-8"))
    for owner, name in directives:
        if not _document_name(name) or name == OVERVIEW:
            fail(f"迁移资料的模块路径不安全：{name}")
        content = read_file(root / name)
        if f"<!-- biz-flow-module: {owner} -->".encode() not in content:
            fail(f"迁移资料的模块所有权无法确认：{name}")
        output[name] = sha(content)
    return output


def published_inputs(scope: Scope) -> dict:
    entries = scope.lock_contents(allow_committed=True)["services"]
    return {service: _owned_documents(scope.docs(service), entries.get(service)) for service in scope.services}


def seed_candidate(scope: Scope):
    if scope.candidate_record.exists():
        return
    inputs = published_inputs(scope)
    overview_owner = next((service for service, hashes in inputs.items() if set(hashes) - {OVERVIEW}), scope.primary)
    scope.candidate.mkdir(parents=True, exist_ok=False)
    try:
        for service, hashes in inputs.items():
            for name, value in hashes.items():
                if name == OVERVIEW and service != overview_owner:
                    continue
                destination = scope.candidate / name
                if destination.exists():
                    fail(f"同仓候选中出现重名模块：{name}")
                content = read_file(scope.docs(service) / name)
                if sha(content) != value:
                    fail(f"候选复制时正式文档发生变化：{name}")
                destination.write_bytes(content)
        artifacts.write_json(scope.candidate_record, inputs)
    except BaseException:
        shutil.rmtree(scope.candidate)
        raise


def assert_candidate_safe(scope: Scope):
    if not scope.candidate.is_dir():
        return
    for path in scope.candidate.iterdir():
        read_file(path)


def _report(path: Path, run_id: str, *, require_layout=False) -> tuple[dict, str]:
    body = read_file(path)
    report = json.loads(body)
    if not isinstance(report, dict):
        fail("无效的 biz-flow 验证报告")
    modern = report.get("report_version") == layout.REPORT_VERSION
    if ("report_version" in report and not modern) or (require_layout and not modern):
        fail("biz-flow 验收缺少新版几何验证报告")
    if modern and not layout.passed(report.get("layout")):
        fail("biz-flow 几何验证报告缺失或未通过")
    expected = frozenset(LAYOUT_GATES) if modern else GATES
    gates = report.get("gates")
    if (not isinstance(gates, list) or len(gates) != len(expected) or report.get("run_id") != run_id or report.get("errors") != []
            or any(not isinstance(gate, dict) or gate.get("executed") is not True or gate.get("passed") is not True
                   or gate.get("errors") != [] for gate in gates) or {gate.get("gate") for gate in gates} != expected):
        fail("完整 biz-flow 验收要求该报告版本的全部检查实际执行且通过")
    return report, sha(body)


def verified_layout(path: Path, manifest) -> dict:
    report, checksum = _report(path, manifest["run_id"], require_layout=True)
    if (manifest.get("verification_report_hash") != checksum
            or manifest.get("verify_digest") != layout.verification_digest(manifest, report["layout"])):
        fail("biz-flow 验证报告摘要不一致，请重新执行 verify")
    return report["layout"]


def _complete(manifest, geometry=None):
    modules = manifest["mapping"]["modules"]
    ids = {entry for module in modules for entry in module["entry_ids"]}
    hashes = manifest.get("document_hashes", {})
    if (not ids or set(manifest["results"]) != ids or set(manifest["entry_facts"]) != ids
            or set(hashes) != {OVERVIEW, *(module["file"] for module in modules)}
            or not all(_document_name(name) for name in hashes)
            or manifest.get("verify_digest") != layout.verification_digest(manifest, geometry)):
        fail("biz-flow 验收缺少完整入口、模块或两次稳定验证的摘要")
    return hashes


def read_accepted(project: Path, service: str, *, target: str | None = None, run_id: str | None = None) -> tuple[dict, dict[str, bytes], dict]:
    """读取固定源码提交对应的本机全仓验收，供下游只读使用。"""
    try:
        scope = resolve_scope(project, service, target=target)
        version = scope.lock_contents()
        version_bytes = read_file(scope.version)
        if json.loads(version_bytes) != version:
            fail("biz-flow 版本锁在读取期间发生变化")
        records = version["services"]
        record = records.get(service)
        if not record:
            fail(f"服务 {service} 缺少已验收 biz-flow 文档", "BIZ_FLOW_MISSING")
        if record["repository"] != str(scope.source):
            fail("当前业务仓没有对应的 biz-flow 验收", "BIZ_FLOW_UNACCEPTED")
        if record["source_commit"] != scope.target:
            fail("biz-flow 验收与固定源码提交不一致", "BIZ_FLOW_STALE")
        if record["primary_service"] not in scope.services or (run_id is not None and record["run_id"] != run_id):
            fail("biz-flow 验收与请求服务或运行不一致")
        identifier = record["run_id"]
        path = state_path(identifier)
        if not path.exists():
            fail("biz-flow 缺少本机验收记录", "BIZ_FLOW_UNACCEPTED")
        manifest = read_json(path)
        binding = manifest.get("workspace", {})
        primary = record["primary_service"]
        if (not isinstance(binding, dict) or binding.get("project_root") != str(scope.project)
                or binding.get("repository") != str(scope.source)
                or binding.get("primary_service") != primary or service not in binding.get("services", [])
                or manifest.get("project_root") != str(scope.source) or manifest.get("source_commit") != scope.target
                or manifest.get("run_id") != identifier or manifest.get("status") != "accepted"
                or manifest.get("purpose") != "generate" or manifest.get("module_filter") is not None
                or validate_schema(BIZ_FLOW_HANDOFF_SCHEMA, manifest) or manifest["verification_runs"] < 2
                or manifest["errors"] or manifest["adapter_version"] != ADAPTER_VERSION or not manifest.get("snapshot_cleaned")):
            fail("缺少与测试仓和业务仓绑定的完整本机 biz-flow 验收")
        for member in scope.services:
            row = records.get(member)
            if (not row or row["run_id"] != identifier or row["primary_service"] != primary
                    or row["sources_hash"] != manifest["sources_hash"]
                    or manifest.get("accepted_service_hashes", {}).get(member) != digest(row)):
                fail(f"同仓服务 {member} 的验收记录不一致")
            _owned_documents(scope.docs(member), row)
        report_path = path.with_suffix(".verify.json")
        if not report_path.exists():
            fail("biz-flow 缺少本机验证报告", "BIZ_FLOW_UNACCEPTED")
        report, report_hash = _report(report_path, identifier, require_layout=True)
        if (manifest.get("accepted_report_hash") != report_hash
                or manifest.get("verification_report_hash") != report_hash):
            fail("biz-flow 验收报告摘要不一致")
        hashes = _complete(manifest, report.get("layout"))
        if records[primary]["document_hashes"] != hashes:
            fail("主服务文档与全仓验收摘要不一致")
        materials = {name: read_file(scope.docs(primary) / name) for name in hashes}
        if {name: sha(body) for name, body in materials.items()} != hashes:
            fail("验收文档在读取期间发生变化")
        if "layout" in report:
            analyses = {entry: value["analysis"] for entry, value in manifest["results"].items()}
            diagrams = []
            for module in manifest["mapping"]["modules"]:
                markdown = materials[module["file"]].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
                diagrams.extend(layout.diagrams_in(module["file"], markdown, analyses))
            if not layout.covers(report["layout"], diagrams):
                fail("biz-flow 几何报告未覆盖已发布文档及图形")
        submitted = {key: manifest[key] for key in SUBMISSION_FIELDS}
        package = qa_workspace.local_path(path.with_suffix(".tasks.json"))
        if not package.exists():
            fail("biz-flow 缺少本机验收任务包", "BIZ_FLOW_UNACCEPTED")
        read_file(package)
        package_errors = validate_package(manifest)
        if any(error.startswith("DOCUMENT_BODY_DIGEST_VERSION_UNSUPPORTED") for error in package_errors):
            fail("旧正文摘要算法的验收只作历史留档，请重新 discover/prepare", "BIZ_FLOW_UNACCEPTED")
        if (package_errors or validate_execution(manifest, submitted)
                or manifest.get("submission_hash") != digest(submitted)
                or validate_interaction_reviews(manifest, submitted)):
            fail("biz-flow 任务包或执行回执失效")
        if any(value.get("kind") != "analysis" or validate_entry_analysis(value["analysis"],
                manifest["entry_facts"][entry], sources_hash=manifest["sources_hash"])
                for entry, value in manifest["results"].items()):
            fail("biz-flow 可达交互取证或阅读图对账失效")
        if any(digest(value) != manifest.get("result_hashes", {}).get(key) for key, value in manifest["results"].items()):
            fail("biz-flow 结果摘要不一致")
        if read_file(scope.version) != version_bytes:
            fail("biz-flow 版本锁在读取期间发生变化")
        scope.check_recovery()
        coverage = dict(Counter(interaction_status(value["analysis"]) for value in manifest["results"].values()))
        return ({"run_id": identifier, "version_sha256": digest(record), "version_path": str(scope.version),
                 "verify_report_sha256": report_hash, "verify_report": str(report_path), "manifest": str(path),
                  "verify_digest": manifest["verify_digest"], "mapping_hash": manifest["mapping_hash"],
                  "sources_hash": manifest["sources_hash"], "interaction_coverage_summary": coverage,
                 "document_hashes": hashes, "source_commit": scope.target, "source_root": str(scope.source),
                 "docs_root": str(scope.docs(service)), "primary_docs_root": str(scope.docs(primary))}, materials, manifest["mapping"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DevflowError("BIZ_FLOW_CONFLICT", f"biz-flow 验收材料无效：{exc}", ExitCode.GATE_FAILED) from exc


def _replace(path: Path, content: bytes):
    path = qa_workspace.local_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.devflow-publish.tmp")
    with temporary.open("xb") as stream:
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def publish(scope: Scope, manifest: dict, path: Path, *, confirm_deletions: bool):
    """在项目发布锁内提交同仓全部文档、回执、唯一版本锁。"""
    scope.recheck()
    version = scope.lock_contents(allow_committed=True)
    original_version = read_file(scope.version)
    original_manifest = read_file(path)
    inputs = manifest["workspace"]["published_inputs"]
    if published_inputs(scope) != inputs or scope.scoped_version_hash() != manifest["version_input_hash"]:
        fail("正式 biz-flow 文档或服务版本已变化，请重新准备")
    report, report_hash = _report(path.with_suffix(".verify.json"), manifest["run_id"], require_layout=True)
    if manifest.get("verification_report_hash") != report_hash:
        fail("biz-flow 发布报告摘要不一致")
    hashes = _complete(manifest, report["layout"])
    materials = {name: read_file(scope.candidate / name) for name in hashes}
    if {name: sha(body) for name, body in materials.items()} != hashes:
        fail("biz-flow 候选文档在发布前发生变化")
    entries, changes = {}, {}
    for service in scope.services:
        if service == scope.primary:
            documents = materials
        else:
            links = "\n".join(f"- [{Path(name).stem}](../{scope.primary}/{name})" for name in hashes if name != OVERVIEW)
            documents = {OVERVIEW: (f"# 业务流程覆盖总览\n\nGit 版本：{scope.target}\n\n"
                                     f"同仓入口及分类见[完整总览](../{scope.primary}/{OVERVIEW})。\n\n{links}\n").encode("utf-8")}
        entries[service] = {"repository": str(scope.source), "source_commit": scope.target,
                            "sources_hash": manifest["sources_hash"],
                            "run_id": manifest["run_id"], "primary_service": scope.primary,
                            "document_hashes": {name: sha(body) for name, body in documents.items()}}
        for name in sorted(set(inputs[service]) | set(documents)):
            destination = scope.docs(service) / name
            body = documents.get(name)
            old = read_file(destination) if name in inputs[service] else None
            if old is None and os.path.lexists(destination):
                fail(f"候选与用户文档重名：{destination}")
            if body is None and not confirm_deletions:
                fail(f"请审核删除后使用 --confirm-deletions：{destination}")
            if old != body:
                changes[destination] = (old, body)
    version["services"].update(entries)
    version["published_run_id"] = manifest["run_id"]
    # 与核心 write_json 的编码一致，记录最终整锁摘要和本批各服务条目摘要。
    version_body = (json.dumps(redact(version), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    accepted = {**manifest, "status": "accepted", "snapshot_cleaned": True, "accepted_version_hash": sha(version_body),
                "accepted_service_hashes": {service: digest(entry) for service, entry in entries.items()},
                "accepted_report_hash": report_hash}
    backup = scope.recovery.with_name(f"recovery-{manifest['run_id']}")
    backup.mkdir()
    try:
        for index, (destination, (old, _)) in enumerate(changes.items()):
            if old is not None:
                (backup / f"{index}.previous").write_bytes(old)
        (backup / "version.previous").write_bytes(original_version)
        (backup / "manifest.previous").write_bytes(original_manifest)
        artifacts.write_json(scope.recovery, {"run_id": manifest["run_id"], "backup": str(backup),
                             "files": [{"path": str(dest), "before": sha(old) if old is not None else None,
                                        "after": sha(body) if body is not None else None}
                                       for dest, (old, body) in changes.items()]})
    except BaseException:
        shutil.rmtree(backup)
        raise
    written = []
    new_directories = {path.parent for path in changes if not path.parent.exists()}
    try:
        for destination, (old, body) in changes.items():
            if (read_file(destination) if os.path.lexists(destination) else None) != old:
                fail(f"业务文档在发布期间发生变化：{destination}")
            if body is None:
                destination.unlink()
            else:
                _replace(destination, body)
            written.append(destination)
        for service, row in entries.items():
            _owned_documents(scope.docs(service), row)
        scope.recheck()
        if read_file(scope.version) != original_version:
            fail("版本锁在发布期间发生变化")
        artifacts.write_json(path, accepted)
        artifacts.write_version_file(scope.project, "biz-flow", version)
        if read_file(scope.version) != version_body:
            fail("发布后的 biz-flow 版本锁摘要不一致")
    except BaseException:
        try:
            version_now = read_file(scope.version)
            if version_now == version_body:
                _replace(scope.version, original_version)
            elif version_now != original_version:
                fail("回滚时发现未知的 biz-flow 版本内容")
            if read_file(path) != original_manifest:
                _replace(path, original_manifest)
            for destination in reversed(written):
                old, body = changes[destination]
                if (read_file(destination) if os.path.lexists(destination) else None) != body:
                    fail(f"回滚时发现未知文档：{destination}")
                if old is None:
                    destination.unlink()
                else:
                    _replace(destination, old)
            for directory in new_directories:
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
        except (OSError, DevflowError) as exc:
            raise DevflowError("BIZ_FLOW_CONFLICT", f"biz-flow 回滚未完成：{scope.recovery}", ExitCode.GATE_FAILED,
                               details_path=str(scope.recovery)) from exc
        scope.recovery.unlink()
        shutil.rmtree(backup)
        raise
    scope.recovery.unlink()
    shutil.rmtree(backup)
    return accepted
