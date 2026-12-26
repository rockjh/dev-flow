"""Shared lifeline, activation and text-layout checks for generated Mermaid sequences."""
from collections import Counter
import re
import unicodedata


TECHNICAL_ROLES = frozenset({"service", "middleware", "database", "storage", "external", "executor"})
PARTICIPANT_ROLES = TECHNICAL_ROLES | {"actor", "caller"}

# 可见文字按显示宽度折行；CJK 记 2，ASCII 记 1。限制值是静态兜底，
# 真实压线仍以 scripts/verify-layout.mjs 的浏览器测量为准。
TEXT_WRAP_WIDTH = 32
TEXT_MAX_LINE_WIDTH = 40
SEQUENCE_LAYOUT = ('%%{init: {"sequence": {"wrap": false, "useMaxWidth": false, "actorMargin": 260, '
                   '"diagramMarginX": 120, "messageMargin": 80, "noteMargin": 30, "boxMargin": 12, '
                   '"activationWidth": 14, "messageAlign": "left", "mirrorActors": false}}}%%')
TRANSPARENT_BACKGROUND_RECT = "rect rgba(0, 0, 0, 0)"

_PARTICIPANT_TEXT = re.compile(r"^(\s*(?:participant|actor)\s+\S+\s+as\s+)(.+)$")
_MESSAGE_TEXT = re.compile(r"^(\s*\w+\s*(?:-->>|->>|-->|->|--\)|-\))\s*[+-]?\s*\w+\s*:\s*)(.+)$")
_NOTE_TEXT = re.compile(r"^(\s*Note\s+(?:over|right of|left of)\s+[^:]+:\s*)(.+)$")
_CONTROL_TEXT = re.compile(r"^(\s*(?:alt|opt|loop|par|else|and|critical|option|break)\s+)(.+)$")


def participant_declaration(alias, label, role):
    if role not in PARTICIPANT_ROLES:
        raise ValueError(f"UNKNOWN_PARTICIPANT_ROLE: {role}")
    kind = "participant" if role in TECHNICAL_ROLES else "actor"
    return f"{kind} {alias} as {label}"


def display_width(value):
    """按显示宽度计算：CJK 全角字符记 2，其余记 1。"""
    return sum(2 if unicodedata.east_asian_width(char) in "WFA" else 1 for char in str(value))


# 标识符、表名、主题、URL 等 ASCII 连续串是不可拆的语义单元；中文词组整体折行；
# 中文括号说明“（…）”与前缀绑定成一个原子，避免把表名和它的业务说明拆到两行。
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:/#@$%+=&?~-]+")
# URL 与 HTTP 路径里的占位符、query 都属于同一语义单元；先于通用标识符识别，
# 避免“{id}”被当成散字符后再把占位符拆开。
_URL_TOKEN = re.compile(r"(?:https?://|/)[A-Za-z0-9_{}./:%@!$&'()*+,;=~?\-]+", re.IGNORECASE)
_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_BR = "<br/>"
# 超长标识符只在分隔符之后折行，避免把表名/主题拆成无意义片段。
_IDENTIFIER_SEPARATORS = re.compile(r"(?<=[_./:-])")


def looks_like_url(value):
    """只识别有明确 URL 轮廓的标识：scheme URL、scheme 相对地址或绝对路径。"""
    return re.match(r"(?:https?://|//|/(?=[^\s/]))", str(value), re.IGNORECASE) is not None


