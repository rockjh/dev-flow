"""把已审核的业务脚本绑定到受控请求和执行回执。"""

from __future__ import annotations

import os
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from ..core.errors import ExitCode
from . import runtime
from .runner import Case, _ID, _OPERATING_PHASES, _RESTORE_PHASES, _operation, _test_path
from .transport import READ_METHODS


_PATH_PARAMETER = re.compile(r"\{([^{}\/]+)\}")


def load_package_data(root: Path, directory: Path) -> dict[str, Any] | None:
    """严格读取独立 API 业务包的同级 data.json，不做旧数据格式回退。

    缺失时返回 None：没有声明数据引用的旧式静态脚本仍可按原有常量方式核对；
    任何脚本一旦调用 case_data()，核对器会在缺少此文件时失败。
    """
    root = root.resolve()
    directory = runtime._inside(root, directory.resolve())
    path = runtime._inside(root, directory / "data.json")
    if not path.exists() and not path.is_symlink():
        return None
    try:
        raw = path.read_bytes().decode("utf-8")

        def unique(pairs):
            result = dict(pairs)
            if len(pairs) != len(result):
                raise ValueError("重复键")
            return result

        def invalid_constant(_value):
            raise ValueError("非有限数字")

        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise runtime._error("业务包 data.json 缺失、无法读取或不是严格 JSON") from None
    if not isinstance(value, dict) or not value:
        raise runtime._error("业务包 data.json 必须按稳定用例 ID 提供步骤映射")
    for case_id, steps in value.items():
        if not isinstance(case_id, str) or not _ID.fullmatch(case_id) or not isinstance(steps, dict) or not steps:
            raise runtime._error("业务包 data.json 的用例 ID 或步骤映射无效")
        for step, arguments in steps.items():
            allowed = {"params", "headers", "omit_headers", "json", "data", "files", "signing", "path_params",
                       "operation", "values", "selector", "expect"}
            if (not isinstance(step, str) or not _ID.fullmatch(step) or not isinstance(arguments, dict)
                    or set(arguments) - allowed):
                raise runtime._error("业务包 data.json 的步骤入参无效")
        from .api_render import _data_strings

        try:
            _data_strings(steps)
        except ValueError:
            raise runtime._error("业务包 data.json 含无效的环境变量或敏感字面量") from None
    return value


def select(root: Path, *, suite: str, service: str | None, module: str | None, scenario: str | None,
           script: str | None, case_ids: list[str] | None, files: set[Path]) -> list[Case]:
    from .business import selected_cases

    rows = selected_cases(root, suite=suite, service=service, module=module, scenario=scenario)
    direct = _test_path(root, root / "api" / service / module, script) if script is not None else None
    cases = []
    for row in rows:
        owner, package, kind = row["service"], row["module"], row["suite"]
        directory = root / ("api" if kind == "api" else "scenarios") / owner / package
        path = _test_path(root, directory, row["file"]) if row.get("file") else None
        if direct is not None and path != direct:
            continue
        status = row["status"]
        filtered = case_ids is not None and row["id"] not in case_ids
        runnable = status == "runnable"
        if row.get("characterization") and runnable:
            raise runtime._error("现状查证不得绑定可执行用例，请在候选中重新复核")
        if runnable and (path is None or not row.get("function")):
            raise runtime._error("已审核业务用例缺少测试脚本或 pytest 节点")
        if runnable and not filtered:
            files.update(runtime._inside(root, root / name) for name in row.get("dependencies", ()))
            if diagram_file := row.get("diagram", {}).get("file"):
                files.add(runtime._inside(root, root / diagram_file))
        analyzed = row.get("operations", [])
        component_ops = tuple(item for item in analyzed if item.get("kind") == "component")
        http_rows = [item for item in analyzed if item.get("kind") != "component"]
        operations = tuple(_operation(item["service"], item["method"], item.get("protocol_path", item["path"]),
                                      item.get("side_effect"), reviewed_effect=item.get("reviewed_effect"))
                           for item in http_rows)
        unknown = any(op.reviewed_effect == "unknown" for op in operations)
        scripted = runnable or unknown and path is not None and bool(row.get("function"))
        steps: dict[str, tuple[str, runtime.Operation]] = {}
        recovery = row.get("recovery", {})
        if runnable and not unknown:
            steps = _steps(http_rows, operations, recovery)
        targets = tuple(op for item, op in zip(http_rows, operations) if item.get("phase", "business") in {"business", "observe"})
        reason = "" if runnable else row.get("reason") or status
        if unknown:
            reason = "存在实际影响未知的操作"
        case_row = Case(
            kind, row["id"], path, row.get("function"), runnable and not (filtered or unknown),
            "filtered" if filtered else reason,
            service=owner, module=package, scenario=row.get("scenario") or (package if kind == "e2e" else None),
            operations=() if steps else operations, steps=steps,
            services=tuple(sorted({owner, *(op.service for op in operations)})), recovery=recovery,
            script_operations=tuple(analyzed) if scripted else (), requires_project_mock=bool(row.get("requires_mock")),
            component_operations=component_ops,
            target_operations=targets, endpoint_role=status if status in {"test_support", "excluded"} else None,
            characterization=row.get("characterization") is True,
        )
        _component_steps(case_row, root, None)
        cases.append(case_row)
    if (service is not None or module is not None or scenario is not None or direct is not None) and not cases:
        raise runtime._error("找不到选定的业务服务、包、场景或脚本", ExitCode.NOT_FOUND)
    return cases


