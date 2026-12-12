"""Run from repository root with python -B. No archived audit fixtures required."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPTS = Path("plugins")
AUDIT = SCRIPTS / "designer/skills/architect/scripts/audit_design.py"
REVIEW = SCRIPTS / "inspector/skills/validator/scripts/contract_review.py"

DEPENDENCY = """# 模块：app

## 1. 模块概述

### 1.1 依赖说明

#### 后端

| 依赖模块 | 预期用途 | 关联接口或类型 |
| --- | :-: | --- |
| [svc](../svc/index.md) | [读取](../svc/index.md#run) | [`run`](../svc/index.md#run)、[`stop`][entry]、[run][entry] |

[entry]: ../svc/index.md#run
"""
POLICY = """# 测试项目

## 5. 公共开发与验证约定

### 5.2 测试约定

| 项目 | 约定或有效引用 |
| --- | --- |
| 框架与配置 | 项目自带 |
"""


class Contracts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "design-doc"
        self.inventory = self.root.parent / "inventory.json"
        self.decisions = self.root.parent / "decisions.json"
        self.save("svc/index.md", "# 服务\n\n## Run\n\n允许负金额。\n")
        self.save("../src/app.py", "svc.run()\n")

    def save(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def cli(self, script, *args, code=0, site=True):
        cmd = [sys.executable, "-B"] + ([] if site else ["-S"])
        result = subprocess.run([*cmd, script, "--root", self.root, *args], capture_output=True, text=True)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout[:2000])
        return result.stdout if code != 2 else result.stderr

    def audit(self, text, name="app/index.md", all_files=False, site=True):
        self.save(name, text)
        scope = ["--all"] if all_files else ["--file", name]
        raw = self.cli(AUDIT, "--view", "inventory", *scope, site=site)
        self.inventory.write_text(raw, encoding="utf-8")
        return json.loads(raw)

    def review(self, view="summary", *args, code=0):
        return self.cli(REVIEW, "--inventory", self.inventory, "--view", view, *args, code=code)

    def decide(self, decisions, view="bindings", code=0):
        digest = json.loads(self.review())["inventory_sha256"]
        self.decisions.write_text(json.dumps(dict(inventory_sha256=digest, decisions=decisions)), encoding="utf-8")
        return self.review(view, "--decisions", self.decisions, code=code)

    def test_nested_dependency_same_anchor_and_mixed_columns(self):
        inv = self.audit(DEPENDENCY)
        doc = inv["documents"]["app/index.md"]
        self.assertEqual(doc["contracts"][0]["section"], "1.1 依赖说明")
        self.assertIn("svc/index.md", inv["snapshot"]["sha256"])
        row = json.loads(self.review("bindings", "--consumer", "app=src"))
        self.assertEqual([t["label"] for t in row["targets"]], ["run", "stop"])
        self.assertEqual(row["targets"][0]["caller_candidates"], ["src/app.py:1"])
        self.assertFalse(row["targets"][1]["caller_candidates"])
        self.assertTrue(all("同一目标" in t["review"] for t in row["targets"]))
        self.assertEqual(json.loads(self.decide([], code=1))["unaccounted"], [row["id"]])

    def test_header_only_dependency_and_code_link(self):
        self.audit("""# 模块：app

## 后端

| 预期用途 | 关联接口或类型 | 依赖模块 |
| --- | --- | --- |
| 调度 | `[fake](../svc/index.md#run)` | [svc](../svc/index.md) |
""")
        item = json.loads(self.review("bindings"))
        self.assertEqual(item["purpose"], "调度")
        self.assertEqual(item["targets"], [])
        self.assertIn("review", item)

    def test_changed_prose_target_invalidates_snapshot(self):
        for text in ("委托[调用](../svc/index.md#run)", "委托[调用][r]\n\n[r]: ../svc/index.md#run",
                     "委托[调用](../svc/index.md)"):
            with self.subTest(text=text):
                self.save("svc/index.md", "# 服务\n\n## Run\n\n允许负金额。\n")
                inv = self.audit("# 模块：app\n\n" + text)
                self.assertEqual(list(inv["documents"]), ["app/index.md"])
                self.assertIn("svc/index.md", inv["snapshot"]["sha256"])
                self.review()
                self.save("svc/index.md", "# 服务\n\n## Run\n\n禁止负金额。\n")
                self.assertIn("changed", self.review(code=2))

    def test_retargeted_link_invalidates_snapshot(self):
        self.save("other/index.md", "# 其他\n\n## Run\n")
        link = self.root / "alias"
        link.symlink_to("svc", target_is_directory=True)
        self.audit("[运行](../alias/index.md#run)")
        self.review()
        link.unlink()
        link.symlink_to("other", target_is_directory=True)
        self.assertIn("target changed", self.review(code=2))

    def test_unresolved_and_missing_target_review(self):
        self.save("../outside.md", "# 目录外\n")
        inv = self.audit("[外部](../../outside.md#test) [缺失](../missing.md#test) [错锚](../svc/index.md#error)")
        hashes = inv["snapshot"]["sha256"]
        self.assertEqual(set(hashes), {"app/index.md", "svc/index.md", "missing.md"})
        self.assertIsNone(hashes["missing.md"])
        doc = inv["documents"]["app/index.md"]
        self.assertEqual(len(doc["format"]["verify_unresolved_locator"]), 3)
        self.review()
        self.save("missing.md", "# 已添加\n")
        self.assertIn("changed", self.review(code=2))

    def test_old_snapshot_requires_regeneration(self):
        inv = self.audit(DEPENDENCY)
        inv["snapshot"].pop("version")
        self.inventory.write_text(json.dumps(inv), encoding="utf-8")
        self.assertIn("regenerate", self.review(code=2))

    def test_malformed_links_and_literals(self):
        text = """# 模块：app

示例 `[字面值](http://[bad)` 和 `[引用](../svc/index.md#run)`。
[坏链接](http://[bad) 和 [合法](https://[::1]/ok)
[错端口](https://localhost:99999/)
[错路径](../svc/%00.md#run)

```
[示例](http://[bad)
```
"""
        for all_files in (False, True):
            inv = self.audit(text, all_files=all_files)
            doc = inv["documents"]["app/index.md"]
            self.assertEqual([i["line"] for i in doc["object_findings"] if i["rule"] == "链接地址无效"], [4, 5, 6])
            self.assertEqual({item["line"] for item in doc["locators"]}, {4, 5, 6})
            if not all_files:
                self.assertNotIn("svc/index.md", inv["snapshot"]["sha256"])
            self.review()
        self.audit(DEPENDENCY.replace("../svc/index.md#run", "http://[bad"))
        self.assertTrue(json.loads(self.review("bindings"))["targets"][0]["review"])

    def test_policy_hints_are_independent(self):
        cleanup = "| 运行与数据管理 | 按[数据规则](./data.md)清理本轮用例数据。 |\n"
        keep = "| 产物保留与清理 | 本轮日志归档至 artifacts，保留至复验结束，随后由维护者清理。 |\n"
        both = {"临时数据清理依据", "产物保留依据"}
        for body, expected in [
            ("", both),
            (cleanup, {"产物保留依据"}),
            (cleanup + "| 产物保留与清理 | 归档目录保留日志。 |\n", {"产物保留依据"}),
            (cleanup + "| 产物保留与清理 | [数据规则](./data.md) |\n", {"产物保留依据"}),
            (cleanup + "| 产物保留与清理 | 日志保留 7 天。 |\n", {"产物保留依据"}),
            (keep, {"临时数据清理依据"}),
            (cleanup + keep, set()),
            (cleanup + keep.replace("至复验结束", " 7 天"), set()),
        ]:
            with self.subTest(body=body):
                doc = self.audit(POLICY + body, "index.md")["documents"]["index.md"]
                self.assertEqual({i["rule"] for i in doc["object_findings"]} & both, expected)

    def test_unicode_mixed_case_ids_and_parameters(self):
        self.save("订单/index.md", "# 订单\n\n## 8. 测试\n\n### 8.2 测试用例\n")
        inv = self.audit("""# 模块：app

需回归 `订单-UT-001[负值]`、`order-IT-002/zero`、`业务.auth-2-UT-003`。

本模块 `app-UT-001`，无效 `app-IT-001X`，过滤器 `pytest -k 其他-UT-002`。

[`订单-UT-001`](../订单/index.md#82-测试用例)
""")
        checks = [i for i in inv["documents"]["app/index.md"]["object_findings"] if i["rule"] == "跨模块用例定义待核实"]
        self.assertEqual({i["line"] for i in checks}, {3})
        self.assertEqual({i["detail"].split("：")[0] for i in checks}, {"订单-UT", "order-IT", "业务.auth-2-UT"})

    def test_unrecognized_scenario_column_remains_reviewable(self):
        self.audit("""# 模块：app

## 8. 测试设计

### 8.2 单元用例

| 用例编号 | 用例场景 |
| --- | --- |
| `app-UT-001` | 查询 |
""")
        row = json.loads(self.review("cases"))
        self.assertEqual(row["case"], "app-UT-001")
        self.assertIn("review", row)
        self.assertEqual(json.loads(self.decide([], "cases", code=1))["unaccounted"], [row["id"]])

    def test_evidence_locations(self):
        self.audit(DEPENDENCY)
        row = json.loads(self.review("bindings"))
        item = dict(items=[row["id"]], status="符合", basis="调用与声明一致")
        for bad in (None, "", "  ", [" "], [], ["src/app.py:1", ""], [1], {}, True):
            with self.subTest(bad=bad):
                self.assertIn("evidence", self.decide([dict(item, evidence=bad)], code=2))
        for good in ("src/app.py:1", ["src/app.py:1", "svc/index.md#run"]):
            self.assertEqual(json.loads(self.decide([dict(item, evidence=good)]))["reviewed"], {"符合": 1})
        self.assertIn("evidence", self.decide([dict(item, status="偏差", evidence=[""])], code=2))
        self.assertEqual(json.loads(self.decide([dict(item, status="未核实")]))["reviewed"], {"未核实": 1})

    def test_missing_parser_discloses_limit(self):
        inv = self.audit(DEPENDENCY, site=False)
        doc = inv["documents"]["app/index.md"]
        self.assertFalse(doc["rendering"]["parser"])
        self.assertTrue(any(i["rule"] == "表格待核实" for i in doc["object_findings"]))


if __name__ == "__main__":
    unittest.main()
