#!/usr/bin/env python3
"""
pr-and-push-gate: PreToolUse hook for Bash (`gh pr create`, `gh pr ready`,
`git push`) AND reusable git pre-push hook (`--git-hook`).

Enforces exact-SHA receipts declared by .process/harness.json:
  - L1+: diff-routed check receipt matching HEAD SHA with tests_run >= min_tests
         (zero-work guard: a test gate cannot pass on 0 executed tests).
  - L2+: independent review receipt matching HEAD SHA when diff touches
         review_policy.triggers.
  - L3+: interleaved ABBA benchmark receipt matching HEAD SHA when diff touches
         benchmarks[].watch_globs.

Silent when .process/harness.json is absent, disabled, or at L0.
Escape hatch: set PROCESS_PACK_SKIP_GATE="<reason>" (logged to stderr).
Standard library only.

Exit codes: 0 = allow, 2 = block (Claude Code PreToolUse) or 1 (--git-hook).

Dry run / self-test:
    python3 pr_and_push_gate.py --dry-run
"""
import json
import os
import re
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "harness-common"))

import harness_common as hc  # noqa: E402

SKIP_GATE_ENV = "PROCESS_PACK_SKIP_GATE"
HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\s*(?=\n|$)", re.S)
SEPARATORS = {";", "&", "&&", "|", "||", "(", ")", "\n"}
PREFIX_WORDS = {"env", "command", "exec", "nohup", "time"}


def _segments(command):
    text = HEREDOC_RE.sub(" ", command or "").replace("\n", " ; ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return []
    segments, current = [], []
    for tok in tokens:
        if tok in SEPARATORS or set(tok) <= set(";&|()"):
            if current:
                segments.append(current)
            current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def detect_gate_action(command):
    """Return ('pr', base_flag_or_None) or ('push', None) or (None, None)."""
    for words in _segments(command):
        i = 0
        while i < len(words) and (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[i]) or words[i] in PREFIX_WORDS):
            i += 1
        if i >= len(words):
            continue
        cmd = words[i]
        rest = words[i + 1:]
        if any(a in ("--help", "-h", "--dry-run", "-n") for a in rest):
            continue
        if cmd == "gh":
            j = 0
            while j < len(rest) and rest[j] in ("-R", "--repo"):
                j += 2
            if rest[j:j + 1] == ["pr"] and len(rest) > j + 1 and rest[j + 1] in ("create", "new", "ready"):
                base = None
                args = rest[j + 2:]
                for k, a in enumerate(args):
                    if a in ("-B", "--base") and k + 1 < len(args):
                        base = args[k + 1]
                    elif a.startswith("--base="):
                        base = a.split("=", 1)[1]
                return "pr", base
        elif cmd == "git":
            j = 0
            while j < len(rest) and rest[j] in ("-C", "-c", "--git-dir", "--work-tree"):
                j += 2
            if j < len(rest) and rest[j] == "push":
                # Deleting a remote branch (`git push origin --delete ...` or `:branch`) does not need checks
                push_args = rest[j + 1:]
                if "--delete" in push_args or "-d" in push_args:
                    continue
                if any(a.startswith(":") for a in push_args):
                    continue
                return "push", None
    return None, None


