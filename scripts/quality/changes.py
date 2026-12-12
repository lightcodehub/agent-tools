"""Offline, isolated CLI checks for inventory, locations, review and re-review."""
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


if __name__ == "__main__":
    unittest.main()
