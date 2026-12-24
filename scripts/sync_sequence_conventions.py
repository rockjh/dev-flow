"""Build-time synchronization of the sequence Skill's shared diagram contract."""
from __future__ import annotations

import argparse
import re
from pathlib import Path


OWNER = "sequence-diagram-generator"
REFERENCE = "references/diagram-conventions.md"
SCRIPT = "scripts/verify-layout.mjs"
GENERATED = (
    "<!-- Generated from the sequence-diagram-generator Skill by "
    "scripts/sync_sequence_conventions.py; do not edit. -->\n\n"
).encode("utf-8")
SCRIPT_GENERATED = (
    "// Generated from the sequence-diagram-generator Skill by "
    "scripts/sync_sequence_conventions.py; do not edit.\n\n"
).encode("utf-8")
SEQUENCE_USAGE = re.compile(r"sequenceDiagram|时序图|sequence[ -]diagrams?", re.IGNORECASE)


def sync_conventions(skills: Path, *, check: bool = False) -> list[str]:
    """Require local routing for every diagram consumer, then synchronize copies."""
    source = (skills / OWNER / REFERENCE).read_bytes()
    script = (skills / OWNER / SCRIPT).read_bytes()
    errors = []
    consumers = []
    # This scan is a release gate, never runtime Skill or prompt discovery.
    for entry in sorted(skills.glob("*/SKILL.md")):
        skill = entry.parent
        documents = [path for path in skill.rglob("*")
                     if path.is_file() and path.suffix in {".md", ".yaml"}
                     and path != skill / REFERENCE]
        contents = [path.read_text(encoding="utf-8") for path in documents]
        has_shared_assets = (skill / REFERENCE).is_file() or (skill / SCRIPT).is_file()
        if not has_shared_assets and not any(REFERENCE in content or SEQUENCE_USAGE.search(content) for content in contents):
            continue
        for route in (entry, skill / "agents/openai.yaml"):
            if not route.is_file():
                errors.append(f"{route}: sequence diagrams require local {REFERENCE} and {SCRIPT} routes")
                continue
            text = route.read_text(encoding="utf-8")
            if REFERENCE not in text or SCRIPT not in text:
                errors.append(f"{route}: sequence diagrams require local {REFERENCE} and {SCRIPT} routes")
        if skill.name != OWNER:
            consumers.append((skill / REFERENCE, skill / SCRIPT))
            if check:
                reference, inspector = skill / REFERENCE, skill / SCRIPT
                if not reference.is_file() or reference.read_bytes() != GENERATED + source:
                    errors.append(f"{reference}: shared sequence conventions are missing or stale")
                if not inspector.is_file() or inspector.read_bytes() != SCRIPT_GENERATED + script:
                    errors.append(f"{inspector}: shared layout inspector is missing or stale")
    if not errors and not check:
        for reference, inspector in consumers:
            reference.parent.mkdir(parents=True, exist_ok=True)
            reference.write_bytes(GENERATED + source)
            inspector.parent.mkdir(parents=True, exist_ok=True)
            inspector.write_bytes(SCRIPT_GENERATED + script)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without writing")
    args = parser.parse_args()
    errors = sync_conventions(Path(__file__).resolve().parents[1] / "skills", check=args.check)
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
