"""模块 owner 的证据修订。owner 物化模块文件，协调者收齐回执后计算索引。"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

from .parse_openapi import _response_evidence, canonical_fingerprint
from .design_rules import _request_shape_errors, _review_placeholders
from ..core.errors import DevflowError
from ..core.redaction import redact
from .api_flows import apply_review_bindings, load_bindings
from .api_generation import (
    _business_data, _check_module, _design_path, _design_request_blockers, _json, _path, _publish, _read, _sha, _state,
    _state_files, _yaml, check_api,
)
from .api_render import case_function, load_diagram_data_sources, package_id, render_case, render_endpoint_diagram, test_footer, test_header


def _sealed(root, state, filename):
    path = _path(root, filename)
    checksum = state.get(filename)
    if not checksum or not path.is_file() or _sha(path.read_bytes()) != checksum:
        raise ValueError(f"冻结工件发生变化 {filename}")
    return _read(path)


def _schema_at(schema, example, path):
    if path == "$":
        return schema, example, example is not None
    if not isinstance(path, str) or not path.startswith("$."):
        raise ValueError("修订断言需要已声明的响应字段")
    has_example = True
    for field in path[2:].split("."):
        schema = schema.get("properties", {}).get(field, {}) if isinstance(schema, dict) else {}
        has_example = has_example and isinstance(example, dict) and field in example
        example = example[field] if has_example else None
    return schema, example, has_example


def _assertion_is_proven(assertion, rule, endpoint, case):
    if not isinstance(assertion, dict):
        return False
    if rule and assertion in rule.get("assertions", []):
        return True
    if set(assertion) not in ({"path", "type"}, {"path", "equals"}):
        return False
    schema, example = _response_evidence(endpoint, case["expected"]["http_status"])
    schema, example, exists = _schema_at(schema, example, assertion.get("path"))
    if "type" in assertion:
        return schema.get("type") == assertion["type"]
    proven = ([example] if exists else []) + [schema[key] for key in ("example", "const") if key in schema]
    if isinstance(schema.get("enum"), list) and len(schema["enum"]) == 1:
        proven.extend(schema["enum"])
    return any(canonical_fingerprint(value) == canonical_fingerprint(assertion["equals"]) for value in proven)


def _request_covers_required(case, endpoint):
    request = case.get("request")
    if not isinstance(request, dict):
        return False
    for parameter in endpoint.get("parameters", []):
        if parameter.get("required") is not True:
            continue
        name, location = parameter.get("name"), parameter.get("in")
        if location == "path" and name not in (request.get("path_parameters") or {}):
            return False
        if location == "query" and name not in (request.get("query") or {}):
            return False
        if location == "header" and name not in (request.get("headers") or {}):
            return False
    body = endpoint.get("request_body")
    if isinstance(body, dict) and body.get("required") is True and "body" not in request and "body_type" not in request:
        return False
    return True


def _reviewed_case(base, review, rules, endpoint, spec_hash):
    if not isinstance(review, dict) or review.keys() - {"case_id", "evidence", "add_assertions", "request"}:
        raise ValueError("用例修订含有未支持字段")
    case = copy.deepcopy(base)
    evidence = review.get("evidence")
    if not isinstance(evidence, dict):
        raise ValueError("用例修订缺少冻结证据")
    rule = None
    if evidence.get("source") == "design":
        rule = rules.get(evidence.get("rule_id"))
        if (not rule or rule["id"] not in case.get("design_rule_ids", []) or rule["endpoint_id"] != endpoint["id"]
                or not isinstance(evidence.get("quote"), str) or not evidence["quote"].strip()
                or not any(
                    source.get("file") == evidence.get("file") and source.get("line") == evidence.get("line")
                    and evidence["quote"] in str(source.get("quote", ""))
                    for source in [rule["evidence"], *rule.get("diagram_evidence", [])]
                )):
            raise ValueError(f"{case['id']} 的业务规则或引用与冻结证据不符")
    elif evidence != {"source": "openapi", "endpoint_id": endpoint["id"], "sha256": spec_hash}:
        raise ValueError(f"{case['id']} 的协议证据与冻结入口不符")
    assertions = review.get("add_assertions", [])
    if not isinstance(assertions, list):
        raise ValueError("新增断言需要列表")
    changed = False
    for assertion in assertions:
        if not _assertion_is_proven(assertion, rule, endpoint, case):
            raise ValueError(f"{case['id']} 的新增断言未被设计规则或 OpenAPI 响应证实")
        if assertion not in case["assertions"]:
            case["assertions"].append(assertion)
            changed = True
    if "request" in review:
        request = review["request"]
        if not isinstance(request, dict):
            raise ValueError("请求修订需要对象")
        if rule:
            if request != rule.get("request"):
                raise ValueError("请求修订需要相同业务分支的已核实请求")
        elif evidence.get("source") == "openapi" and case.get("scenario") in {"success", "normal", "query"}:
            errors = _request_shape_errors({"request": request}, endpoint)
            if errors:
                raise ValueError("请求修订与冻结协议不符：" + "；".join(errors))
        else:
            raise ValueError("请求修订需要相同业务分支的已核实请求")
        if case["request"] != request:
            case["request"] = copy.deepcopy(request)
            changed = True
    if not changed:
        raise ValueError(f"{case['id']} 的修订没有改变请求或断言")
    case_rules = [rules[rule_id] for rule_id in case.get("design_rule_ids", []) if rule_id in rules]
    if not case.get("review_required") and case_rules:
        errors = _design_request_blockers(case, endpoint, case_rules)
        if errors:
            raise ValueError("；".join(errors))
    if changed and case.get("review_required") and case.get("scenario") in {"success", "normal", "query"}:
        blockers = _design_request_blockers(case, endpoint, case_rules)
        placeholders = _review_placeholders({
            "request": case.get("request"),
            "expected": case.get("expected"),
            "assertions": case.get("assertions", []),
        })
        if case.get("assertions") and not blockers and not placeholders and _request_covers_required(case, endpoint):
            case["status"] = "runnable"
            case["review_required"] = False
            for key in ("review_reason", "review_reasons", "manual_confirmation"):
                case.pop(key, None)
    # 保留可逆的原始行，其指纹必须匹配协调者已封印的生成基线。
    case["agent_review"] = {"base": base, "evidence": evidence}
    return case


def _plan(root, state, service, module):
    package_id(service)
    package_id(module)
    service_state = state["services"][service]
    detail = copy.deepcopy(service_state["modules"][module])
    directory = f"contracts/{service}/{module}"
    reviews_path = f"{directory}/case-reviews.yaml"
    cases_path = f"{directory}/cases.yaml"
    workspace = service_state.get("layout") == "workspace"
    rule_document = _sealed(root, service_state["shared_files"], _design_path(service, workspace))
    rules = {rule["id"]: rule for rule in rule_document["rules"]}
    spec_path = f"contracts/{service}/openapi.json"
    _sealed(root, service_state["shared_files"], spec_path)
    endpoints = _sealed(root, detail["files"], f"{directory}/endpoints.yaml")["endpoints"]
    endpoints = {endpoint["id"]: endpoint for endpoint in endpoints}
    reviews = _read(_path(root, reviews_path))
    if not isinstance(reviews, dict) or reviews.keys() - {"version", "reviews", "flow_bindings"} or reviews.get("version") != 1:
        raise ValueError("case-reviews.yaml 缺少版本或含未支持字段")
    case_reviews = reviews.get("reviews", [])
    flow_reviews = reviews.get("flow_bindings", [])
    if not isinstance(case_reviews, list) or not isinstance(flow_reviews, list) or not (case_reviews or flow_reviews):
        raise ValueError("case-reviews.yaml 缺少用例修订或流程绑定")
    edits = {row["case_id"]: row for row in case_reviews}
    if len(edits) != len(case_reviews) or not set(edits) <= detail["cases"].keys():
        raise ValueError("修订包含重复或未经授权的 case ID")
    case_doc = _read(_path(root, cases_path))
    stable_bases = dict(detail.get("review_bases", {}))
    if not set(stable_bases) <= edits.keys():
        raise ValueError("已验收修订缺少原始记录")
    baselines = []
    for row in case_doc["cases"]:
        base = row.get("agent_review", {}).get("base", row)
        case_id = base["id"]
        expected = stable_bases.get(case_id, detail["cases"].get(case_id))
        if canonical_fingerprint(base) != expected:
            raise ValueError(f"{case_id} 的原始内容不匹配已冻结的生成指纹")
        baselines.append(base)
    if set(detail["cases"]) != {row["id"] for row in baselines} or len(baselines) != len(detail["cases"]):
        raise ValueError("模块用例 ID 与生成基线不一致")
    # 对原生成行重建整份清单，防止改动顶层归属或顺序后随修订一起被接纳。
    base_file_hash = detail.get("review_base_file", detail["files"][cases_path])
    original_document = {**case_doc, "cases": baselines}
    expected_document = detail.get("case_document_fingerprint")
    if (expected_document and canonical_fingerprint(original_document) != expected_document
            or not expected_document and _sha(_yaml(original_document)) != base_file_hash):
        raise ValueError("模块用例清单与原始生成顺序或归属不一致")
    detail["case_document_fingerprint"] = canonical_fingerprint(original_document)
    detail["review_base_file"] = base_file_hash
    records = []
    scripts = {}
    data_by_file = {binding["data_file"]: {} for row in endpoints.values()
                    if "data_file" in (binding := row.get("python", {}))} if workspace else {}
    for base in baselines:
        case_id = base["id"]
        endpoint = endpoints[base["endpoint_id"]]
        if case_id in edits:
            case = _reviewed_case(base, edits[case_id], rules, endpoint, service_state["shared_files"][spec_path])
            stable_bases[case_id] = canonical_fingerprint(base)
        else:
            case = copy.deepcopy(base)
        if case.get("status") == "runnable" and not case.get("python"):
            binding = endpoint.get("python")
            if not isinstance(binding, dict) or not binding.get("test_file"):
                raise ValueError(f"{case_id} 可执行但缺少测试文件绑定")
            case["python"] = {"file": binding["test_file"], "function": case_function(case_id)}
        if case.get("python"):
            binding = endpoint["python"]
            operation = binding["function"]
            file = case["python"]["file"]
            if file not in detail["files"] or file != binding.get("test_file", f"tests/api/{service}/{module}/test_{operation}.py"):
                raise ValueError("用例引用未经授权的测试路径")
            data = data_by_file[binding["data_file"]] if workspace else None
            scripts.setdefault(file, test_header(service, module, operation, workspace=workspace))
            case.pop("fixture_paths", None)
            fixtures = {}
            scripts[file] += render_case(case, endpoint, service, module, fixtures, data)
            if any(detail["files"].get(path) != _sha(payload) for path, payload in fixtures.items()):
                raise ValueError("模块 owner 不能修改已封印的上传样本")
        records.append(case)
        detail["cases"][case_id] = canonical_fingerprint(case)
    footer = test_footer(service, module) if workspace else ""
    artifacts = {file: (content + footer).encode("utf-8") for file, content in scripts.items()}
    artifacts.update({file: _json(data) for file, data in data_by_file.items()})
    runnable_by_endpoint = {}
    for case in records:
        if case.get("python"):
            runnable_by_endpoint.setdefault(case["endpoint_id"], []).append(case)
    for endpoint_id, runnable in runnable_by_endpoint.items():
        endpoint = endpoints[endpoint_id]
        artifacts[endpoint["python"]["diagram_file"]] = render_endpoint_diagram(
            service, endpoint, runnable, data_sources=load_diagram_data_sources(root)).encode("utf-8")
    approved = detail.get("data_reviews", {})
    for file in {item["file"] for item in approved.values()}:
        payload = _path(root, file).read_bytes()
        if _sha(payload) != detail["files"][file]:
            continue
        data = data_by_file[file]
        recorded = _business_data(root, file)
        for case_id, item in approved.items():
            if item["file"] != file:
                continue
            if case_id in edits:
                raise ValueError(f"用例 {case_id} 有独立的业务数据修订，需要先对账")
            data[case_id]["request"] = recorded[case_id]["request"]
        artifacts[file] = payload if canonical_fingerprint(data) == canonical_fingerprint(recorded) else _json(data)
    artifacts[cases_path] = _yaml({**case_doc, "cases": records})
    if flow_reviews or "review_base_flows" in detail:
        flows_path = f"{directory}/flows.yaml"
        flow_doc = _read(_path(root, flows_path))
        original_flows = []
        for row in flow_doc["flows"]:
            original_flows.append({key: value for key, value in row.items() if key != "scenario_binding"})
        original_flow_doc = {**flow_doc, "flows": original_flows}
        frozen_hash = detail.get("review_base_flows", detail["files"].get(flows_path))
        if _sha(_yaml(original_flow_doc)) != frozen_hash:
            raise ValueError("模块有序流程与原始生成指纹不一致")
        detail["review_base_flows"] = frozen_hash
        artifacts[flows_path] = _yaml(apply_review_bindings(original_flow_doc, flow_reviews))
    detail["files"].update({path: _sha(payload) for path, payload in artifacts.items()})
    detail["files"][reviews_path] = _sha(_path(root, reviews_path).read_bytes())
    detail["runnable_cases"] = sorted(case["id"] for case in records if case.get("python"))
    detail["pending_cases"] = {case["id"]: case.get("review_reason", "待确认")
                               for case in records if not case.get("python")}
    detail["review_bases"] = stable_bases
    return artifacts, detail, rule_document


def materialize_api_reviews(qa_root, service, module):
    """owner 根据已冻结的协议或规则重建允许修改的模块文件。"""
    root = Path(qa_root).resolve()
    state = _state(root)
    artifacts, _, _ = _plan(root, state, service, module)
    conflicts = _publish(root, artifacts, state["services"][service]["modules"][module]["files"])
    if conflicts:
        raise ValueError(f"模块有未登记的手工修改 {conflicts}")
    return sorted(artifacts)


def _owned_files(root, service, module, detail, workspace):
    for prefix in (("contracts", "api") if workspace else ("contracts", "tests/api", "services")):
        for file in _path(root, f"{prefix}/{service}/{module}").rglob("*"):
            if (file.is_file() or file.is_symlink()) and file.relative_to(root).as_posix() not in detail["files"]:
                raise ValueError(f"模块 owner 提交了未知工件 {file.name}")


def _validated(root, state, service, module, *, propose_data=False):
    review = _path(root, f"contracts/{service}/{module}/case-reviews.yaml")
    service_state = state["services"][service]
    layout = service_state.get("layout", "legacy")
    workspace = layout == "workspace"
    original = service_state["modules"][module]
    changes = {}
    if workspace and propose_data:
        for path, digest in original["files"].items():
            if path.startswith(f"api/{service}/{module}/") and path.endswith("-业务数据.json"):
                actual = _sha(_path(root, path).read_bytes())
                if actual != digest:
                    changes[path] = actual
    if not review.exists() and not changes:
        result = check_api(root, service=service, module=module, layout=layout)
        if not result["ok"]:
            raise ValueError("；".join(result["diagnostics"]))
        _owned_files(root, service, module, original, workspace)
        return original, result
    if review.exists():
        _, detail, rules = _plan(root, state, service, module)
        evidence_changed = any(detail["files"].get(path) != original["files"].get(path)
                               for path in detail["files"].keys() | original["files"].keys()
                               if not path.endswith("-业务数据.json"))
        if evidence_changed:
            changes = {path: digest for path, digest in changes.items() if detail["files"].get(path) != digest}
            if changes:
                raise ValueError("请分开提交业务数据和用例证据修订")
    else:
        detail = copy.deepcopy(original)
        rules = _sealed(root, service_state["shared_files"], _design_path(service, workspace))
    if len(changes) > 1:
        raise ValueError("单次业务数据修订只允许一个操作的 JSON")
    proposals = {} if changes else None
    for path, sha in {**service_state["shared_files"], **detail["files"], **changes}.items():
        file = _path(root, path)
        if not file.is_file() or _sha(file.read_bytes()) != sha:
            raise ValueError(f"文件不匹配冻结输入和证据修订 {path}")
    _owned_files(root, service, module, detail, workspace)
    if "review_base_flows" in detail:
        from .e2e_generation import check_e2e

        flow_doc = _read(_path(root, f"contracts/{service}/{module}/flows.yaml"))
        if any("scenario_binding" in row for row in flow_doc["flows"]):
            load_bindings(root, check_e2e(root, layout=layout), service=service, module=module)
    diagnostics, pending, count = _check_module(root, service, module, detail, rules, workspace=workspace,
                                               data_proposals=proposals)
    if diagnostics:
        raise ValueError("；".join(diagnostics))
    if changes:
        detail["files"].update(changes)
        if proposals:
            detail["data_reviews"] = proposals
        else:
            detail.pop("data_reviews", None)
    result = {"ok": True, "status": "pending" if pending else "runnable", "diagnostics": [], "pending": redact(pending),
              "case_count": count, "runnable_count": len(detail["runnable_cases"])}
    if changes:
        result["changed_data_files"] = sorted(changes)
    return detail, result


def check_worker_api(qa_root, service, module):
    """验证模块收件内容。验证过程只读，失败不推进索引。"""
    root = Path(qa_root).resolve()
    try:
        return _validated(root, _state(root), service, module, propose_data=True)[1]
    except (DevflowError, OSError, TypeError, ValueError, KeyError, SyntaxError, yaml.YAMLError) as exc:
        return {"ok": False, "status": "blocked", "diagnostics": redact([str(exc)]), "pending": []}


def review_api_business_data(qa_root, service, module):
    """只读复核候选中一个接口的业务数据，正式接纳仍由 worker 合并完成。"""
    result = check_worker_api(qa_root, service, module)
    if result["ok"] and not result.get("changed_data_files"):
        return {**result, "ok": False, "status": "blocked", "diagnostics": ["候选没有待复核的接口业务数据改动"]}
    return result


def worker_api_indexes(qa_root, scopes):
    """根据已复核模块推导索引内容，由持有全部有效回执的协调者发布。"""
    root = Path(qa_root).resolve()
    state = _state(root)
    updated = copy.deepcopy(state)
    services = set()
    for scope in scopes:
        service, module = scope.split("/")
        services.add(service)
        updated["services"][service]["modules"][module] = _validated(root, state, service, module, propose_data=True)[0]
    if state == updated:
        return {}
    return {path: payload for path, payload in _state_files(updated).items()
            if path.count("/") == 1 or path.split("/")[1] in services}
