"""声明受控 Mock 生命周期并绑定固定协议、用例与设计证据。"""

from __future__ import annotations

import math
import re
from copy import deepcopy
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import quote

from .design_rules import _schema_request_errors
from .parse_openapi import _response_evidence
from ..core.redaction import SENSITIVE_KEY, redact
from .runtime import _PATH_TOKEN, _lookup, _same
from .transport import METHODS, checked_path


_ROLES = {"test_support", "excluded", "requires_mock"}
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_IDENTITY = re.compile(r"[a-z_][a-z0-9_]*/[a-z_][a-z0-9_]*/[\w.-]+")
_PARAMETER = re.compile(r"\{([\w.-]+)\}")
_JSON_PATH = re.compile(r"\$(?:\.[^.[\]\s]+|\[(?:0|[1-9][0-9]*)\])+")
_FIXTURE = re.compile(r"\$\{DEVFLOW_FIXTURE_([A-Za-z_][A-Za-z0-9_]*)\}")
_MARKER = "${DEVFLOW_MOCK_ID}"
_MARKER_SAMPLE = "abcdef0123454def89abcdef01234567"
_FIXTURE_SAMPLE = f"devflow_{_MARKER_SAMPLE}_{_MARKER_SAMPLE}"
_PHASES = {"inspect": {"GET"}, "inject": {"POST", "PUT", "PATCH"}, "cleanup": {"DELETE"}, "verify": {"GET"}}


def _require(condition, message):
    if not condition:
        raise ValueError(f"Mock 契约：{message}")


def _fields(value, required, optional=()):
    _require(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional),
             "声明字段缺失或包含未支持字段")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not re.search(r"[\x00-\x1f\x7f]", value) and redact(value) == value


