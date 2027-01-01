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

With "gate_on": "ready" in .process/harness.json, drafts pass: a push to a
branch with no pull request or with a draft, and `gh pr create --draft`. The
receipts are needed for `gh pr ready`, for a pull request that isn't a draft,
and for a push to one. A push to the base branch, of a tag, or whose pull
request can't be looked up needs them too. Without the setting, every push and
every pull request needs them.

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
import subprocess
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


def gate_actions(command):
    """Yield (action, base_flag_or_None, arguments) for each command the gate looks at.
    For 'pr' the first argument is create, new or ready."""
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
                yield "pr", base, rest[j + 1:]
        elif cmd == "git":
            j = 0
            while j < len(rest) and rest[j] in ("-C", "-c", "--git-dir", "--work-tree"):
                j += 2
            if j < len(rest) and rest[j] == "push":
                # Deleting a remote branch (`git push origin --delete ...` or `:branch`) does not need checks. A lone `:` pushes all matching branches.
                push_args = rest[j + 1:]
                if "--delete" in push_args or "-d" in push_args:
                    continue
                if any(a.startswith(":") and a != ":" for a in push_args):
                    continue
                yield "push", None, push_args


def detect_gate_action(command):
    """Return ('pr', base_flag_or_None) or ('push', None) or (None, None)."""
    for action, base, _ in gate_actions(command):
        return action, base
    return None, None


def open_pull_requests(root, branch):
    """For each open pull request from this branch: is it a draft? Raises RuntimeError when that can't be read."""
    try:
        res = subprocess.run(
            ["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "isDraft"],
            cwd=str(root), capture_output=True, text=True, timeout=6,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr.strip() or "gh failed").splitlines()[0])
        return [bool(pr["isDraft"]) for pr in json.loads(res.stdout)]
    except FileNotFoundError:
        raise RuntimeError("gh isn't installed") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("gh didn't answer in 6 seconds") from None
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("gh's answer couldn't be read") from None


def _current_branch(root):
    target = hc.run_git(root, "rev-parse", "--abbrev-ref", "@{push}")
    if target and "/" in target:
        return target.split("/", 1)[1]
    return hc.run_git(root, "branch", "--show-current") or None


def pushed_branches(root, args):
    """The branches a `git push` writes to. None stands for anything that isn't plainly a branch."""
    places, i = [], 0
    while i < len(args):
        if args[i] in ("--all", "--branches", "--mirror", "--tags"):
            return [None]
        if args[i] in ("-o", "--push-option", "--receive-pack", "--exec", "--repo"):
            i += 1
        elif not args[i].startswith("-"):
            places.append(args[i])
        i += 1
    branches = []
    for spec in places[1:] or ["HEAD"]:
        name = spec.lstrip("+").split(":")[-1]
        if name in ("HEAD", "@"):
            name = _current_branch(root)
        elif name.startswith("refs/heads/"):
            name = name[len("refs/heads/"):]
        elif not name or name.startswith("refs/") or re.search(r"[$`*]", name) or hc.run_git(root, "rev-parse", "--verify", "--quiet", f"refs/tags/{name}"):
            name = None
        branches.append(name)
    return branches


def why_push_needs_receipt(root, harness, branches, look):
    """With gate_on "ready": None when every branch may be pushed without a receipt, else why not."""
    base = (hc.resolve_base_ref(root, harness) or "").removeprefix("origin/")
    for branch in branches:
        if branch is None:
            return "this push writes more than plain branches, or its branch can't be told from the command"
        if branch == base:
            return f"`{branch}` is the base branch"
        try:
            drafts = look(root, branch)
        except RuntimeError as e:
            return f"can't tell whether `{branch}` has a pull request that is no longer a draft ({e})"
        if not all(drafts):
            return f"the pull request of `{branch}` is no longer a draft"
    return None


def _gates_readiness(cwd):
    """(root, harness) when this repository gates readiness instead of every push, else None."""
    root = hc.repo_root(cwd)
    harness = hc.load_harness(root)
    if harness is not None and int(harness.get("level") or 0) >= 1 and harness.get("gate_on") == "ready":
        return root, harness
    return None


