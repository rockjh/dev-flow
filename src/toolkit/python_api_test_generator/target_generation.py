"""在独立候选中更新服务输入，复核封印后批量发布。"""
from __future__ import annotations

import json
import os
import shutil
from argparse import Namespace
from pathlib import Path
from uuid import uuid4

from ..core.artifacts import ProjectDomainLock, write_json
from ..core.errors import DevflowError, ExitCode
from . import baseline as base
from .coverage_review import REVIEW_STATUSES, coverage_summary


def _candidate(project, identifier):
    if not base._RUN.fullmatch(str(identifier)):
        raise DevflowError("INVALID_ARGUMENT", "候选 ID 必须是 32 位小写十六进制字符", ExitCode.ARGUMENT)
    directory = base.checked_path(project, Path(project) / ".dsh-tmp" / f"python-api-{identifier}")
    return directory, base.checked_path(project, directory.with_suffix(".json"))


def candidate_metadata(qa):
    directory = Path(qa).parent
    if directory.parent.name != ".dsh-tmp" or not directory.name.startswith("python-api-"):
        return None
    identifier = directory.name.removeprefix("python-api-")
    if not base._RUN.fullmatch(identifier):
        return None
    project = directory.parent.parent
    _, marker = _candidate(project, identifier)
    if not marker.is_file():
        base._fail("缺少候选授权记录，请重新准备候选")
    value = json.loads(marker.read_bytes())
    if value.get("candidate_id") != identifier or not isinstance(value.get("qa_root"), str):
        base._fail("候选授权记录与目录不匹配")
    final_qa = base.checked_path(project, value["qa_root"])
    if final_qa.parent != project or final_qa == project / ".dsh-tmp":
        base._fail("候选授权的正式 QA 根无效")
    return value


def candidate_final_qa(qa):
    metadata = candidate_metadata(qa)
    return Path(metadata["qa_root"]) if metadata else None


def _store_seal(project, qa, state, **metadata):
    outputs = base._outputs(qa)
    return base._store(project, qa, {**state, "seal": base._new_seal(outputs, state["seal"]["bindings"], **metadata)})


def _reset_reviews(project, qa, service, selected_module=None):
    from . import api_generation as api

    state = api._state(qa)
    detail = state["services"].get(api.package_id(service), {})
    changed = False
    for module_name, module in detail.get("modules", {}).items():
        if selected_module is not None and module_name != selected_module:
            continue
        if "review_bases" not in module and "review_base_flows" not in module:
            continue
        changed = True
        for key in ("review_bases", "review_base_file", "review_base_flows"):
            module.pop(key, None)
        for name in list(module["files"]):
            if name.endswith("/case-reviews.yaml"):
                path = base.checked_path(qa, name)
                if not path.is_file() or base._hash(path.read_bytes()) != module["files"][name]:
                    base._fail(f"已登记的修订资产被手工修改：{name}")
                path.unlink()
                del module["files"][name]
    if changed:
        for name, data in api._state_files(state).items():
            base.checked_path(qa, name).write_bytes(data)
        value = base.check(project, qa)
        _store_seal(project, qa, value, **base._seal_metadata(value["seal"]))


