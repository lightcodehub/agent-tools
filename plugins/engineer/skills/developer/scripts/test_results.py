"""Read only structured events from a single test process. Never infer results from prose."""
import json
from pathlib import Path
import re
import shlex
import xml.etree.ElementTree as ET


def check(ok, message="inconsistent or incomplete test events"):
    if not ok:
        raise ValueError(message)


def invocation(argv, artifacts, data, junit, *, observer="<unittest observer>"):
    """Derive the runner and argument vector without executing a command."""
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
            return "unittest", [*argv[:idx], "-c", observer, *argv[idx+2:]], artifacts / "events.jsonl"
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


def check_invocation(record, artifacts):
    """Use the original workspace path to compare expanded flags in a portable receipt."""
    argv = record.get("argv")
    check(isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)
          and argv[0] and record.get("command") == shlex.join(argv), "command differs from argv")
    module = record.get("module")
    cwd = record.get("cwd")
    check(isinstance(module, str) and re.fullmatch(r"\w+(?:[.-]\w+)*", module)
          and isinstance(cwd, str) and cwd and record.get("project_root") == cwd,
          "invalid module or unrelated working directory")
    # Never open the original path. The checkout may have been moved.
    folder = Path(cwd) / artifacts
    kind, actual, _ = invocation(argv, folder, folder.parent/"data"/module, folder/"junit.xml")
    check(record.get("framework") == kind and record.get("executed_argv", argv) == actual,
          "framework or executed arguments differ from command")
    log = record.get("log")
    check(log == (artifacts/(kind+".log")).as_posix() or
          (kind == "junit" and log == (artifacts/"junit.xml").as_posix()), "unexpected log source")
    check(isinstance(record.get("environment"), dict), "missing test environment")


def check_observations(record, path):
    observed = {}
    check(parse(record["framework"], path, observed) == record["cases"],
          "test receipt differs from observed events")
    if record["framework"] == "unittest":
        check(isinstance(observed["python"], str) and re.fullmatch(r"\d+\.\d+\.\d+[\w.+-]*", observed["python"]),
              "invalid observed Python version")
    for key in ("python", "executable", "runner"):
        check(record["environment"].get(key) == observed.get(key),
              f"test environment differs from observed {key}")
    check(type(record.get("exit_code")) is int and
          record.get("status") == verdict(record["exit_code"], record["cases"])[0],
          "receipt verdict differs from actual test status")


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


def case(name, status, **fields):
    check(isinstance(name, str) and name.strip() and status in {"PASS", "FAIL", "SKIPPED", "ERROR"})
    return dict(name=name, status=status, **fields)


def events(path, *, flutter=False):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                item = json.loads(line)
                # Flutter interleaves process metadata with Dart test events.
                if (flutter and isinstance(item, list) and item and
                        all(isinstance(e, dict) and e.get("event") == "test.startedProcess" for e in item)):
                    continue
                check(isinstance(item, dict))
                yield item


def unittest_results(path, environment):
    rows, finished = [], False
    for item in events(path):
        check(not finished)
        if "done" in item:
            check(item["done"] == len(rows))
            check(item.get("stopped") is False or any(row["status"] in ("FAIL", "ERROR") for row in rows),
                  "unittest stopped early")
            finished = True
            environment.update(python=item["python"], executable=item["executable"])
        else:
            rows.append(case(item["name"], item["status"]))
    check(finished, "unittest did not complete")
    return rows


def junit(path):
    # The reporter must create a new UTF-8 XML file in these artifacts.
    xml = path.read_text(encoding="utf-8")
    check("<!DOCTYPE" not in xml and "\x00" not in xml, "unsupported JUnit document")
    tree = ET.fromstring(xml)
    check(tree.tag in {"testsuites", "testsuite"})
    rows = []
    for node in tree.iter("testcase"):
        check(node.get("status", "run") in ("run", "passed", "success")
              and node.get("result", "completed") in ("completed", "passed", "success"),
              "unrecognized JUnit outcome")
        outcomes = set()
        for child in node:
            if child.tag in ("system-out", "system-err", "properties"):
                continue
            outcomes.add({"error": "ERROR", "failure": "FAIL", "skipped": "SKIPPED"}[child.tag])
        status = next((s for s in ("ERROR", "FAIL", "SKIPPED") if s in outcomes), "PASS")
        check(node.attrib["name"].strip())
        name = ".".join(filter(None, (node.get("classname"), node.attrib["name"])))
        rows.append(case(name, status))
    for suite in tree.iter():
        if suite.tag in ("testsuite", "testsuites"):
            check(all(c.tag in ("testsuite", "testcase", "properties", "system-out", "system-err")
                      for c in suite) and int(suite.get("disabled", "0")) == 0, "unsupported JUnit suite")
            for key, tag in (("tests", "testcase"), ("failures", "failure"),
                             ("errors", "error"), ("skipped", "skipped")):
                if key in suite.attrib:
                    check(int(suite.get(key)) == sum(1 for _ in suite.iter(tag)), "JUnit total mismatch")
    return rows


