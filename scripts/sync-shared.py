#!/usr/bin/env python3
"""Check or generate the self-contained skill copies of files under shared/."""
import argparse
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
ARCHITECT = "designer/skills/architect"
VALIDATOR = "inspector/skills/validator"
ROLES = (ARCHITECT, "engineer/skills/developer", VALIDATOR)
SKILLS = (*ROLES, "engineer/skills/discover-skills")
TARGETS = {
    "scripts/run": SKILLS,
    "scripts/run.py": SKILLS,
    "scripts/requirements.lock": SKILLS,
    "scripts/read_section.py": ROLES,
    "scripts/delivery.py": ROLES,
    "references/delivery.md": ROLES,
    "scripts/table_headers.py": (ARCHITECT, VALIDATOR),
    "references/coding-conventions.md": ROLES,
    "references/document-style.md": ROLES,
    "references/module-design.md": ROLES,
    "references/scoped-reading.md": ROLES,
    "references/test-management.md": ROLES,
}


def changes():
    for relative, skills in TARGETS.items():
        source = ROOT / "shared" / relative
        if source.resolve() != source or not source.is_file():
            raise ValueError(f"expected a regular source file: {source}")
        data = source.read_bytes()
        for skill in skills:
            target = ROOT / "plugins" / skill / relative
            if (target.resolve() != target or not target.parent.is_dir()
                    or (target.exists() and not target.is_file())):
                raise ValueError(f"invalid or linked destination: {target}")
            if not target.exists() or target.read_bytes() != data:
                yield source, target, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="report drift without writing (default)")
    mode.add_argument("--write", action="store_true", help="replace missing or stale copies")
    args = parser.parse_args()
    pending = list(changes())  # Check all source and destination paths before writing.
    for source, target, data in pending:
        print(f"{source.relative_to(ROOT)} -> {target.relative_to(ROOT)}")
        if args.write:
            out = NamedTemporaryFile(dir=target.parent, delete=False)
            temp = Path(out.name)
            try:
                with out:
                    out.write(data)
                temp.chmod(0o644)
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)
    if pending and not args.write:
        print("Update shared/ and run python3 -B scripts/sync-shared.py --write.", file=sys.stderr)
        return 1
    print(f"{len(TARGETS)} shared files, {sum(map(len, TARGETS.values()))} copies, "
          f"{len(pending)} updated")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"sync-shared: {exc}")
