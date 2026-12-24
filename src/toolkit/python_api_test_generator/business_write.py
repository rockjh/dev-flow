"""审核后的 API 契约写入场景：把有序请求、响应关联与恢复编译成可渲染契约。"""

from __future__ import annotations

import json
import re

from . import runtime
from .api_render import _data_strings, safe_route
from .transport import READ_METHODS, checked_path


_ID = re.compile(r"[\w.-]+")
_PATH_PARAMETER = re.compile(r"\{([^{}/]+)\}")
_PHASES = ("prepare", "business", "observe", "cleanup", "verify")
_REQUEST_KEYS = {"params", "headers", "omit_headers", "json", "data", "files", "signing", "path_params"}
_EXACT = {"equals", "eq", "exists", "is_null"}


def _fail(message):
    raise ValueError(f"写入场景：{message}")


def _is_reference(value):
    return isinstance(value, dict) and ("$response" in value or "$interpolate" in value)


def _has_reference(value):
    if isinstance(value, dict):
        if _is_reference(value):
            return True
        return any(_has_reference(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_reference(item) for item in value)
    return False


def _dynamic_only(value):
    """动态请求值只能由已观察响应与结构化拼接组成，不能混入静态样本。"""
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            return True
        if set(value) == {"$interpolate"}:
            parts = value["$interpolate"]
            return (isinstance(parts, list) and bool(parts)
                    and all(isinstance(item, str) or _dynamic_only(item) for item in parts)
                    and any(not isinstance(item, str) for item in parts))
        if not value:
            return False
        return all(_dynamic_only(item) for item in value.values())
    if isinstance(value, list):
        return bool(value) and all(_dynamic_only(item) for item in value)
    return False


def _normalize_dynamic(value, order, ordinal):
    if isinstance(value, dict):
        if "$response" in value:
            if set(value) != {"$response"} or not isinstance(value["$response"], dict):
                _fail("动态响应引用格式无效")
            spec = value["$response"]
            if set(spec) != {"step", "json_path"} or not isinstance(spec.get("step"), str) or not isinstance(spec.get("json_path"), str):
                _fail("动态响应引用须声明 step 和 json_path")
            if spec["step"] not in order or order[spec["step"]] >= ordinal:
                _fail("动态响应只允许引用此前的步骤")
            try:
                runtime._lookup({}, spec["json_path"])
            except ValueError:
                _fail("动态响应引用缺少有效 JSON 路径")
            return {"$response": {"operation": order[spec["step"]], "json_path": spec["json_path"]}}
        if "$interpolate" in value:
            if set(value) != {"$interpolate"} or not isinstance(value["$interpolate"], list) or not value["$interpolate"]:
                _fail("$interpolate 须为结构明确的拼接列表")
            parts = value["$interpolate"]
            if any(not isinstance(item, str) and not _is_reference(item) for item in parts):
                _fail("$interpolate 只允许静态文本和此前的响应引用")
            return {"$interpolate": [
                item if isinstance(item, str) else _normalize_dynamic(item, order, ordinal) for item in parts
            ]}
        if any(isinstance(key, str) and key.startswith("$") for key in value):
            _fail("存在未批准的动态引用")
        return {key: _normalize_dynamic(item, order, ordinal) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_dynamic(item, order, ordinal) for item in value]
    return value


def _response_refs(value):
    """返回动态引用 (步骤序号, JSON 路径) 的集合。"""
    found = set()
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            spec = value["$response"]
            found.add((spec["operation"], spec["json_path"]))
        else:
            for item in value.values():
                found.update(_response_refs(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_response_refs(item))
    return found


def _static_leaves(value, prefix=()):
    """收集静态请求的标量叶子，返回 (字段名路径, 值) 集合。"""
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            found.update(_static_leaves(item, (*prefix, str(key))))
    elif isinstance(value, list):
        for item in value:
            found.update(_static_leaves(item, prefix))
    elif type(value) in {str, int, float} and not isinstance(value, bool):
        found.add((prefix, value))
    return found


def _assertion_ok(item):
    from .business_scripts import _valid_assertion

    return _valid_assertion(item)


def _expecteds(assertions):
    """取出可区分结果的预期值；仅类型或仅有状态不算。"""
    values = []
    for item in assertions:
        if "status" in item or not isinstance(item, dict):
            continue
        for key in ("equals", "eq"):
            if key in item:
                values.append(item[key])
        if item.get("exists") is False or item.get("is_null") is True:
            values.append(None)
    return values


def _exact(assertions):
    return any(isinstance(item, dict) and "status" not in item and set(item) & _EXACT for item in assertions)


def _normalize_request(raw, endpoint, order, ordinal):
    if not isinstance(raw, dict) or raw.keys() - _REQUEST_KEYS:
        _fail(f"步骤请求只接受 {', '.join(sorted(_REQUEST_KEYS))}")
    try:
        json.dumps(raw, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        _fail("步骤请求包含不可序列化或非有限的数值")
    request = _normalize_dynamic(raw, order, ordinal)
    _data_strings(request)
    template = endpoint["path"]
    names = set(_PATH_PARAMETER.findall(template))
    static = {}
    path_params = request.get("path_params")
    if names:
        if not isinstance(path_params, dict) or set(path_params) != names:
            _fail("路径参数须与协议模板完全一致")
        kinds = set()
        for name, item in path_params.items():
            if isinstance(item, dict):
                if set(item) != {"$response"}:
                    _fail("路径参数的动态值须为单个前序响应字段")
                kinds.add("dynamic")
            elif type(item) not in {str, int, float, bool} or str(item) in {"", ".", ".."} or "${" in str(item):
                _fail("路径参数需要可静态编码的非空标量")
            else:
                kinds.add("static")
        if len(kinds) != 1:
            _fail("路径参数不能混用静态值与动态响应值")
        if "static" in kinds:
            static["path_params"] = path_params
    elif path_params not in (None, {}):
        _fail("协议路径没有可绑定的路径参数")
    for key, value in request.items():
        if key == "path_params":
            continue
        if _has_reference(value):
            if not _dynamic_only(value):
                _fail(f"动态请求参数 {key} 须完全由已观察响应组成，不能混入静态样本")
            continue
        static[key] = value
    return request, static


def _check_phase_evidence(step, endpoint, ordinal, business, prepare_count):
    assertions = step["assertions"]
    status = assertions[0]["status"]
    phase = step["phase"]
    if any("status" in item for item in assertions[1:]):
        _fail("HTTP 状态断言只能声明在断言列表首位")
    if phase == "business":
        if not 200 <= status < 300:
            _fail("business 写入须预期成功业务结果")
        if endpoint["method"] != "DELETE" and not any("status" not in item for item in assertions):
            _fail("business 写入缺少可验证的业务结果断言")
    elif phase == "prepare":
        if not (200 <= status < 300 or status in {404, 410}):
            _fail("prepare 读取须预期成功或确认目标缺失的结果")
    elif phase == "observe":
        if not (200 <= status < 300 or status in {404, 410}):
            _fail("observe 回查须为成功查询或约定的不可见状态")
        if not any("status" not in item for item in assertions):
            _fail("observe 回查缺少已知业务结果断言")
    elif phase == "verify":
        if not (200 <= status < 300 or status in {404, 410}):
            _fail("verify 恢复校验须为成功查询或约定的不可见状态")
        if not any("status" not in item for item in assertions):
            _fail("verify 恢复校验缺少结果断言")
    if phase in {"cleanup", "verify"}:
        referenced = _response_refs(step["request"]) | _response_refs(assertions)
        # finally 中不能依赖写入响应：回包丢失时它未被赋值，恢复将无法执行。
        if any(op >= business["ordinal"] for op, _ in referenced):
            _fail("finally 恢复步骤只能依赖写入前准备阶段已保存的值，不能依赖写入或写后回查的响应")
    if phase in {"observe", "verify"}:
        request = step["request"]
        has_ref = _has_reference(request)
        business_ordinal = business["ordinal"]
        identity = False
        if has_ref:
            refs = _response_refs(request)
            identity = any(op == business_ordinal for op, _ in refs) or bool(refs & _response_refs(business["request"]))
        static_view = {key: value for key, value in step["static"].items()}
        business_view = {key: value for key, value in business["static"].items()}
        if not identity:
            leaves = _static_leaves(static_view)
            sought = _static_leaves(business_view)
            identity = any((prefix[-1:], value) in {(p[-1:], v) for p, v in sought} for prefix, value in leaves)
        if not identity:
            _fail(f"{phase} 回查须绑定写入的同一对象（前序响应关联或相同业务标识）")
        expecteds = _expecteds(assertions)
        if not _exact(assertions):
            _fail(f"{phase} 回查须包含精确或缺失断言，不能仅核对类型")
        if phase == "observe" and business["method"] != "DELETE":
            known = {value for _, value in _static_leaves(business["static"]) if isinstance(value, (str, int, float))}
            business_expected = set(_expecteds(business["assertions"]))
            if not any(value in known | business_expected for value in expecteds if not isinstance(value, (dict, list))):
                _fail("observe 回查须核对写入后的已知业务结果（新值或业务状态）")
        if phase == "observe" and business["method"] == "DELETE":
            absent = status in {404, 410} or any(
                isinstance(item, dict) and (item.get("exists") is False or item.get("is_null") is True)
                or item.get("path", "").split(".")[-1].casefold() in {"deleted", "status", "state", "deletedat", "deletetime"}
                for item in assertions)
            if not absent:
                _fail("删除后回查须证明目标不可见或处于约定的逻辑删除状态")
        if phase == "verify":
            if not expecteds:
                _fail("verify 恢复校验缺少可比较的预期结果")


def compile_scenario(raw, endpoints, rules, service):
    """校验一份人工审核的写入场景，抛出带具体原因的错误。"""
    if not isinstance(raw, dict) or raw.keys() - {"id", "title", "description", "operation", "design_rule_ids", "steps"}:
        _fail("场景只接受 id、title、description、operation、design_rule_ids 和 steps")
    identifier, title = raw.get("id"), raw.get("title")
    if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
        _fail("场景缺少稳定 ID")
    if not isinstance(title, str) or not title.strip():
        _fail("场景缺少中文业务名称")
    description = raw.get("description", "")
    if not isinstance(description, str):
        _fail("场景说明须为文本")
    by_operation = {f"{item['method']} {item['path']}": item for item in endpoints}
    primary = by_operation.get(raw.get("operation"))
    if primary is None:
        _fail(f"场景主操作不在当前业务包：{raw.get('operation')!r}")
    if primary["method"] in READ_METHODS:
        _fail("API 契约写入场景的主操作必须是写入请求")
    refs = raw.get("design_rule_ids")
    if not isinstance(refs, list) or not refs or any(not isinstance(item, str) for item in refs) or len(set(refs)) != len(refs):
        _fail("写入场景须绑定已验收设计规则")
    by_rule = {rule["id"]: rule for rule in rules.get("rules", [])}
    for ref in refs:
        rule = by_rule.get(ref)
        if rule is None or not any(item["id"] == rule.get("endpoint_id") for item in endpoints):
            _fail(f"场景引用了不属于当前业务包的已验收设计规则：{ref}")
        if rule.get("scenario") not in {"success", "normal", "query"}:
            _fail(f"写入场景只接受 API 契约层的成功业务规则：{ref}")
    if not any(by_rule[ref].get("endpoint_id") == primary["id"] for ref in refs):
        _fail("场景须包含主写入操作的已验收设计规则")
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        _fail("场景缺少步骤")
    order, parsed = {}, []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict) or step.keys() - {"id", "phase", "operation", "request", "assertions"}:
            _fail("场景步骤存在未批准字段")
        step_id = step.get("id")
        if not isinstance(step_id, str) or not _ID.fullmatch(step_id) or step_id in order:
            _fail("场景步骤 ID 缺失、无效或重复")
        phase = step.get("phase")
        if phase not in _PHASES or re.split(r"[-.]", step_id, maxsplit=1)[0] != phase:
            _fail("步骤 ID 须以阶段名开头并由连字符分隔")
        endpoint = by_operation.get(step.get("operation"))
        if endpoint is None:
            _fail(f"步骤接口不在当前业务包：{step.get('operation')!r}")
        if phase in {"prepare", "observe", "verify"} and endpoint["method"] not in READ_METHODS:
            _fail(f"{phase} 阶段仅允许只读请求")
        if phase in {"business", "cleanup"} and endpoint["method"] in READ_METHODS:
            _fail(f"{phase} 阶段须执行经审核的写入")
        if phase == "business" and endpoint["id"] != primary["id"]:
            _fail("business 步骤须为场景主写入操作")
        safe_route(endpoint["path"])
        order[step_id] = index
        parsed.append((step, endpoint))
    phases = [step["phase"] for step, _ in parsed]
    if phases.count("business") != 1 or phases.count("cleanup") != 1 or phases.count("verify") != 1 or not phases.count("observe"):
        _fail("写入场景须包含一个 business、至少一个 observe、一个 cleanup 和一个 verify")
    if phases != sorted(phases, key=lambda phase: _PHASES.index(phase)):
        _fail("场景步骤必须按准备、业务写入、回查、清理、恢复校验排序")
    if phases[-2:] != ["cleanup", "verify"]:
        _fail("恢复步骤必须位于写入与回查之后并依次为 cleanup、verify")
    normalized, data, prepare_count = [], {}, 0
    business = None
    for ordinal, (step, endpoint) in enumerate(parsed, 1):
        phase = step["phase"]
        if phase == "prepare":
            prepare_count += 1
        request, static = _normalize_request(step.get("request", {}), endpoint, order, ordinal)
        assertions = step.get("assertions")
        if not isinstance(assertions, list) or not assertions or any(not _assertion_ok(item) for item in assertions):
            _fail("步骤断言格式无效")
        if "status" not in assertions[0] or set(assertions[0]) != {"status"}:
            _fail("步骤断言须以静态 HTTP 状态开头")
        assertions = [_normalize_dynamic(item, order, ordinal) for item in assertions]
        _data_strings(assertions)
        row = {"id": step["id"], "phase": phase, "endpoint_id": endpoint["id"], "service": service,
               "method": endpoint["method"], "path": endpoint["path"], "request": request,
               "assertions": assertions, "ordinal": ordinal, "static": static}
        if phase == "business":
            business = row
        normalized.append(row)
        data[step["id"]] = static
    for row in normalized:
        _check_phase_evidence(row, next(item for item in endpoints if item["id"] == row["endpoint_id"]), row["ordinal"], business, prepare_count)
    return {"id": identifier, "title": title.strip(), "description": description.strip(),
            "endpoint_id": primary["id"], "design_rule_ids": list(refs), "steps": normalized, "data": data}
