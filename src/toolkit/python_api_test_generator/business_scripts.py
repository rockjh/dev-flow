"""静态核对业务脚本及同包文档，派生运行前需要的操作与证据定位。"""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core.artifacts import state_root
from ..core.errors import DevflowError
from ..core.mermaid import inspect_layout
from ..core.sequence import ensure_sequence_layout, validate_sequence
from . import runtime
from .api_render import _data_strings
from .transport import METHODS, READ_METHODS, checked_path


_ID = re.compile(r"[\w.-]+")
_SERVICE = re.compile(r"[a-z_][a-z0-9_]*")
_RUNTIME = "toolkit.python_api_test_generator.runtime"
_PRIMITIVES = {"request", "assert_case", "scenario_step", "JSON_UNSET", "poll_until", "case_data",
               "component_observe", "component_prepare", "component_cleanup"}
_HELPER_IMPORT = re.compile(r"qa\.api\.([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)\.([a-z][a-z0-9_]*)")
_REQUEST_KEYS = {"params", "headers", "omit_headers", "json", "data", "files", "signing"}
_PHASES = ("smoke", "prepare", "business", "observe", "cleanup", "verify")
_CASE_LINK = re.compile(r"<!--\s*devflow:\s*cases\s+([\w.\-\s]+?)\s*-->")
_SERVICE_LINK = re.compile(r"%%\s*devflow:\s*service\s+(\w+)\s+([a-z_][a-z0-9_]*)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_MESSAGE = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*(.+)")
_PATH_PARAM = re.compile(r"\{([^/{}]+)\}")
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)


@dataclass(frozen=True)
class _Response:
    operation: int


@dataclass(frozen=True)
class _DataRef:
    """脚本从当前用例业务入参中静态取出的字段路径。"""

    path: tuple[str | int, ...] = ()


@dataclass(frozen=True)
class _Reference:
    operation: int
    json_path: str = "$"

    def binding(self):
        return {"operation": self.operation, "json_path": self.json_path}


@dataclass(frozen=True)
class _Template:
    parts: tuple[str | _Reference, ...]


@dataclass(frozen=True)
class _Handle:
    """本次测试准备步骤返回的受控资源句柄，只能读取 key。"""

    step_id: str


