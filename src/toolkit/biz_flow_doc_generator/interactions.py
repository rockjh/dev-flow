"""可达交互的结构化对账；源码语义和未发现的动态行为仍由独立复核确认。"""
import re
from collections import Counter, defaultdict

from ..core.sequence import TRANSPARENT_BACKGROUND_RECT


_SIGNIFICANT_EFFECTS = {"external_call_attempt", "task_submission"}
_REQUESTS = {"->>", "->", "-)", "--)"}
_BOUNDARIES = {"database", "middleware", "external"}
_CHINESE = re.compile(r"[\u3400-\u9fff]")
_INTERACTION_MARKER = re.compile(r"%%\s*interaction:\s*(\S+)\s*$")
_SUBFLOW_MARKER = re.compile(r"%%\s*subflow:\s*(\S+)\s*$")
_CALL_ACTION = re.compile(r"调用|请求|查询|读取|获取|发送|通知|访问|校验|提交|验证|同步|推送|下载|上传|申请|取消|更新|检查|执行|检索|登记|创建|删除|确认|写入|保存")
_SUBMIT_ACTION = re.compile(r"提交|派发|投递|发送|发布|交接|排队|入队|启动|安排|分派|分发|委托|推送|接收|交付")


def _location(proof):
    return (proof.get("source_id", "project"), str(proof["file"]).replace("\\", "/"),
            proof["declaration_id"], proof["line"], proof["end_line"])


def _contains(label, resource):
    token = re.compile(rf"(?<![\w./:\\-]){re.escape(resource)}(?![\w./:\\-])", re.ASCII)
    return bool(resource and (token.search(label.replace("<br/>", "")) or
                              token.search(label.replace("<br/>", " "))))


def _local_file(item, persistence):
    # 已冻结本地文件 IO 不虚构数据库/远端生命线；没有这样的事实不得用自调用解释存储访问。
    return item["kind"] == "persistence" and len(item["fact_ids"]) == 1 and any(
        persistence.get(ref, {}).get("details", {}).get("resource_type") == "file_resource" for ref in item["fact_ids"])


class _Evidence:
    def __init__(self, flow, facts):
        self.frozen, self.proofs, self.conflicts = defaultdict(set), defaultdict(set), set()
        for proof in facts.get("sources", []):
            identifier = proof["evidence_id"]
            spot = _location({**proof, "source_id": "project"})
            self.frozen[identifier].add(spot)
            self.proofs[identifier].add(spot)
        for proof in flow.get("sources", []):
            identifier, spot = proof["evidence_id"], _location(proof)
            if identifier in self.frozen and spot not in self.frozen[identifier]:
                self.conflicts.add(identifier)
            self.proofs[identifier] = {spot}
        self.branches = {branch["fact_id"]: branch for branch in facts.get("branches", [])}
        self.effects = {effect["fact_id"] for effect in facts.get("effects", [])}
        self.arms = {key: {arm: i + 1 for i, arm in enumerate((branch.get("details") or {}).get("arms") or [])}
                     for key, branch in self.branches.items()}
        active = {}
        # 冻结 flow 的控制臂顺序及实际调用条件可补充 details.arms 未列出的臂。
        for step in facts.get("flow", []):
            key, kind = step.get("fact_id"), step.get("kind")
            if kind == "control_start" and key in self.arms:
                active[key] = 1
            elif kind == "control_else" and key in active:
                active[key] += 1
                if step.get("arm"):
                    self.arms[key][step["arm"]] = active[key]
            elif kind == "control_end":
                active.pop(key, None)
            tokens = step.get("controls", [])
            for condition, arm in zip(tokens, tokens[1:]):
                if condition in active and arm not in self.branches and arm not in self.effects:
                    self.arms[condition][arm] = active[condition]

    def spots(self, refs):
        return {spot for ref in refs for spot in self.proofs.get(ref, ())}

    def same(self, left, right):
        return bool(self.spots(left) & self.spots(right))

    def primary(self, fact, refs):
        primary = (fact.get("evidence_refs") or [])[:1]
        return bool(primary and self.spots(refs) & self.frozen.get(primary[0], set()))

    def related(self, left, right):
        # 同一固定来源、文件及实际声明的不同片段可证明父目标内的下游调用位置。
        return bool({spot[:3] for spot in self.spots(left)} & {spot[:3] for spot in self.spots(right)})

    def refs_for_condition(self, key):
        if key in self.branches:
            return (self.branches[key].get("evidence_refs") or [])[:1]
        return [key]

    def arm(self, key, value):
        arms = self.arms.get(key, {})
        if value in arms:
            return arms[value]
        if value.isdecimal() and int(value) > 0:
            return int(value) if not arms or int(value) <= max(arms.values()) else None
        if not arms:
            return {"true": 1, "body": 1, "false": 2, "alternative": 2}.get(value)
        return None

    def path(self, conditions, *, frozen=False):
        result = {}
        tokens = iter(conditions or [])
        pending = next(tokens, None)
        while pending is not None:
            token = pending
            pending = next(tokens, None)
            if frozen and token in self.effects:
                # 后台任务事实的提交 ID 是阶段关联，并不是条件臂。
                continue
            key, sep, arm = token.partition(":")
            if key not in self.branches and (frozen or key not in self.proofs):
                return None
            if not sep and pending is not None and frozen and pending.split(":", 1)[0] not in self.branches and pending not in self.effects:
                arm, pending = pending, next(tokens, None)
            if not arm and key not in self.branches:
                return None
            index = self.arm(key, arm) if arm else 1
            # 无法与确定的阅读图臂顺序对齐时不予自动关闭。
            if index is None or key in result:
                return None
            result[key] = index
        return result