def _json_sample(value, *, marker=False, depth=0):
    _require(depth <= 64, "JSON 嵌套过深或包含循环引用")
    if isinstance(value, dict):
        for key in value:
            _require(_text(key) and not SENSITIVE_KEY.search(key) and "${" not in key and "{{" not in key,
                     "数据字段不允许敏感名称、无效名称或变量")
        return {key: _json_sample(item, marker=marker, depth=depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_sample(item, marker=marker, depth=depth + 1) for item in value]
    if isinstance(value, str):
        if marker and value == _MARKER:
            return _MARKER_SAMPLE
        if _FIXTURE.fullmatch(value):
            return _FIXTURE_SAMPLE
        _require("${" not in value and "{{" not in value and redact(value) == value,
                 "数据仅允许受控的完整变量引用和脱敏值")
        return value
    _require(value is None or type(value) in {bool, int} or type(value) is float and math.isfinite(value),
             "数据必须是有限的 JSON 值")
    return value


def _fixture_refs(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _fixture_refs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _fixture_refs(item)
    elif isinstance(value, str) and (match := _FIXTURE.fullmatch(value)):
        yield match[1]


def _operation(method, path):
    _require(isinstance(method, str) and method in METHODS, "HTTP 方法无效")
    _require(_text(path) and "${" not in path and not re.search(r"[{}]", _PARAMETER.sub("", path)),
             "HTTP 路径模板无效")
    try:
        checked_path(path)
    except (ValueError, UnicodeError):
        raise ValueError("Mock 契约：HTTP 路径必须为合法服务内路径") from None
    return method, path


def _resource(step):
    path, request = step["path"], step["request"]
    names = _PARAMETER.findall(path)
    values = request.get("path_params", {})
    _require(len(names) == len(set(names)) and set(names) == values.keys(), "路径参数须完整且精确绑定模板")
    _require(all(type(value) is int or isinstance(value, str) and value.strip() and "*" not in value for value in values.values()),
             "路径参数须为非空精确字符串或整数")
    try:
        rendered = _PARAMETER.sub(lambda match: quote(str(values[match[1]]), safe=""), path)
        return checked_path(rendered), request.get("params", {})
    except (ValueError, UnicodeError):
        raise ValueError("Mock 契约：绑定后的路径参数无效") from None


def _query_keys(control):
    cleanup = control["cleanup"]
    if _PARAMETER.fullmatch(cleanup["path"].rsplit("/", 1)[-1]):
        return None
    keys = {key for key, value in cleanup["request"].get("params", {}).items()
            if type(value) in {str, int} and str(value).strip() and "*" not in str(value)}
    _require(keys, "恢复须声明精确资源选择，禁止全量清理")
    return keys


def validate_controls(raw):
    """复核控制步骤的形状与隔离键，不读取工件或发起请求。"""
    _require(isinstance(raw, list) and bool(raw), "用例需要非空控制列表")
    seen, resources, observations = set(), [], set()
    for control in raw:
        _fields(control, ("id", "observe", *_PHASES))
        name = control["id"]
        _require(isinstance(name, str) and _NAME.fullmatch(name) and not SENSITIVE_KEY.search(name)
                 and name not in seen, "控制标识无效或重复")
        seen.add(name)
        observe = control["observe"]
        _fields(observe, ("path", "from"))
        _require(all(_text(path) and _JSON_PATH.fullmatch(path) and "${" not in path and "{{" not in path
                     and not SENSITIVE_KEY.search(path) for path in observe.values()),
                 "观测字段须是精确的 JSON 路径")
        _require(observe["path"] not in observations, "多个依赖必须分别验证不同的业务字段")
        observations.add(observe["path"])
        keys = []
        for phase, methods in _PHASES.items():
            step = control[phase]
            _fields(step, ("method", "path", "request", "expect"))
            method, _ = _operation(step["method"], step["path"])
            _require(method in methods, "控制阶段的 HTTP 方法不符")
            request = step["request"]
            _fields(request, ("json",) if phase == "inject" else (), ("path_params", "params"))
            _require(all(isinstance(request.get(key, {}), dict) for key in ("path_params", "params")),
                     "路径与查询参数必须为映射")
            _require(all(type(value) in {str, int, float, bool} or value is None or
                         isinstance(value, list) and all(type(item) in {str, int, float, bool} for item in value)
                         for value in request.get("params", {}).values()), "查询参数须为标量或标量列表")
            _json_sample({key: value for key, value in request.items() if key != "json"})
            if phase == "inject":
                _json_sample(request["json"], marker=True)
                _require(_lookup(request["json"], observe["from"]) == _MARKER, "注入字段缺少本次运行标记")
            keys.append(_resource(step))

            expected = step["expect"]
            _fields(expected, ("status", "json_equals"))
            values = expected["json_equals"]
            _require(type(expected["status"]) is int and 200 <= expected["status"] < 300 and isinstance(values, dict)
                     and bool(values) and all(isinstance(path, str) and _JSON_PATH.fullmatch(path) for path in values),
                     "控制步骤须声明 HTTP 成功状态及精确 JSON 断言")
            _json_sample(values, marker=phase == "inject")
            _require(not set(_fixture_refs(values)), "控制步骤断言不能依赖 fixture")
            if phase in {"inspect", "verify"}:
                _require(sum(value is None or _same(value, []) or _same(value, {}) for value in values.values()) == 1,
                         "查询和恢复验证须各声明一个明确的空状态字段")

        _require(all(_same(key[0], keys[0][0]) and _same(key[1], keys[0][1]) for key in keys),
                 "各控制阶段须绑定同一精确资源")
        _require(_same(control["inspect"]["expect"], control["verify"]["expect"]), "查询和恢复须验证相同的空状态")
        _query_keys(control)
        _require(not any(_same(key[0], keys[0][0]) and _same(key[1], keys[0][1]) for key in resources),
                 "用例重复注入同一 Mock 资源")
        resources.append(keys[0])
    return deepcopy(raw)


def _check_schema(value, schema):
    _require(isinstance(schema, dict) and not schema.keys() & {"$ref", "not", "if", "dependentRequired", "dependentSchemas"},
             "请求包含暂无法验证的协议约束")
    # 嵌套节点由本函数逐个校验，以覆盖现有基础校验器未检查的组合约束。
    current = {key: item for key, item in schema.items() if key not in {"properties", "items"}}
    if "properties" in schema:
        current["properties"] = dict.fromkeys(schema["properties"])
    _require(not _schema_request_errors(value, current, "request"), "请求参数或 JSON 不符合冻结 OpenAPI Schema")
    if value is None:
        return
    if "const" in schema:
        _require(_same(value, schema["const"]), "请求值与协议固定值不符")
    if "enum" in schema:
        _require(any(_same(value, item) for item in schema["enum"]), "请求值与协议枚举不符")
    for keyword in ("allOf", "oneOf", "anyOf"):
        if keyword not in schema:
            continue
        alternatives = schema[keyword]
        _require(isinstance(alternatives, list) and bool(alternatives), "协议组合约束无效")
        passed = 0
        for child in alternatives:
            try:
                _check_schema(value, child)
            except ValueError:
                continue
            passed += 1
        valid_counts = {"allOf": {len(alternatives)}, "oneOf": {1}, "anyOf": range(1, len(alternatives) + 1)}
        _require(passed in valid_counts[keyword], "请求不满足协议组合约束")
    if isinstance(value, dict):
        for key, item in value.items():
            child = schema.get("properties", {}).get(key, schema.get("additionalProperties"))
            if isinstance(child, dict):
                _check_schema(item, child)
    elif isinstance(value, list):
        _require(schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)),
                 "请求数组的元素数量不符合协议")
        if schema.get("uniqueItems") is True:
            _require(not any(_same(item, previous) for index, item in enumerate(value) for previous in value[:index]),
                     "请求数组包含重复值")
        if isinstance(schema.get("items"), dict):
            for item in value:
                _check_schema(item, schema["items"])


