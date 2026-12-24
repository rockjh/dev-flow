"""从已审核的业务证据生成 E2E 场景，并离线验收工件。"""

from __future__ import annotations

import ast
import hashlib
import json
import keyword
import ntpath
import os
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath, PureWindowsPath
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

import yaml

from ..core.errors import DevflowError, ExitCode
from .e2e.contracts import (
    CONTROL_NAMES, CONTROL_STATUSES, ID_RE, _derived_status, _lookup_value,
    _openapi_operations, _required_protocol_inputs, _write_artifacts,
)
from .e2e.discovery import _git, _secret_errors
from .e2e.document_gate import _UniqueLoader
from .e2e.static_checks import _diagram_errors, _yaml_comment_errors
from .scenario_assets import DEFINITION, LEGACY_DATA as DATA, asset_refs, render
from .scenario_runtime import request_data, step_data, step_pointer
PHASES = ("smoke", "prepare", "business", "observe", "cleanup", "verify")
KEY = re.compile(r"[a-z][a-z0-9_]*\Z")
SCENARIO_NAME = re.compile(r"[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9_]{0,79}\Z")
JSON_PATH = re.compile(r"\$(?:\.[^.\[\]\s]+|\[[0-9]+\])+\Z")
POINTER = re.compile(r"业务数据\.json#/(?:[^~/]+|~[01])+(?:/(?:[^~/]+|~[01])+)*\Z")
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
REQUEST_KEYS = {"path_params", "params", "headers", "omit_headers", "json", "data", "files"}


def _require(ok, message):
    if not ok:
        raise DevflowError("E2E_SCENARIO_GATE_FAILED", message, ExitCode.GATE_FAILED)


def _strict_yaml(path):
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueLoader)
    except (OSError, UnicodeError, yaml.YAMLError):
        _require(False, f"无法读取 YAML 或字段重复：{path.name}")


def _json(path):
    def unique_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("重复的 JSON 字段")
        return result

    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_pairs)
    except (OSError, UnicodeError, ValueError):
        _require(False, f"无法读取 JSON 或字段重复：{path.name}")


def _object(value, required, label, optional=()):
    _require(isinstance(value, dict) and set(required) <= set(value) <= set(required) | set(optional),
             f"{label} 缺少必需字段或包含未支持字段")
    return value


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not any(ord(char) < 32 for char in value)


def _label(value):
    return _text(value) and not any(char in value for char in ("`", "<", ">", "&"))


