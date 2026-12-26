"""Pure evidence, control, ordering and document gates."""
import re

from . import SCHEMA_VERSION
from .models import RuleResult, SequenceBlock, ValidationReport
from .repository import digest
from .control_flow import build_control_flow
from .delivery import mermaid_language_problems
from ..core.lifeline import lifeline_boundary_problems, message_resource_consistency_problems
from ..core.sequence import text_layout_errors, validate_sequence

ANCHOR = re.compile(r"line:(\d+)(?:-(\d+))?")


def resolve_evidence(model, snapshot):
    """Every cited anchor must resolve inside the frozen committed inventory."""
    sources = {path: raw.decode("utf-8", "replace").splitlines() for path, raw in snapshot.contents}
    rules = []
    for scope in model.scopes:
        for item in scope.evidence:
            lines = sources.get(item.path)
            match = ANCHOR.fullmatch(item.anchor or "")
            start = int(match.group(1)) if match else 0
            end = int(match.group(2) or match.group(1)) if match else 0
            resolvable = (item.origin == "code" and bool(item.evidence_id.strip())
                          and lines is not None and match is not None and bool(item.text.strip())
                          and 1 <= start <= end <= len(lines))
            rules.append(RuleResult("evidence.anchor", resolvable, f"{scope.scope.entry_id}: {item.evidence_id} @ {item.path} {item.anchor}"))
    return ValidationReport(tuple(rules))


def _code_evidence(scope):
    return {item.evidence_id for item in scope.evidence if item.origin == "code" and item.evidence_id.strip()}


# 返回类步骤不寻址资源；其余进入资源型边界的消息必须有资源记录。
_NON_RESOURCE_STEP_KINDS = frozenset({"call_return", "return", "raise", "throw", "panic", "break", "continue"})


def _scope_participants(scope):
    """生命线身份来自步骤端点与根入口，不从显示标签猜角色。"""
    names = {scope.scope.symbol.qualified_name}
    for step in scope.steps:
        names.update((step.sender, step.receiver))
    return names


def _step_resource_message(step, *, proposal=False):
    """把步骤转为共享校验所需的带资源消息记录；返回类步骤不要求接收资源。"""
    return {
        "sender": step.sender, "receiver": step.receiver,
        "sender_role": step.sender_role, "receiver_role": step.receiver_role,
        "sender_resource": step.sender_resource, "receiver_resource": step.receiver_resource,
        "resource_required": True if proposal else step.kind not in _NON_RESOURCE_STEP_KINDS,
    }


def _boundary_and_role_problems(steps, boundaries, allowed_for_boundary, allowed_for_step, extra_names=(), proposal=False):
    """只检查边界声明、生命线覆盖与步骤角色；返回 (boundary, resource) 两组错误。"""
    boundary_errors = list(lifeline_boundary_problems(boundaries))
    declared = {item.alias: item for item in boundaries}
    names = set(extra_names)
    for step in steps:
        names.update((step.sender, step.receiver))
    for name in sorted(names):
        if name not in declared:
            boundary_errors.append(f"LIFELINE_BOUNDARY_DECLARATION_MISSING: {name}")
    for alias in sorted(declared):
        if alias not in names:
            boundary_errors.append(f"LIFELINE_BOUNDARY_UNUSED: {alias}")
    for boundary in boundaries:
        if not set(boundary.evidence_ids) or not set(boundary.evidence_ids) <= allowed_for_boundary:
            boundary_errors.append(f"LIFELINE_BOUNDARY_EVIDENCE_INVALID: {boundary.alias}")
    resource_errors = []
    for step in steps:
        allowed = allowed_for_step(step)
        for side in ("sender", "receiver"):
            name, role = getattr(step, side), getattr(step, f"{side}_role")
            if name in declared and declared[name].role != role:
                boundary_errors.append(f"STEP_ROLE_DECLARATION_MISMATCH: {step.step_id}: {name}")
            record = getattr(step, f"{side}_resource")
            if record is not None and record.evidence_ids and not set(record.evidence_ids) <= allowed:
                resource_errors.append(f"MESSAGE_RESOURCE_EVIDENCE_UNBOUND: {step.step_id}: {side}")
    resource_errors.extend(message_resource_consistency_problems(
        [_step_resource_message(step, proposal=proposal) for step in steps], boundaries))
    return boundary_errors, resource_errors


def scope_lifeline_report(scope):
    """检查一个源码范围的边界声明、角色一致性和消息资源记录。"""
    allowed = _code_evidence(scope)
    return _boundary_and_role_problems(
        scope.steps, scope.boundaries, allowed, lambda step: set(step.evidence_ids),
        extra_names=(scope.scope.symbol.qualified_name,))


