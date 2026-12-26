"""受控组件数据操作：MySQL、Redis、Elasticsearch、Kafka 与 SQLite。"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import ssl
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from ..core.artifacts import state_root, write_json
from ..core.errors import DevflowError, ExitCode
from ..core.redaction import SENSITIVE_KEY


_ENV = re.compile(r"[a-z][a-z0-9_-]*")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_PROTECTED = re.compile(r"(?:^|[-_])(?:prod(?:uction)?|online|live|prd)(?:$|[-_])", re.I)
_DRIVERS = {"mysql", "redis", "elasticsearch", "kafka", "sqlite"}
_WRITE_ACTIONS = {"insert", "update", "set", "index", "publish", "delete"}
_MISSING = object()
_ES_OWNER = "_devflow_component_owner"


class ComponentControlError(DevflowError):
    """组件控制门禁或断言失败。"""


def _error(message: str, code: ExitCode = ExitCode.GATE_FAILED) -> DevflowError:
    return ComponentControlError("COMPONENT_CONTROL_FAILED", message, code)


def _fields(value: Any, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise _error("组件控制声明字段缺失或未知")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value) or SENSITIVE_KEY.search(value):
        raise _error("组件资源、字段或标识不安全")
    return value


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if value == "":
        return ""
    return value


def _journal_path(root: Path, ref: str) -> Path:
    digest = hashlib.sha256(ref.encode("utf-8")).hexdigest()
    project = hashlib.sha256(str(Path(root).resolve()).encode("utf-8", "surrogatepass")).hexdigest()
    return state_root() / "component-recovery" / project / f"{digest}.json"


def _ensure_no_pending_residual(root: Path) -> None:
    project = hashlib.sha256(str(Path(root).resolve()).encode("utf-8", "surrogatepass")).hexdigest()
    directory = state_root() / "component-recovery" / project
    if directory.is_dir() and any(directory.glob("*.json")):
        raise _error("存在未验证的组件恢复记录，请核对后处理再运行", ExitCode.UNAUTHORIZED)


def driver_status() -> dict[str, bool]:
    """doctor 只读检查可选驱动是否已安装；缺少某驱动不阻塞其他领域。"""
    import importlib.util

    return {name: importlib.util.find_spec(module) is not None
            for name, module in (("mysql-control", "pymysql"), ("redis-control", "redis"),
                                 ("elasticsearch-control", "elasticsearch"), ("kafka-control", "kafka"))}


def validate_config(config: Mapping[str, Any], env_name: str, environ: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """只解析和校验环境组件配置；不建立任何连接。"""
    from .runtime import _resolve, _VARIABLE

    safety = config.get("safety")
    if not isinstance(safety, Mapping) or safety.get("component_controls_allowed") is not True:
        raise _error("环境未启用组件数据控制", ExitCode.UNAUTHORIZED)
    if (not isinstance(env_name, str) or not _ENV.fullmatch(env_name) or _PROTECTED.search(env_name)
            or safety.get("test_environment") is not True or safety.get("protected") is not False):
        raise _error("组件控制仅允许非受保护测试环境", ExitCode.UNAUTHORIZED)
    if (environ.get("PYTHON_API_AUTHORIZED_ENVIRONMENT") != env_name
            or not environ.get("PYTHON_API_AUTHORIZATION_REF", "").strip()):
        raise _error("组件控制缺少当前测试环境的运行授权", ExitCode.UNAUTHORIZED)
    raw_sources = config.get("data_sources", {})
    if not isinstance(raw_sources, Mapping):
        raise _error("data_sources 必须是映射")
    sources: dict[str, dict[str, Any]] = {}
    for source_name, raw in raw_sources.items():
        if not isinstance(source_name, str) or not _ID.fullmatch(source_name):
            raise _error("组件来源名称无效")
        source = _fields(raw, {"driver", "resources"}, {
            "label", "boundary",
            "host", "port", "database", "user", "password", "urls", "api_key", "username",
            "bootstrap_servers", "security_protocol", "sasl_username", "sasl_password",
            "allowed_targets", "allowed_databases", "db", "key_template", "path", "timeout_seconds",
            "ssl", "ssl_certfile", "ssl_keyfile", "ssl_ca_certs", "ssl_check_hostname",
        })
        driver = source.get("driver")
        if driver not in _DRIVERS:
            raise _error("不支持的组件驱动")
        for option in ("label", "boundary"):
            if option in source and (not isinstance(source[option], str) or not source[option].strip()):
                raise _error("数据源图示边界标识必须是非空字符串")
        _check_secrets(source, driver)
        if source.get("ssl_check_hostname") is False:
            raise _error("组件连接不允许关闭 TLS 主机名校验", ExitCode.UNAUTHORIZED)
        for option in ("ssl_certfile", "ssl_keyfile", "ssl_ca_certs"):
            value = source.get(option)
            if value is not None and (not isinstance(value, str) or not re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}", value)):
                raise _error("TLS 证书路径必须使用运行环境变量引用", ExitCode.CREDENTIAL)
        allowed = source.get("allowed_targets")
        if driver == "sqlite":
            allowed = allowed or []
        elif not isinstance(allowed, list) or not allowed or any(not isinstance(item, str) or not item.strip() or _VARIABLE.search(item) for item in allowed):
            raise _error("组件来源必须配置独立冻结的 allowed_targets")
        timeout = source.get("timeout_seconds", 10)
        if type(timeout) not in {int, float} or not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise _error("组件连接超时无效")
        resources = source.get("resources")
        if not isinstance(resources, Mapping) or not resources:
            raise _error("组件来源缺少资源登记")
        for resource_name, resource in resources.items():
            if not isinstance(resource_name, str) or not _ID.fullmatch(resource_name) or not isinstance(resource, dict):
                raise _error("组件资源声明无效")
            _validate_resource(driver, resource)
        if driver in {"mysql", "sqlite"}:
            port = source.get("port", 3306 if driver == "mysql" else 0)
            if driver == "mysql" and (type(port) is not int or not 0 < port <= 65535):
                raise _error("数据库端口无效")
            if driver == "mysql":
                for field in ("host", "user", "password"):
                    if not isinstance(source.get(field), str) or not source[field].strip():
                        raise _error(f"MySQL 来源缺少 {field}", ExitCode.CREDENTIAL)
                host = _resolve(source.get("host"), environ)
                databases = source.get("allowed_databases")
                database = _resolve(source.get("database"), environ)
                if (not isinstance(databases, list) or not isinstance(database, str) or database not in databases):
                    raise _error("数据库未列入已登记白名单", ExitCode.UNAUTHORIZED)
                if f"{host}:{port}" not in allowed:
                    raise _error("数据库目标未命中独立冻结的允许目标", ExitCode.UNAUTHORIZED)
                for field in ("host", "database", "user", "password"):
                    resolved = _resolve(source.get(field), environ)
                    if not isinstance(resolved, str) or not resolved:
                        raise _error("MySQL 连接字段解析为空", ExitCode.CREDENTIAL)
            else:
                raw_path = source.get("path")
                if not isinstance(raw_path, str) or not raw_path or ".." in Path(raw_path).parts or Path(raw_path).is_absolute():
                    raise _error("SQLite 数据源必须使用项目内相对路径")
                if Path(raw_path).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
                    raise _error("SQLite 数据源扩展名无效")
        elif driver == "redis":
            if not isinstance(source.get("host"), str) or not source["host"].strip():
                raise _error("Redis 来源缺少 host")
            host = _resolve(source.get("host"), environ)
            port = source.get("port", 6379)
            if type(port) is not int or not 0 < port <= 65535 or f"{host}:{port}" not in allowed:
                raise _error("Redis 目标未命中独立冻结的允许目标", ExitCode.UNAUTHORIZED)
            if not isinstance(source.get("key_template"), str) or "{key}" not in source["key_template"]:
                raise _error("Redis 来源必须登记包含 {key} 的 key_template")
            if type(source.get("db", 0)) is not int or not 0 <= source.get("db", 0) <= 15:
                raise _error("Redis db 无效")
            for field in ("username", "password"):
                if field in source:
                    _resolve(source[field], environ)
        elif driver == "elasticsearch":
            urls = source.get("urls")
            if not isinstance(urls, list) or not urls or any(not isinstance(url, str) or not url.startswith(("http://", "https://")) for url in urls):
                raise _error("Elasticsearch urls 无效")
            resolved_urls = [_resolve(url, environ).rstrip("/") for url in urls]
            try:
                parsed_urls = [urlsplit(item) for item in resolved_urls]
            except ValueError:
                raise _error("Elasticsearch urls 无效") from None
            if any(item.scheme not in {"http", "https"} or not item.hostname or item.username is not None
                   or item.password is not None for item in parsed_urls):
                raise _error("Elasticsearch urls 仅支持不含内嵌凭据的 HTTP(S) 地址")
            host_targets = {urlsplit(item).hostname for item in resolved_urls}
            allowed_urls = {url.rstrip("/") for url in allowed}
            if not all(_allowed_es_url(item, allowed_urls) for item in resolved_urls) or None in host_targets:
                raise _error("Elasticsearch 目标未命中独立冻结的允许目标", ExitCode.UNAUTHORIZED)
            for field in ("api_key", "username", "password"):
                if field in source:
                    _resolve(source[field], environ)
        else:
            brokers = source.get("bootstrap_servers")
            if not isinstance(brokers, str) or not brokers.strip():
                raise _error("Kafka bootstrap_servers 无效")
            resolved_brokers = [item.strip() for item in _resolve(brokers, environ).split(",") if item.strip()]
            if not resolved_brokers or any(not _broker_target(item) or item not in allowed for item in resolved_brokers):
                raise _error("Kafka broker 未命中独立冻结的允许目标", ExitCode.UNAUTHORIZED)
            for field in ("sasl_username", "sasl_password"):
                if field in source:
                    _resolve(source[field], environ)
            protocol = source.get("security_protocol")
            if protocol not in (None, "PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"):
                raise _error("Kafka security_protocol 无效")
            if protocol in {"SASL_PLAINTEXT", "SASL_SSL"} and not (
                    isinstance(source.get("sasl_username"), str) and isinstance(source.get("sasl_password"), str)):
                raise _error("Kafka SASL 连接缺少用户名或密码引用", ExitCode.CREDENTIAL)
        sources[source_name] = source
    return sources


def _allowed_es_url(url: str, allowed: set[str]) -> bool:
    """Elasticsearch 目标按精确的协议、主机和端口核对。"""
    try:
        parsed = urlsplit(url.rstrip("/"))
    except ValueError:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    for item in allowed:
        try:
            allowed_url = urlsplit(item.rstrip("/"))
            port = parsed.port
            allowed_port = allowed_url.port
        except ValueError:
            continue
        if (allowed_url.scheme == parsed.scheme and allowed_url.hostname == parsed.hostname
                and allowed_port == port):
            return True
    return False


def _check_secrets(source: dict[str, Any], driver: str) -> None:
    """连接凭据只允许运行环境变量引用，不接受写入环境文件的明文值。"""
    fields = {
        "mysql": ("user", "password"), "redis": ("username", "password"),
        "elasticsearch": ("username", "password", "api_key"), "kafka": ("sasl_username", "sasl_password"),
    }.get(driver, ())
    pattern = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
    for field in fields:
        value = source.get(field)
        if value is not None and (not isinstance(value, str) or not pattern.fullmatch(value)):
            raise _error("组件连接凭据必须使用运行环境变量引用", ExitCode.CREDENTIAL)


def _broker_target(value: str) -> bool:
    """Kafka broker 地址必须是主机的端口，不接受带路径、用户或空白的目标。"""
    if not isinstance(value, str) or not value or value != value.strip() or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit("//" + value)
        return bool(parsed.hostname) and parsed.port is not None and parsed.path == "" and parsed.username is None
    except ValueError:
        return False


def _validate_resource(driver: str, resource: dict[str, Any]) -> None:
    if "description" in resource and (not isinstance(resource["description"], str) or not resource["description"].strip()):
        raise _error("组件资源描述必须是非空字符串")
    if driver in {"mysql", "sqlite"}:
        _fields(resource, {"table", "key_column", "read_columns"}, {"description", "write", "fixture", "owner_column", "allow_update"})
        if "allow_update" in resource and type(resource["allow_update"]) is not bool:
            raise _error("allow_update 必须是布尔值")
        _name(resource["table"])
        _name(resource["key_column"])
        reads = resource["read_columns"]
        if not isinstance(reads, list) or not reads or any(not isinstance(c, str) or not _NAME.fullmatch(c) for c in reads):
            raise _error("read_columns 无效")
        write = resource.get("write")
        if write is not None:
            if not isinstance(write, dict):
                raise _error("write 必须是映射")
            allowed_keys = {"insert_columns", "update_columns", "delete", "owner_column"}
            if set(write) - allowed_keys:
                raise _error("write 声明含未知字段")
            for key in ("insert_columns", "update_columns"):
                if key in write and (not isinstance(write[key], list) or any(not isinstance(c, str) or not _NAME.fullmatch(c) for c in write[key])):
                    raise _error("可写列声明无效")
            if "delete" in write and type(write["delete"]) is not bool:
                raise _error("delete 权限必须是布尔值")
        owners = [resource.get("owner_column"), (write or {}).get("owner_column")]
        if any(value is not None for value in owners):
            if any(not isinstance(value, str) or not _NAME.fullmatch(value) for value in owners if value is not None):
                raise _error("SQL owner_column 无效")
            configured = {value for value in owners if value is not None}
            if len(configured) != 1:
                raise _error("SQL 所有权列声明不一致")
            owner = configured.pop()
            if owner == resource["key_column"] or owner not in reads:
                raise _error("SQL 所有权列须登记在 read_columns 中且不得为主键")
            if owner in (write or {}).get("insert_columns", []) or owner in (write or {}).get("update_columns", []):
                raise _error("SQL 所有权列由运行器独占，不得登记为脚本写入列")
    elif driver == "redis":
        _fields(resource, {"data_type", "read_fields"}, {"description", "write_fields", "key_template", "allow_update", "max_items"})
        if resource["data_type"] not in {"string", "hash", "list", "set", "zset"}:
            raise _error("Redis 数据类型不支持")
        if "allow_update" in resource and type(resource["allow_update"]) is not bool:
            raise _error("Redis allow_update 必须是布尔值")
        for key in ("read_fields", "write_fields"):
            fields = resource.get(key)
            if fields is not None and (not isinstance(fields, list) or any(not isinstance(f, str) for f in fields)):
                raise _error("Redis 字段声明无效")
        if not resource["read_fields"]:
            raise _error("Redis 观察至少声明一个登记字段")
        reads = set(resource["read_fields"])
        writes = set(resource.get("write_fields", ()))
        data_type = resource["data_type"]
        if data_type == "hash":
            if not writes <= reads:
                raise _error("Redis hash 可写字段必须包含在可读字段中", ExitCode.UNAUTHORIZED)
        else:
            expected = {"string": {"value"}, "list": {"items"}, "set": {"members"},
                        "zset": {"members", "scores"}}[data_type]
            if not reads <= expected or (data_type == "zset" and "members" not in reads):
                raise _error("Redis 观察字段与数据类型不符", ExitCode.UNAUTHORIZED)
            if "write_fields" in resource and writes != expected:
                raise _error("Redis 可写字段须与类型对应并登记", ExitCode.UNAUTHORIZED)
        limit = resource.get("max_items", 65536 if data_type == "string" else 128)
        ceiling = 65536 if data_type == "string" else 1000
        if type(limit) is not int or not 0 < limit <= ceiling:
            raise _error(f"Redis max_items 上限必须为 1..{ceiling} 的整数")
    elif driver == "elasticsearch":
        _fields(resource, {"index", "id_field", "read_fields"}, {"description", "write_fields", "allow_update"})
        if "allow_update" in resource and type(resource["allow_update"]) is not bool:
            raise _error("allow_update 必须是布尔值")
        for key in ("index", "id_field"):
            if not isinstance(resource[key], str) or not resource[key].strip():
                raise _error("Elasticsearch 资源声明无效")
        for key in ("read_fields", "write_fields"):
            if key in resource and (not isinstance(resource[key], list) or any(not isinstance(f, str) for f in resource[key])):
                raise _error("Elasticsearch 字段声明无效")
        if not resource["read_fields"]:
            raise _error("Elasticsearch 至少须登记一个读取字段")
        if any(f == _ES_OWNER or f == "_source" for f in resource["read_fields"] + resource.get("write_fields", [])):
            raise _error("Elasticsearch 资源不得使用运行归属内部字段")
    else:
        _fields(resource, {"topic", "value_fields"}, {"description", "partition", "key_field", "disposable", "max_messages"})
        if not isinstance(resource["topic"], str) or not resource["topic"].strip():
            raise _error("Kafka topic 无效")
        if "partition" in resource and (type(resource["partition"]) is not int or resource["partition"] < 0):
            raise _error("Kafka 分区无效")
        if "disposable" in resource and type(resource["disposable"]) is not bool:
            raise _error("disposable 必须是布尔值")
        if not isinstance(resource["value_fields"], list) or not resource["value_fields"]:
            raise _error("Kafka value_fields 无效")
        maximum = resource.get("max_messages", 1000)
        if type(maximum) is not int or not 0 < maximum <= 10000:
            raise _error("Kafka max_messages 必须是 1..10000 的整数")


def validate_case(case: Any, env: Any, root: Path, *, preflight_only: bool = False) -> dict[str, dict[str, Any]]:
    """校验脚本声明的组件操作及配置；返回来源配置。不做连接。"""
    sources = validate_config(env.config, env.name, env.environ)
    if not getattr(case, "component_operations", ()):
        return sources
    return validate_operations(case.component_operations, env, sources)


def validate_operations(operations: Any, env: Any, sources: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """复用公开内核静态门禁；声明来自 E2E 合同，不读取脚本参数。"""
    safety = env.config.get("safety", {})
    for op in operations:
        source_name, resource_name = op.get("source"), op.get("resource")
        if source_name not in sources:
            raise _error("组件操作引用了未登记的数据源", ExitCode.UNAUTHORIZED)
        source = sources[source_name]
        resource = source["resources"].get(resource_name)
        if resource is None:
            raise _error("组件操作引用了未登记的资源", ExitCode.UNAUTHORIZED)
        action = op.get("action")
        if action not in {"observe", "prepare", "cleanup"}:
            raise _error("组件动作类型无效")
        if action in {"prepare", "cleanup"} or op.get("side_effect") == "write":
            if safety.get("side_effects_allowed") is not True or safety.get("protected") is True:
                raise _error("组件写入缺少当前环境的副作用许可", ExitCode.UNAUTHORIZED)
        if action == "prepare":
            _check_prepare_permission(source, resource, op, static=True)
        if action == "cleanup":
            _check_cleanup_permission(source, resource, op, static=True)
        if action == "observe":
            _check_observe_permission(source, resource, op, static=True)
        _driver_import(source["driver"])
    return sources


def _driver_import(driver: str) -> None:
    """预检只检查已安装驱动，不建立任何连接。"""
    name = {"mysql": "pymysql", "redis": "redis", "elasticsearch": "elasticsearch", "kafka": "kafka"}.get(driver)
    if name is None:
        return
    import importlib.util

    if importlib.util.find_spec(name) is None:
        raise _error(f"缺少 {driver} 组件驱动 {name}，请安装可选依赖 component-controls")


def _has_binding(value: Any) -> bool:
    if isinstance(value, dict):
        if set(value) & {"$data", "$response", "$handle", "$interpolate"}:
            return True
        return any(_has_binding(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_binding(item) for item in value)
    return False


def _deferred_binding(value: Any, static: bool) -> bool:
    return static and isinstance(value, dict) and set(value) in ({"$data"}, {"$response"}, {"$handle"}, {"$interpolate"})


def _check_observe_permission(source: dict[str, Any], resource: dict[str, Any], op: dict[str, Any],
                              *, static: bool = False) -> None:
    request = op.get("request", {})
    expect = request.get("expect")
    selector = request.get("selector")
    if not isinstance(expect, dict) or not expect:
        raise _error("组件观察需要非空 expect")
    if not isinstance(selector, dict) or not selector:
        raise _error("组件观察需要非空 selector")
    if static and _has_binding(request):
        # 数据来源、响应和句柄在运行时逐项解析后再校验实际 selector 与 expect。
        return
    allowed_expect = {"equals", "absent", "exists", "count", "timeout_seconds", "interval_seconds"}
    if set(expect) - allowed_expect:
        raise _error("组件观察 expect 含未知条件")
    equals = expect.get("equals")
    if equals is not None and (not isinstance(equals, dict) or not equals):
        raise _error("组件观察 equals 必须是非空字段映射")
    if not equals and expect.get("absent") is not True and expect.get("exists") is not False:
        raise _error("组件观察必须声明非空 equals、absent 或 exists: false")
    if "absent" in expect and type(expect["absent"]) is not bool:
        raise _error("组件观察 absent 必须是布尔值")
    if "exists" in expect and type(expect["exists"]) is not bool:
        raise _error("组件观察 exists 必须是布尔值")
    timeout = expect.get("timeout_seconds", 0)
    interval = expect.get("interval_seconds", 0.2)
    if (type(timeout) not in {int, float} or not math.isfinite(timeout) or not 0 <= timeout <= 120
            or type(interval) not in {int, float} or not math.isfinite(interval) or not 0 < interval <= 120):
        raise _error("组件观察轮询超时或间隔无效")
    if timeout == 0 and "interval_seconds" in expect:
        raise _error("组件观察未启用轮询时不能声明 interval_seconds")
    if "count" in expect:
        if type(expect["count"]) is not int or expect["count"] < 0:
            raise _error("组件观察 count 必须是非负整数")
        if source["driver"] != "kafka":
            raise _error("组件观察 count 仅用于 Kafka 消息精确条数")
    driver = source["driver"]
    dynamic = any(isinstance(expect.get(key), dict) and set(expect[key]) & {"$data", "$response", "$handle"}
                  for key in ("equals", "absent", "exists"))
    if driver in {"mysql", "sqlite"}:
        fields = [] if dynamic else _flatten(expect)
        if fields:
            _check_columns(resource.get("read_columns", []), dict.fromkeys(fields, None), "组件观察")
        _check_selector(resource, selector)
    elif driver == "redis":
        if not dynamic and isinstance(equals, dict):
            _check_columns(resource.get("read_fields", []), dict.fromkeys(equals, None), "Redis 观察")
    elif driver == "elasticsearch":
        if not dynamic:
            fields = _flatten(expect)
            if fields:
                _check_columns(resource.get("read_fields", []), dict.fromkeys(fields, None), "Elasticsearch 观察")
    elif driver == "kafka":
        if resource.get("key_field") and resource["key_field"] not in selector:
            raise _error("Kafka 观察 selector 缺少登记的唯一关联键字段")
        if resource.get("key_field") and (not isinstance(selector[resource["key_field"]], str)
                                          or not selector[resource["key_field"]]):
            raise _error("Kafka 观察 selector 关联键必须是非空字符串")
        if set(selector) - ({resource["key_field"]} if resource.get("key_field") else set()):
            raise _error("Kafka 观察 selector 含未登记字段")
        if equals is not None:
            _check_columns(resource.get("value_fields", []), equals, "Kafka 观察")


def _check_prepare_permission(source: dict[str, Any], resource: dict[str, Any], op: dict[str, Any],
                              *, static: bool = False) -> None:
    request = op.get("request", {})
    operation = request.get("operation")
    values = request.get("values")
    driver = source["driver"]
    if _deferred_binding(operation, static):
        return
    permitted = {"mysql": {"insert", "update"}, "sqlite": {"insert", "update"},
                 "redis": {"set"}, "elasticsearch": {"index"}, "kafka": {"publish"}}
    if not isinstance(operation, str) or operation not in permitted[driver]:
        raise _error("组件准备缺少受支持的 operation")
    if driver in {"mysql", "sqlite"}:
        owner = ComponentSession._sql_owner(resource)
        if operation == "update" and (owner is None or resource.get("allow_update") is False
                                      or driver == "mysql" and not resource.get("allow_update", False)):
            raise _error("SQL 修改缺少本次运行归属或显式更新权限", ExitCode.UNAUTHORIZED)
        if operation == "insert" and isinstance(values, dict) and not owner and not _deferred_binding(values, static):
            columns = set(values) - {resource["key_column"]}
            if not columns or not columns <= set(resource["read_columns"]):
                raise _error("无归属列的 SQL 新增必须登记可逐字段回查的写入值", ExitCode.UNAUTHORIZED)
    if _deferred_binding(values, static):
        return
    if not isinstance(values, dict) or not values:
        raise _error("组件准备缺少受支持的 operation 或 values")
    if driver in {"mysql", "sqlite"}:
        write = resource.get("write") or {}
        allowed = write.get("insert_columns", []) if operation == "insert" else write.get("update_columns", [])
        _check_columns(allowed, values, "组件准备")
        if operation == "update":
            if resource["key_column"] in values or ComponentSession._sql_owner(resource) in values:
                raise _error("SQL 修改不得改变主键或运行归属列", ExitCode.UNAUTHORIZED)
            if not set(values) <= set(resource["read_columns"]):
                raise _error("SQL 修改字段必须可回读并恢复", ExitCode.UNAUTHORIZED)
            if not _deferred_binding(request.get("selector"), static):
                _check_selector(resource, request.get("selector"))
    elif driver == "redis":
        if operation != "set":
            raise _error("Redis 准备仅支持 set")
        if resource["data_type"] != "hash":
            _check_columns(resource.get("write_fields", []), values, "Redis 准备")
        _redis_payload_shape(resource, values, "write_fields", static=static)
    elif driver == "elasticsearch":
        allowed = list(resource.get("write_fields", []))
        if resource["id_field"] == "_id":
            # _id 是定位元数据，不作为正文内容；不要求调用方把它登记为业务写入字段。
            allowed.append("_id")
        _check_columns(allowed, values, "Elasticsearch 准备")
        if operation != "index":
            raise _error("Elasticsearch 准备仅支持 index")
        if resource["id_field"] != "_id" and resource["id_field"] not in values:
            raise _error("Elasticsearch 准备必须提供已登记的唯一字段")
    elif driver == "kafka":
        if operation != "publish" or resource.get("disposable") is not True:
            raise _error("Kafka 准备发布仅允许登记为 disposable 的测试 Topic")
        _check_columns(resource.get("value_fields", []), values, "Kafka 准备")


def _check_cleanup_permission(source: dict[str, Any], resource: dict[str, Any], op: dict[str, Any],
                               *, static: bool = False) -> None:
    request = op.get("request", {})
    operation = request.get("operation") or ("delete" if request.get("selector") is not None else "restore")
    if source["driver"] in {"mysql", "sqlite"} and operation == "delete" and not ComponentSession._sql_owner(resource):
        raise _error("无归属列的 SQL 资源禁止显式删除，请恢复本轮新增资源", ExitCode.UNAUTHORIZED)
    if _deferred_binding(operation, static):
        return
    if not isinstance(operation, str) or operation not in {"restore", "delete"}:
        raise _error("组件清理仅支持 restore 或 delete")
    driver = source["driver"]
    if driver in {"mysql", "sqlite"}:
        if operation == "delete":
            write = resource.get("write") or {}
            if write.get("delete") is not True:
                raise _error("组件资源未登记删除权限")
            if not _deferred_binding(request.get("selector"), static):
                _check_selector(resource, request.get("selector"))
    elif driver == "kafka" and operation == "delete":
        raise _error("Kafka 消息不可撤销，不能执行删除清理")
    elif driver in {"redis", "elasticsearch"} and operation == "delete":
        raise _error("Redis 和 Elasticsearch 显式删除尚未提供归属证明，请使用已准备资源的恢复清理")


def _check_columns(allowed: list[str] | set[str] | None, values: Mapping[str, Any] | None, label: str) -> None:
    if not isinstance(values, Mapping) or not values:
        raise _error(f"{label}字段为空")
    for key in values:
        if not isinstance(key, str) or key not in (allowed or []):
            raise _error(f"{label}使用了未授权字段", ExitCode.UNAUTHORIZED)


def _redis_payload_shape(resource: Mapping[str, Any], values: Mapping[str, Any], allowed_key: str,
                         *, static: bool = False) -> None:
    """核对 Redis 写入形状；字符串和聚合只接受登记的完整值或字段。"""
    if static and _has_binding(values):
        return
    if not isinstance(values, Mapping) or not values:
        raise _error("Redis 准备 values 必须是非空映射")
    data_type = resource["data_type"]
    allowed = set(resource.get(allowed_key, ()))
    if not allowed:
        raise _error("Redis 资源未登记可写字段", ExitCode.UNAUTHORIZED)
    if data_type == "hash":
        if not values or not set(values) <= allowed or any(type(value) not in {str, int, float}
                                                           for value in values.values()):
            raise _error("Redis hash 准备只接受已登记的字符串/数值字段")
        return
    required = {"string": {"value"}, "list": {"items"}, "set": {"members"},
                "zset": {"members", "scores"}}[data_type]
    if set(values) != required or not required <= allowed:
        raise _error("Redis 准备 values 字段或授权不符", ExitCode.UNAUTHORIZED)
    if data_type == "string":
        if not isinstance(values["value"], str):
            raise _error("Redis string 准备值必须是字符串")
        return
    if data_type in {"list", "set"}:
        if allowed_key == "write_fields" and data_type == "set" and set(resource.get("write_fields", ())) != {"members"}:
            raise _error("Redis set 写入字段未登记")
        field = "items" if data_type == "list" else "members"
        payload = values[field]
        if (not isinstance(payload, list) or not payload
                or any(type(item) not in {str, int, float} for item in payload)):
            raise _error("Redis 聚合准备需要非空标量列表")
        normalized = [str(item) for item in payload]
        if data_type == "set" and len(set(normalized)) != len(normalized):
            raise _error("Redis set 准备不能含重复成员")
        return
    members, scores = values["members"], values["scores"]
    if (not isinstance(members, list) or not members or any(not isinstance(item, str) for item in members)
            or len(set(members)) != len(members)):
        raise _error("Redis zset 准备需要非空唯一字符串 members")
    if (not isinstance(scores, Mapping) or set(scores) != set(members)
            or any(type(score) not in {int, float} or not math.isfinite(score) for score in scores.values())):
        raise _error("Redis zset 准备需要与 members 逐项对应的有限 scores 分值")


def _flatten(value: Any) -> list[str]:
    if isinstance(value, Mapping):
        result: list[str] = []
        for key, item in value.items():
            if key == "equals" and isinstance(item, Mapping):
                result.extend(str(name) for name in item)
            elif key == "expect" and isinstance(item, Mapping):
                result.extend(_flatten(item))
            elif key in {"equals", "absent", "exists", "count", "timeout_seconds", "interval_seconds"}:
                continue
            elif isinstance(item, Mapping):
                result.extend(_flatten(item))
            else:
                result.append(str(key))
        return result
    return []


def _check_selector(resource: dict[str, Any], selector: Any) -> None:
    if not isinstance(selector, dict) or not selector:
        raise _error("组件操作缺少精确 selector")
    key = resource.get("key_column") or resource.get("id_field")
    if key and set(selector) != {key}:
        raise _error("selector 未包含已登记的唯一键")


def _q(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise _error("SQL 标识符无效")
    return f"`{name}`"


@dataclass
class _Prepared:
    source: str
    resource: str
    driver: str
    operation: str
    key: Any
    original: Any
    owns: bool
    created: bool
    journal: Path | None
    written: Any = None


class ComponentSession:
    """单测试的组件操作会话，负责写入前登记和最终逆序恢复。"""

    def __init__(self, root: Path, env: Any, run_id: str, source_map: dict[str, dict[str, Any]], emit: Any,
                 declarations: tuple[dict[str, Any], ...] = ()) -> None:
        self.root = Path(root)
        self.env = env
        self.run_id = run_id
        self.sources = source_map
        self.emit = emit
        self.results: list[dict[str, Any]] = []
        self.prepared: list[_Prepared] = []
        self.finished = False
        self.declarations = declarations
        self.cursor = 0
        self._kafka_baseline: dict[tuple[str, int], int] | None = None
        self._kafka_trigger_step: str | None = None
        self._kafka_request_step: str | None = None
        self._active_step: str | None = None
        _ensure_no_pending_residual(self.root)

    def note_step(self, step_id: str, phase: str) -> None:
        """在实际业务触发前为后续 Kafka 观察记录分区基线 offset。

        只有业务触发步骤会刷新基线，准备步骤中发布的专用测试消息不进入
        本次业务结果的范围；下一次业务触发会独立刷新基线。
        """
        if phase != "business":
            return
        self._verify_kafka_brokers_for_pending()
        kafka_offsets: dict[tuple[str, int], int] = {}
        needs_baseline = False
        seen: set[tuple[Any, str, int]] = set()
        for index, declaration in enumerate(self.declarations):
            if index < self.cursor or declaration.get("action") != "observe":
                continue
            source = self.sources.get(declaration.get("source"))
            if source is None or source.get("driver") != "kafka":
                continue
            resource = source.get("resources", {}).get(declaration.get("resource"))
            if not resource:
                continue
            topic, partition = resource["topic"], resource.get("partition", 0)
            target = (declaration.get("source"), topic, partition)
            if target in seen:
                continue
            seen.add(target)
            resolved = self._resolve_source(source)
            self._verify_kafka_brokers(resolved)
            consumer = self._kafka_consumer(resolved, topic, partition)
            try:
                from kafka import TopicPartition
                offsets = consumer.end_offsets([TopicPartition(topic, partition)])
            finally:
                consumer.close()
            # kafka-python 的 end_offsets 以 TopicPartition 为键；运行时按
            # (topic, partition) 查当前业务步骤的基线。
            kafka_offsets[(topic, partition)] = offsets[TopicPartition(topic, partition)]
            needs_baseline = True
        if needs_baseline:
            self._kafka_baseline = dict(kafka_offsets)
            self._kafka_trigger_step = step_id

    def note_request(self, step_id: str) -> None:
        """业务请求发出前刷新 Kafka 基线，覆盖同一步内准备后再触发的场景。"""
        if self._kafka_request_step == step_id:
            return
        self.note_step(step_id, "business")
        self._kafka_request_step = step_id

    # ---------- 配置 ----------
    def _source(self, name: str) -> dict[str, Any]:
        if name not in self.sources:
            raise _error("组件来源未登记", ExitCode.UNAUTHORIZED)
        return self._resolve_source(self.sources[name])

    def _resolve_source(self, source: dict[str, Any]) -> dict[str, Any]:
        from .runtime import _resolve
        return _resolve(source, self.env.environ)

    def _resource(self, source_name: str, resource_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        source = self._source(source_name)
        resource = source["resources"].get(resource_name)
        if not isinstance(resource, dict):
            raise _error("组件资源未登记", ExitCode.UNAUTHORIZED)
        return source, resource

    def _record(self, op: Mapping[str, Any], action: str, status: str, **extra: Any) -> None:
        event = {"step_id": op.get("step_id"), "action": action, "status": status,
                 "source": op.get("source"), "resource": op.get("resource")}
        source = self.sources.get(op.get("source"))
        if isinstance(source, dict) and source.get("driver") in _DRIVERS:
            event["driver"] = source["driver"]
        event.update({k: v for k, v in extra.items() if v is not None})
        self.emit(event)

    def _write_journal(self, record: _Prepared) -> Path:
        # 同一资源的多次准备各自保留恢复意图，后续恢复不得删除前一次的记录。
        path = _journal_path(self.root, f"{self.run_id}:{record.source}:{record.resource}:{record.key}:{uuid4().hex}")
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {
            "run_id": self.run_id, "source": record.source, "resource": record.resource,
            "driver": record.driver, "operation": record.operation, "key": _plain(record.key),
            "original": _plain(record.original), "written": _plain(record.written), "created": record.created,
        })
        record.journal = path
        return path

    def _close_journal(self, record: _Prepared) -> None:
        if record.journal is not None:
            try:
                record.journal.unlink()
            except FileNotFoundError:
                pass

    def _begin(self, record: _Prepared) -> None:
        """在发出任何写入前持久化恢复意图；中断后由后续运行阻塞。"""
        self.prepared.append(record)
        self._write_journal(record)
        self._record({"source": record.source, "resource": record.resource, "step_id": None},
                     "prepare", "started", resource_ref=_ref(record.key))

    @staticmethod
    def _sql_original_matches(current, original, columns) -> bool:
        return current is not None and all(_plain(current.get(c)) == _plain(original.get(c)) for c in columns)

    # ---------- 外部入口 ----------
    def _consume(self, op: Mapping[str, Any]) -> None:
        """按已审核声明推进游标，只保留尚未执行的 Kafka 观察作为待触发基线。"""
        for index, declaration in enumerate(self.declarations):
            if declaration is op:
                self.cursor = max(self.cursor, index + 1)
                return

    def observe(self, op: Mapping[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        source_name, resource_name = op["source"], op["resource"]
        source, resource = self._resource(source_name, resource_name)
        _check_observe_permission(source, resource, {"request": args})
        self._consume(op)
        self._active_step = op.get("step_id")
        self._kafka_evidence = {}
        if source["driver"] == "kafka":
            if self._kafka_baseline is None:
                raise _error("Kafka 观察缺少业务触发前的派生基线，不能判定本次消息")
            self._active_kafka_baseline = self._kafka_baseline.get(
                (resource["topic"], resource.get("partition", 0)))
            if self._active_kafka_baseline is None:
                raise _error("Kafka 观察缺少当前业务触发前该分区的派生基线，不能判定本次消息")
        request = args
        selector = request.get("selector")
        expect = request.get("expect")
        driver = source["driver"]
        equals = expect.get("equals")
        self._record(op, "observe", "started")
        started = time.monotonic()
        timeout = float(expect.get("timeout_seconds", 0))
        interval = float(expect.get("interval_seconds", 0.2))
        attempts = 0
        deadline = started + timeout
        evidence: dict[str, Any] = {}
        try:
            while True:
                attempts += 1
                try:
                    result = self._observe_driver(driver, source, resource, selector, expect)
                except AssertionError:
                    raise
                except Exception:
                    # 驱动超时、类型或查询错误不能当作目标不存在；立即失败且不泄露原始异常。
                    raise _error("组件观察查询失败，不能按目标不存在处理") from None
                if result:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError("组件观察断言失败")
                time.sleep(min(remaining, interval))
                if time.monotonic() >= deadline:
                    raise AssertionError("组件观察断言失败")
            evidence = {"attempts": attempts, "elapsed_ms": round((time.monotonic() - started) * 1000, 2)}
            if timeout > 0:
                evidence.update(timeout_seconds=timeout, interval_seconds=interval)
            if driver == "kafka":
                evidence.update(getattr(self, "_kafka_evidence", {}), retention="not_applicable")
            self._record(op, "observe", "passed", **evidence)
            self.results.append({"step_id": op.get("step_id"), "action": "observe", "status": "passed"})
            return {"ok": True}
        except Exception as exc:
            evidence = {"attempts": attempts, "elapsed_ms": round((time.monotonic() - started) * 1000, 2)}
            if timeout > 0:
                evidence.update(timeout_seconds=timeout, interval_seconds=interval)
            self._record(op, "observe", "failed", error_type=type(exc).__name__, **evidence)
            raise AssertionError("组件观察断言失败，详情见脱敏回执") from None

    def prepare(self, op: Mapping[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        source_name, resource_name = op["source"], op["resource"]
        source, resource = self._resource(source_name, resource_name)
        _check_prepare_permission(source, resource, {"request": args})
        self._consume(op)
        driver = source["driver"]
        operation = args.get("operation")
        values = args.get("values")
        selector = args.get("selector")
        started = time.monotonic()
        try:
            record = self._prepare_driver(source_name, resource_name, source, resource, operation, values, selector)
            self._record(op, "prepare", "passed", resource_ref=_ref(record.key),
                         elapsed_ms=round((time.monotonic() - started) * 1000, 2))
            self.results.append({"step_id": op.get("step_id"), "action": "prepare", "status": "passed"})
            return {"key": _plain(record.key), "handle": _ref(record.key), "source": source_name, "resource": resource_name}
        except Exception as exc:
            self._record(op, "prepare", "failed", error_type=type(exc).__name__,
                         elapsed_ms=round((time.monotonic() - started) * 1000, 2))
            raise _error("组件准备失败，详情见脱敏回执") from None

    def cleanup(self, op: Mapping[str, Any], args: dict[str, Any]) -> None:
        source_name, resource_name = op["source"], op["resource"]
        source, resource = self._resource(source_name, resource_name)
        _check_cleanup_permission(source, resource, {"request": args})
        self._consume(op)
        operation = args.get("operation") or ("delete" if args.get("selector") is not None else "restore")
        self._record(op, "cleanup", "started")
        started = time.monotonic()
        try:
            if operation == "restore":
                # 恢复所有该资源的已登记写入，逆序。后续 finalize 不再重复。
                pending = [item for item in self.prepared if item.source == source_name and item.resource == resource_name]
                for item in reversed(pending):
                    self._restore_one(item)
                    if item in self.prepared:
                        self.prepared.remove(item)
            elif operation == "delete":
                self._delete_explicit(source, resource, args.get("selector"))
            else:
                raise _error("组件清理操作无效")
            self._record(op, "cleanup", "passed", elapsed_ms=round((time.monotonic() - started) * 1000, 2))
            self.results.append({"step_id": op.get("step_id"), "action": "cleanup", "status": "passed"})
        except Exception as exc:
            self._record(op, "cleanup", "failed", error_type=type(exc).__name__,
                         elapsed_ms=round((time.monotonic() - started) * 1000, 2))
            raise _error("组件清理或恢复失败，详情见脱敏回执", ExitCode.TEST_FAILED) from None

    def finalize(self) -> None:
        if self.finished:
            return
        self.finished = True
        failures = 0
        blocked = set()
        for item in reversed(self.prepared):
            identity = (item.source, item.resource, _ref(item.key))
            try:
                if identity in blocked:
                    raise _error("同一资源的后续恢复失败，保留此前恢复记录")
                self._restore_one(item)
            except Exception as exc:
                failures += 1
                blocked.add(identity)
                self._record({"source": item.source, "resource": item.resource, "step_id": None},
                             "verify", "failed", error_type=type(exc).__name__)
        self.prepared.clear()
        if failures:
            # finalize 由 runner 调用，状态以 receipt 字段和抛出异常体现。
            self.finalize_failed = True

    # ---------- 驱动调度 ----------
    def _observe_driver(self, driver, source, resource, selector, expect, *, _cached=None):
        def assertion(value: Any) -> bool:
            return _matches(value, expect)
        if driver in {"mysql", "sqlite"}:
            with self._sql(source, resource, write=False) as conn:
                row = _select_row(conn, driver, resource, selector, resource.get("read_columns", []))
                if row is None:
                    return bool(expect.get("absent") is True or expect.get("exists") is False)
                return assertion(_plain(row))
        if driver == "redis":
            return self._redis_observe(source, resource, selector, expect)
        if driver == "elasticsearch":
            return self._es_observe(source, resource, selector, expect)
        return self._kafka_observe(source, resource, selector, expect)

    def _prepare_driver(self, source_name, resource_name, source, resource, operation, values, selector) -> _Prepared:
        driver = source["driver"]
        if driver in {"mysql", "sqlite"}:
            return self._sql_prepare(source_name, resource_name, source, resource, operation, values, selector)
        if driver == "redis":
            return self._redis_prepare(source_name, resource_name, source, resource, values, selector)
        if driver == "elasticsearch":
            return self._es_prepare(source_name, resource_name, source, resource, values, selector)
        return self._kafka_prepare(source_name, resource_name, source, resource, values, selector)

    # ---------- SQL ----------
    @contextmanager
    def _sql(self, source, resource, *, write: bool):
        driver = source["driver"]
        conn = None
        try:
            if driver == "sqlite":
                # 复用既有 SQLite 路径与文件身份校验，避免链接、替换文件或越出
                # 项目 test-data/<环境>/ 的路径进入受控内核。
                from .data_controls import _database_path, _check_path, _regular
                project = self.root.absolute().parent
                path = _database_path(project, self.env.name, source["path"])
                identity = _check_path(project, path)
                conn = sqlite3.connect(path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                                       uri=True, timeout=2, isolation_level=None)
                conn.row_factory = sqlite3.Row
                if _check_path(project, path) != identity:
                    raise _error("SQLite 数据源文件发生替换")
                conn.execute("PRAGMA trusted_schema = OFF")
                conn.execute("PRAGMA foreign_keys = ON")
                if str(conn.execute("PRAGMA main.journal_mode").fetchone()[0]).lower() != "delete":
                    raise _error("SQLite 数据源仅支持 DELETE journal 模式")
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                self._check_sqlite_schema(conn, resource, write=write)
                table = resource["table"]

                def authorize(action, name, column, database, origin):
                    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ}
                    if write:
                        allowed |= {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}
                    if origin is None and action in allowed and (action == sqlite3.SQLITE_SELECT
                                                                  or action == sqlite3.SQLITE_READ and database == "main"
                                                                  and name == table
                                                                  or write and database == "main" and name == table):
                        return sqlite3.SQLITE_OK
                    return sqlite3.SQLITE_DENY

                conn.set_authorizer(authorize)
            else:
                try:
                    import pymysql  # type: ignore
                except ImportError:
                    raise _error("缺少 MySQL 驱动 pymysql") from None
                kwargs = dict(host=source["host"], port=source["port"], user=source["user"],
                              password=source["password"], database=source["database"],
                              connect_timeout=int(source.get("timeout_seconds", 10)),
                              read_timeout=int(source.get("timeout_seconds", 10)),
                              write_timeout=int(source.get("timeout_seconds", 10)),
                              cursorclass=pymysql.cursors.DictCursor, autocommit=False)
                tls = any(source.get(key) for key in ("ssl_certfile", "ssl_keyfile", "ssl_ca_certs"))
                if source.get("ssl") is True or tls:
                    import ssl as _ssl
                    kwargs["ssl"] = _ssl.create_default_context(cafile=self._tls_path(source["ssl_ca_certs"])
                                                               if source.get("ssl_ca_certs") else None)
                    if source.get("ssl_certfile") or source.get("ssl_keyfile"):
                        kwargs["ssl"].load_cert_chain(
                            certfile=self._tls_path(source["ssl_certfile"]) if source.get("ssl_certfile") else None,
                            keyfile=self._tls_path(source["ssl_keyfile"]) if source.get("ssl_keyfile") else None)
                elif source.get("ssl_check_hostname") is False:
                    raise _error("MySQL 不允许关闭 TLS 主机名校验", ExitCode.UNAUTHORIZED)
                conn = pymysql.connect(**kwargs)
            yield conn
            if write:
                if driver == "sqlite":
                    conn.set_authorizer(None)
                conn.commit()
        except sqlite3.Error:
            # 底层 SQLite 诊断可能含数据/结构，只返回稳定、脱敏的错误。
            if driver == "sqlite":
                raise _error("SQLite 操作失败，请查验当前测试数据源与受控资源") from None
            raise
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            if conn is not None:
                conn.close()

    def _check_sqlite_schema(self, conn, resource, *, write):
        """只绑定普通表与真实单列主键；写前拒绝触发器与不安全主键。"""
        table = resource["table"]
        tables = conn.execute("PRAGMA main.table_list").fetchall()
        if not any(tuple(row[:3]) == ("main", table, "table") for row in tables):
            raise _error("SQLite 数据资源须绑定普通表")
        rows = conn.execute(f"PRAGMA main.table_xinfo({_q(table)})").fetchall()
        columns = {row["name"]: str(row["type"]).upper() for row in rows if row["hidden"] == 0}
        primary = [row["name"] for row in rows if row["pk"]]
        if primary != [resource["key_column"]] or not set(resource["read_columns"]) <= columns.keys():
            raise _error("SQLite 数据资源需指定真实单列主键和允许读取的普通字段")
        if not write:
            return
        owner = self._sql_owner(resource)
        if not all(columns.get(name) == "TEXT" for name in (resource["key_column"], owner) if name):
            raise _error("SQLite 写入需要 TEXT 主键及登记的所有权字段")
        if conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type = 'trigger' AND tbl_name = ? "
                        "COLLATE NOCASE LIMIT 1", (table,)).fetchone():
            raise _error("SQLite 写入不支持会触发额外副作用的表")

    def _sql_prepare(self, source_name, resource_name, source, resource, operation, values, selector) -> _Prepared:
        driver = source["driver"]
        key_col = _name(resource["key_column"])
        table = _q(resource["table"])
        values = _plain(values or {})
        _check_prepare_permission(source, resource, {"request": {"operation": operation, "values": values, "selector": selector}})
        if operation == "insert":
            key = values.get(key_col)
            if key is None:
                key = f"devflow_{self.run_id[:12]}_{uuid4().hex[:12]}"
                values[key_col] = key
            owner = self._sql_owner(resource)
            if owner is not None:
                if owner in values:
                    raise _error("SQL 所有权列由运行器设置，脚本不能覆盖")
                values[owner] = self._sql_owner_token()
            with self._sql(source, resource, write=True) as conn:
                ph = "%s" if driver == "mysql" else "?"
                existing = _select_row(conn, driver, resource, {key_col: key}, [key_col])
                if existing is not None:
                    raise _error("准备目标已存在，拒绝覆盖")
                columns = list(values)
                sql = f"INSERT INTO {table} ({', '.join(_q(c) for c in columns)}) VALUES ({', '.join(ph for _ in columns)})"
                cur = conn.cursor()
                record = _Prepared(source_name, resource_name, driver, operation, key, None, True, True, None,
                                   dict(values))
                self._begin(record)
                cur.execute(sql, tuple(values[c] for c in columns))
                if cur.rowcount != 1:
                    raise _error("准备未精确写入一行")
                check = _select_row(conn, driver, resource, {key_col: key}, resource.get("read_columns", [key_col]))
                if check is None:
                    raise _error("准备写入后回读失败")
                if owner is not None and not _same(check.get(owner), values[owner]):
                    raise _error("准备写入后所有权回读不符")
                if owner is None and not self._sql_original_matches(check, values, set(values) - {key_col}):
                    raise _error("准备写入后字段回读不符")
            return record
        if operation == "update":
            if not isinstance(selector, dict) or key_col not in selector:
                raise _error("SQL 修改需要精确主键 selector")
            key = selector[key_col]
            owner = self._sql_owner(resource)
            with self._sql(source, resource, write=True) as conn:
                original = _select_row(conn, driver, resource, {key_col: key}, resource.get("read_columns", [key_col]))
                if original is None:
                    raise _error("修改目标不存在")
                if owner is not None and not _same(original.get(owner), self._sql_owner_token()):
                    raise _error("SQL 修改目标不属于本次运行，拒绝修改既有行")
                if all(_plain(original.get(c)) == _plain(v) for c, v in values.items()):
                    raise _error("修改值与原值相同，拒绝无效的测试准备")
                ph = "%s" if driver == "mysql" else "?"
                columns = list(values)
                limit = " LIMIT 1" if driver == "mysql" else ""
                where_original = {c: original[c] for c in resource.get("write", {}).get("update_columns", []) if c in original}
                if owner is not None:
                    where_original[owner] = self._sql_owner_token()
                if not where_original:
                    raise _error("修改缺少原值条件字段")
                record = _Prepared(source_name, resource_name, driver, operation, key, original, True, False, None,
                                   {c: values[c] for c in columns})
                self._begin(record)
                sql = (f"UPDATE {table} SET {', '.join(f'{_q(c)} = {ph}' for c in columns)} "
                       f"WHERE {_q(key_col)} = {ph} AND "
                       + " AND ".join(f"{_q(c)} = {ph}" for c in where_original) + limit)
                cur = conn.cursor()
                cur.execute(sql, (*[values[c] for c in columns], key, *where_original.values()))
                if cur.rowcount != 1:
                    raise _error("修改未精确影响一行或原值已变化")
            return record
        raise _error("SQL 支持的操作无效")

    @staticmethod
    def _sql_owner(resource):
        return resource.get("owner_column") or (resource.get("write") or {}).get("owner_column")

    def _sql_owner_token(self):
        return "devflow_" + self.run_id

    def _restore_one(self, item: _Prepared) -> None:
        source, resource = self._resource(item.source, item.resource)
        self._record({"source": item.source, "resource": item.resource, "step_id": None}, "restore", "started")
        driver = source["driver"]
        if driver in {"mysql", "sqlite"}:
            key_col = _name(resource["key_column"])
            owner = self._sql_owner(resource)
            if (not any(record is item for record in self.prepared) or not item.owns
                    or item.journal is None or item.driver != driver):
                raise _error("恢复缺少本次运行已登记的资源和恢复意图")
            if item.operation == "insert":
                written = item.written or {}
                if not item.created or not written or not _same(written.get(key_col), item.key):
                    raise _error("恢复缺少本次运行的新增主键和写入值")
                if owner is not None:
                    if not _same(written.get(owner), self._sql_owner_token()):
                        raise _error("恢复记录的所有权不属于本次运行")
                    columns = [owner]
                else:
                    columns = sorted(set(written) - {key_col})
                    if not columns or not set(columns) <= set(resource["read_columns"]):
                        raise _error("无归属列的 SQL 恢复缺少可逐字段回查的写入值")
            elif item.operation != "update" or owner is None:
                raise _error("SQL 恢复缺少可信资源归属")
            with self._sql(source, resource, write=True) as conn:
                if item.operation == "insert":
                    cur = conn.cursor()
                    ph = "%s" if driver == "mysql" else "?"
                    limit = " LIMIT 1" if driver == "mysql" else ""
                    current = _select_row(conn, driver, resource, {key_col: item.key}, [key_col, *columns])
                    if current is not None:
                        if not self._sql_original_matches(current, written, columns):
                            raise _error("恢复前写入字段或归属发生变化，拒绝覆盖")
                        # 比较条件随删除发出，避免读取后被并发修改；空值须使用 IS NULL。
                        sql = f"DELETE FROM {_q(resource['table'])} WHERE {_q(key_col)} = {ph}"
                        sql += "".join(f" AND {_q(c)} IS NULL" if written[c] is None else f" AND {_q(c)} = {ph}"
                                       for c in columns) + limit
                        cur.execute(sql, (item.key, *[written[c] for c in columns if written[c] is not None]))
                        if cur.rowcount != 1:
                            raise _error("插入清理影响行数异常或存在并发修改")
                elif item.operation == "update":
                    original = item.original
                    owner = self._sql_owner(resource)
                    columns = [c for c in resource.get("write", {}).get("update_columns", []) if c in original and c in (item.written or {})]
                    if not columns:
                        raise _error("恢复缺少原始字段")
                    current = _select_row(conn, driver, resource, {key_col: item.key}, resource.get("read_columns", [key_col]))
                    if current is None or not _same(current.get(owner), self._sql_owner_token()):
                        raise _error("恢复前目标所有权不符，拒绝覆盖")
                    if self._sql_original_matches(current, original, columns):
                        # 业务调用未改写本行：原值已在，不执行无意义写入（MySQL 会返回 0 行）。
                        current = original
                    else:
                        written = item.written or {}
                        if owner is not None and not _same(current.get(owner), self._sql_owner_token()):
                            raise _error("恢复前目标所有权不符，拒绝覆盖")
                        if current is None or not all(_plain(current.get(c)) == _plain(written.get(c)) for c in columns):
                            raise _error("恢复前字段被并发修改，拒绝覆盖")
                        ph = "%s" if driver == "mysql" else "?"
                        limit = " LIMIT 1" if driver == "mysql" else ""
                        conditions = {**{c: item.written[c] for c in columns}}
                        if owner is not None:
                            conditions[owner] = self._sql_owner_token()
                        sql = (f"UPDATE {_q(resource['table'])} SET {', '.join(f'{_q(c)} = {ph}' for c in columns)} "
                               f"WHERE {_q(key_col)} = {ph} AND "
                               + " AND ".join(f"{_q(c)} = {ph}" for c in conditions) + limit)
                        cur = conn.cursor()
                        cur.execute(sql, (*[original[c] for c in columns], item.key, *conditions.values()))
                        if cur.rowcount not in (0, 1):
                            raise _error("恢复影响行数异常或存在并发修改")
                check = _select_row(conn, driver, resource, {key_col: item.key}, resource.get("read_columns", [key_col]))
                if item.operation == "insert" and check is not None:
                    raise _error("清理回查仍发现本次资源")
                if item.operation == "update":
                    if check is None:
                        raise _error("恢复回查未找到目标")
                    for column in resource.get("write", {}).get("update_columns", []):
                        if column in item.original and _plain(check.get(column)) != _plain(item.original.get(column)):
                            raise _error("恢复回查字段不符")
                    owner = self._sql_owner(resource)
                    if owner is not None and not _same(check.get(owner), self._sql_owner_token()):
                        raise _error("恢复回查所有权不符")
            self._close_journal(item)
            self._record({"source": item.source, "resource": item.resource, "step_id": None}, "verify", "passed", resource_ref=_ref(item.key))
            return
        if driver == "redis":
            self._redis_restore(item, source, resource)
            self._close_journal(item)
            return
        if driver == "elasticsearch":
            self._es_restore(item, source, resource)
            self._close_journal(item)
            return
        # Kafka keep retention; no deletion
        self._close_journal(item)
        self._record({"source": item.source, "resource": item.resource, "step_id": None}, "verify", "passed", restoration="not_applicable")

    def _delete_explicit(self, source, resource, selector) -> None:
        driver = source["driver"]
        if driver in {"mysql", "sqlite"}:
            _check_cleanup_permission(source, resource, {"request": {"selector": selector}})
            key_col = _name(resource["key_column"])
            if not isinstance(selector, dict) or key_col not in selector:
                raise _error("清理需提供精确主键 selector")
            if (resource.get("write") or {}).get("delete") is not True:
                raise _error("资源未登记删除权限")
            with self._sql(source, resource, write=True) as conn:
                owner = self._sql_owner(resource)
                current = _select_row(conn, driver, resource, selector, resource.get("read_columns", [key_col]))
                if current is None:
                    raise _error("删除目标不存在")
                if not _same(current.get(owner), self._sql_owner_token()):
                    raise _error("删除目标所有权不符，拒绝删除")
                cur = conn.cursor()
                ph = "%s" if driver == "mysql" else "?"
                limit = " LIMIT 1" if driver == "mysql" else ""
                cur.execute(f"DELETE FROM {_q(resource['table'])} WHERE {_q(key_col)} = {ph} "
                            f"AND {_q(owner)} = {ph}{limit}", (selector[key_col], self._sql_owner_token()))
                if cur.rowcount != 1:
                    raise _error("删除清理影响行数异常")
                if _select_row(conn, driver, resource, selector, [key_col]) is not None:
                    raise _error("清理回查仍存在目标")
        elif driver == "redis":
            self._redis_delete_explicit(source, resource, selector)
        elif driver == "elasticsearch":
            self._es_delete_explicit(source, resource, selector)
        else:
            raise _error("Kafka 消息不可撤销")

    # ---------- Redis ----------
    def _redis_client(self, source):
        try:
            import redis  # type: ignore
        except ImportError:
            raise _error("缺少 Redis 驱动 redis") from None
        kwargs = dict(host=source["host"], port=source.get("port", 6379), db=source.get("db", 0),
                      socket_timeout=source.get("timeout_seconds", 10), socket_connect_timeout=source.get("timeout_seconds", 10),
                      decode_responses=True, username=source.get("username"), password=source.get("password"))
        if source.get("ssl"):
            kwargs["ssl"] = True
        for option in ("ssl_certfile", "ssl_keyfile", "ssl_ca_certs"):
            if source.get(option):
                kwargs[option] = self._tls_path(source[option])
        if source.get("ssl_check_hostname") is False:
            raise _error("Redis 不允许关闭 TLS 主机名校验", ExitCode.UNAUTHORIZED)
        return redis.Redis(**kwargs)

    def _tls_path(self, value):
        """核对已经由受控来源解析的证书路径；仍须是运行环境变量提供的绝对文件。"""
        if not isinstance(value, str):
            raise _error("TLS 证书路径须使用运行环境变量引用", ExitCode.CREDENTIAL)
        path = Path(value)
        if not path.is_absolute() or not path.is_file():
            raise _error("TLS 证书文件不存在或须为绝对路径", ExitCode.CREDENTIAL)
        return str(path)

    @staticmethod
    def _redis_key(resource, selector, source=None):
        if isinstance(selector, str):
            key = selector
        elif isinstance(selector, dict) and isinstance(selector.get("key"), str):
            key = selector["key"]
        else:
            raise _error("Redis selector 需要精确 key")
        if not key or len(key) > 512 or any(char.isspace() or char in "\x00\r\n" for char in key):
            raise _error("Redis key 无效")
        template = resource.get("key_template") or (source or {}).get("key_template")
        if template:
            key = template.replace("{key}", key)
        return key

    def _redis_observe(self, source, resource, selector, expect):
        key = self._redis_key(resource, selector, source)
        client = self._redis_client(source)
        return self._redis_match(client, key, resource, expect)

    def _redis_values(self, client, key, resource):
        """精确读当前类型并回读全部受控字段；键类型不符直接失败。"""
        data_type = resource["data_type"]
        actual = client.type(key) if client.exists(key) else None
        if actual is None:
            return None
        if actual != data_type:
            raise _error("Redis 实际键类型与资源声明不符")
        limit = int(resource.get("max_items", 128)) if data_type != "string" else None
        if data_type == "string":
            value = client.get(key)
            if value is None or not isinstance(value, str):
                raise _error("Redis string 读取失败")
            if len(value.encode("utf-8")) > max(1, int(resource.get("max_items", 65536))):
                raise _error("Redis string 长度超过登记上限")
            return {"value": value}
        if data_type == "hash":
            count = client.hlen(key)
            if count > limit:
                raise _error("Redis hash 字段数超过登记上限")
            values = client.hgetall(key)
            if len(values) != count or any(not isinstance(v, str) for v in values.values()):
                raise _error("Redis hash 读取不完整")
            return values
        if data_type == "list":
            count = client.llen(key)
            if count > limit:
                raise _error("Redis list 长度超过登记上限")
            values = client.lrange(key, 0, count - 1)
            if len(values) != count or any(not isinstance(v, str) for v in values):
                raise _error("Redis list 读取不完整")
            return {"items": values}
        if data_type == "set":
            count = client.scard(key)
            if count > limit:
                raise _error("Redis set 成员数超过登记上限")
            values = list(client.smembers(key))
            if len(values) != count or any(not isinstance(v, str) for v in values):
                raise _error("Redis set 读取不完整")
            return {"members": sorted(values)}
        count = client.zcard(key)
        if count > limit:
            raise _error("Redis zset 成员数超过登记上限")
        rows = client.zrange(key, 0, count - 1, withscores=True)
        if len(rows) != count or any(not isinstance(m, str) for m, _ in rows):
            raise _error("Redis zset 读取不完整")
        members = sorted(member for member, _ in rows)
        scores = {member: score for member, score in rows}
        return {"members": members, "scores": {name: scores[name] for name in members}}

    def _redis_match(self, client, key, resource, expect):
        equals = expect.get("equals")
        if equals is not None and (
                not isinstance(equals, dict) or not equals or not set(equals) <= set(resource["read_fields"])):
            raise _error("Redis 观察字段未登记")
        values = self._redis_values(client, key, resource)
        if values is None:
            return expect.get("absent") is True or expect.get("exists") is False
        if resource["data_type"] == "hash":
            actual = {name: values.get(name, _MISSING) for name in (equals or ())}
            if any(value is _MISSING for value in actual.values()):
                # 原字段不存在的哈希不允许把缺失字段与 null 期望混淆。
                return False
            return _matches(actual, expect)
        return _matches(values, expect)

    @staticmethod
    def _redis_scalar(value, *, text=False):
        if type(value) in {str, int, float} and (not text or type(value) is str):
            if isinstance(value, float) and not math.isfinite(value):
                raise _error("Redis 值必须是有限标量")
            return str(value)
        raise _error("Redis 写入值须为已登记标量")

    @staticmethod
    def _redis_written(resource, values):
        data_type = resource["data_type"]
        if data_type == "string":
            return {"value": ComponentSession._redis_scalar(values.get("value"), text=True)}
        if data_type == "list":
            items = values.get("items")
            if not isinstance(items, list) or not items:
                raise _error("Redis list 准备需要非空 items 列表")
            return {"items": [ComponentSession._redis_scalar(item) for item in items]}
        if data_type == "set":
            members = values.get("members")
            if not isinstance(members, list) or not members:
                raise _error("Redis set 准备需要非空 members 列表")
            normalized = [ComponentSession._redis_scalar(item) for item in members]
            if len(set(normalized)) != len(normalized):
                raise _error("Redis set 准备不能含重复成员")
            return {"members": sorted(normalized)}
        if data_type == "zset":
            members, scores = values.get("members"), values.get("scores")
            if (not isinstance(members, list) or not members or any(not isinstance(item, str) for item in members)
                    or len(set(members)) != len(members)):
                raise _error("Redis zset 准备需要非空唯一字符串 members")
            if (not isinstance(scores, Mapping) or set(scores) != set(members) or any(
                    type(score) not in {int, float} or not math.isfinite(score) for score in scores.values())):
                raise _error("Redis zset 准备 scores 必须逐项为有限数值")
            return {"members": sorted(members), "scores": {name: float(scores[name]) for name in sorted(members)}}
        if data_type == "hash":
            if any(not isinstance(name, str) or name not in resource.get("write_fields", ())
                   or type(value) not in {str, int, float} for name, value in values.items()):
                raise _error("Redis hash 准备字段或值未授权")
            return {name: ComponentSession._redis_scalar(value) for name, value in values.items()}
        raise _error("Redis 数据类型不支持")

    @staticmethod
    def _redis_build(pipe, key, state):
        data_type = state["type"]
        if data_type == "string":
            pipe.set(key, state["value"])
        elif data_type == "hash":
            if state["hash"]:
                pipe.hset(key, mapping=state["hash"])
        elif data_type == "list":
            pipe.rpush(key, *state["items"])
        elif data_type == "set":
            pipe.sadd(key, *state["members"])
        elif data_type == "zset":
            for member in state["members"]:
                pipe.zadd(key, {member: state["scores"][member]})
        else:
            raise _error("Redis 状态类型不支持")

    def _redis_snapshot(self, client, key, resource):
        values = self._redis_values(client, key, resource)
        if values is None:
            return None
        data_type = resource["data_type"]
        if data_type == "hash":
            return {"type": data_type, "hash": values}
        return {"type": data_type, **values}

    def _redis_prepare(self, source_name, resource_name, source, resource, values, selector):
        key = self._redis_key(resource, selector, source)
        client = self._redis_client(source)
        data_type = resource["data_type"]
        if not isinstance(values, Mapping):
            raise _error("Redis 准备 values 必须为映射")
        _redis_payload_shape(resource, values, "write_fields")
        original_state = self._redis_snapshot(client, key, resource)
        if original_state is not None and not resource.get("allow_update", False):
            raise _error("Redis 目标已存在，未授权覆盖，请登记 allow_update")
        original = None
        if original_state is not None:
            ttl_ms = client.pexpiretime(key)
            now_ms = self._redis_now_ms(client)
            if isinstance(ttl_ms, int) and ttl_ms >= 0 and ttl_ms <= now_ms:
                # 读取后原值恰已过期，不能把它复活为准备后的恢复目标。
                original_state = None
            else:
                original = {"state": original_state, "ttl_ms": ttl_ms if isinstance(ttl_ms, int) else -1}
        desired_values = self._redis_written(resource, values)
        if data_type == "hash":
            merged = dict(original_state["hash"] if original_state is not None else {})
            merged.update(desired_values)
            written = {"type": "hash", "hash": merged}
        else:
            written = {"type": data_type, **desired_values}
        write_desired = dict(written)
        now_ms = self._redis_now_ms(client)
        if original and isinstance(original.get("ttl_ms"), int) and original["ttl_ms"] > now_ms:
            write_desired["expire_at"] = original["ttl_ms"]
        elif original and isinstance(original.get("ttl_ms"), int) and original["ttl_ms"] >= 0:
            # 准备前原值已过期；不把原值的过期点当作本次写入的有效期。
            write_desired = {"type": data_type, **desired_values}
        expected_state = dict(original_state) if original_state is not None else None
        if expected_state is not None:
            expected_state["expire_at"] = original["ttl_ms"] if original else -1
        if write_desired.get("expire_at") is not None:
            written["expire_at"] = write_desired["expire_at"]
        record = _Prepared(source_name, resource_name, "redis", "set", key, original, True,
                           original is None, None, written)
        self._begin(record)
        if not self._redis_compare_and_set(client, key, expected_state, write_desired,
                                            limit=self._redis_state_limit(resource)):
            raise _error("Redis 准备前状态已被并发修改，拒绝覆盖")
        actual = self._redis_snapshot(client, key, resource)
        if actual != {k: v for k, v in written.items() if k != "expire_at"}:
            raise _error("Redis 准备写入回查不符")
        return record

    def _redis_compare_and_set(self, client, key, expected, desired, *, limit=128):
        """WATCH 全量值并在响应窗口内核对后，再以 MULTI 原子替换。"""
        from redis.exceptions import WatchError
        with client.pipeline(transaction=True) as pipe:
            try:
                pipe.watch(key)
                data_type = (desired or expected)["type"]
                # 目标类型必须与资源声明相同；并发类型变化不能当作不存在。
                current_type = pipe.type(key)
                if current_type not in {"none", data_type}:
                    return False
                actual = self._redis_type_state(pipe, key, data_type, limit)
                expected_state = {k: v for k, v in expected.items() if k != "expire_at"} if expected else None
                if actual != expected_state:
                    return False
                if expected is not None and pipe.pexpiretime(key) != expected.get("expire_at", -1):
                    return False
                pipe.multi()
                if desired is None:
                    pipe.delete(key)
                else:
                    pipe.delete(key)
                    self._redis_build(pipe, key, {k: v for k, v in desired.items() if k != "expire_at"})
                    if desired.get("expire_at") is not None:
                        pipe.pexpireat(key, int(desired["expire_at"]))
                pipe.execute()
                return True
            except WatchError:
                return False
            finally:
                pipe.reset()

    @staticmethod
    def _redis_now_ms(client):
        """过期判断以 Redis 服务器时钟为准，避免宿主机时钟偏移误判自然过期。"""
        seconds, microseconds = client.time()
        return int(seconds) * 1000 + int(microseconds) // 1000

    @staticmethod
    def _redis_state_limit(resource):
        return int(resource.get("max_items", 65536 if resource["data_type"] == "string" else 128))

    @staticmethod
    def _redis_type_state(client, key, data_type, limit=128):
        actual = client.type(key) if client.exists(key) else None
        if actual is None:
            return None
        if actual != data_type:
            raise _error("Redis 实际键类型与资源声明不符")
        if data_type == "string":
            return {"type": "string", "value": client.get(key)}
        if data_type == "hash":
            if client.hlen(key) > limit:
                raise _error("Redis hash 字段数超过登记上限")
            return {"type": "hash", "hash": client.hgetall(key)}
        if data_type == "list":
            if client.llen(key) > limit:
                raise _error("Redis list 长度超过登记上限")
            return {"type": "list", "items": client.lrange(key, 0, -1)}
        if data_type == "set":
            if client.scard(key) > limit:
                raise _error("Redis set 成员数超过登记上限")
            return {"type": "set", "members": sorted(client.smembers(key))}
        if client.zcard(key) > limit:
            raise _error("Redis zset 成员数超过登记上限")
        rows = client.zrange(key, 0, -1, withscores=True)
        members = sorted(member for member, _ in rows)
        scores = {member: score for member, score in rows}
        return {"type": "zset", "members": members, "scores": {name: scores[name] for name in members}}

    def _redis_restore(self, item, source, resource):
        client = self._redis_client(source)
        limit = self._redis_state_limit(resource)
        actual = self._redis_type_state(client, item.key, resource["data_type"], limit)
        original = item.original or {}
        prior = original.get("state") if original else None
        written = item.written
        ttl_ms = original.get("ttl_ms", -1) if original else -1
        now_ms = self._redis_now_ms(client)
        original_expired = bool(original) and isinstance(ttl_ms, int) and 0 <= ttl_ms <= now_ms
        if actual is None:
            if original_expired:
                # 原值到期且本次写入也按继承的绝对过期点自然消失；不复活任何值。
                self._record({"source": item.source, "resource": item.resource, "step_id": None},
                             "verify", "passed")
                return
            raise _error("Redis 本次写入值已消失，无法证明归属或完成恢复")
        if original:
            if original_expired:
                # 原键已自然过期：只允许清理仍属于本次写入的值，不复活原值。
                if actual != {k: v for k, v in written.items() if k != "expire_at"}:
                    raise _error("Redis 原值到期后键被其他操作重新创建，拒绝覆盖")
                if not self._redis_compare_and_set(client, item.key, written, None, limit=max(limit, 65536)):
                    raise _error("Redis 本次写入值已被他改，拒绝清理")
                if client.exists(item.key):
                    raise _error("Redis 过期清理回查仍存在")
                self._record({"source": item.source, "resource": item.resource, "step_id": None},
                             "verify", "passed")
                return
            else:
                desired = dict(prior)
                if isinstance(ttl_ms, int) and ttl_ms > 0:
                    desired["expire_at"] = ttl_ms
        else:
            desired = None
        if not self._redis_compare_and_set(client, item.key, written, desired, limit=max(limit, 65536)):
            raise _error("Redis 本次写入值已被他改或类型变化，拒绝恢复")
        actual = self._redis_type_state(client, item.key, resource["data_type"], limit)
        if desired is None and actual is not None:
            raise _error("Redis 清理回查仍存在")
        if desired is not None and actual != {k: v for k, v in desired.items() if k != "expire_at"}:
            raise _error("Redis 恢复回查不符")
        self._record({"source": item.source, "resource": item.resource, "step_id": None}, "verify", "passed")

    def _redis_delete_explicit(self, source, resource, selector):
        key = self._redis_key(resource, selector, source)
        client = self._redis_client(source)
        desired = None
        original = self._redis_snapshot(client, key, resource)
        if original is not None:
            # 显式删除没有准备快照，无法核对归属；拒绝把清理当任意删除。
            raise _error("Redis 显式删除缺少本次准备的资源句柄或归属快照")
        self._record({"source": source, "resource": resource, "step_id": None}, "verify", "passed")

    # ---------- Elasticsearch ----------
    def _es_request(self, source, method, path, *, body=None, content_type="application/json"):
        urls = source.get("urls")
        if not isinstance(urls, list) or not urls:
            raise _error("Elasticsearch 来源缺少已解析的 urls")
        import urllib.request
        import urllib.error
        headers = {"Content-Type": content_type}
        if source.get("api_key"):
            headers["Authorization"] = f"ApiKey {source['api_key']}"
        elif source.get("username") is not None:
            import base64
            headers["Authorization"] = "Basic " + base64.b64encode(
                f"{source['username']}:{source.get('password', '')}".encode()).decode()
        last = None
        for base in urls:
            if not isinstance(base, str) or not base.startswith(("http://", "https://")):
                raise _error("Elasticsearch 目标无效")
            url = base.rstrip("/") + path
            req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                         headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=source.get("timeout_seconds", 10)) as response:
                    raw = response.read()
                    result = json.loads(raw) if raw else {}
                    if not isinstance(result, dict):
                        raise _error("Elasticsearch 响应格式无效")
                    return response.status, result
            except urllib.error.HTTPError as exc:
                content = exc.read()
                if exc.code == 404:
                    return 404, {}
                try:
                    result = json.loads(content) if content else {}
                    return exc.code, result if isinstance(result, dict) else {}
                except ValueError:
                    return exc.code, {}
            except DevflowError:
                raise
            except Exception as exc:
                last = exc
        del last
        raise _error("Elasticsearch 请求失败")

    def _es_selector_value(self, resource, selector):
        id_field = resource["id_field"]
        if not isinstance(selector, dict) or not selector:
            raise _error("Elasticsearch selector 不能为空")
        allowed = {"_id"} if id_field == "_id" else {id_field}
        if set(selector) != allowed:
            raise _error("Elasticsearch selector 必须只提供已登记的唯一标识字段")
        value = selector[next(iter(allowed))]
        if type(value) not in {str, int, float} or isinstance(value, bool):
            raise _error("Elasticsearch 定位值须为标量")
        if id_field == "_id" and (not isinstance(value, str) or not value or len(value) > 512):
            raise _error("Elasticsearch _id 无效")
        return value

    def _es_get(self, source, resource, doc_id):
        if not isinstance(doc_id, str) or not doc_id or len(doc_id) > 512:
            raise _error("Elasticsearch 文档 _id 无效")
        path = f"/{resource['index']}/_doc/{quote(doc_id, safe='')}"
        status, doc = self._es_request(source, "GET", path)
        if status == 404:
            return None
        if status != 200 or not isinstance(doc, dict) or doc.get("found") is False:
            raise _error("Elasticsearch 精确读取失败")
        source_doc = doc.get("_source")
        if not isinstance(source_doc, dict):
            raise _error("Elasticsearch 响应缺少文档来源")
        return {"_id": doc_id, "_source": _plain(source_doc),
                "_seq_no": doc.get("_seq_no"), "_primary_term": doc.get("_primary_term")}

    def _es_find(self, source, resource, selector):
        """按 _id 或唯一登记字段精确定位，并核对命中数为 0 或 1。"""
        value = self._es_selector_value(resource, selector)
        id_field = resource["id_field"]
        if id_field == "_id":
            return self._es_get(source, resource, value)
        # 唯一字段使用 term 精确查询并限制 size=2，拒绝模糊、通配和全量扫描。
        status, result = self._es_request(
            source, "POST", f"/{resource['index']}/_search",
            body={"size": 2, "track_total_hits": True, "query": {"term": {id_field: value}}})
        if status != 200:
            raise _error("Elasticsearch 精确查询失败")
        hits = result.get("hits")
        if not isinstance(hits, dict):
            raise _error("Elasticsearch 查询响应缺少 hits")
        total = hits.get("total")
        if isinstance(total, dict):
            if total.get("relation") not in {None, "eq"}:
                raise _error("Elasticsearch 查询命中总数不精确")
            total = total.get("value")
        rows = hits.get("hits")
        if (type(total) is not int or total < 0 or not isinstance(rows, list) or total != len(rows)
                or len(rows) > 1):
            raise _error("Elasticsearch 查询未唯一定位目标或命中总数不精确")
        if not rows:
            return None
        hit = rows[0]
        if not isinstance(hit, dict) or not isinstance(hit.get("_source"), dict) or not isinstance(hit.get("_id"), str):
            raise _error("Elasticsearch 查询命中缺少文档来源或 _id")
        source_doc = _plain(hit["_source"])
        if not _same(source_doc.get(id_field), value):
            raise _error("Elasticsearch 精确查询命中的唯一字段不符")
        return {"_id": hit["_id"], "_source": source_doc,
                "_seq_no": hit.get("_seq_no"), "_primary_term": hit.get("_primary_term")}

    def _es_observe(self, source, resource, selector, expect):
        found = self._es_find(source, resource, selector)
        if found is None:
            return expect.get("exists") is False or expect.get("absent") is True
        actual = dict(found["_source"])
        if resource["id_field"] == "_id":
            actual["_id"] = found["_id"]
        return _matches(actual, expect)

    @staticmethod
    def _es_version(doc):
        seq, term = doc.get("_seq_no"), doc.get("_primary_term")
        if type(seq) is not int or type(term) is not int or seq < 0 or term < 0:
            raise _error("Elasticsearch 缺少可用于条件写入的版本字段")
        return f"?if_seq_no={seq}&if_primary_term={term}"

    def _es_prepare(self, source_name, resource_name, source, resource, values, selector):
        values = _plain(values or {})
        if not isinstance(values, dict):
            raise _error("Elasticsearch 准备值必须是映射")
        id_field = resource["id_field"]
        body = dict(values)
        if _ES_OWNER in body:
            raise _error("Elasticsearch 准备值使用了保留字段")
        if id_field == "_id":
            doc_id = body.pop("_id", None) or uuid4().hex
            if not isinstance(doc_id, str) or not doc_id or len(doc_id) > 512:
                raise _error("Elasticsearch 文档 _id 无效")
            found = self._es_get(source, resource, doc_id)
        else:
            unique_key = body.get(id_field)
            if type(unique_key) not in {str, int, float} or isinstance(unique_key, bool):
                raise _error("Elasticsearch 准备值缺少已登记唯一字段")
            found = self._es_find(source, resource, {id_field: unique_key})
            doc_id = uuid4().hex if found is None else found["_id"]
        if found is not None:
            if not resource.get("allow_update", False):
                raise _error("Elasticsearch 目标已存在，未授权覆盖既有文档")
            if found["_source"].get(_ES_OWNER) != self.run_id:
                raise _error("Elasticsearch 既有文档不能证明属于本次运行，拒绝修改")
        original = None if found is None else {
            "_source": found["_source"], "_seq_no": found["_seq_no"], "_primary_term": found["_primary_term"]}
        written_body = {**body, _ES_OWNER: self.run_id}
        record = _Prepared(source_name, resource_name, "elasticsearch", "index", doc_id, original,
                           True, original is None, None, {"body": written_body})
        path = f"/{resource['index']}/_doc/{quote(doc_id, safe='')}"
        query = self._es_version(original) if original is not None else "?op_type=create"
        self._begin(record)
        status, result = self._es_request(source, "PUT", path + query, body=written_body)
        if status not in (200, 201):
            raise _error("Elasticsearch 写入失败")
        expected_result = "updated" if original is not None else "created"
        if result.get("result") not in {None, expected_result}:
            raise _error("Elasticsearch 写入结果不符")
        record.written = {"body": written_body, "_seq_no": result.get("_seq_no"),
                          "_primary_term": result.get("_primary_term")}
        # 写入前日志只有恢复意图；写入确认后立即补全本次写入值及版本，供中断后核对归属。
        self._write_journal(record)
        return record

    def _es_restore(self, item, source, resource):
        path = f"/{resource['index']}/_doc/{quote(item.key, safe='')}"
        current = self._es_get(source, resource, item.key)
        verify_op = {"source": item.source, "resource": item.resource, "step_id": None}
        original = item.original["_source"] if item.original is not None else None
        if current is None:
            if original is None:
                self._record(verify_op, "verify", "passed")
                return
            raise _error("Elasticsearch 原文档不可见，不能核实恢复，保留现场")
        if current["_source"].get(_ES_OWNER) != self.run_id:
            raise _error("Elasticsearch 文档归属不符或标记缺失，拒绝清理或覆盖")
        if original is not None and _plain(current["_source"]) == _plain(original):
            self._record(verify_op, "verify", "passed")
            return
        query = self._es_version(current)
        if original is None:
            status, result = self._es_request(source, "DELETE", path + query)
            if status != 200 or result.get("result") not in {None, "deleted"}:
                raise _error("Elasticsearch 清理失败或版本冲突")
            if self._es_get(source, resource, item.key) is not None:
                raise _error("Elasticsearch 清理回查仍存在")
        else:
            status, result = self._es_request(source, "PUT", path + query, body=original)
            if status not in (200, 201) or result.get("result") not in {None, "updated"}:
                raise _error("Elasticsearch 恢复失败或版本冲突")
            checked = self._es_get(source, resource, item.key)
            if checked is None or not _same(_plain(checked["_source"]), _plain(original)):
                raise _error("Elasticsearch 恢复回查不符")
        self._record(verify_op, "verify", "passed")

    def _es_delete_explicit(self, source, resource, selector):
        raise _error("Elasticsearch 显式删除缺少本次准备的归属证据，已拒绝")

    # ---------- Kafka ----------
    def _kafka_consumer(self, source, topic, partition):
        try:
            from kafka import KafkaConsumer  # type: ignore
        except ImportError:
            raise _error("缺少 Kafka 驱动 kafka-python") from None
        kwargs = self._kafka_options(source)
        kwargs.update(enable_auto_commit=False, group_id=None,
                      consumer_timeout_ms=int(source.get("timeout_seconds", 10) * 1000),
                      max_poll_records=int(source.get("max_poll_records", 100)),
                      auto_offset_reset="earliest")
        return KafkaConsumer(**kwargs)

    def _kafka_options(self, source):
        result = {"bootstrap_servers": [item.strip() for item in source["bootstrap_servers"].split(",")]}
        if source.get("security_protocol"):
            result["security_protocol"] = source["security_protocol"]
        if source.get("sasl_username"):
            result.update(sasl_mechanism="PLAIN", sasl_plain_username=source["sasl_username"],
                          sasl_plain_password=source.get("sasl_password"))
        for option, key in (("ssl_certfile", "ssl_certfile"), ("ssl_keyfile", "ssl_keyfile"),
                            ("ssl_ca_certs", "ssl_cafile")):
            if source.get(option):
                result[key] = self._tls_path(source[option])
        if source.get("ssl_check_hostname") is False:
            raise _error("Kafka 不允许关闭 TLS 主机名校验", ExitCode.UNAUTHORIZED)
        return result

    def _verify_kafka_brokers(self, source):
        """先读取元数据并核对每个返回的 broker，再开放业务 Topic 的连接。"""
        try:
            from kafka import KafkaAdminClient
        except ImportError:
            raise _error("缺少 Kafka 驱动 kafka-python") from None
        client = None
        allowed = set(source.get("allowed_targets") or [])
        try:
            client = KafkaAdminClient(request_timeout_ms=min(int(source.get("timeout_seconds", 10) * 1000), 120000),
                                      api_version=(0, 10, 0), **self._kafka_options(source))
            metadata = client.describe_cluster()
            brokers = metadata.get("brokers") if isinstance(metadata, dict) else None
            if not isinstance(brokers, list) or not brokers:
                raise _error("Kafka 元数据未返回任何 broker")
            for broker in brokers:
                target = f"{broker.get('host')}:{broker.get('port')}"
                if target not in allowed or not _broker_target(target):
                    raise _error("Kafka broker 元数据返回未登记目标，拒绝连接", ExitCode.UNAUTHORIZED)
        except DevflowError:
            raise
        except Exception:
            raise _error("Kafka 元数据读取失败") from None
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    def _verify_kafka_brokers_for_pending(self):
        for index, declaration in enumerate(self.declarations):
            if index < self.cursor:
                continue
            if declaration.get("action") != "observe":
                continue
            source = self.sources.get(declaration.get("source"))
            if isinstance(source, dict) and source.get("driver") == "kafka":
                self._verify_kafka_brokers(self._resolve_source(source))

    def _kafka_observe(self, source, resource, selector, expect):
        """按业务触发前记录的基线读取本次新增消息，满足数量或不存在断言。"""
        topic = resource["topic"]
        partition = resource.get("partition", 0)
        equals = expect.get("equals")
        consumer = self._kafka_consumer(source, topic, partition)
        try:
            from kafka import TopicPartition  # type: ignore
            tp = TopicPartition(topic, partition)
            baseline = getattr(self, "_active_kafka_baseline", None)
            if baseline is None:
                raise _error("Kafka 观察缺少业务触发前的派生基线，不能判定本次消息")
            consumer.assign([tp])
            consumer.seek(tp, baseline)
            count = 0
            observed = 0
            observed_offsets: list[int] = []
            limit = int(resource.get("max_messages", 1000))
            key_field = resource.get("key_field")
            expected_key = selector.get(key_field) if key_field else None
            deadline = time.monotonic() + float(expect.get("timeout_seconds", 0))
            if expect.get("absent") is True and float(expect.get("timeout_seconds", 0)) == 0:
                raise _error("Kafka 不存在断言必须声明完整观察窗口")
            while True:
                polled = consumer.poll(timeout_ms=200)
                for batch in polled.values():
                    for record in batch:
                        if getattr(record, "offset", baseline) < baseline:
                            continue
                        observed += 1
                        if observed > limit:
                            raise _error("Kafka 本轮新增消息超过登记的最大有界读取范围")
                        observed_offsets.append(int(record.offset))
                        try:
                            value = record.value
                            if isinstance(value, (bytes, bytearray)):
                                value = value.decode("utf-8")
                            if isinstance(value, str):
                                try:
                                    value = json.loads(value)
                                except ValueError:
                                    pass
                        except Exception:
                            continue
                        if key_field:
                            if expected_key is None:
                                continue
                            observed_key = record.key
                            if isinstance(observed_key, (bytes, bytearray)):
                                try:
                                    observed_key = observed_key.decode("utf-8")
                                except UnicodeError:
                                    observed_key = None
                            if not _same(observed_key, expected_key):
                                continue
                        if (not isinstance(value, dict) and equals is not None) or (
                                isinstance(equals, dict) and not all(_same(value.get(k), v) for k, v in equals.items())):
                            continue
                        count += 1
                        if expect.get("absent") is True:
                            break
                if expect.get("absent") is not True and "count" not in expect and count > 0:
                    break
                if time.monotonic() >= deadline:
                    break
            if expect.get("absent") is True:
                matched = count == 0
            elif "count" in expect:
                matched = count == int(expect["count"])
            else:
                matched = count >= 1
            self._kafka_evidence = {
                "observed_range": {"start_offset": baseline,
                                   "last_offset": max(observed_offsets, default=None),
                                   "records": observed, "matched": count},
                "timeout_seconds": float(expect.get("timeout_seconds", 0)),
                "interval_seconds": float(expect.get("interval_seconds", 0.2)),
            }
            return matched
        finally:
            consumer.close()

    def _kafka_prepare(self, source_name, resource_name, source, resource, values, selector):
        if resource.get("disposable") is not True:
            raise _error("Kafka 消息准备只允许登记为 disposable 的测试 Topic")
        try:
            from kafka import KafkaProducer  # type: ignore
        except ImportError:
            raise _error("缺少 Kafka 驱动 kafka-python") from None
        self._verify_kafka_brokers(source)
        kwargs = self._kafka_options(source)
        producer = KafkaProducer(**kwargs)
        key_field = resource.get("key_field")
        key = selector.get(key_field) if isinstance(selector, dict) and key_field else None
        if key is not None and (not isinstance(key, str) or not key):
            raise _error("Kafka 准备 selector 的关联键必须是非空字符串")
        payload = json.dumps(_plain(values), ensure_ascii=False).encode()
        try:
            future = producer.send(resource["topic"], payload, key=key.encode() if isinstance(key, str) else key,
                                   partition=resource.get("partition"))
            record = future.get(timeout=source.get("timeout_seconds", 10))
        finally:
            producer.close()
        item = _Prepared(source_name, resource_name, "kafka", "publish",
                         f"{record.topic}:{record.partition}:{record.offset}", None, False, False, None,
                         {"topic": record.topic, "partition": record.partition, "offset": record.offset})
        # 消息不可撤销，不写阻塞后续运行的恢复日志；留存由 finalize 的
        # verify/restoration=not_applicable 回执登记。
        self.prepared.append(item)
        return item

def _ref(value: Any) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def _matches(value: Any, expect: Any) -> bool:
    if not isinstance(expect, dict) or not expect:
        return False
    if expect.get("absent") is True:
        return False
    if expect.get("exists") is False:
        return False
    equals = expect.get("equals")
    if isinstance(equals, dict):
        if not isinstance(value, Mapping):
            return False
        for key, expected in equals.items():
            actual = value.get(key)
            if isinstance(expected, dict) and "equals" in expected:
                if not _matches(actual, expected):
                    return False
            elif not _same(actual, expected):
                return False
        return True
    return True


def _same(left: Any, right: Any) -> bool:
    # 断言不做字符串兜底，避免数值、布尔和文本的不同类型被误判相等。
    if type(left) in {int, float} and type(right) in {int, float}:
        # Redis zset 分值总是以浮点返回；业务 JSON 的整数与浮点数值仍按数值比较。
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def _select_row(conn, driver, resource, selector, columns):
    if not isinstance(selector, dict) or not selector:
        raise _error("SQL selector 不能为空")
    key_col = _name(resource["key_column"])
    if key_col not in selector:
        raise _error("SQL selector 必须包含主键列")
    allowed = set(resource.get("read_columns", [])) | {key_col}
    selected = [_q(c) for c in columns if c in allowed]
    if not selected:
        return None
    ph = "%s" if driver == "mysql" else "?"
    where = " AND ".join(f"{_q(c)} = {ph}" for c in selector)
    sql = f"SELECT {', '.join(selected)} FROM {_q(resource['table'])} WHERE {where} LIMIT 2"
    cur = conn.cursor()
    cur.execute(sql, tuple(_sql_param(v) for v in selector.values()))
    rows = cur.fetchall()
    if len(rows) > 1:
        raise _error("组件查询未唯一定位目标")
    if not rows:
        return None
    row = rows[0]
    if isinstance(row, dict):
        return dict(row)
    return {c: row[i] for i, c in enumerate(c for c in columns if c in allowed)}


def _sql_param(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return json.dumps(_plain(value), ensure_ascii=False)
    return value
