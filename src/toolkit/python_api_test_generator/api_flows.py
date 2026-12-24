"""通过明确绑定的同模块场景验证 API 有序流程。"""
from __future__ import annotations

import re

from . import runtime
from .api_render import _assertions
from .e2e_generation import _json, _references, _safe_path, _strict_yaml
from .scenario_assets import asset_refs
from .scenario_runtime import request_data, step_data


_VARIABLE = re.compile(r"(?:\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\{\{([A-Za-z_][A-Za-z0-9_]*)\}\})")


def _require(condition, message):
    if not condition:
        raise runtime._error(f"API 有序流程：{message}")


def _rows(document, key):
    rows = document.get(key) if isinstance(document, dict) else None
    _require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), f"缺少有效的 {key} 清单")
    return rows


def _index(rows, key="id"):
    items = {}
    for row in rows:
        name = row.get(key)
        _require(isinstance(name, str) and name and name not in items, f"{key} 必须有效且不重复")
        items[name] = row
    return items


def _references_in_legacy(value, names):
    if isinstance(value, str):
        match = _VARIABLE.fullmatch(value)
        if match and (name := (match[1] or match[2])) in names:
            return {"$ref": name}
    if isinstance(value, dict):
        return {key: _references_in_legacy(item, names) for key, item in value.items()}
    if isinstance(value, list):
        return [_references_in_legacy(item, names) for item in value]
    return value


def _expectations(case, endpoint, expectations, original, names):
    try:
        assertions = _assertions(case, endpoint)
    except (TypeError, ValueError, KeyError) as exc:
        raise runtime._error("API 有序流程用例缺少可核实的分支断言") from exc
    _require(expectations["status"] == assertions[0]["status"], "场景与用例的状态断言不符")
    precise = expectations["json_equals"]
    business = original.get("business_assertions", [])
    _require(isinstance(business, list), "流程业务断言必须是清单")
    for item in business:
        _require(isinstance(item, dict), "流程存在未支持的业务断言")
        if "kind" in item and "assertion" in item:
            _require(item["kind"] == "response" and isinstance(item["assertion"], dict), "流程存在未支持的断言来源")
            item = item["assertion"]
        assertions.append(item)
    for item in assertions[1:]:
        spec = dict(item)
        source = spec.pop("target", spec.pop("kind", "json"))
        path = spec.pop("path", "")
        _require(source == "json" and path in precise and set(spec) in ({"equals"}, {"eq"})
                 and runtime._same(precise[path], _references_in_legacy(next(iter(spec.values())), names)),
                 "场景须核对原用例及流程的每条精确 JSON 断言")
    if path := original.get("assert_absent"):
        _require(path in precise and precise[path] is None, "场景未证明原流程声明的资源缺失")


def _requests(case, endpoint, payloads, names):
    raw = case.get("request")
    request_keys = {"headers": "headers", "query": "params", "path_parameters": "path_params",
                    "omit_common_headers": "omit_headers", "body": "json"}
    _require(isinstance(raw, dict) and raw.keys() <= request_keys.keys() | {"body_type", "path"}
             and raw.get("path", endpoint["path"]) == endpoint["path"]
             and raw.get("body_type", "application/json") == "application/json", "原用例请求缺少等价的 JSON 编码")
    expected = {request_keys[key]: _references_in_legacy(value, names) for key, value in raw.items() if key in request_keys}
    observed = []
    for actual in payloads:
        _require(isinstance(actual, dict), "场景引用的参数不是映射")
        normalize = lambda row: {key: value for key, value in row.items() if key not in {"headers", "params", "path_params", "omit_headers"} or value}
        _require(runtime._same(normalize(expected), normalize(actual)), "场景请求与原用例请求或关联变量不符")
        observed.append(_references(actual))
    return set.intersection(*observed)


