"""独立 E2E 的受控组件原语：复用统一驱动、会话、授权和恢复内核。"""

from __future__ import annotations

import copy
import os
import re
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .runtime import PreflightError, _emit_event, _redact


_ACTIONS = {"observe", "prepare", "cleanup"}
_FIELDS = {"id", "action", "source", "resource", "step_id", "side_effect", "data_ref"}
_REQUESTS = {
    "observe": ({"selector", "expect"}, {"selector", "expect"}),
    "prepare": ({"operation", "values"}, {"selector"}),
    "cleanup": (set(), {"selector"}),
}
_DETAIL_KEYS = (
    "resource_ref", "elapsed_ms", "attempts", "timeout_seconds", "interval_seconds",
    "error_type", "restoration", "observed_range", "retention",
)
_E2E_KEYS = ("source", "resource", "driver", "resource_ref", "elapsed_ms", "attempts",
             "timeout_seconds", "interval_seconds", "error_type", "restoration",
             "observed_range", "retention")
_DRIVERS = {"mysql", "redis", "elasticsearch", "kafka", "sqlite"}
# 预检返回的仅为一次性会话引用；原始连接配置和环境只在同进程私有存储中。
# 仅占用短生命周期，限制未消费引用的数量，不持久化到磁盘或证据。
_SESSION_STATES: dict[str, dict[str, Any]] = {}
_SESSION_STATE_LIMIT = 64


def _component_environ(environment: Mapping[str, str], active: str) -> dict[str, str]:
    """只为本次内核校验映射授权，不修改环境、配置或证据。"""
    enabled = str(environment.get("PYTHON_API_E2E_ENABLE_COMPONENT_CONTROLS", "")).lower() == "true"
    reference = str(environment.get("PYTHON_API_E2E_COMPONENT_CONTROL_AUTHORIZATION_REF", "")).strip()
    target = str(environment.get("PYTHON_API_E2E_CONTROL_ENVIRONMENT", "")).strip()
    if not enabled or not reference or target != active:
        raise PreflightError("组件控制缺少当前测试环境的本次运行授权")
    result = dict(environment)
    result["PYTHON_API_AUTHORIZED_ENVIRONMENT"] = active
    result["PYTHON_API_AUTHORIZATION_REF"] = reference
    return result


def _component_config(config: Mapping[str, Any], safety: Mapping[str, Any]) -> dict[str, Any]:
    """只交给内核配置和 safety 投影；保留原始占位符供 TLS 检查。"""
    return {"safety": dict(safety), "data_sources": config.get("data_sources", {})}


