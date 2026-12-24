"""按用例注入、确认和恢复同一服务上的 Mock 资源。"""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import ExitStack, contextmanager
from urllib.parse import quote, unquote, urlencode, urlsplit
from uuid import uuid4

from ..core.artifacts import ProjectDomainLock, state_root, write_json
from ..core.errors import ExitCode
from . import runtime
from .transport import READ_METHODS, _pairs, checked_path


PHASES = ("inspect", "inject", "cleanup", "verify")


def operations(service, controls):
    # 同一路径需分别预检注入前空状态、恢复前归属和恢复后空状态。
    return tuple(
        runtime.Operation(service, control[phase]["method"], control[phase]["path"], control[phase]["method"] not in READ_METHODS)
        for control in controls for phase in ("inspect", "inject", "inspect", "cleanup", "verify")
    )


def _path(step, variables):
    parameters = runtime._resolve(step["request"].get("path_params", {}), variables)
    bound = re.sub(r"\{([^{}\/]+)\}", lambda match: quote(str(parameters[match[1]]), safe=""), step["path"])
    try:
        return checked_path(bound)
    except ValueError:
        raise runtime._error("Mock 资源的解析路径无效") from None


def _resource_ref(target, step, variables):
    url = urlsplit(target.base_url)
    default_port = 443 if url.scheme == "https" else 80
    params = runtime._resolve(step["request"].get("params", {}), variables)
    query = urlencode(sorted(_pairs(params)), doseq=True)
    resource = (url.scheme, url.hostname, url.port or default_port, unquote(url.path + _path(step, variables)), query)
    return hashlib.sha256(repr(resource).encode()).hexdigest()


def _journal(ref):
    return state_root() / "mock-recovery" / f"{ref}.json"


def _resources(controls, target, variables):
    refs = [_resource_ref(target, control["inspect"], variables) for control in controls]
    if len(refs) != len(set(refs)):
        raise runtime._error("同一 API 用例不能重复注入同一 Mock 资源")
    return refs


def _check_journal(ref):
    if _journal(ref).exists():
        raise runtime._error(f"Mock 资源存在未验证的恢复记录 {ref}，请核对记录和服务端状态")


def preflight(controls, environment, service, variables):
    if environment.config.get("safety", {}).get("exclusive_mock_target") is not True:
        raise runtime._error("Mock 生命周期只允许显式登记的独占测试实例", ExitCode.UNAUTHORIZED)
    target = environment.targets[service]
    for control in controls:
        keys = set()
        for phase in PHASES:
            step = control[phase]
            runtime._resolve(step, variables)
            keys.add(_resource_ref(target, step, variables))
        if len(keys) != 1:
            raise runtime._error("Mock 步骤未绑定解析后的同一资源")
    for ref in _resources(controls, target, variables):
        _check_journal(ref)


def _contains_marker(value, marker):
    if isinstance(value, str):
        if value == marker:
            return True
        if value.lstrip().startswith(("{", "[")):
            try:
                decoded = json.loads(value)
            except (ValueError, RecursionError):
                return False
            return _contains_marker(decoded, marker)
    if isinstance(value, dict):
        return any(_contains_marker(item, marker) for item in value.values())
    if isinstance(value, list):
        return any(_contains_marker(item, marker) for item in value)
    return False


