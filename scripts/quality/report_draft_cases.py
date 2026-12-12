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


if __name__ == "__main__":
    unittest.main()
