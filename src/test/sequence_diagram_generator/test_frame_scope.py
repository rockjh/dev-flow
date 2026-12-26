"""控制框局部业务范围：JS 助手与 Python 独立复核的离线回归（不访问画板）。"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from toolkit.sequence_diagram_generator.frame_scope import (
    FRAME_NEST_INSET,
    FRAME_SIDE_INSET,
    FRAME_TITLE_ROW_MIN_HEIGHT,
    native_frame_scope_problems,
)

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "skills/sequence-diagram-generator/scripts/widen-frames.mjs"
FIXTURES = Path(__file__).parent / "fixtures"
TEMP = ROOT / ".dsh-tmp/frame-semantic/frame-scope/test-generated"
NODE = shutil.which("node")
CLI = shutil.which("whiteboard-cli")

LOCAL = """sequenceDiagram
    autonumber
    participant A as 调用方
    participant B as 订单服务
    participant C as 库存服务
    activate A
    activate B
    activate C
    A->>B: 提交请求
    opt 查询库存
        B->>C: 查询库存
        C-->>B: 返回库存
    end
    opt 仅自调用
        B->>B: 计算折扣
    end
    B-->>A: 返回结果
    deactivate A
    deactivate B
    deactivate C
"""

BRANCHES = """sequenceDiagram
    autonumber
    participant A as 调用方
    participant B as 订单服务
    participant C as 库存服务
    participant D as 仓储服务
    activate A
    activate B
    activate C
    activate D
    A->>B: 提交请求
    alt 库存充足
        B->>C: 预占库存
        opt 需要复核
            B->>C: 提交复核
        end
        C-->>B: 返回预占结果
    else 库存不足
        B->>B: 记录不足
        opt 补货提示
            B->>D: 查询在途
        end
        D-->>B: 返回在途结果
    end
    B-->>A: 返回最终结果
    deactivate A
    deactivate B
    deactivate C
    deactivate D
"""

EMPTY_OPT = """sequenceDiagram
    autonumber
    participant A as 调用方
    participant B as 订单服务
    activate A
    activate B
    A->>B: 提交请求
    opt 空的可选段
        Note over A: 仅说明，不是业务消息
    end
    B-->>A: 返回结果
    deactivate A
    deactivate B
"""

EMPTY_ALT = """sequenceDiagram
    autonumber
    participant A as 调用方
    participant B as 订单服务
    activate A
    activate B
    A->>B: 提交请求
    alt 有结果
        B-->>A: 返回结果
    else 无需处理
    end
    B-->>A: 返回最终结果
    deactivate A
    deactivate B
"""

ALL_EMPTY_ALT = """sequenceDiagram
    autonumber
    participant A as 调用方
    participant B as 订单服务
    A->>B: 提交请求
    alt 全部为空
    else 仍为空
    end
