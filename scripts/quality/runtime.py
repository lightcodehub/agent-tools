"""Exercise the installed skill launcher in isolation, without package downloads."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

SKILLS = (
    "designer/skills/architect",
    "engineer/skills/developer",
    "engineer/skills/discover-skills",
    "inspector/skills/validator",
)
FILES = ("run", "run.py", "requirements.lock")


class Distribution(unittest.TestCase):
    def test_sync_is_explicit_and_standalone(self):
        with TemporaryDirectory(prefix="agent-tools-sync-") as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            for skill in SKILLS:
                for subdir in ("scripts", "references"):
                    (root / "plugins" / skill / subdir).mkdir(parents=True)
            shutil.copytree("shared", root / "shared")
            sync = shutil.copy("scripts/sync-shared.py", root / "scripts")

            def run(*args, code=0):
                result = subprocess.run([sys.executable, "-B", sync, *args], capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr)

            target = root / "plugins" / SKILLS[0] / "scripts/run"
            run(code=1)
            self.assertFalse(target.exists())
            run("--write")
            run("--check")
            for copy in (root / "plugins").rglob("*"):
                if copy.is_file():
                    installed = copy.relative_to(root)
                    self.assertFalse(installed.is_symlink())
                    self.assertEqual(installed.read_bytes(), copy.read_bytes(), str(installed))
            target.write_text("local edits")
            run(code=1)
            self.assertEqual(target.read_text(), "local edits")
            run("--write")
            mtime = target.stat().st_mtime_ns
            run("--write")
            self.assertEqual(target.stat().st_mtime_ns, mtime)
            target.unlink()
            target.symlink_to(root / "shared/scripts/run")
            run("--write", code=1)
            self.assertTrue(target.is_symlink())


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

    def test_versioned_python_only(self):
        # No python3, python, uv or system PATH to mask a missed version.
        tools = self.root / "bin"
        (tools / "python3").unlink()
        self.env["PATH"] = str(tools)
        for minor in range(9, 16):
            with self.subTest(minor=minor):
                alias = tools / f"python3.{minor}"
                alias.symlink_to(sys.executable)
                before = self.snapshot()
                proc = subprocess.run(["/bin/sh", self.scripts / "run", "--status"],
                                      cwd=self.project, env=self.env, capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["environments"], [])
                self.assertEqual(self.snapshot(), before)
                alias.unlink()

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

    def test_read_only_inventory_and_rejected_mutations(self):
        before = self.snapshot()
        for args in (("--status",), ("--prune",), ("--no-install", "--prune")):
            self.assertEqual(json.loads(self.call(*args))["environments"], [])
        for args in (("--rebuild",), ("--prune", "--apply")):
            self.call("--no-install", *args, code=2)
            self.env["AGENT_TOOLS_PYTHON"] = sys.executable
            self.call(*args, code=2)
            del self.env["AGENT_TOOLS_PYTHON"]
        for args in (("--status", "--apply"), ("--prune", "yes"), ("--rebuild", "args")):
            self.call(*args, code=2)
        self.assertEqual(self.snapshot(), before)

    def offline_wheel(self):
        # Real venv and pip, with a tiny offline distribution for the launcher's import probe.
        wheels = self.root / "offline wheels"
        wheels.mkdir()
        self.env["AGENT_TOOLS_WHEELHOUSE"] = str(wheels)
        (self.scripts / "requirements.lock").write_text("fixture==1.0\n")
        metadata = "fixture-1.0.dist-info/"
        with ZipFile(wheels / "fixture-1.0-py3-none-any.whl", "w") as wheel:
            wheel.writestr("yaml.py", "def safe_load(text): return {'x': True}")
            wheel.writestr("markdown_it.py", """class MarkdownIt:
    def enable(self, name): return self
    def parse(self, text): return [text]
""")
            wheel.writestr(metadata + "METADATA", "Metadata-Version: 2.1\nName: fixture\nVersion: 1.0\n")
            wheel.writestr(metadata + "WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            wheel.writestr(metadata + "RECORD", "".join(f"{name},,\n" for name in wheel.namelist()))

    def test_cold_start_rebuild_and_safe_prune(self):
        self.offline_wheel()

        def launch(*args):
            return subprocess.Popen(["sh", self.scripts / "run", *args], cwd=self.project, env=self.env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def ensure(*args):
            return Path(json.loads(self.call(*args))["python"]).parent.parent

        with launch("--ensure") as cold:
            first = ensure("--ensure")
            output, error = cold.communicate(timeout=30)
            self.assertEqual(cold.returncode, 0, error)
            self.assertEqual(Path(json.loads(output)["python"]).parent.parent, first)
        self.assertEqual(list(self.cache.glob("env-*")), [first])
        before = self.snapshot()
        self.assertEqual(ensure("--no-install", "--ensure"), first)
        self.assertEqual(self.snapshot(), before)
        (self.scripts / "audit_design.py").write_text("import sys\nprint('ready', flush=True)\nsys.stdin.read()\n")
        with launch("--no-install", "audit_design.py") as reader:
            try:
                self.assertEqual(reader.stdout.readline(), "ready\n")
                second = ensure("--rebuild")
                third = ensure("--rebuild")
                self.assertEqual(len({first, second, third}), 3)
                busy = json.loads(self.call("--prune", "--apply"))
                self.assertIn("busy", [r["state"] for r in busy["environments"]])
                self.assertTrue(first.exists())
            finally:
                reader.communicate(timeout=10)
        self.assertEqual(reader.returncode, 0)
        self.env.pop("AGENT_TOOLS_WHEELHOUSE")
        self.call("--rebuild", code=2)
        self.assertEqual(ensure("--no-install", "--ensure"), third)
        config = third / "pyvenv.cfg"
        content = config.read_bytes()
        config.unlink()
        self.assertEqual(ensure("--no-install", "--ensure"), second)
        self.assertEqual(ensure("--ensure"), second)
        config.write_bytes(content)
        user = self.cache / "env-user"
        user.mkdir()
        (user / "pyvenv.cfg").write_text("user data")
        shutil.copy(first / ".agent-tools.json", user)
        (self.cache / "env-alias").symlink_to(user)
        (first / "outside").symlink_to(self.project)
        self.env["AGENT_TOOLS_PYTHON"] = str(first / "bin/python")
        self.assertEqual(json.loads(self.call("--prune"))["reclaimable_bytes"], 0)
        del self.env["AGENT_TOOLS_PYTHON"]
        before = self.snapshot()
        status = json.loads(self.call("--prune"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(status["packages"], {"fixture": "1.0"})
        self.assertGreater(status["reclaimable_bytes"], 0)
        self.assertEqual({row["directory"]: row["state"] for row in status["environments"]},
                         {first.name: "candidate", second.name: "previous", third.name: "current"})
        bad = self.cache / ("0" * 64 + ".json")
        bad.write_text("broken")
        self.assertEqual(json.loads(self.call("--prune", "--apply"))["removed_bytes"], 0)
        bad.write_text(json.dumps(dict(directory=first.name, backend="venv")))
        self.assertEqual(json.loads(self.call("--prune", "--apply"))["removed_bytes"], 0)
        bad.unlink()
        result = json.loads(self.call("--prune", "--apply"))
        self.assertEqual(result["removed_bytes"], status["reclaimable_bytes"])
        self.assertFalse(first.exists())
        self.assertTrue(second.exists() and third.exists() and self.project.exists())
        self.assertTrue((self.cache / "env-alias").is_symlink())
        self.assertEqual((user / "pyvenv.cfg").read_text(), "user data")
        self.assertEqual(json.loads(self.call("--prune", "--apply"))["removed_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