def _serialized(value):
    if isinstance(value, _DataRef):
        return {"$data": list(value.path)}
    if isinstance(value, _Reference):
        return {"$response": value.binding()}
    if isinstance(value, _Template):
        return {"$interpolate": [_serialized(part) for part in value.parts]}
    if isinstance(value, _Handle):
        return {"$handle": value.step_id}
    if isinstance(value, _SerializedHandle):
        return {"$handle": value.step_id}
    if isinstance(value, dict):
        return {key: _serialized(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialized(item) for item in value]
    return value


def _data_paths(value):
    if isinstance(value, _DataRef):
        yield value.path
    elif isinstance(value, _Template):
        yield from _data_paths(value.parts)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _data_paths(item)
    elif isinstance(value, dict):
        yield from _data_paths(tuple(value.values()))


def _data_sources(value):
    """返回去重、稳定排序的数据来源，供静态证据和复核摘要绑定。"""
    paths = {tuple(path) for path in _data_paths(value) if path}
    return [list(path) for path in sorted(paths, key=lambda path: repr(path))]


def _component_input_bound(value, step=None):
    """核对组件入参只来自当前步骤数据、已验证响应或本次句柄。"""
    if isinstance(value, dict) and set(value) == {"$data"}:
        path = value["$data"]
        return isinstance(path, list) and len(path) >= 2 and isinstance(path[0], str) and path[0] == step
    if isinstance(value, dict):
        if set(value) == {"$response"}:
            binding = value["$response"]
            return isinstance(binding, dict) and set(binding) == {"operation", "json_path"} and type(binding["operation"]) is int
        if set(value) == {"$handle"}:
            return isinstance(value["$handle"], str) and bool(value["$handle"])
        if set(value) == {"$interpolate"} and isinstance(value["$interpolate"], list):
            return all(isinstance(item, str) or _component_input_bound(item, step) for item in value["$interpolate"])
        return all(_component_input_bound(item, step) for item in value.values())
    if isinstance(value, list):
        return all(_component_input_bound(item, step) for item in value)
    return False


def _contains_dynamic(value):
    """是否包含运行时受控响应、拼接或本次准备句柄。"""
    if isinstance(value, dict):
        if set(value) & {"$response", "$handle", "$interpolate"}:
            return True
        return any(_contains_dynamic(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_dynamic(item) for item in value)
    return False


def _references(value):
    if isinstance(value, _Reference):
        yield value
    elif isinstance(value, _Template):
        yield from _references(value.parts)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _references(item)
    elif isinstance(value, dict):
        yield from _references(tuple(value.values()))


def _fail(location, message):
    raise ValueError(f"{location}：{message}")


def _path(root, path):
    try:
        return runtime._inside(root, path)
    except (DevflowError, OSError, RuntimeError) as exc:
        raise ValueError("业务工件路径不得越界或使用链接") from exc


def _inside_runtime_check(check, location, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except (DevflowError, TypeError, ValueError, UnicodeError) as exc:
        raise ValueError(f"{location}：受控原语参数不合法") from exc


def _initializers(root, directory):
    dependencies = set()
    for package in (directory, *directory.parents):
        if not package.is_relative_to(root):
            break
        plugin = package / "conftest.py"
        if package != root and (plugin.exists() or plugin.is_symlink()):
            _fail(package.relative_to(root).as_posix(), "业务目录不得定义本地 pytest 插件或 fixture")
        initializer = package / "__init__.py"
        if initializer.exists() or initializer.is_symlink():
            _path(root, initializer)
            try:
                tree = ast.parse(initializer.read_bytes())
            except (OSError, UnicodeError, SyntaxError) as exc:
                raise ValueError("业务包初始化文件无法解析") from exc
            if any(not isinstance(node, ast.Pass) and not _Script.is_doc(node) for node in tree.body):
                _fail(initializer.relative_to(root).as_posix(), "业务包初始化只能包含文档字符串或 pass")
            dependencies.add(initializer.relative_to(root).as_posix())
    return dependencies


class _Script:
    def __init__(self, root, path, *, package, suite, chain=()):
        from .runner import _static_script

        self.file = path.relative_to(root).as_posix()
        self.root = root
        self.dependencies = _initializers(root, path.parent)
        _inside_runtime_check(_static_script, self.file, root, path, business=True)
        try:
            data = path.read_bytes()
            # compile 仅验证未执行的字节码结构，例如拒绝函数体外 return 和重复关键字。
            compile(data, self.file, "exec")
            tree = ast.parse(data, filename=self.file)
        except (OSError, SyntaxError, ValueError, RecursionError) as exc:
            raise ValueError(f"{self.file}：无法解析业务脚本") from exc
        self.functions = {}
        self.tests = []
        self.constants = {}
        self.imports = {}
        self.external = {}
        self.uses_case_data = False
        for node in tree.body:
            if isinstance(node, ast.Import) and all(alias.name == "pytest" for alias in node.names):
                for alias in node.names:
                    self.bind(self.imports, alias.asname or alias.name, "pytest", node)
            elif isinstance(node, ast.ImportFrom) and node.module == _RUNTIME and not node.level:
                for alias in node.names:
                    if alias.name not in _PRIMITIVES:
                        self.fail(node, "未批准的业务运行时原语")
                    self.bind(self.imports, alias.asname or alias.name, alias.name, node)
            elif isinstance(node, ast.ImportFrom) and not node.level and (match := _HELPER_IMPORT.fullmatch(node.module or "")):
                target = root.joinpath("api", *match.groups()).with_suffix(".py")
                if (suite == "api" and target.parent != package) or (chain and target.parent != path.parent):
                    self.fail(node, "共享操作依赖超出已审核业务包")
                if target.name.startswith("test_") or target in (*chain, path) or target.with_suffix("").exists():
                    self.fail(node, "共享模块不得循环导入、覆盖目录或引用测试脚本")
                _path(root, target)
                helper = _Script(root, target, package=target.parent, suite="api", chain=(*chain, path))
                self.dependencies.update(helper.dependencies | {helper.file})
                for alias in node.names:
                    if alias.name.startswith("_") or alias.name not in helper.functions:
                        self.fail(node, "共享模块只能导入公共操作函数")
                    self.bind(self.external, alias.asname or alias.name, (helper, helper.functions[alias.name]), node)
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                self.bind(self.constants, node.targets[0].id, self.value(node.value, self.constants), node)
            elif isinstance(node, ast.FunctionDef):
                self.bind(self.functions, node.name, node, node)
                if node.name.startswith("test_"):
                    self.tests.append(node)
                elif node.decorator_list:
                    self.fail(node, "共享操作不得装饰为 pytest 用例")
                # 参数和返回注解会在导入时求值，限制为提前明确的类型文字。
                annotations = [node.returns, *(arg.annotation for arg in self.arguments(node))]
                if any(annotation and not isinstance(annotation, ast.Constant) for annotation in annotations):
                    self.fail(node, "函数注解须为字符串字面量")
            elif isinstance(node, ast.If):
                # 共享的收集校验已逐字符比对该直接启动保护块。
                if self.imports.get("run_script") != "run_script":
                    self.fail(node, "缺少受控的直接启动器")
            elif isinstance(node, ast.ImportFrom) and node.module == "toolkit.python_api_test_generator.launchers":
                self.bind(self.imports, "run_script", "run_script", node)
            elif isinstance(node, ast.Pass) or self.is_doc(node):
                continue
            else:
                self.fail(node, "业务脚本只允许受控导入、常量和函数定义")
        if bool(self.tests) == bool(chain):
            _fail(self.file, "共享模块不得包含测试用例" if chain else "缺少可执行用例")

    def fail(self, node, message):
        _fail(f"{self.file}:{node.lineno}", message)

    @staticmethod
    def is_doc(node):
        return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)

    def arguments(self, function):
        args = function.args
        if args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults:
            self.fail(function, "业务测试及共享操作只接受普通具名参数")
        if any(arg.arg in self.imports or arg.arg in self.external or arg.arg in self.functions or arg.arg in self.constants for arg in args.args):
            self.fail(function, "函数参数不得覆盖受控名称")
        return args.args

    def bind(self, mapping, name, value, node):
        if name in self.imports or name in self.external or name in self.constants or name in self.functions or name.startswith("__"):
            self.fail(node, "不得覆盖受控名称或重复定义全局名称")
        mapping[name] = value

    def name(self, func):
        return self.imports.get(func.id, func.id) if isinstance(func, ast.Name) else None

    def value(self, node, variables):
        if isinstance(node, ast.Constant) and type(node.value) in {str, int, float, bool, type(None)}:
            if type(node.value) is float and not math.isfinite(node.value):
                self.fail(node, "业务数据须使用有限数值")
            return node.value
        if isinstance(node, ast.Name) and node.id in variables:
            return variables[node.id]
        if isinstance(node, ast.Name) and self.imports.get(node.id) == "JSON_UNSET":
            return runtime.JSON_UNSET
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and self.imports.get(node.func.id) == "case_data"):
            if node.args or node.keywords:
                self.fail(node, "case_data() 只读取当前用例入参，不接受参数")
            self.uses_case_data = True
            return _DataRef()
        if isinstance(node, (ast.List, ast.Tuple)):
            children = [self.value(item, variables) for item in node.elts]
            return tuple(children) if isinstance(node, ast.Tuple) else children
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                self.fail(node, "不可展开动态字典")
            keys = [self.value(key, variables) for key in node.keys]
            if any(not isinstance(key, str) or key.startswith("$response") or key == "$interpolate" for key in keys) or len(keys) != len(set(keys)):
                self.fail(node, "业务数据字典的键必须是互异的静态文本")
            return dict(zip(keys, (self.value(item, variables) for item in node.values)))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = self.value(node.operand, variables)
            if type(value) in {int, float}:
                return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "json" and not node.args and not node.keywords:
            if isinstance(response := self.value(node.func.value, variables), _Response):
                return _Reference(response.operation)
        if isinstance(node, ast.Subscript):
            source, key = self.value(node.value, variables), self.value(node.slice, variables)
            if isinstance(source, _Handle) and key == "key":
                return _SerializedHandle(source.step_id)
            if isinstance(source, _Reference):
                if isinstance(key, str) and key and not re.search(r"[.\[\]]", key):
                    return _Reference(source.operation, f"{source.json_path}.{key}")
                if type(key) is int and key >= 0:
                    return _Reference(source.operation, f"{source.json_path}[{key}]")
            elif isinstance(source, _DataRef):
                if isinstance(key, str) and key or type(key) is int and key >= 0:
                    return _DataRef((*source.path, key))
                self.fail(node, "业务数据只允许读取非空文本键或非负索引")
            elif isinstance(source, (dict, tuple, list)) and type(key) in {str, int}:
                try:
                    return source[key]
                except (KeyError, IndexError, TypeError):
                    self.fail(node, "静态数据中没有该字段或索引")
        if isinstance(node, ast.JoinedStr):
            parts = []
            for item in node.values:
                if isinstance(item, ast.Constant):
                    parts.append(item.value)
                elif item.conversion == -1 and item.format_spec is None:
                    value = self.value(item.value, variables)
                    if isinstance(value, _Reference):
                        parts.append(value)
                    elif isinstance(value, (str, int)):
                        parts.append(str(value))
                    else:
                        self.fail(item, "格式化字符串必须使用静态值或响应 JSON 字段")
                else:
                    self.fail(item, "不支持格式规格或自定义转换")
            return _Template(tuple(parts)) if any(isinstance(part, _Reference) for part in parts) else "".join(parts)
        self.fail(node, "不可静态确认数据表达式或调用")

    def keywords(self, call, permitted, variables):
        if any(keyword.arg not in permitted for keyword in call.keywords):
            self.fail(call, "未知参数或动态关键字展开")
        return {keyword.arg: self.value(keyword.value, variables) for keyword in call.keywords}

    def mark(self, node, name):
        if not isinstance(node, ast.Call) or ast.unparse(node.func) != f"pytest.mark.{name}" or node.keywords or not node.args:
            self.fail(node, f"{name} 标记需要稳定 ID")
        values = [self.value(item, {}) for item in node.args]
        if any(not isinstance(value, str) or not _ID.fullmatch(value) for value in values):
            self.fail(node, f"{name} 标记需要稳定 ID")
        return values

    def variants(self, function):
        markers = {}
        if self.imports.get("pytest") != "pytest":
            self.fail(function, "业务用例必须以 pytest 声明标记")
        args = [arg.arg for arg in self.arguments(function)]
        for node in function.decorator_list:
            name = ast.unparse(node.func if isinstance(node, ast.Call) else node).removeprefix("pytest.mark.")
            if name in markers:
                self.fail(node, "用例标记重复")
            if name in {"case_id", "scenario_id", "design_rule"}:
                values = self.mark(node, name)
                if name != "design_rule" and len(values) != 1:
                    self.fail(node, f"{name} 标记需要一个 ID")
                markers[name] = values if name == "design_rule" else values[0]
            elif name in {"requires_mock", "business_e2e"} and not isinstance(node, ast.Call):
                markers[name] = True
            elif name == "parametrize" and isinstance(node, ast.Call):
                markers[name] = node
            else:
                self.fail(node, "未批准的用例标记")
        params = markers.pop("parametrize", None)
        case_id = markers.pop("case_id", None)
        if params is None:
            if not case_id or args:
                self.fail(function, "用例须声明 case_id，参数必须静态参数化")
            return [(case_id, function.name, {}, markers)]
        if case_id or len(params.args) != 2 or params.keywords or not isinstance(params.args[1], (ast.List, ast.Tuple)):
            self.fail(params, "参数化用例须逐项声明静态数据及对应的 case_id")
        names = self.value(params.args[0], {})
        names = [name.strip() for name in names.split(",")] if isinstance(names, str) else names
        if not isinstance(names, (tuple, list)) or not names or any(not isinstance(name, str) for name in names) or sorted(names) != sorted(args):
            self.fail(params, "参数化名称须与测试函数参数一致")
        variants = []
        ids = set()
        for variant in params.args[1].elts:
            if not isinstance(variant, ast.Call) or ast.unparse(variant.func) != "pytest.param" or len(variant.args) != len(names):
                self.fail(variant, "每项必须使用 pytest.param 和稳定标记")
            keywords = {keyword.arg: keyword.value for keyword in variant.keywords}
            if keywords.keys() != {"id", "marks"}:
                self.fail(variant, "pytest.param 须注明 id 和 case_id 标记")
            variant_id = self.value(keywords["id"], {})
            if not isinstance(variant_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", variant_id) or variant_id in ids:
                self.fail(variant, "pytest 参数 ID 必须稳定、互异并能直接用于收集")
            ids.add(variant_id)
            values = self.mark(keywords["marks"], "case_id")
            if len(values) != 1:
                self.fail(variant, "每项参数恰有一个 case_id")
            variables = dict(zip(names, (self.value(item, self.constants) for item in variant.args)))
            variants.append((values[0], f"{function.name}[{variant_id}]", variables, markers))
        if not variants:
            self.fail(params, "参数化用例不可为空")
        return variants


@dataclass(frozen=True)
class _SerializedHandle:
    step_id: str


class _Case:
    def __init__(self, script, function, *, case_id, package_data):
        self.script = script
        self.function = function
        self.case_id = case_id
        self.package_data = package_data
        self.operations = []
        self.templates = {}
        self.recovery = {}
        self.restore_blocks = []
        self.component_actions = []
        self.scope = None
        self.in_finally = False
        self.helpers = set()
        self.dependencies = set()

    def fail(self, node, message):
        self.script.fail(node, message)

    def request(self, call, variables):
        if len(call.args) != 3:
            self.fail(call, "request 须声明服务、方法和服务内路径")
        service, method, path = (self.script.value(item, variables) for item in call.args)
        if not isinstance(service, str) or not _SERVICE.fullmatch(service) or not isinstance(method, str) or method not in METHODS:
            self.fail(call, "静态请求服务或 HTTP 方法不合法")
        request = self.script.keywords(call, _REQUEST_KEYS, variables)
        if request.get("json") is runtime.JSON_UNSET:
            request.pop("json")
        if "json" in request and (request.get("data") is not None or request.get("files")):
            self.fail(call, "JSON 请求不能同时携带 data 或 files")
        header = request.get("headers")
        if header is not None:
            if isinstance(header, _DataRef):
                if header.path[-1:] != ("headers",):
                    self.fail(call, "请求头只能引用本步业务入参")
            else:
                if not isinstance(header, dict):
                    self.fail(call, "请求头必须是静态映射")
                _inside_runtime_check(runtime._check_credential_fields, self.script.file, header, negative=True)
        if request.get("signing") is not None:
            if not isinstance(request["signing"], _DataRef):
                _inside_runtime_check(runtime._check_signing, self.script.file, request["signing"])
        if files := request.get("files"):
            self.uploads(call, files)
        step_id, phase = self.scope or (None, "business")
        if (phase in {"cleanup", "verify"}) != self.in_finally:
            self.fail(call, "恢复步骤必须放在 finally 内，finally 内只允许恢复步骤")
        operation = len(self.operations) + 1
        if isinstance(path, _DataRef) or isinstance(path, _Template) and any(
                not isinstance(part, (str, _Reference)) for part in path.parts):
            self.fail(call, "请求路径须静态确定或显式关联已观察的响应字段")
        if isinstance(path, _Template):
            self.templates[operation] = path
            shape = "".join(part if isinstance(part, str) else "_resource_" for part in path.parts)
        elif isinstance(path, str) and not any(char in path for char in "{}"):
            shape = path
        else:
            self.fail(call, "请求路径必须静态确定或显式关联已观察的响应字段")
        _inside_runtime_check(checked_path, f"{self.script.file}:{call.lineno}", shape)
        values = _serialized(request)
        _data_strings(values)
        operation_row = {"service": service, "method": method, "path": shape, "line": call.lineno,
                         "file": self.script.file, "poll": False,
                         "side_effect": "read" if method in READ_METHODS else "write",
                         "phase": phase, "step_id": step_id,
                         "request": values, "assertions": []}
        if sources := _data_sources(request):
            operation_row["data_sources"] = {"request": sources}
        self.operations.append(operation_row)
        return _Response(operation)

    def uploads(self, call, files):
        if not isinstance(files, dict):
            self.fail(call, "上传数据须为静态映射")
        for source in files.values():
            if not isinstance(source, str) or "${" in source or "\\" in source or ":" in source:
                self.fail(call, "上传数据须引用 QA 模块的数据文件")
            relative = Path(source)
            parts = relative.parts
            if (relative.is_absolute() or ".." in parts or len(parts) < 5 or parts[0] != "api"
                    or parts[3] != "data" or not all(re.fullmatch(r"[a-z][a-z0-9_]*", value) for value in parts[1:3])):
                self.fail(call, "上传数据须引用 QA 模块的数据文件")
            target = _path(self.script.root, self.script.root / relative)
            if not target.is_file():
                self.fail(call, "上传样本不存在")
            self.dependencies.add(relative.as_posix())

    def assertion(self, call, variables):
        if len(call.args) not in {1, 2}:
            self.fail(call, "assert_case 需要本次响应及业务预期")
        actual = self.script.value(call.args[0], variables)
        if not isinstance(actual, _Response):
            self.fail(call, "assert_case 未绑定本用例实际请求的响应")
        operation = self.operations[actual.operation - 1]
        if operation["step_id"] != (self.scope[0] if self.scope else None):
            self.fail(call, "请求与断言必须处于同一步骤")
        keywords = self.script.keywords(call, {"status", "json_equals", "assertions"}, variables)
        if len(call.args) == 2 and "assertions" in keywords:
            self.fail(call, "assertions 参数重复")
        checks = self.script.value(call.args[1], variables) if len(call.args) == 2 else keywords.get("assertions", ())
        equals = keywords.get("json_equals")
        if not isinstance(checks, (tuple, list)) or equals is not None and not isinstance(equals, dict):
            self.fail(call, "业务预期须可静态提取")
        status = keywords.get("status")
        checks = ([{"status": status}] if status is not None else []) + list(checks) + [
            {"path": key, "equals": value} for key, value in (equals or {}).items()
        ]
        if not checks or any(not _valid_assertion(item) for item in checks):
            self.fail(call, "断言格式无效或缺少可验证的检查条件")
        if any(reference.operation >= actual.operation for reference in _references(checks)):
            self.fail(call, "业务预期只允许关联前序响应，不能由本次实测结果决定")
        values = _serialized(checks)
        _data_strings(values)
        operation["assertions"].extend(values)
        if sources := _data_sources(checks):
            entry = operation.setdefault("data_sources", {})
            entry["assertions"] = [list(path) for path in sorted(
                {*(tuple(item) for item in entry.get("assertions", [])), *(tuple(item) for item in sources)},
                key=repr,
            )]

    def execute(self, node, variables):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = self.script.name(node.func)
            if self.script.imports.get(node.func.id) == "request":
                return self.request(node, variables)
            if self.script.imports.get(node.func.id) == "poll_until":
                return self.poll(node, variables)
            if self.script.imports.get(node.func.id) in {"component_observe", "component_prepare", "component_cleanup"}:
                return self.component(node, variables)
            source = self.script.external.get(node.func.id)
            if source is None and name in self.script.functions and not name.startswith("test_"):
                source = (self.script, self.script.functions[name])
            if source is not None:
                script, helper = source
                key = (script.file, helper.name)
                if key in self.helpers:
                    self.fail(node, "共享操作不得递归调用")
                args = [item.arg for item in script.arguments(helper)]
                if len(node.args) > len(args):
                    self.fail(node, "共享操作参数不匹配")
                values = dict(zip(args, (self.script.value(item, variables) for item in node.args)))
                keywords = self.script.keywords(node, set(args) - values.keys(), variables)
                if values.keys() | keywords.keys() != set(args):
                    self.fail(node, "共享操作参数不完整")
                self.helpers.add(key)
                before = len(self.operations)
                caller, self.script = self.script, script
                try:
                    result = self.body(helper.body, {**script.constants, **values, **keywords}, helper=True)
                finally:
                    self.script = caller
                    self.helpers.remove(key)
                if not isinstance(result, _Response) or result.operation != before + 1 or len(self.operations) != before + 1:
                    self.fail(node, "共享操作必须返回唯一一次实际请求的响应")
                return result
        return self.script.value(node, variables)

    def poll(self, node, variables):
        if self.scope is None or self.scope[1] != "observe" or len(node.args) != 2 or not all(isinstance(arg, ast.Lambda) for arg in node.args):
            self.fail(node, "轮询只允许在 observe 步骤中使用受控回调")
        limits = self.script.keywords(node, {"timeout_seconds", "interval_seconds"}, variables)
        if (limits.keys() != {"timeout_seconds", "interval_seconds"} or any(
            type(value) not in {int, float} or not 0 < value <= 3600 for value in limits.values()
        )):
            self.fail(node, "轮询超时和间隔须为不超过一小时的正数常量")
        observe, accept = node.args
        observe_args, accept_args = self.script.arguments(observe), self.script.arguments(accept)
        predicate = accept.body
        if observe_args or len(accept_args) != 1 or not isinstance(predicate, ast.Compare) or len(predicate.ops) != 1 or not isinstance(predicate.ops[0], ast.Eq):
            self.fail(node, "轮询须以单个响应字段等值判断结束")
        before = len(self.operations)
        result = self.execute(observe.body, variables)
        if not isinstance(result, _Response) or len(self.operations) != before + 1:
            self.fail(node, "轮询回调须返回唯一响应")
        operation = self.operations[-1]
        parameter = accept_args[0].arg
        predicate_vars = {**variables, parameter: result}
        left = predicate.left
        if isinstance(left, ast.Attribute) and isinstance(left.value, ast.Name) and left.value.id == parameter and left.attr == "status_code":
            observed = "status"
        elif isinstance(field := self.script.value(left, predicate_vars), _Reference) and field.operation == result.operation:
            observed = field.json_path
        else:
            self.fail(node, "轮询结束条件必须绑定回调返回的响应")
        expected = self.script.value(predicate.comparators[0], variables)
        operation["poll"] = True
        operation["poll_condition"] = {"field": observed, "equals": _serialized(expected), **limits}
        if sources := _data_sources(expected):
            operation.setdefault("data_sources", {})["poll"] = sources
        return result

    def component(self, call, variables):
        """解析组件观察、准备、清理调用；只接受字面量来源/资源和已登记步骤。"""
        if len(call.args) != 2:
            self.fail(call, "component 调用须提供 source 和 resource")
        source, resource = (self.script.value(item, variables) for item in call.args)
        if not isinstance(source, str) or not _SERVICE.fullmatch(source):
            self.fail(call, "组件 source 须为静态标识")
        if not isinstance(resource, str) or not _ID.fullmatch(resource):
            self.fail(call, "组件 resource 须为静态标识")
        name = self.script.imports.get(call.func.id)
        if self.scope is None:
            self.fail(call, "组件操作必须在 scenario_step 中声明")
        step_id, phase = self.scope
        if phase not in _PHASES:
            self.fail(call, "组件步骤阶段无效")
        if (phase in {"cleanup", "verify"}) != self.in_finally:
            self.fail(call, "组件清理/回查必须位于 finally")
        keywords = self.script.keywords(call, {"selector", "expect", "operation", "values"}, variables)
        if name == "component_observe":
            required = {"selector", "expect"}
            if set(keywords) != required or phase not in {"prepare", "observe", "verify"}:
                self.fail(call, "component_observe 需要 selector/expect 且仅用于 prepare/observe/verify")
            if (not isinstance(keywords["expect"], (_DataRef, _Template, dict)) or not keywords["expect"]):
                self.fail(call, "组件观察 expect 必须是非空映射")
            action = "observe"
        elif name == "component_prepare":
            required = {"operation", "values"}
            if set(keywords) not in ({*required}, {*required, "selector"}) or phase not in {"prepare", "business"}:
                self.fail(call, "component_prepare 需要 operation/values，仅用于 prepare/business")
            if (not isinstance(keywords["values"], (_DataRef, _Template, dict)) or not keywords["values"]):
                self.fail(call, "组件准备 values 必须是非空映射")
            action = "prepare"
        else:
            if set(keywords) - {"selector"} or phase != "cleanup":
                self.fail(call, "component_cleanup 只接受 selector 且仅用于 finally cleanup")
            action = "cleanup"
        values = _serialized(keywords)
        _data_strings(values)
        for path in _data_paths(keywords):
            if len(path) < 2 or path[0] != step_id:
                self.fail(call, "组件操作数据须引用当前步骤 data.json 静态入参")
        operation = len(self.operations) + 1
        row = {"kind": "component", "action": action, "source": source, "resource": resource,
               "phase": phase, "step_id": step_id, "line": call.lineno, "file": self.script.file,
               "side_effect": "write" if action in {"prepare", "cleanup"} else "read",
               "request": {key: value for key, value in values.items()},
               "assertions": []}
        if sources := _data_sources(keywords):
            row["data_sources"] = {"request": sources}
        self.operations.append(row)
        self.component_actions.append((source, resource, action, phase, step_id,
                                       f"{self.script.file}:{call.lineno}"))
        return _Handle(step_id) if action == "prepare" else None

    def body(self, statements, variables, *, helper=False):
        for index, statement in enumerate(statements):
            if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
                name = statement.targets[0].id
                if name in variables:
                    self.fail(statement, "局部变量须使用唯一名称以保留数据来源")
                self.script.bind(variables, name, self.execute(statement.value, variables), statement)
            elif isinstance(statement, ast.Expr) and isinstance(call := statement.value, ast.Call) and isinstance(call.func, ast.Name) and self.script.imports.get(call.func.id) == "assert_case":
                self.assertion(call, variables)
            elif isinstance(statement, ast.Expr) and isinstance(call := statement.value, ast.Call) and isinstance(call.func, ast.Name) and self.script.imports.get(call.func.id) in {"component_observe", "component_prepare", "component_cleanup"}:
                if self.component(call, variables) is not None:
                    self.fail(statement, "组件准备返回句柄须赋给变量使用")
            elif isinstance(statement, ast.With) and not helper:
                self.step(statement, variables)
            elif isinstance(statement, ast.Try) and not helper:
                self.restore(statement, variables)
            elif isinstance(statement, ast.Return) and helper and statement.value is not None and index == len(statements) - 1:
                return self.execute(statement.value, variables)
            elif self.script.is_doc(statement):
                continue
            else:
                self.fail(statement, "未批准的语句或无法确认调用、断言与恢复顺序")

    def step(self, statement, variables):
        if self.scope or len(statement.items) != 1:
            self.fail(statement, "scenario_step 不得嵌套")
        item = statement.items[0]
        call = item.context_expr
        if item.optional_vars or not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or self.script.imports.get(call.func.id) != "scenario_step" or len(call.args) != 1 or call.keywords:
            self.fail(statement, "仅允许 with scenario_step('步骤ID')")
        identifier = self.script.value(call.args[0], {})
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier) or any(op["step_id"] == identifier for op in self.operations):
            self.fail(statement, "步骤 ID 缺失、无效或重复")
        phase = re.split(r"[-.]", identifier, maxsplit=1)[0]
        self.scope = (identifier, phase if phase in _PHASES else "business")
        before = len(self.operations)
        self.body(statement.body, variables)
        if len(self.operations) != before + 1:
            self.fail(statement, "每个 scenario_step 须绑定唯一一次请求")
        self.scope = None

    def restore(self, statement, variables):
        if self.scope or self.in_finally or statement.handlers or statement.orelse or not statement.finalbody:
            self.fail(statement, "恢复只接受步骤外的 try/finally")
        begin = len(self.operations)
        before = variables.copy()
        self.body(statement.body, variables)
        start = len(self.operations)
        self.in_finally = True
        # 只依赖进入 try 前已有的数据，保证写入中途失败也能尝试恢复。
        self.body(statement.finalbody, before)
        self.in_finally = False
        variables.update({name: value for name, value in before.items() if name not in variables})
        self.restore_blocks.append((statement, self.operations[begin:start], self.operations[start:]))

    def finish(self, case_id, service, suite):
        operations = self.operations
        component_ops = [op for op in operations if op.get("kind") == "component"]
        http_ops = [op for op in operations if op.get("kind") != "component"]
        sources = {
            tuple(path)
            for operation in operations
            for paths in operation.get("data_sources", {}).values()
            for path in paths
        }
        if sources and suite != "api":
            self.fail(self.function, f"用例 {case_id} 的 case_data() 只用于独立 API 业务包")
        if sources and self.package_data is None:
            self.fail(self.function, f"用例 {case_id} 使用 case_data() 但缺少同包 data.json")
        if self.package_data is not None and suite == "api":
            expected_steps = {op["step_id"] for op in operations if op["step_id"]} or {"business"}
            data = self.package_data.get(case_id)
            if not isinstance(data, dict):
                self.fail(self.function, f"用例 {case_id} 缺少同包 data.json 业务入参")
            if set(data) != expected_steps:
                self.fail(self.function, f"用例 {case_id} 的 data.json 须逐步声明业务入参且不得包含未声明步骤")
            for path in sorted(sources, key=repr):
                if len(path) < 2 or not isinstance(path[0], str) or path[0] not in expected_steps:
                    self.fail(self.function, f"用例 {case_id} 须按声明的业务步骤读取 data.json")
                cursor = data
                for key in path:
                    if isinstance(key, str) and isinstance(cursor, dict) and key in cursor:
                        cursor = cursor[key]
                    elif type(key) is int and isinstance(cursor, list) and key < len(cursor):
                        cursor = cursor[key]
                    else:
                        self.fail(self.function, f"用例 {case_id} 的 data.json 缺少所引用的业务数据字段")
            self._check_data_consumption(case_id, data)
        for op in http_ops:
            if op["phase"] in {"smoke", "observe", "verify"} and op["side_effect"] == "write":
                _fail(f"{op['file']}:{op['line']}", f"{op['phase']} 阶段仅允许只读请求")
        for op in component_ops:
            if op["side_effect"] == "write" and op["phase"] == "verify":
                _fail(f"{op['file']}:{op['line']}", "组件恢复回查必须只读")
        # 准备或显式删除之后，必须在 finally 里有清理登记和独立恢复回查。
        for index, (source, resource, action, phase, step_id, location) in enumerate(self.component_actions):
            if action not in {"prepare", "cleanup"}:
                continue
            later = self.component_actions[index + 1:]
            if action == "prepare" and not any(
                    item[:2] == (source, resource) and item[2] == "cleanup" and item[3] == "cleanup"
                    for item in later):
                _fail(location, "组件准备必须在 finally 的 cleanup 中登记清理")
            if not any(item[:2] == (source, resource) and item[2] == "observe" and item[3] == "verify"
                       for item in later):
                _fail(location, "组件准备或清理后必须独立回查恢复状态")
        for statement, body, restored in self.restore_blocks:
            http_writes = [op for op in body if op.get("kind") != "component" and op["side_effect"] == "write"]
            component_preps = [op for op in body if op.get("kind") == "component" and op["action"] == "prepare"]
            affected = http_writes
            if not affected:
                affected = [op for op in body if op.get("kind") != "component" and op["side_effect"] == "unknown"]
            if not affected:
                if component_preps and not any(
                        op.get("kind") == "component" and op.get("action") == "cleanup" for op in restored):
                    self.fail(statement, "组件准备须在 finally 中明确登记 cleanup")
                continue
            restored_http = [op for op in restored if op.get("kind") != "component"]
            if len(affected) != 1 or not restored_http or any(not op["step_id"] for op in affected + restored_http):
                self.fail(statement, "写入和恢复都须声明稳定步骤")
            if [op["phase"] for op in restored_http] != ["cleanup", "verify"]:
                self.fail(statement, "每个写入需要依次清理及验证恢复")
            self.recovery.update({op["step_id"]: affected[0]["step_id"] for op in restored_http})
        if not operations or not any(op["phase"] == "business" for op in http_ops if op.get("kind") != "component"):
            self.fail(self.function, f"用例 {case_id} 缺少业务请求")
        if any(not any("status" in item for item in op["assertions"]) for op in http_ops):
            self.fail(self.function, f"用例 {case_id} 有请求缺少绑定的 HTTP 状态断言")
        # API 契约层：协议只声明失败状态码时，状态断言就是全部可验证的协议事实。
        contract_failure = suite == "api" and any(
            "status" in item and not 200 <= item["status"] < 300
            for op in http_ops for item in op["assertions"]
        )
        if (not contract_failure
                and not any(op["phase"] in {"business", "observe"} and any("status" not in item for item in op["assertions"]) for op in http_ops)
                and not any(op["phase"] in {"business", "observe"} and op["kind"] == "component" and op["action"] == "observe" for op in component_ops)):
            self.fail(self.function, f"用例 {case_id} 缺少业务结果断言")
        if any(op["phase"] == "verify" and not any("status" not in item for item in op["assertions"]) for op in http_ops) and not any(
                op["phase"] == "verify" and op["kind"] == "component" for op in component_ops):
            self.fail(self.function, f"用例 {case_id} 缺少恢复状态断言")
        if len({bool(op["step_id"]) for op in operations}) > 1:
            self.fail(self.function, f"用例 {case_id} 不得混用已声明和未声明的场景步骤")
        reviewed_reads = {}
        for op in http_ops:
            if suite == "api" and op["service"] != service:
                self.fail(self.function, f"用例 {case_id} 横跨服务，应归入 E2E")
            if op["side_effect"] == "write" and op["phase"] != "cleanup" and op["step_id"] not in self.recovery.values():
                self.fail(self.function, f"用例 {case_id} 写入缺少 finally 内的清理与校验")
            if op.get("reviewed_effect") == "read" and op["method"] not in READ_METHODS:
                key = (op["service"], op["method"], op["protocol_path"])
                conditions = {name: op.get(name) for name in ("path", "path_binding", "request")}
                if not runtime._same(reviewed_reads.setdefault(key, conditions), conditions):
                    self.fail(self.function, f"用例 {case_id} 不能将同一只读复核应用于不同请求条件")
        if any(op["phase"] in {"business", "observe"} and op["side_effect"] == "write"
               and op.get("reviewed_effect") is None for op in http_ops):
            # 写入后必须先通过只读回查证明业务结果，再进入恢复步骤；状态码或仅恢复断言不能替代。
            # 经单独复核的 HTTP 方法只按其请求测试语义核对，不在此推定写入后必须回查。
            seen_write = False
            observed = False
            for op in operations:
                if op["phase"] in {"cleanup", "verify"}:
                    continue
                if op["side_effect"] == "write":
                    seen_write, observed = True, False
                elif (seen_write and op["side_effect"] == "read" and op["phase"] in {"business", "observe"}
                      and any("status" not in item for item in op["assertions"])):
                    observed = True
            if seen_write and not observed:
                self.fail(self.function, f"用例 {case_id} 写入后须在清理前只读回查业务结果")

    def _check_data_consumption(self, case_id, data):
        """同包数据存在时，请求入参必须逐项取自该步骤数据，避免脚本内联第二份样本。"""
        from urllib.parse import quote

        from .business_run import _PATH_PARAMETER

        for op in self.operations:
            if op.get("kind") == "component":
                step = op["step_id"] or "business"
                declared = data.get(step, {})
                if not isinstance(declared, dict):
                    self.fail(self.function, f"用例 {case_id} 的 data.json 步骤 {step} 须为映射")
                dynamic = {key for key, value in op["request"].items() if _contains_dynamic(value)}
                if set(op["request"]) - dynamic != set(declared):
                    self.fail(self.function, f"用例 {case_id} 的组件调用入参须与 data.json 步骤 {step} 一致")
                for key, value in op["request"].items():
                    if _component_input_bound(value, step):
                        continue
                    self.fail(self.function,
                              f"用例 {case_id} 的组件入参 {key} 须取自当前步骤 data.json 或已审核动态绑定")
                continue
            step = op["step_id"] or "business"
            declared = data.get(step, {})
            from .business_run import _response_binding

            dynamic = {key for key, value in op["request"].items() if _response_binding(value)}
            expected = set(op["request"]) - dynamic - {"path_params"}
            if expected != set(declared) - {"path_params"}:
                self.fail(self.function, f"用例 {case_id} 的请求参数须与 data.json 步骤 {step} 一致")
            actual = {
                path[1]
                for path in op.get("data_sources", {}).get("request", [])
                if len(path) >= 2 and path[0] == step
            }
            if actual != expected:
                self.fail(self.function, f"用例 {case_id} 的请求参数须取自 data.json 步骤 {step}")
            for key, value in op["request"].items():
                if key in dynamic:
                    continue
                if not isinstance(value, dict) or set(value) != {"$data"} or value["$data"][:2] != [step, key]:
                    self.fail(self.function, f"用例 {case_id} 的请求参数 {key} 须完整取自当前步骤的业务数据")
            template = op.get("protocol_path")
            if "path_params" in declared:
                parameters = declared["path_params"]
                if not isinstance(parameters, dict) or any(
                        type(item) not in {str, int, float, bool} or str(item) in {"", ".", ".."} or "${" in str(item)
                        for item in parameters.values()):
                    self.fail(self.function, f"用例 {case_id} 的路径参数须为静态非空标量")
                if template is None:
                    self.fail(self.function, f"用例 {case_id} 的路径参数须绑定已审核协议模板")
                names = set(_PATH_PARAMETER.findall(template))
                if set(parameters) != names:
                    self.fail(self.function, f"用例 {case_id} 的路径参数须与协议模板一致")
                if "path_binding" not in op:
                    expected_path = _PATH_PARAMETER.sub(
                        lambda match: quote(str(parameters[match[1]]), safe=""), template)
                    if expected_path != op["path"]:
                        self.fail(self.function, f"用例 {case_id} 的脚本路径须与 data.json 路径参数一致")
                else:
                    self.fail(self.function, f"用例 {case_id} 的动态路径须仅由已观察响应字段提供")
            elif "path_binding" in op:
                if template is None or set(op["path_binding"]) != set(_PATH_PARAMETER.findall(template)):
                    self.fail(self.function, f"用例 {case_id} 的动态路径须与协议模板的已观察响应字段一致")
            elif template and _PATH_PARAMETER.search(template):
                self.fail(self.function, f"用例 {case_id} 的路径参数缺少 data.json 或动态响应来源")


def _valid_assertion(item):
    if not isinstance(item, dict) or not item:
        return False
    spec = item.copy()
    if "status" in spec:
        return len(spec) == 1 and type(spec["status"]) is int and 100 <= spec["status"] <= 599
    target = spec.pop("target", spec.pop("kind", "json"))
    path = spec.pop("path", "$")
    if not isinstance(target, str) or not isinstance(path, str):
        return False
    if target in {"header", "headers", "response.header", "response.headers"}:
        if path in {"$", "$."}:
            return False
    elif target not in {"json", "text", "body_text", "raw", "xml", "response.body"}:
        return False
    if "header" in spec:
        if not isinstance(spec["header"], str) or not spec.pop("header"):
            return False
    elif target == "json" and "text" not in spec:
        try:
            runtime._lookup({}, path)
        except ValueError:
            return False
    if spec.keys() == {"text"}:
        return isinstance(spec["text"], (str, _Reference, _Template))
    try:
        return bool(list(runtime._assertion_results(runtime._MISSING, spec)))
    except (TypeError, ValueError):
        return False


def _diagrams(document, relative):
    """跳过其它语言的围栏，避免将示例或普通文档文字当作可运行证据。"""
    try:
        lines = document.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"{relative}：无法读取业务文档") from exc
    binding = fence = None
    for number, line in enumerate(lines, 1):
        if fence:
            if re.fullmatch(rf" {{0,3}}{fence[0][0]}{{{len(fence[0])},}}\s*", line):
                if fence[1]:
                    yield binding, fence[2], "\n".join(lines[fence[2]:number - 1])
                fence = binding = None
            continue
        if link := _CASE_LINK.fullmatch(line.strip()):
            if binding:
                _fail(f"{relative}:{number}", "场景图绑定重复")
            binding = link[1].split()
        elif match := _FENCE.fullmatch(line):
            mermaid = match[2].strip().casefold() == "mermaid"
            if mermaid != bool(binding):
                _fail(f"{relative}:{number}", "用例绑定须紧邻且仅用于 Mermaid 场景图")
            fence = (match[1], mermaid, number)
        elif line.strip() and binding:
            _fail(f"{relative}:{number}", "用例绑定后缺少场景图")
    if fence or binding:
        _fail(relative, "未闭合的代码围栏或缺少场景图")


