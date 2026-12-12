"""Offline evidence and isolation checks for negative verification."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


TOOLS = Path(__file__).resolve().parents[2] / "plugins/inspector/skills/validator/scripts"
sys.path.insert(0, str(TOOLS))
from delivery import digest
from negative import main, verify_negative
from snapshot import verify_receipt


COMMAND = [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"]
TARGET = "test_calc.Contract.test_sum"
CASE = ["wrong operator", "calc.py", "x + 2", "x - 2", TARGET, "-1 != 3"]
SOURCE = """def add(x):
    return x + 2
"""
TEST = """import unittest, os
from pathlib import Path
from calc import add
class Contract(unittest.TestCase):
    def test_sum(self):
        self.assertFalse(Path("scratch").exists())
        Path("scratch").touch()
        print("not for stdout")
        self.assertEqual(add(1), 3)
    def test_other(self):
        self.assertTrue(add(9) > 0)
"""


class Negative(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="fault verification ")
        self.addCleanup(tmp.cleanup)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        self.root = Path(tmp.name).resolve()
        subprocess.run(["git", "-C", self.root, "init", "-q"], check=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
        (self.root / ".gitignore").write_text("/build/\n")
        (self.root / "tests").mkdir()
        self.test = self.root / "tests/test_calc.py"
        self.test.write_text(TEST)
        self.source = self.root / "calc.py"
        self.source.write_text(SOURCE)

    def invoke(self, batch, valid=True, command=COMMAND):
        output = io.StringIO()
        before = (self.source.read_bytes(), self.test.read_bytes())
        with patch("sys.stdin", io.StringIO(json.dumps(batch))), redirect_stdout(output):
            code = main(["--root", str(self.root), "--module", "demo", "--timeout", "1", "--", *command])
        self.assertEqual(code, 0 if valid else 1, output.getvalue())
        self.assertNotIn("not for stdout", output.getvalue())
        self.assertEqual((self.source.read_bytes(), self.test.read_bytes()), before)
        self.assertFalse((self.root / "scratch").exists())
        summary = json.loads(output.getvalue())
        self.path = self.root / summary["receipt"]
        self.assertFalse((self.path.parents[1] / "data").exists())
        self.assertEqual(summary["status"], "DETECTED" if valid else "INVALID")
        with self.assertRaises(ValueError):
            verify_receipt(self.root, self.path, role="validator")
        if valid:
            return verify_negative(self.root, self.path)
        with self.assertRaises(ValueError):
            verify_negative(self.root, self.path)
        return json.loads(self.path.read_text())

    def test_batch_isolated_exact_exception_and_control(self):
        other = dict(label="bad input", path="calc.py", old="return x + 2",
                     new="if x == 1: raise TypeError('wrong key')\n    return x + 2",
                     test=TARGET, signal="wrong key", exception="TypeError")
        item = self.invoke([CASE, other])
        self.assertEqual(len(item["controls"]), 1)
        self.assertEqual([v["exit_code"] for v in item["results"]], [1, 1])
        self.source.write_text(SOURCE + "# later\n")
        with self.assertRaises(ValueError):
            verify_negative(self.root, self.path)

    def test_scoped_selection_and_forged_diagnostics(self):
        item = self.invoke([CASE], command=[*COMMAND, "-k", "{test}"])
        row = item["results"][0]
        self.assertEqual(row["argv"][-1], TARGET)
        for field in ("events", "log"):
            path = self.root / row[field]
            original = path.read_bytes()
            path.write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                verify_negative(self.root, self.path)
            path.write_bytes(original)
        row["signal"] = "invented"
        del item["sha256"]
        item["sha256"] = digest(item)
        self.path.write_text(json.dumps(item))
        with self.assertRaises(ValueError):
            verify_negative(self.root, self.path)

    def test_survivor_wrong_reason_unrelated_and_missing(self):
        items = self.invoke([
            ["survives", *CASE[1:3], "2 + x", *CASE[4:]],
            ["unrelated", *CASE[1:3], "x - 20", TARGET, "-19 != 3"],
            ["wrong message", *CASE[1:5], "stdout"],
            ["wrong type", *CASE[1:], "TypeError"],
            ["missing", *CASE[1:4], "not.a.test", CASE[5]],
            ["broken", *CASE[1:3], "x +", *CASE[4:]],
        ], valid=False)
        for row in items["results"]:
            self.assertEqual(row["status"], "INVALID")
            self.assertTrue(row["reason"])

    def test_empty_skipped_failing_and_timeout(self):
        for text in ("", TEST.replace("self.assertEqual", "self.skipTest('later'); self.assertEqual"),
                     TEST.replace("add(1), 3", "add(1), 4")):
            self.test.write_text(text)
            item = self.invoke([CASE], valid=False)
            self.assertIn("control-", item["results"][0]["log"])
        self.test.write_text(TEST)
        item = self.invoke([["hang", *CASE[1:3], "__import__('time').sleep(10)", *CASE[4:]]], valid=False)
        self.assertIn("timeout", item["results"][0]["reason"])

    def test_illegal_spec_or_destination_does_not_launch(self):
        for batch in ([], [CASE, CASE], [CASE[:-1] + [" "]], [CASE[:3] + CASE[2:3] + CASE[4:]],
                      [[CASE[0], "tests/test_calc.py", "3", "4", *CASE[4:]]],
                      [[CASE[0], "../calc.py", *CASE[2:]]], [[*CASE[:2], "x", *CASE[3:]]]):
            with self.assertRaises(ValueError):
                self.invoke(batch)
        for command in (["sh", "-c", "echo {junit}"], [*COMMAND, "-s", "../tests"]):
            with self.assertRaises(ValueError):
                self.invoke([CASE], command=command)
        (self.root / ".gitignore").write_text("")
        with self.assertRaises(ValueError):
            self.invoke([CASE])
        self.assertFalse((self.root / "build").exists())
        (self.root / ".gitignore").write_text("/build/\n")
        (self.root / "build").symlink_to("tests", target_is_directory=True)
        with self.assertRaises(ValueError):
            self.invoke([CASE])
        self.assertFalse((self.root / "tests/tests").exists())

    def test_typed_junit(self):
        (self.root / "runner.py").write_text("""from calc import add
from pathlib import Path
import sys
bad = add(1) != 3
result = '<failure type="AssertionError" message="wrong sum"/>' if bad else ''
Path(sys.argv[1]).write_text(f'<testsuite><testcase name="sum">{result}</testcase></testsuite>')
print('done')
sys.exit(int(bad))
""")
        cmd = [sys.executable, "runner.py", "{junit}"]
        self.invoke([[*CASE[:4], "sum", "wrong sum"]], command=cmd)
        self.invoke([[*CASE[:4], "sum", "wrong sum", "TypeError"]], valid=False, command=cmd)


if __name__ == "__main__":
    unittest.main()
