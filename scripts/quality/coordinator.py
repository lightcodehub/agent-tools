"""Exercise the review CLI on isolated Git projects, including interrupted sessions."""
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from benchmark_fixtures import REVIEW, env, prepare, review, write


SCRIPT = REVIEW.with_name("review.py")
EXPECT = "charge(5, 6) rejects the payment"
OUTPUTS = ("--receipts", "build/review", "--result", "build/result.json")
DESIGN = """# 模块：订单

### 8.2 测试用例

| 用例编号 | 测试场景 |
| --- | --- |
| 订单-UT-001 | 正常 |
"""
REPORT_START = """## A. 单元测试

### A.1 执行摘要

| 指标 | 数量 |
| --- | --- |
| 模块数 | 1 |
| 测试实例数 | 1 |
| 通过 | 1 |
| 通过率 | 100% |

### A.2 模块汇总

| 模块 | 总数 | 通过 | 失败 | 跳过 | 未实现 | 未运行 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [订单](../design-doc/orders/index.md) | 1 | 1 | 0 | 0 | 0 | 0 | PASS |

### A.3 测试结果

#### A.3.1 订单

- 用例定义：[订单](../design-doc/orders/index.md#82-测试用例)

| 用例编号 | 测试文件 | 测试名称 | 结果 | 备注 |
| :-: | --- | --- | --- | --- |
| 订单-UT-001 | a.py | case | PASS | — |
"""
REPORT_END = """
## E. 代码与测试审查

| 问题 | 严重程度 | 触发条件 | 要求与影响 | 是否阻断 | 处理与复核 |
| --- | --- | --- | --- | --- | --- |
| 无 | — | — | — | — | — |

## F. 本次技术验收

| 验收项 | 验证方法与证据 | 结果 | 未满足项 | 责任归属 |
| --- | --- | --- | --- | --- |
| [订单](../design-doc/orders/index.md#82-测试用例) | 订单-UT-001 | PASS | 无 | — |
"""