def _manifest_endpoints(manifest):
    _require(isinstance(manifest, dict) and isinstance(manifest.get("endpoints"), list), "缺少冻结 OpenAPI 操作")
    endpoints, identities = {}, set()
    for row in manifest["endpoints"]:
        _require(isinstance(row, dict) and _text(row.get("id")), "冻结 OpenAPI 操作缺少标识")
        method, path = row.get("method"), row.get("path")
        _require(isinstance(method, str) and isinstance(path, str), "冻结 OpenAPI 方法或路径无效")
        key = method, path
        _require(key not in endpoints and row["id"] not in identities, "冻结 OpenAPI 操作绑定不唯一")
        endpoints[key] = row
        identities.add(row["id"])
    return endpoints


def _check_step(step, endpoint):
    request = step["request"]
    for field, location in (("path_params", "path"), ("params", "query")):
        parameters = {row["name"]: row for row in endpoint.get("parameters", []) if row.get("in") == location}
        values = request.get(field, {})
        required = {key for key, row in parameters.items() if row.get("required") or location == "path"}
        _require(required <= values.keys() <= parameters.keys(), "路径或查询参数与冻结 OpenAPI 声明不符")
        for name, value in values.items():
            parameter = parameters[name]
            _check_schema(_json_sample(value), parameter.get("schema", parameter))
    body = endpoint.get("request_body") or {}
    if "json" in request:
        content = body.get("content") or {}
        schema = content.get("application/json", {}).get("schema") if content else body.get("schema")
        _require(isinstance(schema, dict), "冻结 OpenAPI 缺少 JSON 请求 Schema")
        _check_schema(_json_sample(request["json"], marker=True), schema)
    else:
        _require(body.get("required") is not True, "控制步骤缺少协议要求的请求体")
    status = step["expect"]["status"]
    _require(any(str(code) == str(status) for code in endpoint.get("responses", {})), "控制步骤的响应状态未登记在冻结 OpenAPI")