def scope_lifeline_problems(scope):
    boundary_errors, resource_errors = scope_lifeline_report(scope)
    return boundary_errors + resource_errors


def proposal_lifeline_report(annotations, evidence_ids):
    """提案边界与提案步骤共用需求或来源区段证据，并须覆盖提案生命线。"""
    allowed = set(evidence_ids)
    return _boundary_and_role_problems(
        annotations.proposed_steps, annotations.proposed_boundaries, allowed,
        lambda step: set(step.source_ids) | set(step.requirement_ids), proposal=True)


def proposal_lifeline_problems(annotations, evidence_ids):
    boundary_errors, resource_errors = proposal_lifeline_report(annotations, evidence_ids)
    return boundary_errors + resource_errors


def _fact_evidence(scope):
    for step in scope.steps:
        yield step.step_id, set(step.evidence_ids)
    for control in scope.controls:
        yield control.control_id, set(control.evidence_ids)
        for exit_id in control.exit_ids:
            yield exit_id, set(control.evidence_ids)
    for operation in scope.external:
        yield operation.operation_id, set(operation.evidence_ids)


def target_evidence(scopes):
    """Bind a proof to the fact it supports, not merely its containing scope."""
    targets = {}
    for scope in scopes:
        evidence = _code_evidence(scope)
        for identifier, references in _fact_evidence(scope):
            # 引用有缺口时整组无效，不把目标自报的 ID 当成已解析证据。
            targets.setdefault(identifier, set()).update(references if references <= evidence else ())
        for symbol in scope.symbols:
            targets.setdefault(symbol.symbol_id, set()).update(
                item.evidence_id for item in scope.evidence if item.symbol_id == symbol.symbol_id and item.evidence_id in evidence)
    return targets


