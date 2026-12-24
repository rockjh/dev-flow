"""架构图连续验收、固定版本锁及中断恢复的轻量回归。"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from architecture_fixture import model, submission
from toolkit.architecture_diagram_generator import scanner
from toolkit.architecture_diagram_generator.cli import _generated_context, build_workflow
from toolkit.architecture_diagram_generator.host import HostHandoff
from toolkit.architecture_diagram_generator.models import (
    AcceptRequest, ArchitectureModels, CheckRequest, CollectRequest, DiscoverRequest, InitRequest,
    PrepareRequest, ProjectContext, RenderReport, SourceSnapshot, TaskPackage, VerifyRequest,
)
from toolkit.architecture_diagram_generator.repository import digest, project_context, to_dict
from toolkit.core.artifacts import version_file
from toolkit.core.errors import DevflowError


@pytest.fixture(autouse=True)
def _skip_durable_sync(monkeypatch):
    """只在回归中省略磁盘刷写等待，仍执行真实事务文件的读写与替换。"""
    monkeypatch.setattr("toolkit.core.artifacts.os.fsync", lambda _stream: None)


def _workflow(root: Path, name: str, out: str | None = None):
    project = root / name
    project.mkdir()
    context = project_context(str(project))
    if out:
        context = _generated_context(context, out)
    workflow = build_workflow(context)
    snapshot = SourceSnapshot((), "snapshot", "a" * 40, False, (("src/service.py", b"x\n" * 7),))
    workflow.scanner.snapshot = Mock(return_value=snapshot)
    workflow.committer.baseline = Mock(wraps=workflow.committer.baseline)
    workflow._render = Mock(return_value=RenderReport("passed", "stub", "test", (), (), geometry="passed"))
    workflow.handoff = HostHandoff(allow_fixtures=True)
    workflow.init(InitRequest(context))
    run = workflow.discover(DiscoverRequest(context, "implementation", ("scope",)))["data"]["run_id"]
    workflow.prepare(PrepareRequest(context, run, (), True, "serial", "unit test"))
    repo = workflow.repository
    package = repo.read_artifact(context, run, "task-package.json", TaskPackage)
    path = repo.write_artifact(context, run, "example.json", submission(package, (model(),)))
    workflow.collect(CollectRequest(context, run, path))
    workflow.check(CheckRequest(context, run))
    return workflow, context, run


def test_requires_two_consecutive_verifications_for_same_candidate(tmp_path):
    workflow, context, run = _workflow(tmp_path, "demo")
    with pytest.raises(DevflowError):
        workflow.accept(AcceptRequest(context, run))
    assert workflow.verify(VerifyRequest(context, run))["data"]["stable"] is False
    with pytest.raises(DevflowError):
        workflow.accept(AcceptRequest(context, run))
    # 被改写为另一份验证摘要时从 1 重新计数，不能沿用原先的连续成功。
    from toolkit.architecture_diagram_generator.models import VerificationRecord
    manifest = workflow.repository.load(context, run)
    record = workflow.repository.read_artifact(context, run, "verification.json", VerificationRecord)
    manifest = workflow.repository.record(context, manifest, "verification.json", replace(record, verified_digest="0" * 64))
    workflow.repository.save(context, manifest)
    assert workflow.verify(VerifyRequest(context, run))["data"]["stable"] is False
    assert workflow.verify(VerifyRequest(context, run))["data"]["stable"] is True
    assert workflow.accept(AcceptRequest(context, run))["data"]["state"] == "accepted"
    assert workflow.accept(AcceptRequest(context, run))["data"]["idempotent"] is True


def test_custom_output_uses_the_fixed_version_lock(tmp_path):
    workflow, context, run = _workflow(tmp_path, "custom", "out/custom-architecture")
    assert workflow.verify(VerifyRequest(context, run))["data"]["verification_runs"] == 1
    workflow.verify(VerifyRequest(context, run))
    accepted = workflow.accept(AcceptRequest(context, run))
    assert accepted["data"]["state"] == "accepted"
    assert version_file(context.project, context.domain).is_file()
    assert (context.assets / version_file(context.project, context.domain).name).exists() is False


@pytest.mark.parametrize("out", ["qa/api", "docs/biz-flow", "docs/sequence-diagram", "..", ".git"])
def test_custom_output_cannot_escape_or_use_reserved_roots(tmp_path, out):
    project = tmp_path / "project"
    project.mkdir()
    with pytest.raises(DevflowError):
        _generated_context(project_context(str(project)), out)


def test_clean_preserves_unfinished_transaction_and_accept_recovers(tmp_path):
    workflow, context, run = _workflow(tmp_path, "recovery")
    for _ in range(2):
        workflow.verify(VerifyRequest(context, run))
    original = workflow.accept(AcceptRequest(context, run))
    assert original["data"]["state"] == "accepted"
    model_path = context.assets / "01-architecture.md"
    old_bytes = model_path.read_bytes()
    workflow.handoff = HostHandoff(allow_fixtures=True)

    # 更新同一生成根时模拟资产已写、版本锁尚未落盘的中断。
    result = workflow.discover(DiscoverRequest(context, "implementation", ("scope",)))
    next_run = result["data"]["run_id"]
    workflow.prepare(PrepareRequest(context, next_run, (), True, "serial", "unit test"))
    package = workflow.repository.read_artifact(context, next_run, "task-package.json", TaskPackage)
    path = workflow.repository.write_artifact(context, next_run, "example.json", submission(package, (replace(model(), title="更新架构"),)))
    workflow.collect(CollectRequest(context, next_run, path))
    workflow.check(CheckRequest(context, next_run))
    for _ in range(2):
        workflow.verify(VerifyRequest(context, next_run))
    save = workflow.committer._save_journal

    def interrupt(current, journal):
        save(current, journal)
        if journal.phase == "files_written":
            raise OSError("simulated interruption")

    workflow.committer._save_journal = interrupt
    with pytest.raises(DevflowError, match="interrupted"):
        workflow.accept(AcceptRequest(context, next_run))
    workflow.committer._save_journal = save
    journal = workflow.repository.run_path(context, next_run) / "commit_journal.json"
    backup = journal.parent / "tmp" / "commit-backups" / "0.bin"
    assert journal.exists() and backup.exists()
    workflow.clean(context, next_run, False)
    with pytest.raises(DevflowError, match="recovery evidence"):
        workflow.clean(context, next_run, True)
    assert journal.exists() and backup.exists()
    recovered = workflow.accept(AcceptRequest(context, next_run))
    assert recovered["data"]["state"] == "accepted"
    assert model_path.read_bytes() != old_bytes


def test_empty_archive_is_not_scanned_as_source(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".git").mkdir()
    context = ProjectContext(root, root / "docs", tmp_path / "state", "project")
    monkeypatch.setattr(scanner, "MAX_FILE_BYTES", 64)
    monkeypatch.setattr(scanner.shutil, "which", lambda _: "git")
    monkeypatch.setattr(scanner.ProjectScanner, "_git", staticmethod(lambda args: SimpleNamespace(returncode=0, stdout="a" * 40)))

    def archive(args, **kwargs):
        path = Path(args[args.index("-o") + 1])
        with ZipFile(path, "w") as zipped:
            zipped.write(root / "source.txt", "app.txt") if (root / "source.txt").exists() else zipped.writestr("app.py", "def run(): pass")
        assert path.stat().st_size > scanner.MAX_FILE_BYTES

    monkeypatch.setattr(scanner.subprocess, "run", archive)
    snap = scanner.ProjectScanner().snapshot(context)
    assert dict(snap.contents) == {"app.py": b"def run(): pass"}
