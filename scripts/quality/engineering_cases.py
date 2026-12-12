"""Cross-plugin control paths, requiring only isolated local Git projects."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import preflight_cases
from benchmark_fixtures import ROOT

SCRIPTS = ROOT/"plugins/inspector/skills/validator/scripts"


class Engineering(unittest.TestCase):
    def setUp(self):
        self.f = preflight_cases.Preflight()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.root = self.f.root
        self.f.write("README.md", "示例\n另一个要求")
        self.f.write("src/订单/order.py", "total = 1  # change\n")

    def invoke(self, tool, *args, code=0, scripts=SCRIPTS):
        result = subprocess.run(["sh", scripts/"run", "--no-install", tool, *args],
                                capture_output=True, text=True, env=self.f.env, cwd=self.root, timeout=30)
        self.assertEqual(result.returncode, code, (result.stderr+result.stdout)[:700])
        if result.returncode == 2:
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        return json.loads(result.stdout)

    def test_handoff_relocation_drift_and_mapping(self):
        files = ROOT/"plugins/engineer/skills/developer/scripts"
        rec = self.invoke("test_run.py", "--root", ".", "--role", "developer", "--module", "订单", "--",
                          sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/订单/unit", scripts=files)
        command = ["handoff.py", "--root", ".", "--receipt", rec["receipt"], "--request", "README.md"]
        report = self.invoke(*command, scripts=files)
        self.assertIn("2", report["missing_request_lines"])
        self.assertIn("订单-UT-001", report["missing_cases"])
        path = self.f.write("build/map.json", json.dumps({"cases":{"订单-UT-001":["test_order.Order.test_total"]}}))
        mapped = self.invoke(*command, "--map", path, scripts=files)
        self.assertEqual(mapped["matched_cases"], 1)
        self.assertNotEqual(report["handoff"], mapped["handoff"])
        dest = self.root.parent/"copy"
        shutil.copytree(self.root, dest)
        check = ["handoff.py", "--root", dest, "--verify", mapped["handoff"]]
        self.assertTrue(self.invoke(*check)["verified"])
        receipt = dest/mapped["handoff"]
        old = receipt.read_bytes()
        receipt.write_text(json.dumps(dict(json.loads(old),files=["../../elsewhere"])))
        self.invoke(*check, code=2)
        receipt.write_bytes(old)
        source = dest/"src/订单/order.py"
        source.write_text("total=2\n")
        self.invoke(*check, code=2)

    def test_bundle_is_independent_and_rechecks_versions(self):
        installed = self.root.parent/"plugin"
        shutil.copytree(SCRIPTS.parent, installed)
        args = ["contract_review.py", "--root", "design-doc", "--all", "--view", "bundle"]
        def check(*opts, code=0):
            return self.invoke(*args, *opts, code=code, scripts=installed/"scripts")
        cache = ["--cache-dir", "build/tests/runs/local/artifacts/cache"]
        self.assertEqual(check(*cache)["cache"], "miss")
        fresh = check(*cache)
        self.assertEqual(fresh["cache"], "hit")
        self.assertEqual(fresh["items"], check()["items"])
        ids = [item["id"] for item in fresh["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        decisions = dict(inventory_sha256=fresh["inventory_sha256"],
                         decisions=[dict(items=ids, status="未核实", basis="测试对账，不作业务结论")])
        path = self.f.write("build/decisions.json", json.dumps(decisions))
        self.assertFalse(check(*cache, "--decisions", path)["unaccounted"])
        self.f.write("src/订单/order.py", "total=3")
        check(*cache, "--decisions", path, code=2)
        module = self.f.fixture.module
        module.write_text(module.read_text().replace("**处理规则**", "处理规则"))
        drift = check(*cache)
        self.assertNotEqual(drift["cache"], "hit")
        self.assertTrue(any(item["kind"].startswith("模板·") for item in drift["items"]))

    def test_failed_event_cannot_be_relabelled(self):
        self.f.write("src/订单/order.py", "total = 2\n")
        result = self.invoke("test_run.py", "--root", ".", "--role", "validator", "--module", "订单",
                             "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests/订单/unit", code=1)
        path = self.root / result["receipt"]
        record = json.loads(path.read_bytes())
        record["status"] = "SKIPPED"
        record["cases"][0]["status"] = "PASS"
        record["counts"] = {"PASS": 1}
        path.write_text(json.dumps(record))
        error = self.invoke("report_draft.py", "--root", ".", "--ut", path, code=2)
        self.assertIn("events", error)

    def test_cache_does_not_hide_newly_existing_source(self):
        module = self.f.fixture.module
        module.write_text(module.read_text().replace("## 2.", "[入口](../../src/added.py)\n\n## 2."))
        args = ["contract_review.py", "--root", "design-doc", "--all", "--view", "bundle"]
        cache = ["--cache-dir", "build/tests/runs/local/artifacts/cache"]
        self.invoke(*args, *cache)
        self.f.write("src/added.py", "total = 1")
        current = self.invoke(*args, *cache)
        self.assertNotEqual(current["cache"], "hit")
        self.assertEqual(current["items"], self.invoke(*args)["items"])




if __name__ == "__main__":
    unittest.main()
