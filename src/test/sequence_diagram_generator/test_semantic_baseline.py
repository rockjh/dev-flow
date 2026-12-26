"""语义基线门禁：冻结树的身份、顺序、分支、参与者、资源与合法排版等价。"""
import copy
import hashlib
import json
from dataclasses import replace

from toolkit.sequence_diagram_generator.documents import SequenceRenderer
from toolkit.sequence_diagram_generator.models import (
    AnalysisScope,
    FlowModel,
    FlowStep,
    MessageResource,
    RequirementReport,
    Requirement,
    SemanticAnnotations,
    ProposedStep,
    SequenceArm,
    SequenceBlock,
    SequenceStep,
    SourceSymbol,
    ValidationReport,
)
from toolkit.sequence_diagram_generator.semantic_baseline import (
    build_semantic_baseline,
    semantic_baseline_problems,
    semantic_problems_for_mermaid,
    semantic_status,
)

SYMBOL = SourceSymbol("sym", "Demo", "", "python", "demo.py", 1, 2, "function")
ANNOTATIONS = SemanticAnnotations((), (), (), (), ())
REPORT = RequirementReport((), (), 0, 0, "", ValidationReport(()))


def _step(step_id, kind, sender, receiver, label, **extra):
    return FlowStep(step_id, "ctx", kind, sender, receiver, label, "",
                    (f"E-{step_id}",), **extra)


def _model():
    order = replace(
        _step("S-order", "call", "u", "s", "save order"),
        sender_resource=MessageResource("orders/new", "订单创建", "insert", ("E-resource",)),
    )
    alt = SequenceBlock("B-alt", "alt", "是否已有订单", (
        SequenceArm("X-hit", "already existed", (SequenceStep("S-lock"),)),
        SequenceArm("X-miss", "not exists", (SequenceStep("S-fail"),)),
    ))
    scope = AnalysisScope(SYMBOL, "demo")
    root_tree = SequenceBlock("B-root", "sequence", "保存订单流程", (SequenceArm("", "", (
        SequenceStep("S-order"),
        SequenceStep("S-write"),
        alt,
        SequenceStep("S-return"),
        SequenceStep("S-done"),
    )),))
    kw = dict(sequence=(), steps=(
        order,
        _step("S-write", "call", "u", "db", "write order row", receiver_role="database"),
        _step("S-lock", "call", "u", "redis", "lock key", receiver_role="database"),
        _step("S-fail", "call", "u", "queue", "notify failure", receiver_role="external"),
        _step("S-return", "return", "s", "u", "saved"),
        _step("S-done", "call_return", "u", "s", "done"),
    ))
    from toolkit.sequence_diagram_generator.models import ScopeAnalysis
    raw = ScopeAnalysis(
        scope, (), (), (), (), kw["steps"], (), (), root_tree,
    )
    return FlowModel((raw,), "fp")


def _build(model=None, annotations=ANNOTATIONS, intent="implementation", report=REPORT):
    return build_semantic_baseline(model or _model(), annotations, intent, report)


def _candidate(baseline=None, model=None):
    return SequenceRenderer().build(model or _model(), ANNOTATIONS, "implementation", REPORT).scenes[0].mermaid


