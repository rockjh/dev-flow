"""资源消息的视觉折行与完整 HTTP 契约校验；只读原生文本，不改写节点。"""
from __future__ import annotations

import re

from ..core.sequence import (
    TEXT_MAX_LINE_WIDTH, TEXT_WRAP_WIDTH, _IDENTIFIER_SEPARATORS, _layout_atoms,
    display_width, looks_like_url, url_break_offsets,
)

RESOURCE_ID_SPLIT = "RESOURCE_ID_SPLIT"
RESOURCE_DESCRIPTION_SPLIT = "RESOURCE_DESCRIPTION_SPLIT"
RESOURCE_DESCRIPTION_LOST = "RESOURCE_DESCRIPTION_LOST"
RESOURCE_ACTION_LOST = "RESOURCE_ACTION_LOST"
RESOURCE_ACTION_SPLIT = "RESOURCE_ACTION_SPLIT"
RESOURCE_ORDER_INTERLEAVED = "RESOURCE_ORDER_INTERLEAVED"
RESOURCE_RECORD_MISSING = "RESOURCE_RECORD_MISSING"
RESOURCE_RECORD_ALIGNMENT = "RESOURCE_RECORD_ALIGNMENT"
RESOURCE_CAPTION_MISSING = "RESOURCE_CAPTION_MISSING"
HTTP_CONTRACT_SPLIT = "HTTP_CONTRACT_SPLIT"
HTTP_CONTRACT_LOST = "HTTP_CONTRACT_LOST"
HTTP_CONTRACT_MISMATCH = "HTTP_CONTRACT_MISMATCH"
HTTP_CONTRACT_ORDER = "HTTP_CONTRACT_ORDER"

_FIELD_CODES = {
    "resource_id": (RESOURCE_ID_SPLIT, "RESOURCE_ID_SPLIT"),
    "description": (RESOURCE_DESCRIPTION_SPLIT, RESOURCE_DESCRIPTION_LOST),
    "action": (RESOURCE_ACTION_SPLIT, RESOURCE_ACTION_LOST),
}
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")
# HTTP 方法与路径的可见字符集合与 delivery 中已有的 HTTP 契约识别口径保持一致。
_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
_METHOD_RE = re.compile(r"(?<![A-Za-z0-9_])(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)(?=[ \t\r\n]|$)", re.IGNORECASE)
_PATH_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_{}./:%@!$&'()*+,;=~?-#")
_HTTP_TARGET = re.compile(r"(?:https?://|/)[A-Za-z0-9_{}./:%@!$&'()*+,;=~?#\-]+", re.IGNORECASE)


def visual_text(value):
    """把 caption 的真实换行与 Mermaid `<br/>` 统一成视觉行分隔符。"""
    return _BREAK.sub("\n", str(value)).replace("\r\n", "\n").replace("\r", "\n")


def native_caption_texts(raw_nodes):
    """按 connector id 返回原生 caption 的逐行可见文本；多个 caption 按换行连接。

    与 delivery.NativeSequenceAdapter 的多 caption 拼接顺序一致，但不做会丢行的
    空白归一化；归一化 raw 仍保留 caption.text 的真实换行。
    """
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    result = {}
    for node in raw_nodes:
        if not isinstance(node, dict) or node.get("type") != "connector":
            continue
        connector = node.get("connector")
        captions = connector.get("captions") if isinstance(connector, dict) else None
        data = captions.get("data") if isinstance(captions, dict) else None
        if not isinstance(data, list):
            continue
        texts = [item.get("text", "") for item in data
                 if isinstance(item, dict) and isinstance(item.get("text", ""), str)]
        if texts:
            result[node.get("id")] = "\n".join(texts)
    return result


def _caption_text(message, raw_nodes=None, caption_texts=None):
    """读取一条原生消息的视觉文本；有 raw_nodes 时以真实 caption.text 为准。"""
    if caption_texts is None and raw_nodes is not None:
        caption_texts = native_caption_texts(raw_nodes)
    if caption_texts is not None:
        return caption_texts.get(message.get("id"), "")
    captions = message.get("captions", ())
    if isinstance(captions, (list, tuple)):
        return "\n".join(str(item) for item in captions)
    return str(captions)


