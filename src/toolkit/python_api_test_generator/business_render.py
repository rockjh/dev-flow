"""由已审核的 API 契约用例生成中文业务脚本和同包 data.json。"""

from __future__ import annotations

import json
import re
import unicodedata
from html import escape
from pprint import pformat
from urllib.parse import quote

from ..core.redaction import redact
from ..core.sequence import ensure_sequence_layout, participant_declaration, validate_sequence, wrap_label
from .api_render import GENERATED, PATH_PARAMETER, _data_strings, package_id, safe_route
from .transport import METHODS, checked_path


_ID = re.compile(r"[\w.-]+")
_HEADER = (GENERATED + "import pytest\n\n"
           "from toolkit.python_api_test_generator.runtime import assert_case, case_data, request\n")

# API 契约层覆盖冻结 OpenAPI 能证明的协议结果，包含协议声明的失败响应。
# 业务拒绝、冲突、幂等/并发和补偿等业务结果由场景层覆盖，不生成 API 单接口用例。
API_CONTRACT_SCENARIOS = {"success", "normal", "query", "validation", "authentication", "authorization", "file"}
SCENARIO_BUSINESS_SCENARIOS = {"business_error", "safety", "conflict"}


def _has_chinese(text):
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def scenario_layer_reason(case):
    """返回应归入场景业务结果层的理由；None 表示留在 API 契约层。"""
    scenario = case.get("scenario")
    if scenario in SCENARIO_BUSINESS_SCENARIOS:
        return f"场景业务结果层：{scenario} 分支由场景测试覆盖，不在 API 契约包生成单接口用例"
    return None


def _test_name(text):
    text = unicodedata.normalize("NFKC", text)
    text = "".join(char.lower() if char.isascii() else char for char in text)
    stem = re.sub(r"[^\w]+", "_", text).strip("_")[:60].rstrip("_")
    if not stem or not _has_chinese(stem):
        raise ValueError("中文业务用例名称缺少中文业务文字")
    if not re.search(r"[\u4e00-\u9fff]{3,}", stem):
        raise ValueError("中文业务用例名称过于笼统，需说明业务对象和可验证结果")
    residual = re.sub(r"测试|用例|场景|接口|成功|的|test", "", stem).strip("_")
    if not re.search(r"[\u4e00-\u9fff]", residual):
        raise ValueError("中文业务用例名称过于笼统，需说明业务对象和可验证结果")
    name = f"test_{stem}"
    if not name.isidentifier():
        raise ValueError("中文业务名称无法作为 Python 用例名")
    return name


def _text(value):
    return " ".join(redact(value).split()) if isinstance(value, str) else ""


def _markdown(text):
    return re.sub(r"([\\`*_{}\[\]()#!|~])", r"\\\1", escape(text, quote=False))


def _bound_path(template, arguments):
    safe_route(template)
    bindings = arguments.get("path_params", {})
    if not isinstance(bindings, dict) or set(bindings) != set(PATH_PARAMETER.findall(template)):
        raise ValueError("请求未绑定全部 OpenAPI 路径参数")

    def encode(match):
        value = bindings[match[1]]
        if type(value) not in {str, int, float, bool} or str(value) in {"", ".", ".."} or "${" in str(value):
            raise ValueError("路径参数需要可静态编码的非空标量")
        return quote(str(value), safe="")

    return checked_path(PATH_PARAMETER.sub(encode, template))


def _literal(value, indent):
    return pformat(value, width=88 - indent, sort_dicts=False).replace("\n", "\n" + " " * indent)


def _script(case, name, service, method, path, arguments, assertions):
    lines = ["", "", f"@pytest.mark.case_id({case['id']!r})"]
    if case.get("requires_mock") is True:
        lines.append("@pytest.mark.requires_mock")
    if case.get("design_rule_ids"):
        rules = ", ".join(repr(rule) for rule in case["design_rule_ids"])
        lines.append(f"@pytest.mark.design_rule({rules})")
    lines.append(f"def {name}():")
    lines.extend(["    inputs = case_data()", '    args = inputs["business"]'])
    # 路径参数已在静态路径中编码，其余请求参数全部从同包 data.json 读取。
    keywords = [key for key in arguments if key != "path_params"]
    if keywords:
        lines.extend(["    response = request(", f"        {service!r}, {method!r}, {path!r},"])
        lines.extend(f'        {key}=args[{key!r}],' for key in keywords)
        lines.append("    )")
    else:
        lines.append(f"    response = request({service!r}, {method!r}, {path!r})")
    lines.append("    assert_case(response, [")
    lines.extend(f"        {_literal(item, 8)}," for item in assertions)
    lines.extend(["    ])", ""])
    return "\n".join(lines)