def evaluate_gate(cwd, action="pr", explicit_base=None, env=None):
    """Return block reason string, or None to allow."""
    env = os.environ if env is None else env
    if env.get(SKIP_GATE_ENV):
        print(f"[pr-and-push-gate] bypassed via {SKIP_GATE_ENV}: {env[SKIP_GATE_ENV]}", file=sys.stderr)
        return None

    root = hc.repo_root(cwd)
    harness = hc.load_harness(root)
    if harness is None:
        return None

    level = int(harness.get("level") or 0)
    if level < 1:
        return None

    head_sha = hc.current_head_sha(root)
    if not head_sha:
        return None

    base_ref = hc.resolve_base_ref(root, harness, explicit_base=explicit_base)
    changed = hc.diff_files_against_base(root, base_ref)

    # 1. L1+: Diff-routed check + zero-work guard receipt
    req_lane, lane_cfg = hc.route_check_lane(harness, changed)
    if req_lane and lane_cfg:
        zero_cfg = lane_cfg.get("zero_work") or {}
        zw_enabled = zero_cfg.get("enabled", True)
        min_tests = int(zero_cfg.get("min_tests", 1))
        rec = hc.read_receipt(root, "check")
        ok = (
            rec is not None
            and rec.get("sha") == head_sha
            and rec.get("passed") is True
            and hc.lane_satisfies(rec.get("lane"), req_lane)
            and (not zw_enabled or int(rec.get("tests_run") or 0) >= min_tests)
        )
        if not ok:
            pp_check_cmd = f"python3 \"{PLUGIN_ROOT / 'tools' / 'pp-check' / 'pp_check.py'}\" --lane {req_lane}"
            why = "no check receipt for HEAD"
            if rec is not None:
                if rec.get("sha") != head_sha:
                    why = f"check receipt is stale ({str(rec.get('sha'))[:8]} != HEAD {head_sha[:8]})"
                elif rec.get("passed") is not True:
                    why = "last check receipt failed"
                elif not hc.lane_satisfies(rec.get("lane"), req_lane):
                    why = f"diff requires `{req_lane}` lane (receipt only covered `{rec.get('lane')}`)"
                elif zw_enabled and int(rec.get("tests_run") or 0) < min_tests:
                    why = f"zero-work guard failed (tests_run={rec.get('tests_run', 0)} < {min_tests})"
            return (
                f"[pr-and-push-gate] Blocked `{action}`: {why}. "
                f"Run `{pp_check_cmd}` (lane `{req_lane}`: `{lane_cfg['command']}`) to stamp an exact-SHA receipt."
            )

    # 2. L2+: Independent review receipt when diff touches review triggers
    review_cfg = harness.get("review_policy") or {}
    triggers = review_cfg.get("triggers") or []
    triggered_review_files = [f for f in changed if hc.matches_any(f, triggers)]
    if level >= 2 and triggered_review_files:
        rec = hc.read_receipt(root, "review")
        max_rounds = int(review_cfg.get("max_rounds", 2))
        ok = (
            rec is not None
            and rec.get("sha") == head_sha
            and rec.get("verdict") == "pass"
            and bool(rec.get("reviewer"))
        )
        if not ok:
            who = review_cfg.get("independent_reviewer") or "an independent reviewer"
            pp_check_cmd = f"python3 \"{PLUGIN_ROOT / 'tools' / 'pp-check' / 'pp_check.py'}\" record-review --reviewer <name> --verdict pass"
            return (
                f"[pr-and-push-gate] Blocked `{action}`: diff touches review-triggered file(s) "
                f"{', '.join(triggered_review_files[:5])} with no passing independent review receipt for HEAD {head_sha[:8]}. "
                f"Commission {who} (live repro required to block, max {max_rounds} rounds), then run `{pp_check_cmd}`."
            )

    # 3. L3+: Interleaved ABBA benchmark receipt when diff touches benchmark watch_globs
    if level >= 3:
        needed_benches = []
        for bench in harness.get("benchmarks") or []:
            if not isinstance(bench, dict) or not bench.get("name"):
                continue
            if any(hc.matches_any(f, bench.get("watch_globs") or []) for f in changed):
                needed_benches.append(bench["name"])
        if needed_benches:
            rec = hc.read_receipt(root, "bench")
            passed_benches = set((rec or {}).get("passed_benchmarks") or [])
            missing = [b for b in needed_benches if b not in passed_benches]
            if rec is None or rec.get("sha") != head_sha or rec.get("passed") is not True or missing:
                abba_cmd = f"python3 \"{PLUGIN_ROOT / 'tools' / 'abba-bench' / 'abba_bench.py'}\""
                return (
                    f"[pr-and-push-gate] Blocked `{action}`: diff touches benchmarked path(s) requiring ABBA receipt "
                    f"for HEAD {head_sha[:8]} (missing: {', '.join(missing or needed_benches)}). "
                    f"Run `{abba_cmd}` first."
                )

    return None


