"""生成、检查和执行显式选择的有限自定义批次。"""

from __future__ import annotations

import ast
import datetime as dt
import json
import os
import re
import stat
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote
from uuid import uuid4

import yaml

from .design_rules import _schema_request_errors
from .parse_openapi import extract, request_body_schema
from ..core.artifacts import ProjectDomainLock, write_json
from ..core.errors import DevflowError, ExitCode
from ..core.redaction import SENSITIVE_KEY, redact
from ..core.sequence import ensure_sequence_layout, text_layout_errors, validate_sequence, wrap_label
from . import api_generation as api, baseline as base, reporting, runtime
from .api_render import operation_name, package_id, render_api
from .transport import METHODS, READ_METHODS, checked_path, merge_headers


_NAME = re.compile(r"[\w][\w -]{0,63}")
_KEY = re.compile(r"[\w][\w.-]{0,127}")
_RUN = re.compile(r"[0-9a-f]{32}")
_ARGS = {"path_params", "params", "json", "data"}
_REJECTIONS = {400, 401, 403, 404, 405, 406, 410, 411, 412, 413, 414, 415, 416, 422, 428, 431}
_ENTRY = "def run_item(operation, request):\n    return operation(**request)\n"


def _argument(message):
    raise DevflowError("INVALID_ARGUMENT", message, ExitCode.ARGUMENT)


def _paths(service, task):
    if not isinstance(task, str) or not _NAME.fullmatch(task) or task != task.rstrip():
        _argument("请提供精确的自定义任务业务名称")
    try:
        package = package_id(service)
    except ValueError:
        _argument("请提供有效的自定义任务主服务")
    if not isinstance(service, str) or unicodedata.normalize("NFC", task) != task:
        _argument("自定义任务标识无效")
    base._part(task)
    directory = f"custom/{package}/{task}"
    return package, f"{package}/{task}", (
        f"{directory}/run_{task}.py", f"{directory}/{task}-业务数据.json", f"{directory}/{task}-脚本时序图.md",
    )


def _file(root, relative):
    path = base.checked_path(root, relative)
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(mode.st_mode) or mode.st_nlink != 1:
        base._fail(f"自定义任务工件必须是普通单链接文件：{relative}")
    return path


def _case_collisions(root, paths):
    for relative in paths:
        current = root
        for part in Path(relative).parts:
            if current.is_dir() and any(
                child.name != part and child.name.casefold() == part.casefold() for child in current.iterdir()
            ):
                base._fail(f"自定义任务工件名称有大小写冲突：{relative}")
            current = base.checked_path(root, current / part)


