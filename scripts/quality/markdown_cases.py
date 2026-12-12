#!/usr/bin/env python3
"""Self-contained checks for audit groups 02, 03, 14, 19 and 21.
Run with Python 3.11+ and markdown-it-py in the repository root.
All fixture files live under a temporary directory removed on exit.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path.cwd()
A = ROOT / "plugins/designer/skills/architect/scripts"
D = ROOT / "plugins/engineer/skills/developer/scripts"
V = ROOT / "plugins/inspector/skills/validator/scripts"
sys.path.insert(0, str(A))
import table_headers as parser

DEPENDENCY = """# 模块：甲

## 1. 模块概述

输入包含 `<!--`。

### 1.1 依赖说明

#### 后端

| 依赖模块 | 预期用途 | 关联接口或类型 |
| :-- | :-: | --: |
| [乙](../b/index.md) | 写入金额 | [`put`](../b/index.md#put) |
"""
MODULE = """# 模块：甲

## 3. 功能行为与接口

<a id="put"></a>

### 3.1 写入

## 8. 测试设计

### 8.2 测试用例

| 用例编号 | 测试场景 | 输入 | 预期结果 | 类型 | 状态 |
| --- | --- | --- | --- | --- | --- |
| | [写入](#put) | | | | |
| `a-UT-001` | 写入 | 一笔订单 | 写入成功 | 正常 | ⏳ 待实现 |

### 8.3 测试文件与数据

| 文件 | 用途 |
| --- | --- |
| `tests/a/unit/orders.py` | 订单写入 |

## 10. 验收标准

| 对应需求 | 验收条件 | 验证方法 | 状态 |
| --- | --- | --- | --- |
| 下单 | [写入](#put)完成 | `a-UT-001` | ⏳ 待实现 |
"""
LABELS = ["规范依据与检查", "命名与接口风格", "类型与数据约定", "错误处理",
          "资源与执行", "配置与依赖使用", "日志", "注释与接口说明"]


def standards(labels):
    return ("| 规范项 | 项目约定或有效引用 | 适用范围与核验方式 |\n| --- | --- | --- |\n"
            + "".join(f"| {name} | 项目规范 | 接口核验 |\n" for name in labels))


INDEX = """# 总设计

### 3.1 模块与代码组织

| 模块标识 | 职责摘要 |
| :-: | --- |
| [`a`](./a/index.md) | 管理订单 |

## 5. 公共开发与验证约定

### 5.1 代码规范

""" + standards(LABELS) + """
## 6. 风险与待确认事项

### 6.1 风险与应对

未发现影响总体方案或跨模块实施的风险。

### 6.2 跨模块未决问题

没有跨模块未决问题。
"""
HEADER = """| 用例编号 | 测试用例 | 类型 | 测试文件 | 测试名称 | 结果 | 耗时 | 备注 |
| --- | --- | --- | --- | --- | --- | --- | --- |
"""
REPORT = """# 测试报告

## A. 单元测试

### A.1 执行摘要

| 指标 | 数量 |
| --- | --: |
| 模块数 | 1 |
| 测试实例数 | 1 |
| 通过 | 1 |
| 失败 | 0 |
| 跳过 | 0 |
| 未实现 | 0 |
| 未运行 | 0 |
| 通过率 | 100% |

### A.2 模块汇总

| 模块 | 总数 | 通过 | 失败 | 跳过 | 未实现 | 未运行 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [a](../design-doc/a/index.md) | 1 | 1 | 0 | 0 | 0 | 0 | PASS |

### A.3 测试结果

#### A.3.1 a

- 用例定义：[a](../design-doc/a/index.md#82-测试用例)

""" + HEADER + """| `a-UT-001` | 写入 | 正常 | `tests/a/unit/orders.py` | `case<!--` | PASS | 1 ms | — |

""" + HEADER.replace("---", ":-:", 1) + """| `a-UT-999` | 读取 | 正常 | `tests/a/unit/orders.py` | `case2` | FAIL | 1 ms | — |

## E. 代码与测试审查

| 问题 | 严重程度 | 触发条件 | 要求与影响 | 是否阻断 | 处理与复核 |
| --- | --- | --- | --- | --- | --- |
| 无 | — | — | — | — | — |

## F. 本次技术验收

| 验收项 | 验证方法与证据 | 结果 | 未满足项 | 责任归属 |
| --- | --- | --- | --- | --- |
| [写入](../design-doc/a/index.md#put) | `a-UT-001` | PASS | 无 | — |
"""


class MarkdownChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.design = self.base / "design-doc"
        self.module = self.design / "a/index.md"
        self.index = self.design / "index.md"
        self.report = self.base / "tests/test-report.md"
        for file, source in ((self.module, MODULE), (self.index, INDEX), (self.report, REPORT),
                             (self.design / "b/index.md", "# 乙\n\n## Put\n")):
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text(source, encoding="utf-8")

    def command(self, script, *args, expected=0, fallback=False):
        cmd = [sys.executable, "-B"] + (["-S"] if fallback else []) + [str(script), *map(str, args)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, expected, p.stderr or p.stdout)
        return p.stdout

    def tables(self, kind, path, expected=0, fallback=False):
        script = V if kind == "report" else A
        return json.loads(self.command(script / "table_headers.py", "--kind", kind, path,
                                       expected=expected, fallback=fallback))

    def test_duplicate_scripts(self):
        self.assertIsNotNone(parser.MarkdownIt, "Use an interpreter with markdown-it-py installed")
        for owner in (D, V):
            self.assertEqual((A / "read_section.py").read_bytes(), (owner / "read_section.py").read_bytes())
        self.assertEqual((A / "table_headers.py").read_bytes(), (V / "table_headers.py").read_bytes())

    def test_alignment_and_source_rows(self):
        for sep in ("-", "---", ":-", ":-:", "-:", ":--", "--:"):
            with self.subTest(separator=sep):
                source = DEPENDENCY.replace(":-:", sep)
                tokens = parser.parse_markdown(source)
                issues = []
                headings, tables = parser.scan(source, tokens, issues=issues)
                self.assertFalse(issues)
                self.assertEqual(len(headings), 4)
                self.assertEqual(len(tables), 1)
                rendered = [t.map[0]+1 for t in tokens if t.type == "tr_open"]
                self.assertEqual([tables[0]["line"], *(n for n, _ in tables[0]["rows"])], rendered)
                self.assertEqual(tables[0]["links"][rendered[-1]][2], [("put", "../b/index.md#put")])

    def test_inventory_snapshot(self):
        for source in (DEPENDENCY, DEPENDENCY.replace(":-:", "---").replace("`<!--`", "普通值")):
            self.module.write_text(source, encoding="utf-8")
            inv = json.loads(self.command(A / "audit_design.py", "--root", self.design,
                                          "--file", "a/index.md", "--view", "inventory"))
            doc = inv["documents"]["a/index.md"]
            self.assertEqual(len(doc["headings"]), 4)
            self.assertEqual(len(doc["contracts"]), 1)
            self.assertTrue(inv["snapshot"]["sha256"]["b/index.md"])

    def test_second_table_fail_and_literal(self):
        for source in (REPORT, REPORT.replace(":-:", "---").replace("case<!--", "case")):
            self.report.write_text(source, encoding="utf-8")
            result = json.loads(self.command(V / "report_evidence.py", self.report, expected=1))
            self.assertEqual(result["rows"]["A"], {"PASS": 1, "FAIL": 1})
            self.assertTrue(any(i.get("case") == "a-UT-999" for i in result["issues"]))
            self.assertTrue(any(i.get("detail") == 2 for i in result["issues"]))

    def test_bad_separator_width_or_truncation(self):
        for source in (DEPENDENCY.replace(":-:", "::"), DEPENDENCY.replace(":-: | ", ""),
                       DEPENDENCY.replace("写入金额 |", "写入金额 | x |"),
                       DEPENDENCY + "\n<!-- real\n## hidden", DEPENDENCY + "\n```\n## hidden"):
            issues = []
            parser.scan(source, issues=issues)
            self.assertTrue(issues, source)

    def test_comments_and_document_links(self):
        text = ("# 甲\n字面值 ``<!--``，示例 `[伪](#fake)` <!-- 真实\n注释 --> [乙](#b)\n\n"
                "<!--\n## 不可见\n[假](#fake)\n-->\n\n```md\n## 代码\n```\n"
                "## 结尾\n\n[`put`][ref]\n\n[ref]: ../b/index.md#put\n")
        tokens = parser.parse_markdown(text)
        lines = dict(parser.visible_lines(text, tokens))
        self.assertIn("``<!--``", lines[2])
        self.assertNotIn("真实", lines[2])
        self.assertNotIn(6, lines)
        self.assertNotIn(11, lines)
        self.assertEqual(list(parser.document_links(tokens)), [(3, "乙", "#b"), (15, "put", "../b/index.md#put")])
        self.assertEqual([h["title"] for h in parser.scan(text)[0]], ["甲", "结尾"])

    def test_no_risk(self):
        self.assertFalse(self.tables("design-index", self.index)["issues"])
        for bad in ("", "风险待核实。", "<!-- 无风险。 -->", "`无风险`", "无风险。仍需评估。"):
            self.index.write_text(INDEX.replace("未发现影响总体方案或跨模块实施的风险。", bad), encoding="utf-8")
            result = parser.check(self.index, "design-index")
            self.assertTrue(any(i.get("section") == "6.1" for i in result["issues"]))

    def test_standard_names_and_order(self):
        ordered = standards(LABELS)
        self.index.write_text(INDEX.replace("| 日志 |", "| **日志** |"))
        for fallback in (False, True):
            result = self.tables("design-index", self.index, fallback=fallback)
            self.assertIn("5.1", result["checked"])
            self.assertFalse(result["issues"])
        for labels in (LABELS[:-1], LABELS + ["日志"], [LABELS[1], *LABELS[1:]],
                       [LABELS[1], LABELS[0], *LABELS[2:]], ["编码依据", *LABELS[1:]]):
            with self.subTest(labels=labels):
                self.index.write_text(INDEX.replace(ordered, standards(labels)))
                result = parser.check(self.index, "design-index")
                errors = [i for i in result["issues"] if i.get("column") == "规范项"]
                self.assertEqual(len(errors), 1, result)
                self.assertEqual(errors[0]["expected"], LABELS)
                self.assertEqual(errors[0]["actual"], labels)
                self.assertGreater(errors[0]["line"], 0)
        self.assertTrue(self.tables("design-index", self.index, fallback=True, expected=1)["issues"])

    def test_one_required_standards_table(self):
        ordered = standards(LABELS)
        for source in (INDEX.replace("### 5.1 代码规范\n\n" + ordered, ""),
                       INDEX.replace(ordered, "无特殊规范。"),
                       INDEX.replace(ordered, ordered + "\n" + ordered),
                       INDEX.replace("规范项 |", "项目 |"),
                       INDEX.replace("日志 | 项目规范", "日志 | ")):
            with self.subTest(document=source):
                self.index.write_text(source)
                issues = parser.check(self.index, "design-index")["issues"]
                self.assertTrue(any(i.get("section") == "5.1" for i in issues), issues)

    def test_template_feature_and_signature_scope(self):
        args = A / "read_section.py", "--root", A.parent, "assets/design-module.md"
        headings = json.loads(self.command(*args))["sections"]
        feature = next(h for h in headings if h["heading"].startswith("3.1"))
        self.assertEqual(feature["level"], 3)
        self.assertRegex(feature["heading"], r"^3\.1\s+\S")
        children = [h for h in headings if h["level"] == 4 and feature["start"] < h["start"] <= feature["end"]]
        self.assertEqual([h["heading"] for h in children[-2:]], ["行为规则", "验证关联"])
        signature = children[0]
        self.assertTrue(signature["aliases"])
        api = self.command(*args, "--anchor", signature["aliases"][0])
        self.assertIn("**错误**", api)
        self.assertNotIn("**处理规则**", api)
        self.assertNotIn("**失败行为**", api)
        feature_text = self.command(*args, "--anchor", feature["aliases"][0])
        for label in ("**处理规则**", "**失败行为**", "#### 验证关联"):
            self.assertIn(label, feature_text)

    def test_group_header(self):
        self.assertFalse(self.tables("design-module", self.module)["issues"])
        for invalid in ("| | `[写入](#put)` | | | | |", "| | [写入](#missing) | | | | |",
                        "| [a-UT-001](#put) | | | | | |", "| | | | | | |"):
            self.module.write_text(MODULE.replace("| | [写入](#put) | | | | |", invalid), encoding="utf-8")
            self.assertTrue(parser.check(self.module, "design-module")["issues"])

    def test_atx_boundaries_and_labels(self):
        self.index.write_text("## [`create`](#put)\nKEEP\n##\nOMIT\n## [create](#put)\nTHIRD\n", encoding="utf-8")
        for role in (A, D, V):
            args = role / "read_section.py", "--root", self.design, "index.md"
            headings = json.loads(self.command(*args, fallback=True))["sections"]
            self.assertEqual([h["anchor"] for h in headings], ["create", "", "create-1"])
            self.assertEqual(headings[0]["end"], 2)
            out = self.command(*args, "--anchor", "create", fallback=True)
            self.assertIn("KEEP", out)
            self.assertNotIn("OMIT", out)

    def test_module_entry(self):
        (self.design / "a/misc.md").write_text("# 其他")
        for link in ("a", "`[a](a/index.md)`", "![a](a/index.md)", "[a](a/index.md#put)",
                     "[a](missing/index.md)", "[a](a/misc.md)", "[a](https://example.org/index.md)",
                     "[a](http://[bad)", "a [详情](a/index.md)"):
            with self.subTest(link=link):
                self.index.write_text(INDEX.replace("[`a`](./a/index.md)", link), encoding="utf-8")
                self.assertTrue(any(i.get("column") == "模块标识" for i in parser.check(self.index, "design-index")["issues"]))
        self.index.write_text(INDEX.replace("[`a`](./a/index.md)", "[`a`][entry]") + "\n[entry]: a/index.md\n")
        self.assertFalse(parser.check(self.index, "design-index")["issues"])

    def test_real_report_link(self):
        self.assertFalse(self.tables("report", self.report)["issues"])
        real = "[写入](../design-doc/a/index.md#put)"
        self.report.write_text(REPORT.replace(real, "`" + real + "`"))
        result = self.tables("report", self.report, expected=1)
        self.assertTrue(any(i.get("column") == "验收项" for i in result["issues"]))

    def test_standard_library_fallback(self):
        result = self.tables("report", self.report, fallback=True)
        self.assertFalse(result["issues"])
        self.assertTrue(result["review"])
        result = json.loads(self.command(V / "report_evidence.py", self.report, expected=1, fallback=True))
        self.assertEqual(result["rows"]["A"]["FAIL"], 1)
        self.assertTrue(result["review"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