def _digest(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def _rehash(payload):
    value = copy.deepcopy(payload)
    value.pop("digest", None)
    value["digest"] = _digest(value)
    return value


def _scene(baseline=None):
    return (baseline or _build())["scenes"][0]


def test_baseline_is_stable_json_and_identities_are_step_ids():
    baseline = _build()
    assert _build() == baseline
    json.dumps(baseline, ensure_ascii=False)
    assert baseline["version"] == "sequence-diagram-semantic-baseline.v1"
    assert len(baseline["scenes"]) == 1
    scene = baseline["scenes"][0]
    assert scene["view"] == "implementation"
    messages = [event for event in scene["events"] if event["type"] == "message"]
    assert [event["step_id"] for event in messages] == [
        "S-order", "S-write", "S-lock", "S-fail", "S-return", "S-done"]
    controls = [event for event in scene["events"] if event["type"] == "control"]
    assert controls[0]["block_id"] == "B-alt"
    arms = [event["arm_exit_id"] for event in scene["events"] if event["type"] == "arm"]
    assert arms == ["X-miss"]
    assert scene["resources"] == [{
        "step_id": "S-order", "side": "sender_resource",
        "resource": {"resource_id": "orders/new", "description": "订单创建",
                     "action": "insert", "evidence_ids": ["E-resource"]},
    }]
    assert _candidate() == _candidate()
    assert semantic_problems_for_mermaid(_candidate(), scene) == []


def test_formatting_br_color_font_spacing_and_init_are_equivalent():
    baseline = _build()
    scene = _scene(baseline)
    source = _candidate()
    changed = source.replace("P1->>P3: write order row",
                             "P1->>P3: <span style=\"color: #123456; font-size: 14px\">write<br/>order row</span>")
    changed = changed.replace("lock key", "lock<br/>key")
    changed = changed.replace('"actorMargin": 260', '"actorMargin": 400').replace(
        '"wrap": false', '"wrap": true')
    changed = changed.replace("P1->>P3: write order row", "P1  ->>  P3 :   write order row")
    assert changed != source
    assert semantic_problems_for_mermaid(changed, scene) == []
    assert build_semantic_baseline(_model(), ANNOTATIONS, "implementation", REPORT)["digest"] == baseline["digest"]
    # 生成模型中的合法折行与等价候选摘要保持；实际原图的标签已折行也不影响基线。
    wrapped = source.replace("write order row", "write<br/>order row")
    assert _build(_model())["scenes"][0]["digest"] == _scene()["digest"]
    assert semantic_problems_for_mermaid(wrapped, scene) == []


def test_reordering_messages_fails_with_step_identity():
    scene = _scene()
    source = _candidate()
    first = "P1->>P3: write order row"
    second = "P1->>P4: lock key"
    assert first in source and second in source
    changed = source.replace(first, "@@FIRST@@").replace(second, first).replace("@@FIRST@@", second)
    problems = semantic_problems_for_mermaid(changed, scene)
    assert problems
    text = "\n".join(problems)
    assert "REORDERED_EVENT" in text
    assert "step_id=S-write" in text or "step_id=S-lock" in text


def test_deleting_call_or_return_reports_missing_step_identity():
    scene = _scene()
    source = _candidate()
    deleted_call = source.replace("P1->>P3: write order row\n", "")
    problems = semantic_problems_for_mermaid(deleted_call, scene)
    assert any("MISSING_EVENT" in item and "step_id=S-write" in item for item in problems)
    deleted_return = source.replace("P2-->>P1: saved\n", "")
    problems = semantic_problems_for_mermaid(deleted_return, scene)
    assert any("MISSING_EVENT" in item and "step_id=S-return" in item for item in problems)


def test_deleting_lock_or_failure_branch_and_label_change_fail():
    scene = _scene()
    source = _candidate()
    no_lock = source.replace("P1->>P4: lock key\n", "")
    problems = semantic_problems_for_mermaid(no_lock, scene)
    assert any("MISSING_EVENT" in item and "step_id=S-lock" in item for item in problems)
    no_failure = source.replace("P1->>P5: notify failure\n", "")
    problems = semantic_problems_for_mermaid(no_failure, scene)
    assert any("MISSING_EVENT" in item and "step_id=S-fail" in item for item in problems)
    no_label = source.replace("alt already existed\n", "alt \n")
    problems = semantic_problems_for_mermaid(no_label, scene)
    text = "\n".join(problems)
    assert "block_id=B-alt" in text
    assert "already existed" in text
    changed_condition = source.replace("alt already existed", "alt someone changed condition")
    problems = semantic_problems_for_mermaid(changed_condition, scene)
    text = "\n".join(problems)
    assert "block_id=B-alt" in text and "someone changed condition" in text
    no_arm = source.replace("else not exists\n", "")
    problems = semantic_problems_for_mermaid(no_arm, scene)
    assert any("X-miss" in item or "arm_exit_id" in item for item in problems)


def test_sync_async_arrow_kind_change_fails():
    scene = _scene()
    source = _candidate()
    async_call = source.replace("P1->>P3: write order row", "P1-)P3: write order row")
    problems = semantic_problems_for_mermaid(async_call, scene)
    assert problems
    assert any("step_id=S-write" in item and "arrow" in item for item in problems)


def test_added_participant_and_control_fail():
    scene = _scene()
    source = _candidate()
    more_participant = source.replace("participant P1 as u\n",
                                      "participant P1 as u\nparticipant P9 as extra\n")
    problems = semantic_problems_for_mermaid(more_participant, scene)
    assert any(item.startswith("PARTICIPANT_ADDED") and "extra" in item for item in problems)
    swapped = source.replace("participant P3 as db\nparticipant P4 as redis",
                             "participant P4 as redis\nparticipant P3 as db")
    assert any(item.startswith("PARTICIPANT_ORDER_CHANGED")
               for item in semantic_problems_for_mermaid(swapped, scene))
    extra_control = source.replace("P1->>P3: write order row\n",
                                   "opt extra condition\nP1->>P3: write order row\nend\n")
    problems = semantic_problems_for_mermaid(extra_control, scene)
    assert any(item.startswith("ADDED_EVENT") and "opt" in item for item in problems)


def test_inline_activation_spelling_is_equivalent_but_actual_coverage_change_fails():
    scene = _scene()
    source = _candidate()
    explicit = "P1->>P2: save order\nactivate P2\n"
    assert explicit in source
    inline = source.replace(explicit, "P1->>+P2: save order\n")
    assert semantic_problems_for_mermaid(inline, scene) == []
    missing_activation = source.replace(explicit, "P1->>P2: save order\n")
    problems = semantic_problems_for_mermaid(missing_activation, scene)
    assert any(item.startswith("ACTIVATION_COVERAGE_CHANGED") and "participant:s" in item
               for item in problems)
    assert any(item.startswith("ACTIVATION_CLOSE_WITHOUT_OPEN") for item in problems)
    missing_final_close = source.replace("deactivate P0\n", "")
    problems = semantic_problems_for_mermaid(missing_final_close, scene)
    assert any(item.startswith("ACTIVATION_FINAL_CHANGED") for item in problems)


def test_label_wrap_candidates_preserve_ascii_words_and_deleted_word_fails():
    scene = _scene()
    source = _candidate()
    good = source.replace("write order row", "write order<br/>row")
    assert semantic_problems_for_mermaid(good, scene) == []
    bad = source.replace("write order row", "write row")
    assert semantic_problems_for_mermaid(bad, scene)


def _empty_alt_model():
    model = _model()
    scope = model.scopes[0]
    empty_alt = SequenceBlock("B-empty", "opt", "可选操作", (
        SequenceArm("X-empty-else", "skip", ()),
        SequenceArm("X-empty-second", "another skip", ()),
    ))
    # 用 opt 多臂制造带空分支的控制块（渲染器会为每个空臂生成 Note）。
    tree = SequenceBlock("B-root2", "sequence", "空分支", (SequenceArm("", "", (
        SequenceStep("S-order"), empty_alt)),))
    # 空分支场景仍然只保留本树真正呈现的步骤；删除未渲染步骤不能留在冻结参与者事实中。
    displayed = {"S-order"}

    def collect(block):
        for arm in block.arms:
            for item in arm.items:
                if isinstance(item, SequenceBlock):
                    collect(item)
                else:
                    displayed.add(item.step_id)
    collect(tree)
    return replace(model, scopes=(replace(scope, sequence=tree,
                                           steps=tuple(s for s in scope.steps if s.step_id in displayed)),))


def test_empty_alt_branch_note_text_is_preserved_and_whitespace_only_is_legal():
    model = _empty_alt_model()
    baseline = _build(model)
    scene = baseline["scenes"][0]
    assert any(event.get("block_id") == "B-empty" for event in scene["events"])
    assert any(event["type"] == "note" for event in scene["events"])
    source = _candidate(model=model)
    assert semantic_problems_for_mermaid(source, scene) == []
    reformatted = source.replace("此条件内无业务动作", "此条件内无<br/>业务动作")
    assert semantic_problems_for_mermaid(reformatted, scene) == []
    assert semantic_problems_for_mermaid(
        source.replace("此条件内无业务动作", "此条件内无动作"), scene)


def test_resource_fields_are_preserved_by_baseline_model_comparison():
    baseline = _build()
    model = _model()
    scope = model.scopes[0]
    order = replace(scope.steps[0], sender_resource=None)
    dropped = FlowModel((replace(scope, steps=(order,) + scope.steps[1:]),), model.source_fingerprint)
    candidate = _build(dropped)
    assert _candidate(dropped) == _candidate()  # Mermaid 看不到资源记录，专项比较必须失败。
    problems = semantic_baseline_problems(baseline, candidate)
    assert any("RESOURCE_MISSING" in item and "S-order" in item for item in problems)
    # 不能只信任候选自报 digest：保留旧 digest 也不能骗过内容核对。
    forged = copy.deepcopy(baseline)
    forged["scenes"][0]["resources"][0]["resource"]["action"] = "delete"
    problems = semantic_baseline_problems(baseline, forged)
    assert any("BASELINE_DIGEST_INVALID" in item for item in problems)
    rehashed = _rehash(forged["scenes"][0])
    candidate = copy.deepcopy(baseline)
    candidate["scenes"][0] = rehashed
    candidate = _rehash(candidate)
    problems = semantic_baseline_problems(baseline, candidate)
    assert any("RESOURCE_CHANGED" in item and "action" in item and "S-order" in item
               for item in problems)


def test_proposal_scene_is_separate_and_has_own_identities():
    annotations = SemanticAnnotations(
        (), (), (),
        (ProposedStep("P-new", ("R-1",), "u", "s", "query status", "proposed"),),
        (), (), None, (),
    )
    report = RequirementReport(
        (Requirement("R-1", ("seg-1",), "查询状态", "accepted", "", ""),),
        (),
        1, 1, "", ValidationReport(()),
    )
    baseline = _build(annotations=annotations, intent="proposal", report=report)
    assert [scene["view"] for scene in baseline["scenes"]] == ["implementation", "proposal"]
    proposal = baseline["scenes"][1]
    assert proposal["scope_id"] == "requirement-plan"
    assert [event["step_id"] for event in proposal["events"] if event["type"] == "message"] == [
        "P-new"]
    bundle = SequenceRenderer().build(_model(), annotations, "proposal", report)
    assert semantic_problems_for_mermaid(bundle.scenes[1].mermaid, proposal) == []
    assert any(event.get("kind") == "proposed" for event in proposal["events"])


def test_missing_baseline_status_is_not_recorded_not_forged():
    assert semantic_status(None) == "not_recorded"
    assert semantic_status("") == "not_recorded"
    assert semantic_status("abc") == "recorded"
    assert len(_build()["digest"]) == 64
    assert _build()["digest"] == _build()["digest"]
