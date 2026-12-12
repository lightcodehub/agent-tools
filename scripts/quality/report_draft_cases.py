"""Render and inspect a report from isolated validator executions."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import preflight_cases as projects

SCRIPTS = Path(__file__).resolve().parents[2] / "plugins/inspector/skills/validator/scripts"


class Draft(unittest.TestCase):
    def setUp(self):
        self.project = projects.Preflight()
        self.project.setUp()
        self.addCleanup(self.project.doCleanups)
        self.root = self.project.root
        self.project.fixture.write(it=True)
        self.project.write("tests/订单/integration/test_entry.py", """import unittest

class Entry(unittest.TestCase):
    def test_failure(self):
        self.fail("not for the report")
""")

    def run_tests(self, integration=False, role="validator", code=None):
        folder = "integration" if integration else "unit"
        return self.project.cli("--role", role, "--module", "订单", "--", sys.executable, "-B", "-m", "unittest",
                                "discover", "-s", f"tests/订单/{folder}", "-v", command="test_run.py",
                                code=int(integration) if code is None else code)["receipt"]

    def reviewed(self, integration=False):
        self.project.fixture.write(integration)
        if integration:
            self.project.write("tests/订单/integration/test_entry.py", """import unittest
from src.订单.order import total

class Entry(unittest.TestCase):
    def test_entry(self):
        self.assertEqual(total, 1)
