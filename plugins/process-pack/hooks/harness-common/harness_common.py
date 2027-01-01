#!/usr/bin/env python3
"""
harness_common: shared repo-harness loader, diff router, zero-work test
counter, and exact-SHA receipt store for process-pack hooks and tools.

Standard library only.

Self-test:
    python3 harness_common.py --dry-run
"""
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HARNESS_RELATIVE_PATH = ".process/harness.json"
PLUGIN_JSON_PATH = Path(__file__).resolve().parent.parent.parent / ".claude-plugin" / "plugin.json"
# The one source of when to use each skill. AGENTS.md and the session-start message are made from it.
MOMENTS_PATH = PLUGIN_JSON_PATH.parent.parent / "skills" / "when-to-use.json"

_REGEX_CACHE = {}


def _glob_regex(pattern):
    """'**/' matches zero or more directories, trailing '/**' matches subtree, '*' stays in one segment."""
    if pattern in _REGEX_CACHE:
        return _REGEX_CACHE[pattern]
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == len(pattern):
            out += "(?:/.*)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    compiled = re.compile(f"^{out}$")
    _REGEX_CACHE[pattern] = compiled
    return compiled


def glob_match(path, pattern):
    norm = str(path).replace("\\", "/").lstrip("./")
    pat = str(pattern).replace("\\", "/").lstrip("./")
    return bool(_glob_regex(pat).match(norm))


def matches_any(path, globs):
    return any(glob_match(path, g) for g in (globs or []))


def run_git(cwd, *args, timeout=10):
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else ".",
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def repo_root(cwd):
    out = run_git(cwd, "rev-parse", "--show-toplevel")
    return Path(out).resolve() if out else None


def git_dir(root):
    """This worktree's own git directory, not the one all worktrees share."""
    out = run_git(root, "rev-parse", "--absolute-git-dir")
    return Path(out) if out else Path(root) / ".git"


def current_head_sha(root):
    return run_git(root, "rev-parse", "HEAD")


def installed_pack_version():
    try:
        data = json.loads(PLUGIN_JSON_PATH.read_text())
        return str(data.get("version") or "").strip() or None
    except (OSError, ValueError):
        return None


def load_moments():
    return json.loads(MOMENTS_PATH.read_text())


def skill_lines(names):
    """The list of when to use each skill, one line each, under one heading line."""
    moments = load_moments()
    lines = ["Load the skill before you act when its moment comes:"]
    return lines + [f"- {moments[n]}: `{n}`" if n in moments else f"- `{n}`" for n in names]


def parse_semver(version_str):
    if not version_str:
        return None
    m = re.match(r"^\s*v?(\d+)\.(\d+)\.(\d+)", str(version_str))
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_version_behind(repo_ver, pack_ver):
    rv = parse_semver(repo_ver)
    pv = parse_semver(pack_ver)
    if rv is None or pv is None:
        return False
    return rv < pv


def load_harness(root):
    if root is None:
        return None
    path = Path(root) / HARNESS_RELATIVE_PATH
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        print(f"[process-pack] WARNING: invalid {path}: {e}", file=sys.stderr)
        return None
    if not isinstance(data, dict) or data.get("enabled") is False:
        return None
    return data


def resolve_base_ref(root, harness, explicit_base=None):
    candidates = []
    if explicit_base:
        candidates.extend([explicit_base, f"origin/{explicit_base}"])
    default_base = (harness or {}).get("default_base")
    if default_base:
        candidates.append(default_base)
    head_sym = run_git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head_sym:
        candidates.append(head_sym)
    candidates.extend(["origin/main", "origin/master", "main", "master"])
    seen = set()
    for ref in candidates:
        if not ref or ref in seen:
            continue
        seen.add(ref)
        if run_git(root, "rev-parse", "--verify", "--quiet", ref):
            return ref
    return None


def diff_files_against_base(root, base_ref):
    if base_ref:
        out = run_git(root, "diff", "--name-only", f"{base_ref}...HEAD")
        if out is not None:
            return [line.strip() for line in out.splitlines() if line.strip()]
    out = run_git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD")
    if out:
        return [line.strip() for line in out.splitlines() if line.strip()]
    return []