def url_break_offsets(value):
    """返回 URL 可折行的字符偏移：完整 segment 的“/”后或完整 query 参数边界。

    主机、端口、scheme、占位符、query 键值、fragment 内部都不可折行。
    偏移表达“前一行包含 text[:offset]，后一行从 text[offset:] 开始；顺序拼接不变”。
    """
    text = str(value)
    length = len(text)
    offsets = set()
    if re.match(r"https?://", text, re.IGNORECASE):
        pos = text.index("://") + 3
        while pos < length and text[pos] not in "/?#":
            pos += 1
        authority_end = pos
        path_start = pos if pos < length and text[pos] == "/" else None
        search_from = authority_end
    elif text.startswith("//"):
        pos = 2
        while pos < length and text[pos] not in "/?#":
            pos += 1
        authority_end = pos
        path_start = pos if pos < length and text[pos] == "/" else None
        search_from = authority_end
    elif text.startswith("/"):
        path_start, search_from = 0, 0
    else:
        return frozenset()

    # 占位符内部不参与边界识别；路径在首个 query 或 fragment 前结束。
    path_end, qmark, depth = length, None, 0
    for index in range(search_from, length):
        char = text[index]
        if char == "{":
            depth += 1
            continue
        if char == "}" and depth:
            depth -= 1
            continue
        if depth:
            continue
        if char in "?#":
            path_end = index
            if char == "?":
                qmark = index
            break

    start = path_start if path_start is not None else path_end
    depth = 0
    for index in range(start, path_end):
        char = text[index]
        if char == "{":
            depth += 1
            continue
        if char == "}" and depth:
            depth -= 1
            continue
        if depth or char != "/":
            continue
        boundary = index + 1
        # 只有确实存在下一段时才是 segment 边界；绝对路径开头的“/”不是边界。
        if boundary >= path_end or (start == 0 and index == 0):
            continue
        if text[boundary] in "/?#":
            continue
        offsets.add(boundary)

    if qmark is not None:
        hash_pos = text.find("#", qmark + 1)
        query_end = hash_pos if hash_pos != -1 else length
        if qmark > 0:
            offsets.add(qmark)
        if qmark + 1 < query_end and text[qmark + 1] not in "&?#":
            offsets.add(qmark + 1)
        depth = 0
        for index in range(qmark + 1, query_end):
            char = text[index]
            if char == "{":
                depth += 1
                continue
            if char == "}" and depth:
                depth -= 1
                continue
            if depth or char != "&":
                continue
            offsets.add(index)
            if index + 1 < query_end and text[index + 1] not in "&?#":
                offsets.add(index + 1)
    return frozenset(offset for offset in offsets if 0 < offset < length)


def _split_url_token(token, width, *, max_line_width=TEXT_MAX_LINE_WIDTH):
    """只在 URL 合法边界折行；单个过长 segment/主机不拆，留给宽度门禁拒绝。"""
    offsets = sorted(url_break_offsets(token))
    if not offsets:
        return [token]
    pieces, start = [], 0
    while display_width(token[start:]) > max_line_width:
        fitting = [offset for offset in offsets
                   if offset > start and display_width(token[start:offset]) <= width]
        if fitting:
            cut = max(fitting)
        else:
            later = [offset for offset in offsets if offset > start]
            if not later:
                break
            cut = min(later)
        if cut <= start:
            break
        pieces.append(token[start:cut])
        start = cut
    if start < len(token):
        pieces.append(token[start:])
    return pieces or [token]


def _join_parenthetical_breaks(value):
    """括号说明是单一语义单元：丢掉夹在未闭合“（…）”里的显式换行。"""
    text, depth, index, result = str(value), 0, 0, ""
    while index < len(text):
        if text.startswith(_BR, index):
            if not depth:
                result += _BR
            index += len(_BR)
            continue
        char = text[index]
        if char == "（":
            depth += 1
        elif char == "）" and depth:
            depth -= 1
        result += char
        index += 1
    return result


def _layout_atoms(value):
    """把可见文字切成排版原子：标识符、括号说明、中文词组和单个符号。"""
    atoms, index, length = [], 0, len(value)
    while index < length:
        char = value[index]
        if char.isspace():
            if atoms and atoms[-1][0] != "space":
                atoms.append(("space", " "))
            index += 1
            continue
        if char == "（":
            end = value.find("）", index)
            if end >= 0:
                group = value[index:end + 1]
                if (atoms and atoms[-1][0] != "space"
                        and display_width(atoms[-1][1] + group) <= TEXT_MAX_LINE_WIDTH):
                    atoms[-1] = (atoms[-1][0], atoms[-1][1] + group)
                else:
                    atoms.append(("group", group))
                index = end + 1
                continue
        match = _URL_TOKEN.match(value, index)
        if match:
            atoms.append(("url", match.group(0)))
            index = match.end()
            continue
        match = _IDENTIFIER.match(value, index)
        if match:
            atoms.append(("identifier", match.group(0)))
            index = match.end()
            continue
        match = _CJK_RUN.match(value, index)
        if match:
            atoms.append(("word", match.group(0)))
            index = match.end()
            continue
        atoms.append(("char", char))
        index += 1
    return atoms


