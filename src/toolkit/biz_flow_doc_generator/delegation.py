"""结果相关委托的调用、目标和入口结果证据。"""
from __future__ import annotations

import ast
import re

from ..core.syntax import field, text, walk


_CALL_GAPS = {"CALL_CONTRACT_UNSUPPORTED", "CALL_BINDING_AMBIGUOUS", "CALLBACK_BINDING_UNRESOLVED",
              "CALLBACK_CONTRACT_UNSUPPORTED", "EXTERNAL_SYSTEM_UNRESOLVED"}


def _covers(outer, inner):
    return (outer.get("source_id", "project") == inner.get("source_id", "project")
            and outer["file"] == inner["file"] and outer["line"] <= inner["line"]
            and outer["end_line"] >= inner["end_line"])


def _same_proof(left, right):
    # 冻结主仓事实仍使用原有证明结构；分析层来源身份必须一致。
    return {"source_id": "project", **left} == {"source_id": "project", **right}


def _entry_outcomes(adapter, call, calls, proofs):
    """沿真实调用栈找入口出口；同一入口的互斥分支不能互相作证。"""
    top = call
    while (parent := top["details"].get("parent_context")) in calls:
        top = calls[parent]
    context = top["details"].get("parent_context")
    location = proofs.get(top["evidence_refs"][0])
    if not location:
        return [], False
    direct, later = [], []
    for outcome in adapter.value["outcomes"]:
        if outcome["context_id"] != context or not outcome["details"].get("observed_by_entry"):
            continue
        first, second = top.get("conditions", []), outcome.get("conditions", [])
        common = min(len(first), len(second))
        if first[:common] != second[:common]:
            continue
        ref = outcome["evidence_refs"][0]
        dest = proofs.get(ref)
        if dest and dest["file"] == location["file"]:
            if _covers(dest, location) and outcome["details"].get("expression"):
                direct.append(ref)
            elif dest["end_line"] >= location["line"]:
                later.append(ref)
    if not direct and not later:
        # 静态路径可能在子调用处提前截断，但包含调用的 return / throw 仍可在语法树中核实。
        node = adapter.call_nodes.get(top["evidence_refs"][0])
        while node is not None:
            if isinstance(node, (ast.Return, ast.Raise)) or getattr(node, "type", "") in {"return_statement", "throw_statement"}:
                direct.append(adapter.source(location["file"], node, location["declaration_id"]))
                break
            if isinstance(node, (ast.FunctionDef, ast.Lambda)) or getattr(node, "type", "") in {
                    "method_declaration", "function_declaration", "lambda_expression", "arrow_function"}:
                break
            node = adapter.parents.get(node) if isinstance(node, ast.AST) else node.parent
    return direct or later, bool(direct)


def _java_result_points(adapter, method):
    """纯转发钩子再沿已绑定的字段调用取证，保留真正返回不同结果的位置。"""
    methods = [method]
    statements = [n for n in method.body.named_children if not n.type.endswith("comment")]
    if len(statements) == 1 and statements[0].type == "return_statement":
        members = adapter.index.fields(method.owner)
        env = {name: adapter.type_name(t, declaring) for name, (t, _, declaring) in members.items()}
        env.update({name: adapter.type_name(t, method.owner) for name, t in method.parameters})
        for call in walk(statements[0]):
            if call.type != "method_invocation":
                continue
            receiver = text(field(call, "object"), method.owner.raw).removeprefix("this.")
            if receiver not in members or receiver not in env:
                continue
            owner = adapter.index.types.get(env[receiver])
            if owner is None:
                continue
            candidates = adapter.candidates(owner, text(field(call, "name"), method.owner.raw),
                                            field(call, "arguments").named_children, method, env)
            if len(candidates) == 1 and candidates[0].body:
                methods.append(candidates[0])
    refs = []
    for selected in methods:
        points = [n for n in walk(selected.body) if n.type in {"return_statement", "throw_statement"}]
        for point in points or [selected.body]:
            refs.append(adapter.source(selected.owner.file, point, selected.identity, selected.owner.raw))
    return sorted(set(refs))


