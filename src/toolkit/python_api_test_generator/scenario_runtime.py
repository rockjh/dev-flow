"""将场景数据、步骤关联和断言绑定到共享执行上下文。"""

from __future__ import annotations

import re
from uuid import uuid4


def run_key(namespace: str) -> str:
    return f"{namespace}-{uuid4().hex}"


def field(body, path):
    current = body
    for key, index in re.findall(r"\.([^.\[\]]+)|\[([0-9]+)\]", path):
        if key and isinstance(current, dict):
            current = current[key]
        elif index and isinstance(current, list):
            current = current[int(index)]
        else:
            raise KeyError(path)
    return current


def resolve_references(value, values):
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            return values[value["$ref"]]
        return {key: resolve_references(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_references(item, values) for item in value]
    return value


def request_data(data, pointer):
    prefix = "业务数据.json#/"
    if not pointer.startswith(prefix):
        raise KeyError(pointer)
    result = data
    for part in pointer[len(prefix):].split("/"):
        result = result[part.replace("~1", "/").replace("~0", "~")]
    return result


def step_pointer(filename, scenario_id, step_id):
    return f"{filename}#/{scenario_id}/{step_id}"


def step_data(data, pointer, filename, scenario_id, step_id):
    if pointer != step_pointer(filename, scenario_id, step_id):
        raise KeyError("步骤数据引用与场景文件或稳定 ID 不一致")
    return data[scenario_id][step_id]


def run_step(operation, step_id, data, pointer, values, *, status=None, json_equals=None, capture=None, poll=None,
             data_file=None, scenario_id=None):
    from .api_flows import record_associations
    from .runtime import _same, assert_case, poll_until, scenario_step

    with scenario_step(step_id):
        if data_file is None:
            raw_kwargs = request_data(data, pointer)
        else:
            payload = step_data(data, pointer, data_file, scenario_id, step_id)
            raw_kwargs = payload["request"]
            status, json_equals = (payload["expected"][key] for key in ("status", "json_equals"))
        kwargs = resolve_references(raw_kwargs, values)
        expected = resolve_references(json_equals, values)
        if poll:
            def observe():
                return operation(**kwargs)

            def accept(response):
                if response.status_code != status:
                    return False
                try:
                    body = response.json()
                    return all(_same(field(body, path), value) for path, value in expected.items())
                except (ValueError, KeyError, IndexError, TypeError):
                    return False

            response = poll_until(observe, accept, **poll)
        else:
            response = operation(**kwargs)
        assert_case(response, status=status, json_equals=expected)
        if capture:
            for name, path in capture.items():
                value = field(response.json(), path)
                if not isinstance(value, (str, int)) or isinstance(value, bool) or value == "":
                    raise AssertionError(f"步骤 {step_id} 的关联字段 {path} 缺少有效标识")
                values[name] = value
        record_associations(step_id, raw_kwargs, capture)