def _diagram(service, route, case_id, status, requires_mock):
    if any(char in route for char in ";<>`\r\n"):
        raise ValueError(f"用例 {case_id} 的路径含有无效的时序图字符")
    lines = ["sequenceDiagram", "    autonumber",
             "    " + participant_declaration("T", "Python 测试脚本", "actor"),
             f"    %% devflow: service S {service}",
             "    " + participant_declaration("S", wrap_label(service), "service"),
             "    activate T"]
    if requires_mock:
        lines.append("    %% devflow: requires_mock")
        lines.append("    Note right of T: 前置条件<br/>确认项目预置 Mock 已生效")
    lines.extend([f"    T->>S: {wrap_label(route)}", "    activate S",
                  "    S-->>T: 返回契约响应", "    deactivate S",
                  f"    Note right of T: 校验 HTTP {status}<br/>核对契约声明字段",
                  "    deactivate T"])
    diagram = ensure_sequence_layout("\n".join(lines))
    if errors := validate_sequence(diagram, {"T": "actor", "S": "service"}):
        raise ValueError(f"用例 {case_id} 的时序图无效：{'；'.join(errors)}")
    return [f"<!-- devflow: cases {case_id} -->", "```mermaid", diagram, "```", ""]


def _str_literal(text):
    escaped = []
    for char in text:
        if char == "'":
            escaped.append("\\'")
        elif char == "\\":
            escaped.append("\\\\")
        elif char == '"':
            escaped.append('\\"')
        elif char == "\n":
            escaped.append("\\n")
        elif char == "\r":
            escaped.append("\\r")
        elif char == "\t":
            escaped.append("\\t")
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\x{ord(char):02x}")
        else:
            escaped.append(char)
    return "'" + "".join(escaped) + "'"


def _fstring_text(text):
    """f-string 文本片段只转义字面部分，花括号交给 Python 插值。"""
    out = []
    for char in text:
        if char in "\\\"":
            out.append("\\" + char)
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif char == "{":
            out.append("{{")
        elif char == "}":
            out.append("}}")
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            out.append(f"\\x{ord(char):02x}")
        else:
            out.append(char)
    return "".join(out)


def _response_expression(variable, json_path):
    match = re.fullmatch(r"\$(?:\.[^.[\]\s]+|\[\d+\])*", json_path)
    if not match:
        raise ValueError("动态响应引用缺少有效 JSON 路径")
    expression = f"{variable}.json()"
    for token in re.findall(r"\.([^.[\]\s]+)|\[(\d+)\]", json_path[1:]):
        name, index = token
        expression += f"[{_str_literal(name) if name else index}]"
    return expression


def _py(value, variables):
    """把已审核请求数据渲染为可被静态分析器还原的受控表达式。"""
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            spec = value["$response"]
            return _response_expression(variables[spec["operation"]], spec["json_path"])
        if set(value) == {"$interpolate"}:
            parts = []
            for item in value["$interpolate"]:
                if isinstance(item, str):
                    parts.append(_fstring_text(item))
                else:
                    parts.append("{" + _py(item, variables) + "}")
            return 'f"' + "".join(parts) + '"'
        return "{" + ", ".join(f"{_str_literal(key)}: {_py(item, variables)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_py(item, variables) for item in value) + "]"
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return repr(value)
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            raise ValueError("请求含非有限数值")
        return repr(value)
    if isinstance(value, str):
        return _str_literal(value)
    raise ValueError("请求含有无法渲染的值")


def _step_variable(step_id):
    return "step_" + re.sub(r"\W", "_", step_id) + "_response"


def _mentions_response(value):
    if isinstance(value, dict):
        if "$response" in value or "$interpolate" in value:
            return True
        return any(_mentions_response(item) for item in value.values())
    if isinstance(value, list):
        return any(_mentions_response(item) for item in value)
    return False