def _structural_errors(merged: Mapping[str, Any], active: str, safety: Mapping[str, Any],
                       environment: Mapping[str, str], definition: Mapping[str, Any], partial: bool) -> None:
    """在解析任何凭据前检查声明、授权和资源引用。"""
    if safety.get("component_controls_allowed") is not True:
        raise PreflightError("环境未启用组件数据控制")
    if safety.get("test_environment") is not True or safety.get("protected") is not False:
        raise PreflightError("组件控制只允许非受保护测试环境")
    _component_environ(environment, active)
    sources = merged.get("data_sources")
    if not isinstance(sources, Mapping):
        raise PreflightError("环境缺少组件数据源配置")
    operations = definition.get("controls", {}).get("component_controls", {}).get("operations", [])
    if not isinstance(operations, list) or not operations:
        raise PreflightError("组件控制必须声明操作")
    executable = {str(row.get("id")) for row in definition.get("steps", []) if isinstance(row, Mapping) and row.get("status") == "executable"}
    for row in operations:
        if not isinstance(row, Mapping) or set(row) != _FIELDS or not all(
            isinstance(row.get(key), str) and row[key].strip() for key in _FIELDS
        ):
            raise PreflightError("组件控制操作字段无效")
        if row["action"] not in _ACTIONS or row["side_effect"] != ("read" if row["action"] == "observe" else "write"):
            raise PreflightError("组件动作与副作用无效")
        if partial and row["step_id"] not in executable:
            raise PreflightError("非可执行步骤不得提前声明组件操作")
        declared_source = sources.get(row["source"])
        if not isinstance(declared_source, Mapping) or not isinstance(declared_source.get("resources"), Mapping):
            raise PreflightError("组件操作引用了未登记的数据源")
        if row["resource"] not in declared_source["resources"]:
            raise PreflightError("组件操作引用了未登记的资源")
        if (row["action"] != "observe" and (not partial or row["step_id"] in executable)
                and (safety.get("side_effects_allowed") is not True or safety.get("protected") is True)):
            raise PreflightError("组件写入缺少当前环境的副作用许可")
        if row["action"] == "cleanup" and isinstance(declared_source, Mapping) and declared_source.get("driver") == "kafka":
            raise PreflightError("Kafka 消息不可撤销，不能声明 cleanup 操作")
    if any(row["action"] != "observe" for row in operations):
        isolation = definition.get("isolation", {})
        namespace = isolation.get("namespace") if isinstance(isolation, Mapping) else None
        if not isinstance(namespace, str) or not namespace.strip():
            raise PreflightError("组件写场景缺少隔离命名空间")
    # 写操作进入 owned_resources 与顶层 cleanup 合同；恢复回执逐项按操作身份核对。
    owned = definition.get("isolation", {}).get("owned_resources", []) if isinstance(definition.get("isolation", {}), Mapping) else []
    if not isinstance(owned, list) or any(not isinstance(item, Mapping) for item in owned):
        raise PreflightError("组件写资源的拥有声明无效")
    owned_component = {item.get("identity") for item in owned if item.get("kind") == "component-control"}
    retained_component = {item.get("identity") for item in owned if item.get("kind") == "component-retained"}
    prepared = [row for row in operations if row.get("action") == "prepare"]
    cleanup_ids = {row["id"] for row in operations if row.get("action") == "cleanup"}
    retained_prepares = {row["id"] for row in prepared if sources[row["source"]].get("driver") == "kafka"}
    if retained_component != retained_prepares:
        raise PreflightError("Kafka 留存准备必须逐一以 component-retained 拥有")
    # 可恢复准备按声明顺序绑定随后同源、同资源的 cleanup；同一 cleanup
    # 可以恢复该资源多个准备，纯 cleanup 也可清理业务接口自身产生的数据。
    paired: dict[str, str] = {}
    for index, row in enumerate(operations):
        if row.get("action") != "prepare" or row["id"] in retained_prepares:
            continue
        cleanup = next((later["id"] for later in operations[index + 1:]
                        if later.get("action") == "cleanup" and later.get("source") == row["source"]
                        and later.get("resource") == row["resource"]), None)
        if cleanup is None:
            raise PreflightError("可恢复 prepare 必须绑定后续同源同资源的 cleanup")
        paired[row["id"]] = cleanup
    cleanup_only = cleanup_ids - set(paired.values())
    if owned_component != set(paired) | cleanup_only:
        raise PreflightError("组件拥有资源必须与可恢复 prepare 或仅清理动作一一对应")
    for item in owned:
        if item.get("kind") not in {"component-control", "component-retained"}:
            continue
        if not all(isinstance(item.get(key), str) and item[key].strip()
                   for key in ("identity", "cleanup", "restore", "verify")):
            raise PreflightError("组件拥有资源缺少恢复或回查引用")
        if item["kind"] == "component-control":
            expected = paired.get(item["identity"], item["identity"])
            if expected not in cleanup_ids or any(item[key] != expected for key in ("cleanup", "restore", "verify")):
                raise PreflightError("可恢复拥有资源必须绑定匹配的 cleanup/restore/verify 动作")
    cleanup = definition.get("cleanup", {})
    required_ids = cleanup_ids | retained_prepares
    if required_ids and (
        not isinstance(cleanup, Mapping)
        or not required_ids.issubset(set(cleanup.get("actions", [])))
        or not required_ids.issubset(set(cleanup.get("verifies", [])))
    ):
        raise PreflightError("组件写操作必须进入场景清理和回查契约")


def _selected_sources(merged: Mapping[str, Any], active: str, safety: Mapping[str, Any],
                      environment: Mapping[str, str], definition: Mapping[str, Any], partial: bool) -> dict[str, dict[str, Any]]:
    """仅解析可执行组件步骤引用的来源、资源。"""
    _structural_errors(merged, active, safety, environment, definition, partial)
    from ..component_controls import validate_config, _driver_import

    sources = merged.get("data_sources", {})
    operations = definition.get("controls", {}).get("component_controls", {}).get("operations", [])
    executable = {str(row.get("id")) for row in definition.get("steps", []) if isinstance(row, Mapping) and row.get("status") == "executable"}
    names = {row["source"] for row in operations if not partial or row.get("step_id") in executable}
    selected = {name: sources[name] for name in names if name in sources}
    env = type("Environment", (), {"name": active, "environ": _component_environ(environment, active),
                                  "config": _component_config({**merged, "data_sources": selected}, safety)})()
    result = validate_config(env.config, active, env.environ)
    for source_obj in result.values():
        _driver_import(source_obj["driver"])
    return result


