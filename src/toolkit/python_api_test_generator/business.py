"""独立测试仓以业务包为单位交付，索引只记录来源、归属和校验摘要。"""
from __future__ import annotations

from pathlib import Path

from ..core.errors import DevflowError, ExitCode
from ..core.redaction import redact
from . import api_generation as api
from . import baseline as base
from . import case_evidence as evidence
from .api_render import _data_strings, compile_case_data, safe_route


INDEXES = {api.STATE, api.LOCK, api.COVERAGE}

# 独立 API 业务包的状态 schema。业务范围、data.json 与中文命名是不可兼容变更，
# 旧状态不参与读取、转换或增量复用，必须由操作员重新初始化并生成。
BUSINESS_SCHEMA = 4


def _require_current(state):
    """拒绝旧版 Python API 业务状态；返回空状态时表示尚未生成。"""
    if not state.get("services"):
        return
    if state.get("layout") != "business":
        raise ValueError("检测到旧版 Python API 测试资产，不支持转换或复用；请重新初始化并按新规范生成")
    if state.get("business_schema") != BUSINESS_SCHEMA:
        raise ValueError(
            f"旧版 Python API 业务资产 schema 不是当前版本 {BUSINESS_SCHEMA}，不支持读取或转换；"
            "请在运行时之外归档旧资产后重新初始化并生成"
        )


def active(root):
    if not (Path(root) / api.STATE).is_file():
        return False
    state = api._state(Path(root))
    if state.get("layout") != "business":
        return False
    if state.get("business_schema") != BUSINESS_SCHEMA:
        _require_current(state)
    return True


def read_plan(filename, services):
    if not filename:
        return {}
    from .host import _read

    raw = _read(Path(filename).absolute())
    if "services" in raw and set(raw) == {"services"}:
        plans = raw["services"]
    elif len(services) == 1:
        plans = {next(iter(services)): raw}
    else:
        raise ValueError("多服务业务分组请用 services 明确归属")
    if not isinstance(plans, dict) or not plans or plans.keys() - services.keys():
        raise ValueError("业务分组为空或包含未选择的服务")
    for name, plan in plans.items():
        if (not isinstance(plan, dict) or not plan or plan.keys() - {"modules", "roles", "write_scenarios"}
                or not isinstance(plan.get("roles", []), list)
                or not isinstance(plan.get("write_scenarios", []), list)):
            raise ValueError(f"业务分组仅接收 modules、roles 和 write_scenarios：{name}")
    return plans


def _roles(plan, previous, snapshot, frozen_source, manifest):
    rows = plan.get("roles", list(previous.get("roles", {}).values()))
    endpoints = {item["id"] for item in manifest["endpoints"]}
    roles = {}
    for item in rows:
        if (not isinstance(item, dict) or set(item) != {"endpoint_id", "role", "reason", "evidence"}
                or item["role"] not in {"excluded", "test_support", "requires_mock"}
                or not isinstance(item["reason"], str) or not item["reason"].strip()
                or item["endpoint_id"] not in endpoints or item["endpoint_id"] in roles or redact(item) != item):
            raise ValueError("存在重复、未知、敏感或缺少依据的接口角色")
        evidence = item["evidence"]
        if (not isinstance(evidence, dict) or not isinstance(evidence.get("file"), str)
                or type(evidence.get("line")) is not int or evidence["line"] < 1):
            raise ValueError("角色证据需要固定来源的相对路径和行号")
        file = evidence["file"]
        source = snapshot if file.startswith("docs/biz-flow/") else frozen_source
        lines = base._regular(source, file).read_text(encoding="utf-8-sig").splitlines()
        line = evidence["line"] - 1
        if line >= len(lines) or not lines[line].strip() or evidence.get("quote", "") not in lines[line]:
            raise ValueError(f"接口角色未绑定到实际证据：{file}")
        digest = base._hash(lines[line].encode())
        if evidence.get("sha256", digest) != digest:
            raise ValueError(f"接口角色证据已改变，请重新审核：{file}")
        roles[item["endpoint_id"]] = {**item, "evidence": {"file": file, "line": line + 1, "sha256": digest}}
    if (set(previous.get("roles", {})) & endpoints) - roles.keys():
        raise ValueError("已有执行限制不可静默移除，请逐项复核旧角色")
    return roles


