"""Compare explicit one-edit fault variants with the same tests in fresh project copies."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sys
import uuid
import xml.etree.ElementTree as ET

from delivery import check, digest
from snapshot import file_sha, git, local, project, require_ignored, snapshot
from test_results import events, parse
from test_run import OBSERVER, execute, now, prepare


# Extend the ordinary unittest observer without parsing traceback or console text.
# Keep the exception attached to the exact (possibly parameterized) test event.
DIAGNOSTICS = r"""
class Diagnostic(Observed):
    error = None

    def addSubTest(self, test, subtest, err):
        self.error = err
        super().addSubTest(test, subtest, err)

    def addFailure(self, test, err):
        self.error = err
        super().addFailure(test, err)

    def addError(self, test, err):
        self.error = err
        super().addError(test, err)

    def record(self, test, status):
        global count
        row = observation(test, status)
        if self.error and status in ('FAIL', 'ERROR'):
            cls, value, _ = self.error
            prefix = '' if cls.__module__ == 'builtins' else cls.__module__ + '.'
            row.update(exception=prefix + cls.__qualname__, message=str(value))
        self.error = None
        print(json.dumps(row), file=stream, flush=True)
        count += 1

Runner.resultclass = Diagnostic
"""
TRACE = OBSERVER.replace("unittest.main(", DIAGNOSTICS + "\nunittest.main(")
FIELDS = ("label", "path", "old", "new", "test", "signal", "exception")


def specification(item):
    if isinstance(item, list) and len(item) in (6, 7):
        item = dict(zip(FIELDS, item))
    check(isinstance(item, dict) and set(FIELDS[:-1]) <= item.keys() <= set(FIELDS),
          "expected label, path, old, new, test, signal and optional exception")
    item = dict(item, exception=item.get("exception", "AssertionError"))
    check(all(isinstance(v, str) and (v.strip() or k == "new") for k, v in item.items())
          and item["old"] != item["new"] and re.fullmatch(r"[\w.]+", item["exception"]),
          "need nonempty fields and a real text change")
    path = Path(item["path"])
    check(not path.is_absolute() and path.as_posix() == item["path"] and path.suffix
          and not any(p.startswith(".") or re.search(
              r"(?i)(?:^|[_.-])(?:tests?|specs?|__tests__|fixtures?|conftest|build|design-doc)(?:$|[_.-])"
              r"|(?:Tests?|Spec)\.", p) for p in path.parts), "need a production source path")
    return item


def inputs(root):
    names = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    files = {}
    for name in set(names.split(b"\0")) - {b""}:
        relative = os.fsdecode(name)
        if relative == "tests/test-report.md":
            continue
        source = local(root, relative)
        if source.exists():
            check(source.is_file() and source.relative_to(root).parts[0].lower() != "build",
                  "need a candidate without build inputs or links")
            files[relative] = file_sha(source)
    return files


def change(root, files, spec):
    path = spec["path"]
    check(path in files, "source is not a candidate input")
    raw = local(root, path).read_bytes()
    text = raw.decode("utf-8")
    old = spec["old"]
    check(not re.search(r"(?m)^\s*(?:class .*\bTestCase\b|(?:async )?def test_|@Test\b|"
                        r"(?:it|test|describe)\s*\()", text), "test source cannot be mutated")
    check(text.find(old) >= 0 and text.find(old) == text.rfind(old), "need exactly one literal match")
    return text.replace(old, spec["new"], 1).encode("utf-8")


def command_for(argv, spec, folder, data):
    args = list(argv)
    if "{test}" in args:
        index = args.index("{test}")
        check(args.count("{test}") == 1 and index > 0 and args[index-1] == "-k"
              and re.fullmatch(r"[\w.]+", spec["test"]), "use -k {test} with a qualified method name")
        args[index] = spec["test"]
    framework, command, source = prepare(args, folder, data, folder / "junit.xml")
    check(framework in {"unittest", "junit"}, "need unittest or typed JUnit XML")
    check("{test}" not in argv or framework == "unittest", "-k {test} needs unittest")
    if framework == "unittest":
        command[command.index(OBSERVER)] = TRACE
    return args, framework, command, source


def attempt(root, folder, files, argv, spec, key, timeout, replacement=None):
    artifacts = local(root, folder / "artifacts" / key)
    data = local(root, folder / "data" / key)
    work = data / "project"
    log = artifacts / "test.log"
    args, framework, command, source = command_for(argv, spec, artifacts, data)
    artifacts.mkdir()
    data.mkdir()
    try:
        for name in files:
            dst = work / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(local(root, name), dst)
        expected = files.copy()
        if replacement is not None:
            target = work / spec["path"]
            target.write_bytes(replacement)
            expected[spec["path"]] = digest(replacement)

        def intact():
            return all(file_sha(local(work, name)) == value for name, value in expected.items())

        check(intact(), "copy differs from selected candidate")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "PYTHONPATH", "PYTHONHOME"))}
        env.update(TEST_RUN_ID=folder.name, TEST_DATA=str(data), TEST_ARTIFACTS=str(artifacts),
                   GIT_CEILING_DIRECTORIES=str(data), PWD=str(work), TMPDIR=str(data),
                   PYTHONDONTWRITEBYTECODE="1", PYTHONPYCACHEPREFIX=str(data / "pycache"))
        with log.open("xb") as stream:
            code, reason = execute(command, work, env, stream, timeout)
        if not reason and not intact():
            reason = "test changed copied inputs"
        result = dict(argv=args, framework=framework, exit_code=code, reason=reason,
                      log=log.relative_to(root).as_posix(), log_sha256=file_sha(local(root, log)),
                      events=source.relative_to(root).as_posix(),
                      events_sha256=file_sha(local(root, source)) if source.is_file() else None)
        return result
    finally:
        shutil.rmtree(local(root, data))


def legacy_source(argv, name):
    """Recover a conventional unittest path only for receipts predating source observations."""
    parts = name.split(" ", 1)[0].split(".")[:-2]
    check(parts and all(p.isidentifier() for p in parts), "cannot resolve legacy unittest source")
    base = Path()
    if "discover" in argv:
        args = argv[argv.index("discover")+1:]
        start = args[0] if args and not args[0].startswith("-") else "."
        top = None
        for i, arg in enumerate(args):
            flag, sep, value = arg.partition("=")
            if flag not in ("-s", "--start-directory", "-t", "--top-level-directory"):
                continue
            if not sep:
                check(i+1 < len(args), "missing unittest discovery path")
                value = args[i+1]
            if flag in ("-t", "--top-level-directory"):
                top = value
            else:
                start = value
        base = Path(top or start)
    return base.joinpath(*parts).with_suffix(".py")


def check_owner(path, module, suite=None):
    parts = path.parts
    if len(parts) >= 3 and parts[0] == "tests" and parts[2] in ("unit", "integration"):
        check(parts[1] == module, f"test source belongs to {parts[1]}, not {module}: {path}")
        check(not suite or parts[2] == suite, f"expected {suite} test source, found {path}")


def test_origin(root, module, record, name, node, cwd, suite=None):
    """Bind the actual test, not the production file, to its owner and suite."""
    if record["framework"] == "unittest":
        value = node["source"] if "source" in node else legacy_source(record["argv"], name)
        check(value, f"unknown unittest source: {name}")
    else:
        value = node.get("file")
        if not value:
            # Many JUnit emitters have no file attribute. Never match two different
            # commands by test name alone in that case.
            for arg in record["argv"]:
                check_owner(Path(arg.partition("::")[0].partition("=")[-1]), module, suite)
            return tuple(record["argv"])
    path = Path(value)
    if path.is_absolute():
        path = path.relative_to(cwd)
    check_owner(path, module, suite)
    check(local(root, path).is_file(), f"unresolved test source: {path}")
    return path.as_posix()


def check_targets(root, proofs, normal, *, integration=None):
    """Map each verified fault log to the normal runs of that exact test and source."""
    if not proofs and integration is None:
        return {}
    candidate = snapshot(root)
    required = {(proof["module"], row["framework"], row["test"]) for proof in proofs for row in proof["results"]}
    targets, matches = {}, {}
    for rec in normal:
        check(rec["candidate"] == candidate and rec["role"] == "validator" and rec["phase"] == "normal"
              and rec["status"] == "PASS", "need same-candidate passing validator runs")
        identity = rec["module"], rec["framework"]
        if rec["framework"] not in ("unittest", "junit"):
            continue
        suite = None if integration is None else ("integration" if rec["run_id"] in integration else "unit")
        source = local(root, rec["events"])
        expected = "events.jsonl" if rec["framework"] == "unittest" else "junit.xml"
        check(source.name == expected, "normal event source does not match test framework")
        check(file_sha(source) == rec["events_sha256"], "normal events changed")
        if rec["framework"] == "unittest":
            nodes = [item for item in events(source) if "name" in item]
        else:
            nodes = list(ET.parse(source).iter("testcase"))
        check(len(nodes) == len(rec["cases"]), "inconsistent normal events")
        for case, node in zip(rec["cases"], nodes):
            name = case["name"]
            origin = test_origin(root, rec["module"], rec, name, node, rec["cwd"], suite)
            if (*identity, name) in required:
                targets.setdefault((*identity, name, origin), []).append(rec["run_id"])
    for proof in proofs:
        check(proof["candidate"] == candidate, "stale negative candidate")
        folder = local(root, proof["receipt"]).parent.parent
        for i, row in enumerate(proof["results"]):
            source = local(root, row["events"])
            check(file_sha(source) == row["events_sha256"], "negative events changed")
            name = row["test"]
            if row["framework"] == "unittest":
                node = next((item for item in events(source) if item.get("name") == name), None)
            else:
                node = next((item for item in ET.parse(source).iter("testcase")
                             if ".".join(filter(None, (item.get("classname"), item.get("name")))) == name), None)
            check(node is not None, "missing negative target")
            origin = test_origin(root, proof["module"], row, name, node, folder/"data"/f"variant-{i}"/"project")
            key = proof["module"], row["framework"], name, origin
            check(key in targets,
                  f"negative target has no matching normal test source: {proof['module']} {name}")
            matches[row["log"]] = targets[key]
    return matches


def observed(root, folder, record, spec, argv, key, module):
    artifacts = folder / "artifacts" / key
    args, framework, _, source = command_for(argv, spec, artifacts, folder / "data" / key)
    check(record["argv"] == args and record["framework"] == framework and not record["reason"],
          record["reason"] or "different command")
    for field, path in [("log", artifacts / "test.log"), ("events", source)]:
        check(local(root, record[field]) == path and path.stat().st_size
              and file_sha(path) == record[field + "_sha256"], "missing or changed " + field)
    rows = parse(framework, source, {})
    states = {row["name"]: row["status"] for row in rows}
    check(len(states) == len(rows) and spec["test"] in states, "missing or duplicate test instance")
    if framework == "unittest":
        raw = list(events(source))
        check(raw[-1].get("stopped") is False and all(row.get("source") != spec["path"] for row in raw),
              "stopped early or mutation touches test source")
        target = next(row for row in raw if row.get("name") == spec["test"])
        origin = test_origin(root, module, record, spec["test"], target, folder/"data"/key/"project")
        return states, target.get("exception"), target.get("message"), origin
    tree = ET.parse(source)
    node = list(tree.iter("testcase"))[list(states).index(spec["test"])]
    failures = [child for child in node if child.tag in ("failure", "error")]
    check(len(failures) <= 1, "ambiguous JUnit failure")
    origin = test_origin(root, module, record, spec["test"], node, folder/"data"/key/"project")
    check(origin != spec["path"], "mutation touches test source")
    if failures:
        return states, failures[0].get("type"), failures[0].get("message"), origin
    return states, None, None, origin


def baseline(root, folder, record, spec, argv, key, module):
    states, _, _, origin = observed(root, folder, record, spec, argv, key, module)
    check(record["exit_code"] == 0 and set(states.values()) == {"PASS"}, "control was not all green")
    return states, origin


def detected(root, folder, record, spec, argv, key, control, module):
    expected, original = control
    statuses, error, message, origin = observed(root, folder, record, spec, argv, key, module)
    check(origin == original, "test source changed between control and variant")
    target = spec["test"]
    status = "FAIL" if spec["exception"].split(".")[-1] == "AssertionError" else "ERROR"
    check(record["exit_code"] == 1 and statuses == dict(expected, **{target: status}),
          "expected only target to fail, with unchanged test inventory and exit 1")
    check(error == spec["exception"] and isinstance(message, str) and spec["signal"] in message,
          "target exception or message differs")


def verify_negative(root, path, candidate=None):
    """Re-evaluate both arms from bound events before citing a detected fault."""
    root = project(root)
    path = local(root, path)
    require_ignored(root, path)
    item = json.loads(path.read_text(encoding="utf-8"))
    folder = path.parent.parent
    try:
        check(path == root / "build/tests/runs" / item["run_id"] / "artifacts/negative.json"
              and item["run_id"] == folder.name and item["receipt"] == path.relative_to(root).as_posix()
              and item["schema"] == 1 and item["phase"] == "negative" and item["role"] == "validator"
              and item["status"] == "DETECTED" and item["results"]
              and item["candidate"] == (candidate or snapshot(root)), "invalid or stale negative receipt")
        check(item["sha256"] == digest({k: v for k, v in item.items() if k != "sha256"}),
              "changed negative receipt")
        jobs = item.get("jobs", 1)
        check(type(jobs) is int and jobs in (1, 2), "invalid negative job count")
        files = inputs(root)
        for index, row in enumerate(item["results"]):
            spec = specification({key: row[key] for key in FIELDS})
            check(row["status"] == "DETECTED" and row["source_sha256"] == files[spec["path"]]
                  and row["variant_sha256"] == digest(change(root, files, spec)), "invalid variant")
            key = row["control"]
            check(re.fullmatch("control-[0-9]+", key), "bad control reference")
            check(jobs == 1 or row["framework"] == "unittest", "parallel verification requires unittest")
            original = baseline(root, folder, item["controls"][key], spec, item["argv"], key, item["module"])
            detected(root, folder, row, spec, item["argv"], f"variant-{index}", original, item["module"])
        return item
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError("invalid negative receipt") from exc


def select_targets(specs, mapping):
    """Reject typos and ambiguous case IDs before any control or variant executes."""
    names = {name for candidates in mapping.values() for name in candidates}
    for spec in specs:
        target = spec["test"]
        if target in names:
            continue
        if target in mapping and len(mapping[target]) == 1:
            spec["test"] = mapping[target][0]
            continue
        suggestions = mapping.get(target) or sorted(name for name in names if name.startswith(target))
        raise ValueError(f"{spec['label']}: expected exact module test name or unambiguous case ID, "
                         f"got {target!r}, candidates: {suggestions[:4]}. No tests started.")


def run(args, argv, batch, *, targets=None):
    root = project(args.root)
    check(isinstance(batch, list) and batch, "need a nonempty JSON array on stdin")
    specs = [specification(entry) for entry in batch]
    if targets and args.session:
        select_targets(specs, targets(root, args.session, args.module))
    check(len({s["label"] for s in specs}) == len(specs), "duplicate label")
    check(argv and Path(argv[0]).stem.lower() not in {"sh", "bash", "zsh", "cmd", "powershell", "pwsh"}
          and all(not re.search(r"(?:^|=)(?:/|[A-Za-z]:)|(?:^|[/=])\.\.(?:/|$)|\\", a)
                  and a not in {"-c", "--eval", "--log-file", "--output"} for a in argv[1:]),
          "use an authorized test argv with project-relative inputs only")
    candidate = snapshot(root)
    files = inputs(root)
    folder = root / "build/tests/runs" / str(uuid.uuid4())
    receipt = folder / "artifacts/negative.json"
    data = folder / "data"
    groups, keys = {}, []
    for index, spec in enumerate(specs):
        change(root, files, spec)
        selected, framework, _, _ = command_for(argv, spec, receipt.parent, data)
        check(args.jobs == 1 or framework == "unittest", "--jobs 2 requires independent unittest copies")
        first = groups.setdefault(tuple(selected), index)
        keys.append(f"control-{first}")
    for path in (receipt, receipt.parent, data):
        require_ignored(root, path)
    folder.mkdir(mode=0o700, parents=True)
    receipt.parent.mkdir()
    data.mkdir()
    controls, results = {}, []
    started = now()

    def control(index):
        try:
            return attempt(root, folder, files, argv, specs[index], keys[index], args.timeout)
        except (OSError, ValueError) as exc:
            return dict(log=None, exit_code=None, reason=str(exc))

    def trial(index):
        spec, key = specs[index], keys[index]
        original = controls[key]
        row = dict(spec, status="INVALID", control=key, log=original["log"], exit_code=original["exit_code"],
                   source_sha256=files[spec["path"]])
        try:
            check(original["log"], original["reason"])
            control = baseline(root, folder, original, spec, argv, key, args.module)
            variant = change(root, files, spec)
            row["variant_sha256"] = digest(variant)
            key = f"variant-{index}"
            row.update(attempt(root, folder, files, argv, spec, key, args.timeout, variant))
            detected(root, folder, row, spec, argv, key, control, args.module)
            row["status"] = "DETECTED"
        except (OSError, ValueError) as exc:
            row["reason"] = str(exc)
        return row

    try:
        if args.jobs == 1:
            for index, key in enumerate(keys):
                if key not in controls:
                    controls[key] = control(index)
                results.append(trial(index))
        else:
            # Finish each distinct control once, then recheck it for every
            # requested target. Only the parent assembles ordered evidence.
            pool = ThreadPoolExecutor(max_workers=args.jobs)
            try:
                controls = dict(zip((keys[i] for i in groups.values()), pool.map(control, groups.values())))
                results = list(pool.map(trial, range(len(specs))))
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
    finally:
        shutil.rmtree(local(root, data))
    check(snapshot(root) == candidate, "candidate changed during negative verification")
    status = "DETECTED" if all(r["status"] == "DETECTED" for r in results) else "INVALID"
    item = dict(schema=1, role="validator", phase="negative", module=args.module, command=shlex.join(argv),
                argv=argv, jobs=args.jobs, started_at=started, ended_at=now(), candidate=candidate, run_id=folder.name,
                receipt=receipt.relative_to(root).as_posix(), status=status, results=results, controls=controls)
    item["sha256"] = digest(item)
    require_ignored(root, receipt)
    with receipt.open("x", encoding="utf-8") as stream:
        json.dump(item, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    summary = {k: item[k] for k in ("run_id", "candidate", "receipt", "status")}
    fields = ("label", "test", "exception", "signal", "status", "log", "reason")
    summary["results"] = [{k: row[k] for k in fields} for row in results]
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if status == "DETECTED" else 1


def main(argv=None, *, targets=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, usage="%(prog)s negative [options] -- COMMAND [ARG ...]")
    parser.add_argument("--root", required=True)
    parser.add_argument("--module", required=True)
    if targets:
        parser.add_argument("--session", help="check names or resolve case IDs from this session's handoff")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=1,
                        help="2 only for reviewed, independent unittest copies without shared external state")
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    if not argv[split+1:] or args.timeout <= 0 or not re.fullmatch(r"\w+(?:[.-]\w+)*", args.module):
        parser.error("need module, positive timeout and explicit -- COMMAND [ARG ...]")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    return run(args, argv[split+1:], json.load(sys.stdin), targets=targets)
