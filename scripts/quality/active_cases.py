"""Verify active review planning and evidence attribution on disposable projects."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import negative_cases
import document_gate_cases

sys.path.insert(0, str(negative_cases.TOOLS))
import acceptance
import active_checks as active
import document_gate
import verify
from contract_review import feature_links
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

    def two_features(self):
        fixture = document_gate_cases.Gate()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.write(it=True)
        root = fixture.project
        subprocess.run(["git", "init", "-q", root], check=True)
        (root/"orders.py").write_text("def create(total): return total\ndef refund(total): return -total\n")
        module = fixture.module.read_text()
        start, end = module.index('<a id="create">'), module.index("## 7.")
        feature = module[start:end].replace("`订单-UT-001`", "[单元组](#create-UT)、[集成组](#create-IT)")
        index = """### 功能索引

| 功能 | API 定义 |
| --- | --- |
| [创建](#create) | [创建入口](#create-api) |
| [退款](#refund) | [退款入口](#refund-api) |

"""
        def refund(text):
            return text.replace("创建", "退款").replace("create", "refund").replace("3.1", "3.2").replace("-001", "-002")

        module = module[:start] + index + feature + refund(feature) + module[end:]
        # The unit case points to a child API signature. The integration case
        # inherits its target only from its group heading.
        for kind, scene, row, heading in (
            ("UT", "测试场景", "[创建](#create-api) | 正数 | 最多重试一次 | 边界", "创建单元组"),
            ("IT", "场景与输入", "上游不可用 | 最多重试一次", "[创建集成组](#create)"),
        ):
            start = module.index("| 用例编号 | "+scene)
            end = module.index("\n", module.index(f"| `订单-{kind}-001`", start))
            header = module[start:module.index(f"| `订单-{kind}-001`", start)]
            group = (f'<a id="create-{kind}"></a>\n\n#### {heading}\n\n' + header +
                     f'| `订单-{kind}-001` | {row} | ⏳ 待实现 |\n\n')
            module = module[:start] + group + refund(group) + module[end:]
        linked = module
        for number, name in (("001", "create"), ("002", "refund")):
            module = module.replace(f"[单元组](#{name}-UT)、[集成组](#{name}-IT)",
                                    f"`订单-UT-{number}`、`订单-IT-{number}`")
        return fixture, module, linked

    def retry_plan(self, fixture, text):
        fixture.module.write_text(text)
        checked = document_gate.inspect_project(fixture.project)
        self.assertTrue(checked["format_ok"], checked["issues"])
        plan = active.plan(acceptance.inspect(fixture.project), {"b1": [dict(path="orders.py")]})
        return [r for r in plan.values() if r["topic"] == "失败恢复"]

    def test_template_case_groups_and_ids_give_identical_unit_and_integration_scopes(self):
        fixture, module, linked = self.two_features()
        plans = [self.retry_plan(fixture, text) for text in (module, linked)]
        self.assertEqual(plans[0], plans[1])
        self.assertEqual({r["scope"]: r["cases"] for r in plans[1]},
                         {"3.1": ["订单-UT-001"], "3.2": ["订单-UT-002"],
                          "8.4/3.1": ["订单-IT-001"], "8.4/3.2": ["订单-IT-002"]})

    def test_direct_case_restricts_evidence_within_the_same_feature(self):
        fixture, _, text = self.two_features()
        for kind, extra in (("IT", "零金额直接返回 | 返回零"),
                            ("UT", "[退款](#refund) | 零金额 | 返回零 | 边界")):
            row = next(line for line in text.splitlines() if line.startswith(f"| `订单-{kind}-002` |"))
            text = text.replace(row, row + f"\n| `订单-{kind}-003` | {extra} | ⏳ 待实现 |")
        plan = {r["scope"]: r for r in self.retry_plan(fixture, text)}
        for scope, tag in (("3.2", "UT"), ("8.4/3.2", "IT")):
            self.assertEqual(plan[scope]["cases"], [f"订单-{tag}-002"])
            mapping = {f"订单-{tag}-002": ["retry"], f"订单-{tag}-003": ["zero"]}
            proof = dict(evidence={"R1": [dict(kind="variant", test="zero", log="log")]})
            with self.assertRaisesRegex(ValueError, "risk scope"):
                active.verify_targets({"R1": plan[scope]}, proof, {"log": {"run"}},
                                      {"run"} if tag == "IT" else set(), mapping)

    def test_handoff_allows_supplement_not_reassignment(self):
        fixture, _, text = self.two_features()
        fixture.module.write_text(text)
        root = fixture.project
        handoff = root/"index.json"
        binding = {"订单-IT-001": ["create"], "订单-IT-002": ["refund[1]", "refund[2]"]}
        handoff.write_text(json.dumps({"coverage": {"matched": binding}}))
        state = {"handoff": handoff.name, "handoff_sha256": file_sha(handoff), "candidate": "snapshot"}
        path = root/"map.json"

        def resolve(extra, positive=True):
            path.write_text(json.dumps(dict(cases=extra)))
            normal = [dict(module="订单", run_id="it", cases=[dict(name="refund[1]")])]
            return verify.reviewed_mapping(root, state, normal, {"it"}, path, positive)["cases"]

        self.assertEqual(resolve({"订单-UT-001": ["check"]}), {**binding, "订单-UT-001": ["check"]})
        self.assertCountEqual(resolve({"订单-IT-002": ["refund[2]", "refund[1]"]})["订单-IT-002"],
                              binding["订单-IT-002"])
        for extra in ({"订单-IT-002": ["refund[1]"]}, {"订单-IT-002": [*binding["订单-IT-002"], "create"]},
                      {"订单-IT-002": ["create"], "订单-IT-001": binding["订单-IT-002"]}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, "conflicts with reviewed handoff"):
                resolve(extra)
        self.assertEqual(resolve({}, False), {"订单-IT-002": ["refund[1]"]})
        with self.assertRaisesRegex(ValueError, "conflicts with reviewed handoff"):
            resolve({"订单-IT-002": ["create"]}, False)

    def test_criteria_alone_keep_features_and_cited_suites_separate(self):
        fixture, _, linked = self.two_features()
        text = linked.replace("最多重试一次", "返回结果").replace(
            "| 示例 | [示例](#create)示例 | 示例 | ⏳ 待实现 |",
            "| 创建 | [创建](#create)失败最多重试一次 | `订单-UT-001`、`订单-IT-001` | ⏳ 待实现 |\n"
            "| 退款 | [退款](#refund)失败最多重试一次 | `订单-IT-002` | ⏳ 待实现 |")
        plan = self.retry_plan(fixture, text)
        self.assertEqual([(r["scope"], r["cases"]) for r in plan],
                         [("3.1", ["订单-IT-001", "订单-UT-001"]), ("3.2", ["订单-IT-002"])])
        self.assertFalse(set(plan[0]["lines"]) & set(plan[1]["lines"]))

    def test_criterion_without_a_feature_link_uses_local_range_or_its_own_line(self):
        fixture, _, linked = self.two_features()
        text = linked.replace("最多重试一次", "返回结果").replace(
            "| 示例 | [示例](#create)示例 | 示例 | ⏳ 待实现 |",
            "| 两入口 | 失败最多重试一次 | `订单-UT-001` 至 `订单-UT-002` | ⏳ 待实现 |\n"
            "| 其他 | 失败最多重试一次 | 人工复核 | ⏳ 待实现 |")
        fixture.module.write_text(text)
        # Surface independent review leads even before missing links are repaired.
        plan = active.plan(acceptance.inspect(fixture.project), {"b1": [dict(path="orders.py")]})
        risks = {r["scope"]: r["cases"] for r in plan.values() if r["topic"] == "失败恢复"}
        row = next(n for n, line in enumerate(text.splitlines(), 1) if "人工复核" in line)
        self.assertEqual(risks, {"3.1": ["订单-UT-001"], "3.2": ["订单-UT-002"], f"10@{row}": []})

    def test_variants_require_their_own_feature_and_matching_suite(self):
        risks = {"R1": dict(scope="8.4/3.1", cases=["订单-IT-001"]),
                 "R2": dict(scope="8.4/3.2", cases=["订单-IT-002"])}
        matches = {"订单-IT-001": ["create[1]", "create[2]"], "订单-IT-002": ["refund"],
                   "订单-UT-002": ["refund"], "计价-IT-002": ["quote"]}
        actual = {"first": {"it"}, "second": {"it"}}

        def check(first, second, targets=actual):
            proof = {"R1": [dict(kind="variant", test=first, log="first")],
                     "R2": [dict(kind="variant", test=second, log="second")]}
            active.verify_targets(risks, dict(evidence=proof), targets, {"it"}, matches)

        for name in ("create[1]", "create[2]"):
            check(name, "refund")
        for first, second in (("create[1]", "create[2]"), ("refund", "create[1]"), ("create[2]", "quote")):
            with self.subTest(first=first, second=second), self.assertRaisesRegex(ValueError, "mappings"):
                check(first, second)
        with self.assertRaisesRegex(ValueError, "R2"):
            check("create[1]", "refund", {"first": {"it"}, "second": {"ut"}})
        risks["R1"]["cases"] = []
        active.verify_targets(risks, {"evidence": {"R1": [{"kind": "probe"}]}}, {}, set(), {})
        del risks["R1"]["cases"]  # A pre-upgrade session has no feature mappings.
        check("legacy", "refund")

    def test_ambiguous_and_nonlocal_links_cannot_claim_an_entry(self):
        name = "orders/index.md"
        doc = dict(headings=[dict(line=2, level=2, title="3. 功能行为与接口"),
                             dict(line=3, level=3, title="3.1 创建")],
                   locators=[dict(href="#a", target=name, headings=[[3, "创建"], [7, "取消"]]),
                             dict(href="../other/index.md#a", target="other/index.md", headings=[[3, "创建"]]),
                             dict(href="#missing", target=name, headings=[])])
        self.assertEqual(feature_links(name, doc), {})
        rendered = dict(rows=[[10, 10, [None, "8.4 项目内集成验证"]],
                              [11, 11, [1, "失败后重试"]], [12, 12, [1, "失败后重试"]],
                              [13, 13, [1, "失败后重试"]]])
        groups = [dict(kind="章节", file=name, rows=[[1, 10]]),
                  dict(kind="用例归属", file=name, shared={}, columns=["n", "line", "reverse", "linked_features"],
                       rows=[[2, 11, [], []], [3, 12, [], []], [4, 13, ["3.1 创建"], ["3.2"]]])]
        result = active.plan(dict(rendered={"design-doc/"+name: rendered}, groups=groups), {"b": [{"path": "a.py"}]})
        self.assertCountEqual([r["scope"] for r in result.values()], ["8.4@11", "8.4@12", "8.4/3.1", "8.4/3.2"])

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