def _java_targets(adapter, call, node, source, returned, behavior):
    """定位传入的已声明字段、方法引用或实现钩子。候选位置本身不证明执行。"""
    details = call["details"]
    index = adapter.index
    sender = index.types.get(details.get("sender_type"))
    if not sender or node is None or node.type != "method_invocation":
        return [], [], False
    raw = sender.raw
    members = index.fields(sender)
    args = field(node, "arguments").named_children
    targets, binding = [], []
    receiver = text(field(node, "object"), raw).removeprefix("this.")
    sources = list(zip(args, details.get("argument_types", [])))
    if returned and receiver in members:
        sources.append((field(node, "object"), details.get("receiver_type", "")))
    for arg, typ in sources:
        value = text(arg, raw).removeprefix("this.")
        target = index.types.get(typ)
        if arg.type == "lambda_expression":
            if body := field(arg, "body"):
                targets.append(adapter.source(sender.file, body, source["declaration_id"], raw))
            continue
        if arg.type == "method_reference":
            owner, _, method = value.partition("::")
            if owner == "this":
                target = sender
            elif owner in members:
                target = index.resolve_type(members[owner][0], members[owner][2])
                value = owner
            else:
                target = index.resolve_type(owner, sender)
            methods = index.methods(target, method) if target else []
        elif target and (value in members or arg.type == "object_creation_expression"):
            # 数据参数偶有普通访问器；只有显式覆写的实例方法才提示模板委托。
            methods = [m for m in target.methods if m.body and re.search(
                r"@(?:java\.lang\.)?Override\b", text(m.node, m.owner.raw).split("{", 1)[0])]
        else:
            continue
        if not methods:
            continue
        if value in members:
            _, decl, owner = members[value]
            binding.append(adapter.source(owner.file, decl, owner.name + "." + value, owner.raw))
        for method in methods:
            if method.body and method.body.named_children:
                ref = adapter.source(method.owner.file, method.node, method.identity, method.owner.raw)
                targets.append(ref)
                behavior[ref] = _java_result_points(adapter, method)
    return targets, binding, receiver in members


def _python_targets(adapter, node, file, declaration, behavior):
    targets = []
    if not isinstance(node, ast.Call):
        return targets, False
    enclosing = adapter.definitions.get(tuple(declaration.split(":")))
    shadow = set()
    if enclosing:
        shadow = {n.arg for n in ast.walk(enclosing) if isinstance(n, ast.arg)} | {
            n.id for n in ast.walk(enclosing) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for arg in [*node.args, *(kw.value for kw in node.keywords)]:
        if isinstance(arg, ast.Lambda):
            targets.append(adapter.source(file, arg.body, declaration))
            continue
        if isinstance(arg, ast.Name) and arg.id not in shadow:
            key = file, "", arg.id
        elif isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) and arg.value.id == "self":
            key = file, declaration.split(":")[1], arg.attr
        else:
            continue
        if key in adapter.definitions:
            body = adapter.definitions[key]
            ref = adapter.source(file, body, ":".join(key))
            targets.append(ref)
            behavior[ref] = [adapter.source(file, n, ":".join(key)) for n in ast.walk(body)
                             if isinstance(n, (ast.Return, ast.Raise))]
    # 带下标的动态分派没有唯一声明。普通字符串/集合操作不推断为外部交接。
    return targets, isinstance(node.func, (ast.Name, ast.Subscript)) or (
        isinstance(node.func, ast.Attribute) and ast.unparse(node.func.value).split(".")[0] in adapter.shadowed[file])


