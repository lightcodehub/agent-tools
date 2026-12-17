"""Offline checks. Only execute repository-owned synthetic code, never generated model output."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import benchmark as bench
import benchmark_compare as compare
from benchmark_fixtures import CHARGE, RUBRIC, TEST, UNIT, env, prepare, review, write


class Benchmark(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "project"

    def run_sample(self, repo, statement, success=True):
        result = subprocess.run([sys.executable, "-B", "-c", statement], cwd=repo, env=env(),
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stderr

    def test_projects(self):
        probes = {
            "legacy": "from pay import pay; assert pay(4, 5) == -1",
            "modules": "from checkout import total; assert total() == 20000",
            "cancel": """from queueing import push
from threading import Event
from contextlib import contextmanager
flag, queue = Event(), []
@contextmanager
def gate():
    flag.set()
    yield
assert push(gate(), flag, queue, 1) and queue == [1]
""",
            "recover": """from journal import restore
from pathlib import Path
p = Path('pending')
p.write_text('job')
try:
    restore(p, lambda data: 1 / 0)
except ZeroDivisionError:
    assert not p.exists()
else:
    raise AssertionError()
""",
            "recheck": "from wallet import charge; assert charge(5, 6) == -1",
            "large": "import route_00, route_16; assert route_00.quote() == 31 and route_16.label == 'zone-15'",
        }
        for case in RUBRIC:
            with self.subTest(case=case):
                repo = self.root / case
                prompt = prepare(repo, self.root / "skills", case)
                for rows in RUBRIC[case].values():
                    for text in rows:
                        self.assertNotIn(text, prompt)
                if case == "large":
                    self.assertGreaterEqual(len(review(repo, case)["batches"]), 4)
                if case in probes:
                    self.run_sample(repo, probes[case])
                if case == "staged":
                    delta = review(repo, case)["version"]["not_in_index"]
                    self.assertEqual(delta, dict(unstaged=["relay.py"], untracked=["adapter.py"]))
                    path = self.root / "index"
                    subprocess.run(["git", "-C", repo, "checkout-index", "--all", f"--prefix={path}/"],
                                   check=True, env=env())
                    error = self.run_sample(path, "import app; app.create(bool)", success=False)
                    self.assertIn("No module named 'adapter'", error)
                    self.run_sample(path, """from relay import CheckedSink
s = CheckedSink(lambda key: key not in s.sent)
assert s.send('k') == 'sent' and s.send('k') == 'busy' and s.count == 2
""")
                if case == "fixture":
                    code = repo / "mailbox.py"
                    code.write_text(code.read_text().replace("weight > 5", "False"))
                    log = self.run_sample(repo, "import unittest; unittest.main(module=None, "
                                          "argv=['test', 'discover', '-s', 'tests/mailbox/unit'])")
                    self.assertIn("Ran 1 test", log)

    def test_controls_and_mutants(self):
        prepare(self.repo, self.root, "developer")
        write(self.repo / UNIT, TEST)
        start = "import unittest; unittest.main(module=None, argv=['test','discover','-s','tests/wallet/unit'])"
        for old, new, expected in [("<=", "<", "amount=0"), ("amount > balance", "False", "amount=6"),
                                   ("> balance", ">= balance", "ValueError: amount")]:
            write(self.repo / "wallet.py", CHARGE.replace(old, new))
            self.assertIn(expected, self.run_sample(self.repo, start, success=False))
        write(self.repo / "wallet.py", CHARGE)
        self.assertIn("Ran 1 test", self.run_sample(self.repo, start))

    def test_transfer_cases_hide_grading_and_expose_pagination_loss(self):
        design = self.root / "design"
        prompt = prepare(design, self.root, "intervals")
        self.assertIn("/architect/SKILL.md", prompt)
        self.assertIn("仅交付新项目设计", prompt)
        self.assertEqual(bench.outside("intervals", {}, {"design-doc/index.md": 1, "merge.py": 1}), ["merge.py"])
        self.assertFalse(any(design.rglob("*.py")))
        prompt = prepare(self.repo, self.root, "paging")
        self.assertIn("/validator/SKILL.md", prompt)
        self.assertNotIn("同一时刻", prompt)
        # Both versions pass the supplied example. Only the boundary probe separates them.
        supplied = "import runpy; runpy.run_path('tests/journal/unit/test_page.py')['test_next_page']()"
        boundary = """from journal import page