def interaction_status(analysis):
    """对已校验的分析汇总交互结论；缺失清单或关键未知不会被归为无库。"""
    flow = analysis.get("business_flow") or {}
    coverage = flow.get("interaction_coverage") or []
    interactions = flow.get("interactions")
    if (not coverage or not isinstance(interactions, list) or flow.get("unknowns")
            or any(item.get("conclusion") == "unresolved" for item in flow.get("gap_assessments", []))
            or any(item.get("kind") == "unresolved" for item in coverage)
            or sum(item.get("kind") == "root" for item in coverage) != 1):
        return "unresolved"
    parents = {parent for node in coverage for parent in node.get("parent_ids", [])}
    if (any(node.get("kind") == "local" and node.get("coverage_id") not in parents
            or node.get("kind") in {"interaction", "external"} and not node.get("interaction_ids")
            or node.get("kind") == "none" and (node.get("interaction_ids") or node.get("coverage_id") in parents)
            or not node.get("binding_refs") or not node.get("target_refs") for node in coverage)
            or Counter(identifier for node in coverage for identifier in node.get("interaction_ids", [])) !=
            Counter(item.get("interaction_id") for item in interactions)):
        return "unresolved"
    by_id = {node.get("coverage_id"): node for node in coverage}
    root = next(node for node in coverage if node.get("kind") == "root")
    if len(by_id) != len(coverage) or root.get("parent_ids") or root.get("call_ids"):
        return "unresolved"
    reachable = {root.get("coverage_id")}
    remaining = by_id.keys() - reachable
    while remaining:
        children = {key for key in remaining if by_id[key].get("parent_ids") and set(by_id[key]["parent_ids"]) <= reachable}
        if not children:
            return "unresolved"
        reachable.update(children)
        remaining -= children
    return "has_persistence" if any(item.get("kind") == "persistence" for item in interactions) else "no_persistence_in_reviewed_scope"


def _indexed(items, field, error, errors):
    result = {}
    for item in items:
        identifier = item[field]
        if not identifier.strip() or identifier in result:
            errors.append(f"{error}: {identifier}")
        result[identifier] = item
    return result


def _diagram_messages(diagram, errors):
    from .validation import _DIAGRAM_CONTROL, _DIAGRAM_DECLARATION, _DIAGRAM_EVIDENCE, _DIAGRAM_MESSAGE

    declared, messages, controls, rect_bases = {}, [], [], []
    refs, markers, subflow = set(), [], None
    for raw in diagram.splitlines():
        line = raw.strip()
        if match := _DIAGRAM_EVIDENCE.fullmatch(line):
            refs.add(match[1])
        elif match := _INTERACTION_MARKER.fullmatch(line):
            markers.append(match[1])
        elif re.match(r"%%\s*interaction\s*:", line):
            errors.append("BUSINESS_READER_INTERACTION_MARKER_INVALID")
        elif match := _SUBFLOW_MARKER.fullmatch(line):
            subflow = match[1]
        elif line == TRANSPARENT_BACKGROUND_RECT and not controls:
            rect_bases.append(len(controls))
        elif line == "end" and rect_bases and len(controls) == rect_bases[-1]:
            rect_bases.pop()
        elif line and not line.startswith("%%"):
            if message := _DIAGRAM_MESSAGE.fullmatch(line):
                messages.append((message.groups(), refs, tuple(controls), markers, subflow))
            else:
                errors.extend(f"BUSINESS_READER_INTERACTION_MARKER_ORPHAN: {marker}" for marker in markers)
                if declaration := _DIAGRAM_DECLARATION.fullmatch(line):
                    declared[declaration[1]] = (line.split(None, 1)[0], declaration[2] or declaration[1])
                elif control := _DIAGRAM_CONTROL.fullmatch(line):
                    keyword = control[1]
                    if keyword in {"else", "and"} and controls:
                        # else/and 保留首臂的控制身份，同时要求本臂也有证据。
                        kind, start_refs, _, index = controls[-1]
                        controls[-1] = (kind, start_refs, refs, index + 1)
                    else:
                        controls.append((keyword, refs, refs, 1))
                elif line == "end" and controls:
                    controls.pop()
            refs, markers, subflow = set(), [], None
    errors.extend(f"BUSINESS_READER_INTERACTION_MARKER_ORPHAN: {marker}" for marker in markers)
    return declared, messages


