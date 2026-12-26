"""设计文档发现、解析与 OpenAPI 覆盖映射；设计文档仍是业务规则权威。"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

from .manifest_io import load_data
from .parse_openapi import _response_evidence, request_body_schema, seed_contract_cases


METHOD_PATH_RE = re.compile(
    r"(?im)^\s*(?:#{1,6}\s*)?(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\s+(`?/?[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%{}-]*`?)\s*$"
)


INLINE_METHOD_PATH_RE = re.compile(
    r"(?i)\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\s+"
    r"(?:\|\s*)?(?:(?:https?://[^/\s|]+))?(`?/?[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%{}-]+`?)"
)


TABLE_METHOD_PATH_RE = re.compile(
    r"(?i)\|\s*(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|TRACE)\s*\|\s*"
    r"(`?/?[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%{}-]+`?)"
)


PATH_PARAMETER_RE = re.compile(r"\{([^{}]+)\}")


DESIGN_VERSION_RE = re.compile(
    r"(?im)^\s*(?:api\s+version|design\s+version|接口版本|设计版本)\s*[:：=]\s*([A-Za-z0-9_.-]+)\s*$"
)


STATUS_ASSERTION_RE = re.compile(
    r"(?i)(?:status|state|状态)\s*(?:is|becomes?|changes?\s+to|=|:|为|变为|变成|更新为)?\s*"
    r"([A-Za-z][A-Za-z0-9_-]*)"
)


RESPONSE_FIELD_ASSERTION_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_.-])((?:data\.)?[A-Za-z][A-Za-z0-9_.-]*)\s*"
    r"(?:is|becomes?|=|:|为|是|等于|变为|变成)\s*"
    r"(true|false|null|none|[-+]?\d+(?:\.\d+)?|[A-Za-z][A-Za-z0-9_.-]*)\b"
)


EMPTY_DATA_RE = re.compile(
    r"(?i)(?:data|body|result|数据(?:体|字段)?|响应数据?)"
    r"\s*(?:为空|为空值|为 null|为 none|is\s+empty|is\s+null|is\s+none)"
)


MARKER_RE = {
    "rule_id": re.compile(r"(?im)^\s*(?:rule[_ ]?id|规则\s*id)\s*[:：]\s*([A-Za-z0-9_.:-]+)"),
    "business_code": re.compile(r"(?im)^\s*(?:business[_ ]?code|业务(?:错误)?码|错误码)\s*[:：=]\s*([^\s,，;；]+)"),
    "http_status": re.compile(r"(?im)^\s*(?:http[_ ]?status|HTTP\s*状态(?:码)?|status)\s*[:：=]\s*(\d{3})"),
    "state": re.compile(r"(?im)^\s*(?:state|状态|最终状态)\s*[:：=]\s*([^\s,，;；]+)"),
    "acceptance_status": re.compile(r"(?im)^\s*(?:acceptance[_ ]?status|接入状态)\s*[:：=]\s*([^\s,，;；]+)"),
    "final_status": re.compile(r"(?im)^\s*(?:final[_ ]?status|最终结果状态)\s*[:：=]\s*([^\s,，;；]+)"),
    "scenario": re.compile(r"(?im)^\s*(?:scenario|case|场景|用例)\s*[:：=]\s*([A-Za-z0-9_.-]+)"),
    "condition": re.compile(r"(?im)^\s*(?:condition|precondition|条件|前置条件)\s*[:：=]\s*(.+?)\s*$"),
    "request": re.compile(r"(?im)^\s*(?:request|请求)\s*[:：]\s*(.+?)\s*$"),
    "async": re.compile(r"(?im)^\s*(?:async|asynchronous|异步)\s*[:：=]\s*(\S+)\s*$"),
    "transition": re.compile(r"(?im)^\s*(?:transition|state[_ ]?transition|状态流转)\s*[:：=]\s*(.+?)\s*$"),
    "side_effect": re.compile(r"(?im)^\s*(?:side[_ ]?effect|副作用)\s*[:：=]\s*(.+?)\s*$"),
    "idempotency": re.compile(r"(?im)^\s*(?:idempotency|幂等)\s*[:：=]\s*(.+?)\s*$"),
    "retry": re.compile(r"(?im)^\s*(?:retry|重试)\s*[:：=]\s*(.+?)\s*$"),
    "concurrency": re.compile(r"(?im)^\s*(?:concurrency|并发|重复提交)\s*[:：=]\s*(.+?)\s*$"),
    "external_failure": re.compile(r"(?im)^\s*(?:external[_ ]?failure|外部系统失败)\s*[:：=]\s*(.+?)\s*$"),
    "flow": re.compile(r"(?im)^\s*(?:test[_ ]?flow|flow|测试流程|自动化流程)\s*[:：=]\s*(.+?)\s*$"),
}


ASSERTION_RE = re.compile(r"(?im)^\s*(?:assert|assertion|断言)\s*[:：]\s*(\$[^=:\s]+)\s*(?:=|equals|等于)\s*(.+?)\s*$")


ABSENT_ASSERTION_RE = re.compile(r"(?im)^\s*(?:assert\s+absent|absence|不存在)\s*[:：]\s*(\$[^\s]+)\s*$")


@dataclass(frozen=True)
class DesignDiscovery:
    files: tuple[Path, ...]
    candidates: tuple[Path, ...]
    hints: tuple[Path, ...]


CATALOG_DOCUMENT_MARKERS = ("总览", "overview", "catalog")


def _is_catalog_document(path: Path) -> bool:
    """Catalog documents list entries for navigation and are not design sections."""

    stem = path.stem.casefold()
    return any(marker in stem for marker in CATALOG_DOCUMENT_MARKERS)


def _markdown_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(
        path for pattern in ("*.md", "*.markdown")
        for path in root.rglob(pattern)
        if path.is_file() and ".git" not in path.parts and not _is_catalog_document(path)
    )


def _approved_exclusion(item: dict[str, Any]) -> bool:
    """An exclusion is never approved by omission."""

    if "approved" in item:
        return item.get("approved") is True
    return str(item.get("status", "")).strip().casefold() == "approved"


def _typed_value(value: str) -> Any:
    """Preserve reviewed YAML scalar/container types in generated assertions."""

    try:
        return yaml.safe_load(value)
    except yaml.YAMLError as exc:
        raise ValueError(str(exc)) from exc


def _flow_values(content: str, marker_errors: list[str]) -> list[dict[str, Any]]:
    """Read explicit reviewed flow declarations without inferring a workflow.

    A flow is intentionally a small YAML value embedded in the design section:
    ``Test Flow: {id: JOB_FLOW, steps: [{rule_id: JOB_ACCEPTED, capture: job_id,
    capture_path: $.jobId}, ...]}``. No endpoint or case is guessed when a
    step is incomplete.
    """

    declarations: list[dict[str, Any]] = []
    for match in MARKER_RE["flow"].finditer(content):
        try:
            value = _typed_value(match.group(1).strip())
        except ValueError as exc:
            marker_errors.append(f"invalid Flow mapping: {exc}")
            continue
        if isinstance(value, dict):
            declarations.append(value)
        elif isinstance(value, list):
            declarations.append({"steps": value})
        elif isinstance(value, str) and value.strip():
            declarations.append({"id": value.strip()})
        else:
            marker_errors.append("Flow must be a YAML object or step list")
    return declarations


def _instruction_hints(project_root: Path) -> list[Path]:
    hints: list[Path] = []
    for name in ("AGENTS.md", "README.md", "README", "README.txt"):
        path = project_root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except OSError:
            continue
        for raw in re.findall(r"(?im)(?:^|[`\s])((?:docs|doc|design)[/\\][^\s`),;]+)", text):
            candidate = (project_root / raw.replace("\\", "/")).resolve()
            if candidate.is_file() and candidate.suffix.lower() in {".md", ".markdown"}:
                hints.append(candidate)
            elif candidate.is_dir() and _markdown_files(candidate):
                hints.append(candidate)
    return list(dict.fromkeys(hints))


def discover(
    project_root: Path,
    *,
    design_roots: Iterable[Path] = (),
    design_files: Iterable[Path] = (),
) -> DesignDiscovery:
    """Find reviewed Markdown design sources in the prescribed order."""

    project_root = project_root.resolve()
    explicit_files = [path.resolve() for path in design_files]
    explicit_roots = [path.resolve() for path in design_roots]
    if explicit_files or explicit_roots:
        files = [path for path in explicit_files if path.is_file()]
        for root in explicit_roots:
            files.extend(_markdown_files(root))
        return DesignDiscovery(tuple(dict.fromkeys(files)), tuple(explicit_roots), tuple())

    hints = _instruction_hints(project_root)
    hinted_files = [path for path in hints if path.is_file()]
    hinted_roots = [path for path in hints if path.is_dir()]
    if hinted_files or hinted_roots:
        files = hinted_files[:]
        for root in hinted_roots:
            files.extend(_markdown_files(root))
        candidates = list(dict.fromkeys([*hinted_roots, *(path.parent for path in hinted_files)]))
        return DesignDiscovery(tuple(dict.fromkeys(files)), tuple(candidates), tuple(hints))

    roots = [
        project_root / "docs" / "design",
        project_root / "design",
        project_root / "docs" / "biz-flow",
    ]
    existing = [root for root in roots if root.is_dir() and _markdown_files(root)]
    files = [file for root in existing for file in _markdown_files(root)]
    return DesignDiscovery(tuple(dict.fromkeys(files)), tuple(existing), tuple())


REVIEW_PLACEHOLDER_RE = re.compile(r"review-[A-Za-z0-9_.-]+", re.IGNORECASE)


def _review_placeholders(value: Any) -> list[str]:
    """List review-* placeholders used by a generated case."""

    found: list[str] = []
    if isinstance(value, str):
        found.extend(match.group(0) for match in REVIEW_PLACEHOLDER_RE.finditer(value))
    elif isinstance(value, dict):
        for child in value.values():
            found.extend(_review_placeholders(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_review_placeholders(child))
    return list(dict.fromkeys(found))


def _clean_route(route: str) -> str:
    cleaned = route.strip("`'\"").rstrip(".,;:)\"'")
    # biz-flow 入口 ID 的处理器身份不属于 HTTP 路由。
    cleaned = re.split(r":(?:java|python|javascript|typescript|go|rust):", cleaned, maxsplit=1)[0]
    cleaned = re.split(r"[?#]", cleaned, maxsplit=1)[0]
    if cleaned and not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    if cleaned != "/":
        cleaned = cleaned.rstrip("/") or "/"
    return cleaned or "/"


_TABLE_HEADER_ALIASES = {
    "condition": {
        "业务条件", "条件", "businesscondition", "condition", "scenario",
    },
    "action": {
        "执行行为", "执行动作", "行为", "businessaction", "execution", "executionaction", "action",
    },
    "result": {
        "业务结果", "预期结果", "结果", "businessresult", "expectedresult", "result",
    },
}


_ACTIVE_THROW_RE = re.compile(
    r"(?i)(?:抛出|throw(?:s|ing)?|raises?|异常传播|向上抛|不捕获异常|未捕获异常)"
)


_FAILURE_BRANCH_RE = re.compile(
    r"(?i)(?:失败|拒绝|错误|异常|无效|不合法|缺失|为空|不存在|超时|拦截|未找到|非法|"
    r"失败响应|error|fail(?:ed|ure)?|invalid|reject(?:ed)?|denied|not\s+found|timeout)"
)


def _table_header_key(value: str) -> str:
    return re.sub(r"[\s`*_：:（）()]+", "", value).casefold()


def _table_cells(line: str) -> list[str] | None:
    stripped = line.strip()
    if not stripped.startswith("|") or stripped.count("|") < 3:
        return None
    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
    return cells if len(cells) >= 3 else None


def _business_table_rows(body: str, body_start: int) -> list[dict[str, Any]]:
    """Extract rows from an explicitly named three-column business table."""

    rows: list[dict[str, Any]] = []
    lines = body.splitlines(keepends=True)
    offsets: list[int] = []
    cursor = 0
    for line in lines:
        offsets.append(cursor)
        cursor += len(line)
    index = 0
    while index < len(lines):
        cells = _table_cells(lines[index])
        if cells is None:
            index += 1
            continue
        normalized = [_table_header_key(value) for value in cells[:3]]
        if not (
            normalized[0] in _TABLE_HEADER_ALIASES["condition"]
            and normalized[1] in _TABLE_HEADER_ALIASES["action"]
            and normalized[2] in _TABLE_HEADER_ALIASES["result"]
        ):
            index += 1
            continue
        index += 1
        while index < len(lines):
            row_cells = _table_cells(lines[index])
            if row_cells is None:
                break
            if all(re.fullmatch(r":?-{2,}:?", value.replace(" ", "")) for value in row_cells[:3]):
                index += 1
                continue
            condition, action = row_cells[:2]
            result = "|".join(row_cells[2:]).strip()
            quote = lines[index].strip()
            source_offset = body_start + offsets[index]
            evidence_refs = list(dict.fromkeys(
                re.findall(r"(?i)evidence:([A-Za-z0-9_.:-]+)", quote)
            ))
            combined = " ".join((condition, action, result))
            active_throw = bool(_ACTIVE_THROW_RE.search(combined))
            branch_kind = (
                "exception" if active_throw else
                "failure" if _FAILURE_BRANCH_RE.search(combined) else
                "normal"
            )
            rows.append({
                "condition": condition,
                "action": action,
                "result": result,
                "quote": quote,
                "offset": source_offset,
                "line_offset": offsets[index],
                "branch_kind": branch_kind,
                "active_throw": active_throw,
                "evidence_refs": evidence_refs,
            })
            index += 1
    return rows


_MERMAID_FENCE_RE = re.compile(r"(?ms)^[ \t]*```mermaid[^\n]*\n(.*?)^[ \t]*```[ \t]*$")


_SEQUENCE_HEADER_RE = re.compile(r"(?m)^\s*sequenceDiagram[ \t]*$")


_BIZ_ENTRY_RE = re.compile(r"(?m)^[ \t]*<!--[ \t]*biz-flow-entry:[ \t]*(.*?)[ \t]*-->")


_SEQUENCE_MESSAGE_RE = re.compile(r"^(\w+)\s*(-{1,2}>{1,2})[+-]?\s*(\w+)\s*:\s*(.+)$")


_EVIDENCE_REF_RE = re.compile(r"(?i)evidence:([A-Za-z0-9_.:-]+)")


def _diagram_label(text: str) -> str:
    return re.sub(r"<br\s*/?>", " ", text.split("%%", 1)[0], flags=re.I).strip()


def _branch_diagram_evidence(body: str, branch: dict[str, Any], path: Path, first_line: int) -> list[dict[str, Any]]:
    # 子流程各自先画图再列分支表，只读取当前表对应的时序图。
    offset = branch["line_offset"]
    diagram = next((match for match in reversed(list(_MERMAID_FENCE_RE.finditer(body, 0, offset)))
                    if _SEQUENCE_HEADER_RE.search(match[1])), None)
    if not diagram or re.search(r"(?m)^#{1,6}\s", body[diagram.end():offset]):
        return []
    actors = set(re.findall(r"(?m)^\s*actor\s+(\w+)", diagram[1]))
    depth = 0
    arms: list[dict[str, Any]] = []
    prelude: list[tuple[int, re.Match[str], str, list[str]]] = []
    pending_refs: list[str] = []
    arm = None
    for line_number, quote in enumerate(diagram[1].splitlines(), first_line + body.count("\n", 0, diagram.start(1))):
        if quote.lstrip().startswith("%%"):
            pending_refs.extend(_EVIDENCE_REF_RE.findall(quote))
            continue
        label = _diagram_label(quote)
        refs = pending_refs + _EVIDENCE_REF_RE.findall(quote)
        pending_refs = []
        keyword, _, condition = label.partition(" ")
        if keyword in {"alt", "opt", "loop", "par", "critical", "break", "rect"}:
            if depth == 0 and keyword == "alt":
                arm = {"condition": condition, "refs": set(refs), "messages": [], "complex": False}
                arms.append(arm)
            elif arm is not None:
                arm["complex"] = True
            depth += 1
        elif keyword == "else" and depth == 1 and arm is not None:
            arm = {"condition": condition, "refs": set(refs), "messages": [], "complex": False}
            arms.append(arm)
        elif label == "end":
            depth -= 1
            if depth == 0:
                arm = None
        elif message := _SEQUENCE_MESSAGE_RE.fullmatch(label):
            if depth == 0 and not arms:
                prelude.append((line_number, message, quote, refs))
            elif depth == 1 and arm is not None:
                arm["messages"].append((line_number, message, quote, refs))
    def normalized(condition: str) -> str:
        return re.sub(r"[\s`*]", "", condition).rstrip("：:。")

    matches = [arm for arm in arms if arm["condition"] and normalized(arm["condition"]) == normalized(branch["condition"])]
    if not matches and branch["evidence_refs"]:
        refs = set(branch["evidence_refs"])
        matches = [arm for arm in arms if refs.intersection(arm["refs"])]
    if len(matches) != 1 or matches[0]["complex"]:
        return []
    branch_messages = matches[0]["messages"]
    requests = [item for item in prelude + branch_messages
                if item[1][1] in actors and item[1][3] not in actors and not item[1][2].startswith("--")]
    if len(requests) != 1:
        return []
    req_line, request, *_ = requests[0]
    responses = [item for item in branch_messages if item[0] > req_line and item[1][1] == request[3]
                 and item[1][3] == request[1] and item[1][2].startswith("--")]
    if len(responses) != 1:
        responses = []
    return [
        {"source_kind": "design", "file": str(path), "line": line, "quote": quote.strip(), "message": message[4],
         "symbol": symbol, "confidence": "high", "evidence_refs": refs}
        for symbol, items in (("时序图中的入口请求", requests), ("时序图中的分支返回", responses))
        for line, message, quote, refs in items
    ]


def _natural_sentences(content: str) -> list[str]:
    # 仅把独立句号当作句界；响应路径如 ``data.success`` 不能被拆开。
    values = re.split(r"(?:\r?\n|(?<=[!?。！？；;])|\.(?=\s|$))", content)
    return [re.sub(r"\s+", " ", value).strip(" -*\t") for value in values if value.strip()]


def _semantic_fields(content: str) -> dict[str, Any]:
    """Extract only business facts stated in prose.

    This is intentionally a lossy candidate extractor.  It records the source
    sentence and leaves unsupported details unknown; OpenAPI still owns all
    transport shape and the generation gate decides whether a candidate is
    executable.
    """

    sentences = _natural_sentences(content)
    status_values = []
    for match in STATUS_ASSERTION_RE.finditer(content):
        value = match.group(1).strip()
        if value.casefold() not in {
            "is", "to", "and", "or", "from", "change", "changes", "changed",
            "become", "becomes", "became", "updated", "update",
        }:
            status_values.append(value)
    status_values = list(dict.fromkeys(status_values))
    http_statuses = []
    # 只有明确的 HTTP/状态码表述才能证明传输层状态码。
    # “返回 451 请勿重复提交”或“返回 355、356、357 对应的失败响应”等
    # 中文业务描述表达的是业务错误码；将这些数字当成 HTTP 状态码会凭空
    # 生成 OpenAPI 期望。
    for match in re.finditer(
        r"(?i)(?:\bHTTP(?:\s+status|\s+code)?\s*[:=]?\s*|\bHTTP\s*\u72b6\u6001(?:\u7801)?\s*(?:\u4e3a|\u4fdd\u6301|\u5747\u4e3a|\u662f|\u7b49\u4e8e|[:=])?\s*|\bstatus\s+code\s*[:=]\s*|\u72b6\u6001\u7801\s*[:=]?\s*)([1-5]\d{2})\b",
        content,
    ):
        http_statuses.append(int(match.group(1)))
    http_statuses = list(dict.fromkeys(http_statuses))
    transitions = [
        f"{match.group(1)} -> {match.group(2)}"
        for match in re.finditer(
            r"(?i)(?:from|由|从)\s*([A-Za-z][A-Za-z0-9_-]*|[\u3400-\u4dbf\u4e00-\u9fff]{1,24})\s*"
            r"(?:to|到|->|变为|变成)\s*([A-Za-z][A-Za-z0-9_-]*|[\u3400-\u4dbf\u4e00-\u9fff]{1,24})",
            content,
        )
    ]
    codes: list[Any] = []
    for match in re.finditer(
        r"(?i)(?:business\s+(?:error\s+)?code|error\s+code|业务(?:错误)?码)\s*(?:is|=|:|为)?\s*([A-Za-z0-9_.-]+)",
        content,
    ):
        raw = match.group(1).rstrip(".,;:)]}")
        try:
            codes.append(_typed_value(raw))
        except ValueError:
            codes.append(raw)
    # 业务文档中的公共错误码常直接写在结果描述里，不一定带“错误码”标签。
    codes.extend(
        match.group(0)
        for match in re.finditer(r"(?i)\b(?:MNO_TRAFFIC_\d+|REQUEST_INVALID)\b", content)
    )
    codes = list(dict.fromkeys(codes))
    def matching(*terms: str) -> list[str]:
        def searchable(sentence: str) -> str:
            # Endpoint names such as `/records/retry` must not turn an
            # otherwise ordinary operation into a retry/idempotency rule.
            return re.sub(r"(?:https?://|/)[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%{}-]*", " ", sentence).casefold()

        return [sentence for sentence in sentences if any(term in searchable(sentence) for term in terms)]

    preconditions = matching("precondition", "before", "when", "only if", "前置", "前提", "当")
    errors = matching("error", "fail", "failed", "reject", "invalid", "错误", "失败", "拒绝")
    request_meaning = matching(
        "request field", "request parameter", "payload", "business id", "业务标识", "请求字段", "请求参数"
    )
    side_effects = matching("side effect", "write", "persist", "database", "external call", "落库", "写入", "外部调用")
    negative_constraints = [
        sentence for sentence in side_effects
        if re.search(r"(?i)(?:\b(?:no|without|never|not|does not)\b|不会|不落库|不写入|不重复写入|不产生重复|无任何|不得)", sentence)
    ]
    idempotency = matching("idempotent", "duplicate", "repeat", "same key", "幂等", "重复")
    retries = matching("retry", "retries", "again", "重试")
    # “同时”单独出现时只是普通中文（例如“仅返回同时命中订单与筛选条件的明细”），
    # 不能作为并发证据；只有明确的并发动作才算并发。
    concurrency = matching(
        "concurrent", "parallel", "simultaneous", "并发",
        "同时提交", "同时请求", "同时调用", "同时处理", "同时执行", "同时发起",
    )
    # “最终”单独出现通常只是“最后/最终”的意思（例如“最终返回错误码 162012”），
    # 只有明确的异步表述才算异步。
    asynchronous = matching(
        "async", "asynchronous", "poll", "eventually", "异步", "轮询", "最终一致",
    )
    consistency = matching("consistent", "consistency", "atomic", "same transaction", "一致", "原子", "同一事务")
    success = matching("success", "successful", "completed", "created", "accepted", "成功", "完成", "创建")
    signals = [
        *preconditions, *request_meaning, *errors, *side_effects, *idempotency, *retries,
        *concurrency, *asynchronous, *consistency, *success, *status_values, *http_statuses, *codes,
    ]
    scenario = "business_error" if errors and not success else "success"
    if idempotency or retries or concurrency:
        scenario = "safety"
    assertions = [{"path": "$.status", "equals": value} for value in status_values]
    if codes:
        assertions.append({"path": "$.code", "equals": codes[0]})
    # 补充行为表、时序图消息和正文中直接出现的响应字段事实。只扫描
    # 明确描述返回/响应的句子，不把 evidence 注释、实现变量或条件值提升为断言。
    response_text = " ".join(
        sentence for sentence in sentences
        if re.search(r"(?i)(?:return|response|reply|result|返回|响应|应答|结果)", sentence)
    )
    for match in RESPONSE_FIELD_ASSERTION_RE.finditer(response_text):
        field = match.group(1)
        if field.casefold() in {"status", "state", "evidence"}:
            continue
        raw_value = match.group(2)
        try:
            value = _typed_value(raw_value)
        except ValueError:
            value = raw_value
        assertion = {"path": "$." + field, "equals": value}
        if assertion not in assertions:
            assertions.append(assertion)
    if EMPTY_DATA_RE.search(response_text):
        assertion = {"path": "$.data", "is_null": True}
        if assertion not in assertions:
            assertions.append(assertion)
    candidate_assertions: list[dict[str, Any]] = [
        {"kind": "response", "assertion": dict(assertion), "executable": True}
        for assertion in assertions
    ]
    for match in re.finditer(r"(?i)(?:does not return|without response field|不存在字段)\s*(\$\.[A-Za-z0-9_.-]+)", content):
        assertion = {"path": match.group(1).rstrip(".,;:)") , "exists": False}
        assertions.append(assertion)
        candidate_assertions.append({"kind": "response", "assertion": assertion, "executable": True})
    candidate_assertions.extend(
        {
            "kind": "negative_side_effect",
            "expectation": sentence,
            "observable_boundary": None,
            "executable": False,
        }
        for sentence in negative_constraints
    )
    candidate_assertions.extend(
        {
            "kind": "idempotency",
            "expectation": sentence,
            "request_count": 2,
            "executable": False,
        }
        for sentence in idempotency
    )
    candidate_assertions.extend(
        _retry_candidate_assertion(sentence)
        for sentence in retries
    )
    return {
        "preconditions": preconditions,
        "request_meaning": request_meaning,
        "success_results": success,
        "business_errors": errors,
        "side_effects": side_effects,
        "negative_constraints": negative_constraints,
        "idempotency": idempotency,
        "retries": retries,
        "concurrency": concurrency,
        "async_notes": asynchronous,
        "consistency": consistency,
        "states": status_values,
        "transitions": list(dict.fromkeys(transitions)),
        "assertions": assertions,
        "candidate_assertions": candidate_assertions,
        "business_codes": codes,
        "http_statuses": http_statuses,
        "scenario": scenario,
        "signals": signals,
    }


def _contract_response_assertions(endpoint: dict[str, Any], status: int) -> list[dict[str, Any]]:
    """Derive safe response facts from the endpoint's explicit response schema.

    Design text remains the business authority. This helper only fills an
    omitted observable response field when the frozen OpenAPI response already
    fixes it or declares its concrete shape. It never invents a business value.
    """

    responses = endpoint.get("responses", {}) if isinstance(endpoint, dict) else {}
    response = responses.get(str(status), responses.get(status, {})) if isinstance(responses, dict) else {}
    response = response if isinstance(response, dict) else {}
    content = response.get("content", {}) if isinstance(response.get("content"), dict) else {}
    media = next((item for item in content.values() if isinstance(item, dict)), {})
    schema = media.get("schema", {}) if isinstance(media.get("schema"), dict) else {}
    if not schema and isinstance(response.get("schema"), dict):
        schema = response["schema"]
    if not isinstance(schema, dict):
        return []

    def fixed(value_schema: Any) -> Any:
        if not isinstance(value_schema, dict):
            return None
        for key in ("const", "example", "default"):
            if key in value_schema:
                return copy.deepcopy(value_schema[key])
        values = value_schema.get("enum")
        return copy.deepcopy(values[0]) if isinstance(values, list) and len(values) == 1 else None

    def shape(value_schema: Any, path: str) -> list[dict[str, Any]]:
        if not isinstance(value_schema, dict):
            return []
        value = fixed(value_schema)
        if value is not None and not isinstance(value, (dict, list)):
            return [{"path": path, "equals": value}]
        value_type = str(value_schema.get("type", "")).casefold()
        if value_type == "array":
            assertion: dict[str, Any] = {"path": path, "type": "array"}
            items = value_schema.get("items")
            if isinstance(items, dict) and items.get("type"):
                assertion["items"] = {"type": str(items["type"])}
            return [assertion]
        if value_type:
            return [{"path": path, "type": value_type}]
        properties = value_schema.get("properties")
        if isinstance(properties, dict):
            for key in ("id", "resourceId", "records", "items", "list", "content", "data"):
                if key in properties:
                    nested = shape(properties[key], f"{path}.{key}")
                    if nested:
                        return nested
            return [{"path": path, "type": "object"}]
        return []

    properties = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
    assertions: list[dict[str, Any]] = []
    envelope = {"status", "state", "code", "errorCode", "success", "errorMsg", "message", "msg"}
    for key in ("status", "state", "code", "errorCode", "success"):
        if key in properties:
            value = fixed(properties[key])
            if value is not None:
                assertions.append({"path": f"$.{key}", "equals": value})
    for key, value_schema in properties.items():
        if key in envelope:
            continue
        details = shape(value_schema, f"$.{key}")
        if details:
            assertions.extend(details)
            break
    unique: list[dict[str, Any]] = []
    for assertion in assertions:
        if assertion not in unique:
            unique.append(assertion)
    return unique


def _retry_candidate_assertion(sentence: str) -> dict[str, Any]:
    """Normalize only retry facts that are stated without ambiguity."""

    lowered = sentence.casefold()
    assertion: dict[str, Any] = {
        "kind": "retry",
        "expectation": sentence,
        "executable": False,
    }
    state_matches = re.findall(
        r"(?i)(?:reset(?:s|ted)?(?:\s+the\s+step)?\s+to|set\s+to|重置为|置为|更新为|变为)\s*"
        r"([A-Za-z][A-Za-z0-9_-]*|[\u3400-\u4dbf\u4e00-\u9fff]{1,24})",
        sentence,
    )
    if state_matches:
        assertion["state_changes"] = [{
            "subject": (
                "first_failed_step"
                if "first failed" in lowered or "第一个失败" in sentence
                else "documented_retry_target"
            ),
            "to": state,
        } for state in dict.fromkeys(state_matches)]
    successful_steps = any(
        value in lowered for value in ("previous successful", "already successful", "successful steps")
    ) or any(value in sentence for value in ("前面成功", "之前成功", "已成功", "成功步骤"))
    not_reexecuted = any(
        value in lowered for value in ("not rerun", "not re-run", "do not execute again", "not execute again")
    ) or any(value in sentence for value in ("不重复执行", "不再执行"))
    if successful_steps and not_reexecuted:
        assertion["successful_steps_unchanged"] = True
        assertion["successful_steps_not_reexecuted"] = True
    return assertion


def _rule_id(path: Path, method: str, route: str, line: int, content: str) -> str:
    digest = hashlib.sha256(f"{path}:{method} {route}:{line}:{content}".encode("utf-8")).hexdigest()[:12]
    return "DESIGN-" + digest


def _unknown_design_id(item: dict[str, Any]) -> str:
    category = str(item.get("category") or "design_without_openapi")
    return "UNKNOWN-DESIGN-" + hashlib.sha256(
        (str(item.get("path", "")) + category).encode("utf-8")
    ).hexdigest()[:12]


def _inline_body_start(text: str, start: int) -> int:
    """Keep inline endpoint evidence to its containing sentence."""

    boundaries = [text.rfind(value, 0, start) for value in ("\n", ".", "。", "!", "！", "?", "？", ";", "；")]
    return max(boundaries, default=-1) + 1


def _ordered_endpoint_context(text: str, start: int) -> bool:
    """Return whether the endpoint is part of an explicitly ordered sequence."""

    line_start = text.rfind("\n", 0, start) + 1
    prefix = text[line_start:start]
    if re.search(
        r"(?i)^\s*(?:\d+[.)]|\|\s*\d+\s*\||[-*]\s*(?:\[[ xX]\]\s*)?(?:step\s*)?\d*|"
        r"step\s+\d+|curl\b|步骤\s*\d+|[^\r\n]*?(?:-->>|->>|--?>|=>))",
        prefix,
    ):
        return True
    return bool(re.search(
        r"(?i)(?:\b(?:first|second|then|next|after|finally|subsequently)\b|第一步|第二步|然后|随后|接着|最后)",
        prefix,
    ))


def _section_records(path: Path, *, include_inline: bool = True, text: str | None = None) -> list[dict[str, Any]]:
    if text is None:
        text = path.read_text(encoding="utf-8", errors="strict")
    # 时序图内还会引用下游 HTTP 路由，不能用它们截断本入口正文。
    route_text = _MERMAID_FENCE_RE.sub(
        lambda match: re.sub(r"[^\n]", " ", match[0]) if _SEQUENCE_HEADER_RE.search(match[1]) else match[0], text,
    )
    entries = list(_BIZ_ENTRY_RE.finditer(route_text))
    entry_bounds: dict[int, tuple[int, int]] = {}
    http_entries = []
    for index, entry in enumerate(entries):
        if not entry[1].startswith("url:"):
            continue
        operation = INLINE_METHOD_PATH_RE.match(route_text, entry.start(1) + len("url:"), entry.end(1))
        if not operation or not _clean_route(operation[2]):
            raise ValueError(f"无效的 biz-flow HTTP 入口标记，第 {text.count(chr(10), 0, entry.start()) + 1} 行")
        entry_bounds[operation.start()] = (entry.end(), entries[index + 1].start() if index + 1 < len(entries) else len(text))
        http_entries.append(operation)
    heading_matches = http_entries if entries else list(METHOD_PATH_RE.finditer(route_text))
    match_records: list[tuple[re.Match[str], bool]] = [(match, False) for match in heading_matches]
    if include_inline and not entries:
        inline_matches = [*INLINE_METHOD_PATH_RE.finditer(route_text), *TABLE_METHOD_PATH_RE.finditer(route_text)]
        seen_spans: set[tuple[int, int]] = set()
        seen_operations: list[tuple[int, int, str, str]] = []
        for match in sorted(inline_matches, key=lambda value: value.start()):
            if (match.start(), match.end()) in seen_spans:
                continue
            seen_spans.add((match.start(), match.end()))
            raw_route = match.group(2).strip("`'\"")
            # “v0”这类单独单词是正文，不是 API 路由。仅接受以“/”开头或
            # 至少包含一个路径分隔符的路由，覆盖 biz-flow 的“GET v0/admin/...”格式。
            if not raw_route.startswith("/") and "/" not in raw_route:
                continue
            operation = (match.group(1).upper(), _clean_route(raw_route))
            if any(
                existing_start <= match.start() < existing_end
                and existing_method == operation[0]
                and existing_path == operation[1]
                for existing_start, existing_end, existing_method, existing_path in seen_operations
            ):
                continue
            seen_operations.append((match.start(), match.end(), operation[0], operation[1]))
            if any(
                match.start() >= heading.start() and match.end() <= heading.end()
                for heading in heading_matches
            ):
                continue
            match_records.append((match, True))
    match_records.sort(key=lambda item: item[0].start())
    # 非结构化文档重复提及同一路由时，保留首次出现位置并避免截断正文。
    unique_records: list[tuple[re.Match[str], bool]] = []
    seen_record_operations: set[tuple[str, str]] = set()
    for match, inline in match_records:
        raw_route = match.group(2).strip("`'\"")
        if not entries and not raw_route.startswith("/") and "/" not in raw_route:
            continue
        operation = (match.group(1).upper(), _clean_route(raw_route))
        if not entries and operation in seen_record_operations:
            continue
        seen_record_operations.add(operation)
        unique_records.append((match, inline))
    match_records = unique_records
    records: list[dict[str, Any]] = []
    for section_index, (match, inline) in enumerate(match_records):
        method = match.group(1).upper()
        route = _clean_route(match.group(2))
        body_start = match.end()
        if inline:
            # Keep the sentence containing the endpoint as evidence.
            body_start = _inline_body_start(text, match.start())
        body_end = match_records[section_index + 1][0].start() if section_index + 1 < len(match_records) else len(text)
        if entries:
            body_start, body_end = entry_bounds[match.start()]
        body = text[body_start:body_end]
        branch_rows = _business_table_rows(body, body_start)
        rule_matches = list(MARKER_RE["rule_id"].finditer(body))
        chunks: list[tuple[str, str | None, int, dict[str, Any] | None]] = []
        if branch_rows:
            chunks.extend(
                (
                    row["quote"],
                    None,
                    int(row["offset"]),
                    row,
                )
                for row in branch_rows
            )
        elif len(rule_matches) <= 1:
            chunks.append((body.strip(), rule_matches[0].group(1) if rule_matches else None, body_start, None))
        else:
            preamble = body[:rule_matches[0].start()].strip()
            for rule_index, rule_match in enumerate(rule_matches):
                end = rule_matches[rule_index + 1].start() if rule_index + 1 < len(rule_matches) else len(body)
                content = body[rule_match.start():end].strip()
                if preamble:
                    content = preamble + "\n" + content
                chunks.append((content, rule_match.group(1), body_start + rule_match.start(), None))
        section_title = f"{method} {route}"
        section_line = text[:match.start()].count("\n") + 1
        section_digest = hashlib.sha256(body.strip().encode("utf-8")).hexdigest()
        for rule_index, (content, rule_id, offset, branch) in enumerate(chunks):
            marker_errors: list[str] = []
            codes = []
            for value in MARKER_RE["business_code"].finditer(content):
                try:
                    codes.append(_typed_value(value.group(1).strip().rstrip(".,;:)]}")))
                except ValueError as exc:
                    marker_errors.append(f"invalid Business code: {exc}")
            statuses = [int(value.group(1)) for value in MARKER_RE["http_status"].finditer(content)]
            states = [value.group(1).strip() for value in MARKER_RE["state"].finditer(content)]
            acceptance = [value.group(1).strip() for value in MARKER_RE["acceptance_status"].finditer(content)]
            final = [value.group(1).strip() for value in MARKER_RE["final_status"].finditer(content)]
            scenario_match = MARKER_RE["scenario"].search(content)
            scenario = scenario_match.group(1).strip().casefold() if scenario_match else ""
            condition_match = MARKER_RE["condition"].search(content)
            async_match = MARKER_RE["async"].search(content)
            is_async = False
            if async_match:
                try:
                    async_value = _typed_value(async_match.group(1).strip())
                except ValueError as exc:
                    marker_errors.append(f"invalid Async value: {exc}")
                else:
                    if isinstance(async_value, bool):
                        is_async = async_value
                    else:
                        marker_errors.append("Async must be true or false")
            if not scenario:
                scenario = "success" if rule_index == 0 else (
                    "business_error"
                    if codes and str(codes[0]).casefold() not in {"0", "ok", "success"}
                    else "success"
                )
            assertions = []
            for assertion in ASSERTION_RE.finditer(content):
                try:
                    expected = _typed_value(assertion.group(2).strip())
                except ValueError as exc:
                    marker_errors.append(f"invalid Assert value for {assertion.group(1).strip()}: {exc}")
                    continue
                assertions.append({"path": assertion.group(1).strip(), "equals": expected})
            for assertion in ABSENT_ASSERTION_RE.finditer(content):
                assertions.append({"path": assertion.group(1).strip(), "exists": False})
            request_match = MARKER_RE["request"].search(content)
            request: dict[str, Any] | None = None
            if request_match:
                try:
                    parsed_request = _typed_value(request_match.group(1).strip())
                except ValueError as exc:
                    marker_errors.append(f"invalid Request mapping: {exc}")
                else:
                    if isinstance(parsed_request, dict):
                        request = parsed_request
                    else:
                        marker_errors.append("Request must be a YAML/JSON object")
            flows = _flow_values(content, marker_errors)
            semantic = _semantic_fields(content)
            if branch:
                # 行为表的执行行为列经常包含实现配置（例如
                # ``rollbackFor=Exception.class``）。响应断言只能来自业务结果
                # 列，避免把实现细节当成协议字段；其他语义事实仍保留整行。
                result_semantic = _semantic_fields(str(branch.get("result", "")))
                semantic["assertions"] = result_semantic["assertions"]
                semantic["candidate_assertions"] = [
                    item
                    for item in semantic["candidate_assertions"]
                    if not (isinstance(item, dict) and item.get("kind") == "response")
                ] + list(result_semantic["candidate_assertions"])
            explicit = bool(
                scenario_match or request_match or assertions or statuses or codes
                or any(MARKER_RE[name].search(content) for name in (
                    "condition", "async", "transition", "side_effect", "idempotency",
                    "retry", "concurrency", "external_failure", "flow",
                ))
            )
            if not explicit:
                scenario = semantic["scenario"]
                states = semantic["states"]
                statuses = semantic["http_statuses"]
                assertions = semantic["assertions"]
                codes = semantic["business_codes"]
                is_async = bool(semantic["async_notes"])
                if is_async and len(states) >= 2:
                    acceptance = [states[0]]
                    final = [states[-1]]
            if branch:
                scenario = "business_error" if branch["branch_kind"] in {"exception", "failure"} else "success"
                evidence_level = "explicit"
                condition = str(branch["condition"])
                derivation = "从已验收业务行为表逐行提取；未从文案推断未声明的请求或响应值。"
            else:
                condition = condition_match.group(1).strip() if condition_match else ""
                evidence_level = "explicit" if explicit else ("derived" if semantic["signals"] else "unknown")
                derivation = (
                    "Converted stated business sentences into candidate fields; no transport or business value was invented."
                    if not explicit and semantic["signals"] else ""
                )
            semantic_side_effects = semantic["side_effects"]
            semantic_idempotency = semantic["idempotency"]
            semantic_retries = semantic["retries"]
            semantic_concurrency = semantic["concurrency"]
            marker_side_effects = [value.group(1).strip() for value in MARKER_RE["side_effect"].finditer(content)]
            marker_idempotency = [value.group(1).strip() for value in MARKER_RE["idempotency"].finditer(content)]
            marker_retries = [value.group(1).strip() for value in MARKER_RE["retry"].finditer(content)]
            marker_concurrency = [value.group(1).strip() for value in MARKER_RE["concurrency"].finditer(content)]
            candidate_assertions = list(semantic["candidate_assertions"])
            for assertion in assertions:
                candidate = {"kind": "response", "assertion": dict(assertion), "executable": True}
                if candidate not in candidate_assertions:
                    candidate_assertions.append(candidate)
            title = (
                str(branch["condition"])[:120]
                if branch else rule_id or next(iter(_natural_sentences(content)), section_title)[:120]
            )
            branch_id = None
            if branch:
                branch_id = "BRANCH-" + hashlib.sha256(
                    f"{path}:{method}:{route}:{text[:offset].count(chr(10)) + 1}:{content}".encode("utf-8")
                ).hexdigest()[:12]
            records.append({
                "id": branch_id or rule_id,
                "method": method,
                "path": route,
                "title": title,
                "content": content,
                "scenario": scenario,
                "condition": condition,
                "business_codes": codes,
                "http_statuses": statuses,
                "states": states,
                "transitions": [value.group(1).strip() for value in MARKER_RE["transition"].finditer(content)] or semantic["transitions"],
                "side_effects": marker_side_effects or semantic_side_effects,
                "negative_constraints": semantic["negative_constraints"],
                "idempotency": marker_idempotency or semantic_idempotency,
                "retries": marker_retries or semantic_retries,
                "concurrency": marker_concurrency or semantic_concurrency,
                "external_failures": [value.group(1).strip() for value in MARKER_RE["external_failure"].finditer(content)],
                "async": is_async,
                "acceptance_statuses": acceptance,
                "final_statuses": final,
                "assertions": assertions,
                "candidate_assertions": candidate_assertions,
                "request": request,
                "request_declared": request_match is not None,
                "evidence_level": evidence_level,
                "derivation": derivation,
                "understanding": {
                    "preconditions": semantic["preconditions"],
                    "request_meaning": (
                        [{"request": request}] if isinstance(request, dict) else semantic["request_meaning"]
                    ),
                    "success_results": semantic["success_results"],
                    "business_errors": semantic["business_errors"],
                    "side_effects": semantic["side_effects"],
                    "idempotency": semantic["idempotency"],
                    "retries": semantic["retries"],
                    "concurrency": semantic["concurrency"],
                    "async": semantic["async_notes"],
                    "consistency": semantic["consistency"],
                    "negative_constraints": semantic["negative_constraints"],
                },
                "_flows": flows,
                "marker_errors": marker_errors,
                "section_line": section_line,
                "section_sha256": section_digest,
                "evidence": {
                    "source_kind": "design",
                    "file": str(path),
                    "symbol": title,
                    "line": text[:offset].count("\n") + 1,
                    "endpoint_scope": [f"{method} {route}"],
                    "confidence": "high",
                    "quote": content[:2000],
                    "evidence_level": evidence_level,
                },
                **({
                    "branch_kind": branch["branch_kind"],
                    "active_throw": branch["active_throw"],
                    "branch_condition": branch["condition"],
                    "branch_action": branch["action"],
                    "branch_result": branch["result"],
                    "branch_source_line": text[:offset].count("\n") + 1,
                    "branch_evidence_refs": branch["evidence_refs"],
                    "_diagram_evidence": _branch_diagram_evidence(body, branch, path, text.count("\n", 0, body_start) + 1),
                } if branch else {}),
                "_ordered": not entries and _ordered_endpoint_context(text, match.start()),
            })
    return records


def _explicit_exclusions(
    project_root: Path,
    files: Iterable[Path],
    qa_root: Path | None = None,
) -> list[dict[str, Any]]:
    qa_root = (qa_root or project_root / "qa").resolve()
    candidates = [
        project_root / "exclusions.yaml",
        qa_root / "constraints" / "exclusions.yaml",
        qa_root / "contracts" / "exclusions.yaml",
    ]
    modules = qa_root / "contracts" / "modules"
    if modules.is_dir():
        candidates.extend(modules.glob("*/exclusions.yaml"))
    candidates.extend(path.parent / "exclusions.yaml" for path in files)
    exclusions: list[dict[str, Any]] = []
    for path in dict.fromkeys(candidates):
        if not path.is_file():
            continue
        document = load_data(path)
        values = document.get("exclusions", []) if isinstance(document, dict) else []
        if isinstance(values, list):
            exclusions.extend(item for item in values if isinstance(item, dict))
    return exclusions


def _request_shape_errors(rule: dict[str, Any], endpoint: dict[str, Any]) -> list[str]:
    request = rule.get("request")
    if not isinstance(request, dict):
        return []
    errors: list[str] = []
    allowed = {
        "path", "path_parameters", "query", "headers", "body", "body_type",
        "content_type", "omit_common_headers",
    }
    unknown = sorted(str(key) for key in request if key not in allowed)
    if unknown:
        errors.append("unsupported request field(s): " + ", ".join(unknown))
    endpoint_path = str(endpoint.get("path", ""))
    if request.get("path") not in {None, "", endpoint_path}:
        errors.append(f"request.path must remain {endpoint_path}")
    parameters = [item for item in endpoint.get("parameters", []) if isinstance(item, dict)]
    for request_field, location in (("path_parameters", "path"), ("query", "query")):
        values = request.get(request_field)
        if not isinstance(values, dict):
            continue
        declared = {str(item.get("name")) for item in parameters if item.get("in") == location}
        undeclared = sorted(str(name) for name in values if str(name) not in declared)
        if undeclared:
            errors.append(f"request.{request_field} contains field(s) absent from OpenAPI: {', '.join(undeclared)}")
    headers = request.get("headers")
    if isinstance(headers, dict):
        declared_headers = {
            str(item.get("name", "")).casefold()
            for item in parameters if item.get("in") == "header" and item.get("name")
        }
        declared_headers.update(
            str(name).casefold()
            for name in endpoint.get("security_headers", [])
            if str(name).strip()
        )
        if endpoint.get("security"):
            declared_headers.update({"authorization", "cookie"})
        undeclared_headers = sorted(
            str(name) for name in headers if str(name).casefold() not in declared_headers
        )
        if undeclared_headers:
            errors.append(
                "request.headers contains field(s) absent from OpenAPI: "
                + ", ".join(undeclared_headers)
            )
    if "body" in request:
        body = endpoint.get("request_body")
        if not isinstance(body, dict) or not body:
            errors.append("request.body is not declared by OpenAPI")
    elif isinstance(request.get("body_type"), str) and request.get("body_type"):
        errors.append("request.body_type is declared without request.body")
    requested_media = str(request.get("content_type") or request.get("body_type") or "").strip()
    body = endpoint.get("request_body") if isinstance(endpoint.get("request_body"), dict) else {}
    content = body.get("content", {}) if isinstance(body.get("content"), dict) else {}
    if requested_media and content:
        normalized = requested_media.casefold()
        media_matches = {
            str(media).casefold() for media in content
            if str(media).casefold() == normalized
            or (normalized in {"json", "application/json"} and "json" in str(media).casefold())
            or (normalized in {"multipart", "multipart-form", "multipart/form-data"} and "multipart/form-data" in str(media).casefold())
            or (normalized in {"form", "form-urlencoded", "application/x-www-form-urlencoded"} and "x-www-form-urlencoded" in str(media).casefold())
            or (normalized in {"text", "text/plain"} and str(media).casefold().startswith("text/"))
            or (normalized in {"xml", "application/xml"} and "xml" in str(media).casefold())
            or (normalized == "file" and any(
                isinstance(value, dict)
                and isinstance(value.get("schema"), dict)
                and value["schema"].get("format") == "binary"
                for value in content.values()
            ))
        }
        if not media_matches:
            errors.append(f"request media type {requested_media} is absent from OpenAPI")
    if isinstance(body, dict) and "body" in request and request.get("body") is not None:
        media_name = next(iter(content), None)
        schema = content.get(media_name, {}).get("schema") if isinstance(media_name, str) else None
        if not isinstance(schema, dict):
            schema = body.get("schema") if isinstance(body.get("schema"), dict) else None
        if isinstance(schema, dict):
            errors.extend(_schema_request_errors(request["body"], schema, "request.body"))
    if isinstance(request, dict) and body.get("required") is True and "body" not in request:
        errors.append("request.body is required by OpenAPI")
    return errors


def _schema_request_errors(value: Any, schema: dict[str, Any], path: str) -> list[str]:
    """Reject reviewed request examples that contradict OpenAPI's shape."""

    errors: list[str] = []
    if value is None:
        if schema.get("nullable") is True or schema.get("type") == "null":
            return errors
        return [f"{path} is null but OpenAPI does not allow null"]
    expected = str(schema.get("type", "")).casefold()
    type_ok = {
        "object": isinstance(value, dict),
        "array": isinstance(value, list),
        "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "number": isinstance(value, (int, float)) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
    }
    if expected in type_ok and not type_ok[expected]:
        errors.append(f"{path} violates OpenAPI type {expected}")
        return errors
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        errors.append(f"{path} is outside the OpenAPI enum")
    if isinstance(value, str):
        if schema.get("minLength") is not None and len(value) < int(schema["minLength"]):
            errors.append(f"{path} is shorter than OpenAPI minLength {schema['minLength']}")
        if schema.get("maxLength") is not None and len(value) > int(schema["maxLength"]):
            errors.append(f"{path} is longer than OpenAPI maxLength {schema['maxLength']}")
        if schema.get("pattern"):
            try:
                if re.fullmatch(str(schema["pattern"]), value) is None:
                    errors.append(f"{path} violates the OpenAPI pattern")
            except re.error as exc:
                errors.append(f"OpenAPI pattern for {path} is invalid: {exc}")
        format_name = str(schema.get("format", "")).casefold()
        format_patterns = {
            "email": r"[^@\s]+@[^@\s]+\.[^@\s]+",
            "uuid": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}",
            "date": r"\d{4}-\d{2}-\d{2}",
            "date-time": r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})",
        }
        if format_name in format_patterns and re.fullmatch(format_patterns[format_name], value) is None:
            errors.append(f"{path} violates the OpenAPI {format_name} format")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if schema.get("minimum") is not None and value < schema["minimum"]:
            errors.append(f"{path} is below OpenAPI minimum {schema['minimum']}")
        if schema.get("maximum") is not None and value > schema["maximum"]:
            errors.append(f"{path} is above OpenAPI maximum {schema['maximum']}")
    if isinstance(value, dict):
        properties = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required", []) if isinstance(schema.get("required"), list) else []
        for name in required:
            if name not in value:
                errors.append(f"{path} is missing OpenAPI-required field {name}")
        if schema.get("additionalProperties") is False:
            for name in value:
                if name not in properties:
                    errors.append(f"{path}.{name} is absent from OpenAPI")
        for name, child in properties.items():
            if name in value and isinstance(child, dict):
                errors.extend(_schema_request_errors(value[name], child, f"{path}.{name}"))
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            errors.extend(_schema_request_errors(item, schema["items"], f"{path}[{index}]"))
    return errors