def _line_contains(message):
    """返回按非空白字符索引的视觉行归属，供定位断点与顺序。"""
    lines = visual_text(message).split("\n")
    flat, owners = [], []
    for line_index, line in enumerate(lines):
        for char_index, char in enumerate(line):
            if not char.isspace():
                flat.append(char)
                owners.append((line_index, char_index))
    return lines, "".join(flat), owners


def _problem(code, message_id, field, detail, *, left=None, right=None):
    if left is not None or right is not None:
        return f"{code}: 消息 {message_id} 字段 {field} 断点 {left!r} | {right!r}；{detail}"
    return f"{code}: 消息 {message_id} 字段 {field}；{detail}"


def _break_sides(occurrence, index, lines, owners):
    """index 是后一字符在 occurrence 内的位置，返回断点两侧的可见片段。"""
    previous = owners[occurrence + index - 1]
    following = owners[occurrence + index]
    left_line = lines[previous[0]]
    right_line = lines[following[0]]
    left = left_line[max(0, previous[1] - 15):previous[1] + 1].strip()
    right = right_line[following[1]:following[1] + 16].strip()
    return left, right


def _norm_field(value):
    return _WHITESPACE.sub(" ", str(value).strip())


def _atom_spans(value):
    """按 core.sequence._layout_atoms 返回原值中的原子区间与类型。"""
    spans, offset = [], 0
    for kind, token in _layout_atoms(value):
        spans.append((offset, offset + len(token), kind, token))
        offset += len(token)
    return spans


def _boundary_issue(field, offset, max_line_width, *, strict=True):
    """校验规范化字段 offset 处的换行是否合法；合法返回 None，否则返回 (原因, 是否 URL)。

    strict=True 用于 resource_id：只能在既有分隔符后断；strict=False 用于描述/动作：
    允许中文词组自然折行，但仍禁止拆开其中的标识符原子或 URL。
    """
    if offset <= 0 or offset >= len(field):
        return ("断点不在字段内部", False)
    spans = _atom_spans(field)
    for start, end, kind, token in spans:
        if offset == start or offset == end:
            # 字段内原子边界允许换行；前提是整个字段确实超过硬预算。
            return None
        if start < offset < end:
            if kind == "url":
                if display_width(token) <= max_line_width:
                    return ("完整 URL 未超过行宽预算，不能拆分", True)
                if offset - start not in url_break_offsets(token):
                    return ("URL 断点不在完整 segment 的 / 后或完整 query 参数边界", True)
                return None
            if kind == "identifier":
                if token[offset - start - 1] not in "_. /:-".replace(" ", ""):
                    return ("标识符断点不在既有分隔符 _ . / : - 之后", False)
                if display_width(token) <= max_line_width:
                    return ("单条标识符未超过行宽预算，不能在其分隔符处拆分", False)
                return None
            if not strict:
                return None
            return (f"断在 {kind} 原子内部，不是已有语义边界", False)
    # offset 落在空格位置：发生在原字段空白处的换行合法。
    if field[offset - 1].isspace() or field[offset].isspace():
        return None
    return ("断点不在已有分隔符或原子边界", False)


def _occurrence_issues(field, occurrence, field_compact, owners, lines, max_line_width, *, resource_id=False):
    """返回 occurrence 跨视觉行时的不合法断点列表：(偏移, 左侧, 右侧, 原因, 是否 URL)。"""
    issues = []
    http_field = looks_like_url(field) or _METHOD_RE.match(field) is not None
    for index in range(1, len(field_compact)):
        previous_line = owners[occurrence + index - 1][0]
        current_line = owners[occurrence + index][0]
        if previous_line == current_line:
            continue
        # 多个空行或相邻换行之间没有字段字符：取后一字符所属行定位真实断点。
        left, right = _break_sides(occurrence, index, lines, owners)
        if resource_id and display_width(field) <= max_line_width:
            issues.append((index, left, right, "资源标识整体未超过行宽预算，必须同一行完整出现", http_field))
            continue
        offset = index  # 去空白后的字段偏移；_boundary_issue 使用原字段索引
        # 重新映射到原始规范化字段：owners 的 compact 下标可能跳过了字段中的空白。
        original_index = 0
        consumed = 0
        for char in field:
            if consumed == index:
                break
            if not char.isspace():
                consumed += 1
            original_index += 1
        issue = _boundary_issue(field, original_index, max_line_width, strict=resource_id)
        if issue is not None:
            issues.append((offset, left, right, issue[0], issue[1]))
    return issues


