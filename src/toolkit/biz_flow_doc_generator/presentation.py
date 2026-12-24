"""业务图的阅读指标与分层覆盖；拆分边界由 Agent 决定。"""
import re
import math


_MESSAGE = re.compile(r"(\w+)\s*(?:-->>|->>|-->|->|--\)|-\))[+-]?\s*(\w+)\s*:\s*(.*)")


def reading_diagram(diagram):
    """标记阅读层图，让真实渲染校验应用尺寸预算。"""
    return diagram.strip().replace("autonumber", "autonumber\n%% devflow:readable", 1)


def validate_reading_geometry(svg):
    """允许放大阅读图，避免用缩小字体压缩复杂业务流程。"""
    try:
        _, _, width, height = map(float, svg.attrib["viewBox"].split())
    except (KeyError, ValueError):
        return ["READABILITY_GEOMETRY_MISSING: renderer must provide a finite viewBox"]
    if not all(math.isfinite(value) and value > 0 for value in (width, height)):
        return ["READABILITY_GEOMETRY_MISSING: renderer must provide a finite positive viewBox"]
    return []


def diagram_metrics(diagram):
    """统计可见结构，忽略证据注释、激活和返回的实现细节。"""
    participants = messages = branches = depth = maximum = 0
    for line in map(str.strip, diagram.splitlines()):
        if line.startswith(("participant ", "actor ")):
            participants += 1
        elif re.match(r"\w+\s*(?:-->>|->>|-->|->|--\)|-\))", line):
            messages += 1
        elif line.startswith(("alt ", "opt ", "loop ", "par ")):
            branches += 1
            depth += 1
            maximum = max(maximum, depth)
        elif line.startswith(("else ", "and ")):
            branches += 1
        elif line == "end":
            depth -= 1
    return {"participants": participants, "messages": messages,
            "branches": branches, "max_branch_depth": maximum,
            "score": participants + messages + branches + 2 * maximum}


def diagram_refs(diagram):
    return {ref.strip() for value in re.findall(r"(?m)^\s*%%\s*evidence:\s*(.+)$", diagram)
            for ref in value.split(",")}


def _diagram_aliases(diagram):
    """解析 Mermaid 图中的生命线声明和消息端点。"""
    declared, endpoints = set(), set()
    for line in diagram.splitlines():
        line = line.strip()
        declaration = re.match(r"(?:participant|actor)\s+(\w+)\s+as\s+", line)
        if declaration:
            declared.add(declaration[1])
            continue
        if message := _MESSAGE.fullmatch(line):
            endpoints.update((message[1], message[2]))
    return declared, endpoints


def _longest_branch_messages(diagram):
    """统计每个控制分支中的消息数，避免短直线流程被机械拆分。"""
    maximum, stack = 0, []
    for line in map(str.strip, str(diagram).splitlines()):
        if re.match(r"(?:alt|opt|loop|par)\s+", line):
            stack.append([0])
        elif re.match(r"(?:else|and)\s*", line):
            if stack:
                maximum = max(maximum, stack[-1][0])
                stack[-1][0] = 0
        elif line == "end":
            if stack:
                maximum = max(maximum, stack[-1][0])
                stack.pop()
        elif _MESSAGE.fullmatch(line):
            for branch in stack:
                branch[0] += 1
    return maximum