def _scenario_plan(project, qa, state, targets, changed, args):
    from yaml import YAMLError, load
    from .e2e.document_gate import _UniqueLoader
    from .e2e_generation import DEFINITION, _strict_yaml

    seal = state.get("seal", {})
    bindings = seal.get("bindings", {})
    stale = dict(seal.get("stale_scenarios", {}))
    workspace_layout = bool(state.get("workspace"))
    existing = {name.removeprefix("scenarios/").removesuffix("/" + DEFINITION): _strict_yaml(base.checked_path(qa, name))
                for name in seal.get("outputs", {}) if name.startswith("scenarios/") and name.endswith("/" + DEFINITION)}
    affected = {name for name, item in existing.items() if name in stale or set(item["meta"]["participants"]) & changed}
    providers = {}
    for key, binding in bindings.items():
        if not key.startswith("scenario:"):
            continue
        service, path = binding["service_id"], binding["relative_path"]
        if service in changed:
            own_changed = True
        else:
            own_changed = False
        try:
            pin = {**state["repositories"][service], "commit": binding["commit"]}
            material = base._material_bytes(pin, path)
            if base._hash(material) != binding["sha256"]:
                base._fail(f"旧场景规格与封印不符：{service} {path}")
            raw = load(material, Loader=_UniqueLoader)
            names = set()
            for row in raw["scenarios"]:
                meta = row["meta"]
                name = meta["name"]
                if workspace_layout:
                    primary = meta.get("primary_service") or next(iter(meta.get("participants", [])), "")
                    name = f"{primary}/{name}"
                if name in existing:
                    names.add(name)
        except (KeyError, TypeError, YAMLError) as exc:
            base._fail(f"旧场景规格无法对账：{service} {path} ({exc})")
        for name in names:
            if name in providers:
                base._fail(f"场景对应多份已封印规格：{name}")
            providers[name] = key
        if own_changed:
            affected.update(names)
    for name in affected:
        if name not in providers:
            base._fail(f"受影响场景没有唯一已封印的规格：{name}")
    suite = args.suite or "api"
    if suite == "api":
        stale.update({name: providers[name] for name in affected})
        return [], stale
    if args.scenario:
        selected = {name for name, item in existing.items()
                    if args.scenario in (item["meta"]["name"], item["meta"]["id"])
                    and (not workspace_layout or not args.service or name.startswith(args.service + "/"))}
        if len(selected) > 1:
            base._fail("场景名称有歧义，请指定主服务")
        if not workspace_layout and affected - selected:
            base._fail(f"需要一并更新受影响场景：{', '.join(sorted(affected))}")
        affected = selected & providers.keys()
    plans = []
    explicit = getattr(args, "scenario_spec", None)
    if explicit:
        service = next(iter(targets))
        from .cli import _relative_input

        path = _relative_input(explicit, Path(targets[service]["root"])).as_posix()
        old_keys = {providers[name] for name in affected}
        if old_keys and {bindings[key]["service_id"] for key in old_keys} != {service}:
            base._fail("显式规格只能替换同一来源服务的场景")
        plans.append((service, path, args.scenario, affected, old_keys))
    else:
        selected_keys = {providers[name] for name in affected}
        if not selected_keys:
            selected_keys = {key for key, binding in bindings.items() if key.startswith("scenario:")
                             and binding["service_id"] in targets}
        for key in sorted(selected_keys):
            binding = bindings[key]
            plans.append((binding["service_id"], binding["relative_path"], args.scenario,
                          {name for name in affected if providers[name] == key}, {key}))
    if not plans:
        base._fail("缺少已封印的场景规格，请通过 --scenario-spec 指定")
    return plans, stale


def _verify_workspace(project, metadata):
    record = metadata.get("workspace")
    if not record:
        return
    from ..core.qa_workspace import load_workspace, source_commit

    workspace = load_workspace(project)
    if workspace.binding() != record:
        base._fail("测试仓的提交或已登记映射已变化，请重新准备候选")
    for service, target in metadata.get("targets", {}).items():
        if source_commit(workspace, service, target) != target:
            base._fail(f"服务 {service} 的冻结提交无法重新核验")
        binding = metadata.get("bindings", {}).get(f"service:{service}", {})
        base.verify_mock_policy(project, workspace.commit, service, binding)


def _review_sources(qa, selection):
    """仅本次明确选择的任务可以重新登记已提交原件。"""
    if not selection:
        return ()
    from .api_generation import _state
    from .custom import _paths

    _, identity, paths = _paths(**selection)
    previous = _state(qa).get("custom_tasks", {}).get(identity, {})
    return tuple(name for name in previous.get("source", {}) if name in paths[:2])


def _api_coverage(qa, services, module=None):
    from .api_generation import _state, package_id

    state = _state(qa)
    selected = {package_id(name) for name in services}
    return coverage_summary({"services": {name: detail for name, detail in state["services"].items() if name in selected}},
                            module=module)


