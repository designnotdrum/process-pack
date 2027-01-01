#!/usr/bin/env python3
"""
repo-bootstrap: SessionStart hook.

When a repository has .process/harness.json, injects a compact summary of the
repo's active process-pack harness (maturity level, when to use which skill, diff-routed
checks, review policy, protected paths, invariants, and short principles/goals
files) into session context, plus a one-line upgrade notice if the repo trails
the installed process-pack version.

Silent when .process/harness.json is absent or disabled. Never blocks.
Standard library only.

Dry run / self-test:
    python3 repo_bootstrap.py --dry-run
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "harness-common"))

sys.path.insert(0, str(PLUGIN_ROOT / "tools" / "pp-skills"))

import harness_common as hc  # noqa: E402
import pp_skills  # noqa: E402

INLINE_LINE_LIMIT = 60


def _read_short_doc(root, rel_path, label):
    if not rel_path:
        return None
    full = Path(root) / rel_path
    if not full.exists():
        return None
    try:
        lines = full.read_text().splitlines()
    except OSError:
        return None
    non_empty = [l for l in lines if l.strip()]
    if not non_empty:
        return None
    if len(lines) <= INLINE_LINE_LIMIT:
        body = "\n".join(lines).strip()
        return f"### {label} ({rel_path})\n{body}"
    return f"### {label}: read `{rel_path}` fresh ({len(lines)} lines)"


def bootstrap_text(cwd, installed_version=None):
    """Build SessionStart additionalContext string, or None when inactive."""
    root = hc.repo_root(cwd)
    if root is None:
        return None
    harness_path = root / hc.HARNESS_RELATIVE_PATH
    if not harness_path.exists():
        if (root / ".process" / "repo.yaml").exists():
            return (
                "[process-pack] This repo has `.process/repo.yaml` (L0) but no `.process/harness.json`. "
                "Run `/pp-upgrade` (or `pp_check.py audit`) to inspect L0-L4 readiness and wire repo hooks."
            )
        return None
    harness = hc.load_harness(root)
    if harness is None:
        return None

    level = harness.get("level", 0)
    target = harness.get("target_level")
    repo_ver = harness.get("pack_version")
    pack_ver = installed_version if installed_version is not None else hc.installed_pack_version()
    repo_label = harness.get("repo_name") or root.name

    level_str = f"L{level}" + (f" (target L{target})" if isinstance(target, int) and target > level else "")
    lines = [
        f"[process-pack harness active for `{repo_label}`: {level_str}, config `.process/harness.json`]"
    ]

    skills = harness.get("active_skills") or []
    if skills:
        lines += ["", *hc.skill_lines(skills), ""]

    checks = harness.get("checks") or {}
    if checks:
        parts = []
        for lane_name in ("fast_portable", "full_native"):
            lane = checks.get(lane_name)
            if isinstance(lane, dict) and lane.get("command"):
                budget = f", budget {lane['budget_seconds']}s" if lane.get("budget_seconds") else ""
                parts.append(f"{lane_name}=`{lane['command']}`{budget}")
        if parts:
            lines.append(f"- Diff-routed checks (run via `pp-check` to stamp exact-SHA receipt): {'; '.join(parts)}")

    review = harness.get("review_policy") or {}
    if review:
        repro = "blocking comments require a live repro or concrete invariant violation" if review.get("require_live_repro", True) else "standard review"
        rounds = review.get("max_rounds", 2)
        who = review.get("independent_reviewer") or "independent reviewer (never self-review)"
        lines.append(f"- Review policy: {who}; {repro}; max {rounds} round(s).")

    protected = harness.get("protected_paths") or []
    if protected:
        globs = ", ".join(f"`{p['path']}`" for p in protected if isinstance(p, dict) and p.get("path"))
        if globs:
            lines.append(f"- Protected paths (blocked on edit/commit without override): {globs}")

    invariants = harness.get("invariants") or []
    if invariants:
        inv_parts = []
        for inv in invariants:
            if isinstance(inv, dict) and inv.get("name"):
                inv_parts.append(f"{inv['name']} ({', '.join(inv.get('watch_globs') or [])} -> {', '.join(inv.get('model_globs') or [])})")
        if inv_parts:
            lines.append(f"- Path-to-model invariants: {'; '.join(inv_parts)}")

    never_wait = harness.get("never_wait_checks") or []
    if never_wait:
        lines.append(f"- Never-wait checks: {', '.join(never_wait)}")

    behind = bool(pack_ver and repo_ver and hc.is_version_behind(repo_ver, pack_ver))
    if not behind and pp_skills.check(root):
        lines.append(
            "- The skills in `.agents/skills` or the block in `AGENTS.md` are out of date. "
            f"Run `python3 \"{PLUGIN_ROOT / 'tools' / 'pp-skills' / 'pp_skills.py'}\" sync`."
        )
    if behind:
        lines.append(
            f"- Upgrade available: process-pack {pack_ver} installed (repo is on {repo_ver}, {level_str}). Run `/pp-upgrade` when ready."
        )

    principles = _read_short_doc(root, harness.get("principles_file", ".process/principles.md"), "Design principles")
    goals = _read_short_doc(root, harness.get("goals_file", ".process/goals.md"), "Project goals")
    for block in (principles, goals):
        if block:
            lines.append("")
            lines.append(block)

    return "\n".join(lines)


def main():
    try:
        payload = hc.read_hook_payload()
        cwd = payload.get("cwd") or os.getcwd()
        text = bootstrap_text(cwd)
    except Exception as e:
        print(f"[repo-bootstrap] skipped: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)
    if text:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))
    sys.exit(0)


def _dry_run():
    import subprocess
    import tempfile

    def make_repo(files):
        root = Path(tempfile.mkdtemp(prefix="repo-bootstrap-"))
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "init", "--allow-empty"], cwd=root, check=True)
        return root

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    # 1. Silent when neither harness.json nor repo.yaml exists
    r1 = make_repo({"README.md": "hi\n"})
    check("silent without harness.json or repo.yaml", bootstrap_text(str(r1), installed_version="1.8.0") is None)

    # 1b. Nudges when repo.yaml exists without harness.json
    r1b = make_repo({".process/repo.yaml": "version: '1.0'\n"})
    nudge = bootstrap_text(str(r1b), installed_version="1.8.0")
    check("nudges L0 repo with repo.yaml and no harness.json", nudge is not None and "pp-upgrade" in nudge)

    # 2. Silent when disabled (even if repo.yaml also exists)
    r2 = make_repo({
        ".process/repo.yaml": "version: '1.0'\n",
        ".process/harness.json": json.dumps({"version": "1.0", "pack_version": "1.8.0", "level": 1, "enabled": False}),
    })
    check("silent when enabled=false", bootstrap_text(str(r2), installed_version="1.8.0") is None)

    # 3. Active repo injects level, principles, goals, review policy, and drift notice
    harness = {
        "version": "1.0",
        "pack_version": "1.7.0",
        "repo_name": "demo-app",
        "level": 2,
        "target_level": 3,
        "active_skills": ["verification-gates", "fleet-triage"],
        "checks": {"fast_portable": {"command": "pytest", "budget_seconds": 60}},
        "review_policy": {"independent_reviewer": "external-reviewer", "require_live_repro": True, "max_rounds": 2},
        "protected_paths": [{"path": "generated/**", "reason": "codegen"}],
    }
    r3 = make_repo({
        ".process/harness.json": json.dumps(harness),
        ".process/principles.md": "- Keep hot loops allocation-free.\n",
        ".process/goals.md": "- Fast checks under 60s.\n",
    })
    out = bootstrap_text(str(r3), installed_version="1.8.0")
    check("active repo returns context", out is not None)
    check("includes level and target", "L2 (target L3)" in (out or ""))
    check("says when to use each skill", "- about to say that something is done: `verification-gates`" in (out or ""))
    check("inlines principles", "Keep hot loops allocation-free." in (out or ""))
    check("inlines goals", "Fast checks under 60s." in (out or ""))
    check("emits upgrade notice when behind", "Upgrade available: process-pack 1.8.0" in (out or ""))
    check("no upgrade notice when current", "Upgrade available" not in (bootstrap_text(str(r3), installed_version="1.7.0") or ""))

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
    else:
        main()
