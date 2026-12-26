"""One frozen sequence tree produces Mermaid, Markdown and the coverage matrix."""
from pathlib import Path
import shutil
import subprocess

from .models import DiagramPosition, DocumentBundle, FlowStep, RenderReport, SceneDocument, SequenceArm, SequenceBlock, SequenceStep
from .repository import digest, stable_id
from ..core.sequence import (Activations, SEQUENCE_LAYOUT, TECHNICAL_ROLES, participant_declaration,
                             wrap_label)


def mermaid_text(value):
    return str(value).replace("\r", " ").replace("\n", " ").replace(";", "；").replace('"', "＂").replace("<", "＜").replace(">", "＞").replace("&", "＆")

def _wrap(value, width=28):
    """共享折行：长文本换行，短文本保持原样。"""
    return wrap_label(value, width)


def _displayed_step_ids(tree):
    """按图中自上而下的顺序列出消息步骤，包含控制分支内的步骤。"""
    for arm in tree.arms:
        for item in arm.items:
            if isinstance(item, SequenceBlock):
                yield from _displayed_step_ids(item)
            else:
                yield item.step_id


def _ordered_participants(tree, steps, names, entry=None):
    """生命线从左到右：入口最左，其余按消息首次出现的顺序。

    未进入任何消息的声明没有可证明的位置，不能再用名称字母序充当业务顺序；
    调用方须在冻结模型里提供首次访问或明确位置依据。
    """
    names = set(names)
    displayed = tuple(_displayed_step_ids(tree))
    if not entry and displayed:
        first = steps[displayed[0]]
        entry = first.receiver if first.kind == "call_return" else first.sender
    ordered = [entry] if entry in names else []
    for step_id in displayed:
        step = steps[step_id]
        endpoints = (step.receiver, step.sender) if step.kind == "call_return" else (step.sender, step.receiver)
        for name in endpoints:
            if name in names and name not in ordered:
                ordered.append(name)
    unresolved = sorted(names - set(ordered))
    if unresolved:
        raise ValueError("PARTICIPANT_ORDER_UNRESOLVED: " + ", ".join(unresolved)
                         + "；缺少首次访问或明确位置依据")
    return ordered


