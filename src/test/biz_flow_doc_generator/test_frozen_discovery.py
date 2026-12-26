"""discover 冻结完整提交：后续阶段未传 --commit 时沿用发现目标，HEAD 前进不改变在途运行。"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

from toolkit.biz_flow_doc_generator import cli, host, workspace
from toolkit.core import artifacts, qa_workspace


APP_V1 = (
    "from fastapi import FastAPI\n"
    "app = FastAPI()\n"
    "# 查询订单\n"
    "@app.get('/orders')\n"
    "def orders():\n"
    "    return ['old']\n"
)
APP_V2 = APP_V1.replace("['old']", "['new']")


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    return result.stdout.strip()


def _commit(root: Path, files: dict[str, str], message: str) -> str:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


def _init_repo(root: Path, files: dict[str, str]) -> str:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    return _commit(root, files, "fixture")


def _last_json(output: str) -> dict:
    return json.loads([line for line in output.splitlines() if line.strip().startswith("{")][-1])


def _patch_state(monkeypatch, state: Path) -> None:
    for module in (artifacts, cli, host):
        monkeypatch.setattr(module, "state_root", lambda: state)


def test_standalone_prepare_and_check_follow_discovered_commit(tmp_path: Path, monkeypatch, capsys):
    state = tmp_path / "state"
    _patch_state(monkeypatch, state)
    business = tmp_path / "business"
    old = _init_repo(business, {"app.py": APP_V1})
    args = ["--project", str(business)]
    assert cli.init_command(args) == 0
    capsys.readouterr()

    assert cli.discover_command(args) == 0
    discovered = _last_json(capsys.readouterr().out)
    assert discovered["source_commit"] == old
    assert discovered["artifact_path"] == str(business / "docs" / "biz-flow" / "业务流程覆盖总览.md")

    new = _commit(business, {"app.py": APP_V2}, "advance head")
    assert new != old

    # 未传 --commit：沿用总览记录的发现提交，而不是新的 HEAD。
    assert cli.check_command([*args, "--stage", "entries"]) == 0
    assert _last_json(capsys.readouterr().out)["git_commit"] == old

    assert cli.prepare_command([*args, "--confirm"]) == 0
    prepared = _last_json(capsys.readouterr().out)
    manifest = json.loads(Path(prepared["manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_commit"] == old
    assert manifest["source_status"]["target_commit"] == old
    assert manifest["source_status"]["head_commit"] == new

    # 显式 --commit 新 SHA 按现有行为走新目标并因入口目录指纹不一致失败。
    assert cli.check_command([*args, "--stage", "entries", "--commit", new]) == 1
    checked = _last_json(capsys.readouterr().out)
    assert checked["git_commit"] == new and checked["entry_reconciliation"] is False
    assert cli.prepare_command([*args, "--confirm", "--commit", new]) == 8
    assert "ENTRY_DIRECTORY_STALE" in capsys.readouterr().err

    # 重新 discover 未传 --commit 才取当前 HEAD，并重写总览。
    assert cli.discover_command(args) == 0
    assert _last_json(capsys.readouterr().out)["source_commit"] == new
    overview = (business / "docs" / "biz-flow" / "业务流程覆盖总览.md").read_text(encoding="utf-8")
    assert f"Git 版本：{new}\n" in overview
    assert cli.check_command([*args, "--stage", "entries"]) == 0
    assert _last_json(capsys.readouterr().out)["git_commit"] == new


def test_standalone_target_falls_back_to_head_without_overview(tmp_path: Path):
    business = tmp_path / "business"
    business.mkdir()
    args = SimpleNamespace(project=business, docs_root=None, commit=None)
    # 总览不存在时保持原行为：交给 scan 解析当前 HEAD。
    assert cli._target(args) is None
    docs = business / "docs" / "biz-flow"
    docs.mkdir(parents=True)
    (docs / "业务流程覆盖总览.md").write_text("# 业务流程覆盖总览\n", encoding="utf-8")
    assert cli._target(args) is None
    (docs / "业务流程覆盖总览.md").write_text(
        f"# 业务流程覆盖总览\n\nGit 版本：{'a' * 40}\n", encoding="utf-8")
    assert cli._target(args) == "a" * 40
    args.commit = "b" * 40
    assert cli._target(args) == "b" * 40


def test_discovery_record_is_bound_to_project_service_and_mapping(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setattr(artifacts, "state_root", lambda: state)
    qa = tmp_path / "qa"
    business = tmp_path / "business"
    qa.mkdir()
    business.mkdir()
    configuration = qa_workspace.Workspace("a" * 40, {"orders": str(business)}, "b" * 64)
    scope = workspace.Scope(qa, configuration, "orders", business, ("orders",), "c" * 40)

    path = workspace.record_discovery(scope)
    assert path.is_relative_to(state / "biz-flow" / workspace.DISCOVERY_DIR)
    # 记录只写入共享状态目录，不在项目或业务仓内新增持久化文件。
    assert list(qa.iterdir()) == [] and list(business.iterdir()) == []
    assert workspace.read_discovery_target(qa, "orders", configuration) == "c" * 40

    # 项目、服务或已提交映射任一变化都不匹配，忽略旧记录。
    assert workspace.read_discovery_target(tmp_path / "other-qa", "orders", configuration) is None
    assert workspace.read_discovery_target(qa, "billing", configuration) is None
    other_mapping = qa_workspace.Workspace("a" * 40, {"orders": str(business)}, "d" * 64)
    assert workspace.read_discovery_target(qa, "orders", other_mapping) is None

    path.write_text("{broken", encoding="utf-8")
    assert workspace.read_discovery_target(qa, "orders", configuration) is None

    workspace.record_discovery(scope)
    assert workspace.clear_discoveries(scope) == 1
    assert not path.exists()


def test_workspace_prepare_and_check_use_discovered_commit_after_head_advances(tmp_path: Path, monkeypatch, capsys):
    state = tmp_path / "state"
    _patch_state(monkeypatch, state)
    business = tmp_path / "business"
    old = _init_repo(business, {"app.py": APP_V1})
    qa = tmp_path / "qa-project"
    _init_repo(qa, {
        "qa/conf/config.yaml": (
            "active_environment: local\n"
            "repositories:\n"
            "  - service_id: orders\n"
            "    path: ../business\n"
        ),
    })
    args = ["--project", str(qa), "--service", "orders"]
    assert cli.init_command(args) == 0
    capsys.readouterr()

    assert cli.discover_command(args) == 0
    assert _last_json(capsys.readouterr().out)["source_commit"] == old
    configuration = qa_workspace.load_workspace(qa)
    record = workspace.discovery_path(qa, "orders", configuration)
    assert record.is_file() and workspace.read_discovery_target(qa, "orders", configuration) == old
    old_candidate = qa / ".dsh-tmp" / "biz-flow"
    candidates = {path.parent.name for path in old_candidate.glob("*/docs")}
    assert len(candidates) == 1

    new = _commit(business, {"app.py": APP_V2}, "advance head")
    assert new != old

    # 未传 --commit：作用域仍解析到 discover 的 target 与对应候选目录。
    assert cli.check_command([*args, "--stage", "entries"]) == 0
    assert _last_json(capsys.readouterr().out)["git_commit"] == old
    assert cli.prepare_command([*args, "--confirm"]) == 0
    prepared = _last_json(capsys.readouterr().out)
    manifest = json.loads(Path(prepared["manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_commit"] == old
    assert manifest["workspace"]["project_root"] == str(qa)
    assert manifest["docs_root"] == str(next(old_candidate.glob("*/docs")))

    # 显式 --commit 新 SHA 解析到新目标，该目标尚未 discover，按现有行为失败。
    assert cli.prepare_command([*args, "--confirm", "--commit", new]) == 8
    assert "ENTRY_DIRECTORY_STALE" in capsys.readouterr().err

    # clean --all 不继承旧记录：解析当前 HEAD，清理 discover 目标的候选并删除发现记录。
    assert cli.clean_command([*args, "--all"]) == 0
    capsys.readouterr()
    assert not record.exists()
    assert not old_candidate.is_dir() or not any(old_candidate.iterdir())

    # 新提交只能通过新的 discover 纳入；未传 --commit 的 discover 取当前 HEAD 并覆盖记录。
    assert cli.discover_command(args) == 0
    assert _last_json(capsys.readouterr().out)["source_commit"] == new
    assert workspace.read_discovery_target(qa, "orders", qa_workspace.load_workspace(qa)) == new
    assert cli.check_command([*args, "--stage", "entries"]) == 0
    assert _last_json(capsys.readouterr().out)["git_commit"] == new
    assert cli.prepare_command([*args, "--confirm"]) == 0
    manifest = json.loads(Path(_last_json(capsys.readouterr().out)["manifest"]).read_text(encoding="utf-8"))
    assert manifest["source_commit"] == new
