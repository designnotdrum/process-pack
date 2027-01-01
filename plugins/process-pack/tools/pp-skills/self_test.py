"""Tests for pp_skills.py, each in a throwaway repository. Standard library only.

Run: python3 self_test.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACK = HERE.parent.parent
sys.path[:0] = [str(HERE), str(PACK / "hooks" / "harness-common"), str(PACK / "hooks" / "repo-bootstrap")]

import harness_common as hc  # noqa: E402
import pp_skills  # noqa: E402
import repo_bootstrap  # noqa: E402


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pp-skills-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.root, check=True)
        self.harness()

    def harness(self, skills=("lane-planner", "verification-gates"), **more):
        data = {"version": "1.0", "pack_version": hc.installed_pack_version(), "level": 0, "active_skills": list(skills), **more}
        self.write(".process/harness.json", json.dumps(data))

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def read(self, rel):
        return (self.root / rel).read_text()

    def listed(self):
        return sorted(p.parent.name for p in self.root.glob(".agents/skills/*/SKILL.md"))


class Copies(Repo):
    def test_sync_copies_the_active_skills_whole(self):
        self.harness(["lane-board", "lane-planner"])
        pp_skills.sync(self.root)
        self.assertEqual(self.listed(), ["lane-board", "lane-planner"])
        for name in ("SKILL.md", "attention-protocol.md"):
            self.assertEqual(self.read(f".agents/skills/lane-board/{name}"), (PACK / "skills/lane-board" / name).read_text())
        self.assertEqual(pp_skills.check(self.root), [])

    def test_a_second_sync_changes_nothing(self):
        pp_skills.sync(self.root)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        pp_skills.sync(self.root)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_a_skill_that_is_no_longer_active_goes(self):
        pp_skills.sync(self.root)
        self.harness(["lane-planner"])
        self.assertTrue(pp_skills.check(self.root))
        pp_skills.sync(self.root)
        self.assertEqual(self.listed(), ["lane-planner"])
        self.assertNotIn("verification-gates", self.read("AGENTS.md"))

    def test_check_names_an_older_copy(self):
        pp_skills.sync(self.root)
        record = json.loads(self.read(pp_skills.RECORD))
        old = ".agents/skills/lane-planner/SKILL.md"
        self.write(old, "older text\n")
        record["files"][old] = pp_skills.digest(b"older text\n")
        self.write(pp_skills.RECORD, json.dumps(record))
        self.assertIn(old, " ".join(pp_skills.check(self.root)))
        pp_skills.sync(self.root)
        self.assertEqual(pp_skills.check(self.root), [])

    def test_a_copy_that_was_edited_by_hand_is_named_and_kept(self):
        pp_skills.sync(self.root)
        path = ".agents/skills/lane-planner/SKILL.md"
        self.write(path, "my own words\n")
        self.assertIn(path, " ".join(pp_skills.check(self.root)))
        with self.assertRaisesRegex(pp_skills.Refused, "lane-planner"):
            pp_skills.sync(self.root)
        self.assertEqual(self.read(path), "my own words\n")

    def test_a_skill_of_the_repository_with_the_same_name_is_kept(self):
        for folder in (".agents", ".claude", ".opencode", ".gemini"):
            with self.subTest(folder):
                path = f"{folder}/skills/lane-planner/SKILL.md"
                self.write(path, "theirs\n")
                with self.assertRaisesRegex(pp_skills.Refused, "lane-planner"):
                    pp_skills.sync(self.root)
                self.assertEqual(self.read(path), "theirs\n")
                (self.root / path).unlink()

    def test_claude_folder_linked_to_the_shared_one_is_refused(self):
        (self.root / ".agents/skills").mkdir(parents=True)
        (self.root / ".claude").mkdir()
        (self.root / ".claude/skills").symlink_to("../.agents/skills")
        with self.assertRaisesRegex(pp_skills.Refused, "twice"):
            pp_skills.sync(self.root)

    def test_ignored_copies_are_refused(self):
        self.write(".gitignore", ".agents/\n")
        with self.assertRaisesRegex(pp_skills.Refused, "gitignore"):
            pp_skills.sync(self.root)


class WhenToUse(Repo):
    def test_every_skill_has_one_short_line(self):
        skills = {p.parent.name for p in (PACK / "skills").glob("*/SKILL.md")}
        moments = hc.load_moments()
        self.assertEqual(set(moments), skills)
        for name, moment in moments.items():
            self.assertLessEqual(len(moment), 80, name)
            self.assertNotIn("\n", moment)

    def test_agents_md_and_the_session_start_say_the_same(self):
        pp_skills.sync(self.root)
        lines = hc.skill_lines(["lane-planner", "verification-gates"])
        self.assertEqual(len(lines), 3)
        text = "\n".join(lines)
        self.assertIn(text, self.read("AGENTS.md"))
        self.assertIn(text, repo_bootstrap.bootstrap_text(str(self.root)))

    def test_a_change_in_the_source_changes_both_and_check_notices(self):
        pp_skills.sync(self.root)
        moments = dict(hc.load_moments(), **{"lane-planner": "a made-up moment"})
        original, hc.load_moments = hc.load_moments, lambda: moments
        self.addCleanup(setattr, hc, "load_moments", original)
        self.assertIn("a made-up moment", repo_bootstrap.bootstrap_text(str(self.root)))
        self.assertIn("AGENTS.md", " ".join(pp_skills.check(self.root)))
        pp_skills.sync(self.root)
        self.assertIn("a made-up moment", self.read("AGENTS.md"))
        self.assertEqual(pp_skills.check(self.root), [])

    def test_the_rest_of_agents_md_stays(self):
        self.write("AGENTS.md", f"# Mine\n\n{pp_skills.BEGIN}\nold\n{pp_skills.END}\n\nLast line.\n")
        pp_skills.sync(self.root)
        text = self.read("AGENTS.md")
        self.assertTrue(text.startswith("# Mine\n\n" + pp_skills.BEGIN))
        self.assertTrue(text.endswith(pp_skills.END + "\n\nLast line.\n"))
        self.assertNotIn("\nold\n", text)

    def test_the_block_names_only_files_that_exist(self):
        pp_skills.sync(self.root)
        self.assertNotIn("principles.md", self.read("AGENTS.md"))
        self.write(".process/principles.md", "- x\n")
        pp_skills.sync(self.root)
        self.assertIn("principles.md", self.read("AGENTS.md"))

    def test_session_start_says_when_the_copies_are_out_of_date(self):
        self.assertIn("pp_skills.py", repo_bootstrap.bootstrap_text(str(self.root)))
        pp_skills.sync(self.root)
        self.assertNotIn("pp_skills.py", repo_bootstrap.bootstrap_text(str(self.root)))


class BriefCheck(Repo):
    """With "brief_check": true, the harnesses without the plugin get the check from the repository."""

    FILES = (".process/hooks/brief_gate.py", ".opencode/plugins/process-pack-brief-gate.js", ".codex/hooks.json", ".gemini/settings.json")

    def test_nothing_is_wired_without_the_setting(self):
        pp_skills.sync(self.root)
        self.assertEqual([f for f in self.FILES if (self.root / f).exists()], [])

    def test_the_setting_wires_three_harnesses(self):
        self.harness(brief_check=True)
        pp_skills.sync(self.root)
        self.assertEqual(pp_skills.check(self.root), [])
        self.assertEqual(self.read(self.FILES[0]), (PACK / "hooks/brief-gate/brief_gate.py").read_text())
        self.assertIn("brief_gate.py", json.dumps(json.loads(self.read(".codex/hooks.json"))["hooks"]["PreToolUse"]))
        self.assertIn("brief_gate.py", json.dumps(json.loads(self.read(".gemini/settings.json"))["hooks"]["BeforeTool"]))

    def test_other_settings_and_hooks_stay(self):
        self.harness(brief_check=True)
        mine = {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "mine"}]}
        self.write(".codex/hooks.json", json.dumps({"hooks": {"PreToolUse": [mine]}}))
        self.write(".gemini/settings.json", json.dumps({"context": {"fileName": "AGENTS.md"}}))
        pp_skills.sync(self.root)
        pp_skills.sync(self.root)
        codex = json.loads(self.read(".codex/hooks.json"))["hooks"]["PreToolUse"]
        self.assertEqual((len(codex), codex[0]), (2, mine))
        self.assertEqual(json.loads(self.read(".gemini/settings.json"))["context"], {"fileName": "AGENTS.md"})

    def test_a_settings_file_it_cannot_read_is_kept(self):
        self.harness(brief_check=True)
        self.write(".gemini/settings.json", "{ // mine\n}")
        with self.assertRaisesRegex(pp_skills.Refused, ".gemini/settings.json"):
            pp_skills.sync(self.root)
        self.assertEqual(self.read(".gemini/settings.json"), "{ // mine\n}")
        self.assertTrue([line for line in pp_skills.check(self.root) if ".gemini/settings.json" in line])
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_turning_it_off_takes_our_parts_out(self):
        self.harness(brief_check=True)
        mine = {"matcher": "^Bash$", "hooks": [{"type": "command", "command": "mine"}]}
        self.write(".codex/hooks.json", json.dumps({"hooks": {"PreToolUse": [mine]}}))
        pp_skills.sync(self.root)
        self.harness()
        self.assertTrue(pp_skills.check(self.root))
        pp_skills.sync(self.root)
        self.assertEqual(pp_skills.check(self.root), [])
        self.assertFalse((self.root / self.FILES[0]).exists())
        self.assertEqual(json.loads(self.read(".codex/hooks.json"))["hooks"]["PreToolUse"], [mine])


if __name__ == "__main__":
    unittest.main()
