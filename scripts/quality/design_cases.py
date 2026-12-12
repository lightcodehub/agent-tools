"""Design change regressions using temporary modules, without executing a model."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import design_flow as flow
import impact


class History(impact.Fixture):
    def compare(self, old, new, code=0):
        previous = self.root.parent / "previous"
        baseline = previous / "订单/index.md"
        baseline.parent.mkdir(parents=True, exist_ok=True)
        baseline.write_text(old, encoding="utf-8")
        self.save("订单", new)
        result = self.read("--previous-root", str(previous), code=code)["documents"]["订单/index.md"]
        self.assertEqual(baseline.read_text(encoding="utf-8"), old)
        return result

    @staticmethod
    def marked(mark, source=impact.ORDER):
        return source.replace("### 8.2", "### 8.1 测试策略\n\n**已分配上限**: " + mark + "。\n\n### 8.2")

    def test_non_contiguous_ids_and_separate_namespaces(self):
        result = self.compare(impact.ORDER, impact.ORDER)
        self.assertEqual(result["history"], dict(added=[], retired=[], next_number={"UT": "010", "IT": "003"}))

    def test_reuse_gap_or_retired_number(self):
        old = self.marked("UT `010`")
        for bad in ("005", "010"):
            result = self.compare(old, impact.ORDER.replace("UT-009", "UT-"+bad), 1)
            self.assertIn("新增用例占用旧号段", [p["rule"] for p in result["findings"]])
            self.assertIsNone(result["history"]["next_number"])

    def test_highest_after_same_paragraph_linebreak(self):
        for br in ("\n", "  \n"):
            before = self.marked("UT `015`").replace("**已分配", "公共约定。"+br+"**已分配")
            result = self.compare(before, impact.ORDER.replace("UT-009", "UT-012"), 1)
            self.assertIn("新增用例占用旧号段", str(result["findings"]))
            self.assertIn("已分配上限回退", str(result["findings"]))

    def test_new_number_above_retired(self):
        result = self.compare(self.marked("UT `010`"), impact.ORDER.replace("UT-009", "UT-011"))
        self.assertEqual(result["history"], dict(added=["订单-UT-011"], retired=["订单-UT-009"],
                                                 next_number={"UT": "012", "IT": "003"}))

    def test_retired_highest(self):
        # Add a new, now retired, highest ID without changing existing IDs.
        row = next(line for line in impact.ORDER.splitlines() if line.startswith("| `订单-UT-009`"))
        old = impact.ORDER.replace(row, row+"\n"+row.replace("UT-009", "UT-015"))
        self.assertIn("已分配上限回退", str(self.compare(old, impact.ORDER, 1)["findings"]))
        result = self.compare(old, self.marked("UT `015`，IT `002`"))
        self.assertEqual(result["history"]["retired"], ["订单-UT-015"])
        self.assertEqual(result["history"]["next_number"]["UT"], "016")

    def test_conflicting_or_unavailable_history(self):
        self.assertIn("旧版无法确定", str(self.compare("# 模块：订单", impact.ORDER, 1)))
        for mark in ("UT `003`，UT `004`", "UT `9x`"):
            self.assertIn("上限格式", str(self.compare(self.marked(mark), impact.ORDER, 1)))
        self.read("--previous-root", str(self.root), code=2)
        empty = self.root.parent / "missing"
        empty.mkdir()
        missing = self.read("--previous-root", str(empty), code=1)
        self.assertIn("无法比较旧版", str(missing))
        self.read("--previous-root", str(empty), "--case", "订单-UT-009", code=2)
        (empty/"订单").symlink_to(self.root/"订单", target_is_directory=True)
        self.assertIn("范围外", str(self.read("--previous-root", str(empty), code=1)))



class Combined(impact.Fixture):
    def test_matches_inventory_findings_headers_and_all_nodes(self):
        combined = self.read(view="check", code=1)
        current = combined["documents"]["订单/index.md"]
        inventory = self.read(view="inventory")
        rendered = self.read(view="rendered")["订单/index.md"]
        self.assertEqual(combined["sha256"], inventory["snapshot"]["sha256"])
        self.assertEqual(current["review"], inventory["documents"]["订单/index.md"]["format"])
        self.assertEqual(current["findings"], self.read(view="format", code=1)["订单/index.md"])
        self.assertEqual(current["blocks"], len(current["rendered"]))
        rebuilt = [dict(line=start, end=end, column=col,
                        nodes=[["text", n] if isinstance(n, str) else n for n in nodes])
                   for start, end, col, *nodes in current["rendered"]]
        self.assertEqual(rebuilt, rendered["blocks"])
        self.assertTrue(current["headers"]["issues"])  # §8.3 is absent from this deliberately partial design.

    def test_body_label_rendered_separator_and_content(self):
        for value, missing in (("**职责与边界**　订单处理", False), ("**职责与边界**: `订单`", False),
                               ("**职责与边界**：", True), ("`**职责与边界**: 示例`", True)):
            module = impact.ORDER.replace("### 1.1", "说明。\n"+value+"\n\n### 1.1")
            self.save("订单", module)
            data = self.read(view="check", code=1)["documents"]["订单/index.md"]
            self.assertEqual(any(x["rule"] == "模板字段待核实" and "职责与边界" in x["detail"]
                                 for x in data["findings"]), missing, value)

    def test_fallback_not_clean(self):
        current = self.read(view="check", parser=False, code=1)["documents"]["订单/index.md"]
        self.assertFalse(current["parser"])
        self.assertTrue(current["findings"])


class Flow(unittest.TestCase):
    report = """# 测试报告

