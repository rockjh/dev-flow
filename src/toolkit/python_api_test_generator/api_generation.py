"""离线生成和检查按服务分包的 Python API 用例。"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import re
import subprocess
from codecs import BOM_UTF8
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory

import yaml

from ..biz_flow_doc_generator.git import _run, committed_text, git_info
from .case_assertions import case_completion_errors, contract_assertion_errors, query_assertion_errors, success_assertion_errors
from .design_rules import _schema_request_errors, apply_to_contracts, build_rules, discover, understanding_errors
from .parse_openapi import (
    business_case_title, canonical_fingerprint, extract, generate_module_map, inferred_scenario_matrix, load_document,
    local_components, module_tag, partition_manifest, render_module_document, request_body_schema, seed_contract_cases,
)
from ..core.artifacts import io_path
from ..core.errors import DevflowError
from ..core.redaction import redact
from .api_render import (
    _data_strings, case_function, endpoint_assets, facade_operations, operation_name, package_id,
    load_diagram_data_sources, render_api, render_case, render_endpoint_diagram, safe_route, test_footer, test_header,
)

STATE = "contracts/generation-state.yaml"
LOCK = "contracts/qa-lock.yaml"
COVERAGE = "contracts/coverage.yaml"
MODULE_MAP = "contracts/module-map.yaml"
PROFILES = {"contract-draft", "full-matrix"}
MOCK_SUPPORT_ROLES = {"test_support", "excluded"}


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _path(root, relative):
    posix = PurePosixPath(relative)
    if posix.is_absolute() or not posix.parts or ".." in posix.parts or "\\" in relative or ":" in relative:
        raise ValueError(f"无效的 QA 相对路径 {relative!r}")
    target = root.joinpath(*posix.parts)
    if target.resolve() != target:
        raise ValueError(f"QA 路径含符号链接 {relative!r}")
    return target


def _read(path, *, optional=False):
    if optional and not path.exists():
        return {}
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"{path.name} 必须是映射")
    return parsed


def _yaml(payload):
    return yaml.safe_dump(payload, allow_unicode=True, sort_keys=False).encode("utf-8")


def _json(payload):
    return (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _business_data(root, relative):
    def unique(pairs):
        values = dict(pairs)
        if len(pairs) != len(values):
            raise ValueError(f"业务数据有重复键：{relative}")
        return values

    def invalid_constant(_value):
        raise ValueError(f"业务数据包含非有限数字：{relative}")

    content = json.loads(_path(root, relative).read_bytes().decode("utf-8"), object_pairs_hook=unique,
                         parse_constant=invalid_constant)
    if not isinstance(content, dict) or any(
        not isinstance(row, dict) or set(row) != {"request", "expected"}
        or not isinstance(row["request"], dict) or not isinstance(row["expected"], list)
        for row in content.values()
    ):
        raise ValueError(f"业务数据必须按用例 ID 提供 request 和 expected：{relative}")
    return content


def load_case_data(qa_root, case):
    """只读取已绑定到用例本身、与测试脚本同级的业务数据。"""
    reference = case.get("data")
    if not isinstance(reference, dict) or set(reference) != {"file", "key"} or reference["key"] != case["id"]:
        raise ValueError("API 用例的业务数据引用缺失或未绑定稳定用例 ID")
    file = reference["file"]
    script = case.get("python", {}).get("file", "")
    if (not isinstance(file, str) or not file.startswith("api/") or not file.endswith("-业务数据.json")
            or PurePosixPath(file).parent != PurePosixPath(script).parent):
        raise ValueError("API 用例业务数据必须与脚本同级")
    data = _business_data(Path(qa_root).resolve(), file)
    if case["id"] not in data:
        raise ValueError(f"业务数据 {file} 缺少用例 {case['id']}")
    return data[case["id"]]


def _state(qa_root):
    state = _read(_path(qa_root, STATE), optional=True)
    if not state:
        if _path(qa_root, LOCK).exists():
            raise ValueError("QA 锁缺少生成状态")
        return {"version": 1, "services": {}}
    from .business import BUSINESS_SCHEMA

    if state.get("layout") == "business" and state.get("business_schema") != BUSINESS_SCHEMA:
        raise ValueError("旧版 Python API 业务资产 schema 不是当前版本；不支持读取或转换，请在运行时之外归档旧资产后重新初始化并生成")
    lock = _read(_path(qa_root, LOCK))
    if state.get("version") != 1 or not isinstance(state.get("services"), dict) or lock.get("generation_state_fingerprint") != canonical_fingerprint(state):
        raise ValueError("QA 锁与生成状态不一致")
    return state


def _commit_paths(repo, old, new):
    result = {"added": [], "changed": [], "deleted": []}
    if old and old != new:
        if not re.fullmatch(r"[0-9a-f]{40,64}", old):
            raise ValueError("增量基线不是固定提交")
        _run(repo, "rev-parse", "--verify", old + "^{commit}")
        items = _run(repo, "diff", "--name-status", "--no-renames", "-z", old, new, "--", ".", ":(exclude)qa/**").split("\0")
        for status, filename in zip(items[0::2], items[1::2]):
            result[{"A": "added", "D": "deleted"}.get(status, "changed")].append(filename)
    return result


def _freeze(qa_root, working, openapi, module_map, design_files, source_root, commit, previous, frozen_source, data_controls,
            *, frozen_openapi):
    repo = Path(source_root).resolve() if source_root else next((p for p in qa_root.parents if (p / ".git").exists()), None)
    if repo is not None and not (repo / ".git").exists():
        raise ValueError("指定的业务源码根没有 Git 证据")
    if repo is None and (commit or previous.get("commit")):
        raise ValueError("生成目标缺少可解析的 Git 仓库")
    info = git_info(repo, (commit + "^{commit}") if commit else None) if repo else None
    changes = _commit_paths(repo, previous.get("commit"), info.target) if info else {"added": [], "changed": [], "deleted": []}
    frozen_source = Path(frozen_source).resolve() if frozen_source else None
    if frozen_source and not repo:
        raise ValueError("已冻结源码需要绑定业务 Git 仓库")
    evidence_root = repo or qa_root.parent
    snapshot = working / "inputs"
    snapshot.mkdir()
    aliases = {}

    def copy_input(path, *, design=False):
        path = Path(path).absolute()
        if frozen_source and path.is_relative_to(frozen_source):
            relative = path.relative_to(frozen_source).as_posix()
            content = committed_text(repo, info.target, relative)
        elif path.is_relative_to(evidence_root):
            relative = path.relative_to(evidence_root).as_posix()
            if info and not (design and frozen_source and relative.startswith("docs/biz-flow/")):
                content = committed_text(repo, info.target, relative)
            else:
                content = path.read_text(encoding="utf-8-sig")
        elif design and frozen_source:
            parts = path.parts
            relative = "docs/biz-flow/" + (Path(*parts[parts.index("biz-flow") + 1:]).as_posix() if "biz-flow" in parts else path.name)
            content = path.read_text(encoding="utf-8-sig")
        elif repo:
            raise ValueError(f"Git 生成输入不在业务仓库 {path.name!r}")
        else:
            relative = path.name
            content = path.read_text(encoding="utf-8-sig")
        destination = _path(snapshot, relative)
        if destination in aliases and aliases[destination] != path:
            raise ValueError(f"生成输入路径冲突 {relative!r}")
        aliases[destination] = path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content.removeprefix("\ufeff"), encoding="utf-8", newline="")
        return destination

    if not design_files:
        if info:
            paths = _run(repo, "ls-tree", "-r", "--name-only", "-z", info.target, "--", "docs/biz-flow").split("\0")
            for item in paths:
                if item.endswith(".md"):
                    copy_input(repo / item)
            design_files = discover(snapshot).files
        else:
            design_files = tuple(copy_input(item) for item in discover(evidence_root).files)
    else:
        design_files = tuple(copy_input(item, design=True) for item in design_files)
    if not design_files:
        raise ValueError("缺少已验收业务设计，请指定 design_files")
    if info:
        tree = _run(repo, "ls-tree", "-r", "-z", info.target).split("\0")
        tree = "\0".join(entry for entry in tree if entry and not entry.partition("\t")[2].startswith("qa/"))
        source = {"commit": info.target, "source_digest": _sha(tree.encode("utf-8"))}
    else:
        source = {"commit": None}
    if data_controls is not None and not info:
        raise ValueError("数据控制需要业务仓库的固定 Git 提交")
    controls = copy_input(data_controls) if data_controls is not None else None
    if frozen_openapi is None:
        spec = copy_input(openapi)
    else:
        spec = working / "openapi.json"
        # 解析器需要无 BOM 的 UTF-8，输入摘要仍按原始字节计算。
        spec.write_bytes(frozen_openapi.removeprefix(BOM_UTF8))
    return snapshot, spec, copy_input(module_map) if module_map else None, design_files, source, changes, controls


def _check_single_file_refs(value):
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            raise ValueError("QA OpenAPI 单文件协议不允许外部 $ref")
        for child in value.values():
            _check_single_file_refs(child)
    elif isinstance(value, list):
        for child in value:
            _check_single_file_refs(child)


def _relativize_design(document, snapshot):
    # 旧解析器以绝对路径派生 ID。用相对证据路径和内容替换临时目录引起的变化。
    original = str(snapshot)
    evidence_paths = {
        item["path"]: Path(item["path"]).relative_to(snapshot).as_posix()
        for item in document.get("documents", []) if Path(item["path"]).is_relative_to(snapshot)
    }

    def relative(value):
        if isinstance(value, str):
            for absolute, logical in evidence_paths.items():
                value = value.replace(absolute, logical)
            return value.replace(original + "\\", "").replace(original + "/", "").replace(snapshot.as_posix() + "/", "")
        if isinstance(value, list):
            return [relative(item) for item in value]
        if isinstance(value, dict):
            return {key: relative(item) for key, item in value.items()}
        return value

    result = relative(document)
    generated_ids = {}
    for item in result.get("rules", []):
        old_id = item["id"]
        if re.fullmatch(r"(?:DESIGN|BRANCH)-[0-9a-f]{12}", old_id):
            source = item.get("evidence", {})
            identity = [source.get("file"), item.get("endpoint_id"), item.get("branch_condition"), item.get("content") or source.get("quote"), source.get("line")]
            generated_ids[old_id] = old_id.split("-", 1)[0] + "-" + canonical_fingerprint(identity)[:12]
    for item in result.get("understanding", []):
        old_id = item.get("rule_id", "")
        if old_id.startswith("UNKNOWN-DESIGN-"):
            generated_ids[old_id] = "UNKNOWN-DESIGN-" + canonical_fingerprint({key: value for key, value in item.items() if key != "rule_id"})[:12]
    for item in result.get("flow_candidates", []):
        old_id = item.get("id", "")
        if old_id.startswith("FLOW-CANDIDATE-"):
            generated_ids[old_id] = "FLOW-CANDIDATE-" + canonical_fingerprint([
                generated_ids.get(step.get("rule_id"), step.get("rule_id")) for step in item.get("steps", [])
            ])[:12]

    def remap(value):
        if isinstance(value, str):
            for old, new in generated_ids.items():
                value = value.replace(old, new)
        elif isinstance(value, list):
            return [remap(item) for item in value]
        elif isinstance(value, dict):
            return {remap(key): remap(item) for key, item in value.items()}
        return value

    result = remap(result)
    result["design_fingerprint"] = canonical_fingerprint(result.get("documents", []))
    return result


def _mapping(manifest, mapping):
    if not isinstance(mapping.get("modules"), list):
        raise ValueError("模块映射缺少 modules 清单")
    by_id, old_ids, entries = {}, {}, []
    for entry in mapping["modules"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError("模块映射必须声明字符串 id")
        raw_id = entry["id"]
        module = package_id(raw_id)
        if module in by_id:
            raise ValueError(f"Python 模块名 {module!r} 冲突，候选为 {by_id[module]['id']!r}、{raw_id!r}")
        by_id[module] = entry
        source_id = raw_id.replace("_", "-")
        old_ids[source_id] = module
        entries.append({**entry, "id": source_id})
    grouped = partition_manifest(manifest, {**mapping, "modules": entries})
    return by_id, {old_ids[old]: endpoints for old, endpoints in grouped.items()}


def _protocol_cases(endpoint, rules, profile):
    cases = seed_contract_cases(endpoint, profile)
    if profile == "contract-draft" and "415" in endpoint["responses"]:
        cases.extend(case for case in seed_contract_cases(endpoint, "full-matrix")
                     if case["id"].endswith("_INVALID_CONTENT_TYPE"))
    examples = [rule for rule in rules if rule["endpoint_id"] == endpoint["id"]
                and rule.get("scenario") in {"success", "normal"} and isinstance(rule.get("request"), dict)]
    _, schema = request_body_schema(endpoint)
    properties = schema.get("properties", {})
    for case in cases:
        request = case["request"]
        repairs = []
        for rule in examples:
            example = rule["request"]
            for field, value in request.get("path_parameters", {}).items():
                replacement = example.get("path_parameters", {}).get(field)
                if value == f"review-{field}" and isinstance(replacement, (str, int)):
                    parameter_schema = next((item.get("schema", {}) for item in endpoint["parameters"] if item.get("in") == "path" and item.get("name") == field), {})
                    if not _schema_request_errors(replacement, parameter_schema, field):
                        request["path_parameters"][field] = replacement
                        repairs.append({"field": f"path_parameters.{field}", "evidence": rule["evidence"]})
            body = request.get("body")
            positive_body = example.get("body")
            if isinstance(body, dict) and isinstance(positive_body, dict):
                for field, value in body.items():
                    minimum = properties.get(field, {}).get("minProperties", 0)
                    replacement = positive_body.get(field)
                    if isinstance(value, dict) and len(value) < minimum and isinstance(replacement, dict) and len(replacement) >= minimum:
                        body[field] = replacement
                        repairs.append({"field": f"body.{field}", "evidence": rule["evidence"]})
        if repairs:
            case["request_value_evidence"] = repairs
            if case.get("review_reasons") and "review-" not in json.dumps(request) and case.get("assertions") and not case.get("review_reason"):
                case.update({"status": "runnable", "review_required": False})
                case.pop("review_reasons", None)
                case.pop("manual_confirmation", None)
    return cases


def _stage_contracts(staging, manifest, mapping, rules, profile, mock_roles, *, partition=None):
    # 规则合并器只认 contracts/modules。仅在临时目录使用该布局，不初始化测试运行器配置。
    legacy = staging / "contracts"
    by_id, grouped = partition if partition is not None else _mapping(manifest, mapping)
    business_rules = [rule for rule in rules.get("rules", [])
                      if mock_roles.get(rule["endpoint_id"], {}).get("role") not in MOCK_SUPPORT_ROLES]
    rule_owner = {rule["id"]: next((module for module, endpoints in grouped.items() if any(endpoint["id"] == rule["endpoint_id"] for endpoint in endpoints)), "") for rule in business_rules}
    flows = []
    for flow in rules.get("flows", []):
        owners = {rule_owner.get(step.get("rule_id"), "") for step in flow.get("steps", [])}
        if len(owners) != 1 or "" in owners:
            flow["python_pending"] = "跨模块或无法归属的流程需要在 E2E 绑定"
        else:
            flows.append(flow)
    for module, endpoints in sorted(grouped.items()):
        directory = legacy / "modules" / module
        directory.mkdir(parents=True)
        cases = []
        for endpoint in endpoints:
            endpoint["module"] = module
            endpoint["scenario_matrix"] = inferred_scenario_matrix(endpoint)
            if mock_roles.get(endpoint["id"], {}).get("role") not in MOCK_SUPPORT_ROLES:
                cases.extend(_protocol_cases(endpoint, business_rules, profile))
        (directory / "endpoints.yaml").write_bytes(_yaml({"module": module, "endpoints": endpoints}))
        (directory / "cases.yaml").write_bytes(_yaml({"module": module, "cases": cases}))
    design = staging / "constraints" / "design-rules.yaml"
    design.parent.mkdir()
    design.write_bytes(_yaml(rules))
    apply_to_contracts(legacy, {**rules, "rules": business_rules, "flows": flows})
    return by_id, grouped, legacy, _read(design)


def _pending(case, reason, evidence=None):
    case["status"] = "draft"
    case["review_required"] = True
    case["review_reason"] = reason
    case.setdefault("manual_confirmation", {"automation_blocker": reason, "search_records": evidence or []})
    case.pop("python", None)


def _design_request_blockers(case, endpoint, rules):
    raw = case.get("request", {})
    headers = {name.casefold(): value for name, value in raw.get("headers", {}).items()}
    reasons = []
    negative_protocol = case.get("scenario") in {"validation", "authentication", "authorization", "file"}
    for parameter in endpoint["parameters"]:
        name = parameter["name"]
        value = headers.get(name.casefold())
        if parameter.get("in") == "header" and value is not None and "{{" not in str(value) and "${" not in str(value) and not negative_protocol:
            reasons.extend(_schema_request_errors(value, parameter.get("schema", {}), f"Header {name}"))
    for rule in rules:
        condition = str(rule.get("condition", ""))
        if re.search(r"(?:same\s+idempotency\s+key|(?:复用|重复|相同).{0,8}幂等键)", condition, re.IGNORECASE):
            reasons.append("需要首次请求、同一合法幂等键、不同请求体和清理回执")
        elif raw.get("path_parameters") and re.search(r"\b(?:owned|exists?|does\s+not\s+exist|already\s+running)\b|(?:归属|已存在|不存在|处于)", condition, re.IGNORECASE):
            reasons.append("路径资源的归属、存在状态或恢复条件缺少可执行 fixture 证据")
    return reasons


def _data_controls_by_case(controls_path, snapshot, source, service, legacy, rules, modules):
    if controls_path is None:
        return {}
    from .data_controls import validate_data_controls

    document = _read(controls_path)
    if set(document) != {"version", "cases"} or document["version"] != 1 or not isinstance(document["cases"], dict):
        raise ValueError("数据控制输入需要 version: 1 和按 service/module/case_id 索引的 cases 映射")
    rule_index = {rule["id"]: rule for rule in rules["rules"]}
    case_index = {
        f"{service}/{module}/{case['id']}": case
        for module in modules for case in _read(legacy / "modules" / module / "cases.yaml")["cases"]
    }
    file_evidence = {"source_file": controls_path.relative_to(snapshot).as_posix(),
                     "source_sha256": _sha(controls_path.read_bytes()), "source_commit": source["commit"]}
    controls = {}
    for identity, row in document["cases"].items():
        case = case_index.get(identity)
        if case is None:
            raise ValueError(f"数据控制无法匹配用例 {identity!r}")
        if not isinstance(row, dict) or set(row) != {"evidence", "data_controls"} or not isinstance(row["evidence"], dict):
            raise ValueError(f"数据控制缺少声明或设计证据 {identity!r}")
        evidence = row["evidence"]
        rule_id = evidence.get("rule_id")
        rule = rule_index.get(rule_id)
        quote = evidence.get("quote")
        if (set(evidence) != {"rule_id", "file", "line", "quote"} or not rule
                or rule_id not in case.get("design_rule_ids", []) or rule["endpoint_id"] != case["endpoint_id"]
                or not isinstance(quote, str) or not quote.strip()
                or not any(evidence["file"] == record.get("file") and evidence["line"] == record.get("line")
                           and quote in str(record.get("quote", ""))
                           for record in [rule["evidence"], *rule.get("diagram_evidence", [])])):
            raise ValueError(f"数据控制证据与已冻结的同一业务分支不匹配 {identity!r}")
        validated = validate_data_controls(row["data_controls"])
        if not any(validated.values()):
            raise ValueError(f"数据控制声明为空 {identity!r}")
        controls[identity] = {"data_controls": validated, "data_control_evidence": {**evidence, **file_evidence}}
    return controls


def _module_artifacts(legacy, service, module, metadata, manifest, rules, controls, operation_names, mock_roles, *, data_sources=None):
    old = legacy / "modules" / module
    target = f"contracts/{service}/{module}"
    workspace = operation_names is not None
    api = f"api/{service}/api.py" if workspace else f"services/{service}/{module}/api.py"
    tests = f"api/{service}/{module}" if workspace else f"tests/api/{service}/{module}"
    stamp = {"version": 1, "service": service, "service_id": service, "module": module, "module_id": module, "swagger_tag": module_tag(metadata)}
    endpoints_manifest = _read(old / "endpoints.yaml")
    cases_manifest = _read(old / "cases.yaml")
    logic = _read(old / "logic.yaml")
    flows = _read(old / "flows.yaml")
    exclusions = _read(old / "exclusions.yaml", optional=True)
    endpoints = endpoints_manifest["endpoints"]
    cases = cases_manifest["cases"]
    by_endpoint = {endpoint["id"]: endpoint for endpoint in endpoints}
    if len(by_endpoint) != len(endpoints):
        raise ValueError(f"{service}/{module} 接口 ID 冲突")
    names = {}
    scripts, data_by_file, business_paths = {}, {}, {}
    for endpoint in endpoints:
        safe_route(endpoint["path"])
        role = mock_roles.get(endpoint["id"], {}).get("role")
        endpoint.update({"service_id": service, "module_id": module})
        if role:
            endpoint["mock_role"] = role
        if role == "excluded":
            continue
        name = operation_name(endpoint)
        binding = {"file": api, "function": operation_names[endpoint["id"]] if workspace else name}
        endpoint["python"] = binding
        if role == "test_support":
            continue
        if name in names:
            raise ValueError(f"Python 操作名 {name!r} 冲突，候选为 {names[name]}、{endpoint['id']}")
        names[name] = endpoint["id"]
        if workspace:
            binding.update(endpoint_assets(service, module, endpoint))
            data_file = binding["data_file"]
            folded = data_file.casefold()
            if folded in business_paths:
                raise ValueError(f"{service}/{module} 业务名称冲突：{business_paths[folded]}、{endpoint['id']}（{data_file}）")
            business_paths[folded] = endpoint["id"]
            data_by_file[data_file] = {}
        file = binding.get("test_file", f"{tests}/test_{name}.py")
        scripts[file] = test_header(service, module, name, workspace=workspace)
    branch_confirmations = {item["rule_id"]: item for item in rules.get("manual_confirmations", [])}
    design_rules = {item["id"]: item for item in rules.get("rules", [])}
    ruled_flows = {rule: flow for flow in rules.get("flows", []) for rule in flow.get("design_rule_ids", [])}
    fixtures = {}
    runnable = set()
    for flow in flows["flows"]:
        flow.update({"status": "draft", "review_required": True, "review_reason": "需要同一运行中的顺序、捕获值与清理回执"})
    case_ids = set()
    python_names = set()
    for case in cases:
        case.update({"service_id": service, "module_id": module})
        case_id = case["id"]
        case.update(controls.get(f"{service}/{module}/{case_id}", {}))
        if case_id in case_ids or case["endpoint_id"] not in by_endpoint:
            raise ValueError(f"{service}/{module} 用例重复或接口不明 {case_id}")
        case_ids.add(case_id)
        endpoint = by_endpoint[case["endpoint_id"]]
        rule_ids = case.get("design_rule_ids", [])
        if rule_ids and case.get("scenario") == "business_error":
            title = business_case_title(endpoint, "business_error", f"业务错误 {'、'.join(rule_ids)}")
            case.update({"title": title, "description": f"核对{title}的业务结果。"})
        evidence = case.get("design_evidence", []) or [endpoint["evidence"]]
        reasons = [reason for rule in rule_ids for reason in branch_confirmations.get(rule, {}).get("reasons", [])]
        if endpoint.get("mock_role") == "requires_mock" and not case.get("mock_controls"):
            reasons.append("用例缺少已核实的 Mock 生命周期映射")
        if rule_ids:
            reasons.extend(_design_request_blockers(case, endpoint, [design_rules[rule] for rule in rule_ids]))
        for rule in rule_ids:
            flow = ruled_flows.get(rule)
            if flow:
                reasons.append(flow.get("python_pending", f"用例依赖有序流程 {flow['id']} 的关联数据、最终状态和清理回执"))
        if case.get("review_required") or case.get("manual_confirmation") or case.get("status") != "runnable":
            reasons.append(case.get("review_reason") or "需要确认请求值、业务前置条件或精确断言")
        else:
            reasons.extend([*case_completion_errors(case), *success_assertion_errors(case),
                            *query_assertion_errors(case), *contract_assertion_errors(case)])
        if reasons:
            _pending(case, "；".join(dict.fromkeys(reasons)), evidence)
            continue
        name = case_function(case_id)
        binding = endpoint["python"]
        file = binding.get("test_file", f"{tests}/test_{binding['function']}.py")
        business_data = data_by_file[binding["data_file"]] if workspace else None
        if (file, name) in python_names:
            raise ValueError(f"Python 测试函数名冲突 {case_id!r}")
        python_names.add((file, name))
        case["python"] = {"file": file, "function": name}
        pending_fixtures = {}
        try:
            source = render_case(case, endpoint, service, module, pending_fixtures, business_data)
        except (TypeError, ValueError) as exc:
            case.pop("fixture_paths", None)
            _pending(case, str(exc), evidence)
        else:
            scripts[file] += source
            fixtures.update(pending_fixtures)
            runnable.add(case_id)
    endpoints_manifest.update({**stamp, "name": metadata.get("name") or module, "source": manifest["source"]})
    # 旧组件提取器以集合去重，排序后才把组件写进有字节指纹的契约。
    components = {kind: dict(sorted(items.items())) for kind, items in local_components(manifest, endpoints).items()}
    targets = {
        "endpoints.yaml": endpoints_manifest,
        "cases.yaml": cases_manifest,
        "logic.yaml": logic,
        "flows.yaml": flows,
        "exclusions.yaml": {"exclusions": [], **exclusions},
        "definitions.yaml": {"definitions": components.get("schemas", {})},
        "parameters.yaml": {"definitions": components.get("parameters", {}), "parameters": [{"endpoint_id": item["id"], "items": item["parameters"]} for item in endpoints if item["parameters"]]},
        "responses.yaml": {"definitions": components.get("responses", {}), "responses": [{"endpoint_id": item["id"], "items": item["responses"]} for item in endpoints if item["responses"]]},
        "fixtures-manifest.yaml": {"fixtures": [{"path": path, "sha256": _sha(payload), "size": len(payload), "case_ids": [case["id"] for case in cases if path in case.get("fixture_paths", [])]} for path, payload in sorted(fixtures.items())]},
    }
    artifacts = {f"{target}/{path}": _yaml({**document, **stamp}) for path, document in targets.items()}
    if workspace:
        artifacts.update({path: _json(payload) for path, payload in data_by_file.items()})
        for endpoint in endpoints:
            if endpoint.get("mock_role") in MOCK_SUPPORT_ROLES:
                continue
            binding = endpoint["python"]
            graph_cases = [case for case in cases if case.get("data", {}).get("file") == binding["data_file"]]
            artifacts[binding["diagram_file"]] = render_endpoint_diagram(service, endpoint, graph_cases, data_sources=data_sources).encode("utf-8")
        footer = test_footer(service, module)
        scripts = {path: script + footer for path, script in scripts.items()}
    else:
        artifacts[f"{target}/CASES.md"] = render_module_document(metadata, endpoints, cases, manifest).encode("utf-8")
        artifacts[api] = render_api(service, endpoints).encode("utf-8")
    artifacts.update({path: script.encode("utf-8") for path, script in scripts.items()})
    artifacts.update(fixtures)
    return artifacts, {
        "name": stamp["swagger_tag"],
        "endpoints": {endpoint["id"]: canonical_fingerprint(endpoint) for endpoint in endpoints},
        "cases": {case["id"]: canonical_fingerprint(case) for case in cases},
        "case_document_fingerprint": canonical_fingerprint({**cases_manifest, **stamp}),
        "runnable_cases": sorted(runnable),
        "pending_cases": {case["id"]: case.get("review_reason", "待确认") for case in cases if case["id"] not in runnable},
        "files": {path: _sha(payload) for path, payload in sorted(artifacts.items())},
    }


def _design_path(service, workspace):
    return f"{'contracts' if workspace else 'constraints'}/{service}/design-rules.yaml"


def _is_initializer(path):
    """识别旧生成器创建的服务、模块及根目录初始化文件。"""
    parts = PurePosixPath(path).parts
    if not parts or parts[-1] != "__init__.py":
        return False
    return (parts[0] == "api" and len(parts) in {2, 3, 4}
            or parts[0] == "services" and len(parts) in {2, 3, 4}
            or parts[:2] == ("tests", "api") and len(parts) in {3, 4, 5})


def _unsealed_initializers(qa_root, service, workspace):
    """旧根级和旧布局的服务级空初始化文件未入生成状态，只能按固定内容和位置识别。"""
    roots = ("api",) if workspace else ("services", "tests/api")
    found = set()
    for root in roots:
        for relative in (f"{root}/__init__.py", f"{root}/{service}/__init__.py"):
            target = qa_root / relative
            if target.is_file() and not target.is_symlink() and target.read_bytes() == b"":
                found.add(relative)
    return found


def _shared_artifacts(service, spec, manifest, mapping, rules, source, workspace, mock_policy):
    mock_files = {}
    if mock_policy is not None:
        path = f"contracts/{service}/mock-controls.yaml"
        payload = _yaml(mock_policy)
        mock_files[path] = payload
        rules = {**rules, "mock_policy": {"file": path, "sha256": _sha(payload)}}
    return {
        manifest["source"]["file"]: spec,
        _design_path(service, workspace): _yaml({**rules, "service_id": service, "source_snapshot": source}),
        f"contracts/{service}/module-map.yaml": _yaml(mapping),
        **mock_files,
    }


def _coverage(state):
    records = []
    for service_id, service in sorted(state["services"].items()):
        for module, detail in sorted(service["modules"].items()):
            records.append({"service_id": service_id, "module_id": module, "name": detail["name"],
                            "endpoint_count": len(detail["endpoints"]), "case_count": len(detail["cases"]),
                            "runnable_count": len(detail["runnable_cases"]), "pending": detail["pending_cases"],
                            "cases_file": f"contracts/{service_id}/{module}/cases.yaml"})
    return {"version": 1, "modules": records, "generation_status": "draft" if any(record["pending"] for record in records) else "runnable"}


def _index(state):
    return {"version": 1, "services": {service: {"source": value["source"], "file": f"contracts/{service}/module-map.yaml", "modules": sorted(value["modules"])} for service, value in sorted(state["services"].items())}}


def _state_files(state):
    if state.get("layout") == "business":
        from .business import indexes
        return indexes(state)
    return {
        STATE: _yaml(state),
        LOCK: _yaml({"version": 1, "generation_state_fingerprint": canonical_fingerprint(state)}),
        COVERAGE: _yaml(_coverage(state)),
        MODULE_MAP: _yaml(_index(state)),
        **{f"contracts/{service}/coverage.yaml": _yaml(_coverage({"services": {service: detail}}))
           for service, detail in sorted(state["services"].items()) if detail.get("layout") == "workspace"},
    }


def _verify_diagram_geometry(working, diagrams):
    if not diagrams:
        return True
    from ..core.mermaid import inspect_layout

    batch = [{"id": path, "diagram": payload.decode("utf-8").split("```mermaid\n", 1)[1].removesuffix("```\n")}
             for path, payload in sorted(diagrams.items())]
    report = inspect_layout(working, batch, skill="python-api-test-generator")
    if not report["passed"]:
        failed = [row["id"] for row in report["results"] if not row["passed"]]
        raise ValueError(f"QA 时序图渲染或几何校验失败：{', '.join(failed[:10])}")
    return True


def _shared_inputs(files, workspace):
    return {path: checksum for path, checksum in files.items()
            if not _is_initializer(path) and (not workspace or not path.endswith("/api.py"))}


def _expected_files(service_state):
    files = dict(service_state.get("shared_files", {}))
    for module in service_state.get("modules", {}).values():
        files.update(module["files"])
    return files


def _publish(root, planned, previous_files, *, owned_indexes=()):
    conflicts = []
    for relative, payload in planned.items():
        target = _path(root, relative)
        if target.exists():
            if not target.is_file():
                conflicts.append(relative)
                continue
            current = target.read_bytes()
            if current != payload and relative not in owned_indexes and previous_files.get(relative) != _sha(current):
                conflicts.append(relative)
    if conflicts:
        return conflicts
    for relative, payload in planned.items():
        target = io_path(_path(root, relative))
        if target.is_file() and target.read_bytes() == payload:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, prefix=".qa-", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(payload)
        try:
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return []


def generate_api(qa_root: Path, *, service: str, openapi: Path | None = None, module_map: Path | None = None,
                 module: str | None = None, design_files: Sequence[Path] = (),
                 coverage_profile: str = "contract-draft", incremental: bool = False,
                 source_root: Path | None = None, commit: str | None = None,
                  frozen_source: Path | None = None, data_controls: Path | None = None,
                  allow_pending: bool = False, layout: str = "workspace", verify_geometry: bool = False,
                   frozen_openapi: bytes | None = None, mock_policy: dict | None = None,
                   business_plan=None, accepted_modules=()) -> dict:
    """冻结一个服务的设计和协议，写入契约与测试。冻结协议字节由调用方核验。"""
    try:
        if (openapi is None) == (frozen_openapi is None):
            raise ValueError("必须且只能提供 openapi 路径或 frozen_openapi 字节")
        if frozen_openapi is not None and not isinstance(frozen_openapi, bytes):
            raise ValueError("frozen_openapi 必须是 Git 原始字节")
        if layout not in {"workspace", "legacy", "business"}:
            raise ValueError(f"未知的 API 资产布局 {layout!r}")
        workspace = layout == "workspace"
        if mock_policy is not None and not workspace:
            raise ValueError("Mock 控制只支持独立测试项目布局")
        qa_root = Path(qa_root).resolve()
        service_name = service
        service = package_id(service)
        module = package_id(module) if module is not None else None
        if coverage_profile not in PROFILES:
            raise ValueError(f"不支持覆盖档位 {coverage_profile!r}")
        state = _state(qa_root)
        previous = state["services"].get(service, {})
        if any(item.get("layout", "legacy") != layout for item in state["services"].values()):
            raise ValueError("API 资产布局不同，请先显式迁移原 QA 项目")
        if previous and previous.get("service_name") != service_name:
            raise ValueError(f"Python 服务包 {service!r} 冲突，候选为 {previous['service_name']!r}、{service_name!r}")
        old_owners = _expected_files(previous)
        with TemporaryDirectory(prefix="devflow-python-api-") as temp:
            working = Path(temp).resolve()
            snapshot, spec, mapping_file, designs, source, changes, controls_input = _freeze(
                qa_root, working, openapi, module_map, design_files, source_root, commit,
                previous.get("source", {}), frozen_source, data_controls, frozen_openapi=frozen_openapi,
            )
            document = load_document(spec)
            if frozen_openapi is not None:
                _check_single_file_refs(document)
            manifest = extract(spec, document)
            if not manifest["endpoints"]:
                raise ValueError("OpenAPI 没有可生成的 HTTP 入口")
            if len({endpoint["id"] for endpoint in manifest["endpoints"]}) != len(manifest["endpoints"]):
                raise ValueError("OpenAPI 接口稳定 ID 冲突")
            spec_payload = (json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
            spec_path = f"contracts/{service}/openapi.json"
            input_sha = manifest["source"]["sha256"] if frozen_openapi is None else _sha(frozen_openapi)
            manifest["source"].update({"file": spec_path, "sha256": _sha(spec_payload), "input_sha256": input_sha, **source})
            for endpoint in manifest["endpoints"]:
                endpoint["evidence"]["file"] = spec_path
            mapping = _read(mapping_file) if mapping_file else None
            if layout == "business":
                from .business import generate

                return generate(qa_root, working, service, service_name, state, manifest, snapshot, designs,
                                frozen_source, source, changes, mapping, business_plan, accepted_modules,
                                module, coverage_profile, controls_input, allow_pending)
            if mapping is None:
                mapping = generate_module_map(manifest)
            policy = None
            roles = {}
            design_options = {}
            if mock_policy is not None:
                from .mock_contract import bind_cases, parse_policy

                policy = parse_policy(mock_policy, service, manifest)
                roles = policy["roles"]
                design_options["approved_exclusions"] = [
                    {"method": endpoint["method"], "path": endpoint["path"], "reason": roles[endpoint["id"]]["reason"]}
                    for endpoint in manifest["endpoints"]
                    if roles.get(endpoint["id"], {}).get("role") in MOCK_SUPPORT_ROLES
                ]
            rules, diagnostics = build_rules(snapshot, designs, manifest, **design_options)
            diagnostics.extend(understanding_errors(rules))
            if diagnostics:
                return {"ok": False, "status": "blocked", "diagnostics": redact([str(item).replace(str(snapshot), "<source>") for item in diagnostics]), "pending": []}
            rules = _relativize_design(rules, snapshot)
            metadata, grouped, legacy, rules = _stage_contracts(working, manifest, mapping, rules, coverage_profile, roles)
            controls = _data_controls_by_case(controls_input, snapshot, source, service, legacy, rules, grouped)
            if policy is not None:
                case_rows = {name: [{**row, **controls.get(f"{service}/{name}/{row['id']}", {})}
                                    for row in _read(legacy / "modules" / name / "cases.yaml")["cases"]]
                             for name in grouped}
                for identity, binding in bind_cases(policy, service, case_rows, rules, manifest).items():
                    controls.setdefault(identity, {}).update(binding)
            if module and (module not in grouped or not grouped[module]):
                raise ValueError(f"未知模块 {service}/{module}，候选为 {', '.join(sorted(grouped))}")
            selected = [module] if module else sorted(name for name, endpoints in grouped.items() if endpoints)
            current = dict(previous.get("modules", {})) if module else {}
            if module and any(roles.get(row["id"], {}).get("role") == "test_support"
                              for name, endpoints in grouped.items() if name not in current and name not in selected
                              for row in endpoints):
                raise ValueError("测试支撑操作所在模块尚未生成，请先生成整个服务")
            shared = _shared_artifacts(service, spec_payload, manifest, mapping, rules, source, workspace, policy)
            shared_inputs = {path: _sha(payload) for path, payload in sorted(shared.items())}
            previous_inputs = _shared_inputs(previous.get("shared_files", {}), workspace)
            if module and set(current) - {module} and previous_inputs != shared_inputs:
                raise ValueError("协议、设计或归属发生变化时需重新生成整个服务")
            planned = {**shared}
            operation_names = facade_operations({name: [row for row in endpoints if roles.get(row["id"], {}).get("role") != "excluded"]
                                                 for name, endpoints in grouped.items()}) if workspace else None
            pending = []
            changed_modules, skipped_modules, removed, new, changed_endpoints = [], [], [], [], []
            data_sources = load_diagram_data_sources(qa_root)
            for name in selected:
                if workspace and name == "api":
                    raise ValueError(f"模块 {service}/{name} 与服务共享 api.py 的导入名冲突")
                artifacts, detail = _module_artifacts(legacy, service, name, metadata[name], manifest, rules, controls, operation_names, roles, data_sources=data_sources)
                previous_module = previous.get("modules", {}).get(name, {})
                if previous_module.get("review_bases"):
                    from .api_review import _validated

                    cases_path = f"contracts/{service}/{name}/cases.yaml"
                    if detail["files"][cases_path] != previous_module["review_base_file"]:
                        raise ValueError(f"{service}/{name} 的业务输入与已验收修订需要重新对账")
                    _, review_check = _validated(qa_root, state, service, name)
                    if not review_check["ok"] or previous_inputs != shared_inputs:
                        raise ValueError(f"{service}/{name} 的规则或协议已变化，需要重新核实已验收修订")
                    modified = {path for path in previous_module["files"] if detail["files"].get(path) != previous_module["files"][path]}
                    for path in modified:
                        if (path == cases_path or path.startswith(f"{'api' if workspace else 'tests/api'}/{service}/{name}/")
                                or path.endswith(("/case-reviews.yaml", "/flows.yaml"))):
                            artifacts[path] = _path(qa_root, path).read_bytes()
                            detail["files"][path] = previous_module["files"][path]
                    for key in ("cases", "review_base_file", "review_bases", "review_base_flows"):
                        if key in previous_module:
                            detail[key] = previous_module[key]
                if previous_module.get("data_reviews"):
                    if previous_inputs != shared_inputs or previous_module["cases"] != detail["cases"]:
                        raise ValueError(f"{service}/{name} 的业务数据修订需要按变更后的输入重新对账")
                    for path in {item["file"] for item in previous_module["data_reviews"].values()}:
                        edited = _path(qa_root, path).read_bytes()
                        if _sha(edited) != previous_module["files"][path]:
                            raise ValueError(f"已复核业务数据与原封印不一致 {path}")
                        artifacts[path] = edited
                        detail["files"][path] = _sha(edited)
                    detail["data_reviews"] = previous_module["data_reviews"]
                prior_endpoints = previous_module.get("endpoints", {})
                fresh_endpoints = detail["endpoints"]
                new.extend(sorted(set(fresh_endpoints) - set(prior_endpoints)))
                removed.extend(sorted(set(prior_endpoints) - set(fresh_endpoints)))
                changed_endpoints.extend(sorted(key for key in set(prior_endpoints) & set(fresh_endpoints) if fresh_endpoints[key] != prior_endpoints[key]))
                for case_id, reason in detail["pending_cases"].items():
                    pending.append({"service_id": service, "module_id": name, "case_id": case_id, "reason": reason})
                if incremental and previous_module == detail:
                    skipped_modules.append(name)
                else:
                    changed_modules.append(name)
                current[name] = detail
                planned.update(artifacts)
            for item in current.values():
                item["files"] = {path: digest for path, digest in item["files"].items()
                                 if not _is_initializer(path)}
            if not module:
                for name in set(previous.get("modules", {})) - set(current):
                    removed.extend(previous["modules"][name]["endpoints"])
            for item in rules.get("manual_confirmations", []):
                pending.append({"service_id": service, "rule_id": item["rule_id"], "reason": "；".join(item.get("reasons", []))})
            shared_files = dict(shared_inputs)
            next_value = {"service_name": service_name, "source": source, "shared_files": shared_files, "modules": current}
            geometry_status = "not_requested"
            if workspace:
                facade_endpoints = []
                for name in sorted(current):
                    path = f"contracts/{service}/{name}/endpoints.yaml"
                    if path in planned:
                        document = yaml.safe_load(planned[path])
                    else:
                        target = _path(qa_root, path)
                        if _sha(target.read_bytes()) != current[name]["files"][path]:
                            raise ValueError(f"未选模块的操作契约与生成锁不一致 {path}")
                        document = _read(target)
                    facade_endpoints.extend(document["endpoints"])
                facade = f"api/{service}/api.py"
                planned[facade] = render_api(service, facade_endpoints).encode("utf-8")
                shared_files[facade] = _sha(planned[facade])
                next_value["layout"] = layout
                diagrams = {path: digest for path, digest in _expected_files(next_value).items()
                            if path.endswith("-接口测试时序图.md")}
                verified = {path: digest for path, digest in previous.get("diagram_geometry", {}).items()
                            if diagrams.get(path) == digest}
                if verify_geometry or "diagram_geometry" in previous:
                    outstanding = {path: planned[path] if path in planned else _path(qa_root, path).read_bytes()
                                   for path in diagrams.keys() - verified.keys()}
                    if any(_sha(payload) != diagrams[path] for path, payload in outstanding.items()):
                        raise ValueError("待校验的 API 时序图与生成摘要不一致")
                    if verify_geometry and _verify_diagram_geometry(working, outstanding):
                        verified = diagrams
                    next_value["diagram_geometry"] = dict(sorted(verified.items()))
                    geometry_status = "passed" if verified == diagrams else "not_run"
            stale = set(old_owners) - set(_expected_files(next_value))
            if previous:
                stale.update(_unsealed_initializers(qa_root, service, workspace))
            stale = sorted(stale)
            for relative in stale:
                if _path(qa_root, relative).is_file():
                    pending.append({"service_id": service, "file": relative, "reason": "输入已移除，生成文件需审查清理"})
            if coverage_profile == "full-matrix" and pending and not allow_pending:
                return {"ok": False, "status": "blocked", "diagnostics": ["完整覆盖仍有待确认项"], "pending": redact(pending)}
            state["services"][service] = next_value
            indexes = _state_files(state)
            conflicts = _publish(qa_root, {**planned, **indexes}, old_owners, owned_indexes=indexes if previous or len(state["services"]) > 1 else ())
            if conflicts:
                return {"ok": False, "status": "blocked", "diagnostics": ["保留手工修改或无归属资产"], "manual_review_files": conflicts, "pending": redact(pending)}
            return {"ok": True, "status": "pending" if pending else "runnable", "requires_review": bool(pending), "service_id": service,
                    "pending": redact(pending), "diagnostics": [], "changed_modules": changed_modules, "skipped_modules": skipped_modules,
                    "new_endpoint_ids": new, "changed_endpoint_ids": changed_endpoints, "deleted_endpoint_ids": removed,
                    "stale_files": stale, "source_changes": changes, "source": source,
                    **({"diagram_geometry": geometry_status} if workspace else {}),
                    "case_count": sum(len(current[name]["cases"]) for name in selected),
                    "runnable_count": sum(len(current[name]["runnable_cases"]) for name in selected)}
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, SystemExit, DevflowError, subprocess.CalledProcessError, yaml.YAMLError) as exc:
        from .business_packages import GroupingError

        result = {"ok": False, "status": "blocked", "diagnostics": redact([str(exc)]), "pending": []}
        if isinstance(exc, GroupingError):
            result["grouping_candidates"] = redact(exc.candidates)
        return result


def _validate_request_sample(case, endpoint, original, proposed):
    case_id = case["id"]
    if (case.get("source") != "openapi" or case.get("design_rule_ids") or case.get("data_controls")
            or case.get("mock_controls") or case.get("agent_review") or case.get("fixture_paths") or "_BOUNDARY_" in case_id
            or any(case.get(key) for key in ("flow_operation", "flow_uses", "flow_assert_absent"))
            or set(original) != set(proposed)):
        raise ValueError(f"用例 {case_id} 的请求改动需要原业务证据复核")
    _data_strings(proposed)
    parameters = {item["name"]: item.get("schema", {}) for item in endpoint.get("parameters", [])
                  if item.get("in") == "query"}
    _, body = request_body_schema(endpoint)
    changed = [key for key in original if canonical_fingerprint(original[key]) != canonical_fingerprint(proposed[key])]
    scenario = case.get("scenario")
    for group in changed:
        before, after = original[group], proposed[group]
        if (group not in {"params", "json"} or not isinstance(before, dict) or not isinstance(after, dict)
                or set(before) != set(after)):
            raise ValueError(f"用例 {case_id} 的请求结构、路由或运行控制发生变化")
        schemas = parameters if group == "params" else body.get("properties", {})
        if group == "json" and (body.get("type") != "object" or set(body) & {"allOf", "anyOf", "oneOf", "not", "if", "dependentSchemas", "dependentRequired"}):
            raise ValueError(f"用例 {case_id} 的请求体需要专项协议复核")
        for field, old in before.items():
            new = after[field]
            if canonical_fingerprint(old) == canonical_fingerprint(new):
                continue
            schema = schemas.get(field, {})
            label = f"{case_id} {group}.{field}"
            if (not isinstance(schema, dict) or schema.keys() - {
                "type", "minimum", "maximum", "minLength", "maxLength", "pattern", "enum", "const", "nullable",
                "description", "title", "default", "example", "examples", "format",
            } or schema.get("type") not in {"integer", "number", "string", "boolean"}
                    or schema.get("format") not in {None, "int32", "int64", "float", "double", "email", "uuid", "date", "date-time"}
                    or type(old) not in {int, float, str, bool} or type(new) is not type(old)
                    or isinstance(old, str) and any(marker in old or marker in new for marker in ("${", "{{"))):
                raise ValueError(f"{label} 无法用已冻结的 OpenAPI 字段约束复核")
            if "const" in schema and canonical_fingerprint(new) != canonical_fingerprint(schema["const"]):
                raise ValueError(f"{label} 与冻结的 OpenAPI 常量不一致")
            old_errors = _schema_request_errors(old, schema, label)
            new_errors = _schema_request_errors(new, schema, label)
            if scenario in {"success", "normal"} and not old_errors and not new_errors:
                continue
            location = "query" if group == "params" else "body"
            obligation = f":{location}.{field}:"
            if (scenario == "validation" and old_errors and old_errors == new_errors
                    and any(obligation in item for item in case.get("openapi_obligation_ids", []))):
                continue
            raise ValueError(f"{label} 改变了冻结的协议覆盖条件")


def _check_endpoint_assets(root, service, module, endpoint, cases, files, approved, proposals, *, data_sources=None):
    binding = endpoint["python"]
    identifier = endpoint["id"]
    if binding != {"file": f"api/{service}/api.py", "function": binding["function"],
                   **endpoint_assets(service, module, endpoint)}:
        raise ValueError(f"接口 {identifier} 的脚本、业务数据、图或服务封装路径无效")
    if any(binding[field] not in files for field in ("test_file", "data_file", "diagram_file")):
        raise ValueError(f"接口 {identifier} 缺少已登记的脚本、业务数据或图")
    issues = []
    actual_data = _business_data(root, binding["data_file"])
    expected_data = {}
    code = test_header(service, module, binding["function"], workspace=True)
    for row in cases:
        if not row.get("python"):
            if "data" in row:
                issues.append(f"草稿 {row['id']} 仍关联可执行业务数据")
            continue
        case_id = row["id"]
        if (row["python"]["file"] != binding["test_file"] or row["python"]["function"] != case_function(case_id)
                or row.get("data") != {"file": binding["data_file"], "key": case_id}
                or "runtime_arguments" in row or "runtime_assertions" in row):
            raise ValueError(f"用例 {case_id} 的脚本和业务数据未绑定操作 {identifier}")
        case = copy.deepcopy(row)
        case.pop("fixture_paths", None)
        fixtures = {}
        code += render_case(case, endpoint, service, module, fixtures, expected_data)
        if case.get("fixture_paths") != row.get("fixture_paths") or any(files.get(path) != _sha(payload) for path, payload in fixtures.items()):
            issues.append(f"用例 {case_id} 的上传样本与生成契约不一致")
    if set(actual_data) != set(expected_data):
        issues.append(f"操作 {identifier} 的业务数据用例 ID 不一致：{sorted(set(actual_data) ^ set(expected_data))}")
    for row in cases:
        case_id = row["id"]
        if case_id not in actual_data or case_id not in expected_data:
            continue
        actual, expected = actual_data[case_id], expected_data[case_id]
        if canonical_fingerprint(actual) == canonical_fingerprint(expected):
            continue
        if canonical_fingerprint(actual["expected"]) != canonical_fingerprint(expected["expected"]):
            issues.append(f"用例 {case_id} 的业务数据与已核对的断言证据不一致")
            continue
        record = {"file": binding["data_file"], "request_sha256": canonical_fingerprint(actual["request"])}
        if proposals is None and approved.get(case_id) != record:
            issues.append(f"用例 {case_id} 的业务数据与已核对的请求证据不一致")
            continue
        _validate_request_sample(row, endpoint, expected["request"], actual["request"])
        if proposals is not None:
            proposals[case_id] = record
    if _path(root, binding["test_file"]).read_bytes() != (code + test_footer(service, module)).encode("utf-8"):
        issues.append(f"操作 {identifier} 的脚本与调用、断言契约不一致：{binding['test_file']}")
    diagram = render_endpoint_diagram(service, endpoint, [row for row in cases if row["id"] in expected_data], data_sources=data_sources)
    if _path(root, binding["diagram_file"]).read_bytes() != diagram.encode("utf-8"):
        issues.append(f"操作 {identifier} 的时序图与测试调用不一致：{binding['diagram_file']}")
    return issues


def _read_mock_policy(root, service, rules):
    binding = rules.get("mock_policy")
    if binding is None:
        return {"roles": {}, "cases": {}}
    relative = f"contracts/{service}/mock-controls.yaml"
    if not isinstance(binding, dict) or binding.keys() != {"file", "sha256"} or binding["file"] != relative:
        raise ValueError("Mock 控制缺少服务级契约绑定")
    path = _path(root, relative)
    payload = path.read_bytes()
    if _sha(payload) != binding["sha256"]:
        raise ValueError("Mock 控制与服务级生成摘要不一致")
    return yaml.safe_load(payload)


def _check_module(qa_root, service, module, detail, rules, *, workspace=False, data_proposals=None, mock_contract=None):
    directory = f"contracts/{service}/{module}"
    files = detail["files"]
    diagnostics, pending = [], []
    documents = {name: _read(_path(qa_root, f"{directory}/{name}.yaml")) for name in ("endpoints", "cases", "logic", "flows", "exclusions")}
    for name, document in documents.items():
        if document.get("service_id") != service or document.get("module_id") != module:
            diagnostics.append(f"{directory}/{name}.yaml 的服务或模块归属错误")
    endpoints = {item["id"]: item for item in documents["endpoints"]["endpoints"]}
    cases = {item["id"]: item for item in documents["cases"]["cases"]}
    logic = {item["id"]: item for item in documents["logic"]["logic"]}
    excluded = {item["endpoint_id"] for item in documents["exclusions"]["exclusions"] if item.get("status") == "approved" and item.get("reason")}
    manifest, policy = mock_contract or (None, _read_mock_policy(qa_root, service, rules))
    mock_cases = {}
    if rules.get("mock_policy") is not None:
        from .mock_contract import bind_cases

        if manifest is None:
            spec = _path(qa_root, f"contracts/{service}/openapi.json")
            manifest = extract(spec, load_document(spec))
        bindings = {identity: row for identity, row in policy["cases"].items() if identity.startswith(f"{service}/{module}/")}
        mock_cases = bind_cases({**policy, "cases": bindings}, service, {module: list(cases.values())}, rules, manifest)
    if len(endpoints) != len(documents["endpoints"]["endpoints"]) or len(cases) != len(documents["cases"]["cases"]) or len(logic) != len(documents["logic"]["logic"]):
        diagnostics.append(f"{directory} 存在重复的接口、用例或设计规则 ID")
    declared = {item["id"]: item for item in rules.get("rules", []) if item["endpoint_id"] in endpoints and item["endpoint_id"] not in excluded}
    if set(declared) != set(logic):
        diagnostics.append(f"{directory} 设计规则覆盖不完整，差异为 {sorted(set(declared) ^ set(logic))}")
    for rule, record in declared.items():
        expected_cases = sorted(case_id for case_id, case in cases.items() if rule in case.get("design_rule_ids", []))
        if not expected_cases or expected_cases != sorted(logic.get(rule, {}).get("case_ids", [])):
            diagnostics.append(f"设计规则 {rule} 的用例引用缺失或不一致")
        for case_id in expected_cases:
            case = cases[case_id]
            if not case.get("design_evidence") or (record.get("branch_evidence_refs") and not case.get("branch_evidence_refs")):
                diagnostics.append(f"用例 {case_id} 缺少设计分支证据")
    for endpoint_id, endpoint in endpoints.items():
        expected_cases = sorted(case_id for case_id, case in cases.items() if case["endpoint_id"] == endpoint_id)
        role = policy["roles"].get(endpoint_id, {}).get("role")
        if endpoint.get("mock_role") != role:
            diagnostics.append(f"接口 {endpoint_id} 的 Mock 角色与服务契约不一致")
        if role in MOCK_SUPPORT_ROLES and (expected_cases or endpoint_id not in excluded):
            diagnostics.append(f"测试支撑或排除接口 {endpoint_id} 不得生成独立用例，且须保留排除记录")
        if sorted(endpoint.get("case_ids", [])) != expected_cases or (not expected_cases and endpoint_id not in excluded):
            diagnostics.append(f"接口 {endpoint_id} 的用例引用缺失或不一致")
        if endpoint_id not in excluded:
            obligations = {item["id"] for item in endpoint.get("obligations", [])}
            coverage = {value for case_id in expected_cases for value in cases[case_id].get("coverage_ids", [])}
            for gap in sorted(obligations - coverage):
                pending.append({"service_id": service, "module_id": module, "reason": f"缺少 OpenAPI 协议覆盖 {gap}"})
    if workspace:
        if detail["endpoints"] != {key: canonical_fingerprint(row) for key, row in endpoints.items()}:
            diagnostics.append(f"{directory} 的接口契约与生成状态不一致")
        if detail["cases"] != {key: canonical_fingerprint(row) for key, row in cases.items()}:
            diagnostics.append(f"{directory} 的用例契约与生成状态不一致")
        for endpoint in endpoints.values():
            if endpoint.get("mock_role") in MOCK_SUPPORT_ROLES:
                continue
            rows = [case for case in cases.values() if case["endpoint_id"] == endpoint["id"]]
            diagnostics.extend(_check_endpoint_assets(qa_root, service, module, endpoint, rows, files,
                                                       detail.get("data_reviews", {}), data_proposals,
                                                       data_sources=load_diagram_data_sources(qa_root)))
    expected_tests = {}
    prefix = f"{'api' if workspace else 'tests/api'}/{service}/{module}/"
    for case_id, case in cases.items():
        if case["endpoint_id"] not in endpoints or set(case.get("design_rule_ids", [])) - set(declared):
            diagnostics.append(f"用例 {case_id} 存在未知的接口或设计规则引用")
        actual_mock = {key: case[key] for key in ("mock_controls", "mock_evidence") if key in case}
        if canonical_fingerprint(actual_mock) != canonical_fingerprint(mock_cases.get(f"{service}/{module}/{case_id}", {})):
            diagnostics.append(f"用例 {case_id} 的 Mock 生命周期或证据与冻结契约不一致")
        if "data_controls" in case:
            from .data_controls import validate_data_controls

            evidence = case.get("data_control_evidence", {})
            if (evidence.get("rule_id") not in case.get("design_rule_ids", [])
                    or evidence.get("source_commit") != rules.get("source_snapshot", {}).get("commit")
                    or not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("source_sha256", "")))):
                diagnostics.append(f"用例 {case_id} 的数据控制缺少固定设计与提交证据")
            validate_data_controls(case["data_controls"])
        if case.get("status") != "runnable" or case.get("review_required") or case.get("manual_confirmation"):
            pending.append({"service_id": service, "module_id": module, "case_id": case_id, "reason": case.get("review_reason") or "需评审"})
            if case.get("python"):
                diagnostics.append(f"草稿 {case_id} 仍绑定可执行的 Python 函数")
            continue
        if endpoints.get(case["endpoint_id"], {}).get("mock_role") == "requires_mock" and not actual_mock:
            diagnostics.append(f"用例 {case_id} 缺少可执行的 Mock 生命周期映射")
        location = case["python"]
        if not location["file"].startswith(prefix) or location["file"] not in files:
            diagnostics.append(f"用例 {case_id} 的 Python 文件不属于当前模块")
            continue
        expected_tests.setdefault(location["file"], []).append((location["function"], case_id))
        diagnostics.extend([*case_completion_errors(case), *success_assertion_errors(case),
                            *query_assertion_errors(case), *contract_assertion_errors(case)])
    for path in sorted(file for file in files if not workspace and file.startswith(prefix) and file.endswith(".py")):
        target = _path(qa_root, path)
        if not target.is_file():
            continue
        observed = []
        for node in ast.parse(target.read_text(encoding="utf-8"), filename=path).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                ids = [decorator.args[0].value for decorator in node.decorator_list
                       if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == "pytest.mark.case_id"
                       and len(decorator.args) == 1 and isinstance(decorator.args[0], ast.Constant)]
                if len(ids) == 1:
                    observed.append((node.name, ids[0]))
                else:
                    diagnostics.append(f"{path} 中 {node.name} 缺少唯一的稳定 case_id 标记")
        if sorted(observed) != sorted(expected_tests.get(path, [])):
            diagnostics.append(f"{path} 的测试函数与用例清单不一致")
    return diagnostics, pending, len(cases)


def _check_service_facade(root, service, detail, rules):
    spec = _path(root, f"contracts/{service}/openapi.json")
    mapping = _read(_path(root, f"contracts/{service}/module-map.yaml"))
    manifest = extract(spec, load_document(spec))
    _, grouped = _mapping(manifest, mapping)
    policy = _read_mock_policy(root, service, rules)
    roles = policy["roles"]
    operation_names = facade_operations({name: [row for row in endpoints if roles.get(row["id"], {}).get("role") != "excluded"]
                                         for name, endpoints in grouped.items()})
    if any(roles.get(row["id"], {}).get("role") == "test_support"
           for name, endpoints in grouped.items() if name not in detail["modules"] for row in endpoints):
        raise ValueError("Mock 生命周期引用的测试支撑模块尚未生成")
    endpoints = []
    for module in sorted(detail["modules"]):
        path = f"contracts/{service}/{module}/endpoints.yaml"
        rows = _read(_path(root, path))["endpoints"]
        expected = {item["id"]: item for item in grouped.get(module, [])}
        if set(expected) != {row["id"] for row in rows} or len(expected) != len(rows):
            raise ValueError(f"{path} 与服务的 OpenAPI 操作映射不一致")
        for row in rows:
            original = expected[row["id"]]
            role = roles.get(row["id"], {}).get("role")
            safe_route(row["path"])
            if (any(row[field] != original[field] for field in ("method", "path", "operation_id", "summary"))
                    or row.get("mock_role") != role):
                raise ValueError(f"{path} 中操作 {row['id']} 与 OpenAPI 封装不一致")
            if role == "excluded":
                if "python" in row or row.get("case_ids") != []:
                    raise ValueError(f"{path} 中排除接口 {row['id']} 仍绑定 Python 操作或用例")
                continue
            shared = {"file": f"api/{service}/api.py", "function": operation_names[row["id"]]}
            binding = row.get("python", {})
            if (any(binding.get(key) != value for key, value in shared.items())
                    or role == "test_support" and (binding != shared or row.get("case_ids") != [])):
                raise ValueError(f"{path} 中操作 {row['id']} 的共享封装不符合接口角色")
            endpoints.append(row)
    facade = f"api/{service}/api.py"
    if facade not in detail["shared_files"] or _path(root, facade).read_bytes() != render_api(service, endpoints).encode("utf-8"):
        raise ValueError(f"服务共享封装与已登记操作不一致：{facade}")
    return manifest, policy


def check_api(qa_root: Path, *, service: str | None = None, module: str | None = None,
              strict: bool = False, layout: str = "workspace") -> dict:
    """静态核对所选范围、证据、Python 用例和锁，不导入测试脚本。"""
    diagnostics, pending = [], []
    case_count = runnable_count = 0
    found_support_contract = False
    geometry = {}
    try:
        qa_root = Path(qa_root).resolve()
        state = _state(qa_root)
        if module is not None and service is None:
            raise ValueError("模块必须绑定服务")
        if service is not None:
            service = package_id(service)
        if module is not None:
            module = package_id(module)
        services = state["services"]
        if not services or (service is not None and service not in services):
            raise ValueError("无匹配服务，候选为 " + ", ".join(sorted(services)))
        selected_services = [service] if service else sorted(services)
        if layout not in {"workspace", "legacy"} or any(services[name].get("layout", "legacy") != layout for name in selected_services):
            raise ValueError("API 资产布局不同，请先显式迁移原 QA 项目")
        workspace = layout == "workspace"
        indexes = _state_files(state)
        index_paths = [COVERAGE, MODULE_MAP]
        if workspace:
            index_paths.extend(f"contracts/{name}/coverage.yaml" for name in selected_services)
        for path in index_paths:
            target = _path(qa_root, path)
            if not target.is_file() or target.read_bytes() != indexes[path]:
                diagnostics.append(f"索引与生成状态不一致 {path}")
        roots = ("api",) if workspace else ("services", "tests/api")
        expected_files = {}
        for selected_service in selected_services:
            detail = services[selected_service]
            expected_files.update(detail["shared_files"])
            modules = detail["modules"]
            if module and module not in modules:
                raise ValueError(f"未知模块 {selected_service}/{module}，候选为 {', '.join(sorted(modules))}")
            rules = _read(_path(qa_root, _design_path(selected_service, workspace)))
            diagnostics.extend(understanding_errors(rules))
            mock_contract = None
            if workspace:
                mock_contract = _check_service_facade(qa_root, selected_service, detail, rules)
                if "diagram_geometry" in detail:
                    verified = detail["diagram_geometry"]
                    diagrams = {path: digest for name in ([module] if module else modules)
                                for path, digest in modules[name]["files"].items() if path.endswith("-接口测试时序图.md")}
                    geometry[selected_service] = "passed" if all(verified.get(path) == digest for path, digest in diagrams.items()) else "not_run"
                else:
                    geometry[selected_service] = "not_requested"
            for name in [module] if module else sorted(modules):
                current = modules[name]
                expected_files.update(current["files"])
                issues, gaps, count = _check_module(qa_root, selected_service, name, current, rules, workspace=workspace,
                                                    mock_contract=mock_contract)
                if mock_contract:
                    found_support_contract |= any(mock_contract[1]["roles"].get(item, {}).get("role") in MOCK_SUPPORT_ROLES
                                                  for item in current["endpoints"])
                diagnostics.extend(issues)
                pending.extend(gaps)
                case_count += count
                runnable_count += len(current["runnable_cases"])
            for item in rules.get("manual_confirmations", []):
                if module:
                    related = {rule["id"] for rule in rules.get("rules", []) if rule["endpoint_id"] in modules[module]["endpoints"]}
                    if item["rule_id"] not in related and any(rule["id"] == item["rule_id"] for rule in rules.get("rules", [])):
                        continue
                pending.append({"service_id": selected_service, "rule_id": item["rule_id"], "reason": "；".join(item.get("reasons", []))})
        for relative, checksum in expected_files.items():
            path = _path(qa_root, relative)
            if not path.is_file() or _sha(path.read_bytes()) != checksum:
                diagnostics.append(f"文件缺失或与生成锁不一致 {relative}")
        if any(_is_initializer(path) for path in expected_files):
            # 旧布局的根初始化文件不在生成状态中；仍按旧版生成器行为核对，重新生成后不再要求。
            for prefix in roots:
                relative = f"{prefix}/__init__.py"
                path = _path(qa_root, relative)
                if not path.is_file() or path.read_bytes() != b"":
                    diagnostics.append(f"文件缺失或与生成锁不一致 {relative}")
                else:
                    expected_files[relative] = _sha(b"")
        suffix = f"/{service}" if service else ""
        if module:
            suffix += f"/{module}"
        for scope in roots if workspace else (*roots, "fixtures/generated"):
            root = _path(qa_root, scope + suffix)
            candidates = root.rglob("*") if workspace or scope.startswith("fixtures/") else root.rglob("*.py")
            for path in candidates:
                if path.suffix == ".pyc" and "__pycache__" in path.parts and not path.is_symlink():
                    continue
                relative = path.relative_to(qa_root).as_posix()
                if (path.is_file() or path.is_symlink()) and relative not in expected_files:
                    diagnostics.append(f"未知或待清理的资产 {relative}")
    except (OSError, TypeError, ValueError, KeyError, SyntaxError, DevflowError, yaml.YAMLError) as exc:
        diagnostics.append(str(exc))
    if not case_count and not diagnostics and not found_support_contract:
        diagnostics.append("范围内未找到任何已封印的 API 用例")
    if strict and pending:
        diagnostics.append("完整覆盖仍有待确认项")
    return {"ok": not diagnostics, "status": "blocked" if diagnostics else "pending" if pending else "runnable",
            "diagnostics": redact(list(dict.fromkeys(diagnostics))), "pending": redact(pending),
            "case_count": case_count, "runnable_count": runnable_count,
            **({"diagram_geometry": geometry} if geometry else {})}