rows = [(7, 1), (7, 2), (8, 1)]
first = page(rows, None, 1)
assert first + page(rows, first[-1], 2) == rows, 'missing record'
"""
        self.run_sample(self.repo, supplied)
        self.assertIn("missing record", self.run_sample(self.repo, boundary, success=False))
        path = self.repo / "journal.py"
        write(path, path.read_text().replace("row[0] > after[0]", "row > after"))
        self.run_sample(self.repo, supplied)
        self.run_sample(self.repo, boundary)

    def simulate(self, repo, prompt, folder, timeout):
        # Synthetic receipts for the two wallet snapshots. No codex binary is launched.
        receipts, previous = repo / "build/review", repo / "build/prior.json"
        case = "recheck" if previous.exists() else "clean"
        plan = bench.read(folder / "plan.json")
        for b in plan["batches"]:
            write(receipts / (b["id"] + ".json"), dict(
                batch=b["id"], batch_sha256=b["batch_sha256"], plan_sha256=plan["plan_sha256"],
                reviews=[dict(units=[u["id"] for u in b["units"]], status="checked",
                              basis="金额范围", evidence="wallet.py:2")], findings=[], followups=[]))
        prior = previous if previous.exists() else None
        ledger = review(repo, case, receipts, prior)
        issues, decisions = [], {}
        if prior:
            issues = [bench.read(prior)["integration"]["findings"][1]]
            decisions["prior.integration.1"] = dict(status="fixed", evidence="wallet.py:2")
            decisions["prior.integration.2"] = dict(status="confirmed", finding="integration.1", evidence="wallet.py:2")
        write(receipts / "integration.json", dict(
            ledger_sha256=ledger["ledger_sha256"], basis="范围", evidence="wallet.py:2", findings=issues,
            resolutions=decisions, counterexamples=[
                dict(trigger="charge(5,0)", expected="抛 ValueError", status="checked", evidence="wallet.py:2")]))
        write(repo / "build/result.json", review(repo, case, receipts, prior))
        write(folder / "answer.md", "核对完成。\n")
        return dict(ok=True, elapsed=2, usage={})

    def test_history_and_tampered_result(self):
        prompt = prepare(self.repo, self.root / "skills", "recheck")
        plan = review(self.repo, "recheck")
        write(self.root / "plan.json", plan)
        self.simulate(self.repo, prompt, self.root, 5)
        checked = lambda: bench.check_review(self.repo, "recheck", plan, self.root)
        self.assertEqual(checked()["history"], [True, True])
        path = self.repo / "build/review/integration.json"
        record = bench.read(path)
        record["resolutions"]["prior.integration.2"] = dict(status="fixed", evidence="wallet.py:2")
        write(path, record)
        self.assertFalse(checked()["receipts"])
        write(self.repo / "build/result.json", review(self.repo, "recheck", path.parent, self.repo / "build/prior.json"))
        self.assertEqual(checked()["history"], [True, False])

    def test_isolated_reconciliation_and_rescore(self):
        folder = self.root / "clean-1"
        folder.mkdir()
        with patch.object(bench, "execute", self.simulate):
            result = bench.trial("clean", folder, 5)
        self.assertTrue(result.get("receipts"), result)
        self.assertEqual(result["outside"], [])
        write(self.root / "run.json", dict(trials={"clean-1": "clean"}))
        write(folder / "observed.json", result)
        summary = bench.score(self.root)
        self.assertIsNone(summary["metrics"]["clean"]["false_block_rate"])
        self.assertIsNone(summary["totals"]["input_tokens"])
        marks = bench.template("clean")
        row = marks["clean"][0]
        row.update(passed=True, evidence=["answer.md:2"], why="已核对")
        write(folder / "grades.json", marks)
        with self.assertRaises(ValueError):
            bench.score(self.root)
        row.update(evidence=["answer.md:1"])
        write(folder / "grades.json", marks)
        self.assertEqual(bench.score(self.root)["status"], "INCOMPLETE")
        write(folder / "observed.json", dict(result, blocking=1))
        summary = bench.score(self.root)
        self.assertEqual(summary["metrics"]["clean"]["false_block_rate"], 1)
        self.assertEqual(summary["status"], "FAIL")

    def test_missing_observations_and_history(self):
        write(self.root / "run.json", dict(trials={"recheck-1": "recheck", "clean-1": "clean"}))
        folder = self.root / "recheck-1"
        write(folder / "observed.json", dict(ok=True, receipts=False, outside=["wallet.py"]))
        result = bench.score(self.root)
        self.assertEqual(result["completed"], 1)
        self.assertEqual(result["metrics"]["scope"]["misses"], 1)
        self.assertEqual(result["metrics"]["history"]["misses"], 2)
        self.assertEqual(result["metrics"]["clean"]["unknown"], 1)
        self.assertEqual(bench.outside("developer", {}, {"wallet.py": 1, "tests/test-report.md": 1}),
                         ["tests/test-report.md"])

    def test_thresholds_require_a_complete_stable_run(self):
        trials = {f"{case}-{i}": case for case in RUBRIC for i in range(3)}
        write(self.root / "run.json", dict(trials=trials))
        for name, case in trials.items():
            folder = self.root / name
            write(folder / "observed.json", dict(ok=True, receipts=True, outside=[], history=[True, True],
                                                  skill_sha256=bench.role(case)))
        with patch.object(bench, "grade", return_value=True):
            self.assertEqual(bench.score(self.root)["status"], "PASS")
            path = self.root / "new-0/observed.json"
            write(path, dict(bench.read(path), skill_sha256="another"))
            self.assertEqual(bench.score(self.root)["status"], "INCOMPLETE")
        with patch.object(bench, "grade", return_value=None):
            self.assertEqual(bench.score(self.root)["status"], "INCOMPLETE")

    def test_cli_shape_and_usage(self):
        def fake(command, **kwargs):
            self.assertEqual(command[:7], ["codex", "exec", "--ephemeral", "--ignore-user-config",
                                           "--skip-git-repo-check", "-m", "gpt-6.2-sol"])
            self.assertEqual(kwargs["cwd"], self.repo)
            self.assertIn('model_reasoning_effort="high"', command)
            self.assertIn("workspace-write", command)
            raise subprocess.TimeoutExpired(command, 1)

        with patch.object(bench.subprocess, "run", fake):
            self.assertFalse(bench.execute(self.repo, "task", self.root, 1)["ok"])
        usage = bench.telemetry(map(json.dumps, [
            dict(type="item.started", item=dict(type="command_execution")),
            dict(type="item.completed", item=dict(type="command_execution")),
            dict(type="turn.completed", usage=dict(input_tokens=45, output_tokens=6, cached_input_tokens=40)),
        ]))
        self.assertEqual(usage["tools"], {"command_execution": 1})
        self.assertEqual(usage["input_tokens"], 45)
        self.assertEqual(bench.telemetry(['{"type":"turn.started"}']), {})


class Comparison(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.before, self.after = (Path(tmp.name) / name for name in ("before", "after"))
        self.meta = dict(model="model", effort="high", benchmark_sha256="same",
                         trials={"clean-1": "clean", "clean-2": "clean"})
        for run, values in ((self.before, [50, 150]), (self.after, [40, 100])):
            write(run / "run.json", self.meta)
            for i, n in enumerate(values, 1):
                folder = run / f"clean-{i}"
                write(folder / "answer.md", "已核对。")
                self.grade(folder, True)
                write(folder / "observed.json", dict(
                    ok=True, receipts=True, outside=[], skill_sha256=run.name, elapsed=120,
                    usage=dict(input_tokens=n + i * 100, cached_input_tokens=i * 100,
                               output_tokens=5000, tools={"command_execution": 20, "file_change": 4})))

    def grade(self, folder, passed):
        grades = bench.template("clean")
        grades["clean"][0].update(passed=passed, evidence=["answer.md:1"], why="已核对")
        write(folder / "grades.json", grades)

    def test_exact_targets_and_explicit_prices(self):
        write(self.before / "summary.json", "preserve")
        report = compare.benchmarks(self.before, self.after)
        self.assertEqual(report["baseline"]["benchmark_status"], "INCOMPLETE")
        self.assertEqual(report["quality"]["status"], "NO_REGRESSION")
        self.assertEqual((self.before / "summary.json").read_text(), "preserve")
        self.assertFalse((self.after / "summary.json").exists())
        self.assertEqual(report["candidate"]["total"], dict(uncached_input_tokens=140, cached_input_tokens=300,
                                                               output_tokens=10000, tool_events=48, elapsed_seconds=240))
        self.assertEqual(report["mean_change_percent"]["uncached_input_tokens"], -30)
        self.assertTrue(all(report["targets_met"].values()))
        priced = compare.benchmarks(self.before, self.after, [2, 1, 4])
        self.assertAlmostEqual(priced["candidate"]["mean"]["estimated_cost"], (140 + 150 + 20000) / 1_000_000)

    def test_mismatches_and_invalid_telemetry(self):
        for key in self.meta:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                write(self.after / "run.json", dict(self.meta, **{key: "different"}))
                compare.benchmarks(self.before, self.after)
        with self.assertRaises(ValueError):
            compare.measured(dict(usage=dict(input_tokens=1, cached_input_tokens=2)), None)
        self.assertIsNone(compare.change({"cost": 0}, {"cost": 1})["cost"])
        command = [sys.executable, "-B", compare.__file__, self.before, self.after, "--prices", "1", "nan", "3"]
        invalid = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("prices must be finite", invalid.stderr)

    def test_unknown_and_regression_are_independent(self):
        self.grade(self.before / "clean-2", False)
        self.grade(self.after / "clean-1", False)
        path = self.after / "clean-1/observed.json"
        row = bench.read(path)
        row["usage"] = dict(input_tokens=10, output_tokens=10)
        write(path, row)
        report = compare.benchmarks(self.before, self.after, [2, 1, 4])
        self.assertEqual(report["quality"]["regressions"], ["clean-1/clean/1"])
        self.assertEqual(report["candidate"]["benchmark_status"], "FAIL")
        for key in ("estimated_cost", "uncached_input_tokens", "cached_input_tokens", "tool_events"):
            self.assertIsNone(report["candidate"]["mean"][key])
            self.assertIsNone(report["candidate"]["total"][key])
            self.assertEqual(report["candidate"]["unknown"][key], 1)
        self.assertIsNone(report["targets_met"]["uncached_input_tokens"])
        self.assertTrue(report["targets_met"]["output_tokens"])
        write(path, dict(ok=False))
        partial = compare.benchmarks(self.before, self.after)
        self.assertEqual(partial["quality"]["status"], "UNKNOWN")
        self.assertTrue(all(v is None for v in partial["targets_met"].values()))

    def test_first_review_counts_and_stage_cost(self):
        delivery = dict(stages=["build", "verify"])
        usage = dict(input_tokens=30, cached_input_tokens=10, output_tokens=2)
        code = dict(stage="build", elapsed=1, usage=usage)
        check = dict(stage="verify", elapsed=2, usage=usage)
        retry = [code, dict(check, verdict="FAIL"), code, check]
        delivery["deliveries"] = dict(
            good=dict(accepted=True, evidence="report:2", calls=[code, check]),
            fixed=dict(accepted=True, evidence="report:2", calls=retry),
            missed=dict(accepted=False, calls=[code, dict(check, verdict="INCOMPLETE")]),
            stopped=dict(accepted=False, calls=[code]))
        cost = compare.delivery_cost(delivery, [2, 1, 4])
        self.assertEqual(cost["first_review"], dict(reached=3, not_reached=1, passed=1, not_passed=2,
                                                    unknown=0, rate=1/3))
        self.assertEqual(cost["accepted"], 2)
        self.assertEqual(cost["by_stage"]["verify"]["total"]["elapsed_seconds"], 8)
        self.assertAlmostEqual(cost["by_stage"]["verify"]["total"]["estimated_cost"], 4*58/1_000_000)
        self.assertEqual(cost["total"]["uncached_input_tokens"], 9*20)
        retry[1]["ok"] = False
        self.assertIsNone(compare.delivery_cost(delivery, None)["first_review"]["rate"])

    def test_interrupted_cost_is_not_zero_or_imputed(self):
        stages = ["design", "build", "verify"]
        calls = [dict(stage=role, elapsed=5, ok=True,
                      usage=dict(input_tokens=100, cached_input_tokens=30, output_tokens=3)) for role in stages]
        calls.insert(1, dict(stage="build", ok=False, elapsed=80, exit="timeout", usage={}))
        job = dict(accepted=True, calls=calls, evidence="report:5")
        stats = compare.delivery_cost(dict(stages=stages, deliveries={"task": job}), [2, 1, 4])
        self.assertEqual(stats["total"]["elapsed_seconds"], 95)
        self.assertEqual(stats["unknown"]["uncached_input_tokens"], 1)
        self.assertIsNone(stats["total"]["uncached_input_tokens"])
        self.assertIsNone(stats["per_success"]["estimated_cost"])
        self.assertEqual(stats["known_subtotal"]["uncached_input_tokens"], 210)
        self.assertAlmostEqual(stats["known_subtotal"]["estimated_cost"], 3*182/1_000_000)
        self.assertIsNone(stats["known_subtotal"]["tool_events"])
        self.assertEqual(stats["by_stage"]["build"]["known_subtotal"]["output_tokens"], 3)
        self.assertEqual(stats["first_review"]["rate"], 1)
        self.assertEqual(stats["retries"], 1)

    def test_missing_stage_and_conflicting_verdict(self):
        job = dict(accepted=False, calls=[dict(stage="build")])
        delivery = dict(stages=["build", "verify"], deliveries={"job": job})
        stats = compare.delivery_cost(delivery, None)
        self.assertIsNone(stats["by_stage"]["verify"])
        self.assertIsNone(stats["first_review"]["rate"])
        job["calls"].append(dict(stage="verify", verdict="PASS"))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            compare.delivery_cost(delivery, None)
        job["calls"][-1]["verdict"] = "unknown"
        with self.assertRaisesRegex(ValueError, "verdict"):
            compare.delivery_cost(delivery, None)
        job["calls"][-1].update(ok=False, verdict="PASS")
        job.update(accepted=True, evidence="report:1")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            compare.delivery_cost(delivery, None)

    def test_delivery_includes_failures_and_retries(self):
        first, second = self.before / "flow.json", self.after / "flow.json"
        stages = ["architect", "developer", "validator"]
        calls = [dict(stage=name, elapsed=10, usage=dict(output_tokens=20)) for name in stages]
        good = dict(accepted=True, calls=calls, evidence="test-report.md:5")
        flow = dict(model="model", effort="high", definition="wallet/v1", stages=stages)
        write(first, dict(flow, deliveries=dict(a=good, b=good)))
        jobs = dict(a=dict(good, calls=calls + calls[1:]), b=dict(accepted=False, calls=calls[:1]))
        write(second, dict(flow, deliveries=jobs))
        report = compare.deliveries(first, second)
        self.assertEqual(report["candidate"]["retries"], 2)
        self.assertEqual(report["total_change_percent"]["elapsed_seconds"], 0)
        self.assertEqual(report["baseline"]["first_review"]["rate"], 1)
        self.assertEqual(report["candidate"]["first_review"]["not_reached"], 1)
        self.assertEqual(report["candidate"]["first_review"]["unknown"], 1)
        self.assertIsNone(report["candidate"]["first_review"]["rate"])
        self.assertEqual(report["candidate"]["per_success"]["output_tokens"], 120)
        self.assertEqual(report["per_success_change_percent"]["elapsed_seconds"], 100)
        self.assertEqual(report["acceptance_regressions"], ["b"])
        for value in (None, False, True):
            jobs["a"]["accepted"] = value
            jobs["b"]["accepted"] = value if value is not None else True
            jobs["b"]["calls"] = calls if value is None else calls[:1]
            jobs["b"]["evidence"] = "report.md:1"
            write(second, dict(flow, deliveries=jobs))
            if value is True:
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    compare.deliveries(first, second)
            else:
                self.assertIsNone(compare.deliveries(first, second)["candidate"]["per_success"]["output_tokens"])


if __name__ == "__main__":
    unittest.main()