def validate_component_context(project_root: Path, merged: Mapping[str, Any], active: str,
                               safety: Mapping[str, Any], environment: Mapping[str, str],
                               definition: Mapping[str, Any], partial: bool) -> None:
    """预检只做静态授权、配置白名单和驱动检查，不解析真实凭据、不连接组件。"""
    _selected_sources(merged, active, safety, environment, definition, partial)


def _json_pointer(data: Mapping[str, Any], reference: str) -> Any:
    """按 RFC6901 安全解析当前场景的业务数据引用。"""
    prefix = "业务数据.json#/"
    if not isinstance(reference, str) or not reference.startswith(prefix):
        raise PreflightError("组件操作必须引用当前场景业务数据")
    value: Any = data
    for part in reference[len(prefix):].split("/"):
        if not part or part in {".", ".."}:
            raise PreflightError("组件操作数据引用无效")
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(value, Mapping) or part not in value:
            raise PreflightError("组件操作引用的业务数据不存在")
        value = value[part]
    return value


def component_declarations(definition: Mapping[str, Any], business_data: Mapping[str, Any],
                           context: Mapping[str, Any]) -> list[dict[str, Any]]:
    """把受审控制矩阵绑定到业务数据，得到不可由脚本改参的调用计划。"""
    operations = definition.get("controls", {}).get("component_controls", {}).get("operations", [])
    if not isinstance(operations, list) or not operations:
        raise PreflightError("组件控制缺少操作声明")
    executable = None
    if context.get("partial"):
        executable = {str(row.get("id")) for row in definition.get("steps", []) if isinstance(row, Mapping) and row.get("status") == "executable"}
    result: list[dict[str, Any]] = []
    for row in operations:
        if not isinstance(row, Mapping) or set(row) != _FIELDS or row.get("action") not in _ACTIONS:
            raise PreflightError("组件控制操作字段无效")
        if executable is not None and row.get("step_id") not in executable:
            continue
        request_value = _json_pointer(business_data, str(row.get("data_ref", "")))
        if context.get("partial") and executable is not None and row["step_id"] not in executable:
            continue
        if not isinstance(request_value, Mapping):
            raise PreflightError("组件操作请求数据必须是映射")
        request = copy.deepcopy(dict(request_value))
        required, optional = _REQUESTS[row["action"]]
        if set(request) - (required | optional) or not required.issubset(set(request)):
            raise PreflightError("组件请求字段不完整或未知")
        result.append({**row, "request": request})
    if len({row["id"] for row in result}) != len(result):
        raise PreflightError("组件操作 ID 重复")
    return result


def _handle(value: Any, handles: Mapping[str, Any], path: tuple[str, ...] = ()) -> Any:
    """只允许前序准备句柄的受控 key 进入 selector；不开放响应或原始驱动值。"""
    if isinstance(value, Mapping):
        if "$handle" in value:
            name = value["$handle"]
            if set(value) != {"$handle"} or not isinstance(name, str) or name not in handles:
                raise PreflightError("组件句柄未由本场景前序 prepare 产生")
            if not path or path[-1] != "selector":
                raise PreflightError("组件句柄只能进入选择器")
            return handles[name]["key"]
        if set(value) & {"$data", "$response", "$interpolate", "$ref"}:
            raise PreflightError("E2E 组件请求不支持该动态绑定")
        return {key: _handle(item, handles, (*path, str(key))) for key, item in value.items()}
    if isinstance(value, list):
        return [_handle(item, handles, path) for item in value]
    if isinstance(value, str) and any(token in value for token in ("${", "$response", "$interpolate", "$ref")):
        raise PreflightError("组件请求包含未支持的动态绑定或未解析占位符")
    return value


