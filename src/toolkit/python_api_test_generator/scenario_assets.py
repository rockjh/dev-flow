"""按共享时序图约定渲染场景工件。"""

from __future__ import annotations

import json
from pathlib import PurePosixPath

from ..core.sequence import ensure_sequence_layout, participant_declaration, validate_sequence, wrap_label
from .e2e.contracts import _render_yaml


DEFINITION = "场景定义.yaml"
LEGACY_DATA = "业务数据.json"


def asset_refs(primary_service, name):
    directory = f"scenarios/{primary_service}/{name}"
    return {
        "write_scope": directory,
        "definition_ref": f"{directory}/{DEFINITION}",
        "data_ref": f"{directory}/{name}-业务数据.json",
        "diagram_ref": f"{directory}/{name}-场景测试时序图.md",
        "path": f"{directory}/test_{name}.py",
    }


def _diagram(definition, title, *, workspace):
    meta = definition["meta"]
    participants = {service: f"S{index}" for index, service in enumerate(meta["participants"], 1)}
    actor = "Python 场景测试" if workspace else meta["actor"]
    lines = ["sequenceDiagram", "    autonumber", "    " + participant_declaration("C", actor, "actor"),
             "    activate C"]
    lines.extend("    " + participant_declaration(alias, meta["participants"][service], "service")
                 for service, alias in participants.items())
    prose = [f"# {title}"]
    if not workspace:
        prose.extend(["", "前置条件", ""])
        prose.extend(f"- {item['description']}" for item in definition["preconditions"])
        prose.extend(["", "关键步骤", ""])
    business_steps = [step for step in definition["steps"] if workspace or step["phase"] != "smoke"]
    for index, step in enumerate(business_steps, 1):
        alias = participants[step["service"]]
        protocol = wrap_label(f"{step['method']} {step['path']}")
        action = f"{wrap_label(step['action'])}<br/>{protocol}"
        if not workspace:
            prose.append(f"{index}. {step['action']}：{step['result']}")
        indent = "    "
        if step.get("poll"):
            lines.append("    loop 在约定时限内观察")
            indent += "    "
        lines.extend(indent + message for message in (
            f"C->>{alias}: {action}", f"activate {alias}",
            f"{alias}-->>C: {wrap_label(step['result'])}", f"deactivate {alias}",
        ))
        if workspace:
            checks = ["核对响应状态"]
            if step["assertion_paths"]:
                checks.append("断言最终状态" if "final_state" in step else "核对业务结果")
            if step.get("capture"):
                checks.append("捕获业务标识")
            lines.append(indent + f"Note right of C: {'<br/>'.join(checks)}")
        if step.get("poll"):
            lines.append("    end")
    lines.append("    deactivate C")
    diagram = ensure_sequence_layout("\n".join(lines))
    issues = validate_sequence(diagram)
    return "\n".join([*prose, "", "```mermaid", diagram, "```", ""]), issues


def _script(definition, operations, *, data_file=None):
    meta = definition["meta"]
    ordered = definition["steps"]
    aliases = {key: f"operation_{index}" for index, key in enumerate(operations, 1)}
    lines = [
        '"""编排当前场景的服务调用、业务断言及恢复。"""', "", "import pytest", "",
        "from toolkit.python_api_test_generator.runtime import scenario_data, scenario_environment",
        "from toolkit.python_api_test_generator.scenario_runtime import run_key, run_step",
    ]
    if data_file:
        lines.append("from toolkit.python_api_test_generator.launchers import run_script")
    lines.extend([
        "", "", "@pytest.mark.business_e2e", f"@pytest.mark.scenario_id({meta['id']!r})", f"@pytest.mark.case_id({meta['id']!r})",
        f"def test_{meta['name']}():", "    scenario_environment()", "    data = scenario_data()",
    ])
    for key, (function, _) in operations.items():
        service, module, _ = key
        facade = f"qa.api.{service}.api" if data_file else f"services.{service}.{module}.api"
        lines.append(f"    from {facade} import {function} as {aliases[key]}")
    key = definition["isolation"]["run_key"]
    namespace = definition["isolation"]["namespace"]
    lines.extend(["", f"    values = {{{key!r}: run_key({namespace!r})}}"])

    def emit(step, indent):
        service_key = (step["service"], step["module"], step["operation"])
        lines.extend([
            indent + f"# {step['action']}",
            indent + f"run_step({aliases[service_key]}, {step['id']!r}, data, {step['data_ref']!r}, values,",
        ])
        if data_file:
            lines.append(indent + f"         data_file={data_file!r}, scenario_id={meta['id']!r},")
        else:
            lines.append(indent + f"         status={step['expect']['status']!r}, json_equals={step['expect']['json_equals']!r},")
        lines.append(indent + f"         capture={step.get('capture')!r}, poll={step.get('poll')!r})")

    recovery = {item["after"]: item for item in definition["cleanup"]}
    steps = {step["id"]: step for step in ordered}
    active = []
    indent = "    "
    for step in ordered:
        if step["phase"] in {"cleanup", "verify"}:
            break
        if step["id"] in recovery:
            active.append((recovery[step["id"]], indent))
            lines.append(indent + "try:")
            indent += "    "
        emit(step, indent)
    for item, indent in reversed(active):
        lines.extend([indent + "finally:", indent + "    try:"])
        emit(steps[item["cleanup"]], indent + "        ")
        lines.append(indent + "    finally:")
        emit(steps[item["verify"]], indent + "        ")
    if data_file:
        lines.extend(["", "", 'if __name__ == "__main__":',
                      f'    raise SystemExit(run_script(__file__, "e2e", {meta["primary_service"]!r}, {meta["name"]!r}))'])
    lines.append("")
    return "\n".join(lines)


def render(definition, data, operations, *, layout="legacy"):
    meta = definition["meta"]
    name = meta["name"]
    workspace = layout == "workspace"
    if workspace:
        refs = asset_refs(meta["primary_service"], name)
        data_file = PurePosixPath(refs["data_ref"]).name
        diagram_file = PurePosixPath(refs["diagram_ref"]).name
    else:
        data_file, diagram_file = LEGACY_DATA, "业务流程图.md"
    diagram, issues = _diagram(definition, PurePosixPath(diagram_file).stem if workspace else name, workspace=workspace)
    return {
        DEFINITION: _render_yaml("定义有序业务场景、证据、隔离及恢复", definition),
        data_file: json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        diagram_file: diagram,
        f"test_{name}.py": _script(definition, operations, data_file=data_file if workspace else None),
    }, issues