def _subsequence_gap(compact, field_compact):
    """字段不连续但字符按序可交错时，返回缺口处两侧可见文本；否则 None。"""
    matched, cursor = [], 0
    for char in field_compact:
        found = compact.find(char, cursor)
        if found < 0:
            return None
        matched.append(found)
        cursor = found + 1
    for previous, current in zip(matched, matched[1:]):
        if current > previous + 1:
            return compact[max(0, previous - 12):previous + 1], compact[previous + 1:previous + 17]
    return None


def _occurrences(compact, field_compact):
    result, start = [], 0
    while True:
        found = compact.find(field_compact, start)
        if found < 0:
            return result
        result.append(found)
        start = found + 1


def _field_layout(message_id, field_name, value, text, max_line_width):
    """返回该字段的 (缺失/非法问题列表, 合法出现区间列表)。"""
    split_code, lost_code = _FIELD_CODES[field_name]
    field = _norm_field(value)
    field_compact = _WHITESPACE.sub("", field)
    if not field_compact:
        return ([(lost_code, None, None, f"结构化记录缺少 {field_name}")], [])
    lines, compact, owners = _line_contains(text)
    occurrences = _occurrences(compact, field_compact)
    if not occurrences:
        gap = _subsequence_gap(compact, field_compact)
        if gap is not None:
            return ([(split_code, gap[0], gap[1],
                      f"字段 {field_name} 的字符仍按序存在，但被其它内容交错打断，未保持连续完整")], [])
        return ([(lost_code, None, None, f"原生 caption 缺少完整 {field_name} {value!r}")], [])
    valid, issues = [], []
    for occurrence in occurrences:
        problems = _occurrence_issues(field, occurrence, field_compact, owners, lines, max_line_width,
                                      resource_id=field_name == "resource_id")
        if not problems:
            valid.append((occurrence, occurrence + len(field_compact)))
            continue
        for index, left, right, reason, is_url in problems:
            codes = [split_code]
            if is_url and HTTP_CONTRACT_SPLIT not in codes:
                codes.append(HTTP_CONTRACT_SPLIT)
            issues.append((codes, left, right, reason))
    if issues:
        return (issues, [])
    return ([], valid)


def _http_problem(message_id, field, code, detail, *, left=None, right=None):
    return _problem(code, message_id, field, detail, left=left, right=right)


