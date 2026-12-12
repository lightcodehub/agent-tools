"""Portable candidate identity and verification for the local test/acceptance workflow."""
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from delivery import contract, digest


def git(root, *args, expected=(0,)):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=60,
                            env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
    if result.returncode not in expected:
        raise ValueError(result.stderr.decode(errors="replace").strip() or "Git check failed")
    return result.stdout


def project(root):
    root = Path(root).resolve(strict=True)
    if Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))).resolve() != root:
        raise ValueError("use the Git project root")
    return root


def local(root, path):
    path = root / path
    if path.resolve() != path or not path.is_relative_to(root) or path == root:
        raise ValueError(f"expected project path without links: {path}")
    return path


def require_ignored(root, path):
    root = project(root)
    path = local(root, path)
    name = path.relative_to(root).as_posix()
    if not name.startswith("build/") or git(root, "--literal-pathspecs", "ls-files", "-z", "--", name):
        raise ValueError(f"expected untracked output under build/: {name}")
    if not git(root, "check-ignore", "--no-index", "--", name, expected=(0, 1)):
        raise ValueError(f"output must be ignored by Git: {name}")


def file_sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(root):
    """Hash actual bytes, including untracked inputs. Permissions are portable across fresh checkouts."""
    root = project(root)
    paths = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    if git(root, "ls-files", "-z", "--unmerged"):
        raise ValueError("resolve index conflicts before testing")
    files = []
    for name in sorted(set(paths.split(b"\0")) - {b""}):
        relative = os.fsdecode(name)
        if relative == "tests/test-report.md":
            continue
        path = root / relative
        if path.parent.resolve() != path.parent:
            raise ValueError(f"linked parent directory: {relative}")
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            # A link alone cannot identify the content of an external dependency.
            target = path.resolve(strict=True)
            if not target.is_relative_to(root) or not target.is_file():
                raise ValueError(f"unresolved input link: {relative}")
            value = digest([os.readlink(path), file_sha(target)])
        elif not stat.S_ISREG(mode):
            raise ValueError(f"non-file input needs separate verification: {relative}")
        elif len(path.relative_to(root).parts) == 3 and relative.startswith("design-doc/") and path.name == "index.md":
            value = digest(contract(path.read_text(encoding="utf-8")))
        else:
            value = file_sha(path)
        files.append((relative, bool(mode & stat.S_IXUSR), value))
    return digest(files)


def verify_receipt(root, path, *, role="developer", candidate=None, require_pass=True):
    """Only a normal attempt can be used as current delivery evidence."""
    return verify_run(root, path, role=role, candidate=candidate, phase="normal", require_pass=require_pass)


def verify_run(root, path, *, role, candidate, phase, require_pass):
    """Apply the same event, command and environment checks to current and historical receipts."""
    from test_results import check_invocation, check_observations
    root = project(root)
    path = local(root, path)
    require_ignored(root, path)
    item = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(item, dict) or item.get("schema") != 1:
        raise ValueError("unknown test receipt")
    run_id = path.parent.parent.name
    if (path != root/"build/tests/runs"/run_id/"artifacts/receipt.json"
            or item.get("run_id") != run_id or item.get("role") != role or item.get("phase") != phase):
        raise ValueError(f"need a {phase} test receipt from this role")
    if item.get("candidate") != (candidate or snapshot(root)):
        raise ValueError("candidate changed, rerun tests")
    cases = item.get("cases")
    check_invocation(item, path.parent.relative_to(root))
    if (not isinstance(cases, list)
            or any(not isinstance(case, dict) or not isinstance(case.get("name"), str)
                   or not case["name"] or not isinstance(case.get("status"), str) for case in cases)
            or item.get("counts") != dict(Counter(r["status"] for r in cases))
            or any(type(n) is not int for n in item["counts"].values())):
        raise ValueError("missing or inconsistent instance results")
    if require_pass or item.get("status") == "PASS":
        if (item.get("status") != "PASS" or type(item.get("exit_code")) is not int or item["exit_code"] != 0
                or not cases or item["counts"] != {"PASS": len(cases)}):
            raise ValueError("need this role's successful normal test receipt")
    try:
        start, end = (datetime.fromisoformat(item[key].replace("Z", "+00:00")) for key in ("started_at", "ended_at"))
        if not start.tzinfo or not end.tzinfo or end < start:
            raise ValueError
    except (ValueError, AttributeError, KeyError, TypeError) as exc:
        raise ValueError("invalid receipt timestamps") from exc
    if not isinstance(item.get("log"), str):
        raise ValueError("missing test log")
    log = local(root, item["log"])
    if (log.parent != path.parent or not log.is_file() or (require_pass and not log.stat().st_size)
            or item.get("log_sha256") != file_sha(log)):
        raise ValueError("missing or changed test log")
    require_ignored(root, log)
    if cases or "events" in item:
        if not isinstance(item.get("events"), str):
            raise ValueError("missing observed test events")
        events = local(root, item["events"])
        if (events.parent != path.parent or not events.is_file()
                or file_sha(events) != item.get("events_sha256")):
            raise ValueError("missing or stale test events")
        require_ignored(root, events)
        expected_files = {"unittest": "events.jsonl", "junit": "junit.xml", "go": "go.log", "dart": "dart.log"}
        if (events.name != expected_files.get(item.get("framework"))
                or item["events"] != events.relative_to(root).as_posix()):
            raise ValueError("unexpected event source")
        if cases:
            check_observations(item, events)
    if not cases and item.get("status") not in {"UNKNOWN", "ERROR", "NOT_RUN"}:
        raise ValueError("no evidence for claimed test status")
    return item