class MockControls:
    def __init__(self, state, controls, service, run_id, receipt):
        self.state, self.controls, self.service = state, controls, service
        self.run_id, self.receipt = run_id, receipt
        self.markers = {control["id"]: uuid4().hex for control in controls}
        state.mock_markers = {control["observe"]["path"]: self.markers[control["id"]] for control in controls}
        self.events = receipt.setdefault("mock_controls", [])
        self.receipt["restoration"] = "not_needed"

    def _event(self, control, phase, status, **evidence):
        self.events.append({"id": control["id"], "phase": phase, "status": status, **evidence})
        self.state.checkpoint()

    def _step(self, control, phase, *, ref=None):
        step = control["inspect" if phase == "ownership" else phase]
        marker = self.markers[control["id"]]
        variables = self.state.environment.variables
        path = _path(step, variables)
        inputs = {key: value for key, value in step["request"].items() if key != "path_params"}
        expected = step["expect"]
        if phase == "inject":
            variables["DEVFLOW_MOCK_ID"] = marker
            inputs = runtime._resolve(inputs, variables)
            expected = runtime._resolve(expected, variables)
        operation = runtime.Operation(self.service, step["method"], step["path"], step["method"] not in READ_METHODS)
        step_id = f"mock.{control['id']}.{phase}"
        first = len(self.state.requests)
        result = "failed"
        try:
            with runtime._mock_step(step_id, (operation, path)):
                response = runtime.request(self.service, operation.method, path, **inputs)
                match = expected["json_equals"]
                if phase == "ownership":
                    empty_path = next(path for path, value in match.items() if value in ([], {}, None))
                    runtime.assert_case(response, status=expected["status"],
                                        json_equals={path: value for path, value in match.items() if path != empty_path})
                    actual = runtime._lookup(response.json(), empty_path)
                    empty = match[empty_path]
                    if runtime._same(actual, empty):
                        result = "empty"
                    elif ((empty is None or type(actual) is type(empty))
                          and (not isinstance(actual, list) or len(actual) == 1)
                          and _contains_marker(actual, marker)):
                        result = "owned"
                    else:
                        raise runtime._error("Mock 精确查询无法证明本次写入的归属，保留现场")
                else:
                    runtime.assert_case(response, status=expected["status"], json_equals=match)
                    result = "passed"
        finally:
            sent = self.state.requests[first:]
            evidence = {"step_id": step_id}
            if sent:
                evidence.update(request_id=sent[0]["id"], outcome=sent[0]["outcome"])
            if ref:
                evidence["recovery_ref"] = ref
            self._event(control, phase, result, **evidence)
        return result

    def _uncertain(self, step_id):
        return any(event["step_id"] == step_id and event["outcome"] in {"started", "failed"}
                   for event in self.state.requests)

    def _restore(self, control, ref):
        status = self._step(control, "ownership", ref=ref)
        if status == "empty" and self._uncertain(f"mock.{control['id']}.inject"):
            raise runtime._error("Mock 注入结果未知，空查询不足以排除延迟写入")
        try:
            if status == "owned":
                self._step(control, "cleanup", ref=ref)
        finally:
            self._step(control, "verify", ref=ref)
        _journal(ref).unlink()

    @contextmanager
    def case(self):
        target = self.state.environment.targets[self.service]
        refs = _resources(self.controls, target, self.state.environment.variables)
        attempted = []
        with ExitStack() as locks:
            for ref in sorted(refs):
                locks.enter_context(ProjectDomainLock(state_root(), f"python-api/mock/{ref}"))
                _check_journal(ref)
            original_error = None
            try:
                for control, ref in zip(self.controls, refs, strict=True):
                    self._step(control, "inspect")
                    # 先写持久恢复记录，子进程被终止后同一资源仍会被拦截。
                    write_json(_journal(ref), {"run_id": self.run_id, "case_id": self.state.case_id, "service": self.service,
                                               "id": control["id"], "resource_ref": ref,
                                               "marker_sha256": hashlib.sha256(self.markers[control['id']].encode()).hexdigest(),
                                               "protocol_path": control["inspect"]["path"]})
                    attempted.append((control, ref))
                    self.receipt["restoration"] = "unknown"
                    self._event(control, "intent", "started", recovery_ref=ref)
                    self._step(control, "inject")
                yield
            except BaseException as exc:
                original_error = exc
                raise
            finally:
                failures = []
                for control, ref in reversed(attempted):
                    try:
                        self._restore(control, ref)
                    except Exception as exc:
                        failures.append(ref)
                        self.events.append({"id": control["id"], "phase": "restore", "status": "failed",
                                            "recovery_ref": ref, "error_type": type(exc).__name__})
                if attempted:
                    self.receipt["restoration"] = "failed" if failures else "passed"
                self.state.checkpoint()
                if failures:
                    error = "Mock 恢复未通过，需核对恢复记录 " + "、".join(failures)
                    if original_error is None:
                        raise runtime._error(error, ExitCode.TEST_FAILED)
                    original_error.add_note(error)

    @contextmanager
    def business(self):
        first = len(self.state.requests)
        result = "failed"
        try:
            with runtime._mock_step(runtime.MOCK_BUSINESS_STEP):
                yield
                result = "passed"
        finally:
            sent = self.state.requests[first:]
            evidence = {"request_id": sent[0]["id"], "outcome": sent[0]["outcome"]} if len(sent) == 1 else {}
            self.events.append({"id": self.state.case_id, "phase": "execute", "step_id": runtime.MOCK_BUSINESS_STEP,
                                "status": result, **evidence})
            self.state.checkpoint()

    def assert_business_response(self):
        sent = [event for event in self.state.requests if event["step_id"] == runtime.MOCK_BUSINESS_STEP]
        if len(sent) != 1 or sent[0]["outcome"] != "completed":
            raise runtime._error("Mock 用例必须产生唯一的业务响应", ExitCode.TEST_FAILED)
        request_id = sent[0]["id"]
        business_assertions = [event for event in self.state.assertions if event["request_id"] == request_id]
        if not business_assertions or not all(event["passed"] for event in business_assertions):
            raise runtime._error("Mock 用例缺少通过的业务响应断言", ExitCode.TEST_FAILED)
        response = next(response for response, identifier in self.state.responses if identifier == request_id)
        for control in self.controls:
            runtime.assert_case(response, json_equals={control["observe"]["path"]: self.markers[control["id"]]})
