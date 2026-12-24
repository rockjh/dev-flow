"""biz-flow 时序图的激活语法规范化与领域校验。"""
from collections import Counter, defaultdict
import re


_EXPLICIT = re.compile(r"^(activate|deactivate)\s+(\w+)\s*$")
_MESSAGE = re.compile(r"^(\w+)\s*(-->>|->>|-->|->|--\)|-\))\s*([+-]?)\s*(\w+)\s*:\s*.*$")
_CONTROL_START = re.compile(r"^(alt|opt|loop|par)(?:\s|$)")
_GAP_COMMENT = re.compile(r"^%%\s*(?:evidence|interaction)\s*:")


def _gap_line(line):
    """空白及证据/交互注释不构成新的处理边界；子流程导航等注释是边界。"""
    value = line.strip()
    return not value or bool(_GAP_COMMENT.match(value))


def _next_statement(lines, index):
    """返回跳过空白/证据/交互注释后的下一条语句索引。"""
    following = index + 1
    while following < len(lines) and _gap_line(lines[following]):
        following += 1
    return following if following < len(lines) else None


def _reactivates_alias(lines, index, alias):
    following = _next_statement(lines, index)
    if following is None:
        return False
    value = lines[following].strip()
    explicit = _EXPLICIT.fullmatch(value)
    if explicit and explicit[1] == "activate" and explicit[2] == alias:
        return True
    message = _MESSAGE.fullmatch(value)
    return bool(message and message[3] == "+" and message[4] == alias)


def _structurally_sound(lines):
    """确认输入图没有激活负深度、控制分支泄漏或未闭合窗口。"""
    depth = Counter()
    blocks = []
    for line in lines:
        value = line.strip()
        if match := _EXPLICIT.fullmatch(value):
            action, alias = match.groups()
            if action == "activate":
                depth[alias] += 1
            elif depth[alias] <= 0:
                return False
            else:
                depth[alias] -= 1
        elif match := _MESSAGE.fullmatch(value):
            sender, _, change, receiver = match.groups()
            if change == "+":
                depth[receiver] += 1
            elif change == "-":
                if depth[sender] <= 0:
                    return False
                depth[sender] -= 1
        elif _CONTROL_START.match(value) or value.startswith("rect "):
            blocks.append((value.split()[0], +depth))
        elif value == "else" or value.startswith("else ") or value == "and" or value.startswith("and "):
            expected = "alt" if value.startswith("else") else "par"
            if not blocks or blocks[-1][0] != expected or +depth != blocks[-1][1]:
                return False
        elif value == "end":
            if not blocks or +depth != blocks.pop()[1]:
                return False
    return not blocks and not (+depth)


def _merge_fragments(lines):
    """合并相邻同 alias 的 deactivate→activate；仅移除两行切换，保留夹层注释。"""
    depth = Counter()
    output = []
    changed = False
    index = 0
    while index < len(lines):
        value = lines[index].strip()
        if match := _EXPLICIT.fullmatch(value):
            action, alias = match.groups()
            if action == "activate":
                depth[alias] += 1
                output.append(lines[index])
                index += 1
                continue
            if depth[alias] <= 0:
                output.append(lines[index])
                index += 1
                continue
            following = index + 1
            while following < len(lines) and _gap_line(lines[following]):
                following += 1
            if following < len(lines):
                next_match = _EXPLICIT.fullmatch(lines[following].strip())
                if (next_match and next_match[1] == "activate" and next_match[2] == alias):
                    # 原图净深度不变：连续窗口只保留原有的激活块，删除两次切换。
                    output.extend(lines[index + 1:following])
                    changed = True
                    index = following + 1
                    continue
            depth[alias] -= 1
            output.append(lines[index])
            index += 1
            continue
        if match := _MESSAGE.fullmatch(value):
            sender, _, change, receiver = match.groups()
            if change == "+":
                depth[receiver] += 1
            elif change == "-" and depth[sender] > 0:
                depth[sender] -= 1
        output.append(lines[index])
        index += 1
    return output, changed


