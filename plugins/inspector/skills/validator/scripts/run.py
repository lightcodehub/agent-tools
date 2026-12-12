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
STDLIB = {"change_review.py", "contract_review.py", "read_section.py"}
MARKDOWN = {"audit_design.py", "report_evidence.py", "table_headers.py"}
REGISTRATION = {"register_skills.py", "scan_skills.py"}
USAGE = "usage: run [--no-install] (--ensure | SCRIPT.py [ARGS...])"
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


def cached(pointer, pins):
    try:
        info = json.loads(pointer.read_text(encoding="utf-8"))
        name = info["directory"]
        if not re.fullmatch(r"env-[a-z0-9_]+", name) or info["backend"] not in ("uv", "venv"):
            return None
        folder = pointer.parent / name
        if folder.is_symlink() or not (folder / "pyvenv.cfg").is_file():
            return None
        python = executable(folder)
        if healthy(python, pins, folder):
            return str(python), info["backend"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


@contextlib.contextmanager
def setup_lock(path):
    # The OS releases the lock on process exit, including interrupted installations.
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not handle.tell():
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            until = time.monotonic() + 300
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= until:
                        raise TimeoutError("runtime initialization lock timed out")
                    time.sleep(0.2)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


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


def provision(pointer, pins):
    raw = os.environ.get("AGENT_TOOLS_WHEELHOUSE")
    wheels = Path(raw).expanduser() if raw else None
    if wheels and (not wheels.is_absolute() or not wheels.is_dir()):
        raise ValueError("AGENT_TOOLS_WHEELHOUSE must point to an absolute wheel directory")
    uv = shutil.which("uv")
    for backend in (["uv", "venv"] if uv else ["venv"]):
        # Create at the final absolute location: venv executables are not relocatable.
        folder = Path(tempfile.mkdtemp(prefix="env-", dir=pointer.parent))
        tmp = folder.with_suffix(".json")
        try:
            python = install(folder, pins, uv if backend == "uv" else None, wheels)
            tmp.write_text(json.dumps(dict(directory=folder.name, backend=backend)), encoding="utf-8")
            os.replace(tmp, pointer)
            return python, backend
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            tmp.unlink(missing_ok=True)
            shutil.rmtree(folder, ignore_errors=True)
            if backend != "uv" or isinstance(error, PermissionError):
                raise
            print("agent-tools: uv failed; retrying with venv + pip", file=sys.stderr)


def managed(no_install):
    root = Path(os.environ.get("AGENT_TOOLS_RUNTIME_DIR") or
                Path.home() / ".local/share/agent-tools/runtime/python").expanduser()
    if not root.is_absolute():
        raise ValueError("AGENT_TOOLS_RUNTIME_DIR must be absolute")
    key, pins = requirements()
    pointer = root / (key + ".json")
    existing = cached(pointer, pins)
    if existing or no_install:
        return existing
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with setup_lock(root / (key + ".lock")):
        return cached(pointer, pins) or provision(pointer, pins)


def main(args):
    no_install = args[:1] == ["--no-install"]
    if no_install:
        args = args[1:]
    if not args or args[0] in ("--help", "-h"):
        print(USAGE, file=sys.stderr)
        return 0 if args else 2
    script, *tail = args
    ensure = script == "--ensure"
    tool = HERE / script
    if (ensure and tail) or (not ensure and (script not in STDLIB | MARKDOWN | REGISTRATION
                                             or not tool.is_file() or tool.is_symlink())):
        raise ValueError(USAGE)
    override = os.environ.get("AGENT_TOOLS_PYTHON")
    if override:
        if not Path(override).is_absolute():
            raise ValueError("AGENT_TOOLS_PYTHON must be absolute")
        python, backend = override, "external"
        if ensure and not healthy(python, {}):
            raise ValueError("AGENT_TOOLS_PYTHON cannot load the tool dependencies")
    elif script in STDLIB or any(arg in ("-h", "--help") for arg in tail):
        python, backend = sys.executable, "stdlib"
    else:
        selected = managed(no_install)
        if selected is None and ensure:
            raise ValueError("no healthy managed environment; --no-install forbids initialization")
        python, backend = selected or (sys.executable, "existing")
    if ensure:
        print(json.dumps(dict(python=python, backend=backend)))
        return 0
    # Ignore injection from PYTHONPATH and the user site, but allow imports
    # from the skill scripts directory. Preserve cwd and the tool's exit status.
    os.execvpe(str(python), [str(python), "-E", "-s", "-B", "-X", "utf8", str(tool), *tail], os.environ)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"agent-tools: {exc}. Check runtime permissions and connectivity, or set AGENT_TOOLS_PYTHON.",
              file=sys.stderr)
        sys.exit(2)