class E2EComponentSession:
    """将控制矩阵中的有序原语映射到统一会话，并独立回查恢复结果。"""

    def __init__(self, project_root: Path, context: dict[str, Any]):
        self.active = context["active_environment"]
        self.context = context
        self.state = context["_component_preflight"]
        self.scenario = str(context.get("scenario") or self.state.get("scenario_name")
                            or context.get("definition", {}).get("meta", {}).get("name", ""))
        self.ops: list[dict[str, Any]] = self.state["ops"]
        self.cursor = 0
        self.finished = False
        self._summary_cache: dict[str, Any] | None = None
        self.finalize_failed = False
        self.restoration_failure: BaseException | None = None
        self.handles: dict[str, Any] = {}
        self._current: str | None = None
        self._pending: list[dict[str, Any]] = []
        self._results: dict[str, str] = {}
        self._restoration_emitted = False
        from ..component_controls import ComponentSession

        token = self.state.get("token")
        stored = _SESSION_STATES.pop(token, None) if isinstance(token, str) else None
        if stored is None:
            raise PreflightError("组件运行会话状态已消费、失效或缺少预检")
        env = _component_environ(stored["environ"], self.active)
        try:
            from ..component_controls import validate_config

            self.sources = validate_config(
                _component_config({**stored["config"], "data_sources": stored["sources"]},
                                  stored["config"].get("safety", {})),
                self.active, env,
            )
        except Exception:
            raise PreflightError("组件配置、授权、目标白名单或驱动检查未通过") from None
        run_id = os.environ.get("PYTHON_API_E2E_RUN_ID", "").lower()
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise PreflightError("组件控制需要本次运行的稳定 RUN_ID")
        self.session = ComponentSession(
            project_root / "qa", type("Environment", (), {"name": self.active, "environ": env})(),
            run_id, self.sources, self._event, tuple(self.ops),
        )

    def _event(self, event: dict[str, Any]) -> None:
        """记录脱敏且字段受控的驱动事件；不以失败或 started 声称动作通过。"""
        driver = event.get("driver")
        if driver not in _DRIVERS:
            return
        action = str(event.get("action", ""))
        status = str(event.get("status", ""))
        detailed = {key: _redact(event[key], key) for key in (*_E2E_KEYS, "action", "status", "step_id") if key in event and event[key] is not None}
        if detailed.get("step_id") is None:
            detailed.pop("step_id", None)
        _emit_event("component_control", self.scenario, **detailed)
        name = self._current
        if action in {"observe", "prepare", "cleanup"} and name is not None and status in {"passed", "failed"}:
            control_detail = {
                "control_kind": "component_controls", "action": name,
                "correlation_ref": name,
                "side_effect": "read" if action == "observe" else "write",
                "component_action": action, "status": status,
                "source": event["source"], "resource": event["resource"], "driver": driver,
            }
            for key in _DETAIL_KEYS:
                if key in event and event[key] is not None:
                    control_detail[key] = _redact(event[key], key)
            _emit_event("control", self.scenario, **control_detail)
        if action == "prepare" and status in {"started", "passed"} and name is not None \
                and not any(item["id"] == name for item in self._pending):
            record = next((item for item in reversed(self.session.prepared)
                           if item.source == event["source"] and item.resource == event["resource"]), None)
            if record is None:
                raise PreflightError("组件准备缺少内核持久化记录")
            self_index = next((i for i, r in enumerate(self.ops) if r["id"] == name), -1)
            next_cleanup = next((r["id"] for r in self.ops[self_index + 1:]
                                 if r.get("action") == "cleanup" and r.get("source") == event["source"]
                                 and r.get("resource") == event["resource"]), None)
            # Kafka 发布成功才登记资源，不会产生 prepare started；留存仍须
            # 获得最终 not_applicable 回查，不能因没有 started 而遗漏。
            self._pending.append({"id": name, "record_id": id(record), "source": event["source"],
                                  "resource": event["resource"], "driver": driver, "cleanup_id": next_cleanup})
        if action == "verify" and status == "failed":
            self.restoration_failure = AssertionError("组件恢复或回查失败")
        if action == "cleanup" and name is not None:
            if status == "passed":
                restored_by_cleanup = False
                # 一次 cleanup 可以释放同源/资源的多个 prepare；只有确实从内核
                # prepared 集合消失的句柄才与本次 cleanup 一起进入恢复回执。
                for item in list(self._pending):
                    if (item["source"] == event.get("source")
                            and item["resource"] == event.get("resource")
                            and item.get("cleanup_id") == name
                            and not any(id(record) == item["record_id"] for record in self.session.prepared)):
                        self._pending.remove(item)
                        self._results[item["id"]] = "passed"
                        restored_by_cleanup = True
                cleanup_index = next((i for i, r in enumerate(self.ops) if r["id"] == name), 0)
                earlier_prepares = [
                    r["id"] for r in self.ops[:cleanup_index] if r.get("action") == "prepare"
                    and r.get("source") == event.get("source") and r.get("resource") == event.get("resource")
                ]
                # 纯 cleanup 可显式清理业务接口产生的数据；若前面有准备，必须
                # 真释放至少一个句柄并已离开内核 prepared 集合，清除器空跑不算恢复。
                if not restored_by_cleanup and not earlier_prepares:
                    self._results[name] = "passed"
            elif status == "failed":
                self.restoration_failure = self.restoration_failure or AssertionError("组件清理或回查失败")
        if action == "verify" and status in {"passed", "failed"} and self._current is None and self._pending:
            pending = next(
                (item for item in reversed(self._pending)
                 if item["source"] == event.get("source") and item["resource"] == event.get("resource")),
                None,
            )
            if pending is not None:
                self._pending.remove(pending)
                result = "not_applicable" if event.get("restoration") == "not_applicable" else "passed"
                identity = pending["id"]
                # 清理已失败时不得被 finalize 的二次成功覆盖。
                if self._results.get(identity) != "failed":
                    self._results[identity] = result if status == "passed" else "failed"

    def _emit_restoration(self, *, force: bool = False) -> None:
        """单独列出已回查恢复、消息留存和失败资源，绝不相加为同一成功集合。"""
        if self._restoration_emitted and not force:
            return
        self._restoration_emitted = True
        restored = [name for name, status in self._results.items() if status == "passed"]
        retained = [name for name, status in self._results.items() if status == "not_applicable"]
        failed = [name for name, status in self._results.items() if status == "failed"]
        status = "failed" if failed or self.finalize_failed or self.restoration_failure is not None else (
            "not_applicable" if retained and not restored else "passed"
        )
        self._summary_cache = {"status": status, "resources": restored, "not_applicable": retained, "failed": failed}

    def invoke(self, action: str, operation_id: str) -> dict[str, Any]:
        """按静态声明顺序执行唯一受控原语，禁止跳步、重放或修改参数。"""
        if self.finished:
            raise PreflightError("组件会话已结束")
        if self.cursor >= len(self.ops):
            raise PreflightError("组件调用超出已审核声明")
        row = self.ops[self.cursor]
        if row["action"] != action or row["id"] != operation_id:
            raise PreflightError("组件调用与已审核脚本声明不一致")
        request = _handle(row["request"], self.handles)
        self._current = operation_id
        # 一次调用即消耗其静态位置；失败后绝不在 finally 重放写、清理或观察。
        self.cursor += 1
        try:
            if action == "observe":
                result = self.session.observe(row, {key: request[key] for key in ("selector", "expect") if key in request})
                return result if isinstance(result, dict) else {"ok": True}
            if action == "prepare":
                result = self.session.prepare(row, {key: request[key] for key in ("operation", "values", "selector") if key in request})
                if set(result) != {"key", "handle", "source", "resource"}:
                    raise PreflightError("组件准备结果无效")
                self.handles[operation_id] = result
                return {"key": result["key"], "handle": result["handle"]}
            result = self.session.cleanup(row, {key: request[key] for key in ("selector",) if key in request})
            return result if isinstance(result, dict) else {}
        finally:
            self._current = None

    def note_request(self, step_id: str) -> None:
        """正式业务 HTTP 请求发出前通知内核派生 Kafka 分区基线。"""
        self.session.note_request(step_id)

    def finish(self, *, require_complete: bool = False) -> dict[str, Any]:
        """自动执行未调用的尾部清理，再独立恢复并返回三类互斥结果。

        正常返回的 finally 仍须已执行全部已审步骤；有业务异常时只要求已准备
        资源恢复，避免把异常后的未执行步骤错误归为恢复失败。
        """
        if self.finished:
            return self._summary()
        if self._summary_cache is None:
            try:
                result = self._finish_once()
                if require_complete and self.cursor != len(self.ops):
                    self.restoration_failure = AssertionError("正常结束时组件操作步骤未全部执行")
                    if self._summary_cache is not None:
                        self._summary_cache["status"] = "failed"
                    self._emit_restoration(force=True)
                    raise AssertionError("组件操作步骤未全部执行")
                return result
            except BaseException as exc:
                self.restoration_failure = self.restoration_failure or exc
                self.finished = True
                if not self._restoration_emitted:
                    self._pending.clear()
                    self._emit_restoration()
                if self._summary_cache is not None:
                    self._summary_cache["status"] = "failed"
                raise
        return self._summary()

    def _finish_once(self) -> dict[str, Any]:
        """首次完整清理；未完成动作和恢复失败均为不可覆盖的失败摘要。"""
        automatic_error: BaseException | None = None
        # 脚本在业务失败前未进入尾部的 cleanup 时，由 finally 的清理入口按声明继续执行。
        while self.cursor < len(self.ops) and self.ops[self.cursor]["action"] == "cleanup":
            row = self.ops[self.cursor]
            try:
                self.invoke("cleanup", row["id"])
            except BaseException as exc:
                automatic_error = exc
                break
        try:
            self.session.finalize()
            self.finalize_failed = bool(getattr(self.session, "finalize_failed", False))
        except BaseException as exc:
            self.restoration_failure = self.restoration_failure or exc
        if self.finalize_failed or self.restoration_failure is not None:
            self.restoration_failure = self.restoration_failure or AssertionError("组件恢复或回查失败")
        for item in list(self._pending):
            identity = item["id"]
            if self._results.get(identity) != "failed":
                # 未收到 pass 的 verify 不能推断为已恢复；最终报告直接失败。
                self.restoration_failure = self.restoration_failure or AssertionError("组件恢复未得到独立回查通过")
                self._results[identity] = "failed"
        self._pending.clear()
        if automatic_error is not None:
            self.restoration_failure = self.restoration_failure or automatic_error
        # 业务失败导致后续只读/清理步骤未执行不是恢复失败；runner 会按
        # 已审步骤的执行覆盖和业务退出码单独判定覆盖缺口，不能用本方法掩盖。
        self.finished = True
        self._emit_restoration()
        if self.restoration_failure is not None:
            raise AssertionError("组件恢复或回查失败") from None
        return self._summary()

    def _summary(self) -> dict[str, Any]:
        """返回供 cleanup_scenario 汇总的稳定脱敏结果。"""
        if self._summary_cache is not None:
            return self._summary_cache
        restored = [name for name, status in self._results.items() if status == "passed"]
        retained = [name for name, status in self._results.items() if status == "not_applicable"]
        failed = [name for name, status in self._results.items() if status == "failed"]
        status = "failed" if failed or self.finalize_failed or self.restoration_failure is not None else (
            "not_applicable" if retained and not restored else "passed"
        )
        return {"status": status, "resources": restored, "not_applicable": retained, "failed": failed}


