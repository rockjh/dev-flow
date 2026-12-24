"""只向本次预检绑定的 HTTP 目标发出请求。"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
METHODS = READ_METHODS | {"POST", "PUT", "PATCH", "DELETE"}
JSON_UNSET = object()
_NETWORK_ALLOWED: ContextVar[bool] = ContextVar("python_api_network_allowed", default=False)
_LIMIT = 8_000_000
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "proxy-authorization", "connection"}


@dataclass(frozen=True, repr=False)
class Response:
    """暴露断言所需的真实响应，避免对象 repr 打印正文。"""

    status_code: int
    headers: Mapping[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content)


def checked_path(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        raise ValueError("请求路径必须是绝对服务内路径")
    decoded = unquote(value, errors="strict")
    if (
        re.search(r"[\s\x00-\x1f\x7f?#\\]", value)
        or re.search(r"[\x00-\x1f\x7f?#\\]", decoded)
        or decoded.count("/") != value.count("/")
        or any(segment in {".", ".."} for segment in decoded.split("/"))
        or unquote(decoded) != decoded
        or re.search(r"%(?![a-fA-F0-9]{2})", value)
    ):
        raise ValueError("请求路径含不受支持的路径、转义或查询片段")
    return value


def checked_base_url(value: str) -> str:
    if not isinstance(value, str) or re.search(r"[\s\x00-\x1f\x7f\\?#]", value):
        raise ValueError("base_url 格式无效")
    parts = urlsplit(value)
    if (
        parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
        or parts.password is not None or parts.port == 0 or not parts.hostname.isascii()
        or (parts.path and not checked_path(parts.path))
    ):
        raise ValueError("base_url 必须是无凭据的 HTTP(S) 地址")
    return value.rstrip("/")


def merge_headers(base: Mapping[str, Any], override: Mapping[str, Any], omit: Any = ()) -> dict[str, str]:
    if isinstance(omit, str):
        raise ValueError("omit_headers 必须是头名集合")
    merged: dict[str, tuple[str, str]] = {}
    for source in (base, override):
        for name, value in source.items():
            if (
                not isinstance(name, str) or not _HEADER_NAME.fullmatch(name)
                or name.casefold() in _FORBIDDEN_HEADERS
                or not isinstance(value, (str, int, float)) or re.search(r"[\x00-\x1f\x7f]", str(value))
            ):
                raise ValueError("HTTP 头含不受支持的名称或值")
            merged[name.casefold()] = (name, str(value))
    for name in omit:
        merged.pop(name.casefold(), None)
    return dict(merged.values())


def _pairs(values: Any) -> list[tuple[str, Any]]:
    # 显式 null 在查询与表单里表示空值，JSON 则保留 null。
    return [(key, "" if value is None else value) for key, value in (
        values.items() if isinstance(values, Mapping) else values or ()
    )]


def _multipart(root: Path, data: Any, files: Mapping[str, Any]) -> tuple[bytes, str]:
    boundary = uuid4().hex
    pieces: list[bytes] = []

    def name(value: Any) -> str:
        if not isinstance(value, str) or not value or re.search(r'[\x00-\x1f\x7f"\\]', value):
            raise ValueError("multipart 名称含不安全字符")
        return value

    def append(disposition: str, content: bytes, mime: str = "") -> None:
        mime_header = f"Content-Type: {mime}\r\n" if mime else ""
        pieces.extend([f"--{boundary}\r\nContent-Disposition: form-data; {disposition}\r\n{mime_header}\r\n".encode(), content, b"\r\n"])

    for field, value in _pairs(data):
        append(f'name="{name(field)}"', str(value).encode())
    for field, source in files.items():
        if isinstance(source, (tuple, list)) and len(source) in (2, 3) and isinstance(source[1], bytes):
            filename, content = source[:2]
            mime = source[2] if len(source) == 3 else "application/octet-stream"
        elif isinstance(source, (str, Path)):
            relative = Path(source)
            candidate = root / relative
            file_path = candidate.resolve()
            fixture_root = root / "fixtures"
            parts = relative.parts
            workspace = (not relative.is_absolute() and len(parts) >= 5 and parts[0] in {"api", "scenarios"}
                         and parts[3] == "data" and re.fullmatch(r"[a-z_][a-z0-9_]*", parts[1])
                         and re.fullmatch(r"[a-z_][a-z0-9_]*" if parts[0] == "api" else r"[\w-]+", parts[2])
                         and ".." not in parts and not any(":" in part for part in parts)
                         and file_path == candidate and file_path.is_relative_to(root))
            legacy = fixture_root.resolve() == fixture_root and file_path.is_relative_to(fixture_root)
            if not (workspace or legacy) or not file_path.is_file() or workspace and file_path.stat().st_nlink != 1:
                raise ValueError("上传文件必须是业务包或场景包 data 目录或旧 QA fixtures 内的普通文件")
            with file_path.open("rb") as stream:
                content = stream.read(_LIMIT + 1)
            filename, mime = file_path.name, "application/octet-stream"
        else:
            raise ValueError("上传项必须是 fixtures 路径或文件名/字节对")
        if not isinstance(mime, str) or not re.fullmatch(r"[\w.+-]+/[\w.+-]+", mime, re.ASCII):
            raise ValueError("multipart MIME 类型无效")
        if len(content) > _LIMIT:
            raise ValueError("上传文件超过大小限制")
        append(f'name="{name(field)}"; filename="{name(filename)}"', content, mime)
    pieces.append(f"--{boundary}--\r\n".encode())
    return b"".join(pieces), f"multipart/form-data; boundary={boundary}"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def send(
    root: Path, base_url: str, method: str, path: str, *, timeout: float,
    params: Any, headers: dict[str, str], json_value: Any, data: Any, files: Any, signing: Any,
) -> Response:
    query = urlencode(_pairs(params), doseq=True)
    target = base_url + path + ("?" + query if query else "")
    content_type = ""
    if json_value is not JSON_UNSET:
        if files or data is not None:
            raise ValueError("JSON 请求不能同时携带 data 或 files")
        body = json.dumps(json_value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        content_type = "application/json"
    elif files:
        body, content_type = _multipart(root, data, files)
    elif isinstance(data, (str, bytes)):
        body = data.encode() if isinstance(data, str) else data
    elif data is not None:
        body = urlencode(_pairs(data), doseq=True).encode()
        content_type = "application/x-www-form-urlencoded"
    else:
        body = None
    if body is not None and len(body) > _LIMIT:
        raise ValueError("请求体超过大小限制")
    if content_type and (files or not any(name.casefold() == "content-type" for name in headers)):
        headers = merge_headers(headers, {"Content-Type": content_type})
    if signing:
        if not isinstance(signing, Mapping) or signing.get("algorithm") != "hmac-sha256":
            raise ValueError("签名必须声明受支持的 hmac-sha256 协议")
        key = signing.get("key")
        header = signing.get("header")
        fields = signing.get("fields")
        available = {"method": method.encode(), "path": path.encode(), "query": query.encode(), "body": body or b""}
        if not isinstance(key, str) or not key or not isinstance(fields, list) or not fields or any(
            not isinstance(field, str) or field not in available for field in fields
        ):
            raise ValueError("签名缺少有效密钥或协议字段顺序")
        separator = signing.get("separator", "\n")
        if not isinstance(separator, str):
            raise ValueError("签名分隔符必须是字符串")
        digest = hmac.new(key.encode(), separator.encode().join(available[field] for field in fields), hashlib.sha256)
        headers = merge_headers(headers, {header: digest.hexdigest()})
    outgoing = Request(target, data=body, method=method, headers=headers)
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    token = _NETWORK_ALLOWED.set(True)
    try:
        try:
            incoming = opener.open(outgoing, timeout=timeout)
        except HTTPError as response:
            incoming = response
        with incoming:
            content = incoming.read(_LIMIT + 1)
            if len(content) > _LIMIT:
                raise ValueError("响应体超过大小限制")
            return Response(incoming.code, incoming.headers, content)
    finally:
        _NETWORK_ALLOWED.reset(token)
