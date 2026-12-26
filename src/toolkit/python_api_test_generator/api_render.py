"""把已核对的接口契约转换为受控 Python 请求和断言。"""

from __future__ import annotations

import json
import keyword
import re
import unicodedata
from collections import Counter
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

import yaml

from . import fixtures as fixture_source
from .parse_openapi import _response_evidence, endpoint_business_action, header_environment_name, request_body_schema
from ..core.lifeline import lifeline_boundary_problems, message_resource_problems
from ..core.redaction import SENSITIVE_KEY, redact
from ..core.sequence import ensure_sequence_layout, participant_declaration, validate_sequence, wrap_label

WINDOWS_NAMES = {"aux", "con", "nul", "prn", *(f"{stem}{number}" for stem in ("com", "lpt") for number in range(10))}
FILENAME_PUNCTUATION = str.maketrans({char: chr(ord(char) + 0xFEE0) for char in '<>:"/\\|?*'})
VARIABLE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
PATH_PARAMETER = re.compile(r"\{([^{}]+)\}")
ASSERTION_OPERATORS = {
    "equals", "eq", "exists", "type", "items", "item_type", "nullable", "is_null",
}
ASSERTION_TARGETS = {"json", "header", "headers", "response.header", "response.headers", "text", "body_text", "raw", "xml", "response.body"}
ASSERTION_TYPES = {"array", "object", "string", "number", "integer", "boolean"}
GENERATED = "# 由 devflow 生成。\n"


def package_id(value):
    rendered = str(value).replace("-", "_")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", rendered) or keyword.iskeyword(rendered) or rendered in WINDOWS_NAMES:
        raise ValueError(f"不可作为 Python 包名的标识 {value!r}")
    return rendered


def _snake(value):
    value = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", value)
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def operation_name(endpoint):
    raw = str(endpoint.get("operation_id") or f"{endpoint['method']}_{endpoint['path']}")
    name = _snake(raw)
    if not name or not name[0].isalpha() or keyword.iskeyword(name) or name in WINDOWS_NAMES | {"request", "quote", "raise"}:
        name = f"operation_{name or _snake(endpoint['id'])}"
    return name


def facade_operations(grouped):
    names = {item["id"]: operation_name(item) for endpoints in grouped.values() for item in endpoints}
    collisions = Counter(names.values())
    result = {item["id"]: (name if collisions[name] == 1 else f"{module}_{name}")
              for module, endpoints in grouped.items() for item in endpoints
              for name in [names[item["id"]]]}
    duplicated = {name for name, count in Counter(result.values()).items() if count > 1}
    if duplicated:
        details = [f"{module}/{item['id']}" for module, endpoints in grouped.items() for item in endpoints
                   if result[item["id"]] in duplicated]
        raise ValueError(f"服务共享操作名冲突 {sorted(duplicated)}：{details}")
    return result


def endpoint_assets(service, module, endpoint):
    summary = endpoint.get("summary") or operation_name(endpoint)
    business = endpoint_business_action(endpoint).replace("\\|", "|") if endpoint.get("summary") else summary
    normalized = unicodedata.normalize("NFC", business).translate(FILENAME_PUNCTUATION)
    decoded = unquote(summary) if isinstance(summary, str) else ""
    if (not isinstance(summary, str) or re.search(r'[`\x00-\x1f\x7f]', decoded)
            or decoded.lstrip().startswith(("/", "\\")) or re.match(r"^\s*[A-Za-z]:[/\\]", decoded)
            or re.search(r"(?:^|[/\\])\.{1,2}(?:$|[/\\])", decoded)
            or not business or business[:1] in {".", "#"} or business.endswith((".", " "))
            or len(normalized.encode("utf-8")) > 200
            or business.split(".")[0].rstrip().casefold() in WINDOWS_NAMES | {"conin$", "conout$"}
            or redact(summary) != summary or redact(business) != business):
        raise ValueError(f"接口 {endpoint['id']} 的业务名称缺失或不能作为文件名")
    directory = f"api/{service}/{module}"
    return {"test_file": f"{directory}/test_{operation_name(endpoint)}.py",
            "data_file": f"{directory}/{normalized}-业务数据.json",
            "diagram_file": f"{directory}/{normalized}-接口测试时序图.md"}


