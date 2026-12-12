"""Run the installed validator entry point against a disposable order project."""
import json
import re
import subprocess
import sys
import unittest

import report_draft_cases as samples


COMMAND = ["--module", "订单", "--", sys.executable, "-B", "-m", "unittest",
           "discover", "-s", "tests/订单/unit", "-v"]
FAULT = ["错误总数", "src/订单/order.py", "total = 1", "total = 2", "test_order.Order.test_total", "2 != 1"]


class Verify(unittest.TestCase):
    def setUp(self):
        fixture = samples.Draft()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root = fixture.root
        self.project = fixture.project
        self.report = self.project.fixture.report
        self.source = self.project.write(FAULT[1], "total = 1  # 订单金额\n")
        # This creates a real, passing validator receipt *before* start on the same candidate.
        args, self.facts = fixture.reviewed()
        self.before = self.report.read_bytes()
        self.prior = args[1]
        self.mapping = args[-1]
        del self.facts["fields"]["审查完成情况"]
        del self.facts["issues"]

    def cli(self, *args, data=None, code=0):
        result = subprocess.run(["sh", samples.SCRIPTS/"run", "--no-install", "verify.py", *args],
                                cwd=self.root, env=self.project.env, text=True, capture_output=True, timeout=30,
                                input=json.dumps(data) if data is not None else "")
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout[:800])
        return result.stderr if code == 2 else result.stdout

    def start(self):
        page = self.cli("start", "--expect", "订单总额须为 1，改为 2 时断言失败")
        self.session, total = re.match(r"session=([0-9a-f]{32}) page=1/(\d+)", page).groups()
        self.folder = self.root/"build/tests/runs"/self.session/"artifacts"
        self.finish = ["finish", self.session, "--no-it", "--map", self.mapping]
        return page, int(total)

    def submission(self, pages):
        units = re.findall(r"(?m)^b\d+ (u\d+)", pages)
        ids = [int(num) for num in re.findall(r"(?m)^#(\d+)@", pages)]
        self.assertTrue(units and ids)
        return dict(units=[[units, "金额仍为一", "实现与设计已对照"]], basis="总数契约",
                    evidence="订单入口和断言", findings=[],
                    counterexamples=[["错误总数", "断言失败", "checked", "test_total 检出"]],
                    decisions=[[ids, "符合", "核对订单金额", "测试导入与断言"]], report=self.facts)

    def test_complete_independent_run_and_bound_evidence(self):
        self.project.write("notes.txt", "long line " * 1700)
        self.project.write("skills/orders/SKILL.md", "# 接入说明\n\n使用 `total`。\n")
        self.project.write("build/ignored.md", "内部草稿")
        first, count = self.start()
        self.assertGreater(count, 1)
        negative = json.loads(self.cli("negative", *COMMAND, data=[FAULT]))
        normal = json.loads(self.cli("test", *COMMAND))
        proofs = ["--ut", normal["receipt"], "--negative", negative["receipt"]]
        args = [*self.finish, *proofs]
        partial = dict(units=[], findings=[], basis="", evidence="", counterexamples=[], decisions=[], report={})
        self.assertIn("read page 2", self.cli(*args, data=partial, code=2))
        pages = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        body = self.submission(pages)
        for omission in (dict(decisions=[]), dict(units=[]), dict(report=dict(self.facts, complete=[]))):
            self.cli(*args, data=dict(body, **omission), code=2)
            self.assertFalse((self.folder/"result.json").exists())
        incomplete = dict(self.facts, criteria={"订单": [["INCOMPLETE", "未验证", "金额缺口", "订单模块"]]})
        self.assertIn("§10", self.cli(*args, data=dict(body, report=incomplete), code=2))
        self.assertIn("mappings", self.cli("finish", self.session, "--no-it", *proofs, data=body, code=2))
        self.assertFalse((self.folder/"report-draft.md").exists())
        summary = json.loads(self.cli(*args, data=body))
        self.assertEqual(summary["negative_checks"], 1)
        self.assertEqual(summary["pending_lines"], [])
        self.assertTrue(summary["changes"]["coverage_complete"])
        self.assertEqual(self.before, self.report.read_bytes())
        draft = (self.root/summary["draft"]).read_text(encoding="utf-8")
        self.assertIn("| 技术验收 | PASS |", draft)
        self.assertIn("错误总数", draft)
        self.assertIn(normal["run_id"], draft)
        self.report.write_text(draft, encoding="utf-8")
        checked = self.cli("check", self.session, "--also", "design-doc/订单/index.md")
        self.assertTrue(json.loads(checked.splitlines()[0])["format_ok"])
        note = "skills/orders/SKILL.md"
        checked = self.cli("check", self.session, "--also", note, "--also", note)
        header = json.loads(checked.splitlines()[0])
        self.assertEqual(header["readback_only"], [note])
        self.assertNotIn(note, header["documents"])
        self.assertEqual(checked.count("⟨=total⟩"), 1)
        for invalid in ("notes.txt", "build/ignored.md", "../outside.md"):
            self.cli("check", self.session, "--also", invalid, code=2)
        self.cli(*args, data=body, code=2)
        path = self.folder/"design-decisions.json"
        path.write_text("{}", encoding="utf-8")
        self.assertIn("evidence changed", self.cli("check", self.session, code=2))

    def test_prior_run_and_missing_counterproof_do_not_approve(self):
        first, count = self.start()
        pages = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        body = self.submission(pages)
        args = [*self.finish, "--ut", self.prior]
        self.assertIn("negative", self.cli(*args, data=body, code=2))
        self.assertIn("after start", self.cli(*args, "--no-negative", "仅排版", data=body, code=2))
        self.assertFalse((self.folder/"report-draft.md").exists())
        self.assertEqual(self.before, self.report.read_bytes())

    def test_changed_inputs_and_role_override_are_rejected(self):
        self.start()
        for flag in ("--role=developer", "--phase=negative", "--rol=developer"):
            self.assertIn("normal validator", self.cli("test", flag, *COMMAND, code=2))
        page = self.folder/"context-1.json"
        page.write_text('{"body":"edited"}', encoding="utf-8")
        self.assertIn("context changed", self.cli("read", self.session, "1", code=2))
        self.source.write_text("total = 2\n", encoding="utf-8")
        self.assertIn("candidate changed", self.cli("read", self.session, "1", code=2))


if __name__ == "__main__":
    unittest.main()
