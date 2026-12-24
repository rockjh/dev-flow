"""生成的 API 与 E2E 脚本共用的运行时和断言。"""

from __future__ import annotations

import copy
import hashlib
import math
import os
import re
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlsplit

import yaml

from ..core.errors import DevflowError, ExitCode
from ..core.qa_workspace import _MappingLoader
from ..core.redaction import SENSITIVE_KEY
from .transport import JSON_UNSET, METHODS, READ_METHODS, Response, checked_base_url, checked_path, merge_headers, send


_ENVIRONMENT = re.compile(r"[a-z][a-z0-9_-]*")
_PROTECTED = re.compile(r"(?:^|[-_.])(?:prod|production|prd|live|online)(?=$|[-_.])", re.I)
_VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_AUTH_HEADER = re.compile(r"(?:signature|auth|api[-_]?key)$", re.I)
MOCK_BUSINESS_STEP = "mock.business"
T = TypeVar("T")


def _error(message: str, exit_code: ExitCode = ExitCode.GATE_FAILED) -> DevflowError:
    codes = {
        ExitCode.ARGUMENT: "INVALID_ARGUMENT", ExitCode.NOT_FOUND: "TARGET_NOT_FOUND",
        ExitCode.CREDENTIAL: "CREDENTIAL_INVALID", ExitCode.UNAUTHORIZED: "AUTHORIZATION_REQUIRED",
    }
    return DevflowError(codes.get(exit_code, "GATE_FAILED"), message, exit_code)


def _inside(root: Path, path: Path) -> Path:
    if not path.is_relative_to(root) or path.resolve() != path:
        raise _error("QA 工件路径不得越界或使用链接")
    return path


def _read_yaml(root: Path, path: Path, *, strict: bool = False) -> tuple[dict[str, Any], bytes]:
    _inside(root, path)
    try:
        raw = path.read_bytes()
        value = yaml.load(raw, Loader=_MappingLoader) if strict else yaml.safe_load(raw)
    except (OSError, UnicodeError, yaml.YAMLError, RecursionError):
        raise _error(f"无法读取 QA YAML: {path.relative_to(root).as_posix()}") from None
    if not isinstance(value, dict):
        raise _error(f"QA YAML 必须是映射: {path.relative_to(root).as_posix()}")
    return value, raw