def _control_path_matches(path, controls, evidence):
    relevant = [(start, refs, index) for kind, start, refs, index in controls if kind != "par"]
    # 条件证据需要同时位于开臂和实际所在臂，不能由相邻分支的消息注释替代。
    for key, arm in path.items():
        wanted = evidence.refs_for_condition(key)
        if not any(index == arm and evidence.same(wanted, start) and evidence.same(wanted, refs)
                   for start, refs, index in relevant):
            return False
    return all(any(evidence.same(evidence.refs_for_condition(key), start) and arm == index
                   for key, arm in path.items()) for start, _, index in relevant)


def _reader_errors(flow, facts, interactions, paths, execution_refs, prerequisites, evidence, errors,
                   *, ordered=(), linear_order=(), complete=False):
    from .validation import (_PERSISTENCE_READ, _PERSISTENCE_WRITE, _reader_sections,
                             _concrete_message)

    lifelines = {line["alias"]: line for line in flow.get("lifelines", [])}
    significant_facts = {fact["fact_id"]: fact for group in ("persistence_actions", "effects") for fact in facts.get(group, [])}
    persistence = {fact["fact_id"]: fact for fact in facts.get("persistence_actions", [])}
    sections = [flow] if complete else _reader_sections(flow)
    seen = Counter()
    navigation, positions, nonlinear = {}, defaultdict(list), set()
    outcomes = [fact for fact in facts.get("outcomes", []) if fact.get("phase") == "entry"
                and (fact.get("details") or {}).get("observed_by_entry")
                and not (fact.get("details") or {}).get("possible_handlers")
                and fact.get("type") in {"entry_response", "throw", "raise"}]
    for section in sections:
        view = "analysis" if complete else section.get("id", "overview")
        declared, messages = _diagram_messages(section.get("diagram", ""), errors)
        exits = []
        for index, ((sender, arrow, recipient, label), refs, controls, markers, subflow) in enumerate(messages):
            if subflow and "【子流程】" in label:
                navigation[subflow] = (index, controls)
            boundary = lifelines.get(recipient, {})
            recipient_kind = boundary.get("kind")
            sender_kind = lifelines.get(sender, {}).get("kind")
            requested = arrow in _REQUESTS
            needs_marker = requested and (recipient_kind in _BOUNDARIES or
                sender_kind == recipient_kind == "service" and sender != recipient)
            if needs_marker and not markers:
                errors.append(f"BUSINESS_READER_INTERACTION_MARKER_MISSING: {view}:{sender}->{recipient}")
            if len(markers) > 1:
                errors.append(f"BUSINESS_READER_INTERACTION_MARKER_DUPLICATE: {view}:{','.join(markers)}")
            for identifier in markers:
                seen[identifier] += 1
                item = interactions.get(identifier)
                if item is None:
                    errors.append(f"BUSINESS_READER_INTERACTION_UNKNOWN: {identifier}")
                    continue
                position = (navigation[view][0], index) if view in navigation else (index, -1)
                positions[identifier].append(position)
                local_file = _local_file(item, persistence) and recipient_kind == "service"
                if (not requested or recipient != item["boundary"] or not {sender, recipient} <= declared.keys()
                        or not {sender, recipient} <= lifelines.keys() or "【子流程】" in label
                        or sender_kind not in {"service", "middleware", "external"}
                        or declared[sender][0] != "participant" or declared[recipient][0] != "participant"
                        or not _concrete_message(label, ()) or not evidence.same(refs, item["evidence_refs"])
                        or not evidence.same(refs, execution_refs[identifier])
                        or any(not evidence.primary(significant_facts[fact_id], refs) for fact_id in item["fact_ids"] if fact_id in significant_facts)
                        or sender == recipient and item["kind"] != "handoff" and not local_file
                        or local_file and sender != recipient):
                    errors.append(f"BUSINESS_READER_INTERACTION_MISMATCH: {identifier}")
                    continue
                # 存储对象必须出现在请求本身；远端系统的身份可由真实生命线承载。
                resource, chinese = item["resource_name"], item["resource_label"]
                text = label.replace("<br/>", "")
                identity_on_lifeline = (item["kind"] == "external" and boundary.get("name") == resource
                                        and (chinese in declared[recipient][1] or chinese in text))
                if not identity_on_lifeline and (not _contains(label, resource) or chinese not in text):
                    errors.append(f"BUSINESS_READER_INTERACTION_RESOURCE_MISSING: {identifier}:{resource}")
                action = {"read": _PERSISTENCE_READ, "write": _PERSISTENCE_WRITE,
                          "call": _CALL_ACTION, "submit": _SUBMIT_ACTION}[item["operation"]]
                action_text = text.replace(resource, "").replace(chinese, "")
                if not any(_CHINESE.search(match[0]) for match in action.finditer(action_text)):
                    errors.append(f"BUSINESS_READER_INTERACTION_OPERATION_MISSING: {identifier}")
                context = (*navigation.get(view, (None, ()))[1], *controls)
                if any(control[0] in {"par", "loop"} for control in context):
                    nonlinear.add(identifier)
                if not _control_path_matches(paths.get(identifier) or {}, context, evidence):
                    errors.append(f"BUSINESS_READER_INTERACTION_CONDITION_MISMATCH: {identifier}")
                if item["phase"] == "entry" and any(controls[:len(exit_path)] == exit_path or exit_path[:len(controls)] == controls
                                                     for exit_path in exits):
                    errors.append(f"BUSINESS_READER_INTERACTION_AFTER_EXIT: {identifier}")
            if arrow in {"-->>", "-->"} and recipient_kind == "caller" and any(evidence.primary(fact, refs) for fact in outcomes):
                exits.append(controls)
    for identifier in interactions:
        if seen[identifier] == 0:
            errors.append(f"BUSINESS_READER_INTERACTION_MISSING: {identifier}")
        elif seen[identifier] > 1:
            errors.append(f"BUSINESS_READER_INTERACTION_DUPLICATE: {identifier}")
        if positions[identifier] and prerequisites[identifier] and not any(
                positions[parent] and min(positions[parent]) < min(positions[identifier])
                for parent in prerequisites[identifier]):
            errors.append(f"BUSINESS_READER_INTERACTION_BACKGROUND_ORDER: {identifier}")
    for before, after in [*ordered, *(pair for pair in linear_order if not nonlinear.intersection(pair))]:
        if positions[before] and positions[after] and min(positions[before]) >= min(positions[after]):
            errors.append(f"BUSINESS_READER_INTERACTION_ORDER_MISMATCH: {before}:{after}")
    return positions, nonlinear