def _json(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("重复 JSON 键")
        return result

    def invalid(_):
        raise ValueError("非有限 JSON 值")

    try:
        if len(raw) > 2_000_000:
            raise ValueError("超出文件大小限制")
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
        json.dumps(value, allow_nan=False)
        return value
    except (ValueError, UnicodeError, RecursionError):
        base._fail("自定义任务 JSON 无效、过大、存在重复键或非有限值")


def _tracked(root, relative, *, required=False):
    project = root.parent
    if not (project / ".git").exists():
        if required:
            base._fail("自定义业务数据和手写脚本需要测试仓已提交文件")
        return None
    commit = base._oid(project, "HEAD^{commit}")
    path = _file(project, root / relative)
    name = path.relative_to(project).as_posix()
    row = base._git(project, "--literal-pathspecs", "ls-tree", "-z", commit, "--", name)
    if not row:
        if required:
            base._fail(f"任务工件需要提交到测试仓：{name}")
        return None
    if not row.startswith((b"100644 blob ", b"100755 blob ")) or row.split(b"\t", 1)[1] != name.encode() + b"\0":
        base._fail(f"fixed input must be a tracked regular file: {project} {commit} {name}")
    payload = base._git(project, "cat-file", "blob", row.split(b"\t", 1)[0].split()[2].decode())
    if not path.is_file():
        base._fail(f"已提交的任务工件在工作区缺失：{relative}")
    current = path.read_bytes()
    if current.replace(b"\r\n", b"\n") != payload.replace(b"\r\n", b"\n"):
        base._fail(f"任务工件有未提交修改，已保留原件：{relative}")
    return base._hash(payload), current


def _launcher(service, task):
    return (
        'if __name__ == "__main__":\n'
        '    from toolkit.python_api_test_generator.launchers import run_script\n'
        f'    raise SystemExit(run_script(__file__, "custom", {service!r}, {task!r}))\n'
    )


def _script(service, task):
    return (f'"""{task}。逐条提交已审核请求，保留业务结果。"""\n\n'
            + _ENTRY + "\n\n" + _launcher(service, task)).encode()


def _entry(raw, service, task):
    try:
        nodes = ast.parse(raw).body
    except (SyntaxError, ValueError):
        base._fail("自定义脚本 Python 语法无效")
    if nodes and isinstance(nodes[0], ast.Expr) and isinstance(nodes[0].value, ast.Constant) and isinstance(nodes[0].value.value, str):
        nodes = nodes[1:]
    if len(nodes) not in (1, 2) or not isinstance(nodes[0], ast.FunctionDef):
        base._fail("手写任务须提供单条受控 run_item，模块顶层只允许说明和受控启动器")
    function = nodes[0]
    if ast.get_docstring(function) is not None:
        function.body = function.body[1:]
    if ast.dump(function) != ast.dump(ast.parse(_ENTRY).body[0]) or (
        len(nodes) == 2 and ast.dump(nodes[1]) != ast.dump(ast.parse(_launcher(service, task)).body[0])
    ):
        base._fail("run_item 只能把已审核的参数交给绑定的共享操作一次")
    return function


def _diagram(task, op):
    label = re.sub(r"[&<>;]", lambda match: f"#{ord(match[0])};", wrap_label(f"{op.method} {op.path}"))
    label = label.replace("#60;br/#62;", "<br/>")
    diagram = ensure_sequence_layout("\n".join([
        "sequenceDiagram", "    autonumber", "    actor C as Python 脚本",
        "    participant S as " + wrap_label(op.service), "    activate C",
        "    loop 逐条处理已审输入",
        f"        C->>+S: {label}", "        S-->>-C: 响应或请求错误",
        "        Note right of C: 校验并记录条目结果", "    end", "    deactivate C",
    ]))
    if validate_sequence(diagram, {"C": "actor", "S": "service"}) or text_layout_errors(diagram):
        base._fail("自定义任务时序图不符合共享约定")
    return f"# {task}-脚本时序图\n\n```mermaid\n{diagram}\n```\n".encode()


@dataclass(frozen=True)
class Dependency:
    operation: runtime.Operation
    endpoint: dict
    case_data: dict
    facade: ast.FunctionDef
    fingerprint: str
    retry_header: str | None
    rejected_statuses: frozenset[int]


def _sealed(root, relative, outputs):
    path = _file(root, relative)
    raw = path.read_bytes() if path.is_file() else b""
    if not path.is_file() or outputs.get(relative) != base._hash(raw):
        base._fail(f"所选任务或操作的资产未封印、已变更或缺失：{relative}")
    return raw


def _business_dependency(root, package, module, accepted, version, binding, endpoint_id, case_id):
    from .business import selected_cases

    detail = accepted["modules"][module]
    endpoint = detail["endpoints"][endpoint_id]
    if accepted.get("roles", {}).get(endpoint_id):
        base._fail("自定义任务不支持需要 Mock 或限定用途的操作")
    case = detail["cases"].get(case_id, {})
    if case.get("review", {}).get("status") not in {None, "resolved"}:
        base._fail("现状检查和未决用例不能作为自定义任务的已验收输入")
    if (case.get("endpoint_id") != endpoint_id or case.get("scenario") not in {"success", "normal", "query"}
            or not case.get("rules") or case_id not in detail["runnable_cases"]):
        base._fail("自定义任务要求已审核且可运行的正向用例")
    rows = selected_cases(root, suite="api", service=package, module=module)
    matches = [row for row in rows if row["id"] == case_id and row["status"] == "runnable"]
    if len(matches) != 1:
        base._fail("共享操作与已审核用例绑定不唯一")
    row = matches[0]
    if row.get("requires_mock"):
        base._fail("自定义任务不支持需要 Mock 或限定用途的操作")
    operations = row["operations"]
    if len(operations) != 1 or row.get("recovery") or operations[0].get("phase", "business") != "business":
        base._fail("自定义任务不支持依赖额外数据准备、恢复或多次调用的用例")
    operation = operations[0]
    method, path = endpoint["method"], checked_path(endpoint["path"])
    if row.get("characterization") or operation.get("reviewed_effect") not in {None, "read" if method in READ_METHODS else "write"}:
        base._fail("自定义批量操作不能沿用特定用例的读写复核或现状结论")
    approved = runtime.Operation(package, method, path, method not in READ_METHODS)
    if (operation.get("endpoint_id") != endpoint_id or operation.get("protocol_path", path) != path
            or not approved.matches(operation["service"], operation["method"], operation["path"])):
        base._fail("共享操作与已审核用例的实际调用不一致")
    data = {"request": operation["request"], "expected": operation["assertions"]}
    serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    if '"$response":' in serialized or '"$interpolate":' in serialized:
        base._fail("自定义任务不支持依赖其他响应的请求参数或断言")
    _sealed(root, case["file"], version["seal"]["outputs"])

    record = binding.get("openapi")
    if not record or not version.get("workspace", {}).get("project"):
        base._fail("共享操作缺少冻结 OpenAPI 取材绑定")
    spec_file = record["path"]
    raw = base._material_bytes({"root": version["workspace"]["project"], "commit": record["qa_commit"]}, spec_file)
    if base._hash(raw) != record["sha256"]:
        base._fail("共享操作的冻结 OpenAPI 摘要已改变")
    spec = _json(raw)
    protocol = _protocol(spec_file, spec, endpoint_id, method, path)
    facade = ast.parse(render_api(package, [{**protocol, "python": {"function": operation_name(protocol)}}])).body[-1]
    return _approved_dependency(approved, spec, protocol, data, facade, [binding["commit"], endpoint, case])


def _dependency(root, version, state, service, endpoint_id, case_id):
    package = package_id(service)
    accepted = state["services"].get(package, {})
    outputs = version.get("seal", {}).get("outputs", {})
    binding = version.get("seal", {}).get("bindings", {}).get(f"service:{service}")
    if not binding or accepted.get("service_name") != service:
        base._fail("所选主服务没有已验收的 API 封装")
    base._check_binding(version["repositories"], service, binding, require_design=True,
                        workspace=version.get("workspace"))
    modules = [name for name, module in accepted.get("modules", {}).items() if endpoint_id in module["endpoints"]]
    if len(modules) != 1:
        base._fail("找不到唯一的已登记共享接口")
    module = modules[0]
    if state.get("layout") == "business":
        return _business_dependency(root, package, module, accepted, version, binding, endpoint_id, case_id)
    contracts = f"contracts/{package}/{module}"
    endpoint_rows = yaml.safe_load(_sealed(root, f"{contracts}/endpoints.yaml", outputs))["endpoints"]
    case_rows = yaml.safe_load(_sealed(root, f"{contracts}/cases.yaml", outputs))["cases"]
    endpoints = [row for row in endpoint_rows if row["id"] == endpoint_id]
    cases = [row for row in case_rows if row["id"] == case_id and row["endpoint_id"] == endpoint_id]
    if len(endpoints) != 1 or len(cases) != 1:
        base._fail("共享操作与已审核用例绑定不唯一")
    endpoint, case = endpoints[0], cases[0]
    if endpoint.get("mock_role") or case.get("mock_controls"):
        base._fail("自定义任务不支持需要 Mock 或限定用途的操作")
    if (case.get("status") != "runnable" or case.get("review_required") or case.get("manual_confirmation")
            or case.get("scenario") not in {"normal", "success"} or not case.get("design_rule_ids")
            or case_id not in accepted["modules"][module]["runnable_cases"]):
        base._fail("自定义任务要求已审核且可运行的正向用例")
    if any(case.get(key) for key in ("data_controls", "flow_operation", "flow_uses", "flow_assert_absent",
                                     "database", "database_access", "database_steps", "mock_data_required", "fixture_paths")):
        base._fail("自定义任务不支持依赖额外数据准备、恢复或多次调用的用例")
    data_ref = case["data"]["file"]
    _sealed(root, data_ref, outputs)
    case_data = api.load_case_data(root, case)
    method, path = endpoint["method"], checked_path(endpoint["path"])
    if method not in METHODS:
        base._fail("所选共享接口方法不受支持")
    facade_file = f"api/{package}/api.py"
    if endpoint["python"]["file"] != facade_file:
        base._fail("共享接口未绑定到唯一服务门面")
    facade = ast.parse(_sealed(root, facade_file, outputs)).body
    function = endpoint["python"]["function"]
    matches = [node for node in facade if isinstance(node, ast.FunctionDef) and node.name == function]
    expected = ast.parse(render_api(package, [endpoint])).body[-1]
    if len(matches) != 1 or ast.dump(matches[0]) != ast.dump(expected):
        base._fail("共享门面的选定代码与协议生成的受控操作不一致")
    spec_file = f"contracts/{package}/openapi.json"
    spec = _json(_sealed(root, spec_file, outputs))
    protocol = _protocol(spec_file, spec, endpoint_id, method, path)
    operation = runtime.Operation(package, method, path, method not in READ_METHODS)
    return _approved_dependency(operation, spec, protocol, case_data, matches[0], [binding["commit"], endpoint])


def _protocol(spec_file, spec, endpoint_id, method, path):
    protocol = next((row for row in extract(Path(spec_file), spec)["endpoints"] if row["id"] == endpoint_id), None)
    if protocol is None or (protocol["method"], protocol["path"]) != (method, path) or method not in METHODS:
        base._fail("共享接口与已封印 OpenAPI 绑定不匹配")
    return protocol


def _approved_dependency(operation, spec, protocol, case_data, facade, inputs):
    assertions = case_data["expected"]
    statuses = [item["status"] for item in assertions if set(item) == {"status"}]
    if len(assertions) < 2 or len(statuses) != 1 or type(statuses[0]) is not int or not 200 <= statuses[0] < 300:
        base._fail("所选用例缺少成功状态与业务断言")
    if case_data["request"].keys() - (_ARGS | {"headers"}):
        base._fail("所选用例要求额外请求控制，超出自定义任务范围")
    method, path = operation.method, operation.path
    declaration = spec["paths"][path][method.lower()].get("x-devflow-custom-retry")
    header, rejected = None, frozenset()
    if declaration is not None:
        if not isinstance(declaration, dict) or set(declaration) != {"idempotency_header", "rejected_statuses"}:
            base._fail("OpenAPI 自定义任务重试声明无效")
        header = declaration["idempotency_header"]
        statuses = declaration["rejected_statuses"]
        if (protocol.get("x-idempotent") is not True or not isinstance(header, str) or SENSITIVE_KEY.search(header)
                or not any(item.get("in") == "header" and item.get("name", "").casefold() == header.casefold()
                           for item in protocol["parameters"])
                or not isinstance(statuses, list) or not statuses or any(type(code) is not int or code not in _REJECTIONS
                    or str(code) not in {str(key) for key in protocol["responses"]} for code in statuses)):
            base._fail("重试需要已声明幂等请求头与明确无副作用的拒绝状态")
        merge_headers({}, {header: "reviewed"})
        rejected = frozenset(statuses)
    fingerprint = base._digest([*inputs, case_data, protocol, declaration, ast.dump(facade)])
    return Dependency(operation, protocol, case_data, facade, fingerprint, header, rejected)


def _data(raw):
    value = _json(raw)
    if (not isinstance(value, dict) or set(value) != {"endpoint_id", "case_id", "max_items", "items"}
            or any(not isinstance(value[key], str) or not _KEY.fullmatch(value[key]) for key in ("endpoint_id", "case_id"))
            or not isinstance(value["items"], dict) or type(value["max_items"]) is not int
            or not 0 < len(value["items"]) <= value["max_items"] <= 1000):
        base._fail("业务 JSON 必须选择已审核接口和用例，并给出有限批量上限和非空条目")
    keys = value["items"]
    if (len({unicodedata.normalize("NFKC", key).casefold() for key in keys}) != len(keys)
            or any(not _KEY.fullmatch(key) for key in keys)):
        base._fail("批次条目业务键不稳定或重复")
    return value


def _reviewed_values(value):
    if isinstance(value, dict):
        for name, item in value.items():
            if SENSITIVE_KEY.search(name) and not (isinstance(item, str) and runtime._VARIABLE.fullmatch(item)):
                base._fail("自定义任务的敏感字段须引用运行环境变量")
            _reviewed_values(item)
    elif isinstance(value, list):
        for item in value:
            _reviewed_values(item)
    elif isinstance(value, str) and redact(value) != value:
        base._fail("自定义任务业务数据不得包含凭据原文")


def _arguments(dependency, key, request, environment=None):
    if not isinstance(request, dict) or request.keys() - _ARGS:
        base._fail("批次仅支持审核过的路径、查询及 JSON/表单参数")
    _reviewed_values(request)
    original = {**request}
    current = runtime._resolve(request, environment.variables) if environment is not None else request
    endpoint = dependency.endpoint
    mapping = {"path": "path_params", "query": "params"}
    for location, field in mapping.items():
        values = current.get(field, {})
        parameters = {item["name"]: item for item in endpoint["parameters"] if item.get("in") == location}
        if (not isinstance(values, dict) or values.keys() - parameters.keys()
                or any(item.get("required") and name not in values for name, item in parameters.items())):
            base._fail("批次路径或查询参数不符合 OpenAPI")
        for name, value in values.items():
            if isinstance(value, (dict, list)) and location == "path" or isinstance(value, dict):
                base._fail("路径需要标量，查询不支持对象")
            if location == "path" and (value is None or str(value) in {"", ".", ".."} or "${" in str(value)):
                base._fail("路径参数必须预先静态绑定")
            if _schema_request_errors(value, parameters[name].get("schema", {}), "请求参数"):
                base._fail("批次请求参数值违反 OpenAPI")
    path = endpoint["path"]
    for name, value in current.get("path_params", {}).items():
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    if "{" in path or "}" in path:
        base._fail("批次没有解析全部协议路径参数")
    checked_path(path)
    mime, schema = request_body_schema(endpoint)
    field = "json" if mime and "json" in mime else "data" if mime == "application/x-www-form-urlencoded" else None
    body = endpoint.get("request_body") or {}
    if ("json" in current and field != "json" or "data" in current and field != "data"
            or body.get("required") and (field is None or field not in current)
            or field in current and _schema_request_errors(current[field], schema, "请求体")):
        base._fail("批次请求体违反 OpenAPI 或使用了未接入的媒体类型")
    headers = dict(dependency.case_data["request"].get("headers", {}))
    runtime._check_credential_fields(headers)
    if dependency.retry_header:
        header = dependency.retry_header
        parameter = next(item for item in endpoint["parameters"] if item.get("in") == "header"
                         and item["name"].casefold() == header.casefold())
        if not key.isascii() or _schema_request_errors(key, parameter.get("schema", parameter), "幂等键"):
            base._fail("稳定条目键不符合已登记的幂等请求头协议")
        headers = {name: value for name, value in headers.items() if name.casefold() != header.casefold()}
        headers[header] = key
    if environment is not None:
        merge_headers({}, runtime._resolve(headers, environment.environ))
    if headers:
        original["headers"] = headers
    return original


def _state(root):
    value = api._state(root)
    if not isinstance(value.get("custom_tasks", {}), dict):
        base._fail("自定义任务登记索引失效")
    return value


def _verify_slots(root, paths):
    _case_collisions(root, paths)
    directory = base.checked_path(root, Path(paths[0]).parent)
    if directory.is_dir() and any(child.name not in {Path(path).name for path in paths} for child in directory.iterdir()):
        base._fail("自定义任务目录含未登记文件，请先核对归属")


def _readable_assets(root, version, selected):
    for name in selected:
        _sealed(root, name, version.get("seal", {}).get("outputs", {}))


def prepare_custom(root: Path, candidate_root: Path, *, service: str, task: str,
                   data_file: Path | None = None) -> dict:
    """从明确选择的已提交数据准备候选，保留正式手写原件。"""
    _, identity, paths = _paths(service, task)
    root = base.checked_path(root.parent, root)
    candidate_root = base.checked_path(root.parent, candidate_root)
    if root.is_relative_to(candidate_root) or candidate_root.is_relative_to(root):
        base._fail("自定义任务必须在独立候选中准备")
    _verify_slots(root, paths)
    version = base.check(root.parent, root)
    _readable_assets(root, version, (api.STATE, api.LOCK))
    state = _state(candidate_root)
    previous = state.get("custom_tasks", {}).get(identity, {})
    script_path, data_path, diagram_path = paths
    sources = {}
    data_input = None
    if data_file is not None:
        project = root.parent
        input_path = _file(project, data_file)
        digest, raw_data = _tracked(root, input_path, required=True)
        if input_path == root / data_path:
            sources[data_path] = digest
        else:
            official = _file(root, data_path)
            if official.exists() and previous.get("files", {}).get(data_path) != base._hash(official.read_bytes()):
                base._fail(f"保留未登记或已手改的正式业务数据：{data_path}")
            data_input = {"path": input_path.relative_to(project).as_posix(), "sha256": digest}
    elif previous and data_path not in previous.get("source", {}):
        raw_data = _sealed(root, data_path, version["seal"]["outputs"])
        if previous.get("files", {}).get(data_path) != base._hash(raw_data):
            base._fail("已发布业务数据与自定义任务登记不一致")
    else:
        tracked = _tracked(root, data_path)
        if tracked is None:
            base._fail(f"请提交同名业务 JSON 或用 --custom-data 指定测试仓内已提交的文件：{data_path}")
        sources[data_path], raw_data = tracked
    data = _data(raw_data)
    dependency = _dependency(root, version, state, service, data["endpoint_id"], data["case_id"])
    for key, request in data["items"].items():
        _arguments(dependency, key, request)
    script_source = None
    if previous.get("owner") != "generated":
        tracked_script = _tracked(root, script_path, required=previous.get("owner") == "handwritten")
        if tracked_script is not None:
            script_source, script = tracked_script
    if script_source is None:
        script = _script(service, task)
    _entry(script, service, task)
    diagram = _diagram(task, dependency.operation)
    planned = dict(zip(paths, (script, raw_data, diagram)))
    for path in (script_path, diagram_path):
        official = _file(root, path)
        if official.exists() and not (path == script_path and script_source):
            current = official.read_bytes()
            if previous.get("files", {}).get(path) != base._hash(current) and current != planned[path]:
                base._fail(f"保留未登记或已手改工件：{path}")
    if script_source is not None:
        sources[script_path] = script_source
    record = {"service": service, "task": task, "owner": "handwritten" if script_source else "generated",
              "endpoint_id": data["endpoint_id"], "case_id": data["case_id"], "dependency_sha256": dependency.fingerprint,
              "source": sources, "files": {path: base._hash(raw) for path, raw in planned.items()}}
    if data_input is not None:
        record["data_input"] = data_input
    state.setdefault("custom_tasks", {})[identity] = record
    indexes = api._state_files(state)
    for relative, contents in {**planned, api.STATE: indexes[api.STATE], api.LOCK: indexes[api.LOCK]}.items():
        target = _file(candidate_root, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != contents:
            target.write_bytes(contents)
    return {"status": "prepared", "service": service, "task": task, "owner": record["owner"],
            "handwritten_paths": [script_path] if script_source else [], "source_paths": list(record["source"]),
            "paths": [*paths, api.STATE, api.LOCK], "dependency_sha256": dependency.fingerprint,
            "items": len(data["items"]), "operation": f"{dependency.operation.method} {dependency.operation.path}"}


@dataclass(frozen=True)
class CheckedTask:
    record: dict
    dependency: Dependency
    items: dict
    entry: ast.FunctionDef


def _checked(root, service, task):
    _, identity, paths = _paths(service, task)
    _verify_slots(root, paths)
    version = base.check(root.parent, root)
    _readable_assets(root, version, (api.STATE, api.LOCK))
    state = _state(root)
    record = state.get("custom_tasks", {}).get(identity)
    if not record or record.get("service") != service or record.get("task") != task or record.get("owner") not in {"handwritten", "generated"}:
        base._fail("所选任务未通过自定义任务接入审核")
    script_path, data_path, diagram_path = paths
    outputs = version["seal"]["outputs"]
    script, raw_data, diagram = (_sealed(root, path, outputs) for path in paths)
    if record.get("files") != {path: outputs[path] for path in paths}:
        base._fail("任务登记与已审核文件摘要不符")
    data = _data(raw_data)
    if any(record.get(key) != data[key] for key in ("endpoint_id", "case_id")):
        base._fail("任务数据与所选业务用例绑定已改变")
    dependency = _dependency(root, version, state, service, data["endpoint_id"], data["case_id"])
    if dependency.fingerprint != record.get("dependency_sha256"):
        base._fail("共享接口、用例或业务提交已更新，请重新审核该任务")
    if diagram != _diagram(task, dependency.operation):
        base._fail("任务时序图和实际操作不一致")
    for key, request in data["items"].items():
        _arguments(dependency, key, request)
    return CheckedTask(record, dependency, data["items"], _entry(script, service, task))


def check_custom(root: Path, *, service: str, task: str) -> dict:
    """只静态检查任务、数据、时序图及所选已验收共享操作。"""
    checked = _checked(root, service, task)
    return {"ok": True, "status": "checked", "service": service, "task": task, "execution": "not_run",
            "owner": checked.record["owner"], "paths": list(checked.record["files"]), "items": len(checked.items)}


def _verify_sources(root, checked):
    for path, digest in checked.record["source"].items():
        committed, working = _tracked(root, path, required=True)
        if committed != digest or base._hash(working) != checked.record["files"][path]:
            base._fail(f"已审核原件已改变：{path}")


def validate_custom_publication(root: Path, candidate_root: Path, *, service: str, task: str) -> dict:
    checked = _checked(candidate_root, service, task)
    _verify_sources(root, checked)
    data_input = checked.record.get("data_input")
    if data_input is not None:
        path = _file(root.parent, data_input["path"])
        committed, working = _tracked(root, path, required=True)
        data_path = _paths(service, task)[2][1]
        if committed != data_input["sha256"] or base._hash(working) != checked.record["files"][data_path]:
            base._fail("显式业务数据原件在发布前改变")
    diagram = _paths(service, task)[2][2]
    previous = _file(root, diagram)
    geometry = "unchanged"
    if not previous.is_file() or base._hash(previous.read_bytes()) != checked.record["files"][diagram]:
        candidate_diagram = _file(candidate_root, diagram).read_bytes()
        if base._hash(candidate_diagram) != checked.record["files"][diagram]:
            base._fail("时序图在发布前改变")
        try:
            with TemporaryDirectory(prefix="custom-geometry-", dir=candidate_root.parent) as temporary:
                passed = api._verify_diagram_geometry(Path(temporary), {diagram: candidate_diagram})
        except (OSError, ValueError) as exc:
            raise DevflowError("GATE_FAILED", "自定义任务时序图渲染或几何校验失败", ExitCode.GATE_FAILED) from exc
        if not passed:
            base._fail("自定义任务时序图几何校验未运行（not_run），请在 Mermaid 校验工具就绪后发布")
        geometry = "passed"
    return {"source_paths": list(checked.record["source"]), "files": checked.record["files"], "diagram_geometry": geometry}


def affected_custom(root: Path) -> dict[str, str]:
    """列出已有登记中共享操作已变化的自定义任务。"""
    version = base.check(root.parent, root)
    state = _state(root)
    affected = {}
    for identity, record in state.get("custom_tasks", {}).items():
        try:
            current = _dependency(root, version, state, record["service"], record["endpoint_id"], record["case_id"])
            if current.fingerprint != record["dependency_sha256"]:
                affected[identity] = "共享操作、业务用例或来源提交变化"
        except (DevflowError, KeyError, ValueError, OSError):
            affected[identity] = "共享操作或业务用例无法复核"
    return affected


def _history(directory, expected_scope):
    output = {}
    if not directory.is_dir():
        return output
    for parent in directory.iterdir():
        if not _RUN.fullmatch(parent.name):
            continue
        source = _file(directory, f"{parent.name}/report.json")
        if not source.is_file():
            continue
        report = _json(source.read_bytes())
        if not isinstance(report, dict):
            base._fail("无法核对原自定义批次报告")
        if report.get("scope") != expected_scope:
            continue
        payload = {key: value for key, value in report.items() if key != "receipt_sha256"}
        if report.get("run_id") != parent.name or report.get("receipt_sha256") != base._digest(payload):
            base._fail("自定义批次报告摘要不符")
        output[parent.name] = report
    return output


def _select(history, identity, items, retry_run):
    selection = {base._hash(key.encode()): key for key in items}
    if retry_run is None:
        latest = {}
        for record in sorted(history.values(), key=lambda row: (row["started_at"], row["run_id"])):
            if record.get("binding", {}).get("data_sha256") == identity["data_sha256"]:
                for row in record["items"]:
                    if row["status"] != "pending":
                        latest[row["key_sha256"]] = row["status"]
        if any(status in {"started", "unknown", "rejected"} for status in latest.values()):
            base._fail("同任务输入有未解决条目，请按原批次核对，避免从头重提")
        return selection, None
    original = history.get(retry_run)
    if original is None or original.get("binding") != identity:
        base._fail("原批次报告缺失或环境、目标、脚本、数据、依赖已变化")
    root_id = original["original_run_id"] or retry_run
    origin = history.get(root_id)
    if origin is None or origin.get("binding") != identity or {item["key_sha256"] for item in origin["items"]} != set(selection):
        base._fail("原批次稳定键或运行绑定不匹配")
    latest = {}
    for record in sorted(history.values(), key=lambda row: (row["started_at"], row["run_id"])):
        if record["run_id"] != root_id and record["original_run_id"] != root_id:
            continue
        hashes = [row["key_sha256"] for row in record["items"]]
        if record.get("binding") != identity or len(hashes) != len(set(hashes)) or not set(hashes) <= selection.keys():
            base._fail("关联批次报告存在重复业务键或不一致的输入")
        for row in record["items"]:
            key = row["key_sha256"]
            if latest.get(key) != "succeeded" and row["status"] != "pending":
                latest[key] = row["status"]
    allowed = {key: name for key, name in selection.items() if latest.get(key) == "rejected"}
    if not allowed:
        base._fail("原批次没有明确失败且允许安全重试的条目")
    return allowed, root_id


def _function(node, globals_):
    scope = dict(globals_)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<reviewed-custom-operation>", "exec"), scope)
    return scope[node.name]


def _execute_item(root, environment, checked, request, row, checkpoint):
    dependency = checked.dependency
    state = runtime.Invocation(root, environment, (dependency.operation,), checkpoint=checkpoint)
    row.update(requests=state.requests, assertions=state.assertions)
    row["status"] = "started"
    checkpoint()
    try:
        with runtime.invocation(state):
            wrapper = _function(dependency.facade, {"quote": quote, "request": runtime.request, "JSON_UNSET": runtime.JSON_UNSET})
            response = _function(checked.entry, {})(wrapper, request)
            row["http_status"] = response.status_code
            if response.status_code in dependency.rejected_statuses:
                row["status"] = "rejected"
            else:
                runtime.assert_case(response, dependency.case_data["expected"])
                row["status"] = "succeeded"
    except (AssertionError, DevflowError, RuntimeError, ValueError, TypeError):
        row["status"] = "unknown"
        row["reason"] = "请求结果或业务断言未能核实"
    checkpoint()


def run_custom(root: Path, *, service: str, task: str, env: str | None = None, retry_run: str | None = None,
               recheck: Callable[[], object] | None = None) -> dict:
    """执行单个已封印任务，通过公共预检和逐条持久回执约束请求。"""
    package, _, paths = _paths(service, task)
    if retry_run is not None and (not isinstance(retry_run, str) or not _RUN.fullmatch(retry_run)):
        _argument("--retry-run 需要原运行 ID")
    root = base.checked_path(root.parent, root)
    if root.parent.parent.name == ".dsh-tmp":
        base._fail("候选目录只允许静态检查")
    scope = {"suite": "custom", "service": service, "task": task}
    report = {"schema_version": 1, "run_id": uuid4().hex, "scope": scope, "original_run_id": None,
              "retry_run": retry_run, "status": "blocked", "exit_code": int(ExitCode.GATE_FAILED), "items": [],
              "started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "result_policy": "retain"}
    report_file = reporting.receipt_path(root, report["run_id"], command="custom")
    report["artifact_path"] = str(report_file)

    def checkpoint():
        payload = redact(report)
        write_json(report_file, {**payload, "receipt_sha256": base._digest(payload)})

    operation = None
    with ProjectDomainLock(root.parent, "python-api-custom"):
        try:
            name = runtime.environment_name(root, env)
            report_file = reporting.receipt_path(root, report["run_id"], custom=(name, package))
            report.update(environment=name, artifact_path=str(report_file))
            reporting.log_path(root)
            checked = _checked(root, service, task)
            _verify_sources(root, checked)
            dependency = checked.dependency
            op = operation = dependency.operation
            # 旧回执可能记录已送达但结果未知的写入。迁移核对前不得从头重提。
            if os.path.lexists(root / "reports" / name / "custom" / package):
                base._fail("发现旧自定义任务回执，请先核对旧批次是否有未解决条目并完成显式迁移")
            environment = runtime.preflight(root, name, {package}, writes=op.write)
            business_inputs = runtime._resolve(checked.items, environment.variables)
            binding = {"config_fingerprint": environment.fingerprint, "files": checked.record["files"],
                       "data_sha256": checked.record["files"][paths[1]], "dependency_sha256": dependency.fingerprint,
                       "resolved_inputs_sha256": base._digest(business_inputs)}
            report["binding"] = binding
            selection, origin = _select(_history(report_file.parent.parent, scope), binding, checked.items, retry_run)
            if origin and not dependency.retry_header:
                base._fail("所选 API 没有已审核的幂等重试保障")
            requests = {digest: _arguments(dependency, key, checked.items[key], environment)
                        for digest, key in selection.items()}
            runtime._resolve(dependency.case_data["expected"], environment.variables)
            report.update(original_run_id=origin, items=[{"key_sha256": digest, "status": "pending"} for digest in selection])
            action = "写入并保留结果" if op.write else "只读"
            retry_summary = f"，原批次 {origin}，条目标识 " + ", ".join(key[:12] for key in selection) if origin else ""
            runtime.confirm_execution(environment, scope=f"{service}/{task}，{action}，串行{retry_summary}",
                                      operations=(op,), count=len(selection))
            if recheck is not None:
                recheck()
            confirmed = runtime.preflight(root, env, {package}, writes=op.write)
            runtime.verify_environment(environment, confirmed)
            fresh = _checked(root, service, task)
            _verify_sources(root, fresh)
            if checked.record != fresh.record or _select(_history(report_file.parent.parent, scope), binding, fresh.items, retry_run) != (selection, origin):
                base._fail("确认后任务工件或重试范围已改变")
            if requests != {digest: _arguments(dependency, key, fresh.items[key], confirmed)
                            for digest, key in selection.items()}:
                base._fail("确认后请求参数已改变")
            checkpoint()
            for row in report["items"]:
                _execute_item(root, confirmed, checked, requests[row["key_sha256"]], row, checkpoint)
            if all(row["status"] == "succeeded" for row in report["items"]):
                report.update(status="completed", exit_code=0)
            else:
                report.update(status="failed", exit_code=int(ExitCode.TEST_FAILED))
        except DevflowError as exc:
            report.update(error=exc.message, error_code=exc.code, exit_code=int(exc.exit_code))
        except (OSError, ValueError, TypeError, KeyError, SyntaxError, yaml.YAMLError) as exc:
            report.update(error=f"自定义任务门禁异常 ({type(exc).__name__})")
        except KeyboardInterrupt:
            report["error"] = "自定义批次已中断，执行中的条目需人工核对"
            raise
        finally:
            report["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
            report["counts"] = {status: sum(row["status"] == status for row in report["items"])
                                for status in ("succeeded", "rejected", "unknown", "pending", "started")}
            counts = report["counts"]
            report["case_counts"] = {"total": len(report["items"]), "passed": counts["succeeded"], "failed": counts["rejected"],
                                     "unexecuted": counts["pending"] + counts["started"] + counts["unknown"]}
            cases = []
            if operation is not None:
                target = {"service": operation.service, "method": operation.method, "path": operation.path,
                          "role": "business", "step_id": None}
                status_map = {"succeeded": "passed", "rejected": "failed"}
                cases = [{**row, "status": status_map.get(row["status"], "unexecuted"), "verification_targets": [target]}
                         for row in report["items"] or [{"status": "pending", "reason": report.get("error")}]]
            report["interface_summary"] = reporting.interface_summary(cases)
            try:
                report["log_path"] = reporting.append_log(root, report)
            except (DevflowError, OSError):
                report["log_error"] = "无法追加执行日志"
                if not report["exit_code"]:
                    report.update(status="blocked", exit_code=int(ExitCode.GATE_FAILED), error=report["log_error"])
            checkpoint()
            reporting.show_summary(report)
    return redact(report)
