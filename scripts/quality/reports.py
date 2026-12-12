"""Report accounting probes. Each fixture lives in a fresh consumer project."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path("plugins/inspector/skills/validator/scripts").resolve()))
from report_evidence import check


DESIGN = """# 模块：订单

### 3.1 引用

| 用例编号 | 相关 |
| --- | --- |
| 订单-UT-999 | 外部 |

### 8.2 测试用例

#### 分组

| 用例编号 | 测试场景 |
| --- | --- |
| 订单-UT-001 | 正常 |

### 8.4 项目内集成验证

| 用例编号 | 场景与输入 |
| --- | --- |
| 订单-IT-001 | 发布 |
"""

HEADER = """## A. 单元测试

### A.1 执行摘要

| 指标 | 数量 |
| --- | --- |
| 模块数 | 1 |
| 测试实例数 | 1 |
| 通过 | 1 |
| 通过率 | 100% |

### A.2 模块汇总

| 模块 | 总数 | 通过 | 失败 | 状态 |
| --- | --- | --- | --- | --- |
| [订单](../design-doc/orders/index.md) | 1 | 1 | 0 | PASS |

### A.3 测试结果

#### A.3.1 订单

- 用例定义：[订单](../design-doc/orders/index.md#82-测试用例)

| 用例编号 | 测试文件 | 测试名称 | 结果 | 备注 |
| :-: | --- | --- | --- | --- |
"""
ROW = "| 订单-UT-001 | a.py | case | PASS | — |\n"


class Reports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.report = root / "tests/test-report.md"
        self.report.parent.mkdir()
        design = root / "design-doc/orders/index.md"
        design.parent.mkdir(parents=True)
        design.write_text(DESIGN, encoding="utf-8")

    def read(self, rows=ROW, header=HEADER):
        self.report.write_text(header + rows, encoding="utf-8")
        return check(self.report)

    def test_authentic_section(self):
        result = self.read(ROW.replace("001", "999"), HEADER.replace("82-测试用例", "31-引用"))
        self.assertTrue(result["issues"])
        self.assertEqual(self.read(ROW.replace("001", "001[2]"))["issues"], [])
        self.assertTrue(self.read(ROW.replace("UT", "IT"))["review"])

    def test_extra(self):
        row = ROW.replace("订单-UT-001", "legacy-UT-123").replace("—", "设计外补充用例")
        result = self.read(row)
        self.assertEqual((result["links"], result["rows"]["A"]["PASS"]), (0, 1))
        self.assertFalse(result["issues"] or result["review"])
        linked = row.replace("legacy-UT-123", "[legacy-UT-123](other.md#L3)")
        self.assertTrue(self.read(linked)["review"])

    def test_summary_fields(self):
        self.assertFalse(self.read()["issues"] or self.read()["review"])
        for a, b in [("100%", "0%"), ("模块数 | 1", "模块数 | 2"),
                     ("通过 | 1", "通过 | `9`"), ("1 | 1 | 0", "1 | 2 | 0")]:
            with self.subTest(field=a):
                self.assertTrue(self.read(header=HEADER.replace(a, b))["issues"])

    def test_only_declared_parent_is_excluded(self):
        child = ROW.replace("case", "case/1")
        result = self.read(ROW.replace("—", "父级事件，不计入末级统计") + child)
        self.assertEqual(len(result["excluded_parents"]), 1)
        self.assertFalse(result["review"] or result["issues"])
        for note in ("非父级事件，不计入复测", "父级失败不计入", "—"):
            result = self.read(ROW.replace("—", note) + child)
            self.assertEqual(result["rows"]["A"]["PASS"], 2)
            self.assertTrue(result["review"] and result["issues"])

    def test_status_and_explicit_design_links(self):
        header = HEADER.replace("1 | 1 | 0 | PASS", "1 | 0 | 1 | INCOMPLETE")
        output = self.read(ROW.replace("PASS", "FAIL"), header)
        self.assertTrue(any("状态" in row["problem"] for row in output["issues"]))
        wrong = ROW.replace("001", "999").replace("—", "设计外补充用例？否，必测")
        self.assertTrue(self.read(wrong)["issues"])
        self.assertTrue(self.read(ROW.replace("订单-UT-001", "[订单-UT-001][missing]"))["review"])

    def test_second_table_does_not_disappear(self):
        rows = ROW + "\n" + HEADER.split("用例定义：")[-1].split("\n\n")[-1]
        result = self.read(rows + ROW.replace("PASS", "FAIL").replace("case", "other"))
        self.assertEqual(result["rows"]["A"]["FAIL"], 1)
        self.assertTrue(result["issues"])


if __name__ == "__main__":
    unittest.main()
