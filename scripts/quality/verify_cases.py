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


def implemented(text):
    """The developer has completed §9 before handing off to a read-only reviewer."""
    before, rest = text.split("## 9. ", 1)
    steps, after = rest.split("## 10. ", 1)
    before = before.replace("实施时间: —", "实施时间: 2026-12-01")
    steps = steps.replace("⏳ 待实现", "✅ 已完成 (2026-12-01)")
    return before + "## 9. " + steps + "## 10. " + after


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
        module = self.project.fixture.module
        module.write_text(implemented(module.read_text()))
        self.facts["fields"]["状态回写"] = "按本次结果回写模块及用例状态，保留实施记录"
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

    def update_status(self):
        design = self.root/"design-doc/订单/index.md"
        text = design.read_text()
        before, section = text.split("## 9. ", 1)
        plan, acceptance = section.split("## 10. ", 1)
        before = before.replace("模块状态: ⏳ 待实现", "模块状态: ✅ 已完成")
        before = before.replace("⏳ 待实现", "✅ 已完成 (自测日期未知)")
        acceptance = acceptance.replace("⏳ 待实现", "✅ 已完成")
        design.write_text(before + "## 9. " + plan + "## 10. " + acceptance)
        return design

    def test_preview_is_bound_and_shows_changes_even_without_also(self):
        first, count = self.start()
        context = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        self.assertIn("H1 ", context)
        normal = json.loads(self.cli("test", *COMMAND))
        body = self.submission(context)
        body["report"]["history"] = [[1, "先前验证", "应通过，仅核实历史"]]
        submit = [*self.finish, "--readback", "--ut", normal["receipt"], "--no-negative", "本夹具仅演练状态回写"]
        text = self.cli(*submit, data=body)
        self.assertIn('"tracked_build":{"count":0}', context)
        self.assertIn("先前验证", text)
        self.assertIn("⟨=订单-UT-001⟩", text)
        args = ["check", self.session, "--since", text.split()[-1]]
        self.report.write_bytes((self.folder/"report-draft.md").read_bytes())
        self.cli(*args[:-1], "stale", code=2)
        missing = self.cli(*args, code=1)
        self.assertEqual(len(json.loads(missing.splitlines()[0])["status_gaps"]), 3)
        design = self.update_status()
        checked = self.cli(*args)
        self.assertNotIn("先前验证", checked)
        self.assertIn("模块状态: ✅ 已完成", checked)
        self.assertIn('"shown":0', checked)
        self.assertEqual(json.loads(checked.splitlines()[0])["changed_designs"], ["design-doc/订单/index.md"])
        self.report.write_text(self.report.read_text().replace("先前验证", "核实历史回执"))
        self.assertIn("核实历史回执", self.cli(*args))
        # Keep the initial assessment in place even if a caller tries to move the draft
        # and submission out of the way to regenerate them after a wording correction.
        files = [self.folder/name for name in ("submission.json", "report-draft.md")]
        for file in files:
            file.rename(file.with_suffix(".bak"))
        self.assertIn("本轮已完成对账", self.cli(*submit, data=body, code=2))
        for file in files:
            file.with_suffix(".bak").rename(file)
        receipt = self.folder/"receipts/integration.json"
        saved = receipt.read_bytes()
        receipt.write_text("{}")
        self.assertIn("evidence changed", self.cli(*args, code=2))
        receipt.write_bytes(saved)
        original = design.read_text()
        design.write_text(original.replace("实施时间: 2026-12-01", "实施时间: 2026-12-02"))
        self.assertIn("implementation date", self.cli(*args, code=2))
        design.write_text(original)
        (self.root/self.prior).write_text("{}")
        self.cli(*args, code=2)

    def test_final_rows_must_match_the_sealed_review_in_both_readback_modes(self):
        self.source.write_text("total = 1  # 订单金额" + "说明"*40 + "\n# 金额单位为元\n")
        design = self.project.fixture.module
        text = design.read_text()
        row = next(line for line in text.splitlines() if line.startswith("| 示例 | [示例](#create)示例 |"))
        manual = row.replace("| 示例 |", "| 金额单位 |", 1).replace("`订单-UT-001`", "人工核对源码单位")
        design.write_text(text.replace(row, row+"\n"+manual))
        first, count = self.start()
        pages = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        negative = json.loads(self.cli("negative", *COMMAND, data=[FAULT]))
        normal = json.loads(self.cli("test", *COMMAND))
        submit = [*self.finish, "--readback", "--negative", negative["receipt"], "--ut", normal["receipt"]]
        body = self.submission(pages)
        body["report"]["history"] = [[1, "先前验证", "应通过，仅核实历史"]]
        body["report"]["criteria"]["订单"].append(["PASS", "源码第 2 行已核实金额单位为元"])
        body["report"]["fields"]["公共代码规范"] = "订单模块第一行注释过长，属非阻断排版问题。"
        self.assertIn("问题表", self.cli(*submit, data=body, code=2))
        self.assertFalse((self.folder/"closed.json").exists())
        body["findings"] = [[FAULT[1], 1, "低", False, "检查源码注释", "行宽超标", "首行超过 80 字符", "开发者折行"]]
        observation = body["report"]["criteria"]["订单"][-1]
        saved = observation[1]
        observation[1] = "FAIL"
        self.assertIn("验收结果不一致", self.cli(*submit, data=body, code=2))
        self.assertFalse((self.folder/"closed.json").exists())
        observation[1] = saved
        preview = self.cli(*submit, data=body)
        self.update_status()
        draft = (self.folder/"report-draft.md").read_text()
        edited = draft.replace("先前验证", "历史自测").replace("已核实金额单位为元", "已核实金额单位为元。")
        # Removing the E row must also fail without a prose cue to the omitted finding.
        edited = edited.replace("属非阻断排版问题", "建议折行")
        lines = edited.splitlines()
        c = next(l for l in lines if l.startswith("| 本轮负向 |"))
        e = next(l for l in lines if l.startswith("| [integration.1]("))
        f = next(l for l in lines if l.startswith("| [`金额单位`]("))
        auto = next(l for l in lines if l.startswith("| [`示例`]("))
        for opts in ([], ["--since", preview.split()[-1]]):
            args = ["check", self.session, *opts]
            self.report.write_text(edited)
            self.cli(*args)
            for original, changed in (
                (c, ""), (c, c+"\n"+c),
                (e, "| 无 | — | — | — | — | — |"), (e, e.replace("低", "中")),
                (e, e.replace("行宽超标", "运行失败")), (e, e.replace("检查源码注释", "运行程序")),
                (e, e.replace("#L1", "#L2")), (e, e.replace("integration.1", "integration.2")),
                (f, ""), (f, f.replace("金额单位", "订单数量", 1)),
                (f, f.replace("金额单位为元", "金额单位为分")),
                (f, auto), (auto, auto.replace("订单-UT-001", "订单-UT-002")),
            ):
                with self.subTest(since=bool(opts), original=original[:12], changed=changed[:60]):
                    self.assertNotEqual(original, changed)
                    self.report.write_text(edited.replace(original, changed))
                    issues = json.loads(self.cli(*args, code=1).splitlines()[0])["issues"]
                    self.assertTrue(any(i.get("line") and i.get("rule") and i.get("detail") for i in issues))

    def test_active_checks_require_separate_evidence_and_recheck_probe(self):
        design = self.root/"design-doc/订单/index.md"
        design.write_text(design.read_text().replace("[示例](#create)示例",
                          "[示例](#create)金额丢失精度时拒绝提交"))
        first, count = self.start()
        pages = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        self.assertIn('R1 "订单"', pages)
        self.assertIn('R2 "订单"', pages)
        fault = ["R2 错误总数", *FAULT[1:]]
        negative = json.loads(self.cli("negative", "--jobs", "2", *COMMAND, "-k", "{test}", data=[fault]))
        normal = json.loads(self.cli("test", *COMMAND))
        args = [*self.finish, "--negative", negative["receipt"], "--ut", normal["receipt"]]
        body = self.submission(pages)
        body["counterexamples"] = []
        self.assertIn("unresolved active checks", self.cli(*args, data=body, code=2))
        self.assertFalse((self.folder/"closed.json").exists())
        probe = self.folder/"probe.log"
        probe.write_text("合成测试数据，拒绝路径未写入")
        body["risks"] = [["R1", "probe", probe.name, "合成探针对照，拒绝后无写入"]]
        result = json.loads(self.cli(*args, data=body))
        self.assertEqual(result["active"]["dispositions"], {"variant": 1, "probe": 1})
        draft = (self.root/result["draft"]).read_text()
        self.assertNotIn("{test}", draft)
        self.assertIn("-k test_order.Order.test_total", draft)
        self.report.write_text(draft)
        self.update_status()
        final = self.cli("check", self.session)
        self.assertEqual(json.loads(final.splitlines()[0])["active"], result["active"])
        probe.write_text("已替换")
        self.assertIn("evidence changed", self.cli("check", self.session, code=2))

    def test_handoff_selectors_stop_a_bad_batch_before_starting_any_test(self):
        self.project.write("README.md", "示例\n")
        rec = self.project.cli("--role", "developer", *COMMAND, command="test_run.py")
        sent = self.project.cli("--receipt", rec["receipt"], "--request", "README.md",
                                "--map", self.mapping, command="handoff.py")
        self.start()
        args = ["negative", "--session", self.session, *COMMAND, "-k", "{test}"]
        runs = self.root/"build/tests/runs"
        before = set(runs.iterdir())
        short = ["核实错误名称", *FAULT[1:4], FAULT[4][:-2], FAULT[5]]
        msg = self.cli(*args, data=[FAULT, short], code=2)
        self.assertIn("No tests started", msg)
        self.assertIn(FAULT[4], msg)
        self.assertEqual(before, set(runs.iterdir()))
        alias = [*FAULT[:4], "订单-UT-001", FAULT[5]]
        result = json.loads(self.cli(*args, data=[alias]))
        self.assertEqual(result["results"][0]["test"], FAULT[4])
        self.assertEqual(result["status"], "DETECTED")
        (self.root/sent["handoff"]).write_text("{}")
        self.assertIn("handoff changed", self.cli(*args, data=[alias], code=2))

    def test_complete_independent_run_and_bound_evidence(self):
        self.project.write("notes.txt", "long line " * 1700)
        self.project.write("skills/orders/SKILL.md", "# 接入说明\n\n使用 `orders.total`。\n")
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
        path = self.root/normal["receipt"]
        raw = path.read_bytes()
        rec = json.loads(raw)
        for change, problem in ((dict(command="python -m unittest other"), "command differs"),
                                (dict(environment=dict(rec["environment"], python="0.0.0")), "observed python")):
            path.write_text(json.dumps(dict(rec, **change)))
            self.assertIn(problem, self.cli(*args, data=body, code=2))
            self.assertFalse((self.folder/"closed.json").exists())
        path.write_bytes(raw)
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
        self.update_status()
        checked = self.cli("check", self.session, "--also", "design-doc/订单/index.md")
        self.assertTrue(json.loads(checked.splitlines()[0])["format_ok"])
        note = "skills/orders/SKILL.md"
        checked = self.cli("check", self.session, "--also", note, "--also", note)
        header = json.loads(checked.splitlines()[0])
        self.assertEqual(header["readback_only"], [note])
        self.assertNotIn(note, header["documents"])
        self.assertEqual(checked.count("⟨=orders.total⟩"), 1)
        for invalid in ("notes.txt", "build/ignored.md", "../outside.md"):
            self.cli("check", self.session, "--also", invalid, code=2)
        self.assertIn("本轮已完成对账", self.cli(*args, data=body, code=2))
        path = self.folder/"design-decisions.json"
        path.write_text("{}", encoding="utf-8")
        self.assertIn("evidence changed", self.cli("check", self.session, code=2))

    def test_incomplete_implementation_is_visible_and_cannot_seal_pass(self):
        design = self.project.fixture.module
        text = design.read_text().replace("✅ 已完成 (2026-12-01)", "🔄 待迭代")
        self.assertIn("🔄 待迭代", text)
        design.write_text(text)
        first, count = self.start()
        pages = first + "".join(self.cli("read", self.session, str(i)) for i in range(2, count+1))
        self.assertIn("§9 未完成，交 developer", pages)
        normal = json.loads(self.cli("test", *COMMAND))
        args = [*self.finish, "--ut", normal["receipt"], "--no-negative", "仅核实步骤"]
        body = self.submission(pages)
        self.assertIn("§9 未完成", self.cli(*args, data=body, code=2))
        self.assertFalse((self.folder/"closed.json").exists())
        self.assertFalse((self.folder/"report-draft.md").exists())
        self.assertEqual(design.read_text(), text)
        body["report"]["fields"]["技术验收"] = "INCOMPLETE"
        body["report"]["criteria"]["订单"] = [["INCOMPLETE", "实施步骤未完成", "尚待迭代", "developer"]]
        self.cli(*args, data=body, code=1)
        self.assertTrue((self.folder/"closed.json").is_file())
        self.assertIn("| 技术验收 | INCOMPLETE |", (self.folder/"report-draft.md").read_text())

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
