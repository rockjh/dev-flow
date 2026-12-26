"""Typed tasks and host-attested receipts; child IDs are never proof of real execution."""
from __future__ import annotations

from dataclasses import replace

from ..core.agents import parse_timestamp, validate_active_observations
from ..core.errors import DevflowError, ExitCode
from . import SCHEMA_VERSION
from .models import (ArchitectureModel, HostExecutionReport, HostTask, HostTaskResult, HostSubmission, TaskPackage)
from .repository import digest, stable_id, to_dict
from .validation import validate_model


class HostHandoff:
    def __init__(self, *, allow_fixtures: bool = False):
        self.allow_fixtures = allow_fixtures

    def prepare(self, manifest, entries, *, source_fingerprint: str, source_commit: str, handoff_root: str) -> TaskPackage:
        tasks = tuple(
            HostTask(stable_id("T", manifest.run_id, entry), (entry,), f"{stable_id('T', manifest.run_id, entry)}/result.json")
            for entry in entries
        )
        return TaskPackage(manifest.run_id, tasks, manifest.execution_mode, manifest.execution_approval,
                           digest(tasks), source_fingerprint, manifest.project_path, source_commit, handoff_root)

    @staticmethod
    def _fail(message: str) -> None:
        raise DevflowError("GATE_FAILED", message, ExitCode.GATE_FAILED)

    def execution_report(self, package: TaskPackage, submission: HostSubmission) -> HostExecutionReport:
        """校验声明的观察记录；JSON 本身不能证明宿主工具真实运行。"""
        fail = self._fail

        def timestamp(value):
            try:
                return parse_timestamp(value)
            except (ValueError, TypeError) as exc:
                raise DevflowError("GATE_FAILED", "invalid execution observation time", ExitCode.GATE_FAILED) from exc

        successful = {r.task_id: r for r in submission.receipts if r.status == "success"}
        results = {r.task_id: r for r in submission.results}
        tasks = {t.task_id: t for t in package.tasks}
        if package.execution_mode == "native" and package.execution_approval:
            fail("native task package cannot carry serial execution approval")
        intervals, previous, host_attempt_intervals = {}, {}, {}
        for receipt in submission.receipts:
            if receipt.record_origin not in {"host-attested", "fixture"} or (receipt.record_origin == "fixture" and not self.allow_fixtures):
                fail("fixture or unrecognized receipts are not host execution evidence")
            if receipt.task_id not in tasks or receipt.package_hash != digest(package) or receipt.scope_ids != tasks[receipt.task_id].scope_ids or receipt.attempt < 1:
                fail("receipt package, attempt or scope mismatch")
            if receipt.status not in {"success", "failed", "interrupted", "timeout", "spawn_failed"}:
                fail("receipt has an unsupported execution status")
            earlier = previous.setdefault(receipt.task_id, [])
            if (earlier and (earlier[-1].status == "success" or receipt.attempt != earlier[-1].attempt + 1)) or (not earlier and receipt.attempt != 1):
                fail("task attempts must be consecutive and end at the first success")
            earlier.append(receipt)
            if receipt.status == "success":
                result = results.get(receipt.task_id)
                if result is None or result.attempt != receipt.attempt or receipt.result_hash != digest(result) or receipt.error:
                    fail("successful receipt does not bind its result attempt and hash")
            elif not receipt.error.strip() or receipt.result_hash:
                fail("failed execution attempt lacks its diagnostic or claims an unbound result")
            if receipt.time_source not in {"host", "coordinator_observed", "unavailable"}:
                fail("execution time source is invalid")
            times = tuple(timestamp(value) for value in (receipt.started_at, receipt.ended_at) if value)
            if (receipt.time_source == "unavailable" and times) or (len(times) == 2 and times[0] > times[1]):
                fail("execution observation times contradict their source or order")
            if len(earlier) > 1:
                prior = earlier[-2]
                if receipt.started_at and prior.ended_at and receipt.time_source == prior.time_source and timestamp(receipt.started_at) < timestamp(prior.ended_at):
                    fail("retry observation starts before its preceding attempt ended")
            if receipt.status == "spawn_failed" and receipt.child_agent_id:
                fail("failed startup cannot claim a spawned child")
            if package.execution_mode == "native":
                spawned = receipt.status != "spawn_failed"
                if receipt.execution_approval or receipt.degraded or receipt.child_count != int(spawned) or bool(receipt.child_agent_id.strip()) != spawned or not receipt.tool_references or any(not ref.strip() for ref in receipt.tool_references):
                    fail("native receipt lacks host-attested child/tool evidence")
            elif package.execution_mode != "serial" or not (package.execution_approval and receipt.status != "spawn_failed"
                      and receipt.degraded and not receipt.parallel and receipt.child_count == 0
                      and not receipt.child_agent_id and receipt.execution_approval == package.execution_approval):
                raise DevflowError("AUTHORIZATION_REQUIRED", "serial receipt lacks bound authorization or zero-child record", ExitCode.UNAUTHORIZED)
            if package.execution_mode == "native" and receipt.status != "spawn_failed" and receipt.time_source == "host" and len(times) == 2:
                owned = host_attempt_intervals.setdefault(receipt.child_agent_id, [])
                if any(max(prior[0], times[0]) < min(prior[1], times[1]) for prior in owned):
                    fail("one child agent cannot own overlapping host task intervals")
                owned.append(times)
            if receipt.status != "spawn_failed" and len(times) == 2:
                intervals[receipt.task_id, receipt.attempt] = times
        launched = {(r.task_id, r.attempt): r for r in submission.receipts
                    if package.execution_mode == "native" and r.status != "spawn_failed"}
        parallel_attempts = set()
        for left_id, left in launched.items():
            for right_id, right in launched.items():
                if left_id < right_id and left.task_id != right.task_id and left.time_source == right.time_source == "host" and left_id in intervals and right_id in intervals:
                    if max(intervals[left_id][0], intervals[right_id][0]) < min(intervals[left_id][1], intervals[right_id][1]):
                        parallel_attempts.update((left_id, right_id))
        for observation in submission.active_observations:
            active = observation.active_task_ids
            observed = timestamp(observation.observed_at)
            active_attempts = tuple(zip(active, observation.active_attempts))
            if (len(observation.active_attempts) != len(active) or not set(active_attempts) <= launched.keys()
                    or package.execution_mode != "native"):
                fail("active observation does not bind simultaneous independent native tasks")
            bindings = {task: launched[task, attempt].child_agent_id for task, attempt in active_attempts}
            if (validate_active_observations([to_dict(observation)], bindings)
                    or observation.active_child_agent_ids != tuple(bindings[task] for task in active)):
                fail("active observation does not bind simultaneous independent native tasks")
            for identity in active_attempts:
                receipt = launched[identity]
                if receipt.time_source == observation.time_source and (
                    receipt.started_at and observed < timestamp(receipt.started_at)
                    or receipt.ended_at and observed > timestamp(receipt.ended_at)
                ):
                    fail("active observation falls outside the declared task observations")
            parallel_attempts.update(active_attempts)
        if any(receipt.parallel and (receipt.task_id, receipt.attempt) not in parallel_attempts for receipt in submission.receipts):
            fail("parallel claim lacks an overlapping host interval or active observation")
        child_ids = tuple(sorted({r.child_agent_id for r in successful.values() if r.child_agent_id}))
        if submission.completed_child_agents != len(child_ids):
            fail("completed child count differs from the unique successful child agent set")
        if submission.permission_enforcement not in {"shared_workspace_instructions", "host_sandbox", "staging_patch", "worktree"}:
            fail("missing or unsupported permission enforcement description")
        return HostExecutionReport(package.run_id, digest(package), package.execution_mode, package.execution_mode == "serial",
                                   bool(parallel_attempts), len(child_ids), child_ids, len(successful), len(submission.receipts),
                                   "fixture" if any(r.record_origin == "fixture" for r in submission.receipts) else "host-attested",
                                   "structure-and-consistency-only", submission.permission_enforcement)

    def validate_attempt_history(self, package: TaskPackage, submission: HostSubmission, previous: HostSubmission) -> None:
        """只保留已拒绝提交中有效的失败前缀；失败尝试不得被抹掉。"""
        package_hash = digest(package)
        if previous.run_id != package.run_id or previous.package_hash != package_hash:
            return
        tasks = {task.task_id: task for task in package.tasks}
        current = {(receipt.task_id, receipt.attempt): receipt for receipt in submission.receipts}
        prefixes = {}
        for receipt in previous.receipts:
            if (receipt.status not in {"failed", "interrupted", "timeout", "spawn_failed"}
                    or receipt.task_id not in tasks or receipt.package_hash != package_hash
                    or receipt.scope_ids != tasks[receipt.task_id].scope_ids):
                continue
            prefix = prefixes.get(receipt.task_id, ()) + (receipt,)
            try:
                self.execution_report(package, replace(previous, receipts=tuple(replace(item, parallel=False) for item in prefix),
                                                       results=(), completed_child_agents=0, active_observations=()))
            except DevflowError:
                continue
            prefixes[receipt.task_id] = prefix
            retained = current.get((receipt.task_id, receipt.attempt))
            if retained is None or digest(retained) != digest(receipt):
                raise DevflowError("GATE_FAILED", "previous failed attempt must be retained unchanged before retry", ExitCode.GATE_FAILED)

    def validate(self, package: TaskPackage, submission: HostSubmission) -> tuple[ArchitectureModel, ...]:
        if submission.run_id != package.run_id or submission.package_hash != digest(package):
            self._fail("host submission identity is invalid")
        if package.protocol_version != SCHEMA_VERSION or package.scope_fingerprint != digest(package.tasks):
            self._fail("frozen task package is invalid")
        expected = {task.task_id for task in package.tasks}
        result_ids = [result.task_id for result in submission.results]
        if len(result_ids) != len(set(result_ids)) or set(result_ids) != expected:
            self._fail("submission results do not cover exactly the declared tasks")
        report = self.execution_report(package, submission)
        if not report.completed_tasks and package.tasks:
            self._fail("host submission has no successful task")
        results = {result.task_id: result for result in submission.results}
        tasks = {task.task_id: task for task in package.tasks}
        successful = {receipt.task_id for receipt in submission.receipts if receipt.status == "success"}
        if successful != expected:
            self._fail("every declared task requires one successful host receipt")
        produced: list[ArchitectureModel] = []
        for receipt in submission.receipts:
            if receipt.status != "success":
                continue
            result, task = results[receipt.task_id], tasks[receipt.task_id]
            if result.evidence_queries:
                self._fail("host reported unproven facts; start a new run after resolving them")
            if any(not diagnostic.strip() for diagnostic in result.diagnostics) or not result.diagnostics:
                self._fail("architecture analysis requires an independent analysis diagnostic")
            model = result.analysis
            if model is None:
                self._fail("successful architecture task requires an analysis model")
            if tuple([model.scope_id]) != task.scope_ids:
                self._fail("task analysis must cover exactly its declared scope")
            if any(not item.strip() for item in result.diagnostics):
                self._fail("diagnostics must be non-blank")
            produced.append(model)
        if len({model.scope_id for model in produced}) != len(produced):
            self._fail("multiple tasks supplied the same architecture scope")
        ordered = tuple(next(model for model in produced if model.scope_id == entry)
                        for task in package.tasks for entry in task.scope_ids)
        return ordered