def _bind(root, service, module, flow, scenario, cases, endpoints):
    binding = flow["scenario_binding"]
    original_steps = _rows(flow, "steps")
    mapping = _rows(binding, "steps")
    _require(flow.get("source") == "design" and len(original_steps) >= 2 and len(mapping) == len(original_steps),
             "需要已验收设计与至少两个明确排序的用例")
    _require(all(set(item) == {"case_id", "step_id"} for item in mapping), "每步仅接受 case_id 和 step_id")
    mapped = _index(mapping, "step_id")
    _index(mapping, "case_id")
    _require(scenario["services"] == [service] and all((step["service"], step["module"]) == (service, module)
                                                      for step in scenario["steps"]), "场景含其他服务或模块的步骤")
    # 冒烟、额外准备和恢复由场景门禁验证，业务和最终观察必须完整对账。
    scenario_steps = [step for step in scenario["steps"] if step["id"] in mapped]
    _require([step["id"] for step in scenario_steps] == list(mapped)
             and all(step["id"] in mapped for step in scenario["steps"] if step["phase"] in {"business", "observe"})
             and all(step["phase"] != "smoke" for step in scenario_steps), "流程步骤顺序、业务或最终观察不完整")
    primary = scenario.get("primary_service")
    if primary is not None:
        refs = asset_refs(primary, scenario["name"])
        _require(primary == service and all(scenario.get(key) == refs[key] for key in ("definition_ref", "data_ref")),
                 "场景主服务或文件引用不符")
        definition_path = _safe_path(root, *refs["definition_ref"].split("/"))
        data_path = _safe_path(root, *refs["data_ref"].split("/"))
    else:
        directory = _safe_path(root, "scenarios", scenario["name"])
        definition_path = _safe_path(directory, "场景定义.yaml")
        data_path = _safe_path(directory, "业务数据.json")
    definition = _strict_yaml(definition_path)
    data = _json(data_path)
    _require(isinstance(data, dict) and data, "场景缺少业务数据")
    received = set()
    consumed = set()
    run_key = definition["isolation"]["run_key"]
    audit, final_assertions = [], []
    for original, assignment, step in zip(original_steps, mapping, scenario_steps, strict=True):
        case_id = original.get("case_id")
        _require(case_id == assignment["case_id"] == step["case_id"] and case_id in cases,
                 "场景映射与原用例顺序或场景用例标识不符")
        case = cases[case_id]
        confirmation = case.get("manual_confirmation")
        flow_only = f"用例依赖有序流程 {flow['id']} 的关联数据、最终状态和清理回执"
        only_flow_pending = (case.get("review_reason") == flow_only and isinstance(confirmation, dict)
                             and confirmation.get("automation_blocker") == flow_only)
        _require((not confirmation and not case.get("review_required") or only_flow_pending)
                 and not any(case.get(key) for key in ("database", "database_access", "database_steps", "data_controls",
                                                       "mock_data_required", "mock_data_step_ids", "mock_data_blocker")),
                 "原用例仍有未覆盖的人工确认或外部数据门禁")
        endpoint = endpoints.get(case.get("endpoint_id"))
        _require(isinstance(endpoint, dict) and (endpoint["method"], endpoint["path"]) == (step["method"], step["path"]),
                 "场景的接口与原用例不符")
        _require(not endpoint.get("mock_role") and not case.get("mock_controls"), "不能直接复用带 Mock 生命周期或限定用途的操作")
        captures = original.get("capture_paths", {})
        uses = original.get("uses", [])
        _require(isinstance(captures, dict) and isinstance(uses, list) and all(isinstance(value, str) for value in uses)
                 and set(uses) <= received and set(captures) == set(original.get("capture", []))
                 and captures == step.get("capture", {}), "原流程与场景的捕获或使用声明不一致")
        names = received | {run_key}
        try:
            if primary is None:
                payloads = [{"request": request_data(environment, step["data_ref"]), "expected": step["expect"]}
                            for environment in data.values()]
            else:
                payloads = [step_data(environment, step["data_ref"], data_path.name, scenario["id"], step["id"])
                            for environment in data.values()]
        except (KeyError, TypeError) as exc:
            raise runtime._error("API 有序流程缺少场景步骤的数据或断言") from exc
        refs = _requests(case, endpoint, [item["request"] for item in payloads], names)
        _require(set(uses) == refs & received and refs <= names, "场景请求未实际使用原流程声明的关联值")
        for item in payloads:
            _expectations(case, endpoint, item["expected"], original, names)
            if "final_state" in step:
                final_assertions.append(item["expected"]["json_equals"][step["final_state"]])
        audit.append({"case_id": case_id, "step_id": step["id"], "captures": sorted(captures), "uses": sorted(uses)})
        received.update(captures)
        consumed.update(uses)
    _require(received and received == consumed, "必须证明实际捕获的业务关联值被后续步骤使用")
    _require(final_assertions and (not flow.get("final_status") or flow["final_status"] in map(str, final_assertions)),
             "流程未证明原设计的最终状态")
    result = {"service": service, "module": module, "flow_id": f"flow.{flow['id']}",
              "scenario_id": scenario["id"], "ready": scenario["status"] == "ready", "steps": audit}
    if primary is not None:
        result["primary_service"] = primary
    return result


def apply_review_bindings(flows_document, declarations):
    """把 owner 明确审核的映射物化到既有有序流程。"""
    flows = _index(_rows(flows_document, "flows"))
    reviews = _index(_rows({"flow_bindings": declarations}, "flow_bindings"), "flow_id")
    _require(reviews.keys() <= flows.keys(), "flow_bindings 引用了未登记的原流程")
    for flow_id, review in reviews.items():
        _require(set(review) == {"flow_id", "scenario_id", "steps"}
                 and isinstance(review["scenario_id"], str) and bool(review["scenario_id"].strip()),
                 "flow_bindings 缺少稳定场景 ID 或步骤")
        original = _rows(flows[flow_id], "steps")
        steps = _rows(review, "steps")
        _require(all(set(step) == {"case_id", "step_id"} for step in steps), "绑定步骤仅接受 case_id 和 step_id")
        _index(steps, "step_id")
        _index(steps, "case_id")
        _require(len(original) >= 2 and [step.get("case_id") for step in original] == [step["case_id"] for step in steps],
                 "flow_bindings 必须保留原用例顺序及完整清单")
    return {**flows_document, "flows": [
        {**flow, "scenario_binding": {key: reviews[flow_id][key] for key in ("scenario_id", "steps")}}
        if flow_id in reviews else flow for flow_id, flow in flows.items()
    ]}


