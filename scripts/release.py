"""Build the devflow wheel and stage the npm installer payload."""

from __future__ import annotations

import shutil
import subprocess
import sys
import json
import tomllib
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NPM = ROOT / "npm"
INSTALLABLE_SKILLS = (
    "biz-flow-doc-generator",
    "python-api-test-generator",
    "sequence-diagram-generator",
    "architecture-diagram-generator",
)
ALLOWED_TOOLKIT_PACKAGES = {
    "biz_flow_doc_generator",
    "core",
    "python_api_test_generator",
    "sequence_diagram_generator",
    "architecture_diagram_generator",
}
ALLOWED_TOOLKIT_ROOT_FILES = {"__init__.py", "__main__.py", "cli.py"}


def stage_skill_payload(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in INSTALLABLE_SKILLS:
        source = ROOT / "skills" / name
        if not (source / "SKILL.md").is_file():
            raise RuntimeError(f"missing installable Skill: {source}")
        shutil.copytree(
            source,
            target / name,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
        )
    payload = sorted(path.name for path in target.iterdir())
    if payload != sorted(INSTALLABLE_SKILLS):
        raise RuntimeError(f"unexpected npm Skill payload: {payload}")


def verify_wheel_packages(archive: zipfile.ZipFile, python_version: str) -> None:
    """仅接受当前 toolkit 顶层布局；不约束现有包内的子包。"""
    for name in archive.namelist():
        if not name.startswith("toolkit/") and not name.startswith(f"devflow-{python_version}.dist-info/"):
            raise RuntimeError("wheel contains unexpected packages")
        if not name.startswith("toolkit/") or name == "toolkit/":
            continue
        parts = name.split("/")
        if len(parts) < 2 or not parts[1]:
            raise RuntimeError(f"wheel contains an invalid toolkit entry: {name}")
        if len(parts) == 2 and not name.endswith("/") and parts[1].endswith(".py"):
            if parts[1] in ALLOWED_TOOLKIT_ROOT_FILES:
                continue
            raise RuntimeError(f"wheel contains an unexpected toolkit root module: {parts[1]}")
        if parts[1] not in ALLOWED_TOOLKIT_PACKAGES:
            raise RuntimeError(f"wheel contains an unexpected toolkit package: {parts[1]}")


def main() -> int:
    subprocess.run([sys.executable, str(ROOT / "scripts" / "sync_sequence_conventions.py")], cwd=ROOT, check=True)
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "verify_git_snapshot_policy.py"), *INSTALLABLE_SKILLS],
        cwd=ROOT,
        check=True,
    )
    dist = ROOT / "dist"
    python_version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    npm_version = json.loads((NPM / "package.json").read_text(encoding="utf-8"))["version"]
    npm_name = json.loads((NPM / "package.json").read_text(encoding="utf-8"))["name"]
    if npm_name != "dev-flow":
        raise RuntimeError(f"unexpected npm package name: {npm_name}")
    if python_version != npm_version:
        raise RuntimeError(f"release version mismatch: Python={python_version}, npm={npm_version}")
    build = ROOT / "build"
    if build.exists():
        shutil.rmtree(build)
    dist.mkdir(parents=True, exist_ok=True)
    for old_wheel in dist.glob("*.whl"):
        old_wheel.unlink()
    subprocess.run(
        [sys.executable, "-m", "pip", "wheel", "--no-deps", "--wheel-dir", str(dist), str(ROOT)],
        cwd=ROOT,
        check=True,
    )
    wheels = sorted(dist.glob("devflow-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"expected one devflow wheel, found {len(wheels)}")
    with zipfile.ZipFile(wheels[0]) as archive:
        verify_wheel_packages(archive, python_version)
        entry_points = archive.read(
            f"devflow-{python_version}.dist-info/entry_points.txt"
        ).decode("utf-8").strip()
        if entry_points != "[console_scripts]\ndevflow = toolkit.cli:console_main":
            raise RuntimeError(f"unexpected wheel entry points: {entry_points}")
    npm_dist = NPM / "dist"
    if npm_dist.exists():
        shutil.rmtree(npm_dist)
    npm_dist.mkdir(parents=True, exist_ok=True)
    shutil.copy2(wheels[0], npm_dist / wheels[0].name)
    target_skills = NPM / "skills"
    if target_skills.exists():
        shutil.rmtree(target_skills)
    stage_skill_payload(target_skills)
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    subprocess.run([npm, "pack", "--ignore-scripts"], cwd=NPM, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