def validate_interaction_coverage(analysis, facts):
    """校验冻结调用、证明关系、交互记录与真实阅读图，不能证明未报告的语义。"""
    flow = analysis.get("business_flow") or {}
    if not flow.get("interaction_coverage") or not isinstance(flow.get("interactions"), list):
        return ["INTERACTION_COVERAGE_MISSING: business_flow.interaction_coverage/interactions"]
    errors = []
    if interaction_status(analysis) == "unresolved":
        errors.append("INTERACTION_UNRESOLVED")
    nodes = _indexed(flow["interaction_coverage"], "coverage_id", "INTERACTION_COVERAGE_DUPLICATE", errors)
    interactions = _indexed(flow["interactions"], "interaction_id", "INTERACTION_ID_DUPLICATE", errors)
    calls = {call["fact_id"]: call for call in facts.get("calls", [])}
    effect_facts = {effect["fact_id"]: effect for effect in facts.get("effects", [])
                    if effect["type"] in _SIGNIFICANT_EFFECTS}
    persistence = {fact["fact_id"]: fact for fact in facts.get("persistence_actions", [])}
    significant = {**effect_facts, **persistence}
    io_contexts = {fact.get("context_id") for fact in significant.values() if fact.get("context_id")}
    io_calls = {(fact.get("details") or {}).get("task_call") for fact in effect_facts.values()}
    object_gaps = {gap.get("target_id") for gap in facts.get("gaps", []) if gap.get("code") == "PERSISTENCE_OBJECT_UNRESOLVED"}
    evidence = _Evidence(flow, facts)
    errors.extend(f"INTERACTION_EVIDENCE_SOURCE_CONFLICT: {identifier}" for identifier in sorted(evidence.conflicts))
    roots = [key for key, node in nodes.items() if node["kind"] == "root"]
    if len(roots) != 1:
        return sorted(set([*errors, "INTERACTION_COVERAGE_ROOT_INVALID"]))
    root = roots[0]
    assignments, references, fact_assignments = defaultdict(list), defaultdict(list), defaultdict(list)
    paths, children = {}, defaultdict(set)
    for key, node in nodes.items():
        refs = [*node["binding_refs"], *node["target_refs"]]
        if (not node["binding_refs"] or not node["target_refs"] or not set(refs) <= evidence.proofs.keys()
                or not _CHINESE.search(node["explanation"])):
            errors.append(f"INTERACTION_COVERAGE_EVIDENCE_INVALID: {key}")
        if node["kind"] == "unresolved":
            errors.append(f"INTERACTION_UNRESOLVED: {key}")
        path = evidence.path(node["conditions"])
        if path is None:
            errors.append(f"INTERACTION_COVERAGE_CONDITION_INVALID: {key}")
        paths[key] = path or {}
        parents = set(node["parent_ids"])
        if key == root and node["call_ids"]:
            errors.append(f"INTERACTION_COVERAGE_ROOT_CALLS_FORBIDDEN: {key}")
        if (key == root and (parents or paths[key] or node["phase"] != "entry")
                or key != root and (not parents or key in parents or not parents <= nodes.keys())):
            errors.append(f"INTERACTION_COVERAGE_PARENT_INVALID: {key}")
        for parent in parents & nodes.keys():
            children[parent].add(key)
        for call_id in node["call_ids"]:
            assignments[call_id].append(key)
            if call_id not in calls:
                errors.append(f"INTERACTION_COVERAGE_CALL_UNKNOWN: {call_id}")
                continue
            call = calls[call_id]
            wanted = evidence.path(call.get("conditions", []), frozen=True)
            if (wanted is None or not wanted.items() <= paths[key].items() or node["phase"] != call["phase"]):
                errors.append(f"INTERACTION_COVERAGE_CALL_PATH_MISMATCH: {call_id}")
            if not evidence.primary(call, node["binding_refs"]):
                errors.append(f"INTERACTION_COVERAGE_CALL_BINDING_MISSING: {call_id}")
            target = (call.get("details") or {}).get("target")
            frozen_target = {spot for spots in evidence.frozen.values() for spot in spots if target and spot[2] == target}
            if frozen_target and node["kind"] in {"local", "none"} and not (
                    {spot[:3] for spot in frozen_target} & {spot[:3] for spot in evidence.spots(node["target_refs"])}):
                errors.append(f"INTERACTION_COVERAGE_CALL_TARGET_MISMATCH: {call_id}")
            if node["kind"] == "none" and (call.get("type") == "external_api" or call.get("context_id") in io_contexts
                    or call_id in io_calls or call_id in object_gaps or call.get("context_id") in object_gaps):
                errors.append(f"INTERACTION_COVERAGE_CALL_DOWNGRADED: {call_id}")
        for identifier in node["interaction_ids"]:
            references[identifier].append(key)
            if identifier not in interactions:
                errors.append(f"INTERACTION_COVERAGE_REFERENCE_UNKNOWN: {identifier}")

    for call_id in calls:
        if len(assignments[call_id]) != 1:
            errors.append(f"INTERACTION_COVERAGE_CALL_COUNT: {call_id}:{len(assignments[call_id])}")
    # 所有父链都必须有根、无环。迭代处理避免深调用链的递归栈上限。
    ancestors = {root: set()}
    pending = set(nodes) - {root}
    while pending:
        ready = {key for key in pending if set(nodes[key]["parent_ids"]) and set(nodes[key]["parent_ids"]) <= ancestors.keys()}
        if not ready:
            errors.extend(f"INTERACTION_COVERAGE_PATH_UNCLOSED: {key}" for key in sorted(pending))
            break
        for key in ready:
            parents = set(nodes[key]["parent_ids"])
            ancestors[key] = parents | {ancestor for parent in parents for ancestor in ancestors[parent]}
        pending -= ready

    context_nodes = defaultdict(set)
    for call_id, owners in assignments.items():
        if call_id in calls and calls[call_id].get("context_id"):
            context_nodes[calls[call_id]["context_id"]].update(owners)
    root_node = nodes[root]
    registration = (facts.get("registration") or {}).get("source_evidence") or []
    if registration:
        point = registration[0]
        if not any(spot[0] == "project" and spot[1] == point["file"].replace("\\", "/")
                   and spot[3] <= point["line"] <= spot[4] for spot in evidence.spots(root_node["binding_refs"])):
            errors.append(f"INTERACTION_COVERAGE_ROOT_BINDING_MISSING: {root}")
    else:
        errors.append(f"INTERACTION_COVERAGE_ROOT_BINDING_MISSING: {root}")
    if not evidence.related(root_node["binding_refs"], root_node["target_refs"]):
        errors.append(f"INTERACTION_COVERAGE_ROOT_TARGET_MISSING: {root}")
    review_refs = (analysis.get("review", {}).get("outcome") or {}).get("evidence_refs", [])
    if not evidence.same(review_refs, root_node["target_refs"]):
        errors.append(f"INTERACTION_COVERAGE_ROOT_RESULT_MISSING: {root}")
    node_signatures = {}
    # 只对完整分析图实际声明的 alt 臂做闭合检查，不猜测源码中未报告的条件。
    _, analysis_messages = _diagram_messages(flow.get("diagram", ""), [])
    declared_arms = defaultdict(set)
    conditions = {key for path in paths.values() for key in path}
    control_arms = set()
    for _, _, controls, _, _ in analysis_messages:
        for control, refs, _, arm in controls:
            if control == "alt":
                control_arms.add((frozenset(refs), arm))
    for refs, arm in control_arms:
        for condition in conditions:
            if evidence.same(evidence.refs_for_condition(condition), refs):
                declared_arms[condition].add(arm)
    for key, node in nodes.items():
        kind = node["kind"]
        signature = (kind, node["phase"], frozenset(paths[key].items()), frozenset(node["parent_ids"]),
                     frozenset(evidence.spots(node["binding_refs"])), frozenset(evidence.spots(node["target_refs"])))
        if signature in node_signatures and (not node["call_ids"] or node_signatures[signature]):
            errors.append(f"INTERACTION_COVERAGE_PATH_DUPLICATE: {key}")
        node_signatures[signature] = not node["call_ids"]
        if kind == "local" and not children[key]:
            errors.append(f"INTERACTION_COVERAGE_LOCAL_UNCLOSED: {key}")
        if kind == "local":
            child_arms = defaultdict(set)
            for child in children[key]:
                for condition, arm in paths[child].items():
                    if condition not in paths[key]:
                        child_arms[condition].add(arm)
            for condition, arms in child_arms.items():
                if not declared_arms[condition] <= arms:
                    errors.append(f"INTERACTION_COVERAGE_BRANCH_UNCLOSED: {key}:{condition}")
        if kind == "none" and (children[key] or node["interaction_ids"]):
            errors.append(f"INTERACTION_COVERAGE_NONE_CONFLICT: {key}")
        if kind in {"local", "external", "none"} and not (evidence.spots(node["target_refs"]) - evidence.spots(node["binding_refs"])):
            errors.append(f"INTERACTION_COVERAGE_TARGET_MISSING: {key}")
        if kind in {"external", "interaction"} and not node["interaction_ids"]:
            errors.append(f"INTERACTION_COVERAGE_TERMINAL_MISSING: {key}")
        for parent in set(node["parent_ids"]) & nodes.keys():
            prior = nodes[parent]
            if not paths[parent].items() <= paths[key].items() or (prior["phase"] == "background" and node["phase"] == "entry"):
                errors.append(f"INTERACTION_COVERAGE_PARENT_PATH_MISMATCH: {key}:{parent}")
            if not evidence.related(prior["target_refs"], node["binding_refs"]):
                # 已冻结的上下文能补充父子关系，但不能替代本地目标的实现证据。
                if prior["kind"] == "local" or not any(parent in context_nodes[(calls[call_id].get("details") or {}).get("parent_context")]
                           for call_id in node["call_ids"] if call_id in calls):
                    errors.append(f"INTERACTION_COVERAGE_PARENT_EVIDENCE_UNRELATED: {key}:{parent}")
        for call_id in node["call_ids"]:
            if call_id not in calls:
                continue
            context = (calls[call_id].get("details") or {}).get("parent_context")
            expected = context_nodes.get(context, set()) - {key}
            if expected and expected.isdisjoint(ancestors.get(key, set())):
                errors.append(f"INTERACTION_COVERAGE_CALL_PARENT_MISMATCH: {call_id}")
            if (call_id in object_gaps or calls[call_id].get("context_id") in object_gaps) and not any(
                    interactions.get(identifier, {}).get("kind") == "persistence"
                    for descendant in nodes if descendant == key or key in ancestors.get(descendant, ())
                    for identifier in nodes[descendant]["interaction_ids"]):
                errors.append(f"INTERACTION_UNRESOLVED_OBJECT: {call_id}")
        if node["phase"] == "background" and not any(
                interactions.get(identifier, {}).get("kind") == "handoff"
                for ancestor in ancestors.get(key, ()) for identifier in nodes[ancestor]["interaction_ids"]):
            errors.append(f"INTERACTION_COVERAGE_BACKGROUND_HANDOFF_MISSING: {key}")
    if not children[root] and not root_node["interaction_ids"]:
        outcomes = [fact for fact in facts.get("outcomes", []) if (fact.get("details") or {}).get("observed_by_entry")]
        if any(not evidence.primary(fact, root_node["target_refs"]) for fact in outcomes):
            errors.append(f"INTERACTION_COVERAGE_ROOT_RESULT_MISSING: {root}")

    from .validation import _PERSISTENCE_BOUNDARIES
    lifelines = {line["alias"]: line for line in flow.get("lifelines", [])}
    interaction_paths, execution_refs, prerequisites = {}, defaultdict(set), defaultdict(set)
    signatures = set()
    for identifier, item in interactions.items():
        kind, operation = item["kind"], item["operation"]
        line = lifelines.get(item["boundary"], {})
        boundary = line.get("kind")
        if (not item["resource_name"].strip() or not _CHINESE.search(item["resource_label"])
                or not item["outcome"].strip() or not item["evidence_refs"]
                or not set(item["evidence_refs"]) <= evidence.proofs.keys() or not line.get("evidence_refs")):
            errors.append(f"INTERACTION_EVIDENCE_INVALID: {identifier}")
        if not ((kind == "persistence" and operation in {"read", "write"} and (boundary in _BOUNDARIES or
                    boundary == "service" and _local_file(item, persistence)))
                or (kind == "external" and operation == "call" and boundary in {"external", "middleware", "service"})
                or (kind == "handoff" and operation == "submit" and boundary in {"middleware", "external", "service"})):
            errors.append(f"INTERACTION_BOUNDARY_MISMATCH: {identifier}")
        path = evidence.path(item["conditions"])
        if path is None:
            errors.append(f"INTERACTION_CONDITION_INVALID: {identifier}")
        interaction_paths[identifier] = path or {}
        owners = references[identifier]
        signature = (kind, operation, item["resource_name"], item["boundary"], item["phase"],
                     frozenset(interaction_paths[identifier].items()), frozenset(owners),
                     frozenset(evidence.spots(item["evidence_refs"])))
        if signature in signatures and not item["fact_ids"]:
            errors.append(f"INTERACTION_PATH_DUPLICATE: {identifier}")
        signatures.add(signature)
        if len(owners) != 1:
            errors.append(f"INTERACTION_COVERAGE_REFERENCE_COUNT: {identifier}:{len(owners)}")
        for owner in owners:
            node = nodes[owner]
            execution_refs[identifier].update(ref for ref in node["target_refs"] if evidence.same([ref], item["evidence_refs"]))
            if item["phase"] == "background":
                prerequisites[identifier].update(handoff for ancestor in ancestors.get(owner, ())
                    for handoff in nodes[ancestor]["interaction_ids"] if interactions.get(handoff, {}).get("kind") == "handoff")
            if (node["phase"] != item["phase"] or paths[owner] != interaction_paths[identifier]
                    or not evidence.same(node["target_refs"], item["evidence_refs"])
                    or node["kind"] == "external" and kind != "external"):
                errors.append(f"INTERACTION_COVERAGE_REFERENCE_MISMATCH: {owner}:{identifier}")
        if len(set(item["fact_ids"]) & persistence.keys()) > 1 or len(set(item["fact_ids"]) & effect_facts.keys()) > 1:
            errors.append(f"INTERACTION_FACT_GROUP_INVALID: {identifier}")
        for fact_id in item["fact_ids"]:
            fact_assignments[fact_id].append(identifier)
            if fact_id not in significant:
                errors.append(f"INTERACTION_FACT_UNKNOWN: {identifier}:{fact_id}")
                continue
            fact = significant[fact_id]
            details = fact.get("details") or {}
            wanted = evidence.path(fact.get("conditions", []), frozen=True)
            if (wanted is None or not wanted.items() <= interaction_paths[identifier].items()
                    or item["phase"] != fact["phase"] or not evidence.primary(fact, item["evidence_refs"])):
                errors.append(f"INTERACTION_FACT_EVIDENCE_MISMATCH: {identifier}:{fact_id}")
            execution_refs[identifier].update(ref for ref in item["evidence_refs"] if evidence.primary(fact, [ref]))
            context = context_nodes.get(fact.get("context_id"), set())
            if context and any(context.isdisjoint({owner, *ancestors.get(owner, ())}) for owner in owners):
                errors.append(f"INTERACTION_FACT_PATH_MISMATCH: {identifier}:{fact_id}")
            if fact_id in persistence:
                matches = (kind == "persistence" and operation == details.get("operation")
                           and item["resource_name"] == details.get("resource_name")
                           and boundary in _PERSISTENCE_BOUNDARIES.get(details.get("resource_type"), {"database"}))
            elif fact["type"] == "external_call_attempt":
                matches = (kind == "external" and line.get("name") == details.get("system")
                           and item["resource_name"] in {details.get("system"), details.get("endpoint")})
            else:
                matches = kind == "handoff" and item["resource_name"] == details.get("executor_name")
            if not matches:
                errors.append(f"INTERACTION_FACT_MISMATCH: {identifier}:{fact_id}")
    for fact_id in significant:
        if len(fact_assignments[fact_id]) != 1:
            errors.append(f"INTERACTION_FACT_COUNT: {fact_id}:{len(fact_assignments[fact_id])}")

    # 冻结 flow 已给出事实调用顺序；仅比较相同条件、阶段的交互。
    step_order = {step["fact_id"]: index for index, step in enumerate(facts.get("flow", []))
                  if step.get("kind") in {"persistence", "submit", "state_change"}}
    ordered, linear_order = set(), set()
    grouped = defaultdict(list)
    for identifier, item in interactions.items():
        grouped[(item["phase"], frozenset(interaction_paths[identifier].items()))].append(identifier)
    for group in grouped.values():
        frozen_order = sorted((min(step_order[ref] for ref in interactions[identifier]["fact_ids"] if ref in step_order), identifier)
                              for identifier in group if set(interactions[identifier]["fact_ids"]) & step_order.keys())
        ordered.update((before[1], after[1]) for before, after in zip(frozen_order, frozen_order[1:]) if before[0] < after[0])
        # 新增的同父、同一固定声明的线性执行位置可核对相对顺序；
        # 不跨声明、回调父路径、循环或并发臂按行号推断执行顺序。
        siblings = defaultdict(list)
        for identifier in group:
            owners = references[identifier]
            if len(owners) != 1 or interactions[identifier]["fact_ids"] or nodes[owners[0]]["call_ids"]:
                continue
            spots = evidence.spots(execution_refs[identifier])
            if len(spots) == 1:
                spot, = spots
                siblings[(frozenset(nodes[owners[0]]["parent_ids"]), spot[:3])].append((spot[3], spot[4], identifier))
        for siblings_in_declaration in siblings.values():
            siblings_in_declaration.sort()
            linear_order.update((before[2], after[2]) for before, after in zip(siblings_in_declaration, siblings_in_declaration[1:])
                                if before[1] < after[0])
    if flow.get("presentation"):
        positions, nonlinear = _reader_errors(flow, facts, interactions, interaction_paths, execution_refs, prerequisites,
                                              evidence, errors, ordered=ordered, linear_order=linear_order, complete=True)
        # 实际阅读图还需保留完整分析图已报告的同路径线性先后，不借拆图倒置。
        for group in grouped.values():
            visible = sorted((min(positions[identifier]), identifier) for identifier in group
                             if positions[identifier] and identifier not in nonlinear)
            ordered.update((before[1], after[1]) for before, after in zip(visible, visible[1:]))
    _reader_errors(flow, facts, interactions, interaction_paths, execution_refs, prerequisites, evidence, errors,
                   ordered=ordered, linear_order=linear_order)
    return sorted(set(errors))