class SequenceRenderer:
    def _diagram(self, tree, steps, labels, filename, view, block_evidence, root_name=None, boundaries=()):
        roles = {}
        declared = {item.alias: item for item in boundaries}
        for step in steps.values():
            for name, role in ((step.sender, step.sender_role), (step.receiver, step.receiver_role)):
                if name in declared:
                    role = declared[name].role
                if name in roles and roles[name] != role:
                    if {roles[name], role} <= {"external", "service"} and name not in declared:
                        role = "service"  # The source declaration refines a dependency boundary.
                    else:
                        raise ValueError(f"PARTICIPANT_ROLE_CONFLICT: {name}")
                roles[name] = role
        for name, item in declared.items():
            if name in roles and roles[name] != item.role:
                raise ValueError(f"PARTICIPANT_ROLE_CONFLICT: {name}")
            roles.setdefault(name, item.role)
        entry_name = root_name
        if root_name:
            roles[root_name] = declared[root_name].role if root_name in declared else "service"
        names = _ordered_participants(tree, steps, roles, entry_name)
        root_name = root_name or next((step.sender for step in steps.values() if roles[step.sender] in TECHNICAL_ROLES), None)
        root_name = root_name or next((name for name in names if roles[name] in TECHNICAL_ROLES), None)
        root_name = root_name or (names[0] if names else None)
        if not root_name:
            raise ValueError("TECHNICAL_PARTICIPANT_REQUIRED")
        participants = {name: f"P{index}" for index, name in enumerate(names)}
        lines = [SEQUENCE_LAYOUT, "sequenceDiagram", "autonumber"]
        lines += [participant_declaration(alias, _wrap(mermaid_text(labels.get(name, name))), roles[name])
                  for name, alias in participants.items()]
        activations = Activations(lines, set(participants.values()))
        root = participants[root_name]
        # 所有声明参与者（含 actor）都必须有激活块。调用方/外部 actor
        # 从第一条消息前保持激活，直到最后一条返回后关闭，覆盖首尾消息端点。
        actor_keys = []
        for name in names:
            if roles[name] not in TECHNICAL_ROLES:
                key = f"actor:{participants[name]}"
                activations.open(key, participants[name])
                actor_keys.append(key)
        # 根处理方从首条消息之前开始保持激活，直到全部结果返回后关闭。
        if roles[root_name] in TECHNICAL_ROLES:
            activations.open("root", root)
        positions = []
        paired = {dependency for step in steps.values() if step.kind == "call_return" for dependency in step.dependencies}

        def items(values, path):
            if not values:
                lines.append(f"Note over {root}: 此条件内无业务动作")
            for index, item in enumerate(values):
                location = path + f"/{index}"
                if isinstance(item, SequenceBlock):
                    visit(item, location)
                    continue
                step = steps[item.step_id]
                arrow = "-->>" if step.kind in {"call_return", "return", "await", "wait"} else "-)" if step.kind == "dispatch" else "->>"
                caption = _wrap(mermaid_text(labels.get(step.step_id, step.label)))
                if view == "proposal":
                    caption = _wrap("[需求方案] " + caption)
                sender, receiver = (step.receiver, step.sender) if step.kind == "call_return" else (step.sender, step.receiver)
                sender_alias, receiver_alias = participants[sender], participants[receiver]
                if sender_alias not in activations.active.values():
                    activations.open(f"sender:{step.step_id}", sender_alias)
                lines.append(f"{participants[sender]}{arrow}{participants[receiver]}: {caption}")
                if step.kind == "call_return":
                    for dependency in step.dependencies:
                        activations.close(dependency)
                elif arrow != "-->>":
                    root_already_active = receiver_alias == root and "root" in activations.active
                    if (step.kind == "call" and not root_already_active) or receiver_alias not in activations.active.values():
                        activations.open(step.step_id, receiver_alias)
                        if step.kind == "dispatch" or step.kind == "call" and step.step_id not in paired:
                            activations.boundary(set(activations.active) - {step.step_id} | {"root", *actor_keys})
                elif receiver_alias not in activations.active.values():
                    activations.open(f"receiver:{step.step_id}", receiver_alias)
                positions.append(DiagramPosition(step.step_id, filename, location, step.evidence_ids))

        def arm_position(block, arm, location):
            if arm.exit_id:
                positions.append(DiagramPosition(arm.exit_id, filename, location, block_evidence.get(block.block_id, ())))

        def arm(block, value, location):
            retained = set(activations.active)
            arm_position(block, value, location)
            items(value.items, location)
            activations.boundary(retained)

        def visit(block, path):
            if block.kind == "sequence":
                for index, value in enumerate(block.arms):
                    items(value.items, path + f"/arm:{index}")
                return
            positions.append(DiagramPosition(block.block_id, filename, path, block_evidence.get(block.block_id, ())))
            if block.kind == "loop":
                lines.append("loop " + _wrap(mermaid_text(labels.get(block.block_id, block.label))))
                arm(block, block.arms[0], path + "/iteration")
                lines.append("end")
                for index, value in enumerate(block.arms[1:]):
                    caption = labels.get(value.exit_id, value.label or block.label)
                    lines.append(("alt " if index == 0 else "else ") + _wrap(mermaid_text(caption)))
                    arm(block, value, path + f"/exit:{index}")
                if len(block.arms) > 1:
                    lines.append("end")
                return
            for index, value in enumerate(block.arms):
                directive = block.kind if index == 0 else "and" if block.kind == "par" else "else"
                caption = labels.get(value.exit_id, value.label or labels.get(block.block_id, block.label))
                lines.append(directive + " " + _wrap(mermaid_text(caption)))
                arm(block, value, path + f"/arm:{index}")
            lines.append("end")

        visit(tree, "root")
        activations.boundary({"root", *actor_keys})
        if "root" in activations.active:
            activations.close("root")
        for key in reversed(actor_keys):
            activations.close(key)
        return "\n".join(lines) + "\n", tuple(positions)

    def build(self, model, annotations, intent, requirement_report):
        labels = {item.target_id: item.label for item in annotations.labels}
        scenes, rows = [], []
        for index, scope in enumerate(model.scopes, 1):
            steps = {step.step_id: step for step in scope.steps}
            block_evidence = {c.control_id: c.evidence_ids for c in scope.controls}
            filename = f"{index:02d}-{scope.scope.entry_id}-implementation.md"
            participant_labels = {symbol.qualified_name: labels[symbol.symbol_id]
                                  for symbol in scope.symbols if symbol.symbol_id in labels}
            mermaid, positions = self._diagram(scope.sequence, steps, {**labels, **participant_labels}, filename,
                                               "implementation", block_evidence,
                                               root_name=scope.scope.symbol.qualified_name, boundaries=scope.boundaries)
            by_step = {position.target_id: position for position in positions}
            positions += tuple(DiagramPosition(operation.operation_id, filename, by_step[operation.call_site_id].tree_path,
                                              operation.evidence_ids) for operation in scope.external
                               if operation.call_site_id in by_step)
            names = _ordered_participants(scope.sequence, steps,
                                          {step.receiver for step in scope.steps} | {step.sender for step in scope.steps}
                                          | {scope.scope.symbol.qualified_name}, scope.scope.symbol.qualified_name)
            markdown = f"# {scope.scope.symbol.qualified_name}\n\n目的：呈现选定范围的当前静态实现。\n\n参与方：{'、'.join(names) or '所选函数'}。\n\n关键流程：按代码控制出口、调用上下文和已观察等待关系展示；依赖内部不展开。\n\n```mermaid\n{mermaid}```\n\n完整覆盖仅指选定静态范围内已发现的相关控制点及出口，不证明所有输入、循环次数或并发交错。\n"
            scenes.append(SceneDocument(filename, scope.scope.entry_id, "implementation", scope.sequence, mermaid, markdown, positions))
            rows += [f"| `{p.target_id}` | {filename} | `{p.tree_path}` | {', '.join(p.evidence_ids)} |" for p in positions]
        if intent in {"proposal", "description"} and (annotations.proposed_steps or annotations.proposed_controls):
            steps, seq = {}, []
            by_requirement = {r.requirement_id: r for r in requirement_report.requirements}
            for proposed in annotations.proposed_steps:
                evidence = tuple(proposed.source_ids) or tuple(segment for rid in proposed.requirement_ids if rid in by_requirement for segment in by_requirement[rid].segment_ids)
                step = FlowStep(proposed.step_id, "requirement-plan", proposed.kind, proposed.sender, proposed.receiver,
                                proposed.label + " [" + ", ".join(proposed.requirement_ids) + "]", "", evidence,
                                sender_role=proposed.sender_role, receiver_role=proposed.receiver_role,
                                sender_resource=proposed.sender_resource, receiver_resource=proposed.receiver_resource)
                steps[step.step_id] = step
                seq.append(SequenceStep(step.step_id))
            tree = annotations.proposed_sequence or SequenceBlock(stable_id("B", "proposal", tuple(steps)), "sequence", "拟议流程", (SequenceArm("", "", tuple(seq)),))
            filename = "proposal.md"
            control_evidence = {c.control_id: tuple(segment for rid in c.requirement_ids for segment in by_requirement[rid].segment_ids) for c in annotations.proposed_controls}
            mermaid, positions = self._diagram(tree, steps, {}, filename, "proposal", control_evidence,
                                               boundaries=annotations.proposed_boundaries)
            names = _ordered_participants(tree, steps, {s.sender for s in steps.values()} | {s.receiver for s in steps.values()})
            markdown = "# 需求流程方案\n\n目的：表达有来源依据的目标流程；待实现内容不作为源码事实。\n\n参与方：" + "、".join(names) + "。\n\n关键流程：每个步骤标明 R-ID，与当前实现分别验收。\n\n```mermaid\n" + mermaid + "```\n\n"
            for r in requirement_report.requirements:
                markdown += f"- `{r.requirement_id}`：{r.text}；状态：{r.status}；实现评估：{r.implementation_assessment}；差异：{r.difference}\n"
            scenes.append(SceneDocument(filename, "requirement-plan", "proposal", tree, mermaid, markdown, positions))
            rows += [f"| `{p.target_id}` | {filename} | `{p.tree_path}` | {', '.join(p.evidence_ids)} |" for p in positions]
        matrix = "# 图与证据覆盖矩阵\n\n| 目标 | 场景 | 树位置 | 证据 |\n| --- | --- | --- | --- |\n" + "\n".join(rows) + "\n"
        matrix += "\n## 需求映射\n\n| R-ID | 状态 | 实现评估 | 目标 | 来源区段 |\n| --- | --- | --- | --- | --- |\n"
        links = {link.requirement_id: link.target_ids for link in requirement_report.links}
        for r in requirement_report.requirements:
            matrix += f"| {r.requirement_id} | {r.status} | {r.implementation_assessment} | {', '.join(links.get(r.requirement_id, ()))} | {', '.join(r.segment_ids)} |\n"
        gaps = [g for s in model.scopes for g in s.gaps]
        overview = f"# 时序图覆盖报告\n\n代码作用域：{len(model.scopes)}。需求来源区段：{requirement_report.processed_segments}/{requirement_report.candidate_segments}。\n\n实现一致性：{requirement_report.implementation_consistency}。解析缺口：{len(gaps)}（独立于图覆盖率）。\n\n宿主证据为 host_attested，CLI 不证明代理真实运行或业务解释绝对正确。\n"
        return DocumentBundle(tuple(scenes), matrix, overview, requirement_report)

    def render(self, bundle, renderer, directory):
        executable = shutil.which(renderer) if renderer else None
        hashes = tuple(digest(scene.mermaid) for scene in bundle.scenes)
        if not executable:
            return RenderReport("not_run", "", "", hashes, ("mmdc unavailable; local structural validation only",))
        executable = str(Path(executable).resolve())
        directory.mkdir(parents=True, exist_ok=True)
        try:
            version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=60, check=True).stdout.strip()
            for index, scene in enumerate(bundle.scenes):
                source, output = directory / f"scene-{index}.mmd", directory / f"scene-{index}.svg"
                source.write_text(scene.mermaid, encoding="utf-8")
                subprocess.run([executable, "-i", str(source), "-o", str(output)], capture_output=True, text=True, timeout=180, check=True)
                if not output.is_file() or not output.stat().st_size:
                    raise ValueError("renderer did not produce an image")
            return RenderReport("passed", executable, version, hashes, ())
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return RenderReport("failed", executable, "", hashes, (str(exc),))
