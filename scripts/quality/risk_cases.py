"""Offline checks for advisory review depth and topic routing."""
from pathlib import Path
import sys
import unittest

sys.dont_write_bytecode = True
SKILL = Path(__file__).resolve().parents[2] / "plugins/inspector/skills/validator"
sys.path.insert(0, str(SKILL / "scripts"))
from change_review import method
from review_risk import assess


def risk(*changes):
    """One batch per method, with real diff headers and caller-controlled hunk lines."""
    groups, contents = {}, {}
    for n, (path, body) in enumerate(changes):
        kind = method(path)
        uid = f"u{n}"
        groups.setdefault(kind, []).append(dict(path=path, id=uid, offset=0))
        contents[uid] = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n{body}\n".encode()
    return assess([dict(method=k, units=v) for k, v in groups.items()], contents)


class Risk(unittest.TestCase):
    def test_one_changed_line(self):
        cases = [
            ("src/quota.go", "-defer mu.Unlock()", "concurrency"),
            ("src/job.go", "-if ctx.Err() != nil {", "async-cancellation"),
            ("src/rows.py", '+db.execute("DELETE FROM rows")', "persistence"),
            ("src/orders.go", '+query := "DELETE FROM orders"', "persistence"),
            ("src/archive.py", "+repo.delete_by_id(item.id)", "persistence"),
            ("src/main.sql", "+DROP TABLE jobs", "persistence"),
            ("src/restore.py", "+session.rollback()", "transaction-recovery"),
            ("src/command.go", "+service.resumeUpgrade(ctx)", "transaction-recovery"),
            ("migrations/04.sql", "+SELECT 1", "transaction-recovery"),
            ("server/roles.ts", "-if (!hasPermission(user)) return", "api-compatibility"),
            ("server/view.py", "-if not is_authorized(user): return", "api-compatibility"),
            ("api/service.proto", "-string name = 1;", "api-compatibility"),
            ("src/cache.py", "+os.remove(path)", "file-operations"),
            (".github/workflows/ci.yaml", "-  needs: tests", "build-deployment"),
        ]
        topics = {"test-effectiveness"}
        for path, body, topic in cases:
            with self.subTest(path=path):
                result = risk((path, body))
                self.assertEqual(result["level"], "complex")
                self.assertIn(topic, result["topics"])
                self.assertIn(path, " ".join(result["reasons"]))
                self.assertNotIn(body, " ".join(result["reasons"]))
                topics.update(result["topics"])
        folder = SKILL / "references/review"
        index = (folder / "index.md").read_text(encoding="utf-8")
        self.assertEqual(topics, {f.stem for f in folder.glob("*.md")} - {"index"})
        for topic in topics:
            self.assertIn(f"]({topic}.md)", index)

    def test_prose_strings_comments_and_context(self):
        for path, body in [
            ("README.md", "+os.remove(name)"),
            ("tests/test-report.md", "+cancel()"),
            ("recovery/notes.txt", "+rollback()"),
            ("src/job.go", "+// mu.Lock()\n+v := 3 // cancel()"),
            ("src/labels.py", '+label = "mutex, transaction, os.remove(path)"'),
            ("src/log.py", '+print("DELETE FROM rows")'),
            ("src/logic.py", " session.rollback()\n-value = 2\n+value = 3"),
        ]:
            with self.subTest(path=path):
                result = risk((path, body))
                self.assertEqual(result["level"], "small")
                self.assertEqual(result["topics"], [])

    def test_test_code_does_not_imply_production_risk(self):
        result = risk(("tests/migrations/old.sql", "-DROP TABLE x"), ("job_test.go", "+cancel()"))
        self.assertEqual(result["topics"], ["test-effectiveness"])
        self.assertEqual(result["level"], "small")

    def test_limits(self):
        for lines, level in [(40, "small"), (41, "normal"), (499, "normal"), (500, "complex")]:
            self.assertEqual(risk(("labels.py", "+x\n" * lines))["level"], level)
        for paths, level in [(2, "small"), (3, "normal"), (11, "normal"), (12, "complex")]:
            self.assertEqual(risk(*[(f"{n}.py", "+x") for n in range(paths)])["level"], level)
        self.assertEqual(risk(*[(f, "+x") for f in ("a.py", "b.md", "c.json", "test_d.py")])["level"], "complex")
        self.assertEqual(risk()["level"], "normal")

    def test_offsets_and_multiple_patches_for_same_path(self):
        pieces = [b"@@ -1 +1 @@\n+mu.Lo", b"ck()\n", b"@@ -1 +1 @@\n-cancel()\n"]
        offsets = [0, len(pieces[0]), 0]
        batches = [dict(method="source", units=[dict(id=i, path="app.go", offset=offset)])
                   for i, offset in enumerate(offsets)]
        result = assess(batches, dict(enumerate(pieces)))
        self.assertEqual(set(result["topics"]), {"concurrency", "async-cancellation"})
        self.assertIn("1 个路径，增删 2 行", result["reasons"][0])


if __name__ == "__main__":
    unittest.main()