def indexes(state):
    modules = []
    for service, detail in sorted(state["services"].items()):
        for module, data in sorted(detail["modules"].items()):
            modules.append({"service_id": service, "module_id": module, "name": data["name"],
                            "endpoint_count": len(data["endpoints"]), "case_count": len(data["cases"]),
                            "runnable_count": len(data["runnable_cases"]), "pending": data["pending_cases"]})
    coverage = {"version": 1, "modules": modules, "scenarios": sorted(state.get("scenarios", {})),
                "generation_status": "draft" if any(item["pending"] for item in modules) else "runnable"}
    if any(data.get("review_sources") for detail in state["services"].values() for data in detail["modules"].values()):
        from .coverage_review import coverage_summary
        coverage["review"] = coverage_summary(state)
        if coverage["review"]["status"] != "complete":
            coverage["generation_status"] = "draft"
    return {api.STATE: api._yaml(state), api.LOCK: api._yaml({"version": 1,
            "generation_state_fingerprint": api.canonical_fingerprint(state)}), api.COVERAGE: api._yaml(coverage)}


def _out_of_scope(case, rules):
    """返回应归入场景业务结果层的理由；None 表示留在 API 契约层。"""
    from .business_render import API_CONTRACT_SCENARIOS, scenario_layer_reason

    reason = scenario_layer_reason(case)
    if reason:
        return reason
    # 设计规则自身的场景才是分支语义的权威来源；旧 positive 标记不可信。
    by_id = {rule["id"]: rule for rule in rules.get("rules", [])}
    for identifier in case.get("design_rule_ids", []):
        scenario = by_id.get(identifier, {}).get("scenario")
        if scenario is not None and scenario not in API_CONTRACT_SCENARIOS:
            return f"场景业务结果层：设计规则 {identifier} 属于 {scenario} 分支"
    return None


def _compile(case, endpoint, service, module, rules, roles):
    from .transport import READ_METHODS

    if case.get("review_required") or case.get("manual_confirmation") or case.get("status") != "runnable":
        return case.get("review_reason") or "请求值、前置条件或精确断言待复核"
    if any(case.get(key) for key in ("flow_operation", "flow_uses", "flow_assert_absent", "mock_controls")):
        return "需复核有序调用、依赖与恢复"
    if endpoint["method"] not in READ_METHODS:
        return "需审核写入影响、资源归属、清理与最终验证；请在业务分组 write_scenarios 中提供审核后的写入场景"
    refs = case.get("design_rule_ids", [])
    if any(item["rule_id"] in refs for item in rules.get("manual_confirmations", [])):
        return "设计分支仍需明确"
    if any(set(flow.get("design_rule_ids", [])) & set(refs) for flow in rules.get("flows", [])):
        return "需用多步场景核实资源关联与恢复"
    errors = [*api.case_completion_errors(case), *api.success_assertion_errors(case),
              *api.query_assertion_errors(case), *api.contract_assertion_errors(case)]
    if errors:
        return "；".join(errors)
    try:
        fixtures = {}
        data = compile_case_data(case, endpoint, service, module, fixtures)
        _data_strings(data)
    except (KeyError, TypeError, ValueError) as exc:
        return str(exc)
    if fixtures or "${DEVFLOW_MOCK_ID}" in str(data):
        return "需在业务脚本内证明样本来源、准备和恢复"
    case["requires_mock"] = roles.get(endpoint["id"], {}).get("role") == "requires_mock"
    # 只保留内存中的已编译请求与断言供渲染器使用，不写入扫描可执行的状态。
    case.update(compiled_request=data["request"], compiled_assertions=data["expected"])
    return ""


