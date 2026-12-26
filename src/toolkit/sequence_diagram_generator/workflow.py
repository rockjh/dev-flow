"""Typed application coordination; only this class decides run transitions."""
from contextlib import contextmanager
from dataclasses import replace
import json
import shutil
from pathlib import Path

from .. import __version__
from ..core.artifacts import ProjectDomainLock, require_version_file, write_version_file, version_file
from ..core.errors import DevflowError, ExitCode
from . import SCHEMA_VERSION, SKILL_VERSION
from .delivery import SEQUENCE, STATUS_NOT_RUN, STATUS_PASSED, STATUS_UNKNOWN, delivery_report
from .models import (AcceptedBaseline, CommitJournal, DocumentBundle, DomainCommandResult, FlowModel,
                     HostSubmission, RequirementSnapshot, RuleResult, RunManifest, RunState, SemanticAnnotations, SourceSnapshot,
                     TaskPackage, ValidationReport, VerificationRecord, PublicationManifest, ArtifactDigest, WorkspaceGuard)
from .repository import bytes_digest, confined, digest, from_dict, now, to_dict
from .validation import resolve_evidence
from .semantic_baseline import build_semantic_baseline, semantic_status


class SequenceWorkflow:
    def __init__(self, reader, scanner, handoff, mapper, renderer, validator, repository, committer, publisher):
        self.reader, self.scanner, self.handoff, self.mapper = reader, scanner, handoff, mapper
        self.renderer, self.validator, self.repository, self.committer = renderer, validator, repository, committer
        self.publisher = publisher

    def _path(self, context, run_id, name="manifest.json"):
        return str(self.repository.artifact_path(context, run_id, name))

    def _result(self, context, manifest, name="manifest.json", **data):
        return DomainCommandResult(manifest.state.value, {"run_id": manifest.run_id, "state": manifest.state.value,
            "authority": self._path(context, manifest.run_id, name), **data}, self._path(context, manifest.run_id, name))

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

    def _requirements(self, context, manifest):
        if not manifest.input_hash and not manifest.requirement_hash:
            return None
        name = "input.json" if (self.repository.artifact_path(context, manifest.run_id, "input.json")).exists() else "requirements.json"
        return self.repository.read_artifact(context, manifest.run_id, name, RequirementSnapshot)

    def _cleanup_process_artifacts(self, context, run_id):
        """Remove renderer scratch files after their hashes are recorded."""
        scratch = self.repository.run_path(context, run_id) / "tmp"
        if scratch.exists():
            shutil.rmtree(scratch, ignore_errors=True)

    def _recheck(self, context, manifest, *, check_assets=True):
        # 只复核 discover 冻结的提交；业务仓之后的提交不改变在途 run。
        snapshot = self.scanner.snapshot(context, commit=manifest.source_commit)
        requirements = self._requirements(context, manifest)
        report = self.validator.validate_sources(manifest.source_fingerprint, snapshot.fingerprint,
                                                 manifest.requirement_hash, requirements)
        if manifest.input_hash and manifest.input_hash != digest(requirements):
            raise DevflowError("GATE_FAILED", "bound input snapshot changed; start a new discover", ExitCode.GATE_FAILED)
        if not report.passed:
            raise DevflowError("GATE_FAILED", "source or bound requirement snapshot changed; start a new discover", ExitCode.GATE_FAILED)
        if manifest.state in {RunState.PREPARED, RunState.COLLECTED, RunState.VERIFIED}:
            guard = self.repository.read_artifact(context, manifest.run_id, "workspace-guard.json", WorkspaceGuard)
            current = self._workspace_guard(context)
            if guard.baseline_digest != current.baseline_digest:
                raise DevflowError("GATE_FAILED", "parent baseline advanced since prepare", ExitCode.GATE_FAILED)
            if check_assets and guard.assets != current.assets:
                raise DevflowError("GATE_FAILED", "protected business assets changed (user file or edited asset); preserve changes and start a new run", ExitCode.GATE_FAILED)
        return snapshot, requirements

    def _workspace_guard(self, context):
        assets = []
        if context.assets.exists():
            for path in sorted(context.assets.rglob("*")):
                resolved = confined(path, context.project)
                if path.is_symlink() or hasattr(path, "is_junction") and path.is_junction():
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
                baseline = AcceptedBaseline(0, "", "", "", "", "", ())
                write_version_file(context.project, context.domain, {**to_dict(baseline), "generated_root": context.assets.relative_to(context.project).as_posix()})
            return DomainCommandResult("initialized", {"revision": baseline.revision, "skill_version": baseline.skill_version}, str(path))

    def discover(self, request):
        context = request.project
        with ProjectDomainLock(context.project, context.domain):
            baseline = self.committer.baseline(context)
            snapshot = self.scanner.snapshot(context)
            requirements = self.reader.read(request.requirement_input) if request.requirement_input else (self.reader.read(request.description_input) if request.description_input else None)
            if request.intent == "proposal" and request.requirement_input is None:
                raise DevflowError("INVALID_ARGUMENT", "requirement mode requires one explicit requirement input", ExitCode.ARGUMENT)
            if request.intent == "description" and request.description_input is None:
                raise DevflowError("INVALID_ARGUMENT", "description intent requires a description input", ExitCode.ARGUMENT)
            declared = tuple(dict.fromkeys(selector.strip() for selector in request.entry_selectors))
            if any(not selector for selector in declared):
                raise DevflowError("INVALID_ARGUMENT", "entry declarations must be non-blank", ExitCode.ARGUMENT)
            if request.intent == "implementation" and not declared:
                raise DevflowError("INVALID_ARGUMENT", "implementation intent requires at least one explicit --entry", ExitCode.ARGUMENT)
            run_id = self.repository.new_id()
            source_kind = "requirement" if request.intent == "proposal" else "description" if request.intent == "description" else "code"
            manifest = RunManifest(run_id, context.identity, str(context.project), request.intent, "", "", RunState.DISCOVERED,
                __version__, SKILL_VERSION, SCHEMA_VERSION, snapshot.fingerprint, digest(requirements) if requirements else "",
                digest(baseline), declared, (), (), now(), source_kind, digest(requirements) if requirements else "",
                tuple(s.segment_id for s in requirements.segments) if requirements else (),
                SEQUENCE, source_commit=snapshot.git_commit)
            self.repository.create(context, manifest)
            manifest = self.repository.record(context, manifest, "source-snapshot.json", snapshot)
            if requirements:
                manifest = self.repository.record(context, manifest, "requirements.json", requirements)
                manifest = self.repository.record(context, manifest, "input.json", requirements)
            self.repository.save(context, manifest)
            return self._result(context, manifest, entries=len(declared), selected_ids=manifest.selected_ids,
                                source_commit=snapshot.git_commit, source_fingerprint=snapshot.fingerprint,
                                segments=list(manifest.selected_segment_ids))

    def prepare(self, request):
        context = request.project
        if request.execution_mode not in {"native", "serial"}:
            raise DevflowError("INVALID_ARGUMENT", "execution mode must be native or serial", ExitCode.ARGUMENT)
        if not request.confirm or len(set(request.selected_entries)) != len(request.selected_entries):
            raise DevflowError("INVALID_ARGUMENT", "--confirm and an unambiguous entry selection are required", ExitCode.ARGUMENT)
        if request.execution_mode == "serial" and not request.execution_approval.strip():
            raise DevflowError("AUTHORIZATION_REQUIRED", "serial mode needs an existing explicit session authorization reference", ExitCode.UNAUTHORIZED)
        with self._operation(context, request.run_id, (RunState.DISCOVERED,)) as manifest:
            snapshot, requirements = self._recheck(context, manifest)
            entries = tuple(entry.strip() for entry in request.selected_entries) or tuple(manifest.selected_ids)
            if any(not entry for entry in entries):
                raise DevflowError("INVALID_ARGUMENT", "entry declarations must be non-blank", ExitCode.ARGUMENT)
            if not set(entries) <= set(manifest.selected_ids):
                raise DevflowError("TARGET_NOT_FOUND", "selected entry is not in the declared scope", ExitCode.NOT_FOUND)
            if manifest.intent in {"proposal", "description"}:
                available = tuple(segment.segment_id for segment in requirements.segments) if requirements else ()
                selected_segments = tuple(request.selected_segment_ids) or manifest.selected_segment_ids
                if request.all_segments:
                    selected_segments = available
                if not selected_segments:
                    raise DevflowError("INVALID_ARGUMENT", "choose --segment-id or --all-segments", ExitCode.ARGUMENT)
                if not set(selected_segments) <= set(available):
                    raise DevflowError("TARGET_NOT_FOUND", "selected segment is not in this input", ExitCode.NOT_FOUND)
            else:
                selected_segments = ()
            if manifest.intent == "implementation" and not entries:
                raise DevflowError("INVALID_ARGUMENT", "implementation intent requires at least one --entry", ExitCode.ARGUMENT)
            if not entries and requirements is None:
                raise DevflowError("TARGET_NOT_FOUND", "no entry or requirement unit selected", ExitCode.NOT_FOUND)
            manifest = replace(manifest, selected_ids=entries, selected_segment_ids=tuple(selected_segments), execution_mode=request.execution_mode,
                               execution_approval=request.execution_approval, expected_baseline_digest=digest(self.committer.baseline(context)), state=RunState.PREPARED)
            handoff_root = self.repository.artifact_path(context, request.run_id, "handoff")
            package = self.handoff.prepare(manifest, entries, requirements, source_fingerprint=snapshot.fingerprint,
                                           source_commit=manifest.source_commit, handoff_root=str(handoff_root))
            for name, value in (("task-package.json", package), ("workspace-guard.json", self._workspace_guard(context))):
                manifest = self.repository.record(context, manifest, name, value)
            self.repository.save(context, manifest)
            return self._result(context, manifest, "task-package.json", tasks=len(package.tasks), package_hash=digest(package),
                                execution_mode=manifest.execution_mode, handoff_state="tasks_prepared", host_capability="unknown",
                                next_action="Execute the prepared task package with the current session's native tools, then collect.",
                                execution_evidence="not_started", entries=list(entries))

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
            submission = from_dict(HostSubmission, value)
            snapshot, _ = self._recheck(context, manifest)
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
                annotations, scopes = self.handoff.validate(package, submission)
            except DevflowError:
                self.repository.write_artifact(context, request.run_id, "rejected-" + digest(submission)[:24] + ".json", submission)
                raise
            execution = self.handoff.execution_report(package, submission)
            model = FlowModel(tuple(scopes), package.source_fingerprint)
            evidence = resolve_evidence(model, snapshot)
            report = self.mapper.evaluate((package.requirements, annotations.requirements), annotations.links, model,
                                          manifest.intent, annotations.excluded_segments, annotations.proposed_steps, annotations.proposed_controls,
                                          selected_segment_ids=manifest.selected_segment_ids)
            bundle = self.renderer.build(model, annotations, manifest.intent, report)
            try:
                semantic = build_semantic_baseline(model, annotations, manifest.intent, report)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                raise DevflowError("GATE_FAILED", f"冻结语义基线无法建立：{exc}", ExitCode.GATE_FAILED) from exc
            reports = (self.validator.validate_model(model), evidence, report.validation,
                       self.validator.validate_bundle(bundle, model, annotations, manifest.intent, self.renderer))
            validation = ValidationReport(tuple(r for report in reports for r in report.rules), tuple(g for report in reports for g in report.gaps))
            render = self.renderer.render(bundle, "mmdc", self.repository.run_path(context, request.run_id) / "tmp" / "render")
            for name, value in (("host-submission.json", submission), ("flow-model.json", model), ("host-execution-report.json", execution), ("annotations.json", annotations),
                                ("semantic-baseline.json", semantic),
                                ("document-bundle.json", bundle), ("validation.json", validation), ("render-report.json", render)):
                manifest = self.repository.record(context, manifest, name, value)
            self.repository.save(context, manifest)
            if not validation.passed or render.status == "failed":
                raise DevflowError("GATE_FAILED", "model, requirement, document or render gate failed", ExitCode.GATE_FAILED,
                                   details_path=self._path(context, request.run_id, "validation.json"))
            manifest = replace(manifest, state=RunState.COLLECTED)
            self.repository.save(context, manifest)
            self._cleanup_process_artifacts(context, request.run_id)
            return self._result(context, manifest, "document-bundle.json", render_status=render.status, implementation_consistency=report.implementation_consistency,
                                execution_report=self._path(context, request.run_id, "host-execution-report.json"), mode=execution.mode,
                                parallel=execution.parallel, completed_child_agents=execution.completed_child_agents,
                                execution_evidence=execution.record_origin, trust_boundary=execution.trust_boundary)

    def check(self, request):
        context = request.project
        manifest = self._load(context, request.run_id)
        if request.stage == "entries":
            self._recheck(context, manifest)
            return self._result(context, manifest, entries=list(manifest.selected_ids), segments=list(manifest.selected_segment_ids),
                                source_fingerprint=manifest.source_fingerprint, read_only=True)
        if manifest.state == RunState.PREPARED:
            package = self.repository.read_artifact(context, request.run_id, "task-package.json", TaskPackage)
            report = ValidationReport((RuleResult("host.tasks_prepared", bool(package.tasks), "prepared task package awaits native host execution"),))
            return self._result(context, manifest, report=report, tasks=len(package.tasks), read_only=True)
        if manifest.state in {RunState.COLLECTED, RunState.VERIFIED, RunState.ACCEPTED}:
            model = self.repository.read_artifact(context, request.run_id, "flow-model.json", FlowModel)
            annotations = self.repository.read_artifact(context, request.run_id, "annotations.json", SemanticAnnotations)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            report = self.validator.validate_bundle(bundle, model, annotations, manifest.intent, self.renderer)
            if not report.passed:
                raise DevflowError("GATE_FAILED", "read-only document validation failed", ExitCode.GATE_FAILED, details_path=self._path(context, request.run_id))
            return self._result(context, manifest, report=report, read_only=True)
        return self._result(context, manifest, artifacts=manifest.artifacts, operation_errors=manifest.operation_errors, read_only=True)

    def verify(self, request):
        context = request.project
        with self._operation(context, request.run_id, (RunState.COLLECTED, RunState.VERIFIED)) as manifest:
            snapshot, requirements = self._recheck(context, manifest)
            model = self.repository.read_artifact(context, request.run_id, "flow-model.json", FlowModel)
            annotations = self.repository.read_artifact(context, request.run_id, "annotations.json", SemanticAnnotations)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            evidence = resolve_evidence(model, snapshot)
            report = self.mapper.evaluate((requirements, annotations.requirements), annotations.links, model, manifest.intent,
                                          annotations.excluded_segments, annotations.proposed_steps, annotations.proposed_controls,
                                          selected_segment_ids=manifest.selected_segment_ids)
            rebuilt_bundle = self.renderer.build(model, annotations, manifest.intent, report)
            validation = self.validator.validate_model(model)
            document_validation = self.validator.validate_bundle(rebuilt_bundle, model, annotations, manifest.intent, self.renderer)
            reproducible = evidence.passed and digest(bundle) == digest(rebuilt_bundle)
            render = self.renderer.render(rebuilt_bundle, "mmdc", self.repository.run_path(context, request.run_id) / "tmp" / "verify-render")
            if not reproducible or not validation.passed or not document_validation.passed or not report.validation.passed or render.status == "failed":
                raise DevflowError("GATE_FAILED", "evidence resolution or verification gate failed", ExitCode.GATE_FAILED)
            record = VerificationRecord(digest(model), digest(rebuilt_bundle), digest(annotations),
                                        digest((validation, evidence, document_validation, report.validation)),
                                        True, digest((model, rebuilt_bundle, annotations)), render)
            manifest = self.repository.record(context, manifest, "verification.json", record)
            manifest = replace(manifest, state=RunState.VERIFIED)
            self.repository.save(context, manifest)
            self._cleanup_process_artifacts(context, request.run_id)
            return self._result(context, manifest, "verification.json", reproducible=True, render_status=render.status, verified_digest=record.verified_digest)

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
            model = self.repository.read_artifact(context, request.run_id, "flow-model.json", FlowModel)
            annotations = self.repository.read_artifact(context, request.run_id, "annotations.json", SemanticAnnotations)
            bundle = self.repository.read_artifact(context, request.run_id, "document-bundle.json", DocumentBundle)
            verification = self.repository.read_artifact(context, request.run_id, "verification.json", VerificationRecord)
            if not verification.reproducible or verification.verified_digest != digest((model, bundle, annotations)):
                raise DevflowError("GATE_FAILED", "verification digest no longer binds candidate assets", ExitCode.GATE_FAILED)
            if not self.validator.validate_model(model).passed or not self.validator.validate_bundle(bundle, model, annotations, manifest.intent, self.renderer).passed:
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
            report = delivery_report(
                original_delivery_type=manifest.delivery_type, delivery_type=manifest.delivery_type,
                delivered_delivery_type=manifest.delivery_type,
                local_status={"structure": STATUS_PASSED, "render": verification.render.status,
                              "geometry": STATUS_NOT_RUN},
                online_structure=STATUS_NOT_RUN, online_geometry=STATUS_NOT_RUN,
                blockers=("真实线上证据尚未提供",),
                semantic_baseline_digest=baseline.semantic_baseline_digest,
                semantic_preserved=STATUS_PASSED if baseline.semantic_baseline_digest else STATUS_UNKNOWN,
                frame_scope=STATUS_NOT_RUN, resource_wrap=STATUS_NOT_RUN,
                online_text_geometry=STATUS_NOT_RUN)
            result = self._result(context, manifest, revision=baseline.revision, assets=str(context.assets), verified_digest=baseline.verified_digest)
            result.data.update({"online_accepted": False, "original_goal_complete": False, "delivery_report": to_dict(report)})
            return result

    def publish(self, request):
        context = request.project
        if request.stage == "check":
            self._load(context, request.run_id)
            publication = self.repository.read_artifact(context, request.run_id, "publication/manifest.json", PublicationManifest)
            return self.publisher.check(request, publication)
        with ProjectDomainLock(context.project, context.domain):
            manifest = self._load(context, request.run_id)
            baseline = self.committer.baseline(context)
            if request.stage == "prepare":
                return self.publisher.prepare(request, manifest, baseline)
            publication = self.repository.read_artifact(context, request.run_id, "publication/manifest.json", PublicationManifest)
            if request.stage == "collect":
                return self.publisher.collect(request, publication,
                    active_baseline=manifest.state == RunState.ACCEPTED and baseline.accepted_run_id == request.run_id)
            raise DevflowError("INVALID_ARGUMENT", "unknown publish stage", ExitCode.ARGUMENT)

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
            render = root / "tmp"
            for folder in (render / "render", render / "verify-render"):
                if folder.exists():
                    for path in folder.glob("scene-*.mmd"):
                        path.unlink(missing_ok=True)
                    for path in folder.glob("scene-*.svg"):
                        path.unlink(missing_ok=True)
            return self._result(context, manifest, cleaned=True)
