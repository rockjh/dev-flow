"""共享入口复用批渲染进程的渲染前环境证据，不为每次校验重复启动 --probe。"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil

import pytest

from toolkit.core.mermaid import GEOMETRY_FIELDS, MermaidRuntimeError, inspect_layout


VERSION = "12.0.0"
FINGERPRINT = "a" * 64
INSPECTOR = "b" * 64


def _digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def _rows(diagrams):
    return [
        {
            "id": row["id"],
            "hash": _digest((VERSION + "\0" + row["diagram"]).encode()),
            "diagram_sha256": _digest(row["diagram"].encode()),
            "passed": True,
            **{name: [] for name in GEOMETRY_FIELDS},
        }
        for row in diagrams
    ]


def _write_batch(source: Path, output: Path, diagrams, *, environment=True):
    """按真实脚本的落盘契约写出一批报告；环境证据可缺省以模拟旧检查器。"""
    content = source.read_bytes()
    report = {
        "mermaid_version": VERSION,
        "fingerprint": FINGERPRINT,
        "inspector_sha256": INSPECTOR,
        "input_sha256": _digest(content),
        "passed": True,
        "results": _rows(diagrams),
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "layout-report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    if environment:
        (output / "environment.json").write_text(json.dumps({
            "fingerprint": FINGERPRINT,
            "inspector_sha256": INSPECTOR,
            "mermaid_version": VERSION,
        }), encoding="utf-8")


def _fake_paths(monkeypatch):
    from toolkit.core import mermaid

    monkeypatch.setattr(mermaid, "_paths", lambda _skill: (["node", "inspector"], "renderer"))


def test_inspect_layout_reuses_batch_environment_without_extra_probe(tmp_path, monkeypatch):
    """批量渲染自带的渲染前指纹即环境证据，覆盖多张图且只启动一次检查器进程。"""
    from toolkit.core import mermaid

    _fake_paths(monkeypatch)
    diagrams = [
        {"id": "订单", "diagram": "sequenceDiagram\nA->>B: 查询"},
        {"id": "退款", "diagram": "sequenceDiagram\nA->>B: 退款"},
    ]
    monkeypatch.setattr(mermaid, "_probe", lambda *_: pytest.fail("同批已有环境证据，不应再启动 --probe"))

    def run(command, timeout):
        # 与 _run 的调用契约一致：检查器、渲染器、输入文件、输出目录；并保留关停预算。
        assert command[:2] == ["node", "inspector"]
        assert timeout >= (100 if os.name == "nt" else 50) + 3
        assert command[2] == "renderer"
        source, output = Path(command[3]), Path(command[4])
        assert json.loads(source.read_bytes()) == diagrams
        _write_batch(source, output, diagrams)
        return 0, "", ""

    calls = []
    monkeypatch.setattr(mermaid, "_run", lambda command, timeout: (calls.append(command), run(command, timeout))[1])

    report = inspect_layout(tmp_path, diagrams)

    assert len(calls) == 1
    assert report["fingerprint"] == FINGERPRINT and report["passed"] is True
    assert [row["id"] for row in report["results"]] == ["订单", "退款"]


def test_legacy_inspector_without_environment_evidence_still_probes_once(tmp_path, monkeypatch):
    """没有环境证据的旧检查器退回独立探针；避免把缺失证据当作有效指纹。"""
    from toolkit.core import mermaid

    _fake_paths(monkeypatch)
    diagrams = [{"id": "订单", "diagram": "sequenceDiagram\nA->>B: 查询"}]
    probes = []

    def probe(command, renderer):
        probes.append((command, renderer))
        return {"fingerprint": FINGERPRINT, "inspector_sha256": INSPECTOR, "mermaid_version": VERSION}

    def run(command, timeout):
        _write_batch(Path(command[3]), Path(command[4]), diagrams, environment=False)
        return 0, "", ""

    monkeypatch.setattr(mermaid, "_probe", probe)
    monkeypatch.setattr(mermaid, "_run", run)

    report = inspect_layout(tmp_path, diagrams)

    assert probes == [(["node", "inspector"], "renderer")]
    assert report["passed"] is True and report["fingerprint"] == FINGERPRINT


def test_legacy_probe_failure_keeps_its_own_runtime_classification(tmp_path, monkeypatch):
    """旧检查器缺少环境证据时，兼容探针的不可用分类不能被报告校验吞掉。"""
    from toolkit.core import mermaid

    _fake_paths(monkeypatch)
    diagrams = [{"id": "订单", "diagram": "sequenceDiagram\nA->>B: 查询"}]

    def unavailable(*_args):
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", "兼容探针找不到渲染器")

    def run(command, timeout):
        _write_batch(Path(command[3]), Path(command[4]), diagrams, environment=False)
        return 0, "", ""

    monkeypatch.setattr(mermaid, "_probe", unavailable)
    monkeypatch.setattr(mermaid, "_run", run)

    with pytest.raises(MermaidRuntimeError) as failure:
        inspect_layout(tmp_path, diagrams)
    assert failure.value.code == "MERMAID_UNAVAILABLE"


@pytest.mark.parametrize("evidence", [
    {"fingerprint": "short", "inspector_sha256": INSPECTOR, "mermaid_version": VERSION},
    {"fingerprint": FINGERPRINT, "inspector_sha256": "", "mermaid_version": VERSION},
    {"fingerprint": FINGERPRINT, "inspector_sha256": INSPECTOR},
    {"fingerprint": FINGERPRINT, "inspector_sha256": INSPECTOR, "mermaid_version": "11.0.0"},
    ["not", "an", "object"],
    None,
])
def test_invalid_environment_evidence_fails_closed(tmp_path, monkeypatch, evidence):
    """环境证据不完整、非对象或与报告指纹不一致时必须拒绝该批结果。"""
    from toolkit.core import mermaid

    _fake_paths(monkeypatch)
    diagrams = [{"id": "订单", "diagram": "sequenceDiagram\nA->>B: 查询"}]
    monkeypatch.setattr(mermaid, "_probe", lambda *_: pytest.fail("环境证据存在时不应改走探针"))

    def run(command, timeout):
        output = Path(command[4])
        _write_batch(Path(command[3]), output, diagrams, environment=False)
        if evidence is None:
            (output / "environment.json").write_text("{不完整", encoding="utf-8")
        else:
            (output / "environment.json").write_text(json.dumps(evidence), encoding="utf-8")
        return 0, "", ""

    monkeypatch.setattr(mermaid, "_run", run)

    with pytest.raises(MermaidRuntimeError) as failure:
        inspect_layout(tmp_path, diagrams)
    assert failure.value.code == "MERMAID_REPORT_INVALID"


def test_failed_batch_does_not_spawn_follow_up_probe(tmp_path, monkeypatch):
    """批次进程异常退出且在报告前失败时，保持原失败分类并且不额外启动 Node。"""
    from toolkit.core import mermaid

    _fake_paths(monkeypatch)
    monkeypatch.setattr(mermaid, "_probe", lambda *_: pytest.fail("失败收尾不应再启动 --probe"))
    monkeypatch.setattr(mermaid, "_run", lambda command, timeout: (1, "", "渲染器异常退出"))

    with pytest.raises(MermaidRuntimeError) as failure:
        inspect_layout(tmp_path, [{"id": "订单", "diagram": "sequenceDiagram\nA->>B: 查询"}])
    assert failure.value.code == "MERMAID_RENDERER_FAILED"
    assert "渲染器异常退出" in str(failure.value)


@pytest.mark.mermaid
@pytest.mark.integration
def test_real_inspector_emits_environment_before_browser_without_probe(tmp_path, monkeypatch):
    """真实脚本落盘的渲染前环境指纹与独立探针一致，共享入口不再另起 Node。"""
    from toolkit.core import mermaid

    if not shutil.which("node") or not (shutil.which("mmdc.cmd") or shutil.which("mmdc")):
        pytest.skip("需要已安装的 Node 和 Mermaid CLI")
    real_probe = mermaid._probe
    calls = []

    def counting_probe(*args):
        calls.append(args)
        return real_probe(*args)

    monkeypatch.setattr(mermaid, "_probe", counting_probe)
    diagram = ('%%{init: {"sequence":{"width":900,"useMaxWidth":false,"mirrorActors":false},'
               '"themeVariables":{"fontSize":"16px"}}}%%\nsequenceDiagram\nautonumber\n'
               'participant S as 订单处理服务<br/>order-service\nactivate S\n'
               'Note right of S: 校验订单\ndeactivate S\n')
    report = inspect_layout(tmp_path, [{"id": "真实环境", "diagram": diagram}])

    assert report["passed"] is True
    assert calls == []
    assert report["fingerprint"] == mermaid.renderer_fingerprint()
    evidence = next(tmp_path.glob("layout-*/output/environment.json"))
    assert json.loads(evidence.read_bytes()) == {
        "fingerprint": report["fingerprint"],
        "inspector_sha256": report["inspector_sha256"],
        "mermaid_version": report["mermaid_version"],
    }