def _module(service, module, meta, endpoints, cases, rules, roles, old, manifest, scenarios=()):
    from .business_discovery import protocol_binding
    from .business_render import render_package

    by_id = {item["id"]: item for item in endpoints}
    routes = {}
    for key, endpoint in by_id.items():
        safe_route(endpoint["path"])
        routes[key] = {"method": endpoint["method"], "path": endpoint["path"],
                       "digest": api.canonical_fingerprint(endpoint), "protocol": protocol_binding(manifest, endpoint)}
        gap = rules.get("discovery_gaps", {}).get(key)
        if gap:
            routes[key]["design_sources"] = gap["design_sources"]
            cases.append({"id": gap["id"], "endpoint_id": key, "status": "draft", "review_reason": gap["reason"]})
    rule_refs = {}
    for rule in rules.get("rules", []):
        if rule["endpoint_id"] in by_id:
            evidence = rule.get("evidence", {})
            rule_refs[rule["id"]] = {"endpoint_id": rule["endpoint_id"], "file": evidence.get("file"),
                                     "line": evidence.get("line"), "digest": api.canonical_fingerprint(rule),
                                     "scenario": rule.get("scenario")}
    # 写入场景是审核结论：被场景引用的设计规则由其多步场景交付，不再生成必然待确认的单步写入项。
    claimed = {ref for scenario in scenarios for ref in scenario.get("design_rule_ids", [])}
    signature = api.canonical_fingerprint([BUSINESS_SCHEMA, meta, routes, rule_refs, cases, roles,
                                           [{key: value for key, value in item.items() if key != "reason"}
                                            for item in scenarios]])
    if (old and old.get("input_digest") == signature
            and old.get("business_schema") == BUSINESS_SCHEMA):
        return old, {}
    detail = {"name": meta.get("name") or module, "business_schema": BUSINESS_SCHEMA, "input_digest": signature,
              "endpoints": routes,
              "ownership": meta.get("ownership"), "evidence": meta.get("evidence", []),
              "ownership_fingerprint": meta.get("ownership_fingerprint"),
              "rules": rule_refs, "cases": {}, "pending_cases": {}, "excluded_cases": {},
              "runnable_cases": [], "files": {}}
    ready = []
    for case in cases:
        key, endpoint_id = case["id"], case["endpoint_id"]
        if key in detail["cases"] or endpoint_id not in by_id:
            raise ValueError(f"用例重复或接口缺失：{key}")
        scope_reason = _out_of_scope(case, rules)
        if scope_reason:
            # 范围外分支只保留排除理由，不进入可执行、待补或数据资产。
            detail["excluded_cases"][key] = redact(scope_reason)
            continue
        if claimed & set(case.get("design_rule_ids", [])):
            # 该分支由审核后的写入场景完整执行与回查，不再单列待确认项。
            continue
        reason = _compile(case, by_id[endpoint_id], service, module, rules, roles)
        ref = {"endpoint_id": endpoint_id, "rules": case.get("design_rule_ids", []),
               "scenario": case.get("scenario") or "success"}
        if case.get("openapi_obligation_ids"):
            ref["obligations"] = case["openapi_obligation_ids"]
        detail["cases"][key] = ref
        if reason:
            detail["pending_cases"][key] = redact(reason)
        else:
            ready.append(case)
            ref["assertion_digest"] = api.canonical_fingerprint(case["compiled_assertions"])
    for scenario in scenarios:
        key = scenario["id"]
        if key in detail["cases"]:
            raise ValueError(f"用例重复：{key}")
        endpoint_id = scenario["operation_endpoint"]
        ref = {"endpoint_id": endpoint_id, "rules": scenario.get("design_rule_ids", []), "scenario": "success"}
        if scenario.get("reason"):
            detail["cases"][key] = ref
            detail["pending_cases"][key] = redact(scenario["reason"])
            continue
        case = {**scenario["case"], "id": key, "endpoint_id": endpoint_id, "write_raw": scenario["write_raw"]}
        reason = _compile_scenario_case(case, service, rules, roles, by_id)
        detail["cases"][key] = ref
        if reason:
            detail["pending_cases"][key] = redact(reason)
            continue
        ready.append(case)
        primary = next(step for step in case["write_scenario"]["steps"] if step["phase"] == "business")
        ref["assertion_digest"] = api.canonical_fingerprint(primary["assertions"])
        ref["write_digest"] = api.canonical_fingerprint([
            [step["id"], step["endpoint_id"], step["assertions"]]
            for step in case["write_scenario"]["steps"]])
    # 英文协议摘要先转换为业务动作中文标题，再渲染脚本与文档。
    from .business_render import _test_name
    for case in ready:
        try:
            _test_name(str(case.get("title", "")))
        except ValueError:
            from .parse_openapi import endpoint_business_action

            action = endpoint_business_action({**by_id[case["endpoint_id"]], "summary": "", "operation_id": "", "path": ""})
            case["title"] = f"{action}成功"
    artifacts = render_package(service, module, meta, endpoints, ready) if ready else {}
    for case in ready:
        detail["cases"][case["id"]].update(case["python"])
        detail["runnable_cases"].append(case["id"])
    detail["files"] = {name: base._hash(payload) for name, payload in sorted(artifacts.items())}
    return detail, artifacts