"""


def require_tools():
    assert NODE, "需要 Node.js 运行仓库内的控制框范围助手"
    assert CLI, "需要已安装的 whiteboard-cli 0.2.13 生成中性真实 raw"


def convert(name, mermaid):
    """用已安装转换器在临时目录生成新 raw，避免依赖旧转换输出。"""
    require_tools()
    TEMP.mkdir(parents=True, exist_ok=True)
    source = TEMP / f"{name}.mmd"
    raw = TEMP / f"{name}.raw.json"
    source.write_text(mermaid, encoding="utf-8")
    if not raw.exists():
        result = subprocess.run([CLI, "-i", str(source), "--to", "openapi", "--format", "json",
                                 "-o", str(raw)], capture_output=True, text=True, encoding="utf-8", timeout=120)
        assert result.returncode == 0, result.stderr
    return source, json.loads(raw.read_text(encoding="utf-8"))


def cli(source, raw, output):
    return subprocess.run([NODE, str(SCRIPT), str(source), str(raw), str(output)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def widen_from_files(source, raw, tag):
    """写 raw 的临时拷贝并执行三参数 CLI，返回新 raw 与摘要。"""
    TEMP.mkdir(parents=True, exist_ok=True)
    raw_path = TEMP / f"{tag}.input.json"
    output = TEMP / f"{tag}.output.json"
    raw_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    output.unlink(missing_ok=True)
    result = cli(source, raw_path, output)
    assert result.returncode == 0, result.stderr
    return json.loads(output.read_text(encoding="utf-8")), json.loads(result.stdout)


def frames_by_id(raw):
    return {node["id"]: node for node in raw["nodes"] if node["type"] == "combined_fragment"}


def old_fixture(name):
    return ((FIXTURES / f"whiteboard-cli-sequence-{name}.mmd").read_text(encoding="utf-8"),
            json.loads((FIXTURES / f"whiteboard-cli-sequence-{name}.json").read_text(encoding="utf-8")))


def test_three_lifelines_local_opt_excludes_caller_and_self_call_only_covers_self():
    source, raw = convert("local", LOCAL)
    widened, summary = widen_from_files(source, raw, "local")
    frames = sorted(summary["frames"], key=lambda item: item["id"])
    local_opt, self_opt = frames
    assert local_opt["frame_participant_aliases"] == ["B", "C"]
    assert self_opt["frame_participant_aliases"] == ["B"]
    assert local_opt["x_after"] == 220 - FRAME_SIDE_INSET == 196
    assert local_opt["width_after"] == (560 - 220) + 2 * FRAME_SIDE_INSET == 388
    # 自调用只有 B：B 生命线 x=220..340，不得因 A 或激活条扩展到 0..584。
    assert (self_opt["x_after"], self_opt["width_after"]) == (196, 168)
    assert self_opt["frame_participant_ids"] == [node["id"] for node in raw["nodes"]
                                                  if node.get("type") == "life_line"
                                                  and node.get("text", {}).get("text") == "订单服务"]
    assert local_opt["range_source"] == self_opt["range_source"] == "messages"
    assert local_opt["child_ids"] == self_opt["child_ids"] == []
    assert all(item["title_row_height_after"] == FRAME_TITLE_ROW_MIN_HEIGHT for item in frames)
    # 所有消息与生命线都不变；只写 x/width/col_sizes[0]/row_sizes[0]。
    assert widened["nodes"] != raw["nodes"]
    for before, after in zip(raw["nodes"], widened["nodes"]):
        before_copy, after_copy = deepcopy(before), deepcopy(after)
        if before_copy["type"] == "combined_fragment":
            for node in (before_copy, after_copy):
                node.pop("x")
                node.pop("width")
                node["table"]["meta"]["col_sizes"][0] = 0
                node["table"]["meta"]["row_sizes"][0] = 0
            assert before_copy == after_copy
        else:
            assert before_copy == after_copy
    assert native_frame_scope_problems(source.read_text(encoding="utf-8"), widened["nodes"]) == []


def test_alt_else_participants_belong_to_parent_not_sibling_opt():
    source, raw = convert("branches", BRANCHES)
    widened, summary = widen_from_files(source, raw, "branches")
    by_id = {item["id"]: item for item in summary["frames"]}
    alt = next(item for item in summary["frames"] if item["kind"] == "alt")
    opts = sorted((item for item in summary["frames"] if item["kind"] == "opt"), key=lambda item: item["x_before"])
    first_opt, second_opt = opts
    assert alt["frame_participant_aliases"] == ["B", "C", "D"]
    assert first_opt["frame_participant_aliases"] == ["B", "C"]
    assert second_opt["frame_participant_aliases"] == ["B", "D"]
    # alt 的直接消息含 else 中的自调用、分支返回与第二 opt 前消息；真正嵌套的是两个 opt。
    assert first_opt["id"] in alt["child_ids"] and second_opt["id"] in alt["child_ids"]
    assert alt["range_source"] == "messages+children"
    assert first_opt["range_source"] == second_opt["range_source"] == "messages"
    # 第一分支 opt 不含只在 else 分支出现的 D（r001:4），也不含 A。
    assert (first_opt["x_after"], first_opt["width_after"]) == (196, 388)
    assert (second_opt["x_after"], second_opt["width_after"]) == (196, 608)
    alt_node = frames_by_id(widened)[alt["id"]]
    for child_id in alt["child_ids"]:
        child = frames_by_id(widened)[child_id]
        assert alt_node["x"] <= child["x"] - FRAME_NEST_INSET + 1e-6
        assert alt_node["x"] + alt_node["width"] >= child["x"] + child["width"] + FRAME_NEST_INSET - 1e-6
    assert summary["lifeline_left_px"] == 0 and summary["lifeline_right_px"] == 780
    # 全局范围不是结果：父框/子框都没有覆盖调用方 A 的生命线左缘之外的全宽。
    assert alt_node["width"] < 780 + 2 * FRAME_SIDE_INSET
    assert native_frame_scope_problems(source.read_text(encoding="utf-8"), widened["nodes"]) == []


def test_old_frames_fixture_parents_wrap_real_children_and_can_shrink():
    source_text, raw = old_fixture("frames")
    source = TEMP / "frames-old.mmd"
    TEMP.mkdir(parents=True, exist_ok=True)
    source.write_text(source_text, encoding="utf-8")
    widened, summary = widen_from_files(source, raw, "frames-old")
    assert native_frame_scope_problems(source_text, raw["nodes"], unified_style=False) == []
    assert native_frame_scope_problems(source_text, raw["nodes"])  # 原始草稿未扩框，最终几何失败。
    assert native_frame_scope_problems(source_text, widened["nodes"]) == []
    frames = frames_by_id(widened)
    assert [item["nest_depth"] for item in summary["frames"]] == [2, 1, 0]
    assert all(item["title_row_height_before"] >= 0 for item in summary["frames"])
    for item in summary["frames"]:
        parent = frames[item["id"]]
        for child_id in item["child_ids"]:
            child = frames[child_id]
            assert parent["x"] <= child["x"] - FRAME_NEST_INSET + 1e-6
            assert parent["x"] + parent["width"] >= child["x"] + child["width"] + FRAME_NEST_INSET - 1e-6
        assert item["frame_participant_aliases"] == ["O", "D"]
    # 原宽 320 的 f001:1 业务范围仅 O/D：新宽度必须按业务重算，不能继续保留全局范围。
    assert len({(item["x_after"], item["width_after"]) for item in summary["frames"]}) == 3


def test_overwide_raw_frame_can_shrink_and_parent_left_can_be_negative():
    source_text, raw = old_fixture("frames")
    source = TEMP / "frames-wide.mmd"
    TEMP.mkdir(parents=True, exist_ok=True)
    source.write_text(source_text, encoding="utf-8")
    # 原 f001:3（opt）很宽；业务只应覆盖 O/D。
    for node in raw["nodes"]:
        if node["id"] == "f001:3":
            node["x"], node["width"], node["table"]["meta"]["col_sizes"][0] = 0, 1500, 1500
    widened, summary = widen_from_files(source, raw, "frames-wide")
    opt = next(item for item in summary["frames"] if item["id"] == "f001:3")
    assert opt["width_after"] == 388 and opt["width_increase_px"] < 0
    assert native_frame_scope_problems(source_text, widened["nodes"]) == []
    # 原 opt 很宽但按业务收窄为 388；父框仍按真实子框并集向外计算。
    outer = next(item for item in summary["frames"] if item["id"] == "f001:1")
    assert outer["x_after"] == 164 and "lifeline_left_px" in summary
    alt = next(item for item in summary["frames"] if item["id"] == "f001:2")
    assert (alt["x_after"], alt["width_after"]) == (180, 420)
    # 更外层的父框每侧再扩 16，因此 left=164、width=452。
    assert (outer["x_after"], outer["width_after"]) == (164, 452)


def test_nested_true_parent_gets_16_each_side_without_unrelated_participants():
    source_text, raw = old_fixture("frames")
    source = TEMP / "frames-nested.mmd"
    TEMP.mkdir(parents=True, exist_ok=True)
    source.write_text(source_text, encoding="utf-8")
    widened, summary = widen_from_files(source, raw, "frames-nested")
    nodes = frames_by_id(widened)
    alt, opt, loop = nodes["f001:2"], nodes["f001:3"], nodes["f001:1"]
    assert alt["x"] <= opt["x"] - 16 + 1e-6
    assert alt["x"] + alt["width"] >= opt["x"] + opt["width"] + 16 - 1e-6
    # 反射回来的 A（r001:1，x=25）只在 loop 外的首尾消息出现；所有内部框均不包含它。
    for item in summary["frames"]:
        assert item["frame_participant_aliases"] == ["O", "D"]
    # alt 含真实子 opt 并各外扩 16：180..600；它不按全局范围把调用方生命线 x=25 圈入。
    assert (alt["x"], alt["width"]) == (180, 420) and alt["x"] > 25 and loop["x"] == 164


def test_empty_opt_and_all_empty_alt_block_without_output_but_empty_else_alt_is_legal():
    for name, text in (("empty-opt", EMPTY_OPT), ("empty-alt", ALL_EMPTY_ALT)):
        source, raw = convert(name, text)
        output = TEMP / f"{name}.should-not-exist.json"
        output.unlink(missing_ok=True)
        result = cli(source, source.with_name(f"{name}.raw.json"), output)
        assert result.returncode != 0
        assert not output.exists()
        assert "空框" in result.stderr or "没有直接消息" in result.stderr or "业务范围" in result.stderr
        assert native_frame_scope_problems(text, raw["nodes"])  # Python 独立阻断。
    source_text = EMPTY_ALT
    source, raw = convert("empty-else", source_text)
    widened, summary = widen_from_files(source, raw, "empty-else")
    assert len(summary["frames"]) == 1
    assert summary["frames"][0]["frame_participant_aliases"] == ["B", "A"]
    assert summary["frames"][0]["kind"] == "alt"
    assert native_frame_scope_problems(source_text, widened["nodes"]) == []


def test_missing_mermaid_and_structure_ambiguity_rejected():
    source_text, raw = old_fixture("frames")
    temp_raw = TEMP / "missing-input.json"
    TEMP.mkdir(parents=True, exist_ok=True)
    temp_raw.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    output = TEMP / "missing-output.json"
    output.unlink(missing_ok=True)
    # 旧 2 参数 CLI 拒绝且不写输出。
    old = subprocess.run([NODE, str(SCRIPT), str(temp_raw), str(output)], capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    assert old.returncode != 0 and not output.exists()
    # 缺少源 Mermaid 也不能经 Python 复核放行。
    assert native_frame_scope_problems("", raw["nodes"])
    # 纵向部分相交：改一个子框 y 使其跨出父框，必须拒绝。
    partial = deepcopy(raw)
    target = next(n for n in partial["nodes"] if n["id"] == "f001:3")
    target["y"] = 1090.0  # 父 f001:2 底 1088.176，部分相交。
    assert any("部分相交" in item or "不一致" in item or "无法" in item
               for item in native_frame_scope_problems(source_text, partial["nodes"]))
    # 同高两个框（循环改到与 alt 同 y 同底）必须拒绝。
    same = deepcopy(raw)
    loop = next(n for n in same["nodes"] if n["id"] == "f001:1")
    alt_node = next(n for n in same["nodes"] if n["id"] == "f001:2")
    loop["y"] = alt_node["y"]
    loop["table"]["meta"]["row_sizes"][1] = sum(alt_node["table"]["meta"]["row_sizes"]) \
        - loop["table"]["meta"]["row_sizes"][0]
    assert any("同高" in item or "严格嵌套" in item or "不一致" in item or "无法" in item
               for item in native_frame_scope_problems(source_text, same["nodes"]))
    # 源 Mermaid 与 raw 文案不一致，不能把消息绑定到错误参与方。
    mismatch = deepcopy(raw)
    connector = next(n for n in mismatch["nodes"] if n["type"] == "connector")
    connector["connector"]["captions"]["data"][0]["text"] = "不同的消息"
    assert native_frame_scope_problems(source_text, mismatch["nodes"])
    assert native_frame_scope_problems(source_text.replace("loop 每笔待校验明细", "opt 每笔待校验明细"), raw["nodes"])


def test_cli_refuses_overwriting_input_existing_output_and_rewidening():
    require_tools()
    source, raw = convert("local", LOCAL)
    TEMP.mkdir(parents=True, exist_ok=True)
    raw_path = TEMP / "cli-protect.input.json"
    raw_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    original_raw = raw_path.read_bytes()
    original_mmd = source.read_bytes()
    # 输出等于输入：拒绝且原文件字节不变。
    same = cli(source, raw_path, raw_path)
    assert same.returncode != 0 and raw_path.read_bytes() == original_raw
    same_mmd = cli(source, raw_path, source)
    assert same_mmd.returncode != 0 and source.read_bytes() == original_mmd
    output = TEMP / "cli-protect.output.json"
    output.unlink(missing_ok=True)
    first = cli(source, raw_path, output)
    assert first.returncode == 0
    existed = output.read_bytes()
    assert raw_path.read_bytes() == original_raw and source.read_bytes() == original_mmd
    # 已有输出：拒绝且不覆盖。
    again = cli(source, raw_path, output)
    assert again.returncode != 0 and output.read_bytes() == existed
    # 已扩框输入：不能重复扩框，也不能写另一个新输出。
    rewidened = TEMP / "cli-protect.rewidened.json"
    rewidened.unlink(missing_ok=True)
    twice = cli(source, output, rewidened)
    assert twice.returncode != 0 and not rewidened.exists()


def test_python_independent_geometry_reports_frame_and_participants_and_rejects_extra_width():
    source_text, raw = old_fixture("frames")
    source = TEMP / "frames-python.mmd"
    TEMP.mkdir(parents=True, exist_ok=True)
    source.write_text(source_text, encoding="utf-8")
    widened, summary = widen_from_files(source, raw, "frames-python")
    assert native_frame_scope_problems(source_text, widened["nodes"], unified_style=True) == []
    assert native_frame_scope_problems(source_text, widened["nodes"], unified_style=False) == []
    broken = deepcopy(widened)
    node = next(item for item in broken["nodes"] if item["id"] == "f001:3")
    node["x"] -= 40
    node["width"] += 40
    node["table"]["meta"]["col_sizes"][0] += 40
    problems = native_frame_scope_problems(source_text, broken["nodes"], unified_style=True)
    assert problems and "f001:3" in problems[0]
    assert "r001:2" in problems[0] and "r001:3" in problems[0]
    # 未扩框的草稿只做结构复核；最终几何会失败。
    assert native_frame_scope_problems(source_text, raw["nodes"], unified_style=False) == []
    assert native_frame_scope_problems(source_text, raw["nodes"], unified_style=True)
    # 不加宽但只改 node.x 也失败。
    shifted = deepcopy(widened)
    shifted_frame = next(item for item in shifted["nodes"] if item["id"] == "f001:3")
    shifted_frame["x"] += 5
    assert native_frame_scope_problems(source_text, shifted["nodes"])
    # 标题行不足 56 由最终复核指出。
    short = deepcopy(widened)
    short_frame = next(item for item in short["nodes"] if item["id"] == "f001:3")
    short_frame["table"]["meta"]["row_sizes"][0] = 36
    assert any("标题行" in item and "f001:3" in item
               for item in native_frame_scope_problems(source_text, short["nodes"]))