def _split_long_token(token, width, *, identifier):
    """仅在必要时拆超长单元：标识符优先在分隔符后折行，最后才按字符兜底。"""
    pieces, current, size = [], "", 0
    parts = _IDENTIFIER_SEPARATORS.split(token) if identifier else list(token)
    for part in parts:
        if not part:
            continue
        part_width = display_width(part)
        if current and size + part_width > width:
            pieces.append(current)
            current, size = "", 0
        if part_width > width:
            for char in part:
                char_width = display_width(char)
                if current and size + char_width > width:
                    pieces.append(current)
                    current, size = "", 0
                current += char
                size += char_width
        else:
            current += part
            size += part_width
    if current:
        pieces.append(current)
    return pieces or [token]


def _wrap_tokens(value, width):
    """按排版原子折行：标识符与括号说明整体保留，中文词组整体折行。

    标识符（表名、主题、接口名等）一旦拆开就不再是可识别的业务对象；
    “表名（中文说明）”是一个业务对象加它的说明，也不能拆成两行。折行
    优先发生在空格或中文词组边界；只有单个原子超过硬上限时才在分隔符
    后折行。标识符和括号说明允许把当前行撑到 ``TEXT_MAX_LINE_WIDTH``，
    与静态校验上限保持一致，避免渲染器再次机械拆分。
    """
    lines, current, size, pending_space = [], "", 0, False

    def flush():
        nonlocal current, size, pending_space
        if current:
            lines.append(current)
        current, size, pending_space = "", 0, False

    for kind, token in _layout_atoms(str(value)):
        if kind == "space":
            pending_space = bool(current)
            continue
        token_width = display_width(token)
        if token_width > TEXT_MAX_LINE_WIDTH:
            pieces = (_split_url_token(token, width) if kind == "url"
                      else _split_long_token(token, width, identifier=kind == "identifier"))
            space = 1 if pending_space and current else 0
            # 超长标识符的首段仍可并入当前行，避免把“topic: <名称>”拆成孤行。
            if current and size + space + display_width(pieces[0]) <= TEXT_MAX_LINE_WIDTH:
                current += (" " if space else "") + pieces[0]
                size += space + display_width(pieces[0])
                pieces = pieces[1:]
            if pieces:
                flush()
                lines.extend(pieces[:-1])
                current, size = pieces[-1], display_width(pieces[-1])
            pending_space = False
            continue
        space = 1 if pending_space and current else 0
        limit = TEXT_MAX_LINE_WIDTH if kind in {"identifier", "group", "url"} else width
        if current and size + space + token_width > limit:
            flush()
            space = 0
        if space and current:
            current += " "
            size += 1
        current += token
        size += token_width
        pending_space = False
    flush()
    return _BR.join(lines)


def wrap_label(value, width=TEXT_WRAP_WIDTH):
    """保留语义换行，重建括号说明内部换行；不拆标识符、不丢字、不产生空行。"""
    parts = [part for part in _join_parenthetical_breaks(value).split(_BR) if part]
    if not parts:
        return ""
    wrapped = []
    for part in parts:
        wrapped.extend(_wrap_tokens(part, width).split(_BR))
    return _BR.join(line for line in wrapped if line)


def _label_parts(line):
    """返回一行的前缀与可见文字；注释、结构行和空行不参与排版。"""
    if not line.strip() or line.lstrip().startswith("%%"):
        return None
    for pattern in (_PARTICIPANT_TEXT, _MESSAGE_TEXT, _NOTE_TEXT, _CONTROL_TEXT):
        match = pattern.match(line)
        if match:
            return match.group(1), match.group(2)
    return None