def _compile_scenario_case(case, service, rules, roles, by_id):
    """审核后的写入场景：重新绑定当前协议/角色并保留具体缺口原因。"""
    from .business_write import compile_scenario

    try:
        compiled = compile_scenario(case["write_raw"], list(by_id.values()), rules, service)
    except ValueError as exc:
        return str(exc)
    for step in compiled["steps"]:
        role = roles.get(step["endpoint_id"], {}).get("role")
        if role in {"excluded", "test_support", "requires_mock"}:
            return f"写入场景引用了需审核依赖或不可执行的接口角色：{step['endpoint_id']}"
    for step in compiled["steps"]:
        step.pop("static", None)
    case["write_scenario"] = compiled
    return ""


def _scenario_inputs(plan, groups, rules, service, by_id):
    """把业务分组中审核过的 write_scenarios 按业务包分组并完成基础绑定。"""
    by_operation = {f"{item['method']} {item['path']}": item for item in by_id.values()}
    rule_rows = {rule["id"]: rule for rule in rules.get("rules", [])}
    result, identifiers = {}, set()
    for raw in plan.get("write_scenarios", []):
        if not isinstance(raw, dict):
            raise ValueError("write_scenarios 条目须为映射")
        identifier = raw.get("id")
        if not isinstance(identifier, str) or not identifier or not all(c.isalnum() or c in "_.-" for c in identifier):
            raise ValueError(f"写入场景缺少有效稳定 ID：{identifier!r}")
        if identifier in identifiers:
            raise ValueError(f"写入场景 ID 重复：{identifier}")
        identifiers.add(identifier)
        primary = by_operation.get(raw.get("operation"))
        if primary is None:
            raise ValueError(f"写入场景主操作不在当前协议：{identifier} {raw.get('operation')!r}")
        refs = raw.get("design_rule_ids")
        if (not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in rule_rows for ref in refs)):
            raise ValueError(f"写入场景引用了不属于本次设计的规则：{identifier}")
        if any(rule_rows[ref].get("scenario") not in {"success", "normal", "query"} for ref in refs):
            raise ValueError(f"写入场景只接受 API 契约层的成功业务规则：{identifier}")
        if not any(rule_rows[ref].get("endpoint_id") == primary["id"] for ref in refs):
            raise ValueError(f"写入场景须包含主写入操作的已验收设计规则：{identifier}")
        owners = [name for name, endpoints in groups.items() if any(item["id"] == primary["id"] for item in endpoints)]
        if len(owners) != 1:
            raise ValueError(f"写入场景主操作归属不唯一：{identifier}")
        package = owners[0]
        endpoints = groups[package]
        endpoint_ids = {item["id"] for item in endpoints}
        if any(rule_rows[ref].get("endpoint_id") not in endpoint_ids for ref in refs):
            raise ValueError(f"写入场景的规则与主操作不在同一业务包：{identifier}")
        result.setdefault(package, []).append({
            "id": identifier, "operation_endpoint": primary["id"], "design_rule_ids": list(refs),
            "write_raw": raw,
            "case": {"title": raw.get("title"), "description": raw.get("description", ""), "scenario": "success",
                     "design_rule_ids": list(refs), "status": "runnable"},
        })
    return result



