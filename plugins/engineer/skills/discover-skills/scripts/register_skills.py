#!/usr/bin/env python3
"""Scan a project and create missing relative skill links for selected agents.

The default cleans invalid discovery symlinks and registers missing entries.
Valid links and ordinary files/directories are never replaced. Requires
Python 3.9+ and PyYAML. Use --dry-run for a read-only preview.
"""

import argparse
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import sys

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from scan_skills import HOST_DIRS, Scanner, read_manifest, yaml


TARGETS = {"codex": (".agents", "skills"), "claude": (".claude", "skills")}


def contained(path, root):
    """Check containment using canonical paths, without string prefix tricks."""
    return path == root or root in path.parents


def resolve_destination(project, agent):
    """Follow existing components strictly, allowing only absent directories."""
    current = project
    for part in TARGETS[agent]:
        candidate = current / part
        try:
            candidate.lstat()
        except FileNotFoundError:
            current = candidate
            continue
        current = candidate.resolve(strict=True)
        if not stat.S_ISDIR(current.stat().st_mode):
            raise NotADirectoryError(str(current))
        if current == project or not contained(current, project):
            raise ValueError(f"Discovery path must be below the project root: {candidate} -> {current}")
    return current


def inside_global_skills(parent, host):
    """Check filesystem identity as well as spelling on case-insensitive volumes."""
    root = (host / "skills").resolve()
    if contained(parent, root):
        return True
    if len(root.parts) > len(parent.parts):
        return False
    candidate = Path(*parent.parts[:len(root.parts)])
    try:
        return candidate.samefile(root)
    except (FileNotFoundError, NotADirectoryError):
        # The skills directory may not exist yet. Check its physical parent
        # before allowing mkdir through an alias of the global config path.
        try:
            return candidate.name == root.name and candidate.parent.samefile(root.parent)
        except (FileNotFoundError, NotADirectoryError):
            return False


def destination_parent(project, agent, dry_run):
    """Authorize the physical destination before creating or cleaning it."""
    parent = resolve_destination(project, agent)
    home = Path.home()
    global_hosts = [home / name for name in HOST_DIRS]
    global_hosts.extend(Path(os.environ[var]).expanduser()
                        for var in ("CODEX_HOME", "CLAUDE_CONFIG_DIR") if os.environ.get(var))
    if any(inside_global_skills(parent, host) for host in global_hosts):
        raise ValueError(f"Refusing to modify a global discovery directory: {parent}")

    # An alias within the project is not itself proof of ownership. Allow
    # a shared skills directory only when both standard host paths select it.
    if parent != project.joinpath(*TARGETS[agent]):
        other = "claude" if agent == "codex" else "codex"
        if parent.name != "skills" or resolve_destination(project, other) != parent:
            raise ValueError(f"Unrecognized discovery directory alias: {parent}")
    if not dry_run:
        parent.mkdir(parents=True, exist_ok=True)
        if destination_parent(project, agent, dry_run=True) != parent:
            raise ValueError(f"Discovery directory changed during registration: {parent}")
    return parent


def verify_entry(directory, skill):
    """Check both the selected directory and its actual readable manifest."""
    source = Path(skill["skill_dir"])
    manifest = Path(skill["skill_path"])
    if directory.resolve(strict=True) != source or manifest.parent != source:
        raise ValueError("Entry no longer resolves to the scanned source")
    if not stat.S_ISREG(manifest.stat().st_mode):
        raise ValueError("Source manifest is no longer a regular file")
    if sha256(read_manifest(directory, manifest)).hexdigest() != skill["manifest_sha256"]:
        raise ValueError("Source manifest changed after scanning")


def existing_status(destination, source):
    """Return unchanged for the same source, or a non-destructive conflict."""
    if not os.path.lexists(destination):
        return None
    try:
        if destination.resolve(strict=True) == source:
            return "unchanged", "Entry already resolves to this source"
    except (OSError, RuntimeError):
        return "conflict", "Existing entry is broken or cyclic; it was not replaced"
    return "conflict", "Existing file, directory or link belongs to a different source"


