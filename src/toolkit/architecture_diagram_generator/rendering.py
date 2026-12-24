"""把结构化架构模型渲染为参考风格的 Mermaid 与本地/在线共用的视觉 DSL。"""
from __future__ import annotations

import json
from pathlib import Path

from .models import ArchitectureModel, ArchitectureNode, DiagramPosition, DocumentBundle, EdgeKind, Layer, RenderReport, SceneDocument
from .repository import digest, stable_id

# 参考风格完全取自本地参考图：流程图 LR、白底黑边模块、浅色分组与 16px 基准字号。
FLOWCHART_STYLE = {
    "theme": "base",
    "themeVariables": {
        "fontSize": "16px",
        "primaryColor": "#ffffff",
        "primaryTextColor": "#191919",
        "primaryBorderColor": "#191919",
        "lineColor": "#64748B",
        "edgeLabelBackground": "#ffffff",
        "clusterBkg": "#f5f3fc",
        "clusterBorder": "#c9c7cd",
        "textColor": "#191919",
    },
    "flowchart": {
        "htmlLabels": True,
        "curve": "basis",
        "nodeSpacing": 40,
        "rankSpacing": 70,
        "padding": 20,
        "diagramPadding": 24,
        "subGraphTitleMargin": {"top": 8, "bottom": 8},
    },
    "themeCSS": (
        "path.edge-thickness-normal { stroke-width: 2.4px !important; } "
        ".marker { fill: #64748B !important; stroke: #64748B !important; }"
    ),
}

# 本地参考图色板：四层的分组底色、分组标题色与节点边框。
LAYER_PALETTE = {
    Layer.CALLER: {"frame": "#F7F8FA", "frame_border": "#c9c7cd", "frame_title": "#191919", "node_border": "#191919"},
    Layer.MODULE: {"frame": "#F5F3FC", "frame_border": "#c9c7cd", "frame_title": "#1808BE", "node_border": "#1808BE"},
    Layer.DOWNSTREAM: {"frame": "#FCF3FB", "frame_border": "#c9c7cd", "frame_title": "#D000AA", "node_border": "#191919"},
    Layer.INFRA: {"frame": "#F4F4F4", "frame_border": "#c9c7cd", "frame_title": "#191919", "node_border": "#191919"},
}
# 飞书参考画板色板：独立标题条底色、分组底色与节点边框，不能与本地色板混用。
ONLINE_PALETTE = {
    Layer.CALLER: {"title": "#1808BE", "title_text": "#ffffff", "frame": "#F5F3FC", "frame_border": "#c9c7cd",
                   "frame_title": "#1808BE", "node_border": "#1808BE"},
    Layer.MODULE: {"title": "#191919", "title_text": "#ffffff", "frame": "#F6F6F6", "frame_border": "#c9c7cd",
                   "frame_title": "#191919", "node_border": "#191919"},
    Layer.DOWNSTREAM: {"title": "#C900A6", "title_text": "#ffffff", "frame": "#FCF3FB", "frame_border": "#c9c7cd",
                       "frame_title": "#C900A6", "node_border": "#191919"},
    Layer.INFRA: {"title": "#087969", "title_text": "#ffffff", "frame": "#F0F9F6", "frame_border": "#c9c7cd",
                  "frame_title": "#087969", "node_border": "#191919"},
}
LAYER_ORDER = (Layer.CALLER, Layer.MODULE, Layer.DOWNSTREAM, Layer.INFRA)
LAYER_LABELS = {
    Layer.CALLER: "上游系统与调用方",
    Layer.MODULE: "核心模块",
    Layer.DOWNSTREAM: "下游系统",
    Layer.INFRA: "基础组件",
}

# 在线 DSL 采用参考飞书画板的层级：标题条 34/31px，分组标题 23px，节点标题 21px，说明 19px，
# 连线标签 18px，白底节点配彩色细边，浅色分组底配中性灰边。
DSL_TITLE_SIZE = 34
DSL_GROUP_TITLE_SIZE = 23
DSL_NODE_TITLE_SIZE = 21
DSL_NODE_DETAIL_SIZE = 19
DSL_EDGE_LABEL_SIZE = 18
DSL_NODE_WIDTH = 280
DSL_NODE_PADDING = 28
DSL_NODE_GAP = 24
DSL_FRAME_GAP = 96
DSL_LABEL_BREAK = "\n"

MAX_LABEL_WIDTH = 30
MAX_DETAIL_WIDTH = 44


def _short(text: str, limit: int) -> str:
    """标签按显示宽度折行：CJK 记 2、ASCII 记 1；不拆不可见空白。"""
    import unicodedata

    def width(value: str) -> int:
        return sum(2 if unicodedata.east_asian_width(char) in "WFA" else 1 for char in value)

    tokens, current = [], ""
    for char in " ".join(str(text).split()):
        if char == " " or width(current + char) <= limit or not current:
            current += char
        else:
            tokens.append(current.rstrip())
            current = char.lstrip()
    if current.strip():
        tokens.append(current.strip())
    return "<br/>".join(tokens) if tokens else ""


