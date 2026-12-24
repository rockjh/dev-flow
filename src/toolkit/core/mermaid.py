"""Mermaid 的共享运行入口和报告对账。"""
from __future__ import annotations

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile

from .redaction import redact

GEOMETRY_FIELDS = ("collisions", "text_overlaps", "clipped_text", "small_text")
_HASH = re.compile(r"[0-9a-f]{64}\Z")


class MermaidRuntimeError(ValueError):
    """布局运行故障与单图内容失败有独立的处理路径。"""

    def __init__(self, code, detail):
        self.code = code
        super().__init__(f"{code}: {redact(str(detail))[:1600]}")


def _sha(content):
    return sha256(content).hexdigest()


def _paths(skill):
    renderer = shutil.which("mmdc.cmd" if os.name == "nt" else "mmdc")
    node = shutil.which("node.exe" if os.name == "nt" else "node")
    if not renderer or not node:
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", "需要已安装的 Node 和 npm Mermaid CLI")
    inspector = Path(os.environ.get("DEVFLOW_SKILL_HOME", str(Path.home() / ".agents" / "skills"))) / skill / "scripts/verify-layout.mjs"
    canonical = Path(__file__).resolve().parents[3] / "skills/sequence-diagram-generator/scripts/verify-layout.mjs"
    if canonical.is_file():
        inspector = canonical
    if not inspector.is_file():
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", "缺少 verify-layout.mjs，请同步安装的 Skill")
    return [str(Path(node).absolute()), str(inspector.resolve())], str(Path(renderer).absolute())


def _stop(process):
    if os.name == "nt":
        if process.poll() is None:
            taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/taskkill.exe"
            try:
                subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=15, check=False,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired as exc:
        raise MermaidRuntimeError("MERMAID_CLEANUP_FAILED", f"本批进程仍在运行，PID {process.pid}") from exc


def _run(command, timeout):
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    # 节点应按显式入口执行，避免用户终端的自动预加载脚本改变运行契约。
    env = {name: value for name, value in os.environ.items() if name.upper() not in {"NODE_OPTIONS", "NODE_PATH"}}
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                                   encoding="utf-8", errors="replace", **options)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException as exc:
            _stop(process)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise MermaidRuntimeError("MERMAID_TIMEOUT", f"批次渲染超过 {timeout:g} 秒") from exc
            raise
    except OSError as exc:
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", exc) from exc
    return process.returncode, stdout, stderr


def _probe(command, renderer):
    code, stdout, stderr = _run([*command, "--probe", renderer], 30)
    if code:
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", stderr.strip()[-1600:] or f"依赖检查退出码 {code}")
    try:
        result = json.loads(stdout)
        if not isinstance(result, dict) or not _HASH.fullmatch(result.get("fingerprint", "")):
            raise ValueError("渲染器环境指纹无效")
        return result
    except (TypeError, ValueError) as exc:
        raise MermaidRuntimeError("MERMAID_REPORT_INVALID", exc) from exc


def renderer_fingerprint(*, skill="biz-flow-doc-generator") -> str:
    """只解析本地依赖及检查器，不启动浏览器。"""
    return _probe(*_paths(skill))["fingerprint"]


def mermaid_dependencies(*, skill="biz-flow-doc-generator") -> dict:
    """为 doctor 提供与运行入口一致的依赖检测。"""
    try:
        return {"ok": True, **_probe(*_paths(skill))}
    except MermaidRuntimeError as exc:
        return {"ok": False, "diagnostic": str(exc)}


def _batch_reference(output, command, renderer):
    """读取批渲染进程启动浏览器前写下的环境证据；旧检查器退回独立探针。"""
    evidence = output / "environment.json"
    if not evidence.is_file():
        return _probe(command, renderer)
    try:
        result = json.loads(evidence.read_bytes())
        if (not isinstance(result, dict) or not _HASH.fullmatch(result.get("fingerprint", ""))
                or not _HASH.fullmatch(result.get("inspector_sha256", ""))
                or not isinstance(result.get("mermaid_version"), str) or not result["mermaid_version"]):
            raise ValueError("渲染器环境指纹无效")
        return result
    except (OSError, TypeError, ValueError) as exc:
        raise MermaidRuntimeError("MERMAID_REPORT_INVALID", exc) from exc


