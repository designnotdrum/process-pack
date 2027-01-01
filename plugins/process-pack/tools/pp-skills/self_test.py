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
sys.path[:0] = [str(HERE), str(PACK / "hooks" / "harness-common")]

import harness_common as hc  # noqa: E402
import pp_skills  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
