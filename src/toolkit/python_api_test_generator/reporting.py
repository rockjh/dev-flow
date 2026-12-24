"""按项目和运行 ID 保存回执，按协议接口汇总执行证据。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..core import artifacts
from ..core.redaction import redact
from . import runtime


_RUN_ID = re.compile(r"[0-9a-f]{32}")
_LOG = Path("logs/api-test.log")
_BUSINESS_PHASES = {"business", "observe"}


def _phase_role(phase: str) -> str:
    if phase in _BUSINESS_PHASES:
        return "business"
    return "test_support" if phase == "smoke" else "auxiliary"


def component_summary(tests: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总脱敏组件操作回执；只计数，不携带字段值或连接信息。"""
    totals: dict[str, dict[str, int]] = {}
    restoration = {"passed": 0, "failed": 0, "not_applicable": 0, "not_needed": 0}
    for case in tests:
        events = case.get("component_controls", ())
        if not events:
            continue
        for event in events:
            driver = event.get("driver")
            if driver not in {"mysql", "redis", "elasticsearch", "kafka", "sqlite"}:
                continue
            row = totals.setdefault(driver, {"observe": 0, "prepare": 0, "cleanup": 0})
            if event.get("action") in row and event.get("status") == "passed":
                row[event["action"]] += 1
        state = case.get("restoration")
        if state in restoration:
            restoration[state] += 1
    return {"by_driver": totals, "restoration": restoration}


def receipt_path(root: Path, run_id: str, *, command: str = "run", custom: tuple[str, str] | None = None) -> Path:
    if not _RUN_ID.fullmatch(run_id) or not re.fullmatch(r"[a-z][a-z-]*", command):
        raise runtime._error("无效的回执命令或运行 ID")
    state = artifacts.state_root().resolve()
    if state.is_relative_to(root) or root.is_relative_to(state):
        raise runtime._error("本机回执目录不得与 QA 目录重叠")
    key = hashlib.sha256(os.path.normcase(str(root.resolve())).encode("utf-8")).hexdigest()
    directory = state / "python-api" / key
    if custom is None:
        path = directory / command / run_id / "report.json"
    else:
        environment, service = custom
        if not runtime._ENVIRONMENT.fullmatch(environment) or not re.fullmatch(r"[a-z_][a-z0-9_]*", service):
            raise runtime._error("无效的自定义回执环境或服务")
        path = directory / "custom" / environment / service / run_id / "report.json"
    return runtime._inside(state, path)


def verification_targets(case: Any) -> list[dict[str, Any]]:
    if case.reason == "filtered":
        return []
    role = getattr(case, "endpoint_role", None)
    if case.script_operations:
        return [dict(service=row["service"], method=row["method"], path=row.get("protocol_path", row["path"]),
                     step_id=row.get("step_id"), operation_index=index,
                     role=_phase_role(row.get("phase", "business")))
                for index, row in enumerate(case.script_operations, 1) if row.get("kind") != "component"]
    if case.steps:
        return [dict(service=op.service, method=op.method, path=op.path, step_id=key,
                     role=_phase_role(phase))
                for key, (phase, op) in case.steps.items()]
    targets = getattr(case, "target_operations", None)
    return [dict(service=op.service, method=op.method, path=op.path, step_id=None,
                 role=role if role in {"test_support", "excluded"} else
                 "business" if targets is None or op in targets else "test_support")
            for op in dict.fromkeys((*case.operations, *(targets or ())))]


def _interface_result(case: dict, target: dict, requests: list[dict], assertions: list[dict]) -> tuple[str, str]:
    step_id = target["step_id"]
    step = next((row for row in case.get("steps", ()) if row["id"] == step_id), None)
    if case.get("observed_via") and case["status"] == "passed":
        return "passed", ""
    if any(row["outcome"] == "failed" for row in requests) or any(not row["passed"] for row in assertions):
        return "failed", "请求或断言失败"
    if step and step["status"] == "failed":
        return "failed", "验证步骤失败"
    if not requests:
        reason = case.get("reason")
        return "incomplete", "待确认" if reason == "pending" else reason or "未执行"
    if case.get("restoration") not in {None, "passed", "not_needed"}:
        return "incomplete", "恢复失败或尚未核实"
    verified = (requests[-1].get("verification_passed") is True if "operation_index" in target else
                step["status"] == "passed" if step else case["status"] == "passed")
    if verified and assertions and all(row["outcome"] == "completed" for row in requests):
        return "passed", ""
    if case["status"] == "failed" and step_id is None and case.get("pytest", {}).get("call") not in {"skipped", "xfailed"}:
        return "failed", "用例失败"
    return "incomplete", "仅部分执行或缺少验证回执"


