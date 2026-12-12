"""Verify active review planning and evidence attribution on disposable projects."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import negative_cases

sys.path.insert(0, str(negative_cases.TOOLS))
import acceptance
import active_checks as active
from snapshot import file_sha, verify_receipt
from table_headers import scan


DESIGN = """# 模块：{module}

## 3. 功能行为与接口

### 3.1 提交

#### 行为规则

**处理规则**: 有效键命中后不再调用回调。

**失败行为**: 拒绝时保持原状，失败后可重试。

#### 验证关联

不同实例隔离和不同键区别处理见 `{module}-UT-001`。

## 8. 测试设计

### 8.2 测试用例

| 用例编号 | 测试场景 | 预期结果 | 类型 | 状态 |
| --- | --- | --- | --- | --- |
| `{module}-UT-001` | 字符串子类作为输入 | 不改变原始键内容 | 边界 | 🧪 待测试 |

## 10. 验收标准

| 对应需求 | 验收条件 | 验证方法 | 状态 |
| --- | --- | --- | --- |
| 传播异常 | 回调异常按原对象传播 | `{module}-UT-001` | 🧪 待测试 |
"""


class Plan(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def plan(self, modules, files, template=DESIGN):
        docs, groups = {}, []
        for module in modules:
            name = f"design-doc/{module}/index.md"
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(template.format(module=module), encoding="utf-8")
            docs[name] = acceptance.render(self.root, name)
            groups.append(dict(kind="章节", file=module+"/index.md",
                               rows=[[i, h["line"]] for i, h in enumerate(scan(file.read_text())[0])]))
        return active.plan({"rendered": docs, "groups": groups}, {"b1": [{"path": name} for name in files]})

    def test_document_only_has_no_mandatory_faults(self):
        self.assertFalse(self.plan(["orders"], ["design-doc/orders/index.md", "README.md"]))

    def test_numbered_prose_does_not_end_a_contract_section(self):
        doc = "# 模块：{module}\n\n## 3. 行为\n\n9. 步骤说明\n\n请求失败后可重试。\n"
        risks = self.plan(["orders"], ["api.ts"], doc)
        self.assertEqual([r["topic"] for r in risks.values()], ["失败恢复"])

    def test_collaboration_features_and_integration_remain_separate(self):
        design = """# 模块：{module}

## 1. 模块概述

### 1.1 依赖说明

| 依赖模块 | 预期用途 | 关联接口或类型 |
| --- | --- | --- |
| 库存 | 拒绝缺货订单 | reserve |
| 计价 | 拒绝负数金额 | price |

### 1.2 调用方约束

| 调用方 | 调用约束 |
| --- | --- |
| 商店 | 权限校验 |

### 1.3 外部依赖

| 外部服务 | 调用接口 | 失败处理 |
| --- | --- | --- |
| 快递 | place | 超时 |

## 3. 功能行为与接口

### 3.1 预订

失败后重试。

### 3.2 撤销

失败后重试。

## 8. 测试设计

### 8.4 项目内集成验证

跨实例隔离。

## 10. 验收标准

