"""Offline controls for candidate selection and blind stack projects."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release_check as release
import stack_cases as stacks


class Candidate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / "source"
        self.repo.mkdir()
        release.git(self.repo, "init", "-q")
        self.source = self.repo / "含 空格"
        self.source.write_bytes(b"commit")
        (self.repo / ".gitignore").write_text("/build/\n")
        release.git(self.repo, "add", ".")
        release.git(self.repo, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "fixture")

    def test_index_and_commit_never_take_worktree_repairs(self):
        self.source.write_bytes(b"index")
        self.source.chmod(0o755)
        release.git(self.repo, "add", ".")
        self.source.write_bytes(b"worktree")
        (self.repo / "missing-import.py").write_text("ok = True\n")
        (self.repo / "build").mkdir()
        (self.repo / "build/ignored").write_text("ignored")
        admin = self.repo / ".git"
        before = {p: p.stat().st_mtime_ns for p in admin.rglob("*")}
        hashes = set()
        for mode in ("index", "commit", "worktree"):
            dest = self.root / mode
            report = release.export(self.repo, dest, mode, "HEAD")
            hashes.add(report["sha256"])
            self.assertEqual((dest / self.source.name).read_bytes(), mode.encode())
            self.assertEqual((dest / "missing-import.py").exists(), mode == "worktree")
            self.assertEqual(report["untracked"], ["missing-import.py"] if mode == "worktree" else [])
            self.assertFalse((dest / "build").exists())
            self.assertFalse((dest / ".git").exists())
        self.assertEqual(len(hashes), 3)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in admin.rglob("*")})

    def test_rejects_link_and_placeholder(self):
        link = self.repo / "helper"
        link.write_text("not staged")
        release.git(self.repo, "add", "-N", "helper")
        with self.assertRaisesRegex(ValueError, "intent-to-add"):
            release.export(self.repo, self.root / "placeholder", "index")
        link.unlink()
        link.symlink_to(self.source)
        release.git(self.repo, "add", "helper")
        for mode in ("worktree", "index"):
            with self.assertRaisesRegex(ValueError, "linked|regular"):
                release.export(self.repo, self.root / mode, mode)

    def test_rejects_unmerged_index(self):
        old = release.git(self.repo, "rev-parse", "HEAD:含 空格").strip()
        release.git(self.repo, "update-index", "--index-info", data=b"100644 " + old + b" 1\tconflict\n")
        with self.assertRaisesRegex(ValueError, "unmerged"):
            release.export(self.repo, self.root / "conflict", "index")

    def test_changing_candidate_cannot_pass(self):
        def restage(*args):
            self.source.write_bytes(b"changed while checking")
            release.git(self.repo, "add", ".")
            return {}

        with patch.object(release, "ROOT", self.repo), patch.object(release, "check", restage), \
                patch("sys.argv", ["release_check", "--index"]), redirect_stdout(StringIO()):
            self.assertEqual(release.main(), 1)
        result = next((self.repo / "build/validation").glob("release-*/summary.json"))
        self.assertIn("candidate changed", json.loads(result.read_text())["error"])

    def test_blind_projects_exclude_hidden_assertions(self):
        for name, factory in stacks.CASES.items():
            with self.subTest(stack=name):
                folder = self.root / name
                case = factory()
                report = stacks.prepare(folder, case)
                project = Path(report["project"])
                changed = release.git(project, "ls-files", "--others", "--exclude-standard", "-z")
                self.assertEqual(set(changed.decode().split("\0")[:-1]), set(case["files"]))
                for path, content in stacks.variant(case).items():
                    self.assertEqual((project / path).read_text(encoding="utf-8"), content)
                    self.assertNotIn(case["marker"], content)
                    self.assertNotIn(case["rubric"], content)
                self.assertIn(case["contract"], (project / "README.md").read_text(encoding="utf-8"))
                with patch.object(stacks.shutil, "which", return_value=None):
                    self.assertEqual(stacks.exercise(folder, case)["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