def validate_presentation(flow):
    """检查展示复杂度、引用及原始业务矩阵的完整分配。"""
    presentation = flow.get("presentation")
    if not presentation:
        return []
    errors = []
    original = diagram_metrics(flow["diagram"])
    if any(presentation["complexity"][key] != value for key, value in original.items()):
        errors.append("PRESENTATION_COMPLEXITY_MISMATCH")
    children = presentation["subflows"]
    ids = [child["id"] for child in children]
    if len(ids) != len(set(ids)):
        errors.append("PRESENTATION_SUBFLOW_ID_DUPLICATE")
    if (presentation["decision"] == "split") != bool(children) or children and len(children) < 2:
        errors.append("PRESENTATION_SPLIT_INVALID")
    if presentation["decision"] == "split" and flow.get("lifelines") and _longest_branch_messages(flow["diagram"]) < 4:
        # 无控制块时按连续业务消息判断；两消息入口仍保持单图。
        has_control = any(re.match(r"\s*(?:alt|opt|loop|par)\s+", line)
                          for line in str(flow["diagram"]).splitlines())
        if has_control or diagram_metrics(flow["diagram"])["messages"] < 3:
            errors.append("PRESENTATION_SPLIT_WITHOUT_LONG_BRANCH")
    sections = [presentation["overview"], *children]
    section_aliases = [_diagram_aliases(section["diagram"]) for section in sections]
    mandatory = [(str(item.get("alias") or ""), str(item.get("kind") or ""))
                 for item in flow.get("lifelines") or []
                 if str(item.get("kind") or "") in {"middleware", "storage", "database", "external", "executor"}]
    for alias, kind in mandatory:
        if not alias:
            continue
        has_declared = any(alias in declared for declared, _ in section_aliases)
        has_interaction = any(alias in declared and alias in endpoints
                              for declared, endpoints in section_aliases)
        if not has_declared:
            errors.append(f"PRESENTATION_MANDATORY_LIFELINE_MISSING: {kind}:{alias}")
        elif not has_interaction:
            errors.append(f"PRESENTATION_MANDATORY_LIFELINE_UNUSED: {kind}:{alias}")
    known = {source["evidence_id"] for source in flow["sources"]}
    owners, visible_refs = {}, set()
    overview_rows = {}

    def row_text(row):
        return tuple(re.sub(r"\s+", "", str(row.get(key) or "").replace("<br/>", ""))
                     for key in ("condition", "behavior", "result"))

    for section in sections:
        name = section.get("id", "overview")
        metrics = diagram_metrics(section["diagram"])
        if metrics["participants"] > 10 or metrics["messages"] > 30 or metrics["max_branch_depth"] > 2:
            errors.append("PRESENTATION_DIAGRAM_TOO_COMPLEX")
        refs = diagram_refs(section["diagram"]) | set(section.get("evidence_refs", []))
        for number, row in enumerate(section["matrix"], 1):
            location = f"{name}:matrix[{number}]"
            refs.update(row["evidence_refs"])
            if not row.get("covers"):
                errors.append(f"PRESENTATION_ROW_COVERAGE_MISSING: {location}")
            for index in row.get("covers", []):
                if not 0 <= index < len(flow["matrix"]):
                    errors.append(f"PRESENTATION_COVERAGE_OUT_OF_RANGE: {index}: {location}")
                    continue
                if index in owners:
                    errors.append(f"PRESENTATION_MATRIX_COVERAGE_DUPLICATE: {index}: {owners[index]} -> {location}")
                else:
                    owners[index] = location
                original_row = flow["matrix"][index]
                if not set(original_row["evidence_refs"]) <= set(row["evidence_refs"]):
                    errors.append(f"PRESENTATION_ROW_EVIDENCE_LOST: {index}: {location}")
                if original_row["visibility"] == "technical" and row["visibility"] == "business":
                    errors.append(f"PRESENTATION_TECHNICAL_ROW_VISIBLE: {index}: {location}")
            # 导航消息不豁免业务详情的重复；技术行不进入阅读表格。
            if row["visibility"] == "business":
                text = row_text(row)
                if section is presentation["overview"]:
                    overview_rows[text] = location
                elif text in overview_rows:
                    errors.append(f"PRESENTATION_PARENT_DUPLICATES_SUBFLOW_ROWS: {overview_rows[text]} -> {location}")
        if not refs <= known:
            errors.append("ANALYSIS_REFERENCE_OUT_OF_SCOPE")
        visible_refs.update(refs)
    missing = sorted(set(range(len(flow["matrix"]))) - owners.keys())
    if missing:
        errors.append(f"PRESENTATION_MATRIX_COVERAGE_INCOMPLETE: {missing}")
    if not diagram_refs(flow["diagram"]) <= visible_refs:
        errors.append("PRESENTATION_DIAGRAM_EVIDENCE_LOST")
    stages = re.findall(r"(?m)^\s*%%\s*subflow:([a-z][a-z0-9-]*)\s*$", presentation["overview"]["diagram"])
    if sorted(stages) != sorted(ids):
        errors.append("PRESENTATION_OVERVIEW_STAGE_MISMATCH")
    # 机器导航注释不够，读者必须在总览中看到进入/完成子流程的可见关联。
    overview_lines = presentation["overview"]["diagram"].splitlines()
    for child in children:
        marker = f"%% subflow:{child['id']}"
        try:
            index = next(i for i, line in enumerate(overview_lines) if line.strip() == marker)
        except StopIteration:
            continue
        visible = next((line.strip() for line in overview_lines[index + 1:]
                        if line.strip() and not line.strip().startswith("%%")
                        and not re.match(r"(?:sequenceDiagram|autonumber|(?:participant|actor)\s|activate\s|deactivate\s)", line.strip())), "")
        title = str(child.get("title") or "").replace("<br/>", "")
        stage_label = f"{title}【子流程】"
        # 子流程导航必须落在真实时序消息上；Note 只是注释，不能冒充主流程阶段。
        if not re.match(r"\w+\s*(?:-->>|->>|-->|->)[+-]?\s*\w+\s*:", visible):
            errors.append("PRESENTATION_SUBFLOW_LINK_MISSING: " + child["id"])
        elif stage_label and stage_label not in visible.replace("<br/>", ""):
            errors.append("PRESENTATION_SUBFLOW_LINK_LABEL_MISSING: " + child["id"])
    return errors