def generate(root, working, service, name, state, manifest, snapshot, designs, frozen_source, source, changes,
             mapping, business_plan, accepted_modules, module, profile, controls_input, allow_pending):
    from .business_discovery import discover

    _require_current(state)
    previous = state["services"].get(service, {})
    plan = dict(business_plan or {})
    if "write_scenarios" not in plan and previous.get("write_scenarios"):
        plan["write_scenarios"] = previous["write_scenarios"]
    roles = _roles(plan, previous, snapshot, frozen_source, manifest)
    excluded = {key for key, row in roles.items() if row["role"] in api.MOCK_SUPPORT_ROLES}
    approved = [{"method": e["method"], "path": e["path"], "reason": roles[e["id"]]["reason"]}
                for e in manifest["endpoints"] if e["id"] in excluded]
    if "modules" in plan:
        mapping = {"modules": plan["modules"], "business_plan": True}
    rules, partition = discover(manifest, snapshot, designs, approved, accepted_modules, mapping, previous)
    by_id = {endpoint["id"]: endpoint for endpoint in manifest["endpoints"]}
    metadata, groups, staging, rules = api._stage_contracts(working, manifest, mapping, rules, profile, roles, partition=partition)
    scenarios = _scenario_inputs(plan, groups, rules, service, by_id)
    if module and module not in groups:
        raise ValueError(f"未知业务包：{service}/{module}")
    if controls_input:
        raise ValueError("独立工作区请在候选脚本中审核数据准备和恢复，旧配置须先对账")
    old_modules = {
        module: {**detail, "files": {path: digest for path, digest in detail.get("files", {}).items()
                                      if not api._is_initializer(path)}}
        for module, detail in previous.get("modules", {}).items()
    }
    current = dict(old_modules) if module else {}
    planned = {}
    changed, skipped = [], []
    for package in sorted(groups):
        if module and module != package:
            continue
        rows = api._read(staging / "modules" / package / "cases.yaml")["cases"]
        old = old_modules.get(package)
        if old and old.get("review_sources") and previous["source"]["commit"] != source["commit"]:
            old = None
        detail, files = _module(service, package, metadata[package], groups[package], rows, rules, roles, old, manifest,
                                scenarios.get(package, ()))
        if package in scenarios:
            detail["write_scenarios"] = [item["write_raw"] for item in scenarios[package]]
        current[package] = detail
        (skipped if detail is old_modules.get(package) else changed).append(package)
        planned.update(files)
    shared = {}
    detail = {"layout": "business", "service_name": name, "modules": current, "source": source,
              "shared_files": shared, "roles": roles, "business_schema": BUSINESS_SCHEMA,
              "write_scenarios": plan.get("write_scenarios", []),
              "excluded": {e["id"]: {"method": e["method"], "path": e["path"]}
                           for e in manifest["endpoints"] if e["id"] in excluded}}
    state["layout"] = "business"
    state["business_schema"] = BUSINESS_SCHEMA
    state["services"][service] = detail
    previous_files = api._expected_files(previous)
    stale = set(previous_files) - set(api._expected_files(detail))
    if previous:
        stale.update(api._unsealed_initializers(root, service, True))
    stale = sorted(stale)
    pending = _pending(service, current)
    if pending and profile == "full-matrix" and not allow_pending:
        raise ValueError("完整覆盖仍有待确认项")
    outputs = indexes(state)
    conflicts = api._publish(root, {**planned, **outputs}, previous_files, owned_indexes=outputs)
    if conflicts:
        raise ValueError(f"保留手工修改或无归属资产：{conflicts}")
    before = {k: v for item in old_modules.values() for k, v in item["endpoints"].items()}
    after = {k: v for item in current.values() for k, v in item["endpoints"].items()}
    return {"ok": True, "status": "pending" if pending else "runnable", "pending": pending, "source": source,
            "changed_modules": changed, "skipped_modules": skipped, "stale_files": stale, "source_changes": changes,
            "new_endpoint_ids": sorted(after.keys() - before.keys()), "deleted_endpoint_ids": sorted(before.keys() - after.keys()),
            "changed_endpoint_ids": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
            "case_count": sum(len(item["cases"]) for item in current.values()),
            "runnable_count": sum(len(item["runnable_cases"]) for item in current.values())}


