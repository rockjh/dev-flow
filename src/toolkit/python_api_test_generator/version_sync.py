"""只读比较业务 Git 目标、biz-flow 验收和测试项目封印。"""
from functools import cache
from pathlib import Path

from ..core.errors import DevflowError, ExitCode
from ..core.redaction import redact
from . import baseline as base
from .coverage_review import coverage_summary


def _pin(root, commit):
    repo = base._repository(root, commit)
    if repo["commit"] != commit:
        base._fail(f"expected a full Git commit SHA in {root}: {commit}")
    return repo


def resolve_targets(state, targets):
    """返回显式目标覆盖的全部服务，值为固定提交的仓库记录。"""
    repositories = state["repositories"]
    explicit = {}
    by_root = {}

    def invalid(message):
        raise DevflowError("INVALID_ARGUMENT", message, ExitCode.ARGUMENT)

    for target in targets:
        if not isinstance(target, str):
            invalid("expected --target service=fullsha")
        service, equals, sha = target.partition("=")
        if not equals or not base._SHA.fullmatch(sha.lower()):
            invalid("expected --target service=fullsha")
        if service not in repositories:
            invalid(f"unknown target service: {redact(service)}")
        sha = sha.lower()
        if service in explicit:
            kind = "duplicate" if explicit[service] == sha else "conflicting"
            invalid(f"{kind} target for service {service}")
        explicit[service] = sha
        root = Path(repositories[service]["root"])
        if root in by_root and by_root[root][1] != sha:
            other, other_sha = by_root[root]
            invalid(f"conflicting targets for the same repository {root}: {other}={other_sha}, {service}={sha}")
        by_root[root] = (service, sha)

    pinned = {}
    for root, (service, sha) in by_root.items():
        try:
            pinned[root] = _pin(root, sha)
        except DevflowError as error:
            base._fail(f"cannot resolve target {service}={sha}: {error}")
    return {service: pinned[Path(repo["root"])] for service, repo in sorted(repositories.items())
            if Path(repo["root"]) in pinned}


def workspace_targets(workspace, state, targets=(), service=None):
    from ..core.qa_workspace import source_commit

    registrations = {name: {"root": root} for name, root in workspace.repositories.items()}
    for name, repo in state["repositories"].items():
        if name not in registrations or Path(registrations[name]["root"]) != Path(repo["root"]):
            base._fail(f"已生成服务 {name} 与提交的仓库映射不符，请先迁移")
    explicit = resolve_targets({"repositories": registrations}, targets)
    if service and service not in registrations:
        base._fail(f"已提交的映射中没有服务：{service}")
    selected = explicit or {name: pin for name, pin in registrations.items()
                            if not service or pin["root"] == registrations[service]["root"]}
    pins = {}
    for name, repo in selected.items():
        root = repo["root"]
        if root not in pins:
            # 未指定目标时只取业务仓当前 HEAD 一次；指定目标按提交对象核验。
            commit = source_commit(workspace, name, repo.get("commit"))
            pins[root] = repo if repo.get("commit") == commit else _pin(Path(root), commit)
    return {name: pins[repo["root"]] for name, repo in selected.items()}


def _business(root, target_commit, pin, known_runs):
    """按目标提交 T 中已提交的锁/文档快照判断单仓 biz-flow 验收。

    不再读取工作树锁；S 为锁内源码基线，S==T 或 S 为 T 的祖先且 S..T 只改
    docs/biz-flow/ 时视为当前目标已被全仓验收覆盖。
    """
    try:
        repo = pin(root, target_commit)
        try:
            design, _, _ = base._accepted(repo, None)
        except DevflowError as acceptance_error:
            if acceptance_error.code != "BIZ_FLOW_UNACCEPTED":
                raise
            # 已封印的回执 ID 可定位损坏到无法读取项目归属的记录。
            for run_id in sorted(known_runs.get((root, target_commit), ())):
                try:
                    design, _, _ = base._accepted(repo, None, run_id=run_id)
                    break
                except DevflowError as receipt_error:
                    if receipt_error.code != "BIZ_FLOW_UNACCEPTED":
                        raise
            else:
                raise
    except (DevflowError, OSError) as error:
        status = {"BIZ_FLOW_MISSING": "missing", "BIZ_FLOW_UNACCEPTED": "unaccepted", "BIZ_FLOW_STALE": "stale"}.get(
            getattr(error, "code", None), "blocked")
        biz_commit = None
        if status in {"stale", "blocked"}:
            # 目标提交的锁仍可定位上次源码基线，供冲突诊断和已封印测试对账。
            try:
                from . import biz_flow_single

                repo = pin(root, target_commit)
                biz_commit = biz_flow_single.source_commit_at(repo)
            except (DevflowError, OSError, ValueError, TypeError):
                biz_commit = None
        return status, biz_commit, None, str(error)
    commit = design["source_commit"]
    return "accepted", commit, design, "目标提交的固定快照已有完整全仓 biz-flow 验收"


