"""业务流程验收门禁的轻量正反例，不启动真实子代理或 Mermaid。"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from toolkit.biz_flow_doc_generator import cli, host
from toolkit.biz_flow_doc_generator.cli import _change_review_document_errors, _document_body_digests
from toolkit.biz_flow_doc_generator.presentation import diagram_metrics, validate_presentation
from toolkit.biz_flow_doc_generator.validation import DOCUMENT_BODY_DIGEST_VERSION, document_body_digest
from toolkit.core import artifacts


def _presentation():
    diagram = "sequenceDiagram\nautonumber\n%% evidence:p1\nA->>B: 查询库存"
    rows = [
        dict(condition="库存充足", behavior="确认订单", result="订单成立", visibility="business", evidence_refs=["p1"]),
        dict(condition="订单已确认", behavior="发送通知", result="用户收到通知", visibility="business", evidence_refs=["p2"]),
        dict(condition="参数有效", behavior="读取请求", result="允许继续", visibility="technical", evidence_refs=["p3"]),
    ]
    children = [dict(id="reserve", title="确认库存", diagram=diagram, matrix=[{**rows[0], "covers": [0]}]),
                dict(id="notify", title="通知用户", diagram=diagram, matrix=[{**rows[1], "covers": [1]}, {**rows[2], "covers": [2]}])]
    overview = "sequenceDiagram\nautonumber\n" + "\n".join(
        f"%% subflow:{child['id']}\nA->>B: {child['title']}【子流程】" for child in children)
    return dict(diagram=diagram, matrix=rows, sources=[{"evidence_id": p} for p in ("p1", "p2", "p3")],
                presentation=dict(decision="split", complexity=diagram_metrics(diagram),
                                  overview=dict(diagram=overview, matrix=[]), subflows=children))


def test_matrix_ownership_is_unique_even_with_navigation():
    flow = _presentation()
    assert validate_presentation(flow) == []
    view = flow["presentation"]
    first = view["subflows"][0]["matrix"][0]
    view["overview"]["matrix"].append(deepcopy(first))
    view["subflows"][1]["matrix"].append(deepcopy(first))
    errors = validate_presentation(flow)
    duplicates = [error for error in errors if error.startswith("PRESENTATION_MATRIX_COVERAGE_DUPLICATE")]
    assert len(duplicates) == 2 and all("0" in error for error in duplicates)
    assert any("overview" in error and "reserve" in error for error in duplicates)
    assert any("notify" in error for error in duplicates)
    assert any(error.startswith("PRESENTATION_PARENT_DUPLICATES_SUBFLOW_ROWS") for error in errors)


def test_matrix_merge_retains_evidence_and_visibility():
    flow = _presentation()
    first, second = flow["presentation"]["subflows"]
    merged = first["matrix"][0]
    merged.update(covers=[0, 1], evidence_refs=["p1", "p2"])
    second["matrix"].pop(0)
    assert validate_presentation(flow) == []
    merged.update(covers=[0, 3], evidence_refs=["p1"])
    second["matrix"][0]["visibility"] = "business"
    errors = validate_presentation(flow)
    assert any(error.startswith("PRESENTATION_COVERAGE_OUT_OF_RANGE") and "reserve" in error for error in errors)
    assert any(error.startswith("PRESENTATION_MATRIX_COVERAGE_INCOMPLETE") and "1" in error for error in errors)
    assert any(error.startswith("PRESENTATION_TECHNICAL_ROW_VISIBLE") and "notify" in error for error in errors)
    merged["covers"] = [0, 1]
    assert any(error.startswith("PRESENTATION_ROW_EVIDENCE_LOST") and "reserve" in error for error in validate_presentation(flow))


def _submission():
    h = "a" * 64
    binding = dict(run_id="fixture-run", source_fingerprint=h, mapping_hash=h, package_hash=h)
    task = dict(task_id="entry:t", entry_id="t", task_hash=h, input_hash=h)
    proof = dict(evidence_id="p", file="fixture.py", line=1, end_line=1, content_hash=h,
                 declaration_id="fn", source_id="project")
    coverage = dict(coverage_id="r", call_ids=[], parent_ids=[], kind="root", phase="entry", conditions=[],
                    binding_refs=["p"], target_refs=["p"], explanation="状态查询", interaction_ids=[])
    flow = dict(title="状态查询", lifelines=[], sources=[proof], diagram="sequenceDiagram", matrix=[],
                gap_assessments=[], unknowns=[], interaction_coverage=[coverage], interactions=[])
    result = dict(kind="analysis", analysis=dict(entry_id="t", source_fingerprint=h, facts_hash=h, sources_hash=h,
                  review={k: {"text": "状态查询", "evidence_refs": ["p"]} for k in ("trigger", "purpose", "input", "outcome", "failure")},
                  annotations=[], business_flow=flow))
    receipt = dict(run_id=binding["run_id"], task_id=task["task_id"], batch_id="b", task_hash=h, input_hash=h,
                   child_agent_id="fixture-child", attempt=1, status="success", result_hash=host.digest(result),
                   error=None, record_origin="fixture", tool_references=["test-1"], time_source="unavailable",
                   started_at=None, finished_at=None, reclaim_state="unsupported", reclaimed_at=None)
    review = dict(run_id=binding["run_id"], task_hash=h, result_hash=host.digest(result), sources_hash=h, coverage_ids=["r"],
                  interaction_ids=[], evidence_refs=["p"], status="confirmed", findings=[], tool_references=["test-review"])
    submitted = dict(**binding, protocol_version=host.PROTOCOL_VERSION, mode="native", parallel=False,
                     completed_child_agents=1, serial_approval=None, execution=dict(receipts=[receipt], active_observations=[]),
                     results={"t": result}, interaction_review={"t": review})
    return dict(**binding, sources_hash=h, tasks=[task]), submitted


def _rejection(submitted):
    previous = deepcopy(submitted)
    previous["interaction_review"]["t"].update(status="unresolved", findings=["漏画持久化访问"])
    return previous


def test_explicit_review_rejection_requires_a_new_native_attempt():
    manifest, submitted = _submission()
    rejected = _rejection(submitted)
    manifest["rejected_submissions"] = [rejected]
    assert host.validate_interaction_reviews(manifest, rejected) == ["ENTRY_RESULT_INVALID t: INTERACTION_REVIEW_UNRESOLVED"]
    assert any("INTERACTION_REVIEW_RETRY_REQUIRED" in error for error in host.validate_execution(manifest, submitted, allow_fixture=True))
    replacement = submitted["results"]["t"]
    replacement["analysis"]["review"]["purpose"]["text"] = "重新核对状态查询"
    new_hash = host.digest(replacement)
    receipts = submitted["execution"]["receipts"]
    receipts.append({**receipts[0], "attempt": 2, "child_agent_id": "fixture-retry", "result_hash": new_hash, "tool_references": ["test-2"]})
    submitted["interaction_review"]["t"].update(result_hash=new_hash, tool_references=["test-review-2"])
    assert host.validate_execution(manifest, submitted, allow_fixture=True) == []
    assert host.validate_interaction_reviews(manifest, submitted) == []
    receipts.pop(0)
    assert host.validate_execution(manifest, submitted, allow_fixture=True)


@pytest.mark.parametrize("kind", ["missing", "wrong-binding", "malformed"])
def test_missing_or_invalid_review_does_not_force_native_retry(kind):
    manifest, submitted = _submission()
    previous = _rejection(submitted)
    if kind == "missing":
        previous.pop("interaction_review")
    elif kind == "wrong-binding":
        previous["interaction_review"]["t"]["sources_hash"] = "b" * 64
    else:
        previous["interaction_review"]["t"]["tool_references"] = []
    manifest["rejected_submissions"] = [previous]
    assert host.validate_execution(manifest, submitted, allow_fixture=True) == []
    assert host.validate_interaction_reviews(manifest, submitted) == []


def test_serial_review_rejection_requires_new_prepare():
    manifest, submitted = _submission()
    submitted.update(mode="serial", completed_child_agents=0, serial_approval=dict(choice_reference="test-choice", scope=["t"]),
                     execution=dict(receipts=[], active_observations=[]))
    manifest["rejected_submissions"] = [dict(submitted, interaction_review={})]
    assert host.validate_execution(manifest, submitted, allow_fixture=True) == []
    manifest["rejected_submissions"].append(_rejection(submitted))
    assert any("INTERACTION_REVIEW_RETRY_REQUIRED" in error for error in host.validate_execution(manifest, submitted, allow_fixture=True))
    native_manifest, native = _submission()
    native_manifest["rejected_submissions"] = [_rejection(native)]
    assert "SERIAL_REQUIRES_NEW_RUN_AFTER_NATIVE_ATTEMPT" in host.validate_execution(native_manifest, submitted, allow_fixture=True)


@pytest.mark.parametrize("comment", ["%% evidence:p", "%% interaction:i", "%% subflow:part", "%% devflow:readable", "%% devflow:activation-headroom layers=1"])
def test_document_digest_ignores_only_known_diagram_machine_comments(comment):
    old = "# 流程\n\n```mermaid\nsequenceDiagram\nA->>B: 确认订单\n```\n"
    new = old.replace("sequenceDiagram\n", f"sequenceDiagram\n  {comment}\n") + "<!-- evidence:p -->\n"
    assert document_body_digest(old) == document_body_digest(new)
    assert document_body_digest(old) != document_body_digest(old + comment + "\n")
    assert document_body_digest(old) == document_body_digest(old.replace("确认订单", "确认订单  "))
    assert document_body_digest(old + "```text\n```mermaid\n" + comment + "\n```\n") != document_body_digest(old + "```text\n```mermaid\n```\n")
    for text in ("%%{init: {'theme':'dark'}}%%", "%% devflow:unknown", "%% 普通注释"):
        assert document_body_digest(old) != document_body_digest(old.replace("sequenceDiagram\n", f"sequenceDiagram\n{text}\n"))
    assert document_body_digest(old) != document_body_digest(old.replace("确认订单", "拒绝订单"))


def test_doc_updated_requires_visible_change_in_every_module(tmp_path: Path):
    module_files = ["订单.md", "库存.md"]
    old = "```mermaid\nsequenceDiagram\n%% evidence:p\nA->>B: 确认订单\n```\n"
    for name in module_files:
        (tmp_path / name).write_text(old, encoding="utf-8")
    manifest = dict(document_body_digests=_document_body_digests(tmp_path, {}, None),
                    change_review_items=[dict(item_id="CR-test", modules=module_files)])
    analysis = dict(change_review=[dict(disposition="doc_updated", item_id="CR-test")])
    (tmp_path / module_files[0]).write_text(old.replace("确认订单", "取消订单"), encoding="utf-8")
    (tmp_path / module_files[1]).write_text(old.replace("evidence:p", "evidence:q"), encoding="utf-8")
    errors = _change_review_document_errors("entry", analysis, tmp_path, manifest)
    assert len(errors) == 1 and module_files[1] in errors[0]
    (tmp_path / module_files[1]).write_text(old.replace("确认订单", "释放库存"), encoding="utf-8")
    assert _change_review_document_errors("entry", analysis, tmp_path, manifest) == []


def test_old_digest_package_requires_prepare_and_cannot_replace_baseline(tmp_path: Path, monkeypatch):
    run = tmp_path / "run.json"
    monkeypatch.setattr(host, "run_path", lambda _run_id: run)
    package = dict(protocol_version=host.PROTOCOL_VERSION, domain="biz-flow", run_id="run", tasks=[],
                   mapping_hash=host.digest({}), dependency_sources=[], sources_hash=host.digest([]))
    manifest = {**package, "package_hash": host.digest(package), "mapping": {}}
    path = run.with_suffix(".tasks.json")
    path.write_text(json.dumps(package), encoding="utf-8")
    assert any(error.startswith("DOCUMENT_BODY_DIGEST_VERSION_UNSUPPORTED") for error in host.validate_package(manifest))
    package.update(document_body_digest_version=DOCUMENT_BODY_DIGEST_VERSION, document_body_digests={"订单.md": "a" * 64})
    manifest.update(package_hash=host.digest(package), document_body_digests=package["document_body_digests"])
    path.write_text(json.dumps(package), encoding="utf-8")
    assert host.validate_package(manifest) == []
    manifest["document_body_digests"] = {"订单.md": "b" * 64}
    assert "PACKAGE_BINDING_MISMATCH: document_body_digests" in host.validate_package(manifest)


def _commit_fixture(root: Path, files: dict[str, str]) -> None:
    """在临时 Git 仓提交固定文件，供单仓与工作区两种模式的入口判定使用。"""
    root.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-qm", "fixture"],
        cwd=root, check=True,
    )


def test_business_project_standalone_mode_omits_service_and_writes_docs_biz_flow_directly(
    tmp_path: Path, monkeypatch,
):
    """业务项目单仓模式只传 --project：文档直接位于 docs/biz-flow/，不再区分服务名。"""
    state = tmp_path / "state"
    for module in (artifacts, cli, host):
        monkeypatch.setattr(module, "state_root", lambda: state)
    business = tmp_path / "business"
    _commit_fixture(business, {
        "app.py": (
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "# 查询订单\n"
            "@app.get('/orders')\n"
            "def orders():\n"
            "    return []\n"
        ),
    })
    args = ["--project", str(business)]
    assert cli.init_command(args) == 0
    assert cli.discover_command(args) == 0
    assert cli.check_command([*args, "--stage", "entries"]) == 0
    assert cli.review_changes_command(args) == 0
    docs = business / "docs" / "biz-flow"
    assert docs.is_dir()
    assert not any(path.is_dir() for path in docs.iterdir())
    names = {path.name for path in docs.iterdir()}
    assert "业务流程覆盖总览.md" in names
    assert any(name.endswith(".md") and name != "业务流程覆盖总览.md" for name in names)
    assert "biz-flow-doc-generator-version.json" in names
    lock = json.loads((docs / "biz-flow-doc-generator-version.json").read_text(encoding="utf-8"))
    assert lock["artifact_root"] == "docs/biz-flow"
    assert lock["source"] == {"git_commit": None}
    assert "services" not in lock


def test_qa_workspace_mapping_still_requires_explicit_service(tmp_path: Path, monkeypatch, capsys):
    """已提交工作区映射的测试仓仍须显式 --service，不能把服务级文档根退化成单仓。"""
    state = tmp_path / "state"
    for module in (artifacts, cli, host):
        monkeypatch.setattr(module, "state_root", lambda: state)
    business = tmp_path / "business"
    _commit_fixture(business, {
        "app.py": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/orders')\ndef orders():\n    return []\n",
    })
    workspace = tmp_path / "qa-project"
    _commit_fixture(workspace, {
        "qa/conf/config.yaml": (
            "active_environment: local\n"
            "repositories:\n"
            "  - service_id: orders\n"
            "    path: ../business\n"
        ),
    })
    assert cli.init_command(["--project", str(workspace)]) == 8
    assert "需要 --service" in capsys.readouterr().err
    assert not (workspace / "docs").exists()
    assert not (business / "docs").exists()
