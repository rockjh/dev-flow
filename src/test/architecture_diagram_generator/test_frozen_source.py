"""冻结 discover 源码提交的回归：后续提交不改变在途运行，新提交需要新的 discover。"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from architecture_fixture import model, submission, write_sources
import toolkit.architecture_diagram_generator.repository as repository_module
import toolkit.core.artifacts as artifacts_module
from toolkit.architecture_diagram_generator.cli import build_workflow
from toolkit.architecture_diagram_generator.host import HostHandoff
from toolkit.architecture_diagram_generator.models import (
    AcceptRequest, CheckRequest, CollectRequest, DiscoverRequest, InitRequest, PrepareRequest, RenderReport,
    TaskPackage, VerifyRequest, WorkspaceGuard,
)
from toolkit.architecture_diagram_generator.repository import project_context
from toolkit.architecture_diagram_generator.scanner import ProjectScanner
from toolkit.core.artifacts import version_file
from toolkit.core.errors import DevflowError, ExitCode


@pytest.fixture(autouse=True)
def _skip_durable_sync(monkeypatch):
    """只在回归中省略磁盘刷写等待，仍执行真实事务文件的读写与替换。"""
    monkeypatch.setattr("toolkit.core.artifacts.os.fsync", lambda _stream: None)


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    """运行状态和项目锁写入测试专属目录，不污染本机 devflow 状态。"""
    state = tmp_path / "state"
    monkeypatch.setattr(artifacts_module, "state_root", lambda: state)
    monkeypatch.setattr(repository_module, "state_root", lambda: state)


def _init_repo(root: Path) -> None:
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True, text=True)


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True,
                               encoding="utf-8")
    return completed.stdout.strip()


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=Architecture Test", "-c", "user.email=architecture@example.invalid",
         "commit", "-q", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _workflow(context):
    workflow = build_workflow(context)
    workflow.handoff = HostHandoff(allow_fixtures=True)
    workflow._render = Mock(return_value=RenderReport("passed", "stub", "test", (), (), geometry="passed"))
    return workflow


def _changed_sources(root: Path) -> None:
    """提交 B 的业务源码：行数和内容都与 A 不同，旧证据只应在 A 中可解析。"""
    (root / "src" / "service.py").write_text("VALUE_1 = 100\nVALUE_2 = 200\n", encoding="utf-8")


def test_frozen_commit_snapshot_reads_that_commit_not_current_head(tmp_path):
    root = tmp_path / "repo"
    _init_repo(root)
    write_sources(root)
    commit_a = _commit(root, "A")
    context = project_context(str(root))
    scanner = ProjectScanner()
    before = scanner.snapshot(context, commit=commit_a)
    content_a = (root / "src" / "service.py").read_bytes()

    _changed_sources(root)
    commit_b = _commit(root, "B")
    assert commit_b != commit_a
    content_b = (root / "src" / "service.py").read_bytes()
    assert content_b != content_a

    frozen = scanner.snapshot(context, commit=commit_a)
    head = scanner.snapshot(context)
    assert frozen.git_commit == commit_a
    # Git 归档按对象内容输出（LF），与 Windows 工作树检出时的换行可能不同。
    frozen_content = dict(frozen.contents)["src/service.py"]
    assert frozen_content.decode("utf-8").splitlines() == [f"VALUE_{index} = {index}" for index in range(1, 8)]
    assert frozen.fingerprint == before.fingerprint
    assert head.git_commit == commit_b
    assert dict(head.contents)["src/service.py"].decode("utf-8").splitlines() == ["VALUE_1 = 100", "VALUE_2 = 200"]
    assert head.fingerprint != frozen.fingerprint
    assert scanner.snapshot(context, commit=commit_b).fingerprint == head.fingerprint


def test_snapshot_rejects_non_full_or_unresolvable_commit(tmp_path):
    root = tmp_path / "repo"
    _init_repo(root)
    write_sources(root)
    commit_a = _commit(root, "A")
    context = project_context(str(root))
    scanner = ProjectScanner()
    for bad in ("HEAD", commit_a[:12], "0" * 40, "z" * 40):
        with pytest.raises(DevflowError) as exc:
            scanner.snapshot(context, commit=bad)
        assert exc.value.exit_code == ExitCode.GATE_FAILED
        assert "frozen source commit" in str(exc.value)


def test_discover_freezes_commit_through_accept_and_new_discover_tracks_new_head(tmp_path):
    root = tmp_path / "project"
    _init_repo(root)
    write_sources(root)
    context = project_context(str(root))
    workflow = _workflow(context)
    workflow.init(InitRequest(context))
    commit_a = _commit(root, "A")

    discovered = workflow.discover(DiscoverRequest(context, "implementation", ("scope",)))
    run = discovered["data"]["run_id"]
    manifest = workflow.repository.load(context, run)
    snapshot_a = ProjectScanner().snapshot(context, commit=commit_a)
    assert manifest.source_commit == commit_a
    assert manifest.source_fingerprint == snapshot_a.fingerprint
    assert discovered["data"]["source_commit"] == commit_a

    # 在途运行期间业务仓继续提交 B，源码内容改变且工作树保持干净。
    _changed_sources(root)
    commit_b = _commit(root, "B")
    assert commit_b != commit_a
    head_b = ProjectScanner().snapshot(context)
    assert head_b.git_commit == commit_b
    assert head_b.fingerprint != snapshot_a.fingerprint

    workflow.prepare(PrepareRequest(context, run, (), True, "serial", "unit test"))
    package = workflow.repository.read_artifact(context, run, "task-package.json", TaskPackage)
    assert package.source_commit == commit_a
    guard = workflow.repository.read_artifact(context, run, "workspace-guard.json", WorkspaceGuard)
    assert not hasattr(guard, "source_worktree_fingerprint")
    # 工作树中的未提交改动也只是诊断信息，不改变冻结快照，也不阻断在途运行。
    (root / "src" / "service.py").write_text("VALUE_1 = 999\n", encoding="utf-8")
    path = workflow.repository.write_artifact(context, run, "example.json", submission(package, (model(),)))
    workflow.collect(CollectRequest(context, run, path))
    workflow.check(CheckRequest(context, run))
    for _ in range(2):
        verified = workflow.verify(VerifyRequest(context, run))
    assert verified["data"]["stable"] is True
    accepted = workflow.accept(AcceptRequest(context, run))
    assert accepted["data"]["state"] == "accepted"

    baseline = workflow.committer.baseline(context)
    assert baseline.source_commit == commit_a
    assert baseline.source_fingerprint == snapshot_a.fingerprint
    lock = json.loads(version_file(context.project, context.domain).read_text(encoding="utf-8"))
    assert lock["source_commit"] == commit_a
    assert workflow.repository.load(context, run).source_commit == commit_a

    # 已验收之后的新 discover 才跟随新的 HEAD，记录 B 及其快照指纹。
    next_run = workflow.discover(DiscoverRequest(context, "implementation", ("scope",)))["data"]["run_id"]
    assert next_run != run
    next_manifest = workflow.repository.load(context, next_run)
    assert next_manifest.source_commit == commit_b
    assert next_manifest.source_fingerprint == head_b.fingerprint
    assert next_manifest.source_fingerprint != manifest.source_fingerprint


def test_unresolvable_frozen_commit_blocks_prepare_with_gate_failed(tmp_path):
    root = tmp_path / "repo"
    _init_repo(root)
    write_sources(root)
    context = project_context(str(root))
    workflow = _workflow(context)
    workflow.init(InitRequest(context))
    _commit(root, "A")
    run = workflow.discover(DiscoverRequest(context, "implementation", ("scope",)))["data"]["run_id"]
    manifest = workflow.repository.load(context, run)
    workflow.repository.save(context, replace(manifest, source_commit="0" * 40))

    with pytest.raises(DevflowError) as exc:
        workflow.prepare(PrepareRequest(context, run, (), True, "serial", "unit test"))
    assert exc.value.exit_code == ExitCode.GATE_FAILED
    assert "frozen source commit" in str(exc.value)
