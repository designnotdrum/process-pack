"""Tests for brief_gate.py. Standard library only.

Run: python3 self_test.py
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import brief_gate  # noqa: E402

COMPLETE = """Repo + identity: /work/shop, commit as Sam Example.
Isolation: work in /work/shop-wt/cart, never check out in the shared clone.
Task: the cart total is wrong with two coupons. Prove it with a failing test, then fix it.
Never wait on: visual-regression.
Merge policy: real merge commits.
Budget: 30 minutes, one push.
Never background-and-wait \u2014 the harness will not wake you. Poll synchronously in foreground calls with long timeouts, repeated until resolved.
When blocked: report the block with evidence and stop.
Report: the commit, the test's name and its output.
Out of scope: the checkout page, which another lane owns.
Intent: fix the cart; the epic is correct prices; the shop exists to sell without surprises."""

# The same contract in other words, as people write it.
OTHER_WORDS = [
    """You work on acme/shop in your own worktree at ../shop-cart and commit as the repo's configured user.
Two coupons give a wrong total. Write a test that fails, then make it pass.
If you get stuck, stop and say what you tried. Don't touch the checkout page.
Send back the commit and the test output.
We do this because customers were charged twice last week.""",
    """In the repository /work/shop, on branch fix/cart in a separate clone: rename `sum` to `total`.
Only src/cart.ts changes. If that isn't possible, come back to me.
Reply with the diff. The goal of the epic is readable pricing code.""",
    """Review /work/shop at commit 1a2b3c. This is read-only: change nothing.
Look for wrong rounding. If you cannot run the tests, escalate instead of guessing.
Return at most five findings with file and line. Purpose: the release on Friday has to charge correctly.""",
]


class BriefGate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="brief-gate-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings(brief_check=True)

    def settings(self, **more):
        path = self.root / ".process/harness.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"version": "1.0", "pack_version": "1.10.0", "level": 0, **more}))

    def gate(self, tool="Agent", env=None, **tool_input):
        return brief_gate.refusal({"tool_name": tool, "tool_input": tool_input, "cwd": str(self.root)}, env or {})

    def test_an_incomplete_brief_is_refused_and_the_missing_parts_named(self):
        reason = self.gate(prompt="Fix the failing cart test in src/cart.test.ts and report back.")
        for part in ("isolation", "blocked", "out of scope", "why"):
            self.assertIn(part, reason)
        self.assertNotIn("- report", reason)
        self.assertIn("dispatch-brief", reason)
        self.assertIn("Lookup:", reason)

    def test_complete_briefs_pass(self):
        for brief in (COMPLETE, *OTHER_WORDS):
            self.assertIsNone(self.gate(prompt=brief), brief)

    def test_each_part_is_missed_when_it_is_gone(self):
        lines = {"repo": 0, "isolation": 1, "blocked": 7, "report": 8, "out of scope": 9, "why": 10}
        kept = ["Repo: /work/shop", "Isolated: yes", "", "", "", "", "", "If stuck: ask", "Report: the diff", "Scope: cart.ts", "Goal: right prices"]
        for part, index in lines.items():
            brief = "\n".join(line for i, line in enumerate(kept) if i != index)
            self.assertIn(f"- {part}", self.gate(prompt=brief), part)

    def test_every_harness_s_delegate_tool_is_known(self):
        short = "Fix the cart."
        for tool, field in (("Agent", "prompt"), ("Task", "prompt"), ("task", "prompt"), ("spawn_agent", "message"),
                            ("collaborationspawn_agent", "message"), ("invoke_agent", "prompt"),
                            ("mcp__helper__delegate_task", "task"), ("mcp_helper_delegate_task", "task"), ("helper_delegate_task", "task")):
            self.assertIsNotNone(self.gate(tool, **{field: short}), tool)
            self.assertIsNone(self.gate(tool, **{field: COMPLETE}), tool)
        for tool in ("Bash", "TaskStop", "TaskCreate", "Read", "mcp__helper__task_status"):
            self.assertIsNone(self.gate(tool, prompt=short, task=short), tool)

    def test_codex_items_are_read(self):
        self.assertIsNotNone(self.gate("spawn_agent", items=[{"type": "text", "text": "Fix the cart."}]))
        self.assertIsNone(self.gate("spawn_agent", items=[{"type": "text", "text": COMPLETE}]))

    def test_the_tool_s_own_isolation_setting_counts(self):
        brief = COMPLETE.replace("Isolation: work in /work/shop-wt/cart, never check out in the shared clone.\n", "")
        self.assertIsNone(self.gate(prompt=brief, isolation="worktree"))

    def test_small_lookups_have_a_way_around(self):
        self.assertIsNone(self.gate(prompt="Lookup: where is the cart total computed?"))
        self.assertIsNone(self.gate(prompt="Where is the total?", subagent_type="Explore"))
        self.assertIsNone(self.gate("spawn_agent", message="Where is the total?", agent_type="explorer"))
        self.assertIsNone(self.gate("invoke_agent", prompt="Where?", agent_name="codebase_investigator"))
        self.assertIsNone(self.gate(prompt="Fix it.", env={"PROCESS_PACK_SKIP_GATE": "hotfix"}))

    def test_a_follow_up_to_a_running_delegate_passes(self):
        self.assertIsNone(self.gate("task", prompt="Now the second coupon.", task_id="ses_1"))

    def test_a_brief_in_a_file_is_read_there(self):
        (self.root / "lanes").mkdir()
        (self.root / "lanes/cart.md").write_text(COMPLETE)
        self.assertIsNone(self.gate(prompt="Follow the brief in lanes/cart.md."))
        self.assertIsNone(self.gate(prompt=f"Your brief: `{self.root}/lanes/cart.md`."))
        (self.root / "lanes/cart.md").write_text("Fix the cart.")
        self.assertIsNotNone(self.gate(prompt="Follow the brief in lanes/cart.md."))

    def test_a_brief_on_another_machine_passes(self):
        self.assertIsNone(self.gate(prompt="Follow the brief in /elsewhere/brief.md."))

    def test_what_it_cannot_read_passes(self):
        self.assertIsNone(self.gate("spawn_agent", message=""))
        self.assertIsNone(brief_gate.refusal({"tool_name": "Agent", "tool_input": "?", "cwd": str(self.root)}, {}))

    def test_a_brief_codex_encrypted_passes(self):
        """Codex's second version of agents marks the message as encrypted, so there is nothing to read."""
        self.assertIsNone(self.gate("collaborationspawn_agent", message="gAAAAABn" + "x9Q_-w" * 40 + "=="))

    def test_it_is_off_unless_the_repository_asks(self):
        for settings in ({}, {"brief_check": False}, {"brief_check": True, "enabled": False}):
            self.settings(**settings)
            self.assertIsNone(self.gate(prompt="Fix the cart."))

    def test_as_a_process_it_exits_2_with_the_reason(self):
        def run(prompt):
            payload = {"tool_name": "Agent", "tool_input": {"prompt": prompt}, "cwd": str(self.root)}
            return subprocess.run([sys.executable, str(HERE / "brief_gate.py")], input=json.dumps(payload), capture_output=True, text=True)
        blocked, passed = run("Fix the cart."), run(COMPLETE)
        self.assertEqual((blocked.returncode, blocked.stdout), (2, ""))
        self.assertIn("isolation", blocked.stderr)
        self.assertEqual((passed.returncode, passed.stdout, passed.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
