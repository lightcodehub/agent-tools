"""Rendered design IDs, scoped impact navigation, and direct cross-module references."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

AUDIT = Path("plugins/designer/skills/architect/scripts/audit_design.py")
ORDER = """# 模块：订单

## 1. 模块概述

### 1.1 依赖说明

| 依赖模块 | 预期用途 | 关联接口或类型 |
| --- | --- | --- |
| [仓库](../stock/index.md) | 预定 | [占用](../stock/index.md#reserve) |

### 1.2 调用方约束

| 调用方 | 调用约束 |
| --- | --- |
| [app](../app/index.md) | 成功后展示 |

## 3. 功能行为与接口

### 功能索引

| 功能 | API 定义 |
| --- | --- |
| [下单](#create) | [新增](#create-api) |
| [取消](#cancel) | [撤单](#cancel-api) |

<a id="create"></a>

### 3.1 下单

<a id="create-api"></a>

#### `create(item)`

#### 行为规则

失败不增加订单。

#### 验证关联

`订单-UT-009[无库存]`，`订单-UT-001`。

<a id="cancel"></a>

### 3.2 取消

<a id="cancel-api"></a>

#### `cancel(id)`

#### 验证关联

`订单-IT-002`

## 8. 测试设计

### 8.2 测试用例

#### 正常

| 用例编号 | 测试场景 | 输入 | 预期结果 | 类型 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `订单-UT-001` | [下单](#create) | 有库存 | 未扣款 | 正常 | 待实现 |

#### 异常

| 用例编号 | 测试场景 | 输入 | 预期结果 | 类型 | 状态 |
| --- | --- | --- | --- | --- | --- |
| | [下单](#create) | | | | |
| `订单-UT-009` | 无库存 | 库存为空 | 不增加订单 | 异常 | 待实现 |

### 8.4 项目内集成验证

| 用例编号 | 场景与输入 | 预期结果 | 状态 |
| --- | --- | --- | --- |
| `订单-IT-002` | [取消](#cancel) | 已取消 | 待实现 |

## 9. 实施计划

| 步骤 | 实施内容 | 前置条件 | 完成条件 | 状态 |
| --- | --- | --- | --- | --- |
| 1 | [下单](#create) | 无 | `订单-UT-001`、`订单-UT-009/无库存` | 待实现 |
| 2 | [取消](#cancel) | 无 | `订单-IT-002` | 待实现 |

## 10. 验收标准

| 对应需求 | 验收条件 | 验证方法 | 状态 |
| --- | --- | --- | --- |
| 缺货 | [下单](#create)不得写入 | `订单-UT-009` | 待测试 |
| 可撤回 | [取消](#cancel) | `订单-IT-002` | 待测试 |
"""
APP = """# 模块：app

## 10. 验收标准

| 对应需求 | 验收条件 | 验证方法 | 状态 |
| --- | --- | --- | --- |
| 缺货 | [禁止下单](../订单/index.md#create) | [`订单-UT-009`](../订单/index.md#异常) | 待测试 |
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "design-doc"
        self.save("订单", ORDER)
        self.save("app", APP)

    def save(self, module, text):
        path = self.root / module / "index.md"
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")

    def read(self, *args, module="订单", view="impact", code=0, parser=True):
        files = ["--file", module+"/index.md"] if module else ["--all"]
        result = subprocess.run([sys.executable, "-B", *([] if parser else ["-S"]), AUDIT,
                                 "--root", self.root, *files, "--view", view, *args],
                                capture_output=True, text=True, timeout=10)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        if code != 2:
            return json.loads(result.stdout)


class Impact(Fixture):
    def test_discontinuous_and_filtered(self):
        result = self.read("--case", "订单-UT-009", module=None)
        self.assertEqual(set(result["documents"]), {"app/index.md", "订单/index.md"})
        order = result["documents"]["订单/index.md"]
        self.assertEqual([x["name"] for x in order["features"]], ["3.1 下单"])
        self.assertEqual([x[1] for x in order["features"][0]["entries"]], ["create(item)"])
        self.assertEqual(order["cases"][0]["targets"], ["#create"])
        self.assertEqual(len(order["cases"]), 1)
        for field in ("dependencies", "callers", "steps", "acceptance", "api_index"):
            self.assertEqual(len(order[field]), 1)
        self.assertEqual(order["acceptance"][0]["requirement"], "缺货")
        self.assertEqual(len(self.read()["documents"]["订单/index.md"]["cases"]), 3)
        self.assertEqual(self.read("--case", "订单-UT-002", code=1)["documents"], {})

    def test_legacy_feature_punctuation(self):
        for sep in (". ", "、"):
            self.save("订单", ORDER.replace("3.1 下单", "3.1"+sep+"下单"))
            result = self.read("--case", "订单-UT-009")["documents"]["订单/index.md"]
            self.assertEqual(result["features"][0]["entries"][0][1], "create(item)")
            self.assertEqual(len(result["api_index"]), 1)

    def test_exact_external_definition_and_scope(self):
        inv = self.read(module="app", view="inventory")
        self.assertEqual(set(inv["documents"]), {"app/index.md"})
        self.assertIn("订单/index.md", inv["snapshot"]["sha256"])
        for broken in (APP.replace("UT-009", "UT-002"), APP.replace("#异常", "#正常"),
                       APP.replace("UT-009", "IT-002"), APP.replace("#异常", "#missing"),
                       APP.replace("#异常)", "#正常) [`订单-UT-009`](../订单/index.md#异常)"),
                       APP.replace("#异常)", "#正常) [全部](../订单/index.md#82-测试用例)")):
            with self.subTest(broken=broken):
                self.save("app", broken)
                rows = self.read(module="app", code=1)["documents"]["app/index.md"]["findings"]
                self.assertIn("订单-", rows[0]["detail"])

    def test_reverse_dependencies_use_only_selected_callers(self):
        self.save("mobile", """# 模块：mobile

## 1. 模块概述

### 1.1 依赖说明

| 依赖模块 | 预期用途 | 关联接口或类型 |
| --- | --- | --- |
| [订单](../订单/index.md) | 新增 | [新增](../订单/index.md#create-api) |
""")
        args = ("--case", "订单-UT-009")
        limited = self.read(*args)["documents"]["订单/index.md"]
        self.assertNotIn("referenced_by", limited)
        broader = self.read(*args, "--file", "mobile/index.md")["documents"]
        self.assertEqual(set(broader), {"订单/index.md"})
        target = broader["订单/index.md"]["referenced_by"]
        self.assertEqual([x["file"] for x in target], ["mobile/index.md"])
        self.assertTrue(target[0]["links"][1].endswith("#create-api"))

    def test_generic_behavior_is_not_a_unique_definition(self):
        self.save("订单", ORDER.replace("[下单](#create) | 有库存", "[规则](#行为规则) | 有库存"))
        findings = self.read(code=1)["documents"]["订单/index.md"]["findings"]
        self.assertIn("定位", findings[0]["rule"])

    def test_linked_section_without_definition(self):
        self.save("订单", "# 订单\n\n## 8. 测试设计\n\n### 8.2 用例\n\n#### 异常\n")
        result = self.read(module="app", view="format", code=1)
        self.assertTrue(any(x["rule"] == "用例定义位置待核实" and "订单-UT-009" in x["detail"]
                            for x in result["app/index.md"]))

    def test_duplicate_wrong_owner_and_missing_name(self):
        self.save("订单", ORDER.replace("3.1 下单", "3.1")
                  .replace("订单-UT-001", "订单-UT-009").replace("订单-IT-002", "app-UT-001"))
        issues = self.read(code=1)["documents"]["订单/index.md"]["findings"]
        self.assertTrue({"功能标题缺少名称", "用例定义重复", "用例编号待核实"} <= {x["rule"] for x in issues})
        self.assertIn("订单-UT-009", self.read(module="app", code=1)["documents"]["app/index.md"]["findings"][0]["detail"])

    def test_inline_parameter_labels_and_abbreviated_ranges(self):
        for label in ("金额=1,商品=2", "金额=1、商品=2", "金额=1，商品=2"):
            self.save("app", APP.replace("UT-009", "UT-001["+label+"]"))
            data = self.read(module="app", code=1)["documents"]["app/index.md"]
            self.assertIn("订单-UT-001", data["findings"][0]["detail"])
        self.save("订单", ORDER+"\n`订单-UT-001~009`\n")
        self.assertIn("完整两端", self.read(code=1)["documents"]["订单/index.md"]["findings"][0]["rule"])

    def test_numeric_alias_and_list_in_code_span(self):
        self.save("订单", ORDER.replace("订单-UT-009", "订单-UT-0001") + "\n`订单-UT-001、订单-UT-003`\n")
        issues = self.read(code=1)["documents"]["订单/index.md"]["findings"]
        self.assertIn("用例数字编号重复", {item["rule"] for item in issues})
        self.assertTrue(any("订单-UT-003" in item["detail"] for item in issues))

    def test_range_does_not_renumber_or_expand_huge_spans(self):
        self.save("订单", ORDER.replace("订单-UT-009", "订单-UT-002") + "\n`订单-UT-001` 至 `订单-UT-002`\n")
        self.read()
        for span in ("吊销 `订单-UT-001` 至 `订单-UT-009`", "`订单-UT-001..订单-UT-99999999999`",
                     "`订单-UT-009` 至 `订单-UT-001`", "`订单-UT-001` 到 `订单-IT-002`"):
            self.save("订单", ORDER+"\n"+span+"\n")
            items = self.read(code=1)["documents"]["订单/index.md"]["findings"]
            self.assertIn("区间", items[0]["rule"])

    def test_exclude_examples_filters_and_hidden_text(self):
        self.save("订单", ORDER + """
`pytest -k 订单-UT-999`
<!-- `订单-UT-999` -->

```
订单-UT-999
```
""")
        self.read()
        self.save("订单", ORDER+"\n`订单-UT-999`\n")
        issues = self.read(code=1)["documents"]["订单/index.md"]["findings"]
        self.assertIn("订单-UT-999", issues[0]["detail"])

    def test_arguments_and_parser(self):
        self.read("--case", "订单", code=2)
        self.read("--case", "订单-UT-001", view="inventory", code=2)
        self.assertTrue(self.read(parser=False, code=1)["documents"]["订单/index.md"]["findings"])


if __name__ == "__main__":
    unittest.main()
