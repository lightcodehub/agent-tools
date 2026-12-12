"""Offline, isolated CLI checks for inventory, locations, review and re-review."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SCRIPT = Path("plugins/inspector/skills/validator/scripts/change_review.py").resolve()


class Changes(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.receipts = self.root / "receipts"
        self.receipts.mkdir()
        self.git("init", "-q")
        (self.repo / ".gitattributes").write_text("config text\n")
        (self.repo / ".gitignore").write_text("/build/\n")
        (self.repo / "app").write_text("first\nsecond\n")
        (self.repo / "config").write_text("setting\n")
        (self.repo / "test").write_text("initial")
        self.git("add", ".")
        self.commit()
        (self.repo / "app").write_text("candidate\n")
        self.base = "HEAD"
        self.mode = ["--worktree"]
        self.stage = ["--initial"]

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args])

    def commit(self):
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def call(self, *args, code=0):
        p = subprocess.run([sys.executable, "-B", SCRIPT, "--root", self.repo,
                            "--base", self.base, *self.mode, *args],
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout[:300])
        if code == 2:
            self.assertNotIn("Traceback", p.stderr)
            return p.stderr
        return json.loads(p.stdout)

    def check(self, code=0):
        return self.call("--receipts", self.receipts, *self.stage, code=code)

    def write(self, name, data):
        (self.receipts / name).write_text(json.dumps(data))

    def batch(self, **overrides):
        b = self.call("--batch", "b0001")
        row = dict(batch=b["id"], plan_sha256=b["plan_sha256"], batch_sha256=b["batch_sha256"],
                   reviews=[dict(status="checked", units=[u["id"] for u in b["units"]],
                                 basis="fixture", evidence="app:1")], findings=[], followups=[])
        row.update(overrides)
        self.write("b0001.json", row)
        return row

    def integrate(self, **overrides):
        ledger = self.check(1)
        self.assertFalse(ledger["integrated"])
        result = dict(ledger_sha256=ledger["ledger_sha256"], basis="fixture",
                      counterexamples=[dict(trigger="bad input", expected="reject",
                                            evidence="app:1", status="checked")],
                      evidence="app:1", resolutions={}, findings=[])
        result.update(overrides)
        self.write("integration.json", result)
        return result

    def issue(self, **extra):
        return dict(dict(path="app", line=1, severity="高", trigger="fixture",
                         blocking=True, impact="test fails", evidence="app:1"), **extra)

    def test_exact_units_and_batch(self):
        self.assertEqual(self.check(1)["next_batch"], "b0001")
        self.assertIn("explicit", self.call("--receipts", self.receipts, code=2))
        for ids in ([], ["u00001", "u00001"], ["u99999"]):
            self.batch(reviews=[dict(status="checked", units=ids, basis="a", evidence="app:1")])
            self.check(2)
        self.batch(batch_sha256="old")
        self.check(2)
        self.batch()
        self.integrate()
        self.assertTrue(self.check()["coverage_complete"])
        self.batch(followups=["unresolved"])
        self.assertIn("stale integration", self.check(2))

    def test_prior(self):
        self.batch()
        self.integrate(findings=[self.issue()])
        old = self.check(1)
        previous = self.root / "prior.json"
        self.stage = ["--previous", previous]
        (self.repo / "app").write_text("next\n")
        (self.receipts / "integration.json").unlink()
        self.batch(findings=[self.issue(blocking=False)])
        for override in ({"findings": []}, {"blocking": 0}, {"version": {}}):
            previous.write_text(json.dumps(dict(old, **override)))
            self.assertIn("prior", self.check(2))
        previous.write_text(json.dumps(old))
        final = self.integrate()
        self.assertIn("resolve", self.check(2))
        decision = dict(status="confirmed", finding="b0001.1", evidence="app:1")
        final["resolutions"] = {"prior.integration.1": decision}
        self.write("integration.json", final)
        self.assertIn("downgrade_reason", self.check(2))
        decision["downgrade_reason"] = "documented change of scope"
        self.write("integration.json", final)
        self.assertEqual(self.check()["finding_ids"], ["b0001.1"])
        self.mode.extend(["--path", "app"])
        self.assertIn("scope", self.check(2))

    def test_locations(self):
        for n in (None, 0, 2, 99999):
            self.batch(findings=[self.issue(line=n)])
            self.check(2)
        self.batch(findings=[self.issue(line=2, side="base")])
        final = self.integrate(findings=[self.issue(path="missing")])
        self.assertIn("no file", self.check(2))
        final["findings"] = []
        self.write("integration.json", final)
        self.assertEqual(self.check(1)["blocking"], 1)

    def test_deletion_and_binary(self):
        (self.repo / "app").unlink()
        (self.repo / "bin").write_bytes(b"\x00\x01")
        self.batch(findings=[self.issue(side="base"), self.issue(path="bin", line=None)])
        self.integrate()
        self.assertEqual(self.check(1)["blocking"], 2)

    def test_focused_inputs(self):
        self.mode += ["--path", "app"]
        self.batch()
        self.integrate()
        self.check()
        for name, new in [("test", b"new"), ("config", b"setting\r\n")]:
            path = self.repo / name
            initial = path.read_bytes()
            path.write_bytes(new)
            self.assertIn("wrong snapshot", self.check(2))
            path.write_bytes(initial)
        (self.repo / "build").mkdir()
        extra = self.repo / "build/local"
        extra.write_text("A")
        self.mode.extend(["--input", "build/local"])
        before = self.call()["plan_sha256"]
        extra.write_text("B")
        self.assertNotEqual(before, self.call()["plan_sha256"])

    def test_index(self):
        self.git("add", "app")
        (self.repo / "app").write_text("unstaged\n")
        (self.repo / "new").write_text("untracked")
        self.mode = ["--index"]
        self.batch(findings=[self.issue(blocking=False)])
        self.assertIn("candidate", self.call("--batch", "b0001")["units"][0]["patch"])
        final = self.integrate(candidate_evidence="未核对候选")
        self.assertIn("candidate_status", self.check(2))
        self.write("integration.json", dict(final, candidate_status="blocked"))
        self.assertFalse(self.check(1)["coverage_complete"])
        self.write("integration.json", dict(final, candidate_status="static", candidate_evidence="git show :app"))
        self.assertEqual(self.check()["version"]["not_in_index"], dict(unstaged=["app"], untracked=["new"]))
        self.git("add", "-N", "new")
        self.assertIn("intent-to-add", self.call(code=2))

    def test_focused_index_and_unbound_inputs(self):
        self.mode += ["--path", "app"]
        original = self.call()
        (self.repo / "test").write_text("staged")
        self.git("add", "test")
        (self.repo / "test").write_text("initial")
        self.assertNotEqual(original["plan_sha256"], self.call()["plan_sha256"])
        (self.repo / "build").mkdir()
        (self.repo / "build/other").write_text("ignored")
        self.batch()
        self.integrate(findings=[self.issue(path="build/other")])
        self.assertIn("unbound", self.check(2))

    def test_file_to_directory(self):
        p = self.repo / "app"
        p.unlink()
        p.mkdir()
        (p / "part").write_text("new")
        units = [u for b in self.call()["batches"] for u in b["units"]]
        self.assertEqual({(u["path"], u["status"]) for u in units}, {("app", "D"), ("app/part", "?")})

    def test_commit(self):
        self.git("add", "app")
        self.commit()
        self.base = "HEAD~1"
        self.mode = ["--head", "HEAD"]
        self.batch(findings=[self.issue()])
        self.integrate()
        self.assertEqual(self.check(1)["blocking"], 1)

    def test_counterexamples(self):
        self.batch()
        final = self.integrate(counterexamples=[])
        self.assertIn("counterexamples", self.check(2))
        case = dict(trigger="rejected request", expected="nothing written", evidence="app:1", status="confirmed")
        final["counterexamples"] = [case]
        self.write("integration.json", final)
        self.assertIn("finding", self.check(2))
        case["status"] = "blocked"
        self.write("integration.json", final)
        self.assertEqual(self.check(1)["blocked"], ["counterexample.1"])

    def reusable_batch(self, deps):
        batch = self.call("--batch", "b0001")
        reviews = [dict(units=[u["id"]], status="checked", basis="independent behavior", evidence=u["path"] + ":1",
                        dependencies=deps.get(u["path"], []), dependency_basis="reviewed entry and callers")
                   for u in batch["units"]]
        self.batch(reviews=reviews)

    def prepare_recheck(self, old, recheck=()):
        prev, impact = self.root / "prior.json", self.root / "impact.json"
        prev.write_text(json.dumps(old))
        current = self.call()
        impact.write_text(json.dumps(dict(plan_sha256=current["plan_sha256"],
                                         previous_sha256=old["result_sha256"],
                                         basis="verified caller graph", recheck=recheck)))
        self.receipts = self.root / "next"
        self.receipts.mkdir(exist_ok=True)
        self.mode.extend(["--reuse", str(impact), "--previous", str(prev)])
        self.stage = []

    def test_reuse_filter_and_integration(self):
        (self.repo / "other").write_text("reviewed")
        self.reusable_batch({"other": ["config"]})
        self.integrate()
        old = self.check()
        (self.repo / "app").write_text("now fixed")
        (self.repo / "aaa").write_text("changes numbering")
        self.prepare_recheck(old)
        plan = self.call()
        self.assertEqual(plan["reuse"]["files"], ["other"])
        self.assertEqual([u["path"] for u in plan["batches"][0]["units"]], ["aaa", "app"])
        self.assertEqual(self.call("--summary")["reused_units"], 1)
        self.assertFalse(self.check(1)["integrated"])
        self.batch()
        self.integrate()
        result = self.check()
        self.assertEqual(result["reviewed_units_required"], 2)
        self.assertEqual(result["static_evidence"]["other"], old["static_evidence"]["other"])
        (self.repo / "config").write_text("new")
        self.assertIn("impact", self.check(2))

    def test_transitive_dependencies_and_manual_scope(self):
        (self.repo / "bridge").write_text("service")
        (self.repo / "isolated").write_text("separate")
        self.reusable_batch({"app": ["bridge"], "bridge": ["test"]})
        self.integrate()
        old = self.check()
        (self.repo / "test").write_text("replacement")
        self.prepare_recheck(old, ["isolated"])
        plan = self.call()
        self.assertEqual(plan["reuse"]["files"], [])
        self.assertEqual({u["path"] for b in plan["batches"] for u in b["units"]},
                         {"app", "bridge", "test", "isolated"})
        self.assertEqual(self.check(1)["missing"], ["b0001", "b0002"])

    def test_old_finding_excludes_file_and_needs_disposition(self):
        (self.repo / "other").write_text("independent")
        self.reusable_batch({})
        self.integrate(findings=[self.issue()])
        old = self.check(1)
        self.prepare_recheck(old)
        self.assertEqual(self.call()["reuse"]["files"], ["other"])
        self.batch()
        self.integrate()
        self.assertIn("resolve", self.check(2))

    def test_no_automatic_reuse_and_explicit_input(self):
        extra = self.repo / "build/input"
        extra.parent.mkdir()
        extra.write_text("first")
        self.mode += ["--input", "build/input"]
        self.reusable_batch({})
        self.integrate()
        old = self.check()
        self.prepare_recheck(old)
        self.assertFalse(self.call()["batches"])
        self.assertFalse(self.check(1)["coverage_complete"])
        self.integrate()
        self.assertTrue(self.check()["coverage_complete"])
        self.mode = self.mode[:3]
        extra.write_text("next")
        self.prepare_recheck(old)
        self.assertTrue(self.call()["reuse"]["fallback"])
        self.assertTrue(self.call()["batches"])

    def test_committed_reuse_and_baseline_change(self):
        self.git("add", "app")
        self.commit()
        self.base, self.mode = "HEAD~1", ["--head", "HEAD"]
        self.reusable_batch({"app": ["test"]})
        self.integrate()
        old = self.check()
        (self.repo / "other").write_text("new")
        self.git("add", "other")
        self.commit()
        self.base = "HEAD~2"
        self.prepare_recheck(old)
        self.assertEqual(self.call()["reuse"]["files"], ["app"])
        self.mode, self.base = ["--head", "HEAD"], "HEAD~1"
        self.prepare_recheck(old)
        self.assertTrue(self.call()["reuse"]["fallback"])

    def test_index_reuse_never_carries_test_result(self):
        self.git("add", "app")
        self.mode = ["--index"]
        self.reusable_batch({"app": ["config"]})
        self.integrate(candidate_status="tested", candidate_evidence="index copy")
        old = self.check()
        self.prepare_recheck(old)
        self.assertFalse(self.call()["batches"])
        self.integrate()
        self.assertIn("candidate_evidence", self.check(2))

    def test_rule_and_dependency_drift(self):
        # A partial stage of an unchanged dependency changes the review boundary.
        (self.repo / "config").write_text("staged-1")
        self.git("add", "config")
        (self.repo / "config").write_text("setting\n")
        self.mode += ["--path", "app"]
        self.reusable_batch({"app": ["config"]})
        self.integrate()
        old = self.check()
        (self.repo / "config").write_text("staged-2")
        self.git("add", "config")
        (self.repo / "config").write_text("setting\n")
        self.prepare_recheck(old)
        self.assertTrue(self.call()["reuse"]["fallback"])
        self.assertEqual(self.check(1)["previous_sha256"], old["result_sha256"])

    def test_extra_symlink_is_not_a_fingerprint(self):
        (self.repo / "build").mkdir()
        (self.repo / "build/local").symlink_to("../config")
        self.assertIn("real file", self.call("--input", "build/local", code=2))

    def test_index_stable_through_reconciliation(self):
        sys.path.insert(0, str(SCRIPT.parent))
        self.addCleanup(sys.path.pop, 0)
        import change_review
        from argparse import Namespace

        self.git("add", "app")
        self.mode = ["--index"]
        self.reusable_batch({"app": ["config"]})
        self.integrate(candidate_status="tested", candidate_evidence="index copy")
        args = Namespace(root=self.repo, base="HEAD", index=True, worktree=False, head=None, path=[], input=[])
        snapshot = change_review.Snapshot(self.repo)
        plan, _ = change_review.inventory(args, snapshot)
        (self.repo / "config").write_text("concurrent")
        self.git("add", "config")
        with self.assertRaisesRegex(ValueError, "index changed"):
            change_review.reconcile(plan, self.receipts, None, snapshot, {})

    def test_rule_change_disables_reuse(self):
        self.reusable_batch({})
        self.integrate()
        old = self.check()
        old.pop("result_sha256")
        old["version"]["rules_sha256"] = "outdated"
        data = json.dumps(old, sort_keys=True, separators=(",", ":")).encode()
        old["result_sha256"] = hashlib.sha256(data).hexdigest()
        self.prepare_recheck(old)
        plan = self.call()
        self.assertIn("rules", plan["reuse"]["fallback"])
        self.assertEqual(len(plan["batches"]), 1)

    def test_large_delta_replays_only_unaffected_static_evidence(self):
        # Deterministic, fully reviewable example: each provider returns its number.
        feature = self.repo / "rates"
        feature.mkdir()
        for i in range(500):
            (feature / f"r{i:03}.py").write_text(f"fee = {i}\n")
        self.git("add", "rates")
        self.commit()
        self.mode, self.base = ["--head", "HEAD"], "HEAD~1"
        initial = self.call()
        self.assertEqual(initial["risk"]["level"], "complex")
        self.assertEqual(initial["files"], 500)
        for batch in initial["batches"]:
            rows = []
            for u in batch["units"]:
                name = u["path"]
                expected = int(Path(name).stem[1:])
                self.assertEqual((self.repo / name).read_text(), f"fee = {expected}\n")
                deps = ["rates/r000.py"] if expected == 10 else []
                rows.append(dict(status="checked", units=[u["id"]], basis="fixed numeric fee",
                                 evidence=f"{name}:1", dependencies=deps, dependency_basis="fixture contract"))
            self.write(batch["id"]+".json", dict(plan_sha256=initial["plan_sha256"],
                       batch=batch["id"], batch_sha256=batch["batch_sha256"],
                       reviews=rows, findings=[], followups=[]))
        self.integrate()
        prior = self.check()
        for i in range(5):
            (feature / f"r{i:03}.py").write_text(f"fee = {i+1}\n")
        self.git("add", "rates")
        self.commit()
        self.base = "HEAD~2"
        self.prepare_recheck(prior, ["rates/r020.py"])
        plan = self.call()
        review = {u["path"] for b in plan["batches"] for u in b["units"]}
        self.assertEqual(review, {f"rates/r{i:03}.py" for i in [0, 1, 2, 3, 4, 10, 20]})
        self.assertEqual(len(plan["reuse"]["units"]), 493)
        self.assertFalse(self.check(1)["coverage_complete"])
        for batch in plan["batches"]:
            rows = []
            for unit in batch["units"]:
                number = int(Path(unit["path"]).stem[1:])
                value = number + (number < 5)
                self.assertEqual((self.repo / unit["path"]).read_text(), f"fee = {value}\n")
                rows.append(dict(units=[unit["id"]], basis="new rate", status="checked",
                                 evidence=f"{unit['path']}:1"))
            self.write(batch["id"]+".json", dict(plan_sha256=plan["plan_sha256"],
                       batch=batch["id"], batch_sha256=batch["batch_sha256"],
                       reviews=rows, findings=[], followups=[]))
        self.integrate()
        final = self.check()
        self.assertEqual(final["units"], final["reviewed_units_required"] + len(final["reuse"]["units"]))
        self.assertTrue(final["coverage_complete"])


if __name__ == "__main__":
    unittest.main()
