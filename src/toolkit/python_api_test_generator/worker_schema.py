"""Python API 原生 owner 交接的 schema 文档。"""


def _object(*, optional=(), **fields):
    return {"type": "object", "properties": fields, "required": [key for key in fields if key not in optional],
            "additionalProperties": False}


def _array(items, **limits):
    return {"type": "array", "items": items, **limits}


_TEXT = {"type": "string"}
_NONEMPTY = {**_TEXT, "minLength": 1}
_NONBLANK = {**_NONEMPTY, "pattern": r"\S"}
_HASH = {**_TEXT, "pattern": r"^[0-9a-f]{64}$"}
_RUN_ID = {**_TEXT, "pattern": r"^[0-9a-f]{32}$"}
_TASK_ID = {**_TEXT, "pattern": r"^W-[0-9a-f]{24}$"}
_ATTEMPT_NO = {"type": "integer", "minimum": 1, "maximum": 3}
_OBSERVED_TIME = ["host", "coordinator_observed"]
_FILE_HASHES = _array(_object(path=_NONEMPTY, sha256=_HASH))
_SCOPE = {**_NONEMPTY, "description": "API 使用 service/module。新版场景和自定义任务分别使用 scenario:主服务/场景名 和 custom:主服务/任务名。旧场景使用 scenario:目录原名。"}
_WRITE_SCOPE = {**_array(_NONEMPTY, minItems=1), "description": "项目相对目录。业务包仅写本包的测试资产，索引由协调者维护。"}
_TASK = _object(
    task_id=_TASK_ID, scope=_SCOPE, kind={"enum": ["api", "e2e", "custom"]},
    write_scope=_WRITE_SCOPE, result_path=_NONEMPTY, questions=_array(_NONEMPTY, minItems=1),
)
_ATTEMPT = _object(
    attempt=_ATTEMPT_NO, status={"enum": ["success", "failed", "timeout", "interrupted", "spawn_failed"]},
    child_agent_id=_TEXT, tool_references=_array(_NONEMPTY, minItems=1),
    time_source={"enum": [*_OBSERVED_TIME, "unavailable"]}, started_at=_TEXT, ended_at=_TEXT,
    reclaimed_at=_TEXT, reclaim_state={"enum": ["reclaimed", "unsupported", "not_observed"]}, error=_TEXT,
)
_OBSERVATION = _object(
    observed_at=_NONEMPTY, active_task_ids=_array(_TASK_ID, minItems=2, maxItems=10),
    active_child_agent_ids=_array(_NONEMPTY, minItems=2, maxItems=10),
    active_attempts=_array(_ATTEMPT_NO, minItems=2, maxItems=10),
    tool_reference=_NONEMPTY, time_source={"enum": _OBSERVED_TIME},
)
_LINE = {"type": "integer", "minimum": 1}
_REVIEW_SOURCE = _object(
    optional=("end_line", "sha256"), kind={"enum": ["source", "test", "design", "protocol"]},
    file={**_NONBLANK, "pattern": r"^(?:[^/\\:\x00-\x1f]+/)*[^/\\:\x00-\x1f]+$",
          "description": "固定来源中的相对路径，使用 / 分隔。"},
    line=_LINE, end_line=_LINE, sha256={**_TEXT, "maxLength": 64, "pattern": r"^[0-9a-fA-F]{64}$"},
)
_REVIEW = _object(
    optional=("question", "effect", "conditions"), case_id=_NONBLANK, endpoint_id=_NONBLANK,
    status={"enum": ["resolved", "unresolved", "conflict", "characterization"]},
    basis={"enum": ["explicit", "derived", "unknown"]}, conclusion=_NONBLANK, sources=_array(_REVIEW_SOURCE),
    question=_TEXT, effect={"enum": ["read", "write", "unknown"]}, conditions=_NONBLANK,
)
_RESULT = _object(
    optional=("reviews",), attempt=_ATTEMPT_NO, artifact_hashes=_FILE_HASHES, changed_paths=_array(_NONEMPTY),
    diagnostics=_array(_NONEMPTY, minItems=1), reviews=_array(_REVIEW),
)
_RESULT["description"] = "路径以项目根为基准。交付实际文件的 SHA-256 和逐项分析结论或缺口。"

WORKER_SCHEMAS = {
    "python-api.worker-task-package": _object(
        protocol_version={"type": "integer", "const": 1}, domain={"const": "python-api"}, run_id=_RUN_ID,
        qa_root=_NONEMPTY, execution_mode={"enum": ["native", "serial"]}, execution_approval=_TEXT,
        validation_stage={"const": "generation"}, input_hash=_HASH, tasks=_array(_TASK, minItems=1),
        baseline_files=_FILE_HASHES, handoff_root=_NONEMPTY,
        submission_contract={"const": "python-api.worker-submission"}, stop_conditions=_array(_NONEMPTY, minItems=1),
    ),
    "python-api.worker-result": _RESULT,
    "python-api.worker-submission": _object(
        run_id=_RUN_ID, task_id=_TASK_ID, package_hash=_HASH, task_hash=_HASH, input_hash=_HASH,
        record_origin={"enum": ["host-attested"], "description": "协调者已核对实际宿主会话记录。"},
        permission_enforcement={"enum": ["shared_workspace_instructions", "host_sandbox", "worktree", "staging_patch"]},
        attempts=_array(_ATTEMPT, minItems=1, maxItems=3), result=_RESULT, result_hash=_HASH,
        active_observations=_array(_OBSERVATION),
    ),
}


