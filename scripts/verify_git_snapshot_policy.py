"""Verify every installable Skill declares the committed-source generation gate."""

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
POLICY_MARKERS = (
    ("Git source snapshot gate", "process-only temporary artifacts"),
    ("Git 已提交快照门禁", "仅供过程使用的临时工件"),
)


def missing_policy_files(skills: Path, names: list[str]) -> list[str]:
    missing = []
    for skill in sorted(names):
        for name in ("SKILL.md", "agents/openai.yaml"):
            path = skills / skill / name
            text = path.read_text(encoding="utf-8") if path.is_file() else ""
            if not any(all(marker in text for marker in markers) for markers in POLICY_MARKERS):
                missing.append((Path(skill) / name).as_posix())
    return missing


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("skills", nargs="*", help="names from the release registry")
    args = parser.parse_args()
    skills = ROOT / "skills"
    names = args.skills or [path.name for path in skills.iterdir() if path.is_dir() and not path.name.startswith("_")]
    missing = missing_policy_files(skills, names)
    if missing:
        raise SystemExit("missing committed Git snapshot gate: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