def _test_inputs(state, pin):
    seal = state.get("seal", {})
    bindings = seal.get("bindings", {})
    repositories = state["repositories"]
    scenarios = {}
    stale = {}
    stale_by_binding = {}
    errors = {}
    stale_records = seal.get("stale_scenarios", {})
    if not isinstance(stale_records, dict):
        errors[None] = "无效的待更新场景封印"
    else:
        for name, key in sorted(stale_records.items()):
            if key == f"business:{name}" and name.partition("/")[0] in repositories:
                stale.setdefault(name.partition("/")[0], []).append(name)
                continue
            if not isinstance(key, str) or not key.startswith("scenario:") or key not in bindings:
                errors[None] = "待更新场景缺少封印的场景输入"
                continue
            stale_by_binding.setdefault(key, []).append(name)
    for key, binding in bindings.items():
        if key.startswith("scenario:"):
            service = binding.get("service_id") if isinstance(binding, dict) else None
            service = service if isinstance(service, str) and service in repositories else None
            try:
                scenario_repos = repositories
                if service and key in stale_by_binding:
                    # API 更新可保留旧场景，场景的归属和摘要仍按其历史提交核对。
                    repo = repositories[service]
                    commit = binding.get("commit")
                    if not isinstance(commit, str) or not base._SHA.fullmatch(commit):
                        base._fail("invalid stale scenario commit")
                    historical = pin(Path(repo["root"]), commit)
                    scenario_repos = {service: {**repo, "commit": historical["commit"]}}
                if key != base._scenario_key(scenario_repos, binding):
                    base._fail("invalid scenario identity in seal")
                scenarios.setdefault(service, []).append(binding)
                if key in stale_by_binding:
                    stale.setdefault(service, []).extend(stale_by_binding[key])
            except (DevflowError, OSError) as error:
                errors[service] = str(error)
        elif not key.startswith("service:") or key.removeprefix("service:") not in repositories:
            errors[None] = "封印中含有未登记的输入绑定"
        elif not isinstance(binding, dict):
            errors[key.removeprefix("service:")] = "无效的已封印服务输入"
    return bindings, scenarios, stale, errors


def _test_binding(state, service, binding, target, scenarios, material_digest):
    if binding is not None:
        if not isinstance(binding, dict) or not isinstance(binding.get("materials", {}), dict):
            base._fail(f"invalid sealed test inputs for service {service}")
        service_materials = binding.get("materials", {})
        if "openapi" not in service_materials and "openapi" not in binding:
            base._fail(f"sealed OpenAPI input missing for service {service}")
        design = binding.get("design")
        if design is not None and (not isinstance(design, dict) or not base._RUN.fullmatch(str(design.get("run_id")))):
            base._fail(f"invalid sealed biz-flow receipt for service {service}")
        # 文档可能已切换到目标提交。先校验旧测试输入，再单独对比目标的验收绑定。
        base._check_binding(state["repositories"], service, {**binding, "design": None}, require_design=False,
                            workspace=state.get("workspace"))
    materials = [(scenario["commit"], scenario) for scenario in scenarios]
    if binding is not None:
        materials.extend((binding["commit"], material) for role, material in service_materials.items()
                         if role != "openapi" or not state.get("workspace"))
    for commit, material in materials:
        if target["commit"] != commit:
            relative = material["relative_path"]
            try:
                material_digest(Path(target["root"]), target["commit"], relative)
            except DevflowError as error:
                base._fail(f"目标提交缺少有效取材路径 {relative}：{error}")


def _next_action(biz_status, biz_reason, design, target, binding, test_error, stale_scenarios):
    if test_error:
        return "blocked", test_error
    if biz_status == "blocked":
        return "blocked", biz_reason
    if biz_status in {"missing", "stale"}:
        return "update_biz_flow", biz_reason
    if biz_status == "unaccepted":
        return "reverify_biz_flow", biz_reason
    if binding is None:
        return "update_tests", "服务尚无已封印的测试输入"
    if binding["commit"] != target:
        return "update_tests", "已封印的测试提交与业务目标不一致"
    previous = binding.get("design")
    if previous != design:
        if previous and previous["run_id"] == design["run_id"]:
            return "blocked", "同一 biz-flow 验收回执的摘要与测试封印冲突"
        return "update_tests", "测试需绑定当前完整的 biz-flow 验收回执"
    if stale_scenarios:
        return "update_tests", f"E2E 场景待更新：{', '.join(sorted(stale_scenarios))}"
    return "up_to_date", "提交、测试封印、材料摘要和验收回执一致"


