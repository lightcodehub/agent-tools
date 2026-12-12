"""Cross-plugin control paths, requiring only isolated local Git projects."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import preflight_cases
import multi_acceptance_cases as multi
from benchmark_fixtures import ROOT

SCRIPTS = ROOT/"plugins/inspector/skills/validator/scripts"
DEVELOPER = ROOT/"plugins/engineer/skills/developer/scripts"
sys.path.insert(0, str(SCRIPTS))
from delivery import digest
from test_origin import case_suites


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

    def run_developer(self, module, folder):
        return self.invoke("test_run.py", "--root", ".", "--role", "developer", "--module", module,
                           "--", sys.executable, "-B", "-m", "unittest", "discover", "-s", folder,
                           scripts=DEVELOPER)["receipt"]

    def two_modules(self):
        job = multi.MultiAcceptance()
        job.setUp()
        self.addCleanup(job.doCleanups)
        self.f, self.root = job.project, job.root

    def test_wrong_developer_source_fails_preflight_creation_and_reverification(self):
        self.two_modules()
        wrong = self.run_developer("订单", "tests/计价/unit")
        for tool, extra in (("preflight.py", []), ("handoff.py", ["--request", "README.md"])):
            result = self.invoke(tool, "--root", ".", "--receipt", wrong, *extra, code=1, scripts=DEVELOPER)
            self.assertIn("belongs to 计价", str(result["issues"]))
        good = self.run_developer("订单", "tests/订单/unit")
        handoff = self.invoke("handoff.py", "--root", ".", "--request", "README.md",
                              "--receipt", good, scripts=DEVELOPER)["handoff"]
        path = self.root/handoff
        data = json.loads(path.read_text())
        data.pop("index_sha256")
        data["receipts"] = {wrong: digest((self.root/wrong).read_bytes())}
        path.write_text(json.dumps(dict(data, index_sha256=digest(data))))
        error = self.invoke("handoff.py", "--root", ".", "--verify", handoff, code=2)
        self.assertIn("belongs to 计价", error)

    def test_same_name_in_another_module_remains_unmapped(self):
        self.two_modules()
        order = self.run_developer("订单", "tests/订单/unit")
        price = self.run_developer("计价", "tests/计价/unit")
        path = self.f.write("build/one.json", json.dumps({"cases":{"订单-UT-001":[multi.TARGET]}}))
        data = self.invoke("handoff.py", "--root", ".", "--request", "README.md",
                           "--receipt", order, "--receipt", price, "--map", path, scripts=DEVELOPER)
        self.assertEqual(data["unmapped_tests"], [multi.TARGET])
        self.assertIn("计价-UT-001", data["missing_cases"])

    def test_shards_must_be_distinguishable_in_the_selected_final_run(self):
        folder = "tests/订单/unit"
        text = (self.root/folder/"test_order.py").read_text()
        other = self.f.write(folder+"/shard/test_order.py", text)
        order = self.run_developer("订单", folder)
        shard = self.run_developer("订单", folder+"/shard")
        retry = self.run_developer("订单", folder)
        for second, expected in ((shard, "distinct sources"), (retry, "final attempt")):
            args = ["--root", ".", "--receipt", order, "--receipt", second]
            for tool, extra in (("preflight.py", []), ("handoff.py", ["--request", "README.md"])):
                issues = self.invoke(tool, *args, *extra, scripts=DEVELOPER, code=1)["issues"]
                self.assertIn(expected, str(issues))
                self.assertIn(multi.TARGET, str(issues))
                if second == shard:
                    self.assertIn("unit/shard/test_order.py", str(issues))
        other.write_text(text.replace("test_total", "test_distinct"))
        order = self.run_developer("订单", folder)
        shard = self.run_developer("订单", folder+"/shard")
        path = self.f.write("build/one.json", json.dumps({"cases":{"订单-UT-001":[multi.TARGET]}}))
        actual = self.invoke("handoff.py", "--root", ".", "--request", "README.md",
                             "--receipt", order, "--receipt", shard, "--map", path, scripts=DEVELOPER)
        self.assertEqual(actual["unmapped_tests"], ["test_order.Order.test_distinct"])

    def test_same_name_is_not_a_match_in_another_suite(self):
        self.f.fixture.write(it=True)
        self.f.write("tests/订单/integration/test_order.py", (self.root/"tests/订单/unit/test_order.py").read_text())
        ut = self.run_developer("订单", "tests/订单/unit")
        it = self.run_developer("订单", "tests/订单/integration")
        name = "test_order.Order.test_total"
        one = self.f.write("build/one.json", json.dumps({"cases":{"订单-UT-001":[name]}}))
        both = self.f.write("build/both.json", json.dumps({"cases":{"订单-UT-001":[name], "订单-IT-001":[name]}}))
        cmd = ["handoff.py", "--root", ".", "--request", "README.md", "--receipt", ut]
        self.invoke(*cmd, "--map", both, scripts=DEVELOPER, code=2)
        unmapped = self.invoke(*cmd, "--receipt", it, "--map", one, scripts=DEVELOPER)
        self.assertEqual(unmapped["unmapped_tests"], [name])
        valid = self.invoke(*cmd, "--receipt", it, "--map", both, scripts=DEVELOPER)
        self.assertEqual(valid["matched_cases"], 2)
        self.assertEqual(valid["unmapped_tests"], [])

    def test_existing_rendered_interval_remains_verifiable(self):
        module = self.f.fixture.module
        text = module.read_text()
        row = next(l for l in text.splitlines() if l.startswith("| `订单-UT-001`"))
        ids = ["订单-UT-001", "订单-UT-002", "订单-UT-003"]
        text = text.replace(row, "\n".join(row.replace("订单-UT-001", case) for case in ids))
        module.write_text(text.replace("[示例](#create)示例 | 示例 |",
                                       "[示例](#create)示例 | `订单-UT-001` 至 `订单-UT-003` |"))
        rec = self.run_developer("订单", "tests/订单/unit")
        data = self.invoke("handoff.py", "--root", ".", "--receipt", rec,
                           "--request", "README.md", scripts=DEVELOPER)
        path = self.root/data["handoff"]
        record = json.loads(path.read_text())
        record.pop("index_sha256")
        criterion, = record["coverage"]["criteria"].values()
        self.assertEqual(criterion["cases"], ids)
        for old, code in ((ids[::2], 0), (ids[1:], 2)):
            criterion["cases"] = old
            path.write_text(json.dumps(dict(record, index_sha256=digest(record))))
            self.invoke("handoff.py", "--root", ".", "--verify", data["handoff"], code=code)

    def test_native_and_nonstandard_sources(self):
        case = {"name":"test_total", "package":"example.org/project/tests/订单/unit"}
        receipt = dict(framework="go", cases=[case], module="订单", argv=["go","test","./..."])
        self.assertEqual(case_suites(self.root, receipt), ["UT"])
        with self.assertRaisesRegex(ValueError, "belongs to"):
            case_suites(self.root, dict(receipt, module="计价"))
        log = [dict(type="start"), dict(type="suite", suite={"id": 1, "path": "tests/订单/integration/order.dart"}),
               dict(type="testStart", test={"id": 0, "name": "loading"}),
               dict(type="testDone", testID=0, result="success", hidden=True, skipped=False),
               dict(type="testStart", test={"id": 2, "suiteID": 1, "name": "test_total"}),
               dict(type="testDone", testID=2, result="success", hidden=False, skipped=False),
               dict(type="done", success=True)]
        path = self.f.write("build/dart.log", "\n".join(map(json.dumps, log)))
        dart = dict(receipt, cases=[{"name":"test_total", "status":"PASS"}], framework="dart",
                    argv=["dart", "test"], events="build/dart.log", events_sha256=digest(path.read_bytes()))
        self.assertEqual(case_suites(self.root, dart), ["IT"])
        with self.assertRaisesRegex(ValueError, "belongs to"):
            case_suites(self.root, dict(dart, module="计价"))
        with self.assertRaisesRegex(ValueError, "expected unit"):
            case_suites(self.root, dart, "unit")
        path.write_text("\n".join(map(json.dumps, log[:1]+log[2:])))
        dart.update(argv=["flutter", "test", "tests/订单/integration"], events_sha256=digest(path.read_bytes()))
        self.assertEqual(case_suites(self.root, dart), ["IT"])
        self.assertEqual(case_suites(self.root, dict(receipt, cases=[])), [])
        xml = b'<testsuite><testcase name="test_total"/></testsuite>'
        self.f.write("build/junit.xml", xml.decode())
        junit = dict(receipt, framework="junit", argv=["pytest","custom_tests"], cwd=str(self.root),
                     events="build/junit.xml", events_sha256=digest(xml))
        self.assertEqual(case_suites(self.root, junit), [None])
        with self.assertRaisesRegex(ValueError, "belongs to"):
            case_suites(self.root, dict(junit, argv=["pytest", "tests/计价/unit"]))
        file = self.f.write("build/junit.xml", xml.decode().replace('name=', 'classname="tests.计价.unit.order" name='))
        with self.assertRaisesRegex(ValueError, "belongs to"):
            case_suites(self.root, dict(junit, events_sha256=digest(file.read_bytes())))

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