def _pending(service, modules):
    return [{"service_id": service, "module_id": module, "case_id": key, "reason": reason}
            for module, info in modules.items() for key, reason in info["pending_cases"].items()]


def _resolve(state, step, owner):
    service = state["services"].get(step["service"], {})
    path = step.get("protocol_path") or step["path"]
    matches = [(module, key) for module, data in service.get("modules", {}).items()
               for key, endpoint in data["endpoints"].items()
               if (endpoint["method"], endpoint["path"]) == (step["method"], path)]
    if len(matches) != 1:
        raise ValueError(f"操作未唯一绑定已审核协议：{step['service']} {step['method']} {path}")
    module, key = matches[0]
    if owner and owner != (step["service"], module):
        raise ValueError("跨业务包或跨服务的调用须独立交给场景 owner")
    step["endpoint_id"] = key
    if step.get("reviewed_effect") is not None:
        routes = [route for data in service["modules"].values() for route in data["endpoints"].values()]
        routes.extend(service.get("excluded", {}).values())
        step["protocol_peers"] = [route["path"] for route in routes
                                  if route["method"] == step["method"] and route["path"] != path]
    return service["modules"][module], service.get("roles", {}).get(key, {}).get("role")


def _analyze(root, state, service, module, suite, *, geometry=False, updating=False, reviews=None):
    from .business_scripts import analyze_package

    scenario = suite == "e2e"
    scope = f"{service}/{module}"
    directory = base.checked_path(root, ("scenarios/" if scenario else "api/") + scope)
    effects, fresh = {}, set()
    if scenario:
        detail = state.setdefault("scenarios", {}).setdefault(scope, {})
    else:
        service_state = state["services"][service]
        detail = service_state["modules"][module]
        if reviews:
            fresh = evidence.apply_reviews(root, service_state["service_name"], detail, reviews)
        if any("review" in ref for ref in detail["cases"].values()):
            effects = evidence.reviewed_effects(service, detail, service_state["source"]["commit"])
    files = {p.relative_to(root).as_posix(): base._hash(p.read_bytes())
             for p in base._walk(root, directory)} if directory.is_dir() else {}
    if not updating:
        base._match_outputs(detail.get("files", {}), files)
    if not files and not scenario and not detail["runnable_cases"]:
        if any(detail["cases"][key]["review"]["status"] in evidence.EXECUTABLE for key in fresh):
            raise ValueError("可执行结论须提交脚本及场景说明")
        return []
    rows = analyze_package(root, directory, service=service, module=module, suite=suite, verify_geometry=geometry,
                           effects=effects)
    if not rows:
        raise ValueError(f"缺少可核验的测试场景：{scope}")
    if not scenario:
        from .business_run import load_package_data

        package_data = load_package_data(root, directory)
    else:
        package_data = {}
    ids, participants, links = set(), set(), {}
    for row in rows:
        key = row["id"]
        if key in ids:
            raise ValueError(f"业务包内用例标识重复：{scope}/{key}")
        ids.add(key)
        row.update(service=service, module=module, suite=suite, status="runnable")
        if not scenario:
            # 同包 data.json 的入参也是已审核调用条件，修改后必须重新对账。
            row["data_digest"] = api.canonical_fingerprint(package_data.get(key, {}))
        used, known_rules = set(), set()
        http_steps = [step for step in row["operations"] if step.get("kind") != "component"]
        for step in http_steps:
            package, role = _resolve(state, step, None if scenario else (service, module))
            used.add(step["endpoint_id"])
            participants.add(step["service"])
            if role == "requires_mock" and not row.get("requires_mock"):
                raise ValueError(f"缺少与项目 Mock 对应的场景条件：{key}")
            known_rules.update(k for k, ref in package["rules"].items() if ref["endpoint_id"] == step["endpoint_id"])
        rules = row.get("design_rule_ids", [])
        declared = set(ref.get("rules", [])) if (ref := detail.get("cases", {}).get(key)) else set(rules)
        involved = {rid for rid, rule_ref in package["rules"].items() if rule_ref["endpoint_id"] in used}
        if set(rules) - known_rules or not set(rules) <= declared or not set(rules) <= involved:
            raise ValueError(f"用例引用了不属于本次调用的分支：{key}")
        link = {"file": row["file"], "function": row["function"], "rules": list(rules)}
        # 兼容旧项目已有的包初始化文件；发布封印和收集预检会逐个核验，无需复制到每个用例。
        dependencies = sorted(path for path in row.get("dependencies", ()) if not path.endswith("/__init__.py"))
        if dependencies:
            link["dependencies"] = dependencies
        if scenario:
            if service not in row["services"] or not rules:
                raise ValueError(f"场景须绑定主服务和已验收分支：{scope}/{key}")
            links[key] = link
            continue
        cases = detail["cases"]
        ref = cases.get(key)
        if ref is None:
            if not updating or not rules:
                raise ValueError(f"新增用例必须关联原始设计规则：{key}")
            write = (candidate_metadata(root) or {}).get("write_scenarios", {}).get(key)
            if write is None:
                raise ValueError(f"新增用例必须关联原始设计规则：{key}")
            ref = cases[key] = {"endpoint_id": detail["rules"][rules[0]]["endpoint_id"],
                                "rules": list(rules), "write_input_digest": api.canonical_fingerprint(write)}
        from .business_render import API_CONTRACT_SCENARIOS

        if ref.get("scenario") not in API_CONTRACT_SCENARIOS:
            raise ValueError(f"API 业务包只交付 API 契约层用例，场景业务结果分支不得出现在可执行脚本：{key}")
        if ref["endpoint_id"] not in used or set(ref["rules"]) - set(rules):
            raise ValueError(f"用例的接口或设计分支绑定不完整：{key}")
        evidence.bind_case(row, ref, key in fresh)
        if ref.get("assertion_digest") and not any(
            step["endpoint_id"] == ref["endpoint_id"] and api.canonical_fingerprint(step["assertions"]) == ref["assertion_digest"]
            for step in row["operations"]
        ):
            raise ValueError(f"用例不能丢失已确认的业务断言：{key}")
        if ref.get("write_digest"):
            actual = [[step.get("step_id"), step.get("endpoint_id"), step["assertions"]] for step in row["operations"] if step.get("kind") != "component"]
            if api.canonical_fingerprint(actual) != ref["write_digest"]:
                raise ValueError(f"写入场景的步骤、回查或恢复断言已改变：{key}")
        if key in detail["pending_cases"]:
            if not updating or key not in fresh:
                raise ValueError(f"待确认用例需先补充分支证据再审核：{key}")
            detail["pending_cases"].pop(key)
        if updating:
            ref.update(link)
        elif any(ref.get(field) != value for field, value in link.items()):
            raise ValueError(f"用例脚本定位与索引不一致：{key}")
    if scenario:
        expected = {"services": sorted(participants), "files": files, "cases": links}
        if updating:
            detail.update(expected)
        elif detail != expected:
            raise ValueError(f"场景关联或工件未通过审核：{scope}")
    else:
        if any(detail["cases"][key]["review"]["status"] in evidence.EXECUTABLE for key in fresh - ids):
            raise ValueError(f"业务包缺少查证结论对应的可执行脚本：{scope}")
        if set(detail["runnable_cases"]) - ids:
            raise ValueError(f"业务包遗失已审核用例：{scope}")
        if updating:
            detail.update(files=files, runnable_cases=sorted(ids))
    return rows


