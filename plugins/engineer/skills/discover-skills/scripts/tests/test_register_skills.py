"""Registration tests using isolated projects, never the user's agent paths."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from register_skills import Scanner, register, synchronize


class RegistrationTests(unittest.TestCase):
    """Validate immediate registration, idempotency and conflict preservation."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="skill-register-test-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        env = mock.patch.dict(os.environ, HOME=str(self.base / "home"), CODEX_HOME="", CLAUDE_CONFIG_DIR="")
        env.start()
        self.addCleanup(env.stop)
        self.project = self.base / "project"
        self.project.mkdir()

    def skill(self, relative="packages/tool/skills/my-tool", name="my-tool", root=None):
        directory = (root or self.project) / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Test library capability.\neffort: high\n---\n\n# Usage\n",
            encoding="utf-8")
        return directory

    def scan_and_register(self, agents=("codex", "claude"), dry_run=False, extra=()):
        return synchronize(self.project, agents, extra, dry_run=dry_run)["registration"]

    def test_creates_relative_links_for_selected_agents(self):
        source = self.skill()
        result = self.scan_and_register()
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"created": 2})
        for host in (".agents", ".claude"):
            link = self.project / host / "skills/my-tool"
            self.assertTrue(link.is_symlink())
            self.assertFalse(os.path.isabs(os.readlink(link)))
            self.assertEqual(link.resolve(), source)

    def test_second_run_does_not_recreate_correct_links(self):
        self.skill()
        self.scan_and_register()
        link = self.project / ".agents/skills/my-tool"
        before = link.lstat()
        result = self.scan_and_register()
        after = link.lstat()
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"unchanged": 2})
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))

    def test_only_requested_agent_directory_is_created(self):
        self.skill()
        self.scan_and_register(("codex",))
        self.assertTrue((self.project / ".agents/skills/my-tool").is_symlink())
        self.assertFalse((self.project / ".claude").exists())

    def test_dry_run_does_not_create_directories(self):
        self.skill()
        result = self.scan_and_register(dry_run=True)
        self.assertEqual(result["counts"], {"would_create": 2})
        self.assertFalse((self.project / ".agents").exists())
        self.assertFalse((self.project / ".claude").exists())

    def test_same_name_sources_are_not_chosen_arbitrarily(self):
        self.skill()
        self.skill("packages/other/skills/my-tool")
        result = self.scan_and_register()
        self.assertFalse(result["ok"])
        self.assertEqual(result["counts"], {"conflict": 2})
        self.assertFalse((self.project / ".agents").exists())

    def test_existing_file_is_preserved_and_broken_link_is_replaced(self):
        source = self.skill()
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.write_text("owned by user", encoding="utf-8")
        broken = self.project / ".claude/skills/my-tool"
        broken.parent.mkdir(parents=True)
        broken.symlink_to("../../missing")
        result = self.scan_and_register()
        self.assertEqual(result["counts"], {"removed": 1, "conflict": 1, "created": 1})
        self.assertEqual(entry.read_text(), "owned by user")
        self.assertEqual(broken.resolve(), source)
        self.assertEqual(result["actions"][0]["old_target"], "../../missing")

    def test_existing_directory_and_different_link_are_preserved(self):
        self.skill()
        entry = self.project / ".agents/skills/my-tool"
        entry.mkdir(parents=True)
        other = self.project / "other-data"
        other.mkdir()
        (other / "SKILL.md").write_text("---\nname: other-data\ndescription: Other library.\n---\n", encoding="utf-8")
        link = self.project / ".claude/skills/my-tool"
        link.parent.mkdir(parents=True)
        link.symlink_to(other)
        result = self.scan_and_register()
        self.assertEqual(result["counts"].get("conflict"), 2)
        self.assertFalse(entry.is_symlink())
        self.assertEqual(link.resolve(), other)

    def test_existing_standard_source_directory_is_unchanged(self):
        source = self.skill(".agents/skills/my-tool")
        result = self.scan_and_register()
        self.assertEqual(result["counts"], {"unchanged": 1, "created": 1})
        self.assertFalse(source.is_symlink())

    def test_destination_parent_outside_project_is_not_written(self):
        self.skill()
        outside = self.base / "outside"
        outside.mkdir()
        (self.project / ".agents").symlink_to(outside, target_is_directory=True)
        result = self.scan_and_register(("codex",))
        self.assertEqual(result["counts"], {"error": 1})
        self.assertEqual(list(outside.iterdir()), [])

    def test_discovery_aliases_cannot_claim_project_or_business_directories(self):
        self.skill()
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "guide.md").write_text("Keep this", encoding="utf-8")
        (docs / "current.md").symlink_to("guide.md")
        (self.project / "current").symlink_to("docs")
        for host, target in ((".agents", docs), (".claude", self.project)):
            (self.project / host).mkdir()
            (self.project / host / "skills").symlink_to(target)
        for preview in (True, False):
            result = self.scan_and_register(dry_run=preview)
            self.assertFalse(result["ok"])
            self.assertEqual(result["counts"], {"error": 2})
            self.assertIn(str(docs), result["actions"][0]["reason"])
            self.assertEqual(os.readlink(docs / "current.md"), "guide.md")
            self.assertEqual(os.readlink(self.project / "current"), "docs")
            self.assertFalse(os.path.lexists(docs / "my-tool"))
            self.assertFalse(os.path.lexists(self.project / "my-tool"))

    def test_single_redirected_config_does_not_create_a_business_directory(self):
        self.skill()
        docs = self.project / "docs"
        docs.mkdir()
        (self.project / ".agents").symlink_to(docs)
        result = self.scan_and_register()
        self.assertEqual(result["counts"], {"error": 1, "created": 1})
        self.assertFalse((docs / "skills").exists())
        self.assertTrue((self.project / ".claude/skills/my-tool").is_symlink())

    def test_shared_alias_to_home_inside_project_is_never_mutated(self):
        self.skill()
        home = self.project / "home"
        global_dir = home / ".agents/skills"
        global_dir.mkdir(parents=True)
        (global_dir / "obsolete").symlink_to("gone")
        for host in (".agents", ".claude"):
            (self.project / host).symlink_to(global_dir.parent)
        with mock.patch.dict(os.environ, HOME=str(home)):
            result = self.scan_and_register()
        self.assertEqual(result["counts"], {"error": 2})
        self.assertIn(str(global_dir), result["actions"][0]["reason"])
        self.assertEqual(os.readlink(global_dir / "obsolete"), "gone")
        self.assertFalse(os.path.lexists(global_dir / "my-tool"))

    def test_global_alias_compares_directory_identity_when_case_varies(self):
        home = self.project / "home"
        config = home / ".agents"
        config.mkdir(parents=True)
        alternative = home / ".AGENTS"
        if not alternative.exists():
            self.skipTest("Case-sensitive filesystem")
        for host in (".agents", ".claude"):
            (self.project / host).symlink_to(alternative)
        self.skill()
        with mock.patch.dict(os.environ, HOME=str(home)):
            self.assertEqual(self.scan_and_register()["counts"], {"error": 2})
            self.assertFalse((config / "skills").exists())
            (config / "skills").mkdir()
            stale = config / "skills/stale"
            stale.symlink_to("gone")
            self.assertEqual(self.scan_and_register()["counts"], {"error": 2})
            self.assertEqual(os.readlink(stale), "gone")

    def test_shared_skills_directory_alias_is_eligible_once(self):
        source = self.skill()
        shared = self.project / "shared/skills"
        shared.mkdir(parents=True)
        (shared / "stale").symlink_to("gone")
        for host in (".agents", ".claude"):
            (self.project / host).mkdir()
            (self.project / host / "skills").symlink_to(shared)
        result = self.scan_and_register()
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"removed": 1, "created": 1, "unchanged": 1})
        self.assertEqual((shared / "my-tool").resolve(), source)
        self.assertEqual(self.scan_and_register()["counts"], {"unchanged": 2})

    def test_shared_parent_inside_project_uses_real_relative_base(self):
        source = self.skill()
        shared = self.project / "shared"
        shared.mkdir()
        (self.project / ".agents").symlink_to(shared, target_is_directory=True)
        (self.project / ".claude").symlink_to(shared, target_is_directory=True)
        result = self.scan_and_register()
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"created": 1, "unchanged": 1})
        self.assertEqual((shared / "skills/my-tool").resolve(), source)

    def test_source_outside_roots_requires_explicit_library_root(self):
        outside = self.base / "library"
        source = self.skill("skills/my-tool", root=outside)
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source, target_is_directory=True)
        result = self.scan_and_register(("claude",))
        self.assertEqual(result["counts"], {"skipped": 1})
        self.assertFalse((self.project / ".claude").exists())
        result = self.scan_and_register(("claude",), extra=(outside,))
        self.assertEqual(result["counts"], {"created": 1})

    def test_library_root_resolves_link_before_parent_traversal(self):
        source = self.skill("desired", name="desired", root=self.base / "library")
        self.skill("unrelated", name="unrelated", root=self.base / "links")
        (self.base / "links/pkg").symlink_to(source)
        requested = self.base / "links/pkg/.."
        result = synchronize(self.project, ["codex"], [requested])
        self.assertTrue(result["ok"])
        self.assertEqual(set(result["scanned_roots"]), {str(self.project), str(source.parent)})
        entry = self.project / ".agents/skills/desired"
        self.assertEqual(entry.resolve(strict=True), source)
        self.assertFalse(os.path.lexists(entry.parent / "unrelated"))
        self.assertEqual(self.scan_and_register(("codex",), extra=(requested,))["counts"], {"unchanged": 1})

    def test_cleanup_does_not_change_the_selected_library_root(self):
        library = self.base / "library"
        source = self.skill("skills/my-tool", root=library)
        alias = self.project / ".agents/skills/stale"
        alias.parent.mkdir(parents=True)
        alias.symlink_to(library)
        missing = self.base / "missing"
        result = synchronize(self.project, ["codex"], [alias, missing])
        self.assertFalse(result["ok"])
        self.assertEqual([d["path"] for d in result["diagnostics"]], [str(missing)])
        self.assertEqual(result["registration"]["counts"], {"removed": 1, "created": 1})
        self.assertFalse(os.path.lexists(alias))
        self.assertEqual((alias.parent / "my-tool").resolve(strict=True), source)

    def test_manifest_replaced_in_place_after_scan_is_not_registered(self):
        manifest = self.skill() / "SKILL.md"
        scanner = Scanner()
        scanner.scan_root(self.project)
        manifest.write_text("No longer a valid skill", encoding="utf-8")
        result = register(scanner.result(), self.project, ["codex"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["counts"], {"error": 1})
        self.assertFalse((self.project / ".agents").exists())

    def test_file_alias_requires_matching_manifest_in_real_source_directory(self):
        source = self.skill()
        manifest = source / "SKILL.md"
        guide = manifest.rename(source / "guide.md")
        alias = self.project / "other/my-tool/SKILL.md"
        alias.parent.mkdir(parents=True)
        alias.symlink_to(guide)
        for _ in range(2):
            result = synchronize(self.project, ["codex"])
            self.assertFalse(result["ok"])
            self.assertEqual(result["diagnostics"][0]["code"], "source_manifest_invalid")
            self.assertEqual(result["registration"]["actions"], [])
            self.assertFalse((self.project / ".agents").exists())
        manifest.symlink_to(guide.name)
        self.assertEqual(self.scan_and_register(("codex",))["counts"], {"created": 1})
        entry = self.project / ".agents/skills/my-tool/SKILL.md"
        self.assertEqual(entry.resolve(strict=True), guide)
        self.assertEqual(self.scan_and_register(("codex",))["counts"], {"unchanged": 1})

    def test_yaml_preflight_precedes_cleanup_and_bad_date_is_isolated(self):
        self.skill()
        broken = self.skill("broken", name="broken") / "SKILL.md"
        broken.write_text("---\nname: broken\ndescription: Broken\nmetadata:\n  added: 2026-02-29\n---\nUsage\n")
        stale = self.project / ".agents/skills/stale"
        stale.parent.mkdir(parents=True)
        stale.symlink_to("gone")
        with mock.patch.object(Scanner, "scan_root", side_effect=RuntimeError("preflight interrupted")):
            with self.assertRaisesRegex(RuntimeError, "preflight interrupted"):
                synchronize(self.project, ["codex"])
        self.assertEqual(os.readlink(stale), "gone")
        result = subprocess.run([sys.executable, "-B", str(SCRIPTS / "register_skills.py"),
                                 str(self.project), "--agent", "codex"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertNotIn("2026-02-29", result.stdout)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual([d["code"] for d in report["diagnostics"]], ["frontmatter_invalid"])
        self.assertEqual(report["registration"]["counts"], {"removed": 1, "created": 1})
        self.assertFalse(os.path.lexists(stale))
        self.assertTrue((stale.parent / "my-tool").is_symlink())
        self.assertFalse(os.path.lexists(stale.parent / "broken"))

    def test_existing_correct_external_entry_is_unchanged(self):
        source = self.skill("skills/my-tool", root=self.base / "external-library")
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source, target_is_directory=True)
        before = entry.lstat()
        result = self.scan_and_register(("codex",))
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"unchanged": 1})
        self.assertEqual(entry.lstat().st_ino, before.st_ino)

    def test_existing_entry_disambiguates_same_name_for_its_agent(self):
        source = self.skill()
        self.skill("packages/other/skills/my-tool")
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source, target_is_directory=True)
        result = self.scan_and_register(("codex",))
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"unchanged": 1})
        both = self.scan_and_register()
        self.assertFalse(both["ok"])
        self.assertEqual(both["counts"], {"unchanged": 1, "conflict": 1})
        self.assertFalse((self.project / ".claude").exists())

    def test_shared_directory_preview_matches_actual_action_counts(self):
        self.skill()
        shared = self.project / "shared"
        shared.mkdir()
        (self.project / ".agents").symlink_to(shared, target_is_directory=True)
        (self.project / ".claude").symlink_to(shared, target_is_directory=True)
        preview = self.scan_and_register(dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["counts"], {"would_create": 1, "unchanged": 1})
        self.assertTrue(preview["actions"][1]["projected"])
        self.assertFalse((shared / "skills").exists())
        actual = self.scan_and_register()
        self.assertEqual(actual["counts"], {"created": 1, "unchanged": 1})

    def test_shared_broken_entry_preview_reuses_planned_replacement(self):
        self.skill()
        shared = self.project / "shared"
        (shared / "skills").mkdir(parents=True)
        stale = shared / "skills/my-tool"
        stale.symlink_to("gone")
        (self.project / ".agents").symlink_to(shared, target_is_directory=True)
        (self.project / ".claude").symlink_to(shared, target_is_directory=True)
        preview = self.scan_and_register(dry_run=True)
        self.assertEqual(preview["counts"], {"would_remove": 1, "would_create": 1, "unchanged": 1})
        self.assertEqual(os.readlink(stale), "gone")
        actual = self.scan_and_register()
        self.assertEqual(actual["counts"], {"removed": 1, "created": 1, "unchanged": 1})

    def test_moved_project_keeps_relative_links_and_is_idempotent(self):
        self.skill()
        self.scan_and_register()
        destination = self.base / "moved-project"
        shutil.move(str(self.project), str(destination))
        self.project = destination
        result = self.scan_and_register()
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"unchanged": 2})

    def test_invalid_metadata_is_not_registered(self):
        self.skill(name="wrong-source-name")
        result = self.scan_and_register()
        self.assertFalse(result["ok"])
        self.assertEqual(result["actions"], [])
        self.assertFalse((self.project / ".agents").exists())

    def test_valid_sources_register_despite_unrelated_scan_failure(self):
        self.skill()
        invalid = self.skill("packages/bad/skills/bad-tool", name="bad-tool")
        (invalid / "SKILL.md").write_text("no frontmatter", encoding="utf-8")
        result = self.scan_and_register(("codex",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["counts"], {"created": 1})

    def test_reserved_claude_name_is_not_registered(self):
        self.skill("skills/synced", name="synced")
        result = self.scan_and_register(("claude",))
        self.assertEqual(result["counts"], {"conflict": 1})

    def test_cli_immediately_registers_and_reports_json(self):
        self.skill()
        result = subprocess.run([sys.executable, str(SCRIPTS / "register_skills.py"),
                                 str(self.project), "--agent", "both"],
                                capture_output=True, text=True, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["registration"]["counts"], {"created": 2})

    def test_cli_missing_dependency_has_no_side_effects(self):
        self.skill()
        result = subprocess.run([sys.executable, "-S", str(SCRIPTS / "register_skills.py"),
                                 str(self.project), "--agent", "codex"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("PyYAML", json.loads(result.stdout)["error"])
        self.assertFalse((self.project / ".agents").exists())

    def test_cli_preview_does_not_write_bytecode_even_without_B(self):
        self.skill()
        scripts = self.base / "scripts"
        scripts.mkdir()
        for filename in ("register_skills.py", "scan_skills.py"):
            shutil.copyfile(SCRIPTS / filename, scripts / filename)
        env = dict(os.environ, HOME=str(self.base / "home"))
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env.pop("PYTHONPYCACHEPREFIX", None)
        result = subprocess.run([sys.executable, str(scripts / "register_skills.py"),
                                 str(self.project), "--agent", "codex", "--dry-run"],
                                env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["registration"]["counts"], {"would_create": 1})
        self.assertFalse((scripts / "__pycache__").exists())
        self.assertFalse((self.project / ".agents").exists())

    def test_orphan_broken_link_removed_without_replacement(self):
        entry = self.project / ".agents/skills/removed-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to("../../gone")
        report = synchronize(self.project, ["codex"])
        self.assertTrue(report["ok"])
        self.assertEqual(report["registration"]["counts"], {"removed": 1})
        self.assertFalse(os.path.lexists(entry))
        self.assertEqual(report["diagnostics"], [])
        self.assertEqual(self.scan_and_register(("codex",))["actions"], [])

    def test_cycle_link_removed(self):
        entry = self.project / ".agents/skills/loop"
        entry.parent.mkdir(parents=True)
        entry.symlink_to("loop")
        result = self.scan_and_register(("codex",))
        self.assertTrue(result["ok"])
        self.assertEqual(result["counts"], {"removed": 1})
        self.assertFalse(os.path.lexists(entry))

    def test_non_skill_target_link_removed_but_target_preserved(self):
        directory = self.project / "library-without-skill"
        directory.mkdir()
        code = directory / "code.txt"
        code.write_text("keep", encoding="utf-8")
        entry = self.project / ".agents/skills/stale"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(directory, target_is_directory=True)
        result = self.scan_and_register(("codex",))
        self.assertTrue(result["ok"])
        self.assertFalse(os.path.lexists(entry))
        self.assertEqual(code.read_text(), "keep")

    def test_link_to_file_removed_without_deleting_file(self):
        target = self.project / "ordinary.txt"
        target.write_text("keep", encoding="utf-8")
        entry = self.project / ".agents/skills/not-a-directory"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(target)
        self.scan_and_register(("codex",))
        self.assertFalse(os.path.lexists(entry))
        self.assertEqual(target.read_text(), "keep")

    def test_dry_run_previews_cleanup_and_replacement(self):
        self.skill()
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to("../../gone")
        result = self.scan_and_register(("codex",), dry_run=True)
        self.assertEqual(result["counts"], {"would_remove": 1, "would_create": 1})
        self.assertEqual(os.readlink(entry), "../../gone")

    def test_unselected_agent_and_source_links_are_not_cleaned(self):
        source = self.skill()
        inside = source / "missing-resource"
        inside.symlink_to("gone")
        other = self.project / ".claude/skills/stale"
        other.parent.mkdir(parents=True)
        other.symlink_to("../../gone")
        self.scan_and_register(("codex",))
        self.assertTrue(other.is_symlink())
        self.assertTrue(inside.is_symlink())

    def test_permission_failure_is_not_treated_as_invalid_link(self):
        source = self.skill()
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source)
        with mock.patch("register_skills.invalid_link_reason", side_effect=PermissionError("access denied")):
            result = self.scan_and_register(("codex",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["counts"].get("removed", 0), 0)
        self.assertEqual(entry.resolve(), source)

    def test_invalid_yaml_link_is_reported_but_not_deleted(self):
        source = self.skill()
        (source / "SKILL.md").write_text("invalid yaml header", encoding="utf-8")
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source)
        result = self.scan_and_register(("codex",))
        self.assertFalse(result["ok"])
        self.assertEqual(entry.resolve(), source)

    def test_cleanup_shared_parent_happens_once(self):
        shared = self.project / "shared"
        (shared / "skills").mkdir(parents=True)
        (shared / "skills/stale").symlink_to("gone")
        (self.project / ".agents").symlink_to(shared, target_is_directory=True)
        (self.project / ".claude").symlink_to(shared, target_is_directory=True)
        result = self.scan_and_register()
        self.assertEqual(result["counts"], {"removed": 1})

    def test_entry_changed_to_regular_file_during_cleanup_is_preserved(self):
        entry = self.project / ".agents/skills/stale"
        entry.parent.mkdir(parents=True)
        entry.symlink_to("gone")

        def replaced_entry(path):
            path.unlink()
            path.write_text("new user file", encoding="utf-8")
            return "Target no longer exists"

        with mock.patch("register_skills.invalid_link_reason", side_effect=replaced_entry):
            result = self.scan_and_register(("codex",))
        self.assertEqual(result["counts"], {"skipped": 1})
        self.assertEqual(entry.read_text(), "new user file")

    def test_cli_cleanup_reports_success_without_stale_scan_errors(self):
        entry = self.project / ".agents/skills/stale"
        entry.parent.mkdir(parents=True)
        entry.symlink_to("gone")
        result = subprocess.run([sys.executable, str(SCRIPTS / "register_skills.py"),
                                 str(self.project), "--agent", "codex"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["registration"]["counts"], {"removed": 1})
        self.assertEqual(report["diagnostics"], [])

    def test_empty_body_is_not_registered(self):
        source = self.skill()
        (source / "SKILL.md").write_text("---\nname: my-tool\ndescription: Library capability.\n---\n", encoding="utf-8")
        report = synchronize(self.project, ["codex", "claude"])
        self.assertFalse(report["ok"])
        self.assertEqual(report["registration"]["actions"], [])
        self.assertEqual(report["diagnostics"][0]["code"], "body_empty")
        self.assertFalse((self.project / ".agents").exists())
        self.assertFalse((self.project / ".claude").exists())

    def test_existing_link_to_empty_body_is_preserved_for_correction(self):
        source = self.skill()
        (source / "SKILL.md").write_text("---\nname: my-tool\ndescription: Library capability.\n---\n", encoding="utf-8")
        entry = self.project / ".agents/skills/my-tool"
        entry.parent.mkdir(parents=True)
        entry.symlink_to(source, target_is_directory=True)
        result = self.scan_and_register()
        self.assertFalse(result["ok"])
        self.assertEqual(entry.resolve(), source)
        self.assertFalse((self.project / ".claude").exists())

    def test_cli_reports_empty_body_and_creates_nothing(self):
        source = self.skill()
        (source / "SKILL.md").write_text("---\nname: my-tool\ndescription: Library capability.\n---\n", encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPTS / "register_skills.py"),
                                 str(self.project), "--agent", "both"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["diagnostics"][0]["code"], "body_empty")
        self.assertFalse((self.project / ".agents").exists())


if __name__ == "__main__":
    unittest.main()
