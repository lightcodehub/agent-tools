"""Exercise the distributed entry points on temporary, isolated design and report snapshots."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from design_format_cases import filled, without
from report_format_cases import report

PLUGINS = Path(__file__).resolve().parents[2] / "plugins"
ROLES = {"architect": "designer", "developer": "engineer", "validator": "inspector"}


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()/"checkout"
        self.index = self.project/"design-doc/index.md"
        self.module = self.index.parent/"订单/index.md"
        self.report = self.project/"tests/test-report.md"
        self.module.parent.mkdir(parents=True)
        self.report.parent.mkdir()
        self.bundle = self.project.parent/"installed"
        self.write()

    def write(self, it=False):
        index = filled("design-index").replace("设计时间: 示例", "设计时间: 2026-12-01")
        index = without(index, "### 3.3", "### 3.4").replace("[示例](./orders/", "[订单](./订单/")
        module = filled("design-module").replace("设计时间: 示例", "设计时间: 2026-12-01")
        module = without(module, "### 1.1", "## 2.")
        module = without(module, "## 4.", "## 7.")
        if not it:
            module = without(module, "### 8.4", "## 9.")
        module = (module.replace("示例](../index.md)", "示例 — 总体设计](../index.md)")
                  .replace("**已分配上限**: 示例", "").replace("orders", "订单")
                  .replace("模块：示例", "模块：订单").replace("#示例)", "#create)")
                  .replace("| 1 | 示例 |", "| 1 | [创建](#create) |")
                  .replace("### 8.2", '<a id="cases-UT"></a>\n\n### 8.2')
                  .replace("### 8.4", '<a id="cases-IT"></a>\n\n### 8.4')
                  .replace("## 10.", '<a id="accept"></a>\n\n## 10.'))
        for path, text in [(self.index, index), (self.module, module), (self.report, report(it))]:
            path.write_text(text, encoding="utf-8")

    def cli(self, *args, role="validator", command="document_gate.py", code=0):
        skill = self.bundle/role
        if not skill.exists():
            shutil.copytree(PLUGINS/ROLES[role]/"skills"/role, skill)
        env = dict(os.environ, AGENT_TOOLS_PYTHON=sys.executable, HOME=str(self.project.parent))
        proc = subprocess.run(["sh", skill/"scripts/run", "--no-install", command,
                               *args, "--root", self.project], cwd=self.project.parent,
                              env=env, capture_output=True, text=True, timeout=20)
        self.assertNotIn("Traceback", proc.stderr)
        result = json.loads(proc.stdout) if proc.stdout.strip() else {}
        self.assertEqual(proc.returncode, code, proc.stderr or str(result.get("issues", result))[:1200])
        if code:
            self.assertNotIn("content", result)
        return result

    def test_all_roles_identical_and_no_writes(self):
        initial = {p: p.read_bytes() for p in self.project.rglob("*") if p.is_file()}
        runs = [self.cli("--extract", role=role) for role in ROLES]
        self.assertTrue(runs[0]["format_ok"])
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(runs[1], runs[2])
        self.assertEqual(initial, {p: p.read_bytes() for p in self.project.rglob("*") if p.is_file()})
        self.cli("--report", role="developer", code=2)
        self.cli("--file", "../docs.md", code=2)
        self.cli("--extract", "--file", "design-doc/index.md", code=2)

    def test_feature_index_resolves_headings_not_link_text(self):
        body = self.module.read_text()
        start = body.index('<a id="create">')
        end = body.index("## 7.")
        second = body[start:end].replace("3.1 创建订单", "3.2 修改订单").replace("create", "change")
        navigation = """### 功能索引

