"""Exercise the installed skill launcher in isolation, without package downloads."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

SKILLS = (
    "designer/skills/architect",
    "engineer/skills/developer",
    "engineer/skills/discover-skills",
    "inspector/skills/validator",
)
FILES = ("run", "run.py", "requirements.lock")


class Distribution(unittest.TestCase):
    def test_identical_standalone_copies(self):
        for filename in FILES:
            original = Path("plugins", SKILLS[0], "scripts", filename).read_bytes()
            for skill in SKILLS:
                with self.subTest(skill=skill, filename=filename):
                    copy = Path("plugins", skill, "scripts", filename)
                    self.assertFalse(copy.is_symlink())
                    self.assertEqual(original, copy.read_bytes())


class Runtime(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="agent-tools-runtime-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "business project"
        self.scripts = self.root / "installed skill/scripts"
        self.cache = self.root / "managed cache"
        home = self.root / "home"
        tools = self.root / "bin"
        for directory in (self.project, self.scripts, home, tools):
            directory.mkdir(parents=True)
        for name in FILES:
            shutil.copyfile(Path("plugins", SKILLS[0], "scripts", name), self.scripts / name)

        # Never inherit the caller's cache, override, or PYTHONDONTWRITEBYTECODE.
        (tools / "python3").symlink_to(sys.executable)
        self.env = dict(HOME=str(home), TMPDIR=str(self.root), PATH=f"{tools}{os.pathsep}{os.defpath}",
                        AGENT_TOOLS_RUNTIME_DIR=str(self.cache), PIP_CONFIG_FILE=os.devnull,
                        PIP_NO_INDEX="1", UV_OFFLINE="1")

    def call(self, *args, code=0):
        result = subprocess.run(["sh", self.scripts / "run", *args], cwd=self.project, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertNotIn("Traceback", result.stderr)
        if code is None:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertTrue(result.stderr.strip())
        else:
            self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def snapshot(self):
        return {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}

    def test_external_python_never_installs(self):
        self.env["AGENT_TOOLS_PYTHON"] = sys.executable
        status = json.loads(self.call("--ensure"))
        self.assertEqual(status["backend"], "external")
        self.assertEqual(status["python"], sys.executable)
        self.env["AGENT_TOOLS_PYTHON"] = str(self.root / "missing python")
        self.call("--ensure", code=None)
        self.assertFalse(self.cache.exists())

    def test_no_install_on_empty_cache_writes_nothing(self):
        before = self.snapshot()
        self.call("--no-install", "--ensure", code=None)
        self.assertEqual(self.snapshot(), before)

    def test_rejects_relative_python_and_cache_paths(self):
        # The relative path must identify a real, working interpreter.
        self.env["AGENT_TOOLS_PYTHON"] = os.path.relpath(sys.executable, self.project)
        before = self.snapshot()
        self.call("--ensure", code=None)
        del self.env["AGENT_TOOLS_PYTHON"]
        self.env["AGENT_TOOLS_RUNTIME_DIR"] = "project-cache"
        self.call("--ensure", code=None)
        self.assertEqual(self.snapshot(), before)

    def test_stdlib_and_help_skip_setup(self):
        for skill, script in (("developer", "read_section.py"), ("discover-skills", "scan_skills.py")):
            shutil.copyfile(Path("plugins/engineer/skills", skill, "scripts", script), self.scripts / script)
        (self.project / "sample.md").write_text("# Example\n")
        before = self.snapshot()
        listing = json.loads(self.call("read_section.py", "sample.md", "--root", self.project))
        self.assertEqual(listing["sections"][0]["heading"], "Example")
        self.assertIn("usage:", self.call("scan_skills.py", "--help"))
        self.assertEqual(self.snapshot(), before)

    def test_external_script_preserves_arguments_cwd_imports_and_exit_code(self):
        self.env["AGENT_TOOLS_PYTHON"] = sys.executable
        (self.project / "helper.py").write_text('origin = "project"\n')
        (self.scripts / "helper.py").write_text('origin = "skill"\n')
        (self.scripts / "audit_design.py").write_text('''import json, os, sys
import helper
print(json.dumps(dict(cwd=os.getcwd(), args=sys.argv[1:], origin=helper.origin, python=sys.executable)))
sys.exit(17)
''')
        args = ["含 空格.md", "", "*", "--no-install", "--ensure", "--"]
        before = self.snapshot()
        result = json.loads(self.call("--no-install", "audit_design.py", *args, code=17))
        self.assertEqual(result, dict(cwd=str(self.project), args=args, origin="skill", python=sys.executable))
        self.assertEqual(self.snapshot(), before)

    def test_rejects_scripts_outside_skill(self):
        self.env["AGENT_TOOLS_PYTHON"] = sys.executable
        outside = self.scripts.parent / "outside.py"
        outside.write_text('print("executed")\n')
        (self.scripts / "read_section.py").symlink_to(outside)
        for script in ("../outside.py", str(outside), "read_section.py", "missing.py"):
            with self.subTest(script=script):
                self.call(script, code=None)

    def test_failed_install_does_not_publish_an_environment(self):
        self.call("--ensure", code=None)
        self.assertFalse(list(self.cache.glob("*.json")))
        self.assertFalse(list(self.cache.glob("env-*")))
        self.call("--no-install", "--ensure", code=None)


if __name__ == "__main__":
    unittest.main()
