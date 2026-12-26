"""只对已登记的本地 SQLite 资源执行精确观察和单行 fixture。"""

from __future__ import annotations

import math
import re
import stat
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..core.errors import DevflowError, ExitCode
from ..core.redaction import SENSITIVE_KEY, redact

_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_ENV = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_RUN = re.compile(r"[a-f0-9]{32}\Z")
_PROTECTED = re.compile(r"(?:^|[-_])(?:prod(?:uction)?|online|live|prd)(?:$|[-_])", re.I)


class DataControlError(DevflowError):
    """数据库门禁或断言失败。"""


def _error(message, code=ExitCode.GATE_FAILED):
    raise DataControlError("DATA_CONTROL_FAILED", message, code)


def _name(value):
    if not isinstance(value, str) or not _ID.fullmatch(value) or SENSITIVE_KEY.search(value):
        _error("数据资源、字段或动作标识不安全")
    return value


def _fields(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() or value.keys() - set(required) - set(optional):
        _error("数据控制声明存在缺失或未知字段")
    return value


def _scalar(value):
    if value is None or type(value) is str and len(value) <= 4096 and redact(value) == value:
        return value
    if type(value) is int and -(2**63) <= value < 2**63 or type(value) is float and math.isfinite(value):
        return value
    _error("只允许可脱敏的 SQLite 标量")


def _values(value):
    if not isinstance(value, dict) or not value or len(value) > 32:
        _error("数据控制字段必须是非空精确映射")
    return {_name(name): _scalar(item) for name, item in value.items()}


def validate_data_controls(raw):
    """仅校验声明语法，不读取环境、数据库或工作区。"""
    raw = _fields({} if raw is None else raw, (), ("prepare", "assert"))
    output = {"prepare": [], "assert": []}
    ids, fixtures = set(), {}
    for phase in output:
        rows = raw.get(phase, [])
        if not isinstance(rows, list) or len(rows) > 32:
            _error("每类数据控制必须是最多 32 个操作的列表")
        for row in rows:
            fields = ("id", "source", "resource")
            _fields(row, (*fields, "values") if phase == "prepare" else (*fields, "selector", "equals"))
            clean = {field: _name(row[field]) for field in fields}
            step = clean["id"]
            if step in ids:
                _error("数据控制操作标识重复")
            ids.add(step)
            if phase == "prepare":
                clean["values"] = _values(row["values"])
                fixtures[step] = (clean["source"], clean["resource"])
            else:
                selector = row["selector"]
                if isinstance(selector, dict):
                    fixture = _name(_fields(selector, ("fixture",))["fixture"])
                    if fixtures.get(fixture) != (clean["source"], clean["resource"]):
                        _error("断言引用的 fixture 必须属于同一用例及数据资源")
                    clean["selector"] = {"fixture": fixture}
                else:
                    if selector is None or selector == "":
                        _error("只读数据库断言需要非空的精确主键值")
                    clean["selector"] = _scalar(selector)
                clean["equals"] = _values(row["equals"])
            output[phase].append(clean)
    return output


@dataclass(frozen=True)
class _Resource:
    path: Path
    table: str
    key: str
    read: frozenset[str]
    owner: str | None
    write: frozenset[str]


def _columns(value):
    if not isinstance(value, list) or len(value) > 32:
        _error("数据库字段授权清单无效")
    names = frozenset(_name(name) for name in value)
    if len(names) != len(value):
        _error("数据库字段授权重复")
    return names


def _regular(path, *, directory=False):
    details = path.lstat()
    permitted = stat.S_ISDIR(details.st_mode) if directory else stat.S_ISREG(details.st_mode) and details.st_nlink == 1
    if not permitted or getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        _error("SQLite 仅允许项目内普通文件和目录")
    return details


def _database_path(project, environment, raw):
    if not isinstance(raw, str) or "\\" in raw or ":" in raw:
        _error("SQLite 数据源必须使用相对路径")
    parts = raw.split("/")
    if parts[:2] != ["test-data", environment] or len(parts) < 3 or any(
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", part) or part.endswith(".") for part in parts
    ) or Path(raw).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        _error("SQLite 数据源必须位于项目 test-data/<env>/ 下")
    return project.joinpath(*parts)


def _check_path(project, path):
    node = project
    try:
        _regular(node, directory=True)
        for part in path.relative_to(project).parts[:-1]:
            node = node / part
            _regular(node, directory=True)
        details = _regular(path)
        for extension in ("-journal", "-wal", "-shm"):
            try:
                _regular(Path(str(path) + extension))
            except FileNotFoundError:
                pass
    except (OSError, ValueError):
        _error("SQLite 数据源路径不存在或无法安全访问")
    return details.st_dev, details.st_ino


class DataControls:
    """旧 SQLite 声明控制的兼容入口；实际连接、授权与恢复走统一组件内核。"""

    def __init__(self, root, environment, config, environ, run_id, emit):
        self.root = Path(root).absolute()
        self.project = self.root.parent
        self.environment = environment
        self.config = config
        self.environ = environ
        self.run_id = run_id
        self.emit = emit
        self.resources = {}

    def _policy(self, *, write):
        safety = self.config.get("safety", {})
        if (not isinstance(self.environment, str) or not _ENV.fullmatch(self.environment)
                or _PROTECTED.search(self.environment) or not isinstance(safety, Mapping)
                or safety.get("test_environment") is not True or safety.get("protected") is not False):
            _error("数据库控制仅允许明确登记的非保护测试环境", ExitCode.UNAUTHORIZED)
        if write and (safety.get("side_effects_allowed") is not True
                      or self.environ.get("PYTHON_API_AUTHORIZED_ENVIRONMENT") != self.environment
                      or not self.environ.get("PYTHON_API_AUTHORIZATION_REF", "").strip()):
            _error("fixture 准备和恢复需要当前环境的写入授权", ExitCode.UNAUTHORIZED)
        if write and (not isinstance(self.run_id, str) or not _RUN.fullmatch(self.run_id)):
            _error("fixture 缺少受控运行身份")

    def _resource(self, step):
        source_id, resource_id = step["source"], step["resource"]
        slot = source_id, resource_id
        if slot in self.resources:
            return self.resources[slot]
        sources = self.config.get("data_sources")
        source = _fields(sources.get(source_id) if isinstance(sources, dict) else None, ("driver", "path", "resources"))
        if source["driver"] != "sqlite":
            _error("当前数据源仅支持 SQLite")
        resources = source["resources"]
        resource = _fields(resources.get(resource_id) if isinstance(resources, dict) else None,
                           ("table", "key_column", "read_columns"), ("fixture",))
        table, key = _name(resource["table"]), _name(resource["key_column"])
        if table.casefold().startswith("sqlite_"):
            _error("禁止访问 SQLite 内部表")
        owner, writes = None, frozenset()
        if "fixture" in resource:
            fixture = _fields(resource["fixture"], ("owner_column", "columns"))
            owner, writes = _name(fixture["owner_column"]), _columns(fixture["columns"])
            if owner == key or {owner, key} & writes:
                _error("fixture 主键和所有权列由运行器独占")
        path = _database_path(self.project, self.environment, source["path"])
        _check_path(self.project, path)
        result = _Resource(path, table, key,
                           _columns(resource["read_columns"]), owner, writes)
        self.resources[slot] = result
        return result

    def _component_sources(self, controls):
        """把旧 fixture 声明映射为统一内核资源，权限仍按旧声明核对。"""
        sources = {}
        for steps in controls.values():
            for step in steps:
                resource = self._resource(step)
                raw_source = self.config["data_sources"][step["source"]]
                reads = {*resource.read, resource.key}
                if resource.owner:
                    reads.add(resource.owner)
                write_columns = {*resource.write, resource.key}
                normalized = {
                    "table": resource.table, "key_column": resource.key, "read_columns": sorted(reads),
                    "write": {"insert_columns": sorted(write_columns), "update_columns": [], "delete": False},
                }
                if resource.owner:
                    normalized["owner_column"] = resource.owner
                sources.setdefault(step["source"], {
                    "driver": "sqlite", "path": raw_source["path"], "resources": {},
                })["resources"][step["resource"]] = normalized
        return sources

    def _session(self, controls):
        from types import SimpleNamespace
        from .component_controls import ComponentSession

        environment = SimpleNamespace(name=self.environment, environ=self.environ)
        return ComponentSession(self.root, environment, self.run_id,
                                self._component_sources(controls), lambda _event: None)

    def preflight(self, raw):
        controls = validate_data_controls(raw)
        if not any(controls.values()):
            return controls
        self._policy(write=bool(controls["prepare"]))
        checks = []
        for phase, steps in controls.items():
            for step in steps:
                resource = self._resource(step)
                write = phase == "prepare"
                allowed = resource.write if write else resource.read
                if not step["values" if write else "equals"].keys() <= allowed:
                    _error("数据控制使用了资源未授权的字段")
                checks.append((step, resource, write))
        if not checks:
            return controls
        try:
            session = self._session(controls)
            for step, resource, write in checks:
                normalized = self._component_sources(controls)[step["source"]]["resources"][step["resource"]]
                source = session._source(step["source"])
                with session._sql(source, normalized, write=write):
                    pass
        except DataControlError:
            raise
        except DevflowError as exc:
            _error(str(exc), exc.exit_code)
        return controls

    @contextmanager
    def case(self, raw):
        controls = self.preflight(raw)
        session = self._session(controls)
        observed = _Case(self, controls, session)
        original_error = None
        try:
            observed.prepare()
            yield observed
        except BaseException as exc:
            original_error = exc
            raise
        finally:
            try:
                observed.restore()
            except Exception as exc:
                if original_error is None:
                    raise
                original_error.add_note(str(exc))


class _Case:
    def __init__(self, control, controls, session):
        self.control = control
        self.controls = controls
        self.session = session
        self.bindings = {}
        self.variables = {}
        self.prepared = []
        self.owner = "devflow_" + str(control.run_id)

    def _event(self, step, action, status, key=None):
        event = {"action": action, "status": status, **{name: step[name] for name in ("id", "source", "resource")}}
        if key:
            event["resource_ref"] = key
        self.control.emit(redact(event))

    def prepare(self):
        for step in self.controls["prepare"]:
            resource = self.control._resource(step)
            key = self.owner + "_" + uuid4().hex
            self._event(step, "prepare", "started", key)
            try:
                self.session.prepare(
                    {"step_id": step["id"], "source": step["source"], "resource": step["resource"]},
                    {"operation": "insert", "selector": None, "values": {resource.key: key, **step["values"]}},
                )
                self.prepared.append((step, resource, key))
                self.bindings[step["id"]] = key
                self.variables["DEVFLOW_FIXTURE_" + step["id"]] = key
                self._event(step, "prepare", "passed", key)
            except Exception as exc:
                # 如果统一内核已经登记恢复意图，先按它的比较/回查逻辑尝试撤销。
                for item in list(self.session.prepared):
                    if getattr(item, "key", None) == key:
                        try:
                            self.session._restore_one(item)
                        except Exception:
                            pass
                        if item in self.session.prepared:
                            self.session.prepared.remove(item)
                self._event(step, "prepare", "failed", key)
                if isinstance(exc, DevflowError):
                    _error(str(exc), exc.exit_code)
                _error("fixture 准备失败", ExitCode.GATE_FAILED)

    def assert_after(self):
        for step in self.controls["assert"]:
            resource = self.control._resource(step)
            selector = step["selector"]
            key = self.bindings[selector["fixture"]] if isinstance(selector, dict) else selector
            try:
                self.session.observe(
                    {"step_id": step["id"], "source": step["source"], "resource": step["resource"]},
                    {"selector": {resource.key: key}, "expect": {"equals": step["equals"]}},
                )
            except Exception as exc:
                self._event(step, "assert", "failed", key if isinstance(selector, dict) else None)
                if isinstance(exc, DevflowError):
                    _error(str(exc), exc.exit_code)
                _error("数据库等值断言失败，返回值已省略", ExitCode.TEST_FAILED)
            self._event(step, "assert", "passed", key if isinstance(selector, dict) else None)

    def restore(self):
        failures = []
        for step, resource, key in reversed(self.prepared):
            status = "passed"
            try:
                item = next((item for item in self.session.prepared if getattr(item, "key", None) == key), None)
                if item is None:
                    _error("fixture 恢复缺少已登记的恢复意图")
                try:
                    self.session._restore_one(item)
                finally:
                    if item in self.session.prepared:
                        self.session.prepared.remove(item)
            except Exception:
                status = "failed"
            try:
                self._event(step, "restore", status, key)
            except Exception:
                status = "failed"
            if status == "failed":
                failures.append(step["id"])
        self.session.finished = True
        if failures:
            _error("fixture 恢复或恢复回执失败，核对操作 " + "、".join(failures), ExitCode.TEST_FAILED)
