#!/usr/bin/env python3
"""Launch one bundled skill tool. No setup on import, no dependency on the checkout."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
STDLIB = {"test_run.py", "delivery.py", "review.py", "change_review.py", "contract_review.py", "read_section.py"}
MARKDOWN = {"verify.py", "acceptance.py", "report_draft.py", "preflight.py", "handoff.py", "audit_design.py", "document_gate.py", "report_evidence.py", "table_headers.py"}
REGISTRATION = {"register_skills.py", "scan_skills.py"}
USAGE = ("usage: run [--no-install] (--ensure | --status | --prune | SCRIPT.py [ARGS...])\n"
         "       run (--rebuild | --prune --apply)")
MARKER = ".agent-tools.json"
# Run the check using the actual interpreter, not the launcher's module search path.
PROBE = """
import importlib.metadata as metadata, json, sys
from pathlib import Path
pins, prefix = json.loads(sys.argv[1])
if sys.version_info < (3, 9) or (prefix and Path(sys.prefix).resolve() != Path(prefix).resolve()):
    sys.exit(1)
if any(metadata.version(package) != version for package, version in pins.items()):
    sys.exit(1)
import yaml
from markdown_it import MarkdownIt
if yaml.safe_load('x: true') != {'x': True} or not MarkdownIt().enable("table").parse("ok"):
    sys.exit(1)