def main():
    if "--git-hook" in sys.argv:
        reason = evaluate_gate(os.getcwd(), action="push")
        if reason:
            print(reason, file=sys.stderr)
            sys.exit(1)
        sys.exit(0)

    try:
        payload = hc.read_hook_payload()
        cwd = payload.get("cwd") or os.getcwd()
        command = (payload.get("tool_input") or {}).get("command") or ""
        action, base = detect_gate_action(command)
        if not action:
            sys.exit(0)
        reason = evaluate_gate(cwd, action=action, explicit_base=base)
    except Exception as e:
        print(f"[pr-and-push-gate] skipped: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)

    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
        print(reason, file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def _dry_run():
    import subprocess
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="pr-gate-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / ".process").mkdir()
    (root / "pkg").mkdir()
    (root / "native").mkdir()
    (root / "auth").mkdir()
    (root / ".process" / "harness.json").write_text(json.dumps({
        "version": "1.0",
        "pack_version": "1.8.0",
        "level": 3,
        "default_base": "main",
        "checks": {
            "fast_portable": {"command": "echo fast", "watch_globs": ["pkg/**"], "zero_work": {"enabled": True, "min_tests": 1}},
            "full_native": {"command": "echo full", "watch_globs": ["native/**", "auth/**"], "zero_work": {"enabled": True, "min_tests": 1}},
        },
        "review_policy": {"independent_reviewer": "ext-rev", "max_rounds": 2, "triggers": ["auth/**"]},
        "benchmarks": [{"name": "hot-loop", "command": "echo bench", "watch_globs": ["pkg/**"]}],
    }))
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "feat/test"], cwd=root, check=True)
    (root / "pkg" / "a.txt").write_text("hello\n")
    subprocess.run(["git", "add", "pkg/a.txt"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "portable change"], cwd=root, check=True)
    sha = hc.current_head_sha(root)

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    # 1. Command detection
    check("detects gh pr create", detect_gate_action("gh pr create --base main --title hi") == ("pr", "main"))
    check("detects git push", detect_gate_action("git push -u origin feat/test") == ("push", None))
    check("ignores git push --delete", detect_gate_action("git push origin --delete old-branch") == (None, None))
    check("ignores git status", detect_gate_action("git status") == (None, None))

    # 2. Missing check receipt -> block
    r1 = evaluate_gate(str(root), action="pr", env={})
    check("blocks without check receipt", r1 is not None and "no check receipt" in r1)

    # 3. Zero-work receipt -> block
    hc.write_receipt(root, "check", {"sha": sha, "lane": "fast_portable", "passed": True, "tests_run": 0})
    r2 = evaluate_gate(str(root), action="pr", env={})
    check("blocks on zero-work receipt (0 tests)", r2 is not None and "zero-work guard failed" in r2)

    # 4. Valid check receipt on L3 repo touching benchmarked path -> blocks until bench receipt exists
    hc.write_receipt(root, "check", {"sha": sha, "lane": "fast_portable", "passed": True, "tests_run": 7})
    r3 = evaluate_gate(str(root), action="pr", env={})
    check("blocks L3 benchmarked diff without ABBA receipt", r3 is not None and "ABBA receipt" in r3)

    # 5. Valid bench receipt -> allows
    hc.write_receipt(root, "bench", {"sha": sha, "passed": True, "passed_benchmarks": ["hot-loop"]})
    r4 = evaluate_gate(str(root), action="pr", env={})
    check("allows when check + bench receipts match HEAD", r4 is None)

    # 6. Touching auth/ requires full_native + independent review
    (root / "auth" / "login.ts").write_text("export {};\n")
    subprocess.run(["git", "add", "auth/login.ts"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "auth change"], cwd=root, check=True)
    sha2 = hc.current_head_sha(root)
    hc.write_receipt(root, "check", {"sha": sha2, "lane": "fast_portable", "passed": True, "tests_run": 7})
    r5 = evaluate_gate(str(root), action="pr", env={})
    check("blocks fast_portable receipt when diff requires full_native", r5 is not None and "requires `full_native`" in r5)

    hc.write_receipt(root, "check", {"sha": sha2, "lane": "full_native", "passed": True, "tests_run": 25})
    r6 = evaluate_gate(str(root), action="pr", env={})
    check("blocks review-triggered diff without independent review receipt", r6 is not None and "independent review receipt" in r6)

    hc.write_receipt(root, "review", {"sha": sha2, "verdict": "pass", "reviewer": "ext-rev", "rounds": 1})
    hc.write_receipt(root, "bench", {"sha": sha2, "passed": True, "passed_benchmarks": ["hot-loop"]})
    r7 = evaluate_gate(str(root), action="pr", env={})
    check("allows once full_native + review + bench receipts match HEAD", r7 is None)

    # 7. Escape hatch bypasses
    hc.write_receipt(root, "check", {"sha": "deadbeef", "lane": "fast_portable", "passed": True, "tests_run": 1})
    r8 = evaluate_gate(str(root), action="pr", env={SKIP_GATE_ENV: "emergency revert"})
    check("escape hatch bypasses gate", r8 is None)

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
    else:
        main()