def interface_summary(cases: list[dict]) -> dict[str, Any]:
    results = defaultdict(list)
    excluded = set()
    support = set()
    for case in cases:
        for target in case.get("verification_targets", ()):
            key = (target["service"], target["method"], target["path"])
            if target["role"] == "auxiliary":
                continue
            if target["role"] != "business":
                (excluded if target["role"] == "excluded" else support).add(key)
                continue
            step_id = target["step_id"]
            matches = [row for row in case.get("requests", ())
                       if (row.get("service"), row.get("method"), row.get("protocol_path")) == key
                       and ("operation_index" not in target or row.get("operation_index") == target["operation_index"])
                       and (row.get("step_id") == step_id or step_id is None and row.get("step_id") == runtime.MOCK_BUSINESS_STEP)]
            request_ids = {row["id"] for row in matches}
            assertions = [row for row in case.get("assertions", ()) if row["request_id"] in request_ids]
            results[key].append(_interface_result(case, target, matches, assertions))

    def entry(key):
        service, method, path = key
        return {"service": service, "method": method, "protocol_path": path}

    def counts(rows):
        return {"total": len(rows), **{status: sum(row["status"] == status for row in rows)
                                       for status in ("passed", "failed", "incomplete")}}

    rows = []
    for key, outcomes in sorted(results.items()):
        statuses = {status for status, _ in outcomes}
        status = "failed" if "failed" in statuses else "passed" if statuses == {"passed"} else "incomplete"
        rows.append({**entry(key), "status": status, "reasons": sorted({reason for _, reason in outcomes if reason})})
    return {"totals": counts(rows), "services": {service: counts([row for row in rows if row["service"] == service])
                                                 for service in sorted({row["service"] for row in rows})},
            "interfaces": rows, "support": [entry(key) for key in sorted(support)],
            "excluded": [entry(key) for key in sorted(excluded)]}


def log_path(root: Path) -> Path:
    path = runtime._inside(root, root / _LOG)
    if os.path.lexists(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise runtime._error("执行日志必须是独占普通文件")
    if path.parent.exists() and not path.parent.is_dir():
        raise runtime._error("执行日志目录不可写")
    return path


def append_log(root: Path, report: dict[str, Any]) -> str:
    path = log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = report.get("tests", report.get("items", []))
    safe_fields = ("service", "module", "scenario", "case_id", "key_sha256", "status", "reason", "restoration",
                   "http_status", "requests", "assertions", "steps", "data_controls", "mock_controls", "verification_targets",
                   "component_controls")
    entry = {key: report[key] for key in ("run_id", "started_at", "finished_at", "environment", "scope", "status",
                                          "exit_code", "error", "artifact_path") if key in report}
    entry["cases"] = [{key: row[key] for key in safe_fields if key in row} for row in rows]
    data = (json.dumps(redact(entry), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    # 每次运行用一次追加写入，方便并发时按完整记录读取。
    with path.open("ab", buffering=0) as stream:
        if stream.write(data) != len(data):
            raise OSError("执行日志未完整写入")
    return _LOG.as_posix()


def show_summary(report: dict[str, Any]) -> None:
    if not sys.stderr.isatty():
        return
    status = report["status"]
    summary = report.get("interface_summary", interface_summary([]))
    rows = [*summary["services"].items(), ("合计", summary["totals"])]
    lines = [f"执行结果 {status}", "服务\t接口总数\t成功\t失败\t未完成"]
    lines.extend(f"{name}\t{row['total']}\t{row['passed']}\t{row['failed']}\t{row['incomplete']}" for name, row in rows)
    lines.append(f"支撑接口 {len(summary['support'])}，已排除接口 {len(summary['excluded'])}")
    for label, key in (("用例", "case_counts" if "case_counts" in report else "counts"), ("场景", "scenario_counts")):
        if key in report:
            row = report[key]
            lines.append(f"{label}\t总数 {row['total']}，通过 {row['passed']}，失败 {row['failed']}，未执行 {row['unexecuted']}")
    if report.get("log_path"):
        lines.append(f"日志\tqa/{report['log_path']}")
    if report.get("component_summary"):
        drivers = report["component_summary"]["by_driver"]
        if drivers:
            lines.append("组件\t" + "，".join(
                f"{name} 观察 {value['observe']} / 准备 {value['prepare']} / 清理 {value['cleanup']}"
                for name, value in sorted(drivers.items())))
    if report.get("error"):
        lines.append(report["error"])
    try:
        print(redact("\n".join(lines)), file=sys.stderr)
    except (OSError, UnicodeError):
        pass