def freeze_delegations(adapter):
    """将适配器可核实的位置冻结为索引，不把候选实现伪装成已执行事实。"""
    facts = adapter.value
    calls = {c["context_id"]: c for c in facts["calls"]}
    proofs = {p["evidence_id"]: p for p in facts["sources"]}
    for gap in facts["gaps"]:
        call = calls.get(gap["target_id"])
        if not call or gap["code"] not in _CALL_GAPS:
            continue
        details = call["details"]
        ref = call["evidence_refs"][0]
        source = proofs[ref]
        node = adapter.call_nodes.get(ref)
        outcomes, returned = _entry_outcomes(adapter, call, calls, proofs)
        targets, binding, collaborator = [], [], False
        behavior = {}
        if source["file"].endswith(".java"):
            targets, binding, collaborator = _java_targets(adapter, call, node, source, returned, behavior)
        elif source["file"].endswith(".py"):
            targets, collaborator = _python_targets(adapter, node, source["file"], source["declaration_id"], behavior)
        elif hasattr(adapter, "declarations"):
            args = field(node, "arguments")
            for candidate, owner, name in adapter.declarations:
                if owner == adapter.entry.file and args and any(a.type == "identifier" and text(a, adapter.raw) == name
                                                               for a in args.named_children):
                    targets.append(adapter.source(adapter.entry.file, candidate, adapter.entry.file + ":" + owner + "." + name))
            collaborator = bool(details.get("receiver_type"))
        ambiguous = (len(gap["candidates"]) > 1 or
                     gap["code"] in {"CALL_BINDING_AMBIGUOUS", "CALLBACK_BINDING_UNRESOLVED"}
                     or isinstance(node, ast.Call) and isinstance(node.func, ast.Subscript))
        callback = gap["code"] == "CALLBACK_CONTRACT_UNSUPPORTED"
        if node is not None and not isinstance(node, ast.AST) and (args := field(node, "arguments")):
            callback = callback or any(a.type in {"method_reference", "lambda_expression", "arrow_function",
                                                  "func_literal", "function_expression"} for a in args.named_children)
        if not (targets or ambiguous or callback or (returned and collaborator) or gap["code"] == "EXTERNAL_SYSTEM_UNRESOLVED"):
            continue
        contract = []
        if source["file"].endswith(".java") and details.get("target"):
            owner = adapter.index.types.get(details.get("target_owner"))
            contract = [adapter.source(m.owner.file, m.node, m.identity, m.owner.raw) for m in owner.methods
                        if m.identity == details["target"] and m.body is None] if owner else []
        details["delegation"] = {"target_refs": sorted(set(targets)), "binding_refs": [ref, *sorted(set(binding))],
                                 "outcome_refs": sorted(set(outcomes)), "ambiguous": ambiguous,
                                 "behavior_refs": behavior, "contract_refs": contract, "callback": callback}


def _matches_role(submitted, required, *, all_required=False):
    # 冻结委托可能没有入口可观察结果（例如 void 入口中的 Optional 回调）：
    # 没有期望证据时视为无需覆盖，而不是误判为未覆盖。
    if not required:
        return True
    matches = [any(_covers(proof, point) and proof["declaration_id"] == point["declaration_id"]
                   for proof in submitted) for point in required]
    return all(matches) if all_required else any(matches)


def _external_contract(fragments, call, binding, targets, declarations):
    """外部契约必须是独立的接口/配置，并且可回连到此接收者或调用。"""
    detail = call["details"]
    owner = (detail.get("receiver_type") or detail.get("target_owner") or "").split(".")[-1]
    method = detail.get("method") or ""
    for proof in targets:
        if any(_covers(proof, b) or _covers(b, proof) for b in binding):
            continue
        if fragments is None:
            return True
        contract = fragments.get(proof["evidence_id"], "")
        # 声明必须由提交片段自身证明，declaration_id 是定位信息，不能自证内容。
        names_method = bool(method and re.search(r"\b" + re.escape(method) + r"\s*\(", contract))
        names_owner = bool(owner and re.search(r"\b" + re.escape(owner) + r"\b", contract))
        if ((names_method and any(_covers(proof, decl) for decl in declarations))
                or names_owner and re.search(r"(?:\w+://|\b(?:endpoint|url|base_url)\b)", contract, re.I)):
            return True
    return False