def staged_files(root):
    out = run_git(root, "diff", "--cached", "--name-only")
    if not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def route_check_lane(harness, changed_files):
    """
    Choose 'fast_portable' or 'full_native' from changed_files.
    Fail-closed: any file matching full_native, or any file outside fast_portable,
    routes to full_native when full_native is configured.
    """
    checks = (harness or {}).get("checks") or {}
    has_fast = isinstance(checks.get("fast_portable"), dict) and bool(checks["fast_portable"].get("command"))
    has_full = isinstance(checks.get("full_native"), dict) and bool(checks["full_native"].get("command"))
    if not has_fast and not has_full:
        return None, None
    if has_fast and not has_full:
        return "fast_portable", checks["fast_portable"]
    if has_full and not has_fast:
        return "full_native", checks["full_native"]

    fast_globs = checks["fast_portable"].get("watch_globs") or []
    full_globs = checks["full_native"].get("watch_globs") or []

    if not changed_files:
        return "fast_portable", checks["fast_portable"]

    for f in changed_files:
        if full_globs and matches_any(f, full_globs):
            return "full_native", checks["full_native"]
        if fast_globs and not matches_any(f, fast_globs):
            return "full_native", checks["full_native"]
    return "fast_portable", checks["fast_portable"]


def lane_satisfies(recorded_lane, required_lane):
    if not required_lane:
        return True
    if recorded_lane == required_lane:
        return True
    return recorded_lane == "full_native" and required_lane == "fast_portable"


def receipt_path(root, kind):
    return git_dir(root) / "process-pack" / f"{kind}.json"