def _contract_breaks(text, *, message_id, field, expected_targets=None):
    """从任意可见文本提取所有 HTTP 方法与完整目标，并校验契约内换行。

    返回 (契约字典列表, 断点问题列表)。候选 Mermaid 与原生 caption 共用同一实现；
    路径跨行只在 `/` 后、`?` 后、`&` 前后或 method 与 path 之间容许，并逐个用
    url_break_offsets 验证。截断、改变、插入说明都会导致与另一侧契约不等。

    原生 caption 被换行后，紧跟 URL 的普通英文单词无法仅凭语法区分是说明还是路径
    续写：只有拼接结果仍是某个已验收契约目标的前缀时才认定为路径内断点；否则按
    空白边界结束契约，再通过契约比对发现路径改短/替换。
    """
    text = visual_text(text)
    contracts, problems = [], []
    index, length = 0, len(text)
    while index < length:
        match = _METHOD_RE.search(text, index)
        if not match:
            break
        method = match.group(1).upper()
        pos = match.end()
        while pos < length and text[pos] in " \t\n":
            pos += 1
        if pos >= length or not (text[pos] == "/" or re.match(r"https?://", text[pos:], re.IGNORECASE)):
            index = match.end()
            continue
        target = []
        breaks = []
        while pos < length:
            char = text[pos]
            if char == "\n":
                next_pos = pos + 1
                while next_pos < length and text[next_pos] in " \t\n":
                    next_pos += 1
                if next_pos >= length:
                    break
                # 下一行若是另一个独立 HTTP 契约，不能拼进本路径。
                next_method = _METHOD_RE.match(text, next_pos)
                if next_method and next_method.end() < length and text[next_method.end()] in " \t\n":
                    break
                previous = target[-1] if target else ""
                following = text[next_pos]
                if following not in _PATH_CHARS:
                    break
                run_end = next_pos
                while run_end < length and text[run_end] in _PATH_CHARS and text[run_end] != "\n":
                    run_end += 1
                probe = "".join(target) + text[next_pos:run_end]
                if expected_targets is not None:
                    if not any(item.startswith(probe) for item in expected_targets):
                        break
                breaks.append({"offset": len("".join(target)),
                               "left": "".join(target)[-15:],
                               "right": text[next_pos:next_pos + 16].split("\n")[0]})
                pos = next_pos
                continue
            if char in _PATH_CHARS:
                target.append(char)
                pos += 1
                continue
            break
        joined = "".join(target)
        if joined:
            allowed = url_break_offsets(joined)
            valid_breaks = []
            for item in breaks:
                if item["offset"] not in allowed:
                    problems.append(_http_problem(
                        message_id, field, HTTP_CONTRACT_SPLIT,
                        f"HTTP {method} {joined} 在 URL segment、主机、占位符或 query 键值内部换行，"
                        "只允许完整 segment 的 / 后或完整 query 参数边界换行",
                        left=item["left"], right=item["right"]))
                else:
                    valid_breaks.append(item["offset"])
            contracts.append({"method": method, "target": joined, "breaks": tuple(valid_breaks),
                              "message_id": message_id, "field": field})
        index = max(pos, match.end())
    return contracts, problems


def _contract_key(contract):
    return contract["method"], contract["target"]


def _mermaid_labels(mermaid):
    """逐条返回已验收 Mermaid 的可见标签文本（不忽略任何带 HTTP 的标签）。"""
    from ..core.sequence import _label_parts
    labels = []
    for number, line in enumerate(str(mermaid).splitlines(), 1):
        parts = _label_parts(line)
        if parts and parts[1].strip():
            labels.append((f"已验收 Mermaid 第 {number} 行", parts[1]))
    return labels


def _structured_http_boundaries(text, records):
    """仅按完整资源契约和紧随字段定位边界；契约内部真实换行原样保留。"""
    targets = set()
    for suffix, following, target in records:
        pattern = r"\s*".join(re.escape(char) for char in suffix)
        match = re.search(pattern + r"(?=\s*" + re.escape(following) + ")", text)
        if match:
            text = text[:match.end()] + "\n" + text[match.end():]
            targets.add(target)
    return text, targets