def _binding_selects(call, bindings, targets, fragments):
    """适配器缺少连边时，要求独立绑定片段引用本次的调用符号和被选声明。"""
    names = [call["details"].get("method"), *call["details"].get("arguments", [])]
    for target in targets:
        identity = re.split(r"[.:#]", target["declaration_id"].split("(")[0])[-1]
        if not identity:
            continue
        symbol = r"\b" + re.escape(identity) + r"\b"
        if fragments is not None and not re.search(symbol + r"\s*\(", fragments[target["evidence_id"]]):
            continue
        for b in bindings:
            if _covers(b, target) or _covers(target, b):
                continue
            if fragments is None:
                return True
            code = fragments[b["evidence_id"]]
            if re.search(symbol, code) and any(n and n != identity and re.search(
                    r"\b" + re.escape(n) + r"\b", code) for n in names):
                return True
    return False


def _declaration_identity(proof):
    """取声明身份的最后一个名称段；不假设语言、类型或命名约定。"""
    return re.split(r"[.:#]", str(proof.get("declaration_id") or "").split("(")[0])[-1].strip()


def _agent_declaration_binding(call, frozen_bindings, bindings, targets, fragments):
    """静态事实没有目标时，由 Agent 证明实际本地声明。

    静态适配器只能给到调用位置；框架分派、闭包或重载可能无法冻结目标。
    这里只要求：Agent 选中的目标声明身份出现在其自身源码片段中，且绑定证据
    覆盖冻结调用位置或直接引用该声明。规则与语言、框架和命名约定无关。
    """
    method = str((call.get("details") or {}).get("method") or "")
    covered = []
    for target in targets:
        identity = _declaration_identity(target)
        if not identity or identity == method:
            continue
        if fragments is None or identity in fragments.get(target["evidence_id"], ""):
            covered.append(identity)
    if not covered:
        return False
    for binding in bindings:
        if any(_covers(binding, frozen) for frozen in frozen_bindings):
            return True
        if fragments is None:
            continue
        code = fragments.get(binding["evidence_id"], "")
        if any(identity in code for identity in covered):
            return True
        if method and re.search(r"\b" + re.escape(method) + r"\b", code):
            return True
    return False


