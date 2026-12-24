"""冻结 owner 范围并核对真实宿主回执。宿主会话负责派发、取证和审查。"""
from __future__ import annotations

import hashlib
import json
import keyword
import ntpath
import os
import re
import stat
import unicodedata
import uuid
from copy import deepcopy
from pathlib import Path, PureWindowsPath

from ..core.agents import parse_timestamp, validate_active_observations
from ..core.artifacts import ProjectDomainLock, require_version_file, state_root, write_json
from ..core.errors import DevflowError
from ..core.redaction import redact
from ..core.schema import validate_schema
from . import baseline
from .worker_schema import WORKER_SCHEMAS

_DOMAIN = "python-api"
_PACKAGE = "python-api.worker-task-package"
_RESULT = "python-api.worker-result"
_SUBMISSION = "python-api.worker-submission"
_STAGE = "generation"
_IDENTIFIER = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")


def _hash(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def digest(value):
    """任务包、任务与结果使用脱敏后的规范 JSON 计算摘要。"""
    return _hash(redact(value))


def _execution(package, task, submission, *, allow_fixtures=False, require_success=True):
    """校验 worker 的尝试、时间、成功回执及授权方式是否一致。"""
    attempts = submission["attempts"]
    if not attempts or len(attempts) > 3 or [a["attempt"] for a in attempts] != list(range(1, len(attempts) + 1)):
        raise ValueError("worker attempts must be consecutive and bounded")
    for index, attempt in enumerate(attempts):
        final = index == len(attempts) - 1
        if (attempt["status"] == "success" and (not final or attempt["error"])
            or attempt["status"] != "success" and not attempt["error"].strip()):
            raise ValueError("worker attempts require actual errors and at most one final success")
        if attempt["time_source"] == "unavailable" and (attempt["started_at"] or attempt["ended_at"] or attempt["reclaimed_at"]):
            raise ValueError("unavailable worker times must remain empty")
        start, end = [parse_timestamp(attempt[field]) if attempt[field] else None for field in ("started_at", "ended_at")]
        if start and end and start > end:
            raise ValueError("worker observation time order is inconsistent")
        if index and start and attempts[index - 1]["ended_at"] and attempt["time_source"] == attempts[index - 1]["time_source"] and start < parse_timestamp(attempts[index - 1]["ended_at"]):
            raise ValueError("worker retry begins before the previous attempt ended")
        if bool(attempt["reclaimed_at"]) != (attempt["reclaim_state"] == "reclaimed"):
            raise ValueError("worker reclamation state contradicts its observation")
        if attempt["status"] == "spawn_failed" and (attempt["reclaim_state"] == "reclaimed" or attempt["reclaimed_at"]):
            raise ValueError("failed worker startup cannot claim a reclaimed child")
        if attempt["reclaimed_at"] and (not end or parse_timestamp(attempt["reclaimed_at"]) < end or not attempt["tool_references"]):
            raise ValueError("worker reclamation lacks actual completion/tool evidence")
        if package["execution_mode"] == "native":
            spawned = attempt["status"] != "spawn_failed"
            if bool(attempt["child_agent_id"].strip()) != spawned or not attempt["tool_references"] or any(not ref.strip() for ref in attempt["tool_references"]):
                raise ValueError("native worker requires an actual child and session/tool references")
        elif attempt["child_agent_id"] or not package["execution_approval"] or attempt["status"] == "spawn_failed":
            raise ValueError("serial worker requires bound explicit authorization, zero children and no spawn attempts")
    if submission["record_origin"] != "host-attested" and not (allow_fixtures and submission["record_origin"] == "fixture"):
        raise ValueError("fixture records cannot enter real worker acceptance")
    if submission["result"]["attempt"] != attempts[-1]["attempt"] or submission["result_hash"] != digest(submission["result"]):
        raise ValueError("worker result hash or successful attempt does not match")
    if require_success and attempts[-1]["status"] != "success":
        raise ValueError("worker task is incomplete: " + attempts[-1]["status"])


def _reserved(name):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def _identifier(part):
    return bool(_IDENTIFIER.fullmatch(part)) and not keyword.iskeyword(part) and not _reserved(part)


def _portable_name(name):
    return (bool(name) and name == name.strip() and not name.endswith(".") and name.casefold() not in {".git", "__pycache__"}
            and name == unicodedata.normalize("NFC", name) and not _reserved(name) and redact(name) == name
            and not any(ch in '/\\<>:"|?*' or unicodedata.category(ch).startswith("C") for ch in name))


def _kind(scope):
    prefix = scope.split(":", 1)[0]
    return {"scenario": "e2e", "custom": "custom"}.get(prefix, "api")


def scope_paths(scope: str, *, workspace=False) -> tuple[str, ...]:
    """返回冻结任务可写的 QA 相对目录。"""
    if not isinstance(scope, str):
        raise ValueError("worker scope 必须是字符串")
    kind = _kind(scope)
    if kind == "api":
        components = scope.split("/")
        if len(components) != 2 or not all(map(_identifier, components)):
            raise ValueError("API scope 必须是 service/module，使用小写字母、数字和下划线")
        parents = ("contracts", "api") if workspace else ("contracts", "services", "tests/api")
        return tuple(f"{parent}/{scope}" for parent in parents)
    value = scope.partition(":")[2]
    if not workspace:
        if kind == "e2e" and _portable_name(value):
            return (f"scenarios/{value}",)
        raise ValueError("此布局的场景 scope 须使用 scenario:<场景目录原名>")
    service, separator, name = value.partition("/")
    if not separator or not _identifier(service) or not _portable_name(name):
        raise ValueError("场景和任务 scope 须指定主服务及可移植的业务目录名")
    if kind == "e2e":
        if name.isidentifier() and len(name) <= 80:
            return (f"scenarios/{service}/{name}",)
    else:
        from .custom import _NAME

        if _NAME.fullmatch(name):
            return (f"custom/{service}/{name}",)
    raise ValueError("场景或任务名称不符合领域约定")


def _entry(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("worker 路径不能是符号链接或重解析点")
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 or stat.S_ISDIR(info.st_mode):
        return info
    raise ValueError("worker 路径必须是普通文件或目录，不允许硬链接")


def _roots(qa_root):
    qa_root = Path(qa_root).absolute()
    # 保留调用者使用的路径以识别 QA 根别名，再规范化锁键。
    _entry(qa_root)
    qa_root = qa_root.resolve(strict=True)
    if not qa_root.is_dir() or qa_root == qa_root.parent:
        raise ValueError("QA 根必须是项目下现有的目录")
    state = state_root().resolve()
    if state.is_relative_to(qa_root.parent):
        raise ValueError("worker 交接 state 必须位于项目之外")
    return qa_root, state / _DOMAIN / _hash(os.path.normcase(str(qa_root)))[:24]


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("worker JSON 包含重复键")
    return result


def _read(path):
    entry = _entry(path)
    if not stat.S_ISREG(entry.st_mode) or entry.st_size > 10 * 1024 * 1024:
        raise ValueError("worker 交接必须是 10 MiB 以内的 JSON 文件")
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("worker 交接必须是 JSON 对象")
    return value


def _schema(contract, value, *, allow_fixtures=False):
    candidate = value
    if contract == _SUBMISSION and allow_fixtures and value.get("record_origin") == "fixture":
        candidate = {**value, "record_origin": "host-attested"}
    errors = validate_schema(WORKER_SCHEMAS[contract], candidate)
    if errors:
        raise ValueError(f"worker {contract} 格式无效：" + "，".join(errors[:3]))
    result = value["result"] if contract == _SUBMISSION else value
    if contract in {_RESULT, _SUBMISSION}:
        for review in result.get("reviews", []):
            for source in review["sources"]:
                try:
                    baseline._relative(source["file"])
                except DevflowError as exc:
                    raise ValueError("worker 查证来源必须使用安全的相对路径") from exc
                if source.get("end_line", source["line"]) < source["line"]:
                    raise ValueError("worker 查证来源的结束行不得早于起始行")


def _scopes(qa_root, scope, *, workspace):
    paths = scope_paths(scope, workspace=workspace)
    # 单仓的当前业务包与独立测试仓一样使用 contracts + api 布局，不再写旧 services/tests/api。
    if _kind(scope) == "api":
        from .business import active
        if active(qa_root):
            paths = (f"api/{scope}",)
    return [f"{qa_root.name}/{path}" for path in paths]


def _validate_task_scopes(qa_root, tasks):
    workspace = baseline.workspace(qa_root.parent, qa_root)
    if (len({task["task_id"] for task in tasks}) != len(tasks)
            or len({task["scope"].casefold() for task in tasks}) != len(tasks)
            or len({task["kind"] for task in tasks}) != 1
            or any(task["kind"] != _kind(task["scope"]) or
                   task["write_scope"] != _scopes(qa_root, task["scope"], workspace=workspace) for task in tasks)):
        raise ValueError("worker 冻结任务的 scope 或布局无效")


def _inside(path, scopes):
    return any(path.startswith(scope + "/") for scope in scopes)


def _snapshot(qa_root, tasks):
    scopes = [path for task in tasks for path in task["write_scope"]]
    directories = set(scopes)
    for scope in scopes:
        directories.update(parent.as_posix() for parent in Path(scope).parents)
    files, protected = {}, []

    def onerror(exc):
        raise exc

    for directory, dirs, names in os.walk(qa_root.parent, followlinks=False, onerror=onerror):
        for name in dirs + names:
            path = Path(directory, name)
            relative = path.relative_to(qa_root.parent).as_posix()
            entry = _entry(path)
            mode = stat.S_IMODE(entry.st_mode)
            if stat.S_ISDIR(entry.st_mode):
                if relative not in directories and not _inside(relative, scopes):
                    protected.append((relative, "directory", mode))
                continue
            if relative in directories:
                raise ValueError("worker 写目录及其父路径必须是目录")
            with path.open("rb") as stream:
                sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
            if _inside(relative, scopes):
                if redact(relative) != relative:
                    raise ValueError("工件路径含需脱敏的内容")
                files[relative] = sha256
            else:
                protected.append((relative, sha256, mode))
    return files, _hash(sorted(protected))


def _file_rows(files):
    return [{"path": path, "sha256": sha256} for path, sha256 in sorted(files.items())]


def _result(files, package, task, attempt, diagnostics, *, reviews=None):
    before = {row["path"]: row["sha256"] for row in package["baseline_files"]
              if _inside(row["path"], task["write_scope"])}
    after = {path: sha256 for path, sha256 in files.items() if _inside(path, task["write_scope"])}
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    result = {"attempt": attempt, "artifact_hashes": _file_rows(after), "changed_paths": changed, "diagnostics": diagnostics}
    if reviews is not None:
        result["reviews"] = reviews
    return result


def worker_result(qa_root, package, task, *, attempt, diagnostics, reviews=None):
    """读取当前工件，计算结果摘要所需的结构。分析结论由实际 owner 提供。"""
    qa_root, _ = _roots(qa_root)
    _schema(_PACKAGE, package)
    if str(qa_root) != package["qa_root"] or task not in package["tasks"]:
        raise ValueError("worker 任务与项目或冻结包不匹配")
    _validate_task_scopes(qa_root, package["tasks"])
    files, input_hash = _snapshot(qa_root, package["tasks"])
    if input_hash != package["input_hash"]:
        raise ValueError("worker 受保护的源码、共享工件或冻结输入已变更")
    result = _result(files, package, task, attempt, diagnostics, reviews=reviews)
    _schema(_RESULT, result)
    return redact(result)


def prepare_workers(qa_root, scopes, *, mode="native", approval="", stage=_STAGE, validate_baseline=None):
    """冻结作用域。可在同一项目锁中检查既有资产封印。"""
    qa_root, state = _roots(qa_root)
    if stage != _STAGE:
        raise ValueError("worker 仅支持 generation 阶段")
    if mode not in {"native", "serial"} or not isinstance(approval, str) or bool(approval.strip()) != (mode == "serial"):
        raise ValueError("串行 worker 需要本次范围的明确会话授权，原生 worker 不使用串行授权")
    scopes = list(scopes)
    with ProjectDomainLock(qa_root.parent, _DOMAIN):
        require_version_file(qa_root.parent, _DOMAIN, path=qa_root / "contracts/python-api-test-generator-version.json")
        workspace = baseline.workspace(qa_root.parent, qa_root)
        write_scopes = [_scopes(qa_root, scope, workspace=workspace) for scope in scopes]
        if not scopes or len(scopes) != len({scope.casefold() for scope in scopes}):
            raise ValueError("worker 作用域不能为空或重复，每个作用域只有一个写入者")
        kinds = {_kind(scope) for scope in scopes}
        if len(kinds) != 1:
            raise ValueError("API、场景和自定义任务需要分别准备 worker run")
        kind = kinds.pop()
        questions = [{
            "api": "以待核对用例为线索，主动阅读已验收设计、OpenAPI、固定提交源码或已有测试，查明触发条件、实际影响与可观察结果。交付稳定用例 ID、来源和精确断言，或记录已查依据与仍缺的具体事实。",
            "e2e": "逐个核对场景步骤的设计、协议、固定提交证据与资源关联，交付观察、隔离和恢复证据或具体缺口。",
            "custom": "核对业务任务及共享操作，交付参数、实际影响、批量范围、结果保留或恢复依据及具体缺口。",
        }[kind]]
        if validate_baseline is not None:
            validate_baseline(qa_root)
        run_id = uuid.uuid4().hex
        root = state / "runs" / run_id
        tasks = []
        for scope, paths in zip(scopes, write_scopes, strict=True):
            task_id = "W-" + digest([run_id, scope])[:24]
            tasks.append({"task_id": task_id, "scope": scope, "kind": kind, "write_scope": paths,
                          "result_path": f"{task_id}/result.json", "questions": questions})
        files, input_hash = _snapshot(qa_root, tasks)
        package = {"protocol_version": 1, "domain": _DOMAIN, "run_id": run_id, "qa_root": str(qa_root),
                   "execution_mode": mode, "execution_approval": redact(approval), "validation_stage": stage,
                   "input_hash": input_hash, "tasks": tasks, "baseline_files": _file_rows(files),
                   "handoff_root": str(root), "submission_contract": _SUBMISSION,
                   "stop_conditions": ["只写自己被冻结的目录，交接写 state，其他内容只读。",
                                       "生成授权不包含实际业务请求、数据库写入、消息发布或远程测试。",
                                       "共享工作区需要协调者保证单一活动 owner。重新准备前确认旧 owner 已停止。"]}
        if redact(package) != package:
            raise ValueError("worker 任务包的绑定字段需使用可安全记录的路径和引用")
        _schema(_PACKAGE, package)
        package_hash = digest(package)
        active = state / "active-run.json"
        superseded = _read(active)["run_id"] if active.exists() else ""
        write_json(root / "task-package.json", package)
        write_json(root / "manifest.json", {"run_id": run_id, "package_hash": package_hash,
                                             "state": "tasks_prepared", "completed": {}})
        write_json(active, {"run_id": run_id, "package_hash": package_hash})
    return {"run_id": run_id, "task_package": str(root / "task-package.json"), "package_hash": package_hash,
            "host_capability": "unknown", "state": "tasks_prepared", "tasks": len(tasks), "superseded_run_id": superseded}


def _preserve_failures(root, task, submission):
    failures = [attempt for attempt in submission["attempts"] if attempt["status"] != "success"]
    binding = {key: submission[key] for key in ("run_id", "task_id", "package_hash", "task_hash", "input_hash", "record_origin")}
    path = root / f"attempts-{task['task_id']}.json"
    prior = _read(path) if path.exists() else None
    if prior and (prior.get("binding") != binding or failures[:len(prior["attempts"])] != prior["attempts"]):
        raise ValueError("worker retry 必须保留已观察的失败 attempt")
    if failures and (not prior or failures != prior["attempts"]):
        write_json(path, {"binding": binding, "attempts": failures})


def _parallel(tasks, records, mode):
    attempts = {(key, attempt["attempt"]): attempt for key, record in records.items() for attempt in record["attempts"]}
    observations = [observation for record in records.values() for observation in record["active_observations"]]
    parallel = False
    for observation in observations:
        ids = observation["active_task_ids"]
        children = observation["active_child_agent_ids"]
        bindings = dict(zip(ids, children))
        if (mode != "native" or not set(ids) <= tasks or len(ids) != len(children) or
                len(ids) != len(observation["active_attempts"]) or validate_active_observations([observation], bindings)):
            raise ValueError("worker 活动快照的任务、owner 或工具记录无效")
        observed_at = parse_timestamp(observation["observed_at"])
        for key, number in zip(ids, observation["active_attempts"], strict=True):
            if key not in records:
                continue
            attempt = attempts.get((key, number))
            if not attempt or not attempt["child_agent_id"] or attempt["child_agent_id"] != bindings[key]:
                raise ValueError("worker 活动快照引用失效的 owner 或 attempt")
            if attempt["time_source"] == observation["time_source"]:
                if ((attempt["started_at"] and observed_at < parse_timestamp(attempt["started_at"]))
                        or (attempt["ended_at"] and observed_at > parse_timestamp(attempt["ended_at"]))):
                    raise ValueError("worker 活动快照与已知的 attempt 时点矛盾")
        parallel |= set(ids) <= records.keys()

    events = []
    for index, attempt in enumerate(attempts.values()):
        if (attempt["status"] == "spawn_failed" or attempt["time_source"] != "host"
                or not attempt["started_at"] or not attempt["ended_at"]):
            continue
        start, end = map(parse_timestamp, (attempt["started_at"], attempt["ended_at"]))
        if start < end:
            child = attempt["child_agent_id"]
            events += [(start, 1, index, child), (end, -1, index, child)]
    active = set()
    for _, event, _, child in sorted(events):
        if event < 0:
            active.remove(child)
        else:
            if child in active or (active and mode == "serial"):
                raise ValueError("同一 owner 的宿主任务区间重叠")
            active.add(child)
            if len(active) > 10:
                raise ValueError("worker 宿主任务区间显示同时活动的 owner 超过 10 个")
            parallel |= len(active) > 1
    return parallel


def _frozen(qa_root, state, root, run_id, stage):
    active = _read(state / "active-run.json")
    if active.get("run_id") != run_id:
        raise ValueError("worker run 已被后续冻结任务替代")
    package, manifest = _read(root / "task-package.json"), _read(root / "manifest.json")
    _schema(_PACKAGE, package)
    package_hash = digest(package)
    if (package["run_id"] != run_id or package["qa_root"] != str(qa_root) or package["validation_stage"] != stage
            or manifest.get("run_id") != run_id or manifest.get("package_hash") != package_hash
            or active.get("package_hash") != package_hash):
        raise ValueError("worker 冻结包、run、阶段或 manifest 不匹配")
    _validate_task_scopes(qa_root, package["tasks"])
    tasks = {task["task_id"]: task for task in package["tasks"]}
    completed = manifest.get("completed")
    if not isinstance(completed, dict) or not completed.keys() <= tasks.keys():
        raise ValueError("worker manifest 包含未知任务")
    return package, package_hash, manifest, tasks


def _completed_records(root, completed, package, package_hash, tasks, files, *, allow_fixtures=False):
    records = {}
    for key, expected_hash in completed.items():
        record = _read(root / (key + ".json"))
        _schema(_SUBMISSION, record, allow_fixtures=allow_fixtures)
        task = tasks[key]
        if digest(record) != expected_hash or not _bound(package, task, record, package_hash):
            raise ValueError("worker 已收集回执发生变化")
        _execution(package, task, record, allow_fixtures=allow_fixtures)
        result = record["result"]
        if result != _result(files, package, task, result["attempt"], result["diagnostics"], reviews=result.get("reviews")):
            raise ValueError("worker 已收集工件发生变化，需要新 run")
        _check_review_result(package, task, result)
        records[key] = record
    return records


def _bound(package, task, submission, package_hash):
    return (submission["run_id"] == package["run_id"] and submission["task_id"] == task["task_id"]
            and submission["package_hash"] == package_hash and submission["task_hash"] == digest(task)
            and submission["input_hash"] == package["input_hash"])


def _check_review_result(package, task, result):
    # 写目录已与冻结布局对账，业务 API 独占一个包目录。
    qa_name = Path(package["qa_root"]).name
    business_api = task["kind"] == "api" and task["write_scope"] == [f"{qa_name}/api/{task['scope']}"]
    if "reviews" in result and not business_api:
        raise ValueError("worker 查证结论仅用于业务 API 包")
    if result["artifact_hashes"]:
        return
    reviews = result.get("reviews")
    if (not business_api or result["changed_paths"] or not reviews
            or not all(row["status"] in {"unresolved", "conflict", "characterization"} and row["sources"] for row in reviews)):
        raise ValueError("worker 成功回执必须包含实际生成工件，或提交纯缺口业务 API 包的未决查证")


def _collect(qa_root, state, root, scope, run_id, receipt_path, stage, validate_scope, allow_fixtures):
    package, package_hash, manifest, tasks = _frozen(qa_root, state, root, run_id, stage)
    task = next((task for task in tasks.values() if scope == task["scope"]), None)
    if task is None:
        raise ValueError("worker scope 与冻结任务不匹配")
    task_id = task["task_id"]
    completed = manifest["completed"]
    if not receipt_path.absolute().is_relative_to(root):
        raise ValueError("worker receipt 必须位于本 run 的 state 目录内")
    for part in receipt_path.absolute().relative_to(root).parents:
        _entry(root / part)
    if not receipt_path.resolve(strict=True).is_relative_to(root):
        raise ValueError("worker receipt 不能经路径别名跳出本 run")
    submission = redact(_read(receipt_path))
    _schema(_SUBMISSION, submission, allow_fixtures=allow_fixtures)
    if not _bound(package, task, submission, package_hash):
        raise ValueError("worker receipt 的 run/task/输入摘要绑定不一致")
    _execution(package, task, submission, allow_fixtures=allow_fixtures, require_success=False)
    if not all(line.strip() for line in submission["result"]["diagnostics"]):
        raise ValueError("worker result 必须包含实际分析诊断")
    files, input_hash = _snapshot(qa_root, package["tasks"])
    if input_hash != package["input_hash"]:
        raise ValueError("worker 受保护的源码、共享工件或冻结输入已变更")
    result = submission["result"]
    if result != _result(files, package, task, result["attempt"], result["diagnostics"], reviews=result.get("reviews")):
        raise ValueError("worker result 与独占 scope 的实际文件摘要不一致")
    submission_hash = digest(submission)
    previous = completed.get(task_id)
    if previous and previous != submission_hash:
        raise ValueError("worker scope 已收集成功回执，替换需要新 run")
    records = _completed_records(root, completed, package, package_hash, tasks, files, allow_fixtures=allow_fixtures)
    records[task_id] = submission
    parallel = _parallel(set(tasks), records, package["execution_mode"])
    _preserve_failures(root, task, submission)
    if submission["attempts"][-1]["status"] != "success":
        raise ValueError("worker 仍未完成：" + submission["attempts"][-1]["status"])
    _check_review_result(package, task, result)
    if not result["artifact_hashes"] and validate_scope is None:
        raise ValueError("无文件的 worker 查证必须通过领域校验")
    finished = len(records) == len(tasks)
    if validate_scope is not None:
        for key in records if finished else [task_id]:
            checked = records[key]["result"]
            evidence = {"reviews": deepcopy(checked["reviews"])} if "reviews" in checked else {}
            errors = validate_scope(qa_root, tasks[key]["scope"], **evidence)
            if not isinstance(errors, list):
                raise ValueError("worker 领域校验未返回错误清单")
            if errors:
                raise ValueError("worker 领域校验失败：" + "，".join(map(str, errors[:5])))
        current, current_input_hash = _snapshot(qa_root, package["tasks"])
        if current_input_hash != input_hash:
            raise ValueError("worker 领域验收期间的受保护输入发生变化")
        for key, record in records.items():
            checked = record["result"]
            if checked != _result(current, package, tasks[key], checked["attempt"], checked["diagnostics"], reviews=checked.get("reviews")):
                raise ValueError("worker 领域验收期间的已收集工件发生变化")
    passed = finished and validate_scope is not None
    children = sorted({record["attempts"][-1]["child_agent_id"] for record in records.values()} - {""})
    report = {"run_id": run_id, "state": "domain_checks_passed" if passed else "partial",
              "mode": package["execution_mode"], "serial_approval": package["execution_approval"],
              "degraded": package["execution_mode"] == "serial", "parallel": finished and parallel,
              "completed_tasks": len(records), "required_tasks": len(tasks), "results_collected": finished,
              "completed_child_agents": len(children), "child_agent_ids": children,
              "record_origin": "fixture" if any(record["record_origin"] == "fixture" for record in records.values()) else "host-attested",
              "trust_boundary": "structure-and-consistency-only", "coordinator_merge": "pending",
              "permission_enforcement": {key: record["permission_enforcement"] for key, record in records.items()},
              "domain_stage": stage, "test_execution": "not_authorized_by_delegation", "idempotent": bool(previous)}
    write_json(root / (task_id + ".json"), submission)
    write_json(root / "report.json", report)
    write_json(root / "manifest.json", {**manifest, "completed": {**completed, task_id: submission_hash}, "state": report["state"]})
    return {**report, "authority": str(root / "report.json")}


def _run(state, run_id):
    if not isinstance(run_id, str) or not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("worker run_id 必须是 32 位小写十六进制字符")
    return state / "runs" / run_id


def worker_task(qa_root, run_id, scope):
    """持项目锁的调用方可检查活动任务和冻结输入，再执行该 scope 的物化。"""
    qa_root, state = _roots(qa_root)
    root = _run(state, run_id)
    package, _, manifest, tasks = _frozen(qa_root, state, root, run_id, _STAGE)
    task = next((task for task in tasks.values() if scope == task["scope"]), None)
    if task is None or task["task_id"] in manifest["completed"]:
        raise ValueError("worker scope 未准备或已提交成功回执")
    _, input_hash = _snapshot(qa_root, package["tasks"])
    if input_hash != package["input_hash"]:
        raise ValueError("worker 受保护的源码、共享工件或冻结输入已变更")
    return task


def collected_outputs(qa_root, run_id, package_hash):
    """由持有项目锁的协调者复核交接，返回 QA 相对路径的前后内容摘要。"""
    qa_root, state = _roots(qa_root)
    root = _run(state, run_id)
    package, frozen_hash, manifest, tasks = _frozen(qa_root, state, root, run_id, _STAGE)
    if (package_hash != frozen_hash or manifest.get("state") != "domain_checks_passed"
            or manifest["completed"].keys() != tasks.keys()):
        raise ValueError("worker 未完成领域门禁或 package_hash 不一致")
    files, input_hash = _snapshot(qa_root, package["tasks"])
    if input_hash != package["input_hash"]:
        raise ValueError("worker 受保护的源码、共享工件或冻结输入已变更")
    records = _completed_records(root, manifest["completed"], package, frozen_hash, tasks, files)
    _parallel(set(tasks), records, package["execution_mode"])

    def relative(path):
        return Path(path).relative_to(qa_root.name).as_posix()

    return {"run_id": run_id, "package_hash": package_hash, "scopes": [task["scope"] for task in package["tasks"]],
             "write_scopes": [relative(path) for task in package["tasks"] for path in task["write_scope"]],
             "before": {relative(row["path"]): row["sha256"] for row in package["baseline_files"]},
             "after": {relative(path): sha256 for path, sha256 in files.items()},
             "reviews": {tasks[key]["scope"]: record["result"]["reviews"] for key, record in records.items()
                         if "reviews" in record["result"]}}


def check_worker(qa_root, scope, run_id, receipt_path, stage=_STAGE, *, validate_scope=None, allow_fixtures=False):
    """收集指定 scope 的回执。领域回调只读，按需接收 reviews，返回空错误列表表示通过。"""
    qa_root, state = _roots(qa_root)
    root = _run(state, run_id)
    with ProjectDomainLock(qa_root.parent, _DOMAIN):
        try:
            return _collect(qa_root, state, root, scope, run_id, Path(receipt_path), stage, validate_scope, allow_fixtures)
        except (ValueError, OSError) as exc:
            if root.is_dir():
                write_json(root / "errors.json", {"run_id": run_id, "scope": scope, "state": "partial", "error": str(exc)})
            raise
