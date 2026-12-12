"""Verify the source and suite of observed test instances in both delivery roles."""
from pathlib import Path
import xml.etree.ElementTree as ET

from snapshot import file_sha, local
from test_results import check, dart, events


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
        return "UT" if parts[2] == "unit" else "IT"


def command_suite(record, suite=None):
    """A standard path in a runner command can disprove an otherwise ambiguous declaration."""
    found = set()
    for arg in record["argv"]:
        path = Path(arg.partition("::")[0].rpartition("=")[-1])
        if path.is_absolute():
            if not path.is_relative_to(record["cwd"]):
                continue
            path = path.relative_to(record["cwd"])
        tag = check_owner(path, record["module"], suite)
        if tag:
            found.add(tag)
    check(len(found) <= 1, "cannot attribute a mixed unit and integration invocation without source locations")
    return next(iter(found), None)


def native_origins(root, record, suite):
    """Prefer actual Go packages and Dart suite events over a broad test invocation."""
    cases = record["cases"]
    sources = []
    if record["framework"] == "go":
        for item in cases:
            parts = Path(item["package"]).parts
            # Go prefixes package paths with the module's import root.
            sources.append(Path(*parts[parts.index("tests"):]) if "tests" in parts else None)
    elif record["framework"] == "dart":
        log = local(root, record["events"])
        check(log.name == "dart.log" and file_sha(log) == record["events_sha256"], "Dart events changed")
        check(dart(log, {}, sources=sources) == cases, "inconsistent Dart events")
    else:
        raise ValueError("unsupported test framework")
    origins = []
    for item, source in zip(cases, sources):
        path = Path(source) if source else Path()
        if path.is_absolute() and path.is_relative_to(record["cwd"]):
            path = path.relative_to(record["cwd"])
        tag = check_owner(path, record["module"], suite) or command_suite(record, suite)
        origin = item.get("package") or (path.as_posix() if source else tuple(record["argv"]))
        origins.append((tag, origin))
    return origins


def test_origin(root, module, record, name, node, cwd, suite=None, *, allow_unknown=False):
    """Bind the actual test, not the production file, to its owner and suite."""
    if record["framework"] == "unittest":
        if "source" in node:
            value = node["source"]
        else:
            try:
                value = legacy_source(record["argv"], name)
            except ValueError:
                if not allow_unknown:
                    raise
                value = None
        if not value and allow_unknown:
            return tuple(record["argv"])
        check(value, f"unknown unittest source: {name}")
    else:
        value = node.get("file")
        if not value:
            # Many JUnit emitters have no file attribute. Never match two different
            # commands by test name alone in that case.
            # Pytest commonly records a dotted class path even without a file.
            owner = Path(*node.get("classname", "").split("."))
            if check_owner(owner, module, suite):
                if allow_unknown:
                    return owner.as_posix()
            else:
                command_suite(dict(record, module=module, cwd=cwd), suite)
            return tuple(record["argv"])
    path = Path(value)
    if path.is_absolute():
        path = path.relative_to(cwd)
    check_owner(path, module, suite)
    if allow_unknown and record["framework"] == "unittest" and "source" not in node and not (root/path).is_file():
        return tuple(record["argv"])
    check(local(root, path).is_file(), f"unresolved test source: {path}")
    return path.as_posix()


def case_origins(root, record, suite=None, *, allow_unknown=False):
    """Return one source per verified case, in event order. Do not trust a renamed receipt."""
    if not record["cases"]:
        return []
    framework = record["framework"]
    source = local(root, record["events"])
    expected = "events.jsonl" if framework == "unittest" else "junit.xml"
    check(source.name == expected, "normal event source does not match test framework")
    check(file_sha(source) == record["events_sha256"], "normal events changed")
    if framework == "unittest":
        nodes = [item for item in events(source) if "name" in item]
    else:
        nodes = list(ET.parse(source).iter("testcase"))
    check(len(nodes) == len(record["cases"]), "inconsistent normal events")
    return [test_origin(root, record["module"], record, item["name"], node, record["cwd"],
                        suite, allow_unknown=allow_unknown) for item, node in zip(record["cases"], nodes)]


def instance_origins(root, record, suite=None):
    """Return the observed suite and source of each instance, in event order."""
    if not record["cases"]:
        return []
    if record["framework"] in ("go", "dart"):
        return native_origins(root, record, suite)
    origins = case_origins(root, record, suite, allow_unknown=True)
    return [(check_owner(Path(origin), record["module"], suite) if isinstance(origin, str)
             else command_suite(record, suite), origin) for origin in origins]


def case_suites(root, record, suite=None):
    return [tag for tag, _ in instance_origins(root, record, suite)]


def index_instances(root, record, selected):
    """A name-only case map cannot distinguish two final attempts or two different shards."""
    origins = instance_origins(root, record)
    for item, (tag, origin) in zip(record["cases"], origins):
        key = (record["module"], item["name"])
        entries = selected.setdefault(key, {})
        if tag in entries or None in entries or (entries and tag is None):
            old = entries.get(tag) or entries.get(None) or next(iter(entries.values()))
            reason = ("use the final attempt only" if old == origin else
                      "distinct sources, qualify the test names or run with a common discovery root")
            raise ValueError(f"duplicate instance in {key[0]} ({tag or 'unknown suite'}): {key[1]}, "
                             f"{old} / {origin}. {reason}")
        entries[tag] = origin