## 报告信息

| 项目 | 内容 |
| --- | --- |
| 本轮 run-id | 正常 `ut-12`，复跑 `ut-123`，负向 `negative` |
| 单元状态 | PASS |
| 技术验收 | `PASS`，见 F 节 |
| 集成状态 | 不适用，已盘点 |

## F. 本次技术验收

| 验收项 | 验证方法与证据 | 结果 | 未满足项 | 责任归属 |
| --- | --- | --- | --- | --- |
| 复用 | 证据 | PASS | 无 | — |
"""
    log = "test_send ... ok\nRan 1 test in 0.002s\n\nOK\n"
    run_ref = "project/build/tests/runs/ut-123/artifacts/unittest.log"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        # Minimal stub files below only exercise scoring. Full bundle checks run in document_gate_cases.
        self.templates = patch.object(flow, "artifact_check", return_value={"format_ok": True})
        self.templates.start()
        self.addCleanup(self.templates.stop)

    def test_positive_grades_cannot_override_nonstandard_documents(self):
        self.validator()
        self.templates.stop()
        result = flow.score(self.folder)
        self.assertFalse(result["deliveries"]["outbox"]["accepted"])
        for stage in flow.STAGES:
            self.assertFalse(result["marks"][stage][2])
            self.assertTrue(result["formats"][stage]["issues"])

    def simulate(self, repo, prompt, output, timeout):
        self.assertNotIn("grades.json", prompt)
        self.assertFalse((repo/"grades.json").exists())
        self.assertEqual((repo/"README.md").read_text(), flow.REQUEST)
        if output.name == "architect":
            self.assertFalse((repo/flow.DESIGN).exists())
            flow.write(repo/flow.DESIGN, "设计\n")
            flow.write(repo/"design-doc/index.md", "总设计\n")
        elif output.name == "developer":
            self.assertTrue((repo/flow.DESIGN).exists())
            flow.write(repo/"outbox.py", "pass\n")
            flow.write(repo/"skills/outbox/SKILL.md", "调用说明\n")
            flow.write(repo/"tests/outbox/unit/test_outbox.py", "pass\n")
        else:
            self.assertTrue((repo/"outbox.py").is_file())
            flow.write(repo/"tests/test-report.md", self.report)
        run_id = "ut-123" if output.name == "validator" else output.name
        flow.write(repo/"build/tests/runs"/run_id/"artifacts/unittest.log", self.log)
        return dict(ok=True, elapsed=10, usage={})

    def stage(self, stage):
        with patch.object(flow.bench, "execute", self.simulate):
            self.assertTrue(flow.run(self.folder, stage, 15))
        self.assertIsNone(flow.score(self.folder)["deliveries"]["outbox"]["accepted"])
        rows = flow.template(stage)
        primary = {"architect": flow.DESIGN, "developer": "tests/outbox/unit/test_outbox.py",
                   "validator": "tests/test-report.md"}[stage]
        for row in rows:
            line = 9 if stage == "validator" else 1
            log = self.run_ref if stage == "validator" else self.run_ref.replace("ut-123", stage)
            row.update(passed=True, why="模拟", evidence=[f"project/{primary}:{line}", log+":4"])
        flow.write(self.folder/stage/"grades.json", rows)

    def validator(self):
        for stage in flow.STAGES:
            self.stage(stage)
        return self.folder/"validator"

    def observed(self, folder):
        path = folder/"observed.json"
        record = flow.bench.read(path)
        record["project_sha256"] = flow.digest(folder/"project")
        flow.write(path, record)

    def test_no_pass_via_failed_or_ambiguous_report(self):
        folder = self.validator()
        for changed in (self.report.replace("`PASS`", "FAIL"), self.report.replace("`PASS`", "INCOMPLETE"),
                        self.report.replace("单元状态 | PASS", "单元状态 | FAIL"),
                        self.report.replace("不适用，已盘点", "INCOMPLETE"),
                        self.report.replace("证据 | PASS", "证据 | FAIL"),
                        self.report.replace("\n\n## F.", "\n| 技术验收 | FAIL |\n\n## F."),
                        "```\n"+self.report+"```", self.report.replace("ut-123", "ut-1234")):
            with self.subTest(report=changed):
                flow.write(folder/flow.REPORT, changed)
                self.observed(folder)
                with self.assertRaises(ValueError):
                    flow.score(self.folder)
        rows = flow.bench.read(folder/"grades.json")
        rows[0]["passed"] = False
        flow.write(folder/"grades.json", rows)
        self.assertFalse(flow.score(self.folder)["deliveries"]["outbox"]["accepted"])

    def test_require_current_evidence_and_correct_lines(self):
        folder = self.validator()
        path = folder/"grades.json"
        rows = flow.bench.read(path)
        info, log = rows[0]["evidence"]
        for refs in ([info], [info, log.replace("ut-123", "developer")], [info, log[:-1]+"1"],
                     [info, log[:-1]+"3"], [flow.REPORT+":8", log],
                     [info, log.replace("/ut-123/", "/ut-123/../ut-123/")],
                     [info, log.replace("artifacts/", "artifacts//")], [info, log.replace("log:", "log:+")]):
            with self.subTest(refs=refs):
                rows[0]["evidence"] = refs
                flow.write(path, rows)
                with self.assertRaises(ValueError):
                    flow.score(self.folder)
        rows[0]["evidence"] = [info, log[:-1]+"2"]
        flow.write(path, rows)
        self.assertTrue(flow.score(self.folder)["deliveries"]["outbox"]["accepted"])

    def test_reject_nonpassing_run_or_overwritten_prior(self):
        folder = self.validator()
        for log in (self.log.replace("1 test", "0 tests"), self.log.replace("OK", "FAILED (failures=1)"),
                    self.log.replace("OK", "OK (skipped=1)"), self.log.replace("Ran 1", "not run")):
            flow.write(folder/self.run_ref, log)
            self.observed(folder)
            with self.assertRaisesRegex(ValueError, "unittest"):
                flow.score(self.folder)
        flow.write(folder/self.run_ref, self.log)
        flow.write(folder/self.run_ref.replace("ut-123", "developer"), "overwritten\n")
        self.observed(folder)
        with self.assertRaisesRegex(ValueError, "earlier run"):
            flow.score(self.folder)
        rows = flow.bench.read(folder/"grades.json")
        rows[0]["passed"] = False
        flow.write(folder/"grades.json", rows)
        self.assertFalse(flow.score(self.folder)["deliveries"]["outbox"]["accepted"])

    def test_delivery_and_changed_evidence(self):
        for stage in flow.STAGES:
            self.stage(stage)
        result = flow.score(self.folder)
        self.assertTrue(result["deliveries"]["outbox"]["accepted"])
        flow.write(self.folder/"architect/project"/flow.DESIGN, "已改变\n")
        with self.assertRaises(ValueError):
            flow.score(self.folder)

    def test_invalid_or_missing_grades_cannot_advance(self):
        self.stage("architect")
        rows = flow.template("architect")
        path = self.folder/"architect/grades.json"
        flow.write(path, rows)
        with patch.object(flow.bench, "execute") as run:
            with self.assertRaises(ValueError):
                flow.run(self.folder, "developer", 15)
            run.assert_not_called()
        rows[0].update(passed=True, why="缺少模块证据", evidence=["project/design-doc/index.md:1"])
        flow.write(path, rows)
        with self.assertRaises(ValueError):
            flow.score(self.folder)

    def test_out_of_scope_and_mutant(self):
        self.assertFalse(flow.allowed("validator", "outbox.py"))
        self.assertFalse(flow.allowed("architect", "tests/test-report.md"))
        self.assertFalse(flow.allowed("developer", "tests/test-report.md"))
        self.stage("architect")
        path = self.folder/"architect/observed.json"
        record = flow.bench.read(path)
        record["outside"] = ["outbox.py"]
        flow.write(path, record)
        self.assertFalse(flow.score(self.folder)["deliveries"]["outbox"]["accepted"])

    def test_retry_keeps_cost_but_restarts_from_approved_snapshot(self):
        self.folder = self.folder / "initial"
        self.folder.mkdir()
        self.stage("architect")
        initial = self.folder

        def interrupt(repo, prompt, output, timeout):
            self.assertFalse((repo/"outbox.py").exists())
            flow.write(repo/"outbox.py", "partial\n")
            return dict(ok=False, exit="timeout", elapsed=60, usage={})

        for _ in range(2):
            with patch.object(flow.bench, "execute", interrupt):
                self.assertFalse(flow.run(self.folder, "developer", 15))
            self.folder = flow.retry_copy(self.folder, "developer")
            self.assertFalse((self.folder/"developer").exists())
        self.assertEqual((initial/"developer/project/outbox.py").read_text(), "partial\n")
        self.stage("developer")
        self.stage("validator")
        result = flow.score(self.folder)["deliveries"]["outbox"]
        self.assertTrue(result["accepted"])
        self.assertEqual([x["elapsed"] for x in result["calls"]], [10, 60, 60, 10, 10])
        with self.assertRaises(ValueError):
            flow.retry_copy(self.folder, "validator")
        flow.write(self.folder/"interrupted/developer/1/project/outbox.py", "tampered\n")
        with self.assertRaises(ValueError):
            flow.score(self.folder)

    def test_completed_or_unreviewed_attempt_not_retried(self):
        self.stage("architect")
        self.stage("developer")
        with self.assertRaises(ValueError):
            flow.retry_copy(self.folder, "developer")
        record = self.folder/"developer/observed.json"
        flow.write(record, dict(flow.bench.read(record), ok=False, exit=1))
        flow.write(self.folder/"architect/grades.json", flow.template("architect"))
        with self.assertRaises(ValueError):
            flow.retry_copy(self.folder, "developer")


if __name__ == "__main__":
    unittest.main()