def _forbidden_data_ref(value: Any) -> bool:
    if isinstance(value, dict):
        if set(value) & {"$response", "$interpolate", "$data", "$ref", "$handle"}:
            return True
        return any(_forbidden_data_ref(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_forbidden_data_ref(item) for item in value)
    return False


def _response_binding(value: Any) -> bool:
    """请求值是否由前序响应或受控拼接提供（与 data.json 的静态数据引用不同）。"""
    if isinstance(value, dict):
        if "$response" in value or "$interpolate" in value or "$handle" in value:
            return True
        return any(_response_binding(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_response_binding(item) for item in value)
    return False


def _preflight_binding(value: Any, data: dict[str, Any], rows: tuple[dict[str, Any], ...], ordinal: int) -> Any:
    """取出静态数据；运行中才产生的值只检查其引用目标和顺序。"""
    if isinstance(value, dict):
        if set(value) == {"$data"}:
            return _step_data_value(data, rows[ordinal - 1], value["$data"])
        if set(value) == {"$response"}:
            ref = value["$response"]
            if (not isinstance(ref, dict) or set(ref) != {"operation", "json_path"}
                    or type(ref["operation"]) is not int or not 0 < ref["operation"] < ordinal
                    or rows[ref["operation"] - 1].get("kind") == "component"
                    or not rows[ref["operation"] - 1].get("assertions")):
                raise ValueError("关联值须引用此前已验证的 HTTP 响应")
            runtime._lookup({}, ref["json_path"])
            return value
        if set(value) == {"$handle"}:
            if not isinstance(value["$handle"], str) or not any(
                row.get("kind") == "component" and row.get("action") == "prepare"
                and row.get("step_id") == value["$handle"] for row in rows[:ordinal - 1]
            ):
                raise ValueError("组件句柄须引用此前已登记的准备步骤")
            return value
        if set(value) == {"$interpolate"}:
            parts = value["$interpolate"]
            if not isinstance(parts, list) or not parts:
                raise ValueError("关联值拼接格式无效")
            return {"$interpolate": [_preflight_binding(item, data, rows, ordinal) for item in parts]}
        if set(value) & {"$data", "$response", "$handle", "$interpolate", "$ref"}:
            raise ValueError("业务数据引用格式无效")
        return {key: _preflight_binding(item, data, rows, ordinal) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_preflight_binding(item, data, rows, ordinal) for item in value]
    return value


def load_execution_data(root: Path, directory: Path, case: Case,
                        env: runtime.Environment, files: set[Path] | None = None) -> dict[str, Any]:
    """加载当前用例的步骤入参副本并校验环境变量引用，绝不泄露其他用例数据。"""
    package_data = load_package_data(root, directory)
    rows = case.script_operations
    if package_data is None:
        if not any(row.get("data_sources") for row in rows):
            # 兼容测试辅助构造的无 data.json 静态请求；真实渲染产物必带 data.json。
            for row in rows:
                if row.get("kind") != "component":
                    preflight_operation(root, row, env, files if files is not None else set())
            return {}
        raise runtime._error("当前接口用例缺少已登记的同包 data.json")
    data = package_data.get(case.id)
    if not isinstance(data, dict):
        raise runtime._error("同包 data.json 缺少当前接口用例")
    steps = {row.get("step_id") or "business" for row in rows}
    if set(data) != steps:
        raise runtime._error("data.json 步骤与已审核业务脚本不一致")
    for ordinal, row in enumerate(rows, 1):
        step = row.get("step_id") or "business"
        arguments = data[step]
        request = row.get("request", {})
        component = row.get("kind") == "component"
        if not isinstance(request, dict) or set(request) - {key for key, value in request.items() if _response_binding(value)} != (
                set(arguments) if component else set(arguments) - {"path_params"}):
            raise runtime._error("data.json 步骤入参与已审核业务脚本不一致")
        if _forbidden_data_ref(arguments):
            raise runtime._error("data.json 不得包含关联引用或插值指令")
        try:
            bound = _preflight_binding(request, data, rows, ordinal)
            assertions = _preflight_binding(row.get("assertions", ()), data, rows, ordinal)
            runtime._resolve(_preflight_binding(row.get("poll_condition"), data, rows, ordinal), env.variables)
            for key, ref in row.get("path_binding", {}).items():
                _preflight_binding({"$response": ref}, data, rows, ordinal)
        except (TypeError, KeyError, ValueError, IndexError):
            raise runtime._error("步骤引用缺失、越界或未关联已验证来源") from None
        if component:
            from . import component_controls as controls

            source = env.config.get("data_sources", {}).get(row.get("source"), {})
            resource = source.get("resources", {}).get(row.get("resource"))
            if resource is None:
                raise runtime._error("组件操作引用未登记资源")
            checked = {**row, "request": runtime._resolve(bound, env.variables)}
            checker = {"prepare": controls._check_prepare_permission, "observe": controls._check_observe_permission,
                       "cleanup": controls._check_cleanup_permission}[row["action"]]
            checker(source, resource, checked, static=True)
        else:
            template = row.get("protocol_path") or row.get("path")
            parameters = _PATH_PARAMETER.findall(template) if isinstance(template, str) else []
            declared = arguments.get("path_params", {})
            if row.get("path_binding"):
                if "path_params" in arguments or set(row["path_binding"]) != set(parameters):
                    raise runtime._error("动态路径参数只能由已观察的前序响应字段提供")
            elif not isinstance(declared, dict) or set(declared) != set(parameters) or any(
                    type(item) not in {str, int, float, bool} or str(item) in {"", ".", ".."} or "${" in str(item)
                    for item in declared.values()):
                raise runtime._error("data.json 路径参数须与协议模板一致且为静态非空标量")
            elif parameters:
                from urllib.parse import quote

                path = _PATH_PARAMETER.sub(lambda match: quote(str(declared[match[1]]), safe=""), template)
                if path != row.get("path"):
                    raise runtime._error("data.json 路径参数与已审核请求不一致")
            preflight_operation(root, {**row, "request": bound, "assertions": assertions}, env,
                                files if files is not None else set())
    return data


def _steps(rows: list[dict[str, Any]], operations: tuple[runtime.Operation, ...],
           recovery: dict[str, str]) -> dict[str, tuple[str, runtime.Operation]]:
    if not operations or not any(item.get("phase", "business") == "business" for item in rows):
        raise runtime._error("业务脚本缺少可验证的业务请求")
    bound = [row.get("step_id") for row in rows]
    if not any(bound) and not recovery and not any(op.write for op in operations):
        return {}
    steps = {}
    for key, row, op in zip(bound, rows, operations):
        phase = row.get("phase", "business")
        if not isinstance(key, str) or not _ID.fullmatch(key) or key in steps or phase not in (*_OPERATING_PHASES, *_RESTORE_PHASES):
            raise runtime._error("业务脚本的显式步骤缺失、重复或顺序无效")
        if phase in {"smoke", "observe", "verify"} and op.write:
            raise runtime._error("冒烟、观察与恢复校验必须是只读操作")
        steps[key] = (phase, op)
    writes = {key for key, (phase, op) in steps.items() if op.write and phase not in _RESTORE_PHASES}
    restore_steps = {key for key, (phase, _) in steps.items() if phase in _RESTORE_PHASES}
    if set(recovery) != restore_steps or set(recovery.values()) != writes:
        raise runtime._error("业务脚本的清理和恢复校验必须绑定发起写入的步骤")
    for producer in writes:
        if [steps[key][0] for key in steps if recovery.get(key) == producer] != ["cleanup", "verify"]:
            raise runtime._error("每次写入必须依次关联清理和恢复校验")
    return steps


def _component_steps(case: Case, root: Path, env: runtime.Environment) -> None:
    """把组件步骤登记到现有步骤机，组件操作使用只读占位以保留阶段顺序。"""
    component = getattr(case, "component_operations", ())
    if not component:
        return
    for op in component:
        step_id, phase = op.get("step_id"), op.get("phase", "business")
        if not isinstance(step_id, str) or not _ID.fullmatch(step_id):
            raise runtime._error("组件步骤 ID 无效")
        if step_id in case.steps:
            # 与 HTTP 共用同一 scene step 时保持 HTTP 操作。
            continue
        case.steps[step_id] = (phase, runtime.Operation("component:" + op["source"], "COMPONENT", op["resource"], False))
    # 步骤顺序必须与已审核脚本的操作顺序一致，恢复时才能按同一 ordinal 对账。
    ordered = {}
    for row in case.script_operations:
        key = row.get("step_id") or "business"
        if key in case.steps and key not in ordered:
            ordered[key] = case.steps[key]
    for key, value in case.steps.items():
        ordered.setdefault(key, value)
    case.steps = ordered


def mock_unavailable(root: Path, name: str) -> bool:
    config, _ = runtime._read_yaml(root, root / "env" / f"{name}.yaml", strict=True)
    safety = config.get("safety")
    return not (isinstance(safety, dict) and safety.get("exclusive_mock_target") is True
                and safety.get("test_environment") is True and safety.get("protected") is False
                and os.environ.get("PYTHON_API_AUTHORIZED_ENVIRONMENT") == name
                and os.environ.get("PYTHON_API_AUTHORIZATION_REF", "").strip()
                and os.environ.get("DEVFLOW_MOCK_EVIDENCE_REF", "").strip())


def check_reviewed_path(row: dict[str, Any], path: str | None) -> None:
    # 解码后再次对照全部同方法路径，防止动态值进入同服务的其他协议操作。
    peers = row.get("protocol_peers")
    if not isinstance(peers, (list, tuple)) or any(not isinstance(peer, str) for peer in peers):
        raise runtime._error("复核操作的协议路径范围无效")
    if path is None:
        return
    service, method, actual = row["service"], row["method"], unquote(path)
    if any(runtime.Operation(service, method, unquote(peer), False).matches(service, method, actual) for peer in peers):
        raise runtime._error("实际请求路径同时匹配其他协议操作，须重新复核")


def _variable_input(value):
    if isinstance(value, str):
        return "${" in value
    if isinstance(value, dict):
        return ("$response" in value or "$handle" in value or "$data" in value or "$interpolate" in value
                or any(_variable_input(item) for item in value.values()))
    if isinstance(value, (list, tuple)):
        return any(_variable_input(item) for item in value)
    return False


def preflight_operation(root: Path, row: dict[str, Any], env: runtime.Environment, files: set[Path]) -> None:
    arguments = row.get("request", {})
    effect = row.get("reviewed_effect")
    if effect == "unknown":
        raise runtime._error("实际操作影响未知，禁止执行")
    if effect is not None:
        check_reviewed_path(row, None if row.get("path_binding") else row["path"])
    if effect == "read" and row["method"] not in READ_METHODS:
        if env.config["safety"]["protected"]:
            raise runtime._error("受保护环境禁止执行此类复核只读操作", ExitCode.UNAUTHORIZED)
        headers = arguments.get("headers") or {}
        omitted = arguments.get("omit_headers") or ()
        if not isinstance(headers, dict) or not isinstance(omitted, (tuple, list)) or any(not isinstance(name, str) for name in omitted):
            raise runtime._error("复核只读操作的请求头配置无效")
        overridden = {name.casefold() for name in (*headers, *omitted)}
        inherited = env.targets[row["service"]].variable_business_headers - overridden
        variable_header = inherited or any(_variable_input(value) and not runtime._credential_header(name)
                                           for name, value in headers.items())
        if row.get("path_binding") or variable_header or any(
            _variable_input(value) for key, value in arguments.items() if key not in {"headers", "signing"}
        ):
            raise runtime._error("复核只读操作含动态业务输入，须固定实际请求条件")
    for key, value in arguments.items():
        if key == "headers" and value is not None:
            if isinstance(value, dict) and not _response_binding(value):
                runtime._check_credential_fields(value, negative=True)
            else:
                raise runtime._error("请求头只能使用本步已登记的静态业务头")
        if key == "signing" and value is not None:
            runtime._check_signing(value)
        variables = env.environ if key in {"headers", "signing"} else env.variables
        runtime._resolve(value, variables)
    runtime._resolve(row.get("assertions", ()), env.variables)
    uploads = arguments.get("files")
    if uploads is not None:
        if not isinstance(uploads, dict):
            raise runtime._error("业务脚本上传项需要绑定 QA 样本")
        for raw in uploads.values():
            if isinstance(raw, dict) and set(raw) == {"$data"}:
                continue
            if not isinstance(raw, str) or "${" in raw or "\\" in raw or ":" in raw or Path(raw).is_absolute():
                raise runtime._error("业务脚本上传项需要静态 POSIX 相对路径")
            path = runtime._inside(root, root / raw)
            operation_file = runtime._inside(root, root / row["file"])
            if not path.is_relative_to(operation_file.parent / "data") or not path.is_file():
                raise runtime._error("业务脚本上传样本须位于实际操作的包内 data 目录")
            files.add(path)


def _response_value(state: runtime.Invocation, reference: dict[str, Any], before: int) -> Any:
    if not 0 < reference["operation"] < before:
        raise ValueError("关联值必须来自此前的请求")
    for response, request_id in reversed(state.responses):
        event = state.requests[request_id - 1]
        if event.get("operation_index") == reference["operation"] and any(
            check["request_id"] == request_id and check["passed"] for check in state.assertions
        ):
            value = runtime._lookup(response.json(), reference["json_path"])
            if value is not runtime._MISSING and "${" not in str(value):
                return value
    raise ValueError("缺少已验证的关联响应字段")


def _data_value(state: runtime.Invocation, path: list[Any], ordinal: int) -> Any:
    """只从当前用例、当前步骤的已登记入参取值；缺失或不合法时拒绝匹配。"""
    return _step_data_value(state.data, state.script_operations[ordinal - 1], path)


def _step_data_value(data: dict[str, Any], row: dict[str, Any], path: list[Any]) -> Any:
    if (not isinstance(path, list) or len(path) < 2 or any(
            not (isinstance(key, str) and key or type(key) is int and key >= 0) for key in path)):
        raise ValueError("业务数据引用路径无效")
    step = row.get("step_id") or "business"
    if path[0] != step:
        raise ValueError("业务数据引用不属于当前步骤")
    data = data.get(step) if isinstance(data, dict) else None
    if not isinstance(data, dict):
        raise ValueError("当前用例缺少业务入参")
    value: Any = data
    for key in path[1:]:
        if isinstance(key, str) and isinstance(value, dict) and key in value:
            value = value[key]
        elif type(key) is int and isinstance(value, list) and key < len(value):
            value = value[key]
        else:
            raise ValueError("当前用例业务入参缺少所引用的字段")
    return value


def _bound(state: runtime.Invocation, ordinal: int, value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$data"}:
            return _data_value(state, value["$data"], ordinal)
        if set(value) == {"$response"}:
            return _response_value(state, value["$response"], ordinal)
        if set(value) == {"$interpolate"}:
            return "".join(str(_bound(state, ordinal, item)) for item in value["$interpolate"])
        if set(value) == {"$handle"}:
            return _handle_value(state, value["$handle"])
        return {key: _bound(state, ordinal, item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_bound(state, ordinal, item) for item in value]
    return value


def _handle_value(state: runtime.Invocation, step_id: str) -> Any:
    """读取本次测试准备步骤返回的受控资源键，只允许 key。"""
    if not isinstance(step_id, str) or not step_id:
        raise ValueError("受控资源句柄引用无效")
    result = state.component_handles.get(step_id)
    if not isinstance(result, dict) or "key" not in result:
        raise ValueError("已审核组件准备未产生受控句柄")
    return result["key"]


def check_path_binding(state: runtime.Invocation, ordinal: int, path: str) -> bool:
    row = state.script_operations[ordinal - 1]
    if bindings := row.get("path_binding"):
        bound = _PATH_PARAMETER.sub(lambda match: str(_response_value(state, bindings[match[1]], ordinal)), row["protocol_path"])
        return bound == path
    if isinstance(row.get("protocol_path"), str) and _PATH_PARAMETER.search(row["protocol_path"]):
        step = row.get("step_id") or "business"
        parameters = state.data.get(step, {}).get("path_params") if isinstance(state.data, dict) else None
        if isinstance(parameters, dict):
            from urllib.parse import quote

            names = _PATH_PARAMETER.findall(row["protocol_path"])
            if any(name not in parameters for name in names):
                return False
            bound = _PATH_PARAMETER.sub(lambda match: quote(str(parameters[match[1]]), safe=""), row["protocol_path"])
            return bound == path
    return row["path"] == path


def check_arguments(state: runtime.Invocation, ordinal: int, arguments: dict[str, Any]) -> bool:
    expected = state.script_operations[ordinal - 1].get("request", {})

    def shape(value):
        if isinstance(value, dict):
            return {key: shape(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [shape(item) for item in value]
        return value

    for name, actual in arguments.items():
        default = runtime.JSON_UNSET if name == "json" else None
        try:
            binding = _bound(state, ordinal, expected.get(name, default))
        except (ValueError, KeyError, TypeError, IndexError):
            return False
        if not runtime._same(binding, shape(actual)):
            return False
    for name, expected_value in expected.items():
        if name in arguments:
            continue
        default = runtime.JSON_UNSET if name == "json" else None
        try:
            binding = _bound(state, ordinal, expected_value)
        except (ValueError, KeyError, TypeError, IndexError):
            return False
        if not runtime._same(binding, default):
            return False
    return True


def operation_evidence(state: runtime.Invocation, ordinal: int) -> bool:
    events = [event for event in state.requests if event.get("operation_index") == ordinal]
    if not events or any(event["outcome"] != "completed" for event in events):
        return False
    request_id = events[-1]["id"]
    checks = [check for check in state.assertions if check["request_id"] == request_id]
    if not all(check["passed"] for check in checks) or not any(check["check"] == "status" for check in checks):
        return False
    row = state.script_operations[ordinal - 1]
    if row.get("phase", "business") == "verify" and not any(check["check"] != "status" for check in checks):
        return False

    actual = [_resolved_spec(state, ordinal, spec, state.environment.variables, {})
              for key, spec in state.assertion_specs if key == request_id]
    try:
        expected = [_bound(state, ordinal, _resolved_spec(state, ordinal, spec, state.environment.variables, {}))
                    for spec in row.get("assertions", ())]
        if condition := row.get("poll_condition"):
            response = next(response for response, key in state.responses if key == request_id)
            field = condition["field"]
            observed = response.status_code if field == "status" else runtime._lookup(response.json(), field)
            if not runtime._same(observed, _bound(state, ordinal, condition["equals"])):
                return False
    except (ValueError, KeyError, TypeError, IndexError):
        return False
    verified = all(any(runtime._same(spec, seen) for seen in actual) for spec in expected)
    if verified:
        events[-1]["verification_passed"] = True
    return verified


def _resolved_spec(state: runtime.Invocation, ordinal: int, spec: dict[str, Any],
                   variables: dict[str, str], markers: dict[str, str]) -> dict[str, Any]:
    """在解析断言时把当前用例数据引用替换成实际取值，避免影响环境变量解析。"""
    def resolve(value: Any) -> Any:
        if isinstance(value, dict):
            if set(value) == {"$data"}:
                return _bound(state, ordinal, value)
            return {key: resolve(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolve(item) for item in value]
        return value

    return runtime._resolve_assertion(resolve(spec), variables, markers)