def load_bindings(root, scenario_rows, *, service=None, module=None):
    """读取已经静态校验的场景摘要，核对被显式绑定的 API 流程。"""
    root = root.resolve()
    scenarios = {}
    for row in scenario_rows:
        key = row.get("primary_service"), row["id"]
        _require(key not in scenarios, "场景主服务与稳定 ID 必须唯一")
        scenarios[key] = row
    bindings, occupied = [], set()
    contracts = root / "contracts"
    paths = [contracts / service / module / "flows.yaml"] if service and module else sorted(contracts.glob("*/*/flows.yaml"))
    for path in paths:
        service, module, _ = path.relative_to(root / "contracts").parts
        directory = _safe_path(root, "contracts", service, module)
        flows = _index(_rows(_strict_yaml(_safe_path(directory, "flows.yaml")), "flows"))
        for flow in flows.values():
            if "scenario_binding" not in flow:
                continue
            binding = flow["scenario_binding"]
            _require(isinstance(binding, dict) and set(binding) == {"scenario_id", "steps"}
                     and isinstance(binding["scenario_id"], str), "scenario_binding 必须指定稳定场景 ID、步骤与原用例")
            scenario_id = binding["scenario_id"]
            scenario = scenarios.get((service, scenario_id)) or scenarios.get((None, scenario_id))
            _require(scenario is not None, "scenario_binding 必须指定唯一已验收场景、步骤与原用例")
            cases = _index(_rows(_strict_yaml(_safe_path(directory, "cases.yaml")), "cases"))
            endpoints = _index(_rows(_strict_yaml(_safe_path(directory, "endpoints.yaml")), "endpoints"))
            result = _bind(root, service, module, flow, scenario, cases, endpoints)
            case_ids = {(service, module, step["case_id"]) for step in result["steps"]}
            _require(not occupied & case_ids, "一个 API 用例不能属于多个已绑定流程")
            occupied.update(case_ids)
            bindings.append(result)
    return bindings


def record_associations(step_id, raw_kwargs, capture):
    """在响应断言及捕获成功后记录实际关联变量名。"""
    invocation = runtime._current()
    event = invocation.requests[-1]
    _require(invocation.active_step == step_id and event["step_id"] == step_id and event["outcome"] == "completed",
             "关联证据缺少同一步骤的已完成请求")
    event.update(captures=sorted(capture or {}), uses=sorted(_references(raw_kwargs)))


def reconcile_report(report, bindings):
    """只有本次 all 运行的场景真实回执可以推进映射的 API 结果。"""
    if report.get("scope", {}).get("suite") != "all" or not bindings:
        return
    checks = report.setdefault("flow_bindings", [])
    for binding in bindings:
        def matches_test(test):
            return test.get("suite") == "api" and (test.get("service"), test.get("module")) == (binding["service"], binding["module"])

        flow_id = binding["flow_id"]
        expected = binding["steps"]
        api_rows = {test["case_id"]: test for test in report["tests"] if matches_test(test)}
        primary = binding.get("primary_service")
        scenarios = [test for test in report["tests"]
                     if test.get("suite") == "e2e" and test["case_id"] == binding["scenario_id"]
                     and (primary is None or test.get("primary_service", test.get("service")) == primary)]
        entry = {**binding, "status": "unexecuted"}
        checks.append(entry)
        case_ids = [step["case_id"] for step in expected]
        if not binding["ready"] or len(scenarios) != 1 or not {flow_id, *case_ids} <= api_rows.keys():
            continue
        scenario = scenarios[0]
        if scenario["status"] != "passed" or scenario.get("restoration") not in {"passed", "not_needed"}:
            continue
        step_ids = [step["step_id"] for step in expected]
        if [step["id"] for step in scenario["steps"] if step["id"] in step_ids and step["status"] == "passed"] != step_ids:
            continue
        if not all(any(request["step_id"] == step["step_id"] and request["outcome"] == "completed"
                       and request.get("captures") == step["captures"] and set(step["uses"]) <= set(request.get("uses", []))
                       and "uses" in request for request in scenario["requests"]) for step in expected):
            continue
        entry["status"] = "passed"
        for case_id, identifiers in [(flow_id, step_ids), *zip(case_ids, ([identifier] for identifier in step_ids))]:
            evidence = {"suite": "e2e", "case_id": scenario["case_id"], "step_ids": identifiers}
            if primary is not None:
                evidence["primary_service"] = primary
            api_rows[case_id].update(status="passed", reason="", observed_via=evidence)
