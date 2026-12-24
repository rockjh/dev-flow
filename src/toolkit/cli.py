"""Unified command line entrypoint for every development skill domain."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable

from . import __version__
from .core.artifacts import require_version_file
from .core.doctor import diagnose
from .core.envelope import failure, render, success
from .core.errors import DevflowError, ExitCode, classify_failure
from .core.redaction import redact
from .core.schema import (
    ARCHITECTURE_SCHEMA_VERSION,
    BIZ_FLOW_SCHEMA_VERSION,
    PYTHON_API_SCHEMA_VERSION,
    SEQUENCE_SCHEMA_VERSION,
    validate_schema,
    get_schema,
)


DOMAINS: dict[str, Callable[[list[str]], int]] = {}


def _domains() -> dict[str, Callable[[list[str]], int]]:
    if not DOMAINS:
        from .biz_flow_doc_generator.cli import main as biz_flow_main
        from .sequence_diagram_generator.cli import main as sequence_main
        from .python_api_test_generator.cli import main as python_api_main
        from .architecture_diagram_generator.cli import main as architecture_main

        DOMAINS.update({"biz-flow": biz_flow_main, "python-api": python_api_main})
        DOMAINS["sequence-diagram-generator"] = sequence_main
        DOMAINS["architecture-diagram-generator"] = architecture_main
    return DOMAINS


def _option_path(arguments: list[str], name: str, default: str) -> Path:
    for index, value in enumerate(arguments):
        if value == name and index + 1 < len(arguments):
            return Path(arguments[index + 1]).resolve()
        if value.startswith(name + "="):
            return Path(value.split("=", 1)[1]).resolve()
    return Path(default).resolve()


def _project_relative_path(arguments: list[str], name: str, project: Path, default: str) -> Path:
    for index, value in enumerate(arguments):
        if value == name and index + 1 < len(arguments):
            candidate = Path(arguments[index + 1])
            break
        if value.startswith(name + "="):
            candidate = Path(value.split("=", 1)[1])
            break
    else:
        candidate = Path(default)
    return (candidate if candidate.is_absolute() else project / candidate).resolve()


def _prepare_lock(domain: str, command: str, arguments: list[str]) -> None:
    if domain == "biz-flow" and command in {"clean", "check", "verify"}:
        # The domain's check/verify preflight emits structured gate failures.
        return
    root = _option_path(arguments, "--project", ".")
    if command != "init":
        require_version_file(root, domain)


class _LiveStderr(io.TextIOBase):
    """实时转发并脱敏域进度，同时保留逐行副本供结果信封使用。"""

    def __init__(self, target):
        self._target = target
        self._buffer = ""
        self.lines: list[str] = []

    def write(self, text: str) -> int:
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self._emit(line)
        return len(text)

    def _emit(self, line: str) -> None:
        value = redact(line)
        self.lines.append(value)
        try:
            print(value, file=self._target)
        except ValueError:
            # 解释器关闭阶段目标流可能已关闭，保留已收集的诊断即可。
            pass

    def flush(self) -> None:
        if self._buffer:
            self._emit(self._buffer)
            self._buffer = ""
        try:
            self._target.flush()
        except ValueError:
            pass

    def writable(self) -> bool:
        return True


def _summary(stdout: str, stderr: str, *, full: bool, diagnostic_lines: list[str] | None = None) -> dict[str, object]:
    output_lines = [line for line in stdout.splitlines() if line.strip()]
    error_lines = [line for line in stderr.splitlines() if line.strip()]
    # 进度行只用于实时反馈，不进入诊断摘要；完整 stderr 仍保留在 full 结果中。
    diagnostics = (
        list(diagnostic_lines)
        if diagnostic_lines is not None
        else [line for line in error_lines if not line.startswith("progress ")]
    )
    data: dict[str, object] = {
        "summary": output_lines[-1] if output_lines else "completed",
        "diagnostics": diagnostics[:5],
    }
    if full:
        data["stdout"] = output_lines
        data["stderr"] = error_lines
    return redact(data)


def _biz_flow_overview(stdout: str) -> str:
    """提取业务流程命令生成的精简总览，保留在统一 CLI 响应中。"""
    lines = stdout.splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if line.strip() == "业务模块总览")
    except StopIteration:
        return ""
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].startswith(("discovered entries=", "reviewed entries=", "generated modules=")):
            end = index
            break
    return "\n".join(lines[start:end]).strip()


def _artifact_path(domain: str, command: str, arguments: list[str], stdout: str) -> str:
    if domain == "biz-flow":
        for line in reversed(stdout.splitlines()):
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if isinstance(result, dict) and (artifact := result.get("manifest") or result.get("artifact_path")):
                return str(artifact)
        project = _option_path(arguments, "--project", ".")
        docs_root = _project_relative_path(arguments, "--docs-root", project, "docs/biz-flow")
        overview = docs_root / "业务流程覆盖总览.md"
        if overview.is_file():
            return str(overview)
        return ""
    for line in reversed(stdout.splitlines()):
        if " ledger=" in line:
            return line.rsplit(" ledger=", 1)[1].strip()
    for line in reversed(stdout.splitlines()):
        if line.startswith(("result_report=", "E2E report: ", "E2E 报告: ")):
            return line.split("=", 1)[-1].split(": ", 1)[-1].strip()
    return ""


def _run_domain(domain: str, arguments: list[str], *, full: bool) -> tuple[dict[str, object], int]:
    if not arguments:
        raise DevflowError("INVALID_ARGUMENT", f"missing {domain} command", ExitCode.ARGUMENT)
    command, remainder = arguments[0], arguments[1:]
    if domain == "python-api":
        from .python_api_test_generator.cli import execute
        try:
            data = execute(arguments, full=full)
            return success(f"{domain}.{command}", data, str(data.get("artifact_path", ""))), 0
        except DevflowError as exc:
            return failure(f"{domain}.{command}", exc), int(exc.exit_code)
        except SystemExit as exc:
            error = DevflowError("INVALID_ARGUMENT", f"invalid arguments for {domain}.{command}", ExitCode.ARGUMENT)
            return failure(f"{domain}.{command}", error), int(exc.code or 0)
    if domain in {"sequence-diagram-generator", "architecture-diagram-generator"}:
        stdout, stderr = io.StringIO(), io.StringIO()
        try:
            if full and command == "check":
                arguments = [*arguments, "--full"]
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = _domains()[domain](arguments)
            if code != 0:
                raise DevflowError("CONTRACT_ERROR", "structured domain returned a failure without DevflowError", ExitCode.INTERNAL)
            try:
                result = json.loads(stdout.getvalue())
            except ValueError as exc:
                raise DevflowError("CONTRACT_ERROR", "domain did not return one result JSON", ExitCode.INTERNAL) from exc
            errors = validate_schema(get_schema(f"{domain}.domain-command-result")["document"], result)
            if errors or not isinstance(result.get("data"), dict):
                raise DevflowError("CONTRACT_ERROR", "invalid DomainCommandResult", ExitCode.INTERNAL)
            data = {"summary": result["summary"], **result["data"]}
            if not full:
                data = {key: value for key, value in data.items() if key not in {"catalog", "report", "artifacts", "operation_errors"}}
            return success(f"{domain}.{command}", data, result["artifact_path"]), 0
        except DevflowError as exc:
            return failure(f"{domain}.{command}", exc), int(exc.exit_code)
        finally:
            if stderr.getvalue():
                print(redact(stderr.getvalue().rstrip()), file=sys.stderr)
    try:
        _prepare_lock(domain, command, remainder)
    except DevflowError as exc:
        return failure(f"{domain}.{command}", exc), int(exc.exit_code)
    stdout = io.StringIO()
    # 进度必须在命令结束前可见，同时保留脱敏后的完整副本。
    live_stderr = _LiveStderr(sys.stderr)
    try:
        with redirect_stdout(stdout), redirect_stderr(live_stderr):
            code = _domains()[domain](arguments)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else int(ExitCode.ARGUMENT)
    finally:
        live_stderr.flush()
    output = stdout.getvalue()
    diagnostics = "\n".join(live_stderr.lines)
    progress = [line for line in output.splitlines()[:-1] if line.strip()]
    for line in progress:
        print(redact(line), file=sys.stderr)
    artifact = _artifact_path(domain, command, remainder, output)
    if code:
        all_lines = [line for line in diagnostics.splitlines() if line.strip()]
        # 失败消息优先使用真实诊断，避免大量进度行挤掉错误原因。
        message_lines = [line for line in all_lines if not line.startswith("progress ")]
        if not message_lines:
            message_lines = all_lines
        message_lines.extend(line for line in output.splitlines() if line.strip() and not line.startswith("progress "))
        message = "\n".join(message_lines[:5]) or f"{domain}.{command} failed"
        error = classify_failure(f"{domain}.{command}", message, code)
        error.details_path = artifact
        gate_data = None
        if domain == "biz-flow" and command in {"check", "verify"} and output.strip():
            try:
                result = json.loads(output.splitlines()[-1])
                if isinstance(result, dict) and "gates" in result:
                    gate_data = result
            except json.JSONDecodeError:
                pass
        return failure(f"{domain}.{command}", error, gate_data), int(error.exit_code)
    diagnostic_lines = [line for line in diagnostics.splitlines() if line.strip() and not line.startswith("progress ")]
    data = _summary(output, diagnostics, full=full, diagnostic_lines=diagnostic_lines)
    if domain == "biz-flow":
        overview = _biz_flow_overview(output)
        if overview:
            data["overview"] = overview
    if domain == "biz-flow" and output.strip():
        try:
            result = json.loads(output.splitlines()[-1])
            if isinstance(result, dict):
                data.update(result)
        except json.JSONDecodeError:
            pass
    return success(f"{domain}.{command}", data, artifact), int(ExitCode.OK)


def _help_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="devflow", description="Shared runtime for development AI skills")
    parser.add_argument("command", nargs="?", choices=("version", "doctor", "schema", "biz-flow", "python-api", "sequence-diagram-generator", "architecture-diagram-generator"))
    parser.epilog = "Use 'devflow schema' to list domain commands and 'devflow schema <domain.command>' for one contract."
    return parser


def console_main(argv: list[str] | None = None) -> int:
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    arguments = list(sys.argv[1:] if argv is None else argv)
    force_json = "--json" in arguments
    force_markdown = "--markdown" in arguments
    full = "--full" in arguments
    arguments = [value for value in arguments if value not in {"--json", "--markdown", "--full"}]
    markdown = force_markdown or (not force_json and sys.stdout.isatty())
    if not arguments or arguments[0] in {"-h", "--help"}:
        _help_parser().print_help()
        return int(ExitCode.OK)
    command = arguments[0]
    if command in _domains() and (
        len(arguments) == 1 or any(value in {"-h", "--help"} for value in arguments[1:])
    ):
        try:
            return _domains()[command](arguments[1:] or ["--help"])
        except SystemExit as exc:
            return int(exc.code) if isinstance(exc.code, int) else int(ExitCode.ARGUMENT)
    try:
        if command == "version":
            if len(arguments) != 1:
                raise DevflowError("INVALID_ARGUMENT", "version accepts no arguments", ExitCode.ARGUMENT)
            document = success("version", {
                "version": __version__,
                "python_api_schema": PYTHON_API_SCHEMA_VERSION,
                "biz_flow_schema": BIZ_FLOW_SCHEMA_VERSION,
                "sequence_diagram_schema": SEQUENCE_SCHEMA_VERSION,
                "architecture_diagram_schema": ARCHITECTURE_SCHEMA_VERSION,
            })
            code = ExitCode.OK
        elif command == "doctor":
            if len(arguments) != 1:
                raise DevflowError("INVALID_ARGUMENT", "doctor accepts no arguments", ExitCode.ARGUMENT)
            data, healthy = diagnose()
            data["healthy"] = healthy
            if healthy:
                document = success("doctor", data)
                code = ExitCode.OK
            else:
                failed = [name for name, check in data["checks"].items() if not check["ok"] and "required_for" not in check]
                error = DevflowError(
                    "EXTERNAL_UNAVAILABLE",
                    f"required installation checks failed: {', '.join(failed)}",
                    ExitCode.UNAVAILABLE,
                    "Install the missing requirements and run devflow doctor again.",
                )
                document = failure("doctor", error)
                code = ExitCode.UNAVAILABLE
        elif command == "schema":
            if len(arguments) > 2:
                raise DevflowError("INVALID_ARGUMENT", "schema accepts at most one scope", ExitCode.ARGUMENT)
            scope = arguments[1] if len(arguments) == 2 else None
            try:
                data = get_schema(scope)
            except KeyError as exc:
                raise DevflowError("INVALID_ARGUMENT", f"unknown schema scope: {scope}", ExitCode.ARGUMENT) from exc
            document = success("schema" if scope is None else f"schema.{scope}", data)
            code = ExitCode.OK
        elif command in _domains():
            document, raw_code = _run_domain(command, arguments[1:], full=full)
            code = ExitCode(raw_code)
        else:
            raise DevflowError("INVALID_ARGUMENT", f"unknown command: {command}", ExitCode.ARGUMENT)
    except DevflowError as exc:
        document = failure(command, exc)
        code = exc.exit_code
    except Exception as exc:
        error = DevflowError("INTERNAL_ERROR", str(exc) or exc.__class__.__name__, ExitCode.INTERNAL)
        document = failure(command, error)
        code = ExitCode.INTERNAL
    print(render(document, markdown=markdown))
    return int(code)