| 功能 | API 定义 |
| --- | --- |
| [修改](./index.md#change) | [修改入口](#change-api) |
| [创建](#create) | [创建入口](#create-api) |

"""
        multi = body[:start] + navigation + body[start:end] + second + body[end:]
        for role in ROLES:
            with self.subTest(role=role):
                self.module.write_text(multi)
                self.cli(role=role)
                # The generated slug and the explicit anchor name the same heading.
                self.module.write_text(multi.replace("./index.md#change)", "#31-创建订单)"))
                result = self.cli("--extract", role=role, code=1)
                self.assertEqual({i["rule"] for i in result["issues"]}, {"功能索引重复", "功能索引漏项"})
                self.module.write_text(multi.replace("[创建](#create)", "[创建](#create-api)", 1)
                                       .replace("[修改入口](#change-api)", "[修改入口](#change)"))
                result = self.cli("--file", "design-doc/订单/index.md", role=role, code=1)
                self.assertEqual({i["rule"] for i in result["issues"]},
                                 {"功能索引目标", "功能索引漏项", "API 定义定位"})

    def test_full_report_and_structured_round_trip(self):
        for integration in (False, True):
            self.write(integration)
            result = self.cli("--report", "--extract")
            self.assertTrue(result["format_ok"])
            self.assertEqual(result["schema"], "agent-tools.documents/1")
            self.assertEqual(result["recorded_verdict"]["value"], "PASS")
            self.assertIn("单元状态", [f["label"] for f in result["content"]["tests/test-report.md"]["fields"]])
            self.assertEqual(len(result["instances"]), 2 if integration else 1)
            self.assertEqual(len(result["cases"]), len(result["instances"]))
            for instance in result["instances"]:
                self.assertEqual(len(instance["case_ids"]), 1)
                case = result["cases"][instance["case_ids"][0]]
                self.assertEqual(case["report_lines"], [instance["line"]])
                self.assertEqual(case["file"], "design-doc/订单/index.md")
            self.assertEqual(result["evidence"]["rows"]["A"]["PASS"], 1)
            self.assertEqual(len(result["templates"]), 5)
            for file, document in result["content"].items():
                data = (self.project/file).read_bytes()
                self.assertEqual(result["documents"][file]["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(document["markdown"].encode(), data)
                lines = data.decode().splitlines()
                for table in document["tables"]:
                    self.assertTrue(all(len(r["cells"]) == len(table["columns"]) for r in table["rows"]))
                    self.assertIn("|", lines[table["line"]-1])
            self.assertTrue(self.cli("report", command="review.py")["format_ok"])

    def test_real_report_requires_own_design_and_counts(self):
        original = self.report.read_text()
        for before, after in [("订单-UT-001", "订单-UT-999"), ("测试实例数 | 1", "测试实例数 | 9"),
                              ("## D. 资源", "## C. 资源"), ("| 文档一致性 |", "| 文档 |"),
                              ("(../design-doc/index.md)", "(../design-doc/订单/index.md)")]:
            self.report.write_text(original.replace(before, after))
            self.assertFalse(self.cli("--extract", "--report", code=1)["format_ok"])
        self.write()
        self.module.write_text(self.module.read_text().replace("**处理规则**", "处理规则"))
        self.assertFalse(self.cli("report", command="review.py", code=1)["format_ok"])

    def test_failure_record_can_be_extracted_without_implying_pass(self):
        text = self.report.read_text().replace("技术验收 | PASS", "技术验收 | FAIL")
        text = text.replace("本次为 `PASS`", "本次为 `FAIL`")
        text = text.replace("见明细 | PASS | 无 | —", "见明细 | FAIL | 缺少断言 | developer")
        self.report.write_text(text)
        checked = self.cli("--report", "--extract")
        self.assertTrue(checked["format_ok"])
        self.assertEqual(checked["recorded_verdict"]["value"], "FAIL")
        self.assertEqual(checked["content"]["tests/test-report.md"]["markdown"], text)
        self.report.write_text(text.replace("技术验收 | FAIL", "技术验收 | PASS"))
        self.cli("--report", "--extract", code=1)

    def test_draft_marker_and_unfilled_report_fields_block_export(self):
        original = self.report.read_text()
        marker = "> 草稿，待核盘点、映射、执行边界、审查与技术结论。"
        for old, new, rule in [
            ("# 测试报告", "# 测试报告\n\n" + marker, "报告草稿"),
            ("| 验证执行上下文 | 独立会话 |", "| 验证执行上下文 | 待核 |", "未填写"),
            ("- 原需求核对：已核实", "- 原需求核对：`待核`", "未填写"),
        ]:
            self.assertIn(old, original)
            self.report.write_text(original.replace(old, new, 1))
            result = self.cli("--report", "--extract", code=1)
            self.assertFalse(result["format_ok"])
            self.assertIn(rule, {entry["rule"] for entry in result["issues"]})
        self.report.write_text(original.replace("独立会话", "独立会话，已逐项检查待核清单"))
        self.assertTrue(self.cli("--report", "--extract")["format_ok"])

    def test_full_inventory_has_reverse_coverage_and_agrees_on_version(self):
        initial = self.report.read_text()
        self.report.write_text(initial.replace("源码版本 | main", "源码版本 | other", 1))
        self.assertIn("源码版本不一致", str(self.cli("--report", "--extract", code=1)["issues"]))
        self.report.write_text(initial)
        design = self.module.read_text()
        row = next(s for s in design.splitlines() if s.startswith("| `订单-UT-001`"))
        self.module.write_text(design.replace(row, row+"\n"+row.replace("UT-001", "UT-002")))
        problems = self.cli("--report", "--extract", code=1)["issues"]
        self.assertIn("报告遗漏用例", str(problems))
        self.assertIn("订单-UT-002", str(problems))
        self.report.write_text(initial.replace("本次实施范围 | 全项目", "本次实施范围 | 专项验收"))
        selected = self.cli("--report", "--extract")
        self.assertEqual(selected["cases"]["订单-UT-002"]["report_lines"], [])

    def test_unresolved_id_and_templates_embedded_in_values(self):
        initial = self.module.read_text()
        for original, replacement in (("**职责与边界**: 示例", "**职责与边界**: 待填写"),
                                      ("订单-UT-001", "{module}-UT-002"),
                                      ("订单-UT-001", "订单-UT-999")):
            self.assertIn(original, initial)
            self.module.write_text(initial.replace(original, replacement, 1))
            self.cli("--extract", code=1)

    def test_integrations_cannot_disappear(self):
        self.write(True)
        self.report.write_text(report(False))
        self.assertIn("不能省略 B", str(self.cli("--report", code=1)["issues"]))
        self.write()
        source = self.project/"tests/订单/integration/test_extra.py"
        source.parent.mkdir(parents=True)
        source.write_text("pass")
        self.cli("--report", code=1)

    def test_scope_bad_header_placeholder_links_and_duplicate_anchors(self):
        original = self.module.read_text()
        for old, new in [("2026-12-01", "2026-02-30"), ("⏳ 待实现", "已核准"),
                         ("示例 — 总体设计", "名称不符"), ("#create)", "#absent)"),
                         ("模块：订单", "模块：{模块名称}"), ("订单-UT-001", "其他-UT-001"),
                         ("## 9.", '<a id="create"></a>\n\n## 9.'),
                         ("## 9.", "<!-- 填写提示 -->\n\n## 9.")]:
            with self.subTest(new=new):
                self.module.write_text(original.replace(old, new))
                self.cli("--extract", code=1)
        self.cli("--file", "design-doc/index.md")
        self.module.write_text(original)
        extra = self.index.parent/"未列入/index.md"
        extra.parent.mkdir()
        extra.write_text(original.replace("订单", "未列入"))
        self.assertIn("索引漏项", str(self.cli(code=1)["issues"]))

    def test_no_input_or_linked_input(self):
        self.report.unlink()
        self.cli("--report", "--extract", code=1)
        saved = self.project.parent/"other.md"
        self.module.rename(saved)
        self.module.symlink_to(saved)
        self.cli("--extract", code=1)
        self.index.unlink()
        self.cli(code=1)


if __name__ == "__main__":
    unittest.main()
