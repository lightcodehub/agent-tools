"""Check source-bound readback against actual Markdown in disposable projects."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import preflight_cases
from engineering_cases import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import acceptance
import review_readback
import run_history
from snapshot import file_sha, snapshot


class SelfTestDates(unittest.TestCase):
    def setUp(self):
        self.project = preflight_cases.Preflight()
        self.project.setUp()
        self.addCleanup(self.project.doCleanups)
        self.root = self.project.root
        self.design = self.project.fixture.module
        self.docs = {"design-doc/订单/index.md": {"kind": "design-module"}}
        self.before = self.design.read_text().replace("模块状态: ⏳ 待实现", "模块状态: ✅ 已完成")
        self.before = self.before.replace("示例 | 边界 | ⏳ 待实现 |", "示例 | 边界 | DATE |")
        self.assertIn("DATE", self.before)
        self.before = self.before.replace("⏳ 待实现", "✅ 已完成")
        self.write("🧪 待测试")

    def write(self, value):
        self.design.write_text(self.before.replace("DATE", value))

    def state(self, handoff=None):
        before = snapshot(self.root)
        history = run_history.collect(self.root)
        return dict(candidate=before, history=history,
                    self_test_dates=review_readback.self_test_dates(self.root, handoff or {}, history, before))

    def check(self, state, day, valid=True, *, matches=None):
        self.write(f"✅ 已完成 ({day})")
        gaps = list(review_readback.pending_status(self.root, self.docs, state, matches=matches))
        self.assertEqual([gap["case"] for gap in gaps], [] if valid else ["订单-UT-001"], gaps)

    def test_keep_known_date_and_prevent_fabrication_without_receipts(self):
        missing = self.state()
        self.check(missing, "自测日期未知")
        self.check(missing, "2024-02-29", False)
        known = self.state()
        self.check(known, "2024-02-29")
        self.check(known, "2024-03-01", False)
        self.check(known, "自测日期未知", False)

    def test_legacy_stored_row_can_retain_its_date_without_a_handoff(self):
        self.write("✅ 已完成 (2024-02-29)")
        name = next(iter(self.docs))
        original = review_readback.capture(self.root, name, acceptance.render(self.root, name))[0]
        state = dict(candidate=snapshot(self.root), documents={name: original})
        self.check(state, "2024-02-29")
        self.check(state, "2024-03-01", False)

    def test_preexisting_future_date_cannot_be_inherited(self):
        self.write("✅ 已完成 (2099-12-31)")
        state = self.state()
        name = next(iter(self.docs))
        original = review_readback.capture(self.root, name, acceptance.render(self.root, name))[0]
        legacy = dict(candidate=state["candidate"], documents={name: original})
        for session in (state, legacy):
            self.check(session, "2099-12-31", False)
            self.check(session, "自测日期未知")

    def test_unfinished_implementation_step_blocks_whole_pass_without_editing_it(self):
        self.write("✅ 已完成 (自测日期未知)")
        before, step = self.design.read_text().split("## 9. ", 1)
        plan, after = step.split("## 10. ", 1)
        for status in ("⏳ 待实现", "🔄 待迭代", "🧪 待测试", "✅ 已完成 (2024-02-29)"):
            with self.subTest(status=status):
                text = before+"## 9. "+plan.replace("✅ 已完成", status)+"## 10. "+after
                self.design.write_text(text)
                gaps = list(review_readback.pending_status(self.root, self.docs, self.state()))
                if status.startswith("✅"):
                    self.assertEqual(gaps, [])
                else:
                    gap, = gaps
                    self.assertEqual((gap["field"], gap["owner"], gap["status"]), ("§9 实施步骤", "developer", status))
                    self.assertIn(status, text.splitlines()[gap["line"]-1])
                self.assertEqual(self.design.read_text(), text)

    def test_sealed_mapping_recovers_same_source_date_without_handoff(self):
        command = ["--module", "订单", "--", sys.executable, "-B", "-m", "unittest",
                   "discover", "-s", "tests/订单/unit"]
        run = self.project.cli("--role", "developer", *command, command="test_run.py")
        receipt = self.root/run["receipt"]
        data = json.loads(receipt.read_text())
        data.update(started_at="2024-02-29T23:59:59+14:00", ended_at="2024-03-01T00:00:01+14:00")
        receipt.write_text(json.dumps(data))
        state = self.state()
        # The same instant can still be on February 29 in the validator's zone.
        state["started"] = "2024-02-29T10:05:00Z"
        self.assertEqual(state["self_test_dates"]["observed"], {})
        cases = {"订单-UT-001": ["test_order.Order.test_total"]}
        self.check(state, "2024-03-01", matches=cases)
        self.check(state, "自测日期未知", False, matches=cases)
        self.check(state, "2024-02-29", False, matches=cases)
        self.check(state, "自测日期未知", matches={"订单-UT-001": ["other.Order.test_total"]})
        self.check(state, "自测日期未知", matches={"订单-UT-001": ["test_order.Order.test_total", "new_case"]})
        self.check(dict(state, started="2024-02-29T09:58:00Z"), "自测日期未知", matches=cases)
        receipt.write_text(receipt.read_text()+" ")
        with self.assertRaisesRegex(ValueError, "receipt changed"):
            self.check(state, "2024-03-01", matches=cases)

    def test_retries_do_not_absorb_dates_from_a_different_source(self):
        source = self.root/"tests/订单/unit/test_order.py"
        self.project.write("tests/订单/unit/other/test_order.py", source.read_text())
        command = ["--module", "订单", "--", sys.executable, "-B", "-m", "unittest", "discover", "-s"]
        for day, folder in enumerate(("unit", "unit", "unit/other"), 1):
            run = self.project.cli("--role", "developer", *command, "tests/订单/"+folder, command="test_run.py")
            receipt = self.root/run["receipt"]
            data = json.loads(receipt.read_text())
            stamp = f"2024-01-0{day}T12:00:00+08:00"
            data.update(started_at=stamp, ended_at=stamp)
            receipt.write_text(json.dumps(data))
            if day == 2:
                retries = self.state()
        cases = {"订单-UT-001": ["test_order.Order.test_total"]}
        mixed = self.state()
        self.check(retries, "2024-01-02", matches=cases)
        self.check(mixed, "自测日期未知", matches=cases)
        self.check(mixed, "2024-01-03", False, matches=cases)

    def test_case_specific_developer_evidence_and_legacy_handoff(self):
        command = ["--module", "订单", "--", sys.executable, "-B", "-m", "unittest",
                   "discover", "-s", "tests/订单/unit"]
        receipt = self.project.cli("--role", "developer", *command, command="test_run.py")
        file = self.root / receipt["receipt"]
        data = json.loads(file.read_text())
        data.update(started_at="2026-01-01T23:59:59+08:00", ended_at="2026-01-02T00:00:03+08:00")
        file.write_text(json.dumps(data))
        self.project.cli("--role", "validator", *command, command="test_run.py")
        cases = {"订单-UT-001": ["test_order.Order.test_total"]}
        handoff = dict(verified=True, matched=cases, receipts=[receipt["receipt"]])
        state = self.state(handoff)
        self.check(state, "2026-01-02")
        self.check(state, "2026-01-01", False)
        self.check(state, "2099-01-01", False)
        self.check(state, "自测日期未知", False)
        # Legacy verification.json retained the handoff digest, but no date map.
        index = self.project.write("build/old.json", json.dumps({
            "coverage": {"matched": cases}, "receipts": {receipt["receipt"]: file_sha(file)}}))
        legacy = dict(state, handoff="build/old.json", handoff_sha256=file_sha(index))
        del legacy["self_test_dates"]
        self.check(legacy, "2026-01-02")
        self.check(legacy, "自测日期未知", False)
        file.write_text(file.read_text()+" ")
        with self.assertRaisesRegex(ValueError, "receipt changed"):
            self.check(state, "2026-01-02")


class Readback(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.name = "design-doc/订单/index.md"
        self.file = self.root/self.name
        self.file.parent.mkdir(parents=True)

    def display(self, source, prior=None):
        self.file.write_bytes(source.encode())
        doc = acceptance.render(self.root, self.name)
        state, lines = review_readback.display(self.root, self.name, doc, prior)
        summary = json.loads(lines[0])
        self.assertEqual(summary["sha256"], doc["sha256"])
        self.assertEqual(summary["review"], doc["review"])
        return state, summary, "\n".join(lines[1:])

    def test_identical_document_keeps_diagnostics_without_repeating_text(self):
        source = "# 模块\n\n`sum.plus` 或 sum.plus\n"
        first, info, content = self.display(source)
        self.assertTrue(info["review"])
        self.assertIn("⟨=sum.plus⟩", content)
        second, summary, delta = self.display(source, json.loads(json.dumps(first)))
        self.assertEqual(second, first)
        self.assertEqual(summary["shown"], 0)
        self.assertEqual(delta, "")

    def test_changed_reference_reshows_unchanged_link_source(self):
        source = "# 不变标题\n\n[入口][ref]\n\n[ref]: first.md\n"
        first, _, _ = self.display(source)
        _, info, delta = self.display(source.replace("first.md", "second.md"), first)
        self.assertEqual(info["shown"], 2)
        self.assertIn("[入口][ref]", delta)
        self.assertIn("⟨link_open:second.md⟩", delta)
        self.assertIn("[ref]: second.md", delta)
        self.assertNotIn("不变标题", delta)

    def test_raw_changes_and_continuations_survive_identical_rendering(self):
        source = "第一行\n第二行\n第三行\n\n其余\n"
        first, _, _ = self.display(source)
        _, info, delta = self.display(source.replace("第三行", "第三行  "), first)
        self.assertEqual(info["shown"], 2)
        self.assertIn('3\t"第三行  "', delta)
        self.assertIn("R1-3\t第一行⟨softbreak⟩第二行⟨softbreak⟩第三行", delta)
        self.assertNotIn("其余", delta)
        _, _, crlf = self.display(source.replace("其余\n", "其余\r\n"), first)
        self.assertIn(r'其余\r', crlf)

    def test_line_removal_replays_entire_current_document(self):
        first, info, _ = self.display("# 标题\n\n删除\n\n保留\n")
        _, summary, delta = self.display("# 标题\n\n保留\n", first)
        self.assertTrue(summary["full"])
        self.assertEqual(summary["previous_lines"], info["lines"])
        self.assertEqual(summary["shown"], summary["lines"])
        self.assertIn("标题", delta)
        self.assertIn("保留", delta)
        self.assertNotIn("删除", delta)

    def test_end_of_file_newline_is_visible_without_replaying_the_whole_report(self):
        text = "# 正文\n\n第一项\n\n最后一项"
        initial, _, _ = self.display(text)
        terminated, summary, delta = self.display(text+"\n", initial)
        self.assertTrue(summary["final_newline"])
        self.assertEqual(summary["shown"], 1)
        self.assertIn("最后一项", delta)
        self.assertNotIn("第一项", delta)
        _, summary, delta = self.display(text.replace("第一项", "新内容"), terminated)
        self.assertFalse(summary["final_newline"])
        self.assertEqual(summary["shown"], 2)
        self.assertIn("新内容", delta)
        self.assertIn("最后一项", delta)
        _, summary, _ = self.display(text+"\n\n", terminated)
        self.assertTrue(summary["full"])

    def test_validator_updates_are_distinct_from_implementation_edits(self):
        source = ("> 实施时间: 2026-12-12\n> 模块状态: 🧪 待测试\n\n## 9. 实施计划\n\n"
                  "| 步骤 | 状态 |\n| --- | --- |\n| 记录 | 🧪 待测试 |\n\n"
                  "## 10. 验收标准\n\n- 🧪 待测试\n")
        first, _, _ = self.display(source)
        edited = source.replace("模块状态: 🧪 待测试", "模块状态: ✅ 已完成").replace("- 🧪 待测试", "- ✅ 已完成")
        _, _, delta = self.display(edited, first)
        self.assertIn("✅ 已完成", delta)
        self.assertNotIn("实施计划", delta)
        for change in (edited.replace("12-12", "12-13"), edited.replace("| 🧪 待测试 |", "| ✅ 已完成 |")):
            with self.assertRaisesRegex(ValueError, "§9"):
                self.display(change, first)

    def test_cannot_reuse_stale_or_incomplete_render(self):
        self.file.write_text("正文\n", encoding="utf-8")
        doc = acceptance.render(self.root, self.name)
        for altered in (dict(doc, rows=[]), dict(doc, rows=[[0, 1, [None, "正文"]]])):
            with self.assertRaises(ValueError):
                review_readback.capture(self.root, self.name, altered)
        self.file.write_text("改动\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "document changed"):
            review_readback.display(self.root, self.name, doc)


if __name__ == "__main__":
    unittest.main()