def _interactions(text, location):
    if "<" in _BREAK.sub("", text) or any(";" in line for line in text.splitlines() if not line.lstrip().startswith("%%")):
        _fail(location, "时序图显示文字仅允许普通文本和显式折行")
    if errors := validate_sequence(text, activation_on_request=True):
        _fail(location, f"时序图未通过公共规范（{len(errors)} 项）")
    actors, participants, services = set(), set(), {}
    calls, pending, blocks = [], [], []
    mock = note = False
    step = None
    directive = False
    for raw in text.splitlines():
        line = raw.strip()
        if match := re.fullmatch(r"(actor|participant)\s+(\w+)(?:\s+as\s+.+)?", line):
            (actors if match[1] == "actor" else participants).add(match[2])
        if match := _SERVICE_LINK.fullmatch(line):
            if match[1] in services:
                _fail(location, "服务参与者绑定重复")
            services[match[1]] = match[2]
        elif line.startswith("%%{"):
            if directive or not (match := re.fullmatch(r"%%\{init:\s*(\{.*\})\}%%", line)):
                _fail(location, "时序图仅允许一份标准序列布局配置")
            try:
                overrides = json.loads(match[1])
            except ValueError:
                _fail(location, "时序图布局配置不是有效 JSON")
            if not _sequence_config(overrides):
                _fail(location, "时序图布局只能调整间距并须关闭自动折行")
            directive = True
        elif line == "%% devflow: requires_mock":
            if mock:
                _fail(location, "项目 Mock 标记重复")
            mock = True
        elif match := re.fullmatch(r"%%\s*devflow:\s*step\s+([\w.-]+)", line):
            if step:
                _fail(location, "场景图步骤标记重复或未绑定请求")
            step = match[1]
        elif line.startswith(("Note right of ", "Note left of ", "Note over ")):
            note = True
            if calls and not pending:
                calls[-1][5].update(int(status) for status in re.findall(r"\bHTTP\s+([1-5][0-9]{2})\b", line))
        elif line.startswith(("alt ", "opt ", "loop ", "par ")):
            blocks.append(line.split(maxsplit=1)[0])
        elif line == "end":
            blocks.pop()
        elif match := _MESSAGE.fullmatch(line):
            sender, arrow, _, receiver, label = match.groups()
            if sender in actors and arrow == "->>":
                if pending or receiver not in participants:
                    _fail(location, "脚本调用必须发给技术参与者并收到对应响应")
                methods = "|".join(sorted(METHODS))
                parts = _BREAK.split(label)
                route = re.fullmatch(rf"({methods})\s+(\S*)", parts[0].strip())
                if route is None and parts[0].strip() in METHODS:
                    route = re.fullmatch(rf"({methods}) (.*)", parts.pop(0).strip() + " ")
                    parts.insert(0, "")
                if route is None:
                    if parts[0].strip().startswith(("PREPARE ", "OBSERVE ", "CLEANUP ")):
                        calls.append((receiver, "COMPONENT", [parts[0].strip()], step, "loop" in blocks, set()))
                        pending.append((receiver, sender))
                        step = None
                        continue
                    _fail(location, "脚本直接请求标签须以 HTTP 方法和协议路径开头")
                candidates = [route[2]]
                for part in parts[1:]:
                    if not part.strip() or re.search(r"\s", part.strip()):
                        break
                    candidates.append(candidates[-1] + part.strip())
                calls.append((receiver, route[1], candidates, step, "loop" in blocks, set()))
                pending.append((receiver, sender))
                step = None
            elif sender in actors and arrow not in {"-->>", "-->"}:
                _fail(location, "脚本请求必须使用 ->> 消息")
            elif receiver in actors and arrow == "-->>":
                if not pending or pending.pop() != (sender, receiver):
                    _fail(location, "时序图存在未对应脚本请求的响应")
    if pending or step:
        _fail(location, "时序图缺少对应响应或存在未绑定步骤")
    if set(services) - participants or set(services) - {call[0] for call in calls}:
        _fail(location, "服务绑定须对应图中实际接收脚本请求的参与者")
    if mock and not note:
        _fail(location, "项目 Mock 场景需用便签解释生效条件与可观察结果")
    return calls, services, mock


