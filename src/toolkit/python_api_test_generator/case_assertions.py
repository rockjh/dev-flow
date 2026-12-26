"""用于 python-api 完成度与断言检查的纯函数辅助。"""


from __future__ import annotations

import json
from typing import Any


def _database_steps(case: dict[str, Any]) -> list[dict[str, Any]]:
    """读取字典形态的数据库步骤，忽略其他形态。"""
    value = case.get("database_steps", [])
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def case_completion_errors(case: dict[str, Any]) -> list[str]:
    case_id = str(case.get("id", "<unknown>"))
    errors: list[str] = []
    if case.get("review_required") is True or case.get("manual_review") is True or case.get("status") == "draft":
        errors.append(f"case {case_id} is still draft or requires review")
    assertions = case.get("assertions")
    precise_keys = {
        "equals", "eq", "contains", "matches", "type", "length", "minimum",
        "maximum", "nullable", "is_null", "equals_variable", "items", "item_type",
    }
    has_database_assertion = any(
        step.get("phase") == "assertion"
        and isinstance(step.get("expected"), dict)
        and bool(step["expected"])
        for step in _database_steps(case)
    )
    # 契约层失败响应在协议只声明状态码时，expected.http_status 就是全部可验证事实。
    expected_status = (case.get("expected") or {}).get("http_status") if isinstance(case.get("expected"), dict) else None
    contract_status_only = (
        type(expected_status) is int and not 200 <= expected_status < 300
    )
    if not has_database_assertion and not contract_status_only and (not isinstance(assertions, list) or not any(
        isinstance(item, dict) and bool(precise_keys & set(item))
        for item in assertions
    )):
        errors.append(f"case {case_id} has no exact assertion eligible for verified completion")
    if isinstance(assertions, list) and any(
        isinstance(item, dict) and item.get("exists") is True and not _assertion_is_exact(item)
        for item in assertions
    ):
        errors.append(f"case {case_id} contains an existence-only assertion")
    return errors


def _assertion_is_exact(assertion: Any) -> bool:
    return (
        isinstance(assertion, dict) and bool({
            "equals", "eq", "contains", "matches", "length", "minimum", "maximum",
            "equals_variable", "items", "item_type", "is_null",
        } & set(assertion))
    ) or (isinstance(assertion, dict) and assertion.get("exists") is False)


def contract_assertion_errors(case: dict[str, Any]) -> list[str]:
    """API 契约层失败响应的断言：只核对协议声明的状态及声明字段的精确值。"""
    expected = case.get("expected") if isinstance(case.get("expected"), dict) else {}
    status = expected.get("http_status")
    if not isinstance(status, int) or 200 <= status < 300:
        return []
    case_id = str(case.get("id", "<unknown>"))
    assertions = [item for item in case.get("assertions", []) if isinstance(item, dict)]
    status_assertions = [item for item in assertions if "status" in item]
    if any(set(item) != {"status"} or item["status"] != status for item in status_assertions):
        return [f"contract case {case_id} conflicts with the declared HTTP status"]
    for item in assertions:
        if "status" not in item and not _assertion_is_exact(item):
            return [f"contract case {case_id} has no exact declared response assertion"]
    return []


def success_assertion_errors(case: dict[str, Any]) -> list[str]:
    if not case_covers_scenario(case, "success"):
        return []
    case_id = str(case.get("id", "<unknown>"))
    assertions = [item for item in case.get("assertions", []) if isinstance(item, dict)]
    expected = case.get("expected", {}) if isinstance(case.get("expected"), dict) else {}
    business_path = str(expected.get("business_code_path", "$.code"))
    business_value = expected.get("business_code")
    business_assertions = [
        item for item in assertions
        if str(item.get("path")) in {"$.status", "$.errorCode", "$.code", business_path}
        and ("equals" in item or "eq" in item)
    ]
    if business_value is not None:
        business_assertions.append({"path": business_path, "equals": business_value})
    success_values = {0, "0", 200, "200", True, "true", "ok", "success", "SUCCESS", "OK"}
    def is_success_value(value: Any) -> bool:
        return value in success_values or (
            isinstance(value, int) and not isinstance(value, bool) and 200 <= value < 300
        ) or (isinstance(value, str) and value.isdigit() and 200 <= int(value) < 300)

    exact_assertions = [item for item in assertions if _assertion_is_exact(item)]
    # A reviewed design may express the success result as a lifecycle state
    # (`$.status` / `$.state`) instead of a business-code envelope. The state
    # assertion is then the business result; it must not be read as a failing
    # non-success business code.
    design_state = (
        case.get("source") == "design"
        and str(expected.get("state", "")).strip()
        and any(
            str(item.get("path")) in {"$.status", "$.state"}
            and item.get("equals") == expected.get("state")
            for item in exact_assertions
        )
    )
    if design_state:
        business_assertions = []
    if business_assertions and any(
        not is_success_value(item.get("equals", item.get("eq")))
        for item in business_assertions
    ):
        return [f"success case {case_id} has no exact business-success assertion"]
    if not business_assertions and not exact_assertions:
        return [f"success case {case_id} has no exact business result or state assertion"]
    business_paths = {str(item.get("path")) for item in business_assertions}
    has_database_assertion = any(
        step.get("phase") == "assertion"
        and isinstance(step.get("expected"), dict)
        and bool(step["expected"])
        for step in _database_steps(case)
    )
    if business_assertions and not has_database_assertion and not any(
        _assertion_is_exact(item) and str(item.get("path")) not in business_paths
        for item in assertions
    ):
        return [f"success case {case_id} has no exact result-field or request/response assertion"]
    return []


def query_assertion_errors(case: dict[str, Any]) -> list[str]:
    if not case_covers_scenario(case, "query"):
        return []
    expected = case.get("expected", {}) if isinstance(case.get("expected"), dict) else {}
    status = expected.get("http_status")
    if isinstance(status, int) and status >= 400:
        return []
    case_id = str(case.get("id", "<unknown>"))
    assertions = [item for item in case.get("assertions", []) if isinstance(item, dict)]
    if "__NO_MATCH__" in canonical_json(case.get("request", {})) and not any(
        item.get("length") == 0 for item in assertions
    ):
        return [f"query case {case_id} has no exact empty-result assertion"]
    result_roots = ("$.data", "$.result", "$.items", "$.list", "$.records", "$.content", "$.page", "$.total")
    if not any(
        _assertion_is_exact(item)
        and (
            str(item.get("path", "")) == "$"
            or any(str(item.get("path", "")).startswith(root) for root in result_roots)
        )
        for item in assertions
    ):
        return [f"query case {case_id} has no exact result or pagination assertion"]
    return []


def case_covers_scenario(case: dict[str, Any], category: str) -> bool:
    direct = str(case.get("scenario") or case.get("category") or "").strip().lower()
    if direct == category:
        return True
    scenarios = case.get("scenarios")
    return (
        isinstance(scenarios, dict)
        and isinstance(scenarios.get(category), dict)
        and scenarios[category].get("applicable") is True
    )