def http_contract_problems(mermaid, messages, message_resources=None, *, raw_nodes=None,
                           caption_texts=None, width=TEXT_WRAP_WIDTH, max_line_width=TEXT_MAX_LINE_WIDTH):
    """从已验收 Mermaid 与原生真实换行文本分别提取完整 HTTP 方法+路径并逐个核对。

    比较的是契约内容与顺序，结构化 resource_id 只辅助识别 URL 与紧随英文
    描述的边界，不能替代 Mermaid 或原生实际文本。Mermaid 中合法 `<br/>`
    只允许位于 method/path 之间或 URL 的 segment/query 参数边界。返回带
    HTTP_CONTRACT_* reason code 的中文问题说明；无问题返回 []。
    """
    del width
    if not isinstance(messages, (list, tuple)):
        raise ValueError("messages 必须是列表")
    structured_records = []
    if isinstance(message_resources, (list, tuple)):
        for position, record in enumerate(message_resources, 1):
            if not isinstance(record, dict) or not isinstance(record.get("resource_id"), str):
                continue
            structured, _ = _contract_breaks(
                record["resource_id"], message_id=f"第 {position} 条资源记录", field="resource_id")
            for wanted in structured:
                suffix = wanted["method"] + " " + wanted["target"]
                for field in ("description", "action"):
                    value = record.get(field, "")
                    if isinstance(value, str) and value:
                        structured_records.append((suffix, value, wanted["target"]))
    expected, problems = [], []
    for source, label in _mermaid_labels(mermaid):
        text, expected_targets = _structured_http_boundaries(visual_text(label), structured_records)
        contracts, source_problems = _contract_breaks(
            text, message_id=source, field="Mermaid",
            expected_targets=expected_targets or None)
        for contract in contracts:
            contract["message_id"] = source
        expected.extend(contracts)
        problems.extend(source_problems)
    actual = []
    for position, message in enumerate(messages, 1):
        if not isinstance(message, dict):
            raise ValueError(f"第 {position} 条原生消息不是对象")
        identifier = message.get("id", f"第 {position} 条消息")
        text = _caption_text(message, raw_nodes=raw_nodes, caption_texts=caption_texts)
        record = message_resources[position - 1] if (
            isinstance(message_resources, (list, tuple))
            and len(message_resources) == len(messages)) else None
        if isinstance(record, dict):
            resource_id = record.get("resource_id", "")
            if isinstance(resource_id, str):
                structured, _ = _contract_breaks(resource_id, message_id=identifier, field="resource_id")
                expected_targets = {item["target"] for item in structured}
                records = [(wanted["method"] + " " + wanted["target"], record[field], wanted["target"])
                           for wanted in structured for field in ("description", "action")
                           if isinstance(record.get(field), str) and record[field]]
                text, _ = _structured_http_boundaries(text, records)
        contracts, source_problems = _contract_breaks(
            text, message_id=identifier, field="caption",
            expected_targets=({item["target"] for item in expected} | expected_targets) or None)
        actual.extend(contracts)
        problems.extend(source_problems)
    if [_contract_key(item) for item in expected] == [_contract_key(item) for item in actual]:
        return list(dict.fromkeys(problems))
    if not expected:
        for contract in actual:
            problems.append(_problem(
                HTTP_CONTRACT_MISMATCH, contract["message_id"], "caption",
                f"原生出现已验收 Mermaid 未声明的 HTTP 契约 {contract['method']} {contract['target']}"))
        return list(dict.fromkeys(problems))
    expected_keys = [_contract_key(item) for item in expected]
    actual_keys = [_contract_key(item) for item in actual]
    if sorted(expected_keys) == sorted(actual_keys):
        for position, (wanted, got) in enumerate(zip(expected, actual), 1):
            if _contract_key(wanted) != _contract_key(got):
                problems.append(_problem(
                    HTTP_CONTRACT_ORDER, got["message_id"], "caption",
                    f"第 {position} 个 HTTP 契约顺序变化：期望 {wanted['method']} {wanted['target']}，"
                    f"实际 {got['method']} {got['target']}"))
        return list(dict.fromkeys(problems))
    remaining_actual = list(actual)
    for wanted in expected:
        match = next((item for item in remaining_actual if _contract_key(item) == _contract_key(wanted)), None)
        if match is None:
            problems.append(_problem(
                HTTP_CONTRACT_LOST, wanted["message_id"], "caption",
                f"已验收 HTTP 契约 {wanted['method']} {wanted['target']} 在原生 caption 中缺失、改短或被替换；"
                f"实际存在 {[(item['method'], item['target']) for item in actual] or '无'}"))
            continue
        remaining_actual.remove(match)
    for extra in remaining_actual:
        problems.append(_problem(
            HTTP_CONTRACT_MISMATCH, extra["message_id"], "caption",
            f"原生 HTTP 契约 {extra['method']} {extra['target']} 与已验收 Mermaid {expected_keys} 不等"))
    if not problems:
        problems.append(_problem(HTTP_CONTRACT_MISMATCH, "原生 caption", "caption",
                                 f"HTTP 契约期望 {expected_keys}，实际 {actual_keys}"))
    return list(dict.fromkeys(problems))


