"""校验箭头 SVG 归一化脚本的 CLI 参数与副本输出，不触碰真实画板或仓库文件。"""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "skills/sequence-diagram-generator/scripts/normalize-arrow-svg.mjs"

# 线上回读导出的 refX=7 / 实线 gap=7 基线：只用于独立副本的几何测量。
RAW_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="240" height="80">
  <defs>
    <marker id="connector-arrow-1" viewBox="0 0 7 12" refX="7" refY="0" markerUnits="userSpaceOnUse" orient="auto">
      <path d="M 0 -6 L 6 0 L 0 6 M 0 0 L 6 0"/>
    </marker>
  </defs>
  <path id="message-1" d="M 10 20 L 20 20" marker-end="url(#connector-arrow-1)" stroke-dasharray="0 0 10 7"/>
</svg>
"""
NORMALIZED_SVG = RAW_SVG.replace('refX="7"', 'refX="6"').replace(
    'stroke-dasharray="0 0 10 7"', 'stroke-dasharray="0 0 11 6"'
)


def run_cli(*args, cwd=None):
    node = shutil.which("node")
    if not node:
        pytest.skip("需要 Node.js 才能运行随 Skill 安装的 normalize-arrow-svg.mjs")
    return subprocess.run(
        [node, str(SCRIPT), *map(str, args)],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_cli_normalizes_separate_output_copy(tmp_path):
    source, output = tmp_path / "in.svg", tmp_path / "out.svg"
    original = RAW_SVG.encode("utf-8")
    source.write_bytes(original)

    result = run_cli(source, output)

    assert result.returncode == 0, result.stderr
    # 输入是原始 SVG，不能被脚本内容覆盖；归一化只写另一个输出文件。
    assert source.read_bytes() == original
    assert output.read_bytes() == NORMALIZED_SVG.encode("utf-8")
    written = output.read_text(encoding="utf-8")
    assert 'id="connector-arrow-1"' in written and 'refX="6"' in written
    assert 'refX="7"' not in written
    assert 'stroke-dasharray="0 0 11 6"' in written
    assert 'stroke-dasharray="0 0 10 7"' not in written


def test_cli_rejects_same_path_and_keeps_input(tmp_path):
    source = tmp_path / "in.svg"
    original = RAW_SVG.encode("utf-8")
    source.write_bytes(original)
    # 同一文件的不同写法（未规范化的 .. 路径）也必须识别为同路径。
    aliases = [source, tmp_path / "sub" / ".." / "in.svg"]

    for output in aliases:
        result = run_cli(source, output)

        assert result.returncode != 0, f"输出与输入同路径时必须非零退出：{output}"
        assert result.stderr.strip(), "同路径错误必须写入 stderr"
        assert "输出" in result.stderr or "路径" in result.stderr, result.stderr
        assert source.read_bytes() == original, "同路径调用不得覆盖输入 SVG"


def test_cli_reports_missing_arguments_and_missing_input(tmp_path):
    source, output = tmp_path / "in.svg", tmp_path / "out.svg"
    original = RAW_SVG.encode("utf-8")
    source.write_bytes(original)

    for args in ((), (source,), (source, output, tmp_path / "extra.svg")):
        result = run_cli(*args)
        assert result.returncode != 0, args
        assert "用法" in result.stderr, result.stderr
        assert source.read_bytes() == original
        assert not output.exists(), "参数错误时不得写出输出文件"

    missing = tmp_path / "missing.svg"
    result = run_cli(missing, output)
    assert result.returncode != 0
    assert "不存在" in result.stderr and str(missing) in result.stderr, result.stderr
    assert not output.exists(), "输入不存在时不得创建输出文件"
    assert source.read_bytes() == original
