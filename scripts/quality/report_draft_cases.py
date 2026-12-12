"""Render and inspect a report from isolated validator executions."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import preflight_cases as projects

SCRIPTS = Path(__file__).resolve().parents[2] / "plugins/inspector/skills/validator/scripts"


class Draft(unittest.TestCase):
    def setUp(self):
        self.project = projects.Preflight()
        self.project.setUp()
        self.addCleanup(self.project.doCleanups)
        self.root = self.project.root
        self.project.fixture.write(it=True)
        self.project.write("tests/订单/integration/test_entry.py", """import unittest

class Entry(unittest.TestCase):
    def test_failure(self):
        self.fail("not for the report")
""")

    def run_tests(self, integration=False, role="validator"):
        folder = "integration" if integration else "unit"
        return self.project.cli("--role", role, "--module", "订单", "--", sys.executable, "-B", "-m", "unittest",
                                "discover", "-s", f"tests/订单/{folder}", "-v", command="test_run.py",
                                code=int(integration))["receipt"]

    def render(self, *args, code=0):
        before = self.project.fixture.report.read_bytes()
        result = subprocess.run(["sh", SCRIPTS/"run", "--no-install", "report_draft.py", "--root", self.root, *args],
                                cwd=self.root.parent, env=self.project.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(before, self.project.fixture.report.read_bytes())
        return result.stdout

    def test_scenario_preserves_operators(self):
        path = self.project.fixture.module
        original = path.read_text()
        expression = "1 < 2 且 3 > 2，5 * 3 = 15"
        self.assertIn("[示例](#create)", original)
        path.write_text(original.replace("[示例](#create)", f"[{expression}](#create)"))
        rec = self.run_tests()
        mapping = self.project.write("build/map.json", json.dumps(
            {"cases": {"订单-UT-001": ["test_order.Order.test_total"]}}))
        self.assertIn(expression, self.render("--ut", rec, "--map", str(mapping)))

    def test_round_trip(self):
        ut, it = self.run_tests(), self.run_tests(True)
        mapping = {"cases": {"订单-UT-001": ["test_order.Order.test_total"],
                             "订单-IT-001": ["test_entry.Entry.test_failure"]}}
        path = self.project.write("build/tests/runs/local/artifacts/links.json", json.dumps(mapping))
        text = self.render("--ut", ut, "--it", it, "--map", str(path))
        for field in ("草稿", "订单-UT-001", "订单-IT-001", "test_entry.Entry.test_failure", "test_order.Order.test_total",
                      "| 通过 | 已知 1 |", "| 失败 | 已知 1 |", "| 技术验收 | 待核", "| 集成状态 | FAIL |",
                      "| 单元状态 | INCOMPLETE |", "#### B.3.1 订单", "### B.4 失败详情", "- 失败位置：",
                      "| 命令 | 工作目录 | 测试类别 | 测试范围 | 退出码 | 执行结果与归因 |", "unittest discover"):
            self.assertIn(field, text)
        self.assertNotIn("not for the report", text)
        self.assertNotIn("PASS / FAIL", text)
        self.assertEqual([line[3] for line in text.splitlines() if line.startswith("## ")], list("报ABCDEF"))

    def test_unmapped_and_rejected_runs(self):
        ut = self.run_tests()
        text = self.render("--ut", ut)
        self.assertIn("待核用例编号", text)
        self.assertIn("模块未知", text)
        self.assertNotIn("不适用，已确认无集成", text)
        self.render("--ut", ut, "--it", ut, code=2)
        self.render("--ut", self.run_tests(role="developer"), code=2)
        self.project.write("src/订单/order.py", "total = 2\n")
        self.render("--ut", ut, code=2)

    def test_compact_draft_with_same_candidate_handoff(self):
        self.project.fixture.write()
        self.project.write("README.md", "示例")
        (self.root/"tests/订单/integration/test_entry.py").unlink()
        mapping = self.project.write("build/map.json", json.dumps(
            {"cases": {"订单-UT-001": ["test_order.Order.test_total"]}}))
        developer = self.run_tests(role="developer")
        record = self.project.cli("--request", "README.md", "--receipt", developer, "--map", mapping,
                                  command="handoff.py")["handoff"]
        ut = self.run_tests()
        output = Path(ut).with_name("draft.md")
        args = ("--ut", ut, "--map", record, "--no-it", "--output", output)
        summary = json.loads(self.render(*args))
        self.assertEqual(summary["draft"], output.as_posix())
        self.assertEqual((summary["unmapped_instances"], summary["missing_cases"]), (0, 0))
        body = (self.root/output).read_text()
        self.assertNotIn("## B.", body)
        self.assertNotIn("B.0", body)
        self.assertNotIn(Path(developer).parent.parent.name, body)
        self.assertIn("| 集成状态 | 不适用 |", body)
        self.assertIn("| 单元状态 | INCOMPLETE |", body)
        self.assertIn("| 技术验收 | 待核", body)
        self.assertIn("| `订单-UT-001` | `示例` | 边界 |", body)
        self.assertIn("| `tests/订单/unit/test_order.py` | `test_order.Order.test_total` | PASS |", body)
        self.assertIn("草稿", body.splitlines()[int(summary["pending_lines"]["草稿"])-1])
        self.render(*args, code=2)
        self.assertEqual(body, (self.root/output).read_text())
        handoff = self.root/record
        original = handoff.read_bytes()
        handoff.write_text(json.dumps(dict(json.loads(original), coverage={})))
        self.render("--ut", ut, "--map", record, code=2)
        handoff.write_bytes(original)
        self.project.write("README.md", "另一版本")
        self.render("--ut", self.run_tests(), "--map", record, code=2)

    def test_no_it_conflicts_and_output_boundary(self):
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", "--it", ut, code=2)
        self.render("--ut", ut, "--no-it", code=2)
        self.project.fixture.write()
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", code=2)
        folder = (self.root/ut).parent
        alias = folder.parent.parent/"alias"
        alias.symlink_to(folder.parent)
        (folder/"linked.md").symlink_to(self.root/"elsewhere.md")
        for invalid in ("tests/new.md", "build/draft.md", folder/"linked.md", alias/"artifacts/draft.md",
                        folder/"../draft.md", folder/"untrusted.py", self.root.parent/"draft.md"):
            self.render("--ut", ut, "--output", invalid, code=2)
            self.assertFalse((self.root/invalid).exists())
        result = json.loads(self.render("--ut", ut, "--output", folder/"draft.md"))
        self.assertEqual(result["unmapped_instances"], 1)
        self.assertIn("订单-UT-001", result["first_missing"])
        self.assertIn("B.3", result["pending_lines"])

    def test_design_only_it_and_unignored_output(self):
        (self.root/"tests/订单/integration/test_entry.py").unlink()
        self.project.write(".gitignore", "/build/tests/runs/*/artifacts/*\n!draft.md\n/build/tests/runs/*/data/\n")
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", code=2)
        path = Path(ut).with_name("draft.md")
        self.render("--ut", ut, "--output", path, code=2)
        self.assertFalse((self.root/path).exists())


if __name__ == "__main__":
    unittest.main()
