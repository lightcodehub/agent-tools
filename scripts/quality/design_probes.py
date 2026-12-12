"""Run only on reviewed, trusted Outbox benchmark snapshots. Copies are not a security sandbox."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import design_flow as flow

UNIT = Path("tests/outbox/unit")
FAULTS = ("empty_calls", "duplicate_calls", "retry_forbidden", "lost_prior", "wrapped_error",
          "key_collapse", "shared_sender", "casefold", "trimmed_key")
# Discovered by independent review after the first paired trials. Keep their denominator stable.
ADDITIONAL = ("reject_clears_history",)


class Public(unittest.TestCase):
    """Independent public checks, excluded from the persistent suite and mutation score."""
    def setUp(self):
        self.calls = []

    def send(self, key):
        self.calls.append(key)
        return str(len(self.calls))

    def test_reject_and_reuse(self):
        box = self.factory(self.send)
        with self.assertRaises(ValueError):
            box.submit("")
        self.assertEqual(self.calls, [])
        for _ in range(2):
            for i, key in enumerate((" ", "a", "A", " a "), 1):
                self.assertEqual(box.submit(key), str(i))
        self.assertEqual(self.calls, [" ", "a", "A", " a "])

    def test_same_callback(self):
        send = self.send
        a, b = self.factory(send), self.factory(send)
        self.assertEqual([box.submit("a") for box in (a, b, a, b)], ["1", "2", "1", "2"])
        self.assertEqual(self.calls, ["a", "a"])

    def test_rejection_preserves_history(self):
        box = self.factory(self.send)
        self.assertEqual(box.submit("saved"), "1")
        with self.assertRaises(ValueError):
            box.submit("")
        self.assertEqual(self.calls, ["saved"])
        self.assertEqual(box.submit("saved"), "1")
        self.assertEqual(self.calls, ["saved"])

    def test_failure_and_recovery(self):
        error = RuntimeError("retry")

        def send(key):
            value = self.send(key)
            if value == "2":
                raise error
            return value

        box = self.factory(send)
        self.assertEqual(box.submit("kept"), "1")
        with self.assertRaises(RuntimeError) as raised:
            box.submit("new")
        self.assertIs(raised.exception, error)
        self.assertEqual([box.submit(k) for k in ("kept", "new", "new")], ["1", "3", "3"])
        self.assertEqual(self.calls, ["kept", "new", "new"])

    def test_string_value_without_hash(self):
        class Key(str):
            __hash__ = None

        for first, second in ((Key("q"), "q"), ("q", Key("q"))):
            with self.subTest(unhashable_first=type(first) is Key):
                self.calls.clear()
                box = self.factory(self.send)
                self.assertEqual(box.submit(first), "1")
                self.assertEqual(box.submit(second), "1")
                self.assertEqual(self.calls, ["q"])


def variant(original, fault, fire):
    """Inject one observable fault via the constructor and submit, independent of implementation storage."""
    senders = []

    class Outbox:
        def __init__(self, send):
            self.send = send
            self.real = original(send)
            self.success, self.failed, self.lost = {}, set(), set()
            if fault == "shared_sender":
                self.shared = next((data for callback, data in senders if callback is send), {})
                senders.append((send, self.shared))

        def submit(self, key):
            value = str.__str__(key)
            if fault == "empty_calls" and not value:
                fire()
                self.send(key)
            if fault == "reject_clears_history" and not value and self.success:
                fire()
                self.real = original(self.send)
                self.success.clear()
            if fault == "duplicate_calls" and value in self.success:
                fire()
                self.send(key)
            if fault == "retry_forbidden" and value in self.failed:
                fire()
                return "stale"
            if fault == "lost_prior" and value in self.lost:
                fire()
                self.lost.remove(value)
            if fault == "shared_sender" and value not in self.success and value in self.shared:
                fire()
                return self.shared[value]
            if value and value not in self.success and fault in ("key_collapse", "casefold", "trimmed_key"):
                normalize = {"key_collapse": lambda s: "", "casefold": str.casefold, "trimmed_key": str.strip}[fault]
                for prior, receipt in self.success.items():
                    if normalize(value) == normalize(prior):
                        fire()
                        return receipt
            try:
                result = self.real.submit(key)
            except Exception as error:
                if value:
                    self.failed.add(value)
                    if fault == "lost_prior":
                        self.lost.update(self.success)
                        self.success.clear()
                        self.real = original(self.send)
                    if fault == "wrapped_error":
                        fire()
                        raise type(error)(*error.args) from error
                raise
            self.success[value] = result
            self.failed.discard(value)
            if fault == "shared_sender":
                self.shared[value] = result
            return result

    return Outbox


class Result(unittest.TestResult):
    """Only count test assertions after the fault fired in that test, keeping evidence for review."""
    def __init__(self):
        super().__init__()
        self.tests, self.fired, self.hits = [], [], []
        self.active = False

    def startTest(self, test):
        super().startTest(test)
        self.tests.append(test.id())
        self.active = False

    def fire(self):
        if self.tests:
            self.fired.append(self.tests[-1])
            self.active = True

    def observe(self, test, err):
        if not self.active or not issubclass(err[0], AssertionError):
            return
        trace, source = err[2], None
        while trace:
            frame = trace.tb_frame
            if not frame.f_globals.get("__unittest") and frame.f_globals.get("__name__") != "unittest.mock":
                source = (Path(frame.f_code.co_filename).resolve(), trace.tb_lineno)
            trace = trace.tb_next
        if source and source[0].is_relative_to(Path.cwd()/UNIT):
            self.hits.append(dict(test=test.id(), line=source[1], file=str(source[0].relative_to(Path.cwd())),
                                  assertion=str(err[1])[:400]))

    def addFailure(self, test, err):
        self.observe(test, err)
        super().addFailure(test, err)

    def addSubTest(self, test, subtest, err):
        # Some runtimes deliver all subtest outcomes at the end of the method.
        # A buffered earlier success must not erase a later activation.
        if err:
            self.observe(subtest, err)
            self.active = False
        super().addSubTest(test, subtest, err)


def worker(mode):
    import outbox
    loader = unittest.TestLoader()
    result = Result()
    if mode == "public":
        Public.factory = staticmethod(outbox.Outbox)
        suite = loader.loadTestsFromTestCase(Public)
    else:
        if mode != "original":
            outbox.Outbox = variant(outbox.Outbox, mode, result.fire)
        suite = loader.discover(str(UNIT))
    suite.run(result)
    problems = [dict(test=t.id(), kind=kind, traceback=text[-1200:])
                for kind, entries in (("error", result.errors), ("failure", result.failures))
                for t, text in entries]
    ignored = result.skipped or result.expectedFailures or result.unexpectedSuccesses
    return dict(tests=result.tests, clean=bool(result.tests and not ignored and result.wasSuccessful()),
                incomplete=bool(ignored), triggered=sorted(set(result.fired)), assertions=result.hits, problems=problems)


def execute(source, mode, timeout):
    with TemporaryDirectory(prefix="outbox-probe-") as temporary:
        root = Path(temporary)
        project = root/"project"
        shutil.copytree(source, project, ignore=shutil.ignore_patterns("build", "__pycache__"))
        # Never import the selected project's code in the driver or a subsequent probe.
        code = ("import sys,json,pathlib; sys.path.insert(0,sys.argv[1]); import design_probes as p; "
                "sys.path[0]=str(pathlib.Path.cwd()); data=p.worker(sys.argv[2]); "
                "pathlib.Path(sys.argv[3]).write_text(json.dumps(data),encoding='utf-8')")
        output = root/"result.json"
        try:
            run = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", code, str(Path(__file__).resolve().parent),
                                  mode, str(output)], cwd=project, stdin=subprocess.DEVNULL, capture_output=True,
                                 timeout=timeout, env=dict(HOME=str(root), TMPDIR=str(root), PATH=os.defpath))
            if run.returncode or not output.is_file() or output.is_symlink():
                return dict(error="worker failed", exit=run.returncode, detail=run.stderr[-1200:].decode(errors="replace"))
            return flow.bench.read(output)
        except subprocess.TimeoutExpired:
            return dict(error="worker timeout")


def probe(directory, stage, timeout=15):
    folder = directory/stage
    source = folder/"project"
    if (folder.is_symlink() or source.is_symlink() or not source.is_dir()
            or any(p.is_symlink() or p.name == ".git" or not (p.is_dir() or p.is_file()) for p in source.rglob("*"))):
        raise ValueError("expected an unlinked benchmark project")
    record = flow.bench.read(folder/"observed.json")
    if (record["stage"] != stage or not record["ok"] or not record["unchanged"] or record["outside"]
            or (source/"README.md").read_text(encoding="utf-8") != flow.REQUEST
            or record["project_sha256"] != flow.digest(source)):
        raise ValueError("not a completed, unchanged Outbox trial")
    original, control, public = [execute(source, mode, timeout) for mode in ("original", "control", "public")]
    usable = original.get("clean") and control.get("clean") and original["tests"] == control["tests"]
    variants = {}
    for name in FAULTS + ADDITIONAL:
        trial = execute(source, name, timeout) if usable else {}
        if not usable or trial.get("tests") != original["tests"] or trial["incomplete"]:
            status = "inconclusive"
        elif trial["assertions"]:
            status = "detected"
        elif not trial["clean"]:
            status = "unrelated_failure"
        else:
            status = "survived" if trial["triggered"] else "not_exercised"
        variants[name] = dict(status=status, **trial)
    extra = {name: variants.pop(name) for name in ADDITIONAL}
    hits = sum(v["status"] == "detected" for v in variants.values())
    complete = hits == len(FAULTS) and all(v["status"] == "detected" for v in extra.values())
    if record["project_sha256"] != flow.digest(source):
        raise ValueError("snapshot changed during execution")
    return dict(stage=stage, project_sha256=record["project_sha256"], python=sys.version.split()[0],
                ok=bool(public.get("clean") and complete), detected=hits, total=len(FAULTS),
                original=original, control=control, public=public, variants=variants, additional=extra)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", type=Path, required=True, help="reviewed design_flow run under build/validation")
    parser.add_argument("--stage", choices=("developer", "validator"), required=True)
    parser.add_argument("--timeout", type=int, default=15, help="seconds per child process")
    args = parser.parse_args()
    if not args.run.resolve().is_relative_to(flow.bench.OUTPUT.resolve()) or not 1 <= args.timeout <= 120:
        parser.error("choose a reviewed run under build/validation and a timeout of 1..120s")
    try:
        result = probe(args.run.resolve(), args.stage, args.timeout)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["ok"])


if __name__ == "__main__":
    sys.exit(main())
