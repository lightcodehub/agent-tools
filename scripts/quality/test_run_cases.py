"""Offline runner and protocol regressions in disposable Git projects."""
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[2] / "shared/scripts"
sys.path.insert(0, str(TOOLS))
from snapshot import verify_receipt
from test_results import parse
from test_run import execute, prepare, signal_group


UNIT = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/demo/unit", "-v"]
SOURCE = """import unittest, os
from pathlib import Path

class Demo(unittest.TestCase):
    def test_color(self):
        for label in ('red blue', 'green'):
            with self.subTest(label=label):
                self.assertNotEqual(label, 'yellow')

    def test_plain(self):
        print('dont-echo-log')
        Path(os.environ['TEST_DATA'], 'sample').write_text('test')
"""


class Runs(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="agent test ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "-C", self.root, "init", "-q"], env=self.env, check=True)
        self.ignore = self.root / ".gitignore"
        self.ignore.write_text("/build/\n")
        self.test = self.root / "tests/demo/unit/test_demo.py"
        self.test.parent.mkdir(parents=True)
        self.test.write_text(SOURCE)

    def cli(self, *options, command=UNIT, code=0):
        proc = subprocess.run([sys.executable, "-B", "-S", TOOLS / "test_run.py", "--root", self.root,
                               "--role", "developer", "--module", "demo", *options, "--", *command],
                              timeout=15, env=self.env, capture_output=True, text=True)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        if code == 2:
            return
        summary = json.loads(proc.stdout)
        self.assertNotIn("dont-echo-log", proc.stdout)
        self.assertNotIn("cases", summary)
        self.path = self.root / summary["receipt"]
        report = json.loads(self.path.read_text())
        self.assertEqual(report["status"], summary["status"])
        self.assertEqual(report["argv"], command)
        if report["status"] == "PASS":
            self.assertEqual(sha256((self.root / report["events"]).read_bytes()).hexdigest(),
                             report["events_sha256"])
        self.assertFalse((self.path.parents[1] / "data").exists())
        return report

    def test_instances_and_role(self):
        item = self.cli()
        self.assertEqual(item["counts"], {"PASS": 3})
        self.assertEqual([row["name"] for row in item["cases"]],
                         ["test_demo.Demo.test_color (label='red blue')",
                          "test_demo.Demo.test_color (label='green')", "test_demo.Demo.test_plain"])
        self.assertIn("Ran 2 tests", (self.root / item["log"]).read_text())
        events = [json.loads(line) for line in (self.root/item["events"]).read_text().splitlines()]
        self.assertEqual([row["source"] for row in events if "name" in row], ["tests/demo/unit/test_demo.py"]*3)
        self.assertTrue(datetime.fromisoformat(item["started_at"]).tzinfo)
        self.assertEqual(verify_receipt(self.root, self.path), item)
        with self.assertRaises(ValueError):
            verify_receipt(self.root, self.path, role="validator")
        retry = self.cli("--role", "validator")
        self.assertNotEqual(item["run_id"], retry["run_id"])
        self.assertEqual(verify_receipt(self.root, self.path, role="validator"), retry)
        retry["cases"][0]["name"] = "different test"
        self.path.write_text(json.dumps(retry))
        with self.assertRaises(ValueError):
            verify_receipt(self.root, self.path, role="validator")

    def test_failure_skip_and_negative(self):
        self.test.write_text(SOURCE.replace("'yellow'", "'green'"))
        item = self.cli("--phase", "negative", code=1)
        self.assertEqual((item["status"], item["counts"]), ("FAIL", {"PASS": 2, "FAIL": 1}))
        self.test.write_text(SOURCE.replace("self.assertNotEqual(label, 'yellow')", "self.skipTest('later')"))
        item = self.cli(code=1)
        self.assertEqual((item["exit_code"], item["counts"]), (0, {"PASS": 1, "SKIPPED": 2}))
        self.assertEqual(item["status"], "SKIPPED")
        self.test.write_text(SOURCE)
        self.cli("--phase", "negative")
        with self.assertRaises(ValueError):
            verify_receipt(self.root, self.path)

    def test_nested_parameters_stop_and_error(self):
        self.test.write_text(SOURCE.replace("self.assertNotEqual(label, 'yellow')",
                                            "with self.subTest(size=2): self.assertTrue(label)"))
        rows = self.cli()["cases"]
        self.assertEqual(len(rows), 3)
        self.assertIn("size=2", rows[0]["name"])
        self.test.write_text(SOURCE.replace("self.assertNotEqual(label, 'yellow')", "raise RuntimeError(label)"))
        item = self.cli(code=1)
        self.assertEqual((item["status"], item["counts"]), ("ERROR", {"ERROR": 2, "PASS": 1}))
        self.test.write_text(SOURCE.replace("self.assertNotEqual(label, 'yellow')", "self._outcome.result.stop()"))
        self.assertEqual(self.cli(code=1)["status"], "UNKNOWN")

    def test_no_tests_unknown_nonstart_and_timeout(self):
        self.test.write_text("")
        self.assertEqual(self.cli(code=1)["status"], "NOT_RUN")
        item = self.cli(command=[sys.executable, "-c", "print('Ran 10 tests in 1s\\nOK')"], code=1)
        self.assertEqual(item["status"], "UNKNOWN")
        item = self.cli(command=["no-agent-tools-test-executable"], code=1)
        self.assertEqual((item["status"], item["exit_code"]), ("NOT_RUN", None))
        item = self.cli("--timeout", "1", command=[sys.executable, "-c", "import time; time.sleep(60)"], code=1)
        self.assertEqual(item["status"], "ERROR")
        self.assertIn(item["reason"], {"timeout", "timeout, group cleanup unconfirmed"})

    def test_invalid_paths_and_missing_command(self):
        self.cli(command=[], code=2)
        self.cli("--module", "../other", code=2)
        self.ignore.write_text("")
        self.cli(code=2)
        self.assertFalse((self.root / "build").exists())
        self.ignore.write_text("/build/\n")
        if os.name == "posix":
            (self.root / "build").symlink_to(self.test.parent, target_is_directory=True)
            self.cli(code=2)
            self.assertFalse((self.test.parent / "tests").exists())

    def test_changed_candidate_and_no_shell(self):
        self.test.write_text(SOURCE.replace("print('dont-echo-log')", "Path('change').touch()"))
        item = self.cli(code=1)
        self.assertEqual(item["exit_code"], 0)
        self.assertIn("candidate changed", item["reason"])
        self.cli(command=[sys.executable, "-c", "print(1)", "; touch executed"], code=1)
        self.assertFalse((self.root / "executed").exists())

    def test_stale_python_cache_with_identical_size_and_time(self):
        self.ignore.write_text("/build/\n__pycache__/\n")
        module = self.test.parent / "current_value.py"
        module.write_text("value = 'old'\n")
        stamp = module.stat().st_mtime_ns
        subprocess.run([sys.executable, "-E", "-B", "-c",
                        "import py_compile,sys; py_compile.compile(sys.argv[1], doraise=True, "
                        "invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)", module], check=True)
        module.write_text("value = 'new'\n")
        os.utime(module, ns=(stamp, stamp))
        self.test.write_text("""import unittest
from current_value import value
class Value(unittest.TestCase):
    def test_source(self):
        self.assertEqual(value, 'new')
""")
        self.env["PYTHONPYCACHEPREFIX"] = str(self.root / "previous")
        for flags in ([], ["-E"], ["-I"], ["-IB"]):
            with self.subTest(flags=flags):
                item = self.cli(command=[UNIT[0], *flags, *UNIT[1:]])
                self.assertEqual(item["counts"], {"PASS": 1})
                cache = str(self.path.parent / "pycache")
                self.assertEqual(item["environment"]["PYTHONPYCACHEPREFIX"], cache)
                if flags:
                    self.assertIn("pycache_prefix=" + cache, item["executed_argv"])
                    argv = [UNIT[0], *flags, "-m", "pytest", "-q"]
                    framework, actual, _ = prepare(argv, self.path.parent, self.root, self.test)
                    self.assertEqual(framework, "junit")
                    self.assertIn("pycache_prefix=" + cache, actual)

    @unittest.skipUnless(os.name == "posix", "private process groups require POSIX")
    def test_lingering_child_cannot_pass_or_escape_cleanup(self):
        worker = ("import signal, time; from pathlib import Path; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                  "Path('build/ready').touch(); time.sleep(2); Path('build/late').touch()")
        self.test.write_text(f"""import subprocess, sys, time, unittest
from pathlib import Path
class Worker(unittest.TestCase):
    def test_main(self):
        subprocess.Popen([sys.executable, "-B", "-c", {worker!r}])
        until = time.monotonic() + 3
        while not Path("build/ready").is_file() and time.monotonic() < until:
            time.sleep(.01)
        self.assertTrue(Path("build/ready").is_file())
""")
        start = time.monotonic()
        item = self.cli(code=1)
        self.assertEqual((item["status"], item["exit_code"]), ("ERROR", 0))
        self.assertIn("left running processes", item["reason"])
        time.sleep(max(0, 2.25 - (time.monotonic() - start)))
        self.assertFalse((self.root / "build/late").exists())

    @unittest.skipUnless(os.name == "posix", "private process groups require POSIX")
    def test_timeout_reaps_child_when_group_signal_is_denied(self):
        with patch("subprocess.Popen") as launch, patch("os.killpg", side_effect=PermissionError):
            child = launch.return_value
            child.pid = os.getpgrp() + 2
            child.returncode = None
            child.wait.side_effect = (subprocess.TimeoutExpired("test", 1), -9)
            child.poll.return_value = None
            code, reason = execute(["test"], self.root, self.env, subprocess.DEVNULL, 1)
            self.assertEqual((code, reason), (-9, "timeout, group cleanup unconfirmed"))
            child.kill.assert_called_once_with()
            self.assertEqual(child.wait.call_count, 2)

    @unittest.skipUnless(os.name == "posix", "private process groups require POSIX")
    def test_never_signal_runner_or_reused_group(self):
        child = subprocess.CompletedProcess([], 0)
        with patch("os.killpg") as send, patch("os.getpgid", return_value=123):
            for child.pid in (0, 1, os.getpgrp(), 123):
                with self.assertRaises(RuntimeError):
                    signal_group(child, 0)
            send.assert_not_called()

    def test_junit_command(self):
        self.assertEqual(prepare(["pytest", "-q"], self.root, self.root, self.test)[0], "junit")
        self.assertEqual(prepare([sys.executable, "-c", "pass", "-m", "unittest"],
                                 self.root, self.root, self.test)[0], "unknown")
        xml = '<testsuite tests="1"><testcase classname="C" name="test[A B]"/></testsuite>'
        command = [sys.executable, "-c", "import sys; open(sys.argv[1],'w').write(sys.argv[2])", "{junit}", xml]
        self.assertEqual(self.cli(command=command)["cases"], [{"name": "C.test[A B]", "status": "PASS"}])
        item = self.cli(command=command[:-1] + [xml.replace('tests="1"', 'tests="2"')], code=1)
        self.assertEqual(item["status"], "UNKNOWN")
        item = self.cli(command=command[:-1] + [xml.replace('classname=', 'status="notrun" classname=')], code=1)
        self.assertEqual(item["status"], "UNKNOWN")


class Protocols(unittest.TestCase):
    def read(self, framework, events):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "events"
            path.write_text("".join(json.dumps(e) + "\n" for e in events))
            return parse(framework, path, {})

    def test_go_package_and_subtest(self):
        events = [dict(Package="pkg", Action=action, Test=name) for action, name in (
            ("start", None), ("run", "Test"), ("run", "Test/a"), ("pass", "Test/a"),
            ("pass", "Test"), ("pass", None))]
        self.assertEqual(self.read("go", events), [dict(name="Test/a", package="pkg", status="PASS")])
        with self.assertRaises(ValueError):
            self.read("go", events[:-1])
        with self.assertRaises(ValueError):
            self.read("go", events[:-1] + [dict(Package="pkg", Action="fail")])
        with self.assertRaises(ValueError):
            self.read("go", events[:-1] + [dict(Package="pkg", Action="output", Output="ok pkg (cached)\n"),
                                           events[-1]])

    def test_dart_hidden_and_late_error(self):
        events = [dict(type="start"), [dict(event="test.startedProcess", params={"vmServiceUri": None})]]
        for key in (1, 2):
            events.extend([dict(type="testStart", test=dict(id=key, name=f"Case {key}")),
                           dict(type="testDone", testID=key, result="success", hidden=key == 1, skipped=False)])
        with self.assertRaises(ValueError):
            self.read("dart", events)
        self.assertEqual(self.read("dart", events + [dict(type="done", success=True)]),
                         [dict(name="Case 2", status="PASS")])
        events.extend([dict(type="error", testID=1, isFailure=False), dict(type="done", success=False)])
        self.assertEqual(self.read("dart", events)[0], dict(name="Case 1", status="ERROR"))


if __name__ == "__main__":
    unittest.main()