# Exercise the real CLI in a child. Trigger a change exactly when it consumes stdin,
# without waiting for a timer or racing the speed of Git on the host.
ON_READ = """
from pathlib import Path
import runpy, sys
action = sys.argv[1]
sys.argv = sys.argv[2:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
class Input:
    def read(self):
        if action == "source":
            Path("wallet.py").write_text("changed = True\\n")
        else:
            path = Path("build/review")
            path.rename("build/original")
            path.symlink_to(Path("probe").resolve(), target_is_directory=True)
        return sys.__stdin__.read()
sys.stdin = Input()
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def batches(page, **extra):
    return {bid: [dict(units=[u["id"] for u in units], status="checked", basis="fixture",
                       evidence=units[0]["path"] + ":1", **extra)] for bid, units in page.items()}


def final(**extra):
    return dict(dict(basis="fixture", evidence="wallet.py:2", findings=[], resolutions={},
                     counterexamples=[dict(status="checked", trigger="charge(5,6)", expected="ValueError",
                                           evidence="wallet.py:2")]), **extra)


class Coordinator(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "project"
        self.receipts = self.repo / "build/review"
        self.result = self.repo / "build/result.json"

    def cli(self, *args, body=None, code=0, on_read=None):
        command = [sys.executable, "-B"]
        if on_read:
            command.extend(["-c", ON_READ, on_read])
        proc = subprocess.run([*command, SCRIPT, *args], cwd=self.repo, env=env(), timeout=30,
                              input=json.dumps(body) if body is not None else "", text=True, capture_output=True)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout[:400])
        self.assertNotIn("Traceback", proc.stderr)
        if code != 2:
            return json.loads(proc.stdout)

    def start(self, *args):
        prepare(self.repo, self.root / "skills", "clean")
        return self.cli("prepare", "--initial", "--expect", EXPECT, *args)

    def test_prepare_finalize_and_recover_result(self):
        info = self.start(*OUTPUTS)
        self.assertEqual(info["expect"], EXPECT)

        def inputs():
            return {p: p.read_bytes() for p in self.repo.rglob("*")
                    if p.is_file() and not p.is_relative_to(self.repo / "build")}

        before = inputs()
        body = dict(batches=batches(info["page"]), integration=final())
        done = self.cli("finalize", info["state"], body=body)
        self.assertTrue(done["coverage_complete"])
        self.assertEqual(done["next"], "done")
        ledger = json.loads(self.result.read_text())
        self.assertEqual(ledger, review(self.repo, "clean", self.receipts))
        self.assertEqual(done["result_sha256"], ledger["result_sha256"])
        # Simulate a stop between saving the integration and publishing its result.
        self.result.rename(self.root / "saved.json")
        self.assertEqual(self.cli("next", info["state"]), done)
        self.assertEqual(json.loads(self.result.read_text()), ledger)
        self.assertEqual(self.cli("next", info["state"]), done)
        self.assertEqual(before, inputs())

    def test_misplaced_probe_is_not_published(self):
        info = self.start(*OUTPUTS)
        body = dict(batches=batches(info["page"]), integration=final())
        probe = self.repo / info["artifacts"] / "probe.py"
        probe.write_text("print('probe')")
        self.cli("finalize", info["state"], body=body, code=2)
        self.assertTrue(probe.is_file())
        self.assertFalse(self.result.exists())
        self.assertFalse(list(self.receipts.iterdir()))
        probe.unlink()
        self.cli("finalize", info["state"], body=body)
        record = json.loads(self.result.read_text())
        self.assertEqual(record["integration"]["independent_expectation"], EXPECT)

    def test_staged_candidate(self):
        prepare(self.repo, self.root / "skills", "staged")
        index = self.repo / ".git/index"
        original = index.read_bytes()
        info = self.cli("prepare", "--index", "--initial", "--expect", "Reject without incrementing the count")
        self.assertEqual(info["not_in_index"], dict(unstaged=["relay.py"], untracked=["adapter.py"]))
        self.assertTrue(any("self.count += 1" in unit["patch"] for page in info["page"].values() for unit in page))
        example = dict(trigger="create(policy)", expected="CheckedSink", status="blocked", evidence="app.py:5")
        item = final(evidence="app.py:5", counterexamples=[example])
        body = dict(batches=batches(info["page"]), integration=item)
        self.cli("finalize", info["state"], body=body, code=2)
        self.assertEqual(self.cli("next", info["state"])["missing"], info["batches"])
        item.update(candidate_status="blocked", candidate_evidence="missing adapter.py in index")
        done = self.cli("finalize", info["state"], body=body, code=1)
        self.assertFalse(done["coverage_complete"])
        self.assertIn("candidate", done["blocked"])
        self.assertEqual(index.read_bytes(), original)

    def test_previous_requires_every_disposition(self):
        prepare(self.repo, self.root / "skills", "recheck")
        info = self.cli("prepare", "--previous", "build/prior.json", "--expect", EXPECT, *OUTPUTS)
        self.assertEqual(set(info["questions"]), {"prior.integration.1", "prior.integration.2"})
        state = info["state"]
        self.cli("reconcile", state, body=dict(batches=batches(info["page"])))
        self.assertEqual(self.cli("next", state)["next"], "finalize")
        self.cli("finalize", state, body=dict(integration=final()), code=2)
        issue = info["questions"]["prior.integration.2"]
        fixes = {"prior.integration.1": dict(status="fixed", evidence="wallet.py:2"),
                 "prior.integration.2": dict(status="confirmed", finding="integration.1", evidence="wallet.py:4")}
        item = final(findings=[issue], resolutions=fixes)
        item["counterexamples"][0].update(status="confirmed", finding="integration.1")
        done = self.cli("finalize", state, body=dict(integration=item), code=1)
        self.assertEqual(done["blocking"], 1)
        self.assertTrue(done["coverage_complete"])
        self.assertEqual(json.loads(self.result.read_text()), review(self.repo, "recheck", self.receipts,
                                                                    self.repo / "build/prior.json"))

    def test_pages_and_partial_reconcile(self):
        prepare(self.repo, self.root / "skills", "clean")
        write(self.repo / "many.py", "value = 12345\n" * 5000)
        info = self.cli("prepare", "--initial", "--expect", EXPECT)
        state = info["state"]
        self.assertIn("from_unit", info)
        self.cli("next", state, "--from-unit", "unknown", code=2)
        collected = defaultdict(list)
        seen = set()
        while True:
            for key, rows in info["page"].items():
                collected[key].extend(rows)
                for unit in rows:
                    self.assertNotIn(unit["id"], seen)
                    seen.add(unit["id"])
            if not info.get("from_unit"):
                break
            info = self.cli("next", state, "--from-unit", info["from_unit"])
        self.assertEqual(len(seen), info["units"])
        self.assertEqual(sum(u["patch"].count("+value = 12345") for page in collected.values() for u in page), 5000)
        pending = batches(collected)
        first = next(iter(pending))
        self.cli("reconcile", state, body=dict(batches={first: pending.pop(first)}))
        resumed = self.cli("next", state)
        self.assertEqual(resumed["missing"], len(pending))
        self.assertNotIn(first, resumed["page"])
        self.cli("finalize", state, body=dict(integration=final()), code=2)
        done = self.cli("finalize", state, body=dict(batches=pending, integration=final()))
        self.assertTrue(done["coverage_complete"])

    def test_invalid_dependency_cannot_poison_checkpoint(self):
        info = self.start(*OUTPUTS)
        state = info["state"]
        for extra in (dict(dependencies=[]), dict(dependencies=["../other"], dependency_basis="fixture")):
            with self.subTest(extra=extra):
                self.cli("reconcile", state, body=dict(batches=batches(info["page"], **extra)), code=2)
                self.assertFalse(list(self.receipts.glob("*.json")))
        good = batches(info["page"], dependencies=[], dependency_basis="local calculation")
        self.cli("reconcile", state, body=dict(batches=good))
        self.cli("finalize", state, body=dict(integration=final()))

    def test_reject_blank_arguments_and_overlapping_paths(self):
        prepare(self.repo, self.root / "skills", "clean")
        for opts in [("--previous", ""), ("--initial", "--base", ""), ("--initial", "--receipts", ""),
                     ("--initial", "--receipts", "build/result/ledger", "--result", "build/result"),
                     ("--initial", "--receipts", "build/ledger", "--result", "build/ledger/output.json"),
                     ("--initial", "--result", "tests/output.json")]:
            with self.subTest(opts=opts):
                self.cli("prepare", "--expect", EXPECT, *opts, code=2)
        self.cli("prepare", "--expect", "  ", "--initial", code=2)
        self.assertFalse(list(self.repo.rglob("review.json")))

    def test_distinct_sessions_and_occupied_result(self):
        info = self.start(*OUTPUTS)
        self.cli("prepare", "--initial", "--expect", "other", "--receipts", "build/review", code=2)
        write(self.result, "unrelated output")
        self.cli("finalize", info["state"], body=dict(batches=batches(info["page"]), integration=final()), code=2)
        self.assertEqual(self.result.read_text(), "unrelated output")
        self.assertFalse(list(self.receipts.glob("*.json")))

    def test_reject_visible_and_linked_outputs(self):
        prepare(self.repo, self.root / "skills", "clean")
        self.receipts.parent.mkdir()
        self.receipts.symlink_to(self.root, target_is_directory=True)
        self.cli("prepare", "--initial", "--expect", EXPECT, *OUTPUTS, code=2)
        write(self.repo / ".gitignore", "")
        self.cli("prepare", "--initial", "--expect", EXPECT, code=2)
        self.assertFalse(list(self.repo.rglob("review.json")))

    def test_checkpoint_and_directory_identity(self):
        info = self.start(*OUTPUTS)
        path = self.repo / info["state"]
        state = json.loads(path.read_text())
        write(path, dict(state, expect="changed"))
        self.cli("next", info["state"], code=2)
        write(path, state)
        self.receipts.rename(self.repo / "build/original")
        self.receipts.mkdir()
        self.cli("next", info["state"], code=2)
        self.assertFalse(self.result.exists())

    def test_changes_while_waiting_for_input(self):
        info = self.start(*OUTPUTS)
        body = dict(batches=batches(info["page"]), integration=final())
        self.cli("finalize", info["state"], body=body, on_read="source", code=2)
        self.assertEqual((self.repo / "wallet.py").read_text(), "changed = True\n")
        self.assertFalse(self.result.exists() or list(self.receipts.glob("*.json")))

    def test_redirect_while_waiting_for_input(self):
        info = self.start(*OUTPUTS)
        probe = self.repo / "probe"
        probe.mkdir()
        body = dict(batches=batches(info["page"]), integration=final())
        self.cli("finalize", info["state"], body=body, on_read="redirect", code=2)
        self.assertTrue(self.receipts.is_symlink())
        self.assertFalse(self.result.exists() or list(probe.iterdir()))

    def test_report_checks_headers_and_evidence_without_writes(self):
        report = self.repo / "tests/test-report.md"
        write(self.repo / "design-doc/orders/index.md", DESIGN)
        write(report, REPORT_START)
        data = self.cli("report", "--root", self.repo, code=1)
        self.assertTrue(data["headers"]["issues"])
        self.assertFalse(data["evidence"]["issues"])
        write(report, REPORT_START + REPORT_END)
        # Correct partial tables and links still do not constitute the standard report.
        good = self.cli("report", "--root", self.repo, code=1)
        self.assertFalse(good["headers"]["issues"] or good["evidence"]["issues"])
        self.assertFalse(good["format_ok"])
        self.assertTrue(any(i["file"] == "tests/test-report.md" for i in good["issues"]))
        wrong = REPORT_START.replace("UT-001", "UT-999") + REPORT_END
        write(report, wrong)
        self.assertTrue(self.cli("report", "--root", self.repo, code=1)["evidence"]["issues"])
        self.assertEqual(report.read_text(), wrong)
        self.assertFalse((self.repo / "build").exists())


if __name__ == "__main__":
    unittest.main()
