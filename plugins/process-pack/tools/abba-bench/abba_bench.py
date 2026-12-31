#!/usr/bin/env python3
"""
abba_bench: language-agnostic interleaved ABBA benchmark gate.

Compares a base git ref (A) against HEAD (B) using detached temporary worktrees
in an interleaved A-B-B-A order (repeated for `rounds` rounds) so background CPU
jitter cancels out. Fails closed if HEAD's median wall-clock time regresses past
max_regression_pct, and writes an exact-SHA bench receipt under
<git-common-dir>/process-pack/bench.json.

Standard library only.

Usage:
  python3 abba_bench.py [--base <ref>] [--name <bench_name>] [--all] [--rounds N]
  python3 abba_bench.py --dry-run
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent.parent
sys.path.insert(0, str(PLUGIN_ROOT / "hooks" / "harness-common"))

import harness_common as hc  # noqa: E402


def _time_once(command, cwd):
    t0 = time.monotonic()
    res = subprocess.run(
        command,
        shell=True,
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    elapsed = time.monotonic() - t0
    return res.returncode, elapsed, res.stdout or ""


def run_abba_for_benchmark(root, base_ref, bench, rounds_override=None, quiet=False):
    name = bench["name"]
    cmd = bench["command"]
    rounds = int(rounds_override or bench.get("rounds", 2))
    max_reg_pct = float(bench.get("max_regression_pct", 10.0))

    wt_parent = Path(tempfile.mkdtemp(prefix=f"abba-{name}-"))
    wt_a = wt_parent / "base"
    wt_b = wt_parent / "head"

    try:
        subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt_a), base_ref], cwd=root, check=True)
        subprocess.run(["git", "worktree", "add", "--detach", "-q", str(wt_b), "HEAD"], cwd=root, check=True)

        samples_a, samples_b = [], []
        # Interleaved A-B-B-A order per round to cancel thermal/background drift
        for r in range(rounds):
            order = [("A", wt_a, samples_a), ("B", wt_b, samples_b), ("B", wt_b, samples_b), ("A", wt_a, samples_a)]
            for label, wt, bucket in order:
                rc, elapsed, out = _time_once(cmd, wt)
                if rc != 0:
                    return {
                        "name": name,
                        "passed": False,
                        "error": f"benchmark `{name}` failed on {label} (round {r + 1}, exit {rc}): {out[-300:].strip()}",
                    }
                bucket.append(elapsed)

        med_a = statistics.median(samples_a)
        med_b = statistics.median(samples_b)
        pct_change = ((med_b - med_a) / med_a * 100.0) if med_a > 0 else 0.0
        passed = pct_change <= max_reg_pct
        result = {
            "name": name,
            "base_ref": base_ref,
            "rounds": rounds,
            "base_median_s": round(med_a, 4),
            "head_median_s": round(med_b, 4),
            "delta_pct": round(pct_change, 2),
            "max_regression_pct": max_reg_pct,
            "passed": passed,
        }
        if not quiet:
            tag = "PASS" if passed else "FAIL"
            print(
                f"[abba-bench] {tag} `{name}`: base={med_a:.4f}s head={med_b:.4f}s "
                f"delta={pct_change:+.2f}% (limit +{max_reg_pct:.1f}%)"
            )
        return result
    finally:
        for wt in (wt_a, wt_b):
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wt_parent.rmdir()
        except OSError:
            pass


def run_benchmarks(cwd, explicit_base=None, name_filter=None, run_all=False, rounds_override=None, quiet=False):
    root = hc.repo_root(cwd)
    if root is None:
        print("[abba-bench] ERROR: not inside a git repository.", file=sys.stderr)
        return 2
    harness = hc.load_harness(root)
    if harness is None:
        print("[abba-bench] ERROR: .process/harness.json not found or disabled.", file=sys.stderr)
        return 2

    benches = harness.get("benchmarks") or []
    if not benches:
        if not quiet:
            print("[abba-bench] No benchmarks declared in .process/harness.json.")
        return 0

    base_ref = hc.resolve_base_ref(root, harness, explicit_base=explicit_base)
    if not base_ref:
        print("[abba-bench] ERROR: could not resolve base ref for comparison.", file=sys.stderr)
        return 2

    changed = hc.diff_files_against_base(root, base_ref)
    selected = []
    for b in benches:
        if not isinstance(b, dict) or not b.get("name"):
            continue
        if name_filter:
            if b["name"] == name_filter:
                selected.append(b)
        elif run_all or any(hc.matches_any(f, b.get("watch_globs") or []) for f in changed):
            selected.append(b)

    if not selected:
        if not quiet:
            print("[abba-bench] No benchmarks triggered by current diff.")
        return 0

    results = [run_abba_for_benchmark(root, base_ref, b, rounds_override=rounds_override, quiet=quiet) for b in selected]
    all_passed = all(r.get("passed") for r in results)
    sha = hc.current_head_sha(root)
    if sha:
        prev = hc.read_receipt(root, "bench")
        passed_set = set(prev.get("passed_benchmarks") or []) if (prev and prev.get("sha") == sha) else set()
        for r in results:
            if r.get("passed"):
                passed_set.add(r["name"])
        hc.write_receipt(root, "bench", {
            "sha": sha,
            "base_ref": base_ref,
            "passed": all_passed,
            "passed_benchmarks": sorted(passed_set),
            "results": results,
        })
    return 0 if all_passed else 1


def _dry_run():
    root = Path(tempfile.mkdtemp(prefix="abba-bench-test-"))
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=root, check=True)
    (root / ".process").mkdir()
    (root / "pkg").mkdir()

    bench_script = root / "pkg" / "bench.py"
    bench_script.write_text("import time\ntime.sleep(0.05)\n")
    (root / ".process" / "harness.json").write_text(json.dumps({
        "version": "1.0",
        "pack_version": "1.8.0",
        "level": 3,
        "default_base": "main",
        "benchmarks": [{
            "name": "startup-loop",
            "command": f"\"{sys.executable}\" pkg/bench.py",
            "watch_globs": ["pkg/**"],
            "rounds": 1,
            "max_regression_pct": 25.0,
        }],
    }))
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=root, check=True)

    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}")

    # 1. Equal speed commit passes and stamps bench receipt
    subprocess.run(["git", "checkout", "-q", "-b", "fast-branch"], cwd=root, check=True)
    (root / "pkg" / "note.txt").write_text("same speed\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "no regression"], cwd=root, check=True)
    sha_fast = hc.current_head_sha(root)
    rc_fast = run_benchmarks(str(root), explicit_base="main", quiet=True)
    rec_fast = hc.read_receipt(root, "bench")
    check("passes on steady benchmark and stamps receipt", rc_fast == 0 and rec_fast and rec_fast["sha"] == sha_fast and "startup-loop" in rec_fast["passed_benchmarks"])

    # 2. Planted 3x slowdown fails closed
    bench_script.write_text("import time\ntime.sleep(0.16)\n")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "planted slowdown"], cwd=root, check=True)
    rc_slow = run_benchmarks(str(root), explicit_base="main", quiet=True)
    rec_slow = hc.read_receipt(root, "bench")
    check("catches planted slowdown regression", rc_slow == 1 and rec_slow and rec_slow["passed"] is False)

    failed = [n for n, ok in checks if not ok]
    print(f"\n{len(checks) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


def main():
    if "--dry-run" in sys.argv:
        _dry_run()
    p = argparse.ArgumentParser(prog="abba_bench.py")
    p.add_argument("--base", default=None)
    p.add_argument("--name", default=None)
    p.add_argument("--all", action="store_true")
    p.add_argument("--rounds", type=int, default=None)
    p.add_argument("--quiet", action="store_true")
    ns = p.parse_args()
    sys.exit(run_benchmarks(os.getcwd(), explicit_base=ns.base, name_filter=ns.name, run_all=ns.all, rounds_override=ns.rounds, quiet=ns.quiet))


if __name__ == "__main__":
    main()