def _evidence(row):
    _fields(row, ("rule_id", "file", "line", "quote"))
    _require(_text(row["rule_id"]) and isinstance(row["quote"], str) and _text(" ".join(row["quote"].splitlines()))
             and _text(row["file"])
             and type(row["line"]) is int and row["line"] > 0, "已验收设计证据格式无效")
    file = row["file"]
    path = PurePosixPath(file)
    _require("\\" not in file and not path.is_absolute() and not PureWindowsPath(file).drive
             and path.as_posix() == file and all(part not in {".", ".."} for part in file.split("/")),
             "设计证据须引用固定材料内的相对路径")


def _case_rows(cases, service, roles, endpoints):
    _require(isinstance(service, str) and re.fullmatch(r"[a-z_][a-z0-9_]*", service), "服务标识无效")
    _require(isinstance(cases, dict), "用例声明必须是映射")
    result = {}
    for identity, row in cases.items():
        _require(isinstance(identity, str) and _IDENTITY.fullmatch(identity) and identity.split("/")[0] == service,
                 "用例绑定需要当前服务的完整稳定标识")
        _fields(row, ("evidence", "mock_controls"))
        _evidence(row["evidence"])
        controls = validate_controls(row["mock_controls"])
        for control in controls:
            key_names = _query_keys(control)
            for phase in _PHASES:
                step = control[phase]
                endpoint = endpoints.get((step["method"], step["path"]))
                _require(endpoint is not None and roles.get(endpoint["id"], {}).get("role") == "test_support",
                         "控制步骤必须绑定唯一的已登记测试支撑操作")
                try:
                    _check_step(step, endpoint)
                except (AttributeError, KeyError, TypeError, OverflowError):
                    raise ValueError("Mock 契约：控制步骤的冻结 OpenAPI 声明无效") from None
                if key_names is not None:
                    key_names.intersection_update(parameter["name"] for parameter in endpoint.get("parameters", [])
                                                  if parameter.get("in") == "query" and parameter.get("required") is True)
            _require(key_names is None or key_names, "仅靠查询参数定位资源时，四个控制步骤须有相同的必填查询键")
        result[identity] = {"evidence": deepcopy(row["evidence"]), "mock_controls": controls}
    return result


def _role(role, reason):
    _require(isinstance(role, str) and role in _ROLES and _text(reason), "操作角色或脱敏原因无效")
    return {"role": role, "reason": reason}


def parse_policy(raw: dict, service: str, manifest: dict) -> dict:
    """将策略中的协议操作绑定到解析后的冻结 OpenAPI 操作标识。"""
    _fields(raw, ("version", "operations", "cases"))
    _require(type(raw["version"]) is int and raw["version"] == 1 and isinstance(raw["operations"], list),
             "策略需要版本 1 和操作列表")
    endpoints = _manifest_endpoints(manifest)
    roles = {}
    for row in raw["operations"]:
        _fields(row, ("method", "path", "role", "reason"))
        endpoint = endpoints.get(_operation(row["method"], row["path"]))
        _require(endpoint is not None and endpoint["id"] not in roles, "策略引用未知或重复的冻结 OpenAPI 操作")
        roles[endpoint["id"]] = _role(row["role"], row["reason"])
    return {"roles": roles, "cases": _case_rows(raw["cases"], service, roles, endpoints)}


def _marker_assertion(assertions, path):
    # 运行器会追加真实标记的等值断言，业务设计只需声明回显字段的字符串类型。
    observed = False
    for item in assertions:
        if not isinstance(item, dict) or item.get("target", item.get("kind", "json")) != "json":
            continue
        field = item.get("path", "$")
        if not isinstance(field, str) or not (field == path or path.startswith((field + ".", field + "["))):
            continue
        if item.get("exists") is False or item.get("is_null") is True:
            return False
        for operator in {"equals", "eq"} & item.keys():
            # 父对象的精确断言同样会约束目标字段。
            if _lookup(item[operator], "$" + path[len(field):]) != _MARKER:
                return False
            observed = True
        if field == path and "type" in item:
            if item["type"] != "string":
                return False
            observed = True
    return observed


