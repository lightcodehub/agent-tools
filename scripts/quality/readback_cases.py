"""Check source-bound readback against actual Markdown in disposable projects."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from engineering_cases import SCRIPTS

sys.path.insert(0, str(SCRIPTS))
import acceptance
import review_readback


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