def component_restoration(project_root: Path, context: Mapping[str, Any], scenario: str, *,
                          require_complete: bool = False) -> dict[str, Any]:
    """由 cleanup_scenario 统一恢复组件并发出事件；同一场景只产生一个回执。"""
    if not isinstance(context, dict) or not context.get("_component_preflight"):
        raise PreflightError("场景组件控制缺少本次运行上下文")
    session = context.get("_component_session")
    if session is None:
        # 即使业务失败在首个组件调用前，也按已审声明执行尾部 cleanup/finalize。
        session = None
        ops = context["_component_preflight"].get("ops", [])
        if ops and all(row.get("action") == "cleanup" for row in ops):
            # 还没调用过组件原语时，finally 不能靠扫描环境或连接假装执行了清理。
            return {"status": "failed", "resources": [], "not_applicable": [], "failed": []}
        session = _component_session(project_root, context, scenario)
    elif not isinstance(session, E2EComponentSession):
        raise PreflightError("组件会话上下文失效")
    error: BaseException | None = None
    try:
        result = session.finish(require_complete=require_complete)
    except BaseException as exc:
        error = exc
        result = session._summary()
    # 可机器验证的状态只写入既有 restoration 事件（含可选 not_applicable）。
    payload = {
        "status": result["status"], "resources": list(result["resources"]),
        "not_applicable": list(result["not_applicable"]), "failed": list(result["failed"]),
    }
    if error is not None:
        raise AssertionError("组件恢复或回查失败") from None
    return payload