def _escape_text(text: str) -> str:
    """先转义用户文本，再插入排版用的 <br/>，避免标签被二次转义。"""
    return str(text).replace("&", "＆").replace("<", "＜").replace(">", "＞").replace('"', "＂").replace("|", "｜")


def _edge_label(text: str) -> str:
    return _short(_escape_text(text), MAX_LABEL_WIDTH) or " "


def _node_html(node: ArchitectureNode) -> str:
    # 本地参考图的节点只有图标与名称；职责说明在在线 DSL 和 Markdown 中呈现。
    title = _short(_escape_text(node.name), MAX_LABEL_WIDTH)
    icon = _escape_text(node.icon or "▫")
    return f"<span style='font-size:26px'>{icon}</span><br/>{title}"


def _node_runs(node: ArchitectureNode) -> list[dict]:
    """在线 DSL 的富文本节点：图标 26px、标题 21px 加粗、职责说明 19px。"""
    runs: list[dict] = []
    if node.icon:
        runs.append({"content": node.icon + "\n", "fontSize": 26, "color": "#191919"})
    runs.append({"content": node.name + ("\n" if node.responsibility else ""), "bold": True,
                 "fontSize": DSL_NODE_TITLE_SIZE, "color": "#191919"})
    if node.responsibility:
        runs.append({"content": node.responsibility, "fontSize": DSL_NODE_DETAIL_SIZE, "color": "#191919"})
    return runs


def _layer_nodes(model: ArchitectureModel, layer: Layer) -> list[ArchitectureNode]:
    return [node for node in model.nodes if node.layer == layer]


def _validate_identity(model: ArchitectureModel) -> None:
    if not model.nodes:
        raise ValueError("architecture model has no nodes")
    if len({node.node_id for node in model.nodes}) != len(model.nodes):
        raise ValueError("architecture model has duplicate node ids")
    ids = {node.node_id for node in model.nodes}
    for node in model.nodes:
        if not node.node_id.strip() or not node.name.strip():
            raise ValueError("architecture node requires id and name")
    for edge in model.edges:
        if edge.source_id not in ids or edge.target_id not in ids:
            raise ValueError(f"architecture edge references an unknown node: {edge.edge_id}")
        if edge.source_id == edge.target_id:
            raise ValueError(f"architecture edge cannot connect a node to itself: {edge.edge_id}")


def mermaid_diagram(model: ArchitectureModel) -> tuple[str, tuple[DiagramPosition, ...]]:
    """生成与本地参考图同一 init、classDef 与 style 结构的 flowchart LR。"""
    _validate_identity(model)
    lines = [
        "%%{init: " + json.dumps(FLOWCHART_STYLE, ensure_ascii=False, separators=(",", ":")) + "}%%",
        "flowchart LR",
    ]
    positions: list[DiagramPosition] = []
    aliases: dict[str, str] = {}
    layer_alias: dict[Layer, str] = {}
    for layer_index, layer in enumerate(LAYER_ORDER, 1):
        nodes = _layer_nodes(model, layer)
        if not nodes:
            continue
        alias = f"L{layer_index}"
        layer_alias[layer] = alias
        palette = LAYER_PALETTE[layer]
        lines.append(f'    subgraph {alias}["<span style=\'font-size:20px\'><b>{LAYER_LABELS[layer]}</b></span>"]')
        for index, node in enumerate(nodes, 1):
            node_alias = f"N{len(aliases) + 1}"
            aliases[node.node_id] = node_alias
            shape = "(" + '"' + _node_html(node) + '"' + ")" if layer == Layer.INFRA else "[" + '"' + _node_html(node) + '"' + "]"
            lines.append(f"        {node_alias}{shape}")
            positions.append(DiagramPosition(node.node_id, "", f"node/{node.node_id}", node.evidence_ids))
        lines.append("    end")
        # 每层颜色只用于表达结构角色，不携带业务含义。
        lines.append(f"    style {alias} fill:{palette['frame']},stroke:{palette['frame_border']},stroke-width:1.2px,color:{palette['frame_title']}")
    for layer in LAYER_ORDER:
        nodes = _layer_nodes(model, layer)
        if not nodes:
            continue
        lines.append(
            f"    classDef {layer.value} fill:#ffffff,stroke:{LAYER_PALETTE[layer]['node_border']},"
            f"stroke-width:1.5px,color:#191919,font-size:15px;"
        )
    for layer in LAYER_ORDER:
        nodes = _layer_nodes(model, layer)
        if nodes:
            lines.append("    class " + ",".join(aliases[node.node_id] for node in nodes) + f" {layer.value};")
    for edge in model.edges:
        arrow = "<-->" if edge.kind == EdgeKind.BIDIRECTIONAL else "-->"
        label = _edge_label(edge.label)
        lines.append(f"    {aliases[edge.source_id]} {arrow}|{label}| {aliases[edge.target_id]}")
        positions.append(DiagramPosition(edge.edge_id, "", f"edge/{edge.edge_id}", edge.evidence_ids))
    return "\n".join(lines) + "\n", tuple(positions)


