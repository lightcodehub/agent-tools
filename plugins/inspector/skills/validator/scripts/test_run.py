#!/usr/bin/env python3
"""Record one explicitly selected test command and its actual instance results."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

from snapshot import file_sha, local, project, require_ignored, snapshot
from test_results import parse


# Run under the requested project Python. No sitecustomize, PYTHONPATH or generated files.
OBSERVER = r"""
import json, os, sys, unittest

stream = open(os.environ['TEST_ARTIFACTS'] + '/events.jsonl', 'x', encoding='utf-8')
count = 0

def observation(test, status):
    owner = getattr(test, 'test_case', test)
    module = sys.modules.get(type(owner).__module__)
    filename = getattr(module, '__file__', None)
    try:
        source = os.path.relpath(filename).replace(os.sep, '/') if filename else None
    except ValueError:
        source = None
    return dict(name=test.id(), status=status, source=source)

class Observed(unittest.TextTestResult):
    def startTest(self, test):
        self.children = False
        self.ancestors = {}
        super().startTest(test)

    def record(self, test, status):
        global count
        print(json.dumps(observation(test, status)), file=stream, flush=True)
        count += 1

    def addSubTest(self, test, subtest, err):
        self.children = True
        status = 'PASS' if not err else 'FAIL' if issubclass(err[0], test.failureException) else 'ERROR'
        # Nested CPython subtests retain their enclosing parameter dictionaries.
        # Use identity, never value equality or a heuristic on the displayed name.
        maps = getattr(getattr(subtest, 'params', None), 'maps', [])
        if err or not maps or id(maps[0]) not in self.ancestors:
            self.record(subtest, status)
        self.ancestors.update((id(m), m) for m in maps[1:])
        super().addSubTest(test, subtest, err)

    def addSuccess(self, test):
        if not self.children:
            self.record(test, 'PASS')
        super().addSuccess(test)

    def addFailure(self, test, err):
        self.record(test, 'FAIL')
        super().addFailure(test, err)

    def addError(self, test, err):
        self.record(test, 'ERROR')
        super().addError(test, err)

    def addSkip(self, test, reason):
        self.children = True
        self.record(test, 'SKIPPED')
        super().addSkip(test, reason)

    def addExpectedFailure(self, test, err):
        self.record(test, 'SKIPPED')
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        self.record(test, 'FAIL')
        super().addUnexpectedSuccess(test)

class Runner(unittest.TextTestRunner):
    resultclass = Observed

    def run(self, test):
        result = super().run(test)
        print(json.dumps(dict(done=count, stopped=result.shouldStop, python=sys.version.split()[0],
                              executable=sys.executable)), file=stream)
        stream.close()
        return result