def _component_session(project_root: Path, context: Mapping[str, Any], scenario: str) -> E2EComponentSession:
    """只在首次组件调用时创建会话；预检不导入或打开任何驱动。"""
    if not isinstance(context, dict) or not context.get("_component_preflight"):
        raise PreflightError("组件控制需要本次 preflight 返回的运行上下文")
    canonical = context["_component_preflight"].get("scenario_name")
    if not scenario and canonical:
        scenario = str(canonical)
    context["scenario"] = scenario
    session = context.get("_component_session")
    if isinstance(session, E2EComponentSession):
        if session.scenario != scenario:
            raise PreflightError("组件控制场景与预检上下文不一致")
        return session
    if not context["_component_preflight"].get("ops"):
        raise PreflightError("场景未声明可执行的组件控制操作")
    session = E2EComponentSession(project_root, context)
    if session.scenario != scenario:
        raise PreflightError("组件控制场景与预检上下文不一致")
    context["_component_session"] = session
    return session


def _component_call(action: str, scenario: str, *, scenario_context: Mapping[str, Any],
                    project_root: Path, operation_id: str) -> dict[str, Any]:
    """受控 E2E 原语的共享入口；连接与命令始终留在内核内部。"""
    if not isinstance(operation_id, str) or not operation_id.strip():
        raise PreflightError("组件操作 ID 不得为空")
    return _component_session(project_root, scenario_context, scenario).invoke(action, operation_id)


