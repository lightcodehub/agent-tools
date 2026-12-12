"""Exercise plugin files from a Git candidate, never an installed host cache."""
import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SKILLS = {"designer": ["architect"], "engineer": ["developer", "discover-skills"], "inspector": ["validator"]}


def git(root, *args, data=b""):
    # Ignore alternate caller indexes, replacement objects and optional index refreshes.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_NO_LAZY_FETCH="1")
    result = subprocess.run(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", root, *args],
                            env=env, input=data, capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace"))
    return result.stdout


def listing(root, mode, ref):
    if mode == "commit":
        oid = git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
        return oid, git(root, "ls-tree", "-r", "-z", oid)
    if mode == "index":
        flags = ["diff", "--cached", "--raw", "-z", "--no-renames", "--no-ext-diff", "--no-textconv"]
        if git(root, *flags, "--ita-visible-in-index") != git(root, *flags, "--ita-invisible-in-index"):
            raise ValueError("intent-to-add would not be committed")
    return None, git(root, "ls-files", "--stage", "-z")


def export(root, destination, mode, ref=None):
    """Read raw blobs so smudge filters and unstaged files cannot fill candidate gaps."""
    commit, entries = listing(root, mode, ref)
    files = {}
    for entry in entries.split(b"\0")[:-1]:
        meta, name = entry.split(b"\t", 1)
        bits, middle, last = meta.split()
        if mode != "commit" and last != b"0":
            raise ValueError(f"unmerged path: {name!r}")
        files[name.decode()] = (bits, last if mode == "commit" else middle)
    untracked = []
    if mode == "worktree":
        untracked = git(root, "ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")[:-1]
        files.update(dict.fromkeys(untracked, (None, None)))
    else:
        data = b"".join(oid + b"\n" for _, oid in files.values())
        blobs = BytesIO(git(root, "cat-file", "--batch", data=data))
    hashes = {}
    for name, (bits, oid) in files.items():
        path = Path(name)
        if (path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or any(part.casefold() == ".git" for part in path.parts)):
            raise ValueError(f"unexpected candidate path: {name}")
        if mode == "worktree":
            source = root / path
            if source.resolve() != source or source.is_symlink():
                raise ValueError(f"linked worktree file: {name}")
            if not source.exists():
                continue
            if not source.is_file():
                raise ValueError(f"unexpected worktree entry: {name}")
            content = source.read_bytes()
            bits = b"100755" if source.stat().st_mode & 0o111 else b"100644"
        else:
            header = blobs.readline().split()
            if bits not in (b"100644", b"100755") or len(header) != 3 or header[:2] != [oid, b"blob"]:
                raise ValueError(f"expected regular Git blob: {name}")
            content = blobs.read(int(header[2]))
            if blobs.read(1) != b"\n":
                raise ValueError(f"truncated blob: {name}")
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as out:
            out.write(content)
        target.chmod(int(bits, 8) & 0o777)
        hashes[name] = [bits.decode(), hashlib.sha256(content).hexdigest()]
    digest = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    return dict(mode=mode, commit=commit, sha256=digest, files=len(hashes), untracked=untracked,
                preview=mode == "worktree")


def check(candidate, temp, output, wheels):
    project = temp / "sample project"
    docs = project / "design-doc"
    docs.mkdir(parents=True)
    text = "# Ledger\n\n## Rules\n\nEntries are immutable.\n"
    (docs / "index.md").write_text(text, encoding="utf-8")
    git(project, "init", "-q")
    git(project, "add", "design-doc")
    git(project, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    (project / "ledger.py").write_text("entries = ()\n")
    tools = temp / "tools"
    tools.mkdir()
    (tools / "python3").symlink_to(sys.executable)
    cache = temp / "runtime"
    env = dict(PATH=os.pathsep.join([str(tools), os.defpath]), HOME=str(temp), TMPDIR=str(temp),
               AGENT_TOOLS_RUNTIME_DIR=str(cache), PIP_NO_INDEX="1", UV_OFFLINE="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONUTF8="1")
    if wheels:
        env["AGENT_TOOLS_WHEELHOUSE"] = str(wheels)
    else:
        env["AGENT_TOOLS_PYTHON"] = sys.executable

    def run(label, *args, cwd=project):
        proc = subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, timeout=300)
        (output / (label + ".log")).write_text(proc.stdout + proc.stderr, encoding="utf-8")
        if proc.returncode:
            raise ValueError(f"{label} failed, see {label}.log\n{(proc.stderr or proc.stdout)[-800:]}")
        return proc.stdout

    run("shared", sys.executable, "-I", "-B", "scripts/sync-shared.py", "--check", cwd=candidate)
    probe = "import json,runpy;print(json.dumps(runpy.run_path('scripts/validate.py')['check_distribution']()))"
    versions = json.loads(run("versions", sys.executable, "-I", "-B", "-c", probe, cwd=candidate))
    if versions.keys() != SKILLS.keys():
        raise ValueError("unexpected plugin list")
    runtime = None
    tasks = []
    for host in ("codex", "claude"):
        for plugin, skills in SKILLS.items():
            installed = temp / host / plugin / versions[plugin]
            if not installed.resolve().is_relative_to((temp / host / plugin).resolve()):
                raise ValueError("invalid plugin version")
            shutil.copytree(candidate / "plugins" / plugin, installed)
            manifest = json.loads((installed / f".{host}-plugin/plugin.json").read_text(encoding="utf-8"))
            base = installed / manifest.get("skills", "skills")
            if base.resolve() != installed / "skills":
                raise ValueError(f"unexpected skills path: {base}")
            for skill in skills:
                if not (base / skill / "SKILL.md").is_file():
                    raise ValueError(f"missing installed skill {skill}")
                launcher = base / skill / "scripts/run"
                name = f"{host}-{skill}"
                options = [] if runtime is None else ["--no-install"]
                current = json.loads(run(name + "-ensure", "sh", launcher, *options, "--ensure"))
                if wheels and (current["backend"] == "external" or not Path(current["python"]).is_relative_to(cache)):
                    raise ValueError(f"{name}: bundled runtime was not used")
                if runtime and runtime != current:
                    raise ValueError(f"{name}: different runtime")
                runtime = current

                def task(*args):
                    return json.loads(run(name, "sh", launcher, "--no-install", *args))

                if skill == "architect":
                    result = task("audit_design.py", "--root", docs, "--all", "--view", "inventory")
                    valid = (result["snapshot"]["sha256"]["index.md"] == hashlib.sha256(text.encode()).hexdigest()
                             and result["documents"]["index.md"]["rendering"]["parser"])
                elif skill == "developer":
                    result = task("read_section.py", "index.md", "--root", docs)
                    valid = [s["heading"] for s in result["sections"]] == ["Ledger", "Rules"]
                elif skill == "discover-skills":
                    result = task("scan_skills.py", base)
                    valid = result["scan_complete"] and sorted(row["name"] for row in result["skills"]) == skills
                else:
                    result = task("change_review.py", "--root", project, "--base", "HEAD", "--worktree")
                    valid = [u["path"] for b in result["batches"] for u in b["units"]] == ["ledger.py"]
                if not valid:
                    raise ValueError(f"{name} produced unexpected evidence")
                tasks.append(name)
    versions_probe = ("import importlib.metadata as m,json,sys; print(json.dumps([sys.version.split()[0],"
                      "{p:m.version(p) for p in ('markdown-it-py', 'PyYAML', 'mdurl')}]))")
    version, packages = json.loads(run("runtime", runtime["python"], "-I", "-B", "-c", versions_probe))
    if version != sys.version.split()[0]:
        raise ValueError("runtime does not match the requested Python")
    if wheels:
        lock = json.loads(run("lock", "sh", launcher, "--status"))
        if lock["packages"] != packages:
            raise ValueError("runtime does not match the bundled lock")
    return dict(versions=versions, tasks=tasks, backend=runtime["backend"], python=version, packages=packages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--commit", help="commit or ref, e.g. HEAD")
    mode.add_argument("--index", action="store_true", help="staged snapshot only")
    mode.add_argument("--worktree", action="store_true", help="preview including non-ignored untracked files (default)")
    parser.add_argument("--wheelhouse", type=Path, help="install exact bundled lock offline instead of using this interpreter")
    args = parser.parse_args()
    selected = "index" if args.index else "commit" if args.commit is not None else "worktree"
    if selected == "worktree":
        print("Worktree preview includes non-ignored untracked files. Verify --index or --commit before release.")
    folder = ROOT / "build/validation"
    folder.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="release-", dir=folder))
    print(output, flush=True)
    report = dict(status="failed", mode=selected)
    try:
        with tempfile.TemporaryDirectory(prefix="release-") as directory:
            temp = Path(directory).resolve()
            candidate = temp / "candidate"
            snapshot = export(ROOT, candidate, selected, args.commit)
            report.update(snapshot)
            report.update(check(candidate, temp, output, args.wheelhouse.resolve() if args.wheelhouse else None))
            if export(ROOT, temp / "recheck", selected, args.commit) != snapshot:
                raise ValueError("candidate changed during testing, verify again")
            report["status"] = "passed"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        report["error"] = str(error)
    (output / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print({k: v if k != "untracked" else len(v) for k, v in report.items()})
    return int(report["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