sys.argv[0] = os.path.basename(sys.executable) + " -m unittest"
unittest.main(module=None, testRunner=Runner)
"""


def prepare(argv, artifacts, data, junit):
    name = Path(argv[0]).stem if argv[0].endswith(".exe") else Path(argv[0]).name
    idx = 1
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", name):
        while idx < len(argv) and re.fullmatch(r"-[BEIsSu]+", argv[idx]):
            idx += 1
        # -B disables writes, but stale timestamp-based bytecode can still be read.
        # -I and -E also ignore the environment override used for pytest entry points.
        if any("E" in arg or "I" in arg for arg in argv[1:idx]):
            flags = ["-B", "-X", "pycache_prefix=" + str(artifacts / "pycache")]
            argv = [*argv[:idx], *flags, *argv[idx:]]
            idx += len(flags)
        if argv[idx:idx+2] == ["-m", "unittest"]:
            return "unittest", [*argv[:idx], "-c", OBSERVER, *argv[idx+2:]], artifacts / "events.jsonl"
        if argv[idx:idx+2] == ["-m", "pytest"]:
            name, idx = "pytest", idx + 2
    if name in ("pytest", "py.test"):
        if any(arg.partition("=")[0] in ("--junitxml", "--junit-xml", "--basetemp") for arg in argv[idx:]):
            raise ValueError("omit pytest --junitxml and --basetemp, this runner sets both")
        flags = ["--junitxml=" + str(junit), "--basetemp=" + str(data / "pytest"),
                 "-o", "cache_dir=" + str(artifacts / "cache")]
        return "junit", [*argv[:idx], *flags, *argv[idx:]], junit
    if name == "go" and argv[1:2] == ["test"] and "-json" in argv[2:]:
        return "go", argv, artifacts / "go.log"
    if name == "flutter" and argv[1:2] == ["--no-version-check"]:
        idx += 1
    if name in ("dart", "flutter") and argv[idx:idx+1] == ["test"]:
        return "dart", argv, artifacts / "dart.log"
    if any("{junit}" in arg for arg in argv[1:]):
        return "junit", [argv[0], *(arg.replace("{junit}", str(junit)) for arg in argv[1:])], junit
    return "unknown", argv, artifacts / "unknown.log"


def signal_group(child, sig):
    """Only signal the private POSIX session created by execute()."""
    group = child.pid
    if group <= 1 or group == os.getpgrp():
        raise RuntimeError("unexpected test process group")
    if child.returncode is not None:
        # A reaped leader's PID must be absent while its descendants still own the group.
        try:
            os.getpgid(group)
        except ProcessLookupError:
            pass
        else:
            raise RuntimeError("test PID reused, refusing to signal another process")
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        return False
    return True


def stop_group(child):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not signal_group(child, sig):
            return True
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            child.poll()
            if not signal_group(child, 0):
                return True
            time.sleep(0.025)
    return False


def execute(argv, root, env, stream, timeout, stderr=subprocess.STDOUT):
    try:
        child = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                 stdout=stream, stderr=stderr, start_new_session=os.name == "posix")
    except OSError as exc:
        return None, f"not started: {exc}"
    reason = ""
    try:
        child.wait(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        reason = "timeout" if isinstance(exc, subprocess.TimeoutExpired) else "interrupted"
    if os.name == "posix":
        try:
            if reason or signal_group(child, 0):
                reason = reason or "test left running processes"
                if not stop_group(child):
                    reason += ", group cleanup unconfirmed"
        except PermissionError:
            # Some restricted hosts allow signalling only our direct child.
            # Reap it, but never claim to have verified cleanup of its descendants.
            reason = (reason or "test process group inaccessible") + ", group cleanup unconfirmed"
            if child.poll() is None:
                child.kill()
    elif reason:
        child.kill()
    return child.wait(), reason


def verdict(code, cases):
    statuses = {row["status"] for row in cases}
    if "ERROR" in statuses:
        return "ERROR", "test error"
    if "FAIL" in statuses:
        return "FAIL", "failed instance"
    if not cases:
        return "NOT_RUN", "no test instances"
    if code:
        return "ERROR", f"command exited {code}"
    if "SKIPPED" in statuses:
        return "SKIPPED", "not all instances passed"
    return "PASS", ""


def now():
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def run(args, argv):
    root = project(args.root)
    run_id = str(uuid.uuid4())
    folder = root / "build/tests/runs" / run_id
    artifacts, data = folder / "artifacts", folder / "data" / args.module
    receipt = artifacts / "receipt.json"
    framework, command, source = prepare(argv, artifacts, data, artifacts / "junit.xml")
    log = artifacts / (framework + ".log")
    for path in {receipt, log, source, data}:
        require_ignored(root, path)
    candidate = snapshot(root)
    folder.mkdir(mode=0o700, parents=True)
    artifacts.mkdir()
    data.mkdir(parents=True)
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPYCACHEPREFIX=str(artifacts / "pycache"),
               TEST_RUN_ID=run_id,
               TEST_DATA=str(data), TEST_ARTIFACTS=str(artifacts))
    environment = {key: env[key] for key in ("TZ", "LANG", "LC_ALL", "PYTHONDONTWRITEBYTECODE",
                                            "PYTHONPYCACHEPREFIX") if key in env}
    environment.update(platform=sys.platform, timezone=now()[-6:])
    with log.open("xb") as stream:
        started = now()
        if framework in ("go", "dart"):
            # Keep toolchain warnings out of the JSON event stream without losing diagnostics.
            warnings = artifacts / "stderr.log"
            require_ignored(root, warnings)
            with warnings.open("xb") as diagnostic:
                code, reason = execute(command, root, env, stream, args.timeout, diagnostic)
            environment["stderr_log"] = warnings.relative_to(root).as_posix()
        else:
            code, reason = execute(command, root, env, stream, args.timeout)
        ended = now()
    cases = []
    status = "NOT_RUN" if code is None else "ERROR"
    try:
        if not reason:
            cases = parse(framework, local(root, source), environment)
            status, reason = verdict(code, cases)
            if not local(root, log).stat().st_size:
                if framework == "junit":
                    log = source
                elif status == "PASS":
                    status, reason = "UNKNOWN", "empty test log"
    except (OSError, ValueError) as exc:
        status, reason = ("ERROR" if code else "UNKNOWN"), str(exc)
    try:
        if local(root, data).is_dir():
            shutil.rmtree(data)
            data.parent.rmdir()
        if snapshot(root) != candidate:
            status, reason = "ERROR", "candidate changed during test"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        status, reason = "ERROR", f"cleanup or snapshot failed: {exc}"
    require_ignored(root, receipt)
    result = dict(schema=1, run_id=run_id, role=args.role, phase=args.phase, module=args.module,
                  project_root=str(root), cwd=str(root), command=shlex.join(argv), argv=argv,
                  started_at=started, ended_at=ended, exit_code=code, environment=environment,
                  candidate=candidate, framework=framework, status=status, reason=reason,
                  counts=dict(Counter(row["status"] for row in cases)), cases=cases,
                  log=log.relative_to(root).as_posix(), log_sha256=file_sha(local(root, log)))
    if command != argv:
        result["executed_argv"] = ["<unittest observer>" if s == OBSERVER else s for s in command]
    if framework != "unknown" and local(root, source).is_file():
        result["events"] = source.relative_to(root).as_posix()
        result["events_sha256"] = result["log_sha256"] if source == log else file_sha(source)
    elif status == "PASS":
        raise ValueError("structured results missing after test run")
    if framework == "unittest":
        result["observer_sha256"] = hashlib.sha256(OBSERVER.encode()).hexdigest()
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    summary = {k: result[k] for k in ("run_id", "role", "phase", "module", "candidate", "framework",
                                      "status", "counts", "exit_code", "reason", "log")}
    print(json.dumps(dict(summary, receipt=receipt.relative_to(root).as_posix()), ensure_ascii=False))
    return 0 if status == "PASS" else 1


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, usage="%(prog)s [options] -- COMMAND [ARG ...]")
    parser.add_argument("--root", required=True)
    parser.add_argument("--role", required=True, choices=("developer", "validator"))
    parser.add_argument("--module", required=True)
    parser.add_argument("--phase", choices=("normal", "negative"), default="normal")
    parser.add_argument("--timeout", type=int, default=600, help="seconds")
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    if not argv[split+1:] or args.timeout <= 0 or not re.fullmatch(r"\w+(?:[.-]\w+)*", args.module):
        parser.error("need a module name, positive timeout and explicit -- COMMAND [ARG ...]")
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, signal.default_int_handler)
    return run(args, argv[split+1:])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"test_run: {exc}", file=sys.stderr)
        sys.exit(2)
