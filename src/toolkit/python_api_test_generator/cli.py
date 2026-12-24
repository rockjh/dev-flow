"""Python 自动化测试的命令、事务式生成及作用域验收。"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from uuid import uuid4
from pathlib import Path

from ..core import qa_workspace
from ..core.artifacts import ProjectDomainLock, write_json
from ..core.errors import DevflowError, ExitCode
from .commands import parser


def _gate(message):
    return DevflowError("GATE_FAILED", message, ExitCode.GATE_FAILED)


def _argument(message):
    return DevflowError("INVALID_ARGUMENT", message, ExitCode.ARGUMENT)


def _scope(args):
    suite = getattr(args, "suite", None) or ("all" if args.command in {"run", "check"} else "api")
    if getattr(args, "module", None) and not args.service:
        raise _argument("--module 需要指定 --service")
    if suite != "e2e" and getattr(args, "scenario", None):
        raise _argument("--scenario 只适用于 --suite e2e")
    if suite != "api" and getattr(args, "module", None):
        raise _argument("--module 只适用于 --suite api")
    if getattr(args, "case", None) is not None and not (suite == "api" and args.service and args.module):
        raise _argument("--case 需要 --suite api、--service 和 --module")
    task = getattr(args, "task", None)
    if suite == "custom" and not (args.service and task):
        raise _argument("自定义任务需要 --service 和 --task")
    if suite != "custom" and (task or getattr(args, "retry_run", None) or getattr(args, "custom_data", None)):
        raise _argument("--task、--retry-run 和 --custom-data 只适用于 --suite custom")
    if suite != "api" and getattr(args, "script", None):
        raise _argument("--script 只适用于 --suite api")
    return suite


def _relative_input(raw, root):
    path = Path(raw)
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError as exc:
            raise _argument("输入必须来自所选服务仓库") from exc
    if not path.parts or any(part in {".", ".."} for part in path.parts) or path.drive:
        raise _argument("输入必须使用仓库内的相对路径")
    return path


@contextmanager
def _staging(project, qa, existing):
    from .baseline import checked_path

    parent = checked_path(project, project / ".dsh-tmp")
    new_parent = not parent.exists()
    parent.mkdir(exist_ok=True)
    try:
        # 候选内还需临时暂存，短目录名为 Windows 的业务文件名留出空间。
        with tempfile.TemporaryDirectory(prefix="p-", dir=parent) as directory:
            stage = Path(directory) / "qa"
            stage.mkdir()
            for relative in existing:
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(checked_path(project, qa / relative), target)
            yield stage
    finally:
        if new_parent and parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()


def _publish(project, qa, stage, existing, payload):
    from . import baseline

    backup = stage.parent / "previous"
    backup.mkdir()
    changed = []
    sources = {p.relative_to(stage).as_posix(): p for p in stage.rglob("*") if p.is_file()}
    for source in sources.values():
        baseline.checked_path(project, source)
    try:
        for relative in sorted(set(existing) | set(sources)):
            target = baseline.checked_path(project, qa / relative)
            source = sources.get(relative)
            if target.exists() and source and target.read_bytes() == source.read_bytes():
                continue
            original = None
            if target.exists():
                if relative not in existing:
                    raise _gate(f"保留未登记的文件：{relative}")
                original = backup / relative
                original.parent.mkdir(parents=True, exist_ok=True)
                os.replace(target, original)
            changed.append((target, original))
            if source is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, target)
        baseline.write_seal(project, qa, payload)
    except BaseException:
        for target, original in reversed(changed):
            if original:
                os.replace(original, target)
            else:
                target.unlink(missing_ok=True)
        raise


def _check_payload(value, *, strict=False):
    if not value.get("ok", True) or value.get("status") == "blocked" or (strict and value.get("pending")):
        raise _gate("API 覆盖校验失败：" + str(value.get("diagnostics") or value.get("pending") or value.get("status"))[:2000])
    return value


def _select_service(args, repositories):
    if args.service in repositories:
        return args.service
    if args.service is None and len(repositories) == 1:
        return next(iter(repositories))
    raise _argument("需要使用 init 已登记的唯一 --service")


def _check_output_location(output, source_roots):
    for root in source_roots:
        source = Path(root).resolve()
        if output.is_relative_to(source) or source.is_relative_to(output):
            raise DevflowError("PROJECT_OVERLAP", f"测试项目需要独立目录，输出 {output} 与业务源码仓库 {source} 重叠",
                               ExitCode.GATE_FAILED)


def _project_scaffold(project):
    from .baseline import checked_path

    templates = {
        "pyproject.toml": ('[project]\nname = "python-api-tests"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n\n'
                           '[tool.pytest.ini_options]\nnorecursedirs = ["custom", ".*"]\n'),
        ".gitignore": ".venv/\n__pycache__/\n.pytest_cache/\n.dsh-tmp/\n.env\nqa/logs/\n",
        "README.md": (
            "# Python API 与 E2E 测试项目\n\n"
            "在本目录使用已安装的 `devflow`。测试资产和执行配置位于项目内的 `qa/`。\n\n"
            "```text\ndevflow python-api check --project .\ndevflow python-api run --project . --suite api --env local\n```\n\n"
            "用 `--suite e2e` 选择端到端场景。先提交 `qa/conf/config.yaml`，再从同名本地分支生成候选。"
            "在 `qa/env/` 配置环境。自定义任务使用 `--suite custom --service <服务> --task <业务名称>`。"
            "凭据通过运行时环境变量提供。\n"
        ),
    }
    for name, content in templates.items():
        path = checked_path(project, project / name)
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
        except FileExistsError:
            if not path.is_file():
                raise _gate(f"测试项目文件路径已被占用：{name}") from None


def _generate(args, project, qa, *, final_qa=None, replace_owned=None, allow_pending=False, qa_protocol=None,
              qa_mock_policy=None):
    from . import api_generation as api
    from . import baseline
    from .launchers import write_launchers

    suite = _scope(args)
    if suite not in {"api", "all"}:
        raise _argument("generate 仅支持 API 候选；端到端场景使用 --suite e2e 准备候选")
    state = baseline.check(project, qa)
    workspace_mode = bool(state.get("workspace"))
    if workspace_mode and not qa_protocol:
        raise _argument("API 生成需要已提交的 qa/openapi/<service>/openapi.json")
    if not workspace_mode and not getattr(args, "openapi", None):
        raise _argument("单仓生成需要 --openapi <业务仓相对路径>")
    repositories = state["repositories"]
    _check_output_location(project, (repo["root"] for repo in repositories.values()))
    service = _select_service(args, repositories)
    repo = Path(repositories[service]["root"])
    profile = args.coverage_profile or "full-matrix"
    existing = baseline.check_outputs(project, qa, allow_unsealed=True)
    result, binding = {}, {}
    with _staging(project, qa, existing) as stage:
        with ExitStack() as stack:
            def snapshot(require_design):
                return stack.enter_context(baseline.snapshot_context(project, qa, service=service, require_design=require_design))
            snap = snapshot(True)
            if args.design_file:
                inputs = []
                for raw in args.design_file:
                    relative = _relative_input(raw, repo) if Path(raw).is_absolute() else Path(raw)
                    prefix = Path("docs/biz-flow")
                    inputs.append(snap.document_path(relative.relative_to(prefix) if relative.is_relative_to(prefix) else relative))
                snap.binding["design_files"] = [path.relative_to(snap.docs_root).as_posix() for path in inputs]
            else:
                inputs = sorted(snap.docs_root.rglob("*.md"))
            if workspace_mode:
                protocol_binding, protocol_bytes = qa_protocol
                snap.binding["openapi"] = protocol_binding
                protocol_options = {"frozen_openapi": protocol_bytes}
                if qa_mock_policy and qa_mock_policy[0] is not None:
                    snap.binding["mock_policy"], protocol_options["mock_policy"] = qa_mock_policy
            else:
                # 单仓从固定提交快照读取业务仓内的 OpenAPI；绑定记入 materials，避免伪装成 QA 取材。
                protocol_options = {"openapi": snap.source_path(_relative_input(args.openapi, repo), role="openapi")}
            protocol_options.update(business_plan=getattr(args, "service_plan", None),
                                    accepted_modules=(snap.module_map or {}).get("modules", ()))
            api_result = api.generate_api(stage, service=service,
                **protocol_options,
                module_map=snap.source_path(_relative_input(args.module_map, repo), role="module_map") if args.module_map else None,
                module=args.module, design_files=inputs, coverage_profile=profile, incremental=bool(args.incremental),
                source_root=repo, frozen_source=snap.root, commit=repositories[service]["commit"],
                allow_pending=allow_pending, layout="business", verify_geometry=True)
            if api_result.get("grouping_candidates"):
                report = _report(project, qa, {"command": "generate", "service": service, **api_result}, full=False)
                raise DevflowError("TARGET_AMBIGUOUS", "业务分组需要复核，请按候选证据提交 --business-plan",
                                   ExitCode.AMBIGUOUS, details_path=report["artifact_path"])
            result["api"] = _check_payload(api_result, strict=profile == "full-matrix" and not allow_pending)
            binding = dict(snap.binding)
            write_launchers(stage, services=api._state(stage)["services"].keys())
            payload = baseline.seal(project, qa, service=service,
                binding=binding, staged_root=stage, expected_outputs=existing)
            _publish(project, qa, stage, existing, payload)
    return {"status": "generated", "service": service, "suite": suite, **result}


def _checked_suite(qa, suite, service=None, module=None, scenario=None, *, strict=False, repositories=None, final_qa=None):
    from . import baseline
    from . import business

    if not baseline.version_path(qa.parent, qa).is_file() or not business.active(qa):
        raise _gate("Python API 只接受独立测试仓的新版业务包，旧项目请在运行时之外归档后按新规范重建")
    return business.check(qa, suite, service, module, scenario, strict=strict, geometry=final_qa is not None)


def _scope_errors(qa, scope, *, reviews=None):
    from .baseline import check
    try:
        state = check(qa.parent, qa)
        from . import business
        if reviews and (scope.startswith(("scenario:", "custom:")) or not business.active(qa)):
            return ["仅支持在 API 业务包内提交查证结论"]
        if not scope.startswith("custom:") and business.active(qa):
            business.worker_indexes(qa, [scope], reviews={scope: reviews} if reviews else None)
            return []
        if scope.startswith("scenario:"):
            name = scope.removeprefix("scenario:")
            service, name = name.split("/", 1) if state.get("workspace") else (None, name)
            _checked_suite(qa, "e2e", service=service, scenario=name, repositories=state["repositories"])
        elif scope.startswith("custom:"):
            from .custom import check_custom

            service, task = scope.removeprefix("custom:").split("/", 1)
            check_custom(qa, service=service, task=task)
        else:
            from .api_review import check_worker_api
            service, module = scope.split("/")
            checked = check_worker_api(qa, service, module)
            if not checked.get("ok"):
                return checked.get("diagnostics") or ["模块修订校验失败"]
        return []
    except (DevflowError, ValueError, OSError) as exc:
        return [str(exc)]


def _report(project, qa, result, *, full):
    from .reporting import receipt_path

    path = receipt_path(qa, uuid4().hex, command=result["command"])
    result = {**result, "artifact_path": str(path)}
    write_json(path, result)
    if full:
        return result
    summary_fields = {"command", "status", "service", "suite", "artifact_path", "candidate_id", "candidate_project",
                      "coverage_action", "recheck_only"}
    summary = {key: value for key, value in result.items() if key in summary_fields}
    coverage = result.get("coverage") or result.get("api", {}).get("coverage")
    if coverage:
        summary["coverage"] = {key: coverage[key] for key in ("status", "counts", "batch") if key in coverage}
    return summary


def _register_workspace(args, project, qa):
    from yaml import safe_dump

    from ..core.qa_workspace import (
        ENV_PATH, MAPPING_PATH, Workspace, config_document, config_mapping, legacy_mapping_present,
        parse_mapping, repository_entries, repository_root, source_commit,
    )
    from . import baseline

    root = repository_root(project)
    source = repository_root(args.source_root)
    mapping = baseline.checked_path(root, MAPPING_PATH)
    version = baseline.version_path(root, qa)
    if legacy_mapping_present(root) or (not mapping.exists() and version.exists()):
        raise _gate("旧版 QA 资产不再支持，请在运行时之外保存历史后按新规范重新初始化并生成")
    if mapping.exists() and (not mapping.is_file() or mapping.stat().st_nlink != 1):
        raise _gate("工作区配置必须是独占普通文件")
    original = mapping.read_bytes() if mapping.exists() else None
    config = {"active_environment": "local"}
    registered = {}
    if version.exists() and not baseline.workspace(root, qa):
        raise _gate("旧版 QA 资产不再支持，请在运行时之外保存历史后按新规范重新初始化并生成")
    if original is not None:
        config = config_document(original)
        registered = config_mapping(root, config)
    if args.service in registered:
        if Path(registered[args.service]) != source:
            raise _gate("服务已登记到其他仓库，请先明确迁移")
        contents = original
    else:
        registered[args.service] = str(source)
        try:
            new_entry, = repository_entries(root, {args.service: str(source)})
        except ValueError as exc:
            raise _gate("业务仓路径必须能相对独立测试仓配置") from exc
        config["repositories"] = [*config.get("repositories", []), new_entry]
        contents = safe_dump(config, allow_unicode=True, sort_keys=False).encode("utf-8")
        registered = parse_mapping(root, contents)
        if Path(registered[args.service]) != source:
            raise _gate("业务仓路径必须能以可移植的相对路径登记")
    target = source_commit(Workspace("", registered, ""), args.service)
    environments = {environment: baseline.checked_path(root, ENV_PATH / f"{environment}.yaml")
                    for environment in ("local", "dev", "test", "uat", "prod")} if original is None else {}
    if any(path.exists() and not path.is_file() for path in environments.values()):
        raise _gate("环境配置路径已被占用")
    if not version.exists():
        baseline._store(root, qa, {"schema_version": 2, "repositories": {},
                                    "workspace": {"project": str(root)}})
    _project_scaffold(root)
    mapping.parent.mkdir(parents=True, exist_ok=True)
    if original != contents:
        if (mapping.read_bytes() if mapping.is_file() else None) != original:
            raise _gate("登记期间业务仓映射已变更")
        fd, name = tempfile.mkstemp(prefix=".config-", dir=mapping.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(contents)
            temporary.replace(mapping)
        finally:
            temporary.unlink(missing_ok=True)
    for environment, env_file in environments.items():
        if not env_file.exists():
            env_file.parent.mkdir(parents=True, exist_ok=True)
            with env_file.open("x", encoding="utf-8") as stream:
                stream.write(safe_dump({"services": {}, "safety": {"test_environment": environment != "prod",
                    "side_effects_allowed": False, "protected": environment == "prod", "allowed_targets": []}}))
    return {"status": "pending_commit", "service": args.service,
            "target_commit": target, "artifact_path": str(mapping)}


def _workspace_config_intent(project):
    """区分 QA 工作区映射与单仓自己的运行环境配置（后者没有 repositories）。"""
    from ..core.qa_workspace import MAPPING_PATH, config_document

    path = project / MAPPING_PATH
    if not os.path.lexists(path):
        return False
    try:
        document = config_document(path.read_bytes())
    except (DevflowError, OSError):
        return True
    return "repositories" in document


def _register_single(args, project, qa):
    """单仓模式：固定业务仓 HEAD 全 SHA，写 repositories，不要求 QA 分支映射。"""
    from ..core.qa_workspace import MAPPING_PATH, repository_root
    from . import baseline

    root = project
    source = repository_root(args.source_root)
    if _workspace_config_intent(root):
        raise _gate("该测试项目已有 QA 工作区映射，不能按单仓模式初始化；请使用 --workspace 或显式迁移")
    if baseline.version_path(root, qa).exists() and baseline.workspace(root, qa):
        raise _gate("该测试项目已是 QA 工作区，不能改写为单仓版本锁")
    _check_output_location(root, [source])
    baseline.init(root, qa, {args.service: {"root": str(source), "commit": "HEAD"}})
    _project_scaffold(root)
    state = baseline.check(root, qa)
    return {"status": "initialized", "service": args.service,
            "target_commit": state["repositories"][args.service]["commit"],
            "artifact_path": str(baseline.version_path(root, qa))}


def _execute(args, project, qa, *, full):
    from . import baseline

    command = args.command
    if command in {"init", "generate", "run", "publish-update"}:
        from .target_generation import candidate_metadata

        if candidate_metadata(qa) is not None:
            raise _gate("请在正式测试项目执行此命令。候选用于 worker 交接和静态检查。")
    if command == "init":
        if not args.service or not args.source_root:
            raise _argument("init 需要 --service 和 --source-root")
        from ..core.qa_workspace import MAPPING_PATH

        version_file = baseline.version_path(project, qa)
        _check_output_location(project, [args.source_root])
        if (getattr(args, "workspace", False) or _workspace_config_intent(project)
                or (version_file.is_file() and baseline._load(project, qa).get("workspace"))):
            return _register_workspace(args, project, qa)
        # 无 --workspace 且没有 QA 工作区映射：单仓模式，固定业务仓当前 HEAD 全 SHA。
        return _register_single(args, project, qa)
    if command == "version-check":
        from .version_sync import version_check

        return version_check(project, qa, args.target, reports=full)
    if command == "generate":
        from ..core.qa_workspace import load_workspace
        from .target_generation import update_targets

        version = baseline.version_path(project, qa)
        registered_workspace = version.is_file() and bool(baseline._load(project, qa).get("workspace"))
        # 只有已登记或已提交映射意图的测试仓才解析 QA workspace；单仓不读取、不生成 qa/conf/config.yaml。
        pending_mapping = _workspace_config_intent(project) and not version.is_file()
        workspace = load_workspace(project, required=registered_workspace) if (registered_workspace or pending_mapping) else None
        if args.revisit_pending and (not workspace or args.suite in {"custom", "e2e"}):
            raise _argument("--revisit-pending 仅用于独立工作区的 API 或全量候选")
        if args.business_plan and (not workspace or args.module_map or args.module or args.suite in {"custom", "e2e"}):
            raise _argument("--business-plan 仅用于独立工作区的完整 API 服务，不能与旧模块映射合用")
        if workspace and getattr(args, "openapi", None):
            raise _argument("独立工作区使用已提交的 qa/openapi/<service>/openapi.json，不接受 --openapi")
        if not workspace and not args.target and not args.prepare and not getattr(args, "openapi", None):
            raise _argument("单仓生成需要 --openapi <业务仓相对路径>")
        if workspace:
            args.prepare = True
            result = update_targets(args, project, qa, workspace=workspace)
        elif args.target or args.prepare:
            if not workspace and args.prepare and not args.target:
                raise _argument("--prepare 需要显式 --target <service>=<SHA>")
            result = update_targets(args, project, qa)
        else:
            result = _generate(args, project, qa)
        return _report(project, qa, {"command": command, **result}, full=full)
    if command == "publish-update":
        from .target_generation import publish_update

        result = publish_update(args, project, qa)
        return _report(project, qa, {"command": command, **result}, full=full)
    if command == "worker-materialize":
        from .host import worker_task
        from .api_review import materialize_api_reviews
        task = worker_task(qa, args.run_id, args.scope)
        if task["kind"] != "api":
            raise _argument("此命令用于 API 模块修订")
        from . import business
        if business.active(qa):
            raise _argument("业务包请直接审核候选脚本与文档，再使用 worker-check 提交")
        service, module = args.scope.split("/")
        materialize_api_reviews(qa, service, module)
        return {"status": "materialized", "run_id": args.run_id, "scope": args.scope}
    if command == "worker-merge":
        return baseline.reseal_collected(project, qa, run_id=args.run_id, package_hash=args.package_hash)
    suite = _scope(args)
    from ..core.qa_workspace import load_workspace
    from .version_sync import workspace_targets

    def check_version():
        state = baseline.verify(project, qa, service=args.service if suite != "e2e" else None,
                                require_design=command == "run", skip_custom=True)
        if state.get("workspace"):
            from .target_generation import candidate_metadata, _verify_workspace

            meta = candidate_metadata(qa)
            formal = Path(meta["qa_root"]).parent if meta else project
            if meta:
                _verify_workspace(formal, meta)
            workspace = load_workspace(formal)
            if Path(state["workspace"]["project"]) != formal:
                raise _gate("测试资产所属项目不一致")
            names = [args.service] if args.service and suite != "e2e" else list(state["repositories"])
            targets = [f"{name}={state['repositories'][name]['commit']}" for name in names]
            workspace_targets(workspace, state, targets)
            for name in names:
                binding = state["seal"]["bindings"].get(f"service:{name}", {})
                baseline.verify_mock_policy(formal, workspace.commit, name, binding)
        return state

    version = check_version()
    if suite == "custom":
        from .custom import check_custom, run_custom

        get_result = check_custom if command == "check" else run_custom
        options = {} if command == "check" else {"env": args.env, "retry_run": args.retry_run, "recheck": check_version}
        result = get_result(qa, service=args.service, task=args.task, **options)
        if result.get("exit_code"):
            raise DevflowError("RUN_BLOCKED", "自定义任务未完整执行，请查看脱敏报告",
                               ExitCode(result["exit_code"]), details_path=result.get("artifact_path", ""))
        return _report(project, qa, {"command": command, "suite": suite, **result}, full=full) if command == "check" else result
    data = _checked_suite(qa, suite, args.service, args.module, args.scenario,
                          strict=getattr(args, "strict", False), repositories=version["repositories"])
    participants = sorted({service for item in data.get("e2e", []) for service in item["services"]})

    def recheck():
        check_version()
        for participant in participants:
            baseline.verify(project, qa, service=participant, require_design=command == "run", skip_custom=True)

    for participant in participants:
        baseline.verify(project, qa, service=participant, require_design=command == "run", skip_custom=True)
    if command == "check":
        if args.case is not None:
            from .runner import validate_selection

            cases = validate_selection(qa, suite=suite, service=args.service, module=args.module, case_ids=args.case)
            selected_ids = [case.id for case in cases if case.selected]
            if not selected_ids:
                raise _gate("选定范围没有已确认可运行的测试")
            data["selection"] = {"service": args.service, "module": args.module,
                                 "case_ids": selected_ids}
        return _report(project, qa, {"command": command, "status": "checked", "suite": suite, **data}, full=full)
    from .runner import run_report
    document = run_report(qa, suite=suite, service=args.service, module=args.module, scenario=args.scenario,
                          env=args.env, script=args.script, recheck=recheck, case_ids=args.case)
    rc = document["exit_code"]
    if rc:
        raise DevflowError("TEST_FAILED" if rc == 10 else "RUN_BLOCKED", "执行未通过，请查看脱敏报告",
                            ExitCode(rc), details_path=document["artifact_path"])
    fields = ("status", "run_id", "counts", "scenario_counts", "characterization_counts",
              "characterization_scenario_counts", "log_path", "artifact_path")
    return document if full else {"suite": suite, **{key: document[key] for key in fields if key in document},
                                  "interface_counts": document["interface_summary"]["totals"]}


def _record_generation_error(project, qa, error):
    from .baseline import version_path
    if not version_path(project, qa).is_file():
        return
    report = _report(project, qa, {"command": "generate", "status": "blocked", "diagnostic": error.message}, full=False)
    error.details_path = report["artifact_path"]


def _record_blocked_run(project, qa, args, error):
    from .baseline import version_path
    from .runner import _publish as publish_run
    now = datetime.now(timezone.utc).isoformat()
    report = {"schema_version": 1, "run_id": uuid4().hex, "status": "blocked", "overall_verified": False,
              "started_at": now, "finished_at": now,
              "scope": {"suite": args.suite or "all", "service": args.service, "module": args.module,
                        "scenario": args.scenario, "env": args.env, "task": args.task},
              "tests": [], "exit_code": int(error.exit_code), "error": error.message, "error_code": error.code}
    publish_run(qa, report, log=version_path(project, qa).is_file())
    error.details_path = report["artifact_path"]


E2E_COMMANDS = ("e2e-init", "e2e-discover", "e2e-generate", "e2e-check", "e2e-source-status", "e2e-run")


def _execute_e2e(name, argv, *, full):
    """在 python-api 入口下分派 E2E 工作流并转换退出码与输出。"""

    import io
    from contextlib import redirect_stderr, redirect_stdout

    from .e2e.cli import run_command_by_name

    stdout, stderr = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = run_command_by_name(name, argv)
    except SystemExit as exc:
        # argparse 帮助或参数错误：先还原已捕获的输出，再保持标准退出语义。
        if stdout.getvalue():
            print(stdout.getvalue(), end="", file=sys.stdout)
        if stderr.getvalue():
            print(stderr.getvalue(), end="", file=sys.stderr)
        if exc.code in (0, None):
            return {"status": "help", "command": name}
        message = "\n".join(line for line in stderr.getvalue().splitlines() if line.strip())[:4000]
        raise DevflowError("INVALID_ARGUMENT", message or f"{name} invalid arguments", ExitCode.ARGUMENT) from None
    diagnostics = stderr.getvalue()
    if diagnostics:
        print(diagnostics, end="", file=sys.stderr)
    output = stdout.getvalue()
    lines = [line for line in output.splitlines() if line.strip()]
    parsed = None
    for line in reversed(lines):
        try:
            candidate = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(candidate, dict):
            parsed = candidate
            break
    if code:
        message = "\n".join(line for line in diagnostics.splitlines() if line.strip())[:4000]
        if not message:
            message = "\n".join(lines)[:4000] or f"{name} failed with exit code {code}"
        try:
            exit_code = ExitCode(code)
        except ValueError:
            exit_code = ExitCode.GATE_FAILED
        details = ""
        if name == "e2e-run":
            project = Path(".").resolve()
            for index, value in enumerate(argv):
                if value == "--project" and index + 1 < len(argv):
                    project = Path(argv[index + 1]).resolve()
                elif value.startswith("--project="):
                    project = Path(value.split("=", 1)[1]).resolve()
            report_path = project / "qa" / "e2e" / "artifacts" / "e2e-run.json"
            details = str(report_path) if report_path.is_file() else ""
        raise DevflowError("GATE_FAILED" if exit_code == ExitCode.GATE_FAILED else exit_code.name,
                           message, exit_code, details_path=details)
    if parsed is not None:
        return parsed
    return {"status": "ok", "command": name, "summary": lines[-1] if lines else "completed"}


def execute(argv, *, full=False):
    from . import baseline
    argv = list(argv)
    if argv and argv[0] in E2E_COMMANDS:
        return _execute_e2e(argv[0], argv[1:], full=full)
    args = parser().parse_args(argv)
    project = Path(args.project or ".").absolute()
    location = project / "qa"
    try:
        qa = baseline.checked_path(project, location)
        if args.command in {"worker-start", "worker-check"}:
            from . import host
            if args.command == "worker-start":
                from .target_generation import candidate_metadata

                def validate_baseline(root):
                    baseline.check_outputs(project, root)
                    candidate = candidate_metadata(root)
                    if candidate is None:
                        if any(not scope.startswith("custom:") for scope in args.scope):
                            raise _gate("业务包和场景委派只允许在已授权候选中准备")
                        return
                    unexpected = set(args.scope) - set(candidate["allowed_worker_scopes"])
                    if unexpected:
                        raise _gate("候选未授权以下工作范围：" + ", ".join(sorted(unexpected)))
                    if any(scope.startswith("scenario:") for scope in args.scope):
                        api_scopes = {scope for scope in candidate["worker_scopes"] if not scope.startswith("scenario:")}
                        reviewed = set(baseline.check(project, root)["seal"].get("reviewed_scopes", []))
                        if api_scopes - reviewed:
                            raise _gate("请先收齐并合并候选的 API 回执")

                return host.prepare_workers(qa, args.scope, mode=args.execution_mode or "native", approval=args.execution_approval or "",
                                            stage=args.stage or "generation", validate_baseline=validate_baseline)
            return host.check_worker(qa, args.scope, args.run_id, Path(args.receipt), args.stage or "generation", validate_scope=_scope_errors)
        from ..core.qa_workspace import PUBLISH_DOMAIN

        with ExitStack() as locks:
            if args.command == "publish-update" and baseline.workspace(project, qa):
                locks.enter_context(ProjectDomainLock(project, PUBLISH_DOMAIN))
            locks.enter_context(ProjectDomainLock(project, "python-api"))
            try:
                with qa_workspace.reuse_command_context():
                    return _execute(args, project, qa, full=full)
            except DevflowError as exc:
                if args.command == "run" and not exc.details_path:
                    _record_blocked_run(project, qa, args, exc)
                elif args.command == "generate" and not exc.details_path and exc.code != "PROJECT_OVERLAP":
                    _record_generation_error(project, qa, exc)
                raise
    except DevflowError:
        raise
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise _gate(str(exc)) from exc


def main(argv=None):
    print(json.dumps(execute(argv), ensure_ascii=False))
    return 0