def case_function(case_id):
    return "test_" + _snake(case_id)


def safe_route(route):
    url = urlsplit(route)
    decoded = unquote(route)
    if (not route.startswith("/") or route.startswith("//") or route != url.path or
            any(c in decoded for c in "\\\r\n\x00") or decoded.startswith("//") or
            any(segment in {".", ".."} for segment in decoded.split("/")) or
            "{" in PATH_PARAMETER.sub("", route) or "}" in PATH_PARAMETER.sub("", route)):
        raise ValueError(f"OpenAPI 路径无法安全绑定 {route!r}")


def _runtime_values(value):
    if isinstance(value, str):
        value = VARIABLE.sub(lambda match: "${" + match[1] + "}", value)
        if "{{" in value or "}}" in value:
            raise ValueError("请求含有无法识别的旧变量表示")
        return value
    if isinstance(value, list):
        return [_runtime_values(item) for item in value]
    if isinstance(value, dict):
        return {key: _runtime_values(item) for key, item in value.items()}
    return value


def _fixture(value, case, endpoint, service, module, artifacts):
    workspace = "data_file" in endpoint["python"]
    prefix = f"api/{service}/{module}/data/" if workspace else "fixtures/"
    if isinstance(value, str) and value.startswith(prefix):
        path = PurePosixPath(value)
        if ".." in path.parts or "\\" in value or ":" in value or path.as_posix() != value or value == prefix:
            raise ValueError("上传样本路径超出已登记的模块数据目录")
        case.setdefault("fixture_paths", []).append(value)
        return value
    match = VARIABLE.fullmatch(value) if isinstance(value, str) else None
    schema = fixture_source._binary_schema(endpoint)
    if not match or schema is None:
        raise ValueError("上传文件需要 OpenAPI 的二进制字段及已登记 fixture")
    candidates = ("legal", "empty", "header-only", "missing-column", "invalid-content", "invalid-extension", "invalid-mime", "oversized")
    kind = next((item for item in candidates if fixture_source._fixture_variable(endpoint["id"], item) == match[1]), None)
    if not kind:
        raise ValueError("上传 fixture 没有可核实的生成规则")
    extensions = [str(item).lower().lstrip(".") for item in schema.get("x-allowed-extensions", [])]
    excel = bool({"xlsx", "xls"}.intersection(extensions)) or "x-excel-template" in schema
    extension = "txt" if kind == "invalid-extension" else "xlsx" if excel else (extensions or ["bin"])[0]
    if not re.fullmatch(r"[a-z0-9]{1,12}", extension):
        raise ValueError("OpenAPI 上传文件的扩展名不安全")
    columns = [str(item) for item in schema.get("x-template-columns", ["id", "name"])] or ["id"]
    payload = fixture_source._fixture_bytes(kind, excel, columns)
    if kind == "oversized":
        size = int(schema.get("x-max-size", schema.get("maxLength", 4096))) + 1
        if not 0 < size <= 16 * 1024 * 1024:
            raise ValueError("超限 fixture 超出离线生成预算")
        payload = payload.ljust(size, b"\x00")
    directory = prefix if workspace else f"fixtures/generated/{service}/{module}/"
    path = f"{directory}{operation_name(endpoint)}/{kind}.{extension}"
    artifacts[path] = payload
    case.setdefault("fixture_paths", []).append(path)
    return path