def resource_wrap_problems(messages, message_resources, *, raw_nodes=None, caption_texts=None,
                           mermaid=None, width=TEXT_WRAP_WIDTH, max_line_width=TEXT_MAX_LINE_WIDTH):
    """检查原生资源消息的视觉折行、字段保留/顺序与完整 HTTP 契约。

    messages 为 NativeSequenceAdapter.extract() 返回的消息 dict，按实际排序；其中
    captions 若来自适配器已被去空白，必须同时传 raw_nodes 才能看到真实换行。
    不传 raw_nodes 时，直接读取 messages[i]["captions"] 的原样字符串（或调用方
    传入的 caption_texts）。message_resources 是与 messages 对齐的列表，每条为
    资源记录 dict 或 None；None 表示调用方声明的非资源消息。message_resources
    整体为 None 表示未提供结构化输入，本函数不重复报缺失（由接线门禁负责）。
    """
    if not isinstance(messages, (list, tuple)):
        raise ValueError("messages 必须是列表")
    if message_resources is None:
        return []
    if not isinstance(message_resources, (list, tuple)):
        raise ValueError("message_resources 必须是列表")
    if len(message_resources) != len(messages):
        return [_problem(RESOURCE_RECORD_ALIGNMENT, "原生消息", "message_resources",
                         f"资源记录数 {len(message_resources)} 与原生消息数 {len(messages)} 不一致")]
    if caption_texts is None and raw_nodes is not None:
        caption_texts = native_caption_texts(raw_nodes)
    problems = []
    for position, (message, record) in enumerate(zip(messages, message_resources), 1):
        if not isinstance(message, dict):
            raise ValueError(f"第 {position} 条原生消息不是对象")
        if record is None:
            continue
        message_id = message.get("id", f"第 {position} 条消息")
        if not isinstance(record, dict):
            problems.append(_problem(RESOURCE_RECORD_MISSING, message_id, "record",
                                     "资源记录必须是 dict 或 None"))
            continue
        text = _caption_text(message, raw_nodes=raw_nodes, caption_texts=caption_texts)
        if not text.strip():
            problems.append(_problem(RESOURCE_CAPTION_MISSING, message_id, "caption",
                                     "原生消息缺少真实可见 caption，无法验证资源折行"))
            continue
        found_ranges = []
        failed_fields = set()
        for field_name in ("resource_id", "description", "action"):
            value = record.get(field_name)
            if not isinstance(value, str) or not value.strip():
                problems.append(_problem(RESOURCE_RECORD_MISSING, message_id, field_name,
                                         f"结构化资源记录缺少有效 {field_name}"))
                failed_fields.add(field_name)
                found_ranges.append(None)
                continue
            issues, valid = _field_layout(message_id, field_name, value, text, max_line_width)
            for issue in issues:
                codes, left, right, detail = issue
                if isinstance(codes, str):
                    codes = [codes]
                for code in codes:
                    problems.append(_problem(code, message_id, field_name, detail, left=left, right=right))
            if valid:
                found_ranges.append(valid)
            else:
                failed_fields.add(field_name)
                found_ranges.append(None)
        # 字段存在但顺序/交错错误：按原记录顺序取不重叠的合法出现区间。
        previous_end = 0
        ordered = True
        for field_name, ranges in zip(("resource_id", "description", "action"), found_ranges):
            if ranges is None:
                continue
            chosen = next((item for item in ranges if item[0] >= previous_end), None)
            if chosen is None:
                ordered = False
                problems.append(_problem(
                    RESOURCE_ORDER_INTERLEAVED, message_id, field_name,
                    f"字段 {field_name} 虽存在，但未按 resource_id → description → action 顺序连续出现，"
                    "疑似被其他字段或说明交错/重排"))
            else:
                previous_end = chosen[1]
        if not ordered:
            continue
    if mermaid is not None:
        problems.extend(http_contract_problems(
            mermaid, messages, message_resources, raw_nodes=raw_nodes,
            caption_texts=caption_texts, width=width, max_line_width=max_line_width))
    return list(dict.fromkeys(problems))