def wrap_sequence_labels(diagram, width=TEXT_WRAP_WIDTH, *, participants=True):
    """折行参与者、消息、便签和控制标签，保留注释与结构行原样。"""
    lines = []
    for line in str(diagram).splitlines():
        parts = _label_parts(line)
        skip_participant = not participants and _PARTICIPANT_TEXT.match(line) is not None
        if not parts or skip_participant:
            lines.append(line)
        else:
            lines.append(parts[0] + wrap_label(parts[1], width))
    trailing = "\n" if str(diagram).endswith(("\n", "\r\n")) else ""
    return "\n".join(lines) + trailing


def text_layout_errors(diagram, limit=TEXT_MAX_LINE_WIDTH):
    """静态拒绝超宽且未折行的可见标签；真实几何由渲染后浏览器测量补充。"""
    errors = []
    for number, line in enumerate(str(diagram).splitlines(), 1):
        parts = _label_parts(line)
        if not parts:
            continue
        for segment in parts[1].split("<br/>"):
            visible = re.sub(r"<[^>]+>", "", segment)
            if display_width(visible) > limit:
                errors.append(
                    f"text exceeds {limit} display units on line {number}; insert <br/> at a semantic boundary")
                break
    return errors


def ensure_sequence_layout(diagram):
    """未显式配置时补默认换行与间距，避免渲染器压缩文字或让文字压线。"""
    text = str(diagram)
    lines = text.splitlines()
    if any(line.lstrip().startswith("%%{init:") for line in lines):
        return text
    for index, line in enumerate(lines):
        if line.strip() == "sequenceDiagram":
            lines.insert(index, SEQUENCE_LAYOUT)
            break
    trailing = "\n" if text.endswith(("\n", "\r\n")) else ""
    return "\n".join(lines) + trailing


def _outer_transparent_background(lines):
    """仅剥离包住整图的最外层全透明背景层；其余 rect 留给逐语句校验拒绝。"""
    rects = [index for index, line in enumerate(lines) if line.startswith("rect ")]
    if not rects:
        return lines, None
    start = rects[0]
    error = "rect is only allowed as fully transparent background wrapping the whole diagram"
    if any(line not in {"sequenceDiagram", "autonumber"} for line in lines[:start]):
        return lines, error
    layers = 0
    while start + layers < len(lines) and lines[start + layers] == TRANSPARENT_BACKGROUND_RECT:
        layers += 1
    if (not layers or rects != list(range(start, start + layers))
            or lines[-layers:] != ["end"] * layers):
        return lines, error
    return lines[:start] + lines[start + layers:-layers], None


class Activations:
    """Track exact call identities; closing a view never invents a return."""

    def __init__(self, lines, participants):
        self.lines = lines
        # 所有声明参与者（包括 actor）都可以拥有激活块。
        self.participants = set(participants)
        self.active = {}

    def open(self, key, participant):
        if participant in self.participants:
            if key in self.active:
                raise ValueError(f"DUPLICATE_ACTIVATION: {key}")
            self.active[key] = participant
            self.lines.append(f"activate {participant}")

    def close(self, key):
        participant = self.active.get(key)
        if participant:
            if next(k for k in reversed(self.active) if self.active[k] == participant) != key:
                raise ValueError(f"ACTIVATION_RETURN_ORDER_INVALID: {key}")
            self.active.pop(key)
            self.lines.append(f"deactivate {participant}")

    def boundary(self, retained=()):
        for key in reversed(tuple(self.active)):
            if key not in retained:
                self.lines.append(f"Note over {self.active[key]}: 执行观察到此处，未确认完成")
                self.close(key)


