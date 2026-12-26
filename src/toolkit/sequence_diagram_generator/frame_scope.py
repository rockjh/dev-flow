"""独立复核原生控制框的局部业务范围，不读取扩框脚本的 summary。

本模块先从源 Mermaid 重建控制树（真实父子与 alt/else 分支行），再把 raw 的
原生生命线几何、消息端点和单列控制框与其绑定，自内向外重新推导期望范围。
因此它既不信任 JSON 里的参与方审计字段，也不把纵向包含当作父子事实来源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import re
from typing import Any

# 与 Skill 脚本同名的契约常量；复核侧独立声明，避免依赖 JavaScript 实现。
FRAME_SIDE_INSET = 24.0
FRAME_NEST_INSET = 16.0
FRAME_TITLE_ROW_MIN_HEIGHT = 56.0
FRAME_SCOPE_EPSILON = 1e-6
FRAME_KINDS = frozenset({"alt", "loop", "opt"})

_MESSAGE = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*(.*)")
_PARTICIPANT = re.compile(r"(participant|actor)\s+(\w+)(?:\s+as\s+(.+))?")
_CONTROL = re.compile(r"(alt|opt|loop|par|else|and)\s+(.*)")
_ACTIVATION = re.compile(r"(activate|deactivate)\s+(\w+)")


def _visible(value: Any) -> str:
    """与既有原生规则一致的可见文本比较：只移除 <br/> 与空白。"""
    return re.sub(r"\s+", "", re.sub(r"<br\s*/?>", "", str(value), flags=re.IGNORECASE))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _finite(value: Any, label: str, *, positive: bool = False, non_negative: bool = True) -> float:
    if not _number(value):
        raise ValueError(f"{label} 必须是有限数值")
    if positive and value <= 0:
        raise ValueError(f"{label} 必须是正的有限数值")
    if non_negative and value < 0:
        raise ValueError(f"{label} 不能为负数")
    return float(value)


@dataclass
class _Message:
    order: int
    line: int
    sender_alias: str
    receiver_alias: str
    caption: str
    owner: _Frame | None
    raw_id: str | None = None


@dataclass
class _Branch:
    label: str
    line: int


@dataclass
class _Frame:
    kind: str
    label: str
    line: int
    parent: _Frame | None
    branches: list[_Branch]
    children: list[_Frame] = field(default_factory=list)
    direct_messages: list[_Message] = field(default_factory=list)
    raw: dict[str, Any] | None = None
    expected_left: float = 0.0
    expected_right: float = 0.0
    range_source: str = ""
    frame_participant_ids: list[str] = field(default_factory=list)
    frame_participant_aliases: list[str] = field(default_factory=list)
    direct_message_ids: list[str] = field(default_factory=list)


@dataclass
class _Source:
    participants: dict[str, tuple[str, bool]]
    messages: list[_Message]
    frames: list[_Frame]


def _parse_tree(mermaid: str) -> _Source:
    """重建源控制树；只接受本助手已确认的 alt/opt/loop 和普通消息。"""
    if not isinstance(mermaid, str) or not mermaid.strip():
        raise ValueError("缺少源 Mermaid；无法区分真实父子框与 alt/else 兄弟分支")
    lines = [line.strip() for line in mermaid.splitlines()
             if line.strip() and not line.strip().startswith("%%")]
    if not lines or lines[0] != "sequenceDiagram":
        raise ValueError("源 Mermaid 不是 sequenceDiagram 时序图")
    participants: dict[str, tuple[str, bool]] = {}
    messages: list[_Message] = []
    frames: list[_Frame] = []
    stack: list[_Frame] = []
    for index, line in enumerate(lines[1:], 2):
        match = _PARTICIPANT.fullmatch(line)
        if match:
            kind, alias, label = match.groups()
            if alias in participants:
                raise ValueError(f"源 Mermaid 第 {index} 行参与者 {alias} 重复声明")
            participants[alias] = (_visible(label or alias), kind == "actor")
            continue
        match = _MESSAGE.fullmatch(line)
        if match:
            sender, _, _, receiver, caption = match.groups()
            if sender not in participants or receiver not in participants:
                raise ValueError(f"源 Mermaid 第 {index} 行消息端点不是已声明参与者：{line}")
            owner = stack[-1] if stack else None
            message = _Message(len(messages), index, sender, receiver, _visible(caption), owner)
            messages.append(message)
            if owner is not None:
                owner.direct_messages.append(message)
            continue
        match = _CONTROL.fullmatch(line)
        if match:
            kind, label = match.groups()
            if kind in {"par", "and"}:
                raise ValueError(f"源 Mermaid 第 {index} 行使用不支持的控制框 {kind}；只支持 alt/opt/loop")
            if kind == "else":
                if not stack or stack[-1].kind != "alt":
                    raise ValueError(f"源 Mermaid 第 {index} 行 else 没有对应的 alt")
                stack[-1].branches.append(_Branch(_visible(label), index))
                continue
            parent = stack[-1] if stack else None
            frame = _Frame(kind, _visible(label), index, parent, [_Branch(_visible(label), index)])
            if parent is not None:
                parent.children.append(frame)
            frames.append(frame)
            stack.append(frame)
            continue
        match = _ACTIVATION.fullmatch(line)
        if match:
            if match.group(2) not in participants:
                raise ValueError(f"源 Mermaid 第 {index} 行激活未知参与者 {match.group(2)}")
            continue
        if line == "end":
            if not stack:
                raise ValueError(f"源 Mermaid 第 {index} 行多出 end")
            stack.pop()
            continue
        if line in {"autonumber"} or line.startswith(("Note ", "note ")):
            continue
        raise ValueError(f"源 Mermaid 第 {index} 行不是当前适配器支持的时序语句：{line}")
    if stack:
        raise ValueError("源 Mermaid 控制框没有闭合")
    if not participants or not messages:
        raise ValueError("源 Mermaid 缺少参与者或有序消息")
    return _Source(participants, messages, frames)


def _source_model(mermaid: str) -> _Source:
    """用既有 Mermaid 期望校验语句合法性，再与自己的控制树逐项对账。"""
    source = _parse_tree(mermaid)
    # 延迟导入：delivery 会在最终原生报告里导入本模块，避免模块初始化时成环。
    from .delivery import sequence_expectation

    expected = sequence_expectation(mermaid)
    declared = {alias: (label, bool(is_actor))
                for alias, (label, is_actor) in expected["participants"]}
    if declared != source.participants:
        raise ValueError("源 Mermaid 的参与者身份或角色与控制树解析结果不一致")
    if [(m.sender_alias, m.receiver_alias, m.caption) for m in source.messages] != [
            (m["sender_alias"], m["receiver_alias"], m["caption"]) for m in expected["messages"]]:
        raise ValueError("源 Mermaid 的消息顺序与既有顺序期望不一致")
    actual_frames = [(frame.kind, tuple(branch.label for branch in frame.branches))
                     for frame in source.frames]
    if actual_frames != list(expected["frames"]):
        raise ValueError("源 Mermaid 的控制树与既有控制框期望不一致")
    return source


def _raw_frames(raw_nodes: list[Any], by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """读取单列控制框的真实列宽、行高与标题；拒绝未知结构，不读取审计摘要。"""
    result = []
    for node in raw_nodes:
        if node.get("type") != "combined_fragment":
            continue
        identifier = node["id"]
        if node.get("parent_id"):
            raise ValueError(f"{identifier} 存在父容器，不能按顶层单列控制框复核")
        table = node.get("table")
        if not isinstance(table, dict) or not isinstance(table.get("meta"), dict) or not isinstance(
                table.get("cells"), list):
            raise ValueError(f"{identifier} 缺少原生 table 结构")
        meta = table["meta"]
        if meta.get("col_num") != 1 or not isinstance(meta.get("col_sizes"), list) or len(meta["col_sizes"]) != 1:
            raise ValueError(f"{identifier} 不是单列表格分组框，不能按已确认的平铺方案复核")
        rows = meta.get("row_sizes")
        if not isinstance(meta.get("row_num"), int) or isinstance(meta.get("row_num"), bool) or meta["row_num"] < 1:
            raise ValueError(f"{identifier} 的行数无效")
        if not isinstance(rows, list) or len(rows) != meta["row_num"]:
            raise ValueError(f"{identifier} 的行结构不完整")
        heights = [_finite(row, f"{identifier}.table.meta.row_sizes[{index}]", positive=True)
                   for index, row in enumerate(rows)]
        x = _finite(node.get("x"), f"{identifier}.x", non_negative=False)
        y = _finite(node.get("y"), f"{identifier}.y")
        # 转换器原始稿的 node.width 可以为 0，此时真实宽度只在 col_sizes[0]。
        width = _finite(node.get("width"), f"{identifier}.width")
        height = _finite(node.get("height"), f"{identifier}.height")
        column_width = _finite(meta["col_sizes"][0], f"{identifier}.table.meta.col_sizes[0]", positive=True)
        if width != 0 and abs(width - column_width) > FRAME_SCOPE_EPSILON:
            raise ValueError(f"{identifier} 的宽度与列宽不一致")
        cells = table["cells"]
        if any(not isinstance(cell, dict) for cell in cells):
            raise ValueError(f"{identifier} 的 cells 中存在非对象单元格")

        def cells_at(row: int, column: int) -> list[dict[str, Any]]:
            return [cell for cell in cells if cell.get("row_index") == row and cell.get("col_index") == column]

        titles = cells_at(1, 1)
        if len(titles) != 1 or not isinstance(titles[0].get("text"), dict) or not isinstance(
                titles[0]["text"].get("text"), str):
            raise ValueError(f"{identifier} 缺少唯一的首行标题")
        kind = titles[0]["text"]["text"].strip().lower()
        if kind not in FRAME_KINDS:
            raise ValueError(f"控制框 {identifier} 的类型 {kind or '空'} 不受支持；只支持 alt/opt/loop")
        branches = []
        for row in range(2, meta["row_num"] + 1):
            entries = cells_at(row, 1)
            if len(entries) != 1 or not isinstance(entries[0].get("text"), dict) or not isinstance(
                    entries[0]["text"].get("text"), str):
                raise ValueError(f"{identifier} 缺少第 {row} 行分支标题，与控制树不一致")
            label = entries[0]["text"]["text"].strip()
            if label.startswith("[") and label.endswith("]"):
                label = label[1:-1]
            branches.append(_visible(label))
        result.append({
            "id": identifier, "kind": kind, "branches": branches, "x": x, "y": y,
            "width": column_width, "node_width": width, "height": height,
            "title_row": heights[0], "rows": heights, "bottom": y + sum(heights),
        })
    return result


def _raw_model(raw_nodes: Any, source: _Source) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """绑定 raw 生命线与 Mermaid 参与者，并把消息按 y 顺序绑定到源消息。"""
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    if any(not isinstance(node, dict) for node in raw_nodes):
        raise ValueError("原生导出 nodes 中存在非对象节点")
    by_id: dict[str, dict[str, Any]] = {}
    for node in raw_nodes:
        identifier = node.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("原生节点缺少唯一字符串 id")
        if identifier in by_id:
            raise ValueError(f"原生节点 id 重复：{identifier}")
        by_id[identifier] = node

    frames = _raw_frames(raw_nodes, by_id)
    # 复用版本化适配器对生命线、激活条和连接线形状的既有关键校验；
    # 但控制框的列/行结构和标题仍由上面的独立读取建立，参与方不取任何 summary。
    from .delivery import NativeSequenceAdapter

    actors, _, _, raw_messages = NativeSequenceAdapter(raw_nodes).extract()

    # 生命线仅接受顶层、可测量、类型已知且标签唯一的原始导出行。
    for node in raw_nodes:
        if node.get("type") != "life_line":
            continue
        identifier = node["id"]
        if node.get("parent_id"):
            raise ValueError(f"生命线 {identifier} 存在父容器，不能按当前顶层坐标复核")
        _finite(node.get("x"), f"{identifier}.x")
        _finite(node.get("y"), f"{identifier}.y")
        _finite(node.get("width"), f"{identifier}.width", positive=True)
        _finite(node.get("height"), f"{identifier}.height")
        lifeline = node.get("lifeline")
        if not isinstance(lifeline, dict):
            raise ValueError(f"生命线 {identifier} 缺少生命周期几何")
        _finite(lifeline.get("size"), f"{identifier}.lifeline.size")
        if lifeline.get("type") not in {"actor_lifeline", "round_rect"}:
            raise ValueError(f"生命线 {identifier} 的类型 {lifeline.get('type')} 不受支持")
    # 连线只接受原始导出中直属生命线的节点，不能借由 group/section 坐标猜端点。
    for node in raw_nodes:
        if node.get("type") == "connector" and node.get("parent_id"):
            parent = by_id.get(node["parent_id"])
            if not parent or parent.get("type") != "life_line":
                raise ValueError(f"连线 {node['id']} 的父容器不是原始转换的生命线，不能绑定端点参与方")

    actor_by_label: dict[str, dict[str, Any]] = {}
    for actor in actors:
        label = _visible(str(actor.get("label", "")))
        if not label:
            raise ValueError(f"生命线 {actor['id']} 缺少可见标签，无法绑定 Mermaid 参与者")
        if label in actor_by_label:
            raise ValueError(f"原生生命线标签重复，无法唯一绑定 Mermaid 参与者：{label}")
        actor_by_label[label] = actor
    alias_to_actor: dict[str, dict[str, Any]] = {}
    for alias, (label, is_actor) in source.participants.items():
        actor = actor_by_label.get(label)
        if actor is None:
            raise ValueError(f"Mermaid 参与者 {alias}（{label}）找不到对应的原生 life_line")
        if bool(actor.get("actor")) != is_actor:
            raise ValueError(f"参与者 {alias} 的角色与原生生命线 {actor['id']} 的类型不一致")
        alias_to_actor[alias] = actor
    if len(alias_to_actor) != len(actors):
        missing = sorted(set(actor["id"] for actor in actors) - {actor["id"] for actor in alias_to_actor.values()})
        raise ValueError(f"原生生命线与 Mermaid 参与者数量不一致，未绑定生命线：{'、'.join(missing)}")

    raw_messages = sorted(raw_messages, key=lambda message: (message["y"], message["order"]))
    for first, second in zip(raw_messages, raw_messages[1:]):
        if abs(first["y"] - second["y"]) <= FRAME_SCOPE_EPSILON:
            raise ValueError(f"消息 {first['id']} 与 {second['id']} 纵向同高，无法唯一绑定 Mermaid 消息顺序")
    if len(raw_messages) != len(source.messages):
        raise ValueError(
            f"原生消息数 {len(raw_messages)} 与源 Mermaid 消息数 {len(source.messages)} 不一致，不能绑定控制框参与方")
    for index, (actual, wanted) in enumerate(zip(raw_messages, source.messages), 1):
        sender = alias_to_actor[wanted.sender_alias]
        receiver = alias_to_actor[wanted.receiver_alias]
        if actual["sender_id"] != sender["id"] or actual["receiver_id"] != receiver["id"]:
            raise ValueError(
                f"第 {index} 条消息 {actual['id']} 的起止参与方与源 Mermaid 第 {wanted.line} 行不一致")
        # 原生适配器给出的 captions 已去除换行与空白；比较可见文本而非其元组 repr。
        if _visible("".join(actual["captions"])) != wanted.caption:
            raise ValueError(
                f"第 {index} 条消息 {actual['id']} 的文案与源 Mermaid 第 {wanted.line} 行不一致")
        wanted.raw_id = actual["id"]
    return frames, alias_to_actor


def _bind_frames(source: _Source, frames: list[dict[str, Any]]) -> None:
    """用源控制树先序与严格纵向包含对照，绑定真实父子关系与直属消息归属。"""
    if len(frames) != len(source.frames):
        raise ValueError(f"原生控制框数 {len(frames)} 与源 Mermaid 控制框数 {len(source.frames)} 不一致")
    ordered = sorted(frames, key=lambda frame: (frame["y"], -frame["bottom"], frame["x"], frame["id"]))
    for tree, raw in zip(source.frames, ordered):
        if raw["kind"] != tree.kind:
            raise ValueError(
                f"控制框结构与源 Mermaid 不一致：Mermaid 第 {tree.line} 行是 {tree.kind}（{tree.label}），"
                f"对应纵向位置 {raw['id']} 是 {raw['kind']}")
        expected_labels = [branch.label for branch in tree.branches]
        if raw["branches"] != expected_labels:
            raise ValueError(
                f"控制框 {raw['id']} 的分支与源 Mermaid 第 {tree.line} 行 {tree.kind} 不一致："
                f"原生 {raw['branches']!r}，源 {expected_labels!r}")
        tree.raw = raw
        raw["tree"] = tree

    for index, first in enumerate(frames):
        for second in frames[index + 1:]:
            overlap = min(first["bottom"], second["bottom"]) - max(first["y"], second["y"])
            if overlap <= FRAME_SCOPE_EPSILON:
                continue
            first_contains = first["y"] <= second["y"] + FRAME_SCOPE_EPSILON and first["bottom"] >= second["bottom"] - FRAME_SCOPE_EPSILON
            second_contains = second["y"] <= first["y"] + FRAME_SCOPE_EPSILON and second["bottom"] >= first["bottom"] - FRAME_SCOPE_EPSILON
            if first_contains == second_contains:
                raise ValueError(f"控制框 {first['id']} 与 {second['id']} 纵向相交但不是严格嵌套，无法确定边框层级")
    for raw in frames:
        containers = [candidate for candidate in frames if candidate is not raw
                      and candidate["y"] <= raw["y"] + FRAME_SCOPE_EPSILON
                      and candidate["bottom"] >= raw["bottom"] - FRAME_SCOPE_EPSILON
                      and (candidate["y"] < raw["y"] - FRAME_SCOPE_EPSILON
                           or candidate["bottom"] > raw["bottom"] + FRAME_SCOPE_EPSILON)]
        native_parent = None
        if containers:
            containers.sort(key=lambda candidate: (candidate["bottom"] - candidate["y"], candidate["id"]))
            native_parent = containers[0]
        tree_parent = raw["tree"].parent
        expected_parent = tree_parent.raw if tree_parent is not None else None
        if (native_parent["id"] if native_parent else None) != (expected_parent["id"] if expected_parent else None):
            raise ValueError(
                f"控制框 {raw['id']} 的原生纵向嵌套与源 Mermaid 的真实父子关系不一致："
                f"纵向父框 {native_parent['id'] if native_parent else '无'}，"
                f"源父子框 {expected_parent['id'] if expected_parent else '无'}")


def _first_aliases(messages: list[_Message]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for message in messages:
        for alias in (message.sender_alias, message.receiver_alias):
            if alias not in seen:
                seen.add(alias)
                result.append(alias)
    return result


def _in_subtree(owner: _Frame | None, frame: _Frame) -> bool:
    while owner is not None:
        if owner is frame:
            return True
        owner = owner.parent
    return False


def _derive(source: _Source, alias_to_actor: dict[str, dict[str, Any]]) -> None:
    """按直属消息参与方自内向外推导每框的期望左右边界与审计集合。"""
    for tree in source.frames:
        if tree.raw is None:
            raise ValueError(f"控制框 Mermaid 第 {tree.line} 行 {tree.kind} 没有对应原生框")
        direct = list(tree.direct_messages)
        subtree = [message for message in source.messages if _in_subtree(message.owner, tree)]
        direct_aliases = _first_aliases(direct)
        frame_aliases = _first_aliases(subtree)
        raw = tree.raw
        tree.direct_message_ids = [message.raw_id for message in direct]
        tree.frame_participant_ids = [alias_to_actor[alias]["id"] for alias in frame_aliases]
        tree.frame_participant_aliases = frame_aliases
        tree.range_source = ("messages+children" if direct and tree.children else
                             "messages" if direct else "children" if tree.children else "")
        if not direct and not tree.children:
            raise ValueError(
                f"控制框 {raw['id']}（{tree.kind}，Mermaid 第 {tree.line} 行 {tree.label}）"
                "没有直接消息也没有直接子框，无法证实业务范围；不得用全图生命线掩盖空框")

        tree._direct_aliases = direct_aliases

    def calculate(tree):
        # 先算真实子框，不能拿尚未计算的默认 0 边界参与父框并集。
        for child in tree.children:
            calculate(child)
        left, right = math.inf, -math.inf
        if tree._direct_aliases:
            actors = [alias_to_actor[alias] for alias in tree._direct_aliases]
            minimum = min(actor["x"] for actor in actors)
            maximum = max(actor["x"] + actor["width"] for actor in actors)
            left = max(0.0, minimum - FRAME_SIDE_INSET)
            right = maximum + FRAME_SIDE_INSET
        for child in tree.children:
            left = min(left, child.expected_left)
            right = max(right, child.expected_right)
        if tree.children:
            left -= FRAME_NEST_INSET
            right += FRAME_NEST_INSET
        if not math.isfinite(left) or not math.isfinite(right) or right <= left:
            raise ValueError(f"控制框 {tree.raw['id']} 没有可计算的有效横向范围")
        tree.expected_left, tree.expected_right = left, right

    for tree in source.frames:
        if tree.parent is None:
            calculate(tree)

    for tree in source.frames:
        if tree.children:
            continue
        if not tree.direct_messages:
            raise ValueError(
                f"控制框 {tree.raw['id']} 没有直接消息可确定业务范围；参与方 {tree.frame_participant_ids}")
        # 叶子框的直属参与方就是该子树全部参与方，二者必须一致。
        direct_ids = {alias_to_actor[alias]["id"] for alias in _first_aliases(tree.direct_messages)}
        if direct_ids != set(tree.frame_participant_ids):
            raise ValueError(f"控制框 {tree.raw['id']} 的叶子参与方集合不一致")


def _participant_detail(tree: _Frame) -> str:
    """审计诊断中的参与方标识（Mermaid alias 与 raw 生命线 id），不按标签猜角色。"""
    pairs = [f"{alias}（{actor_id}）"
             for alias, actor_id in zip(tree.frame_participant_aliases, tree.frame_participant_ids)]
    return f"参与方 [{', '.join(pairs)}]" if pairs else "参与方 []"


def _geometry_problems(source: _Source) -> list[str]:
    problems: list[str] = []
    for tree in source.frames:
        raw = tree.raw
        actual_left = raw["x"]
        actual_right = raw["x"] + raw["width"]
        expected_left, expected_right = tree.expected_left, tree.expected_right
        detail = _participant_detail(tree)
        if abs(actual_left - expected_left) > FRAME_SCOPE_EPSILON or abs(
                actual_right - expected_right) > FRAME_SCOPE_EPSILON:
            direction = []
            left_extra = expected_left - actual_left
            if left_extra > FRAME_SCOPE_EPSILON:
                direction.append(f"左侧多覆盖 {left_extra:g}px")
            elif left_extra < -FRAME_SCOPE_EPSILON:
                direction.append(f"左侧不足 {-left_extra:g}px")
            right_extra = actual_right - expected_right
            if right_extra > FRAME_SCOPE_EPSILON:
                direction.append(f"右侧多覆盖 {right_extra:g}px")
            elif right_extra < -FRAME_SCOPE_EPSILON:
                direction.append(f"右侧不足 {-right_extra:g}px")
            problems.append(
                f"控制框 {raw['id']}（{tree.kind}，{tree.label}，range_source={tree.range_source}，{detail}）"
                f"业务范围不符：期望 x={expected_left:g}、right={expected_right:g}、宽={expected_right - expected_left:g}；"
                f"实际 x={actual_left:g}、right={actual_right:g}、宽={raw['width']:g}；{'；'.join(direction)}")
        for child in tree.children:
            child_raw = child.raw
            child_left = child_raw["x"]
            child_right = child_raw["x"] + child_raw["width"]
            if actual_left > child_left - FRAME_NEST_INSET + FRAME_SCOPE_EPSILON:
                problems.append(
                    f"嵌套控制框 {raw['id']} 与直接子框 {child_raw['id']} 每侧至少 {FRAME_NEST_INSET:g}px 不足："
                    f"左边距 {child_left - actual_left:g}px；{detail}")
            if actual_right < child_right + FRAME_NEST_INSET - FRAME_SCOPE_EPSILON:
                problems.append(
                    f"嵌套控制框 {raw['id']} 与直接子框 {child_raw['id']} 每侧至少 {FRAME_NEST_INSET:g}px 不足："
                    f"右边距 {actual_right - child_right:g}px；{detail}")
        if raw["title_row"] < FRAME_TITLE_ROW_MIN_HEIGHT - FRAME_SCOPE_EPSILON:
            problems.append(
                f"控制框 {raw['id']} 标题行高度 {raw['title_row']:g}px 小于最小 {FRAME_TITLE_ROW_MIN_HEIGHT:g}px；{detail}")
        if abs(raw["node_width"] - raw["width"]) > FRAME_SCOPE_EPSILON:
            problems.append(
                f"控制框 {raw['id']} 的 node.width={raw['node_width']:g} 未同步为业务宽度 {raw['width']:g}；{detail}")
    return problems


def native_frame_scope_problems(mermaid: str, raw_nodes: list[dict[str, Any]], *, unified_style: bool = True) -> list[str]:
    """独立复核控制框局部业务范围；返回问题列表，空列表表示通过。

    ``unified_style=True`` 时检查最终几何（每框左右边界须等于从直属消息参与方
    生命线实际边界推导的局部范围、首层左边距 24 与 ``max(0, ...)``、父框在
    自身与直接子框并集后每侧至少 16px、标题行至少 56px、有效宽度同步）。
    ``unified_style=False`` 时只做结构、参与者/消息绑定、真实父子关系与空框
    复核，不把尚未扩框的原生草稿几何判为失败。两种模式都不相信 JS summary。
    """
    try:
        source = _source_model(mermaid)
        frames, alias_to_actor = _raw_model(raw_nodes, source)
        _bind_frames(source, frames)
        _derive(source, alias_to_actor)
        if not unified_style:
            return []
        return _geometry_problems(source)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        return [f"控制框范围无法复核：{exc}"]
