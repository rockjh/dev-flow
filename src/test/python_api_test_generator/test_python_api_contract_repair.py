"""执行安全、查证结论和候选归属的轻量行为回归。"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from toolkit.core import artifacts
from toolkit.core.errors import DevflowError
from toolkit.python_api_test_generator import (
    baseline, business, business_render, business_run, business_scripts, case_evidence, cli,
    component_controls as components, host, runtime, target_generation,
)
from toolkit.python_api_test_generator.e2e import runtime as e2e_runtime
from toolkit.python_api_test_generator.runner import Case, validate_selection


def _yaml(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value, allow_unicode=True), encoding="utf-8")


def _json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.mark.parametrize("protected,writes,authorized,allowed", [
    (True, False, False, False), (True, True, True, False),
    (False, False, False, True), (False, True, False, False), (False, True, True, True),
])
def test_api_environment_authorization(tmp_path, monkeypatch, protected, writes, authorized, allowed):
    _yaml(tmp_path / "conf/config.yaml", {"active_environment": "dev"})
    _yaml(tmp_path / "env/dev.yaml", {
        "safety": {"test_environment": not protected, "side_effects_allowed": not protected,
                   "protected": protected, "allowed_targets": ["http://localhost:8080"]},
        "services": {"svc": {"base_url": "http://localhost:8080"}},
    })
    monkeypatch.delenv("PYTHON_API_AUTHORIZED_ENVIRONMENT", raising=False)
    monkeypatch.delenv("PYTHON_API_AUTHORIZATION_REF", raising=False)
    if authorized:
        monkeypatch.setenv("PYTHON_API_AUTHORIZED_ENVIRONMENT", "dev")
        monkeypatch.setenv("PYTHON_API_AUTHORIZATION_REF", "fixture-approval")
    if allowed:
        assert runtime.preflight(tmp_path, None, {"svc"}, writes=writes).name == "dev"
    else:
        with pytest.raises(DevflowError) as caught:
            runtime.preflight(tmp_path, None, {"svc"}, writes=writes)
        assert caught.value.exit_code.name == "UNAUTHORIZED"


@pytest.mark.parametrize("protected,side_effect", [(True, "read"), (True, "write"), (False, "read"), (False, "write")])
def test_standalone_e2e_rejects_protected(tmp_path, protected, side_effect):
    root = tmp_path / "qa/e2e"
    _yaml(root / "configuration/config.yaml", {"active_environment": "dev"})
    _yaml(root / "configuration/environments/dev.yaml", {"safety": {
        "test_environment": not protected, "side_effects_allowed": not protected, "protected": protected,
    }})
    scenario = root / "scenarios/正常场景"
    _yaml(scenario / "场景定义.yaml", {"meta": {"status": "ready"}, "isolation": {"namespace": "run"},
          "steps": [{"id": "business", "status": "executable", "action": "request", "side_effect": side_effect}]})
    _json(scenario / "业务数据.json", {"dev": {}})
    if protected:
        with pytest.raises(e2e_runtime.PreflightError, match="受保护"):
            e2e_runtime.preflight(tmp_path, "正常场景", environ={})
    else:
        assert e2e_runtime.preflight(tmp_path, "正常场景", environ={})["active_environment"] == "dev"


def _sql_resource(owner=False):
    resource = {"table": "items", "key_column": "id", "read_columns": ["id", "label"],
                "write": {"insert_columns": ["id", "label", "hidden"], "update_columns": ["label"], "delete": True},
                "allow_update": True}
    if owner:
        resource["owner_column"] = "owner"
        resource["read_columns"].append("owner")
    return resource


@pytest.mark.parametrize("problem", [None, "missing-cleanup", "cross-step", "future-response", "invalid-signing", "reserved-data"])
def test_all_steps_preflight_static_and_dynamic(tmp_path, problem):
    directory = tmp_path / "api/svc/items"
    args = {"prepare": {"operation": "insert", "values": {"id": "case-id", "label": "sample"}},
            "business": {"json": {"label": "sample"}, "signing": {"key": "${SIGNING_SECRET}",
                          "algorithm": "hmac-sha256", "header": "X-Signature", "fields": ["body"]}},
            "observe": {}, "cleanup": {"headers": {"Authorization": "Bearer ${CLEANUP_CREDENTIAL}"}}}
    reference = lambda step, key: {"$data": [step, key]}
    response_ref = {"operation": 2, "json_path": "$.id"}
    rows = (
        {"kind": "component", "action": "prepare", "source": "local", "resource": "items", "step_id": "prepare",
         "request": {key: reference("prepare", key) for key in args["prepare"]}},
        {"step_id": "business", "service": "svc", "method": "POST", "path": "/items",
         "request": {key: reference("business", key) for key in args["business"]}, "assertions": [{"status": 200}]},
        {"step_id": "observe", "service": "svc", "method": "GET", "path": "/items/{id}",
         "path_binding": {"id": response_ref}, "request": {"params": {"id": {"$response": response_ref},
                                                         "owned": {"$handle": "prepare"}}}},
        {"step_id": "cleanup", "service": "svc", "method": "DELETE", "path": "/items",
         "request": {"headers": reference("cleanup", "headers")}},
    )
    environ = {"SIGNING_SECRET": "fixture-key", "CLEANUP_CREDENTIAL": "fixture-credential"}
    if problem == "missing-cleanup":
        del environ["CLEANUP_CREDENTIAL"]
    elif problem == "cross-step":
        rows[3]["request"]["headers"] = reference("business", "json")
    elif problem == "future-response":
        response_ref["operation"] = 4
    elif problem == "invalid-signing":
        args["business"]["signing"]["key"] = "incorrect-reference"
    elif problem == "reserved-data":
        args["prepare"]["values"]["$handle"] = "prepare"
    _json(directory / "data.json", {"case": args})
    source = {"driver": "sqlite", "resources": {"items": _sql_resource()}}
    env = runtime.Environment("dev", "", {}, environ, {"data_sources": {"local": source}})
    case = Case("api", "case", None, None, True, script_operations=rows)
    if problem is None:
        result = business_run.load_execution_data(tmp_path, directory, case, env)
        assert result == args
        assert result["business"]["signing"]["key"] == "${SIGNING_SECRET}"
    else:
        with pytest.raises(DevflowError) as caught:
            business_run.load_execution_data(tmp_path, directory, case, env)
        assert "fixture-credential" not in str(caught.value)
        assert "fixture-key" not in str(caught.value)


@pytest.mark.parametrize("driver", ["mysql", "sqlite"])
@pytest.mark.parametrize("operation,values", [("update", {"label": "new"}), ("insert", {"id": "id"}),
                                              ("insert", {"id": "id", "hidden": "unreadable"}), ("delete", {})])
def test_sql_no_owner_blocks_unsafe_write_before_driver(tmp_path, monkeypatch, driver, operation, values):
    resource = _sql_resource()
    source = {"driver": driver, "resources": {"items": resource}}
    monkeypatch.setattr(components, "state_root", lambda: tmp_path / "state")
    session = components.ComponentSession(tmp_path, SimpleNamespace(name="dev", environ={}), "a" * 32,
                                          {"local": source}, lambda event: None)
    opened = []
    monkeypatch.setattr(session, "_sql", lambda *args, **kwargs: opened.append(True))
    if operation == "delete":
        with pytest.raises(DevflowError):
            components._check_cleanup_permission(source, resource, {"request": {"selector": {"id": "id"}}})
        with pytest.raises(DevflowError):
            session._delete_explicit(source, resource, {"id": "id"})
    else:
        request = {"operation": operation, "values": values, "selector": {"id": "id"}}
        with pytest.raises(DevflowError):
            components._check_prepare_permission(source, resource, {"request": request})
        with pytest.raises(DevflowError):
            session._sql_prepare("local", "items", source, resource, operation, values, {"id": "id"})
    assert not opened


@pytest.mark.parametrize("owner,conflict,update", [(False, False, False), (False, True, False),
                                                  (True, False, False), (True, True, False),
                                                  (True, False, True), (True, True, True)])
def test_sql_restore_comparison_and_record_survive_failure(tmp_path, monkeypatch, owner, conflict, update):
    resource = _sql_resource(owner)
    source = {"driver": "sqlite", "resources": {"items": resource}}
    monkeypatch.setattr(components, "state_root", lambda: tmp_path / "state")
    events = []
    session = components.ComponentSession(tmp_path, SimpleNamespace(name="dev", environ={}), "b" * 32,
                                          {"local": source}, events.append)
    statements = []
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.execute("CREATE TABLE items(id TEXT PRIMARY KEY, label TEXT, hidden TEXT, owner TEXT)")
    conn.set_trace_callback(statements.append)

    @contextmanager
    def sql(_source, _resource, *, write):
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    monkeypatch.setattr(session, "_sql", sql)
    declaration = {"step_id": "prepare", "source": "local", "resource": "items"}
    session.prepare(declaration, {"operation": "insert", "values": {"id": "id", "label": "original"}})
    if update:
        session.prepare(declaration, {"operation": "update", "values": {"label": "new"}, "selector": {"id": "id"}})
    journals = {record.journal for record in session.prepared}
    assert len(journals) == (2 if update else 1)
    assert all(journal.is_file() for journal in journals)
    if conflict:
        conn.execute("UPDATE items SET owner = 'other'" if owner and not update else "UPDATE items SET label = 'other'")
    elif owner and not update:
        # 合法业务改写专属行后仍可按所有权恢复。
        conn.execute("UPDATE items SET label = 'updated'")
    try:
        if conflict:
            session.finalize()
            assert session.finalize_failed
            assert all(journal.is_file() for journal in journals)
            assert conn.execute("SELECT count(*) FROM items").fetchone() == (1,)
            assert any(e.get("action") == "verify" and e.get("status") == "failed" for e in events)
            assert not any(stmt.startswith("DELETE") for stmt in statements)
        else:
            with pytest.raises(AssertionError, match="业务断言失败"):
                try:
                    raise AssertionError("业务断言失败")
                finally:
                    session.finalize()
            assert all(not journal.exists() for journal in journals)
            assert conn.execute("SELECT count(*) FROM items").fetchone() == (0,)
            deletion = next(stmt for stmt in statements if stmt.startswith("DELETE"))
            assert "`id` =" in deletion
            assert ("`owner` =" if owner else "`label` =") in deletion
            assert any(e.get("action") == "verify" and e.get("status") == "passed" for e in events)
    finally:
        conn.close()


def _pending_detail(case_id, review=None):
    case = {"endpoint_id": "items", "rules": [], "scenario": "success"}
    if review:
        case["review"] = review
    return {"name": "对象", "endpoints": {"items": {"method": "GET", "path": "/items", "digest": "digest"}},
            "rules": {}, "cases": {case_id: case}, "pending_cases": {case_id: "缺事实"},
            "excluded_cases": {"negative": "范围外"}, "runnable_cases": [], "files": {}}


def _state(qa, modules):
    state = {"version": 1, "layout": "business", "business_schema": business.BUSINESS_SCHEMA,
             "services": {service: {"service_name": service, "modules": {"items": detail}, "roles": {},
                                    "source": {"commit": "a" * 40}} for service, detail in modules.items()}}
    for name, content in business.indexes(state).items():
        path = qa / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return state


def _write_positive(qa, service, case_id, detail):
    case = {"id": case_id, "endpoint_id": "items", "title": "查询对象数量正确", "scenario": "success",
            "compiled_request": {"params": {"page": 1}},
            "compiled_assertions": [{"status": 200}, {"path": "$.total", "equals": 1}]}
    # 索引只保存协议摘要；渲染器接收完整端点，需带上冻结 OpenAPI 的响应状态声明。
    endpoint = {"id": "items", "responses": {"200": {}}, **detail["endpoints"]["items"]}
    rendered = business_render.render_package(service, "items", detail, [endpoint], [case])
    for name, payload in rendered.items():
        path = qa / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return case, {name: baseline._hash(payload) for name, payload in rendered.items()}


def _version(qa, workspace=False):
    value = {"schema_version": 2, "repositories": {"svc": {"root": str(qa.parent), "commit": "a" * 40, "tree_digest": "b" * 40}},
             "seal": baseline._new_seal(baseline._outputs(qa), {"service:svc": {}})}
    if workspace:
        value["workspace"] = {"project": str(qa.parent)}
    baseline._store(qa.parent, qa, value)
    return value


def test_characterization_remains_unresolved_and_cannot_bind_script(tmp_path, monkeypatch):
    qa = tmp_path / "qa"
    detail = _pending_detail("case")
    _state(qa, {"svc": detail})
    _version(qa)
    monkeypatch.setattr(case_evidence.FrozenReferences, "_bytes", lambda self, kind, file: ("a" * 40, b"return current_behavior\n"))
    review = {"case_id": "case", "endpoint_id": "items", "basis": "derived", "status": "characterization",
              "conclusion": "只能确认现状", "question": "是否符合规范", "sources": [{"kind": "source", "file": "app.py", "line": 1}]}
    assert case_evidence.apply_reviews(qa, "svc", detail, [review]) == {"case"}
    assert detail["pending_cases"]["case"] == review["question"]
    assert not detail["runnable_cases"]
    with pytest.raises(ValueError, match="未决"):
        case_evidence.bind_case({"id": "case", "operations": []}, detail["cases"]["case"], True)
    # 无脚本的真实缺口交接仍能生成回执。
    host._check_review_result({"qa_root": str(qa)}, {"kind": "api", "scope": "svc/items", "write_scope": ["qa/api/svc/items"]},
                              {"artifact_hashes": [], "changed_paths": [], "reviews": [review]})
    _state(qa, {"svc": detail})
    result = business.check(qa, "api")
    assert result["api"]["pending"][0]["characterization"] is True
    assert result["api"]["coverage"]["counts"]["characterization"] == 1
    assert result["api"]["coverage"]["counts"]["excluded"] == 1
    with pytest.raises(ValueError, match="未决"):
        business.check(qa, "api", strict=True)
    assert not validate_selection(qa, suite="api")[0].selected
    with pytest.raises(DevflowError, match="不可执行"):
        validate_selection(qa, suite="api", service="svc", module="items", case_ids=["case"])
    # 旧的可运行现状索引即使包含合法脚本也不得被选中。
    case, files = _write_positive(qa, "svc", "case", detail)
    detail["cases"]["case"].update(case["python"])
    detail["files"], detail["runnable_cases"] = files, ["case"]
    _state(qa, {"svc": detail})
    with pytest.raises(ValueError, match="未决"):
        validate_selection(qa, suite="api")
    # 充分查证的正向状态可以重新绑定候选中的正常脚本。
    resolved = {**review, "status": "resolved", "sources": [*review["sources"], {"kind": "protocol", "file": "spec.json", "line": 1}]}
    for name, payload in business.worker_indexes(qa, ["svc/items"], reviews={"svc/items": [resolved]}).items():
        (qa / name).write_bytes(payload)
    assert validate_selection(qa, suite="api", service="svc", module="items", case_ids=["case"])[0].selected


@pytest.mark.parametrize("kind", ["formal", "outside", "approved", "custom"])
def test_worker_start_requires_candidate_and_preserves_active_run(tmp_path, monkeypatch, kind):
    formal = tmp_path / "project"
    candidate_id = "c" * 32
    project = formal if kind in {"formal", "custom"} else formal / ".dsh-tmp" / f"python-api-{candidate_id}"
    qa = project / "qa"
    _state(qa, {"svc": _pending_detail("case")})
    _version(qa, workspace=kind == "custom")
    state = tmp_path / "state"
    monkeypatch.setattr(host, "state_root", lambda: state)
    monkeypatch.setattr(artifacts, "state_root", lambda: state)
    if kind in {"outside", "approved"}:
        _json(project.with_suffix(".json"), {"candidate_id": candidate_id, "qa_root": str(formal / "qa"),
              "worker_scopes": ["svc/items"], "allowed_worker_scopes": ["svc/items"]})
    _, location = host._roots(qa)
    active = location / "active-run.json"
    _json(active, {"run_id": "old", "package_hash": "old"})
    scope = "svc/other" if kind == "outside" else "custom:svc/task" if kind == "custom" else "svc/items"
    argv = ["worker-start", "--project", str(project), "--scope", scope]
    if kind in {"formal", "outside"}:
        with pytest.raises(DevflowError):
            cli.execute(argv)
        assert json.loads(active.read_text(encoding="utf-8"))["run_id"] == "old"
        assert not (location / "runs").exists()
    else:
        result = cli.execute(argv)
        assert result["superseded_run_id"] == "old"
        package = json.loads(Path(result["task_package"]).read_text(encoding="utf-8"))
        assert package["tasks"][0]["scope"] == scope
        assert package["tasks"][0]["write_scope"] == ["qa/custom/svc/task" if kind == "custom" else "qa/api/svc/items"]


def test_full_matrix_checks_unchanged_service_with_pending(tmp_path, monkeypatch):
    formal = tmp_path / "project"
    directory = formal / ".dsh-tmp/python-api-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    qa = directory / "qa"
    a = _pending_detail("case_a")
    b = _pending_detail("case_b")
    case, files = _write_positive(qa, "b", "case_b", b)
    b["cases"]["case_b"].update(case["python"])
    b["files"], b["runnable_cases"], b["pending_cases"] = files, ["case_b"], {}
    _state(qa, {"a": a, "b": b})
    pinned = _version(qa)
    # 省掉固定提交与外部设计读取，但保留发布门禁、状态摘要和实际范围检查。
    monkeypatch.setattr(baseline, "verify", lambda *args, **kwargs: pinned)
    from mermaid_render_stub import layout_report

    monkeypatch.setattr(business_scripts, "inspect_layout", lambda working, diagrams, **kwargs: layout_report(diagrams))
    monkeypatch.setattr(business_scripts, "state_root", lambda: tmp_path / "state")
    meta = {"worker_scopes": [], "allowed_worker_scopes": [], "repositories": pinned["repositories"],
            "bindings": pinned["seal"]["bindings"], "outputs": pinned["seal"]["outputs"], "stale_scenarios": {},
            "suite": "api", "profile": "full-matrix", "api_services": ["a", "b"], "changes": {"b": {}}, "scenario_changes": []}
    with pytest.raises(ValueError, match="case_a"):
        target_generation._validate(formal, formal / "qa", directory, meta)

def _contract_case(case_id, scenario, expected_status, assertions):
    # 与 seed_contract_cases 相同：状态断言由 expected.http_status 单独给出。
    body = [item for item in assertions if "status" not in item]
    return {"id": case_id, "endpoint_id": "items", "title": "缺少租户头返回协议声明错误", "scenario": scenario,
            "source": "openapi", "status": "runnable", "review_required": False,
            "expected": {"http_status": expected_status}, "assertions": body,
            "request": {"query": {"page": 1}}}


def test_api_contract_layer_accepts_declared_failure_and_defers_scenario_branches():
    endpoint = {"id": "items", "method": "GET", "path": "/items",
                "responses": {"200": {}, "400": {}}}
    rules = {"rules": [{"id": "BIZ_CONFLICT", "endpoint_id": "items", "scenario": "business_error"}]}
    validation = _contract_case("MISSING_HEADER", "validation", 400,
                                [{"status": 400}, {"path": "$.code", "equals": "INVALID_REQUEST"}])
    assert business._out_of_scope(validation, rules) is None
    assert business._compile(validation, endpoint, "svc", "items", rules, {}) == ""
    assert validation["compiled_assertions"][0] == {"status": 400}
    # 协议只声明状态码时，状态断言就是可验证的契约事实。
    status_only = _contract_case("STATUS_ONLY", "authentication", 401, [{"status": 401}])
    assert not [*business.api.case_completion_errors(status_only), *business.api.contract_assertion_errors(status_only)]
    # 场景业务结果分支只在覆盖索引留理由，不进入 API 可执行用例。
    conflict = _contract_case("BIZ_CONFLICT_CASE", "business_error", 409, [{"status": 409}])
    conflict["design_rule_ids"] = ["BIZ_CONFLICT"]
    assert "场景业务结果层" in business._out_of_scope(conflict, rules)
    safety = _contract_case("REPEAT", "safety", 200, [{"status": 200}, {"path": "$.total", "equals": 1}])
    assert "场景业务结果层" in business._out_of_scope(safety, rules)
    # 未在协议声明的状态码不得进入可执行用例；未编译的草稿不渲染，强行渲染报错。
    undeclared = _contract_case("UNDECLARED", "validation", 500, [{"status": 500}])
    assert business._compile(undeclared, endpoint, "svc", "items", rules, {})
    with pytest.raises(ValueError):
        business_render.render_package("svc", "items", {"name": "条目"}, [endpoint], [
            {**undeclared, "compiled_request": {"params": {"page": 1}}, "compiled_assertions": [{"status": 500}]}])
    # 协议声明的 4xx 契约用例可正常渲染脚本、数据和文档。
    validation.update(compiled_request={"params": {"page": 0}})
    # 渲染器按已编译请求输出脚本；状态断言必须仍是协议声明的 400。
    rendered = business_render.render_package("svc", "items", {"name": "条目"}, [endpoint], [validation])
    assert any("/test_" in name for name in rendered)
    assert any(b"'status': 400" in payload for name, payload in rendered.items() if "/test_" in name)


def test_coverage_reports_api_contract_and_scenario_business_result_separately():
    detail = _pending_detail("CASE_400", {"status": "resolved", "conclusion": "协议声明 400"})
    detail["cases"]["CASE_400"].update(scenario="validation")
    detail["cases"]["CASE_400"]["review"] = {"status": "resolved"}
    detail["excluded_cases"] = {"BIZ_CONFLICT": "场景业务结果层：business_error 分支由场景测试覆盖"}
    state = {"services": {"svc": {"modules": {"items": detail}}},
             "scenarios": {"svc/下单失败": {"cases": {"SCENE_1": {"rules": ["BIZ_CONFLICT"]}}}}}
    from toolkit.python_api_test_generator.coverage_review import coverage_summary

    summary = coverage_summary(state)
    assert summary["scope"] == "api_contract_only"
    assert summary["excluded"] == {"svc/items": {"BIZ_CONFLICT": detail["excluded_cases"]["BIZ_CONFLICT"]}}
    scenario = summary["scenario_business_result"]
    assert scenario["scope"] == "scenario_business_result"
    assert scenario["counts"] == {"cases": 1, "rules": 1}
    assert scenario["packages"]["svc/下单失败"]["rule_ids"] == ["BIZ_CONFLICT"]