def worker_indexes(root, scopes, *, reviews=None):
    from .target_generation import candidate_metadata

    state = api._state(root)
    reviews = reviews or {}
    if reviews.keys() - set(scopes):
        raise ValueError("查证结论超出本次审核范围")
    reopened = (candidate_metadata(root) or {}).get("pending_review_cases", {})
    for scope in scopes:
        suite = "e2e" if scope.startswith("scenario:") else "api"
        service, module = scope.removeprefix("scenario:").split("/", 1)
        records = reviews.get(scope, [])
        if records and suite != "api":
            raise ValueError("逐用例补证仅接受已冻结的 API 业务包")
        if scope in reopened and {row["case_id"] for row in records} != set(reopened[scope]):
            raise ValueError(f"查证范围与本批待补用例不一致：{scope}")
        _analyze(root, state, service, module, suite, updating=True, reviews=records)
    return indexes(state)


def selected_cases(root, *, suite, service=None, module=None, scenario=None, geometry=False):
    state = api._state(root)
    if suite in {"api", "all"}:
        _require_current(state)
    rows = []
    if suite in {"api", "all"}:
        for name, data in state["services"].items():
            if service and service != name:
                continue
            if not module:
                for key, route in data.get("excluded", {}).items():
                    role = data["roles"][key]
                    rows.append({"id": key, "suite": "api", "service": name, "module": "", "status": role["role"],
                                 "reason": role["reason"], "operations": [{"service": name, **route}]})
            for package, detail in data["modules"].items():
                if module and package != module:
                    continue
                rows.extend(_analyze(root, state, name, package, "api", geometry=geometry))
                for key, reason in detail["pending_cases"].items():
                    ref = detail["cases"][key]
                    route = detail["endpoints"][ref["endpoint_id"]]
                    rows.append({"id": key, "suite": "api", "service": name, "module": package,
                                  "status": "pending", "reason": reason,
                                  **({"characterization": True} if ref.get("review", {}).get("status") == "characterization" else {}),
                                  "operations": [{"service": name, "method": route["method"], "path": route["path"]}]})
    if suite in {"e2e", "all"}:
        version = base._load(root.parent, root)
        stale = version["seal"].get("stale_scenarios", {})
        for scope in state.get("scenarios", {}):
            name, package = scope.split("/", 1)
            if (service and service != name) or (scenario and package != scenario):
                continue
            if scope in stale:
                raise ValueError(f"业务场景依赖已变化，须先复核：{scope}")
            rows.extend(_analyze(root, state, name, package, "e2e", geometry=geometry))
    if not rows:
        raise DevflowError("TARGET_NOT_FOUND", "未找到指定的服务、业务包或场景", ExitCode.NOT_FOUND)
    return rows