def delegation_errors(flow, facts, *, fragments=None):
    """校验每个 finding 的三种证据；fragments 只接受已验哈希的固定提交内容。"""
    from .evidence import gap_group_key
    calls = {c["context_id"]: c for c in facts.get("calls", [])}
    frozen = {p["evidence_id"]: p for p in facts.get("sources", [])}
    proofs = {p["evidence_id"]: p for p in flow.get("sources", [])}
    gaps = {g["finding_id"]: g for g in facts.get("gaps", [])}
    errors = []
    for assessment in flow.get("gap_assessments", []):
        members = [gaps[i] for i in assessment["finding_ids"] if i in gaps]
        keys = {gap_group_key(g, facts) for g in members}
        for gap in members:
            call = calls.get(gap["target_id"])
            expected = call["details"].get("delegation") if call and gap["code"] in _CALL_GAPS else None
            relation = assessment.get("delegation")
            prefix = f"BUSINESS_DELEGATION_INVALID: {facts['entry_id']} {gap['finding_id']} "
            if assessment["conclusion"] == "unresolved":
                if expected:
                    errors.append(prefix + "委托目标或结果尚未查明")
                continue
            if not expected and not relation:
                continue
            if not expected or len(keys) > 1:
                errors.append(prefix + "按同一调用目标、实参和上下文拆分证据组")
                continue
            if expected["ambiguous"]:
                # 静态事实只能给出候选集合；由 Agent 用固定提交源码证明实际选中的实现。
                # 该规则与语言无关：候选、绑定、目标和入口结果都由源码证据核对。
                if not relation:
                    errors.append(prefix + "缺少 delegation 的绑定、目标和入口结果证据")
                    continue
                if relation["kind"] != "local":
                    errors.append(prefix + "候选实现未唯一绑定，须补充可重建的选择证据或标记 unresolved")
                    continue
                roles = {k: [proofs[r] for r in relation[k] if r in proofs]
                         for k in ("binding_refs", "target_refs", "outcome_refs")}
                if any(len(roles[k]) != len(relation[k]) or any(
                        r in frozen and not _same_proof(proofs[r], frozen[r]) or fragments is not None and r not in fragments
                        for r in relation[k]) for k in roles):
                    errors.append(prefix + "委托角色引用必须来自本入口校验过的 business_flow.sources")
                    continue
                bindings = [frozen[r] for r in expected["binding_refs"]]
                if not _matches_role(roles["binding_refs"], bindings, all_required=True):
                    errors.append(prefix + "binding_refs 未覆盖委托调用或处理对象的声明")
                wanted = [frozen[r] for r in expected["outcome_refs"]]
                if not _matches_role(roles["outcome_refs"], wanted):
                    errors.append(prefix + "outcome_refs 未覆盖该调用路径的入口可观察结果")
                candidates = {str(candidate) for candidate in gap.get("candidates") or []}
                selected = [proof for proof in roles["target_refs"]
                            if str(proof["declaration_id"]) in candidates]
                if not selected:
                    errors.append(prefix + "target_refs 未在冻结候选集合内证明所选实现")
                elif assessment["conclusion"] != "resolved":
                    errors.append(prefix + "候选实现须用 resolved 解释所选实现")
                continue
            if not relation:
                errors.append(prefix + "缺少 delegation 的绑定、目标和入口结果证据")
                continue
            roles = {k: [proofs[r] for r in relation[k] if r in proofs]
                     for k in ("binding_refs", "target_refs", "outcome_refs")}
            if any(len(roles[k]) != len(relation[k]) or any(
                    r in frozen and not _same_proof(proofs[r], frozen[r]) or fragments is not None and r not in fragments
                    for r in relation[k]) for k in roles):
                errors.append(prefix + "委托角色引用必须来自本入口校验过的 business_flow.sources")
                continue
            bindings = [frozen[r] for r in expected["binding_refs"]]
            if not _matches_role(roles["binding_refs"], bindings, all_required=True):
                errors.append(prefix + "binding_refs 未覆盖委托调用或处理对象的声明")
            wanted = [frozen[r] for r in expected["outcome_refs"]]
            if not _matches_role(roles["outcome_refs"], wanted):
                errors.append(prefix + "outcome_refs 未覆盖该调用路径的入口可观察结果")
            extra_bindings = [p for p in roles["binding_refs"] if not any(_covers(p, b) for b in bindings)]
            targets = [frozen[r] for r in expected["target_refs"]]
            submitted = roles["target_refs"]
            if relation["kind"] == "external":
                if targets or expected["callback"]:
                    errors.append(prefix + "调用传入处理器或回调，须用 resolved 解释实际实现")
                elif not _external_contract(fragments, call, bindings[:1], submitted,
                                            [frozen[r] for r in expected["contract_refs"]]):
                    errors.append(prefix + "target_refs 未证明与调用目标对应的外部接口或配置契约")
                continue
            if assessment["conclusion"] != "resolved":
                errors.append(prefix + "本地后续行为须使用 resolved 并解释实现")
            if targets:
                selected = []
                for t in targets:
                    points = expected["behavior_refs"].get(t["evidence_id"]) or [t["evidence_id"]]
                    if _matches_role(submitted, [frozen[r] for r in points], all_required=True) and any(
                            _covers(t, p) and t["declaration_id"] == p["declaration_id"] for p in submitted):
                        selected.append(t)
                if not selected:
                    errors.append(prefix + "target_refs 未覆盖绑定实现及其可核实的结果位置")
                elif len(selected) < len(targets) and not _binding_selects(call, extra_bindings, submitted, fragments):
                    errors.append(prefix + "多个本地钩子须证明所选实现的绑定位置")
            elif not _binding_selects(call, extra_bindings, submitted, fragments) and not _agent_declaration_binding(
                    call, bindings, roles["binding_refs"], submitted, fragments):
                errors.append(prefix + "须用独立绑定源码连接当前委托和实际本地声明")
    return errors