def read_receipt(root, kind):
    path = receipt_path(root, kind)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_receipt(root, kind, payload):
    path = receipt_path(root, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = dict(payload)
    record.setdefault("recorded_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    path.write_text(json.dumps(record, indent=2) + "\n")
    return path


def count_junit_tests(junit_file):
    try:
        tree = ET.parse(junit_file)
        root = tree.getroot()
    except Exception:
        return 0
    cases = root.findall(".//testcase")
    if cases:
        return len(cases)
    total = 0
    for node in [root, *root.findall(".//testsuite")]:
        val = node.attrib.get("tests")
        if val and val.isdigit():
            total += int(val)
    return total


def parse_tests_run(output, zero_work_cfg=None, root=None):
    """
    Count executed tests from command output (or optional JUnit XML).
    Returns an integer >= 0. Fail-closed: returns 0 when nothing matches.
    """
    cfg = zero_work_cfg or {}
    if cfg.get("junit_path") and root is not None:
        junit_file = Path(root) / cfg["junit_path"]
        if junit_file.exists():
            return count_junit_tests(junit_file)

    text = output or ""
    if cfg.get("regex"):
        total = 0
        for m in re.finditer(cfg["regex"], text, re.MULTILINE):
            if m.groups() and m.group(1) and m.group(1).isdigit():
                total += int(m.group(1))
        return total

    # 1. Rust cargo test: "test result: ok. 12 passed; 0 failed; ..."
    cargo_matches = re.findall(r"test result:\s+(?:ok|FAILED)\.\s+(\d+)\s+passed;\s+(\d+)\s+failed", text)
    if cargo_matches:
        return sum(int(p) + int(f) for p, f in cargo_matches)

    # 2. Rust nextest: "Summary [ 1.234s] 42 tests run: 42 passed"
    nextest_matches = re.findall(r"Summary\s+\[[^\]]+\]\s+(\d+)\s+tests?\s+run", text)
    if nextest_matches:
        return sum(int(n) for n in nextest_matches)

    # 3. Node --test: "# tests 14"
    node_matches = re.findall(r"^#\s+tests\s+(\d+)\s*$", text, re.MULTILINE)
    if node_matches:
        return sum(int(n) for n in node_matches)

    # 4. Python unittest: "Ran 15 tests in 0.01s"
    unittest_matches = re.findall(r"^Ran\s+(\d+)\s+tests?\s+in\s+", text, re.MULTILINE)
    if unittest_matches:
        return sum(int(n) for n in unittest_matches)

    # 5. Jest / Vitest: "Tests: 3 passed, 3 total" or "Tests  12 passed (12)"
    js_total = re.findall(r"Tests:\s+.*?(\d+)\s+total", text)
    if js_total:
        return sum(int(n) for n in js_total)
    vitest_matches = re.findall(r"Tests\s+(\d+)\s+passed(?:\s+\((\d+)\))?", text)
    if vitest_matches:
        return sum(int(tot or passed) for passed, tot in vitest_matches)

    # 6. Go test verbose / summary: "--- PASS:" / "--- FAIL:"
    go_cases = re.findall(r"^---\s+(?:PASS|FAIL):\s+", text, re.MULTILINE)
    if go_cases:
        return len(go_cases)

    # 7. Pytest / generic "N passed" / "N/M passed"
    slash_matches = re.findall(r"(\d+)\s*/\s*(\d+)\s+passed", text)
    if slash_matches:
        return sum(int(tot) for _, tot in slash_matches)
    passed_failed = re.findall(r"(?:^|[\s,=])(\d+)\s+passed(?:,\s+(\d+)\s+failed)?", text, re.MULTILINE)
    if passed_failed:
        return sum(int(p) + int(f or 0) for p, f in passed_failed)

    return 0


def read_hook_payload():
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------

def _dry_run():
    import tempfile

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        status = "PASS" if cond else "FAIL"
        print(f"[{status}] {name}")

    # Glob tests
    check("glob **/ matches root-level file", glob_match("foo.rs", "**/*.rs"))
    check("glob **/ matches nested file", glob_match("a/b/foo.rs", "**/*.rs"))
    check("glob /** matches subtree", glob_match("packages/core/x.ts", "packages/core/**"))
    check("glob * stays within segment", not glob_match("a/b.ts", "*.ts"))

    # Semver comparison
    check("semver 1.7.0 < 1.8.0", is_version_behind("1.7.0", "1.8.0"))
    check("semver 1.8.0 not behind 1.8.0", not is_version_behind("1.8.0", "1.8.0"))
    check("semver 2.0.0 not behind 1.8.0", not is_version_behind("2.0.0", "1.8.0"))

    # Lane routing
    sample_harness = {
        "checks": {
            "fast_portable": {"command": "fast", "watch_globs": ["pkg/**", "tests/**"]},
            "full_native": {"command": "full", "watch_globs": ["native/**", "scripts/**"]},
        }
    }
    lane, _ = route_check_lane(sample_harness, ["pkg/a.blood", "tests/b.blood"])
    check("portable-only diff routes to fast_portable", lane == "fast_portable")
    lane, _ = route_check_lane(sample_harness, ["pkg/a.blood", "native/mac.swift"])
    check("mixed native diff routes to full_native", lane == "full_native")
    lane, _ = route_check_lane(sample_harness, ["unknown/file.txt"])
    check("unclassified path fails closed to full_native", lane == "full_native")
    check("full_native satisfies fast_portable", lane_satisfies("full_native", "fast_portable"))
    check("fast_portable does not satisfy full_native", not lane_satisfies("fast_portable", "full_native"))

    # Zero-work parsers
    check("cargo test count", parse_tests_run("test result: ok. 14 passed; 0 failed; 0 ignored") == 14)
    check("cargo test zero fails closed", parse_tests_run("test result: ok. 0 passed; 0 failed; 0 ignored") == 0)
    check("nextest count", parse_tests_run("Summary [ 2.1s] 37 tests run: 37 passed") == 37)
    check("pytest count", parse_tests_run("====== 23 passed, 1 failed in 0.42s ======") == 24)
    check("vitest count", parse_tests_run("Tests  19 passed (19)") == 19)
    check("jest count", parse_tests_run("Tests: 8 passed, 8 total") == 8)
    check("unittest count", parse_tests_run("Ran 9 tests in 0.003s\n\nOK") == 9)
    check("go test count", parse_tests_run("--- PASS: TestA (0.00s)\n--- PASS: TestB (0.00s)\nPASS") == 2)
    check("empty output returns 0", parse_tests_run("nothing ran here") == 0)
    check("custom regex count", parse_tests_run("OK count=11", {"regex": r"count=(\d+)"}) == 11)

    # Receipt round-trip in throwaway repo
    tmp = Path(tempfile.mkdtemp(prefix="harness-common-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp, check=True)
    (tmp / "a.txt").write_text("hi\n")
    subprocess.run(["git", "add", "a.txt"], cwd=tmp, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=tmp, check=True)
    sha = current_head_sha(tmp)
    write_receipt(tmp, "check", {"sha": sha, "lane": "fast_portable", "tests_run": 5, "passed": True})
    rec = read_receipt(tmp, "check")
    check("receipt round-trip matches HEAD SHA", rec is not None and rec.get("sha") == sha and rec.get("tests_run") == 5)

    # Two worktrees of one repo keep separate receipts
    linked = Path(tempfile.mkdtemp(prefix="harness-common-wt-")) / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(linked)], cwd=tmp, check=True)
    write_receipt(linked, "check", {"sha": "other", "passed": False})
    main_rec, linked_rec = read_receipt(tmp, "check"), read_receipt(linked, "check")
    check("a linked worktree does not overwrite the main receipt", main_rec is not None and main_rec.get("sha") == sha)
    check("a linked worktree reads back its own receipt", linked_rec is not None and linked_rec.get("sha") == "other")
    subprocess.run(["git", "worktree", "remove", str(linked)], cwd=tmp, check=True)
    check("removing a worktree removes its receipts", not (tmp / ".git" / "worktrees" / "linked").exists())

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    if "--dry-run" in sys.argv:
        _dry_run()