def _request(case, endpoint, service, module, artifacts):
    raw = case.get("request")
    if not isinstance(raw, dict):
        raise ValueError("请求必须是映射")
    allowed = {"headers", "query", "path_parameters", "omit_common_headers", "body", "body_type", "path", "signing"}
    if raw.keys() - allowed:
        raise ValueError(f"未支持的请求字段 {', '.join(sorted(raw.keys() - allowed))}")
    if raw.get("path") not in {None, endpoint["path"]}:
        raise ValueError("请求改写了 OpenAPI 路由，需显式绑定操作")
    arguments = {}
    for source, target in (("headers", "headers"), ("query", "params"), ("path_parameters", "path_params"), ("omit_common_headers", "omit_headers"), ("signing", "signing")):
        if source in raw:
            arguments[target] = _runtime_values(raw[source])
    headers = arguments.setdefault("headers", {})
    path_parameters = arguments.get("path_params", {})
    query = arguments.get("params", {})
    omit = arguments.get("omit_headers", [])
    if not all(isinstance(item, dict) for item in (headers, path_parameters, query)) or not isinstance(omit, list) or not all(isinstance(item, str) for item in omit):
        raise ValueError("请求参数、Header 或省略头结构无效")
    if set(path_parameters) != set(PATH_PARAMETER.findall(endpoint["path"])):
        raise ValueError("请求未绑定全部 OpenAPI 路径参数")
    if any(isinstance(value, (dict, list, tuple)) or (isinstance(value, str) and "${" in value) for value in path_parameters.values()):
        raise ValueError("路径参数需要可静态编码的标量")
    if any(isinstance(value, dict) for value in query.values()):
        raise ValueError("对象查询参数缺少已核实的序列化")
    for key, value in headers.items():
        if SENSITIVE_KEY.search(key) and isinstance(value, str) and value and "${" not in value and value != "Bearer __INVALID_TOKEN__":
            raise ValueError(f"敏感 Header {key} 需要运行时变量")
    present = {name.casefold() for name in (*headers, *omit)}
    for parameter in endpoint.get("parameters", []):
        name = parameter.get("name", "")
        if parameter.get("in") == "header" and parameter.get("required") is True and name.casefold() not in present:
            if name.casefold() not in {"authorization", "cookie"}:
                headers[name] = "${" + header_environment_name(name) + "}"
    if not headers:
        arguments.pop("headers", None)
    if "body" in raw:
        body = raw["body"]
        declared_mime, _ = request_body_schema(endpoint)
        mime = str(raw.get("body_type") or declared_mime or "application/json")
        if "multipart/form-data" in mime.lower():
            if not isinstance(body, dict):
                raise ValueError("multipart 请求需要字段映射")
            fields, files = {}, {}
            for name, value in body.items():
                if isinstance(value, dict) and set(value) == {"file"}:
                    files[name] = _fixture(value["file"], case, endpoint, service, module, artifacts)
                elif isinstance(value, (dict, list)):
                    raise ValueError("multipart 复合字段缺少已核实的序列化")
                else:
                    fields[name] = _runtime_values(value)
            arguments["data"] = fields
            arguments["files"] = files
        elif "json" in mime.lower():
            arguments["json"] = _runtime_values(body)
            if mime.lower() != "application/json" and "content-type" not in present:
                arguments.setdefault("headers", {})["Content-Type"] = mime
        elif "application/x-www-form-urlencoded" in mime.lower() and isinstance(body, dict):
            arguments["data"] = _runtime_values(body)
        elif isinstance(body, str):
            arguments["data"] = _runtime_values(body)
            if "content-type" not in present:
                arguments.setdefault("headers", {})["Content-Type"] = mime
        elif mime.lower() != str(declared_mime).lower() and "json" in str(declared_mime).lower():
            arguments["json"] = _runtime_values(body)
            arguments.setdefault("headers", {})["Content-Type"] = mime
        else:
            raise ValueError(f"无法安全序列化 {mime} 请求体")
    # JSON 编码校验同时拒绝 YAML 中的日期对象等无法安全嵌入脚本的值。
    return json.loads(json.dumps(arguments, ensure_ascii=False, allow_nan=False))


