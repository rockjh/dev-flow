"""为 biz-flow 的顶部预激活保留 Mermaid 原生顶部间距。

Mermaid 12 的显式 activate 从参与者生命线顶端立即绘制；在首个实际语句前
出现 activate 时，激活条会紧贴参与者框底。这里只调整生成输出的 Mermaid
结构：用 Mermaid 原生透明背景块包住整张图，让渲染器自己为顶部留出空间。
不移动消息、控制块、注释或激活语句，也不修改样式、字号和业务语义。
"""
from __future__ import annotations

import json
import math
import re

# 与常规“消息后 activate”在默认 boxMargin=12 时的顶部留白同量级。
HEADROOM_TARGET = 60.0
MAX_HEADROOM_LAYERS = 12
TRANSPARENT_RECT = "rect rgba(0, 0, 0, 0)"
_ACTIVATE = re.compile(r"^activate\s+\w+\s*$")
_DECLARATION = re.compile(r"^(?:participant|actor)\s+")
_MARKER = re.compile(r"^%% devflow:activation-headroom layers=(\d+)\s*$")


def _headroom_layers(lines):
    """按 Mermaid 配置计算达到目标间距所需的最少透明背景层数。"""
    directives = [line.strip() for line in lines if line.strip().startswith("%%{init:")]
    if not directives:
        box_margin = 10.0  # Mermaid 序列图默认值
    else:
        if len(directives) != 1 or not directives[0].endswith("%%"):
            raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: expected one single-line Mermaid init directive")
        payload = directives[0][len("%%{init:"):-2].strip()
        try:
            config, end = json.JSONDecoder().raw_decode(payload)
        except ValueError as exc:
            raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: invalid Mermaid init JSON") from exc
        if payload[end:].strip() != "}" or not isinstance(config, dict) or not isinstance(config.get("sequence", {}), dict):
            raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: invalid Mermaid sequence init")
        box_margin = config.get("sequence", {}).get("boxMargin", 10)
    if isinstance(box_margin, bool) or not isinstance(box_margin, (int, float)) or not math.isfinite(box_margin) or box_margin <= 0:
        raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: positive finite boxMargin is required")
    layers = math.ceil(HEADROOM_TARGET / (2 * box_margin))
    if layers > MAX_HEADROOM_LAYERS:
        raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: boxMargin is too small to establish headroom safely")
    return layers


def _first_semantic_line(lines):
    """返回首个实际业务语句索引；跳过头部、声明和全部注释。"""
    for index, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("%%") or line in {"sequenceDiagram", "autonumber"}:
            continue
        if _DECLARATION.match(line):
            continue
        return index, line
    return None, None


def add_preactivation_headroom(diagram: str) -> str:
    """给顶部存在预激活的序列图增加原生透明背景层；其余输入原样返回。

    只处理生成器输出的 Mermaid 子集；遇到已存在的背景块或无法安全包住的
    结构时抛出稳定错误码，绝不返回结构不完整的图。
    """
    text = str(diagram)
    lines = text.splitlines()
    if any(_MARKER.fullmatch(line.strip()) for line in lines):
        return text
    _, first = _first_semantic_line(lines)
    if first is None or not _ACTIVATE.fullmatch(first):
        return text
    # 已有背景块的输入不在本函数职责内，交由校验器判断；不猜测其语义。
    if any(line.strip().startswith(("rect ", "box ")) for line in lines):
        raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: input already contains rect/box background blocks")
    anchor = next((index for index, line in enumerate(lines) if line.strip() == "autonumber"), None)
    if anchor is None:
        raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: missing autonumber anchor")
    layers = _headroom_layers(lines)
    output = list(lines)
    output[anchor + 1:anchor + 1] = [
        f"%% devflow:activation-headroom layers={layers}", *([TRANSPARENT_RECT] * layers)]
    output.extend(["end"] * layers)
    result = "\n".join(output) + ("\n" if text.endswith(("\n", "\r")) else "")
    from ..core.sequence import validate_sequence

    errors = validate_sequence(result)
    if errors:
        raise ValueError("BUSINESS_ACTIVATION_HEADROOM_UNSAFE: " + "; ".join(errors[:5]))
    return result
