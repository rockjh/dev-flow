"""共享的生命线边界与消息资源结构化校验。

这些检查只验证可判定的字段完整性和枚举一致性；某个身份是否真是边界、
资源名是否真实仍由证据评审负责。字段约定同时适用于时序图宿主结果与
业务流结构化交互，不依赖任何自然语言、项目名或固定措辞。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

# 生命线只表达交互边界；执行器、表、topic 等内部资源不是边界类别。
BOUNDARY_ROLES = frozenset({
    "actor", "caller", "service", "middleware", "database", "storage", "external",
})
# 这些边界通过资源级标识被寻址，消息必须带具体资源记录。
RESOURCE_BOUNDARY_ROLES = frozenset({"database", "middleware", "storage", "external"})
RESOURCE_FIELDS = ("resource_id", "description", "action", "evidence_ids")


def _value(record, name, default=None):
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def _nonempty_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _refs(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value.strip() else ()
    return tuple(item for item in value if isinstance(item, str) and item.strip())


def lifeline_boundary_problems(declarations: Iterable[object]) -> list[str]:
    """校验边界声明：允许的边界类别、非空身份和可核对证据。"""
    errors: list[str] = []
    seen: dict[str, str] = {}
    identities: dict[tuple[str, str], str] = {}
    for record in declarations:
        alias = _value(record, "alias", "")
        role = _value(record, "role", "")
        identity = _value(record, "identity", "")
        evidence = _refs(_value(record, "evidence_ids", ()))
        name = alias if _nonempty_text(alias) else "<unknown>"
        if not _nonempty_text(alias):
            errors.append("LIFELINE_ALIAS_REQUIRED")
        elif alias in seen:
            if seen[alias] != role:
                errors.append(f"LIFELINE_ROLE_CONFLICT: {alias}")
            else:
                errors.append(f"LIFELINE_DECLARATION_DUPLICATE: {alias}")
        else:
            seen[alias] = role
        if role not in BOUNDARY_ROLES:
            errors.append(f"LIFELINE_ROLE_FORBIDDEN: {name}: {role or '<empty>'}")
        if not _nonempty_text(identity):
            errors.append(f"LIFELINE_BOUNDARY_IDENTITY_REQUIRED: {name}")
        elif role in BOUNDARY_ROLES:
            # 一个边界只能有一条生命线：同一类别和身份不能换别名重复声明。
            previous = identities.get((role, identity))
            if previous is not None and previous != alias:
                errors.append(f"LIFELINE_BOUNDARY_DUPLICATE_IDENTITY: {name} == {previous}")
            identities.setdefault((role, identity), alias)
        if not evidence:
            errors.append(f"LIFELINE_BOUNDARY_EVIDENCE_REQUIRED: {name}")
    return errors


def message_resource_problems(role: str, record: object | None) -> list[str]:
    """资源型边界上的消息必须同时具备资源标识、可读描述、动作和证据。"""
    if role not in RESOURCE_BOUNDARY_ROLES:
        return []
    if record is None:
        return [f"MESSAGE_RESOURCE_REQUIRED: {role}"]
    errors: list[str] = []
    for field in RESOURCE_FIELDS:
        value = _value(record, field)
        if field == "evidence_ids":
            valid = bool(_refs(value))
        else:
            valid = _nonempty_text(value)
        if not valid:
            errors.append(f"MESSAGE_RESOURCE_{field.upper()}_REQUIRED: {role}")
    return errors


def message_resource_consistency_problems(
    messages: Iterable[object],
    declarations: Iterable[object] = (),
) -> list[str]:
    """校验每条消息两端的角色声明与资源记录一致，并保留同一资源描述。

    消息对象使用 ``sender_role`` / ``receiver_role`` 与
    ``sender_resource`` / ``receiver_resource`` 字段；仅当
    ``resource_required`` 为假（返回消息）时跳过接收端资源完整性要求。
    """
    roles = {_value(item, "alias", ""): _value(item, "role", "") for item in declarations}
    descriptions: dict[str, str] = {}
    errors: list[str] = []
    for message in messages:
        for side in ("sender", "receiver"):
            role = _value(message, f"{side}_role", "")
            alias = _value(message, side, "")
            if roles and alias in roles and roles[alias] != role:
                errors.append(f"MESSAGE_ROLE_DECLARATION_MISMATCH: {alias}")
            record = _value(message, f"{side}_resource")
            required = _value(message, "resource_required", True)
            if role in RESOURCE_BOUNDARY_ROLES:
                if side == "receiver" and not required:
                    continue
                problems = message_resource_problems(role, record)
                errors.extend(f"{alias}: {problem}" for problem in problems)
                if record is not None and not problems:
                    key = _value(record, "resource_id", "")
                    description = _value(record, "description", "")
                    if key in descriptions and descriptions[key] != description:
                        errors.append(f"MESSAGE_RESOURCE_INCONSISTENT: {alias}: {key}")
                    descriptions.setdefault(key, description)
            elif record is not None:
                errors.append(f"MESSAGE_RESOURCE_UNEXPECTED: {alias}: {role or '<empty>'}")
    return errors
