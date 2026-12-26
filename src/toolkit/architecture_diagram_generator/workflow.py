"""Typed application coordination; only this class decides run transitions."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import json

from .. import __version__
from ..core.artifacts import ProjectDomainLock, require_version_file, version_file, write_version_file
from ..core.errors import DevflowError, ExitCode
from . import SCHEMA_VERSION, SKILL_VERSION
from .models import (AcceptedBaseline, ArchitectureModels, ArtifactDigest, CheckRequest, CommitJournal, DocumentBundle,
                     HostSubmission, RenderReport, RuleResult, RunManifest, RunState, TaskPackage, ValidationReport,
                     VerificationRecord, WorkspaceGuard)
from .rendering import build_bundle, render_local
from .repository import bytes_digest, confined, decode, digest, now, stable_id, to_dict, validate_static_schema
from .validation import resolve_evidence, validate_bundle, validate_model


class ArchitectureWorkflow:
    def __init__(self, scanner, handoff, repository, committer, skill_root):
        self.scanner, self.handoff, self.repository, self.committer = scanner, handoff, repository, committer
        self.skill_root = skill_root

    def _path(self, context, run_id, name="manifest.json"):
        return str(self.repository.artifact_path(context, run_id, name))

    def _result(self, context, manifest, name="manifest.json", **data):
        return {"summary": f"{manifest.state.value}: {manifest.run_id}", "data": {"run_id": manifest.run_id, "state": manifest.state.value,
            "authority": self._path(context, manifest.run_id, name), **data}, "artifact_path": self._path(context, manifest.run_id, name)}

    def _load(self, context, run_id):
        manifest = self.repository.load(context, run_id)
        if (manifest.skill_version, manifest.schema_version, manifest.tool_version) != (SKILL_VERSION, SCHEMA_VERSION, __version__):
            raise DevflowError("GATE_FAILED", "run was created by a different runtime contract", ExitCode.GATE_FAILED)
        self.repository.validate_artifacts(context, manifest)
        return manifest

    @contextmanager
    def _operation(self, context, run_id, states, *, fail_run=True):
        with ProjectDomainLock(context.project, context.domain):
            manifest = self._load(context, run_id)
            if manifest.state not in states:
                raise DevflowError("GATE_FAILED", f"invalid state: {manifest.state.value}; expected {', '.join(str(s) for s in states)}", ExitCode.GATE_FAILED,
                                   details_path=self._path(context, run_id))
            try:
                yield manifest
            except DevflowError as exc:
                if not exc.details_path:
                    exc.details_path = self._path(context, run_id)
                if exc.exit_code not in {ExitCode.ARGUMENT, ExitCode.NOT_FOUND, ExitCode.AMBIGUOUS}:
                    latest = self.repository.load(context, run_id)
                    failed = replace(latest, state=RunState.FAILED if fail_run else latest.state, operation_errors=latest.operation_errors + (str(exc),))
                    self.repository.save(context, failed)
                raise

    def _cleanup_process_artifacts(self, context, run_id):
        """只清理已登记的渲染中间目录，保护未完成事务的恢复材料。"""
        root = self.repository.run_path(context, run_id)
        scratch = root / "tmp" / "render"
        if scratch.is_symlink() or hasattr(scratch, "is_junction") and scratch.is_junction():
            raise DevflowError("GATE_FAILED", "render temporary artifact alias is not permitted", ExitCode.GATE_FAILED)
        confined(scratch, root)
        if scratch.is_dir():
            for path in scratch.rglob("*"):
                confined(path, scratch)
            for path in sorted(scratch.rglob("*"), key=lambda item: len(item.parts), reverse=True):
                if path.is_symlink() or hasattr(path, "is_junction") and path.is_junction():
                    raise DevflowError("GATE_FAILED", "render temporary artifact alias is not permitted", ExitCode.GATE_FAILED)
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
            scratch.rmdir()

    def _recheck(self, context, manifest, *, check_assets=True):
        if not manifest.source_commit:
            raise DevflowError("GATE_FAILED", "frozen source commit is missing; start a new discover", ExitCode.GATE_FAILED)
        # 后续阶段只复核 discover 时冻结的提交，不读取当前 HEAD 或工作树。
        snapshot = self.scanner.snapshot(context, commit=manifest.source_commit)
        if snapshot.git_commit.lower() != manifest.source_commit.lower():
            raise DevflowError("GATE_FAILED", "frozen source commit is unavailable or changed; start a new discover", ExitCode.GATE_FAILED)
        if manifest.source_fingerprint != snapshot.fingerprint:
            raise DevflowError("GATE_FAILED", "frozen committed source snapshot changed; start a new discover", ExitCode.GATE_FAILED)
        if manifest.state in {RunState.PREPARED, RunState.COLLECTED, RunState.VERIFIED}:
            guard = self.repository.read_artifact(context, manifest.run_id, "workspace-guard.json", WorkspaceGuard)
            current = self._workspace_guard(context)
            if guard.baseline_digest != current.baseline_digest:
                raise DevflowError("GATE_FAILED", "parent baseline advanced since prepare", ExitCode.GATE_FAILED)
            if check_assets and guard.assets != current.assets:
                raise DevflowError("GATE_FAILED", "protected business assets changed (user file or edited asset); preserve changes and start a new run", ExitCode.GATE_FAILED)
        return snapshot

    def _workspace_guard(self, context):
        assets = []
        if context.assets.exists():
            for path in sorted(context.assets.rglob("*")):
                resolved = confined(path, context.project)
                if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                    raise DevflowError("GATE_FAILED", "protected asset alias is not permitted", ExitCode.GATE_FAILED)
                if resolved.is_file():
                    assets.append(ArtifactDigest(path.relative_to(context.project).as_posix(), bytes_digest(resolved.read_bytes())))
        return WorkspaceGuard(tuple(assets), digest(self.committer.baseline(context)))

    def init(self, request):
        context = request.project
        with ProjectDomainLock(context.project, context.domain):
            path = version_file(context.project, context.domain)
            if path.exists():
                baseline = self.committer.baseline(context)
            else:
                baseline = AcceptedBaseline(0, "", "", "", "", ())
                write_version_file(context.project, context.domain, {**to_dict(baseline), "generated_root": context.assets.relative_to(context.project).as_posix()})
            return {"summary": "initialized", "data": {"revision": baseline.revision, "skill_version": baseline.skill_version},
                    "artifact_path": str(path)}

    def discover(self, request):
        context = request.project
        if request.intent != "implementation":
            raise DevflowError("INVALID_ARGUMENT", "only implementation intent is supported", ExitCode.ARGUMENT)
        with ProjectDomainLock(context.project, context.domain):
            baseline = self.committer.baseline(context)
            snapshot = self.scanner.snapshot(context)
            if not snapshot.git_commit:
                raise DevflowError("GATE_FAILED", "committed Git snapshot is required; commit the source before discover", ExitCode.GATE_FAILED)
            declared = tuple(dict.fromkeys(selector.strip() for selector in request.entry_selectors))
            if any(not selector for selector in declared) or not declared:
                raise DevflowError("INVALID_ARGUMENT", "implementation intent requires at least one explicit non-blank --entry", ExitCode.ARGUMENT)
            run_id = self.repository.new_id()
            manifest = RunManifest(run_id, context.identity, str(context.project), request.intent, "", "", RunState.DISCOVERED,
                                   __version__, SKILL_VERSION, SCHEMA_VERSION, snapshot.fingerprint, digest(baseline),
                                   declared, (), (), now(), source_commit=snapshot.git_commit)
            self.repository.create(context, manifest)
            manifest = self.repository.record(context, manifest, "source-snapshot.json", snapshot)
            self.repository.save(context, manifest)
            return self._result(context, manifest, entries=len(declared), source_commit=snapshot.git_commit,
                                source_fingerprint=snapshot.fingerprint)

    def prepare(self, request):
        context = request.project
        if request.execution_mode not in {"native", "serial"}:
            raise DevflowError("INVALID_ARGUMENT", "execution mode must be native or serial", ExitCode.ARGUMENT)
        if not request.confirm or len(set(request.selected_entries)) != len(request.selected_entries):
            raise DevflowError("INVALID_ARGUMENT", "--confirm and an unambiguous entry selection are required", ExitCode.ARGUMENT)
        if request.execution_mode == "serial" and not request.execution_approval.strip():
            raise DevflowError("AUTHORIZATION_REQUIRED", "serial mode needs an existing explicit session authorization reference", ExitCode.UNAUTHORIZED)
        with self._operation(context, request.run_id, (RunState.DISCOVERED,)) as manifest:
            snapshot = self._recheck(context, manifest)
            entries = tuple(entry.strip() for entry in request.selected_entries) or tuple(manifest.selected_ids)
            if any(not entry for entry in entries):
                raise DevflowError("INVALID_ARGUMENT", "entry declarations must be non-blank", ExitCode.ARGUMENT)
            if not set(entries) <= set(manifest.selected_ids):
                raise DevflowError("TARGET_NOT_FOUND", "selected entry is not in the declared scope", ExitCode.NOT_FOUND)
            manifest = replace(manifest, selected_ids=entries, execution_mode=request.execution_mode,
                               execution_approval=request.execution_approval, expected_baseline_digest=digest(self.committer.baseline(context)), state=RunState.PREPARED)
            handoff_root = self.repository.artifact_path(context, request.run_id, "handoff")
            package = self.handoff.prepare(manifest, entries, source_fingerprint=snapshot.fingerprint,
                                           source_commit=manifest.source_commit, handoff_root=str(handoff_root))
            for name, value in (("task-package.json", package), ("workspace-guard.json", self._workspace_guard(context))):
                manifest = self.repository.record(context, manifest, name, value)
            self.repository.save(context, manifest)
            return self._result(context, manifest, "task-package.json", tasks=len(package.tasks), package_hash=digest(package),
                                execution_mode=manifest.execution_mode, handoff_state="tasks_prepared", host_capability="unknown",
                                next_action="Execute the prepared task package with the current session's native tools, then collect.",
                                execution_evidence="not_started", entries=list(entries))

    def _render(self, context, manifest, bundle: DocumentBundle, models=None) -> RenderReport:
        directory = self.repository.run_path(context, manifest.run_id) / "tmp" / "render"
        directory.mkdir(parents=True, exist_ok=True)
        return render_local(bundle, directory=directory, models=models)

    def _validate_all(self, snapshot, models, bundle, _render=None):
        reports = [resolve_evidence(model, snapshot) for model in models]
        reports += [validate_model(model) for model in models]
        reports.append(validate_bundle(bundle, models))
        rules = tuple(rule for report in reports for rule in report.rules)
        gaps = tuple(gap for report in reports for gap in report.gaps)
        return ValidationReport(rules, gaps)

    def collect(self, request):
        context = request.project
        with self._operation(context, request.run_id, (RunState.PREPARED, RunState.COLLECTED), fail_run=False) as manifest:
            confined(request.results_path, self.repository.run_path(context, request.run_id))
            try:
                if request.results_path.stat().st_size > 10 * 1024 * 1024:
                    raise DevflowError("GATE_FAILED", "host submission exceeds 10MiB", ExitCode.GATE_FAILED)
                value = json.loads(request.results_path.read_text(encoding="utf-8"))
            except FileNotFoundError as exc:
                raise DevflowError("TARGET_NOT_FOUND", "host results file does not exist", ExitCode.NOT_FOUND) from exc
            except (OSError, ValueError, UnicodeError) as exc:
                raise DevflowError("GATE_FAILED", "host results are not readable UTF-8 JSON", ExitCode.GATE_FAILED) from exc
            validate_static_schema(HostSubmission, value)
            submission = decode(HostSubmission, value)
            snapshot = self._recheck(context, manifest)
            if manifest.state == RunState.COLLECTED:
                previous = self.repository.read_artifact(context, request.run_id, "host-submission.json", HostSubmission)
                if digest(previous) != digest(submission):
                    raise DevflowError("GATE_FAILED", "different host result requires a new run", ExitCode.GATE_FAILED)
                return self._result(context, manifest, "document-bundle.json", idempotent=True)
            package = self.repository.read_artifact(context, request.run_id, "task-package.json", TaskPackage)
            try:
                history = [rejected.name for rejected in sorted(self.repository.run_path(context, request.run_id).glob("rejected-*.json"))]
                if any(artifact.name == "host-submission.json" for artifact in manifest.artifacts):
                    history.append("host-submission.json")
                for name in history:
                    previous = self.repository.read_artifact(context, request.run_id, name, HostSubmission)
                    self.handoff.validate_attempt_history(package, submission, previous)
            except DevflowError:
                self.repository.write_artifact(context, request.run_id, "attempt-history-conflict-" + digest(submission)[:24] + ".json", submission)
                raise
            try:
                models = self.handoff.validate(package, submission)
            except DevflowError:
                self.repository.write_artifact(context, request.run_id, "rejected-" + digest(submission)[:24] + ".json", submission)
                raise
            execution = self.handoff.execution_report(package, submission)
            bundle = build_bundle(models)
            validation = self._validate_all(snapshot, models, bundle)
            render = self._render(context, manifest, bundle, models)
            for name, value in (("host-submission.json", submission), ("architecture-model.json", ArchitectureModels(models)),
                                ("host-execution-report.json", execution), ("document-bundle.json", bundle),
                                ("validation.json", validation), ("render-report.json", render)):
                manifest = self.repository.record(context, manifest, name, value)
            self.repository.save(context, manifest)
            if not validation.passed or render.status == "failed":
                raise DevflowError("GATE_FAILED", "model, evidence, document or render gate failed", ExitCode.GATE_FAILED,
                                   details_path=self._path(context, request.run_id, "validation.json"))
            manifest = replace(manifest, state=RunState.COLLECTED)
            self.repository.save(context, manifest)
            self._cleanup_process_artifacts(context, request.run_id)
            return self._result(context, manifest, "document-bundle.json", render_status=render.status, geometry=render.geometry,
                                execution_report=self._path(context, request.run_id, "host-execution-report.json"), mode=execution.mode,
                                parallel=execution.parallel, completed_child_agents=execution.completed_child_agents,
                                execution_evidence=execution.record_origin, trust_boundary=execution.trust_boundary)

    def check(self, request):
        context = request.project
        manifest = self._load(context, request.run_id)
        if request.stage == "entries":
            self._recheck(context, manifest)
            return self._result(context, manifest, entries=list(manifest.selected_ids), source_fingerprint=manifest.source_fingerprint, read_only=True)
        if manifest.state == RunState.PREPARED:
            package = self.repository.read_artifact(context, request.run_id, "task-package.json", TaskPackage)
            report = ValidationReport((RuleResult("host.tasks_prepared", bool(package.tasks), "prepared task package awaits native host execution"),))
            return self._result(context, manifest, report=to_dict(report), tasks=len(package.tasks), read_only=True)
        if manifest.state in {RunState.COLLECTED, RunState.VERIFIED, RunState.ACCEPTED}:
            models = tuple(self.repository.read_artifact(context, request.run_id, "architecture-model.json", ArchitectureModels).models)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            snapshot = self._recheck(context, manifest)
            report = self._validate_all(snapshot, models, bundle)
            if not report.passed:
                raise DevflowError("GATE_FAILED", "read-only document validation failed", ExitCode.GATE_FAILED, details_path=self._path(context, request.run_id))
            return self._result(context, manifest, report=to_dict(report), read_only=True)
        return self._result(context, manifest, artifacts=[to_dict(item) for item in manifest.artifacts], operation_errors=list(manifest.operation_errors), read_only=True)

    def verify(self, request):
        context = request.project
        with self._operation(context, request.run_id, (RunState.COLLECTED, RunState.VERIFIED)) as manifest:
            snapshot = self._recheck(context, manifest)
            models = tuple(self.repository.read_artifact(context, request.run_id, "architecture-model.json", ArchitectureModels).models)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            rebuilt = build_bundle(models)
            validation = self._validate_all(snapshot, models, rebuilt)
            reproducible = digest(bundle) == digest(rebuilt)
            render = self._render(context, manifest, rebuilt, models)
            if not reproducible or not validation.passed or render.status == "failed":
                raise DevflowError("GATE_FAILED", "evidence resolution or verification gate failed", ExitCode.GATE_FAILED)
            record = VerificationRecord(digest(models), digest(rebuilt), digest(validation), True, digest((models, rebuilt)), render)
            verification_path = self.repository.artifact_path(context, request.run_id, "verification.json")
            prior = self.repository.read_artifact(context, request.run_id, "verification.json", VerificationRecord) if verification_path.exists() else None
            same = bool(prior is not None and prior.reproducible and manifest.state == RunState.VERIFIED
                        and prior.verified_digest == record.verified_digest and manifest.verification_runs > 0)
            count = manifest.verification_runs + 1 if same else 1
            manifest = self.repository.record(context, manifest, "verification.json", record)
            manifest = replace(manifest, state=RunState.VERIFIED, verification_runs=count)
            self.repository.save(context, manifest)
            self._cleanup_process_artifacts(context, request.run_id)
            return self._result(context, manifest, "verification.json", reproducible=True, render_status=render.status,
                                geometry=render.geometry, verified_digest=record.verified_digest, verification_runs=count,
                                stable=count >= 2)

    def accept(self, request):
        context = request.project
        with self._operation(context, request.run_id, (RunState.VERIFIED, RunState.ACCEPTED), fail_run=False) as manifest:
            if manifest.state == RunState.ACCEPTED:
                return self._result(context, manifest, idempotent=True)
            journal_path = self.repository.artifact_path(context, request.run_id, "commit_journal.json")
            if journal_path.exists():
                journal = self.repository.read_artifact(context, request.run_id, "commit_journal.json", CommitJournal)
                self.committer.validate_journal(context, manifest,
                    self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle),
                    self.repository.read_artifact(context, request.run_id, "verification.json", VerificationRecord), journal)
                if journal.phase != "recovered":
                    recovered = self.committer.recover(context, journal)
                    if recovered:
                        manifest = replace(manifest, state=RunState.ACCEPTED)
                        self.repository.save(context, manifest)
                        self.committer.cleanup(context, journal)
                        return self._result(context, manifest, recovered=True, revision=recovered.revision)
            self._recheck(context, manifest)
            if manifest.state != RunState.ACCEPTED and manifest.verification_runs < 2:
                raise DevflowError("GATE_FAILED", "同一候选须连续两次 verify 成功后才可 accept", ExitCode.GATE_FAILED)
            models = tuple(self.repository.read_artifact(context, request.run_id, "architecture-model.json", ArchitectureModels).models)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            verification = self.repository.read_artifact(context, request.run_id, "verification.json", VerificationRecord)
            if not verification.reproducible or verification.verified_digest != digest((models, bundle)):
                raise DevflowError("GATE_FAILED", "verification digest no longer binds candidate assets", ExitCode.GATE_FAILED)
            if not validate_bundle(bundle, models).passed:
                raise DevflowError("GATE_FAILED", "accept document gate failed", ExitCode.GATE_FAILED)
            plan = self.committer.plan(context, manifest, bundle, verification, self.committer.baseline(context))
            try:
                baseline = self.committer.commit(context, plan, lambda: self._recheck(context, manifest, check_assets=False))
            except OSError as exc:
                raise DevflowError("GATE_FAILED", "commit file operation failed; retry accept explicitly to recover", ExitCode.GATE_FAILED,
                                   details_path=str(journal_path)) from exc
            manifest = replace(manifest, state=RunState.ACCEPTED)
            self.repository.save(context, manifest)
            self.committer.cleanup(context, self.repository.read_artifact(context, request.run_id, "commit_journal.json", CommitJournal))
            return self._result(context, manifest, revision=baseline.revision, assets=str(context.assets),
                                verified_digest=baseline.verified_digest, online_accepted=False, original_goal_complete=False)

    def clean(self, context, run_id, all_files=False):
        with ProjectDomainLock(context.project, context.domain):
            manifest = self._load(context, run_id)
            root = self.repository.run_path(context, run_id)
            journal_path = root / "commit_journal.json"
            if journal_path.exists() and all_files:
                journal = self.repository.read_artifact(context, run_id, "commit_journal.json", CommitJournal)
                if journal.phase not in {"finalized", "recovered"}:
                    raise DevflowError("GATE_FAILED", "commit recovery evidence must be retained", ExitCode.GATE_FAILED, details_path=str(journal_path))
                self.committer.cleanup(context, journal)
            # 所有清理入口都只移走渲染中间品，保留在途事务的备份与日志。
            self._cleanup_process_artifacts(context, run_id)
            return self._result(context, manifest, cleaned=True)
