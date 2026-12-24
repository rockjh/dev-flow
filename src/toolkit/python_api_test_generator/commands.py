"""统一 CLI 和公开模式共用的命令选项。"""

import argparse


ROOT = {"--project": "path"}
SELECT = {"--suite": ["api", "e2e", "custom", "all"], "--service": "id", "--module": "id", "--scenario": "id", "--task": "id"}
API_FILTERS = {"--case": "id[]"}
TARGET = "service=commit[]"
E2E_INPUTS = {
    "--design-root": "path[]", "--design-file": "path[]",
    "--openapi-root": "path[]", "--openapi-file": "path[]",
    "--runtime-url": "url[]", "--protocol-url": "url[]",
    "--biz-flow-project": "path", "--biz-flow-service": "id",
}
E2E_GATES = [
    "workspace_inventory", "dependency_topology", "initial_configuration", "runtime_probe",
    "control_matrix", "scenario_split", "scenario_ownership", "shared_integration",
    "discovery", "contracts", "static", "all",
]
E2E_COMMANDS = {
    "e2e-init": {
        "--project": "path", **E2E_INPUTS,
        "--requirement": "string[]", "--requirement-source": ["user", "design", "biz-flow"],
        "--biz-flow-ref": "string[]", "--confirm": "boolean", "--reject": "boolean",
        "--confirmation-summary": "string", "--serial-approval": "path",
    },
    "e2e-discover": {"--project": "path", **E2E_INPUTS},
    "e2e-generate": {
        "--project": "path", **E2E_INPUTS,
        "--delegate": "boolean", "--serial-approval": "path",
    },
    "e2e-check": {
        "--project": "path", "--gate": E2E_GATES, "--scenario": "string", "--host-results": "path",
    },
    "e2e-source-status": {"--project": "path", "--scenario": "string"},
    "e2e-run": {
        "--project": "path", "--scenario": "string", "--static-only": "boolean",
        "pytest_args": "restricted-string[]",
    },
}
COMMAND_OPTIONS = {
    "init": {**ROOT, "--service": "id", "--source-root": "path", "--workspace": "boolean"},
    "version-check": {**ROOT, "--target": TARGET},
    "generate": {**ROOT, **SELECT, "--module-map": "path", "--design-file": "path[]", "--openapi": "path",
                 "--coverage-profile": ["contract-draft", "full-matrix"],
                 "--incremental": "boolean", "--target": TARGET, "--prepare": "boolean",
                  "--custom-data": "path", "--business-plan": "path", "--revisit-pending": "boolean"},
    "publish-update": {**ROOT, "--candidate": "id", "--confirm-deletions": "boolean"},
    "check": {**ROOT, **SELECT, **API_FILTERS, "--strict": "boolean"},
    "run": {**ROOT, **SELECT, **API_FILTERS, "--env": "name", "--script": "path", "--retry-run": "id"},
    "worker-start": {**ROOT, "--scope": "id[]", "--delegate": "boolean", "--stage": ["generation"],
                     "--execution-mode": ["native", "serial"], "--execution-approval": "reference"},
    "worker-check": {**ROOT, "--scope": "id", "--run-id": "id", "--receipt": "path", "--stage": ["generation"]},
    "worker-materialize": {**ROOT, "--scope": "id", "--run-id": "id"},
    "worker-merge": {**ROOT, "--run-id": "id", "--package-hash": "digest"},
    **E2E_COMMANDS,
}


def parser():
    result = argparse.ArgumentParser(prog="devflow python-api", description="生成和运行 Python API 及 E2E 测试")
    commands = result.add_subparsers(dest="command", required=True)
    for name, options in COMMAND_OPTIONS.items():
        command = commands.add_parser(name)
        e2e_command = name.startswith("e2e-")
        if e2e_command:
            # E2E 工作流由 e2e.cli 自行解析完整参数；此处仅为帮助与 schema 列出选项。
            command.add_argument("--project", default=".", help="独立测试项目根目录")
        else:
            command.add_argument("--project", required=name in {"init", "generate"}, help="独立测试项目根目录")
        for flag, kind in options.items():
            if flag in ROOT or not flag.startswith("--"):
                # E2E 的受限 pytest 透传参数不在 argparse 中声明。
                continue
            settings = {}
            if isinstance(kind, list):
                settings["choices"] = kind
            elif kind == "boolean":
                settings["action"] = "store_true"
            elif kind.endswith("[]"):
                settings.update(action="append", default=[])
            if flag == "--case":
                settings.update(default=None, metavar="CASE_ID", help="精确用例 ID，可重复；需要 --suite api、--service 和 --module")
            if flag == "--business-plan":
                settings["help"] = "本次候选的可选业务分组与证据 JSON，仅用于独立测试仓，非执行配置。"
            if flag == "--revisit-pending":
                settings["help"] = "在独立测试仓的 API 候选中重新复核同版本已查证但仍未决的用例。"
            if name in {"worker-start", "worker-check", "worker-materialize", "worker-merge", "publish-update"} and flag in {
                "--scope", "--run-id", "--receipt", "--package-hash", "--candidate",
            }:
                settings["required"] = True
            command.add_argument(flag, **settings)
    return result