def _assertions(case, endpoint):
    expected = case.get("expected", {})
    status = expected.get("http_status")
    if type(status) is not int or str(status) not in {str(code) for code in endpoint["responses"]}:
        raise ValueError("预期 HTTP 状态缺少 OpenAPI 响应绑定")
    assertions = list(case.get("assertions") or [])
    if "business_code" in expected:
        path = expected.get("business_code_path", "$.code")
        code = expected["business_code"]
        if not any(item.get("path") == path and item.get("equals", item.get("eq", object())) == code for item in assertions):
            schema, example = _response_evidence(endpoint, status)
            path_fields = path.removeprefix("$.").split(".")
            for field in path_fields:
                props = schema.get("properties", {}) if isinstance(schema, dict) else {}
                schema = props.get(field) if isinstance(props, dict) else None
                example = example.get(field) if isinstance(example, dict) else None
            if schema is None and example is None:
                raise ValueError(f"OpenAPI 未声明业务码 {code!r} 的响应字段 {path}")
            if any(item.get("path") == path and ({"equals", "eq"} & item.keys()) for item in assertions):
                raise ValueError(f"业务码与 {path} 的分支断言冲突")
            assertions.append({"path": path, "equals": code})
    if not assertions and 200 <= status < 300:
        raise ValueError("成功用例仅检查 HTTP 状态不能区分业务分支")
    for item in assertions:
        if not isinstance(item, dict) or not (item.keys() & ASSERTION_OPERATORS) or item.keys() - (ASSERTION_OPERATORS | {"path", "target", "kind"}):
            raise ValueError("断言含有未支持或不可执行的结构")
        target = item.get("target", item.get("kind", "json"))
        path = item.get("path", "$")
        if target not in ASSERTION_TARGETS or not isinstance(path, str):
            raise ValueError("断言的目标不可静态绑定")
        if target == "json" and not re.fullmatch(r"\$(?:\.[^.[\]\s]+|\[\d+\])*", path):
            raise ValueError(f"未支持的 JSON 路径 {path!r}")
        if "type" in item and item["type"] not in ASSERTION_TYPES:
            raise ValueError("断言引用未知的响应类型")
        if "items" in item and (not isinstance(item["items"], dict) or set(item["items"]) != {"type"} or item["items"]["type"] not in ASSERTION_TYPES):
            raise ValueError("数组成员断言缺少受支持的类型")
        if "item_type" in item and item["item_type"] not in ASSERTION_TYPES:
            raise ValueError("数组成员断言引用未知的类型")
    payload = [{"status": status}, *assertions]
    return json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def render_api(service, endpoints):
    parts = [GENERATED, "from urllib.parse import quote\n", "from toolkit.python_api_test_generator.runtime import JSON_UNSET, request\n"]
    for endpoint in endpoints:
        if endpoint.get("mock_role") == "excluded":
            continue
        route = endpoint["path"]
        fields = PATH_PARAMETER.findall(route)
        path_lines = []
        if fields:
            path_lines.append("    values = path_params or {}\n")
            path_lines.append(f"    if set(values) != set({tuple(sorted(set(fields)))!r}):\n")
            path_lines.append("        raise ValueError('路径参数与 OpenAPI 不匹配')\n")
            path_lines.append("    for name, value in values.items():\n")
            path_lines.append("        if value is None or str(value) in {'', '.', '..'}:\n")
            path_lines.append("            raise ValueError('路径参数为空或超出接口路径')\n")
            path_lines.append("        path = path.replace('{' + name + '}', quote(str(value), safe=''))\n")
        else:
            path_lines.extend(["    if path_params:\n", "        raise ValueError('该接口没有路径参数')\n"])
        parts.extend([
            f"\n\ndef {endpoint['python']['function']}(*, client=None, path_params=None, params=None, headers=None,\n",
            "        omit_headers=None, json=JSON_UNSET, data=None, files=None, signing=None):\n",
            f"    path = {route!r}\n", *path_lines,
            "    sender = request if client is None else (client if callable(client) else client.request)\n",
            f"    return sender({service!r}, {endpoint['method']!r}, path, params=params, headers=headers,\n",
            "                  omit_headers=omit_headers, json=json, data=data, files=files, signing=signing)\n",
        ])
    return "".join(parts)