"""


def requirements():
    raw = (HERE / "requirements.lock").read_bytes()
    legacy = sys.version_info < (3, 10)
    pins = {}
    for line in raw.decode("utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = re.fullmatch(r'([\w.-]+)==([\w.]+)(?: ; python_version (<|>=) "3.10")?', line)
        if not match:
            raise ValueError("invalid bundled requirements.lock")
        name, version, condition = match.groups()
        if not condition or legacy == (condition == "<"):
            if name in pins:
                raise ValueError("duplicate bundled requirement: " + name)
            pins[name] = version
    if not pins:
        raise ValueError("empty bundled requirements.lock")
    # Pinned dependencies, not the plugin name, host, or checkout, determine sharing.
    key = hashlib.sha256(b"agent-tools-v1\0" + raw + bytes([legacy])).hexdigest()
    return key, pins


def healthy(python, pins, prefix=None):
    args = json.dumps([pins, str(prefix) if prefix else None])
    try:
        result = subprocess.run([str(python), "-I", "-B", "-c", PROBE, args],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def executable(folder):
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def deployment(pointer):
    """Read the current and optional last known good environment, including v1 pointers."""
    try:
        if pointer.is_symlink():
            return []
        info = json.loads(pointer.read_text(encoding="utf-8"))
        records = []
        for item in ([info, info["previous"]] if "previous" in info else [info]):
            name, backend = item["directory"], item["backend"]
            if not re.fullmatch(r"env-[a-z0-9_]+", name) or backend not in ("uv", "venv"):
                return []
            records.append(dict(directory=name, backend=backend))
        return records
    except (OSError, ValueError, TypeError, KeyError):
        return []


def cached(root, records, pins):
    for record in records:
        folder = root / record["directory"]
        python = executable(folder)
        if (not folder.is_symlink() and (folder / "pyvenv.cfg").is_file()
                and healthy(python, pins, folder)):
            return str(python), record["backend"]
    return None


@contextlib.contextmanager
def lock(path, mode="setup"):
    """Serialize setup separately from use. Pruning never waits for readers."""
    if path.is_symlink():
        raise ValueError(f"invalid runtime lock: {path}")
    with path.open("a+b" if mode == "setup" else "rb") as handle:
        if os.name == "nt":
            import msvcrt
            # Independent one-byte leases. Pruning requires the entire range.
            handle.seek(os.getpid() % 65536 if mode == "use" else 0)
            until = time.monotonic() + 300
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 65536 if mode == "prune" else 1)
                    break
                except OSError:
                    if mode == "prune":
                        yield False
                        return
                    if time.monotonic() >= until:
                        raise TimeoutError("runtime initialization lock timed out")
                    time.sleep(0.2)
        else:
            import fcntl
            flags = {"use": fcntl.LOCK_SH, "setup": fcntl.LOCK_EX, "prune": fcntl.LOCK_EX | fcntl.LOCK_NB}
            try:
                fcntl.flock(handle, flags[mode])
            except BlockingIOError:
                yield False
                return
            if mode == "use":
                os.set_inheritable(handle.fileno(), True)  # Keep the lease across exec.
        yield True


def install(folder, pins, uv, wheels):
    # Never let a project, active virtualenv, or pip/uv target override the destination.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("UV_", "PIP_", "PYTHON", "VIRTUAL_ENV", "CONDA_"))}
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1",
               UV_CACHE_DIR=str(folder.parent / "cache"), PIP_CACHE_DIR=str(folder.parent / "cache"))
    flags = []
    if wheels:
        flags = ["--no-index", "--find-links", str(wheels)]
    elif any(os.environ.get(k) for k in ("PIP_NO_INDEX", "UV_NO_INDEX", "UV_OFFLINE")):
        raise ValueError("offline: supply AGENT_TOOLS_WHEELHOUSE or a ready AGENT_TOOLS_PYTHON")
    base = getattr(sys, "_base_executable", None) or sys.executable
    python = str(executable(folder))
    if uv:
        create = [uv, "venv", "--no-config", "--no-project", "--no-python-downloads",
                  "--python", base, str(folder)]
        packages = [uv, "pip", "install", "--no-config", "--python", python, "--only-binary", ":all:"]
    else:
        create = [base, "-I", "-B", "-m", "venv", str(folder)]
        packages = [python, "-I", "-B", "-m", "pip", "install", "--only-binary=:all:"]
    packages.extend(["--no-deps", *flags, *(f"{k}=={v}" for k, v in pins.items())])
    for cmd in (create, packages):
        subprocess.run(cmd, cwd=folder.parent, env=env, stdout=sys.stderr,
                       stdin=subprocess.DEVNULL, check=True, timeout=240)
    if not healthy(python, pins, folder):
        raise ValueError("new environment failed its import or version check")
    return python


def identity(folder):
    stat = folder.stat()
    return [stat.st_dev, stat.st_ino]


def provision(pointer, pins, previous):
    raw = os.environ.get("AGENT_TOOLS_WHEELHOUSE")
    wheels = Path(raw).expanduser() if raw else None
    if wheels and (not wheels.is_absolute() or not wheels.is_dir()):
        raise ValueError("AGENT_TOOLS_WHEELHOUSE must point to an absolute wheel directory")
    uv = shutil.which("uv")
    for backend in (["uv", "venv"] if uv else ["venv"]):
        # Create at the final absolute location: venv executables are not relocatable.
        folder = Path(tempfile.mkdtemp(prefix="env-", dir=pointer.parent))
        tmp = folder / ".pending"
        try:
            python = install(folder, pins, uv if backend == "uv" else None, wheels)
            current = dict(directory=folder.name, backend=backend)
            marker = dict(**current, key=pointer.stem, identity=identity(folder),
                          python_version=sys.version.split()[0], packages=pins)
            (folder / MARKER).write_text(json.dumps(marker), encoding="utf-8")
            if previous:
                current["previous"] = previous
            tmp.write_text(json.dumps(current), encoding="utf-8")
            os.replace(tmp, pointer)
            return python, backend
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            shutil.rmtree(folder, ignore_errors=True)
            if backend != "uv" or isinstance(error, PermissionError):
                raise
            print("agent-tools: uv failed; retrying with venv + pip", file=sys.stderr)


def runtime_root():
    root = Path(os.environ.get("AGENT_TOOLS_RUNTIME_DIR") or
                Path.home() / ".local/share/agent-tools/runtime/python").expanduser()
    if not root.is_absolute():
        raise ValueError("AGENT_TOOLS_RUNTIME_DIR must be absolute")
    return root.resolve()


def managed(no_install, rebuild, stack, held):
    root = runtime_root()
    key, pins = requirements()
    pointer = root / (key + ".json")
    lease = pointer.with_suffix(".use")
    # Older deployments have neither leases nor ownership markers. Never prune them.
    if not lease.exists():
        records = deployment(pointer)
        if not lease.exists() and not rebuild:
            existing = cached(root, records if no_install else records[:1], pins)
            if existing or no_install:
                return existing
        if not no_install:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            with contextlib.suppress(FileExistsError):
                lease.touch(exist_ok=False)
    # Acquire before reading the pointer; a concurrent rebuild may switch it.
    if lease not in held:
        stack.enter_context(lock(lease, "use"))
    if not rebuild:
        records = deployment(pointer)
        existing = cached(root, records if no_install else records[:1], pins)
        if existing or no_install:
            return existing
    with lock(pointer.with_suffix(".lock")):
        records = deployment(pointer)
        current = cached(root, records[:1], pins)
        if current and not rebuild:
            return current
        previous = current or cached(root, records[1:], pins)
        keep = records[0 if current else 1] if previous else None
        try:
            return provision(pointer, pins, keep)
        except (OSError, ValueError, subprocess.SubprocessError):
            if rebuild or not previous:
                raise
            print("agent-tools: repair failed; using the previous environment", file=sys.stderr)
            return previous


def owner(folder):
    """Only consider exact directories created and marked by this launcher."""
    marker = folder / MARKER
    try:
        if (folder.resolve() != folder or marker.is_symlink() or not marker.is_file()
                or not (folder / "pyvenv.cfg").is_file()):
            return None
        info = json.loads(marker.read_text(encoding="utf-8"))
        if (info["directory"] == folder.name and info["identity"] == identity(folder)
                and re.fullmatch(r"[a-f0-9]{64}", info["key"]) and info["backend"] in ("uv", "venv")
                and isinstance(info["packages"], dict) and isinstance(info["python_version"], str)):
            return info
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        pass
    return None


def inventory(apply, override):
    root = runtime_root()
    key, pins = requirements()
    rows = []
    protected = {}
    valid = True
    for pointer in root.glob("*.json"):
        if re.fullmatch(r"[a-f0-9]{64}", pointer.stem):
            records = deployment(pointer)
            if not records:
                valid = False
            for record, state in zip(records, ("current", "previous")):
                protected[record["directory"]] = dict(**record, state=state, key=pointer.stem)
    for folder in sorted(root.glob("env-*")):
        if (not re.fullmatch(r"env-[a-z0-9_]+", folder.name) or folder.is_symlink()
                or not folder.is_dir() or folder.resolve() != folder):
            continue
        info = owner(folder)
        active = protected.get(folder.name)
        if not (active or info):
            continue
        row = dict(info or active)
        row.pop("identity", None)
        row["state"] = active["state"] if active else "protected"
        row["bytes"] = sum(path.stat().st_size for path in folder.rglob("*")
                           if not path.is_symlink() and path.is_file())
        rows.append(row)
        lease = root / (row["key"] + ".use")
        if active or not valid or not lease.is_file() or lease.is_symlink():
            continue
        with lock(lease, "prune") as idle:
            if not idle:
                row["state"] = "busy"
                continue
            # Recheck under the exclusive lease; never act on the preview alone.
            records = deployment(lease.with_suffix(".json"))
            current = owner(root / records[0]["directory"]) if records else None
            if (not current or current["key"] != row["key"] or owner(folder) != info
                    or any(r["directory"] == folder.name for r in records)):
                continue
            row["state"] = "candidate"
            if apply:
                shutil.rmtree(folder)
                row["state"] = "removed"
    print(json.dumps(dict(root=str(root), key=key, packages=pins, external=override,
                          environments=rows, apply=apply, bytes=sum(r["bytes"] for r in rows),
                          reclaimable_bytes=sum(r["bytes"] for r in rows if r["state"] == "candidate"),
                          removed_bytes=sum(r["bytes"] for r in rows if r["state"] == "removed"))))


def main(args, stack):
    no_install = args[:1] == ["--no-install"]
    if no_install:
        args = args[1:]
    if not args or args[0] in ("--help", "-h"):
        print(USAGE, file=sys.stderr)
        return 0 if args else 2
    script, *tail = args
    override = os.environ.get("AGENT_TOOLS_PYTHON")
    if override and not Path(override).is_absolute():
        raise ValueError("AGENT_TOOLS_PYTHON must be absolute")
    # PATH and explicit overrides may themselves refer to a retired deployment.
    held = set()
    for python in (sys.executable, override):
        if python:
            folder = Path(python).parent.parent.resolve()
            info = owner(folder) if folder.name.startswith("env-") else None
            if info:
                lease = folder.parent / (info["key"] + ".use")
                if lease not in held and lease.is_file():
                    stack.enter_context(lock(lease, "use"))
                    held.add(lease)
    if script in ("--status", "--prune"):
        if tail and (script != "--prune" or tail != ["--apply"] or no_install or override):
            raise ValueError(USAGE)
        inventory(bool(tail), override)
        return 0
    rebuild = script == "--rebuild"
    ensure = script == "--ensure" or rebuild
    if rebuild and (no_install or override):
        raise ValueError("--rebuild requires managed installation")
    tool = HERE / script
    if (ensure and tail) or (not ensure and (script not in STDLIB | MARKDOWN | REGISTRATION
                                             or not tool.is_file() or tool.is_symlink())):
        raise ValueError(USAGE)
    if override:
        python, backend = override, "external"
        if ensure and not healthy(python, {}):
            raise ValueError("AGENT_TOOLS_PYTHON cannot load the tool dependencies")
    elif ((script in STDLIB and not (script == "review.py" and tail[:1] == ["report"])
           and not (script == "contract_review.py" and "--inventory" not in tail))
          or (script == "preflight.py" and "--plan" in tail)
          or any(arg in ("-h", "--help") for arg in tail)):
        python, backend = sys.executable, "stdlib"
    else:
        selected = managed(no_install, rebuild, stack, held)
        if selected is None and ensure:
            raise ValueError("no healthy managed environment; --no-install forbids initialization")
        python, backend = selected or (sys.executable, "existing")
    if ensure:
        print(json.dumps(dict(python=python, backend=backend)))
        return 0
    # Ignore injection from PYTHONPATH and the user site, but allow imports
    # from the skill scripts directory. Preserve cwd and the tool's exit status.
    command = [str(python), "-E", "-s", "-B", "-X", "utf8", str(tool), *tail]
    if os.name == "nt":
        return subprocess.run(command).returncode  # Hold the lease in the parent.
    os.execvpe(str(python), command, os.environ)


if __name__ == "__main__":
    try:
        with contextlib.ExitStack() as leases:
            sys.exit(main(sys.argv[1:], leases))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"agent-tools: {exc}. Check runtime permissions and connectivity, or set AGENT_TOOLS_PYTHON.",
              file=sys.stderr)
        sys.exit(2)
