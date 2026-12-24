"""布局共享入口校验整批身份并回收超时进程。"""
from __future__ import annotations

import copy
from hashlib import sha256
import os
import subprocess
import sys

import pytest

from toolkit.core.mermaid import GEOMETRY_FIELDS, MermaidRuntimeError, _run, _verify_report
from mermaid_render_stub import layout_report, verify_report


def test_layout_report_rejects_changed_ids_environment_and_geometry():
    def digest(value):
        return sha256(value).hexdigest()

    inputs = [{"id": "甲", "diagram": "abc"}, {"id": "乙", "diagram": "xyz"}]
    content = b"fixture"
    reference = {"mermaid_version": "12.0.0", "fingerprint": "runtime", "inspector_sha256": "inspector"}
    report = {**reference, "input_sha256": digest(content), "passed": True, "results": [
        dict(id=row["id"], hash=digest(("12.0.0\0" + row["diagram"]).encode()),
             diagram_sha256=digest(row["diagram"].encode()), passed=True,
             **{name: [] for name in GEOMETRY_FIELDS}) for row in inputs
    ]}
    _verify_report(report, inputs, content, reference)
    for key, value in (("fingerprint", "other"), ("input_sha256", "other"), ("results", report["results"][::-1])):
        with pytest.raises(ValueError):
            _verify_report({**report, key: value}, inputs, content, reference)
    modified = copy.deepcopy(report)
    modified["results"][0]["collisions"] = [{"text": "压线"}]
    with pytest.raises(ValueError, match="不完整或矛盾"):
        _verify_report(modified, inputs, content, reference)


def test_fake_layout_reports_cover_pass_geometry_failure_and_render_error():
    """假渲染器本身先过真实报告契约，几何/渲染失败仍是合法的 inspect_layout 结果。"""
    inputs = [{"id": "通过", "diagram": "sequenceDiagram\nautonumber\nA->>B: 查询"},
              {"id": "压线", "diagram": "sequenceDiagram\nautonumber\nA->>B: 取消"},
              {"id": "语法", "diagram": "sequenceDiagram\ninvalid"}]
    report = layout_report(inputs, failed={"压线"}, render_errors={"语法": "Mermaid syntax error on line 2"})
    verify_report(report, inputs)
    rows = {row["id"]: row for row in report["results"]}
    assert report["passed"] is False
    assert rows["通过"]["passed"] and rows["通过"]["collisions"] == []
    assert not rows["压线"]["passed"] and rows["压线"]["text_overlaps"]
    assert not rows["语法"]["passed"] and rows["语法"]["render_error"] == "Mermaid syntax error on line 2"
    assert layout_report(inputs[:1])["passed"] is True


def test_short_per_diagram_timeout_leaves_browser_shutdown_time(tmp_path, monkeypatch):
    from toolkit.core import mermaid

    monkeypatch.setenv("DEVFLOW_MERMAID_TIMEOUT", "1")
    monkeypatch.setattr(mermaid, "_paths", lambda _: (["node", "inspector"], "renderer"))
    monkeypatch.setattr(mermaid, "_probe", lambda *_: {})

    def exhausted(_command, timeout):
        assert timeout >= (100 if os.name == "nt" else 50) + 3
        return 1, "", "单图渲染超时"

    monkeypatch.setattr(mermaid, "_run", exhausted)
    with pytest.raises(MermaidRuntimeError, match="单图渲染超时"):
        mermaid.inspect_layout(tmp_path, [{"id": "订单", "diagram": "sequenceDiagram"}])


@pytest.mark.mermaid
@pytest.mark.integration
def test_real_mermaid_layout_reports_overflow_and_enlarged_box(tmp_path):
    """真实 mmdc + Chrome 冒烟：同一批覆盖共享入口的通过/压线失败/环境指纹对账。"""
    from toolkit.core.mermaid import inspect_layout
    from toolkit.core.mermaid import renderer_fingerprint

    # Mermaid 12 会按参与者文字自动撑宽参与者框；固定宽度 + 折行标签能稳定复现溢出。
    template = ('%%{init: {"sequence":{"width":WIDTH,"useMaxWidth":false,"mirrorActors":false},'
                '"themeVariables":{"fontSize":"16px"}}}%%\nsequenceDiagram\nautonumber\n'
                'participant S as 订单处理服务<br/>order-service\nactivate S\n'
                'Note right of S: 校验订单\ndeactivate S\n')
    inputs = [{"id": "overflow", "diagram": template.replace("WIDTH", "260")},
              {"id": "enlarged", "diagram": template.replace("WIDTH", "900")}]

    report = inspect_layout(tmp_path, inputs)

    assert report["passed"] is False, report
    assert report["fingerprint"] == renderer_fingerprint(), "真实渲染报告必须绑定当前环境"
    failed, accepted = report["results"]
    assert failed["id"] == "overflow" and not failed["passed"]
    assert failed["collisions"] or failed["text_overlaps"], failed
    assert not failed.get("render_error")
    assert all(isinstance(failed[name], list) for name in GEOMETRY_FIELDS)
    assert accepted["id"] == "enlarged" and accepted["passed"], accepted
    assert all(accepted[name] == [] for name in GEOMETRY_FIELDS)
    assert accepted["width"] > failed["width"]
    verify_report(report, inputs)


def test_timeout_only_reaps_process_tree_spawned_by_batch(tmp_path):
    command = [sys.executable, "-c", "import time; time.sleep(90)"]
    child_pidfile = tmp_path / "child.pid"
    with subprocess.Popen(command) as other:
        try:
            parent = [sys.executable, "-c", (
                "import pathlib, subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'])\n"
                "pathlib.Path(sys.argv[1]).write_text(str(child.pid))\n"
                "time.sleep(90)"
            ), str(child_pidfile)]
            with pytest.raises(MermaidRuntimeError, match="MERMAID_TIMEOUT"):
                _run(parent, timeout=5)
            assert other.poll() is None
            child_pid = int(child_pidfile.read_text())
            if os.name == "nt":
                import ctypes
                from ctypes import wintypes

                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
                kernel.OpenProcess.restype = wintypes.HANDLE
                kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
                kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
                child = kernel.OpenProcess(0x00100000, False, child_pid)
                if child:
                    try:
                        assert kernel.WaitForSingleObject(child, 5000) == 0
                    finally:
                        kernel.CloseHandle(child)
                else:
                    assert ctypes.get_last_error() == 87
            # POSIX 的孤儿退出后可暂留僵尸，不能以 PID 是否存在判定未回收。
        finally:
            other.terminate()