def gate_command(cwd, command, env=None, look=open_pull_requests):
    """Return block reason string for a shell command, or None to allow."""
    actions = list(gate_actions(command))
    found = _gates_readiness(cwd) if actions else None
    if not found:
        return evaluate_gate(cwd, actions[0][0], actions[0][1], env) if actions else None
    for action, base, args in actions:
        if action == "pr" and ("--undo" in args if args[0] == "ready" else {"-d", "--draft", "--draft=true"} & set(args)):
            continue
        reason = evaluate_gate(cwd, action, base, env)
        why = why_push_needs_receipt(*found, pushed_branches(found[0], args), look) if reason and action == "push" else ""
        if reason and why is not None:
            return f"{reason} Needed because {why}." if why else f"{reason} A draft doesn't need it."
    return None


def gate_git_hook(cwd, refs, env=None, look=open_pull_requests):
    """The same for git's pre-push hook. `refs` is what git writes to its stdin."""
    reason = evaluate_gate(cwd, "push", env=env)
    found = _gates_readiness(cwd) if reason else None
    if not found:
        return reason
    lines = [line.split() for line in refs.splitlines() if len(line.split()) == 4]
    branches = [r[2][len("refs/heads/"):] if r[2].startswith("refs/heads/") else None for r in lines if set(r[1]) != {"0"}]
    if lines and not branches:
        return None
    why = why_push_needs_receipt(*found, branches or [None], look)
    return f"{reason} Needed because {why}." if why else None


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
        reason = gate_git_hook(os.getcwd(), "" if sys.stdin.isatty() else sys.stdin.read())
        if reason:
            print(reason, file=sys.stderr)
            sys.exit(1)
        sys.exit(0)

    try:
        payload = hc.read_hook_payload()
        cwd = payload.get("cwd") or os.getcwd()
        command = (payload.get("tool_input") or {}).get("command") or ""
        reason = gate_command(cwd, command)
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

    # 8. gate_on "ready": drafts pass, readiness needs the receipt
    path = root / ".process" / "harness.json"
    harness = dict(json.loads(path.read_text()), gate_on="ready")
    path.write_text(json.dumps(harness))
    asked = []

    def prs(*states):
        def look(_root, branch):
            asked.append(branch)
            return list(states)
        return look

    def unreadable(_root, _branch):
        raise RuntimeError("no network")

    def ready(command, look=prs()):
        return gate_command(str(root), command, env={}, look=look)

    check("ready: a push without a pull request passes", ready("git push -u origin feat/test") is None)
    check("ready: a push to a draft passes", ready("git push", prs(True)) is None)
    check("ready: it asks for the pushed branch", asked == ["feat/test", "feat/test"])
    check("ready: a push to a ready pull request is blocked", "no longer a draft" in (ready("git push", prs(False)) or ""))
    check("ready: a push is blocked when the state can't be read", "no network" in (ready("git push", unreadable) or ""))
    check("ready: a push to the base branch is blocked", "base branch" in (ready("git push origin HEAD:main") or ""))
    check("ready: HEAD:other asks for the other branch", ready("git push origin HEAD:refs/heads/other") is None and asked[-1] == "other")
    check("ready: pushing everything is blocked", ready("git push --all") is not None)
    check("ready: pushing all matching branches is blocked", ready("git push origin :") is not None)
    check("ready: a draft pull request passes", ready("gh pr create --draft --fill") is None and ready("gh pr create -d") is None)
    check("ready: a pull request that isn't a draft is blocked", ready("gh pr create --fill") is not None)
    check("ready: marking ready is blocked", ready("gh pr ready 12") is not None)
    check("ready: back to draft passes", ready("gh pr ready 12 --undo") is None)
    check("ready: each command of a line counts", ready("git push && gh pr ready") is not None)
    hook_line = f"refs/heads/feat/test {sha2} refs/heads/feat/test {'0' * 40}\n"
    check("ready: the git hook passes a draft", gate_git_hook(str(root), hook_line, env={}, look=prs(True)) is None)
    check("ready: the git hook blocks a ready one", gate_git_hook(str(root), hook_line, env={}, look=prs(False)) is not None)
    hc.write_receipt(root, "check", {"sha": sha2, "lane": "full_native", "passed": True, "tests_run": 25})
    check("ready: with the receipts everything passes",
          ready("git push", prs(False)) is None and ready("gh pr ready") is None and ready("git push", unreadable) is None)

    del harness["gate_on"]
    path.write_text(json.dumps(harness))
    hc.write_receipt(root, "check", {"sha": "deadbeef", "lane": "fast_portable", "passed": True, "tests_run": 1})
    asked.clear()
    check("default: a draft and its pushes are blocked as before",
          all(ready(c, prs(True)) for c in ("git push", "gh pr create --draft", "gh pr ready")) and not asked)

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
    else:
        main()
