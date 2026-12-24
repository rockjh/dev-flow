"""交付类型锁、授权投影和转换器结构适配器；不访问网络、不写线上画板。"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET

from .models import DeliveryReport, RuleResult, ValidationReport

SEQUENCE = "sequence-diagram"
NATIVE_CARDS = "native-board-cards"
DELIVERY_TYPES = (SEQUENCE, NATIVE_CARDS)
METHODS = {SEQUENCE: (), NATIVE_CARDS: ("native-board-cards-v1",)}
# 此版本适配器只依据 0.2.13 实际导出的语法建立；升级转换器必须重新核对夹具。
ADAPTER_NAME = "whiteboard-cli-0.2.13-sequence"
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_NOT_RUN = "not_run"
STATUS_UNKNOWN = "not_recorded"
# 飞书 raw 回读的坐标使用有限的浮点精度：y≈500 时相邻 float32 值相差约
# 3.05e-5，实际回读的激活条底边与消息 y 的原值恰好相等也会出现这个量级的差。
# 这里只放宽“恰好落在边界上”的数值等价判定；1e-3 画板单位远小于 2px 线宽，
# 真实的裁剪、位移和跨泳道遮挡仍由下面同一组严格比较拒绝。
EPSILON = 1e-3
ACTIVATION_EDGE_PADDING = 20.0
# 单条消息的激活条至少要有可见、可读的纵向长度；首尾留白不足时向外扩展，
# 不得把激活条缩短成只覆盖消息中心线的细短块。
ACTIVATION_MIN_HEIGHT = 40.0
LINE_ARROW_REF_X = 6.0
LINE_ARROW_TAIL = 6.0
LINE_ARROW_RADIUS = 6.0
# 统一视觉基线取自用户提供的飞书流程图参考：黑色窄线、圆角浅蓝节点、紫色次级块、
# 14px 深色文字；连线文字与参考一致，14px、压线居中。字体颜色不是证据语义。
STYLE_BLACK = "#000000"
STYLE_TEXT = "#1f2329"
STYLE_LIFELINE_FILL = "#f0f4fc"
STYLE_ACTIVATION_FILL = "#d6dcf3"
STYLE_NOTE_FILL = "#fef1ce"
STYLE_MESSAGE_FONT_SIZE = 14
STYLE_LABEL_FONT_SIZE = 14
SVG_NS = "http://www.w3.org/2000/svg"
SVG = f"{{{SVG_NS}}}"


def validate_delivery_request(original_delivery_type, delivery_type, publication_method, type_change_selection):
    """旧请求缺字段时不会获得类型变更权限；目标授权不会推出替代类型授权。"""
    original = original_delivery_type or SEQUENCE
    selected = delivery_type or original
    if original not in DELIVERY_TYPES:
        raise ValueError("请求的原始交付类型不受支持")
    if selected not in DELIVERY_TYPES:
        raise ValueError("所选交付类型不受支持")
    authorization = (type_change_selection or "").strip()
    if selected != original and authorization != selected:
        # 只有明确记录所选替代类型 token 才算选择；泛泛的“拆图、缩写、改画法”不构成授权。
        raise PermissionError("替代交付类型需要用户明确选择该类型；目标写入授权、拆图、缩写或改画法不包含此授权")
    allowed = METHODS[selected]
    method = (publication_method or "").strip()
    if not allowed:
        raise ValueError("当前交付类型没有已验证的线上发布路径；保持本地已验收，原目标未完成")
    if method not in allowed:
        raise ValueError("必须明确指定所选交付类型允许的发布方法；不能以替代图形的发布协议验收原交付类型")
    return original, selected, method, authorization


def delivery_report(*, original_delivery_type, delivery_type, delivered_delivery_type="",
                    type_change_selection="", local_status=None, online_structure=STATUS_NOT_RUN,
                    online_geometry=STATUS_NOT_RUN, blockers=()):
    """形成可分别核对的报告；某一项通过绝不被投影成另一项通过。"""
    local = dict(local_status or {}) if isinstance(local_status, dict) else {}
    original = original_delivery_type or SEQUENCE
    selected = delivery_type or original
    authorized = selected != original and (type_change_selection or "").strip() == selected
    delivered = delivered_delivery_type or "unknown"
    original_match = delivered == original
    selected_match = delivered == selected
    type_result = STATUS_PASSED if selected_match and (authorized or selected == original) else STATUS_FAILED
    local_ok = (local.get("structure") == STATUS_PASSED and local.get("render") == STATUS_PASSED
                and local.get("geometry") == STATUS_PASSED)
    geometry_ok = online_geometry == STATUS_PASSED
    signals = online_structure == STATUS_PASSED and geometry_ok and not blockers
    online_ok = bool(signals and selected_match and type_result == STATUS_PASSED)
    reasons = list(dict.fromkeys(blockers))
    if delivered_delivery_type and not selected_match:
        reasons.append(f"交付类型不一致：请求 {selected}，实际 {delivered}")
    if selected != original and not authorized:
        reasons.append("替代交付类型没有明确授权")
    # 独立交付也必须有该类型的本地实际渲染与几何证据，不能只凭平台回读通过。
    independent = bool(online_ok and local_ok and selected != original and authorized)
    complete = bool(online_ok and local_ok and selected == original and original_match)
    if online_ok and not local_ok:
        reasons.append("本地事实、渲染或几何证据尚未通过；线上回读不能替代本地验收")
    return DeliveryReport(
        original_delivery_type=original, selected_delivery_type=selected,
        delivered_delivery_type=delivered, original_type_match=original_match,
        selected_type_match=selected_match, type_change_authorized=authorized,
        local_structure=local.get("structure", STATUS_UNKNOWN),
        local_render=local.get("render", STATUS_NOT_RUN),
        local_geometry=local.get("geometry", STATUS_UNKNOWN),
        online_structure=online_structure, online_geometry=online_geometry,
        online_type=type_result, online_accepted=online_ok,
        original_goal_complete=complete, independent_delivery_accepted=independent,
        blockers=tuple(dict.fromkeys(reasons)))


def geometry_evidence_problems(report, *, target, scene_id, preview_path, preview_digest,
                               placement_digest):
    """只承认绑定真实目标、回读版本和实际预览的几何报告。"""
    if report is None:
        return ("缺少实际渲染测量的几何报告",)
    if report.target == "local" and target != "local":
        return ("本地渲染几何不能作为本次线上回读的几何证据",)
    problems = []
    if report.scene_id != scene_id or report.target != target:
        problems.append("几何报告不属于本次目标或场景")
    try:
        same_path = Path(report.preview_path).resolve() == Path(preview_path).resolve()
    except (OSError, TypeError):
        same_path = False
    if not same_path:
        problems.append("几何测量使用的预览不是本次回读或本地实际测量图")
    if report.preview_digest != preview_digest or report.placement_digest != placement_digest:
        problems.append("几何报告没有绑定当前预览与节点版本摘要")
    if report.status != STATUS_PASSED:
        problems.append(f"几何测量状态为 {report.status}")
    if report.text_crossings or report.text_overlaps or report.clipped_text or report.small_text:
        problems.append("几何测量存在文字交叉、重叠、裁切或过小文字")
    if not (report.tool_reference or "").strip():
        problems.append("几何报告缺少工具引用")
    return tuple(problems)


def native_delivery_type(raw_nodes):
    """按真实原生导出的主导结构识别交付类型，不按名称或项目约定猜测。"""
    nodes = [node for node in raw_nodes if isinstance(node, dict)]
    kinds = Counter(node.get("type") for node in nodes)
    if kinds.get("life_line"):
        return SEQUENCE
    if kinds.get("group") and kinds.get("composite_shape") and not kinds.get("life_line"):
        return NATIVE_CARDS
    return "unknown"


def _clean(value):
    """可见标签比较忽略包装标签和空白，不删除文字。"""
    return re.sub(r"\s+", "", re.sub(r"<br\s*/?>", "", str(value), flags=re.IGNORECASE))


# 这些词是外部产品/通信业务名称，不是代码标识；业务图中允许保留原写法。
_BUSINESS_WORD_WHITELIST = frozenset({
    "eSIM", "iSIM", "eUICC", "iOS", "iPhone", "iPad", "macOS", "iCloud",
    "eKYC", "eID", "mBaaS", "eCommerce", "iBeacon", "iWatch", "eCall",
})
_HTTP_CONTRACT = re.compile(
    r"(?<![A-Za-z0-9_])(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/[A-Za-z0-9_{}./:%@!$&'()*+,;=~?\-]+",
    re.IGNORECASE,
)
_URL_PATH = re.compile(
    r"(?<![A-Za-z0-9_])(?:https?://[A-Za-z0-9_{}./:%@!$&'()*+,;=~?\-]+|/(?:[A-Za-z0-9_{}.\-]+/)*[A-Za-z0-9_{}.\-]+)"
)
_CODE_CALL = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
_CODE_MEMBER = re.compile(r"(?<![A-Za-z0-9_$])([A-Za-z_$][A-Za-z0-9_$]*)\.([A-Za-z_$][A-Za-z0-9_$]*)")
_CODE_CAMEL = re.compile(r"(?<![A-Za-z0-9_$])([a-z][a-z0-9]*[A-Z][A-Za-z0-9]*)(?![A-Za-z0-9_$])")
_CODE_PASCAL = re.compile(r"(?<![A-Za-z0-9_$])([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+)(?![A-Za-z0-9_$])")
_CODE_CLASS_SUFFIX = re.compile(
    r"(?<![A-Za-z0-9_$])([A-Za-z][A-Za-z0-9_]*(?:Exception|Error|Controller|Service|ServiceImpl|Mapper|"
    r"Repository|Dao|DAO|DTO|Dto|VO|Entity|Util|Utils|Handler|Manager|Factory|Client|Adapter|Response|"
    r"Request|Job|Listener|Executor|Scheduler|Component|Builder|Provider|Api|API))(?![A-Za-z0-9_$])"
)
_CODE_LITERAL = re.compile(r"(?<![A-Za-z0-9_$])(?:null|true|false|undefined|NaN|None|True|False)(?![A-Za-z0-9_$])")
_CODE_CONSTANT = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)(?![A-Za-z0-9_])")
_CODE_KEYWORD = re.compile(r"(?<![A-Za-z0-9_])(?:return|throw|await|yield|function|class|def|const|let|var)\s+\S")
_CODE_OPERATOR = re.compile(r"==|!=|&&|\|\||::|=>|\?\.|->|(?<![<>!=])=(?![=>])")


def _implementation_language_hits(text):
    """返回可见文字里高置信度的代码标识/表达式，不判断业务语义对错。"""
    visible = re.sub(r"<br\s*/?>", "", str(text), flags=re.IGNORECASE)
    # 完整的 HTTP 方法与路径是接口契约，必须保留，不能被当成代码表达式。
    visible = _HTTP_CONTRACT.sub(" ", visible)
    visible = _URL_PATH.sub(" ", visible)
    hits = []
    for match in _CODE_CALL.finditer(visible):
        hits.append(f"调用写法 {match.group(0).strip()}")
    for match in _CODE_MEMBER.finditer(visible):
        left, right = match.groups()
        if left[:1].isupper() or re.search(r"[a-z][A-Z]", right) or "_" in left or "_" in right:
            hits.append(f"成员访问 {match.group(0)}")
    for match in _CODE_CAMEL.finditer(visible):
        token = match.group(1)
        if token not in _BUSINESS_WORD_WHITELIST:
            hits.append(f"驼峰标识 {token}")
    for match in _CODE_PASCAL.finditer(visible):
        token = match.group(1)
        if token not in _BUSINESS_WORD_WHITELIST:
            hits.append(f"驼峰标识 {token}")
    for match in _CODE_CLASS_SUFFIX.finditer(visible):
        hits.append(f"类名写法 {match.group(1)}")
    for match in _CODE_LITERAL.finditer(visible):
        hits.append(f"代码字面量 {match.group(0)}")
    for match in _CODE_CONSTANT.finditer(visible):
        hits.append(f"常量写法 {match.group(1)}")
    for match in _CODE_KEYWORD.finditer(visible):
        hits.append(f"代码关键字 {match.group(0).split()[0]}")
    for match in _CODE_OPERATOR.finditer(visible):
        hits.append(f"代码运算符 {match.group(0)}")
    if "`" in visible:
        hits.append("反引号代码片段")
    return list(dict.fromkeys(hits))


def business_language_problems(text):
    """校验一段图面文字是否残留代码级语言；供原生报告和文档门禁共用。"""
    return _implementation_language_hits(text)


def sequence_language_problems(raw_nodes):
    """检查原生时序图可见文字是否仍含类名、方法名或代码表达式。

    业务角色、业务系统、业务表名、业务状态和完整 HTTP 方法与路径允许保留。
    本检查只拒绝高置信度的实现语言，不替代对业务含义的人工复核。
    """
    problems = []
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        kind = node.get("type")
        identifier = node.get("id", "节点")
        if kind == "connector":
            for caption in (node.get("connector") or {}).get("captions", {}).get("data", []) or []:
                if isinstance(caption, dict) and str(caption.get("text", "")).strip():
                    hits = _implementation_language_hits(caption["text"])
                    if hits:
                        problems.append(f"{identifier} 的连线文字含代码级表述：{'、'.join(hits)}")
        elif kind == "combined_fragment":
            table = node.get("table") if isinstance(node.get("table"), dict) else {}
            for cell in table.get("cells", []) or []:
                if not isinstance(cell, dict) or cell.get("row_index") == 1:
                    continue
                text = (cell.get("text") or {}).get("text", "")
                if isinstance(text, str) and text.strip():
                    hits = _implementation_language_hits(text)
                    if hits:
                        problems.append(f"{identifier} 的控制框条件含代码级表述：{'、'.join(hits)}")
        elif kind in {"life_line", "composite_shape", "text_shape"}:
            text = node.get("text") if isinstance(node.get("text"), dict) else {}
            value = text.get("text", "")
            if isinstance(value, str) and value.strip():
                hits = _implementation_language_hits(value)
                if hits:
                    problems.append(f"{identifier} 的参与者或说明文字含代码级表述：{'、'.join(hits)}")
    return problems


def mermaid_language_problems(diagram):
    """检查已验收 Mermaid 的可见标签是否仍含代码级语言。"""
    from ..core.sequence import _label_parts

    problems = []
    for number, line in enumerate(str(diagram).splitlines(), 1):
        parts = _label_parts(line)
        if not parts:
            continue
        hits = _implementation_language_hits(parts[1])
        if hits:
            problems.append(f"第 {number} 行可见文字含代码级表述：{'、'.join(hits)}")
    return problems


def _arrow_kind(arrow):
    return arrow.startswith("--"), not arrow.endswith(">")


def sequence_expectation(mermaid):
    """从已验收的 Mermaid 推导生命线、消息、箭头和激活不变量。

    激活跨度按 whiteboard-cli 0.2.13 的真实坐标模型（绘制游标）推导：
    跨参与者消息之后 activate 的覆盖从该消息开始；同参与者自调用使激活条上缘
    位于消息锚点下方，覆盖从下一条消息开始；Note、控制框边界之后 activate
    从其后的消息开始；deactivate 覆盖到此前最后一条消息。
    """
    lines = [line.strip() for line in str(mermaid).splitlines()
             if line.strip() and not line.strip().startswith("%%")]
    if not lines or lines[0] != "sequenceDiagram":
        raise ValueError("不是时序图 Mermaid")
    participants, messages, frames, stack = {}, [], [], []
    active, activation_spans = {}, []
    cursor = 0
    message_pattern = re.compile(r"(\w+)\s*(-->>|->>|-->|->|--\)|-\))([+-]?)\s*(\w+)\s*:\s*(.*)")

    def open_span(alias, first):
        span = {"alias": alias, "first": first, "end": None}
        activation_spans.append(span)
        active.setdefault(alias, []).append(span)

    for number, line in enumerate(lines[1:], 2):
        if match := re.fullmatch(r"(participant|actor)\s+(\w+)(?:\s+as\s+(.+))?", line):
            kind, alias, label = match.groups()
            if alias in participants:
                raise ValueError(f"Mermaid 第 {number} 行参与者重复")
            participants[alias] = (_clean(label or alias), kind == "actor")
        elif match := re.fullmatch(r"activate\s+(\w+)", line):
            alias = match.group(1)
            if alias not in participants:
                raise ValueError(f"Mermaid 第 {number} 行激活未知参与者")
            open_span(alias, cursor)
        elif match := re.fullmatch(r"deactivate\s+(\w+)", line):
            alias = match.group(1)
            if not active.get(alias):
                raise ValueError(f"Mermaid 第 {number} 行取消了不存在的激活")
            active[alias].pop()["end"] = len(messages) - 1
        elif match := message_pattern.fullmatch(line):
            sender, arrow, change, receiver, caption = match.groups()
            if sender not in participants or receiver not in participants:
                raise ValueError(f"Mermaid 第 {number} 行消息端点不是声明参与者")
            if change == "+":
                # 行内激活由触发消息本身开启，覆盖从该消息开始。
                open_span(receiver, len(messages))
            elif change == "-":
                if not active.get(sender):
                    raise ValueError(f"Mermaid 第 {number} 行取消了不存在的激活")
                active[sender].pop()["end"] = len(messages)
            dotted, open_arrow = _arrow_kind(arrow)
            messages.append({"sender": participants[sender][0], "receiver": participants[receiver][0],
                              "caption": _clean(caption), "dotted": dotted, "open_arrow": open_arrow,
                              })
            # 绘制游标：跨参与者消息锚点位于消息本身；自调用锚点位于消息下方 50，
            # 激活条上缘紧随其后，因此自调用之后开启的激活从下一条消息起覆盖。
            cursor = len(messages) if sender == receiver else len(messages) - 1
        elif match := re.fullmatch(r"(alt|opt|loop|par|else|and)\s+(.*)", line):
            kind, label = match.groups()
            if kind in {"alt", "opt", "loop", "par"}:
                frame = {"kind": kind, "branches": [_clean(label)], "line": number}
                frames.append(frame)
                stack.append(frame)
                cursor = len(messages)
            else:
                if not stack or (kind == "else" and stack[-1]["kind"] != "alt") or (kind == "and" and stack[-1]["kind"] != "par"):
                    raise ValueError(f"Mermaid 第 {number} 行控制分支与父框不匹配")
                stack[-1]["branches"].append(_clean(label))
                cursor = len(messages)
        elif line == "end":
            if not stack:
                raise ValueError(f"Mermaid 第 {number} 行多出 end")
            stack.pop()
            cursor = len(messages)
        elif line == "autonumber":
            continue
        elif line.startswith(("Note ", "note ")):
            cursor = len(messages)
            continue
        else:
            raise ValueError(f"Mermaid 第 {number} 行不是当前适配器支持的时序语句：{line[:80]}")
    if stack:
        raise ValueError("Mermaid 控制框没有闭合")
    if not participants or not messages:
        raise ValueError("时序图缺少参与者或有序消息")
    if any(active.values()) or any(span["end"] is None for span in activation_spans):
        raise ValueError("Mermaid 存在未闭合的激活")
    return {
        "participants": sorted(participants.items()),  # 别名不是语义标识，下面仅比较可见身份与角色。
        "kinds": Counter(value[1] for value in participants.values()),
        "messages": messages,
        "frames": [(frame["kind"], tuple(frame["branches"])) for frame in frames],
        "activation_spans": [(participants[span["alias"]][0], span["first"], span["end"])
                             for span in activation_spans],
    }


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf")


def _translation(element):
    matches = re.findall(r"translate\(\s*([-+\d.eE]+)[, ]+\s*([-+\d.eE]+)\s*\)", element.get("transform", ""))
    return sum(float(x) for x, _ in matches), sum(float(y) for _, y in matches)


def _svg_points(element, parents, origins=(0.0, 0.0)):
    """返回此版本原生导出的直线段绝对坐标；未知曲线或旋转必须失败。"""
    for ancestor in parents:
        ox, oy = origins
        tx, ty = _translation(ancestor)
        origins = ox + tx, oy + ty
    ox, oy = origins
    match = re.fullmatch(r"M\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+L\s+([-+\d.eE]+)\s+([-+\d.eE]+)", element.get("d", ""))
    if not match:
        raise ValueError("原生箭头路径不是受支持的直线段")
    x0, y0, x1, y1 = map(float, match.groups())
    return (ox + x0, oy + y0), (ox + x1, oy + y1)


def _line_arrow_problems(svg_text, raw_nodes=None):
    """逐条测量原生 line_arrow 的尖端、箭杆和 marker 的连续性。"""
    problems = []
    root = None
    if svg_text.strip():
        root = ET.fromstring(svg_text)
    elif raw_nodes is None:
        return ["缺少实际 SVG，箭头几何验收为 not_run"]
    markers = ({marker.get("id"): marker for marker in root.iter(f"{SVG}marker")}
               if root is not None else {})
    def walk(element, parents=()):
        for child in element:
            yield child, parents
            yield from walk(child, (*parents, child))
    for path, parents in walk(root) if root is not None else ():
        if path.tag != f"{SVG}path":
            continue
        reference = path.get("marker-end", "")
        match = re.fullmatch(r"url\(#(connector-arrow-\d+)\)", reference)
        if not match:
            continue
        marker = markers.get(match[1])
        if marker is None or len(marker) != 1:
            problems.append("箭头缺少唯一 marker 定义")
            continue
        shape = marker[0]
        if shape.get("d") != "M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0":
            problems.append("箭头不是已验证的原生 line_arrow 形状")
            continue
        ref_x, ref_y = marker.get("refX"), marker.get("refY")
        if not _number(float(ref_x)) or float(ref_y) != 0 or float(ref_x) != LINE_ARROW_REF_X:
            problems.append(f"箭头 {match[1]} 的尖端参考点不是 ({LINE_ARROW_REF_X:g}, 0)")
        if marker.get("orient") != "auto" or marker.get("markerUnits") != "userSpaceOnUse":
            problems.append(f"箭头 {match[1]} 的方向或单位发生变化")
        start, end = _svg_points(path, parents)
        if abs(start[1] - end[1]) > EPSILON or abs(start[0] - end[0]) <= LINE_ARROW_TAIL + EPSILON:
            problems.append(f"消息 {path.get('id', match[1])} 不是可测量的水平箭头")
            continue
        # marker 从箭杆端点前方 6 个单位开始，尖端恰在箭杆终点。实线尾部的
        # dash gap 也必须只保留 6，否则 refX 修正后仍会在箭头尾部留下空隙。
        dash = path.get("stroke-dasharray", "")
        try:
            values = list(map(float, dash.split()))
        except ValueError:
            values = []
        continuous = (len(values) == 4 and values[:2] == [0, 0]
                      and abs(values[2] - (abs(end[0] - start[0]) - LINE_ARROW_TAIL)) <= EPSILON
                      and abs(values[3] - LINE_ARROW_TAIL) <= EPSILON)
        if dash != "2 4" and not continuous:
            problems.append(f"消息 {path.get('id', match[1])} 的箭杆尾部与箭头不连续")
    if raw_nodes is not None:
        try:
            actors, activations, _, messages = NativeSequenceAdapter(raw_nodes).extract()
            expected_messages = {message["id"]: message for message in messages}
            measured_messages = set()
            for path, parents in walk(root) if root is not None else ():
                if path.tag != f"{SVG}path":
                    continue
                match = re.fullmatch(r"url\(#(connector-arrow-\d+)\)", path.get("marker-end", ""))
                if not match:
                    continue
                # whiteboard-cli 把 connector id 放在祖先 g 上，path 本身没有 id。
                identifier = path.get("id") or next((ancestor.get("id") for ancestor in reversed(parents)
                                                     if ancestor.tag == f"{SVG}g" and ancestor.get("id")), None)
                if identifier not in expected_messages:
                    problems.append(f"SVG 消息箭头 {identifier or match[1]} 没有对应原生消息")
                    continue
                message = expected_messages[identifier]
                measured_messages.add(identifier)
                start, end = _svg_points(path, parents)
                # SVG 祖先链已包含生命线与消息原点，不能重复叠加 node.x/y。
                actual = (start[0], start[1], end[0], end[1])
                wanted = (message["start_x"], message["y"], message["end_x"], message["y"])
                if any(abs(x - y) > EPSILON for x, y in zip(actual, wanted)):
                    problems.append(f"消息 {identifier} 的 SVG 路径与原生消息端点不一致")
                if (end[0] < start[0]) != message["leftward"]:
                    problems.append(f"消息 {identifier} 的 SVG 方向与原生消息不一致")
                if path.get("stroke-dasharray") == "2 4" and not message["dotted"]:
                    problems.append(f"消息 {identifier} 的 SVG 实虚线与原生消息不一致")
            for identifier in expected_messages.keys() - measured_messages:
                if root is not None:
                    problems.append(f"消息 {identifier} 在实际 SVG 中缺少 line_arrow")
            for message in messages:
                if message["end_arrow"] != "line_arrow":
                    problems.append(f"消息 {message['id']} 没有使用原生 line_arrow")
                    continue
                for side, x in (("发送端", message["start_x"]), ("接收端", message["end_x"])):
                    actor_id = message["sender_id"] if side == "发送端" else message["receiver_id"]
                    covering = [activation for activation in activations
                                if activation["actor_id"] == actor_id
                                and activation["y0"] - EPSILON <= message["y"] <= activation["y1"] + EPSILON]
                    if not covering:
                        problems.append(f"消息 {message['id']} 的{side}没有覆盖该位置的激活块")
                        continue
                    if side == "接收端" and message["end_arrow"] != "line_arrow":
                        continue
                    # 实测 0.2.13：发送端在激活条远侧（左向 x0、右向 x1），接收端在近侧（左向 x1、右向 x0）。
                    use_x0 = (not message["leftward"]) if side == "接收端" else message["leftward"]
                    connected = False
                    for activation in covering:
                        if abs(x - (activation["x0"] if use_x0 else activation["x1"])) <= EPSILON:
                            connected = True
                        # 该消息开启接收方激活条时，转换器把尖端画在激活条中心。
                        if (side == "接收端"
                                and abs(activation["y0"] + ACTIVATION_EDGE_PADDING - message["y"]) <= EPSILON
                                and any(actor["id"] == actor_id
                                        and abs(x - actor["x"] - actor["width"] / 2) <= EPSILON
                                        for actor in actors)):
                            connected = True
                    if not connected:
                        problems.append(f"消息 {message['id']} 的{side}未连接所属激活块")
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            problems.append(str(exc))
    return problems


def native_frame_geometry_problems(raw_nodes):
    """检查已扩框的嵌套控制框：父框须完整包住子框，且相邻层级边线不得重合。

    whiteboard-cli 0.2.13 的 raw 没有 parent_id，父子层级只能按纵向包含判断。
    这里与 ``widen-frames.mjs`` 使用同一口径：有效宽度取
    ``table.meta.col_sizes[0]``，纵向范围由 y 与 ``row_sizes`` 求得。只检查
    真正嵌套（纵向有重叠）的框；互不相关的框即使恰好等宽也不误报。
    """
    frames = []
    for node in raw_nodes:
        if not isinstance(node, dict) or node.get("type") != "combined_fragment":
            continue
        table = node.get("table") if isinstance(node.get("table"), dict) else {}
        meta = table.get("meta") if isinstance(table.get("meta"), dict) else {}
        rows, cols = meta.get("row_sizes"), meta.get("col_sizes")
        title = next((cell.get("text", {}).get("text", "") for cell in table.get("cells", []) or []
                      if isinstance(cell, dict) and cell.get("row_index") == 1 and cell.get("col_index") == 1), "")
        if str(title).strip().lower() not in {"alt", "loop", "opt"}:
            continue
        if (not isinstance(rows, list) or not rows or not isinstance(cols, list) or len(cols) != 1
                or any(not _number(value) or value <= 0 for value in [*rows, *cols])
                or not _number(node.get("y")) or not _number(node.get("x"))):
            continue
        frames.append((node.get("id"), node["x"], node["x"] + cols[0], node["y"], node["y"] + sum(rows)))
    problems = []
    for index, first in enumerate(frames):
        for second in frames[index + 1:]:
            overlap = min(first[4], second[4]) - max(first[3], second[3])
            if overlap <= EPSILON:
                continue
            first_contains = first[3] <= second[3] + EPSILON and first[4] >= second[4] - EPSILON
            second_contains = second[3] <= first[3] + EPSILON and second[4] >= first[4] - EPSILON
            if not first_contains and not second_contains:
                problems.append(f"控制框 {first[0]} 与 {second[0]} 纵向相交但不是嵌套关系")
                continue
            parent, child = (first, second) if first_contains else (second, first)
            if parent[1] >= child[1] - EPSILON or parent[2] <= child[2] + EPSILON:
                problems.append(f"嵌套控制框 {parent[0]} 与 {child[0]} 共用或越过边框：父框应严格包住子框")
    return problems


class NativeSequenceAdapter:
    """按实际安装的 whiteboard-cli 0.2.13 导出建立版本化结构规则。"""

    name = ADAPTER_NAME
    converter = ("whiteboard-cli", "0.2.13")

    def __init__(self, raw_nodes):
        if not isinstance(raw_nodes, list):
            raise ValueError("原生导出缺少 nodes 数组")
        self.raw_nodes = raw_nodes
        self.by_id = {}
        for node in raw_nodes:
            if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"]:
                raise ValueError("原生节点缺少唯一 id")
            if node["id"] in self.by_id:
                raise ValueError(f"原生节点 id 重复：{node['id']}")
            self.by_id[node["id"]] = node
        self.origins = {}
        for node in raw_nodes:
            self._absolute_origin(node, set())

    def _absolute_origin(self, node, chain):
        identifier = node["id"]
        if identifier in self.origins:
            return self.origins[identifier]
        if identifier in chain:
            raise ValueError("原生父容器成环")
        x, y = node.get("x", 0), node.get("y", 0)
        if not _number(x) or not _number(y):
            raise ValueError(f"原生节点 {identifier} 缺少有效坐标")
        parent = self.by_id.get(node.get("parent_id"))
        if parent is not None:
            if parent.get("type") not in {"life_line", "group", "section"}:
                raise ValueError(f"原生节点 {identifier} 的父容器不受支持")
            px, py = self._absolute_origin(parent, chain | {identifier})
            x, y = x + px, y + py
        self.origins[identifier] = (x, y)
        return x, y

    def _actor_label(self, node):
        text = node.get("text", {}).get("text", "") if isinstance(node.get("text"), dict) else ""
        if text:
            return text
        for child in self.raw_nodes:
            if child.get("parent_id") == node["id"] and child.get("type") == "text_shape":
                return child.get("text", {}).get("text", "")
        return ""

    def _actors(self):
        actors = []
        for node in self.raw_nodes:
            if node.get("type") != "life_line":
                continue
            if not all(_number(node.get(key)) for key in ("x", "y", "width", "height")):
                raise ValueError(f"生命线 {node['id']} 几何不完整")
            lifeline = node.get("lifeline")
            if not isinstance(lifeline, dict) or not _number(lifeline.get("size")):
                raise ValueError(f"生命线 {node['id']} 缺少长度")
            x, y = self.origins[node["id"]]
            actors.append({"id": node["id"], "label": _clean(self._actor_label(node)),
                           "x": x, "y": y, "width": node["width"], "height": node["height"],
                           "bottom": y + node["height"] + lifeline["size"],
                           "actor": lifeline.get("type") == "actor_lifeline"})
        return actors

    def _point_actor(self, actors, x, y):
        hits = [actor for actor in actors if actor["x"] - 1e-6 <= x <= actor["x"] + actor["width"] + 1e-6
                and actor["y"] - 1e-6 <= y <= actor["bottom"] + 1e-6]
        return hits[0] if len(hits) == 1 else None

    def extract(self):
        """只解析此版本转换器的真实导出形状；未知字段组合失败而不是猜测。"""
        actors = self._actors()
        activations = []
        for node in self.raw_nodes:
            if node.get("type") != "activation":
                continue
            if not all(_number(node.get(key)) for key in ("x", "y", "width", "height")):
                raise ValueError(f"激活条 {node['id']} 几何不完整")
            parent = self.by_id.get(node.get("parent_id"))
            if parent is None or parent.get("type") != "life_line":
                raise ValueError(f"激活条 {node['id']} 没有绑定生命线")
            # 激活条坐标相对其生命线父容器，需叠加父容器绝对原点（含生命线自身的 y）。
            x, y = self.origins[node["id"]]
            activations.append({"id": node["id"], "actor_id": parent["id"], "y0": y, "y1": y + node["height"],
                                "x0": x, "x1": x + node["width"]})
        frames = []
        for node in self.raw_nodes:
            if node.get("type") != "combined_fragment":
                continue
            table = node.get("table")
            if not isinstance(table, dict) or not isinstance(table.get("meta"), dict) or not isinstance(table.get("cells"), list):
                raise ValueError(f"组合框 {node['id']} 缺少表格")
            meta = table["meta"]
            rows, cols = meta.get("row_sizes"), meta.get("col_sizes")
            if not isinstance(rows, list) or not isinstance(cols, list) or meta.get("col_num") != 1 or len(cols) != 1:
                raise ValueError(f"组合框 {node['id']} 不是受支持的单列结构")
            if not rows or any(not _number(row) or row <= 0 for row in rows) or not _number(node.get("y")):
                raise ValueError(f"组合框 {node['id']} 行高无效")
            cells = {(cell.get("row_index"), cell.get("col_index")): cell for cell in table["cells"] if isinstance(cell, dict)}
            def cell_text(row, column):
                value = cells.get((row, column), {}).get("text", {}).get("text", "")
                return value if isinstance(value, str) else ""
            kind = cell_text(1, 1).strip().lower()
            if kind not in {"alt", "opt", "loop", "par"}:
                raise ValueError(f"组合框 {node['id']} 类型不受支持：{kind or '空'}")
            branches = []
            for index in range(2, len(rows) + 1):
                label = cell_text(index, 1).strip()
                if label.startswith("[") and label.endswith("]"):
                    label = label[1:-1]
                branches.append(_clean(label))
            x, y = self.origins[node["id"]]
            frames.append({"id": node["id"], "kind": kind, "branches": tuple(branches), "y0": y, "y1": y + sum(rows)})
        messages = []
        for position, node in enumerate(self.raw_nodes):
            if node.get("type") != "connector":
                continue
            connector = node.get("connector")
            if not isinstance(connector, dict):
                raise ValueError(f"连线 {node['id']} 缺少 connector")
            parent = self.by_id.get(node.get("parent_id"))
            if parent is None:
                ox, oy = 0, 0
            elif parent.get("type") in {"life_line", "group", "section"}:
                ox, oy = self.origins[parent["id"]]
            else:
                raise ValueError(f"连线 {node['id']} 的父容器不受支持")
            start, end = connector.get("start", {}), connector.get("end", {})
            sx, sy = (start.get("position", {}).get("x"), start.get("position", {}).get("y"))
            ex, ey = (end.get("position", {}).get("x"), end.get("position", {}).get("y"))
            if not all(_number(value) for value in (sx, sy, ex, ey)):
                raise ValueError(f"连线 {node['id']} 端点不可测量")
            sx, sy, ex, ey = ox + sx, oy + sy, ox + ex, oy + ey
            from_actor, to_actor = self._point_actor(actors, sx, sy), self._point_actor(actors, ex, ey)
            if from_actor is None or to_actor is None:
                raise ValueError(f"连线 {node['id']} 端点不在哪条生命线上")
            if abs(sy - ey) > 1e-5 and abs(sx - ex) > 1e-5:
                raise ValueError(f"连线 {node['id']} 不是水平或垂直时序消息")
            if (abs(sy - ey) > 1e-5) != (from_actor["id"] == to_actor["id"]):
                raise ValueError(f"连线 {node['id']} 的方向不符合自调用或跨参与者消息")
            captions = connector.get("captions", {}).get("data", [])
            if not isinstance(captions, list) or any(not isinstance(item, dict) for item in captions):
                raise ValueError(f"连线 {node['id']} captions 无效")
            style = node.get("style", {}).get("border_style")
            if style not in {"solid", "dot"}:
                raise ValueError(f"连线 {node['id']} 线型不受支持")
            messages.append({"id": node["id"], "order": position,
                             "sender": from_actor["label"], "receiver": to_actor["label"],
                             "sender_id": from_actor["id"], "receiver_id": to_actor["id"],
                              "x0": min(sx, ex), "x1": max(sx, ex),
                              "end_x": ex, "start_x": sx,
                             "captions": tuple(_clean(item.get("text", "")) for item in captions),
                             "y": (sy + ey) / 2, "x": min(sx, ex), "dotted": style == "dot",
                             "leftward": ex < sx,
                             "open_arrow": end.get("arrow_style") == "line_arrow",
                             "start_arrow": start.get("arrow_style"), "end_arrow": end.get("arrow_style")})
        messages.sort(key=lambda message: (round(message["y"], 5), message["order"]))
        frames.sort(key=lambda frame: (round(frame["y0"], 5), round(frame["y1"], 5)))
        return actors, activations, frames, messages


def native_sequence_report(mermaid, raw_nodes, *, require_edge_padding=True, unified_style=False):
    """对比同一张已验收时序图的期望结构与此版本转换器的实际输出。"""
    try:
        expected = sequence_expectation(mermaid)
        actors, activations, frames, messages = NativeSequenceAdapter(raw_nodes).extract()
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return ValidationReport((RuleResult("native.adapter_structure", False, str(exc)),))
    rules = [RuleResult("native.adapter_version", True, ADAPTER_NAME)]
    actual_kinds = Counter("actor" if actor["actor"] else "participant" for actor in actors)
    expected_kinds = Counter("actor" if is_actor else "participant" for _, (_, is_actor) in expected["participants"])
    expected_labels = Counter(label for _, (label, _) in expected["participants"])
    actual_labels = Counter(actor["label"] for actor in actors)
    participants_match = actual_labels == expected_labels and actual_kinds == expected_kinds
    rules.append(RuleResult("native.participants", participants_match,
                            "生命线身份与角色一致" if participants_match else
                            f"生命线身份或参与者角色发生变化：期望 {dict(expected_labels)} {dict(expected_kinds)}，实际 {dict(actual_labels)} {dict(actual_kinds)}"))
    activated_actor_ids = {activation["actor_id"] for activation in activations}
    missing_activation = sorted(actor["label"] for actor in actors if actor["id"] not in activated_actor_ids)
    rules.append(RuleResult("native.participant_activation", not missing_activation,
                            "所有声明参与者（含 actor）都有激活条" if not missing_activation else
                            f"以下参与者没有激活条：{'、'.join(missing_activation)}"))
    actual_frames = [(frame["kind"], frame["branches"]) for frame in frames]
    rules.append(RuleResult("native.control_frames", actual_frames == expected["frames"],
                            "分支、循环与并行关系保持" if actual_frames == expected["frames"] else f"控制框期望 {expected['frames']}，实际 {actual_frames}"))
    # 消息按 y 排序，同 y 时按转换器节点顺序；真实 0.2.13 对同一行的节点顺序
    # 并不总是 Mermaid 语句顺序，故以排序后的语句顺序对照，而不是节点数组原始顺序。
    if len(messages) != len(expected["messages"]):
        rules.append(RuleResult("native.message_sequence", False, f"消息数 {len(messages)} 与已验收的 {len(expected['messages'])} 不一致；实际 id={[m['id'] for m in messages]}"))
    else:
        for index, (actual, wanted) in enumerate(zip(messages, expected["messages"]), 1):
            caption = actual["captions"][0] if len(actual["captions"]) == 1 else "\n".join(actual["captions"])
            problems = []
            if (actual["sender"], actual["receiver"]) != (wanted["sender"], wanted["receiver"]):
                problems.append(f"方向 {actual['sender']}→{actual['receiver']}，期望 {wanted['sender']}→{wanted['receiver']}")
            if caption != wanted["caption"]:
                problems.append(f"标签 {caption!r}，期望 {wanted['caption']!r}")
            if not unified_style and actual["dotted"] != wanted["dotted"]:
                problems.append("实虚线发生变化")
            if actual["start_arrow"] != "none" or actual["end_arrow"] not in {"triangle_arrow", "line_arrow"}:
                problems.append("存在非预期箭头")
            rules.append(RuleResult("native.message_sequence", not problems,
                                    f"消息 {index} {actual['id']}：{'；'.join(problems)}" if problems else f"消息 {index} {actual['id']}：方向、标签与箭头一致"))
    if unified_style:
        style_problems = sequence_style_problems(raw_nodes)
        rules.append(RuleResult("native.sequence_style", not style_problems,
                                "；".join(style_problems) or "统一参考视觉：黑色窄实线、14px 深色文字、连线文字压线居中"))
        language_problems = sequence_language_problems(raw_nodes)
        rules.append(RuleResult("native.business_language", not language_problems,
                                "；".join(language_problems) or "可见文字使用业务语言；完整 HTTP 方法与路径保留"))
        frame_problems = native_frame_geometry_problems(raw_nodes)
        rules.append(RuleResult("native.frame_nesting", not frame_problems,
                                "；".join(frame_problems) or "嵌套控制框逐层外扩，父子边框不共用边线"))

    # 激活覆盖的真实几何模型：激活条 y0<=消息 y<=y1。与游标期望逐条比对，
    # 同时用同一实际覆盖校验端点必须落在所属参与者的激活条上。
    actual_covered = []
    for activation in activations:
        label = next((actor["label"] for actor in actors if actor["id"] == activation["actor_id"]), "")
        covered_indices = tuple(index for index, message in enumerate(messages)
                                if activation["y0"] - EPSILON <= message["y"] <= activation["y1"] + EPSILON)
        actual_covered.append((label, covered_indices))
    expected_covered = sorted((label, tuple(range(first, end + 1)) if first <= end else ())
                              for label, first, end in expected["activation_spans"])
    rules.append(RuleResult("native.activation_spans", sorted(actual_covered) == expected_covered,
                            f"激活覆盖的消息跨度期望 {expected_covered}，实际 {sorted(actual_covered)}"))

    endpoint_problems, lane_problems = [], []
    for index, (actual, wanted) in enumerate(zip(messages, expected["messages"]), 1):
        # 所有参与者（包括 actor）在每条消息的发送端和接收端都必须有激活条。
        for actor_id in dict.fromkeys((actual["sender_id"], actual["receiver_id"])):
            if not any(activation["actor_id"] == actor_id
                       and activation["y0"] - EPSILON <= actual["y"] <= activation["y1"] + EPSILON
                       for activation in activations):
                endpoint_problems.append(f"消息 {index} {actual['id']} 的端点未落在所属生命线的激活条上")
        for activation in activations:
            if activation["actor_id"] in {actual["sender_id"], actual["receiver_id"]}:
                continue
            overlap = (activation["y0"] + EPSILON < actual["y"] <= activation["y1"] + EPSILON
                       and max(activation["x0"], actual["x0"]) + EPSILON < min(activation["x1"], actual["x1"]) - EPSILON)
            if overlap:
                lane_problems.append(f"消息 {index} {actual['id']} 被中间参与者激活条 {activation['id']} 遮挡；请分段激活")
    rules.append(RuleResult("native.activation_endpoints", not endpoint_problems,
                            "；".join(endpoint_problems) or "激活区间内消息端点均覆盖所属生命线"))
    rules.append(RuleResult("native.cross_lane_activation", not lane_problems,
                            "；".join(lane_problems) or "跨列连线未被中间激活条遮挡"))

    # 同一生命线内任意两条激活条的 x、y 区间都真实相交时判失败：既覆盖 Mermaid
    # 同 alias 的重复/嵌套窗口，也覆盖归一化把相邻条向外扩后相撞。检查全部条对，
    # 不只看最顶或相邻条；首尾相接和 EPSILON 内的浮点回读噪声不算重叠。
    overlap_problems = []
    actor_labels = {actor["id"]: actor["label"] for actor in actors}
    for index, first in enumerate(activations):
        for second in activations[index + 1:]:
            if first["actor_id"] != second["actor_id"]:
                continue
            x_overlap = min(first["x1"], second["x1"]) - max(first["x0"], second["x0"])
            y_overlap = min(first["y1"], second["y1"]) - max(first["y0"], second["y0"])
            if x_overlap > EPSILON and y_overlap > EPSILON:
                actor_id = first["actor_id"]
                overlap_problems.append(
                    f"生命线 {actor_labels.get(actor_id, actor_id)}（{actor_id}）内激活条 "
                    f"{first['id']} 与 {second['id']} 重叠：x 重叠 {x_overlap:g}，y 重叠 {y_overlap:g}")
    rules.append(RuleResult("native.activation_overlap", not overlap_problems,
                            "；".join(overlap_problems) or f"同一生命线内的激活条均不重叠（EPSILON={EPSILON:g}）"))

    if require_edge_padding:
        # 长度检查针对覆盖消息的激活条。自调用后的转换器短条可能没有消息覆盖，
        # 那不是可人为改变的业务跨度，不能用“最小高度”把它拉伸成新的覆盖。
        # 与首尾留白一样，这个规则检查归一化后的交付稿，不要求原始转换稿。
        height_problems = []
        for activation in activations:
            if any(activation["y0"] - EPSILON <= message["y"] <= activation["y1"] + EPSILON
                   for message in messages):
                height = activation["y1"] - activation["y0"]
                if height < ACTIVATION_MIN_HEIGHT - EPSILON:
                    height_problems.append(f"{activation['id']} 高度 {height:g}，期望至少 {ACTIVATION_MIN_HEIGHT:g}")
        rules.append(RuleResult("native.activation_min_height", not height_problems,
                                "；".join(height_problems) or "覆盖消息的激活条均有最小可读高度"))

        # 首尾留白：每块覆盖首消息的激活条上缘位于首消息上方 20，每块覆盖末消息的
        # 激活条下缘位于末消息下方 20；只看整体最上/最下边界会放过只扩了其中一条、
        # 其余仍贴边的坏图，所以逐条检查首尾覆盖块，中间激活条不受此规则约束。
        if not activations or not messages:
            gaps_ok, detail = False, "没有可检查首尾留白的激活条或消息"
        else:
            first_y, last_y = messages[0]["y"], messages[-1]["y"]
            top_gap = first_y - min(activation["y0"] for activation in activations)
            bottom_gap = max(activation["y1"] for activation in activations) - last_y
            padding_problems = []
            for activation in activations:
                if activation["y0"] - EPSILON <= first_y <= activation["y1"] + EPSILON:
                    gap = first_y - activation["y0"]
                    if abs(gap - ACTIVATION_EDGE_PADDING) > EPSILON:
                        padding_problems.append(
                            f"{activation['id']} 上缘留白 {gap:g}，期望 {ACTIVATION_EDGE_PADDING:g}")
                if activation["y0"] - EPSILON <= last_y <= activation["y1"] + EPSILON:
                    gap = activation["y1"] - last_y
                    if abs(gap - ACTIVATION_EDGE_PADDING) > EPSILON:
                        padding_problems.append(
                            f"{activation['id']} 下缘留白 {gap:g}，期望 {ACTIVATION_EDGE_PADDING:g}")
            gaps_ok = not padding_problems
            detail = ("；".join(padding_problems) if padding_problems else
                      f"首尾留白期望各 {ACTIVATION_EDGE_PADDING:g}，实际首 {top_gap}、尾 {bottom_gap}")
        rules.append(RuleResult("native.activation_edge_padding", gaps_ok, detail))

    return ValidationReport(tuple(rules))


def normalize_activation_edges(raw_nodes, *, padding=ACTIVATION_EDGE_PADDING,
                               min_height=ACTIVATION_MIN_HEIGHT):
    """调整原生激活条的可读边界，不改变其业务消息覆盖。

    覆盖首条/末条消息的激活条分别向外留 padding；覆盖消息的激活条不足
    min_height 时，把不足部分向外扩展。没有消息覆盖的转换器短条保持原样，
    例如自调用后的短激活不能被拉成长条去吞并后续消息。原始转换稿必须保留，
    本函数返回新列表；重复执行不叠加扩展。归一化不得让同一生命线上原本
    不重叠的激活条新增 y 重叠；没有满足全部约束的边界时抛出 ValueError。
    """
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    if not _number(padding) or padding <= 0:
        raise ValueError("padding 必须是正的有限数值")
    if not _number(min_height) or min_height <= 0:
        raise ValueError("min_height 必须是正的有限数值")
    output = json.loads(json.dumps(raw_nodes, ensure_ascii=False))
    by_id = {node.get("id"): node for node in output if isinstance(node, dict)}
    actors, activations, _, messages = NativeSequenceAdapter(output).extract()
    if not activations or not messages:
        return output, {"padding": padding, "min_height": min_height, "changed": 0,
                        "first_message_y": None, "last_message_y": None}
    first_y, last_y = messages[0]["y"], messages[-1]["y"]
    changed = 0
    actor_labels = {actor["id"]: actor["label"] for actor in actors}
    current_bounds = {activation["id"]: (activation["y0"], activation["y1"]) for activation in activations}

    def y_overlap(first, first_bounds, second, second_bounds):
        """与 native.activation_overlap 相同口径：同生命线、x 与 y 均真实相交。"""
        if first["actor_id"] != second["actor_id"]:
            return False
        x_overlap = min(first["x1"], second["x1"]) - max(first["x0"], second["x0"])
        return x_overlap > EPSILON and min(first_bounds[1], second_bounds[1]) - max(
            first_bounds[0], second_bounds[0]) > EPSILON

    # 原始转换稿中已经存在的同列重叠属于源码级重复/嵌套窗口，本函数不负责消除，
    # 仍由 native.activation_overlap 门禁拒绝；但归一化不得制造任何新的重叠条对。
    original_overlaps = set()
    for index, first in enumerate(activations):
        for second in activations[index + 1:]:
            if y_overlap(first, current_bounds[first["id"]], second, current_bounds[second["id"]]):
                original_overlaps.add(frozenset((first["id"], second["id"])))

    def coverage(y0, y1):
        return tuple(message["id"] for message in messages if y0 - EPSILON <= message["y"] <= y1 + EPSILON)

    def new_occlusions(activation, y0, y1):
        return {
            message["id"] for message in messages
            if activation["actor_id"] not in {message["sender_id"], message["receiver_id"]}
            and y0 + EPSILON < message["y"] <= y1 + EPSILON
            and max(activation["x0"], message["x0"]) + EPSILON < min(activation["x1"], message["x1"]) - EPSILON
        }

    for activation in activations:
        node = by_id[activation["id"]]
        y0, y1 = activation["y0"], activation["y1"]
        original_coverage = coverage(y0, y1)
        if not original_coverage:
            continue
        covered = [message["y"] for message in messages if message["id"] in original_coverage]
        covered_first, covered_last = min(covered), max(covered)
        covers_first = abs(covered_first - first_y) <= EPSILON
        covers_last = abs(covered_last - last_y) <= EPSILON
        # 候选包含“向上、向下、向两侧”三种最小扩展；均不得吞并相邻消息。
        starts = {first_y - padding} if covers_first else {
            covered_first - padding, covered_last + padding - min_height}
        ends = {last_y + padding} if covers_last else {
            covered_last + padding, covered_first - padding + min_height}
        original_occlusions = new_occlusions(activation, y0, y1)
        valid = sorted(
            (candidate for candidate in ((top, bottom) for top in starts for bottom in ends)
             if candidate[1] - candidate[0] >= min_height - EPSILON
             and coverage(*candidate) == original_coverage
             and new_occlusions(activation, *candidate) <= original_occlusions),
            key=lambda candidate: (candidate[1] - candidate[0] - min_height,
                                   abs(candidate[0] - y0) + abs(candidate[1] - y1)))
        if not valid:
            raise ValueError(f"激活条 {activation['id']} 没有满足首尾留白、覆盖不变且无新增遮挡的补高方案")
        # 已满足全部约束的边界保持不变，保证归一化幂等（也不会在二次执行时
        # 因为邻居已移动而改选另一个同样合法的边界）。
        if any(abs(top - y0) <= EPSILON and abs(bottom - y1) <= EPSILON for top, bottom in valid) and not any(
            other["id"] != activation["id"]
            and frozenset((activation["id"], other["id"])) not in original_overlaps
            and y_overlap(activation, (y0, y1), other, current_bounds[other["id"]])
            for other in activations
        ):
            continue
        conflicts = set()
        safe = []
        for candidate in valid:
            blocked = [
                other["id"] for other in activations
                if other["id"] != activation["id"]
                and frozenset((activation["id"], other["id"])) not in original_overlaps
                and y_overlap(activation, candidate, other, current_bounds[other["id"]])
            ]
            if blocked:
                conflicts.update(blocked)
            else:
                safe.append(candidate)
        if not safe:
            label = actor_labels.get(activation["actor_id"], activation["actor_id"])
            raise ValueError(
                f"激活条 {activation['id']}（生命线 {label}（{activation['actor_id']}））"
                f"没有满足首尾留白、覆盖不变、无新增遮挡且不与同生命线激活条新增重叠的补高方案；"
                f"冲突激活条：{'、'.join(sorted(conflicts))}")
        new_y0, new_y1 = safe[0]
        current_bounds[activation["id"]] = (new_y0, new_y1)
        if abs(new_y0 - y0) > EPSILON or abs(new_y1 - y1) > EPSILON:
            node["y"] = node.get("y", 0) + (new_y0 - y0)
            node["height"] = node.get("height", 0) + (new_y1 - y1) - (new_y0 - y0)
            changed += 1
    return output, {"padding": padding, "min_height": min_height, "changed": changed,
                    "first_message_y": first_y, "last_message_y": last_y}


def normalize_sequence_arrow_styles(mermaid, raw_nodes):
    """统一使用原生线性箭头，避免三角箭头尾部越过接收方激活条。"""
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    expected = sequence_expectation(mermaid)["messages"]
    messages = NativeSequenceAdapter(raw_nodes).extract()[3]
    if len(expected) != len(messages):
        raise ValueError("箭头适配前的消息数量不一致")
    output = json.loads(json.dumps(raw_nodes, ensure_ascii=False))
    by_id = {node.get("id"): node for node in output if isinstance(node, dict)}
    changed = 0
    for wanted, actual in zip(expected, messages):
        node = by_id[actual["id"]]
        if (actual["sender"], actual["receiver"], actual["captions"]) != (
                wanted["sender"], wanted["receiver"], (wanted["caption"],)):
            raise ValueError(f"箭头适配前的消息不一致：{actual['id']}")
        arrow = node["connector"]["end"]["arrow_style"]
        if arrow not in {"triangle_arrow", "line_arrow"}:
            raise ValueError(f"消息 {actual['id']} 的原始箭头类型不符合转换器契约")
        if arrow == "triangle_arrow":
            node["connector"]["end"]["arrow_style"] = "line_arrow"
            changed += 1
    return output, {"changed": changed, "arrow_style": "line_arrow"}


def normalize_sequence_styles(raw_nodes):
    """把时序图统一为参考的飞书视觉：黑色窄线、14px 深色文字、连线文字压线居中。

    只改颜色/线型/字号/连线文字位置，不改文字、方向、坐标、跨度、控制框几何。
    虚线在参考中不存在，返回语义由 Mermaid 的返回箭头保留。
    """
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    output = json.loads(json.dumps(raw_nodes, ensure_ascii=False))
    counts = {"connectors": 0, "captions": 0, "notes": 0, "lifelines": 0,
              "activations": 0, "frames": 0, "texts": 0}
    for node in output:
        if not isinstance(node, dict):
            continue
        kind = node.get("type")
        style = node.get("style")
        if isinstance(style, dict):
            if kind == "connector":
                style["border_color"] = STYLE_BLACK
                style["border_style"] = "solid"
                style["border_width"] = "narrow"
                counts["connectors"] += 1
            elif kind == "life_line":
                style["border_color"] = STYLE_BLACK
                style["border_width"] = "narrow"
                style["border_style"] = "solid"
                style["fill_color"] = STYLE_LIFELINE_FILL
                counts["lifelines"] += 1
            elif kind == "activation":
                style["border_color"] = STYLE_BLACK
                style["border_width"] = "narrow"
                style["border_style"] = "solid"
                style["fill_color"] = STYLE_ACTIVATION_FILL
                counts["activations"] += 1
            elif kind == "composite_shape":
                style["border_color"] = STYLE_BLACK
                style["border_width"] = "narrow"
                style["border_style"] = "solid"
                style["fill_color"] = STYLE_NOTE_FILL
                counts["notes"] += 1
            elif kind == "combined_fragment":
                style["border_color"] = STYLE_BLACK
                style["border_width"] = "narrow"
                style["border_style"] = "solid"
                table = node.get("table") or {}
                meta = table.get("meta") or {}
                meta_style = meta.setdefault("style", {})
                meta_style["border_color"] = STYLE_BLACK
                meta_style["border_width"] = "narrow"
                meta_style["border_style"] = "solid"
                for cell in table.get("cells", []) or []:
                    if isinstance(cell, dict):
                        cell_text = cell.get("text")
                        if isinstance(cell_text, dict):
                            cell_text["text_color"] = STYLE_TEXT
                            cell_text["font_size"] = STYLE_LABEL_FONT_SIZE
                            cell_text["font_weight"] = "regular"
                counts["frames"] += 1
        if kind in {"connector", "composite_shape", "life_line", "text_shape"}:
            text = node.get("text")
            if isinstance(text, dict):
                text["text_color"] = STYLE_TEXT
                if kind != "connector":
                    text["font_size"] = STYLE_LABEL_FONT_SIZE
                    text["font_weight"] = "regular"
                    counts["texts"] += 1
        if kind == "connector":
            connector = node.get("connector")
            if isinstance(connector, dict):
                connector["caption_position_type"] = 0
                connector["caption_position"] = 0.5
                for caption in connector.get("captions", {}).get("data", []) or []:
                    if isinstance(caption, dict):
                        caption["font_size"] = STYLE_MESSAGE_FONT_SIZE
                        caption["font_weight"] = "regular"
                        caption["text_color"] = STYLE_TEXT
                        caption["horizontal_align"] = "center"
                        counts["captions"] += 1
    return output, counts


def sequence_style_problems(raw_nodes):
    """检查原生节点是否已统一为参考视觉；只判样式，不改变结构验收结论。"""
    problems = []
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        kind = node.get("type")
        style = node.get("style") or {}
        if kind == "connector":
            if style.get("border_style") != "solid":
                problems.append(f"{node.get('id')} 不是实线")
            if style.get("border_color") != STYLE_BLACK or style.get("border_width") != "narrow":
                problems.append(f"{node.get('id')} 不是黑色窄线")
            connector = node.get("connector") or {}
            if (connector.get("start") or {}).get("arrow_style") != "none" or (
                    connector.get("end") or {}).get("arrow_style") != "line_arrow":
                problems.append(f"{node.get('id')} 不是单一末端 line_arrow")
            if connector.get("caption_position_type") != 0 or connector.get("caption_position") != 0.5:
                problems.append(f"{node.get('id')} 的连线文字不是压线居中")
            for caption in connector.get("captions", {}).get("data", []) or []:
                if caption.get("font_size") != STYLE_MESSAGE_FONT_SIZE:
                    problems.append(f"{node.get('id')} 的连线文字不是 {STYLE_MESSAGE_FONT_SIZE}px")
                if caption.get("text_color") != STYLE_TEXT:
                    problems.append(f"{node.get('id')} 的连线文字颜色不是 {STYLE_TEXT}")
                if caption.get("font_weight") != "regular":
                    problems.append(f"{node.get('id')} 的连线文字不是 regular")
                if caption.get("horizontal_align") != "center":
                    problems.append(f"{node.get('id')} 的连线文字不是居中")
        elif kind in {"life_line", "activation", "composite_shape"}:
            if (style.get("border_color") != STYLE_BLACK or style.get("border_width") != "narrow"
                    or style.get("border_style") != "solid"):
                problems.append(f"{node.get('id')} 不是黑色窄边")
            expected = {"life_line": STYLE_LIFELINE_FILL, "activation": STYLE_ACTIVATION_FILL,
                        "composite_shape": STYLE_NOTE_FILL}[kind]
            if style.get("fill_color") != expected:
                problems.append(f"{node.get('id')} 的填充色不是 {expected}")
        elif kind == "combined_fragment":
            meta_style = (node.get("table") or {}).get("meta", {}).get("style") or {}
            if (style.get("border_color") != STYLE_BLACK or style.get("border_width") != "narrow"
                    or meta_style.get("border_color") != STYLE_BLACK
                    or meta_style.get("border_width") != "narrow"
                    or meta_style.get("border_style") != "solid"):
                problems.append(f"{node.get('id')} 的控制框不是黑色窄线")
            for cell in (node.get("table") or {}).get("cells", []) or []:
                cell_text = cell.get("text") if isinstance(cell, dict) else None
                if isinstance(cell_text, dict) and (
                        cell_text.get("font_size") != STYLE_LABEL_FONT_SIZE
                        or cell_text.get("font_weight") != "regular"
                        or cell_text.get("text_color") != STYLE_TEXT):
                    problems.append(f"{node.get('id')} 的控制框文字不是 14px regular 深色")
        if kind in {"life_line", "composite_shape", "text_shape"}:
            text = node.get("text")
            if isinstance(text, dict):
                if text.get("font_size") != STYLE_LABEL_FONT_SIZE:
                    problems.append(f"{node.get('id')} 的文字不是 {STYLE_LABEL_FONT_SIZE}px")
                if text.get("text_color") != STYLE_TEXT:
                    problems.append(f"{node.get('id')} 的文字颜色不是 {STYLE_TEXT}")
                if text.get("font_weight") != "regular":
                    problems.append(f"{node.get('id')} 的文字不是 regular")
    return problems
