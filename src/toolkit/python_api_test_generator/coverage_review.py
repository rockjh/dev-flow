"""汇总已封印业务包的用例复核和静态可运行覆盖。"""

from ..core.redaction import redact


REVIEW_STATUSES = {"resolved", "unresolved", "conflict", "characterization"}


def batch_progress(meta, state):
    """按本批冻结的待补项计算增量，避免把之前已解决的用例计入本次。"""
    targets = {(scope, key) for scope, keys in meta.get("pending_review_cases", {}).items() for key in keys}
    for change in meta["changes"].values():
        for item in change.get("pending", []):
            if item.get("module_id") in change.get("changed_modules", []) and item.get("case_id"):
                targets.add((f"{item['service_id']}/{item['module_id']}", item["case_id"]))
    counts = dict.fromkeys(("resolved", "unresolved", "unreviewed", "characterization"), 0)
    for scope, key in sorted(targets):
        service, package = scope.split("/", 1)
        case = state["services"][service]["modules"][package]["cases"][key]
        status = case.get("review", {}).get("status")
        if status == "resolved":
            counts["resolved"] += 1
        elif status in REVIEW_STATUSES:
            counts["unresolved"] += 1
            counts["characterization"] += status == "characterization"
        else:
            counts["unreviewed"] += 1
    return {"initial": len(targets), **counts}


def scenario_coverage(state, service=None):
    """场景业务结果层覆盖：按场景包统计可执行用例与绑定的设计规则。"""
    scenarios = state.get("scenarios") if isinstance(state.get("scenarios"), dict) else {}
    packages = {}
    case_count = rule_ids = 0
    for scope, detail in sorted(scenarios.items()):
        # 业务场景包以 <服务>/<场景包> 归集；独立 E2E 使用自己的覆盖报告。
        if not isinstance(scope, str) or "/" not in scope:
            continue
        owner, _, _name = scope.partition("/")
        if service is not None and owner != service:
            continue
        detail = detail if isinstance(detail, dict) else {}
        cases = detail.get("cases") if isinstance(detail.get("cases"), dict) else {}
        rules = sorted({
            rule
            for link in cases.values() if isinstance(link, dict)
            for rule in (link.get("rules") if isinstance(link.get("rules"), list) else [])
        })
        packages[scope] = {"counts": {"cases": len(cases), "rules": len(rules)}, "rule_ids": rules}
        case_count += len(cases)
        rule_ids += len(rules)
    return {
        "scope": "scenario_business_result",
        "counts": {"cases": case_count, "rules": rule_ids},
        "packages": packages,
    }


def coverage_summary(state, service=None, module=None):
    counts = dict.fromkeys(("cases", "unreviewed", "unresolved", "characterization", "resolved", "runnable", "excluded"), 0)
    packages, issues = {}, {}
    scope_info = {}
    for service_id, detail in sorted(state["services"].items()):
        if service is not None and service_id != service:
            continue
        for module_id, package in sorted(detail["modules"].items()):
            if module is not None and module_id != module:
                continue
            scope = f"{service_id}/{module_id}"
            pending, runnable = package["pending_cases"], set(package["runnable_cases"])
            excluded_reasons = package.get("excluded_cases", {})
            if not isinstance(excluded_reasons, dict):
                excluded_reasons = {}
            # 场景业务结果层分支只用于覆盖说明，不是待确认、通过或应执行用例。
            scope_info[scope] = {"api_contract_only": True, "excluded_cases": dict(sorted(excluded_reasons.items()))}
            package_counts = dict.fromkeys(counts, 0)
            package_counts["excluded"] = len(excluded_reasons)
            unreviewed, unresolved = [], []
            for case_id, case in sorted(package["cases"].items()):
                package_counts["cases"] += 1
                review = case.get("review") or {}
                status = review.get("status")
                package_counts["runnable"] += case_id in runnable and status not in {"unresolved", "conflict", "characterization"}
                if status == "resolved":
                    package_counts["resolved"] += 1
                    continue
                if status in REVIEW_STATUSES:
                    unresolved.append(case_id)
                    package_counts["unresolved"] += 1
                    package_counts["characterization"] += status == "characterization"
                elif case_id in pending:
                    status = "unreviewed"
                    unreviewed.append(case_id)
                    package_counts["unreviewed"] += 1
                else:
                    continue
                reason = redact(review.get("conclusion") or pending.get(case_id) or "待复核")
                question = redact(review.get("question") or "").strip()
                # 仅归并相同的问题或原因，适用范围与各自结论仍逐条保留。
                identity = ("question", question) if question else (status, reason)
                issue = issues.setdefault(identity, {"question": question} if question else {"reason": reason})
                location = {"service_id": service_id, "module_id": module_id, "case_id": case_id, "status": status}
                if question:
                    location["conclusion"] = reason
                if review.get("sources"):
                    location["sources"] = list(review["sources"])
                issue.setdefault("cases", []).append(location)
            packages[scope] = {"counts": package_counts, "unreviewed_case_ids": unreviewed,
                               "unresolved_case_ids": unresolved}
            for key, count in package_counts.items():
                counts[key] += count
    status = ("partial" if counts["unreviewed"] else "incomplete" if counts["unresolved"] else
              "complete" if counts["cases"] else "empty")
    return {"status": status, "scope": "api_contract_only", "counts": counts, "packages": packages,
            "excluded": {scope: info["excluded_cases"] for scope, info in scope_info.items()},
            "issues": list(issues.values()),
            "scenario_business_result": scenario_coverage(state, service=service)}
