"""Local fixtures for the reviewed synthetic delivery probes. No model calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import design_probes as probes
import design_flow as flow


SOURCE = '''class Outbox:
    def __init__(self, send):
        self.callback = send
        self.rows = []

    def submit(self, key):
        if not key:
            raise ValueError("missing")
        for existing, receipt in self.rows:
            if existing == key:
                return receipt
        receipt = self.callback(key)
        self.rows.append((key, receipt))
        return receipt
'''

TESTS = '''import unittest
from unittest.mock import Mock
from outbox import Outbox


class Checks(unittest.TestCase):
    def test_empty(self):
        send = Mock(return_value="receipt")
        box = Outbox(send)
        self.assertEqual(box.submit("saved"), "receipt")
        with self.assertRaises(ValueError):
            box.submit("")
        self.assertEqual(box.submit("saved"), "receipt")
        send.assert_called_once_with("saved")

    def test_keys(self):
        calls = []
        def send(key):
            calls.append(key)
            return str(len(calls))

        a, b = Outbox(send), Outbox(send)
        for key, expected in (("a", "1"), ("A", "2"), (" a ", "3"), ("a", "1")):
            with self.subTest(key=key):
                self.assertEqual(a.submit(key), expected)
                self.assertLessEqual(len(calls), 3)
        self.assertEqual(b.submit("a"), "4")

    def test_rollback(self):
        failure = RuntimeError("rejected")
        send = Mock(side_effect=["one", failure, "two"])
        box = Outbox(send)
        self.assertEqual(box.submit("a"), "one")
        with self.assertRaises(RuntimeError) as caught:
            box.submit("b")
        self.assertIs(caught.exception, failure)
        self.assertEqual(box.submit("a"), "one")
        self.assertEqual(box.submit("b"), "two")
'''


class Probes(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def snapshot(self, tests=TESTS, source=SOURCE, stage="developer", package=False):
        folder = self.root/stage
        project = folder/"project"
        flow.write(project/"README.md", flow.REQUEST)
        flow.write(project/("outbox/__init__.py" if package else "outbox.py"), source)
        flow.write(project/probes.UNIT/"test_api.py", tests)
        flow.write(folder/"observed.json", dict(ok=True, unchanged=True, outside=[], stage=stage,
                                                project_sha256=flow.digest(project)))
        return project

    def test_all_faults_and_subtest_locations(self):
        project = self.snapshot()
        digest = flow.digest(project)
        report = probes.probe(self.root, "developer")
        self.assertEqual(digest, flow.digest(project))
        self.assertTrue(report["ok"], {name: t["status"] for name, t in report["variants"].items()})
        self.assertEqual(report["detected"], 9)
        self.assertEqual(report["additional"]["reject_clears_history"]["status"], "detected")
        for item in report["variants"].values():
            self.assertTrue(item["triggered"])
            for proof in item["assertions"]:
                self.assertEqual(proof["file"], "tests/outbox/unit/test_api.py")
                line = proof["line"]
                # assertRaises may point at the call inside its context.
                self.assertIn("assert", "\n".join(TESTS.splitlines()[line-2:line]))

    def test_survivor_unexercised_and_callback_error_are_distinct(self):
        self.snapshot(tests='''import unittest
from outbox import Outbox

class Checks(unittest.TestCase):
    def test_duplicate(self):
        box = Outbox(lambda key: "same")
        self.assertEqual(box.submit("x"), box.submit("x"))

    def test_empty(self):
        with self.assertRaises(ValueError):
            Outbox(lambda key: {}[key]).submit("")
''', stage="validator", package=True)
        report = probes.probe(self.root, "validator")
        self.assertTrue(report["public"]["clean"])
        self.assertEqual(report["detected"], 0)
        items = report["variants"]
        self.assertEqual(items["duplicate_calls"]["status"], "survived")
        self.assertEqual(items["casefold"]["status"], "not_exercised")
        self.assertEqual(items["empty_calls"]["status"], "unrelated_failure")
        self.assertEqual(items["empty_calls"]["problems"][0]["kind"], "error")

    def test_public_failure_is_independent_of_test_variants(self):
        project = self.snapshot(source=SOURCE.replace("if not key:", "hash(key)\n        if not key:"))
        self.assertTrue(probes.execute(project, "original", 15)["clean"])
        public = probes.execute(project, "public", 15)
        self.assertFalse(public["clean"])
        self.assertEqual(len(public["problems"]), 2)
        for problem in public["problems"]:
            self.assertIn("TypeError", problem["traceback"])

    def test_existing_nine_can_miss_loss_on_rejection(self):
        self.snapshot(tests=TESTS.replace('self.assertEqual(box.submit("saved"), "receipt")',
                                          'self.assertEqual(send.call_count, 0)')
                      .replace('send.assert_called_once_with("saved")', 'send.assert_not_called()'))
        result = probes.probe(self.root, "developer")
        self.assertTrue(result["public"]["clean"])
        self.assertEqual(result["detected"], 9)
        self.assertEqual(result["additional"]["reject_clears_history"]["status"], "not_exercised")
        self.assertFalse(result["ok"])

    def test_no_tests_and_failing_controls_prevent_credit(self):
        for tests in ("", TESTS.replace('send.assert_called_once_with("saved")', 'self.fail("always")'),
                      TESTS+"\nraise SystemExit(0)\n", "import nowhere_invalid_module_xyz"):
            self.snapshot(tests)
            report = probes.probe(self.root, "developer")
            self.assertFalse(report["ok"])
            self.assertEqual(report["detected"], 0)
            self.assertEqual({item["status"] for item in report["variants"].values()}, {"inconclusive"})

    def test_snapshot_guards(self):
        project = self.snapshot()
        (project/"outbox.py").write_text("pass")
        with self.assertRaises(ValueError):
            probes.probe(self.root, "developer")
        self.snapshot()
        (project/"linked").symlink_to(project/"README.md")
        with self.assertRaises(ValueError):
            probes.probe(self.root, "developer")


if __name__ == "__main__":
    unittest.main()