def component_observe(scenario: str, *, scenario_context: Mapping[str, Any], project_root: Path,
                      operation_id: str) -> dict[str, Any]:
    """只读观察一个已审核组件操作并返回内核稳定结果。"""
    return _component_call("observe", scenario, scenario_context=scenario_context, project_root=project_root, operation_id=operation_id)


def component_prepare(scenario: str, *, scenario_context: Mapping[str, Any], project_root: Path,
                      operation_id: str) -> dict[str, Any]:
    """准备一个已审核组件操作；返回值仅含受控 key 和资源句柄引用。"""
    return _component_call("prepare", scenario, scenario_context=scenario_context, project_root=project_root, operation_id=operation_id)


def component_cleanup(scenario: str, *, scenario_context: Mapping[str, Any], project_root: Path,
                      operation_id: str) -> dict[str, Any]:
    """按已审核声明清理或恢复一个组件写操作；独立回查由内核完成。"""
    return _component_call("cleanup", scenario, scenario_context=scenario_context, project_root=project_root, operation_id=operation_id)


def attach_component_preflight(context: dict[str, Any], project_root: Path, merged: Mapping[str, Any],
                               active: str, safety: Mapping[str, Any], environment: Mapping[str, str],
                               definition: Mapping[str, Any], business: Mapping[str, Any], partial: bool) -> None:
    """将已验证的组件调用计划放入私有预检状态，不将原始凭据复制到返回配置。"""
    from .runtime import resolve_placeholders

    sources = _selected_sources(merged, active, safety, environment, definition, partial)
    resolved = resolve_placeholders(business, environ=environment, path="$.business_data", allow_missing=partial)
    ops = component_declarations(definition, resolved, {"partial": partial})
    # 校验实际绑定到操作上的请求字段、读写列及驱动要求；不连接组件。
    from .. import component_controls as core

    for row in ops:
        source_obj = sources[row["source"]]
        resource = source_obj["resources"][row["resource"]]
        if row["action"] == "prepare":
            core._check_prepare_permission(source_obj, resource, {"request": row["request"]})
        elif row["action"] == "observe":
            core._check_observe_permission(source_obj, resource, {"request": row["request"]})
        elif row["action"] == "cleanup":
            core._check_cleanup_permission(source_obj, resource, {"request": row["request"]})
    if ops:
        while len(_SESSION_STATES) >= _SESSION_STATE_LIMIT:
            _SESSION_STATES.pop(next(iter(_SESSION_STATES)))
        token = secrets.token_urlsafe(24)
        # 保留完整校验过的来源和安全的原始占位符，只在首次建会话时用
        # 进程环境解析，绝不把环境、凭据或完整配置放进返回对象。
        _SESSION_STATES[token] = {
            "sources": {name: sources[name] for name in {row["source"] for row in ops}},
            "config": {"safety": dict(safety)},
            "environ": dict(environment),
        }
        context["ops"] = ops
        context["token"] = token