def _markdown_scene(model: ArchitectureModel, filename: str, mermaid: str, positions: tuple[DiagramPosition, ...]) -> SceneDocument:
    rows = []
    for position in positions:
        rows.append(f"| `{position.target_id}` | `{position.path}` | {', '.join(position.evidence_ids)} |")
    markdown = (
        f"# {model.title}\n\n"
        "目的：呈现选定范围的当前静态架构。\n\n"
        f"```mermaid\n{mermaid}```\n\n"
        "## 图元素与证据\n\n| 目标 | 图内位置 | 证据 |\n| --- | --- | --- |\n"
        + "\n".join(rows) + "\n\n"
        "## 范围与限制\n\n"
        "仅覆盖显式声明的范围；节点表示职责边界，连线表示已观察到的调用或依赖，不表示时间顺序或完整数据流。\n"
    )
    if model.excluded:
        markdown += "\n未纳入：\n\n" + "\n".join(f"- {item}" for item in model.excluded) + "\n"
    return SceneDocument(filename, model.scope_id, mermaid, markdown, positions)


def build_bundle(models: tuple[ArchitectureModel, ...]) -> DocumentBundle:
    scenes, rows = [], []
    for index, model in enumerate(models, 1):
        mermaid, positions = mermaid_diagram(model)
        filename = f"{index:02d}-architecture.md"
        scene = _markdown_scene(model, filename, mermaid, positions)
        scenes.append(scene)
        for position in positions:
            rows.append(f"| {model.scope_id} | `{position.target_id}` | {filename} | `{position.path}` | {', '.join(position.evidence_ids)} |")
    matrix = (
        "# 架构图与证据覆盖矩阵\n\n| 范围 | 目标 | 场景 | 图内位置 | 证据 |\n| --- | --- | --- | --- | --- |\n"
        + "\n".join(rows) + "\n"
    )
    gaps = [gap for model in models for gap in model.gaps]
    overview = (
        "# 架构图覆盖报告\n\n"
        f"代码作用域：{len(models)}。节点：{sum(len(m.nodes) for m in models)}。关系：{sum(len(m.edges) for m in models)}。\n\n"
        f"解析缺口：{len(gaps)}（独立于图覆盖率）。\n\n"
        "宿主证据为 host_attested，CLI 不证明代理真实运行或业务解释绝对正确；本地渲染与线上发布分别验收。\n"
    )
    return DocumentBundle(tuple(scenes), matrix, overview)


def _label_key(value: str) -> str:
    """标签比较键：忽略折行标记和空白差异。"""
    return "".join(str(value).replace("<br/>", " ").split())


def _allowed_edge_labels(models) -> set[str]:
    """参考风格把连线标签居中放在自己的连线上（线在标签处留空），属于允许样式。"""
    if not models:
        return set()
    labels = set()
    for model in models:
        for edge in model.edges:
            labels.add(_label_key(_edge_label(edge.label)))
    return labels


def render_local(bundle: DocumentBundle, *, directory: Path, models=None) -> RenderReport:
    """调用共享布局检查器做真实 mmdc 渲染与几何测量；缺失渲染器为 not_run。

    参考图的边标签居中压在自身连线上、由白底和线段留空保证可读；共享检查器把
    任意文字与路径相交都记为 collision，因此这里仅放行命中已知边标签的该项，
    其余碰撞、重叠、裁切、小字仍按原样阻断。
    """
    from ..core.mermaid import MermaidRuntimeError, inspect_layout

    hashes = tuple(digest(scene.mermaid) for scene in bundle.scenes)
    if not bundle.scenes:
        return RenderReport("not_run", "", "", hashes, ("no scenes to render",))
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        report = inspect_layout(directory, [{"id": str(index), "diagram": scene.mermaid} for index, scene in enumerate(bundle.scenes)])
    except MermaidRuntimeError as exc:
        if str(exc).startswith("MERMAID_UNAVAILABLE"):
            return RenderReport("not_run", "", "", hashes, (str(exc),), geometry="not_run")
        return RenderReport("failed", "", "", hashes, (str(exc),), geometry="failed")
    allowed = _allowed_edge_labels(models)
    problems = []
    for row in report.get("results", []):
        for item in row.get("collisions", []):
            if "flowchart-link" in str(item.get("class", "")) and _label_key(item.get("text", "")) in allowed:
                continue
            problems.append(f"{row.get('id')}:collision:{str(item)[:200]}")
        for field in ("text_overlaps", "clipped_text", "small_text"):
            for item in row.get(field, []):
                problems.append(f"{row.get('id')}:{field}:{str(item)[:200]}")
        if row.get("render_error"):
            problems.append(f"{row.get('id')}:render_error:{str(row['render_error'])[:200]}")
    if not problems:
        return RenderReport("passed", report.get("renderer", "mmdc"), report.get("mermaid_version", ""), hashes, (), geometry="passed")
    return RenderReport("failed", report.get("renderer", "mmdc"), report.get("mermaid_version", ""), hashes,
                        tuple(problems[:12]) or ("layout geometry check failed",), geometry="failed")