def _collapse_duplicates(lines):
    """移除同一 alias 已激活时的重复 activate 及其配对的 deactivate。"""
    frames = defaultdict(list)
    removed = set()
    for index, line in enumerate(lines):
        value = line.strip()
        if match := _EXPLICIT.fullmatch(value):
            action, alias = match.groups()
            if action == "activate":
                duplicate = bool(frames[alias])
                frames[alias].append({"duplicate": duplicate, "line": index + 1})
                if duplicate:
                    removed.add(index)
            elif not frames[alias]:
                raise ValueError(f"BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: line {index + 1}: "
                                 f"deactivate {alias} has no active window")
            else:
                frame = frames[alias].pop()
                if frame["duplicate"]:
                    removed.add(index)
            continue
        if match := _MESSAGE.fullmatch(value):
            sender, _, change, receiver = match.groups()
            if change == "+":
                if frames[receiver]:
                    raise ValueError(f"BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: line {index + 1}: "
                                     f"inline activation of already active {receiver} needs a manual rewrite")
                frames[receiver].append({"duplicate": False, "line": index + 1})
            elif change == "-":
                if not frames[sender]:
                    raise ValueError(f"BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: line {index + 1}: "
                                     f"inline deactivation of inactive {sender}")
                frame = frames[sender].pop()
                if frame["duplicate"]:
                    raise ValueError(f"BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: line {index + 1}: "
                                     f"inline deactivation closes a duplicate activation of {sender}")
    for alias, stack in frames.items():
        if any(frame["duplicate"] for frame in stack):
            line = next(frame["line"] for frame in stack if frame["duplicate"])
            raise ValueError(f"BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: line {line}: "
                             f"duplicate activation of {alias} has no matching deactivate")
    return [line for index, line in enumerate(lines) if index not in removed], bool(removed)


def normalize_business_activations(diagram):
    """对 biz-flow 图做确定性、幂等的激活语法规范化。

    只处理可证等价的两类问题：同一 alias 已激活时的重复 activate（连同其
    配对的 deactivate 一起去掉），以及中间仅有空白或证据/交互注释的相邻
    deactivate→activate。其他结构一律不猜测，遇到无法安全
    规范化的内联激活等写法时明确失败。
    """
    text = str(diagram)
    lines = text.split("\n")
    if not _structurally_sound(lines):
        raise ValueError("BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: activation depth or control branches are invalid")
    while True:
        lines, collapsed = _collapse_duplicates(lines)
        lines, merged = _merge_fragments(lines)
        if not merged and not collapsed:
            break
    if not _structurally_sound(lines):
        raise ValueError("BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: normalization changed control activation depth")
    result = "\n".join(lines)
    remaining = activation_syntax_errors(result)
    if remaining:
        raise ValueError("BUSINESS_ACTIVATION_NORMALIZATION_UNSAFE: " + remaining[0])
    return result


def activation_syntax_errors(diagram):
    """返回 biz-flow 图禁止的重复/嵌套激活与碎片化窗口诊断。"""
    lines = str(diagram).splitlines()
    depth = Counter()
    errors = []
    for index, line in enumerate(lines):
        value = line.strip()
        if match := _EXPLICIT.fullmatch(value):
            action, alias = match.groups()
            if action == "activate":
                if depth[alias] > 0:
                    errors.append(f"BUSINESS_ACTIVATION_DUPLICATE: line {index + 1}: {alias} is already active; "
                                  "nested or repeated activate is forbidden")
                depth[alias] += 1
            else:
                if depth[alias] > 0:
                    if _reactivates_alias(lines, index, alias):
                        errors.append(f"BUSINESS_ACTIVATION_FRAGMENTED: line {index + 1}: {alias} "
                                      "deactivates and immediately reactivates without an independent "
                                      "processing boundary; merge into one continuous window")
                if depth[alias] > 0:
                    depth[alias] -= 1
            continue
        if match := _MESSAGE.fullmatch(value):
            sender, _, change, receiver = match.groups()
            if change == "+":
                if depth[receiver] > 0:
                    errors.append(f"BUSINESS_ACTIVATION_DUPLICATE: line {index + 1}: {receiver} is already "
                                  "active; nested or repeated activate is forbidden")
                depth[receiver] += 1
            elif change == "-":
                if depth[sender] > 0:
                    depth[sender] -= 1
                if _reactivates_alias(lines, index, sender):
                    errors.append(f"BUSINESS_ACTIVATION_FRAGMENTED: line {index + 1}: {sender} "
                                  "deactivates and immediately reactivates without an independent "
                                  "processing boundary; merge into one continuous window")
    return errors