_NEGATIVE_DESIGN_SCENARIOS = {"business_error", "authentication", "authorization"}


_PROTOCOL_ERROR_STATUSES = {400, 422}


def _request_signature(request: dict[str, Any], endpoint: dict[str, Any]) -> str:
    normalized = {key: value for key, value in request.items() if not (
        key in {"query", "headers", "path_parameters", "omit_common_headers"} and value in ({}, [])
        or key == "path" and value == endpoint.get("path")
    )}
    if "body" in normalized and "content_type" not in normalized:
        media, _ = request_body_schema(endpoint)
        if media and "body_type" not in normalized:
            normalized["body_type"] = media
    return json.dumps(normalized, sort_keys=True, ensure_ascii=False)


def _error_envelope_status(section: dict[str, Any]) -> int | None:
    if section.get("scenario") in _NEGATIVE_DESIGN_SCENARIOS and isinstance(section.get("request"), dict):
        return next((code for code in section.get("http_statuses", []) if 200 <= code < 300), None)
    return None


def _error_envelope_code(section: dict[str, Any], endpoint: dict[str, Any], status: int) -> tuple[str, Any] | None:
    if section.get("http_statuses") != [status] or len(section.get("business_codes", [])) > 1:
        return None
    schema, example = _response_evidence(endpoint, status)
    assertions = section.get("assertions", [])
    reviewed = {}
    for assertion in assertions:
        path = assertion.get("path", "")
        if not re.fullmatch(r"\$\.[A-Za-z0-9_.-]+", path) or "equals" not in assertion:
            continue
        value = assertion["equals"]
        if path in reviewed and json.dumps(reviewed[path]) != json.dumps(value):
            return None
        reviewed[path] = value
    terms = {"code", "errorcode", "businesscode"}
    explicit = section.get("business_codes", [])
    if any(reviewed.get(field) is True for field in ("$.status", "$.success")):
        return None
    codes = []
    for path, value in reviewed.items():
        leaf = path.rsplit(".", 1)[1].casefold()
        is_code = leaf in terms or explicit and type(value) is type(explicit[0]) and value == explicit[0]
        if not is_code:
            continue
        if type(value) not in (str, int) or (isinstance(value, str) and not value.strip()):
            continue
        if explicit and (type(value) is not type(explicit[0]) or value != explicit[0]):
            return None
        codes.append((path, value))
    if len(codes) != 1:
        return None
    for path in {codes[0][0], *({"$.status", "$.success"} & reviewed.keys())}:
        value = reviewed[path]
        prop, observed = schema, example
        for component in path[2:].split("."):
            properties = prop.get("properties") if isinstance(prop, dict) else None
            prop = properties.get(component, {}) if isinstance(properties, dict) else {}
            observed = observed.get(component) if isinstance(observed, dict) else None
        if isinstance(prop, dict) and prop:
            if _schema_request_errors(value, prop, path) or "const" in prop and (
                type(value) is not type(prop["const"]) or value != prop["const"]
            ):
                return None
        elif type(value) is not type(observed) or value != observed:
            return None
    return codes[0]


