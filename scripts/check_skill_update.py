"""只修改 Skill 时的快速验证：同步共享规范并运行 Skill/发布契约测试。"""

from __future__ import annotations

import runpy
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    sync = runpy.run_path(str(ROOT / "scripts/sync_sequence_conventions.py"))
    errors = sync["sync_conventions"](ROOT / "skills", check=False)
    if errors:
        print("\n".join(errors))
        return 1
    release = runpy.run_path(str(ROOT / "scripts/release.py"))
    verify = runpy.run_path(str(ROOT / "scripts/verify_git_snapshot_policy.py"))
    errors = verify["missing_policy_files"](ROOT / "skills", list(release["INSTALLABLE_SKILLS"]))
    if errors:
        print("missing committed Git snapshot gate: " + ", ".join(errors))
        return 1
    import pytest

    return pytest.main(["-q", str(ROOT / "src/test/test_skill_contract.py"),
                        str(ROOT / "src/test/test_release_contract.py")])


if __name__ == "__main__":
    raise SystemExit(main())
