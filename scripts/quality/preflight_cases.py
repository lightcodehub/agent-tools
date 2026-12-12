"""Offline preflight checks from outside isolated projects, including a real unittest receipt."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import document_gate_cases as documents

SCRIPTS = Path(__file__).resolve().parents[2] / "shared/scripts"


class Preflight(unittest.TestCase):
    def setUp(self):
        self.fixture = documents.Gate()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.project
        self.env = dict(os.environ, AGENT_TOOLS_PYTHON=sys.executable, HOME=str(self.root.parent))
        self.write(".gitignore", "/build/\n")
        self.write("src/订单/order.py", "total = 1\n")
        self.write("tests/订单/unit/test_order.py", """import unittest
from src.订单.order import total

class Order(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total, 1)
""")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, *args], env=self.env)

    def write(self, name, content=""):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(content, encoding="utf-8")
        return path

    def cli(self, *args, command="preflight.py", code=0, scripts=SCRIPTS):
        proc = subprocess.run(["sh", scripts/"run", "--no-install", command, "--root", self.root, *args],
                              cwd=self.root.parent, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotIn("Traceback", proc.stderr)
        result = json.loads(proc.stdout) if proc.stdout.strip() else {}
        self.assertEqual(proc.returncode, code, proc.stderr or str(result.get("issues", result))[:1200])
        return result

    def test_plan_read_only_mixed_project(self):
        self.write("go.mod", "module test\n")
        self.write("web/package.json", '{"scripts":{"test":"touch should-not-run"}}')
        self.write("web/tsconfig.json", "{}")
        self.write("client/pubspec.yaml", "dependencies:\n  flutter:\n    sdk: flutter\n")
        self.write("pyproject.toml", "[tool.pytest.ini_options]\n")
        self.write("node_modules/lib/Cargo.toml")
        self.write("tests/订单/unit/a strange\nfile.py")
        self.write("src/订单/order.py", "total = 2")
        self.git("add", "src")
        self.write("src/订单/order.py", "total = 3")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = self.cli("--plan")
        self.assertIn("tests/订单/unit/a strange\nfile.py", result["git"]["untracked"])
        self.assertEqual(result["git"]["partial"], ["src/订单/order.py"])
        self.assertTrue({"Go", "Python", "TypeScript", "Flutter"} <= set(result["stacks"]))
        self.assertNotIn("Rust", result["stacks"])
        self.assertTrue({"pytest", "go test", "flutter test", "scripts.test"} <= set(result["test_entries"]))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_risk_is_advisory(self):
        for names, risk in [(("x.py",), "小修"), (("x.py", "y.py"), "常规"),
                            (("src/a/x.py", "tests/b/unit/test.py"), "跨模块"),
                            (("auth.py",), "高风险")]:
            args = [arg for name in names for arg in ("--file", name)]
            result = self.cli("--plan", *args)
            self.assertEqual(result["risk"]["level"], risk)
            self.assertIn("完整回归", result["risk"]["delivery"])
        self.cli("--plan", "--file", "../bad", code=2)
        self.cli("--plan", "--receipt", "bad", code=2)
        self.cli("--file", "missing", code=2)

    def test_scope_and_final_documents(self):
        self.write("skills/demo/SKILL.md", "# 说明")
        self.assertTrue(self.cli("--docs-only")["documents"]["format_ok"])
        self.write("config.yml", "version: 2")
        result = self.cli("--docs-only", "--file", "skills/demo/SKILL.md", code=1)
        self.assertEqual(result["scope"]["outside"], ["config.yml"])
        self.assertIn("config.yml", result["scope"]["files"])
        self.assertTrue({"范围", "回执"} <= {x["rule"] for x in result["issues"]})
        local = self.cli("--review-only", "--file", "config.yml")
        self.assertEqual(local["mode"], "review-only")
        self.assertEqual(local["scope"]["files"], ["config.yml"])
        self.fixture.index.write_text("# broken", encoding="utf-8")
        result = self.cli("--review-only", code=1)
        self.assertFalse(result["documents"]["format_ok"])
        self.assertIn("design-doc/index.md", {x["file"] for x in result["issues"]})

    def test_artifacts_and_ignore_rules(self):
        self.write(".gitignore", "/build/\n!/build/\n/build/*\n!/build/tests/\n/build/tests/*\n!/build/tests/actual.log\n")
        self.write("build/tests/actual.log", "not ignored")
        self.write("build/tracked", "not allowed")
        self.git("add", "-f", "build/tracked")
        self.write("tests/订单/unit/fixture.json", "{}")
        self.write("tests/other/unit/unknown.go")
        self.write("logs/output.log")
        result = self.cli("--review-only", code=1)
        paths = {x["file"] for x in result["issues"]}
        self.assertTrue({"build/tests/actual.log", "build/tracked", "tests/订单/unit/fixture.json",
                         "tests/other/unit/unknown.go", "logs/output.log"} <= paths)
        self.assertIn("build/tests/actual.log", [x["file"] for x in result["issues"] if x["rule"] == "忽略"])

    def test_missing_tests_and_stale_receipt(self):
        self.write("src/订单/order.py", "total = 1  # change\n")
        self.assertIn("回执", [x["rule"] for x in self.cli(code=1)["issues"]])
        run = self.cli("--role", "developer", "--module", "订单", "--", sys.executable, "-B", "-m",
                       "unittest", "discover", "-s", "tests/订单/unit", "-v", command="test_run.py")
        receipt = run["receipt"]
        result = self.cli("--receipt", receipt)
        self.assertEqual(result["candidate"], run["candidate"])
        self.assertEqual(result["receipts"][0]["run_id"], run["run_id"])
        self.assertNotIn("verdict", result)
        for skill in ("designer/skills/architect", "engineer/skills/developer", "inspector/skills/validator"):
            with self.subTest(skill=skill):
                scripts = SCRIPTS.parents[1] / "plugins" / skill / "scripts"
                self.assertEqual(self.cli("--receipt", receipt, scripts=scripts)["receipts"], result["receipts"])
        self.cli("--receipt", receipt, "--receipt", receipt, code=1)
        self.write("src/订单/order.py", "total = 2\n")
        stale = self.cli("--receipt", receipt, code=1)
        self.assertIn("回执", [x["rule"] for x in stale["issues"]])
        self.git("rm", "-q", "tests/订单/unit/test_order.py")
        result = self.cli(code=1)
        self.assertIn("测试", [x["rule"] for x in result["issues"]])
        self.assertIn("tests/订单/unit/test_order.py", result["git"]["deleted"])

    def test_no_git(self):
        self.root = self.root.parent / "plain"
        self.write("go.mod")
        plan = self.cli("--plan")
        self.assertFalse(plan["git"]["available"])
        self.assertEqual(plan["stacks"], ["Go"])
        self.assertIn("Git", [x["rule"] for x in self.cli(code=1)["issues"]])


if __name__ == "__main__":
    unittest.main()