def _sequence_config(overrides):
    if not isinstance(overrides, dict) or set(overrides) != {"sequence"}:
        return False
    options = overrides["sequence"]
    if not isinstance(options, dict) or options.get("wrap") is not False:
        return False
    boolean = {"wrap", "useMaxWidth", "mirrorActors"}
    numeric = {"actorMargin", "diagramMarginX", "diagramMarginY", "messageMargin", "noteMargin", "boxMargin", "activationWidth"}
    return all(
        key in boolean and type(value) is bool
        or key in numeric and type(value) in {int, float} and 0 < value <= 5000
        or key == "messageAlign" and isinstance(value, str) and value in {"left", "center", "right"}
        for key, value in options.items()
    )


def _protocol_binding(operation, expression, candidates, location):
    valid = []
    for candidate in candidates:
        try:
            checked_path(candidate)
        except (ValueError, TypeError, UnicodeError):
            continue
        if expression is None:
            path = operation["path"]
            if candidate == path or _PATH_PARAM.search(candidate) and runtime.Operation(
                operation["service"], operation["method"], candidate, False
            ).matches(operation["service"], operation["method"], path):
                valid.append((candidate, {}))
            continue
        # 比较所有固定字符，并将每个图中参数名绑定到确切的上游响应字段。
        template_parts = _PATH_PARAM.split(candidate)
        if (len(template_parts) - 1) // 2 != sum(isinstance(part, _Reference) for part in expression.parts):
            continue
        slot = "{_devflow_slot_}"
        executable = "".join(part if isinstance(part, str) else slot for part in expression.parts)
        if _PATH_PARAM.sub(lambda match: slot, candidate) != executable:
            continue
        parameters = template_parts[1::2]
        if len(parameters) != len(set(parameters)):
            continue
        values = [part.binding() for part in expression.parts if isinstance(part, _Reference)]
        valid.append((candidate, dict(zip(parameters, values))))
    if len(valid) != 1:
        _fail(location, "图中协议路径与脚本请求不唯一匹配")
    return valid[0]