""")
        else:
            (self.root/"tests/订单/integration/test_entry.py").unlink()
        path = self.project.fixture.module
        method = "`订单-UT-001`" + ("、`订单-IT-001`" if integration else "")
        path.write_text(path.read_text().replace("| [示例](#create)示例 | 示例 | ⏳ 待实现 |",
                                                f"| [示例](#create)示例 | {method} | ⏳ 待实现 |"))
        mapping = {"订单-UT-001": ["test_order.Order.test_total"]}
        facts = dict(complete=["UT"], no_retries=True, history=[], issues=[], criteria={"订单": [["PASS"]]},
                     fields={"项目名称": "订单", "本次实施范围": "整体验收，工作树", "验证执行上下文": "独立会话",
                             "数据集": "无", "技术验收": "PASS", "前置条件与替身": "真实导入", "数据隔离": "进程内",
                             "位置例外": "无", "资源清理": "随进程释放", "产物保留": "本轮结束清理",
                             "源码准入": "仅有 Python 源码", "Git 忽略与索引": "已核对", "拟提交内容": "只含源码和设计",
                             "文档一致性": "已对照源码核实", "验证限制": "无", "原需求核对": "金额为一",
                             "独立反例与风险": "常规，反例观察零元", "审查范围与基线": "HEAD 到工作树",
                             "设计、调用与断言": "断言导入的总数", "审查完成情况": "首验，已核对",
                             "文档核验": "核对渲染后的金额", "架构粒度": "订单模块", "跨模块契约与验证边界": "无外部依赖",
                             "功能覆盖与粒度": "总数已覆盖", "公共代码规范": "核实八项", "结论依据": "同版实测",
                             "文档交付": "设计与实现一致", "范围外历史问题": "无", "状态回写": "保留待实现",
                             "后续处理": "无"})
        args = ["--ut", self.run_tests()]
        if integration:
            facts["complete"].append("IT")
            facts["types"] = {"订单-IT-001": "正常"}
            facts["fields"].update({"计划测试范围": "订单", "项目内真实协作": "真实导入", "Mock 边界": "无",
                                    "运行条件": "本地进程", "未满足条件": "无"})
            facts["integration"] = {"订单": ["订单", "真实导入", "无", "本地进程"]}
            mapping["订单-IT-001"] = ["test_entry.Entry.test_entry"]
            args.extend(["--it", self.run_tests(True, code=0)])
        else:
            args.append("--no-it")
        path = self.project.write("build/maps.json", json.dumps({"cases": mapping}))
        return [*args, "--map", path], facts

    def render(self, *args, code=0):
        before = self.project.fixture.report.read_bytes()
        result = subprocess.run(["sh", SCRIPTS/"run", "--no-install", "report_draft.py", "--root", self.root, *args],
                                cwd=self.root.parent, env=self.project.env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(before, self.project.fixture.report.read_bytes())
        return result.stdout

    def test_actual_source_cannot_be_replaced_by_a_manual_file(self):
        args, facts = self.reviewed()
        args[1] = self.project.cli("--role", "validator", "--module", "订单", "--", sys.executable,
                                   "-B", "-m", "unittest", "discover", "--start-directory", "tests/订单/unit",
                                   "-v", command="test_run.py")["receipt"]
        path = self.project.write("build/facts.json", json.dumps(facts))
        self.assertIn("tests/订单/unit/test_order.py", self.render(*args, "--facts", path))
        facts["files"] = {"订单-UT-001": "src/订单/order.py"}
        path.write_text(json.dumps(facts))
        self.render(*args, "--facts", path, code=2)

    def test_scenario_preserves_operators(self):
        path = self.project.fixture.module
        original = path.read_text()
        expression = "1 < 2 且 3 > 2，5 * 3 = 15"
        self.assertIn("[示例](#create)", original)
        path.write_text(original.replace("[示例](#create)", f"[{expression}](#create)"))
        rec = self.run_tests()
        mapping = self.project.write("build/map.json", json.dumps(
            {"cases": {"订单-UT-001": ["test_order.Order.test_total"]}}))
        self.assertIn(expression, self.render("--ut", rec, "--map", str(mapping)))

    def test_reviewed_draft_passes_real_template_and_evidence_checks(self):
        for integration in (False, True):
            args, facts = self.reviewed(integration)
            scope = "整体验收，工作树" + ("。" if integration else "")
            facts["fields"]["本次实施范围"] = scope
            facts["fields"]["文档核验"] = "逐行核对待核清单，已确认金额与实现一致"
            facts["fields"]["数据位置"] = "内存"
            path = self.project.write("build/facts.json", json.dumps(facts))
            output = Path(args[1]).with_name("reviewed.md")
            summary = json.loads(self.render(*args, "--facts", path, "--output", output))
            self.assertEqual(summary["pending_lines"], {})
            body = (self.root/output).read_text()
            self.assertNotIn("草稿", body)
            self.assertNotIn("复验范围", body)
            self.assertIn(" UTC 至 ", body)
            self.assertIn("| 数据位置 | 内存 |", body)
            self.assertIn(f"| 本次实施范围 | {scope} |", body)
            sep = "。" if integration else "，"
            self.assertIn(f"- 技术验收结论：PASS，整体验收，工作树{sep}版本见报告信息。", body)
            self.assertIn(f"[回执](../{args[1]})", body)
            self.assertIn("| 无 | — | — | — |", body)
            condition = next(line for line in body.splitlines() if "../design-doc/订单/index.md#10-验收标准)" in line)
            self.assertIn("`订单-UT-001` PASS", condition)
            self.assertEqual("`订单-IT-001` PASS" in condition, integration)
            self.assertEqual(body.count("| 通过率 | 100% |"), 2 if integration else 1)
            self.assertEqual("## B." in body, integration)
            self.project.fixture.report.write_text(body)
            result = self.project.fixture.cli("--report", "--extract")
            self.assertEqual(result["recorded_verdict"]["value"], "PASS")
            self.assertEqual(len(result["instances"]), 2 if integration else 1)

    def test_criterion_ranges_use_rendered_references_and_real_observations(self):
        args, facts = self.reviewed()
        path = self.project.fixture.module
        text = path.read_text()
        case = next(row for row in text.splitlines() if row.startswith("| `订单-UT-001`"))
        criterion = next(row for row in text.splitlines() if "| `订单-UT-001` | ⏳ 待实现 |" in row)
        methods = [
            "`订单-UT-001` 至 `订单-UT-003`、`订单-UT-001`。",
            "[`订单-UT-001`](#cases-UT)～[`订单-UT-003`](#cases-UT)。",
            "`订单-UT-001` 至 `其他-UT-003`。",
            "`订单-UT-001`、`run 订单-UT-002`、[手工](./订单-UT-003)。",
        ]
        text = text.replace(case, "\n".join(case.replace("UT-001", f"UT-{i:03}") for i in (1, 2, 3)))
        path.write_text(text.replace(criterion, "\n".join(
            criterion.replace("`订单-UT-001`", method) for method in methods)))
        args[1] = self.run_tests()
        facts["criteria"]["订单"] = [["PASS"] for _ in methods]
        data = self.project.write("build/facts.json", json.dumps(facts))
        for ids in ((1, 2, 3), (1, 3)):
            args[-1].write_text(json.dumps({"cases": {f"订单-UT-{i:03}": ["test_order.Order.test_total"]
                                                      for i in ids}}))
            body = self.render(*args, "--facts", data)
            rows = [s for s in body.splitlines() if "../design-doc/订单/index.md#10-验收标准)" in s]
            self.assertEqual(len(rows), len(methods))
            for row in rows[:2]:
                self.assertEqual(row.count("`订单-UT-001` PASS"), 1)
                self.assertIn("`订单-UT-002` " + ("PASS" if 2 in ids else "待核"), row)
                self.assertIn("`订单-UT-003` PASS", row)
            self.assertNotIn("订单-UT-002", rows[2])
            self.assertIn("`其他-UT-003` 待核", rows[2])
            self.assertIn("`订单-UT-001` PASS", rows[3])
            self.assertNotIn("订单-UT-002", rows[3])
            self.assertNotIn("订单-UT-003", rows[3])

    def test_reviewed_inventory_does_not_imply_approval(self):
        args, facts = self.reviewed()
        path = self.project.write("build/facts.json", json.dumps({"complete": ["UT"]}))
        body = self.render(*args, "--facts", path)
        self.assertIn("| 单元状态 | PASS |", body)
        self.assertIn("| 技术验收 | 待核", body)
        self.assertIn("| `订单-UT-001` PASS | 待核 | 待核 | 待核 |", body)
        self.assertIn("草稿", body)
        self.assertNotIn("| 无 | — | — | — |", body)
        unmapped = self.render(*args[:-2], "--facts", path)
        self.assertIn("| 单元状态 | INCOMPLETE |", unmapped)
        self.assertIn("| 通过率 | 未知 |", unmapped)
        self.assertIn("| 通过 | 已知 1 |", unmapped)
        for bad in (dict(complete=["IT"]), dict(no_retries=1), dict(fields={"通过": "100"}),
                    dict(fields={"技术验收": "成功"}), dict(criteria={"订单": [["PASS"], ["FAIL"]]}),
                    dict(fields={"独立反例与风险": "内容\n## F. 本次技术验收"}), dict(issues=[["无"]])):
            path.write_text(json.dumps(dict(facts, **bad)))
            self.render(*args, "--facts", path, code=2)

    def test_reviewed_issue_and_nonpassing_technical_verdict(self):
        args, facts = self.reviewed()
        facts["fields"].update(技术验收="FAIL", 审查完成情况="复验，1 项未修复", 复验范围="总数")
        facts["criteria"]["订单"] = [["FAIL", "复核边界", "缺少断言", "developer"]]
        facts["issues"] = [["[边界缺失](../src/订单/order.py#L1)", "高", "零元", "缺少断言", "是", "待处理"]]
        facts["history"] = [["负向", "订单", "预期拒绝", "未拒绝", "本地进程"]]
        path = self.project.write("build/facts.json", json.dumps(facts))
        body = self.render(*args, "--facts", path)
        self.assertIn("| 单元状态 | PASS |", body)
        self.assertIn("| 技术验收 | FAIL |", body)
        self.assertIn("- 复验范围：总数", body)
        self.assertIn("| FAIL | 缺少断言 | developer |", body)
        self.assertIn("| 负向 | 订单 |", body)
        self.project.fixture.report.write_text(body)
        self.assertEqual(self.project.fixture.cli("--report", "--extract")["recorded_verdict"]["value"], "FAIL")

    def test_failed_and_skipped_instances_with_reviewed_diagnostics(self):
        args, facts = self.reviewed()
        self.project.write("tests/订单/unit/test_order.py", """import unittest

