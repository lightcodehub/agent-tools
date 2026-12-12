"""Same-input acceptance, rendered readback and narrow validator replay. No model calls."""
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import engineering_cases
from benchmark_fixtures import ROOT, write
import validator_replay as replay


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.task = engineering_cases.Engineering()
        self.task.setUp()
        self.addCleanup(self.task.doCleanups)
        self.root = self.task.root
        self.installed = self.root.parent / "inspector"
        shutil.copytree(engineering_cases.SCRIPTS.parent, self.installed)

    def invoke(self, *args, code=0, tool="acceptance.py"):
        return self.task.invoke(tool, *args, "--root", ".", scripts=self.installed/"scripts", code=code)

    def test_handoff_and_duplicate_candidates(self):
        self.assertFalse(self.invoke("--handoff", "auto", code=1)["handoff"]["verified"])
        rec = self.task.invoke("test_run.py", "--root", ".", "--role", "developer", "--module", "订单",
                               "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/订单/unit")
        sent = self.task.invoke("handoff.py", "--root", ".", "--receipt", rec["receipt"], "--request", "README.md")
        index = self.invoke("--handoff", "auto")["handoff"]
        self.assertTrue(index["verified"])
        self.assertEqual(index["path"], sent["handoff"])
        self.assertEqual(index["receipts"], [rec["receipt"]])
        original = self.root / index["path"]
        shutil.copyfile(original, original.with_name("handoff-other.json"))
        self.assertEqual(len(self.invoke("--handoff", "auto", code=1)["handoff"]["candidates"]), 2)
        self.assertEqual(self.invoke("--handoff", sent["handoff"])["handoff"], index)
        self.task.f.write("src/订单/order.py", "total = 100")
        self.invoke("--handoff", sent["handoff"], code=2)

    def test_decisions_bound_to_one_verified_handoff(self):
        rec = self.task.invoke("test_run.py", "--root", ".", "--role", "developer", "--module", "订单",
                               "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/订单/unit")
        create = ("handoff.py", "--root", ".", "--receipt", rec["receipt"], "--request", "README.md")
        sent = self.task.invoke(*create)
        first = self.invoke("--handoff", "auto", "--outline")
        ids = [r[0] for g in first["groups"] for r in g["rows"]]
        path = self.task.f.write("build/decisions.json", json.dumps(dict(
            inventory_sha256=first["inventory_sha256"], decisions=[[ids, "未核实", "隔离回归"]])))
        mapping = self.task.f.write("build/alternate.json", json.dumps(
            {"cases": {"订单-UT-001": ["test_order.Order.test_total"]}}))
        second = self.task.invoke(*create, "--map", mapping)
        self.assertTrue(self.invoke("--handoff", sent["handoff"], "--decisions", path)["handoff_verified"])
        self.invoke("--handoff", second["handoff"], "--decisions", path, code=2)
        self.invoke("--decisions", path, code=2)
        shutil.copyfile(self.root/second["handoff"], self.root/sent["handoff"])
        self.invoke("--handoff", sent["handoff"], "--decisions", path, code=2)

    def test_report_proof_and_readback_are_lossless(self):
        before = self.root/"tests/test-report.md"
        original = before.read_bytes()
        data = self.invoke("report", "--proof", "--also", "design-doc/index.md", tool="review.py")
        self.assertTrue(data["format_ok"])
        self.assertEqual(before.read_bytes(), original)
        for name, doc in data["rendered"].items():
            expected = self.invoke("--view", "rendered", "--file", name, tool="audit_design.py")[name]
            blocks = [dict(line=start, end=end, column=column,
                           nodes=[["text", node] if isinstance(node, str) else node for node in nodes])
                      for start, end, *group in doc["rows"] for column, *nodes in group]
            self.assertEqual(len(blocks), doc["blocks"])
            self.assertEqual(blocks, expected["blocks"])
            self.assertEqual(self.invoke("--render-only", name)["rendered"][name], doc)
        before.write_text("bad report")
        self.assertNotIn("rendered", self.invoke("report", "--proof", tool="review.py", code=1))
        self.invoke("--render-only", "../test.md", code=2)
        self.invoke("--render-only", "README.md", "--outline", code=2)

    def test_readable_preserves_groups_nodes_and_source_lines(self):
        import subprocess
        self.task.f.write("README.md", "字面 ⟨=假标记⟩，`1 < 2` [链接](#a)\n")
        for tool, args in [("acceptance.py", ["--also", "README.md"]),
                           ("review.py", ["report", "--proof", "--also", "design-doc/index.md"])]:
            raw = self.invoke(*args, tool=tool)
            proc = subprocess.run(["sh", self.installed/"scripts/run", "--no-install", tool, *args,
                                   "--root", ".", "--readable"], check=True, text=True, capture_output=True,
                                  cwd=self.root, env=self.task.f.env)
            parts = iter(proc.stdout.splitlines())
            groups, docs = raw.pop("groups", []), raw.pop("rendered")
            self.assertEqual(json.loads(next(parts)), raw)
            self.assertEqual([json.loads(next(parts)) for _ in groups], groups)
            for name, doc in docs.items():
                self.assertEqual(json.loads(next(parts))["document"], name)
                count = 0
                for start, end, *cells in doc["rows"]:
                    line, *shown = next(parts).split("\t")
                    self.assertEqual(line, str(start) if start == end else f"{start}-{end}")
                    self.assertEqual(len(shown), len(cells))
                    count += len(shown)
                self.assertEqual(count, doc["blocks"])
            self.assertEqual(list(parts), [])
            if tool == "acceptance.py":
                self.assertIn(r"\u27e8=假标记\u27e9", proc.stdout)
                self.assertIn("⟨=1 < 2⟩ ⟨link_open:#a⟩链接⟨link_close⟩", proc.stdout)

    def test_one_inventory_and_bound_decisions(self):
        args = ("--also", "README.md")
        full = self.invoke(*args)
        brief = self.invoke(*args, "--outline")
        self.assertEqual(list(full.pop("rendered")), brief.pop("readback_required"))
        self.assertEqual(full, brief)
        ids = [r[0] for group in full["groups"] for r in group["rows"]]
        self.assertEqual(len(set(ids)), sum(full["counts"].values()))
        decisions = dict(inventory_sha256=full["inventory_sha256"],
                         decisions=[[ids, "未核实", "模拟交接，未取得业务证据"]])
        path = self.task.f.write("build/decisions.json", json.dumps(decisions))
        self.assertFalse(self.invoke("--decisions", path)["unaccounted"])
        decisions["decisions"][0][0].pop()
        path.write_text(json.dumps(decisions))
        self.assertEqual(len(self.invoke("--decisions", path, code=1)["unaccounted"]), 1)
        self.task.f.write("new.py", "change")
        self.invoke("--decisions", path, code=2)

    def test_wide_pages_keep_all_units(self):
        self.task.f.write("component.py", "value = 12345\n"*5400)
        def collect(wide):
            result = self.invoke("prepare", "--initial", "--expect", "检查完整变更", *wide, tool="review.py")
            data = {}
            while True:
                for records in result["page"].values():
                    for unit in records:
                        self.assertNotIn(unit["id"], data)
                        data[unit["id"]] = unit
                if "continue_with" not in result:
                    break
                self.assertEqual(result["continue_with"][-1], result["from_unit"])
                result = self.invoke(*result["continue_with"], *wide, tool="review.py")
            self.assertEqual(len(data), result["units"])
            return data
        self.assertEqual(collect([]), collect(["--wide"]))