def go(path):
    active, packages, parents, rows = set(), set(), set(), []
    failed = False
    for item in events(path):
        action = item["Action"]
        if action in {"build-output", "output", "pause", "cont"}:
            if action == "output" and not item.get("Test"):
                check(not item.get("Output", "").rstrip().endswith("(cached)"),
                      "cached Go result, rerun with -count=1")
            continue
        if action == "build-fail":
            failed = True
            continue
        package, name = item["Package"], item.get("Test")
        if action == "start":
            check(package and package not in packages)
            packages.add(package)
            continue
        check(package in packages)
        key = package, name
        if action == "run":
            check(name and key not in active)
            active.add(key)
            if "/" in name:
                parents.add((package, name.rsplit("/", 1)[0]))
        elif name:
            active.remove(key)
            rows.append(case(name, {"pass": "PASS", "fail": "FAIL", "skip": "SKIPPED"}[action],
                             package=package))
        else:
            check(action in ("pass", "skip", "fail"))
            failed |= action == "fail"
            packages.remove(package)
    check(not active and not packages)
    check(not failed or any(row["status"] == "FAIL" for row in rows), "Go package failed")
    return [row for row in rows if row["status"] != "PASS" or (row["package"], row["name"]) not in parents]


def dart(path, environment, *, sources=None):
    names, results, errors = {}, {}, {}
    suites, owners = {}, {}
    started = finished = False
    for item in events(path, flutter=True):
        kind = item["type"]
        check(not finished)
        if not started:
            check(kind == "start")
            started = True
            environment["runner"] = item.get("runnerVersion")
        elif kind == "suite" and sources is not None:
            suite = item.get("suite")
            check(isinstance(suite, dict) and isinstance(suite.get("id"), int)
                  and suite["id"] not in suites and isinstance(suite.get("path"), (str, type(None))),
                  "invalid or duplicate Dart suite")
            suites[suite["id"]] = suite.get("path")
        elif kind == "testStart":
            test = item["test"]
            check(test["id"] not in names)
            names[test["id"]] = test["name"]
            if sources is not None:
                check(isinstance(test.get("suiteID"), (int, type(None))), "invalid Dart suite reference")
                owners[test["id"]] = test.get("suiteID")
        elif kind == "error":
            errors[item["testID"]] = "FAIL" if item["isFailure"] else "ERROR"
        elif kind == "testDone":
            key = item["testID"]
            check(key in names and key not in results)
            status = {"success": "PASS", "failure": "FAIL", "error": "ERROR"}[item["result"]]
            check(type(item["hidden"]) is bool and type(item["skipped"]) is bool)
            if item["skipped"] and status == "PASS":
                status = "SKIPPED"
            results[key] = None if item["hidden"] and status == "PASS" else status
        elif kind == "done":
            finished = True
            check(item["success"] is True or errors or any(s in ("ERROR", "FAIL") for s in results.values()))
        else:
            check(kind in ("allSuites", "suite", "debug", "group", "print"))
    check(finished and results.keys() == names.keys() and errors.keys() <= names.keys())
    results.update(errors)  # Late errors may occur even after a hidden successful testDone.
    if sources is not None:
        # Keep source paths out of the portable receipt. Reconstruct in the same
        # order as visible cases, including late errors and hidden successes.
        sources.extend(suites.get(owners[key]) for key, status in results.items() if status)
    return [case(names[key], status) for key, status in results.items() if status]


def parse(framework, path, environment):
    try:
        check(path.is_file() and not path.is_symlink(), "missing test events")
        if framework == "unittest":
            return unittest_results(path, environment)
        if framework == "junit":
            return junit(path)
        if framework == "go":
            return go(path)
        if framework == "dart":
            return dart(path, environment)
        raise ValueError("no supported structured test results")
    except (KeyError, TypeError, AttributeError, ET.ParseError, RecursionError) as exc:
        raise ValueError("invalid or unsupported test events") from exc
