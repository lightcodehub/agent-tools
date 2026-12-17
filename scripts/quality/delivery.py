"""Exercise the temporary delivery ledger with no Git repository, network or external packages."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "shared/scripts/delivery.py"
STATE = "build/tests/runs/current/artifacts/delivery.json"
MODULE = "design-doc/jobs/index.md"
DESIGN = """# 模块：任务
> 实施时间: —
> 模块状态: ⏳ 待实现

## 8. 测试设计
| 场景 | 预期 | 状态 |
| --- | --- | --- |
| 取消 | 停止 | ⏳ 待实现 |
| 已取消 | 不再写入 | ⏳ 待实现 |
## 9. 实施计划
| 步骤 | 状态 |
| --- | --- |
| 1 | ⏳ 待实现 |
## 10. 验收标准
| 对应需求 | 状态 |
| --- | --- |
| 取消 | ⏳ 待实现 |
| 禁止写入 | ⏳ 待实现 |
"""
ROWS = ("1=jobs.py:1,test.py:1,dev.txt:2", "2=jobs.py:2,test.py:2,dev.txt:3")
REVIEW = ("1=review.txt:2", "2=review.txt:3")
INPUTS = ("jobs.py", "test.py", "config")


class Delivery(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.save("request.txt", "取消时停止任务\n\n禁止后续写入\n")
        self.save("design-doc/index.md", "用户可以取消任务")
        self.save(MODULE, DESIGN)
        self.save("jobs.py", "stop()\nreturn\n")
        self.save("test.py", "assert stopped\nassert not written\n")
        self.save("config", "local\n")
        self.save("failure", "取消未停止\n已能复现\n定位到重试吞掉取消\n")
        self.ledger = self.root / STATE

    def save(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    def cli(self, *args, reject=False):
        before = self.ledger.read_bytes() if self.ledger.exists() else None
        result = subprocess.run([sys.executable, "-B", "-S", SCRIPT, STATE, *args], cwd=self.root,
                                capture_output=True, text=True, timeout=10)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, 2 if reject else 0, result.stderr or result.stdout)
        if reject or not args:
            self.assertEqual(before, self.ledger.read_bytes() if self.ledger.exists() else None)
        if not reject:
            return json.loads(result.stdout)

    def start(self):
        self.cli("init", "request.txt")
        self.cli("design", f"1={MODULE}:17", f"2={MODULE}:18")
        self.cli("authorize", "--approved", "用户审核成稿", "--develop", "按这版实现")
        return self.cli("candidate", *INPUTS)["candidate_sha256"]

    def receipts(self, version, session="v1"):
        self.save("dev.txt", f"self-test {version}\nPASS 停止\nPASS 未写入\n")
        self.save("review.txt", f"accept {version} {session}\nPASS 独立验证停止\nPASS 独立验证零写入\n")

    def complete(self):
        version = self.start()
        self.receipts(version)
        self.cli("self-test", *ROWS)
        self.assertEqual(self.cli("accept", "--session", "v1", *REVIEW)["next"], "complete")
        return version

    def test_omitted_commitment_and_partial_restart(self):
        self.assertEqual(len(self.cli("init", "request.txt")["missing"]), 2)
        self.cli("init", "request.txt", reject=True)
        self.cli("design", f"1={MODULE}:99", reject=True)
        self.cli("design", f"1={MODULE}:17")
        self.assertEqual(self.cli()["missing"], {"2": "禁止后续写入"})
        self.cli("authorize", "--approved", "同意", reject=True)
        self.cli("design", f"2={MODULE}:18")
        self.assertEqual(self.cli("authorize", "--approved", "通过")["missing"], ["develop"])
        self.cli("candidate", *INPUTS, reject=True)
        self.cli("authorize", "--develop", "开发")
        self.receipts(self.cli("candidate", *INPUTS)["candidate_sha256"])
        self.cli("self-test", "1=jobs.py:1,failure:2,dev.txt:2", reject=True)
        self.cli("self-test", ROWS[0])
        self.assertEqual(self.cli()["missing"], {"2": "禁止后续写入"})
        self.cli("accept", "--session", "v1", *REVIEW, reject=True)
        self.cli("self-test", ROWS[1])
        self.cli("accept", "--session", "v1", "1=dev.txt:2", reject=True)
        self.cli("accept", "--session", "v1", REVIEW[0])
        self.assertEqual(self.cli()["missing"], {"2": "禁止后续写入"})
        self.cli("accept", "--session", "v1", REVIEW[1])
        self.assertEqual(self.cli()["next"], "complete")

    def test_bound_source_and_design(self):
        self.complete()
        updated = DESIGN.replace("⏳ 待实现", "✅ 已完成 (2026-12-12)").replace("—", "2026-12-12")
        self.save(MODULE, updated)
        self.assertEqual(self.cli()["next"], "complete")
        self.save(MODULE, updated.replace("不再写入", "仍可写入"))
        self.assertEqual(self.cli()["next"], "design")
        self.cli("candidate", *INPUTS, reject=True)
        self.save(MODULE, updated)
        self.save("design-doc/index.md", "限制任务取消")
        self.assertEqual(self.cli()["next"], "design")
        self.save("request.txt", "撤回取消")
        self.assertEqual(self.cli()["next"], "init")
        self.cli("design", f"1={MODULE}:17", reject=True)

    def test_old_pass_and_session_rejected(self):
        version = self.complete()
        for name in INPUTS:
            path = self.root / name
            original = path.read_text(encoding="utf-8")
            self.save(name, original + "changed")
            self.assertEqual(self.cli()["next"], "candidate")
            self.save(name, original)
        self.save("jobs.py", "stop_all()\nreturn\n")
        updated = self.cli("candidate", *INPUTS)["candidate_sha256"]
        self.assertNotEqual(version, updated)
        self.cli("self-test", *ROWS, reject=True)
        old = (self.root / "review.txt").read_text(encoding="utf-8")
        self.receipts(updated, "v2")
        self.cli("self-test", *ROWS)
        self.save("review.txt", old)
        self.cli("accept", "--session", "v2", *REVIEW, reject=True)
        self.receipts(updated)
        self.cli("accept", "--session", "v1", *REVIEW, reject=True)
        self.receipts(updated, "v2")
        self.cli("accept", "--session", "v2", *REVIEW)
        self.save("review.txt", "无同版验收依据")
        self.assertEqual(self.cli()["next"], "accept")
        (self.root / "dev.txt").unlink()
        self.assertEqual(self.cli()["next"], "self-test")

    def test_design_return_needs_new_approval(self):
        self.start()
        self.assertEqual(self.cli("issue", "design", "缺失败场景", "failure:1")["next"], "design")
        self.cli("design", f"1={MODULE}:17", f"2={MODULE}:18")
        self.cli("authorize", "--approved", "原审核", reject=True)
        self.save(MODULE, DESIGN + "\n失败后禁止写入\n")
        self.assertEqual(self.cli("design", f"1={MODULE}:17", f"2={MODULE}:18")["next"], "authorize")

    def test_advance_instruction_and_return_across_sessions(self):
        # Each CLI call starts fresh. Pre-authorization alone cannot start implementation.
        self.cli("init", "request.txt")
        self.cli("design", f"1={MODULE}:17", f"2={MODULE}:18")
        instruction = "审核后仅实施本模块，保留禁止写入约束"
        self.assertEqual(self.cli("authorize", "--develop", instruction)["missing"], ["approved"])
        self.cli("candidate", *INPUTS, reject=True)
        self.assertEqual(self.cli("authorize", "--approved", "本版通过")["next"], "candidate")
        self.receipts(self.cli("candidate", *INPUTS)["candidate_sha256"])
        self.assertEqual(self.cli("self-test", *ROWS)["next"], "accept")
        self.assertEqual(self.cli("issue", "test", "断言遗漏", "failure:1",
                                  "--session", "first")["next"], "fix-test")
        self.save("test.py", "assert stopped\nassert not written and not retried\n")
        version = self.cli("candidate", *INPUTS)["candidate_sha256"]
        self.receipts(version, "second")
        self.cli("self-test", *ROWS)
        self.assertEqual(self.cli("accept", "--session", "second", *REVIEW)["next"], "complete")
        state = json.loads(self.ledger.read_text())
        self.assertEqual(state["authorize"]["develop"], instruction)
        self.assertEqual(state["items"]["2"], "禁止后续写入")
        self.assertEqual(state["sessions"], ["first", "second"])

    def test_repair_pause_resume_and_fresh_recheck(self):
        self.complete()
        problem = ("issue", "code", "未停止", "failure:1")
        self.assertEqual(self.cli(*problem)["next"], "fix-code")
        self.cli("candidate", *INPUTS, reject=True)
        self.save("jobs.py", "stop_later()\nreturn")
        self.cli("candidate", *INPUTS)
        self.assertEqual(self.cli(*problem)["next"], "diagnose")
        self.cli("resume", "重试", "failure:1", reject=True)
        self.cli("candidate", *INPUTS, reject=True)
        self.assertEqual(self.cli("resume", "修正重试分支", "failure:3")["next"], "fix-code")
        self.save("jobs.py", "stop_now()\nreturn")
        self.receipts(self.cli("candidate", *INPUTS)["candidate_sha256"], "v2")
        self.assertEqual(self.cli("self-test", *ROWS)["next"], "accept")
        self.assertEqual(self.cli("accept", "--session", "v2", *REVIEW)["next"], "complete")

    def test_progress_and_environment(self):
        self.start()
        problem = ("issue", "test", "缺断言", "failure:1")
        self.assertEqual(self.cli(*problem)["next"], "fix-test")
        self.assertEqual(self.cli(*problem, "--progress", "failure:2")["next"], "fix-test")
        self.cli(*problem, "--progress", "failure:2", reject=True)
        self.assertEqual(self.cli("issue", "environment", "依赖缺失", "failure:1")["next"], "blocked")
        self.cli("candidate", *INPUTS, reject=True)
        self.cli("resume", "已恢复环境", "failure:2", reject=True)
        self.assertEqual(self.cli("resume", "已恢复环境", "failure:3")["next"], "fix-test")

    def test_mixed_receipt_and_failed_session(self):
        version = self.start()
        self.save("dev.txt", f"self-test {version}\nPASS 停止\nself-test old\nPASS 禁止写入")
        self.cli("self-test", ROWS[0], reject=True)
        self.receipts(version)
        self.cli("self-test", *ROWS)
        self.cli("issue", "code", "仍在写入", "failure:1", "--session", "v1")
        self.save("jobs.py", "stop_now()\nreturn")
        self.receipts(self.cli("candidate", *INPUTS)["candidate_sha256"])
        self.cli("self-test", *ROWS)
        self.cli("accept", "--session", "v1", *REVIEW, reject=True)

    def test_confirmed_input_and_invalid_ledger(self):
        self.save("list.json", '["取消", null]')
        self.cli("init", "--confirmed", "list.json", reject=True)
        self.save("list.json", '["取消", "禁止写入"]')
        self.assertEqual(self.cli("init", "--confirmed", "list.json")["missing"]["2"], "禁止写入")
        self.save(STATE, self.ledger.read_text(encoding="utf-8").replace("禁止写入", "允许写入"))
        self.cli(reject=True)


if __name__ == "__main__":
    unittest.main()