def _workspace_version_check(project, qa, state, workspace, targets, *, reports):
    from .api_generation import _state, package_id

    selected = workspace_targets(workspace, state, targets)
    existing = state["repositories"]

    @cache
    def commit_pin(root, commit):
        return _pin(root, commit)

    @cache
    def material_digest(root, commit, relative):
        return base._material_digest(commit_pin(root, commit), relative)

    @cache
    def diagnostics(root):
        return base._diagnostics(Path(root))

    bindings, scenarios, stale, issues = _test_inputs(state, commit_pin)
    generation = None
    try:
        base.check_outputs(project, qa, allow_unsealed=True)
        if state.get("seal"):
            index = _state(qa)
            if index.get("layout") == "business":
                generation = index
    except (DevflowError, OSError, ValueError) as exc:
        issues[None] = str(exc)
    version = base.checked_path(project, base.artifacts.VERSION_FILES["biz-flow"])
    docs = base.artifacts.require_version_file(project, "biz-flow", path=version) if version.is_file() else {}
    affected = {}
    if (qa / "custom").exists() and state.get("seal"):
        from .custom import affected_custom

        affected = affected_custom(qa)
    rows = {}
    for name, pin in selected.items():
        observed = diagnostics(pin["root"])
        previous = existing.get(name, {})
        old_commit = previous.get("commit")
        target = pin["commit"]
        check_error = issues.get(None) or issues.get(name)
        biz_commit, design = None, None
        prior_doc = docs.get("services", {}).get(name, {})
        previous_doc_commit = prior_doc.get("source_commit") or prior_doc.get("commit")
        try:
            design, _, _ = base.accepted_for(project, name, pin, workspace=True)
            biz_status, biz_commit, reason = "accepted", target, "目标提交已有完整 biz-flow 验收"
        except DevflowError as exc:
            biz_status = {"BIZ_FLOW_MISSING": "missing", "BIZ_FLOW_UNACCEPTED": "unaccepted",
                          "BIZ_FLOW_STALE": "stale"}.get(exc.code, "blocked")
            reason = str(exc)
            if biz_status in {"unaccepted", "stale"} and isinstance(previous_doc_commit, str) and previous_doc_commit != target:
                try:
                    base.accepted_for(project, name, {**pin, "commit": previous_doc_commit}, workspace=True)
                    biz_commit, biz_status = previous_doc_commit, "stale"
                except DevflowError:
                    pass
        binding = bindings.get(f"service:{name}")
        try:
            _test_binding(state, name, binding, pin, scenarios.get(name, []), material_digest)
        except (DevflowError, OSError) as exc:
            check_error = check_error or str(exc)
        action, reason = _next_action(biz_status, reason, design, target, binding, check_error, stale.get(name, []))
        previous_protocol = (binding or {}).get("openapi")
        previous_policy = (binding or {}).get("mock_policy")
        policy, policy_status = None, "blocked"
        protocol = None
        protocol_status = "blocked"
        if not check_error:
            try:
                protocol, _ = base.qa_openapi(project, workspace.commit, name, target, previous_protocol)
                protocol_status = ("new" if not previous_protocol else
                                   "unchanged" if previous_protocol["sha256"] == protocol["sha256"] else "changed")
            except DevflowError as exc:
                protocol_status = "unavailable"
                if action in {"update_tests", "up_to_date"}:
                    action, reason = "blocked", str(exc)
            else:
                if action == "up_to_date" and protocol != previous_protocol:
                    action, reason = "update_tests", "QA 仓已提交的 OpenAPI 需要更新测试绑定"
            try:
                policy, _ = base.qa_mock_policy(project, workspace.commit, name, target, previous_policy)
            except DevflowError as exc:
                action, reason = "blocked", str(exc)
            else:
                policy_status = ("unchanged" if policy == previous_policy else "removed" if not policy else
                                 "new" if not previous_policy else "changed")
                if action == "up_to_date" and policy != previous_policy:
                    action, reason = "update_tests", "QA 仓已提交的 Mock 控制需要更新测试绑定"
        diff = base._changed_files(Path(pin["root"]), old_commit, target) if old_commit and old_commit != target else []
        rows[name] = {**observed, "target_commit": target, "commit": old_commit,
                      "tree_digest": pin["tree_digest"], "biz_commit": biz_commit, "test_commit": binding.get("commit") if binding else None,
                      "biz_status": biz_status, "next_action": action, "reason": redact(reason), "changed_files": diff,
                       "openapi_status": protocol_status, "openapi": protocol, "sealed_openapi": previous_protocol,
                       "mock_policy_status": policy_status, "mock_policy": policy, "sealed_mock_policy": previous_policy,
                      "target_changed_files": diff, "outcome": "affected" if old_commit != target else "dirty" if observed["dirty"] else "unchanged",
                       "affected_scenarios": sorted(stale.get(name, [])),
                       "affected_custom": {key: message for key, message in affected.items() if key.startswith(name + "/")}}
        if generation is not None and not check_error:
            coverage = coverage_summary(generation, service=package_id(name))
            rows[name]["coverage"] = coverage if reports else {k: coverage[k] for k in ("status", "counts")}
            if action == "up_to_date":
                if coverage["counts"]["unreviewed"]:
                    rows[name]["coverage_action"] = "review_pending"
                elif coverage["counts"]["unresolved"]:
                    rows[name]["coverage_action"] = "await_evidence"
    return {"project_commit": workspace.commit, "repositories": rows}


