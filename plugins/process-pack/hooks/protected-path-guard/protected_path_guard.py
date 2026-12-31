#!/usr/bin/env python3
"""
protected-path-guard: PreToolUse hook for Edit, Write, and MultiEdit tools.

Blocks edits to repo paths listed under protected_paths in .process/harness.json
unless the declared override environment variable (or PROCESS_PACK_ALLOW_PROTECTED_EDIT)
is set to a non-empty value.

Silent when .process/harness.json is absent or declares no protected_paths.
Standard library only.

Exit codes: 0 = allow, 2 = block (JSON decision on stdout, reason on stderr).

Dry run / self-test:
    python3 protected_path_guard.py --dry-run
"""
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness-common"))

import harness_common as hc  # noqa: E402

DEFAULT_OVERRIDE_ENV = "PROCESS_PACK_ALLOW_PROTECTED_EDIT"


def _extract_target_paths(tool_input):
    if not isinstance(tool_input, dict):
        return []
    paths = []
    for key in ("file_path", "path", "target_file"):
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            paths.append(val.strip())
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                val = item.get("file_path") or item.get("path")
                if isinstance(val, str) and val.strip():
                    paths.append(val.strip())
    return paths


def check_paths(target_paths, cwd, env=None):
    """Return block reason string, or None to allow."""
    env = os.environ if env is None else env
    if not target_paths:
        return None

    for raw_path in target_paths:
        p = Path(raw_path)
        abs_p = p if p.is_absolute() else (Path(cwd) / p)
        probe_dir = abs_p.parent if abs_p.parent.exists() else Path(cwd)
        root = hc.repo_root(probe_dir) or hc.repo_root(cwd)
        harness = hc.load_harness(root)
        if harness is None:
            continue
        protected = harness.get("protected_paths") or []
        if not protected:
            continue
        try:
            rel = abs_p.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        for entry in protected:
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            if hc.glob_match(rel, entry["path"]):
                override_env = entry.get("override_env") or DEFAULT_OVERRIDE_ENV
                if env.get(override_env) or env.get(DEFAULT_OVERRIDE_ENV):
                    continue
                reason = entry.get("reason") or "declared protected in .process/harness.json"
                override = entry.get("override") or f"Obtain explicit approval or set {override_env}=1."
                return (
                    f"[protected-path-guard] Blocked edit to protected path `{rel}` "
                    f"(matched `{entry['path']}`): {reason} Override: {override}"
                )
    return None


def main():
    try:
        payload = hc.read_hook_payload()
        cwd = payload.get("cwd") or os.getcwd()
        tool_input = payload.get("tool_input") or {}
        reason = check_paths(_extract_target_paths(tool_input), cwd)
    except Exception as e:
        print(f"[protected-path-guard] skipped: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(0)
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
        print(reason, file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


def _dry_run():
    import subprocess
    import tempfile

    root = Path(tempfile.mkdtemp(prefix="protected-guard-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / ".process").mkdir()
    (root / "generated").mkdir()
    (root / "src").mkdir()
    (root / ".process" / "harness.json").write_text(json.dumps({
        "version": "1.0",
        "pack_version": "1.8.0",
        "level": 1,
        "protected_paths": [
            {"path": "generated/**", "reason": "codegen output", "override": "run codegen"}
        ],
    }))
    (root / "generated" / "api.ts").write_text("// gen\n")
    (root / "src" / "app.ts").write_text("// app\n")

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    r_block = check_paths([str(root / "generated" / "api.ts")], str(root), env={})
    check("blocks edit to protected path", r_block is not None and "generated/api.ts" in r_block)

    r_ok = check_paths([str(root / "src" / "app.ts")], str(root), env={})
    check("allows edit to normal path", r_ok is None)

    r_override = check_paths([str(root / "generated" / "api.ts")], str(root), env={DEFAULT_OVERRIDE_ENV: "1"})
    check("override env allows protected edit", r_override is None)

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
    else:
        main()