def invalid_link_reason(link):
    """Identify stale skill links; access errors are not proof of invalidity."""
    try:
        target = link.resolve(strict=True)
        if not stat.S_ISDIR(target.stat().st_mode):
            return "Target is not a skill directory"
        manifests = [p for p in target.iterdir() if p.name.lower() == "skill.md"]
        if not manifests:
            return "Target directory has no SKILL.md"
        if len(manifests) == 1:
            manifest = manifests[0].resolve(strict=True)
            if not stat.S_ISREG(manifest.stat().st_mode):
                return "Target SKILL.md is not a regular file"
    except (FileNotFoundError, NotADirectoryError):
        return "Target or SKILL.md no longer exists"
    except RuntimeError:
        return "Symlink loop"
    except OSError as error:
        if error.errno == errno.ELOOP:
            return "Symlink loop"
        raise
    return None


def cleanup_links(project, agents, dry_run=False):
    """Unlink only invalid direct symlink entries in selected project roots."""
    actions, blocked, planned = [], set(), set()
    seen = set()
    for agent in agents:
        logical = project.joinpath(*TARGETS[agent])
        try:
            parent = destination_parent(project, agent, dry_run=True)
            if not parent.exists() or parent in seen:
                continue
            seen.add(parent)
            entries = sorted(parent.iterdir())
        except (OSError, RuntimeError, ValueError) as error:
            actions.append({"agent": agent, "entry": str(logical), "status": "error", "reason": str(error)})
            blocked.add(agent)
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                before = entry.lstat()
                if not stat.S_ISLNK(before.st_mode):
                    continue
                target = os.readlink(entry)
                reason = invalid_link_reason(entry)
                if not reason:
                    continue
                action = {"name": entry.name, "agent": agent, "entry": str(logical / entry.name),
                          "real_entry": str(entry), "old_target": target, "reason": reason}
                if dry_run:
                    planned.add(str(entry))
                    action["status"] = "would_remove"
                else:
                    # Recheck identity and validity immediately before unlink.
                    now = entry.lstat()
                    if (not stat.S_ISLNK(now.st_mode) or
                            (now.st_dev, now.st_ino) != (before.st_dev, before.st_ino) or
                            os.readlink(entry) != target or not invalid_link_reason(entry) or
                            destination_parent(project, agent, dry_run=True) != parent):
                        action.update(status="skipped", reason="Entry changed during cleanup; left untouched")
                    else:
                        entry.unlink()
                        action["status"] = "removed"
                actions.append(action)
            except FileNotFoundError:
                # A concurrently removed entry needs no cleanup from us.
                continue
            except (OSError, RuntimeError, ValueError) as error:
                actions.append({"name": entry.name, "agent": agent, "entry": str(logical / entry.name),
                                "status": "error", "reason": str(error)})
    return actions, blocked, planned


