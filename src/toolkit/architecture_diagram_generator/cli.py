"""架构图领域 CLI：静态子命令注册，无动态发现。"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from ..core.artifacts import VERSION_FILES, require_version_file
from ..core.errors import DevflowError, ExitCode
from .acceptance import ArtifactCommitter
from .host import HostHandoff
from .models import AcceptRequest, CheckRequest, CollectRequest, DiscoverRequest, InitRequest, PrepareRequest, VerifyRequest
from .repository import RunRepository, confined, project_context, to_dict
from .scanner import ProjectScanner
from .workflow import ArchitectureWorkflow


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise DevflowError("INVALID_ARGUMENT", message, ExitCode.ARGUMENT)


def _generated_context(context, value):
    if not value:
        return context
    if PureWindowsPath(value).is_absolute() or "\\" in value or any(part in {"", ".", ".."} for part in value.split("/")):
        raise DevflowError("GATE_FAILED", "--out must be a confined project-relative directory", ExitCode.GATE_FAILED)
    candidate = context.project / value
    if candidate.is_symlink() or hasattr(candidate, "is_junction") and candidate.is_junction():
        raise DevflowError("GATE_FAILED", "--out cannot be a symlink", ExitCode.GATE_FAILED)
    target = confined(candidate, context.project)
    if target == context.project or target in {context.project / path for path in VERSION_FILES.values()}:
        raise DevflowError("GATE_FAILED", "--out cannot be the project root or a symlink", ExitCode.GATE_FAILED)
    if target.exists() and not target.is_dir():
        raise DevflowError("GATE_FAILED", "--out must be a directory", ExitCode.GATE_FAILED)
    relative = target.relative_to(context.project).as_posix()
    # 其他领域与版本锁的保留根不能作为架构图的生成根，也不接受其祖先目录。
    reserved = (".git", "docs/biz-flow", "docs/sequence-diagram", "qa")
    if any(relative == root or relative.startswith(root + "/") or root.startswith(relative + "/") for root in reserved):
        raise DevflowError("GATE_FAILED", "--out overlaps a reserved project root", ExitCode.GATE_FAILED)
    return replace(context, assets=target)


def build_workflow(context):
    repository = RunRepository()
    return ArchitectureWorkflow(ProjectScanner(), HostHandoff(), repository, ArtifactCommitter(repository), Path(__file__).resolve().parents[2])


def _parser():
    parser = _Parser(prog="devflow architecture-diagram-generator")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(command, run=True):
        item = sub.add_parser(command)
        item.add_argument("--project", required=True)
        if run:
            item.add_argument("--run-id", required=True)
        return item

    init = common("init", False)
    init.add_argument("--out", default="")
    discover = common("discover", False)
    discover.add_argument("--intent", choices=("implementation",), default="implementation")
    discover.add_argument("--entry", action="append", default=[])
    discover.add_argument("--source-anchor", default="")
    discover.add_argument("--out", default="")
    prepare = common("prepare")
    prepare.add_argument("--entry", action="append", default=[])
    prepare.add_argument("--out", default="")
    prepare.add_argument("--confirm", action="store_true")
    prepare.add_argument("--execution-mode", choices=("native", "serial"), default="native")
    prepare.add_argument("--execution-approval", default="")
    collect = common("collect")
    collect.add_argument("--results", required=True)
    check = common("check")
    check.add_argument("--stage", choices=("entries", "delivery"), default="delivery")
    check.add_argument("--full", action="store_true")
    common("verify")
    common("accept")
    clean = common("clean")
    clean.add_argument("--all", action="store_true")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        context = project_context(args.project)
    except FileNotFoundError as exc:
        raise DevflowError("TARGET_NOT_FOUND", "project directory does not exist", ExitCode.NOT_FOUND) from exc
    if args.command == "init" and args.out:
        context = _generated_context(context, args.out)
    elif args.command != "init":
        try:
            metadata = require_version_file(context.project, context.domain)
        except DevflowError:
            metadata = {}
        generated = metadata.get("generated_root", "docs/architecture-diagram")
        context = _generated_context(context, generated)
        if getattr(args, "out", "") and Path(args.out).as_posix() != generated:
            raise DevflowError("GATE_FAILED", "--out differs from initialized generated_root", ExitCode.GATE_FAILED)
    workflow = build_workflow(context)
    if args.command == "init":
        result = workflow.init(InitRequest(context))
    elif args.command == "discover":
        result = workflow.discover(DiscoverRequest(context, args.intent, tuple(args.entry), args.source_anchor, args.out))
    elif args.command == "prepare":
        result = workflow.prepare(PrepareRequest(context, args.run_id, tuple(args.entry), args.confirm, args.execution_mode, args.execution_approval))
    elif args.command == "collect":
        original = Path(args.results).absolute()
        if original.is_relative_to(context.project) and not original.resolve().is_relative_to(context.project):
            raise DevflowError("GATE_FAILED", "results link escapes project", ExitCode.GATE_FAILED)
        result = workflow.collect(CollectRequest(context, args.run_id, original.resolve()))
    elif args.command == "check":
        result = workflow.check(CheckRequest(context, args.run_id, args.stage, args.full))
    elif args.command == "verify":
        result = workflow.verify(VerifyRequest(context, args.run_id))
    elif args.command == "clean":
        result = workflow.clean(context, args.run_id, args.all)
    else:
        result = workflow.accept(AcceptRequest(context, args.run_id))
    print(json.dumps(to_dict(result), ensure_ascii=False, separators=(",", ":")))
    return 0
