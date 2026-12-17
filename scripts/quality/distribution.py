"""Check the working distribution, including copies installed outside the source tree."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/designer/skills/architect/scripts"))
from table_headers import document_links, parse_markdown, split_link
from read_section import sections


def documents():
    for name in ("README.md", "CLAUDE.md", "AGENTS.md"):
        yield ROOT / name
    # shared/ is a source tree. Relative links resolve in the generated plugin copies.
    for name in ("plugins", "scripts"):
        yield from (ROOT / name).rglob("*.md")


class Distribution(unittest.TestCase):
    def test_internal_links(self):
        checked = 0
        for path in documents():
            text = path.read_text(encoding="utf-8")
            for n, _, href in document_links(parse_markdown(text), text):
                with self.subTest(path=path.relative_to(ROOT), line=n, href=href):
                    url = split_link(href)
                    self.assertIsNotNone(url)
                    if url.scheme or url.netloc:
                        continue
                    dest = unquote(url.path)
                    anchor = unquote(url.fragment)
                    # Template examples use addresses of future consumer files.
                    if "assets" in path.parts and ("{" in unquote(href) or dest in ("./index.md", "../index.md")
                                                   or dest.startswith("../design-doc/")):
                        continue
                    target = (path.parent / dest).resolve() if dest else path
                    self.assertTrue(target.is_relative_to(ROOT) and target.is_file())
                    if anchor:
                        body = target.read_text(encoding="utf-8")
                        if target.name == "SKILL.md":
                            body = body.split("---\n", 2)[-1]
                        names = {key for head in sections(body.splitlines(keepends=True))
                                 for key in [head["anchor"], *head["aliases"]]}
                        self.assertIn(anchor, names)
                    checked += 1
        self.assertGreater(checked, 0)

    def test_installable_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = dict(os.environ, HOME=tmp, AGENT_TOOLS_PYTHON=sys.executable,
                       AGENT_TOOLS_RUNTIME_DIR=str(folder / "cache"))
            for plugin in sorted((ROOT / "plugins").iterdir()):
                if not plugin.is_dir() or plugin.name.startswith("."):
                    continue
                with self.subTest(plugin=plugin.name):
                    dst = folder / plugin.name
                    shutil.copytree(plugin, dst, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
                    for file in dst.rglob("*"):
                        self.assertFalse(file.is_symlink(), file)
                    meta = json.loads((dst / ".codex-plugin/plugin.json").read_text())
                    skill_dir = (dst / meta["skills"]).resolve()
                    self.assertTrue(skill_dir.is_relative_to(dst.resolve()))
                    entries = sorted(skill_dir.glob("*/SKILL.md"))
                    self.assertTrue(entries)
                    for file in entries:
                        header = file.read_text(encoding="utf-8").split("---\n", 2)
                        self.assertEqual(len(header), 3)
                        self.assertTrue(header[2].strip())
                        info = yaml.safe_load(header[1])
                        self.assertEqual(file.parent.name, info["name"])
                        self.assertTrue(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", info["name"]))
                        self.assertTrue(isinstance(info["description"], str)
                                        and 0 < len(info["description"].strip()) <= 1024)
                        if info["name"] == "discover-skills":
                            self.assertIs(info["disable-model-invocation"], True)
                            self.assertNotIn("effort", info)
                        else:
                            expected_effort = {"architect": "high", "developer": "medium", "validator": "high"}
                            self.assertEqual(info["effort"], expected_effort[info["name"]])
                            self.assertIn("Agent", info["allowed-tools"].split())
                            self.assertTrue((file.parent / "references/delivery.md").is_file())
                            for key in ("when_to_use", "argument-hint"):
                                self.assertTrue(info[key])
                        scripts = file.parent / "scripts"
                        launcher = ["sh", str(scripts / "run"), "--no-install"]
                        for tool in scripts.glob("*.py"):
                            if tool.name == "run.py" or 'if __name__' not in tool.read_text(encoding="utf-8"):
                                continue
                            result = subprocess.run([*launcher, tool.name, "--help"], cwd=tmp,
                                                    capture_output=True, text=True, timeout=30, env=env)
                            self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(list(dst.rglob("*.pyc")))
            self.assertFalse((folder / "cache").exists())


if __name__ == "__main__":
    unittest.main()
