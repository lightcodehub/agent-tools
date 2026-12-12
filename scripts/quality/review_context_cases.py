"""Check the evidence projection against actual worktree and rendering records, offline."""
import json
import re
import sys
import unittest

import engineering_cases

sys.path.insert(0, str(engineering_cases.SCRIPTS))
import review_context


def decoded(value):
    """Read the projection independently of the formatter, retaining every node boundary."""
    for token in re.findall(r"⟨[^⟩]*⟩|[^⟨⟩]+", value):
        kind = "text"
        if token.startswith("⟨="):
            kind, token = "code_inline", token[2:-1]
        elif token.startswith("⟨"):
            kind, _, token = token[1:-1].partition(":")
        text = json.loads('"' + token + '"')
        yield text if kind == "text" else [kind, text]


def readback(lines):
    docs = {}
    for line in lines:
        if line.startswith("文档 "):
            name = json.JSONDecoder().raw_decode(line[3:])[0]
            rows = docs.setdefault(name, [])
        match = re.match(r"^(?:\+(?:#{1,6} |> |\|)?)?R(\d+)(?:-(\d+))?\t", line)
        if match:
            start, end = match.groups()
            row = [int(start), int(end or start)]
            for cell in line[match.end():].split("\t"):
                column = re.match(r"^(\d+):", cell)
                value = cell[column.end():] if column else cell
                row.append([int(column[1]) if column else None, *decoded(value)])
            rows.append(row)
    return {name: sorted(rows, key=lambda r: r[:2]) for name, rows in docs.items()}