class Replay(unittest.TestCase):
    def test_compare_two_replays_requires_matching_input_and_separate_sessions(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source, old, new = (root/name for name in ("source", "previous", "current"))
            records = {}
            for folder, tokens in ((old, 40), (new, 30)):
                usage = dict(input_tokens=tokens, cached_input_tokens=20, output_tokens=3)
                events = [dict(type="thread.started", thread_id=folder.name),
                          dict(type="turn.completed", usage=usage)]
                write(folder/"validator/events.jsonl", "".join(json.dumps(row)+"\n" for row in events))
                records[folder] = dict(input_sha256="same", model=replay.bench.MODEL, effort="high",
                                       skill_sha256=folder.name, usage=dict(usage, tools={}), elapsed=1)

            def checked(folder, stage):
                return records[folder.parent], [True, True, True]

            with patch.object(replay, "verify_source", return_value="same") as verify, \
                    patch.object(replay.flow, "checked", checked), \
                    patch.object(replay.flow, "artifact_check", return_value=dict(format_ok=True)):
                result = replay.assess(source, new, old)
                self.assertTrue(result["baseline"]["passed"] and result["replay"]["passed"])
                self.assertEqual(result["change_percent"]["uncached_input_tokens"], -50)
                self.assertNotIn("estimated_cost", result["baseline"]["usage"])
                priced = replay.assess(source, new, old, [2, 1, 10])
                self.assertEqual(priced["baseline"]["usage"]["estimated_cost"], (20*2 + 20 + 30)/1e6)
                self.assertEqual(priced["replay"]["usage"]["estimated_cost"], (10*2 + 20 + 30)/1e6)
                self.assertIsNone(replay.assess(source, new, old, [0, 0, 0])["change_percent"]["estimated_cost"])
                for invalid in ([1, 2], [float("nan"), 1, 3], [0, 2, -1]):
                    with self.assertRaisesRegex(ValueError, "prices"):
                        replay.assess(source, new, old, invalid)
                with self.assertRaisesRegex(ValueError, "distinct"):
                    replay.assess(source, new, new)
                verify.side_effect = lambda folder: "different" if folder == old else "same"
                with self.assertRaisesRegex(ValueError, "snapshot"):
                    replay.assess(source, new, old)
                verify.side_effect = None
                records[old]["effort"] = "low"
                with self.assertRaisesRegex(ValueError, "model"):
                    replay.assess(source, new, old)
                records[old]["effort"] = "high"
                path = old/"validator/events.jsonl"
                path.write_text(path.read_text().replace("previous", "current"))
                with self.assertRaisesRegex(ValueError, "session"):
                    replay.assess(source, new, old)
                records[old]["usage"]["input_tokens"] += 1
                with self.assertRaisesRegex(ValueError, "usage"):
                    replay.assess(source, new, old)

    def test_no_leaked_prior_solution(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            source = base/"old"
            project = source/"developer/project"
            write(project/"README.md", replay.flow.REQUEST)
            write(project/".gitignore", "/build/\n__pycache__/\n")
            write(project/replay.flow.DESIGN, "Design")
            write(project/"tests/outbox/unit/test_example.py", "assert True")
            write(project/"build/a.log", "1 test")
            write(source/"validator/project/tests/test-report.md", "SECRET")
            write(source/"developer/observed.json", dict(stage="developer", outside=[], ok=True, unchanged=True,
                  project_sha256=replay.flow.digest(project)))
            grades = replay.flow.template("developer")
            grades[0].update(passed=True, why="fixture", evidence=["project/tests/outbox/unit/test_example.py:1",
                                                                "project/build/a.log:1"])
            write(source/"developer/grades.json", grades)
            def simulate(repo, prompt, folder, timeout):
                self.assertFalse((repo/"tests/test-report.md").exists())
                self.assertFalse((repo/"grades.json").exists())
                self.assertEqual(replay.flow.digest(repo), replay.flow.digest(project))
                self.assertNotIn("SECRET", prompt)
                return dict(ok=True, exit=0, usage={}, elapsed=2)
            with patch.object(replay.bench, "OUTPUT", base), patch.object(replay.bench, "execute", simulate), \
                    patch.object(replay.flow, "artifact_check", return_value=dict(format_ok=True)):
                self.assertTrue(replay.replay(source, 5))
                (project/"README.md").write_text("drift")
                with self.assertRaises(ValueError):
                    replay.replay(source, 5)


if __name__ == "__main__":
    unittest.main()