def _publish(project, qa, directory, marker, meta, state, *, confirm_deletions):
    """先留下持久备份和恢复记录，再更换输出并最后提交版本锁。"""
    old = base.check(project, qa)
    existing = base.check_outputs(project, qa, allow_unsealed=True, review_sources=_review_sources(qa, meta.get("custom")))
    version = base.version_path(project, qa)
    if base._hash(version.read_bytes()) != meta["old_version_sha256"]:
        base._fail("原正式版本已变更，请重新准备候选")
    outputs = state["seal"]["outputs"]
    if meta.get("suite") == "custom":
        from .custom import validate_custom_publication

        adoption = validate_custom_publication(qa, directory / "qa", **meta["custom"])
        for name in adoption["source_paths"]:
            path = base.checked_path(qa, name)
            if not path.is_file() or base._hash(path.read_bytes()) != outputs.get(name):
                base._fail(f"待登记的自定义原件已变更：{name}")
            existing[name] = outputs[name]
    changes = {name: {"before": existing.get(name), "after": outputs.get(name)}
               for name in sorted(existing.keys() | outputs.keys()) if existing.get(name) != outputs.get(name)}
    deletions = {name for name, row in changes.items() if row["after"] is None}
    deletions.update(f"{service}:{endpoint}" for service, detail in meta["changes"].items()
                     for endpoint in detail.get("deleted_endpoint_ids", []))
    if deletions and not confirm_deletions:
        base._fail(f"请审核并显式确认删除后再发布：{', '.join(sorted(deletions))}")
    backup = base.checked_path(project, directory.with_suffix(".recovery"))
    coverage = {}
    if "api_module" in meta:
        from .api_generation import _state
        from .coverage_review import batch_progress

        coverage["coverage"] = _api_coverage(directory / "qa", meta["api_services"], meta["api_module"])
        coverage["coverage"]["batch"] = batch_progress(meta, _state(directory / "qa"))
    backup.mkdir()
    record = base.recovery_path(project)
    prepared, saved, new = directory / "qa", backup / "previous", backup / "next"
    try:
        for name, row in changes.items():
            path = base.checked_path(qa, name)
            if (base._hash(path.read_bytes()) if path.is_file() else None) != row["before"] or (
                path.exists() and not path.is_file()
            ):
                base._fail(f"正式 QA 文件已变更：{name}")
            if row["before"] is not None:
                (saved / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, saved / name)
            if row["after"] is not None:
                (new / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(base.checked_path(prepared, name), new / name)
                if base._hash((new / name).read_bytes()) != row["after"]:
                    base._fail(f"候选文件在发布前已变更：{name}")
        previous_version = backup / "python-api-test-generator-version.json"
        shutil.copy2(version, previous_version)
        if base._hash(previous_version.read_bytes()) != meta["old_version_sha256"]:
            base._fail("原正式版本已变更，请重新准备候选")
        write_json(record, {"candidate_id": meta["candidate_id"], "qa_root": str(qa), "backup": str(backup),
                            "old_version_sha256": meta["old_version_sha256"], "post_version": state, "changes": changes})
    except BaseException:
        shutil.rmtree(backup)
        raise
    written = []
    try:
        for name, row in changes.items():
            path = base.checked_path(qa, name)
            if (base._hash(path.read_bytes()) if path.is_file() else None) != row["before"]:
                base._fail(f"正式 QA 文件在发布中已变更：{name}")
            if row["after"] is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(new / name, path)
            else:
                path.unlink()
            written.append(name)
        base._match_outputs(outputs, base._outputs(qa))
        if base._load(project, qa) != old or base._hash(version.read_bytes()) != meta["old_version_sha256"]:
            base._fail("原正式版本在发布中已变更")
        _verify_workspace(project, meta)
        base._store(project, qa, state)
    except BaseException:
        try:
            version_changed = base._hash(version.read_bytes()) != meta["old_version_sha256"]
            if version_changed and base._load(project, qa) != state:
                base._fail("回滚时发现未知版本锁内容")
            for name in reversed(written):
                path = base.checked_path(qa, name)
                row = changes[name]
                if (base._hash(path.read_bytes()) if path.is_file() else None) != row["after"]:
                    base._fail(f"回滚时发现未知文件内容：{name}")
                if row["before"] is not None:
                    restore = saved / name
                    if base._hash(restore.read_bytes()) != row["before"]:
                        base._fail(f"恢复备份已改变：{name}")
                    os.replace(restore, path)
                else:
                    path.unlink()
            if version_changed:
                os.replace(previous_version, version)
        except (DevflowError, OSError) as exc:
            raise DevflowError("GATE_FAILED", f"批发布回滚未完成，请按恢复记录核对：{record}", ExitCode.GATE_FAILED,
                               details_path=str(record)) from exc
        record.unlink()
        shutil.rmtree(backup)
        raise
    record.unlink()
    shutil.rmtree(backup)
    shutil.rmtree(directory)
    marker.unlink()
    if not any(directory.parent.iterdir()):
        directory.parent.rmdir()
    return {"status": "generated", "candidate_id": meta["candidate_id"], "suite": meta["suite"],
             "repositories": state["repositories"], "affected_scenarios": sorted(state["seal"].get("stale_scenarios", {})),
             "changes": meta["changes"], "scenario_changes": meta.get("scenario_changes", []),
             "affected_custom": meta.get("affected_custom", {}), "static_checks": "passed", "execution": "not_run", **coverage}


def _validate(project, qa, directory, meta):
    from .cli import _checked_suite

    candidate = directory / "qa"
    state = base.verify(directory, candidate, require_design=True)
    if state.get("workspace"):
        expected_workspace = {**meta["workspace"], "project": str(project)}
        if state["workspace"] != expected_workspace:
            base._fail("候选测试仓与正式项目绑定不符")
    seal = state["seal"]
    if state["repositories"] != meta["repositories"] or seal["bindings"] != meta["bindings"]:
        base._fail("候选输入绑定已变更，请重新准备候选")
    from .host import scope_paths

    reviewed = set(seal.get("reviewed_scopes", []))
    missing = sorted(set(meta["worker_scopes"]) - reviewed)
    if missing:
        base._fail(f"候选缺少通过 worker-check 和 worker-merge 的范围：{', '.join(missing)}")
    if not reviewed <= set(meta["allowed_worker_scopes"]) or seal.get("stale_scenarios", {}) != meta["stale_scenarios"]:
        base._fail("候选封印的审核范围已变更")
    scope_roots = tuple(path + "/" for scope in reviewed
                        for path in scope_paths(scope, workspace=bool(state.get("workspace"))))
    from . import business
    indexes = {f"contracts/{name}.yaml" for name in ("coverage", "module-map", "generation-state", "qa-lock")}
    api_reviewed = {scope for scope in reviewed if not scope.startswith(("scenario:", "custom:"))}
    if business.active(candidate):
        indexes = business.INDEXES if reviewed else set()
        pending_review_cases = meta.get("pending_review_cases", {})
        if pending_review_cases:
            from .api_generation import _state

            services = _state(candidate)["services"]
            for scope, case_ids in pending_review_cases.items():
                service, module = scope.split("/", 1)
                cases = services[service]["modules"][module]["cases"]
                for case_id in case_ids:
                    if (cases.get(case_id, {}).get("review") or {}).get("status") not in REVIEW_STATUSES:
                        base._fail(f"候选缺少待补用例的查证结论：{scope}/{case_id}")
    elif not api_reviewed:
        indexes.clear()
    elif state.get("workspace"):
        indexes.update(f"contracts/{scope.split('/', 1)[0]}/coverage.yaml" for scope in api_reviewed)
    output_names = seal["outputs"].keys() | meta["outputs"].keys()
    outside = sorted(name for name in output_names if seal["outputs"].get(name) != meta["outputs"].get(name)
                     and name not in indexes and not name.startswith(scope_roots))
    if outside:
        base._fail(f"候选含有审核范围外的输出改动：{', '.join(outside)}")
    strict = meta["profile"] == "full-matrix"
    if meta["suite"] == "custom":
        from .custom import check_custom

        check_custom(candidate, **meta["custom"])
    else:
        options = {"repositories": state["repositories"], "final_qa": qa}
        partial_scenarios = meta["suite"] == "e2e" and bool(meta["stale_scenarios"])
        check_scope = "api" if meta["suite"] == "api" or partial_scenarios else "all"
        checked = _checked_suite(candidate, check_scope, **options)
        scenarios = checked.get("e2e", [])
        if partial_scenarios:
            for change in meta["scenario_changes"]:
                for name in change["names"]:
                    primary, scenario = name.split("/", 1)
                    scenarios.extend(_checked_suite(candidate, "e2e", service=primary, scenario=scenario, **options)["e2e"])
        if state.get("workspace"):
            geometry = checked["api"].get("diagram_geometry", {})
            if any(geometry.get(service) != "passed" for service in meta["api_services"]):
                base._fail("接口时序图渲染或几何校验未完成，请复核候选")
            for change in meta["scenario_changes"]:
                for path, result in change["geometry"].items():
                    if result not in {"passed", "unchanged"} or seal["outputs"].get(path) != meta["outputs"].get(path):
                        base._fail(f"场景时序图缺少对应版本的几何校验：{path}")
        if strict:
            for service in meta["api_services"]:
                _checked_suite(candidate, "api", service=service, module=meta.get("api_module"), strict=True, **options)
            pending = [row["name"] for row in scenarios if row["status"] != "ready"]
            if pending:
                base._fail(f"完整覆盖仍有待确认的场景：{', '.join(pending)}")
    clean_seal = base._new_seal(seal["outputs"], seal["bindings"], stale_scenarios=meta["stale_scenarios"])
    return {**state, "seal": clean_seal}


def publish_update(args, project, qa):
    directory, marker = _candidate(project, args.candidate)
    if not directory.is_dir() or not marker.is_file():
        base._fail("候选不存在或已经发布")
    base._check_recovery(project)
    with ProjectDomainLock(directory, base.DOMAIN):
        meta = json.loads(marker.read_bytes())
        if meta.get("candidate_id") != args.candidate or meta.get("qa_root") != str(qa):
            base._fail("候选与测试项目不匹配")
        _verify_workspace(project, meta)
        state = _validate(project, qa, directory, meta)
        return _publish(project, qa, directory, marker, meta, state,
                        confirm_deletions=bool(getattr(args, "confirm_deletions", False)))


def update_targets(args, project, qa, *, workspace=None):
    from . import api_generation as api
    from . import business
    from .cli import _argument, _check_output_location, _checked_suite, _generate, _scope
    from .version_sync import resolve_targets, workspace_targets

    suite = _scope(args)
    state = base.check(project, qa)
    if workspace:
        # 独立测试仓的 Python API 生成状态必须声明当前业务包 schema；
        # 缺失或旧值的生成状态不参与 up_to_date 判断或增量复用。
        from .api_generation import _state
        from .business import active as business_active, BUSINESS_SCHEMA

        previous_state = _state(qa)
        if "business_schema" in previous_state and previous_state.get("business_schema") != BUSINESS_SCHEMA:
            base._fail("检测到旧版 Python API 业务资产生成状态，不支持增量复用或自动转换；请在运行时之外归档旧资产后重新初始化并按新规范生成")
        if previous_state.get("layout") == "business":
            if previous_state.get("business_schema") != BUSINESS_SCHEMA or (state.get("seal") and not business_active(qa)):
                base._fail("检测到旧版 Python API 业务资产，不支持增量复用或自动转换；请在运行时之外归档旧资产后重新初始化并按新规范生成")
        elif previous_state.get("services") or previous_state.get("layout"):
            base._fail("检测到旧版 Python API 测试布局，不支持迁移或复用；请在运行时之外归档旧资产后重新初始化并按新规范生成")
    if workspace and not state.get("workspace"):
        base._fail("旧版 QA 资产需要先迁移，再使用提交的独立测试仓映射")
    target = workspace_targets(workspace, state, args.target, args.service) if workspace else resolve_targets(state, args.target)
    _check_output_location(project if args.project else qa, {repo["root"] for repo in (*state["repositories"].values(), *target.values())})
    if not target:
        raise _argument("需要指定 --target service=SHA")
    if workspace and state.get("seal") and not business.active(qa):
        base._fail("检测到旧测试布局，不支持迁移或复用；请在运行时之外归档旧资产后按新规范重新初始化并生成")
    revisit = getattr(args, "revisit_pending", False)
    if revisit and (not workspace or suite not in {"api", "all"}):
        raise _argument("--revisit-pending 仅适用于独立测试仓的 API 候选")
    if workspace and args.service and args.service in target:
        # 同仓服务共用业务文档验收，首次登记 API 仍按服务选择各自的协议。
        if len({pin["root"] for pin in target.values()}) == 1:
            target = {args.service: target[args.service]}
    if ((len(target) > 1 and any(getattr(args, name, None) for name in (
        "service", "module", "module_map", "design_file"
    ))) or (args.service is not None and args.service not in target)):
        raise _argument("多服务目标不能同时指定单服务或单服务取材参数")
    custom_selection = {"service": args.service, "task": args.task} if suite == "custom" else None
    review_sources = _review_sources(qa, custom_selection)
    existing = base.check_outputs(project, qa, allow_unsealed=True, review_sources=review_sources)
    business_plans = business.read_plan(getattr(args, "business_plan", None), target) if workspace else {}
    version_digest = base._hash(base.version_path(project, qa).read_bytes())
    bindings = state.get("seal", {}).get("bindings", {})
    accepted = {}
    protocols = {}
    changed = set()
    workspace_layout = bool(workspace)
    openapi = getattr(args, "openapi", None)
    if openapi and workspace_layout:
        base._fail("独立工作区使用已提交的 qa/openapi/<service>/openapi.json，不接受 --openapi")
    if openapi and len(target) > 1:
        raise _argument("--openapi 只能用于单服务目标")
    explicit = any(getattr(args, key, None) for key in ("module_map", "design_file"))
    for service, pin in target.items():
        acceptance_key = service if workspace else (pin["root"], pin["commit"])
        if acceptance_key not in accepted:
            accepted[acceptance_key] = base.accepted_for(project, service, pin, workspace=bool(workspace))[0]
        old = bindings.get(f"service:{service}")
        if old is not None:
            # 已更新的业务文档无法复核旧回执，但仍须核对旧提交和取材文件。
            base._check_binding(state["repositories"], service, {**old, "design": None}, require_design=False,
                                workspace=state.get("workspace"))
            previous_design = old.get("design")
            current_design = accepted[acceptance_key]
            if previous_design and previous_design.get("run_id") == current_design["run_id"] and previous_design != current_design:
                base._fail(f"同一 biz-flow 验收回执的内容已变更：{service}")
        protocol_changed = False
        if workspace_layout:
            previous_protocol = (old or {}).get("openapi")
            protocols[service] = base.qa_openapi(project, workspace.commit, service, pin["commit"], previous_protocol)
            base.verify_mock_policy(project, workspace.commit, service, old or {"commit": pin["commit"]})
            protocol_changed = protocols[service][0] != previous_protocol or service in business_plans
        elif openapi:
            # 单仓协议的变更由显式 --openapi 输入决定，输入路径与旧材料一致时也要比对字节。
            from .cli import _relative_input

            relative = _relative_input(openapi, Path(pin["root"])).as_posix()
            previous_protocol = (old or {}).get("materials", {}).get("openapi")
            protocol_changed = (not previous_protocol or previous_protocol.get("relative_path") != relative
                                or previous_protocol.get("sha256") != base._material_digest(pin, relative))
        if not old or old.get("commit") != pin["commit"] or old.get("design") != accepted[acceptance_key] or explicit or protocol_changed:
            changed.add(service)
    if suite in {"e2e", "custom"} and changed:
        base._fail("这些服务需要先更新 API：" + ", ".join(sorted(changed)))
    if suite == "custom" and not workspace:
        base._fail("自定义任务需要已提交的独立测试仓映射")
    # 单仓的 API 业务包与 QA 工作区共享同一 current business schema；E2E/custom 仍只走工作区。
    business_api = bool(suite in {"api", "all"})
    api_module = api.package_id(args.module) if args.module else None
    coverage = {}
    pending_review_cases = {}
    if business_api and business.active(qa):
        previous = _api_coverage(qa, target, api_module)
        coverage = {"coverage": previous}
        unchanged = {api.package_id(service) for service in target.keys() - changed}
        for scope, package in previous["packages"].items():
            if scope.split("/", 1)[0] in unchanged:
                pending = package["unreviewed_case_ids"] + (package["unresolved_case_ids"] if revisit else [])
                if pending:
                    pending_review_cases[scope] = sorted(pending)
    has_scenarios = any(name.startswith("scenarios/") for name in existing)
    reuse_scenarios = (has_scenarios or business_api) and not any(
        (args.scenario, state.get("seal", {}).get("stale_scenarios")))
    if suite == "all" and not changed and not pending_review_cases and reuse_scenarios:
        base.verify(project, qa)
        checked = _checked_suite(qa, "all", repositories=state["repositories"])
        if all(item["status"] == "ready" for item in checked.get("e2e", [])):
            return {"status": "up_to_date", "suite": suite, "execution": "not_run", **coverage}
    if not changed and not pending_review_cases and suite == "api":
        base.verify(project, qa, service=args.service)
        _checked_suite(qa, "api", service=args.service, module=args.module, repositories=state["repositories"])
        return {"status": "up_to_date", "suite": suite, "execution": "not_run", **coverage}
    profile = args.coverage_profile or "full-matrix"
    business_scenarios = []
    if workspace:
        plans = []
        stale = dict(state.get("seal", {}).get("stale_scenarios", {}))
        known = api._state(qa).get("scenarios", {})
        for identity, detail in known.items():
            if set(detail["services"]) & changed:
                stale[identity] = "business:" + identity
        if suite == "e2e" and args.scenario:
            if not args.service:
                raise _argument("新场景需要 --service 指定主服务")
            from .host import scope_paths
            identity = f"{args.service}/{args.scenario}"
            scope_paths("scenario:" + identity, workspace=True)
            if any(old.casefold() == identity.casefold() and old != identity for old in known):
                raise _argument("场景包名称存在大小写冲突")
            business_scenarios = [identity]
        elif suite in {"e2e", "all"}:
            business_scenarios = sorted(key for key in known if (suite == "all" and key in stale) or (
                suite == "e2e" and (not args.service or key.startswith(args.service + "/"))))
            if suite == "e2e" and not business_scenarios:
                raise _argument("使用 --service <主服务> --scenario <场景包> 准备首个场景")
        for identity in business_scenarios:
            stale.pop(identity, None)
    elif suite == "custom":
        plans, stale = [], state.get("seal", {}).get("stale_scenarios", {})
    else:
        plans, stale = _scenario_plan(project, qa, state, target, changed, args)
    identifier = uuid4().hex
    directory, marker = _candidate(project, identifier)
    directory.parent.mkdir(exist_ok=True)
    directory.mkdir()
    candidate = directory / "qa"
    prepared = False
    try:
        for name in existing:
            path = base.checked_path(qa, name)
            (candidate / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, candidate / name)
        repositories = {**state["repositories"], **target}
        if workspace:
            state = {**state, "workspace": {**workspace.binding(), "project": str(project)}}
        old_seal = state.get("seal")
        if old_seal and (review_sources or "reviewed_scopes" in old_seal):
            state = {**state, "seal": base._new_seal(existing, bindings, stale_scenarios=old_seal.get("stale_scenarios", {}))}
        base._store(directory, candidate, {**state, "repositories": repositories})
        base.check_outputs(directory, candidate, allow_unsealed=True)
        work = Namespace(**vars(args))
        work.project = str(directory) if args.project else None
        work.incremental = True
        work.coverage_profile = profile
        work.suite, work.scenario, work.scenario_spec = "api", None, None
        work.openapi = openapi if not workspace_layout else None
        work.data_controls = None
        changes = {}
        api_scopes = []
        for service in sorted(changed):
            work.service = service
            work.service_plan = business_plans.get(service)
            old = bindings.get(f"service:{service}", {})
            if args.module and old and (old.get("commit") != target[service]["commit"] or (
                workspace and old.get("openapi") != protocols[service][0]
            )):
                base._fail(f"业务提交或 QA OpenAPI 绑定变化时需核对完整 API 服务：{service}")
            if args.prepare:
                selected_module = api.package_id(args.module) if args.module else None
                _reset_reviews(directory, candidate, service, selected_module)
            materials = old.get("materials", {})
            work.module_map = getattr(args, "module_map", None) or materials.get("module_map", {}).get("relative_path")
            work.design_file = args.design_file or old.get("design_files", [])
            details = _generate(work, directory, candidate, allow_pending=args.prepare, qa_protocol=protocols.get(service))["api"]
            current = base.check(directory, candidate)
            design = current["seal"]["bindings"][f"service:{service}"]["design"]
            pin = target[service]
            acceptance_key = service if workspace else (pin["root"], pin["commit"])
            if design != accepted[acceptance_key]:
                base._fail(f"目标 biz-flow 验收记录在准备中已变化：{service}")
            changes[service] = details
            if details["stale_files"]:
                if not args.prepare:
                    base._fail(f"删除旧 API 资产需要候选审核：{', '.join(details['stale_files'])}")
                current = base.check(directory, candidate)
                for name in details["stale_files"]:
                    path = base.checked_path(candidate, name)
                    if name not in existing or base._hash(path.read_bytes()) != existing[name]:
                        base._fail(f"待删除 API 工件未被旧封印证明归属：{name}")
                    path.unlink()
                _store_seal(directory, candidate, current, **base._seal_metadata(current["seal"]))
            api_scopes.extend(f"{api.package_id(service)}/{module}" for module in details["changed_modules"])
        if suite == "custom":
            from .custom import prepare_custom

            data_option = {"data_file": Path(args.custom_data)} if getattr(args, "custom_data", None) else {}
            changes[args.service] = prepare_custom(qa, candidate, **custom_selection, **data_option)
        from .scenario_update import reconcile_scenario_update, scenario_selector

        scenario_scopes = [f"scenario:{identity}" for identity in business_scenarios]
        scenario_changes = [{"service": identity.split("/")[0], "names": [identity], "geometry": {}}
                            for identity in business_scenarios]
        fixture_bindings = {}
        claimed = set()
        for service, path, selector, expected, old_keys in plans:
            work.suite, work.service, work.module = "e2e", service, None
            work.scenario_spec, work.openapi = path, None
            work.scenario_service = args.service if workspace and suite == "e2e" else None
            work.scenario = scenario_selector(qa, existing, expected, selector, workspace=bool(workspace))
            work.allow_empty_scenarios = bool(workspace and args.prepare and expected)
            permitted = {name: checksum for name, checksum in existing.items() if name.startswith("scenarios/")
                         and Path(name).parent.as_posix().removeprefix("scenarios/") in expected}
            result = _generate(work, directory, candidate, final_qa=qa, replace_owned=permitted)["e2e"]
            update = reconcile_scenario_update(candidate, existing, expected, result, original_qa=qa,
                                               workspace=bool(workspace), selector=selector,
                                               primary_service=work.scenario_service, prepare=args.prepare)
            names = update["names"]
            if claimed & names:
                base._fail(f"场景归属冲突：{', '.join(sorted(claimed & names))}")
            if update["removed_files"]:
                current = base.check(directory, candidate)
                _store_seal(directory, candidate, current, **base._seal_metadata(current["seal"]))
            claimed.update(names)
            for name in update["resolved_stale"]:
                stale.pop(name, None)
            scenario_changes.append({"service": service, "names": sorted(names), "removed": sorted(update["removed"]),
                                     "renamed": update["renamed"], "removed_files": update["removed_files"],
                                     "geometry": {row["diagram_ref"]: row["diagram_geometry"] for row in result if workspace}})
            scenario_scopes.extend(f"scenario:{name}" for name in sorted(names))
            new_key = f"scenario:{service}:{Path(path).as_posix()}"
            fixture_bindings.update({key: new_key for key in old_keys if key != new_key})
        final = base.check(directory, candidate)
        for key in fixture_bindings:
            final["seal"]["bindings"].pop(key, None)
        _store_seal(directory, candidate, final, stale_scenarios=stale)
        affected_tasks = {}
        if workspace and (candidate / "custom").exists():
            from .custom import affected_custom

            affected_tasks = affected_custom(candidate)
        required_api = list(pending_review_cases)
        if business_api:
            coverage = {"coverage": _api_coverage(candidate, target, api_module)}
            for scope in api_scopes:
                counts = coverage["coverage"]["packages"][scope]["counts"]
                pending = counts["unreviewed"] or counts["unresolved"]
                # 纯缺口包仍有查证任务，即使没有可交付的脚本。
                if len(api_scopes) >= 2 or (pending and (profile == "full-matrix" or not counts["runnable"])):
                    required_api.append(scope)
        elif len(api_scopes) >= 2:
            required_api.extend(api_scopes)
        worker_scopes = required_api + scenario_scopes if args.prepare else []
        allowed = api_scopes + list(pending_review_cases) + scenario_scopes
        if custom_selection:
            allowed.append(f"custom:{args.service}/{args.task}")
        meta = {"candidate_id": identifier, "qa_root": str(qa), "old_version_sha256": version_digest,
                **({"workspace": workspace.binding(), "targets": {name: pin["commit"] for name, pin in target.items()}} if workspace else {}),
                "repositories": repositories, "bindings": final["seal"]["bindings"], "stale_scenarios": stale,
                "api_services": sorted(target if business_api else changed), "suite": suite, "profile": profile, "changes": changes,
                "scenario_changes": scenario_changes, "affected_custom": affected_tasks,
                "worker_scopes": worker_scopes, "allowed_worker_scopes": allowed,
                **({"api_module": api_module, "pending_review_cases": pending_review_cases,
                    "recheck_only": bool(pending_review_cases and not changed and not scenario_scopes)} if business_api else {}),
                **({"write_scenarios": {raw["id"]: raw for plan in business_plans.values()
                                         for raw in plan.get("write_scenarios", [])}} if business_api else {}),
                **({"custom": custom_selection} if custom_selection else {}),
                "outputs": base.check_outputs(directory, candidate)}
        write_json(marker, meta)
        if args.prepare:
            # 候选资产可由现有 worker 修改，正式发布时再次走完整门禁。
            prepared = True
            return {"status": "prepared", "candidate_id": identifier, "candidate_project": str(directory),
                    "suite": suite, "worker_scopes": worker_scopes, "allowed_worker_scopes": allowed,
                    "changes": changes, "scenario_changes": scenario_changes, "affected_custom": affected_tasks,
                    "affected_scenarios": sorted(stale), "execution": "not_run",
                    **({"pending_review_cases": pending_review_cases, "recheck_only": meta["recheck_only"]}
                       if business_api else {}), **coverage}
        return publish_update(Namespace(candidate=identifier, confirm_deletions=False), project, qa)
    finally:
        if not prepared and not base.recovery_path(project).exists():
            if directory.is_dir():
                shutil.rmtree(directory)
            marker.unlink(missing_ok=True)
            if directory.parent.is_dir() and not any(directory.parent.iterdir()):
                directory.parent.rmdir()
