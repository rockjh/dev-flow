"""Mermaid 布局测试用的假渲染结果；只替换外部进程边界，不绕过报告契约。

真实 ``mmdc + Chrome`` 冒烟由带 ``mermaid`` 与 ``integration`` 标记的少量测试承担。
这里的报告与 ``toolkit.core.mermaid._verify_report`` 的输入契约一致：若生产代码换了
报告结构，使用该结果的消费方测试会失败；几何或渲染失败也通过同一份报告传播。
"""
from __future__ import annotations

from hashlib import sha256
import json

MERMAID_VERSION = "12.0.0"
INSPECTOR_SHA256 = "b" * 64
DEFAULT_FINGERPRINT = "a" * 64
GEOMETRY_FIELDS = ("collisions", "text_overlaps", "clipped_text", "small_text")


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def layout_report(diagrams, *, fingerprint=DEFAULT_FINGERPRINT, failed=(), render_errors=None):
    """按 inspect_layout 的真实返回契约造一份批次报告。

    ``diagrams`` 是传入渲染器的 ``[{"id": ..., "diagram": ...}, ...]`` 批次；
    ``failed`` 中的图带非空的 ``collisions``/``text_overlaps``，用于验证消费方确实把
    几何失败传成了对外失败，而不只是检查批次布尔值。``render_errors`` 模拟 Mermaid
    解析失败：该图 ``passed=False`` 且没有几何列表。
    """
    failed = set(failed)
    render_errors = dict(render_errors or {})
    content = (json.dumps(diagrams, ensure_ascii=False) + "\n").encode()
    rows = []
    for item in diagrams:
        identity, source = item["id"], item["diagram"]
        row = {
            "id": identity,
            "hash": _sha(MERMAID_VERSION + "\0" + source),
            "diagram_sha256": _sha(source),
            "passed": identity not in failed and identity not in render_errors,
            **{name: [] for name in GEOMETRY_FIELDS},
        }
        if identity in failed:
            row["collisions"] = [{"text": "业务条件", "kind": "text-line"}]
            row["text_overlaps"] = [{"text": "订单处理", "kind": "text-overlap"}]
        if identity in render_errors:
            row["render_error"] = render_errors[identity]
        rows.append(row)
    return {
        "mermaid_version": MERMAID_VERSION,
        "fingerprint": fingerprint,
        "inspector_sha256": INSPECTOR_SHA256,
        "input_sha256": sha256(content).hexdigest(),
        "passed": all(row["passed"] for row in rows),
        "results": rows,
    }


def make_renderer(*, fingerprint=DEFAULT_FINGERPRINT, failed=(), render_errors=None):
    """造一个 inspect_layout / layout._render 的假实现并记录每批实际输入。"""
    calls = []

    def render(working, diagrams):
        calls.append({"working": working, "diagrams": [dict(row) for row in diagrams]})
        return layout_report(diagrams, fingerprint=fingerprint, failed=failed, render_errors=render_errors)

    render.calls = calls
    return render


def verify_report(report, diagrams):
    """让伪造结果先通过真实报告的校验契约，避免假数据本身不合法造成假绿。"""
    from toolkit.core.mermaid import _verify_report

    content = (json.dumps(diagrams, ensure_ascii=False) + "\n").encode()
    reference = {key: report[key] for key in ("mermaid_version", "fingerprint", "inspector_sha256")}
    _verify_report(report, diagrams, content, reference)
    return report