失败后重试。
"""
        risks = self.plan(["orders", "store"], ["orders.py", "store.py"], design)
        for module in ("orders", "store"):
            rows = [entry for entry in risks.values() if entry["module"] == module]
            self.assertEqual(len(rows), 7)
            self.assertEqual([r["scope"] for r in rows if r["topic"] == "失败恢复"], ["3.1", "3.2"])
            scopes = [r["scope"].partition("@")[0] for r in rows]
            self.assertCountEqual(scopes, ["1.1", "1.1", "1.2", "1.3", "3.1", "3.2", "8.4"])
        self.assertEqual(risks, self.plan(["store", "orders"], ["store.py", "orders.py"], design))

    def test_visible_clauses_include_links_cases_and_acceptance(self):
        risks = self.plan(["orders"], ["orders.py"])
        lines = {entry["topic"]: entry["lines"] for entry in risks.values()}
        for topic, signal in (("拒绝时点", "拒绝时保持原状"), ("旧状态", "拒绝时保持原状"),
                              ("失败恢复", "失败后可重试"), ("重复副作用", "不再调用回调"),
                              ("作用域隔离", "不同实例隔离"), ("输入区分", "不同键"),
                              ("输入表示", "字符串子类"),
                              ("对象身份", "回调异常按原对象传播")):
            with self.subTest(topic=topic):
                line = next(n for n, text in enumerate(DESIGN.splitlines(), 1) if signal in text)
                self.assertIn(line, lines[topic])
        output = list(active.lines(risks))
        for key, item in risks.items():
            self.assertTrue(any(line.startswith(key+" ") and item["topic"] in line for line in output))

    def test_case_only_risks_keep_feature_ownership_with_localized_headings(self):
        name = "design-doc/orders/index.md"
        doc = dict(rows=[[1, 1, [None, "8.2、测试用例"]],
                         [2, 2, [1, "预订失败后重试"]], [3, 3, [1, "撤销失败后重试"]]])
        groups = [dict(kind="章节", file="orders/index.md", rows=[[1, 1]]),
                  dict(kind="用例归属", file="orders/index.md", shared={}, columns=["n", "line", "reverse"],
                       rows=[[2, 2, ["3.1、预订"]], [3, 3, ["3.2. 撤销"]]])]
        risks = active.plan(dict(rendered={name: doc}, groups=groups), {"b1": [{"path": "orders.py"}]})
        self.assertEqual([(r["scope"], r["lines"]) for r in risks.values()], [("3.1", [2]), ("3.2", [3])])

    def test_unrelated_links_do_not_create_promises_and_negations_remain_questions(self):
        template = """# 模块：{module}

## 3. 功能行为与接口

### 3.1 展示

[使用说明](retry.md) 与普通文本。

不涉及并发。

## 9. 实施计划

若测试环境中断，重试后再检查。
"""
        risks = self.plan(["orders"], ["orders.py"], template)
        self.assertNotIn("失败恢复", {r["topic"] for r in risks.values()})
        self.assertTrue(all(item["topic"] == "取消与并发" for item in risks.values()))
        rows = [[key, "na", "展示接口为单线程同步调用，没有并发写入"] for key in risks]
        disposition = active.resolve(self.root, self.root, risks, [], [], rows, True)
        self.assertEqual(disposition["summary"]["distinct_faults"], 0)
        self.assertTrue(all(item["status"] == "not_applicable" for item in disposition["examples"]))

    def test_topics_are_local_to_the_module_and_stable(self):
        paths = ["orders.py", "billing.py"]
        risks = self.plan(["orders", "billing"], paths)
        self.assertEqual(risks, self.plan(["billing", "orders"], paths))
        self.assertEqual(list(risks), [f"R{i}" for i in range(1, len(risks)+1)])
        pairs = {(r["module"], r["topic"]) for r in risks.values()}
        self.assertEqual(len(pairs), len(risks))
        self.assertEqual({m for m, _ in pairs}, {"orders", "billing"})
        self.assertEqual({t for m, t in pairs if m == "orders"}, {t for m, t in pairs if m == "billing"})
        self.assertGreaterEqual(len(pairs), 6)
        for row in risks.values():
            self.assertTrue(row["check"] and row["lines"])
            self.assertTrue(all(0 < n <= len(DESIGN.splitlines()) for n in row["lines"]))


class Disposition(unittest.TestCase):
    def setUp(self):
        self.fixture = negative_cases.Negative()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.test.write_text("""import unittest