class Context(unittest.TestCase):
    def setUp(self):
        self.task = engineering_cases.Engineering()
        self.task.setUp()
        self.addCleanup(self.task.doCleanups)
        self.f = self.task.f

    def inspect(self, *args):
        prepared = self.task.invoke("review.py", "prepare", "--initial", "--expect", "独立检查", "--root", ".")
        patches, result = {}, prepared
        while True:
            for batch, units in result.get("page", {}).items():
                patches.setdefault(batch, []).extend(units)
            if "continue_with" not in result:
                break
            result = self.task.invoke("review.py", *result["continue_with"], "--root", ".")
        inspection = self.task.invoke("acceptance.py", "--root", ".", *args)
        return prepared, patches, inspection

    def test_all_decisions_units_annotations_and_links(self):
        source = """# 新增

**类型** [`send(x)`](#anchor) 与 `left < right`

| 入口 | 结果 |
| --- | --- |
| [验证](../README.md) | `only_once` |

特殊字面 ⟨=不是代码⟩，&amp; *强调*
多行文本

```python
assert fence_remains
```

a_b.c"""
        self.f.write("docs/use.md", source)
        self.f.write("src/订单/order.py", "total = 11\n")
        self.f.git("add", "src")
        self.f.write("src/订单/order.py", "total = 22\n")
        (self.f.root/"tests/订单/unit/test_order.py").unlink()
        prepared, patches, inspection = self.inspect("--also", "docs/use.md")
        inspection["handoff"] = dict(verified=False, missing_cases=["仍未映射"], manual=["待人工确认"],
                                     requests={"7": ["design-doc/index.md:33"]}, matched={"case": ["test.id"]})
        out = list(review_context.lines(prepared, patches, inspection))
        text = "\n".join(out)
        self.assertEqual(text.splitlines(), out)
        self.assertEqual(text.count("#短号@行"), 1)
        self.assertIn("待人工确认", text)
        self.assertIn("仍未映射", text)
        self.assertIn('requests "7" ["design-doc/index.md:33"]', text)
        self.assertIn('matched "case" ["test.id"]', text)
        self.assertNotIn('"decisions"', text)
        self.assertIn('1\t+total = 11', out)
        self.assertIn('1\t+total = 22', out)
        self.assertIn('1\t-total = 1', out)
        self.assertIn('1\t-import unittest', out)
        self.assertIn('13\t+assert fence_remains', out)
        self.assertIn('9\t+特殊字面 ⟨=不是代码⟩，&amp; *强调*', out)
        self.assertIn('R9-10\t' + r'特殊字面 \u27e8=不是代码\u27e9，⟨text_special:&⟩ ⟨em_open⟩强调⟨em_close⟩⟨softbreak⟩多行文本', out)
        self.assertIn('+|R7\t1:⟨link_open:../README.md⟩验证⟨link_close⟩\t2:⟨=only_once⟩', out)
        self.assertIn('⟨link_open:#anchor⟩⟨=send(x)⟩⟨link_close⟩', text)
        self.assertEqual(text.count("send(x)"), 1)
        self.assertIn(r"\ No newline at end of file", text)
        for key in ("risk", "hints", "expect", "questions", "findings"):
            self.assertEqual(json.loads(out[1])[key], prepared[key])
        for batch, units in patches.items():
            for unit in units:
                self.assertEqual(text.count(batch+" "+unit["id"]+" "), 1)
        numbers = re.findall(r"^#(\d+)@(\d+) (\S+)", text, re.M)
        expected = [(str(n), str(line), group["kind"]) for group in inspection["groups"]
                    for n, line, *_ in group["rows"]]
        self.assertCountEqual(numbers, expected)
        # All blocks including unchanged design, not just the new Markdown.
        self.assertEqual(readback(out), {name: doc["rows"] for name, doc in inspection["rendered"].items()})
        for doc in inspection["rendered"].values():
            for problem in doc["review"]:
                self.assertIn("渲染疑点 " + review_context.compact(problem), out)

    def test_shared_cues_do_not_hide_exceptions_and_bindings(self):
        groups = [
            dict(kind="反例·失败恢复", shared={"cues": ["先核实已生效动作"], "case_lines": [101, 103]},
                 columns=["n", "line", "text"], rows=[[2, 10, "成功后重试"], [6, 15, "失败后重试"]]),
            dict(kind="契约行", shared={"binding": {"caller_candidates": ["src/use.py:17"]},
                 "links": [{"href": "api.md#send"}]}, columns=["n", "line"], rows=[[3, 12]]),
            dict(kind="条件", shared={"text": "额外解释"}, columns=["n", "line"], rows=[[4, 13]]),
        ]
        visible = "\n".join(review_context.questions(groups, {13: "仅当完成时允许重试"}))
        for value in ("#2@10", "#6@15", "先核实已生效动作", "[101,103]", "成功后重试", "失败后重试",
                      "#3@12", "src/use.py:17", "api.md#send", "#4@13", "额外解释"):
            self.assertIn(value, visible)
        self.assertEqual(visible.count("先核实已生效动作"), 1)

    def test_cross_page_source_and_bad_coverage(self):
        long_line = "a"*50000
        self.f.write("engine.py", f"before()\n{long_line}\nafter()\n")
        prepared, patches, inspection = self.inspect()
        self.assertIn("continue_with", prepared)
        out = list(review_context.lines(prepared, patches, inspection))
        self.assertIn("3\t+after()", out)
        fragments = [line.partition("\t")[2] for line in out if line.startswith(("2…\t", "2\t"))]
        self.assertIn("+" + long_line, "".join(fragments))
        with self.assertRaisesRegex(ValueError, "patch unit"):
            list(review_context.lines(prepared, prepared["page"], inspection))
        groups = inspection["groups"]
        removed = groups.pop()
        with self.assertRaisesRegex(ValueError, "design review"):
            list(review_context.lines(prepared, patches, inspection))
        groups.append(removed)
        next(iter(inspection["rendered"].values()))["rows"].pop()
        with self.assertRaisesRegex(ValueError, "rendered blocks"):
            list(review_context.lines(prepared, patches, inspection))

    def test_modified_mismatched_and_staged_markdown(self):
        index = self.f.fixture.index
        old = index.read_text().splitlines()[0]
        index.write_text(index.read_text().replace(old, "# 新标题", 1))
        self.f.write("example.md", "暂存版\n")
        self.f.git("add", "example.md")
        self.f.write("example.md", "新文件\n")
        prepared, patches, inspection = self.inspect("--also", "example.md")
        out = list(review_context.lines(prepared, patches, inspection))
        for required in ("1\t-" + old, "1\t+# 新标题", "R1\t新标题", "1\t+暂存版", "+R1\t新文件"):
            self.assertIn(required, out)
        inspection["rendered"]["example.md"]["sha256"] = "stale"
        out = list(review_context.lines(prepared, patches, inspection))
        self.assertIn("1\t+新文件", out)
        self.assertIn("R1\t新文件", out)
        self.assertNotIn("+R1\t新文件", out)


if __name__ == "__main__":
    unittest.main()
