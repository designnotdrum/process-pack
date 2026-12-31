#!/usr/bin/env python3
"""
commit-gate: PreToolUse hook for Bash (`git commit`) AND reusable git pre-commit hook.

Enforces three mechanical commit rules declared by a repo:
  1. protected_paths in .process/harness.json
  2. invariants (path-to-model coupling) in .process/harness.json
  3. stub-guard markers in .process/stub-guard.config.json (delegates to stub-guard)

Silent when a repo has neither .process/harness.json nor .process/stub-guard.config.json.
Standard library only.

Usage:
  Claude Code PreToolUse hook: reads JSON payload from stdin, exits 0 or 2.
  Git pre-commit hook:         python3 commit_gate.py --git-hook
  Self-test:                   python3 commit_gate.py --dry-run
"""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness-common"))
sys.path.insert(0, str(HERE.parent / "stub-guard"))

import harness_common as hc  # noqa: E402
import stub_guard  # noqa: E402

COMMIT_RE = re.compile(r"(?:^|[;&|]\s*)(?:\S+=\S+\s+)*git(?:\s+-C\s+\S+)?\s+commit(?:\s|$)")
ALLOW_PROTECTED_ENV = "PROCESS_PACK_ALLOW_PROTECTED_EDIT"
SKIP_INVARIANT_ENV = "PROCESS_PACK_SKIP_INVARIANT"


def is_commit_command(command):
    if not command:
        return False
    if re.search(r"--help|\s-h(?:\s|$)", command):
        return False
    return bool(COMMIT_RE.search(command))


def check_staged_commit(cwd, env=None):
    """Return block reason string, or None to allow."""
    env = os.environ if env is None else env
    root = hc.repo_root(cwd)
    if root is None:
        return None

    staged = hc.staged_files(root)
    if not staged:
        return None

    harness = hc.load_harness(root)
    if harness is not None:
        # 1. Protected paths
        for entry in harness.get("protected_paths") or []:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            override_env = entry.get("override_env") or ALLOW_PROTECTED_ENV
            if env.get(override_env) or env.get(ALLOW_PROTECTED_ENV):
                continue
            hits = [f for f in staged if hc.glob_match(f, entry["path"])]
            if hits:
                reason = entry.get("reason") or "declared protected in .process/harness.json"
                override = entry.get("override") or f"Obtain explicit approval or set {override_env}=1."
                return (
                    f"[commit-gate] Blocked commit touching protected path(s) {', '.join(hits)} "
                    f"(matched `{entry['path']}`): {reason} Override: {override}"
                )

        # 2. Path-to-model invariants
        if not env.get(SKIP_INVARIANT_ENV):
            for inv in harness.get("invariants") or []:
                if not isinstance(inv, dict):
                    continue
                watched = [f for f in staged if hc.matches_any(f, inv.get("watch_globs") or [])]
                if not watched:
                    continue
                models = [f for f in staged if hc.matches_any(f, inv.get("model_globs") or [])]
                if not models:
                    why = inv.get("reason") or "Update or review-stamp the corresponding model/spec in the same commit."
                    return (
                        f"[commit-gate] Blocked commit for invariant `{inv.get('name', 'unnamed')}`: "
                        f"staged {', '.join(watched)} without any matching model file "
                        f"({', '.join(inv.get('model_globs') or [])}). {why} "
                        f"(Override: set {SKIP_INVARIANT_ENV}=1 with an explicit reason.)"
                    )

    # 3. Delegate to stub-guard when configured
    stub_cfg_path = root / stub_guard.CONFIG_RELATIVE_PATH
    stub_cfg = stub_guard.load_config_or_none(stub_cfg_path)
    if stub_cfg:
        override_var = stub_cfg.get("override_env_var") or stub_guard.DEFAULT_OVERRIDE_VAR
        if not env.get(override_var):
            diff_text = stub_guard.staged_diff(str(root))
            exclude = set(stub_cfg.get("exclude_paths") or [])
            exclude.add(stub_guard.CONFIG_RELATIVE_PATH)
            matches = stub_guard.find_stub_matches(diff_text, stub_cfg.get("patterns") or [], exclude_paths=exclude)
            if matches:
                files = sorted({m[0] or "<unknown>" for m in matches})
                names = sorted({m[1] for m in matches})
                return (
                    f"[commit-gate/stub-guard] Blocked commit containing declared stub marker(s) "
                    f"{', '.join(names)} in {', '.join(files)}. Revert stubs before committing "
                    f"(or set {override_var}=1)."
                )

    return None


def main():
    if "--git-hook" in sys.argv:
        reason = check_staged_commit(os.getcwd())
        if reason:
            print(reason, file=sys.stderr)
            sys.exit(1)
        sys.exit(0)

    try:
        payload = hc.read_hook_payload()
        cwd = payload.get("cwd") or os.getcwd()
        command = (payload.get("tool_input") or {}).get("command") or ""
        if not is_commit_command(command):
            sys.exit(0)
        reason = check_staged_commit(cwd)
    except Exception as e:
        print(f"[commit-gate] skipped: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)

    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
        print(reason, file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def _dry_run():
    import subprocess
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="commit-gate-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / ".process").mkdir()
    (root / "src" / "sync").mkdir(parents=True)
    (root / "specs" / "sync").mkdir(parents=True)
    (root / "generated").mkdir()
    (root / ".process" / "harness.json").write_text(json.dumps({
        "version": "1.0",
        "pack_version": "1.8.0",
        "level": 2,
        "protected_paths": [{"path": "generated/**", "reason": "codegen"}],
        "invariants": [{
            "name": "sync-model",
            "watch_globs": ["src/sync/**"],
            "model_globs": ["specs/sync/**"],
            "reason": "Keep sync model aligned.",
        }],
    }))
    subprocess.run(["git", "add", ".process/harness.json"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    # 1. Protected path staged -> block
    (root / "generated" / "a.ts").write_text("x\n")
    subprocess.run(["git", "add", "generated/a.ts"], cwd=root, check=True)
    r1 = check_staged_commit(str(root), env={})
    check("blocks staged protected path", r1 is not None and "generated/a.ts" in r1)
    subprocess.run(["git", "reset", "-q", "HEAD", "generated/a.ts"], cwd=root, check=True)

    # 2. Watched invariant file staged without model -> block
    (root / "src" / "sync" / "queue.ts").write_text("export const x = 1;\n")
    subprocess.run(["git", "add", "src/sync/queue.ts"], cwd=root, check=True)
    r2 = check_staged_commit(str(root), env={})
    check("blocks invariant change without model file", r2 is not None and "sync-model" in r2)

    # 3. Staging matching model file satisfies invariant -> allow
    (root / "specs" / "sync" / "queue.tla").write_text("\\* Reviewed\n")
    subprocess.run(["git", "add", "specs/sync/queue.tla"], cwd=root, check=True)
    r3 = check_staged_commit(str(root), env={})
    check("allows invariant change when model file is staged", r3 is None)

    # 4. Command recognizer
    check("recognizes git commit", is_commit_command("git add -A && git commit -m 'hi'"))
    check("ignores git log", not is_commit_command("git log -n 5"))

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
    else:
        main()