from calc import add
class Contract(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(add(1), 3)
""")
        self.root = self.fixture.root
        self.folder = self.root / "build/tests/runs" / ("a"*32) / "artifacts"
        self.folder.mkdir(parents=True)
        self.risks = {"R1": dict(module="demo", topic="输入表示", lines=[12], check="检查输入转换"),
                      "R2": dict(module="demo", topic="隔离", lines=[17], check="检查实例隔离")}

    def normal(self, module="demo"):
        result = subprocess.run([sys.executable, "-B", negative_cases.TOOLS/"test_run.py",
                                 "--root", self.root, "--role", "validator", "--module", module,
                                 "--", *negative_cases.COMMAND], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return verify_receipt(self.root, json.loads(result.stdout)["receipt"], role="validator")

    def resolve(self, rows, proofs=(), normal=(), positive=True):
        return active.resolve(self.root, self.folder, self.risks, list(proofs), list(normal), rows, positive)

    def test_duplicate_variant_or_cross_module_cannot_claim_two_topics(self):
        first = self.fixture.invoke([["R1 调整运算符", *negative_cases.CASE[1:]]])
        duplicate = self.fixture.invoke([["R2 换名重试", *negative_cases.CASE[1:]]])
        normal = self.normal()
        with self.assertRaises(ValueError):
            self.resolve([], [first, duplicate], [normal])
        with self.assertRaises(ValueError):
            self.resolve([], [first], [normal])
        note = [["R2", "na", "本次调用没有共享实例，使用函数内局部数据"]]
        result = self.resolve(note, [first], [normal])
        self.assertEqual(result["summary"], dict(total=2, distinct_faults=1, dispositions=dict(variant=1, na=1)))
        self.assertEqual(result["evidence"]["R1"][0]["variant_sha256"], first["results"][0]["variant_sha256"])
        self.assertEqual(result["evidence"]["R1"][0]["test"], negative_cases.TARGET)
        self.assertIn(first["results"][0]["log"], result["examples"][0]["evidence"])
        with self.assertRaises(ValueError):
            self.resolve(note, [first], [self.normal(module="other")])
        with self.assertRaises(ValueError):
            self.resolve(note + [["R1", "na", "已核验"]], [first], [normal])
        self.risks["R1"]["module"] = "other"
        with self.assertRaises(ValueError):
            self.resolve(note, [first], [normal])

    def test_two_distinct_faults_may_be_detected_by_the_same_test(self):
        proofs = self.fixture.invoke([["R1 符号反转", *negative_cases.CASE[1:]],
                                      ["R2: 常量偏差", "calc.py", "x + 2", "x + 1", negative_cases.TARGET, "2 != 3"]])
        result = self.resolve([], [proofs], [self.normal()])
        self.assertEqual(result["summary"]["distinct_faults"], 2)
        self.assertEqual(result["summary"]["dispositions"], {"variant": 2})

    def test_probes_require_this_sessions_actual_evidence(self):
        probe = self.folder / "probe.log"
        text = "两次相同输入分别返回 3，独立构造的对象之间没有写入"
        row = ["R1", "probe", "probe.log", text]
        second = ["R2", "na", "本模块不使用共享存储或可变实例"]
        for bad in (row, ["R1", "probe", "../probe.log", text], ["R1", "na", ""],
                    ["R3", "na", text], second, ["R1", "unknown", "未知证据"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.resolve([bad, second])
        probe.write_text("")
        with self.assertRaises(ValueError):
            self.resolve([row, second])
        probe.write_text(text)
        link = self.folder / "link.log"
        link.symlink_to(probe)
        with self.assertRaises(ValueError):
            self.resolve([["R1", "probe", link.name, text], second])
        result = self.resolve([row, second])
        self.assertEqual(result["logs"], {probe.relative_to(self.root).as_posix(): file_sha(probe)})
        self.assertEqual(result["summary"]["dispositions"], {"probe": 1, "na": 1})
        self.assertEqual(result["summary"]["distinct_faults"], 0)
        with self.assertRaisesRegex(ValueError, "distinct observation"):
            self.resolve([row, ["R2", "probe", "probe.log", text]])
        with self.assertRaises(ValueError):
            self.resolve([["R1", "blocked", "缺少依赖"], second])
        incomplete = self.resolve([["R1", "blocked", "缺少依赖"]], positive=False)
        self.assertEqual(incomplete["summary"]["dispositions"], {"blocked": 2})
        self.assertTrue(all(row["status"] == "blocked" for row in incomplete["examples"]))


if __name__ == "__main__":
    unittest.main()