class Order(unittest.TestCase):
    def test_total(self):
        self.assertEqual(0, 1)

    @unittest.skip("unavailable")
    def test_other(self):
        pass
""")
        args[1] = self.run_tests(code=1)
        args[-1].write_text(json.dumps({"cases": {"订单-UT-001": ["test_order.Order.test_total",
                                                                  "test_order.Order.test_other"]}}))
        run = Path(args[1]).parent.parent.name
        facts["fields"]["技术验收"] = "FAIL"
        facts["criteria"] = {"订单": [["FAIL", "总数断言失败", "总数不符", "developer"]]}
        facts["diagnostics"] = [[run, "test_order.Order.test_total", "`test_order.py:5`", "总数不符", "一", "零", "核实总数"],
                                [run, "test_order.Order.test_other", "缺少外部环境"]]
        facts["retries"] = {"UT": [["订单", "2", "前次断言失败", "再试仍失败"]]}
        del facts["no_retries"]
        path = self.project.write("build/facts.json", json.dumps(facts))
        body = self.render(*args, "--facts", path)
        for expected in ("| 单元状态 | FAIL |", "| 测试实例数 | 2 |", "| 通过率 | 0% |", "| 跳过 | 1 |",
                         "| 失败 | 1 |", "- 实际结果：零", "缺少外部环境", "前次断言失败"):
            self.assertIn(expected, body)
        self.assertNotIn("待核", body)
        self.project.fixture.report.write_text(body)
        self.assertTrue(self.project.fixture.cli("--report", "--extract")["format_ok"])
        facts["diagnostics"][0][0] = "wrong-run"
        path.write_text(json.dumps(facts))
        self.render(*args, "--facts", path, code=2)

    def test_round_trip(self):
        ut, it = self.run_tests(), self.run_tests(True)
        mapping = {"cases": {"订单-UT-001": ["test_order.Order.test_total"],
                             "订单-IT-001": ["test_entry.Entry.test_failure"]}}
        path = self.project.write("build/tests/runs/local/artifacts/links.json", json.dumps(mapping))
        text = self.render("--ut", ut, "--it", it, "--map", str(path))
        for field in ("草稿", "订单-UT-001", "订单-IT-001", "test_entry.Entry.test_failure", "test_order.Order.test_total",
                      "| 通过 | 已知 1 |", "| 失败 | 已知 1 |", "| 技术验收 | 待核", "| 集成状态 | FAIL |",
                      "| 单元状态 | INCOMPLETE |", "#### B.3.1 订单", "### B.4 失败详情", "- 失败位置：",
                      "| 命令 | 工作目录 | 测试类别 | 测试范围 | 退出码 | 执行结果与归因 |", "unittest discover"):
            self.assertIn(field, text)
        self.assertNotIn("not for the report", text)
        self.assertNotIn("PASS / FAIL", text)
        self.assertEqual([line[3] for line in text.splitlines() if line.startswith("## ")], list("报ABCDEF"))

    def test_unmapped_and_rejected_runs(self):
        ut = self.run_tests()
        text = self.render("--ut", ut)
        self.assertIn("待核用例编号", text)
        self.assertIn("模块未知", text)
        self.assertNotIn("不适用，已确认无集成", text)
        self.render("--ut", ut, "--it", ut, code=2)
        self.render("--ut", self.run_tests(role="developer"), code=2)
        self.project.write("src/订单/order.py", "total = 2\n")
        self.render("--ut", ut, code=2)

    def test_compact_draft_with_same_candidate_handoff(self):
        self.project.fixture.write()
        self.project.write("README.md", "示例")
        (self.root/"tests/订单/integration/test_entry.py").unlink()
        mapping = self.project.write("build/map.json", json.dumps(
            {"cases": {"订单-UT-001": ["test_order.Order.test_total"]}}))
        developer = self.run_tests(role="developer")
        record = self.project.cli("--request", "README.md", "--receipt", developer, "--map", mapping,
                                  command="handoff.py")["handoff"]
        ut = self.run_tests()
        output = Path(ut).with_name("draft.md")
        args = ("--ut", ut, "--map", record, "--no-it", "--output", output)
        summary = json.loads(self.render(*args))
        self.assertEqual(summary["draft"], output.as_posix())
        self.assertEqual((summary["unmapped_instances"], summary["missing_cases"]), (0, 0))
        body = (self.root/output).read_text()
        self.assertNotIn("## B.", body)
        self.assertNotIn("B.0", body)
        self.assertNotIn(Path(developer).parent.parent.name, body)
        self.assertIn("| 集成状态 | 不适用 |", body)
        self.assertIn("| 单元状态 | INCOMPLETE |", body)
        self.assertIn("| 技术验收 | 待核", body)
        self.assertIn("| `订单-UT-001` | `示例` | 边界 |", body)
        self.assertIn("| `tests/订单/unit/test_order.py` | `test_order.Order.test_total` | PASS |", body)
        self.assertIn("草稿", body.splitlines()[int(summary["pending_lines"]["草稿"])-1])
        self.render(*args, code=2)
        self.assertEqual(body, (self.root/output).read_text())
        handoff = self.root/record
        original = handoff.read_bytes()
        handoff.write_text(json.dumps(dict(json.loads(original), coverage={})))
        self.render("--ut", ut, "--map", record, code=2)
        handoff.write_bytes(original)
        self.project.write("README.md", "另一版本")
        self.render("--ut", self.run_tests(), "--map", record, code=2)

    def test_no_it_conflicts_and_output_boundary(self):
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", "--it", ut, code=2)
        self.render("--ut", ut, "--no-it", code=2)
        self.project.fixture.write()
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", code=2)
        folder = (self.root/ut).parent
        alias = folder.parent.parent/"alias"
        alias.symlink_to(folder.parent)
        (folder/"linked.md").symlink_to(self.root/"elsewhere.md")
        for invalid in ("tests/new.md", "build/draft.md", folder/"linked.md", alias/"artifacts/draft.md",
                        folder/"../draft.md", folder/"untrusted.py", self.root.parent/"draft.md"):
            self.render("--ut", ut, "--output", invalid, code=2)
            self.assertFalse((self.root/invalid).exists())
        result = json.loads(self.render("--ut", ut, "--output", folder/"draft.md"))
        self.assertEqual(result["unmapped_instances"], 1)
        self.assertIn("订单-UT-001", result["first_missing"])
        self.assertIn("B.3", result["pending_lines"])

    def test_design_only_it_and_unignored_output(self):
        (self.root/"tests/订单/integration/test_entry.py").unlink()
        self.project.write(".gitignore", "/build/tests/runs/*/artifacts/*\n!draft.md\n/build/tests/runs/*/data/\n")
        ut = self.run_tests()
        self.render("--ut", ut, "--no-it", code=2)
        path = Path(ut).with_name("draft.md")
        self.render("--ut", ut, "--output", path, code=2)
        self.assertFalse((self.root/path).exists())


if __name__ == "__main__":
    unittest.main()
