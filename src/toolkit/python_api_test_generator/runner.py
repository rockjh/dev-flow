"""按清单受控收集和执行 pytest，并生成当前执行回执。"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from types import ModuleType
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from ..core.artifacts import io_path, write_json
from ..core.errors import DevflowError, ExitCode
from ..core.redaction import redact
from . import mock_controls as mocks, reporting, runtime
from .transport import METHODS, READ_METHODS, _NETWORK_ALLOWED, checked_path


_PACKAGE = re.compile(r"[a-z_][a-z0-9_]*")
_SCENARIO = re.compile(r"[\w-]+")
_ID = re.compile(r"[\w.-]+")
_ORDER = {"POST": 0, "GET": 1, "HEAD": 1, "OPTIONS": 1, "PUT": 2, "PATCH": 2, "DELETE": 3}
_RUNTIME_IMPORTS = {"JSON_UNSET", "request", "assert_case", "case_data", "scenario_step", "scenario_data", "scenario_environment", "poll_until",
                    "component_observe", "component_prepare", "component_cleanup"}
_PURE_IMPORTS = {
    "__future__", "pytest", "typing", "collections.abc", "urllib.parse", "dataclasses", "contextlib", "uuid", "datetime",
}
_OPERATING_PHASES = ("smoke", "prepare", "business", "observe")
_RESTORE_PHASES = {"cleanup", "verify"}


@dataclass
class Case:
    suite: str
    id: str
    path: Path | None
    function: str | None
    selected: bool
    reason: str = ""
    service: str | None = None
    module: str | None = None
    scenario: str | None = None
    operations: tuple[runtime.Operation, ...] = ()
    steps: dict[str, tuple[str, runtime.Operation]] = field(default_factory=dict)
    services: tuple[str, ...] = ()
    values: Any = None
    required_assertions: list[dict[str, Any]] = field(default_factory=list)
    recovery: dict[str, str] = field(default_factory=dict)
    data_controls: dict[str, Any] | None = None
    data_path: Path | None = None
    mock_controls: list[dict[str, Any]] = field(default_factory=list)
    script_operations: tuple[dict[str, Any], ...] = ()
    component_operations: tuple[dict[str, Any], ...] = ()
    requires_project_mock: bool = False
    target_operations: tuple[runtime.Operation, ...] | None = None
    endpoint_role: str | None = None
    characterization: bool = False

    def receipt(self, root: Path) -> dict[str, Any]:
        return {
            "suite": self.suite, "case_id": self.id, "service": self.service, "module": self.module,
            "scenario": self.scenario, "participants": list(self.services), "path": self.path.relative_to(root).as_posix() if self.path else None,
            "status": "unexecuted", "reason": self.reason or "未获得 pytest 执行回执", "selected": self.selected,
            **({"characterization": True} if self.characterization else {}),
        }


def _scope(suite: str, service: str | None, module: str | None, scenario: str | None,
           script: str | None = None, case_ids: list[str] | None = None) -> None:
    if (
        suite not in {"api", "e2e", "all"} or (module or script is not None) and suite != "api"
        or script is not None and (not script or not module)
        or module is not None and service is None or scenario is not None and suite != "e2e"
        or any(value is not None and not _PACKAGE.fullmatch(value) for value in (service, module))
        or scenario is not None and not _ID.fullmatch(scenario)
    ):
        raise runtime._error("suite、service、module 或 scenario 的组合无效", ExitCode.ARGUMENT)
    if case_ids is not None:
        if suite != "api" or not service or not module:
            raise runtime._error("--case 需要 --suite api、--service 和 --module", ExitCode.ARGUMENT)
        if not isinstance(case_ids, list) or not case_ids or any(
            not isinstance(case_id, str) or not _ID.fullmatch(case_id) for case_id in case_ids
        ) or len(set(case_ids)) != len(case_ids):
            raise runtime._error("--case 必须提供非空且不重复的稳定用例 ID", ExitCode.ARGUMENT)


def _list_rows(root: Path, path: Path, key: str) -> list[dict[str, Any]]:
    value, _ = runtime._read_yaml(root, path)
    rows = value.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise runtime._error(f"清单必须定义 {key} 列表")
    return rows


def _test_path(root: Path, directory: Path, raw: Any) -> Path:
    if not isinstance(raw, str) or "\\" in raw or ":" in raw or Path(raw).is_absolute() or ".." in Path(raw).parts:
        raise runtime._error("测试必须引用 QA 内的 POSIX 相对路径")
    path = runtime._inside(root, root / raw)
    if path.parent != directory or not re.fullmatch(r"test_[\w-]+\.py", path.name) or not path.is_file():
        raise runtime._error("清单引用的测试路径不在选定目录内或不存在")
    return path


def _operation(service: str, method: Any, path: Any, side_effect: Any = None, *,
               reviewed_effect: Any = None) -> runtime.Operation:
    try:
        checked_path(path)
    except (ValueError, TypeError, UnicodeError):
        raise runtime._error("清单接口的协议路径无效") from None
    if not isinstance(method, str) or method not in METHODS:
        raise runtime._error("清单接口的方法或副作用无效")
    if reviewed_effect is not None:
        if reviewed_effect not in ("read", "write", "unknown") or side_effect != reviewed_effect:
            raise runtime._error("经复核的操作影响与已绑定请求不一致")
        return runtime.Operation(service, method, path, reviewed_effect != "read", reviewed_effect)
    if side_effect not in (None, "read", "write"):
        raise runtime._error("清单接口的方法或副作用无效")
    if side_effect == "read" and method not in READ_METHODS:
        raise runtime._error("写方法不得声明为只读步骤")
    return runtime.Operation(service, method, path, side_effect == "write" or method not in READ_METHODS)


def _e2e_cases(root: Path, scenarios: list[dict[str, Any]], files: set[Path]) -> list[Case]:
    output = []
    for row in scenarios:
        identifier, name = row["id"], row["name"]
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or not _SCENARIO.fullmatch(name):
            raise runtime._error("场景 ID 或目录名无效")
        primary = row.get("primary_service")
        if not isinstance(primary, str) or not _PACKAGE.fullmatch(primary):
            raise runtime._error("场景缺少有效主服务")
        directory = root / "scenarios" / primary / name
        source = _test_path(root, directory, row["path"])
        data_path = runtime._inside(root, root / row["data_ref"])
        if data_path.parent != directory:
            raise runtime._error("场景业务数据必须与测试脚本同级")
        files.add(data_path)
        files.add(runtime._inside(root, root / row["definition_ref"]))
        steps: dict[str, tuple[str, runtime.Operation]] = {}
        ready = row["status"] == "ready"
        services = tuple(row["services"])
        if ready:
            if not services or not all(isinstance(item, str) and _PACKAGE.fullmatch(item) for item in services):
                raise runtime._error("场景未定义有效的依赖服务")
            previous = -1
            for step in row["steps"]:
                key, phase, service = step["id"], step["phase"], step["service"]
                phase_order = _OPERATING_PHASES.index(phase) if phase in _OPERATING_PHASES else 4 if phase in _RESTORE_PHASES else -1
                if key in steps or not _ID.fullmatch(key) or phase_order < 0 or previous > phase_order or service not in services:
                    raise runtime._error("场景步骤不在已声明的顺序或服务范围")
                operation = _operation(service, step["method"], step["path"], step.get("side_effect"))
                if phase == "smoke" and (operation.write or operation.method not in {"GET", "HEAD"}):
                    raise runtime._error("场景冒烟必须绑定只读 GET 或 HEAD")
                previous = phase_order
                steps[key] = phase, operation
            observed_phases = {phase for phase, _ in steps.values()}
            if not {"smoke", "business", "observe"} <= observed_phases:
                raise runtime._error("运行场景缺少只读冒烟、业务步骤或最终验证")
            if any(item.write for _, item in steps.values()) and not _RESTORE_PHASES <= observed_phases:
                raise runtime._error("包含写入的场景必须声明恢复和恢复校验")
        recovery = {ref: item["after"] for item in row.get("cleanup", []) for ref in (item["cleanup"], item["verify"])}
        output.append(Case("e2e", identifier, source, None, ready, "" if ready else "pending",
                           service=primary or (services[0] if services else None), scenario=name, steps=steps,
                           services=services, recovery=recovery, data_path=data_path))
    return output


def _static_script(root: Path, path: Path, *, business: bool = False) -> set[Path]:
    runtime._inside(root, path)
    try:
        tree = ast.parse(path.read_bytes(), filename=path.relative_to(root).as_posix())
    except (OSError, UnicodeError, SyntaxError):
        raise runtime._error(f"Python 文件无法解析 {path.relative_to(root).as_posix()}") from None

    def fail(node: ast.AST) -> None:
        raise runtime._error(f"脚本含未批准的导入、收集期操作或 pytest hook {path.relative_to(root).as_posix()}:{node.lineno}")

    imported: set[Path] = set()
    direct_calls: set[ast.Call] = set()
    direct_guard: ast.If | None = None
    decorators = {"pytest.mark.case_id", "pytest.mark.scenario_id", "pytest.mark.business_e2e", "pytest.mark.parametrize"}
    if business:
        decorators |= {"pytest.mark.requires_mock", "pytest.mark.design_rule"}
    for node in tree.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'":
            expected = None
            if path.suffix == ".py" and path.name.startswith("test_") and len(path.relative_to(root).parts) == 4:
                group, service, owner, _ = path.relative_to(root).parts
                if group in {"api", "scenarios"}:
                    expected = f"raise SystemExit(run_script(__file__, {'api' if group == 'api' else 'e2e'!r}, {service!r}, {owner!r}))"
            if direct_guard is not None or node.orelse or len(node.body) != 1 or ast.unparse(node.body[0]) != expected:
                fail(node)
            direct_guard = node
            direct_calls.update(item for item in ast.walk(node) if isinstance(item, ast.Call))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "run_script" and node not in direct_calls:
            fail(node)
        if isinstance(node, ast.Name) and node.id in {"open", "__import__", "eval", "exec", "compile", "globals", "locals", "vars"}:
            fail(node)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id in {"__name__", "__file__", "run_script", "SystemExit"}:
            fail(node)
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            fail(node)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [item.name for item in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                if name == "toolkit.python_api_test_generator.runtime" and isinstance(node, ast.ImportFrom):
                    if not node.level and all(item.name in _RUNTIME_IMPORTS for item in node.names):
                        continue
                elif name == "toolkit.python_api_test_generator.scenario_runtime" and isinstance(node, ast.ImportFrom):
                    if not node.level and all(item.name in ({"run_key"} if business else {"run_key", "run_step"}) for item in node.names):
                        continue
                elif name == "toolkit.python_api_test_generator.launchers" and isinstance(node, ast.ImportFrom):
                    if direct_calls and not node.level and len(node.names) == 1 and node.names[0].name == "run_script" and not node.names[0].asname:
                        continue
                elif business and isinstance(node, ast.ImportFrom) and re.fullmatch(
                    r"qa\.api\.[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*\.(?!test_)[a-z][a-z0-9_]*", name
                ):
                    if not node.level and all(item.name.isidentifier() and not item.name.startswith("_") for item in node.names):
                        module_path = root.joinpath(*name.split(".")[1:])
                        if module_path.exists() or module_path.is_symlink():
                            fail(node)
                        imported.add(module_path.with_suffix(".py"))
                        continue
                elif name in _PURE_IMPORTS:
                    if not isinstance(node, ast.ImportFrom) or not node.level and all(item.name.isidentifier() and not item.name.startswith("_") for item in node.names):
                        continue
                fail(node)
        elif (isinstance(node, ast.Name) and node.id in {"pytest_plugins", "pytestmark", "collect_ignore", "collect_ignore_glob"}
              or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("pytest_")):
            fail(node)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Pass)) or node is direct_guard:
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, ast.Assign):
            if not all(isinstance(target, ast.Name) for target in node.targets):
                fail(node)
            if node.value is not None and isinstance(node.value, ast.Name) and node.value.id == "JSON_UNSET":
                continue
            try:
                ast.literal_eval(node.value)
                continue
            except (ValueError, TypeError):
                fail(node)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                code = ast.unparse(decorator.func if isinstance(decorator, ast.Call) else decorator)
                if code not in decorators:
                    fail(decorator)
                if isinstance(decorator, ast.Call):
                    # 参数化数据允许内联字面量和 pytest.param 的稳定用例标记。
                    values = [*decorator.args, *(item.value for item in decorator.keywords)]
                    for value in values:
                        for sub in ast.walk(value):
                            if isinstance(sub, ast.Call) and ast.unparse(sub.func) not in {"pytest.param", "pytest.mark.case_id"}:
                                fail(decorator)
                            if isinstance(sub, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.NamedExpr)):
                                fail(decorator)
                            if business and isinstance(sub, ast.Name) and sub.id != "pytest":
                                fail(decorator)
            for value in [*node.args.defaults, *(item for item in node.args.kw_defaults if item is not None)]:
                if isinstance(value, ast.Name) and value.id == "JSON_UNSET":
                    continue
                try:
                    ast.literal_eval(value)
                except (TypeError, ValueError):
                    fail(node)
            if not any(isinstance(item, ast.ImportFrom) and item.module == "__future__" and any(
                alias.name == "annotations" for alias in item.names
            ) for item in tree.body):
                annotations = [node.returns, *(item.annotation for item in [*node.args.args, *node.args.posonlyargs, *node.args.kwonlyargs])]
                if node.args.vararg:
                    annotations.append(node.args.vararg.annotation)
                if node.args.kwarg:
                    annotations.append(node.args.kwarg.annotation)
                if any(annotation and any(isinstance(sub, ast.Call) for sub in ast.walk(annotation)) for annotation in annotations):
                    fail(node)
            continue
        fail(node)
    return imported


def validate_selection(
    qa_root: Path, *, suite: str, service: str | None = None, module: str | None = None,
    scenario: str | None = None, case_ids: list[str] | None = None,
) -> list[Case]:
    """只读检验精确执行范围及收集期安全规则。"""
    cases, _, _ = _select_cases(qa_root, suite=suite, service=service, module=module, scenario=scenario,
                                 case_ids=case_ids)
    return cases


def _select_cases(
    qa_root: Path, *, suite: str, service: str | None, module: str | None, scenario: str | None,
    script: str | None = None, case_ids: list[str] | None = None,
) -> tuple[list[Case], list[dict[str, Any]], set[Path]]:
    from .business import active

    root = qa_root.resolve()
    if not root.is_dir():
        raise runtime._error("QA 根目录不存在", ExitCode.NOT_FOUND)
    _scope(suite, service, module, scenario, script, case_ids)
    files: set[Path] = set()
    business = active(root)
    if business:
        from .business_run import select

        cases = select(root, suite=suite, service=service, module=module, scenario=scenario,
                       script=script, case_ids=case_ids, files=files)
        files.add(root / "contracts" / "coverage.yaml")
        if case_ids is not None:
            indexed = {case.id: case for case in cases}
            if missing := [case_id for case_id in case_ids if case_id not in indexed]:
                raise runtime._error(f"选定范围内找不到 API 用例：{', '.join(missing)}", ExitCode.NOT_FOUND)
            for case_id in case_ids:
                if not indexed[case_id].selected:
                    raise runtime._error(f"选定 API 用例 {case_id} 不可执行：{indexed[case_id].reason}")
    else:
        if suite in {"api", "all"}:
            raise runtime._error("Python API 只接受独立测试仓的业务包与 data.json，旧项目请一次性重建",
                                 ExitCode.GATE_FAILED)
        cases = []
    scenario_rows: list[dict[str, Any]] = []
    if not business and (suite == "e2e" or suite == "all" and (root / "scenarios").exists()):
        from .e2e_generation import check_e2e

        scenario_rows = check_e2e(root, scenario=scenario, service=None if suite == "all" else service,
                                  layout="workspace")
        cases.extend(_e2e_cases(root, scenario_rows, files))
        if suite == "all" and service:
            cases = [case for case in cases if case.service == service]
    bindings = []
    scripts = {case.path for case in cases if case.path and (case.selected or case.reason == "pending")}
    pending = set(scripts)
    checked: set[Path] = set()
    while pending:
        path = min(pending)
        pending.remove(path)
        checked.add(path)
        imported = _static_script(root, path, business=business)
        allowed = {(case.service, case.module) for case in cases if case.path == path and case.suite == "api"}
        if allowed:
            for item in imported:
                if item.relative_to(root).parts[1:3] not in allowed:
                    raise runtime._error("接口测试导入选定服务以外的共享操作")
        ancestors = {parent / "__init__.py" for parent in path.parents if parent.is_relative_to(root) and parent != root}
        pending.update((imported | {item for item in ancestors if item.exists()}) - checked)
    return cases, bindings, files | checked


def _prepare_scenario(root: Path, case: Case, env: runtime.Environment) -> dict[str, Any]:
    path = runtime._inside(root, case.data_path)
    try:
        value = json.loads(path.read_bytes())
    except (OSError, UnicodeError, ValueError):
        raise runtime._error("场景业务数据缺失或格式无效") from None
    if not isinstance(value, dict):
        raise runtime._error("场景业务数据必须按环境分组")
    data = value.get(env.name, value.get("default") if set(value) == {"default"} else None)
    if not isinstance(data, dict):
        raise runtime._error("场景业务数据缺少当前环境配置")
    def resolve_data(value: Any) -> Any:
        if isinstance(value, dict):
            # 请求头留给 HTTP 层解析，凭据只接受原始变量引用。
            result = {}
            for key, item in value.items():
                if key in {"headers", "signing"}:
                    runtime._resolve(item, env.environ)
                    result[key] = item
                else:
                    result[key] = resolve_data(item)
            return result
        if isinstance(value, list):
            return [resolve_data(item) for item in value]
        return runtime._resolve(value, env.variables)

    return resolve_data(data)


class _PytestPlugin:
    def __init__(self, root: Path, cases: list[Case], env: runtime.Environment, data: dict[int, dict[str, Any]],
                 report: dict[str, Any], checkpoint: Path) -> None:
        self.root, self.cases, self.env, self.data = root, cases, env, data
        self.report, self.checkpoint = report, checkpoint
        self.bindings: dict[str, int] = {}

    def pytest_configure(self, config: Any) -> None:
        for marker in ("case_id(id)", "scenario_id(id)", "business_e2e", "requires_mock", "design_rule(id)"):
            config.addinivalue_line("markers", marker)

    def pytest_collection_modifyitems(self, session: Any, config: Any, items: list[Any]) -> None:
        import pytest

        possible = {(case.path, case.id): index for index, case in enumerate(self.cases) if case.path}
        expected = {index for index, case in enumerate(self.cases) if case.selected}
        collected: dict[int, Any] = {}
        discarded = []
        for item in items:
            markers = list(item.iter_markers("case_id"))
            if not markers and item.get_closest_marker("business_e2e"):
                markers = list(item.iter_markers("scenario_id"))
            key = markers[0].args[0] if len(markers) == 1 and len(markers[0].args) == 1 and not markers[0].kwargs else None
            index = possible.get((item.path, key)) if isinstance(key, str) else None
            if index is None or index in collected:
                self.report["error"] = "pytest 收集到未知、缺标记或重复的节点"
                pytest.exit(self.report["error"], returncode=int(ExitCode.GATE_FAILED))
            case = self.cases[index]
            if case.function is not None and item.name != case.function or not case.script_operations and case.suite == "e2e" and (
                item.get_closest_marker("business_e2e") is None
                or [marker.args for marker in item.iter_markers("scenario_id")] != [(case.id,)]
            ):
                self.report["error"] = "pytest 节点与清单的函数或场景标记不符"
                pytest.exit(self.report["error"], returncode=int(ExitCode.GATE_FAILED))
            if case.script_operations and bool(item.get_closest_marker("requires_mock")) != case.requires_project_mock:
                self.report["error"] = "pytest 节点与已审核的 Mock 依赖声明不符"
                pytest.exit(self.report["error"], returncode=int(ExitCode.GATE_FAILED))
            if index not in expected:
                discarded.append(item)
            collected[index] = item
        if expected - collected.keys():
            self.report["error"] = "pytest 缺少已选清单节点"
            pytest.exit(self.report["error"], returncode=int(ExitCode.GATE_FAILED))
        items[:] = [collected[index] for index in sorted(expected)]
        config.hook.pytest_deselected(items=discarded)
        self.bindings = {item.nodeid: index for index, item in collected.items() if index in expected}
        self.report["collected"] = len(self.bindings)
        write_json(self.checkpoint, self.report)

    def pytest_runtest_protocol(self, item: Any, nextitem: Any) -> None:
        # 由初始化阶段将此方法注册为 hookwrapper。
        from .business_run import operation_evidence

        index = self.bindings[item.nodeid]
        receipt = self.report["tests"][index]
        case = self.cases[index]
        state = runtime.Invocation(self.root, self.env, case.operations, case.steps, self.data.get(index, {}),
                                   recovery=case.recovery, checkpoint=lambda: write_json(self.checkpoint, self.report),
                                   case_id=case.id if case.suite == "api" else None, requires_mock=bool(case.mock_controls),
                                   script_operations=case.script_operations,
                                   component_operations=case.component_operations)
        receipt.update(node_id=item.nodeid, pytest={}, requests=state.requests, assertions=state.assertions, steps=state.step_results)
        if case.recovery:
            receipt["restoration"] = "unknown"
        try:
            with runtime.invocation(state):
                yield
        finally:
            phases = receipt["pytest"]
            assertions = state.assertions
            declared = [runtime._resolve_assertion(spec, state.environment.variables, state.mock_markers)
                        for spec in case.required_assertions] if assertions else []
            by_response = ([spec for key, spec in state.assertion_specs if key == request["id"]]
                           for request in state.requests if not case.mock_controls or request["step_id"] == runtime.MOCK_BUSINESS_STEP)
            declared_observed = not declared or any(all(any(runtime._same(spec, actual) for actual in observed) for spec in declared) for observed in by_response)
            if not phases or "call" not in phases and all(phase == "passed" for phase in phases.values()):
                status, reason = "unexecuted", "pytest 未执行测试函数"
            elif any(phase != "passed" for phase in phases.values()):
                status, reason = "failed", "pytest 设置、测试或恢复阶段失败或跳过"
            elif (
                not state.requests or any(event["outcome"] != "completed" for event in state.requests)
                or not declared_observed or not assertions or not all(event["passed"] for event in assertions)
                or any(not operation_evidence(state, ordinal) for ordinal in range(1, len(case.script_operations) + 1)
                       if case.script_operations[ordinal - 1].get("kind") != "component")
                or case.steps and (
                    [event["id"] for event in state.step_results] != list(case.steps)
                    or any(event["status"] != "passed" for event in state.step_results)
                )
            ):
                status, reason = "failed", "请求、响应断言或场景步骤回执缺失或失败"
            else:
                status, reason = "passed", ""
            if case.steps:
                recovered = {event["id"] for event in state.step_results if event["status"] == "passed"}
                started_writes = {event["step_id"] for event in state.requests if event.get("step_id") in case.steps
                                  and case.steps[event["step_id"]][1].write and case.steps[event["step_id"]][0] not in _RESTORE_PHASES
                                  and event["outcome"] != "blocked"}
                required = {step for step, (phase, _) in case.steps.items() if phase in _RESTORE_PHASES
                            and not _.service.startswith("component:")
                            and (not case.script_operations or case.recovery[step] in started_writes)}
                component_prepared = any(event.get("action") == "prepare" and event.get("status") in {"started", "passed"}
                                         for event in receipt.get("component_controls", ()))
                if component_prepared:
                    component_events = receipt.get("component_controls", ())
                    failed_component = any(event.get("status") == "failed" and event.get("action") in {"cleanup", "restore", "verify", "prepare"}
                                           for event in component_events)
                    restored_component = any(event.get("action") == "verify" and event.get("status") in {"passed", "not_applicable"}
                                             for event in component_events)
                    prepared_drivers = {event.get("driver") for event in component_events
                                        if event.get("action") == "prepare" and event.get("status") in {"started", "passed"}}
                    only_kafka = prepared_drivers == {"kafka"}
                    if failed_component or not restored_component or required - recovered:
                        receipt["restoration"] = "failed"
                    elif only_kafka and not required:
                        receipt["restoration"] = "not_applicable"
                    else:
                        receipt["restoration"] = "passed"
                else:
                    receipt["restoration"] = "passed" if required and required <= recovered else "failed" if started_writes else "not_needed"
                if receipt.get("restoration") == "failed":
                    status, reason = "failed", "组件或服务数据恢复失败或尚未核实"
            receipt.update(status=status, reason=reason)
            write_json(self.checkpoint, self.report)

    def pytest_runtest_call(self, item: Any) -> None:
        with self._pytest_runtest_call(item):
            yield

    @contextmanager
    def _pytest_runtest_call(self, item: Any):
        case_index = self.bindings[item.nodeid]
        case = self.cases[case_index]
        state = runtime._current()
        receipt = self.report["tests"][case_index]

        if case.component_operations:
            from .component_controls import ComponentSession, validate_case

            source_map = validate_case(case, self.env, self.root)
            session = ComponentSession(self.root, self.env, self.report["run_id"], source_map,
                                       lambda event: (receipt.setdefault("component_controls", []).append(event),
                                                      state.component_events.append(event), state.checkpoint()),
                                       case.component_operations)
            state.component_session = session
            try:
                yield
            finally:
                session.finalize()
                receipt["component_controls"] = [
                    {k: v for k, v in event.items() if k not in {"value", "values"}} for event in receipt.get("component_controls", [])]
                if getattr(session, "finalize_failed", False):
                    receipt["restoration"] = "failed"
                missing = len(session.declarations) - state.component_cursor
                if missing and receipt.get("pytest", {}).get("call") == "passed":
                    receipt["pytest"]["call"] = "failed"
                    receipt["component_operations_missing"] = missing
                    raise AssertionError("组件操作步骤未全部执行")
            return

        if not case.data_controls and not case.mock_controls:
            yield
            return

        def emit(event: dict[str, Any]) -> None:
            receipt.setdefault("data_controls", []).append(event)
            state.checkpoint()

        data_context = (_make_data_controls(self.root, self.env, self.report["run_id"], emit).case(case.data_controls)
                        if case.data_controls else nullcontext())
        try:
            with data_context as observed:
                fixture_variables = observed.variables if observed else {}
                state.environment = replace(self.env, environ={**self.env.environ, **fixture_variables})
                if case.mock_controls:
                    mock = mocks.MockControls(state, case.mock_controls, case.service, self.report["run_id"], receipt)
                    with mock.case(), mock.business():
                        yield
                        mock.assert_business_response()
                        if observed:
                            observed.assert_after()
                else:
                    yield
                    if not state.responses or not state.assertions or not all(event["passed"] for event in state.assertions):
                        raise AssertionError("数据库断言需要通过本次 HTTP 响应校验")
                    observed.assert_after()
        except DevflowError as exc:
            field = "mock_control_error" if case.mock_controls else "data_control_error"
            receipt[field] = {"code": exc.code, "exit_code": int(exc.exit_code)}
            raise
        finally:
            if case.mock_controls and any(event["action"] == "restore" and event["status"] != "passed"
                                          for event in receipt.get("data_controls", [])):
                receipt["restoration"] = "failed"

    def pytest_runtest_logreport(self, report: Any) -> None:
        receipt = self.report["tests"][self.bindings[report.nodeid]]
        receipt["pytest"][report.when] = "xfailed" if getattr(report, "wasxfail", None) else report.outcome

    def pytest_collectreport(self, report: Any) -> None:
        if report.failed and not self.report.get("error"):
            self.report["error"] = "pytest 收集失败，检查已选测试的导入和声明"


def _make_data_controls(root: Path, env: runtime.Environment, run_id: str, emit: Any) -> Any:
    from .data_controls import DataControls

    return DataControls(root, env.name, env.config, dict(env.environ), run_id, emit)


def _file_stamp(root: Path, files: set[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(files):
        safe = runtime._inside(root, path)
        digest.update(safe.relative_to(root).as_posix().encode() + b"\0")
        if safe.is_file():
            digest.update(hashlib.sha256(safe.read_bytes()).digest())
        elif safe.exists():
            raise runtime._error("已登记执行工件不是文件")
        else:
            digest.update(b"missing")
    return digest.hexdigest()


def _preflight(root: Path, options: dict[str, Any], report: dict[str, Any]):
    from .business_run import mock_unavailable, preflight_operation

    env_name = options["env"]
    selection = {key: value for key, value in options.items() if key != "env"}
    report["environment"] = runtime.environment_name(root, env_name)
    cases, bindings, files = _select_cases(root, **selection)
    report["tests"] = [{**case.receipt(root), "verification_targets": reporting.verification_targets(case)} for case in cases]
    mock_cases = [index for index, case in enumerate(cases) if case.selected and case.requires_project_mock]
    if mock_cases and mock_unavailable(root, report["environment"]):
        reason = "项目 Mock 用例缺少本次环境的独占隔离、运行授权或生效证据"
        for index in mock_cases:
            cases[index].selected = False
            cases[index].reason = reason
            report["tests"][index].update(selected=False, reason=reason)
        if not any(case.selected for case in cases):
            raise runtime._error(reason, ExitCode.UNAUTHORIZED)
    selected = [case for case in cases if case.selected]
    if not selected:
        raise runtime._error("选定范围没有已确认可运行的测试")
    operations = tuple(operation for case in selected for operation in (
        *case.operations, *(op for _, op in case.steps.values()), *mocks.operations(case.service, case.mock_controls)
    ))
    writes = (any(operation.write for operation in operations)
              or any(case.data_controls and case.data_controls.get("prepare") for case in selected)
              or any(op.get("side_effect") == "write" for case in selected for op in case.component_operations))
    env = runtime.preflight(root, env_name, {service for case in selected for service in case.services},
                            writes=writes)
    if any(case.component_operations for case in selected):
        from .component_controls import validate_case

        for index, case in enumerate(cases):
            if case.selected and case.component_operations:
                validate_case(case, env, root)
                report["tests"][index]["components"] = [
                    {"step_id": item.get("step_id"), "action": item.get("action"),
                     "source": item.get("source"), "resource": item.get("resource")}
                    for item in case.component_operations
                ]
    report.update(config_fingerprint=env.fingerprint, targets=sorted(env.targets))
    data = {}
    for index, case in enumerate(cases):
        if not case.selected:
            continue
        if case.script_operations:
            if case.suite == "api":
                from .business_run import load_execution_data

                data[index] = load_execution_data(root, runtime._inside(root, root / case.path.parent.relative_to(root)),
                                                  case, env, files)
                files.add(runtime._inside(root, root / case.path.parent / "data.json"))
            else:
                for operation in case.script_operations:
                    if operation.get("kind") != "component":
                        preflight_operation(root, operation, env, files)
            continue
        case_environ = env.variables
        if case.data_controls:
            fixture_variables = {f"DEVFLOW_FIXTURE_{entry['id']}": f"devflow_{'0' * 32}_{index:032x}"
                                 for index, entry in enumerate(case.data_controls.get("prepare", []))}
            case_environ.update(fixture_variables)
        runtime._resolve(case.values, case_environ)
        if isinstance(case.values, dict):
            for key in ("headers", "signing"):
                runtime._resolve(case.values.get(key), env.environ)
        if case.mock_controls:
            from .mock_contract import _fixture_refs, _has_marker

            enrolled = {step["id"] for step in (case.data_controls or {}).get("prepare", [])}
            if set(_fixture_refs(case.mock_controls)) - enrolled or _has_marker(case.values):
                raise runtime._error("Mock 用例引用未准备的数据或在业务请求中使用注入标记")
            mocks.preflight(case.mock_controls, env, case.service, {**case_environ, "DEVFLOW_MOCK_ID": "0" * 32})
            markers = {control["observe"]["path"]: "0" * 32 for control in case.mock_controls}
            for spec in case.required_assertions:
                runtime._resolve_assertion(spec, case_environ, markers)
        else:
            runtime._resolve(case.required_assertions, case_environ)
        if case.suite == "api":
            data[index] = {"request": case.values, "expected": case.required_assertions}
        else:
            data[index] = _prepare_scenario(root, case, env)
    files.update(root / "contracts" / name for name in ("python-api-test-generator-version.json", "qa-lock.yaml", "generation-state.yaml"))
    sample_dirs = {root / "fixtures", *(case.path.parent / "data" for case in selected)}
    for path in sample_dirs:
        runtime._inside(root, path)
        if path.is_dir():
            files.update(item for item in path.rglob("*") if item.is_file() or item.is_symlink())
    # 同时绑定解析结果，防止选取与文件摘要之间发生变更。
    scope_stamp = hashlib.sha256(repr((cases, bindings, data)).encode("utf-8", "surrogatepass")).hexdigest()
    stamp = [runtime.execution_environment_stamp(env), _file_stamp(root, files), scope_stamp]
    return cases, bindings, env, data, operations, stamp


def _record_execution_outcome(report: dict[str, Any], cases: list[Case], options: dict[str, Any]) -> None:
    assessed = list(zip(cases, report["tests"]))
    if report["pytest_exit_code"] == 1 or any(case.selected and row["status"] != "passed" for case, row in assessed):
        report.update(status="failed", exit_code=int(ExitCode.TEST_FAILED), error="本次运行存在失败或缺证测试")
    elif any(case.reason != "filtered" and (case.characterization or case.reason and row["status"] != "passed")
             for case, row in assessed):
        report.update(status="partial", exit_code=0)
    else:
        global_scope = options["suite"] == "all" and options["service"] is None and {case.suite for case in cases} == {"api", "e2e"}
        report.update(status="verified" if global_scope else "verified_scope", exit_code=0, overall_verified=global_scope)


def _worker(root: Path, options: dict[str, Any], checkpoint: Path, temporary: Path) -> None:
    report = json.loads(checkpoint.read_bytes())
    try:
        confirmation = temporary / "confirmed.json"
        expected = json.loads(confirmation.read_bytes())
        confirmation.unlink()
        cases, bindings, env, data, _, actual = _preflight(root, options, report)
        if actual != expected:
            raise runtime._error("执行确认后工件、数据、范围或授权已变化，请重新预检")
        # 数据库结构会打开连接，必须等到父进程确认及子进程完整复核之后。
        for case in cases:
            if case.selected and case.data_controls:
                _make_data_controls(root, env, report["run_id"], lambda _event: None).preflight(case.data_controls)
        write_json(checkpoint, report)
        selected = [case for case in cases if case.selected]
        import pytest

        # 测试收集只读取已审核源码，跳过项目树中的历史字节码缓存。
        sys.pycache_prefix = str(temporary / "pycache")
        denied: list[str] = []
        project_prefix = os.path.normcase(str(root)) + os.sep

        def audit(event: str, _args: tuple[Any, ...]) -> None:
            if not (event.startswith("socket.") and not _NETWORK_ALLOWED.get()
                    or event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn"}):
                return
            # pytest 和 Python 自己可能读取本机平台信息。只阻止项目测试发起的 I/O。
            frame = sys._getframe(1)
            while frame is not None:
                if os.path.normcase(frame.f_code.co_filename).startswith(project_prefix):
                    denied.append(event)
                    raise PermissionError("测试外部 I/O 必须通过公共运行时")
                frame = frame.f_back

        sys.addaudithook(audit)
        packages = {"qa": root, "qa.api": root / "api"}
        for name, path in packages.items():
            package = ModuleType(name)
            package.__path__ = [str(path)]
            sys.modules[name] = package
            if "." in name:
                parent, child = name.rsplit(".", 1)
                setattr(sys.modules[parent], child, package)
        _PytestPlugin.pytest_runtest_protocol = pytest.hookimpl(wrapper=True, tryfirst=True)(_PytestPlugin.pytest_runtest_protocol)
        _PytestPlugin.pytest_runtest_call = pytest.hookimpl(wrapper=True, tryfirst=True)(_PytestPlugin.pytest_runtest_call)
        plugin = _PytestPlugin(root, cases, env, data, report, checkpoint)
        settings = temporary / "pytest.ini"
        settings.write_text("[pytest]\n", encoding="utf-8")
        paths = sorted({str(case.path) for case in selected})
        report["pytest_exit_code"] = int(pytest.main([
            "-c", str(settings), "--rootdir", str(root), "--noconftest", "--import-mode=importlib", "--strict-markers",
            "-p", "no:cacheprovider", "-p", "no:terminal", *paths,
        ], plugins=[plugin]))
        if denied:
            report["denied_io"] = sorted(set(denied))
            raise runtime._error("pytest 收集或执行试图绕过公共运行时访问外部 I/O")
        if report.get("error") or report["pytest_exit_code"] not in {0, 1}:
            raise runtime._error(report.get("error") or "pytest 未能准确收集或完整运行测试")
        if bindings:
            from .api_flows import reconcile_report

            reconcile_report(report, bindings)
        _record_execution_outcome(report, cases, options)
    except DevflowError as exc:
        report.update(status="blocked", exit_code=int(exc.exit_code), error=exc.message, error_code=exc.code)
    except (OSError, ValueError, TypeError, KeyError, ImportError, RuntimeError) as exc:
        report.update(status="blocked", exit_code=int(ExitCode.GATE_FAILED), error=f"运行门禁异常 ({type(exc).__name__})")
    write_json(checkpoint, report)


def _write_text(path: Path, text: str) -> None:
    path = io_path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(text)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_junit(path: Path, tests: list[dict[str, Any]]) -> None:
    # 从 pytest 的实际阶段回执生成 JUnit，测试栈、日志和响应不写入磁盘。
    observed = [case for case in tests if case.get("pytest")]
    skipped = sum("skipped" in case["pytest"].values() or "xfailed" in case["pytest"].values() for case in observed)
    errors = sum(any(case["pytest"].get(phase) == "failed" for phase in ("setup", "teardown")) for case in observed)
    failed = sum(case["pytest"].get("call") == "failed" for case in observed)
    suite = ET.Element("testsuite", name="pytest", tests=str(len(observed)), failures=str(failed), errors=str(errors), skipped=str(skipped))
    for case in observed:
        phases = case["pytest"]
        classname, _, name = case["node_id"].rpartition("::")
        node = ET.SubElement(suite, "testcase", classname=classname, name=name)
        for phase, outcome in phases.items():
            if outcome in {"skipped", "xfailed"}:
                ET.SubElement(node, "skipped", message=outcome)
            elif outcome == "failed":
                ET.SubElement(node, "failure" if phase == "call" else "error", message=phase)
    _write_text(path, '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(suite, encoding="unicode") + "\n")


def _counts(tests: list[dict[str, Any]]) -> dict[str, int]:
    return {"total": len(tests), "executed": sum("call" in case.get("pytest", {}) for case in tests), **{
        name: sum(case["status"] == name for case in tests) for name in ("passed", "failed", "unexecuted")
    }}


def _scenario_counts(tests: list[dict[str, Any]]) -> dict[str, int]:
    groups: dict[tuple[str | None, str], list[dict[str, Any]]] = {}
    for case in tests:
        if case["suite"] == "e2e":
            groups.setdefault((case["service"], case["scenario"] or case["case_id"]), []).append(case)
    result = dict(total=len(groups), executed=0, passed=0, failed=0, unexecuted=0)
    for cases in groups.values():
        counts = _counts(cases)
        status = "failed" if counts["failed"] else "passed" if counts["passed"] == counts["total"] else "unexecuted"
        result[status] += 1
        result["executed"] += bool(counts["executed"])
    return result


def _publish(root: Path, report: dict[str, Any], *, log: bool = True) -> None:
    path = reporting.receipt_path(root, report["run_id"])
    report["artifact_path"] = str(path)
    tests = report["tests"]
    characterization = [case for case in tests if case.get("characterization") is True]
    acceptance = [case for case in tests if case.get("characterization") is not True]
    report.update(counts=_counts(acceptance), scenario_counts=_scenario_counts(acceptance),
                  interface_summary=reporting.interface_summary(acceptance))
    if any(case.get("component_controls") for case in tests):
        report["component_summary"] = reporting.component_summary(tests)
    if characterization:
        report.update(characterization_counts=_counts(characterization),
                      characterization_scenario_counts=_scenario_counts(characterization),
                      characterization_interface_summary=reporting.interface_summary(characterization))
    output_error = None
    if "pytest_exit_code" in report:
        try:
            junit = runtime._inside(path.parent, path.with_suffix(".xml"))
            _write_junit(junit, redact(tests))
            report["junit_path"] = str(junit)
        except (DevflowError, OSError):
            output_error = report["junit_error"] = "无法写入 JUnit 回执"
    if log:
        try:
            report["log_path"] = reporting.append_log(root, report)
        except (DevflowError, OSError):
            output_error = report["log_error"] = "无法追加执行日志"
    if output_error and not report["exit_code"]:
        report.update(status="blocked", exit_code=int(ExitCode.GATE_FAILED), overall_verified=False, error=output_error)
    write_json(path, report)
    reporting.show_summary(report)


def run_report(
    qa_root: Path, *, suite: str, service: str | None, module: str | None, scenario: str | None,
    env: str | None, script: str | None = None, recheck: Callable[[], Any] | None = None,
    case_ids: list[str] | None = None,
) -> dict[str, Any]:
    """在父进程确认固定范围，再由隔离进程复核执行并发布脱敏报告。"""
    _scope(suite, service, module, scenario, script, case_ids)
    root = qa_root.resolve()
    if not root.is_dir():
        raise runtime._error("QA 根目录不存在", ExitCode.NOT_FOUND)
    scope = {"suite": suite, "service": service, "module": module, "scenario": scenario, "env": env}
    if script is not None:
        scope["script"] = script
    if case_ids is not None:
        scope["case_ids"] = case_ids
    options = dict(scope)
    report: dict[str, Any] = {"schema_version": 1, "run_id": uuid4().hex, "scope": scope,
                              "status": "blocked", "exit_code": int(ExitCode.GATE_FAILED), "overall_verified": False,
                              "started_at": dt.datetime.now(dt.timezone.utc).isoformat(), "tests": []}
    checkpoint = reporting.receipt_path(root, report["run_id"])
    try:
        cases, _, resolved, _, operations, stamp = _preflight(root, options, report)
        reporting.log_path(root)
        selected = [case for case in cases if case.selected]
        data_actions = [f"{case.service}/{case.id}：{action} {step['source']}/{step['resource']}"
                        for case in selected for phase, steps in (case.data_controls or {}).items() for step in steps
                        for action in (("写入准备", "写入恢复") if phase == "prepare" else ("只读校验",))]
        component_names = {"observe": "只读观察", "prepare": "写入准备", "cleanup": "写入清理"}
        data_actions += [
            f"{case.service}/{case.id}：{component_names[op['action']]} {op['source']}/{op['resource']}（{op['step_id']}）"
            for case in selected for op in case.component_operations
        ]
        scope_label = (suite, service, module, scenario, script, ", ".join(case_ids or ()))
        runtime.confirm_execution(resolved, scope=" / ".join(value for value in scope_label if value),
                                  operations=operations, count=len(selected), data_actions=data_actions)
        if recheck is not None:
            recheck()
        with tempfile.TemporaryDirectory(prefix="devflow-python-api-") as temporary:
            report["artifact_path"] = str(checkpoint)
            write_json(checkpoint, report)
            write_json(Path(temporary) / "confirmed.json", stamp)
            environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTEST_")}
            environment["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
            bootstrap = (
                "import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                "from toolkit.python_api_test_generator.runner import _worker; "
                "_worker(Path(sys.argv[2]), json.loads(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))"
            )
            command = [sys.executable, "-E", "-P", "-B", "-X", "utf8", "-c", bootstrap,
                       str(Path(__file__).resolve().parents[2]), str(root), json.dumps(options), str(checkpoint), temporary]
            issue = None
            try:
                result = subprocess.run(command, cwd=temporary, env=environment, timeout=600, check=False,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if result.returncode:
                    issue = "受控 pytest 进程异常退出"
            except subprocess.TimeoutExpired:
                issue = "受控 pytest 进程超时"
            except OSError:
                issue = "无法启动受控 pytest"
            report = json.loads(checkpoint.read_bytes())
            if issue:
                report.update(error=issue, status="blocked", exit_code=int(ExitCode.GATE_FAILED), overall_verified=False)
    except DevflowError as exc:
        report.update(status="blocked", exit_code=int(exc.exit_code), error=exc.message, error_code=exc.code)
    except (OSError, ValueError, TypeError, KeyError, ImportError, RuntimeError) as exc:
        report.update(status="blocked", exit_code=int(ExitCode.GATE_FAILED), error=f"运行门禁异常 ({type(exc).__name__})")
    report["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    _publish(root, report)
    return redact(report)


def run(qa_root: Path, **options: Any) -> int:
    return int(run_report(qa_root, **options)["exit_code"])