def _write_path(step, variables):
    template = step["path"]
    parameters = PATH_PARAMETER.findall(template)
    if not parameters:
        return _str_literal(template)
    declared = step["request"].get("path_params", {})
    if any(isinstance(item, dict) for item in declared.values()):
        parts = PATH_PARAMETER.split(template)
        return _py({"$interpolate": [
            part if index % 2 == 0 else declared[part] for index, part in enumerate(parts)
        ]}, variables)
    return _str_literal(_bound_path(template, {"path_params": declared}))


def _write_call(step, indent, variables):
    prefix = " " * indent
    lines = [f"{prefix}with scenario_step({step['id']!r}):",
             f"{prefix}    {_step_variable(step['id'])} = request(",
             f"{prefix}        {step['service']!r}, {step['method']!r}, {_write_path(step, variables)},"]
    for key, value in step["request"].items():
        if key == "path_params":
            continue
        if _mentions_response(value):
            # 动态关联值整体写在脚本中，其余静态参数从同包 data.json 读取。
            lines.append(f"{prefix}        {key}={_py(value, variables)},")
        else:
            lines.append(f"{prefix}        {key}=args[{step['id']!r}][{key!r}],")
    lines.append(f"{prefix}    )")
    lines.append(f"{prefix}    assert_case({_step_variable(step['id'])}, [")
    lines.extend(f"{prefix}        {_literal(_render_assertion(item, variables), indent + 8)}," for item in step["assertions"])
    lines.append(f"{prefix}    ])")
    return lines


def _render_assertion(item, variables):
    if isinstance(item, dict) and any(isinstance(value, dict) and set(value) & {"$response", "$interpolate"} for value in item.values()):
        # 动态断言仅允许由渲染器转为脚本常量；当前编译阶段禁止动态预期。
        raise ValueError("业务断言不得由响应结果决定")
    return item


def _write_script(case, function, service, scenario):
    """渲染审核后的写入生命周期：写入前准备、写入与回查在 try 内，恢复在 finally 内。"""
    lines = ["", "", f"@pytest.mark.case_id({case['id']!r})"]
    if case.get("requires_mock") is True:
        lines.append("@pytest.mark.requires_mock")
    if case.get("design_rule_ids"):
        rules = ", ".join(repr(rule) for rule in case["design_rule_ids"])
        lines.append(f"@pytest.mark.design_rule({rules})")
    lines.append(f"def {function}():")
    lines.extend(["    inputs = case_data()", "    args = inputs"])
    steps = scenario["steps"]
    variables = {index: _step_variable(step["id"]) for index, step in enumerate(steps, 1)}
    prepared = [step for step in steps if step["phase"] == "prepare"]
    active = [step for step in steps if step["phase"] in {"business", "observe"}]
    restored = [step for step in steps if step["phase"] in {"cleanup", "verify"}]
    if [step["phase"] for step in steps] != ["prepare"] * len(prepared) + [step["phase"] for step in active] + ["cleanup", "verify"]:
        raise ValueError(f"写入场景步骤顺序无效：{case['id']}")
    for step in prepared:
        lines.extend(_write_call(step, 4, variables))
    lines.append("    try:")
    for step in active:
        lines.extend(_write_call(step, 8, variables))
    lines.append("    finally:")
    for step in restored:
        lines.extend(_write_call(step, 8, variables))
    return "\n".join(lines) + "\n"


def _write_diagram(service, scenario, case_id, requires_mock):
    lines = ["sequenceDiagram", "    autonumber",
             "    " + participant_declaration("T", "Python 测试脚本", "actor"),
             f"    %% devflow: service S {service}",
             "    " + participant_declaration("S", wrap_label(service), "service"),
             "    activate T"]
    if requires_mock:
        lines.append("    %% devflow: requires_mock")
        lines.append("    Note right of T: 前置条件<br/>确认项目预置 Mock 已生效")
    for step in scenario["steps"]:
        route = f"{step['method']} {step['path']}"
        if any(char in route for char in ";<>`\r\n"):
            raise ValueError(f"用例 {case_id} 的路径含有无效的时序图字符")
        status = step["assertions"][0]["status"]
        lines.extend([f"    %% devflow: step {step['id']}",
                      f"    T->>S: {wrap_label(route)}", "    activate S",
                      "    S-->>T: 返回业务响应", "    deactivate S",
                      f"    Note right of T: HTTP {status}<br/>核对业务结果"])
    lines.append("    deactivate T")
    diagram = ensure_sequence_layout("\n".join(lines))
    if errors := validate_sequence(diagram, {"T": "actor", "S": "service"}):
        raise ValueError(f"用例 {case_id} 的时序图无效：{'；'.join(errors)}")
    return [f"<!-- devflow: cases {case_id} -->", "```mermaid", diagram, "```", ""]


