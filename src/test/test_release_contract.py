from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
NPM = ROOT / "npm"
RELEASE = runpy.run_path(str(ROOT / "scripts/release.py"))
SKILL_NAMES = {
    "biz-flow-doc-generator",
    "python-api-test-generator",
    "sequence-diagram-generator",
    "architecture-diagram-generator",
}


class ReleaseContractTests(unittest.TestCase):
    def test_python_and_npm_publish_one_matching_cli(self) -> None:
        python = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        npm = json.loads((NPM / "package.json").read_text(encoding="utf-8"))

        self.assertEqual(python["project"]["version"], npm["version"])
        self.assertEqual("dev-flow", npm["name"])
        self.assertEqual({"devflow": "toolkit.cli:console_main"}, python["project"]["scripts"])
        self.assertEqual({"devflow": "bin/devflow.js"}, npm["bin"])
        self.assertIn("scripts/", npm["files"])
        self.assertIn("dist/", npm["files"])
        self.assertIn("skills/", npm["files"])
        self.assertEqual("node scripts/install.js", npm["scripts"]["postinstall"])

    def test_npm_payload_excludes_shared_support_directories(self) -> None:
        shared = ROOT / "skills" / "_shared"
        self.assertFalse(shared.is_dir() and any(path.is_file() for path in shared.rglob("*")))

    def test_npm_skill_payload_matches_all_canonical_files(self) -> None:
        self.assertCountEqual(SKILL_NAMES, RELEASE["INSTALLABLE_SKILLS"])
        self.assertEqual(SKILL_NAMES, {p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md")})
        with tempfile.TemporaryDirectory() as temporary:
            payload = Path(temporary) / "skills"
            RELEASE["stage_skill_payload"](payload)
            self.assertEqual(SKILL_NAMES, {path.name for path in payload.iterdir() if path.is_dir()})
            for name in SKILL_NAMES:
                canonical = ROOT / "skills" / name
                staged = payload / name
                expected = {
                    path.relative_to(canonical): path.read_bytes() for path in canonical.rglob("*")
                    if path.is_file() and ".git" not in path.parts and "__pycache__" not in path.parts
                    and path.suffix != ".pyc"
                }
                actual = {path.relative_to(staged): path.read_bytes() for path in staged.rglob("*") if path.is_file()}
                self.assertEqual(expected.keys(), actual.keys(), name)
                self.assertIn(Path("agents/openai.yaml"), actual, name)
                for relative in expected:
                    self.assertEqual(expected[relative], actual[relative], f"{name}/{relative}")

    def test_canonical_skill_example_locks_are_unique_and_owned(self) -> None:
        for name in SKILL_NAMES:
            canonical = ROOT / "skills" / name
            locks = list(canonical.rglob(f"{name}-version.json"))
            if name == "python-api-test-generator":
                # 静态教学产物只有生成状态，业务版本由隔离项目的 init 建立。
                self.assertEqual([], locks)
                continue
            self.assertEqual(1, len(locks), name)

    @unittest.skipUnless(shutil.which("node"), "node is required to verify the npm runtime")
    def test_npm_runtime_resolves_the_pipx_executable_without_path_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            bin_dir = Path(temporary).resolve()
            executable = bin_dir / ("devflow.exe" if os.name == "nt" else "devflow")
            executable.touch()
            script = "console.log(require('./npm/scripts/install').resolveDevflow())"
            environment = {**os.environ, "PIPX_BIN_DIR": str(bin_dir)}
            result = subprocess.run(
                [shutil.which("node") or "node", "-e", script],
                cwd=ROOT,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )

        self.assertEqual(executable.resolve(), Path(result.stdout.strip()).resolve())
        wrapper = (NPM / "bin" / "devflow.js").read_text(encoding="utf-8")
        self.assertIn("resolveDevflow()", wrapper)
        self.assertNotIn('spawnSync("devflow"', wrapper)
        self.assertNotIn("spawnSync('devflow'", wrapper)

    @unittest.skipUnless(shutil.which("node"), "node is required to verify the npm runtime")
    def test_npm_manual_install_forwards_component_controls_request(self) -> None:
        # 只需拦截安装入口，验证参数不丢失，不执行 pipx、打包或 Skill 写入。
        script = (
            "const activated=[]; const installer=require('./npm/scripts/install');"
            "installer.install=(options)=>activated.push(options);"
            "process.argv=['node','devflow.js','install','--component-controls'];"
            "require('./npm/bin/devflow.js');"
        )
        result = subprocess.run(
            [shutil.which("node") or "node", "-e", script], cwd=ROOT,
            env={**os.environ, "DEVFLOW_COMPONENT_CONTROLS": "0"}, check=True, capture_output=True, text=True,
        )
        self.assertEqual("", result.stderr)
        checked = (
            "const {componentControlsRequested:request}=require('./npm/scripts/install');"
            "const cases=[[['install','--component-controls'],{},true],[['install'],{DEVFLOW_COMPONENT_CONTROLS:'1'},true],"
            "[['install'],{},false], [['install'],{DEVFLOW_COMPONENT_CONTROLS:'0'},false]];"
            "if(!cases.every(([args,env,want])=>request(args,env)===want))process.exit(1);"
        )
        subprocess.run([shutil.which("node") or "node", "-e", checked], cwd=ROOT, check=True, capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
