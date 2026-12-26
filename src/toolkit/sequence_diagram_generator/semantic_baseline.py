"""冻结时序场景的业务语义基线与 Mermaid 候选的只读比较。

基线由冻结模型按现有 ``SequenceRenderer`` 实际生成的 Mermaid 解析而来，消息身份来自
``FlowStep.step_id``，控制块/分支身份来自 ``SequenceBlock.block_id`` /
``SequenceArm.exit_id`` 与稳定的渲染树路径。比较只允许标签中的 ``<br/>``、空白、
有限的颜色/字体内联标签与 init 配置差异；词、端点、箭头、控制标签、嵌套、顺序、
参与者声明与激活覆盖均保留。本模块不写业务渲染器，也不产生完成回执。
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from difflib import SequenceMatcher
import hashlib
import html
import json
import re
from typing import Any

from .documents import SequenceRenderer, _ordered_participants
from .models import (
    FlowModel,
    FlowStep,
    MessageResource,
    RequirementReport,
    SemanticAnnotations,
    SequenceBlock,
    SequenceStep,
    ValidationReport,
)

SEMANTIC_BASELINE_VERSION = "sequence-diagram-semantic-baseline.v1"
__all__ = [
    "SEMANTIC_BASELINE_VERSION",
    "build_semantic_baseline",
    "semantic_baseline_from_mermaid",
    "semantic_baseline_problems",
    "semantic_problems_for_mermaid",
    "semantic_preserved_problems",
    "semantic_status",
]

_EMPTY_REPORT = RequirementReport((), (), 0, 0, "", ValidationReport(()))
_BR_RE = re.compile(r"<br\s*/?\s*>", re.IGNORECASE)
_FORMAT_RE = re.compile(
    r"</?(?:span|font|b|strong|i|em|u|small|sub|sup)\b[^>]*>", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+", re.UNICODE)
# 中日韩文字和全角标点之间的折行不显示空格，属于排版；ASCII 单词间空格保留语义。
_CJK = r"\u2e80-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef"
_CJK_SPACE_RE = re.compile(rf"(?<=[{_CJK}])\s+|\s+(?=[{_CJK}])")
_ARROW = r"-->>|--\)>?|->>|-->|->|-\)"
_MESSAGE_RE = re.compile(
    r"^(\w+)\s*(" + _ARROW + r")\s*([+-]?)\s*(\w+)\s*:\s*(.*)$")
_DECLARATION_RE = re.compile(r"^(participant|actor)\s+(\w+)(?:\s+as\s+(.*))?$")
_NOTE_RE = re.compile(r"^Note\s+(over|right of|left of)\s+([^:]+):\s*(.*)$")
_ACTIVATION_RE = re.compile(r"^(activate|deactivate)\s+(\w+)$")
_CONTROL_RE = re.compile(r"^(alt|opt|loop|par|else|and|end)(?:\s+(.*))?$")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _normal_text(value: Any) -> str:
    """折叠排版换行与空白；保留 ASCII 词间空格，绝不删除或替换可见字符。"""
    text = str(value)
    text = _BR_RE.sub(" ", text)
    text = _FORMAT_RE.sub("", text)
    text = html.unescape(text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return _CJK_SPACE_RE.sub("", text)


def _rule(kind: str, label: str, key: str) -> str:
    return f"{kind}:{label}" if label else f"{kind}:<empty>"


def semantic_status(digest: str | None) -> str:
    """仅报告是否记录了基线摘要；``recorded`` 不代表已比较或语义保持通过。"""
    return "recorded" if isinstance(digest, str) and digest.strip() else "not_recorded"


def semantic_baseline_from_mermaid(
    mermaid: str, *, filename: str = "", scope_id: str = "", view: str = "",
) -> dict[str, Any]:
    """从明确已验收的冻结 Mermaid 建立单场景语义基线。

    此入口没有模型步骤 ID 或证据记录，只冻结已验收图的有序可见语义与激活覆盖；
    发布前若已有冻结模型，应以 ``build_semantic_baseline`` 的完整身份和证据基线为准。
    这里不把当前尚未验收的候选作为自证来源；调用方必须传入冻结的已验收源码。
    """
    parsed = _parse_mermaid(mermaid)
    if parsed["problems"]:
        raise ValueError("已验收 Mermaid 无法建立语义基线: " + "; ".join(parsed["problems"]))
    scene = {
        "version": SEMANTIC_BASELINE_VERSION, "filename": filename,
        "scope_id": scope_id, "view": view, "participants": parsed["participants"],
        "events": parsed["events"], "resources": [],
        "final_active": parsed["final_active"],
    }
    scene["digest"] = _digest(scene)
    baseline = {"version": SEMANTIC_BASELINE_VERSION, "scenes": [scene]}
    baseline["digest"] = _digest({"version": SEMANTIC_BASELINE_VERSION, "scenes": [scene]})
    return baseline


def _participant_roles(tree, steps, boundaries, root_name):
    """镜像现有渲染器的角色事实，只用于给解析出的参与者补充原模型身份。"""
    declared = {item.alias: item for item in boundaries}
    roles: dict[str, str] = {}
    for step in steps.values():
        for name, role in ((step.sender, step.sender_role), (step.receiver, step.receiver_role)):
            if name in declared:
                role = declared[name].role
            if name in roles and roles[name] != role:
                if {roles[name], role} <= {"external", "service"} and name not in declared:
                    role = "service"
                else:
                    raise ValueError(f"PARTICIPANT_ROLE_CONFLICT: {name}")
            roles[name] = role
    for name, item in declared.items():
        if name in roles and roles[name] != item.role:
            raise ValueError(f"PARTICIPANT_ROLE_CONFLICT: {name}")
        roles.setdefault(name, item.role)
    if root_name:
        roles[root_name] = declared[root_name].role if root_name in declared else "service"
    names = _ordered_participants(tree, steps, roles, root_name)
    return names, roles


def _flatten_tree(tree, steps, block_evidence):
    """按渲染树的稳定路径展平出消息、控制进入、分支、退出的身份序列。"""
    result: list[dict[str, Any]] = []

    def evidence(block):
        return list(block_evidence.get(block.block_id, ()))

    def marker(node_type, directive, block, arm, arm_index, location):
        return {
            "node_type": node_type,
            "directive": directive,
            "block_id": block.block_id,
            "block_kind": block.kind,
            "arm_exit_id": arm.exit_id or "",
            "arm_index": arm_index,
            "tree_path": location,
            "evidence_ids": evidence(block),
        }

    def ending(block, location):
        return {
            "node_type": "end",
            "block_id": block.block_id,
            "block_kind": block.kind,
            "tree_path": location,
            "evidence_ids": evidence(block),
        }

    def walk(values, location):
        for index, item in enumerate(values):
            child = location + f"/{index}"
            if isinstance(item, SequenceBlock):
                visit(item, child)
            else:
                if not isinstance(item, SequenceStep):
                    raise ValueError(f"UNKNOWN_SEQUENCE_ITEM: {type(item).__name__}")
                step = steps[item.step_id]
                result.append({
                    "node_type": "message",
                    "step_id": step.step_id,
                    "kind": step.kind,
                    "tree_path": child,
                    "evidence_ids": list(step.evidence_ids),
                })

    def visit(block, path):
        if block.kind == "sequence":
            for index, arm in enumerate(block.arms):
                walk(arm.items, path + f"/arm:{index}")
            return
        if not block.arms:
            raise ValueError(f"CONTROL_WITHOUT_ARMS: {block.block_id}")
        if block.kind == "loop":
            first = block.arms[0]
            first_path = path + "/iteration"
            result.append(marker("control", "loop", block, first, 0, first_path))
            walk(first.items, first_path)
            result.append(ending(block, path))
            for index, arm in enumerate(block.arms[1:]):
                arm_path = path + f"/exit:{index}"
                result.append(marker(
                    "control" if index == 0 else "arm",
                    "alt" if index == 0 else "else", block, arm, index + 1, arm_path))
                walk(arm.items, arm_path)
            if len(block.arms) > 1:
                result.append(ending(block, path))
            return
        if block.kind not in {"alt", "opt", "par"}:
            raise ValueError(f"UNSUPPORTED_CONTROL_KIND: {block.kind}")
        for index, arm in enumerate(block.arms):
            directive = block.kind if index == 0 else ("and" if block.kind == "par" else "else")
            arm_path = path + f"/arm:{index}"
            result.append(marker(
                "control" if index == 0 else "arm", directive, block, arm, index, arm_path))
            walk(arm.items, arm_path)
        result.append(ending(block, path))

    visit(tree, "root")
    return result


def _parse_mermaid(source: str) -> dict[str, Any]:
    """解析当前渲染器语法子集；未知语法保留为问题而不是被静默忽略。"""
    problems: list[str] = []
    lines = str(source).splitlines()
    header = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("%%"):
            continue
        if stripped == "sequenceDiagram":
            header = index
            break
        problems.append(f"MISSING_SEQUENCE_HEADER: 首个语句必须是 sequenceDiagram（行 {index + 1}）")
        break
    if header is None:
        if not problems:
            problems.append("MISSING_SEQUENCE_HEADER: 缺少 sequenceDiagram")
        return {"participants": [], "events": [], "final_active": [], "problems": problems}

    participants: list[dict[str, str]] = []
    alias_to_key: dict[str, str] = {}
    declaration_lines: set[int] = set()
    occurrences: Counter[str] = Counter()
    for index in range(header + 1, len(lines)):
        stripped = lines[index].strip()
        if not stripped or stripped.startswith("%%"):
            continue
        match = _DECLARATION_RE.match(stripped)
        if not match:
            continue
        declaration_lines.add(index)
        kind, alias, raw_label = match.groups()
        if alias in alias_to_key:
            problems.append(f"DUPLICATE_PARTICIPANT: 行 {index + 1} 重复声明 {alias}")
            continue
        label = _normal_text(raw_label if raw_label is not None else alias)
        base_key = _rule(kind, label, "")
        occurrences[base_key] += 1
        key = base_key if occurrences[base_key] == 1 else f"{base_key}#{occurrences[base_key]}"
        alias_to_key[alias] = key
        participants.append({"alias": alias, "declaration_kind": kind, "label": label, "key": key})

    events: list[dict[str, Any]] = []
    active: dict[str, int] = {}
    frames: list[dict[str, Any]] = []
    opened = 0

    def snapshot():
        return [[key, depth] for key, depth in sorted(active.items()) if depth > 0]

    def owner():
        return "/".join(f"{frame['id']}.{frame['arm']}" for frame in frames) or "root"

    def append(content, lineno, *, is_note=False):
        event = dict(content)
        event["active"] = snapshot()
        if is_note:
            event["_owner"] = owner()
        events.append(event)

    for index in range(header + 1, len(lines)):
        stripped = lines[index].strip()
        line_number = index + 1
        if (not stripped or stripped.startswith("%%") or index in declaration_lines
                or stripped in {"sequenceDiagram", "autonumber"}):
            continue
        match = _ACTIVATION_RE.match(stripped)
        if match:
            action, alias = match.groups()
            key = alias_to_key.get(alias)
            if key is None:
                problems.append(f"UNDECLARED_PARTICIPANT: 行 {line_number} {action} {alias}")
                continue
            if action == "activate":
                active[key] = active.get(key, 0) + 1
            elif active.get(key, 0) <= 0:
                problems.append(f"ACTIVATION_CLOSE_WITHOUT_OPEN: 行 {line_number} {alias}")
            else:
                active[key] -= 1
            continue
        match = _MESSAGE_RE.match(stripped)
        if match:
            sender_alias, arrow, sign, receiver_alias, raw_label = match.groups()
            sender_key, receiver_key = alias_to_key.get(sender_alias), alias_to_key.get(receiver_alias)
            for alias, key in ((sender_alias, sender_key), (receiver_alias, receiver_key)):
                if key is None:
                    problems.append(f"UNDECLARED_PARTICIPANT: 行 {line_number} 消息使用 {alias}")
            append({
                "type": "message",
                "sender_key": sender_key or f"unknown:{sender_alias}",
                "receiver_key": receiver_key or f"unknown:{receiver_alias}",
                "arrow": arrow,
                "label": _normal_text(raw_label),
            }, line_number)
            if sign == "+":
                if receiver_key is not None:
                    active[receiver_key] = active.get(receiver_key, 0) + 1
            elif sign == "-":
                if sender_key is None:
                    pass
                elif active.get(sender_key, 0) <= 0:
                    problems.append(
                        f"ACTIVATION_CLOSE_WITHOUT_OPEN: 行 {line_number} 消息内联 - {sender_alias}")
                else:
                    active[sender_key] -= 1
            continue
        match = _NOTE_RE.match(stripped)
        if match:
            position, raw_targets, raw_label = match.groups()
            keys = []
            for target in (part.strip() for part in raw_targets.split(",")):
                key = alias_to_key.get(target)
                if key is None:
                    problems.append(f"UNDECLARED_PARTICIPANT: 行 {line_number} Note 引用 {target}")
                    key = f"unknown:{target}"
                keys.append(key)
            append({
                "type": "note", "position": position, "participants": keys,
                "label": _normal_text(raw_label),
            }, line_number, is_note=True)
            continue
        match = _CONTROL_RE.match(stripped)
        if match:
            directive, raw_label = match.groups()
            label = _normal_text(raw_label or "")
            if directive == "end":
                if label:
                    problems.append(f"SYNTAX_END_TRAILING_TEXT: 行 {line_number} end 后不允许文本")
                if frames:
                    frames.pop()
                else:
                    problems.append(f"UNEXPECTED_CONTROL_END: 行 {line_number} end 没有对应控制块")
                append({"type": "end"}, line_number)
            elif directive in {"alt", "opt", "loop", "par"}:
                opened += 1
                frames.append({"id": opened, "kind": directive, "arm": 0, "label": label})
                append({"type": "control", "directive": directive, "label": label}, line_number)
            else:
                if not frames:
                    problems.append(
                        f"UNEXPECTED_CONTROL_ARM: 行 {line_number} {directive} 没有对应控制块")
                else:
                    frame = frames[-1]
                    expected = "and" if frame["kind"] == "par" else "else"
                    if frame["kind"] not in {"alt", "opt", "loop", "par"} or directive != expected:
                        problems.append(
                            f"CONTROL_ARM_MISMATCH: 行 {line_number} {directive} 不匹配 "
                            f"{frame['kind']} {frame['label']}")
                    frame["arm"] += 1
                append({"type": "arm", "directive": directive, "label": label}, line_number)
            continue
        problems.append(f"UNSUPPORTED_MERMAID_LINE: 行 {line_number}: {stripped[:120]}")
    for frame in frames:
        problems.append(
            f"CONTROL_UNCLOSED: 行尾未关闭 {frame['kind']} [{frame['label']}]")
    return {"participants": participants, "events": events, "final_active": snapshot(),
            "problems": problems}


def _converted_proposal_steps(annotations, requirements):
    by_requirement = {
        requirement.requirement_id: requirement
        for requirement in requirements
    }
    steps: dict[str, FlowStep] = {}
    for proposed in annotations.proposed_steps:
        evidence = tuple(proposed.source_ids) or tuple(
            segment for requirement_id in proposed.requirement_ids
            if requirement_id in by_requirement
            for segment in by_requirement[requirement_id].segment_ids)
        step = FlowStep(
            proposed.step_id, "requirement-plan", proposed.kind, proposed.sender,
            proposed.receiver, proposed.label + " [" + ", ".join(proposed.requirement_ids) + "]",
            "", evidence, sender_role=proposed.sender_role,
            receiver_role=proposed.receiver_role, sender_resource=proposed.sender_resource,
            receiver_resource=proposed.receiver_resource)
        steps[step.step_id] = step
    return steps


def _scene_baseline(document, tree, steps, block_evidence, boundaries, names, roles):
    parsed = _parse_mermaid(document.mermaid)
    if parsed["problems"]:
        raise ValueError("基线渲染的 Mermaid 无法被语义解析: " + "; ".join(parsed["problems"]))
    if len(parsed["participants"]) != len(names):
        raise ValueError(
            f"SEMANTIC_BASELINE_PARTICIPANT_MISMATCH: 渲染声明 {len(parsed['participants'])} 个，"
            f"模型解析出 {len(names)} 个")
    declared = {item.alias: item for item in boundaries}
    participants = []
    for index, parsed_participant in enumerate(parsed["participants"]):
        name = names[index]
        boundary = declared.get(name)
        participants.append({
            **parsed_participant,
            "name": name,
            "role": roles.get(name, ""),
            "evidence_ids": list(boundary.evidence_ids) if boundary is not None else [],
        })

    identity = _flatten_tree(tree, steps, block_evidence)
    events: list[dict[str, Any]] = []
    cursor = 0
    note_counts: Counter[str] = Counter()
    for parsed_event in parsed["events"]:
        event = dict(parsed_event)
        event.pop("_owner", None)
        if event["type"] == "note":
            note_counts[parsed_event.get("_owner", "root")] += 1
            note_id = f"note:{parsed_event.get('_owner', 'root')}#{note_counts[parsed_event.get('_owner', 'root')]}"
            event.update({"note_id": note_id, "evidence_ids": []})
            events.append(event)
            continue
        if cursor >= len(identity):
            raise ValueError("SEMANTIC_BASELINE_ALIGNMENT: 渲染比冻结树多出语义节点")
        item = identity[cursor]
        cursor += 1
        if item["node_type"] != event["type"]:
            raise ValueError(
                f"SEMANTIC_BASELINE_ALIGNMENT: 结构节点 {item['node_type']} 与渲染 {event['type']} 不一致")
        if "directive" in item and item["directive"] != event.get("directive"):
            raise ValueError(
                f"SEMANTIC_BASELINE_ALIGNMENT: 控制指令 {item['directive']} 与渲染 "
                f"{event.get('directive')} 不一致")
        event.update({key: value for key, value in item.items()
                      if key not in {"node_type", "directive"}})
        events.append(event)
    if cursor != len(identity):
        raise ValueError("SEMANTIC_BASELINE_ALIGNMENT: 冻结树存在未渲染的语义节点")

    resources: list[dict[str, Any]] = []
    for event in events:
        if event["type"] != "message":
            continue
        step = steps[event["step_id"]]
        event.update({"sender": step.sender, "receiver": step.receiver})
        for field in ("sender_resource", "receiver_resource"):
            resource: MessageResource | None = getattr(step, field)
            if resource is None:
                continue
            resources.append({
                "step_id": step.step_id,
                "side": field,
                "resource": {
                    "resource_id": resource.resource_id,
                    "description": resource.description,
                    "action": resource.action,
                    "evidence_ids": list(resource.evidence_ids),
                },
            })

    scene = {
        "version": SEMANTIC_BASELINE_VERSION,
        "filename": document.filename,
        "scope_id": document.scope_id,
        "view": document.view,
        "participants": participants,
        "events": events,
        "resources": resources,
        "final_active": parsed["final_active"],
    }
    scene["digest"] = _digest(scene)
    return scene


def build_semantic_baseline(
    model: FlowModel,
    annotations: SemanticAnnotations,
    intent: str,
    requirement_report: RequirementReport | None = None,
) -> dict[str, Any]:
    """从冻结模型生成可 JSON 持久化的语义基线。

    ``requirement_report`` 可选；传入与生成时相同的报告可让方案场景的证据区段与渲染时
    保持一致。省略时使用 ``annotations.requirements``，不借用旧线上画板或其他运行基线。
    """
    report = requirement_report if requirement_report is not None else _EMPTY_REPORT
    bundle = SequenceRenderer().build(model, annotations, intent, report)
    requirement_source = (requirement_report.requirements if requirement_report is not None
                          else annotations.requirements)
    by_requirement = {item.requirement_id: item for item in requirement_source}
    proposal_steps = _converted_proposal_steps(annotations, requirement_source)
    proposal_evidence = {
        control.control_id: tuple(
            segment for requirement_id in control.requirement_ids
            if requirement_id in by_requirement
            for segment in by_requirement[requirement_id].segment_ids)
        for control in annotations.proposed_controls
    }
    scenes: list[dict[str, Any]] = []
    scope_index = 0
    for document in bundle.scenes:
        if document.view == "implementation":
            if scope_index >= len(model.scopes):
                raise ValueError("SEMANTIC_BASELINE_SCOPE_MISMATCH")
            scope = model.scopes[scope_index]
            scope_index += 1
            steps = {step.step_id: step for step in scope.steps}
            block_evidence = {control.control_id: control.evidence_ids for control in scope.controls}
            boundaries = scope.boundaries
            root_name = scope.scope.symbol.qualified_name
            names, roles = _participant_roles(scope.sequence, steps, boundaries, root_name)
        else:
            steps = proposal_steps
            block_evidence = proposal_evidence
            boundaries = annotations.proposed_boundaries
            names, roles = _participant_roles(document.sequence, steps, boundaries, None)
        scenes.append(_scene_baseline(
            document, document.sequence, steps, block_evidence, boundaries, names, roles))
    if scope_index != len(model.scopes):
        raise ValueError("SEMANTIC_BASELINE_SCOPE_MISMATCH")
    baseline = {"version": SEMANTIC_BASELINE_VERSION, "scenes": scenes}
    baseline["digest"] = _digest(baseline)
    return baseline


def _signature(event: Mapping[str, Any]) -> str:
    event_type = event.get("type")
    if event_type == "message":
        keys = ("type", "sender_key", "receiver_key", "arrow", "label")
    elif event_type in {"control", "arm"}:
        keys = ("type", "directive", "label")
    elif event_type == "end":
        keys = ("type",)
    elif event_type == "note":
        keys = ("type", "position", "participants", "label")
    else:
        keys = ("type",)
    return _canonical({key: event.get(key) for key in keys})


def _short(value: Any, limit: int = 140) -> str:
    text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _describe(event: Mapping[str, Any]) -> str:
    event_type = event.get("type")
    identity = []
    if event.get("step_id") is not None:
        identity.append(f"step_id={event['step_id']}")
    if event.get("block_id") is not None:
        identity.append(f"block_id={event['block_id']}")
    if event.get("block_kind") is not None:
        identity.append(f"kind={event['block_kind']}")
    if event.get("arm_exit_id"):
        identity.append(f"arm_exit_id={event['arm_exit_id']}")
    elif "arm_exit_id" in event:
        identity.append("arm_exit_id=<empty>")
    if event.get("tree_path") is not None:
        identity.append(f"path={event['tree_path']}")
    prefix = " ".join(identity)
    if event_type == "message":
        endpoints = (f"{event.get('sender') or event.get('sender_key')} -> "
                     f"{event.get('receiver') or event.get('receiver_key')}")
        return (f"消息 {prefix} {endpoints} arrow={event.get('arrow')} "
                f"label=「{_short(event.get('label'))}」")
    if event_type in {"control", "arm"}:
        action = "控制进入" if event_type == "control" else "分支"
        return (f"{action} {prefix} directive={event.get('directive')} "
                f"label=「{_short(event.get('label'))}」")
    if event_type == "end":
        return f"控制退出 {prefix}"
    if event_type == "note":
        return (f"便签 {event.get('note_id', '')} position={event.get('position')} "
                f"participants={event.get('participants')} label=「{_short(event.get('label'))}」")
    return f"未知语义事件 {prefix}: {_short(_canonical(dict(event)))}"


def _activation_text(active: Any) -> str:
    return ", ".join(f"{key}×{depth}" for key, depth in (active or []))


def semantic_problems_for_mermaid(
    mermaid: str, baseline_scene: Mapping[str, Any],
) -> list[str]:
    """比较一个候选 Mermaid 与该 scene 的冻结基线，返回空列表才表示保守保持。

    ``baseline_scene`` 必须是 ``build_semantic_baseline(...)["scenes"]`` 中的一项。
    本函数仅比较 Mermaid 可表达的语义；证据 ID、模型专有 kind 粒度与资源记录保存在基线
    digest 中，不能仅凭候选 Mermaid 重新证明，仍须由冻结模型或专项门禁核对。
    """
    if not isinstance(baseline_scene, Mapping):
        raise TypeError("baseline_scene 必须是 build_semantic_baseline 返回的单个 scene 字典")
    if baseline_scene.get("version") != SEMANTIC_BASELINE_VERSION:
        raise ValueError("UNSUPPORTED_SEMANTIC_BASELINE_VERSION")
    if "events" not in baseline_scene or "participants" not in baseline_scene:
        raise ValueError("基线缺少 events/participants，不能把整份 baseline 当作 scene 传入")
    candidate = _parse_mermaid(mermaid)
    problems: list[str] = list(candidate["problems"])

    base_participants = list(baseline_scene["participants"])
    cand_participants = candidate["participants"]
    base_keys = [item["key"] for item in base_participants]
    cand_keys = [item["key"] for item in cand_participants]
    if base_keys != cand_keys:
        for item in base_participants:
            if item["key"] not in cand_keys:
                problems.append(
                    f"PARTICIPANT_MISSING: 缺少参与者 {item.get('name', item['key'])} "
                    f"declaration={item.get('declaration_kind')} key={item['key']}")
        for item in cand_participants:
            if item["key"] not in base_keys:
                problems.append(
                    f"PARTICIPANT_ADDED: 新增参与者 key={item['key']} "
                    f"declaration={item['declaration_kind']} label=「{item['label']}」")
        if set(base_keys) == set(cand_keys):
            problems.append(
                "PARTICIPANT_ORDER_CHANGED: 参与者声明顺序相对基线变化 baseline="
                f"{base_keys} candidate={cand_keys}")

    base_events = list(baseline_scene["events"])
    cand_events = candidate["events"]
    base_signatures = [_signature(event) for event in base_events]
    cand_signatures = [_signature(event) for event in cand_events]
    base_counter, cand_counter = Counter(base_signatures), Counter(cand_signatures)
    missing_counts = dict(base_counter - cand_counter)
    added_counts = dict(cand_counter - base_counter)
    matcher = SequenceMatcher(None, base_signatures, cand_signatures, autojunk=False)
    equal_base: set[int] = set()
    equal_pairs: list[tuple[int, int]] = []
    for tag, first, last, other_first, other_last in matcher.get_opcodes():
        if tag != "equal":
            continue
        for offset in range(last - first):
            base_index, cand_index = first + offset, other_first + offset
            equal_base.add(base_index)
            equal_pairs.append((base_index, cand_index))

    for index, event in enumerate(base_events):
        signature = base_signatures[index]
        if missing_counts.get(signature, 0) > 0:
            missing_counts[signature] -= 1
            problems.append(f"MISSING_EVENT: 缺少基线语义 {_describe(event)}")
    for index, event in enumerate(cand_events):
        signature = cand_signatures[index]
        if added_counts.get(signature, 0) > 0:
            added_counts[signature] -= 1
            problems.append(f"ADDED_EVENT: 新增基线外语义 {_describe(event)}")
    for index, event in enumerate(base_events):
        if (index not in equal_base and base_counter[base_signatures[index]]
                <= cand_counter[base_signatures[index]]):
            problems.append(
                f"REORDERED_EVENT: 重排（未按基线有序位置匹配） {_describe(event)}")
    for base_index, cand_index in equal_pairs:
        baseline_event, candidate_event = base_events[base_index], cand_events[cand_index]
        if baseline_event.get("active") != candidate_event.get("active"):
            problems.append(
                "ACTIVATION_COVERAGE_CHANGED: 激活覆盖改变 "
                f"{_describe(baseline_event)} baseline=[{_activation_text(baseline_event.get('active'))}] "
                f"candidate=[{_activation_text(candidate_event.get('active'))}]")
    if baseline_scene.get("final_active", []) != candidate["final_active"]:
        problems.append(
            "ACTIVATION_FINAL_CHANGED: 结束时激活状态改变 baseline=["
            f"{_activation_text(baseline_scene.get('final_active', []))}] "
            f"candidate=[{_activation_text(candidate['final_active'])}]")
    return problems


def semantic_preserved_problems(
    mermaid: str, baseline_scene: Mapping[str, Any],
) -> list[str]:
    """``semantic_problems_for_mermaid`` 的别名，保留更语义化的调用名称。"""
    return semantic_problems_for_mermaid(mermaid, baseline_scene)


def _baseline_scene_key(scene: Mapping[str, Any]) -> tuple[str, str, str]:
    return (str(scene.get("view", "")), str(scene.get("scope_id", "")),
            str(scene.get("filename", "")))


def _scene_content_digest(scene: Mapping[str, Any]) -> str:
    """不信任候选自报摘要：从字典内容重算 scene digest。"""
    return _digest({key: value for key, value in scene.items() if key != "digest"})


def semantic_baseline_problems(
    expected: Mapping[str, Any], candidate: Mapping[str, Any],
) -> list[str]:
    """比较两份基线载荷（通常是冻结基线与当前模型重算的基线）。

    与 ``semantic_problems_for_mermaid`` 互补：Mermaid 无法携带精确资源记录、证据 ID
    和模型 kind 的全部粒度，所以只有本函数可以证明这些基线事实未被修改。比较不信任
    候选自报的 digest，而是逐 scene 核对；适合排版候选未改变模型时先比较 Mermaid，
    模型或注解变化时重算候选基线后再调用本函数。
    """
    for name, value in (("expected", expected), ("candidate", candidate)):
        if not isinstance(value, Mapping):
            raise TypeError(f"{name} 必须是 build_semantic_baseline 返回的字典")
        if value.get("version") != SEMANTIC_BASELINE_VERSION:
            raise ValueError(f"UNSUPPORTED_SEMANTIC_BASELINE_VERSION: {name}")
        if not isinstance(value.get("scenes"), list):
            raise ValueError(f"SEMANTIC_BASELINE_SCENES_MISSING: {name}")
    problems: list[str] = []
    if expected.get("digest") != candidate.get("digest"):
        problems.append(
            f"BASELINE_DIGEST_CHANGED: baseline={expected.get('digest')!r} "
            f"candidate={candidate.get('digest')!r}")
    expected_digest = expected.get("digest")
    candidate_digest = candidate.get("digest")
    for name, value in (("expected", expected), ("candidate", candidate)):
        if value.get("digest") != _digest(
                {"version": value.get("version"), "scenes": value.get("scenes")}):
            problems.append(f"BASELINE_DIGEST_INVALID: {name} 的内容与摘要不一致")
    expected_scenes = expected["scenes"]
    candidate_scenes = candidate["scenes"]
    cand_by_key: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for scene in candidate_scenes:
        cand_by_key[_baseline_scene_key(scene)].append(scene)
    for scene in expected_scenes:
        key = _baseline_scene_key(scene)
        if not cand_by_key.get(key):
            problems.append(
                f"SCENE_MISSING: view={key[0]} scope_id={key[1]} filename={key[2]}")
            continue
        other = cand_by_key[key].pop(0)
        if _scene_content_digest(scene) == _scene_content_digest(other):
            continue
        problems.append(
            f"SCENE_DIGEST_CHANGED: view={key[0]} scope_id={key[1]} filename={key[2]}")
        before_participants = {p.get("name"): p for p in scene.get("participants", [])}
        after_participants = {p.get("name"): p for p in other.get("participants", [])}
        for name, participant in before_participants.items():
            now = after_participants.get(name)
            if now is None:
                problems.append(f"PARTICIPANT_IN_BASELINE_MISSING: participant={name}")
                continue
            for field in ("declaration_kind", "label", "role", "evidence_ids"):
                if participant.get(field) != now.get(field):
                    problems.append(
                        f"PARTICIPANT_BASELINE_FIELD_CHANGED: participant={name} "
                        f"field={field} baseline={participant.get(field)!r} "
                        f"candidate={now.get(field)!r}")
        for name in after_participants:
            if name not in before_participants:
                problems.append(f"PARTICIPANT_BASELINE_ADDED: participant={name}")

        def resources(index):
            return {(item.get("step_id"), item.get("side")): item.get("resource", {})
                    for item in index.get("resources", [])}

        before_resources, after_resources = resources(scene), resources(other)
        for (step_id, side), record in before_resources.items():
            now = after_resources.get((step_id, side))
            if now is None:
                problems.append(
                    f"RESOURCE_MISSING: step_id={step_id} side={side} "
                    f"resource_id={record.get('resource_id')!r}")
            elif now != record:
                for field in ("resource_id", "description", "action", "evidence_ids"):
                    if record.get(field) != now.get(field):
                        problems.append(
                            f"RESOURCE_CHANGED: step_id={step_id} side={side} field={field} "
                            f"baseline={record.get(field)!r} candidate={now.get(field)!r}")
        for step_id, side in after_resources:
            if (step_id, side) not in before_resources:
                problems.append(f"RESOURCE_ADDED: step_id={step_id} side={side}")

        before_events, after_events = scene.get("events", []), other.get("events", [])
        for index, event in enumerate(before_events):
            if index >= len(after_events):
                problems.append(f"BASELINE_EVENT_MISSING: {_describe(event)}")
                continue
            now = after_events[index]
            if event == now:
                continue
            identity = (event.get("step_id") or event.get("block_id")
                        or event.get("note_id") or event.get("tree_path") or index)
            for field in ("evidence_ids", "kind", "sender", "receiver", "sender_key",
                          "receiver_key", "arrow", "label", "directive", "block_kind",
                          "arm_exit_id", "tree_path", "active", "position", "participants"):
                if field in event and event.get(field) != now.get(field):
                    problems.append(
                        f"BASELINE_EVENT_FIELD_CHANGED: identity={identity} event_type="
                        f"{event.get('type')} field={field} baseline={event.get(field)!r} "
                        f"candidate={now.get(field)!r}")
        for event in after_events[len(before_events):]:
            problems.append(f"BASELINE_EVENT_ADDED: {_describe(event)}")
        for field in ("final_active", "version"):
            if scene.get(field) != other.get(field):
                problems.append(
                    f"BASELINE_SCENE_FIELD_CHANGED: scene={_baseline_scene_key(scene)} "
                    f"field={field}")
        if not problems:
            problems.append(f"BASELINE_DIGEST_MISMATCH: scene={_baseline_scene_key(scene)}")
    for key, scenes in cand_by_key.items():
        for _ in scenes:
            problems.append(
                f"SCENE_ADDED: view={key[0]} scope_id={key[1]} filename={key[2]}")
    return problems
