"""Frozen task packages and consistency validation for the session handoff."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path

from ..core.agents import parse_timestamp, validate_active_observations
from ..core.artifacts import state_root, write_json
from ..core.schema import BIZ_FLOW_SUBMISSION_SCHEMA, BIZ_FLOW_INTERACTION_REVIEW_SCHEMA, validate_schema
from .validation import DOCUMENT_BODY_DIGEST_VERSION, digest
from .git import source_view
from .paths import io_path, is_alias, snapshot_files

PROTOCOL_VERSION = "5.3"


def run_path(run_id: str) -> Path:
    # User-supplied run IDs must never escape the authoritative state directory.
    if len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
        raise ValueError("RUN_ID_INVALID")
    return state_root() / "biz-flow" / f"{run_id}.json"


def source_path(run_id: str) -> Path:
    parent = run_path(run_id).parent
    run_root = parent / run_id
    source = run_root / "source"
    if (any(is_alias(io_path(path)) for path in (run_root, source))
            or run_root.resolve().parent != parent.resolve()
            or source.resolve().parent != run_root.resolve()):
        raise ValueError("SOURCE_PATH_UNSAFE")
    return source


def protected_hashes(project: Path, docs_root: Path, *, include_version=True) -> dict[str, str]:
    # The user's checkout can change independently of this run (C3). Freeze
    # business assets and locks; validate the archive snapshot separately.
    names = set()
    result = {}
    names.update(p.relative_to(project).as_posix() for p in docs_root.rglob("*") if p.is_file() or p.is_symlink())
    transient = {"biz-flow-discovery.json", "biz-flow-modules.json", "biz-flow-failures.log", "biz-flow-run.lock"}
    for name in sorted(names):
        if not name:
            continue
        path = project / name
        if path.is_symlink() or not path.resolve().is_relative_to(project.resolve()):
            raise ValueError("SOURCE_PATH_UNSAFE")
        relative = path.relative_to(docs_root)
        if path.parent.resolve() == docs_root.resolve() and (
                path.suffix == ".md" or path.name in transient or path.name == "biz-flow-doc-generator-version.json"):
            # Markdown and the version lock have separate frozen-input checks.
            continue
        result[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "missing"
    if include_version:
        version = docs_root / "biz-flow-doc-generator-version.json"
        if version.is_symlink() or not version.resolve().is_relative_to(project.resolve()):
            raise ValueError("VERSION_PATH_UNSAFE")
        result[version.relative_to(project).as_posix()] = hashlib.sha256(version.read_bytes()).hexdigest()
    return result


def snapshot_sources(project: Path, commit: str, files: list[str], run_id: str) -> tuple[Path, str]:
    root = source_path(run_id)
    filesystem_root = io_path(root)
    if filesystem_root.exists():
        snapshot_files(root)
    hashes = {}
    # One archive replaces one git subprocess per source file.  The snapshot
    # is the exact same export view used by discovery (including attributes).
    with source_view(project, commit) as (view, _):
        for relative in files:
            destination = filesystem_root / relative
            if not destination.resolve().is_relative_to(filesystem_root.resolve()):
                raise ValueError("SOURCE_PATH_UNSAFE")
            content = (view / relative).read_bytes()
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.is_file() or destination.read_bytes() != content:
                destination.write_bytes(content)
            hashes[relative] = hashlib.sha256(content).hexdigest()
    write_json(filesystem_root.parent / "source-hashes.json", hashes)
    return root, digest(hashes)


def validate_package(manifest: dict) -> list[str]:
    import json
    errors = []
    path = run_path(manifest["run_id"]).with_suffix(".tasks.json")
    package = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(package, dict) or package.get("protocol_version") != PROTOCOL_VERSION or package.get("domain") != "biz-flow":
        return ["UNSUPPORTED_TASK_PACKAGE: prepare a new biz-flow run, do not convert stored packages"]
    if package.get("document_body_digest_version") != DOCUMENT_BODY_DIGEST_VERSION:
        return ["DOCUMENT_BODY_DIGEST_VERSION_UNSUPPORTED: 正文摘要算法已变化，请重新 prepare，不转换历史摘要"]
    if (not isinstance(package.get("document_body_digests"), dict)
            or package["document_body_digests"] != manifest.get("document_body_digests")):
        errors.append("PACKAGE_BINDING_MISMATCH: document_body_digests")
    if digest(package) != manifest["package_hash"] or package["tasks"] != manifest["tasks"]:
        errors.append("TASK_PACKAGE_CHANGED")
    for key in ("run_id", "project_root", "source_commit", "source_fingerprint", "mapping_hash",
                "source_status", "adapter_version", "verified_evidence", "entry_facts", "version_input_hash", "workspace",
                "change_review_available", "change_review_unavailable_reason", "dependency_sources", "sources_hash"):
        if package.get(key) != manifest.get(key):
            errors.append("PACKAGE_BINDING_MISMATCH: " + key)
    bindings = manifest["dependency_sources"]
    if digest(bindings) != manifest["sources_hash"]:
        errors.append("DEPENDENCY_SOURCES_HASH_MISMATCH")
    if bindings and not errors:
        from .dependency_sources import validate_dependencies
        hash_file = io_path(source_path(manifest["run_id"]).parent / "source-hashes.json")
        if is_alias(hash_file) or not hash_file.is_file() or hash_file.stat().st_nlink != 1:
            errors.append("DEPENDENCY_PROJECT_SOURCE_INDEX_UNSAFE")
        else:
            hashes = json.loads(hash_file.read_text(encoding="utf-8"))
            if not isinstance(hashes, dict) or any(digest(hashes) != task["snapshot_hash"] for task in manifest["tasks"]):
                errors.append("DEPENDENCY_PROJECT_SOURCE_INDEX_CHANGED")
            else:
                errors.extend(validate_dependencies(Path(manifest["project_root"]), manifest["source_commit"],
                    list(hashes), manifest["run_id"], bindings,
                    snapshot_cleaned=manifest.get("status") == "accepted" and manifest.get("snapshot_cleaned", False)))
    # 任务里的核对项经 task_hash -> package_hash -> 提交绑定受保护，清单中的
    # change_review_items 则是可写状态：必须与任务里的分发结果一致，否则删除清单中的
    # 核对项就能让 collect 误以为没有核对项需要处置。entry_ids 为空的核对项不属于任何
    # 任务，只保存在清单中，由运行级处置覆盖。
    frozen = manifest.get("change_review_items")
    if frozen is not None:
        # 同一个核对项可被多个入口可达，会出现在每个入口的任务里：按 item_id 去重后再与清单比较。
        distributed = {item["item_id"]: item for task in manifest["tasks"] for item in task.get("change_review_items") or []}
        if sorted(distributed.values(), key=lambda item: item["item_id"]) != sorted(
                (item for item in frozen if item["entry_ids"]), key=lambda item: item["item_id"]):
            errors.append("TASK_CHANGE_REVIEW_ITEMS_MISMATCH")
        for task in manifest["tasks"]:
            # 任务只携带 entry_ids 包含该入口的核对项，且不修改核对项内容。
            if any(item not in frozen or task["entry_id"] not in item["entry_ids"]
                   for item in task.get("change_review_items") or []):
                errors.append("TASK_CHANGE_REVIEW_ITEMS_MISMATCH")
    if digest(manifest["mapping"]) != manifest["mapping_hash"]:
        errors.append("MAPPING_HASH_MISMATCH")
    checked_snapshots = set()
    for task in manifest["tasks"]:
        if digest({key: value for key, value in task.items() if key != "task_hash"}) != task["task_hash"]:
            errors.append("TASK_HASH_MISMATCH")
        if digest(manifest["entry_facts"][task["entry_id"]]) != task["input_hash"]:
            errors.append("TASK_INPUT_MISMATCH")
        if task.get("sources_hash") != manifest["sources_hash"]:
            errors.append("TASK_SOURCES_HASH_MISMATCH")
        root = source_path(manifest["run_id"])
        if Path(task["source_snapshot"]) != root:
            errors.append("SOURCE_SNAPSHOT_SCOPE_MISMATCH")
            continue
        if manifest.get("status") == "accepted" and manifest.get("snapshot_cleaned"):
            continue  # Canonical facts are still rebuilt from the fixed commit.
        key = (str(root), task["snapshot_hash"])
        if key in checked_snapshots:
            continue
        checked_snapshots.add(key)
        files = snapshot_files(root)
        hashes = {p.relative_to(io_path(root)).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in files}
        if digest(hashes) != task["snapshot_hash"]:
            errors.append("SOURCE_SNAPSHOT_CHANGED")
    return errors


SUBMISSION_FIELDS = ("protocol_version", "run_id", "source_fingerprint", "mapping_hash", "package_hash",
                     "mode", "parallel", "completed_child_agents", "serial_approval", "execution", "results",
                     "interaction_review")


def validate_interaction_reviews(manifest: dict, submitted: dict, *, entry_ids=None) -> list[str]:
    """独立源码复核与分析结果绑定；实际工具执行由宿主协调者负责。"""
    errors = []
    results = submitted.get("results", {})
    records = submitted.get("interaction_review") or {}
    if not isinstance(records, dict):
        return ["INTERACTION_REVIEW_INVALID"]
    tasks = {task["entry_id"]: task for task in manifest["tasks"]}
    expected = {entry for entry, result in results.items() if result.get("kind") == "analysis"}
    if entry_ids is None:
        for entry in sorted(set(records) - expected):
            errors.append(f"ENTRY_RESULT_INVALID {entry}: INTERACTION_REVIEW_UNRELATED")
    else:
        expected &= set(entry_ids)
    for entry in sorted(expected):
        prefix = f"ENTRY_RESULT_INVALID {entry}: "
        record = records.get(entry)
        if not isinstance(record, dict):
            errors.append(prefix + "INTERACTION_REVIEW_MISSING")
            continue
        if validate_schema(BIZ_FLOW_INTERACTION_REVIEW_SCHEMA, record):
            errors.append(prefix + "INTERACTION_REVIEW_INVALID")
            continue
        value, task = results[entry], tasks.get(entry)
        if not task or any(record.get(key) != required for key, required in (
                ("run_id", manifest["run_id"]), ("task_hash", task["task_hash"] if task else None),
                ("sources_hash", manifest["sources_hash"]), ("result_hash", digest(value)))):
            errors.append(prefix + "INTERACTION_REVIEW_BINDING_MISMATCH")
            continue
        flow = value["analysis"].get("business_flow") or {}
        coverage, interactions = flow.get("interaction_coverage", []), flow.get("interactions", [])
        proofs = {proof["evidence_id"] for proof in flow.get("sources", [])}
        refs = set(record.get("evidence_refs", []))
        if (set(record.get("coverage_ids", [])) != {row["coverage_id"] for row in coverage}
                or set(record.get("interaction_ids", [])) != {row["interaction_id"] for row in interactions}
                or not coverage or not refs or not refs <= proofs
                or any(not refs.intersection(row.get("target_refs", [])) for row in coverage)
                or any(not refs.intersection(row.get("evidence_refs", [])) for row in interactions)):
            errors.append(prefix + "INTERACTION_REVIEW_COVERAGE_MISMATCH")
        if (record.get("status") != "confirmed" or record.get("findings")
                or not record.get("tool_references") or any(not ref.strip() for ref in record["tool_references"])):
            errors.append(prefix + "INTERACTION_REVIEW_UNRESOLVED")
    return errors


def _valid_receipt_times(receipt: dict) -> bool:
    try:
        start, end = receipt["started_at"], receipt["finished_at"]
        if receipt["time_source"] == "unavailable":
            if start is not None or end is not None:
                raise ValueError("unavailable timestamps supplied")
        else:
            if start is not None:
                parse_timestamp(start)
            if end is not None:
                parse_timestamp(end)
            if start is not None and end is not None and parse_timestamp(start) > parse_timestamp(end):
                raise ValueError("time reversed")
        reclaimed = receipt["reclaimed_at"]
        if receipt["reclaim_state"] == "reclaimed":
            if not reclaimed or not end or parse_timestamp(reclaimed) < parse_timestamp(end):
                raise ValueError("reclamation evidence missing")
        elif reclaimed is not None:
            raise ValueError("unobserved reclamation supplied")
    except (TypeError, ValueError):
        return False
    return True


def review_requires_reanalysis(manifest, rejected, task, original):
    """只将可信绑定的明确复核差异视为必须重新分析，不冻结格式错误或缺少复核。"""
    if not original or original.get("kind") != "analysis":
        return False
    analysis = original["analysis"]
    records = rejected.get("interaction_review")
    record = records.get(task["entry_id"]) if isinstance(records, dict) else None
    return (isinstance(record, dict) and not validate_schema(BIZ_FLOW_INTERACTION_REVIEW_SCHEMA, record)
            and record["status"] == "unresolved" and any(finding.strip() for finding in record["findings"])
            and all(ref.strip() for ref in record["tool_references"])
            and analysis.get("entry_id") == task["entry_id"]
            and analysis.get("facts_hash") == task["input_hash"]
            and analysis.get("source_fingerprint") == manifest["source_fingerprint"]
            and analysis.get("sources_hash") == manifest["sources_hash"]
            and record["run_id"] == manifest["run_id"] and record["task_hash"] == task["task_hash"]
            and record["result_hash"] == digest(original) and record["sources_hash"] == manifest["sources_hash"])


def validate_execution(manifest: dict, submitted: dict, *, allow_fixture: bool = False) -> list[str]:
    errors = validate_schema(BIZ_FLOW_SUBMISSION_SCHEMA, submitted)
    if errors:
        return errors
    for key in ("run_id", "source_fingerprint", "mapping_hash", "package_hash"):
        if submitted[key] != manifest[key]:
            errors.append(f"HANDOFF_BINDING_MISMATCH: {key}")
    tasks = {task["task_id"]: task for task in manifest["tasks"]}
    entries = {task["entry_id"] for task in tasks.values()}
    if set(submitted["results"]) != entries:
        errors.append("RESULT_COVERAGE_MISMATCH")
    receipts = submitted["execution"]["receipts"]
    observations = submitted["execution"]["active_observations"]
    bound_fields = ("run_id", "source_fingerprint", "mapping_hash", "package_hash")
    histories = [rejected for rejected in manifest.get("rejected_submissions", [])
                 if isinstance(rejected, dict)
                 and not validate_schema(BIZ_FLOW_SUBMISSION_SCHEMA, {**rejected, "interaction_review": {}})
                 and all(rejected[key] == manifest[key] for key in bound_fields)]
    if submitted["mode"] == "serial":
        authorization = submitted["serial_approval"]
        if not authorization or set(authorization["scope"]) != entries or len(authorization["scope"]) != len(entries):
            errors.append("SERIAL_AUTHORIZATION_INVALID")
        if receipts or observations or submitted["completed_child_agents"] != 0 or submitted["parallel"]:
            errors.append("SERIAL_EXECUTION_FLAGS_INVALID")
        if any(item.get("execution", {}).get("receipts") for item in manifest.get("rejected_submissions", [])):
            errors.append("SERIAL_REQUIRES_NEW_RUN_AFTER_NATIVE_ATTEMPT")
        # 串行没有可核对的 attempt；明确复核驳回后只能新建运行并重新分析。
        for rejected in histories:
            approval = rejected["serial_approval"]
            if (rejected["mode"] != "serial" or not approval or set(approval["scope"]) != entries
                    or len(approval["scope"]) != len(entries) or rejected["execution"]["receipts"]
                    or rejected["execution"]["active_observations"] or rejected["parallel"] or rejected["completed_child_agents"]):
                continue
            for task in tasks.values():
                if review_requires_reanalysis(manifest, rejected, task, rejected["results"].get(task["entry_id"])):
                    errors.append(f"ENTRY_RESULT_INVALID {task['entry_id']}: INTERACTION_REVIEW_RETRY_REQUIRED: 串行复核驳回，请重新 prepare")
        return errors
    if submitted["serial_approval"] is not None:
        errors.append("NATIVE_SERIAL_AUTHORIZATION_INVALID")
    received = {(receipt["task_id"], receipt["attempt"]): receipt for receipt in receipts}
    failure_fields = ("run_id", "task_id", "batch_id", "task_hash", "input_hash", "attempt", "status", "child_agent_id",
                      "result_hash", "error", "record_origin", "tool_references", "time_source", "started_at",
                      "finished_at", "reclaim_state", "reclaimed_at")
    historical_successes, rejected_attempts = {}, {}
    for rejected in histories:
        # 独立复核可能失败，但已实际执行的有效回执不能在重试时丢弃或改写。
        if rejected["mode"] != "native" or rejected["serial_approval"] is not None:
            continue
        attempt_history = defaultdict(list)
        for receipt in rejected["execution"]["receipts"]:
            attempt_history[receipt["task_id"]].append(receipt["attempt"])
        for failed in rejected["execution"]["receipts"]:
            task = tasks.get(failed["task_id"])
            spawned = failed["status"] != "spawn_failed"
            child = failed["child_agent_id"]
            success = failed["status"] == "success"
            original = rejected["results"].get(task["entry_id"]) if task else None
            result_valid = (original is not None and failed["result_hash"] == digest(original)
                            and failed["error"] is None) if success else (
                                bool(failed["error"] and failed["error"].strip()) and failed["result_hash"] is None)
            numbers = sorted(attempt_history[failed["task_id"]])
            if (task is None or not result_valid or failed["run_id"] != manifest["run_id"]
                    or failed["task_hash"] != task["task_hash"] or failed["input_hash"] != task["input_hash"]
                    or not failed["batch_id"].strip() or numbers != list(range(1, len(numbers) + 1))
                    or not spawned and child is not None or spawned and (not isinstance(child, str) or not child.strip())
                    or any(not reference.strip() for reference in failed["tool_references"])
                    or failed["record_origin"] != "host-attested" and not allow_fixture
                    or not _valid_receipt_times(failed)
                    or not spawned and (failed["reclaim_state"] == "reclaimed" or failed["reclaimed_at"] is not None)):
                continue
            current = received.get((failed["task_id"], failed["attempt"]))
            if current is None:
                errors.append("NATIVE_SUCCESS_HISTORY_MISSING" if success else "NATIVE_FAILURE_HISTORY_MISSING")
            elif any(current[key] != failed[key] for key in failure_fields):
                errors.append("NATIVE_SUCCESS_HISTORY_CHANGED" if success else "NATIVE_FAILURE_HISTORY_CHANGED")
            elif success:
                historical_successes[(failed["task_id"], failed["attempt"])] = failed["result_hash"]
                if failed["attempt"] == max(numbers) and review_requires_reanalysis(manifest, rejected, task, original):
                    rejected_attempts[failed["task_id"]] = max(failed["attempt"], rejected_attempts.get(failed["task_id"], 0))
    successes = {}
    launched = {}
    attempts = set()
    all_attempts = {}
    for receipt in receipts:
        task = tasks.get(receipt["task_id"])
        if task is None:
            errors.append("NATIVE_UNKNOWN_TASK")
            continue
        identity = (receipt["task_id"], receipt["attempt"])
        if identity in attempts:
            errors.append("NATIVE_DUPLICATE_ATTEMPT")
        attempts.add(identity)
        all_attempts.setdefault(receipt["task_id"], []).append(receipt["attempt"])
        if (receipt["run_id"] != manifest["run_id"] or receipt["task_hash"] != task["task_hash"]
                or receipt["input_hash"] != task["input_hash"]):
            errors.append("NATIVE_RECEIPT_BINDING_MISMATCH")
        if receipt["record_origin"] != "host-attested" and not allow_fixture:
            errors.append("FIXTURE_NOT_ACCEPTABLE")
        spawn_failed = receipt["status"] == "spawn_failed"
        child = receipt["child_agent_id"]
        if (spawn_failed and child is not None) or (not spawn_failed and (not isinstance(child, str) or not child.strip())):
            errors.append("NATIVE_CHILD_ID_INVALID")
        if not spawn_failed and isinstance(child, str) and child.strip():
            launched[f'{receipt["task_id"]}:{receipt["attempt"]}'] = receipt
        if any(not reference.strip() for reference in receipt["tool_references"]):
            errors.append("NATIVE_TOOL_REFERENCE_INVALID")
        if not receipt["batch_id"].strip():
            errors.append("NATIVE_BATCH_ID_INVALID")
        if receipt["status"] == "success":
            previous = successes.get(receipt["task_id"])
            if previous is not None and previous["attempt"] == receipt["attempt"]:
                errors.append("NATIVE_DUPLICATE_SUCCESS")
            elif previous is None or receipt["attempt"] > previous["attempt"]:
                # 业务结果校验失败后允许同一任务按更高 attempt 重试。
                successes[receipt["task_id"]] = receipt
            result = submitted["results"].get(task["entry_id"])
            if (result is None or not isinstance(receipt["result_hash"], str)
                    or receipt["result_hash"] != historical_successes.get(identity, digest(result)) or receipt["error"] is not None):
                errors.append("NATIVE_RESULT_HASH_MISMATCH")
        elif not receipt["error"] or not receipt["error"].strip() or receipt["result_hash"] is not None:
            errors.append("NATIVE_FAILURE_EVIDENCE_INVALID")
        if spawn_failed and (receipt["reclaim_state"] == "reclaimed" or receipt["reclaimed_at"] is not None):
            errors.append("NATIVE_FAILURE_EVIDENCE_INVALID")
        if not _valid_receipt_times(receipt):
            errors.append("NATIVE_RECEIPT_TIME_INVALID")
    if set(successes) != set(tasks):
        errors.append("NATIVE_EXECUTION_RECEIPTS_INCOMPLETE")
    for task_id, receipt in successes.items():
        task = tasks[task_id]
        result = submitted["results"].get(task["entry_id"])
        if result is None or receipt["result_hash"] != digest(result):
            errors.append("NATIVE_RESULT_HASH_MISMATCH")
        if receipt["attempt"] <= rejected_attempts.get(task_id, 0):
            errors.append(f"ENTRY_RESULT_INVALID {task['entry_id']}: INTERACTION_REVIEW_RETRY_REQUIRED: 已驳回 attempt {rejected_attempts[task_id]}，需要新的成功回执")
    for task_id, values in all_attempts.items():
        if sorted(values) != list(range(1, len(values) + 1)):
            errors.append("NATIVE_ATTEMPT_SEQUENCE_INVALID")
        if task_id in successes and successes[task_id]["attempt"] != max(values):
            errors.append("NATIVE_SUCCESS_NOT_FINAL")
    for task_id in all_attempts:
        history = [receipt for receipt in receipts if receipt["task_id"] == task_id]
        for previous, current in zip(history, history[1:]):
            if previous["time_source"] == current["time_source"] and previous["finished_at"] and current["started_at"]:
                try:
                    if parse_timestamp(current["started_at"]) < parse_timestamp(previous["finished_at"]):
                        errors.append("NATIVE_RETRY_TIME_INVALID")
                except (TypeError, ValueError):
                    errors.append("NATIVE_RECEIPT_TIME_INVALID")
    if submitted["completed_child_agents"] != len({receipt["child_agent_id"] for receipt in successes.values()}):
        errors.append("NATIVE_CHILD_COUNT_MISMATCH")
    bindings = {key: receipt["child_agent_id"] for key, receipt in launched.items()}
    errors.extend(validate_active_observations(observations, bindings))
    for observation in observations:
        if not isinstance(observation, dict) or not isinstance(observation.get("active_task_ids"), list):
            continue
        try:
            moment = parse_timestamp(observation["observed_at"])
            active = [launched[key] for key in observation["active_task_ids"] if key in launched]
            if len({receipt["task_id"] for receipt in active}) != len(observation["active_task_ids"]):
                errors.append("ACTIVE_OBSERVATION_INVALID")
            for receipt in active:
                if receipt["time_source"] != observation["time_source"]:
                    continue
                if (receipt["started_at"] and moment < parse_timestamp(receipt["started_at"])
                        or receipt["finished_at"] and moment > parse_timestamp(receipt["finished_at"])):
                    errors.append("ACTIVE_OBSERVATION_OUTSIDE_TASK")
        except (KeyError, TypeError, ValueError):
            errors.append("ACTIVE_OBSERVATION_TIME_INVALID")
    host_intervals = [r for r in launched.values() if r["time_source"] == "host" and r["started_at"] and r["finished_at"]]
    overlap = False
    if "NATIVE_RECEIPT_TIME_INVALID" not in errors:
        for index, left in enumerate(host_intervals):
            for right in host_intervals[index + 1:]:
                if left["task_id"] == right["task_id"]:
                    continue
                if max(parse_timestamp(left["started_at"]), parse_timestamp(right["started_at"])) < min(parse_timestamp(left["finished_at"]), parse_timestamp(right["finished_at"])):
                    if left["child_agent_id"] == right["child_agent_id"]:
                        errors.append("NATIVE_CHILD_INTERVAL_OVERLAP")
                    else:
                        overlap = True
    if submitted["parallel"] != bool(observations or overlap):
        errors.append("PARALLEL_EVIDENCE_MISMATCH")
    return sorted(set(errors))