def render_package(service, module, metadata, endpoints, cases) -> dict[str, bytes]:
    """返回相对于 QA 根的资产，并回填已渲染用例的 Python 定位。"""
    package_id(service)
    package_id(module)
    endpoint_rows = endpoints.values() if isinstance(endpoints, dict) else endpoints
    by_endpoint = {endpoint["id"]: endpoint for endpoint in endpoint_rows}
    directory = f"api/{service}/{module}"
    scripts, bindings = {}, {}
    data = {}
    functions, index, sections = set(), [], []
    render_scenarios = {}
    for case in sorted(cases, key=lambda item: item["id"]):
        if case.get("status", "runnable") != "runnable" or case.get("review_required") or case.get("manual_confirmation"):
            continue
        case_id = case["id"]
        if not _ID.fullmatch(case_id) or case_id in bindings:
            raise ValueError(f"用例 ID 无效或重复 {case_id!r}")
        endpoint = by_endpoint[case["endpoint_id"]]
        requires_mock = case.get("requires_mock") is True
        role = endpoint.get("mock_role")
        if (role in {"excluded", "test_support"} or role == "requires_mock" and not requires_mock
                or case.get("mock_controls") or case.get("data_controls")):
            raise ValueError(f"用例 {case_id} 需要审核依赖、准备或恢复步骤")

        scenario = case.get("scenario")
        if scenario is not None and scenario not in API_CONTRACT_SCENARIOS:
            raise ValueError(f"用例 {case_id} 不是 API 契约层用例：{scenario}")
        if case.get("write_scenario") is not None:
            if "compiled_request" in case or "compiled_assertions" in case:
                raise ValueError(f"用例 {case_id} 的写入场景不得混用单步编译字段")
            write_scenario = case["write_scenario"]
            primary = next(step for step in write_scenario["steps"] if step["phase"] == "business")
            arguments, assertions = primary["request"], primary["assertions"]
        else:
            if "compiled_request" not in case or "compiled_assertions" not in case:
                raise ValueError(f"用例 {case_id} 需先完成 API 契约编译")
            write_scenario = None
            arguments, assertions = json.loads(json.dumps(
                [case["compiled_request"], case["compiled_assertions"]], ensure_ascii=False, allow_nan=False))
        _data_strings({"request": arguments, "expected": assertions})
        if arguments.keys() - {"headers", "params", "path_params", "omit_headers", "signing", "json", "data", "files"}:
            raise ValueError(f"用例 {case_id} 包含无法绑定的请求参数")
        if write_scenario is not None:
            # DELETE 的成功响应可以没有响应体，由写后业务回查提供非状态断言。
            if not isinstance(assertions, list) or not assertions:
                raise ValueError(f"用例 {case_id} 缺少 HTTP 状态断言")
            for step in write_scenario["steps"]:
                checks = step["assertions"]
                if (not isinstance(checks, list) or not checks or not all(isinstance(item, dict) for item in checks)
                        or set(checks[0]) != {"status"} or type(checks[0]["status"]) is not int
                        or not 100 <= checks[0]["status"] <= 599):
                    raise ValueError(f"用例 {case_id} 的步骤断言缺少 HTTP 状态")
                if step["phase"] in {"observe", "verify"} and not any("status" not in item for item in checks[1:]):
                    raise ValueError(f"用例 {case_id} 的写入后回查或恢复校验缺少业务结果断言")
                if step["phase"] == "business" and step["method"] != "DELETE" and not any("status" not in item for item in checks[1:]):
                    raise ValueError(f"用例 {case_id} 的写入缺少业务结果断言")
        elif (not isinstance(assertions, list) or not assertions or not all(isinstance(item, dict) for item in assertions)
                or set(assertions[0]) != {"status"} or type(assertions[0]["status"]) is not int
                or not 100 <= assertions[0]["status"] <= 599):
            raise ValueError(f"用例 {case_id} 缺少 HTTP 状态断言")
        elif not any(set(item) - {"status"} for item in assertions[1:]) and 200 <= assertions[0]["status"] < 300:
            raise ValueError(f"用例 {case_id} 缺少成功响应的契约断言")
        status = assertions[0]["status"]
        declared = {str(code) for code in endpoint.get("responses", {})}
        if str(status) not in declared:
            raise ValueError(f"用例 {case_id} 的预期 HTTP {status} 未在协议中声明")
        method, template = endpoint["method"], endpoint["path"]
        if method not in METHODS:
            raise ValueError(f"用例 {case_id} 使用未支持的 HTTP 方法")
        bound_path = _bound_path(template, arguments) if write_scenario is None else ""

        title = _text(case.get("title"))
        if not title or not _has_chinese(title):
            raise ValueError(f"用例 {case_id} 缺少中文业务名称，拒绝生成纯英文用例")
        behavior = _text(endpoint.get("summary"))
        if not _has_chinese(behavior):
            behavior = title
        script = _test_name(behavior) + ".py"
        function = _test_name(title)
        if (script, function) in functions:
            raise ValueError(f"用例 {case_id} 的场景名重复，请按业务条件或结果区分")
        functions.add((script, function))
        file = f"{directory}/{script}"
        if write_scenario is not None:
            scripts.setdefault(file, [_HEADER + "from toolkit.python_api_test_generator.runtime import scenario_step\n"]
                              ).append(_write_script(case, function, service, write_scenario))
            data[case_id] = write_scenario["data"]
        else:
            scripts.setdefault(file, [_HEADER]).append(_script(case, function, service, method, bound_path, arguments, assertions))
            data[case_id] = {"business": arguments}
        bindings[case_id] = (case, {"file": file, "function": function})

        route, status = f"{method} {template}", assertions[0]["status"]
        fields = list(dict.fromkeys(_text(item.get("path") or item.get("target") or item.get("kind"))
                                    for item in assertions[1:]))
        checks = "、".join(_markdown(item) for item in fields if item)
        heading = _markdown(title)
        index.append(f"| [{heading}](#case-{case_id}) | [{script}]({script}) · `{function}` | `{case_id}` |")
        sections.extend([f'<a id="case-{case_id}"></a>', "", f"## {heading}", "", f"**用例 ID** `{case_id}`", ""])
        if description := _text(case.get("description")):
            sections.extend([_markdown(description), ""])
        if requires_mock:
            sections.extend(["前置条件为项目预置 Mock 生效，执行前须核对状态证据。", ""])
        if write_scenario is not None:
            steps = " → ".join(f"`{_markdown(step['id'])}`（{step['method']} {step['path']}）" for step in write_scenario["steps"])
            sections.extend([f"写入生命周期：{steps}。", "",
                             "业务回查与恢复回查分开记录：写入后先在清理前回查同一对象的业务结果；"
                             "业务断言失败时仍执行 finally 中的清理和恢复校验，恢复失败单独报告。", ""])
            sections.extend(_write_diagram(service, write_scenario, case_id, requires_mock))
        else:
            sections.extend([f"请求 `{route}`。验证 HTTP {status}，并核对{checks or '响应内容'}的契约预期。", ""])
            sections.extend(_diagram(service, route, case_id, status, requires_mock))

    if not scripts:
        return {}
    title = _markdown(_text(metadata.get("name")) or module)
    document = [f"# {title}", "", "| API 契约用例 | 测试脚本和方法 | 用例 ID |", "| --- | --- | --- |",
                *index, "", *sections]
    artifacts = {file: "".join(lines).encode("utf-8") for file, lines in scripts.items()}
    artifacts[f"{directory}/{module}.md"] = "\n".join(document).encode("utf-8")
    artifacts[f"{directory}/data.json"] = (
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")
    for case, binding in bindings.values():
        case["python"] = binding
    return artifacts