def validate_sequence(diagram, roles=None, *, activation_on_request=False):
    """检查生命线、控制分支与消息端点的激活覆盖。

    所有声明参与者（包括 actor）都必须拥有激活块；每条消息的发送端和
    接收端在消息发生时都必须处于激活状态。``activation_on_request`` 保留
    兼容参数，但不再要求 activate 必须紧跟请求消息：预激活首条消息的
    调用方与接收方是首尾留白所必需的。
    """
    lines = [line.strip() for line in diagram.splitlines() if line.strip() and not line.strip().startswith("%%")]
    if not lines or lines[0] != "sequenceDiagram":
        return ["missing sequenceDiagram header"]
    errors = []
    lines, background_error = _outer_transparent_background(lines)
    if background_error:
        errors.append(background_error)
    if "autonumber" not in lines:
        errors.append("missing autonumber")
    declared = {}
    for line in lines:
        if match := re.fullmatch(r"(participant|actor)\s+(\w+)(?:\s+as\s+.+)?", line):
            kind, alias = match.groups()
            if alias in declared:
                errors.append(f"duplicate participant: {alias}")
            declared[alias] = kind
    if roles is not None:
        for alias, role in roles.items():
            if role not in PARTICIPANT_ROLES or alias not in declared:
                errors.append(f"unknown participant role: {alias}")
            elif (role in TECHNICAL_ROLES) != (declared[alias] == "participant"):
                errors.append(f"participant role/declaration mismatch: {alias}")
    depth = Counter()
    blocks = []
    activated = set()
    message_pattern = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*.*")
    requests = {"->>", "->", "-)", "--)"}
    for index, line in enumerate(lines[1:], 1):
        if match := re.fullmatch(r"(activate|deactivate)\s+(\w+)", line):
            action, alias = match.groups()
            if alias not in declared:
                errors.append(f"activation requires a declared participant: {alias}")
            if action == "activate":
                depth[alias] += 1
                activated.add(alias)
            elif depth[alias] <= 0:
                errors.append(f"deactivate without activation: {alias}")
            else:
                depth[alias] -= 1
        elif line.startswith(("alt ", "opt ", "loop ", "par ")):
            blocks.append((line.split()[0], +depth))
        elif line.startswith(("else ", "and ")):
            expected = "alt" if line.startswith("else ") else "par"
            if not blocks or blocks[-1][0] != expected:
                errors.append(f"unexpected control arm: {line}")
            elif +depth != blocks[-1][1]:
                errors.append(f"activation leaks across control arm: {line}")
        elif line == "end":
            if not blocks:
                errors.append("unmatched end")
            elif +depth != blocks.pop()[1]:
                errors.append("activation depth differs at control exit")
        elif match := message_pattern.fullmatch(line):
            sender, arrow, change, receiver = match.groups()
            if sender not in declared or receiver not in declared:
                errors.append(f"unknown participant in message: {line}")
            sender_active = depth[sender] > 0
            following = lines[index + 1] if index + 1 < len(lines) else ""
            receiver_active = (depth[receiver] > 0 or change == "+"
                               or following == f"activate {receiver}")
            if sender not in declared or not sender_active:
                errors.append(f"message sender lacks activation: {sender}")
            if receiver not in declared or not receiver_active:
                errors.append(f"message receiver lacks activation: {receiver}")
            if change == "+":
                depth[receiver] += 1
                activated.add(receiver)
            elif change == "-":
                if depth[sender] <= 0:
                    errors.append(f"deactivate without activation: {sender}")
                else:
                    depth[sender] -= 1
        elif line.startswith(("Note over ", "Note right of ", "Note left of ")):
            match = re.match(r"Note (?:over|right of|left of)\s+(\w+)(?:\s*,\s*(\w+))?:", line)
            if not match or any(alias not in declared for alias in match.groups() if alias):
                errors.append(f"unknown participant in note: {line}")
        elif line == "autonumber" or line.startswith(("participant ", "actor ")):
            continue
        else:
            errors.append(f"unsupported sequence statement: {line}")
    if blocks:
        errors.append("unclosed control block")
    if +depth:
        errors.append("unclosed activation: " + ", ".join(sorted(+depth)))
    for alias in sorted(declared):
        if alias not in activated:
            errors.append(f"participant lacks activation: {alias}")
    if not declared:
        errors.append("sequence diagram needs at least one participant")
    errors.extend(text_layout_errors(diagram))
    return errors