def _has_marker(value):
    if isinstance(value, dict):
        return any(_has_marker(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_marker(item) for item in value)
    return isinstance(value, str) and (_MARKER in value or re.search(r"\{\{\s*DEVFLOW_MOCK_ID\s*\}\}", value))


def _response_string(endpoint, status, path):
    schema, _ = _response_evidence(endpoint, status)
    for match in _PATH_TOKEN.finditer(path, 1):
        key, _ = match.groups()
        if not isinstance(schema, dict):
            return False
        schema = schema.get("properties", {}).get(key) if key is not None else schema.get("items")
    if not isinstance(schema, dict) or schema.get("type") != "string":
        return False
    _check_schema(_MARKER_SAMPLE, schema)
    return True


def bind_cases(policy: dict, service: str, modules: dict, rules: dict, manifest: dict) -> dict:
    """复核策略并将控制声明限定在同一已验收业务分支及用例。"""
    _fields(policy, ("roles", "cases"))
    endpoints = _manifest_endpoints(manifest)
    by_id = {row["id"]: row for row in endpoints.values()}
    roles = policy["roles"]
    _require(isinstance(roles, dict) and roles.keys() <= by_id.keys(), "策略角色包含未知的冻结 OpenAPI 操作")
    for row in roles.values():
        _fields(row, ("role", "reason"))
        _role(row["role"], row["reason"])
    declarations = _case_rows(policy["cases"], service, roles, endpoints)
    if not declarations:
        return {}
    indexed = {}
    for module, rows in modules.items():
        for case in rows:
            identity = f"{service}/{module}/{case['id']}"
            _require(identity not in indexed, "用例完整标识不唯一")
            indexed[identity] = case
    rules_by_id = {row["id"]: row for row in rules.get("rules", [])}
    _require(len(rules_by_id) == len(rules.get("rules", [])), "已验收设计规则标识不唯一")
    result = {}
    for identity, row in declarations.items():
        case, evidence = indexed.get(identity), row["evidence"]
        _require(case is not None and roles.get(case.get("endpoint_id"), {}).get("role") == "requires_mock",
                 "控制声明须绑定已登记 Mock 依赖的用例")
        _require(not _has_marker(case.get("request")), "业务请求不得携带注入标记，以免请求回显被误判为 Mock 命中")
        endpoint = by_id[case["endpoint_id"]]
        rule = rules_by_id.get(evidence["rule_id"])
        _require(rule is not None and evidence["rule_id"] in case.get("design_rule_ids", [])
                 and rule["endpoint_id"] == endpoint["id"] and any(
                     record.get("file") == evidence["file"] and record.get("line") == evidence["line"]
                     and evidence["quote"] in str(record.get("quote", ""))
                     for record in [rule.get("evidence", {}), *rule.get("diagram_evidence", [])]
                 ), "用例与已验收设计分支的证据不符")
        status = case.get("expected", {}).get("http_status")
        fixture_ids = {item["id"] for item in (case.get("data_controls") or {}).get("prepare", [])}
        for control in row["mock_controls"]:
            business_path = control["observe"]["path"]
            _require(_marker_assertion(rule.get("assertions", []), business_path)
                     and _marker_assertion(case.get("assertions", []), business_path)
                     and _response_string(endpoint, status, business_path),
                     "业务标记断言须同时有同一设计分支、用例和响应 Schema 证据")
            _require(set(_fixture_refs(control)) <= fixture_ids, "控制步骤引用了本用例未登记的 fixture")
        result[identity] = {"mock_controls": row["mock_controls"], "mock_evidence": evidence}
    return result
