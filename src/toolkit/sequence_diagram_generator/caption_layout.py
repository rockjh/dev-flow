"""检测原生导出中连线文案的碎片化折行；只读节点，不修改导出或重新渲染。"""
from __future__ import annotations

from ..core.sequence import TEXT_WRAP_WIDTH, display_width

# 两条规则只识别机械拆词的明显特征，正常的三行文案不因行数本身被拦下。
ORPHAN_LINE_MIN_LINES = 3
ORPHAN_LINE_MAX_WIDTH = 2
NARROW_COLUMN_MIN_LINES = 4
# 32 显示单位的预算下，最宽 12 仍折成 4 行以上，说明可用列宽远低于预算。
NARROW_COLUMN_MAX_WIDTH = 12
_WRAP_HINT = "请调整参与者顺序、缩短文案，或在语义边界用 <br/> 重排；不要逐字硬折行"


def caption_wrap_problems(raw_nodes):
    """返回每条碎片化折行 caption 的中文问题说明；无问题返回空列表。

    raw_nodes 必须是 NativeSequenceAdapter 接受的原始导出节点 list，其他输入抛出
    ValueError。逐条检查 connector.captions.data 里的 caption，空文本忽略，同一条
    caption 只报一次。按 "\\n" 分行，忽略空行（含行尾空行），显示宽度按 strip 前的
    原行计算；纯空白行不算文案行，也不参与行数或宽度判定。
    """
    if not isinstance(raw_nodes, list):
        raise ValueError("原生导出缺少 nodes 数组")
    problems = []
    for node in raw_nodes:
        if not isinstance(node, dict) or node.get("type") != "connector":
            continue
        connector = node.get("connector")
        if not isinstance(connector, dict):
            continue
        captions = connector.get("captions")
        data = captions.get("data") if isinstance(captions, dict) else None
        if not isinstance(data, list):
            continue
        identifier = node.get("id", "节点")
        for caption in data:
            if not isinstance(caption, dict):
                continue
            text = caption.get("text", "")
            if not isinstance(text, str):
                continue
            lines = [line for line in text.split("\n") if line.strip()]
            if not lines:
                continue
            widths = [display_width(line) for line in lines]
            reasons = []
            if len(lines) >= ORPHAN_LINE_MIN_LINES and min(widths) <= ORPHAN_LINE_MAX_WIDTH:
                reasons.append(f"孤字行（{len(lines)} 行中出现宽度 ≤ {ORPHAN_LINE_MAX_WIDTH} 的单字或短标点行）")
            if len(lines) >= NARROW_COLUMN_MIN_LINES and max(widths) <= NARROW_COLUMN_MAX_WIDTH:
                reasons.append(f"窄列塌缩（{len(lines)} 行且最宽仅 {max(widths)}，≤ {NARROW_COLUMN_MAX_WIDTH} 显示单位）")
            if reasons:
                problems.append(
                    f"连线 {identifier} 的 caption 碎片化折行：共 {len(lines)} 行，"
                    f"各行显示宽度 {widths}（预算 {TEXT_WRAP_WIDTH}）；命中 {'、'.join(reasons)}。{_WRAP_HINT}"
                )
    return problems