class FlowValidator:
    def validate_model(self, model):
        rules, gaps = [], []
        scope_ids = [scope.scope.entry_id for scope in model.scopes]
        rules.append(RuleResult("model.unique_scopes", len(scope_ids) == len(set(scope_ids)), "unique selected units"))
        for scope in model.scopes:
            evidence = {item.evidence_id: item for item in scope.evidence}
            steps = {item.step_id: item for item in scope.steps}
            controls = {item.control_id: item for item in scope.controls}
            contexts = {item.context_id for item in scope.contexts}
            rules.append(RuleResult("model.unique_ids", len(steps) == len(scope.steps) and len(evidence) == len(scope.evidence) and len(controls) == len(scope.controls) and len(contexts) == len(scope.contexts), scope.scope.entry_id))
            boundary_problems, resource_problems = scope_lifeline_report(scope)
            rules.append(RuleResult("model.lifeline_boundary", not boundary_problems,
                                    "；".join(boundary_problems) or "生命线均为有证据的交互边界，声明覆盖全部端点"))
            rules.append(RuleResult("model.message_resource", not resource_problems,
                                    "；".join(resource_problems) or "资源型边界的消息均带具体资源、描述、动作与证据"))
            code_evidence = _code_evidence(scope)
            for target, references in _fact_evidence(scope):
                missing = sorted(references - code_evidence)
                rules.append(RuleResult("fact.evidence", bool(references) and not missing,
                                        f"{scope.scope.entry_id}: {target} 证据：{', '.join(missing or sorted(references)) if references else '无证据'}"))
            observed_steps, observed_controls, observed_exits = [], [], []
            order = {(item.block_id, item.exit_id): item.item_ids for item in scope.ordering}
            exit_labels = {(item.block_id, item.exit_id): item.label for item in scope.ordering}
            observed_order = set()
            rules.append(RuleResult("control.unique_order", len(order) == len(scope.ordering), scope.scope.entry_id))
            try:
                graph = build_control_flow(scope.sequence, scope.steps, scope.controls, scope.contexts)
                valid_graph = bool(scope.control_flow) and scope.control_flow == graph
            except (ValueError, KeyError):
                graph, valid_graph = (), False
            rules.append(RuleResult("control.flow_graph", valid_graph, scope.scope.entry_id))
            for control in scope.controls:
                incoming = tuple(sorted({edge.source_id for edge in graph if edge.target_id == control.control_id}))
                outgoing = tuple(sorted({edge.target_id for edge in graph if edge.source_id == control.control_id}))
                rules.append(RuleResult("control.adjacency", control.predecessors == incoming and control.successors == outgoing, control.control_id))
            def visit(block, parent="", incoming_terminated=frozenset(), incoming_previous=frozenset()):
                if block.kind != "sequence":
                    observed_controls.append(block.block_id)
                    control = controls.get(block.block_id)
                    rules.append(RuleResult("control.parent_exits", control is not None and control.parent_id == parent and control.kind == block.kind and control.condition == block.label and control.exit_ids == tuple(arm.exit_id for arm in block.arms), block.block_id))
                    current_parent = block.block_id
                else:
                    current_parent = parent
                outcomes = []
                for arm in block.arms:
                    key = (block.block_id, arm.exit_id)
                    observed_order.add(key)
                    actual = tuple(item.block_id if isinstance(item, SequenceBlock) else item.step_id for item in arm.items)
                    rules.append(RuleResult("control.source_order", key in order and order[key] == actual, block.block_id + ":" + arm.exit_id))
                    rules.append(RuleResult("control.exit_label", exit_labels.get(key) == arm.label, block.block_id + ":" + arm.exit_id))
                    if arm.exit_id:
                        observed_exits.append(arm.exit_id)
                    terminated, previous = set(incoming_terminated), set(incoming_previous)
                    for item in arm.items:
                        if isinstance(item, SequenceBlock):
                            terminated, previous = visit(item, current_parent, terminated, previous)
                        else:
                            step = steps.get(item.step_id)
                            observed_steps.append(item.step_id)
                            rules.append(RuleResult("step.reference", step is not None, item.step_id))
                            if step is None:
                                continue
                            rules.append(RuleResult("step.evidence_context", bool(step.evidence_ids) and set(step.evidence_ids) <= evidence.keys() and step.context_id in contexts, step.step_id))
                            control_context = controls.get(block.block_id)
                            rules.append(RuleResult("step.control_exit", step.control_exit == arm.exit_id if control_context and step.context_id == control_context.context_id else True, step.step_id))
                            rules.append(RuleResult("step.after_termination", step.context_id not in terminated or step.kind in {"cleanup", "call_return"}, step.step_id))
                            if step.kind in {"return", "raise", "throw", "panic"}:
                                terminated.add(step.context_id)
                            rules.append(RuleResult("step.dependencies", set(step.dependencies) <= previous, step.step_id))
                            previous.add(step.step_id)
                    outcomes.append((terminated, previous))
                if not outcomes or block.kind in {"loop", "opt"}:
                    return set(incoming_terminated), set(incoming_previous)
                return set.intersection(*(outcome[0] for outcome in outcomes)), set.intersection(*(outcome[1] for outcome in outcomes))
            visit(scope.sequence)
            rules.append(RuleResult("coverage.order", observed_order == order.keys(), scope.scope.entry_id))
            rules.append(RuleResult("coverage.steps", len(observed_steps) == len(set(observed_steps)) and set(observed_steps) == steps.keys(), scope.scope.entry_id))
            rules.append(RuleResult("coverage.controls", len(observed_controls) == len(set(observed_controls)) and set(observed_controls) == controls.keys(), scope.scope.entry_id))
            rules.append(RuleResult("coverage.exits", len(observed_exits) == len(set(observed_exits)) and set(observed_exits) == {e for c in scope.controls for e in c.exit_ids}, scope.scope.entry_id))
            for operation in scope.external:
                rules.append(RuleResult("operation.resolution", operation.resolution != "unknown", operation.operation_id))
                if operation.completion == "dispatched":
                    rules.append(RuleResult("operation.dispatch", operation.call_site_id in steps and steps[operation.call_site_id].kind == "dispatch", operation.operation_id))
            gaps.extend(scope.gaps)
        return ValidationReport(tuple(rules), tuple(gaps))

    def validate_submission(self, package, submission):
        expected = {task.task_id for task in package.tasks}
        results = [r.task_id for r in submission.results]
        receipts = [(r.task_id, r.attempt) for r in submission.receipts]
        successful = [r.task_id for r in submission.receipts if r.status == "success"]
        return ValidationReport((RuleResult("host.identity", submission.run_id == package.run_id and submission.package_hash == digest(package), "bound package identity"),
            RuleResult("host.package", package.protocol_version == SCHEMA_VERSION and package.scope_fingerprint == digest(package.tasks)
                       and package.requirement_hash == (digest(package.requirements) if package.requirements else ""), "frozen task and input hashes"),
            RuleResult("host.results", len(results) == len(set(results)) and set(results) == expected, "complete unique results"),
            RuleResult("host.receipts", len(receipts) == len(set(receipts)) and all(task in expected for task, _ in receipts)
                       and len(successful) == len(set(successful)) and set(successful) == expected, "unique attempts and exactly one successful receipt per task")))

    def validate_bundle(self, bundle, model, annotations, intent, renderer):
        rebuilt = renderer.build(model, annotations, intent, bundle.requirement_report)
        rules = [RuleResult("document.tree_and_order", digest(bundle) == digest(rebuilt), "tree, Mermaid, matrix and coverage reproduce from frozen facts")]
        semantic_problems = []
        try:
            from .semantic_baseline import build_semantic_baseline, semantic_problems_for_mermaid

            baseline = build_semantic_baseline(model, annotations, intent, bundle.requirement_report)
            if len(baseline["scenes"]) != len(bundle.scenes):
                semantic_problems.append("语义基线场景数与文档不一致")
            for scene, frozen in zip(bundle.scenes, baseline["scenes"]):
                if (scene.filename, scene.scope_id, scene.view) != (
                        frozen["filename"], frozen["scope_id"], frozen["view"]):
                    semantic_problems.append(f"语义基线场景绑定不一致：{scene.filename}")
                    continue
                semantic_problems.extend(
                    f"{scene.filename}: {problem}"
                    for problem in semantic_problems_for_mermaid(scene.mermaid, frozen))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            semantic_problems.append(f"语义基线无法建立或比较：{exc}")
        rules.append(RuleResult("document.semantic_baseline", not semantic_problems,
                                "；".join(semantic_problems) or
                                f"有序业务语义、步骤/分支身份、参与者、资源及激活覆盖与冻结模型一致（{baseline['digest']}）"))
        allowed_proposal = set()
        for requirement in bundle.requirement_report.requirements:
            allowed_proposal.add(requirement.requirement_id)
            allowed_proposal.update(requirement.segment_ids)
        proposal_boundary, proposal_resource = proposal_lifeline_report(annotations, allowed_proposal)
        boundary_problems, resource_problems = list(proposal_boundary), list(proposal_resource)
        for scope in model.scopes:
            scenes = [s for s in bundle.scenes if s.view == "implementation" and s.scope_id == scope.scope.entry_id]
            expected = {s.step_id for s in scope.steps} | {c.control_id for c in scope.controls} | {e for c in scope.controls for e in c.exit_ids} | {o.operation_id for o in scope.external}
            actual = {p.target_id for s in scenes for p in s.positions}
            rules.append(RuleResult("document.actual_positions", expected <= actual and bool(scenes), scope.scope.entry_id))
            scope_boundary, scope_resource = scope_lifeline_report(scope)
            boundary_problems.extend(scope_boundary)
            resource_problems.extend(scope_resource)
        rules.append(RuleResult("document.lifeline_boundary", not boundary_problems,
                                "；".join(boundary_problems) or "结构化边界声明覆盖所有生命线且均为允许的边界类别"))
        rules.append(RuleResult("document.message_resource", not resource_problems,
                                "；".join(resource_problems) or "资源型边界的消息均带具体资源、描述、动作与证据"))
        for scene in bundle.scenes:
            stack = []
            lines = scene.mermaid.splitlines()
            valid = lines[:3] == [lines[0], "sequenceDiagram", "autonumber"] and lines[0].startswith("%%{init:") and ";" not in scene.mermaid
            for line in lines[3:]:
                if line.startswith(("alt ", "opt ", "loop ", "par ")):
                    stack.append(line.split()[0])
                elif line == "end":
                    valid = valid and bool(stack)
                    if stack:
                        stack.pop()
                elif line.startswith("else "):
                    valid = valid and bool(stack) and stack[-1] == "alt"
                elif line.startswith("and "):
                    valid = valid and bool(stack) and stack[-1] == "par"
            rules.append(RuleResult("document.mermaid_structure", valid and not stack, scene.filename))
            rules.append(RuleResult("document.layout", all(value in scene.mermaid for value in (
                '"wrap": false', '"useMaxWidth": false', '"actorMargin": 260', '"diagramMarginX": 120',
                '"messageMargin": 80', '"noteMargin": 30', '"activationWidth": 14',
                '"messageAlign": "left"', '"mirrorActors": false')), scene.filename))
            rules.append(RuleResult("document.text_layout", not text_layout_errors(scene.mermaid), scene.filename))
            language_problems = mermaid_language_problems(scene.mermaid)
            rules.append(RuleResult("document.business_language", not language_problems,
                                    "；".join(language_problems) or "可见文字使用业务语言；完整 HTTP 方法与路径保留"))
            rules.append(RuleResult("document.activations", not validate_sequence(scene.mermaid), scene.filename))
        return ValidationReport(tuple(rules))

    def validate_sources(self, expected, actual, requirement_hash, requirements):
        return ValidationReport((RuleResult("sources.fingerprint", expected == actual, "raw source fingerprint"),
            RuleResult("sources.requirement", requirement_hash == (digest(requirements) if requirements else ""), "offline bound snapshot; no implicit network refresh")))