def register(report, project_root, agents, dry_run=False, planned_removals=()):
    """Register valid unique sources; preserve conflicts and unrelated entries."""
    actions = []
    result = {"dry_run": dry_run, "agents": list(agents), "actions": actions}
    try:
        project = Path(project_root).expanduser().resolve(strict=True)
        if not project.is_dir():
            raise NotADirectoryError(str(project))
        if project == Path(project.anchor) or project == Path.home().resolve():
            raise ValueError("Choose a project directory, not the filesystem root or home directory")
    except (OSError, RuntimeError, ValueError) as error:
        result.update(ok=False, error=str(error), counts={})
        return result

    roots = [Path(root) for root in report["scanned_roots"]]
    groups = {}
    for skill in report["skills"]:
        groups.setdefault(skill["name"], []).append(skill)

    projected_entries = {}
    for name, skills in sorted(groups.items()):
        for agent in agents:
            entry = project.joinpath(*TARGETS[agent], name)
            action = {"name": name, "agent": agent, "entry": str(entry)}
            actions.append(action)
            if agent == "claude" and name in {"synced", "anthropic-skills"}:
                action.update(status="conflict", reason="Name is reserved by Claude Code")
                continue
            try:
                # Existing entries are authoritative selections, even when
                # sources share a name or live outside the new-link scope.
                parent = destination_parent(project, agent, dry_run=True)
                destination = parent / name
                action["real_entry"] = str(destination)
                projected = dry_run and destination in projected_entries
                existing = projected_entries.get(destination) if projected else None
                if not projected and not (dry_run and str(destination) in planned_removals):
                    if os.path.lexists(destination):
                        existing = destination.resolve(strict=True)
                if existing is not None:
                    matching = next((s for s in skills if Path(s["skill_dir"]) == existing), None)
                    if matching:
                        verify_entry(existing if projected else destination, matching)
                        action.update(status="unchanged", source=str(existing),
                                      reason="Entry already resolves to this source" if not projected
                                      else "An earlier preview action provides this entry")
                        if projected:
                            action["projected"] = True
                    else:
                        action.update(status="conflict", reason="Existing entry belongs to a different source")
                    continue
                if len(skills) != 1:
                    action.update(status="conflict", reason="Multiple source skills share this name",
                                  sources=[s["skill_path"] for s in skills])
                    continue
                skill = skills[0]
                source = Path(skill["skill_dir"])
                action["source"] = str(source)
                if not any(contained(source, root) and contained(Path(skill["skill_path"]), root) for root in roots):
                    action.update(status="skipped", reason="New registration requires the source in explicit scan roots; use --library-root")
                    continue
                # Verify the source still exists before creating any target.
                verify_entry(source, skill)
                relative = os.path.relpath(source, parent)
                action["relative_target"] = relative
                if dry_run:
                    action["status"] = "would_create"
                    projected_entries[destination] = source
                    continue
                if destination_parent(project, agent, dry_run=False) != parent:
                    raise ValueError("Discovery directory changed after preview")
                try:
                    destination.symlink_to(relative, target_is_directory=True)
                except FileExistsError:
                    present = existing_status(destination, source)
                    if present:
                        if present[0] == "unchanged":
                            verify_entry(destination, skill)
                        action.update(status=present[0], reason=present[1])
                        continue
                    raise
                verify_entry(destination, skill)
                action["status"] = "created"
            except (OSError, RuntimeError, ValueError) as error:
                action.update(status="error", reason=str(error))

    counts = {}
    for action in actions:
        counts[action["status"]] = counts.get(action["status"], 0) + 1
    result.update(counts=counts, ok=report["scan_complete"] and not any(
        a["status"] in {"conflict", "error", "skipped"} for a in actions))
    return result


def synchronize(project_root, agents, library_roots=(), excludes=(), dry_run=False):
    """Complete a read-only scan before the first filesystem mutation."""
    try:
        project = Path(project_root).expanduser().resolve(strict=True)
        if not project.is_dir():
            raise NotADirectoryError(str(project))
        if project in {Path(project.anchor), Path.home().resolve()}:
            raise ValueError("Choose a project directory, not the filesystem root or home directory")
    except (OSError, RuntimeError, ValueError) as error:
        return {"ok": False, "error": str(error)}
    scanner = Scanner(excludes)
    for root in [project] + list(library_roots):
        scanner.scan_root(root)
    cleanup, blocked, planned = cleanup_links(project, agents, dry_run)
    if any(action["status"] == "removed" for action in cleanup):
        # Discard stale diagnostics and aliases only after confirmed removals.
        scanner = scanner.refreshed()
    report = scanner.result()
    registration = register(report, project, [a for a in agents if a not in blocked], dry_run, planned)
    registration["agents"] = list(agents)
    registration["actions"] = cleanup + registration["actions"]
    counts = {}
    for action in registration["actions"]:
        counts[action["status"]] = counts.get(action["status"], 0) + 1
    registration["counts"] = counts
    registration["ok"] = report["scan_complete"] and not any(
        a["status"] in {"conflict", "error", "skipped"} for a in registration["actions"])
    report.update(registration=registration, ok=registration["ok"])
    return report


def main(argv=None):
    """Emit scan and registration results as a single machine-readable report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_root", type=Path)
    parser.add_argument("--agent", required=True, choices=("codex", "claude", "both"))
    parser.add_argument("--library-root", action="append", default=[], type=Path)
    parser.add_argument("--exclude-dir", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true", help="Preview without creating or deleting directories or links")
    args = parser.parse_args(argv)
    if yaml is None:
        print(json.dumps({"ok": False, "error": "PyYAML is required; see scripts/requirements.txt"}))
        return 2
    agents = ["codex", "claude"] if args.agent == "both" else [args.agent]
    report = synchronize(args.project_root, agents, args.library_root, args.exclude_dir, args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