def verify_package_geometry(qa_root: Path, cases: list[dict]) -> None:
    """核对本包已绑定的全部几何结果，渲染器缺失或异常时关闭门禁。"""
    diagrams = {case["diagram"]["id"]: case["diagram"]["source"] for case in cases}
    if not diagrams:
        return
    state = state_root() / "python-api"
    try:
        state.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=f"geometry-{qa_root.name}-", dir=state) as working:
            report = inspect_layout(Path(working), [{"id": key, "diagram": ensure_sequence_layout(value)}
                                                    for key, value in diagrams.items()], skill="python-api-test-generator")
    except OSError as exc:
        raise ValueError("无法创建或清理业务包时序图渲染目录") from exc
    rows = report.get("results", [])
    if report.get("passed") is not True or {row["id"] for row in rows if row.get("passed") is True} != set(diagrams):
        failed = [row["id"] for row in rows if not row.get("passed")]
        _fail(", ".join(failed) or "业务包", "时序图渲染或几何校验失败")


def analyze_package(qa_root: Path, directory: Path, *, service: str, module: str, suite: str = "api",
                    verify_geometry: bool = False,
                    effects: Mapping[tuple[str, str, str, str], str] | None = None) -> list[dict]:
    """只读派生业务包契约，按脚本顺序检查和绑定同包的 Mermaid 场景图。"""
    root = qa_root.resolve()
    if (not root.is_dir() or suite not in {"api", "e2e"} or not isinstance(service, str) or not _SERVICE.fullmatch(service)
            or not isinstance(module, str) or not re.fullmatch(r"[\w-]+", module)):
        _fail("业务包", "QA 根目录、服务、模块或套件无效")
    directory = _path(root, directory if directory.is_absolute() else root / directory)
    if not directory.is_dir():
        _fail("业务包", "包目录不存在")
    documents = sorted(directory.glob("*.md"))
    scripts = sorted(directory.glob("test_*.py"))
    if len(documents) != 1:
        _fail(directory.relative_to(root).as_posix(), "业务包必须包含唯一一份 Markdown")
    document = _path(root, documents[0])
    relative = document.relative_to(root).as_posix()
    cases, analyzed = {}, {}
    effects = effects or {}
    reviewed_ids = {key[0] for key in effects}
    from .business_run import load_package_data

    package_data = load_package_data(root, directory) if suite == "api" else None
    deferred = set()
    for path in scripts:
        _path(root, path)
        if not re.fullmatch(r"test_[\w-]+\.py", path.name):
            _fail(path.relative_to(root).as_posix(), "脚本名必须定位业务行为")
        script = _Script(root, path, package=directory, suite=suite)
        for function in script.tests:
            for identifier, function_name, values, marks in script.variants(function):
                if identifier in cases:
                    script.fail(function, f"重复用例 ID {identifier}")
                if suite == "api" and marks.get("business_e2e"):
                    script.fail(function, "E2E 用例须归入场景包")
                case = _Case(script, function, case_id=identifier, package_data=package_data)
                case.body(function.body, {**script.constants, **values})
                if marks.get("requires_mock") and any(op.get("kind") == "component" for op in case.operations):
                    script.fail(function, "组件控制暂不支持与 requires_mock 的隐式 Mock 分支混用")
                # 需绑定具体协议模板的复核项，以及 data.json 声明路径参数的用例，
                # 延后到图与脚本核对出 protocol_path 后再检查数据来源和路径一致性。
                if identifier in reviewed_ids or (package_data is not None and any(
                        "path_params" in step for step in package_data.get(identifier, {}).values())):
                    deferred.add(identifier)
                else:
                    case.finish(identifier, service, suite)
                analyzed[identifier] = case
                cases[identifier] = {
                    "id": identifier, "file": script.file, "function": function_name, "line": function.lineno,
                    "suite": suite, "service": service, "module": module,
                    "services": list(dict.fromkeys(op["service"] for op in case.operations if op.get("kind") != "component")),
                    "scenario": marks.get("scenario_id", module if suite == "e2e" else None),
                    "positive": bool(marks.get("positive")), "requires_mock": bool(marks.get("requires_mock")),
                    "design_rule_ids": marks.get("design_rule", []), "operations": case.operations,
                    "required_assertions": [item for op in case.operations for item in op["assertions"]],
                    "recovery": case.recovery,
                    "dependencies": sorted(script.dependencies | case.dependencies),
                }
    if package_data is not None and (orphans := sorted(set(package_data) - set(cases))):
        _fail(directory.relative_to(root).as_posix() + "/data.json",
              f"data.json 包含没有可执行脚本的用例：{', '.join(orphans)}")
    for identifiers, line, source in _diagrams(document, relative):
        location = f"{relative}:{line} ({', '.join(identifiers)})"
        if len(set(identifiers)) != len(identifiers) or any(identifier not in cases or "diagram" in cases[identifier] for identifier in identifiers):
            _fail(location, "时序图绑定了未知或重复用例")
        calls, services, mock = _interactions(source, location)
        shared_signature = None
        for identifier in identifiers:
            row = cases[identifier]
            if mock != row["requires_mock"]:
                _fail(location, "项目 Mock 标记与用例不一致")
            if len(calls) != len(row["operations"]):
                _fail(location, "图中脚本调用数量与测试脚本不一致")
            for number, (operation, (alias, method, paths, step_id, loop, statuses)) in enumerate(zip(row["operations"], calls), 1):
                diagram_service = services.get(alias, service if len(row["services"]) == 1 else None)
                if operation.get("kind") == "component":
                    marker = {"prepare": "PREPARE", "observe": "OBSERVE", "cleanup": "CLEANUP"}[operation["action"]]
                    label = paths[0].strip().split()
                    if alias in services or method != "COMPONENT" or label != [marker, operation["resource"]] or loop:
                        _fail(location, "图中组件参与者的动作、资源或循环标记与测试脚本不一致")
                    if step_id is not None and step_id != operation["step_id"]:
                        _fail(location, "图中组件步骤与测试脚本不一致")
                    continue
                if method != operation["method"] or diagram_service != operation["service"] or step_id is not None and step_id != operation["step_id"]:
                    _fail(location, "图中请求的方法、目标或步骤与测试脚本不一致")
                if loop != operation["poll"] or statuses - {check["status"] for check in operation["assertions"] if "status" in check}:
                    _fail(location, "图中轮询或 HTTP 预期与测试脚本不一致")
                protocol, binding = _protocol_binding(operation, analyzed[identifier].templates.get(number), paths, location)
                operation["protocol_path"] = protocol
                if binding:
                    operation["path"] = protocol
                    operation["path_binding"] = binding
                # 图先与实际脚本定位一致，脚本及标记自身不参与读写复核。
                key = (identifier, operation["service"], operation["method"], protocol)
                if key in effects:
                    if effects[key] not in ("read", "write", "unknown"):
                        _fail(location, "经复核的操作影响无效")
                    operation["reviewed_effect"] = operation["side_effect"] = effects[key]
            signature = [("component", op["source"], op["resource"], op["action"], op["step_id"], op["phase"]) if op.get("kind") == "component"
                         else (op["service"], op["method"], op.get("protocol_path", op.get("path")), op["phase"], op["poll"], op.get("path_binding"))
                         for op in row["operations"]]
            if shared_signature is not None and signature != shared_signature:
                _fail(location, "共用场景图的用例必须有相同的操作、阶段和数据关联")
            shared_signature = signature
            row["diagram"] = {"id": location, "file": relative, "line": line, "source": source}
    if missing := [identifier for identifier, case in cases.items() if "diagram" not in case]:
        _fail(relative, f"下列用例缺少场景图：{', '.join(missing)}")
    for identifier in sorted((reviewed_ids | deferred) & analyzed.keys()):
        analyzed[identifier].finish(identifier, service, suite)
    result = list(cases.values())
    if verify_geometry:
        verify_package_geometry(root, result)
    return result