def _normalize_flows(sections: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate explicit design flow declarations and bind them to rule IDs."""

    rules = {str(section.get("id")): section for section in sections if section.get("id")}
    declarations = [
        (str(section.get("id", "")), value)
        for section in sections
        for value in section.pop("_flows", [])
        if isinstance(value, dict)
    ]
    flows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: dict[str, str] = {}
    rule_flow: dict[str, str] = {}
    allowed_flow = {"id", "mode", "steps", "cleanup", "final_status", "data_transfer"}
    allowed_step = {"rule_id", "operation", "capture", "capture_path", "uses", "assert_absent"}
    for declaring_rule, declaration in declarations:
        unknown = sorted(str(key) for key in declaration if key not in allowed_flow)
        flow_id = str(declaration.get("id", "")).strip()
        label = flow_id or "<missing>"
        if unknown:
            errors.append(f"design flow {label} has unsupported field(s): {', '.join(unknown)}")
        if not flow_id or re.fullmatch(r"[A-Za-z0-9_.:-]+", flow_id) is None:
            errors.append("design Flow.id must be a non-empty stable identifier")
            continue
        mode = str(declaration.get("mode", "sequential")).strip().casefold()
        if mode != "sequential":
            errors.append(f"design flow {flow_id} mode {mode or '<empty>'} is not executable by the test runner")
        raw_steps = declaration.get("steps")
        if not isinstance(raw_steps, list) or len(raw_steps) < 2:
            errors.append(f"design flow {flow_id} must declare at least two ordered steps")
            continue
        if declaring_rule not in [str(item.get("rule_id")) for item in raw_steps if isinstance(item, dict)]:
            errors.append(f"design flow {flow_id} must include its declaring rule {declaring_rule}")
        steps: list[dict[str, Any]] = []
        captured: set[str] = set()
        referenced: set[str] = set()
        for index, raw_step in enumerate(raw_steps, start=1):
            if not isinstance(raw_step, dict):
                errors.append(f"design flow {flow_id} step {index} must be an object")
                continue
            unknown_step = sorted(str(key) for key in raw_step if key not in allowed_step)
            if unknown_step:
                errors.append(
                    f"design flow {flow_id} step {index} has unsupported field(s): {', '.join(unknown_step)}"
                )
            rule_id = str(raw_step.get("rule_id", "")).strip()
            operation = str(raw_step.get("operation", "")).strip().casefold()
            if not rule_id or rule_id not in rules:
                errors.append(f"design flow {flow_id} step {index} references unknown rule {rule_id or '<missing>'}")
            elif rule_id in referenced:
                errors.append(f"design flow {flow_id} repeats rule {rule_id}; use distinct reviewed rule IDs")
            elif rule_id in rule_flow and rule_flow[rule_id] != flow_id:
                errors.append(
                    f"design rule {rule_id} belongs to multiple flows: {rule_flow[rule_id]} and {flow_id}"
                )
            referenced.add(rule_id)
            rule_flow[rule_id] = flow_id
            if not operation:
                errors.append(f"design flow {flow_id} step {index} has no operation")
            raw_capture = raw_step.get("capture")
            capture_paths: dict[str, str] = {}
            if isinstance(raw_capture, dict):
                capture_paths = {str(name): str(path) for name, path in raw_capture.items()}
            elif isinstance(raw_capture, str) and raw_capture.strip():
                capture_paths = {raw_capture.strip(): str(raw_step.get("capture_path", ""))}
            elif raw_capture not in (None, [], {}):
                errors.append(f"design flow {flow_id} step {index} capture must map variable names to JSON paths")
            for name, path in capture_paths.items():
                if not name or not path.startswith("$"):
                    errors.append(
                        f"design flow {flow_id} step {index} capture {name or '<missing>'} needs a JSON path"
                    )
            raw_uses = raw_step.get("uses", [])
            uses = [raw_uses] if isinstance(raw_uses, str) else raw_uses if isinstance(raw_uses, list) else []
            uses = [str(value).strip() for value in uses if str(value).strip()]
            if raw_uses not in (None, [], "") and not isinstance(raw_uses, (str, list)):
                errors.append(f"design flow {flow_id} step {index} uses must be a string or list")
            missing = sorted(set(uses) - captured)
            if missing:
                errors.append(
                    f"design flow {flow_id} step {index} uses values before capture: {', '.join(missing)}"
                )
            rule = rules.get(rule_id, {})
            if uses and not set(uses).issubset(_request_variables(rule.get("request"))):
                missing_request = sorted(set(uses) - _request_variables(rule.get("request")))
                errors.append(
                    f"design flow {flow_id} step {index} request does not use captured value(s): "
                    + ", ".join(missing_request)
                )
            step: dict[str, Any] = {
                "rule_id": rule_id,
                "operation": operation,
                "business_assertions": list(rule.get("candidate_assertions", rule.get("assertions", []))),
            }
            if capture_paths:
                step["capture"] = list(capture_paths)
                step["capture_paths"] = capture_paths
            if uses:
                step["uses"] = uses
            if raw_step.get("assert_absent"):
                if not isinstance(raw_step["assert_absent"], str) or not raw_step["assert_absent"].startswith("$"):
                    errors.append(f"design flow {flow_id} step {index} assert_absent needs a JSON path")
                elif not any(
                    item.get("path") == raw_step["assert_absent"]
                    and (item.get("equals", object()) is None or item.get("exists") is False)
                    for item in rule.get("assertions", []) if isinstance(item, dict)
                ):
                    errors.append(
                        f"design flow {flow_id} step {index} has no design assertion for absent {raw_step['assert_absent']}"
                    )
                step["assert_absent"] = raw_step["assert_absent"]
            steps.append(step)
            captured.update(capture_paths)
        declared_transfer = declaration.get("data_transfer")
        if declared_transfer is not None and not isinstance(declared_transfer, list):
            errors.append(f"design flow {flow_id} data_transfer must be a list")
            declared_transfer = None
        normalized: dict[str, Any] = {
            "id": flow_id,
            "mode": mode,
            "source": "design",
            "design_rule_ids": [str(step.get("rule_id")) for step in steps],
            "steps": steps,
            "business_assertions": [
                assertion
                for step in steps
                for assertion in step.get("business_assertions", [])
                if isinstance(assertion, dict)
            ],
            "data_transfer": copy.deepcopy(declared_transfer) if declared_transfer is not None else [
                {"captures": step.get("capture_paths", {}), "uses": step.get("uses", [])}
                for step in steps
                if step.get("capture_paths") or step.get("uses")
            ],
        }
        last_rule = rules.get(str(steps[-1].get("rule_id")), {}) if steps else {}
        final_status = str(declaration.get("final_status", "")).strip()
        if not final_status:
            final_status = str((last_rule.get("final_statuses") or last_rule.get("states") or [""])[-1]).strip()
        if not final_status:
            final_status = next(
                (
                    str(item.get("assertion", {}).get("equals"))
                    for item in steps[-1].get("business_assertions", [])
                    if isinstance(item, dict)
                    and item.get("kind") == "response"
                    and str(item.get("assertion", {}).get("path", "")).casefold() == "$.status"
                    and "equals" in item.get("assertion", {})
                ),
                "",
            )
        if final_status:
            normalized["final_status"] = final_status
        cleanup = str(declaration.get("cleanup", "")).strip()
        methods = [str(rules.get(str(step.get("rule_id")), {}).get("method", "")).upper() for step in steps]
        if not cleanup and methods and all(method in {"GET", "HEAD", "OPTIONS"} for method in methods):
            cleanup = "not required: all flow operations are read-only"
        if not cleanup and any(method in {"POST", "PUT", "PATCH", "DELETE"} for method in methods):
            errors.append(f"design flow {flow_id} must declare a cleanup action for mutating operations")
        normalized["cleanup"] = cleanup
        fingerprint = repr(normalized)
        if flow_id in seen and seen[flow_id] != fingerprint:
            errors.append(f"conflicting design flow declarations for {flow_id}")
        elif flow_id not in seen:
            seen[flow_id] = fingerprint
            flows.append(normalized)
    return flows, errors


def _request_variables(value: Any) -> set[str]:
    if isinstance(value, str):
        return {item.strip() for item in re.findall(r"\{\{([^}]+)\}\}", value) if item.strip()}
    if isinstance(value, dict):
        return set().union(*(_request_variables(item) for item in value.values()), set())
    if isinstance(value, list):
        return set().union(*(_request_variables(item) for item in value), set())
    return set()


def _natural_flow_candidates(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn unlabelled ordered calls into auditable flow candidates.

    A candidate is executable when order, assertions, and data dependencies are
    explicit enough to run without inventing captures.  Otherwise it remains a
    concrete pending candidate.
    """

    grouped: dict[str, list[dict[str, Any]]] = {}
    for section in sections:
        grouped.setdefault(str(section.get("evidence", {}).get("file", "")), []).append(section)
    candidates: list[dict[str, Any]] = []
    for source, values in grouped.items():
        operations = []
        seen: set[str] = set()
        ordered_values = [item for item in values if item.get("_ordered") is True]
        if len(ordered_values) < 2:
            continue
        for item in sorted(ordered_values, key=lambda value: int(value.get("section_line", 0))):
            operation = f"{item.get('method')} {item.get('path')}"
            if operation in seen:
                continue
            seen.add(operation)
            operations.append(item)
        if len(operations) < 2:
            continue
        candidate_id = "FLOW-CANDIDATE-" + hashlib.sha256(
            f"{source}:{','.join(str(item.get('id')) for item in operations)}".encode("utf-8")
        ).hexdigest()[:12]
        unknown: list[str] = []
        for item in operations[1:]:
            if PATH_PARAMETER_RE.findall(str(item.get("path", ""))):
                unknown.append("step-to-step data transfer")
        if any(not item.get("assertions") for item in operations):
            unknown.append("business assertions")
        final_status = str((operations[-1].get("final_statuses") or operations[-1].get("states") or [""])[-1]).strip()
        if not final_status:
            unknown.append("final status")
        mutating = any(str(item.get("method", "")).upper() in {"POST", "PUT", "PATCH", "DELETE"} for item in operations)
        cleanup = ""
        if mutating:
            unknown.append("owned test-data isolation and cleanup action")
        else:
            cleanup = "not required: all ordered operations are read-only"
        can_generate = not unknown
        candidates.append({
            "id": candidate_id,
            "name": f"ordered design calls in {Path(source).name or 'design'}",
            "source": source,
            "evidence_level": "derived",
            "steps": [
                {
                    "order": index,
                    "rule_id": item.get("id"),
                    "operation": f"{item.get('method')} {item.get('path')}",
                    "business_assertions": list(item.get("assertions", [])),
                }
                for index, item in enumerate(operations, start=1)
            ],
            "data_transfer": [],
            "final_status": final_status,
            "cleanup": cleanup,
            "unknown": list(dict.fromkeys(unknown)),
            "can_generate": can_generate,
        })
    return candidates


def _path_shape(path: str) -> str:
    return PATH_PARAMETER_RE.sub("{}", str(path).rstrip("/")) or "/"


def _semantic_tokens(value: Any) -> set[str]:
    """Return conservative ASCII and CJK business-name tokens."""

    text = str(value or "").casefold()
    tokens = set(re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", text))
    for chunk in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]{2,}", text):
        tokens.add(chunk)
        tokens.update(chunk[index:index + 2] for index in range(len(chunk) - 1))
    return {token for token in tokens if token}


def _endpoint_semantic_tokens(endpoint: dict[str, Any]) -> set[str]:
    value = " ".join(
        str(endpoint.get(key) or "")
        for key in ("operation_id", "summary", "description", "path")
    )
    return _semantic_tokens(value)


def _semantic_operation_records(
    path: Path,
    text: str,
    endpoints: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Create semantic candidates when prose names an operation but no route.

    A candidate is accepted only for a unique token match. Ties and weak
    matches are returned as auditable unresolved mapping records instead of
    silently selecting an OpenAPI operation.
    """

    design_tokens = _semantic_tokens(text)
    scored = []
    for endpoint in endpoints:
        overlap = design_tokens & _endpoint_semantic_tokens(endpoint)
        if overlap:
            scored.append((len(overlap), endpoint, overlap))
    if not scored:
        return [], [{"category": "design_without_openapi", "path": str(path), "quote": text[:2000], "candidates": []}]
    best = max(score for score, _, _ in scored)
    winners = [(endpoint, overlap) for score, endpoint, overlap in scored if score == best]
    if best < 2:
        return [], [{"category": "design_without_openapi", "path": str(path), "quote": text[:2000], "candidates": []}]
    if len(winners) != 1:
        return [], [{
            "category": "multiple_candidates",
            "path": str(path),
            "quote": text[:2000],
            "candidates": [
                {"endpoint_id": str(endpoint.get("id", "")), "operation": f"{endpoint.get('method')} {endpoint.get('path')}"}
                for endpoint, _ in winners
            ],
        }]
    endpoint, overlap = winners[0]
    semantic = _semantic_fields(text)
    line = 1
    record = {
        "id": _rule_id(path, str(endpoint.get("method")), str(endpoint.get("path")), line, text),
        "method": str(endpoint.get("method", "")).upper(),
        "path": str(endpoint.get("path", "")),
        "title": next(iter(_natural_sentences(text)), str(endpoint.get("summary") or endpoint.get("operation_id") or "semantic candidate"))[:120],
        "content": text.strip(),
        "scenario": semantic["scenario"],
        "condition": " ".join(semantic["preconditions"][:1]),
        "business_codes": semantic["business_codes"],
        "http_statuses": semantic["http_statuses"],
        "states": semantic["states"],
        "transitions": semantic["transitions"],
        "side_effects": semantic["side_effects"],
        "negative_constraints": semantic["negative_constraints"],
        "idempotency": semantic["idempotency"],
        "retries": semantic["retries"],
        "concurrency": semantic["concurrency"],
        "external_failures": [],
        "async": bool(semantic["async_notes"]),
        "acceptance_statuses": [],
        "final_statuses": [],
        "assertions": semantic["assertions"],
        "candidate_assertions": semantic["candidate_assertions"],
        "request": None,
        "request_declared": False,
        "evidence_level": "derived" if semantic["signals"] else "unknown",
        "_semantic_candidate": True,
        "derivation": f"Unique semantic candidate matched OpenAPI tokens: {', '.join(sorted(overlap))}.",
        "understanding": {
            "preconditions": semantic["preconditions"],
            "request_meaning": semantic["request_meaning"],
            "success_results": semantic["success_results"],
            "business_errors": semantic["business_errors"],
            "side_effects": semantic["side_effects"],
            "idempotency": semantic["idempotency"],
            "retries": semantic["retries"],
            "concurrency": semantic["concurrency"],
            "async": semantic["async_notes"],
            "consistency": semantic["consistency"],
            "negative_constraints": semantic["negative_constraints"],
        },
        "_flows": [],
        "marker_errors": [],
        "section_line": line,
        "section_sha256": hashlib.sha256(text.strip().encode("utf-8")).hexdigest(),
        "evidence": {
            "source_kind": "design",
            "file": str(path),
            "symbol": "semantic candidate",
            "line": line,
            "endpoint_scope": [f"{endpoint.get('method')} {endpoint.get('path')}"],
            "confidence": "medium",
            "quote": text[:2000],
            "evidence_level": "derived" if semantic["signals"] else "unknown",
        },
    }
    return [record], []


def _merge_branch_diagram(section: dict[str, Any], endpoint: dict[str, Any]) -> list[str]:
    evidence = section.pop("_diagram_evidence", [])
    if not evidence:
        return []
    request_proof, *return_proofs = evidence
    request_label = request_proof["message"]
    section["diagram_evidence"] = [
        {**{key: value for key, value in proof.items() if key != "message"},
         "endpoint_scope": [f"{section['method']} {section['path']}"]}
        for proof in evidence
    ]
    operation = INLINE_METHOD_PATH_RE.search(request_label)
    if operation and (operation[1].upper(), _clean_route(operation[2])) != (section["method"], section["path"]):
        return ["时序图请求与当前分支的 OpenAPI 操作不一致"]
    issues = []
    used = []
    if not isinstance(section.get("request"), dict):
        request: dict[str, Any] = {}
        missing = []
        for parameter in endpoint.get("parameters", []):
            name = str(parameter.get("name", ""))
            location = parameter.get("in")
            field = {"query": "query", "path": "path_parameters"}.get(location)
            if not field or not name:
                continue
            values = set(re.findall(
                rf"(?<![\w.-]){re.escape(name)}\s*=\s*(`[^`\n]+`|\"[^\"\n]+\"|'[^'\n]+'|[A-Za-z0-9_.-]+)(?=$|[\s&`,，;；。])",
                request_label,
            ))
            if len(values) != 1:
                if location == "path" or parameter.get("required") or values:
                    missing.append(name)
                continue
            raw = next(iter(values)).strip("`")
            schema = parameter.get("schema") or {}
            value = raw.strip("\"'") if schema.get("type") in {None, "string"} else _typed_value(raw)
            if _schema_request_errors(value, schema, f"{field}.{name}"):
                missing.append(name)
                continue
            request.setdefault(field, {})[name] = value
        if missing:
            issues.append("时序图缺少与 OpenAPI 一致且唯一的输入值：" + "、".join(missing))
        elif request and not _request_shape_errors({"request": request}, endpoint):
            section["request"] = request
            section["understanding"]["request_meaning"] = [{"request": request}]
            used.append(request_proof)
    if return_proofs:
        proof = return_proofs[0]
        label = proof["message"]
        result = _semantic_fields(label)
        assertions = [{"path": "$." + match[1], "equals": _typed_value(match[2])}
                      for match in RESPONSE_FIELD_ASSERTION_RE.finditer(label)
                      if match[1].casefold() not in {"http", "evidence"}]
        if result["business_codes"] and not any(item["path"] == "$.code" for item in assertions):
            assertions.append({"path": "$.code", "equals": result["business_codes"][0]})
        expected = [*section["assertions"], *assertions]
        fields = ("http_statuses", "business_codes")
        if any(len(set(section[field]) | set(result[field])) > 1 for field in fields) or any(
            any(other["path"] == item["path"] and other != item for other in expected) for item in expected
        ):
            issues.append("业务分支表与时序图的响应状态、业务码或字段值存在冲突")
        elif assertions or result["http_statuses"]:
            for field in fields:
                section[field] = section[field] or result[field]
            for item in assertions:
                if item not in section["assertions"]:
                    section["assertions"].append(item)
                    section["candidate_assertions"].append({"kind": "response", "assertion": item, "executable": True})
            used.append(proof)
    for proof in used:
        section["branch_evidence_refs"] = list(dict.fromkeys([
            *section["branch_evidence_refs"], *proof["evidence_refs"],
        ]))
    if used:
        section["derivation"] += " 用同一入口的分支返回、入口请求和 OpenAPI 契约交叉核对。"
    return issues


def build_rules(
    project_root: Path,
    files: Iterable[Path],
    manifest: dict[str, Any],
    *,
    qa_root: Path | None = None,
    materials: dict[Path, bytes] | None = None,
    approved_exclusions: Iterable[dict[str, str]] = (),
) -> tuple[dict[str, Any], list[str]]:
    """Create auditable design rules and return blocking mapping errors."""

    project_root = project_root.resolve()
    files = tuple((path if materials is not None else path.resolve()) for path in files if not _is_catalog_document(path))
    sections: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []
    unresolved_documents: list[dict[str, Any]] = []
    endpoints = [item for item in manifest.get("endpoints", []) if isinstance(item, dict)]
    endpoint_keys = {
        f"{str(item.get('method', '')).upper()} {item.get('path')}": str(item.get("id", ""))
        for item in endpoints
    }
    explicit_operations: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for exclusion in approved_exclusions:
        if (not isinstance(exclusion, dict) or exclusion.keys() != {"method", "path", "reason"}
                or any(not isinstance(value, str) or not value.strip() for value in exclusion.values())):
            errors.append("外部排除必须明确指定 HTTP 方法、路径和原因")
            continue
        key = f"{exclusion['method'].upper()} {exclusion['path']}"
        if not endpoint_keys.get(key) or key in explicit_operations:
            errors.append(f"外部排除必须唯一匹配 OpenAPI 操作：{key}")
            continue
        explicit_operations[key] = {**exclusion, "method": exclusion["method"].upper(), "status": "approved"}
    endpoint_shape_keys: dict[tuple[str, str], list[str]] = {}
    if explicit_operations:
        for key in endpoint_keys:
            method, route = key.split(" ", 1)
            endpoint_shape_keys.setdefault((method, _path_shape(route)), []).append(key)

    for path in files:
        try:
            content = materials[path] if materials is not None else path.read_bytes()
            text = content.decode("utf-8")
            normalized = text.replace("\r\n", "\n").replace("\r", "\n")
            has_entries = bool(_BIZ_ENTRY_RE.search(normalized))
            marker_parsed = _section_records(path, include_inline=False, text=normalized)
            parsed = marker_parsed if has_entries else _section_records(path, text=normalized)
            if not parsed and not has_entries:
                parsed, semantic_unresolved = _semantic_operation_records(path, text, endpoints)
            else:
                semantic_unresolved = []
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            return {}, [f"cannot read design document {path}: {exc}"]
        marker_count = len({(item.get("method"), item.get("path"), item.get("section_line")) for item in marker_parsed})
        semantic_record_count = len(parsed) + len(semantic_unresolved)
        marker_operations = sorted({f"{item.get('method')} {item.get('path')}" for item in marker_parsed})
        semantic_operations = sorted({f"{item.get('method')} {item.get('path')}" for item in parsed})
        documents.append({
            "path": str(path),
            "sha256": hashlib.sha256(content).hexdigest(),
            "design_version": next((match.group(1) for match in DESIGN_VERSION_RE.finditer(text)), None),
            "sections": marker_count,
            "semantic_rules": semantic_record_count,
            "parser_gap": semantic_record_count > marker_count,
            "marker_operations": marker_operations,
            "semantic_operations": semantic_operations,
            "semantic_only_operations": sorted(set(semantic_operations) - set(marker_operations))
            or (["unmapped design prose"] if semantic_unresolved else []),
            "understanding": "unknown" if not parsed and not has_entries else (
                "semantic" if semantic_unresolved or any(item.get("evidence_level") != "explicit" for item in parsed) else "marker"
            ),
        })
        if not parsed and not has_entries:
            unresolved_documents.extend(
                semantic_unresolved
                or [{"path": str(path), "quote": text[:2000], "category": "design_without_openapi", "candidates": []}]
            )
        for item in parsed:
            operation = f"{item['method']} {item['path']}"
            if operation not in endpoint_keys:
                aliases = endpoint_shape_keys.get((item["method"], _path_shape(item["path"])), [])
                if len(aliases) == 1:
                    operation = aliases[0]
            if operation in explicit_operations:
                continue
            item["id"] = item["id"] or "DESIGN-" + hashlib.sha256(
                f"{path}:{item['method']} {item['path']}:{item.get('section_line')}:{item.get('section_sha256')}".encode("utf-8")
            ).hexdigest()[:12]
            sections.append(item)
    flows, flow_errors = _normalize_flows(sections)
    flow_candidates = _natural_flow_candidates(sections) if not flows else []
    for candidate in flow_candidates:
        if not candidate.get("can_generate"):
            continue
        flow_steps = [
            {
                "rule_id": step.get("rule_id"),
                "operation": str(step.get("operation", "")).casefold(),
                "business_assertions": [
                    {"kind": "response", "assertion": dict(item), "executable": True}
                    for item in step.get("business_assertions", [])
                    if isinstance(item, dict)
                ],
            }
            for step in candidate.get("steps", [])
        ]
        generated_flow = {
            "id": candidate.get("id"),
            "mode": "sequential",
            "source": "design",
            "design_rule_ids": [str(step.get("rule_id")) for step in flow_steps],
            "steps": flow_steps,
            "business_assertions": [
                assertion for step in flow_steps for assertion in step.get("business_assertions", [])
            ],
            "data_transfer": list(candidate.get("data_transfer", [])),
            "final_status": candidate.get("final_status", ""),
        }
        if candidate.get("cleanup"):
            generated_flow["cleanup"] = str(candidate.get("cleanup"))
        flows.append(generated_flow)
    endpoint_by_id = {str(item.get("id")): item for item in endpoints if item.get("id")}
    endpoint_shapes: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for endpoint in endpoints:
        endpoint_shapes.setdefault(
            (str(endpoint.get("method", "")).upper(), _path_shape(str(endpoint.get("path", "")))),
            [],
        ).append(endpoint)
    exclusions = _explicit_exclusions(project_root, files if materials is None else (), qa_root)
    exclusions.extend(explicit_operations.values())
    errors.extend(flow_errors)
    design_versions = {
        str(item.get("design_version")).strip()
        for item in documents
        if item.get("design_version") is not None and str(item.get("design_version")).strip()
    }
    if len(design_versions) > 1:
        errors.append("design documents declare conflicting versions: " + ", ".join(sorted(design_versions)))
    openapi_version = str(manifest.get("source", {}).get("api_version", "")).strip()
    if openapi_version and design_versions and openapi_version not in design_versions:
        errors.append(
            f"design/OpenAPI version conflict: design={','.join(sorted(design_versions))} OpenAPI={openapi_version}"
        )
    excluded_keys = {
        f"{str(item.get('method', '')).upper()} {item.get('path')}"
        for item in exclusions
        if _approved_exclusion(item) and item.get("reason") and item.get("method") and item.get("path")
    }
    for item in exclusions:
        if not _approved_exclusion(item):
            continue
        if not str(item.get("reason", "")).strip():
            errors.append("approved exclusion must include a reason")
            continue
        prefix = str(item.get("path_prefix", "")).strip()
        if prefix:
            method = str(item.get("method", "")).upper()
            for key in endpoint_keys:
                endpoint_method, endpoint_path = key.split(" ", 1)
                if endpoint_path.startswith(prefix) and (not method or method == endpoint_method):
                    excluded_keys.add(key)
    for item in exclusions:
        keys = []
        exact = f"{str(item.get('method', '')).upper()} {item.get('path')}"
        if exact in endpoint_keys:
            keys.append(exact)
        prefix = str(item.get("path_prefix", "")).strip()
        if prefix:
            method = str(item.get("method", "")).upper()
            keys.extend(
                key for key in endpoint_keys
                if key.split(" ", 1)[1].startswith(prefix) and (not method or key.startswith(method + " "))
            )
        endpoint_ids = list(dict.fromkeys(endpoint_keys[key] for key in keys))
        if endpoint_ids:
            item["endpoint_ids"] = endpoint_ids
            if len(endpoint_ids) == 1:
                item.setdefault("endpoint_id", endpoint_ids[0])
        elif _approved_exclusion(item) and str(item.get("reason", "")).strip():
            errors.append("approved exclusion does not match an OpenAPI endpoint")
    by_key: dict[str, list[dict[str, Any]]] = {}
    mapping: list[dict[str, Any]] = []
    mapped_endpoint_ids: set[str] = set()
    conflicting_operations: list[tuple[str, list[dict[str, Any]]]] = []
    conflicting_keys: set[str] = set()
    for section in sections:
        key = f"{section['method']} {section['path']}"
        by_key.setdefault(key, []).append(section)
        exact = endpoint_keys.get(key)
        aliases: list[dict[str, Any]] = []
        if not exact:
            aliases = endpoint_shapes.get((section["method"], _path_shape(section["path"])), [])
        if exact:
            category = "semantic_candidate" if section.get("_semantic_candidate") else "exact"
            endpoint_id = exact
            alias_map: dict[str, str] = {}
        elif len(aliases) == 1:
            category = "parameter_alias"
            endpoint_id = str(aliases[0].get("id"))
            design_names = PATH_PARAMETER_RE.findall(section["path"])
            openapi_names = PATH_PARAMETER_RE.findall(str(aliases[0].get("path")))
            alias_map = dict(zip(design_names, openapi_names))
        elif len(aliases) > 1:
            category = "multiple_candidates"
            endpoint_id = None
            alias_map = {}
        else:
            category = "design_without_openapi"
            endpoint_id = None
            alias_map = {}
        if endpoint_id:
            mapped_endpoint_ids.add(endpoint_id)
        section["_mapping"] = {
            "category": category,
            "design_operation": key,
            "openapi_operation": (
                f"{endpoint_by_id[endpoint_id].get('method')} {endpoint_by_id[endpoint_id].get('path')}"
                if endpoint_id in endpoint_by_id else None
            ),
            "endpoint_id": endpoint_id,
            "parameter_aliases": alias_map,
        }
        if category == "design_without_openapi":
            same_path_methods = [
                f"{item.get('method')} {item.get('path')}"
                for item in endpoints
                if str(item.get("path")) == section["path"]
                and str(item.get("method", "")).upper() != section["method"]
            ]
            if same_path_methods:
                section["_mapping"]["note"] = (
                    "HTTP method differs from OpenAPI candidates: " + ", ".join(same_path_methods)
                )
            elif any(
                _path_shape(str(item.get("path", ""))) == _path_shape(section["path"])
                for item in endpoints
            ):
                section["_mapping"]["note"] = "path structure is present only under a different OpenAPI operation"
        mapping.append({
            "rule_id": section.get("id"),
            **section["_mapping"],
        })
        if category == "design_without_openapi":
            errors.append(f"design contract drift: {key} is not present in OpenAPI")
        elif category == "multiple_candidates":
            errors.append(f"design operation {key} has multiple OpenAPI candidates")
    for key in endpoint_keys:
        endpoint_id = endpoint_keys[key]
        if endpoint_id not in mapped_endpoint_ids and key not in excluded_keys:
            errors.append(f"missing design documentation for OpenAPI endpoint {key}")
    for key, values in by_key.items():
        fingerprints = {str(item.get("section_sha256", "")) for item in values}
        files_for_key = {str(item.get("evidence", {}).get("file", "")) for item in values}
        if len(fingerprints) > 1 and len(files_for_key) > 1:
            errors.append(f"conflicting design documents for {key}")
    rule_ids: set[str] = set()
    rules_by_id = {str(section["id"]): section for section in sections}
    rules = []
    manual_confirmations: list[dict[str, Any]] = []
    for key, values in by_key.items():
        fingerprints = {str(item.get("section_sha256", "")) for item in values}
        files_for_key = {str(item.get("evidence", {}).get("file", "")) for item in values}
        if len(fingerprints) > 1 and len(files_for_key) > 1:
            conflicting_operations.append((key, values))
            conflicting_keys.add(key)
    for key, values in conflicting_operations:
        first = values[0] if values else {}
        evidence = first.get("evidence") if isinstance(first.get("evidence"), dict) else {
            "source_kind": "design", "file": "design", "symbol": key, "line": 1,
            "endpoint_scope": [key], "confidence": "low",
        }
        conflict_id = "DESIGN-CONFLICT-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        manual_confirmations.append({
            "rule_id": conflict_id,
            "reasons": ["multiple selected design documents describe the same operation differently"],
            "evidence": evidence,
            "related_interface": key,
            "business_rule": conflict_id,
            "design_quote": "\n---\n".join(
                str(item.get("evidence", {}).get("quote", item.get("content", ""))[:1000])
                for item in values
            ),
            "current_derivation": "The operation is mapped, but the selected design documents disagree; no version was chosen.",
            "ambiguity": "The conflicting design descriptions may represent different contract versions or incompatible business expectations.",
            "impact": "The generator cannot choose a single business assertion, state, or side-effect expectation safely.",
            "options": [
                "select the authoritative design document/version",
                "merge the documents after resolving the conflict",
                "remove or explicitly exclude the obsolete document",
            ],
        })
    if len(design_versions) > 1 or (openapi_version and design_versions and openapi_version not in design_versions):
        first_document = documents[0] if documents else {"path": "design", "sha256": "0" * 64}
        version_id = "DESIGN-VERSION-CONFLICT"
        manual_confirmations.append({
            "rule_id": version_id,
            "reasons": ["design and contract versions cannot be matched uniquely"],
            "evidence": {
                "source_kind": "design", "file": str(first_document.get("path", "design")),
                "symbol": "version declaration", "line": 1, "endpoint_scope": ["design documents"],
                "confidence": "high", "quote": ", ".join(sorted(design_versions)),
                "evidence_level": "unknown",
            },
            "related_interface": "all versioned operations",
            "business_rule": version_id,
            "design_quote": ", ".join(sorted(design_versions)),
            "current_derivation": f"OpenAPI API version is {openapi_version or 'unspecified'}.",
            "ambiguity": "The documents and OpenAPI may describe different API versions.",
            "impact": "Endpoint mappings and business assertions may target the wrong contract version.",
            "options": ["select design documents for the OpenAPI version", "provide the matching OpenAPI contract"],
        })
    flows_by_rule: dict[str, list[dict[str, Any]]] = {}
    negative_body_requests: dict[str, set[str]] = {}
    for flow in flows:
        for step in flow.get("steps", []):
            flows_by_rule.setdefault(str(step.get("rule_id", "")), []).append(flow)
    for section in sections:
        section = dict(section)
        key = f"{section['method']} {section['path']}"
        section["endpoint_id"] = section.get("_mapping", {}).get("endpoint_id")
        section["mapping_category"] = section.get("_mapping", {}).get("category", "design_without_openapi")
        section["matched_operation"] = section.get("_mapping", {}).get("openapi_operation")
        section["parameter_aliases"] = section.get("_mapping", {}).get("parameter_aliases", {})
        confirmation_reasons: list[str] = []

        def require_confirmation(reason: str, *, blocking: bool = False) -> None:
            confirmation_reasons.append(reason)
            # 语义正文事实（缺少 Request/Assert/Flow 细节）只形成需评审的草稿证据，
            # 不应据此拒绝整个设计；结构问题（映射、冲突、标记或请求违规）仍是硬失败。
            if blocking:
                errors.append(f"design rule {section['id']} {reason}")

        if section["mapping_category"] in {"multiple_candidates", "design_without_openapi"}:
            require_confirmation(
                str(section.get("_mapping", {}).get("note") or "cannot uniquely match the design operation to an OpenAPI operation"),
                blocking=True,
            )
        if key in conflicting_keys:
            require_confirmation("multiple selected design documents describe this operation differently", blocking=True)
        if section.get("evidence_level") == "unknown":
            require_confirmation("design prose does not state enough business facts to form a safe expectation")

        if section["id"] in rule_ids:
            errors.append(f"duplicate design rule ID: {section['id']}")
        rule_ids.add(str(section["id"]))
        if section.get("scenario") not in {
            "success", "authentication", "authorization", "query", "business_error", "safety",
        }:
            require_confirmation("must declare a supported Scenario", blocking=True)
        endpoint = endpoint_by_id.get(str(section.get("endpoint_id")))
        if isinstance(endpoint, dict):
            for issue in _merge_branch_diagram(section, endpoint):
                require_confirmation(issue)
        else:
            section.pop("_diagram_evidence", None)
        envelope_status = _error_envelope_status(section)
        if isinstance(endpoint, dict) and envelope_status is not None:
            endpoint_id = str(section["endpoint_id"])
            if endpoint_id not in negative_body_requests:
                negative_body_requests[endpoint_id] = {
                    _request_signature(seed["request"], endpoint)
                    for seed in seed_contract_cases(endpoint, "full-matrix")
                    if seed["expected"]["http_status"] in _PROTOCOL_ERROR_STATUSES
                }
            envelope_matches_seed = _request_signature(section["request"], endpoint) in negative_body_requests[endpoint_id]
            envelope_code = _error_envelope_code(section, endpoint, envelope_status)
            if envelope_matches_seed and envelope_code is None:
                require_confirmation("设计必须给出唯一的 2xx 状态及 OpenAPI 已声明字段上的精确业务错误码")
            elif envelope_code is not None:
                code_path, code = envelope_code
                section["business_code_path"] = code_path
                section["business_codes"] = [code]
        else:
            envelope_matches_seed = False
        # 行为表/时序图有时只写“返回成功应答、列表或数据对象”，而不再重复
        # OpenAPI 已经明确声明的响应字段。把契约中固定的业务状态和响应形状
        # 合并进设计规则，避免把已有证据误报成缺少 Assert；不会为无固定值的
        # 业务结果猜测内容。
        if isinstance(endpoint, dict) and not section.get("assertions") and section.get("scenario") == "success":
            response_statuses = [
                int(value) for value in endpoint.get("responses", {})
                if str(value).isdigit() and 200 <= int(value) < 300
            ]
            if response_statuses:
                derived_assertions = _contract_response_assertions(endpoint, response_statuses[0])
                if derived_assertions:
                    section["assertions"] = derived_assertions
                    section["candidate_assertions"] = [
                        *section.get("candidate_assertions", []),
                        *(
                            {
                                "kind": "response",
                                "assertion": dict(assertion),
                                "executable": True,
                                "evidence_source": "openapi-response-schema",
                            }
                            for assertion in derived_assertions
                        ),
                    ]
                    section["assertion_derivation"] = "由 OpenAPI 响应契约中的固定字段或明确结构补齐可观察结果。"
        for marker_error in section.get("marker_errors", []):
            require_confirmation(marker_error, blocking=True)
        siblings = by_key.get(key, [])
        if (section.get("scenario") != "success" or len(siblings) > 1) and not isinstance(section.get("request"), dict):
            require_confirmation("must declare an explicit Request mapping for its business branch")
        if not section.get("assertions"):
            require_confirmation("must declare at least one explicit business-result Assert")
        if section.get("scenario") == "business_error" and not section.get("business_codes"):
            require_confirmation("business error code is not defined by the design")
        if section.get("scenario") == "business_error" and not section.get("http_statuses"):
            require_confirmation("business error HTTP status is not defined by the design")
        if section.get("branch_result") and re.search(r"(?i)(?:\bor\b|或|或者)", str(section["branch_result"])):
            require_confirmation("business result lists multiple possible outcomes")
        if section.get("negative_constraints") and not any(
            isinstance(item, dict)
            and item.get("kind") == "response"
            and item.get("assertion", {}).get("exists") is False
            for item in section.get("candidate_assertions", [])
        ) and not any(
            isinstance(step, dict) and step.get("assert_absent")
            for flow in flows
            for step in flow.get("steps", [])
            if str(step.get("rule_id")) == str(section.get("id"))
        ):
            require_confirmation("negative side effect has no reviewed observable absence boundary")
        if isinstance(endpoint, dict):
            request_errors = _request_shape_errors(section, endpoint)
            # 已被协议负向种子明确覆盖的请求可以故意违反格式或必填约束。
            if envelope_matches_seed:
                request_errors = []
            for request_error in request_errors:
                errors.append(
                    f"design request conflicts with OpenAPI for rule {section['id']}: {request_error}; "
                    "revise the design document"
                )
        declared_statuses = {
            int(status)
            for status in (endpoint.get("responses", {}) if isinstance(endpoint, dict) else {})
            if str(status).isdigit()
        }
        for status in section.get("http_statuses", []):
            if status not in declared_statuses:
                errors.append(f"design rule {section['id']} HTTP status {status} is not declared by OpenAPI {key}")
        if section.get("async") and (
            not section.get("acceptance_statuses") or not section.get("final_statuses")
        ):
            require_confirmation("must declare acceptance status and final status for its async behavior")
        executable_flows = [flow for flow in flows_by_rule.get(str(section["id"]), []) if len(flow.get("steps", [])) >= 2]
        if section.get("async") and not executable_flows:
            require_confirmation(
                "requires an executable acceptance/final flow; single-request async metadata is not executable"
            )
        if section.get("async"):
            require_confirmation("requires bounded final-state polling; a sequential query cannot prove async completion")
        if section.get("scenario") == "safety" and not executable_flows:
            require_confirmation(
                "requires an executable repeated/concurrent request flow; single-request safety metadata is not executable"
            )
        repeated_endpoint_flow = any(
            sum(
                1
                for step in flow.get("steps", [])
                if (
                    f"{rules_by_id[str(step.get('rule_id'))]['method']} "
                    f"{rules_by_id[str(step.get('rule_id'))]['path']}"
                ) == key
            ) >= 2
            for flow in executable_flows
            if all(str(step.get("rule_id")) in rules_by_id for step in flow.get("steps", []))
        )
        if section.get("idempotency") and not repeated_endpoint_flow:
            require_confirmation(
                "requires an executable repeated request flow for the same endpoint"
            )
        if section.get("retries") and not any(
            str(step.get("operation", "")) in {"retry", "retry-request"}
            for flow in executable_flows for step in flow.get("steps", [])
        ):
            require_confirmation(
                "requires an executable retry step; metadata alone is not executable"
            )
        if section.get("concurrency"):
            require_confirmation(
                "requires a real concurrent execution mechanism; sequential flow metadata is not concurrency evidence"
            )
        if section.get("external_failures"):
            require_confirmation(
                "requires authorized fault injection and verified restoration; a flow step label is not execution evidence"
            )
        if confirmation_reasons:
            pending = {
                "related_interface": section.get("matched_operation") or f"{section['method']} {section['path']}",
                "business_rule": section["id"],
                "design_quote": section.get("evidence", {}).get("quote", section.get("content", "")[:1000]),
                "current_derivation": section.get("derivation") or section.get("condition") or section.get("title"),
                "ambiguity": "; ".join(dict.fromkeys(confirmation_reasons)),
                "impact": "business assertion, flow executability, or endpoint mapping cannot be determined safely",
                "options": ["confirm the documented expectation", "revise the design document with the missing fact"],
            }
            section["manual_confirmation"] = {
                "required": True,
                "reasons": list(dict.fromkeys(confirmation_reasons)),
                **pending,
            }
            manual_confirmations.append({
                "rule_id": section["id"],
                "reasons": list(dict.fromkeys(confirmation_reasons)),
                "evidence": section["evidence"],
                **pending,
            })
        section.pop("_mapping", None)
        section.pop("_semantic_candidate", None)
        section.pop("_ordered", None)
        rules.append(section)
    # Retain the reverse side of the mapping even when a contract operation has
    # no design text.  This lets reports distinguish a real omission from a
    # parser format difference.
    for key, endpoint_id in endpoint_keys.items():
        if endpoint_id not in mapped_endpoint_ids and key not in excluded_keys:
            mapping.append({
                "rule_id": None,
                "category": "openapi_without_design",
                "design_operation": None,
                "openapi_operation": key,
                "endpoint_id": endpoint_id,
                "parameter_aliases": {},
            })
            manual_confirmations.append({
                "rule_id": f"OPENAPI-ONLY-{endpoint_id}",
                "reasons": ["OpenAPI operation has no design rule or approved exclusion"],
                "evidence": next(
                    (
                        endpoint.get("evidence")
                        for endpoint in endpoints
                        if str(endpoint.get("id")) == endpoint_id and isinstance(endpoint.get("evidence"), dict)
                    ),
                    {
                        "source_kind": "openapi", "file": "openapi", "symbol": key, "line": 1,
                        "endpoint_scope": [key], "confidence": "high",
                    },
                ),
                "related_interface": key,
                "business_rule": f"OPENAPI-ONLY-{endpoint_id}",
                "design_quote": "No design text was found for this OpenAPI operation.",
                "current_derivation": "No design rule was found for this OpenAPI operation.",
                "ambiguity": "The operation may be undocumented, excluded, or from another contract version.",
                "impact": "Protocol-only coverage must not be counted as business coverage.",
                "options": ["add the operation to the design", "add an approved exclusion", "confirm the contract version"],
            })
    for candidate in flow_candidates:
        first_rule = next((item for item in sections if str(item.get("id")) == str(candidate.get("steps", [{}])[0].get("rule_id"))), {})
        evidence = first_rule.get("evidence", {
            "source_kind": "design", "file": str(candidate.get("source", "design")), "symbol": str(candidate.get("id")),
            "line": 1, "endpoint_scope": ["design flow"], "confidence": "medium",
        })
        if candidate.get("can_generate"):
            continue
        reasons = ["ordered design calls need explicit captures, final convergence, and cleanup before execution"]
        errors.append(f"design flow candidate {candidate.get('id')} requires confirmation")
        manual_confirmations.append({
            "rule_id": str(candidate.get("id")),
            "reasons": reasons,
            "evidence": evidence,
            "related_interface": ", ".join(str(step.get("operation")) for step in candidate.get("steps", [])),
            "business_rule": str(candidate.get("id")),
            "design_quote": str(evidence.get("quote", "")),
            "current_derivation": "Ordered calls were recognized, but no executable capture/convergence contract was stated.",
            "ambiguity": "; ".join(candidate.get("unknown", [])),
            "impact": "independent requests would not prove the documented business flow",
            "options": ["add a reviewed Test Flow with captures and cleanup", "confirm that the calls are independent"],
        })
    actionable_unresolved: list[dict[str, Any]] = []
    for item in unresolved_documents:
        if endpoints and all(
            f"{str(endpoint.get('method', '')).upper()} {endpoint.get('path')}" in excluded_keys
            for endpoint in endpoints
        ):
            continue
        if not endpoints and re.search(r"(?i)(?:no\s+api\s+operations?|no\s+endpoints?|无接口|无业务规则)", item["quote"]):
            continue
        actionable_unresolved.append(item)
    # Preserve unresolved design-side mappings as first-class audit records.
    # A parser gap must not disappear merely because no executable rule exists.
    for item in actionable_unresolved:
        unknown_id = _unknown_design_id(item)
        category = str(item.get("category") or "design_without_openapi")
        candidates = item.get("candidates", []) if isinstance(item.get("candidates"), list) else []
        mapping.append({
            "rule_id": unknown_id,
            "category": category,
            "design_operation": None,
            "openapi_operation": None,
            "endpoint_id": None,
            "parameter_aliases": {},
            "candidates": candidates,
        })
    mapping_counts = {
        category: sum(1 for item in mapping if item.get("category") == category)
        for category in (
            "exact", "parameter_alias", "semantic_candidate", "design_without_openapi",
            "openapi_without_design", "multiple_candidates",
        )
    }
    for item in actionable_unresolved:
        unknown_id = _unknown_design_id(item)
        category = str(item.get("category") or "design_without_openapi")
        candidates = item.get("candidates", []) if isinstance(item.get("candidates"), list) else []
        candidate_operations = [
            str(candidate.get("operation"))
            for candidate in candidates
            if isinstance(candidate, dict) and candidate.get("operation")
        ]
        evidence = {
            "source_kind": "design", "file": item["path"], "symbol": "unmapped design document",
            "line": 1, "endpoint_scope": ["design document"], "confidence": "low",
            "quote": item["quote"], "evidence_level": "unknown",
        }
        manual_confirmations.append({
            "rule_id": unknown_id,
            "reasons": [
                "multiple semantic OpenAPI candidates cannot be selected uniquely"
                if category == "multiple_candidates"
                else "no HTTP operation or unique semantic OpenAPI candidate was identified"
            ],
            "evidence": evidence,
            "related_interface": ", ".join(candidate_operations) or "unknown",
            "business_rule": unknown_id,
            "design_quote": item["quote"],
            "current_derivation": (
                "Several OpenAPI operations matched the design wording; no operation was selected."
                if category == "multiple_candidates"
                else "No safe operation mapping was found; no business expectation was invented."
            ),
            "ambiguity": (
                "multiple OpenAPI operations are equally plausible: " + ", ".join(candidate_operations)
                if candidate_operations
                else "the document may describe an operation without naming a route or OpenAPI operation"
            ),
            "impact": "business rules cannot be attached to executable API cases",
            "options": (
                ["select one of the candidate OpenAPI operations", "revise the design with the exact operation"]
                if category == "multiple_candidates"
                else ["identify the interface in the design", "confirm the matching OpenAPI operation"]
            ),
        })
    understanding = [
        {
            "rule_id": rule.get("id"),
            "business_name": rule.get("title"),
            "design_source": rule.get("evidence"),
            "design_summary": rule.get("content", "")[:2000],
            "candidate_http_method": rule.get("method"),
            "candidate_url_path": rule.get("path"),
            "matched_openapi_operation": rule.get("matched_operation"),
            "preconditions": rule.get("understanding", {}).get("preconditions", []),
            "request_meaning": rule.get("understanding", {}).get("request_meaning", []),
            "success_result": rule.get("understanding", {}).get("success_results", []),
            "state_changes": rule.get("states", []) + rule.get("transitions", []),
            "business_errors": rule.get("understanding", {}).get("business_errors", []),
            "side_effects": rule.get("side_effects", []),
            "idempotency": rule.get("idempotency", []),
            "retries": rule.get("retries", []),
            "concurrency": rule.get("concurrency", []),
            "async": rule.get("understanding", {}).get("async", []),
            "consistency": rule.get("understanding", {}).get("consistency", []),
            "negative_constraints": rule.get("understanding", {}).get("negative_constraints", []),
            "candidate_assertions": rule.get("candidate_assertions", []),
            "evidence_level": rule.get("evidence_level", "unknown"),
            "derivation": rule.get("derivation", ""),
            "unknown": list(dict.fromkeys(
                [item for item in [
                    "business assertion" if not rule.get("assertions") else "",
                    "request business meaning"
                    if rule.get("scenario") != "success" and not rule.get("request_declared") else "",
                ] if item]
                + ([
                    str(reason)
                    for reason in rule.get("manual_confirmation", {}).get("reasons", [])
                    if str(reason).strip()
                ] if isinstance(rule.get("manual_confirmation"), dict) else [])
                + (["unique OpenAPI mapping"] if rule.get("mapping_category") in {"multiple_candidates", "design_without_openapi"} else [])
            )),
            "can_generate": not bool(rule.get("manual_confirmation")),
        }
        for rule in rules
    ]
    understanding.extend({
        "rule_id": _unknown_design_id(item),
        "business_name": Path(item["path"]).stem,
        "design_source": {"source_kind": "design", "file": item["path"], "symbol": "unmapped design document", "line": 1, "endpoint_scope": ["design document"], "confidence": "low", "quote": item["quote"], "evidence_level": "unknown"},
        "design_summary": item["quote"],
        "candidate_http_method": None,
        "candidate_url_path": None,
        "matched_openapi_operation": None,
        "preconditions": [], "request_meaning": [], "success_result": [], "state_changes": [],
        "business_errors": [], "side_effects": [], "idempotency": [], "retries": [], "concurrency": [],
        "async": [], "consistency": [], "negative_constraints": [], "evidence_level": "unknown",
        "candidate_assertions": [],
        "derivation": "No safe operation mapping was found; no business expectation was invented.",
        "unknown": [
            "OpenAPI operation selection" if item.get("category") == "multiple_candidates" else "HTTP operation",
            "OpenAPI mapping", "business assertions",
        ], "can_generate": False,
    } for item in actionable_unresolved)
    return {
        "version": 1,
        "source": "design",
        "documents": documents,
        "parser_diagnostics": [
            {
                "path": item.get("path"),
                "marker_sections": item.get("sections", 0),
                "semantic_rules": item.get("semantic_rules", 0),
                "parser_gap": item.get("parser_gap") is True,
                "marker_operations": item.get("marker_operations", []),
                "semantic_operations": item.get("semantic_operations", []),
                "semantic_only_operations": item.get("semantic_only_operations", []),
                "explanation": (
                    "semantic extraction found business content outside fixed markers"
                    if item.get("parser_gap") else "marker parser and semantic pass agree"
                ),
            }
            for item in documents
        ],
        "rules": rules,
        "understanding": understanding,
        "mapping": {"items": mapping, "counts": mapping_counts},
        "flows": flows,
        "flow_candidates": flow_candidates,
        "exclusions": exclusions,
        "manual_confirmations": manual_confirmations,
        "understanding_status": "blocked" if errors else "complete",
        "design_fingerprint": hashlib.sha256(
            "".join(str(item.get("sha256", "")) for item in documents).encode("utf-8")
        ).hexdigest(),
        "openapi_fingerprint": str(manifest.get("source", {}).get("sha256", "")),
        "coverage": {
            "openapi_endpoints": len(endpoints),
            "documented_endpoints": len(mapped_endpoint_ids),
            "excluded_endpoints": len(excluded_keys),
            "mapped_endpoints": len(mapped_endpoint_ids),
        },
        "branch_coverage": {
            "total": sum(1 for item in rules if item.get("branch_kind") in {"exception", "failure", "normal", "other"}),
            **{
                kind: sum(1 for item in rules if item.get("branch_kind") == kind)
                for kind in ("exception", "failure", "normal", "other")
            },
            "covered": 0,
            "pending": sum(1 for item in rules if item.get("branch_kind") in {"exception", "failure", "normal", "other"}),
        },
    }, sorted(dict.fromkeys(errors))


UNDERSTANDING_FIELDS = {
    "rule_id", "business_name", "design_source", "design_summary", "candidate_http_method",
    "candidate_url_path", "matched_openapi_operation", "preconditions", "request_meaning",
    "success_result", "state_changes", "business_errors", "side_effects", "idempotency",
    "retries", "concurrency", "async", "consistency", "negative_constraints",
    "candidate_assertions", "evidence_level", "derivation", "unknown", "can_generate",
}


MAPPING_CATEGORIES = {
    "exact", "parameter_alias", "semantic_candidate", "design_without_openapi",
    "openapi_without_design", "multiple_candidates",
}


def understanding_errors(document: dict[str, Any]) -> list[str]:
    """Validate the persisted design-understanding phase before generation."""

    errors: list[str] = []
    if not isinstance(document, dict):
        return ["design understanding artifact must be an object"]
    if document.get("source") != "design":
        errors.append("design understanding artifact must declare source: design")
    if document.get("understanding_status") != "complete":
        errors.append("design understanding phase is not complete")
    rules = [item for item in document.get("rules", []) if isinstance(item, dict)]
    matrix = [item for item in document.get("understanding", []) if isinstance(item, dict)]
    rules_by_id = {str(item.get("id")): item for item in rules if item.get("id")}
    matrix_by_id = {str(item.get("rule_id")): item for item in matrix if item.get("rule_id")}
    for rule_id in sorted(set(rules_by_id) - set(matrix_by_id)):
        errors.append(f"design rule {rule_id} has no understanding matrix row")
    for rule_id in sorted(set(matrix_by_id) - set(rules_by_id)):
        if not rule_id.startswith("UNKNOWN-DESIGN-"):
            errors.append(f"understanding matrix row {rule_id} has no design rule")
    for rule_id, item in matrix_by_id.items():
        missing = sorted(field for field in UNDERSTANDING_FIELDS if field not in item)
        if missing:
            errors.append(f"understanding matrix row {rule_id} is missing: {', '.join(missing)}")
        if item.get("evidence_level") not in {"explicit", "derived", "unknown"}:
            errors.append(f"understanding matrix row {rule_id} has invalid evidence level")
        if item.get("can_generate") is False and not item.get("unknown"):
            errors.append(f"non-executable understanding row {rule_id} has no unknowns")
    mapping = document.get("mapping") if isinstance(document.get("mapping"), dict) else {}
    items = [item for item in mapping.get("items", []) if isinstance(item, dict)]
    counts = mapping.get("counts") if isinstance(mapping.get("counts"), dict) else {}
    actual_counts = {category: sum(1 for item in items if item.get("category") == category) for category in MAPPING_CATEGORIES}
    for category in MAPPING_CATEGORIES:
        try:
            declared_count = int(counts.get(category, -1))
        except (TypeError, ValueError):
            declared_count = -1
        if declared_count != actual_counts[category]:
            errors.append(f"mapping count for {category} is inconsistent with mapping items")
    for item in items:
        if item.get("category") not in MAPPING_CATEGORIES:
            errors.append(f"mapping item has invalid category: {item.get('category')}")
    confirmations = [item for item in document.get("manual_confirmations", []) if isinstance(item, dict)]
    confirmation_ids = {str(item.get("rule_id")) for item in confirmations}
    for item in confirmations:
        for field in ("rule_id", "reasons", "evidence", "related_interface", "business_rule", "design_quote", "current_derivation", "ambiguity", "impact", "options"):
            if not item.get(field):
                errors.append(f"manual confirmation {item.get('rule_id', '<unknown>')} is missing {field}")
    for candidate in document.get("flow_candidates", []) if isinstance(document.get("flow_candidates"), list) else []:
        if isinstance(candidate, dict) and candidate.get("can_generate") is False and str(candidate.get("id")) not in confirmation_ids:
            errors.append(f"flow candidate {candidate.get('id')} has no manual confirmation")
    for rule_id, rule in rules_by_id.items():
        if rule.get("manual_confirmation") and rule_id not in confirmation_ids:
            errors.append(f"design rule {rule_id} has no top-level manual confirmation")
    for rule_id, item in matrix_by_id.items():
        if item.get("can_generate") is False and rule_id not in confirmation_ids:
            errors.append(f"non-executable understanding row {rule_id} has no manual confirmation")
    for flow in document.get("flows", []) if isinstance(document.get("flows"), list) else []:
        if not isinstance(flow, dict):
            continue
        for field in ("business_assertions", "data_transfer", "final_status"):
            if field not in flow:
                errors.append(f"design flow {flow.get('id', '<unknown>')} is missing {field}")
        if not str(flow.get("final_status", "")).strip():
            errors.append(f"design flow {flow.get('id', '<unknown>')} has no final status")
        if not str(flow.get("cleanup", "")).strip():
            errors.append(f"design flow {flow.get('id', '<unknown>')} has no cleanup action")
    return list(dict.fromkeys(errors))


def _apply_error_envelope_coverage(cases, rules_by_endpoint, endpoints):
    endpoint_by_id = {item["id"]: item for item in endpoints if isinstance(item, dict) and item.get("id")}
    to_remove = set()
    for endpoint_id, endpoint in endpoint_by_id.items():
        rules_by_request: dict[str, list[dict[str, Any]]] = {}
        for rule in rules_by_endpoint.get(endpoint_id, []):
            if isinstance(rule.get("request"), dict):
                signature = _request_signature(rule["request"], endpoint)
                rules_by_request.setdefault(signature, []).append(rule)
        if not any(_error_envelope_status(rule) is not None for rules in rules_by_request.values() for rule in rules):
            continue
        endpoint_cases = [case for case in cases if case["endpoint_id"] == endpoint_id]
        design_cases = {case["design_rule_ids"][0]: case for case in endpoint_cases if case.get("source") == "design"}
        for seed in endpoint_cases:
            if seed.get("source") != "openapi" or seed.get("expected", {}).get("http_status") not in _PROTOCOL_ERROR_STATUSES:
                continue
            if not isinstance(seed.get("request"), dict):
                continue
            matching = rules_by_request.get(_request_signature(seed["request"], endpoint), [])
            # 业务错误包络（2xx + 业务码）属于场景业务结果层，不得吞并协议失败响应的 API 契约用例。
            matching = [
                rule for rule in matching
                if _error_envelope_status(rule) is not None
                and rule.get("scenario") in {"success", "normal", "query", "validation", "authentication", "authorization", "file"}
            ]
            if not matching:
                continue
            rule = matching[0]
            design_case = design_cases.get(rule["id"])
            if (len(matching) == 1 and rule.get("business_code_path") and design_case
                    and design_case["status"] == "runnable" and not design_case.get("flow_operation")):
                # 由同一已验收分支覆盖协议义务，保留其业务断言和设计引用。
                design_case["coverage_ids"] = list(dict.fromkeys([*design_case.get("coverage_ids", []), *seed.get("coverage_ids", [])]))
                scenario = seed.get("scenario")
                if scenario != "query":
                    design_case.setdefault("scenarios", {})[scenario] = {"applicable": True, "status": "confirmed"}
                to_remove.add(seed["id"])
                continue
            reason = "该负向请求的 2xx 业务错误包络存在冲突或缺少可执行证据"
            for case in [seed, *(design_cases[item["id"]] for item in matching if item["id"] in design_cases)]:
                case.update({"status": "draft", "review_required": True, "review_reason": reason})
                case["manual_confirmation"] = {"automation_blocker": reason, "search_records": [item["evidence"] for item in matching]}
    cases[:] = [case for case in cases if case["id"] not in to_remove]


def apply_to_contracts(contracts_root: Path, document: dict[str, Any]) -> list[Path]:
    """Attach design provenance to cases/logic without consulting source code."""

    changed: list[Path] = []
    try:
        import yaml
    except ModuleNotFoundError as exc:
        raise ValueError("design rules require PyYAML") from exc
    rules = [item for item in document.get("rules", []) if isinstance(item, dict)]
    flows = [item for item in document.get("flows", []) if isinstance(item, dict)]
    flow_steps_by_rule = {
        str(step.get("rule_id")): step
        for flow in flows
        for step in flow.get("steps", [])
        if isinstance(step, dict) and step.get("rule_id")
    }
    flow_rank = {
        str(step.get("rule_id")): (flow_index, step_index)
        for flow_index, flow in enumerate(flows)
        for step_index, step in enumerate(flow.get("steps", []))
        if isinstance(step, dict) and step.get("rule_id")
    }
    # OpenAPI can establish protocol/shape checks on its own.  Query semantics,
    # authentication, and authorization behavior are business expectations and
    # remain design-backed even when OpenAPI exposes related parameters/security.
    # OpenAPI 可以独立建立协议/结构检查。查询边界、认证和授权种子同样属于
    # 传输/协议用例，合并设计时必须保留；业务期望仍来自设计规则。
    openapi_scenarios = {"validation", "file", "query", "authentication", "authorization"}
    by_endpoint: dict[str, list[dict[str, Any]]] = {}
    for rule in rules:
        endpoint_id = str(rule.get("endpoint_id", ""))
        if endpoint_id:
            by_endpoint.setdefault(endpoint_id, []).append(rule)
    approved_exclusions: dict[str, dict[str, Any]] = {}
    for exclusion in document.get("exclusions", []):
        if not isinstance(exclusion, dict) or not _approved_exclusion(exclusion):
            continue
        endpoint_ids = exclusion.get("endpoint_ids", [])
        if not isinstance(endpoint_ids, list):
            endpoint_ids = [exclusion.get("endpoint_id")]
        for endpoint_id in endpoint_ids:
            if endpoint_id:
                approved_exclusions[str(endpoint_id)] = exclusion
    modules = contracts_root / "modules"
    module_directories = {
        str((load_data(directory / "endpoints.yaml") or {}).get("module", directory.name)): directory
        for directory in sorted(path for path in modules.iterdir() if path.is_dir())
        if (directory / "endpoints.yaml").is_file()
    } if modules.is_dir() else {}
    endpoint_modules = {
        str(endpoint.get("id")): module_id
        for module_id, directory in module_directories.items()
        for endpoint in (load_data(directory / "endpoints.yaml") or {}).get("endpoints", [])
        if isinstance(endpoint, dict) and endpoint.get("id")
    }
    rule_modules = {
        str(rule.get("id")): endpoint_modules.get(str(rule.get("endpoint_id")), "")
        for rule in rules
    }
    for flow in flows:
        owners = {
            rule_modules.get(str(step.get("rule_id")), "")
            for step in flow.get("steps", []) if isinstance(step, dict)
        } - {""}
        if len(owners) != 1:
            raise ValueError(
                f"design flow {flow.get('id')} must stay within one Tag module; use the E2E domain for cross-module flows"
            )
    case_locations: dict[str, tuple[str, str]] = {}
    flow_endpoint_ids = {
        str(rule.get("endpoint_id"))
        for rule in rules if str(rule.get("id")) in flow_steps_by_rule
    }
    for directory in sorted(path for path in modules.iterdir() if path.is_dir()) if modules.is_dir() else []:
        endpoint_doc = load_data(directory / "endpoints.yaml") if (directory / "endpoints.yaml").is_file() else {}
        module_endpoint_ids = {
            str(endpoint.get("id"))
            for endpoint in endpoint_doc.get("endpoints", [])
            if isinstance(endpoint, dict) and endpoint.get("id")
        } if isinstance(endpoint_doc, dict) else set()
        branch_endpoint_ids = {
            str(rule.get("endpoint_id"))
            for rule in rules
            if rule.get("branch_kind") in {"exception", "failure", "normal", "other"}
            and rule.get("endpoint_id")
        }
        excluded_endpoint_ids = module_endpoint_ids & (set(approved_exclusions) - branch_endpoint_ids)
        cases_path = directory / "cases.yaml"
        cases_doc = load_data(cases_path) if cases_path.is_file() else {}
        cases = cases_doc.get("cases", []) if isinstance(cases_doc, dict) else []
        all_cases = [
            case for case in cases
            if isinstance(case, dict) and str(case.get("endpoint_id")) not in excluded_endpoint_ids
        ] if isinstance(cases, list) else []
        if excluded_endpoint_ids and isinstance(endpoint_doc, dict):
            updated_endpoints = dict(endpoint_doc)
            updated_endpoints["endpoints"] = [
                {**endpoint, "case_ids": []}
                if isinstance(endpoint, dict) and str(endpoint.get("id")) in excluded_endpoint_ids
                else endpoint
                for endpoint in endpoint_doc.get("endpoints", [])
            ]
            endpoints_path = directory / "endpoints.yaml"
            rendered = yaml.safe_dump(updated_endpoints, allow_unicode=True, sort_keys=False)
            if endpoints_path.read_text(encoding="utf-8") != rendered:
                endpoints_path.write_text(rendered, encoding="utf-8")
                changed.append(endpoints_path)
            exclusions_path = directory / "exclusions.yaml"
            exclusions_doc = load_data(exclusions_path) if exclusions_path.is_file() else {}
            existing = [
                item for item in exclusions_doc.get("exclusions", [])
                if isinstance(item, dict) and item.get("design_coverage") is not True
            ] if isinstance(exclusions_doc, dict) else []
            for endpoint_id in sorted(excluded_endpoint_ids):
                source = approved_exclusions[endpoint_id]
                existing.append({
                    "endpoint_id": endpoint_id,
                    "method": source.get("method"),
                    "path": source.get("path"),
                    "status": "approved",
                    "reason": source.get("reason"),
                    "design_coverage": True,
                })
            updated_exclusions = dict(exclusions_doc) if isinstance(exclusions_doc, dict) else {}
            updated_exclusions.update({
                "version": 1,
                "module": endpoint_doc.get("module", directory.name),
                "exclusions": existing,
            })
            rendered = yaml.safe_dump(updated_exclusions, allow_unicode=True, sort_keys=False)
            if not exclusions_path.is_file() or exclusions_path.read_text(encoding="utf-8") != rendered:
                exclusions_path.write_text(rendered, encoding="utf-8")
                changed.append(exclusions_path)
        templates = {
            str(case.get("endpoint_id")): case
            for case in all_cases if str(case.get("scenario")) == "success"
        }
        existing_design_cases = {
            str(case["design_rule_ids"][0]): case
            for case in all_cases
            if case.get("source") == "design"
            and isinstance(case.get("design_rule_ids"), list)
            and case.get("design_rule_ids")
        }
        cases = []
        logic_by_id: dict[str, dict[str, Any]] = {}
        for case in all_cases:
            endpoint_id = str(case.get("endpoint_id", ""))
            scenario = str(case.get("scenario", "success"))
            if scenario not in openapi_scenarios or endpoint_id not in by_endpoint or case.get("design_rule_ids"):
                continue
            case["source"] = "openapi"
            case["openapi_obligation_ids"] = list(case.get("coverage_ids", []))
            case["openapi_trace"] = f"{endpoint_id}:{scenario}"
            # 保留 OpenAPI 种子自身的期望值、断言和评审状态。强制所有种子可运行，
            # 会把尚未证明的边界/认证草稿变成声称契约已声明该期望的测试。
            cases.append(case)
        for endpoint_id, candidates in by_endpoint.items():
            if endpoint_id not in module_endpoint_ids or endpoint_id in excluded_endpoint_ids:
                continue
            template = templates.get(endpoint_id, {
                "id": f"{endpoint_id}_SUCCESS",
                "title": f"设计规则 {endpoint_id}",
                "description": f"验证设计规则 {endpoint_id}",
                "endpoint_id": endpoint_id,
                "request": {},
                "expected": {},
                "coverage_ids": [],
            })
            for selected in candidates:
                rule_id = str(selected["id"])
                scenario = str(selected.get("scenario", "success"))
                endpoint = next(
                    (
                        item for item in endpoint_doc.get("endpoints", [])
                        if isinstance(item, dict) and str(item.get("id")) == endpoint_id
                    ),
                    {},
                )
                previous = existing_design_cases.get(rule_id)
                case = copy.deepcopy(previous or template)
                stable_rule = re.sub(r"[^A-Za-z0-9]+", "_", rule_id).strip("_").upper() or "DESIGN"
                if len(candidates) == 1 and scenario == "success":
                    case.setdefault("id", f"{endpoint_id}_SUCCESS")
                else:
                    case["id"] = f"{endpoint_id}_{stable_rule}"
                    if not previous:
                        case["title"] = f"{template.get('title', endpoint_id)} - 设计规则 {rule_id}"
                case["endpoint_id"] = endpoint_id
                case["scenario"] = scenario
                case["source"] = "design"
                case["design_rule_ids"] = [str(selected["id"])]
                case["design_evidence"] = [selected["evidence"], *selected.get("diagram_evidence", [])]
                case["design_evidence_level"] = str(selected.get("evidence_level", "unknown"))
                case["business_assertions"] = list(selected.get("candidate_assertions", selected.get("assertions", [])))
                if selected.get("branch_kind"):
                    case["branch_kind"] = str(selected["branch_kind"])
                    case["active_throw"] = selected.get("active_throw") is True
                    case["branch_evidence_refs"] = list(selected.get("branch_evidence_refs", []))
                    case["branch_source"] = {
                        "file": selected.get("evidence", {}).get("file"),
                        "line": selected.get("branch_source_line", selected.get("evidence", {}).get("line")),
                        "quote": selected.get("evidence", {}).get("quote", ""),
                    }
                else:
                    for field in ("branch_kind", "active_throw", "branch_evidence_refs", "branch_source"):
                        case.pop(field, None)
                flow_step = flow_steps_by_rule.get(rule_id)
                if flow_step and isinstance(flow_step.get("capture_paths"), dict):
                    case["captures"] = copy.deepcopy(flow_step["capture_paths"])
                    case["design_flow_capture"] = True
                elif case.pop("design_flow_capture", None):
                    case.pop("captures", None)
                if flow_step:
                    case["flow_operation"] = str(flow_step.get("operation", ""))
                    if flow_step.get("uses"):
                        case["flow_uses"] = list(flow_step["uses"])
                    else:
                        case.pop("flow_uses", None)
                    if flow_step.get("assert_absent"):
                        case["flow_assert_absent"] = str(flow_step["assert_absent"])
                    else:
                        case.pop("flow_assert_absent", None)
                else:
                    for field in ("flow_operation", "flow_uses", "flow_assert_absent"):
                        case.pop(field, None)
                case.pop("request_placeholder", None)
                if isinstance(selected.get("request"), dict):
                    case["request"] = copy.deepcopy(selected["request"])
                elif scenario != "success":
                    case["request"] = {}
                    # 没有文档化 Request 的草稿分支仍需具备语法有效的测试运行器请求体。
                    # 将空值明确标记为占位符，让评审门禁在真实映射确认前继续阻止执行。
                    request_body = endpoint.get("request_body")
                    content = request_body.get("content") if isinstance(request_body, dict) else None
                    media_type = next(
                        (str(value).strip() for value in content if str(value).strip()),
                        None,
                    ) if isinstance(content, dict) else None
                    if not media_type and isinstance(request_body, dict) and request_body.get("content_type"):
                        media_type = str(request_body["content_type"]).strip()
                    if media_type:
                        kind = media_type.casefold()
                        placeholder: Any = {} if (
                            "json" in kind or "form" in kind or "multipart" in kind
                        ) else ""
                        case["request"] = {"body_type": media_type, "body": placeholder}
                        case["request_placeholder"] = True
                expected = {"http_status": (template.get("expected") or {}).get("http_status")}
                if selected.get("http_statuses"):
                    expected["http_status"] = selected["http_statuses"][0]
                if selected.get("states"):
                    expected["state"] = selected["states"][-1]
                if selected.get("async"):
                    expected["async"] = True
                    if selected.get("acceptance_statuses"):
                        expected["acceptance_status"] = selected["acceptance_statuses"][0]
                    if selected.get("final_statuses"):
                        expected["final_status"] = selected["final_statuses"][0]
                if selected.get("business_codes"):
                    expected["business_code"] = selected["business_codes"][0]
                    path = selected.get("business_code_path") or next((str(item.get("path")) for item in selected.get("assertions", []) if isinstance(item, dict) and str(item.get("path", "")).casefold() in {"$.code", "$.businesscode", "$.errorcode"}), "$.code")
                    expected["business_code_path"] = path
                case["expected"] = expected
                placeholders = _review_placeholders({
                    "request": case.get("request"),
                    "expected": case.get("expected"),
                    "assertions": selected.get("assertions", []),
                })
                if placeholders:
                    reasons = case.get("review_reasons")
                    if not isinstance(reasons, dict):
                        reasons = {}
                    for placeholder in placeholders:
                        reasons.setdefault(
                            placeholder,
                            "OpenAPI 示例值是占位符，执行前需提供真实运行数据",
                        )
                    case["review_reasons"] = reasons
                # 当操作存在必填输入时，OpenAPI 成功示例只能作为传输种子，不能证明
                # 可以触发分支前置条件；无输入操作可以安全使用空请求结构。
                explicit_request = isinstance(selected.get("request"), dict)
                parameters = endpoint.get("parameters") if isinstance(endpoint.get("parameters"), list) else []
                required_parameters = any(
                    isinstance(parameter, dict) and parameter.get("required") is True
                    for parameter in parameters
                )
                request_body = endpoint.get("request_body")
                required_body = isinstance(request_body, dict) and request_body.get("required") is True
                request_is_executable = explicit_request or (
                    scenario == "success" and not required_parameters and not required_body
                )
                confirmation = selected.get("manual_confirmation") or {}
                sequence_blockers = confirmation.get("reasons", []) if selected.get("diagram_evidence") or _error_envelope_status(selected) is not None else []
                if selected.get("assertions") and request_is_executable and not placeholders and not sequence_blockers:
                    case["assertions"] = list(selected["assertions"])
                    case["review_required"] = False
                    case["status"] = "runnable"
                    case.pop("review_reason", None)
                    case.pop("review_reasons", None)
                    case.pop("manual_confirmation", None)
                else:
                    case["assertions"] = list(selected.get("assertions", []))
                    case["review_required"] = True
                    case["status"] = "draft"
                    case["review_reason"] = (
                        "、".join(sequence_blockers)
                        if sequence_blockers else
                        "design rule does not contain an explicit business-result assertion"
                        if not selected.get("assertions") else
                        "OpenAPI request examples still contain review placeholders"
                        if placeholders else
                        "design rule needs an explicit Request mapping that triggers this outcome"
                    )
                    case["manual_confirmation"] = {
                        "automation_blocker": case["review_reason"],
                        "search_records": [selected["evidence"]],
                    }
                item = logic_by_id.setdefault(rule_id, {
                    "id": rule_id,
                    "status": "confirmed",
                    "source": "design",
                    "endpoint_id": endpoint_id,
                    "openapi_operation": f"{endpoint.get('method')} {endpoint.get('path')}",
                    "source_symbol": f"{selected['evidence']['file']}:{selected['evidence']['line']}",
                    "condition": selected.get("condition") or selected["title"],
                    "expected_http_status": (selected.get("http_statuses") or [None])[0],
                    "expected_business_code": (selected.get("business_codes") or [None])[0],
                    "expected_state": (selected.get("states") or [None])[-1],
                    "transitions": list(selected.get("transitions", [])),
                    "side_effects": list(selected.get("side_effects", [])),
                    "idempotency": list(selected.get("idempotency", [])),
                    "retries": list(selected.get("retries", [])),
                    "concurrency": list(selected.get("concurrency", [])),
                    "external_failures": list(selected.get("external_failures", [])),
                    "async": selected.get("async") is True,
                    "acceptance_status": (selected.get("acceptance_statuses") or [None])[0],
                    "final_status": (selected.get("final_statuses") or [None])[0],
                    "design_rule_id": rule_id,
                    "evidence_level": str(selected.get("evidence_level", "unknown")),
                    "evidence_quote": str(selected.get("evidence", {}).get("quote", selected.get("content", "")[:2000])),
                    "derivation": str(selected.get("derivation", "")),
                    "business_assertions": list(selected.get("candidate_assertions", selected.get("assertions", []))),
                    "branch_kind": selected.get("branch_kind"),
                    "active_throw": selected.get("active_throw") is True,
                    "branch_condition": selected.get("branch_condition", selected.get("condition", "")),
                    "branch_action": selected.get("branch_action", ""),
                    "branch_result": selected.get("branch_result", ""),
                    "branch_source_line": selected.get("branch_source_line", selected.get("evidence", {}).get("line")),
                    "branch_evidence_refs": list(selected.get("branch_evidence_refs", [])),
                    "evidence": [selected["evidence"]],
                    "case_ids": [],
                })
                item["case_ids"].append(str(case.get("id")))
                case_locations[rule_id] = (
                    str(endpoint_doc.get("module", directory.name)),
                    str(case.get("id")),
                )
                cases.append(case)
        _apply_error_envelope_coverage(cases, by_endpoint, endpoint_doc.get("endpoints", []))
        cases.sort(key=lambda case: flow_rank.get(
            str((case.get("design_rule_ids") or [""])[0]),
            (len(flows), len(cases)),
        ))
        if isinstance(cases_doc, dict) and cases_path.is_file():
            updated = dict(cases_doc)
            updated["cases"] = cases
            rendered = yaml.safe_dump(updated, allow_unicode=True, sort_keys=False)
            if cases_path.read_text(encoding="utf-8") != rendered:
                cases_path.write_text(rendered, encoding="utf-8")
                changed.append(cases_path)
        if isinstance(endpoint_doc, dict) and (cases_path.is_file() or excluded_endpoint_ids):
            endpoint_payload = dict(endpoint_doc)
            by_case_endpoint = {}
            for case in cases:
                by_case_endpoint.setdefault(str(case.get("endpoint_id")), []).append(str(case.get("id")))
            updated_endpoints = []
            for endpoint in endpoint_doc.get("endpoints", []):
                if not isinstance(endpoint, dict):
                    updated_endpoints.append(endpoint)
                    continue
                endpoint = dict(endpoint)
                endpoint_id = str(endpoint.get("id"))
                endpoint["case_ids"] = by_case_endpoint.get(endpoint_id, [])
                if endpoint_id in flow_endpoint_ids:
                    endpoint["flow_required"] = True
                    endpoint["flow_kind"] = "design"
                elif endpoint.get("flow_kind") == "design":
                    endpoint.pop("flow_required", None)
                    endpoint.pop("flow_kind", None)
                matrix = dict(endpoint.get("scenario_matrix", {})) if isinstance(endpoint.get("scenario_matrix"), dict) else {}
                endpoint_cases = [case for case in cases if str(case.get("endpoint_id")) == endpoint_id]
                for scenario in ("success", "authentication", "authorization", "query", "business_error", "safety"):
                    applicable = any(str(case.get("scenario")) == scenario for case in endpoint_cases)
                    matrix[scenario] = {
                        "applicable": applicable,
                        "status": "confirmed",
                        "reason": (
                            "reviewed design rule declares this scenario"
                            if applicable else "reviewed design rules do not declare this scenario"
                        ),
                    }
                endpoint["scenario_matrix"] = matrix
                updated_endpoints.append(endpoint)
            endpoint_payload["endpoints"] = updated_endpoints
            endpoints_path = directory / "endpoints.yaml"
            rendered = yaml.safe_dump(endpoint_payload, allow_unicode=True, sort_keys=False)
            if endpoints_path.read_text(encoding="utf-8") != rendered:
                endpoints_path.write_text(rendered, encoding="utf-8")
                changed.append(endpoints_path)
        logic_path = directory / "logic.yaml"
        existing = load_data(logic_path) if logic_path.is_file() else {}
        payload = dict(existing) if isinstance(existing, dict) else {}
        payload.update({"version": 1, "module": endpoint_doc.get("module", directory.name), "logic": list(logic_by_id.values())})
        rendered = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
        if not logic_path.is_file() or logic_path.read_text(encoding="utf-8") != rendered:
            logic_path.write_text(rendered, encoding="utf-8")
            changed.append(logic_path)
    flows_by_module: dict[str, list[dict[str, Any]]] = {module_id: [] for module_id in module_directories}
    for flow in flows:
        steps = []
        owner = ""
        for step in flow.get("steps", []):
            rule_id = str(step.get("rule_id", ""))
            if rule_id not in case_locations:
                raise ValueError(f"design flow {flow.get('id')} has no generated case for rule {rule_id}")
            step_owner, case_id = case_locations[rule_id]
            owner = owner or step_owner
            rendered_step = {
                "operation": step.get("operation"),
                "case_id": case_id,
                "business_assertions": list(step.get("business_assertions", [])),
            }
            for field in ("capture", "capture_paths", "uses", "assert_absent"):
                if field in step:
                    rendered_step[field] = copy.deepcopy(step[field])
            steps.append(rendered_step)
        rendered_flow: dict[str, Any] = {
            "id": flow.get("id"),
            "source": "design",
            "design_rule_ids": [str(step.get("rule_id")) for step in flow.get("steps", [])],
            "steps": steps,
            "business_assertions": list(flow.get("business_assertions", [])),
            "data_transfer": list(flow.get("data_transfer", [])),
            "final_status": str(flow.get("final_status", "")),
        }
        if flow.get("cleanup"):
            rendered_flow["cleanup"] = flow["cleanup"]
        flows_by_module.setdefault(owner, []).append(rendered_flow)
    for module_id, directory in module_directories.items():
        path = directory / "flows.yaml"
        existing = load_data(path) if path.is_file() else {}
        payload = dict(existing) if isinstance(existing, dict) else {}
        payload.update({"version": 1, "module": module_id, "flows": flows_by_module.get(module_id, [])})
        rendered = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)
        if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
            path.write_text(rendered, encoding="utf-8")
            changed.append(path)
    design_path = contracts_root.parent / "constraints" / "design-rules.yaml"
    if design_path.is_file():
        design_document = load_data(design_path)
        if isinstance(design_document, dict):
            branch_rules = [
                rule for rule in rules
                if rule.get("branch_kind") in {"exception", "failure", "normal", "other"}
            ]
            branch_case_ids = {
                str(case_id)
                for rule_id, (_, case_id) in case_locations.items()
                if any(str(rule.get("id")) == rule_id for rule in branch_rules)
            }
            case_records = [
                case
                for directory in module_directories.values()
                for case in (
                    (load_data(directory / "cases.yaml") or {}).get("cases", [])
                    if (directory / "cases.yaml").is_file() else []
                )
                if isinstance(case, dict)
            ]
            pending_case_ids = {
                str(case.get("id")) for case in case_records
                if case.get("review_required") is True or case.get("manual_confirmation")
            }
            design_document["branch_coverage"] = {
                "total": len(branch_rules),
                **{
                    kind: sum(1 for rule in branch_rules if rule.get("branch_kind") == kind)
                    for kind in ("exception", "failure", "normal", "other")
                },
                "covered": len(branch_case_ids),
                "pending": len(branch_case_ids & pending_case_ids),
            }
            rendered = yaml.safe_dump(design_document, allow_unicode=True, sort_keys=False)
            if design_path.read_text(encoding="utf-8") != rendered:
                design_path.write_text(rendered, encoding="utf-8")
                changed.append(design_path)
    return changed