def _resolve(value: Any, environ: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        def resolve(match: re.Match[str]) -> str:
            name = match.group(1)
            actual = environ.get(name, "")
            if not actual.strip():
                raise _error(f"缺少运行环境变量 {name}", ExitCode.CREDENTIAL)
            return actual

        if "${" in _VARIABLE.sub("", value):
            raise _error("环境变量占位符无效")
        return _VARIABLE.sub(resolve, value)
    if isinstance(value, Mapping):
        return {key: _resolve(item, environ) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return type(value)(_resolve(item, environ) for item in value)
    return value


def _credential_header(key: Any) -> bool:
    return isinstance(key, str) and bool(SENSITIVE_KEY.search(key) or _AUTH_HEADER.search(key))


def _check_credential_fields(headers: Mapping[str, Any], *, negative: bool = False) -> None:
    for key, value in headers.items():
        if _credential_header(key) and not (
            isinstance(value, str) and re.fullmatch(r"(?:(?:Bearer|Basic) )?\$\{[A-Za-z_][A-Za-z0-9_]*\}", value, re.I)
            or negative and key.casefold() == "authorization" and value == "Bearer __INVALID_TOKEN__"
        ):
            raise _error("敏感请求头必须使用运行环境变量引用", ExitCode.CREDENTIAL)


@dataclass(frozen=True, repr=False)
class Target:
    base_url: str
    headers: dict[str, str]
    timeout: float
    signing: Any
    variable_business_headers: frozenset[str] = frozenset()


@dataclass(frozen=True, repr=False)
class Environment:
    name: str
    fingerprint: str
    targets: dict[str, Target]
    environ: Mapping[str, str]
    config: dict[str, Any] = field(default_factory=dict)

    @property
    def variables(self) -> dict[str, str]:
        return {**self.config.get("values", {}), **self.environ}


_CONFIRMATION = {name: f"确认执行{name}环境" for name in ("test", "uat", "prod")}


def _environment_name(selected: str | None, config: Mapping[str, Any]) -> str:
    name = selected if selected is not None else config.get("active_environment")
    if not isinstance(name, str) or not _ENVIRONMENT.fullmatch(name):
        raise _error("缺少有效 active_environment 或 --env")
    return name


def environment_name(root: Path, selected: str | None) -> str:
    config, _ = _read_yaml(root, root / "conf/config.yaml", strict=True)
    return _environment_name(selected, config)


def preflight(root: Path, selected: str | None, services: set[str], *, writes: bool) -> Environment:
    common, config_raw = _read_yaml(root, root / "conf/config.yaml", strict=True)
    name = _environment_name(selected, common)
    if _PROTECTED.search(name):
        raise _error("禁止选择生产或在线环境", ExitCode.UNAUTHORIZED)
    config, env_raw = _read_yaml(root, root / "env" / f"{name}.yaml", strict=True)
    safety = config.get("safety")
    if not isinstance(safety, dict) or any(type(safety.get(key)) is not bool for key in (
        "test_environment", "side_effects_allowed", "protected",
    )):
        raise _error("环境必须显式配置 safety 的三个布尔开关")
    if safety["protected"]:
        raise _error("禁止执行受保护环境", ExitCode.UNAUTHORIZED)
    environ = dict(os.environ)
    if writes and (
        safety["protected"] or not safety["test_environment"] or not safety["side_effects_allowed"]
        or environ.get("PYTHON_API_AUTHORIZED_ENVIRONMENT") != name
        or not environ.get("PYTHON_API_AUTHORIZATION_REF", "").strip()
    ):
        raise _error("当前环境缺少写入许可或本次运行的环境授权", ExitCode.UNAUTHORIZED)
    allowed = safety.get("allowed_targets")
    available = config.get("services")
    if not isinstance(allowed, list) or not allowed or not isinstance(available, dict):
        raise _error("环境必须定义 safety.allowed_targets 和 services")
    # 只解析实际选中服务的配置。其他服务可能属于另一组凭据。
    allowed_literal = {item for item in allowed if isinstance(item, str)}
    allowed_static: set[str] = set()
    for item in allowed_literal:
        if _VARIABLE.search(item):
            continue
        try:
            allowed_static.add(checked_base_url(item))
        except ValueError:
            raise _error("目标白名单含无效 base_url") from None
    from .component_controls import validate_config

    # 仅对显式开启组件控制的环境要求授权并解析组件凭据；未配置的环境保持旧行为。
    # 此处在任何组件连接、HTTP 请求和返回已确认配置前完成，拒绝值不进入报告。
    if safety.get("component_controls_allowed") is True:
        validate_config({**config, "safety": safety}, name, environ)
    targets = {}
    for service in sorted(services):
        settings = available.get(service)
        if not isinstance(settings, dict):
            raise _error(f"环境缺少选中服务 {service}")
        unresolved = settings.get("base_url")
        try:
            resolved = checked_base_url(_resolve(unresolved, environ))
        except ValueError:
            raise _error(f"服务 {service} 的 base_url 格式无效") from None
        if _PROTECTED.search(urlsplit(resolved).hostname or ""):
            raise _error(f"服务 {service} 的地址属于受保护目标", ExitCode.UNAUTHORIZED)
        if resolved not in allowed_static and not (isinstance(unresolved, str) and unresolved in allowed_literal):
            # 单独命名的白名单引用可以授权，但不解析其他服务的缺失值。
            matched = False
            for item in allowed_literal:
                if _VARIABLE.search(item) and all(environ.get(key, "").strip() for key in _VARIABLE.findall(item)):
                    try:
                        matched |= checked_base_url(_resolve(item, environ)) == resolved
                    except ValueError:
                        raise _error("目标白名单含无效 base_url") from None
            if not matched:
                raise _error(f"服务 {service} 的 base_url 未列入授权白名单", ExitCode.UNAUTHORIZED)
        global_headers = common.get("headers", {})
        environment_headers = config.get("headers", {})
        headers = settings.get("headers", {})
        signing = settings.get("signing")
        timeout = settings.get("timeout_seconds", config.get("timeout_seconds", common.get("timeout_seconds", 15)))
        if (not all(isinstance(item, dict) for item in (global_headers, environment_headers, headers))
                or type(timeout) not in {int, float} or not 0 < timeout <= 120):
            raise _error(f"服务 {service} 的 headers 或 timeout_seconds 无效")
        header_inputs = {}
        for item in (global_headers, environment_headers, headers):
            _check_credential_fields(item)
            header_inputs.update((key.casefold(), value) for key, value in item.items() if isinstance(key, str))
        if signing is not None:
            _check_signing(signing)
        try:
            merged = merge_headers(_resolve(global_headers, environ), _resolve(environment_headers, environ))
            headers = merge_headers(merged, _resolve(headers, environ))
        except (ValueError, TypeError):
            raise _error(f"服务 {service} 的 headers 格式无效") from None
        variable_headers = frozenset(key for key, value in header_inputs.items()
                                     if isinstance(value, str) and "${" in value and not _credential_header(key))
        targets[service] = Target(resolved, headers, timeout, _resolve(signing, environ), variable_headers)
    # 只保存配置与目标摘要，配置中的凭据值不参与摘要。
    target_digest = "\0".join(f"{key}={val.base_url}" for key, val in targets.items()).encode()
    fingerprint = hashlib.sha256(config_raw + b"\0" + env_raw + b"\0" + target_digest).hexdigest()
    common_values, environment_values = common.get("values", {}), config.get("values", {})
    if not all(isinstance(values, dict) and all(
        isinstance(key, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) and isinstance(value, str)
        for key, value in values.items()
    ) for values in (common_values, environment_values)):
        raise _error("公共执行 values 必须映射变量名到字符串")
    values = _resolve({**common_values, **environment_values}, environ)
    # 组件连接字段可能来自运行环境变量；在同一个已冻结的指纹里绑定解析后的目标。
    # 原始 env 文件摘要仍保留，因此凭据引用或任何静态字段变动都会使确认失效。
    resolved_config = {**config, "values": values}
    if safety.get("component_controls_allowed") is True:
        resolved_config["data_sources"] = validate_config(config, name, environ)
        component_targets = []
        for source in resolved_config["data_sources"].values():
            if source["driver"] == "mysql":
                component_targets.append(
                    f"mysql:{_resolve(source['host'], environ)}:{source['port']}/{_resolve(source['database'], environ)}")
            elif source["driver"] == "redis":
                component_targets.append(
                    f"redis:{_resolve(source['host'], environ)}:{source.get('port', 6379)}/{source.get('db', 0)}")
            elif source["driver"] == "elasticsearch":
                component_targets.extend(f"es:{_resolve(item, environ).rstrip('/')}" for item in source["urls"])
            elif source["driver"] == "kafka":
                component_targets.extend(f"kafka:{item.strip()}"
                                         for item in _resolve(source["bootstrap_servers"], environ).split(","))
        fingerprint = hashlib.sha256(config_raw + b"\0" + env_raw + b"\0" + target_digest
                                     + b"\0" + "\0".join(sorted(component_targets)).encode("utf-8")).hexdigest()
    return Environment(name, fingerprint, targets, environ, resolved_config)


def verify_environment(previous: Environment, current: Environment) -> None:
    if execution_environment_stamp(previous) != execution_environment_stamp(current):
        raise _error("执行确认后环境、目标或运行授权已变化，请重新预检")


def execution_environment_stamp(environment: Environment) -> str:
    # 只保存在隔离进程间的临时交接中，不写到报告。
    entries = tuple(sorted((key, value) for key, value in environment.environ.items() if not key.upper().startswith("PYTEST_")))
    return hashlib.sha256(repr((environment.name, environment.fingerprint, entries)).encode("utf-8", "surrogatepass")).hexdigest()


def confirm_execution(
    environment: Environment, *, scope: str, operations: Sequence[Operation], count: int,
    data_actions: Sequence[str] = (),
) -> None:
    expected = _CONFIRMATION.get(environment.name)
    if expected is None:
        return
    try:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise _error("当前环境执行需要用户在交互终端手动确认", ExitCode.UNAUTHORIZED)
        print(f"执行环境 {environment.name}，范围 {scope}，数量 {count}", file=sys.stderr)
        for service, target in sorted(environment.targets.items()):
            # 终端展示主机和端口，不回显地址中可能携带的业务路径。
            print(f"目标 {service} / {urlsplit(target.base_url).netloc}", file=sys.stderr)
        for item in sorted(set(operations), key=lambda op: (op.service, op.method, op.path, op.write)):
            print(f"{'写入' if item.write else '只读'} {item.service} {item.method} {item.path}", file=sys.stderr)
        for action in sorted(set(data_actions)):
            print(f"数据操作 {action}", file=sys.stderr)
        print(f"请手动输入「{expected}」继续，其他输入取消本次运行", file=sys.stderr, flush=True)
        answer = sys.stdin.readline(len(expected) + 2)
    except (OSError, UnicodeError, EOFError, KeyboardInterrupt, AttributeError, ValueError):
        raise _error("用户取消环境执行确认", ExitCode.UNAUTHORIZED) from None
    if answer != expected + "\n":
        raise _error("环境确认文本不匹配，已取消执行", ExitCode.UNAUTHORIZED)


def _check_signing(signing: Any) -> None:
    key = signing.get("key") if isinstance(signing, Mapping) else None
    if not isinstance(key, str) or not _VARIABLE.fullmatch(key):
        raise _error("签名密钥必须使用运行环境变量引用", ExitCode.CREDENTIAL)
    if signing.get("algorithm") != "hmac-sha256" or not isinstance(signing.get("header"), str):
        raise _error("缺少受支持的签名协议和签名头")
    fields = signing.get("fields")
    if not isinstance(fields, list) or not fields or any(
        not isinstance(item, str) or item not in {"method", "path", "query", "body"} for item in fields
    ) or not isinstance(signing.get("separator", "\n"), str):
        raise _error("签名字段或分隔符无效")
    try:
        merge_headers({}, {signing["header"]: "signature"})
    except ValueError:
        raise _error("签名头格式无效") from None


@dataclass(frozen=True)
class Operation:
    service: str
    method: str
    path: str
    write: bool
    reviewed_effect: str | None = None

    def matches(self, service: str, method: str, path: str) -> bool:
        parts = re.split(r"(\{[^{}\/]+\})", self.path)
        pattern = "".join(r"[^/]+" if index % 2 else re.escape(part) for index, part in enumerate(parts))
        return self.service == service and self.method == method and re.fullmatch(pattern, path) is not None


@dataclass(repr=False)
class Invocation:
    root: Path
    environment: Environment
    operations: tuple[Operation, ...]
    steps: dict[str, tuple[str, Operation]] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)
    requests: list[dict[str, Any]] = field(default_factory=list)
    assertions: list[dict[str, Any]] = field(default_factory=list)
    step_results: list[dict[str, str]] = field(default_factory=list)
    responses: list[tuple[Response, int]] = field(default_factory=list)
    active_step: str | None = None
    recovery: dict[str, str] = field(default_factory=dict)
    assertion_specs: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    checkpoint: Callable[[], Any] = lambda: None
    case_id: str | None = None
    mock_operation: tuple[Operation, str] | None = None
    mock_markers: dict[str, str] = field(default_factory=dict)
    requires_mock: bool = False
    script_operations: tuple[dict[str, Any], ...] = ()
    component_operations: tuple[dict[str, Any], ...] = ()
    component_session: Any = None
    component_events: list[dict[str, Any]] = field(default_factory=list)
    component_handles: dict[str, dict[str, Any]] = field(default_factory=dict)
    component_cursor: int = 0


_CURRENT: ContextVar[Invocation | None] = ContextVar("python_api_invocation", default=None)


def _current() -> Invocation:
    state = _CURRENT.get()
    if state is None:
        raise _error("公共运行时只允许由受控 pytest 或已登记任务调用", ExitCode.UNAUTHORIZED)
    return state


@contextmanager
def invocation(state: Invocation) -> Iterator[None]:
    token = _CURRENT.set(state)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def case_data(case_id: str | None = None) -> dict[str, Any]:
    """返回当前 API 用例同包 data.json 的独立副本，按步骤 ID 组织。"""
    state = _current()
    if state.case_id is None or case_id is not None and case_id != state.case_id:
        raise _error("业务数据未绑定当前接口用例")
    if not isinstance(state.data, dict) or not state.data:
        raise _error("当前接口用例缺少已登记的同包业务入参")
    return copy.deepcopy(state.data)


def scenario_environment() -> str:
    state = _current()
    if not state.steps:
        raise _error("当前运行没有选定场景")
    return state.environment.name


def scenario_data() -> dict[str, Any]:
    scenario_environment()
    return copy.deepcopy(_current().data)


@contextmanager
def scenario_step(step_id: str) -> Iterator[None]:
    state = _current()
    if step_id not in state.steps or state.active_step is not None:
        raise _error("场景步骤未注册或发生嵌套")
    phase, _ = state.steps[step_id]
    done = [item["id"] for item in state.step_results]
    pending = [key for key in state.steps if key not in done]
    failed = any(item["status"] == "failed" for item in state.step_results)
    if phase in {"cleanup", "verify"}:
        eligible = set(done)
        if state.script_operations:
            eligible &= {event["step_id"] for event in state.requests if event["outcome"] != "blocked"}
            eligible |= {event.get("step_id") for event in state.component_events if event.get("status") == "passed"}
            failed = failed or sys.exc_info()[0] is not None
        pending = [key for key in pending if key not in state.recovery or state.recovery[key] in eligible]
        if failed:
            pending = [key for key in pending if state.steps[key][0] in {"cleanup", "verify"}]
    if not pending or pending[0] != step_id or failed and phase not in {"cleanup", "verify"}:
        raise _error("场景步骤顺序与契约不一致")
    state.active_step = step_id
    if state.component_session is not None:
        state.component_session.note_step(step_id, phase)
    before = len(state.assertions)
    before_components = len(state.component_events)
    result = {"id": step_id, "phase": phase, "status": "failed"}
    try:
        yield
        observed = state.assertions[before:]
        step_operation = state.steps[step_id][1]
        if step_operation.service.startswith("component:"):
            events = state.component_events[before_components:]
            terminal = [item for item in events if item.get("status") != "started"]
            if not terminal or not all(item.get("status") in {"passed", "not_applicable"} for item in terminal):
                raise AssertionError("场景步骤缺少通过的组件操作回执")
        elif not observed or not all(item["passed"] for item in observed):
            raise AssertionError("场景步骤缺少通过的响应断言")
        if state.script_operations:
            from .business_run import operation_evidence

            ordinal = next((number for number, row in enumerate(state.script_operations, 1)
                            if row.get("kind") != "component" and row.get("step_id") == step_id), None)
            if not step_operation.service.startswith("component:") and (ordinal is None or not operation_evidence(state, ordinal)):
                raise AssertionError("步骤缺少已审核请求或业务断言的回执")
        result["status"] = "passed"
    finally:
        state.step_results.append(result)
        state.active_step = None
        state.checkpoint()


@contextmanager
def _mock_step(step_id: str, operation: tuple[Operation, str] | None = None) -> Iterator[None]:
    state = _current()
    if state.steps or state.active_step is not None:
        raise _error("Mock 步骤不能嵌套或与场景步骤混用")
    state.active_step, state.mock_operation = step_id, operation
    try:
        yield
    finally:
        state.active_step, state.mock_operation = None, None


def request(
    service: str, method: str, path: str, *, params: Any = None, headers: Any = None,
    omit_headers: Any = None, json: Any = JSON_UNSET, data: Any = None,
    files: Any = None, signing: Any = None,
) -> Response:
    """按当前测试绑定的接口契约发请求并记录安全摘要。"""
    state = _current()
    operation = None
    started = time.monotonic()
    event: dict[str, Any] = {"id": len(state.requests) + 1, "step_id": state.active_step, "outcome": "blocked"}
    state.requests.append(event)
    try:
        if not isinstance(method, str) or method.upper() not in METHODS:
            raise _error("不受支持的 HTTP 方法")
        method = method.upper()
        checked_path(path)
        if state.steps:
            if state.active_step is None:
                raise _error("场景业务请求必须绑定当前步骤")
            phase, expected = state.steps[state.active_step]
            if phase == "smoke" and (expected.write or method not in READ_METHODS and expected.reviewed_effect != "read"):
                raise _error("冒烟阶段仅允许只读请求")
            allowed = (expected,)
        elif state.mock_operation is not None:
            expected, bound_path = state.mock_operation
            allowed = (expected,) if path == bound_path else ()
        elif state.requires_mock:
            executed = any(previous["step_id"] == MOCK_BUSINESS_STEP for previous in state.requests[:-1])
            allowed = state.operations if state.active_step == MOCK_BUSINESS_STEP and not executed else ()
        else:
            allowed = state.operations
        if state.script_operations:
            from .business_run import check_arguments, check_path_binding, operation_evidence

            if state.steps:
                ordinal = next((number for number, row in enumerate(state.script_operations, 1)
                                if row.get("kind") != "component" and row.get("step_id") == state.active_step), None)
                if ordinal is None:
                    raise _error("业务请求未绑定已审核脚本操作")
                repeated = any(previous.get("operation_index") == ordinal for previous in state.requests[:-1])
                if repeated and (expected.write or not state.script_operations[ordinal - 1].get("poll")):
                    raise _error("当前步骤没有获准重复请求")
            else:
                ordinal = len(state.requests)
                if ordinal > len(allowed) or (ordinal > 1 and not operation_evidence(state, ordinal - 1)):
                    raise _error("请求顺序或此前的业务验证与已审核脚本不一致")
                allowed = (allowed[ordinal - 1],)
            if not check_path_binding(state, ordinal, path):
                raise _error("请求路径或同批关联值与已审核脚本不一致")
            if not check_arguments(state, ordinal, {"params": params, "headers": headers, "omit_headers": omit_headers,
                                                    "json": json, "data": data, "files": files, "signing": signing}):
                raise _error("请求参数或同批关联值与已审核脚本不一致")
            event["operation_index"] = ordinal
        bound_operation = next((item for item in allowed if item.matches(service, method, path)), None)
        if bound_operation is None:
            raise _error("请求未绑定到当前用例的服务、方法和协议路径", ExitCode.UNAUTHORIZED)
        if (state.component_session is not None and state.active_step is not None
                and state.steps and state.steps[state.active_step][0] == "business"):
            state.component_session.note_request(state.active_step)
        if bound_operation.reviewed_effect == "unknown":
            raise _error("实际操作影响未知，禁止发送请求", ExitCode.UNAUTHORIZED)
        if bound_operation.reviewed_effect is not None:
            from .business_run import check_reviewed_path

            if not state.script_operations:
                raise _error("复核操作缺少已审核业务脚本绑定", ExitCode.UNAUTHORIZED)
            row = state.script_operations[ordinal - 1]
            if row.get("reviewed_effect") != bound_operation.reviewed_effect:
                raise _error("实际操作影响与已审核业务脚本不一致", ExitCode.UNAUTHORIZED)
            check_reviewed_path(row, path)
            event["side_effect"] = bound_operation.reviewed_effect
        operation = bound_operation
        event.update(service=service, method=method, protocol_path=operation.path)
        target = state.environment.targets[service]
        request_headers = headers if headers is not None else {}
        if not isinstance(request_headers, Mapping):
            raise _error("headers 必须是映射")
        _check_credential_fields(request_headers, negative=True)
        environment = state.environment.environ
        variables = state.environment.variables
        if signing is not None:
            _check_signing(signing)
        outgoing = merge_headers(target.headers, _resolve(request_headers, environment), omit_headers or ())
        event["outcome"] = "started"
        if operation.write:
            state.checkpoint()
        response = send(
            state.root, target.base_url, method, path, timeout=target.timeout,
            params=_resolve(params, variables), headers=outgoing, json_value=_resolve(json, variables),
            data=_resolve(data, variables), files=_resolve(files, variables),
            signing=_resolve(signing, environment) if signing is not None else target.signing,
        )
    except Exception as exc:
        event["error_type"] = type(exc).__name__
        if operation is not None:
            event["outcome"] = "failed"
        raise RuntimeError("请求失败，详情见脱敏运行回执") from None
    finally:
        event["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
    event.update(outcome="completed", http_status=response.status_code, response_bytes=len(response.content))
    state.responses.append((response, event["id"]))
    return response


_MISSING = object()
_PATH_TOKEN = re.compile(r"\.([^\.\[\]]+)|\[(\d+)\]")
_TYPES = {
    "object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
    "number": (int, float), "boolean": (bool,), "null": (type(None),),
}


def _lookup(body: Any, path: str) -> Any:
    if not isinstance(path, str) or not path.startswith("$"):
        raise ValueError("JSON 断言必须使用 $ 开头的路径")
    cursor = 1
    for match in _PATH_TOKEN.finditer(path, 1):
        if match.start() != cursor:
            raise ValueError("不受支持的 JSON 路径")
        cursor = match.end()
        key, index = match.groups()
        if index is None:
            body = body.get(key, _MISSING) if isinstance(body, dict) else _MISSING
        else:
            position = int(index)
            body = body[position] if isinstance(body, list) and position < len(body) else _MISSING
    if cursor != len(path):
        raise ValueError("不受支持的 JSON 路径")
    return body


def _same(actual: Any, expected: Any) -> bool:
    if type(actual) is not type(expected):
        return False
    if isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(_same(value, expected[key]) for key, value in actual.items())
    if isinstance(actual, list):
        return len(actual) == len(expected) and all(_same(a, b) for a, b in zip(actual, expected))
    return actual == expected


def _is_type(value: Any, name: str) -> bool:
    if name not in _TYPES:
        raise ValueError("不受支持的 JSON 断言类型")
    return type(value) in _TYPES[name]


def _assertion_results(actual: Any, checks: Mapping[str, Any]) -> Iterator[tuple[str, bool]]:
    for check, expected in checks.items():
        if check in {"equals", "eq"}:
            passed = _same(actual, expected)
        elif check == "exists" and isinstance(expected, bool):
            passed = (actual is not _MISSING) is expected
        elif check == "is_null" and isinstance(expected, bool):
            passed = actual is not _MISSING and (actual is None) is expected
        elif check == "nullable" and isinstance(expected, bool):
            passed = actual is not _MISSING and (expected or actual is not None)
        elif check == "type":
            passed = _is_type(actual, expected) or checks.get("nullable") is True and actual is None
        elif check in {"items", "item_type"}:
            item_checks = {"type": expected} if isinstance(expected, str) else expected
            if not isinstance(item_checks, dict) or not item_checks:
                raise ValueError("数组项断言必须是类型或受支持的断言映射")
            list(_assertion_results(_MISSING, item_checks))
            passed = isinstance(actual, list) and all(all(result for _, result in _assertion_results(item, item_checks)) for item in actual)
        else:
            raise ValueError("不受支持的响应断言")
        yield check, passed


def _resolve_assertion(raw: Mapping[str, Any], variables: Mapping[str, str], markers: dict[str, str]) -> dict[str, Any]:
    def bind(value, path):
        if isinstance(value, dict):
            return {key: bind(item, f"{path}.{key}") for key, item in value.items()}
        if isinstance(value, list):
            return [bind(item, f"{path}[{index}]") for index, item in enumerate(value)]
        if value == "${DEVFLOW_MOCK_ID}":
            if path not in markers:
                raise _error("Mock 标记必须绑定本用例已声明的业务观测字段")
            return markers[path]
        return value

    spec = dict(raw)
    if markers:
        for operator in ("equals", "eq"):
            if operator in spec:
                spec[operator] = bind(spec[operator], spec.get("path", "$"))
    return _resolve(spec, variables)


def assert_case(
    response: Response, assertions: Sequence[Mapping[str, Any]] = (), *,
    status: int | None = None, json_equals: Mapping[str, Any] | None = None,
) -> None:
    """逐项核对真实响应，记录检查结果但不保存响应值或业务数据。"""
    state = _current()
    request_id = next((key for observed, key in state.responses if observed is response), None)
    if request_id is None or state.requests[request_id - 1]["step_id"] != state.active_step:
        raise _error("断言未绑定本测试步骤真实请求的响应")
    evidence: list[dict[str, Any]] = []
    body: Any = _MISSING
    specs = [*assertions]
    if status is not None:
        specs.insert(0, {"status": status})
    specs.extend({"path": path, "equals": value} for path, value in (json_equals or {}).items())
    if not specs:
        raise ValueError("必须声明至少一条响应断言")
    for raw in specs:
        if not isinstance(raw, Mapping) or not raw:
            raise ValueError("响应断言必须是映射")
        spec = _resolve_assertion(raw, state.environment.variables, state.mock_markers)
        if state.script_operations and any(isinstance(value, dict) and set(value) == {"$data"}
                                            for value in _assertion_values(spec)):
            from .business_run import _resolved_spec

            ordinal = state.requests[request_id - 1].get("operation_index")
            if ordinal is None:
                raise _error("业务断言未绑定已审核脚本操作")
            spec = _resolved_spec(state, ordinal, raw, state.environment.variables, state.mock_markers)
        state.assertion_specs.append((request_id, dict(spec)))
        event = {"request_id": request_id, "step_id": state.active_step}
        if "status" in spec and "path" not in spec:
            expected = spec.pop("status")
            if type(expected) is not int or not 100 <= expected <= 599 or spec:
                raise ValueError("HTTP 状态断言格式无效")
            evidence.append(dict(event, check="status", expected_status=expected, actual_status=response.status_code,
                                 passed=response.status_code == expected))
            continue
        target = spec.pop("target", spec.pop("kind", "json"))
        if target in {"header", "headers", "response.header", "response.headers"}:
            spec["header"] = str(spec.pop("path", "")).removeprefix("$.")
        elif target in {"text", "body_text", "raw", "xml", "response.body"}:
            spec.pop("path", None)
        elif target != "json":
            raise ValueError("不受支持的响应来源")
        if "header" in spec:
            header = spec.pop("header")
            if not isinstance(header, str):
                raise ValueError("Header 断言需指定头名")
            value = next((val for name, val in response.headers.items() if name.casefold() == header.casefold()), _MISSING)
            location = "header"
        elif "text" in spec or target in {"text", "body_text", "raw", "xml", "response.body"}:
            value = response.text
            spec = {"equals": spec["text"]} if set(spec) == {"text"} else spec
            location = "text"
        else:
            path = spec.pop("path", "$")
            if body is _MISSING:
                try:
                    body = response.json()
                except (ValueError, UnicodeError):
                    body = _MISSING
            value, location = _lookup(body, path), "json"
        if not spec:
            raise ValueError("响应断言缺少检查条件")
        evidence.extend(dict(event, check=check, location=location, field_index=len(evidence) + 1,
                             passed=passed, observed=type(value).__name__ if value is not _MISSING else "missing")
                        for check, passed in _assertion_results(value, spec))
    state.assertions.extend(evidence)
    if any(not event["passed"] for event in evidence):
        raise AssertionError("响应断言不符，详情见脱敏运行回执")


def _assertion_values(value: Any):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _assertion_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _assertion_values(item)


def poll_until(
    observe: Callable[[], T], accept: Callable[[T], bool], *, timeout_seconds: float, interval_seconds: float,
) -> T:
    """按单调时钟限制轮询，报告超时但不输出观察原值。"""
    if not all(type(value) in {int, float} and math.isfinite(value) and value > 0 for value in (timeout_seconds, interval_seconds)):
        raise ValueError("轮询超时和间隔必须为有限正数")
    deadline = time.monotonic() + timeout_seconds
    while True:
        result = observe()
        remaining = deadline - time.monotonic()
        if remaining >= 0 and accept(result) is True:
            return result
        if remaining <= 0:
            raise AssertionError("场景轮询超时")
        time.sleep(min(remaining, interval_seconds))
        if time.monotonic() >= deadline:
            raise AssertionError("场景轮询超时")


def _component_declaration(state: Invocation, action: str, source: str, resource: str) -> tuple[dict[str, Any], int]:
    if state.component_session is None:
        raise _error("组件操作只允许由受控 pytest 组件会话调用", ExitCode.UNAUTHORIZED)
    if state.active_step is None:
        raise _error("组件操作必须在 scenario_step 中声明稳定步骤")
    if state.component_cursor >= len(state.component_operations):
        raise _error("组件操作超出已审核脚本声明")
    declaration = state.component_operations[state.component_cursor]
    if (declaration.get("action") != action or declaration.get("source") != source
            or declaration.get("resource") != resource or declaration.get("step_id") != state.active_step):
        raise _error("组件操作与已审核脚本声明不一致", ExitCode.UNAUTHORIZED)
    ordinal = next((number for number, row in enumerate(state.script_operations, 1) if row is declaration), None)
    if ordinal is None:
        ordinal = next((number for number, row in enumerate(state.script_operations, 1)
                        if row.get("kind") == "component" and all(
                            row.get(key) == declaration.get(key)
                            for key in ("action", "source", "resource", "step_id", "line", "file"))), None)
    if ordinal is None:
        raise _error("组件操作未绑定已审核脚本", ExitCode.UNAUTHORIZED)
    state.component_cursor += 1
    return declaration, ordinal


def _component_bound(state: Invocation, ordinal: int, arguments: dict[str, Any]) -> dict[str, Any]:
    """核验实际组件入参与已审核参数逐项一致；动态项由当前数据、响应和句柄绑定。"""
    from .business_run import _bound

    row = state.script_operations[ordinal - 1]
    if row.get("kind") != "component" or not isinstance(row.get("request"), dict):
        raise _error("组件操作未绑定已审核脚本", ExitCode.UNAUTHORIZED)
    expected = row["request"]
    if not set(expected) <= set(arguments):
        raise _error("组件入参缺少已审核的字段", ExitCode.UNAUTHORIZED)
    try:
        for key, actual in arguments.items():
            # selector 是可选命名参数；未声明时实际只能为 None。
            declared = expected[key] if key in expected else None
            if not _same(_bound(state, ordinal, declared), actual):
                raise _error("组件入参与已审核脚本不一致", ExitCode.UNAUTHORIZED)
    except (ValueError, KeyError, TypeError, IndexError):
        raise _error("组件动态入参缺少已验证来源", ExitCode.UNAUTHORIZED) from None
    return _resolve(arguments, state.environment.variables)


def component_observe(source: str, resource: str, *, selector: Any, expect: Any) -> None:
    """只读观察组件资源并按已声明的预期断言。"""
    state = _current()
    declaration, ordinal = _component_declaration(state, "observe", source, resource)
    request = {"selector": selector, "expect": expect}
    request = _component_bound(state, ordinal, request)
    state.component_session.observe(declaration, request)


def component_prepare(source: str, resource: str, *, operation: str, values: Any, selector: Any = None) -> dict[str, Any]:
    """在本次运行专属范围内准备组件数据，返回受控资源句柄。"""
    state = _current()
    declaration, ordinal = _component_declaration(state, "prepare", source, resource)
    request = {"operation": operation, "values": values, "selector": selector}
    request = _component_bound(state, ordinal, request)
    result = state.component_session.prepare(declaration, request)
    state.component_handles[state.active_step] = result
    return _ComponentHandle(result)


def component_cleanup(source: str, resource: str, *, selector: Any = None) -> None:
    """清理本次测试产生的组件数据，必须位于 finally 的 cleanup 步骤。"""
    state = _current()
    declaration, ordinal = _component_declaration(state, "cleanup", source, resource)
    request = {"selector": selector}
    request = _component_bound(state, ordinal, request)
    state.component_session.cleanup(declaration, request)


class _ComponentHandle(dict):
    """组件准备结果的受控句柄；静态分析与运行时均只暴露 key。"""