def _component_source(driver, required, properties, optional=None):
    return {
        "type": "object",
        "required": ["driver", "resources", *required],
        "properties": {
            "driver": {"const": driver},
            "resources": {
                "type": "object", "minProperties": 1,
                "additionalProperties": {"type": "object", "additionalProperties": True},
            },
            "timeout_seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 120},
            "ssl": {"type": "boolean"}, "ssl_certfile": _NONEMPTY, "ssl_keyfile": _NONEMPTY,
            "ssl_ca_certs": _NONEMPTY, "ssl_check_hostname": {"type": "boolean"},
            **(optional or {}),
            **properties,
        },
        "additionalProperties": False,
    }


_COMPONENT_SOURCE_SCHEMA = {
    "description": "qa/env/<env>.yaml 的 data_sources；凭据只能通过运行环境变量引用。",
    "oneOf": [
        _component_source("sqlite", ("path",), {"path": _NONEMPTY}),
        _component_source("mysql", ("host", "port", "database", "user", "password", "allowed_targets", "allowed_databases"), {
            "host": _NONEMPTY, "port": {"type": "integer", "minimum": 1, "maximum": 65535},
            "database": _NONEMPTY, "user": _NONEMPTY, "password": _NONEMPTY,
            "allowed_targets": _array(_NONEMPTY, minItems=1), "allowed_databases": _array(_NONEMPTY, minItems=1),
        }),
        _component_source("redis", ("host", "key_template", "allowed_targets"), {
            "host": _NONEMPTY, "port": {"type": "integer", "minimum": 1, "maximum": 65535},
            "key_template": _NONEMPTY, "allowed_targets": _array(_NONEMPTY, minItems=1),
        }, {"username": _NONEMPTY, "password": _NONEMPTY,
            "db": {"type": "integer", "minimum": 0, "maximum": 15}}),
        _component_source("elasticsearch", ("urls", "allowed_targets"), {
            "urls": _array(_NONEMPTY, minItems=1), "allowed_targets": _array(_NONEMPTY, minItems=1),
        }, {"api_key": _NONEMPTY, "username": _NONEMPTY, "password": _NONEMPTY}),
        _component_source("kafka", ("bootstrap_servers", "allowed_targets"), {
            "bootstrap_servers": _NONEMPTY, "allowed_targets": _array(_NONEMPTY, minItems=1),
        }, {"security_protocol": {"enum": ["PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"]},
            "sasl_username": _NONEMPTY, "sasl_password": _NONEMPTY}),
    ],
}
_COMPONENT_OPERATION_SCHEMA = _object(
    kind={"const": "component"},
    action={"enum": ["observe", "prepare", "cleanup"]},
    phase={"enum": ["prepare", "business", "observe", "cleanup", "verify"]},
    source=_NONBLANK, resource=_NONBLANK, step_id=_NONBLANK,
    side_effect={"enum": ["read", "write"]},
    request=_object(optional=("selector", "expect", "operation", "values"),
                    selector={"type": "object"}, expect={"type": "object"},
                    operation=_NONEMPTY, values={"type": "object"}),
    assertions={"type": "array", "maxItems": 0},
    line=_LINE, file=_NONBLANK,
)
_COMPONENT_EVENT_SCHEMA = _object(
    optional=("step_id", "resource_ref", "elapsed_ms", "attempts", "timeout_seconds",
              "interval_seconds", "error_type", "restoration", "observed_range", "retention"),
    step_id={"type": ["string", "null"]}, action={"enum": ["observe", "prepare", "cleanup", "restore", "verify"]},
    status={"enum": ["started", "passed", "failed", "not_applicable"]},
    source=_NONBLANK, resource=_NONBLANK,
    driver={"enum": ["mysql", "redis", "elasticsearch", "kafka", "sqlite"]},
    resource_ref={"type": "string", "pattern": r"^[0-9a-f]{16}$"},
    elapsed_ms={"type": "number", "minimum": 0}, attempts={"type": "integer", "minimum": 1},
    timeout_seconds={"type": "number", "minimum": 0, "maximum": 120},
    interval_seconds={"type": "number", "exclusiveMinimum": 0, "maximum": 120},
    error_type=_TEXT, restoration={"enum": ["passed", "failed", "not_applicable"]},
    observed_range={"type": "object", "additionalProperties": False,
                    "properties": {
                        "start_offset": {"type": "integer", "minimum": 0},
                        "last_offset": {"type": ["integer", "null"], "minimum": 0},
                        "records": {"type": "integer", "minimum": 0},
                        "matched": {"type": "integer", "minimum": 0},
                    }},
    retention={"enum": ["not_applicable"]},
)
WORKER_SCHEMAS.update({
    "python-api.component-source": _COMPONENT_SOURCE_SCHEMA,
    "python-api.component-operation": _COMPONENT_OPERATION_SCHEMA,
    "python-api.component-event": _COMPONENT_EVENT_SCHEMA,
})
