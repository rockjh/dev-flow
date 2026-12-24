"""用领域生成器重建 Python Skill 的静态样例。默认仅比较。

示例协议在教学构造时补充 TaskPage.code，让当前业务生成器能生成可执行的
查询用例；它不替代仓库中由 Git blob 固定的原任务管理协议和设计证据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory

import yaml

from toolkit.python_api_test_generator.api_generation import generate_api
from toolkit.python_api_test_generator.business import check as check_business

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = ROOT / "skills/python-api-test-generator/example"
EXAMPLE = PRODUCT / "qa"
INPUT = Path("src/test/python_api_test_generator/example/task_management")
# 用提交中的 blob 保留原始证据，不依赖已退役的 Skill 路径。
SOURCE_BLOBS = {
    "openapi.json": "3bb4becb71e30105162c351f1dea9e5c339c7e0f",
    "design.md": "f89a57d3eff91bd1ecc9e9f803a55d8b2a541674",
    "module-map.yaml": "9d8bac89a958ff9ea5b39c1184670ea376d16e10",
    "cases.yaml": "975def542bff50e5fb56b8a013a75e07f0866660",
}
SERVICE = "task_service"
PACKAGE = "tasks"
MODULE = Path(f"contracts/{SERVICE}/{PACKAGE}")
PACKAGE_PATH = Path(f"api/{SERVICE}/{PACKAGE}")


class ExamplePending(ValueError):
    """生成器只能产出部分契约层用例；没有可执行输出时停止同步。"""


def legacy_blob(name: str) -> str:
    return subprocess.run(
        ["git", "cat-file", "blob", SOURCE_BLOBS[name]], cwd=ROOT, capture_output=True,
        encoding="utf-8", check=True,
    ).stdout


def freeze_fixture(root: Path) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
    }

    def git(*args):
        return subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=root, env=env, capture_output=True, encoding="utf-8", check=True,
        ).stdout.strip()

    git("init", "-q", "--template=", "--initial-branch=fixture", "--object-format=sha1")
    git("add", "--", INPUT.as_posix())
    git("-c", "core.hooksPath=.git/hooks", "commit", "-qm", "Synthetic task API fixture")
    return git("rev-parse", "HEAD")


def yaml_load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def teaching_protocol() -> dict:
    """返回以原协议为底、明确补充教学字段的合成输入。"""
    original = json.loads(legacy_blob("openapi.json"))
    task_page = original["components"]["schemas"]["TaskPage"]
    if "code" in task_page["properties"]:
        raise ValueError("原固定协议已包含 TaskPage.code，需重新核对教学补充")
    original["components"]["schemas"]["CreateTask"]["properties"]["payload"]["example"] = {"scope": "all"}
    original["components"]["parameters"]["TaskId"]["schema"]["example"] = "00000000-0000-4000-8000-000000000001"
    # 仅教学协议：原 TaskPage 没有业务码字段；补充它是为了演示当前查询用例的真实编译输出。
    task_page["properties"]["code"] = {"type": "integer", "example": 0}
    task_page["description"] = "教学协议补充：设计声明的业务码 $.code。原任务管理协议未声明此字段。"
    return original


def build_example(work: Path) -> Path:
    repo = work / "task-source"
    source = repo / INPUT
    source.mkdir(parents=True)
    spec = source / "openapi.json"
    write_json(spec, teaching_protocol())
    design = source / "design.md"
    design.write_text((ROOT / INPUT / "design.md").read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    mapping = source / "module-map.yaml"
    mapping.write_text(legacy_blob("module-map.yaml"), encoding="utf-8", newline="\n")
    qa = work / "qa"
    commit = freeze_fixture(repo)
    result = generate_api(qa, service=SERVICE, openapi=spec, module_map=mapping,
                          design_files=(design,), source_root=repo, commit=commit, layout="business")
    if not result["ok"]:
        raise ValueError(result["diagnostics"])
    if not result.get("runnable_count"):
        raise ExamplePending("当前生成器没有产出可复制的 API 契约脚本：" + str(result.get("pending") or ""))
    # 独立测试仓的离线协议位于 qa/openapi/<服务>/openapi.json；保存的正是本次冻结的合成教学协议。
    protocol = qa / "openapi" / SERVICE / "openapi.json"
    protocol.parent.mkdir(parents=True, exist_ok=True)
    protocol.write_bytes(spec.read_bytes())
    report = check_business(qa, "api", service=SERVICE, module=PACKAGE)
    api = report["api"]
    if not api["ok"]:
        raise ValueError(f"当前示例静态检查失败：{api.get('issues')}")
    if api["runnable_count"] != result["runnable_count"]:
        raise ValueError("当前示例缺少可执行输出或可执行计数不一致")
    detail = yaml_load(qa / "contracts/generation-state.yaml")["services"][SERVICE]["modules"][PACKAGE]
    for endpoint in detail["endpoints"].values():
        if endpoint["protocol"]["sha256"] != hashlib.sha256(protocol.read_bytes()).hexdigest():
            raise ValueError("教学协议副本与冻结协议摘要不一致")
    for name, relative in (("configuration.yaml", "conf/config.yaml"), ("environment.yaml", "env/example.yaml")):
        destination = qa / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        # 用规范 LF 写入配置，避免 checkout 换行设置影响复现。
        destination.write_text((ROOT / INPUT / name).read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    return qa


def files(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="更新仓库的静态样例")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="devflow-python-api-example-") as temporary:
        generated = files(build_example(Path(temporary)))
        current = files(EXAMPLE)
        differences = sorted(path.as_posix() for path in generated.keys() | current.keys() if generated.get(path) != current.get(path))
        if args.write:
            # 本脚本只接管 Skill 自己的 qa 示例目录：删除已确认的旧生成布局并写入本次真实输出。
            if not EXAMPLE.is_relative_to(PRODUCT):
                raise ValueError(f"示例目录超出 Skill：{EXAMPLE}")
            if EXAMPLE.exists():
                rmtree(EXAMPLE)
            for relative, content in generated.items():
                target = EXAMPLE / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            differences = []
        for path in differences:
            print(path)
        return int(bool(differences))


if __name__ == "__main__":
    raise SystemExit(main())
