"""Past run summaries must stay scoped, verified and separate from normal acceptance."""
import json
import shlex
import sys
import unittest

import engineering_cases

sys.path.insert(0, str(engineering_cases.SCRIPTS))
import run_history
from snapshot import snapshot, verify_receipt


class History(unittest.TestCase):
    def setUp(self):
        fixture = engineering_cases.Engineering()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.project = fixture.f
        self.root = fixture.root

    def receipt(self, phase="normal", role="developer", code=0):
        run = self.project.cli("--role", role, "--module", "订单", "--phase", phase, "--",
                               sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/订单/unit",
                               command="test_run.py", code=code)
        return self.root / run["receipt"]

    def test_old_candidate_and_negative_history_only(self):
        self.assertFalse(run_history.collect(self.root))
        first = self.receipt()
        self.project.write("src/订单/order.py", "total = 2\n")
        second = self.receipt("negative", "validator", 1)
        with self.assertRaises(ValueError):
            verify_receipt(self.root, first)
        with self.assertRaises(ValueError):
            verify_receipt(self.root, second, role="validator", require_pass=False)

        records = run_history.collect(self.root)
        self.assertEqual([self.root/r["path"] for r in records.values()], sorted([first, second]))
        self.assertEqual(records, json.loads(json.dumps(records)))
        self.assertNotEqual(records["1"]["candidate"], records["2"]["candidate"])
        self.assertTrue(all(r["verified"] and r["python"] for r in records.values()))
        text = "\n".join(run_history.lines(records))
        for detail in ("developer/normal", "validator/negative", "FAIL=1", "PASS=1"):
            self.assertIn(detail, text)
        self.assertNotIn("PYTHONPYCACHEPREFIX", text)
        manual = ["历史", "手工测试", "输入零", "未处理", "仅限旧版"]
        rows = run_history.expand(self.root, records, [manual, [2, "测试", "仅限单元"], [1, "开发", "总额"]])
        self.assertEqual(rows[0], manual)
        for row, ref in zip(rows[1:], ("2", "1")):
            self.assertEqual(len(row), 5)
            self.assertIn(records[ref]["command"], row[2])
            self.assertIn(records[ref]["log"], row[3])
            self.assertIn("不计入本轮", row[4])
        for bad in ([[0, "缺", "编号"]], [[True, "错", "非整数"]], [[1, "错|列", "预期"]],
                    [[1, "阶段", "预期"], [1, "重复", "预期"]]):
            with self.assertRaises(ValueError):
                run_history.expand(self.root, records, bad)

    def test_recheck_referenced_files_before_use(self):
        for phase in ("normal", "negative"):
            with self.subTest(phase=phase):
                path = self.receipt(phase)
                records = run_history.collect(self.root)
                key = next(k for k, rec in records.items() if self.root/rec["path"] == path)
                rec = json.loads(path.read_text())
                for file in (path, self.root/rec["events"], self.root/rec["log"]):
                    raw = file.read_bytes()
                    file.write_bytes(raw + b" ")
                    with self.assertRaises(ValueError):
                        run_history.expand(self.root, records, [[int(key), "开发", "历史"]])
                    file.write_bytes(raw)

    def test_invalid_history_stays_unavailable(self):
        path = self.receipt()
        original = json.loads(path.read_text())
        for change in (dict(candidate="x"), dict(command="invented"), dict(status="FAIL"),
                       dict(environment={"python": "0.0.1"}), dict(phase="test"),
                       dict(events="outside.json"), dict(log="../not-local.log"),
                       dict(log=str(self.root/original["log"]))):
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(original, **change)))
                records = run_history.collect(self.root)
                self.assertFalse(records["1"]["verified"])
                self.assertNotIn("invented", str(records))
                with self.assertRaises(ValueError):
                    run_history.expand(self.root, records, [[1, "历史", "预期"]])
        path.write_text(json.dumps(original))
        self.project.git("add", "-f", str(path))
        self.assertFalse(run_history.collect(self.root)["1"]["verified"])
        link = path.parent.parent.with_name("other")
        link.symlink_to(path.parent.parent)
        path.rename(path.with_suffix(".old"))
        path.symlink_to(path.with_suffix(".old"))
        self.assertEqual([r["verified"] for r in run_history.collect(self.root).values()], [False, False])

    def test_current_and_historical_receipts_share_invocation_and_event_checks(self):
        path = self.receipt()
        record = json.loads(path.read_text())
        argv = record["argv"][:-1]
        for change in (dict(command="invented"), dict(argv=argv, command=shlex.join(argv)),
                       dict(executed_argv=record["executed_argv"][:-1]), dict(cwd="/other"),
                       dict(environment=dict(record["environment"], python="9.9.9")),
                       dict(environment=dict(record["environment"], executable="other"))):
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(record, **change)))
                with self.assertRaises(ValueError):
                    verify_receipt(self.root, path)
                self.assertFalse(run_history.collect(self.root)["1"]["verified"])
        path.write_text(json.dumps(record))
        self.assertEqual(verify_receipt(self.root, path), record)
        self.assertTrue(run_history.collect(self.root)["1"]["verified"])

    def test_bad_prior_source_is_unavailable_without_poisoning_a_corrected_run(self):
        bad = self.project.cli("--role", "developer", "--module", "计价", "--", sys.executable, "-B",
                               "-m", "unittest", "discover", "-s", "tests/订单/unit", command="test_run.py")
        good = self.receipt()
        history = run_history.collect(self.root, candidate=snapshot(self.root))
        self.assertEqual(run_history.collect(self.root), history)
        available = {r["run_id"]:r["verified"] for r in history.values()}
        self.assertEqual(available, {bad["run_id"]:False, good.parent.parent.name:True})
        self.assertTrue((self.root/bad["receipt"]).is_file())


if __name__ == "__main__":
    unittest.main()