def _verify_report(report, diagrams, content, reference):
    if not isinstance(report, dict) or any(report.get(k) != reference.get(k)
                                          for k in ("mermaid_version", "fingerprint", "inspector_sha256")):
        raise ValueError("渲染环境与检查开始时不一致")
    rows = report.get("results")
    if report.get("input_sha256") != _sha(content) or not isinstance(rows, list) or len(rows) != len(diagrams):
        raise ValueError("布局报告未覆盖本轮全部输入")
    version = report["mermaid_version"]
    for diagram, row in zip(diagrams, rows):
        text = diagram["diagram"]
        if not isinstance(row, dict) or row.get("id") != diagram["id"] or (
            row.get("diagram_sha256") != _sha(text.encode()) or row.get("hash") != _sha((version + "\0" + text).encode())
        ) or not isinstance(row.get("passed"), bool):
            raise ValueError("布局图形身份或摘要不一致")
        if row.get("render_error"):
            if row["passed"] or not isinstance(row["render_error"], str):
                raise ValueError("渲染失败的图不能通过")
        elif any(not isinstance(row.get(name), list) for name in GEOMETRY_FIELDS) or (
            row["passed"] != (not any(row[name] for name in GEOMETRY_FIELDS))
        ):
            raise ValueError("图形检测结果不完整或矛盾")
    if report.get("passed") is not all(row["passed"] for row in rows):
        raise ValueError("批次结果与逐图结果不一致")


def inspect_layout(working: Path, diagrams: list[dict[str, str]], *, skill: str = "biz-flow-doc-generator") -> dict:
    """校验本批最終业务图形，返回校验过身份的逐图结果。"""
    if not diagrams or any(not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]
                           or not isinstance(row.get("diagram"), str) or not row["diagram"].strip() for row in diagrams):
        raise MermaidRuntimeError("MERMAID_REPORT_INVALID", "图形批次需要非空的字符串 ID 和 Mermaid 内容")
    if len({row["id"] for row in diagrams}) != len(diagrams):
        raise MermaidRuntimeError("MERMAID_REPORT_INVALID", "发现重复图形 ID")
    command, renderer = _paths(skill)
    try:
        timeout = float(os.environ.get("DEVFLOW_MERMAID_TIMEOUT", "120"))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("DEVFLOW_MERMAID_TIMEOUT 需要有限正数")
        plan = Path(tempfile.mkdtemp(prefix="layout-", dir=working)).resolve()
        source, output = plan / "diagrams.json", plan / "output"
        content = (json.dumps(diagrams, ensure_ascii=False) + "\n").encode()
        source.write_bytes(content)
    except (OSError, ValueError) as exc:
        raise MermaidRuntimeError("MERMAID_UNAVAILABLE", exc) from exc
    # 单图时限可以很短，仍需给浏览器正常关闭及 Windows 按批回收预留时间。
    shutdown_budget = 100 if os.name == "nt" else 50
    code, _, stderr = _run([*command, renderer, str(source), str(output)],
                           timeout * (2 + len(diagrams)) + shutdown_budget)
    report_file = output / "layout-report.json"
    if code not in (0, 1) or not report_file.is_file():
        detail = stderr.strip()[-1600:] or f"渲染退出码 {code}，缺少完整批次报告"
        raise MermaidRuntimeError("MERMAID_RENDERER_FAILED", detail)
    try:
        # 检查器在同一 Node 进程里先算指纹再起浏览器；只有不产出该证据的旧脚本
        # 才另行 --probe，保持旧安装和失败分类兼容。失败收尾不额外启动进程。
        reference = _batch_reference(output, command, renderer)
        report = json.loads(report_file.read_bytes())
        _verify_report(report, diagrams, content, reference)
        if (code == 0) is not report["passed"]:
            raise ValueError("脚本退出码与报告不一致")
        return report
    except MermaidRuntimeError:
        # 旧检查器的兼容探针失败保留自己的故障分类，不能降级成报告损坏。
        raise
    except (OSError, TypeError, ValueError) as exc:
        raise MermaidRuntimeError("MERMAID_REPORT_INVALID", exc) from exc