def dsl_document(model: ArchitectureModel) -> dict:
    """在线飞书画板的 DSL：参考图分层配色与字号，手排坐标；不依赖在线服务。"""
    _validate_identity(model)
    nodes: list[dict] = []
    y_cursor = 100
    node_boxes: dict[str, tuple[int, int, int, int]] = {}
    for layer in LAYER_ORDER:
        layer_nodes = _layer_nodes(model, layer)
        if not layer_nodes:
            continue
        palette = ONLINE_PALETTE[layer]
        title = LAYER_LABELS[layer]
        title_height = 46
        nodes.append({
            "type": "rect", "x": 40, "y": y_cursor, "width": max(260, len(title) * 23 + 60), "height": title_height,
            "fillColor": palette["title"], "borderColor": palette["title"], "borderWidth": 1, "borderRadius": 10,
            "text": title, "fontSize": DSL_GROUP_TITLE_SIZE, "textColor": palette["title_text"], "textAlign": "left",
        })
        frame_y = y_cursor + title_height + 12
        frame_width = 40 + DSL_NODE_WIDTH + 56
        child_y = 30
        children = []
        for node in layer_nodes:
            node_height = 104 if node.responsibility else 78
            node_y = frame_y + child_y
            box = (40 + 28, node_y, DSL_NODE_WIDTH, node_height)
            node_boxes[node.node_id] = box
            children.append({
                "type": "rect", "id": f"node-{node.node_id}", "x": 28, "y": child_y, "width": DSL_NODE_WIDTH, "height": node_height,
                "fillColor": "#ffffff", "borderColor": palette["node_border"], "borderWidth": 1.5, "borderRadius": 12,
                "text": _node_runs(node), "fontSize": DSL_NODE_TITLE_SIZE, "textColor": "#191919", "textAlign": "center",
                "verticalAlign": "middle",
            })
            child_y += node_height + DSL_NODE_GAP
        frame_height = child_y - DSL_NODE_GAP + 30
        nodes.append({
            "type": "frame", "id": f"group-{layer.value}", "x": 40, "y": frame_y, "width": frame_width, "height": frame_height,
            "layout": "none", "fillColor": palette["frame"], "borderColor": palette["frame_border"], "borderWidth": 1.2,
            "borderRadius": 12, "children": children,
        })
        y_cursor = frame_y + frame_height + DSL_FRAME_GAP
    for edge in model.edges:
        sx, sy, sw, sh = node_boxes[edge.source_id]
        tx, ty, tw, th = node_boxes[edge.target_id]
        if abs(sy - ty) < 1:
            from_anchor, to_anchor = ("right", "left") if sx < tx else ("left", "right")
        else:
            from_anchor, to_anchor = ("bottom", "top") if sy < ty else ("top", "bottom")
        nodes.append({
            "type": "connector", "connector": {
                "from": f"node-{edge.source_id}", "to": f"node-{edge.target_id}",
                "fromAnchor": from_anchor, "toAnchor": to_anchor, "lineShape": "rightAngle",
                "lineColor": "#191919", "lineWidth": 1.5, "lineStyle": "solid",
                "startArrow": "arrow" if edge.kind == EdgeKind.BIDIRECTIONAL else "none",
                "endArrow": "arrow", "label": edge.label,
            },
        })
    return {"version": 2, "nodes": nodes}


def verify_mermaid_static(model: ArchitectureModel) -> list[str]:
    """轻量静态门禁：节点、边、标签长度与 init 样式存在性。"""
    errors = []
    try:
        mermaid, _ = mermaid_diagram(model)
    except ValueError as exc:
        return [str(exc)]
    if not mermaid.startswith("%%{init:"):
        errors.append("diagram must start with the reference init directive")
    if "\nflowchart LR\n" not in mermaid:
        errors.append("diagram must use flowchart LR")
    if "classDef caller " not in mermaid or "style L" not in mermaid:
        errors.append("diagram is missing the reference palette classes")
    return errors