def check(root, suite, service=None, module=None, scenario=None, *, strict=False, geometry=False):
    from .coverage_review import coverage_summary

    state = api._state(root)
    _require_current(state)
    if api._read(root / api.COVERAGE) != api.yaml.safe_load(indexes(state)[api.COVERAGE]):
        raise ValueError("覆盖索引与已审核业务包不一致")
    rows = selected_cases(root, suite=suite, service=service, module=module, scenario=scenario, geometry=geometry)
    pending = [item for item in rows if item["status"] == "pending" or item.get("characterization")]
    if pending and strict:
        raise ValueError(f"完整覆盖仍有 {len(pending)} 条未决用例：{pending[0]['id']}")
    result = {}
    if suite in {"api", "all"}:
        count = sum(row["suite"] == "api" and row["status"] not in api.MOCK_SUPPORT_ROLES for row in rows)
        result["api"] = {"ok": True, "status": "pending" if pending else "runnable", "pending": pending,
                         "case_count": count, "coverage": coverage_summary(state, service=service, module=module),
                         "scenario_business_result": coverage_summary(state, service=service, module=module)["scenario_business_result"],
                         "runnable_count": sum(row["suite"] == "api" and row["status"] == "runnable" for row in rows),
                         "diagram_geometry": {key: "passed" if geometry else "not_run" for key in state["services"]}}
    if suite in {"e2e", "all"}:
        result["e2e"] = [{"name": row["module"], "id": row["id"], "services": row["services"], "status": "ready"}
                         for row in rows if row["suite"] == "e2e"]
    return result