def _match(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _identifier(value):
    return _match(KEY, value) and not keyword.iskeyword(value)


def _safe_path(root, *parts):
    path = root
    for part in parts:
        path /= part
        _require(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()
                 and path.resolve().is_relative_to(root), f"禁止引用或写入越界场景资产：{path.name}")
    return path


def _same_content(path, content):
    try:
        return path.is_file() and path.read_text(encoding="utf-8") == content
    except (OSError, UnicodeError):
        return False


def _json_value(value):
    if isinstance(value, dict):
        return all(isinstance(key, str) and _json_value(child) for key, child in value.items())
    if isinstance(value, list):
        return all(map(_json_value, value))
    if isinstance(value, float):
        return abs(value) < float("inf")
    return type(value) in {str, int, bool, type(None)}


def _references(value):
    if isinstance(value, dict):
        if "$ref" in value:
            _require(set(value) == {"$ref"} and _identifier(value["$ref"]), "场景数据引用须是单一逻辑变量")
            return {value["$ref"]}
        return set().union(*(_references(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_references(item) for item in value))
    return set()


def _registered_repos(qa_root, definition, authorized):
    source = _object(definition.get("source"), ("repositories",), "场景来源")
    declaration = source["repositories"]
    _require(isinstance(declaration, dict) and declaration, "场景缺少冻结的源码仓库")
    for service, item in declaration.items():
        if item != {"registered": True} or not isinstance(item.get("registered"), bool):
            continue
        registration = (authorized or {}).get(service)
        _require(isinstance(registration, dict) and isinstance(registration.get("root"), (str, Path)),
                 f"场景服务 {service} 尚未登记冻结源码")
        root = Path(registration["root"]).resolve()
        try:
            relative = Path(os.path.relpath(root, qa_root)).as_posix()
        except ValueError:
            relative = root.as_posix()
        declaration[service] = {"root": relative, "commit": registration.get("commit")}


def _repos(qa_root, declaration, authorized):
    _require(isinstance(declaration, dict) and declaration, "场景缺少冻结的源码仓库")
    result = {}
    for service, raw in declaration.items():
        _require(_identifier(service), "非法源码仓库服务标识")
        item = _object(raw, ("root", "commit"), f"{service} 的源码仓库")
        _require(_text(item["root"]) and _match(re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})"), item["commit"]), "源码证据须绑定完整 Git 提交")
        root = (qa_root / item["root"]).resolve()
        commit = item["commit"]
        if authorized is not None:
            entry = authorized.get(service, {})
            _require(isinstance(entry.get("root"), (str, Path)) and Path(entry["root"]).resolve() == root
                     and entry.get("commit") == commit, f"{service} 的场景证据与已冻结仓库不一致")
        result[service] = root, commit
    return result


def _anchor(reference, repositories, cache, label):
    _object(reference, ("service", "path", "line", "quote"), label)
    service, relative, line, quote = (reference[key] for key in ("service", "path", "line", "quote"))
    _require(_identifier(service) and service in repositories and _text(relative) and "\\" not in relative
             and ":" not in relative and type(line) is int and line > 0 and _text(quote), f"{label} 的提交锚点无效")
    relative_path = PurePosixPath(relative)
    _require(relative_path.parts and not relative_path.is_absolute() and ".." not in relative_path.parts,
             f"{label} 的源码路径须相对于固定仓库")
    root, commit = repositories[service]
    key = root, commit, relative
    if key not in cache:
        blob = _git(root, "show", f"{commit}:{relative}")
        _require(blob.returncode == 0, f"{label} 指向的文件不在冻结提交中：{relative}")
        cache[key] = blob.stdout.splitlines()
    lines = cache[key]
    _require(line <= len(lines) and quote in lines[line - 1], f"{label} 与冻结提交行不匹配：{relative}:{line}")


def _operation(qa_root, step, protocols, *, layout):
    service, module, selector = (step[key] for key in ("service", "module", "operation"))
    _require(_identifier(service) and _identifier(module) and _text(selector), f"步骤 {step['id']} 缺少共享操作身份")
    path = _safe_path(qa_root, "contracts", service, module, "endpoints.yaml")
    document = _strict_yaml(path)
    endpoints = document.get("endpoints") if isinstance(document, dict) else None
    _require(isinstance(endpoints, list), f"{service}/{module} 缺少已验收的接口清单")
    matches = [item for item in endpoints if isinstance(item, dict) and selector in (item.get("operation_id"), item.get("id"))]
    _require(len(matches) == 1, f"步骤 {step['id']} 的共享操作不存在或不唯一：{service}/{module}/{selector}")
    endpoint = matches[0]
    _require(not endpoint.get("mock_role"), f"步骤 {step['id']} 不能绕过 API 的接口排除或 Mock 生命周期")
    expected_file = f"api/{service}/api.py" if layout == "workspace" else f"services/{service}/{module}/api.py"
    binding = endpoint.get("python")
    _require(isinstance(binding, dict) and binding.get("file") == expected_file and _identifier(binding.get("function")),
             f"步骤 {step['id']} 的服务封装绑定无效")
    wrapper = _safe_path(qa_root, *expected_file.split("/"))
    try:
        tree = ast.parse(wrapper.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, SyntaxError):
        _require(False, f"共享服务封装不可读或语法错误：{expected_file}")
    function = binding["function"]
    _require(sum(isinstance(node, ast.FunctionDef) and node.name == function for node in tree.body) == 1,
             f"步骤 {step['id']} 的共享函数缺失或重名")
    cases = endpoint.get("case_ids")
    _require(isinstance(cases, list) and _text(step["case_id"]) and step["case_id"] in cases,
             f"步骤 {step['id']} 的 API 分支反链未被接口清单声明")
    if service not in protocols:
        protocol = _safe_path(qa_root, "contracts", service, "openapi.json")
        openapi = _json(protocol)
        _require(isinstance(openapi, dict) and isinstance(openapi.get("paths"), dict), "服务协议缺少 OpenAPI paths")
        protocols[service] = _openapi_operations(openapi, protocol)
    matches = [operation for operation in protocols[service]
               if operation["method"] == endpoint.get("method") and operation["path"] == endpoint.get("path")
               and (not endpoint.get("operation_id") or operation["id"] == endpoint["operation_id"])]
    _require(len(matches) == 1, f"步骤 {step['id']} 的 API 清单与冻结 OpenAPI 不一致")
    return function, matches[0]


def _payloads(step, data, protocol):
    step_id = step["id"]
    _require(_match(POINTER, step["data_ref"]), f"步骤 {step_id} 缺少业务数据指针")
    required = _required_protocol_inputs(protocol)
    path_keys = set(re.findall(r"\{([^{}]+)\}", protocol["path"]))
    used = []
    for environment, environment_data in data.items():
        try:
            kwargs = request_data(environment_data, step["data_ref"])
        except (KeyError, TypeError):
            _require(False, f"环境 {environment} 缺少步骤 {step_id} 的请求数据")
        _require(isinstance(kwargs, dict) and set(kwargs) <= REQUEST_KEYS, f"步骤 {step_id} 含未支持的请求参数")
        for key in ("path_params", "params", "headers"):
            _require(key not in kwargs or isinstance(kwargs[key], dict), f"步骤 {step_id} 的 {key} 须为映射")
        _require(set(kwargs.get("path_params", {})) == path_keys, f"步骤 {step_id} 的路径参数与冻结协议不符")
        body = kwargs.get("json", kwargs.get("data", kwargs.get("files")))
        refs = _references(kwargs)
        selections = set()
        for name, scope in required:
            if scope in {"path", "query", "header"}:
                key = {"path": "path_params", "query": "params", "header": "headers"}[scope]
                fields = kwargs.get(key, {})
                if key == "headers":
                    fields = {key.casefold(): value for key, value in fields.items()}
                    name = name.casefold()
                found, value = name in fields, fields.get(name)
            elif name == "$body":
                found, value = bool({"json", "data", "files"} & set(kwargs)), body
            else:
                found, value = _lookup_value(body, name)
            _require(found, f"步骤 {step_id} 缺少冻结协议必填参数 {name}")
            if scope != "header":
                selections.update(_references(value))
        if step["phase"] in {"cleanup", "verify"}:
            if path_keys:
                _require(any(_references(value) for value in kwargs["path_params"].values()),
                         f"步骤 {step_id} 的恢复定位需要预先持有的运行标识")
            else:
                _require(selections, f"步骤 {step_id} 的恢复定位需要预先持有的运行标识")
        if step["phase"] not in {"smoke", "cleanup", "verify"}:
            for parameter in protocol["parameters"]:
                if parameter["in"] == "query":
                    selections.update(_references(kwargs.get("params", {}).get(parameter["name"])))
            for field in protocol["request_fields"]:
                _, value = _lookup_value(body, field["path"])
                selections.update(_references(value))
            _require(refs <= selections, f"步骤 {step_id} 的关联值未绑定冻结协议的请求字段")
        used.append(refs)
    return used


def _step(step, qa_root, data, operations, protocols, repositories, cache, participants, layout):
    _object(step, ("id", "phase", "action", "result", "control", "service", "module", "operation", "case_id",
                   "data_ref", "expect", "evidence"), "步骤",
            ("capture", "poll", "final_state", "method", "path", "side_effect"))
    step_id, phase = step["id"], step["phase"]
    _require(_match(ID_RE, step_id) and phase in PHASES and _label(step["action"]) and _label(step["result"]),
             "步骤标识、阶段或业务描述无效")
    evidence = _object(step["evidence"], ("rule_id", "design", "code"), f"步骤 {step_id} 证据")
    _anchor(evidence["design"], repositories, cache, f"步骤 {step_id} 的设计证据")
    _anchor(evidence["code"], repositories, cache, f"步骤 {step_id} 的实现证据")
    _require(_match(ID_RE, evidence["rule_id"]) and evidence["rule_id"] in evidence["design"]["quote"],
             f"步骤 {step_id} 的规则 ID 未在设计锚点中出现")
    _require(_identifier(step["service"]) and step["service"] in participants
             and evidence["code"]["service"] == step["service"], f"步骤 {step_id} 缺少所属服务的实现证据")
    _require(_identifier(step["module"]) and _text(step["operation"]), f"步骤 {step_id} 的模块或操作无效")
    key = step["service"], step["module"], step["operation"]
    # 同一操作被多个步骤调用时，仍逐步核对分支反链。
    operations[key] = _operation(qa_root, step, protocols, layout=layout)
    _, protocol = operations[key]
    method, route = protocol["method"], protocol["path"]
    side_effect = "read" if method in READ_METHODS else "write"
    for field, value in (("method", method), ("path", route), ("side_effect", side_effect)):
        _require(step.get(field, value) == value, f"步骤 {step_id} 的 {field} 与冻结协议冲突")
        step[field] = value
    _require(phase not in {"observe", "verify"} or side_effect == "read", f"步骤 {step_id} 的 {phase} 只能只读")
    _require(phase != "smoke" or method in {"GET", "HEAD"}, f"步骤 {step_id} 的冒烟必须使用 GET 或 HEAD")
    _require(phase != "cleanup" or side_effect == "write", f"步骤 {step_id} 的恢复必须显式执行操作")
    _require(_label(route) and route.startswith("/") and not route.startswith("//"), f"步骤 {step_id} 的协议路径无效")
    expectations = _object(step["expect"], ("status", "json_equals"), f"步骤 {step_id} 断言")
    status, expected = expectations["status"], expectations["json_equals"]
    _require(type(status) is int and str(status) in protocol["responses"], f"步骤 {step_id} 的 HTTP 状态断言未在协议中声明")
    _require(phase != "smoke" or 200 <= status < 300, f"步骤 {step_id} 未证明服务冒烟成功")
    _require(isinstance(expected, dict) and _json_value(expected), f"步骤 {step_id} 需要结构化业务断言")
    captures = step.get("capture", {})
    _require(isinstance(captures, dict) and all(_identifier(name) for name in captures), f"步骤 {step_id} 的响应捕获无效")
    response_fields = {field["path"]: field for field in protocol["responses"][str(status)]["fields"]}
    for path in [*expected, *captures.values()]:
        base = re.sub(r"\[[0-9]+\]", "[]", path[2:]) if _match(JSON_PATH, path) else ""
        _require(base in response_fields, f"步骤 {step_id} 的响应字段未在预期状态的 OpenAPI 中声明")
        if path in expected and not _references(expected[path]):
            enum = response_fields[base].get("enum")
            _require(not enum or expected[path] in enum, f"步骤 {step_id} 的业务断言违反协议枚举")
    if "poll" in step:
        poll = _object(step["poll"], ("timeout_seconds", "interval_seconds"), f"步骤 {step_id} 轮询")
        timeout, interval = poll["timeout_seconds"], poll["interval_seconds"]
        _require(phase in {"observe", "verify"} and expected and type(timeout) in {int, float}
                 and type(interval) in {int, float} and 0.01 <= interval <= timeout <= 120,
                 f"步骤 {step_id} 的轮询必须只读且有界")
    return _payloads(step, data, protocol)


def _validate(qa_root, definition, data, authorized, *, project_qa_root=None, layout="legacy"):
    _object(definition, ("meta", "readiness", "preconditions", "controls", "isolation", "steps", "cleanup", "source"),
            "场景定义", ("generation", "integrations"))
    _require(_json_value(definition) and isinstance(data, dict) and data and _json_value(data)
             and all(_match(re.compile(r"[a-z][a-z0-9_-]*"), key) and isinstance(value, dict) for key, value in data.items())
             and ("default" not in data or set(data) == {"default"}), "场景定义或分环境业务数据不是受支持的 JSON 结构")
    _require(not _secret_errors(qa_root / DATA, data) and not _secret_errors(qa_root / DEFINITION, definition),
             "场景工件包含敏感值，只能使用环境变量引用")
    meta = _object(definition["meta"], ("id", "name", "actor", "participants"), "场景标识", ("status", "primary_service"))
    _require(_match(ID_RE, meta["id"]) and _match(SCENARIO_NAME, meta["name"]) and _label(meta["actor"]),
             "场景需要稳定 ID、中文目录名和业务调用方")
    participants = meta["participants"]
    _require(isinstance(participants, dict) and participants and all(_identifier(key) and _label(value)
             for key, value in participants.items()), "场景参与服务缺少明确名称或模块归属")
    source = _object(definition["source"], ("repositories",), "场景来源")
    repositories = _repos(project_qa_root or qa_root, source["repositories"], authorized)
    _require(set(participants) <= set(repositories), "场景参与服务没有冻结源码")
    isolation = _object(definition["isolation"], ("namespace", "run_key"), "数据隔离")
    run_ref = isolation["run_key"]
    _require(_identifier(isolation["namespace"]) and _identifier(run_ref), "隔离信息需要独占命名空间及运行时关联键")
    controls = _object(definition["controls"], (*CONTROL_NAMES, "decision"), "控制矩阵")
    cache = {}
    for name in CONTROL_NAMES:
        control = _object(controls[name], ("status", "assessment", "evidence"), f"控制 {name}")
        _require(control["status"] in CONTROL_STATUSES and _text(control["assessment"]) and isinstance(control["evidence"], list),
                 f"控制 {name} 缺少结论或证据清单")
        _require(control["status"] == "not_applicable" or control["evidence"], f"控制 {name} 的可用或未发现结论缺少提交证据")
        for anchor in control["evidence"]:
            _anchor(anchor, repositories, cache, f"控制 {name}")
    decision = _object(controls["decision"], ("safe_control_path", "blockers"), "控制决策")
    readiness = _object(definition["readiness"], ("source_contract", "safe_control", "runtime_configuration", "test_data", "blockers"), "就绪状态")
    status = _derived_status(readiness, decision)
    _require(status in {"ready", "pending_environment"} and decision["blockers"] == [], "场景缺少已验证的契约和安全控制")
    _require(meta.get("status", status) == status, "场景状态与证据推导结果不符")
    meta["status"] = status
    steps = definition["steps"]
    _require(isinstance(steps, list) and steps, "场景没有有序步骤")
    operations, protocols, by_id = {}, {}, {}
    available = {run_ref}
    consumed = set()
    writers, recovery_steps, smoke = [], [], set()
    last_phase = -1
    final_states = 0
    for step in steps:
        used = _step(step, qa_root, data, operations, protocols, repositories, cache, participants, layout)
        step_id, phase, side_effect = step["id"], step["phase"], step["side_effect"]
        _require(step_id not in by_id, f"场景步骤 ID 重复：{step_id}")
        by_id[step_id] = step
        phase_order = min(PHASES.index(phase), PHASES.index("cleanup"))
        _require(phase_order >= last_phase, f"步骤 {step_id} 未遵守场景阶段顺序")
        last_phase = phase_order
        control = step["control"]
        _require(control in {"public_api", "test_or_admin_api"} and controls[control]["status"] == "usable",
                 f"步骤 {step_id} 缺少经过验证的共享 HTTP 控制")
        expected = step["expect"]["json_equals"]
        expectation_refs = _references(expected)
        _require(expectation_refs <= available and all(refs <= available for refs in used),
                 f"步骤 {step_id} 引用了尚未捕获的关联值")
        if phase == "smoke":
            _require(not any(used) and not expectation_refs, f"步骤 {step_id} 的只读冒烟不能依赖业务数据标识")
            smoke.add(step["service"])
        else:
            _require(all(used), f"步骤 {step_id} 的请求未关联本次运行标识")
        if phase in {"business", "observe"}:
            consumed.update(set.intersection(*used))
        if phase in {"cleanup", "verify"}:
            _require(all(refs == {run_ref} for refs in used) and expectation_refs <= {run_ref},
                     f"步骤 {step_id} 的恢复必须仅依赖预先持有的运行标识")
            recovery_steps.append(step_id)
        elif side_effect == "write":
            _require(all(run_ref in refs for refs in used), f"步骤 {step_id} 的写入没有预先持有的恢复定位键")
            writers.append(step_id)
        capture = step.get("capture", {})
        if capture:
            _require(phase in {"prepare", "business", "observe"} and not available.intersection(capture)
                     and all(refs & expectation_refs for refs in used), f"步骤 {step_id} 的捕获未证明响应属于本次请求或重复定义变量")
            available.update(capture)
        if "final_state" in step:
            field = step["final_state"]
            _require(phase == "observe" and isinstance(field, str) and field in expected and expected[field] is not None
                     and not _references(expected[field]) and all(refs & expectation_refs for refs in used),
                     f"步骤 {step_id} 缺少关联到本次运行的最终业务状态断言")
            final_states += 1
    _require(smoke == set(participants) and {step["service"] for step in steps if step["phase"] == "business"} | {
        step["service"] for step in steps if step["phase"] == "observe"} == set(participants),
        "每个参与服务都需要只读冒烟及实际业务步骤")
    _require(available - {run_ref} <= consumed, "场景捕获的关联标识没有传入后续业务请求")
    _require(final_states and any(step["phase"] == "business" for step in steps), "场景缺少业务操作及已关联的最终状态")
    _cleanup(definition, by_id, writers, recovery_steps, repositories, cache)
    conditions = definition["preconditions"]
    _require(isinstance(conditions, list) and conditions, "场景缺少可验证的业务前置条件")
    prepared = set()
    for item in conditions:
        _object(item, ("description", "step"), "业务前置条件")
        _require(_label(item["description"]) and _match(ID_RE, item["step"]) and item["step"] in by_id
                 and by_id[item["step"]]["phase"] == "prepare", "业务前置条件须关联明确的准备步骤")
        prepared.add(item["step"])
    _require(prepared == {step["id"] for step in steps if step["phase"] == "prepare"}, "存在无前置条件证据的准备步骤")
    integrations = {"services": list(participants)}
    _require(definition.get("integrations", integrations) == integrations, "场景运行依赖与业务服务不符")
    definition["integrations"] = integrations
    scope = asset_refs(meta["primary_service"], meta["name"])["write_scope"] if layout == "workspace" else f"scenarios/{meta['name']}"
    generation = {"write_scope": scope}
    _require(definition.get("generation", generation) == generation, "场景写入范围不符")
    definition["generation"] = generation
    return operations


def _cleanup(definition, by_id, writers, recovery_steps, repositories, cache):
    cleanup = definition["cleanup"]
    _require(isinstance(cleanup, list) and len(cleanup) == len(writers), "每个写入步骤都需要独立的幂等恢复和验证")
    actual = []
    for item, writer in zip(cleanup, reversed(writers)):
        _object(item, ("after", "cleanup", "verify", "idempotent", "evidence"), "恢复契约")
        _require(item["after"] == writer and item["idempotent"] is True, "恢复须按写入反序声明并证明幂等性")
        write = by_id[writer]
        for phase in ("cleanup", "verify"):
            step_id = item[phase]
            _require(_match(ID_RE, step_id) and step_id in by_id, f"写入 {writer} 缺少 {phase} 步骤")
            step = by_id[step_id]
            _require(step["phase"] == phase and step["service"] == write["service"], f"写入 {writer} 的 {phase} 未绑定所属服务")
            actual.append(step_id)
        verification = by_id[item["verify"]]["expect"]
        _require(verification["status"] in {404, 410} or verification["json_equals"], f"写入 {writer} 未验证资源消失或恢复结果")
        _anchor(item["evidence"], repositories, cache, f"写入 {writer} 的幂等恢复证据")
        _require(item["evidence"]["service"] == write["service"], f"写入 {writer} 缺少所属服务的恢复证据")
    _require(actual == recovery_steps, "恢复及验证步骤与反序清理契约不一致")


def _workspace_payload(definition, data, *, generate):
    """兼容已提交规格，并复用原有请求、关联及断言证据校验。"""
    definition = deepcopy(definition)
    meta = definition["meta"]
    scenario_id = meta["id"]
    filename = PurePosixPath(asset_refs(meta["primary_service"], meta["name"])["data_ref"]).name
    steps = definition.get("steps")
    _require(isinstance(steps, list) and steps and all(isinstance(step, dict) and _match(ID_RE, step.get("id")) for step in steps),
             "场景没有有效的有序步骤")
    step_ids = {step["id"] for step in steps}
    _require(len(step_ids) == len(steps), "场景步骤 ID 重复")
    _require(isinstance(data, dict) and data and _json_value(data), "场景缺少有效的分环境数据")
    legacy_input = generate and any("expect" in step for step in steps)
    canonical = {}
    requests = {}
    assertions = {}
    for environment, values in data.items():
        if not legacy_input:
            _require(isinstance(values, dict) and set(values) == {scenario_id}
                     and isinstance(values[scenario_id], dict) and set(values[scenario_id]) == step_ids,
                     f"环境 {environment} 的业务数据必须登记当前场景 ID 和全部步骤 ID")
        inputs = canonical[environment] = {scenario_id: {}}
        requests[environment] = {}
        for step in steps:
            step_id = step["id"]
            pointer = step_pointer(filename, scenario_id, step_id)
            try:
                if legacy_input:
                    _require(_match(POINTER, step.get("data_ref")), f"步骤 {step_id} 缺少有效业务数据引用")
                    request = request_data(values, step["data_ref"])
                    expected = step["expect"]
                else:
                    payload = step_data(values, step["data_ref"], filename, scenario_id, step_id)
                    _object(payload, ("request", "expected"), f"步骤 {step_id} 数据")
                    request, expected = payload["request"], payload["expected"]
            except (KeyError, TypeError, AttributeError):
                _require(False, f"环境 {environment} 的步骤 {step_id} 缺少有效业务数据引用")
            _object(expected, ("status", "json_equals"), f"步骤 {step_id} 断言")
            _require(isinstance(expected["json_equals"], dict), f"步骤 {step_id} 需要结构化业务断言")
            digest = hashlib.sha256(json.dumps(expected, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            _require(step.get("expectation_sha256", digest) == digest and (generate or "expectation_sha256" in step),
                     f"步骤 {step_id} 的业务预期已变更，须重新审核证据")
            _require(step_id not in assertions or assertions[step_id][1] == digest,
                     f"步骤 {step_id} 的各环境必须共享同一已审核业务预期")
            paths = sorted(expected["json_equals"])
            _require(step.get("assertion_paths", paths) == paths and (generate or "assertion_paths" in step),
                     f"步骤 {step_id} 的业务断言字段与定义不符")
            assertions[step_id] = expected, digest, paths
            inputs[scenario_id][step_id] = {"request": request, "expected": expected}
            requests[environment][step_id] = request
    for step in steps:
        expected, _, _ = assertions[step["id"]]
        step.pop("expectation_sha256", None)
        step.pop("assertion_paths", None)
        step.update(expect=expected, data_ref=f"{DATA}#/{step['id']}")
    return definition, canonical, requests, assertions, filename


def _prepare_assets(qa_root, definition, data, repositories, project_qa_root, layout, *, generate):
    if layout == "legacy":
        operations = _validate(qa_root, definition, data, repositories, project_qa_root=project_qa_root, layout=layout)
        return definition, data, operations
    materialized, data, requests, assertions, filename = _workspace_payload(definition, data, generate=generate)
    operations = _validate(qa_root, materialized, requests, repositories, project_qa_root=project_qa_root, layout=layout)
    for step in materialized["steps"]:
        step_id = step["id"]
        _, digest, paths = assertions[step_id]
        del step["expect"]
        step.update(data_ref=step_pointer(filename, materialized["meta"]["id"], step_id),
                    expectation_sha256=digest, assertion_paths=paths)
    _require(generate or definition == materialized, "场景定义的操作、写入范围或稳定引用与已验收数据不符")
    return materialized, data, operations


def _result(definition, layout):
    meta = definition["meta"]
    name = meta["name"]
    result = {"id": meta["id"], "name": name, "status": meta["status"],
              "path": f"scenarios/{name}/test_{name}.py", "services": list(meta["participants"]),
              "steps": definition["steps"], "cleanup": definition["cleanup"]}
    if layout == "workspace":
        result.update(primary_service=meta["primary_service"], **asset_refs(meta["primary_service"], name))
    return result


def _scenario_service(value):
    return (_identifier(value) and len(value) <= 128
            and not (ntpath.isreserved(value) if hasattr(ntpath, "isreserved") else PureWindowsPath(value).is_reserved()))


def _metadata(definition, layout, *, directory=None, service=None):
    meta, isolation = definition.get("meta"), definition.get("isolation")
    _require(isinstance(meta, dict) and _match(ID_RE, meta.get("id")) and _match(SCENARIO_NAME, meta.get("name"))
             and meta["name"].isidentifier() and isinstance(isolation, dict) and _identifier(isolation.get("namespace")),
             "场景名称、稳定 ID 或隔离命名空间无效")
    _require(directory is None or meta["name"] == directory, "场景目录与登记的名称不一致")
    if layout == "workspace":
        participants = meta.get("participants")
        _require(isinstance(participants, dict) and participants, "场景需要明确的参与服务")
        if directory is None and "primary_service" not in meta and len(participants) == 1:
            meta["primary_service"] = next(iter(participants))
        primary = meta.get("primary_service")
        _require(_scenario_service(primary) and primary in participants, "场景须明确指定参与服务之一为主服务")
        _require(service is None or primary == service, "场景目录与登记的主服务不一致")


def _directory(qa_root, definition, layout):
    meta = definition["meta"]
    parts = (meta["primary_service"], meta["name"]) if layout == "workspace" else (meta["name"],)
    return _safe_path(qa_root, "scenarios", *parts)


def _unique(definitions, layout):
    def owner(item):
        return item["meta"].get("primary_service") if layout == "workspace" else None

    for label, values in (("场景标识", [(owner(item), item["meta"]["id"]) for item in definitions]),
                          ("场景名称", [(owner(item), item["meta"]["name"].casefold()) for item in definitions]),
                          ("数据命名空间", [item["isolation"]["namespace"] for item in definitions])):
        _require(len(values) == len(set(values)), f"{label}重复，无法确认唯一所有权")


def _select(definitions, scenario, service, layout, *, allow_empty=False):
    matches = [definition for definition in definitions
               if (service is None or layout == "legacy" or service == definition["meta"]["primary_service"])
               and (scenario is None or scenario in {definition["meta"]["id"], definition["meta"]["name"]})]
    _require(matches or allow_empty, "没有找到所选 E2E 场景")
    _require(scenario is None or len(matches) <= 1, "场景名称或标识存在歧义，请明确指定主服务")
    return matches


def generate_e2e(
    qa_root: Path, source: Path, *, scenario: str | None = None, service: str | None = None, repositories: dict | None = None,
    project_qa_root: Path | None = None, replace_owned: dict | None = None, layout: str = "workspace",
    verify_geometry: bool = False, allow_empty: bool = False,
) -> list[dict]:
    """检查全部所选输入后才写入，以最终 QA 根解析提交证据路径。"""
    _require(layout in {"legacy", "workspace"}, "不支持的场景布局")
    qa_root = qa_root.resolve()
    project_qa_root = project_qa_root.resolve() if project_qa_root is not None else qa_root
    source = _object(_strict_yaml(source), ("schema_version", "scenarios"), "E2E 生成输入")
    _require(source["schema_version"] == 1 and isinstance(source["scenarios"], list) and (source["scenarios"] or allow_empty),
             "不支持的 E2E 生成输入版本或空场景")
    candidates = []
    for raw in source["scenarios"]:
        _require(isinstance(raw, dict) and isinstance(raw.get("meta"), dict) and "data" in raw,
                 "每个场景输入都需要 meta 和分环境 data")
        _metadata(raw, layout)
        candidates.append(raw)
    _unique(candidates, layout)
    chosen = _select(candidates, scenario, service, layout, allow_empty=allow_empty)
    pending, results = {}, []
    for raw in chosen:
        definition = {key: value for key, value in raw.items() if key != "data"}
        data = raw["data"]
        _registered_repos(project_qa_root, definition, repositories)
        definition, data, operations = _prepare_assets(qa_root, definition, data, repositories, project_qa_root, layout, generate=True)
        directory = _directory(qa_root, definition, layout)
        for path in (directory.parent, directory) if layout == "workspace" else (directory,):
            if path.parent.is_dir():
                _require(not any(item.name != path.name and item.name.casefold() == path.name.casefold()
                                 for item in path.parent.iterdir()), f"场景目录存在大小写冲突：{path.name}")
        assets, issues = render(definition, data, operations, layout=layout)
        _require(not issues, f"场景图不符合共享时序图规则：{'; '.join(issues)}")
        _require(not directory.exists() or directory.is_dir(), "场景目录已被同名资产占用")
        for name, content in assets.items():
            path = _safe_path(directory, name)
            if path.exists():
                if _same_content(path, content):
                    continue
                relative = path.relative_to(qa_root).as_posix()
                expected = (replace_owned or {}).get(relative)
                _require(expected and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected,
                         f"已有场景资产有差异，保留原文：{relative}")
            pending[path] = content
        results.append(_result(definition, layout))
    if verify_geometry and layout == "workspace":
        from .api_generation import _verify_diagram_geometry

        diagrams = {path.relative_to(qa_root).as_posix(): content.encode("utf-8")
                    for path, content in pending.items() if path.suffix == ".md"}
        if diagrams:
            with TemporaryDirectory(prefix="devflow-scenario-geometry-") as temporary:
                try:
                    passed = _verify_diagram_geometry(Path(temporary), diagrams)
                except (OSError, ValueError, TimeoutExpired) as exc:
                    raise DevflowError("E2E_SCENARIO_GATE_FAILED", "场景时序图未通过渲染或几何校验",
                                       ExitCode.GATE_FAILED) from exc
            for row in results:
                if row["diagram_ref"] in diagrams:
                    row["diagram_geometry"] = "passed" if passed else "not_run"
        for row in results:
            row.setdefault("diagram_geometry", "unchanged")
    _write_artifacts(pending)
    return results


def _scenario_directories(root):
    names = set()
    for path in sorted(root.iterdir()):
        _require(not path.is_symlink() and not getattr(path, "is_junction", lambda: False)(), "E2E 目录含越权链接")
        if not path.is_dir():
            _require(path.suffix != ".py", "E2E 目录含越权脚本")
            continue
        _require(path.name.casefold() not in names, "E2E 目录存在大小写冲突")
        names.add(path.name.casefold())
        yield path


def check_e2e(qa_root: Path, *, scenario: str | None = None, service: str | None = None,
              repositories: dict | None = None, project_qa_root: Path | None = None, layout: str = "workspace") -> list[dict]:
    """验证定义、依赖及四件套，静态阶段不导入场景或业务服务。"""
    from .target_generation import candidate_final_qa

    _require(layout in {"legacy", "workspace"}, "不支持的场景布局")
    qa_root = qa_root.resolve()
    project_qa_root = project_qa_root or candidate_final_qa(qa_root)
    root = _safe_path(qa_root, "scenarios")
    _require(root.is_dir(), "缺少 E2E 场景目录")
    candidates = []
    directories = []
    for path in _scenario_directories(root):
        if layout == "workspace":
            _require(_scenario_service(path.name), "场景服务目录无效，旧目录须先迁移")
            directories.extend((path.name, item) for item in _scenario_directories(path))
        else:
            directories.append((None, path))
    for owner, path in directories:
        definition = _strict_yaml(_safe_path(path, DEFINITION))
        _require(isinstance(definition, dict), "场景定义无效")
        _metadata(definition, layout, directory=path.name, service=owner)
        candidates.append(definition)
    _unique(candidates, layout)
    from . import baseline

    version = baseline.version_path(qa_root.parent, qa_root)
    stale = baseline._load(qa_root.parent, qa_root).get("seal", {}).get("stale_scenarios", {}) if version.exists() else {}
    chosen = _select(candidates, scenario, service, layout)
    pending = sorted({_directory(root.parent, item, layout).relative_to(root).as_posix() for item in chosen} & stale.keys())
    _require(not pending, f"场景需按当前 API 与固定源码重新验收：{', '.join(pending)}")
    results = []
    for definition in chosen:
        name = definition["meta"]["name"]
        directory = _directory(qa_root, definition, layout)
        data_file = f"{name}-业务数据.json" if layout == "workspace" else DATA
        data = _json(_safe_path(directory, data_file))
        definition, data, operations = _prepare_assets(qa_root, definition, data, repositories, project_qa_root, layout, generate=False)
        assets, issues = render(definition, data, operations, layout=layout)
        _require(not issues, f"场景图不符合共享时序图规则：{'; '.join(issues)}")
        _require(all(path.name in assets or (path.name == "__pycache__" and path.is_dir() and not path.is_symlink())
                     for path in directory.iterdir()), f"场景 {name} 含未登记资产")
        for filename, content in assets.items():
            path = _safe_path(directory, filename)
            if filename.endswith((".py", ".md")):
                _require(_same_content(path, content), f"场景 {name} 的 {filename} 与已验收场景定义不一致")
            else:
                _require(path.is_file(), f"场景 {name} 缺少 {filename}")
        issues = _yaml_comment_errors(directory / DEFINITION) + _diagram_errors(directory)
        _require(not issues, f"场景 {name} 未通过 YAML 或图静态门禁：{'; '.join(issues)}")
        results.append(_result(definition, layout))
    return results