def _data_strings(value, key=""):
    if isinstance(value, dict):
        for name, item in value.items():
            _data_strings(item, name)
    elif isinstance(value, list):
        for item in value:
            _data_strings(item, key)
    elif isinstance(value, str):
        if "${" in re.sub(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", "", value):
            raise ValueError("业务数据包含无效的环境变量引用")
        permitted = re.fullmatch(r"(?:(?:Bearer|Basic) )?\$\{[A-Za-z_][A-Za-z0-9_]*\}", value, re.I)
        negative_auth = key.casefold() == "authorization" and value == "Bearer __INVALID_TOKEN__"
        if not (permitted or negative_auth) and (redact(value) != value or SENSITIVE_KEY.search(key)):
            raise ValueError("业务数据的敏感值必须使用环境变量引用")
    elif value is not None and SENSITIVE_KEY.search(key):
        raise ValueError("业务数据的敏感值必须使用环境变量引用")


def compile_case_data(case, endpoint, service, module, artifacts):
    return {"request": _request(case, endpoint, service, module, artifacts), "expected": _assertions(case, endpoint)}


def render_case(case, endpoint, service, module, artifacts, business_data=None):
    data = compile_case_data(case, endpoint, service, module, artifacts)
    beginning = f"\n\n@pytest.mark.case_id({case['id']!r})\ndef {case['python']['function']}():\n"
    operation = endpoint["python"]["function"]
    if business_data is not None:
        _data_strings(data)
        case["data"] = {"file": endpoint["python"]["data_file"], "key": case["id"]}
        business_data[case['id']] = data
        return (beginning + f"    from qa.api.{service}.api import {operation} as invoke\n\n"
                f"    data = case_data({case['id']!r})\n"
                "    response = invoke(**data['request'])\n"
                "    assert_case(response, data['expected'])\n")
    case["runtime_arguments"] = data["request"]
    case["runtime_assertions"] = data["expected"]
    return (beginning + f"    response = {operation}(**{data['request']!r})\n"
            f"    assert_case(response, {data['expected']!r})\n")


def test_header(service, module, operation, *, workspace=False):
    if workspace:
        return (GENERATED + "import pytest\n"
                "from toolkit.python_api_test_generator.launchers import run_script\n"
                "from toolkit.python_api_test_generator.runtime import assert_case, case_data\n")
    return (GENERATED + "import pytest\n"
            "from toolkit.python_api_test_generator.runtime import assert_case\n"
            f"from services.{service}.{module}.api import {operation}\n")


def test_footer(service, module):
    return f'\n\nif __name__ == "__main__":\n    raise SystemExit(run_script(__file__, "api", "{service}", "{module}"))\n'


def load_diagram_data_sources(qa_root):
    """只读环境中的静态数据源登记，用于生命线边界与资源消息；不解析凭据、不连接。"""
    root = PurePosixPath(str(qa_root).replace("\\", "/"))
    common_path = root / "conf" / "config.yaml"
    if not common_path.is_file():
        return None
    try:
        common = yaml.safe_load(common_path.read_text(encoding="utf-8")) or {}
        environment = common.get("active_environment")
        if not isinstance(environment, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", environment):
            return None
        env_path = root / "env" / f"{environment}.yaml"
        if not env_path.is_file():
            return None
        document = yaml.safe_load(env_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return None
    sources = document.get("data_sources")
    return sources if isinstance(sources, dict) else None


def _diagram_boundary(source_name, source, role):
    """返回边界身份和可读标签；只使用不含凭据的静态登记字段。"""
    driver = source.get("driver")
    identity = source.get("boundary")
    if not isinstance(identity, str) or not identity.strip():
        if driver in {"mysql", "sqlite"}:
            target = source.get("database") if driver == "mysql" else source.get("path")
            if driver == "mysql" and isinstance(target, str) and target.strip():
                host = source.get("host")
                identity = (f"mysql:{host}:{source.get('port', 3306)}/{target}"
                            if isinstance(host, str) and host.strip() else None)
            else:
                identity = f"{driver}:{target}" if isinstance(target, str) and target.strip() else None
        elif driver == "redis":
            host = source.get("host")
            identity = f"redis:{host}:{source.get('port', 6379)}/{source.get('db', 0)}" if isinstance(host, str) and host.strip() else None
        elif driver == "elasticsearch":
            urls = source.get("urls")
            identity = f"elasticsearch:{urls[0]}" if isinstance(urls, list) and urls and isinstance(urls[0], str) else None
        elif driver == "kafka":
            identity = f"kafka:{source.get('bootstrap_servers')}" if isinstance(source.get("bootstrap_servers"), str) else None
    if not isinstance(identity, str) or not identity.strip():
        raise ValueError(f"数据源 {source_name} 缺少可证据化的边界身份")
    # URL 或连接串可能带凭据；边界身份绝不写入 userinfo。
    if "://" in identity:
        parts = urlsplit(identity)
        if parts.username or parts.password:
            raise ValueError(f"数据源 {source_name} 的边界身份不得包含凭据")
    label = source.get("label")
    if not isinstance(label, str) or not label.strip():
        label = source_name
    return identity, label, role


def _diagram_resource_id(driver, resource, source=None):
    if driver in {"mysql", "sqlite"}:
        value = resource.get("table")
    elif driver == "elasticsearch":
        value = resource.get("index")
    elif driver == "kafka":
        value = resource.get("topic")
    elif driver == "redis":
        value = resource.get("key_template") or (source or {}).get("key_template")
    else:
        value = None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{driver or '数据源'} 资源缺少具体资源标识")
    return value


def _diagram_caption(resource_id, description, action):
    """把资源标识、描述与动作放在同一条消息上；资源标识和描述作为不可拆语义单元。"""
    head = f"{resource_id}（{description}）" if not resource_id.endswith("）") else resource_id
    if any(token in head for token in (";", "`", "<", ">", "\r", "\n")):
        head = head.replace(";", "；").replace("`", "＇").replace("<", "＜").replace(">", "＞").replace("\r", " ").replace("\n", " ")
    caption = f"{head}<br/>{action}"
    if ";" in caption or any(token in caption.replace("<br/>", "") for token in "`<>"):
        raise ValueError("资源消息含有无效的时序图字符")
    return wrap_label(caption, width=32)


def render_endpoint_diagram(service, endpoint, cases, *, data_sources=None):
    title = PurePosixPath(endpoint["python"]["diagram_file"]).stem
    lines = ["sequenceDiagram", "    autonumber",
             "    " + participant_declaration("T", "Python 测试脚本", "actor"),
             "    " + participant_declaration("S", wrap_label(service), "service"),
             "    activate T"]

    def route_label(method, path):
        label = wrap_label(f"{method} {path}")
        if ";" in label or any(char in label.replace("<br/>", "") for char in "<>`\r\n"):
            raise ValueError(f"接口 {endpoint['id']} 路径含有无效的时序图字符")
        return label

    route = route_label(endpoint["method"], endpoint["path"])
    roles = {"T": "actor", "S": "service"}
    boundaries = {"T": ("test-initiator", "actor"), "S": (service, "service")}
    resources = {}
    boundary_messages = []
    resource_messages = []

    def resource_steps(rows):
        return tuple((row["source"], row["resource"]) for row in rows)

    paths = set()
    for case in cases:
        controls = case.get("data_controls", {})
        mocks = tuple(tuple((row[phase]["method"], row[phase]["path"])
                            for phase in ("inspect", "inject", "cleanup", "verify")) for row in case.get("mock_controls", []))
        paths.add((resource_steps(controls.get("prepare", [])), resource_steps(controls.get("assert", [])), bool(case.get("fixture_paths")), mocks))
    referenced = sorted({item for prepare, observe, _, _ in paths for item in (*prepare, *observe)})
    if referenced and not isinstance(data_sources, dict):
        raise ValueError("接口时序图含数据控制，但环境未登记 data_sources，不能推断数据库或中间件边界")
    for source_name, resource_name in referenced:
        source = (data_sources or {}).get(source_name)
        if not isinstance(source, dict):
            raise ValueError(f"接口时序图的数据源 {source_name} 未在环境登记")
        driver = source.get("driver")
        if driver in {"mysql", "sqlite", "elasticsearch"}:
            role = "database"
        elif driver in {"redis", "kafka"}:
            role = "middleware"
        else:
            raise ValueError(f"数据源 {source_name} 的驱动无法映射到允许的交互边界")
        registered = source.get("resources")
        resource = registered.get(resource_name) if isinstance(registered, dict) else None
        if not isinstance(resource, dict):
            raise ValueError(f"数据源 {source_name} 未登记资源 {resource_name}")
        description = resource.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ValueError(f"数据源 {source_name}/{resource_name} 缺少可读资源描述，不能生成资源消息")
        resource_id = _diagram_resource_id(driver, resource, source)
        identity, label, role = _diagram_boundary(source_name, source, role)
        key = (identity, role)
        if key not in resources:
            alias = f"B{len(resources) + 1}"
            resources[key] = alias
            roles[alias] = role
            boundaries[alias] = (identity, role)
            lines.append("    " + participant_declaration(alias, wrap_label(label), role))
        resource_messages.append((source_name, resource_name, resource_id, description))

    def resource_message(source_name, resource_name, action, reply, indent):
        source = data_sources[source_name]
        driver = source.get("driver")
        role = "database" if driver in {"mysql", "sqlite", "elasticsearch"} else "middleware"
        identity, _, _ = _diagram_boundary(source_name, source, role)
        alias = resources[(identity, role)]
        registered = source["resources"][resource_name]
        resource_id = _diagram_resource_id(driver, registered, source)
        description = registered["description"]
        message = _diagram_caption(resource_id, description, action)
        lines.extend((f"{indent}T->>+{alias}: {message}", f"{indent}{alias}-->>-T: {reply}"))
        boundary_messages.append({"sender": "T", "receiver": alias, "sender_role": "actor", "receiver_role": role,
                                  "sender_resource": None,
                                  "receiver_resource": {"resource_id": resource_id, "description": description,
                                                        "action": action, "evidence_ids": ("source-config",)},
                                  "resource_required": True})

    def mock_step(operation, message, reply, indent):
        lines.extend((f"{indent}T->>+S: {message}<br/>{route_label(*operation)}", f"{indent}S-->>-T: {reply}"))

    if not paths:
        lines.append("    opt 待用例审核")
    for index, (prepare, observe, upload, mocks) in enumerate(sorted(paths) or [((), (), False, ())], 1):
        scoped = len(paths) != 1
        if len(paths) > 1:
            label = "凭样本状态执行" if prepare else "校验数据库状态" if observe else "上传样本" if upload else "直接调用"
            lines.append(f"    {'alt' if index == 1 else 'else'} {label} {index}")
        indent = "        " if scoped else "    "
        for resource in prepare:
            resource_message(*resource, "准备本次测试数据", "返回准备结果", indent)
        for inspect, inject, _, _ in mocks:
            mock_step(inspect, "检查 Mock 资源", "返回注入状态", indent)
            lines.append(f"{indent}opt 资源空闲")
            mock_step(inject, "注入本次 Mock", "返回注入结果", indent + "    ")
            lines.append(f"{indent}end")
        if mocks:
            lines.append(f"{indent}opt 注入成功")
            indent += "    "
        if upload:
            lines.append(f"{indent}Note right of T: 读取本地上传样本")
        lines.extend((f"{indent}T->>+S: {route}", f"{indent}S-->>-T: 返回 HTTP 响应"))
        if paths:
            lines.append(f"{indent}Note right of T: 校验 HTTP 状态和业务断言")
        for resource in observe:
            resource_message(*resource, "查询待校验数据", "返回数据供断言", indent)
        if mocks:
            indent = indent[:-4]
            lines.append(f"{indent}end")
            for inspect, _, cleanup, verify in reversed(mocks):
                lines.append(f"{indent}opt 待恢复本次注入")
                mock_step(inspect, "复核 Mock 归属", "返回注入状态", indent + "    ")
                lines.append(f"{indent}    opt 属于本次注入")
                mock_step(cleanup, "清理本次 Mock", "返回清理结果", indent + "        ")
                lines.append(f"{indent}    end")
                mock_step(verify, "验证 Mock 恢复", "返回残留状态", indent + "    ")
                lines.append(f"{indent}end")
        for resource in reversed(prepare):
            resource_message(*resource, "退出时清理本次数据", "返回清理结果", indent)
    if len(paths) != 1:
        lines.append("    end")
    lines.append("    deactivate T")
    diagram = ensure_sequence_layout("\n".join(lines))
    boundary_problems = lifeline_boundary_problems(
        [{"alias": alias, "role": role, "identity": identity, "evidence_ids": ("source-config",)}
         for alias, (identity, role) in boundaries.items()])
    resource_problems = []
    for message in boundary_messages:
        resource_problems.extend(message_resource_problems(message["receiver_role"], message["receiver_resource"]))
    if errors := [*boundary_problems, *resource_problems, *validate_sequence(diagram, roles)]:
        raise ValueError(f"接口 {endpoint['id']} 的时序图无效：{'；'.join(errors)}")
    return f"# {title}\n\n```mermaid\n{diagram}\n```\n"