def version_check(project, qa, targets=(), *, reports=True):
    """只读查询冻结目标、建议动作和已封印业务覆盖。"""
    from ..core.qa_workspace import load_workspace

    state = base._load(project, qa)
    workspace = load_workspace(project, required=bool(state.get("workspace")))
    if workspace:
        return _workspace_version_check(project, qa, state, workspace, targets, reports=reports)
    explicit = resolve_targets(state, targets)
    pins = {(Path(repo["root"]), repo["commit"]): repo for repo in explicit.values()}

    @cache
    def pin(root, commit):
        return pins[(root, commit)] if (root, commit) in pins else _pin(root, commit)

    @cache
    def material_digest(root, commit, relative):
        return base._material_digest(pin(root, commit), relative)

    @cache
    def changed(root, previous, current):
        return [] if previous == current else base._changed_files(root, previous, current)

    repositories = state["repositories"]
    for service, repo in sorted(repositories.items()):
        root = Path(repo["root"])
        try:
            previous = pin(root, repo["commit"])
        except DevflowError as error:
            base._fail(f"cannot resolve pinned commit {service}={repo['commit']}: {error}")
        if previous["tree_digest"] != repo["tree_digest"]:
            base._fail(f"pinned Git tree changed for service {service}: {root}")
    roots = {Path(repo["root"]) for repo in repositories.values()}
    current = {root: base._diagnostics(root) for root in sorted(roots)}
    bindings, scenarios, stale, input_errors = _test_inputs(state, pin)
    known_runs = {}
    for service, repo in repositories.items():
        binding = bindings.get(f"service:{service}")
        design = binding.get("design") if isinstance(binding, dict) else None
        run_id = design.get("run_id") if isinstance(design, dict) else None
        if (isinstance(run_id, str) and base._RUN.fullmatch(run_id)
                and all(binding.get(key) == repo[key] for key in ("root", "commit", "tree_digest"))):
            known_runs.setdefault((Path(repo["root"]), repo["commit"]), set()).add(run_id)

    @cache
    def business(root, commit):
        return _business(root, commit, pin, known_runs)

    try:
        base._match_outputs(state.get("seal", {}).get("outputs", {}), base._outputs(base.checked_path(project, qa)))
    except (DevflowError, OSError) as error:
        input_errors[None] = str(error)

    result = {}
    for service, repo in sorted(repositories.items()):
        root = Path(repo["root"])
        head = current[root]["head"]
        old = repo["commit"]
        target = explicit.get(service) or pin(root, head)
        commit = target["commit"]
        biz_status, biz_commit, design, biz_reason = business(root, commit)
        if biz_status == "stale":
            biz_reason = f"biz-flow 已验收源码基线 {biz_commit} 不覆盖目标 {commit}：{biz_reason}"
        binding = bindings.get(f"service:{service}")
        test_error = input_errors.get(None) or input_errors.get(service)
        test_commit = None
        if isinstance(binding, dict) and binding.get("service") == service and binding.get("root") == repo["root"]:
            value = binding.get("commit")
            if isinstance(value, str) and base._SHA.fullmatch(value):
                test_commit = value
        try:
            _test_binding(state, service, binding, target, scenarios.get(service, []), material_digest)
        except (DevflowError, OSError) as error:
            test_error = test_error or str(error)
        action, reason = _next_action(biz_status, biz_reason, design, commit, binding, test_error, stale.get(service, []))
        result[service] = {
            **current[root], "commit": old, "tree_digest": repo["tree_digest"],
            "changed_files": changed(root, old, head), "target_changed_files": changed(root, old, commit),
            "outcome": "affected" if head != old else "dirty" if current[root]["dirty"] else "unchanged",
            "target_commit": commit, "biz_commit": biz_commit, "test_commit": test_commit,
            "biz_status": biz_status, "next_action": action, "reason": redact(reason),
        }
    return {"repositories": result}
