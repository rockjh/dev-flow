"""冻结业务源码提交：discover 固定的完整 SHA 是 run 的唯一源码基线。"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
import subprocess

import pytest

from toolkit.core.artifacts import version_file
from toolkit.core.errors import DevflowError, ExitCode
from toolkit.sequence_diagram_generator.cli import build_workflow
from toolkit.sequence_diagram_generator.host import HostHandoff
from toolkit.sequence_diagram_generator.models import (
    AcceptRequest, BusinessLabel, CheckRequest, CollectRequest, DiscoverRequest, HostReceipt, HostSubmission,
    HostTaskResult, InitRequest, PrepareRequest, RenderReport, SemanticAnnotations, SourceSnapshot, TaskPackage,
    VerifyRequest,
)
from toolkit.sequence_diagram_generator.repository import digest, project_context
from toolkit.sequence_diagram_generator.scanner import ProjectScanner

from model_factory import linear_scope, source

A_SOURCE = source("linear")
B_SOURCE = "def flow(order_id):\n return {'changed': order_id}\n"
DIRTY_SOURCE = "def flow(order_id):\n return {'worktree': order_id}\n"


@pytest.fixture(autouse=True)
def _skip_durable_sync(monkeypatch):
    """只在回归中省略磁盘刷写等待，仍执行真实事务文件的读写与替换。"""
    monkeypatch.setattr("toolkit.core.artifacts.os.fsync", lambda _stream: None)


def _git(project: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.strip()


def _commit(project: Path, message: str, *paths: str) -> str:
    _git(project, "add", "--", *paths)
    _git(project, "-c", "user.name=Devflow Test", "-c", "user.email=devflow@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-q", "-m", message)
    return _git(project, "rev-parse", "HEAD")


def _repo(tmp_path: Path) -> tuple[Path, str]:
    project = tmp_path / "business"
    project.mkdir()
    _git(project, "init", "-q")
    _git(project, "config", "core.autocrlf", "false")
    (project / "linear.py").write_bytes(A_SOURCE.encode("utf-8"))
    return project, _commit(project, "A：初始业务源码", "linear.py")


def _context(project: Path):
    return replace(project_context(str(project)), state=project.parent / "state")


def _workflow(context):
    workflow = build_workflow(context)
    workflow.handoff = HostHandoff(workflow.validator, allow_fixtures=True)
    workflow.renderer.render = lambda bundle, renderer, directory: RenderReport(
        "passed", "stub", "test", tuple(digest(scene.mermaid) for scene in bundle.scenes), ())
    return workflow


def _submission(package: TaskPackage, scope) -> HostSubmission:
    """构造合成宿主结果；allow_fixtures 只在测试内接受 fixture 回执。"""
    labels = []
    for symbol in scope.symbols:
        refs = tuple(item.evidence_id for item in scope.evidence if item.symbol_id == symbol.symbol_id)
        labels.append(BusinessLabel(symbol.symbol_id, "订单服务" if symbol.qualified_name.endswith(".flow") else "库存服务",
                                    refs, "业务参与方"))
    for step in scope.steps:
        text = {"call": "查询库存", "return": "返回库存信息", "call_return": "返回调用结果"}.get(step.kind, "返回订单结果")
        labels.append(BusinessLabel(step.step_id, text, step.evidence_ids, "业务动作"))
    annotations = SemanticAnnotations(tuple(labels), (), (), (), ())
    task = package.tasks[0]
    result = HostTaskResult(task.task_id, annotations, (), ("独立分析完成",), analyses=(scope,))
    receipt = HostReceipt(
        task_id=task.task_id, package_hash=digest(package), result_hash=digest(result), status="success",
        child_agent_id="", tool_references=(), started_at="", ended_at="", reclaimed_at="",
        execution_approval=package.execution_approval, scope_ids=task.scope_ids, degraded=True, parallel=False,
        child_count=0, time_source="unavailable", record_origin="fixture",
    )
    return HostSubmission(package.run_id, digest(package), (receipt,), (result,), completed_child_agents=0)


def test_explicit_commit_reads_archive_not_head_or_worktree(tmp_path):
    project, a_commit = _repo(tmp_path)
    context = _context(project)
    scanner = ProjectScanner()
    snap_a = scanner.snapshot(context, commit=a_commit)
    assert snap_a.git_commit == a_commit
    assert snap_a.git_dirty is False
    assert dict(snap_a.contents) == {"linear.py": A_SOURCE.encode("utf-8")}

    (project / "linear.py").write_bytes(B_SOURCE.encode("utf-8"))
    b_commit = _commit(project, "B：修改业务源码", "linear.py")
    assert b_commit != a_commit
    # 工作树的未提交修改和未跟踪文件都不能影响显式提交的归档读取。
    (project / "linear.py").write_bytes(DIRTY_SOURCE.encode("utf-8"))
    (project / "untracked.py").write_bytes(b"print('untracked')\n")

    again = scanner.snapshot(context, commit=a_commit)
    assert again == snap_a
    head = scanner.snapshot(context)
    assert head.git_commit == b_commit
    assert dict(head.contents)["linear.py"] == B_SOURCE.encode("utf-8")
    assert head.fingerprint != snap_a.fingerprint


def test_frozen_commit_must_be_full_hex_and_resolve_to_that_commit(tmp_path):
    project, _ = _repo(tmp_path)
    context = _context(project)
    tree = _git(project, "rev-parse", "HEAD^{tree}")
    for invalid in ("", "abc123", "g" * 40, "0" * 40, tree):
        with pytest.raises(DevflowError) as caught:
            ProjectScanner().snapshot(context, commit=invalid)
        assert caught.value.exit_code == ExitCode.GATE_FAILED


def test_in_flight_run_survives_new_commit_and_accepts_frozen_baseline(tmp_path):
    project, a_commit = _repo(tmp_path)
    context = _context(project)
    workflow = _workflow(context)
    assert workflow.init(InitRequest(context)).summary == "initialized"

    discovered = workflow.discover(DiscoverRequest(context, "code", "implementation", ("linear.flow",)))
    run = discovered.data["run_id"]
    assert discovered.data["source_commit"] == a_commit
    a_manifest = workflow.repository.load(context, run)
    assert a_manifest.source_commit == a_commit
    a_snapshot = workflow.repository.read_artifact(context, run, "source-snapshot.json", SourceSnapshot)
    assert a_snapshot.git_commit == a_commit
    assert a_snapshot.fingerprint == ProjectScanner().snapshot(context, commit=a_commit).fingerprint
    # 持久化的 SourceSnapshot 不保存明文 contents；归档内容由冻结提交的复核读取。
    assert a_snapshot.contents == ()

    # 在途 run 的 discover 之后，业务仓提交内容不同的 B，并保留脏工作树与未跟踪文件。
    (project / "linear.py").write_bytes(B_SOURCE.encode("utf-8"))
    b_commit = _commit(project, "B：修改业务源码", "linear.py")
    assert b_commit != a_commit
    (project / "linear.py").write_bytes(DIRTY_SOURCE.encode("utf-8"))
    (project / "untracked.py").write_bytes(b"print('untracked')\n")

    prepared = workflow.prepare(PrepareRequest(context, run, ("linear.flow",), True, "serial", "unit test"))
    assert prepared.data["state"] == "prepared"
    package = workflow.repository.read_artifact(context, run, "task-package.json", TaskPackage)
    assert package.source_commit == a_commit
    assert package.source_fingerprint == a_snapshot.fingerprint
    assert workflow.repository.load(context, run).source_commit == a_commit

    guard = json.loads(workflow.repository.artifact_path(context, run, "workspace-guard.json").read_text(encoding="utf-8"))
    assert set(guard) == {"assets", "baseline_digest"}
    assert workflow.check(CheckRequest(context, run, "entries")).data["read_only"] is True

    path = workflow.repository.write_artifact(context, run, "fixture-submission.json", _submission(package, linear_scope()))
    collected = workflow.collect(CollectRequest(context, run, path))
    assert collected.data["state"] == "collected"
    assert collected.data["render_status"] == "passed"
    assert workflow.check(CheckRequest(context, run)).data["read_only"] is True

    verified = workflow.verify(VerifyRequest(context, run))
    assert verified.data["state"] == "verified"
    assert verified.data["reproducible"] is True
    accepted = workflow.accept(AcceptRequest(context, run))
    assert accepted.data["state"] == "accepted"
    assert accepted.data["revision"] == 1

    baseline = workflow.committer.baseline(context)
    assert baseline.source_commit == a_commit
    assert baseline.source_fingerprint == a_snapshot.fingerprint
    assert baseline.accepted_run_id == run
    lock = json.loads(version_file(context.project, context.domain).read_text(encoding="utf-8"))
    assert lock["source_commit"] == a_commit
    assert lock["source_fingerprint"] == a_snapshot.fingerprint
    assert workflow.repository.load(context, run).source_commit == a_commit

    # 新提交由新的 discover 处理，记录 B 而不是当前脏工作树或旧 A。
    newer = workflow.discover(DiscoverRequest(context, "code", "implementation", ("linear.flow",)))
    assert newer.data["source_commit"] == b_commit
    newer_manifest = workflow.repository.load(context, newer.data["run_id"])
    assert newer_manifest.source_commit == b_commit
    assert newer_manifest.source_fingerprint != a_snapshot.fingerprint
    newer_snapshot = workflow.repository.read_artifact(context, newer.data["run_id"], "source-snapshot.json", SourceSnapshot)
    assert newer_snapshot.git_commit == b_commit
    assert newer_snapshot.fingerprint == ProjectScanner().snapshot(context, commit=b_commit).fingerprint
    assert newer_snapshot.git_dirty is True


def test_workspace_guard_keeps_protected_assets_and_baseline_only(tmp_path):
    project, _ = _repo(tmp_path)
    context = _context(project)
    context.assets.mkdir(parents=True)
    protected = context.assets / "business-note.txt"
    protected.write_bytes("原始业务资产".encode("utf-8"))
    workflow = _workflow(context)
    workflow.init(InitRequest(context))
    run = workflow.discover(DiscoverRequest(context, "code", "implementation", ("linear.flow",))).data["run_id"]
    workflow.prepare(PrepareRequest(context, run, ("linear.flow",), True, "serial", "unit test"))

    # 仅源码工作树变化不触发保护；受保护业务资产变化仍阻断。
    (project / "linear.py").write_bytes(DIRTY_SOURCE.encode("utf-8"))
    (project / "untracked.py").write_bytes(b"print('untracked')\n")
    assert workflow.check(CheckRequest(context, run, "entries")).data["read_only"] is True
    protected.write_bytes("被修改的业务资产".encode("utf-8"))
    with pytest.raises(DevflowError) as caught:
        workflow.check(CheckRequest(context, run, "entries"))
    assert caught.value.exit_code == ExitCode.GATE_FAILED
    assert "protected business assets changed" in str(caught.value)
